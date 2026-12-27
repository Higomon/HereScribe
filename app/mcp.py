"""AI エージェントから使う入口（MCP、標準入出力）。

動いているHereScribeに頼むだけで、待ち受けは増やさない。
本文と文書は返事に含めない。返事は AI の提供元に送られるため、Mac の中のファイルに保存して場所だけを返す。
"""

import hashlib
import http.client
import json
from pathlib import Path
import re
import subprocess
import sys
import threading
import time

sys.path.insert(0, str(Path(__file__).resolve().parent))
import audio_files
import config
import connect
import jobs
import note_store
import reports
import system

VERSIONS = ("2025-11-25", "2025-06-18", "2025-03-26", "2024-11-05")
WAIT = 45  # 1 回の返事を待たせる上限。MCP の側の時間切れより短くする。
UPLOAD_TIMEOUT = 3 * 3600
ENDED = ("done", "failed", "stopped")
sent = {}  # この入口から送った録音と、頼まれた条件。受け取り中は、一覧にまだ指紋がない
KEY = dict(type="string", pattern="^[a-f0-9]{32}$", description="The id returned by transcribe.")
SECONDS = dict(
    type="integer",
    minimum=0,
    maximum=WAIT,
    default=0,
    description="Wait up to this many seconds for the work to finish before answering.",
)
INSTRUCTIONS = (
    "HereScribe transcribes recordings on this Mac. Call transcribe with a file path, call status "
    "until state is done, then call save. Long recordings take a while (very roughly a third of their length), so "
    "poll status every few minutes. Transcripts and documents are never returned in answers, only saved to files, "
    "because recordings may be confidential. Do not open the saved files unless the user asks you to."
)


def tool(name, description, properties, required=(), read_only=False):
    schema = dict(
        type="object", properties=properties, required=list(required), additionalProperties=False
    )
    hints = dict(readOnlyHint=read_only, destructiveHint=False, openWorldHint=False)
    return dict(name=name, description=description, inputSchema=schema, annotations=hints)


TOOLS = [
    tool(
        "transcribe",
        "Transcribe an audio or video file on this Mac, with speaker separation. Starts the app if needed and "
        "returns an id at once; the work continues in the background.",
        dict(
            path=dict(type="string", description="Absolute path of the recording."),
            language=dict(type="string", enum=["ja", "en"], default="ja", description="Spoken language."),
            max_speakers=dict(type="integer", minimum=1, maximum=8, default=8),
            correct=dict(type="boolean", default=True, description="Correct the text with the local AI."),
            terms=dict(
                type="array",
                maxItems=150,
                description="Extra names and terms for this recording that are likely to be misrecognized. The "
                "user's own dictionary is always applied; you do not need to ask for it.",
                items=dict(
                    type="object",
                    properties=dict(
                        correct=dict(type="string", maxLength=40, description="Correct spelling."),
                        wrong=dict(type="string", maxLength=40, description="Known misrecognition, if any."),
                    ),
                    required=["correct"],
                    additionalProperties=False,
                ),
            ),
        ),
        ["path"],
    ),
    tool(
        "status",
        "Show the progress of one recording, or of all recordings when id is omitted.",
        dict(id=KEY, wait_seconds=SECONDS),
        read_only=True,
    ),
    tool(
        "create_document",
        "Create a document from a finished transcript with the local AI. Follow it with status, then save.",
        dict(
            id=KEY,
            kind=dict(type="string", enum=[*reports.NAMES, "custom"], default="minutes"),
            instructions=dict(
                type="string",
                maxLength=2000,
                description="Format and contents. Required for custom unless name is one of custom_formats shown by "
                "automation; replaces the default otherwise.",
            ),
            name=dict(type="string", maxLength=40, description="Title. Required for custom."),
        ),
        ["id"],
    ),
    tool(
        "save",
        "Save the transcript and the created documents as text files in a folder on this Mac, and return their "
        "paths. Cloud-synced folders are refused. Existing files are never overwritten.",
        dict(id=KEY, folder=dict(type="string", description="Absolute path of an existing folder.")),
        ["id", "folder"],
    ),
]


