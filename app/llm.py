"""画面で選ぶ LLM の一覧と、入っていないモデルの取り寄せ。

一覧は HOME の llm.txt（1 行に 1 つ。# の後ろは説明）。画面からも、テキストとしても直せる。
外部と通信するのは Ollama だけで、このプログラムは同じ Mac の Ollama に頼むだけ。
"""

from collections import deque
import contextlib
import http.client
import json
import os
import re
import shutil
import subprocess
import threading
import time

from catalogue import SIZES, STANDARD
import config
import ollama
import setup_ollama
import system

LIST = config.HOME / "llm.txt"
HEAD = "# 画面で選べる LLM。1 行に 1 つ、Ollama のモデル名を書く。# の後ろは説明。保存すると、すぐ画面に出る。\n"
MAX = 50
SPARE = 5 * 10**9  # 取り寄せたあとに残しておく空き容量
WINDOW = 30  # 速さを測る秒数
TRIES = 5
TOO_BIG = "このモデルは、この Mac のメモリには大きすぎます。"
NO_ROOM = "空き容量が足りません。不要なファイルを消してから、もう一度選んでください。"
UNKNOWN = "この名前のモデルを取り寄せられません。名前を確かめてください。"
lock = threading.RLock()
current = None  # 取り寄せ中の Download
problem = ""


class Stop(Exception):
    """取り寄せをやめる理由。空なら利用者が中止した。"""


def clean(name):
    """貼り付けた「ollama run 名前」や、ollama.com の URL からも名前を取り出す。"""
    if not isinstance(name, str):
        raise ValueError
    name = re.sub(r"^ollama\s+(?:run|pull)\s+", "", name.strip())
    name = re.sub(r"^(?:https?://)?ollama\.com/(?:library/)?", "", name)
    if not ollama.NAME.fullmatch(name) or "//" in name or ollama.is_remote({}, name):
        raise ValueError
    return name if ":" in name.rsplit("/", 1)[-1] else name + ":latest"


def entries():
    """一覧の (名前, 説明)。読めない行はとばす。"""
    try:
        lines = LIST.read_text(encoding="utf-8").splitlines()
    except (OSError, UnicodeDecodeError):
        return list(STANDARD)
    found = {}
    for line in lines:
        name, _, note = line.partition("#")
        with contextlib.suppress(ValueError):
            found.setdefault(clean(name), note.strip()[:80])
    return list(found.items())[:MAX]


def write(text):
    tmp = LIST.with_suffix(".tmp")
    tmp.write_text(text, encoding="utf-8")
    system.swap(tmp, LIST)


def text():
    """今の一覧。利用者が書いたコメントも残す。"""
    if LIST.is_file():
        return LIST.read_text(encoding="utf-8")
    return HEAD + "".join(f"{name}  # {note}\n" for name, note in STANDARD)


def add(name):
    with lock:
        name, have = clean(name), entries()
        if name not in dict(have):
            if len(have) >= MAX:
                raise ValueError
            write(text().rstrip("\n") + f"\n{name}\n")
        return name


def lines_of(name, listing):
    """一覧の中の、このモデルの行。書き方が違っても、同じモデルなら含める。"""
    def same(line):
        with contextlib.suppress(ValueError):
            return clean(line.partition("#")[0]) == name
        return False

    name = clean(name)
    return [x for x in listing.splitlines(keepends=True) if same(x)]


def remove(name):
    with lock:
        gone = lines_of(name, text())
        write("".join(x for x in text().splitlines(keepends=True) if x not in gone))


def restore():
    with lock:
        LIST.unlink(missing_ok=True)


def edit():
    """一覧をテキストエディットで開く。"""
    with lock:
        write(text())
    system.edit(LIST)


def fits(size):
    return size <= ollama.memory() * ollama.MEMORY_SHARE


