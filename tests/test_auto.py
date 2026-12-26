"""自動の取り込みと保存。レコーダーは一時フォルダで代用する。"""

import json
import os
from pathlib import Path
import shutil
import time
import subprocess
import unittest
from unittest.mock import patch
import wave

from . import support
import auto
import formats
import jobs
import recorder_erase
import reports
import system

ID = "AAAA-BBBB"


def sound(path, same=False):
    path.parent.mkdir(parents=True, exist_ok=True)
    with wave.open(str(path), "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(16000)
        w.writeframes((b"\0\0" if same else path.name.encode().ljust(40)) * (32000 // (2 if same else 40)))


class Auto(unittest.TestCase):
    def setUp(self):
        self.root = support.isolate(self)
        for name in ("volumes/IC RECORDER", "out", "inbox"):
            (self.root / name).mkdir(parents=True)
        self.recorder = self.root / "volumes/IC RECORDER"
        clean = dict(folder="", since=0.0, language="ja", recorders=[], inbox=None, documents=[], titles=True, clock=False)
        support.start(self, auto, STORE=self.root / "auto.json", state=clean, SETTLE=0, SHORT=0)
        support.start(self, system, volumes=lambda: set((self.root / "volumes").iterdir()))
        support.start(self, auto, mounted={}, adjusted={}, retry={}, arrived={}, glances={}, GLANCE=-1)
        support.start(self, auto, problems=dict(folder="", recorder="", inbox=""), taken=0)
        support.start(self, system, volume_id=lambda p: ID, volume_name=lambda p: p.name)
        support.start(self, auto.os.path, ismount=lambda p: True)
        support.start(self, auto.ollama, default=lambda *a: support.MODEL)

    def names(self):
        return sorted(j["name"] for j in jobs.items.values() if j["state"] == "queued")

    def reconnect(self):
        auto.mounted.clear()
        auto.watch()

    @unittest.skipUnless(support.HAS_FFMPEG, "ffmpeg が必要")
    def test_registered_recorder(self):
        sound(self.recorder / "VOICE/old.wav")
        sound(self.recorder / "VOICE/._old.wav")
        sound(self.recorder / ".Trashes/gone.wav")
        auto.watch()
        self.assertEqual(self.names(), [])  # 登録するまで、何も取り込まない
        found = auto.view()["found"][0]
        self.assertEqual((found["id"], found["name"], found["count"]), (ID, "IC RECORDER", 1))
        self.assertAlmostEqual(found["latest"], (self.recorder / "VOICE/old.wav").stat().st_mtime)
        self.assertIn("bytes", found)
        self.assertFalse(auto.add("other", False))
        self.assertTrue(auto.add(ID, False))
        auto.watch()
        self.assertEqual(self.names(), [])
        sound(self.recorder / "VOICE/new.wav")
        before = (self.recorder / "VOICE/new.wav").stat().st_mtime_ns
        self.reconnect()
        self.reconnect()
        self.assertEqual(self.names(), ["new.wav"])
        self.assertEqual((self.recorder / "VOICE/new.wav").stat().st_mtime_ns, before)
        self.assertNotIn("new.wav", auto.STORE.read_text())
        support.private(self, auto.STORE, 0o600)
        self.assertTrue(auto.remove(ID))
        sound(self.recorder / "VOICE/later.wav")
        self.reconnect()
        self.assertEqual(self.names(), ["new.wav"])

    @unittest.skipUnless(support.HAS_FFMPEG, "ffmpeg が必要")
    def test_only_the_registered_device_and_only_sound(self):
        ids = {self.recorder: ID}
        with patch.object(system, "volume_id", lambda p: ids.get(p, "")):
            auto.watch()
            auto.add(ID, False)
            sound(self.recorder / "VOICE/movie.mp4")
            (self.recorder / "VOICE/memo.txt").write_text("x")
            stick = self.root / "volumes/IC RECORDER 1"
            ids[stick] = "OTHER"
            sound(stick / "stick.wav")
            self.reconnect()
            self.assertEqual(self.names(), [])  # 動画・文書と、登録していない機器
            self.assertEqual([d["id"] for d in auto.view()["found"]], ["OTHER"])

            # 見回りの間に、同じ場所へ別の機器が差し替えられた
            sound(self.recorder / "VOICE/swapped.wav")
            auto.retry[ID] = 0
            ids[self.recorder] = "SWAPPED"
            auto.set_erase(True)
            auto.watch()
            self.assertEqual(self.names(), [])
            self.assertTrue((self.recorder / "VOICE/swapped.wav").exists())

            # 同じ番号の機器が 2 台
            ids.update({self.recorder: ID, stick: ID})
            self.reconnect()
            self.assertEqual(self.names(), [])
            self.assertEqual(auto.view()["problems"]["recorder"], auto.TWINS)
            shutil.rmtree(stick)
            auto.watch()
            self.assertEqual(self.names(), ["swapped.wav"])
            self.assertEqual(auto.view()["problems"]["recorder"], "")

    @unittest.skipUnless(support.HAS_FFMPEG, "ffmpeg が必要")
    def test_finished_recording_is_erased_only_when_asked(self):
        voice, kept = self.recorder / "VOICE", self.root / "文字起こし済み"
        kept.mkdir()
        there = lambda: sorted(p.name for p in voice.iterdir())
        support.start(self, recorder_erase, erasing={})
        sound(voice / "old.wav")
        auto.watch()
        auto.add(ID, False)
        sound(voice / "off.wav")
        self.reconnect()
        with patch.dict(auto.audio_place.state, folder=str(kept)):

            def finish(name, **changes):
                j = next(j for j in jobs.items.values() if j["name"] == name)
                (jobs.directory(j) / "result").write_text("本文")
                shutil.copyfile(jobs.directory(j) / "source", kept / name)
                jobs.update(j, **dict(dict(state="done", duration=1.0, audioAt=str(kept / name)), **changes))
                return j

            finish("off.wav")
            auto.set_erase(True)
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
            auto.watch()
            left = ["changed.wav", "early.wav", "nocopy.wav", "off.wav", "old.wav", "removed.wav", "short.wav"]
            self.assertEqual(there(), left)
            finish("early.wav")
            with patch.object(Path, "unlink", side_effect=PermissionError):
                auto.watch()
            self.assertEqual((there(), auto.view()["problem"]), (left, recorder_erase.NO_ERASE))
            recorder_erase.erasing.clear()
            auto.watch()
            left.remove("early.wav")
            self.assertEqual((there(), auto.view()["problem"]), (left, ""))
            auto.set_erase(False)  # オフにしたら、待っていた分も消さない
            finish("short.wav")
            auto.set_erase(True)
            auto.watch()
            self.assertEqual(there(), left)
        self.assertRaises(ValueError, auto.set_erase, "yes")

    def shown(self):
        return {(r["name"], r["state"]) for r in auto.listed()["rows"]}

    @unittest.skipUnless(support.HAS_FFMPEG, "ffmpeg が必要")
    def test_what_was_imported_is_shown(self):
        sound(self.recorder / "old1.wav")
        sound(self.recorder / "old2.wav")
        auto.watch()
        auto.add(ID, False)
        self.assertEqual(self.shown(), {("old1.wav", "new"), ("old2.wav", "new")})
        sound(self.recorder / "next.wav")
        (self.recorder / "broken.wav").write_bytes(b"x")
        self.assertIn(("next.wav", "waiting"), self.shown())
        self.reconnect()
        self.assertEqual(self.names(), ["next.wav"])
        rows = {r["name"]: r for r in auto.listed()["rows"]}
        self.assertEqual({n: r["state"] for n, r in rows.items()}, {
            "old1.wav": "new", "old2.wav": "new", "next.wav": "done", "broken.wav": "failed"})
        self.assertTrue(auto.fetch(rows["old1.wav"]["id"]))  # 1 件だけ選ぶ
        auto.watch()
        self.assertEqual(self.names(), ["next.wav", "old1.wav"])
        self.assertFalse(auto.fetch(rows["old1.wav"]["id"]))  # 二度は取り込まない
        self.assertTrue(auto.fetch())  # 残り全部。読めなかった録音は含めない
        auto.watch()
        self.assertEqual(self.names(), ["next.wav", "old1.wav", "old2.wav"])
        self.assertFalse(auto.fetch())
        self.assertEqual(auto.listed()["new"], 0)
        for name in rows:
            self.assertNotIn(name, auto.STORE.read_text())

    @unittest.skipUnless(support.HAS_FFMPEG, "ffmpeg が必要")
    def test_name_disappears_with_the_note(self):
        auto.watch()
        auto.add(ID, False)
        sound(self.recorder / "a.wav")
        self.reconnect()
        shutil.rmtree(self.recorder)
        auto.watch()
        self.assertEqual(self.shown(), {("a.wav", "done")})  # 外したあとも、ノートから名前を出す
        jobs.items.clear()
        row = auto.listed()["rows"][0]
        self.assertEqual((row["name"], row["state"], row["deleted"], row["here"]), ("", "done", True, False))

    @unittest.skipUnless(support.HAS_FFMPEG, "ffmpeg が必要")
    def test_recordings_taken_by_the_previous_version(self):
        sound(self.recorder / "taken.wav")
        sound(self.recorder / "before.wav")
        auto.watch()
        auto.add(ID, False)
        file = self.recorder / "taken.wav"
        auto.take(file, file.stat().st_size)
        self.assertEqual(self.shown(), {("taken.wav", "done"), ("before.wav", "new")})

    @unittest.skipUnless(support.HAS_FFMPEG, "ffmpeg が必要")
    def test_recordings_wait_when_the_disk_is_full(self):
        auto.watch()
        auto.add(ID, True)
        for n in range(3):
            sound(self.recorder / f"{n}.wav")
        with patch.object(jobs, "available", side_effect=[10**9, 10**9, 0]):
            self.reconnect()
        self.assertEqual((len(self.names()), auto.view()["problem"]), (2, auto.WAITING))
        auto.retry[ID] = 0
        auto.watch()
        self.assertEqual((len(self.names()), auto.view()["problem"]), (3, ""))

    def test_unreadable_recording_is_tried_once(self):
        auto.watch()
        auto.add(ID, True)
        (self.recorder / "broken.wav").write_bytes(b"x")
        with patch.object(auto, "take", wraps=auto.take) as take:
            self.reconnect()
            self.reconnect()
            self.assertEqual(take.call_count, 1)
        self.assertEqual(self.names(), [])

    def test_blocked_by_macos(self):
        auto.watch()
        auto.add(ID, True)
        with patch.object(auto, "recordings", side_effect=PermissionError):
            self.reconnect()
        self.assertEqual(auto.view()["problem"], system.DENIED)

    @unittest.skipUnless(support.HAS_FFMPEG, "ffmpeg が必要")
    def test_watched_folder(self):
        inbox = self.root / "inbox"
        sound(inbox / "before.wav")
        auto.set_inbox(str(inbox))
        sound(inbox / "sub/airdrop.wav")
        with patch.object(auto, "SETTLE", 60):  # 書き込みの途中かもしれない間は待つ
            auto.watch_inbox()
        self.assertEqual(self.names(), [])
        auto.watch_inbox()
        auto.watch_inbox()
        self.assertEqual(self.names(), ["airdrop.wav"])
        shutil.rmtree(inbox)
        auto.watch_inbox()
        self.assertEqual(auto.view()["problem"], auto.NO_INBOX)

    @unittest.skipUnless(support.HAS_FFMPEG, "ffmpeg が必要")
    def test_moved_audio_is_not_imported_again(self):
        """取り込みフォルダの中に音声の保存先を選んでも、移した音声を取り込まない。"""
        place, inbox = auto.audio_place, self.root / "inbox"
        support.start(self, place.system, exclude_from_backup=lambda f: None)
        support.start(self, place.config, in_cloud=lambda p: False)
        auto.set_inbox(str(inbox))
        sound(inbox / "a.wav")
        auto.watch_inbox()
        (j,) = jobs.items.values()
        jobs.update(j, state="done", finished=time.time())
        place.choose(str(inbox))
        place.step(jobs)
        self.assertTrue(Path(j["audioAt"]).is_relative_to(inbox))
        for _ in range(3):
            auto.watch_inbox()
        self.assertEqual(len(jobs.items), 1)
        auto.set_inbox(str(inbox / place.NAME))
        auto.watch_inbox()
        self.assertEqual(auto.view()["problem"], auto.OWN_FOLDER)
        self.assertEqual(len(jobs.items), 1)

    def test_settings_take_effect_only_after_save(self):
        auto.set_erase(False)
        with patch.object(system, "swap", side_effect=OSError):
            for change, value in ((auto.set_erase, True), (auto.set_language, "en"), (auto.set_clock, True),
                                  (auto.set_titles, False), (auto.set_folder, "other"), (auto.set_inbox, ""),
                                  (auto.set_documents, [dict(kind="minutes")])):
                with self.assertRaises(OSError):
                    change(value)
                self.assertEqual(auto.state, json.loads(auto.STORE.read_text()))
            auto.audio_place.state["folder"] = "before"
            with self.assertRaises(OSError):
                auto.audio_place.choose("")
            self.assertEqual(auto.audio_place.state["folder"], "before")
        auto.set_erase(True)
        with patch.object(system, "swap", side_effect=OSError), self.assertRaises(OSError):
            auto.set_erase(False)
        self.assertFalse(auto.state["erase"])

    def test_clock_of_the_recorder_is_set_only_when_asked(self):
        file, rest = self.recorder / "MRECSET.TXT", "VOR:0\t//音声\r\nPART:60\r\n\r\n".encode()
        file.write_bytes(b"TIME:19:03 2020/12/25\r\n" + rest)
        auto.watch()
        auto.add(ID, False)
        self.assertTrue(auto.view()["clockable"])
        self.reconnect()
        self.assertIn(b"2020/12/25", file.read_bytes())  # 頼まれるまで、書かない
        auto.set_clock(True)
        auto.watch()
        first, left = file.read_bytes().split(b"\r\n", 1)
        self.assertLess(abs(time.mktime(time.strptime(first.decode(), "TIME:%H:%M %Y/%m/%d")) - time.time()), 130)
        self.assertEqual(left, rest)
        file.write_bytes(b"TIME:2020-12-25\r\n")  # 知らない形には書かない
        auto.adjusted.clear()
        auto.watch()
        self.assertEqual(file.read_bytes(), b"TIME:2020-12-25\r\n")
        with self.assertRaises(ValueError):
            auto.set_clock("on")

    @unittest.skipUnless(support.HAS_FFMPEG, "ffmpeg が必要")
    def test_erase_requires_matching_copy_and_each_original(self):
        auto.watch()
        auto.add(ID, True)
        auto.set_erase(True)
        self.parts(("090000", 600), ("091000", 5))
        self.reconnect()
        j, = jobs.items.values()
        folder = jobs.directory(j)
        (folder / "result").write_text("本文")
        jobs.update(j, state="done")
        first, second = sorted(self.recorder.rglob("*.WAV"))
        kept = folder / "source"
        original = kept.read_bytes()
        kept.write_bytes(original[:-2] + b"zz")
        auto.watch()
        self.assertTrue(first.exists() and second.exists())
        kept.write_bytes(original)
        info = first.stat()
        first.write_bytes(first.read_bytes()[:-2] + b"xx")
        os.utime(first, ns=(info.st_atime_ns, info.st_mtime_ns))
        log = auto.state["recorders"][0]["log"]
        log[auto.mark_of(second, self.recorder, second.stat())].pop("fingerprint")
        auto.watch()
        self.assertTrue(first.exists() and second.exists())

    @unittest.skipUnless(support.HAS_FFMPEG, "ffmpeg が必要")
    def test_unregister_while_checking_prevents_erase(self):
        path = self.recorder / "voice.wav"
        sound(path)
        auto.watch()
        auto.add(ID, True)
        auto.set_erase(True)
        self.reconnect()
        j, = jobs.items.values()
        (jobs.directory(j) / "result").write_text("本文")
        jobs.update(j, state="done")
        safe = recorder_erase.safe

        def unregister(job):
            done = safe(job)
            self.assertTrue(done)
            auto.remove(ID)
            return done

        with patch.object(recorder_erase, "safe", unregister):
            auto.watch()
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
            made = auto.titles.recorded(path.name) + seconds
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
        auto.watch()
        auto.add(ID, True)
        self.reconnect()
        made = sorted(jobs.items.values(), key=lambda j: j["recorded"])
        self.assertEqual([(j["name"][10:16], round(j["duration"]), j.get("parts")) for j in made], [
            ("090000", 1410, 3), ("092335", 700, None), ("093515", 30, None), ("120000", 660, None), ("121130", 20, None)])
        with wave.open(str(jobs.directory(made[0]) / "source")) as w:  # 順番どおりで、欠けも重なりもない
            data = w.readframes(w.getnframes())
        self.assertEqual(data, b"".join(bytes([n + 1, 0]) * (8000 * s) for n, s in enumerate((660, 660, 90))))
        self.assertEqual({r["state"] for r in auto.recorded()}, {"done"})
        self.assertFalse((jobs.STORE / "joining").exists())
        auto.remove(ID)  # 登録し直しても、同じ録音は増えない
        auto.add(ID, True)
        auto.set_erase(True)
        self.reconnect()
        self.assertEqual(len(jobs.items), 5)
        (jobs.directory(made[0]) / "result").write_text("本文")
        jobs.update(made[0], state="done")
        auto.watch()  # つないだ録音は、もとの 3 本とも消す
        self.assertEqual(sorted(p.name[10:16] for p in self.recorder.rglob("*.WAV")), ["092335", "093515", "120000", "121130"])

    @unittest.skipUnless(support.HAS_FFMPEG, "ffmpeg が必要")
    def test_compressed_recordings_are_joined_without_loss(self):
        """小型のレコーダーに多い IMA ADPCM。書かれた速度が正しくなくても、長さを正しく数える。"""
        run = lambda *args: auto.subprocess.run([auto.config.FFMPEG, "-v", "error", *map(str, args)], check=True, capture_output=True).stdout
        sound = lambda p: run("-i", p, "-f", "s16le", "-")
        paths = [self.recorder / f"R20260613-{clock}.WAV" for clock in ("090000", "100000")]
        for path, seconds in zip(paths, (3600, 20)):
            tone = f"sine=frequency={440 + seconds}:sample_rate=48000:duration={seconds}"
            run("-f", "lavfi", "-i", tone, "-c:a", "adpcm_ima_wav", "-block_size", 256, path)
            data = bytearray(path.read_bytes())
            data[28:32] = (24000).to_bytes(4, "little")
            path.write_bytes(data)
            self.assertAlmostEqual(auto.recorder_parts.audio_files.duration(path), seconds, delta=0.1)
        (rows,) = auto.recorder_parts.chains(auto.recordings(self.recorder), self.recorder)
        with auto.recorder_parts.joined([r[1] for r in rows]) as path:
            self.assertAlmostEqual(auto.recorder_parts.audio_files.duration(path), 3620, delta=0.1)
            self.assertEqual(sound(path), sound(paths[0]) + sound(paths[1]))

    @unittest.skipUnless(support.HAS_FFMPEG, "ffmpeg が必要")
    def test_accidental_recordings_are_left_until_chosen(self):
        support.start(self, auto, SHORT=3)
        self.parts(("090000", 1), ("100000", 4))
        auto.watch()
        auto.add(ID, True)
        self.reconnect()
        self.assertEqual([round(j["duration"]) for j in jobs.items.values()], [4])
        (short,) = [r for r in auto.recorded() if r["state"] == "short"]
        self.assertFalse(auto.fetch())
        self.assertTrue(auto.fetch(short["id"]))
        auto.watch()
        self.assertEqual(sorted(round(j["duration"]) for j in jobs.items.values()), [1, 4])

    @unittest.skipUnless(support.HAS_FFMPEG, "ffmpeg が必要")
    def test_choosing_one_part_takes_the_whole(self):
        self.parts(("090000", 600), ("091000", 40), ("150000", 5))
        auto.watch()
        auto.add(ID, False)
        self.assertTrue(auto.fetch(next(r["id"] for r in auto.recorded() if "091000" in r["name"])))
        auto.watch()
        (j,) = jobs.items.values()
        self.assertEqual((j["parts"], round(j["duration"]), j["guess"]), (2, 640, False))

    @unittest.skipUnless(support.HAS_FFMPEG, "ffmpeg が必要")
    def test_parts_are_taken_separately_when_joining_fails(self):
        self.parts(("090000", 600), ("091000", 40))
        auto.watch()
        with patch.object(auto.recorder_parts, "joined", side_effect=ValueError):
            auto.add(ID, True)
            self.reconnect()
        self.assertEqual(len(jobs.items), 2)

    @unittest.skipUnless(support.HAS_FFMPEG, "ffmpeg が必要")
    def test_same_recording_is_imported_once(self):
        inbox = self.root / "inbox"
        auto.set_inbox(str(inbox))
        for name in ("a.wav", "copy.wav"):
            sound(inbox / name, True)
        auto.watch_inbox()
        self.assertEqual(len(jobs.items), 1)
        self.assertEqual(auto.view()["taken"], 1)
        (j,) = jobs.items.values()
        jobs.rename(j, "定例")
        sound(self.recorder / "VOICE/b.wav", True)
        auto.watch()
        auto.add(ID, True)
        self.reconnect()
        self.assertEqual([r["state"] for r in auto.recorded()], ["done"])
        self.assertEqual(len(jobs.items), 1)
        with wave.open(str(inbox / "other.wav"), "wb") as w:  # 長さが同じでも、中身が違えば別の録音
            w.setparams((1, 2, 16000, 0, "NONE", ""))
            w.writeframes(b"\1\0" * 16000)
        auto.watch_inbox()
        self.assertEqual(len(jobs.items), 2)

    def finished(self, name="会議.wav"):
        _, made = jobs.register(name, 1)
        j = jobs.items[made["id"]]
        (jobs.directory(j) / "result").write_text("[0:00:00]\n本文\n\n―――\n元の録音（0:00:01）\n")
        jobs.update(j, state="done", finished=time.time())
        return j

    def test_results_are_saved_once(self):
        self.finished("前からある.wav")
        out = self.root / "out"
        auto.export()
        time.sleep(0.01)
        auto.set_folder(str(out))
        j = self.finished()
        auto.export()
        auto.export()
        files = list(out.iterdir())
        self.assertEqual(len(files), 1, files)  # 決める前にできた分は書き出さない
        self.assertTrue(files[0].name.endswith("_会議_文字起こし.txt"))
        self.assertIn("本文", files[0].read_text())
        for turn in (1, 2):  # 作り直した文書は、別のファイルになる
            (jobs.directory(j) / "minutes").write_text(f"議事録{turn}")
            record = dict(name="議事録", model="m", version="0", finished=time.time())
            jobs.update(j, kind="minutes", report=dict(kind="minutes"), records=dict(minutes=record))
            auto.export()
        self.assertEqual(len(list(out.glob("*議事録*"))), 2)

    def test_missing_folder_is_reported_and_retried(self):
        out = self.root / "out"
        auto.set_folder(str(out))
        self.finished()
        os.rename(out, self.root / "away")
        auto.export()
        self.assertEqual(auto.view()["problem"], auto.NO_FOLDER)
        os.rename(self.root / "away", out)
        auto.export()
        self.assertEqual((len(list(out.iterdir())), auto.view()["problem"]), (1, ""))

    def test_first_start_waits_for_airdrop(self):
        place = self.root / "inbox"
        with patch.object(auto.system, "downloads", lambda: place), patch.object(auto.system, "AIRDROP", True):
            auto.load()
            self.assertEqual((auto.view()["inbox"], auto.view()["airdrop"]), (str(place), True))
            auto.set_inbox("")  # やめたら、次の起動でも戻さない
            auto.state.update(inbox=dict(path="x", seen=[]))
            auto.load()
        self.assertEqual(auto.view()["inbox"], "")

    def test_first_start_without_airdrop_is_off(self):
        with patch.object(auto.system, "AIRDROP", False):
            auto.load()
            self.assertEqual((auto.view()["inbox"], auto.view()["airdrop"]), ("", None))

    def test_only_airdropped_audio_is_taken(self):
        inbox, came = self.root / "inbox", set()
        with patch.object(auto.system, "downloads", lambda: inbox), patch.object(auto.system, "AIRDROP", True), patch.object(
            auto.system, "airdropped", lambda p: p.name in came
        ), patch.object(auto, "SETTLE", 0):
            auto.set_airdrop(True)
            sound(inbox / "music.wav")
            auto.watch_inbox()
            self.assertEqual(len(jobs.items), 0)
            with wave.open(str(inbox / "voice.wav"), "wb") as w:
                w.setparams((1, 2, 16000, 0, "NONE", ""))
                w.writeframes(b"\3\1" * 70000)
            came.add("voice.wav")
            auto.watch_inbox()
            self.assertEqual([j["name"] for j in jobs.items.values()], ["voice.wav"])
            auto.set_airdrop(False)  # すべてに変えても、前からある音声は取り込まない
            auto.watch_inbox()
            self.assertEqual(len(jobs.items), 1)

    def test_airdropped_audio_goes_through_its_folders(self):
        inbox = self.root / "inbox"
        work, kept = inbox / "文字起こし中", self.root / "文字起こし済み"
        kept.mkdir()
        names = lambda folder: sorted(p.name for p in folder.iterdir() if p.is_file())
        with patch.object(auto.system, "downloads", lambda: inbox), patch.object(auto.system, "AIRDROP", True), patch.object(
            auto.system, "airdropped", lambda p: True
        ), patch.object(auto, "SETTLE", 0), patch.dict(auto.audio_place.state, folder=str(kept)), patch.multiple(auto, twice={}, anyway=set()):
            auto.set_airdrop(True)
            for name in ("a.wav", "b.wav", "c.wav"):
                sound(inbox / name)
            os.utime(inbox / "a.wav", (1000, 1000))
            again = (inbox / "a.wav").read_bytes()
            auto.watch_inbox()
            auto.watch_inbox()
            jobs_by = {j["name"]: j for j in jobs.items.values()}
            self.assertEqual((names(inbox), names(work), len(jobs_by)), ([], ["a.wav", "b.wav", "c.wav"], 3))
            auto.set_airdrop(True)  # 途中で設定を変えても、片づけは続く
            jobs.update(jobs_by["a.wav"], state="done")
            auto.tidy()  # 保存先に移す前は、消さない
            self.assertEqual(names(work), ["a.wav", "b.wav", "c.wav"])
            jobs.update(jobs_by["a.wav"], audioAt=str(kept / "日時_a.wav"))
            auto.tidy()  # 写しが見当たらない間も、消さない
            self.assertEqual(names(work), ["a.wav", "b.wav", "c.wav"])
            shutil.copyfile(work / "a.wav", kept / "日時_a.wav")
            (kept / "日時_b.mp3").write_bytes(b"x")
            jobs.update(jobs_by["b.wav"], state="done", audioAt=str(kept / "日時_b.mp3"))
            auto.tidy()
            self.assertEqual((names(work), names(kept)), (["c.wav"], ["b.wav", "日時_a.wav", "日時_b.mp3"]))
            jobs.update(jobs_by["c.wav"], state="deleting")
            auto.tidy()  # ノートを消したら、元の場所に戻す
            self.assertEqual((names(inbox), work.exists(), auto.state["came"]), (["c.wav"], False, []))
            auto.watch_inbox()
            self.assertEqual((names(inbox), len(jobs.items)), (["c.wav"], 3))
            (inbox / "a.wav").write_bytes(again)  # 同じ名前と日時で、もう一度送られた
            os.utime(inbox / "a.wav", (1000, 1000))
            auto.watch_inbox()
            self.assertEqual(list(auto.twice.values()), [jobs_by["a.wav"]["id"]])

    def test_airdropped_twice_is_asked(self):
        inbox = self.root / "inbox"
        with patch.object(auto.system, "downloads", lambda: inbox), patch.object(auto.system, "AIRDROP", True), patch.object(
            auto.system, "airdropped", lambda p: True
        ), patch.object(auto, "SETTLE", 0), patch.multiple(auto, twice={}, anyway=set()):
            auto.set_airdrop(True)
            for name in ("a.wav", "b.wav", "c.wav"):
                sound(inbox / name, True)
                auto.watch_inbox()
            first = next(iter(jobs.items))
            self.assertEqual((len(jobs.items), list(auto.twice.values())), (1, [first, first]))
            one, other = auto.twice
            self.assertTrue(auto.answer(one, False))
            auto.watch_inbox()
            self.assertEqual(len(jobs.items), 1)
            self.assertTrue(auto.answer(other, True))
            auto.watch_inbox()
            auto.watch_inbox()
            self.assertEqual((len(jobs.items), auto.twice, auto.anyway), (2, {}, set()))
            self.assertFalse(auto.answer(other, True))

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
        auto.set_documents([dict(kind="actions"), own, dict(kind="split")])
        auto.set_inbox(str(self.root / "inbox"))
        sound(self.root / "inbox/day.wav")
        auto.watch_inbox()
        auto.watch_inbox()
        (j,) = jobs.items.values()
        done = []
        jobs.update(j, state="done", finished=time.time())
        for _ in range(6):
            auto.follow_up()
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
        auto.set_documents([dict(kind="homeday"), dict(kind="summary"), dict(kind="split"), dict(kind="workday")])
        plan = {p["kind"]: p.get("source") for p in auto.state["documents"]}
        self.assertEqual(plan, dict(split=None, homeday=None, summary="business", workday=None))
        for kind, side in reports.ONLY.items():  # 要求に何と書かれていても、決まった側だけ
            made = reports.settings(dict(kind=kind, model=support.MODEL, source="business"))
            self.assertEqual(made["source"], side)
        out = self.root / "out"
        auto.set_folder(str(out))
        j = self.finished()
        jobs.update(j, kind="minutes", started=0, report=dict(kind="homeday", model="m"))
        for name in ("split", "business", "private", "homeday"):
            (jobs.directory(j) / name).write_text(name)
        jobs.complete(j)
        self.assertEqual(set(j["records"]), {"split", "business", "private", "homeday"})
        auto.export()
        self.assertEqual(len(list((out / "プライベート").iterdir())), 2)

    def test_new_private_document_only_needs_reports(self):
        import worker

        # 文書の定義だけを足し、自動作成から書き出しまで通す。
        kind = "diary"
        for table, value in ((reports.NAMES, "日記"), (reports.DEFAULTS, "短く"), (reports.DEFAULTS_EN, "Brief"),
                             (reports.ONLY, "private")):
            self.enterContext(patch.dict(table, {kind: value}))
        auto.set_documents([dict(kind=kind)])
        auto.set_folder(str(self.root / "out"))
        j = self.finished()
        folder = jobs.directory(j)
        work = folder / "work"
        work.mkdir()
        jobs.update(j, plan=auto.state["documents"])
        auto.follow_up()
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
        auto.export()
        files = list((self.root / "out" / "プライベート").glob("*日記*.txt"))
        self.assertEqual(len(files), 1)
        self.assertIn("今日のこと", files[0].read_text(encoding="utf-8-sig"))
        bases = {row["kind"] for row in formats.view()["formats"] if row["base"]}
        self.assertIn("minutes", bases)
        self.assertTrue(bases.isdisjoint({kind, "split", "workday", "homeday"}))

    def test_private_talk_is_never_used_when_sorting_failed(self):
        auto.set_documents([dict(kind="split"), dict(kind="summary")])
        j = self.finished()
        jobs.update(j, plan=auto.state["documents"][1:])
        auto.follow_up()
        self.assertEqual((j["state"], j["plan"]), ("done", []))

    def test_formats_of_the_previous_version_are_kept(self):
        own = dict(kind="custom-" + "a" * 16, name="日報", template="短く")
        auto.STORE.write_text(json.dumps(dict(auto.state, documents=[own, dict(kind="summary", template="一行で")])))
        auto.load()
        self.assertEqual(auto.view()["documents"], [own["kind"], "summary"])
        self.assertEqual(formats.find(own["kind"], "ja"), own)
        self.assertEqual(formats.find("summary", "ja")["template"], "一行で")
        # 直した書式は、次の自動作成から使う。消せば、自動作成からも外れる。
        formats.save(own["kind"], "長く", "ja", "日報")
        j = self.finished()
        jobs.update(j, plan=auto.state["documents"])
        auto.follow_up()
        self.assertEqual(j["report"]["template"], "長く")
        formats.delete(own["kind"])
        auto.drop_document(own["kind"])
        self.assertEqual(auto.view()["documents"], ["summary"])
        jobs.update(j, state="done", plan=[dict(kind=own["kind"])])
        auto.follow_up()
        self.assertEqual((j["state"], j["plan"]), ("done", []))

    def test_bad_documents(self):
        for rows in ("x", [1], [dict(kind="business")], [dict(kind="nope")], [dict(kind="summary")] * 2):
            with self.assertRaises(ValueError, msg=rows):
                auto.set_documents(rows)

    def test_sorting(self):
        texts = ["見積もりの件", "お昼なに食べる", "うーん", "納期の確認", "答えのない発言"]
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

    def test_sorted_files_go_to_separate_folders(self):
        auto.set_folder(str(self.root / "out"))
        j = self.finished()
        folder = jobs.directory(j)
        jobs.update(j, kind="minutes", started=0, report=dict(kind="split", model="m"))
        for kind in ("split", "business", "private"):
            (folder / kind).write_text(kind)
        jobs.complete(j)
        auto.export()
        made = {str(p.relative_to(self.root / "out").parent) for p in (self.root / "out").rglob("*.txt")}
        self.assertEqual(made, {".", "業務", "プライベート"})

    def test_agents_cannot_point_to_a_synced_folder(self):
        (self.root / "Dropbox").mkdir()
        for bad in (str(self.root / "Dropbox"), "relative", str(self.root / "none"), None):
            with self.assertRaises(ValueError):
                auto.place(bad)

    def test_synced_folder_is_marked(self):
        auto.set_folder(str(self.root / "Dropbox/notes"))
        self.assertTrue(auto.view()["synced"])


if __name__ == "__main__":
    unittest.main()
