"""自動削除の決まり。期限と、容量で消す音声を判定する。消すのは jobs.py。"""

import contextlib
import json

import config
import system

TRIM = 20  # 容量を調べる間隔（秒）


def passed(end, now):
    return end is not None and now >= end


class Policy:
    """自動で消すまでの日数。0 は、利用者が消すまで残す。音声は受付から、文字起こしと文書は作成から数える。

    音声には、容量の上限（GB。0 はなし）も決められる。上限のうち percent まで使ったら、古い順に消す。
    """

    def __init__(self, audio, result, limit=0, percent=80):
        low, high = config.RANGES["audio_days"]
        if any(type(d) is not int or not low <= d <= high for d in (audio, result)):
            raise ValueError
        if type(limit) is not int or not 0 <= limit <= 10**6 or type(percent) is not int or not 10 <= percent <= 100:
            raise ValueError
        self.audio, self.result, self.limit, self.percent = audio, result, limit, percent

    def view(self):
        return dict(audio=self.audio, result=self.result, limit=self.limit, percent=self.percent)

    def audio_end(self, j):
        """音声を消す時刻。消さないときは None。"""
        return max(j["created"], j.get("restored", 0)) + self.audio * 86400 if self.audio else None

    def note_end(self, j):
        """ノートを消す時刻。文字起こしができていないものは、音声と同じ。"""
        if not j.get("finished"):
            return self.audio_end(j)
        return max(j["finished"], j.get("restored", 0)) + self.result * 86400 if self.result else None

    def audio_due(self, j, now):
        return j.get("finished") and not j.get("audioDeleted") and passed(self.audio_end(j), now)

    def due(self, j, now):
        """期限を過ぎた音声か。ノートごと消えるものも含む。"""
        return passed(self.note_end(j), now) or self.audio_due(j, now)

    def excess(self, rows, busy, now):
        """容量の決まりで消す音声。処理中や、まだ文字起こしできていないものは消さない。

        期限を過ぎた処理中のものは、終わりしだい消える。その分は数えず、代わりにほかの音声を消さない。
        """
        if not self.limit:
            return []
        rows = [(j, size) for j, size in rows if not (busy(j) and self.due(j, now))]
        total, line, out = sum(size for _, size in rows), self.limit * 10**9 * self.percent / 100, []
        for j, size in rows:
            if total <= line:
                break
            if j.get("finished") and not busy(j):
                out.append(j)
                total -= size
        return out

    def preview(self, notes, audio_sizes, now, busy):
        """この決まりにすると、すぐに消えるものの番号。処理中で、期限を過ぎているものも入れる（終わりしだい消える）。

        期限で消える分を除いてから、容量を試算する。
        """
        gone, dated = dict(notes=[], audio=[]), set()
        for j in notes:
            if passed(self.note_end(j), now):
                gone["notes"].append(j["id"])
                dated.add(j["id"])
            elif self.audio_due(j, now):
                gone["audio"].append(j["id"])
                dated.add(j["id"])
        rows = [r for r in audio_sizes() if r[0]["id"] not in dated] if self.limit else []
        gone["audio"] += [j["id"] for j in self.excess(rows, busy, now)]
        return gone


class Keeper:
    """いまの決まりと、その保存。"""

    def __init__(self, path, policy):
        self.path, self.policy = path, policy
        self.looked = 0.0  # 容量を最後に調べた時刻

    def save(self, policy):
        tmp = self.path.with_suffix(".tmp")
        tmp.write_text(json.dumps(policy.view()))
        system.swap(tmp, self.path)
        self.policy, self.looked = policy, 0.0  # すぐに調べる

    def load(self):
        with contextlib.suppress(OSError, ValueError, KeyError, TypeError):
            data = json.loads(self.path.read_text())
            self.policy = Policy(data["audio"], data["result"], data.get("limit", 0), data.get("percent", 80))

    def time_to_trim(self, now):
        if not self.policy.limit or now - self.looked <= TRIM:
            return False
        self.looked = now
        return True
