"""新しい版の確認と、入れ替えの用意。

配布元に版の情報を見に行くだけで、録音・文字起こし・名前などは送らない。
版の情報には署名が付き、KEY に合わないものは使わない。本体のファイルは、その中の SHA-256 で確かめる。
入れ替えるのはプログラムだけで、ノート・録音・設定には触れない。最後の段は switch.py が行う。
"""

import contextlib
import json
import os
from pathlib import Path
import re
import shutil
import stat
import subprocess
import sys
import tempfile
import threading
import time
import zipfile

import backup
import config
import jobs
import make_launcher
import signature
import switch
import system

VERSION = "0.1.7"
REPO = "Higomon/HereScribe"
PAGE = f"https://github.com/{REPO}/releases/latest"
FEED = os.environ.get("HERESCRIBE_FEED") or (f"{PAGE}/download/" if REPO else "")  # 環境変数は試験用。署名は同じように確かめる
KEY = bytes.fromhex("e3ab6af0054740a32d4202937907b864e6bf99afd89c4d7a436a2ad89063def6")
STORE = config.HOME / "update.json"
FAILED = config.HOME / "update-failed"
RUNNING = config.HOME / "running"
TRIAL = config.HOME / "switching"  # 入れ替えた新しい版を試している間だけある
DAY = 24 * 3600
LARGEST = 300 * 10**6  # 本体の大きさの上限。モデルは含まない
UNREACHED = "配布元を確認できません。通信を確かめてください。"
UNTRUSTED = "配布元のものと確かめられないため、使いませんでした。"
BROKEN = "更新の用意ができませんでした。通信と空き容量を確かめてください。"
RETURNED = "新しい版を開けなかったため、前の版に戻しました。"
lock = threading.RLock()
state = dict(auto=True, looked=0.0, new=None, skip="")
phase = ""  # checking / downloading / preparing / waiting / switching
problem = ""
writers = 0
edit_until = 0.0
target = None  # 取り寄せている途中のファイル


class Untrusted(Exception):
    pass


def clean_stages():
    """前回の強制終了で残った作業場所だけを片付ける。"""
    root = config.APP.parent
    known = {"program.zip", "new", "old", "switch.py", "plan.json", "switch.pid"}
    for stage in (root / ".update", *root.glob(".update-*")):
        with contextlib.suppress(OSError, ValueError, OverflowError):
            if stage.is_symlink() or not stage.is_dir() or stage.resolve().parent != root.resolve():
                continue
            names = {p.name for p in stage.iterdir()}
            if names - known or names and names <= {"old", "new"}:
                continue
            mark = stage / "switch.pid"
            if mark.exists():
                pid = int(mark.read_text())
                if pid > 0 and switch.alive(pid):
                    continue
            elif TRIAL.exists() and (stage / "plan.json").exists():
                # 前の版には pid の印がない。試す時間を過ぎた古い印は除く。
                if time.time() - TRIAL.stat().st_mtime <= switch.START + switch.RETRY:
                    continue
            shutil.rmtree(stage)


def load():
    global problem
    with contextlib.suppress(OSError, ValueError):
        state.update(json.loads(STORE.read_text(encoding="utf-8")))
    if FAILED.exists():
        problem = RETURNED
        FAILED.unlink(missing_ok=True)


def save():
    tmp = STORE.with_suffix(".tmp")
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8") as f:
        json.dump(state, f, ensure_ascii=False)
    system.swap(tmp, STORE)


def parts(version):
    return tuple(map(int, version.split(".")))


def newer(manifest):
    return bool(manifest) and parts(manifest["version"]) > parts(VERSION)


def fetch(name, path, limit):
    """OS の curl を使う（download.py と同じ理由）。https 以外は、試験用の自分の機械だけ。"""
    way = "=http" if FEED.startswith("http://127.0.0.1:") else "=https"
    command = [system.CURL, "-fsSL", "--proto", way, "--proto-redir", way, "--connect-timeout", "20", "--max-filesize", str(limit)]
    command += ["-A", "herescribe", "-o", str(path), FEED + name]
    if subprocess.run(command, capture_output=True, **system.APART).returncode or path.stat().st_size > limit:
        raise OSError(name)


