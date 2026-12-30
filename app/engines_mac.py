"""Apple シリコンで動かす認識器と、時刻合わせ（MLX）。"""

import wave

import config

REVIEW_DEVICE = "mps"
FOLDERS = {
    "wl": "whisper-large-v3-mlx",
    "qa": "Qwen3-ASR-1.7B-bf16",
    "pk": "parakeet-tdt_ctc-0.6b-ja",
}
ASIDE = ()  # ほかの認識器と同時に進めるもの
TEMPERATURES = (0.0, 0.2, 0.4, 0.6, 0.8, 1.0)


def read_wav(path):
    import numpy as np

    with wave.open(str(path), "rb") as f:
        return np.frombuffer(f.readframes(f.getnframes()), dtype="<i2").astype(np.float32) / 32768


def load(name, model, language):
    """（断片の一覧を文字の一覧にする関数, 一度に渡す数）"""
    if name == "wl":
        import mlx_whisper

        options = dict(path_or_hf_repo=model, language=language, task="transcribe", verbose=None)
        options |= dict(temperature=TEMPERATURES, condition_on_previous_text=False)
        return lambda wavs: [mlx_whisper.transcribe(read_wav(w), **options)["text"] for w in wavs], 1
    from mlx_audio.stt import load as load_stt

    engine, options = load_stt(model, strict=True), {}
    if name == "qa":
        options = dict(language={"ja": "Japanese", "en": "English"}[language], max_tokens=1024, temperature=0.0)
    return lambda wavs: [engine.generate(str(w), **options).text for w in wavs], 1


def aligner(language):
    """（音声, 本文）から、語ごとの（文字, 始まり, 終わり）を返す関数。長すぎる本文では空。"""
    import mlx.core as mx
    from mlx_whisper.audio import pad_or_trim, log_mel_spectrogram
    from mlx_whisper.load_models import load_model
    from mlx_whisper.tokenizer import get_tokenizer
    from mlx_whisper.timing import find_alignment

    model = load_model(str(config.MODELS / FOLDERS["wl"]), dtype=mx.float16)
    tok = get_tokenizer(
        True, num_languages=model.num_languages, language=language, task="transcribe"
    )

    def run(piece, text):
        tokens = tok.encode(text)
        if not tokens or len(tokens) + 6 > model.dims.n_text_ctx:
            return []
        piece = mx.array(piece)
        mel = log_mel_spectrogram(pad_or_trim(piece), n_mels=model.dims.n_mels)
        words = find_alignment(
            model, tok, tokens, mel.astype(mx.float16), len(piece) // 160
        )
        return [(w.word, w.start, w.end) for w in words]

    return run
