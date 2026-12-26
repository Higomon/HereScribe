"""ダブルクリックで開くアイコン。本物のデスクトップと ~/Applications には触れない。"""

from pathlib import Path
import plistlib
import subprocess
import tempfile
import unittest
from unittest.mock import patch

from . import support
import make_launcher
import system


@unittest.skipIf(system.WINDOWS, "Mac だけ")
class Icon(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.home = Path(tmp.name)
        (self.home / "Desktop").mkdir()
        home = patch.object(Path, "home", lambda: self.home)
        home.start()
        self.addCleanup(home.stop)
        self.command = self.home / "start.command"
        self.icon = self.home / "Desktop" / make_launcher.NAME
        self.app = self.home / "Applications" / f"{make_launcher.NAME}.app"

    def test_put_and_take_away(self):
        self.assertFalse(make_launcher.placed())
        for _ in range(2):  # 2 回目も失敗しない
            make_launcher.place(self.command)
            self.assertTrue(make_launcher.placed())
        self.assertEqual(self.icon.resolve(), self.app.resolve())
        make_launcher.take_away()
        self.assertFalse(make_launcher.placed())
        self.assertTrue(self.app.is_dir())  # 検索で開くほうは残る
        make_launcher.take_away()

    def test_app_stays_and_has_no_window(self):
        """裏に残るので、許可を求める画面に「HereScribe」と出る。作り直しても、同じものなら触らない。"""
        app = make_launcher.make(self.command)
        info = plistlib.loads((app / "Contents/Info.plist").read_bytes())
        self.assertTrue(info["LSUIElement"] and info["OSAAppletStayOpen"])
        self.assertEqual(info["CFBundleName"], make_launcher.NAME)
        self.assertEqual(subprocess.run(["/usr/bin/codesign", "--verify", "--strict", str(app)]).returncode, 0)
        before = app.stat().st_ino
        make_launcher.make(self.command)
        self.assertEqual(app.stat().st_ino, before)
        make_launcher.make(self.home / 'other "folder"' / "start.command")
        self.assertNotEqual(app.stat().st_ino, before)
        self.assertEqual([p.name for p in app.parent.iterdir()], [app.name])

    def test_a_lost_app_comes_back(self):
        make_launcher.place(self.command)
        self.app.rename(self.home / "moved")
        self.assertFalse(make_launcher.placed())
        make_launcher.place(self.command)
        self.assertTrue(make_launcher.placed())

    def test_a_file_of_the_user_is_kept(self):
        self.icon.write_text("mine")
        with self.assertRaises(OSError):
            make_launcher.place(self.command)
        make_launcher.take_away()
        self.assertEqual(self.icon.read_text(), "mine")

    def test_the_picture_is_readable(self):
        make_launcher.place(self.command)
        picture = self.app / "Contents/Resources/applet.icns"
        done = subprocess.run(["/usr/bin/sips", "-g", "pixelWidth", str(picture)], capture_output=True, text=True)
        self.assertIn("512", done.stdout)
