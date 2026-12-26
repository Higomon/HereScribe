"""Tailscale を通して、持ち主のスマホからも使えるようにする。

受付は 127.0.0.1 のまま変えず、この Mac の Tailscale（tailscale serve の TCP）に受け渡しを頼む。
送り元の IP アドレスは、Tailscale が通信の先頭に付ける（PROXY protocol）。HTTP の受け渡しは名前でしか開けず、
Tailscale の DNS を使わない端末が入れないので使わない。
証明書は使わない。名前が証明書の公開記録に残り、消せないためである。通信は Tailscale が端末の間で暗号化する。
インターネットに公開する Funnel と、終了後も残る常駐の設定（--bg）は使わない。

外から使えるのは、次の 3 つがそろったときだけ。
- 宛先が、この Mac の Tailscale での名前か IP アドレスである
- 送り元が、この Mac の Tailscale の持ち主の端末である（タグ付きの端末は、持ち主が分からないので除く）
- 登録した端末である。Mac か登録済みの端末に出た番号を、新しい端末に入力して登録する（QR コードは、画面を開く手間を省くだけ）
  （ホーム画面のアイコンは、その端末の登録を引き継ぐ）
"""

import hashlib
import ipaddress
import json
import os
import re
from pathlib import Path
import secrets
import socket
import subprocess
import sys
import tempfile
import threading
import time

sys.path.insert(0, str(Path(__file__).resolve().parent))
import config
import system

STORE = config.HOME / "remote.json"
PAGES = "https://login.tailscale.com/"
APP = "Tailscale"  # 管理画面の代わりに、Mac のアプリを開く印
ASK_SECONDS = 300  # 新しい端末に入力する番号の期限
TRIES = 5  # 番号を間違えてよい回数。端末ごとに数え、開き直しても戻さない
REST_SECONDS = 600  # 間違えすぎた端末を断る時間
ASK_LIMIT = 3  # 同時に待てる台数
HOME_SECONDS = 24 * 3600  # ホーム画面に置いたアイコンを、初めて開くまでの期限
DEVICE_SECONDS = 365 * 24 * 3600
SEEN_SECONDS = 300  # 使った時刻をファイルに控える間隔
ACTIVE_SECONDS = 20  # この間に通信があれば「接続中」
LOOK_SECONDS = 5  # Tailscale の状態を確かめる間隔
# 利用者の操作を待つ段階。
WAITING = {
    "app": "この Mac の Tailscale がオフか、ログインしていません。Tailscale を開いて、オンにしてください。",
    "approve": "Tailscale の管理画面で、この Mac を承認してください。",
    "dns": "Tailscale の管理画面の「DNS」で、MagicDNS を有効にしてください。最初の 1 回だけです。",
    "enable": "Tailscale の管理画面で、Serve を有効にしてください。最初の 1 回だけです。",
}
FAILED = {
    "tagged": "Tailscale の管理画面でこの Mac にタグが付いていて、持ち主を確かめられません。タグを外してください。",
    "busy": "Tailscale の同じ番号を、この Mac のほかのソフトが使っています。そのソフトの設定（tailscale serve）を外してください。",
    "refused": "Tailscale につなげませんでした。自動でやり直します。続くときは、Tailscale を新しい版にしてください。",
}

lock = threading.RLock()
# phase は off / starting / on / problem か、WAITING のどれか。
# origin（見せる URL）、spare（名前で開けない端末のための URL）、hosts（受け付ける宛先）、own（この Mac の IP アドレス）は on のときだけ入る。
CLEAN = dict(origin="", spare="", hosts=(), own=(), problem="", page="")
state = dict(CLEAN, phase="off")
door = 0  # 外からの通信を受ける 127.0.0.1 の番号。server.py が決める
asking = {}  # 許可を待っている端末
missed = {}  # 端末ごとの、番号を間違えた時刻
used = {}  # 端末ごとの、最後に通信した時刻
looked = 0.0  # people を最後に調べ直した時刻
people = {}  # Tailscale の IP アドレスから、持ち主の端末の名前を引く
runner = None
fading = None  # 止めている途中の受け渡し


def digest(text):
    return hashlib.sha256(text.encode()).hexdigest()


# --- 登録した端末 ---


