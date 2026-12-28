"""すべてのノートを 1 つの zip に書き出し、別のパソコンや入れ直したあとで読み込む。

zip の中は、ノートごとのフォルダに、文字起こしと文書（.txt）、音声、元に戻すための記録（note.json）。文字と音声は、このソフトがなくても開ける。
読み込む zip は外から来たものとして扱う。zip の中の場所には書き出さず、記録は 1 件ずつ note_archive.py で確かめる。
"""

import contextlib
import json
import lzma
import math
import os
from pathlib import Path
import re
import secrets
import shutil
import sys
import tempfile
import threading
import time
import unicodedata
import zipfile
import zlib

import audio_files
import audio_place
import config
import jobs
import note_archive
import note_store
import system

FORMAT = "herescribe-backup/1"
INDEX = "herescribe.json"
MARGIN = 100_000_000  # 書き出したあとに残す空き
NO_WRITE = "バックアップを保存できません。空き容量と許可を確かめてください。FAT32のディスクは1ファイル4GBまで。"
NO_READ = "ノートを戻せません。HereScribeで作ったバックアップのzipを選んでください。"
NO_SPACE = "空き容量が足りません。"
lock = threading.RLock()
stop = threading.Event()
worker = None
phase = ""  # "choosing" / "export" / "import"
problem = ""
done = total = 0
counts = (0, 0)  # 実行中は、外付けのディスクを毎秒調べ直さない
last = None  # 直前の結果
unwritten = None  # 書き出しの中止時は、ファイルができないので全件が未処理
asked = None  # クラウドと同期するフォルダを選んだので、確かめている


class Stopped(Exception):
    """中止した。"""


def running():
    return phase in ("export", "import")


def check():
    if stop.is_set() or jobs.shutdown.is_set():
        raise Stopped


def exportable(j):
    return not jobs.busy(j) and jobs.has_text(j)


def view():
    with lock:
        current = counts if running() else None
    if current is None:
        with jobs.lock:
            notes = [j.copy() for j in jobs.store.all() if not jobs.busy(j)]
        rows = [j for j in notes if jobs.has_text(j)]
        current = len(rows), sum(n for _, n in jobs.audio_sizes(rows))
    with lock:
        notes, size = counts if running() else current
        result = last and {k: v for k, v in last.items() if k != "file"}
        if not phase and not result and unwritten is not None:
            result = dict(kind="export", status="stopped", total=unwritten, remaining=unwritten, notes=0, name="")
        return dict(
            notes=notes,
            audioBytes=size,
            phase=phase,
            percent=min(99, int(100 * done / total)) if total else 0,
            problem=problem,
            last=result,
            token=asked["token"] if asked else None,
            cloud=system.place_names(asked["folder"]) if asked else None,
        )


def begin(kind, action, *args):
    """選ぶ画面を出している間も画面が止まらないよう、別に動かす。"""
    global worker, phase, problem, done, total, last, asked, unwritten

    def run():
        global phase, problem, total, last
        trouble = NO_WRITE if kind == "export" else NO_READ
        try:
            action(*args)
        except Stopped:
            pass
        except Exception as exc:
            print("バックアップ:", type(exc).__name__, file=sys.stderr, flush=True)
            with lock:
                problem = problem or trouble
        finally:
            with lock:
                if problem and not last:
                    last = dict(kind=kind, status="failed", total=unwritten, remaining=unwritten, notes=0, name="")
                phase, total = "", 0

    with lock:
        if phase or jobs.gate.closed:
            return False
        stop.clear()
        unwritten = None
        phase, problem, last, asked, done, total = "choosing", "", None, None, 0, 0
        worker = threading.Thread(target=run, daemon=True)
        worker.start()
    return True


def enter(kind, notes, size):
    global phase, total, counts
    with lock:
        counts = notes, size
        phase, total = kind, max(1, notes + size * (2 if kind == "export" else 1))


def advance(size):
    global done
    check()
    done += size


def fail(text):
    global problem
    with lock:
        problem = text
    raise Stopped


def cancel():
    stop.set()


def close():
    """終える前に、書きかけのファイルを片付けさせる。"""
    stop.set()
    if worker:
        worker.join(5)


# --- 書き出し ---


def export(audio, folder=None):
    """folder は、AI エージェントから渡された場所。なければ、選ぶ画面を出す。"""
    return begin("export", write, Path(folder).resolve(), audio) if folder else begin("export", choose_export, audio)


def confirm(token):
    """表示した保存先の確認だけを受け付ける。"""
    with lock:
        if not asked or asked["token"] != token:
            return False
        return begin("export", write, Path(asked["folder"]), asked["audio"])


def dismiss(token):
    global asked
    with lock:
        if not asked or asked["token"] != token:
            return False
        asked = None
        return True


