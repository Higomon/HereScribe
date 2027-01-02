"""1 件の処理。jobs.py が、その仕事のフォルダで起動する。

利用者に見せる失敗の理由は error に、技術的な記録は log-speech・log-minutes に残す。本文は log に書かない。
"""

import contextlib
import json
import os
from pathlib import Path
import subprocess
import sys
import time
import traceback

sys.path.insert(0, str(Path(__file__).resolve().parent))
import asr
import audio_files
import dropped
import formats
import material_marks
from material_store import Materials
import note_store
import ollama
import redo as again
import reports
import resources
import system
import titles
import terms

# Parakeet は日本語専用のモデルなので、英語では使わない。
ENGINES = dict(ja=("wl", "qa", "pk"), en=("wl", "qa"))
folder = Path.cwd()
work = folder / "work"
started = time.time()


def report(stage, percent):
    percent = min(int(percent), 99)
    spent = time.time() - started
    eta = None
    if percent >= 10 and spent >= 20:
        eta = time.time() + spent * (100 - percent) / percent
    pending = folder / "progress.tmp"
    pending.write_text(json.dumps([stage, percent, eta]))
    system.swap(pending, folder / "progress")


def save(name, text):
    pending = work / "out"
    pending.write_text(text)
    system.swap(pending, folder / name)


def correct(result, model, progress, glossary, percent, near=None):
    files = Materials(folder)
    try:
        words = files.prepare(model, lambda n, total: report("資料を読んでいます", percent))
    except OSError:
        words = []
    if words:
        try:
            corrected = asr.correct(result, model, progress, glossary, near, material_terms=words)
        except ollama.OllamaError:
            # 手元のモデルと確認できなくなった。再送しない。
            files.unused()
            model = None
        except Exception:
            # 資料の読みの判定が失敗しても、通常の校正は残す。
            files.unused()
        else:
            if corrected["uncorrected"] == len(corrected["chunks"]):
                files.unused()
            return corrected
    return asr.correct(result, model, progress, glossary, near)


def speech():
    meta = json.loads((folder / "meta.json").read_text())
    dictionary = folder / "terms"
    glossary = terms.parse(dictionary.read_bytes()) if dictionary.is_file() else None
    model = meta.get("corrector")
    if model:
        try:
            ollama.ensure_local(model)
        except ollama.OllamaError as exc:
            # 校正できないだけで文字起こしは止めない。本文は送らない。
            print("校正なしで続けます:", exc, file=sys.stderr, flush=True)
            model = None
    language = meta.get("language", "ja")
    engines = ENGINES[language] if model else ENGINES[language][:1]
    recognized = 33 if model else 75

    def progress(stage, done, total):
        part = done / max(total, 1)
        if stage == "校正":
            percent = recognized + (85 - recognized) * part
        elif stage.startswith("認識"):
            index = next(i for i, n in enumerate(engines) if asr.LABELS[n] in stage)
            percent = 3 + (recognized - 3) * (index + part) / len(engines)
        else:
            percent = 1
        report(stage, percent)

    source = Path(os.environ.get("HERESCRIBE_AUDIO", folder / "source"))
    # 空きがあれば、話者の判定を裏で先に進める。結果は work/voices に入る。
    early = detect_early(meta.get("maxSpeakers", 8)) if resources.overlap(model) else None
    ollama.release(model)
    try:
        result = asr.recognize(source, work, engines, progress, language, review=True)
        result = correct(result, model, progress, glossary, recognized)
        # 雑音の候補をすべて除いたとき、空のノートで取り込みを完了させない。
        if not any(c["text"].strip() for c in result["chunks"]):
            raise asr.PipelineError(asr.NO_VOICE)
    except BaseException:
        if early:
            early.kill()
        raise
    text = asr.render(result, time.strftime("%Y-%m-%d %H:%M"))
    timings = [[c["start"], c["end"]] for c in result["chunks"] if c["text"]]
    save("timings", json.dumps(timings))
    save("doubts", json.dumps(dropped.note(result["chunks"]), ensure_ascii=False))
    marks = material_marks.collect(result["chunks"])
    if marks or (folder / "material_changes").exists():
        save("material_changes", json.dumps(marks, ensure_ascii=False))
    report("話者を分けています", 85)
    if early:
        early.wait()  # 失敗していれば work/voices が無く、このあと普通に判定する
    ollama.release(model)
    warning = add_speakers(text, timings, meta)
    text += warning
    save("quality", json.dumps(dict(model=result.get("model", model), missed=result["uncorrected"], total=len(result["chunks"]),
                                    unheard=len(result.get("unheard", ())), speakers=not warning, failed=result["failed_engines"])))
    if Path(meta["name"]).suffix.lower() == ".wav":
        report("再生用MP3を作成中", 99)
        audio_files.prepare_playback(source, work)
    if meta.get("titled"):
        report("ノートの名前を作成中", 99)
        save("title", make_title(meta, model, spoken(result["chunks"]), language))
    save("result", text)


