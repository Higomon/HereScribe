"""聞くための音（声を強調）。背景を抑えるモデルは呼ばず、代わりのもので確かめる。"""

import io

import os
from pathlib import Path
import subprocess
import tempfile
import threading
import time
import unittest
from unittest.mock import patch

import numpy as np

from . import support
from . import test_redo
import clear_voice
import config
import jobs
import listening

SHOTS = os.environ.get("SHOTS")


class Same:
    """何も変えない、代わりのモデル。"""

    def run(self, samples, rate):
        return type("Out", (), dict(samples=samples.tolist(), sample_rate=rate))


class Pieces(unittest.TestCase):
    def test_length_and_order_are_kept(self):
        samples = np.arange(clear_voice.RATE * 7 + 123, dtype="<f4")
        with patch.object(clear_voice, "denoiser", Same), patch.object(clear_voice, "PIECE", clear_voice.RATE * 2):
            out = np.concatenate(list(clear_voice.cleaned(io.BytesIO(samples.tobytes()), 3)))
        np.testing.assert_array_equal(out, samples)

    def test_no_gap_between_pieces(self):
        """モデルは、渡した音の終わりを無音で返す。つなぎ目にも、録音の終わりにも残さない。"""

        class Late(Same):
            def run(self, samples, rate):
                samples[-640:] = 0
                return super().run(samples, rate)

        for extra in (0, 1, 123, clear_voice.TAIL, clear_voice.TAIL + 1):
            samples = np.ones(clear_voice.RATE * 6 + extra, dtype="<f4")
            with patch.object(clear_voice, "denoiser", Late), patch.object(clear_voice, "PIECE", clear_voice.RATE * 2):
                out = np.concatenate(list(clear_voice.cleaned(io.BytesIO(samples.tobytes()), 3)))
            np.testing.assert_array_equal(out, samples)

    @unittest.skipUnless(support.HAS_FFMPEG, "ffmpeg が必要")
    def test_small_voice_becomes_louder(self):
        folder = Path(self.enterContext(tempfile.TemporaryDirectory()))
        source, target = folder / "in.wav", folder / "out.m4a"
        tone = ["-f", "lavfi", "-i", "sine=f=300:d=6:r=16000", "-af", "volume=-30dB"]
        subprocess.run([config.FFMPEG, "-v", "error", *tone, str(source)], check=True)
        told = []
        with patch.object(clear_voice, "denoiser", Same):
            clear_voice.make(source, target, 6, told.append)

        def heard(path):
            raw = subprocess.run([config.FFMPEG, "-v", "error", "-i", str(path), "-f", "f32le", "-"], capture_output=True, check=True)
            return np.frombuffer(raw.stdout, "<f4")

        before, after = heard(source), heard(target)
        self.assertEqual(told, [99])
        self.assertLess(abs(len(after) - len(before)), 1100)  # 時刻がずれない
        self.assertGreater(np.std(after), np.std(before) * 5)
        self.assertLess(np.abs(after).max(), 1)
        with patch.object(clear_voice, "denoiser", Same), self.assertRaises(SystemExit):
            clear_voice.make(source, target, 60)  # 録音の途中までしか読めなかった


class Started(unittest.TestCase):
    def test_starts_the_way_the_app_starts_it(self):
        """入れた後の環境では、同じフォルダの部品も、自分で場所を足さないと読めない。"""
        command = [*listening.system.PYTHON, str(Path(clear_voice.__file__))]
        said = subprocess.run(command, capture_output=True, text=True, encoding="utf-8", errors="replace").stderr
        self.assertIn("IndexError", said)  # 録音を渡していないので、そこまで進んで止まる
        self.assertNotIn("ModuleNotFoundError", said)

    def test_steps_back(self):
        code = "import sys; sys.path.insert(0, sys.argv[1]); import system; system.step_back()"
        app = str(Path(clear_voice.__file__).parent)
        subprocess.run([*listening.system.PYTHON, "-c", code, app], check=True)


