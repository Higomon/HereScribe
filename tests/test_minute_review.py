"""架空の発言から作った標準議事録の見直し。"""

from contextlib import redirect_stderr
from io import StringIO
import json
import unittest
from unittest.mock import patch

from . import support
import minute_review
import minutes
import ollama
import reports


VOICE = """[0:00:00]
札は係が読み取る仕組みです。
[0:00:20]
受付台を増やしましょう。賛成です。
[0:01:00]
図面を預かれば私が案内図を描きます。
[0:03:00]
日用品の売れ行きが落ちてきたんです。"""
DRAFT = """【概要】
庭園の受付と案内図。
【決定事項】
1. 札を読み取る仕組み [0:00:00]
　現行の手順の説明
2. 受付台を増やす [0:00:20]
【今後の対応】
・図面を預かれば案内図を描く｜担当：制作班｜期限：未定 [0:01:00]
【議題ごとの要点】
■受付
・台帳を使う [0:00:00]
・増設場所は入口脇 [0:00:20]
■案内図
・紙面は横長 [0:01:00]
・裏口は明日閉鎖のお知らせ [0:02:00]
・倉庫の照明の交換をお願いします [0:02:10]
・鍵の返却期限は明日 [0:02:30]
■別の話
・日用品の売れ行きが落ちた [0:03:00]"""


OVERLAP = DRAFT.replace("【今後の対応】", "3. 案内図を描く [0:01:00]\n【今後の対応】")


def reply(off=(), repeat=()):
    return json.dumps(dict(off=off, repeat=repeat)), "stop"


def flags(values):
    return json.dumps(values), "stop"


