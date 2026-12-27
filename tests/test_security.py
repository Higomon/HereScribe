"""入口の検査と、外部へ送る経路が無いことの検査。"""

import http.client
import json
import os
from pathlib import Path
import plistlib
import re
import socket
import subprocess
import tempfile
import threading
import time
import unittest
from unittest.mock import patch
import wave

from . import support
import audio_files
import config
import jobs
import ollama
import server
import setup_ollama
import system

if not system.WINDOWS:
    import ollama_mac

APP = support.ROOT / "app"
SITES = {"myaccount.google.com", "accounts.google.com", "127.0.0.1", "github.com", "ollama.com", "registry.ollama.ai", "huggingface.co", "www.w3.org", "go.dev", "proxy.golang.org", "login.tailscale.com"}


class Entrance(unittest.TestCase):
    def setUp(self):
        support.isolate(self)
        self.url = support.serve(self)
        self.host = self.url.split("//")[1]

    def call(self, method, path, body=None, **headers):
        port = int(self.host.split(":")[1])
        conn = http.client.HTTPConnection("127.0.0.1", port, timeout=5)
        self.addCleanup(conn.close)
        given = {k.replace("_", "-"): v for k, v in headers.items()}
        host = given.pop("Host", self.host)
        conn.putrequest(method, path, skip_host=True)
        conn.putheader("Host", host)
        data = b"" if body is None else json.dumps(body).encode()
        if body is not None:
            conn.putheader("Content-Length", str(len(data)))
        for item in given.items():
            conn.putheader(*item)
        conn.endheaders(data)
        response = conn.getresponse()
        response.read()
        return response

    def cookie(self):
        r = self.call(
            "POST", "/session", {"key": server.entry}, Origin=self.url, X_Voice="1"
        )
        self.assertEqual(r.status, 200)
        value = r.getheader("Set-Cookie")
        self.assertIn("HttpOnly", value)
        self.assertIn("SameSite=Strict", value)
        self.assertNotIn(server.entry, value)
        return value.split(";")[0]

    def test_models_come_from_fixed_revisions(self):
        """同じ名前のまま中身が変わる所からは取らない。変わると、だれも導入できなくなる。"""
        text = (support.ROOT / "app/fetch_models.py").read_text(encoding="utf-8")
        self.assertNotIn("/releases/", text)
        self.assertNotIn("/resolve/main", text)
        for revision in re.findall(r"/resolve/([^/{]+)/", text):
            self.assertRegex(revision, "^[0-9a-f]{40}$")

    def test_listens_only_on_loopback(self):
        text = (APP / "server.py").read_text()
        self.assertEqual(set(re.findall(r"Server\(\(([^,]+),", text)), {'"127.0.0.1"'})
        self.assertNotIn("0.0.0.0", text)

    def test_key_is_required(self):
        self.assertEqual(self.call("GET", "/jobs", X_Voice="1").status, 401)
        for key in ("", "0" * 64, None):
            r = self.call("POST", "/session", {"key": key}, Origin=self.url, X_Voice="1")
            self.assertEqual(r.status, 401)
        cookie = self.cookie()
        self.assertEqual(self.call("GET", "/jobs", X_Voice="1", Cookie=cookie).status, 200)
        wrong = cookie[:-1] + ("0" if cookie[-1] != "0" else "1")
        self.assertEqual(self.call("GET", "/jobs", X_Voice="1", Cookie=wrong).status, 401)

    def test_audio_needs_only_the_cookie(self):
        _, data = jobs.register("a.mp3", 3)
        job = jobs.store.items[data["id"]]
        (jobs.directory(job) / "source").write_bytes(b"abc")
        jobs.update(job, state="done", finished=job["created"])
        url = f"/jobs/{job['id']}/audio"
        self.assertEqual(self.call("GET", url).status, 401)
        cookie = self.cookie()
        self.assertEqual(self.call("GET", url, Cookie=cookie).status, 200)
        self.assertEqual(self.call("GET", url, Cookie=cookie, Range="bytes=1-").status, 206)
        r = self.call("GET", url, Cookie=cookie, Sec_Fetch_Site="cross-site")
        self.assertEqual(r.status, 403)

    def test_other_sites_are_rejected(self):
        ok = dict(X_Voice="1", Cookie=self.cookie())
        self.assertEqual(self.call("GET", "/jobs", **ok).status, 200)
        for bad in (
            dict(Host="example.com"),
            dict(Host="localhost:" + self.host.split(":")[1]),
            dict(Origin="https://example.com"),
            dict(Origin="null"),
            dict(Sec_Fetch_Site="cross-site"),
            dict(Sec_Fetch_Site="same-site"),
        ):
            with self.subTest(bad):
                self.assertEqual(self.call("GET", "/jobs", **ok, **bad).status, 403)
        self.assertEqual(self.call("GET", "/jobs", Cookie=ok["Cookie"]).status, 403)
        body = dict(name="a.wav", size=1)
        self.assertEqual(self.call("POST", "/jobs", body, **ok).status, 403)
        self.assertEqual(self.call("POST", "/jobs", body, Origin=self.url, **ok).status, 201)

    def test_only_the_empty_page_opens_from_elsewhere(self):
        outside = dict(Sec_Fetch_Site="cross-site")
        r = self.call("GET", "/", Sec_Fetch_Dest="document", **outside)
        self.assertEqual(r.status, 200)
        self.assertIn("frame-ancestors 'none'", r.getheader("Content-Security-Policy"))
        self.assertEqual(self.call("GET", "/", Sec_Fetch_Dest="iframe", **outside).status, 403)
        self.assertEqual(self.call("GET", "/app.js", **outside).status, 403)

    def test_malformed_requests(self):
        ok = dict(X_Voice="1", Cookie=self.cookie(), Origin=self.url)
        for body in ([], dict(name="../a.wav", size=1), dict(name="a.wav", size=True)):
            self.assertEqual(self.call("POST", "/jobs", body, **ok).status, 400)
        for cap in (0, True, 9, "8"):
            body = dict(name="a.wav", size=1, maxSpeakers=cap)
            self.assertEqual(self.call("POST", "/jobs", body, **ok).status, 400)
        self.assertEqual(self.call("GET", "/../config.py", **ok).status, 404)
        self.assertEqual(self.call("GET", "/jobs/" + "a" * 32 + "/meta.json", **ok).status, 404)
        self.assertFalse(jobs.store.items)

    def test_idle_connections_cannot_use_up_the_server(self):
        held = []
        self.addCleanup(lambda: [s.close() for s in held])
        port = int(server.ORIGIN.rsplit(":", 1)[1])
        before = threading.active_count()
        for _ in range(server.Server.limit + 60):
            s = socket.create_connection(("127.0.0.1", port), 5)
            s.sendall(b"GET / HT")
            held.append(s)
        time.sleep(0.5)
        self.assertLessEqual(threading.active_count() - before, server.Server.limit)
        self.assertLessEqual(server.Handler.timeout, 10)
        began = time.monotonic()
        self.assertEqual(self.call("GET", "/").status, 200)  # ふさがれていても、画面は開く
        self.assertLess(time.monotonic() - began, 3)

    def test_other_accounts_are_noticed(self):
        self.assertIsInstance(system.alone(), bool)

    def test_disguised_list_is_not_opened_as_audio(self):
        """音声の名前を付けた一覧の形式から、ほかのファイルを読ませない。"""
        if not support.HAS_FFMPEG:
            self.skipTest("FFmpeg が必要")
        with tempfile.TemporaryDirectory() as folder:
            other, fake = Path(folder) / "other.wav", Path(folder) / "fake.mp3"
            with wave.open(str(other), "wb") as w:
                w.setparams((1, 2, 16000, 0, "NONE", ""))
                w.writeframes(bytes(96000))
            self.assertAlmostEqual(audio_files.duration(other), 3, 1)
            for text in ("ffconcat version 1.0\nfile 'other.wav'\n", f"#EXTM3U\n#EXTINF:3,\n{other}\n#EXT-X-ENDLIST\n"):
                fake.write_text(text)
                with self.assertRaises(ValueError):
                    audio_files.duration(fake)
        for file in (support.ROOT / "app").glob("*.py"):
            text = file.read_text(encoding="utf-8")
            if "config.FFMPEG," in text:
                self.assertRegex(text, r"SAFE_INPUT|format_whitelist", file.name)

    def test_opener_is_private(self):
        server.write_opener()
        self.addCleanup(server.OPENER.unlink)
        support.private(self, server.OPENER, 0o600)
        self.assertIn(server.entry, server.OPENER.read_text())


