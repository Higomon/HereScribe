"""このソフト全体の設定を、1 つのファイルに保存し、別のパソコンで戻す。初めの状態にも戻す。

ノートと録音、メールのパスワード、登録した端末とレコーダーは入れない。
ファイルは外から来たものとして扱い、すべて確かめてから変える。フォルダは、家のフォルダからの場所で控える。名前や OS の違うパソコンでも通じる。
"""

import json
from pathlib import Path
import subprocess
import sys

import audio_place
import auto
import config
import dictionary
import formats
import jobs
import llm
import login_start
import mail
import make_launcher
import ollama
import remote
import reports
import retention
import system
import update

FORMAT = "herescribe-settings/1"
SWITCHES = ("titles", "clock", "erase")


def portable(folder):
    path = Path(folder)
    return "~/" + path.relative_to(Path.home()).as_posix() if folder and path.is_relative_to(Path.home()) else folder


def here(folder):
    """このパソコンで使える場所。なければ空。"""
    path = Path.home() / folder[2:] if folder.startswith("~/") else Path(folder)
    parent = path.parent if path.name == audio_place.NAME else path
    try:
        fine = folder and path.is_absolute() and parent.is_dir() and not config.in_cloud(path)
    except OSError:
        fine = False
    return str(path) if fine else ""


def pack():
    """今の設定。"""
    settings = auto.automation.settings
    with settings.lock:
        inbox = settings["inbox"]
        flow = dict(
            language=settings["language"],
            documents=[p["kind"] for p in settings["documents"]],
            folder=portable(settings["folder"]),
            airdrop=bool(inbox and inbox.get("airdrop")),
            inbox="" if not inbox or inbox.get("airdrop") else portable(inbox["path"]),
            recorders=len(settings["recorders"]),
            **{k: settings[k] for k in SWITCHES},
        )
    chosen = ollama.saved()
    with mail.lock:
        letter = {k: mail.state[k] for k in ("on", "account", "to", "subject", "body")}
    return dict(
        format=FORMAT,
        version=update.VERSION,
        dictionary=dictionary.rows(),
        formats=formats.load(),
        auto=flow,
        audio=portable(audio_place.state["folder"]),
        keep=jobs.keeper.policy.view(),
        mail=letter,
        ai=chosen.get("pending") or chosen.get("choice") or "",
        update=update.state["auto"],
        login=login_start.enabled(),
        icon=make_launcher.placed(),
        devices=len(remote.registry.list()),
    )


def need(fine):
    if not fine:
        raise ValueError


def check(data):
    """形の違うものは ValueError。ここを通ってから変えるので、途中まで変わって止まることがない。"""
    need(isinstance(data, dict) and data.get("format") == FORMAT)
    flow, letter, keep, own = (data.get(k) for k in ("auto", "mail", "keep", "formats"))
    need(all(isinstance(x, dict) for x in (flow, letter, keep, own)))
    need(all(type(data.get(k)) is bool for k in ("update", "login", "icon")))
    need(all(type(flow.get(k)) is bool for k in (*SWITCHES, "airdrop")) and type(letter.get("on")) is bool)
    need(all(type(n) is int for n in (flow.get("recorders"), data.get("devices"))))
    need(all(isinstance(x, str) and len(x) < 4096 and "\0" not in x for x in (flow.get("folder"), flow.get("inbox"), data.get("audio"))))
    need(flow.get("language") in ("ja", "en"))
    jobs.glossary(data.get("dictionary"))
    retention.Policy(keep.get("audio"), keep.get("result"), keep.get("limit"), keep.get("percent"))
    need(all(isinstance(letter.get(k), str) and 0 < len(letter[k].strip()) <= size for k, size in (("subject", 200), ("body", 4000))))
    need(all(letter.get(k) == "" or isinstance(letter.get(k), str) and mail.ADDRESS.fullmatch(letter[k]) for k in ("account", "to")))
    if data.get("ai") != "":
        llm.clean(data.get("ai"))
    made = check_formats(own)
    plan = flow.get("documents")
    need(isinstance(plan, list) and all(isinstance(k, str) and reports.can_make(k) for k in plan) and len(set(plan)) == len(plan))
    need(all(k in reports.NAMES or k in made["custom"] for k in plan))
    return dict(data, formats=made)


def check_formats(own):
    custom, edits = own.get("custom"), own.get("edits")
    need(isinstance(custom, dict) and isinstance(edits, dict) and len(custom) <= formats.MAX_CUSTOM)
    made, names = dict(custom={}, edits={}), set(formats.RESERVED)
    for kind, row in custom.items():
        need(reports.CUSTOM.fullmatch(kind) and isinstance(row, dict))
        done = reports.settings(dict(kind=kind, template=row.get("template"), name=row.get("name"), model="check:model"))
        need(done["name"] not in names)
        names.add(done["name"])
        made["custom"][kind] = dict(name=done["name"], template=done["template"])
    for language, rows in edits.items():
        need(language in reports.LANGUAGES and isinstance(rows, dict) and all(k in reports.NAMES for k in rows))
        made["edits"][language] = {
            k: reports.settings(dict(kind=k, template=x, model="check:model"))["template"] for k, x in rows.items()
        }
    return made


