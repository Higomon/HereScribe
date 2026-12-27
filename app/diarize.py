"""話者の検出。録音の中だけで声を比べ、声の特徴は保存しない。"""

from collections import Counter, deque
from concurrent.futures import ThreadPoolExecutor
import json
from pathlib import Path
import subprocess

import config
import system

SEGMENTATION = "sherpa-onnx-pyannote-segmentation-3-0/model.onnx"
EMBEDDING = "3dspeaker_speech_campplus_sv_zh_en_16k-common_advanced.onnx"
PIECE = 2 * 3600  # 一度に声を分ける秒数
WORKERS, THREADS = 1, 4  # 同時に進める本数と、1 本に使うコア。speakers.py が空きに合わせて決める


def threshold(seconds):
    return 0.6 + 0.1 * max(0, min(1, (seconds - 900) / 2700))


def normalize(rows):
    totals = Counter()
    for a, b, s in rows:
        totals[s] += b - a
    ids = {}
    return [
        [a, b, ids.setdefault(s, len(ids) + 1)]
        for a, b, s in sorted(rows)
        if totals[s] >= 1 and b > a
    ]


def pieces(source):
    """録音を PIECE 秒ずつ、最後かどうかと一緒に渡す。最後の短い残りは、前につなげる。"""
    import numpy as np

    command = [config.FFMPEG, "-nostdin", "-v", "error", *config.SAFE_INPUT]
    command += ["-i", str(source), "-ar", "16000", "-ac", "1", "-f", "s16le", "-"]
    size = PIECE * 32000
    with subprocess.Popen(command, stdout=subprocess.PIPE) as process:
        pcm = process.stdout.read(size)
        while pcm:
            rest = process.stdout.read(size)
            if len(rest) < size / 2:
                pcm, rest = pcm + rest, b""
            samples, pcm = np.frombuffer(pcm, "<i2"), rest
            yield samples, not rest
    if process.returncode:
        raise subprocess.CalledProcessError(process.returncode, command)


def detect(source, cap=None, count=None):
    """cap は人数の上限。count は、人数が分かっているときに指定する。

    声を分ける部品は区間どうしを総当たりで比べる。メモリは長さの 2 乗で増え、
    長すぎると異常終了するので、PIECE ごとに判定してから、声の近い人をつなぐ。
    """
    rows, centers, start = [], {}, 0
    for found, voices, seconds, alone in examined(source, cap, count):
        base = max((r[2] for r in rows), default=0)
        centers |= {base + k: v for k, v in voices.items()}
        rows += [[start + a, start + b, base + k] for a, b, k in found]
        start += seconds
    uncertain = []
    if rows and (cap is not None or not alone):
        rows, uncertain = limit_voices(rows, centers, count or cap or 32, exact=bool(count))
    return dict(
        segments=rows,
        uncertain=uncertain,
    )


def examined(source, cap, count):
    """区切りごとの判定を、録音の順に返す。WORKERS 本まで同時に進める。"""
    waiting = deque()
    with ThreadPoolExecutor(WORKERS) as pool:
        for i, (samples, last) in enumerate(pieces(source)):
            alone = last and not i
            run = examine if alone or WORKERS == 1 else examine_apart
            job = pool.submit(run, samples, count if alone else None, cap is not None or not alone)
            waiting.append((job, len(samples) / 16000, alone))
            del samples
            while len(waiting) >= WORKERS or last and waiting:
                job, seconds, alone = waiting.popleft()
                yield *job.result(), seconds, alone


def examine(samples, count, compare):
    samples = samples.astype("float32")
    samples /= 32768
    rows = separate(samples, count)
    return rows, voice_centers(samples, rows) if compare else {}


def examine_apart(samples, count, compare):
    """別のプロセスで判定する。部品の制約で、同じプロセスの中では同時に進まない。"""
    import numpy as np

    command = [*system.PYTHON, str(Path(__file__).with_name("speakers.py")), "piece", str(THREADS)]
    rows, centers = json.loads(subprocess.run(command, input=samples.tobytes(), stdout=subprocess.PIPE, check=True).stdout)
    return rows, {k: np.array(v) for k, v in centers}


def separate(samples, count):
    import sherpa_onnx as so

    duration = len(samples) / 16000
    options = so.OfflineSpeakerDiarizationConfig(
        segmentation=so.OfflineSpeakerSegmentationModelConfig(
            pyannote=so.OfflineSpeakerSegmentationPyannoteModelConfig(
                model=str(config.MODELS / SEGMENTATION)
            ),
            num_threads=THREADS,
        ),
        embedding=so.SpeakerEmbeddingExtractorConfig(
            model=str(config.MODELS / EMBEDDING), num_threads=THREADS
        ),
        clustering=so.FastClusteringConfig(
            num_clusters=count or -1, threshold=threshold(duration)
        ),
    )
    result = so.OfflineSpeakerDiarization(options).process(samples)
    return normalize(
        [
            (r.start, min(duration, r.end), r.speaker)
            for r in result.sort_by_start_time()
        ]
    )


