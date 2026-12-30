"""自動の取り込みと保存。レコーダーは一時フォルダで代用する。"""

import contextlib
import json
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import time
import unittest
from unittest.mock import patch
import wave

from . import support
import airdrop
import audio_files
import audio_place
import auto
import config
import exporting
import formats
import inbox as inbox_module
import jobs
import recorder_erase
import recorder_parts
import recorder_watch
import reports
import system
import taking

ID = "AAAA-BBBB"


def sound(path, same=False):
    path.parent.mkdir(parents=True, exist_ok=True)
    with wave.open(str(path), "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(16000)
        w.writeframes((b"\0\0" if same else path.name.encode().ljust(40)) * (32000 // (2 if same else 40)))


def at(path):
    """保存先に移して、中身を照合した音声の控え。"""
    return dict(audioAt=str(path), audioSeen=auto.audio_place.seen(path.stat()))


class Auto(unittest.TestCase):
    def setUp(self):
        self.root = support.isolate(self)
        for name in ("volumes/IC RECORDER", "out", "inbox"):
            (self.root / name).mkdir(parents=True)
        self.recorder = self.root / "volumes/IC RECORDER"
        support.start(self, auto, automation=auto.Automation(self.root / "auto.json"))
        support.start(self, inbox_module, SETTLE=0)
        support.start(self, recorder_watch, SHORT=0, GLANCE=-1)
        support.start(self, system, volumes=lambda: set((self.root / "volumes").iterdir()))
        support.start(self, system, volume_id=lambda p: ID, volume_name=lambda p: p.name)
        support.start(self, os.path, ismount=lambda p: True)
        support.start(self, taking.ollama, default=lambda *a: support.MODEL)

    def names(self):
        return sorted(j["name"] for j in jobs.store.items.values() if j["state"] == "queued")

    def reconnect(self):
        auto.automation.recorders.mounted.clear()
        auto.automation.recorders.watch()

    @unittest.skipUnless(support.HAS_FFMPEG, "ffmpeg が必要")
    def test_registered_recorder(self):
        sound(self.recorder / "VOICE/old.wav")
        sound(self.recorder / "VOICE/._old.wav")
        sound(self.recorder / ".Trashes/gone.wav")
        auto.automation.recorders.watch()
        self.assertEqual(self.names(), [])  # 登録するまで、何も取り込まない
        found = auto.automation.view()["found"][0]
        self.assertEqual((found["id"], found["name"], found["count"]), (ID, "IC RECORDER", 1))
        self.assertAlmostEqual(found["latest"], (self.recorder / "VOICE/old.wav").stat().st_mtime)
        self.assertIn("bytes", found)
        self.assertFalse(auto.automation.recorders.add("other", False))
        self.assertTrue(auto.automation.recorders.add(ID, False))
        auto.automation.recorders.watch()
        self.assertEqual(self.names(), [])
        sound(self.recorder / "VOICE/new.wav")
        before = (self.recorder / "VOICE/new.wav").stat().st_mtime_ns
        self.reconnect()
        self.reconnect()
        self.assertEqual(self.names(), ["new.wav"])
        self.assertEqual((self.recorder / "VOICE/new.wav").stat().st_mtime_ns, before)
        self.assertNotIn("new.wav", auto.automation.settings.path.read_text())
        support.private(self, auto.automation.settings.path, 0o600)
        self.assertTrue(auto.automation.recorders.remove(ID))
        sound(self.recorder / "VOICE/later.wav")
        self.reconnect()
        self.assertEqual(self.names(), ["new.wav"])

    @unittest.skipUnless(support.HAS_FFMPEG, "ffmpeg が必要")
    def test_only_the_registered_device_and_only_sound(self):
        ids = {self.recorder: ID}
        with patch.object(system, "volume_id", lambda p: ids.get(p, "")):
            auto.automation.recorders.watch()
            auto.automation.recorders.add(ID, False)
            sound(self.recorder / "VOICE/movie.mp4")
            (self.recorder / "VOICE/memo.txt").write_text("x")
            stick = self.root / "volumes/IC RECORDER 1"
            ids[stick] = "OTHER"
            sound(stick / "stick.wav")
            self.reconnect()
            self.assertEqual(self.names(), [])  # 動画・文書と、登録していない機器
            self.assertEqual([d["id"] for d in auto.automation.view()["found"]], ["OTHER"])

            # 見回りの間に、同じ場所へ別の機器が差し替えられた
            sound(self.recorder / "VOICE/swapped.wav")
            auto.automation.recorders.retry[ID] = 0
            ids[self.recorder] = "SWAPPED"
            auto.automation.switch("erase", True)
            auto.automation.recorders.watch()
            self.assertEqual(self.names(), [])
            self.assertTrue((self.recorder / "VOICE/swapped.wav").exists())

            # 同じ番号の機器が 2 台
            ids.update({self.recorder: ID, stick: ID})
            self.reconnect()
            self.assertEqual(self.names(), [])
            self.assertEqual(auto.automation.view()["problems"]["recorder"], recorder_watch.TWINS)
            shutil.rmtree(stick)
            auto.automation.recorders.watch()
            self.assertEqual(self.names(), ["swapped.wav"])
            self.assertEqual(auto.automation.view()["problems"]["recorder"], "")

    @unittest.skipUnless(support.HAS_FFMPEG, "ffmpeg が必要")
    def test_finished_recording_is_erased_only_when_asked(self):
        voice, kept = self.recorder / "VOICE", self.root / "文字起こし済み"
        kept.mkdir()
        there = lambda: sorted(p.name for p in voice.iterdir())
        sound(voice / "old.wav")
        auto.automation.recorders.watch()
        auto.automation.recorders.add(ID, False)
        sound(voice / "off.wav")
        self.reconnect()
        with patch.dict(auto.audio_place.state, folder=str(kept)):

            def finish(name, **changes):
                j = next(j for j in jobs.store.items.values() if j["name"] == name)
                (jobs.directory(j) / "result").write_text("本文")
                shutil.copyfile(voice / name, kept / name)
                jobs.update(j, **dict(dict(state="done", duration=1.0, **at(kept / name)), **changes))
                return j

            finish("off.wav")
            auto.automation.switch("erase", True)
            names = ("a.wav", "changed.wav", "early.wav", "nocopy.wav", "removed.wav", "short.wav")
            for name in names:
                sound(voice / name)
            self.reconnect()
            self.assertEqual(there(), sorted(["old.wav", "off.wav", *names]))  # 文字起こしの前は消さない
            for name in ("a.wav", "changed.wav"):
                finish(name)
            finish("early.wav", audioAt=None)  # 保存先に移す前
            finish("nocopy.wav", audioAt=str(kept / "ない.wav"))
            finish("removed.wav", state="deleting")
            finish("short.wav", duration=50.0)  # 手元の音声が途中まで
            info = (voice / "changed.wav").stat()  # 大きさと日時が同じで、中身だけ違う
            (voice / "changed.wav").write_bytes(b"x" * info.st_size)
            os.utime(voice / "changed.wav", ns=(info.st_atime_ns, info.st_mtime_ns))
            auto.automation.recorders.watch()
            left = ["changed.wav", "early.wav", "nocopy.wav", "off.wav", "old.wav", "removed.wav", "short.wav"]
            self.assertEqual(there(), left)
            finish("early.wav")
            with patch.object(Path, "unlink", side_effect=PermissionError):
                auto.automation.recorders.watch()
            self.assertEqual((there(), auto.automation.view()["problem"]), (left, recorder_erase.NO_ERASE))
            auto.automation.eraser.retry.clear()
            auto.automation.recorders.watch()
            left.remove("early.wav")
            self.assertEqual((there(), auto.automation.view()["problem"]), (left, ""))
            auto.automation.switch("erase", False)  # オフにしたら、待っていた分も消さない
            finish("short.wav")
            auto.automation.switch("erase", True)
            auto.automation.recorders.watch()
            self.assertEqual(there(), left)
        self.assertRaises(ValueError, auto.automation.switch, "erase", "yes")

    def shown(self):
        return {(r["name"], r["state"]) for r in auto.automation.recorders.listed()["rows"]}

    @unittest.skipUnless(support.HAS_FFMPEG, "ffmpeg が必要")
    def test_what_was_imported_is_shown(self):
        sound(self.recorder / "old1.wav")
        sound(self.recorder / "old2.wav")
        auto.automation.recorders.watch()
        auto.automation.recorders.add(ID, False)
        self.assertEqual(self.shown(), {("old1.wav", "new"), ("old2.wav", "new")})
        sound(self.recorder / "next.wav")
        (self.recorder / "broken.wav").write_bytes(b"x")
        self.assertIn(("next.wav", "waiting"), self.shown())
        self.reconnect()
        self.assertEqual(self.names(), ["next.wav"])
        rows = {r["name"]: r for r in auto.automation.recorders.listed()["rows"]}
        self.assertEqual({n: r["state"] for n, r in rows.items()}, {
            "old1.wav": "new", "old2.wav": "new", "next.wav": "done", "broken.wav": "failed"})
        self.assertEqual(auto.automation.recorders.shown()[0]["counts"], {"done": 1, "new": 2, "failed": 1})
        self.assertTrue(auto.automation.recorders.fetch(rows["old1.wav"]["id"]))  # 1 件だけ選ぶ
        self.assertEqual(auto.automation.recorders.shown()[0]["counts"], {"done": 1, "new": 1, "waiting": 1, "failed": 1})
        auto.automation.recorders.watch()
        self.assertEqual(self.names(), ["next.wav", "old1.wav"])
        self.assertFalse(auto.automation.recorders.fetch(rows["old1.wav"]["id"]))  # 二度は取り込まない
        self.assertTrue(auto.automation.recorders.fetch())  # 残り全部。読めなかった録音は含めない
        auto.automation.recorders.watch()
        self.assertEqual(self.names(), ["next.wav", "old1.wav", "old2.wav"])
        self.assertFalse(auto.automation.recorders.fetch())
        self.assertEqual(auto.automation.recorders.listed()["new"], 0)
        self.assertEqual(auto.automation.recorders.shown()[0]["counts"], {"done": 3, "failed": 1})
        for name in rows:
            self.assertNotIn(name, auto.automation.settings.path.read_text())

    @unittest.skipUnless(support.HAS_FFMPEG, "ffmpeg が必要")
    def test_clear_history_keeps_audio_notes_and_skips_reconnect(self):
        monitor = auto.automation.recorders
        sound(self.recorder / "old.wav")
        monitor.watch()
        monitor.add(ID, False)
        auto.automation.switch("erase", True)
        sound(self.recorder / "first.wav")
        sound(self.recorder / "second.wav")
        self.reconnect()
        first = next(r for r in monitor.recorded() if r["name"] == "first.wav")
        notes = set(jobs.store.items)
        self.assertEqual(len(notes), 2)
        self.assertTrue(monitor.clear_history([first["history"]]))
        self.assertEqual(monitor.shown()[0]["counts"], {"manual": 1, "new": 1, "done": 1})
        self.assertEqual(monitor.listed()["history"], 1)
        self.assertEqual(set(jobs.store.items), notes)
        self.assertTrue((self.recorder / "first.wav").is_file())
        # 再起動してつなぎ直しても、まだのものを一括で選んでも、消した分は取り込まない。
        auto.automation.settings.load()
        with patch.object(monitor, "accept", side_effect=AssertionError):
            self.reconnect()
        self.assertTrue(monitor.fetch())
        monitor.watch()
        self.assertIn(("first.wav", "manual"), self.shown())
        self.assertFalse(monitor.fetch())
        self.assertTrue(monitor.fetch(first["id"], ID))
        monitor.watch()
        self.assertEqual(monitor.shown()[0]["counts"], {"done": 3})
        entry = auto.automation.settings["recorders"][0]["log"][first["id"]]
        self.assertFalse(entry.get("erase"))
        self.assertEqual(len(jobs.store.items), 3)  # 同じ録音は元のノートにつながる
        self.assertFalse(monitor.clear_history([first["history"]]))  # 取り込み直す前の確認は無効

    def test_clear_history_is_atomic_even_when_disconnected(self):
        settings, monitor = auto.automation.settings, auto.automation.recorders
        def recorder(key):
            return dict(id=key, name=key, seen=["same"], log={"same": dict(job="gone", made=1)})

        a, b = recorder("A"), recorder("B")
        settings.save(recorders=[a, b])
        ids = {r["recorder"]: r["history"] for r in monitor.recorded()}
        self.assertNotEqual(ids["A"], ids["B"])
        for invalid in (None, [], "all", [None]):
            with self.assertRaises(ValueError):
                monitor.clear_history(invalid)
        with patch.object(settings, "save", side_effect=OSError):
            with self.assertRaises(OSError):
                monitor.clear_history(list(ids.values()))
        self.assertEqual([a, b], [recorder("A"), recorder("B")])
        self.assertTrue(monitor.clear_history([ids["A"]]))
        self.assertFalse(monitor.clear_history(list(ids.values())))  # 片方は確認中に消えた
        self.assertEqual(monitor.listed()["history"], 1)
        self.assertEqual(b, recorder("B"))
        self.assertTrue(monitor.clear_history([ids["B"]]))
        settings.load()
        self.assertEqual(monitor.recorded(), [])
        self.assertEqual(len(settings["recorders"]), 2)

    @unittest.skipUnless(support.HAS_FFMPEG, "ffmpeg が必要")
    def test_plugged_recorder_is_shown(self):
        watcher = auto.automation.recorders
        state = lambda: [(r["name"], r["done"], r["all"], r["made"]) for r in watcher.shown() if r["here"]]
        watcher.watch()
        self.assertEqual(state(), [])  # 登録していない機器は出さない
        watcher.add(ID, False)
        self.assertEqual(state(), [("IC RECORDER", 0, None, 0)])
        watcher.watch()
        self.assertEqual(state(), [("IC RECORDER", 0, 0, 0)])
        for name in ("a.wav", "b.wav"):
            sound(self.recorder / name)
        seen, take = [], taking.take_group
        with patch.object(taking, "take_group", lambda *a, **k: (seen.append(state()[0][1:]), take(*a, **k))[1]):
            for path in list(watcher.mounted):
                watcher.forget(path)
            watcher.watch()
        self.assertEqual(seen, [(0, 2, 0), (1, 2, 1)])
        self.assertEqual([(r["total"], r["imported"], r["left"]) for r in watcher.shown()], [(2, 2, 0)])
        self.assertEqual(state(), [("IC RECORDER", 2, 2, 2)])
        with patch.object(system, "volumes", lambda: set()):  # 外した
            watcher.watch()
            self.assertEqual(state(), [])
            row = watcher.shown()[0]
            self.assertEqual((row["name"], row["here"]), ("IC RECORDER", False))
            self.assertTrue(row["last"])

    @unittest.skipUnless(support.HAS_FFMPEG, "ffmpeg が必要")
    def test_two_recorders_with_the_same_name(self):
        """見分けは識別子でする。画面では、呼び名を変えられる。"""
        watcher = auto.automation.recorders
        other = self.root / "volumes/IC RECORDER 1"
        other.mkdir()
        with patch.object(system, "volume_id", lambda p: "B" if p == other else "A"), patch.object(system, "volume_name", lambda p: "NO NAME"):
            watcher.watch()
            self.assertTrue(watcher.add("A", False) and watcher.add("B", False))
            self.assertEqual([r["name"] for r in watcher.shown()], ["NO NAME", "NO NAME 2"])
            self.assertTrue(watcher.rename("A", "  胸ポケット用 "))
            self.assertFalse(watcher.rename("C", "x"))
            for bad in ("", " ", "x" * 41, None):
                self.assertRaises(ValueError, watcher.rename, "A", bad)
            rows = watcher.shown()
            self.assertEqual([r["name"] for r in rows], ["胸ポケット用", "NO NAME 2"])
            self.assertIn("free", rows[0])
            for n, folder in enumerate((self.recorder, other)):
                sound(folder / f"REC00{n}.wav")
            self.reconnect()
            self.assertEqual(sorted(watcher.origins().values()), ["NO NAME 2", "胸ポケット用"])
            self.assertEqual([r["name"] for r in watcher.listed("B")["rows"]], ["REC001.wav"])
            self.assertEqual(watcher.listed()["total"], 2)
            take = watcher.take_new

            def broken(source, folder):
                if source["id"] == "A":
                    raise PermissionError
                return take(source, folder)

            with patch.object(watcher, "take_new", broken):
                self.reconnect()
            self.assertEqual([bool(r["problem"]) for r in watcher.shown()], [True, False])  # 1 台の不調を、ほかに出さない
            self.assertTrue(watcher.problem)

    @unittest.skipUnless(support.sync_playwright, "Playwright と Chrome が必要")
    def test_plugged_recorder_on_the_first_screen(self):
        base = dict(id=ID, name="IC RECORDER", here=True, done=0, all=None, made=0, problem="", last=1798400000, free=5_200_000_000, bytes=8_000_000_000)
        rows = []
        support.start(self, auto.automation.recorders, shown=lambda: rows)
        auto.automation.settings.save(recorders=[dict(id=ID, name="NO NAME", seen=[])])
        url = support.serve(self)
        with support.sync_playwright() as w:
            browser = w.chromium.launch(channel="chrome")
            for language in ("ja", "en"):
                rows[:] = [dict(base), dict(id="B", name="NO NAME 2", here=False, last=1798400000)]
                p = browser.new_page(viewport=dict(width=1100, height=800), locale=language)
                p.goto(url + "/#" + support.server.entry)
                steps = (
                    ({}, "録音を確認中", "checking"),
                    (dict(done=1, all=5), "インポート中 2／5件", "importing 2 / 5"),
                    (dict(done=5, made=5, total=18, counts={"done": 16, "new": 2}),
                     ["インポート済み 16件", "登録前の録音 2件"], ["Imported: 16", "Before registration: 2"]),
                    (dict(total=6, counts=dict(waiting=1, failed=2, short=3)),
                     ["インポート待ち 1件", "読み取り不可 2件", "3秒未満 3件"], ["Waiting: 1", "Unreadable: 2", "Under 3 seconds: 3"]),
                    (dict(made=0, all=0, done=0, total=0, counts={}), "録音なし", "No recordings"),
                    (dict(problem="レコーダーを読めません。つなぎ直してください。"), "つなぎ直してください", "Reconnect"),
                )
                for k, (step, ja, en) in enumerate(steps):
                    rows[0].update(step)
                    p.evaluate("refresh()")
                    card = p.locator("#plugged button").first
                    expected = ja if language == "ja" else en
                    card.locator(".deviceNote", has_text=expected[0] if isinstance(expected, list) else expected).wait_for()
                    if isinstance(expected, list):
                        self.assertEqual(card.locator(".deviceNote small").all_text_contents(), expected)
                    if os.environ.get("SHOTS"):
                        p.screenshot(path=f"{os.environ['SHOTS']}/plugged-{language}-{k}.png")
                p.click("#plugged button >> nth=0")
                p.wait_for_selector("#recordedBox[open]")
                p.locator("#recordedTitle", has_text="NO NAME").wait_for()
                p.click("#recordedClose")
                rows.clear()
                p.evaluate("refresh()")
                p.wait_for_selector("#plugged", state="hidden")
            p.evaluate("$('flowOpen').click()")
            p.click("#autoRecorders .rename")
            p.fill("#autoRecorders input", "My pocket")
            if os.environ.get("SHOTS"):
                p.screenshot(path=f"{os.environ['SHOTS']}/recorder-rename.png")
            p.keyboard.press("Enter")
            p.locator("#autoRecorders .rename", has_text="My pocket").wait_for()
            self.assertEqual(auto.automation.settings["recorders"][0]["name"], "My pocket")
            browser.close()

    @unittest.skipUnless(support.HAS_FFMPEG, "ffmpeg が必要")
    def test_picked_recordings_stay_on_the_recorder(self):
        """前から入っていた録音は、選んで取り込んでも、レコーダーから消す対象にしない。"""
        sound(self.recorder / "old.wav")
        auto.automation.recorders.watch()
        auto.automation.recorders.add(ID, False)
        auto.automation.switch("erase", True)
        sound(self.recorder / "next.wav")
        self.reconnect()
        self.assertTrue(auto.automation.recorders.fetch())
        auto.automation.recorders.watch()
        self.assertEqual(self.names(), ["next.wav", "old.wav"])
        log = auto.automation.settings["recorders"][0]["log"]
        self.assertEqual(sorted(bool(e.get("erase")) for e in log.values()), [False, True])

    @unittest.skipUnless(support.HAS_FFMPEG, "ffmpeg が必要")
    def test_name_disappears_with_the_note(self):
        auto.automation.recorders.watch()
        auto.automation.recorders.add(ID, False)
        sound(self.recorder / "a.wav")
        self.reconnect()
        shutil.rmtree(self.recorder)
        auto.automation.recorders.watch()
        self.assertEqual(self.shown(), {("a.wav", "done")})  # 外したあとも、ノートから名前を出す
        jobs.store.items.clear()
        row = auto.automation.recorders.listed()["rows"][0]
        self.assertEqual((row["name"], row["state"], row["deleted"], row["here"]), ("", "done", True, False))

    @unittest.skipUnless(support.HAS_FFMPEG, "ffmpeg が必要")
    def test_same_name_and_size_is_not_taken_for_imported(self):
        """記録のない録音は、名前と大きさが同じノートがあっても隠さない。取り込むと、中身で同じと分かり、ノートは増えない。"""
        sound(self.recorder / "taken.wav")
        sound(self.recorder / "before.wav")
        auto.automation.recorders.watch()
        auto.automation.recorders.add(ID, False)
        file = self.recorder / "taken.wav"
        self.assertEqual(taking.take(file, file.stat().st_size, auto.automation.settings).outcome, taking.CREATED)
        self.assertEqual(self.shown(), {("taken.wav", "new"), ("before.wav", "new")})
        mark = next(r["id"] for r in auto.automation.recorders.recorded() if r["name"] == "taken.wav")
        self.assertTrue(auto.automation.recorders.fetch(mark))
        self.reconnect()
        self.assertEqual(self.shown(), {("taken.wav", "done"), ("before.wav", "new")})
        self.assertEqual(len(jobs.store.items), 1)

    @unittest.skipUnless(support.HAS_FFMPEG, "ffmpeg が必要")
    def test_recordings_wait_when_the_disk_is_full(self):
        auto.automation.recorders.watch()
        auto.automation.recorders.add(ID, True)
        for n in range(3):
            sound(self.recorder / f"{n}.wav")
        with patch.object(jobs, "available", side_effect=[10**9, 10**9, 0]):
            self.reconnect()
        self.assertEqual((len(self.names()), auto.automation.view()["problem"]), (2, recorder_watch.WAITING))
        auto.automation.recorders.retry[ID] = 0
        auto.automation.recorders.watch()
        self.assertEqual((len(self.names()), auto.automation.view()["problem"]), (3, ""))

    def test_unreadable_recording_is_tried_once(self):
        auto.automation.recorders.watch()
        auto.automation.recorders.add(ID, True)
        (self.recorder / "broken.wav").write_bytes(b"x")
        with patch.object(taking, "take", wraps=taking.take) as take:
            self.reconnect()
            self.reconnect()
            self.assertEqual(take.call_count, 1)
        self.assertEqual(self.names(), [])

    def test_blocked_by_macos(self):
        auto.automation.recorders.watch()
        auto.automation.recorders.add(ID, True)
        with patch.object(taking, "recordings", side_effect=PermissionError):
            self.reconnect()
        self.assertEqual(auto.automation.view()["problem"], system.DENIED)

    @unittest.skipUnless(support.HAS_FFMPEG, "ffmpeg が必要")
    def test_watched_folder(self):
        inbox = self.root / "inbox"
        sound(inbox / "before.wav")
        auto.automation.inbox.set(str(inbox))
        sound(inbox / "sub/airdrop.wav")
        with patch.object(inbox_module, "SETTLE", 60):  # 書き込みの途中かもしれない間は待つ
            auto.automation.inbox.watch()
        self.assertEqual(self.names(), [])
        auto.automation.inbox.watch()
        auto.automation.inbox.watch()
        self.assertEqual(self.names(), ["airdrop.wav"])
        shutil.rmtree(inbox)
        auto.automation.inbox.watch()
        self.assertEqual(auto.automation.view()["problem"], inbox_module.NO_INBOX)

    @unittest.skipUnless(support.HAS_FFMPEG, "ffmpeg が必要")
    def test_moved_audio_is_not_imported_again(self):
        """取り込みフォルダの中に音声の保存先を選んでも、移した音声を取り込まない。"""
        place, inbox = auto.audio_place, self.root / "inbox"
        support.start(self, place.system, exclude_from_backup=lambda f: None)
        support.start(self, place.config, in_cloud=lambda p: False)
        auto.automation.inbox.set(str(inbox))
        sound(inbox / "a.wav")
        auto.automation.inbox.watch()
        (j,) = jobs.store.items.values()
        jobs.update(j, state="done", finished=time.time())
        place.choose(str(inbox))
        place.step(jobs)
        self.assertTrue(Path(j["audioAt"]).is_relative_to(inbox))
        for _ in range(3):
            auto.automation.inbox.watch()
        self.assertEqual(len(jobs.store.items), 1)
        auto.automation.inbox.set(str(place.own(inbox)))
        auto.automation.inbox.watch()
        self.assertEqual(auto.automation.view()["problem"], inbox_module.OWN_FOLDER)
        self.assertEqual(len(jobs.store.items), 1)

    def test_settings_take_effect_only_after_save(self):
        auto.automation.switch("erase", False)
        with patch.object(system, "swap", side_effect=OSError):
            for change, value in ((lambda v: auto.automation.switch("erase", v), True), (auto.automation.set_language, "en"), (lambda v: auto.automation.switch("clock", v), True),
                                  (lambda v: auto.automation.switch("titles", v), False), (auto.automation.exporter.set_folder, "other"), (auto.automation.inbox.set, ""),
                                  (auto.automation.documents.set, [dict(kind="minutes")])):
                with self.assertRaises(OSError):
                    change(value)
                self.assertEqual(auto.automation.settings.values, json.loads(auto.automation.settings.path.read_text()))
            auto.audio_place.state["folder"] = "before"
            with self.assertRaises(OSError):
                auto.audio_place.choose("")
            self.assertEqual(auto.audio_place.state["folder"], "before")
        auto.automation.switch("erase", True)
        with patch.object(system, "swap", side_effect=OSError), self.assertRaises(OSError):
            auto.automation.switch("erase", False)
        self.assertFalse(auto.automation.settings.values["erase"])

    def test_clock_of_the_recorder_is_set_unless_turned_off(self):
        file, rest = self.recorder / "MRECSET.TXT", "VOR:0\t//音声\r\nPART:60\r\n\r\n".encode()
        file.write_bytes(b"TIME:19:03 2020/12/25\r\n" + rest)
        self.assertTrue(auto.automation.settings["clock"])  # 初めはオン
        auto.automation.recorders.watch()
        self.assertIn(b"2020/12/25", file.read_bytes())  # 登録していない機器には、書かない
        auto.automation.switch("clock", False)
        auto.automation.recorders.add(ID, False)
        self.assertTrue(auto.automation.view()["clockable"])
        self.reconnect()
        self.assertIn(b"2020/12/25", file.read_bytes())  # オフなら、書かない
        auto.automation.switch("clock", True)
        auto.automation.recorders.watch()
        first, left = file.read_bytes().split(b"\r\n", 1)
        self.assertLess(abs(time.mktime(time.strptime(first.decode(), "TIME:%H:%M %Y/%m/%d")) - time.time()), 130)
        self.assertEqual(left, rest)
        due, = auto.automation.recorders.adjusted.values()
        self.assertLessEqual(due - time.monotonic(), 60)  # 分が変わったら書き直す
        file.write_bytes(b"TIME:19:03 2020/12/25\r\n" + rest)
        with patch.dict(auto.automation.recorders.adjusted, {k: 0 for k in auto.automation.recorders.adjusted}):
            auto.automation.recorders.watch()
        self.assertNotIn(b"2020/12/25", file.read_bytes())
        file.write_bytes(b"TIME:2020-12-25\r\n")  # 知らない形には書かない
        auto.automation.recorders.adjusted.clear()
        auto.automation.recorders.watch()
        self.assertEqual(file.read_bytes(), b"TIME:2020-12-25\r\n")
        with self.assertRaises(ValueError):
            auto.automation.switch("clock", "on")

    @unittest.skipUnless(support.HAS_FFMPEG, "ffmpeg が必要")
    def test_erase_requires_matching_copy_and_each_original(self):
        auto.automation.recorders.watch()
        auto.automation.recorders.add(ID, True)
        auto.automation.switch("erase", True)
        self.parts(("090000", 600), ("091000", 5))
        self.reconnect()
        j, = jobs.store.items.values()
        folder = jobs.directory(j)
        (folder / "result").write_text("本文")
        jobs.update(j, state="done")
        first, second = sorted(self.recorder.rglob("*.WAV"))
        kept = folder / "source"
        original = kept.read_bytes()
        kept.write_bytes(original[:-2] + b"zz")
        auto.automation.recorders.watch()
        self.assertTrue(first.exists() and second.exists())
        kept.write_bytes(original)
        info = first.stat()
        first.write_bytes(first.read_bytes()[:-2] + b"xx")
        os.utime(first, ns=(info.st_atime_ns, info.st_mtime_ns))
        log = auto.automation.settings.values["recorders"][0]["log"]
        log[taking.mark_of(second, self.recorder, second.stat())].pop("fingerprint")
        auto.automation.recorders.watch()
        self.assertTrue(first.exists() and second.exists())

    @unittest.skipUnless(support.HAS_FFMPEG, "ffmpeg が必要")
    def test_unregister_while_checking_prevents_erase(self):
        path = self.recorder / "voice.wav"
        sound(path)
        auto.automation.recorders.watch()
        auto.automation.recorders.add(ID, True)
        auto.automation.switch("erase", True)
        self.reconnect()
        j, = jobs.store.items.values()
        (jobs.directory(j) / "result").write_text("本文")
        jobs.update(j, state="done")
        safe = recorder_erase.safe

        def unregister(job):
            done = safe(job)
            self.assertTrue(done)
            auto.automation.recorders.remove(ID)
            return done

        with patch.object(recorder_erase, "safe", unregister):
            auto.automation.recorders.watch()
        self.assertTrue(path.exists())

    def test_split_time_does_not_wrap(self):
        self.assertEqual(reports.clock(25 * 3600 + 62), "25:01:02")

    def parts(self, *rows):
        """(時分秒, 秒数) の録音を、レコーダーの中に作る。"""
        for n, (clock, seconds) in enumerate(rows):
            path = self.recorder / f"RECORD/R20260613-{clock}.WAV"
            path.parent.mkdir(exist_ok=True)
            with wave.open(str(path), "wb") as w:
                w.setparams((1, 2, 8000, 0, "NONE", ""))
                w.writeframes(bytes([n + 1, 0]) * (8000 * seconds))
            made = recorder_watch.titles.recorded(path.name) + seconds
            os.utime(path, (made, made))

    @unittest.skipUnless(support.HAS_FFMPEG, "ffmpeg が必要")
    def test_split_recording_becomes_one_note(self):
        (self.recorder / "MRECSET.TXT").write_bytes(b"TIME:19:03 2026/12/25\r\nPART:11\t//x\r\n")
        self.parts(
            ("090000", 660), ("091100", 660), ("092201", 90),  # 11 分ごとに分かれた 1 本
            ("092335", 700),  # すぐ次に始めた、別の録音。長さが半端で、次へは続かない
            ("093515", 30),
            ("120000", 660), ("121130", 20),  # 区切りの長さでも、間が空いていれば別
        )
        auto.automation.recorders.watch()
        auto.automation.recorders.add(ID, True)
        self.reconnect()
        made = sorted(jobs.store.items.values(), key=lambda j: j["recorded"])
        self.assertEqual([(j["name"][10:16], round(j["duration"]), j.get("parts")) for j in made], [
            ("090000", 1410, 3), ("092335", 700, None), ("093515", 30, None), ("120000", 660, None), ("121130", 20, None)])
        self.assertEqual(made[0]["partLengths"], [660, 660, 90])
        with wave.open(str(jobs.directory(made[0]) / "source")) as w:  # 順番どおりで、欠けも重なりもない
            data = w.readframes(w.getnframes())
        self.assertEqual(data, b"".join(bytes([n + 1, 0]) * (8000 * s) for n, s in enumerate((660, 660, 90))))
        self.assertEqual({r["state"] for r in auto.automation.recorders.recorded()}, {"done"})
        self.assertFalse(list(jobs.store.root.glob(".working*")))
        auto.automation.recorders.remove(ID)  # 登録し直しても、同じ録音は増えない
        auto.automation.recorders.add(ID, True)
        auto.automation.switch("erase", True)
        self.reconnect()
        self.assertEqual(len(jobs.store.items), 5)
        (jobs.directory(made[0]) / "result").write_text("本文")
        jobs.update(made[0], state="done")
        auto.automation.recorders.watch()  # つないだ録音は、もとの 3 本とも消す
        self.assertEqual(sorted(p.name[10:16] for p in self.recorder.rglob("*.WAV")), ["092335", "093515", "120000", "121130"])

    def test_parts_a_little_shorter_than_the_setting_are_joined(self):
        """設定は 60 分でも、59 分 11 秒ごとに分ける機種がある。"""
        starts = ("222341", "232252", "002203", "012114")
        lengths = dict(zip(starts, (3551.5, 3551.4, 3551.5, 900)))
        rows = []
        for n, clock in enumerate(starts):
            path = self.recorder / f"R202606{13 + (n > 1)}-{clock}.WAV"
            rows.append((clock, path, 1, n))
        support.start(self, recorder_parts.audio_files, longest=lambda: 8 * 3600)  # メモリの少ない機械でも同じ結果にする
        for setting in (3600, 0):  # 設定が読めない機種でも、同じ長さが続けば区切りとみなす
            with patch.object(recorder_parts, "length", lambda p: lengths[p.name[10:16]]), patch.object(recorder_parts, "interval", return_value=setting):
                self.assertEqual([len(g) for g in recorder_parts.chains(rows, self.recorder)], [4])
        lengths["222341"] = 2388  # 途中で止めてすぐ始めた録音は、つながない
        rows[1:] = [(0, self.recorder / "R20260613-230329.WAV", 1, 1)]
        lengths["230329"] = 100
        with patch.object(recorder_parts, "length", lambda p: lengths[p.name[10:16]]), patch.object(recorder_parts, "interval", return_value=3600):
            self.assertEqual([len(g) for g in recorder_parts.chains(rows, self.recorder)], [1, 1])

    @unittest.skipUnless(support.HAS_FFMPEG, "ffmpeg が必要")
    def test_compressed_recordings_are_joined_without_loss(self):
        """小型のレコーダーに多い IMA ADPCM。書かれた速度が正しくなくても、長さを正しく数える。"""
        run = lambda *args: subprocess.run([auto.config.FFMPEG, "-v", "error", *map(str, args)], check=True, capture_output=True).stdout
        sound = lambda p: run("-i", p, "-f", "s16le", "-")
        paths = [self.recorder / f"R20260613-{clock}.WAV" for clock in ("090000", "100000")]
        for path, seconds in zip(paths, (3600, 20)):
            tone = f"sine=frequency={440 + seconds}:sample_rate=48000:duration={seconds}"
            run("-f", "lavfi", "-i", tone, "-c:a", "adpcm_ima_wav", "-block_size", 256, path)
            data = bytearray(path.read_bytes())
            data[28:32] = (24000).to_bytes(4, "little")
            path.write_bytes(data)
            self.assertAlmostEqual(recorder_parts.audio_files.duration(path), seconds, delta=0.1)
        (rows,) = recorder_parts.chains(taking.recordings(self.recorder), self.recorder)
        with recorder_parts.joined([r[1] for r in rows]) as path:
            self.assertAlmostEqual(recorder_parts.audio_files.duration(path), 3620, delta=0.1)
            self.assertEqual(sound(path), sound(paths[0]) + sound(paths[1]))

    @unittest.skipUnless(support.HAS_FFMPEG, "ffmpeg が必要")
    def test_accidental_recordings_are_left_until_chosen(self):
        support.start(self, recorder_watch, SHORT=3)
        self.parts(("090000", 1), ("100000", 4))
        auto.automation.recorders.watch()
        auto.automation.recorders.add(ID, True)
        self.reconnect()
        self.assertEqual([round(j["duration"]) for j in jobs.store.items.values()], [4])
        (short,) = [r for r in auto.automation.recorders.recorded() if r["state"] == "short"]
        self.assertFalse(auto.automation.recorders.fetch())
        self.assertEqual(auto.automation.recorders.shown()[0]["counts"], {"done": 1, "short": 1})
        self.assertTrue(auto.automation.recorders.fetch(short["id"]))
        auto.automation.recorders.watch()
        self.assertEqual(sorted(round(j["duration"]) for j in jobs.store.items.values()), [1, 4])

    @unittest.skipUnless(support.HAS_FFMPEG, "ffmpeg が必要")
    def test_slow_recorder_is_read_once(self):
        """分かれた録音は、レコーダーから 1 回だけ読み、進みを画面に出す。"""
        self.parts(("090000", 600), ("091000", 40))
        auto.automation.recorders.watch()
        auto.automation.recorders.add(ID, False)
        copy, seen, monitor = recorder_parts.audio_files.copy_sound, [], auto.automation.recorders

        def slow(f, out, size, **more):
            if self.recorder in Path(f.name).parents:
                seen.append(Path(f.name).name)
            made = copy(f, out, size, **more)
            if more.get("tell"):
                seen.append(monitor.shown()[0])
            return made

        with patch.object(recorder_parts.audio_files, "copy_sound", slow):
            monitor.fetch(next(r["id"] for r in monitor.recorded()))
            monitor.watch()
        self.assertEqual([x for x in seen if isinstance(x, str)], ["R20260613-090000.WAV", "R20260613-091000.WAV"])
        self.assertEqual([(x["at"], x["all"], x["percent"]) for x in seen if isinstance(x, dict)], [(2, 2, 93), (2, 2, 100)])
        self.assertNotIn("percent", monitor.shown()[0])
        self.assertFalse(list(jobs.store.root.glob(".working*")))
        (j,) = jobs.store.items.values()
        self.assertEqual(j["parts"], 2)

    @unittest.skipUnless(support.HAS_FFMPEG, "ffmpeg が必要")
    def test_damaged_copy_never_erases_the_original(self):
        """手元の写しが壊れたら、原本を消してよい印を付けない。"""
        self.parts(("090000", 600), ("091000", 40))
        monitor, join, damage = auto.automation.recorders, recorder_parts.joined, [True]
        auto.automation.settings.save(erase=True)
        monitor.watch()

        def broken(paths, durations):
            if damage:
                with open(paths[-1], "r+b") as f:
                    f.seek(1000)
                    f.write(b"\0" * 1000)
            return join(paths, durations)

        with patch.object(recorder_parts, "joined", broken):
            monitor.add(ID, True)
            monitor.watch()
        (source,) = auto.automation.settings["recorders"]
        self.assertEqual([e.get("fingerprint") for e in source["log"].values()], [None, None])  # 照合できないので、消されない

    @unittest.skipUnless(support.HAS_FFMPEG, "ffmpeg が必要")
    def test_recording_chosen_during_an_import_is_not_erased(self):
        """取り込んでいる間に選ばれた、前から入っていた録音も、消さない印のまま次の回に取り込む。"""
        sound(self.recorder / "old.wav")
        monitor, copy = auto.automation.recorders, recorder_parts.audio_files.copy_sound
        auto.automation.settings.save(erase=True)
        monitor.watch()
        monitor.add(ID, False)
        self.parts(("090000", 600), ("091000", 40))
        old, chosen = monitor.recorded(), []

        def choose(f, out, size, **more):
            if more.get("tell") and not chosen:
                chosen.append(next(r["id"] for r in monitor.recorded() if r["name"] == "old.wav"))
                self.assertTrue(monitor.fetch(chosen[0]))
            return copy(f, out, size, **more)

        with patch.object(recorder_parts.audio_files, "copy_sound", choose):
            monitor.watch()
        monitor.watch()
        (source,) = auto.automation.settings["recorders"]
        self.assertTrue(source["log"][chosen[0]]["job"])
        self.assertFalse(source["log"][chosen[0]].get("erase"))
        self.assertEqual(source["asked"], [])

    @unittest.skipUnless(support.HAS_FFMPEG, "ffmpeg が必要")
    def test_failure_after_joining_does_not_import_twice(self):
        self.parts(("090000", 600), ("091000", 40))
        monitor, change, broken = auto.automation.recorders, jobs.store.change, [True]

        def full(j, **changes):
            if broken and "plan" in changes:
                broken.clear()
                raise OSError(28, "full")
            return change(j, **changes)

        monitor.watch()
        monitor.add(ID, True)
        with patch.object(jobs.store, "change", full):
            monitor.watch()
            monitor.retry[ID] = 0
            monitor.watch()
        (j,) = jobs.store.items.values()
        self.assertEqual((round(j["duration"]), j["parts"]), (640, 2))

    def test_working_folder_is_never_watched_and_only_ours_is_cleared(self):
        root = jobs.store.root
        for name in ("joining-archive", ".working-memo"):  # 利用者が作ったもの
            (root / name).mkdir()
        with recorder_parts.workplace() as place:
            sound(place / "a.wav")
            self.assertEqual([r for r in taking.recordings(root) if "working" in str(r[1])], [])
            recorder_parts.clear()
            self.assertFalse(place.exists())
        self.assertTrue((root / "joining-archive").exists() and (root / ".working-memo").exists())

    @unittest.skipUnless(support.HAS_FFMPEG, "ffmpeg が必要")
    def test_joined_file_must_hold_the_same_sound(self):
        """つないだ 1 本が壊れていれば、ノートにはしても、原本を消す照合の指紋は控えない。"""
        self.parts(("090000", 600), ("091000", 40))
        monitor, join = auto.automation.recorders, recorder_parts.joined

        @contextlib.contextmanager
        def broken(paths, durations):
            with join(paths, durations) as path:
                self.assertTrue(recorder_parts.faithful(path, paths))
                with open(path, "r+b") as f:
                    f.seek(-1000, 2)
                    f.write(b"\7" * 1000)
                yield path

        monitor.watch()
        with patch.object(recorder_parts, "joined", broken):
            monitor.add(ID, True)
            monitor.watch()
        (source,) = auto.automation.settings["recorders"]
        self.assertEqual([e.get("fingerprint") for e in source["log"].values()], [None, None])

    @unittest.skipUnless(support.HAS_FFMPEG, "ffmpeg が必要")
    def test_joined_sound_is_confirmed_for_each_format(self):
        """つないだ音がもとのままだと確かめられないと、原本を消せない。"""
        for kind, options in (("mp3", ("-ar", "44100")), ("mp3", ("-ar", "32000")), ("wav", ()), ("wav", ("-c:a", "adpcm_ima_wav"))):
            with self.subTest(kind=kind, options=options), tempfile.TemporaryDirectory() as d:
                paths = [Path(d, f"{n}.{kind}") for n in range(2)]
                for n, path in enumerate(paths):
                    subprocess.run([config.FFMPEG, "-v", "error", "-f", "lavfi", "-i", f"sine=frequency={300 + 200 * n}:duration={9 - n}", *options, str(path)], check=True, stdin=subprocess.DEVNULL)
                with recorder_parts.joined(paths) as path:
                    self.assertTrue(recorder_parts.faithful(path, paths))
                    self.assertFalse(recorder_parts.faithful(path, paths[::-1]))

    @unittest.skipUnless(support.HAS_FFMPEG, "ffmpeg が必要")
    def test_chosen_recording_stays_protected_when_it_is_missing_once(self):
        old = self.recorder / "old.wav"
        sound(old)
        monitor = auto.automation.recorders
        auto.automation.settings.save(erase=True)
        monitor.watch()
        monitor.add(ID, False)
        monitor.fetch(monitor.recorded()[0]["id"])
        old.rename(self.root / "away.wav")
        monitor.watch()
        (self.root / "away.wav").rename(old)
        self.reconnect()
        (source,) = auto.automation.settings["recorders"]
        (entry,) = source["log"].values()
        self.assertTrue(entry["job"])
        self.assertFalse(entry.get("erase"))

    @unittest.skipUnless(support.HAS_FFMPEG, "ffmpeg が必要")
    def test_unreadable_part_does_not_stop_the_rest(self):
        self.parts(("090000", 600), ("091000", 40), ("150000", 5))
        monitor, copy = auto.automation.recorders, recorder_parts.audio_files.copy_sound
        broken = lambda f, out, size, **more: copy(f, out, size + ("090000" in str(f.name) if hasattr(f, "name") else 0), **more)
        monitor.watch()
        monitor.add(ID, True)
        with patch.object(recorder_parts.audio_files, "copy_sound", broken):
            monitor.watch()
        self.assertEqual([round(j["duration"]) for j in jobs.store.items.values()], [5])
        self.assertTrue(monitor.problem)

    @unittest.skipUnless(support.HAS_FFMPEG, "ffmpeg が必要")
    def test_choosing_one_part_takes_the_whole(self):
        self.parts(("090000", 600), ("091000", 40), ("150000", 5))
        auto.automation.recorders.watch()
        auto.automation.recorders.add(ID, False)
        self.assertTrue(auto.automation.recorders.fetch(next(r["id"] for r in auto.automation.recorders.recorded() if "091000" in r["name"])))
        auto.automation.recorders.watch()
        (j,) = jobs.store.items.values()
        self.assertEqual((j["parts"], round(j["duration"]), j["guess"]), (2, 640, False))
        part = next(r["id"] for r in auto.automation.recorders.recorded() if "091000" in r["name"])
        self.assertFalse(auto.automation.recorders.fetch(part))  # ノートがあるうちは、増やさない
        jobs.operate(j, "delete")
        jobs.store.items.clear()
        self.assertTrue(auto.automation.recorders.fetch(part))  # ノートを消した録音は、もう一度取り込める
        auto.automation.recorders.watch()
        (j,) = jobs.store.items.values()
        self.assertEqual((j["parts"], round(j["duration"])), (2, 640))

    @unittest.skipUnless(support.HAS_FFMPEG, "ffmpeg が必要")
    def test_parts_are_taken_separately_when_joining_fails(self):
        self.parts(("090000", 600), ("091000", 40))
        auto.automation.recorders.watch()
        with patch.object(recorder_parts, "joined", side_effect=ValueError):
            auto.automation.recorders.add(ID, True)
            self.reconnect()
        self.assertEqual(len(jobs.store.items), 2)

    @unittest.skipUnless(support.HAS_FFMPEG, "ffmpeg が必要")
    def test_same_recording_is_imported_once(self):
        inbox = self.root / "inbox"
        auto.automation.inbox.set(str(inbox))
        for name in ("a.wav", "copy.wav"):
            sound(inbox / name, True)
        auto.automation.inbox.watch()
        self.assertEqual(len(jobs.store.items), 1)
        self.assertEqual(auto.automation.view()["taken"], 1)
        (j,) = jobs.store.items.values()
        jobs.rename(j, "定例")
        sound(self.recorder / "VOICE/b.wav", True)
        auto.automation.recorders.watch()
        auto.automation.recorders.add(ID, True)
        self.reconnect()
        self.assertEqual([r["state"] for r in auto.automation.recorders.recorded()], ["done"])
        self.assertEqual(len(jobs.store.items), 1)
        with wave.open(str(inbox / "other.wav"), "wb") as w:  # 長さが同じでも、中身が違えば別の録音
            w.setparams((1, 2, 16000, 0, "NONE", ""))
            w.writeframes(b"\1\0" * 16000)
        auto.automation.inbox.watch()
        self.assertEqual(len(jobs.store.items), 2)

    def finished(self, name="会議.wav"):
        _, made = jobs.register(name, 1)
        j = jobs.store.items[made["id"]]
        (jobs.directory(j) / "result").write_text("[0:00:00]\n本文\n\n―――\n元の録音（0:00:01）\n")
        jobs.update(j, state="done", finished=time.time())
        return j

    def test_results_are_saved_once(self):
        self.finished("前からある.wav")
        out = self.root / "out"
        auto.automation.exporter.export()
        time.sleep(0.01)
        auto.automation.exporter.set_folder(str(out))
        j = self.finished()
        auto.automation.exporter.export()
        auto.automation.exporter.export()
        files = list(out.iterdir())
        self.assertEqual(len(files), 1, files)  # 決める前にできた分は書き出さない
        self.assertTrue(files[0].name.endswith("_会議_文字起こし.txt"))
        self.assertIn("本文", files[0].read_text())
        for turn in (1, 2):  # 作り直した文書は、別のファイルになる
            (jobs.directory(j) / "minutes").write_text(f"議事録{turn}")
            record = dict(name="議事録", model="m", version="0", finished=time.time())
            jobs.update(j, kind="minutes", report=dict(kind="minutes"), records=dict(minutes=record))
            auto.automation.exporter.export()
        self.assertEqual(len(list(out.glob("*議事録*"))), 2)

    def test_missing_folder_is_reported_and_retried(self):
        out = self.root / "out"
        auto.automation.exporter.set_folder(str(out))
        self.finished()
        os.rename(out, self.root / "away")
        auto.automation.exporter.export()
        self.assertEqual(auto.automation.view()["problem"], exporting.NO_FOLDER)
        os.rename(self.root / "away", out)
        auto.automation.exporter.export()
        self.assertEqual((len(list(out.iterdir())), auto.automation.view()["problem"]), (1, ""))

    def test_first_start_waits_for_airdrop(self):
        place = self.root / "inbox"
        with patch.object(auto.system, "downloads", lambda: place), patch.object(auto.system, "AIRDROP", True):
            auto.automation.load()
            self.assertEqual((auto.automation.view()["inbox"], auto.automation.view()["airdrop"]), (str(place), True))
            auto.automation.inbox.set("")  # やめたら、次の起動でも戻さない
            auto.automation.settings.values.update(inbox=dict(path="x", seen=[]))
            auto.automation.load()
        self.assertEqual(auto.automation.view()["inbox"], "")

    def test_first_start_without_airdrop_is_off(self):
        with patch.object(auto.system, "AIRDROP", False):
            auto.automation.load()
            self.assertEqual((auto.automation.view()["inbox"], auto.automation.view()["airdrop"]), ("", None))

    def test_only_airdropped_audio_is_taken(self):
        inbox, came = self.root / "inbox", set()
        with patch.object(auto.system, "downloads", lambda: inbox), patch.object(auto.system, "AIRDROP", True), patch.object(
            auto.system, "airdropped", lambda p: p.name in came
        ), patch.object(inbox_module, "SETTLE", 0):
            auto.automation.inbox.set_airdrop(True)
            sound(inbox / "music.wav")
            auto.automation.inbox.watch()
            self.assertEqual(len(jobs.store.items), 0)
            with wave.open(str(inbox / "voice.wav"), "wb") as w:
                w.setparams((1, 2, 16000, 0, "NONE", ""))
                w.writeframes(b"\3\1" * 70000)
            came.add("voice.wav")
            auto.automation.inbox.watch()
            self.assertEqual([j["name"] for j in jobs.store.items.values()], ["voice.wav"])
            auto.automation.inbox.set_airdrop(False)  # すべてに変えても、前からある音声は取り込まない
            auto.automation.inbox.watch()
            self.assertEqual(len(jobs.store.items), 1)

    def test_airdropped_audio_goes_through_its_folders(self):
        inbox = self.root / "inbox"
        kept = audio_place.own(self.root)
        work = audio_place.beside(kept)
        kept.mkdir(parents=True)
        names = lambda folder: sorted(p.name for p in folder.iterdir() if p.is_file())
        with patch.object(auto.system, "downloads", lambda: inbox), patch.object(auto.system, "AIRDROP", True), patch.object(
            auto.system, "airdropped", lambda p: True
        ), patch.object(inbox_module, "SETTLE", 0), patch.dict(auto.audio_place.state, folder=str(kept)), patch.object(auto.system, "exclude_from_backup", lambda f: None):
            auto.automation.inbox.set_airdrop(True)
            for name in ("a.wav", "b.wav", "c.wav"):
                sound(inbox / name)
            os.utime(inbox / "a.wav", (1000, 1000))
            again = (inbox / "a.wav").read_bytes()
            auto.automation.inbox.watch()
            auto.automation.inbox.watch()
            jobs_by = {j["name"]: j for j in jobs.store.items.values()}
            self.assertEqual((names(inbox), names(work), len(jobs_by)), ([], ["a.wav", "b.wav", "c.wav"], 3))
            auto.automation.inbox.set_airdrop(True)  # 途中で設定を変えても、片づけは続く
            jobs.update(jobs_by["a.wav"], state="done")
            auto.automation.airdrop.tidy()  # 保存先に移す前は、消さない
            self.assertEqual(names(work), ["a.wav", "b.wav", "c.wav"])
            jobs.update(jobs_by["a.wav"], audioAt=str(kept / "日時_a.wav"))
            auto.automation.airdrop.tidy()  # 写しが見当たらない間も、消さない
            self.assertEqual(names(work), ["a.wav", "b.wav", "c.wav"])
            shutil.copyfile(work / "a.wav", kept / "日時_a.wav")
            (kept / "日時_b.mp3").write_bytes(b"x")
            jobs.update(jobs_by["b.wav"], state="done", audioAt=str(kept / "日時_b.mp3"))
            auto.automation.airdrop.tidy()  # 保存先の中身を確かめる前も、消さない
            self.assertEqual(names(work), ["a.wav", "b.wav", "c.wav"])
            jobs.update(jobs_by["a.wav"], **at(kept / "日時_a.wav"))
            jobs.update(jobs_by["b.wav"], **at(kept / "日時_b.mp3"))
            auto.automation.airdrop.tidy()
            self.assertEqual((names(work), names(kept)), (["c.wav"], ["b.wav", "日時_a.wav", "日時_b.mp3"]))
            jobs.update(jobs_by["c.wav"], state="deleting")
            auto.automation.airdrop.tidy()  # ノートを消したら、元の場所に戻す
            self.assertEqual((names(inbox), names(work), auto.automation.settings.values["came"]), (["c.wav"], [], []))
            auto.automation.inbox.watch()
            self.assertEqual((names(inbox), len(jobs.store.items)), (["c.wav"], 3))
            (inbox / "a.wav").write_bytes(again)  # 同じ名前と日時で、もう一度送られた
            os.utime(inbox / "a.wav", (1000, 1000))
            auto.automation.inbox.watch()
            self.assertEqual(list(auto.automation.inbox.twice.values()), [jobs_by["a.wav"]["id"]])

    def test_airdropped_original_is_kept_when_it_changes_while_compared(self):
        inbox, kept = self.root / "inbox", self.root / "kept"
        kept.mkdir()
        path, copy = inbox / "a.wav", kept / "a.wav"
        sound(path)
        size = path.stat().st_size
        j = jobs.store.items[taking.take(path, size, auto.automation.settings).job]
        shutil.copyfile(path, copy)
        jobs.update(j, state="done", audioAt=str(copy))
        original, same = path.read_bytes(), airdrop.filecmp.cmp

        def changed(change):
            def compare(*a, **k):
                result = same(*a, **k)
                change()
                return result
            return compare

        def other():
            path.write_bytes(b"another recording")

        def back():
            path.write_bytes(original)
            shutil.copyfile(path, copy)
            jobs.update(j, state="done", audioDeleted=False, **at(copy))

        with patch.dict(auto.audio_place.state, folder=str(kept)):
            for change in (other, copy.unlink, lambda: jobs.update(j, audioDeleted=True), lambda: jobs.update(j, state="deleting")):
                back()
                auto.automation.settings.values["came"] = [dict(job=j["id"], path=str(path), home=str(path), mark="x")]
                with patch.object(airdrop.filecmp, "cmp", changed(change)):
                    auto.automation.airdrop.tidy()
                self.assertTrue(path.is_file())
                self.assertEqual(len(auto.automation.settings.values["came"]), 1)  # あとで調べ直す
            back()
            auto.automation.airdrop.tidy()
            self.assertEqual((path.exists(), copy.is_file(), auto.automation.settings.values["came"]), (False, True, []))

    def test_same_recording_is_told_even_if_another_note_is_made_meanwhile(self):
        """取り込みの間に、ほかのノートが増えても減っても、重複を取り違えない。"""
        inbox = self.root / "inbox"
        with patch.object(auto.system, "downloads", lambda: inbox), patch.object(auto.system, "AIRDROP", True), patch.object(
            auto.system, "airdropped", lambda p: True
        ), patch.object(inbox_module, "SETTLE", 0):
            auto.automation.inbox.set_airdrop(True)
            sound(inbox / "a.wav", True)
            auto.automation.inbox.watch()
            first, real = next(iter(jobs.store.items)), jobs.same_recording

            def meanwhile(*a):
                found = real(*a)
                jobs.register("画面から.mp3", 1)
                return found

            sound(inbox / "b.wav", True)
            with patch.object(jobs, "same_recording", meanwhile):
                auto.automation.inbox.watch()
            self.assertEqual(list(auto.automation.inbox.twice.values()), [first])
            self.assertTrue((inbox / "b.wav").is_file())

    @unittest.skipUnless(support.HAS_FFMPEG, "ffmpeg が必要")
    def test_airdropped_music_is_asked(self):
        inbox, plain = self.root / "inbox", self.root / "plain.wav"
        sound(plain)

        def tagged(name, *tags):
            more = [x for tag in tags for x in ("-metadata", tag)]
            subprocess.run([audio_files.config.FFMPEG, "-y", "-loglevel", "error", "-i", plain, *more, inbox / name], check=True)

        with patch.object(auto.system, "downloads", lambda: inbox), patch.object(auto.system, "AIRDROP", True), patch.object(
            auto.system, "airdropped", lambda p: True
        ), patch.object(inbox_module, "SETTLE", 0):
            inbox.mkdir(exist_ok=True)
            auto.automation.inbox.set_airdrop(True)
            tagged("曲1.mp3", "artist=A", "album=B")
            tagged("曲2.flac", "ARTIST=A", "ALBUM=B")
            tagged("録音.m4a", "title=会議", "artist=A")  # 片方だけなら、録音とみなす
            for _ in range(2):
                auto.automation.inbox.watch()
            songs = auto.automation.inbox.songs()
            self.assertEqual(sorted(n for _, n in songs), ["曲1.mp3", "曲2.flac"])
            self.assertEqual([j["name"] for j in jobs.store.items.values()], ["録音.m4a"])
            mark = {n: k for k, n in songs}
            self.assertTrue(auto.automation.inbox.answer_music([mark["曲2.flac"]], False))
            self.assertTrue(auto.automation.inbox.answer_music([mark["曲1.mp3"]], True))
            for _ in range(2):
                auto.automation.inbox.watch()
            self.assertEqual(sorted(j["name"] for j in jobs.store.items.values()), ["曲1.mp3", "録音.m4a"])
            self.assertTrue((inbox / "曲2.flac").is_file())
            self.assertEqual((auto.automation.inbox.songs(), auto.automation.inbox.wanted), ([], set()))
            self.assertFalse(auto.automation.inbox.answer_music([mark["曲1.mp3"]], True))
            with self.assertRaises(ValueError):
                auto.automation.inbox.answer_music("x", True)

    def test_airdropped_twice_is_asked(self):
        inbox = self.root / "inbox"
        with patch.object(auto.system, "downloads", lambda: inbox), patch.object(auto.system, "AIRDROP", True), patch.object(
            auto.system, "airdropped", lambda p: True
        ), patch.object(inbox_module, "SETTLE", 0):
            auto.automation.inbox.set_airdrop(True)
            for name in ("a.wav", "b.wav", "c.wav"):
                sound(inbox / name, True)
                auto.automation.inbox.watch()
            first = next(iter(jobs.store.items))
            self.assertEqual((len(jobs.store.items), list(auto.automation.inbox.twice.values())), (1, [first, first]))
            one, other = auto.automation.inbox.twice
            self.assertTrue(auto.automation.inbox.answer(one, False))
            auto.automation.inbox.watch()
            self.assertEqual(len(jobs.store.items), 1)
            self.assertTrue(auto.automation.inbox.answer(other, True))
            auto.automation.inbox.watch()
            auto.automation.inbox.watch()
            self.assertEqual((len(jobs.store.items), auto.automation.inbox.twice, auto.automation.inbox.anyway), (2, {}, set()))
            self.assertFalse(auto.automation.inbox.answer(other, True))

    @unittest.skipIf(auto.system.WINDOWS, "Mac だけ")
    def test_airdrop_is_told_by_the_mark(self):
        file = self.root / "a.wav"
        sound(file)
        self.assertFalse(auto.system.airdropped(file))
        for agent, came in (("Google Chrome", False), ("sharingd", True)):
            subprocess.run(["/usr/bin/xattr", "-w", "com.apple.quarantine", f"0083;00000000;{agent};", str(file)], check=True)
            self.assertEqual(auto.system.airdropped(file), came, agent)

    @unittest.skipUnless(support.HAS_FFMPEG, "ffmpeg が必要")
    def test_documents_follow_automatically(self):
        own = dict(kind="custom-" + "a" * 16, name="日報", template="短く")
        auto.automation.documents.set([dict(kind="actions"), own, dict(kind="split")])
        auto.automation.inbox.set(str(self.root / "inbox"))
        sound(self.root / "inbox/day.wav")
        auto.automation.inbox.watch()
        auto.automation.inbox.watch()
        (j,) = jobs.store.items.values()
        done = []
        jobs.update(j, state="done", finished=time.time())
        for _ in range(6):
            auto.automation.documents.follow_up()
            if j["state"] != "queued":
                break
            report = j["report"]
            done.append((report["kind"], report.get("source")))
            if report["kind"] == "split":
                (jobs.directory(j) / "business").write_text("業務")
            jobs.update(j, state="failed" if len(done) == 2 else "done")  # 1 つ失敗しても続ける
        self.assertEqual(
            done, [("split", None), ("actions", "business"), (own["kind"], "business")]
        )

    def test_digests_do_not_cross(self):
        auto.automation.documents.set([dict(kind="homeday"), dict(kind="summary"), dict(kind="split"), dict(kind="workday")])
        plan = {p["kind"]: p.get("source") for p in auto.automation.settings.values["documents"]}
        self.assertEqual(plan, dict(split=None, homeday=None, summary="business", workday=None))
        for kind, side in reports.ONLY.items():  # 要求に何と書かれていても、決まった側だけ
            made = reports.settings(dict(kind=kind, model=support.MODEL, source="business"))
            self.assertEqual(made["source"], side)
        out = self.root / "out"
        auto.automation.exporter.set_folder(str(out))
        j = self.finished()
        jobs.update(j, kind="minutes", started=0, report=dict(kind="homeday", model="m"))
        for name in ("split", "business", "private", "homeday"):
            (jobs.directory(j) / name).write_text(name)
        jobs.complete(j)
        self.assertEqual(set(j["records"]), {"split", "business", "private", "homeday"})
        auto.automation.exporter.export()
        self.assertEqual(len(list((out / "プライベート").iterdir())), 1)  # 頼んだまとめだけ。ついでの仕分けは出さない
        jobs.update(j, report=dict(kind="split", model="m"))
        jobs.complete(j)  # 仕分けを頼んだ
        auto.automation.exporter.export()
        self.assertEqual(len(list((out / "プライベート").iterdir())), 2)
        (jobs.directory(j) / "split").write_text("again")
        jobs.update(j, report=dict(kind="homeday", model="m"))
        jobs.complete(j)  # 前に頼んだ仕分けの作り直しは、出し直す
        self.assertIsNotNone(j["records"]["split"]["asked"])

    def test_new_private_document_only_needs_reports(self):
        import worker

        # 文書の定義だけを足し、自動作成から書き出しまで通す。
        kind = "diary"
        for table, value in ((reports.NAMES, "日記"), (reports.DEFAULTS, "短く"), (reports.DEFAULTS_EN, "Brief"),
                             (reports.ONLY, "private")):
            self.enterContext(patch.dict(table, {kind: value}))
        auto.automation.documents.set([dict(kind=kind)])
        auto.automation.exporter.set_folder(str(self.root / "out"))
        j = self.finished()
        folder = jobs.directory(j)
        work = folder / "work"
        work.mkdir()
        jobs.update(j, plan=auto.automation.settings.values["documents"])
        auto.automation.documents.follow_up()
        self.assertEqual(j["report"]["source"], "private")
        jobs.update(j, started=0, state="running")
        parts = [dict(label=str(i), start=i, end=i+1, text=text) for i, text in enumerate(("仕事", "私用"))]
        with patch.multiple(worker, folder=folder, work=work), patch.object(worker.ollama, "ensure_local"), \
                patch.object(worker.note_store, "read", return_value=dict(parts=parts)), \
                patch.object(reports, "sort_parts", return_value=["business", "private"]), \
                patch.object(reports, "generate", return_value="今日のこと") as generate:
            worker.minutes()
        body = generate.call_args.args[0]
        self.assertIn("私用", body)
        self.assertNotIn("仕事", body)
        self.assertTrue(jobs.has_output(j))
        jobs.complete(j)
        self.assertEqual(set(j["records"]), {"split", "business", "private", kind})
        auto.automation.exporter.export()
        files = list((self.root / "out" / "プライベート").glob("*日記*.txt"))
        self.assertEqual(len(files), 1)
        self.assertIn("今日のこと", files[0].read_text(encoding="utf-8-sig"))
        bases = {row["kind"] for row in formats.view()["formats"] if row["base"]}
        self.assertIn("minutes", bases)
        self.assertTrue(bases.isdisjoint({kind, "split", "workday", "homeday"}))

    def test_private_talk_is_never_used_when_sorting_failed(self):
        auto.automation.documents.set([dict(kind="split"), dict(kind="summary")])
        j = self.finished()
        jobs.update(j, plan=auto.automation.settings.values["documents"][1:])
        auto.automation.documents.follow_up()
        self.assertEqual((j["state"], j["plan"]), ("done", []))

    def test_formats_of_the_previous_version_are_kept(self):
        own = dict(kind="custom-" + "a" * 16, name="日報", template="短く")
        auto.automation.settings.path.write_text(json.dumps(dict(auto.automation.settings.values, documents=[own, dict(kind="summary", template="一行で")])))
        auto.automation.load()
        self.assertEqual(auto.automation.view()["documents"], [own["kind"], "summary"])
        self.assertEqual(formats.find(own["kind"], "ja"), own)
        self.assertEqual(formats.find("summary", "ja")["template"], "一行で")
        # 直した書式は、次の自動作成から使う。消せば、自動作成からも外れる。
        formats.save(own["kind"], "長く", "ja", "日報")
        j = self.finished()
        jobs.update(j, plan=auto.automation.settings.values["documents"])
        auto.automation.documents.follow_up()
        self.assertEqual(j["report"]["template"], "長く")
        formats.delete(own["kind"])
        auto.automation.documents.drop(own["kind"])
        self.assertEqual(auto.automation.view()["documents"], ["summary"])
        jobs.update(j, state="done", plan=[dict(kind=own["kind"])])
        auto.automation.documents.follow_up()
        self.assertEqual((j["state"], j["plan"]), ("done", []))

    def test_bad_documents(self):
        for rows in ("x", [1], [dict(kind="business")], [dict(kind="nope")], [dict(kind="summary")] * 2):
            with self.assertRaises(ValueError, msg=rows):
                auto.automation.documents.set(rows)

    def test_sorting(self):
        texts = ["見積もりの件", "お昼なに食べる", "それはどうかな", "納期の確認", "答えのない発言"]
        parts = [
            dict(label="0:00:00", start=i * 60 + (i > 2) * 3600, end=i * 60 + 50 + (i > 2) * 3600, text=t)
            for i, t in enumerate(texts)
        ]
        asked = []

        def answer(model, prompt, **options):
            asked.append(prompt)
            return ("1:B\n2：P\n3: U\n9:B" if len(asked) == 1 else "1:B"), "stop"

        support.start(self, reports.ollama, generate=answer)
        config = dict(kind="split", model="m", template="業務は仕事 {body}")
        marks = reports.sort_parts(parts, config, lambda *a: None)
        self.assertEqual(marks, ["business", "private", "unsure", "business", "unsure"])
        self.assertEqual(len(asked), 2)  # 長く途切れたら、別の場面として聞く
        files = reports.split_files(parts, marks)
        self.assertNotIn("お昼", files["business"] + files["unsure"] + files["split"])
        self.assertNotIn("見積", files["private"] + files["unsure"])
        self.assertIn("00:01:00–00:01:50  プライベート", files["split"])
        far = [dict(label="", start=s, end=s + 5, text="x") for s in (0, 7200)]
        rows = reports.split_files(far, ["private"] * 2)["split"]  # 長い無音はまたがない
        self.assertIn("00:00:00–00:00:05  プライベート\n02:00:00–02:00:05", rows)

    def test_short_replies_follow_the_scene(self):
        """相づちは前後の場面に合わせる。前後が違うか、長く途切れていれば「要確認」。"""
        def settled(marks, late=(), text="そうね。"):
            parts = [dict(text=text, start=i * 60 + 3600 * sum(i >= n for n in late), end=i * 60 + 50 + 3600 * sum(i >= n for n in late)) for i in range(len(marks))]
            letters = {"B": "business", "P": "private", "U": "unsure", "N": None}
            return "".join(m[0].upper() for m in reports.settle(parts, [letters[m] for m in marks]))

        self.assertEqual(settled("BNNB"), "BBBB")
        self.assertEqual(settled("NBN"), "BBB")
        self.assertEqual(settled("BNUNB"), "BUUUB")  # はっきりしない発言の隣は、業務に入れない
        self.assertEqual(settled("PNUNP"), "PPUPP")
        long = [dict(start=i, end=i + 1, text="か" * 31) for i in range(3)]
        self.assertEqual(reports.settle(long, ["business", None, "business"])[1], "unsure")
        self.assertEqual(settled("BNP"), "BUP")
        self.assertEqual(settled("BNNP", late=(2,)), "BBPP")
        self.assertEqual(settled("BNP", late=(1, 2)), "BUP")
        self.assertEqual(settled("NN"), "UU")
        # 相づちだけなら、AI が迷ったものも前後に合わせる。前後が分かれていれば、私用の側に入れる
        self.assertEqual(settled("BNUNB", text="はい。あっ。"), "BBBBB")
        self.assertEqual(settled("BUP", text="うん、うん。"), "BPP")
        self.assertEqual(settled("UU", text="はい。"), "UU")
        self.assertFalse(reports.filler("はい。お願いします。"))
        self.assertEqual(settled(""), "")

    def test_sorted_files_go_to_separate_folders(self):
        auto.automation.exporter.set_folder(str(self.root / "out"))
        j = self.finished()
        folder = jobs.directory(j)
        jobs.update(j, kind="minutes", started=0, report=dict(kind="split", model="m"))
        for kind in ("split", "business", "private"):
            (folder / kind).write_text(kind)
        jobs.complete(j)
        auto.automation.exporter.export()
        made = {str(p.relative_to(self.root / "out").parent) for p in (self.root / "out").rglob("*.txt")}
        self.assertEqual(made, {".", "業務", "プライベート"})

    def test_agents_cannot_point_to_a_synced_folder(self):
        (self.root / "Dropbox").mkdir()
        for bad in (str(self.root / "Dropbox"), "relative", str(self.root / "none"), None):
            with self.assertRaises(ValueError):
                auto.place(bad)

    def test_synced_folder_is_marked(self):
        auto.automation.exporter.set_folder(str(self.root / "Dropbox/notes"))
        self.assertTrue(auto.automation.view()["synced"])


if __name__ == "__main__":
    unittest.main()
