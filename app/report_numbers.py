"""資料にだけある日付・数値を、原文の表記と行末の根拠時刻を変えずに示す。"""

import re
import unicodedata


DIGITS = str.maketrans("〇零一二三四五六七八九", "00123456789")
UNITS = {"十": 10, "百": 100, "千": 1000, "万": 10000, "億": 10**8, "兆": 10**12}
SMALL = r"[0-9〇零一二三四五六七八九十]{1,3}"
MONTHS = "January February March April May June July August September October November December".split()
MONTH = r"(?<![a-z])(?:" + "|".join(m[:3] + "(?:" + m[3:] + ")?" for m in MONTHS) + r"|Sept)\.?"
DAY = r"\d{1,2}(?:st|nd|rd|th)?"
YEAR = r"(?:,? +\d{4})?"
ERAS = {"令和": 2018, "平成": 1988, "昭和": 1925, "大正": 1911, "明治": 1867}
ERA = re.compile(rf"({'|'.join(ERAS)})(元|{SMALL})年")
RANGE = re.compile(r"[ \t　]*(?:[-〜~–—]|から|to)[ \t　]*", re.I)
TOKEN = re.compile(
    rf"(?P<date>(?:(?:{ERA.pattern}|[0-9〇零一二三四五六七八九]{{4}}年) *)?{SMALL}月 *{SMALL}日"
    rf"|(?:\d{{4}}-\d{{1,2}}-\d{{1,2}}|(?:\d{{4}}/)?\d{{1,2}}/\d{{1,2}}(?:/\d{{4}})?)(?!\d)"
    rf"|{MONTH} +{DAY}(?!\d){YEAR}|(?<!\d){DAY} +{MONTH}(?![a-z]){YEAR})"
    rf"|(?P<day>{SMALL}日)"
    rf"|(?P<clock>(?:(?P<period>午前|午後) *)?(?P<hour>{SMALL})"
    rf"(?:時(?!間)(?:(?P<half>半)| *(?P<minutes>{SMALL})分)?|:(?P<mm>[0-5]\d)(?!\d)))"
    r"|(?P<number>(?:\d{1,3}(?:,\d{3})+[万億兆]?|[\d〇零一二三四五六七八九十百千万億兆]+)(?:\.\d+)?)"
    r"(?P<unit>円|件|人|名|個|台|部|社|枚|本|回|組|冊|点|倍|割|歳|時間|時|分|秒|年|月|%| +(?:yen|dollars?|euros?|percent)\b)?",
    re.I,
)
SKIP = re.compile(r"\[\d+:\d\d:\d\d\]|(?:話者|Speaker +)\d+|^[ \t　]*(?:\(\d+\)|\d+(?:[.)、](?!\d)))", re.M)
WIDTH = str.maketrans({i: unicodedata.normalize("NFKC", chr(i)) for i in range(0xFF01, 0xFF5F)})
MARK = {"ja": "（資料より）", "en": " (from materials)"}


def _value(raw):
    raw = raw.translate(DIGITS).replace(",", "")
    if len(raw) > 64:
        return raw
    if "." in raw:
        return raw.rstrip("0").rstrip(".")
    total = group = 0
    digits = ""
    for char in raw:
        if char not in UNITS:
            digits += char
        elif UNITS[char] < 10000:
            group += int(digits or 1) * UNITS[char]
            digits = ""
        else:
            total += (group + int(digits or 0) or 1) * UNITS[char]
            group = 0
            digits = ""
    return str(total + group + int(digits or 0))


def _date(text):
    era = ERA.match(text)
    if era:
        number = 1 if era[2] == "元" else int(_value(era[2]))
        text = str(ERAS[era[1]] + number) + "年" + text[era.end():]
    values = re.findall(r"[\d〇零一二三四五六七八九十]+", text)
    year = ""
    if len(values[0]) == 4:
        year = _value(values.pop(0))
    elif len(values[-1]) == 4:
        year = _value(values.pop())
    month = re.search(MONTH, text, re.I)
    if month:
        values.insert(0, str(next(i for i, m in enumerate(MONTHS, 1) if m[:3].lower() == month[0][:3].casefold())))
    return ("date", _value(values[0]), _value(values[1])), year


def _clock(match):
    hour = int(_value(match["hour"]))
    minute = 30 if match["half"] else int(_value(match["minutes"] or match["mm"] or "0"))
    if match["period"]:
        hour = hour % 12 + (12 if match["period"] == "午後" else 0)
    elif not match["mm"] and 1 <= hour <= 12:
        # 午前・午後を言わなかった「二時半」は、どちらの表記とも照合する。
        return ("ambiguous", hour % 12, minute)
    return ("time", hour, minute)


def _groups(text):
    """(末尾の位置, [(値, 年), ...])。範囲を構成する値は個別に照合し、印は末尾に置く。"""
    plain = SKIP.sub(lambda m: " " * len(m[0]), text.translate(WIDTH))
    group = []
    end = 0
    for match in TOKEN.finditer(plain):
        year = ""
        if match["date"]:
            key, year = _date(match[0])
        elif match["clock"]:
            key = _clock(match)
        elif match["day"]:
            key = ("day", _value(match[0][:-1]))
        else:
            raw = match["number"]
            if match[0] == "一部" or (not match["unit"] and len(raw) == 1 and not raw.isdecimal()):
                continue
            key = ("number", _value(raw))
        if group:
            left, left_year = group[-1]
            gap = plain[end:match.start()]
            joined = RANGE.fullmatch(gap)
            # 12/25-28 や「12月25日と28日」の月を補う。「25日から10人」は別の値。
            if left[0] == "date" and (
                (key[0] == "day" and (joined or gap.strip() in ("と", "、")))
                or (joined and key[0] == "number" and not match["unit"] and re.fullmatch(r"(?:[1-9]|[12]\d|3[01])", key[1]))
            ):
                key, year = ("date", left[1], key[1]), left_year
            both_times = {left[0], key[0]} <= {"time", "ambiguous"}
            if not joined or (left[0] != key[0] and not both_times):
                yield end, group
                group = []
        group.append((key, year))
        end = match.end()
    if group:
        yield end, group