def spoken(chunks):
    """題名の材料。誤認識の印がある所は、ほかに本文があれば使わない。"""
    sure = [c["text"] for c in chunks if c["text"].strip() and not c.get("review")]
    return "\n".join(sure or [c["text"] for c in chunks])


def make_title(meta, model, body, language):
    """AI がなければ日付だけ。題名のために文字起こしを失敗にはしない。"""
    side = words = ""
    try:
        model = model or ollama.default()
        if model:
            ollama.ensure_local(model)
            side, words = titles.think(model, body, language)
    except ollama.OllamaError as exc:
        print("題名:", exc, file=sys.stderr, flush=True)
    return titles.compose(meta.get("recorded") or meta["created"], side, words, language)


def redo():
    """選んだ区間だけを、今の辞書でやり直す。本文は変えず、案を残す。"""
    meta = json.loads((folder / "meta.json").read_text())
    dictionary = folder / "terms"
    glossary = terms.parse(dictionary.read_bytes()) if dictionary.is_file() else None
    model = meta.get("redoModel")
    if model:
        ollama.ensure_local(model)
    language = meta.get("language", "ja")
    engines = ENGINES[language] if model else ENGINES[language][:1]

    def progress(stage, done, total):
        part = done / max(total, 1)
        if stage == "校正":
            return report(stage, 60 + 39 * part)
        index = next((i for i, n in enumerate(engines) if asr.LABELS[n] in stage), None)
        report(stage, 1 if index is None else 3 + 57 * (index + part) / len(engines))

    ollama.release(model)
    rows = again.run(
        folder,
        meta,
        lambda pieces: asr.recognize(Path(os.environ["HERESCRIBE_AUDIO"]), work, engines, progress, language, pieces),
        lambda found, near: correct(found, model, progress, glossary, 60, near),
    )
    save("redo", json.dumps(rows, ensure_ascii=False))


def english_parts(parts):
    """話者の名前を英語にし、文の切れ目に残った空白を落とす。"""
    for p in parts:
        p["speaker"] = p["speaker"].replace("話者不明", "Unknown speaker").replace("話者", "Speaker ")
        text = p["original"].lstrip()
        cut = len(p["original"]) - len(text)
        p["original"] = text.rstrip()
        if p.get("cues"):
            size = len(p["original"])
            p["cues"] = [[k - cut, a, b] for k, a, b in p["cues"] if 0 < k - cut <= size]


SPEAKERS = [*system.PYTHON, str(Path(__file__).with_name("speakers.py"))]


def detect_early(cap):
    process = subprocess.Popen(SPEAKERS + ["detect"], stdin=subprocess.PIPE)
    with contextlib.suppress(OSError):
        process.stdin.write(json.dumps(cap).encode())
        process.stdin.close()
    return process


def find_speakers(*question):
    question += (None,) * (5 - len(question))
    raw = subprocess.check_output(
        SPEAKERS,
        input=json.dumps(question).encode(),
        timeout=12 * 3600,
    )
    return json.loads(raw)


