"""音声の置き場所。

文字起こしの前は waiting_place.py が決めた場所に置く。文字起こしが終わったら、読める名前で置き場所に移す。
初めの置き場所は「ダウンロード」の中で、画面で変えたり、移さないようにしたりできる。文字起こしと文書は動かさないので、外付けのディスクを外しても読める。
"""

import contextlib
import json
import os
import re
from pathlib import Path
import secrets
import shutil
import stat
import sys
import threading
import time
import types

import audio_files
import config
import system
import titles

STORE = config.HOME / "audio.json"
ROOT = "HereScribe"  # 選んだフォルダの中に作り、さらに下の 2 つを作る
# 済みのフォルダ → 文字起こし前のフォルダ（waiting_place.py が使う）。画面の言語に合わせて作り、音声が入ったあとは変えない。
PAIRS = {"2_処理済": "1_未処理", "2_Processed": "1_Unprocessed"}
MADE = {*PAIRS, *PAIRS.values()}
WORKING = "文字起こし中"  # 前の版が、AirDrop で届いた音声を置いたフォルダ。空になれば消す
OLD_NAMES = ("音声ノート", "文字起こし済み")  # 前の版の名前。見つけたら、新しい名前のフォルダに移す
POLL = 3
NO_FOLDER = "音声の保存先が見つかりません。つなぎ直すか、選び直してください。"
NO_WRITE = "音声の保存先に書き込めません。空き容量と許可を確かめてください。"
CHANGED = "照合できず削除保留"
CLOUD = "クラウドと同期するフォルダは、音声の保存先に選べません。"
lock = threading.RLock()
# disk は、folder があるディスクの識別子。同じ名前や文字で、別のディスクがつながることがある。
# leftover は、ディスクが外れていて、まだ消せていない音声。
# old は、前の置き場所。空になったら消す。language は、画面で選んだ言語。選ぶ前は空で、OS の言語に合わせる。
state = dict(folder="", disk=None, leftover=[], old="", language="")
apart = False  # 保存先の場所に、別のディスクがつながっている
compared = {}  # ノート → 中身を比べて、違うと分かったファイル
checked = {}  # ノート → (移した音声の印, 時刻)。照合して違ったもの。しばらくは読み直さない
searched = (None, 0.0)  # 見当たらないノートの組と、最後に探した時刻
AGAIN = 600  # 照合し直すまでの秒数
SEARCH = 30  # 同じ組を、もう一度探すまでの秒数
SPARE = 5  # 1 回の巡回で、照合に使う秒数の目安
PART = re.compile(r"\.[0-9a-f]{8}\.part")  # 書きかけ。止まって残ったものは、次の起動で消す
problem = ""
waiting = 0  # これから移す件数


def load():
    with lock, contextlib.suppress(OSError, ValueError):
        state.update(json.loads(STORE.read_text(encoding="utf-8")))
        # パスだけの古い控えでは、同じ音声か確かめられない。
        left = [r for r in state["leftover"] if isinstance(r, dict)]
        if left != state["leftover"]:
            save(leftover=left)
        if state["folder"] and Path(state["folder"]).name in OLD_NAMES:
            save(folder=str(own(state["folder"])), old=state["folder"])


def disk_of(folder):
    """このフォルダがあるディスクの識別子。分からなければ空。"""
    try:
        return system.disk_id(folder) if folder else ""
    except OSError:
        return ""


def ours(folder):
    """このソフトが音声を置くフォルダか。自動で取り込むと、終わりなく繰り返す。"""
    path = Path(os.path.normcase(folder))  # Windows では、大文字と小文字が違っても同じ場所
    old, made, root = (tuple(map(os.path.normcase, names)) for names in ((*OLD_NAMES[1:], WORKING), MADE, (ROOT,)))
    return path.name in old or path.name in made and path.parent.name in root


def chosen(folder):
    """利用者が選んだフォルダ。その中に作ったものを渡されても、元に戻す。"""
    path = Path(folder)
    if path.name in MADE and path.parent.name == ROOT:
        return path.parent.parent
    return path.parent if path.name in (ROOT, *OLD_NAMES) else path


def own(folder):
    """選んだフォルダの中の、文字起こしが済んだ音声を入れるフォルダ。"""
    root = chosen(folder) / ROOT
    return next((root / name for name in PAIRS if (root / name).is_dir()), root / spoken())