class Download:
    def __init__(self, name):
        self.name, self.phase = name, "ollama"
        self.done = self.total = 0
        self.parts, self.speed = {}, deque()
        self.stopped = False

    def view(self):
        return dict(
            name=self.name,
            phase=self.phase,
            done=self.done,
            total=self.total,
            percent=int(100 * self.done / self.total) if self.total else None,
            eta=self.eta(),
        )

    def eta(self):
        """終わる時刻。速さが分かるまでは None。"""
        with lock:
            if self.phase != "download" or len(self.speed) < 2:
                return None
            (t0, b0), (t1, b1) = self.speed[0], self.speed[-1]
        if t1 - t0 < 3 or b1 <= b0:
            return None
        return time.time() + (self.total - self.done) * (t1 - t0) / (b1 - b0)

    def take(self, data):
        """Ollama の知らせ 1 行を取り込む。"""
        if data.get("error"):
            wrong = re.search(r"not exist|not found|invalid", str(data["error"]))
            raise Stop(UNKNOWN if wrong else system.LOST)
        if not data.get("total"):
            if self.total and self.done >= self.total:
                self.phase = "finish"
            return
        with lock:
            self.parts[data.get("digest") or ""] = (data.get("completed") or 0, data["total"])
            done = sum(d for d, _ in self.parts.values())
            total = sum(n for _, n in self.parts.values())
            now = time.monotonic()
            if done < self.done:
                self.speed.clear()
            self.done, self.total, self.phase = done, total, "download"
            if not self.speed or now - self.speed[-1][0] >= 0.5:
                self.speed.append((now, done))
            while len(self.speed) > 2 and now - self.speed[0][0] > WINDOW:
                self.speed.popleft()
        if not fits(total):
            raise Stop(TOO_BIG)
        if shutil.disk_usage(setup_ollama.folder()).free < total - done + SPARE:
            raise Stop(NO_ROOM)

    def pull(self):
        conn = http.client.HTTPConnection(ollama.HOST, config.values["ollama_port"], timeout=60)
        try:
            conn.request("POST", "/api/pull", json.dumps(dict(model=self.name)))
            with conn.getresponse() as response:
                for line in response:
                    if self.stopped:
                        raise Stop("")
                    data = json.loads(line)
                    self.take(data)
                    if data.get("status") == "success":
                        return True
        except (OSError, http.client.HTTPException, ValueError):
            pass
        finally:
            conn.close()
        return False

    def fetch(self):
        if not setup_ollama.running():
            try:
                setup_ollama.stop_disk_cache()
                setup_ollama.start(setup_ollama.install())
            except (SystemExit, OSError, subprocess.SubprocessError) as exc:
                raise Stop(system.NO_OLLAMA) from exc
        self.phase = "start"
        left = TRIES
        while left:
            before = self.done
            if self.pull():
                break
            if self.stopped:
                raise Stop("")
            left = TRIES if self.done > before else left - 1  # 進んでいる間は、何度でもつなぎ直す
            self.speed.clear()
            time.sleep(3)
        else:
            raise Stop(system.LOST)
        try:
            ollama.ensure_local(self.name)
        except ollama.OllamaError as exc:
            raise Stop(str(exc)) from exc

    def run(self):
        global current, problem
        # 取り寄せの間は、Mac を自動でスリープさせない。
        awake = system.awake_while(os.getpid())
        reason = ""
        try:
            self.fetch()
        except Stop as exc:
            reason = str(exc) or None
        except Exception:
            reason = system.LOST
            raise
        finally:
            awake.terminate()
            awake.wait()
            with lock:
                if current is self:
                    saved = ollama.saved()
                    if saved.get("pending") == self.name:
                        choice = saved.get("choice") if reason != "" else self.name
                        ollama.save(choice=choice or "", pending="")
                    current, problem = None, reason or ""


def use(name):
    """このモデルを標準にする。入っていなければ取り寄せ、終わったら標準にする。"""
    global current, problem
    name = clean(name)
    with lock:
        if name in [m["name"] for m in ollama.models()]:
            ollama.save(choice=name, pending="")
            problem = ""
            return True
        if current:
            return current.name == name
        problem = ""
        if name in SIZES and not fits(SIZES[name] * 10**9):
            problem = TOO_BIG
            return False
        ollama.save(choice=ollama.saved().get("choice", ""), pending=name)
        current = Download(name)
        threading.Thread(target=current.run, daemon=True).start()
        return True


def cancel():
    global current, problem
    with lock:
        if current:
            current.stopped = True
            current, problem = None, ""
            ollama.save(choice=ollama.saved().get("choice", ""), pending="")


def resume():
    """前に閉じたときの続きを取り寄せる。"""
    name = ollama.saved().get("pending")
    if name:
        with contextlib.suppress(ValueError):
            use(name)


def progress():
    with lock:
        return current.view() if current else None


def missing(found):
    """一覧にあって、まだ入っていないもの。"""
    have = {m["name"] for m in found}
    return [name for name, _ in entries() if name not in have]


def view(found):
    listed, have = entries(), {m["name"]: m["size"] for m in found}
    rows = [
        dict(
            name=name,
            note=note,
            listed=name in dict(listed),
            size=have.get(name, 0),
            installed=name in have,
            big=not fits(have.get(name) or SIZES.get(name, 0) * 10**9),
        )
        for name, note in [*listed, *((n, "") for n in have if n not in dict(listed))]
    ]
    return dict(
        machine=dict(chip=system.chip(), memory=ollama.memory(), free=shutil.disk_usage(setup_ollama.folder()).free),
        models=rows,
        current=ollama.default(found),
        download=progress(),
        problem=problem,
        file=str(LIST),
        edited=LIST.is_file(),
    )
