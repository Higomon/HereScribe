"""受付・順番・保存期限・失敗の扱い。"""

import io
import json
import os
import time
import unittest
from unittest.mock import Mock, patch

from . import support
import jobs as s


class Jobs(unittest.TestCase):
    def setUp(self):
        support.isolate(self)
        self.now = time.time()
        code, data = s.register("録音.wav", 10**9)
        self.assertEqual(code, 201)
        self.job = s.store.items[data["id"]]
        self.folder = s.directory(self.job)

    def test_note_response_sent_after_unlock(self):
        server = support.server
        self.job["state"] = "done"
        (self.folder / "result").write_text("[0:00:00]\n本文\n")
        handler = object.__new__(server.Handler)
        handler.server = handler.connection = Mock()
        handler.server.silent = {}
        handler.command = "GET"
        handler.path = f"/jobs/{self.job['id']}/note"
        handler.headers = {"X-Voice": "1"}
        handler.entrance = lambda: "local"
        handler.signed_in = lambda: True
        handler.requestline = ""
        handler.request_version = "HTTP/1.1"
        handler.wfile = Mock()
        handler.wfile.write.side_effect = lambda data: self.assertFalse(s.lock._is_owned())
        handler.handle_request()
        self.assertIn("本文", handler.wfile.write.call_args.args[0].decode())
        handler.command = "PUT"
        handler.body = lambda limit: dict(version="0", changes={"0": "修正"})
        handler.handle_request()
        self.assertFalse(support.update.idle())

    def test_speaker_cap_is_kept(self):
        self.assertEqual(self.job["maxSpeakers"], 8)
        s.store.items.clear()
        for cap in (1, 4, 8):
            status, data = s.register("a.wav", 1, max_speakers=cap)
            self.assertEqual(status, 201)
            self.assertEqual(s.store.items[data["id"]]["maxSpeakers"], cap)

    def test_full_day_media_and_job_budget(self):
        support.start(self, s.audio_files, longest=lambda: 86400)
        for duration in (21601, 86400, 86400.036):
            self.assertEqual(s.audio_files.checked_duration(duration), min(86400, duration))
        for duration in (0, -1, 86401, float("nan"), float("inf")):
            with self.assertRaises(ValueError):
                s.audio_files.checked_duration(duration)
        command = s.audio_files.mp3_command("source", "output")
        self.assertEqual(command[command.index("-t") + 1], "86400")
        job = dict(self.job, duration=7200, state="running", started=self.now)
        proc = Mock()
        proc.poll.return_value = None
        clock = Mock(return_value=0)
        support.start(self, s, began={})
        support.start(self, s.system, uptime=clock)
        with patch.object(s, "terminate") as stop:
            s.poll_job((job, proc))
            clock.return_value = 7 * 3600
            s.poll_job((job, proc))
            stop.assert_not_called()
            clock.return_value = 8 * 3600 + 1
            s.poll_job((job, proc))
            stop.assert_called_once_with(proc)

    def test_too_long_is_distinct_from_unreadable(self):
        with patch.object(s.audio_files, "duration", side_effect=s.audio_files.TooLong):
            self.assertEqual(s.upload(self.job, io.BytesIO(b"abc"), 3), 413)

    def test_abort_upload(self):
        self.assertEqual(400, s.upload(self.job, io.BytesIO(b"abc"), 30))
        s.tick()
        self.assertFalse(self.folder.exists())

    def test_delete_during_upload(self):
        def part(n):
            s.operate(self.job, "delete")
            return b"a"

        stream = io.BytesIO()
        stream.read = part
        s.upload(self.job, stream, 1)
        s.tick()
        self.assertFalse(self.folder.exists())

    def finish_speech(self):
        (self.folder / "source").write_bytes(b"test")
        (self.folder / "terms").write_text("半導体")
        out = self.folder / "result"
        out.write_text("result")
        finished = int(self.now) + 100
        os.utime(out, (finished, finished))
        s.complete(self.job)
        self.assertFalse((self.folder / "terms").exists())
        self.assertEqual(s.info(self.job)["expires"], finished + 14 * 86400)
        return finished

    def tick_at(self, when):
        with patch.object(time, "time", return_value=when):
            s.tick()
            if self.job["id"] in s.store.items:
                return s.info(self.job)

    def test_audio_and_transcript_expire_separately(self):
        finished = self.finish_speech()
        cutoff = self.job["created"] + 3 * 86400
        self.assertEqual(self.tick_at(cutoff - 1)["audioExpires"], cutoff)
        self.assertTrue((self.folder / "source").exists())
        self.assertNotIn("audioExpires", self.tick_at(cutoff))
        self.assertFalse((self.folder / "source").exists())
        self.assertTrue(self.tick_at(finished + 14 * 86400 - 1)["hasText"])
        self.assertIsNone(self.tick_at(finished + 14 * 86400))
        self.assertFalse(self.folder.exists())

    def test_speakers_can_be_separated_again(self):
        self.finish_speech()
        (self.folder / "result").write_text("[0:00:00]\n問。答。\n")
        self.assertEqual(s.operate(self.job, "voices", 2), 202)
        self.assertFalse(s.info(self.job)["hasText"])  # 途中で本文を直させない
        s.update(self.job, state="failed")
        self.assertTrue(s.info(self.job)["hasText"])
        self.assertEqual(s.operate(self.job, "restart"), 202)
        s.update(self.job, state="running", started=self.now)
        rows = [dict(start=0, end=1, speaker="話者1", original="問。"), dict(start=1, end=2, speaker="話者2", original="答。")]
        (self.folder / "voices").write_text(json.dumps([dict(r, **{"from": 0}) for r in rows]))
        s.complete(self.job)
        view = s.info(self.job)
        self.assertEqual((view["state"], view["hasText"]), ("done", True))
        parts = s.note_store.read(self.folder)["parts"]
        self.assertEqual([p["speaker"] for p in parts], ["話者1", "話者2"])
        self.assertEqual(self.job["version"], s.note_store.read(self.folder)["version"])
        s.update(self.job, audioDeleted=True)
        self.assertEqual(s.operate(self.job, "voices", 2), 409)

    def test_custom_template_bounds(self):
        config = dict(
            kind="custom-1234567890abcdef", name="試験記録", template="条件", model=support.MODEL
        )
        s.reports.settings(config)
        for invalid in [
            dict(kind="custom-../source"),
            dict(kind="custom-123"),
            dict(name=""),
            dict(name="../file"),
            dict(name="名" * 41),
            dict(template=""),
            dict(template="a" * 2001),
        ]:
            with self.assertRaises(ValueError):
                s.reports.settings({**config, **invalid})

    def test_minutes_extend_only_results(self):
        first = self.finish_speech()
        later = first + 7 * 86400
        self.tick_at(later - 100)
        self.assertFalse((self.folder / "source").exists())
        with patch.object(time, "time", return_value=later - 10):
            self.assertEqual(s.operate(self.job, "minutes", dict(model=support.MODEL)), 202)
        out = self.folder / "minutes"
        out.write_text("minutes")
        os.utime(out, (later, later))
        s.complete(self.job)
        self.assertEqual(s.info(self.job)["expires"], later + 14 * 86400)
        self.assertNotIn("audioExpires", self.tick_at(first + 14 * 86400))
        self.assertTrue(self.tick_at(later + 14 * 86400 - 1)["hasText"])
        self.assertTrue(out.is_file())
        self.assertIsNone(self.tick_at(later + 14 * 86400))
        self.assertFalse(self.folder.exists())

    def test_delete_before_expiry(self):
        finished = self.finish_speech()
        self.assertEqual(s.operate(self.job, "delete"), 202)
        self.assertIsNone(self.tick_at(finished + 1))
        self.assertFalse(self.folder.exists())

    def test_unfinished_expiry(self):
        for f in ("source",):
            (self.folder / f).write_text("sample")
        s.update(self.job, state="stopped")
        with patch.object(time, "time", return_value=self.now + 3 * 86400 - 1):
            s.tick()
            self.assertTrue(self.folder.is_dir())
        with patch.object(time, "time", return_value=self.now + 3 * 86400 + 1):
            s.tick()
            self.assertFalse(self.folder.exists())

    def test_dictionary(self):
        terms = [["", "用語"], ["議事六", "議事録"]]
        self.assertEqual(s.glossary(terms).decode(), "用語\n議事六 → 議事録")
        for bad in [[["", "x\ny"]], [["B", "B"]], [["", "A" * 41]], ["a"]]:
            with self.assertRaises(ValueError):
                s.glossary(bad)

    def test_space_and_size_limits(self):
        s.store.items.clear()
        gb = 10**9
        s.shutil.disk_usage.return_value.free = s.FREE_FLOOR + 100 * gb
        for name in ("a.mp4", "a.wav"):  # 決まった上限はなく、空き容量だけで決まる
            self.assertEqual(s.register(name, 100 * gb + 1)[0], 507)
        self.assertEqual(s.register("a.mp4", 100 * gb)[0], 201)
        self.assertEqual(s.register("a.wav", 1)[0], 507)  # 受信中の分も差し引く
        job = next(iter(s.store.items.values()))
        self.assertEqual(s.upload(job, io.BytesIO(b""), 100 * gb + 1), 409)

    def test_queue_order_and_counts(self):
        s.store.items.clear()
        for name in ("a.wav", "b.wav"):
            self.assertEqual(s.register(name, 300)[0], 201)
        x, y = s.store.items.values()
        s.update(x, state="running")
        s.update(y, state="queued", order=2)
        s.active = (x, None)
        self.assertEqual(s.counts(), {"running": 1, "waiting": 1})
        self.assertEqual(s.info(y)["ahead"], 1)

    def test_busy_finished_audio_waits_for_expiry(self):
        self.finish_speech()
        s.update(self.job, state="running", kind="voices", created=self.now - 60 * 86400)
        self.assertEqual({k: v for k, v in s.set_keep(30, 0).items() if k != "mark"}, dict(notes=0, audio=1))  # 処理が終わりしだい消えるので、数えて知らせる
        s.expire(self.job, self.now)
        self.assertTrue((self.folder / "source").exists())
        s.update(self.job, state="done")
        s.expire(self.job, self.now)
        self.assertFalse((self.folder / "source").exists())

    def test_cleanup_retries_without_stopping_done_job(self):
        (self.folder / "result").write_text("本文")
        (self.folder / "work").mkdir()
        s.update(self.job, state="running", started=self.now - 1)
        proc = Mock()
        proc.poll.return_value = 0
        s.active = (self.job, proc)
        with patch.object(s, "clean_work", side_effect=PermissionError):
            s.tick()
        self.assertIsNone(s.active)
        s.tick()
        self.assertEqual(self.job["state"], "done")
        self.assertFalse((self.folder / "work").exists())

    def test_restart_after_relabel_before_metadata(self):
        self.finish_speech()
        s.update(self.job, state="running", kind="voices", started=self.now - 1)
        fresh = [dict(start=0, end=1, speaker="話者1", original="前", **{"from": 0}),
                 dict(start=1, end=2, speaker="話者2", original="後", **{"from": 0})]
        (self.folder / "voices").write_text(json.dumps(fresh))
        with patch.object(s, "update", side_effect=OSError), self.assertRaises(OSError):
            s.complete(self.job)
        once = s.note_store.read(self.folder)
        s.store.items.clear()
        s.init()
        restarted = s.store.items[self.job["id"]]
        self.assertEqual((restarted["state"], restarted["version"]), ("done", once["version"]))
        self.assertEqual(s.note_store.read(self.folder), once)

    def test_restart_during_sort_exchange(self):
        self.finish_speech()
        s.update(self.job, state="stopping", kind="minutes", report=dict(kind="split", model="m"))
        prior = self.folder / "work/prior"
        prior.mkdir(parents=True)
        (prior / "private").write_text("元の文書")
        (prior / "business.absent").touch()
        (self.folder / "private").write_text("変更中")
        (self.folder / "business").write_text("変更中")
        s.store.items.clear()
        s.init()
        self.assertEqual((self.folder / "private").read_text(), "元の文書")
        self.assertFalse((self.folder / "business").exists())

    def test_sort_keeps_previous_set_until_commit(self):
        import worker

        self.finish_speech()
        s.update(self.job, kind="minutes", report=dict(kind="split", model="m"), state="running", started=self.now - 1)
        work = self.folder / "work"
        work.mkdir()
        old = {"business": "旧業務", "private": "旧私用", "split": "旧一覧"}
        for name, text in old.items():
            (self.folder / name).write_text(text)
        with patch.multiple(worker, folder=self.folder, work=work), patch.object(s.reports, "sort_parts", return_value=["business"]):
            worker.sort_talk({}, "ja")
        self.assertEqual({k: (self.folder / k).read_text() for k in old}, old)
        with patch.object(s, "update", side_effect=OSError), self.assertRaises(OSError):
            s.complete(self.job)
        self.assertEqual({k: (self.folder / k).read_text() for k in old}, old)
        s.complete(self.job)
        self.assertFalse((self.folder / "private").exists())
        self.assertIn("result", (self.folder / "business").read_text())
        self.assertEqual(set(self.job["records"]), {"business", "split"})

    def test_waiting_and_running_jobs_do_not_expire(self):
        for state in ("queued", "running"):
            s.update(self.job, state=state, order=1, started=self.now)
            s.expire(self.job, self.now + 100 * 86400)
            self.assertEqual(self.job["state"], state)

    def test_distinct_documents(self):
        self.finish_speech()
        custom = "custom-1234567890abcdef"
        for key in [*s.reports.NAMES, custom]:
            options = dict(kind=key, model=support.MODEL)
            if key == custom:
                options.update(name="試験記録", template="条件を箇条書き")
            self.assertEqual(s.operate(self.job, "minutes", options), 202)
            (self.folder / key).write_text("本文")
            s.complete(self.job)
        outputs = s.info(self.job)["outputs"]
        self.assertEqual(set(outputs), {*s.reports.NAMES, custom})
        self.assertEqual(outputs[custom]["name"], "試験記録")
        self.assertEqual(outputs["minutes"]["model"], support.MODEL)

    def run_worker(self, script):
        """worker.py の代わりに短いスクリプトを実際に起動する。"""
        fake = self.folder.parent / "worker.py"
        fake.write_text(script)
        s.update(self.job, state="queued", order=1)
        with patch.object(s, "__file__", str(fake)):
            for _ in range(200):
                s.tick()
                if self.job["state"] not in ("queued", "running"):
                    return
                time.sleep(0.05)
        self.fail("終わらない")

    def test_reason_of_failure_reaches_the_screen(self):
        self.run_worker(
            "import sys;print('技術的な記録');open('error','w').write('メモリ不足です');sys.exit(3)"
        )
        view = s.info(self.job)
        self.assertEqual((view["state"], view["error"]), ("failed", "メモリ不足です"))
        self.assertIn("技術的な記録", (self.folder / "log-speech").read_text())
        s.operate(self.job, "restart")
        self.assertNotIn("error", s.info(self.job))

    def test_killed_regeneration_does_not_pass_as_success(self):
        self.finish_speech()
        old = self.folder / "minutes"
        old.write_text("前の議事録")
        os.utime(old, (self.now - 100, self.now - 100))
        s.operate(self.job, "minutes", dict(model=support.MODEL))
        killed = "import os;os._exit(-1073741819)" if support.system.WINDOWS else "import os;os.kill(os.getpid(),9)"
        for script in (killed, "pass"):
            self.run_worker(script)
            self.assertEqual(self.job["state"], "failed")
            self.assertIn("メモリ", self.job["error"])
            self.assertEqual(old.read_text(), "前の議事録")

    def test_worker_gets_no_proxy_and_stays_offline(self):
        with patch.dict(s.os.environ, {"HTTPS_PROXY": "http://example.invalid", "http_proxy": "x"}):
            self.run_worker(
                "import os,json;open('quality','w').write('[null,0,1]');"
                "open('result','w').write(json.dumps(dict(os.environ)))"
            )
        env = (self.folder / "result").read_text()
        self.assertNotIn("example.invalid", env)
        self.assertNotIn("http_proxy", env)
        self.assertIn('"HF_HUB_OFFLINE": "1"', env)
        self.assertIsNone(s.info(self.job)["quality"]["model"])

    def test_restart_after_crash_resumes_waiting_jobs(self):
        s.update(self.job, state="running", started=self.now)
        (self.folder / "source").write_bytes(b"x")
        broken = s.store.root / ("f" * 32)
        broken.mkdir()
        (broken / "meta.json").write_text("{壊れた記録")
        s.store.items.clear()
        s.init()
        self.assertEqual([j["state"] for j in s.store.items.values()], ["queued"])
        self.assertTrue(broken.is_dir())  # 読めない記録は勝手に消さない
        support.private(self, s.store.root, 0o700)


if __name__ == "__main__":
    unittest.main()