TOOLS += [
    tool(
        "automation",
        "Show the automation settings: registered voice recorders, recorders that can be registered, the watched "
        "folder, the results folder, and the documents created automatically.",
        {},
        read_only=True,
    ),
    tool(
        "configure_automation",
        "Change the automation settings. Only the given items change. Folders must exist and must not sync to a "
        "cloud service; the user can choose such a folder in the app. An empty string turns a folder off.",
        dict(
            watched_folder=dict(type="string", description="New recordings here are transcribed automatically."),
            results_folder=dict(type="string", description="Transcripts and documents are saved here."),
            language=dict(type="string", enum=["ja", "en"], description="Language of automatic recordings."),
            documents=dict(
                type="array",
                maxItems=12,
                description="Replaces the list of documents created after each automatic transcript. Instructions are saved "
                "in the app as the format. With split, "
                "the transcript is separated into business, private and unsure files, and the other documents "
                "use only the business part.",
                items=dict(
                    type="object",
                    properties=dict(
                        kind=dict(type="string", enum=[*reports.NAMES, "custom"]),
                        name=dict(type="string", maxLength=40, description="Title. Required for custom."),
                        instructions=dict(
                            type="string",
                            maxLength=2000,
                            description="Format and contents, or the criteria for split. Required for custom.",
                        ),
                    ),
                    required=["kind"],
                    additionalProperties=False,
                ),
            ),
            register_recorder=dict(
                type="string",
                maxLength=64,
                description="Id of a connected recorder shown by automation. Only recordings made from now on are "
                "imported.",
            ),
            remove_recorder=dict(type="string", maxLength=64),
        ),
    ),
]


INSTRUCTIONS, TOOLS = json.loads(system.words(json.dumps([INSTRUCTIONS, TOOLS], ensure_ascii=False)))


class Failed(Exception):
    """AI エージェントに伝える失敗の理由。"""


PROBLEMS = {
    400: "The app did not accept these values.",
    404: "No such recording. It may have been deleted or expired.",
    409: "This cannot be done in the current state. Check status first.",
    413: "The file is larger than the limit.",
    422: "The audio cannot be read, or it is too long for the memory of this Mac.",
    507: "Not enough free disk space.",
}


def request(cookie, method, path, body=None, headers=None, timeout=60):
    conn = http.client.HTTPConnection(connect.HOST, timeout=timeout)
    try:
        sent = {"X-Voice": "1", "Origin": f"http://{connect.HOST}", "Cookie": cookie, **(headers or {})}
        conn.request(method, path, body, sent)
        answer = conn.getresponse()
        return answer.status, answer.read()
    finally:
        conn.close()


def ask(cookie, method, path, data=None):
    body = None if data is None else json.dumps(data)
    status, answer = request(cookie, method, path, body)
    if status not in (200, 201, 202):
        raise Failed(PROBLEMS.get(status, f"The app answered with status {status}."))
    return answer


def listing(cookie):
    return json.loads(ask(cookie, "GET", "/jobs"))


def find(cookie, key):
    for j in listing(cookie)["items"]:
        if j["id"] == key:
            return j
    raise Failed(PROBLEMS[404])


def view(j):
    """進み具合。ファイル名も個人の情報になりうるので返さない。"""
    out = dict(id=j["id"], state=j["state"], work=dict(minutes="document", voices="speakers", redo="partial transcript").get(j["kind"], "transcript"))
    if j.get("extracting"):
        out["state"] = "extracting audio"
    for name in ("percent", "ahead", "duration", "error"):
        if j.get(name) is not None:
            out[name] = j[name]
    if j.get("videoError"):
        out["error"] = "Could not extract audio from the video."
    if j.get("eta") and j["state"] == "running":
        out["seconds_left"] = max(0, round(j["eta"] - time.time()))
    if j.get("hasText"):
        out["saved_kinds"] = ["transcript", *(k for k in j["outputs"])]
    return out


def absolute(text):
    path = Path(text).expanduser()
    if not path.is_absolute():
        raise Failed("Give an absolute path.")
    return path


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
    if not 200 <= result["status"] < 300:
        try:  # 受け取れなかった録音を一覧に残さない。
            request(cookie, "DELETE", f"/jobs/{key}")
        except (OSError, http.client.HTTPException):
            pass


def repeats(before, asked):
    """用語は、頼み直しでは省かれることがある。"""
    return not before or before[2][:3] == asked[:3] and asked[3] in ([], before[2][3])


def same_request(j, path, asked):
    """いま処理している録音を、同じ条件で頼み直したものか。名前と大きさが同じだけの、別の録音を取り違えない。"""
    if j["kind"] != "speech" or j.get("language", "ja") != asked[0] or j.get("asked") != list(asked[1:3]) or not repeats(sent.get(j["id"]), asked):
        return False
    if j.get("audioFingerprint"):
        return audio_files.fingerprint(path) == j["audioFingerprint"]
    return j["id"] in sent and sent[j["id"]][:2] == (str(path), audio_files.identity(path))


