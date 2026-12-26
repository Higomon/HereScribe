#!/bin/bash
# スマホをつなぐ手順を 1 段進め、いまの状態を JSON で 1 行出す。何度実行してもよい。
#   ask  利用者にそのまま伝える文
#   終了コード  0 完了 / 3 利用者の操作待ち / 1 失敗
cd "$(dirname "$0")/.." || exit 1
HOME_DIR="${HERESCRIBE_HOME:-$HOME/Library/Application Support/HereScribe}"
if [ ! -x "$HOME_DIR/venv/bin/python" ]; then
  echo '{"state": "missing", "ask": "先に install.sh を実行してください。", "done": false}'
  exit 1
fi
exec "$HOME_DIR/venv/bin/python" -IB app/connect.py
