"""更新。署名、古い版への戻し、zip の中身、入れ替えと差し戻し。本物の配布元にはつながない。"""

import json
import os
from pathlib import Path
import re
import sys
import tempfile
import time
import unittest
from unittest.mock import patch
import zipfile

from . import support
import config
import jobs
import signature
import switch
import update

SECRET = bytes(range(32))


class Update(unittest.TestCase):
    def setUp(self):
        support.isolate(self)
        support.start(self, update, KEY=signature.public(SECRET), FEED="http://127.0.0.1:1/")
        self.about = dict(version="9.0.0", file="a.zip", size=10, sha256="0" * 64, notes={})
        self.secret, self.spoil = SECRET, False
        support.start(self, update, fetch=self.fetch)

    def fetch(self, name, path, limit):
        body = json.dumps(self.about).encode()
        if name == "update.json":
            path.write_bytes(body.replace(b"9.0.0", b"9.0.1") if self.spoil else body)
        elif name == "update.sig":
            path.write_text(signature.sign(self.secret, body).hex())
        else:
            raise OSError

    def test_new_version_is_told_once(self):
        update.check()
        self.assertEqual(update.line()["version"], "9.0.0")
        update.skip()
        self.assertIsNone(update.line())  # 閉じたら、同じ版では出さない
        self.about["version"] = "9.1.0"
        update.check()
        self.assertEqual(update.line()["version"], "9.1.0")

    def test_same_or_older_version_is_not_offered(self):
        for version in (update.VERSION, "0.0.1"):
            self.about["version"] = version
            update.check(True)
            self.assertIsNone(update.line())
            self.assertFalse(update.install(self.fail))

    def test_changed_or_foreign_manifest_is_refused(self):
        self.spoil = True
        update.check()
        self.assertEqual((update.line(), update.problem), (None, update.UNTRUSTED))
        self.spoil, self.secret = False, bytes(32)
        update.check()
        self.assertEqual((update.line(), update.problem), (None, update.UNTRUSTED))

    def test_odd_values_are_refused(self):
        for bad in (dict(version="9.0"), dict(file="../a.zip"), dict(sha256="x"), dict(size=update.LARGEST + 1), dict(notes=[])):
            good = dict(self.about)
            self.about.update(bad)
            with self.assertRaises(update.Untrusted):
                update.read_manifest()
            self.about = good

    def test_offline_is_silent_unless_asked(self):
        with patch.object(update, "fetch", side_effect=OSError):
            update.check()
            self.assertEqual(update.problem, "")
            update.check(True)
            self.assertEqual(update.problem, update.UNREACHED)

    def test_archive_cannot_write_outside(self):
        with tempfile.TemporaryDirectory() as tmp:
            for name, link in (("../out.txt", False), ("/out.txt", False), ("app/link", True)):
                archive = Path(tmp, "a.zip")
                with zipfile.ZipFile(archive, "w") as z:
                    info = zipfile.ZipInfo(name)
                    info.external_attr = (0o120777 if link else 0o100644) << 16
                    z.writestr(info, "x")
                with self.assertRaises(update.Untrusted):
                    update.unpack(archive, Path(tmp, "new" + str(len(name)) + str(link)))
                self.assertFalse(Path(tmp, "out.txt").exists())

    def test_wrong_download_changes_nothing(self):
        with tempfile.TemporaryDirectory() as tmp:
            app = Path(tmp, "app")
            app.mkdir()
            update.check()

            def fetch(name, path, limit):
                path.write_bytes(b"other") if name == "a.zip" else self.fetch(name, path, limit)

            with patch.object(config, "APP", app), patch.object(config, "in_cloud", lambda p: False), patch.object(update, "fetch", fetch):
                self.assertTrue(update.install(self.fail))
                until = time.monotonic() + 10
                while update.phase and time.monotonic() < until:
                    time.sleep(0.02)
            self.assertEqual(update.problem, update.UNTRUSTED)
            self.assertEqual(list(Path(tmp).iterdir()), [app])

    def test_start_and_install_clean_only_unused_stages(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            app = root / "app"
            app.mkdir()
            old, active, mine = (root / name for name in (".update", ".update-live", ".update-mine"))
            for folder in (old, active, mine):
                folder.mkdir()
            (old / "program.zip").touch()
            (active / "switch.pid").write_text(str(os.getpid()))
            (mine / "notes.txt").touch()
            with patch.object(config, "APP", app), patch.object(config, "in_cloud", return_value=False):
                with patch.object(update.threading, "Thread"):
                    update.begin()
                self.assertFalse(old.exists())
                self.assertTrue(active.exists())
                (active / "switch.pid").write_text("99999999")
                update.check()
                with patch.object(update.switch, "alive", return_value=False):
                    self.assertTrue(update.install(self.fail))
                    until = time.monotonic() + 10
                    while update.phase and time.monotonic() < until:
                        time.sleep(0.02)
                self.assertFalse(active.exists())
                self.assertTrue((mine / "notes.txt").exists())

    def test_legacy_switch_keeps_its_stage_during_trial(self):
        with tempfile.TemporaryDirectory() as tmp, patch.object(config, "APP", Path(tmp, "app")):
            stage = Path(tmp, ".update")
            stage.mkdir()
            (stage / "plan.json").touch()
            with patch.object(update, "TRIAL", Path(tmp, "switching")):
                update.TRIAL.touch()
                update.clean_stages()
                self.assertTrue(stage.is_dir())
                update.TRIAL.unlink()
                update.clean_stages()
                self.assertFalse(stage.exists())

    def test_switch_waits_after_each_note_save(self):
        with patch.object(time, "monotonic", return_value=20) as clock:
            for second in (20, 23):
                clock.return_value = second
                with jobs.gate.writing(edit=True):
                    self.assertFalse(update.idle())
                clock.return_value += 2
                self.assertFalse(update.idle())
            clock.return_value += 3
            self.assertTrue(update.idle())

    def test_switch_waits_for_sound_and_blocks_new_writes(self):
        jobs.receiving.stops["note"] = object()
        self.assertFalse(update.idle())
        jobs.receiving.stops.clear()
        with jobs.gate.writing() as accepted:
            self.assertTrue(accepted)
            self.assertFalse(update.idle())
        self.assertTrue(update.idle())
        with patch.object(jobs.gate, "closed", True), jobs.gate.writing() as accepted:
            self.assertFalse(accepted)
            self.assertEqual(jobs.register("a.wav", 1)[0], 409)

    def test_waits_for_transcription(self):
        jobs.store.items["1"] = dict(state="running")
        with patch.object(jobs, "busy", lambda j: True):
            self.assertFalse(update.idle())
        jobs.store.items.clear()
        self.assertTrue(update.idle())


class Switch(unittest.TestCase):
    """入れ替えの本体を、小さな偽のソフトで通す。"""

    def run_switch(self, works):
        tmp = tempfile.TemporaryDirectory()

        def remove():
            # Windows では、起動した偽のソフトが終わりきるまで、作業場所のフォルダを消せない。
            until = time.monotonic() + 10
            while True:
                try:
                    return tmp.cleanup()
                except PermissionError:
                    if time.monotonic() > until:
                        raise
                    time.sleep(0.1)

        self.addCleanup(remove)
        root, home = Path(tmp.name, "program"), Path(tmp.name, "home")
        stage = root / ".update"
        for folder in (root / "app", home / "venv", stage / "new/app", home / "venv.new", home / "jobs"):
            folder.mkdir(parents=True)
        (home / "jobs/note").write_text("keep")
        (root / "app/v").write_text("1")
        (root / "old-file").write_text("1")
        (root / switch.DISTRIBUTION).write_text(json.dumps(["app/v", "old-file"]))
        (stage / "new" / switch.DISTRIBUTION).write_text(json.dumps(["app/v"]))
        (stage / "new/app/v").write_text("2")
        (home / "venv/v").write_text("1")
        (home / "venv.new/v").write_text("2")
        code = (
            "import json,sys;from pathlib import Path;r,h=map(Path,sys.argv[1:]);v=(r/'app/v').read_text();"
            + ("" if works else "v=='2' and sys.exit(1);")
            + "(h/'running').write_text(json.dumps(dict(version=v,pid=0)))"
        )
        plan = dict(pid=2**22 + 1, root=str(root), stage=str(stage), home=str(home), version="2", pause=0)
        plan["start"] = [sys.executable, "-c", code, str(root), str(home)]
        self.addCleanup(os.chdir, os.getcwd())
        os.chdir(root)  # アイコンから開くと、入れ替えるフォルダの中で始まる
        with patch.object(switch, "START", 20 if works else 2):
            switch.main(plan)
        self.assertTrue(home.samefile(os.getcwd()))
        until = time.monotonic() + 10
        while not (home / "running").exists() and time.monotonic() < until:
            time.sleep(0.05)
        self.assertEqual((home / "jobs/note").read_text(), "keep")
        self.assertFalse(stage.exists() or (home / "venv.old").exists() or (home / "venv.new").exists())
        self.assertEqual((root / "old-file").exists(), not works)  # 新しい版にないものは残さず、戻すときは戻す
        return (root / "app/v").read_text(), (home / "venv/v").read_text(), (home / "update-failed").exists()

    def test_documents_name_the_version_only_in_download_links(self):
        """版は落とすファイルの名前にだけ入れ、リンクは release.py が書き換える。手で直す所を作らない。"""
        root = Path(update.__file__).resolve().parents[1]
        link = re.compile(r"releases/download/v([\d.]+)/HereScribe-(Mac|Windows)-([\d.]+\d)\.(dmg|exe)")
        found = set()
        for path in (*root.glob("README*.md"), *(root / "docs").glob("*.md"), root / "AGENTS.md"):
            text = path.read_text(encoding="utf-8")
            found |= set(link.findall(text))
            rest = link.sub("", text)
            self.assertNotIn(update.VERSION, rest, path.name)
            self.assertIsNone(re.search(r"HereScribe[\w.-]*\.(?:dmg|exe)", rest), path.name)
        self.assertEqual(found, {(update.VERSION, "Mac", update.VERSION, "dmg"), (update.VERSION, "Windows", update.VERSION, "exe")})

    def test_release_lists_every_program_file(self):
        from tools import release

        with tempfile.TemporaryDirectory() as tmp:
            folder = Path(tmp)
            release.pack(folder / "release.zip")
            with zipfile.ZipFile(folder / "release.zip") as z:
                listing = json.loads(z.read(switch.DISTRIBUTION.as_posix()))
                self.assertEqual(set(listing) | {switch.DISTRIBUTION.as_posix()}, set(z.namelist()))
                self.assertIn("app/server.py", listing)
                self.assertEqual(set(release.FILES), set(switch.LEGACY))

    def test_only_distributed_files_are_swapped(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            stage = root / ".update"
            (stage / "new/app").mkdir(parents=True)
            (root / "app").mkdir()
            (root / switch.DISTRIBUTION).write_text(json.dumps(["app/retired"]))
            for name in ("mine.zip", "app/mine.txt", "app/retired"):
                (root / name).write_text(name)
            (stage / "new/app/code").write_text("new")
            (stage / "new" / switch.DISTRIBUTION).write_text(json.dumps(["app/code"]))
            (stage / "new/app/mine.txt").write_text("配布外")
            moves = switch.Moves()
            switch.swap(dict(root=root, home=root, stage=stage), moves)
            self.assertFalse((root / "app/retired").exists())
            for name in ("mine.zip", "app/mine.txt"):
                self.assertEqual((root / name).read_text(), name)
            moves.undo()
            self.assertTrue((root / "app/retired").is_file())

    def test_swaps(self):
        self.assertEqual(self.run_switch(True), ("2", "2", False))

    def test_goes_back_when_the_new_one_does_not_start(self):
        self.assertEqual(self.run_switch(False), ("1", "1", True))


if __name__ == "__main__":
    unittest.main()
