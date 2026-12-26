"""記録の保管、受信の控え、更新の門。どれも、単独で動く。"""

import json
from pathlib import Path
import tempfile
import threading
import unittest

from . import support
from gate import Gate
from job_store import JobStore
import jobs
import note_service
from receiving import Receiving


class Store(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.store = JobStore(Path(tmp.name))

    def make(self, key="a", **more):
        j = dict(id=key, state="done", **more)
        self.store.directory(j).mkdir(exist_ok=True)
        self.store.update(j)
        self.store.add(j)
        return j

    def test_change_reaches_only_the_living_note(self):
        j = self.make()
        self.assertTrue(self.store.change(j, parts=2))
        self.assertEqual(json.loads((self.store.directory(j) / "meta.json").read_text())["parts"], 2)
        new = self.make()  # 同じ番号で戻した、別のノート
        self.assertFalse(self.store.change(j, parts=3))
        self.assertTrue(self.store.holds(new))
        self.store.update(new, state="deleting")
        self.assertFalse(self.store.change(new, parts=3))
        self.assertIsNone(self.store.get("a"))
        self.assertEqual((len(self.store.all()), self.store.living()), (1, []))

    def test_value_in_hand_changes_only_after_saving(self):
        j = self.make()
        (self.store.directory(j) / "meta.json").unlink()
        self.store.directory(j).rmdir()
        with self.assertRaises(OSError):
            self.store.update(j, parts=2)
        self.assertNotIn("parts", j)

    def test_many_changes_at_once(self):
        j = self.make()
        threads = [threading.Thread(target=lambda n=n: [self.store.change(j, **{f"k{n}": i}) for i in range(40)]) for n in range(6)]
        for t in threads:
            t.start()
        for t in threads:
            t.join()
        saved = json.loads((self.store.directory(j) / "meta.json").read_text())
        self.assertEqual([saved[f"k{n}"] for n in range(6)], [39] * 6)


class Parts(unittest.TestCase):
    def test_space_is_given_back_even_after_a_failure(self):
        r = Receiving(threading.RLock())
        with self.assertRaises(OSError), r.reserve(5, lambda: 10) as enough:
            self.assertTrue(enough and r.busy())
            raise OSError
        with r.reserve(11, lambda: 10) as enough:
            self.assertFalse(enough)
        self.assertFalse(r.busy())
        self.assertFalse(r.cancel("a"))
        stop = r.begin("a")
        self.assertTrue(r.cancel("a") and stop.is_set())

    def test_gate_closes_only_when_idle(self):
        g = Gate(threading.RLock())
        self.assertFalse(g.close(lambda: False))
        self.assertTrue(g.close(lambda: True))
        with g.writing() as accepted:
            self.assertFalse(accepted)
        g.open()
        with g.writing() as accepted:
            self.assertTrue(accepted)
            self.assertFalse(g.quiet())


class Notes(unittest.TestCase):
    def setUp(self):
        support.isolate(self)

    def test_note_deleted_while_waiting_is_left_alone(self):
        """本文を受け取っている間に消されたノートに、書き込まない。"""
        j = jobs.store.get(jobs.register("a.wav", 1)[1]["id"])
        note = note_service.Note(j)
        jobs.update(j, state="deleting")
        for act in (note.read, note.redo, note.discard_redo, lambda: note.edit({}), lambda: note.rename("b"),
                    lambda: note.dismiss_doubt("x"), lambda: note.report("minutes"), lambda: note.archive("0")):
            with self.assertRaises(note_service.Gone):
                act()
        self.assertEqual(jobs.operate(j, "stop"), 409)
        self.assertEqual(j["name"], "a.wav")


if __name__ == "__main__":
    unittest.main()
