"""ノートの題名。

ボイスレコーダーの「R20260613-160055」のような名前では、あとで中身が分からない。機械が付けた名前のときだけ、
文字起こしのあとに「2026-12-26 業務）展示会への出張」のような題名を、この PC の AI で付ける。
人が付けた名前は変えない。題名は音声のファイル名や通知のメールにも出るので、人や会社の名前を入れさせない。
"""

import re
import time

import ollama

STAMP = re.compile(r"(?<!\d)(20\d\d)[-_.]?(\d\d)[-_.]?(\d\d)[-_ T]*(\d\d)[-_.:]?(\d\d)(?:[-_.:]?(\d\d))?(?!\d)")
MACHINE = re.compile(
    r"(?:[A-Z]{1,5}|rec|dic|voice|audio|record(?:ing)?|new recording|録音|新規録音|音声|ボイス(?:メモ)?)?[\d\s_.\-()]*", re.I
)
DAY = re.compile(r"(\d{4}-\d\d-\d\d)[\s_]*")
SAMPLE = 9000  # 長い録音は、全体から均等に抜き出して読ませる
PIECES = 12
LONGEST = dict(ja=14, en=40)
SIDES = dict(ja=dict(B="業務）", P="私事）"), en=dict(B="Work - ", P="Private - "))
ASK = dict(
    ja="録音の文字起こしを読み、あとで一覧から見つけるための題名を付ける。\n\n【文字起こし】\n{body}\n【文字起こし終わり】\n\n"
    "2行だけ出力。説明は書かない。\n"
    "1行目：B（業務の話が中心）、P（私的な話が中心）、U（決められない）のどれか1文字。\n"
    "2行目：何があったかを表す題名。10文字以内の体言止め。例：展示会への出張、室長会議、ディズニーランド\n"
    "いちばん長く話している事柄か、出かけた先を選ぶ。文字起こしに無いことは書かない。"
    "人の名前、会社や顧客の名前、病名、日付、記号は入れない。",
    en="Read the transcript of a recording and give it a title that makes it easy to find in a list.\n\n[Transcript]\n{body}\n"
    "[End of transcript]\n\nOutput exactly two lines, no explanations.\n"
    "Line 1: one letter. B (mostly work), P (mostly private) or U (cannot tell).\n"
    "Line 2: what happened, in at most 5 words. Examples: Trip to trade show, Managers' meeting, Disneyland\n"
    "Pick the main topic or the place visited. Only what the transcript says. "
    "No names of people, companies or customers, no illnesses, no dates, no symbols.",
)


def recorded(name):
    """ファイル名にある録音の日時。なければ None。"""
    found = STAMP.search(name)
    if not found:
        return None
    try:
        parts = time.strptime(" ".join(p or "00" for p in found.groups()), "%Y %m %d %H %M %S")
        return time.mktime(parts)
    except (ValueError, OverflowError):
        return None


def mechanical(stem):
    return bool(MACHINE.fullmatch(stem.strip()))


def sample(text):
    if len(text) <= SAMPLE:
        return text
    size, step = SAMPLE // PIECES, len(text) / PIECES
    return "\n…\n".join(text[int(i * step) : int(i * step) + size] for i in range(PIECES))


def think(model, text, language="ja"):
    """(業務か私事か, 題名)。使える答えがなければ、どちらも空。"""
    if not text.strip():
        return "", ""
    answer, _ = ollama.generate(model, ASK[language].replace("{body}", sample(text)), limit=200)
    lines = [line.strip() for line in answer.splitlines() if line.strip()]
    if len(lines) < 2 or not re.match(r"[BPU]\b", lines[0]):
        return "", ""
    words = re.sub(r"[\x00-\x1f/\\:*?\"<>|「」『』【】。．]", "", lines[1]).strip(" 　.-")
    if not 0 < len(words) <= LONGEST[language]:
        return lines[0][0], ""
    return lines[0][0], words


def compose(when, side, words, language="ja"):
    day = time.strftime("%Y-%m-%d", time.localtime(when))
    return f"{day} {SIDES[language].get(side, '')}{words}" if words else day


def file_stem(j):
    """書き出すファイルの名前。日付_時刻_題名。題名の頭の日付とは重ねない。"""
    when = time.localtime(j.get("recorded") or j["created"])
    title = j["name"].rpartition(".")[0]
    day, found = time.strftime("%Y-%m-%d", when), DAY.match(title)
    if found:
        day, title = found[1], title[found.end() :]
    return "_".join(filter(None, (day, time.strftime("%H%M", when), title[:80])))
