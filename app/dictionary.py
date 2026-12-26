"""用語辞書。この Mac に 1 つだけ置き、どの画面からも、自動の取り込みと AI エージェントからも同じものを使う。"""

import contextlib
import hashlib
import json
import os
import threading

import config
import jobs
import system

STORE = config.HOME / "dictionary.json"
MAX_ROWS = 150
lock = threading.RLock()


def rows():
    """[誤変換, 正しい表記] の並び。誤変換は空のことがある。"""
    with contextlib.suppress(OSError, ValueError):
        data = json.loads(STORE.read_text(encoding="utf-8"))
        jobs.glossary(data)
        return data
    return []


def view():
    data = rows()
    mark = hashlib.sha256(json.dumps(data).encode()).hexdigest()[:16]
    return dict(rows=data, version=mark)


def save(data, version):
    """別の画面で変わっていたら None。"""
    if not isinstance(data, list) or len(data) > MAX_ROWS:
        raise ValueError
    jobs.glossary(data)
    with lock:
        if version != view()["version"]:
            return None
        tmp = STORE.with_suffix(".tmp")
        fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            json.dump(data, f, ensure_ascii=False)
        system.swap(tmp, STORE)
        return view()


def merged(extra):
    """その録音だけの用語を先にして、辞書を足す。"""
    if not isinstance(extra, list):
        raise ValueError
    jobs.glossary(extra)
    wrongs = {w.strip() for w, _ in extra if w.strip()}
    rest = [row for row in rows() if row not in extra and row[0] not in wrongs]
    return (extra + rest)[:MAX_ROWS]
