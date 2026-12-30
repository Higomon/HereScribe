"""音響イベント判定の境界と、失敗時に元の照合結果を保つことを確かめる。"""

import contextlib
import io
from pathlib import Path
import tempfile
import unittest
from unittest.mock import Mock, patch
import wave

import numpy as np

from . import support  # noqa: F401
import sound_events
import speech_review as review
from .test_agreement import Characters


class Events(unittest.TestCase):
    def test_repeat_normalized_audio_without_changing_original(self):
        pcm = np.zeros(16000, dtype="<i2")
        pcm[412] = -32768
        original = pcm.copy()
        x = sound_events.window(pcm)
        self.assertEqual((x.shape, x.dtype), ((1, 320000), np.float32))
        self.assertAlmostEqual(float(np.abs(x).max()), 0.5)
        np.testing.assert_array_equal(x[0, :32000], x[0, -32000:])
        np.testing.assert_array_equal(original, pcm)
        self.assertFalse(sound_events.window(np.zeros(100, dtype="<i2")).any())

    def test_pinned_model_and_class_map(self):
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp)
            (path / sound_events.MODEL).write_bytes(b"invalid")
            with self.assertRaises(ValueError):
                sound_events.Classifier(path)
        classifier = object.__new__(sound_events.Classifier)
        classifier.model = Mock()
        for index in (47, 48, 49):
            scores = np.zeros((1, 527))
            scores[0, [15, 16, 46, index, 50]] = [.1, .9, .8, .3, .7]
            classifier.model.run.return_value = [scores]
            self.assertEqual(classifier.scores(np.zeros(256)), (.1, .3))
        for invalid in (np.zeros((1, 521)), np.full((1, 527), np.nan)):
            classifier.model.run.return_value = [invalid]
            with self.assertRaises(ValueError):
                classifier.scores(np.zeros(256))

    def test_boundaries(self):
        c = dict(start=1, end=9, cands=dict(wl="", qa="はい", pk="そうです。"))
        self.assertTrue(review.short_candidate(c))
        for change in [dict(end=9.01), dict(end=1), dict(cands=dict(wl="", qa="はい")),
                       dict(cands=dict(wl="", qa="", pk="")), dict(cands=dict(c["cands"], wl="明日は晴れ"))]:
            self.assertFalse(review.short_candidate(dict(c, **change)))
        model = Mock()
        for speech, noise, expected in [(.199, .03, "cough"), (.2, .7, None), (.1, .029, None)]:
            model.scores.return_value = (speech, noise)
            self.assertEqual(review.cough_reason(None, model), expected)

    def exercise(self, mode):
        with tempfile.TemporaryDirectory() as tmp:
            folder = Path(tmp)
            if mode != "absent":
                (folder / sound_events.MODEL).touch()
            chunks = [dict(start=0, end=2, cands=dict(wl="赤", qa="青", pk="黄")),
                      dict(start=2, end=8, cands=dict(wl="はい", qa="はい", pk="はい"))]
            for i in range(2):
                with wave.open(str(folder / f"{i:05d}.wav"), "wb") as w:
                    w.setparams((1, 2, 16000, 0, "NONE", ""))
                    w.writeframes(bytes(32000))
            detector = Mock()
            detector.speech.return_value = False
            log = io.StringIO()
            dictionary = Mock()
            dictionary.Dictionary.return_value.tokenizer.return_value = Characters()
            with (patch.dict("sys.modules", sudachipy=Mock(dictionary=dictionary)),
                  patch("fire_vad.Detector", return_value=detector),
                  patch.object(sound_events, "Classifier") as events,
                  contextlib.redirect_stderr(log)):
                events.return_value.scores.return_value = (.01, .8)
                if mode == "failure":
                    events.return_value.scores.side_effect = ValueError("secret")
                review.mark(chunks, {"wl": {"00001"} if mode == "missed" else set()}, folder, folder, "cpu")
            self.assertNotIn("secret", log.getvalue())
            self.assertEqual(chunks[0]["review"], "disagreement")
            self.assertEqual(chunks[1].get("review"), "cough" if mode == "ok" else None)
            self.assertEqual(events.return_value.scores.call_count, int(mode in ("ok", "failure")))

    def test_only_add_marks_and_fall_back_on_failure(self):
        for mode in ("ok", "failure", "absent", "missed"):
            with self.subTest(mode=mode):
                self.exercise(mode)
