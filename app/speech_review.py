"""日本語の認識結果を照合し、録音で確認する区間だけに印を付ける。本文は変更しない。"""

import json
import sys
import unicodedata
import wave

import numpy as np

import asr

MODEL = "review-ja"
ALIGNMENT_HASHES = {
    "config.json": "552b8c8c85c54a761899eb94b5eb3d58166e769df8e26cf515ab9da695772cd7",
    "preprocessor_config.json": "c403ce09975b90dff0dd8302c42d422e9de1f166cd7772df23490069893cb0cf",
    "vocab.json": "9ffedf9c2da2617b01c4227a4db875d2dfd4e8c31fb9a13182d03c3280679ffe",
    "pytorch_model.bin": "4f6821dcd79770fcd4c11487c4ee5c040b3a7e1863425224014ba5ea8fbc1b67",
}


def plain(text):
    return asr.dropped.plain(unicodedata.normalize("NFKC", text))[0]


def tokens(tokenizer, text):
    """単語の比較には読みを、投票後の出力には元の表記を使う。"""
    words = []
    for word in tokenizer.tokenize(unicodedata.normalize("NFKC", text)):
        if plain(word.surface()):
            words.append((word.reading_form() or word.surface(), word.surface()))
    return words


def align(columns, words):
    """既存の単語列の各位置に新しい認識器の単語を編集距離で合わせる。"""
    # 置換の費用を挿入＋削除とそろえ、前半・後半しかない候補でも共通の語を優先する。
    def penalty(i, j):
        return 0 if words[j][0] in columns[i] else 2

    n, m = len(columns), len(words)
    cost = [list(range(m + 1))]
    for i in range(1, n + 1):
        row = [i]
        for j in range(1, m + 1):
            row.append(min(cost[-1][j-1] + penalty(i-1, j-1), cost[-1][j] + 1, row[-1] + 1))
        cost.append(row)
    out = []
    while n or m:
        if n and m and cost[n][m] == cost[n-1][m-1] + penalty(n-1, m-1):
            n, m = n - 1, m - 1
            col = columns[n]
            reading, surface = words[m]
            col.setdefault(reading, []).append(surface)
        elif n and cost[n][m] == cost[n-1][m] + 1:
            n -= 1
            col = columns[n]
        else:
            m -= 1
            reading, surface = words[m]
            col = {reading: [surface]}
        out.append(col)
    return out[::-1]


def rover(systems):
    """ROVER の簡易版。各位置で同じ読みを 2 票以上得た語だけ残す。"""
    columns = []
    for words in systems:
        columns = align(columns, words)
    result = []
    for col in columns:
        votes = max(col.values(), key=len)
        if len(votes) >= 2:
            result.append(max(votes, key=votes.count))
    return "".join(result)


class Acoustic:
    def __init__(self, folder, device):
        from transformers import Wav2Vec2ForCTC
        from download import matches

        if not all(matches(folder / name, sha) for name, sha in ALIGNMENT_HASHES.items()):
            raise ValueError("照合用モデルのファイルが想定と違います。")
        self.vocab = json.loads((folder / "vocab.json").read_text(encoding="utf-8"))
        self.device = device
        self.model = Wav2Vec2ForCTC.from_pretrained(
            str(folder), local_files_only=True, use_safetensors=False, weights_only=True,
        ).eval().to(device)

    def frames(self, pcm):
        import torch

        signal = pcm.astype(np.float32) / 32768
        signal = (signal - signal.mean()) / np.sqrt(signal.var() + 1e-7)
        with torch.inference_mode():
            return self.model(torch.from_numpy(signal[None]).to(self.device)).logits[0].cpu().log_softmax(-1)


class Evidence:
    """指定した文字列の全 CTC 経路を合計。空列との対数尤度差を 1 文字あたりで比べる。"""
    def __init__(self, frames, vocab):
        self.frames, self.vocab = frames, vocab
        self.blank = frames[:, vocab["<pad>"]].sum().item()

    def gain(self, text):
        import torch

        if not text or not all(ch in self.vocab for ch in text):
            return -float("inf")
        ids = [self.vocab[ch] for ch in text]
        # 学習時に末尾の単語区切りを伴う場合も許す。
        def logp(target):
            loss = torch.nn.functional.ctc_loss(
                self.frames[:, None], torch.tensor(target), [len(self.frames)], [len(target)],
                blank=self.vocab["<pad>"], reduction="sum",
            )
            return -loss.item()
        return (max(logp(ids), logp(ids + [self.vocab["|"]])) - self.blank) / len(ids)

    def score(self, text, words):
        kana = "".join(r for r, _ in words)
        hiragana = "".join(chr(ord(c) - 96) if "ァ" <= c <= "ヶ" else c for c in kana)
        return max(self.gain(plain(text)), self.gain(hiragana))


