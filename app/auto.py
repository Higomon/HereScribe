"""自動の取り込みと保存。

登録したボイスレコーダーがつながったとき、見張るフォルダに録音が入ったときに、新しい録音を受け付けに回す。
もとの録音は読むだけで、変えない。レコーダーの録音は、利用者がオンにしたときだけ、写しを確かめて消す（erase）。 AirDrop で届いた音声は、保存先に同じものができたら片づける（tidy）。レコーダーに書くのも、利用者がオンにしたときの時刻だけ（recorder_clock.py）。
保存先のフォルダを決めておくと、できあがった文字起こしと文書をそこにも書き出す。
"""

import contextlib
import filecmp
import hashlib
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import threading
import time

import audio_files
import audio_place
import config
import dictionary
import formats
import jobs
import note_store
import ollama
import recorder_clock
import recorder_parts
import reports
import system
import titles

STORE = config.HOME / "auto.json"
POLL = 2
RETRY = 60  # 空き不足などのときに、もう一度試すまでの秒数
INBOX_POLL = 5
SETTLE = 4  # 見張るフォルダでは、書き込みがこの秒数止まってから取り込む
SOUND = jobs.FORMATS - {kind[1:] for kind in jobs.VIDEO_FORMATS}  # レコーダーからは音声だけ
MAX_FILES = 50_000
NO_INBOX = "見張るフォルダを読めません。つなぎ直すか、選び直してください。"
NO_FOLDER = "保存先のフォルダが見つかりません。つなぎ直すか、選び直してください。"
OWN_FOLDER = "文字起こし済みの音声の保存先です。別のフォルダを選んでください。"
NO_ERASE = "レコーダーの録音を削除できません。書き込み禁止になっていないか確かめてください。"
TWINS = "同じ番号の機器が2台あり、見分けられません。1台だけを接続してください。"
WAITING = "空き容量が足りません。空きしだい、続きを取り込みます。"
lock = threading.RLock()
choosing = threading.Lock()
state = dict(folder="", since=0.0, language="ja", recorders=[], inbox=None, documents=[], titles=True, clock=False, erase=False, came=[])
mounted = {}  # 場所 → 識別子（調べられないものは空）
adjusted = {}  # 場所 → 次に時刻を合わせる時刻
erasing = {}  # 識別子 → 削除できなかったレコーダーを、次に試す時刻
retry = {}  # 識別子 → 次に調べる時刻
problems = dict(folder="", recorder="", inbox="")
arrived = {}  # 見張るフォルダの録音の印 → 最初に見た時刻
taken = 0  # 起動してから取り込んだ件数
twice = {}  # AirDrop で届いたが、同じ録音のノートがある音声の印 → そのノートの番号。画面で聞く
anyway = set()  # それでも取り込むと答えた音声の印
glances = {}  # 場所 → (見た時刻, 中の録音)。画面に出すときだけ使う
GLANCE = 5
SHORT = 3  # レコーダーの録音がこの秒数より短ければ、電源の入れ切りなどとみなして取り込まない
ADJUST = 600  # つないでいる間、レコーダーの時刻を書き直す間隔。抜いたときのずれは、これより小さい
CLOCK = 3600  # レコーダーの時計のずれとして見のがす秒数
MAX_ROWS = 300


def load():
    with lock, contextlib.suppress(OSError, ValueError):
        if STORE.exists():
            state.update(json.loads(STORE.read_text()))
            if any("template" in p for p in state["documents"]):  # 前の版は、書式の中身もここに持っていた
                set_documents(state["documents"])
        elif system.AIRDROP:  # 初めてのとき。iPhone から送るだけで始まる
            set_airdrop(True)


def save():
    tmp = STORE.with_suffix(".tmp")
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w") as f:
        json.dump(state, f)
    system.swap(tmp, STORE)


