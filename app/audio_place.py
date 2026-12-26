"""音声の置き場所。

受け取った音声は、まずこの Mac の保存先に置く。文字起こしが終わったら、読める名前で置き場所に移す。
初めの置き場所は「ダウンロード」の中で、画面で変えたり、移さないようにしたりできる。文字起こしと文書は動かさないので、外付けのディスクを外しても読める。
"""

import contextlib
import json
import os
import re
from pathlib import Path
import shutil
import sys
import threading
import time

import audio_files
import config
import system
import titles

STORE = config.HOME / "audio.json"
NAME = "文字起こし済み"  # 選んだフォルダの中に作る。自動の取り込みは、この名前のフォルダを見ない
WORKING = "文字起こし中"  # AirDrop で届いた音声を、終わるまで置いておく。届いたフォルダの中に作り、空になれば消す
OLD_NAME = "音声ノート"  # 前の版の名前。取り込みフォルダと同じ場所になり、移した音声をまた取り込んでいた
POLL = 3
NO_FOLDER = "取り込んだ音声の保存先が見つかりません。つなぎ直すか、選び直してください。"
NO_WRITE = "取り込んだ音声の保存先に書き込めません。空き容量と許可を確かめてください。"
CHANGED = "照合できず削除保留"
CLOUD = "クラウドと同期するフォルダは、取り込んだ音声の保存先に選べません。"
lock = threading.RLock()
state = dict(folder="", leftover=[])  # leftover は、ディスクが外れていて、まだ消せていない音声
compared = {}  # ノート → 中身を比べて、違うと分かったファイル
problem = ""
waiting = 0  # これから移す件数


def load():
    with lock, contextlib.suppress(OSError, ValueError):
        state.update(json.loads(STORE.read_text(encoding="utf-8")))
        # パスだけの古い控えでは、同じ音声か確かめられない。
        left = [r for r in state["leftover"] if isinstance(r, dict)]
        if left != state["leftover"]:
            save(leftover=left)
        if state["folder"] and Path(state["folder"]).name == OLD_NAME:
            save(folder=str(Path(state["folder"]).with_name(NAME)))


def save(**changes):
    tmp = STORE.with_suffix(".tmp")
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8") as f:
        json.dump(dict(state, **changes), f, ensure_ascii=False)
    system.swap(tmp, STORE)
    state.update(changes)


def at_home(j, folder):
    return folder / ("playback.mp3" if j.get("playbackBytes") else "source")


def find(j, folder):
    """いまの音声の場所。"""
    return Path(j["audioAt"]) if j.get("audioAt") else at_home(j, folder)


def lost(j):
    """移した音声が見当たらない。"away" ディスクが外れている / "gone" ファイルが消されたか、外に出された。"""
    if not j.get("audioAt") or Path(j["audioAt"]).is_file():
        return ""
    return "gone" if state["folder"] and Path(state["folder"]).is_dir() else "away"


def discard(j):
    """大きな音声の照合は次の巡回に任せる。"""
    if j.get("audioAt"):
        with lock:
            row = dict(path=j["audioAt"], fingerprint=j.get("extractedFingerprint") or j.get("audioFingerprint"))
            save(leftover=[*state["leftover"], row])


def sweep():
    with lock:
        rows = state["leftover"][:]
    left = []
    for row in rows:
        if not isinstance(row, dict):
            continue
        path = Path(row["path"])
        try:
            if not path.parent.is_dir():
                raise OSError
            if not path.exists():
                continue
            before = list(audio_files.identity(path))
            if (not row.get("fingerprint") or path.is_symlink() or before == row.get("changed")
                    or audio_files.fingerprint(path) != row["fingerprint"]):
                left.append(dict(row, changed=before))
                continue
            with lock:
                if path.is_symlink() or before != list(audio_files.identity(path)):
                    left.append(dict(row, changed=before))
                else:
                    path.unlink()
        except (OSError, ValueError):
            left.append(row)
    if left != rows:
        with lock:
            # 照合中に discard が末尾に足した分を残す。
            save(leftover=left + state["leftover"][len(rows):])


