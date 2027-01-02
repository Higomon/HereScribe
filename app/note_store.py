"""One note per job. Original text and timing remain immutable."""

import contextlib
from collections import Counter
from difflib import SequenceMatcher
from functools import wraps
from itertools import groupby
from pathlib import Path
import json
import re
import secrets
import time

import material_marks
import system

STAMP = re.compile(r"^\[(\d+:\d\d:\d\d)\]\n", re.M)
DIVIDER = "\n―――\n"
LONGEST = 20000  # 1 区間の文字数
PIECE = ("start", "end", "original", "text", "speaker")


def seconds(label):
    h, m, s = map(int, label.split(":"))
    return h * 3600 + m * 60 + s


def blocks(raw, exact):
    body, _, footer = raw.partition(DIVIDER)
    marks = list(STAMP.finditer(body))
    length = re.search(r"[（(](\d+:\d\d:\d\d)[）)]", footer)
    duration = seconds(length[1]) if length else None
    parts = []
    for i, m in enumerate(marks):
        nxt = marks[i + 1] if i + 1 < len(marks) else None
        start = seconds(m[1])
        end = seconds(nxt[1]) if nxt else duration
        if len(exact) == len(marks):
            start, end = exact[i]
        original = body[m.end() : nxt.start() if nxt else None].strip()
        parts.append(dict(label=m[1], start=start, end=end, original=original))
    if not parts:
        parts.append(
            dict(label="0:00:00", start=0, end=duration, original=body.strip())
        )
    return parts, footer


def edits(folder):
    file = folder / "changes"
    return (
        json.loads(file.read_text())
        if file.is_file()
        else {"version": "0", "changes": {}}
    )


def marks(folder, state):
    if "material_changes" in state:
        return state["material_changes"]
    file = folder / "material_changes"
    return json.loads(file.read_text()) if file.is_file() else []


def set_tags(part, ai, hand):
    part.update(aiTag=ai, handTag=hand, tag=hand or ai)


def read(folder: Path):
    timings = folder / "timings"
    exact = json.loads(timings.read_text()) if timings.is_file() else []
    parts, footer = blocks((folder / "result").read_text(), exact)
    state = edits(folder)
    speakers = folder / ("speakers.new" if state.get("alternate") else "speakers")
    if speakers.is_file() or state.get("alternate"):
        parts = json.loads(speakers.read_text())
        for part in parts:
            t = int(part["start"])
            part["label"] = f"{t // 3600}:{t // 60 % 60:02d}:{t % 60:02d}"
    rows, taken = [], -1
    for i, p in enumerate(parts):
        if i <= taken:  # 上の区間に結合した
            continue
        key = str(i)
        p["base"], p["initialSpeaker"] = i, p.get("speaker", "")
        p["last"] = taken = max(i, state.get("last", {}).get(key, i))
        pieces = state.get("pieces", {}).get(key)
        if pieces:  # 画面で分けたり、結合したりした区間
            rows += [dict(p, cues=q.get("cues"), joined=n > 0, apart=q.get("apart"), **{k: q[k] for k in PIECE}) for n, q in enumerate(pieces)]
            continue
        p["speaker"] = state.get("speakers", {}).get(key, p["initialSpeaker"])
        p["text"] = state["changes"].get(key, p["original"])
        rows.append(p)
    for p in rows:
        t = int(p["start"])
        if p.get("joined") or str(p["base"]) in state.get("pieces", {}):
            p["label"] = f"{t // 3600}:{t // 60 % 60:02d}:{t % 60:02d}"
    # 初回は順番から決め、分割・結合でずれた分だけ changes に保存する。
    for i, row in enumerate(rows):
        row["refs"] = state.get("refs", {}).get(str(i), [f"s{i + 1}"])
        tags = state.get("tags", {}).get(row["refs"][0])
        if tags:
            set_tags(row, *tags)
    note = dict(parts=[tidy(p) for p in rows], version=state["version"], footer=footer)
    if "tagRule" in state:
        note["tagRule"] = state["tagRule"]
    if changes := marks(folder, state):
        note["material_changes"] = changes
    return note


def index(key, parts):
    if not re.fullmatch(r"0|[1-9][0-9]{0,5}", str(key)) or int(key) >= len(parts):
        raise ValueError
    return int(key)


def speaker_name(name):
    if (
        not isinstance(name, str)
        or not name.strip()
        or len(name) > 32
        or re.search(r"[\x00-\x1f：:]", name)
    ):
        raise ValueError
    return name.strip()


