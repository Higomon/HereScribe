"""標準の議事録。指定した欄だけを書かせ、見出しと議題の並びはここで決める。"""

import re
import unicodedata


HEADINGS = {
    "ja": ("【概要】", "【決定事項】", "【今後の対応】", "【保留事項】", "【議題ごとの要点】", "【次回】"),
    "en": ("OVERVIEW", "DECISIONS", "ACTION ITEMS", "OPEN ISSUES", "TOPICS", "NEXT MEETING"),
}
CORE = (0, 1, 2, 3, 5)
TOPICS = (4,)
ONE_POINT = {
    "ja": "議題の要点は1点1行。根拠の時刻は必ず行末に置く。別の点は読点でつながず改行する。",
    "en": "Write one point per line. Put recording times at the end of the line. Start a new line for each point.",
}
DETAIL = {
    "ja": "・全体で4000字以内。頼みごと、日付、金額、件数は、小さいものも落とさない。理由、手順も残す。同じ件のやりとりは件名を付けて短くまとめ、共通の事情は一度だけ書く。該当なしなら「なし」\n・出力は上の5列のメモだけ。議事録はまだ書かない。各行は短い語句で、発言の言い回しや重複を省く",
    "en": '- Keep even minor requests, dates, amounts and counts. Include reasons and steps. Combine nearby requests and replies on the same matter in one short line naming the subject. Avoid repeating common details. Use at most 4000 characters in total. If empty, write only "None". Output only concise five-column notes in phrases. Do not write the minutes yet.',
}


def layout(template, language, fields):
    """利用者にも見える標準様式から、今回の欄と対応する決まりだけを取り出す。"""
    divider = "\n様式\n" if language == "ja" else "\nLayout\n"
    rules, items = template.split(divider)
    headings = HEADINGS[language]
    sections = items.split("\n\n")
    omitted = [h.strip("【】").casefold() for i, h in enumerate(headings) if i not in fields]
    if 2 not in fields:
        omitted.append("担当" if language == "ja" else "owner")
    rules = [line for line in rules.splitlines() if not line.lstrip("・- ").casefold().startswith(tuple(omitted))]
    if fields == TOPICS:
        rules.append(
            "・この区間は会議の一部。決定・作業・保留・次回は別に記録する。結論や担当の再掲は避ける。"
            "報告の中身、背景、手順、提案の理由や懸念を残す。共通の説明は一度にまとめ、件ごとの違いを短く書く。"
            "完了済みの報告も含め、金額・件数・日付を対象と組にして最後の発言まで拾う。質問と提案を区別する"
            if language == "ja" else
            "- This is part of a meeting. Decisions, tasks, open issues and the next meeting are recorded separately. "
            "Avoid repeating conclusions and assignments. Keep facts, background, procedures, reasons and concerns. "
            "Group shared details and list differences. Include amounts, counts and dates with their subjects through "
            "the final statement, even for completed work. Distinguish questions from proposals"
        )
    rules.append("・下の欄だけを書く。他の欄を追加しない" if language == "ja"
                 else "- Write only the sections below. Do not add other headings")
    return "\n".join(rules) + "\n" + divider + "\n\n".join(sections[i] for i in fields)


# 数字、日付、依頼や文を含みうるものは削らず、短い題名だけを伴う定型句に限る。
EMPTY_JA = re.compile(r"(?:[ァ-ヶー一-龠・]{1,24}の件(?:について)?の?)?(?:報告|説明|共有)があった[。.]?")
EMPTY_EN = re.compile(r"an? (?:report|update) was given\.?", re.I)
KEEP = re.compile(r"[\d〇零一二三四五六七八九十百千万億兆年月日時週曜春夏秋冬依頼要請求願指示締切]|"
                  r"request|ask|please|need|must|due|deadline|day|week|month|year|jan|feb|mar|apr|may|jun|jul|aug|sep|oct|nov|dec", re.I)
TIME = re.compile(r"\[\d+:\d\d:\d\d\]")
DECORATION = " \t#*_~`【】［］[]()（）「」『』◆■●★-=：:・>"


