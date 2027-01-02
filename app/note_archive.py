"""Portable, text-only notes. The importer never accepts a job identity or file path."""

import hashlib
import json
import re

import audio_files
import dropped
import material_correction
import materials
from material_store import Materials, READ_ERRORS, TEXT_OMITTED, validate as validate_material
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


def encode(data):
    return json.dumps(data, ensure_ascii=False, allow_nan=False, separators=(",", ":")).encode()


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
        if p.get("tag"):
            row["tags"] = [p["aiTag"], p["handTag"]]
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
    if note.get("tagRule"):
        data["tagRule"] = note["tagRule"]
    if note.get("material_changes"):
        data["material_changes"] = note["material_changes"]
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
    # 単独の書き出しも zip も、資料のために本文・文書・音声の照合情報を失わない。
    base = encode(data)
    if len(base) > LIMIT and "material_changes" in data:
        del data["material_changes"]
        base = encode(data)
    room = LIMIT - len(base) - len(b',"materials":[]')
    if room > 0 and (rows := Materials(folder).archive(room, encode)):
        for row in rows:
            if row["issue"] == TEXT_OMITTED and row["terms"]:
                # 文字なしでは安全に戻せない別表記などがあっても、資料名とノートは残す。
                try:
                    check_materials([row])
                except ValueError:
                    row["terms"] = []
        data["materials"] = rows
        return encode(data)
    return base


def check_materials(rows):
    """外から受け取るのは表示名と文字の記録だけ。番号、保存先、原本の有無は受け取らない。"""
    if not isinstance(rows, list):
        raise ValueError
    for row in rows:
        if not isinstance(row, dict) or set(row) != {"name", "size", "sections", "terms", "issue", "partial"}:
            raise ValueError
        validate_material(row["name"])
        if type(row["size"]) is not int or not 0 < row["size"] <= 10**12 or type(row["partial"]) is not bool:
            raise ValueError
        sections, terms, issue = row["sections"], row["terms"], row["issue"]
        if not isinstance(sections, list) or not isinstance(terms, list):
            raise ValueError
        omitted = issue == TEXT_OMITTED
        if omitted:
            if sections or not row["partial"]:
                raise ValueError
        else:
            if issue not in (*READ_ERRORS, "noModel", "noTerms", "extract", "correction", "partial", None):
                raise ValueError
            if bool(sections) != (issue not in READ_ERRORS or issue == "empty"):
                raise ValueError
            if (terms and issue in (*READ_ERRORS, "noTerms", "extract")
                    or row["partial"] and issue not in ("partial", "noModel", "correction")
                    or issue == "partial" and not row["partial"]):
                raise ValueError
        for n, section in enumerate(sections, 1):
            if (not isinstance(section, dict) or set(section) != {"number", "text", "title"}
                    or type(section["number"]) is not int or section["number"] != n):
                raise ValueError
            string(section["text"], LIMIT, empty=True)
            string(section["title"], LIMIT, empty=True)
        doc = materials.Document(row["name"], [materials.Section(**s) for s in sections])
        body = materials._body(doc)
        if sections and bool(body) == (issue == "empty"):
            raise ValueError
        source = "\t".join(materials.normalize(s) for s in re.split(r"[\t\v\f]", body))
        seen = set()
        for t in terms:
            if not isinstance(t, dict) or set(t) != {"kind", "text", "count", "variants"}:
                raise ValueError
            word = string(t["text"], 4000)
            variants = t["variants"]
            if (word in seen or t["kind"] not in materials.KINDS or type(t["count"]) is not int
                    or len(word) < 2 or not 0 < t["count"] <= 10**12
                    or not omitted and t["count"] != source.count(word)
                    or not isinstance(variants, list)
                    or variants and (t["count"] < 2 or t["kind"] not in ("制度・事業名", "専門用語"))
                    or not re.fullmatch(r"[\w ・&+./()'-]+", word) or materials.normalize(word) != word):
                raise ValueError
            seen.add(word)
            for other in variants:
                if (len(string(other, 4000)) != len(word) or "\t" in other
                        or (not other.isprintable() if omitted else other not in source)
                        or sum(a != b for a, b in zip(word, other)) != 1):
                    raise ValueError
            if variants != sorted(set(variants)):
                raise ValueError
    return rows


def check_marks(rows, data):
    if not isinstance(rows, list):
        raise ValueError
    text = "".join(redo.squeeze(p.get("edit", p["original"])) for p in data["parts"])
    last = 0
    for r in rows:
        if (not isinstance(r, dict) or set(r) != {"at", "end", "before", "term", "kind"}
                or type(r["at"]) is not int or type(r["end"]) is not int
                or not last <= r["at"] < r["end"] <= len(text) or r["kind"] not in materials.KINDS):
            raise ValueError
        term = material_correction._plain(string(r["term"], 4000))[0]
        if not term or term not in material_correction._plain(text[r["at"]:r["end"]])[0]:
            raise ValueError
        string(r["before"], 20000)
        last = r["end"]
    return rows


def checks(data, parts):
    """以前の版にない確認事項。本文にない位置は受け付けない。"""
    extra = {}
    if "tagRule" in data:
        rule = string(data["tagRule"], 64)
        if not re.fullmatch("[0-9a-f]{64}", rule):
            raise ValueError
        extra["tagRule"] = rule
    if "materials" in data:
        extra["materials"] = check_materials(data["materials"])
    if "material_changes" in data:
        extra["material_changes"] = check_marks(data["material_changes"], data)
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
    original, changes, speakers, tags = [], {}, {}, {}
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
        if "tags" in row:
            pair = row["tags"]
            if (not isinstance(pair, list) or len(pair) != 2 or not any(pair)
                    or any(tag not in (None, *reports.PARTS) for tag in pair)):
                raise ValueError
            tags[i] = pair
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
        if "excluded" in doc:
            count = doc["excluded"]
            if type(count) is not int or not 0 <= count <= LIMIT:
                raise ValueError
            documents[key]["excluded"] = count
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
        tags=tags,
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
    if data.get("tags"):
        # 読み込んだノートの新しい番号に合わせる。
        note = note_store.read(folder)
        for i, pair in data["tags"].items():
            note_store.set_tags(note["parts"][i], *pair)
        note_store.save_tags(folder, note, data.get("tagRule"))
    Materials(folder).restore(data.get("materials", []))
    if "material_changes" in data:
        (folder / "material_changes").write_text(json.dumps(data["material_changes"], ensure_ascii=False))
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
            **({"excluded": doc["excluded"]} if "excluded" in doc else {}),
        )
    return version, records
