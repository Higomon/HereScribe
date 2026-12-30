"""Portable, text-only notes. The importer never accepts a job identity or file path."""

import hashlib
import json
import re

import audio_files
import dropped
import note_store
import ollama
import redo
import reports

LIMIT = 16_000_000
LAST_TIMESTAMP = audio_files.MAX_SECONDS + 1  # Rounded final cue
FORMAT = "voice-note/1"


def string(value, limit, *, empty=False):
    if (
        not isinstance(value, str)
        or len(value) > limit
        or "\0" in value
        or (not empty and not value.strip())
    ):
        raise ValueError
    value.encode("utf-8")  # Reject unpaired surrogates before writing metadata.
    return value


def pack(folder, view):
    note = note_store.read(folder)
    docs = {
        key: dict(record, text=(folder / key).read_text())
        for key, record in view["outputs"].items()
        if reports.is_report(key)
    }
    parts = []
    for p in note["parts"]:
        row = dict(
            start=p["start"],
            end=p["end"],
            original=p["original"],
            speaker=p["initialSpeaker"],
        )
        if p.get("cues"):
            row["cues"] = p["cues"]
        if p["original"] != p["text"]:
            row["edit"] = p["text"]
        if p["initialSpeaker"] != p["speaker"]:
            row["rename"] = p["speaker"]
        parts.append(row)
    data = dict(
        format=FORMAT,
        name=view["name"],
        size=view["size"],
        language=view.get("language", "ja"),
        parts=parts,
        footer=note["footer"],
        documents=docs,
    )
    if view.get("businessOnly"):  # まだできていない文書も、業務の分だけから作る
        data["businessOnly"] = view["businessOnly"]
    if "quality" in view:
        data["quality"] = view["quality"]
    doubts = folder / "doubts"
    if doubts.is_file():
        data["doubts"] = json.loads(doubts.read_text())
    if view.get("audioFingerprint"):
        data["audioFingerprint"] = view["audioFingerprint"]
    if view.get("extractedFingerprint"):
        data["extractedFingerprint"] = view["extractedFingerprint"]
    return json.dumps(
        data, ensure_ascii=False, allow_nan=False, separators=(",", ":")
    ).encode()


def checks(data, parts):
    """以前の版にない確認事項。本文にない位置は受け付けない。"""
    extra = {}
    if "doubts" in data:
        rows = data["doubts"]
        if not isinstance(rows, list) or len(rows) > 30000:
            raise ValueError
        length = sum(len(redo.squeeze(p["original"])) for p in parts)
        previous = -1
        for r in rows:
            if (not isinstance(r, dict) or not {"id", "place", "time"} <= r.keys()
                    or type(r["id"]) is not int or not previous < r["id"] <= LIMIT
                    or type(r["place"]) is not int or not 0 <= r["place"] <= length
                    or type(r["time"]) not in (int, float) or not 0 <= r["time"] <= LAST_TIMESTAMP):
                raise ValueError
            if set(r) == {"id", "place", "time", "text"}:
                string(r["text"], 20000)
            elif set(r) == {"id", "place", "time", "end", "text", "heard"}:
                string(r["text"], 20000)
                if (type(r["heard"]) is not int or not 1 <= r["heard"] <= 3
                        or type(r["end"]) not in (int, float) or not r["time"] < r["end"] <= LAST_TIMESTAMP):
                    raise ValueError
            elif (set(r) != {"id", "place", "time", "end", "review"}
                  or r["review"] not in dropped.REVIEWS or r["place"] >= length
                  or type(r["end"]) not in (int, float) or not r["time"] < r["end"] <= LAST_TIMESTAMP):
                raise ValueError
            previous = r["id"]
        extra["doubts"] = rows
    if "quality" in data:
        q = data["quality"]
        if (not isinstance(q, dict) or set(q) - {"model", "total", "missed", "unheard", "speakers", "failed"}
                or "model" not in q or q["model"] is not None and not ollama.NAME.fullmatch(string(q["model"], 160))
                or type(q.get("total")) is not int or type(q.get("missed")) is not int
                or not 0 <= q["missed"] <= q["total"] <= LIMIT
                or type(q.get("unheard", 0)) is not int or not 0 <= q.get("unheard", 0) <= q["total"]
                or type(q.get("speakers", True)) is not bool):
            raise ValueError
        failed = q.get("failed", [])
        if not isinstance(failed, list) or len(failed) > 3:
            raise ValueError
        for name in failed:
            if re.search(r"[\x00-\x1f]", string(name, 160)):
                raise ValueError
        extra["quality"] = q
    return extra


