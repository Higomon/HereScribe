"""日本語の CTC 照合と ROVER 方式の比較試験。試験用の音声を生成し、集計結果のみを表示する。"""

import argparse
import json
import os
from pathlib import Path
import sys
import tempfile
import time
import unicodedata
import wave

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / "tools"), str(ROOT / "app")]
import asr
import check_silence as cs
import ollama
import worker

RATE = asr.RATE
STRESS = (
    "はい", "いいえ", "違います", "変更しません", "来月に延期します", "資料を印刷してください",
    "明日は休みです", "予約は取り消さないでください", "受付は駅の北口です", "ご連絡をお待ちしています",
    "ありがとうございます", "新しい住所を確認します",
)
BLIND = (
    "もしもし", "大丈夫です", "お願いします", "まだ決めていません", "今週は出張です", "支払いは来月になります",
    "ここで待ってください", "打ち合わせは中止しません", "正面の入り口で集合です", "予備の鍵を探しています",
    "お疲れさまでした", "青い封筒を送ります",
)
cs.CASES.update(stress=(20, 48), blind=(20, 48))


def stress(folder, path, blind=False):
    """4 段階の音量で、未使用の 12 文と独立した機械音を配置する。"""
    rng = np.random.default_rng(7492 if blind else 3841)
    lines = BLIND if blind else STRESS
    voiced = cs.spoken(folder, lines)
    truth = []
    t = np.arange(5 * RATE) / RATE
    with wave.open(str(path), "wb") as f:
        f.setparams((1, 2, RATE, 0, "NONE", ""))
        for db in ((-12, -32, -46, -52) if blind else (0, -24, -42, -54)):
            for line, sound in zip(lines, voiced):
                audio = rng.normal(0, 3, 20 * RATE)
                start = len(truth) * 20 + 2
                truth.append((start, start + len(sound) / RATE, db, line))
                audio[2 * RATE:2 * RATE + len(sound)] += sound * 10 ** (db / 20)
                freq = rng.uniform(80, 420)
                buzz = np.sin(2 * np.pi * freq * t) * np.cos(np.pi * rng.uniform(1, 7) * t) ** 16
                audio[10 * RATE:15 * RATE] += buzz * rng.uniform(120, 800)
                f.writeframes(audio.clip(-32768, 32767).astype("<i2").tobytes())
    return truth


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
        import torch
        from transformers import Wav2Vec2ForCTC
        from download import matches
        from fetch_models import ALIGNMENT_HASHES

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


def choose(chunk, tokenizer, mode, evidence=None, threshold=2.0):
    """判定区間の出力。None は既存の校正結果を使う。空文字は除外する。"""
    if mode not in MODES:
        raise ValueError(mode)
    if not uncertain(chunk) or mode == "base":
        return None
    base = asr.candidates(chunk)
    if mode == "ctc":
        candidates = []
        for group in sources(chunk):
            for text in group.values():
                if plain(text) and len(text) <= 240:
                    candidates.append((evidence.score(text, tokens(tokenizer, text)), text))
        gain, best = max(candidates, default=(-float("inf"), ""))
        if gain < threshold:
            return ""
        return None if any(base.values()) else best

    for group in sources(chunk):
        systems = [tokens(tokenizer, group[k][:240]) for k in ("wl", "qa", "pk")]
        voted = rover(systems)
        if not voted:
            continue
        if mode == "guarded":
            # すでに採用した文を部分一致の語句で上書きしない。
            if any(base.values()):
                if not chunk.get("weak") or evidence.score(voted, tokens(tokenizer, voted)) >= 0:
                    return None
                continue
            if evidence.score(voted, tokens(tokenizer, voted)) < threshold:
                continue
        if mode == "both" and evidence.score(voted, tokens(tokenizer, voted)) < threshold:
            continue
        return voted
    return ""


MODES = ("base", "ctc", "rover", "both", "guarded")


