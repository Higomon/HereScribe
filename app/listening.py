"""「声を強調」した音の用意。文字起こしのあとか、ノートを開いたときに、1 本ずつ裏で作る。音を作るのは clear_voice.py。

元の録音は変えない。作った音はノートと一緒に置き、音声を消すときに一緒に消える。
"""

import contextlib
import os
from pathlib import Path
import subprocess
import sys
import threading
import time

import audio_place
import config
from clear_voice import MODEL
import jobs
import system

PART = "clear.part"
wake = threading.Condition(jobs.lock)
waiting = []  # 番号。あとから開いたノートを先にする
failed = set()  # 作れなかったもの。次に起動するまで、やり直さない
now = None  # (番号, プロセス)
percent = 0
began = float("inf")  # 受付を始めた時刻


def path(j):
    return jobs.directory(j) / jobs.CLEAR


def able(j):
    return bool(j.get("finished")) and jobs.has_audio(j) and (config.MODELS / MODEL).is_file()


def view(j):
    """画面に渡す状態。できていれば ready、用意の途中なら %、作れないなら none。頼まれていなければ、何も付けない。"""
    key = j["id"]
    if not able(j) or key in failed:
        return dict(clear="none")
    if path(j).is_file():
        return dict(clear="ready", clearBytes=path(j).stat().st_size)
    if now and now[0] == key:
        return dict(clear=percent)
    return dict(clear=0) if key in waiting else {}


def ask(j):
    with wake:
        if view(j):
            return
        waiting.insert(0, j["id"])
        wake.notify()


def due():
    """文字起こしが済んだばかりのノート。開いたときに待たせないよう、頼まれる前に作る。"""
    if jobs.active:
        return None
    new = [j for j in jobs.store.living() if (j.get("finished") or 0) >= began]
    return next((j["id"] for j in new if not view(j)), None)


def make(j):
    """用意できたら True。途中でノートや音声が消えたら、やめる。"""
    global now, percent
    folder = jobs.directory(j)
    part = folder / PART
    command = [*system.PYTHON, str(Path(__file__).with_name("clear_voice.py"))]
    command += [str(audio_place.find(j, folder)), str(part), str(j.get("duration") or 0)]
    env = dict(os.environ, HERESCRIBE_HOME=str(config.HOME))
    with jobs.lock:
        if jobs.shutdown.is_set():
            return True
        process = subprocess.Popen(
            command, env=env, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, text=True, **system.APART
        )
        now, percent = (j["id"], process), 0
    gone = False
    try:
        with process.stdout:
            for line in process.stdout:
                percent = int(line)
                gone = not (jobs.store.holds(j) and jobs.has_audio(j))
                if gone:
                    system.terminate(process)
                    break
        done = process.wait() == 0
        with jobs.lock:
            if gone or jobs.shutdown.is_set() or not (jobs.store.holds(j) and jobs.has_audio(j)):
                return True
            if done:
                system.swap(part, path(j))
            return done
    finally:
        now = None
        with contextlib.suppress(OSError):
            part.unlink(missing_ok=True)


def loop():
    while not jobs.shutdown.is_set():
        with wake:
            if not waiting:
                wake.wait(1)
            key = waiting.pop(0) if waiting else due()
            if not key:
                continue
            j = jobs.store.get(key)
        if not j or not able(j):
            continue
        try:
            done = make(j)
        except (OSError, ValueError) as exc:
            print("声を強調した音:", type(exc).__name__, file=sys.stderr, flush=True)
            done = False
        if not done:
            failed.add(key)


def run():
    global began
    began = time.time()
    for j in jobs.store.all():  # 前回、途中で止まったもの
        with contextlib.suppress(OSError):
            (jobs.directory(j) / PART).unlink(missing_ok=True)
    threading.Thread(target=loop, daemon=True).start()


def close():
    jobs.shutdown.set()
    with jobs.lock:
        making = now
    if making:
        system.terminate(making[1])
