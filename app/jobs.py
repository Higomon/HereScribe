"""受け付けた録音の保管と処理の順番。処理は 1 件ずつ、別プロセスの worker.py で行う。"""

import contextlib
import errno
import hashlib
import json
import os
from pathlib import Path
import re
import secrets
import shutil
import statistics
import subprocess
import sys
import threading
import time
import unicodedata

import audio_files
import audio_place
import waiting_place
import config
from gate import Gate
from job_store import JobStore
import formats
from material_store import Materials, validate as validate_material
import note_archive
import note_store
import ollama
from receiving import Receiving
import redo
import reports
import retention
import system
import titles
from audio_files import FORMATS, VIDEO_FORMATS, expected_sound, is_video  # VIDEO_FORMATS は taking.py も使う
from system import terminate

PACED = 300  # この秒数より短い録音は、準備の時間が目立つので、速さの実績に使わない
FREE_FLOOR = config.values["min_free_gb"] * 10**9
BUSY = ("queued", "running", "stopping", "restarting")
KEY = re.compile("[a-f0-9]{32}")
extraction_slots = threading.BoundedSemaphore(2)
store = JobStore(config.DATA)
lock, directory, update = store.lock, store.directory, store.update
receiving = Receiving(lock)
gate = Gate(lock)
keeper = retention.Keeper(config.HOME / "keep.json", retention.Policy(config.values["audio_days"], config.values["result_days"]))
cleanup = set()
CLEAR = "clear2.m4a"  # 「声を強調」した音。listening.py が作る
NO_SOUND = "録音が見つかりません。保存先をつないで、もう一度お試しください。"
active = None
began = {}  # 処理を始めたときの system.uptime()。眠っていた時間を、処理時間に数えない
shutdown = threading.Event()


def clean_work(j):
    folder = directory(j)
    if (folder / "work").exists():
        shutil.rmtree(folder / "work")
    for name in ("progress", "progress.tmp"):
        (folder / name).unlink(missing_ok=True)


def tidy(j):
    try:
        clean_work(j)
        cleanup.discard(j["id"])
    except OSError:  # 結果は確定済み。後片付けだけをやり直す。
        cleanup.add(j["id"])


def output_name(j):
    return dict(speech="result", voices="voices", redo="redo").get(j["kind"]) or j["report"]["kind"]


def has_output(j):
    """今回の処理で作られた結果があるか。作り直す前の文書を成功と取り違えない。"""
    return fresh(j, output_name(j))


def output_path(j, name):
    folder = directory(j)
    staged = folder / "work/sorted" / name
    return staged if reports.multiple(name) and staged.is_file() else folder / name


def fresh(j, name):
    try:
        return output_path(j, name).stat().st_mtime >= j["started"]
    except OSError:
        return False


def publish_playback(folder):
    # 記録を先に書き、元の WAV はその後で消す。途中で止まっても、どちらかは必ず残る。
    work = folder / "work"
    try:
        fingerprint = (work / "playback.id").read_text()
        if not re.fullmatch(r"sha256-4m-v1:[0-9a-f]{64}", fingerprint):
            return {}
        audio = work / "playback.mp3"
        size = audio.stat().st_size
        system.swap(audio, folder / "playback.mp3")
        return dict(extractedFingerprint=fingerprint, playbackBytes=size)
    except OSError:
        return {}


def remove_unused_audio(j):
    unused = "source" if j.get("playbackBytes") else "playback.mp3"
    with contextlib.suppress(OSError):
        (directory(j) / unused).unlink(missing_ok=True)


def undo_sort(folder):
    """版を確定する前に止まったら、前の組に戻す。"""
    prior = folder / "work/prior"
    if not prior.is_dir():
        return
    for name in reports.sorted_names():
        if (prior / name).exists():
            system.swap(prior / name, folder / name)
        elif (prior / (name + ".absent")).exists():
            (folder / name).unlink(missing_ok=True)
    shutil.rmtree(prior)


def complete(j):
    folder = directory(j)
    staged = folder / "work/sorted"
    if j["kind"] != "minutes" or not (staged / reports.SPLIT).is_file():
        return finish(j)
    with publish_sort(folder):
        finish(j)


@contextlib.contextmanager
def publish_sort(folder):
    """仕分けの一覧・各タブと記録をまとめて入れ替える。"""
    staged = folder / "work/sorted"
    undo_sort(folder)
    prior = folder / "work/prior"
    prior.mkdir(mode=system.PRIVATE)
    try:
        for name in reports.sorted_names(lambda k: (staged / k).is_file()):
            path = folder / name
            if path.exists():
                system.swap(path, prior / name)
            else:
                (prior / (name + ".absent")).touch()
            if (staged / name).exists():
                tmp = folder / "work/out"
                shutil.copyfile(staged / name, tmp)
                system.swap(tmp, path)
        yield
    except BaseException:
        undo_sort(folder)
        raise


def rebuild_split(j, note):
    """手直し後、既存の仕分けだけを印から作り直す。"""
    folder = directory(j)
    records = dict(j["records"])
    prior = records[reports.SPLIT]
    files = reports.split_files(note["parts"], language=language(j))
    for kind in reports.PARTS:
        records.pop(kind, None)
    finished = time.time()
    staged = folder / "work/sorted"
    staged.mkdir(mode=system.PRIVATE, parents=True)
    try:
        for kind, text in files.items():
            (staged / kind).write_text(text)
            records[kind] = dict(prior, name=reports.title(kind), version=note["version"], finished=finished)
        with publish_sort(folder):
            update(j, records=records)
    finally:
        tidy(j)


