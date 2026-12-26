"""外から使う端末の登録。登録した端末の控えと、新しい端末からの依頼。

どちらも remote.py のロックを使う。端末の見分け方（Tailscale での名前）も、remote.py から受け取る。
"""

import hashlib
import json
import os
import re
import secrets
import time

import system

ASK_SECONDS = 300  # 新しい端末に入力する番号の期限
TRIES = 5  # 番号を間違えてよい回数。端末ごとに数え、開き直しても戻さない
REST_SECONDS = 600  # 間違えすぎた端末を断る時間
ASK_LIMIT = 3  # 同時に待てる台数
HOME_SECONDS = 24 * 3600  # ホーム画面に置いたアイコンを、初めて開くまでの期限
DEVICE_SECONDS = 365 * 24 * 3600
SEEN_SECONDS = 300  # 使った時刻をファイルに控える間隔
ACTIVE_SECONDS = 20  # この間に通信があれば「接続中」


def digest(text):
    return hashlib.sha256(text.encode()).hexdigest()


def fresh(device):
    return device["added"] > time.time() - DEVICE_SECONDS


class Devices:
    """登録した端末。cookie の値そのものは残さず、照合に使う値だけを持つ。"""

    def __init__(self, path, lock, machine):
        self.path, self.lock, self.machine = path, lock, machine
        self.used = {}  # 端末ごとの、最後に通信した時刻

    def load(self):
        try:
            data = json.loads(self.path.read_text())
            return dict(
                enabled=data["enabled"] is True,
                devices=list(data["devices"]),
                port=int(data.get("port", 0)),
            )
        except (OSError, ValueError, KeyError, TypeError):
            return dict(enabled=False, devices=[], port=0)

    def save(self, data):
        tmp = self.path.with_suffix(".tmp")
        tmp.unlink(missing_ok=True)
        fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        with os.fdopen(fd, "w") as f:
            json.dump(data, f)
        system.swap(tmp, self.path)

    def enroll(self):
        """端末を 1 台増やし、その cookie に入れる値を返す。"""
        with self.lock:
            token = secrets.token_hex(32)
            data = self.load()
            data["devices"].append(dict(digest=digest(token), added=time.time()))
            self.save(data)
            return token

    def owner(self, data, token):
        """この cookie で登録した端末。ホーム画面のアイコンは、同じ端末の 2 つ目以降の cookie を持つ。"""
        given = digest(token)
        for d in data["devices"]:
            if fresh(d) and any(secrets.compare_digest(given, x) for x in (d["digest"], *d.get("more", []))):
                return d
        return None

    def home_key(self, token, name, address):
        """ホーム画面のアイコンに持たせる鍵。

        iPhone では、アイコンから開くと Safari の cookie が使えない。登録済みの端末にだけ渡し、同じ端末で 1 回だけ使える。
        """
        with self.lock:
            data = self.load()
            d = self.owner(data, token)
            if not d:
                return None
            key = secrets.token_hex(32)
            d["home"] = dict(digest=digest(key), until=time.time() + HOME_SECONDS, name=name, machine=self.machine(address))
            self.save(data)
            return key

    def inherit(self, key, name):
        """アイコンの鍵を cookie に替える。端末は増やさないので、解除すればアイコンからも開けなくなる。"""
        with self.lock:
            data, given = self.load(), digest(key)
            for d in data["devices"]:
                home = d.get("home")
                if home and fresh(d) and secrets.compare_digest(given, home["digest"]):
                    if time.time() > home["until"] or name != home["name"]:
                        return None
                    del d["home"]
                    token = secrets.token_hex(32)
                    d.setdefault("more", []).append(digest(token))
                    self.save(data)
                    return token
        return None

    def adopt(self, address):
        """鍵を持たずに開いたアイコンを、同じ端末として受け入れる。cookie に入れる値を返す。

        案内を開き直すと、先に作ったアイコンの鍵は使えなくなる。登録済みの画面でその案内を開いた端末
        （Tailscale での端末名で見分ける）に限り、期限の間に 1 回だけ、番号の確認を省く。
        """
        with self.lock:
            data = self.load()
            for d in data["devices"]:
                home = d.get("home")
                if home and fresh(d) and home.get("machine") == self.machine(address) and time.time() <= home["until"]:
                    del d["home"]
                    token = secrets.token_hex(32)
                    d.setdefault("more", []).append(digest(token))
                    self.save(data)
                    return token
        return None

    def known(self, token, name=""):
        """登録した端末か。使った時刻と、Tailscale での端末名も控える。"""
        now = time.time()
        with self.lock:
            data = self.load()
            d = self.owner(data, token)
            if not d:
                return False
            self.used[d["digest"]] = now
            name = name if re.fullmatch(r"[a-z0-9-]{1,63}", name) else d.get("name", "")
            if name != d.get("name", "") or now - d.get("seen", 0) > SEEN_SECONDS:
                d.update(name=name, seen=now)
                self.save(data)
            return True

    def list(self):
        """画面に見せる、登録した端末の一覧。id は端末を選ぶためのもので、鍵にはならない。"""
        with self.lock:
            return [
                dict(
                    id=d["digest"][:16],
                    name=d.get("name", ""),
                    added=d["added"],
                    seen=max(d.get("seen", 0), self.used.get(d["digest"], 0)),
                    active=time.time() - self.used.get(d["digest"], 0) < ACTIVE_SECONDS,
                )
                for d in self.load()["devices"]
                if fresh(d)
            ]

    def remove(self, key):
        """1 台だけ外す。次の通信から使えなくなる。"""
        with self.lock:
            data = self.load()
            left = [d for d in data["devices"] if d["digest"][:16] != key]
            found = len(left) < len(data["devices"])
            if found:
                self.save(dict(data, devices=left))
            return found


