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


def swap(plan, moves):
    root, stage, home = Path(plan["root"]), Path(plan["stage"]), Path(plan["home"])
    (stage / "old").mkdir()
    names = {p.name for p in (stage / "new").iterdir()}
    gone = [p for p in sorted(root.iterdir()) if p.name not in names and p != stage]
    for now in gone:  # 新しい版でなくなったもの
        moves.move(now, stage / "old" / now.name)
    pairs = [(root / name, stage / "old" / name, stage / "new" / name) for name in sorted(names)]
    if (home / "venv.new").is_dir():
        pairs.append((home / "venv", home / "venv.old", home / "venv.new"))
    for now, old, new in pairs:
        if now.exists():
            moves.move(now, old)
        moves.move(new, now)


def begin(plan):
    subprocess.Popen(
        plan["start"], cwd=plan["home"], stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL
    )


def main(plan):
    home, stage = Path(plan["home"]), Path(plan["stage"])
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
        problem = "stop"
    mark.unlink(missing_ok=True)
    moves = Moves()
    if not problem:
        time.sleep(plan["pause"])  # Mac のアイコンが、終わったことに気づくまで
        try:
            swap(plan, moves)
            trial.write_text("")
            begin(plan)
            wait(lambda: running().get("version") == plan["version"] or failed(), START)
            if running().get("version") != plan["version"]:
                problem = "start"
        except OSError as exc:
            problem = type(exc).__name__
        trial.unlink(missing_ok=True)
        if problem:
            pid = running().get("pid")
            if pid and alive(pid):
                os.kill(pid, 15)
                wait(lambda: not alive(pid), RETRY)
                time.sleep(plan["pause"])
            moves.undo()
            (home / "update-failed").write_text(problem)
            begin(plan)
    for folder in (home / "venv.old", home / "venv.new", stage):
        shutil.rmtree(folder, ignore_errors=True)


if __name__ == "__main__":
    main(json.loads(Path(sys.argv[1]).read_text(encoding="utf-8")))