def finish(j):
    folder = directory(j)
    finished = output_path(j, output_name(j)).stat().st_mtime
    (folder / "terms").unlink(missing_ok=True)
    if j["kind"] == "redo":  # 本文はまだ変わっていないので、完了の時刻もそのまま
        (folder / "redo-in").unlink(missing_ok=True)
        return update(j, state="done", error=None)
    changes = {}
    records = dict(j.get("records", {}))
    if j["kind"] == "speech":
        changes["transcribed"] = finished
        if j["id"] in began:
            changes["took"] = system.uptime() - began[j["id"]]
        with contextlib.suppress(OSError, ValueError):
            quality = json.loads((folder / "quality").read_text())
            if isinstance(quality, list):  # 以前の版
                model, missed, total = quality
                quality = dict(model=model, missed=missed, total=total)
            changes["quality"] = quality
        if Path(j["name"]).suffix.lower() == ".wav":
            changes.update(publish_playback(folder))
        if j.get("titled") and (folder / "title").is_file():
            rename(j, (folder / "title").read_text(encoding="utf-8"))
    elif j["kind"] == "voices":
        changes["version"] = note_store.relabel(folder, json.loads((folder / "voices").read_text()), j.get("started"))
    else:
        opt = j["report"]
        wanted = asked = j.get("requested", j.get("order", finished))  # 頼まれた時刻。保存先を決める前に頼まれた文書は、書き出さない
        kinds = [opt["kind"]]
        if (reports.multiple(opt["kind"]) or opt.get("source")) and (opt["kind"] == reports.SPLIT or fresh(j, reports.SPLIT)):
            kinds = [*dict.fromkeys([reports.SPLIT, *kinds])]
            if opt["kind"] != reports.SPLIT:  # まとめを作るための仕分け。前に仕分けを頼まれていれば、その時刻を継ぐ
                before = records.get(reports.SPLIT, {})
                asked = before.get("asked", before.get("finished"))
            for kind in reports.PARTS:
                records.pop(kind, None)
            kinds += [kind for kind in reports.PARTS if (folder / kind).is_file()]
        for kind in kinds:
            records[kind] = dict(
                name=opt.get("name", reports.title(kind)) if kind == opt["kind"] else reports.title(kind),
                model=opt["model"],
                source=opt.get("source") if kind == opt["kind"] else None,  # 片方の発言だけから作ったか
                version=j.get("minutesVersion", "0"),
                finished=finished,
                asked=wanted if kind == opt["kind"] else asked,  # None は、頼まれていない
            )
        excluded = folder / "work/excluded"
        if excluded.is_file():
            records[opt["kind"]]["excluded"] = int(excluded.read_text())
    before = dict(j)
    if "playbackBytes" in changes and j.get("audioAt"):  # 元の WAV は、MP3 に替わったので消す
        changes.update(audioAt=None, audioSeen=None, audioDisk=None)
    update(
        j,
        state="done",
        finished=finished,
        records=records,
        error=None,
        **changes,
    )
    if j["kind"] == "voices":
        with contextlib.suppress(OSError):
            (folder / "voices").unlink(missing_ok=True)
    if "playbackBytes" in changes:
        remove_unused_audio(j)
        audio_place.discard(before)


def init():
    """前回の終わり方にかかわらず、保存済みの仕事を読み直す。"""
    if config.values["data_dir"] and not store.root.parent.is_dir():
        raise config.ConfigError(f"data_dir のフォルダがありません: {store.root.parent}")
    config.check_private(store.root)
    store.root.mkdir(mode=system.PRIVATE, parents=True, exist_ok=True)
    store.root.chmod(0o700)
    keeper.load()
    audio_place.load()
    for folder in store.root.iterdir():
        if not KEY.fullmatch(folder.name) or folder.is_symlink():
            continue
        try:
            j = json.loads((folder / "meta.json").read_text())
            if j["id"] != folder.name:
                raise ValueError
        except FileNotFoundError:
            shutil.rmtree(folder)
            continue
        except (OSError, ValueError, KeyError, TypeError):
            print("読めない記録をとばしました:", folder, file=sys.stderr)
            continue
        store.add(j)
        Materials(folder).cleanup()
        (folder / "sound.part").unlink(missing_ok=True)
        if j.get("imported") and j.get("audioDeleted"):
            # 受信の確定前に止まった分。以前の版が残した音声も含む。
            for name in ("source", "playback.mp3", CLEAR):
                (folder / name).unlink(missing_ok=True)
        if Path(j["name"]).suffix.lower() == ".wav":
            remove_unused_audio(j)
        if j["state"] in ("running", "stopping", "restarting"):
            undo_sort(folder)
            if j["state"] == "running" and has_output(j):
                complete(j)
            else:
                update(j, state="stopped" if j["state"] == "stopping" else "queued")
        if j["state"] in ("done", "stopped", "failed", "queued") or j["id"] in cleanup:
            tidy(j)
        if j["state"] in ("ready", "uploading"):
            (folder / "incoming").unlink(missing_ok=True)
            (folder / "extract.mp3").unlink(missing_ok=True)
            update(j, state="deleting", extracting=False)


def exclude_from_backup():
    """保存期限を過ぎた録音が、バックアップの側に残らないようにする。数秒かかることがある。"""
    system.exclude_from_backup(store.root)


