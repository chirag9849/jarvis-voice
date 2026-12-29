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
import functools
import re
import unicodedata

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
    low = (text or "").lower().replace("'", "").replace("\u2019", "")
    if not low.isascii():                    # "caf\u00e9" = "cafe"
        low = unicodedata.normalize("NFKD", low).encode("ascii", "ignore").decode()
    return re.findall(r"[a-z0-9]+", low)


@functools.lru_cache(4096)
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
    """Edit distance, a whole column at a time in one number's bits (Myers 1999): the near lane
    compares every phrase he uses with his words (25 Dec 2026: 14 ms of a decision -> 2)."""
    if not a or not b:
        return max(len(a), len(b))
    at: dict[str, int] = {}
    for i, ch in enumerate(a):
        at[ch] = at.get(ch, 0) | 1 << i
    full = (1 << len(a)) - 1
    last = 1 << len(a) - 1
    up, down, dist = full, 0, len(a)
    for ch in b:
        eq = at.get(ch, 0)
        x = eq | down
        h = (((eq & up) + up) ^ up) | eq
        right, left = down | ~(h | up) & full, up & h
        dist += 1 if right & last else -1 if left & last else 0
        right = right << 1 | 1
        up, down = (left << 1 | ~(x | right)) & full, right & x & full
    return dist


@functools.lru_cache(4096)
def score(a: str, b: str, floor: float = 0.0) -> float:
    """0..1: how alike two phrases sound. Mostly the sound code; short codes (3 letters
    or fewer, e.g. "Sidemen" = S-T-N, also "station") lean more on the spelling, since
    many unrelated words share a short code. floor: a score sure to be under it is 0 (the
    spelling is the slow part)."""
    ca, cb = code(a), code(b)
    if not ca or not cb:
        return 0.0
    sound = 1.0 - _lev(ca, cb) / max(len(ca), len(cb))
    sa, sb = "".join(words(a)), "".join(words(b))
    w = 0.45 if min(len(ca), len(cb)) <= 3 else 0.65
    if floor:
        shared = sum(min(sa.count(c), sb.count(c)) for c in set(sa))
        if w * sound + (1.0 - w) * 2 * shared / (len(sa) + len(sb)) < floor - 1e-9:
            return 0.0
    spell = difflib.SequenceMatcher(None, sa, sb).ratio()
    return w * sound + (1.0 - w) * spell


# Small words that turn a request round, and numbers (25 Dec 2026): two sentences alike in
# every other word are still two requests.
_NOT = {"not", "dont", "never", "mat", "nahi", "nahin", "cannot", "cant",
        "wont", "didnt"}
_OPPOSITE = [{"up", "down"}, {"on", "off"}, {"next", "previous"}, {"left", "right"},
             {"forward", "back", "backward"}, {"increase", "decrease"}, {"raise", "lower"},
             {"louder", "quieter"}, {"mute", "unmute"}, {"show", "hide"}, {"lock", "unlock"},
             {"maximize", "minimize", "restore"}, {"enable", "disable"}, {"open", "close"},
             {"connect", "disconnect"}, {"play", "pause"}, {"start", "stop"}]
_COUNT = {w: str(i) for i, w in enumerate(
    "zero one two three four five six seven eight nine ten eleven twelve thirteen fourteen "
    "fifteen sixteen seventeen eighteen nineteen twenty".split())}
_COUNT.update({w: str(i) for i, w in enumerate(
    "first second third fourth fifth sixth seventh eighth ninth tenth".split(), 1)})
_COUNT.update({w: str(i * 10) for i, w in enumerate(
    "thirty forty fifty sixty seventy eighty ninety".split(), 3)})


def says_not(text: str) -> bool:
    return not _NOT.isdisjoint(words(text))


def _set(text: str) -> set[str]:
    """Its words; "the third one" is 3, not 1."""
    return set(re.sub(r"\b(the|that|this|other|\w+(?:st|nd|rd|th)) one\b", r"\1",
                      " ".join(words(text))).split())


def numbers(text: str) -> set[str]:
    """The numbers in the words, as figures ("third" / "3rd" / "S01E03" -> 3; 1 and 3)."""
    return {n for w in _set(text) for n in
            ([_COUNT[w]] if w in _COUNT else [str(int(d)) for d in re.findall(r"\d+", w)])}


def differs(a: str, b: str, count: bool = True) -> str | None:
    """Why `a` and `b` can't be one request, however alike they sound: only one says no
    ("don't", "mat"), they name opposite directions, or (count) other numbers. A number or
    a direction only one of them has is no proof: the other hearing may have lost it."""
    wa, wb = _set(a), _set(b)
    if says_not(a) != says_not(b):
        return "one says not to"
    for pair in _OPPOSITE:
        if wa & pair and wb & pair and wa & pair != wb & pair:
            return "opposite directions"
    if count:
        na, nb = numbers(a), numbers(b)
        if na and nb and na != nb:
            return "different numbers"
    return None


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


# A speaker's name as it is said (25 Dec 2026): "Sound Slick 4" and "SoundClick 4" are the
# "Sound Slick IV" in Windows' list, and spelling alone never matched the number.
_SPOKEN = {"1": "one", "2": "two", "3": "three", "4": "four", "5": "five", "6": "six",
           "ii": "two", "iii": "three", "iv": "four", "vi": "six"}
_KINDS = {"headphones", "headphone", "speakers", "speaker"}
_FILL = {"my", "the", "a", "which", "that", "are", "is", "called", "named", "to", "one", "ones", "pair"}
DEVICE_MIN = 0.75
DEVICE_MARGIN = 0.15


def _part(said: str, name: str) -> bool:
    """Is everything he said in the name: whole words, or a model number with letters left out
    ("the headphones which are WXM4" = "WH-1000XM4")?"""
    said_w = [w for w in words(said) if w not in _KINDS | _FILL]
    have = [_SPOKEN.get(w, w) for w in words(name)]
    if len("".join(said_w)) < 3:
        return False
    model = "".join(_COUNT.get(w, w) for w in said_w)
    letters = iter("".join(words(name)))
    return all(_SPOKEN.get(w, w) in have for w in said_w) or \
        len(model) >= 4 and re.search(r"[a-z]", model) is not None and re.search(r"\d", model) is not None and \
        all(c in letters for c in model)


def pick_device(said: str, names) -> str | None:
    """The one of `names` the whole of `said` sounds like, clearly ahead of the next, or the only one it is a
    part of, else None. Numbers and roman numerals count as said words; "headphones" may be left out."""
    names = list(names)
    def spoken(ws):
        return " ".join(_SPOKEN.get(w, w) for w in ws)
    q = spoken(words(said))
    scored = []
    for name in names:
        ws = words(name)
        core = [w for w in ws if w not in _KINDS] or ws
        scored.append((max(score(q, spoken(ws)), score(q, spoken(core))), name))
    scored.sort(key=lambda s: -s[0])
    if not scored or scored[0][0] < DEVICE_MIN or \
            (len(scored) > 1 and scored[0][0] - scored[1][0] < DEVICE_MARGIN):
        parts = [n for n in names if _part(said, n)]
        return parts[0] if len(parts) == 1 else None
    return scored[0][1]


def same_spelling(a: str, b: str) -> bool:
    """The same words, ignoring case, spaces and punctuation ("ThinkSchool" = "Think
    School")."""
    return "".join(words(a)) == "".join(words(b))