def refresh_mounts():
    """つながっているボリュームを調べ、新しくつながった識別子を返す。"""
    try:
        now = system.volumes()
    except OSError:
        now = set()
    for gone in set(mounted) - now:
        del mounted[gone]
    fresh = []
    for path in now - set(mounted):
        mounted[path] = system.volume_id(path)
        fresh.append(mounted[path])
    return fresh


def places():
    """識別子 → 場所。同じ識別子が 2 台つながっていれば、どちらか分からないので、どちらも使わない。"""
    keys = list(mounted.values())
    return {key: path for path, key in mounted.items() if key and keys.count(key) == 1}


def still(source, mount):
    """いまもその機器か。見回りの間に、同じ場所へ別の機器が差し替えられることがある。"""
    if system.volume_id(mount) == source["id"]:
        return True
    with lock:
        mounted.pop(mount, None)  # 次の見回りで調べ直す
    return False


def mark_of(path, mount, info):
    text = f"{path.relative_to(mount)}\n{info.st_size}\n{int(info.st_mtime)}"
    return hashlib.sha256(text.encode("utf-8", "surrogateescape")).hexdigest()[:24]


def recordings(mount, kinds=SOUND):
    """(印, 場所, 大きさ, 録音の時刻)。印は場所・大きさ・日時から作り、ファイル名は保存しない。"""

    def stop(error):
        raise error

    found = []
    for folder, names, files in os.walk(mount, onerror=stop):
        names[:] = sorted(n for n in names if not n.startswith(".") and n not in system.SKIP)
        names[:] = [n for n in names if n not in (audio_place.NAME, audio_place.WORKING)]  # 自分で移した音声。取り込むと、終わりなく繰り返す
        for name in sorted(files):
            path = Path(folder, name)
            if name.startswith(".") or path.suffix.lower()[1:] not in kinds or path.is_symlink():
                continue
            info = path.stat()
            if info.st_size:
                found.append((info.st_mtime, mark_of(path, mount, info), path, info.st_size, info.st_mtime))
            if len(found) >= MAX_FILES:
                break
    return [row[1:] for row in sorted(found)]


def take(path, size, recorded=None, guess=False, again=False):
    """1 件を受け付けに回す。ノートの番号 / False 受け付けられない録音 / None あとで試す。

    中身が同じ録音のノートがあれば、again でないかぎり新しく作らず、その番号を返す。
    """
    same = None if again else jobs.same_recording(path, size)
    if same:
        return same["id"]
    with jobs.lock:
        status, made = jobs.register(
            path.name,
            size,
            dictionary.rows(),
            corrector=ollama.default(),
            language=state["language"],
            title=state["titles"],
            recorded=recorded,
            guess=guess,
        )
        j = jobs.items[made["id"]] if status == 201 else None
    if status == 507:
        return None
    if status != 201:
        return False
    with path.open("rb") as f:
        status = jobs.upload(j, f, size)
    if status == 200:
        with jobs.lock, lock:
            if j["state"] != "deleting":
                jobs.update(j, plan=state["documents"], notify=True)  # 終わったら mail.py が知らせる
        return j["id"]
    # 途中で抜かれたときは、次につないだときにやり直す。
    return False if path.exists() else None


def dated(source, mark, name, made):
    """レコーダーの録音の日時と、それが推定か。

    時計の合っていない機種がある。これからの日時や、前につないだ時より古い「新しい録音」は信じず、取り込んだ日にする。
    """
    when, now = titles.recorded(name) or made, time.time()
    older = when < source.get("last", 0) - CLOCK and mark not in source.get("asked", ())
    return (now, True) if when > now + CLOCK or older else (when, False)


def in_use(source):
    return source is state["inbox"] or any(source is r for r in state["recorders"])


