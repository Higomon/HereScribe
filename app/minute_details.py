"""見直しで補足をまとめる前に、差分の出所と内容を確かめる。"""

import re
import unicodedata

import minutes
import report_numbers


NEGATION = re.compile(r"ない|なし|ません|せず|せぬ|中止|禁止|不可|不要|未決|延期|見送り|撤回|"
                      r"否決|取り?消し|不採用|見合わ|却下|廃止|"
                      r"\b(?:no|not|never|without|cancel\w*|reject\w*)\b|n't\b", re.I)
STAMP = re.compile(r"[\[〔［]\d+:\d\d:\d\d(?:[,、 ]+\d+:\d\d:\d\d)*[\]〕］]")
SPEAKER = re.compile(r"話者\s*\d+|\bspeaker\s*\d+", re.I)
PARENS = re.compile(r"[(（]([^()（）]*)[)）]")
OWNER = re.compile(r"(?:担当者?|owner)(?:\s*[:：]\s*| +)([^|｜,、()（）;\n]+)", re.I)
GENERAL = {"出席者", "全員", "未定", "everyone", "attendees", "tbd", "unassigned"}


def _norm(text):
    return unicodedata.normalize("NFKC", text).casefold().strip()


def content(text):
    return minutes._point(STAMP.sub("", text))[0].casefold()


STAMP_END = re.compile(r"(?:\s*" + STAMP.pattern + r")+\s*$")
DAY = re.compile(r"\(([月火水木金土日])(?:曜(?:日)?)?\)")


def _schedule(text, rest=False):
    tokens = list(report_numbers.TOKEN.finditer(text))
    if rest:  # 次回の欄では、日時のあとに部屋の番号などが続いてよい。
        tokens = tokens[:2]
    if len(tokens) != 2 or not tokens[0]["date"] or not tokens[1]["clock"]:
        return
    return report_numbers._date(tokens[0][0]), report_numbers._clock(tokens[1])


def _next_only(extra, upcoming):
    # 日時以外の連絡や場所が付いた行、曜日の食い違いは残す。
    text = content(extra.text)
    when = _schedule(text)
    if not when:
        return False
    rest = DAY.sub("", report_numbers.TOKEN.sub("", re.sub(r"\((?:要確認|to be checked)\)", "", text)))
    if re.fullmatch(r"[\s~〜～,、–-]*(?:から|at)?[\s~〜～,、–-]*", rest) is None:
        return False
    for line in upcoming:
        other = _schedule(line, rest=True)
        if other and other[1] == when[1] and other[0][0] == when[0][0]:
            if when[0][1] and when[0][1] != other[0][1]:
                continue
            if not DAY.search(text) or not DAY.search(line) or DAY.findall(text) == DAY.findall(line):
                return True
    return False


def _numbers(text):
    """値を集合で比較し、補うときだけ元の表記を使う。担当と話者の番号は名前として照合。"""
    values = {}
    text = SPEAKER.sub("", text)
    plain = re.sub(r"(?<=\d)[ \t]+(?=[一-鿿%])", "", OWNER.sub("", text))
    for m in report_numbers.TOKEN.finditer(plain):
        value = m[0]
        if m["date"]:
            key = ("date", report_numbers._date(m[0]))
        elif m["day"]:
            key = ("date", report_numbers._value(m[0][:-1]))
        elif m["clock"]:
            key = ("time", report_numbers._clock(m))
        else:
            if not m["unit"] and len(m[0]) == 1 and not m[0].isdecimal():
                continue  # 「一筆」など
            unit = m["unit"] or ""
            if unit == "月" and plain.startswith("末", m.end()):
                unit = "月末"
                value += "末"
            kind = "date" if unit in ("年", "月", "月末") else "number"
            key = (kind, (report_numbers._value(m["number"]), unit))
        values[key] = value
    return values


def _owners(text):
    return {_norm(name) for name in OWNER.findall(text)} - GENERAL


def shared_roles(row):
    text = content(row.text)
    return ("分担" in text or len(re.findall(r"[一-鿿ァ-ヺーa-z0-9]\s*[がは]|\b(?:will|shall)\b", text)) >= 2
            or len(_owners(text)) >= 2)


WORD = re.compile(r"[一-鿿]{2,}|[ァ-ヺー]{2,}|[a-z]{4,}")


