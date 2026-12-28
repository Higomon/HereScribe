"""音声の保存先。外付けのディスクは一時フォルダで代用する。"""

from pathlib import Path
import json
import os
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
        folder = audio_place.own(self.disk)
        return sorted(p.name for p in folder.iterdir()) if folder.is_dir() else []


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

    def by_folder(self):
        """別のディスクを、作り直したフォルダで代用する。"""
        support.start(self, audio_place, apart=False)
        support.start(self, audio_place.system, disk_id=lambda p: str(self.disk.stat().st_ino) if self.disk.is_dir() else "")

    def test_another_disk_at_the_same_place_is_left_alone(self):
        self.by_folder()
        moved = self.note("前.mp3")
        audio_place.choose(str(self.disk))
        audio_place.step(jobs)
        kept = audio_place.find(moved, None)
        away = self.disk.rename(self.disk.with_name(self.disk.name + "-away"))
        self.addCleanup(shutil.rmtree, away, True)
        self.disk.mkdir()
        waiting = self.note("後.mp3")
        audio_place.step(jobs)
        self.assertEqual(list(self.disk.iterdir()), [])
        self.assertTrue((jobs.directory(waiting) / "source").exists())
        self.assertEqual(audio_place.view()["problem"], audio_place.NO_FOLDER)
        # 外している間に消した音声は、元のディスクが戻るまで覚えておく。
        jobs.delete_sounds([moved["id"]])
        audio_place.own(self.disk).mkdir(parents=True)
        audio_place.step(jobs)
        shutil.rmtree(self.disk)
        away.rename(self.disk)
        self.assertTrue(kept.exists())
        audio_place.step(jobs)
        self.assertFalse(kept.exists())
        self.assertEqual(len(self.files()), 1)
        self.assertEqual(audio_place.view()["problem"], "")

    def test_replaced_file_is_not_played(self):
        j = self.note()
        audio_place.choose(str(self.disk))
        audio_place.step(jobs)
        path = audio_place.find(j, None)
        os.utime(path, (1, 1))  # 日時だけが変わったものは、中身を照合して使い続ける
        self.assertFalse(jobs.has_audio(j))
        audio_place.step(jobs)
        self.assertTrue(jobs.has_audio(j))
        path.write_bytes(b"xyz")
        os.utime(path, (2, 2))
        for _ in range(2):
            self.assertFalse(jobs.has_audio(j))
            audio_place.step(jobs)
        self.assertEqual(path.read_bytes(), b"xyz")

    def test_leftover_inside_is_removed_later(self):
        j = self.note()
        audio_place.choose(str(self.disk))
        audio_place.step(jobs)
        left = jobs.directory(j) / "source"
        left.write_bytes(b"abc")  # 再生中で消せなかった
        jobs.update(j, audioLeft=["source"])
        audio_place.step(jobs)
        self.assertFalse(left.exists())
        self.assertTrue(jobs.has_audio(j))

    def test_wrong_file_never_costs_the_good_copy(self):
        """別のものに置き換わった音声を信用して、内部の正しい写しを消さない。"""
        j = self.note()
        jobs.update(j, audioFingerprint=audio_place.audio_files.fingerprint(jobs.directory(j) / "source"))
        audio_place.choose(str(self.disk))
        audio_place.step(jobs)
        path, left = Path(j["audioAt"]), jobs.directory(j) / "source"
        left.write_bytes(b"abc")
        info = path.stat()
        path.write_bytes(b"xyz")
        os.utime(path, ns=(info.st_atime_ns, info.st_mtime_ns))
        jobs.update(j, audioLeft=["source"])
        audio_place.step(jobs)
        self.assertEqual((left.read_bytes(), path.read_bytes()), (b"abc", b"xyz"))

    def test_old_settings_do_not_adopt_another_disk(self):
        j = self.note()
        jobs.update(j, audioFingerprint=audio_place.audio_files.fingerprint(jobs.directory(j) / "source"))
        audio_place.choose(str(self.disk))
        audio_place.step(jobs)
        jobs.update(j, audioSeen=None, audioDisk=None)  # 0.1.9 までの控え
        audio_place.save(disk=None)
        away = self.disk.with_name(self.disk.name + "-off")
        self.addCleanup(shutil.rmtree, away, True)
        waiting = self.note("次.mp3")
        there = lambda p: "" if Path(p) == audio_place.config.HOME else "A" if away.exists() is False else "B"
        with patch.object(audio_place.system, "disk_id", side_effect=there):
            self.disk.rename(away)
            for made in (self.disk, audio_place.own(self.disk)):
                made.mkdir(parents=True, exist_ok=True)
                audio_place.step(jobs)
                self.assertEqual((list(self.disk.rglob("*.*")), audio_place.state["disk"]), ([], None))
                self.assertEqual(audio_place.view()["problem"], audio_place.NO_FOLDER)
            shutil.rmtree(self.disk)
            away.rename(self.disk)
            audio_place.step(jobs)
            self.assertEqual((audio_place.state["disk"], j["audioDisk"], len(self.files())), ("A", "A", 2))
            self.assertTrue(jobs.has_audio(j) and jobs.has_audio(waiting))

    def test_disk_swapped_before_writing(self):
        """巡回の途中で差し替わっても、書きかけも残さない。"""
        j = self.note()
        audio_place.choose(str(self.disk))
        with patch.object(audio_place, "writable", side_effect=[True, False]):
            audio_place.step(jobs)
        self.assertEqual((self.files(), audio_place.view()["problem"]), ([], audio_place.NO_WRITE))
        self.assertEqual((jobs.directory(j) / "source").read_bytes(), b"abc")

    def test_original_stays_while_the_new_copy_is_missing(self):
        j = self.note()
        audio_place.choose(str(self.disk))
        audio_place.step(jobs)
        old, other = Path(j["audioAt"]), self.disk / "次の場所"
        other.mkdir()
        audio_place.choose(str(other))
        audio_place.move(j, jobs, audio_place.state["folder"])
        Path(j["audioAt"]).unlink()
        audio_place.sweep(jobs)
        self.assertTrue(old.exists())

    def test_audio_that_is_away_does_not_count_as_used_space(self):
        j = self.note()
        audio_place.choose(str(self.disk))
        audio_place.step(jobs)
        jobs.update(j, audioDisk="別のディスク")
        self.assertEqual((jobs.info(j)["audioLost"], jobs.audio_sizes()), ("away", []))

    def old_note(self, **more):
        """0.1.9 までに移した音声。指紋はあるが、置いたときの日時とディスクの控えがない。"""
        j = self.note(**more)
        jobs.update(j, audioFingerprint=audio_place.audio_files.fingerprint(jobs.directory(j) / "source"))
        audio_place.choose(str(self.disk))
        audio_place.step(jobs)
        jobs.update(j, audioSeen=None, audioDisk=None)
        return j

    def test_old_record_with_other_contents_is_never_used(self):
        j = self.old_note()
        path = Path(j["audioAt"])
        self.assertTrue(jobs.has_audio(j))  # 確かめる前も、再生はできる
        self.assertFalse(audio_place.sure(j))  # 消す判断には使わない
        path.write_bytes(b"xyz")
        jobs.update(j, state="queued", order=1)
        with patch.object(jobs, "start_job", return_value=None) as start:
            jobs.tick()
            start.assert_not_called()  # 照合するまで待つ
            jobs.update(self.note("次.mp3"), state="queued", order=2)
            jobs.tick()
            self.assertEqual(start.call_args.args[0]["name"], "次.mp3")  # 後の録音は待たせない
        self.assertFalse(audio_place.ensure(j, jobs))
        audio_place.checked.clear()  # 開き直しても、別のものは使わない
        self.assertFalse(audio_place.ensure(j, jobs))
        audio_place.step(jobs)
        self.assertEqual((jobs.info(j)["audioLost"], [r for r in jobs.audio_sizes() if r[0] is j]), ("gone", []))
        self.assertIsNone(jobs.start_job(j, time.time()))
        self.assertEqual((j["state"], j["error"]), ("failed", jobs.NO_SOUND))
        with patch.object(audio_place, "move") as move:  # 移す先を変えても、写さない
            other = self.disk / "次"
            other.mkdir()
            audio_place.choose(str(other))
            audio_place.step(jobs)
            move.assert_not_called()
        self.assertEqual(path.read_bytes(), b"xyz")

    def test_original_stays_unless_the_new_copy_is_right(self):
        for home in (False, True):
            j = self.old_note(name=f"{home}.mp3")
            audio_place.step(jobs)
            old, other = Path(j["audioAt"]), self.disk / f"次{home}"
            other.mkdir()
            audio_place.choose("" if home else str(other))
            audio_place.move(j, jobs, audio_place.state["folder"])
            copy = audio_place.find(j, jobs.directory(j))
            info = copy.stat()
            if home:
                copy.unlink()
            else:
                copy.write_bytes(b"xyz")
                os.utime(copy, ns=(info.st_atime_ns, info.st_mtime_ns))
            audio_place.sweep(jobs)
            self.assertTrue(old.exists(), home)
            self.assertEqual(audio_place.ensure(j, jobs), home)
            copy.write_bytes(b"abc")
            os.utime(copy, ns=(info.st_atime_ns, info.st_mtime_ns))
            audio_place.checked.clear()
            audio_place.recheck(jobs)
            audio_place.sweep(jobs)
            self.assertFalse(old.exists(), home)

    def test_unreadable_old_audio_fails_instead_of_waiting(self):
        j = self.old_note()
        jobs.update(j, state="queued", order=1)
        with patch.object(audio_place.audio_files, "fingerprint", side_effect=PermissionError):
            audio_place.step(jobs)
        jobs.tick()
        self.assertEqual(j["state"], "failed")
        audio_place.checked[j["id"]] = (audio_place.checked[j["id"]][0], -audio_place.AGAIN)
        audio_place.step(jobs)  # 読めるようになったら、また使える
        self.assertTrue(jobs.has_audio(j) and audio_place.sure(j))

    def test_failed_look_does_not_skip_the_comparison(self):
        j = self.old_note()
        path = Path(j["audioAt"])
        path.write_bytes(b"xyz")
        real, fails = Path.stat, [True]

        def look(p, **k):
            if p == path and fails and fails.pop():
                raise OSError
            return real(p, **k)

        with patch.object(Path, "stat", look):
            self.assertFalse(audio_place.ensure(j, jobs))
        self.assertFalse(audio_place.ensure(j, jobs))

    def test_every_round_compares_at_least_one(self):
        notes = [self.old_note(name=f"{n}.mp3") for n in range(3)]
        for j in notes:
            jobs.update(j, audioSeen=None, audioDisk=None)
        with patch.object(audio_place, "SPARE", -1):
            for left in (2, 1, 0):
                audio_place.recheck(jobs)
                self.assertEqual(sum(not audio_place.sure(j) for j in notes), left)

    def test_unknown_disk_waits_until_it_is_chosen_again(self):
        """どのディスクだったかの裏付けがなければ書かない。選び直せば、中身の合う録音を結び直す。"""
        j = self.old_note()
        there = lambda p: "" if Path(p) == audio_place.config.HOME else "B"
        with patch.object(audio_place.system, "disk_id", side_effect=there):
            jobs.update(j, audioDisk="A", audioSeen=audio_place.seen(Path(j["audioAt"]).stat()))
            audio_place.save(disk="A")
            audio_place.step(jobs)
            self.assertEqual(jobs.info(j)["audioLost"], "away")
            audio_place.choose(str(self.disk))
            audio_place.step(jobs)
            self.assertEqual((j["audioDisk"], jobs.has_audio(j)), ("B", True))
            jobs.operate(j, "delete")
            jobs.tick()
            audio_place.step(jobs)
            waiting = self.note("次.mp3")
            audio_place.save(disk=None)
            audio_place.step(jobs)
            self.assertEqual((self.files(), audio_place.view()["problem"]), ([], audio_place.NO_FOLDER))
            audio_place.choose(str(self.disk))
            audio_place.step(jobs)
            self.assertTrue(waiting["audioAt"] and len(self.files()) == 1)

    def test_folder_inside_that_points_to_a_cloud(self):
        cloud = self.disk / "Dropbox"
        cloud.mkdir()
        support.start(self, audio_place.config, in_cloud=lambda p: "Dropbox" in str(Path(p).resolve()))
        place = self.disk / "local"
        place.mkdir()
        try:
            (place / audio_place.ROOT).symlink_to(cloud, target_is_directory=True)
        except OSError:
            self.skipTest("リンクを作れない")
        audio_place.choose(str(place))
        self.assertEqual((audio_place.state["folder"], audio_place.view()["problem"]), ("", audio_place.CLOUD))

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
            self.assertEqual(audio_place.state["folder"], str(audio_place.own(self.disk)))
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
        j, folder = self.placed(), audio_place.own(self.disk)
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
        self.assertEqual(Path(j["audioAt"]).parent.name, "2_処理済")

    def test_old_folder_goes_only_when_it_is_empty(self):
        for mine in (None, "自分のメモ.txt"):
            with self.subTest(mine=mine):
                before = self.disk / "文字起こし済み"
                before.mkdir()
                audio_place.STORE.write_text(json.dumps(dict(folder=str(before), disk=audio_place.system.disk_id(self.disk), leftover=[])), encoding="utf-8")
                j = self.note()
                old = before / "2026-12-25_0900_会議.mp3"
                old.write_bytes(b"abc")
                (before / ".DS_Store").write_bytes(b"x")
                if mine:
                    (before / mine).write_text("x")
                (jobs.directory(j) / "source").unlink()
                jobs.update(j, audioAt=str(old))
                audio_place.load()
                for _ in range(3):
                    audio_place.step(jobs)
                self.assertEqual(Path(j["audioAt"]).read_bytes(), b"abc")
                self.assertEqual(Path(j["audioAt"]).parent, audio_place.own(self.disk))
                self.assertFalse(old.exists())
                self.assertEqual(before.exists(), bool(mine))
                self.assertEqual(audio_place.state["old"], "")

    def test_names_follow_the_language_of_the_computer(self):
        with patch.object(audio_place.system, "japanese", lambda: False):
            made = audio_place.own(self.disk)
            self.assertEqual((made.name, audio_place.beside(made).name), ("2_Processed", "1_Unprocessed"))
            audio_place.choose(str(self.disk))
        self.assertEqual(audio_place.view()["made"], ["1_Unprocessed", "2_Processed"])
        self.assertEqual(audio_place.own(self.disk), made)  # 言語を変えても、同じフォルダを使い続ける
        self.assertEqual(audio_place.own(self.disk / "HereScribe/2_処理済"), made)  # 日本語のパソコンの設定を移したとき
        self.assertTrue(audio_place.ours(made) and audio_place.ours(audio_place.beside(made)))

    def test_empty_folders_follow_the_language_of_the_screen(self):
        names = lambda: sorted(p.name for p in (self.disk / "HereScribe").iterdir())
        audio_place.choose(str(self.disk))
        for language, made, first in (("en", "2_Processed", "1_Unprocessed"), ("ja", "2_処理済", "1_未処理"), ("en", "2_Processed", "1_Unprocessed")):
            (audio_place.own(self.disk) / ".DS_Store").write_bytes(b"x")
            audio_place.speak(language)
            self.assertEqual((names(), Path(audio_place.state["folder"]).name), ([first, made], made))
        j = self.note()
        audio_place.step(jobs)
        audio_place.speak("ja")  # 音声が入ったあとは、そのまま
        self.assertEqual((names(), Path(j["audioAt"]).parent.name), (["1_Unprocessed", "2_Processed"], "2_Processed"))
        audio_place.speak("ja")
        other = self.disk / "別"
        other.mkdir()
        self.assertEqual(audio_place.own(other).name, "2_処理済")  # 新しい場所では、選んだ言語で作る
        with self.assertRaises(ValueError):
            audio_place.speak("fr")

    def test_choosing_the_old_folder_does_not_nest(self):
        for name in ("文字起こし済み", "音声ノート", audio_place.ROOT, "HereScribe/1_未処理", "HereScribe/2_処理済"):
            self.assertEqual(audio_place.own(self.disk / name), audio_place.own(self.disk))
        self.assertEqual(audio_place.own(self.disk), audio_place.own(self.disk))


if __name__ == "__main__":
    unittest.main()
