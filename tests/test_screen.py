"""画面の動き。通信はすべて差し替える。Playwright と Chrome が必要。"""

import os
import re
import tempfile
import time
import unittest
from pathlib import Path
from urllib.parse import unquote, urlsplit

from . import support
import formats
import reports

STATIC = support.ROOT / "app/static"
URL = "http://127.0.0.1:18750/"
SETTINGS = dict(audioDays=0, resultDays=0, dictionary="0", models=["m1:a", "m2:b"], defaultModel="m2:b")
AUDIO = dict(name="test.wav", mimeType="audio/wav", buffer=b"test")


def material(name="星砂の旅.pdf"):
    return dict(name=name, mimeType="application/octet-stream", buffer=b"synthetic")


def dictionary(text):
    return dict(name="用語.txt", mimeType="text/plain", buffer=text.encode("utf-8-sig"))


@unittest.skipUnless(support.sync_playwright, "Playwright と Chrome が必要")
class Screen(unittest.TestCase):
    def setUp(self):
        tool = support.sync_playwright().start()
        self.addCleanup(tool.stop)
        browser = tool.chromium.launch(channel="chrome")
        self.addCleanup(browser.close)
        self.page = browser.new_page(locale="ja-JP", viewport={"width": 375, "height": 812})
        self.page.set_default_timeout(20000)
        self.errors = []
        self.page.on("pageerror", lambda e: self.errors.append(str(e)))
        self.submitted = []
        self.jobs = []
        self.settings = dict(SETTINGS)
        self.words, self.words_fail = [], 0
        self.keep, self.gone, self.kept = dict(audio=0, result=0, bytes=3.4e9, limit=0, percent=80, audioBytes=0, free=5e11), dict(notes=0, audio=0), []
        self.page.route("**/*", self.mock_service)
        self.page.goto(URL)
        self.page.wait_for_selector("#availability.free")

    def mock_service(self, route):
        req = route.request
        path = urlsplit(req.url).path
        if path in support.server.PAGES:
            return route.fulfill(path=STATIC / support.server.PAGES[path])
        if path == "/jobs" and req.method == "GET":
            return route.fulfill(
                json=dict(
                    items=self.jobs,
                    settings=self.settings,
                    twice=getattr(self, "twice", []),
                    music=getattr(self, "music", []),
                    version="1.0.0",
                    update=getattr(self, "update", None),
                    usage=dict(
                        running=sum(j["state"] == "running" for j in self.jobs),
                        waiting=0,
                        longest=86400,
                    ),
                )
            )
        if path == "/jobs" and req.method == "POST":
            self.submitted.append(req.post_data_json["terms"])
            return route.fulfill(status=201, json={"id": "1" * 32})
        if path == "/dictionary" and req.method == "PUT":
            data = req.post_data_json
            if self.words_fail or data["version"] != self.settings["dictionary"]:
                return route.fulfill(status=self.words_fail or 409, json={})
            self.words = data["rows"]
            self.settings["dictionary"] += "1"
        if path == "/dictionary":
            return route.fulfill(json=dict(rows=self.words, version=self.settings["dictionary"]))
        if path == "/formats":
            return route.fulfill(json=formats.view())
        if path == "/keep" and req.method == "POST":
            data = req.post_data_json
            if not data["trial"]:
                self.kept.append((data["audio"], data["result"]))
                self.keep.update({k: data[k] for k in ("audio", "result", "limit", "percent")})
                self.settings.update(audioDays=data["audio"], resultDays=data["result"])
            return route.fulfill(json=self.gone)
        if path == "/keep":
            return route.fulfill(json=self.keep)
        return route.fulfill(json={})

    def tearDown(self):
        self.assertFalse(self.errors)

    def submit(self, files):
        self.page.locator("#pick").set_input_files(files)
        with self.page.expect_request(lambda r: r.method == "PUT"):
            self.page.click("#start")
        return self.submitted[-1]

    def material_service(self, items, corrector=True):
        calls = []

        def serve(route):
            req = route.request
            path = urlsplit(req.url).path
            calls.append((req.method, path))
            self.assertEqual(req.headers.get("x-voice"), "1")
            if req.method == "POST":
                name = unquote(req.headers["x-material-name"])
                error = {"月の鍵.pdf": "encrypted", "欠けた星.docx": "broken"}.get(name)
                item = dict(id=f"{len(items)+1:032x}", name=name, size=9, original=not error, count=0,
                            state="failed" if error else "pending", reason=error, blankPages=[])
                items.append(item)
                return route.fulfill(status=422 if error else 201, json=item)
            if req.method == "DELETE":
                items[:] = [i for i in items if not path.endswith("/" + i["id"])]
                return route.fulfill(json={})
            if path.endswith("/original"):
                return route.fulfill(body=b"synthetic", content_type="application/octet-stream")
            if path.endswith("/materials"):
                return route.fulfill(json=dict(items=items, editable=True, corrector=corrector))
            return route.fulfill(json=dict(sections=[dict(text="氷河に星砂")], terms=[dict(text="星砂")]))

        self.page.route(re.compile(r"/jobs/\w+/materials(?:/.*)?$"), serve)
        return calls

    def material_note(self, *, audio=True, imported=False, marks=None, put=None):
        p = self.page
        self.jobs[:] = [dict(id="2"*32, name="月面の旅.wav", kind="speech", state="done", created=1,
                            hasText=True, hasAudio=audio, imported=imported, clear="none", outputs={})]
        text = "🌙星砂と星砂"
        part = dict(start=5, end=12, text=text, original=text, label="0:00:05", speaker="話者1",
                    cues=[[1, 5, 6], [3, 6, 8], [4, 8, 9], [6, 9, 12]])
        data = dict(parts=[part], version="0", footer="", templates={}, templateNames={}, material_changes=marks or [])
        p.route("**/note", lambda r: put(r) if r.request.method == "PUT" else r.fulfill(json=data))
        p.evaluate("refresh()")
        p.click("#list .name")
        p.wait_for_selector("#reader[open]")

    def test_materials_before_audio(self):
        """@inv INV-UI-BEFORE 複数選択とドロップ、1 件だけ外す、録音は最後。"""
        p, items, sent = self.page, [], []
        self.material_service(items)
        p.on("request", lambda r: sent.append((r.method, urlsplit(r.url).path)) if r.method != "GET" and "/jobs" in r.url else None)
        p.set_input_files("#pick", [AUDIO, dict(AUDIO, name="月.wav")])
        self.assertTrue(p.is_hidden("#materialOption"))
        p.set_input_files("#pick", AUDIO)
        with p.expect_file_chooser() as picker:
            p.click("#materialAdd")
        self.assertTrue(picker.value.is_multiple())
        picker.value.set_files([material("星砂.docx"), material("夢.xlsx"), material("星砂.docx")])
        p.locator("#materialFiles button").nth(1).click()
        p.evaluate("""() => {
          const d=new DataTransfer();
          d.items.add(new File(['synthetic'],'銀河.PPTX'));
          window.dispatchEvent(new DragEvent('drop',{dataTransfer:d}));
        }""")
        self.assertEqual(p.locator("#materialFiles .materialName").all_text_contents(), ["星砂.docx", "星砂.docx", "銀河.PPTX"])
        with p.expect_request(lambda r: r.method == "PUT" and r.url.endswith("1"*32)):
            p.click("#start")
        job = "/jobs/" + "1"*32
        self.assertEqual(sent, [("POST", "/jobs")] + [("POST", job+"/materials")]*3 + [("PUT", job)])
        self.assertEqual([i["name"] for i in items], ["星砂.docx", "星砂.docx", "銀河.PPTX"])

    def test_material_cancel(self):
        """@inv INV-UI-BEFORE 資料を送信中でも登録を取り消せる。"""
        p = self.page
        p.evaluate("""()=>{window.sent=[];window.XMLHttpRequest=class {
          upload={};open(method,path){sent.push([method,path])} setRequestHeader(){} send(){}
          abort(){window.aborted=true;this.status=0;this.onloadend()}
        }}""")
        p.set_input_files("#pick", AUDIO)
        p.set_input_files("#materialPick", [material(), material()])
        p.click("#start")
        with p.expect_request(lambda r: r.method == "DELETE" and r.url.endswith("1"*32)):
            p.click("#taskAction")
        p.wait_for_selector("#start:enabled")
        self.assertTrue(p.evaluate("window.aborted"))
        self.assertEqual(p.evaluate("window.sent"), [["POST", "./jobs/" + "1"*32 + "/materials"]])
        p.set_input_files("#pick", dict(AUDIO, name="次の月.wav"))
        self.assertEqual(p.locator("#materialFiles .materialRow").count(), 0)

    def test_bad_material_stops_before_audio(self):
        """@inv INV-UI-BAD-RED 最後まで確認し、不備をまとめて赤く示す。大きな開始ボタンで一度に外す。"""
        p, items, sent = self.page, [], []
        self.material_service(items)
        p.on("request", lambda r: sent.append(r.method) if r.method in ("PUT", "DELETE") else None)
        p.set_input_files("#pick", AUDIO)
        names = ["星砂の旅.pdf", "月の鍵.pdf", "欠けた星.docx", "銀の月.xlsx"]
        p.set_input_files("#materialPick", [material(name) for name in names])
        p.click("#start")
        bad = p.locator("#materialFiles .materialRow").nth(1)
        bad.get_by_text("パスワード付き").wait_for()
        p.wait_for_selector("#start:enabled")
        self.assertEqual(sent, ["DELETE"])
        self.assertEqual([i["name"] for i in items], names)
        rows = p.locator("#materialFiles .materialRow")
        self.assertEqual(rows.nth(2).locator("small").inner_text(), "壊れている")
        self.assertEqual(p.locator("#materialFiles button").all_text_contents(), ["外す"] * 4)
        colors = rows.evaluate_all("rows=>rows.map(r=>getComputedStyle(r.querySelector('button')).color)")
        self.assertEqual(len(set(colors)), 1)
        self.assertNotEqual(colors[1], "rgb(192, 31, 58)")
        for i in (1, 2):
            self.assertEqual(rows.nth(i).locator(".materialName").evaluate("e=>getComputedStyle(e).color"), "rgb(192, 31, 58)")
        self.assertEqual(bad.locator("small").evaluate("e=>getComputedStyle(e).color"), "rgb(192, 31, 58)")
        self.assertIn("月の鍵.pdf", bad.inner_text())
        self.assertEqual(p.inner_text("#start"), "使えない資料を外して開始")
        with p.expect_request(lambda r: r.method == "PUT"):
            p.click("#start")
        self.assertEqual([i["name"] for i in items], names + ["星砂の旅.pdf", "銀の月.xlsx"])
        self.assertEqual(sent, ["DELETE", "PUT"])

    def test_bad_material_removed_by_hand(self):
        """@inv INV-UI-BAD-RED 手で最後の不備を外した時点で、英語でも通常の開始に戻る。"""
        p = self.page
        self.material_service([])
        p.set_input_files("#pick", AUDIO)
        p.set_input_files("#materialPick", [material("月の鍵.pdf"), material("欠けた星.docx")])
        p.click("#start")
        p.locator("#start:enabled", has_text="使えない資料を外して開始").wait_for()
        p.evaluate("useLanguage('en');relabel()")
        p.locator("#materialFiles button").first.click()
        self.assertEqual(p.inner_text("#start"), "Remove unusable files and start")
        p.click("#materialFiles button")
        self.assertEqual(p.inner_text("#start"), "Start transcription")

    def test_material_retry_keeps_files(self):
        """@inv INV-UI-BAD-RED 空き容量と通信の失敗では資料を残す。先に読めないと分かった分だけ外す。"""
        p, sent, audio = self.page, [], []

        def receive(route):
            sent.append(unquote(route.request.headers["x-material-name"]))
            if len(sent) == 1:
                return route.fulfill(status=422, json=dict(reason="broken"))
            if len(sent) == 2:
                return route.fulfill(status=507, json={})
            if len(sent) == 3:
                return route.abort()
            return route.fulfill(status=201, json={})

        p.route("**/jobs/*/materials", receive)
        p.on("request", lambda r: audio.append(r.url) if r.method == "PUT" else None)
        p.set_input_files("#pick", AUDIO)
        names = ["欠けた星.docx", "雲の地図.pdf", "星砂の旅.pdf"]
        p.set_input_files("#materialPick", [material(name) for name in names])
        p.click("#start")
        p.locator("#materialFiles", has_text="空き容量不足").wait_for()
        self.assertEqual(p.inner_text("#start"), "使えない資料を外して開始")
        p.click("#start")
        p.locator("#materialFiles", has_text="送信に失敗").wait_for()
        self.assertEqual(sent, names[:2] + [names[1]])
        self.assertFalse(audio)
        self.assertEqual(p.inner_text("#start"), "文字起こしを開始")
        with p.expect_request(lambda r: r.method == "PUT"):
            p.click("#start")
        self.assertEqual(sent, names[:2] + [names[1]] + names[1:])

    def test_material_no_corrector(self):
        """@inv INV-UI-NO-CORRECTOR 校正を切った場合と、AI がない場合。"""
        p = self.page
        p.set_input_files("#pick", AUDIO)
        p.select_option("#corrector", "")
        self.assertTrue(p.is_hidden("#materialWarning"))
        p.set_input_files("#materialPick", material())
        self.assertIn("未使用", p.inner_text("#materialWarning"))
        self.assertTrue(p.is_visible("#materialWarning"))
        p.select_option("#corrector", "m1:a")
        self.assertTrue(p.is_hidden("#materialWarning"))
        self.settings.update(models=[], defaultModel=None)
        p.evaluate("refresh()")
        p.wait_for_selector("#materialWarning")
        self.assertEqual(p.locator("#materialWarning").evaluate("e=>getComputedStyle(e).color"), "rgb(192, 31, 58)")
        p.click("#materialFiles button")
        self.assertTrue(p.is_hidden("#materialWarning"))

    def test_materials_after_audio(self):
        """@inv INV-UI-AFTER 後から追加、原本、削除の確認、再文字起こしの選択。"""
        p, items = self.page, []
        calls = self.material_service(items, corrector=False)
        self.material_note()
        p.click("#materialsOpen")
        with p.expect_file_chooser() as picker:
            p.click("#noteMaterialAdd")
        picker.value.set_files([material(), material("銀の月.xlsx")])
        p.locator("#materialCount", has_text="2").wait_for()
        self.assertIn("未使用", p.inner_text("#materialList"))
        row = p.locator("#materialList .materialRow").first
        with p.expect_download() as download:
            row.get_by_text("開く", exact=True).click()
        self.assertEqual(download.value.suggested_filename, "星砂の旅.pdf")
        key = "/jobs/" + "2"*32 + "/materials/" + items[0]["id"]
        self.assertIn(("GET", key+"/original"), calls)
        row.get_by_text("外す").click()
        p.click("#cancel")
        self.assertEqual(len(items), 2)
        row.get_by_text("外す").click()
        p.click("#yes")
        p.locator("#materialCount", has_text="1").wait_for()
        self.assertIn(("DELETE", key), calls)
        self.assertNotIn("星砂の旅", p.inner_text("#materialList"))
        p.click("#materialRedo")
        p.wait_for_selector("#redoBar")
        self.assertTrue(p.is_checked("#sections .pick"))
        self.assertEqual(p.input_value("#redoModel"), "")
        p.select_option("#redoModel", "m1:a")
        with p.expect_request(lambda r: r.url.endswith("/redo") and r.method == "POST") as post:
            p.click("#redoRun")
        self.assertEqual(post.value.post_data_json["corrector"], "m1:a")

    def test_material_download_original_name(self):
        """@inv INV-UI-AFTER 英語表示でも選んだ行の元の名前で保存する。"""
        p = self.page
        names = ["星砂の旅.docx", "銀の月 その2.docx"]
        self.material_service([dict(id=f"{i:032x}", name=name, original=True, state="used")
                               for i, name in enumerate(names)])
        p.evaluate("useLanguage('en');relabel()")
        self.material_note()
        p.click("#materialsOpen")
        with p.expect_download() as download:
            p.locator("#materialList .materialRow").nth(1).get_by_text("Open", exact=True).click()
        self.assertEqual(download.value.suggested_filename, names[1])

    def test_materials_restored_and_expired(self):
        """@inv INV-UI-AFTER 復元後は文字と用語だけ。音声がないときも再文字起こしは出ない。"""
        p = self.page
        self.material_service([dict(id="4"*32, name="星砂.pdf", original=False, state="used", count=1)])
        self.material_note(imported=True)
        p.click("#materialsOpen")
        p.locator("#materialList", has_text="元ファイルなし").wait_for()
        self.assertTrue(p.is_hidden("#materialRedo"))
        self.assertEqual(p.locator("#materialList").get_by_text("開く").count(), 0)
        p.click(".materialText summary")
        p.locator(".materialText", has_text="氷河に星砂").wait_for()
        self.assertEqual(p.locator(".materialText div").first.inner_text(), "星砂")
        p.click("#materialsClose")
        p.click("#back")
        p.wait_for_selector("#reader", state="hidden")
        self.material_note(audio=False)
        p.click("#materialsOpen")
        p.wait_for_selector("#materialList .materialRow")
        self.assertTrue(p.is_hidden("#materialRedo"))

    def test_material_change_with_pending_edits(self):
        """@inv INV-UI-DOUBT 時刻と本文位置。入力直後でも同じ語の 2 回目だけを戻す。"""
        p, saved = self.page, []
        self.material_service([])
        marks = [dict(index=0, at=i, end=i+2, before="ほしずな", term="星砂", kind="専門用語") for i in (1, 4)]

        def put(route):
            saved.append(route.request.post_data_json["changes"]["0"])
            moved = [dict(m, at=m["at"]+2, end=m["end"]+2) for m in marks]
            route.fulfill(json=dict(version=str(len(saved)), material_changes=moved if len(saved)==1 else moved[:1]))

        self.material_note(marks=marks, put=put)
        self.assertTrue(p.is_hidden("#doubtList"))
        self.assertTrue(p.is_hidden("#materialRows"))
        p.click("#materialTitle")
        self.assertIn("2か所", p.inner_text("#materialTitle"))
        second = p.locator("#materialRows > div").nth(1)
        self.assertEqual(second.locator(".materialWord").inner_text(), "ほしずな → 星砂")
        p.evaluate("()=>{document.querySelector('#reviewAudio').play=async()=>{window.played=note.clip.time}}")
        second.get_by_text("0:09").click()
        self.assertEqual(p.evaluate("window.played"), 9)
        second.locator(".materialWord").click()
        field = p.locator("#sections textarea")
        self.assertEqual(field.evaluate("e=>[e.selectionStart,e.selectionEnd]"), [5, 7])
        p.evaluate("""()=>{
            const f=document.querySelector('#sections textarea');
            f.value='追記'+f.value; f.oninput();
            document.querySelector('#materialRows').lastElementChild.lastElementChild.click();
        }""")
        p.locator("#materialTitle", has_text="1か所").wait_for()
        self.assertEqual(saved, ["追記🌙星砂と星砂", "追記🌙星砂とほしずな"])
        self.assertEqual(field.input_value(), saved[-1])
        self.assertEqual(p.locator("#materialRows > div").count(), 1)

    def test_material_change_conflict(self):
        """@inv INV-UI-DOUBT 保存が競合したときは入力と印の両方を残す。"""
        p = self.page
        self.material_service([])
        mark = dict(index=0, at=1, end=3, before="ほしずな", term="星砂", kind="専門用語")
        self.material_note(marks=[mark], put=lambda r: r.fulfill(status=409, json={}))
        p.click("#materialTitle")
        field = p.locator("#sections textarea")
        field.fill("🌙星砂と星砂と手直し")
        p.locator("#materialRows").get_by_text("元に戻す").click()
        p.wait_for_selector("#saved.error")
        self.assertEqual(field.input_value(), "🌙星砂と星砂と手直し")
        self.assertEqual(p.locator("#materialRows > div").count(), 1)

    def test_materials_english(self):
        """@inv INV-UI-ENGLISH 全理由と処理段階、名前は訳さず HTML にもしない。"""
        p = self.page
        p.set_input_files("#pick", AUDIO)
        p.set_input_files("#materialPick", [material("追加.pdf"), material("<b>星.pdf")])
        p.evaluate("useLanguage('en');relabel()")
        self.assertIn("Meeting materials", p.inner_text("#materialOption"))
        self.assertIn("追加.pdf", p.inner_text("#materialFiles"))
        self.assertIn("<b>星.pdf", p.inner_text("#materialFiles"))
        self.assertEqual(p.locator("#materialFiles b").count(), 0)
        reasons = ["broken", "encrypted", "mismatch", "large", "timeout", "empty", "noModel", "noTerms",
                   "extract", "correction", "partial", "blankPages", "textOmitted"]
        self.material_service([dict(id=f"{i:032x}", name="空.pdf", original=False,
                                    state="partial" if i>=10 else "failed", reason=r,
                                    blankPages=[3, 5] if r=="blankPages" else []) for i, r in enumerate(reasons)])
        self.material_note()
        p.click("#materialsOpen")
        p.wait_for_selector("#materialList .materialRow")
        statuses = p.locator("#materialList small.materialError").all_text_contents()
        self.assertEqual(len(statuses), len(reasons))
        self.assertNotRegex("".join(statuses), r"[ぁ-んァ-ヶ一-龠（）]")
        self.assertIn("Partially read (image-only pages: 3, 5)", statuses)
        self.assertIn("Password protected", statuses)
        self.assertEqual(p.evaluate("speechStep({stage:'資料を読んでいます'})"), "Reading meeting materials")

    def test_materials_phone(self):
        """@inv INV-UI-PHONE 390px、暗い表示。長い名前と校正の一覧、指で押す高さ。"""
        p = self.page
        p.set_viewport_size(dict(width=390, height=844))
        p.emulate_media(color_scheme="dark")
        name = "moon"*50+".pdf"
        p.set_input_files("#pick", AUDIO)
        p.set_input_files("#materialPick", material(name))
        self.assertEqual(p.evaluate("document.documentElement.scrollWidth"), 390)
        for selector in ("#materialAdd", "#materialFiles button"):
            self.assertGreaterEqual(p.locator(selector).bounding_box()["height"], 44)
        self.material_service([dict(id="5"*32, name=name, original=True, state="partial", reason="blankPages", blankPages=[3, 5])])
        self.material_note(marks=[dict(index=0, at=1, end=3, before="ほしずな", term="星砂")])
        p.click("#materialTitle")
        p.locator("#reader").evaluate("e=>Promise.all(e.getAnimations().map(a=>a.finished.catch(()=>{})))")
        for selector in ("#materialsOpen", "#materialRows button"):
            for b in p.locator(selector).all():
                self.assertGreaterEqual(b.bounding_box()["height"], 44)
        self.assertTrue(p.locator("#reader").evaluate("e=>e.scrollWidth<=e.clientWidth"))
        p.click("#materialsOpen")
        p.wait_for_selector("#materialList button")
        p.locator("#materialsBox").evaluate("e=>Promise.all(e.getAnimations().map(a=>a.finished.catch(()=>{})))")
        self.assertTrue(p.locator("#materialsBox").evaluate("e=>e.scrollWidth<=e.clientWidth"))
        self.assertIn("3・5", p.inner_text("#materialList"))
        for b in p.locator("#materialsBox button:visible").all():
            self.assertGreaterEqual(b.bounding_box()["height"], 44)

    def test_video_and_audio_limits(self):
        p = self.page
        p.evaluate("showCapacity(500e9)")
        p.evaluate("""() => {
          const f=new File(["a"],"clip.MOV");
          Object.defineProperty(f,"size",{value:100e9});
          choose([f]);
        }""")
        self.assertTrue(p.is_visible("#videoInfo"))
        p.evaluate("showCapacity(99e9);updateStart()")
        self.assertTrue(p.is_disabled("#start"))
        self.assertIn("99 GB", p.inner_text("#capacity"))

    def test_joined_recording_shows_its_length_while_working(self):
        """処理中でも、分かれた録音を 1 本にしたことが分かる。"""
        p = self.page
        base = dict(name="R20261226-222341.WAV", kind="speech", hasText=False, created=1.798e9, duration=36532, parts=11)
        self.jobs[:] = [dict(base, id="3" * 32, state="queued", ahead=1, expected=5900, name="next.wav"), dict(base, id="1" * 32, state="running", percent=5, eta=time.time() + 5900), dict(base, id="2" * 32, state="done", hasText=True, parts=0, duration=100)]
        p.evaluate("refresh()")
        p.wait_for_selector(f"#j-{'1' * 32} .info:has-text('長さ 10:08:52　11本の録音を結合')")
        self.assertIn("残り約1時間38分", p.inner_text(f"#j-{'1' * 32}"))
        self.assertIn("処理の目安 約1時間38分", p.inner_text(f"#j-{'3' * 32}"))
        self.assertNotIn("長さ", p.inner_text(f"#j-{'2' * 32} .info"))
        plugged = [dict(id="A", name="NO NAME", here=True, last=None, problem="", done=0, all=11, at=3, made=0, percent=35, minutes=12, free=57e9, bytes=58e9)]
        p.evaluate("r=>{document.querySelector('#devices')?.removeAttribute('hidden');showPlugged(r)}", plugged)
        self.assertIn("インポート中 3／11件　35%　残り約12分", p.text_content("#plugged"))
        self.shot("joined")

    def test_several_recordings_at_once(self):
        p, made = self.page, []
        p.on("request", lambda r: made.append(r) if r.method == "POST" and r.url.endswith("/jobs") else None)
        p.set_input_files("#pick", [dict(AUDIO, name=f"{n}.wav") for n in "abc"])
        self.assertEqual(p.inner_text("#filename"), "3件の録音")
        self.assertTrue(p.is_hidden("#previewPlayer"))
        p.click("#start")
        p.wait_for_function("document.querySelector('#notice').textContent.includes('3件を受け付けました')")
        self.assertEqual([r.post_data_json["name"] for r in made], ["a.wav", "b.wav", "c.wav"])
        self.assertEqual(len(self.submitted), 3)
        self.assertTrue(p.is_visible("#choose"))
        p.set_input_files("#pick", [AUDIO, dict(name="x.pdf", mimeType="application/pdf", buffer=b"x")])
        self.assertIn("x.pdf", p.inner_text("#notice"))
        p.set_input_files("#pick", AUDIO)
        self.assertEqual(p.inner_text("#filename"), "test.wav")
        p.wait_for_selector("#previewError")  # 中身のない見本なので、試聴はできない
        p.set_input_files("#pick", [dict(AUDIO, name=f"{n}.wav") for n in "ab"])
        self.assertTrue(p.is_hidden("#previewError"))

    def test_speaker_cap_follows_selection_and_resets(self):
        p = self.page
        self.assertEqual(
            p.locator("#cap option:checked").inner_text(), "自動（最大8人）"
        )
        self.assertEqual(p.locator("#cap option").count(), 8)
        self.assertTrue(p.is_hidden("#options"))
        p.locator("#pick").set_input_files(AUDIO)
        self.assertEqual(p.inner_text("#start"), "文字起こしを開始")
        self.assertTrue(p.is_visible("#cap"))
        p.select_option("#cap", "3")
        with p.expect_request(
            lambda r: r.method == "POST" and r.url.endswith("/jobs")
        ) as post:
            self.submit(AUDIO)
        self.assertEqual(post.value.post_data_json["maxSpeakers"], 3)
        self.assertEqual(post.value.post_data_json["corrector"], "m2:b")
        self.assertEqual(p.input_value("#cap"), "3")
        p.locator("#pick").set_input_files(AUDIO)
        self.assertEqual(p.input_value("#cap"), "8")

    def test_start_preserves_preview_until_next_file(self):
        p = self.page
        import io
        import wave

        buffer = io.BytesIO()
        with wave.open(buffer, "wb") as wav:
            wav.setparams((1, 2, 16000, 0, "NONE", ""))
            wav.writeframes(bytes(32000))
        p.locator("#pick").set_input_files({**AUDIO, "buffer": buffer.getvalue()})
        p.wait_for_selector(".hasWave")

        def position():
            return [
                p.locator(selector).bounding_box()["y"]
                for selector in ("#filename", "#previewPlayer", "#run", ".listTitle")
            ]

        before = position()
        self.jobs.append(
            dict(
                id="1" * 32,
                name=AUDIO["name"],
                state="running",
                kind="speech",
                percent=38,
                eta=p.evaluate("Date.now()/1000 + 180"),
                created=1,
                expires=10000,
            )
        )
        p.click("#start")
        p.wait_for_selector("#taskAction")
        self.assertEqual(position(), before)
        self.assertTrue(p.is_visible("#previewPlayer"))
        self.assertEqual(p.locator("progress:visible").count(), 1)
        self.assertEqual(p.inner_text("#taskPercent"), "38%")
        self.assertEqual(p.inner_text("#taskETA strong"), "残り約3分")
        self.assertIn("終了予定", p.inner_text("#taskETA time"))
        seconds = p.evaluate("completion({state:'running',eta:Date.now()/1000+20})")
        self.assertRegex(seconds, r"残り約20秒 ・ .*終了予定")
        self.assertEqual(p.evaluate("completion({state:'queued'})"), "")
        self.jobs[0].update(state="done", hasText=True)
        p.evaluate("refresh()")
        p.wait_for_selector("#taskAction.primary")
        self.assertEqual(p.inner_text("#taskAction"), "ノートを開く")
        self.assertEqual(position(), before)
        with p.expect_file_chooser() as chooser:
            p.click("#nextFile")
        chooser.value.set_files(AUDIO)
        self.assertTrue(p.is_visible("#start"))
        self.assertFalse(p.is_visible("#taskPane"))

    def test_quick_result_and_error_states(self):
        p = self.page
        parts = [
            dict(label="0:00:01", speaker="田中", text="編集後の本文"),
            dict(label="0:00:10", speaker="鈴木", text="了解です。"),
        ]
        p.route("**/jobs/*/note", lambda route: route.fulfill(json=dict(parts=parts)))
        p.evaluate("""Object.defineProperty(navigator,'clipboard',{value:{
          write:async items=>{window.copied=await (await items[0].getType('text/plain')).text()}
        }})""")
        j = dict(
            id="1" * 32,
            name="test.wav",
            kind="speech",
            state="queued",
            ahead=2,
            created=1,
            expires=10000,
        )
        self.jobs.append(j)
        self.submit(AUDIO)
        p.locator("#taskState", has_text="前に2件").wait_for()
        j.update(state="running", stage="校正", percent=55)
        p.evaluate("refresh()")
        p.locator("#taskState", has_text="校正中").wait_for()
        with p.expect_request(lambda r: r.url.endswith("/stop") and r.method == "POST"):
            p.click("#taskAction")
        j.update(state="failed", error="メモリが足りません。")
        p.evaluate("refresh()")
        p.locator("#taskState", has_text="失敗").wait_for()
        self.assertIn("メモリが足りません", p.inner_text("#taskETA"))
        self.assertTrue(p.is_visible("#taskDelete"))
        with p.expect_request(
            lambda r: r.url.endswith("/restart") and r.method == "POST"
        ):
            p.click("#taskAction")
        j.update(state="done", hasText=True)
        p.evaluate("refresh()")
        self.assertFalse(p.is_visible("#resultCopy"))  # スマホでは「ノートを開く」だけ
        self.assertTrue(p.is_visible("#taskAction"))
        p.set_viewport_size(dict(width=1100, height=800))
        p.click("#resultCopy")
        p.locator("#resultCopy", has_text="コピー済み").wait_for()
        expected = "[0:00:01] 田中：\n編集後の本文\n\n[0:00:10] 鈴木：\n了解です。"
        self.assertEqual(p.evaluate("window.copied"), expected)
        with p.expect_download() as download:
            p.click("#resultTxt")
        self.assertEqual(
            download.value.path().read_text(encoding="utf-8-sig"), expected
        )
        self.assertFalse(p.is_visible("#reader"))

    def test_a_stopped_recording_can_be_dropped_on_the_spot(self):
        """やめると決めた人に、一覧の下まで探しに行かせない。"""
        p = self.page
        j = dict(id="1" * 32, name="test.wav", kind="speech", state="running", percent=5, created=1, expires=10000)
        self.jobs.append(j)
        self.submit(AUDIO)
        p.wait_for_selector("#taskAction:has-text('停止')")
        self.assertFalse(p.is_visible("#taskDelete"))
        j.update(state="stopped")
        p.evaluate("refresh()")
        p.click("#taskDelete")
        p.click("#cancel")
        self.assertTrue(p.is_visible("#taskDelete"))
        p.click("#taskDelete")
        with p.expect_request(lambda r: r.method == "DELETE" and r.url.endswith("1" * 32)):
            self.jobs.clear()
            p.click("#yes")
        p.wait_for_selector("#choose")  # 次の録音を選べる状態に戻る

    def test_cancel_pending_upload_keeps_file_for_retry(self):
        p = self.page
        p.evaluate("""()=>{window.XMLHttpRequest=class {
          upload={};open(){} setRequestHeader(){} send(){
             this.upload.onprogress({lengthComputable:true,loaded:4,total:10});
          }
          abort(){window.aborted=true; this.status=0; this.onloadend()}
        }}""")
        p.set_input_files("#pick", AUDIO)
        p.click("#start")
        p.locator("#taskAction", has_text="送信を中止").wait_for()
        self.assertEqual(p.inner_text("#taskPercent"), "40%")
        with p.expect_request(lambda r: r.method == "DELETE"):
            p.click("#taskAction")
        self.assertTrue(p.evaluate("window.aborted"))
        self.assertTrue(p.is_enabled("#start"))
        self.assertEqual(p.inner_text("#filename"), AUDIO["name"])

    def test_card_opens_except_on_delete(self):
        p = self.page
        self.jobs.append(
            dict(
                id="1" * 32,
                name="test.wav",
                state="done",
                kind="speech",
                hasText=True,
                created=1,
                expires=10000,
            )
        )
        p.evaluate("refresh()")
        p.wait_for_selector(".row.openable")
        p.evaluate("window.openCount=0; window.openNote=()=>{window.openCount++}")
        for width in [1170, 375]:
            p.set_viewport_size(dict(width=width, height=900))
            p.evaluate("window.openCount=0")
            p.locator(".row").click(position={"x": 4, "y": 30})
            p.click(".row .info")
            p.click(".row .status")
            p.click(".row .name")
            self.assertEqual(p.evaluate("window.openCount"), 4)
            p.locator(".row .trash svg").click()
            self.assertTrue(p.is_visible("#deleteBox"))
            p.click("#cancel")
            p.locator(".row .trash").click()
            self.assertTrue(p.is_visible("#deleteBox"))
            p.click("#cancel")
            self.assertEqual(p.evaluate("window.openCount"), 4)

    def test_compact_landing_and_dictionary(self):
        p = self.page
        self.assertFalse(p.is_visible("#options"))
        self.assertTrue(p.is_visible("#speechPrivacy"))
        self.assertTrue(p.is_hidden("#options"))
        before = p.locator("#speechPrivacy").bounding_box()
        p.click("#menuOpen")
        p.click("#dictionary")
        self.assertFalse(p.is_visible("#replaceHint"))
        p.fill(".correct", "表面粗さ")
        p.fill(".misspelling", "表面荒さ")
        self.assertTrue(p.is_visible("#replaceHint"))
        p.click("#addTerm")
        p.locator(".correct").first.fill("測定")
        self.assertEqual(p.inner_text("#dictCount"), "2件")
        p.click("#saveDict")
        p.wait_for_selector("#glossary", state="hidden")
        p.evaluate("openDictionary([['試験', 2]])")
        p.wait_for_selector("#terms .term")
        self.assertEqual(p.locator(".correct").count(), 2)
        p.click("#terms .term")
        self.assertEqual(p.inner_text("#dictCount"), "3件")
        p.locator("#entries .trash").first.click()
        self.assertEqual(p.inner_text("#dictCount"), "2件")
        p.click("#closeDict")
        p.locator("#pick").set_input_files(AUDIO)
        self.assertEqual(p.locator("#speechPrivacy").bounding_box(), before)
        self.assertTrue(p.is_visible("#options"))
        self.assertIn("2件", p.inner_text("#savedCount"))
        self.assertTrue(p.is_visible("#start"))

    def test_space_is_shown_on_the_first_page(self):
        p = self.page
        self.assertFalse(p.is_visible("#space"))  # ノートがなければ出さない
        self.keep.update(bytes=1.25e9, audioBytes=1.2e9, audioPlace="~/Downloads/HereScribe", notePlace="~/Library/Application Support/HereScribe")
        held = []
        p.route("**/keep", lambda route: held.append(route))
        self.jobs = [dict(id=c * 32, name=f"会議{c}.m4a", state="done", created=1.79e9, finished=1.79e9, hasAudio=True, hasText=True,
                          outputs=dict(result=dict(finished=1.79e9))) for c in "ab"]
        p.wait_for_selector("#space:not([hidden])")
        top = "document.querySelector('.listTitle').getBoundingClientRect().top"
        p.evaluate("Promise.all(document.getAnimations().map(a=>a.finished.catch(()=>{})))")  # 動きが終わってから測る
        before = p.evaluate(top)
        p.unroute("**/keep")
        for route in held:
            self.mock_service(route)
        p.wait_for_function("document.querySelector('#spaceLeft').textContent.includes('GB')")
        self.assertEqual(p.evaluate(top), before)  # 容量が後から届いても、一覧はずれない
        self.assertEqual([p.inner_text(x) for x in ("#spaceName", "#spaceLeft", "#spaceAudio", "#spaceNotes")], ["このMac", "空き 500 GB", "音声 1.2 GB", "ノート 50 MB"])
        self.assertEqual([p.inner_text(x) for x in ("#spaceAudioPlace", "#spaceNotesPlace")], [self.keep["audioPlace"], self.keep["notePlace"]])
        # 録音を入れる所と、地続きに見えない。
        self.assertGreaterEqual(p.evaluate("document.querySelector('#devices').getBoundingClientRect().top-document.querySelector('#devices').previousElementSibling.getBoundingClientRect().bottom"), 28)
        # 容量は一覧の一部ではない。見出しより上に、間を空けて置く。
        gap = p.evaluate("document.querySelector('.listTitle').getBoundingClientRect().top-document.querySelector('#space').getBoundingClientRect().bottom")
        self.assertGreaterEqual(gap, 40)
        widths = p.locator("#spaceBar > *").evaluate_all("x=>x.map(e=>e.getBoundingClientRect().width)")
        self.assertTrue(widths[0] >= 4 and widths[1] >= 4)  # 少なくても見える
        self.assertEqual(p.get_attribute("#spaceIcon", "href"), "#pcIcon")
        self.keep.update(bytes=90e9, audioBytes=89.4e9, free=210e9, disk="SSD-1")
        self.jobs = self.jobs[:1]
        p.wait_for_function("document.querySelector('#space').textContent.includes('89.4 GB')")
        self.assertEqual((p.inner_text("#spaceName"), p.get_attribute("#spaceIcon", "href")), ("SSD-1", "#diskIcon"))  # どこの空きかが分かる
        for spot, words in (("#importNote", "ノートをインポート"), ("#menuOpen", "設定"), ("#space .i", "外付けディスク")):  # 絵だけの所は、載せると名前が出る
            p.hover(spot)
            p.wait_for_function("words=>document.querySelector('#tip:popover-open')?.textContent===words", arg=words)
        p.mouse.move(5, 5)
        p.wait_for_function("!document.querySelector('#tip:popover-open')")
        self.assertEqual(p.get_attribute("#menuOpen", "title"), "設定")
        if os.environ.get("SHOTS"):
            p.evaluate("showPlugged([{id:'a',name:'胸ポケット用',here:true,done:5,all:5,made:5,problem:'',free:5.2e9,bytes:8e9},{id:'b',name:'NO NAME',here:false,last:1798400000}])")
            p.evaluate("showPlugged=()=>{}")
            p.wait_for_timeout(600)
            p.screenshot(path=os.environ["SHOTS"] + "/space.png")
            p.set_viewport_size(dict(width=1200, height=812))
            p.wait_for_timeout(400)
            p.hover("#importNote")
            p.wait_for_timeout(300)
            p.screenshot(path=os.environ["SHOTS"] + "/space-wide.png")
        p.click("#space")
        p.wait_for_selector("#keepBox[open]")
        if os.environ.get("SHOTS"):
            p.wait_for_timeout(400)
            p.screenshot(path=os.environ["SHOTS"] + "/space-keep.png")
        p.click("#keepPlace")  # 足りないと思ったら、その場で置き場所を変えられる
        p.wait_for_selector("#audioBox[open]")
        p.wait_for_selector("#keepBox", state="hidden")

    def test_narrow_desktop_still_shows_drop(self):
        self.page.set_viewport_size({"width": 500, "height": 1000})
        self.assertTrue(self.page.is_visible("#dropTitle"))
        self.assertIn("ドロップ", self.page.inner_text("#dropTitle"))

    def test_touch_layout(self):
        browser = self.page.context.browser
        p = browser.new_page(
            locale="ja-JP",
            has_touch=True, is_mobile=True, viewport={"width": 390, "height": 844}
        )
        self.addCleanup(p.close)
        p.route("**/*", self.mock_service)
        p.goto(URL)
        p.wait_for_selector("#availability.free")
        self.assertTrue(p.is_hidden("#dropTitle"))
        with p.expect_file_chooser() as picker:
            p.tap("#choose")
        picker.value.set_files(AUDIO)
        for width, height in [
            (320, 568),
            (375, 667),
            (768, 1024),
            (1024, 768),
            (1180, 820),
        ]:
            with self.subTest(width=width):
                p.set_viewport_size(dict(width=width, height=height))
                self.assertEqual(
                    p.evaluate("document.documentElement.scrollWidth"), width
                )
                controls = [
                    "#speechPrivacy",
                    "#selected",
                    "#options",
                    "#start",
                    ".listTitle",
                ]
                positions = p.evaluate("s=>s.map(q=>document.querySelector(q).getBoundingClientRect().y)", controls)  # 一度に測る
                self.assertEqual(positions, sorted(positions))
                for selector in ["#start", "#cap", "#attachFile"]:
                    self.assertGreaterEqual(
                        p.locator(selector).bounding_box()["height"], 44
                    )
        self.assertTrue(p.is_visible("#cap"))

    def test_iphone_can_pick_any_file(self):
        """種類を絞ると、iPhone の「ファイル」で m4a が選べなくなる。"""
        self.assertIn("audio/*", self.page.get_attribute("#pick", "accept"))
        phone = self.page.context.browser.new_page(
            locale="ja-JP", user_agent="Mozilla/5.0 (iPhone; CPU iPhone OS 18_7 like Mac OS X) AppleWebKit/605.1.15"
        )
        phone.route("**/*", self.mock_service)
        phone.goto(URL)
        phone.wait_for_selector("#availability.free")
        self.assertEqual(phone.locator("input[type=file][accept]").count(), 0)
        phone.set_input_files("#pick", dict(name="書類.pdf", mimeType="application/pdf", buffer=b"x"))
        self.assertIn("この形式には対応していません", phone.inner_text("#notice"))
        phone.set_input_files("#pick", dict(name="録音.m4a", mimeType="audio/x-m4a", buffer=b"x"))
        phone.wait_for_selector("#start", state="visible")

    def test_day_length_preview(self):
        p = self.page
        p.set_input_files("#pick", AUDIO)
        p.evaluate("""Object.defineProperty(document.getElementById("audio"), "duration",
                         {value:86401, configurable:true})""")
        p.click("#start")
        self.assertIn("約24時間", p.inner_text("#notice"))
        self.assertFalse(self.submitted)

    def test_video_and_current_capacity(self):
        p = self.page
        p.evaluate("showCapacity(16500000000)")
        self.assertIn("16.5 GB", p.inner_text("#capacity"))
        p.set_input_files(
            "#pick", dict(name="demo.MKV", mimeType="video/x-matroska", buffer=b"test")
        )
        self.assertTrue(p.is_visible("#videoInfo"))
        p.evaluate("showCapacity(0);updateStart()")
        self.assertTrue(p.is_disabled("#start"))
        self.assertIn("空きがありません", p.inner_text("#capacity"))
        p.evaluate("showCapacity(1000000000);updateStart()")
        self.assertTrue(p.is_enabled("#start"))
        p.set_input_files("#pick", AUDIO)
        self.assertTrue(p.is_hidden("#videoInfo"))

    def test_separate_dictionaries(self):
        p = self.page
        self.assertEqual(self.submit(AUDIO), [])
        p.click("#menuOpen")
        p.click("#dictionary")
        p.locator("#entries input").first.fill("半導体")
        p.click("#saveDict")
        p.wait_for_selector("#glossary", state="hidden")
        p.reload()
        p.wait_for_selector("#availability.free")
        uploaded = dictionary("# メモ\n研究会\n誤字 → 正字 # 注釈\n同じ → 同じ\n")
        self.assertEqual(
            self.submit([uploaded, AUDIO]), [["", "研究会"], ["誤字", "正字"]]
        )
        self.assertEqual(self.submit(AUDIO), [["", "半導体"]])
        p.locator("#pick").set_input_files(AUDIO)
        p.uncheck("#useTerms")
        self.assertEqual(self.submit(AUDIO), [])

    def test_edit_export_and_error(self):
        p = self.page
        p.locator("#pick").set_input_files([AUDIO, dictionary("旧字 → ")])
        p.wait_for_selector("#attachedName.error")
        self.assertTrue(p.is_disabled("#start"))
        p.locator("#dictFile").set_input_files(dictionary("旧字\t新字"))
        p.click("#editFile")
        p.locator("#entries input").first.fill("正字")
        self.assertTrue(
            p.locator("#glossary").evaluate("e=>e.scrollWidth<=e.clientWidth")
        )
        with tempfile.TemporaryDirectory() as folder:
            with p.expect_download() as download:
                p.click("#exportDict")
            file = Path(folder) / "用語.txt"
            download.value.save_as(file)
            self.assertEqual(file.read_text(encoding="utf-8-sig"), "旧字 → 正字\n")
            p.click("#saveDict")
            p.click("#clear")
            self.assertEqual(
                self.submit([AUDIO, dictionary(file.read_text(encoding="utf-8-sig"))]),
                [["旧字", "正字"]],
            )

    def test_candidates_and_failed_save(self):
        p = self.page
        p.evaluate(
            "openDictionary(suggest('半導体の研究会を開催。半導体の評価方法。'))"
        )
        p.click("#addAll")
        self.assertIn(
            "半導体", p.locator("#entries input").evaluate_all("xs=>xs.map(x=>x.value)")
        )
        self.words_fail = 503
        p.click("#saveDict")
        p.wait_for_function("document.querySelector('#dictError').textContent")
        self.assertIn("TXT", p.inner_text("#dictError"))
        self.assertTrue(p.is_visible("#glossary"))

    def test_works_without_ollama(self):
        p = self.page
        self.settings.update(models=[], defaultModel=None)
        p.evaluate("refresh()")
        p.locator("#correctorHint", has_text="校正なし").wait_for(state="attached")
        self.assertEqual(p.input_value("#corrector"), "")
        with p.expect_request(lambda r: r.method == "POST" and r.url.endswith("/jobs")) as post:
            self.submit(AUDIO)
        self.assertIsNone(post.value.post_data_json["corrector"])
        self.jobs.append(
            dict(id="2" * 32, name="a.wav", state="done", kind="speech", hasText=True)
            | dict(created=1, expires=10000, quality=dict(model=None, missed=0, total=1))
        )
        note = dict(parts=[dict(start=0, end=1, label="0:00:00", original="あ", text="あ")])
        note.update(version="0", footer="", templates=dict(summary="要約"), templateNames=dict(summary="要約"))
        p.route("**/jobs/*/note", lambda route: route.fulfill(json=note))
        p.evaluate("refresh()")
        p.locator(".uncorrected").wait_for()
        p.locator("#j-" + "2" * 32 + " button.name").click()
        p.locator("#noteEnd", has_text="校正をしていない").wait_for()
        p.click("#makeMinutes")
        p.wait_for_selector("#modelHelp")
        self.assertTrue(p.is_disabled("#generate"))

    def test_chosen_model_is_remembered(self):
        p = self.page
        p.locator("#pick").set_input_files(AUDIO)
        self.assertEqual(p.input_value("#corrector"), "m2:b")
        p.select_option("#corrector", "m1:a")
        p.reload()
        p.wait_for_function("document.querySelectorAll('#corrector option').length===3")
        self.assertEqual(p.input_value("#corrector"), "m1:a")
        # 選んだモデルが無くなったら、標準に戻る。
        p.evaluate("localStorage.setItem('local-transcribe-corrector','gone:x')")
        p.reload()
        p.wait_for_function("document.querySelectorAll('#corrector option').length===3")
        self.assertEqual(p.input_value("#corrector"), "m2:b")

    def test_choice_of_model_survives_refresh(self):
        p = self.page
        p.set_input_files("#pick", AUDIO)
        p.select_option("#corrector", "m1:a")
        self.settings["models"] = ["m0", "m1:a", "m2:b"]
        p.evaluate("refresh()")
        p.wait_for_function("document.querySelectorAll('#corrector option').length===4")
        self.assertEqual(p.input_value("#corrector"), "m1:a")
        p.select_option("#corrector", "")
        self.settings["models"] = ["m2:b"]
        p.evaluate("refresh()")
        p.wait_for_function("document.querySelectorAll('#corrector option').length===2")
        self.assertEqual(p.input_value("#corrector"), "")

    def editable(self, put, footer=""):
        p = self.page
        job = dict(id="2" * 32, name="会議.mp3", kind="speech", state="done", created=1, hasText=True, outputs={})
        self.jobs[:] = [job]
        parts = [dict(start=i, end=i+1, label=f"0:00:0{i}", text="発言", original="発言", speaker="話者1") for i in range(2)]
        data = dict(parts=parts, version="0", footer=footer, templates={}, templateNames={})
        p.route("**/note", lambda r: put(r) if r.request.method == "PUT" else r.fulfill(json=data))
        p.evaluate("refresh()")
        p.click("#list .name")
        p.wait_for_selector("#reader[open]")
        return parts

    def test_unheard_times_on_screen_and_in_text(self):
        warning = "※ 未認識区間　0:00:01–0:00:02"
        self.editable(self.fail, warning)
        self.assertIn(warning[2:], self.page.inner_text("#noteEnd"))
        self.assertTrue(self.page.evaluate("currentText(note)").endswith(warning[2:]))

    def test_external_close_keeps_unsaved_text(self):
        p, sent = self.page, []

        def reject(route):
            sent.append(route.request.post_data_json)
            route.fulfill(status=409, json={})

        self.editable(reject)
        first = p.locator("#sections textarea").first
        first.fill("直した文")
        p.evaluate("syncNote([])")
        p.wait_for_selector("#saved.error")
        self.assertEqual(sent[0]["changes"], {"0": "直した文"})
        p.evaluate("syncNote([{id:note.job.id,hasText:false}])")
        p.evaluate("showUpdate({phase:'switching'})")
        self.assertTrue(p.is_visible("#reader"))
        self.assertTrue(p.is_enabled("#copyText"))
        self.assertEqual(first.input_value(), "直した文")
        self.assertIn("直した文", p.evaluate("currentText(note)"))
        self.assertFalse(p.is_visible("#updatingBox"))

    def test_switch_waits_for_note_save(self):
        p, waiting = self.page, []
        self.editable(waiting.append)
        p.locator("#sections textarea").first.fill("保存中")
        with p.expect_request(lambda r: r.method == "PUT"):
            p.evaluate("()=>{showUpdate({phase:'switching'})}")
        self.assertTrue(p.is_visible("#reader"))
        waiting.pop().fulfill(json=dict(version="1"))
        p.wait_for_selector("#updatingBox[open]")
        p.wait_for_selector("#reader", state="hidden")

    def test_reshape_locks_all_sections_until_reply(self):
        p, waiting = self.page, []
        parts = self.editable(waiting.append)
        for success in (False, True):
            first = p.locator("#sections textarea").first
            first.focus()
            with p.expect_request(lambda r: r.method == "PUT"):
                if success:
                    first.press("End")
                    first.press("ArrowLeft")
                    first.press("Enter")
                else:
                    p.evaluate("()=>{joinUp(1)}")
            self.assertTrue(first.evaluate("f=>f===document.activeElement"))
            self.assertTrue(p.evaluate("note.rows.every(r=>r.field.readOnly)"))
            self.assertFalse(p.evaluate("document.querySelector('#reader').inert"))
            self.assertTrue(p.locator("#sections .revert").first.is_disabled())
            p.evaluate("document.querySelector('#renameNote').click()")
            self.assertTrue(p.is_hidden("#noteName"))
            second = p.locator("#sections textarea").nth(1)
            second.evaluate("e=>e.focus()")
            p.keyboard.type("x")
            self.assertEqual(second.input_value(), "発言")
            self.assertFalse(p.locator("#sections .speaker").last.evaluate("b=>{b.focus();return b===document.activeElement}"))
            reply = waiting.pop()
            if success:
                reply.fulfill(json=dict(parts=[parts[0], *parts], doubts=[], version="1"))
            else:
                reply.fulfill(status=409, json={})
            p.wait_for_function("!note.reshaping")
            self.assertTrue(p.evaluate("note.rows.every(r=>!r.field.readOnly&&!r.speaker.disabled&&!r.undo.disabled)"))
            second.focus()
            self.assertTrue(second.evaluate("f=>f===document.activeElement"))
            self.assertEqual(p.evaluate("note.dirty.size"), 0)

    def test_reshape_unlocks_when_the_previous_edit_cannot_be_saved(self):
        p, waiting = self.page, []
        self.editable(waiting.append)
        first = p.locator("#sections textarea").first
        first.fill("変更中")
        with p.expect_request(lambda r: r.method == "PUT"):
            p.evaluate("()=>{joinUp(1)}")
        self.assertTrue(p.evaluate("note.rows.every(r=>r.field.readOnly)"))
        self.assertTrue(p.evaluate("note.rows.every(r=>r.speaker.disabled)"))
        reply = waiting.pop()
        self.assertEqual(reply.request.post_data_json["changes"], {"0": "変更中"})
        reply.fulfill(status=500, json={})
        p.wait_for_function("!note.reshaping")
        self.assertTrue(p.evaluate("note.rows.every(r=>!r.field.readOnly&&!r.speaker.disabled)"))
        self.assertTrue(first.evaluate("f=>f===document.activeElement"))
        self.assertEqual(first.input_value(), "変更中")
        self.assertEqual(p.evaluate("note.dirty.size"), 1)

    def test_deleted_note_closes_without_a_message(self):
        p = self.page
        base = dict(kind="speech", state="done", created=1, expires=None, hasAudio=True, hasText=True, outputs={})
        self.jobs[:] = [dict(base, id=c * 32, name=c + ".mp3") for c in "12"]
        p.evaluate("refresh()")
        p.wait_for_function("document.querySelectorAll('#list .row').length===2")
        self.jobs.pop(0)
        p.evaluate("refresh()")
        p.wait_for_function("document.querySelectorAll('#list .row').length===1")
        self.assertEqual(p.inner_text("#list .name"), "2")
        self.assertTrue(p.is_hidden("#notice"))

    def shot(self, name):
        if os.environ.get("SHOTS"):
            self.page.wait_for_timeout(500)
            self.page.screenshot(path=f"{os.environ['SHOTS']}/{name}.png")

    def tag_note(self, tagged=True, duration=60, hold=None):
        """画面試験と撮影で使う架空の会議。"""
        import io
        import wave

        p = self.page
        sound = io.BytesIO()
        with wave.open(sound, "wb") as w:
            w.setparams((1, 1, 8000, 0, "NONE", ""))
            w.writeframes(bytes([128]) * 8000 * 60)
        turns = [
            ("青木", "business", "春の展示会は、木の名札を百枚用意します。"),
            ("森", "private", "週末は家族で海辺のキャンプ場に行きました。"),
            ("青木", "unsure", "旅行の前に、名札の見積もりをお願いできますか。"),
            ("森", "business", "金曜日までに見積もりを送ります。"),
            ("青木", "private", "うちの犬も海が好きなんです。"),
            ("森", "unsure", "その件は帰ってから確認します。"),
        ]
        parts = [dict(start=i*10, end=i*10+10, label=f"0:00:{i*10:02}", text=text, original=text,
                      speaker=who, refs=[f"s{i+1}"]) for i, (who, _, text) in enumerate(turns)]
        job = dict(id="3"*32, name="春の展示会 準備会議.wav", state="done", kind="speech", language="ja",
                   duration=duration, hasText=True, hasAudio=True, clear="none", created=1798000000, outputs={})
        self.jobs[:] = [job]
        data = dict(parts=parts, version="0", footer="", templates={}, templateNames={})
        sent = []

        def finish(judge):
            data["tagJudge"] = judge
            for part, (_, tag, _) in zip(parts, turns):
                part.update(tag=tag, handTag=None, aiTag=tag)
            parts[4].update(aiTag="unsure", handTag="private")
            for key, name in zip(("split", "business", "private", "unsure", "minutes", "meeting"),
                                 ("業務とプライベートの仕分け", "業務", "プライベート", "未分類", "議事録", "打ち合わせ記録")):
                job["outputs"][key] = dict(name=name, model="m2:b", finished=1798000100, mark="1/0", stale=False)
                if key in ("minutes", "meeting"):
                    job["outputs"][key].update(excluded=2)

        def update(route):
            req = route.request
            key = urlsplit(req.url).path.split("/")[-1]
            if req.method == "GET":
                if key == "note":
                    data.update(duration=job["duration"], templates=formats.templates(job["language"]))
                    data["defaultJudge"] = reports.default_judge(data, job["language"])
                    return route.fulfill(json=data)
                return route.fulfill(content_type="text/plain; charset=utf-8",
                                     body="【決定事項】\n1. 春の展示会に木の名札を百枚用意する [0:00:00]\n\n"
                                          "【今後の対応】\n・名札の見積もりを送付｜担当：森｜期限：金曜日 [0:00:30]")
            body = req.post_data_json
            sent.append((key, body))
            if req.method == "POST":
                if body["kind"] == "split":
                    finish(body["judge"])
                return route.fulfill(status=202, json={})
            if body["version"] != data["version"]:
                return route.fulfill(status=409, json={})
            if key == "note":
                for i, text in body["changes"].items():
                    parts[int(i)]["text"] = text
            else:
                part = next(part for part in parts if body["ref"] in part["refs"])
                part.update(handTag=body["tag"], tag=body["tag"] or part["aiTag"])
                for kind in ("minutes", "meeting"):
                    job["outputs"][kind]["stale"] = True
                job["outputs"]["split"]["finished"] += 1
            job["version"] = data["version"] = str(int(data["version"])+1)
            if hold is not None and not hold:
                hold.append(route)
            else:
                route.fulfill(json=dict(version=data["version"]))

        def audio(route):
            # 途中から再生できるよう、受付と同じ範囲を返す。
            data = sound.getvalue()
            lo, hi = 0, len(data) - 1
            headers = {"Accept-Ranges": "bytes"}
            value = route.request.header_value("range")
            if value:
                match = re.fullmatch(r"bytes=(\d{0,15})-(\d{0,15})", value)
                if not match or not any(match.groups()):
                    return route.fulfill(status=416, json={})
                start, end = match.groups()
                if start:
                    lo = int(start)
                    if end:
                        hi = min(hi, int(end))
                else:
                    lo = max(0, len(data) - int(end))
                if lo > hi:
                    return route.fulfill(status=416, json={})
                headers["Content-Range"] = f"bytes {lo}-{hi}/{len(data)}"
            headers["Content-Length"] = str(hi - lo + 1)
            route.fulfill(status=206 if value else 200, headers=headers, content_type="audio/wav", body=data[lo:hi+1])

        if tagged:
            finish("meeting")
        p.route(re.compile(r"/jobs/\w+/(note|tag|minutes|meeting)$"), update)
        p.route("**/jobs/*/audio", audio)
        p.evaluate("refresh()")
        p.click("#list button.name")
        p.wait_for_selector("#dock")
        return sent

    def test_tag_choice(self):
        """@inv INV-TAG-VISIBLE 初めての仕分け、4 時間の境目、前回の選択。"""
        p = self.page
        sent = self.tag_note(False, 14399)
        self.assertEqual(p.locator(".partTag").count(), 0)
        p.click("#makeMinutes")
        p.click('[data-kind="split"]')
        self.assertEqual(p.get_attribute('[data-judge="meeting"]', "aria-pressed"), "true")
        self.assertTrue(p.is_hidden("#formatOpen"))
        p.click("#dismiss")
        self.jobs[0]["duration"] = 14400
        p.evaluate("refresh()")
        p.wait_for_function("note.job.duration===14400")
        p.click("#makeMinutes")
        p.click('[data-kind="split"]')
        self.assertEqual(p.get_attribute('[data-judge="day"]', "aria-pressed"), "true")
        self.assertTrue(p.is_visible("#formatOpen"))
        p.click('[data-judge="meeting"]')
        p.click("#generate")
        p.wait_for_selector("#businessTab[aria-pressed=true]")
        self.assertEqual(sent[-1][1]["judge"], "meeting")
        p.click("#makeMinutes")
        self.assertEqual(p.get_attribute('[data-judge="meeting"]', "aria-pressed"), "true")
        self.assertTrue(p.is_hidden("#formatOpen"))

    def test_tag_custom_day(self):
        """@inv INV-TAG-VISIBLE 変更済みの基準と英語表示。"""
        p = self.page
        support.start(self, formats, STORE=Path(self.enterContext(tempfile.TemporaryDirectory())) / "formats.json")
        formats.save("split", "架空の基準", "ja")
        p.evaluate("useLanguage('en')")
        sent = self.tag_note(False)
        p.click("#makeMinutes")
        p.click('[data-kind="split"]')
        self.assertEqual(p.get_attribute('[data-judge="day"]', "aria-pressed"), "true")
        p.click("#generate")
        p.wait_for_selector("#businessTab[aria-pressed=true]")
        self.assertEqual(sent[-1][1]["template"], "架空の基準")
        self.assertEqual(sent[-1][1]["judge"], "day")
        self.assertIn("Private", p.inner_text("#privateTab"))
        self.assertIn("Unclassified", p.inner_text("#unsureTab"))

    def test_tag_visible(self):
        """@inv INV-TAG-VISIBLE 全文の印、除外からの移動、区間再生、仕分け中。"""
        p = self.page
        p.set_viewport_size(dict(width=390, height=844))
        self.tag_note()
        self.assertEqual(p.locator("#sections .partTag").all_inner_texts(), ["プライベート", "未分類"] * 2)
        for key in ("minutes", "meeting"):
            p.click("#docsTab")
            p.click("#" + key + "Tab")
            self.assertTrue(p.is_hidden("#dock"))
            self.assertEqual(p.inner_text("#excluded"), "プライベート 2件を除外")
            p.click("#excluded")
            self.assertEqual(p.get_attribute("#privateTab", "aria-pressed"), "true")
            self.assertEqual(p.locator(".tagRow").count(), 2)
            self.assertTrue(p.is_hidden("#splitList"))
        p.locator(".tagTime").first.click()
        p.wait_for_function("note.selected===1 && !document.querySelector('#reviewAudio').paused")
        self.assertGreaterEqual(p.evaluate("document.querySelector('#reviewAudio').currentTime"), 10)
        self.assertTrue(p.is_visible("#dock"))
        p.locator(".tagTime").first.click()
        for key in ("business", "unsure"):
            p.click("#" + key + "Tab")
            self.assertTrue(p.is_hidden("#splitList"))
            p.locator(".tagTime").first.click()
            p.wait_for_function("!document.querySelector('#reviewAudio').paused")
            self.assertTrue(p.is_visible("#dock"))
            p.click("#dockPlay")
            self.assertTrue(p.evaluate("document.querySelector('#reviewAudio').paused"))
        p.press("#dockSeek", "Home")
        self.assertEqual(p.evaluate("document.querySelector('#reviewAudio').currentTime"), 0)
        p.click("#privateTab")
        self.jobs[0].update(kind="minutes", reportKind="split", state="running", percent=15)
        p.evaluate("refresh()")
        p.wait_for_selector(".tagRow .partTag:disabled")
        self.assertIn("仕分け中", p.inner_text("#noteETA"))
        self.assertLessEqual(p.evaluate("document.querySelector('#reader').scrollWidth"), 390)

    def test_tag_undo(self):
        """@inv INV-TAG-UNDO @inv INV-TAG-SAME-TABS 手動の印を元に戻し、AI の印にも戻せる。"""
        p = self.page
        p.set_viewport_size(dict(width=390, height=844))
        p.emulate_media(color_scheme="dark")
        sent = self.tag_note()
        p.click("#privateTab")
        p.locator(".tagRow .partTag").last.press("Enter")
        p.wait_for_selector("#tagMenu[open]")
        p.keyboard.press("ArrowDown")
        p.keyboard.press("Enter")
        p.wait_for_selector("#undoBar")
        self.assertEqual(p.inner_text("#unsureTab"), "未分類 3")
        self.assertEqual(p.locator(".tagRow").count(), 1)
        p.click("#undoDrop")
        p.wait_for_function("note.version==='2'")
        self.assertEqual(sent[-1][1]["tag"], "private")
        self.assertEqual(p.locator(".tagRow").count(), 2)
        p.locator(".tagRow .partTag").last.click()
        p.click("#tagMenu .restoreTag")
        p.wait_for_function("note.version==='3'")
        self.assertIsNone(sent[-1][1]["tag"])
        p.click("#unsureTab")
        self.assertIn("犬も海", p.inner_text("#minutesText"))
        self.assertIn("犬も海", p.evaluate("currentText(note)"))
        p.click("#allSpeech")
        self.assertEqual(p.locator("#sections .partTag[data-tag=unsure]").count(), 3)

    def test_tag_pending(self):
        """@inv INV-TAG-UNSAVED @inv INV-TAG-STALE 本文の保存待ちに連続で選んでも最後の印。"""
        p, waiting = self.page, []
        sent = self.tag_note(hold=waiting)
        field = p.locator("#sections textarea").nth(1)
        field.fill("書き換えた発言")
        badge = p.locator("#sections .partTag").first
        for tag in ("business", "unsure"):
            badge.click()
            p.click("#tagMenu [data-tag=" + tag + "]")
        self.assertEqual([k for k, _ in sent], ["note"])
        waiting[0].fulfill(json=dict(version="1"))
        p.wait_for_function("note.version==='3'")
        self.assertEqual([(k, b["version"]) for k, b in sent], [("note", "0"), ("tag", "1"), ("tag", "2")])
        self.assertEqual(field.input_value(), "書き換えた発言")
        self.assertEqual(badge.get_attribute("data-tag"), "unsure")
        p.click("#unsureTab")
        self.assertIn("書き換えた発言", p.inner_text("#minutesText"))
        p.click("#docsTab")
        p.locator("#minutesState", has_text="変更前に作成").wait_for()
        p.click("#makeMinutes")
        self.assertEqual(p.get_attribute('[data-kind="minutes"]', "aria-pressed"), "true")

    def test_split_list_opens_inside_its_parts(self):
        p = self.page
        made = lambda name: dict(name=name, model="m", stale=False, finished=1798000000, mark="1/0")
        outputs = dict(split=made("業務とプライベートの仕分け"), private=made("プライベート"), summary=made("要約"))
        self.jobs.append(
            dict(id="2" * 32, name="1日の録音.m4a", state="done", kind="speech", hasText=True, outputs={})
            | dict(created=1798000000, expires=1898000000, quality=dict(model="m", missed=0, total=1))
        )
        note = dict(parts=[dict(start=0, end=1, label="0:00:00", original="あ", text="あ")])
        note.update(version="0", footer="", templates=dict(summary="要約"), templateNames=dict(summary="要約"))
        p.route("**/jobs/*/note", lambda route: route.fulfill(json=note))
        p.route("**/jobs/*/private", lambda route: route.fulfill(content_type="text/plain; charset=utf-8", body="[0:00:00]\n今日の夕飯は何にする？"))
        p.route("**/jobs/*/split", lambda route: route.fulfill(content_type="text/plain; charset=utf-8", body="00:00:00–00:01:00  プライベート"))
        p.evaluate("refresh()")
        p.locator("#j-" + "2" * 32 + " button.name").click()
        p.wait_for_selector("#reader[open]")
        self.assertEqual(p.locator(".tabSet button:visible").all_inner_texts(), ["概要", "会話記録", "作成文書"])
        self.jobs[-1]["outputs"] = outputs
        p.evaluate("refresh()")
        p.wait_for_selector("#privateTab")
        self.assertEqual(
            p.locator("#subTabs button:visible:not(.tabDrop)").all_inner_texts(), ["すべて", "業務", "プライベート"]
        )
        p.click("#businessTab")
        self.assertEqual(p.inner_text("#minutesText"), "発言なし")  # 発言がなくても、タブの数は変わらない
        p.click("#privateTab")
        self.assertEqual(p.get_attribute("#privateTab", "aria-pressed"), "true")
        for width in (1000, 375):
            p.set_viewport_size(dict(width=width, height=600))
            self.shot(f"tabs-{width}")
            self.assertLess(p.locator(".tabSet").bounding_box()["height"], 50)  # 1 行
            self.assertLessEqual(p.evaluate("document.documentElement.scrollWidth"), width)
        p.emulate_media(color_scheme="dark")
        p.click("#splitList summary")
        p.locator("#splitText", has_text="00:01:00").wait_for()
        self.shot("tabs-dark")
        p.click("#docsTab")
        p.click("#summaryTab")
        self.assertTrue(p.is_hidden("#splitList"))

    def test_format_base_follows_the_server(self):
        p = self.page
        p.evaluate("""()=>{
          formatList=[{kind:'diary',name:'日記',base:false},{kind:'memo',name:'メモ',base:true}];
          editFormat(null,'ja',()=>{},true);
        }""")
        self.assertEqual(p.eval_on_selector_all("#formatBase option", "rows=>rows.map(r=>r.value)"), ["", "memo"])

    def test_confirmation_answers_only_its_operation(self):
        p = self.page
        p.evaluate("window.answers=[]")
        for key, yes in (("yes", True), ("Escape", False), ("cancel", False)):
            p.evaluate("()=>{confirmAction('確認','','','実行').then(answer=>answers.push(answer))}")
            if key == "Escape":
                p.keyboard.press(key)
            else:
                p.click("#" + key)
            p.wait_for_function("answers.length===1")
            self.assertEqual(p.evaluate("answers.splice(0)"), [yes])

    def test_airdropped_twice_is_asked(self):
        p, asked = self.page, []

        def auto(route):
            if route.request.method == "POST":
                asked.append(route.request.post_data_json)
                self.twice = []
            route.fulfill(json={})

        p.route("**/auto", auto)
        note = "2" * 32
        self.jobs.append(
            dict(id=note, name="打ち合わせ.m4a", state="done", kind="speech", hasText=True)
            | dict(created=1798000000, expires=1898000000, quality=dict(model="m", missed=0, total=1))
        )
        for button, on in (("#cancel", False), ("#yes", True)):
            self.twice = [dict(id="m", note=note)]
            p.evaluate("refresh()")
            p.wait_for_selector("#deleteBox[open]")
            self.shot("twice")
            p.click(button)
            p.wait_for_timeout(300)
            self.assertEqual(asked, [dict(action="twice", id="m", on=on)])
            asked.clear()

    def test_airdropped_music_is_asked_once(self):
        p, asked = self.page, []

        def auto(route):
            if route.request.method == "POST":
                asked.append(route.request.post_data_json)
                self.music = []
            route.fulfill(json={})

        p.route("**/auto", auto)
        for button, on in (("#cancel", False), ("#yes", True)):
            self.music = [dict(id="a", name="夏の歌.mp3"), dict(id="b", name="冬の歌.mp3")]
            p.evaluate("refresh()")
            p.wait_for_selector("#deleteBox[open]")
            self.assertEqual(p.inner_text("#target"), "夏の歌.mp3　ほか1曲")
            self.shot("music")
            p.click(button)
            p.wait_for_timeout(300)
            self.assertEqual(asked, [dict(action="music", ids=["a", "b"], on=on)])
            asked.clear()

    def test_folder_is_turned_on_and_off_with_a_switch(self):
        p, asked = self.page, []
        state = dict(folder="", inbox="", synced=False, language="ja", problem="", problems={}, recorders=[], found=[], documents=[], choices={})

        def auto(route):
            if route.request.method == "POST":
                action = route.request.post_data_json["action"]
                asked.append(action)
                state.update(inbox="/Users/me/録音箱", inboxShown=["録音箱"]) if action == "inbox" else state.update(inbox="", inboxShown=[])
            route.fulfill(json=state)

        p.route("**/auto", auto)
        p.click("#menuOpen")
        p.wait_for_function("document.querySelector('#nowFlow').textContent==='未設定'")
        p.click("#flowOpen")
        p.wait_for_function("document.querySelector('#nowInbox').textContent==='オフ'")
        p.wait_for_selector("#autoRecorders li")
        self.shot("flow-1-empty")
        self.assertTrue(p.is_disabled("#documentsOpen"))  # 取り込み元がない間は、先へ進めない
        self.assertTrue(p.is_disabled("#flowNext select"))
        p.click("#inboxOpen")
        pick = lambda kind: p.locator(f"[name=inboxFrom][value={kind}]")
        self.assertTrue(pick("clearInbox").is_checked())
        self.assertTrue(p.is_hidden("#byAirdrop"))  # AirDrop のない機械
        self.assertTrue(p.is_hidden("#autoInboxChoose"))
        pick("inbox").click()
        p.wait_for_selector("#autoInboxChoose")
        self.assertIn("録音箱", p.inner_text("#autoInboxChoose"))
        self.assertEqual(p.inner_text("#autoInboxPath"), "/Users/me/録音箱")  # 短い名前だけでなく、正確な場所も
        self.assertIn("音声を入れる　録音箱", p.inner_text("#inboxSteps"))
        self.assertEqual((p.inner_text("#inboxTitle"), p.text_content("#inboxName")), ("フォルダの文字起こし", "フォルダの音声"))  # 何の設定かを名前に出す
        self.shot("inbox-on")
        state.update(airdrop=True, inbox="/Users/me/Downloads", inboxShown=["ダウンロード"], audioShown=["ダウンロード", "HereScribe", "2_処理済"])
        p.wait_for_selector("#byAirdrop")
        self.assertTrue(pick("airdrop").is_checked())
        self.assertTrue(p.is_hidden("#autoInboxChoose"))  # AirDrop は、届く場所が決まっている
        self.assertIn("「2_処理済」に保存", p.inner_text("#inboxSteps"))
        self.assertEqual((p.inner_text("#inboxTitle"), p.text_content("#inboxName")), ("AirDrop・フォルダの文字起こし", "AirDrop・フォルダの音声"))
        self.shot("inbox-airdrop")
        p.click("#inboxClose")
        self.shot("flow-airdrop")
        p.click("#inboxOpen")
        state.update(airdrop=None, inbox="/Users/me/録音箱", inboxShown=["録音箱"])
        p.wait_for_selector("#autoInboxChoose")
        pick("clearInbox").click()
        p.wait_for_selector("#autoInboxChoose", state="hidden")
        self.assertTrue(p.is_hidden("#inboxSteps"))
        self.assertEqual(asked, ["inbox", "clearInbox"])
        pick("inbox").click()
        p.wait_for_selector("#autoInboxChoose")
        p.click("#inboxClose")
        p.wait_for_function("!document.querySelector('#documentsOpen').disabled")
        self.assertTrue(p.is_enabled("#flowNext select"))
        p.click("#flowClose")
        p.wait_for_function("document.querySelector('#nowFlow').textContent==='フォルダ'")

    def test_recordings_on_the_recorder(self):
        p, asked = self.page, []
        state = dict(folder="", inbox="", synced=False, language="ja", problem="", problems={}, found=[], documents=[], titles=True, clock=True, clockable=True,
                     recorders=[dict(id="A", name="IC RECORDER", connected=True)])
        base = dict(recorder="A", made=1.798e9, here=True, deleted=False)
        rows = [dict(base, id=str(n), name=f"2612{n:02}_0900.MP3", made=1.798e9 - n * 86400, state="done") for n in range(12)]
        rows[0]["state"], rows[2]["state"], rows[3]["state"], rows[4]["state"] = "waiting", "new", "new", "short"
        rows[5].update(name="", deleted=True, here=False)
        rows[6].update(deleted=True)  # ノートを消しても、レコーダーに残っていれば、もう一度取り込める

        def auto(route):
            if route.request.method == "POST":
                asked.append(route.request.post_data_json)
                if asked[-1]["action"] == "fetch":
                    rows[2]["state"] = "done"
            route.fulfill(json=state)

        p.route("**/auto", auto)
        p.route(re.compile(r"/recorded(/|$)"), lambda r: r.fulfill(json=dict(rows=rows, total=12, new=sum(x["state"] == "new" for x in rows))))
        p.click("#menuOpen")
        p.click("#flowOpen")
        p.wait_for_function("document.querySelector('#nowRecorded').textContent==='登録前の録音 2件'")
        self.assertTrue(p.is_enabled("#documentsOpen"))
        self.shot("flow-2-ready")
        p.click("#autoErase")  # 元に戻せないので、オンにする前に確かめる
        p.wait_for_selector("#deleteBox[open]")
        self.shot("erase-ask")
        p.click("#cancel")
        self.assertEqual((asked, p.is_checked("#autoErase")), ([], False))
        p.click("#autoErase")
        state.update(erase=True)
        with p.expect_response("**/auto"):
            p.click("#yes")
        p.wait_for_function("document.querySelector('#autoErase').checked")
        self.assertEqual(asked.pop(), dict(action="erase", on=True))
        p.click("#recordedOpen")
        p.wait_for_selector("#recordedMore")
        self.shot("recorder")
        self.assertEqual(p.locator("#recordedList li").count(), 8)
        self.assertEqual(p.inner_text("#recordedList").count("登録前の録音"), 2)
        self.assertIn("ノートは削除済み", p.inner_text("#recordedList"))
        p.wait_for_function("document.querySelectorAll('#recordedList button').length===4")
        p.click("#recordedAll")
        self.assertIn("2件", p.inner_text("#target"))
        p.click("#cancel")
        p.locator("#recordedList button").first.click()
        p.wait_for_function("document.querySelectorAll('#recordedList button').length===3")
        self.assertTrue(p.is_hidden("#recordedAll"))
        self.assertEqual(asked, [dict(action="fetch", id="2", recorder=rows[1]["recorder"])])
        p.click("#recordedMore")
        p.wait_for_function("document.querySelectorAll('#recordedList li').length===12")
        self.assertTrue(p.is_hidden("#recordedMore"))
        p.click("#recordedClose")
        p.click("#flowClose")

    def test_select_and_clear_recorder_history(self):
        p, asked = self.page, []
        devices = [dict(id="A", name="IC RECORDER", connected=True)]
        state = dict(folder="", inbox="", synced=False, language="ja", problems={}, found=[], documents=[], recorders=devices)
        rows = [dict(id=str(i), recorder="A", name=f"REC{i:02}.wav", made=1.798e9 - i * 60, here=True,
                     deleted=i == 1, state="done", history=f"{i:024x}") for i in range(10)]
        rows[0].update(state="new", history=None)

        def auto(route):
            if route.request.method == "POST":
                data = route.request.post_data_json
                asked.append(data)
                for row in rows:
                    if row["history"] in data["ids"]:
                        row.update(state="manual", history=None, deleted=False)
            route.fulfill(json=state)

        def recorded(route):
            shown = rows if route.request.url.endswith("/whole") else rows[:8]
            route.fulfill(json=dict(rows=shown, total=len(rows), new=1, history=sum(bool(r["history"]) for r in rows)))

        p.route("**/auto", auto)
        p.route(re.compile(r"/recorded(/|$)"), recorded)
        p.click("#menuOpen")
        p.click("#flowOpen")
        p.click("#recordedOpen")
        p.click("#historyOpen")
        p.wait_for_selector("#historyList input")
        self.assertEqual(p.locator("#historyList input").count(), 9)
        self.assertTrue(p.is_disabled("#historyClear"))
        p.locator("#historyList label").first.click()
        self.assertTrue(p.eval_on_selector("#historyAll", "el=>el.indeterminate"))
        self.shot("history")
        p.click("#historyClear")
        self.assertIn("1件", p.inner_text("#target"))
        self.assertIn("音声とノートは残ります", p.inner_text("#explain"))
        p.click("#cancel")
        self.assertEqual(asked, [])
        p.click("#historyClear")
        p.click("#yes")
        p.locator("#recordedList small", has_text="手動インポート").first.wait_for()
        self.assertEqual(asked, [dict(action="clearHistory", ids=[f"{1:024x}"])])
        p.click("#historyOpen")
        p.check("#historyAll")
        p.click("#historyClear")
        self.assertIn("8件", p.inner_text("#target"))
        p.click("#yes")
        p.wait_for_selector("#historyBox", state="hidden")
        p.wait_for_selector("#historyOpen", state="hidden")
        self.assertEqual(asked[-1], dict(action="clearHistory", ids=[f"{i:024x}" for i in range(2, 10)]))
        self.assertIn("登録前の録音", p.inner_text("#recordedList"))

    def test_note_is_renamed_in_place(self):
        p, sent = self.page, []
        part = dict(label="0:00:00", start=0, end=5, original="本文", text="本文", speaker="話者1")
        job = dict(id="2" * 32, name="2026-12-26 業務）展示会への出張.MP3", original="R20261226-160055.MP3", recorded=1.798e9, guess=True, parts=3, kind="speech", state="done", created=1, expires=None, hasText=True, outputs={}, duration=60)
        self.jobs[:] = [job]
        p.route("**/note", lambda r: r.fulfill(json=dict(parts=[part], version="0", footer="", templates={}, templateNames={})))

        def name(route):
            sent.append(route.request.post_data_json["name"])
            job["name"] = sent[-1] + ".MP3"
            route.fulfill(json=dict(name=job["name"]))

        p.route("**/name", name)
        p.evaluate("refresh()")
        for turn in range(2):  # 閉じて開き直しても使える
            p.click("#list .name")
            p.wait_for_selector("#renameNote")
            self.shot(f"rename-{turn}")
            p.click("#renameNote")
            self.assertEqual(p.input_value("#noteName"), job["name"][:-4])
            self.shot(f"rename-{turn}-edit")
            p.keyboard.press("Escape")
            self.assertTrue(p.is_visible("#renameNote"))
            self.assertEqual(len(sent), turn)
            p.click("#renameNote")
            p.fill("#noteName", f"定例 {turn}")
            p.keyboard.press("Enter")
            p.wait_for_function(f"document.querySelector('#renameNote').innerText==='定例 {turn}'")
            p.click("#back")
            p.wait_for_function(f"document.querySelector('#list .name').textContent==='定例 {turn}'")
        self.assertEqual(sent, ["定例 0", "定例 1"])

    def test_link_in_the_mail_opens_the_note(self):
        p = self.page
        part = dict(label="0:00:00", start=0, end=5, original="本文", text="本文", speaker="話者1")
        base = dict(kind="speech", state="done", created=1, expires=None, hasText=True, outputs={}, duration=60)
        self.jobs[:] = [dict(base, id=k * 32, name=f"会議{k}.mp3") for k in "23"]
        p.route("**/note", lambda r: r.fulfill(json=dict(parts=[part], version="0", footer="", templates={}, templateNames={})))
        root = p.url.split("#")[0]
        p.goto("about:blank")
        p.goto(root + "#note-" + "2" * 32)
        p.wait_for_function("document.querySelector('#renameNote').innerText==='会議2'")
        self.assertNotIn("note-", p.url)
        p.evaluate("k=>{location.hash='note-'+k.repeat(32)}", "3")  # 開いたままの画面でも切り替わる
        p.wait_for_function("document.querySelector('#renameNote').innerText==='会議3'")
        p.click("#back")
        p.evaluate("k=>{location.hash='note-'+k.repeat(32)}", "9")  # 消したノート
        p.wait_for_function("document.querySelector('#notice').textContent.includes('削除')")
        p.wait_for_selector("#reader", state="hidden")  # 閉じる動きが終わるまで待つ

    def test_same_recording_asks_first(self):
        p = self.page
        mark = p.evaluate("d=>audioFingerprint(new File([new Uint8Array(d)],'x'))", list(AUDIO["buffer"]))
        self.jobs[:] = [dict(id="2" * 32, name="前の会議.wav", size=len(AUDIO["buffer"]), audioFingerprint=mark, kind="speech",
                             state="done", created=1.798e9, expires=None, hasText=True, outputs={}, duration=60)]
        p.evaluate("refresh()")
        p.wait_for_selector("#list .name")
        p.set_input_files("#pick", AUDIO)
        p.click("#start")
        p.wait_for_selector("#deleteBox[open]")
        self.assertIn("前の会議", p.inner_text("#target"))
        self.shot("same")
        self.assertEqual(self.submitted, [])
        p.click("#cancel")
        p.wait_for_function("!document.querySelector('#start').disabled")
        p.click("#start")
        with p.expect_request(lambda r: r.method == "PUT"):
            p.click("#yes")
        self.assertEqual(len(self.submitted), 1)
        p.reload()
        p.wait_for_selector("#list .name")
        p.set_input_files("#pick", [AUDIO, dict(AUDIO, name="b.wav", buffer=b"other")])
        p.click("#start")
        p.wait_for_function("document.querySelector('#notice').textContent.includes('除外')")
        self.assertEqual(len(self.submitted), 2)

    def test_audio_location(self):
        INSIDE = "~/Library/Application Support/HereScribe/jobs"
        p, state = self.page, dict(folder="", path=INSIDE, shown=[], problem="", waiting=0)
        asked = []

        def place(route):
            if route.request.method == "POST":
                asked.append(route.request.post_data_json["action"])
                if asked[-1] == "choose":
                    state.update(folder="/Users/x/Downloads/HereScribe/2_処理済", path="~/Downloads/HereScribe", shown=["ダウンロード", "HereScribe", "2_処理済"], made=["1_未処理", "2_処理済"])
                if asked[-1] == "clear":
                    state.update(folder="", path=INSIDE, shown=[])
            route.fulfill(json=state)

        p.route("**/place", place)
        p.click("#menuOpen")
        p.wait_for_function("x=>document.querySelector('#nowAudio').textContent===x", arg=INSIDE)
        self.shot("place-menu")
        p.click("#audioOpen")
        p.wait_for_function("x=>document.querySelector('#audioFolderPath').textContent===x", arg=INSIDE)
        self.assertTrue(p.is_hidden("#audioChoose"))
        self.shot("place-off")
        p.click("#audioOn")
        p.wait_for_function("document.querySelector('#audioFolder').textContent==='ダウンロード'")
        self.assertIn("1_未処理\n文字起こしの前", p.inner_text("#audioRules"))
        self.shot("place-on")
        p.click("#audioShow")
        p.click("#audioOn")
        p.wait_for_selector("#audioChoose", state="hidden")
        self.assertEqual(asked, ["choose", "open", "clear"])

    def test_update(self):
        p, asked = self.page, []
        state = dict(on=True, version="1.0.0", auto=True, looked=0.0, new=None, phase="", percent=0, problem="", page="")
        notes = dict(ja=["文字起こしが速くなりました", "レコーダーの取り込みを安定させました"], en=["Faster"])

        def answer(route):
            if route.request.method == "POST":
                asked.append(route.request.post_data_json["action"])
                if asked[-1] == "check":
                    state.update(looked=1.0, new=dict(version="1.1.0", notes=notes))
            route.fulfill(json=state)

        p.route("**/update", answer)
        self.assertTrue(p.is_hidden("#updateLine"))
        p.wait_for_function("document.querySelector('#version').textContent==='1.0.0'")
        self.update = dict(here="1.0.0", version="1.1.0", phase="", percent=0, page="")
        p.evaluate("refresh()")
        p.wait_for_selector("#updateNow")
        self.assertEqual(p.inner_text("#updateLineName"), "新しい版 1.0.0 → 1.1.0")
        self.shot("update-1-phone")
        p.set_viewport_size(dict(width=1100, height=800))
        self.shot("update-1-wide")
        p.set_viewport_size(dict(width=375, height=812))
        p.click("#menuOpen")
        p.wait_for_function("document.querySelector('#nowUpdate').textContent==='1.0.0'")
        p.click("#updateOpen")
        p.wait_for_function("document.querySelector('#updateDo').textContent==='今すぐ確認'")
        p.click("#updateDo")
        p.wait_for_function("document.querySelector('#updateDo').textContent==='更新'")
        self.assertIn("文字起こしが速くなりました", p.inner_text("#updateNotes"))
        self.shot("update-2-settings")
        p.click("#updateDo")
        self.assertEqual(asked, ["check", "install"])
        self.update = dict(here="1.0.0", version="1.1.0", phase="downloading", percent=45, page="")
        p.evaluate("refresh()")
        p.wait_for_function("document.querySelector('#updateLineName').textContent.includes('45%')")
        self.assertFalse(p.evaluate("document.querySelector('#updateNow').checkVisibility()"))
        p.click("#updateClose")
        p.click("#menuClose")
        self.shot("update-3-download")
        self.update = dict(version="1.1.0", phase="switching", percent=99, page="")
        p.evaluate("refresh()")
        p.wait_for_selector("#updatingTitle")
        self.shot("update-4-switching")

    def test_edges_are_on_one_line(self):
        """文字の左端はすべて内の線、色の付いた面と区切り線の端は外の線にそろえる。"""
        p = self.page
        base = dict(kind="speech", created=1, expires=None, hasAudio=True, outputs={}, duration=60)
        self.jobs[:] = [
            dict(base, id="1" * 32, name="a.mp3", state="running", hasText=False, percent=50),
            dict(base, id="2" * 32, name="b.mp3", state="done", hasText=True),
        ]
        p.evaluate("refresh()")
        p.wait_for_function("document.querySelectorAll('#list .row').length===2")
        for width in (1120, 800):
            p.set_viewport_size(dict(width=width, height=800))
            edge = lambda sel, side: round(p.evaluate("([s,k])=>document.querySelector(s).getBoundingClientRect()[k]", [sel, side]))
            for side, group in (
                ("left", ("#choose", ".row.running", ".row.running progress", ".row.done")),
                ("right", ("#choose", ".row.running", ".row.running progress", ".row.done")),
                ("left", ("h1", "#dropTitle", ".listTitle h3", ".row.running .name", ".row.done .name")),
                ("right", ("#importNote", ".row.done .length")),
            ):
                self.assertEqual(len({edge(sel, side) for sel in group}), 1, (width, side, group))

    def test_audio_is_chosen_and_deleted(self):
        p, sent = self.page, []
        rows = [dict(id=str(i) * 32, name=f"会議{i}.mp3", created=1.79e9 - i * 86400, bytes=(i + 1) * 10**8) for i in range(3)]

        def answer(route):
            if route.request.method == "POST":
                sent.append(route.request.post_data_json["ids"])
                rows[:] = [r for r in rows if r["id"] not in sent[-1]]
                return route.fulfill(json=dict(deleted=sent[-1]))
            return route.fulfill(json=dict(rows=rows))

        p.route("**/sounds", answer)
        p.click("#menuOpen")
        p.click("#keepOpen")
        p.wait_for_selector("#keepBox")
        if folder := os.environ.get("SHOTS"):
            p.wait_for_timeout(500)
            p.screenshot(path=folder + "/keep.png")
        p.click("#soundsOpen")
        p.wait_for_selector("#soundsBox")
        self.assertTrue(p.is_disabled("#soundsDelete"))
        p.click("#soundsList label:nth-child(2)")
        self.assertIn("200 MB", p.inner_text("#soundsDelete"))
        self.assertTrue(p.evaluate("document.querySelector('#soundsAll').indeterminate"))
        if folder:
            p.wait_for_timeout(500)
            p.screenshot(path=folder + "/sounds.png")
        p.click("#soundsDelete")
        self.assertIn("文字起こしと文書は残る", p.inner_text("#explain"))
        p.click("#cancel")
        self.assertEqual(sent, [])
        p.click("#soundsDelete")
        if folder:
            p.wait_for_timeout(500)
            p.screenshot(path=folder + "/sounds-ask.png")
        p.click("#yes")
        p.wait_for_function("document.querySelectorAll('#soundsList label').length===2")
        self.assertEqual(sent, [["1" * 32]])
        p.click("#soundsAll")
        self.assertIn("400 MB", p.inner_text("#soundsDelete"))
        p.click("#soundsDelete")
        p.click("#yes")
        p.wait_for_selector("#soundsPick", state="hidden")
        self.assertEqual(sent[1], ["0" * 32, "2" * 32])
        self.assertEqual(p.inner_text("#soundsState"), "消せる音声なし")
        p.click("#soundsClose")
        p.wait_for_selector("#keepBox")

    def test_retention_is_chosen_on_screen(self):
        p = self.page
        p.click("#menuOpen")
        p.wait_for_function("document.querySelector('#nowKeep').textContent==='消さない'")
        p.click("#keepOpen")
        p.wait_for_selector("#keepBox")
        self.assertEqual(p.input_value("#keepAudio"), "0")
        self.assertIn("3.4 GB", p.inner_text("#keepUsed"))
        p.select_option("#keepAudio", "30")
        p.wait_for_function("document.querySelector('#keepAudio').value==='30'")
        # すぐに消えるものがあるときは、確かめてから変える。
        self.gone = dict(notes=2, audio=0)
        p.select_option("#keepResult", "90")
        p.wait_for_selector("#deleteBox")
        self.assertIn("ノート 2件", p.inner_text("#target"))
        self.assertEqual(self.kept, [(30, 0)])
        p.click("#cancel")
        p.wait_for_function("document.querySelector('#keepResult').value==='0'")
        p.select_option("#keepResult", "90")
        p.click("#yes")
        p.wait_for_selector("#deleteBox", state="hidden")
        p.click("#keepClose")
        p.wait_for_function("document.querySelector('#nowKeep').textContent==='音声 30日、ノート 90日'")
        self.assertEqual(self.kept, [(30, 0), (30, 90)])

    def test_audio_has_a_size_limit(self):
        p = self.page
        self.keep.update(audioBytes=62e9)
        p.click("#menuOpen")
        p.click("#keepOpen")
        p.wait_for_selector("#keepBox")
        self.assertTrue(p.is_hidden("#keepPercentRow"))
        p.select_option("#keepLimit", "100")
        p.wait_for_selector("#keepPercentRow")
        self.assertIn("80 GB", p.inner_text("#keepRule"))
        self.assertEqual(p.inner_text("#keepPercentUsed"), "62%")
        self.shot("keep")
        p.select_option("#keepAudio", "30")
        p.wait_for_function("document.querySelector('#keepAudio').value==='30'")
        p.click("#keepClose")
        p.wait_for_function("document.querySelector('#nowKeep').textContent.startsWith('音声 30日か100')")
        self.assertEqual((self.keep["limit"], self.keep["percent"], self.keep["audio"]), (100, 80, 30))

    def test_glossary_of_the_browser_moves_to_the_mac(self):
        p = self.page
        self.words = [["誤", "正"]]
        self.settings["dictionary"] = "5"
        old = '[["誤","別"],["","研究会"]]'
        p.evaluate("v=>localStorage.setItem('local-transcribe-dictionary-v1',v)", old)
        p.reload()
        p.wait_for_function("localStorage.getItem('local-transcribe-dictionary-v1')===null")
        self.assertEqual(self.words, [["誤", "正"], ["", "研究会"]])
        self.assertEqual(self.submit(AUDIO), self.words)

    def test_glossary_changed_on_another_screen(self):
        p = self.page
        p.click("#menuOpen")
        p.click("#dictionary")
        p.locator("#entries input").first.fill("半導体")
        self.words, self.settings["dictionary"] = [["", "別の端末"]], "9"
        p.wait_for_function("dictVersion==='9'")
        p.click("#saveDict")
        p.locator("#dictError", has_text="別の画面").wait_for()
        self.assertEqual(self.words, [["", "別の端末"]])

    def test_strip_shows_who_is_speaking(self):
        import io
        import wave

        p = self.page
        sound = io.BytesIO()
        with wave.open(sound, "wb") as w:
            w.setparams((1, 1, 8000, 0, "NONE", ""))
            w.writeframes(bytes([128]) * 8000 * 40)
        names = ["話者1", "話者1", "話者2", "話者1／話者2"]
        parts = [
            dict(start=i * 10, end=i * 10 + 10, label="0:00:00", speaker=n, original="あ", text="あ")
            for i, n in enumerate(names)
        ]
        note = dict(parts=parts, version="0", footer="", templates={}, templateNames={})
        p.route("**/jobs/*/note", lambda route: route.fulfill(json=note))
        p.route("**/jobs/*/audio", lambda route: route.fulfill(body=sound.getvalue(), content_type="audio/wav"))
        self.jobs.append(
            dict(id="3" * 32, name="a.wav", state="done", kind="speech", hasText=True, hasAudio=True, created=1)
        )
        p.evaluate("refresh()")
        p.click("#list button.name")
        p.wait_for_selector("#dock")
        self.assertEqual(p.inner_text("#dockWho"), "話者1")
        colour = "e=>getComputedStyle(e,'::before').backgroundColor"
        first, second = (p.locator("#sections .speaker").nth(i).evaluate(colour) for i in (0, 2))
        self.assertNotEqual(first, second)
        box = p.locator("#dockSeek").bounding_box()
        for at, name in ((0.6, "話者2"), (0.9, "声の重なり")):
            p.mouse.move(box["x"] + box["width"] * at, box["y"] + box["height"] / 2)
            self.assertIn(name, p.inner_text("#dockTip"))
        self.assertEqual(p.inner_text("#dockWho"), "話者1")
        self.assertEqual(p.locator("#dockTip").evaluate(colour), "rgb(207, 207, 207)")
        p.mouse.move(5, 5)
        self.assertTrue(p.is_hidden("#dockTip"))

        # 話者を直すと、本文の印、帯、再生中の名前がそろって変わる。
        def strip(second):
            return p.evaluate(
                """t=>{const c=document.querySelector('#voices'),d=c.getContext('2d')
                .getImageData(Math.round(c.width*t/40),4,1,1).data;return `rgb(${d[0]}, ${d[1]}, ${d[2]})`}""",
                second,
            )

        def check(*names):
            marks = p.locator("#sections .speaker").evaluate_all(
                "xs=>xs.map(e=>[e.innerText.trim(),getComputedStyle(e,'::before').backgroundColor])"
            )
            self.assertEqual([name for name, _ in marks], list(names))
            for i, (name, mark) in enumerate(marks):
                if "／" not in name:
                    self.assertEqual(strip(i * 10 + 5), mark, name)
            self.assertEqual(len({m for n, m in marks}), len(set(names)))
            self.assertEqual(p.inner_text("#dockWho"), names[0])

        def rename(i, name, everyone=False):
            p.locator("#sections .speaker").nth(i).click()
            p.fill("#speakerName", name)
            if everyone:
                p.check("#allSpeakers")
            p.click("#speakerApply")
            p.wait_for_selector("#speakerBox", state="hidden")

        both = "話者1／話者2"
        check("話者1", "話者1", "話者2", both)
        rename(1, "話者2")  # 1 か所だけ
        check("話者1", "話者2", "話者2", both)
        rename(1, "田中", everyone=True)  # 同じ人をまとめて
        check("話者1", "田中", "田中", both)
        rename(0, "佐藤")
        rename(3, "鈴木")  # 重なりを 1 人に決める
        check("佐藤", "田中", "田中", "鈴木")
        rename(3, "話者1")  # 使わなくなった名前に戻す
        check("佐藤", "田中", "田中", "話者1")

    def test_menu_appears_and_hides_with_the_mouse(self):
        p = self.page
        p.set_viewport_size(dict(width=1100, height=800))
        p.hover("#menuOpen")
        p.wait_for_selector("#menu.peek")
        p.mouse.move(900, 400)
        p.wait_for_timeout(400)
        self.assertTrue(p.is_visible("#menu"))  # 中にいる間は出したまま
        p.mouse.move(200, 400)
        p.wait_for_selector("#menu", state="hidden")
        p.wait_for_timeout(700)
        # 広い画面では歯車が面の外にある。開いた直後に押しても、閉じない。
        p.set_viewport_size(dict(width=1900, height=800))
        p.hover("#menuOpen")
        p.wait_for_selector("#menu.peek")
        box = p.evaluate("()=>{const r=document.getElementById('menuOpen').getBoundingClientRect();return [r.left+20,r.top+20]}")
        p.mouse.click(*box)
        p.wait_for_timeout(400)
        self.assertTrue(p.is_visible("#menu"))
        p.click("#menuClose")
        p.set_viewport_size(dict(width=1100, height=800))
        p.mouse.move(200, 400)
        p.wait_for_timeout(700)
        p.hover("#menuOpen")
        p.wait_for_selector("#menu.peek")
        p.click("#keepOpen")  # 使い始めたら、離れても隠れない
        p.mouse.move(200, 400)
        p.wait_for_timeout(500)
        self.assertTrue(p.is_visible("#keepBox"))
        p.mouse.click(200, 400)
        p.wait_for_selector("#keepBox", state="hidden")
        p.wait_for_selector("#menu", state="hidden")

    def test_menu_pressed_slowly_stays_open(self):
        """乗せて開く直前に押し始めても、離れたときに勝手に閉じない。"""
        p = self.page
        p.set_viewport_size(dict(width=1100, height=800))
        for wait in (0, 60, 120, 170, 260):
            p.mouse.move(200, 400)
            p.wait_for_timeout(700)
            p.hover("#menuOpen")
            p.wait_for_timeout(wait)
            p.mouse.down()
            p.wait_for_timeout(250)
            p.mouse.up()
            p.wait_for_timeout(100)
            p.mouse.move(300, 400, steps=5)
            p.wait_for_timeout(600)
            self.assertTrue(p.is_visible("#menu"), wait)
            p.click("#menuClose")

    def test_menu(self):
        p = self.page
        p.set_viewport_size(dict(width=1100, height=500))
        p.click("#menuOpen")
        # 低い窓でも、行が切れない。
        cut = p.evaluate("()=>[...document.querySelectorAll('#menu .group')].filter(g=>g.scrollHeight>g.clientHeight+1).length")
        self.assertEqual(cut, 0)
        p.set_viewport_size(dict(width=375, height=812))
        self.assertTrue(p.is_visible("#keepOpen"))
        p.keyboard.press("Escape")
        p.wait_for_selector("#menu", state="hidden")
        p.click("#menuOpen")
        p.wait_for_function("document.querySelector('#nowKeep').textContent==='消さない'")
        self.assertEqual(p.inner_text("#nowLlm"), "m2:b")
        p.click("#keepOpen")
        p.wait_for_selector("#keepBox")
        p.click("#keepClose")  # 戻ると、設定の一覧に帰る
        p.wait_for_selector("#keepBox", state="hidden")
        self.assertTrue(p.is_visible("#menu"))
        p.click("#keepOpen")
        p.mouse.click(3, 3) if p.viewport_size["width"] > 640 else p.click("#keepClose")
        p.click("#menuClose")
        p.wait_for_selector("#menu", state="hidden")


if __name__ == "__main__":
    unittest.main()
