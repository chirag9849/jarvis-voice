"""Several parts in one request, some local, some for Claude (design note:
"if there is a task that I give that has multiple branches (one of which is hard-coded
and one is not and needs AI), it should be able to do both at the same time as well").

"Pause Spotify and what's the weather in Tokyo": the words are cut on clear joins ("and",
"and then", "then", "also", "plus", a sentence break, "aur", "phir", "uske baad"), never
inside quoted text and never where the next words don't read as a request on their own
("play Tom and Jerry", "type salt and pepper"). Each part goes through the same local
lanes as a whole command (the fixed rules, the feature modules, the fast lane, the habit
lane).
- every part local: one "steps" decision, run by app._run_steps (no Claude);
- else EVERY Claude part gets its own Claude call (design note: "it almost
  always doesn't do the second part": asked whole, Claude often picked one tool and
  dropped a part). All calls start at once, on threads, each with a note naming the
  other parts ("do NOT do them"); the local parts run meanwhile, in his order (a part
  after a Claude part waits for it; a plain question may wait to the end unless he said
  "then"). Every result shows in the one box.
- a part whose own answer is "ignore" or a question back ("play the second video" alone:
  "which video?") makes it ask Claude about the WHOLE request once (the old way), told
  what already ran; that answer stands for this part and every Claude part after it.
Requests under MIN_WORDS words are never split (cost: one call, as before).

Safety stays per part: the lanes' own checks and rule 27 (has_evidence) for local parts,
sanity_check inside the brain for Claude's parts, never after an unsure wake, never for a
hard-tier request (the whole request goes the usual way), "terminate" / his click stop
the rest, and a part that asks a question or needs "allowed, allowed" ends the chain
there (the rest is dropped, and the question says so).

Voice: `voice()` from app._decide_and_act. Typed words (Telegram, routine steps):
`words()` from app._decide_words (it only decides; app._run_decided runs the steps).
Config: [split] enabled. Tests: tests/test_split.py (fakes only)."""
from __future__ import annotations

import dataclasses
import logging
import re
import threading
import time
from dataclasses import dataclass

from . import commands

log = logging.getLogger("jarvis")

MAX_PARTS = 3              # so at most 3 Claude calls side by side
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

_ABORT = "abort"          # a part says something the split must never run on its own
FALLBACK_ON = ("ignore", "ask")   # a part's own answer that sends the whole request to Claude


def enabled(cfg: dict | None) -> bool:
    return bool(((cfg or {}).get("split") or {}).get("enabled", True))


def _evidence(name: str, args: dict, words: str, alt: str | None) -> bool:
    """Rule 27: the part's own words (both hearings) ask for this kind of action."""
    try:
        from .brain import has_evidence
        said = " ".join(x for x in (words, alt or "") if x)
        return has_evidence(name, said, None, args)
    except Exception:
        log.debug("split: the evidence check failed", exc_info=True)
        return False


def _local(app, words: str, alt: str | None, snap, typed: bool):
    """((name, args), lane) when a local lane decides this part, None when it needs Claude,
    _ABORT when it must never run as a part (Jarvis shutting down)."""
    mode = app.cfg["commands"].get("mode", "model")
    got, lane = commands.match(words, mode), "rule"
    if got is None and alt:
        other = commands.match(alt, "model")
        if other and other[0] == "jarvis_shutdown":
            return _ABORT
    if got is None and app._extras_on():
        from . import extras, stage
        got, lane = extras.match(words, alt), "feature"
        if got and (stage.whole_only(got, words) or got[0] in ("rewrite_selected", "what_is_this",
                                                                   "ask_page", "page_watch", "price_alert")):
            got = None                   # 2026-12-25: "... and put it back", "make this shorter and send it"
    if got is None:
        if typed:
            got, lane = app._local_lanes(words), "fast/habit"
        else:
            got, lane = None, "fast"
            if app._extras_on():
                try:
                    from . import fastlane
                    if fastlane.enabled():
                        got = fastlane.decide(words, alt, snap)
                except Exception:
                    log.exception("split: the fast lane failed on %r", words)
                    got = None
            if got is None:
                got, lane = app._habit_lane(words, alt, snap, None), "habit"
    if got is None:
        return None
    if got[0] == "jarvis_shutdown":
        return _ABORT
    if not _evidence(got[0], got[1], words, alt):
        log.info("split: %r -> %s, but the words don't ask for it", words, got[0])
        return None
    return (got[0], dict(got[1] or {})), lane


