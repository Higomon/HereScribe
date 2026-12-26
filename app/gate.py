"""更新の切り替えと、書き込みの受付を同時にしないための門。"""

import contextlib
import time

LINGER = 4  # 続けて直した分の自動保存を待つ秒数


class Gate:
    def __init__(self, lock):
        self.lock = lock  # 一覧と同じもの
        self.writers = 0
        self.edit_until = 0.0
        self.closed = False  # 切り替えが始まったら、新しい書き込みを受けない

    @contextlib.contextmanager
    def writing(self, edit=False):
        with self.lock:
            accepted = not self.closed
            if accepted:
                self.writers += 1
        try:
            yield accepted
        finally:
            if accepted:
                with self.lock:
                    self.writers -= 1
                    if edit:
                        self.edit_until = time.monotonic() + LINGER

    def quiet(self):
        """書き込みが終わり、直している途中でもないか。"""
        return not self.writers and time.monotonic() >= self.edit_until

    def close(self, idle):
        """だれも使っていなければ閉じる。確かめてから閉じるまでに、ほかを割り込ませない。"""
        with self.lock:
            if idle():
                self.closed = True
            return self.closed

    def open(self):
        with self.lock:
            self.closed = False
