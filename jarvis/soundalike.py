"""Do two bits of text sound alike? For the names speech-to-text gets wrong on this PC's
mic. From his command log (2026-11-17): "things school" / "thinks cool" for Think
School, "sidonani" / "sideman" for Sidemen, "andre ginge" / "agri-change" for Angry
Ginge, "Dalton Oliver" for Don Toliver, "see them" for Seedhe Maut. Spelling checks
(shared words, difflib) miss most of these. A sound code that drops the vowels and
merges the consonants these recognisers swap on his voice (t / d / th / dh, k / g,
p / b, m / n, s / z / sh, j / ch / a soft g, v / w) catches them.

Pure Python, no downloads, no state. Used by jarvis.corrections (learning the names he
means) and offered for Spotify's "is the top result what he asked for" check.
"""
from __future__ import annotations

import difflib
import re

_VOWELS = set("aeiouy")
# Letter pairs first, longest first ("sch" before "ch"): what they sound like.
_PAIRS = [("sch", "sk"), ("tch", "ch"), ("ph", "f"), ("gh", "g"), ("kh", "k"), ("bh", "b"),
          ("dh", "d"), ("th", "t"), ("sh", "s"), ("ck", "k"), ("qu", "kv"), ("wh", "v"),
          ("ch", "j"), ("x", "ks"), ("q", "k"), ("z", "s")]
# Consonants that sound alike to these recognisers: one letter for each group.
_GROUP = {"t": "T", "d": "T", "p": "P", "b": "P", "k": "K", "g": "K", "m": "N", "n": "N",
          "s": "S", "f": "F", "v": "V", "w": "V", "l": "L", "r": "R", "j": "J"}


def _word_code(word: str, first: bool) -> str:
    """The sound code of one word. first: a word that starts the phrase keeps a mark
    for a leading vowel ("Oliver" alone is A-L-V-R; inside "Don Toliver" it isn't)."""
    w = re.sub(r"[^a-z0-9]", "", word.lower())
    if not w:
        return ""
    if w.isdigit():
        return w
    for a, b in _PAIRS:
        w = w.replace(a, b)
    out = []
    for i, ch in enumerate(w):
        nxt = w[i + 1] if i + 1 < len(w) else ""
        if ch in _VOWELS:
            if i == 0 and first:
                out.append("A")
            continue
        if ch == "h":
            continue
        if ch == "c":
            out.append("S" if nxt in ("e", "i", "y") else "K")
            continue
        if ch == "g" and nxt in ("e", "i", "y") and i > 0:
            out.append("J")              # "ginge", "change": a soft g mid-word
            continue
        if ch.isdigit():
            out.append(ch)
            continue
        out.append(_GROUP.get(ch, ch.upper()))
    code = []
    for c in out:                        # "tt" / "nn" / "mn" -> one
        if not code or code[-1] != c:
            code.append(c)
    return "".join(code)


def words(text: str) -> list[str]:
    """The words of a text, lower case, apostrophes and hyphens dropped."""
    return re.findall(r"[a-z0-9]+", (text or "").lower().replace("'", "").replace("’", ""))


def code(text: str) -> str:
    """The sound code of a phrase: its words' codes run together, so "ThinkSchool" and
    "think school" are the same."""
    ws = words(text)
    parts = [_word_code(w, i == 0) for i, w in enumerate(ws)]
    joined = "".join(parts)
    out = []
    for c in joined:
        if not out or out[-1] != c:
            out.append(c)
    return "".join(out)


def _lev(a: str, b: str) -> int:
    if a == b:
        return 0
    if not a or not b:
        return max(len(a), len(b))
    prev = list(range(len(b) + 1))
    for i, ca in enumerate(a, 1):
        cur = [i]
        for j, cb in enumerate(b, 1):
            cur.append(min(prev[j] + 1, cur[j - 1] + 1, prev[j - 1] + (ca != cb)))
        prev = cur
    return prev[-1]


def score(a: str, b: str) -> float:
    """0..1: how alike two phrases sound. Mostly the sound code; short codes (3 letters
    or fewer, e.g. "Sidemen" = S-T-N, also "station") lean more on the spelling, since
    many unrelated words share a short code."""
    ca, cb = code(a), code(b)
    if not ca or not cb:
        return 0.0
    sound = 1.0 - _lev(ca, cb) / max(len(ca), len(cb))
    sa, sb = "".join(words(a)), "".join(words(b))
    spell = difflib.SequenceMatcher(None, sa, sb).ratio()
    w = 0.45 if min(len(ca), len(cb)) <= 3 else 0.65
    return w * sound + (1.0 - w) * spell


def best_window(text: str, name: str, extra: int = 1) -> tuple[str, float]:
    """The run of words in `text` that sounds most like `name`, and its score. Runs of
    the name's word count give or take `extra` (a split or joined word: "ThinkSchool",
    "see them" for "Seedhe Maut")."""
    tw = (text or "").split()
    clean = [re.sub(r"^[^\w']+|[^\w']+$", "", w) for w in tw]
    n = max(1, len(words(name)))
    best, best_s = "", 0.0
    for size in range(max(1, n - extra), n + extra + 1):
        for i in range(0, max(0, len(clean) - size) + 1):
            part = " ".join(w for w in clean[i:i + size] if w)
            if not part:
                continue
            s = score(part, name)
            if s > best_s:
                best, best_s = part, s
    return best, best_s


def same_spelling(a: str, b: str) -> bool:
    """The same words, ignoring case, spaces and punctuation ("ThinkSchool" = "Think
    School")."""
    return "".join(words(a)) == "".join(words(b))
