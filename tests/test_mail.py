"""完了のメール通知。相手のサーバーは、手元の偽物で代用する。"""

import json
import os
import smtplib
import time
import unittest
from urllib.parse import parse_qs, urlparse
from unittest.mock import patch

from . import support
import jobs
import mail
import reports

ME, PASSWORD = "me@example.com", "abcd efgh ijkl mnop"


class Mail(unittest.TestCase):
    def setUp(self):
        support.isolate(self)
        self.sent, self.pages, self.fail = [], [], None
        case = self

        class Fake:
            def __init__(self, host, port, name, timeout, context):
                case.assertEqual((host, port, name), ("smtp.gmail.com", 465, "localhost"))
                case.assertTrue(context.check_hostname)

            def __enter__(self):
                return self

            def __exit__(self, *a):
                return False

            def login(self, account, password):
                if case.fail:
                    raise case.fail
                case.assertEqual((account, password), (ME, "abcdefghijklmnop"))

            def send_message(self, message):
                case.sent.append((message["Subject"], message["To"], message.get_body(("plain",)).get_content()))
                case.pages.append(message.get_body(("html",)).get_content())

        support.start(self, mail.smtplib, SMTP_SSL=Fake)

    def setup_mail(self, **more):
        mail.change(dict(account=ME, password=PASSWORD))
        mail.change(dict(on=True, **more))

    def note(self, name="会議.mp3", **more):
        _, made = jobs.register(name, 1)
        j = jobs.store.items[made["id"]]
        jobs.update(j, **dict(dict(state="done", finished=time.time(), notify=True), **more))
        return j

    def test_settings_changed_while_sending_are_not_mixed(self):
        """送っている途中で宛先を変えても、1 通の中で混ざらず、古い設定の失敗を新しい設定の失敗として出さない。"""
        self.setup_mail()
        self.note()
        real = mail.system.read_secret

        def changed(*a):
            password = real(*a)
            with patch.object(mail.system, "read_secret", real):
                mail.change(dict(to="new@example.com", subject="新しい件名"))
            return password

        self.fail = smtplib.SMTPAuthenticationError(535, b"")
        with patch.object(mail.system, "read_secret", changed):
            mail.step()
        self.assertEqual((mail.problem, mail.again), ("", 0.0))
        self.fail = None
        mail.change(dict(to="old@example.com", subject="前の件名"))
        with patch.object(mail.system, "read_secret", changed):
            mail.step()
        self.assertEqual([row[:2] for row in self.sent], [("前の件名", "old@example.com")])

    def test_one_mail_when_everything_is_finished(self):
        self.setup_mail()
        self.note()
        last = self.note("次.mp3", state="running")
        mail.step()
        self.assertEqual(self.sent, [])
        jobs.update(last, state="done", plan=[dict(kind="summary")])  # 文書がまだ
        mail.step()
        self.assertEqual(self.sent, [])
        jobs.update(last, plan=[])
        self.note("だめ.mp3", state="failed")
        mail.step()
        mail.step()
        self.assertEqual(len(self.sent), 1)
        subject, to, body = self.sent[0]
        self.assertEqual((subject, to), ("文字起こし完了（2件）", ME))
        self.assertIn("失敗　1件", body)
        self.assertNotIn("会議", subject + body)  # 初めの文面には、名前を入れない

    def test_nothing_is_sent_or_kept_while_off(self):
        self.note()
        mail.step()
        self.setup_mail()
        mail.step()
        self.assertEqual(self.sent, [])

    def test_fields(self):
        self.setup_mail(subject="{date} {ファイル名}\n{なぞ}", body="{files}\n{文書名}\n{アドレス}")
        name = dict(name="業務のまとめ")
        self.note(records=dict(split=dict(name="仕分け"), business=dict(name="業務"), workday=name))
        self.note("a.m4a")
        mail.step()
        subject, _, body = self.sent[0]
        self.assertTrue(subject.endswith(" 会議.mp3、a.m4a {なぞ}"), subject)
        self.assertEqual(body.split(), ["・会議.mp3", "・a.m4a", "・業務のまとめ", "－"])
        for language, rows in mail.TEMPLATES.items():
            for row in rows:
                mail.change(dict(subject=row["subject"], body=row["body"]))
                shown = mail.view()["preview"]
                self.assertNotIn("{", shown["subject"] + shown["body"], (language, row["name"]))

    def test_link_opens_the_note(self):
        row = next(r for r in mail.TEMPLATES["ja"] if "リンク" in r["name"])
        self.setup_mail(subject=row["subject"], body=row["body"] + "\n<b>")
        j, bad = self.note("秘密の会議.mp3"), self.note("だめ.mp3", state="failed")
        with patch.object(mail.remote, "entrance", lambda: "http://mac/"):
            self.assertIn("ノートを開く", mail.view()["preview"]["body"])
            mail.step()
        text, page = self.sent[0][2], self.pages[0]
        self.assertIn(f"http://mac/#note-{j['id']}", text)
        self.assertIn(f'<a href="http://mac/#note-{j["id"]}">ノートを開く</a>', page)
        self.assertNotIn(bad["id"], text + page)
        self.assertNotIn("秘密", text + page)
        self.assertIn("&lt;b&gt;", page)

    def test_test_mail_says_so(self):
        """終わっているノートが何件あっても、件数は見本の 1 件。本物の知らせと見分けられる。"""
        for name in ("a.m4a", "b.m4a", "c.m4a"):
            self.note(name, notify=False)
        self.enterContext(patch.object(mail.remote, "entrance", return_value="http://mac.example.ts.net/"))
        for language, title in (("ja", "【テスト】文字起こし完了（1件）"), ("en", "[Test] Transcription finished (1)")):
            template = mail.TEMPLATES[language][1]
            self.setup_mail(subject=template["subject"], body=template["body"])
            self.assertTrue(mail.rehearse())
            self.assertEqual(self.sent[-1][0], title)
            self.assertEqual(self.sent[-1][2].count(mail.NOTE), 1)
            self.assertIn("見本" if language == "ja" else "samples", self.sent[-1][2].splitlines()[0])

    def test_titles_are_sent_only_when_chosen(self):
        rows = {r["name"]: r for r in mail.TEMPLATES["ja"]}
        with patch.object(mail.remote, "entrance", lambda: "http://mac/"):
            for name, shown in (("件数だけ", False), ("開くリンクつき", False), ("題名とリンクつき", True)):
                self.setup_mail(subject=rows[name]["subject"], body=rows[name]["body"])
                first, second = self.note("2026-12-26 業務）展示会.mp3"), self.note("2026-12-26 私事）買い物.mp3")
                mail.step()
                text = "".join(self.sent[-1]) + self.pages[-1]
                self.assertEqual("展示会" in text and "買い物" in text, shown, name)
                self.assertEqual(self.pages[-1].count("<a "), 0 if name == "件数だけ" else 2)
                self.assertNotIn("展示会", str(mail.sample()))  # テスト送信に、本物の題名は出さない
            self.assertIn(f'2026-12-26 業務）展示会　<a href="http://mac/#note-{first["id"]}">ノートを開く</a>', self.pages[-1])

    def test_trouble_is_shown_and_retried_later(self):
        self.setup_mail()
        self.note()
        self.fail = smtplib.SMTPAuthenticationError(535, b"")
        mail.step()
        self.assertEqual(mail.view()["problem"], mail.REFUSED)
        self.fail = None
        mail.step()
        self.assertEqual(self.sent, [])  # すぐには繰り返さない
        with patch.object(mail, "again", 0.0):
            mail.step()
        self.assertEqual((len(self.sent), mail.view()["problem"]), (1, ""))

    def test_password_stays_in_the_vault(self):
        self.setup_mail()
        self.assertNotIn("abcd", mail.STORE.read_text() + json.dumps(mail.view()))
        support.private(self, mail.STORE, 0o600)
        for bad in (dict(password="short"), dict(account="x"), dict(to="a@b.c\nBcc: d@e.f"), dict(body=""), dict(subject=1)):
            with self.assertRaises(ValueError):
                mail.change(bad)
        self.assertFalse(mail.forget(mail.turn - 1))  # 確認を出したあとで、別のアカウントに変わった
        mail.forget()
        self.assertEqual((mail.state["on"], mail.state["account"], mail.ready()), (False, "", False))
        mail.change(dict(on=True))
        self.assertFalse(mail.state["on"])  # アカウントがなければ、オンにならない

    @unittest.skipUnless(support.sync_playwright, "Playwright と Chrome が必要")
    def test_screen(self):
        import auto

        auto.automation.settings.values.update(inbox=dict(path="/tmp/inbox", seen=[]))
        url = support.serve(self)
        with support.sync_playwright() as w:
            p = w.chromium.launch(channel="chrome").new_page(locale="ja-JP", viewport=dict(width=420, height=1500))
            p.set_default_timeout(20000)
            errors = []
            p.on("pageerror", lambda e: errors.append(str(e)))
            support.sign_in(p, url)
            p.click("#menuOpen")
            p.click("#flowOpen")
            p.click("#mailOpen")
            p.wait_for_selector("#mailBox")
            self.assertTrue(p.is_disabled("#mailOn"))
            p.wait_for_function("()=>document.querySelector('#mailNeeds').textContent==='未入力　アドレス、宛先、アプリ パスワード'")
            if os.environ.get("SHOTS"):
                p.wait_for_timeout(500)
                p.screenshot(path=os.environ["SHOTS"] + "/mail-new.png")
            bad = lambda: p.eval_on_selector_all("#mailBox label.bad input", "l=>l.map(x=>x.id)")
            self.assertEqual(bad(), ["mailAccount", "mailTo", "mailPassword"])
            p.click("#mailNeeds")  # 押すと、足りない欄へ飛ぶ
            self.assertEqual(p.evaluate("document.activeElement.id"), "mailAccount")
            p.fill("#mailAccount", "name")
            p.press("#mailAccount", "Tab")
            self.assertIn("形ではありません", p.inner_text("#mailBox label.bad >> nth=0"))
            p.fill("#mailAccount", ME)
            p.press("#mailAccount", "Tab")
            p.wait_for_function("()=>document.querySelector('#mailNeeds').textContent==='未入力　アプリ パスワード'")
            self.assertEqual(bad(), ["mailPassword"])
            self.assertEqual(p.input_value("#mailTo"), ME)  # 宛先は、空なら自分
            for link in p.query_selector_all("#mailBox a.google"):  # 入力した Gmail のページを開く
                link.focus()
                where = parse_qs(urlparse(link.get_attribute("href")).query)
                self.assertEqual(where["Email"], [ME])
                page = urlparse(where["continue"][0])
                self.assertEqual((page.hostname, parse_qs(page.query)), ("myaccount.google.com", {"authuser": [ME]}))
            p.focus("#mailSteps a")
            if os.environ.get("SHOTS"):
                p.wait_for_timeout(300)
                p.screenshot(path=os.environ["SHOTS"] + "/mail-link.png")
            p.fill("#mailPassword", "abcd efgh")
            p.press("#mailPassword", "Tab")
            self.assertIn("いま 8文字", p.inner_text("#mailBox label.bad"))
            if os.environ.get("SHOTS"):
                p.wait_for_timeout(500)
                p.screenshot(path=os.environ["SHOTS"] + "/mail-bad.png")
            p.fill("#mailPassword", PASSWORD)  # そろえば、そのまま保存
            p.wait_for_function("()=>!document.querySelector('#mailOn').disabled")
            self.assertEqual((p.input_value("#mailTo"), p.input_value("#mailPassword")), (ME, ""))
            self.assertTrue(p.is_hidden("#mailNeeds"))
            self.assertEqual(bad(), [])
            p.click("#mailOn")
            p.select_option("#mailTemplate", label="ファイル名つき")
            p.wait_for_function("()=>document.querySelector('#mailPreview').textContent.includes('・会議.mp3')")
            self.assertTrue(p.is_visible("#mailNames"))
            if os.environ.get("SHOTS"):
                p.wait_for_timeout(500)
                p.screenshot(path=os.environ["SHOTS"] + "/mail.png")
            p.fill("#mailSubject", "完了 ")
            p.locator("#mailFields button", has_text="件数").click()
            self.assertEqual(p.input_value("#mailSubject"), "完了 {件数}")
            p.wait_for_function("()=>document.querySelector('#mailPreview b').textContent==='完了 1'")
            p.click("#mailTest")
            p.locator("#mailTest", has_text="送信済み").wait_for()
            self.assertEqual(self.sent[0][0], "【テスト】完了 1")
            p.click("#mailClose")
            p.click("#flowClose")
            self.assertTrue(mail.state["on"])
            self.assertEqual(errors, [])


if __name__ == "__main__":
    unittest.main()