def unpack(raw):
    try:
        data = json.loads(raw.decode("utf-8-sig"))
    except RecursionError as e:
        raise ValueError from e
    if not isinstance(data, dict) or data.get("format") != FORMAT:
        raise ValueError
    fingerprint = data.get("audioFingerprint")
    if "audioFingerprint" in data and (
        not isinstance(fingerprint, str)
        or not re.fullmatch(r"sha256-4m-v1:[0-9a-f]{64}", fingerprint)
    ):
        raise ValueError
    extracted = data.get("extractedFingerprint")
    if "extractedFingerprint" in data and (
        not fingerprint
        or not isinstance(extracted, str)
        or not re.fullmatch(r"sha256-4m-v1:[0-9a-f]{64}", extracted)
    ):
        raise ValueError
    if data.get("language", "ja") not in ("ja", "en"):
        raise ValueError
    parts, docs = data.get("parts"), data.get("documents")
    if (
        not isinstance(parts, list)
        or not 1 <= len(parts) <= 30000
        or not isinstance(docs, dict)
        or len(docs) > 1000
    ):
        raise ValueError
    original, changes, speakers = [], {}, {}
    last = 0
    for i, row in enumerate(parts):
        if not isinstance(row, dict):
            raise ValueError
        a, b = row.get("start"), row.get("end")
        if (
            type(a) not in (float, int)
            or not last <= a <= LAST_TIMESTAMP
            or not (
                b is None
                and i == len(parts) - 1
                or type(b) in (float, int)
                and a <= b <= LAST_TIMESTAMP
            )
        ):
            raise ValueError
        last = a
        name = string(row.get("speaker"), 256, empty=True)
        if re.search(r"[\x00-\x1f]", name):
            raise ValueError
        original.append(
            dict(
                start=a,
                end=b,
                speaker=name,
                original=string(row.get("original"), 200000, empty=True),
            )
        )
        if "cues" in row:
            cues = row["cues"]
            length = len(original[-1]["original"])
            if not isinstance(cues, list) or len(cues) > length:
                raise ValueError
            previous, onset = 0, a
            for cue in cues:
                if not isinstance(cue, list) or len(cue) != 3:
                    raise ValueError
                pos, left, right = cue
                if (
                    type(pos) is not int
                    or not previous < pos <= length
                    or type(left) not in (int, float)
                    or type(right) not in (int, float)
                    or not onset <= left < right <= (b if b is not None else LAST_TIMESTAMP)
                ):
                    raise ValueError
                previous, onset = pos, left
            if cues:
                original[-1]["cues"] = cues
        if "edit" in row:
            changes[str(i)] = string(row["edit"], 20000, empty=True)
        if "rename" in row:
            speakers[str(i)] = string(row["rename"], 32)
    documents = {}
    for key, doc in docs.items():
        if re.fullmatch("[a-z]{1,24}", key) and not reports.is_report(key):
            # 以前の版だけにあった種類は、自分のテンプレートの文書として読む。
            key = "custom-" + hashlib.sha256(key.encode()).hexdigest()[:16]
        if not reports.is_report(key) or not isinstance(doc, dict):
            raise ValueError
        finished = doc.get("finished")
        if (
            type(finished) not in (float, int)
            or not 0 < finished < 253402300800
            or type(doc.get("stale")) is not bool
        ):
            raise ValueError
        asked = doc.get("asked", finished)
        if asked is not None and type(asked) not in (float, int):
            raise ValueError
        title = string(doc.get("name"), 40)
        if re.search(r'[\x00-\x1f/\\:*?"<>|]', title):
            raise ValueError
        documents[key] = dict(
            text=string(doc.get("text"), LIMIT),
            name=title if reports.CUSTOM.fullmatch(key) else reports.title(key),
            model=string(doc.get("model"), 160),
            stale=doc["stale"],
            finished=finished,
            asked=asked,
            **({"source": reports.planned_source(doc)} if "source" in doc else {}),
        )
    only = data.get("businessOnly", {})
    if not isinstance(only, dict) or len(only) > 1000 or not all(reports.can_make(k) and not reports.multiple(k) for k in only):
        raise ValueError
    for name in only.values():
        if name is not None:
            string(name, 40)
    return dict(
        businessOnly=only,
        name=string(data.get("name"), 255),
        size=data.get("size"),
        language=data.get("language", "ja"),
        audioFingerprint=fingerprint,
        extractedFingerprint=extracted,
        parts=original,
        footer=string(data.get("footer"), 200000, empty=True),
        changes=changes,
        speakers=speakers,
        documents=documents,
        **checks(data, original),
    )


def restore(folder, data):
    # note_store uses the structured parts when present. Keep the footer separate
    # so that pasted timestamps in the transcript never change its boundaries.
    (folder / "result").write_text(note_store.DIVIDER + data["footer"])
    (folder / "speakers").write_text(json.dumps(data["parts"], ensure_ascii=False))
    version = note_store.update(
        folder, dict(version="0", changes=data["changes"], speakers=data["speakers"])
    )
    if "doubts" in data:
        (folder / "doubts").write_text(json.dumps(data["doubts"], ensure_ascii=False))
    records = {}
    for key, doc in data["documents"].items():
        (folder / key).write_text(doc["text"])
        records[key] = dict(
            name=doc["name"],
            model=doc["model"],
            finished=doc["finished"],
            asked=doc["asked"],
            **({"source": doc["source"]} if "source" in doc else {}),
            version="prior" if doc["stale"] else version,
        )
    return version, records
