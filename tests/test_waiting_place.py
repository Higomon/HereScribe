"""文字起こし前の音声を置く「1_未処理」。"""

import io
from pathlib import Path
import shutil
import time
import unittest
from unittest.mock import patch

from . import support
import audio_place
import jobs
import waiting_place

SOUND = b"abc" * 1000


class Waiting(unittest.TestCase):
    def setUp(self):
        self.root = support.isolate(self)
        self.disk = self.root.parent / (self.root.name + "-disk")
        self.disk.mkdir()
        self.addCleanup(shutil.rmtree, self.disk, True)
        support.start(self, audio_place.system, exclude_from_backup=lambda f: None)
        support.start(self, audio_place.config, in_cloud=lambda p: "Dropbox" in str(p))
        support.start(self, jobs.audio_files, duration=lambda p: 1.0)
        jobs.set_keep(0, 0)
        self.after = audio_place.own(self.disk)
        self.before = audio_place.beside(self.after)

    def send(self, name="会議.mp3", status=200, **more):
        _, made = jobs.register(name, len(SOUND))
        j = jobs.store.items[made["id"]]
        self.assertEqual(jobs.upload(j, io.BytesIO(SOUND), len(SOUND), **more), status)
        return j

    def names(self, folder):
        return sorted(p.name for p in folder.iterdir())

    def finish(self, j):
        (jobs.directory(j) / "result").write_text("本文")
        jobs.update(j, state="done", finished=time.time())

    def test_audio_waits_here_and_moves_when_transcribed(self):
        audio_place.choose(str(self.disk))
        j = self.send()
        self.assertEqual(j["state"], "queued")
        self.assertEqual(len(self.names(self.before)), 1)
        self.assertFalse((jobs.directory(j) / "source").exists())
        self.assertEqual(audio_place.find(j, jobs.directory(j)).read_bytes(), SOUND)
        for state in ("queued", "running", "failed", "stopped"):
            jobs.update(j, state=state)
            audio_place.step(jobs)
            self.assertEqual((len(self.names(self.before)), self.names(self.after)), (1, []), state)
        self.finish(j)
        for _ in range(2):
            audio_place.step(jobs)
        self.assertEqual((self.names(self.before), len(self.names(self.after))), ([], 1))
        self.assertEqual(Path(j["audioAt"]).read_bytes(), SOUND)
        self.assertTrue(jobs.info(j)["hasAudio"])

    def test_worker_is_given_the_audio(self):
        audio_place.choose(str(self.disk))
        j = self.send()
        with patch.object(jobs.system, "popen_awake") as start:
            jobs.start_job(j, time.time())
        self.assertEqual(start.call_args.kwargs["env"]["HERESCRIBE_AUDIO"], j["audioAt"])

    def test_place_is_turned_off_while_waiting(self):
        audio_place.choose(str(self.disk))
        j = self.send()
        audio_place.choose("")
        for _ in range(2):
            audio_place.step(jobs)
        self.assertEqual(len(self.names(self.before)), 1)  # 待っている音声は動かさない
        self.finish(j)
        for _ in range(3):
            audio_place.step(jobs)
        self.assertEqual((jobs.directory(j) / "source").read_bytes(), SOUND)
        self.assertEqual(self.names(self.disk), [])  # 空になった入れ物は片づける
        again = self.send("b.mp3")
        self.assertIsNone(again.get("audioAt"))

    def test_place_is_moved_while_waiting(self):
        other = self.disk / "別"
        other.mkdir()
        audio_place.choose(str(self.disk))
        j = self.send()
        audio_place.choose(str(other))
        self.finish(j)
        for _ in range(3):
            audio_place.step(jobs)
        self.assertEqual(Path(j["audioAt"]).parent, audio_place.own(other))
        self.assertEqual(self.names(self.disk), ["別"])

    def test_another_disk(self):
        audio_place.choose(str(self.disk))
        real = Path.stat

        class Other:
            st_dev = -1

        def stat(path, **k):
            return Other if path == self.before and not k.get("real") else real(path)

        with patch.object(waiting_place, "usable", lambda: self.before), patch.object(Path, "is_dir", lambda p: p.exists()), patch.object(Path, "stat", stat):
            j = self.send()
        self.assertEqual(Path(j["audioAt"]).read_bytes(), SOUND)
        self.assertEqual(len(self.names(self.before)), 1)
        self.assertFalse((jobs.directory(j) / "source").exists())

    def test_receiving_goes_on_when_the_folder_is_away(self):
        audio_place.choose(str(self.disk))
        for wrong in (dict(disk="別のディスク"), dict(folder="/Volumes/ない/HereScribe/2_処理済")):
            with self.subTest(wrong), patch.dict(audio_place.state, wrong):
                j = self.send(f"{len(jobs.store.items)}.mp3")
                self.assertEqual((j["state"], j.get("audioAt")), ("queued", None))
                self.assertTrue((jobs.directory(j) / "source").is_file())
        with patch.object(waiting_place.system, "publish", side_effect=OSError):
            j = self.send("x.mp3")
        self.assertEqual((j["state"], j.get("audioAt")), ("queued", None))
        self.assertTrue((jobs.directory(j) / "source").is_file())

    def test_deleted_note_takes_its_audio(self):
        audio_place.choose(str(self.disk))
        j = self.send()
        jobs.operate(j, "delete")
        jobs.tick()
        audio_place.step(jobs)
        self.assertEqual(self.names(self.before), [])

    def test_audio_removed_by_hand(self):
        audio_place.choose(str(self.disk))
        j = self.send()
        Path(j["audioAt"]).unlink()
        self.assertEqual(audio_place.lost(j), "gone")
        jobs.tick()
        self.assertEqual(j["state"], "failed")

    def test_wav_replaced_by_mp3(self):
        audio_place.choose(str(self.disk))
        j = self.send("a.wav")
        old = Path(j["audioAt"])
        work = jobs.directory(j) / "work"
        work.mkdir()
        (work / "playback.mp3").write_bytes(b"small")
        (work / "playback.id").write_text(jobs.audio_files.fingerprint(work / "playback.mp3"))
        (jobs.directory(j) / "result").write_text("本文")
        jobs.finish(j)
        self.assertEqual(audio_place.find(j, jobs.directory(j)).read_bytes(), b"small")
        for _ in range(2):
            audio_place.step(jobs)
        self.assertFalse(old.exists())
        self.assertEqual(Path(j["audioAt"]).read_bytes(), b"small")
        self.assertEqual(Path(j["audioAt"]).parent, self.after)

    def test_stopped_halfway_leaves_nothing(self):
        """名前を付ける直前に止まったノートは、次の起動で音声ごと消える。"""
        audio_place.choose(str(self.disk))
        j = self.send()
        jobs.update(j, state="uploading")
        jobs.init()
        jobs.tick()
        audio_place.step(jobs)
        self.assertEqual(self.names(self.before), [])

    def test_folders_are_not_taken_in_again(self):
        for name in ("HereScribe/1_未処理", "HereScribe/2_処理済", "HereScribe/1_Unprocessed", "文字起こし済み", "文字起こし中"):
            self.assertTrue(audio_place.ours(self.disk / name))
        for name in ("1_未処理", "HereScribe", "仕事/2_処理済"):  # 利用者が作った、同じ名前のフォルダは見る
            self.assertFalse(audio_place.ours(self.disk / name))

    def test_folder_inside_the_other(self):
        """文字起こし済みのフォルダの中を選ばれても、終わった音声は外に出る。"""
        inner = self.after / "中"
        inner.mkdir(parents=True)
        audio_place.choose(str(inner))
        j = self.send()
        self.finish(j)
        for _ in range(2):
            audio_place.step(jobs)
        self.assertEqual(Path(j["audioAt"]).parent, audio_place.own(inner))


if __name__ == "__main__":
    unittest.main()
