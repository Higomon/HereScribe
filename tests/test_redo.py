"""選んだ区間だけのやり直し。認識器と AI は呼ばない。"""

import io
import json
import os
from pathlib import Path
import time
import unittest
import wave
from unittest.mock import patch

from . import support
import asr
import jobs as s
import note_store
import redo
import server

SHOTS = os.environ.get("SHOTS")
RAW = "[0:00:00]\n始めます。レセプ氏です。はい、どうぞ。\n\n[0:00:20]\n次の議題です。\n\n―――\n録音（0:00:30）\n"
ROWS = [
    dict(start=0, end=12, speaker="話者1", original="始めます。レセプ氏です。"),
    dict(start=12, end=20, speaker="話者2", original="はい、どうぞ。"),
    dict(start=20, end=30, speaker="話者1", original="次の議題です。"),
]


class Redo(unittest.TestCase):
    def setUp(self):
        support.isolate(self)
        audio = io.BytesIO()
        with wave.open(audio, "wb") as f:
            f.setparams((1, 2, 16000, 0, "NONE", ""))
            f.writeframes(bytes(30 * 32000))
        data = audio.getvalue()
        _, made = s.register("a.wav", len(data), corrector=support.MODEL)
        self.job = s.store.items[made["id"]]
        self.assertEqual(s.upload(self.job, io.BytesIO(data), len(data)), 200)
        self.folder = s.directory(self.job)
        (self.folder / "result").write_text(RAW)
        (self.folder / "timings").write_text("[[0.2, 20], [20, 30]]")
        (self.folder / "speakers").write_text(json.dumps(ROWS))
        s.complete(self.job)

    def ask(self, *sections, version=None):
        version = version or note_store.read(self.folder)["version"]
        s.update(self.job, state="done")
        options = dict(ask=dict(version=version, sections=list(sections)), model=support.MODEL, terms="レジェップ".encode())
        return s.operate(self.job, "redo", options)

    def run_with(self, *texts):
        """認識と校正の結果を決めて、案を作る。（案, 聞き取った範囲, 前後の文）を返す。"""
        seen = {}

        def recognize(pieces):
            seen["pieces"] = pieces
            return pieces

        def correct(_, around):
            seen["around"] = around
            return dict(chunks=[dict(text=t) for t in texts])

        rows = redo.run(self.folder, self.job, recognize, correct)
        return rows, seen["pieces"], seen["around"]

    def test_only_the_chosen_part_of_a_chunk_changes(self):
        self.assertEqual(self.ask(0), 202)
        rows, pieces, around = self.run_with("始めます。レジェップ氏です。ええ、どうぞどうぞ。")
        self.assertEqual(pieces, [(0.2, 20)])  # 音声は、最初と同じ区切りで聞く
        self.assertEqual(around, [("", "次の議題です。")])
        self.assertEqual([(r["start"], r["after"]) for r in rows], [(0, "始めます。レジェップ氏です。")])
        self.assertEqual(rows[0]["diff"], [["=", "始めます。レ"], ["-", "セ"], ["+", "ジェッ"], ["=", "プ氏です。"]])
        self.assertEqual(note_store.read(self.folder)["parts"][0]["text"], ROWS[0]["original"])  # 本文はまだ変えない

    def test_separate_and_neighbouring_sections(self):
        self.ask(0, 1, 2)
        rows, pieces, _ = self.run_with("始めます。レジェップ氏です。はい、では、どうぞ。", "次の議題です。")
        self.assertEqual(len(pieces), 2)
        self.assertEqual("".join(r["after"] for r in rows), "始めます。レジェップ氏です。はい、では、どうぞ。次の議題です。")
        self.assertEqual([bool(r["diff"]) for r in rows], [True, True, False])
        self.assertEqual(rows[1]["after"], "はい、では、どうぞ。")

    def test_corrected_text_around_is_shown_to_the_ai(self):
        version = note_store.update(self.folder, dict(version="0", changes={"0": "始めます。レジェップ氏です。", "2": "次の課題です。"}))
        self.assertTrue(version)
        self.ask(1)
        rows, _, around = self.run_with("始めます。レセプ氏です。はい、どうぞ。")
        self.assertEqual(around, [("", "次の課題です。")])
        self.assertFalse(rows[0]["diff"])
        self.ask(2)
        _, _, around = self.run_with("次の議題です。")
        self.assertEqual(around, [("始めます。レジェップ氏です。はい、どうぞ。", "")])
        self.ask(0)
        rows, _, _ = self.run_with("始めます。レセプ氏です。はい、どうぞ。")
        self.assertTrue(rows[0]["edited"])  # 手で直した区間は、画面で選ばれていない状態にする

    def test_split_and_joined_sections(self):
        version = note_store.update(self.folder, dict(version="0", changes={}, split=dict(index=0, at=5, speaker="話者2")))
        note_store.update(self.folder, dict(version=version, changes={}, join=3))
        self.assertEqual([p["text"] for p in note_store.read(self.folder)["parts"]], ["始めます。", "レセプ氏です。", "はい、どうぞ。次の議題です。"])
        self.ask(1, 2)
        rows, pieces, _ = self.run_with("始めます。レジェップ氏です。はい、どうぞ。", "次の議案です。")
        self.assertEqual(len(pieces), 2)
        self.assertEqual([r["after"] for r in rows], ["レジェップ氏です。", "はい、どうぞ。次の議案です。"])

    def test_punctuation_is_kept(self):
        self.assertEqual(redo.settle("始めます。では、レセプ氏", "始めますではレジェップ氏"), "始めます。では、レジェップ氏")
        self.assertEqual(redo.settle("約35度", "約3.5度"), "約3.5度")
        kept = redo.settle("連敗が止まりました。公式の通過です。", "公式の通貨です。")
        self.assertEqual(kept, "連敗が止まりました。公式の通貨です。")  # 今ある文は消えない
        self.assertEqual(redo.settle("えっと、公式です。", "公式です。"), "公式です。")
        # 作り話として外した文は、守らずに消す。ほかの文は、これまでどおり守る
        made = "このように、空を見ています。空を見ています。"
        self.assertEqual(redo.settle("はい。このように、空を見ています。", "はい。", made), "はい。")
        self.assertEqual(redo.settle("はい。次は、病院に行きます。", "はい。", made), "はい。次は、病院に行きます。")
        self.ask(1)
        self.assertFalse(self.run_with("始めますレセプ氏です、はいどうぞ")[0][0]["diff"])

    def test_empty_answer_never_erases_text(self):
        self.ask(0)
        rows, _, _ = self.run_with("")
        self.assertEqual((rows[0]["after"], rows[0]["diff"]), (ROWS[0]["original"], []))

    def test_requests_are_checked(self):
        self.assertEqual(self.ask(0, version="x"), 409)
        for bad in ([], [3], [-1], ["0"], [True], None):
            with self.assertRaises(ValueError):
                s.operate(self.job, "redo", dict(ask=dict(version="0", sections=bad), model=None, terms=b""))
        s.update(self.job, audioDeleted=True)
        self.assertEqual(self.ask(0), 409)

    def test_job_keeps_the_note_and_its_dates(self):
        finished = self.job["finished"]
        self.ask(0)
        self.assertTrue(s.info(self.job)["hasText"])
        s.update(self.job, state="running", started=time.time() - 1)
        self.assertFalse(s.has_output(self.job))
        (self.folder / "redo").write_text("[]")
        self.assertTrue(s.has_output(self.job))
        s.complete(self.job)
        view = s.info(self.job)
        self.assertTrue(view["redo"])
        self.assertEqual(self.job["finished"], finished)  # 変えると、フォルダへの自動の書き出しがもう一度動く
        self.assertFalse((self.folder / "redo-in").exists() or (self.folder / "terms").exists())

    def test_context_replaces_the_neighbours(self):
        found = dict(chunks=[dict(start=0, end=1, cands=dict(wl="あ", qa="い"))], engines=["wl", "qa"], language="ja")
        with patch.object(asr.ollama, "generate", return_value=("い", "stop")) as ask:
            asr.correct(found, "m", lambda *_: None, None, [("前の文", "")])
        self.assertIn("前の文", ask.call_args.args[1])
        self.assertIn("（この後は不明）", ask.call_args.args[1])

    def test_english_words_are_compared_whole(self):
        self.assertEqual(redo.compare("We use netties.", "We use Kubernetes."), [["=", "We use "], ["-", "netties"], ["+", "Kubernetes"], ["=", "."]])


