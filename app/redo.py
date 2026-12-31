"""選んだ区間だけの、文字起こしのやり直し。

聞き取りは、最初と同じ音声の区切り（timings）ごとにやり直す。選んだ区間が短くても、言葉の途中で音が切れない。
できた文を元の本文と照らし、選んだ区間に当たる所だけを取り出す。本文は変えず、違いを示す案だけを作る。
"""

from difflib import SequenceMatcher
import json
import re

import material_marks
import note_store

AROUND = 180  # 校正の AI に見せる、前後の本文の文字数
END = re.compile(r"[。？！?!.]")


def squeeze(text):
    return re.sub(r"\s+", "", text)


def bare(text):
    return re.sub(r"[\W_]+", "", text)


def request(folder, payload):
    """やり直す区間と、そのときの本文。別の画面で本文が変わっていれば None。"""
    note = note_store.read(folder)
    if payload.get("version") != note["version"]:
        return None
    chosen = payload.get("sections")
    if not isinstance(chosen, list) or not chosen or len(chosen) > len(note["parts"]):
        raise ValueError
    if any(type(i) is not int or not 0 <= i < len(note["parts"]) for i in chosen):
        raise ValueError
    keys = ("start", "end", "speaker", "original", "text")
    return dict(chosen=sorted(set(chosen)), parts=[{k: p[k] for k in keys} for p in note["parts"]])


def spans(texts):
    """空白を除いて数えた、それぞれの始まりと終わり。"""
    out, at = [], 0
    for text in texts:
        size = len(squeeze(text))
        out.append((at, at + size))
        at += size
    return out


def place(old, new, points):
    """old（空白なし）の位置が、new のどこに当たるか。（手前, 奥）で返す。間に書き足された文字があると、幅が出る。"""
    seen = [i for i, c in enumerate(new) if not c.isspace()] + [len(new)]
    fresh = "".join(c for c in new if not c.isspace())
    codes = SequenceMatcher(None, old, fresh, autojunk=False).get_opcodes()
    found = []
    for point in points:
        low = high = None
        for tag, i, j, k, m in codes:
            if not i <= point <= j:
                continue
            if tag == "equal":
                here = k + point - i
            elif point == i and tag != "insert":
                here = k
            elif point == j and tag != "insert":
                here = m
            elif tag == "insert":
                low, high = k if low is None else min(low, k), m if high is None else max(high, m)
                continue
            else:  # 書き換わった所の途中。近い文末に合わせる
                here = round(k + (point - i) / (j - i) * (m - k))
                ends = [x.end() + k for x in END.finditer(fresh[k:m])]
                here = min(ends, key=lambda x: abs(x - here), default=here)
            low, high = here if low is None else min(low, here), here if high is None else max(high, here)
        low, high = low or 0, high or 0
        found.append((seen[low], seen[high]))
    return found


def plan(ask, blocks):
    """（やり直す区切りの番号, 区切りごとの文字の範囲, 区間ごとの文字の範囲）"""
    import asr  # 受付（jobs.py）でも読むファイルなので、重い部品は使うときに読む

    parts = ask["parts"]
    if squeeze("".join(p["original"] for p in parts)) != squeeze("".join(b["original"] for b in blocks)):
        raise asr.PipelineError("このノートは、再文字起こしに対応していません。")
    chunks, sections = spans([b["original"] for b in blocks]), spans([p["original"] for p in parts])
    wanted = [
        k
        for k, (a, b) in enumerate(chunks)
        if any(max(a, sections[i][0]) < min(b, sections[i][1]) for i in ask["chosen"])
    ]
    return wanted, chunks, sections


def around(parts, sections, a, b):
    """a から b の前後にある、今の本文。直してある所は、直した文を使う。"""

    def split(point, side):
        for i, (x, y) in enumerate(sections):
            if x <= point <= y and x < y:
                text = parts[i]["text"]
                at = place(squeeze(parts[i]["original"]), text, [point - x])[0][side]
                return "".join(p["text"] for p in parts[:i]) + text[:at], text[at:] + "".join(p["text"] for p in parts[i + 1 :])
        return "", ""

    return split(a, 0)[0][-AROUND:], split(b, 1)[1][:AROUND]


