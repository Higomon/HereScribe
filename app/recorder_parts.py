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
import tempfile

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
WORKPLACE = re.compile(r"\.working-[a-z0-9_]{8}")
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


def room(group):
    """手元に写し、つなぎ、ノートに入れるだけの空きがあるか。"""
    return jobs.available() >= 3 * sum(row[2] for row in group)


def listing(paths):
    """つなぐ順番を ffmpeg に渡す一覧。"""
    quoted = (str(p).replace("'", "'\\''") for p in paths)
    return "".join(f"file '{p}'\n" for p in quoted)


@contextlib.contextmanager
def workplace():
    """使い終わったら消す、作業用のフォルダ。消せずに残ったものは、次の起動で消す。"""
    folder = Path(tempfile.mkdtemp(prefix=".working-", dir=jobs.store.root))
    try:
        yield folder
    finally:
        shutil.rmtree(folder, ignore_errors=True)


def clear():
    """前の起動で消せずに残った、作業用のフォルダを消す。"""
    for left in jobs.store.root.glob(".working-*"):
        if WORKPLACE.fullmatch(left.name):
            shutil.rmtree(left, ignore_errors=True)


def sounds(source):
    """音の部分だけの指紋。入れ物の見出しは含まない。MP3 のつなぎ目では時刻の注意が出るので、-xerror は付けない。"""
    command = [config.FFMPEG, "-nostdin", "-v", "error", "-protocol_whitelist", "file,pipe", *source]
    command += ["-map", "0:a:0", "-c", "copy", "-f", "hash", "-hash", "sha256", "pipe:1"]
    return subprocess.run(
        command, check=True, timeout=audio_files.ENCODE_TIMEOUT, stdin=subprocess.DEVNULL, capture_output=True, **system.APART
    ).stdout


def faithful(path, paths):
    """joined() でつないだ 1 本に、もとの音がそのまま入っているか。"""
    try:
        if (path.parent / "list").read_text(encoding="utf-8") != listing(paths):
            return False
        parts = ["-format_whitelist", "concat," + config.FORMATS, "-f", "concat", "-safe", "0", "-i", str(path.parent / "list")]
        return bool(sounds(["-i", str(path)]) == sounds(parts))
    except (OSError, subprocess.SubprocessError):
        return False


@contextlib.contextmanager
def gathered(group, tell=None):
    """ひと続きの録音を、手元に写す。(写した並び, 指紋を返す関数)。使い終わったら消す。

    読み出しが毎秒 1 MB に満たない機種がある。指紋と結合のために 2 回読まないよう、写しながら指紋を取る。
    指紋は、原本を消してよいかの照合に使う。写しか原本が途中で変わっていれば、渡さない（消さない）。
    """
    looks = {row[0]: audio_files.identity(row[1]) for row in group}
    rows, prints = [], {}
    # 写している間は、更新のために終わらせない。
    with jobs.receiving.reserve(1, jobs.available), workplace() as folder:
        for mark, path, size, made in group:
            copy = folder / path.name
            try:
                with path.open("rb") as f, copy.open("xb") as out:
                    prints[mark] = audio_files.copy_sound(f, out, size, tell=tell, stop=jobs.shutdown)
                whole = prints[mark] and audio_files.fingerprint(copy, jobs.shutdown) == prints[mark]
            except ValueError:  # 途中で終わっている
                whole = False
            info = path.stat()
            if not whole or (info.st_size, info.st_mtime_ns) != looks[mark][2:4]:
                raise OSError("写しが原本と合いません")
            rows.append((mark, copy, size, made))

        def sure():
            try:
                same = all(audio_files.fingerprint(row[1], jobs.shutdown) == prints[row[0]] for row in rows)
                return prints if same and all(audio_files.identity(row[1]) == looks[row[0]] for row in group) else {}
            except (OSError, ValueError):  # 抜かれた。ノートはできているので、消さないだけでよい
                return {}

        yield rows, sure


@contextlib.contextmanager
def joined(paths, durations=None):
    """つないだ 1 本。音は変えない。使い終わったら消す。"""
    with workplace() as folder:
        order, out = folder / "list", folder / paths[0].name
        order.write_text(listing(paths), encoding="utf-8", newline="\n")
        command = [config.FFMPEG, "-nostdin", "-v", "error", "-xerror", "-protocol_whitelist", "file"]
        command += ["-format_whitelist", "concat," + config.FORMATS]
        command += ["-f", "concat", "-safe", "0", "-i", str(order), "-map", "0:a:0", "-c", "copy"]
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
        if durations is not None and all(lengths):
            durations.extend(lengths)
        yield out