def _groups(parts: list[Part], local: list) -> list[dict]:
    """One slot per part, in his order: local ones decided, the others for Claude (each
    its own call: asked together, Claude dropped parts)."""
    out: list[dict] = []
    for p, d in zip(parts, local):
        if d is not None:
            out.append({"local": True, "part": p, "decided": d[0], "lane": d[1]})
        else:
            out.append({"local": False, "part": p})
    return out


def note_for(parts: list[Part], me: Part, done: list[str] | None = None) -> str:
    """What Claude is told about the other parts of his request."""
    before = [f'"{p.words}"' for p in parts if p.end <= me.start]
    after = [f'"{p.words}"' for p in parts if p.start >= me.end]
    said = []
    if before:
        said.append("before it: " + "; ".join(before))
    if after:
        said.append("after it: " + "; ".join(after))
    return ("This request is one part of a longer one. The other parts, " +
            ", ".join(said) + ", are handled separately: do NOT do them. They are only "
            "context for the request below (which app, page or video it means). Decide "
            "only the request below.")


def note_whole(done: list[str], later: list[str]) -> str:
    """For the whole request asked once (the fallback): what already ran or still runs."""
    said = []
    if done:
        said.append("Jarvis already did: " + "; ".join(f'"{w}"' for w in done) + ".")
    if later:
        said.append("Jarvis does these itself afterwards: " +
                    "; ".join(f'"{w}"' for w in later) + ".")
    if not said:
        return ""
    return " ".join(said) + " Do NOT do those again; decide the rest of the request."


def _parts_and_alt(text: str, alt: str | None, info: dict):
    parts = find(text)
    if not parts:
        return None, None
    alt_parts = None
    if alt and alt.strip() and commands.normalize(alt) != commands.normalize(text):
        alt_parts = find(alt)
        if not alt_parts or len(alt_parts) != len(parts):
            # The second hearing must say the same parts (as every lane checks).
            info["skipped"] = "the second hearing splits differently"
            return parts, False
    return parts, alt_parts


def _expand(decided) -> list[tuple[str, dict]]:
    """Claude's decision as (name, args) steps."""
    name, args = decided
    if name != "steps":
        return [(name, dict(args or {}))]
    out = []
    for st in (args or {}).get("steps") or []:
        if isinstance(st, dict):
            out.append((st.get("tool"), dict(st.get("args") or {})))
        else:
            out.append((st[0], dict(st[1] or {})))
    return out


def _after_claude(app, words: str, decided, sub: dict):
    """Claude can't see the feature actions: when it answered "I can't", asked back or
    searched for words a feature module knows, that module does it (as for a whole one)."""
    if decided and decided[0] in ("answer", "ask", "web_search", "screen_task", "ignore") \
            and app._extras_on():
        from . import extras
        got = extras.asks(words)
        if got is not None:
            sub["model_said"] = list(decided)
            return got
    return decided


# "When the credits roll. Close popcorn.": a part of its own that is only the condition.
_CONDITION = frozenset("""when once after until till if unless while before as jab agar
in""".split())
_ASKS = frozenset("is are was were do does did will can could should would has have".split())
_DATED = re.compile(r"\b(?:timer|alarm|remind\w*|reminder|calendar|event|meeting)\b", re.I)


def _put_off(text: str) -> bool:
    """Does one part put off the others too ("X and Y in ten minutes", 2026-12-25)? Which
    ones he means can't be told from the parts: they stay together."""
    from .turn import delayed, waits
    parts = find(text) or []
    for p in parts if len(parts) > 1 else ():
        t = _tokens(p.words)
        if t[:1] == ["when"] and t[1:2] and t[1] in _ASKS or t[0] in QUESTION and \
                t[0] != "when" or t[0] in ABSORB or _DATED.search(p.words):
            continue                  # a question ("when is the match"), or its own content
        if t[0] in _CONDITION or delayed(p.words) or p is parts[-1] and waits(p.words):
            return True
    return False


