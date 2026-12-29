"""検索と質問。回答と引用は手元のファイルだけに書き、MCP には返さない。"""

import json

from agent_base import Failed, KEY, ask, listing, local, moment, tool, write_new

SCOPE = dict(id=KEY, date=dict(type="string", description="Recording start date YYYY-MM-DD (received date if unknown)."))
QUERY = dict(type="string", maxLength=500)
FOLDER = dict(type="string", description="Absolute path of an existing private, non-synced local folder.")
TOKEN = dict(KEY, description="The request key from ask_notes.")
TOOLS = [
    tool("list_local_models", "List installed local models available to ask_notes. Heavy models may be slow.", {}, read_only=True),
    tool("search_notes", "Search current transcript text without AI. Supply query (words or an hs- citation ID) or date. Omit id for all notes. "
         "Returns counts, IDs, versions and positions. Set folder to save quotes locally. Never open the file.",
         dict(SCOPE, query=QUERY, folder=FOLDER, offset=dict(type="integer", minimum=0, maximum=10000000))),
    tool("ask_notes", "Ask a local model about conversations. Omit id for all notes. Choose a model from list_local_models. "
         "Poll note_answer with the returned key and a local folder. Questions typed here may reach the editor's AI.",
         dict(SCOPE, query=QUERY, model=dict(type="string", maxLength=160)), ["query", "model"]),
    tool("note_answer", "Poll a local question. When ready, save the answer and evidence in folder, then forget it. "
         "Tell the user the path. Never open the file. Unclaimed results expire after 10 minutes.",
         dict(key=TOKEN, folder=FOLDER), ["key", "folder"]),
    tool("cancel_note_question", "Stop a pending local question and clear its temporary result.", dict(key=TOKEN), ["key"]),
]


def list_local_models(cookie):
    settings = listing(cookie)["settings"]
    return dict(models=settings["models"], default=settings["defaultModel"], heavy=settings["heavyModels"])


def save(folder, data):
    lines = []
    if "model" in data:
        lines = ["Local AI · " + data["model"], data.get("answer") or "根拠不足 / Insufficient evidence", ""]
    for n, hit in enumerate(data["hits"], 1):
        when = ("~" if hit["guess"] else "") + moment(hit["recorded"]) if hit["recorded"] else "?"
        speaker = hit["speaker"] + (" (?)" if hit["speaker"] and not hit["renamed"] else "")
        lines += [f'[{n}] {hit["name"]}  {when}  +{hit["label"]}  {speaker}', hit["citation"], hit["before"], "▶ " + hit["text"], hit["after"], ""]
    blob = "\n".join(lines).strip().encode()
    return str(write_new(folder, "HereScribe.txt", lambda out: out.write(blob)))


def search_notes(cookie, folder=None, offset=0, **args):
    place = local(folder) if folder is not None else None
    data = json.loads(ask(cookie, "POST", "/search", dict(args, offset=offset)))
    hits = [dict(id=h["id"], citation=h["citation"], version=h["version"], start=h["start"], end=h["end"], index=h["index"]) for h in data["hits"]]
    result = dict(count=data["count"], hits=hits)
    if offset + len(hits) < data["count"]:
        result["next_offset"] = offset + len(hits)
    if place and hits:
        result["path"] = save(place, data)
    return result


def ask_notes(cookie, **args):
    try:
        key = json.loads(ask(cookie, "POST", "/questions", args))["key"]
    except Failed as exc:
        if exc.code in (409, 422):
            raise Failed("A question is running. Try later." if exc.code == 409 else "Choose an installed local model.") from exc
        raise
    return dict(key=key, state="running")


def cancel_note_question(cookie, key):
    ask(cookie, "DELETE", "/questions/" + key)
    return dict(state="cleared")


def note_answer(cookie, key, folder):
    place = local(folder)
    data = json.loads(ask(cookie, "GET", "/questions/" + key))
    result = dict(state=data["state"])
    if data.get("hits"):
        result.update(path=save(place, data), excerpts=len(data["hits"]))
    if result["state"] != "running":
        cancel_note_question(cookie, key)
    return result


HANDLERS = {f.__name__: f for f in (list_local_models, search_notes, ask_notes, note_answer, cancel_note_question)}
