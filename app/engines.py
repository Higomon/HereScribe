"""認識器と時刻合わせの入口。中身は、動かす機械ごとに分かれている。"""

import system

if system.WINDOWS:
    from engines_windows import *  # noqa: F403
else:
    from engines_mac import *  # noqa: F403
