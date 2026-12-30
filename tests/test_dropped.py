"""まとめる AI が落とした発話の検出と、画面での確認。認識器と AI は呼ばない。"""

import json
import os
import unittest
from unittest.mock import patch

from . import support
from . import test_redo
import asr
import dropped
import note_store
import reports

SHOTS = os.environ.get("SHOTS")
A, B, C = "予算は来月までに決めます。", "担当は田中さんにお願いします。", "次の会議は金曜日の午後です。"


class Dropped(unittest.TestCase):
    def test_mark_stays_on_its_side_of_boundary(self):
        first = dict(start=0, end=3, text="一。", original="一。")
        second = dict(start=3, end=6, text="編集済み", original="次。", review="weak_audio")
        marks = dropped.note([first, dict(second, text="次。")])
        self.assertEqual(marks, [dict(id=0, place=2, time=3, end=6, review="weak_audio")])
        self.assertEqual(dropped.located(marks, [first, second])[0]["index"], 1)
        self.assertEqual(dropped.located(marks, [dict(first, original="一。次。")])[0]["index"], 0)

    def fuse(self, cands, *answers, language="ja"):
        data = dict(chunks=[dict(start=10, end=40, cands=cands)], engines=list(cands), language=language)
        with patch.object(asr.ollama, "generate", side_effect=[(a, "stop") for a in answers]) as ask:
            chunk = asr.correct(data, "m", lambda *_: None)["chunks"][0]
        return chunk, ask

    def test_speech_heard_twice_comes_back(self):
        cands = dict(wl=A + B + C, qa=A + B + C, pk=A + C)
        chunk, ask = self.fuse(cands, A + C, A + B + C)  # まとめ直しで戻る
        self.assertEqual((chunk["text"], chunk["gaps"]), (A + B + C, []))
        self.assertIn(B, ask.call_args.args[1])
        chunk, _ = self.fuse(cands, A + C, A + C)  # それでも落ちたら、認識の結果から戻す
        self.assertEqual((chunk["text"], chunk["gaps"]), (A + B + C, []))
        for whole, less in ((A + B + C, B + C), (A + B + C, A + B)):  # 先頭と末尾
            chunk, _ = self.fuse(dict(wl=whole, qa=whole), less, less)
            self.assertEqual(chunk["text"], whole)

    def test_english_keeps_spaces(self):
        a, b, c = "The budget is due next month.", "Please ask the finance team about it.", "We meet again on Friday."
        whole = " ".join([a, b, c])
        for less in (f"{a} {c}", f"{b} {c}", f"{a} {b}"):
            chunk, _ = self.fuse(dict(wl=whole, qa=whole), less, less, language="en")
            self.assertEqual(chunk["text"], whole)

    def test_speech_heard_once_is_only_marked(self):
        chunk, ask = self.fuse(dict(wl=A + C, qa=A + B + C, pk=A + C), A + C)
        self.assertEqual(ask.call_count, 1)
        self.assertEqual(chunk["text"], A + C)
        row = dropped.note([dict(text="あ い", start=0, end=10), chunk])[0]
        self.assertEqual((row["text"], row["place"]), (B, 2 + len(A)))
        self.assertTrue(10 < row["time"] < 40)

    def test_thanks_only_whisper_wrote(self):
        thanks = "ありがとうございました。"
        chunk, ask = self.fuse(dict(wl=A + thanks, qa=A, pk=A), A)
        self.assertNotIn(thanks, ask.call_args.args[1])
        self.assertEqual((chunk["text"], chunk["gaps"]), (A, []))  # 校正で除いた文を抜け候補に戻さない
        _, ask = self.fuse(dict(wl=A + thanks, qa=A + thanks), A + thanks)  # 2 つが聞いていれば、実際の発言
        self.assertIn(thanks, ask.call_args.args[1])

    def test_wording_fillers_and_phantoms_are_not_gaps(self):
        for cands, answer in (
            (dict(wl="えーと、あのー、えーっと、えー、" + A, qa=A), A),
            (dict(wl="二千二十五年の" + A, qa="2025年の" + A), "2025年の" + A),
            (dict(wl=A + A, qa=A), A),  # 同じ文のくり返し
            (dict(wl="予算はらいげつまでに決める。", qa=A), A),
        ):
            self.assertEqual(dropped.find(cands, answer), [], cands)

    def test_place_follows_edits_and_breaks(self):
        parts = [
            dict(start=0, end=10, original="始めます。", text="始めます。"),
            dict(start=10, end=30, original=A + C, text="【修正】" + A + C),
        ]
        rows = [dict(id=0, place=5 + len(A), time=20, text=B)]
        found = dropped.located(rows, parts)[0]
        self.assertEqual((found["index"], found["at"]), (1, 4 + len(A)))


