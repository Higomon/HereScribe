"""認識器 1 つで断片を文字にする。asr.py から別プロセスで呼ばれる。

  python asr_engine.py 認識器 モデルの場所 断片の場所 出力.json 言語（ja / en）
"""

import json
from pathlib import Path
import sys
import traceback

sys.path.insert(0, str(Path(__file__).resolve().parent))
import engines
import system


def recognize(run, wavs):
    """（文字の一覧, 失敗した断片）。まとめて渡して失敗したら 1 つずつやり直し、1 断片の失敗で全体を止めない。"""
    try:
        texts = [text.strip() for text in run(wavs)]
        if len(texts) != len(wavs):
            raise ValueError
        return texts, []
    except Exception:
        traceback.print_exc(limit=-3)
    if len(wavs) == 1:
        return [""], wavs
    rows = [recognize(run, [wav]) for wav in wavs]
    return [texts[0] for texts, _ in rows], [wav for _, failed in rows for wav in failed]


def main():
    name, model, folder, out = sys.argv[1], sys.argv[2], Path(sys.argv[3]), Path(sys.argv[4])
    if not Path(model).is_dir():
        raise SystemExit(f"モデルがありません: {model}")
    run, count = engines.load(name, model, sys.argv[5])
    wavs = sorted(folder.glob("*.wav"))
    if count > 1:  # 長さをそろえてまとめると、むだな計算が減る
        wavs.sort(key=lambda wav: -wav.stat().st_size)
    texts, failed = {}, []
    for i in range(0, len(wavs), count):
        group = wavs[i : i + count]
        found, missed = recognize(run, group)
        texts.update(zip((wav.stem for wav in group), found))
        failed.extend(wav.stem for wav in missed)
        print(f"done {len(texts)}", flush=True)
    pending = out.with_suffix(".tmp")
    pending.write_text(json.dumps(dict(texts=texts, failed=len(failed), missed=failed), ensure_ascii=False))
    system.swap(pending, out)


if __name__ == "__main__":
    main()
