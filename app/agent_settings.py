"""AI エージェントの道具のうち、設定・バックアップ・AI モデル・本体を扱うもの。

メールの宛先は返事に含めない。
道具を作らないもの：Gmail のアプリパスワードの入力と、スマホの登録の許可。どちらも、本人が画面で行う。
"""

import hashlib
import json
from pathlib import Path
import time

import connect
import llm
import system
from agent_base import CONFIRM, KEY, Failed, Steps, absolute, agreed, ask, find, listing, local, moment, request, tool, write_new

SWITCH = dict(type="boolean")
SETTINGS_LIMIT = 8_000_000
NO_MAIL = "The user has to enter the Gmail account and app password in the app first."

TOOLS = [
    tool("settings", "Show the settings of the app, the AI models, storage, backup progress and updates.", {}, read_only=True),
    tool(
        "change_settings",
        "Change the settings of the app. Only the given items change. If new limits would delete notes or audio at "
        "once, nothing changes until confirm is given.",
        dict(
            keep_audio_days=dict(type="integer", minimum=0, maximum=3650, description="Delete audio after this many days. 0 keeps it."),
            keep_notes_days=dict(type="integer", minimum=0, maximum=3650, description="Delete notes after this many days. 0 keeps them."),
            audio_limit_gb=dict(type="integer", minimum=0, maximum=100000, description="Delete the oldest audio above this size. 0 is no limit."),
            audio_limit_percent=dict(type="integer", minimum=10, maximum=100, description="Delete down to this share of the limit."),
            audio_folder=dict(type="string", description="Existing folder for audio. Current audio moves there. Empty: inside the app's own data folder."),
            start_at_login=SWITCH,
            desktop_icon=SWITCH,
            check_updates=SWITCH,
            mail_when_done=dict(type="boolean", description="Needs a Gmail account and app password, which the user enters in the app."),
            mail_account=dict(type="string", maxLength=254, description="Gmail address that sends the notice. The user then enters its app password in the app."),
            forget_mail_account=dict(type="boolean", description="true: delete the Gmail account, its app password and the address."),
            mail_to=dict(type="string", maxLength=254, description="Address that receives the notice."),
            mail_subject=dict(type="string", maxLength=200),
            mail_body=dict(type="string", maxLength=4000),
            confirm=CONFIRM,
        ),
        destructive=True,
    ),
    tool("send_test_mail", "Send a test notice to the address in the settings. It contains no recording, text or title, only sample words and a link with the id of the newest note.", {}, outside=True),
    tool(
        "ai_model",
        "Choose the local AI model for correction and documents. use downloads it first if needed (often 10 to 20 GB); "
        "settings shows the progress.",
        dict(
            action=dict(type="string", enum=["use", "cancel_download", "add_to_list", "remove_from_list", "restore_list", "open_list_file"]),
            name=dict(type="string", maxLength=200, description="Ollama model name. Needed for use, add_to_list and remove_from_list."),
            confirm=CONFIRM,
        ),
        ["action"],
        destructive=True,
    ),
    tool(
        "backup",
        "Back up all notes to one zip file in a folder, or restore notes from such a file. Runs in the background; "
        "settings shows the progress. Restoring adds missing notes and never overwrites.",
        dict(
            action=dict(type="string", enum=["save", "restore", "cancel", "open_folder"]),
            path=dict(type="string", description="Absolute path: an existing folder for save, the zip file for restore."),
            include_audio=dict(type="boolean", default=True),
        ),
        ["action"],
    ),
    tool(
        "settings_file",
        "Save all settings, templates and the glossary to a file, restore them from such a file, or reset the "
        "settings. Restoring and resetting replace the current settings.",
        dict(
            action=dict(type="string", enum=["save", "restore", "reset"]),
            path=dict(type="string", description="Absolute path: an existing folder for save, the file for restore."),
            include_auto_delete=dict(type="boolean", default=False, description="Also restore the limits that delete old notes and audio."),
            confirm=CONFIRM,
        ),
        ["action"],
        destructive=True,
    ),
    tool(
        "phone_access",
        "Show or change access from the user's phones and computers over Tailscale. Approving a new device and typing "
        "its number can only be done by the user in the app. open_page opens the Tailscale page the user has to act on.",
        dict(
            action=dict(type="string", enum=["show", "on", "off", "remove_device", "open_page"], default="show"),
            device=dict(type="string", maxLength=64, description="Id of the device to remove."),
            confirm=CONFIRM,
        ),
        destructive=True,
    ),
    tool(
        "app",
        "Open the app in the browser, open the audio folder, check for a new version, install it, hide its notice, or "
        "quit the app. Quitting pauses unfinished work until the app is opened again.",
        dict(action=dict(type="string", enum=["open", "open_audio_folder", "check_update", "install_update", "skip_update", "quit"]), note=dict(KEY, description="With open: show this note."), confirm=CONFIRM),
        ["action"],
        destructive=True,
        outside=True,
    ),
]