def spoken():
    """画面の言語での、済みのフォルダの名前。"""
    ja, en = PAIRS
    return ja if (state["language"] == "ja" if state["language"] else system.japanese()) else en


def speak(language):
    """画面の言語が選ばれた。まだ音声が入っていなければ、フォルダをその言語の名前で作り直す。"""
    if language not in ("ja", "en"):
        raise ValueError
    with lock:
        if language != state["language"]:
            save(language=language)
        if not state["folder"]:
            return
        old = Path(state["folder"])
        new = old.with_name(spoken())
        if old.name not in PAIRS or old == new or apart:
            return
        with contextlib.suppress(OSError):
            if not right_disk(state["disk"], old) or any(p.name != ".DS_Store" for f in (old, beside(old)) if f.is_dir() for p in f.iterdir()):
                return
            prepare(new)
            save(folder=str(new), old="")
            for folder in (old, beside(old)):
                (folder / ".DS_Store").unlink(missing_ok=True)
                with contextlib.suppress(FileNotFoundError):
                    folder.rmdir()


def beside(folder):
    """済みのフォルダの隣にある、文字起こし前のフォルダ。"""
    path = Path(folder)
    return path.with_name(PAIRS.get(path.name, "1_未処理"))


def standing(folder):
    """folder か、それを作る元になる、いまあるフォルダ。なければ OSError。"""
    path = Path(folder)
    for place in (path, path.parent, path.parent.parent):
        if place.is_dir():
            return place
    raise OSError("フォルダがない")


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


def early(path):
    """文字起こし前の置き場所にあるか。"""
    return Path(path).parent.name in PAIRS.values() and Path(path).parent.parent.name == ROOT


def inside(path):
    return bool(state["folder"]) and Path(path).is_relative_to(state["folder"])


def right_disk(disk, path):
    """控えたときと同じディスクか。調べられないときは、違うものとして扱う。None は、控えのない版で移したもの。"""
    if disk is None:
        return True
    try:
        return system.disk_id(path) == disk
    except OSError:
        return False


def seen(info):
    return [info.st_size, info.st_mtime_ns]


def expected(j):
    """音声の大きさ。動画から取り出したもので、控えていなければ None。"""
    return j.get("playbackBytes") or (None if j.get("extractedFingerprint") else j["size"])


def known(j):
    return j.get("extractedFingerprint") or j.get("audioFingerprint")


def same(j, info):
    """移したときのままのファイルか。違えば使わない。中身は recheck が確かめ直す。"""
    if not j.get("audioAt"):
        return True
    if j.get("audioSeen"):
        return j["audioSeen"] == seen(info)
    if j["id"] in checked and checked[j["id"]][0] == [j["audioAt"], *seen(info)]:
        return False  # 照合して、違うと分かっている
    return expected(j) in (None, info.st_size)


def sure(j):
    """中身を照合した音声か。元を消してよいかを決めるときに使う。"""
    return not lost(j) and bool(not j.get("audioAt") or j.get("audioSeen"))


def lost(j):
    """移した音声が使えない。"away" ディスクが外れている / "gone" ファイルが消されたか、外に出されたか、置き換わった。"""
    if not j.get("audioAt"):
        return ""
    path = Path(j["audioAt"])
    away = not right_disk(j.get("audioDisk"), path.parent) or j.get("audioDisk") is None and apart and inside(path)
    with contextlib.suppress(OSError):
        info = path.stat()
        if stat.S_ISREG(info.st_mode) and not away and same(j, info):
            return ""
    if early(path):
        return "gone" if not away and path.parent.is_dir() else "away"
    return "gone" if not away and state["folder"] and Path(state["folder"]).is_dir() else "away"


def discard(j, keep=None):
    """消す予約をする。大きな音声の照合は次の巡回に任せる。keep は、写しが無事な間だけ消してよいノート。"""
    if j.get("audioAt"):
        with lock:
            disk = j.get("audioDisk")
            if disk is None and inside(j["audioAt"]):
                disk = state["disk"]
            row = dict(path=j["audioAt"], disk=disk, fingerprint=known(j), **(dict(keep=keep) if keep else {}))
            save(leftover=[*state["leftover"], row])