def failure(j, code):
    """利用者に見せる失敗の理由。"""
    with contextlib.suppress(OSError):
        text = (directory(j) / "error").read_text().strip()
        if text:
            return text[:500]
    # caffeinate を挟むので、強制終了は負の値・128 以上・0 のどれでも届きうる。
    if code <= 0 or code >= 128:
        return "処理が途中で止められました。メモリの空きを確かめて再試行してください。"
    return f"処理に失敗しました。詳しい記録は保存先の log-{j['kind']} にあります。"


def time_budget(j):
    return max(6 * 3600, 4 * (j.get("duration") or 0))


def poll_job(slot):
    if not slot:
        return None
    j, proc = slot
    over = j["state"] == "running" and system.uptime() - began.setdefault(j["id"], system.uptime()) > time_budget(j)
    if j["state"] != "running" or over:
        terminate(proc)
    code = proc.poll()
    if code is None:
        return slot
    state = j["state"]
    if state == "running":
        if over:
            update(j, state="failed", error="処理時間の上限を超えました。録音を分けてお試しください。")
        elif code == 0 and has_output(j):
            complete(j)
        else:
            update(j, state="failed", error=failure(j, code))
    elif state != "deleting":
        update(j, state="queued" if state == "restarting" else "stopped")
    began.pop(j["id"], None)
    tidy(j)
    return None


def has_audio(j):
    return not j.get("audioDeleted") and not retention.passed(keeper.policy.audio_end(j), time.time()) and not audio_place.lost(j)


def audio_sizes(notes=None):
    """文字起こしが済んだノートの音声と、その大きさ。古い順。外れたディスクの分は数えない。

    notes を渡したときは、元の音声だけ。渡さなければ、一緒に消える「声を強調」した音も足す。
    """
    rows = []
    for j in sorted(store.all() if notes is None else notes, key=lambda j: j["created"]):
        if j.get("audioDeleted") or audio_place.lost(j):
            continue
        with contextlib.suppress(OSError):
            size, clear = os.stat(audio_place.find(j, directory(j))).st_size, directory(j) / CLEAR
            rows.append((j, size + (clear.stat().st_size if notes is None and clear.is_file() else 0)))
    return rows


def drop_audio(j):
    with contextlib.suppress(OSError):
        (directory(j) / CLEAR).unlink(missing_ok=True)  # 先に消す。再生中で消せなければ、元の音声も残して次に試す
        (directory(j) / "source").unlink(missing_ok=True)
        (directory(j) / "playback.mp3").unlink(missing_ok=True)
        audio_place.discard(j)
        update(j, audioDeleted=True, audioAt=None)


def sounds():
    """画面で選んで消せる音声。新しい順。文字起こし前と処理中のものは出さない。"""
    with lock:
        return [
            dict(id=j["id"], name=j["name"], created=j["created"], bytes=size)
            for j, size in reversed(audio_sizes())
            if j.get("finished") and not busy(j) and has_audio(j)
        ]


def delete_sounds(ids):
    """選んだノートの音声だけを消す。文字起こしと文書は残す。戻り値は、消せた番号。"""
    if not isinstance(ids, list) or not all(isinstance(i, str) for i in ids):
        raise ValueError
    done = []
    with lock:
        for key in dict.fromkeys(ids):
            j = store.get(key)
            if not j or not j.get("finished") or busy(j) or j.get("audioDeleted"):
                continue
            drop_audio(j)
            if j.get("audioDeleted"):
                done.append(key)
    return done


def trim(now):
    if keeper.time_to_trim(now):
        for j in keeper.policy.excess([r for r in audio_sizes(store.all()) if audio_place.sure(r[0])], busy, now):
            drop_audio(j)


def transcribed(j):
    """文字起こしができた時刻。finished は、文書を作るたびに進むので使わない。

    進むと、保存先を決める前からある録音の全文が、あとで文書を 1 つ作っただけで書き出される。
    """
    return j.get("transcribed") or (j["finished"] if j["kind"] == "speech" else j["created"])


def name_of(kind, record):
    """文書の名前。0.1.24 までは、ついでにできた仕分けにも、頼まれた文書の名前を付けていた。"""
    return reports.title(kind) if kind == reports.SPLIT or kind in reports.PARTS else record["name"]


def source_of(j, kind, name=None):
    """この文書を、業務の分だけから作ったか。作り直すときも同じにして、私用の発言を混ぜない。"""
    record = j.get("records", {}).get(kind)
    if not record:  # まだできていない。前に頼まれて止めたものや、これから自動で作るものに合わせる
        for wanted in (j.get("sources", {}).get(kind), j.get("report"), *j.get("plan", [])):
            if wanted and wanted.get("kind") == kind:
                return reports.planned_source(wanted)
        # 書式を消して作り直すと、同じ名前でも種類の番号が変わる
        rows = (*j.get("sources", {}).values(), *j.get("records", {}).values())
        return "business" if name and any(r.get("name") == name and r.get("source") == "business" for r in rows) else None
    if "source" not in record:  # 0.1.24 まで。自動で取り込んで仕分けた録音は、ほかの文書を業務の分だけから作っていた
        own = kind == reports.SPLIT or kind in reports.PARTS or reports.needs_split(kind)
        return "business" if ("plan" in j or j.get("imported")) and reports.SPLIT in j["records"] and not own else None
    return record["source"]


def report_mark(record):
    """文書の版。作り直すと / の前が、手で直すと後ろが変わる。"""
    return f"{record['finished']}/{record.get('edited') or 0}"


