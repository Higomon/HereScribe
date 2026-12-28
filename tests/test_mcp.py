"""AI エージェントの入口（MCP）。本物の受付を動かし、認識だけを偽物にする。"""

import json
from pathlib import Path
import subprocess
import sys
import time
import unittest
from unittest.mock import patch
import wave

from . import support
import agent_documents
import agent_recordings
import connect
import jobs
import mcp

SECRET = "これは会議の本文です"


class LocalSave(unittest.TestCase):
    def test_refuses_cloud_before_writing(self):
        root = support.isolate(self)
        with patch.object(agent_documents.local.__globals__["config"], "in_cloud", return_value=True), patch.object(agent_documents, "find") as find:
            with self.assertRaises(mcp.Failed):
                agent_documents.save("", "note", str(root))
            find.assert_not_called()
        self.assertFalse(list(root.iterdir()))


class Agent(unittest.TestCase):
    def setUp(self):
        self.root = support.isolate(self)
        url = support.serve(self)
        support.start(self, connect, HOST=url.removeprefix("http://"))
        name = support.server.Handler.cookie_name
        cookie = name(type("Local", (), dict(away=lambda s: False))())
        support.start(self, connect, enter=lambda: f"{cookie}={support.server.session}")
        support.start(self, support.server.ollama, default=lambda *a: support.MODEL)
        self.out = self.root / "out"
        self.out.mkdir()
        self.audio = self.out / "患者A.wav"
        with wave.open(str(self.audio), "wb") as w:
            w.setnchannels(1), w.setsampwidth(2), w.setframerate(16000)
            w.writeframes(b"\0\0" * 16000)

    def use(self, name, /, **arguments):
        message = dict(jsonrpc="2.0", id=7, method="tools/call", params=dict(name=name, arguments=arguments))
        result = mcp.answer(message)["result"]
        self.said = result["content"][0]["text"]
        self.assertNotIn(SECRET, self.said)
        return result["isError"], json.loads(self.said)

    def finish(self, key):
        j = jobs.store.items[key]
        (jobs.directory(j) / "result").write_text(f"[0:00:00]\n{SECRET}\n\n―――\n元の録音（0:00:01）\n")
        jobs.update(j, state="done", finished=time.time())

    @unittest.skipUnless(support.HAS_FFMPEG, "ffmpeg が必要")
    def test_from_recording_to_files(self):
        failed, made = self.use("transcribe", path=str(self.audio), terms=[dict(correct="議事録")])
        self.assertFalse(failed, made)
        self.assertEqual((made["state"], made["ai_correction"]), ("queued", True))
        self.assertNotIn("患者", self.said)
        key = made["id"]
        # 頼み直しても増えない。
        self.assertEqual(self.use("transcribe", path=str(self.audio))[1]["id"], key)
        for other in (dict(language="en"), dict(max_speakers=2), dict(terms=[dict(correct="別")])):  # 条件が違えば、別の依頼
            made = self.use("transcribe", path=str(self.audio), **other)[1]
            self.assertNotEqual(made["id"], key)
            jobs.operate(jobs.store.items[made["id"]], "delete")
        self.assertTrue(self.use("save", id=key, folder=str(self.out))[0])
        self.finish(key)
        self.assertEqual(self.use("status", id=key, wait_seconds=5)[1]["saved_kinds"], ["transcript"])
        for _ in range(2):
            self.assertEqual(self.use("save", id=key, folder=str(self.out))[1]["saved"], ["transcript"])
            self.assertNotIn("患者", self.said)
        files = list(self.out.glob("患者A_*.txt"))
        self.assertEqual(len(files), 2)  # 上書きしない
        self.assertIn(SECRET, files[0].read_text())
        failed, made = self.use(
            "create_document", id=key, kind="custom", name="報告", instructions="短く"
        )
        self.assertFalse(failed, made)
        self.assertEqual((made["work"], made["state"]), ("document", "queued"))
        self.assertEqual(jobs.store.items[key]["report"]["name"], "報告")

    @unittest.skipUnless(support.HAS_FFMPEG, "ffmpeg が必要")
    def test_lost_answer_does_not_delete_the_recording(self):
        real = agent_recordings.request

        def lost(cookie, method, *rest, **more):
            answer = real(cookie, method, *rest, **more)
            if method == "PUT":
                raise ConnectionResetError
            return answer

        with patch.object(agent_recordings, "request", lost):
            failed, made = self.use("transcribe", path=str(self.audio))
        self.assertEqual((failed, made["state"]), (False, "unknown"))
        self.assertEqual(jobs.store.items[made["id"]]["state"], "queued")

    def test_unreadable_audio_is_not_left_behind(self):
        self.audio.write_bytes(b"x")
        self.assertTrue(self.use("transcribe", path=str(self.audio))[0])
        self.assertFalse([j for j in jobs.store.items.values() if j["state"] != "deleting"])

    def test_automation_settings(self):
        failed, now = self.use(
            "configure_automation",
            watched_folder=str(self.out),
            language="en",
            documents=[dict(kind="split"), dict(kind="custom", name="日報", instructions="短く")],
        )
        self.assertFalse(failed, now)
        self.assertEqual((now["watched_folder"], now["language"]), (str(self.out), "en"))
        self.assertEqual((now["documents"], now["custom_formats"]), (["split", "日報"], ["日報"]))
        again = self.use("configure_automation", documents=[dict(kind="custom", name="日報")])
        self.assertEqual(again[1]["documents"], ["日報"])
        (self.root / "Dropbox").mkdir()
        self.assertTrue(self.use("configure_automation", results_folder=str(self.root / "Dropbox"))[0])
        self.assertFalse(self.use("configure_automation", watched_folder="")[1]["watched_folder"])

    def test_bad_arguments(self):
        for name, given in (
            ("transcribe", {}),
            ("transcribe", dict(path="a.wav")),
            ("transcribe", dict(path="/etc/passwd")),
            ("transcribe", dict(path=str(self.audio), language="fr")),
            ("transcribe", dict(path=str(self.audio), max_speakers=True)),
            ("transcribe", dict(path=str(self.audio), max_speakers=9)),
            ("transcribe", dict(path=str(self.audio), extra=1)),
            ("transcribe", dict(path=str(self.audio), terms=[dict(wrong="a")])),
            ("status", dict(id="../../x")),
            ("status", dict(id="0" * 32)),
            ("save", dict(id="0" * 32, folder="out")),
        ):
            self.assertTrue(self.use(name, **given)[0], (name, given))
        self.assertFalse(jobs.store.items)

    def test_protocol_over_stdio(self):
        lines = [
            dict(jsonrpc="2.0", id=1, method="initialize", params=dict(protocolVersion="2025-06-18")),
            dict(jsonrpc="2.0", method="notifications/initialized"),
            dict(jsonrpc="2.0", id=2, method="tools/list"),
            dict(jsonrpc="2.0", id=3, method="nope"),
            dict(jsonrpc="2.0", id=4, method="tools/call", params=["x"]),
            dict(jsonrpc="2.0", id=5, method="tools/call", params=dict(name=["x"])),
        ]
        done = subprocess.run(
            [*support.system.PYTHON, str(support.ROOT / "app/mcp.py")],
            input="\n".join(map(json.dumps, lines)) + "\nbroken\n",
            capture_output=True,
            encoding="utf-8",
            timeout=20,
        )
        got = [json.loads(x) for x in done.stdout.splitlines()]
        self.assertEqual([x["id"] for x in got], [1, 2, 3, 4, 5, None])
        self.assertEqual(got[0]["result"]["protocolVersion"], "2025-06-18")
        self.assertEqual({t["name"] for t in got[1]["result"]["tools"]}, set(mcp.HANDLERS))
        self.assertEqual([x["error"]["code"] for x in got[2:]], [-32601, -32602, -32602, -32700])


if __name__ == "__main__":
    unittest.main()
