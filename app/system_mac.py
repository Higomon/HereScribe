"""macOS での処理。system.py から使う。"""

import contextlib
import ctypes
import errno
import fcntl
import functools
import os
from pathlib import Path
import plistlib
import pwd
import re
import signal
import socket
import struct
import subprocess
import threading
import time
import uuid

HOME = Path.home() / "Library/Application Support/HereScribe"
CURL = "/usr/bin/curl"
INSTALLER = "install.sh"
STARTER = "scripts/start.command"
SKIP = ()  # 録音を探すときに見ないフォルダ
STOP_SIGNALS = (signal.SIGHUP, signal.SIGTERM)
DENIED = (
    "macOS がレコーダーの読み取りを止めています。「システム設定」→「プライバシーとセキュリティ」→"
    "「ファイルとフォルダ」で、「HereScribe」に「リムーバブルボリューム」を許可してください。"
)
LOST = "ダウンロードが途中で切れました。もう一度選ぶと、続きから始めます。"
NO_OLLAMA = "Ollama を用意できませんでした。Mac に確認画面が出ていたら許可して、もう一度選んでください。"
VOLUMES = Path("/Volumes")
TAILSCALE = (
    "/Applications/Tailscale.app/Contents/MacOS/Tailscale",
    str(Path.home() / "Applications/Tailscale.app/Contents/MacOS/Tailscale"),
    "/opt/homebrew/bin/tailscale",
    "/usr/local/bin/tailscale",
)
# 子プロセスを、その子孫ごと止められるように分けて動かす。
APART = dict(start_new_session=True)


PRIVATE = 0o700  # 本人だけが使うフォルダの権限


def tell(text):
    """開けなかった理由を小窓で出す。窓を出さずに動くので、ほかに知らせる所がない。"""
    lines = ("on run a", 'display alert "HereScribeを開けません" message (item 1 of a)', "end run")
    subprocess.run(["/usr/bin/osascript", *(x for line in lines for x in ("-e", line)), text], capture_output=True)


def console(program):
    """自分の部品を動かす Python。"""
    return program


def words(text):
    """利用者に見せる文。Mac を前提に書いてあるので、そのまま使う。"""
    return text


def prepare():
    """受付を始める前の用意。Mac では要らない。"""


# --- ファイル ---


def publish(part, path):
    """同名のファイルが先にできていれば置き換えない。"""
    lib = ctypes.CDLL(None, use_errno=True)
    if not hasattr(lib, "renamex_np"):
        return os.link(part, path)
    if lib.renamex_np(os.fsencode(part), os.fsencode(path), 4):  # RENAME_EXCL
        error = ctypes.get_errno()
        if error not in (errno.ENOTSUP, errno.EINVAL) or os.path.lexists(path):
            raise OSError(error, os.strerror(error))
        os.rename(part, path)  # exFAT などは、上書きしない改名を持たない


def swap(new, old):
    """書き終えたファイルに置き換える。"""
    new.replace(old)


