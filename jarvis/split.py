"""The parts of a request with several ("pause Spotify and then open Netflix"): the words are cut on
clear joins ("and", "then", "also", "plus", a sentence break, "aur", "phir", "uske baad"), never
inside quoted text and never where the next words don't read as a request on their own ("play Tom
and Jerry", "type salt and pepper"). `find` gives the parts. Config: [split] enabled. Tests: tests/test_split.py."""
from __future__ import annotations

import logging
import re
from dataclasses import dataclass

log = logging.getLogger("jarvis")

MAX_PARTS = 3
MIN_WORDS = 5              # shorter requests stay whole

# ---- finding the parts ------------------------------------------------------------------

# Quoted words are never cut ("type "salt and pepper"").
_QUOTED = re.compile(r'"[^"]*"|“[^”]*”')

# A join: a word that links two requests, or a sentence break.
_JOIN = re.compile(
    r"\s*[,;]?\s+(?P<w>and\s+then|and\s+also|and\s+after\s+that|and|then|also|plus|"
    r"after\s+that|aur\s+phir|aur\s+fir|aur|phir|uske\s+baad|uske\s+bad|us\s+ke\s+baad|"
    r"iske\s+baad)(?:\s*,)?\s+"
    r"|(?P<stop>[.!?;]+)\s+", re.I)
_THEN = re.compile(r"then|phir|fir|baad|bad|after", re.I)

# What may come before the request words in a part.
_LEAD = re.compile(
    r"^(?:(?:(?:hey|hi|ok|okay|a|he|hay)\s+)?jarvis\b[\s,.!]*)?"
    r"(?:(?:and then|and|also|then|plus|so|now|just|please|aur|phir|ok|okay|"
    r"can you|could you|would you|will you|can u)\b[\s,.]*)*", re.I)

# A part reads as a request when it starts with one of these.
VERBS = frozenset("""play pause resume unpause stop continue open launch start close search
google find look show put set turn switch change move mute unmute skip next previous go
take lock increase decrease lower raise maximize maximise minimize minimise restore exit
full fullscreen summarize summarise brief join connect add remind cancel check read type
write remember note message text send email draft dictate like hit press click tap rewind
forward replay shuffle repeat bring make give scroll refresh reload zoom tell ask watch
listen escape leave hide collapse expand enable disable subscribe follow save sort select
pick choose use
""".split())
# ... or one of these (a question for Claude).
QUESTION = frozenset("""what what's whats who who's whos whom whose when where where's how
how's why which is are was were does do did will""".split())
# Enough on their own ("pause Spotify and next").
SINGLE = frozenset("""play pause resume unpause stop continue next previous mute unmute skip
fullscreen""".split())
# Everything after these is their content, never another part ("type salt and pepper",
# "remind me to call mom and pay the bill", "tell Mom I'm late and open Netflix").
ABSORB = frozenset("""type write dictate remember note remind message text send email draft
ask say add tell""".split())
# Hindi / Hinglish: the verb comes at the end ("Spotify band karo", "weather batao").
_HINDI_END = re.compile(
    r"\b(?:karo|kar\s?do|kar\s?de|kardo|karna|chalao|chala\s?do|lagao|laga\s?do|bajao|"
    r"baja\s?do|kholo|khol\s?do|roko|rok\s?do|dikhao|dikha\s?do|batao|bata\s?do|sunao|"
    r"suna\s?do|badhao|badha\s?do|hatao|hata\s?do)\s*[.!?]*$", re.I)
_HINDI_ASK = re.compile(r"\b(?:kya|kaun|kab|kahan|kaise|kaisa|kaisi|kitna|kitni|kitne)\b.*"
                        r"\b(?:hai|hain|tha|thi|hoga|hogi)\s*[?.!]*$", re.I)


@dataclass
class Part:
    words: str          # the part as he said it (joins and lead words trimmed)
    start: int          # where it is in the whole text
    end: int
    then: bool = False  # joined to the part before by "then" / "phir": order matters
    said: str = ""      # this part said again with the place of the one it absorbed


def _mask(text: str) -> str:
    """The text with quoted words blanked, so no join is found inside them."""
    out = list(text)
    for m in _QUOTED.finditer(text):
        for i in range(m.start() + 1, m.end() - 1):
            out[i] = "_"
    return "".join(out)


def _tokens(words: str) -> list[str]:
    low = _LEAD.sub("", (words or "").lower().strip()).strip(" ,.;:!?-")
    return re.findall(r"[a-z0-9']+", low.replace("’", "'"))


