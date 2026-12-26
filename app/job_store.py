"""受け付けた録音の記録の保管。一覧、保存先、ロックの持ち主。

記録（dict）を書き換えてよいのは update() と change() だけ。保存できたあとで、手元の値を変える。
"""

import json
import threading

import system


class JobStore:
    def __init__(self, root):
        self.root = root
        self.items = {}
        self.lock = threading.RLock()  # 順番、受信、更新の切り替えも、これで守る

    def directory(self, j):
        return self.root / j["id"]

    def all(self):
        with self.lock:
            return list(self.items.values())

    def living(self):
        """消している途中のものを除く。"""
        return [j for j in self.all() if j["state"] != "deleting"]

    def get(self, key):
        """番号から探す。消している途中なら None。"""
        with self.lock:
            j = self.items.get(key)
            return j if j and j["state"] != "deleting" else None

    def holds(self, j):
        """前に受け取った記録が、いまも生きているか。同じ番号で戻した別のノートとは区別する。"""
        return self.get(j["id"]) is j

    def update(self, j, **changes):
        """記録を保存する。一覧に入れる前の、新しい記録にも使う。"""
        with self.lock:
            folder = self.directory(j)
            tmp = folder / "update.tmp"
            tmp.write_text(json.dumps(dict(j, **changes)))
            system.swap(tmp, folder / "meta.json")
            j.update(changes)

    def change(self, j, **changes):
        """いまも生きている記録だけを変える。待つ間に消されていれば、何もせず False。"""
        with self.lock:
            if not self.holds(j):
                return False
            self.update(j, **changes)
            return True

    def add(self, j):
        with self.lock:
            self.items[j["id"]] = j

    def forget(self, j):
        with self.lock:
            self.items.pop(j["id"], None)
