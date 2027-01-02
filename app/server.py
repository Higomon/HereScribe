"""この Mac の Web 画面の受付。

127.0.0.1 以外では待ち受けない。外からは Tailscale を通した登録済みの端末だけが届く
（remote.py、docs/SECURITY.md）。
"""

import argparse
import base64
import contextlib
import hashlib
import http.cookies
import json
import mimetypes
import os
from pathlib import Path
import re
import secrets
import signal
import socket
import subprocess
import sys
import threading
import time
import traceback
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import unquote

import segno

sys.path.insert(0, str(Path(__file__).resolve().parent))
import all_settings
import audio_files
import audio_place
import auto
import backup
import bytecode
import config
import dictionary
import formats
import jobs
import listening
import llm
import login_start
import mail
import make_launcher
import note_archive
import note_search
import note_service
import ollama
import remote
import remote_devices
import reports
import setup_ollama
import system
import update

STATIC = config.APP / "static"
PAGES = {
    "/": "index.html",
    "/app.css": "app.css",
    "/app.js": "app.js",
    "/i18n.js": "i18n.js",
    "/notes.js": "notes.js",
    "/tags.js": "tags.js",
    "/documents.js": "documents.js",
    "/redo.js": "redo.js",
    "/materials.js": "materials.js",
    "/formats.js": "formats.js",
    "/backup.js": "backup.js",
    "/sounds.js": "sounds.js",
    "/tip.js": "tip.js",
    "/settings.js": "settings.js",
    "/automation.js": "automation.js",
    "/mail.js": "mail.js",
    "/search.js": "search.js",
    "/llm.js": "llm.js",
    "/icon.png": "icon.png",
}
ORIGIN = f"http://127.0.0.1:{config.values['port']}"
OPENER = config.HOME / "open.html"
# 起動ごとに作り直す。entry は開始コマンドから渡す鍵、session はブラウザの cookie。
entry = secrets.token_hex(32)
session = secrets.token_hex(32)
SHEET_STYLE = (
    ":root{color-scheme:light dark}body{margin:0;min-height:100dvh;display:grid;place-items:center;"
    "font-family:system-ui,sans-serif;background:light-dark(#fff,#1c1d20);color:light-dark(#1f1f1f,#f1f1f1)}"
    "main{max-width:420px;padding:32px}h1{margin:0;font-size:24px;line-height:1.4;}"
    "p{margin:10px 0 0;font-size:15px;line-height:1.6;color:light-dark(#666,#a3a4a8)}"
)
CSP = (
    f"style-src 'self' 'sha256-{base64.b64encode(hashlib.sha256(SHEET_STYLE.encode()).digest()).decode()}'; "
    "default-src 'self'; img-src 'self' data:; media-src 'self' blob:; object-src 'none'; "
    "base-uri 'none'; frame-ancestors 'none'; form-action 'none'"
)
def sheet(ja, en):
    """文だけの画面。（日本語, 英語）を返す。"""
    return [
        f'<!doctype html><html lang="{lang}"><meta charset="utf-8"><meta name="viewport" content="width=device-width">'
        f"<title>{title}</title><style>{SHEET_STYLE}</style><main><h1>{title}</h1><p>{text}</p></main>".encode()
        for lang, (title, text) in (("ja", ja), ("en", en))
    ]


# 持ち主の端末でないとき。何のソフトかは書かない。
STRANGER = sheet(
    ("この端末からは開けません", "Tailscale に、サーバーと同じアカウントでログインしてください（タグ付きの端末は使えません）。"),
    ("This device cannot open this page", "Log in to Tailscale with the same account as the server. Tagged devices cannot be used."),
)
model_cache = [0.0, []]
model_lock = threading.Lock()


def local_models(fresh=False):
    with model_lock:
        if fresh or time.monotonic() - model_cache[0] > 10 or not model_cache[0]:
            model_cache[:] = [time.monotonic(), ollama.models()]
        return model_cache[1]


def picture(url):
    """QR コード。短い URL でも、スマホのカメラが読めない小型（マイクロ QR）にはしない。"""
    return segno.make(url, error="m", micro=False).svg_data_uri(scale=6, border=0)


class Server(ThreadingHTTPServer):
    daemon_threads = True
    # 既定の 5 では、画面を開いたときの同時の通信があふれ、部品が欠けることがある。
    request_queue_size = 128
    limit = 128  # 同時に受ける数。つないだまま黙る相手に、スレッドを使い切られないようにする

    def __init__(self, *args):
        self.seats = threading.BoundedSemaphore(self.limit)
        self.silent = {}  # まだ用件を言い終えていない接続。古い順
        super().__init__(*args)

    def process_request(self, request, address):
        if not self.seats.acquire(blocking=False):
            # 満員なら、黙っているいちばん古い接続を切って、席を空ける。
            for old in list(self.silent.values())[:1]:
                system.hang_up(old)
            if not self.seats.acquire(timeout=1):
                return self.shutdown_request(request)
        self.silent[id(request)] = request
        try:
            super().process_request(request, address)
        except BaseException:
            self.silent.pop(id(request), None)
            self.seats.release()
            raise

    def process_request_thread(self, request, address):
        try:
            super().process_request_thread(request, address)
        finally:
            self.silent.pop(id(request), None)
            self.seats.release()


NOTE_OPS = ("markdown", "note", "tag", "name", "doubts", "redo", "backup")


