"""自動の取り込みと保存の設定（auto.json）。書き換えるのは、ここだけ。"""

import contextlib
import json
import os
import threading

import system


def clean():
    return dict(folder="", since=0.0, language="ja", recorders=[], inbox=None, documents=[], titles=True, clock=False, erase=False, came=[])


class AutoSettings:
    """取り込み元の控え（seen や log）も同じファイルに入るので、変えるときは lock を取る。

    jobs.lock も要るときは、必ず jobs.lock を先に取る。
    """

    def __init__(self, path):
        self.path = path
        self.lock = threading.RLock()
        self.values = clean()

    def __getitem__(self, key):
        return self.values[key]

    def load(self):
        """戻り値は、前の設定があったか。"""
        with self.lock, contextlib.suppress(OSError, ValueError):
            if not self.path.exists():
                return False
            self.values.update(json.loads(self.path.read_text()))
        return True

    def save(self, **changes):
        """保存できたときだけ、設定が変わる。"""
        with self.lock:
            tmp = self.path.with_suffix(".tmp")
            fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
            with os.fdopen(fd, "w") as f:
                json.dump(dict(self.values, **changes), f)
            system.swap(tmp, self.path)
            self.values.update(changes)

    def in_use(self, source):
        """取り込み元が、いまも登録されているか。見回りの間に外されることがある。"""
        return source is self.values["inbox"] or any(source is r for r in self.values["recorders"])
