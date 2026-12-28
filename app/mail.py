"""自動で取り込んだ録音が終わったことを、メールで知らせる。

利用者が画面でオンにしたときだけ動く。送るのは、利用者が決めた文面だけ。録音、本文、文書は送らない。
パスワードは OS の保管庫（キーチェーンなど）に置き、設定のファイルには書かない。
"""

import contextlib
from email.message import EmailMessage
import hashlib
import html
import json
import os
import re
import secrets
import smtplib
import ssl
import sys
import threading
import time
from typing import NamedTuple

import config
import jobs
import remote
import reports
import system

STORE = config.HOME / "mail.json"
HOST, PORT = "smtp.gmail.com", 465
SECRET = "local-transcribe-mail"
POLL = 5
RETRY = 300
ADDRESS = re.compile(r"[A-Za-z0-9._%+-]{1,64}@[A-Za-z0-9-]+(\.[A-Za-z0-9-]+)+")
PASSWORD = re.compile(r"[A-Za-z0-9]{16}")  # Google の「アプリ パスワード」の形
REFUSED = "Gmail にログインできません。アドレスとアプリ パスワードを確かめてください。"
UNSENT = "メールを送れませんでした。インターネットの接続を確かめてください。"
NO_SECRET = "アプリ パスワードを保存できませんでした。もう一度入力してください。"
# 文面に差し込めるもの。英語の画面では、右の名前で出す。どちらの名前でも使える。
FIELDS = {
    "日付": "date",
    "時刻": "time",
    "件数": "count",
    "失敗": "failed",
    "ファイル名": "files",
    "文書名": "documents",
    "リンク": "links",
    "題名とリンク": "titled links",
    "アドレス": "address",
}
URL = re.compile(r"http://[^\s<>\"]+")
NOTE = "#note-"  # この後ろにノートの番号。# の後ろは通信に出ず、登録済みの端末でしか開けない
TEMPLATES = dict(
    ja=[
        dict(
            name="件数だけ",
            subject="文字起こし完了（{件数}件）",
            body="文字起こしが終わりました。\n\n完了　{件数}件\n失敗　{失敗}件",
        ),
        dict(
            name="開くリンクつき",
            subject="文字起こし完了（{件数}件）",
            body="{日付} {時刻} に文字起こしが終わりました。\n\n完了　{件数}件\n失敗　{失敗}件\n\n登録済みの端末で開く\n{リンク}",
        ),
        dict(
            name="題名とリンクつき",
            subject="文字起こし完了（{件数}件）",
            body="{日付} {時刻} に文字起こしが終わりました。\n\n完了　{件数}件\n失敗　{失敗}件\n\n登録済みの端末で開く\n{題名とリンク}",
        ),
        dict(
            name="ファイル名つき",
            subject="文字起こし完了：{日付}（{件数}件）",
            body="{日付} {時刻} に文字起こしが終わりました。\n\n録音\n{ファイル名}\n\n作った文書\n{文書名}\n\n失敗　{失敗}件",
        ),
    ],
    en=[
        dict(
            name="Count only",
            subject="Transcription finished ({count})",
            body="Your transcription is ready.\n\nFinished: {count}\nFailed: {failed}",
        ),
        dict(
            name="With a link",
            subject="Transcription finished ({count})",
            body="Transcription finished on {date} at {time}.\n\nFinished: {count}\nFailed: {failed}\n\nOpen on a registered device\n{links}",
        ),
        dict(
            name="With titles and links",
            subject="Transcription finished ({count})",
            body="Transcription finished on {date} at {time}.\n\nFinished: {count}\nFailed: {failed}\n\nOpen on a registered device\n{titled links}",
        ),
        dict(
            name="With file names",
            subject="Transcription finished: {date} ({count})",
            body="Transcription finished on {date} at {time}.\n\nRecordings\n{files}\n\nDocuments\n{documents}\n\nFailed: {failed}",
        ),
    ],
)
lock = threading.RLock()
state = dict(on=False, account="", to="", **{k: TEMPLATES["ja"][0][k] for k in ("subject", "body")})
problem = ""
again = 0.0  # 送れなかったとき、次に試す時刻
turn = secrets.randbelow(2**40)  # アカウント、宛先、パスワードを変えるたびに進む。起動し直したあとで、前と同じ番号にならない


def load():
    with lock, contextlib.suppress(OSError, ValueError):
        state.update(json.loads(STORE.read_text(encoding="utf-8")))


def save():
    tmp = STORE.with_suffix(".tmp")
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8") as f:
        json.dump(state, f, ensure_ascii=False)
    system.swap(tmp, STORE)


def fill(text, values, line):
    """{件数} などを置き換える。知らない名前は、そのまま残す。"""
    names = {**{k: k for k in FIELDS}, **{v: k for k, v in FIELDS.items()}}

    def put(m):
        if m[1] not in names:
            return m[0]
        value = values[names[m[1]]]
        if isinstance(value, list):
            return "、".join(value) if line else "\n".join("・" + v for v in value) or "－"
        return str(value)

    return re.sub(r"\{([^{}\n]{1,20})\}", put, text)


