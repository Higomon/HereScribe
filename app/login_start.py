"""ログインしたときの自動起動。画面は開かず、裏で始める。

登録そのものが設定で、Mac では ~/Library/LaunchAgents、Windows ではスタートアップのフォルダに 1 つ置く。
Mac では、許可の画面に「HereScribe」と出るよう、アイコンと同じ道（make_launcher）で始め直す。
アイコンには引数を渡せないので、自動で始めたことは、すぐ消える印で伝える。
"""

import os
import plistlib
import time

import config
import make_launcher
import system

LABEL = "herescribe.login"
MARK = config.HOME / "login"
FRESH = 300  # 印が効く秒数。始められずに残った印で、あとから開いた画面を隠さない


def command():
    return config.APP.parent / system.STARTER


def arguments():
    """Mac の登録に書くコマンド。違う場所のものなら、登録なしとみなす。"""
    return ["/bin/bash", str(command()), "--login"]


def enabled():
    return system.starts_at_login(system.login_item(LABEL), arguments())


def change(on):
    item = system.login_item(LABEL)
    if not on:
        item.unlink(missing_ok=True)
    elif not system.starts_at_login(item, arguments()):
        system.allow_at_login(item)
        if system.WINDOWS:
            make_launcher.on_windows(
                config.HOME / "venv/Scripts/pythonw.exe",
                item,
                f'-X utf8 -IB "{config.APP / "server.py"}" --login',
                config.HOME,
            )
        else:
            make_launcher.make(command())
            item.parent.mkdir(parents=True, exist_ok=True)
            tmp = item.with_suffix(".tmp")
            tmp.write_bytes(plistlib.dumps(dict(
                Label=LABEL,
                ProgramArguments=arguments(),
                AssociatedBundleIdentifiers=["herescribe.launcher"],
                RunAtLoad=True,
            )))
            os.replace(tmp, item)


def begin():
    """ログインのときに呼ばれる。アイコンに任せたら True。"""
    config.HOME.mkdir(mode=system.PRIVATE, parents=True, exist_ok=True)
    MARK.touch()
    if system.WINDOWS:
        return False
    make_launcher.start(command())
    return True


def clear():
    MARK.unlink(missing_ok=True)


def quiet():
    """画面を開かずに始めるか。印は 1 回で消す。"""
    try:
        fresh = abs(time.time() - MARK.stat().st_mtime) < FRESH
    except OSError:
        return False
    clear()
    return fresh
