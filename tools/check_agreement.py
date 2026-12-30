"""日本語の CTC 照合と ROVER 方式の比較試験。試験用の音声を生成し、集計結果のみを表示する。"""

import argparse
import json
import os
from pathlib import Path
import sys
import tempfile
import time
import wave

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / "tools"), str(ROOT / "app")]
import asr
import check_silence as cs
import ollama
import speech_review
import worker
from speech_review import Acoustic, Evidence, plain, rover, sources, tokens, uncertain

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


def warnings(chunks, baseline, signal, truth, tokenizer, acoustic, detector, events=None):
    """本文が残った区間のうち、合成した発話と重ならない誤認識を数える。"""
    noise = detected = false_alarms = 0
    for chunk, row in zip(chunks, baseline, strict=True):
        if not plain(row["text"]):
            continue
        spoken = any(a < chunk["end"] and b > chunk["start"] for a, b, *_ in truth)
        noise += not spoken
        if not speech_review.needs_review(chunk) and not (events and speech_review.short_candidate(chunk)):
            continue
        pcm = signal[round(chunk["start"] * RATE):round(chunk["end"] * RATE)]
        evidence = Evidence(acoustic.frames(pcm), acoustic.vocab) if chunk.get("weak") else None
        label = speech_review.reason(chunk, tokenizer, evidence, pcm, detector)
        if not label and events and speech_review.short_candidate(chunk):
            label = speech_review.cough_reason(pcm, events)
        if label:
            detected += not spoken
            false_alarms += spoken
    return dict(no_speech=noise, detected=detected, missed=noise-detected, false_alarms=false_alarms)


def run(folder, case, model, tokenizer, acoustic, threshold, detector=None, events=None):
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
    report = dict(case=case, seconds=round(seconds, 3), uncorrected=corrected["uncorrected"], reviewed=count,
                  additional_seconds={k: round(v, 3) for k, v in times.items()},
                  results={k: measure(rows, truth, case) for k, rows in results.items()})
    if detector is not None:
        report["warnings"] = warnings(r["chunks"], corrected["chunks"], signal, truth, tokenizer, acoustic, detector, events)
    return report


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--models", type=Path, required=True, help="照合モデル専用のフォルダ")
    parser.add_argument("--prepare", action="store_true", help="固定したモデルの取り寄せだけを行う")
    parser.add_argument("--warnings", action="store_true", help="アプリでの誤認識の印も調べる。--prepare 時は発声判定モデルも取得")
    parser.add_argument("--model", help="インストール済みの校正用モデル")
    parser.add_argument("--case", choices=(*cs.CASES, "all"), default="all")
    parser.add_argument("--threshold", type=float, default=2.0)
    parser.add_argument("--device", choices=("cpu", "mps", "cuda"), default="cpu")
    args = parser.parse_args()
    if args.prepare:
        from fetch_models import fetch_alignment, fetch_events, fetch_firered
        fetch_alignment(args.models)
        if args.warnings:
            fetch_firered(args.models / "vad")
            fetch_events(args.models)
        return
    if not args.model:
        parser.error("--model を指定してください")
    os.environ.update(HF_HUB_OFFLINE="1", TRANSFORMERS_OFFLINE="1", HF_HUB_DISABLE_TELEMETRY="1")
    from sudachipy import dictionary
    start = time.monotonic()
    tokenizer = dictionary.Dictionary().tokenizer()
    acoustic = Acoustic(args.models, args.device)
    detector = events = None
    if args.warnings:
        from fire_vad import Detector
        from sound_events import Classifier
        detector = Detector(args.models / "vad")
        events = Classifier(args.models)
    print(json.dumps(dict(load_seconds=round(time.monotonic() - start, 3), threshold=args.threshold)))
    for case in (cs.CASES if args.case == "all" else [args.case]):
        with tempfile.TemporaryDirectory(prefix="herescribe-compare-") as tmp:
            print(json.dumps(run(Path(tmp), case, args.model, tokenizer, acoustic, args.threshold, detector, events)), flush=True)


if __name__ == "__main__":
    main()
