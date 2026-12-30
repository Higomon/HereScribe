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