def load():
    try:
        data = json.loads(STORE.read_text())
        return dict(
            enabled=data["enabled"] is True,
            devices=list(data["devices"]),
            port=int(data.get("port", 0)),
        )
    except (OSError, ValueError, KeyError, TypeError):
        return dict(enabled=False, devices=[], port=0)


def save(data):
    tmp = STORE.with_suffix(".tmp")
    tmp.unlink(missing_ok=True)
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    with os.fdopen(fd, "w") as f:
        json.dump(data, f)
    system.swap(tmp, STORE)


def entrance():
    """QR コードに入れる URL。鍵は入れない。読み取った端末も、番号を入力するまで登録されない。"""
    return state["origin"] + "/" if state["phase"] == "on" else None


def enroll():
    """端末を 1 台増やし、その cookie に入れる値を返す。"""
    with lock:
        token = secrets.token_hex(32)
        data = load()
        data["devices"].append(dict(digest=digest(token), added=time.time()))
        save(data)
        return token


def request(address):
    """新しい端末からの依頼。その画面だけが持つ引換券を返す。番号は返さず、登録済みの画面だけに出す。"""
    with lock:
        waiting()
        for key in [k for k, a in asking.items() if a["address"] == address]:
            del asking[key]  # 開き直したら、前の番号は使えない
        if state["phase"] != "on" or len(asking) >= ASK_LIMIT:
            return None
        ticket, taken = secrets.token_hex(32), {a["number"] for a in asking.values()}
        number = next(n for n in iter(lambda: f"{secrets.randbelow(10000):04}", None) if n not in taken)
        key = secrets.token_hex(16)
        asking[key] = dict(
            digest=digest(ticket), number=number, address=address, until=time.time() + ASK_SECONDS, allowed=False
        )
        # link は、登録済みのスマホで読み取ると許可の画面が開く URL。読み取っただけでは許可にならない。
        return dict(ticket=ticket, link=f"{state['origin']}/#allow-{key}")


def waiting(viewer=""):
    """許可を待っている端末。登録済みの画面に出す。viewer（見ている端末）自身の依頼は、見比べる相手が無いので出さない。"""
    with lock:
        for key in [k for k, a in asking.items() if time.time() > a["until"]]:
            del asking[key]
        return [
            dict(id=k, name=device_name(a["address"]), number=a["number"]) for k, a in asking.items() if not a["allowed"] and machine(a["address"]) != machine(viewer)
        ]


def decide(key, allow, viewer=""):
    """登録済みの画面での答え。もう無い依頼なら False。"""
    with lock:
        if key not in [a["id"] for a in waiting(viewer)]:
            return False
        if allow:
            asking[key]["allowed"] = True
        else:
            del asking[key]
        return True


def tired(address):
    """番号を間違えすぎた端末か。総当たりを防ぐ。"""
    with lock:
        recent = [t for t in missed.get(machine(address), []) if time.time() - t < REST_SECONDS]
        missed[machine(address)] = recent
        return len(recent) >= TRIES


def enter(ticket, address, number):
    """新しい端末に入力された番号を確かめる。合っていれば cookie の値、違えば None。"""
    with lock:
        waiting()
        for key, a in asking.items():
            if a["address"] == address and secrets.compare_digest(digest(ticket), a["digest"]):
                if not tired(address) and secrets.compare_digest(digest(number), digest(a["number"])):
                    del asking[key]
                    missed.pop(machine(address), None)
                    return enroll()
                missed[machine(address)].append(time.time())
                if tired(address):
                    del asking[key]
                return None
    return None


def collect(ticket, address):
    """依頼した画面が答えを受け取る。（まだ待つか, 登録できたときの cookie の値）"""
    with lock:
        waiting()
        for key, a in asking.items():
            if a["address"] == address and secrets.compare_digest(digest(ticket), a["digest"]):
                if not a["allowed"]:
                    return True, None
                del asking[key]
                return False, enroll()
    return False, None


def owner(data, token):
    """この cookie で登録した端末。ホーム画面のアイコンは、同じ端末の 2 つ目以降の cookie を持つ。"""
    given = digest(token)
    for d in data["devices"]:
        if fresh(d) and any(secrets.compare_digest(given, x) for x in (d["digest"], *d.get("more", []))):
            return d
    return None


