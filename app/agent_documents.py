"""AI エージェントの道具のうち、文書を作り、文字起こしと文書をファイルに保存するもの。

本文も題名も返事に含めない。保存した場所と数だけを返す。
"""

import json
from pathlib import Path

import formats
import note_store
import reports
from agent_base import CONFIRM, KEY, Failed, absolute, agreed, ask, custom_kind, find, listing, local, own_formats, tool, view

TOOLS = [
    tool(
        "create_document",
        "Create a document from a finished transcript with the local AI. A document that was made from the business part only is "
        "made again from that part only. Follow it with status, then save.",
        dict(
            id=KEY,
            kind=dict(type="string", enum=[*reports.NAMES, "custom"], default="minutes"),
            judge=dict(type="string", enum=["meeting", "day"],
                       description="For split only. Defaults to the app's choice. Only day uses custom sorting rules."),
            instructions=dict(
                type="string",
                maxLength=4000,
                description="Format and contents. Required for custom unless name is one of custom_formats shown by "
                "automation; replaces the default otherwise.",
            ),
            name=dict(type="string", maxLength=40, description="Title. Required for custom."),
            model=dict(type="string", maxLength=200, description="Installed local AI model. The one in the settings if omitted."),
            confirm=CONFIRM,
        ),
        ["id"],
        destructive=True,
    ),
    tool(
        "edit_document",
        "Replace the text of a created document with a .txt file, for example after correcting a saved copy. "
        "The transcript does not change. The business, private and unsure parts cannot be edited: edit the transcript instead.",
        dict(
            id=KEY,
            kind=dict(type="string", maxLength=40, description="One of saved_kinds in status."),
            file=dict(type="string", description="Absolute path of a UTF-8 .txt file."),
            confirm=CONFIRM,
        ),
        ["id", "kind", "file"],
        destructive=True,
    ),
    tool(
        "delete_document",
        "Delete one created document from a note. The transcript and the other documents stay. split also deletes the "
        "business, private and unsure parts.",
        dict(id=KEY, kind=dict(type="string", maxLength=40, description="One of saved_kinds in status."), confirm=CONFIRM),
        ["id", "kind"],
        destructive=True,
    ),
    tool(
        "save",
        "Save the transcript and the created documents as text files in a folder on this Mac. Cloud-synced folders "
        "are refused. Existing files are never overwritten.",
        dict(
            id=KEY,
            folder=dict(type="string", description="Absolute path of an existing folder."),
            kinds=dict(
                type="array",
                maxItems=50,
                items=dict(type="string", maxLength=40),
                description="Only these, from saved_kinds in status: for example business to leave private talk out. All if omitted.",
            ),
        ),
        ["id", "folder"],
    ),
]


def create_document(cookie, id, kind="minutes", instructions=None, name=None, model=None, confirm=None, judge=None):
    if judge and kind != reports.SPLIT:
        raise Failed("Use judge only with split.")
    now = listing(cookie)["settings"]
    if model and model not in now["models"]:
        raise Failed("This model is not installed. settings shows the installed ones.")
    model = model or now["defaultModel"]
    if not model:
        raise Failed("No local AI model is installed, so documents cannot be created.")
    name = (name or "").strip()
    note = json.loads(ask(cookie, "GET", f"/jobs/{id}/note"))
    saved = own_formats(cookie)
    if kind == "custom" and not instructions and name in saved:
        kind, instructions = saved[name]["kind"], saved[name]["templates"]["ja"]
    elif kind == "custom":
        if formats.reserved(name):
            raise Failed("This name is used by a standard document. Choose another name.")
        kind = custom_kind(cookie, name, instructions)
    j = find(cookie, id)
    made = j["outputs"]
    if kind not in made and kind not in reports.NAMES and name:  # 同じ名前の文書を作り直すときは、別のものを増やさない
        kind = next((k for k, row in made.items() if row["name"] == name and k not in (*reports.NAMES, *reports.PARTS)), kind)
    data = dict(kind=kind, model=model, template=instructions or note["templates"].get(kind), resort=not made.get(reports.SPLIT))
    if kind == reports.SPLIT:
        data["judge"] = judge or reports.default_judge(note, j["language"], instructions)
    parts = [k for k in made if k in (*reports.PARTS, reports.SPLIT)]
    side = reports.needs_split(kind) or business_only(j, kind, name)
    needs_sort = side and made.get(reports.SPLIT, dict(stale=True))["stale"] and not any(p.get("tag") for p in note["parts"])
    if parts and (kind == reports.SPLIT or needs_sort):
        agreed(confirm, "sort the talk again and replace the business, private and unsure parts" + (" and this document" if kind in made else ""),
               id, name or kind, data["template"], data.get("judge"), note["version"], made)
        data["resort"] = True
    elif kind in made:
        agreed(confirm, "replace the document of this kind that is already in the note", id, kind, made[kind]["finished"])
    if name:
        data["name"] = name
    ask(cookie, "POST", f"/jobs/{id}/minutes", data)
    return view(find(cookie, id))