def voice_centers(samples, rows):
    """話者ごとの代表的な声の特徴。メモリの中だけに置く。"""
    import numpy as np
    import sherpa_onnx as so

    extractor = so.SpeakerEmbeddingExtractor(
        so.SpeakerEmbeddingExtractorConfig(
            model=str(config.MODELS / EMBEDDING), num_threads=THREADS
        )
    )
    centers = {}
    for speaker in sorted({r[2] for r in rows}):
        spans = sorted(
            ((a, b) for a, b, k in rows if k == speaker), key=lambda p: p[0] - p[1]
        )
        vectors = []
        for a, b in spans[:5]:
            if b - a < 1.5 and vectors:
                break
            mid = int((a + b) * 8000)
            size = min(64000, int((b - a) * 8000))
            x = samples[max(0, mid - size) : mid + size]
            if not len(x):
                continue
            stream = extractor.create_stream()
            stream.accept_waveform(16000, x)
            stream.input_finished()
            if not extractor.is_ready(stream):
                continue
            vector = np.asarray(extractor.compute(stream))
            norm = np.linalg.norm(vector)
            if norm > 0 and np.isfinite(norm):
                vectors.append(vector / norm * len(x))
        if vectors:
            total = sum(vectors)
            norm = np.linalg.norm(total)
            if norm > 0:
                centers[speaker] = total / norm
    return centers


def limit_voices(rows, centers, cap, merge_threshold=0.7, exact=False):
    """近い声をまとめる。exact なら cap 人より少なくしない。OpenWhispr の diarizationPolicy.js（MIT）を基にした。NOTICE を参照。"""
    import numpy as np

    if not 1 <= cap <= 32:
        raise ValueError("話者上限は1〜32人です")
    durations = Counter()
    for a, b, k in rows:
        durations[k] += b - a
    groups = {k: [k] for k in durations}
    voices = centers.copy()
    uncertain = set()

    def combine(target, other, score):
        if score >= 0.45:
            v = durations[target] * voices[target] + durations[other] * voices[other]
            voices[target] = v / np.linalg.norm(v)
        else:
            uncertain.update(groups[other])
        groups[target].extend(groups.pop(other))
        durations[target] += durations.pop(other)
        voices.pop(other, None)

    while len(voices) > (cap if exact else 1):
        keys = list(voices)
        matrix = np.stack([voices[k] for k in keys])
        scores = matrix @ matrix.T
        np.fill_diagonal(scores, -np.inf)
        i, j = np.unravel_index(scores.argmax(), scores.shape)
        if scores[i, j] < (merge_threshold if len(keys) > cap else 0.7):
            break
        a, b = keys[i], keys[j]
        if durations[a] < durations[b]:
            a, b = b, a
        combine(a, b, scores[i, j])
    ranked = sorted(groups, key=lambda k: (k in voices, durations[k]), reverse=True)
    kept = ranked[:cap]
    for k in ranked[cap:]:
        score, target = max(
            (
                (float(voices[k] @ voices[x]), x)
                for x in kept
                if k in voices and x in voices
            ),
            default=(-1, kept[0]),
        )
        combine(target, k, score)
    mapping = {member: key for key, group in groups.items() for member in group}
    result = normalize([(a, b, mapping[k]) for a, b, k in rows])
    return result, [[a, b] for a, b, k in rows if k in uncertain]


def speaker_label(rows, a, b):
    totals = Counter()
    for x, y, k in rows:
        if x >= b:
            break
        dt = min(y, b) - max(a, x)
        if dt > 0:
            totals[k] += dt
    name = "話者不明"
    if totals:
        top, dt = totals.most_common(1)[0]
        ids = [top] if dt >= 0.9 * sum(totals.values()) else totals
        name = "／".join("話者" + str(k) for k in ids)
    return name


def sentence_ends(text):
    """文末の位置。かぎ括弧や丸括弧の中では切らない。"""
    pairs = dict(zip("「『（【(“", "」』）】)”"))
    stack = []
    for i, c in enumerate(text):
        if c in pairs:
            stack.append(pairs[c])
        elif stack and c == stack[-1]:
            stack.pop()
        if stack or i + 1 == len(text):
            continue
        if c == "." and text[i + 1] == " ":  # 英語の文末
            yield i + 1
        if c not in "。！？!?":
            continue
        if text[i + 1] not in "。！？!?」』）】)":
            yield i + 1
