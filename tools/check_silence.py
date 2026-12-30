"""読み上げと人工の雑音で無音の誤認識を測る。録音の指定は受け付けない。

    python -IB tools/check_silence.py --model ローカルモデル名 [--enhanced] [--case hour|short|mixed]

テキスト自体は出力しない。hour は 1 時間、short は短い発言、mixed は別の発言と雑音を使う。
"""

import argparse
from contextlib import contextmanager, ExitStack
from difflib import SequenceMatcher
import json
import os
from pathlib import Path
import sys
import tempfile
import time
from unittest.mock import patch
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
CASES = {"hour": (300, 12), "short": (30, 18), "mixed": (30, 24)}


def spoken(folder, lines):
    speech = []
    for i, text in enumerate(lines):
        sound = folder / f"say{i}"
        if not system.say(text + "。", "ja", sound):
            raise SystemExit("日本語の読み上げ音声が必要です。")
        speech.append(asr.decode(sound, folder / f"say{i}.pcm").astype(float))
    return speech


def sample(folder, source):
    period, periods = CASES["hour"]
    levels = (0, -24, -36, -45)
    lines = selftest.SPEECH["ja"][0].rstrip("。").split("。")
    speech, truth = spoken(folder, lines), []
    rng = np.random.default_rng(5093)
    with wave.open(str(source), "wb") as out:
        out.setparams((1, 2, RATE, 0, "NONE", ""))
        for n in range(periods):
            audio = np.zeros(period * RATE, dtype=np.float32)
            start = 9 * RATE
            for i, signal in enumerate(speech):
                level = levels[(n + i) % len(levels)]
                end = start + len(signal)
                truth.append((n * period + start / RATE, n * period + end / RATE, level, lines[i]))
                audio[start:end] = signal * 10**(level / 20) + rng.normal(0, (0, 1, 4)[n // 4], len(signal))
                start = end + (4, 6, 8, 9, 12, 17)[n % 6] * RATE
            # 周期的な機械音、微小な広帯域雑音、完全な無音を別々に置く。
            t = np.arange(12 * RATE) / RATE
            hum = (120, 260, 500)[n // 4] * np.sin(t * 2 * np.pi * (110, 155, 190, 235)[n % 4])
            audio[80 * RATE : 92 * RATE] = hum * np.cos((9 + n % 5) * t)**12 + rng.normal(0, 10, len(t))
            audio[120 * RATE : 210 * RATE] = rng.normal(0, 6, 90 * RATE)
            out.writeframes(audio.astype("<i2").tobytes())
    return truth


def varied(folder, source, case):
    """短い発言と機械音。mixed は別の語句を使い、発言にも微小な雑音を重ねる。"""
    period, periods = CASES[case]
    if case == "short":
        lines = ["来週", "水曜日", "午後三時", "資料", "前の日", "送ってください"]
        levels, seed = (0, -32, -52), 656
    else:
        lines = ["打ち合わせ", "午後三時から始めます", "前の日までに", "水曜日の午後三時", "来週の打ち合わせ", "資料は前の日までに送ってください"]
        levels, seed = (0, -24, -36, -48), 8175
    assert all(line in selftest.SPEECH["ja"][0] for line in lines)
    speech, truth = spoken(folder, lines), []
    rng = np.random.default_rng(seed)
    with wave.open(str(source), "wb") as out:
        out.setparams((1, 2, RATE, 0, "NONE", ""))
        for n in range(periods):
            i = n % len(lines)
            db = levels[n // len(lines)]
            amp = 3 if case == "mixed" else (4 if db == -32 else 0)
            signal = speech[i] * 10**(db / 20) + rng.normal(0, amp, len(speech[i]))
            audio = np.zeros(period * RATE)
            audio[2 * RATE : 2 * RATE + len(signal)] = signal
            start = n * period + 2
            truth.append((start, start + len(signal) / RATE, db, lines[i]))
            t = np.arange(10 * RATE) / RATE
            f, pulse = rng.uniform(75, 380), rng.uniform(1.1, 6)
            hum = np.sin(t * 2 * np.pi * f) * np.cos(np.pi * pulse * t)**12
            if case == "mixed":
                if i % 3 == 1:
                    hum += 0.3 * np.sin(t * 4 * np.pi * f)
                elif i % 3 == 2:
                    hum = rng.normal(0, 1, len(t)) * np.cos(np.pi * pulse * t)**40
            audio[12 * RATE : 22 * RATE] = hum * rng.uniform(100, 900) + rng.normal(0, 15, len(t))
            out.writeframes(audio.astype("<i2").tobytes())
    return truth


def plain(text):
    return dropped.plain(text)[0].replace("三時", "3時").replace("打合せ", "打ち合わせ")


def score(rows, truth, case="hour"):
    period, periods = CASES[case]
    silent, false, affected = 0, 0, set()
    per_level = {db: 0 for _, _, db, _ in truth}
    for c in rows:
        if not any(a < c["end"] and b > c["start"] for a, b, _, _ in truth):
            silent += 1
            if plain(c["text"]):
                false += 1
                affected.add(int(c["start"] // period))
    for a, b, db, line in truth:
        actual = "".join(c["text"] for c in rows if a < c["end"] and b > c["start"])
        per_level[db] += int(plain(line) in plain(actual))
    # 発声と同じ断片の末尾に余計な文字が付いても分かるように、周期ごとに全文でも比べる。
    exact, inserted = 0, 0
    for n in range(periods):
        want = "".join(plain(line) for a, _, _, line in truth if int(a // period) == n)
        got = "".join(plain(c["text"]) for c in rows if int(c["start"] // period) == n)
        exact += int(want == got)
        for _, a, b, x, y in SequenceMatcher(None, want, got, autojunk=False).get_opcodes():
            inserted += max(0, y - x - (b - a))
    return dict(silent_chunks=silent, false_chunks=false, periods_with_false_speech=len(affected),
                exact_periods=exact, extra_characters=inserted, matched_sentences=sum(per_level.values()),
                matched_by_dB=per_level)


@contextmanager
def comparison(mode):
    """実験用の差し替えはこのプロセス内だけ。通常の処理には設定を追加しない。"""
    def vote_only(pending, folder, language):
        for chunk in pending.values():
            chunk["weak"] = True

    with ExitStack() as stack:
        if mode == "firered":
            from fire_vad import Detector
            Detector(asr.config.MODELS / "FireRedVAD")
        else:
            stack.enter_context(patch.object(asr, "review_speech", lambda *_: None))
        if mode == "before":
            stack.enter_context(patch.object(asr, "review_phantoms", lambda *_: None))
        if mode == "vote":
            stack.enter_context(patch.object(asr, "retry_louder", vote_only))
        yield


def run(folder, model, enhanced, case="hour", mode="full"):
    _, periods = CASES[case]
    src = folder / "test.wav"
    truth = sample(folder, src) if case == "hour" else varied(folder, src, case)
    start = time.monotonic()
    if enhanced:
        clear_voice.make(src, folder / "clear.m4a")
        src = folder / "clear.m4a"

    def progress(stage, done, total):
        if done == 0:
            print(stage, total, file=sys.stderr, flush=True)

    ollama.ensure_local(model)
    ollama.release(model)
    with comparison(mode):
        r = asr.recognize(src, folder, worker.ENGINES["ja"], progress)
    if r["failed_engines"] or r["unheard"] or any(
        json.loads(f.read_text(encoding="utf-8"))["failed"] for f in folder.glob("asr_*.json")
    ):
        raise RuntimeError("認識器の処理が完了しませんでした。")
    q = asr.correct(r, model, progress)
    if q["uncorrected"]:
        raise RuntimeError("校正できなかった区間があります。")
    print(json.dumps(dict(
        case=case, mode=mode, enhanced=enhanced, model=model, duration=r["duration"], sentence_count=len(truth), periods=periods,
        asr_seconds=round(sum(c["end"] - c["start"] for c in r["chunks"]), 2),
        restored=sum(bool(c.get("confirmed_by_firered")) for c in r["chunks"]),
        retries=sum("retry" in c for c in r["chunks"]), chunks=len(r["chunks"]), flags=sum(len(c["gaps"]) for c in q["chunks"]),
        # 本文に入れず、ノートの「本文に入れなかった音」に残した区間。spoken は、読み上げと重なるもの。
        omitted=sum("omitted" in c for c in q["chunks"]),
        omitted_spoken=sum("omitted" in c and any(a < c["end"] and b > c["start"] for a, b, _, _ in truth) for c in q["chunks"]),
        whisper=score([dict(c, text=c["cands"]["wl"]) for c in r["chunks"]], truth, case),
        corrected=score(q["chunks"], truth, case), elapsed=round(time.monotonic() - start, 1),
    ), ensure_ascii=False), flush=True)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--model", required=True)
    parser.add_argument("--case", choices=CASES, default="hour")
    parser.add_argument("--mode", choices=("before", "vote", "full", "firered"), default="full")
    parser.add_argument("--enhanced", action="store_true")
    args = parser.parse_args()
    os.environ.update(HF_HUB_OFFLINE="1", TRANSFORMERS_OFFLINE="1", HF_HUB_DISABLE_TELEMETRY="1")
    with tempfile.TemporaryDirectory(prefix="herescribe-silence-") as name:
        run(Path(name), args.model, args.enhanced, args.case, args.mode)
