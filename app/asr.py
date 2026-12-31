"""録音を文字にする。

ffmpeg で変換 → 無音の位置で 28 秒以下に区切る → 認識 → 校正。
校正用のモデルがあるときは 3 つの認識器の結果を突き合わせる。無いときは Whisper だけを使う。
認識器は 1 つずつ別プロセスで動かし、終わるたびにメモリを空ける。
"""

from concurrent.futures import ThreadPoolExecutor
from difflib import SequenceMatcher
import json
from pathlib import Path
import re
import queue
import subprocess
import sys
import tempfile
import threading
import time
import wave

import numpy as np

from audio_files import stamp
import audio_files
import config
from engines import ASIDE, FOLDERS
import dropped
import ollama
import system
import terms

RATE = 16000
VAD = dict(
    threshold=0.35,
    min_speech_duration_ms=100,
    min_silence_duration_ms=300,
    speech_pad_ms=0,
)
# 声がこの秒数より長く途切れたら、そこは認識しない。認識器が無音に「はい。」などを書き続けるため。
QUIET = 4.0
NO_VOICE = "録音に声が見つかりませんでした。音量と、選んだファイルを確かめてください。"
FAINT = 0.1  # 小さい声を捨てないよう、声の有無はずっと敏感に判定する
MARGIN = 0.8  # 声の終わりは、小さくなって早めに切れたと判定されやすい
CONFIRMED = RATE  # 通常の感度で 1 秒以上続く声があれば、候補の一致を求めない
RECHECK = 0.8  # 短い反応には、音量をそろえた上での強い反応、または別の認識器の裏付けを求める
BLOCK = 30
MAX_PIECE = 28.0
MIN_PIECE = 10.0
LABELS = {"wl": "Whisper large-v3", "qa": "Qwen3-ASR", "pk": "Parakeet"}
ENGINE_SCRIPT = Path(__file__).with_name("asr_engine.py")
# 起動と読み込みに 300 秒、音声 1 秒あたり 4 秒まで待つ。
ENGINE_TIMEOUT_BASE = 300.0
ENGINE_TIMEOUT_PER_SECOND = 4.0


class PipelineError(Exception):
    """利用者にそのまま見せてよい説明。"""


def decode(src, pcm):
    limit = audio_files.longest()
    result = subprocess.run(
        [config.FFMPEG, "-nostdin", "-v", "error", *config.SAFE_INPUT]
        + ["-i", str(src), "-map", "0:a:0", "-vn", "-ac", "1", "-ar", str(RATE)]
        # 上限ちょうどと、途中で切ったものを区別する。
        + ["-af", "asetpts=N/SR/TB", "-t", str(limit + 1), "-f", "s16le", "-y", str(pcm)],
        stdin=subprocess.DEVNULL,
        stdout=subprocess.DEVNULL,
        timeout=3 * 3600,
    )
    if result.returncode or not pcm.exists() or pcm.stat().st_size < RATE // 5:
        raise PipelineError("音声を取り出せませんでした。ファイルを再生できるか確認してください。")
    if pcm.stat().st_size > limit * RATE * 2:
        raise PipelineError(audio_files.TOO_LONG)
    return np.memmap(pcm, dtype="<i2", mode="r")


def listen(audio):
    """発話の間、認識に渡す範囲、通常の感度で声を確認できた範囲（サンプル単位）。"""
    import torch
    from silero_vad import get_speech_timestamps, load_silero_vad

    wav = np.array(audio, dtype=np.float32)
    wav /= 32768.0  # 写しを作らず、長い録音でもメモリを抑える
    wav = torch.from_numpy(wav)
    model = load_silero_vad(onnx=True)

    def voices(start, end, level=False):
        part = wav[start:end]
        if level:
            part = part / max(float(part.abs().max()), 1e-5) * 0.5
        found = get_speech_timestamps(part, model, sampling_rate=RATE, **dict(VAD, threshold=FAINT))
        return [(start + s["start"], start + s["end"]) for s in found]

    speech = voices(0, len(wav))
    # 大きな声のすぐ後の小さい声は、見落とされる。無音に見えた所だけ、短く区切り、音量をそろえて調べ直す。
    for start, end in silences(speech, len(wav)):
        for a in range(start, end, BLOCK * RATE):
            speech += voices(a, min(end, a + BLOCK * RATE), level=True)
    spans, gaps, confirmed = voiced(sorted(speech), len(wav)), [], []
    for start, end in spans:
        speech = get_speech_timestamps(wav[start:end], model, sampling_rate=RATE, **VAD)
        confirmed.extend((start + s["start"], start + s["end"]) for s in speech)
        gaps += [
            (start + a["end"], start + b["start"])
            for a, b in zip(speech, speech[1:])
            if b["start"] > a["end"]
        ]
    return gaps, spans, confirmed