def _gates(app, text: str) -> bool:
    if not enabled(getattr(app, "cfg", None)) or not text or not text.strip():
        return False
    if app._extras_on():
        from . import extras
        if extras.waiting():
            return False              # a feature module waits for his answer
    from .agent import hard_request
    from .brain import talks_to_others
    from .whenends import holds, last_waits
    if holds(text) or _put_off(text) and not last_waits(text):
        return False                  # "when this ends, X and Y": neither X nor Y now
    if hard_request(text) or talks_to_others(text):
        return False                  # the usual way, whole (its own checks and refusal)
    return True


class _Think:
    """Claude's decision for one part (or the whole request), on its own thread."""

    def __init__(self, app, words: str, alt: str | None, note: str, context_box: dict,
                 whole: str = "", meta: dict | None = None):
        self.app, self.words, self.alt, self.note = app, words, alt, note
        self.meta = meta or {}
        self.down = False                      # Claude wasn't there to ask
        self.whole = whole or words
        self.box = context_box
        self.done = threading.Event()
        self.decided = None
        self.error: Exception | None = None
        self.sub: dict = {}
        self.started = self.finished = None
        self.context = None

    def start(self) -> "_Think":
        threading.Thread(target=self._run, daemon=True, name="split-think").start()
        return self

    def _context(self) -> str | None:
        with self.box["lock"]:                 # one context read for every Claude part
            if "text" not in self.box:
                try:
                    self.box["text"] = self.app._context_now()
                except Exception:
                    log.debug("split: no context", exc_info=True)
                    self.box["text"] = None
            return self.box["text"]

    def _run(self) -> None:
        self.started = time.monotonic()
        try:
            try:
                if not self.app._brain_up():   # no model, or no internet at the start
                    raise RuntimeError("no brain to ask")
                now = self._context()
                self.context = "\n".join(x for x in (now, self.note) if x) or None
                decided = self.app._ask_brain(self.words, {"alt": self.alt}, None, self.context,
                                              self.sub, time.monotonic())
            except Exception:
                self.down = True
                decided = self._without_claude()
                if decided is None:
                    raise
            else:
                if self.sub.get("brain") == "none":       # a game holds the backup brain
                    decided = self._without_claude() or decided
                decided = _after_claude(self.app, self.words, decided, self.sub)
            self.decided = _right_site(self.whole, decided)
        except Exception as e:
            log.exception("split: deciding %r failed", self.words)
            self.error = e
        finally:
            self.finished = time.monotonic()
            self.done.set()

    def _without_claude(self):
        """The part as the lanes on this PC know it, as for a whole request (2026-12-25:
        "pause the video and open notepad" with no brain lost its first half)."""
        got = self.app._when_down(self.words, dict(self.meta, alt=self.alt), None, self.sub)
        return got if got and _evidence(got[0], got[1], self.words, self.alt) else None

    def failed(self) -> str:
        if self.down:
            road = getattr(self.app, "road", None)        # control mode says its own reason
            return f'I couldn\'t do "{self.words}". ' + (road and road() or "Claude isn't answering.")
        return f'I couldn\'t work out "{self.words}".'


def _right_site(whole: str, decided):
    """A part asked alone has lost the site the whole request named: Netflix's actions
    when he said Prime Video / Hotstar go there (brain.wrong_site)."""
    if not decided or not whole:
        return decided
    try:
        from .brain import wrong_site
        steps = _expand(decided)
        fixed = wrong_site(whole, steps)
        if fixed == steps:
            return decided
        if len(fixed) == 1:
            return fixed[0]
        return "steps", {"steps": [{"tool": t, "args": a} for t, a in fixed]}
    except Exception:
        log.debug("split: the site check failed", exc_info=True)
        return decided


