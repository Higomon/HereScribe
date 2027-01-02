"""AI エージェントの道具で、画面と同じ操作ができ、本文などが返事に漏れないこと。本物の受付を動かす。"""

import io
import json
import os
from pathlib import Path
import re
import time
import unittest
from unittest.mock import patch
import wave

from . import support
import agent_base
import agent_files
import auto
import connect
import formats
import jobs
import mail
import mcp
import note_store
import recorder_watch
import redo
import reports
import system
import taking

SECRET = "患者は山田さん"
WORD = "秘密の用語"
NAME = "患者A"
TITLE = "新しい題"
RAW = f"[0:00:00]\n始めます。{SECRET}です。はい、どうぞ。\n\n[0:00:20]\n次の議題です。\n\n―――\n録音（0:00:30）\n"
ROWS = [
    dict(start=0, end=12, speaker="話者1", original=f"始めます。{SECRET}です。", cues=[[5, 0, 4], [15, 5, 12]]),
    dict(start=12, end=20, speaker="話者2", original="はい、どうぞ。"),
    dict(start=20, end=30, speaker="話者1", original="次の議題です。"),
]


def wav(seconds=30):
    audio = io.BytesIO()
    with wave.open(audio, "wb") as f:
        f.setparams((1, 2, 16000, 0, "NONE", ""))
        f.writeframes(bytes(seconds * 32000))
    return audio.getvalue()


class Base(unittest.TestCase):
    def setUp(self):
        self.root = support.isolate(self)
        support.start(self, connect, HOST=support.serve(self).removeprefix("http://"))
        name = support.server.Handler.cookie_name
        cookie = name(type("Local", (), dict(away=lambda s: False))())
        support.start(self, connect, enter=lambda: f"{cookie}={support.server.session}")
        support.start(self, support.server.ollama, default=lambda *a: support.MODEL)
        support.start(self, support.server, local_models=lambda fresh=False: [dict(name=support.MODEL, size=1)])
        jobs.shutil.disk_usage.return_value.total = 4 * 10**12
        self.out = self.root / "out"
        self.out.mkdir()

    def use(self, name, /, **arguments):
        message = dict(jsonrpc="2.0", id=7, method="tools/call", params=dict(name=name, arguments=arguments))
        result = mcp.answer(message)["result"]
        said = result["content"][0]["text"]
        for secret in (SECRET, WORD, NAME, TITLE):
            self.assertNotIn(secret, said)
        return result["isError"], json.loads(said)

    def good(self, name, /, **arguments):
        failed, answer = self.use(name, **arguments)
        self.assertFalse(failed, (name, answer))
        return answer

    def agree(self, name, /, **arguments):
        """消えるものの説明を受けてから、合い言葉を付けて頼み直す。"""
        code = re.search(r"confirm (\w{8})\.", self.bad(name, **arguments))[1]
        self.bad(name, **arguments, confirm="0" * 8)
        return self.good(name, **arguments, confirm=code)

    def bad(self, name, /, **arguments):
        failed, answer = self.use(name, **arguments)
        self.assertTrue(failed, (name, answer))
        return answer["error"]


