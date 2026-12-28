"""テストの共通部分。本物の設定・録音・Ollama には触れない。"""

import os
from pathlib import Path
import sys
import tempfile
import threading
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
HOME = tempfile.TemporaryDirectory(prefix="herescribe-test-")
os.environ["HERESCRIBE_HOME"] = HOME.name
sys.path.insert(0, str(ROOT / "app"))

import audio_place
import auto
import backup
import config
import dictionary
import formats
import jobs
import mail
import remote
import retention
import server
import system
import update

try:
    from playwright.sync_api import sync_playwright
except ImportError:
    sync_playwright = None

HAS_FFMPEG = os.path.isabs(config.FFMPEG)
MODEL = "test-model:latest"


def start(case, target, **values):
    for name, value in values.items():
        mock = patch.object(target, name, value)
        mock.start()
        case.addCleanup(mock.stop)


def isolate(case):
    """空の保存先で jobs を動かす。"""
    tmp = tempfile.TemporaryDirectory()
    case.addCleanup(tmp.cleanup)
    root = Path(tmp.name)
    start(case, jobs, active=None, cleanup=set())
    start(case, jobs.store, root=root, items={})
    start(case, jobs.receiving, stops={}, reserved=0)
    start(case, jobs.gate, writers=0, edit_until=0.0, closed=False)
    settings = tempfile.TemporaryDirectory()
    case.addCleanup(settings.cleanup)
    start(case, jobs.keeper, path=Path(settings.name) / "keep.json", policy=retention.Policy(3, 14), looked=0.0)
    start(case, audio_place, STORE=Path(settings.name) / "audio.json", state=dict(folder="", disk=None, leftover=[], old="", language=""), problem="", waiting=0, apart=False, compared={}, checked={}, searched=(None, 0.0))
    start(case, auto, automation=auto.Automation(Path(settings.name) / "auto.json"))
    start(case, system, japanese=lambda: True)
    secrets = {}
    start(case, mail, STORE=Path(settings.name) / "mail.json", state=dict(mail.state, on=False, account="", to=""), problem="", again=0.0)
    start(case, system, keep_secret=lambda s, a, x: secrets.update({a: x}), read_secret=lambda s, a: secrets.get(a, ""), drop_secret=lambda s, a: secrets.pop(a, None))
    start(case, dictionary, STORE=Path(settings.name) / "dictionary.json")
    start(case, formats, STORE=Path(settings.name) / "formats.json")
    start(case, remote, runner=None)
    start(case, remote.registry, path=root / "remote.json", used={})
    start(case, remote.pairing, asking={}, missed={})
    start(case, remote, state=dict(remote.CLEAN, phase="off"), people={}, looked=0.0)
    start(case, system, TAILSCALE=("/nonexistent",), alone=lambda: True)  # この Mac の本物に聞かない
    start(case, server, local_models=lambda: [dict(name=MODEL, size=1)])
    start(case, update, STORE=Path(settings.name) / "update.json", FEED="", state=dict(auto=True, looked=0.0, new=None, skip=""), phase="", problem="")
    start(case, backup, counts=(0, 0), phase="", problem="", last=None, asked=None, done=0, total=0, unwritten=None)
    disk = patch.object(jobs.shutil, "disk_usage")
    disk.start().return_value.free = jobs.FREE_FLOOR + 2 * 10**12
    case.addCleanup(disk.stop)
    return root


def private(case, path, mode):
    """本人だけが読めるか。Windows では、保存先のフォルダの許可が中のファイルにも効くので、ここでは調べない。"""
    if not system.WINDOWS:
        case.assertEqual(path.stat().st_mode & 0o777, mode)


def serve(case):
    """本物の受付を空いているポートで動かし、その URL を返す。"""
    http = server.Server(("127.0.0.1", 0), server.Handler)
    url = f"http://127.0.0.1:{http.server_port}"
    start(case, server, ORIGIN=url)
    outer = server.Server(("127.0.0.1", 0), server.AwayHandler)
    start(case, remote, door=outer.server_port)
    threading.Thread(target=outer.serve_forever, daemon=True).start()
    case.addCleanup(outer.server_close)
    case.addCleanup(outer.shutdown)
    threading.Thread(target=http.serve_forever, daemon=True).start()
    case.addCleanup(http.server_close)
    case.addCleanup(http.shutdown)
    return url


def sign_in(page, url):
    page.goto(url + "/#" + server.entry)
    page.wait_for_selector("#availability.free")
