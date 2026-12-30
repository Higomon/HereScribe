"""短い録音を EfficientAT で分類する。分類だけに使い、認識器に渡す音は変えない。"""

import numpy as np

from download import matches

MODEL = "efficientat-mn10-as.onnx"
SHA = "bec20620ab8be5e41297b45845f6fb116fbe42cd4da339ad7d44f27630b7a504"
# EfficientAT の AudioSet 527 クラス。発話〜ささやき、咳・咳払い・くしゃみ。
VOICE = slice(0, 16)
COUGH = slice(47, 50)


def window(pcm):
    """16 kHz モノラルを 32 kHz に変換。短すぎると出力が飽和するため 10 秒まで繰り返す。"""
    from scipy.signal import resample_poly

    samples = resample_poly(pcm.astype(np.float32) / 32768, 2, 1)
    samples = samples / max(0.0001, np.max(np.abs(samples))) * 0.5
    return np.resize(samples, (1, 320000))


class Classifier:
    def __init__(self, folder):
        path = folder / MODEL
        if not matches(path, SHA):
            raise ValueError("音の分類に使うモデルが想定と違います。")
        import onnxruntime as ort

        options = ort.SessionOptions()
        options.intra_op_num_threads = 2
        self.model = ort.InferenceSession(str(path), options, providers=["CPUExecutionProvider"])

    def scores(self, pcm):
        result = self.model.run(["probabilities"], {"samples": window(pcm)})[0]
        if result.shape != (1, 527) or not np.isfinite(result).all():
            raise ValueError("音の分類結果が想定と違います。")
        return float(result[0, VOICE].max()), float(result[0, COUGH].max())
