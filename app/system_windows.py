"""Windows での処理。system.py から使う。"""

import contextlib
import ctypes
from ctypes import wintypes
import functools
import msvcrt
import os
from pathlib import Path
import signal
import socket
import re
import subprocess
import threading
import time
import winreg

# AppData の Local は、OneDrive に同期されない。ほかのアカウントから読めないように、install.ps1 が閉じる。
HOME = Path(os.environ.get("LOCALAPPDATA") or Path.home() / "AppData/Local") / "HereScribe"
INSTALLER = "install.ps1"
STARTER = "scripts/start.cmd"
SKIP = ("System Volume Information", "$RECYCLE.BIN")
STOP_SIGNALS = (signal.SIGBREAK, signal.SIGTERM)  # 窓を閉じたときは SIGBREAK が届く
SYSTEM = Path(os.environ.get("SystemRoot", r"C:\Windows")) / "System32"
CURL = str(SYSTEM / "curl.exe")
TAILSCALE = (str(Path(os.environ.get("ProgramFiles", r"C:\Program Files")) / "Tailscale/tailscale.exe"),)
# 子プロセスのために黒い窓を出さない。止めるときは taskkill で子孫ごと止める。
APART = dict(creationflags=subprocess.CREATE_NO_WINDOW)
OUTSIDE = subprocess.CREATE_BREAKAWAY_FROM_JOB  # HereScribeを終えても残すもの
POWERSHELL = [str(SYSTEM / "WindowsPowerShell/v1.0/powershell.exe"), "-NoProfile", "-NonInteractive"]

DENIED = "レコーダーを読めません。つなぎ直してください。"
LOST = "ダウンロードが途中で切れました。セキュリティソフトが Ollama の通信を止めていないか確かめて、もう一度選んでください。"
NO_OLLAMA = "Ollama を用意できませんでした。セキュリティソフトが通信を止めていないか確かめて、もう一度選んでください。"

kernel = ctypes.WinDLL("kernel32", use_last_error=True)
kernel.CreateJobObjectW.restype = wintypes.HANDLE
kernel.GetCurrentProcess.restype = wintypes.HANDLE
kernel.SetPriorityClass.argtypes = (wintypes.HANDLE, wintypes.DWORD)
kernel.AssignProcessToJobObject.argtypes = (wintypes.HANDLE, wintypes.HANDLE)
kernel.SetInformationJobObject.argtypes = (wintypes.HANDLE, ctypes.c_int, ctypes.c_void_p, wintypes.DWORD)


class Limits(ctypes.Structure):  # JOBOBJECT_EXTENDED_LIMIT_INFORMATION
    _fields_ = [
        ("times", ctypes.c_int64 * 2),
        ("flags", wintypes.DWORD),
        ("sizes", ctypes.c_size_t * 2),
        ("processes", wintypes.DWORD),
        ("affinity", ctypes.c_size_t),
        ("priority", wintypes.DWORD * 2),
        ("io", ctypes.c_uint64 * 6),
        ("memory", ctypes.c_size_t * 4),
    ]


# 0o700 は使わない。管理者として入れると、管理者しか読めないフォルダになる。本人だけに閉じるのは install.ps1 が行う。
PRIVATE = 0o777


def tell(text):
    """開けなかった理由を小窓で出す。窓を出さずに動くので、ほかに知らせる所がない。"""
    ctypes.windll.user32.MessageBoxW(None, words(text), "HereScribe", 0x10030)  # 注意の印、いちばん手前


def console(program):
    """自分の部品を動かす Python。窓のない pythonw では、部品の出力が捨てられ、その先のプログラムが黒い窓を出す。"""
    return str(Path(program).with_name("python.exe"))


def words(text):
    """利用者に見せる文。Mac を前提に書いてあるので、機械の呼び方だけを置き換える。画面では i18n.js が同じことをする。"""
    for old, new in (("この Mac ", "この PC "), ("this Mac", "this PC"), ("the Mac", "the host PC"), ("Mac ", "処理する PC ")):
        text = text.replace(old, new)
    return text


def prepare():
    """HereScribeが急に落ちても、始めた子プロセスだけが残らないようにする。"""
    limits = Limits(flags=0x2800)  # KILL_ON_JOB_CLOSE と BREAKAWAY_OK
    job = kernel.CreateJobObjectW(None, None)
    if not (
        job
        and kernel.SetInformationJobObject(job, 9, ctypes.byref(limits), ctypes.sizeof(limits))
        and kernel.AssignProcessToJobObject(job, kernel.GetCurrentProcess())
    ):
        raise OSError(ctypes.get_last_error(), "子プロセスの管理を始められません")
    # job は閉じない。このプロセスが終わると Windows が閉じ、残った子プロセスも終わる。


