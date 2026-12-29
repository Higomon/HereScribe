"""読み上げと人工の雑音で無音の誤認識を測る。録音の指定は受け付けない。

    python -IB tools/check_silence.py --model ローカルモデル名 [--enhanced]

テキスト自体は出力しない。1時間のうち、5分ごとに2発言と声のない雑音を置く。
"""

import argparse
from difflib import SequenceMatcher
import json
import os
from pathlib import Path
import sys
import tempfile
import time
import wave

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "app"))
import asr
import clear_voice
import dropped
import ollama
import selftest
import system
import worker

RATE = asr.RATE
PERIOD = 300
PERIODS = 12
LEVELS = (0, -24, -36, -45)


def sample(folder, source):
    lines = selftest.SPEECH["ja"][0].rstrip("。").split("。")
    speech, truth = [], []
    for i, text in enumerate(lines):
        sound = folder / f"say{i}"
        if not system.say(text + "。", "ja", sound):
            raise SystemExit("日本語の読み上げ音声が必要です。")
        speech.append(asr.decode(sound, folder / f"say{i}.pcm").astype(float))
    rng = np.random.default_rng(5093)
    with wave.open(str(source), "wb") as out:
        out.setparams((1, 2, RATE, 0, "NONE", ""))
        for n in range(PERIODS):
            audio = np.zeros(PERIOD * RATE, dtype=np.float32)
            start = 9 * RATE
            for i, signal in enumerate(speech):
                level = LEVELS[(n + i) % len(LEVELS)]
                end = start + len(signal)
                truth.append((n * PERIOD + start / RATE, n * PERIOD + end / RATE, level, lines[i]))
                audio[start:end] = signal * 10**(level / 20) + rng.normal(0, (0, 1, 4)[n // 4], len(signal))
                start = end + (4, 6, 8, 9, 12, 17)[n % 6] * RATE
            # 周期的な機械音、微小な広帯域雑音、完全な無音を別々に置く。
            t = np.arange(12 * RATE) / RATE
            hum = (120, 260, 500)[n // 4] * np.sin(t * 2 * np.pi * (110, 155, 190, 235)[n % 4])
            audio[80 * RATE : 92 * RATE] = hum * np.cos((9 + n % 5) * t)**12 + rng.normal(0, 10, len(t))
            audio[120 * RATE : 210 * RATE] = rng.normal(0, 6, 90 * RATE)
            out.writeframes(audio.astype("<i2").tobytes())
    return truth


def plain(text):
    return dropped.plain(text)[0].replace("三時", "3時").replace("打合せ", "打ち合わせ")


def score(rows, truth):
    silent, false, affected = 0, 0, set()
    per_level = {db: 0 for db in LEVELS}
    for c in rows:
        if not any(a < c["end"] and b > c["start"] for a, b, _, _ in truth):
            silent += 1
            if plain(c["text"]):
                false += 1
                affected.add(int(c["start"] // PERIOD))
    for a, b, db, line in truth:
        actual = "".join(c["text"] for c in rows if a < c["end"] and b > c["start"])
        per_level[db] += int(plain(line) in plain(actual))
    # 発声と同じ断片の末尾に余計な文字が付いても分かるように、5 分ごとに全文でも比べる。
    exact, inserted = 0, 0
    for n in range(PERIODS):
        want = "".join(plain(line) for a, _, _, line in truth if int(a // PERIOD) == n)
        got = "".join(plain(c["text"]) for c in rows if int(c["start"] // PERIOD) == n)
        exact += int(want == got)
        for _, a, b, x, y in SequenceMatcher(None, want, got, autojunk=False).get_opcodes():
            inserted += max(0, y - x - (b - a))
    return dict(silent_chunks=silent, false_chunks=false, periods_with_false_speech=len(affected),
                exact_periods=exact, extra_characters=inserted, matched_sentences=sum(per_level.values()),
                matched_by_dB=per_level)


def run(folder, model, enhanced):
    src = folder / "test.wav"
    truth = sample(folder, src)
    start = time.monotonic()
    if enhanced:
        clear_voice.make(src, folder / "clear.m4a")
        src = folder / "clear.m4a"

    def progress(stage, done, total):
        if done == 0:
            print(stage, total, file=sys.stderr, flush=True)

    ollama.ensure_local(model)
    ollama.release(model)
    r = asr.recognize(src, folder, worker.ENGINES["ja"], progress)
    if r["failed_engines"] or r["unheard"]:
        raise RuntimeError("認識器の処理が完了しませんでした。")
    q = asr.correct(r, model, progress)
    if q["uncorrected"]:
        raise RuntimeError("校正できなかった区間があります。")
    print(json.dumps(dict(
        enhanced=enhanced, model=model, duration=r["duration"], sentence_count=len(truth), periods=PERIODS,
        asr_seconds=round(sum(c["end"] - c["start"] for c in r["chunks"]), 2),
        chunks=len(r["chunks"]), flags=sum(len(c["gaps"]) for c in q["chunks"]),
        whisper=score([dict(c, text=c["cands"]["wl"]) for c in r["chunks"]], truth),
        corrected=score(q["chunks"], truth), elapsed=round(time.monotonic() - start, 1),
    ), ensure_ascii=False), flush=True)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--model", required=True)
    parser.add_argument("--enhanced", action="store_true")
    args = parser.parse_args()
    os.environ.update(HF_HUB_OFFLINE="1", TRANSFORMERS_OFFLINE="1", HF_HUB_DISABLE_TELEMETRY="1")
    with tempfile.TemporaryDirectory(prefix="herescribe-silence-") as name:
        run(Path(name), args.model, args.enhanced)
