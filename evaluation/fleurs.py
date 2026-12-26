"""公開されている音声（Google FLEURS、CC BY 4.0）で認識の精度を測る。

    python evaluation/fleurs.py ja FLEURSのフォルダ [文の数 [とばす文の数 [まとめるAI …]]]

フォルダには data/ja_jp（英語は data/en_us）の test.tsv と audio/test.tar.gz を置く。取り寄せは自分で行う。
文の番号が小さい順に 1 文 1 回ずつ選び、0.8 秒の無音をはさんで 1 本の録音にし、アプリと同じ処理に通す。
"""

import csv
from pathlib import Path
import sys
import tarfile
import tempfile
import time
import wave

HERE = Path(__file__).resolve().parent
sys.path[:0] = [str(HERE), str(HERE.parent / "app")]
import numpy as np
import asr
import ollama
import score
import subprocess
import config
import worker

RATE = 16000


def pick(folder, count, skip=0):
    rows = {}
    with (folder / "test.tsv").open(encoding="utf-8") as f:
        for row in csv.reader(f, delimiter="\t", quoting=csv.QUOTE_NONE):
            rows.setdefault(int(row[0]), (row[1], row[2]))
    return [rows[k] for k in sorted(rows)][skip : skip + count]


def read(folder, names):
    found = {}
    with tarfile.open(folder / "test.tar.gz") as tar:
        for item in tar:
            name = Path(item.name).name
            if item.isfile() and name in names:
                found[name] = tar.extractfile(item).read()
    return found


def samples(data):
    done = subprocess.run(
        [config.FFMPEG, "-v", "error", "-i", "pipe:0", "-ac", "1", "-ar", str(RATE), "-f", "s16le", "-"],
        input=data,
        capture_output=True,
        check=True,
    )
    return np.frombuffer(done.stdout, dtype="<i2")


def main(language, folder, count=100, skip=0, *models):
    rows = pick(Path(folder), int(count), int(skip))
    audio = read(Path(folder), {name for name, _ in rows})
    gap = np.zeros(int(RATE * 0.8), dtype="<i2")
    sound = np.concatenate([x for name, _ in rows for x in (samples(audio[name]), gap)])
    truth = "\n".join(text for _, text in rows)
    measure = score.wer if language == "en" else score.cer
    models, quiet = models or [ollama.default()], lambda *a: None
    print(len(rows), "文", round(len(sound) / RATE / 60, 1), "分", flush=True)
    with tempfile.TemporaryDirectory() as work:
        work = Path(work)
        source = work / "in.wav"
        with wave.open(str(source), "wb") as w:
            w.setnchannels(1)
            w.setsampwidth(2)
            w.setframerate(RATE)
            w.writeframes(sound.tobytes())
        start = time.monotonic()
        heard = asr.recognize(source, work, worker.ENGINES[language], quiet, language)
        print("認識", round(time.monotonic() - start), "秒")
    for name in heard["engines"]:
        text = "\n".join(c["cands"].get(name, "") for c in heard["chunks"])
        print(asr.LABELS[name], measure(truth, text), flush=True)
    for model in models:
        ollama.generate(model, "OK")  # 読み込みの時間を除く
        start = time.monotonic()
        final = asr.correct(heard, model, quiet, None)
        seconds = (time.monotonic() - start) / len(final["chunks"])
        text = "\n".join(c["text"] for c in final["chunks"])
        print(model, measure(truth, text), f"1区間 {seconds:.1f}秒 戻した区間 {final['uncorrected']}", flush=True)


if __name__ == "__main__":
    main(*sys.argv[1:])
