"""発話の抜けや誤認識が疑われる区間を FireRedVAD でも確かめる。入力は 16 kHz の PCM。"""

import numpy as np

from download import matches

MODEL = "fireredvad_vad.onnx"
STATS = "cmvn.ark"
SHA = {
    MODEL: "0e1bf6fe1b16738ef26cf28bfa00286e0225b8ecfa825a5b6b0e0e412b24d517",
    STATS: "c87f6f13edf0f0ec7535ddfc9cc3387d9268cb234b70182d566c5e2edf3ca473",
}


def continuous(probabilities):
    """10 ms 刻み。直近 5 フレームの平均が 0.4 以上の状態が 0.8 秒続いたか。"""
    if len(probabilities) < 80:
        return False
    score = np.convolve(probabilities, np.ones(5) / 5, mode="full")[:len(probabilities)]
    edges = np.flatnonzero(np.diff(np.r_[0, score >= 0.4, 0]))
    return bool(np.any(edges[1::2] - edges[::2] >= 80))


class Detector:
    def __init__(self, folder):
        if not all(matches(folder / name, sha) for name, sha in SHA.items()):
            raise ValueError("FireRedVAD のモデルが想定と違います。")
        import onnxruntime as ort

        options = ort.SessionOptions()
        options.intra_op_num_threads = 3
        self.model = ort.InferenceSession(str(folder / MODEL), options, providers=["CPUExecutionProvider"])
        # 固定した Kaldi の行列のヘッダーは 15 バイト。末尾の列にフレーム数が入る。
        stats = np.fromfile(folder / STATS, dtype="<f8", offset=15).reshape(2, 81)
        self.mean = stats[0, :80] / stats[0, 80]
        self.std = np.sqrt(stats[1, :80] / stats[0, 80] - self.mean**2)
        bins = np.linspace(np.log1p(20 / 700), np.log1p(8000 / 700), 82)
        freq = np.log1p(np.arange(257) * 16000 / 512 / 700)[:, None]
        self.mel = np.maximum(0, 1 - np.abs(freq - bins[1:-1]) / (bins[1] - bins[0])).astype("float32")
        self.window = (np.hanning(400) ** 0.85).astype("float32")

    def speech(self, audio):
        if len(audio) < 400 + 79 * 160:
            return False
        # Kaldi 互換の 80 次元の対数メル特徴量。元の PCM を書き換えない。
        frames = np.lib.stride_tricks.sliding_window_view(audio, 400)[::160].astype("float32")
        frames -= frames.mean(axis=1, keepdims=True)
        frames[:, 1:] -= 0.97 * frames[:, :-1]
        frames[:, 0] *= 0.03
        power = abs(np.fft.rfft(frames * self.window, 512))**2
        logmel = np.log(np.maximum(power @ self.mel, np.finfo("float32").eps))
        features = ((logmel - self.mean) / self.std).astype("float32")
        return continuous(self.model.run(None, {"feat": features[None]})[0].ravel())