class Letter(NamedTuple):
    """1 通ぶんの設定の控え。送っている間に設定が変わっても、宛先やアカウントが混ざらない。"""

    account: str
    to: str
    subject: str
    body: str
    on: bool
    turn: int

    def compose(self, values):
        subject = re.sub(r"\s+", " ", fill(self.subject, values, True)).strip()
        return subject[:200], fill(self.body, values, False)


def current():
    with lock:
        return Letter(**{k: state[k] for k in ("account", "to", "subject", "body", "on")}, turn=turn)


def pointed(rows, address):
    """ノートを直接開くリンク。(録音の日時で見分けるもの, 題名で見分けるもの)。どちらを送るかは、利用者が文面で選ぶ。"""
    dated, titled = [], []
    for key, when, name in rows:
        t, link = time.localtime(when), f"　{address}{NOTE}{key}" if address else ""
        dated.append(f"{t.tm_mon}/{t.tm_mday} {t.tm_hour:02}:{t.tm_min:02}{link}")
        titled.append(name.rpartition(".")[0] + link)
    return dated if address else [], titled


def row_of(j, name=None):
    return j["id"], j.get("recorded") or j["created"], name or j["name"]


def named(url, language):
    names = ("ノートを開く", "HereScribeを開く") if language == "ja" else ("Open the note", "Open HereScribe")
    return names[NOTE not in url]


def dressed(body, language="ja"):
    """HTML の本文。名前だけの宛先はリンクにならないメールソフトがあるので、こちらで付ける。"""
    link = lambda m: f'<a href="{m[0]}">{named(m[0], language)}</a>'
    return "<p>" + URL.sub(link, html.escape(body, quote=False)).replace("\n", "<br>\n") + "</p>"


def spoken(body):
    return "ja" if re.search(r"[ぁ-んァ-ヶ一-龠]", body) else "en"


def values_of(done, failed, files, documents, address, links=((), ())):
    now = time.localtime()
    return {
        "日付": f"{now.tm_year}/{now.tm_mon}/{now.tm_mday}",
        "時刻": time.strftime("%H:%M", now),
        "件数": done,
        "失敗": failed,
        "ファイル名": files,
        "文書名": documents,
        "リンク": list(links[0]),
        "題名とリンク": list(links[1]),
        "アドレス": address or "－",
    }


def sample():
    """画面の例と、テスト送信の中身。リンクは、試せるよう、いちばん新しい本物のノートにする。

    題名は架空のもの。テスト送信で、本物の題名を外に出さない。
    """
    address = remote.entrance()
    with jobs.lock:
        ready = [j for j in jobs.store.all() if j["state"] == "done"]
        rows = [row_of(j, "2026-12-26 業務）会議.mp3") for j in sorted(ready, key=lambda j: -j["created"])[:1]]
    links = pointed(rows, address)
    return values_of(1, 0, ["会議.mp3"], [reports.NAMES["workday"]], address, links)


def rehearse(seen=None):
    """テスト送信。seen は、見せたときの stamp()。その後に変わっていれば、送らずに None を返す。本物の知らせと取り違えないよう、件名と本文の頭に書く。"""
    with lock:
        if not ready() or seen not in (None, stamp()):
            return None
        letter = current()
    title, first = ("【テスト】", "テスト送信（件数とファイル名は見本）") if spoken(letter.body) == "ja" else ("[Test] ", "Test email (the count and file names are samples)")
    return attempt(sample(), letter._replace(subject=title + letter.subject, body=f"{first}\n\n{letter.body}"))


def send(values, letter):
    subject, body = letter.compose(values)
    message = EmailMessage()
    message["Subject"], message["From"], message["To"] = subject, letter.account, letter.to
    message.set_content(body)
    message.add_alternative(dressed(body, spoken(letter.body)), subtype="html")
    password = system.read_secret(SECRET, letter.account)
    if not password:
        raise smtplib.SMTPAuthenticationError(535, b"")
    # local_hostname を渡さないと、この機械の名前が相手に伝わる。
    with smtplib.SMTP_SSL(HOST, PORT, "localhost", timeout=30, context=ssl.create_default_context()) as s:
        s.login(letter.account, password)
        s.send_message(message)


def attempt(values, letter=None):
    """送る。戻り値は送れたか。送っている間に設定が変わったら、古い設定での成否は画面に出さない。"""
    global problem, again
    letter, trouble = letter or current(), ""
    try:
        send(values, letter)
    except smtplib.SMTPAuthenticationError:
        trouble = REFUSED
    except (OSError, smtplib.SMTPException) as exc:
        print("メール:", type(exc).__name__, file=sys.stderr, flush=True)
        trouble = UNSENT
    with lock:
        if letter.turn == turn:
            problem, again = trouble, time.monotonic() + RETRY if trouble else 0.0
    return not trouble