def weak_pieces(audio, pieces, confirmed):
    """通常感度での反応が短く、音量をそろえても声と確信できない区間。

    切り分け時の判定を使い、録音全体を再走査しない。再文字起こしは選んだ区間だけを調べる。
    """
    weak, pos, model = set(), 0, None
    for i, (a, b) in enumerate(pieces):
        if confirmed is not None:
            while pos < len(confirmed) and confirmed[pos][1] <= a:
                pos += 1
            if any(min(b, y) - max(a, x) >= CONFIRMED for x, y in overlaps(confirmed, pos, b)):
                continue
        if model is None:
            import torch
            from silero_vad import get_speech_timestamps, load_silero_vad

            model = load_silero_vad(onnx=True)
        wav = torch.from_numpy(audio[a:b].astype(np.float32)) / 32768
        if confirmed is None:
            speech = get_speech_timestamps(wav, model, sampling_rate=RATE, **VAD)
            if any(s["end"] - s["start"] >= CONFIRMED for s in speech):
                continue
        level = wav / max(float(wav.abs().max()), 1e-5) * 0.5
        if not get_speech_timestamps(level, model, sampling_rate=RATE, **dict(VAD, threshold=RECHECK)):
            weak.add(i)
    return weak


def overlaps(spans, pos, end):
    while pos < len(spans) and spans[pos][0] < end:
        yield spans[pos]
        pos += 1


def silences(speech, total):
    edges = [0, *(x for s in speech for x in s), total]
    return [(a, b) for a, b in zip(edges[::2], edges[1::2]) if b - a >= QUIET * RATE]


def voiced(speech, total):
    """長い無音を除いた範囲。前後に余裕を付ける。

    先頭と末尾も、短ければ除かない。声なしと判定した所にも、声が残っていることがある。
    """
    spans, margin = [], int(MARGIN * RATE)
    for a, b in speech:
        if spans and a - spans[-1][1] < QUIET * RATE:
            spans[-1][1] = b
        else:
            spans.append([a, b])
    if spans and spans[0][0] < QUIET * RATE:
        spans[0][0] = 0
    if spans and total - spans[-1][1] < QUIET * RATE:
        spans[-1][1] = total
    return [(max(0, a - margin), min(total, b + margin)) for a, b in spans]


def cut_spans(spans, gaps):
    return [
        (start + a, start + b)
        for start, end in spans
        for a, b in cut_pieces(
            end - start, [(x - start, y - start) for x, y in gaps if start < x and y < end]
        )
    ]