def settings(cookie):
    def get(path):
        return json.loads(ask(cookie, "GET", path))

    keep, place, letter, new, models, saved = map(get, ("/keep", "/place", "/mail", "/update", "/llm", "/backup"))
    usage = listing(cookie)["usage"]
    return dict(
        version=new["version"],
        new_version=(new["new"] or {}).get("version"),
        update_step=new["phase"],
        check_updates=new["auto"],
        keep_audio_days=keep["audio"],
        keep_notes_days=keep["result"],
        audio_limit_gb=keep["limit"],
        audio_limit_percent=keep["percent"],
        used_bytes=keep["bytes"],
        audio_bytes=keep["audioBytes"],
        free_bytes=keep["free"],
        audio_folder=place["path"],
        start_at_login=get("/login")["on"],
        desktop_icon=get("/icon")["on"],
        mail_when_done=letter["on"],
        mail_ready=bool(letter["account"] and letter["password"]),
        most_bytes_per_recording=usage["availableBytes"],
        most_seconds_per_recording=usage["longest"],
        audio_waiting_to_move=place["waiting"],
        backup_would_hold=dict(notes=saved["notes"], audio_bytes=saved["audioBytes"]),
        update_percent=new["percent"],
        ai_model=models["current"],
        ai_models=[dict(name=m["name"], installed=m["installed"], too_big=m["big"]) for m in models["models"]],
        ai_download=models["download"],
        backup=dict(step=saved["phase"], percent=saved["percent"], last={k: v for k, v in saved["last"].items() if k != "name"} if saved["last"] else None),
        problems=[x["problem"] for x in (place, letter, new, models, saved) if x["problem"]],
    )


def change_settings(cookie, confirm=None, **given):
    limits = dict(keep_audio_days="audio", keep_notes_days="result", audio_limit_gb="limit", audio_limit_percent="percent")
    names = dict(mail_when_done="on", mail_account="account", mail_to="to", mail_subject="subject", mail_body="body")
    if not given:
        raise Failed("Give at least one item to change. settings shows the current ones.")
    if given.get("forget_mail_account") and any(name.startswith("mail_") for name in given):
        raise Failed("Give forget_mail_account without the other mail items.")
    letter, lost, steps = {k: given[name] for name, k in names.items() if name in given}, [], Steps()
    targets = [given]
    # 変える前に、確かめられるものをすべて確かめる。
    if limits.keys() & given.keys():
        now = json.loads(ask(cookie, "GET", "/keep"))
        wanted = {k: given.get(name, now[k]) for name, k in limits.items()}
        gone = json.loads(ask(cookie, "POST", "/keep", dict(wanted, trial=True)))
        if gone["notes"] or gone["audio"]:
            lost.append(f"delete {gone['notes']} note(s) and the audio of {gone['audio']} more at once")
        if wanted["limit"] != now["limit"] or wanted["percent"] != now["percent"]:
            if wanted["limit"]:
                lost.append(f"from now on delete the oldest audio above {wanted['percent']}% of {wanted['limit']} GB")
        targets.append(gone)
    if letter and letter != dict(on=False):
        lost.append("change the notice that is sent by mail, which can contain the title of a note")
    if letter or given.get("forget_mail_account"):
        mail = json.loads(ask(cookie, "GET", "/mail"))
        targets.append([mail[k] for k in ("turn", "account", "to", "subject", "body", "on")])
        if letter.get("account") == mail["account"]:
            del letter["account"]
    if letter.get("account") is not None and letter.get("on"):
        raise Failed("Nothing was changed. After changing the Gmail account, the user has to enter its app password in the app. Turn the notice on after that.")
    if "account" in letter:
        lost.append("replace the Gmail account and delete the app password of the current one")
    if given.get("forget_mail_account"):
        lost.append("delete the Gmail account, its app password and the address of the notice")
    if letter.get("on"):
        if not (mail["account"] and mail["password"]):
            raise Failed(f"Nothing was changed. {NO_MAIL}")
    if given.get("audio_folder"):
        local(given["audio_folder"])
    if lost:
        agreed(confirm, " and ".join(lost), targets)
    if limits.keys() & given.keys():
        steps.run("limits", lambda: ask(cookie, "POST", "/keep", dict(wanted, agreed=gone)))
    if "audio_folder" in given:
        folder = given["audio_folder"]
        steps.run("audio_folder", lambda: ask(cookie, "POST", "/place", dict(action="path", path=folder) if folder else dict(action="clear")))
    for name, path in (("start_at_login", "/login"), ("desktop_icon", "/icon")):
        if name in given:
            steps.run(name, lambda: ask(cookie, "POST", path, dict(on=given[name])))
    if "check_updates" in given:
        steps.run("check_updates", lambda: ask(cookie, "POST", "/update", dict(action="auto", on=given["check_updates"])))
    if letter:
        steps.run("mail", lambda: ask(cookie, "POST", "/mail", dict(letter, action="save", seen=mail["seen"])))
    if given.get("forget_mail_account"):
        steps.run("forget_mail_account", lambda: ask(cookie, "POST", "/mail", dict(action="forget", turn=mail["turn"])))
    return settings(cookie)