def transcribe(cookie, path, language="ja", max_speakers=8, correct=True, terms=()):
    path = absolute(path)
    if path.suffix.lower().lstrip(".") not in {f.lstrip(".") for f in jobs.FORMATS}:
        raise Failed("This file format is not supported.")
    if not path.is_file():
        raise Failed("The file was not found.")
    size, now = path.stat().st_size, listing(cookie)
    model = now["settings"]["defaultModel"] if correct else None
    asked = (language, max_speakers, bool(model), list(terms))
    for j in now["items"]:  # 時間切れのあとの頼み直しで、同じ録音を二重に処理しない。
        if (j["name"], j["size"]) == (path.name, size) and j["state"] not in ENDED and same_request(j, path, asked):
            return dict(view(j), note="This recording is already being processed.")
    data = dict(
        name=path.name,
        size=size,
        language=language,
        maxSpeakers=max_speakers,
        corrector=model,
        terms=[[t.get("wrong", ""), t["correct"]] for t in terms],
        dictionary=True,
    )
    mark = audio_files.identity(path)
    key = json.loads(ask(cookie, "POST", "/jobs", data))["id"]
    sent[key] = (str(path), mark, asked)
    result = dict(status=0)
    thread = threading.Thread(target=send, args=(cookie, key, path, size, result))
    thread.start()
    thread.join(WAIT)
    if thread.is_alive():
        return dict(id=key, state="receiving", ai_correction=bool(model))
    status = result["status"]
    if not 200 <= status < 300:
        raise Failed(PROBLEMS.get(status, "The app could not receive the file."))
    return dict(view(find(cookie, key)), ai_correction=bool(model))


def status(cookie, id=None, wait_seconds=0):
    until = time.monotonic() + min(wait_seconds, WAIT)
    while True:
        rows = [find(cookie, id)] if id else listing(cookie)["items"]
        if all(j["state"] in ENDED for j in rows) or time.monotonic() >= until:
            break
        time.sleep(1)
    return view(rows[0]) if id else dict(recordings=[view(j) for j in rows])


def create_document(cookie, id, kind="minutes", instructions=None, name=None):
    model = listing(cookie)["settings"]["defaultModel"]
    if not model:
        raise Failed("No local AI model is installed, so documents cannot be created.")
    note = json.loads(ask(cookie, "GET", f"/jobs/{id}/note"))
    saved = {f["name"]: f for f in json.loads(ask(cookie, "GET", "/formats"))["formats"] if f["own"]}
    if kind == "custom" and not instructions and name in saved:
        kind, instructions = saved[name]["kind"], saved[name]["templates"]["ja"]
    elif kind == "custom":
        kind = custom_kind(name, instructions)
    data = dict(kind=kind, model=model, template=instructions or note["templates"].get(kind))
    if name:
        data["name"] = name
    ask(cookie, "POST", f"/jobs/{id}/minutes", data)
    return view(find(cookie, id))


def save(cookie, id, folder):
    folder = absolute(folder)
    if not folder.is_dir():
        raise Failed("The folder was not found.")
    if config.in_cloud(folder):
        raise Failed("Choose a folder that does not sync to a cloud service.")
    j = find(cookie, id)
    if not j["hasText"]:
        raise Failed("The transcript is not ready yet. Check status first.")
    note = json.loads(ask(cookie, "GET", f"/jobs/{id}/note"))
    stem, english = Path(j["name"]).stem, j["language"] == "en"
    texts = [("transcript" if english else "文字起こし", note_store.text(note))]
    for kind, made in j["outputs"].items():
        texts.append((made["name"], ask(cookie, "GET", f"/jobs/{id}/{kind}").decode()))
    return dict(
        files=[note_store.write_new(folder, f"{stem}_{label}", text) for label, text in texts],
        note="Made by AI. Important parts should be checked against the recording.",
    )


def automation(cookie):
    now = json.loads(ask(cookie, "GET", "/auto"))
    names = {f["kind"]: f["name"] for f in json.loads(ask(cookie, "GET", "/formats"))["formats"] if f["own"]}
    return dict(
        watched_folder=now["inbox"],
        watches_airdrop_only=bool(now.get("airdrop")),
        results_folder=now["folder"],
        language=now["language"],
        documents=[names.get(kind, kind) for kind in now["documents"]],
        custom_formats=list(names.values()),
        recorders=now["recorders"],
        recorders_found=now["found"],
        problem=now["problem"],
    )


def custom_kind(name, instructions):
    if not instructions or not name:
        raise Failed("A custom document needs name and instructions.")
    return "custom-" + hashlib.sha256(name.encode()).hexdigest()[:16]


