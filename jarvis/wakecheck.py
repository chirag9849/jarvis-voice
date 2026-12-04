"""When is the paid wake check worth asking? (owner rule 2: paid only if clearly better
and cheap; measured 2026-11-20 on his own data by scripts/eval_wake_check.py.)

An unsure wake (only his trained model fired, often over music) is checked by hearing
its ~1.7 s clip. Local Whisper is free; ElevenLabs Scribe costs about Rs 170-185 a month
at the 18-19 Nov pace (800 checks a day). Policy: Whisper first. Its words decide:

  "yes"   it heard "Jarvis" (listener.wake_heard_ok): the wake is real, Scribe not asked.
  "no"    plain other words, nothing like "Jarvis": a false wake, Scribe not asked.
  "maybe" nothing, very few words, "Hey ...", or a word that sounds like "Jarvis":
          Scribe decides, as today.

Whisper not ready (a game has the GPU, rule 31), an error or a timeout: Scribe decides,
as today (scribe_needed). Pure functions only; jarvis/listener.py wires them.
"""
from __future__ import annotations

import re

import numpy as np

# ---- measured (scripts/eval_wake_check.py stats, data up to 2026-11-20 13:00) ------------
# 131 real wakes (69 confirmed by Scribe only), 1,424 false-wake checks (all with a
# Whisper hearing). This policy: 129/131 real wakes kept (the 2 lost are long hearings of
# other talk: "I don't know what you're talking about. Here's our best"), 997/1,424 false
# checks still paid (30% skipped). Without the short-hearing clause: 104/131 kept, 4%
# paid. <= 3 words: 124/131, 59%. <= 5 words: 129/131, 79%.
# Scribe calls: about 69% of today's, Rs ~186 -> ~128 a month at the 18-19 Nov pace (no
# saving while a game runs: Whisper is off then and Scribe decides every check).
MAX_WORDS = 4         # a hearing this short is "maybe" (his real wakes, under music,
                      # often come out as 1-4 odd words: "Thank you.", "Hey, John.")
NEAR = 3              # edit distance to "jarvis" that still counts as sounding like it
MIN_LEN, MAX_LEN = 3, 9   # word lengths compared to "jarvis"
TARGET = "jarvis"


def _lev(a: str, b: str, limit: int | None = None) -> int:
    prev = list(range(len(b) + 1))
    for i, ca in enumerate(a, 1):
        cur = [i]
        for j, cb in enumerate(b, 1):
            cur.append(min(prev[j] + 1, cur[j - 1] + 1, prev[j - 1] + (ca != cb)))
        prev = cur
        if limit is not None and min(prev) > limit:
            return limit + 1
    return prev[-1]


def words(text: str) -> list[str]:
    from .hinglish import romanize
    return re.findall(r"[a-z]+", romanize(text or "").lower())


def sounds_like_jarvis(word: str, near: int = NEAR) -> bool:
    return MIN_LEN <= len(word) <= MAX_LEN and _lev(word, TARGET, near) <= near


def whisper_verdict(text: str, loose: bool = False, max_words: int = MAX_WORDS,
                    near: int = NEAR) -> str:
    """"yes" | "no" | "maybe" for local Whisper's hearing of the wake clip. loose: a soft
    wake (the stock model fired), where Whisper's "Hey ..." already counts as yes."""
    from .listener import wake_heard_ok
    w = words(text)
    if not w:
        return "maybe"                      # heard nothing (music drowned him): can't tell
    if wake_heard_ok("whisper", text, loose):
        return "yes"
    if wake_heard_ok("whisper", text, True):
        return "maybe"                      # "Hey ..." on an ordinary unsure wake
    if any(sounds_like_jarvis(x, near) for x in w):
        return "maybe"
    if len(w) <= max_words:
        return "maybe"
    return "no"


# Trimming the clip was measured and rejected (paid test, 2026-11-20, Scribe with the
# "Jarvis" keyterm, the 81 real wakes Whisper doesn't confirm itself): whole clip 75/81
# (twice), last 1.3 s 67/81, last 1.1 s 71/81. So the whole clip goes (TAIL_S None).
TAIL_S: float | None = None


def trim_for_scribe(audio: np.ndarray, sr: int = 16000,
                    tail_s: float | None = TAIL_S) -> np.ndarray:
    """The clip for Scribe as float32: its last tail_s seconds, or all of it (None, the
    measured default). A clip already that short comes back whole."""
    a = np.asarray(audio, np.float32)
    if tail_s is None:
        return a
    n = int(round(tail_s * sr))
    return a if len(a) <= n else a[-n:]


# Without the keyterm Scribe wrote "Hey, Janice." / "Hey, Jeremy.": 13/81 against 75/81
# with it (same clips). It costs $0.05 of $0.25 an hour and stays.
KEYTERMS = ("Jarvis",)


def scribe_keyterms() -> list[str]:
    return list(KEYTERMS)


def scribe_needed(whisper_text: str | None, whisper_ok: bool, meta: dict | None = None) -> bool:
    """Ask the paid check? whisper_ok False = Whisper had no answer (not ready during a
    game, an error, a timeout): Scribe decides, as before."""
    if not whisper_ok or whisper_text is None:
        return True
    loose = bool((meta or {}).get("soft"))
    return whisper_verdict(whisper_text, loose) == "maybe"
