"""AI エージェントの道具（mcp.py、agent_notes.py、agent_settings.py）が共通で使う部品。

動いているHereScribeへの頼み方と、返してよいことの範囲を、ここで 1 か所に決める。
"""

import hashlib
import http.client
import json
import os
from pathlib import Path
import re
import secrets
import time

import config
import connect
import system
import terms

KEY = dict(type="string", pattern="^[a-f0-9]{32}$", description="The id returned by transcribe.")
KEYS = dict(type="array", maxItems=500, items=KEY, description="Ids shown by status.")
CONFIRM = dict(
    type="string",
    maxLength=16,
    description="Leave out at first. The answer then tells what would be lost and gives a code. Give the code here only after "
    "the user has agreed to exactly that.",
)


def tool(name, description, properties, required=(), read_only=False, destructive=False, outside=False):
    schema = dict(
        type="object", properties=properties, required=list(required), additionalProperties=False
    )
    hints = dict(readOnlyHint=read_only, destructiveHint=destructive, openWorldHint=outside)
    return dict(name=name, description=description, inputSchema=schema, annotations=hints)


def moment(seconds):
    return time.strftime("%Y-%m-%d %H:%M", time.localtime(seconds))


class Failed(Exception):
    """AI エージェントに伝える失敗の理由。code は、受付が返した番号。"""

    def __init__(self, text, code=0):
        super().__init__(text)
        self.code = code


