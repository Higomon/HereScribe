"""本文を、声の交代と文末が重なる所で分け、話者を付ける。worker.py から別プロセスで呼ぶ。"""

import json
import os
from pathlib import Path
import sys
import traceback


def turns(segments):
    runs = []
    for a, b, speaker in segments:
        if runs and speaker == runs[-1][2] and a - runs[-1][1] < 1:
            runs[-1][1] = max(b, runs[-1][1])
        else:
            runs.append([a, b, speaker])
    # Use the full voice run even if ASR put a chunk boundary inside the reply.
    return [
        (y, u)
        for (x, y, k), (u, v, other) in zip(runs, runs[1:])
        if k != other and min(y - x, v - u) >= 1.2 and -0.35 <= u - y <= 3
    ]


def split(blocks, detection, engine, audio, whole=None):
    """whole は、判定し直すときに分けない区間の番号。渡すと区間どうしをつながず、元の番号を from に残す。"""
    rows = detection["segments"]
    changes = turns(rows)
    jobs, candidates = [], {}
    for index, (a, b, text) in enumerate(blocks):
        if not 3 <= b - a <= 30 or not text.strip():
            continue
        jobs.append([a, b, text])
        if whole and index in whole or not any(engine.sentence_ends(text)):
            continue
        if any(x < b and y > a for x, y in detection["uncertain"]):
            continue
        edges = [(y, u) for y, u in changes if a + 0.35 < u < b - 0.35]
        if edges:
            candidates[index] = edges
    times = engine.alignment(audio, jobs) if jobs else {}
    parts = []
    for index, (a, b, text) in enumerate(blocks):
        words = times.get(str(a), [])
        ends = set(engine.sentence_ends(text))
        # A punctuation token can span a silence. Match either edge to the pause.
        pos, start = 0, a
        cuts = []
        for y, u in candidates.get(index, []):
            mid = (y + u) / 2
            options = [
                (max(0, left - mid, mid - right), abs(right - u), i)
                for i, left, right in words
                if i in ends
                and i > pos
                and text[pos:i].strip()
                and text[i:].strip()
                and right - left <= 3
                and abs(right - u) <= 1.5
            ]
            if not options:
                continue
            error, _, i = min(options)
            if error <= 0.85 and start + 0.35 < mid < b - 0.35:
                cuts.append((i, mid))
                pos, start = i, mid
        pos, start = 0, a
        for i, end in cuts + [(len(text), b)]:
            name = engine.speaker_label(rows, start, end)
            uncertain = any(x < end and y > start for x, y in detection["uncertain"])
            if uncertain:
                name = "話者不明"
            body = text[pos:i]
            # Character positions are Unicode code points, times are absolute seconds.
            cues = [
                [k - pos, max(start, left), min(end, right)]
                for k, left, right in words
                if pos < k <= i and max(start, left) < min(end, right)
            ]
            if (
                parts
                and whole is None
                and name == parts[-1]["speaker"]
                and "／" not in name
                and name != "話者不明"
                and 0 <= start - parts[-1]["end"] < 0.8
                and end - parts[-1]["start"] <= 30
            ):
                prev = parts[-1]
                if cues and prev.get("cues"):
                    shift = len(prev["original"])
                    prev["cues"].extend(
                        [k + shift, left, right] for k, left, right in cues
                    )
                else:
                    prev.pop("cues", None)
                parts[-1]["original"] += body
                parts[-1]["end"] = end
            else:
                part = dict(start=start, end=end, speaker=name, original=body)
                if cues:
                    part["cues"] = cues
                if whole is not None:
                    part["from"] = index
                parts.append(part)
            pos, start = i, end
    return parts


def alignment(audio, jobs, language="ja"):
    """時刻合わせに失敗しても、話者の推定は続ける。"""
    try:
        import align

        return align.align(audio, jobs, language)
    except Exception:
        traceback.print_exc(limit=-3)
        return {}


if __name__ == "__main__":
    sys.path.insert(0, str(Path(__file__).resolve().parent))
    import audio_files
    import diarize
    import resources
    import system

    mode = sys.argv[1:2]
    ready = Path("work/voices")
    output = sys.stdout
    sys.stdout = sys.stderr  # ライブラリの表示を結果に混ぜない
    source = Path("source").resolve()
    if not source.is_file():  # 処理のあとで MP3 に替えたか、選んだ保存先に移した
        source = Path(os.environ.get("HERESCRIBE_AUDIO", source))
    if mode == ["piece"]:  # diarize.examine_apart から。長い録音の一部
        import numpy as np

        diarize.THREADS = int(sys.argv[2])
        rows, centers = diarize.examine(np.frombuffer(sys.stdin.buffer.read(), "<i2"), None, True)
        json.dump([rows, [[k, v.tolist()] for k, v in centers.items()]], output)
        raise SystemExit
    parts = max(1, round((audio_files.duration(source) or 0) / diarize.PIECE))
    diarize.WORKERS, diarize.THREADS = resources.split(parts, mode == ["detect"])
    if mode == ["detect"]:  # 文字起こしと同時に、声だけを先に判定する
        found = diarize.detect(source, json.load(sys.stdin))
        pending = ready.with_suffix(".tmp")
        pending.write_text(json.dumps(found))
        system.swap(pending, ready)
        raise SystemExit
    blocks, cap, language, count, whole = json.load(sys.stdin)
    diarize.alignment = lambda audio, jobs: alignment(audio, jobs, language)
    if ready.is_file():
        detection = json.loads(ready.read_text())
    else:
        detection = diarize.detect(source, None if count else cap, count)
    if not detection["segments"]:
        raise SystemExit("話者を検出できませんでした")
    json.dump(split(blocks, detection, diarize, source, whole), output, allow_nan=False)
