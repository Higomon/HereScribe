"""できた本文に、録音の時刻を割り当てる。文字は作らない。"""

import subprocess

import config
import engines
from asr import RATE


def read_audio(source):
    import numpy as np

    pcm = subprocess.check_output(
        [config.FFMPEG, "-nostdin", "-v", "error", *config.SAFE_INPUT]
        + ["-i", str(source), "-map", "0:a:0", "-ac", "1", "-ar", str(RATE), "-f", "s16le", "-"]
    )
    return np.frombuffer(pcm, "<i2")  # 長い録音に備え、小数に直すのは使う所だけにする


def align(audio, jobs, language="ja"):
    run = engines.aligner(language)
    signal = read_audio(audio)
    result = {}
    for start, end, text in jobs:
        if not 3 <= end - start <= 30:
            continue
        words = run(signal[int(start * RATE) : int(end * RATE)].astype("float32") / 32768, text)
        if not words or "".join(word for word, _, _ in words) != text:
            continue
        i = 0
        items = []
        for word, a, b in words:
            i += len(word)
            items.append([i, round(start + float(a), 2), round(start + float(b), 2)])
        result[str(start)] = items
    return result
