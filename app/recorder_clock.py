"""ボイスレコーダーの時計を合わせる。

時計を持たず、設定ファイルの 1 行目「TIME:19:03 2026/12/25」で時刻を渡す機種がある（MRECSET.TXT）。
初めはオンで、登録したレコーダーにだけ行う。この日時の 16 文字を、同じ長さのまま書き換える。形が違えば何も書かない。
"""

import os
from pathlib import Path
import re
import time

FILE = "MRECSET.TXT"
LINE = re.compile(rb"TIME:(\d\d:\d\d \d{4}/\d\d/\d\d)(?=\r?\n)")


def supported(mount):
    try:
        path = Path(mount) / FILE
        if path.is_symlink() or not path.is_file():
            return False
        with path.open("rb") as f:
            return bool(LINE.match(f.read(64)))
    except OSError:
        return False


def adjust(mount):
    """合わせられたか。"""
    if not supported(mount):
        return False
    with (Path(mount) / FILE).open("r+b") as f:
        f.seek(len(b"TIME:"))
        f.write(time.strftime("%H:%M %Y/%m/%d").encode())
        f.flush()
        os.fsync(f.fileno())
    return True
