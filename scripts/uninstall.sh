#!/bin/bash
# HereScribe を消す。Mac 用（Windows は uninstall.ps1）。dmg の「Uninstall HereScribe」が使う。単独でも動く。
#
#   uninstall.sh --show                 何が消えるかを 1 行ずつ出すだけ
#   uninstall.sh --remove               プログラムと音声認識のモデルを消す。ノート、音声、設定は残す
#   uninstall.sh --remove --notes       ノートと音声もゴミ箱へ。設定も消す
#   uninstall.sh --remove --ollama      Ollama と、その中の AI のモデルも消す
#
# 名前の分かっているものだけを消す。知らないファイルが残っていれば、フォルダごと残す。
set -uo pipefail
PATH="${UNINSTALL_PATH:-/usr/bin:/bin:/usr/sbin:/sbin}"
home="${HERESCRIBE_HOME:-$HOME/Library/Application Support/HereScribe}"
agents="$HOME/Library/LaunchAgents"
action="" notes="" ollama=""
for word in "$@"; do
  case $word in
    --show | --remove) action=$word ;;
    --notes) notes=1 ;;
    --ollama) ollama=1 ;;
    *) action="" && break ;;
  esac
done
[ -n "$action" ] || { echo "使い方: uninstall.sh --show | --remove [--notes] [--ollama]" >&2; exit 2; }

# 取り違えた場所を消さない。HereScribe が入っていた跡がある、専用のフォルダだけを扱う。
home=${home%/}
case $home in "" | "$HOME" | "$HOME/Library" | "$HOME/Library/Application Support" | "$HOME/Desktop" | "$HOME/Documents" | "$HOME/Downloads")
  echo "HereScribe のフォルダではありません: $home/" >&2; exit 2 ;;
esac
if [ -d "$home" ] && [ ! -f "$home/program/app/server.py" ] && [ ! -f "$home/venv/compiled" ] && [ ! -f "$home/config.toml" ] && [ -n "$(ls -A "$home")" ]; then
  echo "HereScribe のフォルダではありません: $home" >&2
  exit 2
fi

