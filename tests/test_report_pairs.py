"""資料の表記に直す範囲を、架空の発言と偽の AI で確かめる。"""

import unittest
from unittest.mock import patch

from . import support
import ollama
import report_pairs
import reports


class Pairs(unittest.TestCase):
    def correct(self, body, pages, answer, lang="ja"):
        changes = report_pairs.Corrections(body, pages, lang)
        changes.collect(answer, 0, len(body))
        return changes.replace(0, len(body))

    def test_evidence_and_sound(self):
        """@inv INV-MIN-MATERIAL-EXTRACT-ONLY 原文、資料全体、両方の読みを照合する。"""
        body = "波時計と空時計、花の浜を見て、夜の音を聞く。"
        pages = ["浪時計、雲時計、華、葉間、根", "別紙に空時計も載っている"]
        pairs = """波時計（なみどけい）→浪時計（なみとけい）
空時計（そらどけい）→雲時計（そらどけい）
花（はな）→華（はな）
浜（はまべ）→葉間（きたのしま）
夜（よるの）→寄る（よるの）
夕時計（ゆうどけい）→雲時計（ゆうどけい）
音→根"""
        self.assertEqual(self.correct(body, pages, pairs), body.replace("波時計", "浪時計"))
        self.assertEqual(report_pairs._sound("びゃぷー"), report_pairs._sound("ひやふう"))

    def test_best_distinct_spelling_or_neither(self):
        """@inv INV-MIN-MATERIAL-EXTRACT-ONLY 同点は使わず、同じ対の重複では同点にしない。"""
        pages = ["雪硝子、雪瓦、雪鏡"]
        near = "雪ガラス（ゆきがらす）→雪硝子（ゆきがらす）"
        other = "雪ガラス（ゆきがらす）→雪瓦（ゆきがわら）"
        tied = "雪ガラス（ゆきがらす）→雪鏡（ゆきからす）"
        for answer, want in (([other], "雪瓦"), ([near, near, other], "雪硝子"), ([other, tied, near], "雪ガラス")):
            self.assertEqual(self.correct("雪ガラス", pages, "\n".join(answer)), want)

    def test_numbers_and_codes(self):
        """@inv INV-MIN-MATERIAL-MARK 数量や日時は読みが似ていても変更しない。"""
        body = "四月十日、午後二時半、百円、二十人、AB21、20kg、USD100"
        pages = ["五月十日、午後二時、千円、二十一人、AB31、21kg、USD101"]
        pairs = """四月十日（しがつとおか）→五月十日（ごがつとおか）
午後二時半（ごごにじはん）→午後二時（ごごにじ）
百円（ひゃくえん）→千円（ひゃくえん）
二十人（にじゅうにん）→二十一人（にじゅういちにん）
AB21（えーびーにじゅういち）→AB31（えーびーさんじゅういち）
20kg（にじゅっきろ）→21kg（にじゅういちきろ）
USD100（ひゃくどる）→USD101（ひゃくいちどる）"""
        self.assertEqual(self.correct(body, pages, pairs), body.replace("AB21", "AB31"))

    def test_boundaries_headers_and_longest(self):
        """@inv INV-MIN-TIMES 長い別の語、話者行、時刻を保ち、重なる語は長い方だけ。"""
        body = "[0:00:01] 水庭：\n水庭と水庭の塔。水庭園、海水庭。ミナモ、ミナモリ、ナミナモ。AXL、AXL5、ＢAXL。"
        pages = ["水廷、水の塔、ミナノ、AXR"]
        pairs = """水庭（みずにわ）→水廷（みずにわ）
水庭の塔（みずにわのとう）→水の塔（みずのとう）
ミナモ（みなも）→ミナノ（みなの）
AXL（えーえっくすえる）→AXR（えーえっくすあーる）"""
        self.assertEqual(self.correct(body, pages, pairs),
                         "[0:00:01] 水庭：\n水廷と水の塔。水庭園、海水庭。ミナノ、ミナモリ、ナミナモ。AXR、AXL5、ＢAXL。")
        changes = report_pairs.Corrections(body, pages, "ja")
        changes.collect(pairs, 0, len(body))
        cut = body.index("水庭園") + 2
        self.assertTrue(changes.replace(0, cut).endswith("水庭"))

    def test_english(self):
        """@inv INV-MIN-MATERIAL-EXTRACT-ONLY 英語はつづりで照合し、短い語と遠い語は残す。"""
        self.assertEqual(self.correct("Zentar Zentary Ox Comet", ["Zentor Or Brook"],
                                     "Zentar → Zentor\nOx → Or\nComet → Brook", "en"), "Zentor Zentary Ox Comet")
        self.generate("Try Zentar.", ["Zentor"], ("Zentar → Zentor", "stop"), language="en")
        self.assertIn("Try Zentor.", self.calls[1][0])
        self.assertIn("one point per line", self.calls[3][0])

    def test_english_figures_and_codes(self):
        """@inv INV-MIN-MATERIAL-MARK 英字が混じっても日付、金額、数量は型番と区別する。"""
        body = "May12 USD-500 fifteen 150kg AX-210"
        pages = ["May13 USD-501 fifty 151kg AX-211"]
        pairs = "May12 → May13\nUSD-500 → USD-501\nfifteen → fifty\n150kg → 151kg\nAX-210 → AX-211"
        self.assertEqual(self.correct(body, pages, pairs, "en"), body.replace("AX-210", "AX-211"))

    def test_never_rescan_a_replacement(self):
        """@inv INV-MIN-MATERIAL-EXTRACT-ONLY 直した箇所と後続の文字で新しい語ができても触らない。"""
        body = "あおぞら庭の花と、青空庭の花。"
        pages = ["青空庭、青空庭の華"]
        pairs = ("あおぞら庭（あおぞらにわ）→青空庭（あおぞらにわ）\n"
                 "青空庭の花（あおぞらにわのはな）→青空庭の華（あおぞらにわのはな）")
        self.assertEqual(self.correct(body, pages, pairs), "青空庭の花と、青空庭の華。")

    def test_shared_pairs_must_have_local_evidence(self):
        """@inv INV-MIN-MATERIAL-EXTRACT-ONLY 後の対も使い、区間をまたぐ同点と候補元にない語は残す。"""
        first = "青砂と白砂。青砂丘もある。"
        last = "青砂と白砂と赤砂。"
        body = first + "。" * (reports.LIMIT - len(first)) + last
        replies = iter(["白砂（しろすな）→城砂（しろすな）\n赤砂（あかすな）→紅砂（あかすな）",
                        "白砂（しろすな）→代砂（しろすな）\n青砂（あおすな）→蒼砂（あおすな）",
                        "メモ甲", "メモ乙", "なし", "なし"])
        with patch.object(ollama, "generate", side_effect=lambda *a, **kw: (next(replies), "stop")) as ai:
            reports.generate(body, dict(kind="minutes", model=support.MODEL), lambda *_: None,
                             materials=["蒼砂、城砂、代砂、紅砂"])
        a, b, x, y, main, topics = [call.args[1] for call in ai.call_args_list]
        self.assertIn(first, a)
        self.assertIn(last, b)
        self.assertIn("蒼砂と白砂。青砂丘もある。", x)
        self.assertIn("蒼砂と白砂と赤砂。", y)
        self.assertNotIn("紅砂", main + topics)

    def generate(self, body, pages, pair, kind="minutes", language="ja"):
        self.calls = []
        def fake(model, question, **options):
            self.calls.append((question, options))
            if report_pairs.INSTRUCTIONS[language] in question:
                return pair
            if "<<<" in question:
                return "note", "stop"
            return "【決定事項】\n1. AX32を使う [0:00:01]", "stop"
        with patch.object(ollama, "generate", fake):
            return reports.generate(body, dict(kind=kind, model=support.MODEL), lambda *_: None, language, pages)

    def test_only_the_extraction_uses_the_corrected_copy(self):
        """@inv INV-MIN-MATERIAL-MARK 元の本文で数値を照合し、資料は仕上げに渡さない。"""
        body = "[0:00:01] 話者1：\nAX31を使う。"
        pages = ["資料固有の印 AX32"]
        pair = ("AX31（えーえっくすさんいち）→AX32（えーえっくすさんに）", "stop")
        result = self.generate(body, pages, pair)
        check, extract, main, topics, review = [q for q, _ in self.calls]
        self.assertIn(body, check)
        self.assertIn("AX32を使う", extract)
        self.assertIn("<<<", extract)
        self.assertNotIn("資料固有の印", main + topics + review)
        self.assertIn("1点1行", topics)
        self.assertIn("行末", topics)
        self.assertIn("AX32（資料より）を使う [0:00:01]", result)
        self.generate(body, pages, pair, kind="summary")
        self.assertIn("AX32を使う", self.calls[1][0])
        self.assertEqual(len(self.calls), 3)

    def test_partial_answer(self):
        """@inv INV-MIN-CUT 途切れた回答の最終行は形が整っていても使わず、前の行は検査する。"""
        answer = ("青砂（あおすな）→蒼砂（あおすな）\n"
                  "浜辺（はまべ）→星空（ほしぞら）\n"
                  "白砂（しろすな）→城砂（しろすな）")
        body = "青砂と浜辺と白砂"
        for reason, expected in (("length", "蒼砂と浜辺と白砂"), ("error", body), ("stop", "蒼砂と浜辺と城砂")):
            self.generate(body, ["蒼砂、星空、城砂"], (answer, reason))
            self.assertIn(expected, self.calls[1][0])

    def test_list_markers_readings_and_containment(self):
        """@inv INV-MIN-MATERIAL-EXTRACT-ONLY 箇条書きと読みの区切りを許し、敬称の有無だけなら残す。"""
        answer = ("・ 青砂（あお　すな）→蒼砂（あお・すな）\n"
                  "- 白砂（しろ すな）→城砂（しろすな）\n"
                  "星渡さん（ほしわたりさん）→星渡（ほしわたり）\n"
                  "月渡（つきわたり）→月渡さん（つきわたりさん）")
        self.generate("青砂と白砂、星渡さんと月渡", ["蒼砂、城砂、星渡、月渡さん"], (answer, "stop"))
        self.assertIn("蒼砂と城砂、星渡さんと月渡", self.calls[1][0])
        self.generate("Zentar and Limora.", ["Zentor Limo"], ("- Zentar → Zentor\nLimora → Limo", "stop"),
                      language="en")
        self.assertIn("Zentor and Limora.", self.calls[1][0])

    def test_pair_request(self):
        """@inv INV-MIN-MATERIAL-EXTRACT-ONLY 日英とも指示、資料、発言の順にし、system は渡さない。"""
        for lang, frame in (("ja", "【資料】\n星の別紙\n【発言】\n空の話"),
                            ("en", "[Reference]\n星の別紙\n[Transcript]\n空の話")):
            self.generate("空の話", ["星の別紙"], ("", "stop"), language=lang)
            question, options = self.calls[0]
            self.assertTrue(question.startswith(report_pairs.INSTRUCTIONS[lang]))
            self.assertTrue(question.endswith(frame))
            self.assertIn("20", question)
            self.assertNotIn("system", options)
            self.assertEqual(options["temperature"], 0)

    def test_broken_answer_or_connection(self):
        """@inv INV-MIN-CUT 完成行がない場合は原文で続ける。中止や接続失敗は伝える。"""
        for pair in (("青砂（あおすな）→蒼砂（あおすな）", "length"), ("", "stop"), ("青砂 → 蒼砂", "stop")):
            self.generate("青砂です", ["蒼砂"], pair)
            self.assertIn("青砂です", self.calls[1][0])
        for message in ("", "接続できません"):
            with patch.object(ollama, "generate", side_effect=ollama.OllamaError(message)) as call:
                with self.assertRaises(ollama.OllamaError):
                    reports.generate("発言", dict(model=support.MODEL), lambda *_: None, materials=["資料"])
                self.assertEqual(call.call_count, 1)

    def test_larger_reference_and_no_change_without_it(self):
        """@inv INV-MIN-MATERIAL-EXTRACT-ONLY 対の照合だけ資料を広げる。資料なしなら増やさない。"""
        pages = ["星空" * 120] * 50
        self.generate("星空の展示", pages, ("なし", "stop"))
        first, second = self.calls[:2]
        self.assertEqual(first[1]["limit"], 1200)
        self.assertGreater(first[0].count("星空") * 2, 8000)
        self.assertLessEqual(second[0].count("星空") * 2, 4502)
        self.generate("星空の展示", [], ("なし", "stop"))
        self.assertEqual(len(self.calls), 1)
        self.assertNotIn("1点1行", self.calls[0][0])
