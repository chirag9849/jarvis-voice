"""His answers to Jarvis's own "Which show?" questions, decided with no model.

Design note: "Jarvis is quite bad at the follow-up questions that it asks, and then
what I respond ... it almost never works." From the command log (17 Nov - 24 Nov):

- 22 Nov 13:03 "What should I put on Netflix?" -> "the screen that's already open on my
  browser": Claude made up a title ("Hannibal"), the check refused it, the question came
  back. He meant the Netflix tab that was open: play it.
- "Which show?" -> "Breaking Bad." went through Claude (1.5-2 s, paid) to get the title
  he had just said.
- "No" / "never mind" to a question: Claude said ignore and the question was asked
  again ("question kept").

So when Jarvis asks which show / song to play (`slot_for`, read from the question and
the request), his answer is decided here first (`fill`): a cancel ends it, "the one
that's open / continue" plays what is open, a title fills the request it came from
(keeping the screen he named), anything else (a new command, two hearings that
disagree, talk) goes to Claude with the question and the request as before.
"""
from __future__ import annotations

import logging
import re

log = logging.getLogger(__name__)

CANCEL = re.compile(
    r"^(?:no|nope|nah|no thanks|no thank you|not now|never ?mind|nevermind|cancel(?: it| that)?|"
    r"forget it|forget about it|leave it|nothing|none|skip it|stop asking|it's fine|its fine|"
    r"rehne do|rehnedo|kuch nahi|nahi|nahin|mat karo|chhodo|chodo|jaane do|jane do)$")


def is_cancel(text: str | None, alt: str | None = None) -> bool:
    """A plain "no / never mind / cancel" (the main hearing; a second hearing that says
    something else entirely doesn't stop it, it only must not be a request)."""
    from .commands import normalize
    t = normalize(text or "")
    return bool(t) and bool(CANCEL.match(t))


# The thing already open or playing ("the screen that's already open on my browser",
# "whatever's on", "continue", "the same one", "jo khula hai").
OPEN_ONE = re.compile(
    r"\b(?:already (?:open|on|playing|there|running)|(?:is|was|that's|thats|that is|it's|its) "
    r"(?:already )?(?:open|opened|on screen)\b|(?:the )?(?:open|opened) (?:one|tab|screen|page|"
    r"show|window)|the one (?:that'?s |which is |that is )?(?:open|on|playing|there|on (?:my |the )?"
    r"(?:screen|browser))|whatever(?:'s| is)? (?:open|on|there|playing)|(?:the )?(?:same|current) "
    r"(?:one|show|thing|tab|video|movie|film)|continue(?: watching| it| that)?|resume(?: it| that)?|"
    r"carry on|keep watching|where i left(?: off)?|(?:on|in) (?:my|the) browser|on (?:the|my) "
    r"screen|jo khula hai|khula hua|chal raha|wahi wala|wohi wala)\b")

# Sites a "which show / song" question is about, from its words, then the request's.
_SITES = [
    ("netflix", r"\bnet ?fli[xc]\w*"),
    ("prime", r"\bprime\b|\bamazon (?:prime|video)\b"),
    ("hotstar", r"\bhot ?star\b"),
    ("appletv", r"\bapple ?tv\b"),
    ("spotify", r"\bspotify\b|\bsong\b|\bsongs\b|\bartist\b|\bmusic\b|\bgaana\b|\bgaane\b"),
]
_WHICH = re.compile(r"\bwhich (?:show|film|movie|song|artist|series|episode)\b|"
                    r"\bwhat should i (?:put on|play|watch|start)\b|\bwhat (?:show|film|movie|song)\b")
_OPTIONS = re.compile(r"\bwhich one\b|,\s*or\b")    # "A, or B?" lists options: Claude


def _site(text: str) -> str | None:
    low = (text or "").lower()
    for site, rx in _SITES:
        if re.search(rx, low):
            return site
    return None