def reads_as_request(words: str) -> bool:
    """Do these words, on their own, read as a request or a question?"""
    t = _tokens(words)
    if not t:
        return False
    w = (words or "").strip()
    if _HINDI_END.search(w) or _HINDI_ASK.search(w):
        return True
    first = t[0]
    if first in QUESTION:
        return len(t) >= 2
    if first in VERBS:
        return len(t) >= 2 or first in SINGLE
    # His word for moving every window (jarvis.stage, 2026-12-25). "Shift Brave to the third
    # screen and full screen" stays whole: "full screen" alone is the window in front.
    return first == "shift" and ("everything" in t or "all" in t)


def is_question(words: str) -> bool:
    """A plain question ("what's the weather"): it changes nothing on screen."""
    t = _tokens(words)
    if not t:
        return False
    return t[0] in QUESTION or (t[0] == "tell" and t[1:2] == ["me"]) or \
        bool(_HINDI_ASK.search(words or ""))


def _absorbs(words: str) -> bool:
    t = _tokens(words)
    if not t or t[0] not in ABSORB:
        return False
    return not (t[0] == "tell" and t[1:2] == ["me"])      # "tell me who won" is a question


# After "play / watch / search ..." an "and" is often inside a title ("play Kiss and
# Make Up on Spotify", "play Wake Me Up and Take Me Home"): the next words are a new part
# only when they start with a clear command word or a question, or act on "it / this"
# ("play lofi and make it full screen").
_PLAYISH = frozenset("""play watch listen stream put queue search find look show""".split())
CLEAR = frozenset("""pause stop resume unpause open close launch move set turn switch
search type mute unmute skip next previous exit minimize minimise maximize maximise restore
fullscreen full lock increase decrease lower raise play summarize summarise remind check
tell""".split()) | QUESTION
_ACTS_ON = frozenset("""it this that them these those its""".split())


def _title_goes_on(prev: str, words: str) -> bool:
    """Are `words` more of the title the play / search part before them names?"""
    tp, t = _tokens(prev), _tokens(words)
    if not tp or tp[0] not in _PLAYISH or not t:
        return False
    if _HINDI_END.search(words or "") or _HINDI_ASK.search(words or ""):
        return False
    if t[0] in CLEAR:
        # "Search how to open and close a file": the first verb still waits for what it is
        # about (2026-12-25: it searched "how to open" and closed something).
        return tp[-3:-1] == ["how", "to"] and tp[-1] in VERBS
    return not (len(t) >= 2 and t[1] in _ACTS_ON)


def _another_volume(prev: str, words: str) -> bool:
    """ "Set Spotify volume to 10% and PC volume to 20%": two volumes (25 Dec 2026)."""
    from .fastlane import parse
    a, b = parse(prev), parse(words)
    return bool(a and b and a.lane == b.lane == "volume")


def _trim(text: str, start: int, end: int) -> tuple[str, int, int]:
    """The part's words without a leading join word or stray commas."""
    piece = text[start:end]
    m = re.match(r"^[\s,;]*(?:(?:and then|and|also|then|plus|aur|phir)\b[\s,]*)?", piece,
                 re.I)
    cut = m.end() if m else 0
    words = piece[cut:].strip(" ,;")
    return words, start + cut, end


def find(text: str | None) -> list[Part] | None:
    """The parts of a request with 2..MAX_PARTS of them, else None."""
    text = (text or "").replace("﻿", "").strip()
    if len(re.findall(r"[\w']+", text)) < MIN_WORDS:
        return None
    masked = _mask(text)
    segs, pos, then = [], 0, False
    for m in _JOIN.finditer(masked):
        if m.start() > pos:
            segs.append((pos, m.start(), then))
        then = bool(m.group("w") and _THEN.search(m.group("w")))
        pos = m.end()
    if pos < len(text):
        segs.append((pos, len(text), then))
    if len(segs) < 2:
        return None
    parts: list[Part] = []
    for start, end, joined_then in segs:
        words, s, e = _trim(text, start, end)
        if not parts:
            if not reads_as_request(words):
                return None
            parts.append(Part(words, s, e))
            continue
        prev = parts[-1]
        if words and not _absorbs(prev.words) and (
                reads_as_request(words) and not _title_goes_on(prev.words, words)
                or _another_volume(prev.words, words)):
            parts.append(Part(words, s, e, then=joined_then))
        else:
            # Part of the one before ("play Tom and Jerry", "type salt and pepper").
            prev.end = end
            prev.words = text[prev.start:end].strip(" ,;")
    parts = _carry_place(parts)
    if len(parts) == 1 and parts[0].said:
        return parts                      # one request, said again with its place
    if len(parts) < 2 or len(parts) > MAX_PARTS:
        return None
    return parts


