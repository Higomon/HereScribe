"""保存期間と、Mac に 1 つの用語辞書。"""

import json
import time
import unittest

from . import support
import auto
import taking
import config
import dictionary
import jobs

DAY = 86400


def counts(gone):
    return gone["notes"], gone["audio"]


class Keep(unittest.TestCase):
    def setUp(self):
        support.isolate(self)

    def note(self, age, **more):
        _, made = jobs.register("a.wav", 1)
        j = jobs.store.items[made["id"]]
        folder = jobs.directory(j)
        (folder / "source").write_bytes(b"x")
        (folder / "result").write_text("x")
        then = time.time() - age * DAY
        jobs.update(j, state="done", created=then, finished=then, **more)
        return j

    def test_nothing_is_deleted_by_default(self):
        self.assertEqual((config.DEFAULTS["audio_days"], config.DEFAULTS["result_days"]), (0, 0))
        jobs.set_keep(0, 0)
        j = self.note(5000)
        jobs.tick()
        self.assertIn(j["id"], jobs.store.items)
        view = jobs.info(j)
        self.assertTrue(view["hasAudio"])
        self.assertIsNone(view["expires"])
        self.assertNotIn("audioExpires", view)

    def test_choice_is_counted_first_and_then_applied(self):
        jobs.set_keep(0, 0)
        old, middle, new = self.note(100), self.note(40), self.note(1)
        self.assertEqual(counts(jobs.set_keep(30, 90, trial=True)), (1, 1))
        jobs.tick()
        self.assertEqual(len(jobs.store.items), 3)
        self.assertIsNone(jobs.set_keep(30, 90, agreed=dict(notes=0, audio=0, mark="")))  # 見せた数と違えば、変えない
        self.assertEqual(counts(jobs.set_keep(30, 90, agreed=jobs.set_keep(30, 90, trial=True))), (1, 1))
        jobs.tick()
        jobs.tick()
        self.assertNotIn(old["id"], jobs.store.items)
        self.assertFalse(jobs.info(middle)["hasAudio"])
        self.assertTrue(jobs.info(new)["hasAudio"])

    def test_busy_audio_past_its_date_does_not_push_out_another(self):
        jobs.set_keep(0, 0)
        old, new = self.note(31), self.note(1)
        for j, size in ((old, 60), (new, 50)):
            with (jobs.directory(j) / "source").open("wb") as f:
                f.truncate(size * 10**6)
        jobs.update(old, state="queued", kind="minutes", order=1)
        support.start(self, jobs, start_job=lambda j, now: None)
        self.assertEqual(counts(jobs.set_keep(30, 0, limit=1, percent=10)), (0, 1))
        jobs.tick()
        self.assertTrue(jobs.info(new)["hasAudio"])  # 知らせた 1 件のほかは消さない

    def test_oldest_audio_goes_first_when_space_runs_out(self):
        jobs.set_keep(0, 0)
        size = 300 * 10**6
        notes = [self.note(age) for age in (1, 40, 20, 30)]
        for j in notes:
            with (jobs.directory(j) / "source").open("wb") as f:
                f.truncate(size)  # 中身のない大きなファイル
        waiting = self.note(99)
        jobs.update(waiting, state="queued", finished=None, order=1)
        support.start(self, jobs, start_job=lambda j, now: None)
        # 1.2 GB あり、上限 1 GB の 80% まで減らす。古い 2 件が消える。
        self.assertEqual(counts(jobs.set_keep(0, 0, True, 1, 80)), (0, 2))
        jobs.tick()
        self.assertTrue(all(jobs.info(j)["hasAudio"] for j in notes))  # 数えるだけでは消えない
        jobs.set_keep(0, 0, limit=1, percent=80)
        jobs.tick()
        self.assertEqual([jobs.info(j)["hasAudio"] for j in notes], [True, False, True, False])
        self.assertTrue((jobs.directory(waiting) / "source").exists())  # 文字起こし前は、いちばん古くても残す
        self.assertEqual(len(jobs.store.items), 5)  # ノートは消さない
        jobs.set_keep(0, 0, limit=1, percent=100)
        self.assertEqual(counts(jobs.set_keep(0, 0, True)), (0, 0))
        for bad in (dict(limit=-1), dict(limit=1.5), dict(percent=0), dict(percent=101)):
            with self.assertRaises(ValueError):
                jobs.set_keep(0, 0, **bad)

    def test_only_chosen_audio_is_deleted(self):
        jobs.set_keep(0, 0)
        a, b, c, working = self.note(1), self.note(2), self.note(3), self.note(4)
        jobs.update(working, state="running")
        self.assertEqual([r["id"] for r in jobs.sounds()], [a["id"], b["id"], c["id"]])
        self.assertEqual(jobs.sounds()[0]["bytes"], 1)
        ids = [a["id"], c["id"], a["id"], working["id"], "0" * 32]
        self.assertEqual(jobs.delete_sounds(ids), [a["id"], c["id"]])
        self.assertEqual([r["id"] for r in jobs.sounds()], [b["id"]])
        for j in (a, c):
            self.assertFalse((jobs.directory(j) / "source").exists())
            self.assertTrue((jobs.directory(j) / "result").exists())
            self.assertIn(j["id"], jobs.store.items)
        self.assertTrue((jobs.directory(working) / "source").exists())
        self.assertEqual(jobs.delete_sounds([a["id"]]), [])
        for bad in (None, "x", [1]):
            with self.assertRaises(ValueError):
                jobs.delete_sounds(bad)

    def test_choice_survives_restart(self):
        jobs.set_keep(30, 0)
        jobs.keeper.policy = support.retention.Policy(3, 3)
        jobs.keeper.load()
        self.assertEqual(jobs.keeper.policy.view(), dict(audio=30, result=0, limit=0, percent=80))
        jobs.keeper.path.write_text("{broken")
        jobs.keeper.load()
        self.assertEqual(jobs.keeper.policy.view(), dict(audio=30, result=0, limit=0, percent=80))
        for bad in ((-1, 0), (0, 9999), (True, 0), (None, 0), (1.5, 0)):
            with self.assertRaises(ValueError):
                jobs.set_keep(*bad)


