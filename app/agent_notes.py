"""AI エージェントの道具のうち、ノートを扱うもの。

本文は返事に含めない。直すときも、エージェントが渡した言葉を当てはめ、直した数だけを返す。
"""

import json
import reports
import system

from agent_base import CONFIRM, KEY, KEYS, TERMS, Failed, all_terms, agreed, ask, find, listing, tool, view

SECOND = dict(type="number", minimum=0, maximum=604800)
SECTION = dict(type="integer", minimum=1, maximum=100000, description="Number of the section, counted from 1. Can be given instead of the time.")

TOOLS = [
    tool(
        "control_work",
        "Stop the current work on a recording, or start stopped or failed work again. Stopping keeps the recording.",
        dict(id=KEY, action=dict(type="string", enum=["stop", "restart"])),
        ["id", "action"],
    ),
    tool(
        "separate_speakers",
        "Separate the speakers of a finished transcript again with the given number of speakers. Corrected text and "
        "speaker names are kept where possible. Follow it with status.",
        dict(id=KEY, speakers=dict(type="integer", minimum=1, maximum=8)),
        ["id", "speakers"],
    ),
    tool(
        "retranscribe",
        "Transcribe a finished recording again: all of it, the part between two times, or the given sections. The current text does "
        "not change: when status shows new_transcript_waiting, the user compares the two in the app, or "
        "resolve_retranscription settles it.",
        dict(
            id=KEY,
            start_seconds=SECOND,
            end_seconds=SECOND,
            sections=dict(type="array", maxItems=100000, items=SECTION, description="Numbers of the sections, counted from 1."),
            use_glossary=dict(type="boolean", default=True, description="Use the user's glossary."),
            model=dict(type="string", maxLength=200, description="Installed correction model, including for meeting materials when the first run used no AI."),
            terms=dict(TERMS, description="Extra names and terms for this time."),
            terms_file=dict(type="string", description="Absolute path of a .txt file with such terms, one per line: correct, or wrong → correct."),
        ),
        ["id"],
    ),
    tool(
        "resolve_retranscription",
        "Show, use or discard the result of retranscribe. show lists the changed sections by number and time, without "
        "text. use replaces the changed sections except those edited by hand, or exactly the given sections.",
        dict(
            id=KEY,
            action=dict(type="string", enum=["show", "use", "discard"]),
            sections=dict(type="array", maxItems=100000, items=SECTION, description="With use: only these sections, as numbered by show."),
            confirm=CONFIRM,
        ),
        ["id", "action"],
        destructive=True,
    ),
    tool("rename_note", "Change the title of a note.", dict(id=KEY, title=dict(type="string", maxLength=200)), ["id", "title"]),
    tool(
        "rename_speaker",
        "Change a speaker name, such as Speaker 1 (話者1 in Japanese recordings), everywhere in the note, or only in "
        "the section at at_seconds. Give current_name, at_seconds or both.",
        dict(
            id=KEY,
            new_name=dict(type="string", maxLength=32),
            current_name=dict(type="string", maxLength=32),
            at_seconds=SECOND,
        ),
        ["id", "new_name"],
    ),
    tool(
        "replace_text",
        "Replace a word or phrase everywhere in a transcript. Returns only how many times it was replaced.",
        dict(id=KEY, find=dict(type="string", maxLength=500), replace=dict(type="string", maxLength=500), confirm=CONFIRM),
        ["id", "find", "replace"],
        destructive=True,
    ),
    tool(
        "section_tags",
        "Show counts and section numbers by label after a split. manual lists sections changed by hand. "
        "Use edit_section to change a label.",
        dict(id=KEY),
        ["id"],
        read_only=True,
    ),
    tool(
        "edit_section",
        "Change one section, chosen by at_seconds or section. split: in two at at_seconds, or after after_characters "
        "characters. join: to the section before it. set_text: replace text. revert: restore original text. "
        "set_tag: change a label after a split.",
        dict(
            id=KEY,
            action=dict(type="string", enum=["split", "join", "set_text", "revert", "set_tag"]),
            tag=dict(type="string", enum=[*reports.PARTS, "ai"], description="With set_tag. ai removes a manual label."),
            at_seconds=SECOND,
            section=SECTION,
            after_characters=dict(type="integer", minimum=1, maximum=100000),
            text=dict(type="string", maxLength=20000, description="With set_text."),
            speaker=dict(type="string", maxLength=32, description="Speaker of the second half. Same speaker if omitted."),
            confirm=CONFIRM,
        ),
        ["id", "action"],
        destructive=True,
    ),
    tool(
        "possible_misrecognitions",
        "Check marks for possible misrecognition. show returns times and reasons, never transcript text. "
        "dismiss clears one mark or all these marks without changing the transcript.",
        dict(id=KEY, action=dict(type="string", enum=["show", "dismiss"], default="show"),
             mark=dict(type="integer", minimum=0, maximum=10**9), confirm=CONFIRM),
        ["id"],
        destructive=True,
    ),
    tool(
        "possible_gaps",
        "Speech that may be missing from the transcript. show gives the times, add puts the heard words into the text, "
        "and dismiss removes the mark. Give mark from show for one of them, or omit it for all.",
        dict(id=KEY, action=dict(type="string", enum=["show", "add", "dismiss"], default="show"), mark=dict(type="integer", minimum=0, maximum=10**9), confirm=CONFIRM),
        ["id"],
        destructive=True,
    ),
    tool(
        "omitted_audio",
        "Sounds that were left out of the transcript because the recognizers disagreed. Most are noise, some are speech. "
        "show gives the times and heard (2 or 3 means more likely speech), never the words. add puts one of them into the text "
        "as a new section and needs mark. dismiss removes one mark, or all of them without mark.",
        dict(id=KEY, action=dict(type="string", enum=["show", "add", "dismiss"], default="show"), mark=dict(type="integer", minimum=0, maximum=10**9), confirm=CONFIRM),
        ["id"],
        destructive=True,
    ),
    tool(
        "delete_notes",
        "Permanently delete notes with their transcripts, documents and audio in HereScribe. Cannot be undone. Original files are "
        "not deleted" + (": a WAV that came by AirDrop stays in the audio folder." if system.AIRDROP else "."),
        dict(ids=KEYS, confirm=CONFIRM),
        ["ids"],
        destructive=True,
    ),
    tool(
        "delete_audio",
        "Permanently delete only the audio of finished notes. Transcripts and documents stay. Cannot be undone.",
        dict(ids=KEYS, confirm=CONFIRM),
        ["ids"],
        destructive=True,
    ),
]


