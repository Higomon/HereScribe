"""1 つのノートへの操作。server.py と、ノートの中のファイルの間に立つ。

どの操作も、待つ間に消されたノートには何もせず Gone を投げる。HTTP のことは知らない。
"""

import hashlib
import json
import time

import dropped
import formats
import jobs
import material_marks
from material_store import Materials
import note_archive
import note_markdown
import note_store
import redo
import reports
import system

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

    def materials(self, key=None):
        with jobs.lock:
            self._alive()
            files = Materials(self.folder)
            if key is None:
                return dict(items=[files.view(path) for path in files.entries()],
                            editable=jobs.can_change_materials(self.j), corrector=bool(self.j.get("corrector")))
            path = files.find(key)
            if not path:
                raise Gone
            return files.view(path, detail=True)

    def original(self, key):
        with jobs.lock:
            self._alive()
            files = Materials(self.folder)
            path = files.find(key)
            source = path and files.source(path)
            if not source:
                raise Gone
            return files.open_original(source), source.suffix

    def read(self):
        with jobs.lock:
            self._alive(text=True)
            note = note_store.read(self.folder)
            jobs.catch_up(self.j)
            language = jobs.language(self.j)
            if note.get("tagRule"):
                meeting = reports.tag_rule(dict(judge="meeting"), language)
                note["tagJudge"] = "meeting" if note["tagRule"] == meeting else "day"
            note.update(
                duration=self.j.get("duration"),
                doubts=dropped.located(self._doubts(), note["parts"]),
                templates=formats.templates(language),
                templateNames=reports.NAMES,
            )
            note["defaultJudge"] = reports.default_judge(note, language)
            if "material_changes" in note:
                note["material_changes"] = material_marks.located(note["material_changes"], note["parts"])
            return note

    def edit(self, change, *, accepted=None):
        """本文を直す。分けたり、つなげたりしたときは、区間と、抜けの候補の新しい位置も返す。"""
        with jobs.lock:
            self._alive(text=True)
            done = {}
            version = note_store.update(self.folder, change, accepted=accepted, result=done)
            if version is None:
                raise Stale
            jobs.update(self.j, version=version)
            done["version"] = version
            if "split" in change or "join" in change:
                done["parts"] = note_store.read(self.folder)["parts"]
                done["doubts"] = dropped.located(self._doubts(), done["parts"])
            return done

    def change_tag(self, version, ref, tag):
        with jobs.lock:
            self._alive(text=True)
            version = note_store.change_tag(self.folder, version, ref, tag)
            if version is None:
                raise Stale
            jobs.update(self.j, version=version)
            if reports.SPLIT in self.j.get("records", {}) and not jobs.busy(self.j):
                jobs.rebuild_split(self.j, note_store.read(self.folder))
            return dict(version=version)

    def rebuild_split(self, version):
        with jobs.lock:
            self._alive(text=True)
            if reports.SPLIT not in self.j.get("records", {}):
                raise Gone
            note = note_store.read(self.folder)
            if jobs.busy(self.j) or note["version"] != version:
                raise Stale
            if not any(p.get("tag") for p in note["parts"]):
                raise ValueError
            jobs.rebuild_split(self.j, note)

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

    def use_doubt(self, key, version):
        """抜けの候補を本文に入れる。"""
        with jobs.lock:
            note = self.read()
            d = next((d for d in note["doubts"] if d["id"] == key), None)
            if not d or "review" in d:
                raise Stale
            if "heard" in d:
                return self._add_omitted(d, version)
            text, gap = note["parts"][d["index"]]["text"], " " if jobs.language(self.j) == "en" else ""
            left, right = text[: d["at"]].rstrip(), text[d["at"] :].lstrip()
            text = left + (gap if left else "") + d["text"] + (gap if right else "") + right
            if version != note["version"]:
                raise Stale
            before = (self.folder / DOUBTS).read_bytes()
            self.dismiss_doubt(key)  # 先に印を消す。逆だと、消せなかったときに同じ文を二度入れてしまう
            try:
                done = self.edit(dict(version=version, changes={str(d["index"]): text}))
            except BaseException:
                if note_store.read(self.folder)["version"] == version:  # 本文が変わっていなければ、印を戻す
                    (self.folder / DOUBTS).write_bytes(before)
                raise
            return dict(done, index=d["index"], text=text)

    def _add_omitted(self, d, version):
        """本文に入れなかった音を、新しい区間として足す。"""
        before = (self.folder / DOUBTS).read_bytes()
        if version != note_store.read(self.folder)["version"]:
            raise Stale
        self.dismiss_doubt(d["id"])
        speaker = "Unknown speaker" if jobs.language(self.j) == "en" else "話者不明"
        try:
            made = note_store.insert(self.folder, version, d["time"], d["end"], d["text"], speaker)
            if made is None:
                raise Stale
        except BaseException:
            (self.folder / DOUBTS).write_bytes(before)
            raise
        jobs.update(self.j, version=made[0])
        note = self.read()
        return dict(version=made[0], index=made[1], parts=note["parts"], doubts=note["doubts"],
                    material_changes=note.get("material_changes", []))

    def redo(self):
        """やり直しの案。まだ選んでいないものがあるときだけ。"""
        with jobs.lock:
            self._alive()
            if not jobs.info(self.j).get("redo"):
                raise Gone
            file = self.folder / REDO
            raw, note = file.read_bytes(), note_store.read(self.folder)
            rows, mark = json.loads(raw), f"{self.j['id']} {file.stat().st_mtime_ns} ".encode()
            found = redo.matches(rows, note["parts"])
            parts = note["parts"]
            rows = [
                dict(r, index=i, edited=r["edited"] or i is not None and parts[i]["text"] != parts[i]["original"])
                for r, i in ((r, found.get(n)) for n, r in enumerate(rows))
            ]
            return dict(id=hashlib.sha256(mark + raw).hexdigest()[:16], version=note["version"], rows=rows, terms=self.j.get("redoTerms", 0))

    def use_redo(self, key, version, chosen=None):
        """案を本文に入れ、案を片付ける。key は見ていた案、version は見ていた本文。chosen がなければ、手で直していない区間のすべて。"""
        with jobs.lock:
            now = self.redo()
            if key != now["id"]:
                raise Stale
            rows = now["rows"]
            if chosen is None:
                chosen = [n for n, r in enumerate(rows) if r["diff"] and not r["edited"] and r["index"] is not None]
            if not isinstance(chosen, list) or any(type(n) is not int or not 0 <= n < len(rows) for n in chosen):
                raise ValueError
            if any(rows[n]["index"] is None for n in chosen):
                raise Stale
            if not chosen:
                raise Stale
            accepted = {rows[n]["index"]: rows[n]["material_changes"] for n in chosen if rows[n].get("material_changes")}
            done = self.edit(dict(version=version, changes={str(rows[n]["index"]): rows[n]["after"] for n in chosen}),
                             accepted=accepted)
            used = (self.folder / REDO).stat().st_mtime_ns
            try:
                self.discard_redo()
            except OSError:  # 本文は直し終えた。消せなかった案は、使い終えたものとして扱う
                jobs.update(self.j, redoUsed=used)
            texts = {rows[n]["index"]: rows[n]["after"] for n in chosen}
            return dict(done, texts=texts, used=len(chosen), left=sum(bool(r["diff"]) for r in rows) - len(chosen))

    def discard_redo(self, key=None):
        """案を捨てる。key があれば、見ていた案と同じときだけ。"""
        with jobs.lock:
            self._alive()
            if key is not None and self.redo()["id"] != key:
                raise Stale
            (self.folder / REDO).unlink(missing_ok=True)

    def report(self, kind):
        with jobs.lock:
            self._alive()
            if not reports.is_report(kind) or not (self.folder / kind).is_file():
                raise Gone
            return (self.folder / kind).read_bytes()

    def edit_report(self, kind, text, mark):
        """文書を手で直す。mark は、見ていた版。仕分けた発言は、本文の方を直す。"""
        if kind == reports.SPLIT or kind in reports.PARTS or not isinstance(text, str) or not text.strip() or len(text) > 500_000:
            raise ValueError
        with jobs.lock:
            self._alive()
            record = self.j.get("records", {}).get(kind)
            if not record or not (self.folder / kind).is_file():
                raise Gone
            if mark != jobs.report_mark(record) or jobs.busy(self.j) and jobs.output_name(self.j) == kind:
                raise Stale
            pending = self.folder / "report.tmp"
            pending.write_text(text)
            system.swap(pending, self.folder / kind)
            record = dict(record, edited=time.time())
            jobs.update(self.j, records={**self.j["records"], kind: record})
            return jobs.report_mark(record)

    def remove_report(self, kind):
        """文書を消す。仕分けは、分けた発言と一緒に消す。"""
        if kind in reports.PARTS:
            raise ValueError
        with jobs.lock:
            self._alive()
            if kind not in self.j.get("records", {}):
                raise Gone
            if jobs.busy(self.j):
                raise Stale
            kinds = (kind, *reports.PARTS) if kind == reports.SPLIT else (kind,)
            sources = dict(self.j.get("sources", {}))
            if jobs.source_of(self.j, kind) == "business":  # 作り直すときも、私用の発言を混ぜない
                sources[kind] = dict(kind=kind, source="business", name=self.j["records"][kind]["name"])
            jobs.update(self.j, records={k: r for k, r in self.j["records"].items() if k not in kinds}, sources=sources)
            for k in kinds:
                (self.folder / k).unlink(missing_ok=True)

    def markdown(self, version):
        with jobs.lock:
            self._alive(text=True)
            note = note_store.read(self.folder)
            if version is not None and version != note["version"]:
                raise Stale
            meta = dict(self.j, language=jobs.language(self.j))
            unsure = dropped.unsure(self._doubts(), note["parts"])
        return note_markdown.render(meta, note, unsure).encode("utf-8")

    def archive(self, version):
        """書き出すファイル。version は、画面が見ている版。"""
        with jobs.lock:
            self._alive()
            view = jobs.info(self.j)
            if jobs.busy(self.j) or not view["hasText"] or self.j["state"] not in ("done", "failed", "stopped") or version != self.j.get("version", "0"):
                raise Stale
            return note_archive.pack(self.folder, view)
