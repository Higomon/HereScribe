"""更新の最後の段。HereScribeが終わるのを待ち、新しい版に入れ替えて開き直す。開けなければ前の版に戻す。

入れ替わるファイルの外で動かすので、標準の部品だけを使い、ほかのファイルを読み込まない。update.py が写しを作って始める。
"""

import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import time

RETRY = 60  # 前の版が使っていたファイルが空くのを待つ秒数
START = 180  # 新しい版が動き出すのを待つ秒数


def alive(pid):
    if sys.platform == "win32":
        import ctypes

        kernel = ctypes.WinDLL("kernel32")
        kernel.OpenProcess.restype = ctypes.c_void_p
        handle = kernel.OpenProcess(0x100000, False, pid)  # SYNCHRONIZE
        if not handle:
            return False
        running = kernel.WaitForSingleObject(ctypes.c_void_p(handle), 0) != 0
        kernel.CloseHandle(ctypes.c_void_p(handle))
        return running
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    return True


def wait(ready, seconds):
    until = time.monotonic() + seconds
    while not ready():
        if time.monotonic() > until:
            return False
        time.sleep(0.5)
    return True


def rename(old, new):
    """Windows では、閉じた直後のファイルがまだ使われていることがある。"""
    until = time.monotonic() + RETRY
    while True:
        try:
            return old.rename(new)
        except PermissionError:
            if time.monotonic() > until:
                raise
            time.sleep(0.5)


def retry(act, seconds=10):
    """印の読み書き。ほかのソフトが開いている一瞬は断られる。だめでも、入れ替えや差し戻しは続ける。"""
    until = time.monotonic() + seconds
    while True:
        try:
            act()
            return True
        except FileNotFoundError:
            return True
        except OSError:
            if time.monotonic() > until:
                return False
            time.sleep(0.2)


class Moves:
    """したことを覚えておき、逆の順に戻す。"""

    def __init__(self):
        self.done = []

    def move(self, old, new):
        rename(old, new)
        self.done.append((old, new))

    def undo(self):
        while self.done:
            old, new = self.done.pop()
            rename(new, old)


DISTRIBUTION = Path("app/distribution.json")
# 一覧を持たない版の直下にあった配布物。
LEGACY = ("AGENTS.md", "CLAUDE.md", "LICENSE", "NOTICE", "README.md", "README.en.md", "pyproject.toml", "uv.lock")


def distributed(folder):
    listing = folder / DISTRIBUTION
    if not listing.is_file():
        return None
    try:
        names = json.loads(listing.read_text(encoding="utf-8"))
        if not isinstance(names, list) or not all(isinstance(name, str) for name in names):
            raise ValueError
        return {Path(name) for name in names} | {DISTRIBUTION}
    except (TypeError, ValueError) as exc:
        raise OSError from exc


def swap(plan, moves):
    root, stage, home = Path(plan["root"]), Path(plan["stage"]), Path(plan["home"])
    new, old = stage / "new", stage / "old"
    old.mkdir()
    names = distributed(new) or {p.relative_to(new) for p in new.rglob("*") if p.is_file()}
    previous = distributed(root) or {Path(name) for name in LEGACY} | names
    for name in sorted(previous | names):
        now = root / name
        if (name.anchor or ".." in name.parts or not name.parts or "\0" in str(name)
                or not now.resolve().is_relative_to(root.resolve()) or now.is_relative_to(stage)
                or now.is_symlink() or now.exists() and (not now.is_file() or name not in previous)):
            raise OSError("配布物以外と重複")
        if now.exists():
            (old / name).parent.mkdir(parents=True, exist_ok=True)
            moves.move(now, old / name)
        if name in names:
            now.parent.mkdir(parents=True, exist_ok=True)
            moves.move(new / name, now)
    if (home / "venv.new").is_dir():
        now, old, new = home / "venv", home / "venv.old", home / "venv.new"
        if now.exists():
            moves.move(now, old)
        moves.move(new, now)


def begin(plan):
    subprocess.Popen(
        plan["start"], cwd=plan["home"], stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL
    )


def main(plan):
    home, stage = Path(plan["home"]), Path(plan["stage"])
    (stage / "switch.pid").write_text(str(os.getpid()))
    os.chdir(home)  # 入れ替えるフォルダの中にいると、Windows では動かせない
    mark, trial, problem = home / "running", home / "switching", ""

    def running():
        try:
            return json.loads(mark.read_text())
        except (OSError, ValueError):
            return {}

    def failed():
        """新しい版が、開けなかったと書いたか（server.py）。"""
        try:
            return trial.read_text() == "failed"
        except OSError:
            return False

    if not wait(lambda: not alive(plan["pid"]), RETRY):
        # 前の版がまだ動いている。入れ替えず、印も残す。
        problem = "stop"
        retry(lambda: (home / "update-failed").write_text(problem))
    else:
        retry(mark.unlink)
    moves = Moves()
    if not problem:
        time.sleep(plan["pause"])  # Mac のアイコンが、終わったことに気づくまで
        try:
            swap(plan, moves)
            retry(lambda: trial.write_text(""))
            begin(plan)
            wait(lambda: running().get("version") == plan["version"] or failed(), START)
            if running().get("version") != plan["version"]:
                problem = "start"
        except OSError as exc:
            problem = type(exc).__name__
        retry(trial.unlink)
        if problem:
            pid = running().get("pid")
            if pid and alive(pid):
                os.kill(pid, 15)
                wait(lambda: not alive(pid), RETRY)
                time.sleep(plan["pause"])
            moves.undo()
            retry(lambda: (home / "update-failed").write_text(problem))
            begin(plan)
    for folder in (home / "venv.old", home / "venv.new", stage):
        shutil.rmtree(folder, ignore_errors=True)


if __name__ == "__main__":
    main(json.loads(Path(sys.argv[1]).read_text(encoding="utf-8")))
