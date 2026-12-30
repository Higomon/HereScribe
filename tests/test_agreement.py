"""日本語の照合試験。外部モデルや録音を使わない。"""

import itertools
import math
from types import SimpleNamespace
import unittest
from unittest.mock import Mock

import numpy as np

from . import support  # noqa: F401  テスト専用の設定を先に読み込む
from tools import check_agreement as check


class Characters:
    def tokenize(self, text):
        return [SimpleNamespace(surface=lambda c=c: c, reading_form=lambda c=c: c) for c in text]


def words(text):
    return check.tokens(Characters(), text)


class Agreement(unittest.TestCase):
    def test_edit_distance_counts_insertions_and_deletions(self):
        for a, b, cost in (("明日は", "明日も", 1), ("", "来週", 2), ("来年です", "来年", 2)):
            self.assertEqual(check.distance(a, b), cost)
            self.assertEqual(check.distance(b, a), cost)

    def test_missing_words_and_insertions(self):
        for order in itertools.permutations(["来週火曜です", "来週火曜", "火曜です"]):
            self.assertEqual(check.rover([words(s) for s in order]), "来週火曜です")
        self.assertEqual(check.rover([words("来週"), words("来週末"), words("")]), "来週")
        self.assertEqual(check.rover([[], [], words("ご案内")]), "")
        self.assertEqual(check.rover([words("朝"), words("昼"), words("夜")]), "")

    def test_reading_vote_and_display_form(self):
        self.assertEqual(check.rover([[("アス", s)] for s in ("あす", "明日", "明日")]), "明日")
        self.assertEqual(check.rover([words("はい。"), words("はい"), []]), "はい")
        self.assertEqual(check.rover([words("またまた"), words("またまた"), words("また")]), "またまた")

    def test_ctc_sums_paths_and_requires_blank_between_repetitions(self):
        try:
            import torch
        except ImportError:
            self.skipTest("CTC の計算には PyTorch が必要")
        frames = torch.tensor([[0.3, 0.6, 0.1], [0.5, 0.4, 0.1]]).log()
        ev = check.Evidence(frames, {"<pad>": 0, "あ": 1, "|": 2})
        self.assertAlmostEqual(ev.gain("あ"), math.log((0.6 * 0.5 + 0.3 * 0.4 + 0.6 * 0.4) / 0.15), places=5)
        for s in ("", "い", "ああ"):
            self.assertEqual(ev.gain(s), -math.inf)

    def test_do_not_double_count_retry_or_missing_models(self):
        phrase = dict(wl="火曜", qa="", pk="")
        chunk = dict(weak=True, cands=phrase, retry=phrase)
        self.assertEqual(check.choose(chunk, Characters(), "rover"), "")
        self.assertIsNone(check.choose(dict(weak=True, cands={"wl": "火曜"}), Characters(), "both"))

    def test_do_not_overwrite_a_kept_sentence_with_an_excerpt(self):
        chunk = dict(cands=dict(wl="", qa="明日は休み", pk="明日は"))
        self.assertEqual(check.choose(chunk, Characters(), "rover"), "明日は")
        self.assertIsNone(check.choose(chunk, Characters(), "guarded", Mock()))

    def test_acoustic_threshold_and_voting_are_separate(self):
        chunk = dict(weak=True, cands=dict(wl="", qa="赤い車", pk="車です"))
        ev = Mock()
        ev.score.return_value = 1.9
        self.assertEqual(check.choose(chunk, Characters(), "both", ev), "")
        ev.score.return_value = 2
        self.assertEqual(check.choose(chunk, Characters(), "both", ev), "車")
        self.assertEqual(check.choose(chunk, Characters(), "guarded", ev), "車")
        self.assertIsNone(check.choose(chunk, Characters(), "base"))

    def test_only_score_ambiguous_passages_once(self):
        source = dict(cands=dict(wl="朝", qa="朝", pk="朝"), start=0, end=1)
        quiet = dict(cands=dict(wl="", qa="昼", pk="夜"), start=1, end=2)
        audio = np.zeros(2 * check.RATE, np.int16)
        model = Mock()
        model.frames.return_value = np.zeros((2, 1))
        model.vocab = {"<pad>": 0}
        baseline = [dict(text="朝。"), dict(text="夕方。")]
        result, count, _ = check.compare([source, quiet], baseline, audio, Characters(), model)
        self.assertEqual((count, model.frames.call_count), (1, 1))
        self.assertEqual(result["base"], baseline)
        self.assertEqual(result["rover"][1]["text"], "")
        self.assertEqual(baseline[1]["text"], "夕方。")


