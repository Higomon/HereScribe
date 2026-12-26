"""自動削除の期限と、容量で消す音声の判定。"""


def audio_end(j, policy):
    """音声を消す時刻。消さないときは None。"""
    days = policy["audio"]
    return max(j["created"], j.get("restored", 0)) + days * 86400 if days else None


def note_end(j, policy):
    """ノートを消す時刻。文字起こしができていないものは、音声と同じ。"""
    if not j.get("finished"):
        return audio_end(j, policy)
    days = policy["result"]
    return max(j["finished"], j.get("restored", 0)) + days * 86400 if days else None


def passed(end, now):
    return end is not None and now >= end


def audio_due(j, policy, now):
    return j.get("finished") and not j.get("audioDeleted") and passed(audio_end(j, policy), now)


def excess(rows, policy, busy):
    """容量の決まりで消す音声。処理中や、まだ文字起こしできていないものは消さない。"""
    limit, percent = policy["limit"], policy["percent"]
    if not limit:
        return []
    total, line, out = sum(size for _, size in rows), limit * 10**9 * percent / 100, []
    for j, size in rows:
        if total <= line:
            break
        if j.get("finished") and not busy(j):
            out.append(j)
            total -= size
    return out


def preview(notes, audio_sizes, policy, now, busy):
    """期限で消える分を除いてから、容量を試算する。"""
    gone, dated = dict(notes=0, audio=0), set()
    for j in notes:
        if busy(j):
            continue
        if passed(note_end(j, policy), now):
            gone["notes"] += 1
            dated.add(j["id"])
        elif audio_due(j, policy, now):
            gone["audio"] += 1
            dated.add(j["id"])
    rows = [r for r in audio_sizes() if r[0]["id"] not in dated] if policy["limit"] else []
    gone["audio"] += len(excess(rows, policy, busy))
    return gone
