"""音声の保存先。外付けのディスクは一時フォルダで代用する。"""

from pathlib import Path
import json
import shutil
import time
import unittest
from unittest.mock import patch

from . import support
import audio_place
import jobs


class Base(unittest.TestCase):
    def setUp(self):
        self.root = support.isolate(self)
        self.disk = self.root.parent / (self.root.name + "-disk")
        self.disk.mkdir()
        self.addCleanup(shutil.rmtree, self.disk, True)
        support.start(self, audio_place.system, exclude_from_backup=lambda f: None)
        support.start(self, audio_place.config, in_cloud=lambda p: "Dropbox" in str(p))
        jobs.set_keep(0, 0)

    def note(self, name="会議.mp3", **more):
        _, made = jobs.register(name, 3)
        j = jobs.store.items[made["id"]]
        (jobs.directory(j) / "source").write_bytes(b"abc")
        (jobs.directory(j) / "result").write_text("本文")
        jobs.update(j, **dict(dict(state="done", finished=time.time()), **more))
        return j

    def files(self):
        return sorted(p.name for p in (self.disk / audio_place.NAME).iterdir())


class AudioPlace(Base):
    def test_audio_moves_with_a_readable_name_and_back(self):
        first, twin = self.note(), self.note()
        busy = self.note("処理中.mp3", state="running")
        audio_place.choose(str(self.disk))
        audio_place.step(jobs)
        names = self.files()
        self.assertEqual(len(names), 2, names)
        self.assertTrue(all("_会議" in n and n.endswith(".mp3") for n in names))
        for j in (first, twin):
            self.assertFalse((jobs.directory(j) / "source").exists())
            self.assertEqual(audio_place.find(j, jobs.directory(j)).read_bytes(), b"abc")
            self.assertTrue(jobs.info(j)["hasAudio"])
        self.assertTrue((jobs.directory(busy) / "source").exists())  # 処理が終わるまで動かさない
        audio_place.choose("")
        audio_place.step(jobs)
        self.assertEqual(self.files(), names)
        audio_place.step(jobs)
        self.assertEqual(self.files(), [])
        self.assertEqual((jobs.directory(first) / "source").read_bytes(), b"abc")

    def test_automatic_delete_reaches_the_disk(self):
        j = self.note(created=time.time() - 40 * 86400)
        audio_place.choose(str(self.disk))
        audio_place.step(jobs)
        self.assertEqual(len(self.files()), 1)
        jobs.set_keep(30, 0)
        jobs.tick()
        self.assertEqual(len(self.files()), 1)
        audio_place.step(jobs)
        self.assertEqual(self.files(), [])
        self.assertIn(j["id"], jobs.store.items)
        self.assertFalse(jobs.info(j)["hasAudio"])
        gone = self.note("b.mp3")
        audio_place.step(jobs)
        jobs.operate(gone, "delete")
        jobs.tick()
        self.assertEqual(len(self.files()), 1)
        audio_place.step(jobs)
        self.assertEqual(self.files(), [])
        self.assertNotIn(gone["id"], jobs.store.items)

    def test_disk_that_is_not_connected(self):
        j = self.note()
        audio_place.choose(str(self.disk))
        audio_place.step(jobs)
        away = self.disk.with_name(self.disk.name + "-off")
        self.disk.rename(away)
        self.addCleanup(shutil.rmtree, away, True)
        view = jobs.info(j)
        self.assertEqual((view["hasAudio"], view["audioLost"], view["hasText"]), (False, "away", True))
        waiting = self.note("次.mp3")
        audio_place.step(jobs)
        self.assertEqual(audio_place.view()["problem"], audio_place.NO_FOLDER)
        self.assertTrue((jobs.directory(waiting) / "source").exists())
        jobs.operate(j, "delete")
        jobs.tick()
        self.assertNotIn(j["id"], jobs.store.items)
        away.rename(self.disk)  # つなぎ直すと、残っていた分を消し、待っていた分を移す
        audio_place.step(jobs)
        self.assertEqual(audio_place.view()["problem"], "")
        self.assertEqual(len(self.files()), 1)
        self.assertIn("次", self.files()[0])

    def test_full_disk_keeps_the_original(self):
        j = self.note()
        audio_place.choose(str(self.disk))
        audio_place.shutil.disk_usage.return_value.free = 1
        audio_place.step(jobs)
        self.assertEqual(audio_place.view()["problem"], audio_place.NO_WRITE)
        self.assertEqual((jobs.directory(j) / "source").read_bytes(), b"abc")
        self.assertEqual(self.files(), [])

    def test_processing_is_told_where_the_audio_is(self):
        j = self.note()
        audio_place.choose(str(self.disk))
        audio_place.step(jobs)
        with patch.object(jobs.system, "popen_awake") as started:
            jobs.start_job(j, time.time())
        self.assertEqual(started.call_args.kwargs["env"]["HERESCRIBE_AUDIO"], j["audioAt"])

    def test_synced_folder_is_refused(self):
        audio_place.choose(str(self.disk / "Dropbox"))
        self.assertEqual((audio_place.state["folder"], audio_place.problem), ("", audio_place.CLOUD))


