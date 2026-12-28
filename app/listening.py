"""「声を強調」した音の用意。文字起こしのあとか、ノートを開いたときに、1 本ずつ裏で作る。音を作るのは clear_voice.py。

元の録音は変えない。作った音はノートと一緒に置き、音声を消すときに一緒に消える。
"""

import contextlib
import os
from pathlib import Path
import shutil
import subprocess
import sys
import threading
import time

import audio_files
import audio_place
import config
from clear_voice import MODEL
import jobs
import system

PART = "clear.part"
OLD = "clear.m4a"  # 0.1.20 までの音。60 秒ごとに 0.04 秒欠けるので、作り直す
SPARE = 500_000_000  # 作るときに残っていてほしい空き。文字起こしの保存を妨げない
STUCK = 600  # 進まなくなったと見なす秒数
wake = threading.Condition(jobs.lock)
waiting = []  # 番号。あとから開いたノートを先にする
failed = set()  # 作れなかったもの。次に起動するまで、やり直さない
now = None  # (番号, プロセス)。始める前は (番号, None)
percent = 0
heard = [0.0]  # 最後に進んだ時刻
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
    try:
        return dict(clear="ready", clearBytes=path(j).stat().st_size)
    except FileNotFoundError:
        pass
    except OSError:
        return dict(clear="none")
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
    for j in jobs.store.living():
        if (j.get("finished") or 0) < began or audio_place.misplaced(j, audio_place.state["folder"]):
            continue  # まだ「処理済」に移る前のものは、移ってから
        if not view(j):
            return j["id"]
    return None


def original(j):
    """元の録音の場所と、その中身が替わっていないことの印。使えなければ None。"""
    with contextlib.suppress(OSError):
        if audio_place.ensure(j, jobs):
            place = audio_place.find(j, jobs.directory(j))
            return place, audio_files.identity(place)[:4]
    return None


def follow(process):
    global percent
    heard[0] = time.monotonic()
    with contextlib.suppress(ValueError):
        for line in process.stdout:
            percent, heard[0] = int(line), time.monotonic()


def make(j):
    """作れなければ False。途中でノートや音声が消えたり、移ったりしたら、何も残さずにやめる。"""
    global now, percent
    part = jobs.directory(j) / PART
    source = original(j)
    if not jobs.has_audio(j):
        return True
    if not source or shutil.disk_usage(part.parent).free < SPARE:
        return False
    command = [*system.PYTHON, str(Path(__file__).with_name("clear_voice.py"))]
    command += [str(source[0]), str(part), str(j.get("duration") or 0)]
    env = dict(os.environ, HERESCRIBE_HOME=str(config.HOME))
    with jobs.lock:
        if jobs.shutdown.is_set():
            return True
        process = subprocess.Popen(
            command, env=env, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, text=True, **system.APART
        )
        now, percent = (j["id"], process), 0
    guard = system.stop_with_us(process)
    reader = threading.Thread(target=follow, args=(process,), daemon=True)
    heard[0] = time.monotonic()
    reader.start()

    def wanted():
        """始めたときと同じ録音か。別のノートの音を渡さないよう、置く直前にも確かめる。"""
        return jobs.store.holds(j) and jobs.has_audio(j) and original(j) == source

    try:
        while process.poll() is None:
            with contextlib.suppress(subprocess.TimeoutExpired):
                process.wait(timeout=0.5)
            if process.poll() is None and (stuck := time.monotonic() - heard[0] > STUCK or not wanted()):
                system.terminate(process)
                if stuck and wanted():
                    return False
        with jobs.lock:
            if jobs.shutdown.is_set() or not wanted():
                return True
            if process.returncode == 0:
                system.swap(part, path(j))
            return process.returncode == 0
    finally:
        system.terminate(process)
        if guard:
            guard.kill()
            guard.stdin.close()
            guard.wait()
        reader.join(5)
        process.stdout.close()
        with contextlib.suppress(OSError):
            part.unlink(missing_ok=True)


def loop():
    global now
    while not jobs.shutdown.is_set():
        with wake:
            if not waiting:
                wake.wait(1)
            key = waiting.pop(0) if waiting else due()
            j = key and jobs.store.get(key)
            if not j or not able(j) or path(j).is_file():
                continue
            now = key, None  # 取り出してから始めるまでに、もう一度頼まれても、2 回は作らない
        try:
            done = make(j)
        except (OSError, ValueError) as exc:
            print("声を強調した音:", type(exc).__name__, file=sys.stderr, flush=True)
            done = False
        finally:
            now = None
        if not done:
            failed.add(key)
        elif key not in waiting and able(j) and not path(j).is_file():
            waiting.append(key)  # 途中で場所が替わった。新しい場所から作り直す


def run():
    global began
    began = time.time()
    for j in jobs.store.all():  # 前回、途中で止まったもの
        for name in (PART, OLD):
            with contextlib.suppress(OSError):
                (jobs.directory(j) / name).unlink(missing_ok=True)
    threading.Thread(target=loop, daemon=True).start()


def close():
    jobs.shutdown.set()
    with jobs.lock:
        making = now
    if making and making[1]:
        system.terminate(making[1])