def send_test_mail(cookie):
    try:
        now = json.loads(ask(cookie, "POST", "/mail", dict(action="test")))
    except Failed as exc:
        raise Failed(NO_MAIL if exc.code == 409 else str(exc)) from None
    if not now["sent"]:
        raise Failed(now["problem"] or "The test notice could not be sent.")
    return dict(sent=True)


def ai_model(cookie, action, name=None, confirm=None):
    step = dict(use="use", cancel_download="cancel", add_to_list="add", remove_from_list="remove", restore_list="restore", open_list_file="edit")[action]
    if step in ("use", "add", "remove") and not name:
        raise Failed("name is required.")
    if step in ("restore", "remove"):
        now = json.loads(ask(cookie, "GET", "/llm"))
        file = Path(now["file"])
        listing = file.read_text(encoding="utf-8") if file.is_file() else ""
        if step == "restore" and now["edited"]:
            agreed(confirm, "put the list of AI models back to how it started, with the user's own entries and notes removed", listing)
        if step == "remove":
            try:
                gone = llm.lines_of(name, listing)
            except ValueError:
                raise Failed("This is not a model name.") from None
            if any(x.partition("#")[2].strip() for x in gone):
                agreed(confirm, "remove this model from the list with the note written there", gone)
    status, _ = request(cookie, "POST", "/llm", json.dumps(dict(action=step, name=name)))
    now = json.loads(ask(cookie, "GET", "/llm"))
    if status != 200:
        raise Failed(now["problem"] or "This model cannot be used, or another one is being downloaded.")
    return dict(ai_model=now["current"], download=now["download"], models=[m["name"] for m in now["models"]])


def backup(cookie, action, path=None, include_audio=True):
    if action == "cancel":
        ask(cookie, "POST", "/backup", dict(action="cancel"))
        return dict(cancelling=True, note="settings shows when it has stopped.")
    if action == "open_folder":
        ask(cookie, "POST", "/backup", dict(action="open"))
        return dict(done=True)
    if not path:
        raise Failed("path is required.")
    path = local(path) if action == "save" else absolute(path)
    if not path.exists() or action == "restore" and not path.is_file():
        raise Failed("The file was not found.")
    step = dict(action="export", audio=include_audio) if action == "save" else dict(action="import")
    ask(cookie, "POST", "/backup", dict(step, path=str(path)))
    return dict(started=True, note="settings shows the progress and the result.")


