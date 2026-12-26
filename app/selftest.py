"""読み上げの声で短い音声を作り、本物の処理を最後まで通す。人の録音は使わない。"""

import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile

sys.path.insert(0, str(Path(__file__).resolve().parent))
import config
import ollama
import setup_ollama
import system

# 日本語の声が入っていない PC では、英語で確かめる。
SPEECH = dict(
    ja=("来週の打ち合わせは、水曜日の午後三時から始めます。資料は前の日までに送ってください。", ("打ち合わせ", "水曜", "資料")),
    en=("The next meeting starts on Wednesday at three. Please send the documents the day before.", ("meeting", "Wednesday", "documents")),
)


def main():
    os.umask(0o077)
    system.prepare()
    setup_ollama.wake()
    model = ollama.default()
    with tempfile.TemporaryDirectory(dir=config.HOME) as tmp:
        folder = Path(tmp)
        speech = folder / "speech"
        for language, (text, words) in SPEECH.items():
            if system.say(text, language, speech):
                break
        else:
            print("読み上げの声がないため、確認をとばしました。")
            return
        speech.rename(folder / "source")
        meta = dict(name="test.aiff", maxSpeakers=1, corrector=model, language=language)
        (folder / "meta.json").write_text(json.dumps(meta))
        env = dict(os.environ, HF_HUB_OFFLINE="1", HERESCRIBE_HOME=str(config.HOME))
        worker = Path(__file__).with_name("worker.py")
        done = subprocess.run(
            [*system.PYTHON, str(worker), "speech"],
            cwd=folder,
            env=env,
            capture_output=True,
            text=True,
            timeout=1200,
        )
        result = folder / "result"
        text = result.read_text() if result.is_file() else ""
        if done.returncode or not any(word in text for word in words):
            print(done.stderr[-3000:], file=sys.stderr)
            raise SystemExit("動作の確認に失敗しました。上の記録を確かめてください。")
        problems = [line for line in text.splitlines() if line.startswith("※") and "失敗" in line]
        used = json.loads((folder / "quality").read_text())[0]
    if problems or used != model:
        raise SystemExit("一部が動いていません: " + "".join(problems or ["AI による校正"]))
    print("文字起こし: 動きました")
    print("AI による校正と文書作成: " + (f"使えます（{model}）" if model else "使えません（モデルなし）"))


if __name__ == "__main__":
    main()