def take_group(group, *when):
    """ひと続きの録音を 1 つのノートにする。つなげなければ、別々に取り込めるよう、空を返す。"""
    paths, size = [row[1] for row in group], sum(row[2] for row in group)
    if len(group) == 1:
        return take(paths[0], size, *when)
    if shutil.disk_usage(jobs.STORE).free < 2 * size + jobs.FREE_FLOOR:
        return None
    try:
        with recorder_parts.joined(paths) as path:
            done = take(path, path.stat().st_size, *when)
    except (OSError, ValueError, subprocess.SubprocessError) as exc:
        if not all(p.exists() for p in paths):  # 途中で抜かれた
            return None
        print("録音をつなげません:", type(exc).__name__, file=sys.stderr, flush=True)
        return ""
    if done:
        with jobs.lock:
            if done in jobs.items and jobs.items[done]["state"] != "deleting":
                jobs.update(jobs.items[done], parts=len(group))
    return done


def too_short(source, group):
    mark, path = group[0][:2]
    if len(group) > 1 or mark in source.get("asked", ()):
        return False
    try:
        seconds = audio_files.duration(path)
    except (OSError, ValueError, subprocess.SubprocessError):
        return False
    return seconds is not None and seconds < SHORT


def collect(source, folder, settle=0):
    """新しい録音を古い順に取り込む。残りがあれば True。"""
    global taken
    recorder = source is not state["inbox"]
    with lock:
        seen = set(source["seen"])
    rows = [row for row in recordings(folder, SOUND if recorder else jobs.FORMATS) if row[0] not in seen]
    if not recorder and source.get("airdrop"):
        rows = [row for row in rows if system.airdropped(row[1])]
    groups = recorder_parts.chains(rows, folder) if recorder else [[row] for row in rows]
    while groups:
        group = groups.pop(0)
        mark, path, _, made = group[0]
        with lock:
            if jobs.shutdown.is_set() or not in_use(source):
                return False
        if recorder and not still(source, folder):
            return False
        if settle and time.monotonic() - arrived.setdefault(mark, time.monotonic()) < settle:
            continue
        before, short = len(jobs.items), recorder and too_short(source, group)
        try:
            if mark in anyway:
                done = take(path, group[0][2], again=True)
            else:
                done = not short and take_group(group, *(dated(source, mark, path.name, made) if recorder else ()))
        except ValueError:  # 受け付けられない名前
            done = False
        if done is None:
            return True
        if done == "":
            groups[:0] = [[row] for row in group]
            continue
        with lock:
            for mark, _, _, made in group:
                source["seen"].append(mark)
                if recorder:
                    source.setdefault("log", {})[mark] = dict(
                        job=done or "", made=made, **(dict(short=True) if short else {}), **(dict(erase=True) if done and state.get("erase") else {})
                    )
                arrived.pop(mark, None)
            save()
            new = len(jobs.items) > before
            taken += bool(done) and new
            anyway.discard(mark)
            if done and not recorder and source.get("airdrop"):
                if new:
                    put_aside(path, mark, done)
                else:
                    twice[mark] = done  # 送った本人が待っているので、黙って飛ばさない
    with lock:
        if recorder and in_use(source):
            source.update(last=time.time(), asked=[])
            save()
    return False


def watch():
    """つながったレコーダーと、やり直しの時刻が来たレコーダーを調べる。"""
    now = time.monotonic()
    with lock:
        for key in refresh_mounts():
            retry[key] = now
        known = {r["id"]: r for r in state["recorders"]}
        due = [
            (known[key], path)
            for key, path in places().items()
            if key in known and retry.get(key, float("inf")) <= now
        ]
        twins = known.keys() & (set(mounted.values()) - places().keys())
        if twins or problems["recorder"] == TWINS:
            problems["recorder"] = TWINS if twins else ""
    for recorder, path in due:
        if not still(recorder, path):
            continue
        retry.pop(recorder["id"], None)
        try:
            left, problem = collect(recorder, path), ""
        except PermissionError:
            left, problem = True, system.DENIED
        except OSError:  # 読んでいる途中で抜かれた
            left, problem = path.exists(), ""
        problems["recorder"] = problem or (WAITING if left else "")
        if left:
            retry[recorder["id"]] = time.monotonic() + RETRY
    set_clocks()
    erase()


