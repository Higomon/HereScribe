"""会議資料の受け渡し。返事には資料名や本文を写さず、番号と決まった項目だけを使う。"""

import http.client
import json
import os
from pathlib import Path
from urllib.parse import quote

import audio_files
from agent_base import CONFIRM, KEY, PROBLEMS, Failed, absolute, agreed, ask, request, tool

PATH = dict(type="string", description="Absolute path of a PDF, Word (.docx), PowerPoint (.pptx) or Excel (.xlsx) file.")
TOOLS = [
    tool(
        "meeting_materials",
        "List a note's meeting materials and count spelling corrections from them. Give path to add one file. "
        "Call retranscribe with a local correction model to use added materials. No file names, text or terms are returned.",
        dict(id=KEY, path=PATH),
        ["id"],
    ),
    tool(
        "remove_material",
        "Permanently remove one meeting material by its current number from meeting_materials. "
        "The user's original file and the existing transcript stay unchanged.",
        dict(id=KEY, number=dict(type="integer", minimum=1, maximum=1000000), confirm=CONFIRM),
        ["id", "number"],
        destructive=True,
    ),
]

REASONS = {
    "broken": "Damaged file",
    "encrypted": "Password protected",
    "mismatch": "File type and extension do not match",
    "large": "File too large",
    "empty": "No readable text",
    "timeout": "Reading timed out",
    "noModel": "No correction model",
    "noTerms": "No terms found",
    "extract": "Term extraction failed",
    "correction": "Correction failed",
    "partial": "Partially read",
    "blankPages": "Some pages have no text",
    "textOmitted": "Text omitted due to size limit",
}


def source(path, number):
    try:
        file = absolute(path)
        if not file.is_file():
            raise OSError
        return file, audio_files.identity(file)
    except (Failed, ValueError, OSError):
        raise Failed(f"Material {number}: give an absolute path to a readable file.") from None


def upload(cookie, key, number, file, identity):
    """受付が読み終わるまで待つ。422 の返事にも名前があるので、理由だけを訳す。"""
    try:
        with file.open("rb") as stream:
            if audio_files.identity(file) != identity:
                raise Failed(f"Material {number}: the file changed. Try again.")
            headers = {"Content-Length": str(os.fstat(stream.fileno()).st_size), "X-Material-Name": quote(file.name)}
            code, data = request(cookie, "POST", f"/jobs/{key}/materials", stream, headers, timeout=3 * 3600)
    except (OSError, ValueError, http.client.HTTPException):
        raise Failed(f"Material {number}: could not read or send the file.") from None
    if code == 201:
        return
    if code == 422:
        reason = REASONS.get(json.loads(data).get("reason"), "Could not read this file")
        raise Failed(f"Material {number}: {reason}.", code)
    raise Failed(f"Material {number}: " + PROBLEMS.get(code, "The app could not receive this file."), code)


def items(cookie, key):
    return json.loads(ask(cookie, "GET", f"/jobs/{key}/materials"))["items"]


def describe(number, item):
    kind = Path(item["name"]).suffix.lower().lstrip(".")
    state = item["state"]
    return dict(number=number, type=kind if kind in ("pdf", "docx", "pptx", "xlsx") else "unknown",
                bytes=int(item["size"]), state=state if state in ("pending", "used", "partial", "failed") else "unknown",
                reason=REASONS.get(item["reason"]), terms=int(item["count"]))


def meeting_materials(cookie, id, path=None):
    note = json.loads(ask(cookie, "GET", f"/jobs/{id}/note"))
    if path is not None:
        upload(cookie, id, 1, *source(path, 1))
    return dict(items=[describe(i, row) for i, row in enumerate(items(cookie, id), 1)],
                material_changes=len(note.get("material_changes", [])))


def remove_material(cookie, id, number, confirm=None):
    rows = items(cookie, id)
    if not 1 <= number <= len(rows):
        raise Failed("No such material. Check meeting_materials again.")
    row = rows[number - 1]
    agreed(confirm, f"delete material {number} from this note, including its copy, text and terms", id, row["id"], row)
    ask(cookie, "DELETE", f"/jobs/{id}/materials/{row['id']}")
    return dict(removed=number)


HANDLERS = {t["name"]: globals()[t["name"]] for t in TOOLS}