def look(data):
    """戻す前に見せる、自動削除ですぐに消えるものの数。"""
    keep = check(data)["keep"]
    return jobs.set_keep(keep["audio"], keep["result"], True, keep["limit"], keep["percent"])


def each(steps):
    """1 つ失敗しても、残りを続ける。戻り値は、できなかったもの。"""
    failed = []
    for name, step in steps:
        try:
            if step() is False:
                failed.append(name)
        except (OSError, ValueError, KeyError, subprocess.SubprocessError, ollama.OllamaError) as exc:
            print("設定:", name, type(exc).__name__, file=sys.stderr, flush=True)
            failed.append(name)
    return failed


def set_icon(on):
    make_launcher.place(config.APP.parent / system.STARTER) if on else make_launcher.take_away()


def set_formats(made):
    with formats.lock:
        formats.store(made)


def restore(data, trim):
    """今の設定と置き換える。trim は、自動削除の決まりも移すか。戻り値は、利用者がもう一度する必要のあるもの。"""
    data = check(data)
    flow, keep, letter, work = data["auto"], data["keep"], data["mail"], auto.automation
    folders = {k: here(x) for k, x in (("folder", flow["folder"]), ("inbox", flow["inbox"]), ("audio", data["audio"]))}

    def set_inbox():
        if flow["airdrop"] and system.AIRDROP:
            work.inbox.set_airdrop(True)
        else:
            work.inbox.set(folders["inbox"])

    def set_audio():
        if folders["audio"] or not data["audio"]:
            audio_place.choose(folders["audio"])
            return not audio_place.problem

    def set_mail():
        kept = {k: letter[k] for k in (("subject", "body", "account", "to") if letter["account"] else ("subject", "body"))}
        mail.change(dict(kept, on=letter["on"]))

    def set_ai():
        if data["ai"] and data["ai"] != ollama.saved().get("choice"):
            return llm.use(data["ai"])

    def set_flow():
        work.set_language(flow["language"])
        for name in ("titles", "clock"):
            work.switch(name, flow[name])
        if not flow["erase"]:  # レコーダーから消す設定は、移した先で本人が選ぶ
            work.switch("erase", False)

    todo = each([
        ("dictionary", lambda: dictionary.save(data["dictionary"], dictionary.view()["version"]) and None),
        ("formats", lambda: set_formats(data["formats"])),
        ("flow", set_flow),
        ("documents", lambda: work.documents.set([dict(kind=k) for k in flow["documents"]])),
        ("folder", lambda: work.exporter.set_folder(folders["folder"])),
        ("inbox", set_inbox),
        ("audio", set_audio),
        ("keep", lambda: jobs.set_keep(keep["audio"], keep["result"], False, keep["limit"], keep["percent"]) and None if trim else None),
        ("mail", set_mail),
        ("update", lambda: update.set_auto(data["update"])),
        ("login", lambda: login_start.change(data["login"])),
        ("icon", lambda: set_icon(data["icon"])),
        ("ai", set_ai),
    ])
    with work.settings.lock:
        recorders, erase = work.settings["recorders"], work.settings["erase"]
    asked = dict(
        **{k: (data["audio"] if k == "audio" else flow[k]) and not path for k, path in folders.items()},
        keep=not trim,
        mail=letter["on"] and not mail.state["on"],
        recorder=flow["recorders"] and not recorders,
        erase=flow["erase"] and not erase,
        devices=data["devices"] and not remote.registry.list(),
    )
    return todo + [k for k, wanted in asked.items() if wanted and k not in todo]


def reset():
    """初めの状態に戻す。作り直しに手間のかかるもの（辞書、テンプレート、端末の登録、Gmail のアカウント）は残す。"""
    work, first = auto.automation, mail.TEMPLATES["ja"][0]

    def set_flow():
        work.switch("erase", False)
        with work.settings.lock:
            work.settings.save(language="ja", titles=True, clock=False, documents=[], recorders=[])

    return each([
        ("flow", set_flow),
        ("folder", lambda: work.exporter.set_folder("")),
        ("inbox", lambda: work.inbox.set_airdrop(True) if system.AIRDROP else work.inbox.set("")),
        ("audio", lambda: (audio_place.choose(audio_place.first()), not audio_place.problem)[1]),
        ("keep", lambda: jobs.set_keep(0, 0, False, 0, 80) and None),
        ("mail", lambda: mail.change(dict(on=False, subject=first["subject"], body=first["body"]))),
        ("update", lambda: update.set_auto(True)),
        ("login", lambda: login_start.change(False)),
        ("icon", lambda: set_icon(True)),
        ("ai", lambda: ollama.save(choice="", pending=ollama.saved().get("pending", ""))),
    ])