def outdated(j, kind, record):
    """作ったあとで、本文か、もとにした仕分けが変わったか。"""
    if record["version"] != j.get("version", "0"):
        return True
    split = j["records"].get(reports.SPLIT)
    return bool(split and (reports.needs_split(kind) or source_of(j, kind)) and split["finished"] > record["finished"])


def waiting_redo(j):
    """まだ選んでいない、再文字起こしの案があるか。使い終えて、片付けだけ失敗したものは数えない。"""
    try:
        return (directory(j) / "redo").stat().st_mtime_ns != j.get("redoUsed")
    except OSError:
        return False


def catch_up(j):
    """本文を書いたあと、記録に失敗していたら、記録を本文に合わせる。"""
    if has_text(j) and not busy(j):
        version = note_store.read(directory(j))["version"]
        if version != j.get("version", "0"):
            update(j, version=version)


def state_mark(j):
    """ノートの中身の印。消すと決めたあとで、本文や文書が増えたり変わったりしたことに気づくため。"""
    files = []
    for name in ("changes", "redo", "materials"):  # 手直しと、再文字起こしの案。記録より先に書かれるので、ファイルそのものも見る
        with contextlib.suppress(OSError):
            now = (directory(j) / name).stat()
            files.append([name, now.st_mtime_ns, now.st_size])
    seen = [j.get("version"), j.get("transcribed"), j.get("name"), j.get("records"), has_text(j), has_audio(j), j.get("order"), files]
    return hashlib.sha256(json.dumps(seen, sort_keys=True).encode()).hexdigest()[:16]


def set_keep(audio, result, trial=False, limit=None, percent=None, agreed=None):
    """自動削除の決まりを変える。戻り値は、変えるとすぐに消えるノートと音声の数。trial なら数えるだけ。

    agreed は、利用者に見せて了解を得た、前の戻り値。mark には、消えるものと決まりが入る。どれかが変わっていれば、変えずに None を返す。
    """
    with lock:
        now = keeper.policy
        policy = retention.Policy(audio, result, now.limit if limit is None else limit, now.percent if percent is None else percent)
        ids = policy.preview(store.living(), lambda: audio_sizes(store.living()), time.time(), busy)
        mark = json.dumps([{k: sorted([i, state_mark(store.get(i)) if k == "notes" else ""] for i in v) for k, v in ids.items()}, now.view(), policy.view()], sort_keys=True)
        gone = dict({k: len(v) for k, v in ids.items()}, mark=hashlib.sha256(mark.encode()).hexdigest()[:16])
        if agreed is not None and agreed != gone:
            return None
        if not trial:
            keeper.save(policy)
    return gone


def used():
    """録音と文書が使っている大きさ。"""
    total = 0
    for folder, _, files in os.walk(store.root):
        for name in files:
            with contextlib.suppress(OSError):
                total += os.lstat(os.path.join(folder, name)).st_size
    return total + audio_place.used(store.all())


def expire(j, now):
    if busy(j):
        return
    if keeper.policy.audio_due(j, now):
        drop_audio(j)
    abandoned = j["state"] == "ready" and now - j.get("receivedMaterial", j["created"]) > 600
    if abandoned or retention.passed(keeper.policy.note_end(j), now):
        update(j, state="deleting")


def remove(j):
    if receiving.cancel(j["id"]):
        return  # 受け取りが止まったら、次の見回りで消す
    if not (active and active[0] is j):
        with contextlib.suppress(OSError):
            audio_place.discard(j)
            j.pop("audioAt", None)
            if directory(j).exists():
                shutil.rmtree(directory(j))
            if store.root.is_dir() and not directory(j).exists():
                store.forget(j)


def tick():
    global active
    now = time.time()
    with lock:
        for key in list(cleanup):
            if key in store.items:
                tidy(store.items[key])
            else:
                cleanup.discard(key)
        for j in store.all():
            expire(j, now)
            if j["state"] == "deleting":
                remove(j)
        trim(now)
        active = poll_job(active)
        if active or shutdown.is_set() or not store.root.is_dir():
            return
        # 旧版で移した音声は、中身を確かめてから始める。その間は、次の録音を先に進める。
        queue = [j for j in store.all() if j["state"] == "queued" and (j["kind"] == "minutes" or audio_place.lost(j) or audio_place.sure(j))]
        if queue:
            active = start_job(min(queue, key=lambda j: j["order"]), now)


def start_job(j, now):
    folder = directory(j)
    if not folder.is_dir():
        return None
    if j["kind"] != "minutes" and audio_place.lost(j):  # 待っている間に外されたか、置き換わった
        update(j, state="failed", error=NO_SOUND)
        return None
    if j["kind"] != "minutes" and not audio_place.sure(j):  # 選んだあとに読めなくなった。次の回に見直す
        return None
    clean_work(j)
    cleanup.discard(j["id"])
    if j["kind"] == "minutes":
        update(j, minutesVersion=j.get("version", "0"))
    update(j, state="running", started=now, error=None)
    began[j["id"]] = system.uptime()
    env = {k: v for k, v in os.environ.items() if not k.lower().endswith("_proxy")}
    env.update(
        HF_HUB_OFFLINE="1",
        TRANSFORMERS_OFFLINE="1",
        HF_HUB_DISABLE_TELEMETRY="1",
        HERESCRIBE_HOME=str(config.HOME),
        HERESCRIBE_AUDIO=str(audio_place.find(j, folder)),
    )
    worker = Path(__file__).with_name("worker.py")
    try:
        with (folder / f"log-{j['kind']}").open("wb") as log:
            # 処理のあいだは Mac を眠らせない。
            proc = system.popen_awake(
                [*system.PYTHON, str(worker), j["kind"]],
                cwd=folder,
                env=env,
                stdin=subprocess.DEVNULL,
                stdout=log,
                stderr=log,
            )
        return j, proc
    except OSError:
        update(j, state="failed", error="処理を開始できませんでした。")
        return None


