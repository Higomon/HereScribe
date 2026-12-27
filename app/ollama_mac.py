"""Ollama を Mac に入れて動かす。setup_ollama.py から使う。"""

import os
from pathlib import Path
import plistlib
import re
import shutil
import subprocess
import tempfile
import time

import config
from ollama import running

URL = "https://ollama.com/download/Ollama-darwin.zip"
TEAM = "3MU9H2V9Y9"  # Ollama の開発元の署名
PLACES = [Path("/Applications"), Path.home() / "Applications"]
AGENT = "herescribe.ollama-no-disk-cache"
# Ollama は、渡した本文から作った途中のデータをディスクに残す。ノートを消しても残るので、残させない。
# launchctl の設定は Mac の再起動で消えるため、ログインのたびに実行する。先に Ollama が起動していたら、
# 使われていないときだけ起動し直す。
NO_DISK_CACHE = """
/bin/launchctl setenv OLLAMA_KV_CACHE_DISK_SIZE 0
pid=$(/usr/bin/pgrep -o -U "$(/usr/bin/id -u)" -x ollama) || exit 0
app=$(/bin/ps -o command= -p "$pid" | /usr/bin/sed -n 's#/Contents/Resources/ollama serve.*##p')
[ -d "$app" ] || exit 0
/bin/ps eww -o command= -p "$pid" | /usr/bin/grep -q ' OLLAMA_KV_CACHE_DISK_SIZE=0' && exit 0
/usr/bin/curl -s -m 5 "http://127.0.0.1:PORT/api/ps" | /usr/bin/grep -q '"name"' && exit 0
/usr/bin/pkill -U "$(/usr/bin/id -u)" -x Ollama
for i in 1 2 3 4 5 6 7 8 9 10; do /bin/kill -0 "$pid" 2>/dev/null || break; /bin/sleep 1; done
/usr/bin/open -g "$app"
"""


def signed(app):
    check = subprocess.run(["/usr/bin/codesign", "--verify", "--deep", "--strict", str(app)])
    shown = subprocess.run(["/usr/bin/codesign", "-dv", str(app)], capture_output=True, text=True)
    return check.returncode == 0 and f"TeamIdentifier={TEAM}" in shown.stderr


def install():
    for place in PLACES:
        if (place / "Ollama.app").is_dir():
            return place / "Ollama.app"
    place = next(p for p in PLACES if os.access(p, os.W_OK) or p == PLACES[-1])
    place.mkdir(exist_ok=True)
    print("Ollama を取り寄せます。", flush=True)
    with tempfile.TemporaryDirectory() as tmp:
        archive = Path(tmp) / "ollama.zip"
        subprocess.run(["/usr/bin/curl", "-fsSL", "--retry", "3", "-o", archive, URL], check=True)
        subprocess.run(["/usr/bin/ditto", "-xk", archive, tmp], check=True)
        app = Path(tmp) / "Ollama.app"
        if not signed(app):
            raise SystemExit("Ollama の署名を確かめられないため、入れずに止めました。")
        shutil.move(app, place / "Ollama.app")
    return place / "Ollama.app"


def start(app):
    subprocess.run(["/usr/bin/open", "-g", str(app)], check=True)
    for _ in range(60):
        if running():
            return
        time.sleep(1)
    # 初回は、Ollama 自身が ollama コマンドの登録のためにパスワードを求め、返事があるまで起動しない。
    raise SystemExit(
        "Ollama の起動を待っています。Mac に Ollama のパスワードの確認画面が出ていたら、"
        "利用者本人が許可してください（ollama コマンドの登録のためです）。"
        "そのあと、もう一度実行してください。"
    )


def keeps_nothing():
    """動いている Ollama が、途中のデータをディスクに残さない設定か。"""
    found = subprocess.run(["/usr/bin/pgrep", "-x", "ollama"], capture_output=True, text=True).stdout.split()
    shown = subprocess.run(
        ["/bin/ps", "eww", "-o", "command=", "-p", ",".join(found) or "0"], capture_output=True, text=True, errors="replace"
    )
    lines = [line for line in shown.stdout.splitlines() if re.search(r"ollama serve( |$)", line)]
    return bool(lines) and all(" OLLAMA_KV_CACHE_DISK_SIZE=0" in line for line in lines)


def stop_disk_cache():
    """途中のデータをディスクに残さないようにする。動いている Ollama には、起動し直して効かせる。"""
    was_running = running()
    path = Path.home() / "Library/LaunchAgents" / f"{AGENT}.plist"
    path.parent.mkdir(exist_ok=True)
    script = NO_DISK_CACHE.replace("PORT", str(config.values["ollama_port"]))
    path.write_bytes(plistlib.dumps(dict(Label=AGENT, ProgramArguments=["/bin/sh", "-c", script], RunAtLoad=True)))
    domain = f"gui/{os.getuid()}"
    subprocess.run(["/bin/launchctl", "bootout", f"{domain}/{AGENT}"], capture_output=True)
    subprocess.run(["/bin/launchctl", "bootstrap", domain, str(path)], capture_output=True)
    for _ in range(30 if was_running else 1):
        time.sleep(1)
        if running() and keeps_nothing():
            return
    if was_running:
        print("Ollama が途中のデータをディスクに残さない設定は、次に Ollama を起動したときから効きます。")


def installed():
    return any((p / "Ollama.app").is_dir() for p in PLACES)


def folder():
    """モデルが入るディスクの場所。空きを調べるのに使う。"""
    return Path.home()


def wake():
    """Mac では、Ollama 自身がログインのときに起動する。"""


def fetch(model):
    """Ollama を通さない取り寄せ。Mac では要らない。"""
    return False
