"""文書の書式：保存、前の版からの引き継ぎ、画面。"""

import unittest

from . import support
import formats
import reports

auto = support.server.auto
MINE = "custom-" + "a" * 16


class Formats(unittest.TestCase):
    def setUp(self):
        root = support.isolate(self)
        clean = dict(folder="", since=0.0, language="ja", recorders=[], inbox=None, documents=[], titles=True, clock=False)
        support.start(self, auto, STORE=root / "auto.json", state=clean, mounted={})

    def test_save_and_restore(self):
        formats.save("minutes", "決定だけ", "ja")
        self.assertEqual(formats.templates("ja")["minutes"], "決定だけ")
        self.assertEqual(formats.templates("en"), reports.DEFAULTS_EN)
        formats.save("minutes", reports.DEFAULTS["minutes"], "ja")
        self.assertEqual(formats.load()["edits"]["ja"], {})
        formats.save(MINE, "短く", "ja", "日報")
        support.private(self, formats.STORE, 0o600)
        for name in ("日報", "議事録", "文字起こし"):
            with self.assertRaises(formats.Taken):
                formats.save("custom-" + "b" * 16, "x", "ja", name)
        for given in (("nope", "x", "ja"), (MINE, "", "ja", "a"), (MINE, "x", "fr", "a"), (MINE, "x", "ja", "a/b"), ("business", "x", "ja")):
            with self.assertRaises(ValueError, msg=given):
                formats.save(*given)
        self.assertFalse(formats.delete("minutes"))

    def test_formats_of_browsers_are_adopted(self):
        formats.save("summary", "Mac の内容", "ja")
        formats.save(MINE, "短く", "ja", "日報")
        other, same = "custom-" + "b" * 16, "custom-" + "c" * 16
        formats.adopt(
            {other: dict(name="日報", template="長く"), same: dict(name="日報", template="短く"), "bad": dict(name="x", template="y"), "z": 1},
            dict(ja=dict(summary="ブラウザの内容", minutes="決定だけ", nope="x"), en=dict(summary="Short"), fr=dict(summary="x")),
        )
        data = formats.load()
        self.assertEqual({k: v["name"] for k, v in data["custom"].items()}, {MINE: "日報", other: "日報 2"})
        self.assertEqual(data["edits"], dict(ja=dict(summary="Mac の内容", minutes="決定だけ"), en=dict(summary="Short")))

    @unittest.skipUnless(support.sync_playwright, "Playwright と Chrome が必要")
    def test_own_format_on_the_automation_screen(self):
        url = support.serve(self)
        support.start(self, auto, state=dict(auto.state, inbox=dict(path="/tmp/inbox", seen=[]), documents=[]))
        with support.sync_playwright() as w:
            p = w.chromium.launch(channel="chrome").new_page(locale="ja-JP")
            p.set_default_timeout(4500)
            errors = []
            p.on("pageerror", lambda e: errors.append(str(e)))
            p.add_init_script(
                "if(!sessionStorage.x){sessionStorage.x=1;localStorage.setItem('local-transcribe-template-user-v1',"
                "JSON.stringify({'custom-%s':{name:'前の書式',template:'前の内容'}}))}" % ("d" * 16)
            )
            support.sign_in(p, url)
            p.wait_for_function("()=>!localStorage.getItem('local-transcribe-template-user-v1')")
            p.click("#menuOpen")
            p.click("#flowOpen")
            p.click("#documentsOpen")
            own = p.locator("#ownDocuments .formatRow")
            own.first.wait_for()
            self.assertEqual(own.first.inner_text().strip(), "前の書式")
            # もとにする書式を選んで作ると、そのまま自動作成に使われる。
            p.click("#addFormat")
            p.select_option("#formatBase", "minutes")
            self.assertEqual(p.input_value("#instruction"), reports.DEFAULTS["minutes"])
            p.fill("#customName", "議事録")
            p.click("#formatSave")
            self.assertTrue(p.inner_text("#formatProblem"))
            p.fill("#customName", "試験報告")
            p.fill("#instruction", "条件と結果")
            self.assertTrue(p.is_disabled("#formatBase"))
            p.click("#formatSave")
            p.wait_for_selector("#ownDocuments input:checked")
            kind = formats.named("試験報告")
            self.assertEqual(auto.view()["documents"], [kind])
            p.locator("#autoDocuments input[value=actions]").check()
            p.wait_for_function("()=>document.querySelectorAll('#documentsBox input:checked').length===2")
            # 標準の書式も直せて、戻せる。
            p.locator("#autoDocuments button").first.click()
            self.assertTrue(p.is_hidden("#restore"))
            p.fill("#instruction", "一行で")
            p.click("#restore")
            self.assertEqual(p.input_value("#instruction"), reports.DEFAULTS["summary"])
            p.fill("#instruction", "一行で")
            p.click("#formatSave")
            p.wait_for_selector("#formatEdit", state="hidden")
            self.assertEqual(formats.templates("ja")["summary"], "一行で")
            # 消すと、自動作成からも外れる。
            own.filter(has_text="試験報告").locator("button").click()
            p.click("#deleteFormat")
            p.click("#yes")
            p.wait_for_function("()=>document.querySelectorAll('#ownDocuments .formatRow').length===1")
            self.assertEqual(auto.view()["documents"], ["actions"])
            self.assertFalse(errors)


if __name__ == "__main__":
    unittest.main()