def needed(row, jobs):
    """移した先の写しが無事と確かめられない間は、元の音声を消さない。"""
    with jobs.lock:
        j = jobs.store.get(row["keep"])
        if not j or j.get("audioDeleted"):
            return False
        copy = find(j, jobs.directory(j))
        if not sure(j) or copy == Path(row["path"]) or not copy.is_file():
            return True
    found = audio_files.fingerprint(copy, jobs.shutdown)
    if found and found != row["fingerprint"] and j.get("audioAt") == str(copy):
        with jobs.lock:
            if jobs.store.holds(j) and j.get("audioAt") == str(copy):
                jobs.update(j, audioSeen=None)  # 大きさと日時が同じでも、別のもの。照合からやり直す
    return found != row["fingerprint"]


def sweep(jobs=None):
    with lock:
        rows = state["leftover"][:]
    left = []
    if rows:
        system.look_again()
    for row in rows:
        if not isinstance(row, dict):
            continue
        path = Path(row["path"])
        try:
            if not path.parent.is_dir() or not right_disk(row.get("disk"), path.parent):
                raise OSError  # 元のディスクがつながるまで残す
            if not path.exists():
                continue
            if row.get("keep") and jobs and needed(row, jobs):
                raise OSError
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
        if j.get("audioAt") and not lost(j):
            with contextlib.suppress(OSError):
                total += os.stat(j["audioAt"]).st_size
    return total


def free(home):
    """音声を置くディスクの空き。外れていれば 0。"""
    if apart:
        return 0
    try:
        return shutil.disk_usage(state["folder"] or home).free
    except OSError:
        return 0


def disk_name():
    """free が、どのディスクの空きか。このパソコンの中なら空。"""
    return system.outside(state["folder"]) if state["folder"] else ""


def prepare(folder):
    """音声のフォルダを、文字起こし前のものと一緒に作る。"""
    made = [Path(folder), beside(folder)] if Path(folder).name in PAIRS else [Path(folder)]
    for path in (Path(folder).parent, *made):
        path.mkdir(mode=system.PRIVATE, exist_ok=True)
    # 消した音声が、バックアップの側に残らないように。macOS の返事に 10 秒ほどかかるので、待たない。
    for path in made:
        threading.Thread(target=system.exclude_from_backup, args=(str(path),), daemon=True).start()


def choose(folder):
    """置き場所を決める。空なら、この Mac の保存先に戻す。いまある音声も移す。"""
    global problem, apart
    if folder:
        path = Path(folder)
        folder = str(own(path))
        if config.in_cloud(path) or config.in_cloud(folder):  # 中の同じ名前が、同期するフォルダを指していることがある
            problem = CLOUD
            return
        try:
            prepare(folder)
            system.fit("0" * 8, folder)
            disk = system.disk_id(folder)
        except OSError:
            problem = NO_WRITE
            return
    with lock:
        save(folder=folder, disk=disk if folder else "", old="" if folder == state["folder"] else state["folder"])
        problem, apart = "", False


def suffix(j):
    return ".mp3" if j.get("extractedFingerprint") else Path(j["name"]).suffix.lower()


def target(j, folder):
    stem = re.sub(r'[\x00-\x1f/\\:*?"<>|]', "_", titles.file_stem(j))  # Windows や exFAT で使えない文字
    stem = system.fit(stem, folder).rstrip(" .")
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
    return bool(now) if not folder else not now or early(now) or not Path(now).is_relative_to(folder) or renamed(j)


def renamed(j):
    """ノートの名前が、音声ファイルに名前を付けた後で変わったか。"""
    return j.get("audioNamed", Path(j["name"]).stem) != Path(j["name"]).stem


def find_again(jobs, folder):
    """保存先の中で名前や場所を変えられた音声を、中身で見つけて結び直す。"""
    global searched
    with jobs.lock:
        rows = [j for j in jobs.store.all() if j.get("audioAt") and not jobs.busy(j)]
        claimed = {j.get("audioAt") for j in jobs.store.all()}
    missing = [j for j in rows if lost(j) == "gone"]
    if not missing:
        compared.clear()
        return
    ids = {j["id"] for j in missing}
    if searched[0] == ids and time.monotonic() - searched[1] < SEARCH:
        return
    searched = (ids, time.monotonic())
    files = [(p, p.stat()) for p in Path(folder).rglob("*") if str(p) not in claimed and p.suffix != ".part" and p.is_file()]
    for j in missing:
        size, tried = expected(j), compared.setdefault(j["id"], set())
        for path, info in files:
            key = (str(path), info.st_size, info.st_mtime_ns)
            if key in tried or size not in (None, info.st_size) or path.suffix.lower() != suffix(j):
                continue
            found = audio_files.fingerprint(path, jobs.shutdown)
            if found and found == known(j):
                with jobs.lock:
                    if jobs.store.holds(j) and lost(j) and seen(path.stat()) == seen(info):
                        jobs.update(j, audioAt=str(path), audioSeen=seen(info), audioDisk=system.disk_id(path.parent))
                files.remove((path, info))
                break
            tried.add(key)


