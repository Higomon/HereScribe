"""アンインストール。偽のホームの中だけで動かし、本物の設定、アプリ、ゴミ箱には触れない。"""

import json
import os
from pathlib import Path
import re
import subprocess
import tempfile
import unittest

from . import support
import mail
import system

SCRIPT = support.ROOT / "scripts/uninstall.sh"
SETTINGS = ("config.toml", "dictionary.json", "audio.json", "mail.json", "remote.json")


@unittest.skipIf(system.WINDOWS, "Mac だけ")
class Uninstall(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.user = Path(tmp.name).resolve() / "利用者 A"
        self.home = self.user / "Library/Application Support/HereScribe"
        self.audio = self.user / "Downloads/HereScribe/2_処理済"
        self.calls = self.user / "calls"
        shims = self.user / "shims"
        shims.mkdir(parents=True)
        for name in ("launchctl", "security", "pkill"):
            self.shim(shims / name, f'echo "{name} $*" >> "{self.calls}"\nexit 1')
        # 本物のゴミ箱の代わり
        self.trash = self.user / "ゴミ箱"
        self.trash.mkdir()
        self.shim(shims / "osascript", f'for last; do :; done\nmv "$last" "{self.trash}/"')
        self.path = f"{shims}:/usr/bin:/bin:/usr/sbin:/sbin"
        for name in ("program/app/server.py", "venv/compiled", "python/x", "bin/uv", "models/ready", "server.log", "update.json",
                     "jobs/" + "a" * 32 + "/meta.json", "jobs/" + "b" * 32 + "/meta.json", *SETTINGS):
            self.write(self.home / name)
        self.write(self.home / "audio.json", json.dumps(dict(folder=str(self.audio))))
        self.write(self.home / "mail.json", json.dumps(dict(account="a@example.com")))
        self.write(self.home / "config.toml", "port = 18750\n")
        for place in (self.audio, self.audio.with_name("1_未処理")):
            self.write(place / "録音.m4a")
        self.write(self.user / "Downloads/大事な書類.pdf")
        self.agent = self.user / "Library/LaunchAgents/herescribe.login.plist"
        self.write(self.agent)
        self.write(self.agent.with_name("com.example.other.plist"))
        self.app = self.user / "Applications/HereScribe.app"
        self.write(self.app / "Contents/Info.plist")
        self.icon = self.user / "Desktop/HereScribe"
        self.icon.parent.mkdir()
        self.icon.symlink_to(self.app)
        self.root = self.user / "root"
        self.engine = Path(f"{self.root}/Applications/Ollama.app")
        self.write(self.engine / "x")
        self.write(self.user / ".ollama/models/manifests/registry.ollama.ai/library/gemma4/12b")

    def shim(self, path, text):
        path.write_text("#!/bin/sh\n" + text + "\n")
        path.chmod(0o755)

    def write(self, path, text="x"):
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")

    def run_it(self, *options, **env):
        env = dict(HOME=str(self.user), UNINSTALL_PATH=self.path, UNINSTALL_ROOT=str(self.root), LANG="ja_JP.UTF-8", **env)
        return subprocess.run(["/bin/bash", str(SCRIPT), *options], env=env, capture_output=True, text=True)

    def facts(self, **env):
        return dict(line.split("=", 1) for line in self.run_it("--show", **env).stdout.splitlines())

    def left(self):
        return {p.name for p in self.home.iterdir()} if self.home.is_dir() else set()

    def test_show_changes_nothing(self):
        before = sorted(self.user.rglob("*"))
        shown = self.facts()
        self.assertEqual((shown["installed"], shown["notes"], shown["audio"]), ("yes", "2", str(self.audio)))
        self.assertEqual(shown["ollama_models"], "gemma4:12b")
        self.assertEqual([p for p in sorted(self.user.rglob("*")) if p != self.calls], before)

    def test_notes_audio_settings_and_ollama_stay_by_default(self):
        done = self.run_it("--remove")
        self.assertEqual((done.returncode, done.stdout), (0, ""), done.stderr)
        self.assertEqual(self.left(), {"jobs", *SETTINGS})
        self.assertEqual(len(list((self.home / "jobs").iterdir())), 2)
        self.assertTrue((self.audio / "録音.m4a").is_file())
        self.assertTrue(self.engine.is_dir() and (self.user / ".ollama/models").is_dir())
        self.assertFalse(self.app.exists() or self.icon.is_symlink() or self.agent.exists())
        self.assertTrue(self.agent.with_name("com.example.other.plist").is_file())
        self.assertEqual(list(self.trash.iterdir()), [])
        self.assertIn(f"delete-generic-password -s {mail.SECRET} -a a@example.com", self.calls.read_text())
        self.assertEqual(self.facts()["notes"], "2")  # もう一度動かしても壊れない
        self.assertEqual(self.run_it("--remove").returncode, 0)
        self.assertEqual(self.left(), {"jobs", *SETTINGS})

    def test_notes_and_audio_go_to_the_trash(self):
        done = self.run_it("--remove", "--notes")
        self.assertEqual((done.returncode, done.stdout), (0, ""), done.stderr)
        self.assertFalse(self.home.exists() or self.audio.parent.exists())
        self.assertEqual({p.name for p in self.trash.iterdir()}, {"jobs", "1_未処理", "2_処理済"})
        self.assertTrue((self.user / "Downloads/大事な書類.pdf").is_file())
        self.assertTrue(self.engine.is_dir())

    def test_other_files_beside_the_audio_stay(self):
        self.write(self.audio.parent / "自分のメモ.txt")
        self.write(self.home / "自分の控え.txt")
        self.assertEqual(self.run_it("--remove", "--notes").returncode, 0)
        self.assertEqual([p.name for p in self.audio.parent.iterdir()], ["自分のメモ.txt"])
        self.assertEqual(self.left(), {"自分の控え.txt"})

    def test_an_unexpected_audio_folder_is_not_touched(self):
        self.write(self.user / "Documents/a.txt")
        self.write(self.home / "audio.json", json.dumps(dict(folder=str(self.user / "Documents"))))
        self.run_it("--remove", "--notes")
        self.assertTrue((self.user / "Documents/a.txt").is_file())

    def test_nothing_is_erased_when_the_trash_fails(self):
        self.shim(self.user / "shims/osascript", "exit 1")
        done = self.run_it("--remove", "--notes")
        self.assertEqual(done.returncode, 1)
        self.assertIn(f"left={self.home / 'jobs'}", done.stdout)
        self.assertTrue((self.home / "jobs" / ("a" * 32) / "meta.json").is_file())
        self.assertTrue((self.home / "audio.json").is_file())  # 場所の控えも残す

    def test_ollama_only_when_chosen(self):
        self.assertEqual(self.run_it("--remove", "--ollama").returncode, 0)
        self.assertFalse(self.engine.exists() or (self.user / ".ollama").exists())
        self.assertTrue((self.home / "jobs").is_dir())

    def test_other_places_in_the_settings(self):
        disk = self.user / "外付け"
        for name in ("HereScribe-jobs/" + "c" * 32 + "/meta.json", "HereScribe-models/ready", "写真.jpg"):
            self.write(disk / name)
        self.write(self.home / "config.toml", f'data_dir = "{disk}"  # 外付け\nmodels_dir = \'{disk}\'\n')
        self.assertEqual(self.facts()["notes"], "1")
        self.assertEqual(self.run_it("--remove").returncode, 0)
        self.assertEqual({p.name for p in disk.iterdir()}, {"HereScribe-jobs", "写真.jpg"})

    def test_a_setting_it_cannot_read_is_reported(self):
        self.write(self.home / "config.toml", 'models_dir = """a\nb"""\n')
        done = self.run_it("--remove")
        self.assertEqual(done.returncode, 1)
        self.assertIn("models_dir", done.stdout)

    def test_refuses_a_folder_that_is_not_ours(self):
        self.write(self.user / "bin/tool")
        self.write(self.user / "別/bin/uv")
        for place in (str(self.user), str(self.user) + "/", "/", str(self.user / "Downloads"), str(self.user / "別")):
            self.assertEqual(self.run_it("--remove", "--notes", HERESCRIBE_HOME=place).returncode, 2, place)
        self.assertTrue((self.user / "bin/tool").is_file() and (self.user / "別/bin/uv").is_file())
        self.assertEqual(self.run_it("--remove", "--note").returncode, 2)

    def test_a_folder_with_the_same_name_on_the_desktop_stays(self):
        self.icon.unlink()
        self.write(self.icon / "a.txt")
        self.assertEqual(self.run_it("--remove").returncode, 0)
        self.assertTrue((self.icon / "a.txt").is_file())

    def test_the_running_app_is_stopped_first(self):
        fake = self.home / "venv/bin/python"
        fake.parent.mkdir()
        fake.symlink_to("/bin/bash")
        child = subprocess.Popen([str(fake), "-c", "while :; do sleep 0.2; done", "app/server.py"])
        self.addCleanup(child.wait)
        self.addCleanup(child.kill)
        self.assertEqual(self.run_it("--remove").returncode, 0)
        self.assertIsNotNone(child.wait(5))

    def test_every_file_the_app_makes_is_known(self):
        """新しいファイルを足したら、消すほうにも足す。"""
        for script in (SCRIPT, SCRIPT.with_suffix(".ps1")):
            self.known(script.read_text(encoding="utf-8-sig"))

    def known(self, script):
        for path in (support.ROOT / "app").glob("*.py"):
            for name in re.findall(r'config\.HOME / f?"([\w.-]+)"', path.read_text(encoding="utf-8")):
                self.assertRegex(script, r"[{,/ ']" + re.escape(name) + r"[},/\" ']", f"{path.name}: {name}")

    def test_window_compiles(self):
        with tempfile.TemporaryDirectory() as tmp:
            made = subprocess.run(["osacompile", "-o", tmp + "/a.scpt", str(support.ROOT / "tools/uninstaller.applescript")], capture_output=True)
            self.assertEqual(made.returncode, 0, made.stderr)


@unittest.skipUnless(system.WINDOWS, "Windows だけ")
class UninstallWindows(unittest.TestCase):
    """本物の登録、ショートカット、ごみ箱には触れない（UNINSTALL_TEST）。"""

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.user = Path(tmp.name).resolve() / "利用者 & 한글"
        self.home, self.bin, self.links = self.user / "HereScribe", self.user / "ごみ箱", self.user / "links"
        self.audio = self.user / "Downloads/HereScribe/2_処理済"
        for name in ("program/app/server.py", "venv/compiled", "python/x", "bin/uv.exe", "models/ready", "ollama/x", "server.log",
                     "jobs/" + "a" * 32 + "/meta.json", *SETTINGS):
            self.write(self.home / name)
        self.write(self.home / "audio.json", json.dumps(dict(folder=str(self.audio))))
        self.write(self.home / "config.toml", "port = 18750\n")
        for path in (self.audio / "録音.m4a", self.audio.with_name("1_未処理") / "a.m4a", self.links / "HereScribe.lnk", self.links / "ほか.lnk", self.user / "Downloads/書類.pdf"):
            self.write(path)
        self.bin.mkdir()

    write = Uninstall.write

    def run_it(self, *options, **env):
        env = dict(os.environ, HERESCRIBE_HOME=str(self.home), UNINSTALL_TEST="1", UNINSTALL_BIN=str(self.bin), UNINSTALL_LINKS=str(self.links)) | env
        script = support.ROOT / "scripts/uninstall.ps1"
        return subprocess.run([*system.POWERSHELL[:1], "-NoProfile", "-ExecutionPolicy", "Bypass", "-File", str(script), *options],
                              env=env, capture_output=True, encoding="utf-8", errors="replace")

    def left(self):
        return {p.name for p in self.home.iterdir()} if self.home.is_dir() else set()

    def test_show(self):
        shown = self.run_it("-Show")
        self.assertIn("notes=1", shown.stdout, shown.stderr)
        self.assertIn(f"audio={self.audio}", shown.stdout)
        self.assertIn("program", self.left())

    def test_notes_stay_by_default(self):
        (self.home / "program" / ("深い" * 40) / ("a" * 100)).mkdir(parents=True) if len(str(self.home)) < 60 else None
        kept = self.user / "つないだ先"
        self.write(kept / "大事.txt")
        subprocess.run(["cmd", "/c", "mklink", "/J", str(self.home / "cache"), str(kept)], capture_output=True, check=True)
        done = self.run_it("-Quiet")
        self.assertEqual((done.returncode, done.stdout.strip()), (0, ""), done.stderr)
        self.assertEqual(self.left(), {"jobs", *SETTINGS})
        self.assertTrue((kept / "大事.txt").is_file())
        self.assertTrue((self.audio / "録音.m4a").is_file())
        self.assertEqual([p.name for p in self.links.iterdir()], ["ほか.lnk"])

    def test_notes_go_to_the_bin(self):
        done = self.run_it("-Quiet", "-Notes")
        self.assertEqual((done.returncode, done.stdout.strip()), (0, ""), done.stderr)
        self.assertFalse(self.home.exists() or self.audio.parent.exists())
        self.assertEqual({p.name for p in self.bin.iterdir()}, {"jobs", "1_未処理", "2_処理済"})
        self.assertTrue((self.user / "Downloads/書類.pdf").is_file())

    def test_notes_stay_when_the_bin_fails(self):
        done = self.run_it("-Quiet", "-Notes", UNINSTALL_BIN="")
        self.assertEqual(done.returncode, 1)
        self.assertTrue((self.home / "jobs" / ("a" * 32) / "meta.json").is_file() and (self.home / "audio.json").is_file())

    def test_other_places_and_strangers(self):
        disk = self.user / "disk"
        for name in ("HereScribe-models/ready", "HereScribe-jobs/x", "写真.jpg"):
            self.write(disk / name)
        escaped = str(disk).replace("\\", "\\\\")
        self.write(self.home / "config.toml", f'data_dir = "{escaped}"\nmodels_dir = \'{disk}\'\n')
        self.assertEqual(self.run_it("-Quiet").returncode, 0)
        self.assertEqual({p.name for p in disk.iterdir()}, {"HereScribe-jobs", "写真.jpg"})
        self.write(self.user / "別/bin/uv.exe")
        for place in (os.environ["USERPROFILE"], "C:\\", str(self.user / "別")):
            self.assertEqual(self.run_it("-Quiet", "-Notes", HERESCRIBE_HOME=place).returncode, 2, place)
        self.assertTrue((self.user / "別/bin/uv.exe").is_file())


if __name__ == "__main__":
    unittest.main()
