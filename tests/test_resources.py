"""いまの空きに合わせた、コアの数と同時進行の判断。先に判定した声の受け渡し。"""

import json
from pathlib import Path
import subprocess
import tempfile
import unittest
from unittest.mock import patch

from . import support  # noqa: F401
import resources
import worker

GB = resources.GB


class Resources(unittest.TestCase):
    def room(self, cores, load, memory):
        return patch.multiple(
            resources,
            free_memory=lambda: memory * GB,
            free_cores=lambda: cores - load,
        )

    def test_split_uses_the_cores_of_each_mac(self):
        for cores, load, memory, pieces, shared, expected in (
            (28, 1, 240, 15, False, (15, 1)),  # M3 Ultra で 30 時間
            (28, 1, 240, 5, False, (5, 5)),
            (28, 1, 240, 1, False, (1, 8)),
            (18, 1, 50, 1, False, (1, 5)),
            (18, 1, 50, 15, True, (4, 4)),  # 文字起こしの分のメモリを残す
            (8, 1, 9, 15, False, (1, 4)),
            (8, 30, 9, 15, False, (1, 1)),  # 混んでいても、1 本は進める
        ):
            with self.room(cores, load, memory):
                self.assertEqual(resources.split(pieces, shared), expected, (cores, load, pieces))

    def test_overlap_needs_cores_and_memory(self):
        for cores, load, memory, corrected, expected in (
            (18, 1, 45, True, True),
            (18, 1, 30, True, support.system.WINDOWS),  # 校正の AI の分が足りない
            (18, 1, 13, False, True),
            (8, 6, 45, False, False),  # ほかの作業で混んでいる
            (8, 1, 10, False, False),  # 16 GB の Mac では、これまでどおり順に進める
        ):
            with self.room(cores, load, memory):
                self.assertEqual(resources.overlap(corrected), expected, (cores, load, memory))

    @unittest.skipIf(support.system.WINDOWS, "Mac だけ")
    def test_reads_this_mac(self):
        self.assertGreater(resources.free_memory(), 0)
        with patch.object(subprocess, "check_output", side_effect=OSError):
            self.assertEqual(resources.free_memory(), 0)


class Early(unittest.TestCase):
    @unittest.skipIf(support.system.WINDOWS, "Mac だけ")
    def test_early_voices_are_used_and_failure_is_harmless(self):
        """先の判定が失敗しても、あとで普通に判定する。"""
        with tempfile.TemporaryDirectory() as folder:
            with patch.object(worker, "SPEAKERS", ["/bin/sh", "-c", f"cat > {folder}/asked; exit 1"]):
                self.assertEqual(worker.detect_early(3).wait(), 1)
            self.assertEqual(json.loads(Path(folder, "asked").read_text()), 3)