def tidy(p):
    """文字ごとの時刻 [位置, 始まり, 終わり] を、前に進むものだけにする。

    ノートのファイルが受け付ける形（note_archive.py）。手で足した文を分けてつなぐと、同じ位置が 2 つできることがある。
    """
    out, place, onset = [], 0, p["start"]
    for at, a, b in p.get("cues") or []:
        a, b = max(a, onset), b if p["end"] is None else min(b, p["end"])
        if place < at <= len(p["original"]) and a < b:
            out.append([at, a, b])
            place, onset = at, a
    return dict(p, cues=out) if p.get("cues") else p


def past_space(text, at):
    while at < len(text) and text[at].isspace():
        at += 1
    return at


def split(part, at, speaker):
    """本文の at 文字目で 2 つに分ける。時刻は認識の記録から決め、無ければ文字数で割る。"""
    text, original = part["text"], part["original"]
    if type(at) is not int or not text[:at].strip() or not text[at:].strip():
        raise ValueError
    at = past_space(text, at)
    if text == original:
        cut = at
    else:  # 書き直した本文は、元の本文の対応する所を探す
        cut = round(at / len(text) * len(original))
        for tag, i, j, k, m in SequenceMatcher(None, original, text, autojunk=False).get_opcodes():
            if k <= at < m or (k <= at and m == len(text)):
                cut = i + (at - k if tag == "equal" else round((at - k) / max(m - k, 1) * (j - i)))
                break
    cut = past_space(original, min(max(cut, 0), len(original)))
    start, end, cues = part["start"], part["end"], part.get("cues") or []
    when = next((left for pos, left, _ in cues if pos > cut), None)
    if when is None and end is not None:
        when = start + (end - start) * at / len(text)
    if when is None:
        when = start
    when = max(start, when if end is None else min(when, end))
    head = [[p, a, min(b, when)] for p, a, b in cues if p <= cut and a < min(b, when)]
    tail = [[p - cut, max(a, when), b] for p, a, b in cues if p > cut and max(a, when) < b]
    return [
        dict(part, end=when, original=original[:cut], text=text[:at], cues=head),
        dict(part, refs=["x" + secrets.token_hex(8)], start=when, original=original[cut:], text=text[at:],
             cues=tail, speaker=speaker, joined=True, apart=text[at - 1].isspace()),
    ]


def locked(change):
    """仕分け中の印の保存と、受付からの手直しを順に行う。"""
    @wraps(change)
    def run(folder, *args, **kwargs):
        with (folder / "changes.lock").open("a+b") as file:
            until = time.monotonic() + 10
            while not system.hold(file):
                if time.monotonic() > until:
                    raise OSError
                time.sleep(0.02)
            return change(folder, *args, **kwargs)
    return run


@locked
def insert(folder, version, start, end, text, speaker):
    """本文に入れなかった音を、時刻の順に、新しい区間として足す。戻り値は（版, 区間の番号）。版が違えば None。

    元の本文には無い文なので、original は空にする。文字の位置で決まる印や再文字起こしは、ずれない。
    """
    note = read(folder)
    if version != note["version"]:
        return None
    parts = note["parts"]
    i = sum(p["start"] <= start for p in parts)
    near = parts[max(i - 1, 0)]
    row = dict(start=start, end=end, original="", text=text, speaker=speaker, cues=None, apart=None,
               refs=["x" + secrets.token_hex(8)])
    for k in ("base", "last", "initialSpeaker"):
        row[k] = near[k]
    parts.insert(i, row)
    changes = note.get("material_changes", [])
    if changes:
        pos = sum(len(material_marks.compact(p["text"])) for p in parts[:i])
        changes = [r for r in changes if r["end"] <= pos] + material_marks.shift(
            [r for r in changes if r["at"] >= pos], len(material_marks.compact(text)))
    return write(folder, parts, material_changes=changes), i


def glue(a, b):
    """英語の文どうしは、間を空けてつなぐ。"""
    apart = a and b and a[-1].isascii() and b[0].isascii() and not (a[-1].isspace() or b[0].isspace())
    return a + " " + b if apart else a + b


