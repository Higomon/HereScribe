"""登録したボイスレコーダーを見張り、つながったら新しい録音を取り込む。

もとの録音は変えない。消すのは recorder_erase.py で、利用者がオンにしたときだけ。時刻を書くのは recorder_clock.py で、初めはオン。
"""

from collections import Counter
import contextlib
import errno
import hashlib
import itertools
import json
import secrets
import shutil
import subprocess
import sys
import time

import audio_files
import jobs
import recorder_clock
import recorder_erase
import recorder_parts
import system
import taking
import titles

RETRY = 60  # 空き不足などのときに、もう一度試すまでの秒数
TWINS = "同じ番号の機器が2台あり、見分けられません。1台だけを接続してください。"
UNREADABLE = "レコーダーを読めません。つなぎ直してください。"
WAITING = "空き容量が足りません。空きしだい、続きをインポートします。"
CONFIRM = 30  # 識別子を調べ直す間隔（秒）
GLANCE = 5  # 画面に出す一覧を、読み直さずに使う秒数
SHORT = 3  # 録音がこの秒数より短ければ、電源の入れ切りなどとみなして取り込まない
MINUTE = 60  # つないでいる間、分が変わるたびに時刻を書き直す。抜いたときの遅れを 1 分ほどに抑える
CLOCK = 3600  # 時計のずれとして見のがす秒数
MAX_ROWS = 300


def dated(source, mark, name, made):
    """レコーダーの録音の日時と、それが推定か。

    時計の合っていない機種がある。これからの日時や、前につないだ時より古い「新しい録音」は信じず、取り込んだ日にする。
    """
    when, now = titles.recorded(name) or made, time.time()
    older = when < source.get("last", 0) - CLOCK and mark not in source.get("asked", ())
    return (now, True) if when > now + CLOCK or older else (when, False)


def history_id(key, mark, entry):
    """同じ録音が別のレコーダーにもある場合や、確認中に取り込み直した場合を区別する。"""
    if "history" in entry:
        return entry["history"]
    # 番号を保存していなかった版の履歴にも、読み取りだけで同じ番号を付ける。
    data = json.dumps([key, mark, entry], sort_keys=True)
    return hashlib.sha256(data.encode()).hexdigest()[:24]


def status(mark, entry, seen, manual):
    """取り込んだかどうか。最初の画面の件数と、一覧で同じ見分け方をする。"""
    if entry:
        return "done" if entry["job"] else "short" if entry.get("short") else "failed"
    # 登録の前から入っていた録音か、記録を付ける前の版で取り込んだ録音は new。同じ録音のノートがあれば、インポートのときに中身で気づく
    if mark in manual:
        return "manual"
    return "new" if mark in seen else "waiting"


def takeable(row):
    """選んで取り込めるか。ノートを消した録音は、もう一度取り込める。"""
    return row["state"] in ("new", "manual", "failed", "short") or row["deleted"]


def too_short(source, group):
    mark, path = group[0][:2]
    if len(group) > 1 or mark in source.get("asked", ()):
        return False
    try:
        seconds = audio_files.duration(path)
    except (OSError, ValueError, subprocess.SubprocessError):
        return False
    return seconds is not None and seconds < SHORT


