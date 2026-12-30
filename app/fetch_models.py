"""認識と話者分離のモデルを取り寄せる。導入のときに 1 回だけ呼ばれる。

版と SHA-256 を固定しているので、配布元の中身が変わったときは使わずに止まる。
通信するのはこのときだけで、録音の処理中は通信しない。
"""

import os
from pathlib import Path
import shutil
import sys

sys.path.insert(0, str(Path(__file__).resolve().parent))
import config
from clear_voice import MODEL as CLEAR
from diarize import EMBEDDING, SEGMENTATION
from download import fetch
import system

# モデル: (配布元, リビジョン, {ファイル: (大きさ, SHA-256)})。まず、Mac で使うもの
HUB = {
    "whisper-large-v3-mlx": (
        "mlx-community",
        "49e6aa286ad60c14352c404340ded53710378a11",
        {
            "config.json": (269, "34982ce6ae286095000f82ae9583b3431639e8b092bf60c961f203745e6500e3"),
            "weights.npz": (3083520416, "05ff791ce3630fae47e7c51004e9666204d786246ec07cac6110af768099b40d"),
        },
    ),
    "Qwen3-ASR-1.7B-bf16": (
        "mlx-community",
        "e1f6c266914abc5a46e8756e02580f834a6cf8a7",
        {
            "chat_template.json": (1161, "75a8cfca24f00de72d796fbfed6858fc9614ef3dabd8696684cc3bc03a9c58ff"),
            "config.json": (6983, "62fe9a2ba2de536820229e126fdfb35f9910b9a337dc46d3737c3b1ac0a9caa9"),
            "generation_config.json": (142, "1da527824d81e07118facff437e03f2e24a23311e3bdeb2368973fe77e5f275c"),
            "merges.txt": (1671853, "8831e4f1a044471340f7c0a83d7bd71306a5b867e95fd870f74d0c5308a904d5"),
            "model.safetensors": (4076186653, "2f080a3b769ae469aeaaa2dcb9e13a94141e54c9e6d5a7aa63392e0dc5a51789"),
            "model.safetensors.index.json": (51384, "a3ee6037ec82e95dc8577216ac84cf0b3c92cfefc099cf20b2296571f2fb3fc0"),
            "preprocessor_config.json": (330, "45e120a4eda2c20c5d7f2ea9354e63536bf35e27aa573fb7cdf78017b378770d"),
            "tokenizer_config.json": (12487, "4942d005604266809309cabc9f4e9cb89ce855d59b14681fdc0e1cc62ea26c4c"),
            "vocab.json": (2776833, "ca10d7e9fb3ed18575dd1e277a2579c16d108e32f27439684afa0e10b1440910"),
        },
    ),
    "parakeet-tdt_ctc-0.6b-ja": (
        "mlx-community",
        "e3810190ff521dcd208bc444a71bf877f3864566",
        {
            "config.json": (165040, "d66bcff9dcde3f31b3ec25b77d6bdc02c42abfdce739d1d32b5bd854c4931fe0"),
            "model.safetensors": (2490161604, "a881c181c50566a3f3d7dc2d9df5512087a433d4bff329eacbed36cffded9480"),
            "tokenizer.model": (276622, "09837fc906acd1cebf1f2daf072728b901173c55773fbd33a860faf7a0ca149d"),
            "tokenizer.vocab": (41610, "1dd9c7f2e61829cd04b991f91a0398902c75788e82172f54e66fd4bf180de092"),
            "vocab.txt": (20285, "094ae331c119441155b3a845eed2be1e4a9e01c984aebde54a119d4f3a8b40a0"),
        },
    ),
}
# Windows（NVIDIA の GPU）で使うもの
HUB_WINDOWS = {
    "faster-whisper-large-v3": (
        "Systran",
        "edaa852ec7e145841d8ffdb056a99866b5f0a478",
        {
            "config.json": (2394, "a9306624f5ec14270a014b647e5c316b6e03a662c369758d1b90697a7b0655b9"),
            "model.bin": (3087284237, "69f74147e3334731bc3a76048724833325d2ec74642fb52620eda87352e3d4f1"),
            "preprocessor_config.json": (340, "7ccc62c6f2765af1f3b46c00c9b5894426835a05021c8b9c01eecb6dfb542711"),
            "tokenizer.json": (2480617, "6d8cbd7cd0d8d5815e478dac67b85a26bbe77c1f5e0c6d76d1ce2abc0e5f21ca"),
            "vocabulary.json": (1068114, "c69260f2ab26d659b7c398f9a2b2b48ed0df16c3b47d7326782fd9cba71690c1"),
        },
    ),
    "Qwen3-ASR-1.7B": (
        "Qwen",
        "7278e1e70fe206f11671096ffdd38061171dd6e5",
        {
            "chat_template.json": (1161, "75a8cfca24f00de72d796fbfed6858fc9614ef3dabd8696684cc3bc03a9c58ff"),
            "config.json": (6194, "2e74a751548b8ad7d7526d29365ad8144c345d8b412b1152d25dc6698452712f"),
            "generation_config.json": (142, "1da527824d81e07118facff437e03f2e24a23311e3bdeb2368973fe77e5f275c"),
            "merges.txt": (1671853, "8831e4f1a044471340f7c0a83d7bd71306a5b867e95fd870f74d0c5308a904d5"),
            "model-00001-of-00002.safetensors": (4220320824, "a4cd1f1a04d90b757dc7f7dd26254e69a013b19e80efe590a83c6a3bde8608d6"),
            "model-00002-of-00002.safetensors": (478200688, "6e0b9d9e09e2e0238e7ef3cc8a484ab387e91b90f1900bedf88bc92d7929ccfc"),
            "model.safetensors.index.json": (64821, "f994739fe38e5210b9e3e8ce6c6307315e2ceac3cb630e7b7414d69dce520f60"),
            "preprocessor_config.json": (330, "45e120a4eda2c20c5d7f2ea9354e63536bf35e27aa573fb7cdf78017b378770d"),
            "tokenizer_config.json": (12487, "4942d005604266809309cabc9f4e9cb89ce855d59b14681fdc0e1cc62ea26c4c"),
            "vocab.json": (2776833, "ca10d7e9fb3ed18575dd1e277a2579c16d108e32f27439684afa0e10b1440910"),
        },
    ),
}
# 日本語の聞き取り（Windows）と、話者分離。GitHub の配布は同じ名前のまま中身が変わるので、版を固定できる所から取る。
HUB_WINDOWS["sherpa-onnx-nemo-parakeet-tdt_ctc-0.6b-ja-35000-int8"] = (
    "csukuangfj",
    "bef18eb066808c90bd0f5df5be685767b0732de8",
    {
        "model.int8.onnx": (655542604, "3addd00ef5bd1742078389e540b77394e4a508bdf2f4c9ad1b4a76d93e76598e"),
        "tokens.txt": (28557, "732f64c53909f2620c713f4106b487d92e6f54a6915b3cd3d1dbd32f9f4f392a"),
    },
)
SEGMENTATION_FROM = "csukuangfj/sherpa-onnx-pyannote-segmentation-3-0/resolve/9403a6902bb58e3d5ae8c7e77c3422de279db2e0/model.onnx"
SEGMENTATION_SHA = "220ad67ca923bef2fa91f2390c786097bf305bceb5e261d4af67b38e938e1079"
EMBEDDING_FROM = f"csukuangfj/speaker-embedding-models/resolve/7829dca2f727a909e19d85983779c16db91a8f98/{EMBEDDING}"
EMBEDDING_SHA = "53cab20ba8f2eb2f6e2d89ecc18e88ef3222169b61b4419cbc13666744a4574b"
CLEAR_FROM = f"Ceva-IP/DPDFNet/resolve/dd6818d00f50c836fed43a6243ebe49116de5964/onnx/{CLEAR}"
CLEAR_SHA = "899d4f23f3ff86edbffa8c537e4bcbdc49da1b4e84e0ef390611e0604a3b26cb"
SITE = "https://huggingface.co/"


