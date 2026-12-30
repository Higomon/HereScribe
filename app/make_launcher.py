"""ダブルクリックで開けるアイコンを作る。中身は、起動用のファイルを開くだけ。

検索で見つかる場所（~/Applications かスタートメニュー）と、デスクトップの両方に置く。
デスクトップのものは消しても困らない。「設定」の「デスクトップのアイコン」で置き直せる。
起動するたびに置き直すことはしない（わざと消した人のため）。
"""

import contextlib
import hashlib
import os
from pathlib import Path
import plistlib
import struct
import subprocess
import sys
import tempfile

sys.path.insert(0, str(Path(__file__).resolve().parent))
import config
import system

NAME = "HereScribe"
PICTURE = config.APP / "app-icon.png"  # 512 x 512。角を丸め、まわりに余白を付けたもの


# 窓を出さずにHereScribeを始め、終わるまで裏に残る。残っていれば、macOS がフォルダの許可を求めるとき
# 「HereScribe」の名前で出る（残らないと「python3.12」になる）。もう一度押されたら、画面を開き直す。
APPLET = """
global server
on run
	set server to ""
	begin()
end run
on reopen
	begin()
end reopen
on begin()
	try
		set started to do shell script "/bin/bash " & quoted form of "COMMAND" & " --background"
		if not alive() then set server to started
	on error reason
		activate
		display alert "HereScribeを開けません" message reason
	end try
end begin
on alive()
	if server is "" then return false
	try
		do shell script "/bin/kill -0 " & server
		return true
	end try
	return false
end alive
on idle
	if not alive() then quit
	return 5
end idle
on quit
	if alive() then do shell script "/bin/kill " & server
	continue quit
end quit
"""


def on_mac(command):
    """~/Applications にアプリの形で置く。同じものがあれば、許可を取り直さずに済むよう、そのまま使う。"""
    app = Path.home() / "Applications" / f"{NAME}.app"
    picture = PICTURE.read_bytes()
    script = APPLET.replace("COMMAND", str(command).replace("\\", "\\\\").replace('"', '\\"'))
    made = hashlib.sha256(script.encode() + picture).hexdigest()
    mark = "Contents/Resources/made"
    with contextlib.suppress(OSError):
        if (app / mark).read_text() == made:
            return app
    app.parent.mkdir(exist_ok=True)
    with tempfile.TemporaryDirectory(dir=app.parent, prefix=".herescribe-") as tmp:
        new = Path(tmp) / app.name
        subprocess.run(["/usr/bin/osacompile", "-s", "-o", str(new), "-"], input=script.encode(), check=True, capture_output=True)
        # PNG を 1 枚だけ入れた、アイコンの形式（ic09 は 512 x 512）
        icon = b"ic09" + struct.pack(">I", len(picture) + 8) + picture
        (new / "Contents/Resources/applet.icns").write_bytes(b"icns" + struct.pack(">I", len(icon) + 8) + icon)
        (new / "Contents/Resources/Assets.car").unlink(missing_ok=True)
        (new / mark).write_text(made)
        about = new / "Contents/Info.plist"
        info = {k: v for k, v in plistlib.loads(about.read_bytes()).items() if not k.endswith("UsageDescription")}
        info.pop("CFBundleIconName", None)
        info.update(CFBundleName=NAME, CFBundleIdentifier="herescribe.launcher", CFBundleShortVersionString="2.0", LSUIElement=True)
        about.write_bytes(plistlib.dumps(info))
        subprocess.run(["/usr/bin/codesign", "--force", "--sign", "-", str(new)], check=True, capture_output=True)
        if app.is_dir():
            app.rename(Path(tmp) / "old")
        new.rename(app)
    return app


# WScript.Shell は使わない。Windows の言語で表せない文字がパスにあると（英語版での日本語のユーザー名など）、置けない。
SHORTCUT = """
$ErrorActionPreference = 'Stop'
$file = $env:LINK_FILE
try {
    [IO.File]::WriteAllBytes($file, [byte[]]@())
    $folder = (New-Object -ComObject Shell.Application).NameSpace([IO.Path]::GetDirectoryName($file))
    $link = $folder.ParseName([IO.Path]::GetFileName($file)).GetLink
    $link.Path = $env:LINK_TARGET
    $link.Arguments = $env:LINK_ARGUMENTS
    $link.WorkingDirectory = $env:LINK_FOLDER
    $link.SetIconLocation($env:LINK_ICON, 0)
    $link.ShowCommand = 7
    $link.Save()
} catch {
    Remove-Item -LiteralPath $file -ErrorAction SilentlyContinue
    throw
}
"""


def on_windows(command, link, arguments="", folder=None):
    """ショートカットを置く。始めるときの一瞬の窓は、最小化しておく。"""
    picture = PICTURE.read_bytes()
    icon = config.HOME / "icon.ico"  # PNG を 1 枚だけ入れた、アイコンの形式
    icon.write_bytes(struct.pack("<3H4B2H2I", 0, 1, 1, 0, 0, 0, 0, 1, 32, len(picture), 22) + picture)
    env = dict(os.environ, LINK_FILE=str(link), LINK_TARGET=str(command), LINK_FOLDER=str(folder or command.parent), LINK_ICON=str(icon), LINK_ARGUMENTS=arguments)
    subprocess.run([*system.POWERSHELL, "-Command", SHORTCUT], env=env, check=True, **system.APART)


def make(command):
    """検索で見つかる場所に置く。"""
    if system.WINDOWS:
        return on_windows(command, Path(os.environ["APPDATA"]) / "Microsoft/Windows/Start Menu/Programs" / f"{NAME}.lnk")
    return on_mac(command)


def on_desktop():
    return system.desktop() / (f"{NAME}.lnk" if system.WINDOWS else NAME)


def placed():
    """デスクトップのアイコンが使えるか。Mac では、行き先が消えていれば無いものとみなす。"""
    icon = on_desktop()
    return icon.is_file() if system.WINDOWS else icon.is_symlink() and icon.exists()


def place(command):
    """デスクトップに置く。検索で開くほうも、消えていれば一緒に戻る。"""
    app, icon = make(command), on_desktop()
    if system.WINDOWS:
        return on_windows(command, icon)
    if icon.is_symlink():
        icon.unlink()
    icon.symlink_to(app)  # 同じ名前の、利用者のファイルがあれば FileExistsError


def take_away():
    icon = on_desktop()
    if system.WINDOWS or icon.is_symlink():
        icon.unlink(missing_ok=True)


def opening(command):
    """アイコンを押したのと同じように始めるコマンド。更新の入れ替えのあとに使う。"""
    if system.WINDOWS:
        # cmd を通すと、場所の名前にある % や & が読み替えられる。
        program = config.HOME / "venv/Scripts/pythonw.exe"
        return [str(program), "-X", "utf8", "-IB", str(command.parent.parent / "app/server.py"), "--background"]
    return ["/usr/bin/open", str(on_mac(command))]


def start(command):
    """アイコンを押したのと同じように始める。"""
    system.start_app(command if system.WINDOWS else on_mac(command))


def main():
    command = Path(sys.argv[1]).resolve() / system.STARTER
    make(command)
    with contextlib.suppress(OSError, subprocess.SubprocessError):
        place(command)
    where = "スタートメニュー" if system.WINDOWS else "Spotlight"
    print(f"開くときは、{'デスクトップの' if placed() else where + 'で'}「{NAME}」を選びます。")
    if not placed():
        print("デスクトップには置けませんでした。画面の「設定」の「デスクトップのアイコン」で、あとから置けます。")


if __name__ == "__main__":
    main()
