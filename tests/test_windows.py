"""Windows で動かすときの検査。どの OS でも実行できるものと、Windows だけで実行するものがある。"""

import ast
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from unittest.mock import patch

from . import support
import asr_engine
import server
import system

APP = support.ROOT / "app"


def names(path):
    """そのファイルが外に見せる名前。"""
    found = set()
    for node in ast.parse(path.read_text(encoding="utf-8")).body:
        if isinstance(node, (ast.FunctionDef, ast.ClassDef)):
            found.add(node.name)
        if isinstance(node, ast.ImportFrom):
            found |= {a.name for a in node.names}
        for target in getattr(node, "targets", []):
            found |= {n.id for n in ast.walk(target) if isinstance(n, ast.Name)}
    return found


class Opening(unittest.TestCase):
    """アイコンを押しても何も起きない、を防ぐ。"""

    def test_folders_do_not_ask_for_0o700(self):
        """Windows で 0o700 のフォルダを管理者として作ると、ふだんの権限では開けない。"""
        for path in APP.glob("*.py"):
            self.assertNotIn("mode=0o700", path.read_text(encoding="utf-8"), path)

    @unittest.skipUnless(system.WINDOWS, "Windows の権限")
    def test_private_folder_takes_the_rights_of_its_parent(self):
        """指定なしで作ったフォルダと同じ権限になる。"""
        with tempfile.TemporaryDirectory() as tmp:
            shown = []
            for name, mode in (("a", {}), ("b", dict(mode=system.PRIVATE))):
                folder = Path(tmp) / name
                folder.mkdir(**mode)
                said = subprocess.run(["icacls", str(folder)], capture_output=True, text=True, errors="replace").stdout
                shown.append([line.replace(str(folder), "").strip() for line in said.splitlines() if ":(" in line])
            self.assertTrue(shown[0])
            self.assertEqual(shown[0], shown[1])

    def test_parts_do_not_run_in_a_windowless_python(self):
        """pythonw で部品を動かすと、出力が捨てられ、その先の ffmpeg などが黒い窓を出す。"""
        self.assertNotIn("pythonw", Path(system.PYTHON[0]).name)
        if system.WINDOWS:
            self.assertEqual(Path(system.console(r"C:\a\pythonw.exe")).name, "python.exe")

    def test_reason_is_shown_when_it_cannot_open(self):
        """窓を出さずに動くので、開けない理由は小窓に出す。"""
        code = (
            "import runpy, sys; sys.path.insert(0, 'app'); import system, config; "
            "system.tell = lambda text: print('TOLD', text); "
            "system.hold = lambda file: (_ for _ in ()).throw(PermissionError('no')); "
            "sys.argv = ['server.py', '--background']; runpy.run_path('app/server.py', run_name='__main__')"
        )
        with tempfile.TemporaryDirectory() as home:
            done = subprocess.run(
                [sys.executable, "-X", "utf8", "-B", "-c", code], cwd=support.ROOT, capture_output=True, encoding="utf-8",
                env={**os.environ, "HERESCRIBE_HOME": home},
            )
        self.assertEqual(done.returncode, 1, done.stderr)
        self.assertIn("TOLD PermissionError: no", done.stdout)


class Parts(unittest.TestCase):
    def test_both_systems_offer_the_same_names(self):
        for kind in ("system", "engines", "ollama"):
            mac, windows = (names(APP / f"{kind}_{os}.py") for os in ("mac", "windows"))
            used = set()
            for path in APP.glob("*.py"):
                if path.stem.endswith(("_mac", "_windows")):
                    continue
                for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
                    if isinstance(node, ast.Attribute) and getattr(node.value, "id", "") == kind:
                        used.add(node.attr)
                    if isinstance(node, ast.ImportFrom) and node.module in (kind, f"{kind}_mac", f"{kind}_windows"):
                        used |= {a.name for a in node.names if a.name != "*"}
            here = names(APP / f"{kind}.py")
            only_there = {"SYSTEM", "POWERSHELL", "set_user_variable"}  # Windows の分かれ道の中だけで使う
            self.assertEqual(used - mac - here - only_there, set(), kind)
            self.assertEqual(used - windows - here, set(), kind)

    def test_qwen_listens_window_by_window(self):
        """仕切りが無いと、断片の端にある、途中で切れた文が抜ける。"""
        import engines_windows
        import torch

        hidden, ends = torch.zeros(5, 2), torch.tensor([0, 3, 5])
        args, kwargs = engines_windows.keep_windows(None, (hidden, ends), {})
        self.assertIs(args[0], hidden)
        block = [[1, 1, 1, 0, 0]] * 3 + [[0, 0, 0, 1, 1]] * 2
        self.assertEqual(kwargs["attention_mask"][0, 0].int().tolist(), block)

    @unittest.skipUnless(sys.platform == "darwin", "Mac だけ")
    def test_a_busy_disk_keeps_its_id(self):
        """ディスクが読み書きで混んでいて diskutil が答えなくても、一度見分けた機器は見失わない。"""
        import system_mac

        name = system_mac.volume_uuid("/")
        self.assertRegex(name, r"^[0-9A-F]{8}(-[0-9A-F]{4}){3}-[0-9A-F]{12}$")
        self.assertEqual(system_mac.volume_uuid("/ありません"), "")
        with patch.dict(system_mac.external, clear=True):
            with patch.object(system_mac, "volume", side_effect=OSError):
                self.assertEqual(system_mac.volume_id("/"), "")  # まだ外付けか分からない
            with patch.object(system_mac, "volume", return_value=dict(Internal=False, VolumeUUID=name)):
                self.assertEqual(system_mac.volume_id("/"), name)
            with patch.object(system_mac, "volume", side_effect=OSError):
                self.assertEqual(system_mac.volume_id("/"), name)
                with patch.object(system_mac, "volume_uuid", return_value="別の機器"):
                    self.assertEqual(system_mac.volume_id("/"), "")

    @unittest.skipIf(system.WINDOWS, "Mac だけ")
    def test_mac_lists_mounted_volumes(self):
        import system_mac

        with tempfile.TemporaryDirectory() as tmp:
            Path(tmp, "IC RECORDER").mkdir()
            Path(tmp, "link").symlink_to(tmp)
            with patch.object(system_mac, "VOLUMES", Path(tmp)), patch.object(system_mac.os.path, "ismount", lambda p: True):
                self.assertEqual({p.name for p in system.volumes()}, {"IC RECORDER"})

    def test_batch_failure_is_retried_one_by_one(self):
        def run(wavs):
            if len(wavs) > 1 or wavs == ["bad"]:
                raise RuntimeError
            return [f" {wavs[0]} "]

        with patch.object(asr_engine.traceback, "print_exc"):
            self.assertEqual(asr_engine.recognize(run, ["a", "bad", "c"]), (["a", "", "c"], ["bad"]))


