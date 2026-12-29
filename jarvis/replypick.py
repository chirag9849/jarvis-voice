"""His reply to a question that lists choices, matched to the choice he meant (free, no I/O; both hearings; a
single clear winner, else None). `options` reads the choices a question lists.

Design note: "it either requires a very specific answer like NBX-YL for wifi, not NBX YL"."""
from __future__ import annotations

import difflib
import re
from dataclasses import dataclass

from . import soundalike

MAX_WORDS = 6             # a reply to a list is short
SOUND_MIN = 0.75          # how alike (sound / spelling) the best choice must be
SOUND_MARGIN = 0.15       # ... and how far ahead of the next choice


# ---- the words ------------------------------------------------------------------------

_NUMS = {"zero": "0", "one": "1", "two": "2", "three": "3", "four": "4", "five": "5",
         "six": "6", "seven": "7", "eight": "8", "nine": "9", "ten": "10",
         "eleven": "11", "twelve": "12", "twenty": "20"}
# Letters said by their names ("NBX why L"): read as letters only when the reply has at
# least two single letters or letter names (a spelled-out name), never otherwise.
_LETTER_NAMES = {"why": "y", "wye": "y", "see": "c", "sea": "c", "are": "r", "you": "u",
                 "bee": "b", "be": "b", "pee": "p", "tee": "t", "dee": "d", "jay": "j",
                 "kay": "k", "oh": "o", "eye": "i", "ex": "x", "em": "m", "en": "n",
                 "es": "s", "ess": "s", "ef": "f", "el": "l", "cue": "q", "queue": "q",
                 "zed": "z", "zee": "z", "aitch": "h", "gee": "g", "vee": "v"}
_ORD = {"first": 0, "1st": 0, "second": 1, "2nd": 1, "third": 2, "3rd": 2, "fourth": 3,
        "4th": 3, "fifth": 4, "5th": 4, "sixth": 5, "6th": 5, "pehla": 0, "pehle": 0,
        "doosra": 1, "dusra": 1, "doosre": 1, "teesra": 2, "tisra": 2}
_COUNTED = re.compile(r"^(?:the |number |no |option |choice )*(?P<n>\w+)"
                      r"(?: one| option| choice)?$")
# Words a reply wraps a choice in ("the", "my", "use", "please", "it's"): dropped.
_WRAP = {"the", "my", "a", "an", "please", "its", "it", "is", "use", "that", "this",
         "uh", "um", "er", "hmm", "okay", "ok", "so", "like", "jarvis", "hey"}
# Words a choice's name shares with its kind: also matched without them.
_GENERIC = {"network", "wifi", "wi", "fi", "headphones", "headphone", "earbuds", "buds",
            "speaker", "speakers", "output", "input", "profile", "screen", "monitor",
            "device", "app", "the", "my"}
# A reply that is a new command or a no, not a pick: left to the normal path.
_COMMAND = re.compile(
    r"^(?:hey jarvis[, ]*)?(?:play|pause|stop|open|close|search|google|move|shift|put|"
    r"turn|set|switch|change|show|start|launch|go|type|send|make|bring|take|read|click|"
    r"press|skip|resume|mute|unmute|exit|full ?screen|remind|add|tell|what|how|why|who|"
    r"when|where|can|could|would|will|do|does|did|terminate|shut)\b", re.I)
_NO = re.compile(r"^(?:no|nope|nahi|never ?mind|cancel|leave it|rehne do|none)\b", re.I)


def words(s: str | None) -> list[str]:
    """Lower case words, every hyphen / underscore / dot / slash a space."""
    t = str(s or "").lower().replace("’", "'").replace("'s ", " ")
    t = re.sub(r"'s$", "", t).replace("'", "")
    return re.findall(r"[a-z0-9]+", t)


def _digits(ws: list[str]) -> list[str]:
    return [_NUMS.get(w, w) for w in ws]


def _spelled(ws: list[str]) -> list[str] | None:
    """"n b x why l" -> "n b x y l" when it is a spelled-out name, else None."""
    singles = sum(1 for w in ws if len(w) == 1 or w in _LETTER_NAMES)
    if singles < 2:
        return None
    return [_LETTER_NAMES.get(w, w) for w in ws]