def _empty(line, topic):
    text = TIME.sub("", line).strip(" ・-•")
    if KEEP.search(text) or KEEP.search(topic):
        return False
    if EMPTY_JA.fullmatch(text) or EMPTY_EN.fullmatch(text):
        return True
    # 題名そのものを繰り返しただけと分かる場合。たとえば「故障の報告」は一律には消さない。
    topic = topic.casefold()
    return text.rstrip("。.").casefold() in (
        topic + "の報告があった", topic + "について報告があった", topic + "について話し合われた",
        topic + " was discussed", "an update was given on " + topic,
    )


def _heading(line, headings):
    # Markdown や番号が付く場合と「【次回】なし」「Next meeting: None」も受け取る。
    bare = re.sub(r"^\d+[.、．)]\s*", "", line.lstrip(DECORATION)).lstrip(DECORATION)
    for i, name in enumerate(headings):
        title = name.strip("【】")
        if not bare.casefold().startswith(title.casefold()):
            continue
        tail = bare[len(title):]
        if not tail.strip(DECORATION):
            return i, ""
        inline = re.match(r"[ *_]*[】］:：\]][ *_:：]*", tail)
        if inline:
            return i, tail[inline.end():]
    return None, line


def _same_topic(left, right):
    short, long = sorted((left, right), key=len)
    if len(short) < 4 or short not in long:
        return False
    before, _, after = long.partition(short)
    # 否定、対象の追加、別の回や年度を表す修飾はまとめない。
    if re.search(r"以外|除く|対象外|別件|中止|廃止|未|非|反対|\d|\b(?:except|excluding|not|non)\b", before + " " + after):
        return False
    if re.search(r"[a-z]$", before) or re.match(r"[a-z]", after):
        return False
    if after.startswith(("と", "及び", "・", "、", " and ")) or before.endswith(("と", "及び", "・", "、", " and ")):
        return False
    # 見出し末尾の「方針」「状況」など、内容の種類を示す語は長さから引く。
    suffix = re.search(r"(方針|方法|手順|状況|計画|概要|について)$", after)
    length = len(long) - (len(suffix[0]) if suffix else 0)
    return len(short) >= 0.6 * length


def _topic_key(topic, known):
    key = " ".join(unicodedata.normalize("NFKC", topic).casefold().split())
    if key in known or len(key) < 4:
        return key
    matches = [other for other in known if _same_topic(key, other)]
    return matches[0] if len(matches) == 1 else key


def _add_point(points, line):
    # 見出しをまとめたとき、文末の句点や根拠時刻だけが違う行は時刻を合わせて残す。
    content = re.sub(r"(?: *\[\d+:\d\d:\d\d\])+$", "", line)
    key = content.rstrip("。. ")
    if key not in points:
        points[key] = line
        return
    for stamp in TIME.findall(line[len(content):]):
        if stamp not in points[key]:
            points[key] += " " + stamp


class Document:
    def __init__(self, language):
        self.headings = HEADINGS[language]
        self.none = "なし" if language == "ja" else "None"
        self.sections = [[] for _ in self.headings]
        self.topics = {}

    def add(self, answer, fields):
        # 頼んでいない欄が混じっても前の欄に入れない。単独の議題欄は見出し抜けも受け取る。
        current = fields[0]
        topic = key = ""
        for raw in answer.splitlines():
            line = raw.strip()
            if not line or line.startswith("```"):
                continue
            head, line = _heading(line, self.headings)
            if head is not None:
                current, topic, key = head, "", ""
                if not line:
                    continue
                raw = line
            if current not in fields:
                continue
            if current == 4 and (line.startswith(("■", "### ")) or re.fullmatch(r"【[^】]+】", line)):
                topic = line.strip(DECORATION)
                key = _topic_key(topic, self.topics)
                continue
            if re.fullmatch(r"【[^】]+】", line):
                current = None
                continue
            if line.strip(DECORATION + "。.•").casefold() in ("", "なし", "none"):
                continue
            if current == 4:
                if _empty(line, topic):
                    continue
                _, points = self.topics.setdefault(key, (topic, {}))
                _add_point(points, line)
                continue
            rows = self.sections[current]
            item = line if line.startswith(("・", "-", "•")) else raw.rstrip()
            if item not in rows:
                rows.append(item)

    def render(self):
        rows = []
        for topic, items in self.topics.values():
            if topic:
                rows.append("■" + (" " if self.none == "None" else "") + topic)
            rows.extend(items.values())
        self.sections[4] = rows
        return "\n\n".join(head + "\n" + ("\n".join(items) or self.none)
                            for head, items in zip(self.headings, self.sections))
