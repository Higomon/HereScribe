"""架空のノートと添付資料を使って、文書作成の入口から確かめる。"""

from contextlib import redirect_stderr, redirect_stdout
import io
import json
import re
import shutil
import subprocess
import sys
import time
import unittest
from unittest.mock import patch
from zipfile import ZipFile

from . import support
from .test_material_store import document
import agent_base
import backup
import connect
import jobs
import material_store
import materials
import mcp
import note_archive
import note_store
import ollama
import reports
import server
import worker

NAME = "青空観測の別紙.docx"
VOICE = "[0:00:01]\n星砂航房に木札の見本を頼む。\n\n―――\n録音（0:00:30）\n"
PAGE = "星砂工房　木札の見本　別紙の暗号色"
PAIR = "星砂航房（ほしずなこうぼう）→星砂工房（ほしずなこうぼう）"


class NoteMinutes(unittest.TestCase):
    def setUp(self):
        self.root = support.isolate(self)
        self.enterContext(patch.object(jobs.audio_files, "duration", return_value=30))
        self.enterContext(patch.object(ollama, "default", return_value=support.MODEL))
        self.enterContext(patch.object(ollama, "call", side_effect=self.answer))
        self.calls = []
        self.progress = []
        self.log = io.StringIO()

    def note(self, text=VOICE, language="ja"):
        status, info = jobs.register("合成.mp3", 4, language=language)
        self.assertEqual(status, 201)
        j = jobs.store.get(info["id"])
        self.assertEqual(jobs.upload(j, io.BytesIO(b"test"), 4, inside=True), 200)
        (jobs.directory(j) / "result").write_text(text)
        jobs.complete(j)
        return j

    def add(self, j, page=PAGE):
        data = document(page)
        code, row = jobs.add_material(j, NAME, io.BytesIO(data), len(data))
        self.assertEqual(code, 201)
        return material_store.Materials(jobs.directory(j)).find(row["id"])

    def answer(self, method, path, data, *args, **kwargs):
        self.assertEqual(method, "POST")
        if path == "/api/show":
            return {}
        self.assertEqual(path, "/api/generate")
        q = data["prompt"]
        self.calls.append(q)
        if q.startswith(("1日の録音", "Sort the transcript")):
            text = "\n".join(n + (":P" if "家族旅行" in line or "picnic" in line else ":B")
                             for n, line in re.findall(r"^(\d+)\. (.+)", q, re.M))
        elif q.startswith("次の【発言】"):
            text = PAIR if "星砂工房" in q else "なし"
        elif "<<<" in q:
            text = "星砂工房の作業" if "星砂工房に木札" in q else "作業"
        else:
            text = "【概要】\n" + ("星砂工房に依頼" if "星砂工房の作業" in q else "確認")
        return dict(response=text, done_reason="stop")

    def make(self, j, kind="minutes", **opts):
        opts.setdefault("template", reports.LANGUAGES[jobs.language(j)]["defaults"][kind])
        self.assertEqual(jobs.operate(j, "minutes", dict(kind=kind, model=support.MODEL, **opts)), 202)
        return self.process(j)

    def process(self, j):
        self.calls.clear()
        self.progress.clear()
        jobs.clean_work(j)
        folder = jobs.directory(j)
        jobs.update(j, state="running", started=time.time())
        send = worker.report

        def progress(stage, value):
            send(stage, value)
            view = jobs.info(j)
            self.progress.append((view["stage"], view["percent"]))

        with (patch.multiple(worker, folder=folder, work=folder / "work", report=progress),
              patch.object(sys, "argv", ["worker.py", "minutes"]),
              redirect_stdout(self.log), redirect_stderr(self.log)):
            worker.main()
        jobs.complete(j)
        jobs.tidy(j)
        return (folder / j["report"]["kind"]).read_text()

    def test_current_attachments(self):
        """@inv INV-MIN-USES-NOTE 連続する別のノート、追加・取り外しと再作成。"""
        a, b = self.note(), self.note()
        first = self.add(a)
        self.add(b, "月光工房の木札")
        self.assertIn("星砂工房に依頼", self.make(a))
        self.assertNotIn("月光工房", "".join(self.calls))
        self.make(b)
        self.assertIn("月光工房", self.calls[0])
        self.assertNotIn("星砂工房", "".join(self.calls))
        self.assertEqual(jobs.remove_material(a, first.name), 200)
        before = self.make(a)
        self.assertEqual(len(self.calls), 1)
        self.assertNotIn("星砂工房", before)
        self.add(a)
        self.assertIn("星砂工房に依頼", self.make(a))
        self.assertEqual((jobs.directory(a) / "result").read_text(), VOICE)

    def test_short_and_missing_cache(self):
        """@inv INV-MIN-SHORT 未抽出の資料をその場で読み、短い本文でも対・抜き出し・仕上げを通す。"""
        j = self.note()
        path = self.add(j)
        (path / "text.json").unlink()
        with patch.object(materials, "extract") as terms:
            self.assertIn("星砂工房に依頼", self.make(j))
            terms.assert_not_called()
        self.assertTrue((path / "text.json").is_file())
        pair, extract, core, topics = self.calls
        self.assertIn(PAGE, pair)
        self.assertIn("<<<", extract)
        self.assertIn(PAGE, extract)
        self.assertNotIn("別紙の暗号色", core + topics)
        self.make(j, "summary")
        self.assertIn("<<<", self.calls[1])
        self.assertEqual(len(self.calls), 3)

    def test_partial_and_unreadable(self):
        """@inv INV-MIN-FAIL-STILL 一部だけの文字を使い、全滅なら資料なしと同じ依頼と結果。"""
        j = self.note()
        baseline = self.make(j), list(self.calls)
        for data in (b"not a file", bytes.fromhex("d0cf11e0a1b11ae1")):
            code, _ = jobs.add_material(j, NAME, io.BytesIO(data), len(data))
            self.assertEqual(code, 422)
        empty = document("   ")
        code, row = jobs.add_material(j, NAME, io.BytesIO(empty), len(empty))
        self.assertEqual((code, row["reason"]), (422, "empty"))
        broken = self.add(j)
        (broken / "text.json").write_bytes(b"{")
        missing = self.add(j)
        (missing / "text.json").unlink()
        with patch.object(material_store, "parse", side_effect=RuntimeError(NAME + PAGE)):
            self.assertEqual((self.make(j), self.calls), baseline)
            self.assertEqual(self.log.getvalue(), "")
        good = self.add(j)
        material_store.write(good / "text.json", [dict(number=1, text=""), dict(number=2, text=PAGE)])
        material_store.write(good / "terms.json", dict(terms=[], issue="partial", partial=True))
        self.assertIn("星砂工房に依頼", self.make(j))

    def test_without_materials(self):
        """@inv INV-MIN-USES-NOTE 資料なしの worker の依頼文と結果は既存の入口と同一。"""
        for lang in ("ja", "en"):
            for size in (1, 700):
                j = self.note("[0:00:01]\n" + "木札の見本の準備について検討します。" * size, lang)
                config = dict(kind="minutes", model=support.MODEL, template=reports.LANGUAGES[lang]["defaults"]["minutes"])
                self.calls.clear()
                expected = reports.generate(note_store.transcript(jobs.directory(j), footer=False), config,
                                            lambda *_: None, lang)
                sent = list(self.calls)
                self.assertEqual(self.make(j), expected)
                self.assertEqual(self.calls, sent)

    def test_sides(self):
        """@inv INV-MIN-SIDES 仕分けは発言だけ。次第の優先や表紙があっても逆側の話を渡さない。"""
        j = self.note("[0:00:01]\n木札の見積を頼む。\n\n[0:00:12]\n家族旅行の宿を予約する。")
        self.add(j, "次第　次回 6月9日 家族旅行の温泉宿\n木札の見積　青空商会")
        for kind, wanted, other in (("workday", "青空商会", "温泉宿"), ("homeday", "温泉宿", "青空商会")):
            result = self.make(j, kind)
            if kind == "workday":
                sort = self.calls.pop(0)
                self.assertIn("家族旅行", sort)
                self.assertNotIn("温泉宿", sort)
                self.assertNotIn("青空商会", sort)
            self.assertIn(wanted, self.calls[0])
            self.assertIn(wanted, self.calls[1])
            self.assertNotIn(other, "".join(self.calls) + result)
            self.assertNotIn("家族旅行" if kind == "workday" else "木札", "".join(self.calls))
        self.make(j, source="business")
        self.assertNotIn("温泉宿", "".join(self.calls))
        self.assertIn("青空商会", self.calls[0])
        en = self.note("[0:00:01]\nPrepare the telescope.\n\n[0:00:12]\nFamily picnic.", "en")
        self.add(en, "Agenda: Next meeting May 15, family picnic. Telescope delivery schedule.")
        self.make(en, source="business")
        self.assertNotIn("picnic", "".join(self.calls[1:]))
        self.assertIn("Telescope delivery", self.calls[1])

    def test_side_protects_spelling_on_excluded_page(self):
        """@inv INV-MIN-SIDES 除外したページは元の表記を守るためだけに使い、置換先には使わない。"""
        body = "[0:00:01]\n木札にみずにわ、なみどけい、あおすなと書く。"
        pages = ["木札の見本　水庭、青砂", "旅行先　みずにわ、波時計"]
        pairs = ("みずにわ（みずにわ）→水庭（みずにわ）\n"
                 "なみどけい（なみどけい）→波時計（なみどけい）\n"
                 "あおすな（あおすな）→青砂（あおすな）")
        for kind in ("workday", "homeday"):
            replies = [(pairs, "stop"), ("要点", "stop"), ("結果", "stop")]
            with patch.object(ollama, "generate", side_effect=replies) as ai:
                reports.generate(body, dict(kind=kind, model=support.MODEL), lambda *_: None, materials=pages)
            check, extract, finish = [call.args[1] for call in ai.call_args_list]
            self.assertIn(pages[0], check)
            self.assertNotIn("旅行先", check + extract + finish)
            self.assertNotIn("波時計", check + extract + finish)
            self.assertIn("木札にみずにわ、なみどけい、青砂と書く。", extract)

    def test_local_and_cancel(self):
        """@inv INV-MIN-LOCAL クラウドは資料を読む前に拒否し、接続失敗や中止を握りつぶさない。"""
        j = self.note()
        self.add(j)
        self.assertEqual(ollama.HOST, "127.0.0.1")
        with (patch.object(ollama, "call", return_value={"remote_host": "remote"}) as call,
              patch.object(worker.Materials, "pages") as pages, self.assertRaises(SystemExit)):
            self.make(j)
        pages.assert_not_called()
        self.assertEqual(call.call_count, 1)
        self.assertEqual(call.call_args.args[1], "/api/show")
        for message in ("", "Ollama に接続できません。"):
            with patch.object(ollama, "call", side_effect=[{}, ollama.OllamaError(message)]) as call:
                with patch.object(worker, "folder", jobs.directory(j)), self.assertRaises(ollama.OllamaError) as error:
                    worker.minutes()
                self.assertEqual(str(error.exception), message)
                self.assertEqual(call.call_count, 2)

    def test_restore(self):
        """@inv INV-MIN-USES-NOTE 単独の受け渡しとバックアップ復元。省略資料の用語は使わない。"""
        j = self.note()
        self.add(j)
        large = self.add(j, "月の観測" * 2000)
        material_store.write(large / "terms.json", dict(issue=None, terms=[
            dict(text="月の観測", kind="専門用語", count=2000, variants=[])]))
        stream = io.BytesIO()
        with patch.object(note_archive, "LIMIT", 4096), ZipFile(stream, "w") as z:
            row = backup.add(z, j, 1, False)
        with ZipFile(stream) as z:
            data = note_archive.unpack(z.read(row["note"]))
            omitted, = [m for m in data["materials"] if m["issue"] == "textOmitted"]
            self.assertTrue(omitted["terms"])
            jobs.operate(j, "delete")
            jobs.tick()
            self.assertEqual(backup.bring(z, row), "silent")
        code, info = jobs.import_note(data)
        self.assertEqual(code, 201)
        for key in (j["id"], info["id"]):
            self.assertIn("星砂工房に依頼", self.make(jobs.store.get(key)))
            self.assertNotIn("月の観測", "".join(self.calls))

    def test_unexpected_error_locations(self):
        """@inv INV-MIN-NO-LOG 文書作成の例外は末尾6段の場所だけを残し、資料・例外文・コードを出さない。"""
        j = self.note()
        self.add(j)

        def fail_in_model(model, prompt, **options):
            raise RuntimeError("架空の失敗" + prompt)

        with patch.object(ollama, "generate", fail_in_model), self.assertRaises(SystemExit) as error:
            self.make(j)
        self.assertEqual(error.exception.code, 1)
        log = self.log.getvalue()
        for secret in ("架空の失敗", NAME, "星砂工房", "別紙の暗号色", "raise RuntimeError", "prompt"):
            self.assertNotIn(secret, log)
        lines = log.splitlines()
        self.assertEqual(len(lines), 6)
        for line in lines:
            self.assertRegex(line, r"^\w+\.py:[1-9]\d* \w+$")
        self.assertEqual(lines[-1], f"test_note_minutes.py:{fail_in_model.__code__.co_firstlineno + 1} fail_in_model")

    def test_http_and_privacy(self):
        """@inv INV-MIN-NO-LOG 受付から worker まで通し、成功・失敗とも記録と返事に資料を出さない。"""
        url = support.serve(self)
        self.enterContext(patch.object(connect, "HOST", url.split("//")[1]))
        cookie = "local_transcribe_" + url.rsplit(":", 1)[1] + "=" + server.session
        self.enterContext(patch.object(connect, "enter", return_value=cookie))
        j = self.note()
        path = self.add(j)
        material_store.write(path / "terms.json", dict(terms=[dict(text="用語表の秘密")], issue=None))
        target = "/jobs/" + j["id"] + "/minutes"
        payload = json.dumps(dict(kind="minutes", template=reports.DEFAULTS["minutes"], model=support.MODEL)).encode()
        for fail in (False, True):
            self.assertEqual(agent_base.request(cookie, "POST", target, payload)[0], 202)
            if fail:
                with (patch.object(ollama, "generate", side_effect=RuntimeError(NAME + PAGE + PAIR)),
                      self.assertRaises(SystemExit) as error):
                    self.process(j)
                jobs.update(j, state="failed", error=jobs.failure(j, error.exception.code))
                self.assertEqual(j["state"], "failed")
            else:
                self.assertIn("星砂工房に依頼", self.process(j))
            reply = mcp.call("status", dict(id=j["id"]))
            self.assertFalse(reply["isError"])
            listing = agent_base.listing(cookie)
            self.assertEqual(json.loads(reply["content"][0]["text"])["state"], j["state"])
            public = json.dumps([listing, reply], ensure_ascii=False) + self.log.getvalue()
            for secret in (NAME, "別紙の暗号色", "星砂工房", "用語表の秘密", "ほしずなこうぼう"):
                self.assertNotIn(secret, public)

    @unittest.skipUnless(support.sync_playwright, "Playwright と Chrome が必要")
    def test_screen(self):
        """@inv INV-MIN-SHORT 画面の「議事録を作る」から受付・worker・偽の Ollama まで。"""
        j = self.note()
        self.add(j)
        url = support.serve(self)
        with support.sync_playwright() as tool:
            browser = tool.chromium.launch(channel="chrome")
            page = browser.new_page(locale="ja-JP")
            support.sign_in(page, url)
            page.click("#list button.name")
            page.click("#makeMinutes")
            page.click('#kinds [data-kind="minutes"]')
            with page.expect_response(url + "/jobs/" + j["id"] + "/minutes") as response:
                page.click("#generate")
            self.assertEqual(response.value.status, 202)
            self.assertIn("星砂工房に依頼", self.process(j))
            page.evaluate("refresh()")
            page.locator("#minutesText", has_text="星砂工房に依頼").wait_for()
            browser.close()

    def test_progress(self):
        """@inv INV-MIN-SIDES 複数回の仕分け・照合・抜き出し・仕上げを通して数が戻らない。"""
        j = self.note("[0:00:01]\n" + "木札の見積。" * 1100 + "\n\n[0:00:12]\n" + "木札の見積。" * 1100)
        self.add(j)
        self.make(j, source="business")
        stages, values = zip(*self.progress)
        self.assertEqual(sorted(values), list(values))
        self.assertGreater(stages.count("業務とプライベートを仕分け中"), 1)
        labels = [s for s in stages if s.startswith("発言を整理中")]
        self.assertEqual(labels, [f"発言を整理中（{i}/4）" for i in range(1, 5)])

    @unittest.skipUnless(shutil.which("node") or shutil.which("osascript"), "JavaScript 実行環境が必要")
    def test_progress_translation(self):
        """@inv INV-MIN-SHORT 画面の翻訳関数に worker の進捗をそのまま渡す。"""
        j = self.note()
        self.add(j)
        self.make(j)
        stages = [s for s, _ in self.progress if s.startswith("発言を整理中")]
        code = (support.ROOT / "app/static/i18n.js").read_text()
        script = "const navigator={language:'ja'}, document={documentElement:{dataset:{}}};\n"
        script += code.split("const written=")[0]
        script += "\nconst stages=" + json.dumps(stages) + ";\n"
        script += "const ja=stages.map(say); lang='en'; const result=JSON.stringify([ja, stages.map(say)]);"
        if shutil.which("node"):
            cmd, script = ["node"], script + "console.log(result)"
        else:
            cmd, script = ["osascript", "-l", "JavaScript"], script + "result"
        result = subprocess.check_output(cmd, input=script, text=True, encoding="utf-8")
        self.assertEqual(json.loads(result), [["発言を整理中（1/2）", "発言を整理中（2/2）"],
                                              ["Organizing remarks (1/2)", "Organizing remarks (2/2)"]])