# config.toml の 1 行。書き方が読めなければ、空ではなく ? を返す。
setting() {
  local line
  line=$(grep -E "^[[:space:]]*$1[[:space:]]*=" "$home/config.toml" 2>/dev/null | tail -n 1)
  [ -n "$line" ] || return 0
  line=$(printf '%s\n' "$line" | sed -nE "s/^[^=]*=[[:space:]]*(\"([^\"\\]*)\"|'([^']*)')[[:space:]]*(#.*)?\$/=\2\3/p")
  [ -n "$line" ] || { echo "?"; return 0; }
  line=${line#=}
  case $line in "~/"*) line="$HOME/${line#\~/}" ;; esac
  printf '%s' "$line"
}
place() {  # 設定の名前、フォルダの名前
  local chosen
  chosen=$(setting "$1")
  case $chosen in
    "") printf '%s' "$home/$2" ;;
    /*) printf '%s' "$chosen/HereScribe-$2" ;;
    *) printf '?' ;;
  esac
}
size() {  # 合計を GB で
  local total=0 kb path
  for path in "$@"; do
    [ -e "$path" ] || continue
    kb=$(du -skx "$path" 2>/dev/null | cut -f1)
    total=$((total + ${kb:-0}))
  done
  echo $(((total + 524288) / 1048576))
}
read_json() { plutil -extract "$2" raw -o - "$home/$1" 2>/dev/null; }

data=$(place data_dir jobs)
models=$(place models_dir models)
audio=$(read_json audio.json folder)
case $audio in /*) ;; *) audio="" ;; esac
apps=()
for app in "$HOME/Applications/HereScribe.app" "$HOME/Desktop/HereScribe"; do
  if [ -e "$app" ] || [ -L "$app" ]; then apps+=("$app"); fi
done
engine=""
for app in "/Applications/Ollama.app" "$HOME/Applications/Ollama.app"; do
  if [ -z "$engine" ] && [ -d "${UNINSTALL_ROOT:-}$app" ]; then engine="${UNINSTALL_ROOT:-}$app"; fi
done
brain=$(launchctl getenv OLLAMA_MODELS 2>/dev/null)
case $brain in /*) ;; *) brain="$HOME/.ollama/models" ;; esac

if [ "$action" = --show ]; then
  if [ -d "$home/program" ] || [ -d "$home/venv" ] || [ ${#apps[@]} -gt 0 ]; then echo "installed=yes"; fi
  echo "size=$(size "$home/program" "$home/venv" "$home/python" "$home/bin" "$models")"
  echo "notes=$(find "$data" -mindepth 2 -maxdepth 2 -name meta.json 2>/dev/null | wc -l | tr -d ' ')"
  echo "data=$data"
  echo "audio=$audio"
  if [ -n "$engine" ]; then
    echo "ollama=$engine"
    echo "ollama_size=$(size "$engine" "$brain")"
    echo "ollama_models=$(cd "$brain/manifests" 2>/dev/null && find . -type f ! -name '.*' | awk -F/ '{print $(NF-1) ":" $NF}' | sort | paste -sd, - | sed 's/,/, /g')"
  fi
  exit 0
fi

left=()
erase() {  # 戻せない消し方。ノートと音声には使わない
  local path
  for path in "$@"; do
    [ -e "$path" ] || [ -L "$path" ] || continue
    rm -rf "$path" 2>/dev/null
    if [ -e "$path" ] || [ -L "$path" ]; then left+=("$path"); fi
  done
}
trash() {  # ゴミ箱に入れられなければ、消さずに残す
  local path
  for path in "$@"; do
    [ -e "$path" ] || continue
    osascript -l JavaScript -e 'ObjC.import("Foundation"); function run(a) { if (!$.NSFileManager.defaultManager.trashItemAtURLResultingItemURLError($.NSURL.fileURLWithPath(a[0]), null, null)) throw new Error("trash") }' "$path" >/dev/null 2>&1
    [ ! -e "$path" ] || left+=("$path")
  done
}
sweep() { rm -f "$1/.DS_Store" 2>/dev/null; rmdir "$1" 2>/dev/null; }

# 1. 終える。書きかけを残さないよう、終わるのを待つ
running() { ps -axo pid=,command= | awk -v a="$home/venv/" -v b="$home/python/" -v me=$$ '(index($0, a) || index($0, b)) && !/awk -v/ && $1 != me {print $1}'; }
server=$(ps -axo pid=,command= | awk -v a="$home/venv/" 'index($0, a) && /app\/server\.py/ && !/awk -v/ {print $1}')
[ -z "$server" ] || kill $server 2>/dev/null
for _ in $(seq 40); do [ -n "$server" ] && kill -0 $server 2>/dev/null || break; sleep 0.5; done
rest=$(running)
if [ -n "$rest" ]; then
  kill $rest 2>/dev/null
  sleep 2
  rest=$(running)
  [ -z "$rest" ] || kill -9 $rest 2>/dev/null
fi

# 2. ログインしたときの登録と、Ollama に効かせていた設定
for label in herescribe.login herescribe.ollama-no-disk-cache; do
  [ -e "$agents/$label.plist" ] || continue
  launchctl bootout "gui/$(id -u)/$label" 2>/dev/null
  [ "$label" = herescribe.login ] || launchctl unsetenv OLLAMA_KV_CACHE_DISK_SIZE 2>/dev/null
  erase "$agents/$label.plist"
done

# 3. メールのパスワード（キーチェーン）
account=$(read_json mail.json account)
[ -z "$account" ] || security delete-generic-password -s "local-transcribe-mail" -a "$account" >/dev/null 2>&1

# 4. ノートと音声
if [ -n "$notes" ]; then
  if [ "$data" = "?" ]; then left+=("$home/config.toml: data_dir"); else trash "$data"; fi
  if [ -n "$audio" ]; then
    root=$(dirname "$audio")
    case "$(basename "$audio")" in
      2_処理済 | 2_Processed)
        if [ "$(basename "$root")" = HereScribe ]; then
          trash "$root/2_処理済" "$root/1_未処理" "$root/2_Processed" "$root/1_Unprocessed"
          sweep "$root"
        fi ;;
      文字起こし済み | 音声ノート) trash "$audio" ;;
    esac
  fi
fi

# 5. Ollama
if [ -n "$ollama" ] && [ -n "$engine" ]; then
  pkill -U "$(id -u)" -x Ollama 2>/dev/null
  pkill -U "$(id -u)" -x ollama 2>/dev/null
  sleep 2
  erase "$engine" "$brain"
  [ "$brain" != "$HOME/.ollama/models" ] || erase "$HOME/.ollama"
fi

# 6. プログラムと音声認識のモデル
if [ "$models" = "?" ]; then left+=("$home/config.toml: models_dir"); else erase "$models"; fi
erase "$home"/{program,program.new,program.old,venv,venv.new,venv.old,python,bin/uv,cache,ollama,ollama.new,ollama.old} \
  "$home"/{lock,login,running,switching,update-failed,update.json,open.html,server.log,ollama.log,icon.ico,manifest.json,uv.zip,program.zip,ollama.zip}
sweep "$home/bin"
for app in "${apps[@]+"${apps[@]}"}"; do
  # デスクトップに同じ名前の、利用者のフォルダがあることもある
  if [ "$app" = "$HOME/Desktop/HereScribe" ] && [ ! -L "$app" ]; then continue; fi
  erase "$app"
done
if [ -n "$notes" ] && [ ${#left[@]} -eq 0 ]; then
  erase "$home"/{config.toml,audio.json,auto.json,dictionary.json,formats.json,keep.json,llm.json,llm.txt,mail.json,remote.json}
fi
sweep "$home"

for path in "${left[@]+"${left[@]}"}"; do echo "left=$path"; done
[ ${#left[@]} -eq 0 ]
