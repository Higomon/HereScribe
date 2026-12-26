"""スマホ・PC をつなぐ手順を 1 段進める（connect-device.sh の中身）。

動いているHereScribeに頼むだけで、鍵、QR コード、ログイン用の URL は表示しない。
"""

import http.client
import json
from pathlib import Path
import re
import subprocess
import sys
import time

sys.path.insert(0, str(Path(__file__).resolve().parent))
import config
import make_launcher
import system

OPENER = config.HOME / "open.html"
START = config.APP.parent / system.STARTER
HOST = f"127.0.0.1:{config.values['port']}"
WAIT = 40
PAIR = (
    "つなぐスマホや PC の Tailscale をオンにしてください（Mac と同じアカウント）。"
    "スマホは、Mac の「HereScribe」の画面で「設定」→「スマホ・PC」→「端末を追加」を押し、カメラで読み取ってください。"
    "PC は、ブラウザで {}（開かなければ {}）を開いてください。どちらも、Mac の「HereScribe」に出る 4 桁の番号を入力すると登録されます。"
)


class Failed(Exception):
    """利用者に伝える失敗の理由。"""


def call(method, path, body=None, cookie=""):
    conn = http.client.HTTPConnection(HOST, timeout=15)
    try:
        headers = {"X-Voice": "1", "Origin": f"http://{HOST}", "Cookie": cookie}
        conn.request(method, path, None if body is None else json.dumps(body), headers)
        answer = conn.getresponse()
        data = answer.read()
        if answer.status != 200:
            raise Failed(f"HereScribeが応答しません（{answer.status}）。開き直してください。")
        return answer, json.loads(data)
    finally:
        conn.close()


def sign_in():
    """画面を開くファイルにある鍵で入る。本人だけが読めるファイルなので、ほかの人には使えない。"""
    key = re.search(r'/#([a-f0-9]{64})"', OPENER.read_text())[1]
    answer, _ = call("POST", "/session", dict(key=key))
    return answer.getheader("Set-Cookie").split(";")[0]


def enter():
    """HereScribeに入る。動いていなければ起動する。"""
    try:
        return sign_in()
    except (OSError, TypeError, http.client.HTTPException):
        make_launcher.start(START)
    until = time.monotonic() + WAIT
    while time.monotonic() < until:
        time.sleep(1)
        try:
            return sign_in()
        except (OSError, TypeError, http.client.HTTPException):
            pass
    raise Failed("HereScribeを起動できません。Mac に出ている表示を確かめてください。")


def advance():
    """（状態, 利用者に伝える文, 終了コード）"""
    cookie = enter()
    until = time.monotonic() + WAIT
    while True:
        _, now = call("GET", "/remote", cookie=cookie)
        phase = now["phase"]
        if phase == "missing":
            raise Failed(now["problem"])
        if phase == "off":
            call("POST", "/remote", dict(action="on"), cookie)
        elif phase in ("app", "approve", "dns", "enable"):
            call("POST", "/remote", dict(action="page"), cookie)
            return phase, "Mac に Tailscale の画面を開きました。" + now["problem"], 3
        elif phase == "on" and now["devices"]:
            return "connected", "登録した端末とつながっています。", 0
        elif phase == "on":
            system.show(OPENER)
            return "pair", PAIR.format(now["address"], now["spare"]), 3
        if time.monotonic() > until:
            return phase, now["problem"] or "準備を続けています。1 分ほどしてから、もう一度確かめます。", 3
        time.sleep(1)


def main():
    try:
        state, ask, code = advance()
    except Failed as exc:
        state, ask, code = "failed", str(exc), 1
    except (OSError, ValueError, subprocess.SubprocessError, http.client.HTTPException):
        state, ask, code = "failed", "HereScribeとやり取りできません。開き直してください。", 1
    print(json.dumps(dict(state=state, ask=system.words(ask), done=code == 0), ensure_ascii=False))
    return code


if __name__ == "__main__":
    raise SystemExit(main())
