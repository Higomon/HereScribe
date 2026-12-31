"""区間の読みで絞った表記だけを見せ、返事でも同じ位置の聞き取りと照合する。"""

from collections import Counter, defaultdict
import re
import unicodedata

import terms

ENDING = re.compile(r"(?:さん|さま|様|氏|先生|君)?(?:から|まで|が|は|に|と|の|へ|を|も)?")


def _plain(text):
    """空白・句読点・中黒の有無を無視して照合し、元の表記の位置に戻せるようにする。"""
    letters, positions = [], []
    for match in re.finditer(r".[ﾞﾟ\u3099\u309a]*", text, re.S):
        for c in unicodedata.normalize("NFKC", match[0]).lower():
            if c.isalnum():
                letters.append(c)
                positions.append(match.span())
    return "".join(letters), positions


def _aligned(answer, source):
    """返事の各文字に対応する、候補上の範囲。隣で抜けた発話は含めない。"""
    # 最長の一致を先に取ると、似た人名が続くときに別の位置へ飛ぶ。
    # 編集距離を最小にし、同点なら同じ位置の音を対応させる。
    if answer == source:
        return [(i, i + 1) for i in range(len(answer))]
    previous = list(range(len(source) + 1))
    steps = []
    for i, a in enumerate(answer, 1):
        row, step = [i], bytearray([1])
        for j, b in enumerate(source, 1):
            both, left, up = previous[j-1] + (a != b), row[-1] + 1, previous[j] + 1
            best = min(both, left, up)
            row.append(best)
            step.append(0 if best == both else 1 if best == up else 2)
        previous = row
        steps.append(step)
    bounds, j = [], len(source)
    for step in reversed(steps):
        while step[j] == 2:
            j -= 1
        end = j
        j -= step[j] == 0
        bounds.append((j, end))
    return bounds[::-1]


def _original(text, positions, bounds, i, j):
    """照合は音で行うが、復元には候補の語を丸ごと使う。"""
    start, end = bounds[i][0], bounds[j - 1][1]
    if start >= end:
        return ""
    a, b = positions[start][0], positions[end - 1][1]
    return text[a:b]


def _restore(aligned, i, j):
    """候補から連続した語を選ぶ。すぐ隣の脱落も全員が同じなら一緒に戻す。"""
    votes, wider = [], []
    for raw, at, bounds in aligned:
        old = _original(raw, at, bounds, i, j)
        votes.append(old)
        # 返事の前後の音に対応した範囲の間。語の途中の位置は使わない。
        a = bounds[i-1][1] if i else 0
        b = bounds[j][0] if j < len(bounds) else len(at)
        if a < b and (not a or at[a-1] != at[a]) and (b == len(at) or at[b-1] != at[b]):
            wider.append(raw[at[a][0]:at[b-1][1]])
    if len(wider) == len(votes) >= 2 and len(set(wider)) == 1:
        return wider[0]
    return Counter(votes).most_common(1)[0][0]


LETTERS = dict(zip("ABCDEFGHIJKLMNOPQRSTUVWXYZ", (
    "エー ビー シー ディー イー エフ ジー エイチ アイ ジェー ケー エル エム "
    "エヌ オー ピー キュー アール エス ティー ユー ブイ ダブリュー エックス ワイ ゼット"
).split()))
SPELLED = re.compile("(?:" + "|".join(LETTERS.values()) + ")+")


