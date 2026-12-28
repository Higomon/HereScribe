"""見張るフォルダ。iPhone から AirDrop で届く「ダウンロード」も、ここで見る。"""

from pathlib import Path
import time

import audio_files
import audio_place
import jobs
import system
import taking

SETTLE = 4  # 書き込みがこの秒数止まってから取り込む
NO_INBOX = "見張るフォルダを読めません。つなぎ直すか、選び直してください。"
OWN_FOLDER = "HereScribeが音声を置くフォルダです。別のフォルダを選んでください。"
WAITING = "空き容量が足りません。空きしだい、続きをインポートします。"


class InboxMonitor(taking.Collector):
    def __init__(self, settings, airdrop):
        super().__init__(settings)
        self.airdrop = airdrop
        self.problem = ""
        self.arrived = {}  # 録音の印 → 最初に見た時刻
        self.twice = {}  # AirDrop で届いたが、同じ録音のノートがある音声の印 → そのノートの番号。画面で聞く
        self.anyway = set()  # それでも取り込むと答えた音声の印
        self.music = {}  # AirDrop で届いた曲の印 → ファイル名。文字起こしするかを画面で聞く
        self.wanted = set()  # 文字起こしすると答えた曲の印

    def watch(self):
        with self.settings.lock:
            inbox = self.settings["inbox"]
        problem = ""
        if inbox and any(map(audio_place.ours, [inbox["path"], *Path(inbox["path"]).parents])):
            problem = OWN_FOLDER
        elif inbox:
            try:
                if inbox.get("disk") and audio_place.disk_of(inbox["path"]) != inbox["disk"]:
                    raise OSError  # 同じ場所に、別のディスクがつながっている
                if self.take_new(inbox, Path(inbox["path"])):
                    problem = WAITING
            except OSError:
                problem = NO_INBOX
        self.problem = problem

    def take_new(self, source, folder):
        """新しい録音を取り込む。残りがあれば True。"""
        with self.settings.lock:
            seen = set(source["seen"])
        rows = [row for row in taking.recordings(folder, jobs.FORMATS) if row[0] not in seen]
        if source.get("airdrop"):
            rows = [row for row in rows if system.airdropped(row[1])]
        return self.collect(source, folder, [[row] for row in rows])

    def ready(self, mark):
        return not SETTLE or time.monotonic() - self.arrived.setdefault(mark, time.monotonic()) >= SETTLE

    def accept(self, source, group):
        mark, path, size, _ = group[0]
        if source.get("airdrop") and mark not in self.wanted and audio_files.is_music(path):
            return taking.Taken(taking.MUSIC), {}
        return taking.take(path, size, self.settings, again=mark in self.anyway, inside=bool(source.get("airdrop"))), {}

    def note(self, source, group, done, about):
        self.arrived.pop(group[0][0], None)

    def after(self, source, group, done):
        mark, path = group[0][:2]
        asked = source.get("airdrop") and done.outcome in (taking.SAME, taking.MUSIC)
        if not asked:  # 曲で、同じ録音でもあれば、続けて 2 つ聞く。前の答えは、決着するまで覚えておく
            self.anyway.discard(mark)
            self.wanted.discard(mark)
        if source.get("airdrop"):
            if done.outcome == taking.CREATED:
                self.airdrop.put_aside(path, mark, done.job)
            elif done.outcome == taking.SAME:
                self.twice[mark] = done.job  # 送った本人が待っているので、黙って飛ばさない
            elif done.outcome == taking.MUSIC:
                self.music[mark] = path.name

    def duplicates(self):
        """同じ録音のノートがあり、返事を待っている音声。(印, ノートの番号)"""
        with self.settings.lock:
            return list(self.twice.items())

    def answer(self, mark, again):
        """同じ録音のノートがある音声を、それでも取り込むか。"""
        with self.settings.lock:
            if not isinstance(mark, str) or not self.twice.pop(mark, None):
                return False
            if again:
                self.take_again(mark, self.anyway)
        return True

    def songs(self):
        """曲とみなして、返事を待っている音声。(印, ファイル名)"""
        with self.settings.lock:
            return list(self.music.items())

    def answer_music(self, marks, wanted):
        """曲を文字起こしするか。しないものは、届いた場所にそのまま残す。"""
        if not isinstance(marks, list) or not all(isinstance(m, str) for m in marks):
            raise ValueError
        with self.settings.lock:
            found = [m for m in marks if self.music.pop(m, None)]
            for mark in found if wanted else ():
                self.take_again(mark, self.wanted)
        return bool(found)

    def take_again(self, mark, allowed):
        """飛ばした音声を、次の見回りで取り込む。"""
        inbox = self.settings["inbox"]
        if inbox and mark in inbox["seen"]:
            inbox["seen"].remove(mark)
            allowed.add(mark)
            self.arrived[mark] = time.monotonic() - SETTLE  # 書き込みは終わっている
            self.settings.save()

    def set(self, folder, airdrop=False):
        """見張るフォルダを決める。いま入っている録音は取り込まない。"""
        inbox = dict(path=folder, airdrop=airdrop, disk=audio_place.disk_of(folder), seen=[r[0] for r in taking.recordings(folder, jobs.FORMATS)]) if folder else None
        with self.settings.lock:
            self.settings.save(inbox=inbox)
            self.arrived.clear()
            self.twice.clear()
            self.anyway.clear()
            self.music.clear()
            self.wanted.clear()

    def set_airdrop(self, on):
        """AirDrop で届いた音声だけにするか、フォルダの音声すべてにするか。AirDrop は「ダウンロード」に届く。"""
        if not isinstance(on, bool) or not system.AIRDROP:
            raise ValueError
        self.set(str(system.downloads()), on)
