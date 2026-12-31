"""英語の画面と、英語の録音の扱い。"""

import ast
from html.parser import HTMLParser
import json
import re
import unittest
from unittest.mock import patch
from urllib.parse import urlsplit

from . import support
from .test_screen import AUDIO, SETTINGS, STATIC, URL
import asr
import audio_files
import audio_place
import backup
import diarize
import jobs
import llm
import mail
import note_archive
import remote
import formats
import reports
import terms
import worker
import system
import update

JAPANESE = re.compile(r"[ぁ-んァ-ヶ一-龠（）「」]")
APP = support.ROOT / "app"
SAMPLE = {"wl": "We use cooper netties. It costs 3.5 dollars.", "qa": "We use Kubernetes."}


def table(name):
    code = (STATIC / "i18n.js").read_text()
    body = code[code.index(f"const {name}={{") :]
    body = body[: body.index("\n};")]
    return {m[1] for m in re.finditer(r"'((?:[^'\\]|\\.)*)':'", body)}


class Translations(unittest.TestCase):
    def test_scripts_are_served_and_loaded(self):
        scripts = {p.name for p in STATIC.glob("*.js")}
        page = (STATIC / "index.html").read_text()
        loaded = re.findall(r'<script src="\./([^"]+)" defer></script>', page)
        self.assertCountEqual(loaded, scripts)
        self.assertEqual(loaded[-1], "app.js")
        for name in scripts:
            self.assertEqual(support.server.PAGES["/" + name], name)

    def test_reserved_english_names_match_the_screen(self):
        code = (STATIC / "i18n.js").read_text()
        names = [n for k, n in (*reports.NAMES.items(), *reports.PARTS.items()) if k != reports.SPLIT]
        self.assertEqual({re.findall(f"'{n}':'([^']*)'", code)[-1] for n in names} | {"Transcript"}, set(reports.ENGLISH))

    def test_every_screen_text_has_english(self):
        used = set()
        for path in STATIC.glob("*.js"):
            code = path.read_text()
            used |= {m[1] for m in re.finditer(r"\bt\('((?:[^'\\]|\\.)*)'\)", code)}

        class Page(HTMLParser):
            def handle_starttag(self, tag, attrs):
                for key, value in attrs:
                    if key in ("aria-label", "title", "placeholder", "alt") and value:
                        self.handle_data(value)

            def handle_data(self, data):
                if JAPANESE.search(data):
                    used.add(data.strip())

        Page().feed((STATIC / "index.html").read_text())
        self.assertGreater(len(used), 300)
        self.assertEqual(used - table("EN"), set())

    def test_every_message_from_the_mac_has_english(self):
        used = {llm.TOO_BIG, llm.NO_ROOM, system.LOST, llm.UNKNOWN, system.NO_OLLAMA, *dict(llm.STANDARD).values()}
        used |= set(reports.NAMES.values()) | set(reports.PARTS.values()) | set(remote.WAITING.values()) | set(remote.FAILED.values())
        used |= {mail.REFUSED, mail.UNSENT, mail.NO_SECRET, audio_place.NO_FOLDER, audio_place.NO_WRITE, audio_place.CLOUD, audio_place.CHANGED, backup.config.PROGRAM}
        used |= {audio_files.TOO_LONG, update.UNREACHED, update.UNTRUSTED, update.BROKEN, update.RETURNED, update.NOT_STOPPED, jobs.NO_SOUND}
        for path in APP.glob("*.py"):
            for node in ast.walk(ast.parse(path.read_text())):
                if not isinstance(node, ast.Call):
                    continue
                name = getattr(node.func, "id", getattr(node.func, "attr", ""))
                given = [k.value for k in node.keywords if k.arg in ("error", "problem")]
                if name in ("PipelineError", "OllamaError"):
                    given += node.args
                used |= {
                    n.value for n in given if isinstance(n, ast.Constant) and isinstance(n.value, str)
                }
        self.assertGreater(len(used), 15)
        self.assertEqual({x for x in used if JAPANESE.search(x)} - table("SERVER"), set())