def pick(ask, blocks, found, chunks, sections, invented=None, marks=None):
    """区切りごとの新しい文から、選んだ区間の案を作る。invented は、AI の作り話として外した文（区切りごと）。"""
    unsaid = {i: "" for i in ask["chosen"]}
    fresh = {i: "" for i in ask["chosen"]}
    changes = {i: [] for i in fresh}
    for k, new in found.items():
        a, b = chunks[k]
        old = squeeze(blocks[k]["original"])
        inside = [i for i in range(len(sections)) if max(a, sections[i][0]) < min(b, sections[i][1])]
        edges = place(old, new, [max(sections[i][0], a) - a for i in inside] + [min(sections[i][1], b) - a for i in inside])
        for n, i in enumerate(inside):
            if i not in fresh:
                continue
            unsaid[i] += (invented or {}).get(k, "") + "\n"
            start = edges[n][1] if i - 1 in fresh and sections[i][0] > a else edges[n][0]
            end = edges[len(inside) + n][1]
            if marks and marks.get(k):
                inside_marks = material_marks.within(marks[k], len(squeeze(new[:start])), len(squeeze(new[:end])))
                changes[i].extend(material_marks.shift(inside_marks, len(squeeze(fresh[i]))))
            fresh[i] = note_store.glue(fresh[i], new[start:end].strip())
    rows = []
    for i, new in fresh.items():
        p = ask["parts"][i]
        new = new and settle(p["text"], new, unsaid[i])
        same, twins = squeeze(new) == squeeze(p["text"]), alike(ask["parts"], p["start"], p["original"])
        rows.append(
            dict(
                alike=[twins.index(i), len(twins)],
                start=p["start"],
                end=p["end"],
                speaker=p["speaker"],
                original=p["original"],
                before=p["text"],
                after=p["text"] if same or not new else new,
                edited=p["text"] != p["original"],
                diff=[] if same or not new else compare(p["text"], new),
            )
        )
        if changes[i] and rows[-1]["diff"]:
            rows[-1]["material_changes"] = material_marks.remap(changes[i], squeeze(fresh[i]), squeeze(new))
    return rows


def alike(parts, start, original):
    """始まりと、直す前の文が同じ区間の番号。"""
    return [i for i, p in enumerate(parts) if p["start"] == start and p["original"] == original]


def matches(rows, parts):
    """案の番号 → いまの本文の区間の番号。本文が変わった所は入らない。

    区間は、始まりと、直す前の文で見分ける。同じものが並ぶときは、頼んだときと同じ数だけ残っている場合に限り、その中の順番で当てる。
    """
    found = {}
    for n, r in enumerate(rows):
        if "alike" in r:
            nth, count = r["alike"]
            same = alike(parts, r["start"], r["original"])
        else:  # 0.1.24 までに作った案
            nth, count = 0, 1
            same = [i for i, p in enumerate(parts) if p["start"] == r["start"] and p["text"] == r["before"]]
        if len(same) == count and parts[same[nth]]["text"] == r["before"]:
            found[n] = same[nth]
    return {n: i for n, i in found.items() if list(found.values()).count(i) == 1}


def settle(before, after, unsaid=""):
    """句読点と改行だけの違いは、元のままにする。言葉の違いだけを見てもらうため。

    文がまるごと減る違いも採らない。1 つの AI しか聞き取れなかった文は、やり直すと落ちることがある。
    ただし、作り話として外した文（unsaid）は、消えるままにする。
    """
    out, unsaid = "", bare(unsaid)
    for tag, i, j, k, m in SequenceMatcher(None, before, after, autojunk=False).get_opcodes():
        old, new = before[i:j], after[k:m]
        number = before[max(0, i - 1) : i].isdigit() and before[j : j + 1].isdigit()  # 3.5 と 35 は別の数
        mark = tag != "equal" and not number and not (old + new).strip("、。，．,. \n")
        lost = tag == "delete" and len(squeeze(old)) >= 8 and END.search(old) and bare(old) not in unsaid
        out += old if mark or lost else new
    return out


def compare(before, after):
    """画面に見せる違い。[印, 文字] の並びで、印は = - + のどれか。"""
    english = before.isascii() or after.isascii()
    a, b = (re.findall(r"\s+|\w+|[^\w\s]", x) if english else list(x) for x in (before, after))
    rows = []

    def add(mark, words):
        if words:
            if rows and rows[-1][0] == mark:
                rows[-1][1] += "".join(words)
            else:
                rows.append([mark, "".join(words)])

    for tag, i, j, k, m in SequenceMatcher(None, a, b, autojunk=len(a) + len(b) > 6000).get_opcodes():
        if tag == "equal":
            add("=", a[i:j])
        else:
            add("-", a[i:j])
            add("+", b[k:m])
    return rows


def run(folder, meta, recognize, correct):
    """recognize（区切りの秒の一覧）と correct（認識の結果, 前後の文）を使って案を作る。"""
    import asr

    ask = json.loads((folder / "redo-in").read_text())
    timings = folder / "timings"
    blocks, _ = note_store.blocks((folder / "result").read_text(), json.loads(timings.read_text()) if timings.is_file() else [])
    wanted, chunks, sections = plan(ask, blocks)
    if not wanted:
        raise asr.PipelineError("やり直せる音声がありません。")
    pieces = [(blocks[k]["start"], blocks[k]["end"] or meta.get("duration") or blocks[k]["start"] + 28) for k in wanted]
    result = correct(recognize(pieces), [around(ask["parts"], sections, *chunks[k]) for k in wanted])
    shape = asr.paragraphs_en if meta.get("language") == "en" else asr.paragraphs
    found = {k: "\n".join(shape(c["text"])) if c["text"] else "" for k, c in zip(wanted, result["chunks"])}
    invented = {k: c.get("invented", "") for k, c in zip(wanted, result["chunks"])}
    marks = {k: material_marks.collect([c]) for k, c in zip(wanted, result["chunks"]) if c.get("material_changes")}
    return pick(ask, blocks, found, chunks, sections, invented, marks)