class Handler(BaseHTTPRequestHandler):
    timeout = 10  # 用件を言い終えるまで。受け付けた後は WORK まで待つ
    WORK = 90
    server_version = "HereScribe"
    sys_version = ""
    origin = None  # この要求が通ってきた入口。entrance() が決める

    def log_message(self, *args):
        pass

    def handle(self):
        with contextlib.suppress(OSError):  # 途中で切れた接続は、記録に残さない
            super().handle()

    def reply(self, status, body, mime=None, cookie=None, place=None):
        if mime is None:
            mime = "application/json; charset=utf-8"
            body = json.dumps(body, ensure_ascii=False).encode()
        return status, body, mime, cookie, place

    def send_reply(self, status, body, mime, cookie, place):
        """応答はロックの中で確定し、通信は解放してから。"""
        self.drain()
        self.send_response(status)
        self.send_header("Content-Type", mime)
        self.send_header("Content-Length", str(len(body)))
        if place:
            self.send_header("Location", place)
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Referrer-Policy", "no-referrer")
        self.send_header("Cross-Origin-Resource-Policy", "same-origin")
        self.send_header("Content-Security-Policy", CSP)
        if cookie:
            kind = f"; Max-Age={remote_devices.DEVICE_SECONDS}" if self.away() else ""
            self.send_header(
                "Set-Cookie",
                f"{self.cookie_name()}={cookie}; Path=/; HttpOnly; SameSite=Strict{kind}",
            )
        self.end_headers()
        self.wfile.write(body)
        if status >= 400:
            self.linger()

    def linger(self):
        """断った返事が、読み残した本文のせいで消えないようにする（Windows では接続ごと切れる）。"""
        if self.headers.get("Content-Length", "0") == "0":
            return
        with contextlib.suppress(OSError):
            self.connection.shutdown(socket.SHUT_WR)
            self.connection.settimeout(0.5)
            until = time.monotonic() + 2
            while time.monotonic() < until and self.rfile.read1(262144):
                pass

    def entrance(self):
        """画面の URL。違う宛先なら None。

        Host の確認は、外部の名前を 127.0.0.1 に向ける攻撃（DNS rebinding）も防ぐ。
        """
        host = self.headers.get("Host")
        relayed = any(k.lower().startswith(("x-forwarded-", "tailscale-")) for k in self.headers)
        return ORIGIN if host == ORIGIN.split("//")[1] and not relayed else None

    def away(self):
        return False

    def cookie_name(self):
        if self.away():
            return "local_transcribe_device"
        # cookie はポートで分かれないため、名前で分ける。
        return "local_transcribe_" + ORIGIN.rsplit(":", 1)[1]

    def drain(self):
        """読んでいない本体を読み捨てる。残したまま閉じると、Windows では返事が届く前に接続が切れる。"""
        with contextlib.suppress(ValueError, OSError):
            length = int(self.headers.get("Content-Length", "0"))
            if self.command in ("POST", "DELETE") and not self.taken and 0 < length <= 4_000_000:
                self.rfile.read(length)

    taken = False

    def whole(self, length):
        self.taken = True
        return self.rfile.read(length)

    def body(self, limit, empty=False):
        length = int(self.headers.get("Content-Length", "0" if empty else "-1"))
        if empty and length == 0:
            return None
        if not 0 < length <= limit:
            raise ValueError
        self.taken = True
        data = json.loads(self.rfile.read(length))
        if not isinstance(data, dict):
            raise ValueError
        return data

    def audio(self, j):
        try:
            f = audio_place.ensure(j, jobs) and audio_place.find(j, jobs.directory(j)).open("rb")
        except OSError:
            f = None
        if not f:
            return self.reply(404, {})
        with f:
            if audio_place.lost(j) or not audio_place.same(j, os.fstat(f.fileno())):
                return self.reply(404, {})
            ext = ".mp3" if j.get("extractedFingerprint") else Path(j["name"]).suffix.lower()
            return self.send_sound(j, f, ext)

    def send_sound(self, j, f, ext):
        size = os.fstat(f.fileno()).st_size
        lo, hi = 0, size - 1
        value = self.headers.get("Range")
        if value:
            m = re.fullmatch(r"bytes=(\d{0,15})-(\d{0,15})", value)
            if not m or not any(m.groups()):
                return self.reply(416, {})
            a, b = m.groups()
            if a:
                lo = int(a)
                if b:
                    hi = min(int(b), hi)
            else:
                lo = max(0, size - int(b))
            if lo > hi:
                return self.reply(416, {})
        mime = {
            ".m4a": "audio/mp4",
            ".mp4": "audio/mp4",
            ".aac": "audio/aac",
            ".webm": "audio/webm",
            ".wav": "audio/wav",
        }.get(ext) or mimetypes.guess_type("a" + ext)[0]
        if not mime or not mime.startswith("audio/"):
            mime = "application/octet-stream"
        self.send_response(206 if value else 200)
        self.send_header("Content-Type", mime)
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Cache-Control", "private, no-store")
        self.send_header("Cross-Origin-Resource-Policy", "same-origin")
        self.send_header("Accept-Ranges", "bytes")
        self.send_header("Content-Length", str(hi - lo + 1))
        if value:
            self.send_header("Content-Range", f"bytes {lo}-{hi}/{size}")
        self.end_headers()
        f.seek(lo)
        left = hi + 1 - lo
        while left and j["state"] != "deleting" and not j.get("audioDeleted"):
            chunk = f.read(min(262144, left))
            if not chunk:
                break
            self.wfile.write(chunk)
            left -= len(chunk)

    def handle_request(self):
        self.server.silent.pop(id(self.connection), None)
        self.connection.settimeout(self.WORK)
        try:
            if self.command == "GET":
                response = self.route()
            else:
                with jobs.gate.writing(self.command == "PUT" and self.path.endswith(("/note", "/tag"))) as accepted:
                    response = self.route() if accepted else self.reply(409, {})
        except (BrokenPipeError, ConnectionResetError, TimeoutError):
            return
        except (ValueError, http.cookies.CookieError, RecursionError):
            response = self.reply(400, {})
        except OSError:
            response = self.reply(503, {})
        if response is not None:  # 音声は直接送る。
            self.send_reply(*response)

    do_GET = do_PUT = do_POST = do_DELETE = handle_request

    def token(self):
        cookies = http.cookies.SimpleCookie(self.headers.get("Cookie", ""))
        name = self.cookie_name()
        return cookies[name].value if name in cookies else ""

    def device(self):
        return remote.device_name(self.sender)

    def signed_in(self):
        value = self.token()
        if self.away():
            return remote.registry.known(value, self.device())
        return secrets.compare_digest(value.encode(), session.encode())

    def route(self):
        method, url = self.command, self.path
        self.origin = self.entrance()
        if not self.origin or self.headers.get("Origin", self.origin) != self.origin:
            return self.reply(403, {})
        site = self.headers.get("Sec-Fetch-Site")
        page = method == "GET" and url in PAGES
        # 最初の画面にはデータが無いので、開始コマンドが開くページからの移動だけを許す。
        opening = url == "/" and page and self.headers.get("Sec-Fetch-Dest") == "document"
        if site not in (None, "same-origin", "none") and not opening:
            return self.reply(403, {})
        if page:
            file = STATIC / PAGES[url]
            mime = "image/png" if file.suffix == ".png" else mimetypes.guess_type(file)[0] + "; charset=utf-8"
            data = file.read_bytes()
            if system.WINDOWS and url == "/":  # 画面の「Mac」を「PC」に読み替える印
                data = data.replace(b"<html ", b'<html data-machine="windows" ', 1)
            return self.reply(200, data, mime)
        # <audio> は専用ヘッダーを付けられない。Host・Sec-Fetch-Site・cookie の検査は同じ。
        audio_get = method == "GET" and re.fullmatch("/jobs/[a-f0-9]{32}/(audio|clear)", url)
        if (self.headers.get("X-Voice") != "1" and not audio_get) or (
            method != "GET" and self.headers.get("Origin") != self.origin
        ):
            return self.reply(403, {})
        if url == "/session" and method == "POST":
            given = self.body(256).get("key")
            if not isinstance(given, str):
                return self.reply(401, {})
            if self.away():
                if self.signed_in():  # アイコンは、開くたびに使い終えた鍵を送ってくる
                    return self.reply(200, {})
                cookie = remote.registry.inherit(given, self.device())
            else:
                cookie = secrets.compare_digest(given.encode(), entry.encode()) and session
            return self.reply(200, {}, cookie=cookie) if cookie else self.reply(401, {})
        if url == "/ask" and method == "POST" and self.away():
            return self.ask()
        if not self.signed_in():
            return self.reply(401, {})
        if url == "/allow" and method == "POST":
            data = self.body(256)
            return self.reply(200 if remote.pairing.decide(data.get("id"), data.get("allow") is True, self.sender if self.away() else "") else 404, {})
        if url == "/home" and method == "POST" and self.away():
            key = remote.registry.home_key(self.token(), self.device(), self.sender)
            return self.reply(200, dict(key=key)) if key else self.reply(401, {})
        if url == "/jobs" and method == "GET":
            return self.reply(200, self.listing())
        if url == "/jobs" and method == "POST":
            data = self.body(262144)
            with jobs.lock:
                status, answer = jobs.register(
                    data.get("name"),
                    data.get("size"),
                    dictionary.merged(data.get("terms") or []) if data.get("dictionary") is True else data.get("terms"),
                    max_speakers=data.get("maxSpeakers", 8),
                    corrector=data.get("corrector"),
                    language=data.get("language", "ja"),
                    title=auto.automation.settings["titles"],
                )
            return self.reply(status, answer)
        if url == "/jobs/import" and method == "POST":
            length = int(self.headers.get("Content-Length", "-1"))
            if not 0 < length <= note_archive.LIMIT:
                return self.reply(413, {})
            data = note_archive.unpack(self.whole(length))
            with jobs.lock:
                status, view = jobs.import_note(data)
            return self.reply(status, view)
        if url == "/remote":
            # 端末の一覧と解除、QR コードは、Mac の前にいる人だけができる。
            return self.reply(403, {}) if self.away() else self.remote_settings(method)
        if url == "/auto":
            # Mac につないだ機器とフォルダを扱うので、Mac の前にいる人だけができる。
            return self.reply(403, {}) if self.away() else self.auto_settings(method)
        if found := re.fullmatch(r"/recorded(?:/([\w-]{1,64})(/whole)?)?", url):
            if self.away():
                return self.reply(403, {})
            return self.reply(200, auto.automation.recorders.listed(None if found[1] == "-" else found[1], bool(found[2]))) if method == "GET" else self.reply(405, {})
        if url == "/quit":
            if self.away() or method != "POST":
                return self.reply(403, {})
            self.body(256, empty=True)  # 読み残すと、Windows では返事が届く前に切れる
            # 返事が届くのを待って終える。自分の中からは止められないので、別に動かす。
            threading.Timer(0.5, self.server.shutdown).start()
            return self.reply(200, {})
        if url == "/update":
            return self.reply(403, {}) if self.away() else self.update_settings(method)
        if url == "/place":
            return self.reply(403, {}) if self.away() else self.audio_settings(method)
        if url == "/backup":
            return self.reply(403, {}) if self.away() else self.backup_settings(method)
        if url == "/settings":
            return self.reply(403, {}) if self.away() else self.whole_settings(method)
        if url == "/mail":
            return self.reply(403, {}) if self.away() else self.mail_settings(method)
        if url == "/icon":
            return self.reply(403, {}) if self.away() else self.icon_settings(method)
        if url == "/login":
            return self.reply(403, {}) if self.away() else self.login_settings(method)
        if url == "/keep":
            return self.keep_settings(method)
        if url == "/sounds":
            return self.reply(403, {}) if self.away() else self.sounds(method)
        if url == "/dictionary" and method == "GET":
            return self.reply(200, dictionary.view())
        if url == "/dictionary" and method == "PUT":
            data = self.body(262144)
            saved = dictionary.save(data.get("rows"), data.get("version"))
            return self.reply(200, saved) if saved else self.reply(409, {})
        if url == "/formats":
            return self.formats(method)
        if url == "/search" and method == "POST":
            hits, count, seen = note_search.search(note_search.options(self.body(4096)))
            if not note_search.current(seen):
                return self.reply(409, {})
            return self.reply(200, dict(hits=hits, count=count))
        if url == "/questions" and method == "POST":
            data = self.body(4096)
            if data.get("model") not in [m["name"] for m in local_models(fresh=True)]:
                return self.reply(422, {})
            key = note_search.questions.start(data)
            return self.reply(202, dict(key=key)) if key else self.reply(409, {})
        if match := re.fullmatch("/questions/([a-f0-9]{32})", url):
            if method == "DELETE":
                note_search.questions.cancel(match[1])
                return self.reply(200, {})
            if method == "GET":
                result = note_search.questions.get(match[1])
                return self.reply(200, result) if result else self.reply(404, {})
        if url == "/llm":
            # 大きなものを取り寄せるので、Mac の前にいる人だけができる。
            return self.reply(403, {}) if self.away() else self.llm_settings(method)
        if match := re.fullmatch(r"/jobs/([a-f0-9]{32})/materials(?:/([a-f0-9]{32})(/original)?)?", url):
            return self.materials(method, *match.groups())
        match = re.fullmatch(r"/jobs/([a-f0-9]{32})(?:/([a-z0-9-]{1,40}))?", url)
        if not match:
            return self.reply(404, {})
        return self.job(method, *match.groups())

    def ask(self):
        """まだ登録していない端末。引換券が無ければ依頼を作り、番号があれば確かめ、なければ「許可」を待つ。"""
        data, address = self.body(256), self.sender
        ticket, number = data.get("ticket"), data.get("number")
        if ticket is None:
            # 送り元の IP アドレスは、同じ機械のほかのアカウントなら偽れる。その人がいる機械では、番号を省かない。
            cookie = remote.registry.adopt(address) if system.alone() else None
            if cookie:
                return self.reply(200, dict(added=True), cookie=cookie)
            if remote.pairing.tired(address):
                return self.reply(423, {})
            made = remote.request(address)
            if not made:
                return self.reply(429, {})
            return self.reply(200, dict(ticket=made["ticket"], qr=picture(made["link"])))
        if not isinstance(ticket, str) or not isinstance(number, (str, type(None))):
            return self.reply(400, {})
        cookie = remote.pairing.enter(ticket, address, number) if number else None
        if number and not cookie and remote.pairing.tired(address):
            return self.reply(423, {})
        wait, cookie = (False, cookie) if cookie else remote.pairing.collect(ticket, address)
        if cookie:
            return self.reply(200, dict(added=True), cookie=cookie)
        return self.reply(200, dict(wait=True)) if wait else self.reply(410, {})  # 番号が違っても、待つのは同じ

    def remote_settings(self, method):
        if method == "GET":
            return self.reply(200, remote.view())
        if method != "POST":
            return self.reply(405, {})
        data = self.body(65536)
        action = data.get("action")
        if action == "on":
            remote.start()
        elif action in ("off", "remove"):
            with remote.lock:  # seen は、確かめたときの端末の一覧
                if "seen" in data and data["seen"] != [[d["id"], d["name"]] for d in remote.registry.list()]:
                    return self.reply(409, {})
                if action == "remove":
                    return self.reply(200 if remote.registry.remove(data.get("id")) else 404, {})
                remote.forget()
        elif action == "page":
            return self.reply(200 if remote.open_page() else 409, {})
        elif action == "qr":
            url = remote.entrance()
            if not url:
                return self.reply(409, {})
            return self.reply(200, dict(qr=picture(url)))
        else:
            return self.reply(400, {})
        return self.reply(200, {})

    def icon_settings(self, method):
        """この Mac のデスクトップのアイコン。"""
        if method == "POST":
            on = self.body(256).get("on")
            if not isinstance(on, bool):
                return self.reply(400, {})
            try:
                make_launcher.place(config.APP.parent / system.STARTER) if on else make_launcher.take_away()
            except (OSError, subprocess.SubprocessError):
                return self.reply(409, {})
        elif method != "GET":
            return self.reply(405, {})
        return self.reply(200, dict(on=make_launcher.placed()))

    def login_settings(self, method):
        """ログインしたときの自動起動。"""
        if method == "POST":
            on = self.body(256).get("on")
            if not isinstance(on, bool):
                return self.reply(400, {})
            try:
                login_start.change(on)
            except (OSError, subprocess.SubprocessError):
                return self.reply(409, {})
        elif method != "GET":
            return self.reply(405, {})
        return self.reply(200, dict(on=login_start.enabled()))

    def auto_settings(self, method):
        if method == "GET":
            return self.reply(200, auto.automation.view())
        if method != "POST":
            return self.reply(405, {})
        data = self.body(4_000_000)
        action, done = data.get("action"), True
        if action == "choose":
            done = auto.choose_folder(auto.automation.exporter.set_folder)
        elif action == "inbox":
            done = auto.choose_folder(auto.automation.inbox.set)
        elif action == "airdrop":
            auto.automation.inbox.set_airdrop(data.get("on"))
        elif action == "twice":
            done = auto.automation.inbox.answer(data.get("id"), data.get("on") is True)
        elif action == "music":
            done = auto.automation.inbox.answer_music(data.get("ids"), data.get("on") is True)
        elif action == "clearInbox":
            auto.automation.inbox.set("")
        elif action == "clear":
            auto.automation.exporter.set_folder("")
        elif action == "add":
            done = auto.automation.recorders.add(data.get("id"), data.get("old") is True)
        elif action == "remove":
            done = auto.automation.recorders.remove(data.get("id"), data.get("name"))
        elif action == "rename":
            done = auto.automation.recorders.rename(data.get("id"), data.get("name"))
        elif action == "clearHistory":
            done = auto.automation.recorders.clear_history(data.get("ids"))
        elif action == "fetch":
            mark = data.get("id")
            only = data.get("recorder")
            if not all(x is None or isinstance(x, str) for x in (mark, only)):
                return self.reply(400, {})
            done = auto.automation.recorders.fetch(mark, only)
        elif action == "documents":
            auto.automation.documents.set(data.get("documents"))
        elif action == "inboxPath":
            auto.automation.inbox.set(auto.place(data.get("path")))
        elif action == "folderPath":
            auto.automation.exporter.set_folder(auto.place(data.get("path")))
        elif action == "clock":
            auto.automation.switch("clock", data.get("on"))
        elif action == "erase":
            auto.automation.switch("erase", data.get("on"))
        elif action == "titles":
            auto.automation.switch("titles", data.get("on"))
        elif action == "language":
            auto.automation.set_language(data.get("language"))
        else:
            return self.reply(400, {})
        return self.reply(200 if done else 409, {})

    def formats(self, method):
        if method == "GET":
            return self.reply(200, formats.view())
        if method != "POST":
            return self.reply(405, {})
        data = self.body(4_000_000)
        action, kind = data.get("action"), data.get("kind")
        if action == "save":
            try:
                formats.save(kind, data.get("template"), data.get("language"), data.get("name"))
            except formats.Taken:
                return self.reply(409, {})
        elif action == "delete":
            if not isinstance(kind, str) or not formats.delete(kind):
                return self.reply(404, {})
            auto.automation.documents.drop(kind)
        elif action == "adopt":
            formats.adopt(data.get("custom"), data.get("edits"))
        else:
            return self.reply(400, {})
        return self.reply(200, {})

    def keep_settings(self, method):
        """保存期間。変えると消えるものがあるので、変えられるのは Mac の前だけ。"""
        if method == "GET":
            with jobs.lock:
                audio = sum(size for _, size in jobs.audio_sizes())
            return self.reply(200, dict(jobs.keeper.policy.view(), bytes=jobs.used(), audioBytes=audio, free=audio_place.free(jobs.store.root), disk=audio_place.disk_name(),
                                         audioPlace=audio_place.where(), notePlace=audio_place.short(jobs.store.root)))
        if self.away():
            return self.reply(403, {})
        if method != "POST":
            return self.reply(405, {})
        data = self.body(1024)
        given = {k: data[k] for k in ("limit", "percent") if k in data}
        gone = jobs.set_keep(data.get("audio"), data.get("result"), data.get("trial") is True, agreed=data.get("agreed"), **given)
        return self.reply(409, {}) if gone is None else self.reply(200, gone)

    def sounds(self, method):
        """音声だけを選んで消す画面。"""
        if method == "GET":
            return self.reply(200, dict(rows=jobs.sounds()))
        if method != "POST":
            return self.reply(405, {})
        return self.reply(200, dict(deleted=jobs.delete_sounds(self.body(4 * 2**20).get("ids"))))

    def mail_settings(self, method):
        """完了のメール通知。パスワードは受け取るだけで、返さない。"""
        if method == "POST":
            data = self.body(32768)
            action = data.get("action")
            if action == "save":
                if not mail.change(data, data.get("seen")):
                    return self.reply(409, {})
            elif action == "test":
                sent = mail.rehearse(data.get("seen"))
                if sent is None:
                    return self.reply(409, {})
                return self.reply(200, dict(mail.view(), sent=sent))
            elif action == "forget":
                if not mail.forget(data.get("turn")):
                    return self.reply(409, {})
            else:
                return self.reply(400, {})
        elif method != "GET":
            return self.reply(405, {})
        return self.reply(200, mail.view())

    def audio_settings(self, method):
        """音声の置き場所。"""
        if method == "GET":
            return self.reply(200, audio_place.view())
        if method != "POST":
            return self.reply(405, {})
        data, done = self.body(8192), True
        action = data.get("action")
        if action == "choose":
            done = auto.choose_folder(audio_place.choose)
        elif action == "path":  # AI エージェントから
            audio_place.choose(auto.place(data.get("path")))
            done = not audio_place.problem
        elif action == "clear":
            audio_place.choose("")
        elif action == "open":
            done = audio_place.open_folder()
        elif action == "language":
            audio_place.speak(data.get("language"))
        else:
            return self.reply(400, {})
        return self.reply(200 if done else 409, {})

    def backup_settings(self, method):
        """すべてのノートの書き出しと読み込み。選ぶ画面は Mac に出る。"""
        if method == "GET":
            return self.reply(200, backup.view())
        if method != "POST":
            return self.reply(405, {})
        data = self.body(8192)
        action, done = data.get("action"), True
        if action == "export":
            done = backup.export(data.get("audio") is True, auto.place(data["path"]) if "path" in data else None)
        elif action == "confirm":
            done = backup.confirm(data.get("token"))
        elif action == "dismiss":
            done = backup.dismiss(data.get("token"))
        elif action == "import":
            done = backup.load(data.get("path"))
        elif action == "cancel":
            backup.cancel()
        elif action == "open":
            done = backup.show()
        else:
            return self.reply(400, {})
        return self.reply(200 if done else 409, {})

    def whole_settings(self, method):
        """設定全体の保存、別のパソコンからの引き継ぎ、初期化。"""
        if method == "GET":
            return self.reply(200, all_settings.pack())
        if method != "POST":
            return self.reply(405, {})
        data = self.body(8_000_000)
        action = data.get("action")
        if action == "look":
            return self.reply(200, all_settings.look(data["file"]) if "file" in data else dict(seen=all_settings.standing()))
        if action == "restore":
            todo = all_settings.restore(data.get("file"), data.get("trim") is True, data.get("agreed"))
            return self.reply(409, {}) if todo is None else self.reply(200, dict(todo=todo))
        if action == "reset":
            todo = all_settings.reset(data.get("seen"))
            return self.reply(409, {}) if todo is None else self.reply(200, dict(todo=todo))
        return self.reply(400, {})

    def llm_settings(self, method):
        if method == "GET":
            return self.reply(200, llm.view(local_models(fresh=True)))
        if method != "POST":
            return self.reply(405, {})
        data = self.body(1024)
        action, done = data.get("action"), True
        if action == "use":
            done = llm.use(data.get("name"))
        elif action == "add":
            llm.add(data.get("name"))
        elif action == "remove":
            llm.remove(data.get("name"))
        elif action == "cancel":
            llm.cancel()
        elif action == "restore":
            llm.restore()
        elif action == "edit":
            llm.edit()
        else:
            return self.reply(400, {})
        return self.reply(200 if done else 409, {})

    def update_settings(self, method):
        if method == "POST":
            data = self.body(256)
            action = data.get("action")
            if action == "check":
                threading.Thread(target=update.check, args=(True,), daemon=True).start()
            elif action == "install":
                if not update.install(self.server.shutdown):
                    return self.reply(409, {})
            elif action == "skip":
                update.skip()
            elif action == "auto":
                update.set_auto(data.get("on"))
            else:
                return self.reply(400, {})
        elif method != "GET":
            return self.reply(405, {})
        return self.reply(200, update.view())

    def listing(self):
        models = local_models()
        origins = auto.automation.recorders.origins()
        with jobs.lock:
            rows = [dict(jobs.info(j), **listening.view(j), **({"from": origins[j["id"]]} if j["id"] in origins else {})) for j in jobs.store.all()]
            return dict(
                items=sorted(rows, key=lambda j: -j["created"]),
                usage=dict(
                    jobs.counts(),
                    availableBytes=jobs.available(),
                    longest=audio_files.longest(),
                ),
                settings=dict(
                    audioDays=jobs.keeper.policy.audio,
                    resultDays=jobs.keeper.policy.result,
                    dictionary=dictionary.view()["version"],
                    models=[m["name"] for m in models],
                    defaultModel=ollama.default(models),
                    heavyModels=[m["name"] for m in models if not llm.fits(m.get("size", 0))],
                    audioPlace=audio_place.where(),
                    more=[] if self.away() else llm.missing(models),
                ),
                download=None if self.away() else llm.progress(),
                version=update.VERSION,
                update=None if self.away() else update.line(),
                twice=[] if self.away() else [dict(id=k, note=n) for k, n in auto.automation.inbox.duplicates()],
                recorders=[] if self.away() else auto.automation.recorders.shown(),
                music=[] if self.away() else [dict(id=k, name=n) for k, n in auto.automation.inbox.songs()],
                asking=remote.pairing.waiting(self.sender if self.away() else ""),
            )

    def materials(self, method, job_id, key, original):
        j = jobs.store.get(job_id)
        if not j:
            return self.reply(404, {})
        if method == "POST" and not key:
            name = unquote(self.headers.get("X-Material-Name", ""), errors="strict")
            length = int(self.headers.get("Content-Length", "-1"))
            self.taken = True
            return self.reply(*jobs.add_material(j, name, self.rfile, length))
        if method == "DELETE" and key and not original:
            return self.reply(jobs.remove_material(j, key), {})
        if method != "GET":
            return self.reply(405, {})
        note = note_service.Note(j)
        try:
            if not original:
                return self.reply(200, note.materials(key))
            stream, suffix = note.original(key)
        except note_service.Gone:
            return self.reply(404, {})
        # ブラウザに解釈させない。添付名にも利用者の入力を使わない。
        with stream:
            self.send_response(200)
            self.send_header("Content-Type", "application/octet-stream")
            self.send_header("Content-Disposition", f'attachment; filename="material{suffix}"')
            self.send_header("Content-Length", str(os.fstat(stream.fileno()).st_size))
            self.send_header("X-Content-Type-Options", "nosniff")
            self.send_header("Cache-Control", "private, no-store")
            self.send_header("Content-Security-Policy", "default-src 'none'; sandbox")
            self.send_header("Cross-Origin-Resource-Policy", "same-origin")
            self.end_headers()
            while jobs.store.holds(j) and (chunk := stream.read(262144)):
                self.wfile.write(chunk)

    def job(self, method, key, op):
        j = jobs.store.get(key)
        if not j:
            return self.reply(404, {})
        try:
            return self.note(method, j, op) if op in NOTE_OPS or reports.is_report(op) and method in ("GET", "PUT", "DELETE") else self.work(method, j, op)
        except note_service.Gone:
            return self.reply(404, {})
        except note_service.Stale:
            return self.reply(409, {})

    def work(self, method, j, op):
        """受信と処理。"""
        resort = True
        if method == "PUT" and op in (None, "", "sound"):
            receive = jobs.attach if op else jobs.upload
            return self.reply(receive(j, self.rfile, int(self.headers.get("Content-Length", "-1"))), {})
        if method == "DELETE" and not op:
            op, options = "delete", self.body(256, empty=True)
        elif method == "POST" and op in ("minutes", "stop", "restart"):
            data = self.body(32768) if op == "minutes" else {}
            options = reports.settings(data) if op == "minutes" else None
            resort = data.get("resort") is True
        elif method == "POST" and op == "voices":
            options = self.body(256).get("count")
            if type(options) is not int or not 1 <= options <= 8:
                return self.reply(400, {})
        elif method == "POST" and op == "redo":
            options = self.redo_options(j, self.body(4_000_000))
        elif method == "GET" and op == "audio":
            if not j.get("finished") or not jobs.has_audio(j):
                return self.reply(404, {})
            return self.audio(j)
        elif op == "clear" and method in ("GET", "POST"):
            if method == "POST":
                listening.ask(j)
                return self.reply(200, {})
            try:
                sound = jobs.has_audio(j) and listening.path(j).open("rb")
            except OSError:
                sound = None
            if not sound:
                return self.reply(404, {})
            with sound:
                return self.send_sound(j, sound, ".m4a")
        else:
            return self.reply(404 if method == "GET" else 405, {})
        with jobs.lock:
            return self.reply(jobs.operate(j, op, options, resort), {})

    @staticmethod
    def redo_options(j, ask):
        """最初に使った AI でやり直す。もう無ければ標準のもの。校正なしを選んであれば、そのまま。"""
        models, model = local_models(), j.get("corrector")
        if model and model not in [m["name"] for m in models]:
            model = ollama.default(models)
        if "corrector" in ask:  # 初回は校正なしでも、今回は手元の AI を選べる
            model = ask["corrector"]
            if model is not None and model not in [m["name"] for m in models]:
                raise ValueError
        rows = ask.get("terms")  # 画面で選んだ辞書。無ければ、保存してあるもの
        return dict(ask=ask, model=model, terms=jobs.glossary(dictionary.rows() if rows is None else rows))

    def note(self, method, j, op):
        """できあがったノートを読む、直す。"""
        note = note_service.Note(j)
        if method == "GET":
            if op == "note":
                return self.reply(200, note.read())
            if op == "redo":
                return self.reply(200, note.redo())
            if op == "markdown":
                return self.reply(200, note.markdown(self.headers.get("X-Note-Version")), "text/markdown; charset=utf-8")
            if op == "backup":
                return self.archive(note)
            if reports.is_report(op):
                return self.reply(200, note.report(op), "text/plain; charset=utf-8")
            return self.reply(404, {})
        if method == "PUT" and reports.is_report(op):
            data = self.body(4_000_000)
            return self.reply(200, dict(mark=note.edit_report(op, data.get("text"), data.get("mark"))))
        if method == "DELETE" and reports.is_report(op):
            note.remove_report(op)
            return self.reply(200, {})
        if method == "PUT" and op == "note":
            return self.reply(200, note.edit(self.body(4_000_000)))
        if method == "PUT" and op == "tag":
            data = self.body(1024)
            if "tag" not in data or not isinstance(data.get("ref"), str):
                raise ValueError
            with jobs.lock:
                if j["state"] == "deleting":
                    raise note_service.Gone
                if jobs.busy(j) and j["kind"] == "minutes" and jobs.output_name(j) == reports.SPLIT:
                    raise note_service.Stale
                result = note.change_tag(data.get("version"), data["ref"], data["tag"])
            return self.reply(200, result)
        if method == "POST" and op == "name":
            return self.reply(200, dict(name=note.rename(self.body(4096).get("name"))))
        if method == "POST" and op == "doubts":
            data = self.body(1000)
            if data.get("use") is True:
                return self.reply(200, note.use_doubt(data.get("id"), data.get("version")))
            note.dismiss_doubt(data.get("id"))
            return self.reply(200, {})
        if method == "PUT" and op == "redo":
            data = self.body(4_000_000)
            return self.reply(200, note.use_redo(data.get("id"), data.get("version"), data.get("rows")))
        if method == "DELETE" and op == "redo":
            note.discard_redo(str(self.body(256).get("id")))
            return self.reply(200, {})
        return self.work(method, j, op)

    def archive(self, note):
        data = note.archive(self.headers.get("X-Note-Version"))
        if len(data) > note_archive.LIMIT:
            return self.reply(413, {})
        try:
            note_archive.unpack(data)
        except ValueError:
            return self.reply(422, {})
        return self.reply(200, data, "application/json; charset=utf-8")