def verified(j, jobs, path, info, clock=None):
    """移した音声の中身を確かめる。同じなら控え直して True。clock は、1 回の巡回で照合を始めた時刻。"""
    mark, now = [str(path), *seen(info)], time.monotonic()
    if expected(j) not in (None, info.st_size):
        checked[j["id"]] = (mark, now)
        return False
    if known(j):
        old = checked.get(j["id"])
        if old and old[0] == mark and now - old[1] < AGAIN or clock and now - clock[0] > SPARE:
            return False
        if clock == []:
            clock.append(now)  # 最初の照合から数える。1 回に 1 件は必ず進む
        try:
            found = audio_files.fingerprint(path, jobs.shutdown)
        except OSError:  # 中身を読めない。少ししてから読み直す
            checked[j["id"]] = (mark, now - AGAIN + SEARCH)
            return False
        if found != known(j):
            if found:
                checked[j["id"]] = (mark, now)
                with jobs.lock:
                    if jobs.store.holds(j) and j.get("audioAt") == str(path) and j.get("audioSeen"):
                        jobs.update(j, audioSeen=None)
            return False
    disk = system.disk_id(path.parent)
    with jobs.lock:
        if not jobs.store.holds(j) or j.get("audioAt") != str(path) or seen(path.stat()) != seen(info):
            return False
        checked.pop(j["id"], None)
        if j.get("audioSeen") != seen(info) or j.get("audioDisk") != disk:
            jobs.update(j, audioSeen=seen(info), audioDisk=disk)
        return True


def ensure(j, jobs):
    """使う直前に、まだなら照合する。旧版で移した音声は、控えができるまで中身を確かめていない。"""
    if lost(j):
        return False
    if sure(j):
        return True
    path = Path(j["audioAt"])
    try:
        return verified(j, jobs, path, path.stat())
    except OSError:
        return False


def recheck(jobs):
    """移した音声が、元の録音のままかを確かめる。大きさと日時が控えと同じなら、中身は読まない。

    ほかのソフトが日時だけを変えることや、時差でディスクの日時がずれることがある。
    """
    with jobs.lock:
        rows = [(j, Path(j["audioAt"])) for j in jobs.store.all() if j.get("audioAt") and j["state"] != "running"]
    clock, found = [], {}

    def there(disk, folder):  # 同じフォルダは、1 回の巡回で 1 度だけ調べる
        if (disk, folder) not in found:
            found[disk, folder] = right_disk(disk, folder)
        return found[disk, folder]

    for j, path in sorted(rows, key=lambda row: bool(row[0].get("audioLeft"))):  # 後始末だけのものは、あとで
        if jobs.shutdown.is_set():
            return
        try:
            # 選び直した保存先にあるものは、番号が控えと違っても、中身が同じなら結び直す。
            here = inside(path) and state["disk"] is not None and known(j) and there(state["disk"], path.parent)
            if not (there(j.get("audioDisk"), path.parent) or here) or j.get("audioDisk") is None and apart and inside(path):
                raise OSError
            info = path.stat()
            if there(j.get("audioDisk"), path.parent) and j.get("audioSeen") == seen(info) and j.get("audioDisk") is not None and not j.get("audioLeft"):
                continue
            if verified(j, jobs, path, info, clock) and j.get("audioLeft"):
                clear_left(j, jobs, path)
        except OSError:
            checked.pop(j["id"], None)  # つなぎ直したら、すぐに確かめる


def clear_left(j, jobs, path):
    """移したときに、再生中で消せなかった元の音声を消す。写しは、直前に照合してある。"""
    with jobs.lock:
        if jobs.store.holds(j) and j.get("audioAt") == str(path) and not jobs.busy(j) and sure(j):
            for name in j["audioLeft"]:
                (jobs.directory(j) / name).unlink(missing_ok=True)
            jobs.update(j, audioLeft=None)