def read_manifest():
    with tempfile.TemporaryDirectory(dir=config.HOME) as tmp:
        body, signed = Path(tmp, "update.json"), Path(tmp, "update.sig")
        fetch(body.name, body, 100_000)
        fetch(signed.name, signed, 1000)
        data = body.read_bytes()
        try:
            good = signature.verify(KEY, data, bytes.fromhex(signed.read_text().strip()))
            found = json.loads(data)
            if (
                not good
                or not re.fullmatch(r"\d{1,5}\.\d{1,5}\.\d{1,5}", found["version"])
                or not re.fullmatch(r"[\w.-]{1,100}\.zip", found["file"])
                or not re.fullmatch(r"[a-f0-9]{64}", found["sha256"])
                or not 0 < found["size"] <= LARGEST
                or not isinstance(found.get("notes", {}), dict)
            ):
                raise ValueError
        except (ValueError, KeyError, TypeError) as exc:
            raise Untrusted from exc
        return found


def check(asked=False):
    """新しい版があるかを見る。自動のときは、つながらなくても何も言わない。"""
    global phase, problem
    with lock:
        if not FEED or phase:
            return
        phase = "checking"
    trouble = ""
    try:
        found = read_manifest()
        with lock:
            state["new"] = found if newer(found) else None
            if asked:
                state["skip"] = ""
    except OSError:
        trouble = UNREACHED if asked else ""
    except Untrusted:
        trouble = UNTRUSTED
    with lock:
        state["looked"] = time.time()
        save()
        problem, phase = trouble or ("" if asked else problem), ""


def replaceable():
    """自分で入れ替えられる場所か。git で取り寄せた人と、同期するフォルダに置いた人には、配布ページを案内する。"""
    root = config.APP.parent
    return not (root / ".git").exists() and not config.in_cloud(root) and os.access(root, os.W_OK)


def unpack(archive, folder):
    """zip を開く。フォルダの外を指すものや、リンクが入っていれば使わない。"""
    folder.mkdir(parents=True)
    with zipfile.ZipFile(archive) as z:
        if sum(i.file_size for i in z.infolist()) > 4 * LARGEST:
            raise Untrusted
        for info in z.infolist():
            path = (folder / info.filename).resolve()
            kind = info.external_attr >> 16
            if not path.is_relative_to(folder.resolve()) or stat.S_ISLNK(kind):
                raise Untrusted
            if info.is_dir():
                path.mkdir(parents=True, exist_ok=True)
                continue
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(z.read(info))
            if path.suffix in (".sh", ".command"):
                path.chmod(0o755)


def differs(new, name):
    try:
        return (new / name).read_bytes() != (config.APP.parent / name).read_bytes()
    except OSError:
        return True


def prepare(new, version):
    """新しい版の部品をそろえ、動くかを確かめる。いま動いている版の部品には触れない。"""
    home, python = config.HOME, sys.executable
    shutil.rmtree(home / "venv.new", ignore_errors=True)
    if differs(new, "uv.lock"):
        env = dict(
            os.environ,
            UV_PYTHON_INSTALL_DIR=str(home / "python"),
            UV_PROJECT_ENVIRONMENT=str(home / "venv.new"),
            UV_PYTHON_INSTALL_REGISTRY="0",
            UV_PYTHON_INSTALL_BIN="0",
            UV_HTTP_TIMEOUT="120",
        )
        uv = home / "bin" / ("uv.exe" if system.WINDOWS else "uv")
        run([str(uv), "sync", "--quiet", "--frozen", "--no-dev", "--managed-python"], cwd=new, env=env)
        python = str(home / "venv.new" / Path(sys.executable).relative_to(home / "venv"))
    program = [system.console(python), "-X", "utf8", "-IB"]
    if differs(new, "app/fetch_models.py"):
        ready = config.MODELS / "ready"
        try:
            run([*program, str(new / "app/fetch_models.py")])
        finally:
            ready.touch()  # 途中で止まっても、前の版のモデルはそろっている
    said = run([*program, str(new / "app/server.py"), "--version"])
    if said.strip() != version:
        raise OSError("版が違います")


def run(command, **options):
    done = subprocess.run(command, capture_output=True, text=True, encoding="utf-8", errors="replace", **options, **system.APART)
    if done.returncode:
        print("更新の用意:", done.stderr[-500:], file=sys.stderr, flush=True)
        raise OSError(command[0])
    return done.stdout


@contextlib.contextmanager
def writing(edit=False):
    """書き込みの受付と更新の切り替えを同時にしない。"""
    global writers, edit_until
    with jobs.lock:
        accepted = not jobs.switching
        if accepted:
            writers += 1
    try:
        yield accepted
    finally:
        if accepted:
            with jobs.lock:
                writers -= 1
                if edit:
                    edit_until = time.monotonic() + 4  # 続けて直した分の自動保存を待つ。