def in_action(decision, action):
    """決定の行を消してよいほど、作業の行に同じ中身があるか。同じ時刻の別件と、説明が続く行は残す。"""
    if not decision.times & action.times or "\n" in decision.text.strip():
        return False
    words = set(WORD.findall(content(decision.text)))
    if not words or 2 * sum(w in content(action.text) for w in words) < len(words):
        return False
    a, b = content(decision.text), content(action.text)
    names = _owners(a) | set(re.findall(r"([一-鿿ァ-ヺーa-z0-9]+)\s*(?:が|\b(?:will|shall)\b)", a))
    other = _owners(b)
    return (all(name in (other or b) for name in names) and _numbers(a).keys() <= _numbers(b).keys()
            and bool(NEGATION.search(a)) == bool(NEGATION.search(b)))


def _details(extra, target_text, phrase, language):
    """None は食い違い。空文字は追記不要。それ以外は検査済みの追記。"""
    raw = STAMP.sub("", extra.text)
    if len(phrase) > 80 or phrase not in raw or re.search(r"[\[\]\n\r■]", phrase):
        return None
    a, b = content(extra.text), target_text
    owners, other = _owners(a), _owners(b)
    if owners and other and not owners <= other:
        return None
    if bool(NEGATION.search(a)) != bool(NEGATION.search(b)):
        # 追加の否定は引用が必要。動作そのものの肯定と否定は同居させない。
        positive = a.replace("しない", "する").replace("ない", "る")
        if not NEGATION.search(phrase) or positive == b.split("|")[0].strip():
            return None
    left, right = _numbers(a), _numbers(b)
    # 「12月の会議」は、相手の行に12月の日付があれば足りている。
    months = {value[0][1] for kind, value in right if kind == "date" and isinstance(value[0], tuple)}
    left = {k: v for k, v in left.items() if not (k[0] == "date" and k[1][-1] == "月" and k[1][0] in months)}
    missing = left.keys() - right.keys()
    if {k for k, _ in missing} & {k for k, _ in right.keys() - left.keys()}:
        return None
    # 同じ品目に異なる値が明記された場合は、行全体の数の集合が同じでも別件。
    if len(left) > 1:
        pairs = r"([一-鿿ァ-ヺー]+)を\s*(\d+)"
        amounts = dict(re.findall(pairs, b))
        if any(item in amounts and amounts[item] != n for item, n in re.findall(pairs, a)):
            return None

    notes = []

    def add(value):
        key = _norm(value)
        if key and key not in b and not any(key in _norm(x) for x in notes):
            notes.append(value.strip())

    for name in OWNER.findall(raw):
        if _norm(name) in owners and _norm(name) not in b:
            add(("担当 " if language == "ja" else "Owner ") + name.strip())
    # 担当が括弧に入っていても、同じ人名やラベルを重ねない。
    for part in PARENS.findall(raw):
        if not OWNER.search(part):
            add(part)
    phrase = PARENS.sub("", OWNER.sub("", phrase)).strip()
    destination = re.fullmatch(r"(.+?[へに])([一-鿿]{2,}する(?:こと)?)", phrase)
    add(destination[1] if destination and destination[2] in b else phrase)
    quoted = _numbers(_norm(" ".join(notes)))
    for key, value in left.items():
        if key in missing and key not in quoted:
            # 数字だけでは何の値か分からないので、別の文にあればその文ごと移す。
            sentences = [x.strip(" ・") for x in raw.split("。") if x.strip(" ・")]
            add(next((x for x in sentences[1:] if value in _norm(x)), value))
    detail = ("、" if language == "ja" else "; ").join(notes)
    combined = b + "|" + _norm(detail)
    names = owners | {_norm(name) for name in SPEAKER.findall(a)}
    if not left.keys() <= _numbers(combined).keys() or not all(name in combined for name in names):
        return None
    return detail


def _append(text, phrase, extra, target, language):
    end = STAMP_END.search(text)
    if phrase and phrase not in text:
        note = f"（補足：{phrase}）" if language == "ja" else f" (additional detail: {phrase})"
        at = end.start() if end else len(text)
        text = text[:at] + note + text[at:]
    for stamp in sorted(extra.times - target.times):
        if stamp not in text:
            text += " " + stamp
    return text


def merge(rows, pairs, excluded, language):
    """時刻は元の行で、値の衝突は先に反映した補足も含めて調べる。"""
    upcoming = [content(r.text) for r in rows.values() if r.section == 5]
    removed = {i for i, r in rows.items() if r.extra and i != r.topic and _next_only(r, upcoming)}
    amended = {}
    for i, j, phrase in pairs:
        if i in removed or i not in rows or not rows[i].extra or i == rows[i].topic:
            continue
        if j not in rows or j in excluded or rows[j].extra or j == rows[j].topic:
            continue
        target = rows[j]
        if not rows[i].times & target.times:
            continue
        text = amended.get(j, target.text)
        detail = _details(rows[i], content(text), phrase, language)
        if detail is not None:
            amended[j] = _append(text, detail, rows[i], target, language)
            removed.add(i)
    return removed, amended
