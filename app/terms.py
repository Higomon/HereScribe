"""用語辞書。1 行に「正しい表記」または「誤 → 正」。

辞書は音声認識には渡さず、校正の指示と、最後の置き換えだけに使う。
認識に渡すと、聞き取りにくい所で辞書の語を作り出すことがあったため。
"""

import re
import unicodedata

MAX_ENTRIES = 300
MAX_LEN = 40
SEP = re.compile(r"\s*(?:→|->|=>|⇒|\t)\s*")


def clean(text):
    text = unicodedata.normalize("NFKC", text).strip()
    return "".join(c for c in text if unicodedata.category(c)[0] != "C")


def lines(text):
    """用語のファイルを、画面（static/app.js の parseTerms）と同じ決まりで [誤, 正] の行にする。使えない行があれば ValueError。"""
    rows, wrongs = [], {}
    for n, line in enumerate(re.split(r"\r\n?|\n", text), 1):
        line = re.sub(r"(^|\s)#.*$", "", unicodedata.normalize("NFKC", line)).strip()
        if not line:
            continue
        parts = [p.strip() for p in re.split(r"→|->|=>|⇒|\t+", line)]
        if len(parts) > 2 or not all(parts):
            raise ValueError(f"line {n} is not in the form wrong → correct")
        wrong, right = parts if len(parts) == 2 else ("", parts[0])
        if wrong == right:
            continue
        if any(len(w) > MAX_LEN or any(unicodedata.category(c)[0] == "C" for c in w) for w in (wrong, right)):
            raise ValueError(f"line {n} is too long or has a character that cannot be used")
        if wrong and wrongs.setdefault(wrong, right) != right:
            raise ValueError(f"line {n} gives another spelling for the same misrecognition")
        if [wrong, right] not in rows:
            rows.append([wrong, right])
    if not rows:
        raise ValueError("it has no terms")
    return rows


def parse(raw):
    """{"terms": [...], "pairs": [(誤, 正), ...]}。上限を超えた分は捨て、先に書いた方を優先する。"""
    text = raw.decode("utf-8", "replace") if isinstance(raw, bytes) else raw or ""
    terms, pairs, wrongs = [], [], set()
    for line in text.lstrip("\ufeff").splitlines():
        if len(terms) + len(pairs) >= MAX_ENTRIES:
            break
        line = line.split(" #")[0]
        if line.strip().startswith("#"):
            continue
        parts = [clean(p) for p in SEP.split(line.strip(), maxsplit=1)]
        right = parts[-1]
        if not right or len(right) > MAX_LEN:
            continue
        if len(parts) == 2:
            wrong = parts[0]
            if not wrong or wrong == right or len(wrong) > MAX_LEN or wrong in wrongs:
                continue
            pairs.append((wrong, right))
            wrongs.add(wrong)
        if right not in terms:
            terms.append(right)
    return {"terms": terms, "pairs": pairs}


def apply_pairs(text, pairs, language="ja", changes=None):
    """長い語から 1 回だけ置き換える。A→B→C と連鎖しない。英語では、単語の途中を置き換えない。"""
    if not pairs or not text:
        return text, 0
    table = dict(pairs)
    words = "|".join(map(re.escape, sorted(table, key=len, reverse=True)))
    pattern = re.compile(rf"(?<!\w)(?:{words})(?!\w)" if language == "en" else words)
    if changes:
        # 最終本文に位置を合わせる。辞書で上書きされた資料の印は残さない。
        for match in reversed(list(pattern.finditer(text))):
            delta = len(table[match[0]]) - len(match[0])
            changes[:] = [c for c in changes if c["end"] <= match.start() or c["at"] >= match.end()]
            for change in changes:
                if change["at"] >= match.end():
                    change["at"] += delta
                    change["end"] += delta
    return pattern.subn(lambda m: table[m.group(0)], text)


def hint(glossary, language="ja"):
    if not glossary or not glossary["terms"]:
        return ""
    if language == "en":
        return (
            "[Terms in this recording (correct spellings registered by the user)]\n"
            + ", ".join(glossary["terms"])
            + "\nChange a word to one of these spellings only when the text has a misrecognition that sounds "
            "the same or nearly the same. Keep related but different words, abbreviations and partial names "
            "as they are. Do not add terms that are not in the audio.\n\n"
        )
    return (
        "【この録音の用語（利用者が登録した正しい表記）】\n"
        + "、".join(glossary["terms"])
        + "\n"
        "本文に、これらと読みが同じか近いのに字が違う誤変換・聞き間違いがあるときだけ、この表記に直してください。"
        "意味の近い別の語（例：印鑑と押印）や、略した言い方・一部だけの言い方は、そのまま残してください。"
        "語を付け足して登録語に合わせたり、音声に無い用語を足したりしてはいけません。\n\n"
    )