def choose_export(audio):
    global asked
    folder = system.pick_folder()
    if not folder:
        return
    folder = str(Path(folder).resolve())
    if config.in_program(folder):
        fail(config.PROGRAM)
    if config.in_cloud(folder):
        with lock:
            asked = dict(folder=folder, audio=audio, token=secrets.token_hex(16))
        return
    write(Path(folder), audio)


def safe(name, size=60):
    name = re.sub(r'[\x00-\x1f/\\:*?"<>|]', "_", name)[:size].strip(" .") or "_"
    # Windows で開いても取り出せるように、使えない名前を避ける
    return "_" + name if re.fullmatch(r"(?i)(con|prn|aux|nul|com\d|lpt\d)(\..*)?", name) else name


def publish(part, folder):
    stem = time.strftime("HereScribe_%Y-%m-%d_%H%M")
    for n in range(1, 1000):
        path = folder / f"{stem}{'' if n == 1 else f' {n}'}.zip"
        try:
            system.publish(part, path)
            return path
        except FileExistsError:
            continue
    raise OSError("名前が足りません")


def write(folder, audio):
    global last, unwritten
    if config.in_program(folder):
        fail(config.PROGRAM)
    with jobs.lock:
        rows = sorted((j for j in jobs.store.all() if exportable(j)), key=lambda j: j["created"])
        ids = {j["id"] for j in rows}
        busy = sum(j["id"] not in ids and j["state"] != "deleting" for j in jobs.store.all())
        sounds = [j.copy() for j in rows] if audio else []
    sizes = {j["id"]: n for j, n in jobs.audio_sizes(sounds)}
    size = sum(sizes.values())
    unwritten = len(rows) + busy
    if shutil.disk_usage(folder).free < size + MARGIN:
        fail(NO_SPACE)
    enter("export", len(rows), size)
    index, silent, pending = [], 0, 0
    tmp = tempfile.NamedTemporaryFile(dir=folder, suffix=".zip.part", delete=False)
    part = Path(tmp.name)
    try:
        with tmp, zipfile.ZipFile(tmp, "w", zipfile.ZIP_DEFLATED) as z:
            for j in rows:
                check()
                start = done
                row = add(z, j, len(index) + 1, audio)
                # 照合で外した音声の二度目の読み取りも、済んだ分に含める。
                advance(1 + max(0, 2 * sizes.get(j["id"], 0) - (done - start)))
                if not row:
                    busy += 1
                    continue
                silent += audio and not row["audio"]
                pending += row.pop("pending")
                index.append(row)
            z.writestr(INDEX, json.dumps(dict(format=FORMAT, notes=index), ensure_ascii=False))
        check()
        path = publish(part, folder)
    finally:
        with contextlib.suppress(OSError):
            part.unlink(missing_ok=True)
    with lock:
        last = dict(kind="export", status="done", total=unwritten, remaining=0, pending=pending,
                    notes=len(index), left=busy, silent=silent, known=0, name=path.name, file=str(path))


def add(z, j, number, audio):
    """ノート 1 件。途中で消されたものや、記録にできないものは None。"""
    source = None
    with jobs.lock:
        if not jobs.store.holds(j) or not exportable(j):
            return None
        jobs.catch_up(j)
        folder, info = jobs.directory(j), jobs.info(j)
        try:
            data = note_archive.pack(folder, info)
            if len(data) > note_archive.LIMIT:
                raise ValueError
            note_archive.unpack(data)
        except ValueError:
            return None
        texts = {"文字起こし" if jobs.language(j) == "ja" else "Transcript": note_store.transcript(folder)}
        names = {name.casefold() for name in texts}
        for kind, record in info["outputs"].items():
            stem = name = safe(record["name"])
            n = 1
            while unicodedata.normalize("NFC", name).casefold() in names:
                n += 1
                name = f"{stem} ({n})"
            names.add(unicodedata.normalize("NFC", name).casefold())
            texts[name] = (folder / kind).read_text()
        if audio and jobs.has_audio(j):
            with contextlib.suppress(OSError):
                source = audio_place.find(j, folder).open("rb")
        place = f"{number:04d} {safe(Path(j['name']).stem)}/"
        row = {k: j.get(k) for k in ("id", "created", "finished", "recorded", "guess", "duration")}
        ending = audio_place.suffix(j)
    row.update(note=place + "note.json", audio=None, pending=bool(info.get("redo")))
    if source:
        with source:
            name = place + safe(Path(info["name"]).stem) + ending
            if add_sound(z, source, name, jobs.expected_sound(info)):
                row["audio"] = name
    z.writestr(row["note"], data)
    for name, text in texts.items():
        z.writestr(place + name + ".txt", "\ufeff" + text)
    return row