def _start_thinks(app, text: str, parts, alt, alt_parts, groups, box: dict,
                  meta: dict | None = None) -> dict:
    """Every Claude part's call, started at once (at most MAX_PARTS)."""
    thinks = {}
    for i, g in enumerate(groups):
        if g["local"]:
            continue
        p = g["part"]
        a = alt_parts[parts.index(p)].words if alt_parts else None
        thinks[i] = _Think(app, p.words, a, note_for(parts, p), box, whole=text,
                           meta=meta).start()
    return thinks


# ---- voice ---------------------------------------------------------------------------------

def voice(app, text: str, hold: float, entry: dict, meta: dict, snap=None):
    """For app._decide_and_act, after the whole request found no local lane. Returns None
    (not split: go on as before), a ("steps", ...) decision (every part local) or True
    (some parts needed Claude: run here, done)."""
    meta = meta or {}
    try:
        found = _decide_voice(app, text, entry, meta, snap)
    except Exception:
        log.exception("split: deciding the parts of %r failed; going on whole", text)
        entry.pop("split", None)
        return None
    if found is None or found[0] == "steps":
        return found
    _Mixed(app, text, hold, entry, meta, *found).run()
    return True


def _one_said(app, text: str, part: Part, alt_parts, snap, entry: dict | None, info: dict,
              t0: float, typed: bool):
    """One request said again with the place it needs ("open Prime Video and play X" ->
    "play X on Prime Video"): a local lane decides it, else None (Claude gets the whole
    request as before)."""
    a = alt_parts[0].words if alt_parts else None
    d = _local(app, part.words, a, snap, typed=typed)
    ms = round((time.perf_counter() - t0) * 1000, 2)
    if d is None or d == _ABORT:
        log.info("split: %r said as %r: no local lane", text, part.words)
        return None
    log.info("split: %r said as %r -> %s (%s, %.2f ms)", text, part.words, d[0][0], d[1], ms)
    if entry is not None:
        entry["split"] = dict(info, said=part.words, local=[part.words], ai=[],
                              lanes={part.words: d[1]}, ms=ms, used=True)
        entry["brain"] = "split"
        entry["model_ms"] = 0
    return "steps", {"steps": [{"tool": d[0][0], "args": d[0][1]}]}


def _decide_voice(app, text: str, entry: dict, meta: dict, snap):
    """None, ("steps", ...) when every part is local, or (parts, alt_parts, groups)."""
    from .turn import one_sided
    from .whenends import holds, last_waits
    alt = meta.get("alt")
    if meta.get("unsure") or not _gates(app, text) or holds(alt) or \
            one_sided(text, alt, later=not (last_waits(text) or last_waits(alt))):
        return None
    t0 = time.perf_counter()
    info: dict = {}
    parts, alt_parts = _parts_and_alt(text, meta.get("alt"), info)
    if not parts:
        return None
    info["parts"] = [p.words for p in parts]
    if alt_parts is False:
        entry["split"] = dict(info, used=False)
        log.info("split: %r not split (%s)", text, info["skipped"])
        return None
    if snap is None and app._extras_on():
        try:
            from . import fastlane
            if fastlane.enabled():
                snap = fastlane.snapshot()
        except Exception:
            log.debug("split: no fast lane snapshot", exc_info=True)
    if len(parts) == 1:
        return _one_said(app, text, parts[0], alt_parts, snap, entry, info, t0, typed=False)
    local = []
    for i, p in enumerate(parts):
        a = alt_parts[i].words if alt_parts else None
        d = _local(app, p.words, a, snap, typed=False)
        if d == _ABORT:
            log.info("split: %r has a part that only works whole", text)
            return None
        if d is not None and d[0][0] == "routine" and d[0][1].get("op") == "run" and \
                meta.get("pre_allowed"):
            d = ((d[0][0], dict(d[0][1], pre_allowed=True)), d[1])
        local.append(d)
    ms = round((time.perf_counter() - t0) * 1000, 2)
    info.update(local=[p.words for p, d in zip(parts, local) if d is not None],
                ai=[p.words for p, d in zip(parts, local) if d is None],
                lanes={p.words: d[1] for p, d in zip(parts, local) if d is not None}, ms=ms)
    entry["split"] = dict(info, used=True)
    groups = _groups(parts, local)
    if not info["ai"]:
        steps = [{"tool": g["decided"][0], "args": g["decided"][1]} for g in groups]
        log.info("split: %r -> every part local: %s (%.2f ms)", text,
                 [s["tool"] for s in steps], ms)
        entry["brain"] = "split"
        entry["model_ms"] = 0
        return "steps", {"steps": steps}
    return parts, alt_parts, groups