def home_key(token, name, address):
    """ホーム画面のアイコンに持たせる鍵。

    iPhone では、アイコンから開くと Safari の cookie が使えない。登録済みの端末にだけ渡し、同じ端末で 1 回だけ使える。
    """
    with lock:
        data = load()
        d = owner(data, token)
        if not d:
            return None
        key = secrets.token_hex(32)
        d["home"] = dict(digest=digest(key), until=time.time() + HOME_SECONDS, name=name, machine=machine(address))
        save(data)
        return key


def inherit(key, name):
    """アイコンの鍵を cookie に替える。端末は増やさないので、解除すればアイコンからも開けなくなる。"""
    with lock:
        data, given = load(), digest(key)
        for d in data["devices"]:
            home = d.get("home")
            if home and fresh(d) and secrets.compare_digest(given, home["digest"]):
                if time.time() > home["until"] or name != home["name"]:
                    return None
                del d["home"]
                token = secrets.token_hex(32)
                d.setdefault("more", []).append(digest(token))
                save(data)
                return token
    return None


def adopt(address):
    """鍵を持たずに開いたアイコンを、同じ端末として受け入れる。cookie に入れる値を返す。

    案内を開き直すと、先に作ったアイコンの鍵は使えなくなる。登録済みの画面でその案内を開いた端末
    （Tailscale での端末名で見分ける）に限り、期限の間に 1 回だけ、番号の確認を省く。
    """
    with lock:
        data = load()
        for d in data["devices"]:
            home = d.get("home")
            if home and fresh(d) and home.get("machine") == machine(address) and time.time() <= home["until"]:
                del d["home"]
                token = secrets.token_hex(32)
                d.setdefault("more", []).append(digest(token))
                save(data)
                return token
    return None


def fresh(device):
    return device["added"] > time.time() - DEVICE_SECONDS


def known(token, name=""):
    """登録した端末か。使った時刻と、Tailscale での端末名も控える。"""
    now = time.time()
    with lock:
        data = load()
        d = owner(data, token)
        if not d:
            return False
        used[d["digest"]] = now
        name = name if re.fullmatch(r"[a-z0-9-]{1,63}", name) else d.get("name", "")
        if name != d.get("name", "") or now - d.get("seen", 0) > SEEN_SECONDS:
            d.update(name=name, seen=now)
            save(data)
        return True


def devices():
    """画面に見せる、登録した端末の一覧。id は端末を選ぶためのもので、鍵にはならない。"""
    with lock:
        return [
            dict(
                id=d["digest"][:16],
                name=d.get("name", ""),
                added=d["added"],
                seen=max(d.get("seen", 0), used.get(d["digest"], 0)),
                active=time.time() - used.get(d["digest"], 0) < ACTIVE_SECONDS,
            )
            for d in load()["devices"]
            if fresh(d)
        ]


def remove(key):
    """1 台だけ外す。次の通信から使えなくなる。"""
    with lock:
        data = load()
        left = [d for d in data["devices"] if d["digest"][:16] != key]
        found = len(left) < len(data["devices"])
        if found:
            save(dict(data, devices=left))
        return found


# --- Tailscale への受け渡し ---


def program():
    return next((p for p in system.TAILSCALE if os.access(p, os.X_OK)), None)


def ask(*words):
    """tailscale コマンドの JSON の答え。使えないときは None。"""
    try:
        done = subprocess.run(
            [program(), *words, "--json"], capture_output=True, timeout=10, stdin=subprocess.DEVNULL, env=environment(), **system.APART
        )
        answer = json.loads(done.stdout)
        return answer if isinstance(answer, dict) else None
    except (OSError, TypeError, ValueError, subprocess.SubprocessError):
        return None


def environment():
    return dict(os.environ, TAILSCALE_BE_CLI="1")  # アプリの本体を、コマンドとして動かす