def slot_for(question: str | None, request: str | None) -> dict | None:
    """What a "Which show?"-type question fills: {"site", "monitor"}, else None (a
    question with options, a yes / no question, anything else: Claude reads the answer)."""
    q = (question or "").lower()
    if not _WHICH.search(q) or _OPTIONS.search(q):
        return None
    site = _site(q) or _site(request or "")
    if site is None and re.search(r"\b(?:show|film|movie|series|episode)\b", q):
        site = None                    # "Which show?" with no site named: not ours to guess
    if site is None:
        return None
    monitor = None
    try:
        from .brain import screen_number
        monitor = screen_number(request or "", strict=True)
    except Exception:
        monitor = None
    return {"site": site, "monitor": monitor}


# Words around a title in an answer ("uh, Breaking Bad please", "play Dark on Netflix").
_LEAD = re.compile(r"^(?:(?:uh+|um+|hmm+|so|okay|ok|well|please|jarvis|hey jarvis|i think|"
                   r"let'?s (?:watch|do|go with)|i want(?: to watch)?|i'?d like|go with|"
                   r"maybe|just)\W+)+")
_PLAY = re.compile(r"^(?:play|watch|put on|start|open|stream|listen to|chalao|lagao|"
                   r"bajao)\s+")
_TAIL = re.compile(r"\W+(?:please|now|thanks|thank you|chalao|lagao|bajao|laga do|"
                   r"chala do)$")
_ON_SITE = re.compile(r"\s+(?:on|in|from|par|pe)\s+(?:the\s+)?(?P<site>[\w ]+?)\s*$")
_KIND = re.compile(r"^(?:the\s+)?(?:show|series|movie|film|song|track|artist)\s+(?:called\s+)?")
# Not a title: a sentence about something ("He joined us.", "I wanted to ...", "yes").
_NOT_TITLE_START = {
    "i", "i'm", "im", "i've", "i'll", "he", "she", "they", "we", "you", "it's", "there",
    "this", "that", "that's", "what", "why", "how", "who", "where", "when", "but",
    "because", "and", "is", "are", "was", "were", "do", "does", "did", "can", "could",
    "would", "should", "will", "yes", "yeah", "yep", "ok", "okay", "hmm", "haha", "wow",
    "oh", "hello", "hi", "thanks", "thank", "sorry", "no", "not", "don't", "dont"}
_COMMAND = re.compile(r"^(?:pause|stop|close|exit|quit|turn|set|switch|mute|unmute|volume|"
                      r"next|previous|skip|go back|minimi[sz]e|maximi[sz]e|full ?screen|"
                      r"shut|search|type|send|move|shift|open|launch|remind|remember|"
                      r"tell|show me|find)\b")
MAX_TITLE_WORDS = 8
# He did it himself ("click yours there"): no title.
_DID_IT = re.compile(r"^(?:(?:all )?done|(?:got|found|clicked|picked) it)"
                     r"(?:\W+(?:now|thanks|thank you))?$")


def _title(text: str, site: str) -> str | None:
    """The title in his answer, as he said it (his letters), else None."""
    t = " ".join((text or "").replace("’", "'").split()).strip(" .,!?;:\"")
    low = t.lower()
    low2 = _LEAD.sub("", low)
    cut = len(low) - len(low2)
    t, low = t[cut:], low2
    if _DID_IT.match(low):
        return None
    m = _PLAY.match(low)
    if m:
        t, low = t[m.end():], low[m.end():]
    elif _COMMAND.match(low):
        return None                    # a new command, not a title: Claude decides
    m = _TAIL.search(low)
    if m:
        t, low = t[:m.start()], low[:m.start()]
    m = _ON_SITE.search(low)
    if m:
        named = _site(m.group("site"))
        if named is not None and named != site:
            return None                # "on Prime Video": somewhere else, Claude decides
        if named is not None or re.search(r"\byou ?tube\b", m.group("site")):
            if named is None:
                return None            # "on YouTube": somewhere else, Claude decides
            t, low = t[:m.start()], low[:m.start()]
    m = _KIND.match(low)
    if m:
        t, low = t[m.end():], low[m.end():]
    t = t.strip(" .,!?;:\"'-")
    words = re.findall(r"[a-z0-9']+", t.lower())
    if not words or len(words) > MAX_TITLE_WORDS or not re.search(r"[A-Za-z]", t):
        return None
    if words[0] in _NOT_TITLE_START:
        return None
    if re.match(r"(?:the |that |a )?(?:one|ones|something|anything|whichever|whatever)\b|"
                r"(?:a |any |some )?(?:good|new|latest|best|random|nice|funny) (?:one|show|"
                r"movie|film|series|song)s?\b", t.lower()):
        return None                    # a description ("the one with ..."): Claude
    if len(words) >= 5 and re.search(r"\b(?:with|about|where|which|that)\b", t.lower()):
        return None
    if _COMMAND.match(t.lower()):
        return None
    return t


