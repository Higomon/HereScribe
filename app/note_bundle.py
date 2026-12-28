"""音声付きノートのファイル（.herescribe）の並び。画面（static/notes.js の withAudio・readArchive）と同じ形。

VNOTE01 と改行、JSON の長さ（4 バイト、リトルエンディアン）、JSON、照合済みの音声。JSON だけなら、本文だけのノートである。
"""

import json

import audio_files
import note_archive

TAG = b"VNOTE01\n"
HEAD = len(TAG) + 4
AUDIO_LIMIT = 20_000_000_000


def head(data):
    return TAG + len(data).to_bytes(4, "little") + data


def read(f, size):
    """(JSON, 音声の始まり, 音声の長さ, 音声の指紋)。音声がなければ、長さは 0。壊れたものは ValueError。"""
    start = f.read(HEAD)
    if not start.startswith(TAG):
        if size > note_archive.LIMIT:
            raise ValueError
        return start + f.read(), size, 0, None
    length = int.from_bytes(start[len(TAG) :], "little")
    offset = HEAD + length
    if not 0 < length <= note_archive.LIMIT or not offset < size <= offset + AUDIO_LIMIT:
        raise ValueError
    data = f.read(length)
    job = json.loads(data)
    mark = audio_files.expected_sound(job)
    if not mark or not job.get("extractedFingerprint") and size - offset != job["size"]:
        raise ValueError
    audio_files.copy_sound(f, None, size - offset, mark)
    return data, offset, size - offset, mark