def idle():
    with jobs.lock:
        return not (writers or time.monotonic() < edit_until or backup.phase or jobs.uploads or jobs.reserved_bytes
                    or any(jobs.busy(j) or j["state"] == "ready" for j in jobs.items.values()))


def install(stop):
    """取り寄せて、確かめて、HereScribeを終える。続きは switch.py。"""
    global phase, problem, target
    with lock:
        if phase or not newer(state["new"]) or not replaceable():
            return False
        phase, problem = "downloading", ""

    def work():
        global phase, problem, target
        root = config.APP.parent
        stage = None
        trouble = BROKEN
        try:
            clean_stages()
            found = read_manifest()  # 古い情報で入れない
            if not newer(found):
                raise Untrusted
            with lock:
                state["new"] = found
            stage = Path(tempfile.mkdtemp(prefix=".update-", dir=root))
            target = stage / "program.zip"
            fetch(found["file"], target, found["size"])
            import download

            if not download.matches(target, found["sha256"]):
                raise Untrusted
            phase = "preparing"
            unpack(target, stage / "new")
            prepare(stage / "new", found["version"])
            phase = "waiting"
            # ほかの画面にも保存の時間を残す。
            if jobs.shutdown.wait(4):
                return
            while True:
                with jobs.lock:
                    if idle():
                        jobs.switching = True
                        phase = "switching"
                        break
                if jobs.shutdown.wait(2):
                    return
            time.sleep(2)  # 画面が「更新中」に変わるのを待つ
            shutil.copyfile(config.APP / "switch.py", stage / "switch.py")
            plan = dict(
                pid=os.getpid(),
                root=str(root),
                stage=str(stage),
                home=str(config.HOME),
                version=found["version"],
                start=make_launcher.opening(root / system.STARTER),
                pause=0 if system.WINDOWS else 7,
            )
            (stage / "plan.json").write_text(json.dumps(plan), encoding="utf-8")
            base = Path(sys.base_prefix) / ("python.exe" if system.WINDOWS else "bin/python3")
            system.detach([str(base), "-X", "utf8", "-IB", str(stage / "switch.py"), str(stage / "plan.json")])
            stop()
            return
        except Untrusted:
            trouble = UNTRUSTED
        except Exception as exc:
            print("更新:", type(exc).__name__, exc, file=sys.stderr, flush=True)
        with jobs.lock:
            jobs.switching = False
        if stage:
            shutil.rmtree(stage, ignore_errors=True)
        shutil.rmtree(config.HOME / "venv.new", ignore_errors=True)
        with lock:
            phase, problem, target = "", trouble, None

    threading.Thread(target=work, daemon=True).start()
    return True


def started():
    """動き出したことを、switch.py に知らせる。"""
    RUNNING.write_text(json.dumps(dict(version=VERSION, pid=os.getpid())))


def set_auto(value):
    if type(value) is not bool:
        raise ValueError
    with lock:
        state["auto"] = value
        save()


def skip():
    """この版の知らせを閉じる。次の版が出たら、また知らせる。"""
    with lock:
        state["skip"] = (state["new"] or {}).get("version", "")
        save()


def percent():
    with contextlib.suppress(OSError, TypeError, AttributeError):
        return min(99, int(100 * target.stat().st_size / state["new"]["size"]))
    return 0


def line():
    """画面のいちばん上に出すもの。なければ None。"""
    with lock:
        new = state["new"] if newer(state["new"]) else None
        busy = phase in ("downloading", "preparing", "waiting", "switching")
        if not FEED or not busy and (not new or new["version"] == state["skip"]):
            return None
        return dict(here=VERSION, version=new["version"] if new else "", phase=phase, percent=percent(), page="" if replaceable() else PAGE)


def view():
    with lock:
        new = state["new"] if newer(state["new"]) else None
        return dict(
            on=bool(FEED),
            version=VERSION,
            auto=state["auto"],
            looked=state["looked"],
            new=dict(version=new["version"], notes=new.get("notes", {})) if new else None,
            phase=phase,
            percent=percent(),
            problem=problem,
            page="" if replaceable() else PAGE,
        )


def loop():
    while FEED and not jobs.shutdown.wait(5):
        if state["auto"] and time.time() - state["looked"] >= DAY:
            check()
        if jobs.shutdown.wait(600):
            return


def begin():
    clean_stages()
    load()
    started()
    state["looked"] = 0.0  # 開いたときにも 1 回見る
    threading.Thread(target=loop, daemon=True).start()
