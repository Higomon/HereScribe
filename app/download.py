"""導入のときに、決まったファイルを取り寄せる。SHA-256 が違うものは使わない。"""

import hashlib
import subprocess

import system


def matches(path, sha):
    if not path.is_file():
        return False
    with path.open("rb") as f:
        return hashlib.file_digest(f, "sha256").hexdigest() == sha


def check(path, sha):
    if not matches(path, sha):
        path.unlink(missing_ok=True)
        raise SystemExit(f"取り寄せたファイルが想定と違うため、使わずに消しました: {path.name}")


def fetch(url, path, sha=None):
    """済んでいればとばす。途中で切れたら、次は続きから始める。

    OS に入っている curl を使う。新しいプログラムの通信を黙って止めるセキュリティソフトがあるため。
    """
    if sha and matches(path, sha):
        return
    pending = path.with_name(path.name + ".part")
    command = [system.CURL, "-fsSL", "--retry", "5", "--connect-timeout", "30"]
    command += ["-C", "-"] if sha else []  # 中身を確かめられるものだけ、続きから
    if not (sha and matches(pending, sha)):
        if subprocess.run([*command, "-o", str(pending), url]).returncode:
            raise OSError(f"取り寄せられません: {url}")
    if sha:
        check(pending, sha)
    system.swap(pending, path)
