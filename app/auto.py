"""自動の取り込みと保存。部品を組み立て、別々に動かし、画面に出す状態をまとめる。

  taking.py          見つけた録音を受け付けに回す
  recorder_watch.py  ボイスレコーダー（recorder_erase.py が削除、recorder_clock.py が時刻合わせ）
  inbox.py           見張るフォルダと AirDrop（airdrop.py が届いた音声の片づけ）
  auto_documents.py  文書の自動作成
  exporting.py       テキストの書き出し
  auto_settings.py   これらの設定
"""

from pathlib import Path
import subprocess
import sys
import threading

from airdrop import AirDropOriginals
import audio_place
from auto_documents import DocumentPlanner
from auto_settings import AutoSettings
import config
from exporting import ResultExporter
from inbox import InboxMonitor
import jobs
import recorder_clock
import recorder_parts
from recorder_erase import RecorderEraser
from recorder_watch import RecorderMonitor
import system

POLL = 2
INBOX_POLL = 5
choosing = threading.Lock()


class Automation:
    def __init__(self, path):
        self.settings = AutoSettings(path)
        self.eraser = RecorderEraser(self.settings)
        self.recorders = RecorderMonitor(self.settings, self.eraser)
        self.airdrop = AirDropOriginals(self.settings)
        self.inbox = InboxMonitor(self.settings, self.airdrop)
        self.documents = DocumentPlanner(self.settings)
        self.exporter = ResultExporter(self.settings)

    def load(self):
        if not self.settings.load():
            if system.AIRDROP:  # 初めてのとき。iPhone から送るだけで始まる
                self.inbox.set_airdrop(True)
        elif any("template" in p for p in self.settings["documents"]):  # 前の版は、書式の中身もここに持っていた
            self.documents.set(self.settings["documents"])

    def run(self):
        """見張りを続ける。取り込みに時間がかかっても書き出しが止まらないよう、別々に動かす。"""

        def loop(step, pause):
            while not jobs.shutdown.is_set():
                try:
                    step()
                except (OSError, ValueError, KeyError) as exc:
                    print("自動処理:", type(exc).__name__, file=sys.stderr, flush=True)
                    jobs.shutdown.wait(10)
                jobs.shutdown.wait(pause)

        self.load()
        recorder_parts.clear()
        for step in (
            (self.recorders.watch, POLL),
            (self.inbox.watch, INBOX_POLL),
            (self.exporter.export, POLL),
            (self.documents.follow_up, POLL),
            (self.airdrop.tidy, INBOX_POLL),
        ):
            threading.Thread(target=loop, args=step, daemon=True).start()

    def view(self):
        shown = lambda path: system.place_names(path) if path else []
        with self.settings.lock:
            now, there = self.settings, self.recorders.places()
            inbox, folder, audio = now["inbox"], now["folder"], audio_place.state["folder"]
            known = {r["id"] for r in now["recorders"]}
            problems = dict(folder=self.exporter.problem, recorder=self.recorders.problem, inbox=self.inbox.problem)
            out = dict(
                folder=folder,
                folderShown=shown(folder),
                synced=bool(folder) and config.in_cloud(folder),
                language=now["language"],
                titles=now["titles"],
                clock=now["clock"],
                erase=now["erase"],
                clockable=any(k in known and recorder_clock.supported(p) for k, p in there.items()),
                documents=[p["kind"] for p in now["documents"]],
                inbox=inbox["path"] if inbox else "",
                inboxShown=shown(inbox and inbox["path"]),
                airdrop=bool(inbox and inbox.get("airdrop")) if system.AIRDROP else None,
                audioPath=audio_place.where(),
                audioShown=shown(audio),
                taken=self.recorders.taken + self.inbox.taken,
                recorders=[dict(id=r["id"], name=r["name"], connected=r["id"] in there) for r in now["recorders"]],
            )
        found, denied = self.recorders.unknown(there)
        if denied:
            problems["recorder"] = system.DENIED
        return dict(out, found=found, problems=problems, problem=problems["recorder"] or problems["inbox"] or problems["folder"])

    def set_language(self, value):
        if value not in ("ja", "en"):
            raise ValueError
        self.settings.save(language=value)

    def switch(self, name, value):
        """オンとオフだけの設定。"""
        if type(value) is not bool or name not in ("clock", "titles", "erase"):
            raise ValueError
        if name == "erase":
            self.eraser.switch(value)
        else:
            self.settings.save(**{name: value})


automation = Automation(config.HOME / "auto.json")


def place(value):
    """AI エージェントから渡された場所。クラウドと同期する場所は、画面で本人が選んだときだけ使う。"""
    path = Path(value).expanduser() if isinstance(value, str) else Path()
    if not path.is_absolute() or not path.is_dir() or config.in_cloud(path):
        raise ValueError
    return str(path)


def choose_folder(put):
    """Mac のフォルダ選択の画面を出す。取り消したときは変えない。"""
    if not choosing.acquire(blocking=False):
        return False
    try:
        folder = system.pick_folder()
    except subprocess.TimeoutExpired:
        return False
    finally:
        choosing.release()
    if not folder:
        return False
    put(folder)
    return True