def fetch_alignment(folder):
    from speech_review import ALIGNMENT_HASHES

    source = "jonatasgrosman/wav2vec2-large-xlsr-53-japanese/resolve/cf031e020336460d15a417eba710bbc5bb43be9a/"
    folder.mkdir(parents=True, exist_ok=True)
    for name, sha in ALIGNMENT_HASHES.items():
        fetch(SITE + source + name, folder / name, sha)


def fetch_hub(name, owner, revision, files):
    folder = config.MODELS / name
    folder.mkdir(parents=True, exist_ok=True)
    for file, (_, sha) in files.items():
        fetch(f"{SITE}{owner}/{name}/resolve/{revision}/{file}", folder / file, sha)


def fetch_firered(folder):
    """発声を再確認する。誤認識の印と候補の復元には別の保存先を使う。"""
    import fire_vad

    folder.mkdir(parents=True, exist_ok=True)
    sources = {
        fire_vad.MODEL: "twmht/FireRedVAD-VAD-onnx/resolve/6601a300be0badbeaf6d150f2ffe6f53343ce479/fireredvad_vad.onnx",
        fire_vad.STATS: "FireRedTeam/FireRedVAD/resolve/7990aaccc6b7aec1e527743bd30201f2c4a03b8c/VAD/cmvn.ark",
    }
    for name, source in sources.items():
        fetch(SITE + source, folder / name, fire_vad.SHA[name])


