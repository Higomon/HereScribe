"""受信の控え。いま受け取っているノートと、先に確保した容量。"""

import contextlib
import threading


class Receiving:
    def __init__(self, lock):
        self.lock = lock  # 一覧と同じもの
        self.stops = {}  # ノートの番号 → 中止の合図
        self.reserved = 0

    def begin(self, key):
        with self.lock:
            stop = self.stops[key] = threading.Event()
            return stop

    def end(self, key):
        with self.lock:
            self.stops.pop(key, None)

    def cancel(self, key):
        """受け取っている途中なら、中止を頼む。戻り値は、途中だったか。"""
        with self.lock:
            if key not in self.stops:
                return False
            self.stops[key].set()
            return True

    def has(self, key):
        return key in self.stops

    def busy(self):
        return bool(self.stops or self.reserved)

    @contextlib.contextmanager
    def reserve(self, size, available):
        """一覧からは分からないバックアップと追加の受信の分を確保する。"""
        with self.lock:
            enough = 0 < size <= available()
            if enough:
                self.reserved += size
        try:
            yield enough
        finally:
            if enough:
                with self.lock:
                    self.reserved -= size
