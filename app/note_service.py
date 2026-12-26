"""1 つのノートへの操作。server.py と、ノートの中のファイルの間に立つ。

どの操作も、待つ間に消されたノートには何もせず Gone を投げる。HTTP のことは知らない。
"""

import json

import dropped
import formats
import jobs
import note_archive
import note_store
import reports

DOUBTS, REDO = "doubts", "redo"


class Gone(Exception):
    """ノートがない。または、まだ読めない。"""


class Stale(Exception):
    """ほかで変わった。"""


class Note:
    def __init__(self, j):
        self.j = j
        self.folder = jobs.directory(j)

    def _doubts(self):
        file = self.folder / DOUBTS
        return json.loads(file.read_text()) if file.is_file() else []

    def _alive(self, text=False):
        if not jobs.store.holds(self.j) or text and not jobs.has_text(self.j):
            raise Gone

    def read(self):
        with jobs.lock:
            self._alive(text=True)
            note = note_store.read(self.folder)
            note.update(
                doubts=dropped.located(self._doubts(), note["parts"]),
                templates=formats.templates(jobs.language(self.j)),
                templateNames=reports.NAMES,
            )
            return note

    def edit(self, change):
        """本文を直す。分けたり、つなげたりしたときは、区間と、抜けの候補の新しい位置も返す。"""
        with jobs.lock:
            self._alive(text=True)
            version = note_store.update(self.folder, change)
            if version is None:
                raise Stale
            jobs.update(self.j, version=version)
            done = dict(version=version)
            if "split" in change or "join" in change:
                done["parts"] = note_store.read(self.folder)["parts"]
                done["doubts"] = dropped.located(self._doubts(), done["parts"])
            return done

    def rename(self, title):
        with jobs.lock:
            self._alive()
            jobs.rename(self.j, title)
            return self.j["name"]

    def dismiss_doubt(self, key):
        with jobs.lock:
            self._alive()
            rows = [r for r in self._doubts() if r["id"] != key]
            (self.folder / DOUBTS).write_text(json.dumps(rows, ensure_ascii=False))

    def redo(self):
        """やり直しの案。まだ選んでいないものがあるときだけ。"""
        with jobs.lock:
            self._alive()
            if not jobs.info(self.j).get("redo"):
                raise Gone
            return dict(rows=json.loads((self.folder / REDO).read_text()), terms=self.j.get("redoTerms", 0))

    def discard_redo(self):
        with jobs.lock:
            self._alive()
            (self.folder / REDO).unlink(missing_ok=True)

    def report(self, kind):
        with jobs.lock:
            self._alive()
            if not reports.is_report(kind) or not (self.folder / kind).is_file():
                raise Gone
            return (self.folder / kind).read_bytes()

    def archive(self, version):
        """書き出すファイル。version は、画面が見ている版。"""
        with jobs.lock:
            self._alive()
            view = jobs.info(self.j)
            if not view["hasText"] or self.j["state"] not in ("done", "failed", "stopped") or version != self.j.get("version", "0"):
                raise Stale
            return note_archive.pack(self.folder, view)