class Making(test_redo.Redo):
    for name in [n for n in dir(test_redo.Redo) if n.startswith("test_")]:
        locals()[name] = None
    del name

    def setUp(self):
        super().setUp()
        for holder in (listening.waiting, listening.failed):
            holder.clear()
        self.enterContext(patch.object(config, "MODELS", self.folder))
        (self.folder / listening.MODEL).touch()
        jobs.shutdown.clear()

    def script(self, text):
        path = self.folder / "clear_voice.py"
        path.write_text("import sys,time\nfrom pathlib import Path\n" + text)
        self.enterContext(patch.object(listening, "__file__", str(self.folder / "listening.py")))

    def test_made_once_and_removed_with_the_audio(self):
        self.script("print(40, flush=True)\nPath(sys.argv[2]).write_bytes(b'x' * 100)")
        self.assertEqual(listening.view(self.job), {})
        listening.ask(self.job)
        listening.ask(self.job)
        self.assertEqual(listening.waiting, [self.job["id"]])
        self.assertEqual(listening.view(self.job), dict(clear=0))
        listening.waiting.clear()
        self.assertTrue(listening.make(self.job))
        self.assertEqual(listening.view(self.job), dict(clear="ready", clearBytes=100))
        self.assertFalse((self.folder / listening.PART).exists())
        self.assertEqual(jobs.audio_sizes()[0][1] - jobs.audio_sizes([self.job])[0][1], 100)
        jobs.drop_audio(self.job)
        self.assertFalse(listening.path(self.job).exists())
        self.assertEqual(listening.view(self.job), dict(clear="none"))

    def test_made_right_after_transcription(self):
        self.enterContext(patch.object(listening, "began", self.job["finished"] + 1))
        self.assertIsNone(listening.due())  # 前からあるノートは、開いたときに作る
        with patch.object(listening, "began", self.job["finished"]):
            self.assertEqual(listening.due(), self.job["id"])
            with patch.object(jobs, "active", (self.job, None)):
                self.assertIsNone(listening.due())  # 文字起こしの邪魔をしない
            listening.failed.add(self.job["id"])
            self.assertIsNone(listening.due())

    def test_stops_when_the_audio_is_deleted(self):
        self.script("print(1, flush=True)\ntime.sleep(60)")
        jobs.drop_audio(self.job)
        began = time.monotonic()
        with patch.object(listening.audio_place, "find", return_value=Path("a")):
            self.assertTrue(listening.make(self.job))
        self.assertLess(time.monotonic() - began, 20)
        self.assertFalse(listening.path(self.job).exists())

    def test_stops_without_progress(self):
        """長さの分からない録音では、進み具合が出ない。それでも、音声を消したらすぐに止まる。"""
        self.script("Path(sys.argv[2]).write_bytes(b'x')\ntime.sleep(60)")
        began = time.monotonic()
        threading.Timer(1, jobs.drop_audio, [self.job]).start()
        self.assertTrue(listening.make(self.job))
        self.assertLess(time.monotonic() - began, 20)
        self.assertFalse((self.folder / listening.PART).exists())

    def test_never_takes_the_sound_of_another_note(self):
        """作る間に元の音声が移り、空いた名前を別のノートが使っても、その音を渡さない。"""
        old, new = self.folder / "old.wav", self.folder / "new.wav"
        old.write_bytes(b"A" * 100)
        self.enterContext(patch.object(listening.audio_place, "ensure", return_value=True))
        place = self.enterContext(patch.object(listening.audio_place, "find", return_value=old))
        self.script("time.sleep(1)\nPath(sys.argv[2]).write_bytes(Path(sys.argv[1]).read_bytes())")

        def swap():
            old.rename(new)
            old.write_bytes(b"B" * 100)
            place.return_value = new

        threading.Timer(0.3, swap).start()
        self.assertTrue(listening.make(self.job))
        self.assertFalse(listening.path(self.job).exists())
        self.assertTrue(listening.make(self.job))  # 新しい場所から作り直す
        self.assertEqual(listening.path(self.job).read_bytes(), b"A" * 100)

    def test_not_asked_twice_and_no_room(self):
        with patch.object(listening, "now", (self.job["id"], None)):
            listening.ask(self.job)
        self.assertEqual(listening.waiting, [])
        with patch.object(listening.shutil, "disk_usage", return_value=type("U", (), dict(free=1000))):
            self.assertFalse(listening.make(self.job))

    def test_audio_stays_when_the_clear_voice_cannot_be_removed(self):
        listening.path(self.job).write_bytes(b"x")
        with patch.object(Path, "unlink", side_effect=PermissionError):  # Windows で再生中
            jobs.drop_audio(self.job)
        self.assertFalse(self.job.get("audioDeleted"))
        self.assertTrue((self.folder / "source").exists())

    def test_failure_leaves_the_original(self):
        self.script("raise SystemExit(1)")
        self.assertFalse(listening.make(self.job))
        listening.failed.add(self.job["id"])
        self.assertEqual(listening.view(self.job), dict(clear="none"))
        self.assertTrue(jobs.has_audio(self.job))