def writable(folder):
    """いま、この保存先に書いてよいか。写す直前と、名前を付ける直前に確かめる。"""
    system.look_again()
    return not folder or state["folder"] == folder and right_disk(state["disk"], folder) and not config.in_cloud(folder)


def rename(j, jobs, folder):
    with jobs.lock:
        old = find(j, jobs.directory(j))
        if misplaced(j, folder) and jobs.store.holds(j) and sure(j) and writable(folder):
            new = target(j, old.parent)
            try:
                old.rename(new)
            except PermissionError:  # Windows では、再生中のファイルの名前を変えられない。次の回に試す
                return
            jobs.update(j, audioAt=str(new), audioNamed=Path(j["name"]).stem, audioSeen=seen(new.stat()))


def move(j, jobs, folder):
    """写して、中身を照合してから、元を消す。途中で止まっても、どちらかは必ず残る。"""
    old, home = find(j, jobs.directory(j)), jobs.directory(j)
    if lost(j) or not old.is_file():
        return
    if folder and old.is_relative_to(folder) and not early(old):  # 名前だけを変える
        return rename(j, jobs, folder)
    if not writable(folder):
        raise OSError("保存先が変わった")
    title = Path(j["name"]).stem
    new = target(j, folder) if folder else at_home(j, home)
    part = new.with_name(f".{secrets.token_hex(4)}.part" if folder else new.name + ".part")
    size = old.stat().st_size
    if shutil.disk_usage(new.parent).free < size + jobs.FREE_FLOOR:
        raise OSError("空き不足")
    stop = types.SimpleNamespace(is_set=lambda: jobs.shutdown.is_set() or state["folder"] != folder)
    made = False
    try:
        with old.open("rb") as src, open(os.open(part, os.O_WRONLY | os.O_CREAT | (os.O_EXCL if folder else os.O_TRUNC), 0o600), "wb") as f:
            made = True
            if not writable(folder):  # 開いている間は、取り外せない
                raise OSError("保存先が変わった")
            try:
                found = audio_files.copy_sound(src, f, size, stop=stop)
            except ValueError as exc:
                raise OSError("途中で変わった") from exc
            f.flush()
            os.fsync(f.fileno())
        if not found:
            return
        if known(j) and found != known(j):
            print("音声の移動: 元の音声が、控えと違います", file=sys.stderr, flush=True)
            return
        if audio_files.fingerprint(part) != found:
            raise OSError("書いた内容が違う")
        disk = system.disk_id(new.parent) if folder else None
        with jobs.lock:
            if not misplaced(j, folder) or not jobs.store.holds(j) or lost(j):
                return
            if not writable(folder):
                raise OSError("保存先が変わった")
            before = dict(j)
            if folder:
                system.publish(part, new)
            else:
                system.swap(part, new)
            jobs.update(j, audioAt=str(new) if folder else None, audioNamed=title, audioDisk=disk,
                        audioSeen=seen(new.stat()) if folder else None, **({} if known(j) else dict(audioFingerprint=found)))
            if before.get("audioAt"):
                discard(dict(before, audioFingerprint=before.get("audioFingerprint") or found), keep=j["id"])
            else:
                try:
                    old.unlink(missing_ok=True)
                except PermissionError:  # Windows では、再生中のファイルは消せない。recheck が後で消す
                    jobs.update(j, audioLeft=[old.name])
    finally:
        if made:
            with contextlib.suppress(OSError):
                part.unlink(missing_ok=True)


def belongs(jobs, folder, disk):
    """控えのない版から使っている保存先が、いまのディスクか。移した音声が 1 つでも合えば、そうみなす。"""
    if disk == system.disk_id(config.HOME):
        return True
    with jobs.lock:
        rows = [j for j in jobs.store.all() if j.get("audioAt") and inside(j["audioAt"])]
    for j in rows:
        path = Path(j["audioAt"])
        if known(j) and path.is_file() and expected(j) in (None, path.stat().st_size):
            if audio_files.fingerprint(path, jobs.shutdown) == known(j):
                return True
    return False  # 裏付けがない。選び直してもらう