class Dictionary(unittest.TestCase):
    def setUp(self):
        support.isolate(self)

    def save(self, rows):
        return dictionary.save(rows, dictionary.view()["version"])

    def test_two_screens_do_not_overwrite_each_other(self):
        first = dictionary.view()["version"]
        self.assertTrue(dictionary.save([["", "半導体"]], first))
        self.assertIsNone(dictionary.save([["", "別"]], first))
        self.assertEqual(dictionary.rows(), [["", "半導体"]])
        for bad in (None, [["a"]], [["a", ""]], [["", "x"]] * 151):
            with self.assertRaises(ValueError):
                self.save(bad)

    def test_terms_of_the_recording_come_first(self):
        self.save([["誤", "正"], ["", "共通"]])
        self.assertEqual(dictionary.merged([["誤", "別"]]), [["誤", "別"], ["", "共通"]])

    def test_imported_recordings_use_it(self):
        self.save([["議事六", "議事録"]])
        source = jobs.store.root.parent / "test-dictionary-source.wav"
        source.write_bytes(b"x")
        self.addCleanup(source.unlink, missing_ok=True)
        support.start(self, taking.ollama, default=lambda *a: None)
        support.start(self, jobs, upload=lambda j, f, size, inside=False: 200)
        self.assertTrue(taking.take(source, 1, auto.automation.settings).job)
        j = next(iter(jobs.store.items.values()))
        self.assertEqual((jobs.directory(j) / "terms").read_text(), "議事六 → 議事録")


class Requests(unittest.TestCase):
    def test_screen_and_agents(self):
        import http.client
        import server

        support.isolate(self)
        url = support.serve(self)
        host = url.split("//")[1]
        cookie = "local_transcribe_" + host.split(":")[1] + "=" + server.session

        def call(method, path, body=None):
            conn = http.client.HTTPConnection(host, timeout=5)
            self.addCleanup(conn.close)
            head = {"X-Voice": "1", "Origin": url, "Cookie": cookie}
            conn.request(method, path, body and json.dumps(body), head)
            r = conn.getresponse()
            return r.status, json.loads(r.read())

        status, now = call("GET", "/dictionary")
        self.assertEqual((status, now["rows"]), (200, []))
        body = dict(rows=[["", "半導体"]], version=now["version"])
        self.assertEqual(call("PUT", "/dictionary", body)[0], 200)
        self.assertEqual(call("PUT", "/dictionary", dict(body, rows=[]))[0], 409)
        data = dict(name="a.wav", size=1, terms=[["", "追加"]], dictionary=True)
        key = call("POST", "/jobs", data)[1]["id"]
        self.assertEqual((jobs.store.root / key / "terms").read_text(), "追加\n半導体")
        self.assertEqual(call("POST", "/keep", dict(audio=30, result=0))[0], 200)
        status, now = call("GET", "/keep")
        self.assertEqual((now["audio"], now["result"]), (30, 0))
        self.assertGreater(now["bytes"], 0)
        self.assertEqual(call("POST", "/keep", dict(audio="x", result=0))[0], 400)
        self.assertEqual(call("GET", "/sounds"), (200, dict(rows=[])))
        self.assertEqual(call("POST", "/sounds", dict(ids=["0" * 32])), (200, dict(deleted=[])))
        self.assertEqual(call("POST", "/sounds", dict(ids="x"))[0], 400)


if __name__ == "__main__":
    unittest.main()
