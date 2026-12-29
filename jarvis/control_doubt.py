"""Did he order this closing at all, and of several things? (2026-12-22, from the first runs with a
model on this PC.)

World checks WHICH window or tab his words mean; that he wants something closed was taken from the
brain. A weaker brain closed Word for "make it smaller", both windows for "close it" and two lists
for "that list". So here, for every brain alike: words that say nothing of closing, or that speak of
one thing while several would go, are answered with one question. Nothing is refused, and a yes
closes them.
"""
from __future__ import annotations

import re

from . import control_words


# What the recogniser writes for "close": the same sounds in another word, first in the line (after "please").
_LIKE_CLOSE = re.compile(r"\W*(?:(?:please|jarvis|hey|ok|okay|now|and|then|just|yes|no|can you|could you)\W+)*"
                         r"((?:c|k)l(?:o|oa|ow|au)(?:th|dh)?e?[sz]?e?s?)\W+(?!(?:is|are|were|was|for|on|in|at|from|to)\b)(?=\w)", re.I)


def like_close(words, things=None) -> str:
    """The word that was most likely "close" ("clothes" in "clothes the reddit tab"), "" when there is none. things: the names of
    what is open, each by itself; then all the rest must be one of them ("clothes, show me some on Amazon" isn't)."""
    m = _LIKE_CLOSE.match(str(words or ""))
    if not m or m[1].lower() in ("close", "closes", "clo", "klo"):
        return ""
    if things is not None:
        rest = set(re.findall(r"\w+", str(words)[m.end(1):].lower()))
        mine = [set(re.findall(r"\w+", t.lower())) for t in things]
        if not ("this" in rest <= _TO_IT and rest & {"tab", "window"} or
                any(rest - _TO_IT and rest - _TO_IT <= t and m[1].lower() not in t for t in mine)):
            return ""
    return m[1]


_TO_IT = frozenset("the this tab tabs window app one please jarvis".split())


# "Haan, band karo": a yes to "Close Paint?" in the words of the question itself.
_AGREES = re.compile(r"(?:(?:yes|yeah|yep|sure|ok|okay|haan|han|ji|please|jarvis) )*(?:close|shut|band)"
                     r"(?: (?:it|this|that|them|both|isko|usko|ise|use|inko|unko|down|kar|karo|kardo|do|de|dena|please))*|"
                     r"(?:(?:yes|yeah|haan|han|ji|ok|okay) )*(?:it|this|that|isko|usko|ise|use) band(?: (?:kar|karo|kardo|do|de|dena))*")


def agrees(said, alt: str = "") -> bool:
    """Every hearing of it says so, and says nothing else."""
    got = [" ".join(re.findall(r"\w+", control_words.roman(h).lower())) for h in (str(said), str(alt or "")) if h.strip()]
    return bool(got) and all(_AGREES.fullmatch(w) for w in got)


