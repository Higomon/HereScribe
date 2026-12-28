"""自動で取り込んだ録音から、決めておいた文書を作る。"""

import formats
import jobs
import ollama
import reports


class DocumentPlanner:
    def __init__(self, settings):
        self.settings = settings

    def follow_up(self):
        """自動で取り込んだ録音の文字起こしが終わったら、決めておいた文書を 1 つずつ作る。"""
        with jobs.lock:
            if jobs.gate.closed:
                return
            for j in jobs.store.all():
                ready = j["state"] == "done" or (j["kind"] != "speech" and j["state"] == "failed")
                if not j.get("plan") or not ready:
                    continue
                step, left = j["plan"][0], j["plan"][1:]
                model = ollama.default()
                source = reports.planned_source(step)
                if source and not (jobs.directory(j) / source).is_file():
                    model = None  # 仕分けに失敗したか、業務の発言がなかった。全体からは作らない
                made = formats.find(step["kind"], jobs.language(j))
                asked = dict(kind=step["kind"], source=source, name=(made or step).get("name"))
                jobs.update(j, plan=left, sources={**j.get("sources", {}), step["kind"]: asked})
                if model and (made or "template" in step):  # 消された書式はとばす
                    jobs.operate(j, "minutes", {**(made or {}), **step, "model": model})
                    jobs.update(j, requested=jobs.transcribed(j))  # 録音と一緒に頼まれた文書。順番が来た時刻ではない

    def set(self, rows):
        """自動で作る文書。仕分けがあれば最初に行い、ほかの文書は業務の分だけから作る。

        中身や名前が付いていれば、書式として保存する。作るときは、その時点の書式を使う。
        """
        if not isinstance(rows, list):
            raise ValueError
        plan, fresh = [], []
        for row in rows:
            if not isinstance(row, dict) or not reports.can_make(row.get("kind")):
                raise ValueError
            kind = row["kind"]
            if row.get("template"):
                made = reports.settings(dict(row, model="check:model"))
                if "name" in made:
                    kind = formats.named(made["name"]) or kind
                fresh.append((kind, made["template"], self.settings["language"], made.get("name")))
            elif not formats.find(kind, self.settings["language"]):
                raise ValueError
            plan.append(dict(kind=kind))
        if len({p["kind"] for p in plan}) < len(plan):
            raise ValueError
        with formats.lock:
            before = formats.load()
            try:
                for row in fresh:
                    formats.save(*row)
                with self.settings.lock:
                    self.settings.save(documents=reports.automatic(plan))
            except (formats.Taken, ValueError, OSError) as exc:
                formats.store(before)  # 1 つでも使えなければ、どれも変えない
                raise exc if isinstance(exc, OSError) else ValueError from None

    def drop(self, kind):
        """消した書式を、自動で作る文書から外す。"""
        with self.settings.lock:
            self.settings.save(documents=[p for p in self.settings["documents"] if p["kind"] != kind])
