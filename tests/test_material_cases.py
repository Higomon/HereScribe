"""架空の認識結果で、校正への提示と、校正案の採否を分けて検査する。"""

import unittest

from . import support  # noqa: F401
from material_correction import Guide
from materials import Term


# 種類、資料の表記、発話の型、3 つの聞き取り。1 つだけなら全員一致。
FIX = [
    ("組織名", "ヒラノキコウ", "納入元は{}です。", "ヒヤノキコウ", "ヒアノキコー", "ピアノ気候"),
    ("組織名", "アサヒガワITM", "担当は{}です。", "マグガワ ITM", "サヒガ IDM", "アヒガワアイテイエム"),
    ("組織名", "ハルナギKMS", "{}に発注します。", "ハナギKMS", "ハルナキKNS", "春なぎケーエムエス"),
    ("組織名", "ユキハラ機構", "契約先は{}です。", "雪原気候", "ユキハラ紀行", "ユキバラ機構"),
    ("組織名", "ホシノワ商会", "{}から届きます。", "星の話紹介", "星の輪紹介", "ホシノア商会"),
    ("組織名", "水晶機構", "協力は{}です。", "水晶気候"),
    ("制度・事業名", "課長ヒア", "来週の{}を予定します。", "課長編", "課長のヒヤ", "課長ヘン"),
    ("制度・事業名", "部長ヒア", "{}は延期です。", "部長ヘア", "部長の部屋", "部長日や"),
    ("制度・事業名", "星砂回収事業", "今年の{}です。", "星砂改修事業", "星砂改修作業", "星図な回収事業"),
    ("制度・事業名", "木星観測会", "金曜日の{}です。", "木製観測会", "木製観測", "木星観測かい"),
    ("専門用語", "コウレン", "{}の資料です。", "高齢", "コウレイ", "恒例"),
    ("組織名", "ニジレン", "{}に頼みました。", "二次練", "ニジレ", "二次連"),
    ("専門用語", "カゼケン", "略称は{}です。", "カセケン", "風券", "課税権"),
    ("専門用語", "ソラキョウ", "{}へ連絡します。", "空今日", "ソラ教", "ソラキョー"),
    ("人名", "ミズノワ", "受賞者は{}さんです。", "ミズノア", "水のは", "ミスノワ"),
    ("人名", "ツキホネ", "{}さんにお願いします。", "ツキホ", "月骨", "ツキホメ"),
    ("人名", "フワリネ", "次は{}氏です。", "ふわりね", "別の方", "不明"),
    ("人名", "ホシヅキ", "担当は{}課長です。", "ホシズキ", "星好き", "ほしづき"),
    ("人名", "カナユラ", "{}さんの意見です。", "カナユダ", "かなゆら", "金由来"),
    ("施設名", "木漏れ日荘", "会場は{}です。", "こもれびそう", "木漏れ日壮", "木漏れ日層"),
    ("施設名", "月粒テラス", "明日{}に集合です。", "月粒照らす", "月ぶテラス", "月粒テラズ"),
    ("施設名", "虹砂ホール", "入口は{}側です。", "虹砂オール", "虹砂ホル", "二次砂ホール"),
    ("専門用語", "微粒子凝集", "{}の実験です。", "微粒子業種", "微粒子ぎょうしゅう", "微粒子吸収"),
    ("専門用語", "音響測位", "{}を使います。", "音響即位", "音響測定", "音響そくい"),
]
SWAP = [
    ("人名", "平田", "次は{}さんです。", "白田"),
    ("人名", "ミズノワ", "{}さんからです。", "ミズノア"),
    ("人名", "カナユラ", "{}氏に頼みます。", "カナユリ"),
    ("人名", "フワリネ", "受賞者は{}さんです。", "フワリミ"),
    ("人名", "ツキホネ", "{}課長です。", "ツキホノ"),
    ("人名", "ホシヅキ", "担当は{}です。", "ホシユキ"),
    ("組織名", "ユキハラ機構", "{}の事業です。", "ユキバラ機構"),
    ("組織名", "ホシノワ商会", "{}から届きます。", "ホシノバ商会"),
    ("組織名", "アサヒガワITM", "{}に発注します。", "アサヒガワIDM"),
    ("施設名", "虹砂ホール", "集合は{}です。", "白砂ホール"),
    ("組織名", "水晶機構", "納入先は{}です。", "彗星機構"),
    ("施設名", "月粒テラス", "会場は{}です。", "星粒テラス"),
]
STRETCH = [
    ("専門用語", "備品・消耗品管理状況報告書", "次は{}です。", "備品の報告書"),
    ("組織名", "虹色観測連絡会", "{}に聞きます。", "虹色の会"),
    ("組織名", "ユキハラ機構", "{}に頼みます。", "ユキハラ"),
    ("組織名", "アサヒガワITM", "{}です。", "ITM"),
    ("施設名", "星砂文化交流ホール", "{}の前です。", "星砂ホール"),
    ("制度・事業名", "星砂回収事業", "{}は継続です。", "星砂事業"),
    ("制度・事業名", "観測課長ヒアリング", "来週の{}です。", "課長ヒア"),
    ("専門用語", "微粒子凝集試験", "次に{}です。", "微粒子凝集"),
    ("専門用語", "音響測位システム", "{}を使います。", "音響測位"),
    ("組織名", "北部星砂連合会", "{}の話です。", "北部星砂連合"),
    ("施設名", "木漏れ日荘別館", "会場は{}です。", "木漏れ日荘"),
    ("制度・事業名", "青粒運搬支援制度", "本日は{}の件です。", "青粒運搬制度"),
]


