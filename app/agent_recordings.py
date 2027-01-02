"""AI エージェントの道具のうち、録音を渡して文字起こしを始め、進み具合を見るもの。"""

import os
import http.client
import json
import threading
import time
import unicodedata

import agent_materials
import audio_files
from agent_base import KEY, PROBLEMS, TERMS, Failed, all_terms, absolute, ask, find, listing, request, tool, view

WAIT = 45  # 1 回の返事を待たせる上限。MCP の側の時間切れより短くする。
UPLOAD_TIMEOUT = 3 * 3600
ENDED = ("done", "failed", "stopped")
sent = {}  # この入口から送った録音と、頼まれた条件。受け取り中は、一覧にまだ指紋がない
SECONDS = dict(
    type="integer",
    minimum=0,
    maximum=WAIT,
    default=0,
    description="Wait up to this many seconds for the work to finish before answering.",
)

TOOLS = [
    tool(
        "transcribe",
        "Transcribe an audio or video file on this Mac, with speaker separation. Starts the app if needed and "
        "checks any meeting materials before sending the recording. The work continues in the background.",
        dict(
            path=dict(type="string", description="Absolute path of the recording."),
            language=dict(type="string", enum=["ja", "en"], default="ja", description="Spoken language."),
            max_speakers=dict(type="integer", minimum=1, maximum=8, default=8),
            correct=dict(type="boolean", default=True, description="Correct the text with the local AI."),
            model=dict(type="string", maxLength=200, description="Installed local AI model for the correction. The one in the settings if omitted."),
            use_glossary=dict(type="boolean", default=True, description="Use the user's glossary too."),
            materials=dict(type="array", items=agent_materials.PATH,
                           description="Meeting materials for local AI spelling correction. Send absolute paths in order."),
            terms_file=dict(type="string", description="Absolute path of a UTF-8 .txt file with such terms, one per line: correct, or wrong → correct."),
            again=dict(type="boolean", default=False, description="Make another note of a recording that already has one."),
            terms=dict(
                TERMS,
                description="Extra names and terms for this recording that are likely to be misrecognized. The "
                "user's own glossary is applied as well; you do not need to ask for it.",
            ),
        ),
        ["path"],
    ),
    tool(
        "status",
        "Show progress for one recording, or all if id is omitted. excluded_private counts private sections left out of each document. "
        "Use wait_seconds 45 while work is running.",
        dict(id=KEY, wait_seconds=SECONDS),
        read_only=True,
    ),
]


def send(cookie, key, path, size, result):
    """別のスレッドで送る。成否は、頼んだ側が渡した result に入れる。"""
    try:
        with path.open("rb") as f:
            status, _ = request(
                cookie, "PUT", f"/jobs/{key}", f, {"Content-Length": str(size)}, UPLOAD_TIMEOUT
            )
        result["status"] = status
    except (OSError, http.client.HTTPException):
        result["status"] = 0
    # 断られた録音は、一覧に残さない。返事が途切れたときは、受け付けられたかもしれないので消さない。
    if result["status"] >= 400:
        try:
            request(cookie, "DELETE", f"/jobs/{key}")
        except (OSError, http.client.HTTPException):
            pass


def repeats(before, asked):
    """用語は、頼み直しでは省かれることがある。ほかの入口から頼んだものは、モデルや辞書まで指定していれば別の依頼とみなす。"""
    if not before:
        return asked[4] == (None, True) and not asked[5]
    return before[2][:3] == asked[:3] and before[2][4:] == asked[4:] and asked[3] in ([], before[2][3])


def alike(name):
    """同じファイルの名前か。Mac は濁点を別の文字で持つことがあり、Windows は大文字と小文字を区別しない。"""
    return os.path.normcase(unicodedata.normalize("NFC", name))


def same_request(j, path, asked):
    """いま処理している録音を、同じ条件で頼み直したものか。名前と大きさが同じだけの、別の録音を取り違えない。"""
    if j["kind"] != "speech" or j.get("language", "ja") != asked[0] or j.get("asked") != list(asked[1:3]) or not repeats(sent.get(j["id"]), asked):
        return False
    if j.get("audioFingerprint"):
        return audio_files.fingerprint(path) == j["audioFingerprint"]
    return j["id"] in sent and sent[j["id"]][:2] == (os.path.normcase(path), audio_files.identity(path))


