#!/bin/bash
# 配布用の dmg を作る。中身は、導入を始めるアプリと、消すアプリ。窓の背景に手順を書く（tools/dmg）。
#   tools/make_dmg.sh <release.py の出力先>
set -euo pipefail
here="$(cd "$(dirname "$0")" && pwd)"
out="$(cd "$1" && pwd)"
work=$(mktemp -d)
trap 'rm -rf "$work"' EXIT
mkdir "$work/dmg"
finish() {  # アプリ、アイコンの絵、識別子
  python3 - "$2" "$1/Contents/Resources/applet.icns" <<'P'
import struct, sys
png = open(sys.argv[1], "rb").read()
icon = b"ic09" + struct.pack(">I", len(png) + 8) + png
open(sys.argv[2], "wb").write(b"icns" + struct.pack(">I", len(icon) + 8) + icon)
P
  rm -f "$1/Contents/Resources/Assets.car"
  plutil -remove CFBundleIconName "$1/Contents/Info.plist" 2>/dev/null || true
  plutil -replace CFBundleIdentifier -string "$3" "$1/Contents/Info.plist"
  codesign --force --sign - "$1"
}
app="$work/dmg/Install HereScribe.app"
osacompile -o "$app" "$here/installer.applescript"
cp "$out"/update-*.zip "$app/Contents/Resources/program.zip"
cp "$out/install-mac.sh" "$app/Contents/Resources/"
finish "$app" "$here/../app/app-icon.png" herescribe.installer
gone="$work/dmg/Uninstall HereScribe.app"
osacompile -o "$gone" "$here/uninstaller.applescript"
cp "$here/../scripts/uninstall.sh" "$gone/Contents/Resources/"
finish "$gone" "$here/../app/uninstall-icon.png" herescribe.uninstaller
version="$(sed -n 's/^ "version": "\([0-9.]*\)".*/\1/p' "$out/update.json")"
[ -n "$version" ] || exit 1
rm -f "$out/HereScribe-Mac-$version.dmg"
uv="$(command -v uv || echo "$HOME/Library/Application Support/HereScribe/bin/uv")"
"$uv" tool run --from dmgbuild==2.0.0 dmgbuild -s "$here/dmg/settings.py" -D app="$app" -D gone="$gone" -D background="$here/dmg/window.tiff" "HereScribe $version" "$out/HereScribe-Mac-$version.dmg" >/dev/null
echo "$out/HereScribe-Mac-$version.dmg"