class Omitted(unittest.TestCase):
    """照合で本文から外した音を、消さずに残す。"""

    def correct(self, *chunks):
        rows = [dict(start=10.0 * i, end=10.0 * i + 6, **c) for i, c in enumerate(chunks)]
        return asr.correct(dict(chunks=rows, engines=["wl", "qa", "pk"], language="ja"), None, lambda *_: None)["chunks"]

    def test_disagreement_leaves_words_to_check(self):
        chunks = self.correct(
            dict(cands=dict(wl=A, qa=A, pk=A)),
            dict(weak=True, cands=dict(wl="薬は明日の朝から止めて", qa="薬は今日の夜まで飲んで", pk="来週の予定")),
            dict(weak=True, cands=dict(wl="", qa="うん", pk="")),
            dict(weak=True, cands=dict(wl="ご視聴ありがとうございました。", qa="", pk="")),
            dict(weak=True, cands=dict(wl="", qa="", pk="")),
        )
        self.assertEqual([c["text"] for c in chunks], [A, "", "", "", ""])
        rows = dropped.note(chunks)
        size = len(A)
        self.assertEqual(rows[1], dict(id=1, place=size, time=20.0, end=26.0, text="うん", heard=1))
        self.assertEqual((rows[0]["heard"], rows[0]["time"], len(rows)), (3, 10.0, 2))  # 作り話だけの区間は出さない
        self.assertTrue(rows[0]["text"].startswith("薬は"))

    def test_conversation_worded_differently_is_not_dropped(self):
        """Whisper が決まり文句だけを書いても、残る 2 つに長い共通の言葉があれば、本文に入れる。"""
        heard = dict(wl="ご視聴ありがとうございました。", qa="ちょっとした確認で何もなかったですね。したらえっと、来月は十月四日の午前九時からになります。大丈夫ですかね。",
                     pk="そしたら来月は十月四日の午前九時から会議室で行います")
        self.assertLess(asr.SequenceMatcher(None, heard["qa"], heard["pk"]).ratio(), 0.65)
        chunk = dict(cands=heard, start=0, end=16)
        with patch.object(asr, "retry_louder", side_effect=AssertionError("聞き直さない")):
            asr.review_phantoms([chunk], dict(wl=set(), qa=set(), pk=set()), None, "ja")
        self.assertFalse(chunk.get("weak"))
        self.assertIn("来月は", self.correct(dict(weak=True, cands=heard))[0]["text"])
        english = dict(wl="", qa="Please open the window now", pk="I was pleased with that result")
        self.assertEqual(self.correct(dict(weak=True, cands=english))[0]["text"], "")

    def test_retry_words_are_kept_too(self):
        chunk = dict(weak=True, cands=dict(wl="ご視聴ありがとうございました。", qa="", pk=""), retry=dict(wl="お待ちください", qa="", pk="はい"))
        self.assertEqual(self.correct(chunk)[0]["omitted"], dict(text="お待ちください", heard=1))

    def test_unsure_sections(self):
        part = lambda a, b, text="はい。", now=None: dict(start=a, end=b, original=text, text=now or text)
        parts = [part(0, 4), part(4, 24, A), part(24, 28, now="直した。"), part(28, None)]
        rows = [dict(time=0, end=6, review="cough"), dict(time=24, end=28, review="cough"), dict(time=28, end=30, review="cough"),
                dict(time=4, end=24, text="うん", heard=1)]
        self.assertEqual(dropped.unsure(rows, parts), {0: True, 1: False, 3: True})

    def test_documents_do_not_rely_on_unsure_words(self):
        part = lambda n, text: dict(label=f"0:00:0{n}", speaker="話者1", text=text)
        parts = [part(1, "はい。"), part(2, A)]
        body = note_store.text(dict(parts=parts), footer=False)
        marked = reports.caution(body, parts, {0: True})
        self.assertEqual(marked, body.replace("はい。", reports.UNHEARD["ja"][0].replace("{0}", "はい。")))
        for text in (body, marked):
            asked = []
            with patch.object(reports.ollama, "generate", lambda m, q, **k: asked.append(q) or ("結論", "stop")):
                reports.generate(text, dict(kind="summary", model="m"), lambda *_: None)
            self.assertEqual("答えがなかったものとして" in asked[0], text is marked)


