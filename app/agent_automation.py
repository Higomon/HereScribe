"""AI エージェントの道具のうち、レコーダー・フォルダからの自動のインポートと、そのあとに作る文書を扱うもの。

録音の名前は返事に含めない。日時と番号で選んでもらう。
"""

import json

import reports
import system
from agent_base import CONFIRM, Failed, Steps, agreed, ask, custom_kind, listing, local, moment, own_formats, tool

SWITCH = dict(type="boolean")
RECORDER = dict(type="string", maxLength=64, pattern=r"^[\w-]{1,64}$", description="Id of the recorder shown by automation. All recorders if omitted.")
MAX_LISTED = 100

TOOLS = [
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
                maxItems=208,
                description="Replaces the list of documents created after each automatic transcript. Instructions are saved "
                "in the app as the format. With split, "
                "the transcript is separated into business, private and unsure files, and the other documents "
                "use only the business part (homeday uses only the private part).",
                items=dict(
                    type="object",
                    properties=dict(
                        kind=dict(type="string", enum=[*reports.NAMES, "custom"]),
                        name=dict(type="string", maxLength=40, description="Title. Required for custom."),
                        instructions=dict(
                            type="string",
                            maxLength=4000,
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
            rename_recorder=dict(
                type="object",
                description="Name shown in the app. The recorder itself does not change.",
                properties=dict(id=dict(type="string", maxLength=64), name=dict(type="string", maxLength=40)),
                required=["id", "name"],
                additionalProperties=False,
            ),
            watch_airdrop=dict(
                type="boolean",
                description="Watch the Downloads folder (Mac only). true: only audio received by AirDrop. false: all audio there. To stop watching, set watched_folder to an empty string.",
            ),
            ai_titles=dict(type="boolean", description="Let the local AI give notes a title."),
            set_recorder_clock=dict(type="boolean", description="Set the clock of a connected recorder."),
            erase_from_recorder=dict(
                type="boolean",
                description="Delete new recordings from the recorder once they are transcribed and the copy is verified. "
                "Turning this on needs confirm.",
            ),
            confirm=CONFIRM,
        ),
        destructive=True,
    ),
    tool(
        "recorder_recordings",
        "List the recordings of registered voice recorders by date, newest first, and whether they are imported. "
        "File names are not shown. new means present before registration. manual means the history was cleared. "
        "Only rows with a history_id have import history.",
        dict(
            recorder=RECORDER,
            state=dict(type="string", enum=["new", "manual", "waiting", "done", "failed", "short"]),
            skip=dict(type="integer", minimum=0, maximum=100000, default=0, description="Leave out this many, to see the next ones."),
        ),
        read_only=True,
    ),
    tool(
        "import_recordings",
        "Import and transcribe recordings that are on a connected recorder. Give ids from recorder_recordings, or "
        "all_new for recordings from before registration. Use individual ids for manual or note_deleted recordings. "
        "Recordings imported this way are never deleted from the recorder.",
        dict(recorder=RECORDER, ids=dict(type="array", maxItems=100, items=dict(type="string", maxLength=128)), all_new=SWITCH),
    ),
    tool(
        "clear_import_history",
        "Clear selected recorder import history or all history in scope. Recorders stay registered. Audio and notes "
        "stay. Cleared recordings will be available for manual import only. Requires confirmation.",
        dict(
            recorder=RECORDER,
            history_ids=dict(type="array", maxItems=1000, items=dict(type="string", pattern="^[a-f0-9]{24}$"),
                             description="Selected history_id values from recorder_recordings."),
            all_history=dict(type="boolean", description="All history for the given recorder, or all recorders if omitted."),
            confirm=CONFIRM,
        ),
        destructive=True,
    ),
    tool(
        "answer_waiting_audio",
        "Decide about audio that automation shows in waiting_for_answer: transcribe it, or skip it. Skipped files stay "
        "where they are.",
        dict(
            kind=dict(type="string", enum=["same_as_an_existing_note", "looks_like_music"]),
            transcribe=SWITCH,
            ids=dict(type="array", maxItems=1000, items=dict(type="string", maxLength=200), description="Only these, from waiting_for_answer. All if omitted."),
        ),
        ["kind", "transcribe"],
    ),
]


def automation(cookie):
    now, home = json.loads(ask(cookie, "GET", "/auto")), listing(cookie)
    names = {f["kind"]: name for name, f in own_formats(cookie).items()}
    return dict(
        watched_folder=now["inbox"],
        **(dict(watches_airdrop_only=bool(now.get("airdrop"))) if system.AIRDROP else {}),
        results_folder=now["folder"],
        language=now["language"],
        ai_titles=now["titles"],
        set_recorder_clock=now["clock"],
        erase_from_recorder=now["erase"],
        documents=[names.get(kind, kind) for kind in now["documents"]],
        custom_formats=list(names.values()),
        recorders=[
            dict(id=r["id"], name=r["name"], connected=r["here"], problem=r["problem"], free_bytes=r.get("free"), total_bytes=r.get("bytes"), imported=r.get("made"), checked=r.get("done"), recordings=r.get("all"))
            for r in home["recorders"]
        ],
        recorders_found=now["found"],
        waiting_for_answer=waiting(home),
        problem=now["problem"],
    )


def waiting(now):
    """返事を待っている音声の数・番号と、同じ録音のノート。名前は返さない。"""
    return dict(
        same_as_an_existing_note=len(now["twice"]),
        looks_like_music=len(now["music"]),
        same=[dict(id=r["id"], note=r["note"]) for r in now["twice"]],
        music=[r["id"] for r in now["music"]],
    )


def planned(cookie, documents, language):
    """頼まれた文書の一覧を、受付に渡す形にする。何も変えないうちに確かめる。戻り値の 2 つ目は、指示が置き換わる標準のもの。"""
    rows, changed, saved = [], [], own_formats(cookie)
    standard = {f["kind"]: f for f in json.loads(ask(cookie, "GET", "/formats"))["formats"] if not f["own"]}
    for d in documents:
        name, instructions = (d.get("name") or "").strip(), d.get("instructions")
        if d["kind"] != "custom":
            now = standard[d["kind"]]["templates"][language]
            if instructions and instructions.strip() != now:
                changed.append((d["kind"], now))
            rows.append(dict(kind=d["kind"], template=instructions))
        elif name in saved and instructions not in (None, saved[name]["templates"]["ja"]):
            raise Failed("Nothing was changed. A template with this name exists. Change it with save_template, or leave out instructions.")
        elif name in saved:
            rows.append(dict(kind=saved[name]["kind"]))
        else:
            rows.append(dict(kind=custom_kind(cookie, name, instructions), name=name, template=instructions))
    if len({r["kind"] for r in rows}) < len(rows):
        raise Failed("Nothing was changed. The same document is listed twice.")
    return rows, changed


def configure_automation(cookie, confirm=None, **given):
    if not given:
        raise Failed("Give at least one item to change. automation shows the current settings.")
    lost = [
        text
        for text, wanted in (
            ("delete new recordings from the voice recorder after they are transcribed", given.get("erase_from_recorder")),
            ("unregister the recorder and forget which of its recordings were imported", "remove_recorder" in given),
        )
        if wanted
    ]
    targets, gone = [], []
    if "remove_recorder" in given:
        gone = [[r["id"], r["name"]] for r in json.loads(ask(cookie, "GET", "/auto"))["recorders"] if r["id"] == given["remove_recorder"]]
        targets.append(gone)
    if {"watched_folder", "watch_airdrop"} & given.keys():
        asked = waiting(listing(cookie))
        if count := asked["same_as_an_existing_note"] + asked["looks_like_music"]:
            targets.append(asked)
            lost.append(f"forget {count} audio file(s) that wait for an answer; the files stay")
    documents = None
    if "documents" in given:
        language = given.get("language") or json.loads(ask(cookie, "GET", "/auto"))["language"]
        documents, changed = planned(cookie, given["documents"], language)
        if changed:
            targets.append([changed, [(r.get("name") or r["kind"], r.get("template")) for r in documents]])
            lost.append(f"replace the instructions of the standard template(s) {', '.join(kind for kind, _ in changed)}")
    if lost:
        agreed(confirm, " and ".join(lost), targets)
    if "watch_airdrop" in given and given.get("watched_folder") is not None:
        raise Failed("Nothing was changed. Give either watched_folder or watch_airdrop.")
    for name in ("watched_folder", "results_folder"):
        if given.get(name):
            local(given[name])
    steps = Steps()

    def change(item, action, **values):
        steps.run(item, lambda: ask(cookie, "POST", "/auto", dict(values, action=action)))

    if "language" in given:
        change("language", "language", language=given["language"])
    for name, put, off in (("watched_folder", "inboxPath", "clearInbox"), ("results_folder", "folderPath", "clear")):
        if name in given:
            change(name, put, path=given[name]) if given[name] else change(name, off)
    if documents is not None:
        change("documents", "documents", documents=documents)
    if "register_recorder" in given:
        change("register_recorder", "add", id=given["register_recorder"])
    if "remove_recorder" in given:
        change("remove_recorder", "remove", id=given["remove_recorder"], name=gone[0][1] if gone else None)
    if "rename_recorder" in given:
        change("rename_recorder", "rename", **given["rename_recorder"])
    for name, action in (
        ("watch_airdrop", "airdrop"),
        ("ai_titles", "titles"),
        ("set_recorder_clock", "clock"),
        ("erase_from_recorder", "erase"),
    ):
        if name in given:
            change(name, action, on=given[name])
    return automation(cookie)


def recorder_recordings(cookie, recorder=None, state=None, skip=0):
    found = json.loads(ask(cookie, "GET", f"/recorded/{recorder or '-'}/whole"))
    rows = [r for r in found["rows"] if state in (None, r["state"])]
    shown = [
        dict(id=r["id"], recorder=r["recorder"], recorded=moment(r["made"]), state=r["state"], on_recorder=r["here"],
             note_deleted=r["deleted"], history_id=r.get("history"))
        for r in rows[skip : skip + MAX_LISTED]
    ]
    return dict(
        recordings=shown,
        next_skip=skip + MAX_LISTED if len(rows) > skip + MAX_LISTED else None,
        new=found["new"],
    )


def clear_import_history(cookie, recorder=None, history_ids=None, all_history=False, confirm=None):
    if (history_ids is not None) == all_history or history_ids == []:
        raise Failed("Give either history_ids or all_history.")
    found = json.loads(ask(cookie, "GET", f"/recorded/{recorder or '-'}/whole"))
    available = {r["history"] for r in found["rows"] if r.get("history")}
    ids = sorted(available if all_history else set(history_ids))
    if not ids or not available.issuperset(ids):
        raise Failed("No matching import history. Check recorder_recordings.")
    agreed(confirm, f"permanently clear {len(ids)} recorder import history entries, keeping audio and notes. "
           "Cleared recordings will only be imported manually", recorder, ids)
    ask(cookie, "POST", "/auto", dict(action="clearHistory", ids=ids))
    return dict(cleared=len(ids))


def import_recordings(cookie, recorder=None, ids=(), all_new=False):
    if bool(ids) == bool(all_new):
        raise Failed("Give either ids or all_new.")
    refused = []
    for mark in [None] if all_new else dict.fromkeys(ids):
        try:
            ask(cookie, "POST", "/auto", dict(action="fetch", id=mark, recorder=recorder))
        except Failed as exc:
            if exc.code != 409:
                raise
            refused.append(mark)
    if len(refused) == (1 if all_new else len(dict.fromkeys(ids))):
        raise Failed("Nothing to import. Check that the recorder is connected and registered, give recorder too when several are registered, and see recorder_recordings.")
    return dict(started=True, not_importable=refused, note="The recordings appear in status within about a minute.")


def answer_waiting_audio(cookie, kind, transcribe, ids=None):
    now = listing(cookie)
    if ids is not None:
        key = "music" if kind == "looks_like_music" else "twice"
        if not ids or set(ids) - {r["id"] for r in now[key]}:
            raise Failed("Some of these are not waiting. See automation.")
        now[key] = [r for r in now[key] if r["id"] in ids]
    if kind == "looks_like_music":
        rows = now["music"]
        if rows:
            ask(cookie, "POST", "/auto", dict(action="music", ids=[r["id"] for r in rows], on=transcribe))
    else:
        rows = now["twice"]
        for r in rows:
            ask(cookie, "POST", "/auto", dict(action="twice", id=r["id"], on=transcribe))
    return dict(answered=len(rows))


if not system.AIRDROP:  # この OS にない機能は、道具にも出さない
    TOOLS = [t for t in TOOLS if t["name"] != "answer_waiting_audio"]
    for t in TOOLS:
        t["inputSchema"]["properties"].pop("watch_airdrop", None)
HANDLERS = {t["name"]: globals()[t["name"]] for t in TOOLS}