# --- ファイル ---


def publish(part, path):
    """Windows の rename は、同名のファイルがあれば失敗する。"""
    part.rename(path)


def swap(new, old):
    """書き終えたファイルに置き換える。ほかが読んでいる一瞬は断られるので、待ってやり直す。"""
    until = time.monotonic() + 5
    while True:
        try:
            return new.replace(old)
        except PermissionError:
            if time.monotonic() > until:
                raise
            time.sleep(0.02)


def hold(file):
    """二重に起動しないための印。ほかが持っていれば False。"""
    file.seek(0)
    try:
        msvcrt.locking(file.fileno(), msvcrt.LK_NBLCK, 1)
    except OSError:
        return False
    return True


def hang_up(connection):
    """ほかのスレッドが待っている接続を切り、待ちを解く。Windows では、閉じるところまでしないと待ちが解けない。"""
    with contextlib.suppress(OSError):
        connection.shutdown(socket.SHUT_RDWR)
    with contextlib.suppress(OSError):
        socket.close(connection.detach())


def alone():
    """この PC に、ほかの人のアカウントが無いか。サインインしたことのある人は、ProfileList に残る。"""
    people = 0
    with contextlib.suppress(OSError), winreg.OpenKey(
        winreg.HKEY_LOCAL_MACHINE, r"SOFTWARE\Microsoft\Windows NT\CurrentVersion\ProfileList"
    ) as key:
        names = [winreg.EnumKey(key, i) for i in range(winreg.QueryInfoKey(key)[0])]
        people = sum(n.startswith(("S-1-5-21-", "S-1-12-1-")) for n in names)
    return people == 1


def exclude_from_backup(folder):
    """AppData は、ファイル履歴の対象に入らない。"""


# --- 機械の力と空き ---


class Memory(ctypes.Structure):  # MEMORYSTATUSEX
    _fields_ = [("length", wintypes.DWORD), ("load", wintypes.DWORD)] + [
        (name, ctypes.c_uint64) for name in ("total", "free", "a", "b", "c", "d", "e")
    ]


def memory_status():
    status = Memory()
    status.length = ctypes.sizeof(status)
    kernel.GlobalMemoryStatusEx(ctypes.byref(status))
    return status


def ram():
    return memory_status().total


def free_memory():
    return memory_status().free


def step_back():
    """このプロセスと、ここから動かすものを、ほかの処理より後回しにする。"""
    kernel.SetPriorityClass(kernel.GetCurrentProcess(), subprocess.BELOW_NORMAL_PRIORITY_CLASS)


def free_cores():
    """0.2 秒だけ見て、空いているコアの数を返す。"""

    def times():
        rows = [ctypes.c_uint64() for _ in range(3)]
        kernel.GetSystemTimes(*map(ctypes.byref, rows))
        idle, core, user = (r.value for r in rows)
        return idle, core + user  # core には idle も入っている

    idle, total = times()
    time.sleep(0.2)
    idle_later, total_later = times()
    return os.cpu_count() * (idle_later - idle) / max(1, total_later - total)


@functools.cache
def gpu():
    """（名前, メモリのバイト数）。いちばん大きい NVIDIA の GPU。なければ ("", 0)。"""
    try:
        out = subprocess.check_output(
            [str(SYSTEM / "nvidia-smi.exe"), "--query-gpu=memory.total,name", "--format=csv,noheader,nounits"],
            text=True,
            timeout=20,
            **APART,
        )
        size, name = max((int(n), name.strip()) for n, name in (r.split(",", 1) for r in out.splitlines() if r))
        return name, size * 2**20
    except (OSError, ValueError, subprocess.SubprocessError):
        return "", 0


def ai_memory():
    """AI のモデルを載せるメモリ。Windows では GPU のメモリで決まる。"""
    return gpu()[1]


def chip():
    return gpu()[0]


# --- プロセス ---


def awake_while(pid):
    """このプロセスが動いている間、PC を自動で眠らせない。"""
    return Awake(pid)


