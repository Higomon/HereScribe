"""聞くための音を作る。背景の音を抑え、小さな声を聞き取れる大きさにそろえる。

    python clear_voice.py 録音 出力.m4a

元の録音は変えない。文字起こしには使わない。時刻は元の録音とそろう。進み具合（%）を標準出力に出す。
"""

from collections import deque
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
import queue
import subprocess
import sys

sys.path.insert(0, str(Path(__file__).resolve().parent))
import config
import resources
import system

MODEL = "dpdfnet8.onnx"
RATE = 16000
PIECE = 60 * RATE  # 1 回に処理する長さ
LEAD = 3 * RATE  # 直前の音も聞かせて、つなぎ目の音が変わらないようにする
TAIL = RATE // 5  # 続きの音も聞かせる。モデルは、渡した音の終わりの 40 ms を無音で返す
KEEP = 20  # 背景を下げる幅（dB）。全部は消さない。消し切ると、声まで欠けて不自然になる
# 低い振動を切る → 声の大きさをそろえる（無音に近い所は上げない）→ 音割れを防ぐ
LEVEL = "highpass=f=70,dynaudnorm=f=300:g=5:p=0.9:m=30:t=0.0008:r=0.15,alimiter=limit=0.9:level=0:latency=1"


def denoiser():
    import sherpa_onnx as so

    voice = so.OfflineSpeechDenoiserDpdfNetModelConfig(model=str(config.MODELS / MODEL), attenuation_limit_db=KEEP)
    return so.OfflineSpeechDenoiser(so.OfflineSpeechDenoiserConfig(model=so.OfflineSpeechDenoiserModelConfig(dpdfnet=voice, num_threads=1)))


def pieces(stream):
    """（手前の音, 本体, 続きの音）を順に渡す。"""
    import numpy as np

    lead, data = np.zeros(0, "<f4"), stream.read((PIECE + TAIL) * 4)
    while data:
        sound = np.frombuffer(data[: len(data) // 4 * 4], "<f4")
        body, tail = sound[:PIECE], sound[PIECE:]
        yield lead, body, np.pad(tail, (0, TAIL - len(tail)))
        lead, data = body[-LEAD:], data[PIECE * 4 :]
        if data:
            data += stream.read(PIECE * 4)


def cleaned(stream, workers):
    """背景を抑えた音を、録音の順に渡す。"""
    import numpy as np

    tools = queue.SimpleQueue()
    for _ in range(workers):
        tools.put(denoiser())

    def clean(lead, body, tail):
        tool = tools.get()
        try:
            out = np.asarray(tool.run(np.concatenate([lead, body, tail]), RATE).samples, "<f4")[len(lead) :]
        finally:
            tools.put(tool)
        return np.pad(out[: len(body)], (0, max(0, len(body) - len(out))))  # 長さを変えない。時刻がずれるため

    waiting = deque()
    with ThreadPoolExecutor(workers) as pool:
        for piece in pieces(stream):
            waiting.append(pool.submit(clean, *piece))
            if len(waiting) > workers:
                yield waiting.popleft().result()
        while waiting:
            yield waiting.popleft().result()


def make(source, target, seconds=0, tell=lambda percent: None):
    quiet = [config.FFMPEG, "-nostdin", "-v", "error"]
    raw = ["-ar", str(RATE), "-ac", "1", "-f", "f32le"]
    decode = [*quiet, *config.SAFE_INPUT, "-i", str(source), "-map", "0:a:0", "-vn", *raw, "-"]
    encode = [config.FFMPEG, "-v", "error", "-y", *raw, "-i", "-", "-af", LEVEL, "-ar", str(RATE)]
    encode += ["-c:a", "aac", "-b:a", "48k", "-movflags", "+faststart", "-f", "mp4", str(target)]
    done = 0
    with (
        subprocess.Popen(decode, stdout=subprocess.PIPE) as reader,
        subprocess.Popen(encode, stdin=subprocess.PIPE) as writer,
    ):
        for samples in cleaned(reader.stdout, max(1, min(8, int(resources.free_cores()) - 1))):
            writer.stdin.write(samples.tobytes())
            done += len(samples) / RATE
            tell(min(99, int(done / seconds * 100)) if seconds else 0)
        writer.stdin.close()
    # 壊れた所で読み終わった音は使わない。途中で終わるより、原音のほうがよい
    if reader.returncode or writer.returncode or not done or done < seconds * 0.98 - 5:
        raise SystemExit(1)


if __name__ == "__main__":
    system.step_back()
    length = float(sys.argv[3]) if len(sys.argv) > 3 else 0
    make(Path(sys.argv[1]), Path(sys.argv[2]), length, lambda percent: print(percent, flush=True))
