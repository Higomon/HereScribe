"""認識と話者分離のモデルを取り寄せる。導入のときに 1 回だけ呼ばれる。

版と SHA-256 を固定しているので、配布元の中身が変わったときは使わずに止まる。
通信するのはこのときだけで、録音の処理中は通信しない。
"""

import os
from pathlib import Path
import shutil
import sys
import tarfile

sys.path.insert(0, str(Path(__file__).resolve().parent))
import config
from diarize import EMBEDDING, SEGMENTATION
from download import check, fetch, matches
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
PARAKEET = "sherpa-onnx-nemo-parakeet-tdt_ctc-0.6b-ja-35000-int8"
PARAKEET_FILES = {
    "model.int8.onnx": (655542604, "3addd00ef5bd1742078389e540b77394e4a508bdf2f4c9ad1b4a76d93e76598e"),
    "tokens.txt": (28557, "732f64c53909f2620c713f4106b487d92e6f54a6915b3cd3d1dbd32f9f4f392a"),
}
RELEASES = "https://github.com/k2-fsa/sherpa-onnx/releases/download/"
SEGMENTATION_URL = (
    RELEASES
    + "speaker-segmentation-models/sherpa-onnx-pyannote-segmentation-3-0.tar.bz2"
)
SEGMENTATION_SHA = "220ad67ca923bef2fa91f2390c786097bf305bceb5e261d4af67b38e938e1079"
# 配布元のフォルダ名のつづり（recongition）はこのままで正しい。
EMBEDDING_URL = RELEASES + "speaker-recongition-models/" + EMBEDDING
EMBEDDING_SHA = "53cab20ba8f2eb2f6e2d89ecc18e88ef3222169b61b4419cbc13666744a4574b"


def fetch_hub(name, owner, revision, files):
    folder = config.MODELS / name
    folder.mkdir(parents=True, exist_ok=True)
    for file, (_, sha) in files.items():
        fetch(f"https://huggingface.co/{owner}/{name}/resolve/{revision}/{file}", folder / file, sha)


def fetch_archive(url, files):
    """圧縮されたものから、使うファイルだけを取り出す。files は 中の場所: SHA-256。"""
    if all(matches(config.MODELS / file, sha) for file, sha in files.items()):
        return
    archive = config.MODELS / "download.tar.bz2"
    fetch(url, archive)
    with tarfile.open(archive) as tar:
        for file, sha in files.items():
            target = config.MODELS / file
            target.parent.mkdir(parents=True, exist_ok=True)
            with target.open("wb") as out:
                shutil.copyfileobj(tar.extractfile(file), out)
            check(target, sha)
    archive.unlink()


def main():
    os.umask(0o077)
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
    if system.WINDOWS:
        print("parakeet-tdt_ctc-0.6b-ja（0.7 GB）", flush=True)
        fetch_archive(
            f"{RELEASES}asr-models/{PARAKEET}.tar.bz2",
            {f"{PARAKEET}/{file}": sha for file, (_, sha) in PARAKEET_FILES.items()},
        )
    print("話者分離のモデル", flush=True)
    fetch_archive(SEGMENTATION_URL, {SEGMENTATION: SEGMENTATION_SHA})
    fetch(EMBEDDING_URL, config.MODELS / EMBEDDING, EMBEDDING_SHA)
    ready.touch()


if __name__ == "__main__":
    try:
        main()
    except config.ConfigError as exc:
        raise SystemExit(str(exc)) from None
    except OSError as exc:
        raise SystemExit(f"取り寄せに失敗しました。通信と空き容量を確かめて、もう一度実行してください。\n{exc}") from None
