"""すべてのノートの書き出しと読み込み。"""

import io
import json
import os
from pathlib import Path
import shutil
import tempfile
import time
import unittest
from unittest.mock import patch
import wave
import zipfile

from . import support
import audio_place
import exporting
import backup
import jobs as s
import note_store
import system


def sound(seconds, value=0):
    raw = io.BytesIO()
    with wave.open(raw, "wb") as f:
        f.setnchannels(1)
        f.setsampwidth(2)
        f.setframerate(16000)
        f.writeframes(bytes([value, 0]) * 16000 * seconds)
    return raw.getvalue()


class Backup(unittest.TestCase):
    def setUp(self):
        support.isolate(self)
        out = tempfile.TemporaryDirectory()
        self.addCleanup(out.cleanup)
        self.out = Path(out.name)
        support.start(self, backup.config, APP=self.out / "program/app")
        self.day = time.time() - 40 * 86400
        self.jobs = [self.note("定例会議.wav", sound(3), self.day), self.note("相談:記録.wav".replace(":", "："), sound(2, 1), self.day + 60)]
        s.keeper.policy = support.retention.Policy(0, 0)

    def note(self, name, audio, created):
        _, made = s.register(name, len(audio))
        j = s.store.items[made["id"]]
        self.assertEqual(s.upload(j, io.BytesIO(audio), len(audio)), 200)
        d = s.directory(j)
        (d / "result").write_text("[0:00:00]\n原文です\n\n―――\n録音\n")
        (d / "speakers").write_text(json.dumps([dict(start=0, end=2, original="原文です", speaker="話者1")]))
        (d / "minutes").write_text("決定事項")
        s.complete(j)
        version = note_store.update(d, dict(version="0", changes={"0": "直した文"}, speakers={"0": "田中"}))
        s.update(j, created=created, finished=created + 5, version=version, records=dict(minutes=dict(name="議事録", model="m", version=version, finished=created + 9)))
        return j

    def finish(self):
        backup.worker.join(20)
        self.assertEqual(backup.phase, "")

    def export(self, audio=True, folder=None):
        with patch.object(system, "pick_folder", return_value=str(folder or self.out)):
            self.assertTrue(backup.export(audio))
            self.finish()

    def load(self, path):
        with patch.object(system, "pick_zip", return_value=str(path)):
            self.assertTrue(backup.load())
            self.finish()

    def empty(self):
        for j in list(s.store.items.values()):
            shutil.rmtree(s.directory(j))
        s.store.items.clear()

    def only(self):
        files = list(self.out.iterdir())
        self.assertEqual([p.suffix for p in files], [".zip"])
        return files[0]

    def test_everything_comes_back(self):
        self.export()
        self.assertEqual((backup.problem, backup.last["notes"], backup.last["silent"]), ("", 2, 0))
        path = self.only()
        support.private(self, path, 0o600)
        with zipfile.ZipFile(path) as z:
            names = z.namelist()
            self.assertIn("0001 定例会議/議事録.txt", names)
            self.assertIn("直した文", z.read("0001 定例会議/文字起こし.txt").decode("utf-8-sig"))
            self.assertEqual(z.read("0001 定例会議/定例会議.wav"), sound(3))
        before = {j["id"]: s.info(j) for j in self.jobs}
        self.empty()
        s.keeper.policy = support.retention.Policy(30, 30)  # 40 日前のノートでも、戻してすぐには消えない
        self.load(path)
        self.assertEqual((backup.problem, backup.last["notes"], backup.last["left"]), ("", 2, 0))
        s.tick()
        for key, old in before.items():
            j = s.store.items[key]
            for field in ("name", "created", "duration", "language"):
                self.assertEqual(j.get(field), old.get(field), field)
            self.assertTrue(s.has_audio(j))
            part = note_store.read(s.directory(j))["parts"][0]
            self.assertEqual((part["text"], part["original"], part["speaker"]), ("直した文", "原文です", "田中"))
            self.assertEqual((s.directory(j) / "minutes").read_text(), "決定事項")
        first = s.store.items[self.jobs[0]["id"]]
        self.assertEqual(audio_place.find(first, s.directory(first)).read_bytes(), sound(3))
        # 開き直しても残る
        s.store.items.clear()
        with patch.object(s.config, "check_private"):
            s.init()
        self.assertTrue(s.has_audio(s.store.items[first["id"]]))
        # 戻した音声も、音声の保存先へ移る
        self.assertTrue(audio_place.misplaced(s.store.items[first["id"]], str(self.out)))

    def test_notes_already_here_are_kept(self):
        self.export()
        path = self.only()
        version = s.store.items[self.jobs[0]["id"]]["version"]
        note_store.update(s.directory(self.jobs[0]), dict(version=version, changes={"0": "あとで直した"}))
        s.operate(self.jobs[1], "delete")
        s.tick()
        self.load(path)
        self.assertEqual((backup.last["notes"], backup.last["known"]), (1, 1))
        self.assertEqual(note_store.read(s.directory(self.jobs[0]))["parts"][0]["text"], "あとで直した")

    def check_shown(self, shown):
        shown.assert_called_once_with(self.out.resolve())

    def test_show_uses_resolved_folder(self):
        self.out = self.out / ".." / self.out.name
        self.export()
        with patch.object(system, "show") as shown:
            self.assertTrue(backup.show())
            self.check_shown(shown)

    def test_without_audio(self):
        self.export(audio=False)
        path = self.only()
        self.assertFalse([n for n in zipfile.ZipFile(path).namelist() if n.endswith(".wav")])
        self.empty()
        self.load(path)
        self.assertEqual(backup.last["notes"], 2)
        self.assertFalse(any(s.has_audio(j) for j in s.store.items.values()))

    def test_busy_notes_are_left_out(self):
        s.update(self.jobs[0], state="queued", order=1)
        self.export()
        self.assertEqual((backup.last["notes"], backup.last["left"]), (1, 1))

    def test_cloud_folder_asks_first(self):
        with patch.object(backup.config, "in_cloud", return_value=True):
            self.export()
            self.assertEqual(list(self.out.iterdir()), [])
            self.assertTrue(backup.view()["cloud"])
            token = backup.view()["token"]
            self.assertTrue(backup.dismiss(token))
            self.assertFalse(backup.confirm(token))
            self.export()
            self.assertTrue(backup.confirm(backup.view()["token"]))
            self.finish()
        self.only()

    def test_stopping_leaves_nothing(self):
        def halt(size):
            backup.cancel()
            backup.check()

        with patch.object(backup, "advance", halt):
            self.export()
        self.assertEqual(list(self.out.iterdir()), [])
        self.assertEqual((backup.problem, backup.last), ("", None))
        result = backup.view()["last"]
        self.assertEqual((result["status"], result["remaining"]), ("stopped", 2))

    def test_not_enough_space(self):
        with patch.object(backup.shutil, "disk_usage") as disk:
            disk.return_value.free = 1000
            self.export()
        self.assertEqual(backup.problem, backup.NO_SPACE)
        self.assertEqual(list(self.out.iterdir()), [])

    def rewrite(self, change):
        """zip の中を書き換える。"""
        old, new = self.original, self.out / "changed.zip"
        with zipfile.ZipFile(old) as a, zipfile.ZipFile(new, "w") as b:
            files = {n: a.read(n) for n in a.namelist()}
            index = json.loads(files.pop(backup.INDEX))
            change(files, index)
            for name, data in files.items():
                b.writestr(name, data)
            b.writestr(backup.INDEX, json.dumps(index))
        return new

    def test_damaged_and_hostile_files(self):
        self.export()
        self.original = self.only()
        ids = [j["id"] for j in self.jobs]
        self.empty()

        def other_audio(files, index):
            files[index["notes"][0]["audio"]] = sound(3, 5)

        self.load(self.rewrite(other_audio))
        self.assertEqual((backup.last["notes"], backup.last["left"], backup.last["silent"]), (2, 0, 1))
        self.assertEqual(list(s.store.items), ids)
        self.assertCountEqual([p.name for p in s.store.root.iterdir() if p.is_dir()], ids)
        first = s.store.items[ids[0]]
        self.assertFalse(s.has_audio(first))
        self.assertTrue(s.has_audio(s.store.items[ids[1]]))
        self.assertIn("直した文", note_store.transcript(s.directory(first)))
        self.assertEqual((s.directory(first) / "minutes").read_text(), "決定事項")
        self.empty()
        for bad in ("../../x", "A" * 32, 5, None):
            def rename(files, index, bad=bad):
                index["notes"] = [dict(index["notes"][0], id=bad)]

            self.load(self.rewrite(rename))
            self.assertEqual((backup.last["notes"], backup.last["left"]), (0, 1), bad)
        for field, value in (("created", float("inf")), ("created", "1"), ("finished", None), ("duration", -1), ("note", "none")):
            def spoil(files, index, field=field, value=value):
                index["notes"] = [dict(index["notes"][0], **{field: value})]

            self.load(self.rewrite(spoil))
            self.assertEqual(backup.last["left"], 1, field)
        for data in (b"not a zip", b""):
            wrong = self.out / "wrong.zip"
            wrong.write_bytes(data)
            self.load(wrong)
            self.assertEqual(backup.problem, backup.NO_READ)
        with zipfile.ZipFile(self.out / "wrong.zip", "w") as z:
            z.writestr("a.txt", "a")
        self.load(self.out / "wrong.zip")
        self.assertEqual(backup.problem, backup.NO_READ)

    def test_changed_audio_is_not_archived(self):
        (s.directory(self.jobs[0]) / "source").write_bytes(sound(3, 9))
        self.export()
        self.assertEqual(backup.done, 2 + 2 * sum(j["size"] for j in self.jobs))
        self.assertEqual((backup.last["notes"], backup.last["silent"]), (2, 1))
        with zipfile.ZipFile(self.only()) as z:
            self.assertIsNone(json.loads(z.read(backup.INDEX))["notes"][0]["audio"])
            self.assertNotIn("0001 定例会議/定例会議.wav", z.namelist())

    def test_crc_failure_keeps_text_and_next_note(self):
        self.export()
        path = self.only()
        self.empty()
        with zipfile.ZipFile(path) as z:
            audio = json.loads(z.read(backup.INDEX))["notes"][0]["audio"]
            broken = z.read(audio)
        data = path.read_bytes()
        self.assertIn(broken, data)
        path.write_bytes(data.replace(broken, b"x" + broken[1:], 1))
        self.load(path)
        self.assertEqual((backup.last["notes"], backup.last["silent"], backup.last["left"]), (2, 1, 0))
        self.assertTrue(s.has_audio(s.store.items[self.jobs[1]["id"]]))

    def test_restored_documents_wait_for_regeneration(self):
        self.export()
        self.empty()
        self.load(self.only())
        j = s.store.items[self.jobs[0]["id"]]
        self.assertEqual(exporting.pending(j, self.day), [])
        j["records"]["minutes"]["finished"] += 1
        self.assertEqual(exporting.pending(j, self.day)[0][0], "minutes")

    def test_program_is_not_a_destination(self):
        root = backup.config.APP.parent
        backup.config.APP.mkdir(parents=True)
        for path in (root, backup.config.APP):
            self.export(folder=path)
            self.assertEqual(backup.problem, backup.config.PROGRAM)
            self.assertFalse(list(path.glob("*.zip")))
            with patch.dict(backup.config.values, data_dir=str(path)), self.assertRaises(backup.config.ConfigError):
                backup.config.place("data_dir", "jobs")

    def test_extracted_audio_roundtrip(self):
        for j, name in zip(self.jobs, ("録音.wav", "動画.mp4")):
            folder = s.directory(j)
            audio = folder / ("playback.mp3" if name.endswith(".wav") else "source")
            audio.write_bytes(b"mp3")
            if audio.name == "playback.mp3":
                (folder / "source").unlink()
            s.update(j, name=name, extractedFingerprint=s.audio_files.fingerprint(audio),
                     playbackBytes=3 if name.endswith(".wav") else None)
        self.export()
        self.empty()
        self.load(self.only())
        self.assertEqual(backup.last["silent"], 0)
        for old in self.jobs:
            j = s.store.items[old["id"]]
            self.assertEqual(j["playbackBytes"], old["playbackBytes"])
            self.assertEqual(audio_place.find(j, s.directory(j)).read_bytes(), b"mp3")

    def test_bad_rows_do_not_stop_import(self):
        self.export()
        self.original = self.only()
        self.empty()

        def spoil(files, index):
            a, b = index["notes"]
            index["notes"] = [a, 1, None, dict(a, id="0" * 32, audio=[]), dict(a, id="1" * 32, audio="missing"), b]

        self.load(self.rewrite(spoil))
        result = backup.last
        self.assertEqual((result["notes"], result["silent"], result["left"], result["status"]), (4, 2, 2, "done"))
        self.assertTrue(s.has_audio(s.store.items[self.jobs[1]["id"]]))

    def test_unexpected_failure_is_reported(self):
        with patch.object(backup, "add", side_effect=AttributeError):
            self.export()
        self.assertEqual((backup.problem, backup.last["status"]), (backup.NO_WRITE, "failed"))

    def test_uncommitted_attachment_is_removed(self):
        self.export(False)
        self.empty()
        self.load(self.only())
        j = s.store.items[self.jobs[0]["id"]]
        folder = s.directory(j)
        with patch.object(s, "update", side_effect=OSError), self.assertRaises(OSError):
            s.attach(j, io.BytesIO(sound(3)), len(sound(3)))
        self.assertFalse((folder / "source").exists())
        self.assertFalse(s.receiving.stops)
        (folder / "source").write_bytes(sound(3))
        (folder / "playback.mp3").write_bytes(b"x")
        s.store.items.clear()
        s.init()
        self.assertTrue(s.store.items[j["id"]]["audioDeleted"])
        for name in ("source", "playback.mp3", "sound.part"):
            self.assertFalse((folder / name).exists())

    def test_export_checks_both_reads_without_local_copy(self):
        first = s.directory(self.jobs[0]) / "source"
        size = sum(j["size"] for j in self.jobs)
        copy = s.audio_files.copy_sound
        totals = []

        def change(source, target, *args):
            totals.append(backup.total)
            if target is not None and Path(source.name) == first:
                first.write_bytes(sound(3, 1))
            copy(source, target, *args)

        with patch.object(s, "available", return_value=0), patch.object(s.audio_files, "copy_sound", change):
            self.export()
        self.assertEqual(totals, [2 * size + 2] * 4)
        self.assertEqual((backup.last["silent"], backup.done), (1, 2 * size + 2))
        with zipfile.ZipFile(self.only()) as z:
            rows = json.loads(z.read(backup.INDEX))["notes"]
            self.assertIsNone(rows[0]["audio"])
            self.assertEqual(z.read(rows[1]["audio"]), sound(2, 1))

    def test_view_stats_outside_lock_and_reuses_counts(self):
        path = s.directory(self.jobs[0]) / "source"
        self.jobs[0]["audioAt"] = str(path)
        original, seen = os.stat, []

        def check(file, *args, **kwargs):
            self.assertFalse(s.lock._is_owned() or backup.lock._is_owned())
            if file in (path, str(path)):
                seen.append(file)
            return original(file, *args, **kwargs)

        with patch.object(os, "stat", check):
            size = backup.view()["audioBytes"]
            looked = seen[:]
            self.assertEqual(set(map(str, looked)), {str(path)})
            for kind in ("export", "import"):
                backup.enter(kind, 7, size)
                view = backup.view()
                self.assertEqual((view["notes"], view["audioBytes"]), (7, size))
            self.assertEqual(seen, looked)

    def test_space_is_reserved_during_both_copies(self):
        self.export()
        path = self.only()
        self.empty()
        keep = s.keep_sound
        attempts = []

        def compete(*args):
            with s.lock:
                attempts.append(s.register("other.wav", free)[0])
            return keep(*args)

        free = 3 * backup.note_archive.LIMIT
        s.shutil.disk_usage.return_value.free = s.FREE_FLOOR + free
        with patch.object(s, "keep_sound", compete):
            self.load(path)
            j = s.store.items[self.jobs[0]["id"]]
            s.drop_audio(j)
            self.assertEqual(s.attach(j, io.BytesIO(sound(3)), len(sound(3))), 200)
            self.assertEqual(attempts, [507, 507, 507])
        self.assertEqual(s.available(), free)

    def test_cancel_during_sound_releases_space(self):
        self.export()
        path = self.only()
        self.empty()
        free = s.available()
        with patch.object(backup, "advance", side_effect=backup.Stopped):
            self.load(path)
        self.assertEqual((backup.last["remaining"], s.available(), list(s.store.root.iterdir())), (2, free, []))

    def test_incomplete_import_reports_remaining(self):
        self.export()
        path = self.only()
        bring = backup.bring
        for reason in ("stopped", "failed"):
            self.empty()

            def partial(z, row):
                if s.store.items:
                    if reason == "failed":
                        raise OSError
                    raise backup.Stopped
                return bring(z, row)

            with patch.object(backup, "bring", partial):
                self.load(path)
            result = backup.view()["last"]
            self.assertEqual((result["status"], result["total"], result["notes"], result["remaining"]), (reason, 2, 1, 1))
            self.assertEqual(len(s.store.items), 1)

    def test_old_confirmation_cannot_approve_another_folder(self):
        with patch.object(backup.config, "in_cloud", return_value=True):
            self.export()
            old = backup.view()["token"]
            self.assertTrue(backup.dismiss(old))
            self.export(folder=s.store.root)
            self.assertFalse(backup.confirm(old))
            self.assertFalse(backup.dismiss(old))
            self.assertTrue(backup.dismiss(backup.view()["token"]))
            self.assertFalse(list(s.store.root.glob("*.zip")))

    def test_existing_part_and_racing_zip_survive(self):
        part = self.out / "HereScribe_2026-01-01_1200.zip.part"
        part.write_bytes(b"before")
        another = part.with_suffix("")
        publish = system.publish

        def create_first(src, dst):
            if not another.exists():
                another.write_bytes(b"other")
            publish(src, dst)

        with patch.object(time, "strftime", return_value="HereScribe_2026-01-01_1200"), patch.object(system, "publish", create_first):
            self.export()
        self.assertEqual(part.read_bytes(), b"before")
        self.assertEqual(another.read_bytes(), b"other")
        self.assertTrue(zipfile.is_zipfile(self.out / "HereScribe_2026-01-01_1200 2.zip"))

    def test_unheard_count_is_checked_and_restored(self):
        j = self.jobs[0]
        quality = dict(model=None, missed=0, total=2, unheard=1)
        s.update(j, quality=quality)
        raw = json.loads(backup.note_archive.pack(s.directory(j), s.info(j)))
        for bad in (True, -1, 3, 0.5):
            raw["quality"]["unheard"] = bad
            with self.assertRaises(ValueError):
                backup.note_archive.unpack(json.dumps(raw).encode())
        self.export()
        self.empty()
        self.load(self.only())
        self.assertEqual(s.store.items[j["id"]]["quality"], quality)

    def test_checks_survive_but_candidates_do_not(self):
        j = self.jobs[0]
        folder = s.directory(j)
        doubts = [dict(id=3, place=1, time=1.2, text="抜け")]
        quality = dict(model="m", missed=1, total=2, speakers=False, failed=[])
        (folder / "doubts").write_text(json.dumps(doubts))
        (folder / "redo").write_text("候補")
        s.update(j, quality=quality)
        self.export()
        self.assertEqual(backup.last["pending"], 1)
        path = self.only()
        with zipfile.ZipFile(path) as z:
            raw = json.loads(z.read(json.loads(z.read(backup.INDEX))["notes"][0]["note"]))
            self.assertNotIn("redo", raw)
            for bad in (dict(quality=dict(quality, missed=True)), dict(quality=dict(quality, total=0)),
                        dict(quality=dict(quality, speakers=1)), dict(doubts=[dict(doubts[0], time=float("nan"))]),
                        dict(doubts=[dict(doubts[0], place=100)]), dict(doubts=doubts * 2)):
                with self.assertRaises(ValueError):
                    backup.note_archive.unpack(json.dumps(dict(raw, **bad)).encode())
        self.empty()
        self.load(path)
        self.assertEqual(s.store.items[j["id"]]["quality"], quality)
        self.assertEqual(json.loads((folder / "doubts").read_text()), doubts)
        self.assertFalse((folder / "redo").exists())

    def test_document_names_are_unique(self):
        j = self.jobs[0]
        for i, name in enumerate(("Café", "CAFE\u0301", "Café.", "文字起こし")):
            kind = f"custom-{i:016x}"
            j["records"][kind] = dict(j["records"]["minutes"], name=name)
            (s.directory(j) / kind).write_text(str(i))
        self.export()
        with zipfile.ZipFile(self.only()) as z:
            texts = [z.read(n).decode("utf-8-sig") for n in z.namelist() if n.endswith(".txt")]
            for i in range(4):
                self.assertIn(str(i), texts)
            self.assertIn("0001 定例会議/文字起こし (2).txt", z.namelist())
            self.assertIn("0001 定例会議/Café (3).txt", z.namelist())

    def test_no_note_comparison_when_counting(self):
        class Row(dict):
            def __eq__(self, other):
                raise AssertionError("一覧を比較")

        s.store.items.update({j["id"]: Row(j) for j in self.jobs})
        self.export(False)
        self.assertEqual(backup.last["notes"], 2)

    def test_update_waits(self):
        with patch.object(backup, "phase", "export"):
            self.assertFalse(support.update.idle())

    @unittest.skipUnless(support.sync_playwright, "Playwright が必要")
    def test_screen(self):
        url = support.serve(self)
        with support.sync_playwright() as w, patch.object(system, "show") as shown:
            b = w.chromium.launch(channel="chrome")
            p = b.new_page(locale="ja-JP", viewport=dict(width=375, height=812))
            p.set_default_timeout(20000)
            shot = lambda name: os.environ.get("SHOTS") and (p.wait_for_timeout(500), p.screenshot(path=f"{os.environ['SHOTS']}/{name}.png"))
            support.sign_in(p, url)
            p.click("#menuOpen")
            shot("backup-0-menu")
            p.click("#backupOpen")
            p.wait_for_selector("#backupExport:enabled")
            shot("backup-1")
            with patch.object(system, "pick_folder", return_value=str(self.out)):
                p.click("#backupExport")
                p.wait_for_selector("#backupResult:not([hidden])")
            shot("backup-2-done")
            self.assertIn("ノート 2件", p.inner_text("#backupCount"))
            self.assertNotIn("完了", p.inner_text("#backupDone"))
            self.assertNotIn("未処理", p.inner_text("#backupCount"))
            p.click("#backupShow")
            p.wait_for_timeout(300)
            self.check_shown(shown)
            path = self.only()
            with patch.object(system, "pick_folder", return_value=str(self.out)), patch.object(backup.config, "in_cloud", return_value=True):
                p.click("#backupExport")
                p.wait_for_selector("#deleteBox[open]")
                shot("backup-3-cloud")
                p.click("#cancel")
                p.wait_for_selector("#backupExport:enabled")
                p.wait_for_timeout(300)
            self.assertIsNone(backup.asked)
            self.only()
            with patch.object(backup, "phase", "import"), patch.object(backup, "total", 100), patch.object(backup, "done", 40):
                p.wait_for_selector("#backupProgress:not([hidden])")
                shot("backup-4-progress")
                self.assertEqual(p.inner_text("#backupPercent"), "40%")
            self.empty()
            with patch.object(system, "pick_zip", return_value=str(path)):
                p.click("#backupImport")
                p.locator("#backupDone", has_text="戻したバックアップ").wait_for()
            shot("backup-5-imported")
            for status, word in (("stopped", "中止"), ("failed", "失敗")):
                with patch.object(backup, "last", dict(kind="import", status=status, notes=1, remaining=3)):
                    p.locator("#backupDone", has_text=word).wait_for()
                    self.assertIn("未処理 3件", p.inner_text("#backupCount"))
            p.click("#backupClose")
            p.click("#menuClose")
            p.locator("#list .name").nth(1).wait_for()
            p.locator("#list .name").first.click()
            p.locator("#sections .transport > button:enabled").first.wait_for()
            b.close()


if __name__ == "__main__":
    unittest.main()