class Outside(unittest.TestCase):
    def test_only_known_addresses_in_code(self):
        for path in APP.rglob("*"):
            if path.suffix in (".py", ".js", ".html", ".css"):
                for host in re.findall(r"(?:https?|wss?)://([\w.-]+)", path.read_text()):
                    self.assertIn(host, SITES, path)

    def test_only_the_installer_downloads(self):
        words = re.compile(r"urllib\.request|import requests|snapshot_download|hf_hub_download|bin/curl|system\.CURL")
        for path in APP.rglob("*.py"):
            if words.search(path.read_text()):
                self.assertIn(path.name, ("system_mac.py", "download.py", "fetch_models.py", "ollama_mac.py", "ollama_windows.py", "setup_ollama.py", "update.py"))
            if "smtplib" in path.read_text():  # メールを送れるのは、完了の通知だけ
                self.assertEqual(path.name, "mail.py")
        self.assertIn("default-src 'self'", server.CSP)
        self.assertNotIn("connect-src", server.CSP)

    def test_no_cloud_ai(self):
        """守秘義務のある人が使う。外部の AI につなぐ名前や部品が入ったら、ここで止める。"""
        names = re.compile(
            r"gemini|generativelanguage|googleapis|vertexai|genai|openai|anthropic|claude\.ai|mistralai|cohere"
            r"|groq|openrouter|azure|bedrock|deepgram|assemblyai|api[_-]?key",
            re.I,
        )
        for folder in (APP,):
            for path in folder.rglob("*"):
                if path.suffix in (".py", ".js", ".html", ".go", ".mod", ".sum"):
                    self.assertIsNone(names.search(path.read_text()), path)
        self.assertIsNone(names.search((support.ROOT / "app/config.example.toml").read_text()))
        lock = (support.ROOT / "uv.lock").read_text()
        for name in re.findall(r'^name = "(.+)"', lock, re.M):
            self.assertIsNone(names.search(name), name)
        self.assertEqual(ollama.HOST, "127.0.0.1")

    def test_desktop_and_documents_in_icloud(self):
        home = Path.home()
        with tempfile.TemporaryDirectory() as cloud, patch.object(config, "ICLOUD", Path(cloud)):
            self.assertFalse(config.in_cloud(home / "Documents/x"))
            (Path(cloud) / "Documents").mkdir()
            self.assertTrue(config.in_cloud(home / "Documents/x"))
            self.assertFalse(config.in_cloud(home / "Downloads/x"))

    def test_synced_folders_are_refused(self):
        home = Path.home()
        for path in (
            home / "Dropbox/x",
            home / "Library/CloudStorage/OneDrive-Example/x",
            home / "Library/Mobile Documents/com~apple~CloudDocs/x",
        ):
            with self.assertRaises(config.ConfigError):
                config.check_private(path)
        config.check_private(home / "Library/Application Support/HereScribe/jobs")


