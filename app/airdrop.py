"""AirDrop で届いた音声の片づけ。

取り込んだら、文字起こし前の置き場所に移し、保存先に同じものができたら消す。ノートが先に消されたら、届いた場所に戻す。
"""

import contextlib
import filecmp
from pathlib import Path
import shutil

import audio_files
import audio_place
import jobs
import system
import taking
import waiting_place


def free_name(folder, name):
    old = Path(name)
    for n in range(1, 1000):
        path = Path(folder) / (old.name if n == 1 else f"{old.stem} {n}{old.suffix}")
        if not path.exists():
            return path
    raise OSError("名前が足りません")


class AirDropOriginals:
    """届いた音声の控えは、設定の came に残す。途中で終わっても、次の起動で続ける。"""

    def __init__(self, settings):
        self.settings = settings

    def put_aside(self, path, mark, job):
        """取り込んだ AirDrop の音声を、文字起こし前の置き場所に移す。移せなければ、届いた場所のまま続ける。"""
        row = dict(job=job, path=str(path), home=str(path), mark=mark)
        with contextlib.suppress(OSError), waiting_place.offer(path) as place:
            if not place:
                raise OSError("置けない")
            folder, ready = place
            new = free_name(folder, path.name)
            system.publish(ready, new)
            row["path"] = str(new)
            if ready != path:
                path.unlink()
            with self.settings.lock:  # 同じ名前と日時で送り直されたときに、気づけるように
                if self.settings["inbox"] and mark in self.settings["inbox"]["seen"]:
                    self.settings["inbox"]["seen"].remove(mark)
        with self.settings.lock:
            self.settings["came"].append(row)
            self.settings.save()

    def bring_back(self, row):
        """ノートが消されたとき。音声はこれしか残っていないので、届いた場所に戻す。"""
        path, home = Path(row["path"]), Path(row["home"])
        if path == home or not path.is_file():
            return
        new = free_name(home.parent, home.name)
        info = path.stat()
        with self.settings.lock:  # 戻した音声を、新しく届いたものとして取り込まない
            if self.settings["inbox"] and new.is_relative_to(self.settings["inbox"]["path"]):
                self.settings["inbox"]["seen"].append(taking.mark_of(new, self.settings["inbox"]["path"], info))
                self.settings.save()
            shutil.move(path, new)

    def erase_original(self, path, kept, j, seen):
        """比べたときのままなら、届いた音声を消す。比べている間に、差し替わったり、ノートや写しが消えたりすることがある。"""
        with jobs.lock, self.settings.lock:
            if (
                not jobs.store.holds(j)
                or j.get("audioDeleted")
                or audio_place.find(j, jobs.directory(j)) != kept
                or not (path.is_file() and kept.is_file() and audio_place.sure(j))
                or path.is_symlink()
                or kept.is_symlink()
                or path.samefile(kept)
                or (audio_files.identity(path), audio_files.identity(kept)) != seen
            ):
                return False
            path.unlink()
            return True

    def tidy(self):
        """AirDrop で届いた音声を、文字起こしのあと片づける。

        保存先に、1 バイトも違わない写しがあれば消す。WAV のように形を変えて保存したものは、元の音声も保存先に移す。
        """
        with self.settings.lock:
            rows = list(self.settings["came"])
        for row in rows:
            path, kept = Path(row["path"]), None
            with jobs.lock:
                j = jobs.store.get(row["job"])
                alive = j and not j.get("audioDeleted")
                if alive:
                    if not audio_place.heard(j) or audio_place.state["folder"] and not j.get("audioAt"):
                        continue  # 文字起こしの途中か、保存先に移す前
                    kept = audio_place.find(j, jobs.directory(j))
            if not alive:
                self.bring_back(row)
            elif path.is_file() and not path.is_symlink():
                if not kept.is_file() or not audio_place.sure(j):  # ディスクが外れているか、まだ照合していない
                    continue
                if not path.samefile(kept):
                    seen = audio_files.identity(path), audio_files.identity(kept)
                    if filecmp.cmp(path, kept, shallow=False):
                        if not self.erase_original(path, kept, j, seen):
                            continue  # 比べている間に変わった。次の見回りで比べ直す
                    elif j.get("audioAt"):
                        if not audio_place.writable(audio_place.state["folder"]) or not audio_place.inside(kept):
                            continue
                        shutil.move(path, free_name(kept.parent, path.name))
            with self.settings.lock:
                self.settings["came"].remove(row)
                self.settings.save()
            if path.parent.name == audio_place.WORKING:
                with contextlib.suppress(OSError):
                    path.parent.rmdir()  # 空のときだけ消える
