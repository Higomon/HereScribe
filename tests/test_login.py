"""ログインしたときの自動起動。本物の登録先には触れない。"""

import os
from pathlib import Path
import plistlib
import tempfile
import time
import unittest
from unittest.mock import patch

from . import support
import config
import login_start
import make_launcher
import server
import system


class Login(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.home = Path(tmp.name)
        name = "HereScribe.lnk" if system.WINDOWS else "herescribe.login.plist"
        self.item = self.home / "登録 한글" / name  # どの言語の Windows でも、表せない文字が入る
        self.item.parent.mkdir()
        support.start(self, system, login_item=lambda label: self.item)
        support.start(self, make_launcher, make=lambda command: None)
        self.addCleanup(login_start.clear)

    def test_off_until_chosen(self):
        self.assertFalse(login_start.enabled())
        for _ in range(2):
            login_start.change(True)
            self.assertTrue(login_start.enabled())
        for _ in range(2):
            login_start.change(False)
            self.assertFalse(login_start.enabled())
        self.assertEqual(list(self.item.parent.iterdir()), [])

    @unittest.skipIf(system.WINDOWS, "Mac だけ")
    def test_agent(self):
        login_start.change(True)
        data = plistlib.loads(self.item.read_bytes())
        self.assertEqual(data["ProgramArguments"], ["/bin/bash", str(login_start.command()), "--login"])
        self.assertTrue(data["RunAtLoad"])
        self.assertNotIn("KeepAlive", data)  # 「終了」を押したら、終わったままにする
        self.item.write_bytes(plistlib.dumps(dict(data, ProgramArguments=["/bin/bash", "/前の場所", "--login"])))
        self.assertFalse(login_start.enabled())
        self.item.write_text("こわれた登録")
        self.assertFalse(login_start.enabled())

    @unittest.skipUnless(system.WINDOWS, "Windows だけ")
    def test_shortcut(self):
        login_start.change(True)
        script = "$i=Get-Item -LiteralPath $env:ITEM;$x=(New-Object -ComObject Shell.Application).NameSpace($i.DirectoryName).ParseName($i.Name).GetLink;$x.Path;$x.Arguments;$x.WorkingDirectory"
        import subprocess
        out = subprocess.run([*system.POWERSHELL, "-Command", script], env=dict(os.environ, ITEM=str(self.item)), capture_output=True, text=True)
        target, arguments, folder = out.stdout.split("\n")[:3]
        self.assertTrue(target.strip().endswith("pythonw.exe"))
        self.assertIn("--login", arguments)
        self.assertIn("server.py", arguments)
        self.assertEqual(Path(folder.strip()).name, config.HOME.name)

    def test_quiet_only_once_and_only_when_fresh(self):
        self.assertFalse(login_start.quiet())
        login_start.MARK.touch()
        self.assertTrue(login_start.quiet())
        self.assertFalse(login_start.quiet())
        login_start.MARK.touch()
        old = time.time() - login_start.FRESH - 1
        os.utime(login_start.MARK, (old, old))
        self.assertFalse(login_start.quiet())

    def open_again(self, shown, ready=True):
        """もう動いているときに、もう一度始める。"""
        if ready:
            server.OPENER.write_text("x")
        else:
            support.start(self, server.time, sleep=lambda s: server.OPENER.write_text("x"))
        self.addCleanup(server.OPENER.unlink, missing_ok=True)
        cwd = os.getcwd()

        def held(file):
            self.addCleanup(file.close)  # Windows では、開いたままのファイルを消せない
            return False

        try:
            with patch.object(system, "hold", held), patch.object(server.sys, "argv", ["server.py", "--background"]):
                server.main()
        finally:
            os.chdir(cwd)

    def test_login_while_running_stays_quiet_but_the_icon_opens(self):
        with patch.object(system, "show") as shown:
            login_start.MARK.touch()
            self.open_again(shown)
            shown.assert_not_called()
            self.open_again(shown)
            shown.assert_called_once()

    def test_icon_during_login_asks_for_the_page(self):
        login_start.MARK.touch()
        with patch.object(system, "show"):
            self.open_again(None, ready=False)
        self.assertFalse(login_start.quiet())  # 先に始めたほうが画面を開く

    @unittest.skipIf(system.WINDOWS, "Mac だけ")
    def test_login_hands_over_to_the_icon(self):
        with patch.object(make_launcher, "start") as started, patch.object(system, "hold") as held:
            with patch.object(server.sys, "argv", ["server.py", "--login"]):
                server.main()
            started.assert_called_once_with(login_start.command())
            held.assert_not_called()
        self.assertTrue(login_start.quiet())

    @unittest.skipUnless(support.sync_playwright, "画面の試験には playwright が要る")
    def test_screen(self):
        url = support.serve(self)
        with support.sync_playwright() as w:
            b = w.chromium.launch(channel="chrome")
            p = b.new_page(locale="ja-JP", viewport=dict(width=int(os.environ.get("WIDE", 375)), height=1000))
            p.set_default_timeout(20000)
            shot = lambda name: os.environ.get("SHOTS") and (p.wait_for_timeout(500), p.screenshot(path=f"{os.environ['SHOTS']}/{name}.png"))
            support.sign_in(p, url)
            p.click("#menuOpen")
            p.wait_for_selector("#loginOn:not(:checked)")
            p.locator("#loginRow").scroll_into_view_if_needed()
            shot("login-1-off")
            inside = "x=>x.getBoundingClientRect().right<=document.querySelector('#iconGroup').getBoundingClientRect().right-10"
            p.click("#loginRow")
            p.wait_for_selector("#loginOn:checked:enabled")
            shot("login-2-on")
            for name in ("loginOn", "iconOn"):
                self.assertTrue(p.locator("#" + name).evaluate(inside), name)
            self.assertTrue(login_start.enabled())
            with patch.object(login_start, "change", side_effect=OSError):
                p.click("#loginRow")
                p.wait_for_selector("#iconProblem:not([hidden])")
                p.wait_for_selector("#loginOn:checked:enabled")
            shot("login-3-problem")
            p.click("#languages [lang=en]")
            shot("login-4-en")
            b.close()


if __name__ == "__main__":
    unittest.main()