def transcribe(cookie, path, language="ja", max_speakers=8, correct=True, terms=(), model=None, use_glossary=True, terms_file=None, again=False, materials=()):
    terms = all_terms(terms, terms_file)
    path = absolute(path)
    if path.suffix.lower().lstrip(".") not in {f.lstrip(".") for f in audio_files.FORMATS}:
        raise Failed("This file format is not supported.")
    if not path.is_file():
        raise Failed("The file was not found.")
    size, now = path.stat().st_size, listing(cookie)
    if model and model not in now["settings"]["models"]:
        raise Failed("This model is not installed. settings shows the installed ones.")
    chosen = (model, use_glossary)
    model = (model or now["settings"]["defaultModel"]) if correct else None
    files = [agent_materials.source(name, i) for i, name in enumerate(materials, 1)]
    signature = [(os.path.normcase(file), identity) for file, identity in files]
    asked = (language, max_speakers, bool(model), list(terms), chosen, signature)
    for j in now["items"]:  # 時間切れのあとの頼み直しで、同じ録音を二重に処理しない。
        if (alike(j["name"]), j["size"]) == (alike(path.name), size) and j["state"] not in ENDED and same_request(j, path, asked):
            if j["id"] not in sent and agent_materials.items(cookie, j["id"]):
                continue  # ほかの入口から付けた資料を、資料なしの依頼と取り違えない
            return dict(view(j), note="This recording is already being processed.")
    mine = audio_files.fingerprint(path)
    same = [j["id"] for j in now["items"] if j.get("hasText") and mine in (j.get("audioFingerprint"), j.get("extractedFingerprint"))]
    if same and not again:
        raise Failed(f"This recording already has a note: {', '.join(same)}. Use that one, or give again to make another.")
    data = dict(
        name=path.name,
        size=size,
        language=language,
        maxSpeakers=max_speakers,
        corrector=model,
        terms=[[t.get("wrong", ""), t["correct"]] for t in terms],
        dictionary=use_glossary,
    )
    mark = audio_files.identity(path)
    key = json.loads(ask(cookie, "POST", "/jobs", data))["id"]
    # 資料を断られた段階では、まだ録音は送っていない。この登録だけを片付ける。
    try:
        for i, (file, identity) in enumerate(files, 1):
            agent_materials.upload(cookie, key, i, file, identity)
    except Exception:
        try:
            ask(cookie, "DELETE", f"/jobs/{key}")
        except (Failed, OSError, http.client.HTTPException):
            pass  # 接続が切れた場合は受付が放置登録を回収する
        raise
    sent[key] = (os.path.normcase(path), mark, asked)
    result = dict(status=0)
    thread = threading.Thread(target=send, args=(cookie, key, path, size, result))
    thread.start()
    thread.join(WAIT)
    if thread.is_alive():
        return dict(id=key, state="receiving", ai_correction=bool(model))
    status = result["status"]
    if not status:
        return dict(id=key, state="unknown", note="The connection was lost while sending. Check status with this id before sending again.")
    if not 200 <= status < 300:
        raise Failed(PROBLEMS.get(status, "The app could not receive the file."))
    return dict(view(find(cookie, key)), ai_correction=bool(model))


def status(cookie, id=None, wait_seconds=0):
    until = time.monotonic() + min(wait_seconds, WAIT)
    while True:
        rows = [find(cookie, id)] if id else listing(cookie)["items"]
        if all(j["state"] in ENDED and not j.get("documentsLeft") for j in rows) or time.monotonic() >= until:
            break
        time.sleep(1)
    sizes = {r["id"]: r["bytes"] for r in json.loads(ask(cookie, "GET", "/sounds"))["rows"]}
    shown = [dict(view(j), **(dict(audio_bytes=sizes[j["id"]]) if j["id"] in sizes else {})) for j in rows]
    return shown[0] if id else dict(recordings=shown)


HANDLERS = {t["name"]: globals()[t["name"]] for t in TOOLS}