class Awake(threading.Thread):
    """スリープを止める指示は、出したスレッドが動いている間だけ効く。"""

    def __init__(self, pid):
        super().__init__(daemon=True)
        kernel.OpenProcess.restype = wintypes.HANDLE
        self.handle = kernel.OpenProcess(0x100000, False, pid)  # SYNCHRONIZE
        self.ended = threading.Event()
        self.start()

    def run(self):
        handle = wintypes.HANDLE(self.handle)
        kernel.SetThreadExecutionState(0x80000001)  # ES_CONTINUOUS | ES_SYSTEM_REQUIRED
        while self.handle and not self.ended.is_set() and kernel.WaitForSingleObject(handle, 500) == 0x102:
            pass
        kernel.SetThreadExecutionState(0x80000000)
        if self.handle:
            kernel.CloseHandle(handle)

    def terminate(self):
        self.ended.set()

    def wait(self):
        self.join()


def popen_awake(command, **options):
    """終わるまで PC を眠らせずに動かす。"""
    process = subprocess.Popen(command, **options, **APART)
    awake_while(process.pid)
    return process


def stop_with_us(child):
    """prepare() で済んでいるので、何もしない。"""
    return None


def terminate(process):
    if process.poll() is None:
        subprocess.run(
            [str(SYSTEM / "taskkill.exe"), "/T", "/F", "/PID", str(process.pid)], capture_output=True, **APART
        )
        with contextlib.suppress(subprocess.TimeoutExpired):
            process.wait(timeout=5)
        if process.poll() is None:
            process.kill()
            process.wait(timeout=3)


# --- 画面 ---


def show(target):
    """ファイルや URL を、いつものアプリで開く。"""
    # エクスプローラーに頼む。直接開くと、HereScribeを終えたときにブラウザもいっしょに終わる。
    with contextlib.suppress(OSError):
        subprocess.Popen([str(SYSTEM.parent / "explorer.exe"), str(target)], creationflags=OUTSIDE)


def edit(path):
    subprocess.Popen([str(SYSTEM / "notepad.exe"), str(path)], creationflags=OUTSIDE)


def detach(command):
    """このソフトが終わっても残るものを動かす。更新の入れ替えに使う。"""
    flags = OUTSIDE | subprocess.CREATE_NO_WINDOW
    subprocess.Popen(command, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, creationflags=flags)


def show_tailscale():
    show(Path(TAILSCALE[0]).with_name("tailscale-ipn.exe"))


def start_app(target):
    """HereScribeを始める。"""
    os.startfile(str(target))


PICK = """
[Console]::OutputEncoding = [Text.Encoding]::UTF8
Add-Type -AssemblyName System.Windows.Forms
$owner = New-Object Windows.Forms.Form -Property @{TopMost = $true; ShowInTaskbar = $false}
$box = New-Object Windows.Forms.FolderBrowserDialog
if ($box.ShowDialog($owner) -eq 'OK') { $box.SelectedPath }
"""
PICK_ZIP = PICK.replace("FolderBrowserDialog", "OpenFileDialog -Property @{Filter = 'zip|*.zip'}").replace("SelectedPath", "FileName")


def known_folder(name, usual):
    """決まったフォルダの場所。OneDrive や別のドライブに移っていることがあるので、Windows の記録を見る。"""
    with contextlib.suppress(OSError), winreg.OpenKey(
        winreg.HKEY_CURRENT_USER, r"Software\Microsoft\Windows\CurrentVersion\Explorer\User Shell Folders"
    ) as key:
        return Path(winreg.ExpandEnvironmentStrings(winreg.QueryValueEx(key, name)[0]))
    return Path.home() / usual


APPROVED = r"Software\Microsoft\Windows\CurrentVersion\Explorer\StartupApproved\StartupFolder"


def login_item(label):
    folder = known_folder("Startup", "AppData/Roaming/Microsoft/Windows/Start Menu/Programs/Startup")
    return folder / "HereScribe.lnk"


def starts_at_login(item, arguments):
    """登録があり、タスクマネージャーなどで止められていないか。止めると、先頭の値が奇数になる。"""
    with contextlib.suppress(OSError), winreg.OpenKey(winreg.HKEY_CURRENT_USER, APPROVED) as key:
        value = winreg.QueryValueEx(key, item.name)[0]
        if value and value[0] & 1:
            return False
    return item.is_file()


def allow_at_login(item):
    with contextlib.suppress(OSError), winreg.OpenKey(winreg.HKEY_CURRENT_USER, APPROVED, 0, winreg.KEY_SET_VALUE) as key:
        winreg.DeleteValue(key, item.name)


def desktop():
    return known_folder("Desktop", "Desktop")


AIRDROP = False


def airdropped(path):
    return False


def japanese():
    """Windows の表示が日本語か。"""
    return kernel.GetUserDefaultUILanguage() & 0x3FF == 0x11


def downloads():
    return known_folder("{374DE290-123F-4565-9164-39C4925E467B}", "Downloads")