class NextMeeting(unittest.TestCase):
    def test_next_meeting_only(self):
        """@inv INV-MIN-MARK-NEXT 別件の日時と場所が一致しても、次回の行末だけに印を付ける。"""
        for lang, title, place, voice, date, tag in (
            ("ja", "【次回】", "場所：星の間", "次の会議は来月です。", "3月19日", "（資料より）"),
            ("en", "NEXT MEETING", "Location: Star Hall", "Next meeting is next month.", "March 19", " (from materials)"),
        ):
            room = place[3:] if lang == "ja" else "Star Hall"
            old = f"{date} 9:00 {room}"
            page = f"Agenda\n{date} 9:00\n{place}\n11:00"
            body = f"[0:00:00]\n{old}\n" + "[0:10:00]\n…\n" * 12 + f"[0:50:00]\n{voice}"
            text = f"{old}\n{title}\n{date}\n9:00 {room} [0:50:00]\n{room}\n{old} 11:00\n12:00"
            result = reports.report_numbers.mark(text, body, [page], lang)
            self.assertEqual(result, f"{old}\n{title}\n{date}{tag}\n9:00 {room}{tag} [0:50:00]\n"
                                     f"{room}{tag}\n{old} 11:00{tag}\n12:00")
            for spoken in (body + "\n" + old, voice + "\n" + old + "\n" + "作業の話。\n" * 30):
                output = f"{title}\n{old}"
                self.assertEqual(reports.report_numbers.mark(output, spoken, [page], lang), output)

    def test_place_must_be_literal(self):
        """@inv INV-MIN-MARK-NEXT 場所以外の欄、場所の一部、本文にある言い換えの日付と時刻は除く。"""
        text = "【次回】\n3/19 14:30 星の間\n別の部屋"
        page = "次第\n場所：星の間の隣室\n議題：別の部屋\n3月19日14:30"
        self.assertEqual(reports.report_numbers.mark(text, "次回は三月十九日、午後二時半。", [page], "ja"), text)

    def test_adjacent_turns_far_apart(self):
        """@inv INV-MIN-MARK-NEXT 無言の時間を隔てた別件を除き、終わりの返答は残す。"""
        body = "[0:00:00] 話者1：\n集合は9時、星の間です。\n[0:45:00] 話者2：\n次回はいつですか。"
        page = "次第\n次回 9:00\n場所：星の間"
        text = "【次回】\n9:00 星の間"
        self.assertEqual(reports.report_numbers.mark(text, body, [page], "ja"), text + "（資料より）")
        body += "\n[0:45:13]\n九時、星の間です。"
        self.assertEqual(reports.report_numbers.mark(text, body, [page], "ja"), text)
