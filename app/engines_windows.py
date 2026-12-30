"""NVIDIA の GPU で動かす認識器と、時刻合わせ。Parakeet だけは CPU で動かす。"""

import os
from pathlib import Path
import wave

import config

REVIEW_DEVICE = "cpu"
FOLDERS = {
    "wl": "faster-whisper-large-v3",
    "qa": "Qwen3-ASR-1.7B",
    "pk": "sherpa-onnx-nemo-parakeet-tdt_ctc-0.6b-ja-35000-int8",
}
ASIDE = ("pk",)  # GPU を使わないので、ほかの認識器と同時に進める
TEMPERATURES = (0.0, 0.2, 0.4, 0.6, 0.8, 1.0)
LOOPING = 2.4  # 同じ言葉の繰り返しとみなす圧縮率（Whisper の標準の値）


def read_wav(path):
    import numpy as np

    with wave.open(str(path), "rb") as f:
        return np.frombuffer(f.readframes(f.getnframes()), dtype="<i2").astype(np.float32) / 32768


def card():
    """いちばんメモリの大きい GPU の番号。導入のときに確かめたもの。"""
    import torch

    return max(range(torch.cuda.device_count()), key=lambda i: torch.cuda.get_device_properties(i).total_memory)


def room(large, small, need):
    """GPU の空きが need GB 以上なら、一度に渡す数を多くする。"""
    import torch

    return large if torch.cuda.mem_get_info(card())[0] >= need * 10**9 else small


def whisper(model):
    import torch  # noqa: F401  CUDA の部品を、faster-whisper より先に読み込ませる
    from faster_whisper import WhisperModel

    return WhisperModel(str(model), device="cuda", device_index=card(), compute_type="float16", local_files_only=True)


def load(name, model, language):
    """（断片の一覧を文字の一覧にする関数, 一度に渡す数）"""
    return dict(wl=load_whisper, qa=load_qwen, pk=load_parakeet)[name](model, language)


def load_whisper(model, language):
    import numpy as np
    from faster_whisper import BatchedInferencePipeline

    count = room(16, 4, 9)
    engine = whisper(model)
    pipeline = BatchedInferencePipeline(engine)
    options = dict(language=language, beam_size=1, best_of=5, condition_on_previous_text=False)

    def run(wavs):
        sounds = [read_wav(w) for w in wavs]
        ends = np.cumsum([len(s) for s in sounds]) / 16000
        clips = [dict(start=max(0.0, b - len(s) / 16000), end=b) for s, b in zip(sounds, ends)]
        # 端数の誤差で「区切りの合計が全体より長い」と断られないよう、最後に短い無音を足す。
        joined = np.concatenate([*sounds, np.zeros(1600, "float32")])
        segments, _ = pipeline.transcribe(
            joined,
            batch_size=len(wavs),
            clip_timestamps=clips,
            vad_filter=False,
            without_timestamps=False,
            **options,
        )
        texts, again = [""] * len(wavs), set()
        for s in segments:
            i = min(int(np.searchsorted(ends, (s.start + s.end) / 2, side="right")), len(wavs) - 1)
            texts[i] += s.text
            if s.compression_ratio > LOOPING:
                again.add(i)
        # まとめて渡すと、繰り返しに陥ったときのやり直しが働かない。その断片だけ、1 つずつ認識し直す。
        for i in again:
            texts[i] = "".join(s.text for s in engine.transcribe(sounds[i], temperature=TEMPERATURES, **options)[0])
        return texts

    return run, count


def keep_windows(layer, args, kwargs):
    """音声を約 8 秒ごとの窓に仕切る。

    qwen-asr は、Flash Attention を使わないと、窓の境目（cu_seqlens）を渡すだけで仕切らない。
    そのままでは、断片の端にある、途中で切れた文を書き落とす。
    """
    import torch

    hidden, ends = args[0], args[1]
    window = torch.bucketize(torch.arange(len(hidden), device=hidden.device), ends[1:].to(hidden.device), right=True)
    kwargs["attention_mask"] = (window[:, None] == window[None, :])[None, None]
    return args, kwargs


def load_qwen(model, language):
    import sys
    import types

    import torch

    # 使わない時刻合わせのために、読み込みに 3 秒かかる部品まで読まれる。
    sys.modules.setdefault("nagisa", types.ModuleType("nagisa"))
    from qwen_asr import Qwen3ASRModel

    count = room(24, 8, 10)
    engine = Qwen3ASRModel.from_pretrained(
        str(model), dtype=torch.bfloat16, device_map=f"cuda:{card()}", max_inference_batch_size=count, max_new_tokens=1024
    )
    for layer in engine.model.thinker.audio_tower.layers:
        layer.register_forward_pre_hook(keep_windows, with_kwargs=True)
    name = {"ja": "Japanese", "en": "English"}[language]

    def run(wavs):
        try:
            return [r.text for r in engine.transcribe(audio=[(read_wav(w), 16000) for w in wavs], language=name)]
        except torch.cuda.OutOfMemoryError:
            torch.cuda.empty_cache()
            raise

    return run, count


def load_parakeet(model, language):
    import sherpa_onnx

    engine = sherpa_onnx.OfflineRecognizer.from_nemo_ctc(
        model=str(Path(model) / "model.int8.onnx"),
        tokens=str(Path(model) / "tokens.txt"),
        num_threads=max(2, min(8, os.cpu_count() // 3)),
    )

    def run(wavs):
        texts = []
        for wav in wavs:
            stream = engine.create_stream()
            stream.accept_waveform(16000, read_wav(wav))
            engine.decode_stream(stream)
            texts.append(stream.result.text)
        return texts

    return run, 1


def aligner(language):
    """（音声, 本文）から、語ごとの（文字, 始まり, 終わり）を返す関数。長すぎる本文では空。"""
    from faster_whisper.audio import pad_or_trim
    from faster_whisper.tokenizer import Tokenizer

    engine = whisper(config.MODELS / FOLDERS["wl"])
    tok = Tokenizer(engine.hf_tokenizer, True, task="transcribe", language=language)

    def run(piece, text):
        tokens = tok.encode(text)
        if not tokens or len(tokens) + 6 > engine.max_length:
            return []
        features = engine.encode(pad_or_trim(engine.feature_extractor(piece)[..., :-1]))
        words = engine.find_alignment(tok, [tokens], features, len(piece) // 160)[0]
        return [(w["word"], w["start"], w["end"]) for w in words]

    return run