def note_of(cookie, key):
    return json.loads(ask(cookie, "GET", f"/jobs/{key}/note"))


def edit(cookie, key, note, **change):
    ask(cookie, "PUT", f"/jobs/{key}/note", dict(dict(version=note["version"], changes={}), **change))


def ends(note):
    """区間の終わり。記録がなければ、次の区間の始まりまで。最後は、録音の終わりまで。それも分からなければ、時刻では選べない。"""
    parts = note["parts"]
    return [p["end"] if p["end"] is not None else q["start"] for p, q in zip(parts, [*parts[1:], dict(start=note["duration"] or parts[-1]["start"])])]


def section_at(note, seconds):
    found = [i for i, (p, end) in enumerate(zip(note["parts"], ends(note))) if p["start"] <= seconds < end]
    if len(found) != 1:
        raise Failed("There is no single section at that time. Give the number of the section where possible.")
    return found[0]


def control_work(cookie, id, action):
    ask(cookie, "POST", f"/jobs/{id}/{action}")
    return view(find(cookie, id))


def separate_speakers(cookie, id, speakers):
    ask(cookie, "POST", f"/jobs/{id}/voices", dict(count=speakers))
    return view(find(cookie, id))


def numbered(note, sections):
    """1 から数えた番号を、0 から数えた番号にする。"""
    if any(n > len(note["parts"]) for n in sections):
        raise Failed(f"There are only {len(note['parts'])} sections.")
    return [n - 1 for n in sections]