def voices():
    """人数を決めて、話者だけを判定し直す。本文は変えない。"""
    meta = json.loads((folder / "meta.json").read_text())
    report("話者を分けています", 0)
    old = note_store.read(folder)["parts"]
    end = meta.get("duration") or old[-1]["start"] + 30
    blocks = [[p["start"], p["end"] if p["end"] is not None else end, p["original"]] for p in old]
    whole = [i for i, p in enumerate(old) if p["text"] != p["original"]]  # 書き直した区間は分けない
    language = meta.get("language", "ja")
    try:
        parts = find_speakers(blocks, None, language, meta["voices"], whole)
        if "".join(p["original"] for p in parts) != "".join(b[2] for b in blocks):
            raise ValueError("本文が一致しません")
    except (OSError, ValueError, KeyError, TypeError, subprocess.SubprocessError) as exc:
        raise asr.PipelineError("話者を分け直せませんでした。ノートは元のままです。") from exc
    if language == "en":
        english_parts(parts)
    for p in parts:
        before = old[p["from"]]
        if p["from"] in whole:
            p["text"] = before["text"]
        if not p.get("cues") and p["original"] == before["original"]:
            p["cues"] = before.get("cues")
    save("voices", json.dumps(parts, ensure_ascii=False))


def add_speakers(text, timings, meta):
    """失敗しても本文は残す。戻り値は本文の末尾に足す注意書き。"""
    language = meta.get("language", "ja")
    (folder / "speakers").unlink(missing_ok=True)
    try:
        blocks = [[p["start"], p["end"], p["original"]] for p in note_store.blocks(text, timings)[0]]
        parts = find_speakers(blocks, meta.get("maxSpeakers", 8), language)
        if not parts or "".join(p["original"] for p in parts) != "".join(b[2] for b in blocks):
            raise ValueError("本文が一致しません")
        if language == "en":
            english_parts(parts)
        save("speakers", json.dumps(parts, ensure_ascii=False))
        return ""
    except (OSError, ValueError, KeyError, TypeError, subprocess.SubprocessError) as exc:
        print("話者分離:", type(exc).__name__, file=sys.stderr, flush=True)
        if language == "en":
            return "* Speaker separation failed. Only the text was saved.\n"
        return "※ 話者分離に失敗しました。本文のみ保存しました。\n"


def sort_talk(options, language, *, followed_by_document=False, resort=True):
    """片側だけの文書は今ある印を使い、仕分けを頼まれたときだけ基準を替える。"""
    note = note_store.read(folder)
    parts = note["parts"]
    if not any(p["text"].strip() for p in parts):
        raise ollama.OllamaError("本文が空のため、文書を作れません。")
    if not followed_by_document or not any(p.get("tag") for p in parts):
        if not resort:
            raise ollama.OllamaError("本文が変わり、仕分けの作り直しが必要です。もう一度、文書を作ってください。")
        tag_parts(note, options, language, followed_by_document)
    files = reports.split_files(parts, language=language)
    # 作業中は前の仕分けを使えるようにし、一覧を最後に確定する。
    staged = work / "sorted"
    staged.mkdir(mode=system.PRIVATE)
    for kind, text in files.items():
        save(staged / kind, text)