def pick_folder():
    """フォルダ選択の画面を出す。取り消したときは空。"""
    return pick(PICK)


def pick_zip():
    """zip を選ぶ画面を出す。取り消したときは空。"""
    return pick(PICK_ZIP)


def pick(script):
    done = subprocess.run(
        [*POWERSHELL, "-STA", "-Command", script], capture_output=True, encoding="utf-8", timeout=600, **APART
    )
    return "" if done.returncode else done.stdout.strip()


# --- 外付けの機器 ---


FOLDERS = dict(
    Downloads="ダウンロード", Documents="ドキュメント", Desktop="デスクトップ", Music="ミュージック", Videos="ビデオ", Pictures="ピクチャ"
)


def place_names(path):
    """画面に出す場所。エクスプローラーと同じ名前にし、ホームまでの道のりは省く。"""
    path, home = Path(path), Path.home()
    if path.is_relative_to(home):
        first, *rest = path.relative_to(home).parts or (home.name,)
        return [FOLDERS.get(first, first), *rest]
    return [path.anchor.rstrip("\\") or path.anchor, *path.parts[1:]]


def volumes():
    """取り外せるドライブ。ボイスレコーダーや USB メモリがここに出る。"""
    drives = kernel.GetLogicalDrives()
    roots = [f"{chr(65 + i)}:\\" for i in range(26) if drives >> i & 1]
    return {Path(r) for r in roots if kernel.GetDriveTypeW(r) == 2 and os.path.isdir(r)}


def volume(mount):
    """（付けた名前, 番号）。番号は、書式を設定し直すまで変わらない。"""
    name, serial = ctypes.create_unicode_buffer(261), wintypes.DWORD()
    found = kernel.GetVolumeInformationW(str(mount), name, 261, ctypes.byref(serial), None, None, None, 0)
    return (name.value, serial.value) if found else ("", 0)


def outside(path):
    """Windows の入っていないドライブやネットワークの場所なら、その名前。つながっていなくても答える。"""
    drive = Path(path).drive
    if drive.upper() == Path.home().drive.upper():
        return ""
    name = volume(drive + "\\")[0]
    return f"{name} ({drive})" if name else drive


def volume_id(mount):
    serial = volume(mount)[1]
    return f"{serial:08X}" if serial else ""


def volume_stamp(mount):
    return volume(mount)


def root_of(path):
    root = ctypes.create_unicode_buffer(32768)
    if not kernel.GetVolumePathNameW(str(Path(path).resolve()), root, 32768):
        raise ctypes.WinError(ctypes.get_last_error())
    return root.value


def disk_id(path):
    """このフォルダがあるディスクの識別子。調べられなければ OSError。"""
    root = root_of(path)
    found = volume_id(root)
    if not found:
        raise OSError("ディスクを見分けられません")
    return found


def look_again():
    """disk_id は、いつも調べ直している。"""


def on_network(path):
    try:
        return kernel.GetDriveTypeW(root_of(path)) == 4
    except OSError:
        return False


def shared(path):
    """ほかの機械と共有しているフォルダか。"""
    try:
        return kernel.GetDriveTypeW(root_of(path)) in (0, 1, 4)  # 0 と 1 は、分からない・ない。安全な側に倒す
    except OSError:
        return True


def uptime():
    """眠っていた時間を含まない経過秒数。time.monotonic は、Windows では含む。"""
    ticks = ctypes.c_uint64()
    kernel.QueryUnbiasedInterruptTime(ctypes.byref(ticks))
    return ticks.value / 1e7


RESERVED = re.compile(r"con|prn|aux|nul|com[0-9¹²³]|lpt[0-9¹²³]", re.I)  # Windows がファイルの名前に使えない言葉


def fit(stem, folder, tail=""):
    """このフォルダに置けるように、ファイルの名前（拡張子を除く）を切る。tail は切らずに残す。

    場所と合わせて 260 文字までしか使えない PC が多い。拡張子と番号の分を残す。
    """
    size = lambda text: len(text.encode("utf-16-le")) // 2
    room = min(200, 259 - 20 - size(str(folder))) - size(tail)
    if room < (0 if tail else 8):
        raise OSError("フォルダが深すぎます")
    while size(stem) > room:
        stem = stem[:-1]
    stem += tail
    return "_" + stem if RESERVED.fullmatch(stem.partition(".")[0].strip()) else stem


def volume_name(mount):
    return volume(mount)[0] or str(mount)[:2]


def set_user_variable(name, value):
    """利用者の環境変数。次に起動するソフトから効く。"""
    with winreg.OpenKey(winreg.HKEY_CURRENT_USER, "Environment", 0, winreg.KEY_SET_VALUE) as key:
        winreg.SetValueEx(key, name, 0, winreg.REG_SZ, value)