def retranscribe(cookie, id, start_seconds=None, end_seconds=None, sections=None, use_glossary=True, terms=(), terms_file=None, model=None):
    terms = all_terms(terms, terms_file)
    note, more = note_of(cookie, id), {}
    if model is not None:
        more["corrector"] = model
    if terms or not use_glossary:
        saved = json.loads(ask(cookie, "GET", "/dictionary"))["rows"] if use_glossary else []
        extra = [[t.get("wrong", ""), t["correct"]] for t in terms]
        wrongs = {w for w, _ in extra if w}
        more["terms"] = (extra + [r for r in saved if r not in extra and r[0] not in wrongs])[:150]
    if sections is None:
        chosen = between(note, start_seconds or 0, end_seconds)
    elif sections and start_seconds is None and end_seconds is None:
        chosen = numbered(note, sections)
    else:
        raise Failed("Give either sections or times.")
    ask(cookie, "POST", f"/jobs/{id}/redo", dict(more, version=note["version"], sections=chosen))
    return dict(view(find(cookie, id)), sections=len(set(chosen)))


def between(note, start_seconds, end_seconds):
    parts, until = note["parts"], float("inf") if end_seconds is None else end_seconds
    if until <= start_seconds:
        raise Failed("end_seconds must be after start_seconds.")
    chosen = [i for i, (p, end) in enumerate(zip(parts, ends(note))) if p["start"] < until and end > start_seconds]
    if not chosen:
        raise Failed("There is no speech between these times.")
    return chosen


def resolve_retranscription(cookie, id, action, sections=None, confirm=None):
    if not find(cookie, id).get("redo"):
        raise Failed("There is no new transcript waiting.")
    if action == "discard":
        waiting = json.loads(ask(cookie, "GET", f"/jobs/{id}/redo"))
        if any(r["diff"] for r in waiting["rows"]):  # 変わった所がなければ、失うものもない
            agreed(confirm, "discard the new transcript", id, waiting["id"])
        ask(cookie, "DELETE", f"/jobs/{id}/redo", dict(id=waiting["id"]))
        return dict(replaced_sections=0)
    waiting = json.loads(ask(cookie, "GET", f"/jobs/{id}/redo"))
    changed = {n: r for n, r in enumerate(waiting["rows"]) if r["diff"]}
    if action == "show":
        return dict(
            changed_sections=[
                dict(section=None if r["index"] is None else r["index"] + 1, at_seconds=round(r["start"], 1), edited_by_hand=r["edited"])
                for r in changed.values()
            ],
            **({} if changed else dict(note="Nothing changed. Discard it before transcribing again.")),
        )
    if sections is None:
        chosen = [n for n, r in changed.items() if not r["edited"] and r["index"] is not None]
    else:
        chosen = [n for n, r in changed.items() if r["index"] is not None and r["index"] + 1 in sections]
        if len(chosen) != len(set(sections)):
            raise Failed("One of these sections has no new text. See show.")
    if not chosen:
        raise Failed("Nothing can be used as it is: the changed sections were edited by hand. See show, then give sections, or discard.")
    lost, over = len(changed) - len(chosen), sum(changed[n]["edited"] for n in chosen)
    said = [f"discard the new text of {lost} other section(s)"] if lost else []
    said += [f"replace {over} section(s) that were edited by hand"] if over else []
    if said:
        agreed(confirm, " and ".join(said), id, waiting["id"], waiting["version"], chosen)
    ask(cookie, "PUT", f"/jobs/{id}/redo", dict(id=waiting["id"], version=waiting["version"], rows=chosen))
    return dict(replaced_sections=len(chosen), not_used=lost)


def rename_note(cookie, id, title):
    ask(cookie, "POST", f"/jobs/{id}/name", dict(name=title))
    return dict(id=id, renamed=True)


def rename_speaker(cookie, id, new_name, current_name=None, at_seconds=None):
    if current_name is None and at_seconds is None:
        raise Failed("Give current_name, at_seconds or both.")
    note = note_of(cookie, id)
    rows = enumerate(note["parts"]) if at_seconds is None else [(i := section_at(note, at_seconds), note["parts"][i])]
    chosen = [i for i, p in rows if current_name is None or p["speaker"] == current_name]
    if not chosen:
        raise Failed("No such speaker there. Ask the user for the name shown in the app.")
    edit(cookie, id, note, speakers={str(i): new_name for i in chosen})
    return dict(changed_sections=len(chosen))


