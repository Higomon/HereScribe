"""Ollama を、HereScribeのフォルダの中だけに置いて動かす。setup_ollama.py から使う。

すでに動いている Ollama があれば、それを使い、入れない。
"""

import contextlib
import json
import os
import shutil
import subprocess
import threading
import time
import zipfile

import config
import download
import ollama
import system

VERSION = "0.40.25"
URL = f"https://github.com/ollama/ollama/releases/download/v{VERSION}/ollama-windows-amd64.zip"
SHA = "200af8fb0c11526e1f35fff6302edd18908e571da77d30a228eeed49a73b0ec1"
REGISTRY = "https://registry.ollama.ai/v2/library"
PLACE = config.HOME / "ollama"
STORE = config.MODELS / "ollama"
PROGRAM = PLACE / "ollama.exe"
NO_DISK_CACHE = "OLLAMA_KV_CACHE_DISK_SIZE"  # 渡した本文から作った途中のデータを、ディスクに残させない
starting = threading.Lock()


def installed():
    return PROGRAM.is_file()


def version():
    with contextlib.suppress(OSError, ValueError):
        return (PLACE / "version").read_text().strip()
    return ""


def install():
    if not installed() or version() != VERSION:
        print("Ollama を取り寄せます（約 1.8 GB）。", flush=True)
        archive, fresh = config.HOME / "ollama.zip", config.HOME / "ollama.new"
        download.fetch(URL, archive, SHA)
        shutil.rmtree(fresh, ignore_errors=True)
        with zipfile.ZipFile(archive) as z:
            z.extractall(fresh)
        (fresh / "version").write_text(VERSION)
        old = config.HOME / "ollama.old"
        shutil.rmtree(old, ignore_errors=True)
        if PLACE.exists():
            PLACE.rename(old)
        try:
            system.swap(fresh, PLACE)
        except OSError:
            if old.exists():
                old.rename(PLACE)
            raise
        shutil.rmtree(old, ignore_errors=True)
        archive.unlink()
    return PROGRAM


def start(program):
    """画面のない子プロセスとして動かす。HereScribeを終えると、いっしょに終わる。"""
    with starting:
        if ollama.running():
            return
        env = {k: v for k, v in os.environ.items() if not k.upper().startswith("OLLAMA_")}
        env.update(
            OLLAMA_HOST=f"{ollama.HOST}:{config.values['ollama_port']}",
            OLLAMA_MODELS=str(STORE),
            OLLAMA_NO_CLOUD="1",
            **{NO_DISK_CACHE: "0"},
        )
        STORE.mkdir(parents=True, exist_ok=True)
        with (config.HOME / "ollama.log").open("wb") as log:
            subprocess.Popen(
                [str(program), "serve"], env=env, stdin=subprocess.DEVNULL, stdout=log, stderr=log, **system.APART
            )
        for _ in range(60):
            if ollama.running():
                return
            time.sleep(1)
    raise SystemExit("Ollama を起動できませんでした。セキュリティソフトが止めていないか確かめてください。")


def folder():
    """モデルが入るディスクの場所。空きを調べるのに使う。"""
    return config.MODELS if config.MODELS.is_dir() else config.HOME


def wake():
    """HereScribeを始めるときに、入れてある Ollama も動かす。"""
    if installed() and not ollama.running():
        start(PROGRAM)


def stop_disk_cache():
    """もとから使っている Ollama には、次に起動したときから効かせる。"""
    if ollama.running() and not installed():
        system.set_user_variable(NO_DISK_CACHE, "0")
        print("Ollama が途中のデータをディスクに残さない設定は、次に Ollama を起動したときから効きます。")


def fetch(model):
    """標準のモデルを、Ollama を通さずに取り寄せる。

    新しいプログラムの通信を黙って止めるセキュリティソフトがあり、そこでは Ollama の取り寄せが進まないため。
    """
    if not installed():
        return False
    name, tag = model.split(":")
    shown = config.HOME / "manifest.json"
    download.fetch(f"{REGISTRY}/{name}/manifests/{tag}", shown)
    manifest = json.loads(shown.read_text())
    blobs = STORE / "blobs"
    blobs.mkdir(parents=True, exist_ok=True)
    for layer in (manifest["config"], *manifest["layers"]):
        sha = layer["digest"].removeprefix("sha256:")
        download.fetch(f"{REGISTRY}/{name}/blobs/sha256:{sha}", blobs / f"sha256-{sha}", sha)
    place = STORE / "manifests/registry.ollama.ai/library" / name
    place.mkdir(parents=True, exist_ok=True)
    system.swap(shown, place / tag)
    if model not in [m["name"] for m in ollama.models()]:
        raise SystemExit("モデルを読み込めませんでした。もう一度実行してください。")
    return True