def scheduler():
    while not shutdown.is_set():
        try:
            tick()
        except (OSError, subprocess.SubprocessError) as exc:
            print("保存先を確認してください:", exc, file=sys.stderr, flush=True)
            shutdown.wait(5)
        shutdown.wait(0.35)


def stop_all():
    shutdown.set()
    with lock:
        if active:
            terminate(active[1])


def counts():
    return dict(
        running=int(active is not None),
        waiting=sum(j["state"] == "queued" for j in store.all()),
    )


def has_text(j):
    return (directory(j) / "result").is_file() and (
        j["state"] == "done"
        or j["kind"] in ("minutes", "redo")
        # 話者を分け直している間は、本文を直せないように閉じておく。
        or (j["kind"] == "voices" and j["state"] in ("failed", "stopped"))
    )


def info(j):
    folder = directory(j)
    keys = ("id", "name", "size", "created", "state", "kind", "started", "duration")
    view = {k: j.get(k) for k in keys}
    for k in (
        "version",
        "transcribed",
        "recorded",
        "guess",
        "original",
        "parts",
        "extracting",
        "videoError",
        "error",
        "quality",
        "imported",
        "playbackBytes",
        "extractedFingerprint",
        "audioFingerprint",
    ):
        if j.get(k):
            view[k] = j[k]
    view["expires"] = keeper.policy.note_end(j)
    view["hasAudio"] = has_audio(j)
    if not j.get("audioDeleted") and audio_place.lost(j):
        view["audioLost"] = audio_place.lost(j)  # 移した音声が見当たらない
    if view["hasAudio"] and keeper.policy.audio:
        view["audioExpires"] = keeper.policy.audio_end(j)
    view["language"] = language(j)
    if busy(j) and j["kind"] == "speech":
        view["asked"] = [j.get("maxSpeakers"), bool(j.get("corrector"))]  # 同じ頼み直しかを見分ける（mcp.py）
    view["hasText"] = has_text(j)
    view["mark"] = state_mark(j)
    if not busy(j) and (j["kind"] != "redo" or j["state"] == "done") and waiting_redo(j):
        view["redo"] = True  # まだ選んでいない、やり直しの案がある
    if j["kind"] == "minutes":
        view["reportKind"] = output_name(j)
        view["reportTitle"] = j["report"].get("name", reports.title(output_name(j)))
    if j.get("plan") and j["state"] != "stopped" and (j["kind"] != "speech" or j["state"] != "failed"):
        view["documentsLeft"] = len(j["plan"])  # 自動で作る文書の残り。文字起こしが済んでも、まだ続きがある
    elif j.get("plan"):
        view["documentsPaused"] = len(j["plan"])  # 止めたあと、次に文書を作ると続きから作る
    # 業務の発言だけから作る文書。止めて、まだできていないものも含む
    kinds = {*j.get("records", {}), *j.get("sources", {}), *(p["kind"] for p in j.get("plan", []))}
    coming = {p["kind"]: formats.find(p["kind"], language(j)) or {} for p in j.get("plan", []) if reports.CUSTOM.fullmatch(p["kind"])}
    names = {**coming, **j.get("records", {}), **j.get("sources", {})}
    view["businessOnly"] = {  # 種類 → 自分で付けた名前
        k: names.get(k, {}).get("name") if reports.CUSTOM.fullmatch(k) else None
        for k in sorted(kinds)
        if source_of(j, k) == "business" and not reports.needs_split(k)
    }
    view["outputs"] = {}
    for kind, record in j.get("records", {}).items():
        if (folder / kind).is_file():
            view["outputs"][kind] = dict(
                name=name_of(kind, record),
                model=record["model"],
                stale=outdated(j, kind, record),
                **({"excluded": record["excluded"]} if "excluded" in record else {}),
                finished=record["finished"],
                edited=record.get("edited"),
                mark=report_mark(record),
                asked=record.get("asked", record["finished"]),
                source=source_of(j, kind),
            )
    if j["state"] == "running":
        with contextlib.suppress(ValueError, OSError):
            view["stage"], view["percent"], view["eta"] = json.loads(
                (folder / "progress").read_text()
            )
    if j["kind"] == "speech" and j["state"] in ("queued", "running") and not view.get("eta") and (rate := pace(j)):
        view["expected"] = rate * j["duration"]
        if j["state"] == "running" and j.get("started"):  # 進みから計算できるまでは、これまでの速さから
            view["eta"] = j["started"] + view["expected"]
    if j["state"] == "queued":
        view["ahead"] = sum(
            k["state"] == "running" or (k["state"] == "queued" and k["order"] < j["order"])
            for k in store.all()
        )
    return view