def _variants(key):
    if key[0] == "ambiguous":
        return (("time", key[1], key[2]), ("time", key[1] + 12, key[2]))
    return (key,)


def _index(sources, wanted):
    # 巨大な表でも文書に載った候補以外は蓄えない。月日は年を分けて索引にする。
    found = {}
    for source in sources:
        for _, group in _groups(source):
            for key, year in group:
                if key[0] == "date" and ("day", key[2]) in wanted:
                    found[("day", key[2])] = {""}
                for variant in _variants(key):
                    if variant in wanted:
                        found.setdefault(variant, set()).add(year)
    return found


def _only_in_reference(key, year, spoken, reference):
    variants = _variants(key)
    if not any(v in reference for v in variants):
        return False
    if not any(v in spoken for v in variants):
        return True
    # 同じ月日は、双方が年を明記して食い違う場合にだけ区別する。
    if key[0] != "date" or not year:
        return False
    return year in reference[key] and year not in spoken[key] and "" not in spoken[key]


NEXT = re.compile(r"次回|来月|次の(?:会議|打ち合わせ|集まり)|次に集ま|"
                  r"\bnext (?:meeting|month|session|time)|\bmeet again\b", re.I)
PLACE = re.compile(r"^[ \t　]*(?:場所|location|venue)[ \t　]*[:：][ \t　]*(.+)$", re.M | re.I)
TURN = re.compile(r"^\[(\d{1,4}):(\d\d):(\d\d)\](?:[ \t]+[^\n]*[:：]$)?")


def _next_context(body):
    # 時刻と話者の行を除き、次回に触れた発言の前後と、終わりの数発言だけを使う。
    lines = []
    at = 0
    for raw in body.splitlines():
        stamp = TURN.match(raw)
        if stamp:
            h, m, s = map(int, stamp.groups())
            at = 3600 * h + 60 * m + s
            raw = raw[stamp.end():]
        if raw.strip():
            lines.append((at, raw.strip()))
    selected = []
    for i, (at, line) in enumerate(lines):
        for hit in NEXT.finditer(line):
            # 文字起こしで隣り合っても、長い間があれば別の話とみなす。
            if i and at - lines[i - 1][0] <= 90:
                selected.append(lines[i - 1][1][-120:])
            selected.append(line[max(0, hit.start() - 120):hit.end() + 240])
            if i + 1 < len(lines) and lines[i + 1][0] - at <= 90:
                selected.append(lines[i + 1][1][:240])
    # 短い会議で全発言を拾い直さないよう、末尾の約1割（最大3発言）に絞る。
    tail = lines[-min(3, 1 + len(lines) // 10):]
    selected.append("\n".join(line for at, line in tail if lines[-1][0] - at <= 90)[-400:])
    return "\n".join(selected)


def _mark_next(text, body, pages, language, wanted, reference):
    lines = text.split("\n")
    heading = "【次回】" if language == "ja" else "NEXT MEETING"
    if heading not in lines:
        return text
    context = _next_context(body)
    spoken = _index([context], wanted)
    places = {m[1].strip() for page in pages for m in PLACE.finditer(page)}
    places = {p for p in places if p.casefold() not in ("", "なし", "未定", "none", "tbd") and p not in context}
    for i in range(lines.index(heading) + 1, len(lines)):
        line = lines[i]
        if re.fullmatch(r"【[^】]+】|OVERVIEW|DECISIONS|ACTION ITEMS|OPEN ISSUES|TOPICS", line):
            break
        if MARK[language] in line:
            continue
        missing = any(key[0] in ("date", "day", "time", "ambiguous")
                      and _only_in_reference(key, year, spoken, reference)
                      for _, group in _groups(line) for key, year in group)
        if missing or any(place in line for place in places):
            # 根拠時刻は画面が行末から拾う。
            end = re.search(r"(?: *\[\d+:\d\d:\d\d\])*$", line).start()
            lines[i] = line[:end] + MARK[language] + line[end:]
    return "\n".join(lines)


def mark(text, body, pages, language):
    text = re.sub(r"（資料より）| ?\(from materials\)", "", text, flags=re.I)
    items = list(_groups(text))
    wanted = {v for _, group in items for key, _ in group for v in _variants(key)}
    spoken = _index([body], wanted)
    reference = _index(pages, wanted)
    result, seen = [], set()
    start = previous = 0
    for end, group in items:
        if "\n" in text[previous:end]:
            seen.clear()
        previous = end
        extra = {key for key, year in group if _only_in_reference(key, year, spoken, reference)}
        if extra - seen:
            result.extend((text[start:end], MARK[language]))
            seen.update(extra)
            start = end
    marked = "".join(result) + text[start:]
    return _mark_next(marked, body, pages, language, wanted, reference)
