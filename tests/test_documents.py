"""作った文書を、画面で直し、消し、元に戻す。"""

import io
import os
import time
import unittest
import wave

from . import support
import jobs
try:
    from playwright.sync_api import expect
except ImportError:
    expect = None
import note_service

TEXT = """【概要】
展示は3台と決めた。

【決定事項】
1. 展示は3台にする [0:00:01]
　 変更前は2台
2. チラシを刷る [0:00:12]

【今後の対応】
・下書きを作る｜担当：佐藤｜期限：未定 [0:00:01] [0:00:12]

【議題ごとの要点】
■実演
・1日5回 [0:00:12]

【次回】
なし
"""


class Documents(unittest.TestCase):
    def setUp(self):
        support.isolate(self)
        sound = io.BytesIO()
        with wave.open(sound, "wb") as f:
            f.setnchannels(1)
            f.setsampwidth(2)
            f.setframerate(16000)
            f.writeframes(bytes(24 * 16000 * 2))
        sound = sound.getvalue()
        _, data = jobs.register("会議.wav", len(sound))
        self.job = jobs.store.items[data["id"]]
        self.folder = jobs.directory(self.job)
        self.assertEqual(jobs.upload(self.job, io.BytesIO(sound), len(sound)), 200)
        (self.folder / "result").write_text("[0:00:01]\n原文\n\n[0:00:12]\n報告\n\n―――\n録音（0:00:20）\n")
        jobs.complete(self.job)
        records = {}
        for kind, name in dict(minutes="議事録", summary="要約", split="仕分け", business="業務", private="プライベート", unsure="要確認").items():
            (self.folder / kind).write_text(TEXT if kind == "minutes" else f"{name}の本文\n")
            records[kind] = dict(name=name, model="m", version="0", finished=time.time())
        jobs.update(self.job, records=records)
        self.note = note_service.Note(self.job)

    def mark(self, kind="minutes"):
        return jobs.info(self.job)["outputs"][kind]["mark"]

    def test_edit_and_remove(self):
        first = self.mark()
        after = self.note.edit_report("minutes", "直した\n", first)
        self.assertEqual((self.folder / "minutes").read_text(), "直した\n")
        self.assertEqual(self.mark(), after)
        with self.assertRaises(note_service.Stale):  # 別の画面で直したあと
            self.note.edit_report("minutes", "古い画面から", first)
        for kind, text in (("business", "x"), ("split", "x"), ("minutes", " "), ("minutes", None)):
            with self.assertRaises(ValueError):
                self.note.edit_report(kind, text, self.mark())
        self.note.remove_report("minutes")
        self.assertFalse((self.folder / "minutes").exists())
        with self.assertRaises(note_service.Gone):
            self.note.remove_report("minutes")
        with self.assertRaises(ValueError):  # 仕分けの片方だけは消せない
            self.note.remove_report("private")
        self.note.remove_report("split")
        self.assertEqual(set(jobs.info(self.job)["outputs"]), {"summary"})

    def test_removed_business_document_is_made_from_business_again(self):
        self.job["records"]["minutes"]["source"] = "business"
        self.note.remove_report("minutes")
        self.assertEqual(jobs.source_of(self.job, "minutes"), "business")

    def test_nothing_is_removed_while_working(self):
        jobs.update(self.job, state="running", kind="minutes", report=dict(kind="minutes"))
        with self.assertRaises(note_service.Stale):
            self.note.remove_report("summary")
        with self.assertRaises(note_service.Stale):
            self.note.edit_report("minutes", "x", self.mark())
        self.note.edit_report("summary", "x", self.mark("summary"))

    @unittest.skipUnless(support.sync_playwright, "Playwright と Chrome が必要")
    def test_screen(self):
        url, tool = support.serve(self), support.sync_playwright().start()
        self.addCleanup(tool.stop)
        browser = tool.chromium.launch(channel="chrome", args=["--mute-audio"])
        self.addCleanup(browser.close)
        p = browser.new_page(locale="ja-JP", viewport=dict(width=1000, height=860))
        p.set_default_timeout(20000)
        errors = []
        p.on("pageerror", lambda e: errors.append(str(e)))

        def shot(name):
            if os.environ.get("SHOTS"):
                p.wait_for_timeout(400)
                p.screenshot(path=f"{os.environ['SHOTS']}/{name}.png")

        support.sign_in(p, url)
        p.click("#list .name")
        p.click("#docsTab")
        p.click("#minutesTab")
        p.locator(".docLine").first.wait_for()
        self.assertEqual(p.locator("h3.docLine").all_inner_texts(), ["概要", "決定事項", "今後の対応", "議題ごとの要点", "次回"])
        self.assertEqual(p.locator(".docTime").count(), 5)
        self.assertEqual(p.locator(".tabDrop:visible").count(), 1)
        shot("document")
        # 時刻から聞く
        p.locator(".docTime:enabled").nth(1).click()
        p.wait_for_function("()=>!$('reviewAudio').paused&&$('reviewAudio').currentTime>=12")
        expect(p.locator(".docTime.on")).to_have_count(1)
        p.locator(".docTime.on").click()
        p.wait_for_function("()=>$('reviewAudio').paused")
        # 直した行だけが変わる
        words = p.locator(".docLine.item [contenteditable]")
        words.first.click()
        words.first.evaluate("e=>{getSelection().selectAllChildren(e);getSelection().collapseToEnd()}")
        p.keyboard.type("こと")
        p.locator("#saved", has_text="保存済み").wait_for()
        self.assertEqual((self.folder / "minutes").read_text(), TEXT.replace("3台にする [", "3台にすること ["))
        # 改行で項目が増え、番号も付け直す。空にして消せる
        p.keyboard.press("Enter")
        p.keyboard.type("受付を置く")
        p.wait_for_function("()=>note.doc&&!note.doc.dirty&&!note.doc.saving")
        text = (self.folder / "minutes").read_text()
        self.assertIn("1. 展示は3台にすること [0:00:01]\n2. 受付を置く\n", text)
        self.assertIn("3. チラシを刷る [0:00:12]", text)
        for _ in range(6):
            p.keyboard.press("Backspace")
        p.wait_for_function("()=>note.doc&&!note.doc.dirty&&!note.doc.saving")
        self.assertEqual((self.folder / "minutes").read_text(), TEXT.replace("3台にする [", "3台にすること ["))
        p.wait_for_timeout(2500)  # 定期の更新が来ても、読み直して消さない
        self.assertIn("すること", p.inner_text("#minutesText"))
        # 消して、元に戻す
        p.click("#minutesTab + .tabDrop")
        p.click("#yes")
        p.locator("#undoBar", has_text="議事録を削除").wait_for()
        self.assertEqual(p.locator("#minutesTab").count(), 0)
        shot("document-undo")
        p.click("#undoDrop")
        p.locator("#minutesText", has_text="すること").wait_for()
        self.assertTrue((self.folder / "minutes").exists())
        # 消したままノートを閉じると、消える
        p.click("#minutesTab + .tabDrop")
        p.click("#yes")
        p.click("#back")
        p.wait_for_function("()=>!$('reader').open")
        for _ in range(50):
            if not (self.folder / "minutes").exists():
                break
            time.sleep(0.1)
        self.assertEqual(set(jobs.info(self.job)["outputs"]), {"summary", "split", "business", "private", "unsure"})
        # 仕分けは、確かめてから 3 つとも消す
        p.click("#list .name")
        p.click("#privateTab")
        p.click("#privateTab + .tabDrop")
        p.click("#yes")
        p.locator("#undoBar", has_text="仕分けを削除").wait_for()
        self.assertTrue(p.is_hidden("#subTabs"))
        self.assertEqual(p.locator("#documentTabs button:not(.tabDrop)").all_inner_texts(), ["要約"])
        p.click("#undoDrop")
        p.locator("#businessTab").wait_for()
        for width in (390, 1000):
            p.set_viewport_size(dict(width=width, height=844))
            self.assertLessEqual(p.evaluate("document.documentElement.scrollWidth"), width)
        p.set_viewport_size(dict(width=390, height=844))
        shot("document-phone")
        self.assertFalse(errors)