def pace(j):
    """録音 1 秒あたりの処理時間。この PC で、校正の有無と言語が同じだった、最近の実績の中央。なければ None。"""
    if not j.get("duration"):
        return None
    used = lambda k: k["quality"].get("model") if k.get("quality") else k.get("corrector")  # 校正できずに終わることもある
    wanted, rows = (language(j), j.get("corrector")), []
    for k in store.living():
        took = k.get("took")
        if not took and k["kind"] == "speech" and k["state"] == "done" and k.get("started"):  # 前の版で文字起こししたもの
            took = k["finished"] - k["started"]
        if took and took > 0 and (k.get("duration") or 0) >= PACED and (language(k), used(k)) == wanted:
            rows.append((k.get("transcribed") or k["created"], took / k["duration"]))
    return statistics.median(rate for _, rate in sorted(rows)[-5:]) if rows else None


def same_recording(path, size):
    """中身が同じ録音のノート。なければ None。大きさが合うものがあるときだけ、中身を読む。"""
    with lock:
        rows = [j for j in store.living() if not j.get("videoError")]
        rows = [
            j
            for j in rows
            # 動画から取り出した音声は、大きさを控えていない。
            if size in (j["size"], j.get("playbackBytes")) or j.get("extractedFingerprint") and not j.get("playbackBytes")
        ]
        known = {j.get(k): j for j in rows for k in ("extractedFingerprint", "audioFingerprint") if j.get(k)}
    return known.get(audio_files.fingerprint(path, shutdown)) if known else None


def language(j):
    """録音の言語。選べるようになる前の記録は日本語。"""
    return j.get("language", "ja")


def operate(j, op, options=None, resort=True):
    """画面からの操作。戻り値は HTTP の状態コード。resort は、今ある仕分けを作り直してよいか（minutes だけ）。"""
    if gate.closed or not store.holds(j):
        return 409
    state = j["state"]
    if op == "delete":
        if options and options.get("mark") != state_mark(j):
            return 409  # 消すと決めたあとで変わった
        update(j, state="deleting")
    elif j.get("videoError"):
        return 409
    elif op == "minutes" and (
        state == "done" or (j["kind"] != "speech" and state in ("failed", "stopped"))
    ):
        report = reports.settings({**options, "source": options.get("source") or source_of(j, options.get("kind"), options.get("name"))})
        update(
            j,
            kind="minutes",
            report=report,
            sources={**j.get("sources", {}), report["kind"]: dict(kind=report["kind"], source=report.get("source"), name=report.get("name"))},
            # 同じ文書を、あとから自動で作り直して上書きしない
            **(dict(plan=[p for p in j["plan"] if p["kind"] != report["kind"]]) if j.get("plan") else {}),
            state="queued",
            order=time.time(),
            requested=time.time(),  # order は、やり直すと変わる
            started=None,
            error=None,
            minutesVersion=j.get("version", "0"),
            resort=resort,
        )
    elif op == "voices" and has_audio(j) and not j.get("imported") and (
        state == "done" or (j["kind"] != "speech" and state in ("failed", "stopped"))
    ):
        update(
            j,
            kind="voices",
            voices=options,
            state="queued",
            order=time.time(),
            started=None,
            error=None,
        )
    elif op == "redo" and not receiving.has(j["id"]) and has_audio(j) and not j.get("imported") and (
        state == "done" or (j["kind"] != "speech" and state in ("failed", "stopped"))
    ):
        folder = directory(j)
        if info(j).get("redo"):  # まだ選んでいない案を、消さない
            return 409
        ask = redo.request(folder, options["ask"])
        if ask is None:
            return 409
        (folder / "redo").unlink(missing_ok=True)
        (folder / "redo-in").write_text(json.dumps(ask, ensure_ascii=False))
        (folder / "terms").write_bytes(options["terms"])
        update(j, kind="redo", redoModel=options["model"], redoTerms=len(options["terms"].splitlines()), state="queued", order=time.time(), started=None, error=None)
    elif op == "stop" and state in ("queued", "running"):
        update(j, state="stopping" if state == "running" else "stopped")
    elif op == "restart" and not receiving.has(j["id"]) and state in ("running", "failed", "stopped"):
        update(
            j,
            state="restarting" if state == "running" else "queued",
            order=time.time(),
            started=None,
            error=None,
        )
    else:
        return 409
    return 202


def available():
    """新しく受け取れる大きさ。受信中の分は先に差し引く。"""
    with lock:
        reserved = sum(j["size"] for j in store.all() if j["state"] in ("ready", "uploading"))
        free = shutil.disk_usage(store.root).free if store.root.is_dir() else 0
        return max(0, free - reserved - receiving.reserved - FREE_FLOOR)


def reserve(size):
    return receiving.reserve(size, available)


def glossary(rows):
    if not isinstance(rows, list) or len(rows) > 150:
        raise ValueError
    lines = []
    for row in rows:
        if not isinstance(row, list) or len(row) != 2:
            raise ValueError
        for word in row:
            if (
                not isinstance(word, str)
                or len(word) > 40
                or re.search(r"[#→⇒\x00-\x1f]|->|=>", word)
            ):
                raise ValueError
        wrong, right = map(str.strip, row)
        if not right or wrong == right:
            raise ValueError
        lines.append((wrong + " → " if wrong else "") + right)
    data = "\n".join(lines).encode()
    if len(data) > 65536:
        raise ValueError
    return data


def validate_name(name):
    if (
        not isinstance(name, str)
        or len(name) > 255
        or Path(name).suffix.lower()[1:] not in FORMATS
        or re.search(r"[/\\\x00-\x1f]", name)
    ):
        raise ValueError


def busy(j):
    return j["state"] in (*BUSY, "uploading", "deleting") or receiving.has(j.get("id"))


