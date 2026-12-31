"""資料による校正の印。本文全体で空白を除いた位置を使い、区間を分け直しても追えるようにする。"""

from bisect import bisect_left
from difflib import SequenceMatcher
import re


def compact(text):
    return re.sub(r"\s+", "", text)


def shift(rows, offset):
    return [dict(r, at=r["at"] + offset, end=r["end"] + offset) for r in rows]


def collect(chunks):
    if not any(c.get("material_changes") for c in chunks):
        return []
    rows, base = [], 0
    for c in chunks:
        text = c["text"]
        for r in c.get("material_changes", []):
            a, b = (base + len(compact(text[:r[k]])) for k in ("at", "end"))
            if a < b:
                rows.append(dict(r, at=a, end=b))
        base += len(compact(text))
    return rows


def within(rows, start, end):
    first = bisect_left(rows, start, key=lambda r: r["at"])
    last = bisect_left(rows, end, lo=first, key=lambda r: r["at"])
    return shift([r for r in rows[first:last] if r["end"] <= end], -start)


def remap(rows, before, after):
    """印を含む文字が書き換われば確認済みとする。残った文字だけを移す。"""
    if not rows or before == after:
        return rows
    out = []
    for i, j, length in SequenceMatcher(None, before, after, autojunk=False).get_matching_blocks():
        out.extend(shift(within(rows, i, i + length), j))
    return out


def edited(rows, texts, changes, accepted):
    """編集した区間だけ照合する。再文字起こしの印は採用した案からだけ加える。"""
    if not rows and not accepted:
        return []
    out, old, new = [], 0, 0
    for i, text in enumerate(texts):
        before = compact(text)
        after = compact(changes[str(i)]) if str(i) in changes else before
        local = remap(within(rows, old, old + len(before)), before, after)
        for added in accepted.get(i, []):
            local = [r for r in local if r["end"] <= added["at"] or r["at"] >= added["end"]]
            local.append(added)
        out.extend(shift(sorted(local, key=lambda r: r["at"]), new))
        old += len(before)
        new += len(after)
    return out


def located(rows, parts):
    """表示用の区間番号と、空白を含む文字位置（終わりは含まない）。"""
    out, start = [], 0
    if rows:
        for i, p in enumerate(parts):
            positions = [m.start() for m in re.finditer(r"\S", p["text"])]
            end = start + len(positions)
            for r in within(rows, start, end):
                out.append(dict(r, index=i, at=positions[r["at"]], end=positions[r["end"] - 1] + 1))
            start = end
    return out