# "Open Prime Video and play Mockingjay Part 1" (design note): the second part
# needs the first one's place. Asked alone, "play Mockingjay Part 1" went to Netflix. It
# becomes one request with the place carried: "play Mockingjay Part 1 on Prime Video".
_GO_PLACE = re.compile(r"^(?:please\s+)?(?:open|launch|start|go to|goto|switch to|bring up|"
                       r"pull up|load)\s+(?:up\s+)?(?:my\s+|the\s+)?(?P<place>.+?)"
                       r"(?:\s+(?:app|website|site|tab|in a new tab|on a new tab))?$", re.I)
_NEEDS_PLACE = frozenset("""play watch stream search find look start begin put pick
    select choose resume continue open""".split())
_OWN_PLACE = re.compile(r"\b(?:on|in|at|from|par|pe|mein)\s+(?:the\s+|my\s+)?"
                        r"(?:[a-z0-9]+\s*){1,3}$|\b(?:here|there|this page|this tab|it)\s*"
                        r"[.!?]*$|\b(?:youtube|netflix|prime video|hotstar|spotify|google|"
                        r"brave|chrome|whatsapp|gmail|outlook|chat ?gpt|claude|gemini|"
                        r"apple tv|vlc|telegram|instagram|amazon|wikipedia|reddit)\b", re.I)


# Not a place to carry: "open a new tab", "start the timer".
_NOT_PLACE = re.compile(r"^(?:a|an|new|another|fresh|other)\b|\b(?:timer|alarm|stopwatch|"
                        r"countdown|reminder|routine|recording|dictation)s?$", re.I)


def _two_apps(a: Part, b: Part) -> bool:
    """"Open Calculator and open Paint": two apps, not Paint on Calculator (22 Dec 2026)."""
    from . import quicklane
    return all((quicklane._decide_one(p.words) or ("",))[0] == "open_app" for p in (a, b))


def _is_browser(place: str) -> bool:
    """Any browser: "open Chrome and search X" searched "X on Chrome" (2026-12-25)."""
    from . import quicklane, whichbrowser
    return quicklane._app(place.lower()) == whichbrowser.name() or any(
        re.fullmatch(k.said, place.lower()) for k in (*whichbrowser.KINDS, whichbrowser.FIREFOX))


_ON_SCREEN = re.compile(r"\s+(?:on|in|to)\s+(?:the\s+|my\s+)?(?:\w+\s+(?:screen|monitor|display)|"
                        r"(?:screen|monitor|display)\s+\w+|projector)$", re.I)


def _carry_place(parts: list[Part]) -> list[Part]:
    out: list[Part] = []
    for p in parts:
        prev = out[-1] if out else None
        # Lead words ("can you", "now", "Jarvis") don't hide the "open X".
        m = _GO_PLACE.match(_LEAD.sub("", (prev.words if prev else "")).strip(" .,!?"))
        t = _tokens(p.words)
        # Never into typing: "open Notepad++ and type hello" stays two steps (the open
        # first, then the typing goes to the window in front, which it now is).
        if prev is not None and m and not prev.said and t and t[0] in _NEEDS_PLACE and \
                t[0] not in ABSORB and len(t) >= 2 and \
                not _OWN_PLACE.search(p.words.strip(" .,!?")) and not _two_apps(prev, p):
            place = m.group("place").strip(" .,!?")
            if t[0] in ("search", "find", "look") and _is_browser(_ON_SCREEN.sub("", place)) and \
                    _ON_SCREEN.search(place):
                out.append(p)             # "open Brave on screen 3 and search X": open it there first
                continue
            if place and len(place.split()) <= 4 and not _NOT_PLACE.search(place):
                prev.said = p.words.strip(" .,!?")
                if not (t[0] in ("search", "find", "look") and _is_browser(place)):
                    # (25 Dec 2026: "open Brave and search X" searched "X on Brave")
                    prev.said += f" on {place}"
                prev.words = prev.said
                prev.end = p.end
                continue
        out.append(p)
    return out


# ---- deciding each part ----------------------------------------------------------------

def enabled(cfg: dict | None) -> bool:
    return bool(((cfg or {}).get("split") or {}).get("enabled", True))


_DATED = re.compile(r"\b(?:timer|alarm|remind\w*|reminder|calendar|event|meeting)\b", re.I)
