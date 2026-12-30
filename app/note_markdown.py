"""手直し後の文字起こしを YAML Front Matter 付きの Markdown にする。"""

from datetime import datetime
import json
from pathlib import Path
import re

CITATION = re.compile(r"hs-([0-9a-f]{32})-(s[1-9][0-9]*|x[0-9a-f]{16})")


def citation(key, ref):
    return f"hs-{key}-{ref}"


def quoted(value):
    # JSON の文字列・数値・真偽値・配列は YAML 1.2 でも同じ書き方。
    text = json.dumps(value, ensure_ascii=False, allow_nan=False)
    return re.sub(r"[\x7f-\x9f\u2028\u2029]", lambda m: f"\\u{ord(m[0]):04x}", text)


def literal(text):
    """本文や題名が HTML、画像の埋め込み、見出しとして解釈されないようにする。"""
    text = text.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")
    return re.sub(r"([\\`*_[\]#~|])", r"\\\1", text)


def clock(seconds):
    minutes, ms = divmod(round(seconds * 1000), 60000)
    return f"{minutes // 60:02d}:{minutes % 60:02d}:{ms // 1000:02d}.{ms % 1000:03d}"


def render(job, note, unsure=()):
    """unsure は、誤認識の可能性がある区間の番号。"""
    warning = "Possible transcription error" if job["language"] == "en" else "誤認識の可能性"
    parts = note["parts"]
    recorded = job.get("recorded")
    meta = dict(
        format="herescribe/1", id=job["id"], version=note["version"], title=Path(job["name"]).stem,
        recorded_at=datetime.fromtimestamp(recorded).astimezone().isoformat() if recorded is not None else None,
        recorded_estimated=bool(job.get("guess")), duration_sec=job.get("duration"), language=job["language"],
        speakers=list(dict.fromkeys(p["speaker"] for p in parts if p["speaker"])),
    )
    header = ["---", *(f"{k}: {quoted(v)}" for k, v in meta.items()), "segments:"]
    body = ["# " + literal(meta["title"]), ""]
    for i, part in enumerate(parts):
        ids = [citation(job["id"], ref) for ref in part["refs"]]
        start, end = part["start"], part["end"]
        header.append(f"  - id: {quoted(ids[0])}")
        if len(ids) > 1:
            header.append(f"    aliases: {quoted(ids[1:])}")
        for k, v in dict(start_sec=start, end_sec=end, speaker=part["speaker"],
                         possible_error=i in unsure,
                         edited=part["text"] != part["original"],
                         speaker_renamed=part["speaker"] != part["initialSpeaker"]).items():
            header.append(f"    {k}: {quoted(v)}")
        stamp = clock(start) + (" – " + clock(end) if end is not None else "")
        body.extend(f'<a id="{ref}"></a>' for ref in ids)
        body.extend([f"## {stamp}  {literal(part['speaker'])}".rstrip(), "", f"`{ids[0]}`", ""])
        if i in unsure:
            body.extend([f"**{warning}**", ""])
        body.extend("> " + literal(line) for line in part["text"].splitlines())
        body.append("")
    return "\n".join([*header, "---", "", *body])