def set_clocks():
    """つながっているレコーダーの時刻を合わせる。"""
    with lock:
        there = places() if state["clock"] else {}
        work = [(r, there[r["id"]]) for r in state["recorders"] if r["id"] in there]
        for gone in set(adjusted) - {path for _, path in work}:
            del adjusted[gone]
    for recorder, path in work:
        if not still(recorder, path):
            continue
        if time.monotonic() >= adjusted.get(path, 0):
            adjusted[path] = time.monotonic() + ADJUST
            try:
                recorder_clock.adjust(path)
            except OSError:  # 抜かれたか、書き込めない。次の回に試す
                print("レコーダーの時刻を書けません", file=sys.stderr, flush=True)


def safe(j):
    """文字起こしと、長さのそろった音声が、手元にあるか。"""
    kept = audio_place.find(j, jobs.directory(j))
    if audio_place.state["folder"] and not j.get("audioAt") or not kept.is_file():
        return False
    if not (jobs.directory(j) / "result").is_file() or not j.get("duration"):
        return False
    try:
        return abs((audio_files.duration(kept) or 0) - j["duration"]) <= 2
    except (OSError, ValueError, subprocess.SubprocessError):
        return False


def erase():
    """文字起こしの終わった録音を、レコーダーから消す。

    オンにした後に取り込んだものだけ。印（場所・大きさ・日時）と中身が取り込んだときと同じで、手元に音声があるときに限る。
    """
    with lock:
        found = places()
        work = [
            (r, found[r["id"]], {m: e["job"] for m, e in r.get("log", {}).items() if e.get("erase")})
            for r in state["recorders"]
            if state.get("erase") and r["id"] in found and time.monotonic() >= erasing.get(r["id"], 0)
        ]
    for recorder, mount, marks in work:
        with jobs.lock:
            notes = {m: jobs.items.get(key) for m, key in marks.items()}
            gone = [m for m, j in notes.items() if not j or j["state"] == "deleting" or j.get("audioDeleted")]
            ready = {m: j for m, j in notes.items() if m not in gone and audio_place.heard(j)}
        if not gone and not ready:
            continue
        try:
            there = {row[0]: row[1] for row in recordings(mount)} if ready else {}
            for mark, j in ready.items():
                path = there.get(mark)
                if path and not safe(j):
                    continue  # 音声を保存先に移す前か、ディスクが外れている
                # つないだ録音は、つなぐときに長さを確かめてある。
                if path and (j.get("parts") or audio_files.fingerprint(path, jobs.shutdown) == j.get("audioFingerprint")):
                    with jobs.lock:
                        if jobs.shutdown.is_set() or not state.get("erase") or jobs.items.get(j["id"]) is not j or j["state"] == "deleting":
                            return
                        if not still(recorder, mount):
                            return
                        path.unlink()
                    glances.pop(mount, None)
                gone.append(mark)
            if problems["recorder"] == NO_ERASE:
                problems["recorder"] = ""
        except OSError:
            if mount.exists():
                problems["recorder"] = NO_ERASE
            erasing[recorder["id"]] = time.monotonic() + RETRY
        with lock:
            for mark in gone:
                recorder.get("log", {}).get(mark, {}).pop("erase", None)
            if gone:
                save()


def watch_inbox():
    """見張るフォルダを調べる。"""
    with lock:
        inbox = state["inbox"]
    problem = ""
    if inbox and {audio_place.NAME, audio_place.WORKING} & set(Path(inbox["path"]).parts):
        problem = OWN_FOLDER
    elif inbox:
        try:
            if collect(inbox, Path(inbox["path"]), SETTLE):
                problem = WAITING
        except OSError:
            problem = NO_INBOX
    problems["inbox"] = problem