def join(parts, i):
    """i 番目を、ひとつ上の区間につなげる。話者は上に合わせる。"""
    a, b = parts[i - 1], parts[i]
    same = a["base"] == b["base"]  # 前に分けた所。元の文には、分けたときに何も足していない
    original = a["original"] + b["original"] if same else glue(a["original"], b["original"])
    # apart は、分けた所に間があったか。なければ、足さずに戻す
    text = a["text"] + b["text"] if same and b.get("apart") is False else glue(a["text"], b["text"])
    if i < 1 or len(text) > LONGEST:
        raise ValueError
    shift = len(original) - len(b["original"])
    first, second = a.get("cues") or [], b.get("cues") or []
    if bool(first) != bool(second):  # 片方だけ文字ごとの時刻が無いときは、区間の時刻で補う
        first, second = (
            c or ([[len(p["original"]), p["start"], p["end"]]] if p["end"] is not None else [])
            for c, p in ((first, a), (second, b))
        )
    cues = first + [[p + shift, x, y] for p, x, y in second]
    parts[i - 1 : i + 1] = [dict(a, end=b["end"], original=original, text=text, cues=cues)]
    if "refs" in a and "refs" in b:
        parts[i - 1]["refs"] = a["refs"] + b["refs"]
        if a.get("tag") or b.get("tag"):
            ai = a.get("aiTag") if a.get("aiTag") == b.get("aiTag") else "unsure"
            same = a.get("tag") == b.get("tag")
            hand = (a["tag"] if same else "unsure") if a.get("handTag") or b.get("handTag") else None
            set_tags(parts[i - 1], ai, hand)
    if a["base"] != b["base"]:  # 元は別の区間。ひとまとまりとして保存する
        for p in parts:
            if p["base"] in (a["base"], b["base"]):
                p.update(base=a["base"], last=b["last"], initialSpeaker=a["initialSpeaker"])


@locked
def update(folder, payload, *, accepted=None, result=None):
    if not isinstance(payload, dict) or not isinstance(payload.get("changes"), dict):
        raise ValueError
    note = read(folder)
    if payload.get("version") != note["version"]:
        return None
    parts = note["parts"]
    previous = [p["text"] for p in parts] if accepted or note.get("material_changes") else []
    for key, text in payload["changes"].items():
        if not isinstance(text, str) or len(text) > LONGEST or "\x00" in text:
            raise ValueError
        parts[index(key, parts)]["text"] = text
    edits = payload.get("speakers", {})
    if not isinstance(edits, dict):
        raise ValueError
    for key, name in edits.items():
        parts[index(key, parts)]["speaker"] = speaker_name(name)
    if "split" in payload:
        where = payload["split"]
        if not isinstance(where, dict):
            raise ValueError
        i = index(where.get("index"), parts)
        parts[i : i + 1] = split(parts[i], where.get("at"), speaker_name(where.get("speaker")))
    elif "join" in payload:
        join(parts, index(payload["join"], parts))
    changes = material_marks.edited(note.get("material_changes", []), previous, payload["changes"], accepted or {})
    version = write(folder, parts, material_changes=changes)
    if previous and result is not None:
        result["material_changes"] = material_marks.located(changes, parts)
    return version


@locked
def change_tag(folder, version, ref, tag):
    """人が付けた印だけを変える。None で AI の印に戻す。"""
    note = read(folder)
    if version != note["version"]:
        return None
    part = next((p for p in note["parts"] if ref in p["refs"]), None)
    if part is None or tag not in (None, "business", "private", "unsure"):
        raise ValueError
    set_tags(part, part.get("aiTag"), tag)
    return write(folder, note["parts"])


def store_tags(state, parts, rule):
    tags = {p["refs"][0]: [p.get("aiTag"), p.get("handTag")] for p in parts if p.get("tag")}
    if tags:
        state["tags"] = tags
    if tags and rule:
        state["tagRule"] = rule
    else:
        state.pop("tagRule", None)


@locked
def save_tags(folder, note, rule):
    """AI の印は本文の版を進めない。仕分け中に手直しされたら保存しない。"""
    state = edits(folder)
    if state["version"] != note["version"]:
        return False
    store_tags(state, note["parts"], rule)
    commit(folder, state)
    return True


def write(folder, parts, *, alternate=None, started=None, material_changes=None):
    """元の本文からの違いだけを保存する。"""
    prior = edits(folder)
    changes, speakers, pieces, last = {}, {}, {}, {}
    for base, group in groupby(parts, key=lambda p: p["base"]):
        group, key = list(group), str(base)
        end = group[0].get("last", base)
        if end > base:
            last[key] = end
        if len(group) > 1 or end > base:
            pieces[key] = [{k: p.get(k) for k in (*PIECE, "cues", "apart")} for p in group]
            continue
        if group[0]["text"] != group[0]["original"]:
            changes[key] = group[0]["text"]
        if group[0]["speaker"] != group[0]["initialSpeaker"]:
            speakers[key] = group[0]["speaker"]
    version = secrets.token_hex(12)
    state = dict(changes=changes, speakers=speakers, pieces=pieces, last=last, version=version)
    if material_changes is None:  # 話者の付け直しでは本文は変わらない
        material_changes = prior.get("material_changes")
    if material_changes or "material_changes" in prior or (folder / "material_changes").is_file():
        state["material_changes"] = marks(folder, prior) if material_changes is None else material_changes
    refs = {str(i): p["refs"] for i, p in enumerate(parts) if "refs" in p and p["refs"] != [f"s{i + 1}"]}
    if refs:
        state["refs"] = refs
    if alternate is None:
        alternate = prior.get("alternate")
    if alternate:
        state["alternate"] = True
    if started is not None:
        state["relabelled"] = started
    store_tags(state, parts, prior.get("tagRule"))
    commit(folder, state)
    return version


