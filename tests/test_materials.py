"""合成資料と架空の認識候補。実際の資料・モデルは使わない。"""

from hashlib import sha256
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
import zipfile

from . import support
import asr
import materials as m
import ollama
from ollama import generate
import terms


class Documents(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.folder = Path(tmp.name)
        support.start(self, m.system, free_memory=lambda: 2**30)

    def office(self, name, files):
        path = self.folder / name
        with zipfile.ZipFile(path, "w", zipfile.ZIP_DEFLATED) as archive:
            for key, value in files.items():
                archive.writestr(key, value)
        return path

    def fails(self, path, reason):
        with self.assertRaises(m.MaterialError) as caught:
            m.read(path)
        self.assertIn(path.name, str(caught.exception))
        self.assertIn(reason, caught.exception.reason)

    def test_word_runs_page_break_and_table(self):
        """@inv INV-READ-FORMATS Word の文字と改ページを保つ。"""
        path = self.office("sample.DOCX", {"word/document.xml": """
            <w:document xmlns:w="urn:w"><w:body><w:p>
            <w:r><w:t>星砂</w:t></w:r><w:r><w:t>回収事業</w:t><w:br w:type="page"/></w:r>
            </w:p><w:tbl><w:tr><w:tc><w:p><w:r><w:t>表の中</w:t></w:r></w:p></w:tc></w:tr></w:tbl>
            </w:body></w:document>"""})
        self.assertEqual(m.read(path).sections, [m.Section(1, "星砂回収事業"), m.Section(2, "表の中")])

    def test_slides_in_display_order(self):
        """@inv INV-READ-FORMATS PowerPoint の表示順に読む。"""
        path = self.office("sample.pptx", {
            "ppt/presentation.xml": """<presentation xmlns:r="urn:r"><sldIdLst>
                <sldId id="45" r:id="b"/><sldId id="56" r:id="a"/></sldIdLst></presentation>""",
            "ppt/_rels/presentation.xml.rels": """<Relationships>
                <Relationship Id="a" Target="slides/slide1.xml"/>
                <Relationship Id="b" Target="/ppt/slides/slide9.xml"/></Relationships>""",
            "ppt/slides/slide1.xml": "<sld><p><t>後</t></p></sld>",
            "ppt/slides/slide9.xml": '<sld xmlns:a="urn:a"><a:p><a:t>最</a:t><a:t>初</a:t></a:p></sld>',
        })
        self.assertEqual(m.read(path).sections, [m.Section(1, "最初"), m.Section(2, "後")])

    def workbook(self, cells):
        return self.office("sample.xlsx", {
            "xl/workbook.xml": """<workbook xmlns:r="urn:r"><sheets><sheet r:id="b" name="表紙"/>
                <sheet r:id="a" name="名簿"/></sheets></workbook>""",
            "xl/_rels/workbook.xml.rels": """<Relationships>
                <Relationship Id="a" Target="worksheets/sheet1.xml"/>
                <Relationship Id="b" Target="worksheets/sheet2.xml"/></Relationships>""",
            "xl/sharedStrings.xml": """<sst><si><r><t>水晶</t></r><r><t>機構</t></r>
                <rPh><t>ルビ</t></rPh></si></sst>""",
            "xl/worksheets/sheet1.xml": f"<worksheet><sheetData><row>{cells}</row></sheetData></worksheet>",
            "xl/worksheets/sheet2.xml": "<worksheet><sheetData/></worksheet>",
        })

    def test_sheet_order_shared_and_inline_strings_and_cached_formula(self):
        """@inv INV-READ-FORMATS Excel のシートとセルの文字を読む。"""
        path = self.workbook('<c t="s"><v>0</v></c><c t="inlineStr"><is><t>所属</t></is></c>'
                             '<c><f>1+1</f><v>2</v></c>')
        self.assertEqual(m.read(path).sections,
                         [m.Section(1, "", "表紙"), m.Section(2, "水晶機構\t所属\t2", "名簿")])

    def test_wrong_extension_corruption_and_encryption(self):
        """@inv INV-BROKEN-MATERIAL 壊れた資料の名前と理由を返す。"""
        self.fails(self.office("bad.xlsx", {"word/document.xml": "<document/>"}), "拡張子")
        self.fails(self.office("bad.pdf", {"word/document.xml": "<document/>"}), "拡張子")
        self.fails(self.office("bad.docx", {"word/document.xml": "<document>"}), "壊れ")
        self.fails(self.workbook('<c t="s"><v>4</v></c>'), "壊れ")
        for name, data, reason in (
            ("plain.txt", b"text", "拡張子"), ("bad.xlsx", b"%PDF-1.7", "拡張子"),
            ("bad.pdf", b"%PDF-1.7\n", "壊れ"), ("bad.docx", b"PK", "壊れ"),
            ("encrypted.pptx", bytes.fromhex("d0cf11e0a1b11ae1"), "暗号化"),
        ):
            path = self.folder / name
            path.write_bytes(data)
            self.fails(path, reason)

    def test_collect_continues_after_bad_file(self):
        bad = self.office("bad.docx", {"word/document.xml": "?"})
        good = self.workbook('<c t="s"><v>0</v></c>')
        with patch.object(ollama, "ensure_local"), patch.object(
            ollama, "generate", return_value=("組織名|水晶機構", "stop")
        ):
            words, failures = m.collect([bad, good], "m")
        self.assertEqual(words, [m.Term("水晶機構", "組織名")])
        self.assertEqual(failures, [dict(name="bad.docx", reason=m.BROKEN)])

    def test_bomb_rejected_before_inflating(self):
        """@inv INV-ZIP-BOMB 高圧縮の資料を展開前に断る。"""
        path = self.office("bomb.docx", {"word/document.xml": "x" * 500000})
        with patch.object(zipfile.ZipFile, "read") as read:
            self.fails(path, "圧縮")
            read.assert_not_called()

    def test_memory_budget_and_entities(self):
        """@inv INV-ZIP-BOMB 機械の空きより展開量の大きいものを断る。"""
        path = self.office("doc.docx", {"word/document.xml": "<document><body/></document>"})
        with patch.object(m.system, "free_memory", return_value=512):
            self.fails(path, "メモリ")
        xml = '<!DOCTYPE document [<!ENTITY t "word">]><document><body><t>&t;</t></body></document>'
        self.fails(self.office("doc.docx", {"word/document.xml": xml}), "壊れ")

    def pdf(self, password=None, padding=0):
        from pypdf import PdfWriter
        from pypdf.generic import DecodedStreamObject, DictionaryObject, NameObject

        path = self.folder / "demo.pdf"
        writer = PdfWriter()
        font = DictionaryObject({NameObject("/Type"): NameObject("/Font"),
                                 NameObject("/Subtype"): NameObject("/Type1"),
                                 NameObject("/BaseFont"): NameObject("/Helvetica")})
        page = writer.add_blank_page(200, 200)
        page[NameObject("/Resources")] = DictionaryObject({
            NameObject("/Font"): DictionaryObject({NameObject("/F1"): font})})
        contents = DecodedStreamObject()
        contents.set_data(b" " * padding + b"BT /F1 12 Tf (Demo) Tj ET")
        page[NameObject("/Contents")] = writer._add_object(contents.flate_encode())
        writer.add_blank_page(200, 200)
        if password:
            writer.encrypt(password)
        writer.write(path)
        return path

    def test_pdf_text_and_blank_page(self):
        """@inv INV-READ-FORMATS PDF のページ順と文字を保つ。
        @inv INV-EMPTY-PAGE 文字のないページの番号を返す。"""
        doc = m.read(self.pdf())
        self.assertEqual(doc.sections, [m.Section(1, "Demo"), m.Section(2, "")])
        self.assertEqual(doc.blank_pages, [2])

    def test_pdf_recovers_wrong_xref_offset(self):
        """@inv INV-READ-FORMATS 相互参照表を指す位置が少しずれても本文を読める。"""
        path = self.pdf()
        head, tail = path.read_bytes().rsplit(b"startxref\n", 1)
        offset, rest = tail.split(b"\n", 1)
        path.write_bytes(head + b"startxref\n" + str(int(offset) + 1).encode() + b"\n" + rest)
        with self.assertLogs("pypdf", level="WARNING"):
            doc = m.read(path)
        self.assertEqual(doc.sections, [m.Section(1, "Demo"), m.Section(2, "")])
        self.assertEqual(doc.blank_pages, [2])

    def test_pdf_encrypted_or_over_budget(self):
        """@inv INV-BROKEN-MATERIAL 暗号化と過大な展開を区別する。"""
        self.fails(self.pdf(password="sample"), "暗号化")
        with patch.object(m.system, "free_memory", return_value=320000):
            self.fails(self.pdf(padding=100000), "展開")


class Extraction(unittest.TestCase):
    def setUp(self):
        self.doc = m.Document("demo.docx", [m.Section(1, "水晶機構")])
        self.local = self.enterContext(patch.object(ollama, "ensure_local"))

    def test_grounded_typed_deduplicated(self):
        """@inv INV-LITERAL-TERMS 資料内で照合し、見本や一般語を落とす。"""
        self.doc.sections = [m.Section(1, "ミズ　ノ ワ 水晶機構 木漏れ日荘 星砂回収事業 ＡＢＣ法 "
                                    "出席者 資料 事務局 ○○花子 ２０２６ 記入例：キラノワ\t雲"),
                             m.Section(2, "海\t川")]
        answer = """人名|ミズノワ
組織名|水晶 機構
施設名｜木漏れ日荘
制度・事業名:星砂回収事業
専門用語|ABC法
専門用語|ミズノワ
専門用語|出席者
専門用語|資料
組織名|事務局
人名|○○花子
人名|キラノワ
専門用語|2026
専門用語|雲海
専門用語|海川
施設名|存在しない名前
別分類|星砂"""
        with patch.object(ollama, "generate", return_value=(answer, "stop")) as ask:
            found = m.extract(self.doc, "m")
        self.local.assert_called_once_with("m")
        self.assertFalse(ask.call_args.kwargs.get("as_json"))
        self.assertEqual(found, [m.Term(t, k) for t, k in zip(
            ["ミズノワ", "水晶機構", "木漏れ日荘", "星砂回収事業", "ABC法"], m.KINDS)])

    def test_long_text_checks_each_window_and_overlap(self):
        self.doc.sections = [m.Section(1, "あ" * 1022 + "水晶機構" + "い" * 1200 + "木漏れ日荘")]
        with patch.dict(m.config.values, num_ctx=8192), patch.object(ollama, "generate", side_effect=[
            ("施設名|木漏れ日荘", "stop"), ("組織名|水晶機構", "stop"), ("なし", "stop")
        ]) as ask:
            self.assertEqual(m.extract(self.doc, "m"), [m.Term("水晶機構", "組織名")])
        self.assertEqual(ask.call_count, 3)
        self.assertIn("木漏れ日荘", ask.call_args.args[1])

    def test_rare_names_and_short_forms_on_separate_passes(self):
        """@inv INV-LITERAL-TERMS 一度だけの名前と略称を、資料にある形で別々に採る。"""
        self.doc.sections = [m.Section(1, "受賞者：トワリネ　勤務先：ヒラノキコウ" + "あ" * 4000
                                       + "課長ヒア　虹色観測連絡会（略称：ニジレン）")]
        with patch.dict(m.config.values, num_ctx=32768), patch.object(ollama, "generate", side_effect=[
            ("人名|トワリネ\n組織名|ヒラノキコウ", "stop"),
            ("専門用語|課長ヒア\n組織名|虹色観測連絡会\n組織名|ニジレン\n組織名|虹連", "stop"),
        ]) as ask:
            words = m.extract(self.doc, "m")
        self.assertEqual(ask.call_count, 2)
        for call in ask.call_args_list:
            self.assertLessEqual(len(call.args[1].removeprefix(m.PROMPT)), 4000)
        self.assertEqual([w.text for w in words], [
            "トワリネ", "ヒラノキコウ", "課長ヒア", "虹色観測連絡会", "ニジレン"])

    def test_failure_names_document_and_does_not_use_remote(self):
        with patch.object(ollama, "generate", return_value=("", "length")) as ask:
            self.local.side_effect = ollama.OllamaError("外部")
            with self.assertRaisesRegex(m.MaterialError, "demo.docx.*外部"):
                m.extract(self.doc, "m")
            ask.assert_not_called()
            self.local.side_effect = None
            with self.assertRaisesRegex(m.MaterialError, "demo.docx.*途中"):
                m.extract(self.doc, "m")


PERSON = m.Term("ミズノワ", "人名")
ORG = m.Term("水晶機構", "組織名")
REPORT = m.Term("備品・消耗品管理状況報告書", "専門用語")
PROJECT = m.Term("星砂回収事業", "制度・事業名")
WORDS = [PERSON, ORG, REPORT, PROJECT]


class Correction(unittest.TestCase):
    def setUp(self):
        self.local = self.enterContext(patch.object(ollama, "ensure_local"))
        self.ask = self.enterContext(patch.object(ollama, "generate"))

    def correct(self, cands, answer, words=WORDS, glossary=None, model="m", language="ja"):
        if isinstance(cands, str):
            cands = dict(wl=cands)
        data = dict(chunks=[dict(start=0, end=10, cands=cands)], engines=list(cands), language=language)
        self.ask.return_value = (answer, "stop")
        result = asr.correct(data, model, lambda *_: None, glossary, material_terms=words)
        return result["chunks"][0]

    def test_without_materials_same_prompt_and_result(self):
        """@inv INV-NO-MATERIAL-UNCHANGED 日英の従来の依頼文と戻り値を保つ。"""
        # 作る関数そのものが変わっても分かるよう、導入前の依頼文と照合する。
        original = dict(ja="3de8e6ee155a1ede0928c167f7b6894b92505236d667c8803f1282d20f79c932",
                        en="e5d111a4bedd95ebc93ad46d7cb62a06b69c39433ff512e64249080b022d2ada")
        for language, make, before, after in (
            ("ja", asr.fuse_prompt, "（この前は不明）", "（この後は不明）"),
            ("en", asr.fuse_prompt_en, "(unknown)", "(unknown)"),
        ):
            for words in (None, []):
                glossary = terms.parse("ABC")
                cands = dict(wl="ABC", qa="abc")
                row = self.correct(cands, "ABC.", words, glossary, language=language)
                self.assertEqual(row, dict(start=0, end=10, text="ABC.", gaps=[], invented=""))
                self.assertEqual(self.ask.call_args.args,
                                 ("m", make(cands, before, after, terms.hint(glossary, language))))
                self.assertEqual(sha256(self.ask.call_args.args[1].encode()).hexdigest(), original[language])
        self.local.assert_not_called()

    def test_no_model_or_failed_correction_leaves_recognition_alone(self):
        self.assertEqual(self.correct("水晶気候", "", model=None)["text"], "水晶気候")
        self.local.assert_not_called()
        self.ask.assert_not_called()
        row = self.correct("水晶気候", "")
        self.assertEqual(row["text"], "水晶気候")
        self.assertNotIn("material_changes", row)

    def test_wrong_person_reverted_but_other_edits_survive(self):
        """@inv INV-NO-SWAP 人名だけを戻し、周囲の校正を残す。"""
        row = self.correct("きょうミラノワさんに水晶気候の件を聞く",
                           "今日、ミズノワさんに水晶機構の件を聞く。")
        prompt = self.ask.call_args.args[1]
        self.assertNotIn(PERSON.text, prompt)
        self.assertNotIn(REPORT.text, prompt)
        self.assertIn(ORG.text, prompt)
        self.assertEqual(row["text"], "今日、ミラノワさんに水晶機構の件を聞く。")
        self.assertEqual(row["material_changes"], [
            dict(at=10, end=14, before="水晶気候", term="水晶機構", kind="組織名")])

    def test_same_name_elsewhere_does_not_license_a_swap(self):
        row = self.correct("みずのわさん、ミラノワさん。", "ミズノワさん、ミズノワさん。")
        self.assertEqual(row["text"], "ミズノワさん、ミラノワさん。")
        self.assertEqual([c["before"] for c in row["material_changes"]], ["みずのわ"])

    def test_no_expansion_even_with_missing_punctuation(self):
        """@inv INV-NO-STRETCH 中黒が抜けても正式名に延ばさない。"""
        for word in (REPORT.text, REPORT.text.replace("・", "")):
            row = self.correct("では備品の報告書です", f"では、{word}です。")
            self.assertEqual(row["text"], "では、備品の報告書です。")
            self.assertNotIn("material_changes", row)

    def test_no_insertion_or_unrelated_organization(self):
        row = self.correct("連絡します", "ミズノワ連絡します。")
        self.assertEqual(row["text"], "連絡します。")
        row = self.correct("連絡します", "ミズノワさんに、連絡します。")
        self.assertEqual(row["text"], "連絡します。")
        row = self.correct("記録を確認", "水晶機構の記録を確認。")
        self.assertEqual(row["text"], "記録を確認。")
        row = self.correct("彗星機構に連絡します", "水晶機構に連絡します。")
        self.assertEqual(row["text"], "彗星機構に連絡します。")

    def test_only_one_recognizer_heard_it(self):
        """@inv INV-FIX-KEPT 一つの認識器だけが拾った表記を残す。"""
        row = self.correct(dict(wl="では次です", qa="では星砂改修事業です", pk="では、次です"),
                           "では、星砂回収事業です。")
        self.assertIn(PROJECT.text, self.ask.call_args.args[1])
        self.assertEqual(row["text"], "では、星砂回収事業です。")
        self.assertEqual(row["material_changes"][0]["before"], "星砂改修事業")

    def test_already_written_by_one_engine_needs_no_mark(self):
        row = self.correct(dict(wl="みずのわさんです", qa="ミズノワさんです", pk="水の輪さんです"),
                           "ミズノワさんです。")
        self.assertEqual(row["text"], "ミズノワさんです。")
        self.assertNotIn("material_changes", row)

    def test_near_reading_only_for_long_nonpersonal_term(self):
        for kind, expected in (("専門用語", "ミズノワフワリ"), ("人名", "ミズノアフワリ")):
            word = m.Term("ミズノワフワリ", kind)
            row = self.correct("ミズノアフワリ", word.text, [word])
            self.assertEqual(row["text"], expected)
            self.assertEqual(word.text in self.ask.call_args.args[1], kind != "人名")

    def test_user_pairs_and_homophones_have_priority(self):
        """@inv INV-USER-GLOSSARY-FIRST 利用者辞書の表記を採用する。"""
        for entry in ("水晶気候→水晶協会", "水晶紀行", "水晶機構→水晶協会"):
            glossary = terms.parse(entry)
            row = self.correct("水晶気候です", "水晶機構です。", glossary=glossary)
            self.assertNotIn("【会議資料", self.ask.call_args.args[1])
            self.assertEqual(row["text"], glossary["terms"][0] + "です。")
            self.assertNotIn("material_changes", row)

    def test_offset_is_in_final_text_and_overwritten_marks_disappear(self):
        glossary = terms.parse("仮→記入欄\n回収→回収と選別")
        row = self.correct("仮に水晶気候と星砂改修事業", "仮に水晶機構と星砂回収事業。", glossary=glossary)
        self.assertEqual(row["text"], "記入欄に水晶機構と星砂回収と選別事業。")
        change, = row["material_changes"]
        self.assertEqual(row["text"][change["at"]:change["end"]], ORG.text)

    def test_refill_checked_and_review_preserved(self):
        text = "ミラノワさんです。予算は来月までに決めます。次の予定は金曜日です。"
        self.ask.side_effect = [("ミラノワさんです。次の予定は金曜日です。", "stop"),
                                (text.replace("ミラノワ", "ミズノワ"), "stop")]
        chunk = dict(start=0, end=10, cands=dict(wl=text, qa=text), review="weak_audio")
        result = asr.correct(dict(chunks=[chunk], engines=["wl", "qa"]), "m",
                             lambda *_: None, material_terms=WORDS)
        self.assertEqual(self.ask.call_count, 2)
        self.assertEqual(result["chunks"][0]["text"], text)
        self.assertEqual(result["chunks"][0]["review"], "weak_audio")

    def test_each_chunk_gets_its_own_terms(self):
        chunks = [dict(start=0, end=10, cands=dict(wl="水晶気候です")),
                  dict(start=10, end=20, cands=dict(wl="星砂改修事業です"))]
        self.ask.side_effect = [("水晶機構です。", "stop"), ("星砂回収事業です。", "stop")]
        asr.correct(dict(chunks=chunks, engines=["wl"]), "m", lambda *_: None, material_terms=WORDS)
        first, second = [call.args[1] for call in self.ask.call_args_list]
        self.assertIn(ORG.text, first)
        self.assertNotIn(PROJECT.text, first)
        self.assertIn(PROJECT.text, second)
        self.assertNotIn(ORG.text, second)

    def test_english_prompt_and_word_boundaries(self):
        row = self.correct("the miznova team", "The Miznova team.", [m.Term("Miznova", "組織名")],
                           language="en")
        self.assertEqual(row["text"], "The Miznova team.")
        self.assertIn("[Spellings in meeting materials]", self.ask.call_args.args[1])


class Recovery(unittest.TestCase):
    def setUp(self):
        self.enterContext(patch.object(ollama, "ensure_local"))
        self.ask = self.enterContext(patch.object(ollama, "generate"))

    def test_partial_fifth_window_keeps_all_other_windows(self):
        """@inv INV-LITERAL-TERMS 上限まで繰り返しても、完結した行と前後の資料は生かす。"""
        names = [f"星砂第{i}事業" for i in range(31)]
        parts = ["月粒観測会"] * 4 + ["\n".join(names) + "\n砂丘研究所\n試験用語"] + ["風音ホール"] * 2
        doc = m.Document("table.pdf", [m.Section(i, s) for i, s in enumerate(parts, 1)])
        lines = [f"制度・事業名|{w}\n" for w in names]
        cut = "".join(lines + [lines[-1]] * 479) + "専門用語|試験"
        self.assertEqual(len(cut.splitlines()), 511)
        self.ask.side_effect = [
            *[("制度・事業名|月粒観測会", "stop")] * 4,
            (cut, "length"), ("", "length"), ("組織名|砂丘研究所", "stop"),
            ("施設名|風音ホール", "stop"), ("施設名|風音ホール", "stop"),
        ]
        with patch.object(m, "read", return_value=doc), patch.object(m, "_parts", return_value=parts):
            words, notes = m.collect(["table.pdf"], "m")
        self.assertTrue(doc.partial)
        self.assertEqual(self.ask.call_count, 9)
        self.assertTrue(notes[0]["partial"])
        self.assertEqual(notes[0]["name"], doc.name)
        counts = {w.text: w.count for w in words}
        self.assertEqual(len(words), 34)
        self.assertEqual(counts, {**dict.fromkeys(names, 1), "月粒観測会": 4, "砂丘研究所": 1, "風音ホール": 2})
        retries = [c.args[1].removeprefix(m.PROMPT) for c in self.ask.call_args_list[5:7]]
        self.assertEqual("".join(retries), parts[4])
        self.assertTrue(retries[0].endswith("\n"))

    def test_recovered_halves_and_complete_last_line(self):
        doc = m.Document("table.pdf", [m.Section(1, "水晶機構\n風音ホール")])
        self.ask.side_effect = [("組織名|水晶機構\n", "length"), ("なし", "stop"), ("施設名|風音ホール", "stop")]
        self.assertEqual([w.text for w in m.extract(doc, "m")], ["水晶機構", "風音ホール"])
        self.assertFalse(doc.partial)

    def test_all_failed_or_only_first_lines_survive(self):
        doc = m.Document("table.pdf", [m.Section(1, "水晶機構\n風音ホール")])
        self.ask.side_effect = ollama.OllamaError("通信失敗")
        with self.assertRaisesRegex(m.MaterialError, "table.pdf.*通信失敗"):
            m.extract(doc, "m")
        self.ask.side_effect = [("組織名|水晶機構\n施設名|風音", "length")] + [("", "error")] * 2
        self.assertEqual(m.extract(doc, "m"), [ORG])
        self.assertTrue(doc.partial)

    def test_model_preserves_line_ending_only_when_requested(self):
        # 通常の校正は従来どおり空白を除く。
        with patch.object(ollama, "call", return_value=dict(response="なし\n", done_reason="length")):
            self.assertEqual(generate("m", "q"), ("なし", "length"))
            self.assertEqual(generate("m", "q", keep_lines=True), ("なし\n", "length"))

    def test_company_designators_and_internal_characters(self):
        """@inv INV-LITERAL-TERMS 法人種別を前後からだけ外し、資料にない社名を作らない。"""
        names = ["ヒラノ機工(株)", "株式会社フワリネ", "（有）水晶機構", "ミズノワ㈱",
                 "星砂株式会社研究会", "月粒有限会社", "雲の株会"]
        doc = m.Document("companies.docx", [m.Section(1, "\n".join(names))])
        self.ask.return_value = ("\n".join("組織名|" + w for w in names + ["(株)別の機構"]), "stop")
        self.assertEqual([w.text for w in m.extract(doc, "m")],
                         ["ヒラノ機工", "フワリネ", "水晶機構", "ミズノワ", "星砂株式会社研究会", "月粒", "雲の株会"])

    def test_rows_and_supplement(self):
        """@inv INV-LITERAL-TERMS 行境界を保ち、実際に書かれた行事名と会の略称だけを補う。"""
        rows = [f"第{i}回\t今月の見込み\t{i}万円" for i in range(320)]
        rows[67] = "観測課長ヒア\t紙芝居課長レク\tＫＳＴＩ会議"
        rows[145] = "会議名：YRM\t単位 USD\t紙芝居課長ヒアリング"
        doc = m.Document("budget.xlsx", [m.Section(1, "\n".join(rows))])
        self.ask.return_value = ("なし", "stop")
        with patch.dict(m.config.values, num_ctx=8192):
            words = m.extract(doc, "m")
        seen = []
        for call in self.ask.call_args_list:
            part = call.args[1].removeprefix(m.PROMPT)
            self.assertLessEqual(len(part), 1024)
            seen.extend(part.splitlines())
        self.assertEqual(set(seen), set(rows))
        self.assertEqual({w.text for w in words}, {"観測課長ヒア", "紙芝居課長レク", "KSTI", "YRM"})
