"""Shared MP3 encoding and browser-compatible audio fingerprints."""

import hashlib
import os
from pathlib import Path
import re
import subprocess

import config
import system


# 録音は全体をメモリに読み込んで調べるので、一度に処理できる長さは Mac のメモリで決まる。
# HOUR_BYTES は、1 時間あたりに増えるメモリの実測値に余裕を見たもの。
MAX_SECONDS = 7 * 24 * 3600  # 時刻の表示などの都合による上限
HOUR_BYTES = 10**9
MEMORY_SHARE = 0.5


FORMATS = set(
    "mp3 m4a wav aac flac ogg opus wma mp4 mov aiff aif caf webm mkv amr 3gp".split()
)
VIDEO_FORMATS = {".mp4", ".mov", ".mkv", ".webm", ".3gp"}


def is_video(name):
    return Path(name).suffix.lower() in VIDEO_FORMATS


def expected_sound(job):
    """ノートに付ける音声の指紋。動画そのものは付けないので、取り出した音声がなければ None。"""
    return job.get("extractedFingerprint") or (None if is_video(job["name"]) else job.get("audioFingerprint"))


def stamp(seconds):
    s = int(seconds)
    return f"{s // 3600}:{s % 3600 // 60:02d}:{s % 60:02d}"


def longest():
    memory = system.ram()
    return min(MAX_SECONDS, int(memory * MEMORY_SHARE / HOUR_BYTES) * 3600)


ENCODE_TIMEOUT = 2 * 3600


TOO_LONG = "録音が長すぎるため処理不可"


class TooLong(ValueError):
    pass


def checked_duration(seconds):
    # MP3 encoder delay and frame padding can add a fraction of a second.
    if seconds > longest() + 0.1:
        raise TooLong(TOO_LONG)
    if not seconds > 0:
        raise ValueError("duration")
    return min(seconds, longest())


# Browser Web Crypto digests one buffer at a time. The same fixed boundaries
# on both ends keep even multi-GB WAVs out of memory. See audioFingerprint().
AUDIO_BLOCK = 4 * 1024 * 1024


def audio_blocks(stream, length):
    while length:
        remaining = min(length, AUDIO_BLOCK)
        block = bytearray()
        while len(block) < remaining:
            chunk = stream.read(remaining - len(block))
            if not chunk:
                raise ValueError("incomplete audio")
            block.extend(chunk)
        length -= len(block)
        yield block


def mp3_command(incoming, audio, *, check_length=False):
    return [
        config.FFMPEG,
        "-nostdin",
        "-v",
        "error",
        "-xerror",
        *config.SAFE_INPUT,
        "-i",
        str(incoming),
        "-map",
        "0:a:0",
        "-map_metadata",
        "-1",
        "-map_chapters",
        "-1",
        "-vn",
        "-t",
        str(longest() + (1 if check_length else 0)),
        "-ac",
        "1",
        "-ar",
        "32000",
        "-c:a",
        "libmp3lame",
        "-b:a",
        "96k",
        "-n",
        str(audio),
    ]


def identity(path):
    """照合中の差し替えや書き換えにも気づくための印。"""
    info = path.stat()
    return info.st_dev, info.st_ino, info.st_size, info.st_mtime_ns, info.st_ctime_ns


def copy_sound(source, target, length, expected=None, tell=None, stop=None):
    """写しながら指紋を計算する。照合だけなら target は None。"""
    digest = hashlib.sha256()
    for block in audio_blocks(source, length):
        if stop and stop.is_set():
            return None
        if target is not None:
            target.write(block)
        digest.update(hashlib.sha256(block).digest())
        if tell:
            tell(len(block))
    result = "sha256-4m-v1:" + digest.hexdigest()
    if expected is not None and result != expected:
        raise ValueError
    return result


def fingerprint(path, stop=None):
    with path.open("rb") as f:
        return copy_sound(f, None, path.stat().st_size, stop=stop)


def prepare_playback(source, work):
    """Run in the speech worker after recognition. Only publish a smaller file."""
    audio = work / "playback.mp3"
    try:
        subprocess.run(
            mp3_command(source, audio),
            check=True,
            timeout=ENCODE_TIMEOUT,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )
        if 512 <= audio.stat().st_size < source.stat().st_size:
            (work / "playback.id").write_text(fingerprint(audio))
    except (OSError, ValueError, subprocess.SubprocessError):
        # Keep the WAV and the successful transcript when conversion fails.
        return


def adpcm_seconds(src):
    """IMA ADPCM の WAV の長さ。1 秒あたりのバイト数を丸めて書く録音機があり、それに頼ると 1 時間で 50 秒ずれる。"""
    with open(src, "rb") as f:
        head = f.read(12)
        if head[:4] != b"RIFF" or head[8:] != b"WAVE":
            return None
        block = samples = rate = 0
        while len(chunk := f.read(8)) == 8:
            name, size = chunk[:4], int.from_bytes(chunk[4:], "little")
            if name == b"data":
                left = os.fstat(f.fileno()).st_size - f.tell()
                return min(size, left) // block * samples / rate if block and rate else None
            if name == b"fmt ":
                fmt = f.read(size)
                if len(fmt) < 20 or fmt[:2] != b"\x11\0":
                    return None
                rate, block, samples = (int.from_bytes(fmt[a:b], "little") for a, b in ((4, 8), (12, 14), (18, 20)))
            else:
                f.seek(size, 1)
            if size % 2:
                f.seek(1, 1)
    return None


def described(src):
    """ffmpeg が読んだ、ファイルの説明。出力先を指定しないので、終了コードは必ず失敗になる。"""
    return subprocess.run(
        [config.FFMPEG, "-nostdin", "-hide_banner", *config.SAFE_INPUT, "-i", str(src)],
        timeout=30,
        stdin=subprocess.DEVNULL,
        **system.APART,
        capture_output=True,
    ).stderr.decode("utf-8", "replace")


def is_music(src):
    """曲のファイルか。アーティスト名とアルバム名の、両方のタグがあるもの。読めなければ、曲とはみなさない。"""
    try:
        shown = described(src)
    except (OSError, subprocess.SubprocessError):
        return False
    return all(re.search(rf"^\s+{tag}\s*: *\S", shown, re.M | re.I) for tag in ("artist", "album"))


def duration(src):
    """長さ（秒）。ファイルに書かれていないときは None。"""
    shown = described(src)
    if not re.search(r"^\s+Stream #0:\d+.*: Audio: ", shown, re.M):
        raise ValueError("no audio")
    found = re.search(r"^\s+Duration: (\d+):(\d\d):(\d\d\.\d+),", shown, re.M)
    if not found:
        return None
    hours, minutes, seconds = found.groups()
    exact = adpcm_seconds(src) if "adpcm_ima_wav" in shown else None
    if exact:
        return checked_duration(exact)
    return checked_duration(int(hours) * 3600 + int(minutes) * 60 + float(seconds))