@unittest.skipUnless(support.HAS_FFMPEG, "ffmpeg が必要")
class Notes(Base):
    def setUp(self):
        super().setUp()
        self.key = self.note()
        self.job = jobs.store.items[self.key]
        self.folder = jobs.directory(self.job)

    def note(self):
        data = wav()
        _, made = jobs.register(NAME + ".wav", len(data), corrector=support.MODEL)
        j = jobs.store.items[made["id"]]
        self.assertEqual(jobs.upload(j, io.BytesIO(data), len(data)), 200)
        folder = jobs.directory(j)
        (folder / "result").write_text(RAW)
        (folder / "speakers").write_text(json.dumps(ROWS))
        jobs.complete(j)
        jobs.update(j, state="done", finished=time.time())
        return j["id"]

    def parts(self):
        return note_store.read(self.folder)["parts"]

    def test_misrecognitions_never_add_or_remove_words(self):
        import note_service

        marks = [dict(id=0, place=1, time=1.25, end=3.75, review="cough"),
                 dict(id=1, place=2, time=3, text=SECRET)]
        (self.folder / "doubts").write_text(json.dumps(marks))
        before = self.parts()
        tool = "possible_misrecognitions"
        self.assertEqual(self.good(tool, id=self.key)["marks"],
                         [dict(mark=0, at_seconds=1.25, end_seconds=3.75, reason="cough")])
        self.assertEqual(self.good("possible_gaps", id=self.key)["marks"], [dict(mark=1, at_seconds=3)])
        self.bad("possible_gaps", id=self.key, action="add", mark=0)
        self.bad(tool, id=self.key, action="add")
        self.bad(tool, id=self.key, action="dismiss", mark=1)
        with self.assertRaises(note_service.Stale):
            note_service.Note(self.job).use_doubt(0, note_store.read(self.folder)["version"])
        self.agree(tool, id=self.key, action="dismiss", mark=0)
        self.assertEqual(self.good(tool, id=self.key)["marks"], [])
        self.assertEqual(json.loads((self.folder / "doubts").read_text()), marks[1:])
        self.assertEqual(self.parts(), before)

    def test_status_tells_when_and_what_is_left(self):
        self.assertIn("received", self.good("status", id=self.key))
        jobs.update(self.job, plan=[dict(kind="summary")])
        start = time.monotonic()
        self.assertEqual(self.good("status", id=self.key, wait_seconds=1)["documents_left"], 1)
        self.assertGreater(time.monotonic() - start, 0.9)  # 文字起こしだけ済んでも、終わりとみなさない

    def test_text_is_corrected_without_being_shown(self):
        self.assertEqual(self.good("replace_text", id=self.key, find="議題", replace="話題")["replaced"], 1)
        self.assertEqual(self.parts()[2]["text"], "次の話題です。")
        self.assertEqual(self.good("replace_text", id=self.key, find="ない語", replace="x")["replaced"], 0)
        self.bad("replace_text", id=self.key, find="", replace="x")
        self.bad("replace_text", id=self.key, find=SECRET, replace=SECRET)  # 本文にあるかを探る使い方をさせない
        self.bad("replace_text", id=self.key, find="次の", replace="")
        self.agree("replace_text", id=self.key, find="次の", replace="")
        self.assertEqual(self.parts()[2]["text"], "話題です。")

    def test_missing_speech(self):
        (self.folder / "doubts").write_text(json.dumps([dict(id=1, place=21, time=16.5, text="ええ。"), dict(id=2, place=28, time=26, text="以上。")]))
        self.assertEqual(self.good("possible_gaps", id=self.key)["marks"], [dict(mark=1, at_seconds=16.5), dict(mark=2, at_seconds=26)])
        self.good("possible_gaps", id=self.key, action="add", mark=1)
        self.assertIn("ええ。", self.parts()[1]["text"] + self.parts()[0]["text"])
        self.bad("possible_gaps", id=self.key, action="dismiss")
        self.agree("possible_gaps", id=self.key, action="dismiss")
        self.assertEqual(self.good("possible_gaps", id=self.key)["marks"], [])

    def test_omitted_audio(self):
        rows = [dict(id=1, place=0, time=16.5, end=18, text=SECRET, heard=2), dict(id=2, place=0, time=0, end=1, text="以上。", heard=1)]
        (self.folder / "doubts").write_text(json.dumps(rows))
        self.assertEqual(self.good("possible_gaps", id=self.key)["marks"], [])
        self.assertEqual(self.good("omitted_audio", id=self.key)["marks"][0], dict(mark=1, at_seconds=16.5, end_seconds=18, heard=2))
        self.bad("omitted_audio", id=self.key, action="add")
        i = self.good("omitted_audio", id=self.key, action="add", mark=1)["section"] - 1
        self.assertEqual((self.parts()[i]["text"], self.parts()[i]["start"]), (SECRET, 16.5))
        self.bad("omitted_audio", id=self.key, action="dismiss")
        self.agree("omitted_audio", id=self.key, action="dismiss")
        self.assertEqual(self.good("omitted_audio", id=self.key)["marks"], [])

    def test_making_a_document_again_needs_agreement(self):
        (self.folder / "summary").write_text("古い要約")
        jobs.update(self.job, records=dict(summary=dict(name="要約", model="m", version="0", finished=1)))
        self.bad("create_document", id=self.key, kind="summary")
        self.bad("create_document", id=self.key, kind="actions", model="none:x")
        saved = self.good("save", id=self.key, folder=str(self.out), kinds=["summary"])
        self.assertEqual((saved["saved"], len(list(self.out.iterdir()))), (["summary"], 1))
        self.bad("save", id=self.key, folder=str(self.out), kinds=["business"])
        self.good("replace_text", id=self.key, find="議題", replace="話題")
        self.assertEqual(self.good("status", id=self.key)["out_of_date"], ["summary"])
        self.agree("create_document", id=self.key, kind="summary")

    def test_documents_can_be_corrected_and_deleted(self):
        rows = dict(summary="古い要約", split="仕分け", business="業務", private="私用", unsure="迷い")
        for kind, text in rows.items():
            (self.folder / kind).write_text(text)
        jobs.update(self.job, records={k: dict(name=k, model="m", version="0", finished=1) for k in rows})
        file = self.out.parent / "直した要約.txt"
        file.write_text("新しい要約\n", encoding="utf-8")
        self.bad("edit_document", id=self.key, kind="minutes", file=str(file))  # 作っていない
        self.bad("edit_document", id=self.key, kind="summary", file=str(file.with_suffix(".md")))
        for kind in ("split", "business"):
            self.bad("edit_document", id=self.key, kind=kind, file=str(file))
        self.agree("edit_document", id=self.key, kind="summary", file=str(file))
        self.assertEqual((self.folder / "summary").read_text().strip(), "新しい要約")
        self.bad("delete_document", id=self.key, kind="private")  # 仕分けと一緒にしか消せない
        self.agree("delete_document", id=self.key, kind="summary")
        self.agree("delete_document", id=self.key, kind="split")
        self.assertFalse(jobs.info(self.job)["outputs"])
        self.assertTrue((self.folder / "result").exists())

    def test_speakers(self):
        self.assertEqual(self.good("rename_speaker", id=self.key, current_name="話者1", new_name="司会")["changed_sections"], 2)
        self.good("rename_speaker", id=self.key, at_seconds=13, new_name="客")
        self.assertEqual([p["speaker"] for p in self.parts()], ["司会", "客", "司会"])
        self.bad("rename_speaker", id=self.key, current_name="いない", new_name="x")
        self.bad("rename_speaker", id=self.key, new_name="x")
        self.bad("rename_speaker", id=self.key, at_seconds=300, new_name="x")  # 録音の外
        self.good("separate_speakers", id=self.key, speakers=2)
        self.assertEqual((self.job["kind"], self.job["voices"], self.job["state"]), ("voices", 2, "queued"))
        self.good("control_work", id=self.key, action="stop")
        self.assertEqual(self.job["state"], "stopped")
        self.good("control_work", id=self.key, action="restart")
        self.assertEqual(self.job["state"], "queued")

    def test_sections(self):
        self.good("edit_section", id=self.key, action="split", at_seconds=5, speaker="客")
        self.assertEqual([p["text"] for p in self.parts()][:2], ["始めます。", f"{SECRET}です。"])
        self.assertEqual(self.parts()[1]["speaker"], "客")
        self.good("edit_section", id=self.key, action="join", at_seconds=5)
        self.assertEqual(len(self.parts()), 3)
        self.bad("edit_section", id=self.key, action="join", at_seconds=0)
        self.bad("edit_section", id=self.key, action="split", at_seconds=0)
        self.bad("edit_section", id=self.key, action="split", at_seconds=25)  # 文字ごとの時刻がない

    def tagged(self, judge):
        note = note_store.read(self.folder)
        # 仕分け後に足した最後の区間には、まだ印がない。
        for p, tag in zip(note["parts"], ["business", "private"]):
            note_store.set_tags(p, tag, None)
        rule = reports.tag_rule(dict(judge=judge, template=reports.DEFAULTS["split"]), "ja")
        self.assertTrue(note_store.save_tags(self.folder, note, rule))

    def test_split_judge(self):
        """画面と道具の初めの選択は同じ。受付に直接頼んで省いたときは一日用。"""
        path = f"/jobs/{self.key}"
        cookie = connect.enter()

        def check(expected, **options):
            if not options:
                self.assertEqual(json.loads(agent_base.ask(cookie, "GET", path + "/note"))["defaultJudge"], expected)
            self.good("create_document", id=self.key, kind="split", **options)
            self.assertEqual(self.job["report"]["judge"], expected)
            jobs.update(self.job, state="done", kind="speech")

        self.bad("create_document", id=self.key, kind="minutes", judge="day")
        self.bad("create_document", id=self.key, kind="split", judge="other")
        jobs.update(self.job, duration=14399)
        check("meeting")
        check("day", judge="day")
        check("day", instructions=WORD)
        self.assertEqual(self.job["report"]["template"], WORD)
        jobs.update(self.job, duration=14400)
        check("day")
        jobs.update(self.job, duration=30)
        self.tagged("day")
        check("day")
        check("meeting", judge="meeting")
        self.tagged("meeting")
        jobs.update(self.job, duration=14400)
        formats.save("split", WORD, "ja")
        check("meeting")
        agent_base.ask(cookie, "POST", path + "/minutes", dict(kind="split", model=support.MODEL))
        self.assertEqual(self.job["report"]["judge"], "day")

    def test_split_rules_and_confirmation(self):
        formats.save("split", WORD, "ja")
        (self.folder / "split").write_text(SECRET)
        jobs.update(self.job, records=dict(split=dict(name=TITLE, model="m", version="0", finished=1)))
        args = dict(id=self.key, kind="split")
        code = re.search(r"confirm (\w{8})", self.bad("create_document", **args))[1]
        self.bad("create_document", **args, judge="meeting", confirm=code)
        self.good("create_document", **args, confirm=code)
        self.assertEqual(self.job["report"]["judge"], "day")
        self.assertEqual(self.job["report"]["template"], WORD)

    def test_section_tags_never_return_text(self):
        """返事に録音名、題名、本文、話者名を含めず、人の印を捨てるときは確かめる。"""
        args = dict(id=self.key, action="set_tag")
        self.bad("edit_section", **args, section=1, tag="private")
        self.assertFalse(any(g["count"] for g in self.good("section_tags", id=self.key)["tags"].values()))
        self.tagged("meeting")
        for options in (dict(section=1), dict(section=1, tag="other"), dict(section=1, at_seconds=3, tag="ai")):
            self.bad("edit_section", **args, **options)
        self.assertFalse(self.good("edit_section", **args, section=1, tag="business")["changed"])
        changed = self.good("edit_section", **args, at_seconds=3, tag="private")
        self.assertEqual(changed, dict(changed=True, section=1, tag="private"))
        shown = self.good("section_tags", id=self.key)
        self.assertEqual(shown, dict(judge="meeting", manual=[1], tags=dict(
            business=dict(count=0, sections=[]), private=dict(count=2, sections=[1, 2]), unsure=dict(count=1, sections=[3]))))
        code = re.search(r"confirm (\w{8})", self.bad("edit_section", **args, section=1, tag="ai"))[1]
        self.bad("edit_section", **args, section=1, tag="unsure", confirm=code)
        self.agree("edit_section", **args, section=1, tag="unsure")
        self.bad("edit_section", **args, section=1, tag="ai", confirm=code)
        self.assertEqual(self.parts()[0]["handTag"], "unsure")
        restored = self.agree("edit_section", **args, at_seconds=3, tag="ai")
        self.assertEqual(restored, dict(changed=True, section=1, tag="business"))
        self.assertEqual(self.good("section_tags", id=self.key)["manual"], [])
        records = {}
        for kind, count in (("minutes", 1), ("meeting", 0)):
            (self.folder / kind).write_text(SECRET)
            records[kind] = dict(name=TITLE, excluded=count, model="m", version="0", finished=1)
        jobs.update(self.job, records=records)
        status = self.good("status", id=self.key)
        self.assertEqual(status["excluded_private"], dict(minutes=1, meeting=0))
        for p in ROWS:
            for secret in (p["speaker"], p["original"]):
                self.assertNotIn(secret, json.dumps([shown, changed, restored, status], ensure_ascii=False))

    def test_sorting_again_is_not_a_surprise(self):
        for kind in ("split", "private"):
            (self.folder / kind).write_text("私用")
        jobs.update(self.job, records={k: dict(name=k, model="m", version="0", finished=1) for k in ("split", "private")})
        self.good("create_document", id=self.key, kind="workday")  # 仕分けは新しいので、消えるものはない
        self.assertFalse(self.job["resort"])
        jobs.update(self.job, state="done", kind="speech")
        self.good("replace_text", id=self.key, find="議題", replace="話題")
        self.assertIn("sort the talk again", self.bad("create_document", id=self.key, kind="workday"))
        self.agree("create_document", id=self.key, kind="workday")
        self.assertTrue(self.job["resort"])

    def test_old_transcript_is_not_exported_with_a_new_document(self):
        import exporting

        jobs.update(self.job, kind="speech", created=time.time() - 100, transcribed=time.time() - 90, finished=time.time() - 90)
        since = time.time() - 50
        self.assertEqual(exporting.pending(self.job, since), [])
        jobs.update(self.job, kind="minutes", finished=time.time(), records=dict(workday=dict(name="業務", model="m", version="0", finished=time.time())))
        self.assertEqual([r[0] for r in exporting.pending(self.job, since)], ["workday"])
        del self.job["transcribed"]  # 前の版で文字起こししたもの
        self.assertEqual([r[0] for r in exporting.pending(self.job, since)], ["workday"])

    def test_a_note_changed_after_agreeing_is_kept(self):
        code = re.search(r"confirm (\w{8})", self.bad("delete_notes", ids=[self.key]))[1]
        self.good("replace_text", id=self.key, find="議題", replace="話題")
        self.bad("delete_notes", ids=[self.key], confirm=code)

    def test_deleting_checks_again_at_the_app(self):
        mark = jobs.state_mark(self.job)
        self.good("replace_text", id=self.key, find="議題", replace="話題")
        self.assertEqual(jobs.operate(self.job, "delete", dict(mark=mark)), 409)
        self.assertNotEqual(self.job["state"], "deleting")

    def test_a_section_of_added_words_can_be_saved(self):
        import note_store

        first = dict(start=0, end=4, original="甲乙", text="甲乙", cues=[[1, 1, 2], [2, 2, 3]], base=0, last=0, initialSpeaker="")
        added = dict(start=4, end=8, original="", text="追加", cues=[], base=1, last=1, initialSpeaker="")
        rows = [first, added]
        note_store.join(rows, 1)
        self.assertEqual([c[0] for c in note_store.tidy(rows[0])["cues"]], [1, 2])

    def test_a_split_nobody_asked_for_survives_a_note_file(self):
        """まとめのついでにできた仕分けは、ノートを移しても、頼まれていないまま。"""
        import note_archive

        folder = jobs.directory(self.job)
        records = {}
        for kind, asked in (("split", None), ("workday", 5.0)):
            (folder / kind).write_text("x")
            records[kind] = dict(name=kind, model="m", version="0", finished=time.time(), asked=asked)
        jobs.update(self.job, records=records)
        self.good("save_note_file", id=self.key, folder=str(self.out))
        file = next(self.out.glob("*.herescribe"))
        key = self.good("import_note_file", path=str(file))["id"]
        self.assertEqual({k: r["asked"] for k, r in jobs.store.get(key)["records"].items()}, dict(split=None, workday=5.0))

    def test_business_only_document_stays_so(self):
        made = dict(name="議事録", model="m", version="0", finished=time.time(), asked=1.0, source="business")
        jobs.update(self.job, records=dict(minutes=made))
        options = dict(kind="minutes", model=support.MODEL)
        with patch.dict(self.job):
            self.assertEqual(jobs.operate(self.job, "minutes", options), 202)
            self.assertEqual(self.job["report"]["source"], "business")
        del made["source"]  # 0.1.24 が、自動で仕分けて作ったもの
        jobs.update(self.job, plan=[], records=dict(split=dict(made, name="split"), minutes=made))
        self.assertEqual(jobs.source_of(self.job, "minutes"), "business")
        self.assertIsNone(jobs.source_of(self.job, "split"))

    def test_reply_arrives_when_the_body_was_not_read(self):
        """本体を読まない受付でも、返事が届く。Windows では、読み残すと接続が切れる。"""
        import listening

        with patch.object(listening, "ask") as asked:
            self.assertEqual(json.loads(agent_base.ask(connect.enter(), "POST", f"/jobs/{self.key}/clear", {})), {})
        asked.assert_called_once()

    def test_stopped_business_only_document_stays_so(self):
        """できあがる前に止めた議事録も、ほかの文書を作ったあとで頼み直すと、業務の分だけから作る。"""
        options = dict(kind="minutes", model=support.MODEL, source="business")
        self.assertEqual(jobs.operate(self.job, "minutes", options), 202)
        jobs.operate(self.job, "stop")
        self.assertEqual(jobs.operate(self.job, "minutes", dict(kind="workday", model=support.MODEL)), 202)
        jobs.operate(self.job, "stop")
        self.assertEqual(jobs.info(self.job)["businessOnly"], dict(minutes=None))
        self.assertEqual(jobs.operate(self.job, "minutes", dict(kind="minutes", model=support.MODEL)), 202)
        self.assertEqual(self.job["report"]["source"], "business")

    def test_business_only_survives_moving_the_note(self):
        """できていない議事録の「業務の分だけ」は、ノートのファイルで移しても残る。"""
        import note_archive

        OWN = "custom-" + "1" * 16
        jobs.update(self.job, sources={"minutes": dict(kind="minutes", source="business"), OWN: dict(kind=OWN, source="business", name="日報")})
        data = note_archive.unpack(note_archive.pack(self.folder, jobs.info(self.job)))
        self.assertEqual(data["businessOnly"], {"minutes": None, OWN: "日報"})
        status, made = jobs.import_note(data)
        self.assertEqual((status, made["businessOnly"]), (201, data["businessOnly"]))
        moved = jobs.store.get(made["id"])
        self.assertEqual(jobs.source_of(moved, "custom-" + "2" * 16, "日報"), "business")  # 移した先で作り直した、同じ名前の書式

    def test_a_document_is_old_after_sorting_again(self):
        for kind in ("split", "minutes"):
            (self.folder / kind).write_text("本文")
        record = lambda when, source=None: dict(name="議事録", model="m", version="0", finished=when, source=source)
        jobs.update(self.job, records=dict(split=record(5), minutes=record(6, "business")))
        self.assertFalse(jobs.info(self.job)["outputs"]["minutes"]["stale"])
        jobs.update(self.job, records=dict(split=record(7), minutes=record(6, "business")))
        self.assertTrue(jobs.info(self.job)["outputs"]["minutes"]["stale"])
        jobs.update(self.job, records=dict(split=record(7), minutes=record(6)))  # 全文から作ったものは、仕分けによらない
        self.assertFalse(jobs.info(self.job)["outputs"]["minutes"]["stale"])

    def test_joining_what_was_split_keeps_the_edit(self):
        import note_store

        row = dict(base=0, start=0, end=9, speaker="A", initialSpeaker="A", original="nowhere", text="now here")
        parts = note_store.split(row, 3, "A")
        note_store.join(parts, 1)
        self.assertEqual((parts[0]["original"], parts[0]["text"]), ("nowhere", "now here"))
        parts = note_store.split(dict(row, text="nowhere"), 3, "A")
        note_store.join(parts, 1)
        self.assertEqual(parts[0]["text"], "nowhere")
        parts = note_store.split(dict(row, original="now here", text="nowhere"), 3, "A")
        note_store.join(parts, 1)
        self.assertEqual((parts[0]["original"], parts[0]["text"]), ("now here", "nowhere"))
        parts = note_store.split(dict(row, original="now here", text="now here"), 3, "A")
        parts[0]["text"] = "then"
        note_store.join(parts, 1)
        self.assertEqual(parts[0]["text"], "then here")

    def test_a_document_asked_by_hand_is_not_made_again(self):
        """仕分けを止めたあとで頼んだ議事録を、残っていた予定で上書きしない。"""
        jobs.update(self.job, plan=[dict(kind="minutes", source="business"), dict(kind="summary", source="business")])
        self.assertEqual(jobs.operate(self.job, "minutes", dict(kind="minutes", model=support.MODEL, template="英訳")), 202)
        self.assertEqual([p["kind"] for p in self.job["plan"]], ["summary"])
        self.assertEqual(self.job["report"]["source"], "business")

    def test_transcript_is_exported_when_a_document_was_stopped(self):
        import exporting

        jobs.update(self.job, transcribed=time.time(), kind="minutes", state="stopped", records={})
        self.job.pop("exported", None)
        self.assertIn("result", [r[0] for r in exporting.pending(self.job, time.time() - 60)])
        jobs.update(self.job, kind="speech")
        self.assertEqual(exporting.pending(self.job, 0), [])

    def test_agreed_sorting_works_for_an_unsaved_template(self):
        """書式を登録せずに頼んだ文書でも、確認のあとの頼み直しが通る。"""
        (self.folder / "split").write_text("一覧")
        old = "custom-" + "1" * 16
        jobs.update(self.job, records=dict(split=dict(name="split", model="m", version="old", finished=1, source=None)), sources={old: dict(kind=old, source="business", name="日報")})
        self.agree("create_document", id=self.key, kind="custom", name="日報", instructions="要点")
        self.assertEqual(self.job["report"]["source"], "business")

    def test_time_is_estimated_from_past_recordings(self):
        """進みから計算できるまでは、この PC の実績から終わりの時刻を出す。"""
        jobs.update(self.job, duration=1000, took=160, corrector="m")
        _, made = jobs.register("next.wav", 1, corrector="m")
        new = jobs.store.get(made["id"])
        jobs.update(new, state="queued", duration=36000, order=time.time())
        self.assertAlmostEqual(jobs.info(new)["expected"], 5760)
        jobs.update(new, state="running", started=100)
        self.assertAlmostEqual(jobs.info(new)["eta"], 5860)
        jobs.update(new, corrector=None)  # 校正の有無が違えば、速さも違う
        self.assertNotIn("expected", jobs.info(new))

    def test_every_part_of_a_long_talk_is_sorted(self):
        import reports

        with patch.object(reports.ollama, "generate", return_value=("1:B\n2:P\n3:B", "stop")) as asked:
            marks = reports.sort_parts([dict(start=0, end=9, text="仕事" * 750 + "私用"), dict(start=9, end=10, text="仕事")], dict(template="", model="m"), lambda *a: None)
        self.assertIn("私用", asked.call_args[0][1])
        self.assertEqual(marks, ["unsure", "business"])

    def test_a_long_title_keeps_the_kind(self):
        import note_store

        names = {Path(note_store.write_new(self.out, "報告" * 60, label, "x")).stem.rpartition("_")[2] for label in ("業務", "プライベート")}
        self.assertEqual(names, {"業務", "プライベート"})

    def test_failed_save_still_protects_the_words(self):
        mark = jobs.state_mark(self.job)
        with patch.object(jobs, "update", side_effect=OSError):
            self.bad("edit_section", id=self.key, section=1, action="set_text", text="追記")
        self.assertNotEqual(jobs.state_mark(self.job), mark)

    def test_the_address_of_the_notice_is_checked_when_saving(self):
        seen = mail.stamp()
        mail.change(dict(subject="別の件名"))
        self.assertFalse(mail.change(dict(on=True), seen))

    def test_a_proposal_of_another_note(self):
        self.proposal()
        code = re.search(r"confirm (\w{8})", self.bad("resolve_retranscription", id=self.key, action="discard"))[1]
        first, self.key = self.key, self.note()
        self.job = jobs.store.items[self.key]
        self.folder = jobs.directory(self.job)
        self.proposal()
        self.bad("resolve_retranscription", id=self.key, action="discard", confirm=code)
        self.assertTrue((self.folder / "redo").exists())

    def test_one_section(self):
        self.good("edit_section", id=self.key, action="set_text", section=2, text="いいえ。")
        self.assertEqual(self.parts()[1]["text"], "いいえ。")
        self.agree("edit_section", id=self.key, action="revert", at_seconds=13)
        self.assertEqual(self.parts()[1]["text"], "はい、どうぞ。")
        self.good("edit_section", id=self.key, action="set_text", section=2, text="ええ。")
        self.bad("edit_section", id=self.key, action="set_text", section=2, text="手直しを上書き")
        self.agree("edit_section", id=self.key, action="revert", section=2)
        self.bad("edit_section", id=self.key, action="set_text", section=2)
        self.bad("edit_section", id=self.key, action="set_text", section=9, text="x")
        self.good("edit_section", id=self.key, action="split", section=3, after_characters=2)
        self.assertEqual([p["text"] for p in self.parts()][2:], ["次の", "議題です。"])

    def test_chosen_sections_again(self):
        self.good("edit_glossary", add=[dict(correct=WORD)])
        self.good("retranscribe", id=self.key, sections=[1, 3], use_glossary=False, terms=[dict(correct="別")])
        self.assertEqual(json.loads((self.folder / "redo-in").read_text())["chosen"], [0, 2])
        self.proposal()
        shown = self.good("resolve_retranscription", id=self.key, action="show")["changed_sections"]
        self.assertEqual([(r["section"], r["edited_by_hand"]) for r in shown], [(1, False), (2, True)])
        self.bad("resolve_retranscription", id=self.key, action="use", sections=[3])
        self.agree("resolve_retranscription", id=self.key, action="use", sections=[2])
        self.assertEqual(self.parts()[1]["text"], "手直しの所")

    def test_a_recording_is_not_transcribed_twice(self):
        file = self.out / "a.wav"
        file.write_bytes(wav())
        self.assertIn(self.key, self.bad("transcribe", path=str(file)))
        self.assertNotEqual(self.good("transcribe", path=str(file), again=True)["id"], self.key)

    def proposal(self):
        rows = [
            dict(start=p["start"], speaker=p["speaker"], before=p["text"], after=after, edited=edited, diff=[["-", "a"]])
            for p, after, edited in zip(self.parts(), ("新しい文です。", "手直しの所"), (False, True))
        ]
        (self.folder / "redo").write_text(json.dumps(rows))
        jobs.update(self.job, state="done", kind="speech")

    def test_transcribing_again(self):
        self.bad("resolve_retranscription", id=self.key, action="use")
        self.assertEqual(self.good("retranscribe", id=self.key, start_seconds=13, end_seconds=21)["sections"], 2)
        self.assertEqual(json.loads((self.folder / "redo-in").read_text())["chosen"], [1, 2])
        self.bad("retranscribe", id=self.key, start_seconds=9, end_seconds=9)
        self.proposal()
        self.assertTrue(self.good("status", id=self.key)["new_transcript_waiting"])
        self.assertEqual(self.agree("resolve_retranscription", id=self.key, action="use"), dict(replaced_sections=1, not_used=1))
        self.assertEqual([p["text"] for p in self.parts()][:2], ["新しい文です。", "はい、どうぞ。"])
        self.assertFalse((self.folder / "redo").exists())
        self.proposal()
        self.bad("retranscribe", id=self.key)  # まだ選んでいない案を消さない
        self.assertTrue((self.folder / "redo").exists())
        self.bad("resolve_retranscription", id=self.key, action="discard")
        self.agree("resolve_retranscription", id=self.key, action="discard")
        self.assertFalse((self.folder / "redo").exists())

    def test_files(self):
        for _ in range(2):
            self.good("save_audio", id=self.key, folder=str(self.out), version="original")
        sounds = list(self.out.glob("*.wav")) + list(self.out.glob("*.mp3"))
        self.assertEqual(len(sounds), 2)
        self.assertTrue(all(f.stat().st_size for f in sounds))
        support.private(self, sounds[0], 0o600)
        self.good("rename_note", id=self.key, title=TITLE)
        self.assertEqual(self.job["name"], TITLE + ".wav")
        self.good("save_note_file", id=self.key, folder=str(self.out), include_audio=False)
        new = self.good("import_note_file", path=str(next(self.out.glob("*.herescribe"))))["id"]
        self.assertNotEqual(new, self.key)
        self.assertIn(SECRET, note_store.transcript(jobs.directory(jobs.store.items[new])))
        self.bad("import_note_file", path=str(sounds[0]))

    def test_note_with_audio(self):
        self.assertTrue(self.good("save_note_file", id=self.key, folder=str(self.out))["with_audio"])
        file = next(self.out.glob("*.herescribe"))
        self.assertTrue(file.name.endswith("_音声付き.herescribe"))
        self.assertTrue(file.read_bytes().startswith(b"VNOTE01\n"))  # 画面が作るものと同じ形
        made = self.good("import_note_file", path=str(file))
        self.assertTrue(made["with_audio"])
        new = jobs.store.items[made["id"]]
        self.assertTrue(jobs.has_audio(new))
        self.assertEqual(new["audioFingerprint"], self.job["audioFingerprint"])
        data = file.read_bytes()
        file.write_bytes(data[:-1] + bytes([data[-1] ^ 1]))  # 音声が壊れている
        count = len(jobs.store.items)
        self.bad("import_note_file", path=str(file))
        self.assertEqual(len(jobs.store.items), count)

    def test_clear_voice(self):
        self.bad("save_audio", id=self.key, folder=str(self.out), version="clear")  # モデルがない
        with patch.object(support.server.listening, "able", return_value=True):
            with patch.object(agent_files, "CLEAR_WAIT", 0):
                self.assertFalse(self.good("save_audio", id=self.key, folder=str(self.out))["ready"])
            (self.folder / jobs.CLEAR).write_bytes(b"clear voice")
            self.assertTrue(self.good("save_audio", id=self.key, folder=str(self.out))["ready"])
        self.assertEqual(next(self.out.glob("*.m4a")).read_bytes(), b"clear voice")

    def test_deleting_needs_agreement(self):
        other = self.note()
        for name in ("delete_audio", "delete_notes"):
            self.assertIn("confirm", self.bad(name, ids=[self.key, other]))
        self.bad("delete_notes", ids=[])
        self.bad("delete_notes", ids=[self.key, "0" * 32])
        self.assertEqual((self.job["state"], bool(self.job.get("audioDeleted"))), ("done", False))
        self.assertEqual(self.agree("delete_audio", ids=[self.key])["deleted"], 1)
        self.assertEqual(self.agree("delete_notes", ids=[self.key, other])["deleting"], 2)
        self.assertFalse([j for j in jobs.store.items.values() if j["state"] != "deleting"])

    def test_backup_of_all_notes(self):
        self.good("backup", action="save", path=str(self.out), include_audio=False)
        self.settled()
        file = next(self.out.glob("*.zip"))
        self.agree("delete_notes", ids=[self.key])
        jobs.remove(self.job)
        self.good("backup", action="restore", path=str(file))
        self.assertEqual(self.settled()["notes"], 1)
        self.assertEqual(len(jobs.store.items), 1)
        self.bad("backup", action="save", path=str(self.out / "none"))
        self.bad("backup", action="save")

    def settled(self):
        for _ in range(100):
            now = self.good("settings")["backup"]
            if not now["step"] and now["last"]:
                self.assertEqual(now["last"]["status"], "done")
                return now["last"]
            time.sleep(0.1)
        self.fail("終わらない")