_STOP = "stop"


class _Mixed:
    """Local parts run while Claude decides each other part; one box for all of them."""

    def __init__(self, app, text, hold, entry, meta, parts, alt_parts, groups):
        self.app, self.text, self.hold, self.entry, self.meta = app, text, hold, entry, meta
        self.parts, self.alt_parts, self.groups = parts, alt_parts, groups
        self.notes: list[str] = []
        self.failed = 0
        self.ran: list[dict] = []
        self.box = {"lock": threading.Lock()}
        self.skip: set[int] = set()        # Claude parts the whole-request answer covers
        self.fell_back = False

    def _order(self) -> list[int]:
        """His order. A plain question for Claude ("what's the weather") may wait until
        the end, so the other parts don't wait for its answer, unless he said "then"."""
        idx = list(range(len(self.groups)))
        if any(p.then for p in self.parts[1:]):
            return idx
        late = [i for i in idx if not self.groups[i]["local"] and
                is_question(self.groups[i]["part"].words)]
        return [i for i in idx if i not in late] + late

    def run(self) -> None:
        app, entry = self.app, self.entry
        from .tools import ToolError
        plans = {}
        for i, g in enumerate(self.groups):
            if g["local"]:
                name, args = g["decided"]
                try:
                    plans[i] = app._plan_for(name, args)
                except ToolError as e:
                    plans[i] = e
        # Every Claude part starts at once, before anything runs.
        t0 = time.monotonic()
        thinks = _start_thinks(app, self.text, self.parts, self.meta.get("alt"),
                               self.alt_parts, self.groups, self.box, self.meta)
        local_steps = [{"tool": g["decided"][0], "args": g["decided"][1]}
                       for g in self.groups if g["local"]]
        entry.update(tool="steps", args={"steps": self.ran}, source="split")
        entry["brain"] = "split"
        tools = getattr(app, "tools", None)
        if tools is not None:
            tools.heard = None
            tools.screen_allowed = getattr(app, "road", None) is None
            tools.agent_report = None
        log.info("split: %r -> local %s, Claude %s", self.text,
                 [g["part"].words for g in self.groups if g["local"]],
                 [th.words for th in thinks.values()])
        label = "  ·  then  ".join(
            (getattr(plans[i], "label", "") or g["part"].words) if g["local"]
            else g["part"].words for i, g in enumerate(self.groups))
        app.overlay.final(self.text, label)
        shown = time.monotonic()
        before, linger = app._pace("steps", {"steps": local_steps}, self.meta, self.hold)
        try:
            self._chain(plans, thinks, t0, before, shown, linger)
        finally:
            # Second Brain hears the command with every action it got (its own tools
            # never: app._feed_second_brain).
            steps = self.ran + [s for s in local_steps if s not in self.ran]
            app._feed_second_brain(self.text, "steps", {"steps": steps}, self.meta)

    def _wait(self, th: _Think) -> bool:
        """Claude's answer for a part; False when "terminate" / his click came first."""
        if not th.done.is_set():
            self.app.overlay.working("Thinking", th.words)
        while not th.done.wait(0.1):
            if self.app._cancel.is_set():
                return False
        return not self.app._cancel.is_set()

    def _chain(self, plans: dict, thinks: dict, t0: float, before: float, shown: float,
               linger: float) -> None:
        """The parts in order; Claude's parts when its answer is in."""
        from .tools import ToolError
        app, entry = self.app, self.entry
        if app._cancel.wait(before):
            return app._stopped(self.text, entry)
        order = self._order()
        for n, i in enumerate(order):
            rest = [self._words(j) for j in order[n + 1:] if j not in self.skip]
            if app._cancel.is_set():
                return app._stopped(self.text, entry)
            if i in self.skip:
                continue
            g = self.groups[i]
            if g["local"]:
                if isinstance(plans[i], ToolError):
                    self.notes.append(str(plans[i]))
                    self.failed += 1
                    continue
                name, args = g["decided"]
                heard2 = self.alt_parts[self.parts.index(g["part"])].words if self.alt_parts else None
                if self._step(name, args, plans[i], g["part"].words, rest, heard2) == _STOP:
                    return
                continue
            th = thinks[i]
            if not self._wait(th):
                return app._stopped(self.text, entry)
            self._log_think(th, t0)
            decided, words = th.decided, th.words
            if th.error is None and decided and decided[0] in FALLBACK_ON \
                    and not self.fell_back:
                whole = self._fallback(order, n, t0, why=decided[0])
                if whole is None:
                    return app._stopped(self.text, entry)
                th, decided, words = whole, whole.decided, self.text
                rest = [self._words(j) for j in order[n + 1:] if j not in self.skip]
                if decided:
                    decided = _without(decided, self.ran + [
                        {"tool": self.groups[j]["decided"][0],
                         "args": self.groups[j]["decided"][1]}
                        for j in order[n + 1:] if self.groups[j]["local"]])
            if th.error is not None or not decided:
                self.notes.append(th.failed())
                self.failed += 1
                continue
            steps = _expand(decided)
            for k, (name, args) in enumerate(steps):
                if name == "ignore":
                    log.info("split: Claude ignored %r", words)
                    continue
                try:
                    plan = app._plan_for(name, args)
                except ToolError as e:
                    self.notes.append(str(e))
                    self.failed += 1
                    continue
                if self._step(name, args, plan, words, rest, th.alt, steps[k + 1:]) == _STOP:
                    return
        self._finish(shown, linger)

    def _fallback(self, order: list[int], n: int, t0: float, why: str):
        """This part's own answer was "ignore" or a question back: ask Claude about the
        whole request once (the old way), told what already ran and what Jarvis still
        does itself. Its answer stands for this part and every Claude part after it.
        None when "terminate" / his click came first."""
        self.fell_back = True
        done = [self._words(j) for j in order[:n] if j not in self.skip]
        later = [self._words(j) for j in order[n + 1:] if self.groups[j]["local"]]
        self.skip.update(j for j in order[n + 1:] if not self.groups[j]["local"])
        here = self.groups[order[n]]["part"].words
        log.info("split: %r alone got %s; asking about the whole request", here, why)
        th = _Think(self.app, self.text, self.meta.get("alt"), note_whole(done, later),
                    self.box, meta=self.meta).start()
        if not self._wait(th):
            return None
        self._log_think(th, t0, fallback=True)
        self.entry["split"]["fallback"] = {
            "part": here, "why": why, "decided": list(th.decided) if th.decided else None}
        return th

    def _words(self, i: int) -> str:
        return self.groups[i]["part"].words

    def _log_think(self, th: _Think, t0: float, fallback: bool = False) -> None:
        sp = self.entry.setdefault("split", {})
        row = {"words": th.words, "decided": list(th.decided) if th.decided else None,
               "started_ms": round(((th.started or t0) - t0) * 1000),
               "ms": round(((th.finished or t0) - (th.started or t0)) * 1000),
               "error": str(th.error) if th.error else None}
        if fallback:
            row["whole"] = True
        if th.sub.get("model_said"):
            row["model_said"] = th.sub["model_said"]
        sp.setdefault("claude", []).append(row)
        self.entry["model_ms"] = self.entry.get("model_ms", 0) + th.sub.get("model_ms", 0)
        if th.sub.get("brain"):
            self.entry["brain"] = f"split+{th.sub['brain']}"
        if th.context and "context" not in self.entry:
            self.entry["context"] = th.context
        for k in ("backup_loaded", "backup_load_ms", "backup_why", "backup_skipped"):
            if k in th.sub:
                self.entry[k] = th.sub[k]

    def _dropped(self, question: str, rest: list[str]) -> str:
        if not rest:
            return question
        self.entry.setdefault("split", {})["dropped"] = rest
        log.info("split: stopping before %s", rest)
        return f"{question} (Not done: {'; '.join(rest)}.)"

    def _step(self, name: str, args: dict, plan, words: str, rest: list[str],
              alt: str | None = None, later=()):
        """Run one action of the chain. _STOP when the chain ends here. alt: the second
        hearing of `words`; later: the actions still to come from the same words."""
        from . import second_try
        from .tools import Confirm, Failed, Question
        app, entry = self.app, self.entry
        if app._give_way(name):                  # control mode: he used the PC
            app._stopped(self.text, entry)
            return _STOP
        self.ran.append({"tool": name, "args": args})
        if plan.ask:
            app._ask_back(words, self._dropped(plan.ask, rest), None, entry, plan.before_ask)
            return _STOP
        if plan.shutdown:
            entry["outcome"] = "shut down"
            app.memory.note(self.text, "shut down")
            app.shutdown()
            return _STOP
        if name == "answer":
            reply = plan.run()
            if reply:
                self.notes.append(str(reply))
            return None
        if app._starts_media(name, args, plan):
            entry["paused_first"] = True
            app.end_duck(pause=True, wait=True)
        elif name == "screen_task":
            app._before_screen_task(args, entry)
        log.info("split step: %s %s (%r)", name, args, words)
        app._undo_starts(name, args)
        result = app._run_plan(plan, words, hide=False)
        app._take_agent_report(entry)
        # A "don't" in another part may be about this one's other way too: then no second try.
        if isinstance(result, Failed) and \
                not second_try.says_not_to(self.text, (self.meta or {}).get("alt"), args):
            # Judged by this part's words, in both hearings, and never another part's action.
            others = [(s["tool"], s["args"]) for s in self.ran[:-1]] + list(later) + \
                [s for s in (g["decided"] for g in self.groups if g["local"])
                 if {"tool": s[0], "args": s[1]} not in self.ran]
            name, args, plan, result = app._second_try(words, name, args, plan, result, entry,
                                                       dict(self.meta or {}, alt=alt), hide=False,
                                                       others=others)
            if app._cancel.is_set():
                app._stopped(self.text, entry)
                return _STOP
        if isinstance(result, Confirm):          # control mode may give the OK itself
            result = app._run_given(words, result, entry, self.meta)
            if app._cancel.is_set():
                app._stopped(self.text, entry)
                return _STOP
        if isinstance(result, Confirm):
            if rest:
                result = dataclasses.replace(result,
                                             question=self._dropped(result.question, rest))
            app._ask_confirm(words, result, entry, self.meta)
            return _STOP
        if isinstance(result, Question):
            app._ask_back(words, self._dropped(result.text, rest), None, entry,
                          on_answer=getattr(result, "on_answer", None))
            return _STOP
        if isinstance(result, str) and result:
            self.notes.append(str(result))
            if isinstance(result, Failed):
                self.failed += 1
        return None

    def _finish(self, shown: float, linger: float) -> None:
        app, entry = self.app, self.entry
        entry["outcome"] = ("failed" if self.failed else "done") + (
            f": {' / '.join(self.notes)}" if self.notes else "")
        app.memory.note(self.text, "steps: " + ", ".join(s["tool"] for s in self.ran))
        app._ran(self.text, "steps", {"steps": list(self.ran)},
                 {"alt": entry.get("heard_2")})
        if self.notes:
            said = " ".join(self.notes)
            app._flash(said, reading=len(said.split()) > 6,
                       full=len(said) > 160 or "\n" in said)
        else:
            app._linger(shown, linger)
            app.overlay.hide()