class Review(unittest.TestCase):
    def setUp(self):
        import speech_review
        self.review = speech_review
        self.short = dict(start=0, end=2, weak=True, cands=dict(wl="", qa="はい", pk="はい"))
        self.split = dict(start=1, end=2, cands=dict(wl="朝", qa="昼", pk="夜"))
        self.audio = np.array([-32768, 0, 120], dtype=np.int16)

    def reason(self, chunk, score, speech=(False, False)):
        evidence, detector = Mock(), Mock()
        evidence.score.return_value = score
        detector.speech.side_effect = speech
        return self.review.reason(chunk, Characters(), evidence, self.audio, detector)

    def test_score_boundaries_and_unscorable_words(self):
        for score, expected in [(-0.1, "weak_audio"), (0, "short_reply"), (3.99, "short_reply"),
                                (4, None), (-math.inf, None), (math.nan, None)]:
            with self.subTest(score=score):
                self.assertEqual(self.reason(self.short, score), expected)
        for s in ("はい", "明日です"):
            all_agree = dict(self.short, cands=dict(wl=s, qa=s, pk=s))
            self.assertIsNone(self.reason(all_agree, 2))
        self.assertIsNone(self.reason(dict(self.short, weak=False), -1))

    def test_check_for_speech_at_two_levels(self):
        before = self.audio.copy()
        for a, b in itertools.product([True, False], repeat=2):
            self.assertEqual(self.reason(self.split, 0, (a, b)), None if a and b else "disagreement")
            self.assertEqual(self.reason(self.short, -1, (a, b)), None if a or b else "weak_audio")
            self.assertEqual(self.reason(self.short, 2, (a, b)), None if a or b else "short_reply")
        np.testing.assert_array_equal(before, self.audio)

    def test_retry_is_not_an_independent_vote(self):
        retry = dict(wl="朝", qa="夜", pk="昼")
        self.assertEqual(self.reason(dict(self.split, retry=retry), 1), "disagreement")
        self.assertIsNone(self.reason(dict(self.split, retry=dict(retry, qa="朝")), 1))

    def test_skip_incomplete_empty_and_long_passages(self):
        for chunk in (dict(self.short, cands=dict(wl="", qa="はい")),
                      dict(self.short, cands=dict(wl="", qa="", pk="")),
                      dict(self.split, end=5.01)):
            self.assertFalse(self.review.needs_review(chunk))
        self.assertTrue(self.review.needs_review(dict(self.split, end=5)))
        self.assertIsNone(self.reason(dict(self.split, cands=dict(wl="朝", qa="昼", pk="".join(chr(0x4e00+i) for i in range(241)))), 1))

    def test_missing_engine_or_models_cannot_mark_anything(self):
        models = Mock()
        self.review.mark([self.short], {"wl": {"00000"}}, None, models, "cpu")
        models.is_dir.assert_not_called()
        from pathlib import Path
        models.is_dir.return_value = False
        self.review.mark([self.short], {}, Path("."), models, "cpu")
        self.assertNotIn("review", self.short)

    def test_models_failing_do_not_change_recognition(self):
        import contextlib
        import io
        from pathlib import Path
        from unittest.mock import patch
        log = io.StringIO()
        with patch("fire_vad.Detector", side_effect=ValueError("secret")), contextlib.redirect_stderr(log):
            self.review.mark([self.short], {}, Path("."), Path("."), "cpu")
        self.assertIn("誤認識の確認を省略", log.getvalue())
        self.assertNotIn("secret", log.getvalue())
        self.assertNotIn("review", self.short)

    def test_measurement_counts_only_nonempty_intervals_and_obeys_boundaries(self):
        # 最初の区間だけが発話と重なる。発話が終わった時刻から始まる区間は無音。
        chunks = [dict(self.split, start=i, end=i+1) for i in range(4)]
        baseline = [dict(text=t) for t in ("朝", "昼", "夜", "")]
        detector, model = Mock(), Mock()
        detector.speech.side_effect = [False, False, False, False, True, True]
        result = check.warnings(chunks, baseline, np.zeros(4 * check.RATE, np.int16),
                                [(0, 1, "朝", 0)], Characters(), model, detector)
        self.assertEqual(result, dict(no_speech=2, detected=1, missed=1, false_alarms=1))
        model.frames.assert_not_called()

    def test_marks_only_propagate_with_text(self):
        import asr
        chunks = [self.short, dict(self.short, cands=dict(wl="", qa="", pk=""))]
        def correct(rows):
            return asr.correct(dict(chunks=rows, engines=["wl", "qa", "pk"]), None, Mock())["chunks"]
        original = correct(chunks)
        marked = correct([dict(c, review="short_reply") for c in chunks])
        self.assertEqual(marked[0].pop("review"), "short_reply")
        self.assertEqual(marked, original)