@unittest.skipUnless(support.sync_playwright, "Playwright と Chrome が必要")
class Words(unittest.TestCase):
    def test_screen_never_says_mac(self):
        support.isolate(self)
        support.start(self, system, WINDOWS=True)
        url = support.serve(self)
        tool = support.sync_playwright().start()
        self.addCleanup(tool.stop)
        browser = tool.chromium.launch(channel="chrome")
        self.addCleanup(browser.close)
        for language in ("ja-JP", "en-US"):
            page = browser.new_context(locale=language).new_page()
            support.sign_in(page, url)
            left = page.evaluate(
                """()=>{
                  const shown=[...[...document.body.querySelectorAll('*')].filter(x=>!x.children.length&&x.tagName!=='SCRIPT').map(x=>x.textContent),...[...document.querySelectorAll('[title],[aria-label],[placeholder]')]
                    .flatMap(x=>['title','aria-label','placeholder'].map(n=>x.getAttribute(n)||''))];
                  const said=[...Object.keys(EN).map(t),...Object.keys(SERVER).map(say)];
                  return [...shown,...said].filter(x=>/\\bMac\\b|start\\.command|install\\.sh/.test(x)).map(x=>x.slice(0,200));
                }"""
            )
            self.assertEqual(left, [], language)


@unittest.skipUnless(system.WINDOWS, "Windows だけ")
class Windows(unittest.TestCase):
    def test_swap_waits_for_a_reader(self):
        with tempfile.TemporaryDirectory() as tmp:
            old, new = Path(tmp, "old"), Path(tmp, "new")
            old.write_text("1")
            new.write_text("2")
            reader = old.open()
            threading.Timer(0.5, reader.close).start()
            system.swap(new, old)
            self.assertEqual(old.read_text(), "2")

    def test_children_end_with_us(self):
        """HereScribeが急に落ちても、処理だけが残らない。"""
        code = (
            "import subprocess,sys,os;sys.path.insert(0,sys.argv[1]);import system;system.prepare();"
            "p=subprocess.Popen([sys.executable,'-c','import time;time.sleep(60)'],**system.APART);"
            "print(p.pid,flush=True);os._exit(1)"
        )
        out = subprocess.run([sys.executable, "-c", code, str(APP)], capture_output=True, text=True).stdout
        time.sleep(0.5)
        listed = subprocess.run(["tasklist", "/FI", f"PID eq {out.strip()}"], capture_output=True).stdout
        self.assertNotIn(out.strip().encode(), listed)

    def test_terminate_stops_the_whole_family(self):
        code = "import subprocess,sys,time;p=subprocess.Popen([sys.executable,'-c','import time;time.sleep(60)']);print(p.pid,flush=True);time.sleep(60)"
        parent = system.popen_awake([sys.executable, "-c", code], stdout=subprocess.PIPE, text=True)
        child = parent.stdout.readline().strip()
        system.terminate(parent)
        parent.stdout.close()
        time.sleep(0.5)
        listed = subprocess.run(["tasklist", "/FI", f"PID eq {child}"], capture_output=True).stdout
        self.assertNotIn(child.encode(), listed)

    def test_reads_this_pc(self):
        self.assertGreater(system.ram(), system.free_memory())
        self.assertGreater(system.free_memory(), 0)
        self.assertGreaterEqual(system.free_cores(), 0)
        if shutil.which("nvidia-smi"):
            self.assertGreater(system.ai_memory(), 7 * 10**9)
            self.assertTrue(system.chip())
        self.assertIsInstance(system.volumes(), set)

    def test_only_one_runs(self):
        with tempfile.TemporaryDirectory() as tmp, Path(tmp, "lock").open("a") as one, Path(tmp, "lock").open("a") as two:
            self.assertTrue(system.hold(one))
            self.assertFalse(system.hold(two))


if __name__ == "__main__":
    unittest.main()
