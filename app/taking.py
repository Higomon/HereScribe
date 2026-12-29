"""見つけた録音を、受け付けに回す。レコーダーと、見張るフォルダで同じように使う。もとの録音は読むだけ。"""

import errno
import hashlib
import os
from pathlib import Path
import shutil
import subprocess
import sys
from typing import NamedTuple

import audio_files
import audio_place
import dictionary
import jobs
import ollama
import recorder_parts
import system

class Counted:
    """読んだ大きさを知らせながら読む。"""

    def __init__(self, stream, tell):
        self.stream, self.tell = stream, tell

    def read(self, size):
        block = self.stream.read(size)
        self.tell(len(block))
        return block


SOUND = jobs.FORMATS - {kind[1:] for kind in jobs.VIDEO_FORMATS}  # レコーダーからは音声だけ
MAX_FILES = 50_000


class Taken(NamedTuple):
    """1 件（ひと続きの録音は 1 組）を受け付けに回した結果。job はノートの番号。"""

    outcome: str
    job: str = ""
    whole: bool = False  # つないだ録音が、そのままノートに入ったと確かめられたか


CREATED, SAME, MUSIC, REFUSED, LATER, APART = "created", "same", "music", "refused", "later", "apart"


def mark_of(path, mount, info):
    text = f"{path.relative_to(mount)}\n{info.st_size}\n{int(info.st_mtime)}"
    return hashlib.sha256(text.encode("utf-8", "surrogateescape")).hexdigest()[:24]


def recordings(mount, kinds=SOUND):
    """(印, 場所, 大きさ, 録音の時刻)。印は場所・大きさ・日時から作り、ファイル名は保存しない。"""

    def stop(error):
        raise error

    found = []
    for folder, names, files in os.walk(mount, onerror=stop):
        names[:] = sorted(n for n in names if not n.startswith(".") and n not in system.SKIP)
        names[:] = [n for n in names if not audio_place.ours(Path(folder, n))]
        for name in sorted(files):
            path = Path(folder, name)
            if name.startswith(".") or path.suffix.lower()[1:] not in kinds or path.is_symlink():
                continue
            info = path.stat()
            if info.st_size:
                found.append((info.st_mtime, mark_of(path, mount, info), path, info.st_size, info.st_mtime))
            if len(found) >= MAX_FILES:
                break
    return [row[1:] for row in sorted(found)]


def take(path, size, settings, recorded=None, guess=False, again=False, inside=False, tell=None):
    """1 件を受け付けに回す。中身が同じ録音のノートがあれば、again でないかぎり新しく作らない。"""
    same = None if again else jobs.same_recording(path, size)
    if same:
        return Taken(SAME, same["id"])
    if jobs.shutdown.is_set():  # 照合の途中でやめている
        return Taken(LATER)
    with jobs.lock:
        status, made = jobs.register(
            path.name,
            size,
            dictionary.rows(),
            corrector=ollama.default(),
            language=settings["language"],
            title=settings["titles"],
            recorded=recorded,
            guess=guess,
        )
        j = jobs.store.get(made["id"]) if status == 201 else None
    if status in (409, 507):
        return Taken(LATER)
    if status != 201:
        return Taken(REFUSED)
    with path.open("rb") as f:
        status = jobs.upload(j, Counted(f, tell) if tell else f, size, inside)
    if status == 200:
        with jobs.lock, settings.lock:
            jobs.store.change(j, plan=settings["documents"], notify=True)  # 終わったら mail.py が知らせる
        return Taken(CREATED, j["id"])
    # 途中で抜かれたときは、次につないだときにやり直す。
    return Taken(REFUSED if path.exists() else LATER)


def take_group(group, settings, *when, tell=None):
    """ひと続きの録音を 1 つのノートにする。つなげなければ、別々に取り込めるよう APART を返す。"""
    paths, size = [row[1] for row in group], sum(row[2] for row in group)
    if len(group) == 1:
        return take(paths[0], size, settings, *when, tell=tell)
    if shutil.disk_usage(jobs.store.root).free < 2 * size + jobs.FREE_FLOOR:
        return Taken(LATER)
    made = False
    try:
        lengths = []
        with recorder_parts.joined(paths, lengths) as path:
            made, look = True, audio_files.fingerprint(path)
            # 見出しの長さが実際より短いと、後ろが捨てられる。大きさでも確かめる
            whole = path.stat().st_size >= size * 0.98 and recorder_parts.faithful(path, paths)
            done = take(path, path.stat().st_size, settings, *when)
    except (OSError, ValueError, subprocess.SubprocessError) as exc:
        if made:  # つなげたあとの失敗。別々に取り込むと、二重になる
            raise
        if not all(p.exists() for p in paths) or shutil.disk_usage(jobs.store.root).free < size:  # 途中で抜かれたか、空きが足りない
            return Taken(LATER)
        print("録音をつなげません:", type(exc).__name__, file=sys.stderr, flush=True)
        return Taken(APART)
    kept = None
    if done.job:
        with jobs.lock:
            j = jobs.store.get(done.job)
            if j:
                jobs.update(j, parts=len(group), partLengths=lengths)
                whole = whole and look in (j.get("audioFingerprint"), j.get("extractedFingerprint"))
                kept = audio_place.find(j, jobs.directory(j))
    if whole and kept:  # 書いたものを読み直して確かめる
        try:
            whole = audio_files.fingerprint(kept) == look
        except (OSError, ValueError):
            whole = False
    return done._replace(whole=bool(whole and kept))


class Collector:
    """取り込みの手順。取り込み元ごとの違いは、connected()、ready()、accept()、note()、after() で決める。"""

    def __init__(self, settings):
        self.settings = settings
        self.taken = 0  # 起動してから取り込んだ件数

    def connected(self, source, folder):
        return True

    def ready(self, mark):
        return True

    def collect(self, source, folder, groups):
        """古い順に取り込む。残りがあれば True、済めば False。途中で外されたら、そこでやめて None。"""
        trouble = None
        while groups:
            group = groups.pop(0)
            with self.settings.lock:
                if jobs.shutdown.is_set() or not self.settings.in_use(source):
                    return None
            if not self.connected(source, folder):
                return None
            if not self.ready(group[0][0]):
                continue
            try:
                done, about = self.accept(source, group)
            except ValueError:  # 受け付けられない名前
                done, about = Taken(REFUSED), {}
            except PermissionError:
                raise
            except OSError as exc:
                if exc.errno == errno.ENOSPC or not group[0][1].exists():
                    raise
                trouble = exc  # 読めない録音があっても、ほかは取り込む
                continue
            if done.outcome == LATER:
                return True
            if done.outcome == APART:
                groups[:0] = [[row] for row in group]
                continue
            with self.settings.lock:
                source["seen"] += [row[0] for row in group]
                self.note(source, group, done, about)
                self.settings.save()
                self.taken += done.outcome == CREATED
                self.after(source, group, done)
        if trouble:
            raise trouble
        return False

    def after(self, source, group, done):
        """記録を保存したあとにすること。"""
