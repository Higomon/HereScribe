"""空の保存先、架空の会話と応答で、受付から画面と MCP の両方を通す。"""

from datetime import datetime
import json
import os
from pathlib import Path
import threading
import time
import unittest
from unittest.mock import patch

from . import support, test_agent
import jobs
import note_search
import note_service
import ollama
import system


class Search(test_agent.Base):
    def setUp(self):
        super().setUp()
        support.start(self, note_search, questions=note_search.Questions())
        self.checked = []
        self.prompts = []
        support.start(self, system, ai_memory=lambda: 64 * 10**9)  # GPU のない機械でも、AI を選べるようにする
        support.start(self, ollama, ensure_local=self.checked.append, generate=self.generate)
        self.first = self.make("2026-12-28", "チラシの写真を変更してください。")
        self.second = self.make("2026-12-29", "表紙の写真を明るくしてください。")

    def make(self, day, text):
        _, made = jobs.register(test_agent.NAME + ".wav", 12345)
        j = jobs.store.get(made["id"])
        folder = jobs.directory(j)
        (folder / "result").write_text(f"[0:00:00]\nこんにちは\n\n[0:00:07]\n{text}\n\n[0:00:14]\n金曜までにお願いします。\n")
        jobs.update(j, state="done", recorded=datetime.fromisoformat(day).timestamp(), finished=time.time(), audioDeleted=True, partLengths=[6, 11])
        return j

    def generate(self, model, prompt, **kw):
        self.prompts.append(json.loads(prompt))
        return json.dumps(dict(answer=test_agent.SECRET, sources=[1, 2])), "stop"

    def ask(self, **args):
        return self.good("ask_notes", query="写真について、どんな変更を頼まれた？", model=support.MODEL, **args)["key"]

    def collect(self, key):
        for _ in range(100):
            result = self.good("note_answer", key=key, folder=str(self.out))
            if result["state"] != "running":
                return result
            time.sleep(.01)
        self.fail("回答が終わらない")

    def test_current_text_dates_and_scope(self):
        self.assertEqual(self.good("search_notes", query="写真")["count"], 2)
        self.assertEqual(self.good("search_notes", date="2026-12-29")["count"], 3)
        self.assertEqual(self.good("search_notes", query="表紙", id=self.first["id"])["hits"], [])
        self.bad("search_notes", date="2026-02-30")
        self.bad("search_notes")
        self.bad("search_notes", query="写真", folder=".")
        note_service.Note(self.first).edit(dict(version="0", changes={"1": "ＡＢＣに差し替え"}))
        result = self.good("search_notes", query="abc", folder=str(self.out))
        self.assertEqual(result["hits"], [dict(id=self.first["id"], index=1, start=7, end=14,
                                              citation=f"hs-{self.first['id']}-s2", version=self.first["version"])])
        support.private(self, Path(result["path"]), 0o600)
        hits, count, seen = note_search.search(note_search.options(dict(query="写真")))
        self.assertEqual(count, 1)
        self.assertEqual(hits[0]["source"], dict(number=2, seconds=1))
        jobs.update(self.second, state="deleting")
        self.assertFalse(note_search.current(seen))
        self.assertEqual(self.good("search_notes", query="写真")["count"], 0)
        self.assertFalse(self.checked)

    def test_possible_errors_are_told(self):
        (jobs.directory(self.first) / "doubts").write_text(json.dumps([dict(id=0, place=5, time=7, end=14, review="cough")]))
        hits, _, _ = note_search.search(note_search.options(dict(query="写真")))
        self.assertEqual({h["id"]: h["unsure"] for h in hits}, {self.first["id"]: True, self.second["id"]: False})
        self.collect(self.ask())
        told = [e.get("unverified", False) for e in self.prompts[0]["excerpts"] if "写真" in e["quote"]]
        self.assertEqual(sorted(told), [False, True])
        text = note_service.Note(self.first).markdown(None).decode()
        self.assertEqual((text.count("possible_error: true"), text.count("**誤認識の可能性**")), (1, 1))

    def test_markdown_and_citations_survive_edit_split_and_join(self):
        key = self.first["id"]
        note = note_service.Note(self.first)
        def export():
            path = Path(self.good("save_markdown", id=key, folder=str(self.out))["path"])
            support.private(self, path, 0o600)
            self.assertEqual(path.suffix, ".md")
            return path.read_text()
        before = export()
        ref = self.good("search_notes", query="チラシ")["hits"][0]["citation"]
        self.assertIn(ref, before)
        v = note.edit(dict(version="0", changes={"1": "修正済み"}, speakers={"1": "担当者"}))["version"]
        with self.assertRaises(note_service.Stale):
            note.markdown("0")
        v = note.edit(dict(version=v, changes={}, split=dict(index=0, at=2, speaker="話者2")))["version"]
        hit = self.good("search_notes", query=ref)["hits"][0]
        self.assertEqual((hit["id"], hit["index"], hit["version"]), (key, 2, v))
        self.assertFalse(self.good("search_notes", query=ref, id=self.second["id"])["hits"])
        changed = export()
        self.assertNotIn("チラシ", changed)
        for expected in (ref, "修正済み", "担当者", "edited: true", "speaker_renamed: true"):
            self.assertIn(expected, changed)
        note.edit(dict(version=v, changes={}, join=2))
        self.assertEqual(self.good("search_notes", query=ref)["hits"][0]["index"], 1)
        self.assertIn("aliases: [", export())
        self.assertEqual(len(list(self.out.glob("*.md"))), 3)

    def test_markdown_metadata_and_literal_text(self):
        import note_markdown
        try:
            import yaml
        except ImportError:
            self.skipTest("YAML の検査には PyYAML が必要")
        name = '注意: "true" #見出し'
        speaker = 'A: #1'
        part = dict(start=3723.125, end=None, speaker=speaker, initialSpeaker="話者1",
                    text="![画像](https://invalid.example)\n<script>\n---\n## 変更", original="旧本文", refs=["s1"])
        job = dict(self.first, name=name+".wav", guess=True, language="ja")
        export = note_markdown.render(job, dict(version="0", parts=[part]))
        _, front, body = export.split("---\n", 2)
        meta = yaml.safe_load(front)
        self.assertEqual((meta["title"], meta["version"], meta["speakers"]), (name, "0", [speaker]))
        self.assertTrue(meta["recorded_estimated"])
        row = meta["segments"][0]
        self.assertEqual((row["start_sec"], row["end_sec"]), (3723.125, None))
        self.assertIn(row["id"], body)
        self.assertIn("01:02:03.125", body)
        self.assertNotIn("旧本文", export)
        self.assertNotIn("<script>", body)
        self.assertNotIn("![", body)
        self.assertNotIn("\n## 変更", body)

    def test_question_never_returns_text(self):
        self.assertEqual(self.good("list_local_models")["models"], [support.MODEL])
        self.bad("ask_notes", query="写真", model="external:cloud")
        key = self.ask()
        result = self.collect(key)
        self.assertEqual(self.checked, [support.MODEL])
        self.assertEqual(result["excerpts"], 2)
        path = Path(result["path"])
        support.private(self, path, 0o600)
        self.assertIn(test_agent.SECRET, path.read_text())
        self.assertIn("金曜", self.prompts[0]["excerpts"][0]["after"])
        self.bad("note_answer", key=key, folder=str(self.out))
        key = self.good("ask_notes", query="北海道", model=support.MODEL)["key"]
        self.assertEqual(self.collect(key), dict(state="empty"))
        self.assertEqual(len(self.prompts), 1)

    def test_cancel_or_edit_during_question(self):
        started, release = threading.Event(), threading.Event()

        def wait(*args, **kw):
            started.set()
            release.wait(2)
            return self.generate(*args, **kw)

        with patch.object(ollama, "generate", wait):
            key = self.ask()
            self.assertTrue(started.wait(2))
            self.bad("ask_notes", query="写真", model=support.MODEL)
            note_service.Note(self.first).edit(dict(version="0", changes={"1": "別の話"}))
            release.set()
            self.assertEqual(self.collect(key), dict(state="changed"))
            started.clear()
            release.clear()
            key = self.ask()
            self.assertTrue(started.wait(2))
            self.good("cancel_note_question", key=key)
            release.set()
            for _ in range(100):
                if note_search.questions.get(key) is None:
                    break
                time.sleep(.01)
            self.bad("note_answer", key=key, folder=str(self.out))
            self.assertEqual(list(self.out.iterdir()), [])

    def test_pagination_and_retrieval_limit(self):
        body = "".join(f"[0:{i//60:02d}:{i%60:02d}]\n写真は{i}枚。\n" for i in range(1000))
        (jobs.directory(self.first) / "result").write_text(body)
        args = dict(id=self.first["id"], query="写真")
        first = self.good("search_notes", **args)
        self.assertEqual(first["count"], 1000)
        self.assertEqual(len(first["hits"]), 50)
        more = self.good("search_notes", **args, offset=first["next_offset"])
        self.assertEqual(more["hits"][0]["index"], 50)
        self.collect(self.ask(id=self.first["id"]))
        self.assertLessEqual(len(self.prompts[0]["excerpts"]), 8)
        self.assertNotIn("表紙", str(self.prompts))

    def test_bad_reference_is_not_displayed(self):
        with patch.object(ollama, "generate", return_value=('{"answer":"X","sources":[0]}', 'stop')):
            self.assertEqual(self.collect(self.ask()), dict(state="failed"))
        with patch.object(ollama, "ensure_local", side_effect=ollama.OllamaError("offline")):
            self.assertEqual(self.collect(self.ask()), dict(state="unavailable"))
        self.assertFalse(self.prompts)

    @unittest.skipUnless(support.sync_playwright, "Chrome が必要")
    def test_screen(self):
        tool = support.sync_playwright().start()
        self.addCleanup(tool.stop)
        browser = tool.chromium.launch(channel="chrome")
        self.addCleanup(browser.close)
        page = browser.new_page(locale="ja-JP", viewport=dict(width=390, height=844))
        page.set_default_timeout(20000)
        errors = []
        page.on("pageerror", lambda exc: errors.append(str(exc)))
        self.addCleanup(lambda: self.assertEqual(errors, []))

        def shot(name):
            page.wait_for_timeout(400)
            if os.environ.get("SHOTS"):
                page.screenshot(path=os.environ["SHOTS"] + "/" + name + ".png")
            for selector in ("#results", "#reader", "#queryBar", "html"):
                self.assertTrue(page.eval_on_selector(selector, "el=>el.scrollWidth<=el.clientWidth+1"), selector)

        support.sign_in(page, support.server.ORIGIN)
        page.wait_for_selector("#queryBar")
        shot("home")
        page.click("#askAI")
        page.fill("#queryInput", "写真について、どんな変更を頼まれた？")
        page.click("#querySend")
        page.wait_for_selector(".answer")
        self.assertEqual(page.locator(".matchRow").count(), 2)
        shot("answer")
        page.evaluate("Object.defineProperty(navigator,'clipboard',{value:{writeText:async t=>window.copiedID=t}})")
        page.locator(".matchRow").first.get_by_text("引用IDをコピー").click()
        ref = page.evaluate("window.copiedID")
        self.assertRegex(ref, r"^hs-[0-9a-f]{32}-s2$")
        page.locator(".matchRow button").nth(1).click()
        page.wait_for_selector(".context")
        page.locator(".matchRow button").nth(2).click()
        page.wait_for_selector("#reader .section.matched")
        self.assertIn("写真", page.input_value(".matched textarea"))
        self.assertEqual(page.input_value("#queryScope"), "one")
        self.assertEqual(page.input_value("#queryInput"), "")
        shot("conversation")
        page.click("#overviewTab")
        page.wait_for_selector(".recapLine")
        shot("overview")
        page.click("#keyword")
        page.fill("#queryInput", "該当なし")
        page.press("#queryInput", "Enter")
        page.locator("#queryStatus", has_text="見つかりません").wait_for()
        self.assertEqual(page.input_value("#queryScope"), "one")
        page.fill("#queryInput", ref)
        page.click("#querySend")
        page.wait_for_selector(".matchRow")
        self.assertEqual(page.locator(".matchRow").count(), 1)
        self.assertIn("写真", page.locator(".matchRow .quote").text_content())
        page.click("#endQuery")
        page.click("#back")
        page.wait_for_selector("#results .answer")
        self.assertEqual(page.input_value("#queryScope"), "all")
        page.set_viewport_size(dict(width=1100, height=800))
        shot("desktop")
        page.click("#endQuery")
        page.click("#keyword")
        page.fill("#queryInput", "")
        page.click("#dayPick")
        page.fill("#queryDate", "2026-12-29")
        page.click("#querySend")
        page.wait_for_selector(".matchRow")
        self.assertEqual(page.locator(".matchRow").count(), 3)
        page.click("#endQuery")
        page.click("#clearDay")
        page.click("#askAI")
        page.fill("#queryInput", "写真")
        models = [dict(name=support.MODEL, size=1), dict(name="heavy", size=10**16)]
        with patch.object(support.server, "local_models", lambda fresh=False: models):
            page.evaluate("refresh()")
            page.select_option("#queryModel", "heavy")
            page.click("#querySend")
            page.get_by_text("軽いモデルに変更").click()
            page.wait_for_selector(".answer")
            self.assertEqual(self.checked, [support.MODEL, support.MODEL])
            page.click("#endQuery")
            models.clear()
            page.evaluate("refresh()")
            page.click("#querySend")
            page.get_by_text("通常検索に切り替え").click()
            self.assertEqual(page.input_value("#queryInput"), "写真")
            page.click("#querySend")
            page.wait_for_selector(".matchRow")
            self.assertEqual(len(self.checked), 2)
