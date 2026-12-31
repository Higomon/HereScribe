"""合成資料を MCP から実際の受付へ渡す。認識器・校正 AI は使わない。"""

import json
import re
import time
import unittest
from unittest.mock import patch

from . import support, test_agent
from .test_material_store import document
import agent_materials
import agent_recordings
import jobs
import material_store
from note_service import Note


NAME, CONTENT, TERM, BEFORE, AFTER = "月笛の封筒", "雲色の招待状", "星砂回収事業", "ユメイロキコウ", "夢色機構"


class Materials(test_agent.Base):
    def setUp(self):
        super().setUp()
        self.enterContext(patch.object(jobs.audio_files, "duration", return_value=30))
        self.enterContext(patch.dict(agent_recordings.sent, clear=True))
        self.audio = self.out / "月の演奏.wav"
        self.audio.write_bytes(test_agent.wav())
        self.file = self.out / (NAME + " ①.docx")
        self.file.write_bytes(document(CONTENT + TERM + AFTER))

    def use(self, name, /, **args):
        failed, reply = super().use(name, **args)
        for marker in (NAME, CONTENT, TERM, BEFORE, AFTER, str(self.out)):
            self.assertNotIn(marker, json.dumps(reply, ensure_ascii=False))
        return failed, reply

    def start(self, *files, **options):
        return self.good("transcribe", path=str(self.audio), materials=list(map(str, files)), **options)["id"]

    def finish(self, key):
        job = jobs.store.get(key)
        folder = jobs.directory(job)
        (folder / "result").write_text(f"[0:00:00]\n{AFTER}\n\n―――\n月（0:00:30）\n", encoding="utf-8")
        jobs.complete(job)
        jobs.update(job, state="done", finished=time.time())
        return job

    def test_order_and_repeats(self):
        """@inv INV-MCP-ADD 登録後、録音より先に全件を渡す。同じパスの書き換えも別の依頼。"""
        other = self.out / "雲.docx"
        other.write_bytes(document())
        seen = []
        upload = jobs.upload

        def record(j, *args, **kw):
            seen.append([row["name"] for row in Note(j).materials()["items"]])
            return upload(j, *args, **kw)

        with patch.object(jobs, "upload", record):
            key = self.start(self.file, other)
            self.assertEqual(self.start(self.file, other), key)
            self.assertEqual(seen, [[self.file.name, other.name]])
            self.assertNotEqual(self.start(), key)
            self.assertNotEqual(self.start(other, self.file), key)
            self.file.write_bytes(document("別の星"))
            self.assertNotEqual(self.start(self.file, other), key)
        self.assertEqual(len(seen), 4)

    def test_rejected_second_material(self):
        """@inv INV-MCP-ADD @inv INV-MCP-NO-LEAK 番号と理由を返し、録音も登録も残さない。"""
        bad = self.out / (NAME + ".pdf")
        bad.write_bytes(self.file.read_bytes())
        with patch.object(jobs, "upload") as upload:
            problem = self.bad("transcribe", path=str(self.audio), materials=[str(self.file), str(bad)])
            self.assertIn("Material 2", problem)
            self.assertIn("extension", problem)
            self.assertFalse(jobs.store.living())
            jobs.tick()
            self.assertFalse(jobs.store.all())
            with patch.object(agent_materials, "request", side_effect=OSError(NAME + CONTENT + TERM + BEFORE + AFTER)):
                self.assertIn("Material 1", self.bad("transcribe", path=str(self.audio), materials=[str(self.file)]))
            self.assertIn("Material 1", self.bad("transcribe", path=str(self.audio), materials=[self.file.name]))
            upload.assert_not_called()
            self.assertFalse(jobs.store.living())

    def test_add_after_and_use_model(self):
        """@inv INV-MCP-ADD 校正なしで作ったノートに追加し、辞書を使わずに AI を選び直せる。"""
        key = self.start(correct=False)
        j = self.finish(key)
        result = self.good("meeting_materials", id=key, path=str(self.file))
        self.assertEqual(result["items"], [dict(number=1, type="docx", bytes=self.file.stat().st_size,
                                                state="pending", reason=None, terms=0)])
        self.assertEqual(j["state"], "done")
        self.good("retranscribe", id=key, model=support.MODEL, use_glossary=False)
        self.assertEqual((j["redoModel"], j["redoTerms"]), (support.MODEL, 0))

    def test_remove_checks_target(self):
        """@inv INV-MCP-REMOVE 番号で一覧と取り外し。番号が詰まっても古い合い言葉で次の資料を消さない。"""
        key = self.start(self.file)
        j = self.finish(key)
        self.good("meeting_materials", id=key, path=str(self.file))
        self.assertEqual([x["number"] for x in self.good("meeting_materials", id=key)["items"]], [1, 2])
        remove = "remove_material"
        code = re.search(r"confirm (\w{8})", self.bad(remove, id=key, number=1))[1]
        self.assertEqual(len(Note(j).materials()["items"]), 2)
        self.assertEqual(self.good(remove, id=key, number=1, confirm=code), dict(removed=1))
        self.assertIn("has changed", self.bad(remove, id=key, number=1, confirm=code))
        self.bad(remove, id=key, number=2)
        self.agree(remove, id=key, number=1)
        self.assertFalse(self.good("meeting_materials", id=key)["items"])
        self.assertTrue(self.file.is_file())

    def test_only_counts(self):
        """@inv INV-MCP-NO-LEAK 目印を含む資料名・中身・用語・直す前後を、成功・失敗・一覧・状態に出さない。"""
        key = self.start(self.file)
        self.good("status", id=key)
        j = self.finish(key)
        folder = jobs.directory(j)
        path, = material_store.Materials(folder).entries()
        self.assertIn(CONTENT, (path / "text.json").read_text(encoding="utf-8"))
        material_store.write(path / "terms.json", dict(terms=[dict(text=TERM, count=1, variants=[], kind="制度・事業名")], issue=None))
        material_store.write(folder / "material_changes", [dict(at=0, end=len(AFTER), before=BEFORE, term=AFTER, kind="組織名")])
        self.assertEqual(Note(j).read()["material_changes"][0]["before"], BEFORE)
        result = self.good("meeting_materials", id=key)
        self.assertEqual(result, dict(items=[dict(number=1, type="docx", bytes=self.file.stat().st_size,
                                                state="used", reason=None, terms=1)], material_changes=1))
        self.good("status", id=key)
        self.good("status")
        self.bad("remove_material", id=key, number=1)
        self.file.write_bytes(b"bad")
        self.bad("meeting_materials", id=key, path=str(self.file))
        self.assertEqual(self.good("meeting_materials", id=key)["items"][-1]["state"], "failed")
        self.good("status", id=key)


class Guides(unittest.TestCase):
    def test_materials_in_both_guides(self):
        """@inv INV-DOCS 日英の案内に会議資料の置き場所、削除の違いと MCP の道具がある。"""
        for name, key, removal, audio in (
            ("guide.md", "番号", "ノートを消すと一緒に消える", "音声だけを消したときは残る"),
            ("guide.en.md", "id", "Deleting the note removes them", "Deleting only the audio keeps them"),
        ):
            with self.subTest(name=name):
                guide = (support.ROOT / "docs" / name).read_text(encoding="utf-8")
                self.assertIn(f"~/Library/Application Support/HereScribe/jobs/<{key}>/materials/", guide)
                self.assertIn(rf"%LOCALAPPDATA%\HereScribe\jobs\<{key}>\materials", guide)
                for phrase in (removal, audio, "`transcribe`", "`materials`", "`meeting_materials`", "`remove_material`"):
                    self.assertIn(phrase, guide)