def tag_parts(note, options, language, followed_by_document):
    def progress(stage, percent):
        report(stage, percent // 3 if followed_by_document else percent)

    rule = reports.tag_rule(options, language)
    parts = note["parts"]
    changed = note.get("tagRule") != rule
    rows = [dict(p, tag=None) if changed and p.get("aiTag") else p for p in parts]
    if all(p.get("tag") for p in rows):
        return
    marks = reports.sort_parts(rows, options, progress, language)
    for part, row, mark in zip(parts, rows, marks, strict=True):
        if not row.get("tag"):
            note_store.set_tags(part, mark, part.get("handTag"))
    if "version" in note and not note_store.save_tags(folder, note, rule):
        raise ollama.OllamaError("本文が変わり、仕分けの作り直しが必要です。もう一度、文書を作ってください。")


def sorted_talk(meta, options, language):
    """仕分けのある場所。本文が変わっていればタブも作り直す。"""
    sorted_at = meta.get("records", {}).get(reports.SPLIT, {}).get("version")
    if sorted_at != meta.get("minutesVersion", "0") or not (folder / reports.SPLIT).is_file():
        sort_talk(dict(formats.find(reports.SPLIT, language), model=options["model"]), language,
                  followed_by_document=True, resort=not sorted_at or meta.get("resort", True))
    return work / "sorted" if (work / "sorted" / reports.SPLIT).is_file() else folder


def cautioned(body, language, parts=None):
    """咳などを拾ったかもしれない発言を、合意や回答として文書に書かせない。"""
    doubts = folder / "doubts"
    if parts is None:
        parts = note_store.read(folder)["parts"]
    rows = json.loads(doubts.read_text()) if doubts.is_file() else []
    return reports.caution(body, parts, dropped.unsure(rows, parts), language)


def document(body, options, language, sorted_now=False, parts=None):
    # 仕分けから続けて作るときは残りの進捗を使う。再整理でも表示を戻さない。
    start = 33 if sorted_now else 0
    last = start

    def progress(stage, percent):
        nonlocal last
        last = max(last, start + (100 - start) * percent // 100)
        report(stage, last)

    return reports.generate(cautioned(body, language, parts), options, progress, language,
                            materials=Materials(folder).pages())


def one_side(meta, options, language):
    """片方の発言だけから作る。"""
    source = sorted_talk(meta, options, language)
    talk = source / options["source"]
    target = (source if reports.needs_split(options["kind"]) else folder) / options["kind"]
    if not talk.is_file():
        return save(target, reports.nothing(options["source"], language))
    made = document(talk.read_text(), options, language, sorted_now=source != folder)
    save(target, made + (reports.left_out(language) if (source / reports.UNSURE).is_file() else ""))


def minutes():
    meta = json.loads((folder / "meta.json").read_text())
    options = reports.settings(meta["report"])
    ollama.ensure_local(options["model"])
    language = meta.get("language", "ja")
    if options["kind"] == reports.SPLIT:
        return sort_talk(options, language)
    if options.get("source"):
        return one_side(meta, options, language)
    kind = options["kind"]
    if kind not in ("minutes", "meeting"):
        return save(kind, document(note_store.transcript(folder, footer=False), options, language))
    parts = note_store.read(folder)["parts"]
    if any(p.get("tag") for p in parts):
        kept = [p for p in parts if p.get("tag") != "private"]
        excluded = len(parts) - len(kept)
        save(work / "excluded", str(excluded))
        if not kept:
            return save(kind, reports.nothing("business", language))
        if excluded:
            options["filtered"] = True
        parts = kept
    body = note_store.text(dict(parts=parts), footer=False)
    save(kind, document(body, options, language, parts=parts))


def main():
    os.umask(0o077)
    work.mkdir(mode=system.PRIVATE)
    (folder / "error").unlink(missing_ok=True)
    try:
        {"speech": speech, "minutes": minutes, "voices": voices, "redo": redo}[sys.argv[1]]()
    except (asr.PipelineError, ollama.OllamaError) as exc:
        (folder / "error").write_text(str(exc))
        print(type(exc).__name__, exc, file=sys.stderr, flush=True)
        sys.exit(3)
    except MemoryError:
        (folder / "error").write_text("メモリが足りません。ほかのアプリを終了して再試行してください。")
        sys.exit(3)
    except Exception as exc:
        if sys.argv[1] == "minutes":
            # 例外の文、ソースの行、変数の値は記録に出さない。
            frames = traceback.StackSummary.extract(traceback.walk_tb(exc.__traceback__), limit=-6, lookup_lines=False)
            for frame in frames:
                print(f"{Path(frame.filename).name}:{frame.lineno} {frame.name}", file=sys.stderr, flush=True)
        else:
            traceback.print_exc(limit=-6)
        sys.exit(1)


if __name__ == "__main__":
    main()
