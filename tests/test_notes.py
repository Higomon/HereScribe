"""本文の編集、文書の作成、話者の分割。AI は呼ばない。"""

import json
from pathlib import Path
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from . import support
import note_store
import reports
import speakers


class Notes(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.folder = Path(temp.name)
        self.raw = (
            "[0:00:01]\n東京\n\n[0:00:16]\n報告\n\n―――\n元の録音：録音（0:00:26）\n"
        )
        (self.folder / "result").write_text(self.raw)

    def test_preserve_times_and_reject_overwrite(self):
        self.assertEqual(note_store.transcript(self.folder), self.raw)
        self.assertEqual(note_store.read(self.folder)["parts"][0]["end"], 16)
        (self.folder / "timings").write_text(json.dumps([[1.3, 16.1], [16.4, 26.1]]))
        change = dict(version="0", changes={"0": "大阪\n市内"})
        version = note_store.update(self.folder, change)
        self.assertTrue(version)
        self.assertIsNone(note_store.update(self.folder, change))
        data = note_store.read(self.folder)
        self.assertEqual(data["parts"][0]["end"], 16.1)
        self.assertEqual(data["parts"][0]["original"], "東京")
        self.assertIn("大阪\n市内", note_store.transcript(self.folder, False))
        self.assertNotIn("元の録音", note_store.transcript(self.folder, False))
        self.assertEqual((self.folder / "result").read_text(), self.raw)
        note_store.update(self.folder, dict(version=version, changes={"0": "東京"}))
        self.assertEqual(note_store.transcript(self.folder), self.raw)

    def test_invalid_changes(self):
        for edit in [{"-1": "x"}, {"2": "x"}, {"1": True}, {"0": "x" * 20001}]:
            with self.assertRaises(ValueError):
                note_store.update(self.folder, dict(version="0", changes=edit))

    def test_report_settings(self):
        self.assertEqual(reports.settings(dict(model=support.MODEL))["kind"], "minutes")
        for config in [
            dict(),
            dict(model="a b"),
            dict(model="../x"),
            dict(model=support.MODEL, kind="source"),
            dict(model=support.MODEL, template="  "),
        ]:
            with self.assertRaises(ValueError):
                reports.settings(config)

    def test_times_go_to_the_end_of_an_item(self):
        for text, fixed in (
            ("- Write [0:00:27] | Owner: Sam | Due: Friday [0:00:36]", "- Write | Owner: Sam | Due: Friday [0:00:27] [0:00:36]"),
            ("・原稿 [0:03:00]｜担当：未定｜期限：未定 [0:03:00]", "・原稿｜担当：未定｜期限：未定 [0:03:00]"),
            ("・そのまま [0:01:00]\n表 [0:01:00] | 列", "・そのまま [0:01:00]\n表 [0:01:00] | 列"),
        ):
            self.assertEqual(reports.times_last(text), fixed)

    def test_the_supplied_templates_are_accepted(self):
        for rows in (reports.DEFAULTS, reports.DEFAULTS_EN):
            for kind, template in rows.items():
                with self.subTest(kind):
                    self.assertEqual(reports.settings(dict(model=support.MODEL, kind=kind, template=template))["template"], template)

    def test_cited_times_must_exist_in_the_record(self):
        body = "[0:00:05] 話者1：\nあ\n\n[0:01:20] 話者2：\nい\n"
        text = "・a（[0:00:05]）\n・b [0:09:09]\n[0:01:20]｜c\n・d 〔0:00:05〕。"
        fixed = "・a [0:00:05]\n・b\n[0:01:20]｜c\n・d [0:00:05]。"
        self.assertEqual(reports.check_times(text, body), fixed)
        for template, expected in (("時刻を添える", fixed), ("要点だけ", "・a\n・b\n｜c\n・d。")):
            config = dict(kind="summary", template=template, model=support.MODEL)
            with patch.object(reports, "ask", return_value=text):
                self.assertEqual(reports.generate(body, config, lambda *_: None), expected + "\n")

    def test_times_in_a_row_leave_no_commas(self):
        body = "[0:00:01] A：\nx\n\n[0:00:05] B：\ny\n"
        for cited in ("[0:00:01], [0:00:05]", "[0:00:01、0:00:05]", "[0:00:01] [0:00:05]"):
            for template, expected in (("時刻を添える", "・a [0:00:01] [0:00:05]。"), ("要点だけ", "・a。")):
                config = dict(kind="summary", template=template, model=support.MODEL)
                with patch.object(reports, "ask", return_value=f"・a {cited}。"):
                    self.assertEqual(reports.generate(body, config, lambda *_: None), expected + "\n", cited)

    def test_standard_layouts(self):
        """決まりは様式より先。後ろに置くと、文書の続きとして書き写されることがある。"""
        for words, rules, layout in ((reports.LANGUAGES["ja"], "決まり\n", "\n様式\n"), (reports.LANGUAGES["en"], "Rules\n", "\nLayout\n")):
            for kind in ("summary", "minutes", "meeting", "report", "actions"):
                text = words["defaults"][kind]
                self.assertTrue(text.startswith(rules) and layout in text, kind)
                self.assertLess(len(text), 2000)

    def test_long_input_uses_every_section(self):
        config = dict(kind="summary", template="議題ごとに整理", model=support.MODEL)
        with patch.object(reports, "ask", return_value="要点") as ask:
            self.assertEqual(
                reports.generate(
                    "前半" + "あ" * 22000 + "末尾", config, lambda *_: None
                ),
                "要点\n",
            )
            texts = [c.args[2] for c in ask.call_args_list]
            self.assertIn("末尾", texts[-2])
            self.assertEqual(texts[-1], "要点\n要点\n要点")
            self.assertEqual(ask.call_args.args[1], config["template"])

    def test_long_records_are_condensed_only_as_needed(self):
        config = dict(kind="summary", template="議題ごとに整理", model=support.MODEL)
        body = "あ" * 50_000
        for lengths, calls in (((3000,) * 5, 6), ((11_000,) * 5 + (3000,) * 5, 11)):  # 一度で渡せる長さなら、要点を抜き出し直さない。縮まなければ、もう一度試す
            answers = ["い" * n for n in lengths] + ["文書"]
            with patch.object(reports, "ask", side_effect=answers) as ask:
                self.assertEqual(reports.generate(body, config, lambda *_: None), "文書\n")
                self.assertEqual(ask.call_count, calls)
        with patch.object(reports, "ask", return_value="い" * 11_000), self.assertRaises(reports.ollama.OllamaError):
            reports.generate(body, config, lambda *_: None)


class Breaks(unittest.TestCase):
    """改行して話者を分ける、戻す、人数を決めて分け直す。"""

    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.folder = Path(temp.name)
        (self.folder / "result").write_text("[0:00:00]\n始めます。はい。では次。\n")
        cues = [[5, 0, 4], [8, 5, 6], [12, 7, 10]]
        rows = [
            dict(start=0, end=10, speaker="話者1", original="始めます。はい。では次。", cues=cues),
            dict(start=10, end=20, speaker="話者1", original="以上です。"),
        ]
        (self.folder / "speakers").write_text(json.dumps(rows))

    def put(self, **more):
        data = {"version": note_store.read(self.folder)["version"], "changes": {}, **more}
        self.assertTrue(note_store.update(self.folder, data))
        return note_store.read(self.folder)["parts"]

    def test_break_and_undo(self):
        before = note_store.read(self.folder)["parts"]
        parts = self.put(split=dict(index=0, at=5, speaker="話者2"))
        self.assertEqual([p["text"] for p in parts], ["始めます。", "はい。では次。", "以上です。"])
        self.assertEqual([p["speaker"] for p in parts], ["話者1", "話者2", "話者1"])
        self.assertEqual([(p["start"], p["end"]) for p in parts], [(0, 5), (5, 10), (10, 20)])
        self.assertEqual(parts[1]["cues"], [[3, 5, 6], [7, 7, 10]])
        parts = self.put(split=dict(index=1, at=3, speaker="田中"))
        self.assertEqual([p["speaker"] for p in parts], ["話者1", "話者2", "田中", "話者1"])
        self.assertIn("田中：\nでは次。", note_store.transcript(self.folder))
        parts = self.put(speakers={"3": "鈴木"})
        self.assertEqual(parts[3]["speaker"], "鈴木")
        self.put(join=2)
        parts = self.put(join=1)
        self.assertEqual(parts[0]["text"], before[0]["text"])
        self.assertEqual(parts[0]["cues"], before[0]["cues"])
        self.assertEqual((parts[0]["end"], parts[1]["speaker"]), (10, "鈴木"))

    def test_join_sections_that_were_separate(self):
        self.put(split=dict(index=0, at=5, speaker="話者2"))
        parts = self.put(join=2)  # 分けた後ろ半分に、次の区間をつなげる
        self.assertEqual([p["text"] for p in parts], ["始めます。", "はい。では次。以上です。"])
        self.assertEqual([(p["start"], p["end"], p["speaker"]) for p in parts], [(0, 5, "話者1"), (5, 20, "話者2")])
        self.assertEqual(parts[1]["cues"], [[3, 5, 6], [7, 7, 10], [12, 10, 20]])
        parts = self.put(join=1)
        self.assertEqual([p["text"] for p in parts], ["始めます。はい。では次。以上です。"])
        parts = self.put(changes={"0": parts[0]["text"] + "終わり。"})
        self.assertEqual((len(parts), parts[0]["original"]), (1, "始めます。はい。では次。以上です。"))
        parts = self.put(split=dict(index=0, at=12, speaker="話者3"))
        self.assertEqual([(p["text"], p["start"]) for p in parts][1], ("以上です。終わり。", 10))
        self.assertNotIn("始めます。以上", note_store.transcript(self.folder))

    def test_join_english(self):
        rows = [dict(start=n, end=n + 1, speaker="Speaker 1", original=x) for n, x in enumerate(("So we start.", "Right.", "Yes."))]
        (self.folder / "speakers").write_text(json.dumps(rows))
        self.assertEqual([p["text"] for p in self.put(join=1)], ["So we start. Right.", "Yes."])
        with patch.object(note_store, "LONGEST", 10), self.assertRaises(ValueError):
            self.put(join=1)

    def test_break_in_edited_text(self):
        data = dict(version=note_store.read(self.folder)["version"], changes={"0": "それでは始めます。はい。では次。"})
        note_store.update(self.folder, data)
        parts = self.put(split=dict(index=0, at=9, speaker="話者2"))
        self.assertEqual([p["text"] for p in parts[:2]], ["それでは始めます。", "はい。では次。"])
        self.assertEqual([p["original"] for p in parts[:2]], ["始めます。", "はい。では次。"])
        self.assertEqual(parts[1]["start"], 5)

    def test_wrong_requests(self):
        for more in (
            dict(split=dict(index=0, at=0, speaker="a")),
            dict(split=dict(index=0, at=12, speaker="a")),
            dict(split=dict(index=9, at=1, speaker="a")),
            dict(split=dict(index=0, at=1, speaker="")),
            dict(split=[1]),
            dict(join=0),
            dict(join=2),
        ):
            with self.assertRaises(ValueError):
                note_store.update(self.folder, dict(version="0", changes={}, **more))

    def test_relabel_keeps_old_pair_if_changes_fail(self):
        note_store.update(self.folder, dict(version="0", changes={"1": "手修正"}))
        old = note_store.read(self.folder)
        fresh = [dict(start=0, end=1, speaker="話者2", original="新しい区間", **{"from": 0})]
        swap = note_store.system.swap

        def full(tmp, path):
            if path.name == "changes":
                raise OSError
            swap(tmp, path)

        with patch.object(note_store.system, "swap", full), self.assertRaises(OSError):
            note_store.relabel(self.folder, fresh)
        self.assertEqual(note_store.read(self.folder), old)
        version = note_store.relabel(self.folder, fresh, 42)
        self.assertEqual(note_store.relabel(self.folder, fresh, 42), version)
        note_store.update(self.folder, dict(version=version, changes={"0": "修正"}))
        self.assertEqual(note_store.read(self.folder)["parts"][0]["original"], "新しい区間")

    def test_new_speakers_keep_text_and_names(self):
        data = dict(version="0", changes={"1": "以上でした。"}, speakers={"0": "田中", "1": "田中"})
        note_store.update(self.folder, data)
        fresh = [
            dict(start=0, end=5, speaker="話者1", original="始めます。", **{"from": 0}),
            dict(start=5, end=6, speaker="話者2", original="はい。", **{"from": 0}),
            dict(start=6, end=10, speaker="話者1", original="では次。", **{"from": 0}),
            dict(start=10, end=20, speaker="話者1", original="以上です。", text="以上でした。", **{"from": 1}),
        ]
        note_store.relabel(self.folder, fresh)
        parts = note_store.read(self.folder)["parts"]
        self.assertEqual([p["speaker"] for p in parts], ["田中", "話者2", "田中", "田中"])
        self.assertEqual((parts[0]["refs"], parts[3]["refs"]), (["s1"], ["s2"]))
        self.assertEqual(len({p["refs"][0] for p in parts}), 4)
        self.assertEqual((parts[3]["text"], parts[3]["original"]), ("以上でした。", "以上です。"))

    def test_edited_sections_are_not_cut(self):
        engine = SimpleNamespace(
            sentence_ends=lambda text: [2],
            alignment=lambda *_: {"0": [[2, 6.7, 7.5]], "11": [[2, 17.7, 18.5]]},
            speaker_label=lambda _, a, b: "話者1" if a in (0, 11) else "話者2",
        )
        rows = dict(segments=[[0, 7, 1], [7.5, 11, 2], [11, 18, 1], [18.5, 22, 2]], uncertain=[])
        blocks = [[0, 11, "問？はい。"], [11, 22, "問？はい。"]]
        parts = speakers.split(blocks, rows, engine, None, [1])
        self.assertEqual([(p["from"], p["original"]) for p in parts], [(0, "問？"), (0, "はい。"), (1, "問？はい。")])


class Speakers(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.folder = Path(folder.name)

    def test_offsets_of_reply_spanning_original_chunks(self):
        engine = SimpleNamespace(
            sentence_ends=lambda text: [2],
            alignment=lambda *_: {"0": [[2, 6.7, 7.5]]},
            speaker_label=lambda _, a, b: "話者1" if a == 0 else "話者2",
        )
        parts = speakers.split(
            [[0, 8, "問？はい。"], [8, 11, "可能です。"]],
            dict(segments=[[0, 7, 1], [7.5, 11, 2]], uncertain=[]),
            engine,
            None,
        )
        self.assertEqual([p["original"] for p in parts], ["問？", "はい。可能です。"])
        self.assertEqual(parts[1]["start"], 7.25)
        (self.folder / "result").write_text("[0:00:00]\n問？はい。\n")
        (self.folder / "speakers").write_text(json.dumps(parts))
        version = note_store.update(
            self.folder, dict(version="0", changes={}, speakers={"1": "担当者"})
        )
        note_store.update(self.folder, dict(version=version, changes={"1": "承知。"}))
        self.assertIn("担当者：\n承知。", note_store.transcript(self.folder, False))
        with self.assertRaises(ValueError):
            note_store.update(
                self.folder,
                dict(
                    version=note_store.read(self.folder)["version"],
                    changes={},
                    speakers={"0": "改\n行"},
                ),
            )

    def test_cues_after_merge(self):
        engine = SimpleNamespace(
            sentence_ends=lambda text: [],
            alignment=lambda *_: {"0": [[2, 0, 4]], "5": [[1, 5, 6], [2, 6, 8]]},
            speaker_label=lambda *_: "話者1",
        )
        parts = speakers.split(
            [[0, 4.8, "原文"], [5, 8, "確認"]],
            dict(segments=[[0, 8, 1]], uncertain=[]),
            engine,
            None,
        )
        self.assertEqual(parts[0]["cues"], [[2, 0, 4], [3, 5, 6], [4, 6, 8]])


if __name__ == "__main__":
    unittest.main()