PROBLEMS = {
    400: "The app did not accept these values.",
    404: "No such recording. It may have been deleted or expired.",
    409: "This cannot be done in the current state. Check status first.",
    401: "The app was restarted. Try again.",
    413: "The file or text is larger than the limit.",
    503: "The disk that holds the data is not available, or the app is closing.",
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
    body = None if data is None else json.dumps(data, ensure_ascii=False).encode()
    status, answer = request(cookie, method, path, body)
    if status not in (200, 201, 202):
        raise Failed(PROBLEMS.get(status, f"The app answered with status {status}."), status)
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
    out = dict(id=j["id"], state=j["state"], received=moment(j["created"]), work=dict(minutes="document", voices="speakers", redo="partial transcript").get(j["kind"], "transcript"))
    if j.get("parts"):
        out["joined_files"] = j["parts"]  # レコーダーが分けて保存した録音を、1 つにした数
    if j.get("extracting"):
        out["state"] = "extracting audio"
    for name in ("percent", "ahead", "duration", "error"):
        if j.get(name) is not None:
            out[name] = j[name]
    if j.get("videoError"):
        out["error"] = "Could not extract audio from the video."
    if j.get("eta") and j["state"] == "running" and j["eta"] > time.time():  # 過ぎていれば、まだ分からない
        out["seconds_left"] = round(j["eta"] - time.time())
    if j.get("expected") and j["state"] == "queued":
        out["expected_processing_seconds"] = round(j["expected"])  # 順番を待つ時間は含まない
    if j.get("recorded"):
        out["recorded_estimate" if j.get("guess") else "recorded"] = moment(j["recorded"])
    out["language"] = j.get("language")
    if (j.get("quality") or {}).get("missed"):
        out["parts_not_corrected"] = j["quality"]["missed"]
    if j.get("expires"):
        out["deleted_on"] = moment(j["expires"])
    if any(made.get("stale") for made in j.get("outputs", {}).values()):
        out["out_of_date"] = [kind for kind, made in j["outputs"].items() if made.get("stale")]
    if j.get("documentsLeft"):
        out["documents_left"] = j["documentsLeft"]
    if j.get("documentsPaused"):
        out["documents_paused"] = j["documentsPaused"]  # 止めた仕事の続き。次に文書を作るか、やり直すと作られる
    if j.get("redo"):
        out["new_transcript_waiting"] = True
    out["has_audio"] = bool(j.get("hasAudio"))
    if j.get("hasText"):
        out["saved_kinds"] = ["transcript", *(k for k in j["outputs"])]
        excluded = {k: r["excluded"] for k, r in j["outputs"].items() if "excluded" in r}
        if excluded:
            out["excluded_private"] = excluded
    return out


TERMS = dict(
    type="array",
    maxItems=150,
    items=dict(
        type="object",
        properties=dict(
            correct=dict(type="string", maxLength=40, description="Correct spelling."),
            wrong=dict(type="string", maxLength=40, description="Known misrecognition, if any."),
        ),
        required=["correct"],
        additionalProperties=False,
    ),
)


def absolute(text):
    try:
        path = Path(text).expanduser()
    except RuntimeError:  # ~だれか のフォルダが分からない
        raise Failed("Give an absolute path.") from None
    if not path.is_absolute():
        raise Failed("Give an absolute path.")
    return path


def terms_in(path):
    """用語のファイルの中身。画面と同じ形だけを受け付ける。"""
    path = absolute(path)
    if path.suffix.lower() != ".txt" or not path.is_file() or path.stat().st_size > 65536:
        raise Failed("Give a .txt file of up to 64 KB.")
    try:
        return [dict(wrong=w, correct=r) for w, r in terms.lines(path.read_bytes().decode("utf-8-sig"))]
    except UnicodeDecodeError:
        raise Failed("The file is not UTF-8 text.") from None
    except ValueError as exc:
        raise Failed(f"The glossary file cannot be used: {exc}") from None


def all_terms(given, file):
    """直に渡された用語と、ファイルの用語。多すぎるときは、黙って捨てずに断る。"""
    rows = [*given, *(terms_in(file) if file else [])]
    if len(rows) > 150:
        raise Failed("Up to 150 terms can be used.")
    return rows


def own_formats(cookie):
    """自分で作ったテンプレート。名前 → 中身。"""
    return {f["name"]: f for f in json.loads(ask(cookie, "GET", "/formats"))["formats"] if f["own"]}


def custom_kind(cookie, name, instructions):
    """自分のテンプレートの番号。同じ名前があればそれを使い、なければ新しく付ける。"""
    if not instructions or not name:
        raise Failed("A custom document needs name and instructions.")
    saved = own_formats(cookie).get(name)
    return saved["kind"] if saved else "custom-" + secrets.token_hex(8)


def local(folder):
    """保存してよいフォルダか。"""
    folder = absolute(folder)
    if not folder.is_dir():
        raise Failed("The folder was not found.")
    if config.in_cloud(folder) or system.shared(folder):
        raise Failed("Choose a folder on this Mac that does not sync to a cloud service.")
    if config.in_program(folder):
        raise Failed("This folder belongs to the app. Choose another one.")
    return folder


def write_new(folder, name, write):
    """本人だけが読める新しいファイルを書く。同じ名前があれば番号を付け、途中で失敗した断片は残さない。"""
    wanted = Path(re.sub(r'[\x00-\x1f/\\:*?"<>|]', "_", name))
    stem = system.fit(wanted.stem[:70], folder)
    for n in range(1, 1000):
        path = folder / (stem + (f" ({n})" if n > 1 else "") + wanted.suffix)
        try:
            out = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, "O_BINARY", 0), 0o600)
        except FileExistsError:
            continue
        try:
            with os.fdopen(out, "wb") as f:
                write(f)
        except BaseException:
            path.unlink(missing_ok=True)
            raise
        return path
    raise Failed("Too many files with the same name.")


class Steps:
    """続けて変えるときの控え。途中で失敗したら、済んだ所までを伝える。"""

    def __init__(self):
        self.done = []

    def run(self, name, step):
        try:
            step()
        except Failed as exc:
            before = f" Already changed: {', '.join(self.done)}." if self.done else " Nothing was changed."
            raise Failed(f"{name}: {exc}{before}", exc.code) from None
        self.done.append(name)


def agreed(confirm, lost, *targets):
    """消えて戻せない操作は、何が消えるかを伝えたうえでの了解がなければ行わない。

    合い言葉は、伝えた内容と対象から作る。伝えずに進めることも、その後で変わった内容に使うこともできない。
    """
    code = hashlib.sha256(json.dumps([lost, targets], ensure_ascii=False, sort_keys=True).encode()).hexdigest()[:8]
    if confirm != code:
        changed = "What would be lost has changed since then. " if confirm else ""
        raise Failed(f"Nothing was changed. {changed}This would {lost}. Tell the user. If they agree, call again with confirm {code}.")