def judge(status):
    """Tailscale の状態から、いま何を待っているかを決める。ready なら受け渡しを始められる。"""
    phase = (status or {}).get("BackendState")
    if phase == "Starting":
        return dict(phase="starting")
    if phase == "NeedsMachineAuth":
        return dict(phase="approve", page=PAGES + "admin/machines")
    if phase != "Running":
        return dict(phase="app", page=APP)
    me = status.get("Self") or {}
    if me.get("Tags"):
        return dict(phase="tagged")
    if not (status.get("CurrentTailnet") or {}).get("MagicDNSEnabled"):
        return dict(phase="dns", page=PAGES + "admin/dns")
    name = str(me.get("DNSName") or "").split(".")[0]
    if not re.fullmatch(r"[a-z0-9-]{1,63}", name) or not me.get("UserID"):
        return dict(phase="starting")
    mine = {}
    for peer in (me, *(status.get("Peer") or {}).values()):
        if peer.get("UserID") == me.get("UserID") and not peer.get("Tags"):
            for ip in peer.get("TailscaleIPs") or []:
                mine[ip] = str(peer.get("DNSName") or "").split(".")[0]
    names = (name, str(me["DNSName"]).rstrip("."), *[ip for ip in me.get("TailscaleIPs") or [] if "." in ip])
    return dict(phase="ready", name=name, names=names, own=tuple(me.get("TailscaleIPs") or []), people=mine)


def device_name(address):
    """登録した端末の一覧に出す名前。"""
    with lock:
        return people.get(address, "")


def machine(address):
    """端末を見分ける名前。1 台が IPv4 と IPv6 の 2 つの住所を持つので、住所だけでは比べない。"""
    return device_name(address) or address


def sender(stream):
    """通信の先頭にある PROXY protocol（第 2 版）から、送り元の IP アドレスを読む。無ければ空。"""
    head = stream.read(16)
    if len(head) < 16 or head[:12] != b"\r\n\r\n\0\r\nQUIT\n" or head[12] != 0x21:
        return ""
    size = {0x11: 4, 0x21: 16}.get(head[13], 0)
    length = int.from_bytes(head[14:16], "big")
    if not size or not 2 * size + 4 <= length <= 1024:
        return ""
    rest = stream.read(length)
    return str(ipaddress.ip_address(rest[:size])) if len(rest) == length else ""


def mine(address):
    """持ち主の端末か。つないだばかりの端末もあるので、知らなければ Tailscale に聞き直す。"""
    global looked
    with lock:
        if address in people or state["phase"] != "on":
            return address in people
        if time.time() - looked < 2:
            return False
        looked = time.time()
    now = judge(ask("status"))
    with lock:
        if now["phase"] == "ready":
            people.clear()
            people.update(now["people"])
        return address in people


def served(port):
    """tailscale serve のその番号が、いまどこへ渡しているか。使われていなければ None。"""
    found = ask("serve", "status") or {}
    for part in (found, *(found.get("Foreground") or {}).values()):
        tcp = (part.get("TCP") or {}).get(str(port))
        if tcp is not None:
            if tcp.get("TCPForward"):
                return str(tcp["TCPForward"])
            for host, web in (part.get("Web") or {}).items():
                if host.endswith(f":{port}"):
                    return str(((web.get("Handlers") or {}).get("/") or {}).get("Proxy") or "ほか")
            return "ほか"
    return None


def answers(port):
    with socket.socket() as probe:
        probe.settimeout(1)
        return probe.connect_ex(("127.0.0.1", port)) == 0


def choose_port():
    """URL に番号が付かない 80 を使う。ふさがっていれば画面と同じ番号。一度決めたら、URL を変えない。"""
    with lock:
        data = load()
        if not data["port"]:
            free = served(80) is None and not answers(80)
            data["port"] = 80 if free else config.values["port"]
            save(data)
        return data["port"]