def used(items):
    total = 0
    for j in items:
        if j.get("audioAt"):
            with contextlib.suppress(OSError):
                total += os.stat(j["audioAt"]).st_size
    return total


def free(home):
    """音声を置くディスクの空き。外れていれば 0。"""
    try:
        return shutil.disk_usage(state["folder"] or home).free
    except OSError:
        return 0


def prepare(folder):
    Path(folder).mkdir(mode=system.PRIVATE, exist_ok=True)
    system.exclude_from_backup(folder)  # 消した音声が、バックアップの側に残らないように


def choose(folder):
    """置き場所を決める。空なら、この Mac の保存先に戻す。いまある音声も移す。"""
    global problem
    if folder:
        if config.in_cloud(folder):
            problem = CLOUD
            return
        path = Path(folder)
        folder = str(path if path.name == NAME else path / NAME)
        try:
            prepare(folder)
        except OSError:
            problem = NO_WRITE
            return
    with lock:
        save(folder=folder)
        problem = ""


def suffix(j):
    return ".mp3" if j.get("extractedFingerprint") else Path(j["name"]).suffix.lower()


def target(j, folder):
    stem = re.sub(r'[\x00-\x1f/\\:*?"<>|]', "_", titles.file_stem(j))  # Windows や exFAT で使えない文字
    for n in range(1, 1000):
        path = Path(folder) / f"{stem}{'' if n == 1 else f' {n}'}{suffix(j)}"
        if not path.exists():
            return path
    raise OSError("名前が足りません")


def heard(j):
    """文字起こしが済み、いまは処理していないか。後の文書の作成だけが失敗したものも含む。"""
    return j["state"] == "done" or j.get("kind", "speech") != "speech" and j["state"] in ("failed", "stopped")


def misplaced(j, folder):
    """移す必要がある音声か。処理中のものには触らない。"""
    if not heard(j) or j.get("audioDeleted"):
        return False
    now = j.get("audioAt")
    return bool(now) if not folder else not now or not Path(now).is_relative_to(folder) or renamed(j)


def renamed(j):
    """ノートの名前が、音声ファイルに名前を付けた後で変わったか。"""
    return j.get("audioNamed", Path(j["name"]).stem) != Path(j["name"]).stem


def find_again(jobs, folder):
    """保存先の中で名前や場所を変えられた音声を、中身で見つけて結び直す。"""
    with jobs.lock:
        missing = [j for j in jobs.items.values() if lost(j) == "gone" and not jobs.busy(j)]
        claimed = {j.get("audioAt") for j in jobs.items.values()}
    if not missing:
        compared.clear()
        return
    files = [p for p in Path(folder).rglob("*") if str(p) not in claimed and p.suffix != ".part" and p.is_file()]
    for j in missing:
        size = j.get("playbackBytes") or (None if j.get("extractedFingerprint") else j["size"])
        seen = compared.setdefault(j["id"], set())
        for path in files:
            info = path.stat()
            key = (str(path), info.st_size, info.st_mtime)
            if key in seen or size not in (None, info.st_size) or path.suffix.lower() != suffix(j):
                continue
            same = audio_files.fingerprint(path, jobs.shutdown)
            if same and same == (j.get("extractedFingerprint") or j.get("audioFingerprint")):
                with jobs.lock:
                    if j["id"] in jobs.items and lost(j):
                        jobs.update(j, audioAt=str(path))
                files.remove(path)
                break
            seen.add(key)