class EnglishRecording(unittest.TestCase):
    def test_selftest_detects_english_speaker_failure(self):
        import selftest

        root = support.isolate(self)
        work = root / "work"
        work.mkdir()
        (root / "meta.json").write_text(json.dumps(dict(language="en", name="test.aiff")))
        result = dict(chunks=[dict(start=0, end=1, text="meeting")], uncorrected=0, failed_engines=[])
        with patch.multiple(worker, folder=root, work=work), patch.object(worker.resources, "overlap", return_value=False), \
                patch.object(worker.ollama, "release"), patch.object(asr, "recognize"), \
                patch.object(asr, "correct", return_value=result), patch.object(asr, "render", return_value="meeting"), \
                patch.object(worker, "find_speakers", side_effect=ValueError):
            worker.speech()
        quality = json.loads((root / "quality").read_text())
        self.assertIn("Speaker separation failed", (root / "result").read_text())
        with self.assertRaisesRegex(SystemExit, "話者分離"):
            selftest.check_quality(quality, None)

    def test_correction_is_in_english(self):
        data = dict(
            chunks=[dict(start=0, end=5, cands=SAMPLE)],
            duration=5,
            engines=["wl", "qa"],
            failed_engines=[],
            language="en",
        )
        asked = []

        def answer(model, prompt, **options):
            asked.append(prompt)
            return "We use cooper netties. It costs 3.5 dollars.", "stop"

        support.start(self, asr.ollama, generate=answer)
        glossary = terms.parse("cooper netties → Kubernetes")
        text = asr.render(asr.correct(data, "m", lambda *a: None, glossary), "2026-01-01")
        self.assertFalse(JAPANESE.search(asked[0] + text))
        self.assertIn("We use Kubernetes. It costs 3.5 dollars.", text)
        # 画面と保存は、本文の後ろの区切りと録音の長さを読み取る。
        import note_store

        parts, footer = note_store.blocks(text, [])
        self.assertEqual((len(parts), parts[0]["end"]), (1, 5))
        self.assertIn("made by AI", footer)

    def test_words_are_not_replaced_in_the_middle(self):
        pairs = [("art", "Art")]
        self.assertEqual(terms.apply_pairs("art part", pairs, "en"), ("Art part", 1))

    def test_paragraphs_keep_every_word(self):
        text = "It costs 3.5 dollars. " * 60
        parts = asr.paragraphs_en(text)
        self.assertGreater(len(parts), 1)
        self.assertEqual(" ".join(parts), text.strip())

    def test_sentences_end_with_a_period(self):
        text = "It is 3.5 now. Good."
        self.assertEqual(list(diarize.sentence_ends(text)), [14])

    def test_speaker_names(self):
        parts = [
            dict(speaker="話者1／話者2", original=" Hi there. ", cues=[[1, 0, 1], [4, 1, 2], [11, 2, 3]]),
            dict(speaker="話者不明", original="Yes."),
        ]
        worker.english_parts(parts)
        self.assertEqual([p["speaker"] for p in parts], ["Speaker 1／Speaker 2", "Unknown speaker"])
        self.assertEqual((parts[0]["original"], parts[0]["cues"]), ("Hi there.", [[3, 1, 2]]))

    def test_documents_are_in_english(self):
        asked = []

        def answer(model, prompt, system=None, **options):
            asked.append(system + prompt)
            return "ok", "stop"

        support.start(self, reports.ollama, generate=answer)
        config = dict(kind="minutes", model="m:a", template=reports.DEFAULTS_EN["minutes"])
        reports.generate("Use {prompt} as is. " * 1000, config, lambda *a: None, "en")
        self.assertGreater(len(asked), 2)
        self.assertFalse(JAPANESE.search("".join(asked)))
        self.assertIn("Use {prompt} as is.", asked[0])

    def test_language_is_kept(self):
        support.isolate(self)
        with self.assertRaises(ValueError):
            jobs.register("a.wav", 1, language="fr")
        _, made = jobs.register("a.wav", 1, language="en")
        self.assertEqual(jobs.info(jobs.store.items[made["id"]])["language"], "en")
        del jobs.store.items[made["id"]]["language"]  # 選べるようになる前の記録
        self.assertEqual(jobs.info(jobs.store.items[made["id"]])["language"], "ja")
        with self.assertRaises(ValueError):
            note_archive.unpack(json.dumps(dict(format=note_archive.FORMAT, language="fr")).encode())


