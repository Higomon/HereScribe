"""ノート内の資料。受信は非公開の作業フォルダで済ませ、最後にフォルダごと公開する。"""

from dataclasses import asdict
import errno
import json
from pathlib import Path
import re
import secrets
import shutil
import subprocess
import sys
import threading
import unicodedata
import weakref

if __name__ == "__main__":
    sys.path.insert(0, str(Path(__file__).resolve().parent))

import config
import materials
import system

KEY = re.compile("[a-f0-9]{32}")
ERRORS = {
    materials.ENCRYPTED: "encrypted",
    materials.MISMATCH: "mismatch",
    materials.LARGE: "large",
    "暗号化されているか、古い形式の資料です。": "encrypted",
}
READ_ERRORS = ("broken", "encrypted", "mismatch", "large", "empty", "timeout")
TEXT_OMITTED = "textOmitted"


def validate(name):
    if (not isinstance(name, str) or not 1 <= len(name) <= 255
            or re.search(r'[/\\:*?"<>|]', name) or name.startswith(".")
            or any(unicodedata.category(c).startswith("C") for c in name)
            or Path(name).suffix.lower() not in (*materials.MAIN, ".pdf")):
        raise ValueError


def load(path):
    return json.loads(path.read_text(encoding="utf-8"))


def write(path, value):
    tmp = path.with_suffix(".tmp")
    try:
        tmp.write_text(json.dumps(value, ensure_ascii=False, separators=(",", ":")), encoding="utf-8")
        system.swap(tmp, path)
    finally:
        tmp.unlink(missing_ok=True)


def read_source(path, available):
    """子プロセス。PDF の警告・例外には資料の断片が入るので、出力を残さない。"""
    try:
        doc = materials.read(path)
    except materials.MaterialError as exc:
        return ERRORS.get(exc.reason, "broken")
    for section in doc.sections:
        section.text = section.text.replace("\x00", "")
    raw = json.dumps([asdict(s) for s in doc.sections], ensure_ascii=False, separators=(",", ":")).encode()
    if len(raw) > available:
        return "space"
    pending = path.parent / "text.tmp"
    pending.write_bytes(raw)
    system.swap(pending, path.parent / "text.json")
    if doc.blank_pages and not (path.parent / "info.json").exists():
        write(path.parent / "blank.json", doc.blank_pages)
    return None if materials._body(doc) else "empty"


def parse(path, stop, available):
    with subprocess.Popen([*system.PYTHON, str(Path(__file__).resolve()), path.name, str(available)],
                          cwd=path.parent, stdin=subprocess.DEVNULL,
                          stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, **system.APART) as proc:
        for _ in range(600):
            if stop.is_set():
                break
            try:
                code = proc.wait(timeout=0.2)
                if code == 0:
                    return None
                if code == 9:
                    raise OSError(errno.ENOSPC, "space")
                return READ_ERRORS[code - 10] if 10 <= code < 10 + len(READ_ERRORS) else "broken"
            except subprocess.TimeoutExpired:
                pass
        proc.kill()
        return "timeout"