def configure_automation(cookie, **given):
    def change(action, **values):
        ask(cookie, "POST", "/auto", dict(values, action=action))

    if "language" in given:
        change("language", language=given["language"])
    for name, put, off in (
        ("watched_folder", "inboxPath", "clearInbox"),
        ("results_folder", "folderPath", "clear"),
    ):
        if name in given:
            try:
                change(put, path=given[name]) if given[name] else change(off)
            except Failed:
                raise Failed(f"{name} must be an existing folder that does not sync to a cloud service.") from None
    if "documents" in given:
        rows, saved = [], {f["name"]: f["kind"] for f in json.loads(ask(cookie, "GET", "/formats"))["formats"] if f["own"]}
        for d in given["documents"]:
            custom = d["kind"] == "custom"
            if custom and not d.get("instructions") and d.get("name") in saved:
                rows.append(dict(kind=saved[d["name"]]))
                continue
            kind = custom_kind(d.get("name"), d.get("instructions")) if custom else d["kind"]
            rows.append(dict(kind=kind, name=d.get("name"), template=d.get("instructions")))
        change("documents", documents=rows)
    if "register_recorder" in given:
        change("add", id=given["register_recorder"])
    if "remove_recorder" in given:
        change("remove", id=given["remove_recorder"])
    return automation(cookie)


HANDLERS = dict(automation=automation, configure_automation=configure_automation)
HANDLERS |= dict(transcribe=transcribe, status=status, create_document=create_document, save=save)


def check(schema, value, name="arguments"):
    """道具の説明に書いた形かを確かめる。使っている書き方だけに対応する。"""
    kinds = dict(object=dict, string=str, integer=int, boolean=bool, array=list)
    if type(value) is not kinds[schema["type"]]:
        raise Failed(f"{name} must be of type {schema['type']}.")
    if "enum" in schema and value not in schema["enum"]:
        raise Failed(f"{name} must be one of: {', '.join(schema['enum'])}.")
    if "pattern" in schema and not re.search(schema["pattern"], value):
        raise Failed(f"{name} is not valid.")
    if "minimum" in schema and not schema["minimum"] <= value <= schema["maximum"]:
        raise Failed(f"{name} is out of range.")
    limit = schema.get("maxLength", schema.get("maxItems"))
    if limit is not None and len(value) > limit:
        raise Failed(f"{name} is too long.")
    if isinstance(value, dict):
        for key in schema["required"]:
            if key not in value:
                raise Failed(f"{key} is required.")
        for key, item in value.items():
            if key not in schema["properties"]:
                raise Failed(f"Unknown argument: {key}.")
            check(schema["properties"][key], item, key)
    if isinstance(value, list):
        for item in value:
            check(schema["items"], item, name)


def call(name, arguments):
    try:
        check(next(t["inputSchema"] for t in TOOLS if t["name"] == name), arguments)
        result, failed = HANDLERS[name](connect.enter(), **arguments), False
    except (Failed, connect.Failed) as exc:
        result, failed = dict(error=str(exc)), True
    except (OSError, ValueError, KeyError, subprocess.SubprocessError, http.client.HTTPException) as exc:
        # 例外の文にはファイル名が入ることがあるので、種類だけを返す。
        result, failed = dict(error=f"Could not complete the request ({type(exc).__name__})."), True
    text = json.dumps(result, ensure_ascii=False)
    return dict(content=[dict(type="text", text=text)], isError=failed)


def answer(message):
    """1 件の依頼への返事。返事の要らない通知なら None。"""
    if not isinstance(message, dict) or not isinstance(message.get("method"), str):
        return dict(jsonrpc="2.0", id=None, error=dict(code=-32600, message="Invalid Request"))
    if "id" not in message:
        return None
    method, params = message["method"], message.get("params") or {}
    reply = dict(jsonrpc="2.0", id=message["id"])
    if method == "initialize":
        wanted = params.get("protocolVersion")
        return dict(
            reply,
            result=dict(
                protocolVersion=wanted if wanted in VERSIONS else VERSIONS[0],
                capabilities=dict(tools={}),
                serverInfo=dict(name="herescribe", title="HereScribe", version="1.0.0"),
                instructions=INSTRUCTIONS,
            ),
        )
    if method == "ping":
        return dict(reply, result={})
    if method == "tools/list":
        return dict(reply, result=dict(tools=TOOLS))
    if method == "tools/call" and params.get("name") in HANDLERS:
        return dict(reply, result=call(params["name"], params.get("arguments") or {}))
    if method == "tools/call":
        return dict(reply, error=dict(code=-32602, message="Unknown tool"))
    return dict(reply, error=dict(code=-32601, message="Method not found"))


def main():
    out, sys.stdout = sys.stdout, sys.stderr  # 返事のほかは標準出力に出さない。
    for line in sys.stdin:
        if not line.strip():
            continue
        try:
            reply = answer(json.loads(line))
        except (ValueError, RecursionError):
            reply = dict(jsonrpc="2.0", id=None, error=dict(code=-32700, message="Parse error"))
        if reply:
            out.write(json.dumps(reply, ensure_ascii=False) + "\n")
            out.flush()
    # 送信中のスレッドは、終わるまで Python が待つ。


if __name__ == "__main__":
    main()
