"""Tailscale を通した入口の検査。Tailscale 本体には触れない。"""

import http.client
import ipaddress
import json
import shlex
import subprocess
import sys
import tempfile
import time
import unittest
from unittest.mock import patch

from . import support
import connect
import remote
import remote_devices
import server
import system

AWAY = "http://mac-mini"
OWNER = "owner@example.com"
HOSTS = ("mac-mini", "mac-mini.example.ts.net", "100.64.0.1")
MINE = {f"100.64.0.{n}": "" for n in (1, 2, 5, 6, 9, 20, 21, 22, 23)}
# tailscale コマンドの代わり。status は決めた状態を、serve は受け渡しの開始と終了をまねる。
FAKE = """import json, pathlib, signal, sys, time
folder, page, words = pathlib.Path(%r), %r, sys.argv[1:]
serving = folder / "serving"
if words == ["status", "--json"]:
    count = folder / "count"
    n = int(count.read_text()) if count.is_file() else 0
    count.write_text(str(n + 1))
    states = sorted(folder.glob("state*"))
    print(states[min(n, len(states) - 1)].read_text())
elif words == ["serve", "status", "--json"]:
    found = json.loads((folder / "taken").read_text())
    if serving.is_file():
        option, _, target = serving.read_text().split()[1:]
        port = option.split("=")[1]
        found["Foreground"] = {"x": {"TCP": {port: {"TCPForward": target.split("//")[1], "ProxyProtocol": 2}}}}
    print(json.dumps(found))
elif page:
    sys.exit("To enable, visit: " + page)
else:
    signal.signal(signal.SIGTERM, lambda *_: sys.exit())
    serving.write_text(" ".join(words))
    try:
        time.sleep(60)
    finally:
        serving.unlink()
"""


def proxy(address, command=0x21):
    """PROXY protocol の第 2 版。"""
    ip = ipaddress.ip_address(address).packed
    rest = ip + ip + bytes(4)
    return b"\r\n\r\n\0\r\nQUIT\n" + bytes([command, 0x11 if len(ip) == 4 else 0x21]) + len(rest).to_bytes(2, "big") + rest


def on():
    remote.state.update(remote.CLEAN, phase="on", origin=AWAY, spare="http://100.64.0.1/", hosts=HOSTS, own=("100.64.0.1",))
    remote.people.update(MINE)


def ready():
    """つなげる状態の tailscale status。"""
    return dict(
        BackendState="Running",
        CurrentTailnet=dict(MagicDNSEnabled=True),
        Self=dict(UserID=1, DNSName="mac-mini.example.ts.net.", TailscaleIPs=["100.64.0.1"]),
        User={"1": dict(LoginName=OWNER), "2": dict(LoginName="x@example.com")},
        Peer=dict(
            a=dict(UserID=1, DNSName="my-iphone.example.ts.net.", TailscaleIPs=["100.64.0.2"]),
            b=dict(UserID=2, DNSName="other.example.ts.net.", TailscaleIPs=["100.64.0.3"]),
            c=dict(UserID=1, DNSName="server.example.ts.net.", TailscaleIPs=["100.64.0.4"], Tags=["tag:x"]),
        ),
    )


class Picture(unittest.TestCase):
    def test_short_address_is_still_an_ordinary_qr_code(self):
        """http://desk/ ほど短いと、放っておくとマイクロ QR になり、iPhone のカメラが読まない。"""
        for url in ("http://a/", "http://desk/", "http://mac-mini/", "http://" + "a" * 63 + "/"):
            with patch.object(server.segno, "make", wraps=server.segno.make) as made:
                server.picture(url)
            self.assertFalse(server.segno.make(*made.call_args.args, **made.call_args.kwargs).is_micro, url)