class AwayHandler(Handler):
    """Tailscale が受け渡した通信。先頭に送り元の IP アドレスが付く。"""

    sender = ""
    strangers = threading.BoundedSemaphore(8)  # 持ち主でない端末を、同時に相手にする数。持ち主の分をふさがせない

    def handle(self):
        with contextlib.suppress(OSError):
            self.sender = remote.sender(self.rfile)
            if not self.sender:
                return
            if remote.mine(self.sender):
                return super().handle()
            if self.strangers.acquire(blocking=False):
                try:
                    super().handle()
                finally:
                    self.strangers.release()

    def entrance(self):
        host = self.headers.get("Host")
        return f"http://{host}" if remote.inspect(host, self.sender) == "owner" else None

    def away(self):
        return True

    def route(self):
        if self.command == "GET" and self.path == "/":
            who = remote.inspect(self.headers.get("Host"), self.sender)
            if who == "here":  # サーバー自身で開いた。登録は要らないので、いつもの画面へ。# の後ろ（開くノート）は、ブラウザが引き継ぐ
                return self.reply(302, b"", "text/html; charset=utf-8", place=ORIGIN + "/")
            if who == "stranger":
                english = not self.headers.get("Accept-Language", "ja").startswith("ja")
                return self.reply(403, STRANGER[english], "text/html; charset=utf-8")
        return super().route()