def made_document(cookie, id, kind):
    """作ってある文書。仕分けた発言は、仕分けと一緒にしか扱えない。"""
    made = find(cookie, id)["outputs"]
    if kind in reports.PARTS:
        raise Failed("business, private and unsure are parts of split. Use split to delete them, or edit the transcript.")
    if kind not in made:
        raise Failed(f"Not in this note: {kind}. It has: {', '.join(made) or 'no documents'}.")
    return made[kind]


def edit_document(cookie, id, kind, file, confirm=None):
    made, path = made_document(cookie, id, kind), absolute(file)
    if kind == reports.SPLIT:
        raise Failed("split is made from the transcript. Edit the transcript instead.")
    if path.suffix.lower() != ".txt" or not path.is_file() or path.stat().st_size > 1_000_000:
        raise Failed("Give a .txt file of up to 1 MB.")
    try:
        text = path.read_text(encoding="utf-8-sig")
    except (OSError, ValueError):
        text = ""
    if not text.strip():
        raise Failed("Give a .txt file in UTF-8 that is not empty.")
    agreed(confirm, "replace the text of this document", id, kind, made["mark"], text)
    ask(cookie, "PUT", f"/jobs/{id}/{kind}", dict(text=text, mark=made["mark"]))
    return dict(id=id, edited=kind)


def delete_document(cookie, id, kind, confirm=None):
    made = made_document(cookie, id, kind)
    agreed(confirm, "delete the business, private and unsure parts" if kind == reports.SPLIT else "delete this document", id, kind, made["mark"])
    ask(cookie, "DELETE", f"/jobs/{id}/{kind}")
    return dict(id=id, deleted=kind)


def business_only(j, kind, name):
    """業務の発言だけから作る文書か。書式を作り直したものは、名前で見分ける。"""
    if kind in j["outputs"]:
        return j["outputs"][kind]["source"] == "business"
    return kind in j["businessOnly"] or bool(name) and name in j["businessOnly"].values()


def save(cookie, id, folder, kinds=None):
    if kinds == []:
        raise Failed("kinds is empty. Leave it out to save everything.")
    folder, j = local(folder), find(cookie, id)
    if not j["hasText"]:
        raise Failed("The transcript is not ready yet. Check status first.")
    have = ["transcript", *j["outputs"]]
    if missing := [k for k in kinds or [] if k not in have]:
        raise Failed(f"Not in this note: {', '.join(missing)}. It has: {', '.join(have)}.")
    note = json.loads(ask(cookie, "GET", f"/jobs/{id}/note"))
    stem, english, saved, texts = Path(j["name"]).stem, j["language"] == "en", [], []
    for kind in dict.fromkeys(kinds or have):
        if kind == "transcript":
            label, text = "transcript" if english else "文字起こし", note_store.text(note)
        else:
            label, text = j["outputs"][kind]["name"], ask(cookie, "GET", f"/jobs/{id}/{kind}").decode().replace("\r\n", "\n")
        texts.append((label, text))
        saved.append(kind)
    if json.loads(ask(cookie, "GET", f"/jobs/{id}/note"))["version"] != note["version"]:
        raise Failed("The note was changed while saving. Nothing was saved. Try again.")
    before, j = j, find(cookie, id)
    if any(before["outputs"][k]["finished"] != j["outputs"].get(k, {}).get("finished") for k in saved if k != "transcript"):
        raise Failed("A document was created again while saving. Nothing was saved. Try again.")
    # 読んでいる間に古くなった文書も、そうと伝える
    for label, text in texts:
        note_store.write_new(folder, stem, label, text)
    return dict(
        folder=str(folder),
        saved=saved,
        out_of_date=[k for k in saved if j["outputs"].get(k, {}).get("stale")],
        note="The file names start with the title of the note, which is not shown here. Made by AI: important parts should be checked against the recording.",
    )


HANDLERS = {t["name"]: globals()[t["name"]] for t in TOOLS}