class Ollama(unittest.TestCase):
    def test_cloud_models_are_hidden(self):
        tags = [
            dict(name="gemma4:e4b", size=1),
            dict(name="big:cloud", size=1),
            dict(name="big:120b-cloud", size=1),
            dict(name="alias", size=1, remote_host="https://ollama.com"),
            dict(name="alias2", size=1, remote_model="big"),
            dict(name="nomic-embed-text", size=1),
        ]
        with patch.object(ollama, "call", return_value=dict(models=tags)):
            self.assertEqual([m["name"] for m in ollama.models()], ["gemma4:e4b"])

    def test_cloud_models_are_refused_before_sending(self):
        with patch.object(ollama, "call") as call:
            with self.assertRaises(ollama.OllamaError):
                ollama.ensure_local("big:cloud")
            call.assert_not_called()
            call.return_value = dict(remote_host="https://ollama.com")
            with self.assertRaises(ollama.OllamaError):
                ollama.ensure_local("alias")
            call.return_value = {}
            ollama.ensure_local("gemma4:e4b")

    def test_environment_cannot_redirect(self):
        env = dict(OLLAMA_HOST="http://192.0.2.1:1", HTTP_PROXY="http://192.0.2.1:1")
        with patch.dict(os.environ, env), patch.object(
            ollama.http.client, "HTTPConnection"
        ) as made:
            made.return_value.request.side_effect = OSError
            self.assertEqual(ollama.models(), [])
        self.assertEqual(made.call_args.args, ("127.0.0.1", config.values["ollama_port"]))

    @unittest.skipIf(support.system.WINDOWS, "Mac だけ")
    def test_installer_choice_becomes_the_default(self):
        gib = 1024**3
        for size, name in ((8, None), (16, "gemma4:e4b-nvfp4"), (24, "gemma4:e4b-nvfp4"), (32, "gemma4:31b-nvfp4")):
            self.assertEqual(setup_ollama.choose(size * gib), name)
        self.assertEqual(setup_ollama.choose(64 * gib), "gemma4:31b-nvfp4")
        self.assertLessEqual(set(setup_ollama.SIZES), set(ollama.RECOMMENDED))

    @unittest.skipIf(support.system.WINDOWS, "Mac だけ")
    def test_ollama_keeps_nothing_on_disk(self):
        """ノートを消しても、AI に渡した内容が Ollama のディスクに残らないようにする。"""
        with tempfile.TemporaryDirectory() as home, patch.object(ollama_mac.Path, "home", return_value=Path(home)):
            (Path(home) / "Library").mkdir()
            with (
                patch.object(ollama_mac.subprocess, "run") as run,
                patch.object(ollama_mac, "running", return_value=False),
                patch.object(ollama_mac.time, "sleep"),
            ):
                ollama_mac.stop_disk_cache()
            saved = plistlib.loads((Path(home) / f"Library/LaunchAgents/{ollama_mac.AGENT}.plist").read_bytes())
        self.assertTrue(saved["RunAtLoad"])
        script = saved["ProgramArguments"][-1]
        self.assertIn("setenv OLLAMA_KV_CACHE_DISK_SIZE 0", script)
        self.assertIn(f"127.0.0.1:{config.values['ollama_port']}/", script)
        self.assertEqual(subprocess.run(["/bin/sh", "-n", "-c", script]).returncode, 0)
        self.assertIn("bootstrap", run.call_args.args[0])

    @unittest.skipIf(support.system.WINDOWS, "Mac だけ")
    def test_reads_the_setting_of_the_running_ollama(self):
        for shown, result in (("OLLAMA_KV_CACHE_DISK_SIZE=0", True), ("HOME=/x", False)):
            answers = [
                subprocess.CompletedProcess([], 0, "12\n34\n"),
                subprocess.CompletedProcess([], 0, f"/A/ollama serve {shown}\n/A/ollama runner --port 1\n"),
            ]
            with patch.object(ollama_mac.subprocess, "run", side_effect=answers):
                self.assertEqual(ollama_mac.keeps_nothing(), result)

    def test_default_fits_in_memory(self):
        name = ollama.RECOMMENDED[0]
        small = ollama.RECOMMENDED[-1]
        with patch.object(ollama, "memory", return_value=100):
            self.assertEqual(ollama.default([dict(name=name, size=50)]), name)
            both = [dict(name=name, size=90), dict(name=small, size=50)]
            self.assertEqual(ollama.default(both), small)
            self.assertIsNone(ollama.default([dict(name="other", size=1)]))
        with patch.dict(config.values, corrector="none"):
            self.assertIsNone(ollama.default([dict(name=name, size=1)]))


if __name__ == "__main__":
    unittest.main()
