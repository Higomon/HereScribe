"""標準の議事録。指定した欄だけを書かせ、見出しと議題の並びはここで決める。"""

from bisect import bisect_right
from difflib import SequenceMatcher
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
TASKS = {
    "ja": "・口頭の引き受けは条件も書き、相手への確認依頼は別の作業にする。",
    "en": "- Keep spoken commitments with their conditions. List requested checks separately.",
}
ACTION_RULE = {
    "ja": "・決定は今後のやり方・条件・採否への最終合意。作業そのものや渡し方は今後の対応へ。分担を決めたら各人の作業も書く。小さな依頼も対象・相手が違えば別の行にする。許可が条件なら、許可を確かめる側の確認作業も必ず別の1行にする。発言にない作業や担当は作らない。",
    "en": "- Decisions are final agreements on future practice, conditions or adoption. Put tasks and handoffs under ACTION ITEMS. Also list each person's work under an agreed division of duties. Give even small requests separate lines for different objects or recipients. When permission is a condition, always give the responsible party's permission check its own line. Do not invent tasks or owners.",
}
PRIVATE = {
    "ja": "・私生活（家族・収入・健康）や人柄・人事のうわさは省く。小さな連絡は残す。",
    "en": "- Omit private family, income and health matters and personal or staffing gossip. Keep minor notices.",
}
DETAIL = {
    "ja": "・全体で4000字以内。頼みごと、日付、金額、件数は、小さいものも落とさない。「しない」方針や理由、手順も残す。同じ件のやりとりは件名を付けて短くまとめ、共通の事情は一度だけ書く。該当なしなら「なし」\n・出力は上の5列のメモだけ。議事録はまだ書かない。各行は短い語句で、発言の言い回しや重複を省く",
    "en": '- Keep even minor requests, dates, amounts and counts. Include decisions not to act, reasons and steps. Combine nearby requests and replies on the same matter in one short line naming the subject. Avoid repeating common details. Use at most 4000 characters in total. If empty, write only "None". Output only concise five-column notes in phrases. Do not write the minutes yet.',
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
    if 2 in fields:
        rules.extend((TASKS[language], ACTION_RULE[language], PRIVATE[language]))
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


TURN = re.compile(r"^\[(\d{1,4}:[0-5]\d:[0-5]\d)\](?:[ \t]+[^\n]*[：:][ \t]*$)?", re.M)
NOTE = re.compile(r"^([ \t・*-]*\[?)(\d{1,4}:[0-5]\d:[0-5]\d)(\]?[ \t]*[|｜][^|｜\n]*[|｜]([^|｜\n]+))", re.M)
NEGATIVE = re.compile(r"ない|なし|ません|中止|禁止|不可|不要|\b(?:no|not|never|without)\b|n't\b")


def _seconds(label):
    h, m, s = map(int, label.split(":"))
    return h * 3600 + m * 60 + s


def _supported(content, speech):
    """種類・担当・期限の一致を根拠にせず、内容欄を発言の一文と照合する。"""
    content = unicodedata.normalize("NFKC", content).casefold()
    words = re.sub(r"\W", "", content)
    if len(words) < 4:
        return False
    numbers = re.findall(r"\d+(?:\.\d+)?", content)
    negative = NEGATIVE.findall(content)
    speech = unicodedata.normalize("NFKC", speech).casefold()
    # 共通の述語が長くても、内容の書き出しが発言にないときは別件とみなす。
    if words[:3] not in re.sub(r"\W", "", speech):
        return False
    for sentence in re.split(r"[。！？!?\n]|\.(?=\s)", speech):
        if negative != NEGATIVE.findall(sentence):
            continue
        if numbers and numbers != re.findall(r"\d+(?:\.\d+)?", sentence):
            continue
        source = re.sub(r"\W", "", sentence)
        if words in source:
            return True
        # 言い回しが変わっても、同じ順で連続して一致する部分が内容の大半を占める場合だけ。
        if 10 <= len(words) <= 512 and len(source) >= 8:
            blocks = SequenceMatcher(None, words, source).get_matching_blocks()
            matched = sum(block.size for block in blocks if block.size >= 3)
            if matched >= 8 and matched * 3 >= len(words) * 2:
                return True
    return False


class TurnTimes:
    """発言を分割する前の本文に戻って、抜き出しの先頭時刻だけを照合する。"""

    def __init__(self, body):
        self.body = body
        self.turns = list(TURN.finditer(body))
        self.times = [_seconds(turn[1]) for turn in self.turns]
        if self.times != sorted(self.times):
            self.times = []

    def align(self, notes, start, end):
        def adjust(match):
            at = _seconds(match[2])
            i = bisect_right(self.times, at) - 1
            # 次の開始時刻がなければ、その発言の途中かどうかは判断できない。
            if i < 0 or i + 1 >= len(self.times) or at == self.times[i]:
                return match[0]
            turn, following = self.turns[i:i + 2]
            if turn.end() >= end or following.start() <= start:
                return match[0]
            if not _supported(match[4], self.body[turn.end():following.start()]):
                return match[0]
            return match[1] + turn[1] + match[3]

        return NOTE.sub(adjust, notes)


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


# 議題だけを頼んでも、最後に別の欄を短い名前で書き直すことがある。
FIELD_NAMES = {
    "概要", "決まり", "決定", "決定事項", "作業", "今後の対応", "保留", "保留事項", "次回",
    "overview", "decisions", "decision", "tasks", "actions", "action items", "open issues", "pending",
    "pending items", "next meeting",
}


def _field_name(line):
    bare = re.sub(r"^\d+[.、．)]\s*", "", line.strip(DECORATION))
    return bare.strip(DECORATION).casefold()


def _topic_tail(lines):
    """通常の議題が続くなら、途中の「■作業」などはそのまま議題として扱う。"""
    start = None
    has_points = False
    for i, raw in enumerate(lines):
        line = raw.strip()
        if not line or line.startswith("```"):
            continue
        name = _field_name(line)
        if name in FIELD_NAMES:
            if has_points and start is None:
                start = i
        elif line.startswith(("■", "### ")) or re.fullmatch(r"【[^】]+】", line) or name in ("topics", "議題ごとの要点"):
            start = None
            has_points = False
        else:
            has_points = True
    return start


def _point(line):
    # 番号・箇条書き・文末の句点を除く。根拠時刻は本文と別に比較する。
    line = re.sub(r"^(?:[・•]|[-*]\s+|\d+[.、．)](?!\d)\s*(?=\S))\s*", "", line.strip())
    text = unicodedata.normalize("NFKC", TIME.sub("", line)).rstrip("。. ")
    return text, frozenset(TIME.findall(line))


ACTION = re.compile(r"(.+?)\s*\|\s*(?:担当|Owner):\s*([^|]+?)\s*\|\s*(?:期限|Due):\s*([^|]+)")


def _without_fields(text, owner, due):
    """比較先の一行と同じ担当・期限が、文末や文中に移った場合だけ取り除く。"""
    for value in (owner + "、" + due, owner, due):
        suffixes = ("(" + value + ")", ":" + value, " " + value)
        suffix = next((s for s in suffixes if text.endswith(s)), None)
        if suffix:
            text = text.removesuffix(suffix).rstrip()
            break
    endings = ("までに", "まで", "に") if due.endswith("中") else ("までに", "まで")
    for ending in endings:
        phrase = due + ending
        if phrase in text:
            return text.replace(phrase, "", 1)
    return text.removesuffix(" by " + due)


def _covered(extra, row):
    text, times = extra
    other, stamps = row
    if times and stamps and times != stamps:
        return False
    if text == other:
        return True
    if NEGATIVE.findall(text.casefold()) != NEGATIVE.findall(other.casefold()):
        return False

    # 担当・期限も含めて同じ行で裏付ける。別の行から補わない。
    action = ACTION.fullmatch(other)
    if action:
        other, owner, due = action.groups()
        text = _without_fields(text, owner, due)
        if text == other:
            return True

    # 括弧の理由や「件名：次回」と「件名は次回」。語は省かない。
    detail = re.fullmatch(r"(.+?)\(([^()]+)\)\s*(.*)", text)
    if detail:
        text = detail[1] + ":" + detail[2] + detail[3]
    with_particle = text.replace(":", "は", 1)
    if text == other or with_particle == other:
        return True
    if not times or not stamps:  # 時刻で裏付けられないときは、表記をそろえた完全一致まで。
        return False

    # 同じ時刻でも別件はある。語の一致率だけでは消さず、差を説明できる形に限る。
    if detail and detail[3] and other.startswith(with_particle + "に"):
        return True
    if action:
        # 「…を担当者にお願いする」。依頼する動作も本文中にすでにある場合に限る。
        for ending in ("にお願いする", "に依頼する"):
            prefix = text.removesuffix(owner + ending)
            if prefix != text and prefix.endswith("を") and other.startswith(prefix):
                verb = other[len(prefix):]
                if len(verb) >= 2 and verb in prefix:
                    return True
    # 主格の「が」の有無だけが違う場合。
    return len(other) == len(text) + 1 and any(
        other[:i] + other[i + 1:] == text for i, c in enumerate(other) if c == "が"
    )


class Document:
    def __init__(self, language):
        self.headings = HEADINGS[language]
        self.none = "なし" if language == "ja" else "None"
        self.sections = [[] for _ in self.headings]
        self.topics = {}
        self.extra = []
        self.changes = {"off": [], "move": [], "repeat": []}
        self.reviewed = None

    def add(self, answer, fields):
        # 頼んでいない欄が混じっても前の欄に入れない。単独の議題欄は見出し抜けも受け取る。
        current = fields[0]
        topic = key = ""
        lines = answer.splitlines()
        tail = _topic_tail(lines) if fields == TOPICS else None
        for i, raw in enumerate(lines):
            line = raw.strip()
            if not line or line.startswith("```"):
                continue
            if tail is not None and i >= tail:
                name = _field_name(line)
                if name not in FIELD_NAMES and name.strip("。.•") not in ("", "なし", "none"):
                    self.extra.append(line)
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

    def draft(self):
        rows = []
        for topic, items in self.topics.values():
            if topic:
                rows.append("■" + (" " if self.none == "None" else "") + topic)
            rows.extend(items.values())
        if self.extra:
            # 後から別の区間で出る内容とも照合。独自の行を決定や依頼と決めつけない。
            known = {_point(line) for i in CORE for line in self.sections[i]}
            known.update(_point(line) for _, items in self.topics.values() for line in items.values())
            extra = []
            seen = set()
            for line in self.extra:
                point = _point(line)
                if point[0] and point not in seen and not any(_covered(point, row) for row in known):
                    extra.append(line)
                    seen.add(point)
            if extra:
                rows.append("■補足" if self.none == "なし" else "■ Additional points")
                rows.extend(extra)
        sections = self.sections.copy()
        sections[4] = rows
        return sections

    def render(self):
        sections = self.reviewed or self.draft()
        return "\n\n".join(head + "\n" + ("\n".join(items) or self.none)
                            for head, items in zip(self.headings, sections))
