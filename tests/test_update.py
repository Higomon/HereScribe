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

    def test_waits_for_transcription(self):
        jobs.items["1"] = dict(state="running")
        with patch.object(jobs, "busy", lambda j: True):
            self.assertFalse(update.idle())
        jobs.items.clear()
        self.assertTrue(update.idle())


class Switch(unittest.TestCase):
    """入れ替えの本体を、小さな偽のソフトで通す。"""

    def run_switch(self, works):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        root, home = Path(tmp.name, "program"), Path(tmp.name, "home")
        stage = root / ".update"
        for folder in (root / "app", home / "venv", stage / "new/app", home / "venv.new", home / "jobs"):
            folder.mkdir(parents=True)
        (home / "jobs/note").write_text("keep")
        (root / "app/v").write_text("1")
        (root / "old-file").write_text("1")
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

    def test_download_links_point_to_this_version(self):
        """説明書のリンクは、tools/release.py が書き換える。"""
        root = Path(update.__file__).resolve().parents[1]
        for path in (*root.glob("README*.md"), *(root / "docs").glob("*.md")):
            for link in re.findall(r"releases/[^)\"\s]+\.(?:dmg|exe)", path.read_text(encoding="utf-8")):
                self.assertRegex(link, rf"^releases/download/v{update.VERSION}/HereScribe(-Setup)?-{update.VERSION}\.(dmg|exe)$")

    def test_swaps(self):
        self.assertEqual(self.run_switch(True), ("2", "2", False))

    def test_goes_back_when_the_new_one_does_not_start(self):
        self.assertEqual(self.run_switch(False), ("1", "1", True))


if __name__ == "__main__":
    unittest.main()
