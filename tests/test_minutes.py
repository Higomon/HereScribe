"""資料と発言はすべて架空。Ollama に届く文と、画面に渡す文書を調べる。"""

import hashlib
import unittest
from unittest.mock import patch

from . import support
import ollama
import reports
import report_pairs


JA = ("【概要】", "【決定事項】", "【今後の対応】", "【保留事項】", "【議題ごとの要点】", "【次回】")
EN = ("OVERVIEW", "DECISIONS", "ACTION ITEMS", "OPEN ISSUES", "TOPICS", "NEXT MEETING")
SHORT = "[0:00:03]\n空色の灯りを置く。\n[0:00:12]\n予備も頼む。"
LONG = SHORT + "どの色がいいでしょう。" * 1100 + "最後は金色。"


class Minutes(unittest.TestCase):
    def make(self, answers, body=SHORT, *, language="ja", pages=None, kind="minutes", template=None):
        self.sent, self.progress = [], []
        replies = iter(answers)
        self.pair_requests = []
        self.reviews = []

        def reply(model, prompt, **kw):
            if kw.get("as_json"):
                self.reviews.append((prompt, kw))
                return '{}', "stop"
            # 追加の照合だけ別に記録する。抜き出しと仕上げは以前と同じ応答列で検査する。
            if report_pairs.INSTRUCTIONS[language] in prompt:
                self.assertTrue(pages)
                self.pair_requests.append((prompt, kw))
                return ("なし" if language == "ja" else "None"), "stop"
            self.sent.append((prompt, kw))
            value = next(replies)
            return value if isinstance(value, tuple) else (value, "stop")

        config = dict(kind=kind, template=template or reports.LANGUAGES[language]["defaults"][kind], model=support.MODEL)
        if kind.startswith("custom"):
            config["name"] = "自分の記録"
        with patch.object(ollama, "generate", reply):
            result = reports.generate(body, config, lambda stage, n: self.progress.append(n), language, pages)
        self.assertEqual(self.progress, sorted(self.progress))
        return result

    def test_separate_layouts_and_sources(self):
        """@inv INV-MIN-PARTS 全体を見て決める欄と、各区間を詳しく書く欄。"""
        for lang, heads in (("ja", JA), ("en", EN)):
            template = reports.LANGUAGES[lang]["defaults"]["minutes"]
            self.assertLessEqual(len(template), 4000)
            self.assertNotRegex(template, "12議題|12 topics")
            first, last = "first\n" + "a" * 3500, "last\n" + "b" * 2000
            result = self.make([first, last, heads[1] + "\n1. OK", "■Sky\n- Light", "■Sky\n- Blue"],
                               LONG, language=lang)
            a, b, main, one, two = [q for q, _ in self.sent]
            self.assertIn("<<<\n" + template + "\n>>>", a)
            self.assertIn("4000", a)
            self.assertIn("最後は金色", b)
            self.assertIn(first + "\n" + last, main)
            self.assertNotIn(heads[4], main)
            self.assertIn(heads[1], main)
            self.assertIn("first", one)
            self.assertNotIn("last\n" + "b" * 2000, one)
            self.assertIn("b" * 1000, two)
            for prompt in (one, two):
                self.assertIn(heads[4], prompt)
                self.assertNotIn(heads[1], prompt)
            self.assertEqual(result.count("Sky"), 1)
            self.assertIn("- Light\n- Blue", result)
            self.assertTrue(all(kw["limit"] == 8192 for q, kw in self.sent))

    def test_restore_missing_decorated_repeated_and_unrequested(self):
        """@inv INV-MIN-ONE-FILE 頼んだ欄だけを受け取り、六つを順に一度ずつ。"""
        for lang, heads, none in (("ja", JA, "なし"), ("en", EN, "None")):
            overview, decisions, action, issues, topics, next_time = heads
            result = self.make(["notes", f"## **{next_time}**\nLater\n{topics}\nBAD\n1. {decisions}：\nA\n{decisions}\nB",
                                f"{action}\nBAD\n## {topics}\n■Sky\n- Good\n{topics}\n■Sky\n- Good"],
                               pages=["ref"], language=lang)
            self.assertEqual([line for line in result.splitlines() if line in heads], list(heads))
            self.assertIn(overview + "\n" + none, result)
            self.assertIn(issues + "\n" + none, result)
            self.assertIn("A\nB", result)
            self.assertNotIn("BAD", result)
            self.assertEqual(result.count("Good"), 1)
            self.assertTrue(result.endswith(next_time + "\nLater\n"))

    def test_topic_tail(self):
        """@inv INV-MIN-ONE-FILE 議題の末尾で繰り返した欄から、重複しない内容だけを残す。"""
        for decisions in ("決まり", "【決定】", "■決定事項"):
            topics = ("【議題ごとの要点】\n■作業手順の見直し\n・学校に配る400枚を広報に頼む [0:00:03]\n"
                      "■作業\n・箱を運ぶ\n■次回の展示\n・会場を予約\n■その他\n・棚の確認\n"
                      f"{decisions}\n・チラシは2000枚刷る [0:00:03]\n・チラシは2000枚刷る [0:00:12]\n・チラシは200枚刷る\n"
                      "【作業】\n・学校に配る400枚を広報に頼む\n・会場を予約しない\n"
                      "保留\n・印刷の可否\n【次回】\n・5月21日に配布")
            doc = self.make(["要点", "【決定事項】\n1. チラシは2000枚刷る。 [0:00:03]\n【次回】\n5月20日に配布",
                             topics], pages=["チラシ"])
            for topic in ("作業手順の見直し", "作業", "次回の展示", "その他"):
                self.assertEqual(doc.count("■" + topic + "\n"), 1)
            self.assertEqual(doc.count("チラシは2000枚刷る"), 2)
            self.assertIn("1. チラシは2000枚刷る。 [0:00:03]", doc)
            self.assertIn("・チラシは2000枚刷る [0:00:12]", doc)
            for text in ("学校に配る400枚", "チラシは200枚刷る", "箱を運ぶ",
                         "会場を予約しない", "印刷の可否", "5月20日に配布", "5月21日に配布"):
                self.assertEqual(doc.count(text), 1, doc)
            self.assertNotRegex(doc, r"(?m)^■?(決まり|決定(?:事項)?|保留|次回)$")

    def test_extra_repeats_task_and_details(self):
        """@inv INV-MIN-ONE-FILE 欄に分けた担当や期限、括弧の理由まで同じ行で確認。通常の行はそのまま。"""
        core = ("【今後の対応】\n・警備会社への連絡をする｜担当：話者1｜期限：未定 [0:00:03]\n"
                "・他の業者に見積もりを依頼する｜担当：話者1｜期限：今週の金曜日 [0:00:03]\n"
                "・学校に配る400枚を配る｜担当：広報の担当｜期限：未定 [0:00:12]\n"
                "・図面を全員出す｜担当：出席者｜期限：今週中")
        topics = ("■会場\n・警備会社への連絡をする（話者1） [0:00:03]\n"
                  "■配布\n・英語のチラシを作るかどうかは次回\n"
                  "・増刷するかどうかは予算がまだわからないため次回に持ち越し [0:00:12]")
        tail = ("\n【作業】\n・警備会社への連絡をする（話者1） [0:00:03]\n"
                "・他の業者に見積もりを今週の金曜日までに依頼する（話者1） [0:00:03]\n"
                "・学校に配る400枚を広報の担当にお願いする 広報の担当 [0:00:12]\n"
                "・図面を今週中に全員出す（出席者）\n保留\n・英語のチラシを作るかどうか：次回\n"
                "・増刷するかどうか（予算がまだわからないため） 次回 [0:00:12]")
        expected = self.make(["要点", core, topics], pages=["配布"])
        self.assertIn(core, expected)
        self.assertIn(topics, expected)
        self.assertEqual(self.make(["要点", core, topics + tail], pages=["配布"]), expected)

    def test_extra_needs_one_matching_row(self):
        """@inv INV-MIN-ONE-FILE 同じ時刻の別件や値・担当・否定の違いを残す。別行の情報を合算しない。"""
        core = ("【今後の対応】\n・印刷会社に封筒の見積もりを依頼する｜担当：話者1｜期限：今週の金曜日 [0:00:03]\n"
                "・印刷会社に封筒の見積もりを依頼する｜担当：話者2｜期限：来週の金曜日 [0:00:03]\n"
                "・学校に配る400枚を配る｜担当：広報｜期限：5月20日 [0:00:03]")
        topics = "■案内\n・展示の案内を送る [0:00:03]\n・会場の点検を中止 [0:00:03]"
        keep = [
            "印刷会社に名札の見積もりを今週の金曜日までに依頼する（話者1）",
            "印刷会社に封筒の見積もりを今週の金曜日までに依頼する（話者2）",
            "印刷会社に封筒の見積もりを今週の木曜日までに依頼する（話者1）",
            "印刷会社に封筒の見積もりを今週の金曜日までに依頼しない（話者1）",
            "学校に配る40枚を配る（広報）", "学校に配る400枚を配る（広報補佐）",
            "学校に配る400枚を5月21日までに配る（広報）", "展示の案内を送る（話者1）", "会場の点検を実施",
        ]
        tail = "\n".join(f"・{s} [0:00:03]" for s in keep)
        doc = self.make(["要点", core, topics + "\n作業\n" + tail], pages=["案内"])
        self.assertIn("■補足\n" + tail, doc)

    def test_extra_without_time_or_with_different_time(self):
        """@inv INV-MIN-ONE-FILE 時刻が欠けた行は欄の移動だけ許す。異なる根拠時刻は残す。"""
        core = ("ACTION ITEMS\n- Book the hall | Owner: Green team | Due: Friday [0:00:03]")
        tail = ("■ Venue\n- Ask about keys\nTasks\n- Book the hall (Green team)\n"
                "- Book the hall (Green team) [0:00:12]\n- Book the hall (Red team)\n- Do not book the hall")
        doc = self.make(["notes", core, tail], pages=["Venue"], language="en")
        self.assertIn("■ Additional points\n- Book the hall (Green team) [0:00:12]\n"
                      "- Book the hall (Red team)\n- Do not book the hall", doc)

    def test_english_topic_tail_and_later_group(self):
        """@inv INV-MIN-ONE-FILE 後の区間にある行も照合。欄の名前を含む議題は残す。"""
        first = ("TOPICS\n■ Tasks\n- Print maps\n■ Next meeting arrangements\n- Find a hall\n"
                 "## Decisions\n- Print maps.\nTasks\n- Do not print maps\n"
                 "OPEN ISSUES\n- Check costs\nNext meeting:\n- Meet in May")
        doc = self.make(["a" * 3500, "b" * 2000, "None", first, "■ Budget\n- Check costs"],
                        LONG, language="en")
        self.assertIn("■ Tasks\n- Print maps\n■ Next meeting arrangements", doc)
        self.assertEqual(doc.count("Print maps"), 1)
        self.assertEqual(doc.count("Check costs"), 1)
        self.assertIn("Do not print maps", doc)
        self.assertIn("Meet in May", doc)
        self.assertNotRegex(doc, r"(?im)^■ (decisions|open issues|next meeting)$")

    def test_mid_turn_notes(self):
        """@inv INV-MIN-TIMES 抜き出しの時刻だけを発言と照合。仕上げで作られた時刻は削除。"""
        body = ("[0:00:00] 話者1：\n他の業者にも、今週の金曜日までに見積もりを頼んでもらえますか。\n"
                "[0:00:28] 話者1：\n学校に配る400枚は広報の担当にお願いします。\n"
                "[0:00:56] 話者1：\n最後に鍵の受け渡し表を今週中に全員が出してください。")
        notes = ("0:00:15｜依頼｜他の業者にも今週の金曜日までに見積もりを依頼する｜話者1｜今週の金曜日\n"
                 "[0:00:32]｜依頼｜学校に配る400枚を広報の担当にお願いする｜広報の担当｜－\n"
                 "0:00:33｜依頼｜学校に配る500枚を広報の担当にお願いする｜広報の担当｜－\n"
                 "0:00:53｜依頼｜鍵の受け渡し表を今週中に全員が出す｜出席者｜今週中\n"
                 "0:00:28｜報告｜不明｜－｜－\n1:00:00｜依頼｜鍵の受け渡し表を今週中に全員が出す｜－｜－")
        result = self.make([notes, "【今後の対応】\n・見積もり [0:00:00]",
                            "■配布\n・学校に配る400枚を広報の担当にお願いする [0:00:35]"], body, pages=["広報"])
        expected = notes.replace("0:00:15", "0:00:00").replace("0:00:32", "0:00:28")
        for question, _ in self.sent[1:]:
            self.assertIn(expected, question)
        self.assertIn("[0:00:00]", result)
        self.assertNotIn("[0:00:35]", result)
        self.make([notes, "ok"], body, pages=["広報"], template="一行で")
        self.assertIn(notes, self.sent[-1][0])

    def test_split_turn(self):
        """@inv INV-MIN-TIMES 発言の先頭と末尾が別の区間でも、前後の発言にまたがらない。"""
        body = ("[0:00:03]\nReview the plan. " + "x" * 11000 +
                " Send the revised drawings.\n[0:01:10]\nThe meeting ends.\n[0:01:30]\nGoodbye.")
        notes = ("0:00:40 | request | Send the revised drawings | Pat | -\n"
                 "0:01:20 | request | Send the revised drawings | Pat | -")
        self.make(["0:00:10 | report | Review the plan | - | -", notes, "None", "None"], body, language="en")
        self.assertIn("0:00:03 | report | Review the plan", self.sent[2][0])
        self.assertIn(notes.replace("0:00:40", "0:00:03"), self.sent[2][0])

    def test_similar_but_different_turn(self):
        """@inv INV-MIN-TIMES 似た表現でも対象や否定の違う発言、別の区間の発言を根拠にしない。"""
        body = ("[0:00:00]\n図書館の案内を今週中に全員が配る。会場の設営は明日までに行わない。\n"
                "[0:00:30]\n" + "空" * 11000 + "\n[0:01:00]\n図書館の案内を今週中に全員が配る。")
        first = ("0:00:10｜決定｜美術館の案内を今週中に全員が配る｜－｜－\n"
                 "0:00:20｜決定｜会場の設営は明日までに行う｜－｜－")
        second = "0:00:05｜報告｜図書館の案内を今週中に全員が配る｜－｜－"
        self.make([first, second, "なし", "なし"], body)
        self.assertIn(first + "\n" + second, self.sent[2][0])

    def test_short_clean_requests_and_document(self):
        """@inv INV-MIN-SHORT 正常な資料付き議事録。各依頼（system と本文）と出力を固定。"""
        doc = self.make(["0:00:03｜決定｜空色の灯りを置く｜－｜－", "【決定事項】\n1. 空色の灯りを置く [0:00:03]",
                         "【議題ごとの要点】\n■作業\n・予備も頼む [0:00:12]"], pages=["空色の灯り"])
        self.assertEqual(doc, "【概要】\nなし\n\n【決定事項】\n1. 空色の灯りを置く [0:00:03]\n\n【今後の対応】\nなし\n\n"
                              "【保留事項】\nなし\n\n【議題ごとの要点】\n■作業\n・予備も頼む [0:00:12]\n\n【次回】\nなし\n")
        self.assertEqual([hashlib.sha256((kw.get("system", "") + "\0" + q).encode()).hexdigest()
                          for q, kw in self.pair_requests + self.sent + self.reviews], [
            "9f042986ebc03f8a894afccd8e71d4fde1aff5a61afef4454aa962a8f7aa0d09",
            "872468108303f55126e338f00534924dee1b5ff74c263d651fb7cb3fbe18e076",
            "24935a6b48cf1ad1fa25cb26eaf36a7d090c3691e2d7fe6da2fb312fd19101d2",
            "44328225af53a18c16ee068d691d8404165d81766184e6de99f8a507bd9c7091",
            "5751cded1a9b277d8f7eb17023ad781c909ebb3c8378f20cf6aba8b0eeb0b8b3",
        ])

    def test_caution_citations_and_trailing_times(self):
        """@inv INV-MIN-TIMES 誤認識の注意、根拠の照合、行末の時刻を両方に。"""
        marked = SHORT + reports.UNHEARD["ja"][0].format("はい")
        result = self.make(["要点", "【今後の対応】\n・設置 [0:00:12]｜期限：未定 [0:00:03] [0:00:44]",
                            "■色\n・色 [0:00:03、0:00:12] [0:00:44]"], marked, pages=["空色"])
        self.assertTrue(all(reports.CAUTION["ja"] in q for q, _ in self.sent))
        self.assertNotIn("0:00:44", result)
        self.assertIn("・設置｜期限：未定 [0:00:03] [0:00:12]", result)
        self.assertIn("・色 [0:00:03] [0:00:12]", result)

    def test_reference_only_during_extraction(self):
        """@inv INV-MIN-MATERIAL-EXTRACT-ONLY 表紙と近い箇所を元の順に。"""
        pages = ["表紙の目印", "空色の灯り・目印甲", "野菜の種類" * 1800, "予備の灯り・目印乙"]
        for kind, edit in (("minutes", None), ("minutes", "二行で"), ("summary", None), ("custom-" + "a" * 16, "一行で")):
            self.make(["要点", "結果", "なし"], kind=kind, template=edit, pages=pages)
            self.assertEqual(len(self.pair_requests), 1)
            first, *rest = [q for q, _ in self.sent]
            self.assertIn("<<<", first)
            self.assertIn("発言にない締切", first)
            self.assertLess(first.index("表紙の目印"), first.index("目印甲"))
            self.assertLess(first.index("目印甲"), first.index("目印乙"))
            self.assertNotIn("野菜", first)
            self.assertEqual(len(rest), 2 if kind == "minutes" and not edit else 1)
            for question in rest:
                self.assertNotIn("目印", question)
                self.assertIn("要点", question)

    def test_material_dates_and_figures(self):
        """@inv INV-MIN-MATERIAL-MARK 発言にある表記違い、未知の値、時刻や番号は除外。"""
        for lang, mark in (("ja", "（資料より）"), ("en", " (from materials)")):
            spoken = SHORT + "\n三月十九日 四千八百七十円 ７，５００円 十九日 May 6th"
            pages = ["3/19  4,870円 7500円 19日 5月6日 4月20日 ６，２５０円 1  12  3"]
            result = self.make(["notes", "1. 3/19 ４８７０円 7,500円 19日 5/6 [0:00:12]\n2. April 20 6,250円 81円 [0:00:03]",
                                "■Sky\n- 3月19日 19 March 4月20日 6月20日 [0:00:12]"],
                               spoken, language=lang, pages=pages)
            self.assertEqual(result.count(mark), 3, result)
            self.assertIn(f"April 20{mark} 6,250円{mark} 81円 [0:00:03]", result)
            self.assertIn(f"4月20日{mark} 6月20日 [0:00:12]", result)

    def test_no_empty_updates(self):
        """@inv INV-MIN-NO-EMPTY 同じ議題の具体的な話、依頼、数値、日付は残す。"""
        keep = ["先週の件の報告があった", "四千円の件の報告があった", "設置依頼の件の報告があった",
                "3月8日の件の報告があった", "点灯時間を短縮した。", "A request was discussed."]
        text = "■机\n・机の件の報告があった。 [0:00:03]\n■照明\n・照明の件の報告があった\n■照明\n"
        result = self.make(["要点", "なし", text + "\n".join("・" + s for s in keep)], pages=["照明"])
        self.assertNotIn("机", result)
        self.assertEqual(result.count("照明"), 1)
        for s in keep:
            self.assertIn(s, result)

    def test_one_cut_per_stage(self):
        """@inv INV-MIN-CUT 切れた答えを混ぜず、成功した範囲を作り直さない。"""
        cut = ("途中の答え", "length")
        result = self.make([cut, "前半", "後半", cut, "【決定事項】\n1. 採用", "【次回】\n未定",
                            cut, "■色\n・青", "■色\n・赤"], pages=["灯り"])
        self.assertNotIn("途中", result)
        self.assertIn("採用", result)
        self.assertIn("前半\n後半", self.sent[3][0])
        self.assertIn("・青\n・赤", result)
        with self.assertRaisesRegex(ollama.OllamaError, "AI の回答が途中で切れました"):
            self.make([cut] * 10, pages=["灯り"])
        self.assertLessEqual(len(self.sent), 4)

    def test_context_and_cancellation(self):
        """@inv INV-MIN-CUT 小さい文脈でも入力と回答を収め、中止の例外は通す。"""
        with patch.dict(reports.config_file.values, num_ctx=8192):
            for lang in ("en", "ja"):
                self.make(["ok"] * 100, LONG, pages=["灯り" * 6000], language=lang)
                for q, kw in self.pair_requests:
                    self.assertNotIn("system", kw)
                    self.assertEqual(kw["limit"], 1200)
                    self.assertLessEqual(len(q) + kw["limit"], 8192)
                for q, kw in self.sent:
                    self.assertGreater(kw["limit"], 0)
                    self.assertLessEqual(len(q) + len(kw["system"]) + kw["limit"], 8192)
                for q, kw in self.reviews:
                    self.assertLessEqual(len(q) + len(kw["system"]) + kw["limit"], 8192)
        with patch.object(ollama, "generate", side_effect=ollama.OllamaError("")) as mock:
            with self.assertRaises(ollama.OllamaError):
                reports.generate(LONG, dict(model=support.MODEL), lambda *_: None)
            self.assertEqual(mock.call_count, 1)

    def test_original_requests_and_result(self):
        """@inv INV-MIN-OWN-TEMPLATE 書き換えた様式と他の文書は従来と同じ。"""
        for lang, words in reports.LANGUAGES.items():
            for kind in ("minutes", "meeting", "summary", "report", "actions", "custom-" + "b" * 16):
                template = words["defaults"].get(kind, "Mine") + ("!" if kind == "minutes" else "")
                for body, pages in ((SHORT, []), (LONG, None)):
                    result = self.make(["out"] * 3, body, language=lang, pages=pages, kind=kind, template=template)
                    self.assertEqual(result, "out\n")
                    source = body
                    expected = []
                    if body == LONG:
                        extract = words["extract"].replace("{prompt}", template)
                        expected.extend(words["question"].format(prompt=extract, body=x) for x in reports.split(body))
                        source = "out\nout"
                    expected.append(words["question"].format(prompt=template, body=source))
                    self.assertEqual(self.sent, [(q, dict(system=words["system"], temperature=0.1)) for q in expected])

    def test_short_without_reference_and_inline_headings(self):
        """@inv INV-MIN-ONE-FILE 短い会議は原文から一度で作り、見出しの同行の本文も残す。"""
        result = self.make(["**【概要】**空色。\n【次回】：明日\n【決定事項】\nなし"], pages=["   "])
        self.assertEqual(len(self.sent), 1)
        self.assertNotIn("<<<", self.sent[0][0])
        self.assertIn(SHORT, self.sent[0][0])
        self.assertIn("【概要】\n空色。", result)
        self.assertIn("【次回】\n明日", result)
        self.assertEqual(result.count("なし"), 4)

    def test_maximum_custom_layout_in_small_context(self):
        """@inv INV-MIN-OWN-TEMPLATE 最小の文脈で独自様式を削らず、表紙を抜き出しに残す。"""
        template = "x" * 4000
        with patch.dict(reports.config_file.values, num_ctx=8192):
            result = self.make(["notes", "answer"], SHORT + reports.UNHEARD["en"][0].format("Hi"),
                               language="en", template=template, pages=["cover"])
        self.assertEqual(result, "answer\n")
        self.assertIn("cover", self.sent[0][0])
        self.assertNotIn("cover", self.sent[1][0])
        for question, kw in self.sent:
            self.assertIn(template, question)
            self.assertLessEqual(len(question) + len(kw["system"]) + kw["limit"], 8192)

    def test_each_chunk_selects_its_own_reference(self):
        """@inv INV-MIN-MATERIAL-EXTRACT-ONLY 長くても区間の話と表紙だけを上限内で渡す。"""
        body = "光源" * 5500 + "机上"
        pages = ["表紙", "光源の種類" * 1400, "机上の配置" * 1100]
        self.make(["一", "二", "概要", "■内容\n・具体的な話"], body, pages=pages)
        left, right = (q.split("【照合用資料】\n")[1].split("\n【照合用資料終わり】")[0] for q, _ in self.sent[:2])
        for page in (left, right):
            self.assertTrue(page.startswith("表紙"))
            self.assertLessEqual(len(page), 4500)
        self.assertIn("光源", left)
        self.assertNotIn("机上", left)
        self.assertIn("机上", right)
        self.assertNotIn("光源", right)

    def test_missing_spoken_figures_only(self):
        """@inv INV-MIN-MATERIAL-MARK 時刻や行番号を発言の数字に数えず、AI の付けた誤った印を外す。"""
        result = self.make(["メモ", "【決定事項】\n1. 12件と1組、15人（資料より） [0:00:12]",
                            "■予算\n・４，８７０万円"], SHORT + "\n1. 四千八百七十万円", pages=["12件 1組 4870万円"])
        self.assertIn("1. 12件（資料より）と1組（資料より）、15人 [0:00:12]", result)
        self.assertEqual(result.count("（資料より）"), 2)

    def test_brief_subject_competes_with_the_main_subject(self):
        """@inv INV-MIN-MATERIAL-EXTRACT-ONLY 長い話の最後の短い話題も選ぶ。"""
        pages = ["表紙"] + ["組立工程" * 45 + "倉庫" * 30] * 24 + ["星砂硝子の磨き方" * 28]
        body = "組立工程" * 2625 + "星砂硝子の磨き方"
        self.make(["要点", "概要", "なし"], body, pages=pages)
        question = self.sent[0][0]
        self.assertIn("星砂硝子", question.split("【照合用資料】")[1])
        self.assertLess(question.index("倉庫"), question.rindex("星砂硝子"))

    def test_agendas_and_cut_between_date_and_label(self):
        """@inv INV-MIN-MATERIAL-EXTRACT-ONLY 後続の資料、改行や断片の境目にある日程も拾う。"""
        pages = ["表紙", "次第　連絡先", "Agenda: colour", "NEXT MEETING", "森" * 237 + "次回\n七月十五日", "次回は未定"]
        picked = reports.report_materials.Reference(pages).select("青色", 4500)
        for word in ("次第", "Agenda", "NEXT MEETING", "次回\n七月十五日"):
            self.assertIn(word, picked)
        self.assertNotIn("未定", picked)
        small = reports.report_materials.Reference(["別紙", "星" * 100 + "次回 2027/7/15" + "雨" * 120])
        picked = small.select("光", 400)
        self.assertIn("次回 2027/7/15", picked)
        self.assertLessEqual(len(picked), 100)
        many = ["別紙"] + ["次第" + "雨" * 200] * 30 + ["砂時計の設計"]
        picked = reports.report_materials.Reference(many).select("砂時計", 4500)
        self.assertIn("砂時計", picked)
        self.assertGreater(picked.count("次第"), 0)
        self.assertLessEqual(len(picked.split("砂時計")[0]), 4500 // 4)

    def test_spoken_and_reference_dates_in_instructions(self):
        """@inv INV-MIN-MATERIAL-EXTRACT-ONLY 日付が違えば両方を残し、読みの近さだけで置換しない。"""
        for lang, words in (("ja", ("両方", "読み", "同じ件", "要確認")),
                            ("en", ("both dates", "sound", "same matter", "to be checked"))):
            self.make(["note", "result", "None"], pages=["Agenda 7/15"], language=lang)
            guide = self.sent[0][0].split("<<<")[0]
            for word in words:
                self.assertIn(word, guide)
            self.assertIn(words[0], self.sent[0][0].split(">>>")[-1])
            self.assertNotIn("Agenda 7/15", self.sent[-1][0])

    def test_added_year_and_japanese_era(self):
        """@inv INV-MIN-MATERIAL-MARK 年の補足、元号の読み替え、発言と資料の年の衝突。"""
        tag = "（資料より）"
        for voice, page, out, suffix in (
            ("予定", "3月19日", "2027年3月19日", tag),
            ("予定", "令和九年三月十九日", "令和9年3月19日", tag),
            ("2027/03/19", "令和9年3月19日", "令和九年三月十九日", ""),
            ("三月十九日", "March 19, 2027", "2027年3月19日", ""),
            ("2026年3月19日", "3/19", "2027年3月19日", ""),
            ("2026年3月19日", "令和9年3月19日", "March 19, 2027", tag),
            ("2026年3月19日", "令和9年3月19日", "2026年3月19日", ""),
            ("予定", "令和元年5月1日", "2019年5月1日", tag),
        ):
            with self.subTest(voice=voice, page=page, out=out):
                result = self.make(["note", "【次回】\n" + out, "なし"], voice, pages=[page])
                self.assertTrue(result.endswith(out + suffix + "\n"), result)

    def test_clock_and_spoken_half_hour(self):
        """@inv INV-MIN-MATERIAL-MARK 録音時刻と開催時刻を分け、時分をまとめて照合する。"""
        for voice, out, expected in (
            ("[0:14:30]", "14:30から", "14:30（資料より）から"),
            ("二時半", "14:30と2:30", "14:30と2:30"),
            ("午後2時半", "14:30と2:30", "14:30と2:30（資料より）"),
            ("14時30分", "１４：３０", "１４：３０"),
            ("十六時", "16:00", "16:00"),
            ("16:00", "16時", "16時"),
            ("午前二時半", "午後二時半", "午後二時半（資料より）"),
        ):
            with self.subTest(voice=voice):
                result = self.make(["note", "【次回】\n" + out, "なし"], voice, pages=["14:30、2:30、16:00"])
                self.assertTrue(result.endswith(expected + "\n"), result)

    def test_ranges_and_repeated_values(self):
        """@inv INV-MIN-MATERIAL-MARK 範囲の片方だけが発言にある場合も、末尾だけに印を付ける。"""
        tag = "（資料より）"
        text = "12/25-28、10〜12人、13:30-15:00、30人と30人\n30人"
        result = self.make(["note", "【次回】\n" + text, "なし"], "12月25日、12人、午後三時", pages=[text])
        self.assertIn(f"12/25-28{tag}、10〜12人{tag}、13:30-15:00{tag}、30人{tag}と30人\n30人{tag}", result)
        result = self.make(["note", text, "なし"], "12月25日から12月28日、10人から12人、13時半から15時、30人", pages=[text])
        self.assertNotIn(tag, result)
        result = self.make(["note", "12/25-28、12月25日から10人", "なし"], "12月25日と28日", pages=[text])
        self.assertIn("12/25-28、12月25日から10人" + tag, result)

    def test_merge_overlapping_topic_titles(self):
        """@inv INV-MIN-NO-EMPTY 区間をまたぐ見出しを初出位置でまとめ、例外や別の対象は残す。"""
        first = "■備品の貸出\n・台帳を作る [0:00:03]\n■予算\n・見積待ち\n■灯りの設計方針\n・色を変更"
        last = "■備品の貸出の対応方針\n・台帳を作る。 [0:00:12]\n・返却は翌日\n■予算以外\n・場所を確認\n■灯りの設計\n・高さは未定\n■備品の貸出以外\n・販売は停止"
        result = self.make(["前" * 3000, "後" * 3000, "概要", first, last], LONG)
        self.assertIn("■備品の貸出\n・台帳を作る [0:00:03] [0:00:12]\n・返却は翌日\n■予算", result)
        self.assertIn("■灯りの設計方針\n・色を変更\n・高さは未定", result)
        self.assertIn("■予算以外", result)
        self.assertIn("■備品の貸出以外", result)
        self.assertEqual(len(self.sent), 5)