class Remote(unittest.TestCase):
    def setUp(self):
        support.isolate(self)
        self.url = support.serve(self)
        on()

    def call(self, method, path, body=None, sender="100.64.0.2", door=None, head=None, **extra):
        """Tailscale が受け渡した形で呼ぶ。"""
        headers = {"Host": AWAY.split("//")[1], "Origin": AWAY, "X-Voice": "1"}
        headers.update({k.replace("_", "-"): v for k, v in extra.items()})
        conn = http.client.HTTPConnection("127.0.0.1", door or remote.door, timeout=5)
        self.addCleanup(conn.close)
        conn.connect()
        conn.sock.sendall(proxy(sender) if head is None else head)
        conn.request(method, path, None if body is None else json.dumps(body), headers)
        r = conn.getresponse()
        r.data = r.read()
        return r

    def local(self, method, path, body=None, **extra):
        given = dict(Host=self.url.split("//")[1], Origin=self.url)
        return self.call(method, path, body, door=int(self.url.rsplit(":", 1)[1]), head=b"", **dict(given, **extra))

    def pair(self, **extra):
        """番号を入力して登録する。"""
        ticket = json.loads(self.call("POST", "/ask", {}, **extra).data)["ticket"]
        r = self.call("POST", "/ask", dict(ticket=ticket, number=remote.pairing.waiting()[-1]["number"]), **extra)
        self.assertEqual((r.status, json.loads(r.data)), (200, dict(added=True)))
        value = r.getheader("Set-Cookie")
        for part in ("HttpOnly", "SameSite=Strict", "Path=/;", "Max-Age="):
            self.assertIn(part, value)
        return value.split(";")[0]

    def local_cookie(self):
        r = self.local("POST", "/session", dict(key=server.entry))
        return r.getheader("Set-Cookie").split(";")[0]

    def test_registered_phone_can_send(self):
        cookie = self.pair()
        self.assertEqual(self.call("GET", "/jobs", Cookie=cookie).status, 200)
        body = dict(name="a.wav", size=1)
        self.assertEqual(self.call("POST", "/jobs", body, Cookie=cookie).status, 201)

    def test_login_alone_is_not_enough(self):
        # 同じ Mac の別のアカウントは、送り元の情報を自分で付けられる。
        self.assertEqual(self.call("GET", "/jobs").status, 401)

    def test_other_people_are_refused(self):
        """ほかの人とタグ付きの端末は、cookie を写しても使えない。最初の画面だけは、理由を伝える。"""
        cookie = self.pair()
        with patch.object(remote, "ask", return_value=ready()) as look:
            for other in ("100.64.0.3", "100.64.0.4", "::1"):
                self.assertEqual(self.call("GET", "/jobs", sender=other, Cookie=cookie).status, 403)
                r = self.call("GET", "/", sender=other)
                self.assertEqual(r.status, 403)
                self.assertIn("同じアカウント", r.data.decode())
                self.assertNotIn("HereScribe", r.data.decode())
            self.assertEqual(look.call_count, 1)  # 断るたびに Tailscale を呼ばない

    def test_server_itself_is_sent_to_the_app(self):
        """サーバー自身に登録を求めない。"""
        r = self.call("GET", "/", sender="100.64.0.1")
        self.assertEqual((r.status, r.getheader("Location")), (302, server.ORIGIN + "/"))
        self.assertEqual(self.call("POST", "/ask", {}, sender="100.64.0.1").status, 403)
        self.assertEqual(remote.pairing.asking, {})

    def test_connection_must_come_through_tailscale(self):
        for head in (b"", proxy("100.64.0.2", 0x20), proxy("100.64.0.2")[:20], b"PROXY TCP4 100.64.0.2 1 1 1\r\n"):
            with self.assertRaises((http.client.HTTPException, OSError)):
                self.call("GET", "/", head=head)

    def test_device_that_just_joined_is_found(self):
        remote.people.clear()
        with patch.object(remote, "ask", return_value=ready()):
            self.assertEqual(self.call("GET", "/").status, 200)

    def test_every_name_of_the_server_works(self):
        """Tailscale の DNS を使わない端末は、IP アドレスで開く。"""
        for host in HOSTS:
            cookie = self.pair(Host=host, Origin="http://" + host)
            self.assertEqual(self.call("GET", "/jobs", Host=host, Origin="http://" + host, Cookie=cookie).status, 200)
            self.assertEqual(self.call("GET", "/jobs", Host=host, Origin="http://evil.example", Cookie=cookie).status, 403)
        self.assertEqual(self.call("GET", "/", Host="evil.example").status, 403)

    def test_entrances_do_not_mix(self):
        away, home = self.pair(), self.local_cookie()
        self.assertEqual(self.call("GET", "/jobs", Origin=self.url, Cookie=away).status, 403)
        self.assertEqual(self.local("GET", "/jobs", Cookie=home).status, 200)
        # 外からの通信が、宛先を Mac の中に見せかけた場合。
        r = self.call("GET", "/jobs", Host=self.url.split("//")[1], Origin=self.url, Cookie=home)
        self.assertEqual(r.status, 403)
        r = self.local("GET", "/jobs", Host="mac-mini", Origin=AWAY, Cookie=away)
        self.assertEqual(r.status, 403)
        # それぞれの鍵と cookie は、もう一方の入口では使えない。
        self.assertEqual(self.call("POST", "/session", dict(key=server.entry)).status, 401)
        self.assertEqual(self.local("POST", "/session", dict(key=json.loads(self.call("POST", "/home", Cookie=away).data)["key"])).status, 401)
        self.assertEqual(self.call("GET", "/jobs", Cookie=home).status, 401)
        self.assertEqual(self.local("GET", "/jobs", Cookie=away).status, 401)

    def test_code_on_the_mac_registers_nothing(self):
        """QR コードは入口の URL だけ。人に見られても、番号を入力しなければ使えない。"""
        self.assertEqual(remote.entrance(), AWAY + "/")
        self.assertEqual(self.call("GET", "/").status, 200)
        self.assertEqual(self.call("GET", "/jobs").status, 401)
        self.assertEqual(remote.registry.list(), [])
        for key in ("", "0" * 64):
            self.assertEqual(self.call("POST", "/session", dict(key=key)).status, 401)
        remote.close()
        self.assertIsNone(remote.entrance())

    def ask(self, address="100.64.0.5", **body):
        r = self.call("POST", "/ask", body, sender=address)
        return r, json.loads(r.data)

    def asking(self, cookie):
        return json.loads(self.call("GET", "/jobs", Cookie=cookie).data)["asking"]

    def test_new_pc_types_the_number_shown_on_the_mac(self):
        phone, home = self.pair(), self.local_cookie()
        with patch.dict(remote.people, {"100.64.0.5": "my-pc"}):
            r, made = self.ask()
            self.assertIsNone(r.getheader("Set-Cookie"))
            self.assertEqual(set(made), {"ticket", "qr"})  # 番号は、入力する側には教えない
            self.assertTrue(made["qr"].startswith("data:image/svg+xml"))
            self.assertEqual(self.ask(ticket=made["ticket"])[1], dict(wait=True))
            shown = self.asking(phone)
            self.assertEqual([a["name"] for a in shown], ["my-pc"])
            number = shown[0]["number"]
            self.assertRegex(number, r"^\d{4}$")
            self.assertNotIn(made["ticket"], json.dumps(shown))
            self.assertEqual(json.loads(self.local("GET", "/jobs", Cookie=home).data)["asking"], shown)
            wrong = f"{(int(number) + 1) % 10000:04}"
            self.assertEqual(self.ask(ticket=made["ticket"], number=wrong)[1], dict(wait=True))
            # 引換券か番号の片方だけ、別の端末からでは使えない。
            self.assertEqual(self.ask("100.64.0.9", ticket=made["ticket"], number=number)[0].status, 410)
            self.assertEqual(self.ask(ticket="0" * 64, number=number)[0].status, 410)
            self.assertEqual(self.ask(ticket=made["ticket"], number=1)[0].status, 400)
            r, done = self.ask(ticket=made["ticket"], number=number)
            self.assertEqual(done, dict(added=True))
            cookie = r.getheader("Set-Cookie").split(";")[0]
            self.assertEqual(self.call("GET", "/jobs", Cookie=cookie, sender="100.64.0.5").status, 200)
            self.assertEqual(self.ask(ticket=made["ticket"], number=number)[0].status, 410)  # 使えるのは 1 回だけ
            self.assertEqual(self.asking(phone), [])
            self.assertEqual([d["name"] for d in remote.registry.list()], ["", "my-pc"])

    def test_numbers_cannot_be_guessed_one_by_one(self):
        """開き直しても、間違えた回数は戻らない。"""
        for n in range(remote_devices.TRIES):
            made = self.ask()[1] if n in (0, 3) else made
            wrong = f"{(int(remote.pairing.waiting()[0]['number']) + 1) % 10000:04}"
            status = self.ask(ticket=made["ticket"], number=wrong)[0].status
            self.assertEqual(status, 423 if n == remote_devices.TRIES - 1 else 200)
        self.assertEqual(remote.pairing.waiting(), [])
        self.assertEqual(self.ask()[0].status, 423)
        self.assertEqual(self.ask("100.64.0.9")[0].status, 200)  # ほかの端末は使える
        with patch.object(remote.time, "time", lambda now=time.time(): now + remote_devices.REST_SECONDS + 1):
            self.assertEqual(self.ask()[0].status, 200)

    def test_new_pc_is_allowed_by_a_registered_phone(self):
        """QR コードを読み取った、登録済みのスマホで許可する。"""
        phone = self.pair()
        with patch.dict(remote.people, {"100.64.0.5": "my-pc"}):
            made = self.ask()[1]
            answer = dict(id=self.asking(phone)[0]["id"], allow=True)
            # 登録していない端末は、自分を許可できない。
            self.assertEqual(self.call("POST", "/allow", answer).status, 401)
            self.assertEqual(self.local("POST", "/allow", answer).status, 401)
            self.assertEqual(self.call("POST", "/allow", answer, Cookie=phone).status, 200)
            self.assertEqual(self.asking(phone), [])
            self.assertEqual(self.call("POST", "/allow", answer, Cookie=phone).status, 404)
            self.assertEqual(self.ask("100.64.0.9", ticket=made["ticket"])[0].status, 410)
            r, done = self.ask(ticket=made["ticket"])
            self.assertEqual(done, dict(added=True))
            self.assertEqual(self.ask(ticket=made["ticket"])[0].status, 410)  # 受け取れるのは 1 回だけ

    def test_code_of_a_new_pc_only_names_the_request(self):
        """QR コードには依頼の番号だけを入れる。読み取っただけでは登録されない。"""
        made = remote.request("100.64.0.5")
        self.assertEqual(made["link"], f"{AWAY}/#allow-{remote.pairing.waiting()[0]['id']}")
        self.assertNotIn(made["ticket"], made["link"])
        self.assertEqual(self.call("POST", "/session", dict(key=made["link"].split("#")[1])).status, 401)
        self.assertEqual(remote.pairing.collect(made["ticket"], "100.64.0.5"), (True, None))

    def test_requests_are_refused_replaced_and_expire(self):
        home = self.local_cookie()
        rows = lambda: json.loads(self.local("GET", "/jobs", Cookie=home).data)["asking"]
        first = self.ask()[1]
        second = self.ask()[1]  # 開き直すと、前の番号は消える
        self.assertEqual(len(rows()), 1)
        self.assertEqual(self.ask(ticket=first["ticket"])[0].status, 410)
        body = dict(id=rows()[0]["id"], allow=False)
        self.assertEqual(self.local("POST", "/allow", body, Cookie=home).status, 200)
        self.assertEqual(self.ask(ticket=second["ticket"])[0].status, 410)
        made = [self.ask(f"100.64.0.{n}") for n in range(20, 24)]
        self.assertEqual([r.status for r, _ in made], [200, 200, 200, 429])
        self.assertTrue(remote.pairing.decide(rows()[0]["id"], True))
        with patch.object(remote.time, "time", lambda now=time.time(): now + remote_devices.ASK_SECONDS + 1):
            self.assertEqual(remote.pairing.waiting(), [])
            self.assertEqual(remote.pairing.collect(made[0][1]["ticket"], "100.64.0.20"), (False, None))  # 許可の後でも、期限は同じ
        self.assertEqual(remote.registry.list(), [])
        self.ask()
        remote.close()
        self.assertEqual(remote.pairing.asking, {})

    def test_only_the_owner_can_ask(self):
        for extra in (dict(sender="100.64.0.3"), dict(Origin="http://evil.example"), dict(X_Voice="0")):
            self.assertEqual(self.call("POST", "/ask", {}, **extra).status, 403)
        self.assertEqual(self.local("POST", "/ask", {}).status, 401)
        self.assertEqual(self.ask(ticket=1)[0].status, 400)
        self.assertEqual(remote.pairing.asking, {})

    def test_only_the_mac_manages_devices(self):
        away, home = self.pair(), self.local_cookie()
        self.assertEqual(self.call("GET", "/remote", Cookie=away).status, 403)
        self.assertEqual(self.call("GET", "/dictionary", Cookie=away).status, 200)
        r = self.call("POST", "/keep", dict(audio=1, result=1), Cookie=away)
        self.assertEqual(r.status, 403)
        for path in ("/auto", "/llm", "/icon", "/quit", "/recorded", "/place", "/mail", "/backup", "/settings"):  # Mac の前にいる人だけの設定
            self.assertEqual(self.call("GET", path, Cookie=away).status, 403)
            r = self.call("POST", path, dict(action="use", name="x:1"), Cookie=away)
            self.assertEqual(r.status, 403)
        for action in ("on", "off", "qr"):
            r = self.call("POST", "/remote", dict(action=action), Cookie=away)
            self.assertEqual(r.status, 403)
        self.assertEqual(self.local("GET", "/remote").status, 401)
        r = self.local("POST", "/remote", dict(action="qr"), Cookie=home)
        self.assertTrue(json.loads(r.data)["qr"].startswith("data:image/svg+xml"))
        self.assertEqual(json.loads(self.local("GET", "/remote", Cookie=home).data)["devices"], 1)

    def test_device_is_kept_until_removed(self):
        cookie = self.pair()
        saved = remote.registry.path.read_text()
        self.assertNotIn(cookie.split("=")[1], saved)
        support.private(self, remote.registry.path, 0o600)
        remote.close()  # 終了と再起動
        self.assertEqual(self.call("GET", "/jobs", Cookie=cookie).status, 403)
        on()
        self.assertEqual(self.call("GET", "/jobs", Cookie=cookie).status, 200)
        remote.forget()
        on()
        self.assertEqual(self.call("GET", "/jobs", Cookie=cookie).status, 401)

    def test_devices_are_listed_and_removed_one_by_one(self):
        first, second, home = self.pair(), self.pair(), self.local_cookie()
        names = {"100.64.0.2": "my-iphone", "100.64.0.5": "my-ipad", "100.64.0.6": "<b>x</b>"}
        support.start(self, remote, people=names)
        for cookie, address in ((first, "100.64.0.2"), (second, "100.64.0.5")):
            r = self.call("GET", "/jobs", Cookie=cookie, sender=address)
            self.assertEqual(r.status, 200)
        r = self.local("GET", "/remote", Cookie=home)
        rows = json.loads(r.data)["list"]
        self.assertEqual([d["name"] for d in rows], ["my-iphone", "my-ipad"])
        self.assertTrue(all(d["active"] and d["seen"] for d in rows))
        saved = json.loads(remote.registry.path.read_text())["devices"]
        self.assertNotIn(saved[0]["digest"].encode(), r.data)
        # 端末の側からは解除できない。
        body = dict(action="remove", id=rows[0]["id"])
        self.assertEqual(self.call("POST", "/remote", body, Cookie=second).status, 403)
        self.assertEqual(self.local("POST", "/remote", body, Cookie=home).status, 200)
        self.assertEqual(self.local("POST", "/remote", body, Cookie=home).status, 404)
        self.assertEqual(self.call("GET", "/jobs", Cookie=first).status, 401)
        self.assertEqual(self.call("GET", "/jobs", Cookie=second, sender="100.64.0.5").status, 200)
        # おかしな名前は控えない。
        self.call("GET", "/jobs", Cookie=second, sender="100.64.0.6")
        self.assertEqual(remote.registry.list()[0]["name"], "my-ipad")

    def test_home_screen_icon_inherits_the_device(self):
        """アイコンは Safari の cookie を使えない。同じ端末のまま、1 回だけ登録を引き継ぐ。"""
        with patch.dict(remote.people, {"100.64.0.2": "my-iphone", "100.64.0.9": "other"}):
            cookie = self.pair()
            self.assertEqual(self.call("POST", "/home").status, 401)
            key = json.loads(self.call("POST", "/home", Cookie=cookie).data)["key"]
            self.assertNotIn(key, remote.registry.path.read_text())
            # もとのブラウザで開いても、鍵は減らず、端末も増えない。
            r = self.call("POST", "/session", dict(key=key), Cookie=cookie)
            self.assertEqual((r.status, r.getheader("Set-Cookie")), (200, None))
            # 別の端末では使えない。
            self.assertEqual(self.call("POST", "/session", dict(key=key), sender="100.64.0.9").status, 401)
            r = self.call("POST", "/session", dict(key=key))
            self.assertEqual((r.status, json.loads(r.data)), (200, {}))
            icon = r.getheader("Set-Cookie").split(";")[0]
            self.assertNotEqual(icon, cookie)
            self.assertEqual(self.call("GET", "/jobs", Cookie=icon).status, 200)
            self.assertEqual(self.call("POST", "/session", dict(key=key)).status, 401)
            self.assertEqual(self.call("POST", "/session", dict(key=key), Cookie=icon).status, 200)
            self.assertEqual(len(remote.registry.list()), 1)
            late = json.loads(self.call("POST", "/home", Cookie=icon).data)["key"]
            with patch.object(remote.time, "time", lambda now=remote.time.time(): now + remote_devices.HOME_SECONDS + 1):
                self.assertEqual(self.call("POST", "/session", dict(key=late)).status, 401)
            # 1 台を解除すれば、どちらからも開けない。
            remote.registry.remove(remote.registry.list()[0]["id"])
            for c in (cookie, icon):
                self.assertEqual(self.call("GET", "/jobs", Cookie=c).status, 401)
            self.assertEqual(self.call("POST", "/session", dict(key=late)).status, 401)

    def test_icon_without_its_key_is_not_asked_for_a_number(self):
        """案内を開き直すと、先に作ったアイコンの鍵は古くなる。それでも同じ端末なら、番号なしで開ける。"""
        with patch.dict(remote.people, {"100.64.0.2": "my-iphone", "fd7a::2": "my-iphone", "100.64.0.9": "other"}):
            cookie = self.pair()
            old = json.loads(self.call("POST", "/home", Cookie=cookie).data)["key"]
            self.call("POST", "/home", Cookie=cookie)
            self.assertEqual(self.call("POST", "/session", dict(key=old)).status, 401)
            self.assertNotIn("added", json.loads(self.call("POST", "/ask", {}, sender="100.64.0.9").data))
            r = self.call("POST", "/ask", {}, sender="fd7a::2")  # 同じ端末の、もう 1 つの住所
            self.assertEqual(json.loads(r.data), dict(added=True))
            icon = r.getheader("Set-Cookie").split(";")[0]
            self.assertEqual(self.call("GET", "/jobs", Cookie=icon).status, 200)
            self.assertEqual(len(remote.registry.list()), 1)
            self.assertNotIn("added", json.loads(self.call("POST", "/ask", {}).data))  # 1 回だけ
            self.call("POST", "/home", Cookie=cookie)
            with patch.object(remote.time, "time", lambda now=remote.time.time(): now + remote_devices.HOME_SECONDS + 1):
                self.assertIsNone(remote.registry.adopt("100.64.0.2"))

    def test_number_is_not_skipped_where_others_have_accounts(self):
        """同じ機械のほかのアカウントは、送り元を偽って受付へ直接つなげる。"""
        cookie = self.pair()
        self.call("POST", "/home", Cookie=cookie)
        with patch.object(server.system, "alone", lambda: False):
            self.assertNotIn("added", json.loads(self.call("POST", "/ask", {}).data))
        self.assertIn("added", json.loads(self.call("POST", "/ask", {}).data))

    def test_a_device_is_never_asked_about_itself(self):
        with patch.dict(remote.people, {"100.64.0.2": "my-iphone", "fd7a::2": "my-iphone", "100.64.0.9": "other"}):
            cookie = self.pair()
            self.call("POST", "/ask", {}, sender="fd7a::2")  # 同じ端末の、別のブラウザ
            mine = remote.pairing.waiting()[0]["id"]
            self.assertEqual(json.loads(self.call("GET", "/jobs", Cookie=cookie).data)["asking"], [])
            self.assertEqual(self.call("POST", "/allow", dict(id=mine, allow=True), Cookie=cookie).status, 404)
            self.call("POST", "/ask", {}, sender="100.64.0.9")
            seen = json.loads(self.call("GET", "/jobs", Cookie=cookie).data)["asking"]
            self.assertEqual([a["name"] for a in seen], ["other"])
            self.assertEqual(len(remote.pairing.waiting()), 2)  # Mac の画面には両方出る

    def test_old_devices_expire(self):
        cookie = self.pair()
        data = remote.registry.load()
        data["devices"][0]["added"] -= remote_devices.DEVICE_SECONDS
        remote.registry.save(data)
        self.assertEqual(self.call("GET", "/jobs", Cookie=cookie).status, 401)

    def connect(self, *states, taken=None, page=""):
        """決めた状態を順に答える tailscale を置き、つなぎ始める。最後の状態は繰り返す。"""
        self.folder = support.Path(self.enterContext(tempfile.TemporaryDirectory()))
        for n, status in enumerate(states):
            (self.folder / f"state{n}").write_text(json.dumps(status))
        (self.folder / "taken").write_text(json.dumps(taken or {}))
        script = self.folder / "tailscale.py"
        script.write_text(FAKE % (str(self.folder), page))
        path = self.folder / "tailscale"
        # 1 行目の #! には、空白のある場所（Application Support など）を書けない
        path.write_text(f"#!/bin/sh\nexec {shlex.quote(sys.executable)} -IB {shlex.quote(str(script))} \"$@\"\n")
        path.chmod(0o755)
        support.start(self, system, TAILSCALE=(str(path),))
        support.start(self, remote, LOOK_SECONDS=0.2, fading=None, people={})
        support.start(self, remote, answers=lambda port: False)
        real = subprocess.Popen

        def popen(command, **options):
            return None if command[0] == "/usr/bin/caffeinate" else real(command, **options)

        support.start(self, remote.subprocess, Popen=popen)
        remote.state.update(remote.CLEAN, phase="off")
        self.addCleanup(remote.close)
        remote.start()

    def until(self, phase):
        for _ in range(300):
            if remote.state["phase"] == phase:
                return
            time.sleep(0.05)
        self.fail(remote.state)

    @unittest.skipIf(support.system.WINDOWS, "Mac だけ")
    def test_connects_and_ends_with_the_app(self):
        self.connect(ready())
        self.until("on")
        self.assertEqual((remote.state["origin"], remote.state["hosts"]), (AWAY, HOSTS))
        self.assertEqual((remote.state["spare"], remote.state["own"]), ("http://100.64.0.1/", ("100.64.0.1",)))
        self.assertEqual(remote.device_name("100.64.0.2"), "my-iphone")
        self.assertEqual(remote.device_name("100.64.0.3"), "")  # ほかの人の端末
        self.assertEqual(remote.device_name("100.64.0.4"), "")  # タグ付きの端末
        self.assertTrue((self.folder / "serving").is_file())
        words = (self.folder / "serving").read_text()
        self.assertIn(f"--proxy-protocol=2 tcp://127.0.0.1:{remote.door}", words)
        self.assertIn("--tcp=80", words)
        self.assertNotIn("--bg", words)
        remote.close()
        self.assertFalse((self.folder / "serving").is_file())
        self.assertEqual(remote.state["phase"], "off")

    @unittest.skipIf(support.system.WINDOWS, "Mac だけ")
    def test_serving_ends_even_if_the_app_is_killed(self):
        self.connect(ready())
        self.until("on")
        remote.runner.guard.stdin.close()  # HereScribeが急に落ちると、ここが閉じる
        for _ in range(100):
            if not (self.folder / "serving").is_file():
                break
            time.sleep(0.05)
        else:
            self.fail("受け渡しが残った")

    @unittest.skipIf(support.system.WINDOWS, "Mac だけ")
    def test_stops_while_tailscale_is_off(self):
        self.connect(ready(), ready(), ready(), dict(BackendState="Stopped"))
        self.until("on")
        self.until("app")
        self.assertEqual(remote.state["origin"], "")
        with patch.object(remote.subprocess, "run") as run:
            self.assertTrue(remote.open_page())
        self.assertEqual(run.call_args.args[0], ["/usr/bin/open", "-a", "Tailscale"])

    def test_what_is_needed_is_told(self):
        off = ready()
        off["CurrentTailnet"]["MagicDNSEnabled"] = False
        tagged = ready()
        tagged["Self"]["Tags"] = ["tag:server"]
        for status, phase in (
            (None, "app"),
            (dict(BackendState="NeedsLogin"), "app"),
            (dict(BackendState="Starting"), "starting"),
            (dict(BackendState="NeedsMachineAuth"), "approve"),
            (off, "dns"),
            (tagged, "tagged"),
        ):
            self.assertEqual(remote.judge(status)["phase"], phase)

    @unittest.skipIf(support.system.WINDOWS, "Mac だけ")
    def test_serve_must_be_enabled_first(self):
        page = "https://login.tailscale.com/f/serve?node=secret"
        self.connect(ready(), page=page)
        self.until("enable")
        self.assertNotIn("secret", json.dumps(remote.view()))
        with patch.object(remote.subprocess, "run") as run:
            self.assertTrue(remote.open_page())
        self.assertEqual(run.call_args.args[0], ["/usr/bin/open", page])

    @unittest.skipIf(support.system.WINDOWS, "Mac だけ")
    def test_other_pages_are_not_opened(self):
        self.connect(ready(), page="https://login.tailscale.com.example.com/")
        self.until("problem")
        self.assertFalse(remote.open_page())

    @unittest.skipIf(support.system.WINDOWS, "Mac だけ")
    def test_does_not_take_the_port_of_another_app(self):
        def web(port):
            return {
                "TCP": {str(port): {"HTTP": True}},
                "Web": {f"mac-mini.example.ts.net:{port}": {"Handlers": {"/": {"Proxy": "http://127.0.0.1:9"}}}},
            }

        self.connect(ready(), taken=web(80))
        self.until("on")
        port = remote.config.values["port"]
        self.assertEqual(remote.state["origin"], f"{AWAY}:{port}")
        remote.close()
        (self.folder / "taken").write_text(json.dumps(web(port)))
        remote.start()
        self.until("problem")  # 一度決めた番号は変えず、理由を伝える
        self.assertIn("ほかのソフト", remote.state["problem"])

    def test_missing_tailscale_is_explained(self):
        support.start(self, system, TAILSCALE=("/nonexistent",))
        remote.state.update(phase="off")
        self.assertIn("Tailscale を入れ", remote.view()["problem"])
        remote.start()
        self.assertIsNone(remote.runner)

    def test_never_public(self):
        for path in (support.ROOT / "app").glob("*.py"):
            code = path.read_text()
            self.assertNotRegex(code, r"""["']funnel|["']--bg""")

    def test_agent_command_steps(self):
        port = int(self.url.rsplit(":", 1)[1])
        opener = support.Path(self.enterContext(tempfile.TemporaryDirectory())) / "open.html"
        support.start(self, connect, HOST=f"127.0.0.1:{port}", OPENER=opener)
        support.start(self, server, OPENER=opener)
        server.write_opener()
        with patch.object(connect.subprocess, "run"), patch.object(remote, "open_page", return_value=True) as opened:
            remote.state.update(phase="dns", problem="DNS")
            self.assertEqual(connect.advance()[::2], ("dns", 3))
            opened.assert_called_once()
            on()
            state, words, code = connect.advance()
            self.assertEqual((state, code), ("pair", 3))
            self.assertIn("http://mac-mini/（開かなければ http://100.64.0.1/）", words)
            self.pair()
            self.assertEqual(connect.advance()[::2], ("connected", 0))


if __name__ == "__main__":
    unittest.main()