def commit(folder, state):
    encoded = json.dumps(state, ensure_ascii=False).encode()
    if len(encoded) > 8_000_000:
        raise ValueError
    temp = folder / "changes.tmp"
    temp.write_bytes(encoded)
    system.swap(temp, folder / "changes")


VAGUE = re.compile(r"／|^(?:|話者不明|Unknown speaker)$")
NUMBERED = re.compile(r"(?:話者|Speaker )\d+")


def relabel(folder, fresh, started=None):
    """話者を判定し直した結果に入れ替える。直した本文と、付けてあった名前は引き継ぐ。"""
    state = edits(folder)
    if started is not None and state.get("relabelled") == started:
        return state["version"]  # 本文の確定後、ノートの版を書く前に止まった
    old = read(folder)["parts"]
    shared = Counter()
    for q in fresh:
        name = old[q["from"]]["speaker"]
        if not (VAGUE.search(q["speaker"]) or VAGUE.search(name) or NUMBERED.fullmatch(name)):
            shared[q["speaker"], name] += q["end"] - q["start"]
    names = {}
    for (label, name), _ in shared.most_common():
        if label not in names and name not in names.values():
            names[label] = name
    base, parts, seen = [], [], set()
    for i, q in enumerate(fresh):
        speaker = names.get(q["speaker"], q["speaker"])
        row = {k: q[k] for k in ("start", "end", "original", "cues") if q.get(k) is not None or k == "end"}
        base.append(dict(row, speaker=speaker))
        source = q["from"]
        refs = ["x" + secrets.token_hex(8)] if source in seen else old[source]["refs"]
        if source not in seen and old[source].get("tag"):
            set_tags(row, old[source]["aiTag"], old[source]["handTag"])
        seen.add(source)
        parts.append(dict(row, refs=refs, base=i, speaker=speaker, initialSpeaker=speaker, text=q.get("text", q["original"])))
    temp = folder / "speakers.tmp"
    temp.write_text(json.dumps(base, ensure_ascii=False))
    # 使っていない方に書き、手修正と一緒に参照先を切り替える。
    alternate = not state.get("alternate")
    system.swap(temp, folder / ("speakers.new" if alternate else "speakers"))
    return write(folder, parts, alternate=alternate, started=started)


def text(note, footer=True):
    body = "\n\n".join(
        f"[{p['label']}]"
        + (" " + p["speaker"] + "：" if p["speaker"] else "")
        + "\n"
        + p["text"]
        for p in note["parts"]
    )
    return body + "\n" + DIVIDER + note["footer"] if footer else body


def transcript(folder, footer=True):
    return text(read(folder), footer)


def write_new(folder, stem, label, text, again=False):
    """題名_種類.txt に書く。長いときは題名の方を切る。同じ名前があれば番号を付け、上書きしない。again なら、同じ中身のファイルがあれば増やさない（記録に失敗して、もう一度書くとき）。"""
    stem, tail = (re.sub(r'[\x00-\x1f/\\:*?"<>|]', "_", x) for x in (stem, "_" + label))
    while stem and len((stem + tail).encode()) > 230:  # ファイル名の長さの上限に収める
        stem = stem[:-1]
    stem = system.fit(stem, folder, tail)
    for n in range(1, 1000):
        path = folder / (stem + (f" ({n})" if n > 1 else "") + ".txt")
        try:
            f = path.open("x", encoding="utf-8")
        except FileExistsError:
            if again:
                with contextlib.suppress(OSError, ValueError):
                    if path.read_text(encoding="utf-8") == text:
                        return path
            continue
        try:
            with f:
                f.write(text)
        except BaseException:
            path.unlink(missing_ok=True)  # 途中で切れた文書を残さない
            raise
        return str(path)
    raise OSError("同じ名前のファイルが多すぎます")
