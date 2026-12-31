"""設定全体の保存、引き継ぎ、初期化。"""

import json
from pathlib import Path
import tempfile
import time
import unittest
from unittest.mock import patch

from . import support
import all_settings
import audio_place
import auto
import config
import dictionary
import formats
import jobs
import llm
import mail
import ollama
import system
import update

DAY = 86400
OWN = "custom-" + "a" * 16


class AllSettings(unittest.TestCase):
    def setUp(self):
        self.root = support.isolate(self)
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.home = Path(tmp.name).resolve()
        (self.home / "Downloads").mkdir()
        (self.home / "記録").mkdir()
        support.start(self, all_settings.Path, home=classmethod(lambda cls: self.home))
        support.start(self, config, in_cloud=lambda path: "Dropbox" in str(path))
        support.start(self, system, downloads=lambda: self.home / "Downloads", AIRDROP=True, on_network=lambda p: False, exclude_from_backup=lambda f: None)
        self.icon, self.login, self.used = [True], [False], []
        support.start(self, all_settings.make_launcher, placed=lambda: self.icon[0])
        support.start(self, all_settings, set_icon=lambda on: self.icon.__setitem__(0, on))
        support.start(self, all_settings.login_start, enabled=lambda: self.login[0], change=lambda on: self.login.__setitem__(0, on))
        support.start(self, ollama, STORE=self.home / "llm.json")
        support.start(self, llm, use=lambda name: self.used.append(name) or True)

    def fill(self):
        kind = OWN
        dictionary.save([["くーべ", "Kubernetes"]], dictionary.view()["version"])
        formats.save(kind, "決まったことだけ", "ja", "短い記録")
        work = auto.automation
        work.set_language("en")
        work.switch("titles", False)
        work.documents.set([dict(kind=kind)])
        work.exporter.set_folder(str(self.home / "記録"))
        work.inbox.set(str(self.home / "記録"))
        audio_place.choose(str(self.home / "記録"))
        jobs.set_keep(30, 90)
        mail.change(dict(account="a@example.com", password="abcdabcdabcdabcd", subject="終わり", body="{件数}", on=True))
        update.set_auto(False)
        ollama.save(choice="gemma4:31b", pending="")
        self.login[0], self.icon[0] = True, False

    def blank(self):
        """別のパソコンの、初めの状態。"""
        for store in (dictionary.STORE, formats.STORE, ollama.STORE):
            store.unlink(missing_ok=True)
        auto.automation.settings.values = auto.AutoSettings(self.home / "x").values
        mail.forget()
        mail.state.update(subject="x", body="y")
        audio_place.choose("")
        jobs.set_keep(0, 0)
        update.set_auto(True)
        self.login[0], self.icon[0] = False, True

    def test_moves_everything_to_another_computer(self):
        self.fill()
        data = json.loads(json.dumps(all_settings.pack()))
        self.assertNotIn("abcdabcd", json.dumps(data))
        self.assertNotIn(str(self.home), json.dumps(data, ensure_ascii=False))
        self.blank()
        seen = all_settings.look(data)
        self.assertEqual((seen["notes"], seen["audio"], seen["mail"]["to"]), (0, 0, "a@example.com"))
        self.assertEqual(all_settings.restore(data, True), ["mail"])  # パスワードだけは入れ直す
        self.assertEqual(dictionary.rows(), [["くーべ", "Kubernetes"]])
        again = all_settings.pack()
        self.assertEqual(self.used, ["gemma4:31b"])
        for key in ("formats", "auto", "audio", "keep", "update", "login", "icon"):
            self.assertEqual(again[key], data[key], key)
        self.assertEqual(mail.state["account"], "a@example.com")
        self.assertFalse(mail.state["on"])

    def test_missing_folders_are_named(self):
        self.fill()
        data = all_settings.pack()
        data["auto"].update(folder="~/ない", inbox="C:/ない", recorders=1, erase=True)
        data.update(audio="/Volumes/ない/HereScribe/2_処理済", devices=2)
        before = audio_place.state["folder"]
        todo = all_settings.restore(data, False)
        self.assertEqual(set(todo), {"folder", "inbox", "audio", "keep", "recorder", "erase", "devices"})
        self.assertEqual(audio_place.state["folder"], before)
        self.assertFalse(auto.automation.settings["erase"])
        for place in ("~/Dropbox", "", "~/../..//ない", "記録"):
            self.assertEqual(all_settings.here(place), "")

    def test_old_notes_are_not_deleted_without_asking(self):
        self.fill()
        data = all_settings.pack()
        jobs.set_keep(0, 0)
        _, made = jobs.register("a.wav", 1)
        j = jobs.store.items[made["id"]]
        (jobs.directory(j) / "result").write_text("x")
        jobs.update(j, state="done", created=time.time() - 100 * DAY, finished=time.time() - 100 * DAY)
        self.assertEqual(all_settings.look(data)["notes"], 1)
        self.assertIn("keep", all_settings.restore(data, False))
        jobs.tick()
        self.assertIn(j["id"], jobs.store.items)
        self.assertEqual(jobs.keeper.policy.result, 0)

    def test_broken_file_changes_nothing(self):
        self.fill()
        good, before = json.dumps(all_settings.pack()), all_settings.pack()

        def broken(*path, value):
            data = at = json.loads(good)
            for key in path[:-1]:
                at = at[key]
            at[path[-1]] = value
            return data

        for data in (
            None, [], {}, broken("format", value="x"), broken("dictionary", value=[["a"]]), broken("dictionary", value=None),
            broken("keep", "audio", value=-1), broken("keep", "limit", value="1"), broken("mail", "to", value="a@b\nBcc: c@d.ef"),
            broken("mail", "body", value=""), broken("auto", "documents", value=["ない"]), broken("auto", "documents", value=[[]]),
            broken("auto", "folder", value=3), broken("auto", "language", value="fr"), broken("formats", "custom", value={"../x": {}}),
            broken("formats", "edits", value={"ja": {"ない": "x"}}), broken("ai", value="http://x"), broken("login", value=1),
        ):
            with self.assertRaises(ValueError):
                all_settings.restore(data, True)
        self.assertEqual(all_settings.pack(), before)

    def test_reset(self):
        self.fill()
        self.assertEqual(all_settings.reset(), [])
        now = all_settings.pack()
        self.assertEqual(now["keep"], dict(audio=0, result=0, limit=0, percent=80))
        self.assertEqual((now["auto"]["airdrop"], now["auto"]["folder"], now["auto"]["documents"], now["auto"]["language"]), (True, "", [], "ja"))
        self.assertEqual((now["audio"], now["ai"], now["update"], now["login"], now["icon"]), ("~/Downloads/HereScribe/2_処理済", "", True, False, True))
        self.assertEqual(now["dictionary"], [["くーべ", "Kubernetes"]])
        self.assertIn(OWN, now["formats"]["custom"])
        self.assertEqual((mail.state["account"], mail.state["on"]), ("a@example.com", False))
        self.assertTrue(mail.ready())

    def test_one_failure_does_not_stop_the_rest(self):
        self.fill()
        data = all_settings.pack()
        self.blank()
        with patch.object(auto.automation.exporter, "set_folder", side_effect=OSError):
            todo = all_settings.restore(data, True)
        self.assertIn("folder", todo)
        self.assertTrue(self.login[0])

    @unittest.skipUnless(support.sync_playwright, "Playwright と Chrome が必要")
    def test_through_the_real_screen(self):
        """本物の受付と画面で、保存したファイルを、初めの状態に戻したあとで使う。"""
        self.fill()
        url = support.serve(self)
        with support.sync_playwright() as tool:
            browser = tool.chromium.launch(channel="chrome")
            page = browser.new_page(locale="ja-JP")
            page.set_default_timeout(20000)
            support.sign_in(page, url)
            before = all_settings.pack()
            page.click("#menuOpen")
            page.click("#wholeOpen")
            with page.expect_download() as got:
                page.click("#wholeSave")
            page.click("#wholeReset")
            page.click("#yes")
            page.wait_for_selector("#wholeDone:text-is('初期化済み')")
            self.assertEqual(all_settings.pack()["keep"]["audio"], 0)
            dictionary.save([], dictionary.view()["version"])
            path = self.home / "設定.json"
            path.write_bytes(got.value.path().read_bytes())
            page.set_input_files("#wholeFile", path)
            page.click("#yes")
            page.wait_for_selector("#wholeDone:text-is('設定を置き換え済み')")
            after = all_settings.pack()
            for key in ("dictionary", "formats", "auto", "audio", "keep", "mail", "update", "login", "icon"):
                self.assertEqual(after[key], before[key], key)
            page.set_input_files("#wholeFile", dict(name="x.json", mimeType="application/json", buffer=b"{}"))
            page.wait_for_selector("#wholeProblem:has-text('設定のファイル')")
            browser.close()


if __name__ == "__main__":
    unittest.main()