def compare(chunks, baseline, signal, tokenizer, acoustic, threshold=2.0):
    """校正を一度だけ行った同じ結果に対し、対象区間だけを差し替える。"""
    if len(chunks) != len(baseline):
        raise ValueError("認識区間の数が違います。")
    results = {mode: [] for mode in MODES}
    elapsed = dict.fromkeys(MODES, 0.0)
    count, inference = 0, 0.0
    for chunk, row in zip(chunks, baseline):
        evidence = None
        if uncertain(chunk):
            count += 1
            start = time.monotonic()
            pcm = signal[round(chunk["start"] * RATE):round(chunk["end"] * RATE)]
            evidence = Evidence(acoustic.frames(pcm), acoustic.vocab)
            inference += time.monotonic() - start
        for mode in MODES:
            start = time.monotonic()
            text = choose(chunk, tokenizer, mode, evidence, threshold)
            results[mode].append(row if text is None else dict(row, text=text))
            elapsed[mode] += time.monotonic() - start
    for mode in ("ctc", "both", "guarded"):
        elapsed[mode] += inference
    return results, count, elapsed


def distance(a, b):
    """文字の置換、削除、挿入の最小合計。"""
    row = list(range(len(b) + 1))
    for i, x in enumerate(a):
        current = [i + 1]
        for j, y in enumerate(b):
            current.append(min(row[j] + (x != y), current[-1] + 1, row[j+1] + 1))
        row = current
    return row[-1]


def measure(rows, truth, case):
    result = cs.score(rows, truth, case)
    period, periods = cs.CASES[case]
    errors, size = 0, 0
    for i in range(periods):
        want = "".join(cs.plain(t) for a, _, _, t in truth if int(a // period) == i)
        got = "".join(cs.plain(c["text"]) for c in rows if int(c["start"] // period) == i)
        size += len(want)
        errors += distance(want, got)
    return dict(result, errors=errors, reference_chars=size)


def run(folder, case, model, tokenizer, acoustic, threshold):
    path = folder / "test.wav"
    if case == "hour":
        truth = cs.sample(folder, path)
    elif case in ("stress", "blind"):
        truth = stress(folder, path, case == "blind")
    else:
        truth = cs.varied(folder, path, case)
    ollama.ensure_local(model)
    start = time.monotonic()
    with cs.comparison("full"):
        r = asr.recognize(path, folder, worker.ENGINES["ja"], lambda *_: None)
    if r["failed_engines"] or r["unheard"] or any(
        json.loads(f.read_text(encoding="utf-8"))["failed"] for f in folder.glob("asr_*.json")
    ):
        raise RuntimeError("3 種類の認識器での処理が完了しませんでした。")
    corrected = asr.correct(r, model, lambda *_: None)
    seconds = time.monotonic() - start
    with wave.open(str(path), "rb") as source:
        signal = np.frombuffer(source.readframes(source.getnframes()), dtype="<i2")
    results, count, times = compare(r["chunks"], corrected["chunks"], signal, tokenizer, acoustic, threshold)
    return dict(case=case, seconds=round(seconds, 3), uncorrected=corrected["uncorrected"], reviewed=count,
                additional_seconds={k: round(v, 3) for k, v in times.items()},
                results={k: measure(rows, truth, case) for k, rows in results.items()})


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--models", type=Path, required=True, help="照合モデル専用のフォルダ")
    parser.add_argument("--prepare", action="store_true", help="固定したモデルの取り寄せだけを行う")
    parser.add_argument("--model", help="インストール済みの校正用モデル")
    parser.add_argument("--case", choices=(*cs.CASES, "all"), default="all")
    parser.add_argument("--threshold", type=float, default=2.0)
    parser.add_argument("--device", choices=("cpu", "mps", "cuda"), default="cpu")
    args = parser.parse_args()
    if args.prepare:
        from fetch_models import fetch_alignment
        fetch_alignment(args.models)
        return
    if not args.model:
        parser.error("--model を指定してください")
    os.environ.update(HF_HUB_OFFLINE="1", TRANSFORMERS_OFFLINE="1", HF_HUB_DISABLE_TELEMETRY="1")
    from sudachipy import dictionary
    start = time.monotonic()
    tokenizer = dictionary.Dictionary().tokenizer()
    acoustic = Acoustic(args.models, args.device)
    print(json.dumps(dict(load_seconds=round(time.monotonic() - start, 3), threshold=args.threshold)))
    for case in (cs.CASES if args.case == "all" else [args.case]):
        with tempfile.TemporaryDirectory(prefix="herescribe-compare-") as tmp:
            print(json.dumps(run(Path(tmp), case, args.model, tokenizer, acoustic, args.threshold)), flush=True)


if __name__ == "__main__":
    main()
