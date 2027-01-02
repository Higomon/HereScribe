"""架空の会議で、発言の印を付けてから文書ができるまで。"""

import io
import json
import re
import sys
import time
import unittest
from unittest.mock import MagicMock, patch
from zipfile import ZipFile

from . import support
import backup
import formats
import jobs
import meeting_privacy
import note_archive
import note_service
import note_store
import ollama
import reports
import worker


TALK = ("木札の見積は明日です。", "家族旅行は温泉宿でした。", "旅行の前に木札を送ってください。")
TAGS = ["business", "private", "unsure"]
SORT_START = ("1日の録音", "Sort the transcript", "会議の発言を一つずつ", "Classify each meeting turn")


class Tags(unittest.TestCase):
    def setUp(self):
        support.isolate(self)
        self.enterContext(patch.object(ollama, "ensure_local"))
        self.generate = ollama.generate
        self.ai = self.enterContext(patch.object(ollama, "generate", side_effect=self.answer))
        self.answer_text = ("1:B\n2:P\n3:U", "stop")
        self.sorts = []
        self.progress = []
        self.new()

    def new(self, texts=TALK):
        _, data = jobs.register("架空.mp3", 1)
        self.j = jobs.store.get(data["id"])
        self.folder = jobs.directory(self.j)
        body = "\n\n".join(f"[0:00:{i * 10:02}]\n{t}" for i, t in enumerate(texts))
        (self.folder / "result").write_text(body + note_store.DIVIDER + "録音（0:00:30）")
        jobs.complete(self.j)
        self.note = note_service.Note(self.j)

    def answer(self, model, prompt, **opts):
        if prompt.startswith(tuple(meeting_privacy.CHECK.values())):
            rows = {n: dict(work="no", kind="family", quote=text)
                    for n, text in re.findall(r"^#(\d+) [^：\n]*：(.+)$", prompt, re.M)}
            return json.dumps(rows), "stop"
        if prompt.startswith(SORT_START):
            self.sorts.append(prompt)
            if isinstance(self.answer_text, Exception):
                raise self.answer_text
            return self.answer_text
        return "確認 [0:00:00] [0:00:10] [0:00:20]", "stop"

    def make(self, kind="minutes", resort=True, **opts):
        config = dict(formats.find(kind, "ja") or {}, model=support.MODEL)
        config.update(opts)
        config["kind"] = kind
        self.assertEqual(jobs.operate(self.j, "minutes", config, resort), 202)
        jobs.clean_work(self.j)
        jobs.update(self.j, state="running", started=time.time())
        self.progress.clear()
        with (patch.multiple(worker, folder=self.folder, work=self.folder / "work",
                             report=lambda stage, n: self.progress.append((stage, n))),
              patch.object(sys, "argv", ["worker.py", "minutes"]),
              patch.object(reports, "generate", wraps=reports.generate) as generate):
            worker.main()
        jobs.complete(self.j)
        jobs.tidy(self.j)
        return generate.call_args.args[0] if generate.called else None

    def tags(self):
        return [p.get("tag") for p in self.note.read()["parts"]]

    def change(self, ref, tag):
        return self.note.change_tag(self.note.read()["version"], ref, tag)

    def edit(self, **opts):
        return self.note.edit(dict(dict(version=self.note.read()["version"], changes={}), **opts))

    def test_survives_edit(self):
        """@inv INV-TAG-SURVIVES-EDIT 分割、結合、話者、再文字起こし、途中への挿入。"""
        self.make("split")
        self.change("s1", "private")
        self.edit(changes={"0": "木札の見積を来週に。"}, speakers={"1": "星野"})
        self.edit(split=dict(index=0, at=3, speaker="青木"))
        self.assertEqual(self.tags(), ["private"] * 3 + ["unsure"])
        a, b = self.note.read()["parts"][:2]
        self.assertNotEqual(a["refs"], b["refs"])
        for row in (a, b):
            self.assertEqual((row["aiTag"], row["handTag"]), ("business", "private"))
        self.edit(join=1)
        self.assertEqual(self.tags(), ["private", "private", "unsure"])
        self.change("s1", None)
        self.edit(join=1)
        self.assertEqual(self.tags(), ["unsure", "unsure"])
        self.change("s2", "private")  # 結合前の番号でも同じ発言
        fresh = [dict(start=i * 10, end=i * 10 + 10, speaker="話者1", original=text, **{"from": n})
                 for i, (n, text) in enumerate(zip((0, 0, 1), TALK))]
        version = note_store.relabel(self.folder, fresh)
        jobs.update(self.j, version=version)
        self.assertEqual(self.tags(), ["private", None, "unsure"])
        row = dict(start=0, before=TALK[0], after="木札の見積は今週です。", diff=True, edited=False)
        (self.folder / "redo").write_text(json.dumps([row]))
        self.note.use_redo(self.note.redo()["id"], version, [0])
        self.assertEqual(self.tags(), ["private", None, "unsure"])
        self.assertEqual(self.note.read()["parts"][0]["text"], row["after"])
        self.answer_text = ("1:B", "stop")
        self.assertIn(TALK[1], self.make())
        self.assertEqual(self.tags(), ["private", None, "unsure"])
        self.make("split")
        self.assertEqual(self.tags(), ["private", "business", "unsure"])
        self.assertIn(row["after"], self.sorts[-1])
        self.assertIn(TALK[2], self.sorts[-1])
        self.assertNotIn("2. [", self.sorts[-1])

    def test_hand(self):
        """@inv INV-TAG-HAND-WINS 版の競合、基準変更、AI の印に戻す。"""
        formats.save("split", "木札は業務", "ja")
        self.make("split")
        self.make()
        self.assertIn("木札は業務", self.sorts[0])
        old = self.note.read()
        self.change("s2", "business")
        with self.assertRaises(note_service.Stale):
            self.note.change_tag(old["version"], "s1", "private")
        self.assertFalse(note_store.save_tags(self.folder, old, "a" * 64))
        with self.assertRaises(ValueError):
            self.change("s1", "other")
        self.assertIn(TALK[1], self.make("meeting"))
        self.make("split")
        self.assertEqual(len(self.sorts), 1)
        self.assertIn(TALK[1], (self.folder / "business").read_text())
        formats.save("split", "温泉宿は要確認", "ja")
        self.answer_text = ("1:P\n2:U\n3:B", "stop")
        self.make("split")
        self.assertEqual(len(self.sorts), 2)
        self.assertEqual(self.tags(), ["private", "business", "business"])
        self.assertNotIn(TALK[0], self.make())
        self.change("s2", None)
        self.assertEqual(self.tags(), ["private", "unsure", "business"])
        self.assertEqual(len(self.sorts), 2)

    def test_edit_during_sort(self):
        """@inv INV-TAG-HAND-WINS 仕分け中の編集は残し、古い本文の判定は保存しない。"""
        def answer(model, prompt, **opts):
            if prompt.startswith(SORT_START):
                self.edit(changes={"0": "見積を明後日に変更。"}, split=dict(index=0, at=3, speaker="青木"))
                self.change("s2", "business")
            return self.answer(model, prompt, **opts)

        self.ai.side_effect = answer
        with self.assertRaises(SystemExit):
            self.make("split")
        self.assertIn("仕分けの作り直し", (self.folder / "error").read_text())
        self.assertEqual(self.tags(), [None, None, "business", None])

    def test_meeting_rule(self):
        """@inv INV-TAG-TWO-JUDGES 会議と一日の基準を切り替えても、人の印は残る。"""
        for lang, kind in (("ja", "minutes"), ("en", "meeting")):
            self.new()
            self.sorts.clear()
            jobs.update(self.j, language=lang)
            formats.save("split", "custom rule for the day", lang)
            with patch.object(reports, "WINDOW", 16):
                self.answer_text = ("1:B", "stop")
                self.make("split", judge="meeting", template="custom layout")
            stages, values = zip(*self.progress)
            self.assertEqual(stages.count("業務とプライベートを仕分け中"), 3)
            self.assertEqual(list(values), sorted(values))
            self.assertEqual(len(self.sorts), 3)
            for prompt in self.sorts:
                self.assertTrue(prompt.startswith(reports.MEETING_SORT[lang].partition("{body}")[0]))
                self.assertNotIn("custom rule for the day", prompt)
                self.assertNotIn("custom layout", prompt)
            meeting = self.note.read()["tagRule"]
            self.change("s2", "private")
            self.edit(changes={"0": "見積を訂正します。"})
            self.make(kind, template="custom layout")
            self.make("meeting" if kind == "minutes" else "minutes")
            self.make("split", judge="meeting", template="different")
            self.assertEqual(len(self.sorts), 3)
            self.assertEqual(self.note.read()["tagRule"], meeting)
            self.answer_text = ("1:P\n2:U\n3:B", "stop")
            self.make("split", template="custom rule for the day")
            self.assertEqual(len(self.sorts), 4)
            self.assertIn("custom rule for the day", self.sorts[-1])
            self.assertNotEqual(self.note.read()["tagRule"], meeting)
            self.assertEqual(self.tags(), ["private", "private", "business"])
            self.assertEqual(self.note.read()["parts"][1]["aiTag"], "unsure")
            self.make("split", judge="day", template="custom rule for the day")
            body = self.make(kind)
            self.assertIn(TALK[2], body)
            self.assertNotIn(TALK[1], body)
            self.assertEqual(len(self.sorts), 4)
            self.answer_text = ("1:B\n2:U\n3:P", "stop")
            self.make("split", judge="meeting")
            self.assertEqual(len(self.sorts), 5)
            self.assertEqual(self.tags(), ["business", "private", "private"])
            self.assertEqual(self.note.read()["tagRule"], meeting)
            self.assertTrue(self.ai.call_args.kwargs["as_json"])
        with self.assertRaises(ValueError):
            self.make("split", judge="other")

    def test_meeting_replies(self):
        """@inv INV-TAG-OLD-SAME 一日の仕分けと違い、会議では両側とも私的な相づちだけ外す。"""
        for marks, expected in (("PNNP", "PPPP"), ("BNP", "BUP"), ("PNB", "PUB"),
                                ("PN", "PU"), ("NP", "UP"), ("BNB", "BBB"), ("PUP", "PUP")):
            rows = [dict(start=i, end=i+1, text="はい。" if m == "N" else "話題") for i, m in enumerate(marks)]
            self.answer_text = ("\n".join(f"{i}:{m}" for i, m in enumerate(marks, 1)), "stop")
            result = reports.sort_parts(rows, dict(judge="meeting", model="m"), lambda *_: None)
            self.assertEqual(result, [reports.MARKS[m] for m in expected])
        rows = [dict(start=i, end=i+1, text=t) for i, t in enumerate(("仕事", "はい", "私用"))]
        self.assertEqual(reports.settle(rows, ["business", None, "private"]), ["business", "private", "private"])
        self.assertEqual(reports.settle_meeting(rows, ["business", "private", "private"]), ["business", "unsure", "private"])
        rows[2]["start"] += reports.GAP + 1
        self.assertEqual(reports.settle_meeting(rows, ["private", None, "private"]), ["private", "unsure", "private"])

    def test_confirm_private(self):
        """@inv INV-TAG-MECHANICAL 会議用の P だけをまとめて確かめ、仕事や根拠のないものは戻す。"""
        for lang in ("ja", "en"):
            parts = [dict(start=i, text=text) for i, text in enumerate(
                ("議題", "父の誕生日", "うちの商品も好き", "温泉が有名", "ええと", "議題に戻る", "休日の散歩", "前の印"))]
            parts[-1]["tag"] = "private"
            rows = {
                "1": dict(kind="meal", work="no", quote="議題"),
                "2": dict(kind="family", work="no", quote="誕生日"),
                "3": dict(kind="meal", work="yes", quote="好き"),
                "4": dict(kind="none", work="no", quote="温泉"),
                "5": dict(kind="home", work="unclear", quote="ええと"),
                "7": dict(kind="leisure", work="no", quote="父の誕生日"),
            }
            progress = []
            with patch.object(ollama, "generate", side_effect=[
                    ("1:B\n2:P\n3:P\n4:P\n5:P\n6:U\n7:P", "stop"),
                    (json.dumps(rows), "stop")]) as ai:
                tags = reports.sort_parts(parts, dict(judge="meeting", model="m"), lambda _, n: progress.append(n), lang)
            self.assertEqual(tags, ["business", "private"] + ["unsure"] * 5 + ["private"])
            self.assertEqual(progress, sorted(progress))
            self.assertEqual(ai.call_count, 2)
            check = ai.call_args
            self.assertEqual(check.kwargs["as_json"]["required"], ["2", "3", "4", "5", "7"])
            self.assertTrue(check.args[1].startswith(meeting_privacy.CHECK[lang]))
            for p in parts:
                self.assertEqual(check.args[1].count(p["text"] + "\n"), 1 if p is not parts[-1] else 0)
            self.assertIn("前の印", check.args[1])

    def test_confirmation_failure(self):
        """@inv INV-TAG-FAIL-OPEN 欠番、重複、途中切れ、壊れた判定。接続失敗と中止は伝える。"""
        parts = [dict(start=i, text=t) for i, t in enumerate(("家で休む", "海で泳ぐ"))]
        opts = dict(judge="meeting", model="m")
        row = json.dumps(dict(kind="home", work="no", quote="家で休む"))
        valid = '{"1":' + row + '}'
        for result, first in (((valid, "stop"), "private"), ((valid, "length"), "unsure"),
                              (('{"1":' + row + ',"1":' + row + '}', "stop"), "unsure"),
                              (('{"1":{"kind":"home","quote":"家で休む"}}', "stop"), "unsure"),
                              (('{"1":{"work":"no","quote":"家で休む"}}', "stop"), "unsure"),
                              (("bad", "stop"), "unsure")):
            with patch.object(ollama, "generate", side_effect=[("1:P\n2:P", "stop"), result]):
                self.assertEqual(reports.sort_parts(parts, opts, lambda *_: None), [first, "unsure"])
        for message in ("", "Ollama に接続できません。"):
            with (patch.object(ollama, "generate", side_effect=[("1:P\n2:B", "stop"), ollama.OllamaError(message)]),
                  self.assertRaises(ollama.OllamaError) as error):
                reports.sort_parts(parts, opts, lambda *_: None)
            self.assertEqual(str(error.exception), message)

    def test_confirmation_scope(self):
        """@inv INV-TAG-ONCE 一日用、印の再利用、P なしでは再確認しない。長い候補はまとめて聞く。"""
        parts = [dict(start=i, text="自宅で食事") for i in range(70)]
        for judge, mark in (("day", "P"), ("meeting", "B")):
            self.answer_text = ("\n".join(f"{i+1}:{mark}" for i in range(len(parts))), "stop")
            self.ai.reset_mock()
            tags = reports.sort_parts(parts, dict(judge=judge, model="m", template="rule"), lambda *_: None)
            self.assertEqual(tags, [reports.MARKS[mark]] * len(parts))
            self.assertEqual(self.ai.call_count, 1)
        self.answer_text = ("\n".join(f"{i+1}:P" for i in range(len(parts))), "stop")
        self.ai.reset_mock()
        progress = []
        tags = reports.sort_parts(parts, dict(judge="meeting", model="m"), lambda _, n: progress.append(n))
        self.assertEqual(tags, ["private"] * len(parts))
        self.assertEqual(self.ai.call_count, 4)
        self.assertEqual(progress, sorted(progress))
        parts[0]["tag"] = "private"
        self.answer_text = ("1:B", "stop")
        self.ai.reset_mock()
        self.assertEqual(reports.sort_parts(parts[:2], dict(judge="meeting", model="m"), lambda *_: None),
                         ["private", "business"])
        self.assertEqual(self.ai.call_count, 1)

    def test_once(self):
        """@inv INV-TAG-ONCE 両様式で使い回し、追加分だけ前後を見せて聞く。"""
        with patch.object(reports, "WINDOW", 16):
            self.answer_text = ("1:B", "stop")
            self.make("split")
        stages, values = zip(*self.progress)
        self.assertEqual(stages.count("業務とプライベートを仕分け中"), 3)
        self.assertEqual(list(values), sorted(values))
        self.edit(changes={"1": "私の旅先は雪国です。"})
        with patch.object(reports, "sort_parts") as sort:
            self.make("meeting")
            self.make()
            self.make("split")
            self.make("workday")
            sort.assert_not_called()
        self.assertEqual(len(self.sorts), 3)
        row = dict(id=1, place=0, time=9, end=10, text="新しい話", heard=1)
        (self.folder / "doubts").write_text(json.dumps([row]))
        self.note.use_doubt(1, self.note.read()["version"])
        self.assertEqual(self.tags(), ["business", None, "business", "business"])
        for kind in ("minutes", "meeting"):
            self.assertIn("新しい話", self.make(kind))
        self.assertNotIn("新しい話", self.make("workday", resort=False))
        self.assertIn("新しい話", self.note.report("unsure").decode())
        self.assertIsNone(self.tags()[1])
        self.assertEqual(len(self.sorts), 3)
        with patch.object(reports, "WINDOW", 10):
            self.make("split")
        self.assertEqual(len(self.sorts), 4)
        for text in (TALK[0], "新しい話", "雪国"):
            self.assertIn(text, self.sorts[-1])
        self.assertNotIn("2. [", self.sorts[-1])

    def test_mechanical(self):
        """@inv INV-TAG-MECHANICAL 人の印だけで抜き出し、時刻、資料、聞き違い、除外数も照合。"""
        for i, tag in enumerate(TAGS, 1):
            self.change(f"s{i}", tag)
        row = dict(id=1, place=len(TALK[0] + TALK[1]), time=20, end=30, review="cough")
        (self.folder / "doubts").write_text(json.dumps([row]))
        pages = ["木札の見積　星砂工房\n家族の温泉宿"]
        with patch.object(worker.Materials, "pages", return_value=pages):
            body = self.make("meeting", template="時刻を付ける")
        sent = "".join(c.args[1] for c in self.ai.call_args_list)
        self.assertIn("星砂工房", sent)
        self.assertNotIn("温泉宿", sent)
        result = (self.folder / "meeting").read_text()
        self.assertIn("[0:00:20]", result)
        self.assertNotIn("[0:00:10]", result)
        self.assertIn(reports.UNHEARD["ja"][0].format(TALK[2]), body)
        self.assertIn(TALK[0], body)
        self.assertNotIn(TALK[1], body)
        for kind in ("minutes", "meeting"):
            self.assertEqual(self.make(kind, template="短く"), body)
            record = self.j["records"][kind]
            self.assertEqual(record["excluded"], 1)
            self.assertNotIn("温泉宿", str(record))
        self.assertFalse(self.sorts)
        self.change("s1", "private")
        self.change("s3", "private")
        self.assertIsNone(self.make())
        self.assertEqual((self.folder / "minutes").read_text(), reports.nothing("business"))
        self.assertEqual(self.j["records"]["minutes"]["excluded"], 3)

    def test_unsure(self):
        """@inv INV-TAG-UNSURE-STAYS 雑談中の頼みごとは未分類のまま渡す。"""
        self.make("split", judge="meeting")
        for kind in ("minutes", "meeting"):
            body = self.make(kind)
            self.assertEqual(self.tags(), TAGS)
            self.assertEqual(body, f"[0:00:00]\n{TALK[0]}\n\n[0:00:20]\n{TALK[2]}")
        self.assertEqual(len(self.sorts), 1)
        self.make("split", judge="meeting")
        for text, tag in zip(TALK, TAGS):
            self.assertIn(text, (self.folder / tag).read_text())
        self.edit(changes={"0": "見積を改訂します。"})
        self.assertIn("改訂", self.make("workday", resort=False))
        self.assertIn("改訂", (self.folder / "business").read_text())
        self.assertEqual(len(self.sorts), 1)

    def test_fail_open(self):
        """@inv INV-TAG-FAIL-OPEN 途中切れや壊れた答えを私用にしない。中止・接続失敗は伝える。"""
        for answer in (("1:P\n2:P", "length"), ("1:P!!\n2:P\n2:B", "stop"), ("・1:P\n2:P\n2:P", "stop")):
            self.new()
            self.answer_text = answer
            self.make("split", judge="meeting")
            body = self.make()
            self.assertEqual(self.tags(), ["unsure"] * 3)
            self.assertEqual(body, note_store.transcript(self.folder, False))
        self.new(("私用", "はい。", "私用"))
        self.answer_text = ("1:P\n3:P", "stop")
        self.make("split", judge="meeting")
        self.assertIn("はい。", self.make())
        self.assertEqual(self.tags(), ["private", "unsure", "private"])
        for message in ("", "Ollama に接続できません。"):
            self.new()
            self.answer_text = ollama.OllamaError(message)
            with self.assertRaises(SystemExit):
                self.make("split", judge="meeting")
            self.assertEqual((self.folder / "error").read_text(), message)
            self.assertFalse((self.folder / "minutes").exists())

    def test_sort_error_preserves_tags(self):
        """@inv INV-TAG-FAIL-OPEN 通信や応答の失敗は伝え、仕分けの一覧・各タブ・印を残す。"""
        def response(status, body):
            reply = MagicMock()
            reply.__enter__.return_value = reply
            reply.status = status
            reply.read.return_value = body
            return reply

        for judge, check, status, body, message in (
            ("day", False, 404, b"", "404"),
            ("meeting", False, 500, b"", "500"),
            ("meeting", True, 500, b"", "500"),
            ("meeting", True, 200, b"bad", "接続できません"),
            ("day", False, 200, b"[]", "応答を読めません"),
        ):
            with self.subTest(judge=judge, check=check, status=status):
                self.new()
                self.make("split", judge="meeting" if judge == "day" else "day")
                self.change("s3", "unsure")
                files = [self.folder / k for k in ("changes", "split", *reports.PARTS)]
                before = [f.read_bytes() for f in files]
                replies = [response(status, body)]
                if check:
                    first = dict(response="1:P\n2:B\n3:U", done_reason="stop")
                    replies.insert(0, response(200, json.dumps(first).encode()))
                with (patch.object(ollama, "generate", self.generate),
                      patch.object(ollama.http.client, "HTTPConnection") as conn,
                      self.assertRaises(SystemExit) as error):
                    conn.return_value.getresponse.side_effect = replies
                    self.make("split", judge=judge)
                self.assertEqual(error.exception.code, 3)
                self.assertIn(message, (self.folder / "error").read_text())
                self.assertEqual([f.read_bytes() for f in files], before)
                self.assertFalse((self.folder / "work/sorted").exists())

    def test_sort_program_error(self):
        """@inv INV-TAG-FAIL-OPEN 判定や再確認の処理の誤りを未分類に置き換えない。"""
        self.enterContext(patch.object(worker, "folder", self.folder))
        for prefix in ([], [("1:P\n2:B\n3:U", "stop")]):
            for error in (TypeError, RuntimeError, ValueError):
                self.ai.side_effect = [*prefix, error("判定失敗")]
                with self.assertRaises(error):
                    worker.tag_parts(self.note.read(), dict(judge="meeting", model="m"), "ja", False)
                self.assertEqual(self.tags(), [None] * 3)

    def test_day_replies(self):
        """@inv INV-TAG-OLD-SAME 一日用の読み取りと相づちの扱いを 0.1.37 に合わせる。"""
        parts = [dict(start=i, text=t) for i, t in enumerate(("木札の見積", "家族旅行", "依頼", "はい。"))]
        # c0bea94 の sort_parts に同じ発言と応答を渡した結果。
        for text, reason, expected in (
            ("・1：B （見積）\n* 2 : P 私用\n3:U\n4:N", "stop", "BPUU"),
            ("1:B\n2:P\n3:", "length", "BPUU"),
            ("1:B\n1:B\n2:P\n2:B\n3:U\n4:U", "stop", "BUUU"),
            ("1:B\n3:P\n9:B", "stop", "BUPP"),
            ("1:P\n2:P\n3:B\n4:B\n4:P", "stop", "PPBB"),
        ):
            with self.subTest(text=text):
                self.answer_text = (text, reason)
                opts = dict(judge="day", template="基準", model="m")
                marks = reports.sort_parts(parts, opts, lambda *_: None)
                self.assertEqual(marks, [reports.MARKS[m] for m in expected])

    def test_on_request(self):
        """@inv INV-TAG-ON-REQUEST 旧版で仕分けた場合も、印がなければ元の依頼と進捗。"""
        whole = note_store.transcript(self.folder, False)
        with patch.object(reports, "sort_parts") as sort:
            for kind in ("minutes", "meeting"):
                for template in (reports.DEFAULTS[kind], "短い様式"):
                    self.new()
                    self.ai.reset_mock()
                    stages = []
                    options = reports.settings(dict(kind=kind, model=support.MODEL, template=template))
                    expected = reports.generate(whole, options, lambda *a: stages.append(a))
                    calls = list(self.ai.call_args_list)
                    for old in (False, True):
                        if old:
                            (self.folder / "split").write_text("旧一覧")
                            jobs.update(self.j, records=dict(split=dict(version="0", finished=1, model="m")))
                        self.ai.reset_mock()
                        self.assertEqual(self.make(kind, template=template), whole)
                        self.assertEqual(self.ai.call_args_list, calls)
                        self.assertEqual(self.progress, stages)
                        self.assertEqual((self.folder / kind).read_text(), expected)
                        self.assertFalse((self.folder / "changes").exists())
                        self.assertNotIn("excluded", self.j["records"][kind])
            sort.assert_not_called()

    def test_tabs(self):
        """@inv INV-TAG-MECHANICAL 印からタブを更新し、未分類・追加分も議事録と一致。"""
        self.make("split", judge="meeting")
        before = self.note.read()
        self.ai.reset_mock()
        self.change("s2", "business")
        self.assertNotIn("private", self.j["records"])
        self.assertFalse((self.folder / "private").exists())
        self.assertIn(TALK[1], self.note.report("business").decode())
        self.change("s1", "private")
        with self.assertRaises(note_service.Stale):
            self.note.rebuild_split(before["version"])
        self.note.rebuild_split(self.note.read()["version"])
        self.ai.assert_not_called()
        self.assertEqual(self.note.read()["tagRule"], before["tagRule"])
        body = self.make()
        for text, tag in zip(TALK, ("private", "business", "unsure")):
            self.assertIn(text, self.note.report(tag).decode())
            self.assertEqual(text in body, tag != "private")
        self.assertEqual(len(self.sorts), 1)

    def test_tag_request(self):
        """@inv INV-TAG-UNSAVED @inv INV-TAG-UNDO 受付で版と端末を照合し、手直しと印を残す。"""
        from . import test_remote

        phone = test_remote.Remote()
        self.addCleanup(phone.doCleanups)
        phone.url = support.serve(self)
        test_remote.on()
        self.make("split", judge="meeting")
        path = "/jobs/" + self.j["id"]
        cookie = phone.local_cookie()
        note = json.loads(phone.local("GET", path + "/note", Cookie=cookie).data)
        self.assertEqual(note["tagJudge"], "meeting")
        payload = dict(version=note["version"], ref="s2", tag="business")
        self.assertEqual(phone.call("PUT", path + "/tag", payload).status, 401)
        edit = dict(version=note["version"], changes={"1": "旅先の木札の見積です。"})
        updated = phone.local("PUT", path + "/note", edit, Cookie=cookie)
        self.assertEqual(updated.status, 200)
        self.assertEqual(phone.local("PUT", path + "/tag", payload, Cookie=cookie).status, 409)
        payload.update(version=json.loads(updated.data)["version"])
        mobile = phone.pair()
        reply = phone.call("PUT", path + "/tag", payload, Cookie=mobile)
        self.assertEqual(reply.status, 200)
        self.assertEqual(set(json.loads(reply.data)), {"version"})
        self.assertEqual(self.tags(), ["business", "business", "unsure"])
        undo = dict(payload, version=json.loads(reply.data)["version"], tag=None)
        for bad in (dict(undo, tag="bad"), dict(undo, ref="x"), dict(version=undo["version"], ref="s2")):
            self.assertEqual(phone.local("PUT", path + "/tag", bad, Cookie=cookie).status, 400)
        jobs.update(self.j, state="running")
        self.assertEqual(phone.local("PUT", path + "/tag", undo, Cookie=cookie).status, 409)
        jobs.update(self.j, state="done")
        self.assertEqual(phone.local("PUT", path + "/tag", undo, Cookie=cookie).status, 200)
        self.assertEqual(self.tags(), TAGS)
        self.assertIn(edit["changes"]["1"], self.note.report("private").decode())
        jobs.operate(self.j, "delete")
        self.assertEqual(phone.local("PUT", path + "/tag", undo, Cookie=cookie).status, 404)

    def test_tag_documents(self):
        """@inv INV-TAG-VISIBLE @inv INV-TAG-STALE @inv INV-TAG-SAME-TABS 除外数と再作成。"""
        self.make("split")
        self.assertEqual(self.note.read()["tagJudge"], "day")
        for kind in ("minutes", "meeting"):
            self.make(kind)
            out = jobs.info(self.j)["outputs"][kind]
            self.assertEqual(out["excluded"], 1)
            self.assertFalse(out["stale"])
        self.change("s2", "business")
        for kind in ("minutes", "meeting"):
            self.assertTrue(jobs.info(self.j)["outputs"][kind]["stale"])
            self.assertIn(TALK[1], self.make(kind))
            self.assertIn(TALK[1], self.note.report("business").decode())
            out = jobs.info(self.j)["outputs"][kind]
            self.assertEqual(out["excluded"], 0)
            self.assertFalse(out["stale"])
        self.assertEqual(len(self.sorts), 1)

    def test_old(self):
        """@inv INV-TAG-OLD-SAME 印のない旧ノート、対象外、片側だけ、自動作成。"""
        self.assertEqual(self.tags(), [None] * 3)
        self.assertFalse((self.folder / "changes").exists())
        whole = note_store.transcript(self.folder, False)
        for kind in ("summary", "actions", "report", "custom-1234567890abcdef"):
            self.assertEqual(self.make(kind, template="短く", name="独自の記録"), whole)
        self.assertFalse(self.sorts)
        self.make("split")
        self.assertEqual(self.tags(), TAGS)
        self.assertEqual(self.make("summary"), whole)
        for kind, chosen in (("workday", 0), ("homeday", 1), ("minutes", 0)):
            opts = dict(source="business") if kind == "minutes" else {}
            body = self.make(kind, **opts)
            self.assertIn(TALK[chosen], body)
            self.assertNotIn(TALK[1 - chosen], body)
            self.assertNotIn(TALK[2], body)
        self.assertEqual(len(self.sorts), 1)
        self.new()
        formats.save("split", "一日の判定基準", "ja")
        self.assertIn(TALK[0], self.make("workday"))
        self.assertIn("一日の判定基準", self.sorts[-1])
        self.assertEqual(self.tags(), TAGS)
        self.assertEqual(len(self.sorts), 2)

    def test_kept(self):
        """@inv INV-TAG-KEPT ノートの写しとバックアップ。旧形式も読み、壊れた印は拒否。"""
        old = self.note.archive("0")
        self.make("split")
        self.change("s2", "business")
        self.edit(split=dict(index=1, at=4, speaker="青木"))
        self.make()
        raw = self.note.archive(self.j["version"])
        self.assertEqual(json.loads(raw)["format"], "voice-note/1")
        broken = json.loads(raw)
        broken["parts"][0]["tags"] = ["private", "bad"]
        with self.assertRaises(ValueError):
            note_archive.unpack(json.dumps(broken).encode())
        stream = io.BytesIO()
        with ZipFile(stream, "w") as z:
            row = backup.add(z, self.j, 1, False)
        jobs.operate(self.j, "delete")
        jobs.tick()
        with ZipFile(stream) as z:
            self.assertEqual(backup.bring(z, row), "silent")
        code, copy = jobs.import_note(note_archive.unpack(raw))
        self.assertEqual(code, 201)
        for key in (copy["id"], self.j["id"]):
            j = jobs.store.get(key)
            self.assertEqual(j["records"]["minutes"]["excluded"], 0)
            note = note_service.Note(j).read()
            self.assertEqual([p["tag"] for p in note["parts"]], ["business"] * 3 + ["unsure"])
            self.assertTrue(note["tagRule"])
            for p in note["parts"][1:3]:
                self.assertEqual((p["aiTag"], p["handTag"]), ("private", "business"))
        code, view = jobs.import_note(note_archive.unpack(old))
        self.assertEqual(code, 201)
        self.assertFalse(any(p.get("tag") for p in note_service.Note(jobs.store.get(view["id"])).read()["parts"]))