def example(case):
    kind, spelling, template, *heard = case
    if len(heard) == 1:
        heard *= 3
    cands = {key: template.format(value) for key, value in zip(("wl", "qa", "pk"), heard)}
    return Term(spelling, kind), cands, template.format(spelling)


def vocabulary():
    """同じ資料に短い言い方と正式名があり、余分な語も多数ある状態。"""
    words = list(dict.fromkeys(example(case)[0] for case in FIX + SWAP + STRETCH))
    for a in "風水空花星夜朝昼":
        for b in "町谷川野沢空山岸畑森":
            words.extend([Term(a+b+"流通部", "組織名"), Term(a+b+"収集制度", "制度・事業名")])
    return words


class Examples(unittest.TestCase):
    def setUp(self):
        self.guide = Guide(vocabulary(), None, "ja")

    def test_fix(self):
        """@inv INV-FIX-KEPT 崩れた語を提示し、裏付けのある校正を残す。"""
        for case in FIX:
            term, heard, proposal = example(case)
            with self.subTest(term=term):
                self.assertIn(term.text, self.guide.hint(heard))
                text, marks = self.guide.check(proposal, heard)
                self.assertEqual(text, proposal)
                self.assertEqual(marks[0]["term"], term.text)

    def test_swap(self):
        """@inv INV-NO-SWAP 全員が同じ別名を聞いた位置に資料の名前を入れない。"""
        for case in SWAP:
            term, heard, proposal = example(case)
            with self.subTest(term=term):
                self.assertEqual(self.guide.check(proposal, heard), (heard["wl"], []))

    def test_stretch(self):
        """@inv INV-NO-STRETCH 短い言い方は正式名に延ばさない。"""
        for case in STRETCH:
            term, heard, proposal = example(case)
            with self.subTest(term=term):
                self.assertEqual(self.guide.check(proposal, heard), (heard["wl"], []))

    def test_shorter_spoken_form_beats_official_name(self):
        """@inv INV-NO-STRETCH 近くにある別の単語を拾って長い正式名を勧めない。"""
        heard = dict(wl="微粒子業種の実験です。", qa="微粒子ぎょうしゅうの実験です。")
        hint = self.guide.hint(heard)
        self.assertIn("微粒子凝集", hint)
        self.assertNotIn("微粒子凝集試験", hint)

    def test_local_agreement_despite_different_sentences(self):
        """@inv INV-NO-SWAP 周囲の表現が揺れても人名の一致を守る。"""
        heard = dict(wl="次はミズノアさんです", qa="次に、ミズノアさんです。", pk="つぎはミズノアさんです")
        self.assertEqual(self.guide.check("次はミズノワさんです。", heard), ("次はミズノアさんです。", []))

    def test_damaged_prefix_and_unfamiliar_initials_in_one_candidate(self):
        """@inv INV-FIX-KEPT 1 つだけに残った不完全な英字の読みも使える。"""
        heard = dict(wl="サヒガ IDMです。", qa="不明です。", pk="別の件です。")
        self.assertIn("アサヒガワITM", self.guide.hint(heard))
        text, marks = self.guide.check("アサヒガワITMです。", heard)
        self.assertEqual(text, "アサヒガワITMです。")
        self.assertEqual(marks[0]["before"], "サヒガ IDM")

    def test_ordinary_words_can_still_be_misheard(self):
        heard = dict.fromkeys(("wl", "qa", "pk"), "納入元はピアノ気候です。")
        self.assertIn("ヒラノキコウ", self.guide.hint(heard))
        proposal = "納入元はヒラノキコウです。"
        self.assertEqual(self.guide.check(proposal, heard)[0], proposal)