def replace_text(cookie, id, find, replace, confirm=None):
    if not find or find == replace:
        raise Failed("find must not be empty or the same as replace.")
    note = note_of(cookie, id)
    changes = {str(i): p["text"].replace(find, replace) for i, p in enumerate(note["parts"]) if find in p["text"]}
    count = sum(p["text"].count(find) for p in note["parts"])
    if changes:
        if not replace:
            agreed(confirm, "delete this text everywhere in the transcript", id, find, note["version"])
        edit(cookie, id, note, changes=changes)
    return dict(replaced=count, note="Documents made earlier do not change. Create them again if needed." if count else "Not found.")


def section_tags(cookie, id):
    note = note_of(cookie, id)
    groups = {key: [] for key in reports.PARTS}
    manual = []
    if any(p.get("tag") for p in note["parts"]):
        for number, part in enumerate(note["parts"], 1):
            groups[part.get("tag") or reports.UNSURE].append(number)
            if part.get("handTag"):
                manual.append(number)
    return dict(judge=note.get("tagJudge"), manual=manual,
                tags={k: dict(count=len(rows), sections=rows) for k, rows in groups.items()})


def edit_section(cookie, id, action, at_seconds=None, section=None, after_characters=None, text=None, speaker=None, confirm=None, tag=None):
    note = note_of(cookie, id)
    if (at_seconds is None) == (section is None):
        raise Failed("Give either at_seconds or section.")
    i = section_at(note, at_seconds) if section is None else numbered(note, [section])[0]
    part = note["parts"][i]
    if action == "set_tag":
        if tag is None:
            raise Failed("tag is required.")
        if not any(p.get("tag") for p in note["parts"]):
            raise Failed("Use create_document with kind split first.")
        hand = None if tag == "ai" else tag
        changed = bool(part.get("handTag")) if hand is None else hand != part.get("tag")
        if changed:
            if part.get("handTag"):
                agreed(confirm, "discard the manual label of this section", id, i, note["version"], part.get("aiTag"), tag)
            ask(cookie, "PUT", f"/jobs/{id}/tag", dict(version=note["version"], ref=part["refs"][0], tag=hand))
        return dict(changed=changed, section=i + 1, tag=hand or part.get("aiTag") or reports.UNSURE)
    if tag is not None:
        raise Failed("Use tag only with set_tag.")
    if action in ("set_text", "revert"):
        new = part["original"] if action == "revert" else text
        if new is None:
            raise Failed("text is required.")
        if new != part["text"]:
            if part["text"] != part["original"] or not new.strip():
                agreed(confirm, "discard the current text of this section, which was edited by hand" if part["text"] != part["original"] else "empty this section", id, i, note["version"], new)
            edit(cookie, id, note, changes={str(i): new})
        return dict(changed=new != part["text"], section=i + 1)
    if action == "join":
        if not i:
            raise Failed("The first section has nothing before it.")
        edit(cookie, id, note, join=i)
        return dict(sections=len(note["parts"]) - 1)
    before = 0
    if after_characters:
        return split(cookie, id, note, i, after_characters, speaker)
    if at_seconds is None:
        raise Failed("Give at_seconds or after_characters.")
    for end, start, _ in part.get("cues") or []:  # 文字ごとの時刻から、分ける文字の位置を決める
        if start >= at_seconds:
            break
        before = end
    else:
        raise Failed("The section cannot be split at that time.")
    return split(cookie, id, note, i, round(before / len(part["original"]) * len(part["text"])), speaker)


def split(cookie, id, note, i, at, speaker):
    part = note["parts"][i]
    if not part["text"][:at].strip() or not part["text"][at:].strip():
        raise Failed("The section cannot be split at that time.")
    edit(cookie, id, note, split=dict(index=i, at=at, speaker=speaker or part["speaker"] or ("Unknown speaker" if find(cookie, id)["language"] == "en" else "話者不明")))
    return dict(sections=len(note["parts"]) + 1)