class Names(Base):
    """ノートの名前と、移した音声のファイル名。"""

    def placed(self, **more):
        j = self.note("251225_0921.MP3", audioFingerprint=audio_place.audio_files.fingerprint(self.sample()), **more)
        audio_place.choose(str(self.disk))
        audio_place.step(jobs)
        return j

    def sample(self):
        path = self.root / "sample"
        path.write_bytes(b"abc")
        return path

    def test_reconnected_disk_never_loses_replacement_or_legacy_file(self):
        j = self.placed()
        file = Path(j["audioAt"])
        away = self.disk.with_name(self.disk.name + "-off")
        self.disk.rename(away)
        self.addCleanup(shutil.rmtree, away, True)
        jobs.operate(j, "delete")
        jobs.tick()
        away.rename(self.disk)
        file.write_bytes(b"xyz")
        old = self.disk / "old.mp3"
        old.write_bytes(b"abc")
        audio_place.state["leftover"].append(str(old))
        audio_place.save()
        audio_place.load()
        audio_place.sweep()
        self.assertEqual((file.read_bytes(), old.read_bytes()), (b"xyz", b"abc"))
        self.assertEqual(len(audio_place.state["leftover"]), 1)
        self.assertTrue(audio_place.view()["problem"])
        file.write_bytes(b"abc")
        audio_place.sweep()
        self.assertFalse(file.exists())

    def test_discard_waits_for_sweep_without_locks(self):
        j = self.placed()
        file = Path(j["audioAt"])
        fingerprint = audio_place.audio_files.fingerprint

        def check(path):
            self.assertFalse(jobs.lock._is_owned() or audio_place.lock._is_owned())
            result = fingerprint(path)
            audio_place.discard(dict(j, audioAt=str(self.disk / "next.mp3")))
            file.write_bytes(b"replacement")
            return result

        with patch.object(audio_place.audio_files, "fingerprint", side_effect=check) as verify:
            with jobs.lock:
                jobs.drop_audio(j)
            verify.assert_not_called()
            audio_place.step(jobs)
            verify.assert_called_once_with(file)
        self.assertEqual(file.read_bytes(), b"replacement")
        self.assertEqual(len(audio_place.state["leftover"]), 2)

    def test_changed_names_without_parent(self):
        files = [Path(self.placed()["audioAt"]) for _ in range(2)]
        for j in jobs.store.items.values():
            jobs.drop_audio(j)
        for file in files:
            file.write_bytes(b"xyz")
        audio_place.sweep()
        view = audio_place.view()
        self.assertEqual(view["problem"], audio_place.CHANGED)
        self.assertEqual(view["changed"], [file.name for file in files])

    def test_file_follows_the_name_of_the_note(self):
        j = self.placed()
        jobs.rename(j, " 営業会議 1/2: 春 ")
        self.assertEqual(j["name"], "営業会議 1／2: 春.MP3")
        audio_place.step(jobs)
        self.assertEqual(len(self.files()), 1)
        self.assertTrue(self.files()[0].endswith("_営業会議 1／2_ 春.mp3"), self.files())
        self.assertEqual(audio_place.find(j, jobs.directory(j)).read_bytes(), b"abc")
        before = self.files()
        audio_place.step(jobs)
        self.assertEqual(self.files(), before)
        for bad in ("", "  ", None, ".x", "あ" * 300, "a\nb"):
            with self.assertRaises(ValueError):
                jobs.rename(j, bad)

    def test_real_path_is_shown(self):
        """「HereScribeの中」のような言い方ではなく、開ける場所を出す。"""
        with patch.dict(audio_place.state, folder=""), patch.object(audio_place.config, "DATA", Path.home() / "x/jobs"):
            shown = audio_place.view()["path"]
            self.assertEqual(Path(shown).expanduser(), Path.home() / "x/jobs")
        with patch.dict(audio_place.state, folder=str(self.disk)):
            self.assertEqual(Path(audio_place.view()["path"]).expanduser(), self.disk)

    def test_downloads_is_the_first_place(self):
        audio_place.STORE.unlink(missing_ok=True)
        audio_place.state["folder"] = ""
        with patch.object(audio_place.system, "downloads", lambda: self.disk):
            with patch.object(audio_place.config, "in_cloud", lambda p: True):
                audio_place.begin()
                self.assertEqual(audio_place.state["folder"], "")  # クラウドと同期していれば、使わない
            audio_place.begin()
            self.assertEqual(audio_place.state["folder"], str(self.disk / audio_place.NAME))
            audio_place.choose("")  # 移さないと選んだら、次に開いても戻さない
            audio_place.begin()
            self.assertEqual(audio_place.state["folder"], "")

    def test_file_in_use_is_renamed_later(self):
        j = self.placed()
        jobs.rename(j, "後で")
        with patch.object(Path, "rename", side_effect=PermissionError):
            audio_place.step(jobs)
        self.assertEqual(audio_place.view()["problem"], "")
        self.assertTrue(jobs.info(j)["hasAudio"])
        audio_place.step(jobs)
        self.assertIn("後で", self.files()[0])

    def test_name_can_change_during_processing(self):
        j = self.placed()
        jobs.update(j, state="running")
        jobs.rename(j, "新しい名前")
        audio_place.step(jobs)
        self.assertNotIn("新しい", self.files()[0])
        jobs.update(j, state="done")
        audio_place.step(jobs)
        self.assertIn("新しい名前", self.files()[0])

    def test_file_renamed_or_sorted_by_the_user_is_found(self):
        j, folder = self.placed(), self.disk / audio_place.NAME
        other = self.note("別.mp3")
        audio_place.step(jobs)
        (folder / "2026").mkdir()
        (folder / "違う.mp3").write_bytes(b"xyz")
        Path(j["audioAt"]).rename(folder / "2026/私の名前.mp3")
        self.assertEqual(jobs.info(j)["audioLost"], "gone")
        audio_place.step(jobs)
        self.assertEqual(j["audioAt"], str(folder / "2026/私の名前.mp3"))  # 利用者が付けた名前と場所のまま
        self.assertTrue(jobs.info(j)["hasAudio"])
        self.assertNotEqual(other["audioAt"], j["audioAt"])
        jobs.rename(j, "定例")
        audio_place.step(jobs)
        self.assertTrue(j["audioAt"].endswith("_定例.mp3") and Path(j["audioAt"]).parent.name == "2026", j["audioAt"])

    def test_deleted_file_leaves_the_note(self):
        j = self.placed()
        Path(j["audioAt"]).unlink()
        audio_place.step(jobs)
        view = jobs.info(j)
        self.assertEqual((view["hasAudio"], view["audioLost"], view["hasText"]), (False, "gone", True))

    def test_folder_of_the_previous_version_is_renamed(self):
        audio_place.STORE.write_text(json.dumps(dict(folder=str(self.disk / "音声ノート"), leftover=[])), encoding="utf-8")
        j = self.note()
        (self.disk / "音声ノート").mkdir()
        old = self.disk / "音声ノート/2026-12-25_0900_会議.mp3"
        old.write_bytes(b"abc")
        (jobs.directory(j) / "source").unlink()
        jobs.update(j, audioAt=str(old))
        audio_place.load()
        audio_place.step(jobs)
        self.assertTrue(old.exists())
        audio_place.step(jobs)
        self.assertFalse(old.exists())
        self.assertEqual(Path(j["audioAt"]).parent.name, audio_place.NAME)


if __name__ == "__main__":
    unittest.main()