def settings_file(cookie, action, path=None, include_auto_delete=False, confirm=None):
    if action == "reset":
        seen = json.loads(ask(cookie, "POST", "/settings", dict(action="look")))["seen"]
        agreed(confirm, "put the settings back to how they started and unregister the voice recorders", seen)
        return dict(could_not_reset=json.loads(ask(cookie, "POST", "/settings", dict(action="reset", seen=seen)))["todo"])
    if not path:
        raise Failed("path is required.")
    path = absolute(path)
    if action == "save":
        data = json.dumps(json.loads(ask(cookie, "GET", "/settings")), ensure_ascii=False, indent=1).encode()
        file = write_new(local(path), f"HereScribe-settings_{moment(time.time())[:10]}.json", lambda out: out.write(data))
        return dict(file=str(file), note="Not encrypted. It holds the glossary and mail address.")
    if not path.is_file() or path.stat().st_size > SETTINGS_LIMIT:
        raise Failed("The settings file was not found.")
    raw = path.read_bytes()  # 1 度だけ読み、確かめたものをそのまま使う
    try:
        data = json.loads(raw.decode("utf-8-sig"))
        gone = json.loads(ask(cookie, "POST", "/settings", dict(action="look", file=data)))
    except (Failed, ValueError):
        raise Failed("This is not a settings file, or it is damaged.") from None
    lost = "replace the current settings, templates and glossary"
    if include_auto_delete and (gone["notes"] or gone["audio"]):
        lost += f", and delete {gone['notes']} note(s) and the audio of {gone['audio']} more at once"
    mail = gone["mail"]
    if mail["to"]:
        lost += ", change the address that receives the notices to the one in the file"
    if mail["on"]:
        lost += ", turn on the notices by mail"
    if mail["names"]:
        lost += ", send titles, file names or document names in these notices"
    if mail["password"]:
        lost += ", replace the Gmail account and delete its app password"
    if gone["shared"]:
        lost += ", use a folder that is shared over the network"
    if include_auto_delete:
        lost += f", and from now on delete audio after {data['keep']['audio']} and notes after {data['keep']['result']} days (0 is never)"
        if data["keep"]["limit"]:
            lost += f", and the oldest audio above {data['keep']['percent']}% of {data['keep']['limit']} GB"
    agreed(confirm, lost, hashlib.sha256(raw).hexdigest(), gone["seen"], gone["mark"] if include_auto_delete else "")
    done = json.loads(ask(cookie, "POST", "/settings", dict(action="restore", file=data, trim=include_auto_delete, agreed=gone)))
    return dict(user_still_has_to_set=done["todo"])


def phone_access(cookie, action="show", device=None, confirm=None):
    known = [[d["id"], d["name"]] for d in json.loads(ask(cookie, "GET", "/remote"))["list"]] if action in ("off", "remove_device") else []
    if action == "on":
        ask(cookie, "POST", "/remote", dict(action="on"))
    elif action == "off":
        agreed(confirm, "turn access off and unregister all phones and computers", known)
        ask(cookie, "POST", "/remote", dict(action="off", seen=known))
    elif action == "remove_device":
        if not device:
            raise Failed("device is required.")
        agreed(confirm, "unregister this device", [d for d in known if d[0] == device])
        ask(cookie, "POST", "/remote", dict(action="remove", id=device, seen=known))
    elif action == "open_page":
        ask(cookie, "POST", "/remote", dict(action="page"))
    now = json.loads(ask(cookie, "GET", "/remote"))
    devices = [dict(id=d["id"], name=d["name"], added=moment(d["added"]), in_use=d["active"]) for d in now["list"]]
    return dict(state=now["phase"], problem=now["problem"], devices=devices)


def app(cookie, action, note=None, confirm=None):
    if action == "open":
        system.show(connect.OPENER if not note else f"http://{connect.HOST}/#note-{find(cookie, note)['id']}")
    elif action == "open_audio_folder":
        ask(cookie, "POST", "/place", dict(action="open"))
    elif action == "quit":
        if any(j["state"] in ("uploading", "running", "queued") for j in listing(cookie)["items"]):
            agreed(confirm, "stop the work in progress until the app is opened again; a file still being received is lost")
        ask(cookie, "POST", "/quit", {})
    else:
        step = dict(check_update="check", install_update="install", skip_update="skip")[action]
        now = json.loads(ask(cookie, "POST", "/update", dict(action=step)))
        return dict(version=now["version"], new_version=(now["new"] or {}).get("version"), step=now["phase"], note="settings shows the result.")
    return dict(done=True)


HANDLERS = {t["name"]: globals()[t["name"]] for t in TOOLS}