class Review(unittest.TestCase):
    def check(self, answer, draft=DRAFT, body=VOICE, lang="ja", context=32768, *, decisions=None):
        doc = minutes.Document(lang)
        doc.add(draft, tuple(range(6)))
        self.before = doc.render()
        log = StringIO()
        self.prompt = self.core = ""
        self.limit = 0

        def ask(model, prompt, **options):
            if options["system"] == minute_review.QUESTIONS[lang]:
                self.assertFalse(self.core)
                self.core = prompt
                result = decisions if decisions is not None else flags({})
            else:
                self.assertFalse(self.prompt)
                self.prompt = prompt
                self.limit = options["limit"]
                result = answer
            if isinstance(result, Exception):
                raise result
            return result

        with patch.object(ollama, "generate", ask), redirect_stderr(log):
            minute_review.review(doc, body, support.MODEL, lang, context)
        self.changes = doc.changes
        self.log = log.getvalue()
        return doc.render()

    def test_bad_answer(self):
        """@inv INV-PRE-KEEP-ON-FAIL 途切れ、失敗、壊れた番号では一字も変えない。中止は伝える。"""
        text = reply(off=[13])[0]
        for answer in ((text, "length"), (text, "error"), ("", "stop"), (text[:-1], "stop"),
                       ("[]", "stop"), ("not JSON", "stop"), reply(repeat=[[4]]),
                       reply(off=[2, 999]), ollama.OllamaError("接続に失敗")):
            doc = self.check(answer, decisions=answer)
            self.assertTrue(self.prompt)
            self.assertEqual(doc, self.before)
            self.assertFalse(any(self.changes.values()))
        with self.assertRaises(ollama.OllamaError):
            self.check(ollama.OllamaError(""))
        with self.assertRaises(ollama.OllamaError):
            self.check(reply(), decisions=ollama.OllamaError(""))
        doc = self.check(reply(), DRAFT + "あ" * 9000, context=8192)
        self.assertFalse(self.prompt)
        self.assertEqual(doc, self.before)

    def test_independent_failures(self):
        """@inv INV-PRE-KEEP-ON-FAIL 一方の見直しが失敗しても他方を反映する。"""
        for bad in (ollama.OllamaError("接続失敗"), ("{", "stop"), ('{"4":[0,1]}', "length")):
            doc = self.check(bad, OVERLAP, decisions=flags({4: [0, 1]}))
            self.assertNotIn("3. 案内図を描く", doc)
            self.assertIn("日用品", doc)
            doc = self.check(reply(off=[14]), OVERLAP, decisions=bad)
            self.assertIn("3. 案内図を描く", doc)
            self.assertNotIn("日用品", doc)

    def test_mixed_ids(self):
        """@inv INV-PRE-KEEP-ON-FAIL 壊れた要素だけを飛ばす。2問の欠落・真偽値・範囲外は無効。"""
        draft = DRAFT + "\n■補足\n・台帳を使う [0:00:00]"
        for off in (13, "13", "#13"):
            for invalid in ([False, 1], [0, 1, 0], [1], [0, 2], "01", None):
                data = {"off": [off, [], True, "#5a"], "repeat": [[4], [False, 6], ["16", "#6"]]}
                doc = self.check((json.dumps(data, indent=4), "stop"), draft, decisions=flags({2: invalid}))
                self.assertNotIn("日用品", doc)
                self.assertNotIn("■補足", doc)
                self.assertIn("1. 札を読み取る仕組み", doc)
                self.assertEqual(doc.count("台帳を使う"), 1)
                self.assertEqual(len(self.changes["repeat"]), 1)
        for n in (2, "2", "#2"):
            doc = self.check(reply(), OVERLAP, decisions=flags({str(n).replace("2", "4"): [0, 1], "bad": [0, 1]}))
            self.assertEqual(self.changes["move"], ["3. 案内図を描く [0:01:00]"])
        doc = self.check(reply(), OVERLAP, decisions=flags({"4": [0, 1], "#4": [1, 0]}))
        self.assertEqual(doc, self.before)

    def test_many_rows(self):
        """@inv INV-PRE-REPEAT 150行。改行、数字の文字列、#付きが混じっても全組を照合する。"""
        draft = "【決定事項】\n" + "\n".join(
            f"{i}. 第{i}班は印刷する [0:00:20]" for i in range(1, 13))
        draft += "\n【議題ごとの要点】\n■一覧\n" + "\n".join(
            f"・第{i}班の現況 [0:01:00]" for i in range(14, 138))
        draft += "\n■補足\n" + "\n".join(
            f"・第{i}班の印刷 [0:00:20]" for i in range(1, 13))
        answer = json.dumps(dict(off=[str(n) for n in range(106, 136)],
                                 repeat=[[str(n + 138), str(n)] for n in range(1, 13)]), indent=4)
        doc = self.check((answer, "stop"), draft)
        self.assertLess(len(answer), self.limit)
        self.assertIn("#150 ", self.prompt)
        self.assertEqual(len(self.changes["off"]), 30)
        self.assertEqual(len(self.changes["repeat"]), 12)
        self.assertNotIn("■補足", doc)
        self.assertIn("12. 第12班は印刷する", doc)

    def test_review_budget(self):
        """@inv INV-PRE-KEEP-ON-FAIL 小さい文脈では回答の上限だけを縮め、切れたら全文を残す。"""
        draft = DRAFT + "あ" * 5300
        doc = self.check((reply(off=[13])[0], "length"), draft, context=8192)
        self.assertGreaterEqual(self.limit, 512)
        self.assertLess(self.limit, minute_review.LIMIT)
        self.assertLessEqual(len(self.prompt) + len(minute_review.RULES["ja"]) + self.limit, 8192)
        self.assertEqual(doc, self.before)

    def test_move(self):
        """@inv INV-PRE-MOVE-NOT-DROP 根拠と前後の発言を付けて聞く。作業の行に同じ中身がある決定だけを外し、番号を詰める。"""
        doc = self.check(reply(), OVERLAP.replace("2. 受付台", "2. 案内図を描く [0:01:00]\n3. 受付台"),
                         decisions=flags({2: [0, 1], 3: [0, 1], 5: [0, 1], 999: [0, 1]}))
        self.assertIn("札は係が読み取る仕組みです", self.core)
        self.assertIn("受付台を増やしましょう", self.core)
        self.assertNotIn("■受付", self.core)
        self.assertNotIn("札は係が読み取る仕組みです", self.prompt)
        self.assertIn("1. 札を読み取る仕組み [0:00:00]\n　現行の手順の説明\n2. 受付台を増やす [0:00:20]", doc)
        self.assertIn("図面を預かれば案内図を描く｜担当：制作班", doc)
        self.assertEqual(len(self.changes["move"]), 2)
        self.assertNotIn("札", self.log)
        self.check(reply())
        self.assertNotIn("日用品の売れ行きが落ちてきたんです", self.core)

    def test_guard(self):
        """@inv INV-PRE-GUARD 決定・作業の時刻、連絡、依頼、期限は守る。大半の除外は拒否。"""
        for n in (5, 6, 7, 9, 10, 11, 12):
            doc = self.check(reply(off=[n, 13, 999]))
            self.assertEqual(doc, self.before.replace("■別の話\n・日用品の売れ行きが落ちた [0:03:00]\n", ""))
            self.assertEqual(self.changes["off"], ["・日用品の売れ行きが落ちた [0:03:00]"])
            self.assertNotIn("日用品", self.log)
        doc = self.check(reply(off=[5, 8, 13]), decisions=flags({2: [0, 1]}))
        self.assertEqual(doc, self.before)
        self.assertFalse(any(self.changes.values()))

    def test_only_notices(self):
        """@inv INV-PRE-GUARD 全行が保護対象のときは見直しを頼まない。"""
        draft = "【議題ごとの要点】\n■各班の連絡\n・備品は裏口にある [0:01:00]\n・工事は明日 [0:00:20]"
        self.assertEqual(self.check(reply(off=[1]), draft), self.before)
        self.assertFalse(self.prompt)

    def test_aside(self):
        """@inv INV-PRE-GUARD 注記や名詞だけでは守らない。部分指定の連絡と具体的な依頼は守る。"""
        draft = DRAFT.split("■別の話")[0] + (
            "■通販の予定と案内\n・利益の30%（要確認）が家具 [0:03:00]\n"
            "・通販の在庫が期限切れで戻る [0:03:10]\n・売上確認のお知らせ [0:03:20]")
        for ids in ([13], [14, 15, 16]):
            doc = self.check(reply(off=ids), draft)
            self.assertNotIn("通販", doc)
            self.assertEqual(len(self.changes["off"]), 3)
        self.assertIn("売上確認", self.check(reply(off=[16]), draft))
        for task in ("明日までに提出", "全員に周知する", "担当は受付班", "届けてください",
                     "印刷を依頼した", "案内図を描く"):
            doc = self.check(reply(off=[13]), draft.replace("売上確認のお知らせ", task))
            self.assertIn(task, doc)
            self.assertNotIn("期限切れ", doc)

    def test_decisions(self):
        """@inv INV-PRE-MOVE-NOT-DROP 合意・不明・単独の作業を残し、同時刻の同じ作業だけをまとめる。同時刻でも別件は残す。"""
        draft = ("【決定事項】\n1. 札を読む [0:00:00]\n2. 台を増やす [0:00:20]\n"
                 "3. 案内図を描く [0:01:00]\n4. 予備の札も作る [0:01:00]\n"
                 "5. 紙を持ち帰る [0:03:00]\n【今後の対応】\n"
                 "・案内図を描く｜担当：制作班｜期限：未定 [0:01:00]")
        doc = self.check(reply(), draft, decisions=flags({1: [0, 0], 2: [1, 1], 3: [0, 1],
                                                            4: [0, 1], 5: [0, 1]}))
        self.assertIn("1. 札を読む", doc)
        self.assertIn("2. 台を増やす", doc)
        self.assertIn("3. 予備の札も作る", doc)
        self.assertIn("4. 紙を持ち帰る", doc)
        self.assertEqual(doc.count("案内図を描く"), 1)
        self.assertEqual(len(self.changes["move"]), 1)

    def test_decision_only_facts(self):
        """@inv INV-PRE-MOVE-NOT-DROP 分担と作業側にない担当・数量・期限を守る。"""
        for item in ("4部印刷する", "16日に印刷する", "印刷する（担当：係甲）", "係甲が印刷する", "A が印刷する"):
            draft = f"【決定事項】\n1. {item} [0:00:20]\n【今後の対応】\n・印刷する｜担当：係乙 [0:00:20]"
            doc = self.check(reply(), draft, decisions=flags({1: [0, 1]}))
            self.assertEqual(doc, self.before)
        draft = ("【決定事項】\n1. A が作り、B が見る [0:00:20]\n"
                 "【今後の対応】\n・A が作り、B が見る [0:00:20]")
        self.assertEqual(self.check(reply(), draft, decisions=flags({1: [0, 1]})), self.before)

    def test_english_and_multiple_citations(self):
        """@inv INV-PRE-GUARD 並べて書いた時刻の片方が決定と一致する行も残す。"""
        draft = ("DECISIONS\n1. Add another desk [0:00:20]\nTOPICS\n■ Logistics\n"
                 "- White boards [0:00:00, 0:00:20]\n- Please secure the forms [0:01:00]\n"
                 "- Keys are at reception [0:02:00]\n■ Coffee break\n- An unrelated purchase [0:03:00]")
        doc = self.check(reply(off=[3, 6]), draft, lang="en")
        self.assertIn("White boards", doc)
        self.assertNotIn("Coffee break", doc)
        self.assertIn("Please secure", doc)

    def test_english_notices(self):
        """@inv INV-PRE-GUARD 注記付きの余談と、期限のある英文の依頼を区別する。"""
        draft = ("TOPICS\n■ Preparation\n- Return the box by Friday [0:01:00]\n"
                 "- Owner: Desk team [0:02:00]\n- Please bring keys [0:03:00]\n"
                 "■ Sales\n- 30% of profit (to be confirmed) [0:04:00]\n"
                 "- The deadline expired long ago [0:05:00]")
        for n in (2, 3, 4):
            doc = self.check(reply(off=[n, 5]), draft + "\n■ Chairs\n- Two spare chairs [0:06:00]", lang="en")
            self.assertNotIn("Sales", doc)
            self.assertIn("Return the box", doc)
            self.assertIn("Owner:", doc)
            self.assertIn("Please bring keys", doc)

    def test_english_repeat(self):
        """@inv INV-PRE-REPEAT 英文の語順違いをまとめ、別の締切と条件は残す。"""
        draft = ("TOPICS\n■ Storage\n- First move the boxes upstairs [0:01:00] [0:02:00]\n"
                 "■ Additional points\n- Storage: Move the boxes upstairs first [0:02:00]\n"
                 "- Move the boxes upstairs first by Tuesday [0:01:00]\n"
                 "- Move the boxes upstairs first if dry [0:01:00]")
        doc = self.check(reply(repeat=[[4, 2], [5, 2, "by Tuesday"], [6, 2, "if dry"]]), draft, lang="en")
        self.assertNotIn("■ Additional points", doc)
        self.assertFalse(self.core)
        self.assertNotIn("Storage:", doc)
        self.assertIn("Tuesday", doc)
        self.assertIn("if dry", doc)

    def test_repeat(self):
        """@inv INV-PRE-REPEAT 同じ根拠の言い換えだけを除外。担当・数・期日・否定・条件・手順を残す。"""
        task = "・案内図を印刷する｜担当：制作班｜期限：5月2日 [0:01:00]"
        keep = ["案内図を印刷しない", "案内図を印刷する（担当：受付班）", "案内図を20枚印刷する",
                "案内図を5月3日までに印刷する", "晴れたら案内図を印刷する", "案内図を確認してから印刷する"]
        tail = "".join("\n・" + x + " [0:01:00]" for x in keep)
        draft = ("【今後の対応】\n" + task + "\n【議題ごとの要点】\n■補足\n・案内図の印刷 [0:01:00]"
                 + tail + "\n・案内図を印刷 [0:00:20]")
        pairs = [[n, 1] for n in (3, 4, 5, 6, 7, 10)] + [[8, 1, "晴れたら"], [9, 1, "確認してから"]]
        doc = self.check(reply(repeat=pairs), draft)
        self.assertEqual(len(self.changes["repeat"]), 4)
        self.assertEqual(doc.split("■補足\n")[1].split("\n\n")[0].splitlines(),
                         ["・" + keep[n] + " [0:01:00]" for n in (0, 1, 3)] + ["・案内図を印刷 [0:00:20]"])
        self.assertIn(task.replace(" [", "（補足：20枚）（補足：晴れたら）（補足：確認してから） ["), doc)

    def test_repeat_values(self):
        """@inv INV-PRE-REPEAT 同じ品目と枚数でも組み合わせが違えば残す。"""
        draft = ("【議題ごとの要点】\n■印刷\n・赤を2枚、白を3枚印刷 [0:01:00]\n■補足\n"
                 "・赤を3枚、白を2枚印刷 [0:01:00]\n・白を2枚、赤を3枚印刷 [0:01:00]")
        doc = self.check(reply(repeat=[[4, 2], [5, 2]]), draft)
        self.assertEqual(doc, self.before)

    def test_repeat_subject(self):
        """@inv INV-PRE-REPEAT 件名、語順、根拠時刻の一部。新しい件名、手順、期限は残す。"""
        draft = ("【議題ごとの要点】\n■備品の置き場\n"
                 "・まず使いやすいよう、倉庫に棚を置く [0:01:00]\n"
                 "・4人で分担して名簿を作る [0:02:00、0:03:00]\n■補足\n"
                 "・備品の置き場：使いやすいよう、まず倉庫に棚を置く [0:01:00]\n"
                 "・作業の体制：4人で分担して作る [0:03:00]\n"
                 "・西棟専用：4人で分担して作る [0:03:00]\n"
                 "・検品してから4人で分担して作る [0:03:00]\n"
                 "・4人で分担して金曜までに作る [0:03:00]")
        doc = self.check(reply(repeat=[[5, 2], [6, 3], [7, 3, "西棟専用"],
                                      [8, 3, "検品してから"], [9, 3, "金曜までに"]]), draft)
        self.assertEqual(self.changes["repeat"], draft.splitlines()[5:])
        for detail in ("西棟専用", "検品", "金曜"):
            self.assertIn(detail, doc)

    def test_repeat_names_and_stamps(self):
        """@inv INV-PRE-REPEAT 話者の番号は数量でなく名前。時刻の括弧の違い、月だけの言及、部屋の番号が付いた次回も照合する。"""
        draft = ("【今後の対応】\n・鉢の置き場を図に書く｜担当：話者2｜期限：未定 〔0:01:00〕\n"
                 "【保留事項】\n・見学の日程：5月11日または14日のうち、雨の日程に応じて調整 [0:02:00]\n"
                 "【議題ごとの要点】\n■補足\n・話者2が鉢の置き場を図に書く [0:01:00]\n"
                 "・話者3が鉢の置き場を図に書く [0:01:00]\n"
                 "・5月11日または14日の見学を、5月の雨の日程に応じて調整 [0:02:00]\n"
                 "・6月の雨の日程に応じて見学を調整 [0:02:00]\n6月4日（金）9:00～（要確認） [0:03:00]\n"
                 "【次回】\n6月4日（金）9:00～ 東棟2階 部屋5")
        self.check(reply(repeat=[[4, 1], [5, 1], [6, 2], [7, 2]]), draft)
        self.assertEqual(self.changes["repeat"], [draft.splitlines()[n] for n in (6, 8, 10)])

    def test_repeat_amount_with_sentence(self):
        """@inv INV-PRE-REPEAT 補足だけの金額は、何の金額か分かる文ごと移す。"""
        draft = ("【決定事項】\n1. 申込の締め切りを5月2日にする [0:01:00]\n【議題ごとの要点】\n■補足\n"
                 "・申込の締め切りを5月2日にする。会場費の約3万円を先に払う [0:01:00]")
        doc = self.check(reply(repeat=[[3, 1]]), draft)
        self.assertIn("5月2日にする（補足：会場費の約3万円を先に払う） [0:01:00]", doc)
        self.assertNotIn("■補足", doc)

    def test_answer_shape_is_fixed(self):
        """@inv INV-PRE-KEEP-ON-FAIL 補足の行ごとに答える形を Ollama に渡し、0 と壊れた組は使わない。"""
        doc = minutes.Document("ja")
        doc.add("【今後の対応】\n・鍵を返す [0:01:00]\n【議題ごとの要点】\n■補足\n・鍵の返却 [0:01:00]\n・棚の点検 [0:02:00]", tuple(range(6)))
        shape = minute_review._shape(minute_review._number(doc.draft(), VOICE))
        self.assertEqual(shape["properties"]["repeat"]["required"], ["3", "4"])
        sent = []
        with patch.object(ollama, "call", side_effect=lambda *a, **k: sent.append(a[2]) or {"response": "{}"}):
            ollama.generate(support.MODEL, "x", as_json=shape)
            ollama.generate(support.MODEL, "x", as_json=True)
        self.assertEqual([b["format"] for b in sent], [shape, "json"])
        self.check(reply(repeat={"3": dict(same=1, only=""), "4": dict(same=0, only=""), "x": 5}),
                   "【今後の対応】\n・鍵を返す [0:01:00]\n【議題ごとの要点】\n■補足\n・鍵の返却 [0:01:00]\n・棚の点検 [0:02:00]")
        self.assertEqual(self.changes["repeat"], ["・鍵の返却 [0:01:00]"])

    def test_repeat_action_fields(self):
        """@inv INV-PRE-REPEAT 比較先だけの担当番号や期限は数量と分け、期限違いは残す。"""
        draft = ("【今後の対応】\n・4人で分担して名簿を作る｜担当：話者2｜期限：5月4日 [0:01:00]\n"
                 "【議題ごとの要点】\n■補足\n・作業の体制：4人で分担して作る [0:01:00]\n"
                 "・4人で分担して作る｜期限：5月5日 [0:01:00]")
        doc = self.check(reply(repeat=[[3, 1], [4, 1]]), draft)
        self.assertNotIn("作業の体制", doc)
        self.assertIn("期限：5月5日", doc)

    def test_merge_copied_details(self):
        """@inv INV-PRE-REPEAT 原文にある担当と提出先を時刻の前に残し、言い換えの補足をまとめる。"""
        draft = """【今後の対応】
・空き箱や部品を各場所に出すこと｜担当：出席者｜期限：3/8 頃 [0:11:00]
・薬品の報告書を提出すること｜担当：出席者 [0:12:00]
・支援の件数（申請、展示など）の入力を行うこと｜担当：各室 [0:14:00]
【議題ごとの要点】
■記録
・委員に対し、記録について一筆もらうだけでなく冒頭で注意する。 [0:13:00]
・負担をかけないため、まずは社内の担当者がデータを仕込む [0:15:00]
■補足
・空き箱や部品を 3/8 頃までに各場所に出すこと（担当：係甲） [0:11:00]
・薬品の報告書を北棟へ提出すること [0:12:00]
・委員会の記録：一筆もらうだけでなく、冒頭で注意する [0:13:00]
・実績の入力（各室）：支援の件数を入力 [0:14:00]
・入力の手順：負担をかけないため、まず社内の担当者が仕込む [0:15:00]"""
        pairs = [["#8", "1", "担当：係甲"], [9, 2, "北棟へ提出すること"], [10, 5, ""],
                 [11, 3, ""], [12, 6, ""]]
        doc = self.check(reply(repeat=pairs), draft)
        self.assertIn("期限：3/8 頃（補足：担当 係甲） [0:11:00]", doc)
        self.assertIn("担当：出席者（補足：北棟へ） [0:12:00]", doc)
        self.assertNotIn("■補足", doc)
        self.assertEqual(len(self.changes["repeat"]), 5)
        self.assertNotIn("係甲", self.log)
        self.assertNotIn("北棟", self.log)

    def test_missing_detail_or_conflict(self):
        """@inv INV-PRE-REPEAT 引用の捏造・否定の違い・値の衝突・別の時刻では元の行を保つ。"""
        for item, detail, stamp in [
            ("袋を北棟に届ける", "南棟に", "0:01:00"),
            ("袋を北棟に届ける", "北棟に", "0:01:01"),
            ("袋を届けない", "届けない", "0:01:00"),
            ("袋を届けない", "", "0:01:00"),
        ]:
            draft = ("【今後の対応】\n・袋を届ける [0:01:00]\n【議題ごとの要点】\n■補足\n"
                     f"・{item} [{stamp}]")
            self.assertEqual(self.check(reply(repeat=[[3, 1, detail]]), draft), self.before)
        for left, right in [("20枚", "30枚"), ("3月8日", "3月9日"), ("担当：第一班", "担当：第二班")]:
            draft = (f"【今後の対応】\n・袋を届ける（{left}） [0:01:00]\n"
                     f"【議題ごとの要点】\n■補足\n・袋を届ける（{right}） [0:01:00]")
            self.assertEqual(self.check(reply(repeat=[[3, 1, right]]), draft), self.before)

    def test_restore_details(self):
        """@inv INV-PRE-REPEAT 引用に足りない値や括弧の中身を復元し、同じ情報は重ねない。"""
        for item, quote, note in [
            ("袋を届ける（担当：第二班）", "", "担当 第二班"),
            ("袋を届ける（担当：第二班）", "（担当：第二班）", "担当 第二班"),
            ("袋を3月8日に届ける", "", "3月8日"),
            ("袋を20枚届ける", "", "20枚"),
            ("袋を20枚北棟に届ける", "北棟に", "北棟に、20枚"),
            ("袋を閉じてから届ける", "閉じてから", "閉じてから"),
            ("袋を届ける（基金・保険など）", "", "基金・保険など"),
            ("袋を届ける。雨天は中止", "雨天は中止", "雨天は中止"),
        ]:
            draft = ("【今後の対応】\n・袋を届ける [0:01:00]\n【議題ごとの要点】\n■補足\n"
                     f"・{item} [0:01:00]")
            doc = self.check(reply(repeat=[[3, 1, quote]]), draft)
            self.assertNotIn("■補足", doc)
            self.assertIn(f"袋を届ける（補足：{note}） [0:01:00]", doc)

    def test_conflict_between_details(self):
        """@inv INV-PRE-REPEAT 先に補った値と違う値は残す。追記した根拠時刻で別件をまとめない。"""
        for left, right in [("担当：係甲", "担当：係乙"), ("5人", "6人"), ("3月8日", "3月9日")]:
            draft = ("【今後の対応】\n・一覧を配る｜担当：未定 [0:01:00]\n【議題ごとの要点】\n■補足\n"
                     f"・一覧の配布（{left}） [0:01:00] [0:02:00]\n・一覧の配布（{right}） [0:01:00]\n"
                     "・一覧を配る [0:02:00]")
            doc = self.check(reply(repeat=[[3, 1], [4, 1], [5, 1]]), draft)
            self.assertEqual(len(self.changes["repeat"]), 1)
            self.assertIn(f"■補足\n・一覧の配布（{right}） [0:01:00]\n・一覧を配る [0:02:00]", doc)

    def test_paraphrases(self):
        """@inv INV-PRE-REPEAT 語順や繰り返しの数で断らず、担当・期限も含めて照合する。"""
        for extra, target, quote in [
            ("委員会の記録の入力（各室）：支援の件数を入力",
             "支援の件数（申請、展示など）の入力を行うこと｜担当：各室", ""),
            ("方針の検討（出席者）：まとめの方向を含め来月までに検討",
             "方針について、まとめの方向を含め検討すること｜担当：出席者｜期限：来月", ""),
            ("今年度内に最低 20 社の訪問を再開する", "止まっていた訪問を再開し、今年度内に最低 20 社訪問する", ""),
            ("指標：小出しにできない場合は向かないため、それを踏まえて検討し、必要なら追加する",
             "指標への追加は、小出しにできない場合は向かないため、それを踏まえて年明けに検討する", ""),
            ("AまたはBの日程を、Cの日程に応じて調整する", "日程：AまたはBのうち、Cの日程に応じて調整する", ""),
            ("12月末までに5人で集計する", "5人で集計する｜期限：12月末", ""),
            ("白を3枚、赤を2枚印刷", "赤を2枚、白を3枚印刷", ""),
            ("印刷しない。配布もしない", "印刷・配布は中止", ""),
            ("調査について今分かっている分で確定させる", "調査を今分かっている分で確定させる", "今分かっている分で確定させる"),
        ]:
            draft = (f"【今後の対応】\n・{target} [0:01:00]\n【議題ごとの要点】\n■補足\n"
                     f"・{extra} [0:01:00]")
            doc = self.check(reply(repeat=[[3, 1, quote]]), draft)
            self.assertNotIn("補足", doc)
            self.assertIn(f"・{target} [0:01:00]", doc)

    def test_merge_unique_conditions(self):
        """@inv INV-PRE-REPEAT 補足だけの条件・手順・数値と追加の根拠時刻を失わない。"""
        draft = ("【今後の対応】\n・荷物を運ぶ [0:01:00]\n・用紙を配る [0:02:00]\n"
                 "【議題ごとの要点】\n■補足\n・荷物を雨天の場合は台車で運ぶ [0:01:00] [0:01:20]\n"
                 "・用紙を20枚配る [0:02:00]")
        doc = self.check(reply(repeat=[[4, 1, "雨天の場合は台車で"], [5, 2, "20枚"]]), draft)
        self.assertIn("荷物を運ぶ（補足：雨天の場合は台車で） [0:01:00] [0:01:20]", doc)
        self.assertIn("用紙を配る（補足：20枚） [0:02:00]", doc)
        self.assertNotIn("■補足", doc)
        draft = ("ACTION ITEMS\n- Deliver the boxes [0:01:00]\nTOPICS\n■ Additional points\n"
                 "- Deliver the boxes to the east wing [0:01:00]")
        doc = self.check(reply(repeat=[[3, 1, "to the east wing"]]), draft, lang="en")
        self.assertIn("Deliver the boxes (additional detail: to the east wing) [0:01:00]", doc)

    def test_next_and_discussion_order(self):
        """@inv INV-PRE-REPEAT 同じ次回日時だけをまとめ、場所・日時の違いを残す。補足は最後。"""
        draft = ("【決定事項】\n1. 札を読む [0:00:00]\n【議題ごとの要点】\n■補足\n"
                 "・3月4日（金）9:00～ [1:48:26]\n・3月4日（金）9:00 北棟 [1:48:26]\n"
                 "・3月4日（金）9:30～ [1:48:26]\n・3月5日（土）9:00～ [1:48:26]\n"
                 "【次回】\n3/4（金）9:00から [1:48:26]")
        doc = self.check(reply(), draft, decisions=flags({}))
        self.assertEqual(self.changes["repeat"], ["・3月4日（金）9:00～ [1:48:26]"])
        for item in ("北棟", "9:30", "3月5日", "3/4"):
            self.assertIn(item, doc)

    def test_generic_words(self):
        """@inv INV-PRE-GUARD 一般語では保護せず、見出し全体の指定では時刻と依頼を優先する。"""
        draft = DRAFT.replace("図面を預かれば", "利用可能な図面を預かれば").replace(
            "日用品の売れ行きが落ちた", "通販でも利用可能") + "\n・別件の案内図 [0:03:30]"
        doc = self.check(reply(off=[14, 15]), draft)
        self.assertNotIn("通販", doc)
        self.assertIn("別件の案内図", doc)
        self.assertNotIn("■別の話", self.check(reply(off=[13]), draft))
        for guard in ("作業を頼む [0:04:00]", "事務用品 [0:01:00]"):
            doc = self.check(reply(off=[13]), draft + "\n・" + guard)
            self.assertIn(guard, doc)
            self.assertIn("別件の案内図", doc)

    def test_handoff_and_conclusion(self):
        """@inv INV-PRE-MOVE-NOT-DROP 渡し方は同時刻の作業に集約。「途中の案」とは書かず、結論を決定に残す。"""
        draft = ("【決定事項】\n1. 端末で記録を焼く [0:00:00]\n2. 5人で作る [0:00:20]\n"
                 "3. 制作班と受付班の分担を採用 [0:01:00]\n【今後の対応】\n"
                 "・端末で記録を焼いて渡す [0:00:00]")
        doc = self.check(reply(), draft, decisions=flags({1: [0, 1], 2: [0, 1], 3: [1, 0]}))
        self.assertEqual(doc.count("端末で記録を焼く"), 0)
        self.assertIn("端末で記録を焼いて渡す", doc)
        self.assertIn("1. 5人で作る [0:00:20]\n2. 制作班と受付班の分担を採用", doc)
        self.assertNotIn("途中の案", doc)

    def test_paths(self):
        """@inv INV-PRE-GUARD 短い録音にも適用。引き受け・確認の指示と、資料が見直しに渡らないこと。"""
        for lang, heads in minutes.HEADINGS.items():
            for pages in (None, ["別紙だけの文字"]):
                core = heads[1] + "\n1. 説明 [0:00:00]"
                topics = heads[4] + "\n■受付\n・話 [0:00:00]"
                answers = ["なし", "要点", core, topics] if pages else [core + "\n" + topics]
                with patch.object(ollama, "generate", side_effect=[(a, "stop") for a in answers] +
                                  [flags({1: [0, 1]})]) as ask:
                    text = reports.generate(VOICE, dict(model=support.MODEL), lambda *_: None, lang, pages)
                self.assertEqual(len(ask.call_args_list), len(answers) + 1)
                questions = [call.args[1] for call in ask.call_args_list]
                for q in questions[1:3] if pages else questions[:1]:
                    self.assertIn(minutes.TASKS[lang], q)
                    self.assertIn(minutes.PRIVATE[lang], q)
                if pages:
                    for term in (("頼みごと", "金額", "件数", "「しない」方針") if lang == "ja" else
                                 ("minor requests", "amounts", "counts", "decisions not to act")):
                        self.assertIn(term, questions[1])
                    self.assertNotIn(minutes.ACTION_RULE[lang], questions[1])
                self.assertIn(minutes.ACTION_RULE[lang], questions[2 if pages else 0])
                self.assertTrue(ask.call_args.kwargs["as_json"])
                self.assertNotIn("別紙だけの文字", questions[-1])
                self.assertIn(heads[1] + "\n1. 説明 [0:00:00]", text)

    def test_other_paths(self):
        """@inv INV-PRE-OTHERS-SAME 資料ありでも標準以外の抜き出し・仕上げの依頼と結果は同じ。"""
        for lang, words in reports.LANGUAGES.items():
            for kind in ("minutes", "summary", "meeting", "report", "actions", "custom-" + "a" * 16):
                template = words["defaults"].get(kind, "Custom") + ("!" if kind == "minutes" else "")
                config = dict(kind=kind, model=support.MODEL, template=template, name="架空")
                with patch.object(ollama, "generate", side_effect=[("", "stop"), ("notes", "stop"),
                                                                  ("result", "stop")]) as ask:
                    out = reports.generate(VOICE, config, lambda *_: None, lang, ["資料"])
                self.assertEqual(out, "result\n")
                pair, extract, finish = ask.call_args_list
                frame = "\n【資料】\n資料\n【発言】\n" if lang == "ja" else "\n[Reference]\n資料\n[Transcript]\n"
                self.assertEqual(pair.args[1], reports.report_pairs.INSTRUCTIONS[lang] + frame + VOICE)
                prompt = words["extract"].replace("{prompt}", template)
                guide = reports.report_materials.GUIDE[lang].format("資料", extract=prompt)
                self.assertEqual(extract.args[1], words["question"].format(body=VOICE, prompt=guide))
                self.assertEqual(finish.args[1], words["question"].format(body="notes", prompt=template))
                for call in (extract, finish):
                    self.assertEqual(call.kwargs["system"], words["system"])