@unittest.skipUnless(support.sync_playwright and support.HAS_FFMPEG, "Playwright と Chrome と ffmpeg が必要")
class DroppedScreen(test_redo.RedoScreen):
    for name in [n for n in dir(test_redo.RedoScreen) if n.startswith("test_")]:
        locals()[name] = None
    del name

    def setUp(self):
        super().setUp()
        rows = [dict(id=0, place=5, time=4, text="録音を始めました。"), dict(id=1, place=26, time=29, text="以上で終わります。")]
        (self.folder / "doubts").write_text(json.dumps(rows))

    def test_review_plays_and_dismisses_on_mobile(self):
        file = self.folder / "doubts"
        rows = json.loads(file.read_text())
        start = len(note_store.read(self.folder)["parts"][0]["original"])
        file.write_text(json.dumps(rows + [dict(id=2, place=start, time=12, end=20, review="cough")]))
        before = note_store.read(self.folder)
        p = self.open(width=390, height=844)
        self.assertIn("誤認識の可能性 1か所", p.inner_text("#doubtTitle"))
        p.locator("#doubtRows button", has_text="誤認識の可能性").click()
        box = p.locator(".misrecognition")
        self.assertIn("咳払い", box.inner_text())
        self.assertNotIn("本文に追加", box.inner_text())
        self.assertTrue(box.locator(".hear").evaluate("el=>el===document.activeElement"))
        box.locator(".hear").click()
        p.wait_for_function("document.getElementById('reviewAudio').currentTime >= 9")
        p.evaluate("document.getElementById('reviewAudio').pause()")
        self.assertLess(p.evaluate("document.getElementById('reviewAudio').currentTime"), 13)
        box.get_by_text("確認済みにする").click()
        box.wait_for(state="detached")
        self.assertEqual(p.inner_text("#doubtTitle"), "抜けの可能性 2か所")
        self.assertEqual(json.loads(file.read_text()), rows)
        self.assertEqual(note_store.read(self.folder), before)
        self.assertFalse(self.errors)

    def test_add_or_ignore(self):
        p = self.open()
        self.assertEqual(p.inner_text("#doubtTitle"), "抜けの可能性 2か所")
        self.assertEqual(p.locator("#doubtRows button").all_inner_texts(), ["0:04\n録音を始めました。", "0:29\n以上で終わります。"])
        self.shot(p, "doubt")
        p.locator("#sections textarea").nth(0).fill("ええ、始めます。レセプ氏です。")
        p.locator(".doubt").nth(0).locator("text=本文に追加").click()
        p.wait_for_selector("#doubtTitle:has-text('1か所')")
        text = "ええ、始めます。録音を始めました。レセプ氏です。"
        self.assertEqual(note_store.read(self.folder)["parts"][0]["text"], text)
        p.locator("#sections textarea").nth(0).click()
        p.locator("#sections textarea").nth(0).evaluate("e=>e.setSelectionRange(8,8)")
        p.keyboard.press("Enter")  # 分けても、残りの印は正しい区間に付く
        p.wait_for_selector(".section:nth-child(4) .doubt")
        p.click("#doubtRows button")
        self.assertTrue(p.locator(".doubt .hear").evaluate("e=>e===document.activeElement"))
        p.locator(".doubt >> text=無視").click()
        p.wait_for_selector("#doubtList", state="hidden")
        self.assertEqual(json.loads((self.folder / "doubts").read_text()), [])
        self.assertFalse(self.errors)

    def test_omitted_sound_is_heard_and_added(self):
        rows = [dict(id=i, place=0, time=t, end=t + 2, text=f"{i}番目", heard=h) for i, (t, h) in enumerate([(1, 1), (5, 1), (8, 1), (11, 1), (13, 1), (14, 1), (16, 3)])]
        (self.folder / "doubts").write_text(json.dumps(rows))
        p = self.open(width=390, height=844)
        self.assertFalse(p.is_visible("#doubtList"))
        self.assertEqual(p.inner_text("#omittedTitle"), "本文に入れなかった音　7か所")
        self.assertFalse(p.is_visible("#omittedRows"))
        p.click("#omittedTitle")
        self.assertEqual(p.locator("#omittedRows span").all_inner_texts()[0], "6番目")  # 言葉らしいものが先
        self.assertEqual((p.locator("#omittedRows>div").count(), p.inner_text("#omittedMore")), (5, "残り2か所を表示"))
        self.assertLessEqual(p.evaluate("document.documentElement.scrollWidth"), 390)
        self.shot(p, "omitted-phone")
        p.wait_for_selector("#sections .transport > button:enabled")
        p.locator("#omittedRows .hear").first.click()
        p.wait_for_function("()=>!document.querySelector('#reviewAudio').paused")
        p.wait_for_function("()=>document.querySelector('#reviewAudio').paused", timeout=10000)
        self.assertTrue(17.9 <= p.evaluate("document.querySelector('#reviewAudio').currentTime") < 19)
        count = p.locator(".section").count()
        p.locator("#omittedRows >> text=無視").nth(1).click()
        p.wait_for_selector("#omittedTitle:has-text('6か所')")
        p.locator("#omittedRows >> text=本文に追加").first.click()
        p.wait_for_function("n=>document.querySelectorAll('.section').length===n", arg=count + 1)
        self.assertEqual(p.evaluate("document.activeElement.value"), "6番目")
        self.assertEqual(p.inner_text("#omittedTitle"), "本文に入れなかった音　5か所")
        parts = note_store.read(self.folder)["parts"]
        self.assertEqual([x["start"] for x in parts], sorted(x["start"] for x in parts))
        self.assertEqual([(x["start"], x["end"], x["label"]) for x in parts if x["text"] == "6番目"], [(16, 18, "0:00:16")])
        p.locator("#sections textarea").nth(0).fill("直しました。")  # 続けて直せる
        p.wait_for_selector("#saved:has-text('保存済み')", state="attached")
        p.set_viewport_size(dict(width=1100, height=800))
        p.evaluate("$('reader').scrollTop=0")
        self.shot(p, "omitted")
        self.assertFalse(self.errors)

    def test_space_plays_unless_typing(self):
        p = self.open()
        p.wait_for_selector("#sections .transport > button:enabled")
        playing = lambda on: p.wait_for_function("on=>document.querySelector('#reviewAudio').paused!==on", arg=on)
        p.keyboard.press("Space")
        playing(True)
        p.keyboard.press("Space")
        playing(False)
        p.locator("#sections .transport > button").nth(1).click()  # 押したばかりのボタンも、もう一度は押されない
        playing(True)
        p.keyboard.press("Space")
        playing(False)
        at = p.evaluate("document.querySelector('#reviewAudio').currentTime")
        p.keyboard.press("Space")
        playing(True)
        self.assertGreaterEqual(p.evaluate("document.querySelector('#reviewAudio').currentTime"), at)
        p.keyboard.press("Space")
        playing(False)
        field = p.locator("#sections textarea").nth(0)
        before = field.input_value()
        field.click()
        p.keyboard.press("Space")  # 本文の入力中は、空白が入るだけ
        p.wait_for_timeout(200)
        self.assertEqual(len(field.input_value()), len(before) + 1)
        self.assertTrue(p.evaluate("document.querySelector('#reviewAudio').paused"))
        p.keyboard.press("Escape")  # 入力を終えれば、また再生できる
        p.keyboard.press("Space")
        playing(True)
        p.click("#saveMenu")
        p.keyboard.press("Escape")
        self.assertFalse(self.errors)

    def test_many_are_folded_and_split_has_a_button(self):
        rows = [dict(id=i, place=5, time=4 + i, text=f"{i}番目の文です。") for i in range(6)]
        (self.folder / "doubts").write_text(json.dumps(rows))
        p = self.open()
        self.assertEqual((p.locator("#doubtRows button").count(), p.inner_text("#doubtMore")), (3, "残り3か所を表示"))
        p.click("#doubtMore")
        self.assertEqual((p.locator("#doubtRows button").count(), p.is_visible("#doubtMore")), (6, False))
        field, before = p.locator("#sections textarea").nth(0), p.locator(".section").count()
        field.click()
        field.evaluate("e=>e.setSelectionRange(0,0)")
        p.wait_for_selector(".joins .split:visible:disabled")
        field.evaluate("e=>e.setSelectionRange(5,5)")
        p.wait_for_selector(".joins .split:visible:enabled")
        self.shot(p, "split")
        p.click(".joins .split:visible")
        p.wait_for_function("n=>document.querySelectorAll('.section').length===n", arg=before + 1)
        self.assertFalse(self.errors)

    def test_phone_and_playback(self):
        p = self.open(width=390, height=844)
        p.locator(".doubt").nth(1).scroll_into_view_if_needed()
        self.shot(p, "doubt-phone")
        self.assertLessEqual(p.evaluate("document.documentElement.scrollWidth"), 390)
        p.wait_for_selector("#sections .transport > button:enabled")
        p.locator(".doubt").nth(1).locator("text=聞く").click()
        p.wait_for_timeout(500)
        self.assertTrue(26 <= p.evaluate("document.querySelector('#reviewAudio').currentTime") < 28)
        self.assertFalse(self.errors)


del test_redo

if __name__ == "__main__":
    unittest.main()