class Pairing:
    """新しい端末からの依頼。番号の入力か、登録済みの画面での許可で、端末を 1 台増やす。"""

    def __init__(self, devices, lock, name, machine):
        self.devices, self.lock, self.name, self.machine = devices, lock, name, machine
        self.asking = {}  # 許可を待っている端末
        self.missed = {}  # 端末ごとの、番号を間違えた時刻

    def request(self, address, origin):
        """新しい端末からの依頼。その画面だけが持つ引換券を返す。番号は返さず、登録済みの画面だけに出す。"""
        with self.lock:
            self.waiting()
            for key in [k for k, a in self.asking.items() if a["address"] == address]:
                del self.asking[key]  # 開き直したら、前の番号は使えない
            if not origin or len(self.asking) >= ASK_LIMIT:
                return None
            ticket, taken = secrets.token_hex(32), {a["number"] for a in self.asking.values()}
            number = next(n for n in iter(lambda: f"{secrets.randbelow(10000):04}", None) if n not in taken)
            key = secrets.token_hex(16)
            self.asking[key] = dict(
                digest=digest(ticket), number=number, address=address, until=time.time() + ASK_SECONDS, allowed=False
            )
            # link は、登録済みのスマホで読み取ると許可の画面が開く URL。読み取っただけでは許可にならない。
            return dict(ticket=ticket, link=f"{origin}/#allow-{key}")

    def waiting(self, viewer=""):
        """許可を待っている端末。登録済みの画面に出す。viewer（見ている端末）自身の依頼は、見比べる相手が無いので出さない。"""
        with self.lock:
            for key in [k for k, a in self.asking.items() if time.time() > a["until"]]:
                del self.asking[key]
            return [
                dict(id=k, name=self.name(a["address"]), number=a["number"]) for k, a in self.asking.items() if not a["allowed"] and self.machine(a["address"]) != self.machine(viewer)
            ]

    def decide(self, key, allow, viewer=""):
        """登録済みの画面での答え。もう無い依頼なら False。"""
        with self.lock:
            if key not in [a["id"] for a in self.waiting(viewer)]:
                return False
            if allow:
                self.asking[key]["allowed"] = True
            else:
                del self.asking[key]
            return True

    def tired(self, address):
        """番号を間違えすぎた端末か。総当たりを防ぐ。"""
        with self.lock:
            recent = [t for t in self.missed.get(self.machine(address), []) if time.time() - t < REST_SECONDS]
            self.missed[self.machine(address)] = recent
            return len(recent) >= TRIES

    def enter(self, ticket, address, number):
        """新しい端末に入力された番号を確かめる。合っていれば cookie の値、違えば None。"""
        with self.lock:
            self.waiting()
            for key, a in self.asking.items():
                if a["address"] == address and secrets.compare_digest(digest(ticket), a["digest"]):
                    if not self.tired(address) and secrets.compare_digest(digest(number), digest(a["number"])):
                        del self.asking[key]
                        self.missed.pop(self.machine(address), None)
                        return self.devices.enroll()
                    self.missed[self.machine(address)].append(time.time())
                    if self.tired(address):
                        del self.asking[key]
                    return None
        return None

    def collect(self, ticket, address):
        """依頼した画面が答えを受け取る。（まだ待つか, 登録できたときの cookie の値）"""
        with self.lock:
            self.waiting()
            for key, a in self.asking.items():
                if a["address"] == address and secrets.compare_digest(digest(ticket), a["digest"]):
                    if not a["allowed"]:
                        return True, None
                    del self.asking[key]
                    return False, self.devices.enroll()
        return False, None

    def clear(self):
        with self.lock:
            self.asking.clear()
            self.missed.clear()
