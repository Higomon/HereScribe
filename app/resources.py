"""いまの空きを調べる。GPU の分け方は OS に任せ、CPU とメモリだけを見る。"""

import system
from system import free_cores, free_memory

GB = 10**9


def split(pieces, shared=False):
    """声の判定を同時に何本進めるかと、1 本に使うコアの数。

    1 本に渡すコアは、増やすほど効きが悪くなる（8 で頭打ち）。長い録音では、本数を先に増やす。
    shared は、文字起こしと同時に進めるとき。
    """
    cores = int(free_cores()) - 1
    memory = free_memory() - (32 if shared else 4) * GB
    count = max(1, min(pieces, cores, int(memory / (4 * GB))))
    return count, max(1, min(8, max(4, cores // 3), cores // count))


def overlap(corrected):
    """文字起こし（主に GPU）と話者の判定（CPU）を、同時に進めてよいか。"""
    need = 12 * GB + (20 * GB if corrected and not system.WINDOWS else 0)  # 両方の最大と、校正の AI（Windows では GPU の側）
    return free_cores() >= 4 and free_memory() >= need
