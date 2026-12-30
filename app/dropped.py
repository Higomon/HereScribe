"""まとめる AI が落とした発話を、認識の候補と照らして見つける。

2 つ以上の認識器が聞いた文は本文に戻し、1 つだけが聞いた文は、録音で確かめる印にする。
認識器は、無音や雑音から、言っていない文を書くことがあるため。
"""

from bisect import bisect_right
from difflib import SequenceMatcher
import re

import redo

LEAST = dict(ja=8, en=12)  # これより短い違いは、言い回しの差とみなす（記号と空白を除いた文字数）
FILLERS = re.compile(r"えーっ?と|えっと|え[ーえ]+|あのー?|そのー|うー*ん|まあ|ああ+|\b(?:um+|uh+|you know|i mean)\b", re.I)
END = "。．.？！?!"
REVIEWS = ("disagreement", "weak_audio", "short_reply", "cough")


def plain(text):
    """比べるための文字と、それぞれの元の位置。"""
    at = [i for i, c in enumerate(text) if c.isalnum() or c == "ー"]
    return "".join(text[i].lower()[0] for i in at), at


def held(piece, text):
    """piece が text のどこかに、どれだけ入っているか（0〜1）。表記の揺れがあるので、完全な一致は求めない。"""
    size, best = len(piece), 0
    for k in range(0, max(1, len(text) - size // 2), max(1, size // 4)):
        found = SequenceMatcher(None, piece, text[k : k + size + size // 3], autojunk=False).get_matching_blocks()
        best = max(best, sum(b.size for b in found if b.size > 1) / size)
    return best


def differences(a, b):
    """a にあって b に無い所。大きく欠けた所どうしの間に挟まる、短い偶然の一致は、つなげて見る。"""
    rows, near = [], False
    for tag, i, j, k, m in SequenceMatcher(None, a, b, autojunk=False).get_opcodes():
        if tag == "equal":
            near = near and j - i <= 2
        elif (j - i) - (m - k) < 3:
            near = False
        elif near:
            rows[-1][1], rows[-1][3] = j, m
        else:
            rows.append([i, j, k, m])
            near = True
    return rows


def shift(a, i, j, begins):
    """「〜ます。」のように前後で同じ文字が続くと、欠けた所が前後にずれて見える。文の頭に合わせる。"""
    ways, n = [0], 0
    while j + n < len(a) and a[i + n] == a[j + n]:
        n += 1
        ways.append(n)
    n = 0
    while i + n > 0 and a[i + n - 1] == a[j + n - 1]:
        n -= 1
        ways.append(n)
    return next((w for w in ways if begins(i + w)), 0)


def find(cands, answer, language="ja"):
    """本文に無い発話の一覧。at は本文の何文字目に入るか、cut はそこで置き換える文字の終わり。"""
    least, fused, rows = LEAST[language], plain(answer), []
    texts = {name: plain(text) for name, text in cands.items() if text}
    for name, (a, at) in texts.items():
        for i, j, k, m in differences(a, fused[0]):
            if (j - i) - (m - k) < least:
                continue
            move = shift(a, i, j, lambda n: n == 0 or any(c in END for c in cands[name][at[n - 1] : at[n]]))
            i, j, k, m = i + move, j + move, k + move, m + move
            raw, first, last = cands[name], at[i], at[j - 1] + 1
            if language == "en":  # 語の途中で切らない
                while first and raw[first - 1].isalnum():
                    first -= 1
                while last < len(raw) and raw[last].isalnum():
                    last += 1
            while last < len(raw) and raw[last] in END:
                last += 1
            text = raw[first:last].strip()
            core = plain(FILLERS.sub("", text))[0]
            if len(core) < least or held(core, fused[0]) >= 0.8:
                continue
            heard = 1 + sum(held(a[i:j], b) >= 0.6 for other, (b, _) in texts.items() if other != name)
            start = fused[1][k] if k < len(fused[1]) else len(answer)
            cut = fused[1][m - 1] + 1 if m > k else start
            rows.append(dict(text=text, at=start, cut=cut, heard=heard, clean=(m - k) * 5 <= j - i))
    # 同じ発話を複数の認識器が拾っていれば、文の区切りがあるものを 1 つ残す。
    rows.sort(key=lambda r: (-r["heard"], not any(c in r["text"] for c in "。、.,"), -len(r["text"])))
    kept = []
    for r in rows:
        core = plain(r["text"])[0]
        for n, q in enumerate(kept):
            other = plain(q["text"])[0]
            if max(held(core, other), held(other, core)) >= 0.6:
                if len(core) > 1.2 * len(other) and r["heard"] >= q["heard"]:
                    kept[n] = r  # 一部だけのものより、全体を採る
                break
        else:
            kept.append(r)
    return sorted(kept, key=lambda r: r["at"])


def certain(rows):
    return [r for r in rows if r["heard"] > 1 and r["clean"]]


def restore(answer, rows, language="ja"):
    """2 つ以上の認識器が聞いた発話を、本文に戻す。"""
    for r in reversed(certain(rows)):
        head, tail, text = answer[: r["at"]].rstrip(), answer[r["cut"] :], r["text"]
        if head and head[-1] in END and text[-1] not in END:
            text += "." if language == "en" else "。"
        if text[-1] in END:  # 直後に残った句読点は、重ねない
            tail = tail.lstrip("、。,. ")
        elif language == "en":
            tail = tail.lstrip()
        gap = " " if language == "en" else ""
        answer = (head + gap if head else "") + text + (gap + tail if tail else "")
    return answer


def note(chunks):
    """抜けの候補、誤認識の印、本文に入れなかった音。place は空白を除いた元の本文全体での位置。"""
    rows, base = [], 0
    for c in chunks:
        if c.get("review") in REVIEWS and c["text"].strip():
            # 本文は既にある。確認用の位置と理由だけを残す。
            rows.append(dict(id=len(rows), place=base, time=c["start"], end=c["end"], review=c["review"]))
        if left := c.get("omitted"):
            # heard は、3 文字以上を聞いた認識器の数（最小 1）。確かめる順番に使う。
            rows.append(dict(id=len(rows), place=base, time=c["start"], end=c["end"], text=left["text"], heard=left["heard"]))
        for r in c.get("gaps", []):
            here = base + len(redo.squeeze(c["text"][: r["at"]]))
            when = c["start"] + (c["end"] - c["start"]) * r["at"] / max(len(c["text"]), 1)
            rows.append(dict(id=len(rows), place=here, time=round(when, 2), text=r["text"]))
        base += len(redo.squeeze(c["text"]))
    return rows


def located(rows, parts):
    """画面で見せるための、区間の番号と、その本文での位置。"""
    out, spans = [], redo.spans([p["original"] for p in parts])
    ends = [end for _, end in spans]
    for r in rows:
        if "heard" in r:  # どの区間にも属さない
            out.append({k: r[k] for k in ("id", "time", "end", "text", "heard")})
            continue
        if "review" in r:
            # ちょうど区切りなら、ここから始まる発言の側に付ける。
            i = bisect_right(ends, r["place"])
            if i < len(parts):
                out.append(dict(id=r["id"], index=i, time=r["time"], end=r["end"], review=r["review"]))
            continue
        i = next((i for i, (a, b) in enumerate(spans) if a <= r["place"] <= b and a < b), None)
        if i is None:
            continue
        p = parts[i]
        at = redo.place(redo.squeeze(p["original"]), p["text"], [r["place"] - spans[i][0]])[0][0]
        out.append(dict(id=r["id"], index=i, at=at, time=max(p["start"], r["time"]), text=r["text"]))
    return out


def unsure(rows, parts):
    """誤認識の印がかかる区間。番号 → 大部分にかかれば True、一部だけなら False。手で直した区間は、確かめたものとみなす。"""
    out, marks = {}, [r for r in rows if "review" in r]
    for i, p in enumerate(parts):
        if not marks or p["text"] != p["original"] or not p["text"].strip():
            continue
        end = p["end"] if p["end"] is not None else max(p["start"], *(r["end"] for r in marks))
        shared = sum(max(0, min(end, r["end"]) - max(p["start"], r["time"])) for r in marks)
        if shared > 0.05:
            out[i] = shared >= (end - p["start"]) / 2
    return out