def rename(j, title):
    """ノートの名前を変える。拡張子は残す。移した音声のファイル名は、audio_place.py が後からそろえる。"""
    if not isinstance(title, str):
        raise ValueError
    title = unicodedata.normalize("NFC", title).strip().replace("/", "／").replace("\\", "＼")
    old = Path(j["name"])
    if not title or title.startswith("."):
        raise ValueError
    name = title + old.suffix
    validate_name(name)
    update(j, name=name, titled=False, original=j.get("original", j["name"]), **(dict(audioNamed=j.get("audioNamed", old.stem)) if j.get("audioAt") else {}))


def keep_sound(job, folder, stream, length, tell=lambda n: None):
    """ノートの音声をしまう。ノートの記録と中身が合うものだけ。戻り値は、ノートに書き足すこと。"""
    expected = expected_sound(job)
    if not expected or length <= 0:
        raise ValueError
    wav = Path(job["name"]).suffix.lower() == ".wav" and job.get("extractedFingerprint")
    part = folder / "sound.part"
    try:
        with part.open("wb") as f:
            audio_files.copy_sound(stream, f, length, expected, tell)
        system.swap(part, folder / ("playback.mp3" if wav else "source"))
    finally:
        part.unlink(missing_ok=True)
    return dict(audioDeleted=False, playbackBytes=length if wav else None)


def can_change_materials(j):
    return (not gate.closed and store.holds(j) and not busy(j)
            and (j["state"] == "ready" or has_text(j)))


def add_material(j, name, stream, length):
    """資料を 1 件ずつ、録音より先に受け取る。済んだノートでは次の再文字起こしから使う。"""
    validate_material(name)
    if length <= 0:
        return 400, {}
    with reserve(length) as enough:
        with lock:
            if not can_change_materials(j):
                return 409, {}
            if not enough:
                return 507, {}
            space = available()  # 原本と録音の予約を除いた、取り出した文字に使える分
            files = Materials(directory(j))
            part = files.stage()
            stop = receiving.begin(j["id"])
        try:
            if not files.receive(part, name, stream, length, stop, space):
                return 410, {}
            row = files.view(part)
            with lock:
                if not store.holds(j) or stop.is_set():
                    return 410, {}
                if j["state"] == "ready":
                    update(j, receivedMaterial=time.time())
                part.rename(part.with_suffix(""))
                return (422 if row["state"] == "failed" else 201), row
        except ValueError:
            return 400, {}
        except OSError as exc:
            if exc.errno == errno.ENOSPC:
                return 507, {}
            raise
        finally:
            shutil.rmtree(part, ignore_errors=True)
            receiving.end(j["id"])


def remove_material(j, key):
    with lock:
        if not can_change_materials(j):
            return 409
        files = Materials(directory(j))
        path = files.find(key)
        if not path:
            return 404
        return 200 if files.remove(path) else 409


def attach(j, stream, length):
    """音声付きノートを 1 件だけ取り込むとき、あとから届く音声。戻り値は HTTP の状態コード。"""
    if length <= 0:
        return 400
    with reserve(length) as enough:
        with lock:
            if (gate.closed or not j.get("imported") or not j.get("audioDeleted")
                    or j["state"] != "done" or receiving.has(j["id"])):
                return 409
            if not enough:
                return 507
            receiving.begin(j["id"])
        folder = directory(j)
        try:
            changes = keep_sound(j, folder, stream, length)
            with lock:
                try:
                    if j["state"] == "deleting":
                        return 410
                    update(j, restored=time.time(), **changes)
                finally:
                    if j.get("audioDeleted"):
                        audio_place.at_home(changes, folder).unlink(missing_ok=True)
            return 200
        finally:
            receiving.end(j["id"])


def import_note(data, facts=None, sound=None, audio_size=0):
    """書き出したノートを戻す。facts は、元のノートの id や日時。sound は、フォルダに音声をしまう関数。"""
    validate_name(data["name"])
    size = data["size"]
    if size is not None and (type(size) is not int or not 0 < size <= 10**12):
        raise ValueError
    now = time.time()
    job = dict(
        id=secrets.token_hex(16),
        name=data["name"],
        size=size,
        created=now,
        finished=now,
        state="done",
        kind="speech",
        audioDeleted=True,
        imported=True,
        language=data["language"],
        audioFingerprint=data["audioFingerprint"],
        extractedFingerprint=data.get("extractedFingerprint"),
    )
    if "quality" in data:
        job["quality"] = data["quality"]
    job.update(facts or {})
    # 資料の小さなファイルにも、ディスク上ではブロックごとに空きが要る。
    overhead = len(data.get("materials", [])) * 4 * 4096
    with reserve(audio_size + 2 * note_archive.LIMIT + overhead) as enough:
        if not enough:
            return 507, {}
        folder = directory(job)
        folder.mkdir(mode=system.PRIVATE)
        try:
            if sound:  # 大きいので、ほかの処理を止めずに写す
                job.update(sound(job, folder))
            version, records = note_archive.restore(folder, data)
            with lock:
                exported = {k: r["finished"] for k, r in records.items()}
                sources = {k: dict(kind=k, source="business", name=name) for k, name in data["businessOnly"].items()}
                for kind in {reports.SPLIT, *reports.PARTS} & set(records):  # この環境では、まだ仕分けを頼まれていない
                    records[kind]["asked"] = None
                update(job, version=version, records=records, exported=exported, sources=sources)
                store.add(job)
        except BaseException:
            shutil.rmtree(folder, ignore_errors=True)
            raise
        return 201, info(job)