class Materials:
    """受付の変更は jobs.lock の中。処理中の文字・用語の書き込みは worker だけ。"""

    # 複数のノートが同時に届いても展開用のメモリを使い切らない。
    readers = threading.BoundedSemaphore(2)
    # 原本を返している間にフォルダを改名すると、Windows では途中で削除が止まる。
    # 開く操作と取り外しは jobs.lock 内。返事を送り終えるまでロックを持ち続けない。
    downloads = weakref.WeakSet()

    def __init__(self, folder):
        self.root = folder / "materials"

    def entries(self):
        if not self.root.is_dir() or self.root.is_symlink():
            return []
        paths = [p for p in self.root.iterdir() if KEY.fullmatch(p.name) and not p.is_symlink() and p.is_dir()]

        def received(path):
            try:
                return (path / "info.json").stat().st_mtime_ns
            except OSError:
                return 0

        return sorted(paths, key=received)

    def cleanup(self):
        if not self.root.is_dir() or self.root.is_symlink():
            return
        for p in self.root.iterdir():
            if p.is_symlink():
                continue
            if p.suffix == ".part" and KEY.fullmatch(p.stem) and p.is_dir():
                shutil.rmtree(p)
            elif KEY.fullmatch(p.name):
                (p / "terms.tmp").unlink(missing_ok=True)
                (p / "text.tmp").unlink(missing_ok=True)

    def stage(self):
        if self.root.is_symlink():
            raise ValueError
        self.root.mkdir(mode=system.PRIVATE, exist_ok=True)
        part = self.root / (secrets.token_hex(16) + ".part")
        part.mkdir(mode=system.PRIVATE)
        return part

    def receive(self, part, name, stream, size, stop, available):
        source = part / ("source" + Path(name).suffix.lower())
        left = size
        with source.open("xb") as out:
            while left:
                if stop.is_set():
                    return False
                block = stream.read(min(left, 262144))
                if not block:
                    raise ValueError
                out.write(block)
                left -= len(block)
        with self.readers:
            if stop.is_set():
                return False
            reason = parse(source, stop, available)
        if stop.is_set():
            return False
        if reason and reason != "empty":
            (part / "text.json").unlink(missing_ok=True)
        blank = load(part / "blank.json") if (part / "blank.json").is_file() else []
        (part / "blank.json").unlink(missing_ok=True)
        (part / "blank.tmp").unlink(missing_ok=True)
        write(part / "info.json", dict(name=name, size=size, blankPages=blank, error=reason))
        return True

    def find(self, key):
        if not KEY.fullmatch(key) or self.root.is_symlink():
            raise ValueError
        path = self.root / key
        return path if not path.is_symlink() and path.is_dir() else None

    def open_original(self, source):
        stream = source.open("rb")
        self.downloads.add(stream)
        return stream

    def remove(self, path):
        if any(not stream.closed and Path(stream.name).parent == path for stream in self.downloads):
            return False
        part = path.with_suffix(".part")
        path.rename(part)
        shutil.rmtree(part)
        return True

    @staticmethod
    def source(path, info=None):
        info = info or load(path / "info.json")
        if info["error"] not in (None, "empty"):
            return None
        validate(info["name"])
        file = path / ("source" + Path(info["name"]).suffix.lower())
        if not file.is_symlink() and file.is_file() and file.stat().st_size == info["size"]:
            magic = b"%PDF-" if file.suffix == ".pdf" else b"PK\x03\x04"
            with file.open("rb") as stream:
                if stream.read(len(magic)) == magic:
                    return file

    @staticmethod
    def cache(path):
        file = path / "terms.json"
        return load(file) if file.is_file() else dict(terms=None, issue=None)

    def view(self, path, detail=False):
        info, cache = load(path / "info.json"), self.cache(path)
        issue = info["error"] or cache["issue"]
        if issue in ("partial", TEXT_OMITTED) or not issue and info["blankPages"] and cache["terms"]:
            state, issue = "partial", issue or "blankPages"
        elif issue:
            state = "failed"
        else:
            state = "pending" if cache["terms"] is None else "used"
        row = dict(id=path.stem, name=info["name"], size=info["size"], blankPages=info["blankPages"],
                   state=state, reason=issue, original=self.source(path, info) is not None,
                   count=len(cache["terms"] or []))
        if detail:
            row.update(sections=load(path / "text.json") if (path / "text.json").is_file() else [],
                       terms=cache["terms"] or [])
        return row

    def archive(self, limit, encode):
        """配列の中身に使えるバイト数。後の資料も名前と省略の印を残せるよう、先に場所を取る。"""
        rows, reserved = [], []
        for path in self.entries():
            info = load(path / "info.json")
            # 読み取れなかった資料は元から文字がないので、元の理由を残す。
            issue = info["error"] if info["error"] not in (None, "empty") else TEXT_OMITTED
            row = dict(name=info["name"], size=info["size"], issue=issue,
                       sections=[], terms=[], partial=issue == TEXT_OMITTED)
            size = len(encode(row))
            cost = size + bool(rows)  # 2 件目以降は区切りのコンマも数える
            if cost <= limit:
                limit -= cost
                rows.append(row)
                reserved.append((path, info["error"], size))

        for i, (path, error, size) in enumerate(reserved):
            room = limit + size
            text, terms = path / "text.json", path / "terms.json"
            # 入る見込みのない大きなファイルはメモリにも読み込まない。
            if terms.is_file() and terms.stat().st_size > room:
                continue
            cache = self.cache(path)
            row = dict(rows[i], terms=cache["terms"] or [])
            if text.is_file() and text.stat().st_size <= room:
                full = dict(row, sections=load(text), issue=error or cache["issue"], partial=cache.get("partial", False))
                used = len(encode(full))
                if used <= room:
                    rows[i] = full
                    limit = room - used
                    continue
            used = len(encode(row))
            if used <= room:
                rows[i] = row
                limit = room - used
        return rows

    def restore(self, rows):
        for row in rows:
            part = self.stage()
            issue = row["issue"]
            doc = materials.Document(row["name"], [materials.Section(**s) for s in row["sections"]])
            write(part / "info.json", dict(name=doc.name, size=row["size"], blankPages=doc.blank_pages,
                                           error=issue if issue in READ_ERRORS else None))
            if doc.sections:
                write(part / "text.json", row["sections"])
            if issue not in READ_ERRORS and (row["terms"] or issue):
                write(part / "terms.json", dict(terms=row["terms"], issue=issue, partial=row["partial"]))
            part.rename(part.with_suffix(""))

    def unused(self):
        for path in self.entries():
            try:
                cache = self.cache(path)
                if cache["terms"]:
                    write(path / "terms.json", dict(cache, issue="correction"))
            except (OSError, ValueError, KeyError):
                pass

    def _sections(self, path):
        text = path / "text.json"
        if text.is_symlink() or (path / "info.json").is_symlink():
            return []
        info = load(path / "info.json")
        if info["error"]:
            return []
        if not text.exists():
            # 通常は添付時に抽出済み。文字を省いた復元資料には原本もない。
            source = self.source(path, info)
            if not source or (path / "text.tmp").is_symlink():
                return []
            available = shutil.disk_usage(path).free - config.values["min_free_gb"] * 10**9
            with self.readers:
                if parse(source, threading.Event(), available):
                    return []
        return load(text)

    def pages(self):
        """文書作成用。用語の有無にかかわらず、読めたページ・シートを添付順に返す。"""
        pages = []
        try:
            paths = self.entries()
        except OSError:
            return pages
        for path in paths:
            try:
                for section in self._sections(path):
                    if not isinstance(section, dict):
                        continue
                    value, title = section.get("text"), section.get("title")
                    if isinstance(value, str) and value.strip():
                        page = title + "\n" + value if isinstance(title, str) and title else value
                        # 壊れたページだけを除き、AI への送信時に符号化エラーを起こさない。
                        if not re.search(r"[\ud800-\udfff]", page):
                            pages.append(page)
            except Exception:
                # 資料名や内容が含まれうる読み取りエラーはここで止め、次の資料を読む。
                continue
        return pages

    def prepare(self, model, progress):
        words = []
        paths = self.entries()
        for n, path in enumerate(paths):
            progress(n, len(paths))
            try:
                info = load(path / "info.json")
                if info["error"]:
                    continue
                cache = self.cache(path)
                if not model:
                    write(path / "terms.json", dict(cache, issue="noModel"))
                    continue
                if cache["terms"] is None:
                    sections = [materials.Section(**s) for s in load(path / "text.json")]
                    doc = materials.Document(info["name"], sections)
                    found = materials.extract(doc, model)
                    cache = dict(terms=[asdict(t) for t in found], partial=doc.partial)
                else:
                    found = [materials.Term(t["text"], t["kind"], t["count"], tuple(t["variants"]))
                             for t in cache["terms"]]
                issue = "partial" if cache["partial"] else None if found else "noTerms"
                if cache.get("issue", "new") != issue:
                    write(path / "terms.json", dict(cache, issue=issue))
                words.extend(found)
            except Exception:
                # 例外に資料の名前や内容が入っていても返さない。次回は再試行できる。
                try:
                    write(path / "terms.json", dict(terms=None, issue="extract"))
                except OSError:
                    pass
        return words


if __name__ == "__main__":
    try:
        error = read_source(Path(sys.argv[1]), int(sys.argv[2]))
    except OSError as exc:
        error = "space" if exc.errno == errno.ENOSPC else "broken"
    if error == "space":
        sys.exit(9)
    sys.exit(10 + READ_ERRORS.index(error) if error else 0)
