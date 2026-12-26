"""OS ごとに違う処理の入口。ほかのファイルは OS を見分けず、ここにある名前だけを使う。

中身は system_mac.py と system_windows.py にあり、同じ名前をそろえて持つ。
"""

import sys

WINDOWS = sys.platform == "win32"
if WINDOWS:
    from system_windows import *  # noqa: F403
else:
    from system_mac import *  # noqa: F403

# 自分の部品を別プロセスで動かすときの始まり。Windows でも、ファイルを UTF-8 で読み書きさせる。
PYTHON = [console(sys.executable), "-X", "utf8", "-IB"]