def list_app(version, program):
    """「設定」の「インストールされているアプリ」に載せ、そこから消せるようにする。版も合わせるので、始めるたびに書く。"""
    script = program / "scripts/uninstall.ps1"
    if program.parent != HOME or not script.is_file():  # 試験や、開発用の場所から動かしたとき
        return
    command = f'"{POWERSHELL[0]}" -NoProfile -ExecutionPolicy Bypass -WindowStyle Hidden -File "{script}"'
    values = dict(
        DisplayName="HereScribe",
        DisplayVersion=version,
        DisplayIcon=str(HOME / "icon.ico"),
        Publisher="Higomon",
        URLInfoAbout="https://github.com/Higomon/HereScribe",
        InstallLocation=str(HOME),
        UninstallString=command,
        QuietUninstallString=command + " -Quiet",
    )
    with winreg.CreateKey(winreg.HKEY_CURRENT_USER, r"Software\Microsoft\Windows\CurrentVersion\Uninstall\HereScribe") as key:
        for name, value in values.items():
            winreg.SetValueEx(key, name, 0, winreg.REG_SZ, value)
        for name in ("NoModify", "NoRepair"):
            winreg.SetValueEx(key, name, 0, winreg.REG_DWORD, 1)


SAY = """
Add-Type -AssemblyName System.Speech
$voice = New-Object System.Speech.Synthesis.SpeechSynthesizer
$found = $voice.GetInstalledVoices() | Where-Object { $_.VoiceInfo.Culture.TwoLetterISOLanguageName -eq $env:SAY_LANGUAGE }
if (-not $found) { exit 1 }
$voice.SelectVoice(@($found)[0].VoiceInfo.Name)
$voice.SetOutputToWaveFile($env:SAY_FILE)
$voice.Speak($env:SAY_TEXT)
$voice.Dispose()
"""


def say(text, language, path):
    """読み上げた音声を作る。声がなければ False。"""
    env = dict(os.environ, SAY_TEXT=text, SAY_LANGUAGE=language, SAY_FILE=str(path))
    said = subprocess.run([*POWERSHELL, "-Command", SAY], env=env, capture_output=True, **APART)
    return not said.returncode and path.is_file() and path.stat().st_size > 10000


# --- パスワードの保管 ---

vault = ctypes.WinDLL("advapi32", use_last_error=True)


class Credential(ctypes.Structure):  # CREDENTIALW
    _fields_ = [
        ("flags", wintypes.DWORD),
        ("type", wintypes.DWORD),
        ("target", wintypes.LPWSTR),
        ("comment", wintypes.LPWSTR),
        ("written", wintypes.FILETIME),
        ("size", wintypes.DWORD),
        ("blob", ctypes.c_void_p),
        ("persist", wintypes.DWORD),
        ("count", wintypes.DWORD),
        ("attributes", ctypes.c_void_p),
        ("alias", wintypes.LPWSTR),
        ("user", wintypes.LPWSTR),
    ]


GENERIC, THIS_MACHINE = 1, 2
vault.CredWriteW.argtypes = (ctypes.POINTER(Credential), wintypes.DWORD)
vault.CredReadW.argtypes = (wintypes.LPCWSTR, wintypes.DWORD, wintypes.DWORD, ctypes.POINTER(ctypes.POINTER(Credential)))
vault.CredDeleteW.argtypes = (wintypes.LPCWSTR, wintypes.DWORD, wintypes.DWORD)
vault.CredFree.argtypes = (ctypes.c_void_p,)


def keep_secret(service, account, secret):
    """Windows の資格情報マネージャーに置く。"""
    raw = secret.encode("utf-16-le")
    data = ctypes.create_string_buffer(raw, len(raw))
    row = Credential(
        type=GENERIC,
        target=f"{service}:{account}",
        size=len(raw),
        blob=ctypes.cast(data, ctypes.c_void_p),
        persist=THIS_MACHINE,
        user=account,
    )
    vault.CredWriteW(ctypes.byref(row), 0)


def read_secret(service, account):
    found = ctypes.POINTER(Credential)()
    if not vault.CredReadW(f"{service}:{account}", GENERIC, 0, ctypes.byref(found)):
        return ""
    try:
        return ctypes.string_at(found.contents.blob, found.contents.size).decode("utf-16-le")
    finally:
        vault.CredFree(found)


def drop_secret(service, account):
    vault.CredDeleteW(f"{service}:{account}", GENERIC, 0)