def follow_up():
    """自動で取り込んだ録音の文字起こしが終わったら、決めておいた文書を 1 つずつ作る。"""
    with jobs.lock:
        for j in jobs.items.values():
            ready = j["state"] == "done" or (j["kind"] != "speech" and j["state"] == "failed")
            if not j.get("plan") or not ready:
                continue
            step, left = j["plan"][0], j["plan"][1:]
            model = ollama.default()
            if step.get("source") == "business" and not (jobs.directory(j) / "business").is_file():
                model = None  # 仕分けに失敗したか、業務の発言がなかった。全体からは作らない
            jobs.update(j, plan=left)
            made = formats.find(step["kind"], jobs.language(j))
            if model and (made or "template" in step):  # 消された書式はとばす
                jobs.operate(j, "minutes", {**(made or {}), **step, "model": model})


def set_documents(rows):
    """自動で作る文書。仕分けがあれば最初に行い、ほかの文書は業務の分だけから作る。

    中身や名前が付いていれば、書式として保存する。作るときは、その時点の書式を使う。
    """
    if not isinstance(rows, list):
        raise ValueError
    plan, fresh = [], []
    for row in rows:
        if not isinstance(row, dict) or not reports.is_report(row.get("kind")) or row["kind"] in reports.PARTS:
            raise ValueError
        kind = row["kind"]
        if row.get("template"):
            made = reports.settings(dict(row, model="check:model"))
            if "name" in made:
                kind = formats.named(made["name"]) or kind
            fresh.append((kind, made["template"], state["language"], made.get("name")))
        elif not formats.find(kind, state["language"]):
            raise ValueError
        plan.append(dict(kind=kind))
    if len({p["kind"] for p in plan}) < len(plan):
        raise ValueError
    try:
        for row in fresh:
            formats.save(*row)
    except formats.Taken:
        raise ValueError from None
    plan.sort(key=lambda p: p["kind"] != "split")
    if plan and plan[0]["kind"] == "split":
        plan[1:] = [p if p["kind"] in reports.ONLY else dict(p, source="business") for p in plan[1:]]
    with lock:
        state["documents"] = plan
        save()


def drop_document(kind):
    """消した書式を、自動で作る文書から外す。"""
    with lock:
        state["documents"] = [p for p in state["documents"] if p["kind"] != kind]
        save()


def pending(j):
    """まだ書き出していない結果。(種類, 名前, できた時刻)"""
    if j["state"] != "done":
        return []
    made, english = j.get("exported", {}), jobs.language(j) == "en"
    rows = []
    if j["kind"] != "minutes" or j.get("records"):
        if not j.get("imported") and "result" not in made:
            rows.append(("result", "transcript" if english else "文字起こし", j["finished"]))
    for kind, record in j.get("records", {}).items():
        if made.get(kind) != record["finished"]:
            rows.append((kind, record["name"], record["finished"]))
    return [r for r in rows if r[2] >= state["since"]]


def export():
    """できあがった文字起こしと文書を、決めたフォルダに書き出す。同じ名前のファイルは上書きしない。"""
    with lock:
        folder = state["folder"]
    if not folder:
        problems["folder"] = ""
        return
    if not Path(folder).is_dir():
        problems["folder"] = NO_FOLDER
        return
    with jobs.lock:
        ready = [(j, pending(j)) for j in jobs.items.values()]
    problems["folder"] = ""
    for j, rows in ready:
        for kind, label, finished in rows:
            with jobs.lock:
                if j["state"] != "done":
                    break
                place = jobs.directory(j)
                text = note_store.transcript(place) if kind == "result" else (place / kind).read_text()
            try:
                target = Path(folder)
                part = reports.ONLY.get(kind, kind)
                if part in reports.PARTS:  # 業務とプライベートは、フォルダも分ける
                    target /= reports.PARTS[part]
                    target.mkdir(exist_ok=True)
                note_store.write_new(target, f"{titles.file_stem(j)}_{label}", text)
            except OSError:
                problems["folder"] = "保存先のフォルダに書き込めません。空き容量と許可を確かめてください。"
                return
            with jobs.lock:
                if j["id"] in jobs.items and j["state"] != "deleting":
                    jobs.update(j, exported=dict(j.get("exported", {}), **{kind: finished}))


