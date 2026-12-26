"""できあがった文字起こしと文書を、決めたフォルダに書き出す。"""

from pathlib import Path
import time

import jobs
import note_store
import reports
import titles

NO_FOLDER = "保存先のフォルダが見つかりません。つなぎ直すか、選び直してください。"
NO_WRITE = "保存先のフォルダに書き込めません。空き容量と許可を確かめてください。"


def pending(j, since):
    """まだ書き出していない結果。(種類, 名前, できた時刻)"""
    if j["state"] != "done":
        return []
    made, english = j.get("exported", {}), jobs.language(j) == "en"
    rows = []
    if j["kind"] != "minutes" or j.get("records"):
        if not j.get("imported") and "result" not in made:
            rows.append(("result", "transcript" if english else "文字起こし", j["finished"]))
    for kind, record in j.get("records", {}).items():
        if made.get(kind) != record["finished"]:
            rows.append((kind, record["name"], record["finished"]))
    return [r for r in rows if r[2] >= since]


class ResultExporter:
    def __init__(self, settings):
        self.settings = settings
        self.problem = ""

    def set_folder(self, folder):
        """決めたあとにできた結果から書き出す。過去の分をまとめて書き出すことはしない。"""
        with self.settings.lock:
            self.settings.save(folder=folder, since=time.time())

    def export(self):
        """できあがった文字起こしと文書を、決めたフォルダに書き出す。同じ名前のファイルは上書きしない。"""
        with self.settings.lock:  # 途中で変えられても、保存先と開始の時刻を取り違えない
            folder, since = self.settings["folder"], self.settings["since"]
        if not folder:
            self.problem = ""
            return
        if not Path(folder).is_dir():
            self.problem = NO_FOLDER
            return
        with jobs.lock:
            ready = [(j, pending(j, since)) for j in jobs.store.all()]
        self.problem = ""
        for j, rows in ready:
            for kind, label, finished in rows:
                with jobs.lock:
                    if j["state"] != "done":
                        break
                    place = jobs.directory(j)
                    text = note_store.transcript(place) if kind == "result" else (place / kind).read_text()
                try:
                    target = Path(folder)
                    part = reports.export_folder(kind)
                    if part:
                        target /= part
                        target.mkdir(exist_ok=True)
                    note_store.write_new(target, f"{titles.file_stem(j)}_{label}", text)
                except OSError:
                    self.problem = NO_WRITE
                    return
                with jobs.lock:
                    jobs.store.change(j, exported=dict(j.get("exported", {}), **{kind: finished}))
