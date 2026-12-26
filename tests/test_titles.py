"""ノートの題名と、録音の日時。AI は呼ばない。"""

import time
import unittest
from unittest.mock import patch

from . import support
import recorder_watch
import jobs
import ollama
import titles

NOW = time.mktime((2026, 12, 26, 12, 0, 0, 0, 0, -1))
at = lambda *t: time.mktime((*t, *(0,) * (6 - len(t)), 0, 0, -1))


class Titles(unittest.TestCase):
    def setUp(self):
        self.root = support.isolate(self)

    def test_time_in_the_file_name(self):
        self.assertEqual(titles.recorded("R20260613-160055.WAV"), at(2026, 6, 13, 16, 0, 55))
        self.assertEqual(titles.recorded("2026-12-26_0310 会議.mp3"), at(2026, 12, 26, 3, 10))
        for name in ("R20261399-160055.WAV", "会議.mp3", "1234567890123456.wav", "R20260613-250000.WAV"):
            self.assertIsNone(titles.recorded(name), name)

    def test_only_machine_made_names_are_replaced(self):
        for name in ("R20260613-160055", "REC001", "VOICE 12", "新規録音 3", "251225_0921", "録音"):
            self.assertTrue(titles.mechanical(name), name)
        for name in ("12-04 会議：活動報告", "R社との打ち合わせ", "中央2丁目24-23 3", "Interview 2"):
            self.assertFalse(titles.mechanical(name), name)

    def answer(self, text, language="ja"):
        with patch.object(ollama, "generate", lambda *a, **k: (text, "stop")):
            return titles.compose(NOW, *titles.think("m", "本文", language), language)

    def test_shape_of_the_title(self):
        self.assertEqual(self.answer("B\n「展示会への出張」"), "2026-12-26 業務）展示会への出張")
        self.assertEqual(self.answer("P\nディズニーランド。"), "2026-12-26 私事）ディズニーランド")
        self.assertEqual(self.answer("U\n近況の報告"), "2026-12-26 近況の報告")
        self.assertEqual(self.answer("B\nTrip to trade show", "en"), "2026-12-26 Work - Trip to trade show")
        for bad in ("", "題名です", "B\n" + "長" * 30, "Better\nx"):  # 使えない答えなら、日付だけ
            self.assertEqual(self.answer(bad), "2026-12-26")

    def test_long_recordings_are_sampled(self):
        text = "".join(chr(0x4E00 + i // 100) for i in range(200_000))
        cut = titles.sample(text)
        self.assertLess(len(cut), 10_000)
        self.assertIn(text[0], cut)
        self.assertGreater(max(map(ord, cut)), 0x4E00 + 1800)

    def finish(self, j, title):
        folder = jobs.directory(j)
        jobs.update(j, state="running", started=time.time() - 5)
        (folder / "title").write_text(title)
        (folder / "result").write_text("本文")
        jobs.complete(j)

    def made(self, name, **more):
        return jobs.store.items[jobs.register(name, 1, title=True, **more)[1]["id"]]

    def test_title_replaces_the_name_once(self):
        j = self.made("R20260613-160055.mp3")
        self.finish(j, "2026-06-13 業務）室長会議")
        view = jobs.info(j)
        self.assertEqual((view["name"], view["original"]), ("2026-06-13 業務）室長会議.mp3", "R20260613-160055.mp3"))
        self.assertEqual(view["recorded"], at(2026, 6, 13, 16, 0, 55))
        self.assertEqual(titles.file_stem(j), "2026-06-13_1600_業務）室長会議")
        self.finish(j, "別の題名")  # 文字起こしをやり直しても、付いた名前は変えない
        self.assertEqual(j["name"], "2026-06-13 業務）室長会議.mp3")

    def test_names_given_by_people_stay(self):
        j = self.made("R20260613-160055.mp3")
        jobs.rename(j, "私の名前")
        self.finish(j, "AIの題名")
        self.assertEqual(j["name"], "私の名前.mp3")
        self.assertEqual(titles.file_stem(j), "2026-06-13_1600_私の名前")
        self.assertFalse(self.made("定例.mp3")["titled"])
        self.assertFalse(jobs.store.items[jobs.register("REC001.mp3", 1)[1]["id"]]["titled"])

    def test_clock_of_the_recorder(self):
        source = dict(last=at(2026, 12, 20), asked=["old"])
        with patch.object(recorder_watch.time, "time", lambda: NOW):
            check = lambda mark, name, made=NOW: recorder_watch.dated(source, mark, name, made)
            self.assertEqual(check("a", "R20261225-090000.WAV"), (at(2026, 12, 25, 9), False))
            self.assertEqual(check("a", "R20260613-160055.WAV"), (NOW, True))  # 前につないだ時より古い
            self.assertEqual(check("old", "R20260613-160055.WAV"), (at(2026, 6, 13, 16, 0, 55), False))
            self.assertEqual(check("a", "R20300101-000000.WAV"), (NOW, True))  # これからの日時
            self.assertEqual(check("a", "VOICE1.WAV", at(2026, 12, 24)), (at(2026, 12, 24), False))
            source.clear()  # 初めてつないだとき
            self.assertEqual(check("a", "R20260613-160055.WAV"), (at(2026, 6, 13, 16, 0, 55), False))


if __name__ == "__main__":
    unittest.main()