def cut_pieces(total, gaps):
    """長い間の中央で区切る。間が無ければ MAX_PIECE 秒で切る。範囲の全部を覆う。

    最後の間で切ると、短い息継ぎで文が切れ、端に残った数語を認識器が落とすことがある。
    """
    cuts, start, limit = [0], 0, MAX_PIECE * RATE
    while total - start > limit:
        inside = [
            (a, b) for a, b in gaps if start + MIN_PIECE * RATE < (a + b) // 2 <= start + limit
        ]
        # 細切れにならないよう、後ろ半分にある間を優先する。
        late = [(a, b) for a, b in inside if (a + b) // 2 > start + limit // 2] or inside
        best = max(late, key=lambda g: (g[1] - g[0], g[0]), default=None)
        start = (best[0] + best[1]) // 2 if best else int(start + limit)
        cuts.append(start)
    cuts.append(total)
    return [(a, b) for a, b in zip(cuts, cuts[1:]) if b > a]


def run_engine(name, folder, out, seconds, count, progress, language="ja"):
    deadline = time.monotonic() + ENGINE_TIMEOUT_BASE + ENGINE_TIMEOUT_PER_SECOND * seconds
    stage = f"認識（{LABELS[name]}）"
    progress(stage, 0, count)
    model = config.MODELS / FOLDERS[name]
    proc = subprocess.Popen(
        [*system.PYTHON, str(ENGINE_SCRIPT)]
        + [name, str(model), str(folder), str(out), language],
        stdin=subprocess.DEVNULL,
        stdout=subprocess.PIPE,
        text=True,
    )
    lines = queue.SimpleQueue()

    def listen_to(stream):
        for line in stream:
            lines.put(line)
        lines.put("")

    reader = threading.Thread(target=listen_to, args=(proc.stdout,), daemon=True)
    reader.start()
    try:
        while True:
            if time.monotonic() > deadline:
                raise PipelineError(f"{LABELS[name]} が時間内に終わりませんでした。")
            try:
                line = lines.get(timeout=1.0)
            except queue.Empty:
                continue
            if not line:
                break
            if line.startswith("done "):
                progress(stage, int(line.split()[1]), count)
        proc.wait(timeout=60)
    finally:
        if proc.poll() is None:
            proc.kill()
            proc.wait()
        reader.join()
        proc.stdout.close()
    if proc.returncode or not out.exists():
        raise PipelineError(f"{LABELS[name]} が失敗しました。")
    return json.loads(out.read_text(encoding="utf-8"))


def recognize(src, work, engines, progress, language="ja", parts=None, *, review=False):
    """parts（秒の範囲の一覧）があれば、そこだけを聞き取る。"""
    progress("変換", 0, 1)
    pcm = work / "audio.pcm"
    audio = decode(src, pcm)
    total = len(audio)
    if parts is None:
        progress("区切り", 0, 1)
        gaps, spans, confirmed = listen(audio)
        pieces = cut_spans(spans, gaps)
    else:
        confirmed = None
        pieces = [(max(0, round(a * RATE)), min(total, round(b * RATE))) for a, b in parts]
        if any(b <= a for a, b in pieces):
            raise PipelineError("音声の長さが、本文と合いません。")
    if not pieces:
        raise PipelineError(NO_VOICE)
    weak = weak_pieces(audio, pieces, confirmed) if len(engines) > 1 else set()
    folder = work / "pieces"
    folder.mkdir(mode=system.PRIVATE)
    for k, (a, b) in enumerate(pieces):
        with wave.open(str(folder / f"{k:05d}.wav"), "wb") as f:
            f.setnchannels(1)
            f.setsampwidth(2)
            f.setframerate(RATE)
            f.writeframes(np.asarray(audio[a:b]).tobytes())
    del audio
    pcm.unlink(missing_ok=True)
    found, failed, missed = {}, [], {}

    def attempt(name, progress):
        try:
            result = run_engine(
                name,
                folder,
                work / f"asr_{name}.json",
                total / RATE,
                len(pieces),
                progress,
                language,
            )
            if result.get("failed", 0) >= len(pieces):
                raise PipelineError(f"{LABELS[name]} が失敗しました。")
            missed[name] = set(result.get("missed", ()))
            found[name] = [result["texts"].get(f"{k:05d}", "") for k in range(len(pieces))]
        except PipelineError as exc:
            failed.append(LABELS[name])
            print(exc, file=sys.stderr, flush=True)

    # 同時に進めるものは、進み具合を、ほかが終わってから見せる。
    aside, front = [n for n in engines if n in ASIDE], threading.Event()
    with ThreadPoolExecutor(max(1, len(aside))) as pool:
        later = [pool.submit(attempt, n, lambda *step: front.is_set() and progress(*step)) for n in aside]
        for name in engines:
            if name not in aside:
                attempt(name, progress)
        front.set()
        for job in later:
            job.result()
    found = {n: found[n] for n in engines if n in found}
    chunks = []
    for k, (a, b) in enumerate(pieces):
        # 失敗で空だった認識器は、何も聞こえなかった 1 票には数えない。
        completed = sum(f"{k:05d}" not in missed[n] for n in found)
        chunks.append(dict(
            start=a / RATE, end=b / RATE, cands={n: found[n][k] for n in found},
            weak=k in weak and completed >= 2,
        ))
    try:
        if not found:
            raise PipelineError(
                "音声認識に失敗しました。メモリの空きを確かめて再試行してください。"
                "続く場合は install.sh をもう一度実行してください。"
            )
        review_phantoms(chunks, missed, folder, language)
        if language == "ja" and {"wl", "qa", "pk"}.issubset(missed):
            review_speech(chunks, missed, folder, config.MODELS / "FireRedVAD")
            if review and parts is None:
                import speech_review
                from engines import REVIEW_DEVICE

                speech_review.mark(chunks, missed, folder, config.MODELS / speech_review.MODEL, REVIEW_DEVICE)
    finally:
        for wav in folder.glob("*.wav"):
            wav.unlink()
        folder.rmdir()
    return dict(
        chunks=chunks,
        duration=total / RATE,
        engines=list(found),
        failed_engines=failed,
        unheard=[(a / RATE, b / RATE) for k, (a, b) in enumerate(pieces)
                 if all(f"{k:05d}" in missed[n] for n in found)],
        language=language,
    )


def fuse_prompt_en(cands, before, after, extra=""):
    block = "\n\n".join(
        f"[Candidate {n} ({LABELS[k]})]\n{v}" for n, (k, v) in enumerate(cands.items(), 1)
    )
    return (
        "You are an editor finishing the transcript of an English meeting. Below are "
        f"{len(cands)} candidate transcripts of the same audio segment, made by different speech recognizers. "
        "Every candidate may contain errors and omissions. Compare them, choose the most plausible wording "
        "for each part, include speech that only one candidate caught, and write one transcript in the order "
        "spoken. Do not add anything that is in none of the candidates, and do not summarize or invent. "
        "The surrounding context is only for checking continuity; do not include it in the output. "
        "Output only the transcript in English, without speaker labels, headings or comments.\n\n"
        f"{extra}[Context just before]\n{before}\n\n{block}\n\n[Context just after]\n{after}\n"
    )


def fuse_prompt(cands, before, after, extra=""):
    block = "\n\n".join(
        f"【候補{n}（{LABELS[k]}）】\n{v}" for n, (k, v) in enumerate(cands.items(), 1)
    )
    return (
        "あなたは日本語会議音声の文字起こしを仕上げる編集者です。同じ音声区間を、異なる音声認識器・音声処理で"
        f"文字起こしした候補が {len(cands)} 個あります。どの候補にも誤りや抜けがあります。"
        "候補を突き合わせ、部分ごとに最も確からしい言い回しを選び、ある候補だけが拾っている発話も取り込んで、"
        "発言順どおりの 1 本の本文にしてください。どの候補にも無い内容の追加、要約、創作は禁止です。"
        "前後文脈は接続確認のためだけに示します。出力に含めてはいけません。"
        "話者ラベル・見出し・解説を付けず、本文だけを出してください。\n\n"
        f"{extra}【直前の参考文脈】\n{before}\n\n{block}\n\n【直後の参考文脈】\n{after}\n"
    )


# Whisper が無音の区間に書く、動画の終わりの決まり文句。
PHANTOMS = re.compile(
    r"(?:(?:ご視聴|ご覧いただき)(?:いただき)?(?:、)?(?:誠に)?ありがとうございま(?:した|す)"
    r"|(?:最後まで)?(?:ご)?視聴(?:して|し)(?:くださって|いただき)(?:、)?(?:誠に)?ありがとうございま(?:した|す)"
    r"|また次(?:回)?の動画でお?会いしましょう|また次(?:回)?の動画でお?会いましょう"
    r"|(?:チャンネル登録|高評価)[^。]{0,20}お願い(?:いた)?します"
    r"|(?:thank you|thanks) (?:so much |very much )?for watching)[。.!！]*\s*",
    re.I,
)


def drop_phantoms(cands):
    """決まり文句を Whisper だけが書いたときは外す。ほかの認識器も聞いていれば、実際の発言として残す。"""
    others = [v for k, v in cands.items() if k != "wl"]
    if not cands.get("wl") or not others or any(PHANTOMS.search(v) for v in others):
        return cands
    return dict(cands, wl=PHANTOMS.sub("", cands["wl"]).strip())


# Whisper は、声のほとんどない区間で、同じ文を延々と繰り返す。日本語では「このように、」で始まることが多い。
REPEAT = re.compile(r"(.{4,80}?)\1{4,}", re.S)
OPENED = re.compile(r"(.{4,80}?)\1{2,}", re.S)  # この書き出しなら、少ない繰り返しでも疑う


def drop_repeats(cands):
    """繰り返しを Whisper だけが書いたときは、Whisper の候補を外す。ほかの認識器も同じ言葉を聞いていれば、実際の発言として残す。"""
    text, others = cands.get("wl", ""), [v for k, v in cands.items() if k != "wl"]
    if not text or not any(others):
        return cands
    loops = list((OPENED if text.lstrip().startswith("このように、") else REPEAT).finditer(text))
    if not loops or sum(len(m[0]) for m in loops) * 2 < len(text):
        return cands
    said = [m[1] for m in loops]
    plain = lambda s: dropped.plain(s)[0]
    if any(dropped.held(plain(s), plain(v)) >= 0.5 for s in said for v in others if plain(s) and plain(v)):
        return cands
    return dict(cands, wl="")


# 終わりのあいさつは、実際に言うことも多い。他に認識結果があり、Whisper だけが書いた末尾でのみ除く。
THANKS = re.compile(r"(?:どうも)?(?:ありがとうございま(?:した|す)|\bthank you(?: very much| so much)?)[。.!！]*\s*$", re.I)


def drop_thanks(cands):
    others = [v for k, v in cands.items() if k != "wl"]
    if not cands.get("wl") or not any(others) or any(re.search("ありがとう|thank", v, re.I) for v in others):
        return cands
    return dict(cands, wl=THANKS.sub("", cands["wl"]).strip())


LOOP = re.compile(r"(.{2,80}?)\1{4,}", re.S)


def cut_loops(text):
    """認識器が同じ言葉を延々と繰り返したときは、1 回分にする。短い相づちの繰り返しは残す。"""
    return LOOP.sub(lambda m: m[1] if len(m[0]) > 60 else m[0], text)


def shared(a, b):
    """同じ言葉が続けて出てくるか。会話では、言い回しが違って全体の一致が低くても、どこかに長い共通部分がある。

    2 つの認識器が機械音から作った文には、共通部分がほとんどない（docs/accuracy.md）。英語は 1 語で 6 文字に届くので長く取る。
    """
    least = 12 if (a + b).isascii() else 6
    return SequenceMatcher(None, a, b, autojunk=False).find_longest_match().size >= least


def candidates(chunk):
    """校正、校正失敗時の本文、前後の文脈、抜けの検査で同じ候補を使う。"""
    cands = drop_repeats(chunk.get("retry", chunk["cands"]))
    cands = drop_thanks(drop_phantoms({k: cut_loops(v) for k, v in cands.items()}))
    if not chunk.get("weak") or len(cands) < 2:
        return cands

    # 発声が不確かな区間と、Whisper が定型句だけを返した区間で裏付けを求める。
    # あいづちや短い返事は、表記が一致していれば長さに関係なく残す。
    plain = {k: dropped.plain(v)[0][:240] for k, v in cands.items()}

    def supported(key):
        text = plain[key]
        for name, other in plain.items():
            if name == key or not text or not other:
                continue
            if text == other:
                return True
            if min(len(text), len(other)) >= 3 and (SequenceMatcher(None, text, other).ratio() >= 0.65 or shared(text, other)):
                return True
        return False

    return {k: v if supported(k) else "" for k, v in cands.items()}


def omitted(chunk):
    """照合で候補がすべて消えた区間の、いちばん確からしい文と、聞いた認識器の数。作り話として外した文は含めない。"""
    if not chunk.get("weak") or any(candidates(chunk).values()):
        return None
    best = None
    for group in (chunk["cands"], chunk.get("retry")):
        texts = candidates(dict(cands=group)) if group else {}
        said = {k: dropped.plain(v)[0][:240] for k, v in texts.items()}
        said = {k: v for k, v in said.items() if v}
        for key, text in said.items():
            near = sum(SequenceMatcher(None, text, other).ratio() for k, other in said.items() if k != key)
            # 2 つ以上が 3 文字以上を聞いた区間は、物音より言葉のことが多かった（docs/accuracy.md）
            row = (sum(len(v) >= 3 for v in said.values()), near, len(text), texts[key])
            best = max(best, row) if best else row
    return best and dict(text=best[3], heard=max(best[0], 1))


def review_phantoms(chunks, missed, folder, language):
    """Whisper だけが動画の決まり文句を返したとき、ほかの 2 つの食い違いを見逃さない。"""
    if language != "ja" or not {"wl", "qa", "pk"}.issubset(missed):
        return
    pending = {}
    for k, chunk in enumerate(chunks):
        cands = chunk["cands"]
        if chunk.get("weak") or not PHANTOMS.fullmatch(cands["wl"]) or drop_phantoms(cands)["wl"]:
            continue
        key = f"{k:05d}"
        if any(key in errors for errors in missed.values()):
            continue
        if not any(candidates(dict(chunk, weak=True)).values()):
            pending[key] = chunk
    if pending:
        try:
            retry_louder(pending, folder, language)
        except (PipelineError, OSError) as exc:
            # 追加の処理だけが失敗したら、最初の認識結果は使える。
            print("再判定を省略:", type(exc).__name__, file=sys.stderr, flush=True)


def review_speech(chunks, missed, folder, models):
    """任意の追加モデル。照合で全候補が消えたときだけ、元の音で発声を再確認する。"""
    if not models.is_dir():
        return
    detector = None
    restored = []
    try:
        for i, chunk in enumerate(chunks):
            if not chunk.get("weak") or any(candidates(chunk).values()):
                continue
            key = f"{i:05d}"
            if any(key in errors for errors in missed.values()):
                continue
            # 咳払いなどに複数の認識器が短い返事を付ける。短い返事は従来どおり一致を求める。
            first = candidates(dict(cands=chunk["cands"]))
            if sum(len(dropped.plain(text)[0]) >= 3 for text in first.values()) < 2:
                continue
            if detector is None:
                from fire_vad import Detector

                detector = Detector(models)
            with wave.open(str(folder / f"{key}.wav"), "rb") as src:
                audio = np.frombuffer(src.readframes(src.getnframes()), dtype="<i2")
            if detector.speech(audio):
                restored.append(chunk)
    except Exception as exc:
        # 任意のモデルや実行環境の不具合で文字起こしを止めない。
        print("発声の再確認を省略:", type(exc).__name__, file=sys.stderr, flush=True)
        return
    for chunk in restored:
        chunk.pop("retry", None)
        chunk["weak"] = False
        chunk["confirmed_by_firered"] = True


def retry_louder(pending, folder, language):
    """該当区間をまとめて 1 回だけ聞き直す。失敗時は元の候補で従来どおり校正する。"""
    with tempfile.TemporaryDirectory(dir=folder.parent) as tmp:
        work = Path(tmp)
        seconds, keys = 0.0, []
        for key, chunk in pending.items():
            with wave.open(str(folder / f"{key}.wav"), "rb") as src:
                audio = np.frombuffer(src.readframes(src.getnframes()), dtype="<i2").astype(np.float32)
            peak = float(np.abs(audio).max(initial=0))
            if not peak or peak >= 16384:
                # 無音と、すでに十分な音量の区間は、最初の照合結果を使う。
                chunk["weak"] = True
                continue
            with wave.open(str(work / f"{key}.wav"), "wb") as dst:
                dst.setparams((1, 2, RATE, 0, "NONE", ""))
                dst.writeframes((audio * (16384 / peak)).astype("<i2").tobytes())
            seconds += len(audio) / RATE
            keys.append(key)
        if not keys:
            return

        results = {}
        for name in ("wl", "qa", "pk"):
            result = run_engine(name, work, work / f"{name}.json", seconds, len(keys), lambda *_: None, language)
            errors = set(result.get("missed", ()))
            results[name] = {k: v for k, v in result["texts"].items() if k not in errors}
        for key in keys:
            if all(key in texts for texts in results.values()):
                chunk = pending[key]
                chunk["weak"] = True
                chunk["retry"] = {name: texts[key] for name, texts in results.items()}


def too_long(answer, cands):
    """どの候補よりも大幅に長い回答。候補に無いことを書いたか、繰り返しが止まらなくなっている。"""
    return len(answer) > 1.5 * max(map(len, cands.values())) + 40


def refill(answer, cands, language, ask):
    """2 つ以上の認識器が聞いた発話が落ちていれば、一度だけまとめ直す。それでも無ければ、認識の結果から戻す。"""
    missing = dropped.certain(dropped.find(cands, answer, language))
    if not missing:
        return answer
    title = "[Speech that must not be left out]" if language == "en" else "【抜かしてはいけない発話】"
    more = title + "\n" + "\n".join("- " + r["text"] for r in missing) + "\n\n"
    try:
        again, reason = ask(more)
    except ollama.OllamaError as exc:
        print(exc, file=sys.stderr, flush=True)
        again, reason = "", "error"
    if again and reason != "length" and not too_long(again, cands):
        if len(dropped.find(cands, again, language)) < len(dropped.find(cands, answer, language)):
            answer = again
    return dropped.restore(answer, dropped.find(cands, answer, language), language)


def correct(recognized, model, progress, glossary=None, around=None, *, material_terms=None):
    """区間ごとに候補を 1 本にする。失敗した区間は残った候補の先頭を使う。model が無ければ校正しない。

    around（前後の文の一覧）が無ければ、隣の区間の認識結果を前後の文として見せる。
    """
    chunks = [dict(c, cands=candidates(c)) for c in recognized["chunks"]]
    base = [next((v for v in c["cands"].values() if v), "") for c in chunks]
    first = [c["cands"][recognized["engines"][0]] for c in chunks]
    english = recognized.get("language") == "en"
    language, make = ("en", fuse_prompt_en) if english else ("ja", fuse_prompt)
    extra = terms.hint(glossary, language)
    guide, changes = None, {}
    if model and material_terms:
        from material_correction import Guide

        ollama.ensure_local(model)
        guide = Guide(material_terms, glossary, language)
    nothing = ("(unknown)", "(unknown)") if english else ("（この前は不明）", "（この後は不明）")
    texts, lost, kept, misses = [], [], 0, 0
    for i, chunk in enumerate(chunks):
        text, heard = base[i], chunk["cands"]
        if model and text:
            progress("校正", i, len(chunks))
            before = first[i - 1][-180:] if i else nothing[0]
            after = first[i + 1][:180] if i + 1 < len(first) else nothing[1]
            if around:
                before, after = (x or y for x, y in zip(around[i], nothing))
            hints = extra + guide.hint(heard) if guide else extra
            try:
                if misses >= 3:
                    raise ollama.OllamaError("校正を中断しました。")
                answer, reason = ollama.generate(model, make(heard, before, after, hints))
                misses = 0
            except ollama.OllamaError as exc:
                print(exc, file=sys.stderr, flush=True)
                answer, reason = "", "error"
                misses += 1
            if answer and reason != "length" and not too_long(answer, heard):
                text = refill(answer, heard, language, lambda more: ollama.generate(model, make(heard, before, after, hints + more)))
                if guide:
                    text, changes[i] = guide.check(text, heard)
            else:
                kept += 1
        if glossary:
            text = terms.apply_pairs(text, glossary["pairs"], language, changes.get(i))[0]
        texts.append(text)
        lost.append(dropped.find(heard, text, language) if model and text else [])
    result = dict(
        recognized,
        chunks=[
            dict(start=c["start"], end=c["end"], text=t, gaps=g, invented="" if c["cands"].get("wl") else raw["cands"].get("wl", ""))
            for c, t, g, raw in zip(chunks, texts, lost, recognized["chunks"])
        ],
        model=model,
        uncorrected=kept,
    )
    for i, (row, raw) in enumerate(zip(result["chunks"], recognized["chunks"])):
        if changes.get(i):
            row["material_changes"] = changes[i]
        if row["text"].strip() and raw.get("review"):
            row["review"] = raw["review"]
        if not row["text"].strip() and (left := omitted(raw)):
            if glossary:
                left["text"] = terms.apply_pairs(left["text"], glossary["pairs"], language)[0]
            row["omitted"] = left
    return result


def paragraphs(text, size=150):
    """文末で 150 字前後ごとに段落を分ける。文字は変えない。"""
    out, current = [], ""
    for sentence in re.findall(r"[^。？！?!]*[。？！?!]+|[^。？！?!]+$", text.strip()):
        current += sentence
        if len(current) >= size:
            out.append(current.strip())
            current = ""
    if current.strip():
        out.append(current.strip())
    return out or [text]


def paragraphs_en(text, size=400):
    out, current = [], ""
    for sentence in re.split(r"(?<=[.?!])\s+", text.strip()):
        current += (" " if current else "") + sentence
        if len(current) >= size:
            out.append(current)
            current = ""
    return out + [current] if current else out or [text]


def unheard(result):
    spans = result.get("unheard")
    if not spans:
        return []
    label = "* Unrecognized segments " if result.get("language") == "en" else "※ 未認識区間　"
    return [label + ", ".join(f"{stamp(a)}–{stamp(b)}" for a, b in spans)]


def footer_en(result, finished):
    how = " + ".join(LABELS[n] for n in result["engines"])
    how += f", corrected by {result['model']}" if result["model"] else " (no AI correction)"
    lines = [
        "―――",
        f"Original recording ({stamp(result['duration'])})",
        f"Transcribed with {how}  {finished}",
        "* This transcript was made by AI. Check numbers, names, negations and other key points against the recording.",
    ]
    if result["failed_engines"]:
        lines.append("* " + ", ".join(result["failed_engines"]) + " failed, so the other results were used.")
    if result["uncorrected"]:
        lines.append(f"* {result['uncorrected']} segments could not be corrected and are shown as recognized.")
    return lines + unheard(result)


def render(result, finished):
    lines = []
    english = result.get("language") == "en"
    for c in result["chunks"]:
        if c["text"]:
            lines += [f"[{stamp(c['start'])}]", *(paragraphs_en if english else paragraphs)(c["text"]), ""]
    if english:
        return "\n".join(lines + footer_en(result, finished)) + "\n"
    how = "＋".join(LABELS[n] for n in result["engines"])
    how += f" → {result['model']} で校正" if result["model"] else "（AI による校正なし）"
    lines += [
        "―――",
        f"元の録音（{stamp(result['duration'])}）",
        f"文字起こし：{how}　{finished}",
        "※ AI による文字起こしです。数字・名前・否定（〜ない）などの大事な箇所は、録音で確認してください。",
    ]
    if result["failed_engines"]:
        lines.append("※ " + "・".join(result["failed_engines"]) + " は失敗したため、残りの結果を使いました。")
    if result["uncorrected"]:
        lines.append(f"※ {result['uncorrected']} 区間は校正できず、認識結果をそのまま載せています。")
    return "\n".join(lines + unheard(result)) + "\n"
