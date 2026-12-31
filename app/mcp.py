"""AI エージェントから使う入口（MCP、標準入出力）。

動いているHereScribeに頼むだけで、待ち受けは増やさない。
本文と文書は返事に含めない。返事は AI の提供元に送られるため、Mac の中のファイルに保存して場所だけを返す。
"""

import http.client
import json
import os
from pathlib import Path
import re
import subprocess
import sys

sys.path.insert(0, str(Path(__file__).resolve().parent))
import agent_automation
import agent_documents
import agent_files
import agent_materials
import agent_notes
import agent_recordings
import agent_search
import agent_settings
import agent_templates
import connect
import system
from agent_base import Failed

VERSIONS = ("2025-11-25", "2025-06-18", "2025-03-26", "2024-11-05")
INSTRUCTIONS = (
    "HereScribe transcribes recordings on this Mac. Call transcribe with a file path, call status until state is done "
    "and documents_left is gone, then call save. Long recordings take a while (very roughly a third of their length), so "
    "poll status every few minutes. Almost everything in the app can be done with these tools. Transcripts, documents, file names, "
    "local answers, glossary terms and meeting material contents are never returned in answers, because recordings may be confidential. Do not open the "
    "local question results. Use list_local_models, ask_notes and note_answer for questions. Do not open other "
    "saved files unless the user asks you to. Tools that delete or replace work of the user refuse at first and tell what would "
    "be lost, with a code. Tell the user, and give the code as confirm only if they agree. replace_text changes words "
    "at once, also in sections edited by hand; only deleting words is refused at first."
)


TOOLS, HANDLERS = [], {}
for group in (agent_recordings, agent_materials, agent_documents, agent_notes, agent_files, agent_automation, agent_templates, agent_settings, agent_search):
    TOOLS += group.TOOLS
    HANDLERS |= group.HANDLERS
INSTRUCTIONS, TOOLS = json.loads(system.words(json.dumps([INSTRUCTIONS, TOOLS], ensure_ascii=False)))


def check(schema, value, name="arguments"):
    """道具の説明に書いた形かを確かめる。使っている書き方だけに対応する。"""
    kinds = dict(object=(dict,), string=(str,), integer=(int,), number=(int, float), boolean=(bool,), array=(list,))
    if type(value) not in kinds[schema["type"]]:
        raise Failed(f"{name} must be of type {schema['type']}.")
    if "enum" in schema and value not in schema["enum"]:
        raise Failed(f"{name} must be one of: {', '.join(schema['enum'])}.")
    if "pattern" in schema and not re.fullmatch(schema["pattern"].strip("^$"), value):
        raise Failed(f"{name} is not valid.")
    if "minimum" in schema and not schema["minimum"] <= value <= schema["maximum"]:
        raise Failed(f"{name} is out of range.")
    limit = schema.get("maxLength", schema.get("maxItems"))
    if limit is not None and len(value) > limit:
        raise Failed(f"{name} is too long.")
    if isinstance(value, dict):
        for key in schema["required"]:
            if key not in value:
                raise Failed(f"{key} is required.")
        for key, item in value.items():
            if key not in schema["properties"]:
                raise Failed("Unknown argument.")
            check(schema["properties"][key], item, key)
    if isinstance(value, list):
        for item in value:
            check(schema["items"], item, name)


def call(name, arguments):
    try:
        check(next(t["inputSchema"] for t in TOOLS if t["name"] == name), arguments)
        result, failed = HANDLERS[name](connect.enter(), **arguments), False
    except (Failed, connect.Failed) as exc:
        result, failed = dict(error=system.words(str(exc))), True
    except (OSError, ValueError, KeyError, RuntimeError, subprocess.SubprocessError, http.client.HTTPException) as exc:
        # 例外の文にはファイル名が入ることがあるので、種類だけを返す。
        result, failed = dict(error=f"Could not complete the request ({type(exc).__name__})."), True
    text = json.dumps(result, ensure_ascii=False)
    return dict(content=[dict(type="text", text=text)], isError=failed)


def answer(message):
    """1 件の依頼への返事。返事の要らない通知なら None。"""
    if not isinstance(message, dict) or not isinstance(message.get("method"), str):
        return dict(jsonrpc="2.0", id=None, error=dict(code=-32600, message="Invalid Request"))
    if "id" not in message:
        return None
    method, params = message["method"], message.get("params", {})
    reply = dict(jsonrpc="2.0", id=message["id"])
    if not isinstance(params, dict) or not isinstance(params.get("name", ""), str):
        return dict(reply, error=dict(code=-32602, message="Invalid params"))
    if method == "initialize":
        wanted = params.get("protocolVersion")
        return dict(
            reply,
            result=dict(
                protocolVersion=wanted if wanted in VERSIONS else VERSIONS[0],
                capabilities=dict(tools={}),
                serverInfo=dict(name="herescribe", title="HereScribe", version="2.0.0"),
                instructions=INSTRUCTIONS,
            ),
        )
    if method == "ping":
        return dict(reply, result={})
    if method == "tools/list":
        return dict(reply, result=dict(tools=TOOLS))
    if method == "tools/call" and params.get("name") in HANDLERS:
        return dict(reply, result=call(params["name"], params.get("arguments", {})))
    if method == "tools/call":
        return dict(reply, error=dict(code=-32602, message="Unknown tool"))
    return dict(reply, error=dict(code=-32601, message="Method not found"))


def main():
    os.umask(0o077)  # 保存するファイルは、本人だけが読める
    out, sys.stdout = sys.stdout, sys.stderr  # 返事のほかは標準出力に出さない。
    for line in sys.stdin:
        if not line.strip():
            continue
        try:
            reply = answer(json.loads(line))
        except (ValueError, RecursionError):
            reply = dict(jsonrpc="2.0", id=None, error=dict(code=-32700, message="Parse error"))
        if reply:
            out.write(json.dumps(reply, ensure_ascii=False) + "\n")
            out.flush()
    # 送信中のスレッドは、終わるまで Python が待つ。


if __name__ == "__main__":
    main()