# ---- typed words (Telegram, routine steps) --------------------------------------------------

TYPED_WAIT_S = 20.0       # typed words: longest wait for one Claude answer


def _wait_typed(app, th: _Think, stale: bool) -> bool:
    """Wait for Claude's answer to a typed part; False after TYPED_WAIT_S or on
    "terminate" (Telegram holds the app's busy lock meanwhile)."""
    end = time.monotonic() + TYPED_WAIT_S
    cancel = getattr(app, "_cancel", None)
    while not th.done.wait(0.1):
        if not stale and cancel is not None and cancel.is_set():
            return False
        if time.monotonic() >= end:
            log.info("split (typed): no answer for %r in %.0f s", th.words, TYPED_WAIT_S)
            return False
    return True


def _without(decided, done: list[dict]):
    """The whole-request answer without the steps that already ran or still run as
    their own part (after a fallback a part could run twice)."""
    seen = [(d.get("tool"), d.get("args") or {}) for d in done]
    kept = [(n, a) for n, a in _expand(decided) if (n, a) not in seen]
    if not kept:
        return "ignore", {}
    if len(kept) == 1:
        return kept[0]
    return "steps", {"steps": [{"tool": n, "args": a} for n, a in kept]}


def words(app, text: str):
    """For app._decide_words, after the whole words found no local lane: the local parts
    decided here and every other part asked of Claude on its own (all at once), else
    None. Nothing runs here (app._run_decided runs it, in order)."""
    if not _gates(app, text):
        return None
    t0 = time.perf_counter()
    parts = find(text)
    if not parts:
        return None
    if len(parts) == 1:
        got = _one_said(app, text, parts[0], None, None, None, {}, t0, typed=True)
        if got is None:
            return None
        st = got[1]["steps"][0]
        return st["tool"], st["args"]
    local = []
    for p in parts:
        d = _local(app, p.words, None, None, typed=True)
        if d == _ABORT:
            return None
        local.append(d)
    from .tools import ToolError
    groups = _groups(parts, local)
    # No live context for typed words (as _decide_words): the box is filled already.
    box = {"lock": threading.Lock(), "text": None}
    # A stop word from before this command doesn't count (Telegram, a later routine).
    stale = bool(getattr(getattr(app, "_cancel", None), "is_set", lambda: True)())
    thinks = _start_thinks(app, text, parts, None, None, groups, box)
    steps: list[dict] = []
    fell_back, skip = False, set()
    for i, g in enumerate(groups):
        if i in skip:
            continue
        if g["local"]:
            steps.append({"tool": g["decided"][0], "args": g["decided"][1]})
            continue
        th = thinks[i]
        if not _wait_typed(app, th, stale):
            raise ToolError("That took too long, so I stopped. Try it again.")
        if th.down and th.error is not None:     # typed parts are all decided before any runs
            raise ToolError(f"So I did nothing. {th.failed()}")
        if th.error is not None:
            raise th.error
        decided = th.decided
        if decided and decided[0] in FALLBACK_ON and not fell_back:
            # This part alone made no sense to Claude: the whole request, once.
            fell_back = True
            skip.update(j for j in range(i + 1, len(groups)) if not groups[j]["local"])
            later = [groups[j]["part"].words for j in range(i + 1, len(groups))
                     if groups[j]["local"]]
            done = [s for s in (gg["part"].words for gg in groups[:i]) if s]
            log.info("split (typed): %r alone got %s; asking about the whole request",
                     g["part"].words, decided[0])
            whole = _Think(app, text, None, note_whole(done, later), box, whole=text).start()
            if not _wait_typed(app, whole, stale):
                raise ToolError("That took too long, so I stopped. Try it again.")
            if whole.error is not None:
                raise whole.error
            decided = whole.decided
            if decided:
                # Never a step twice: one already decided, or a later local part's.
                decided = _without(decided, steps + [
                    {"tool": groups[j]["decided"][0], "args": groups[j]["decided"][1]}
                    for j in range(i + 1, len(groups)) if groups[j]["local"]])
        if decided and decided[0] == "jarvis_shutdown":
            return decided                    # _decide_words refuses it
        steps += [{"tool": n, "args": a} for n, a in _expand(decided)]
    log.info("split (typed): %r -> %s (%.1f ms)", text, [s["tool"] for s in steps],
             (time.perf_counter() - t0) * 1000)
    if not steps:
        return "ignore", {}
    if len(steps) == 1:
        return steps[0]["tool"], steps[0]["args"]
    return "steps", {"steps": steps}
