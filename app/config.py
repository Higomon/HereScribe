"""設定と保存場所。値の説明は、隣の config.example.toml にある。"""

import os
from pathlib import Path
import shutil
import tomllib

import system

APP = Path(__file__).resolve().parent
HOME = Path(
    os.environ.get("HERESCRIBE_HOME")
    or system.HOME
).expanduser()
DEFAULTS = dict(
    port=18750,
    data_dir="",
    models_dir="",
    audio_days=0,
    result_days=0,
    min_free_gb=10,
    ollama_port=11434,
    corrector="auto",
    num_ctx=32768,
)
RANGES = dict(
    port=(1024, 65535),
    audio_days=(0, 3650),
    result_days=(0, 3650),
    min_free_gb=(1, 100000),
    ollama_port=(1, 65535),
    num_ctx=(8192, 262144),
)
SYNCED = ("cloudstorage", "mobile documents", "dropbox", "onedrive", "google drive", "nextcloud", "pcloud")
ICLOUD = Path.home() / "Library/Mobile Documents/com~apple~CloudDocs"


class ConfigError(Exception):
    """利用者にそのまま見せる設定の誤り。"""


def load(path):
    values = dict(DEFAULTS)
    if path.is_file():
        try:
            given = tomllib.loads(path.read_text(encoding="utf-8"))
        except (tomllib.TOMLDecodeError, UnicodeDecodeError) as exc:
            raise ConfigError(f"{path} を読めません: {exc}") from exc
        for key, value in given.items():
            if key not in DEFAULTS:
                raise ConfigError(f"{path}: 知らない設定です: {key}")
            if type(value) is not type(DEFAULTS[key]):
                raise ConfigError(f"{path}: {key} の書き方が違います")
            low, high = RANGES.get(key, (None, None))
            if low is not None and not low <= value <= high:
                raise ConfigError(f"{path}: {key} は {low}〜{high} で指定してください")
            values[key] = value
    return values


PROGRAM = "プログラムの中は保存先に指定不可"


def in_program(path):
    path, root = Path(path).resolve(), APP.parent.resolve()
    if path.is_relative_to(root):
        return True
    # 大文字・小文字だけが違う指定も同じ場所になることがある。
    return any(p.exists() and root.exists() and p.samefile(root) for p in (path, *path.parents)
               if p.name.casefold() == root.name.casefold())


def place(key, name):
    """既定は HOME の中。指定されたときは、そのフォルダの中に専用のフォルダを作る。"""
    if not values[key]:
        return HOME / name
    path = Path(values[key]).expanduser()
    if not path.is_absolute():
        raise ConfigError(f"{key} は、フォルダの場所を最初から（/ や ~、C:\\ などから）指定してください")
    folder = path / ("HereScribe-" + name)
    if key == "data_dir" and (in_program(path) or in_program(folder)):
        raise ConfigError(PROGRAM)
    return folder


def in_cloud(path):
    """クラウド同期のフォルダか。iCloud で「デスクトップと書類」を同期しているときは、そこも含む。"""
    path = Path(path).resolve()
    shared = [Path.home() / name for name in ("Desktop", "Documents") if (ICLOUD / name).exists()]
    return any(part.casefold().startswith(SYNCED) for part in path.parts) or any(path.is_relative_to(p) for p in shared)


def check_private(path):
    """録音と本文を、クラウド同期のフォルダに置かない。"""
    if in_cloud(path):
        raise ConfigError(
            f"保存先がクラウド同期のフォルダにあります: {path}\n"
            "録音と本文が外部に送られるため、別の場所を指定してください。"
        )


def find_ffmpeg():
    """install.sh が入れたものを使う。Homebrew は要らない。"""
    try:
        from imageio_ffmpeg import get_ffmpeg_exe

        return get_ffmpeg_exe()
    except (ImportError, RuntimeError):
        return shutil.which("ffmpeg") or "ffmpeg"


values = load(HOME / "config.toml")
DATA = place("data_dir", "jobs")
MODELS = place("models_dir", "models")
FFMPEG = find_ffmpeg()
# 音声を開くときに必ず付ける。ほかのファイルや通信先を指す「一覧」の形式（HLS、concat など）を、音声の名前で渡されても開かない。
FORMATS = "aac,aiff,amr,asf,caf,flac,matroska,webm,mov,mp4,m4a,3gp,3g2,mj2,mp3,ogg,wav,w64"
SAFE_INPUT = ["-protocol_whitelist", "file", "-format_whitelist", FORMATS]