@unittest.skipUnless(support.sync_playwright and support.HAS_FFMPEG, "Playwright と Chrome と ffmpeg が必要")
class HearScreen(test_redo.RedoScreen):
    for name in [n for n in dir(test_redo.RedoScreen) if n.startswith("test_")]:
        locals()[name] = None
    del name

    def setUp(self):
        super().setUp()
        listening.waiting.clear()
        listening.failed.clear()
        self.enterContext(patch.object(config, "MODELS", self.folder))
        (self.folder / listening.MODEL).touch()

    def ready(self):
        silent = ["-f", "lavfi", "-i", "anullsrc=r=16000:cl=mono", "-t", "30", "-c:a", "aac", "-f", "mp4"]
        subprocess.run([config.FFMPEG, "-v", "error", "-y", *silent, str(listening.path(self.job))], check=True)
        listening.waiting.clear()

    def until(self, p, what):
        for _ in range(100):  # 画面の決まりで、wait_for_function は使えない
            if p.evaluate(what):
                return
            p.wait_for_timeout(50)
        self.fail(what)

    def test_original_first_then_clear_from_the_same_place(self):
        p = self.open()
        p.wait_for_selector("#dockPlay", state="visible")
        self.until(p, "document.querySelector('#hear .hearPick').textContent==='声を強調 0%原音'")
        self.assertEqual(listening.waiting, [self.job["id"]])
        src = "document.querySelector('#reviewAudio').src.split('/').at(-1)"
        self.assertEqual(p.evaluate(src), "audio")
        self.shot(p, "hear-wait")
        p.click("#dockPlay")
        p.evaluate("document.querySelector('#reviewAudio').currentTime=9")
        self.ready()
        p.evaluate("refresh()")
        self.until(p, src + "==='clear'")
        self.until(p, "(a=>a.currentTime>=9&&a.currentTime<14&&!a.paused)(document.querySelector('#reviewAudio'))")
        self.assertEqual(p.locator("#hear [aria-pressed=true]").inner_text(), "声を強調")
        self.shot(p, "hear-ready")
        p.keyboard.press("Space")
        p.click("#hear button:has-text('原音')")
        self.until(p, src + "==='audio'")
        self.until(p, "(a=>a.currentTime>=9&&a.paused)(document.querySelector('#reviewAudio'))")
        self.assertFalse(self.errors)

    def test_space_plays_after_choosing_a_sound(self):
        self.ready()
        p = self.open()
        p.wait_for_selector("#hear", state="visible")
        playing = "!document.querySelector('#reviewAudio').paused"
        for name in ("#hear button >> nth=0", "#speed"):
            for tab in (False, True):  # 同じものを選び直すと change は起きず、選択欄が選ばれたまま残る
                if tab:
                    p.keyboard.press("Tab")
                p.focus(name)
                p.keyboard.press("Space")
                self.until(p, playing)
                p.focus(name)
                p.keyboard.press("Space")
                self.until(p, "!(" + playing + ")")
        self.assertFalse(self.errors)

    def test_choosing_beside_a_section(self):
        self.ready()
        p = self.open()
        first, second = (p.locator(f".section:nth-child({n}) .hearPick") for n in (1, 2))
        p.mouse.move(5, 5)
        p.wait_for_selector("#hear", state="visible")
        self.assertFalse(first.is_visible() or second.is_visible())
        p.hover(".section:nth-child(2)")
        top = "document.querySelector('.section:nth-child(3)').getBoundingClientRect().top"
        self.assertTrue(second.is_visible())  # 押す前に分かる
        before = p.evaluate(top)
        p.click(".section:nth-child(1) .transport > button")
        self.until(p, "!document.querySelector('#reviewAudio').paused")
        p.mouse.move(5, 5)
        self.assertTrue(first.is_visible())  # 聞いている区間には、出したままにする
        self.assertFalse(second.is_visible())
        self.assertEqual(p.evaluate(top), before)  # 出ても、本文は動かない
        self.shot(p, "hear-section")
        first.locator("text=原音").click()
        self.until(p, "document.querySelector('#reviewAudio').src.endsWith('/audio')")
        self.until(p, "!document.querySelector('#reviewAudio').paused")
        self.assertEqual(p.locator("#hear [aria-pressed=true]").inner_text(), "原音")  # 下の帯とそろう
        p.keyboard.press("Space")
        self.until(p, "document.querySelector('#reviewAudio').paused")
        p.reload()  # 開き直すと、また「声を強調」から
        p.click("#list button.name")
        self.until(p, "document.querySelector('#reviewAudio').src.endsWith('/clear')")
        self.assertFalse(self.errors)

    def test_what_is_done_while_the_sound_changes_wins(self):
        self.ready()
        p = self.open()
        p.wait_for_selector("#hear", state="visible")
        p.click("#dockPlay")
        p.evaluate("""()=>{document.querySelector('#hear [data-hear=raw]').click();
          const s=$('dockSeek');s.value='18';s.dispatchEvent(new Event('input'))}""")
        self.until(p, "(a=>!a.paused&&a.currentTime>=18&&a.currentTime<22)($('reviewAudio'))")
        p.evaluate("()=>{document.querySelector('#hear [data-hear=clear]').click();pickSections(true)}")
        p.wait_for_timeout(700)
        self.assertTrue(p.evaluate("$('reviewAudio').paused"))
        self.assertTrue(p.evaluate("note.rows.every(r=>r.section.querySelector('.edit').inert)"))
        p.keyboard.press("Escape")
        self.assertTrue(p.evaluate("note.rows.every(r=>!r.section.querySelector('.edit').inert)"))
        p.click("#hear button:has-text('原音')")
        p.click("#back")  # 次に開くノートは、また「声を強調」から
        p.click("#list button.name")
        self.until(p, "$('reviewAudio').src.endsWith('/clear')")
        self.assertFalse(self.errors)

    def test_a_section_stops_after_a_split(self):
        self.ready()
        p = self.open()
        p.wait_for_selector("#dockPlay", state="visible")
        p.click(".section:first-child .transport > button")
        self.until(p, "!$('reviewAudio').paused")
        field = p.locator("#sections textarea").nth(1)
        field.focus()
        field.evaluate("e=>e.setSelectionRange(2,2)")
        p.click(".section:nth-child(2) .split:enabled")
        self.until(p, "note.rows.length===4&&!note.reshaping")
        self.assertEqual(p.evaluate("note.selected"), 0)
        p.evaluate("$('reviewAudio').currentTime=note.parts[0].end-.3")
        self.until(p, "$('reviewAudio').paused")
        self.assertLess(p.evaluate("$('reviewAudio').currentTime"), p.evaluate("note.parts[0].end") + 1)

    def test_save_fails(self):
        self.ready()
        p = self.open()
        p.evaluate("()=>{window.showSaveFilePicker=async()=>{throw new DOMException('','SecurityError')}}")
        p.click("#saveMenu")
        p.click("#saveClear:enabled")
        self.until(p, "$('saveError').textContent.startsWith('音声を保存できません')")
        p.evaluate("""()=>{window.asks=0;window.showSaveFilePicker=()=>{window.asks++;return new Promise((_,no)=>{window.no=no})};
          $('saveClear').click();$('saveClear').click()}""")
        self.assertEqual(p.evaluate("asks"), 1)
        p.evaluate("no(new DOMException('','AbortError'))")
        p.wait_for_selector("#saveClear:enabled")
        self.assertEqual(p.inner_text("#saveError"), "")
        self.assertFalse(self.errors)

    def test_save_the_clear_voice(self):
        p = self.open()
        p.click("#saveMenu")
        p.wait_for_selector("#saveClear:disabled")
        self.assertIn("準備中 0%", p.inner_text("#saveClear"))
        self.ready()
        p.evaluate("refresh()")
        p.wait_for_selector("#saveClear:enabled")
        self.shot(p, "save-clear")
        data = listening.path(self.job).read_bytes()
        p.evaluate("""()=>{window.showSaveFilePicker=async o=>{window.asked=o.suggestedName;
          return {createWritable:async()=>({write:async b=>{window.wrote=b.size},close:async()=>{window.closed_=true}})}}}""")
        p.click("#saveClear")
        self.until(p, "window.closed_===true")
        self.assertEqual(p.evaluate("[asked,wrote]"), ["a_声を強調.m4a", len(data)])
        p.wait_for_selector("#saveBox", state="hidden")
        p.evaluate("()=>{window.showSaveFilePicker=undefined}")  # 場所を選べないブラウザ
        p.click("#saveMenu")
        with p.expect_download() as got:
            p.click("#saveClear")
        self.assertEqual(got.value.suggested_filename, "a_声を強調.m4a")
        self.assertEqual(Path(got.value.path()).read_bytes(), data)
        self.assertFalse(self.errors)

    def test_phone_and_no_model(self):
        self.ready()
        p = self.open(width=390, height=844)
        p.wait_for_selector("#hear", state="visible")
        self.assertLessEqual(p.evaluate("document.documentElement.scrollWidth"), 390)
        p.click(".section:nth-child(2) .transport > button")
        self.shot(p, "hear-phone")
        (self.folder / listening.MODEL).unlink()  # モデルがまだ届いていない
        p.evaluate("refresh()")
        p.wait_for_selector("#hear", state="hidden")
        self.assertTrue(p.evaluate("document.querySelector('#reviewAudio').src.endsWith('/audio')"))