def register(name, size, terms=None, *, max_speakers=8, corrector=None, language="ja", title=False, recorded=None, guess=False):
    """title は、機械が付けた名前なら題名を付け直すか。recorded は録音の日時、guess はそれが推定か。"""
    if language not in ("ja", "en"):
        raise ValueError
    if type(max_speakers) is not int or not 1 <= max_speakers <= 8:
        raise ValueError
    if corrector is not None and (
        not isinstance(corrector, str) or not ollama.NAME.fullmatch(corrector)
    ):
        raise ValueError
    validate_name(name)
    name = unicodedata.normalize("NFC", name)  # Mac のファイル名は、濁点を別の文字で持つことがある
    if type(size) is not int or size <= 0:
        raise ValueError
    raw = glossary(terms if terms is not None else [])
    if gate.closed:
        return 409, {}
    if size > available():
        return 507, {}
    now = time.time()
    j = dict(
        id=secrets.token_hex(16),
        name=name,
        size=size,
        maxSpeakers=max_speakers,
        corrector=corrector,
        language=language,
        created=now,
        kind="speech",
        state="ready",
        recorded=recorded or titles.recorded(name),
        guess=guess,
        titled=title and titles.mechanical(Path(name).stem),
    )
    directory(j).mkdir(mode=system.PRIVATE)
    try:
        if raw:
            (directory(j) / "terms").write_bytes(raw)
        update(j)
    except OSError:
        shutil.rmtree(directory(j), ignore_errors=True)
        raise
    store.add(j)
    return 201, {"id": j["id"]}


def line_up(j, sound, inside, stop, **facts):
    """受け取った音声を置き場所に置き、順番待ちにする。inside は、この Mac の保存先に置くか。戻り値は、続けられたか。"""
    with contextlib.nullcontext() if inside else waiting_place.offer(sound, stop) as place:
        with lock:
            if j["state"] != "uploading" or stop.is_set():
                return False
            update(j, **facts)
            if not waiting_place.put(j, place, sound, sys.modules[__name__]) and sound.name != "source":
                system.swap(sound, directory(j) / "source")
            update(j, state="queued", order=time.time(), extracting=False)
            return True


def extract_video(j, stop, inside=False):
    """最初の音声だけを取り出し、受け取った動画は消す。"""
    folder = directory(j)
    incoming, audio = folder / "incoming", folder / "extract.mp3"
    error = "動画から音声を取り出せませんでした。音声が入っているか確認してください。"
    try:
        with extraction_slots:
            if stop.is_set() or shutdown.is_set():
                return
            seconds = audio_files.duration(incoming)
            with subprocess.Popen(
                audio_files.mp3_command(incoming, audio, check_length=True),
                **system.APART,
                stdin=subprocess.DEVNULL,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
            ) as proc:
                deadline = time.monotonic() + audio_files.ENCODE_TIMEOUT
                while proc.poll() is None:
                    if stop.wait(0.2) or shutdown.is_set() or time.monotonic() >= deadline:
                        terminate(proc)
                        return
                if proc.returncode or audio.stat().st_size < 512:
                    return
        incoming.unlink()
        seconds = seconds or audio_files.duration(audio)
        fingerprint = audio_files.fingerprint(audio, stop)
        line_up(j, audio, inside, stop, duration=seconds, extractedFingerprint=fingerprint)
    except audio_files.TooLong:
        error = audio_files.TOO_LONG
    except (OSError, ValueError, subprocess.SubprocessError):
        pass
    finally:
        with lock:
            receiving.end(j["id"])
            try:
                incoming.unlink(missing_ok=True)
                audio.unlink(missing_ok=True)
                if j["state"] == "uploading":
                    (folder / "source").unlink(missing_ok=True)
                    (folder / "terms").unlink(missing_ok=True)
                    update(
                        j,
                        state="failed",
                        extracting=False,
                        videoError=True,
                        audioDeleted=True,
                        error=error,
                    )
            except OSError:
                j.update(state="deleting", extracting=False)


def upload(j, stream, length, inside=False):
    """inside は、元の音声が見える所にあり、写しを文字起こし前の置き場所に出さなくてよいか。"""
    with lock:
        if gate.closed or not store.holds(j) or j["state"] != "ready" or receiving.has(j["id"]) or not 0 < length <= j["size"]:
            return 409
        update(j, state="uploading")
        stop = receiving.begin(j["id"])
    video = is_video(j["name"])
    target = directory(j) / ("incoming" if video else "source")
    extracting = False
    try:
        with target.open("xb") as f:
            try:
                fingerprint = audio_files.copy_sound(stream, f, length, stop=stop)
            except ValueError:
                return 400
            if fingerprint is None:
                return 410
        seconds = None
        if not video:
            try:
                seconds = audio_files.duration(target)
            except audio_files.TooLong:
                return 413
            except (OSError, ValueError, subprocess.SubprocessError):
                return 422
        identity = dict(size=length, audioFingerprint=fingerprint)
        if not video:
            return 200 if line_up(j, target, inside, stop, duration=seconds, **identity) else 410
        with lock:
            if j["state"] != "uploading":
                return 410
            update(j, extracting=True, **identity)
            threading.Thread(target=extract_video, args=(j, stop, inside), daemon=True).start()
            extracting = True
        return 200
    finally:
        if not extracting:
            with lock:
                receiving.end(j["id"])
                if j["state"] == "uploading":
                    update(j, state="deleting")