def add_sound(z, source, name, expected):
    """照合が済むまで、別の録音かもしれない音声を zip に入れない。"""
    if not expected:
        return False
    before = os.fstat(source.fileno())
    size = before.st_size
    if not size:
        return False
    try:
        audio_files.copy_sound(source, None, size, expected, advance)
        if source.read(1):
            return False
        source.seek(0)
        entry = zipfile.ZipInfo(name, time.localtime()[:6])
        entry.external_attr = 0o600 << 16
        # 書きながら変わった音声は、復元の対象にしない。
        with z.open(entry, "w", force_zip64=True) as f:
            audio_files.copy_sound(source, f, size, expected, advance)
        after = os.fstat(source.fileno())
        return not source.read(1) and before.st_mtime_ns == after.st_mtime_ns
    except ValueError:
        return False


# --- 読み込み ---


def load(path=None):
    if path is None:
        return begin("import", choose_import)
    if not isinstance(path, str) or not Path(path).is_absolute() or not Path(path).is_file():
        raise ValueError
    return begin("import", read, Path(path))


def choose_import():
    path = system.pick_zip()
    if path:
        read(Path(path))


def read_zip(stream, size):
    try:
        return stream.read(size)
    except OSError as exc:
        if exc.errno is not None:
            raise
        raise ValueError from exc  # 壊れた BZIP2 も OSError になる


def member(z, name, limit):
    info = z.getinfo(name)
    if info.file_size > limit:
        raise ValueError
    with z.open(info) as f:
        data = read_zip(f, limit + 1)
    if len(data) > limit:
        raise ValueError
    return data


def moment(value, empty=True):
    if value is None and empty:
        return None
    if type(value) not in (int, float) or not math.isfinite(value) or not 0 < value < 253402300800:
        raise ValueError
    return value


DAMAGED = (ValueError, KeyError, TypeError, RecursionError, OverflowError, RuntimeError,
           EOFError, zipfile.BadZipFile, zlib.error, lzma.LZMAError)


def sound_size(z, row):
    if not isinstance(row, dict) or not isinstance(row.get("audio"), str):
        return 0
    try:
        size = z.getinfo(row["audio"]).file_size
        return size if 0 < size <= 10**12 else 0
    except KeyError:
        return 0


def read(path):
    global last
    with zipfile.ZipFile(path) as z:
        index = json.loads(member(z, INDEX, 64_000_000))
        if not isinstance(index, dict) or index.get("format") != FORMAT or not isinstance(index.get("notes"), list):
            raise ValueError
        rows = index["notes"]
        enter("import", len(rows), sum(sound_size(z, r) for r in rows))
        count = dict(notes=0, left=0, silent=0, known=0)
        status = "failed"
        try:
            for row in rows:
                check()
                try:
                    result = bring(z, row)
                    count[result if result in ("known", "left") else "notes"] += 1
                    count["silent"] += result == "silent"
                except DAMAGED as exc:
                    print("バックアップの 1 件:", type(exc).__name__, file=sys.stderr, flush=True)
                    count["left"] += 1
                advance(1)
            status = "done"
        except Stopped:
            if not problem:
                status = "stopped"
            raise
        finally:
            remaining = len(rows) - count["notes"] - count["known"] - count["left"]
            with lock:
                last = dict(kind="import", name=path.name, file=str(path), status=status,
                            total=len(rows), remaining=remaining, **count)


def bring(z, row):
    """ノート 1 件を戻す。同じノートがあれば、いまあるほうを残す。"""
    if not isinstance(row, dict):
        raise ValueError
    key = row["id"]
    if not isinstance(key, str) or not jobs.KEY.fullmatch(key):
        raise ValueError
    size = sound_size(z, row)
    for _ in range(100):  # 消している途中なら、消え終わるのを待つ
        if (j := jobs.store.items.get(key)) and j["state"] == "deleting":
            check()
            time.sleep(0.1)
    with jobs.lock:
        if j := jobs.store.items.get(key):
            advance(size)
            return "left" if j["state"] == "deleting" else "known"  # 消し終わらなければ、戻せなかった数に入れる
    data = note_archive.unpack(member(z, row["note"], note_archive.LIMIT))
    facts = dict(
        id=key,
        created=moment(row["created"], False),
        finished=moment(row["finished"], False),
        recorded=moment(row.get("recorded")),
        guess=row.get("guess") is True,
        duration=moment(row.get("duration")),
        restored=time.time(),  # 自動削除の日数は、戻した日から数える
    )

    def sound(job, folder):
        try:
            with z.open(row["audio"]) as f:
                return jobs.keep_sound(job, folder, f, size, advance)
        except OSError as exc:
            if exc.errno is not None:
                raise
            return {}
        except DAMAGED:
            return {}  # 音声が壊れていても本文と文書は戻す。

    status, view = jobs.import_note(data, facts, sound if size else None, size)
    if status != 201:
        fail(NO_SPACE)
    return "notes" if view["hasAudio"] else "silent"


def show():
    with lock:
        file = last and last.get("file") and Path(last["file"])
    if not file or not file.parent.is_dir():
        return False
    system.show(file.parent)
    return True
