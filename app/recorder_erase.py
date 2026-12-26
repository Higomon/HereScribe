"""レコーダーの原本は、取り込んだ音声と照合してから消す。"""

import contextlib
import subprocess
import time

import audio_files
import audio_place
import jobs

NO_ERASE = "レコーダーの録音を削除できません。書き込み禁止になっていないか確かめてください。"
erasing = {}  # 識別子 → 削除できなかったレコーダーを、次に試す時刻


@contextlib.contextmanager
def originals(group):
    """結合後の音声とは指紋が違うので、原本ごとに控える。"""
    fingerprints = {}
    if len(group) > 1:
        identities = {m: audio_files.identity(p) for m, p, _, _ in group}
        fingerprints = {m: audio_files.fingerprint(p, jobs.shutdown) for m, p, _, _ in group}
    yield fingerprints
    if fingerprints and any(audio_files.identity(p) != identities[m] for m, p, _, _ in group):
        fingerprints.clear()  # 結合中に変わった原本は消さない


def remember(entry, mark, fingerprints, state):
    if entry["job"] and state.get("erase"):
        entry["erase"] = True
    if mark in fingerprints:
        entry["fingerprint"] = fingerprints[mark]


def cancel(state):
    # 保存に失敗しても、この起動中は削除を止める。
    state["erase"] = False
    for r in state["recorders"]:
        for entry in r.get("log", {}).values():
            entry.pop("erase", None)


def safe(j):
    """文字起こしと、取り込んだ音声が手元にあるか。"""
    kept = audio_place.find(j, jobs.directory(j))
    if audio_place.state["folder"] and not j.get("audioAt") or not kept.is_file():
        return False
    if not (jobs.directory(j) / "result").is_file() or not j.get("duration"):
        return False
    try:
        expected = j.get("extractedFingerprint") or j.get("audioFingerprint")
        seconds = audio_files.duration(kept)
        return bool(expected and seconds and abs(seconds - j["duration"]) <= 2
                    and audio_files.fingerprint(kept, jobs.shutdown) == expected)
    except (OSError, ValueError, subprocess.SubprocessError):
        return False


def erase(state, lock, *, places, recordings, still, in_use, glances, problems, retry, save):
    """文字起こしの終わった録音を、レコーダーから消す。

    オンにした後に取り込んだものだけ。印（場所・大きさ・日時）と中身が取り込んだときと同じで、手元に音声があるときに限る。
    """
    with lock:
        found = places()
        work = [
            (r, found[r["id"]], {m: e["job"] for m, e in r.get("log", {}).items() if e.get("erase")})
            for r in state["recorders"]
            if state.get("erase") and r["id"] in found and time.monotonic() >= erasing.get(r["id"], 0)
        ]
    for recorder, mount, marks in work:
        with jobs.lock:
            notes = {m: jobs.items.get(key) for m, key in marks.items()}
            gone = [m for m, j in notes.items() if not j or j["state"] == "deleting" or j.get("audioDeleted")]
            ready = {m: j for m, j in notes.items() if m not in gone and audio_place.heard(j)}
        if not gone and not ready:
            continue
        try:
            there = {row[0]: row[1] for row in recordings(mount)} if ready else {}
            checked = {}  # 分割録音の保存済みの音声は、変わらない限り一度だけ照合する。
            for mark, j in ready.items():
                path = there.get(mark)
                if path:
                    entry = recorder.get("log", {}).get(mark, {})
                    expected = entry.get("fingerprint") if j.get("parts") else j.get("audioFingerprint")
                    kept = audio_place.find(j, jobs.directory(j))
                    if not kept.is_file() or kept.is_symlink():
                        continue
                    copy = audio_files.identity(kept)
                    key = (j["id"], kept, copy)
                    if key not in checked:
                        checked[key] = safe(j)
                    if not checked[key]:
                        continue
                    original = audio_files.identity(path)
                    if not expected or audio_files.fingerprint(path, jobs.shutdown) != expected:
                        gone.append(mark)
                        continue
                    with jobs.lock, lock:
                        if (jobs.shutdown.is_set() or not state.get("erase") or not in_use(recorder)
                                or recorder.get("log", {}).get(mark) is not entry or not entry.get("erase")
                                or jobs.items.get(j["id"]) is not j or not audio_place.heard(j) or j.get("audioDeleted")
                                or kept != audio_place.find(j, jobs.directory(j)) or not kept.is_file()
                                or not (jobs.directory(j) / "result").is_file() or kept.is_symlink()
                                or not still(recorder, mount) or kept.samefile(path) or path.is_symlink()
                                or copy != audio_files.identity(kept) or original != audio_files.identity(path)):
                            continue
                        path.unlink()
                    glances.pop(mount, None)
                gone.append(mark)
            if problems["recorder"] == NO_ERASE:
                problems["recorder"] = ""
        except (OSError, ValueError):
            if mount.exists():
                problems["recorder"] = NO_ERASE
            erasing[recorder["id"]] = time.monotonic() + retry
        with lock:
            for mark in gone:
                recorder.get("log", {}).get(mark, {}).pop("erase", None)
            if gone:
                save()