class Runner(threading.Thread):
    """tailscale serve を子プロセスとして動かす。HereScribeが終われば、受け渡しも終わる。切れたらつなぎ直す。"""

    def __init__(self, before=None):
        super().__init__(daemon=True)
        self.before = before
        self.ended = threading.Event()
        self.child = self.guard = self.said = None
        self.serving = ""

    def report(self, **values):
        with lock:
            if runner is self:
                state.update(dict(CLEAN, **values))

    def run(self):
        if self.before:
            self.before.join(15)
        missed = 0
        try:
            while not self.ended.is_set():
                status = ask("status")
                missed = 0 if status else missed + 1
                if missed != 1:  # 1 回だけ答えが無いときは、様子を見る
                    self.step(judge(status))
                self.ended.wait(LOOK_SECONDS if state["phase"] == "on" else 2)
        finally:
            self.drop()

    def step(self, now):
        phase = now["phase"]
        if phase == "ready":
            if self.child is None or self.child.poll() is not None or self.serving != now["name"]:
                self.drop()
                phase, now["page"] = self.serve(now["name"])
        if phase == "ready":
            with lock:
                people.clear()
                people.update(now["people"])
            port = load()["port"]
            hosts = [each + ("" if port == 80 else f":{port}") for each in now["names"]]
            return self.report(
                phase="on", origin=f"http://{hosts[0]}", spare=f"http://{hosts[-1]}/", hosts=tuple(hosts), own=now["own"]
            )
        self.drop()
        if phase in WAITING:
            self.report(phase=phase, problem=WAITING[phase], page=now["page"])
        elif phase in FAILED:
            self.report(phase="problem", problem=FAILED[phase])
        else:
            self.report(phase="starting")

    def serve(self, name):
        """受け渡しを始め、始まったことを確かめる。（段階, 開いてもらう画面）を返す。"""
        port, target = choose_port(), f"127.0.0.1:{door}"
        taken = served(port)
        if taken == target:
            return "starting", ""  # 前の受け渡しが終わるのを待つ
        if taken:
            old = re.fullmatch(r"127\.0\.0\.1:(\d+)", taken)
            return ("starting" if old and not answers(int(old[1])) else "busy"), ""  # 渡す先が終わっていれば、じきに消える
        self.said = tempfile.TemporaryFile()
        self.child = child = subprocess.Popen(
            [program(), "serve", f"--tcp={port}", "--proxy-protocol=2", f"tcp://{target}"],
            stdin=subprocess.DEVNULL,
            stdout=self.said,
            stderr=subprocess.STDOUT,
            **system.APART,
            env=environment(),
        )
        # HereScribeが急に落ちても、受け渡しだけが残らないようにする。
        self.guard = system.stop_with_us(child)
        for _ in range(20):
            if self.ended.wait(0.5) or child.poll() is not None:
                break
            if served(port) == target:
                # つないでいる間は、外から届くように Mac を自動で眠らせない。
                system.awake_while(child.pid)
                self.serving = name
                return "ready", ""
        self.said.seek(0)
        page = re.search(re.escape(PAGES) + r"[\w./?=&%-]+", self.said.read(20000).decode(errors="replace"))
        return ("enable", page[0]) if page else ("refused", "")

    def drop(self):
        child, guard, self.child, self.guard, self.serving = self.child, self.guard, None, None, ""
        if not child:
            return
        helpers = [each for each in (child, guard) if each]
        for each in helpers:
            each.terminate()
        for each in helpers:
            try:
                each.wait(5)
            except subprocess.TimeoutExpired:
                each.kill()
                each.wait()
        if guard:
            guard.stdin.close()
        self.said.close()

    def stop(self):
        self.ended.set()


def start():
    global runner
    with lock:
        if runner or not program():
            return
        save(dict(load(), enabled=True))
        state.update(phase="starting", problem="")
        runner = Runner(fading)
        runner.start()


def close(wait=True):
    """受け渡しを止める。登録した端末は残るので、次の起動でまたつながる。"""
    global runner, fading
    with lock:
        old, runner = runner, None
        fading = old or fading
        state.update(CLEAN, phase="off")
        asking.clear()
        missed.clear()
    if old:
        old.stop()
        if wait:
            old.join(15)


def forget():
    """受け渡しを止め、登録した端末をすべて外す。"""
    with lock:
        save(dict(load(), enabled=False, devices=[]))
    close(wait=False)


def resume():
    if load()["enabled"]:
        start()


def open_page():
    """いま必要な Tailscale の画面を、この Mac で開く。"""
    with lock:
        page = state["page"]
    if page == APP:
        system.show_tailscale()
    elif page.startswith(PAGES):
        system.show(page)
    return bool(page)


def view():
    """Mac の画面に見せる状態。管理画面の URL は含めない。"""
    with lock:
        shown = {k: state[k] for k in ("phase", "problem")}
        shown.update(address=state["origin"] and state["origin"] + "/", spare=state["spare"])
        shown["list"] = devices()
        shown["devices"] = len(shown["list"])
    if shown["phase"] == "off" and not program():
        shown.update(phase="missing", problem="この Mac に Tailscale を入れ、スマホと同じアカウントでログインしてください。")
    return shown
