"""AI エージェントの道具のうち、文書のテンプレートと用語辞書を扱うもの。

辞書の言葉は、人の名前のことがあるので返事に含めない。
"""

import json
import unicodedata

import reports
from agent_base import CONFIRM, TERMS, Failed, agreed, ask, custom_kind, local, own_formats, request, terms_in, tool, write_new

NAME = dict(type="string", maxLength=40)
TEXT = dict(type="string", maxLength=2000)
LANGUAGE = dict(type="string", enum=["ja", "en"], default="ja", description="Language of the recordings a standard template is used for.")

TOOLS = [
    tool(
        "templates",
        "Show the document templates with their instructions: the standard ones and the user's own.",
        dict(language=LANGUAGE),
        read_only=True,
    ),
    tool(
        "save_template",
        "Create a document template, or change one. For the user's own template give name. For a standard one give "
        "kind. A name that does not exist yet creates a new template. Use it with create_document or configure_automation.",
        dict(
            name=NAME,
            kind=dict(type="string", enum=[*reports.NAMES]),
            new_name=dict(NAME, description="Rename the user's own template."),
            instructions=dict(TEXT, description="Rules and layout of the document, or the criteria for split."),
            language=LANGUAGE,
            confirm=CONFIRM,
        ),
        destructive=True,
    ),
    tool(
        "delete_template",
        "Delete the user's own template (name), or put a standard template back to its original instructions (kind).",
        dict(name=NAME, kind=dict(type="string", enum=[*reports.NAMES]), language=LANGUAGE, confirm=CONFIRM),
        destructive=True,
    ),
    tool(
        "edit_glossary",
        "Add terms to the user's glossary or remove them. It is used for every transcript. Returns only the number of "
        "terms, because they may be names of people. Without arguments it only counts.",
        dict(
            add=TERMS,
            remove=dict(type="array", maxItems=150, items=dict(type="string", maxLength=40), description="Correct spellings to remove, with all their misrecognitions."),
            remove_wrong=dict(type="array", maxItems=150, items=dict(type="string", maxLength=40), description="Remove only the lines with these misrecognitions."),
            add_from_file=dict(type="string", description="Absolute path of a UTF-8 .txt file with one term per line: correct, or wrong → correct."),
            save_to_folder=dict(type="string", description="Absolute path of an existing folder. Saves the glossary there as such a file."),
            confirm=CONFIRM,
        ),
        destructive=True,
    ),
]


def all_formats(cookie):
    return json.loads(ask(cookie, "GET", "/formats"))["formats"]


def templates(cookie, language="ja"):
    return dict(
        templates=[
            dict(
                kind="custom" if f["own"] else f["kind"],
                name=f["name"],
                instructions=f["templates"][language],
                **({} if f["own"] else dict(changed=f["templates"][language] != f["standard"][language])),
            )
            for f in all_formats(cookie)
        ]
    )


def chosen(name, kind):
    if bool(name) == bool(kind):
        raise Failed("Give either name (the user's own template) or kind (a standard one).")


def put_template(cookie, **data):
    status, _ = request(cookie, "POST", "/formats", json.dumps(dict(data, action="save")))
    if status == 409:
        raise Failed("A template with this name already exists.")
    if status != 200:
        raise Failed("The template could not be saved. Check the name (up to 40 characters) and instructions (up to 2000).")


def save_template(cookie, name=None, kind=None, new_name=None, instructions=None, language="ja", confirm=None):
    name, new_name = (name or "").strip(), (new_name or "").strip()
    chosen(name, kind)
    if kind:
        if new_name or not instructions:
            raise Failed("A standard template needs instructions and cannot be renamed.")
        before = next(f for f in all_formats(cookie) if f["kind"] == kind)["templates"][language]
        if instructions.strip() != before:
            agreed(confirm, "replace the current instructions of this standard template", kind, language, before, instructions)
        put_template(cookie, kind=kind, template=instructions, language=language)
        return dict(saved=kind)
    old = own_formats(cookie).get(name)
    if not old and new_name:
        raise Failed("No template with this name.")
    if not old and not instructions:
        raise Failed("A new template needs instructions.")
    if old and instructions and instructions.strip() != old["templates"]["ja"]:
        agreed(confirm, "replace the current instructions of this template", old, instructions)
    put_template(
        cookie,
        kind=old["kind"] if old else custom_kind(cookie, new_name or name, instructions),
        template=instructions or old["templates"]["ja"],
        language=language,
        name=new_name or name,
    )
    return dict(saved=new_name or name, created=not old)


def delete_template(cookie, name=None, kind=None, language="ja", confirm=None):
    name = (name or "").strip()
    chosen(name, kind)
    if kind:
        now = next(f for f in all_formats(cookie) if f["kind"] == kind)
        agreed(confirm, "replace the standard template with its original instructions", language, now)
        standard = now["standard"][language]
        put_template(cookie, kind=kind, template=standard, language=language)
        return dict(restored=kind)
    row = own_formats(cookie).get(name)
    if not row:
        raise Failed("No such template.")
    agreed(confirm, "delete the template", row)
    ask(cookie, "POST", "/formats", dict(action="delete", kind=row["kind"]))
    return dict(deleted=name)


def plain(word):
    """画面で入力したときと同じ形にそろえる。"""
    return unicodedata.normalize("NFKC", word).strip()


def edit_glossary(cookie, add=(), remove=(), remove_wrong=(), add_from_file=None, save_to_folder=None, confirm=None):
    folder = local(save_to_folder) if save_to_folder else None
    add = [*add, *(terms_in(add_from_file) if add_from_file else [])]
    now = json.loads(ask(cookie, "GET", "/dictionary"))
    rows, gone = now["rows"], set(remove)
    left = [r for r in rows if r[1] not in gone and not (r[0] and r[0] in remove_wrong)]
    if len(left) < len(rows):
        agreed(confirm, f"remove {len(rows) - len(left)} term(s) from the glossary", now["version"], sorted(gone), sorted(remove_wrong))
    done, known = list(left), {plain(r[0]): r for r in left if r[0]}
    for t in add:
        row = [plain(t.get("wrong", "")), plain(t["correct"])]
        if row in done:
            continue
        if row[0] in known:  # 同じ誤変換に、正しい表記は 1 つだけ
            raise Failed("Nothing was changed. A misrecognition in add is already in the glossary with another spelling. Remove that spelling first.")
        done.append(row)
        if row[0]:
            known[row[0]] = row
    text = "".join((f"{wrong} → {right}" if wrong else right) + "\n" for wrong, right in done).encode()
    if len(done) > 150 or len(text) > 16384 and len(done) > len(left):  # 画面と同じ上限
        raise Failed("The glossary holds up to 150 terms and 16 KB.")
    if done != rows:
        status, _ = request(cookie, "PUT", "/dictionary", json.dumps(dict(rows=done, version=now["version"])))
        if status != 200:
            raise Failed("The glossary was changed elsewhere. Try again." if status == 409 else "A term is empty, too long, or contains a character that cannot be used.")
    counts = dict(terms=len(done), added=len(done) - len(left), removed=len(rows) - len(left))
    if folder:
        counts["file"] = str(write_new(folder, "HereScribe-glossary.txt", lambda out: out.write(text)))
    return counts


HANDLERS = {t["name"]: globals()[t["name"]] for t in TOOLS}
