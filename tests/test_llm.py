"""LLM の候補と、取り寄せ。通信は、見せかけの Ollama だけ。"""

from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
from pathlib import Path
import tempfile
import threading
import time
import unittest
from unittest.mock import patch
from urllib.parse import urlsplit

from . import support
from .test_screen import SETTINGS, STATIC, URL
import config
import llm
import ollama
import system

GB = 10**9


class Fake(BaseHTTPRequestHandler):
    """install 済みの一覧と、pull の知らせを返す。"""

    def log_message(self, *args):
        pass

    def do_GET(self):
        body = dict(models=[dict(name=n, size=GB) for n in self.server.have], version="1")
        self.answer([body])

    def do_POST(self):
        body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        if self.path == "/api/show":
            return self.answer([{}])
        self.server.asked.append(body["model"])
        lines = self.server.script.pop(0)
        if lines[-1].get("status") == "success":
            self.server.have.append(body["model"])
        self.answer(lines)

    def answer(self, lines):
        self.send_response(200)
        self.end_headers()
        for line in lines:
            self.server.gate.wait(5)
            self.wfile.write(json.dumps(line).encode() + b"\n")
            self.wfile.flush()


def step(done, total=10 * GB, digest="a"):
    return dict(status="pulling model", digest=digest, total=total, completed=done)


