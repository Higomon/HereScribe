"""合成資料の受付・ノートとの対応・校正・持ち出し。モデルは使わない。"""

from concurrent.futures import ThreadPoolExecutor
from copy import deepcopy
import http.client
import io
import json
import os
import threading
import time
import unittest
from unittest.mock import patch
from urllib.parse import quote
from zipfile import ZipFile

from . import support
import asr
import backup
import jobs
import materials
from material_store import Materials
import note_archive
from note_service import Note, Gone
import ollama
import retention
import server
import worker

NAME = "紙芝居課の雲.docx"
WORD = "星砂回収事業"
TEXT = f"{WORD}、{WORD}、星雪回収事業"
SOUND = b"synthetic"
BEFORE = "今年の星砂改修事業です。"
AFTER = "今年の星砂回収事業です。"


def document(text=TEXT):
    data = io.BytesIO()
    with ZipFile(data, "w") as z:
        z.writestr("word/document.xml", f"<document><body><p><t>{text}</t></p></body></document>")
        z.writestr("word/media/unused", b"original-only")
    return data.getvalue()


class Store(unittest.TestCase):
    def setUp(self):
        self.root = support.isolate(self)
        self.enterContext(patch.object(jobs.audio_files, "duration", return_value=2))
        self.enterContext(patch.object(ollama, "ensure_local"))
        self.enterContext(patch.object(ollama, "release"))
        self.enterContext(patch.object(ollama, "call", side_effect=AssertionError))
        self.generate = self.enterContext(patch.object(ollama, "generate", side_effect=self.answer))
        self.j = self.register()

    @staticmethod
    def answer(model, prompt, **options):
        if prompt.startswith(materials.PROMPT):
            return "制度・事業名|" + WORD, "stop"
        return AFTER if WORD in prompt else BEFORE, "stop"

    def register(self):
        status, data = jobs.register("星の粒.mp3", len(SOUND), corrector=support.MODEL)
        self.assertEqual(status, 201)
        return jobs.store.get(data["id"])

    def add(self, j=None, text=TEXT):
        data = document(text)
        code, item = jobs.add_material(j or self.j, NAME, io.BytesIO(data), len(data))
        self.assertEqual(code, 201)
        return item["id"]

    def upload(self, j):
        self.assertEqual(jobs.upload(j, io.BytesIO(SOUND), len(SOUND), inside=True), 200)

    def process(self, j=None):
        j = j or self.j
        folder = jobs.directory(j)
        if j["state"] == "ready":
            self.upload(j)
        jobs.update(j, state="running", started=time.time())
        heard = dict(wl=BEFORE, qa="今年の星砂改修作業です。", pk="今年の星図な回収事業です。")
        data = dict(engines=list(heard), chunks=[dict(start=0, end=2, cands=heard)], failed_engines=[], duration=2)
        with (patch.multiple(worker, folder=folder, work=folder),
              patch.dict(os.environ, HERESCRIBE_AUDIO=str(folder / "source")),
              patch.object(worker.resources, "overlap", return_value=False),
              patch.object(worker, "add_speakers", return_value=""),
              patch.object(worker, "report") as progress,
              patch.object(asr, "recognize", return_value=data),
              patch.object(asr, "correct", wraps=asr.correct) as correct):
            (worker.speech if j["kind"] == "speech" else worker.redo)()
            self.assertEqual(correct.call_count, 1)
        jobs.complete(j)
        self.assertEqual(j["state"], "done")
        return correct.call_args.kwargs.get("material_terms", []), [c.args[0] for c in progress.call_args_list]

    def redo(self):
        ask = dict(version=Note(self.j).read()["version"], sections=[0], terms=[], corrector=support.MODEL)
        self.assertEqual(jobs.operate(self.j, "redo", server.Handler.redo_options(self.j, ask)), 202)
        self.assertEqual(self.j["redoTerms"], 0)
        return self.process()[0]

    def test_before(self):
        """@inv INV-RECEIVE-BEFORE 資料だけでは始まらず、録音の受信後に今回の校正に渡る。"""
        key = self.add()
        self.assertEqual(self.j["state"], "ready")
        self.generate.assert_not_called()
        self.upload(self.j)
        self.assertEqual(self.j["state"], "queued")
        self.assertEqual(jobs.add_material(self.j, NAME, io.BytesIO(b"x"), 1)[0], 409)
        words, stages = self.process()
        self.assertLess(stages.index("資料を読んでいます"), stages.index("校正"))
        self.assertEqual([(w.text, w.count, w.variants) for w in words], [(WORD, 2, ("星雪回収事業",))])
        self.assertEqual(Note(self.j).materials(key)["state"], "used")
        self.assertEqual(Note(self.j).read()["parts"][0]["text"], AFTER)

    def test_after_and_remove(self):
        """@inv INV-RECEIVE-AFTER 済んだノートに同名の資料を足し、一方だけ外せる。"""
        self.process()
        note = Note(self.j)
        mark = jobs.state_mark(self.j)
        a, b = self.add(), self.add(text="月の風船")
        self.assertNotEqual(a, b)
        self.assertEqual(jobs.operate(self.j, "delete", dict(mark=mark)), 409)
        self.assertEqual(jobs.remove_material(self.j, a), 200)
        self.assertIsNone(Materials(jobs.directory(self.j)).find(a))
        self.assertEqual(note.materials(b)["sections"][0]["text"], "月の風船")
        self.assertEqual(note.read()["parts"][0]["text"], BEFORE)
        self.assertEqual(len(note.materials()["items"]), 1)

    def test_download_holds_only_its_own_material(self):
        """原本の送信中は Windows でも途中まで消さない。閉じたら外せる。"""
        a, b = self.add(), self.add()
        stream, _ = Note(self.j).original(a)
        with stream:
            self.assertEqual(jobs.remove_material(self.j, a), 409)
            self.assertEqual(jobs.remove_material(self.j, b), 200)
            self.assertEqual(stream.read(4), b"PK\x03\x04")
            self.assertEqual(Note(self.j).materials(a)["name"], NAME)
        self.assertEqual(jobs.remove_material(self.j, a), 200)

    def test_reader_uses_platform_process_options(self):
        """資料の読み取りも、Windows で窓を出さない起動方法を使う。"""
        import material_store
        import system

        with patch.object(material_store.subprocess, "Popen") as start:
            start.return_value.__enter__.return_value.wait.return_value = 0
            self.assertIsNone(material_store.parse(self.root / "source.pdf", threading.Event(), 100))
            self.assertEqual(start.call_args.args[0][:len(system.PYTHON)], system.PYTHON)
            for key, value in system.APART.items():
                self.assertEqual(start.call_args.kwargs[key], value)

    def test_delete(self):
        """@inv INV-DELETE-WITH-NOTE ノートと一緒に原本・文字・用語も消える。"""
        self.add()
        self.process()
        folder = jobs.directory(self.j)
        self.assertTrue(list(folder.rglob("terms.json")))
        self.assertEqual(jobs.operate(self.j, "delete"), 202)
        jobs.tick()
        self.assertFalse(folder.exists())

    def test_audio_only(self):
        """@inv INV-KEEP-ON-AUDIO-DELETE 手動・日数・容量での音声削除は資料に触れない。"""
        for how in ("manual", "days", "limit"):
            j = self.register()
            key = self.add(j)
            self.process(j)
            folder = jobs.directory(j)
            self.assertGreater(jobs.used(), len(SOUND) + len(document()))
            self.assertEqual(jobs.audio_sizes([j]), [(j, len(SOUND))])
            if how == "manual":
                self.assertEqual(jobs.delete_sounds([j["id"]]), [j["id"]])
            elif how == "days":
                jobs.expire(j, j["created"] + 4 * 86400)
            else:
                jobs.keeper.policy = retention.Policy(0, 0, 1)
                with patch.object(jobs, "audio_sizes", return_value=[(j, 10**9)]):
                    jobs.trim(time.time())
            self.assertFalse((folder / "source").exists())
            row = Note(j).materials(key)
            self.assertTrue(row["original"])
            self.assertEqual(row["terms"][0]["text"], WORD)

    def test_concurrent(self):
        """@inv INV-NO-MIX 同じ録音名、同じ資料名で同時登録しても用語・原本が交ざらない。"""
        sync = threading.Barrier(2)

        def send(word):
            with jobs.lock:
                j = self.register()
            sync.wait(5)
            key = self.add(j, word)
            self.upload(j)
            return j, key

        names = [WORD, "月粒観測会"]
        with ThreadPoolExecutor(2) as pool:
            a, b = pool.map(send, names)
        self.generate.side_effect = lambda *args, **kwargs: ("制度・事業名|" + "\n制度・事業名|".join(names), "stop")
        for (j, key), word, other in ((a, names[0], b[1]), (b, names[1], a[1])):
            with self.assertRaises(Gone):
                Note(j).original(other)
            self.assertEqual(jobs.remove_material(j, other), 409)
            self.assertEqual([w.text for w in self.process(j)[0]], [word])
            stream, _ = Note(j).original(key)
            with stream, ZipFile(stream) as archive:
                self.assertIn(word.encode(), archive.read("word/document.xml"))
            self.assertEqual(jobs.remove_material(j, other), 404)

    def test_cancel(self):
        """@inv INV-CANCEL-CLEAN 途中の切断・取り消し・再起動で未確定の写しは残らない。"""
        j = self.j
        self.assertEqual(jobs.add_material(j, NAME, io.BytesIO(b"x"), 2)[0], 400)
        files = Materials(jobs.directory(j))
        self.assertEqual(list(files.root.iterdir()), [])
        self.assertFalse(jobs.receiving.busy())

        def cancel(n):
            self.assertTrue(jobs.busy(j))
            self.assertEqual(jobs.upload(j, io.BytesIO(SOUND), len(SOUND)), 409)
            jobs.operate(j, "delete")
            jobs.tick()
            return b"x"

        stream = io.BytesIO()
        stream.read = cancel
        self.assertEqual(jobs.add_material(j, NAME, stream, 2)[0], 410)
        self.assertFalse(jobs.receiving.busy())
        jobs.tick()
        self.assertFalse(files.root.exists())
        j = self.register()
        self.process(j)
        key = self.add(j)
        files = Materials(jobs.directory(j))
        (files.stage() / "source.pdf").write_bytes(b"part")
        (files.find(key) / "terms.tmp").write_bytes(b"part")
        jobs.store.items.clear()
        with patch.object(jobs.config, "check_private"):
            jobs.init()
        self.assertEqual(list(files.root.iterdir()), [files.find(key)])
        self.assertFalse((files.find(key) / "terms.tmp").exists())

    def test_failure(self):
        """@inv INV-FAIL-STILL-FINISH 壊れたファイルも抜き出しの例外も、録音の完了を妨げない。"""
        code, bad = jobs.add_material(self.j, "星影.pdf", io.BytesIO(b"bad"), 3)
        self.assertEqual((code, bad["state"], bad["reason"], bad["original"]), (422, "failed", "broken", False))
        key = self.add()
        with patch.object(materials, "extract", side_effect=RuntimeError(TEXT)):
            self.assertFalse(self.process()[0])
        note = Note(self.j)
        self.assertEqual(note.read()["parts"][0]["text"], BEFORE)
        self.assertEqual(note.materials(key)["reason"], "extract")
        self.assertNotIn(TEXT, json.dumps(note.materials(), ensure_ascii=False))
        self.assertTrue(self.redo())

    def test_redo(self):
        """@inv INV-REDO-USES 辞書なしでも、後から付けた資料を使い、次は保存した用語を使う。"""
        self.process()
        self.add()
        note = Note(self.j)
        self.assertEqual(self.redo()[0].text, WORD)
        self.assertNotIn("material_changes", note.read())
        note.discard_redo()
        with patch.object(materials, "extract") as extract:
            self.assertEqual(self.redo()[0].variants, ("星雪回収事業",))
            extract.assert_not_called()
        proposal = note.redo()
        note.use_redo(proposal["id"], proposal["version"], [0])
        self.check_marks(note)

    def check_marks(self, note):
        current = note.read()
        self.assertEqual(current["parts"][0]["text"], AFTER)
        mark, = current["material_changes"]
        self.assertEqual((mark["at"], mark["end"], mark["before"], mark["term"]), (3, 9, "星砂改修事業", WORD))
        result = note.edit(dict(version=current["version"], changes={"0": "次は " + AFTER}))
        self.assertEqual(result["material_changes"][0]["at"], 6)
        result = note.edit(dict(version=result["version"], changes={}, split=dict(index=0, at=6, speaker="話者2")))
        mark, = result["material_changes"]
        self.assertEqual((mark["index"], mark["at"]), (1, 0))
        result = note.edit(dict(version=result["version"], changes={"1": "取り消しです。"}))
        self.assertFalse(result["material_changes"])
        self.assertFalse(note.read().get("material_changes"))

    def test_no_model_then_retry(self):
        jobs.update(self.j, corrector=None)
        key = self.add()
        self.assertFalse(self.process()[0])
        self.generate.assert_not_called()
        self.assertEqual(Note(self.j).materials(key)["reason"], "noModel")
        self.assertTrue(self.redo())
        self.assertEqual(Note(self.j).materials(key)["state"], "used")

    def test_backup(self):
        """@inv INV-BACKUP-TEXT-ONLY zip と単独書き出しに原本がなく、復元先で文字・用語を読める。"""
        self.add()
        self.process()
        raw = Note(self.j).archive("0")
        stream = io.BytesIO()
        with ZipFile(stream, "w") as z:
            row = backup.add(z, self.j, 1, True)
        with ZipFile(stream) as z:
            self.assertEqual(z.read(row["note"]), raw)
            for entry in z.namelist():
                self.assertNotIn(b"original-only", z.read(entry))
            jobs.operate(self.j, "delete")
            jobs.tick()
            self.assertEqual(backup.bring(z, row), "notes")
        j = jobs.store.get(self.j["id"])
        self.assertTrue(jobs.has_audio(j))
        self.assertEqual(jobs.operate(j, "redo"), 409)
        note = Note(j)
        item, = note.materials()["items"]
        detail = note.materials(item["id"])
        self.assertEqual((item["original"], item["name"]), (False, NAME))
        self.assertEqual(detail["sections"][0]["text"], TEXT)
        self.assertEqual(detail["terms"][0]["count"], 2)
        with self.assertRaises(Gone):
            note.original(item["id"])
        self.check_marks(note)

    def with_minutes(self, *texts):
        for text in texts:
            self.add(text=text)
        self.process()
        (jobs.directory(self.j) / "minutes").write_text("星砂を集める")
        record = dict(name="議事録", model=support.MODEL, version="0", finished=self.j["finished"])
        jobs.update(self.j, records=dict(minutes=record))
        return Note(self.j).archive("0")

    def roundtrip_limited(self, limit):
        with patch.object(note_archive, "LIMIT", limit):
            raw = Note(self.j).archive("0")
            self.assertLessEqual(len(raw), limit)
            data = note_archive.unpack(raw)
            self.assertEqual(data["parts"][0]["original"], AFTER)
            self.assertEqual(data["documents"]["minutes"]["text"], "星砂を集める")
            self.assertEqual(data["audioFingerprint"], self.j["audioFingerprint"])
            stream = io.BytesIO()
            with ZipFile(stream, "w") as z:
                row = backup.add(z, self.j, 1, True)
            self.assertIsNotNone(row)
            with ZipFile(stream) as z:
                self.assertEqual(z.read(row["note"]), raw)
                self.assertEqual(z.read(row["audio"]), SOUND)
                jobs.operate(self.j, "delete")
                jobs.tick()
                self.assertEqual(backup.bring(z, row), "notes")
        restored = jobs.store.get(self.j["id"])
        self.assertEqual(Note(restored).read()["parts"][0]["text"], AFTER)
        self.assertEqual((jobs.directory(restored) / "minutes").read_text(), "星砂を集める")
        self.assertEqual((jobs.directory(restored) / "source").read_bytes(), SOUND)
        return Note(restored)

    def test_oversized_material(self):
        """@inv INV-BACKUP-TEXT-ONLY 資料だけで上限を超えても本文・文書・音声と用語を戻せる。"""
        full = self.with_minutes(TEXT + "雲" * 2000)
        self.assertGreater(len(json.loads(full)["materials"][0]["sections"][0]["text"].encode()), 4096)
        restored = self.roundtrip_limited(4096)
        item, = restored.materials()["items"]
        self.assertEqual((item["name"], item["state"], item["reason"]), (NAME, "partial", "textOmitted"))
        detail = restored.materials(item["id"])
        self.assertEqual(detail["sections"], [])
        self.assertEqual(detail["terms"], json.loads(full)["materials"][0]["terms"])
        # 復元した資料の再書き出しでも、省略の印と用語を保つ。
        saved = note_archive.unpack(restored.archive(restored.read()["version"]))["materials"][0]
        self.assertEqual((saved["issue"], saved["terms"]), ("textOmitted", detail["terms"]))

    def test_combined_material_size(self):
        """@inv INV-BACKUP-TEXT-ONLY 複数資料の合計が上限を超えても本文・文書・音声と入る資料を戻せる。"""
        full = self.with_minutes(TEXT + "雪" * 200, TEXT + "雲" * 200)
        with patch.object(note_archive, "LIMIT", len(full)):
            self.assertEqual(Note(self.j).archive("0"), full)
        restored = self.roundtrip_limited(len(full) - 1)
        items = restored.materials()["items"]
        self.assertCountEqual([r["reason"] for r in items], [None, "textOmitted"])
        for item in items:
            detail = restored.materials(item["id"])
            self.assertEqual(bool(detail["sections"]), item["reason"] is None)
            self.assertEqual(detail["terms"][0]["text"], WORD)

    def test_only_name_or_no_room(self):
        """@inv INV-BACKUP-TEXT-ONLY 用語や名前まで入らなくても本文の分は削らない。"""
        data = json.loads(self.with_minutes(TEXT))
        row, = data["materials"]
        row.update(sections=[], terms=[], issue="textOmitted", partial=True)
        for key in (None, "materials", "material_changes"):
            if key:
                del data[key]
            size = len(json.dumps(data, ensure_ascii=False, separators=(",", ":")).encode())
            with patch.object(note_archive, "LIMIT", size):
                raw = Note(self.j).archive("0")
                self.assertEqual(json.loads(raw), data)
                note_archive.unpack(raw)

    def test_omission_requires_empty_sections_and_checked_terms(self):
        """@inv INV-BACKUP-TEXT-ONLY 省略の印で文字のある資料の照合や用語の型検査を逃れられない。"""
        data = json.loads(self.with_minutes(TEXT))
        row, = data["materials"]
        row.update(issue="textOmitted", partial=True)
        with self.assertRaises(ValueError):
            note_archive.unpack(json.dumps(data).encode())
        row["sections"] = []
        for fields in (dict(count=True), dict(count=0), dict(kind="別の種類"), dict(text="雲\n雪"),
                       dict(variants=["星砂回収事\n"]), dict(variants=["別"])):
            copy = deepcopy(data)
            copy["materials"][0]["terms"][0].update(fields)
            with self.subTest(fields=fields), self.assertRaises(ValueError):
                note_archive.unpack(json.dumps(copy).encode())

    def test_untrusted_archive(self):
        self.add()
        self.process()
        data = json.loads(Note(self.j).archive("0"))
        for path, bad in [
            (["name"], "../../a.pdf"), (["name"], "a.html"), (["size"], True), (["id"], "a"*32),
            (["sections", 0, "number"], -1), (["sections", 0, "text"], "\0"),
            (["terms", 0, "kind"], "非対応"), (["terms", 0, "count"], 500),
            (["terms", 0, "text"], "資料にない"), (["terms", 0, "variants"], ["別"]),
            (["original"], True), (["issue"], "任意の文"),
        ]:
            copy = deepcopy(data)
            row = copy["materials"][0]
            for key in path[:-1]:
                row = row[key]
            row[path[-1]] = bad
            with self.subTest(path=path), self.assertRaises(ValueError):
                note_archive.unpack(json.dumps(copy).encode())
        data["material_changes"][0]["end"] = 999
        with self.assertRaises(ValueError):
            note_archive.unpack(json.dumps(data).encode())
        del data["materials"], data["material_changes"]
        self.assertNotIn("materials", note_archive.unpack(json.dumps(data).encode()))

    def test_http(self):
        url = support.serve(self)
        job = "/jobs/" + self.j["id"]
        path = job + "/materials"
        auth = {"Origin": url, "X-Voice": "1", "Cookie": "local_transcribe_" + url.rsplit(":", 1)[1] + "=" + server.session}

        def request(method, target, body=None, **headers):
            connection = http.client.HTTPConnection(url.split("//")[1], timeout=10)
            try:
                connection.request(method, target, body, {**auth, **headers})
                response = connection.getresponse()
                return response.status, response.read(), response.headers
            finally:
                connection.close()

        data = document()
        name = {"X-Material-Name": quote(NAME)}
        for header, status in [({"Cookie": ""}, 401), ({"X-Voice": "0"}, 403), ({"Origin": "other"}, 403),
                               ({"X-Material-Name": "..%2Fa.pdf"}, 400), ({"X-Material-Name": "a.html"}, 400)]:
            self.assertEqual(request("POST", path, data, **{**name, **header})[0], status)
        with patch.object(jobs, "available", return_value=len(data) - 1):
            self.assertEqual(request("POST", path, data, **name)[0], 507)
        code, body, _ = request("POST", path, data, **name)
        self.assertEqual(code, 201)
        item = path + "/" + json.loads(body)["id"]
        self.assertEqual(json.loads(request("GET", path)[1])["items"], [json.loads(body)])
        self.assertEqual(json.loads(request("GET", item)[1])["sections"][0]["text"], TEXT)
        self.assertEqual(request("GET", item + "/original", Cookie="")[0], 401)
        status, original, headers = request("GET", item + "/original")
        self.assertEqual((status, original), (200, data))
        self.assertEqual(headers["Content-Type"], "application/octet-stream")
        self.assertTrue(headers["Content-Disposition"].startswith("attachment;"))
        self.assertEqual(headers["X-Content-Type-Options"], "nosniff")
        self.assertEqual(request("PUT", job, SOUND)[0], 200)
        self.process()
        listing = json.loads(request("GET", "/jobs")[1])
        for secret in (NAME, WORD, TEXT):
            self.assertNotIn(secret, json.dumps(listing, ensure_ascii=False))
        self.assertEqual(request("DELETE", item)[0], 200)
        self.assertEqual(request("GET", item + "/original")[0], 404)

    def test_blank_pdf(self):
        from pypdf import PdfWriter

        data = io.BytesIO()
        writer = PdfWriter()
        writer.add_blank_page(width=100, height=100)
        writer.write(data)
        code, row = jobs.add_material(self.j, "夢色.pdf", io.BytesIO(data.getvalue()), len(data.getvalue()))
        self.assertEqual((code, row["blankPages"], row["reason"]), (422, [1], "empty"))
        self.process()
        self.assertEqual(note_archive.unpack(Note(self.j).archive("0"))["materials"][0]["issue"], "empty")

    def test_partial(self):
        def partial(doc, model):
            doc.partial = True
            return [materials.Term(WORD, "制度・事業名", 2, ("星雪回収事業",))]

        key = self.add()
        with patch.object(materials, "extract", side_effect=partial):
            self.assertTrue(self.process()[0])
        self.assertEqual(Note(self.j).materials(key)["state"], "partial")
        self.assertTrue(self.redo())
        self.assertEqual(Note(self.j).materials(key)["state"], "partial")

    def test_received_text_before_redo(self):
        """後から追加してまだ一度も処理していない資料も、取り出した文字を保存する。"""
        self.process()
        self.add()
        raw = Note(self.j).archive("0")
        status, view = jobs.import_note(note_archive.unpack(raw))
        self.assertEqual(status, 201)
        restored = Note(jobs.store.get(view["id"]))
        item, = restored.materials()["items"]
        self.assertEqual((item["state"], item["original"]), ("pending", False))
        self.assertEqual(restored.materials(item["id"])["sections"][0]["text"], TEXT)

    def test_space_for_extracted_text(self):
        data = document()
        with patch.object(jobs.shutil, "disk_usage") as disk:
            disk.return_value.free = jobs.FREE_FLOOR + self.j["size"] + len(data) + 1
            self.assertEqual(jobs.add_material(self.j, NAME, io.BytesIO(data), len(data))[0], 507)
        self.assertFalse(jobs.receiving.busy())
        self.assertFalse(Note(self.j).materials()["items"])

    def test_abandon_ready(self):
        self.add()
        j = self.j
        jobs.expire(j, j["receivedMaterial"] + 601)
        jobs.tick()
        self.assertFalse(jobs.directory(j).exists())

    def test_untrusted_backup_member(self):
        self.add()
        self.process()
        data = json.loads(Note(self.j).archive("0"))
        data["materials"][0]["sections"][0]["text"] = "別の資料"
        raw = io.BytesIO()
        with ZipFile(raw, "w") as z:
            z.writestr("note.json", json.dumps(data))
        key = "b" * 32
        with ZipFile(raw) as z, self.assertRaises(ValueError):
            backup.bring(z, dict(id=key, audio=None, note="note.json", created=1, finished=2))
        self.assertFalse((self.root / key).exists())
