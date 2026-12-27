#!/bin/bash
# 必要なものをすべて取り寄せ、最後に動作を確かめる。
# Homebrew は要らない。管理者のパスワードも使わない（Ollama を新しく入れるときだけ、
# Ollama 自身が ollama コマンドの登録のために一度求める）。途中で止まったら、同じコマンドをもう一度実行する。
#
#   scripts/install.sh                文字起こしだけ
#   scripts/install.sh --with-ollama  AI による校正と文書作成も使えるようにする
set -euo pipefail
cd "$(dirname "$0")/.."
REPO="$PWD"
HOME_DIR="${HERESCRIBE_HOME:-$HOME/Library/Application Support/HereScribe}"
UV_VERSION=0.12.19
UV_SHA=a9a8df1eedeb192f2e47e40e2faabfb387db4b850209118786d42f89dde3e0ba

stop() { printf '%s\n' "$1" >&2; exit 1; }

with_ollama=
case "${1:-}" in
  "") ;;
  --with-ollama) with_ollama=1 ;;
  *) stop "使い方: scripts/install.sh [--with-ollama]" ;;
esac
[ "$(uname -s)" = Darwin ] && [ "$(uname -m)" = arm64 ] || stop "Apple シリコンの Mac が必要です。"
[ "$(sw_vers -productVersion | cut -d. -f1)" -ge 14 ] || stop "macOS 14 以降が必要です。"

# 取り寄せを始める前に、この Mac で何ができるかを確かめる。
memory=$(sysctl -n hw.memsize)
mkdir -p "$HOME_DIR/bin"
free=$(( $(df -k "$HOME_DIR" | awk 'NR==2 {print $4}') / 1000000 ))
echo "この Mac：$(sysctl -n machdep.cpu.brand_string)、メモリ $((memory / 1073741824)) GB、空き 約 $free GB"
if [ "$memory" -ge 33333333334 ]; then ai=20
elif [ "$memory" -ge 16666666667 ]; then ai=10
else ai=0; fi
case $ai in
  20) echo "・文字起こし、AI による校正、文書作成が使えます。" ;;
  10) echo "・文字起こしが使えます。AI による校正と文書作成は、小さいモデルを使うので誤りが増えます。" ;;
  0) echo "・メモリ 16 GB 未満の Mac は対象外です。文字起こしだけは入れますが、とても遅いか、途中で止まることがあります。AI による校正と文書作成は使えません。" ;;
esac
if [ ! -f "$HOME_DIR/models/ready" ]; then
  [ "$free" -ge 17 ] || stop "空き容量が足りません。約 17 GB 必要です。不要なファイルを消してから、もう一度実行してください。"
  [ -z "$with_ollama" ] || [ "$ai" = 0 ] || [ "$free" -ge $((17 + ai)) ] ||
    echo "・AI のモデル（約 $ai GB）まで入れるには、空きが足りないかもしれません。足りなければ、文字起こしまで入れたところで止まります。"
fi
chmod 700 "$HOME_DIR"
[ -e "$HOME_DIR/config.toml" ] || cp app/config.example.toml "$HOME_DIR/config.toml"

echo "[1/4] プログラムの部品"
UV="$HOME_DIR/bin/uv"
if [ "$("$UV" --version 2>/dev/null | cut -d' ' -f2)" != "$UV_VERSION" ]; then
  work=$(mktemp -d)
  trap 'rm -rf "$work"' EXIT
  curl -fsSL --retry 3 -o "$work/uv.tar.gz" \
    "https://github.com/astral-sh/uv/releases/download/$UV_VERSION/uv-aarch64-apple-darwin.tar.gz"
  echo "$UV_SHA  $work/uv.tar.gz" | shasum -a 256 -c - >/dev/null || stop "uv が想定と違うため、使わずに止めました。"
  tar -xzf "$work/uv.tar.gz" -C "$work"
  mv "$work/uv-aarch64-apple-darwin/uv" "$UV"
fi
# Python も環境もこのフォルダの中に作り、Mac に元からあるものには触れない。
UV_PYTHON_INSTALL_DIR="$HOME_DIR/python" UV_PROJECT_ENVIRONMENT="$HOME_DIR/venv" \
  "$UV" sync --quiet --frozen --no-dev --managed-python --compile-bytecode
touch "$HOME_DIR/venv/compiled"
PYTHON="$HOME_DIR/venv/bin/python"

echo "[2/4] 認識用のモデル（約 10 GB。回線によっては時間がかかります）"
HF_HUB_DISABLE_TELEMETRY=1 "$PYTHON" -IB app/fetch_models.py

echo "[3/4] Ollama"
if [ -n "$with_ollama" ]; then
  "$PYTHON" -IB app/setup_ollama.py
else
  "$PYTHON" -IB app/setup_ollama.py --no-disk-cache
  echo "とばしました。校正と文書作成も使うときは scripts/install.sh --with-ollama を実行します。"
fi

echo "[4/4] 動作の確認"
"$PYTHON" -IB app/selftest.py
"$PYTHON" -IB app/make_launcher.py "$REPO"
echo "導入が終わりました。"
