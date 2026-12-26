#!/bin/bash
# HereScribe を入れる。もう一度実行すると、同じ場所を新しくする。ノートと設定には触れない。
#   curl -fsSL https://github.com/Higomon/HereScribe/releases/latest/download/install-mac.sh | bash
# 版と SHA-256 は、tools/release.py が配布のときに書き込む。
set -euo pipefail

main() {
  local version="@VERSION@" sha="@SHA256@"
  local home="${HERESCRIBE_HOME:-$HOME/Library/Application Support/HereScribe}" zip="${1:-}"
  work=$(mktemp -d)
  trap 'rm -rf "$work"' EXIT
  if pgrep -f "app/server.py" >/dev/null && [ -f "$home/open.html" ]; then
    echo "HereScribe が動いています。「設定」のいちばん下の「HereScribeを終了」を押してから、もう一度実行してください。" >&2
    exit 1
  fi
  if [ -z "$zip" ]; then
    zip="$work/program.zip"
    curl -fsSL --retry 3 -o "$zip" "https://github.com/Higomon/HereScribe/releases/download/v$version/HereScribe-$version.zip"
  fi
  echo "$sha  $zip" | shasum -a 256 -c - >/dev/null || { echo "ファイルが配布元のものと違うため、使わずに止めました。" >&2; exit 1; }
  mkdir -p "$home"
  chmod 700 "$home"
  rm -rf "$home/program.new" "$home/program.old"
  /usr/bin/ditto -x -k "$zip" "$home/program.new"
  if [ -d "$home/program" ]; then mv "$home/program" "$home/program.old"; fi
  mv "$home/program.new" "$home/program"
  rm -rf "$home/program.old"
  "$home/program/scripts/install.sh" --with-ollama </dev/null
  [ -n "${HERESCRIBE_NO_OPEN:-}" ] || open "$HOME/Applications/HereScribe.app"
}

main "$@"  # 途中で切れたファイルを実行しないよう、最後の行で始める