@unittest.skipUnless(support.sync_playwright, "Playwright と Chrome が必要")
class EnglishScreen(unittest.TestCase):
    def open(self, locale, width=1000):
        tool = support.sync_playwright().start()
        self.addCleanup(tool.stop)
        browser = tool.chromium.launch(channel="chrome")
        self.addCleanup(browser.close)
        page = browser.new_page(locale=locale, viewport=dict(width=width, height=800))
        page.set_default_timeout(20000)
        self.errors, self.sent = [], []
        page.on("pageerror", lambda e: self.errors.append(str(e)))
        page.route("**/*", self.answer)
        page.goto(URL)
        page.wait_for_selector("#availability.free")
        return page

    def answer(self, route):
        req = route.request
        path = urlsplit(req.url).path
        if path == "/" or path.endswith((".css", ".js")):
            return route.fulfill(path=STATIC / (path[1:] or "index.html"))
        if path == "/keep":
            return route.fulfill(json=dict(audio=30, result=0, bytes=3e9, limit=100, percent=80, audioBytes=2e9, free=5e11))
        if path == "/sounds":
            return route.fulfill(json=dict(rows=[dict(id="3" * 32, name="a.mp3", created=1.79e9, bytes=2e8)]))
        if path == "/mail":
            view = dict(on=True, account="a@example.com", to="a@example.com", password=True, refused=True, problem=mail.REFUSED)
            text = dict(subject="{files}", body="Done", preview=dict(subject="a.mp3", body="Done"))
            fields = dict(ja=list(mail.FIELDS), en=list(mail.FIELDS.values()))
            return route.fulfill(json=dict(view, **text, templates=mail.TEMPLATES, fields=fields))
        if path == "/place":
            return route.fulfill(json=dict(folder="/Volumes/SSD/HereScribe/2_Processed", path="~/Downloads/HereScribe", shown=["ダウンロード", "HereScribe", "2_Processed"], made=["1_Unprocessed", "2_Processed"], problem=audio_place.CLOUD, waiting=3))
        if path == "/backup":
            last = dict(kind="export", notes=3, left=1, silent=1, known=1, name="HereScribe.zip")
            return route.fulfill(json=dict(notes=3, audioBytes=2e9, phase="", percent=0, problem=backup.NO_WRITE, last=last, cloud=None))
        if path == "/update":
            return route.fulfill(json=dict(on=True, version="1.0.0", auto=True, looked=1.0, new=dict(version="1.1.0", notes=dict(en=["Faster"])), phase="", percent=0, problem=update.UNREACHED, page=""))
        if path == "/remote":
            return route.fulfill(
                json=dict(phase="problem", problem=next(iter(remote.FAILED.values())), devices=0)
            )
        if path == "/formats":
            return route.fulfill(json=formats.view())
        if path == "/auto":
            here = dict(id="A", name="IC RECORDER", connected=True)
            new = dict(id="B", name="NEW", count=3)
            on = dict(folder="/x/Dropbox", inbox="/x", inboxShown=["ダウンロード"], folderShown=["書類"], synced=True, titles=True, clock=True, clockable=True, language="en", problem="", taken=2)
            lists = dict(recorders=[here], found=[new], documents=["split"])
            return route.fulfill(json=dict(on, **lists))
        if path == "/recorded":
            row = dict(recorder="A", made=1.79e9, here=True, deleted=False)
            states = (("a.wav", "waiting", 0), ("b.wav", "new", 0), ("c.wav", "failed", 0), ("d.wav", "short", 0), ("", "done", 1))
            rows = [dict(row, id=s, name=n, state=s, deleted=bool(d)) for n, s, d in states]
            return route.fulfill(json=dict(rows=rows * 3, total=12, new=3))
        if path == "/jobs" and req.method == "POST":
            self.sent.append(req.post_data_json)
            return route.fulfill(status=201, json=dict(id="1" * 32))
        if path == "/jobs":
            usage = dict(running=0, waiting=0, longest=86400)
            now = 1.8e9
            job = dict(id="2" * 32, name="a.mp3", kind="speech", created=now, expires=now)
            rows = [
                dict(job, state="failed", error="メモリが足りません。ほかのアプリを終了して再試行してください。"),
                dict(job, id="3" * 32, state="done", hasText=True, hasAudio=True, audioExpires=now, language="en"),
            ]
            return route.fulfill(json=dict(items=rows, settings=SETTINGS, usage=usage))
        if path.endswith("/note"):
            part = dict(label="0:00:00", start=0, end=5, original="Hello.", text="Hello.", speaker="Unknown speaker")
            names, drafts = reports.NAMES, reports.DEFAULTS_EN
            return route.fulfill(
                json=dict(parts=[part], version="0", footer="", templates=drafts, templateNames=names)
            )
        return route.fulfill(json={})

    def clean(self, page, name, selector="body"):
        import os

        if os.environ.get("SHOTS"):
            page.screenshot(path=f"{os.environ['SHOTS']}/{name}.png")
        shown = page.inner_text(selector).replace("日本語", "").replace("「HereScribe」", "")
        self.assertEqual(JAPANESE.findall(shown), [], shown)

    def test_everything_shown_is_english(self):
        p = self.open("en-US")
        self.assertEqual(p.title(), "HereScribe")
        p.locator("#pick").set_input_files(AUDIO)
        self.assertEqual(p.input_value("#language"), "en")
        p.click("#menuOpen")
        p.wait_for_function("document.querySelector('#nowKeep').textContent&&document.querySelector('#nowFolder').textContent")
        self.clean(p, "en-1-main")
        p.click("#dictionary")
        self.clean(p, "en-2-glossary", "#glossary")
        p.click("#closeDict")
        p.click("#remoteOpen")
        p.wait_for_function("document.querySelector('#remoteState').textContent.includes('Remove the tag')")
        self.clean(p, "en-3-remote", "#remoteBox")
        p.click("#remoteClose")
        for name, ready in (
            ("flow", "#recordedOpen"),
            ("recorded", "#recordedMore"),
            ("inbox", "#autoInboxChoose"),
            ("documents", "#autoDocuments input[value=split]:checked"),
            ("folder", "#autoSynced"),
        ):
            p.click(f"#{name}Open")
            p.wait_for_selector(ready)
            self.clean(p, "en-7-" + name, f"#{name}Box")
            if name == "flow":
                p.click("#mailOpen")
                p.wait_for_selector("#mailFields button")
                self.clean(p, "en-7-mail", "#mailBox")
                p.click("#mailClose")
            if name != "flow":  # 自動化の画面は、folder の前まで開いたままにする
                p.click(f"#{name}Close")
            if name == "documents":
                p.click("#flowClose")
        p.click("#audioOpen")
        p.wait_for_function("document.querySelector('#audioMoving').textContent")
        self.clean(p, "en-7-audio", "#audioBox")
        p.click("#audioClose")
        p.click("#backupOpen")
        p.wait_for_selector("#backupResult:not([hidden])")
        self.clean(p, "en-7-backup", "#backupBox")
        p.click("#backupClose")
        p.click("#llmOpen")
        self.clean(p, "en-9-llm", "#llmBox")
        p.click("#llmEditOpen")
        self.clean(p, "en-9-llm-edit", "#llmEditBox")
        p.click("#llmEditClose")
        p.click("#llmClose")
        p.click("#keepOpen")
        p.wait_for_selector("#keepBox")
        self.clean(p, "en-8-keep", "#keepBox")
        p.click("#keepClose")
        p.click("#menuClose")
        p.click("#list button.name")
        p.wait_for_selector("#sections textarea, #sections [contenteditable], #sections *")
        self.clean(p, "en-4-note", "#reader")
        p.click("#makeMinutes")
        self.clean(p, "en-5-document", "#formatBox")
        p.click("#formatOpen")
        self.clean(p, "en-5-format", "#formatEdit")
        self.assertFalse(JAPANESE.search(p.input_value("#instruction")))
        p.click("#formatEditClose")
        p.click("#kinds button:last-child")
        self.clean(p, "en-5-format-new", "#formatEdit")
        self.assertFalse(self.errors)

    def test_switch_is_remembered_and_language_is_sent(self):
        p = self.open("ja-JP", width=375)
        self.assertEqual(p.get_attribute("#languages [lang=ja]", "aria-pressed"), "true")
        self.assertLessEqual(p.evaluate("document.documentElement.scrollWidth"), 375)
        # 録音を選んだまま切り替える。ページは読み直さず、同じ瞬間に全部の文が替わる。
        p.locator("#pick").set_input_files(AUDIO)
        p.wait_for_selector("#previewError")  # 偽の音声なので必ず出る。出る前と後で文が変わるため、待ってから比べる
        p.evaluate("()=>{window.same=true}")
        before = p.inner_text("body")
        p.click("#menuOpen")
        p.wait_for_function("()=>document.querySelector('#nowLlm').textContent&&document.querySelector('#nowKeep').textContent")
        now = p.evaluate("()=>{document.querySelector('#languages [lang=en]').click();return [document.title,document.querySelector('#menu').innerText]}")
        self.assertEqual(now[0], "HereScribe")
        self.assertFalse(JAPANESE.search(now[1].replace("日本語", "")), now[1])
        self.assertTrue(p.is_visible("#menu"))
        self.assertTrue(p.evaluate("()=>window.same"))
        self.assertEqual(p.get_attribute("#languages [lang=en]", "aria-pressed"), "true")
        self.clean(p, "en-6-menu", "#menu")
        p.click("#menuClose")
        self.clean(p, "en-6-chosen")
        self.assertTrue(p.is_visible("#selected"))
        # 戻すと、もとの日本語とまったく同じになる。
        p.click("#menuOpen")
        p.click("#languages [lang=ja]")
        p.click("#menuClose")
        p.wait_for_selector("#menu", state="hidden")
        self.assertEqual(p.inner_text("body"), before)
        p.click("#menuOpen")
        p.click("#languages [lang=en]")
        p.click("#menuClose")
        p.click("#clear")
        self.assertLessEqual(p.evaluate("document.documentElement.scrollWidth"), 375)
        self.clean(p, "en-6-phone")
        p.reload()
        p.wait_for_function("document.title==='HereScribe'")
        p.wait_for_selector("#availability.free", state="attached")
        self.assertTrue(p.is_hidden("#menu"))
        # 録音の言語は、画面の言語とは別に選べる。
        p.locator("#pick").set_input_files(AUDIO)
        p.select_option("#language", "ja")
        with p.expect_request(lambda r: r.method == "PUT"):
            p.click("#start")
        self.assertEqual(self.sent[0]["language"], "ja")
        self.assertFalse(self.errors)


if __name__ == "__main__":
    unittest.main()