def run():
    """見張りを続ける。取り込みに時間がかかっても書き出しが止まらないよう、別々に動かす。"""

    def loop(step, pause):
        while not jobs.shutdown.is_set():
            try:
                step()
            except (OSError, ValueError, KeyError) as exc:
                print("自動処理:", type(exc).__name__, file=sys.stderr, flush=True)
                jobs.shutdown.wait(10)
            jobs.shutdown.wait(pause)

    load()
    for step in ((watch, POLL), (watch_inbox, INBOX_POLL), (export, POLL), (follow_up, POLL), (tidy, INBOX_POLL)):
        threading.Thread(target=loop, args=step, daemon=True).start()


def view():
    with lock:
        known = {r["id"] for r in state["recorders"]}
        there = places()
        out = dict(
            folder=state["folder"],
            synced=bool(state["folder"]) and config.in_cloud(state["folder"]),
            language=state["language"],
            titles=state["titles"],
            clock=state["clock"],
            erase=state.get("erase", False),
            clockable=any(k in known and recorder_clock.supported(p) for k, p in there.items()),
            documents=[p["kind"] for p in state["documents"]],
            inbox=state["inbox"]["path"] if state["inbox"] else "",
            airdrop=bool(state["inbox"] and state["inbox"].get("airdrop")) if system.AIRDROP else None,
            inboxShown=system.place_names(state["inbox"]["path"]) if state["inbox"] else [],
            audioShown=system.place_names(audio_place.state["folder"]) if audio_place.state["folder"] else [],
            folderShown=system.place_names(state["folder"]) if state["folder"] else [],
            problem=problems["recorder"] or problems["inbox"] or problems["folder"],
            problems=dict(problems),
            taken=taken,
            recorders=[
                dict(id=r["id"], name=r["name"], connected=r["id"] in there)
                for r in state["recorders"]
            ],
        )
    found = []
    for key, path in there.items():
        if key not in known:
            try:
                rows, total = recordings(path), shutil.disk_usage(path).total
            except PermissionError:
                out["problem"] = out["problems"]["recorder"] = system.DENIED
                continue
            except OSError:
                continue
            if rows:  # 録音の入っていない外付けディスクは出さない。
                latest = max(titles.recorded(row[1].name) or row[3] for row in rows)
                found.append(dict(id=key, name=system.volume_name(path), count=len(rows), bytes=total, latest=latest))
    return dict(out, found=found)


def add(key, old):
    """レコーダーを登録する。いま入っている録音は、頼まれたときだけ取り込む。"""
    with lock:
        path = places().get(key)
        if not path or any(r["id"] == key for r in state["recorders"]):
            return False
    seen = [] if old else [row[0] for row in recordings(path)]
    with lock:
        state["recorders"].append(dict(id=key, name=system.volume_name(path), seen=seen))
        save()
        retry[key] = time.monotonic()
    return True


def inside(path):
    """つながったレコーダーの中の録音。画面が何度も聞くので、少しの間は前の答えを使う。"""
    now = time.monotonic()
    when, rows = glances.get(path, (0, None))
    if rows is None or now - when > GLANCE:
        try:
            rows = recordings(path)
        except OSError:
            rows = []
        glances[path] = (time.monotonic(), rows)
    return rows


def recorded():
    """登録したレコーダーの録音と、取り込んだかどうか。新しい順。

    取り込みの記録に、ファイル名は残さない。名前は、レコーダーの中かノートから出す。ノートを消せば、名前も消える。
    """
    with lock:
        found = places()
        sources = [
            (r["id"], found.get(r["id"]), set(r["seen"]), dict(r.get("log", {}))) for r in state["recorders"]
        ]
    with jobs.lock:
        notes = {j["id"]: (j.get("original", j["name"]), j["size"]) for j in jobs.items.values() if j["state"] != "deleting"}
    known, rows = set(notes.values()), []
    for key, path, seen, log in sources:
        there = {r[0]: r for r in inside(path)} if path else {}
        for mark in there.keys() | log.keys():
            row, entry = there.get(mark), log.get(mark)
            name = row[1].name if row else ""
            if entry:
                status = "done" if entry["job"] else "short" if entry.get("short") else "failed"
                name = name or notes.get(entry["job"], ("",))[0]
            elif mark not in seen:
                status = "waiting"
            else:  # 登録の前から入っていた録音か、記録を付ける前の版で取り込んだ録音
                status = "done" if (name, row[2]) in known else "new"
            rows.append(
                dict(
                    recorder=key,
                    id=mark,
                    name=name,
                    made=entry["made"] if entry else row[3],
                    state=status,
                    here=bool(row),
                    deleted=bool(entry and entry["job"] and entry["job"] not in notes),
                )
            )
    return sorted(rows, key=lambda r: (-r["made"], r["name"]))