class Base(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        home = Path(tmp.name)
        support.start(self, llm, LIST=home / "llm.txt", current=None, problem="")
        support.start(self, ollama, STORE=home / "llm.json", memory=lambda: 64 * GB)
        support.start(self, llm.time, sleep=lambda s: None)
        support.start(self, llm.setup_ollama, install=lambda: None, start=lambda app: None, stop_disk_cache=lambda: None)  # 本物には触れない
        disk = patch.object(llm.shutil, "disk_usage")
        self.disk = disk.start()
        self.disk.return_value.free = 100 * GB
        self.addCleanup(disk.stop)
        self.http = ThreadingHTTPServer(("127.0.0.1", 0), Fake)
        self.http.daemon_threads = True
        self.http.have, self.http.asked, self.http.script = ["old:1"], [], []
        self.http.gate = threading.Event()
        self.http.gate.set()
        threading.Thread(target=self.http.serve_forever, daemon=True).start()
        self.addCleanup(self.http.server_close)
        self.addCleanup(self.http.shutdown)
        values = patch.dict(config.values, ollama_port=self.http.server_port)
        values.start()
        self.addCleanup(values.stop)

    def wait(self):
        until = time.monotonic() + 5
        while llm.current and time.monotonic() < until:
            threading.Event().wait(0.01)
        self.assertIsNone(llm.current)


class Choices(Base):
    def test_list_is_plain_text_that_anyone_can_edit(self):
        self.assertEqual(llm.entries()[0][0], ollama.RECOMMENDED[0])
        llm.LIST.write_text("# メモ\nmine:7b  # 私用\n\nbad name\nx:cloud\nmine:7b\nother\n")
        self.assertEqual(llm.entries(), [("mine:7b", "私用"), ("other:latest", "")])
        llm.add("ollama run https://ollama.com/library/new:3b")
        llm.remove("other:latest")
        self.assertEqual([n for n, _ in llm.entries()], ["mine:7b", "new:3b"])
        self.assertIn("# メモ", llm.LIST.read_text())
        llm.restore()
        self.assertEqual(llm.entries(), list(llm.STANDARD))

    def test_first_edit_keeps_the_standard_list(self):
        llm.add("new:3b")
        self.assertEqual(len(llm.entries()), len(llm.STANDARD) + 1)

    def test_names_that_send_data_outside_are_refused(self):
        for name in ("", None, "x:cloud", "gpt-cloud", "http://192.0.2.1/x", "a b", "-x"):
            with self.assertRaises(ValueError):
                llm.add(name)

    def test_installed_model_is_used_at_once(self):
        self.assertTrue(llm.use("old:1"))
        self.assertEqual((ollama.default(), self.http.asked), ("old:1", []))


class Fetching(Base):
    def test_missing_model_is_fetched_and_then_used(self):
        self.http.script = [[step(5 * GB), step(10 * GB), dict(status="success")]]
        self.http.gate.clear()
        with patch.object(ollama, "models", return_value=[]):
            self.assertTrue(llm.use("new:1"))
        self.assertEqual(ollama.saved()["pending"], "new:1")
        self.assertIsNone(ollama.default([dict(name="old:1", size=1)]))
        self.http.gate.set()
        self.wait()
        self.assertEqual((ollama.default(), llm.problem), ("new:1", ""))
        self.assertEqual(ollama.saved()["pending"], "")

    def test_broken_connection_is_resumed(self):
        self.http.script = [[step(2 * GB)], [step(6 * GB)], [step(10 * GB), dict(status="success")]]
        llm.use("new:1")
        self.wait()
        self.assertEqual((len(self.http.asked), ollama.default()), (3, "new:1"))

    def test_unfinished_download_continues_after_restart(self):
        self.http.script = [[dict(status="success")]]
        ollama.save(choice="", pending="new:1")
        llm.resume()
        self.wait()
        self.assertEqual(ollama.default(), "new:1")

    def test_reasons_to_stop(self):
        ollama.save(choice="old:1")
        for script, free, reason in (
            ([dict(error="pull model manifest: file does not exist")], 100, llm.UNKNOWN),
            ([step(1, 60 * GB)], 100, llm.TOO_BIG),
            ([step(1)], 12, llm.NO_ROOM),
        ):
            self.disk.return_value.free = free * GB
            self.http.script = [script]
            llm.use("new:1")
            self.wait()
            self.assertEqual((llm.problem, ollama.default()), (reason, "old:1"))
        self.http.script = [[dict(status="x")]] * llm.TRIES
        llm.use("new:1")
        self.wait()
        self.assertEqual(llm.problem, system.LOST)

    def test_known_model_too_big_for_this_mac_is_not_fetched(self):
        with patch.object(ollama, "memory", return_value=16 * GB):
            self.assertFalse(llm.use(max(llm.SIZES, key=llm.SIZES.get)))
        self.assertEqual((llm.problem, self.http.asked), (llm.TOO_BIG, []))

    def test_cancel_keeps_the_current_model(self):
        self.http.gate.clear()
        self.http.script = [[step(1), dict(status="success")]]
        with patch.object(ollama, "models", return_value=[]):
            llm.use("new:1")
        llm.cancel()
        self.http.gate.set()
        self.assertIsNone(llm.progress())
        self.assertEqual(ollama.saved()["pending"], "")

    def test_choosing_another_model_meanwhile_wins(self):
        self.http.script = [[step(1), dict(status="success")]]
        self.http.gate.clear()
        with patch.object(ollama, "models", return_value=[dict(name="old:1", size=1)]):
            llm.use("new:1")
            llm.use("old:1")
        self.http.gate.set()
        self.wait()
        self.assertEqual(ollama.default(), "old:1")

    def test_time_left(self):
        d = llm.Download("new:1")
        now = [100.0]
        with patch.object(llm.time, "monotonic", lambda: now[0]):
            d.take(step(0))
            self.assertIsNone(d.eta())
            for i in range(1, 11):
                now[0] += 1
                d.take(step(i * GB // 10))
            self.assertAlmostEqual(d.eta() - time.time(), 90, delta=1)  # 毎秒 0.1 GB、残り 9 GB
            self.assertEqual(d.view()["percent"], 10)
            d.take(step(10 * GB))
            d.take(dict(status="writing manifest"))
        self.assertEqual((d.phase, d.eta()), ("finish", None))


@unittest.skipUnless(support.sync_playwright, "Playwright と Chrome が必要")
class Screen(unittest.TestCase):
    def setUp(self):
        tool = support.sync_playwright().start()
        self.addCleanup(tool.stop)
        browser = tool.chromium.launch(channel="chrome")
        self.addCleanup(browser.close)
        self.page = browser.new_page(locale="ja-JP", viewport=dict(width=1000, height=900))
        self.page.set_default_timeout(20000)
        self.errors, self.sent = [], []
        self.page.on("pageerror", lambda e: self.errors.append(str(e)))
        self.download, self.current, self.have = None, "m1:a", ["m1:a", "m2:b"]
        self.page.route("**/*", self.answer)
        self.page.goto(URL)
        self.page.wait_for_selector("#availability.free")

    def tearDown(self):
        self.assertFalse(self.errors)

    def answer(self, route):
        req = route.request
        path = urlsplit(req.url).path
        if path == "/" or path.endswith((".css", ".js")):
            return route.fulfill(path=STATIC / (path[1:] or "index.html"))
        if path == "/llm" and req.method == "POST":
            data = req.post_data_json
            self.sent.append(data)
            if data.get("name") == "bad":
                return route.fulfill(status=400, json={})
            if data["action"] == "use" and data["name"] in self.have:
                self.current = data["name"]
            elif data["action"] == "use":
                self.download = dict(name=data["name"], phase="download", done=8 * GB, total=20 * GB)
                self.download.update(percent=40, eta=time.time() + 600)
            return route.fulfill(json={})
        if path == "/llm":
            names = dict.fromkeys([*self.have, "new:31b"])
            rows = [
                dict(name=n, note="", listed=True, installed=n in self.have, size=GB, big=False)
                for n in names
            ]
            return route.fulfill(
                json=dict(models=rows, current=self.current, download=self.download, problem="", machine=dict(chip="Apple M9", memory=16 * 2**30, free=50e9), edited=True)
            )
        if path == "/jobs":
            more = [] if "new:31b" in self.have else ["new:31b"]
            chosen = dict(SETTINGS, models=self.have, defaultModel=self.current, more=more)
            usage = dict(running=0, waiting=0, longest=86400)
            return route.fulfill(
                json=dict(items=[], settings=chosen, usage=usage, download=self.download)
            )
        return route.fulfill(json={})

    def test_choosing_a_missing_model_downloads_it_with_progress(self):
        p = self.page
        p.locator("#pick").set_input_files(dict(name="a.wav", mimeType="audio/wav", buffer=b"x"))
        p.select_option("#corrector", "new:31b")
        p.wait_for_selector("#llmProgress:not([hidden])")
        self.assertEqual(self.sent, [dict(action="use", name="new:31b")])
        self.assertEqual(p.input_value("#corrector"), "m1:a")
        self.assertEqual((p.inner_text("#llmPercent"), p.get_attribute("#llmBar", "value")), ("40%", "40"))
        self.assertRegex(p.inner_text("#llmLeft"), r"8\.0 / 20\.0 GB ・ 残り約10分 ・ .*終了予定")
        p.click("#llmClose")
        self.assertTrue(p.is_visible("#llmLine"))
        self.assertIn("40%", p.inner_text("#llmLine"))
        self.have.append("new:31b")
        self.current, self.download = "new:31b", None
        p.wait_for_function("document.getElementById('corrector').value==='new:31b'")
        self.assertTrue(p.is_hidden("#llmLine"))

    def test_choice_replaces_the_one_remembered_by_the_browser(self):
        p = self.page
        p.evaluate("localStorage.setItem(correctorKey,'m1:a')")
        p.click("#menuOpen")
        p.click("#llmOpen")
        p.click("#llmList button[aria-label='m2:b 使う']")
        p.wait_for_function("document.getElementById('corrector').value==='m2:b'")

    def test_list_is_edited_on_the_screen(self):
        p = self.page
        p.click("#menuOpen")
        p.click("#llmOpen")
        p.wait_for_function("document.querySelector('#llmMachine').textContent")
        self.assertEqual(p.inner_text("#llmMachine"), "このMac：Apple M9 ・ メモリ 16 GB ・ 空き 50 GB")
        p.click("#llmEditOpen")
        p.fill("#llmName", "bad")
        p.click("#llmAdd")
        p.wait_for_selector("#llmAddError:not([hidden])")
        p.fill("#llmName", "mine:7b")
        p.press("#llmName", "Enter")
        p.wait_for_function("document.getElementById('llmName').value===''")
        p.click("#llmCandidates button[aria-label='new:31b 候補から外す']")
        p.click("#llmEdit")
        p.click("#llmRestore")
        p.wait_for_timeout(100)
        self.assertEqual([d["action"] for d in self.sent], ["add", "add", "remove", "edit", "restore"])

    def test_header_fits(self):
        for width in (1000, 700, 560, 375):
            self.page.set_viewport_size(dict(width=width, height=800))
            self.assertLessEqual(self.page.evaluate("document.documentElement.scrollWidth"), width)


if __name__ == "__main__":
    unittest.main()
