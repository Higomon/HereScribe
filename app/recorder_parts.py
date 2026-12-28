"""長い録音を、レコーダーが分けて保存したファイルのつなぎ直し。

「前のファイルの開始時刻＋長さ」が次のファイルの開始時刻と合い、しかも前のファイルが分割の区切りの長さなら、続きとみなす。
設定が 60 分でも、実際には 59 分 11 秒ごとに分ける機種がある。設定より少し短いものと、同じ長さが続くものも、区切りとみなす。
途中で録音を止めたものは、間が空くか、長さが半端になるので、別の録音のままになる。
"""

import contextlib
from pathlib import Path
import re
import shutil
import subprocess

import audio_files
import config
import jobs
import recorder_clock
import system
import titles

GAP = 5  # 秒。ファイル名の時刻は秒までで、書き込みにも少しかかる
SHORTEST = 600  # 分割の区切りは 10 分以上
SLACK = 0.02  # 設定の長さとのずれ。時計や、大きさで分けることによる
STEP = 300  # 設定が分からない機種では、5 分の倍数を区切りとみなす
PART = re.compile(rb"^PART:(\d+)", re.M)


def interval(mount):
    """レコーダーの設定ファイルにある、分割の長さ（秒）。なければ 0。"""
    try:
        with (Path(mount) / recorder_clock.FILE).open("rb") as f:
            found = PART.search(f.read(4096))
        return int(found[1]) * 60 if found else 0
    except OSError:
        return 0


def whole(seconds, part, others=()):
    """分割の区切りで終わった長さか。others は、前後のファイルの長さ。"""
    near = lambda unit: abs(seconds - round(seconds / unit) * unit) <= GAP
    return seconds >= SHORTEST - GAP and (
        bool(part) and abs(seconds - part) <= max(GAP, part * SLACK) or near(STEP) or any(abs(seconds - x) <= GAP for x in others)
    )


def length(path):
    """長さ（秒）。読めなければ 0。つないだ直後は応答が遅いことがあるので、もう一度だけ試す。"""
    for _ in range(2):
        try:
            return audio_files.duration(path) or 0
        except subprocess.TimeoutExpired:
            continue
        except (OSError, ValueError, subprocess.SubprocessError):
            break
    return 0


def follows(before, after, part, last=0):
    """続きなら、前のファイルの長さ。続きでなければ 0。last は、その前につないだファイルの長さ。"""
    if before.parent != after.parent or before.suffix.lower() != after.suffix.lower():
        return 0
    start, following = titles.recorded(before.name), titles.recorded(after.name)
    # 時刻の差だけで分かるものは、ファイルを開かずに除く。
    if not start or not following or not SHORTEST - GAP <= following - start <= 24 * 3600:
        return 0
    seconds = length(before)
    if abs(start + seconds - following) > GAP:
        return 0
    return seconds if whole(seconds, part, [last]) or whole(seconds, part, [length(after)]) else 0


def chains(rows, mount):
    """recordings() の並びを、ひと続きの録音ごとにまとめる。"""
    part, out, total, last = interval(mount), [], 0, 0
    order = sorted(rows, key=lambda r: (str(r[1].parent), titles.recorded(r[1].name) or r[3], r[1].name))
    for row in order:
        seconds = follows(out[-1][-1][1], row[1], part, last) if out else 0
        last = seconds
        # つないだ長さは、この PC で一度に処理できる長さまで。最後の 1 本の長さは分からないので、区切りの長さとみる。
        if seconds and total + 2 * seconds <= audio_files.longest():
            total += seconds
            out[-1].append(row)
        else:
            total = 0
            out.append([row])
    return sorted(out, key=lambda group: group[0][3])


@contextlib.contextmanager
def joined(paths):
    """つないだ 1 本。音は変えない。使い終わったら消す。"""
    folder = jobs.store.root / "joining"
    shutil.rmtree(folder, ignore_errors=True)
    folder.mkdir(mode=system.PRIVATE)
    try:
        listing, out = folder / "list", folder / paths[0].name
        quoted = (str(p).replace("'", "'\\''") for p in paths)
        listing.write_text("".join(f"file '{p}'\n" for p in quoted), encoding="utf-8", newline="\n")
        command = [config.FFMPEG, "-nostdin", "-v", "error", "-xerror", "-protocol_whitelist", "file"]
        command += ["-format_whitelist", "concat," + config.FORMATS]
        command += ["-f", "concat", "-safe", "0", "-i", str(listing), "-map", "0:a:0", "-c", "copy"]
        command += ["-map_metadata", "-1", "-fflags", "+bitexact"]
        command += ["-rf64", "auto"] if out.suffix.lower() == ".wav" else []
        subprocess.run(
            [*command, "-n", str(out)],
            check=True,
            timeout=audio_files.ENCODE_TIMEOUT,
            stdin=subprocess.DEVNULL,
            capture_output=True,
            **system.APART,
        )
        lengths = [audio_files.duration(p) or 0 for p in paths]
        if abs((audio_files.duration(out) or 0) - sum(lengths)) > len(paths):
            raise ValueError("長さが合いません")
        yield out
    finally:
        shutil.rmtree(folder, ignore_errors=True)
