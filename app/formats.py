"""文書の書式。この Mac に 1 か所だけ置き、画面・スマホ・自動作成・AI エージェントが同じものを使う。"""

import contextlib
import json
import os
import threading

import config
import reports
import system

STORE = config.HOME / "formats.json"
MAX_CUSTOM = 200
RESERVED = {*reports.NAMES.values(), *reports.PARTS.values(), "文字起こし"}
lock = threading.RLock()


def reserved(name):
    """標準の文書と同じ名前か。英語の画面では、英語の名前で並ぶ。"""
    return name in RESERVED or name.casefold() in {x.casefold() for x in reports.ENGLISH}


class Taken(Exception):
    """同じ名前の書式がある。"""


def load():
    """custom は自分の書式、edits は書き換えた標準の書式（録音の言語ごと）。"""
    data = dict(custom={}, edits={})
    with contextlib.suppress(OSError, ValueError):
        data.update(json.loads(STORE.read_text(encoding="utf-8")))
    return data


def store(data):
    tmp = STORE.with_suffix(".tmp")
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False)
    system.swap(tmp, STORE)


def view():
    data = load()
    own = [
        dict(kind=kind, name=row["name"], own=True, base=reports.can_base(kind),
             templates=dict.fromkeys(reports.LANGUAGES, row["template"]))
        for kind, row in data["custom"].items()
    ]
    standard = [
        dict(
            kind=kind,
            name=name,
            own=False,
            base=reports.can_base(kind),
            sorts=kind == reports.SPLIT,
            templates={x: templates(x, data)[kind] for x in reports.LANGUAGES},
            standard={x: words["defaults"][kind] for x, words in reports.LANGUAGES.items()},
        )
        for kind, name in reports.NAMES.items()
    ]
    return dict(formats=own + standard)


def templates(language, data=None):
    """標準の書式の、今の中身。"""
    edits = (data or load())["edits"].get(language, {})
    return {**reports.LANGUAGES[language]["defaults"], **edits}


def find(kind, language):
    """文書を作るときに渡す設定。消された書式は None。"""
    data = load()
    if kind in reports.NAMES:
        return dict(kind=kind, template=templates(language, data)[kind])
    row = data["custom"].get(kind)
    return dict(row, kind=kind) if row else None


def named(name):
    return next((k for k, row in load()["custom"].items() if row["name"] == name), None)


def save(kind, template, language, name=None):
    made = reports.settings(dict(kind=kind, template=template, name=name, model="check:model"))
    if language not in reports.LANGUAGES:
        raise ValueError
    with lock:
        data = load()
        if kind in reports.NAMES:
            edits = data["edits"].setdefault(language, {})
            edits[kind] = made["template"]
            if edits[kind] == reports.LANGUAGES[language]["defaults"][kind]:
                del edits[kind]
        else:
            known = data["custom"].get(kind, {}).get("name")  # 前の版で付けた名前は、そのまま直せる
            if made["name"] != known and reserved(made["name"]) or named(made["name"]) not in (None, kind):
                raise Taken
            if kind not in data["custom"] and len(data["custom"]) >= MAX_CUSTOM:
                raise ValueError
            data["custom"][kind] = dict(name=made["name"], template=made["template"])
        store(data)


def delete(kind):
    with lock:
        data = load()
        if data["custom"].pop(kind, None) is None:
            return False
        store(data)
        return True


def adopt(custom, edits):
    """前の版でブラウザごとに持っていた書式を足す。この Mac にあるものは変えない。"""
    if not isinstance(custom, dict) or not isinstance(edits, dict):
        raise ValueError
    with lock:
        for kind, row in custom.items():
            now = load()["custom"]
            if kind in now or not isinstance(row, dict) or not isinstance(row.get("name"), str):
                continue
            name, other = row["name"].strip(), now.get(named(row["name"].strip()))
            if other and other["template"] == str(row.get("template")).strip():
                continue
            for n in range(1, 100):
                with contextlib.suppress(Taken, ValueError):
                    save(kind, row.get("template"), "ja", name if n == 1 else f"{name[:36]} {n}")
                    break
        for language, rows in edits.items():
            for kind, template in rows.items() if isinstance(rows, dict) else ():
                if kind in reports.NAMES and kind not in load()["edits"].get(language, {}):
                    with contextlib.suppress(ValueError):
                        save(kind, template, language)
