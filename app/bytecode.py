"""部品（venv）を、読み込みの速い形（.pyc）にしておく。

HereScribe は -B で動くので、自分では作らない。無いと、工程ごとに起動する別プロセスが、毎回すべてを訳し直す。
導入と更新では uv が作り、印（compiled）を付ける。ここでは、作らずに入れた版のために、起動したあと裏で 1 回だけ作る。
"""

from pathlib import Path
import subprocess
import sys
import sysconfig
import threading

import system

lock = threading.Lock()
process, closed = None, False


def make(venv=Path(sys.prefix), folder=None):
    global process
    done = venv / "compiled"
    if done.exists():
        return
    folder = folder or sysconfig.get_path("purelib")
    with lock:
        if closed:
            return
        process = subprocess.Popen(
            [*system.PYTHON, "-m", "compileall", "-qq", str(folder)],
            stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, **system.APART,
        )
    process.wait()  # 訳せない見本が混ざっていて 1 で終わることがある。残りはできている
    with lock:
        if not closed and process.returncode in (0, 1) and next(Path(folder).rglob("*.pyc"), None):
            done.touch()


def run():
    threading.Thread(target=make, daemon=True).start()


def close():
    """途中なら止める。続きは次の起動で作る。動いたままだと、Windows では更新で venv を動かせない。"""
    global closed
    with lock:
        closed = True
        if process:
            system.terminate(process)