def _allowance(sound, kind):
    # 人名は音の崩れを少なめに見る。2 音以下は偶然の一致が多い。
    n = len(sound)
    return max(1, n // 4) if kind == "人名" and n >= 3 else n // 3


class _Reading:
    """読みの編集距離を求める。区間の全開始位置を整数の各ビットで同時に調べる。"""

    def __init__(self, text):
        self.text = text
        self.mask = defaultdict(int)
        for i, letter in enumerate(text, 1):
            self.mask[letter] |= 1 << i

    def distance(self, sound, limit, *, anywhere=False):
        """limit 以内で合う部分の最小距離。返事の検査では対応範囲全体の一致を求める。"""
        n = len(self.text)
        if len(sound) > n + limit or (not anywhere and n > len(sound) + limit):
            return None
        if sound == self.text or (anywhere and sound in self.text):
            return 0
        if not limit:
            return None
        # ends[d] の i ビット目は、d 回以内の編集で位置 i まで合ったことを表す。
        ends = [-1 if anywhere else (2 << d) - 1 for d in range(limit + 1)]
        for letter in sound:
            mask = self.mask.get(letter, 0)
            previous = ends
            ends = [(previous[0] << 1) & mask]
            for d in range(1, limit + 1):
                same = (previous[d] << 1) & mask
                omit, change, extra = previous[d-1], previous[d-1] << 1, ends[d-1] << 1
                ends.append(same | omit | change | extra)
            if not any(ends):
                return None
        goal = (2 << n) - 1 if anywhere else 1 << n
        return next((d for d, positions in enumerate(ends) if positions & goal), None)


def _shortened(sound, old, cost):
    # 長さの差だけで全て説明できるなら、略称に音を足しただけ。
    # 語頭を聞き損ねた長い名前は、残りにも音の違いがあれば候補にする。
    return len(old) * 3 < len(sound) * 2 or (cost > 0 and abs(len(sound) - len(old)) == cost)


def _initials(term):
    return term.kind != "人名" and re.fullmatch(r"[A-Z]{3,}", term.text)


def _event(term):
    return term.kind in ("制度・事業名", "専門用語")


class Guide:
    """認識結果 1 件の間、資料の読みと利用者の表記を持つ。"""

    def __init__(self, material_terms, glossary, language):
        self.language = language
        if language == "ja":
            from sudachipy import dictionary

            self.tokenizer = dictionary.Dictionary().tokenizer()
        self.pairs = glossary["pairs"] if glossary else []
        self.user = defaultdict(set)
        for right in glossary["terms"] if glossary else ():
            self.user[self.reading(right)].add(right)
        self.wrong = {self.reading(w) for w, _ in self.pairs}
        self.words = {}
        self.counts = Counter()
        self.variants = defaultdict(set)
        for term in material_terms:
            key = _plain(term.text)[0]
            self.counts[key] += term.count
            self.variants[key].update(term.variants)
            if key and (key not in self.words or term.kind == "人名"):
                self.words[key] = term
        self.sounds = {k: self.reading(t.text) for k, t in self.words.items()}
        self.stems = {}
        if language == "ja":
            # 行事名等の共通する前半。後半が別の語に化けた場合の照合に使う。
            for key, term in self.words.items():
                if _event(term):
                    tokens = self.tokenizer.tokenize(term.text)
                    if len(tokens) > 1 and len(tokens[0].surface()) >= 2:
                        stem = self.reading(tokens[0].surface())
                        if len(stem) >= 3 and 2 * len(stem) >= len(self.sounds[key]):
                            self.stems[key] = stem
        # 長い正式名称を先に検査し、その一部を別の語として認めない。
        self.pattern = re.compile("|".join(map(re.escape, sorted(self.words, key=len, reverse=True))))

    def _sounds(self, text):
        """読みの各文字から、聞き取りの原文の位置を引けるようにする。"""
        if self.language == "en":
            return _plain(text)
        sounds, positions = [], []
        for token in self.tokenizer.tokenize(text):
            if not any(c.isalnum() for c in token.surface()):
                continue
            reading = token.reading_form() or token.surface()
            # 辞書にない略称は、既知の略称やカナで聞いた候補とも比べられるようにする。
            if re.fullmatch(r"[a-zA-Z]+", reading) and token.surface().isupper():
                reading = "".join(LETTERS[c] for c in reading.upper())
            sound = _plain(reading)[0]
            sounds.append(sound)
            a, b = token.begin(), token.end()
            positions.extend([(a, b)] * len(sound))
        return "".join(sounds), positions

    def reading(self, text):
        return self._sounds(text)[0]

    def _limit(self, key):
        sound, term = self.sounds[key], self.words[key]
        if self.language == "ja" and _initials(term):
            return len(sound) // 2
        return _allowance(sound, term.kind)

    def _split_ending(self, key, readings):
        stem = self.stems.get(key)
        if not stem:
            return False
        n = len(self.sounds[key])
        endings = set()
        for s in readings:
            at = s.find(stem)
            if at >= 0:
                endings.add(s[at + len(stem):at + n])
        return len(endings) >= 2

    def hint(self, cands):
        scores = {}
        heard = [_Reading(self.reading(s)) for s in dict.fromkeys(cands.values()) if s]
        for key, term in self.words.items():
            sound = self.sounds[key]
            if not sound or sound in self.user or sound in self.wrong:
                continue
            limit = self._limit(key)
            if len(heard) == 1:
                # 全文一致でも略称の一音違いは残す。共通の役職名だけでは行事を足さない。
                if term.kind == "人名":
                    limit = 0
                elif _event(term) and self.counts[key] < 2 and not _initials(term):
                    limit = min(limit, max(1, len(sound) // 4))
            for source in heard:
                cost = source.distance(sound, limit, anywhere=True)
                if cost is not None:
                    scores[key] = min(scores.get(key, limit), cost)
                    if not cost:
                        break
            if key not in scores and self._split_ending(key, (s.text for s in heard)):
                scores[key] = len(sound) - len(self.stems[key])
        # 短い語以外の部分にも、少なくとも半分を超す音の裏付けがあれば両方を提示。
        lines = [
            self.words[key].text for key, cost in scores.items()
            if not any(short in key and scores[short] < cost
                       and 2 * (cost - scores[short]) >= len(self.sounds[key]) - len(self.sounds[short])
                       for short in scores)
        ]
        if not lines:
            return ""
        if self.language == "en":
            return (
                "[Spellings in meeting materials]\n" + ", ".join(lines)
                + "\nUse only for matching speech. Prefer the user's terms. Never expand abbreviations "
                "or substitute a different person or organization.\n\n"
            )
        return (
            "【会議資料の表記】" + "、".join(lines)
            + "\n聞き取りが割れたり不自然な箇所は、音の近い上記の表記に直してください。"
            "利用者辞書を優先し、別人への変更や略称の補足は禁止です。\n\n"
        )

    def check(self, text, cands):
        """見せなかった語も検査する。一致しない所だけを聞き取りに戻す。"""
        plain, positions = _plain(text)
        if not self.words or not self.pattern.search(plain):
            return text, []
        # 返事は資料の語の前後で切る。語の位置を読みの列の中で追うため。
        edges = {}
        if self.language == "ja":
            for token in self.tokenizer.tokenize(text):
                for at in range(token.begin(), token.end()):
                    edges[at] = (token.begin(), token.end())
        answer, spans, prev = "", [], 0
        for match in self.pattern.finditer(plain):
            start, end = positions[match.start()][0], positions[match.end()-1][1]
            if self.language == "en" and (text[start-1:start].isalnum() or text[end:end+1].isalnum()):
                continue
            # 資料の見出しが送り仮名の前で終わっても、返事では語の途中を切らない。
            if edges:
                start, end = edges[start][0], edges[end-1][1]
            if start < prev:
                continue
            sound = self.reading(text[start:end])
            if not sound:
                continue
            answer += self.reading(text[prev:start])
            spans.append((start, end, len(answer), len(answer) + len(sound), match[0]))
            answer += sound
            prev = end
        answer += self.reading(text[prev:])
        aligned = []
        for raw in cands.values():
            if raw:
                source, at = self._sounds(raw)
                aligned.append((raw, at, _aligned(answer, source)))
        out, changes, prev = "", [], 0
        restoring = None
        for index, (start, end, i, j, key) in enumerate(spans):
            before = [_original(raw, at, bounds, i, j) for raw, at, bounds in aligned]
            word = self.words[key]
            actual = text[start:end]
            chosen, heard = self._choose(actual, key, before)
            if chosen is None:
                # 隣接する復元箇所は一緒に投票する。別々の認識器の文字を継ぎはぎしない。
                if restoring is not None and prev == start:
                    i, offset = restoring
                    out = out[:offset]
                restoring = (i, len(out) + start - prev)
                chosen = _restore(aligned, i, j)
            else:
                restoring = None
            out += text[prev:start]
            prev = end
            if not chosen:
                # 人名ごと挿入したときに「さんが」などを取り残さない。
                # 直後の敬称や助詞も全候補にない場合だけ、一緒に外す。
                limit = spans[index+1][0] if index+1 < len(spans) else len(text)
                suffix = ENDING.match(text, end, limit)
                stop = j + len(self.reading(suffix[0]))
                if all(a == b for _, _, bounds in aligned for a, b in bounds[j:stop]):
                    prev = suffix.end()
                if not out or out.endswith(("、", "。")):
                    prev += len(text[prev:]) - len(text[prev:].lstrip("、, "))
            if heard:
                changes.append(dict(at=len(out), end=len(out) + len(chosen), before=heard,
                                    term=word.text, kind=word.kind))
            out += chosen
        return out + text[prev:], changes

    def _choose(self, actual, key, before):
        word, sound = self.words[key], self.sounds[key]
        # 誤→正の左辺が AI の書き換えで消えた場合も、最後の辞書置換に渡す。
        for old in before:
            if terms.apply_pairs(old, self.pairs, self.language)[1]:
                return old, None
        if actual in before or actual in self.user.get(sound, ()):
            return actual, None
        heard = {old: self.reading(old) for old in before if old}
        limit = self._limit(key)
        split = self._split_ending(key, heard.values())
        # 一致は区間単位でなく、今の語の位置だけで見る。別の文での食い違いは使わない。
        if len({_plain(old)[0] for old in heard}) == 1:
            old = next(iter(heard))
            if word.kind == "人名":
                limit = 0
                if before.count(old) >= 2 and re.search(r"[一-龠]", old):
                    return old, None
            elif word.kind in ("組織名", "施設名") and not _initials(word):
                # 「機構」など末尾まで名前の形で揃う場合と、普通の語への誤変換を分ける。
                if old[-1] == actual[-1] or re.search(r"[A-Za-zァ-ヶー]$", old):
                    limit = 0
            elif old in self.variants[key] or (_plain(old)[0] in self.words and old != actual):
                return old, None
        matches = []
        for old, reading in heard.items():
            if _initials(word) and (re.fullmatch("[a-zA-Z]+", old)
                                   or (reading != sound and SPELLED.fullmatch(reading))):
                continue  # 別の英字略称を置換・補完しない
            cost = _Reading(reading).distance(sound, limit)
            if cost is not None and not _shortened(sound, reading, cost):
                matches.append((cost, old))
            elif (_event(word) and self.counts[key] >= 2 and cost == 1
                  and len(old) == len(actual) and _plain(old)[0] not in self.words):
                # 同じ字数で一音違いなら、頻出する行事名等の表記を優先する。
                matches.append((cost, old))
            elif (split and reading.startswith(self.stems[key])
                  and len(sound) * 3 <= len(reading) * 4 <= len(sound) * 5
                  and not (cost is not None and _shortened(sound, reading, cost))):
                matches.append((limit + 1, old))
        if matches:
            _, old = min(matches, key=lambda pair: pair[0])
            preferred = self.user.get(sound)
            if preferred:
                return next(iter(preferred)) if len(preferred) == 1 else old, None
            return actual, old
        return None, None