def possible_misrecognitions(cookie, id, action="show", mark=None, confirm=None):
    rows = [r for r in note_of(cookie, id)["doubts"] if "review" in r and mark in (None, r["id"])]
    if action == "show":
        return dict(marks=[dict(mark=r["id"], at_seconds=r["time"], end_seconds=r["end"],
                                reason=r["review"]) for r in rows])
    if not rows or action != "dismiss":
        raise Failed("There is no such mark or action.")
    agreed(confirm, f"remove {len(rows)} possible misrecognition mark(s) only", id, [r["id"] for r in rows])
    for r in rows:
        ask(cookie, "POST", f"/jobs/{id}/doubts", dict(id=r["id"]))
    return dict(dismissed=len(rows))


def possible_gaps(cookie, id, action="show", mark=None, confirm=None):
    note = note_of(cookie, id)
    rows = [r for r in note["doubts"] if not {"review", "heard"} & r.keys() and mark in (None, r["id"])]
    if action == "show":
        return dict(marks=[dict(mark=r["id"], at_seconds=round(r["time"], 1)) for r in rows])
    if not rows:
        raise Failed("There is no such mark.")
    if action == "dismiss":
        agreed(confirm, f"remove {len(rows)} mark(s) of possibly missing speech", id, [r["id"] for r in rows])
    version = note["version"]
    for r in rows:
        data = dict(id=r["id"], use=True, version=version) if action == "add" else dict(id=r["id"])
        version = json.loads(ask(cookie, "POST", f"/jobs/{id}/doubts", data)).get("version")
    return dict(added=len(rows)) if action == "add" else dict(dismissed=len(rows))


def omitted_audio(cookie, id, action="show", mark=None, confirm=None):
    note = note_of(cookie, id)
    rows = [r for r in note["doubts"] if "heard" in r and mark in (None, r["id"])]
    if action == "show":
        return dict(marks=[dict(mark=r["id"], at_seconds=round(r["time"], 1), end_seconds=round(r["end"], 1), heard=r["heard"]) for r in rows])
    if not rows:
        raise Failed("There is no such mark.")
    if action == "add":
        if mark is None:
            raise Failed("Give the mark to add. Most of these sounds are noise.")
        done = json.loads(ask(cookie, "POST", f"/jobs/{id}/doubts", dict(id=mark, use=True, version=note["version"])))
        return dict(added=1, section=done["index"] + 1)
    agreed(confirm, f"remove {len(rows)} mark(s) of sounds left out of the transcript", id, [r["id"] for r in rows])
    for r in rows:
        ask(cookie, "POST", f"/jobs/{id}/doubts", dict(id=r["id"]))
    return dict(dismissed=len(rows))


def existing(cookie, ids):
    if not ids:
        raise Failed("Give at least one id.")
    found = {j["id"]: j for j in listing(cookie)["items"] if j["state"] != "deleting"}
    if missing := [key for key in ids if key not in found]:
        raise Failed(f"Nothing was changed. No such recording: {', '.join(missing)}")
    return [found[key] for key in dict.fromkeys(ids)]


def delete_notes(cookie, ids, confirm=None):
    rows = existing(cookie, ids)
    agreed(confirm, f"permanently delete {len(rows)} note(s), with transcripts, documents and audio", [[j["id"], j["mark"]] for j in rows])
    kept = []
    for j in rows:
        try:
            ask(cookie, "DELETE", f"/jobs/{j['id']}", dict(mark=j["mark"]))
        except Failed as exc:
            if exc.code not in (404, 409):
                raise
            kept += [j["id"]] if exc.code == 409 else []
    return dict(deleting=len(rows) - len(kept), **(dict(kept_because_changed=kept) if kept else {}))


def delete_audio(cookie, ids, confirm=None):
    rows = existing(cookie, ids)
    agreed(confirm, f"permanently delete the audio of {len(rows)} note(s)", [j["id"] for j in rows])
    done = json.loads(ask(cookie, "POST", "/sounds", dict(ids=[j["id"] for j in rows])))["deleted"]
    return dict(deleted=len(done), skipped=len(rows) - len(done))


HANDLERS = {t["name"]: globals()[t["name"]] for t in TOOLS}