def ready(jobs, folder):
    """保存先に書けるか。書けなければ、理由を problem に出す。"""
    global problem, apart
    place = Path(folder)
    there = place.is_dir()
    apart, base = False, None
    if config.in_cloud(folder):
        problem = CLOUD
        return False
    try:
        base = standing(place)
        system.look_again()
        disk = system.disk_id(base)
        if state["disk"] is None and belongs(jobs, folder, disk):
            with lock:
                if state["folder"] == folder:
                    save(disk=disk)
        apart = state["disk"] != disk
        if apart:
            raise OSError
        if not there:
            prepare(folder)  # 入れ物だけが消されたとき
    except OSError:
        apart = apart or bool(base)
        problem = NO_FOLDER
        return False
    return True


def step(jobs):
    global problem, waiting
    with lock:
        folder = state["folder"]
    good = not folder or ready(jobs, folder)
    sweep(jobs)
    recheck(jobs)
    if folder and good:
        find_again(jobs, folder)
    with jobs.lock:
        rows = [j for j in jobs.store.all() if misplaced(j, folder)]
    rows = [j for j in rows if sure(j)]
    waiting = len(rows)
    if not good:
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
    if rows or problem in (NO_FOLDER, NO_WRITE, CLOUD):
        problem = trouble
    if state.get("old") and not rows:
        clear_old(jobs)


def clear_old(jobs):
    """前の置き場所を、空になっていれば消す。利用者が入れたものがあれば、そのまま残す。"""
    old = Path(state["old"])
    places = [beside(old), old, old.parent] if old.parent.name == ROOT else [old]
    with jobs.lock:
        left = [j["audioAt"] for j in jobs.store.all() if j.get("audioAt")]
    if any(Path(p).is_relative_to(places[-1]) for p in [*left, *(r["path"] for r in state["leftover"])]):
        return
    for place in places:
        with contextlib.suppress(OSError):
            if [p.name for p in place.iterdir()] == [".DS_Store"]:
                (place / ".DS_Store").unlink()
            place.rmdir()
    with lock:
        save(old="")


def clear_parts():
    """前に止まったときの書きかけを消す。録音の一部なので、残さない。"""
    if state["folder"] and right_disk(state["disk"], state["folder"]):
        for folder in (Path(state["folder"]), beside(state["folder"])):
            with contextlib.suppress(OSError):
                for path in folder.iterdir():
                    if PART.fullmatch(path.name) and path.is_file():
                        path.unlink()


def first():
    """初めの置き場所は「ダウンロード」の中。使えなければ空で、この Mac の保存先になる。"""
    folder = system.downloads()
    if not folder.is_dir() or system.on_network(folder) or config.in_cloud(own(folder)) or config.in_cloud(folder):
        return ""
    return str(own(folder))


def begin():
    """初めて使うときの置き場所を決める。利用者が一度でも選んでいれば、変えない。"""
    folder = "" if STORE.exists() else first()
    if not folder:
        return
    with contextlib.suppress(OSError):  # macOS の確認で断られたら、この Mac の保存先のまま
        prepare(folder)
        with lock:
            save(folder=folder, disk=system.disk_id(folder))


def run(jobs):
    def loop():
        begin()
        clear_parts()
        while not jobs.shutdown.is_set():
            try:
                step(jobs)
            except (OSError, ValueError, KeyError) as exc:
                print("音声の移動:", type(exc).__name__, file=sys.stderr, flush=True)
            jobs.shutdown.wait(POLL)

    threading.Thread(target=loop, daemon=True).start()


def open_folder():
    if not state["folder"] or apart or not Path(state["folder"]).is_dir():
        return False
    system.show(str(Path(state["folder"]).parent))
    return True


def where():
    """いま音声を置いている場所。画面に出すので、Mac では Finder で使える短い形にする。"""
    if not state["folder"]:
        return short(Path(config.DATA))
    path = Path(state["folder"])
    return short(path.parent if path.parent.name == ROOT else path)


def short(path):
    if not system.WINDOWS and path.is_relative_to(Path.home()):
        return str(Path("~") / path.relative_to(Path.home()))
    return str(path)


def view():
    with lock:
        folder = state["folder"]
        shown = system.place_names(folder) if folder else []
        changed = [Path(r["path"]).name for r in state["leftover"] if isinstance(r, dict) and r.get("changed")]
        made = [beside(folder).name, Path(folder).name] if folder else []
        return dict(folder=folder, path=where(), shown=shown, made=made, problem=problem or (CHANGED if changed else ""),
                    changed=changed, waiting=waiting)
