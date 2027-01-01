"""同じ Mac の Ollama だけを使う。クラウドモデルは一覧にも出さず、実行もしない。

プロキシの設定と OLLAMA_HOST は読まない。本文が別の機器へ送られるのを防ぐため。
"""

import http.client
import json
import re
import socket
import threading
import time

import config
import system
from catalogue import MEMORY_SHARE, RECOMMENDED

HOST = "127.0.0.1"
NAME = re.compile(r"[A-Za-z0-9][A-Za-z0-9._:/-]{0,159}")
STORE = config.HOME / "llm.json"


class OllamaError(Exception):
    """利用者にそのまま見せてよい説明。"""


class Cancel(threading.Event):
    """中止した質問の接続だけを閉じる。"""

    connection = None

    def set(self):
        super().set()
        sock = getattr(self.connection, "sock", None)
        if sock:
            try:
                sock.shutdown(socket.SHUT_RDWR)
            except OSError:
                pass


def call(method, path, body=None, timeout=10, cancel=None):
    conn = http.client.HTTPConnection(HOST, config.values["ollama_port"], timeout=timeout)
    try:
        if cancel is not None:
            cancel.connection = conn
            conn.connect()
            if cancel.is_set():
                raise OllamaError("")
        conn.request(
            method,
            path,
            None if body is None else json.dumps(body, ensure_ascii=False).encode(),
            {"Content-Type": "application/json"},
        )
        with conn.getresponse() as response:
            if response.status != 200:
                raise OllamaError(f"Ollama が応答 {response.status} を返しました。")
            data = json.loads(response.read(32_000_000))
    except (OSError, http.client.HTTPException, ValueError) as exc:
        raise OllamaError("Ollama に接続できません。") from exc
    finally:
        if cancel is not None:
            cancel.connection = None
        conn.close()
    if not isinstance(data, dict):
        raise OllamaError("Ollama の応答を読めません。")
    return data


def running():
    try:
        call("GET", "/api/version", timeout=2)
        return True
    except OllamaError:
        return False


def is_remote(entry, name):
    if entry.get("remote_host") or entry.get("remote_model"):
        return True
    return bool(re.search(r"(?:^|[:/-])cloud(?:$|[:-])", name.lower()))


def models():
    """この Mac に入っているモデル。つながらないときは空。"""
    try:
        entries = call("GET", "/api/tags", timeout=3).get("models") or []
    except OllamaError:
        return []
    found = []
    for entry in entries:
        name = entry.get("name") if isinstance(entry, dict) else None
        if not isinstance(name, str) or not NAME.fullmatch(name) or is_remote(entry, name):
            continue
        families = " ".join((entry.get("details") or {}).get("families") or [])
        if "embed" in name or "bert" in families:
            continue
        found.append(dict(name=name, size=entry.get("size") or 0))
    return sorted(found, key=lambda m: m["name"])


def memory():
    return system.ai_memory()


def saved():
    """画面で選んだ LLM（choice）と、取り寄せの途中の LLM（pending）。"""
    try:
        data = json.loads(STORE.read_text())
    except (OSError, ValueError):
        return {}
    return data if isinstance(data, dict) else {}


def save(**data):
    tmp = STORE.with_suffix(".tmp")
    tmp.write_text(json.dumps(data))
    system.swap(tmp, STORE)


def default(found=None):
    """標準のモデル。画面で選んだものが先。無ければ None（校正なし）。"""
    found = models() if found is None else found
    names = {m["name"]: m["size"] for m in found}
    if saved().get("choice") in names:
        return saved()["choice"]
    wanted = config.values["corrector"]
    if wanted not in ("auto", "none"):
        return wanted if wanted in names else None
    if wanted == "auto":
        for name in RECOMMENDED:
            if name in names and names[name] <= memory() * MEMORY_SHARE:
                return name
    return None


def ensure_local(model):
    """実行の直前に、手元で動くモデルかをもう一度確かめる。"""
    if not isinstance(model, str) or not NAME.fullmatch(model):
        raise OllamaError("モデル名が正しくありません。")
    if is_remote({}, model) or is_remote(call("POST", "/api/show", {"model": model}), model):
        raise OllamaError("外部に送信するモデルは使えません。")


def generate(model, prompt, *, system=None, temperature=0, limit=4096, timeout=900, cancel=None,
             as_json=False, keep_lines=False):
    """(本文, 終わった理由) を返す。校正と文書作成で文脈の長さをそろえ、モデルの読み直しを避ける。"""
    body = dict(
        model=model,
        prompt=prompt,
        stream=False,
        think=False,
        options=dict(
            num_ctx=config.values["num_ctx"], num_predict=limit, temperature=temperature
        ),
    )
    if system:
        body["system"] = system
    if as_json:
        body["format"] = "json" if as_json is True else as_json  # 辞書なら、答えの形（JSON Schema）
    answer = call("POST", "/api/generate", body, timeout, **({"cancel": cancel} if cancel else {}))
    if answer.get("remote_host") or answer.get("remote_model"):
        raise OllamaError("外部に送信するモデルは使えません。")
    text = str(answer.get("response") or "")
    return (text if keep_lines else text.strip()), str(answer.get("done_reason") or "")


def release(model):
    """認識器が使えるよう、GPU からモデルを下ろす。Mac では要らない。"""
    if not (system.WINDOWS and model):
        return
    try:
        call("POST", "/api/generate", dict(model=model, keep_alive=0), timeout=60)
        for _ in range(40):
            if model not in [m.get("name") for m in call("GET", "/api/ps").get("models") or []]:
                return
            time.sleep(0.25)
    except OllamaError as exc:
        print("AI を下ろせません:", exc, flush=True)