def listed():
    rows = recorded()
    return dict(rows=rows[:MAX_ROWS], total=len(rows), new=sum(r["state"] == "new" for r in rows))


def fetch(mark=None):
    """取り込んでいない録音を取り込む。印がなければ、まだのもの全部。読めなかった録音は、選んだときだけ。"""
    wanted = {}
    for r in recorded():
        if r["here"] and (r["state"] == "new" if mark is None else r["id"] == mark and r["state"] in ("new", "failed", "short")):
            wanted.setdefault(r["recorder"], set()).add(r["id"])
    if mark is not None:  # 分かれて保存された録音は、1 つ選べば続きも一緒に取り込む
        with lock:
            there = places()
        for key, marks in wanted.items():
            new = {r["id"] for r in recorded() if r["recorder"] == key and r["state"] in ("new", "failed", "short")}
            rows = [row for row in inside(there[key]) if row[0] in new] if key in there else []
            for group in recorder_parts.chains(rows, there.get(key, "")):
                found = {row[0] for row in group}
                marks |= found if found & marks else set()
    with lock:
        for recorder in state["recorders"]:
            marks = wanted.get(recorder["id"])
            if marks:
                recorder["asked"] = [*recorder.get("asked", []), *marks]  # 前から入っていた録音。古くてよい
                recorder["seen"] = [m for m in recorder["seen"] if m not in marks]
                for m in marks:
                    recorder.get("log", {}).pop(m, None)
                retry[recorder["id"]] = time.monotonic()
        save()
    return bool(wanted)


def remove(key):
    with lock:
        left = [r for r in state["recorders"] if r["id"] != key]
        found = len(left) < len(state["recorders"])
        state["recorders"] = left
        save()
        return found


def set_language(value):
    if value not in ("ja", "en"):
        raise ValueError
    with lock:
        state["language"] = value
        save()


def set_clock(value):
    if type(value) is not bool:
        raise ValueError
    with lock:
        state["clock"] = value
        save()


def set_erase(value):
    if type(value) is not bool:
        raise ValueError
    with lock:
        state["erase"] = value
        if not value:  # オフにしたら、待っていた分も消さない
            for r in state["recorders"]:
                for entry in r.get("log", {}).values():
                    entry.pop("erase", None)
        erasing.clear()
        save()


def set_titles(value):
    if type(value) is not bool:
        raise ValueError
    with lock:
        state["titles"] = value
        save()


def set_folder(folder):
    """決めたあとにできた結果から書き出す。過去の分をまとめて書き出すことはしない。"""
    with lock:
        state.update(folder=folder, since=time.time())
        save()


def free_name(folder, name):
    old = Path(name)
    for n in range(1, 1000):
        path = Path(folder) / (old.name if n == 1 else f"{old.stem} {n}{old.suffix}")
        if not path.exists():
            return path
    raise OSError("名前が足りません")


def put_aside(path, mark, job):
    """取り込んだ AirDrop の音声を「文字起こし中」に移す。移せなければ、届いた場所のまま続ける。"""
    row, folder = dict(job=job, path=str(path), home=str(path), mark=mark), path.parent / audio_place.WORKING
    with contextlib.suppress(OSError):
        audio_place.prepare(folder)
        new = free_name(folder, path.name)
        path.rename(new)
        row["path"] = str(new)
        with lock:  # 同じ名前と日時で送り直されたときに、気づけるように
            if state["inbox"] and mark in state["inbox"]["seen"]:
                state["inbox"]["seen"].remove(mark)
    with lock:
        state.setdefault("came", []).append(row)
        save()


