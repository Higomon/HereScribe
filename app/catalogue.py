"""校正と文書作成の AI（Ollama のモデル）の一覧。比較は evaluation/RESULTS.md。"""

import system

if system.WINDOWS:
    MEMORY_SHARE = 0.8  # GPU のメモリのうち、モデルに使ってよい割合
    # 入っていてメモリに収まるものを、上から順に使う。
    RECOMMENDED = ("gemma4:12b", "gemma4:31b", "gemma4:e4b")
    # 大きさの目安（GB）
    SIZES = {"gemma4:12b": 8, "gemma4:31b": 20.4, "gemma4:e4b": 6.6}
    # 導入のときに選ぶ順と、必要な GPU のメモリ（GB）。実測の使用量に、画面の表示の分を足したもの。
    INSTALL = (("gemma4:12b", 11.5), ("gemma4:e4b", 7.5))
    STANDARD = (
        ("gemma4:12b", "おすすめ。GPU 12 GB から。約 8 GB"),
        ("gemma4:31b", "約 2 倍遅い。GPU 24 GB から。約 20 GB"),
        ("gemma4:e4b", "誤りが増える。GPU 8 GB から。約 7 GB"),
    )
else:
    MEMORY_SHARE = 0.6
    RECOMMENDED = (
        "gemma4:31b-nvfp4",
        "qwen4:35b-a3b-nvfp4",
        "qwen3.8:27b-nvfp4",
        "muse-glimmer-1.5:30b-nvfp4",
        "gemma4:26b-nvfp4",
        "qwen3.6:35b-a3b-nvfp4",
        "gemma4:e4b-nvfp4",
    )
    SIZES = {
        "gemma4:31b-nvfp4": 20,
        "muse-glimmer-1.5:30b-nvfp4": 20,
        "qwen3.8:27b-nvfp4": 19,
        "qwen4:35b-a3b-nvfp4": 36,
        "gemma4:e4b-nvfp4": 10,
    }
    INSTALL = tuple((name, SIZES[name] / MEMORY_SHARE) for name in ("gemma4:31b-nvfp4", "gemma4:e4b-nvfp4"))
    STANDARD = (
        ("gemma4:31b-nvfp4", "おすすめ。約 20 GB"),
        ("muse-glimmer-1.5:30b-nvfp4", "同じくらい正確で、約 5 倍遅い。約 20 GB"),
        ("qwen3.8:27b-nvfp4", "会議では余分な文字が増えやすい。約 19 GB"),
        ("qwen4:35b-a3b-nvfp4", "速いが、誤りがやや多い。約 36 GB"),
        ("gemma4:e4b-nvfp4", "メモリの少ない Mac 向け。約 10 GB"),
    )


def choose(memory):
    """導入のときに入れるモデル。どれも収まらなければ None。"""
    return next((name for name, need in INSTALL if memory >= need * 10**9), None)