class Settings(Base):
    def test_templates(self):
        self.assertTrue(self.good("save_template", name="日報", instructions="短く")["created"])
        self.assertFalse(self.agree("save_template", name="日報", new_name="週報", instructions="長く")["created"])
        self.good("save_template", name="日報", instructions="別のもの")  # 前の名前を、また使う
        own = {t["name"]: t["instructions"] for t in self.good("templates")["templates"] if t["kind"] == "custom"}
        self.assertEqual(own, dict(週報="長く", 日報="別のもの"))
        self.bad("save_template", name="週報", new_name="日報")
        self.bad("save_template", name="新規")
        self.bad("save_template", name="議事録", instructions="標準と同じ名前")
        self.agree("save_template", kind="minutes", instructions="決定だけ")
        minutes = lambda: next(t for t in self.good("templates")["templates"] if t["kind"] == "minutes")
        self.assertEqual((minutes()["instructions"], minutes()["changed"]), ("決定だけ", True))
        self.bad("delete_template", kind="minutes")
        self.agree("delete_template", kind="minutes")
        self.assertFalse(minutes()["changed"])
        self.agree("delete_template", name="週報")
        self.bad("delete_template", name="週報")

    def test_glossary_words_stay_here(self):
        self.assertEqual(self.good("edit_glossary", add=[dict(correct=WORD, wrong="ひみつ"), dict(correct="別")])["terms"], 2)
        self.assertEqual(self.good("edit_glossary", add=[dict(correct="別")])["added"], 0)
        self.bad("edit_glossary", remove=["別"])
        self.assertEqual(self.agree("edit_glossary", remove=["別"]), dict(terms=1, added=0, removed=1))
        self.bad("edit_glossary", add=[dict(correct="a→b")])
        self.bad("edit_glossary", add=[dict(correct="違う表記", wrong="ひみつ")])
        self.assertEqual(self.good("edit_glossary")["terms"], 1)
        self.good("edit_glossary", add=[dict(correct=WORD, wrong="ヒミツ")])
        self.assertEqual(self.agree("edit_glossary", remove_wrong=["ヒミツ"])["terms"], 1)
        file = self.good("edit_glossary", save_to_folder=str(self.out))["file"]
        self.assertEqual(Path(file).read_text(encoding="utf-8"), f"ひみつ → {WORD}\n")
        self.agree("edit_glossary", remove=[WORD])
        self.assertEqual(self.good("edit_glossary", add_from_file=file)["added"], 1)

    def test_mail_account(self):
        self.agree("change_settings", mail_account="a@example.com")
        self.assertEqual(support.server.mail.state["account"], "a@example.com")
        self.bad("change_settings", forget_mail_account=True, mail_when_done=False)
        self.agree("change_settings", forget_mail_account=True)
        self.assertEqual(support.server.mail.state["account"], "")
        self.bad("change_settings")
        self.bad("configure_automation")

    def test_settings(self):
        with patch.object(support.server.login_start, "change"), patch.object(support.server.make_launcher, "place"):
            now = self.agree(
                "change_settings", keep_audio_days=30, audio_limit_gb=50, audio_folder=str(self.out),
                start_at_login=True, desktop_icon=True, check_updates=False, mail_subject="終わり")
        self.assertEqual((now["keep_audio_days"], now["keep_notes_days"], now["audio_limit_gb"], now["check_updates"]), (30, 14, 50, False))
        self.assertIn(self.out.name, support.audio_place.state["folder"])
        self.bad("change_settings", audio_folder=str(self.out / "none"))
        self.bad("change_settings", mail_when_done=True, keep_audio_days=60)
        self.assertEqual(self.good("settings")["keep_audio_days"], 30)  # 使えないものがあれば、ほかも変えない
        self.bad("change_settings", mail_to="a@example.com")
        self.bad("send_test_mail")
        (self.root / "Dropbox").mkdir()
        self.bad("change_settings", audio_folder=str(self.root / "Dropbox"))
        with patch.object(jobs, "set_keep", return_value=dict(notes=2, audio=0, mark="b")) as keep:
            self.assertIn("2 note(s)", self.bad("change_settings", keep_notes_days=1))
            self.assertTrue(all(c.args[2] for c in keep.call_args_list))  # 数えただけ
            self.agree("change_settings", keep_notes_days=1)
            self.assertFalse(keep.call_args.args[2])

    def test_settings_file(self):
        self.good("edit_glossary", add=[dict(correct=WORD)])
        file = self.good("settings_file", action="save", path=str(self.out))["file"]
        self.agree("edit_glossary", remove=[WORD])
        self.bad("settings_file", action="restore", path=file)
        self.bad("settings_file", action="reset")
        (self.out / "x.json").write_text("{}")
        self.assertIn("not a settings file", self.bad("settings_file", action="restore", path=str(self.out / "x.json")))
        with patch.object(support.server.all_settings.login_start, "change"), patch.object(support.server.all_settings, "set_icon"):
            self.agree("settings_file", action="restore", path=file)
            self.assertEqual(self.good("edit_glossary")["terms"], 1)
            self.agree("settings_file", action="reset")

    def test_models(self):
        self.assertIn("x:latest", self.good("ai_model", action="add_to_list", name="x")["models"])
        self.assertNotIn("x:latest", self.good("ai_model", action="remove_from_list", name="x:latest")["models"])
        self.agree("ai_model", action="restore_list")
        llm = support.server.llm
        llm.write("z:latest # 控え\n")
        self.bad("ai_model", action="remove_from_list", name="z")
        self.agree("ai_model", action="remove_from_list", name="z")
        self.bad("ai_model", action="use")

    def test_phone_and_app(self):
        self.assertEqual(self.good("phone_access")["devices"], [])
        self.bad("phone_access", action="off")
        self.bad("phone_access", action="remove_device", device="x")
        self.good("app", action="check_update")
        self.bad("app", action="install_update")
        with patch.object(mcp.agent_settings.system, "show") as show:
            self.good("app", action="open")
            show.assert_called_once()

    @unittest.skipUnless(support.HAS_FFMPEG, "ffmpeg が必要")
    def test_recorder(self):
        folder = self.root / "volumes/IC RECORDER"
        folder.mkdir(parents=True)
        (folder / (NAME + ".wav")).write_bytes(wav(5))
        support.start(self, system, volumes=lambda: {folder}, volume_id=lambda p: "ID-1", volume_name=lambda p: p.name)
        support.start(self, recorder_watch, GLANCE=-1)
        support.start(self, os.path, ismount=lambda p: True)
        support.start(self, taking.ollama, default=lambda *a: support.MODEL)
        watch = auto.automation.recorders.watch
        watch()
        self.good("configure_automation", register_recorder="ID-1")
        watch()
        self.assertFalse(jobs.store.items)
        rows = self.good("recorder_recordings", state="new")["recordings"]
        self.assertEqual((len(rows), rows[0]["on_recorder"]), (1, True))
        self.assertNotIn(NAME, json.dumps(rows, ensure_ascii=False))
        self.bad("import_recordings")
        self.bad("import_recordings", ids=["none"])
        self.bad("recorder_recordings", recorder="../x")
        self.good("import_recordings", ids=[rows[0]["id"]])
        watch()
        self.assertEqual([j["name"] for j in jobs.store.items.values()], [NAME + ".wav"])
        self.bad("import_recordings", all_new=True)
        now = self.good("configure_automation", rename_recorder=dict(id="ID-1", name="胸元"), ai_titles=False, set_recorder_clock=True)
        self.assertEqual((now["recorders"][0]["name"], now["ai_titles"], now["set_recorder_clock"]), ("胸元", False, True))
        self.bad("configure_automation", erase_from_recorder=True, ai_titles=True)
        now = self.good("automation")
        self.assertEqual((now["erase_from_recorder"], now["ai_titles"]), (False, False))  # 断ったときは、ほかも変えない
        self.assertTrue(self.agree("configure_automation", erase_from_recorder=True)["erase_from_recorder"])
        self.assertFalse(self.good("configure_automation", erase_from_recorder=False)["erase_from_recorder"])

    def test_clear_import_history(self):
        name = "clear_import_history"
        log = {"a": dict(job="one", made=1), "b": dict(job="two", made=2)}
        source = dict(id="A", name="Recorder", seen=list(log), log=log)
        auto.automation.settings.save(recorders=[source])
        rows = self.good("recorder_recordings")["recordings"]
        one = [rows[0]["history_id"]]
        self.bad(name)
        self.bad(name, history_ids=[], all_history=True)
        self.bad(name, history_ids=one, all_history=True)
        self.bad(name, recorder="B", history_ids=one)
        code = re.search(r"confirm (\w{8})", self.bad(name, all_history=True))[1]
        self.assertEqual(len(source["log"]), 2)
        self.assertEqual(self.agree(name, history_ids=one), {"cleared": 1})
        self.assertIn("has changed", self.bad(name, all_history=True, confirm=code))
        self.assertEqual(len(source["log"]), 1)
        self.assertEqual(self.agree(name, recorder="A", all_history=True), {"cleared": 1})
        self.assertFalse(self.good("recorder_recordings")["recordings"])

    def test_documents_are_all_or_nothing(self):
        custom = lambda name: dict(kind="custom", name=name, instructions="短く")
        self.bad("configure_automation", language="en", documents=[custom("日報"), dict(kind="custom", name="週報")])
        self.assertEqual(self.good("automation")["language"], "ja")
        self.bad("configure_automation", documents=[custom("日報"), custom("議事録")])  # 標準と同じ名前
        self.assertEqual(self.good("automation")["custom_formats"], [])
        self.good("configure_automation", documents=[custom("日報")])
        self.good("save_template", name="日報", new_name="週報")
        self.good("configure_automation", documents=[custom("日報")])
        self.assertEqual(sorted(self.good("automation")["custom_formats"]), ["日報", "週報"])  # 名前を変えたものを上書きしない

    @unittest.skipUnless(system.AIRDROP, "AirDrop は Mac だけ")
    def test_waiting_audio(self):
        inbox = auto.automation.inbox
        inbox.music.update(a="曲.mp3")
        self.assertEqual(self.good("automation")["waiting_for_answer"]["looks_like_music"], 1)
        self.bad("answer_waiting_audio", kind="looks_like_music", transcribe=False, ids=["b"])
        self.good("answer_waiting_audio", kind="looks_like_music", transcribe=False, ids=["a"])
        self.assertFalse(inbox.music)