class Followup(unittest.TestCase):
    def test_both_when_rest_of_long_name_is_heard(self):
        """@inv INV-FIX-KEPT 姓とは別に、残りの読みも合う事務所名を提示する。"""
        short = Term("鮫川", "人名")
        long = Term("内村・鮫川法律事務所", "組織名")
        guide = Guide([short, long], None, "ja")
        heard = dict(wl="内村鮫川法律事務処です", qa="うちむら鮫川法律事務所です", pk="内浦鮫川法律事務所です")
        hint = guide.hint(heard)
        self.assertIn("鮫川、", hint)
        self.assertIn(long.text, hint)
        spoken = dict(wl="鮫川さんです", qa="鮫川さんです。")
        self.assertNotIn(long.text, guide.hint(spoken))
        self.assertEqual(guide.check(long.text+"さんです。", spoken), ("鮫川さんです。", []))

    def test_frequent_title_but_not_when_both_exist(self):
        """@inv INV-FIX-KEPT 同じ一音違いでも資料にある別の会議名は保つ。"""
        from materials import Document, Section, extract
        from unittest.mock import patch
        import ollama

        heard = dict.fromkeys(("wl", "qa", "pk"), "次は市長会議です。")
        for content, expected in [("室長会議", "市長会議"), ("室長会議、室長会議", "室長会議"),
                                  ("室長会議、室長会議、市長会議", "市長会議")]:
            doc = Document("demo.pdf", [Section(1, content)])
            with patch.object(ollama, "ensure_local"), patch.object(
                ollama, "generate", return_value=("制度・事業名|室長会議", "stop")
            ):
                words = extract(doc, "m")
            guide = Guide(words, None, "ja")
            text, marks = guide.check("次は室長会議です。", heard)
            self.assertEqual(text, "次は" + expected + "です。")
            self.assertEqual(bool(marks), expected == "室長会議")

    def test_common_name_stays_protected(self):
        """@inv INV-NO-SWAP 資料中の出現回数だけで一致した別の名前を覆さない。"""
        for case in SWAP:
            term, cands, result = example(case)
            guide = Guide([Term(term.text, term.kind, 20)], None, "ja")
            self.assertEqual(guide.check(result, cands), (cands["wl"], []))

    def test_initials_from_phonetic_transcription(self):
        """@inv INV-FIX-KEPT 英字の当て字は許し、実際に書かれた別の略称は守る。"""
        guide = Guide([Term("KSTI", "組織名")], None, "ja")
        for spelling in ("ケース手愛", "ケイエスティ"):
            heard = dict.fromkeys(("wl", "qa", "pk"), spelling + "の会です。")
            self.assertIn("KSTI", guide.hint(heard))
            text, marks = guide.check("KSTIの会です。", heard)
            self.assertEqual(text, "KSTIの会です。")
            self.assertEqual(marks[0]["before"], spelling)
        for spelling in ("KST", "KSTP", "ケーエスピーエフ", "ケーエス"):
            old = spelling + "の会です。"
            self.assertEqual(guide.check("KSTIの会です。", dict(wl=old)), (old, []))

    def test_split_endings(self):
        """@inv INV-FIX-KEPT 行事名の後半だけが崩れているときは前半を照合する。"""
        for term, first, second in [("仕事納め", "仕事納会", "仕事の会"),
                                    ("仕事始め", "仕事開始", "仕事会議")]:
            guide = Guide([Term(term, "制度・事業名")], None, "ja")
            heard = dict(wl=first+"です。", qa=second+"です。", pk=first+"です。")
            self.assertIn(term, guide.hint(heard))
            text, marks = guide.check(term+"です。", heard)
            self.assertEqual(text, term+"です。")
            self.assertEqual(marks[0]["before"], first)
            same = dict.fromkeys(heard, first+"です。")
            self.assertEqual(guide.check(term+"です。", same), (first+"です。", []))

    def test_restore_whole_tokens(self):
        """@inv INV-NO-STRETCH 拒否した語の中や前後の同音を欠かさず候補から戻す。"""
        for registered, heard, proposed in [
            ("仕事始", "仕事開始", "仕事始め"),
            ("仕事始め", "仕事開始", "仕事始め"),
            ("虹雲長官賞", "虹雲庁長官賞", "虹雲長官賞"),
            ("虹雲庁長官賞", "虹雲庁長官賞", "虹雲庁長官賞"),
        ]:
            guide = Guide([Term(registered, "専門用語")], None, "ja")
            old = "つぎは" + heard + "です"
            actual = guide.check("次は" + proposed + "です。", dict(wl=old, qa=old))
            self.assertEqual(actual, ("次は" + heard + "です。", []))

    def test_adjacent_rejections_come_from_one_candidate(self):
        """@inv INV-NO-SWAP 隣り合う二つの語を復元するときに文字をつなぎ合わせない。"""
        guide = Guide([Term("キラノワ", "人名"), Term("計画書", "専門用語")], None, "ja")
        heard = dict(wl="アオソラ報告書です。", qa="アオソラ申請書です。", pk="ユキナミ申請書です。")
        text, marks = guide.check("キラノワ計画書です。", heard)
        self.assertIn(text, heard.values())
        self.assertFalse(marks)

    def test_rejected_extension_does_not_remove_agreed_context(self):
        """@inv INV-NO-STRETCH 引き伸ばした語の直前で消えた発話を候補から一緒に戻す。"""
        guide = Guide([Term("紙芝居課長レク", "制度・事業名")], None, "ja")
        heard = dict.fromkeys(("wl", "qa", "pk"), "来年は紙芝居課長です。")
        self.assertEqual(guide.check("紙芝居課長レクです。", heard), (heard["wl"], []))
