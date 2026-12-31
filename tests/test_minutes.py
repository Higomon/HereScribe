"""資料と発言はすべて架空。Ollama に届く文と、画面に渡す文書を調べる。"""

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

        def reply(model, prompt, **kw):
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
