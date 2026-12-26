#!/bin/bash
# 画面を開く。終了するときは Control + C。
# --background は「HereScribe」のアイコンから使う。窓を出さずに始め、番号（pid）だけを返す。
cd "$(dirname "$0")/.." || exit 1
HOME_DIR="${HERESCRIBE_HOME:-$HOME/Library/Application Support/HereScribe}"
if [ ! -x "$HOME_DIR/venv/bin/python" ]; then
  echo "先に install.sh を実行してください。" >&2
  exit 1
fi
if [ "${1:-}" = --background ]; then
  umask 077
  nohup "$HOME_DIR/venv/bin/python" -IB app/server.py --background </dev/null >>"$HOME_DIR/server.log" 2>&1 &
  echo $!
  exit 0
fi
exec "$HOME_DIR/venv/bin/python" -IB app/server.py "$@"