def write_opener():
    """鍵を自分だけが読めるファイルに置く。コマンドの引数はほかのアカウントからも見えるため。"""
    OPENER.unlink(missing_ok=True)
    fd = os.open(OPENER, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    with os.fdopen(fd, "w") as f:
        f.write(
            '<!doctype html><meta charset="utf-8"><title>HereScribe</title>'
            f'<script>location.replace("{ORIGIN}/#{entry}")</script>'
        )


def show(url_only):
    if url_only:
        print(re.search(r'"(http[^"]+)"', OPENER.read_text())[1], flush=True)
    else:
        system.show(OPENER)


def missing():
    """足りないものの説明。そろっていれば空。"""
    if not os.path.isabs(config.FFMPEG) or not (config.MODELS / "ready").is_file():
        return f"導入が終わっていません。{system.INSTALLER} を実行してください。"
    return ""


def forget_opener():
    """画面を開く印を消す。Windows では、ほかのソフトが読んでいる一瞬は消せない。残っても、次の起動で書き直す。"""
    for _ in range(20):
        with contextlib.suppress(PermissionError):
            return OPENER.unlink(missing_ok=True)
        time.sleep(0.1)


def main():
    parser = argparse.ArgumentParser(description="この Mac で録音を文字起こしする Web 画面を開く")
    parser.add_argument("--background", action="store_true", help="窓を出さずに動く。アイコンから開くとき")
    parser.add_argument("--login", action="store_true", help="ログインしたときの自動起動")
    parser.add_argument("--url", action="store_true", help="ブラウザを開かず、鍵の付いた URL を表示する")
    parser.add_argument("--version", action="store_true", help="版の番号だけを表示する")
    options = parser.parse_args()
    if options.version:
        return print(update.VERSION)
    os.umask(0o077)
    if options.login:
        if login_start.begin():
            return
        options.background = True
    config.HOME.mkdir(mode=system.PRIVATE, parents=True, exist_ok=True)
    config.HOME.chmod(0o700)
    os.chdir(config.HOME)  # Windows では、作業場所にしたフォルダを、更新で動かせない
    lock = (config.HOME / "lock").open("a")
    if not system.hold(lock):
        # 開くまでの数秒に、もう一度押されることがある。先に始めたほうが開くのを待つ。
        if OPENER.is_file():
            return None if login_start.quiet() else show(options.url)
        login_start.clear()  # 自動で始まる途中に、アイコンも押された。先に始めたほうに画面を開いてもらう
        for _ in range(60):
            time.sleep(0.5)
            if OPENER.is_file():
                return show(True) if options.url else None
        raise SystemExit("別の画面で起動中です。少し待ってからもう一度お試しください。")
    if options.background:
        # 不具合を調べるための記録。開くたびに空にする。
        sys.stdout = sys.stderr = (config.HOME / "server.log").open("a", encoding="utf-8", buffering=1)
        sys.stdout.truncate(0)
    problem = missing()
    if problem:
        raise SystemExit(problem)
    try:
        server = Server(("127.0.0.1", config.values["port"]), Handler)
        outer = Server(("127.0.0.1", 0), AwayHandler)
    except OSError:
        raise SystemExit(
            f"ポート {config.values['port']} は別のアプリが使っています。"
            f"{config.HOME / 'config.toml'} の port を変えてください。"
        ) from None
    system.prepare()
    jobs.init()
    write_opener()

    def stop(sig, frame):
        raise KeyboardInterrupt

    for sig in system.STOP_SIGNALS:
        signal.signal(sig, stop)
    threading.Thread(target=jobs.scheduler, daemon=True).start()
    threading.Thread(target=jobs.exclude_from_backup, daemon=True).start()
    auto.automation.run()
    audio_place.run(jobs)
    listening.run()
    mail.run()
    threading.Thread(target=setup_ollama.wake, daemon=True).start()
    threading.Thread(target=llm.resume, daemon=True).start()
    remote.door = outer.server_port
    threading.Thread(target=outer.serve_forever, daemon=True).start()
    remote.resume()
    update.begin()
    bytecode.run()
    with contextlib.suppress(OSError):
        system.list_app(update.VERSION, config.APP.parent)
    print(f"起動しました: {ORIGIN}", flush=True)
    if not options.background:
        print("終了するには、この画面で Control + C を押します。", flush=True)
    if not login_start.quiet():
        show(options.url)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        # 1 つでつまずいても、残りの後始末は必ずする。
        for end in (forget_opener, bytecode.close, remote.close, backup.close, listening.close, jobs.stop_all, server.server_close):
            try:
                end()
            except Exception as exc:
                print("終了の途中:", type(exc).__name__, file=sys.stderr, flush=True)
        print("終了しました。", flush=True)


def run():
    """動かす。開けなかったときは、その理由を返す。"""
    try:
        main()
    except (SystemExit, config.ConfigError) as exc:
        if isinstance(exc, SystemExit) and not isinstance(exc.code, str):
            raise
        return str(exc)
    except Exception as exc:
        traceback.print_exc()
        return f"{type(exc).__name__}: {exc}"
    return ""


if __name__ == "__main__":
    reason = run()
    if reason:
        print(reason, file=sys.stderr, flush=True)
        login_start.clear()
        if update.trying():  # 更新の途中。窓は出さず、前の版に戻してもらう
            update.TRIAL.write_text("failed")
        elif {"--background", "--login"} & set(sys.argv):
            system.tell(reason)
        raise SystemExit(1)
