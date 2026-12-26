"""配布するファイルを作る。持ち主だけが使う。

  python tools/release.py key                  署名の鍵を作る（1 回だけ）。鍵はこのフォルダの外に置き、公開しない
  python tools/release.py build <出力先> [変わったこと.json]
                                               本体の zip、署名した版の情報、導入用のファイル、dmg を作る

利用者が落とすファイルの名前には版を入れる。説明書のリンクは build が書き換えるので、手で直さない。

Windows の HereScribe-Windows-版.exe は、出力先を Windows に写して tools/make_setup.ps1 で作る。

鍵をなくすと、いま使っている人に更新を届けられなくなる。写しを安全な場所に 1 つ置くこと。
"""

import hashlib
import json
import os
from pathlib import Path
import re
import secrets
import subprocess
import sys
import tomllib
import zipfile

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "app"))
import signature

SECRET = Path(os.environ.get("HERESCRIBE_KEY") or Path.home() / ".config/herescribe-release/signing.key")
FILES = ("AGENTS.md", "CLAUDE.md", "LICENSE", "NOTICE", "README.md", "README.en.md", "pyproject.toml", "uv.lock")
FOLDERS = ("app", "docs", "scripts")


def make_key():
    if SECRET.exists():
        raise SystemExit(f"もうあります: {SECRET}")
    SECRET.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    secret = secrets.token_bytes(32)
    with os.fdopen(os.open(SECRET, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600), "w") as f:
        f.write(secret.hex())
    print("公開鍵（app/update.py の KEY）:", signature.public(secret).hex())


def version():
    code = (ROOT / "app/update.py").read_text(encoding="utf-8")
    found = re.search(r'^VERSION = "([\d.]+)"', code, re.M)[1]
    if tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))["project"]["version"] != found:
        raise SystemExit("app/update.py と pyproject.toml の版が違います")
    return found


def pack(path):
    """同じ中身なら、いつ作っても同じ zip になるようにする。"""
    inside = sorted(
        p
        for folder in FOLDERS
        for p in (ROOT / folder).rglob("*")
        if p.is_file() and "__pycache__" not in p.parts and p.name != ".DS_Store" and p.parent.name != "images"
    )
    with zipfile.ZipFile(path, "w", zipfile.ZIP_DEFLATED) as z:
        for p in [*(ROOT / name for name in FILES), *inside]:
            info = zipfile.ZipInfo(p.relative_to(ROOT).as_posix(), (2020, 1, 1, 0, 0, 0))
            info.compress_type = zipfile.ZIP_DEFLATED
            info.external_attr = (0o100755 if p.suffix in (".sh", ".command") else 0o100644) << 16
            z.writestr(info, p.read_bytes())
        # 次の更新では、この版だけの配布物も片付ける。
        listing = zipfile.ZipInfo("app/distribution.json", (2020, 1, 1, 0, 0, 0))
        z.writestr(listing, json.dumps(z.namelist()))


def point(number):
    """説明書のダウンロードのリンクを、この版のファイルに向ける。"""
    for path in (*ROOT.glob("README*.md"), *(ROOT / "docs").glob("*.md")):
        old = path.read_text(encoding="utf-8")
        new = re.sub(
            r"releases/(?:latest/download|download/v[\d.]+)/HereScribe-(Mac|Windows)(?:-[\d.]+\d)?\.(dmg|exe)",
            rf"releases/download/v{number}/HereScribe-\1-{number}.\2",
            old,
        )
        if new != old:
            path.write_text(new, encoding="utf-8")


def build(out, notes):
    out.mkdir(parents=True, exist_ok=True)
    number = version()
    point(number)
    archive = out / f"update-{number}.zip"
    pack(archive)
    data = archive.read_bytes()
    about = dict(version=number, file=archive.name, size=len(data), sha256=hashlib.sha256(data).hexdigest(), notes=notes)
    body = json.dumps(about, ensure_ascii=False, indent=1).encode()
    secret = bytes.fromhex(SECRET.read_text().strip())
    key = re.search(r'^KEY = bytes.fromhex\("([a-f0-9]{64})"\)', (ROOT / "app/update.py").read_text(encoding="utf-8"), re.M)
    if not key or bytes.fromhex(key[1]) != signature.public(secret):
        raise SystemExit("署名の鍵が、app/update.py の KEY と合いません")
    (out / "update.json").write_bytes(body)
    (out / "update.sig").write_text(signature.sign(secret, body).hex())
    for name in ("install-mac.sh", "install-windows.ps1"):
        text = (ROOT / "tools" / name).read_text(encoding="utf-8")
        (out / name).write_text(text.replace("@VERSION@", number).replace("@SHA256@", about["sha256"]), encoding="utf-8")
    print(archive)


def main():
    if sys.argv[1:] == ["key"]:
        make_key()
    elif len(sys.argv) >= 3 and sys.argv[1] == "build":
        notes = json.loads(Path(sys.argv[3]).read_text(encoding="utf-8")) if len(sys.argv) > 3 else {}
        build(Path(sys.argv[2]), notes)
        if sys.platform == "darwin" and (ROOT / "tools/make_dmg.sh").is_file():
            subprocess.run(["/bin/bash", str(ROOT / "tools/make_dmg.sh"), sys.argv[2]], check=True)
    else:
        raise SystemExit(__doc__)


if __name__ == "__main__":
    main()
