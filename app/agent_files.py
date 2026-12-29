"""AI エージェントの道具のうち、音声とノートを、ファイルに保存し、インポートするもの。

ファイル名はノートの題名から付くので、返事に含めない。
"""

import http.client
import json
from pathlib import Path
import time

import audio_files
import connect
import note_bundle
from agent_base import KEY, PROBLEMS, Failed, absolute, ask, find, local, request, tool, write_new

FOLDER = dict(type="string", description="Absolute path of an existing folder that does not sync to a cloud service.")
CLEAR_WAIT = 40  # 声を強調した音ができるのを待つ秒数
SEND_TIMEOUT = 3600
UNNAMED = "The file name starts with the title of the note, which is not shown here."

TOOLS = [
    tool(
        "save_audio",
        "Save the audio of a note as a file: original, or clear (voices made easier to hear). clear can take a "
        "while the first time; call again if it is not ready.",
        dict(id=KEY, folder=FOLDER, version=dict(type="string", enum=["original", "clear"], default="clear")),
        ["id", "folder"],
    ),
    tool(
        "save_markdown",
        "Save the current transcript as Markdown with YAML metadata, timestamps, speakers and citation IDs. "
        "Find a citation again with search_notes. Never open the exported file.",
        dict(id=KEY, folder=FOLDER),
        ["id", "folder"],
    ),
    tool(
        "save_note_file",
        "Save one note as a .herescribe file that HereScribe can import on this or another computer, with its audio or "
        "without. For all notes at once use backup.",
        dict(id=KEY, folder=FOLDER, include_audio=dict(type="boolean", default=True)),
        ["id", "folder"],
    ),
    tool(
        "import_note_file",
        "Import a .herescribe file, with its audio if it has any. For a backup of all notes (zip) use backup.",
        dict(path=dict(type="string", description="Absolute path of the file.")),
        ["path"],
    ),
]


def fetch(cookie, id, kind, out, expected=None):
    """音声を、全体をメモリに読まずに写す。expected があれば、指紋も確かめる。"""
    conn = http.client.HTTPConnection(connect.HOST, timeout=600)
    try:
        conn.request("GET", f"/jobs/{id}/{kind}", headers={"X-Voice": "1", "Cookie": cookie})
        answer = conn.getresponse()
        if answer.status != 200:
            raise Failed(PROBLEMS.get(answer.status, "The audio could not be read."), answer.status)
        try:
            audio_files.copy_sound(answer, out, int(answer.getheader("Content-Length")), expected)
        except (ValueError, http.client.IncompleteRead):
            raise Failed("The audio does not match the note, or could not be read completely. Nothing was saved.") from None
    finally:
        conn.close()


def save_audio(cookie, id, folder, version="clear"):
    folder, j = local(folder), find(cookie, id)
    if not j.get("hasAudio"):
        raise Failed("This note has no audio.")
    if version == "clear" and j.get("clear") != "ready":
        if j.get("clear") == "none":
            raise Failed("The clear version cannot be made for this note. Save the original instead.")
        ask(cookie, "POST", f"/jobs/{id}/clear", {})
        until = time.monotonic() + CLEAR_WAIT
        while (j := find(cookie, id)).get("clear") != "ready":
            if j.get("clear") == "none":
                raise Failed("The clear version could not be made.")
            if time.monotonic() > until:
                return dict(ready=False, percent=j.get("clear") or 0, note="Being prepared. Call save_audio again in a few minutes.")
            time.sleep(1)
    suffix = ".m4a" if version == "clear" else ".mp3" if j.get("extractedFingerprint") else Path(j["name"]).suffix
    write_new(folder, Path(j["name"]).stem + suffix, lambda out: fetch(cookie, id, "clear" if version == "clear" else "audio", out))
    return dict(ready=True, folder=str(folder), type=suffix, note=UNNAMED)


def save_markdown(cookie, id, folder):
    place = local(folder)
    data = ask(cookie, "GET", f"/jobs/{id}/markdown")
    path = write_new(place, f"HereScribe-{id}.md", lambda out: out.write(data))
    return dict(path=str(path))


def save_note_file(cookie, id, folder, include_audio=True):
    folder, j = local(folder), find(cookie, id)
    mark = audio_files.expected_sound(j) if j.get("hasAudio") else None
    if include_audio and not mark:
        raise Failed("This note has no audio that can be saved with it. Use include_audio false.")
    version = json.loads(ask(cookie, "GET", f"/jobs/{id}/note"))["version"]
    status, data = request(cookie, "GET", f"/jobs/{id}/backup", headers={"X-Note-Version": version})
    if status != 200:
        raise Failed({409: PROBLEMS[409], 413: PROBLEMS[413]}.get(status, "The note could not be saved."), status)

    def write(out):
        out.write(note_bundle.head(data) if include_audio else data)
        if include_audio:
            fetch(cookie, id, "audio", out, mark)

    ending = "" if not include_audio else "_with audio" if j["language"] == "en" else "_音声付き"
    write_new(folder, f"{Path(j['name']).stem}{ending}.herescribe", write)
    return dict(folder=str(folder), with_audio=include_audio, note=UNNAMED)


def import_note_file(cookie, path):
    path = absolute(path)
    if not path.is_file():
        raise Failed("The file was not found.")
    with path.open("rb") as f:
        try:
            data, offset, length, _ = note_bundle.read(f, path.stat().st_size)
        except (ValueError, KeyError, TypeError, AttributeError):
            raise Failed("This is not a note file, or it is damaged.") from None
        status, answer = request(cookie, "POST", "/jobs/import", data)
        if status not in (200, 201):
            raise Failed("This is not a note file, or it is damaged." if status in (400, 422) else PROBLEMS.get(status, "The note could not be imported."), status)
        key, sound = json.loads(answer)["id"], 0
        if length:
            f.seek(offset)
            try:
                sound, _ = request(cookie, "PUT", f"/jobs/{key}/sound", f, {"Content-Length": str(length)}, SEND_TIMEOUT)
            except (OSError, http.client.HTTPException):
                sound = 0
    done = dict(id=key, with_audio=sound == 200)
    if length and sound != 200:
        done["problem"] = "The note was imported without its audio. To try again, delete this note first. " + PROBLEMS.get(sound, "")
    return done


HANDLERS = {t["name"]: globals()[t["name"]] for t in TOOLS}