def bring_back(row):
    """ノートが消されたとき。音声はこれしか残っていないので、届いた場所に戻す。"""
    path, home = Path(row["path"]), Path(row["home"])
    if path == home or not path.is_file():
        return
    new = free_name(home.parent, home.name)
    info = path.stat()
    with lock:  # 戻した音声を、新しく届いたものとして取り込まない
        if state["inbox"] and new.is_relative_to(state["inbox"]["path"]):
            state["inbox"]["seen"].append(mark_of(new, state["inbox"]["path"], info))
            save()
        path.rename(new)


def tidy():
    """AirDrop で届いた音声を、文字起こしのあと片づける。

    保存先に、1 バイトも違わない写しがあれば消す。WAV のように形を変えて保存したものは、元の音声も保存先に移す。
    """
    with lock:
        rows = list(state.get("came", []))
    for row in rows:
        path, kept = Path(row["path"]), None
        with jobs.lock:
            j = jobs.items.get(row["job"])
            alive = j and j["state"] != "deleting" and not j.get("audioDeleted")
            if alive:
                if not audio_place.heard(j) or audio_place.state["folder"] and not j.get("audioAt"):
                    continue  # 文字起こしの途中か、保存先に移す前
                kept = audio_place.find(j, jobs.directory(j))
        if not alive:
            bring_back(row)
        elif path.is_file() and not path.is_symlink():
            if not kept.is_file():  # ディスクが外れている
                continue
            if not path.samefile(kept):
                if filecmp.cmp(path, kept, shallow=False):
                    path.unlink()
                elif j.get("audioAt"):
                    shutil.move(path, free_name(kept.parent, path.name))
        with lock:
            state["came"].remove(row)
            save()
        if path.parent.name == audio_place.WORKING:
            with contextlib.suppress(OSError):
                path.parent.rmdir()  # 空のときだけ消える


def answer(mark, again):
    """同じ録音のノートがある音声を、それでも取り込むか。"""
    with lock:
        if not isinstance(mark, str) or not twice.pop(mark, None):
            return False
        inbox = state["inbox"]
        if again and inbox and mark in inbox["seen"]:
            inbox["seen"].remove(mark)
            anyway.add(mark)
            arrived[mark] = time.monotonic() - SETTLE  # 書き込みは終わっている
            save()
    return True


def set_airdrop(on):
    """AirDrop で届いた音声だけにするか、フォルダの音声すべてにするか。AirDrop は「ダウンロード」に届く。"""
    if not isinstance(on, bool) or not system.AIRDROP:
        raise ValueError
    set_inbox(str(system.downloads()), on)


def set_inbox(folder, airdrop=False):
    """見張るフォルダを決める。いま入っている録音は取り込まない。"""
    inbox = dict(path=folder, airdrop=airdrop, seen=[r[0] for r in recordings(folder, jobs.FORMATS)]) if folder else None
    with lock:
        state["inbox"] = inbox
        arrived.clear()
        twice.clear()
        anyway.clear()
        save()


def place(value):
    """AI エージェントから渡された場所。クラウドと同期する場所は、画面で本人が選んだときだけ使う。"""
    path = Path(value).expanduser() if isinstance(value, str) else Path()
    if not path.is_absolute() or not path.is_dir() or config.in_cloud(path):
        raise ValueError
    return str(path)


def choose_folder(put):
    """Mac のフォルダ選択の画面を出す。取り消したときは変えない。"""
    if not choosing.acquire(blocking=False):
        return False
    try:
        folder = system.pick_folder()
    except subprocess.TimeoutExpired:
        return False
    finally:
        choosing.release()
    if not folder:
        return False
    put(folder)
    return True