_LEADS = {"the", "that", "this", "my"}


def _unwrap(ws: list[str]) -> list[str]:
    out = [w for w in ws if w not in _WRAP]
    if ws and ws[0] in _LEADS and len(out) > 1 and out[-1] in ("one", "ones"):
        out = out[:-1]                       # "the Sony one" (but "HDMI one" = HDMI 1)
    return out or ws


def forms(s: str | None, reply: bool = False, generic: bool = True) -> set[str]:
    """Every way of writing it that should count as the same: words joined with and
    without spaces, numbers as digits, spelled letters joined, wrapping / kind words off
    (generic=False: kind words kept)."""
    ws = words(s)
    if reply:
        ws = _unwrap(ws)
    out = set()
    kinds = [[w for w in _digits(ws) if w not in _GENERIC]] if generic else []
    for v in [ws, _digits(ws)] + kinds:
        if v:
            out.add(" ".join(v))
            out.add("".join(v))
    sp = _spelled(_digits(ws))
    if sp:
        out.add("".join(sp))
    return {f for f in out if f}


def norm(s: str | None) -> str:
    """The one plain form used to compare: "NBX-YL", "nbx yl", "NBX_YL." -> "nbxyl"."""
    return "".join(_digits(words(s)))


@dataclass
class Pick:
    index: int
    choice: str
    how: str                  # counted | exact | part | sound | model
    score: float = 1.0


def _counted(ws: list[str], n: int) -> int | None:
    m = _COUNTED.match(" ".join(ws))
    if not m:
        return None
    w = m.group("n")
    if w == "last":
        return n - 1
    i = _ORD.get(w)
    if i is None and re.fullmatch(r"(?:number|no|option|choice) \w+(?: one)?", " ".join(ws)):
        d = _NUMS.get(w, w)
        i = int(d) - 1 if d.isdigit() else None
    return i if i is not None and 0 <= i < n else None


def _has_run(cw: list[str], rw: list[str]) -> bool:
    return any(cw[k:k + len(rw)] == rw for k in range(len(cw) - len(rw) + 1))


TIE = "it fits more than one choice"
DISAGREE = "the hearings name different choices"
NONE = "no choice is clearly it"


def _one(reply: str, choices: list[str]) -> tuple[Pick | None, str]:
    """One hearing against the choices: (pick, "") or (None, why not)."""
    ws = words(reply)
    if not ws:
        return None, "no words"
    i = _counted(ws, len(choices))
    if i is not None:
        return Pick(i, choices[i], "counted"), ""
    rf = forms(reply, reply=True)
    exact = [i for i, c in enumerate(choices) if rf & forms(c, generic=False)]
    if not exact:
        # Equal only once kind words are dropped ("home network" for "Home WiFi"):
        # counts only when no other choice also has the words left ("Home 5G").
        exact = [i for i, c in enumerate(choices) if rf & forms(c)]
        core = [w for w in _digits(_unwrap(words(reply))) if w not in _GENERIC]
        if len(exact) == 1 and (not core or any(
                _has_run(_digits(words(c)), core)
                for j, c in enumerate(choices) if j != exact[0])):
            return None, TIE
    if len(exact) == 1:
        return Pick(exact[0], choices[exact[0]], "exact"), ""
    if len(exact) > 1:
        return None, TIE
    # A part of one choice's name ("Sony" for "Sony WH-1000XM4"), as whole words, or
    # its joined form as the start of the choice's ("nbx" for "NBX-YL" is too short: 3+).
    # Wrapping words go before number words turn into digits: "the HDMI one" is "HDMI",
    # never "HDMI 1".
    rw = _digits(_unwrap(words(reply)))
    rj = "".join(rw)
    part = []
    for i, c in enumerate(choices):
        cw = _digits(words(c))
        seq = _has_run(cw, rw)
        cj = "".join(cw)
        if (seq and not all(w in _GENERIC or w.isdigit() for w in rw)) or \
                (len(rj) >= 4 and cj.startswith(rj)):
            part.append(i)
    if len(part) == 1:
        return Pick(part[0], choices[part[0]], "part", 0.9), ""
    if len(part) > 1:
        return None, TIE
    # How alike it sounds / is spelled, the best variant of each.
    reps = [" ".join(rw)] + ([" ".join(_spelled(rw))] if _spelled(rw) else [])
    scored = []
    for i, c in enumerate(choices):
        cn = " ".join(_digits(words(c)))
        s = 0.0
        for r in reps:
            s = max(s, soundalike.score(r, cn),
                    difflib.SequenceMatcher(None, r.replace(" ", ""), cn.replace(" ", "")).ratio())
        scored.append((s, i))
    scored.sort(reverse=True)
    best, second = scored[0], (scored[1][0] if len(scored) > 1 else 0.0)
    if best[0] >= SOUND_MIN and best[0] - second >= SOUND_MARGIN:
        return Pick(best[1], choices[best[1]], "sound", round(best[0], 3)), ""
    # 25 Dec 2026: only when nothing above fits, a speaker's name with its number as said
    # ("Sounds like four" for "Sound Slick IV headphones").
    got = soundalike.pick_device(" ".join(rw), choices)
    if got is not None:
        return Pick(choices.index(got), got, "sound", soundalike.DEVICE_MIN), ""
    return None, NONE


