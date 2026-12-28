"""文字起こし前の音声を置く「1_未処理」（英語では 1_Unprocessed）。

受け取った音声は、文字起こしが終わるまでここに置く。終わったら audio_place.py が、隣の「2_処理済」（2_Processed）へ移す。
ここに置けないとき（ディスクが外れた、空きがない）は、この Mac の保存先に置いて、受け取りは止めない。
"""

import contextlib
from pathlib import Path
import secrets
import shutil

import audio_files
import audio_place
import config
import system

ROOM = 2 * 10**9  # 別のディスクに写すときに、残しておく空き


def usable():
    """いま使える置き場所。使えなければ None。理由は audio_place.py が見回って出す。"""
    with audio_place.lock:
        done, disk = audio_place.state["folder"], audio_place.state["disk"]
    if not done or audio_place.apart:
        return None
    folder = audio_place.beside(done)
    try:
        system.look_again()
        if config.in_cloud(folder) or not audio_place.right_disk(disk, audio_place.standing(folder)):
            return None
        if not folder.is_dir():
            audio_place.prepare(folder)
    except OSError:
        return None
    return folder


@contextlib.contextmanager
def offer(source, stop=None):
    """音声を置き場所のディスクに用意する。(置き場所, 用意したもの)。同じディスクなら source のまま、別なら照合した写し。置けなければ None。"""
    folder, part, ready = usable(), None, None
    try:
        if folder:
            with contextlib.suppress(OSError, ValueError):
                if source.stat().st_dev == folder.stat().st_dev:
                    ready = source
                else:
                    part = folder / f".{secrets.token_hex(4)}.part"
                    size = source.stat().st_size
                    if shutil.disk_usage(folder).free < size + ROOM:
                        raise OSError("空き不足")
                    with source.open("rb") as src, part.open("xb") as f:
                        found = audio_files.copy_sound(src, f, size, stop=stop)
                    if found and audio_files.fingerprint(part, stop) == found:
                        ready = part
        yield (folder, ready) if ready else None
    finally:
        if part:
            with contextlib.suppress(OSError):
                part.unlink(missing_ok=True)


def put(j, place, source, jobs):
    """用意した音声に名前を付け、ノートに結ぶ。jobs.lock を持って呼ぶ。戻り値は、置けたか。

    先に記録する。途中で止まっても、ノートを消すときに一緒に片づく。
    """
    if not place:
        return False
    folder, ready = place
    try:
        new = audio_place.target(j, folder)
        jobs.update(j, audioAt=str(new), audioNamed=Path(j["name"]).stem, audioDisk=system.disk_id(folder), audioSeen=audio_place.seen(ready.stat()))
        system.publish(ready, new)
    except OSError:
        jobs.update(j, audioAt=None, audioNamed=None, audioDisk=None, audioSeen=None)
        return False
    with contextlib.suppress(OSError):
        if ready != source:
            source.unlink(missing_ok=True)
        jobs.update(j, audioSeen=audio_place.seen(new.stat()))
    return True
