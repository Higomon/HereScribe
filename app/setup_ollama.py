"""Ollama が無ければ入れて起動し、メモリに合うモデルを 1 つ取り寄せる。"""

import http.client
import json
from pathlib import Path
import shutil
import subprocess
import sys

sys.path.insert(0, str(Path(__file__).resolve().parent))
import config
import ollama
import system
from catalogue import SIZES, choose
from ollama import running

if system.WINDOWS:
    from ollama_windows import fetch, folder, install, installed, start, stop_disk_cache, wake  # noqa: F401
else:
    from ollama_mac import fetch, folder, install, installed, start, stop_disk_cache, wake  # noqa: F401


def pull(model):
    conn = http.client.HTTPConnection(ollama.HOST, config.values["ollama_port"], timeout=600)
    conn.request("POST", "/api/pull", json.dumps(dict(model=model)))
    shown = -1
    with conn.getresponse() as response:
        for line in response:
            data = json.loads(line)
            if data.get("error"):
                raise SystemExit(f"モデルを取り寄せられませんでした: {data['error']}")
            if data.get("total"):
                percent = 100 * data.get("completed", 0) // data["total"]
                if percent // 10 != shown:
                    shown = percent // 10
                    print(f"  {percent}%", flush=True)
    if model not in [m["name"] for m in ollama.models()]:
        raise SystemExit("モデルを取り寄せられませんでした。もう一度実行してください。")


def main():
    if "--no-disk-cache" in sys.argv:
        # Ollama は入れない。すでにあるときだけ設定する。
        if running() or installed():
            stop_disk_cache()
        return
    stop_disk_cache()
    if not running():
        start(install())
    ready = ollama.default()
    if ready:
        print(f"入っているモデルを使います: {ready}")
        return
    model = choose(ollama.memory())
    if not model:
        print("メモリが足りないため、校正と文書作成は使えません。文字起こしは使えます。")
        return
    need = round(SIZES[model] + 5)
    if shutil.disk_usage(folder()).free < need * 10**9:
        raise SystemExit(f"空き容量が足りません。約 {need} GB 必要です。")
    print(f"{model} を取り寄せます（約 {SIZES[model]:.0f} GB）。", flush=True)
    if not fetch(model):
        pull(model)


if __name__ == "__main__":
    try:
        system.prepare()
        main()
    except (ollama.OllamaError, config.ConfigError) as exc:
        raise SystemExit(str(exc)) from None
    except (OSError, subprocess.SubprocessError, http.client.HTTPException) as exc:
        raise SystemExit(f"Ollama を用意できませんでした。もう一度実行してください。\n{exc}") from None