def is_reply(text: str | None) -> bool:
    """Short, not a new command, not a no: something a pick can be read from."""
    t = re.sub(r"^(?:uh|um|er|hmm|so|hey jarvis)[,.\s]+", "", str(text or "").strip(), flags=re.I)
    n = len(words(t))
    return 0 < n <= MAX_WORDS and not _COMMAND.match(t) and not _NO.match(t)


def local(text: str | None, alt: str | None, choices: list[str],
          strict: bool = False) -> Pick | None:
    """The choice both hearings point to, with no model; None when it isn't clear.
    strict: only same-words matches (exact / counted / part), never by sound."""
    return local_why(text, alt, choices, strict)[0]


def local_why(text: str | None, alt: str | None, choices: list[str],
              strict: bool = False) -> tuple[Pick | None, str]:
    """local() and why not: TIE (it fits two or more choices), DISAGREE (the hearings
    name different choices) or NONE (nothing is clearly it)."""
    if len(choices) < 1:
        return None, "off"
    hears = [h for h in (text, alt) if h and str(h).strip()]
    if not hears:
        return None, NONE
    res = [_one(str(h), list(choices)) for h in hears]
    picks = [p for p, _ in res]
    if strict:
        picks = [p if p is not None and p.how != "sound" else None for p in picks]
    got = [p for p in picks if p is not None]
    if got and any(p.index != got[0].index for p in got):
        return None, DISAGREE
    if any(why == TIE for _, why in res):
        return None, TIE                     # never a pick while a hearing sees a tie
    if not got:
        return None, NONE
    return got[0], ""


# ---- the question's choices -------------------------------------------------------------

def _split(body: str) -> list[str]:
    parts = [p.strip(" .?\"'") for p in re.split(r",\s*(?:or\s+|and\s+)?|\s+or\s+|\s+and\s+",
                                                 body.strip())]
    parts = [p for p in parts if p and len(p) <= 60]
    return parts if 2 <= len(parts) <= 12 else []


def options(question: str | None) -> list[str]:
    """The choices a question lists, [] when it lists none (or one). Never Jarvis's own
    echo of what it heard ('I heard "A" or "B"')."""
    q = str(question or "").strip()
    if not q or re.search(r"\bI heard\b|\bdid you (?:say|mean)\b", q, re.I):
        return []
    quoted = re.findall(r"\"([^\"]{2,60})\"", q)
    if len(quoted) >= 2 and re.search(r"\bor\b", q):
        return quoted
    m = re.search(r"\bI see (.+?)\.?\s*$", q, re.I | re.S)
    if m:
        got = _split(m.group(1))
        if got:
            return got
    # "Which network: A, B, C?" / "Screen 2: HDMI 1 or DisplayPort?" / "Which one: A, or B?"
    m = re.search(r"^[^:?]{0,60}:\s*(.+?)\?\s*$", q, re.S)
    if m:
        return _split(re.split(r"\?\s", m.group(1))[0])
    return []
