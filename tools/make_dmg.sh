#!/bin/bash
# 配布用の dmg を作る。中身は、ダブルクリックで導入を始めるアプリが 1 つ。
#   tools/make_dmg.sh <release.py の出力先>
set -euo pipefail
here="$(cd "$(dirname "$0")" && pwd)"
out="$(cd "$1" && pwd)"
work=$(mktemp -d)
trap 'rm -rf "$work"' EXIT
app="$work/dmg/Install HereScribe.app"
mkdir "$work/dmg"
osacompile -o "$app" "$here/installer.applescript"
cp "$out"/update-*.zip "$app/Contents/Resources/program.zip"
cp "$out/install-mac.sh" "$app/Contents/Resources/"
python3 - "$here/../app/app-icon.png" "$app/Contents/Resources/applet.icns" <<'P'
import struct, sys
png = open(sys.argv[1], "rb").read()
icon = b"ic09" + struct.pack(">I", len(png) + 8) + png
open(sys.argv[2], "wb").write(b"icns" + struct.pack(">I", len(icon) + 8) + icon)
P
rm -f "$app/Contents/Resources/Assets.car"
plutil -remove CFBundleIconName "$app/Contents/Info.plist" 2>/dev/null || true
plutil -replace CFBundleIdentifier -string herescribe.installer "$app/Contents/Info.plist"
codesign --force --sign - "$app"
version="$(sed -n 's/^ "version": "\([0-9.]*\)".*/\1/p' "$out/update.json")"
[ -n "$version" ] || exit 1
rm -f "$out/HereScribe-Mac-$version.dmg"
hdiutil create -quiet -volname "HereScribe $version" -srcfolder "$work/dmg" -fs HFS+ -format UDZO "$out/HereScribe-Mac-$version.dmg"
echo "$out/HereScribe-Mac-$version.dmg"
