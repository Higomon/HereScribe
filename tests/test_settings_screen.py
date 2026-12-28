"""設定の保存・初期化の画面。通信は差し替える。Playwright と Chrome が必要。"""

import json
import unittest
from urllib.parse import urlsplit

from . import support
from . import test_screen

FILE = dict(name="設定.json", mimeType="application/json", buffer=b'{"format":"herescribe-settings/1"}')


@unittest.skipUnless(support.sync_playwright, "Playwright と Chrome が必要")
class SettingsScreen(unittest.TestCase):
    def setUp(self):
        test_screen.Screen.setUp(self)
        self.gone = dict(notes=0, audio=0, mark="a", shared=True, mail=dict(to="a@example.com", on=True, names=True, password=False, turn=1))

    def mock_service(self, route):
        req = route.request
        if urlsplit(req.url).path != "/settings":
            return test_screen.Screen.mock_service(self, route)
        if req.method == "GET":
            return route.fulfill(json=dict(format="herescribe-settings/1", dictionary=[]))
        data = req.post_data_json
        self.__dict__.setdefault("asked", []).append(data)
        if data["action"] == "look":
            return route.fulfill(status=getattr(self, "status", 200), json=self.gone)
        return route.fulfill(json=dict(todo=getattr(self, "todo", [])))

    def open(self):
        self.page.click("#menuOpen")
        self.page.click("#wholeOpen")

    def test_save(self):
        self.open()
        with self.page.expect_download() as got:
            self.page.click("#wholeSave")
        self.assertRegex(got.value.suggested_filename, r"^HereScribeの設定_\d{4}-\d\d-\d\d\.json$")
        self.assertEqual(json.loads(got.value.path().read_bytes())["format"], "herescribe-settings/1")

    def test_restore_shows_what_is_left(self):
        self.todo = ["mail", "devices"]
        self.open()
        self.page.set_input_files("#wholeFile", FILE)
        for text in ("a@example.com", "題名・ファイル名・文書名", "ほかの機械と共有"):  # 変わる宛先と保存先を、押す前に見せる
            self.assertIn(text, self.page.inner_text("dialog[open]:has(#yes)"))
        self.page.click("#yes")
        self.page.wait_for_selector("#wholeResult:not([hidden])")
        self.assertEqual(self.page.locator("#wholeTodo button").all_inner_texts(), ["メール通知：Gmailのアプリ パスワードを入力", "スマホ・PC：端末を追加"])
        self.assertEqual([a["action"] for a in self.asked], ["look", "restore"])
        self.assertTrue(self.asked[1]["trim"])
        self.page.click("#wholeTodo button:last-child")
        self.assertTrue(self.page.is_visible("#remoteBox"))
        self.page.click("#remoteClose")
        self.assertTrue(self.page.is_visible("#wholeTodo"))  # 戻ると、次の操作に進める
        self.assertEqual(self.errors, [])

    def test_deleting_is_asked_separately(self):
        self.gone = dict(self.gone, notes=3, audio=5)
        self.open()
        self.page.set_input_files("#wholeFile", FILE)
        self.page.click("#yes")
        self.page.wait_for_function("document.querySelector('#target').textContent.includes('3')")
        self.assertEqual(self.page.get_attribute("#yes", "class"), "danger")
        self.page.click("#cancel")
        self.page.wait_for_selector("#wholeResult:not([hidden])")
        self.assertFalse(self.asked[1]["trim"])

    def test_wrong_file(self):
        self.open()
        self.page.set_input_files("#wholeFile", dict(FILE, buffer=b"x"))
        self.page.wait_for_function("document.querySelector('#wholeProblem').textContent.includes('設定のファイル')")
        self.status = 400
        self.page.set_input_files("#wholeFile", FILE)
        self.page.wait_for_function("document.querySelector('#wholeProblem').textContent.includes('設定のファイル')")
        self.assertFalse(self.page.is_disabled("#wholePick"))

    def test_reset_asks_first(self):
        self.open()
        self.page.click("#wholeReset")
        self.page.click("#cancel")
        self.page.wait_for_selector("#wholeReset:not([disabled])")
        self.assertEqual([a["action"] for a in self.asked], ["look"])
        self.page.click("#wholeReset")
        self.page.click("#yes")
        self.page.wait_for_function("document.querySelector('#wholeDone').textContent==='初期化済み'")
        self.assertTrue(self.page.is_hidden("#wholeTodo"))


if __name__ == "__main__":
    unittest.main()