def _play_open(site: str, monitor: int | None):
    """Play what is already open on that site (keeping the screen he named)."""
    if site == "netflix":
        first = {"tool": "media", "args": {"action": "play", "app": "netflix"}}
        app = "Netflix"
    elif site == "spotify":
        first = {"tool": "spotify_resume", "args": {}}
        app = "Spotify"
    elif site in ("prime", "hotstar"):
        first = {"tool": "streaming", "args": {"site": site, "op": "resume", "title": ""}}
        app = "Prime Video" if site == "prime" else "JioHotstar"
    else:
        first = {"tool": "appletv", "args": {"op": "play"}}
        app = "Apple TV"
    if not monitor:
        return first["tool"], first["args"]
    move = {"tool": "window", "args": {"action": "move", "app": app, "monitor": monitor}}
    return "steps", {"steps": [move, first]}


def _play_title(site: str, title: str, monitor: int | None):
    if site == "netflix":
        args = {"title": title}
        if monitor:
            args["monitor"] = monitor
        return "netflix_open", args
    if site == "spotify":
        args = {"query": title}
        return ("spotify_play", args) if not monitor else ("steps", {"steps": [
            {"tool": "spotify_play", "args": args},
            {"tool": "window", "args": {"action": "move", "app": "Spotify", "monitor": monitor}}]})
    if site in ("prime", "hotstar"):
        step = {"tool": "streaming", "args": {"site": site, "op": "play", "title": title}}
    else:
        step = {"tool": "appletv", "args": {"op": "play_title", "title": title}}
    if not monitor:
        return step["tool"], step["args"]
    app = {"prime": "Prime Video", "hotstar": "JioHotstar"}.get(site, "Apple TV")
    return "steps", {"steps": [step, {"tool": "window", "args": {
        "action": "move", "app": app, "monitor": monitor}}]}


def _plain(t: str) -> str:
    return " ".join(re.findall(r"[a-z0-9]+", (t or "").lower()))


def fill(slot: dict, text: str, alt: str | None = None):
    """His answer to a slot question: "" = never mind (nothing to do), (tool, args) to
    run, or None (Claude reads it with the question, as before)."""
    from .brain import talks_to_others
    site, monitor = slot.get("site"), slot.get("monitor")
    if not text or not site:
        return None
    if is_cancel(text, alt):
        return ""
    if talks_to_others(text):
        return None
    low = text.lower()
    if site in ("netflix", "prime", "hotstar") and re.search(r"\bprofile\b", low):
        # "Which show?" while the site showed "Who's watching?" ("profile three", 2026-11-23
        # 22:32): save that profile, then play again (the picker gets it clicked).
        from . import profiles
        choice = profiles.parse_choice(text, (), site)
        if not choice:
            return None
        kind, val = choice
        prof = {"site": site, "op": "set", "name": val if kind == "name" else "",
                "place": val if kind == "place" else None}
        first, args = _play_open(site, monitor)
        steps = [{"tool": "stream_profile", "args": prof}]
        steps += args["steps"] if first == "steps" else [{"tool": first, "args": args}]
        return "steps", {"steps": steps}
    if OPEN_ONE.search(low) or (alt and OPEN_ONE.search(alt.lower())):
        other = _site(low)
        if other is not None and other != site and other != "spotify":
            return None
        return _play_open(site, monitor)
    title = _title(text, site)
    if title is None:
        return None
    if alt and alt.strip():
        other = _title(alt, site)
        if other is None or _plain(other) != _plain(title):
            return None                  # the hearings disagree: Claude sees both (Hindi too)
    return _play_title(site, title, monitor)
