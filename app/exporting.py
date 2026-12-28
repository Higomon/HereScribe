"""できあがった文字起こしと文書を、決めたフォルダに書き出す。"""

from pathlib import Path
import time

import jobs
import note_store
import audio_place
import reports
import titles

NO_FOLDER = "保存先のフォルダが見つかりません。つなぎ直すか、選び直してください。"
NO_WRITE = "保存先のフォルダに書き込めません。空き容量と許可を確かめてください。"


def settled(j):
    """本文と文書がそろっているか。文書を作るのを止めたり失敗したりしても、できていた分は書き出す。"""
    return j["state"] == "done" or j["kind"] != "speech" and j["state"] in ("failed", "stopped")


def pending(j, since):
    """まだ書き出していない結果。(種類, 名前, できた時刻)"""
    if not settled(j):
        return []
    made, english = j.get("exported", {}), jobs.language(j) == "en"
    rows = []
    if j["kind"] != "minutes" or j.get("records") or j.get("transcribed"):
        if not j.get("imported") and "result" not in made and jobs.transcribed(j) >= since:
            rows.append(("result", "transcript" if english else "文字起こし", jobs.transcribed(j)))
    for kind, record in j.get("records", {}).items():
        # まとめを作るついでにできた仕分けは、頼まれるまで出さない。私用の発言が、共有のフォルダに出るため
        asked = record.get("asked", record["finished"])
        if made.get(kind) != record["finished"] and asked is not None and asked >= since:
            rows.append((kind, jobs.name_of(kind, record), record["finished"]))
    return rows


class ResultExporter:
    def __init__(self, settings):
        self.settings = settings
        self.problem = ""

    def set_folder(self, folder):
        """決めたあとにできた結果から書き出す。過去の分をまとめて書き出すことはしない。"""
        with self.settings.lock:
            self.settings.save(folder=folder, since=time.time(), disk=audio_place.disk_of(folder))

    def export(self):
        """できあがった文字起こしと文書を、決めたフォルダに書き出す。同じ名前のファイルは上書きしない。"""
        with self.settings.lock:  # 途中で変えられても、保存先と開始の時刻を取り違えない
            folder, since = self.settings["folder"], self.settings["since"]
            disk = self.settings.values.get("disk")
        if not folder:
            self.problem = ""
            return
        if not Path(folder).is_dir() or disk and audio_place.disk_of(folder) != disk:  # 別のディスクがつながっているか、まだ確かめられない
            self.problem = NO_FOLDER
            return
        with jobs.lock:
            ready = [(j, pending(j, since)) for j in jobs.store.all()]
        self.problem = ""
        for j, rows in ready:
            for kind, label, finished in rows:
                with jobs.lock:
                    if not settled(j):
                        break
                    place = jobs.directory(j)
                    text = note_store.transcript(place) if kind == "result" else (place / kind).read_text()
                with self.settings.lock:
                    if self.settings["folder"] != folder:  # 途中で、保存先を変えたか、やめた
                        return
                try:
                    target = Path(folder)
                    part = reports.export_folder(kind)
                    if part:
                        target /= part
                        target.mkdir(exist_ok=True)
                    note_store.write_new(target, titles.file_stem(j), label, text, again=True)
                except OSError:
                    self.problem = NO_WRITE
                    return
                with jobs.lock:
                    jobs.store.change(j, exported=dict(j.get("exported", {}), **{kind: finished}))
