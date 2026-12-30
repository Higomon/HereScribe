"""窓を出さずに動かし、画面から終える。本物のデータには触れない。"""

import http.client
import os
from pathlib import Path
import re
import socket
import subprocess
import sys
import tempfile
import time
import unittest

from . import support
import config
import system


@unittest.skipUnless(support.HAS_FFMPEG, "ffmpeg が必要")
class Quit(unittest.TestCase):
    def test_runs_in_the_background_until_told_to_quit(self):
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp:
            home = Path(tmp)
            (home / "models").mkdir()
            (home / "models/ready").touch()
            with socket.create_server(("127.0.0.1", 0)) as s:
                port = s.getsockname()[1]
            text = (support.ROOT / "app/config.example.toml").read_text(encoding="utf-8")
            (home / "config.toml").write_text(re.sub(r"(?m)^#? ?port *=.*$", "", text) + f"\nport = {port}\n", encoding="utf-8")
            code = (
                "import runpy, sys; sys.path.insert(0, 'app'); import config, system; "
                f"config.FFMPEG = {config.FFMPEG!r}; system.show = lambda x: None; system.TAILSCALE = ('/none',); "
                "import setup_ollama; setup_ollama.wake = lambda: None; "
                "sys.argv = ['server.py', '--background']; runpy.run_path('app/server.py', run_name='__main__')"
            )
            child = subprocess.Popen(
                [sys.executable, "-X", "utf8", "-B", "-c", code], cwd=support.ROOT, env={**os.environ, "HERESCRIBE_HOME": tmp}
            )
            self.addCleanup(child.wait)
            self.addCleanup(child.kill)
            page, until = home / "open.html", time.monotonic() + 120
            while not page.is_file() and time.monotonic() < until and child.poll() is None:
                time.sleep(0.1)
            log = home / "server.log"
            self.assertTrue(page.is_file(), log.read_text(encoding="utf-8") if log.is_file() else "")
            key = re.search(r'/#([a-f0-9]{64})"', page.read_text())[1]

            def call(path, body="{}", **headers):
                conn = http.client.HTTPConnection("127.0.0.1", port, timeout=10)
                self.addCleanup(conn.close)
                conn.request("POST", path, body, {"Origin": f"http://127.0.0.1:{port}", "X-Voice": "1", **headers})
                answer = conn.getresponse()
                answer.read()
                return answer

            self.assertEqual(call("/quit").status, 401)  # 鍵のない人には止められない
            self.assertIsNone(child.poll())
            cookie = call("/session", f'{{"key":"{key}"}}').getheader("Set-Cookie").split(";")[0]
            if support.sync_playwright:  # 本物の画面のボタンで終える
                with support.sync_playwright() as tool:
                    browser = tool.chromium.launch(channel="chrome")
                    p = browser.new_page(locale="ja-JP")
                    p.goto(f"http://127.0.0.1:{port}/#{key}")
                    p.click("#menuOpen")
                    p.click("#quit")
                    p.click("#yes")
                    p.wait_for_selector("#endBox[open]")
                    p.wait_for_timeout(2500)
                    self.assertTrue(p.is_visible("#endTitle"))
                    browser.close()
            else:
                self.assertEqual(call("/quit", "", Cookie=cookie).status, 200)
            self.assertEqual(child.wait(20), 0)
            self.assertFalse(page.exists())
            self.assertIn("終了しました。", log.read_text(encoding="utf-8"))