def sources(chunk):
    """再認識と初回は同じ認識器の出力なので別々に判定する。"""
    for cands in (chunk.get("retry"), chunk["cands"]):
        if cands is not None:
            yield asr.candidates(dict(cands=cands))


def uncertain(chunk):
    base = asr.candidates(chunk)
    return (chunk.get("weak") or not base.get("wl")) and all(k in base for k in ("wl", "qa", "pk"))


def needs_review(chunk):
    # 咳払いは通常の感度でも発声と判定され、Whisper も文字を付けることがある。
    if not all(k in chunk["cands"] for k in ("wl", "qa", "pk")):
        return False
    if chunk["end"] - chunk["start"] > 4 and not uncertain(chunk):
        return False
    return any(plain(text) for text in asr.candidates(chunk).values())


def short_candidate(chunk):
    """発話と物音が混在する長い区間や、認識器が欠けた区間を除く。"""
    if not 0 < chunk["end"] - chunk["start"] <= 8:
        return False
    base = asr.candidates(chunk)
    if not all(k in base for k in ("wl", "qa", "pk")):
        return False
    return 0 < max(len(plain(text)) for text in base.values()) <= 4


def cough_reason(pcm, classifier):
    voice, cough = classifier.scores(pcm)
    return "cough" if voice < 0.2 and cough >= 0.03 else None


def reason(chunk, tokenizer, evidence, pcm, detector):
    """不一致と音声の裏付け不足を区別する。再認識と初回は別々に投票する。"""
    base = asr.candidates(chunk)
    if not needs_review(chunk):
        return None
    seen, score = False, -float("inf")
    for group in sources(chunk):
        if any(len(t) > 240 for t in group.values()):
            # 長すぎる候補を途中で切って判定しない。
            return None
        voted = rover([tokens(tokenizer, group[k]) for k in ("wl", "qa", "pk")])
        if not voted:
            continue
        if not chunk.get("weak"):
            return None
        seen = True
        score = max(score, evidence.score(voted, tokens(tokenizer, voted)))
    if not seen:
        mark = "disagreement"
    elif not np.isfinite(score):
        # 辞書にない文字や時刻を対応付けられない文字には点を付けられない。
        return None
    elif score < 0:
        mark = "weak_audio"
    elif not base["wl"] and max(len(plain(t)) for t in base.values()) <= 2 and score < 4:
        mark = "short_reply"
    else:
        return None
    original = detector.speech(pcm)
    level = pcm.astype(np.float32)
    level *= 16000 / max(1.0, float(np.abs(level).max()))
    normalized = detector.speech(level)
    # 一致した語があれば、どちらかで声が確認できたときに警告を控える。
    protected = (original and normalized) if mark == "disagreement" else (original or normalized)
    return None if protected else mark


def mark(chunks, missed, pieces, models, device):
    """元の 16 kHz 音声が残る間に確認する。追加の処理が失敗しても本文を残す。"""
    try:
        targets = []
        for i, chunk in enumerate(chunks):
            key = f"{i:05d}"
            if any(key in errors for errors in missed.values()):
                continue
            if needs_review(chunk) or short_candidate(chunk):
                targets.append((chunk, pieces / f"{key}.wav"))
        if not targets or not models.is_dir():
            return
        from sudachipy import dictionary
        from fire_vad import Detector
        import sound_events

        tokenizer = dictionary.Dictionary().tokenizer()
        detector = Detector(models / "vad")
        acoustic = None
        events = None
        check_events = (models / sound_events.MODEL).is_file()
        marks = []
        for chunk, path in targets:
            with wave.open(str(path), "rb") as stream:
                pcm = np.frombuffer(stream.readframes(stream.getnframes()), dtype="<i2")
            evidence = None
            if chunk.get("weak"):
                if acoustic is None:
                    acoustic = Acoustic(models, device)
                evidence = Evidence(acoustic.frames(pcm), acoustic.vocab)
            label = reason(chunk, tokenizer, evidence, pcm, detector)
            # 発話スコアが高い咳払いもある。既存の印は消さず、見逃しだけを補う。
            if not label and check_events and short_candidate(chunk):
                try:
                    if events is None:
                        events = sound_events.Classifier(models)
                    label = cough_reason(pcm, events)
                except Exception as exc:
                    check_events = False
                    print("咳の確認を省略:", type(exc).__name__, file=sys.stderr, flush=True)
            if label:
                marks.append((chunk, label))
    except Exception as exc:
        print("誤認識の確認を省略:", type(exc).__name__, file=sys.stderr, flush=True)
        return
    for chunk, label in marks:
        chunk["review"] = label