def move(j, jobs, folder):
    """写してから、元を消す。途中で止まっても、どちらかは必ず残る。"""
    old, home = find(j, jobs.directory(j)), jobs.directory(j)
    if not old.is_file():
        return
    title = Path(j["name"]).stem
    if folder and old.is_relative_to(folder):  # 名前だけを変える
        with jobs.lock:
            if misplaced(j, folder) and j["id"] in jobs.items:
                new = target(j, old.parent)
                try:
                    old.rename(new)
                except PermissionError:  # Windows では、再生中のファイルの名前を変えられない。次の回に試す
                    return
                jobs.update(j, audioAt=str(new), audioNamed=title)
        return
    new = target(j, folder) if folder else at_home(j, home)
    part = new.with_name(new.name + ".part")
    size = old.stat().st_size
    if shutil.disk_usage(new.parent).free < size + jobs.FREE_FLOOR:
        raise OSError("空き不足")
    try:
        with old.open("rb") as src, open(os.open(part, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600), "wb") as f:
            while block := src.read(1 << 20):
                if jobs.shutdown.is_set() or state["folder"] != folder:
                    return
                f.write(block)
            f.flush()
            os.fsync(f.fileno())
        extra = {}
        if not (j.get("audioFingerprint") or j.get("extractedFingerprint")):
            extra["audioFingerprint"] = audio_files.fingerprint(part)
        with jobs.lock:
            if part.stat().st_size != size or not misplaced(j, folder) or j["id"] not in jobs.items:
                return
            system.swap(part, new)
            before = j.get("audioAt")
            jobs.update(j, audioAt=str(new) if folder else None, audioNamed=title, **extra)
            if before:
                discard(dict(j, audioAt=before))
            else:
                old.unlink(missing_ok=True)
    finally:
        with contextlib.suppress(OSError):
            part.unlink(missing_ok=True)


def step(jobs):
    global problem, waiting
    sweep()
    with lock:
        folder = state["folder"]
    if folder and Path(folder).is_dir():
        find_again(jobs, folder)
    with jobs.lock:
        rows = [j for j in jobs.items.values() if misplaced(j, folder) and not lost(j)]
    waiting = len(rows)
    if folder and not Path(folder).is_dir():
        try:
            prepare(folder)  # 入れ物だけが消されたとき。ディスクが外れていれば失敗する
        except OSError:
            problem = NO_FOLDER
            return
    trouble = ""
    for j in rows:
        if jobs.shutdown.is_set() or state["folder"] != folder:
            return
        try:
            move(j, jobs, folder)
        except OSError:
            trouble = NO_WRITE
        waiting -= 1
    if rows or problem in (NO_FOLDER, NO_WRITE):
        problem = trouble


def begin():
    """初めて使うときは「ダウンロード」の中に置く。利用者が一度でも選んでいれば、変えない。"""
    folder = system.downloads()
    if STORE.exists() or not folder.is_dir() or config.in_cloud(folder):
        return
    with contextlib.suppress(OSError):  # macOS の確認で断られたら、この Mac の保存先のまま
        prepare(folder / NAME)
        with lock:
            save(folder=str(folder / NAME))


def run(jobs):
    def loop():
        begin()
        while not jobs.shutdown.is_set():
            try:
                step(jobs)
            except (OSError, ValueError, KeyError) as exc:
                print("音声の移動:", type(exc).__name__, file=sys.stderr, flush=True)
            jobs.shutdown.wait(POLL)

    threading.Thread(target=loop, daemon=True).start()


def open_folder():
    if not state["folder"] or not Path(state["folder"]).is_dir():
        return False
    system.show(state["folder"])
    return True


def where():
    """いま音声を置いている場所。画面に出すので、Mac では Finder で使える短い形にする。"""
    path = Path(state["folder"] or config.DATA)
    if not system.WINDOWS and path.is_relative_to(Path.home()):
        return str(Path("~") / path.relative_to(Path.home()))
    return str(path)


def view():
    with lock:
        folder = state["folder"]
        shown = system.place_names(folder) if folder else []
        changed = [Path(r["path"]).name for r in state["leftover"] if isinstance(r, dict) and r.get("changed")]
        return dict(folder=folder, path=where(), shown=shown, problem=problem or (CHANGED if changed else ""),
                    changed=changed, waiting=waiting)