@unittest.skipUnless(support.sync_playwright and support.HAS_FFMPEG, "Playwright と Chrome と ffmpeg が必要")
class RedoScreen(Redo):
    """本物の受付とつないだ画面。"""

    for name in [n for n in dir(Redo) if n.startswith("test_")]:
        locals()[name] = None
    del name

    def setUp(self):
        super().setUp()
        self.url = support.serve(self)
        tool = support.sync_playwright().start()
        self.addCleanup(tool.stop)
        self.browser = tool.chromium.launch(channel="chrome", args=["--mute-audio"])
        self.addCleanup(self.browser.close)
        self.errors = []

    def open(self, **size):
        p = self.browser.new_page(locale="ja-JP", viewport=size or dict(width=1100, height=800))
        p.set_default_timeout(20000)
        p.on("pageerror", lambda e: self.errors.append(str(e)))
        support.sign_in(p, self.url)
        p.click("#list button.name")
        p.wait_for_selector("#sections .section")
        return p

    def shot(self, p, name):
        if SHOTS:
            p.wait_for_timeout(400)
            p.screenshot(path=f"{SHOTS}/{name}.png")

    def finish(self, *texts):
        rows, _, _ = self.run_with(*texts)
        s.update(self.job, state="running", started=time.time() - 1)
        (self.folder / "redo").write_text(json.dumps(rows))
        s.complete(self.job)

    def test_search_jumps_back_to_audio(self):
        p = self.open(width=390, height=844)
        p.fill("#queryInput", "議題")
        p.click("#querySend")
        p.click(".matchRow button:first-of-type")
        p.wait_for_selector(".section.matched")
        self.assertIn("次の議題", p.input_value(".matched textarea"))
        self.assertGreaterEqual(p.evaluate("$('reviewAudio').currentTime"), 16.95)
        self.assertLess(p.evaluate("$('reviewAudio').currentTime"), 20)
        self.assertTrue(p.evaluate("!$('reviewAudio').paused"))
        p.click("#dockPlay")
        for width in (390, 1100):
            p.set_viewport_size(dict(width=width, height=800))
            p.wait_for_timeout(150)
            self.assertTrue(p.evaluate("$('dock').getBoundingClientRect().bottom<=$('queryBar').getBoundingClientRect().top"))
            self.assertTrue(p.evaluate("document.querySelector('.matched').getBoundingClientRect().bottom<=$('dock').getBoundingClientRect().top"))
            self.shot(p, f"play-hit-{width}")
        p.click("#toMatches")
        p.wait_for_selector(".matchRow")
        self.assertFalse(self.errors)

    def test_choose_review_and_replace(self):
        p = self.open()
        p.locator("#sections textarea").nth(1).click()
        self.shot(p, "note-pc")
        p.click("#redoOpen")
        self.assertTrue(p.is_disabled("#redoRun"))
        self.assertFalse(p.is_visible("#dock"))
        p.locator(".section").nth(0).click(position=dict(x=300, y=45))
        p.locator(".pick").nth(2).click()
        self.assertEqual(p.inner_text("#redoCount"), "2区間・22秒")
        self.shot(p, "redo-pick")
        p.click("#redoRun")
        p.wait_for_selector("#redoStop")  # 押した場所に、進み具合と停止を出す
        self.assertFalse(p.is_visible("#redoRun"))
        self.assertTrue(p.is_visible("#dock"))  # 待つ間も聞ける
        self.assertEqual((self.job["kind"], self.job["state"]), ("redo", "queued"))
        s.update(self.job, state="running", started=time.time(), percent=40)
        p.wait_for_selector("#redoCount:has-text('再文字起こし中')")
        self.shot(p, "redo-wait")
        self.assertEqual(json.loads((self.folder / "redo-in").read_text())["chosen"], [0, 2])
        self.finish("始めます。レジェップ氏です。はい、どうぞ。", "次の議案です。")
        p.wait_for_selector("#redoBox[open]")
        self.assertEqual(p.locator("#redoList del").all_inner_texts(), ["セ", "題"])
        self.shot(p, "redo-review")
        for icon in ("#pauseIcon", "#go"):
            p.locator("#redoList button").nth(1).click()
            p.wait_for_selector(f"#redoList li:nth-child(2) use[href='{icon}']", state="attached")
        p.locator("#redoList .redoText").nth(1).click()  # 文を押しても外せる
        self.assertEqual(p.locator("#redoList input").evaluate_all("a=>a.map(b=>b.checked)"), [True, False])
        self.assertEqual(p.inner_text("#redoUse"), "採用する（1区間）")
        self.shot(p, "redo-review-one")
        p.click("#redoUse")
        p.wait_for_selector("#redoBox", state="hidden")
        self.assertEqual([x["text"] for x in note_store.read(self.folder)["parts"]], ["始めます。レジェップ氏です。", "はい、どうぞ。", "次の議題です。"])
        self.assertFalse((self.folder / "redo").exists())
        self.assertTrue(p.locator(".revert").nth(0).is_visible())
        p.wait_for_timeout(2000)
        self.assertFalse(p.is_visible("#redoBox"))
        self.assertFalse(self.errors)

    def test_note_closed_while_waiting_for_the_answer(self):
        """返事を待つ間にノートを閉じても、画面が壊れない。"""
        for path in ("doubts", "redo"):
            with self.subTest(path):
                p, held = self.open(), []
                p.route(f"**/jobs/*/{path}", lambda route: held.append(route))
                if path == "redo":
                    p.click("#redoOpen")
                    p.locator(".pick").nth(0).click()
                    p.click("#redoRun")
                else:
                    p.evaluate("""()=>{note.doubts=[{id:'x',index:0,at:0,time:0,text:'はい'}];drawSections()}""")
                    p.locator(".doubt button").nth(2).click()
                for _ in range(50):
                    if held:
                        break
                    p.wait_for_timeout(50)
                p.evaluate("closeNote(true)")
                p.wait_for_selector("#reader", state="hidden")
                held[0].fulfill(json={})
                p.wait_for_timeout(300)
                self.assertEqual(self.errors, [])
                self.assertEqual(p.inner_text("#notice"), "")  # 成功したのに、失敗の知らせを出さない
                p.close()

    def test_result_waits_until_decided(self):
        """閉じても案は残る。その間に直した区間には使わない。"""
        self.ask(0)
        self.finish("始めます。レジェップ氏です。はい、どうぞ。")
        p = self.open(width=390, height=844)
        p.wait_for_selector("#redoBox[open]")
        self.shot(p, "redo-review-phone")
        p.keyboard.press("Escape")
        p.wait_for_selector("#redoBox", state="hidden")
        self.assertTrue((self.folder / "redo").exists())
        p.locator("#sections textarea").nth(0).fill("書き直しました。")
        p.click("#redoOpen")
        p.wait_for_selector("#redoBox[open]")
        self.assertTrue(p.locator("#redoList input").is_disabled())
        p.click("#redoDrop")
        p.wait_for_selector("#redoBox", state="hidden")
        self.assertFalse((self.folder / "redo").exists())
        p.click("#back")
        p.wait_for_selector("#reader", state="hidden")
        self.assertEqual(note_store.read(self.folder)["parts"][0]["text"], "書き直しました。")
        self.assertFalse(self.errors)

    def test_glossary_is_shown_and_chosen_before_running(self):
        """何を変えて聞き直すのかを、実行の前に見せる。結果にも、使った辞書を出す。"""
        support.start(self, server.dictionary, STORE=self.folder.parent / "words.json")
        server.dictionary.save([["", "レジェップ"], ["議代", "議題"]], server.dictionary.view()["version"])
        sent = {
            "saved": "レジェップ\n議代 → 議題",
            "none": "",
            "file": "学会",
        }
        for kind, terms in sent.items():
            p = self.open(width=390, height=844)
            p.click("#redoOpen")
            p.wait_for_function("document.querySelector('#redoTerms').textContent.includes('2件')")
            p.locator(".pick").nth(0).click()
            if kind == "file":
                with p.expect_file_chooser() as chooser:
                    p.select_option("#redoTerms", kind)
                self.assertTrue(p.is_disabled("#redoRun"))
                self.assertTrue(p.is_visible("#redoPick"))  # 自動で開かなくても、押せば選べる
                chooser.value.set_files(dict(name="用語.txt", mimeType="text/plain", buffer="学会".encode()))
                p.wait_for_selector("#redoRun:enabled")
            else:
                p.select_option("#redoTerms", kind)
            self.shot(p, "redo-dict-" + kind)
            self.assertLessEqual(p.evaluate("document.documentElement.scrollWidth"), 390)
            p.click("#redoRun")
            p.wait_for_selector("#redoStop")
            self.assertEqual((self.folder / "terms").read_text(), terms)
            self.finish("始めます。レジェップ氏です。はい、どうぞ。")
            p.wait_for_selector("#redoBox[open]")
            count = len(terms.splitlines())
            self.assertIn(f"用語辞書 {count}件" if count else "用語辞書 なし", p.inner_text("#redoWith"))
            self.assertEqual(p.inner_text("#redoUse"), "採用する（1区間）")
            self.shot(p, "redo-result-" + kind)
            p.click("#redoDrop")
            p.wait_for_selector("#redoBox", state="hidden")
            p.close()
        self.assertFalse(self.errors)

    def test_starts_from_the_sentence_being_read(self):
        """間違いを見つけた所から始められる。上まで戻らせない。"""
        p = self.open(width=390, height=844)
        self.shot(p, "note-phone")
        for name in ("#redoOpen", "#voicesOpen", "#extract", "#copyText", "#saveMenu"):
            self.assertTrue(p.is_visible(name), name)
        self.assertFalse(p.is_visible(".again >> visible=true"))
        p.locator("#sections textarea").nth(1).click()
        self.shot(p, "note-phone-focus")
        self.assertLessEqual(p.evaluate("document.documentElement.scrollWidth"), 390)
        p.click(".section:nth-child(2) .again")
        self.assertEqual(p.locator(".pick").evaluate_all("a=>a.map(b=>b.checked)"), [False, True, False])
        self.assertEqual(p.inner_text("#redoCount"), "1区間・8秒")
        self.assertFalse(p.is_visible("#noteActs"))
        p.click("#redoCancel")
        for _ in range(2):  # Esc は、選ぶのをやめるだけ。ノートは開いたまま
            p.click("#redoOpen")
            bar, first = p.locator("#redoBar").bounding_box(), p.locator(".section").first.bounding_box()
            self.assertLess(bar["y"] + bar["height"], first["y"])
            self.shot(p, "redo-pick-phone")
            p.keyboard.press("Escape")
            p.wait_for_selector("#redoBar", state="hidden")
            self.assertTrue(p.is_visible("#noteActs"))
        p.locator("#sections textarea").nth(1).click()
        p.keyboard.press("Escape")
        self.assertTrue(p.evaluate("document.querySelector('#reader').open&&!document.activeElement.matches('textarea')"))
        p.click("#saveMenu")
        self.shot(p, "note-phone-save")
        self.assertFalse(self.errors)

    def test_shift_selects_a_range_and_nothing_changed_is_told(self):
        p = self.open(width=390, height=844)
        p.click("#redoOpen")
        p.locator(".pick").nth(0).click()
        p.locator(".pick").nth(2).click(modifiers=["Shift"])
        self.assertIn("3区間", p.inner_text("#redoCount"))
        self.shot(p, "redo-pick-phone")
        self.assertLessEqual(p.evaluate("document.documentElement.scrollWidth"), 390)
        p.click("#redoRun")
        p.click("#redoStop")
        p.wait_for_selector("#redoBar", state="hidden")
        self.assertTrue(p.is_visible("#dock"))
        self.ask(0, 1, 2)
        self.finish("始めます。レセプ氏です。はい、どうぞ。", "次の議題です。")
        p.wait_for_selector("#notice:has-text('変わった所はありませんでした')")
        p.wait_for_timeout(300)
        self.assertFalse((self.folder / "redo").exists())
        self.assertFalse(self.errors)


if __name__ == "__main__":
    unittest.main()
