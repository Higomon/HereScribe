"""区切り・統合・用語・話者のまとめ方。認識器と AI は差し替える。"""

import json
from pathlib import Path
import tempfile
import time
import unittest
from unittest.mock import patch
import wave

import numpy as np

from . import support
import asr
import asr_engine
import audio_files
import fire_vad
import worker
import diarize
import ollama
import terms

R = asr.RATE
PAD = round(0.8 * R)


def quiet(*args):
    pass


class Pieces(unittest.TestCase):
    def test_cover_everything_and_stay_short(self):
        total = 200 * R
        pieces = asr.cut_pieces(total, [(t * R, t * R + R // 2) for t in range(5, 200, 7)])
        self.assertEqual((pieces[0][0], pieces[-1][1]), (0, total))
        self.assertTrue(all(b == c for (_, b), (c, _) in zip(pieces, pieces[1:])))
        self.assertTrue(all(b - a <= asr.MAX_PIECE * R for a, b in pieces))

    def test_cuts_at_the_longest_pause(self):
        gaps = [(16 * R, 17 * R), (20 * R, 23 * R), (26 * R, 26 * R + R // 3)]
        self.assertEqual(asr.cut_pieces(40 * R, gaps)[0], (0, 43 * R // 2))

    def test_no_pause_cuts_at_max_length(self):
        sizes = [b - a for a, b in asr.cut_pieces(70 * R, [])]
        self.assertEqual(sizes, [28 * R, 28 * R, 14 * R])

    def test_quiet_voice_after_a_loud_one_is_found(self):
        import sys
        import types

        heard = []

        def detect(wav, model, sampling_rate, threshold, **options):
            """続けて聞くと大きな声だけに気づき、単独で聞けば小さい声にも気づく検出器。"""
            loud = float(wav.abs().max())
            heard.append(round(loud, 2))
            strong = (wav.abs() > loud * 0.5).nonzero().flatten().tolist() if loud else []
            return [dict(start=strong[0], end=strong[-1] + 1)] if strong else []

        try:
            import torch  # noqa: F401
        except ImportError:
            self.skipTest("torch が必要")
        fake = types.SimpleNamespace(get_speech_timestamps=detect, load_silero_vad=lambda onnx: None)
        audio = np.zeros(80 * R, dtype="<i2")
        audio[R : 5 * R], audio[50 * R : 55 * R] = 16000, 20
        with patch.dict(sys.modules, silero_vad=fake):
            _, spans, confirmed = asr.listen(audio)
            self.assertFalse(asr.weak_pieces(audio, spans, confirmed))
        self.assertEqual(spans, [(0, 5 * R + PAD), (50 * R - PAD, 55 * R + PAD)])

    def test_long_silence_is_not_recognized(self):
        spans = asr.voiced([(5 * R, 6 * R), (15 * R, 16 * R), (900 * R, 940 * R)], 941 * R)
        self.assertEqual(spans, [(5 * R - PAD, 6 * R + PAD), (15 * R - PAD, 16 * R + PAD), (900 * R - PAD, 941 * R)])
        pieces = asr.cut_spans(spans, [(6 * R, 15 * R), (920 * R, 922 * R)])
        self.assertEqual(pieces, [*spans[:2], (900 * R - PAD, 921 * R), (921 * R, 941 * R)])

    def test_short_recording_is_heard_to_both_ends(self):
        self.assertEqual(asr.voiced([(2 * R, 3 * R)], 6 * R), [(0, 6 * R)])
        self.assertEqual(asr.voiced([(20 * R, 25 * R)], 60 * R), [(20 * R - PAD, 25 * R + PAD)])
        self.assertEqual(asr.voiced([], 11 * R), [])
        # 4 秒ちょうどは分け、4 秒未満では文の途中を切らない。
        self.assertEqual(len(asr.voiced([(0, R), (5 * R, 6 * R)], 6 * R)), 2)
        self.assertEqual(len(asr.voiced([(0, R), (5 * R - 1, 6 * R)], 6 * R)), 1)

    def test_only_recheck_short_voice_detections(self):
        import sys
        import types
        try:
            import torch  # noqa: F401
        except ImportError:
            self.skipTest("torch が必要")
        checked = []

        def detect(wav, model, threshold, **options):
            checked.append((threshold, round(float(wav.abs().max()), 3)))
            return [dict(start=1, end=4000)] if wav.abs().max() > .4 else []

        fake = types.SimpleNamespace(get_speech_timestamps=detect, load_silero_vad=lambda onnx: None)
        audio = np.zeros(6 * R, dtype="<i2")
        audio[4 * R:5 * R] = 20
        spans = [(0, 2 * R), (2 * R, 4 * R), (4 * R, 6 * R)]
        with patch.dict(sys.modules, silero_vad=fake):
            self.assertEqual(asr.weak_pieces(audio, spans, [(0, R), (2 * R, 2 * R + 4000)]), {1})
            self.assertEqual(checked, [(asr.RECHECK, 0), (asr.RECHECK, .5)])
            self.assertEqual(asr.weak_pieces(audio, spans[1:], None), {0})

    def test_runaway_repetition_is_cut(self):
        self.assertEqual(asr.cut_loops("始めます。" + "それで、" * 300 + "終わり"), "始めます。それで、終わり")
        for text in ("はい" * 8, "そうですね。" * 4, "1000000000"):
            self.assertEqual(asr.cut_loops(text), text)

    def test_answer_far_longer_than_every_candidate_is_rejected(self):
        self.assertTrue(asr.too_long("あ" * 200, dict(wl="あ" * 100, qa="")))
        self.assertFalse(asr.too_long("あ" * 180, dict(wl="あ" * 100, qa="い" * 90)))

    def test_phantom_phrase_is_dropped_only_when_whisper_is_alone(self):
        said = "ご視聴ありがとうございました"
        clean = asr.drop_phantoms(dict(wl="終わります。" + said, qa="終わります。"))
        self.assertEqual(clean["wl"], "終わります。")
        for cands in (dict(wl=said), dict(wl=said, qa=said), dict(wl="ご協力ありがとうございました", qa="")):
            self.assertEqual(asr.drop_phantoms(cands), cands)

    def test_sentences_repeated_by_whisper_alone_are_dropped(self):
        """声のほとんどない所で、Whisper が書き続けた文は使わない。"""
        made = "このように、" + "私は彼らを見つけました。" * 6
        for wl in (made, "このように、" * 9, "このように、" + "私はあなたを愛しています。" * 3, "you can see that " * 5):
            self.assertEqual(asr.drop_repeats(dict(wl=wl, qa="はい。", pk="うん。"))["wl"], "", wl)
        for cands in (
            dict(wl="このように、契約は自動更新しません。以上です。", qa="以上です。", pk="以上です。"),
            dict(wl="止まって！" * 3, qa="はい。", pk=""),
            dict(wl="行ってらっしゃい。" * 4, qa="行ってらっしゃい。行ってらっしゃい。", pk="行って"),
            dict(wl="このように、進めます。", qa="このように進めます。", pk=""),
            dict(wl="はい。はい。はい。明日の会議は10時からです。", qa="", pk="会議は10時"),
            dict(wl=made, qa="", pk=""),  # 比べる相手がなければ、消さない
            dict(wl=made),
        ):
            self.assertEqual(asr.drop_repeats(cands), cands)

    def test_paragraphs_keep_every_character(self):
        text = "あ" * 100 + "。" + "い" * 100 + "？" + "う" * 30
        parts = asr.paragraphs(text)
        self.assertEqual("".join(parts), text)
        self.assertEqual(len(parts), 2)


def recognized(*cands):
    return dict(
        chunks=[dict(start=i * 10.0, end=i * 10.0 + 10, cands=c) for i, c in enumerate(cands)],
        duration=10.0 * len(cands),
        engines=list(cands[0]),
        failed_engines=[],
    )


class Correction(unittest.TestCase):
    def correct(self, data, answer, model="m", glossary=None):
        self.prompts = []

        def generate(name, prompt):
            self.prompts.append(prompt)
            if isinstance(answer, Exception):
                raise answer
            return answer

        with patch.object(ollama, "generate", generate):
            return asr.correct(data, model, quiet, glossary)

    def test_every_candidate_is_used(self):
        data = recognized({"wl": "えーと", "qa": "ええと", "pk": "えと"})
        result = self.correct(data, ("統合文", "stop"))
        self.assertEqual(result["chunks"][0]["text"], "統合文")
        for text in ("えーと", "ええと", "えと", *asr.LABELS.values()):
            self.assertIn(text, self.prompts[0])
        self.assertEqual(result["uncorrected"], 0)

    def test_cut_or_empty_answer_keeps_recognition(self):
        for answer in (("途中", "length"), ("", "stop"), ollama.OllamaError("x")):
            result = self.correct(recognized({"wl": "元の文", "qa": "別の文"}), answer)
            self.assertEqual(result["chunks"][0]["text"], "元の文")
            self.assertEqual(result["uncorrected"], 1)
        self.assertIn("1 区間は校正できず", asr.render(result, ""))

    def test_other_engine_fills_empty_whisper(self):
        result = self.correct(recognized({"wl": "", "qa": "別の文"}), ("", "error"))
        self.assertEqual(result["chunks"][0]["text"], "別の文")

    def test_silence_is_not_sent(self):
        self.correct(recognized({"wl": "", "qa": ""}), ("作り話", "stop"))
        self.assertEqual(self.prompts, [])

    def test_no_voice_and_no_agreement(self):
        noise = dict(wl="存在しない言葉です。", qa="はい。", pk="あ" * 100)
        data = recognized(noise, dict(wl="日程です。", qa="日程です。", pk="日程です。"))
        data["chunks"][0]["weak"] = True
        result = self.correct(data, ("日程です。", "stop"))
        self.assertEqual(len(self.prompts), 1)
        self.assertNotIn(noise["wl"], self.prompts[0])
        self.assertFalse(result["chunks"][0]["text"])
        self.assertFalse(result["chunks"][0]["gaps"])
        self.assertEqual(data["chunks"][0]["cands"], noise)

    def test_keep_short_and_corroborated_speech(self):
        for phrase in ("はい", "いいえ", "来週の火曜日", "15時30分", "ありがとうございます"):
            cands = dict(wl=phrase + "。", qa=phrase, pk="無関係な発言")
            self.assertEqual(asr.candidates(dict(weak=True, cands=cands)), dict(cands, pk=""))
        one = dict(wl="契約を更新しない", qa="", pk="")
        self.assertEqual(asr.candidates(dict(weak=False, cands=one)), one)
        self.assertEqual(asr.candidates(dict(weak=True, cands={"wl": one["wl"]})), {"wl": one["wl"]})

    def test_similar_words_need_more_than_a_short_overlap(self):
        cands = dict(wl="来週は火曜日です。", qa="来週、火曜日です", pk="了解")
        self.assertEqual(asr.candidates(dict(weak=True, cands=cands)), dict(cands, pk=""))
        cands = dict(wl="明日", qa="明後日")
        self.assertEqual(asr.candidates(dict(weak=True, cands=cands)), dict(wl="", qa=""))

    def test_rejected_tail_does_not_return_on_failure(self):
        data = recognized(dict(wl="予定です。ありがとうございました。", qa="予定です。", pk="予定です。"))
        result = self.correct(data, ("", "error"))
        self.assertEqual(result["chunks"][0]["text"], "予定です。")
        self.assertEqual(result["chunks"][0]["gaps"], [])

    def test_gives_up_when_ollama_is_gone(self):
        data = recognized(*[{"wl": f"文{i}"} for i in range(20)])
        result = self.correct(data, ollama.OllamaError("x"))
        self.assertEqual(len(self.prompts), 3)
        self.assertEqual(result["uncorrected"], 20)

    def test_without_model_the_text_says_so(self):
        glossary = terms.parse("議事六 → 議事録")
        result = self.correct(recognized({"wl": "議事六です"}), None, None, glossary)
        self.assertEqual(self.prompts, [])
        text = asr.render(result, "2026-01-01")
        self.assertIn("[0:00:00]\n議事録です", text)
        self.assertIn("AI による校正なし", text)


class Engines(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.dir = Path(tmp.name)

    def run_fake(self, body, base=30.0):
        script = self.dir / "fake.py"
        script.write_text("import json,sys,time\nname,model,folder,out=sys.argv[1:5]\n" + body)
        support.start(self, asr, ENGINE_SCRIPT=script, ENGINE_TIMEOUT_BASE=base)
        return asr.run_engine("wl", self.dir, self.dir / "out.json", 0.1, 2, quiet)

    def test_reads_result(self):
        body = "print('done 1',flush=True)\nopen(out,'w').write(json.dumps({'texts':{'0':'あ'}}))\n"
        self.assertEqual(self.run_fake(body)["texts"]["0"], "あ")

    def test_crash(self):
        with self.assertRaises(asr.PipelineError):
            self.run_fake("sys.exit(3)\n")

    def test_timeout_kills_process(self):
        start = time.monotonic()
        with self.assertRaises(asr.PipelineError):
            self.run_fake("time.sleep(60)\n", base=1.0)
        self.assertLess(time.monotonic() - start, 10)

    spans = [(0, 3 * R)]

    def recognize(self, engines, broken, **options):
        def fake(name, folder, out, seconds, count, progress, language):
            if name in broken:
                raise asr.PipelineError("x")
            return dict(texts={f"{k:05d}": name for k in range(count)}, failed=0)

        def decode(src, pcm):
            pcm.write_bytes(b"")
            return np.zeros(3 * R, dtype="<i2")

        with (
            patch.object(asr, "decode", decode),
            patch.object(asr, "listen", lambda a: ([], self.spans, self.spans)),
            patch.object(asr, "run_engine", fake),
        ):
            return asr.recognize(self.dir / "in.m4a", self.dir, engines, quiet, **options)

    def test_marks_require_a_complete_new_japanese_transcription(self):
        engines = ("wl", "qa", "pk")
        def check_audio(chunks, missed, folder, models, device):
            self.assertTrue((folder / "00000.wav").is_file())
            self.assertEqual(models.name, "review-ja")
            chunks[0]["review"] = "disagreement"

        with patch("speech_review.mark", side_effect=check_audio) as mark:
            self.recognize(engines, set())
            self.recognize(engines, set(), review=True, parts=[(0, 2)])
            self.recognize(engines, set(), review=True, language="en")
            self.recognize(engines, {"qa"}, review=True)
            self.recognize(("wl",), set(), review=True)
            mark.assert_not_called()
            actual = self.recognize(engines, set(), review=True)
            mark.assert_called_once()
        self.assertEqual(actual["chunks"][0]["review"], "disagreement")
        self.assertFalse((self.dir / "pieces").exists())

    def test_only_review_unconfirmed_stock_phrases_with_three_results(self):
        phantom = "ご視聴ありがとうございました。"
        split = dict(wl=phantom, qa="水曜", pk="資料")
        rows = recognized(
            split, dict(split, wl="明日です。" + phantom), dict(split, qa=phantom),
            dict(split, pk="水曜。"), split, split, dict(split, wl="ありがとうございました。"),
        )["chunks"]
        rows[4]["weak"] = True
        with patch.object(asr, "retry_louder") as retry:
            asr.review_phantoms(rows, {"wl": set(), "qa": set()}, self.dir, "en")
            retry.assert_not_called()
            asr.review_phantoms(rows, {"wl": set(), "qa": {"00005"}, "pk": set()}, self.dir, "ja")
            retry.assert_called_once_with({"00000": rows[0]}, self.dir, "ja")

    def test_firered_needs_continuous_speech_and_verified_models(self):
        self.assertTrue(fire_vad.continuous(np.ones(90)))
        self.assertFalse(fire_vad.continuous(np.r_[np.ones(60), np.zeros(30), np.ones(60)]))
        self.assertFalse(fire_vad.continuous(np.ones(79)))
        self.assertFalse(fire_vad.continuous(np.full(120, 0.3)))
        with self.assertRaises(ValueError):
            fire_vad.Detector(self.dir)

    def test_firered_only_reviews_rejected_candidates(self):
        first = dict(wl="ご視聴ありがとうございました。", qa="来週の予定", pk="水曜日")
        def rejected():
            return dict(cands=first, weak=True, retry=dict(wl="", qa="火曜", pk="水曜"))

        rows = [
            rejected(), rejected(), rejected(), dict(cands=first), dict(cands=dict(first, pk="来週の予定"), weak=True),
            dict(cands=dict(first, pk="はい。"), weak=True),
        ]
        errors = dict(wl=set(), qa={"00002"}, pk=set())
        for i in range(2):
            with wave.open(str(self.dir / f"{i:05d}.wav"), "wb") as f:
                f.setparams((1, 2, R, 0, "NONE", ""))
                f.writeframes(bytes(R * 2))
        with patch.object(fire_vad, "Detector") as detector:
            asr.review_speech(rows, errors, self.dir, self.dir / "missing")
            detector.assert_not_called()
            detector.return_value.speech.side_effect = [True, RuntimeError()]
            asr.review_speech(rows, errors, self.dir, self.dir)
            self.assertEqual(rows[:3], [rejected()] * 3)
            detector.return_value.speech.side_effect = [True, False]
            asr.review_speech(rows, errors, self.dir, self.dir)
        self.assertNotIn("retry", rows[0])
        self.assertEqual(asr.candidates(rows[0]), dict(first, wl=""))
        self.assertEqual(rows[1:3], [rejected()] * 2)
        self.assertEqual([i for i, row in enumerate(rows) if row.get("confirmed_by_firered")], [0])

    def test_retry_keeps_indices_and_requires_agreement(self):
        # 選択区間をやり直すときも、元の時刻と順序を維持する。
        samples = np.repeat(np.array([500, -32, 300, 5, -32768, 0], dtype="<i2"), R)
        first = dict(wl="ご視聴ありがとうございました。", qa="今日", pk="水曜")
        calls = []

        def engine(name, folder, out, seconds, count, progress, language):
            if folder.name == "pieces":
                return dict(texts={f"{i:05d}": first[name] if i not in (0, 2) else "先週" for i in range(6)})
            calls.append(name)
            self.assertEqual(count, 2)
            self.assertEqual(seconds, 2)
            self.assertEqual(sorted(p.stem for p in folder.glob("*.wav")), ["00001", "00003"])
            for k, level in [(1, -16384), (3, 16384)]:
                with wave.open(str(folder / f"{k:05d}.wav"), "rb") as wav:
                    self.assertEqual(wav.getnframes(), R)
                    self.assertEqual(int.from_bytes(wav.readframes(1), "little", signed=True), level)
            return dict(texts={"00001": "来週" if name != "pk" else "水曜", "00003": first[name]})

        with (
            patch.object(asr, "decode", return_value=samples),
            patch.object(asr, "weak_pieces", return_value=set()),
            patch.object(asr, "run_engine", engine),
        ):
            data = asr.recognize(None, self.dir, ["wl", "qa", "pk"], quiet, parts=[(i, i + 1) for i in range(6)])
        self.assertEqual(calls, ["wl", "qa", "pk"])
        self.assertEqual(list(self.dir.iterdir()), [])
        self.assertEqual(data["chunks"][1]["cands"], first)
        result = asr.correct(data, None, quiet)
        self.assertEqual([v["text"] for v in result["chunks"]], ["先週", "来週", "先週", "", "", ""])
        self.assertEqual([(v["start"], v["end"]) for v in result["chunks"]], [(i, i + 1) for i in range(6)])

    def test_retry_failure_preserves_the_first_pass(self):
        with wave.open(str(self.dir / "00001.wav"), "wb") as wav:
            wav.setparams((1, 2, R, 0, "NONE", ""))
            wav.writeframes(np.full(R, 32, dtype="<i2").tobytes())
        for failure in (asr.PipelineError("x"), dict(texts={"00001": ""}, missed=["00001"])):
            chunk = dict(weak=False, cands=dict(wl="ご視聴ありがとうございました。", qa="来週", pk=""))
            with patch.object(asr, "run_engine", side_effect=[dict(texts={"00001": "資料"}), failure,
                                                            dict(texts={"00001": "資料"})]):
                asr.review_phantoms([dict(weak=True, cands={}), chunk], dict(wl=set(), qa=set(), pk=set()), self.dir, "ja")
            self.assertNotIn("retry", chunk)
            self.assertFalse(chunk["weak"])
            self.assertEqual(asr.candidates(chunk)["qa"], "来週")

    def test_batch_failure_keeps_original_segment_number(self):
        import sys

        for k, size in enumerate((1, 3, 2)):
            (self.dir / f"{k:05d}.wav").write_bytes(bytes(size))
        out = self.dir / "out.json"

        def run(wavs):
            if any(w.stem == "00001" for w in wavs):
                raise ValueError
            return ["本文"] * len(wavs)

        with (patch.object(sys, "argv", ["asr_engine", "wl", self.dir, self.dir, out, "ja"]),
              patch.object(asr_engine.engines, "load", return_value=(run, 3)), patch.object(asr_engine.traceback, "print_exc")):
            asr_engine.main()
        data = json.loads(out.read_text(encoding="utf-8"))
        self.assertEqual((data["failed"], data["missed"]), (1, ["00001"]))

    def test_only_segments_missed_by_every_engine_are_reported(self):
        def engine(name, *args):
            missed = ["00001", "00002"] if name == "wl" else ["00001"]
            return dict(texts={"00000": "本文", "00001": "", "00002": "" if name == "wl" else "続き"},
                        failed=len(missed), missed=missed)

        with (patch.object(asr, "decode", return_value=np.zeros(3 * R, dtype="<i2")),
              patch.object(asr, "weak_pieces", return_value={0, 1, 2}), patch.object(asr, "run_engine", engine)):
            data = asr.recognize(None, self.dir, ["wl", "qa"], quiet, parts=[(0, 1), (1, 2), (2, 3)])
        self.assertEqual([c["weak"] for c in data["chunks"]], [True, False, False])
        result = asr.correct(data, None, quiet)
        self.assertEqual(result["chunks"][2]["text"], "続き")
        self.assertEqual(result["unheard"], [(1, 2)])
        self.assertIn("* Unrecognized segments 0:00:01–0:00:02", asr.render(dict(result, language="en"), ""))
        (self.dir / "meta.json").write_text(json.dumps(dict(name="test.mp3")))
        with (patch.multiple(worker, folder=self.dir, work=self.dir), patch.object(worker.resources, "overlap", return_value=False),
              patch.object(worker.ollama, "release"), patch.object(asr, "recognize", return_value=data),
              patch.object(worker, "add_speakers", return_value="")):
            worker.speech()
        text = (self.dir / "result").read_text()
        self.assertIn("続き", text)
        self.assertTrue(text.endswith("※ 未認識区間　0:00:01–0:00:02\n"))
        self.assertEqual(json.loads((self.dir / "quality").read_text())["unheard"], 1)

    @unittest.skipUnless(support.HAS_FFMPEG, "ffmpeg が必要")
    def test_decode_rejects_overrun_without_truncating(self):
        source, pcm = self.dir / "source", self.dir / "audio.pcm"
        for samples in (R, R + 1, 4 * R):
            with wave.open(str(source), "wb") as f:
                f.setnchannels(1)
                f.setsampwidth(2)
                f.setframerate(R)
                f.writeframes(bytes(2 * samples))
            with patch.object(audio_files, "longest", return_value=1):
                if samples == R:
                    self.assertEqual(len(asr.decode(source, pcm)), R)
                else:
                    with self.assertRaisesRegex(asr.PipelineError, "長すぎ"):
                        asr.decode(source, pcm)
                    self.assertLessEqual(pcm.stat().st_size, 4 * R)

    def test_all_noise_does_not_finish_with_empty_note(self):
        data = recognized(dict(wl="声のない区間の誤認識", qa=""))
        data["chunks"][0]["weak"] = True
        (self.dir / "meta.json").write_text(json.dumps(dict(name="test.mp3", corrector="m")))
        with (
            patch.multiple(worker, folder=self.dir, work=self.dir),
            patch.object(worker.resources, "overlap", return_value=False),
            patch.object(worker.ollama, "ensure_local"),
            patch.object(worker.ollama, "release"),
            patch.object(asr, "recognize", return_value=data),
            self.assertRaisesRegex(asr.PipelineError, "声が見つかりません"),
        ):
            worker.speech()
        self.assertFalse((self.dir / "result").exists())

    def test_one_failed_engine_keeps_the_others(self):
        result = self.recognize(["wl", "qa", "pk"], {"qa"})
        self.assertEqual(result["chunks"][0]["cands"], {"wl": "wl", "pk": "pk"})
        self.assertEqual(result["failed_engines"], ["Qwen3-ASR"])
        self.assertFalse((self.dir / "pieces").exists())

    def test_silent_recording_says_so(self):
        self.spans = []
        with self.assertRaisesRegex(asr.PipelineError, "声が見つかりません"):
            self.recognize(["wl"], set())

    def test_all_failed(self):
        with self.assertRaises(asr.PipelineError):
            self.recognize(["wl", "qa"], {"wl", "qa"})


class Terms(unittest.TestCase):
    def test_parse(self):
        g = terms.parse("\ufeff# メモ\n議事録\n議事六 → 議事録\n会議質->会議室\n同じ\t同じ\n予定  # 注\n\n議事録\n")
        self.assertEqual(g["terms"], ["議事録", "会議室", "予定"])
        self.assertEqual(g["pairs"], [("議事六", "議事録"), ("会議質", "会議室")])

    def test_first_pair_wins_and_limits(self):
        g = terms.parse("あいう → かきく\nあいう → さしす\n" + "長" * 41 + "\n")
        self.assertEqual(g["pairs"], [("あいう", "かきく")])
        many = terms.parse("\n".join(f"語{i}" for i in range(terms.MAX_ENTRIES + 50)))
        self.assertEqual(len(many["terms"]), terms.MAX_ENTRIES)

    def test_longest_first_and_no_chain(self):
        pairs = [("い", "う"), ("あい", "い"), ("う", "X")]
        self.assertEqual(terms.apply_pairs("あいとい", pairs), ("いとう", 2))

    def test_hint(self):
        self.assertEqual(terms.hint(None), "")
        self.assertIn("議事録", terms.hint(terms.parse("議事録")))


class Voices(unittest.TestCase):
    def test_threshold(self):
        for seconds, target in [(60, 0.6), (900, 0.6), (2250, 0.65), (3600, 0.7), (6545, 0.7)]:
            self.assertAlmostEqual(diarize.threshold(seconds), target)

    def test_number_by_first_appearance_and_total(self):
        rows = diarize.normalize([(2, 4, 0), (0, 2, 8), (4, 6, 8)])
        self.assertEqual(rows, [[0, 2, 1], [2, 4, 2], [4, 6, 1]])
        rows = diarize.normalize([(0, 0.5, 1), (0.5, 1, 2), (1, 1.5, 1)])
        self.assertEqual(rows, [[0, 0.5, 1], [1, 1.5, 1]])

    def test_cap_merges_nearest_voice(self):
        rows = [[0, 10, 1], [10, 20, 2], [20, 22, 3]]
        near = np.array([0.6, 0.8])
        centers = {1: np.array([1.0, 0.0]), 2: np.array([0.0, 1.0]), 3: near}
        merged, uncertain = diarize.limit_voices(rows, centers, 2)
        self.assertEqual([r[2] for r in merged], [1, 2, 2])
        self.assertEqual(uncertain, [])

    def test_known_number_is_kept(self):
        rows = [[0, 10, 1], [10, 20, 2], [20, 30, 3]]
        centers = {1: np.array([1.0, 0.0]), 2: np.array([0.8, 0.6]), 3: np.array([0.6, 0.8])}
        self.assertEqual(len({r[2] for r in diarize.limit_voices(rows, centers, 8)[0]}), 1)
        self.assertEqual(len({r[2] for r in diarize.limit_voices(rows, centers, 2, exact=True)[0]}), 2)

    def test_long_recording_is_split_and_voices_are_joined(self):
        """声を分ける部品は、長い録音を一度に渡すと異常終了する。"""
        sizes, asked = [], []

        def separate(samples, count):
            sizes.append(len(samples) / 16000)
            asked.append(count)
            half = sizes[-1] / 2
            return [[0, half, 1], [half, sizes[-1], 2]]

        def centers(samples, rows):  # 区切りごとに、話者の番号が入れ替わる
            a, b = np.array([1.0, 0.0]), np.array([0.0, 1.0])
            return {1: a, 2: b} if len(sizes) % 2 else {1: b, 2: a}

        with tempfile.TemporaryDirectory() as folder:
            for seconds, expected in ((24, [10, 14]), (14, [14]), (20, [10, 10])):
                sizes.clear()
                asked.clear()
                source = Path(folder) / "a.wav"
                with wave.open(str(source), "wb") as w:
                    w.setparams((1, 2, 16000, 0, "NONE", ""))
                    w.writeframes(bytes(seconds * 32000))
                with patch.multiple(diarize, PIECE=10, separate=separate, voice_centers=centers):
                    found = diarize.detect(source, count=2)["segments"]
                self.assertEqual(sizes, expected)
                self.assertEqual(asked, [2] if len(expected) == 1 else [None, None])
                self.assertEqual(found[-1][1], seconds)
                self.assertEqual([r[2] for r in found], [1, 2] if len(expected) == 1 else [1, 2, 2, 1])

    def test_sentence_ends_skip_quotes(self):
        self.assertEqual(list(diarize.sentence_ends("「はい。」と言う。次。")), [9])


if __name__ == "__main__":
    unittest.main()
