"""スマホをつなぐ画面と、スマホで開いた画面。通信はすべて差し替える。"""

import hashlib
import os
import time
import unittest
from urllib.parse import urlsplit

from . import support
from .test_screen import AUDIO, SETTINGS, STATIC, URL

AWAY = "http://mac-mini/"
SHOTS = os.environ.get("SHOTS")  # 見た目を確かめるときの保存先
PIXEL = support.server.picture("http://mac-mini/#sample")


@unittest.skipUnless(support.sync_playwright, "Playwright と Chrome が必要")
class RemoteScreen(unittest.TestCase):
    def setUp(self):
        tool = support.sync_playwright().start()
        self.addCleanup(tool.stop)
        self.browser = tool.chromium.launch(channel="chrome")
        self.addCleanup(self.browser.close)
        self.remote = dict(phase="off", problem="", devices=0)
        self.actions = []
        self.errors = []
        self.listing_status = self.remote_status = 200
        self.hold = False
        self.icon, self.icon_status = False, 200
        self.asking, self.asked, self.join = [], [], []

    def open(self, url, **viewport):
        page = self.browser.new_page(locale="ja-JP", viewport=viewport)
        page.set_default_timeout(20000)
        page.on("pageerror", lambda e: self.errors.append(str(e)))
        page.route("**/*", self.answer)
        page.goto(url)
        return page

    def answer(self, route):
        req = route.request
        path = urlsplit(req.url).path
        if path == "/" or path.endswith((".css", ".js", ".png")):
            return route.fulfill(path=STATIC / (path[1:] or "index.html"))
        if path == "/remote" and req.method == "GET":
            return route.fulfill(status=self.remote_status, json=self.remote)
        if path == "/remote":
            action = req.post_data_json["action"]
            self.actions.append(action)
            if action == "on":
                self.remote.update(phase="app", problem="オフか")
            if action == "page":
                self.remote.update(phase="on", problem="", address=AWAY, spare="http://100.64.0.1/")
            if action == "remove":
                left = [d for d in self.remote["list"] if d["id"] != req.post_data_json["id"]]
                self.remote.update(list=left, devices=len(left))
            if action == "off":
                self.remote.update(phase="off", devices=0)
            return route.fulfill(json=dict(qr=PIXEL) if action == "qr" else {})
        if path == "/icon":
            if req.method == "POST" and self.icon_status == 200:
                self.icon = req.post_data_json["on"]
            return route.fulfill(status=self.icon_status if req.method == "POST" else 200, json=dict(on=self.icon))
        if path == "/ask":
            body = req.post_data_json
            self.asked.append(body)
            status, answer = self.join.pop(0) if self.join else (200, dict(wait=True))
            if answer.get("added"):
                self.listing_status = 200
            return route.fulfill(status=status, json=answer)
        if path == "/allow":
            self.actions.append(req.post_data_json)
            self.asking = []
            return route.fulfill(json={})
        if path == "/session":
            return route.fulfill(json={})
        if path == "/home":
            return route.fulfill(json=dict(key="b" * 64))
        if path == "/jobs" and req.method == "POST":
            return route.fulfill(status=201, json=dict(id="1" * 32))
        if path == "/jobs":
            usage = dict(running=0, waiting=0, longest=86400)
            body = dict(items=[], settings=SETTINGS, usage=usage, asking=self.asking)
            return route.fulfill(status=self.listing_status, json=body)
        if req.method == "PUT" and self.hold:
            return None  # 送信中のまま止める
        return route.fulfill(json={})

    def shot(self, page, name):
        if SHOTS:
            page.screenshot(path=f"{SHOTS}/{name}.png")

    def tearDown(self):
        self.assertFalse(self.errors)

    def test_desktop_icon(self):
        p = self.open(URL, width=1100, height=800)
        p.click("#menuOpen")
        p.wait_for_selector("#iconOn:not(:checked)")
        p.click("#iconRow")
        p.wait_for_selector("#iconOn:checked:enabled")
        self.assertTrue(self.icon)
        self.shot(p, "icon-on")
        self.icon_status = 409
        p.click("#iconRow")
        p.wait_for_selector("#iconProblem")
        p.wait_for_selector("#iconOn:checked:enabled")  # できなかったときは元の状態に戻る
        self.shot(p, "icon-problem")
        other = self.open(AWAY, width=1100, height=800)  # ほかの PC では出さない
        other.click("#menuOpen")
        self.assertFalse(other.is_visible("#iconGroup"))
        self.shot(other, "icon-away")

    def test_connect_from_the_mac(self):
        p = self.open(URL, width=1100, height=800)
        p.click("#menuOpen")
        p.click("#remoteOpen")
        p.wait_for_selector("#remoteKey")  # つなぐ前も後も、同じ「端末を追加」から始まる
        self.assertFalse(self.actions)  # 開いただけでは始めない
        self.assertEqual(p.evaluate("document.activeElement.id"), "remoteTitle")  # 「戻る」を枠で囲まない
        p.wait_for_timeout(500)
        self.shot(p, "remote-1-off")
        p.click("#remoteKey")
        p.wait_for_selector("#remotePage:has-text('Tailscaleを開く')")
        self.shot(p, "remote-1b-login")
        p.click("#remotePage")
        p.wait_for_selector("#remoteQr")  # つながれば、押し直さなくても続きへ進む
        self.assertIn("Tailscaleをオン", p.inner_text("#remoteHelp"))
        self.assertNotIn("@", p.inner_text("#remoteBox"))  # 画面を人に見せても、アカウントが分からない
        self.shot(p, "remote-2-qr")
        self.assertEqual(p.inner_text("#remoteAddress"), AWAY)  # カメラで読めない PC 用
        self.assertEqual(p.inner_text("#remoteSpare"), "http://100.64.0.1/")
        self.asking = [dict(id="n", name="my-iphone", number="4071")]  # 読み取った端末が、番号を待っている
        p.wait_for_selector("#allowNumber:has-text('4071')")
        p.wait_for_timeout(500)
        self.shot(p, "remote-2b-number")
        self.asking = []
        one = dict(id="a", name="my-iphone", added=time.time(), seen=time.time(), active=True)
        self.remote.update(devices=1, list=[one])
        p.wait_for_selector("#remoteQr", state="hidden")
        self.assertIn("my-iphone", p.inner_text("#remoteList"))  # つながった端末が並ぶので、文では知らせない
        self.assertEqual(p.locator("#remoteList button").count(), 1)  # 1 台でも、その端末だけを解除できる
        self.assertEqual(p.inner_text("#remoteOff"), "すべて解除してオフ")
        look = "e=>[getComputedStyle(e).color,getComputedStyle(e).fontWeight]"
        self.assertEqual(p.eval_on_selector("#remoteList button", look), p.eval_on_selector("#remoteOff", look))
        self.shot(p, "remote-3-added")
        p.click("#remoteOff")
        p.click("#yes")
        p.wait_for_selector("#remoteOff", state="hidden")
        self.assertTrue(p.is_visible("#remoteKey"))
        self.assertEqual(self.actions, ["on", "page", "qr", "off"])

    def test_phone_top_is_one_line_and_one_button(self):
        """説明は折り返さない。黄色の面そのものがボタンで、設定に空の見出しを残さない。"""
        p = self.open(AWAY, width=375, height=800)
        self.assertLess(p.locator("#speechPrivacy").bounding_box()["height"], 30)
        p.click("#menuOpen")
        self.assertEqual(p.locator("#menu h3:visible").all_inner_texts(), ["表示言語"])
        self.assertEqual(p.locator("#menu .rows button:visible").count(), 1)

    def test_phone_is_asked_to_put_an_icon_on_the_home_screen(self):
        """URL を打たせない。登録した直後に案内し、その間だけ、引き継ぎの鍵を URL に付ける。"""
        for agent, word in (("iPhone Version/27.0", "下のボタン"), ("iPhone Version/26.0", "下のボタン"), ("iPhone Version/18.0", "共有"), ("Android", "ブラウザのメニュー")):
            context = self.browser.new_context(
                locale="ja-JP", viewport=dict(width=390, height=844), has_touch=True, is_mobile=True, user_agent=agent
            )
            p = context.new_page()
            p.set_default_timeout(20000)
            p.on("pageerror", lambda e: self.errors.append(str(e)))
            p.route("**/*", self.answer)
            self.listing_status, self.join = 401, [(200, dict(ticket="t", qr=PIXEL))]
            p.goto(AWAY)  # QR コードを読み取った直後。案内の前に、番号を入力してもらう
            p.wait_for_selector("#joinNumber:focus")
            self.assertFalse(p.is_visible("#homeBox"))
            self.join = [(200, dict(added=True))] * 2
            p.locator("#joinNumber").press_sequentially("4071")
            p.wait_for_selector("#homeBox[open]")
            self.join = []
            self.assertIn(word, p.inner_text("#homeSteps"))
            self.assertEqual(p.is_visible("#homePoint"), "iPhone" in agent)  # 矢印は、場所が分かるときだけ
            self.assertEqual(p.url, AWAY + "#" + "b" * 64)
            p.wait_for_timeout(500)
            self.shot(p, "home-" + agent.replace("/", "-"))
            p.click("#homeClose")
            p.wait_for_function("()=>!location.hash")
            p.goto("about:blank")
            p.goto(AWAY)
            p.click("#menuOpen")
            self.assertFalse(p.is_visible("#homeBox"))  # 案内は登録した直後だけ
            p.click("#homeOpen")
            p.wait_for_selector("#homeBox[open]")
            context.close()

    def test_dead_code_is_not_left_on_screen(self):
        """使えなくなった QR コードを出したままにすると、読み取っても必ず失敗する。"""
        self.remote = dict(phase="on", problem="", devices=0, list=[])
        p = self.open(URL, width=1100, height=800)
        p.click("#menuOpen")
        p.click("#remoteOpen")
        p.click("#remoteKey")
        p.wait_for_selector("#remoteQr")
        self.remote_status = 401  # HereScribeを開き直した
        p.wait_for_selector("#remoteQr", state="hidden")

    def test_devices_are_listed_and_removed(self):
        now = time.time()
        rows = [
            dict(id="a", name="my-iphone", added=now - 9e4, seen=now, active=True),
            dict(id="b", name="", added=now - 9e5, seen=now - 8e4, active=False),
        ]
        self.remote = dict(phase="on", problem="", devices=2, list=rows)
        p = self.open(URL, width=1100, height=800)
        p.click("#menuOpen")
        p.click("#remoteOpen")
        p.wait_for_selector("#remoteList li")
        shown = p.inner_text("#remoteList")
        for text in ("my-iphone", "接続中", "名前のない端末", "最後に使用"):
            self.assertIn(text, shown)
        self.shot(p, "remote-4-list")
        p.click("#remoteList li:first-child button")
        self.assertFalse(self.actions)  # 確かめてから解除する
        p.click("#yes")
        p.wait_for_function("document.querySelectorAll('#remoteList li').length===1")
        p.click("#remoteKey")
        p.wait_for_selector("#remoteQr")
        self.assertEqual(self.actions, ["remove", "qr"])

    def test_quit(self):
        p = self.open(URL, width=1100, height=800)
        p.click("#menuOpen")
        p.click("#quit")
        p.wait_for_timeout(500)
        self.shot(p, "quit-1-ask")
        p.click("#cancel")
        self.assertFalse(p.is_visible("#endBox"))  # 間違って押しても終わらない
        p.click("#quit")
        p.click("#yes")
        p.wait_for_selector("#endBox[open]")
        p.keyboard.press("Escape")
        p.wait_for_timeout(500)
        self.assertTrue(p.is_visible("#endBox"))
        self.shot(p, "quit-2-end")
        other = self.open(AWAY, width=390, height=844)  # 手元の機械を、離れた端末からは終わらせない
        other.click("#menuOpen")
        self.assertFalse(other.is_visible("#quit"))

    def test_reason_is_shown(self):
        self.remote = dict(phase="missing", problem="部品がありません。", devices=0)
        p = self.open(URL, width=1100, height=800)
        p.click("#menuOpen")
        p.click("#remoteOpen")
        p.wait_for_function("document.querySelector('#remoteState').textContent.includes('部品')")
        self.assertFalse(p.is_visible("#remoteKey"))
        self.assertFalse(p.is_visible("#remoteOff"))

    def test_phone(self):
        self.hold = True
        p = self.open(AWAY, width=390, height=844)
        p.wait_for_selector("#availability.free")
        self.assertFalse(p.is_visible("#remoteOpen"))
        self.assertNotIn("ドロップ", p.inner_text("main"))
        self.assertNotIn("このMacの中", p.inner_text("main"))
        self.shot(p, "phone-1")
        p.locator("#pick").set_input_files(AUDIO)
        p.click("#start")
        p.wait_for_function("document.querySelector('#taskETA').textContent.includes('開いたまま')")
        self.shot(p, "phone-2-sending")
        # 送っている間は画面を消さない。iPhone では、音のある動画を loop なしで再生しているときだけ効く。
        p.wait_for_function("(v=>v&&!v.paused&&v.currentTime>0&&!v.loop&&!v.muted)(document.querySelector('#awake'))")
        self.assertLessEqual(p.evaluate("document.documentElement.scrollWidth"), 390)

    def test_works_without_a_certificate(self):
        """証明書のないページでは、コピーと SHA-256 の部品をブラウザが止める。自前の計算と書き方で補う。"""
        p = self.open(AWAY, width=390, height=844)
        p.wait_for_selector("#availability.free")
        self.assertEqual(p.evaluate("[isSecureContext,!!crypto.subtle,!!navigator.clipboard]"), [False] * 3)
        for size in (0, 1, 55, 56, 63, 64, 65, 119, 120, 1000, 4 * 1024 * 1024 + 5):
            data = bytes((7 * n + n // 251) % 256 for n in range(size))
            blocks = [data[n : n + 4 * 1024 * 1024] for n in range(0, size, 4 * 1024 * 1024)]
            wanted = hashlib.sha256(b"".join(hashlib.sha256(b).digest() for b in blocks)).hexdigest()
            code = "n=>audioFingerprint(new Blob([Uint8Array.from({length:n},(_,i)=>(7*i+Math.floor(i/251))%256)]))"
            self.assertEqual(p.evaluate(code, size), "sha256-4m-v1:" + wanted, size)
        p.evaluate("document.body.onclick=()=>copyText('一行目\\n二行目').then(()=>document.title='済')")
        p.click("h1, h2")
        p.wait_for_function("document.title==='済'")
        p.context.grant_permissions(["clipboard-read"], origin="http://127.0.0.1:18750")
        p.goto(URL)
        self.assertEqual(p.evaluate("navigator.clipboard.readText()").replace("\r\n", "\n"), "一行目\n二行目")

    def test_full_screens_have_no_dark_bands_on_a_phone(self):
        p = self.open(AWAY, width=390, height=844)
        for box in ("homeBox", "remoteBox", "glossary"):
            for menu in (False, True):
                same = p.evaluate(
                    "([id,menu])=>{const b=document.getElementById(id),m=document.getElementById('menu');if(menu)m.showModal();b.showModal();"
                    "const r=getComputedStyle(b,'::backdrop').backgroundColor===getComputedStyle(b).backgroundColor;b.close();if(menu)m.close();return r}",
                    [box, menu],
                )
                self.assertTrue(same, (box, menu))

    def test_new_device_types_the_number_and_gets_in(self):
        for width, height in ((1100, 800), (390, 844)):
            self.listing_status, self.asked = 401, []
            self.join = [(200, dict(ticket="t", qr=PIXEL))]
            p = self.open(AWAY, width=width, height=height)
            p.wait_for_selector("#joinNumber")
            p.wait_for_timeout(500)
            self.shot(p, f"join-{width}")
            self.assertEqual(p.is_visible("#joinQr"), width > 640)
            p.keyboard.press("Escape")
            p.keyboard.press("Escape")
            p.wait_for_selector("#joinNumber:focus")
            p.locator("#joinNumber").press_sequentially("４a07")  # 全角でもよい。文字は無視する
            self.assertEqual(p.input_value("#joinNumber"), "407")
            self.shot(p, f"join-{width}-typing")
            self.assertFalse([b for b in self.asked if "number" in b])
            p.locator("#joinNumber").press_sequentially("1")
            p.wait_for_selector("#joinState:has-text('番号が違います')")
            self.assertIn(dict(ticket="t", number="4071"), self.asked)
            self.assertEqual(p.input_value("#joinNumber"), "")
            self.shot(p, f"join-{width}-wrong")
            self.join = [(410, {})]
            p.wait_for_selector("#joinAgain")
            self.assertFalse(p.is_visible("#joinWays"))
            self.shot(p, f"join-{width}-late")
            self.join = [(200, dict(ticket="u", qr=PIXEL))]
            p.click("#joinAgain")
            p.wait_for_selector("#joinNumber")
            self.join = [(200, dict(added=True))] * 2
            p.locator("#joinNumber").press_sequentially("0830")
            p.wait_for_selector("#availability.free")
            self.assertFalse(p.is_visible("#joinBox"))
            p.close()

    def test_scanned_code_opens_the_request(self):
        """読み取った依頼だけを出す。番号の見比べは要らないが、「許可」は押してもらう。"""
        key = "c" * 32
        self.asking = [dict(id="r", name="other", number="1111"), dict(id=key, name="my-pc", number="4071")]
        p = self.open(AWAY + "#allow-" + key, width=390, height=844)
        p.wait_for_selector("#allowBox[open]")
        self.assertEqual(p.url, AWAY)
        self.assertIn("my-pc", p.inner_text("#allowBox"))
        self.assertNotIn("番号", p.inner_text("#allowBox"))
        p.wait_for_timeout(500)
        self.shot(p, "allow-scanned")
        self.assertFalse(self.actions)
        p.click("#allowYes")
        p.wait_for_timeout(300)
        self.assertEqual(self.actions, [dict(id=key, allow=True)])
        late = self.open(AWAY + "#allow-" + "d" * 32, width=390, height=844)
        late.wait_for_selector("#notice:has-text('時間切れ')")

    def test_registered_screens_show_the_number(self):
        row = dict(id="r", name="my-pc", number="4071")
        for url, width, height in ((URL, 1100, 800), (AWAY, 390, 844)):
            self.actions, self.asking = [], [row]
            p = self.open(url, width=width, height=height)
            p.wait_for_selector("#allowBox[open]")
            for text in ("my-pc", "4071"):
                self.assertIn(text, p.inner_text("#allowBox"))
            p.wait_for_timeout(500)
            self.shot(p, f"allow-{width}")
            self.assertFalse(p.is_visible("#allowYes"))  # 番号を見せるだけ。相手の画面に入力してもらう
            p.keyboard.press("Enter")
            p.keyboard.press("Space")
            self.assertFalse(self.actions)
            self.asking = []  # 相手が入力した
            p.wait_for_selector("#allowBox", state="hidden", timeout=8000)
            self.asking = [dict(row, id="u")]
            p.wait_for_selector("#allowBox[open]", timeout=8000)
            p.keyboard.press("Escape")
            p.wait_for_selector("#allowBox", state="hidden")
            p.wait_for_timeout(200)
            self.assertEqual(self.actions, [dict(id="u", allow=False)])
            p.close()


if __name__ == "__main__":
    unittest.main()