class RecorderMonitor(taking.Collector):
    def __init__(self, settings, eraser):
        super().__init__(settings)
        self.eraser = eraser
        self.troubles = {}  # 識別子 → 困っていること。1 台の不調を、ほかの機器に出さない
        self.mounted = {}  # 場所 → 識別子（調べられないものは空）
        self.stamps = {}  # 場所 → 差し替えに気づくための印
        self.asked = {}  # 場所 → 識別子を最後に調べた時刻
        self.adjusted = {}  # 場所 → 次に時刻を合わせる時刻
        self.retry = {}  # 識別子 → 次に調べる時刻
        self.steps = {}  # 識別子 → [済んだファイルの数, 全部の数, 新しくノートにした数, 済んだ大きさ, 全部の大きさ]。いまつないでいる間のこと
        self.reading = {}  # 識別子 → 読み出しの進み（files は読み終えた数、percent、minutes、joining はつないでいる数）
        self.held = {}  # 識別子 → 中にある録音の印。調べたときのもの
        self.glances = {}  # 場所 → (見た時刻, 中の録音)。画面に出すときだけ使う

    def refresh_mounts(self):
        """つながっているボリュームを調べ、新しくつながった識別子を返す。"""
        try:
            now = system.volumes()
        except OSError:
            now = set()
        for gone in set(self.mounted) - now:
            self.forget(gone)
        fresh = []
        for path in now:
            try:
                stamp = system.volume_stamp(path)
            except OSError:
                self.forget(path)
                continue
            # 同じ場所のまま、別の機器に差し替えられることがある（眠っている間など）。
            if path in self.mounted and self.stamps.get(path) != stamp:
                self.forget(path)
            elif path in self.mounted and time.monotonic() - self.asked.get(path, 0) > CONFIRM:
                self.asked[path] = time.monotonic()  # 番号を取れなかったものと、印だけでは分からない差し替え
                if system.volume_id(path) != self.mounted[path]:
                    self.forget(path)
            if path not in self.mounted:
                self.mounted[path], self.stamps[path], self.asked[path] = system.volume_id(path), stamp, time.monotonic()
                fresh.append(self.mounted[path])
        return fresh

    def forget(self, path):
        for kept in (self.steps, self.reading, self.held):
            kept.pop(self.mounted.get(path), None)
        for kept in (self.mounted, self.stamps, self.asked, self.adjusted, self.glances):
            kept.pop(path, None)

    def places(self):
        """識別子 → 場所。同じ識別子が 2 台つながっていれば、どちらか分からないので、どちらも使わない。"""
        keys = list(self.mounted.values())
        return {key: path for path, key in self.mounted.items() if key and keys.count(key) == 1}

    @property
    def problem(self):
        """設定に出す 1 行。"""
        known = [r["id"] for r in self.settings["recorders"]]
        return next((self.troubles[k] for k in known if self.troubles.get(k)), "")

    def origins(self):
        """ノートの番号 → 取り込んだレコーダーの呼び名。2 台以上を登録したときだけ。"""
        with self.settings.lock:
            rows = self.settings["recorders"]
            return {e["job"]: r["name"] for r in rows for e in r.get("log", {}).values() if e.get("job")} if len(rows) > 1 else {}

    def shown(self):
        """最初の画面に出す、登録済みのレコーダー。つながっていなければ here は False。

        total は中にある録音の数、imported と left はインポート済みとまだの数（短すぎるもの、読めないものは、どちらにも入れない）。done と all は取り込みの進み、at はいま何本目か。まだ中を調べていなければ all は None。made はつないでから取り込んだ数。
        """
        with self.settings.lock:
            there = self.places()
            rows = []
            for r in self.settings["recorders"]:
                path, (done, count, made, *_) = there.get(r["id"]), self.steps.get(r["id"], (0, None, 0))
                row = dict(id=r["id"], name=r["name"], here=bool(path), last=r.get("last"), problem=self.troubles.get(r["id"], ""))
                if path:
                    row.update(done=done, all=count, made=made)
                    held, log, seen = self.held.get(r["id"], ()), r.get("log", {}), set(r["seen"])
                    manual = set(r.get("manual", ()))
                    counts = Counter(status(m, log.get(m), seen, manual) for m in held)
                    # 更新前から開いている画面には従来の合計も返す。
                    row.update(total=len(held), counts=counts, imported=counts["done"], left=counts["new"] + counts["manual"] + counts["waiting"])
                    if done < (count or 0):
                        now = self.reading.get(r["id"], {})
                        row.update({k: v for k, v in now.items() if k != "files"}, at=min(count, done + now.get("files", 0) + 1))
                    with contextlib.suppress(OSError):
                        size = shutil.disk_usage(path)
                        row.update(free=size.free, bytes=size.total)
                rows.append(row)
            return rows

    def rename(self, key, name):
        """画面での呼び名。同じ「NO NAME」が並んでも見分けられる。機器の中の名前は変えない。見分けは識別子でする。"""
        name = " ".join(name.split()) if isinstance(name, str) else ""
        if not 0 < len(name) <= 40:
            raise ValueError
        with self.settings.lock:
            found = [r for r in self.settings["recorders"] if r["id"] == key]
            for r in found:
                r["name"] = name
            self.settings.save()
            return bool(found)

    def connected(self, source, folder):
        """いまもその機器か。見回りの間に、同じ場所へ別の機器が差し替えられることがある。"""
        if system.volume_id(folder) == source["id"]:
            return True
        with self.settings.lock:
            self.forget(folder)  # 次の見回りで調べ直す
        return False

    def watch(self):
        """つながったレコーダーと、やり直しの時刻が来たレコーダーを調べる。"""
        now = time.monotonic()
        with self.settings.lock:
            for key in self.refresh_mounts():
                self.retry[key] = now
            known = {r["id"]: r for r in self.settings["recorders"]}
            there = self.places()
            due = [(known[key], path) for key, path in there.items() if key in known and self.retry.get(key, float("inf")) <= now]
            twins = known.keys() & (set(self.mounted.values()) - there.keys())
            for key in known:
                if key in twins:
                    self.troubles[key] = TWINS
                elif self.troubles.get(key) == TWINS:
                    del self.troubles[key]
        for recorder, path in due:
            if not self.connected(recorder, path):
                continue
            with self.settings.lock:
                self.retry.pop(recorder["id"], None)
                self.troubles.pop(recorder["id"], None)  # やり直している間は、進みを出す
            try:
                left, problem = self.take_new(recorder, path), ""
            except PermissionError:
                left, problem = True, system.DENIED
            except OSError as exc:  # 読んでいる途中で抜かれたか、読めない
                left = path.exists()
                problem = UNREADABLE if left and exc.errno != errno.ENOSPC else ""
            with self.settings.lock:
                self.troubles[recorder["id"]] = problem or (WAITING if left else "")
                if left:
                    self.retry[recorder["id"]] = time.monotonic() + RETRY
        self.set_clocks()
        self.eraser.erase(self)

    def take_new(self, source, folder):
        """新しい録音を取り込む。残りがあれば True。"""
        with self.settings.lock:
            seen = set(source["seen"])
        there = taking.recordings(folder)
        rows = [row for row in there if row[0] not in seen]
        groups = recorder_parts.chains(rows, folder)
        with self.settings.lock:
            self.held[source["id"]] = {row[0] for row in there}
            made = self.steps.get(source["id"], [0, 0, 0])[2]
            self.steps[source["id"]] = [0, len(rows), made, 0, sum(row[2] for row in rows)]
        try:
            left = self.collect(source, folder, groups)
        finally:
            self.reading.pop(source["id"], None)
        with self.settings.lock:
            if left is False and self.settings.in_use(source):
                done = set(source["seen"])
                asked = [m for m in source.get("asked", []) if m not in done]  # この間に選ばれたものは、次の回に取り込む
                source.update(last=time.time(), asked=asked)
                self.settings.save()
        return left

    def accept(self, source, group):
        mark, path, _, made = group[0]
        if jobs.gate.closed:  # 更新の前。読んでも受け付けられない
            return taking.Taken(taking.LATER), {}
        if too_short(source, group):
            return taking.Taken(taking.REFUSED), dict(short=True)
        when = dated(source, mark, path.name, made)
        if len(group) == 1:
            return taking.take_group(group, self.settings, *when, tell=self.teller(source, group)), {}
        if not recorder_parts.room(group):
            return taking.Taken(taking.LATER), {}
        with recorder_parts.gathered(group, self.teller(source, group)) as (rows, prints):
            self.reading[source["id"]] = dict(self.reading.get(source["id"], {}), joining=len(group))
            done = taking.take_group(rows, self.settings, *when)
            return done, dict(fingerprints=prints() if done.whole else {})

    def teller(self, source, group):
        """読み出しの進みを控える関数。割合と残り時間は、いまつないでいる間に取り込む全部に対するもの。"""
        read, began, ends = 0, system.uptime(), list(itertools.accumulate(row[2] for row in group))

        def tell(size):
            nonlocal read
            read += size
            step = self.steps.get(source["id"])
            if not step or not self.settings.in_use(source):
                return
            spent, over = system.uptime() - began, step[3] + read
            left = spent * (step[4] - over) / read if read and spent > 3 else 0
            self.reading[source["id"]] = dict(files=min(len(group) - 1, sum(end <= read for end in ends)), percent=min(100, int(100 * over / step[4])), minutes=round(left / 60))

        return tell

    def note(self, source, group, done, about):
        for mark, _, _, made in group:
            entry = dict(job=done.job, made=made, history=secrets.token_hex(12), **(dict(short=True) if about.get("short") else {}))
            chosen = mark in source.get("asked", [])  # 画面で選んで取り込んだもの。前から入っていた録音なので、消さない
            self.eraser.remember(entry, mark, about.get("fingerprints", {}), chosen)
            source.setdefault("log", {})[mark] = entry
        marks = {row[0] for row in group}
        source["asked"] = [m for m in source.get("asked", []) if m not in marks]

    def after(self, source, group, done):
        if step := self.steps.get(source["id"]):
            step[0] += len(group)
            step[2] += done.outcome == taking.CREATED
            step[3] += sum(row[2] for row in group)
        self.reading.pop(source["id"], None)

    def set_clocks(self):
        """つながっているレコーダーの時刻を合わせる。"""
        with self.settings.lock:
            there = self.places() if self.settings["clock"] else {}
            work = [(r, there[r["id"]]) for r in self.settings["recorders"] if r["id"] in there]
            for gone in set(self.adjusted) - {path for _, path in work}:
                del self.adjusted[gone]
        for recorder, path in work:
            if not self.connected(recorder, path):
                continue
            if time.monotonic() >= self.adjusted.get(path, 0):
                self.adjusted[path] = time.monotonic() + MINUTE - time.time() % MINUTE
                try:
                    recorder_clock.adjust(path)
                except OSError:  # 抜かれたか、書き込めない。次の回に試す
                    print("レコーダーの時刻を書けません", file=sys.stderr, flush=True)

    def add(self, key, old):
        """レコーダーを登録する。いま入っている録音は、頼まれたときだけ取り込む。"""
        with self.settings.lock:
            path = self.places().get(key)
            if not path or any(r["id"] == key for r in self.settings["recorders"]):
                return False
        seen = [] if old else [row[0] for row in taking.recordings(path)]
        with self.settings.lock:
            name, used = system.volume_name(path), {r["name"] for r in self.settings["recorders"]}
            same = next(n for n in (name, *(f"{name} {k}" for k in range(2, 100)), name + " +") if n not in used or n.endswith("+"))
            recorder = dict(id=key, name=same, seen=seen)
            self.settings.save(recorders=[*self.settings["recorders"], recorder])
            self.retry[key] = time.monotonic()
        return True

    def remove(self, key, name=None):
        """登録を外す。name は、確かめたときの名前。変わっていれば外さない。"""
        with self.settings.lock:
            if name is not None and not any((r["id"], r["name"]) == (key, name) for r in self.settings["recorders"]):
                return False
            left = [r for r in self.settings["recorders"] if r["id"] != key]
            found = len(left) < len(self.settings["recorders"])
            self.settings.save(recorders=left)
            for kept in (self.steps, self.reading, self.held):
                kept.pop(key, None)
            return found

    def inside(self, path):
        """つながったレコーダーの中の録音。画面が何度も聞くので、少しの間は前の答えを使う。"""
        now = time.monotonic()
        when, rows = self.glances.get(path, (0, None))
        if rows is None or now - when > GLANCE:
            try:
                rows = taking.recordings(path)
            except OSError:
                rows = []
            self.glances[path] = (time.monotonic(), rows)
        return rows

    def recorded(self):
        """登録したレコーダーの録音と、取り込んだかどうか。新しい順。

        取り込みの記録に、ファイル名は残さない。名前は、レコーダーの中かノートから出す。ノートを消せば、名前も消える。
        """
        with self.settings.lock:
            found = self.places()
            sources = [
                (r["id"], found.get(r["id"]), set(r["seen"]), set(r.get("manual", ())), dict(r.get("log", {})))
                for r in self.settings["recorders"]
            ]
        with jobs.lock:
            notes = {j["id"]: j.get("original", j["name"]) for j in jobs.store.living()}
        rows = []
        for key, path, seen, manual, log in sources:
            there = {r[0]: r for r in self.inside(path)} if path else {}
            for mark in there.keys() | log.keys():
                row, entry = there.get(mark), log.get(mark)
                name = row[1].name if row else ""
                if entry:
                    name = name or notes.get(entry["job"], "")
                rows.append(
                    dict(
                        recorder=key,
                        id=mark,
                        name=name,
                        made=entry["made"] if entry else row[3],
                        state=status(mark, entry, seen, manual),
                        history=history_id(key, mark, entry) if entry else None,
                        here=bool(row),
                        deleted=bool(entry and entry["job"] and entry["job"] not in notes),
                    )
                )
        return sorted(rows, key=lambda r: (-r["made"], r["name"]))

    def listed(self, only=None, whole=False):
        rows = [r for r in self.recorded() if only in (None, r["recorder"])]
        return dict(rows=rows if whole else rows[:MAX_ROWS], total=len(rows), new=sum(r["state"] == "new" for r in rows),
                    history=sum(bool(r["history"]) for r in rows))

    def clear_history(self, ids):
        """選択した履歴だけを一括で消す。seen は残し、再接続でも自動で取り込まない。"""
        if not isinstance(ids, list) or not ids or not all(isinstance(k, str) and len(k) == 24 for k in ids):
            raise ValueError
        wanted = set(ids)
        with self.settings.lock:
            changes = []
            for r in self.settings["recorders"]:
                log = r.get("log", {})
                marks = {m for m, entry in log.items() if history_id(r["id"], m, entry) in wanted}
                if marks:
                    changes.append((r, r.copy(), marks))
            if sum(len(marks) for _, _, marks in changes) != len(wanted):
                return False
            # 見回り中のレコーダーのオブジェクトは入れ替えない。
            for r, old, marks in changes:
                r["log"] = {m: e for m, e in old["log"].items() if m not in marks}
                r["manual"] = sorted(set(old.get("manual", ())) | marks)
            try:
                self.settings.save()
            except OSError:
                for r, old, _ in changes:
                    r.clear()
                    r.update(old)
                raise
        return True

    def fetch(self, mark=None, only=None):
        """取り込んでいない録音を取り込む。印がなければ、まだのもの全部（only があれば、そのレコーダーの分だけ）。読めなかった録音は、選んだときだけ。"""
        wanted, rows = {}, self.recorded()
        if mark is not None and only is None and len({r["recorder"] for r in rows if r["id"] == mark}) > 1:
            return False  # 2 台に同じ番号の録音がある。片方がインポート済みでも、外してあっても、どちらのことかは決められない
        for r in rows:
            if r["here"] and only in (None, r["recorder"]) and (r["state"] == "new" if mark is None else r["id"] == mark and takeable(r)):
                wanted.setdefault(r["recorder"], set()).add(r["id"])
        if mark is not None:  # 分かれて保存された録音は、1 つ選べば続きも一緒に取り込む
            with self.settings.lock:
                there = self.places()
            for key, marks in wanted.items():
                new = {r["id"] for r in self.recorded() if r["recorder"] == key and takeable(r)}
                rows = [row for row in self.inside(there[key]) if row[0] in new] if key in there else []
                for group in recorder_parts.chains(rows, there.get(key, "")):
                    found = {row[0] for row in group}
                    marks |= found if found & marks else set()
        with self.settings.lock:
            for recorder in self.settings["recorders"]:
                marks = wanted.get(recorder["id"])
                if marks:
                    recorder["asked"] = [*recorder.get("asked", []), *marks]  # 前から入っていた録音。古くてよい
                    recorder["seen"] = [m for m in recorder["seen"] if m not in marks]
                    if "manual" in recorder:
                        recorder["manual"] = [m for m in recorder["manual"] if m not in marks]
                    for m in marks:
                        recorder.get("log", {}).pop(m, None)
                    self.retry[recorder["id"]] = time.monotonic()
            self.settings.save()
        return bool(wanted)

    def unknown(self, there):
        """つながっている、まだ登録していないレコーダー。(一覧, 読めないものがあったか)"""
        with self.settings.lock:
            known = {r["id"] for r in self.settings["recorders"]}
        found, denied = [], False
        for key, path in there.items():
            if key in known:
                continue
            try:
                rows, total = taking.recordings(path), shutil.disk_usage(path).total
            except PermissionError:
                denied = True
                continue
            except OSError:
                continue
            if rows:  # 録音の入っていない外付けディスクは出さない。
                latest = max(titles.recorded(row[1].name) or row[3] for row in rows)
                found.append(dict(id=key, name=system.volume_name(path), count=len(rows), bytes=total, latest=latest))
        return found, denied