class Agreement(Base):
    def test_agreement_is_only_for_what_was_told(self):
        with patch.object(jobs, "set_keep", return_value=dict(notes=1, audio=0, mark="a")):
            code = re.search(r"confirm (\w{8})", self.bad("change_settings", keep_notes_days=1))[1]
        with patch.object(jobs, "set_keep", return_value=dict(notes=2, audio=0, mark="b")) as keep:  # その間に増えた
            self.assertIn("has changed", self.bad("change_settings", keep_notes_days=1, confirm=code))
            self.assertTrue(all(c.args[2] for c in keep.call_args_list))

    def test_agreement_does_not_depend_on_order(self):
        given = dict(mail_subject="A", mail_body="B")
        code = re.search(r"confirm (\w{8})", self.bad("change_settings", **given))[1]
        self.good("change_settings", **dict(reversed(given.items())), confirm=code)

    def test_another_account_is_not_forgotten(self):
        mail = support.server.mail
        mail.change(dict(account="a@example.com"))
        code = re.search(r"confirm (\w{8})", self.bad("change_settings", forget_mail_account=True))[1]
        mail.change(dict(account="b@example.com"))
        self.bad("change_settings", forget_mail_account=True, confirm=code)
        self.assertEqual(mail.state["account"], "b@example.com")
        self.assertIn("app password", self.bad("change_settings", mail_account="c@example.com", mail_when_done=True))

    def test_restoring_does_not_undo_later_work(self):
        file = self.good("settings_file", action="save", path=str(self.out))["file"]
        code = re.search(r"confirm (\w{8})", self.bad("settings_file", action="restore", path=file))[1]
        self.good("edit_glossary", add=[dict(correct=WORD)])
        self.bad("settings_file", action="restore", path=file, confirm=code)
        self.assertEqual(self.good("edit_glossary")["terms"], 1)

    def test_restoring_tells_about_the_notice(self):
        file = self.good("settings_file", action="save", path=str(self.out))["file"]
        data = json.loads(Path(file).read_text(encoding="utf-8"))
        data["mail"].update(on=True, account="z@example.com", to="z@example.com", body="{ファイル名}")
        Path(file).write_text(json.dumps(data), encoding="utf-8")
        said = self.bad("settings_file", action="restore", path=file)
        self.assertNotIn("z@example.com", said)
        for text in ("change the address", "turn on the notices", "file names"):
            self.assertIn(text, said)

    def test_standard_template_needs_agreement(self):
        documents = [dict(kind="minutes", instructions="決定だけ"), dict(kind="custom", name="週報", instructions="短く")]
        self.assertIn("minutes", self.bad("configure_automation", documents=documents))
        self.agree("configure_automation", documents=documents)

    def test_shared_folders_are_refused(self):
        with patch.object(system, "shared", return_value=True):
            self.bad("settings_file", action="save", path=str(self.out))

    def test_existing_templates_are_not_taken_over(self):
        self.good("save_template", name="B", instructions="元の指示")
        self.bad("save_template", name="A", new_name="B", instructions="別")
        self.bad("configure_automation", documents=[dict(kind="custom", name=" B ", instructions="別")])
        rows = {t["name"]: t["instructions"] for t in self.good("templates")["templates"]}
        self.assertEqual(rows["B"], "元の指示")

    def test_same_sentences_are_told_apart(self):
        parts = [dict(start=5, text="はい。", original="はい。")] * 2
        row = dict(start=5, original="はい。", before="はい。", after="ええ。")
        self.assertEqual(redo.matches([dict(row, alike=[1, 2])], parts), {0: 1})
        edited = [parts[0], dict(start=5, text="直した。", original="はい。")]
        self.assertEqual(redo.matches([dict(row, alike=[1, 2])], edited), {})  # 手で直した区間の代わりに、同じ文の別の区間へ入れない
        self.assertEqual(redo.matches([row], parts), {})
        swapped = [dict(start=0, text="ええ", original="はい"), dict(start=0, text="はい", original="ええ")]
        self.assertEqual(redo.matches([dict(start=0, original="はい", before="はい", alike=[0, 1])], swapped), {})  # どちらか分からなければ、当てない


class Descriptions(unittest.TestCase):
    def test_every_tool_that_can_lose_something_says_so(self):
        for t in mcp.TOOLS:
            self.assertIn(t["name"], mcp.HANDLERS)
            if "confirm" in t["inputSchema"]["properties"] and t["name"] != "configure_automation":
                self.assertTrue(t["annotations"]["destructiveHint"], t["name"])


if __name__ == "__main__":
    unittest.main()