def finished(j):
    return j["state"] in ("failed", "stopped") and j["kind"] == "speech" or (
        j["state"] in ("done", "failed", "stopped") and not j.get("plan")
    )


def step():
    """自動で取り込んだ録音が、予定した文書まで全部終わったら、まとめて 1 通送る。"""
    letter = current()
    with jobs.lock:
        # 文書を残して止めてあるものは、再開して終わってから知らせる。ほかの録音の知らせは待たせない
        rows = [j for j in jobs.store.living() if j.get("notify") and not (j["state"] == "stopped" and j["kind"] != "speech" and j.get("plan"))]
        if not rows:
            return
        if not letter.on:
            for j in rows:
                if finished(j):
                    jobs.update(j, notify=False)  # オンにする前に終わった分は、あとから知らせない
            return
        if not all(map(finished, rows)) or time.monotonic() < again:
            return
        done = [j for j in rows if j["state"] == "done"]
        documents = {
            r["name"] for j in done for kind, r in j.get("records", {}).items() if kind not in ("split", *reports.PARTS)
        }
        address = remote.entrance()
        links = pointed(map(row_of, done), address)
        values = values_of(len(done), len(rows) - len(done), [j["name"] for j in rows], sorted(documents), address, links)
    if not attempt(values, letter):
        return
    with jobs.lock:
        for j in rows:
            jobs.store.change(j, notify=False)


def tells_names(text):
    """題名・ファイル名・文書名を送る文面か。"""
    return any("{" + word + "}" in text for name in ("ファイル名", "文書名", "題名とリンク") for word in (name, FIELDS[name]))


def ready():
    return bool(state["account"] and state["to"] and system.read_secret(SECRET, state["account"]))


def view():
    with lock:
        subject, body = current().compose(sample())
        return dict(
            state,
            turn=turn,
            seen=stamp(),
            password=bool(state["account"] and system.read_secret(SECRET, state["account"])),
            problem=problem,
            refused=problem == REFUSED,
            reachable=bool(remote.entrance()),
            preview=dict(subject=subject, body=URL.sub(lambda m: named(m[0], spoken(state["body"])), body)),
            templates=TEMPLATES,
            fields=dict(ja=list(FIELDS), en=list(FIELDS.values())),
        )


def stamp():
    """今の設定の印。宛先や文面を見せて了解を得たあとで、変わったことに気づくため。"""
    with lock:
        return hashlib.sha256(json.dumps([turn, state], sort_keys=True).encode()).hexdigest()[:16]


def change(data, seen=None):
    """画面で入力したもの。形が違えば ValueError。seen は、見せたときの stamp()。その後に変わっていれば、変えずに False を返す。"""
    global problem, again, turn
    fresh = {}
    for key, size in (("subject", 200), ("body", 4000)):
        if key in data:
            if not isinstance(data[key], str) or not 0 < len(data[key].strip()) <= size:
                raise ValueError
            fresh[key] = data[key]
    for key in ("account", "to"):
        if key in data:
            text = data[key].strip() if isinstance(data[key], str) else None
            if text is None or text and not ADDRESS.fullmatch(text):
                raise ValueError
            fresh[key] = text
    password = data.get("password")
    if password is not None:
        password = re.sub(r"\s", "", password) if isinstance(password, str) else ""
        if not PASSWORD.fullmatch(password):
            raise ValueError
    with lock:
        if seen not in (None, stamp()):
            return False
        before, old = state["account"], dict(state)
        if {"account", "to"} & fresh.keys() or password:
            turn += 1
        state.update(fresh)
        if state["account"] and not state["to"]:
            state["to"] = state["account"]
        if password and state["account"]:
            system.keep_secret(SECRET, state["account"], password)
            if system.read_secret(SECRET, state["account"]) != password:
                problem = NO_SECRET
                return True
        if {"account", "to"} & fresh.keys() or password:
            problem, again = "", 0.0
        if "on" in data or not ready():
            state["on"] = data.get("on", state["on"]) is True and ready()
        try:
            save()
        except OSError:
            state.update(old)  # 保存できていない宛先に、送らない
            raise
        if before and before != state["account"]:
            system.drop_secret(SECRET, before)
        return True


def forget(seen=None):
    """アカウントとパスワードを消す。seen は、見せたときの turn。その後に変わっていれば、消さずに False を返す。"""
    global problem, turn
    with lock:
        if seen not in (None, turn):
            return False
        if state["account"]:
            system.drop_secret(SECRET, state["account"])
            if system.read_secret(SECRET, state["account"]):
                raise OSError("パスワードを消せません")
        turn += 1
        state.update(on=False, account="", to="")
        problem = ""
        save()
        return True


def run():
    load()

    def loop():
        while not jobs.shutdown.is_set():
            try:
                step()
            except (OSError, ValueError, KeyError) as exc:
                print("メール:", type(exc).__name__, file=sys.stderr, flush=True)
            jobs.shutdown.wait(POLL)

    threading.Thread(target=loop, daemon=True).start()