def fetch_events(folder):
    import sound_events

    source = "Chris-Kode/efficientat-mn10-as-onnx/resolve/81f0e383972c52b354de924778fec25b2a4a29d3/"
    folder.mkdir(parents=True, exist_ok=True)
    fetch(SITE + source + sound_events.MODEL, folder / sound_events.MODEL, sound_events.SHA)


def fetch_review():
    from speech_review import MODEL

    folder = config.MODELS / MODEL
    fetch_alignment(folder)
    # 発声確認にだけ使う。候補を復元する試験機能のフォルダと分ける。
    fetch_firered(folder / "vad")
    fetch_events(folder)


def main():
    os.umask(0o077)
    if sys.argv[1:] == ["--firered-only"]:
        fetch_firered(config.MODELS / "FireRedVAD")
        return
    if sys.argv[1:] == ["--review-only"]:
        fetch_review()
        return
    hub = HUB_WINDOWS if system.WINDOWS else HUB
    ready = config.MODELS / "ready"
    config.MODELS.mkdir(mode=system.PRIVATE, parents=True, exist_ok=True)
    ready.unlink(missing_ok=True)
    need = sum(
        size
        for name, (_, _, files) in hub.items()
        for file, (size, _) in files.items()
        if not (config.MODELS / name / file).is_file()
    )
    if shutil.disk_usage(config.MODELS).free < need + 5 * 10**9:
        raise SystemExit(f"空き容量が足りません。約 {need / 1e9 + 5:.0f} GB 必要です。")
    for name, (owner, revision, files) in hub.items():
        print(f"{name}（{sum(s for s, _ in files.values()) / 1e9:.1f} GB）", flush=True)
        fetch_hub(name, owner, revision, files)
    print("話者分離のモデル", flush=True)
    (config.MODELS / SEGMENTATION).parent.mkdir(exist_ok=True)
    fetch(SITE + SEGMENTATION_FROM, config.MODELS / SEGMENTATION, SEGMENTATION_SHA)
    fetch(SITE + EMBEDDING_FROM, config.MODELS / EMBEDDING, EMBEDDING_SHA)
    print("聞くための音を作るモデル", flush=True)
    fetch(SITE + CLEAR_FROM, config.MODELS / CLEAR, CLEAR_SHA)
    print("日本語の誤認識を確認するモデル（約 1.3 GB）", flush=True)
    try:
        if shutil.disk_usage(config.MODELS).free >= 6_300_000_000:
            fetch_review()
        else:
            print("空き容量が少ないため、誤認識の確認を省略します。", flush=True)
    except (OSError, SystemExit) as exc:
        print(f"誤認識の確認を省略します。{exc}", file=sys.stderr, flush=True)
    (config.MODELS / "download.tar.bz2").unlink(missing_ok=True)  # 前の版が残したもの
    ready.touch()


if __name__ == "__main__":
    try:
        main()
    except config.ConfigError as exc:
        raise SystemExit(str(exc)) from None
    except OSError as exc:
        raise SystemExit(f"取り寄せに失敗しました。通信と空き容量を確かめて、もう一度実行してください。\n{exc}") from None
