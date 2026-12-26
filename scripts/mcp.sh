#!/bin/bash
# AI エージェント（Claude Code、Codex など）が起動する MCP の入口。人が直接実行するものではない。
cd "$(dirname "$0")/.." || exit 1
HOME_DIR="${HERESCRIBE_HOME:-$HOME/Library/Application Support/HereScribe}"
if [ ! -x "$HOME_DIR/venv/bin/python" ]; then
  echo "先に install.sh を実行してください。" >&2
  exit 1
fi
exec "$HOME_DIR/venv/bin/python" -IB app/mcp.py