def hold(file):
    """二重に起動しないための印。ほかが持っていれば False。"""
    try:
        fcntl.flock(file, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except BlockingIOError:
        return False
    return True


def hang_up(connection):
    """ほかのスレッドが待っている接続を切り、待ちを解く。"""
    with contextlib.suppress(OSError):
        connection.shutdown(socket.SHUT_RDWR)


def alone():
    """この Mac に、ほかの人のアカウントが無いか。"""
    return not [u for u in pwd.getpwall() if u.pw_uid != os.getuid() and (500 <= u.pw_uid < 2**31 or u.pw_name == "Guest")]


def exclude_from_backup(folder):
    subprocess.run(
        ["/usr/bin/tmutil", "addexclusion", str(folder)],
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )


# --- 機械の力と空き ---


def ram():
    return os.sysconf("SC_PAGE_SIZE") * os.sysconf("SC_PHYS_PAGES")


def ai_memory():
    """AI のモデルを載せるメモリ。Mac では CPU と GPU が同じメモリを使う。"""
    return ram()


def free_cores():
    return os.cpu_count() - os.getloadavg()[0]


def step_back():
    """このプロセスと、ここから動かすものを、ほかの処理より後回しにする。"""
    os.nice(10)


def free_memory():
    """すぐに使えるメモリ（バイト）。分からなければ 0。"""
    try:
        out = subprocess.check_output(["/usr/bin/vm_stat"], text=True, timeout=5)
        page = int(re.search(r"page size of (\d+)", out)[1])
        pages = dict(re.findall(r"^Pages ([\w ]+):\s+(\d+)", out, re.M))
        return page * sum(int(pages[k]) for k in ("free", "inactive", "speculative"))
    except (OSError, subprocess.SubprocessError, TypeError, KeyError):
        return 0


@functools.cache
def chip():
    done = subprocess.run(["/usr/sbin/sysctl", "-n", "machdep.cpu.brand_string"], capture_output=True, text=True)
    return done.stdout.strip()


# --- プロセス ---


def popen_awake(command, **options):
    """終わるまで Mac を眠らせずに動かす。"""
    return subprocess.Popen(["/usr/bin/caffeinate", "-i", *command], **options, **APART)


def awake_while(pid):
    """このプロセスが動いている間、Mac を自動で眠らせない。"""
    return subprocess.Popen(["/usr/bin/caffeinate", "-i", "-w", str(pid)])


def stop_with_us(child):
    """HereScribeが急に落ちても、この子プロセスだけが残らないようにする。"""
    return subprocess.Popen(
        ["/bin/sh", "-c", 'cat >/dev/null; kill "$1"', "sh", str(child.pid)],
        stdin=subprocess.PIPE,
        **APART,
    )


def terminate(process):
    if process.poll() is None:
        with contextlib.suppress(ProcessLookupError):
            os.killpg(process.pid, signal.SIGTERM)
        with contextlib.suppress(subprocess.TimeoutExpired):
            process.wait(timeout=1)
        with contextlib.suppress(ProcessLookupError):
            os.killpg(process.pid, signal.SIGKILL)
        process.wait(timeout=3)


# --- 画面 ---


def show(target):
    """ファイルや URL を、いつものアプリで開く。"""
    subprocess.run(["/usr/bin/open", str(target)], check=False)


def edit(path):
    subprocess.run(["/usr/bin/open", "-t", str(path)], check=False)


def detach(command):
    """このソフトが終わっても残るものを動かす。更新の入れ替えに使う。"""
    subprocess.Popen(command, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, start_new_session=True)


def show_tailscale():
    subprocess.run(["/usr/bin/open", "-a", "Tailscale"], check=False)


def start_app(target):
    """HereScribeを始める。"""
    subprocess.run(["/usr/bin/open", str(target)], check=True)


def login_item(label):
    return Path.home() / "Library/LaunchAgents" / f"{label}.plist"


def starts_at_login(item, arguments):
    """この置き場所のものが登録されているか。"""
    try:
        return plistlib.loads(item.read_bytes()).get("ProgramArguments") == arguments
    except (OSError, ValueError, AttributeError, plistlib.InvalidFileException):
        return False


def allow_at_login(item):
    """止められた自動起動を戻す。Mac では、システム設定で利用者が戻す。"""


def desktop():
    return Path.home() / "Desktop"


@functools.cache
def japanese():
    """この Mac の表示が日本語か。読めないときは、英語として扱う。"""
    try:
        done = subprocess.run(["/usr/bin/defaults", "read", "-g", "AppleLanguages"], capture_output=True, text=True, timeout=5)
    except (OSError, subprocess.SubprocessError):
        return False
    return done.stdout.strip("( \n\"").startswith("ja")


def downloads():
    return Path.home() / "Downloads"


AIRDROP = True


def airdropped(path):
    """AirDrop で届いたファイルか。macOS が付ける印（どのソフトが受け取ったか）で見分ける。"""
    mark = ctypes.create_string_buffer(1024)
    size = ctypes.CDLL(None).getxattr(os.fsencode(path), b"com.apple.quarantine", mark, len(mark), 0, 0)
    fields = mark.raw[: max(size, 0)].split(b";")
    return len(fields) > 2 and fields[2] == b"sharingd"


def pick_folder():
    """フォルダ選択の画面を出す。取り消したときは空。"""
    done = subprocess.run(
        ["/usr/bin/osascript", "-e", "activate", "-e", "POSIX path of (choose folder)"],
        capture_output=True,
        text=True,
        timeout=600,
    )
    return "" if done.returncode else done.stdout.strip()


def pick_zip():
    """zip を選ぶ画面を出す。取り消したときは空。"""
    done = subprocess.run(
        ["/usr/bin/osascript", "-e", "activate", "-e", 'POSIX path of (choose file of type {"public.zip-archive"})'],
        capture_output=True,
        text=True,
        timeout=600,
    )
    return "" if done.returncode else done.stdout.strip()


# --- 外付けの機器 ---


FOLDERS = dict(
    Downloads="ダウンロード", Documents="書類", Desktop="デスクトップ", Music="ミュージック", Movies="ムービー", Pictures="ピクチャ"
)


def place_names(path):
    """画面に出す場所。Finder と同じ名前にし、ホームや /Volumes までの道のりは省く。"""
    path, home = Path(path), Path.home()
    if path.is_relative_to(home):
        first, *rest = path.relative_to(home).parts or (home.name,)
        return [FOLDERS.get(first, first), *rest]
    return list(path.relative_to(VOLUMES).parts if path.is_relative_to(VOLUMES) else path.parts[1:]) or [str(path)]


def outside(path):
    """外付けのディスクやネットワークの場所なら、その名前。起動ディスクなら空。つながっていなくても答える。"""
    path = Path(path)
    return path.relative_to(VOLUMES).parts[0] if path.is_relative_to(VOLUMES) and path != VOLUMES else ""


def volumes():
    return {p for p in VOLUMES.iterdir() if not p.is_symlink() and os.path.ismount(p)}


def volume(mount):
    """diskutil の答え。ネットワークの場所などは空。答えがないときは OSError。"""
    try:
        done = subprocess.run(["/usr/sbin/diskutil", "info", "-plist", str(mount)], capture_output=True, timeout=5)
    except subprocess.SubprocessError as exc:
        raise OSError("diskutil") from exc
    try:
        info = plistlib.loads(done.stdout)
    except (plistlib.InvalidFileException, ValueError):
        return {}
    return {} if info.get("Error") else info


def volume_uuid(mount):
    """diskutil と同じ識別子を、すぐに読む。ディスクが読み書きで混んでいると、diskutil は何十秒も答えない。なければ空。"""
    want = struct.pack("=2H5I", 5, 0, 0, 0x80000000 | 0x00040000, 0, 0, 0)  # ATTR_VOL_INFO | ATTR_VOL_UUID
    found = ctypes.create_string_buffer(64)
    libc = ctypes.CDLL(None)
    libc.getattrlist.argtypes = [ctypes.c_char_p, ctypes.c_char_p, ctypes.c_char_p, ctypes.c_size_t, ctypes.c_ulong]
    if libc.getattrlist(os.fsencode(mount), want, found, len(found), 0) or struct.unpack_from("=I", found)[0] != 20:
        return ""
    value = found.raw[4:20]
    return str(uuid.UUID(bytes=value)).upper() if any(value) else ""


external = {}  # (場所, 識別子, 印) → 外付けか。つないでいる間は変わらないので、diskutil には 1 回だけ聞く


def volume_id(mount):
    """外付けのボリュームの識別子。内蔵のディスクやネットワークの場所は空。"""
    try:
        name = volume_uuid(mount)
        key = (str(mount), name, volume_stamp(mount))
        if name and key in external:
            return name if external[key] else ""
        info = volume(mount)
    except OSError:
        return ""
    outside, known = not info.get("Internal", True), str(info.get("VolumeUUID") or "")
    if name and name == known:
        external[key] = outside
    return known if outside else ""


def volume_stamp(mount):
    """差し替えに気づくための、すぐ読める印。変わったら volume_id で調べ直す。"""
    info, size = os.stat(mount), os.statvfs(mount)
    return info.st_dev, info.st_ino, info.st_birthtime, size.f_blocks


def share(mount):
    """ネットワークの場所の、つなぎ先。ディスクなのに識別子がなければ空。"""
    try:
        listing = subprocess.run(["/sbin/mount"], capture_output=True, text=True, timeout=5).stdout
    except (OSError, subprocess.SubprocessError):
        return ""
    for line in listing.splitlines():
        source, _, rest = line.partition(" on ")
        if rest.rpartition(" (")[0] == str(mount) and not source.startswith("/dev/"):
            return f"share:{source}"
    return ""


asking = threading.Lock()
disks = {}  # 場所 → (印, 調べた時刻, 識別子)。diskutil は遅いので、少しの間は前の答えを使う


def disk_id(path):
    """このフォルダがあるディスクの識別子。起動ディスクは空。調べられなければ OSError。"""
    mount = Path(path).resolve()
    while not os.path.ismount(mount):
        mount = mount.parent
    if VOLUMES not in mount.parents:
        return ""
    stamp, now = volume_stamp(mount), time.monotonic()
    known = disks.get(mount)
    if not known or known[0] != stamp or now - known[1] > 5:
        with asking:
            known = disks.get(mount)
            if not known or known[0] != stamp or known[1] < now - 5:
                name = ""  # 答えがないときも、少しの間は聞き直さない
                with contextlib.suppress(OSError):
                    name = volume_uuid(mount) or str(volume(mount).get("VolumeUUID") or share(mount))
                known = disks[mount] = (stamp, time.monotonic(), name)
    if not known[2]:
        raise OSError("ディスクを見分けられません")
    return known[2]


def look_again():
    """次の disk_id は、必ず調べ直す。同じ大きさの媒体に差し替わると、印だけでは分からない。"""
    disks.clear()


def on_network(path):
    return False


def shared(path):
    """ほかの機械と共有しているフォルダか。"""
    mount = Path(path).resolve()
    while not os.path.ismount(mount):
        mount = mount.parent
    try:
        listing = subprocess.run(["/sbin/mount"], capture_output=True, text=True, timeout=5).stdout
    except (OSError, subprocess.SubprocessError):
        return True  # 分からなければ、安全な側に
    kinds = [rest.rpartition(" (")[2] for rest in listing.splitlines() if rest.partition(" on ")[2].rpartition(" (")[0] == str(mount)]
    return any(re.match(r"(smbfs|nfs|afpfs|webdav|ftp|cifs|macfuse|osxfuse|fuse)", kind) for kind in kinds)


def uptime():
    """眠っていた時間を含まない経過秒数。"""
    return time.monotonic()


def fit(stem, folder, tail=""):
    """このフォルダに置けるように、ファイルの名前（拡張子を除く）を切る。tail は切らずに残す。"""
    return stem[: 200 - len(tail)] + tail


def volume_name(mount):
    return mount.name


def say(text, language, path):
    """読み上げた音声を作る。声がなければ False。"""
    made = path.with_suffix(".aiff")
    voice = dict(ja="Kyoko", en="Samantha")[language]
    said = subprocess.run(["/usr/bin/say", "-v", voice, "-o", str(made), text], capture_output=True)
    if said.returncode or not made.is_file() or made.stat().st_size < 10000:
        return False
    made.replace(path)
    return True


def list_app(version, program):
    """Mac には、入れたソフトの一覧への登録がない。"""


# --- パスワードの保管 ---


def keep_secret(service, account, secret):
    """キーチェーンに置く。コマンドの引数はほかのプログラムから見えるので、標準入力で渡す。"""
    line = f'add-generic-password -U -s "{service}" -a "{account}" -w "{secret}"\n'
    subprocess.run(["/usr/bin/security", "-i"], input=line, text=True, capture_output=True, timeout=30)


def read_secret(service, account):
    done = subprocess.run(
        ["/usr/bin/security", "find-generic-password", "-s", service, "-a", account, "-w"],
        capture_output=True,
        text=True,
        timeout=30,
    )
    return "" if done.returncode else done.stdout.rstrip("\n")


def drop_secret(service, account):
    subprocess.run(
        ["/usr/bin/security", "delete-generic-password", "-s", service, "-a", account], capture_output=True, timeout=30
    )
