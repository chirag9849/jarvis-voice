"""Routines in plain words, and the built-in "I'm leaving", "study mode" and "goodnight"
(design note, item 7).

His own routines: "When I say movie time, pause Spotify, open Netflix and set Netflix
volume to 40" (also "make a routine called movie time: ..."). The steps are kept as his
own words (split on commas / "and then" / "then" / "and"; at most `max_steps`). Before
saving, each step is decided with `hooks.decide(step)` (nothing runs) and shown as a test
run with a question: "Movie time will: 1. Pause Spotify. ... Say 'save it' to keep it."
"save it" / "yes" saves; anything else drops it. A step that can't be decided, or one in
rule 6's hard tier, is shown as a problem and the routine is not saved.

Saying its name ("movie time", "start movie time", "run movie time") runs it: each step
through `hooks.run_command(step, source="routine")` in order, so every check, safety tier
and "allowed, allowed" applies. An easier-tier step comes back as a tools.Confirm: with
"allowed, allowed" said in the command itself ("movie time, allowed allowed",
`args["pre_allowed"]`) up to `allowed_max` of them run; without it the routine stops at
that step and says how to OK it.

Edited by voice: "add X to movie time", "remove the second step from movie time", "delete
the movie time routine" (asks first), "what routines do I have", "what does movie time do".
Saved in `FILE` (data/routines.json): Jarvis's own data, not his files.

At a set time ("run work setup every weekday at 9", "what's scheduled", "stop running work setup
every day"): jarvis.routineclock.

Built in (fixed, listed, not editable):
- "I'm leaving": pauses everything playing, shows the next event (the Guardian, read only),
  then away mode: Jarvis ignores "Hey Jarvis" until his own key press or click (the voice
  check is off, rule 3, so anyone could talk to it). `away_on()` / `away_off()` /
  `is_away()` / `on_away(fn)`; the app calls `input_seen()` on his first real input.
- "Study mode" ("study mode for 45 minutes"): a timer (jarvis.timers), videos paused, an
  optional focus playlist at a set Spotify volume, and ONE nudge if YouTube / Netflix /
  Prime Video / JioHotstar comes to the front (a watcher thread, only while study mode is
  on, every `study_check_s`). "Stop study mode" ends it.
- "Goodnight": pauses media, sets the PC volume (`goodnight_volume`), shows tomorrow's
  first event. Jarvis and the PC stay on.

Off until `enable()` (app._startup). Tests pass fakes (clock, hooks, media, front window,
Guardian) and a temp FILE.
"""
from __future__ import annotations

import ctypes
import json
import logging
import re
import threading
import time
from datetime import datetime, timedelta
from pathlib import Path
from typing import Callable

from . import routineclock, timers, whichbrowser
from .config import DATA_DIR

log = logging.getLogger("jarvis.routines")

ACTIONS = frozenset({"routine", "away"})
FILE = DATA_DIR / "routines.json"

DEFAULTS = {
    "enabled": True,
    "max_steps": 8,
    # "allowed, allowed" said in the command covers at most this many steps (a design rule).
    "allowed_max": 4,
    # How long a test run or a "Delete ...?" waits for his answer.
    "answer_within_s": 60,
    "study_minutes": 50,
    "study_playlist": "",          # "" = no playlist
    "study_volume": 30,            # Spotify's own slider (a design rule), only with a playlist
    "study_check_s": 3.0,          # the front-window check, only while study mode is on
    "goodnight_volume": 20,
}

AWAY_ON_TEXT = "Away mode on. I'll ignore 'Hey Jarvis' until you touch the keyboard or mouse."
BUILT_IN = {"leaving": "I'm leaving", "study": "study mode", "goodnight": "goodnight"}
_RESERVED = {"i'm leaving", "im leaving", "leaving", "heading out", "going out", "study mode",
             "study", "focus mode", "goodnight", "good night", "away mode", "pause", "play",
             "stop", "resume", "terminate", "shut down", "shutdown", "allowed", "yes", "no",
             "save it", "save", "next", "skip", "mute", "unmute", "volume up", "volume down"}

TOOL_SPEC = {
    "name": "routine",
    "description": ("The owner's named routines and the built-in ones. op: create (name, "
                    "steps: list of his step words), run (name), add_step (name, step), "
                    "remove_step (name, index 1-based), delete (name), list, show (name), "
                    "leaving, study (minutes), study_stop, goodnight."),
    "input_schema": {
        "type": "object",
        "properties": {
            "op": {"type": "string", "enum": ["create", "run", "add_step", "remove_step",
                                              "delete", "list", "show", "leaving", "study",
                                              "study_stop", "goodnight"]},
            "name": {"type": "string"},
            "steps": {"type": "array", "items": {"type": "string"}},
            "step": {"type": "string"},
            "index": {"type": "integer"},
            "minutes": {"type": "integer"},
        },
        "required": ["op"],
    },
}

COMMANDS = [
    {"bucket": "timers", "action": "routine",
     "say": ["when I say movie time, pause Spotify, open Netflix and set Netflix volume to 40",
             "make a routine called work mode: open Outlook and open Google Tasks",
             "movie time", "run movie time", "movie time, allowed allowed"],
     "does": "Saves a named list of steps after a test run, then runs them in order when "
             "you say its name.",
     "notes": ["shows a test run first: say 'save it'", "at most 8 steps",
               "steps that need 'allowed, allowed' need it in the command",
               "risky steps (delete, pay, email) are refused"]},
    {"bucket": "timers", "action": "routine",
     "say": ["add dim the lights to movie time", "remove the second step from movie time",
             "delete the movie time routine", "what routines do I have",
             "what does movie time do"],
     "does": "Changes, lists or removes your routines.",
     "notes": ["deleting a routine asks first"]},
    {"bucket": "timers", "action": "routine",
     "say": ["run movie time every weekday at 9", "run DJ setup on Saturday at 7 pm",
             "at 11 pm run my night routine", "what's scheduled",
             "stop running movie time every day", "cancel the scheduled movie time"],
     "does": "Runs one of your routines at a set time, with 15 seconds to say stop first.",
     "notes": ["only a saved routine, by its name",
               "waits up to 10 minutes during a call, a game, rekordbox, a locked PC or a command",
               "steps that need 'allowed, allowed' can't be scheduled",
               "missed while Jarvis is off: not run later"]},
    {"bucket": "timers", "action": "routine",
     "say": ["I'm leaving", "I'm heading out", "going out", "main bahar ja raha hoon"],
     "does": "Pauses everything, shows your next event, then ignores 'Hey Jarvis' until you "
             "touch the keyboard or mouse.",
     "notes": ["built in", "Hindi works"]},
    {"bucket": "timers", "action": "away",
     "say": ["turn on away mode"],
     "does": "Away mode without pausing anything: 'Hey Jarvis' is ignored until you touch "
             "the keyboard or mouse.",
     "notes": ["your first key press or click ends it"]},
    {"bucket": "timers", "action": "routine",
     "say": ["start study mode", "study mode for 45 minutes", "focus mode",
             "stop study mode"],
     "does": "A study timer (50 minutes unless you say), videos paused, and one nudge if "
             "YouTube or Netflix comes up.",
     "notes": ["built in", "optional focus playlist in the settings"]},
    {"bucket": "timers", "action": "routine",
     "say": ["goodnight", "good night Jarvis", "goodnight"],
     "does": "Pauses media, turns the PC volume down and shows tomorrow's first event.",
     "notes": ["built in", "Jarvis and the PC stay on"]},
]

_cfg: dict = dict(DEFAULTS)
_on = False
_hooks = None
_clock: Callable[[], float] = time.time
_fakes: dict = {}

_lock = threading.RLock()
_store: dict = {"routines": {}}
_draft: dict | None = None          # {"name", "steps", "at", "replaces"}
_del_pending: dict | None = None    # {"name", "at"}

_away = {"on": False, "since": 0.0}
_away_listeners: list[Callable[[bool], None]] = []

_study: dict = {"on": False}
_study_thread: threading.Thread | None = None
_study_stop = threading.Event()
_running = threading.local()        # .on while a routine's step runs


# ---- switching on and off ----------------------------------------------------------------

def enable(cfg: dict | None = None, hooks=None, clock: Callable[[], float] | None = None,
           **fakes) -> None:
    """Turn routines on (app._startup). fakes (tests): pause_media(kind) -> list[str],
    front_title() -> str, next_event() -> str, tomorrow_event() -> str."""
    global _cfg, _on, _hooks, _clock, _fakes, _store, _draft, _del_pending
    _cfg = dict(DEFAULTS, **(cfg or {}))
    _on = bool(_cfg.get("enabled", True))
    if hooks is not None:
        _hooks = hooks
    _clock = clock or time.time
    _fakes = dict(fakes)
    with _lock:
        _store, _draft, _del_pending = {"routines": {}}, None, None
    _away.update(on=False, since=0.0)
    if _on:
        _load()
        timers.on_end(_timer_ended)
        routineclock.start()


def disable() -> None:
    global _cfg, _on, _hooks, _clock, _fakes, _store, _draft, _del_pending
    stop()
    _cfg, _on, _hooks, _clock, _fakes = dict(DEFAULTS), False, None, time.time, {}
    with _lock:
        _store, _draft, _del_pending = {"routines": {}}, None, None
    _away.update(on=False, since=0.0)
    _away_listeners.clear()
    _study.clear()
    _study["on"] = False


def enabled() -> bool:
    return _on


def start(hooks=None) -> None:
    """Keeps hooks, and goes on with a study mode that ran when Jarvis was restarted: its timer is
    saved, but "stop study mode" said it wasn't on (2026-12-25). Nothing else runs in the background."""
    global _hooks
    if hooks is not None:
        _hooks = hooks
    t = next((t for t in timers.active() if t["kind"] == "study"), None)
    if _on and t is not None and not _study.get("on"):
        _study.clear()
        _study.update(on=True, timer_id=t["id"], start=t["start"], minutes=t["seconds"] // 60, nudged=False)
        _watch_study()


def stop() -> None:
    """Shut down (a design rule): the study watcher stops within ~1 s; away mode ends."""
    global _study_thread
    routineclock.stop()
    _study_stop.set()
    t, _study_thread = _study_thread, None
    if t is not None and t.is_alive() and t is not threading.current_thread():
        t.join(1.0)
    _study["on"] = False


def counting() -> bool:
    """Is a scheduled routine's "Say stop to skip" up? (app._handle)"""
    return routineclock.counting()


def skips(text: str) -> bool:
    return routineclock.skips(text)


def terminated() -> None:
    """"Hey Jarvis, terminate" while a scheduled routine counts down: it's skipped."""
    if routineclock.counting():
        routineclock.skip()


# ---- the file ------------------------------------------------------------------------------

def _load() -> None:
    global _store
    try:
        data = json.loads(Path(FILE).read_text(encoding="utf-8"))
    except FileNotFoundError:
        return
    except Exception:
        log.warning("routines: couldn't read %s", FILE, exc_info=True)
        return
    stored = data.get("routines") if isinstance(data, dict) else None
    if not isinstance(stored, dict):
        if stored is not None or not isinstance(data, dict):
            # Valid JSON of the wrong shape (hunt 2026-12-03): the module still starts.
            log.warning("routines: %s isn't a routines file; starting empty", FILE)
        stored = {}
    rs = {}
    for name, r in stored.items():
        if not isinstance(r, dict) or not isinstance(r.get("steps") or [], list):
            continue
        steps = [str(s) for s in r.get("steps") or [] if str(s).strip()]
        if name and steps:
            rs[str(name)] = {"steps": steps, "made": str(r.get("made") or "")}
    with _lock:
        _store = {"routines": rs}


def _save() -> None:
    if not _on:
        return
    with _lock:
        data = json.loads(json.dumps(_store))
    p = Path(FILE)
    try:
        p.parent.mkdir(parents=True, exist_ok=True)
        tmp = p.with_suffix(".tmp")
        tmp.write_text(json.dumps(data, indent=1, ensure_ascii=False), encoding="utf-8")
        tmp.replace(p)
    except Exception:
        log.warning("routines: couldn't save %s", FILE, exc_info=True)


def names() -> list[str]:
    with _lock:
        return sorted(_store["routines"])


def steps_of(name: str) -> list[str]:
    with _lock:
        return list((_store["routines"].get(name) or {}).get("steps") or [])


# ---- away mode ---------------------------------------------------------------------------

def is_away() -> bool:
    return bool(_away["on"])


def on_away(fn: Callable[[bool], None]) -> None:
    """fn(True) when away mode starts, fn(False) when it ends (the Telegram bridge, the
    listener)."""
    if fn not in _away_listeners:
        _away_listeners.append(fn)


def _tell_away(on: bool) -> None:
    for fn in list(_away_listeners):
        try:
            fn(on)
        except Exception:
            log.exception("routines: an away listener failed")


def away_on() -> str:
    if not _away["on"]:
        _away.update(on=True, since=_clock())
        log.info("away mode on")
        _tell_away(True)
    return AWAY_ON_TEXT


def away_off() -> str:
    """Ends away mode; the "Welcome back." text with what happened meanwhile."""
    if not _away["on"]:
        return ""
    since = _away["since"]
    _away.update(on=False, since=0.0)
    log.info("away mode off")
    _tell_away(False)
    lines = ["Welcome back."]
    ended = timers.ended_since(since) if timers.enabled() else []
    if ended:
        lines.append("While you were away, " + "; ".join(ended) + ".")
    return "\n".join(lines)


def input_seen() -> str:
    """The app calls this on his own key press or click (jarvis.inputwatch). While away:
    away mode ends and the box says "Welcome back." (plus timers that ended). Returns the
    text shown ("" when he wasn't away)."""
    text = away_off()
    if text and _hooks is not None:
        try:
            _hooks.show(text, status="Jarvis")
        except Exception:
            log.exception("routines: couldn't show the welcome back")
    return text


# ---- the world (patched in tests) -------------------------------------------------------

def _pause_media(kind: str) -> list[str]:
    """Pause what plays: kind "all" or "videos". Returns labels of what was paused."""
    if "pause_media" in _fakes:
        return list(_fakes["pause_media"](kind) or [])
    fn = getattr(_hooks, "pause_media", None)
    if fn is not None:
        return list(fn(kind) or [])
    from . import media
    try:
        ms = media.shared()
        want = [s for s in ms.sessions() if s.playing and
                (kind == "all" or s.browser or "vlc" in s.app.lower() or
                 "player" in s.app.lower())]
        ms.pause(want)
        return [s.label() for s in want]
    except Exception:
        log.warning("routines: pausing media failed", exc_info=True)
        return []


def _front_title() -> str:
    if "front_title" in _fakes:
        return str(_fakes["front_title"]() or "")
    try:
        user32 = ctypes.windll.user32
        hwnd = user32.GetForegroundWindow()
        if not hwnd:
            return ""
        buf = ctypes.create_unicode_buffer(512)
        user32.GetWindowTextW(hwnd, buf, 512)
        return buf.value
    except Exception:
        return ""


def _hm12(d: datetime) -> str:
    return f"{d.hour % 12 or 12}:{d.minute:02d} {'am' if d.hour < 12 else 'pm'}"


def _next_event() -> str:
    if "next_event" in _fakes:
        return str(_fakes["next_event"]() or "")
    from . import guardian
    if not guardian.enabled():
        return ""
    try:
        text = guardian.answer("next")
    except Exception:
        log.warning("routines: the Guardian's next failed", exc_info=True)
        return ""
    return "\n".join(text.splitlines()[:2])


def _tomorrow_event(now: datetime | None = None) -> str:
    if "tomorrow_event" in _fakes:
        return str(_fakes["tomorrow_event"]() or "")
    from . import guardian
    if not guardian.enabled():
        return ""
    try:
        now = now or datetime.now().astimezone()
        state, note = guardian.fetch_state(now)
        if state is None:
            return ""
        b = guardian.Board(state, now)
        # Goodnight said after midnight is about the morning that comes (2026-12-25).
        word, ahead = ("Today", 0) if now.hour < 5 else ("Tomorrow", 1)
        tomorrow = now.date() + timedelta(days=ahead)
        blocks = [(s, e, t) for s, e, t in b.blocks if s.date() == tomorrow and s > now]
        if blocks:
            s, e, t = blocks[0]
            return f"{word} first: {guardian.short_title(t.get('title'))} at {_hm12(s)}."
        due = [t for t in b.live if guardian._due(t) == tomorrow]
        if due:
            return f"{word}: {guardian.short_title(due[0].get('title'))} is due."
        return f"Nothing booked for {word.lower()}."
    except Exception:
        log.warning("routines: the Guardian's tomorrow failed", exc_info=True)
        return ""


# ---- words ---------------------------------------------------------------------------------

def _norm(text: str) -> str:
    return timers._norm(text)


_LEAD = re.compile(r"^(?:(?:hey|hi|ok|okay|a|hay|he)\s+)?(?:jarvis\b[\s,.:]*)?"
                   r"(?:(?:please|can you|could you|will you|ok|okay)\s+)*", re.I)


def _keep(text: str) -> str:
    """Lower case, his punctuation kept (commas split steps), "Hey Jarvis" off."""
    t = str(text or "").replace("“", "").replace("”", "").replace('"', "")
    t = re.sub(r"\s+", " ", t.lower()).strip()
    t = _LEAD.sub("", t).strip()
    return t.rstrip(" .!?")


def _clean_name(name: str) -> str:
    n = re.sub(r"[\"'‘’]", "", str(name or "")).lower()
    n = re.sub(r"[^a-z0-9 ]+", " ", n)
    n = re.sub(r"\s+", " ", n).strip()
    n = re.sub(r"^(?:the|my|a|an)\s+", "", n)
    n = re.sub(r"\s+routine$", "", n)
    return n


def _title(s: str) -> str:
    s = s.strip()
    return s[:1].upper() + s[1:]


def _sentence(s: str) -> str:
    s = _title(s).rstrip(" .")
    return s + "."


_SPLIT = re.compile(r"\s*(?:[;,]\s*(?:and then|and|then|after that|next)?|\band then\b|"
                    r"\bafter that\b|\bthen\b|\band\b)\s*")


_LENGTH_END = re.compile(rf"\b{timers._PIECE}$")
_LENGTH_REST = re.compile(rf"(?:a half|{timers._PIECE})(?: (?:to|for|called|named) .+)?$")


def split_steps(text: str) -> list[str]:
    out: list[str] = []
    for p in (p.strip(" .:-") for p in _SPLIT.split(text or "")):
        if out and _LENGTH_REST.match(p) and _LENGTH_END.search(out[-1]):
            out[-1] += f" and {p}"           # "a timer for 1 hour and 30 minutes" is one step
        elif re.search(r"[a-z]{2}", p):
            out.append(p)
    return out


_CREATE = [
    re.compile(r"^(?:when|whenever|if) i say (?P<name>[^,:]+?)\s*(?:[,:]\s*(?:(?:you |jarvis )?"
               r"(?:should |can |will |must )?(?:do|then)\b\s*[:,]?\s*)?|\s+(?:you should |"
               r"you |jarvis |please )?(?:do|then)\b\s*[:,]?\s*|\s+i want you to\s+)"
               r"(?P<steps>.+)$"),
    re.compile(r"^(?:make|create|add|set up|save|build|start|new)(?: me)?(?: a| an| the)?"
               r"(?: new)? routine (?:called|named)\s+(?P<name>[^,:]+?)\s*(?:[,:]\s*|\s+(?:that|"
               r"which|to|with|where it|it should|and it)\s+(?:does|do|will|should|goes)?\s*"
               r"[:,]?\s*)(?P<steps>.+)$"),
]
_CREATE_EMPTY = re.compile(r"^(?:make|create|add|set up|save|build|new)(?: me)?(?: a| an| the)?"
                           r"(?: new)? routine(?: (?:called|named) (?P<name>.+))?$")

_OKS = r"(?:yes|yeah|yep|yup|haan|han|ha|sure|ok|okay|please)"
# Yes to a test run ("keep it" = save it).
_YES = re.compile(rf"^(?:{_OKS}\s*)*(?:save it|save that|save|keep it|keep that|do it|"
                  rf"go ahead|yes|yeah|yep|haan|sure|ok|okay)(?: please)?$")
# Yes to "Delete the X routine?" ("keep it" there means no).
_DEL_YES = re.compile(rf"^(?:{_OKS}\s*)*(?:delete it|delete|remove it|do it|go ahead|yes|yeah|"
                      rf"yep|haan|sure|ok|okay)(?: please)?$")
_NO = re.compile(r"^(?:no|nope|nah|nahi|na|don't|dont|cancel|drop it|forget it|"
                 r"don't save it|dont save it|don't delete it|dont delete it|keep it|leave it)"
                 r"(?: thanks| please)?$")


def _is_yes(t: str) -> bool:
    with _lock:
        deleting = bool(_del_pending) and not _draft
    return bool((_DEL_YES if deleting else _YES).match(t))

_LEAVING = [
    re.compile(r"^(?:i'm|im|i am) (?:leaving|heading out|going out|stepping out|off out)"
               r"(?: now)?(?: for (?:a bit|a while|the day|some time|now|an hour|work|college|"
               r"class|dinner|lunch|the night))?$"),
    re.compile(r"^(?:heading out|leaving now|going out|going out now|stepping out|"
               r"i'm off now|im off now)$"),
    re.compile(r"^(?:main |mai |me )?(?:bahar )?(?:ja raha|jaa raha|nikal raha|ja rahi|"
               r"nikal rahi) (?:hoon|hu|hun|hoo)$"),
]
_AWAY_ON = re.compile(r"^(?:turn on |switch on |start |enable |activate |go into |put )?"
                      r"(?:the )?away mode(?: on)?$")
_STUDY = [
    re.compile(rf"^(?:start|begin|turn on|enable|activate|switch on|enter|go into|put me in"
               rf"(?: the)?)?(?: the| a| my)? ?(?:study|focus|padhai) (?:mode|session)(?: on)?"
               rf"(?: for (?P<dur>{timers.DUR}))?$"),
    re.compile(rf"^(?:let's|lets|time to|start) study(?:ing)?(?: for (?P<dur>{timers.DUR}))?$"),
]
_STUDY_STOP = [
    re.compile(r"^(?:stop|end|exit|turn off|switch off|cancel|finish|quit|leave|disable) "
               r"(?:the |my )?(?:study|focus|padhai) (?:mode|session)$"),
    re.compile(r"^(?:study|focus) mode off$"),
    re.compile(r"^(?:i'm|im|i am) done studying$"),
]
_GOODNIGHT = re.compile(r"^(?:good ?night|gn|night night|shubh ratri)$")

_LIST = re.compile(r"^(?:what|which) routines (?:do i have|have i got|are there|did i make|"
                   r"have i made)$|^(?:list|show|show me|tell me)(?: all)?(?: of)? my routines$"
                   r"|^what are my routines$|^my routines$")
_ORD = {"first": 1, "1st": 1, "second": 2, "2nd": 2, "third": 3, "3rd": 3, "fourth": 4,
        "4th": 4, "fifth": 5, "5th": 5, "sixth": 6, "6th": 6, "seventh": 7, "7th": 7,
        "eighth": 8, "8th": 8, "one": 1, "two": 2, "three": 3, "four": 4, "five": 5,
        "six": 6, "seven": 7, "eight": 8}


def _name_rx() -> str | None:
    ns = names()
    if not ns:
        return None
    return "|".join(re.escape(n) for n in sorted(ns, key=len, reverse=True))


def _routine_in(words: str) -> str | None:
    n = _clean_name(words)
    return n if n in names() else None


def _ord(word: str) -> int | None:
    w = (word or "").strip()
    if w.isdigit():
        return int(w)
    if w == "last":
        return -1
    return _ORD.get(w)


def _match(text: str) -> tuple[str, dict] | None:
    keep = _keep(text)
    t = _norm(text)
    if not t:
        return None
    # answers to a test run / a delete question
    if waiting():
        if _is_yes(t):
            return "routine", {"op": "answer", "yes": True}
        if _NO.match(t):
            return "routine", {"op": "answer", "yes": False}
    # making one
    for rx in _CREATE:
        m = rx.match(keep)
        if m:
            name = _clean_name(m["name"])
            steps = split_steps(m["steps"])
            if re.match(r"^(?:i mean|i meant|that means|it means|that is|i'm talking about|"
                        r"i am talking about|mera matlab|matlab)\b", m["steps"].strip(" ,:")):
                # "When I say the projector, I mean screen 3" names a thing, it isn't a
                # routine (2026-11-24 audit made "projector" a routine): Claude
                # remembers it.
                continue
            if re.search(r" (?:open|play|close|start|launch|pause|mute|set|turn|switch|put) \w", name):
                # "When I say work mode open Notion, Spotify and Chrome" lost its first step (2026-12-25).
                continue
            if name and steps and len(name.split()) <= 5:
                return "routine", {"op": "create", "name": name, "steps": steps}
    m = _CREATE_EMPTY.match(t)
    if m:
        return "routine", {"op": "create", "name": _clean_name(m["name"] or ""), "steps": []}
    # built in
    if any(rx.match(t) for rx in _LEAVING):
        return "routine", {"op": "leaving"}
    if _AWAY_ON.match(t):
        return "away", {"op": "on"}
    for rx in _STUDY_STOP:
        if rx.match(t):
            return "routine", {"op": "study_stop"}
    for rx in _STUDY:
        m = rx.match(t)
        if m:
            args = {"op": "study"}
            secs = timers.parse_duration(m["dur"]) if m["dur"] else None
            if secs:
                args["minutes"] = max(1, round(secs / 60))
            return "routine", args
    if _GOODNIGHT.match(t):
        return "routine", {"op": "goodnight"}
    if _LIST.match(t):
        return "routine", {"op": "list"}
    if routineclock.skips(t):
        return "routine", {"op": "skip"}
    if not getattr(_running, "on", False) and (got := routineclock.match(t)):
        return got
    # A step never starts a routine (_check_step), so its words mean what they meant when it was
    # checked: "launch notion" inside the routine "notion" called itself without end (2026-12-25).
    nrx = None if getattr(_running, "on", False) else _name_rx()
    if nrx is None:
        return None
    r = rf"(?:the )?(?P<name>{nrx})(?: routine)?"
    m = re.match(rf"^(?:(?:start|run|do|begin|kick off|activate|trigger|launch)(?: the| my)? |"
                 rf"(?:it's|its|it is) )?{r}(?: now)?$", t)
    if m:
        return "routine", {"op": "run", "name": m["name"]}
    m = re.match(rf"^(?:what does|what will) {r} do$", t) or \
        re.match(rf"^(?:what's|whats|what is) in {r}$", t) or \
        re.match(rf"^(?:show|show me|read|tell me) (?:the |my )?(?P<name>{nrx}) routine$", t) or \
        re.match(rf"^what is the (?P<name>{nrx}) routine$", t)
    if m:
        return "routine", {"op": "show", "name": m["name"]}
    m = re.match(rf"^(?:delete|remove|forget|erase|get rid of|scrap) (?:the |my )?"
                 rf"(?P<name>{nrx}) routine$|^(?:delete|remove|forget|erase|get rid of) "
                 rf"(?:the |my )?routine (?:called |named )?(?P<n2>{nrx})$", t)
    if m:
        return "routine", {"op": "delete", "name": m["name"] or m["n2"]}
    m = re.match(rf"^(?:remove|delete|drop|take out|cut) (?:the )?(?:(?P<o>\w+) step|step "
                 rf"(?:number )?(?P<o2>\w+)) (?:from|of|in) {r}$", t)
    if m:
        idx = _ord(m["o"] or m["o2"])
        if idx:
            return "routine", {"op": "remove_step", "name": m["name"], "index": idx}
    m = re.match(rf"^(?:remove|delete|drop|take out|cut) (?P<step>.+?) (?:from|of|in) {r}$", t)
    if m:
        return "routine", {"op": "remove_step", "name": m["name"], "step": m["step"]}
    mk = re.match(rf"^(?:add|also add|put|append) (?P<step>.+?) (?:to|in|into|at the end of) "
                  rf"{r}$", keep)
    if mk and _routine_in(mk["name"]):
        return "routine", {"op": "add_step", "name": _routine_in(mk["name"]),
                           "step": mk["step"].strip(" ,.")}
    return None


# Ops that change something big: when a second hearing exists it must say the same.
_ONLY_IF_SAME = ("leaving", "goodnight", "on", "run", "study", "create", "delete", "schedule", "unschedule")


def match(text: str, alt: str | None = None) -> tuple[str, dict] | None:
    """Fixed-phrase routing for routine requests (rule 27: whole, clear requests only).
    "..., allowed allowed" said with a routine's name is kept as args["pre_allowed"] (the
    app strips it first and should set the same from meta["pre_allowed"])."""
    from .agent import allowed_ahead
    pre = False
    rest = allowed_ahead(text)
    if rest:
        text, pre = rest, True
        alt = allowed_ahead(alt) or alt
    got = _match(text)
    if got is None:
        return None
    if alt and alt.strip() and got[1].get("op") in _ONLY_IF_SAME and "say" not in got[1]:
        other = _match(alt)
        if other is None or other[0] != got[0] or other[1].get("op") != got[1].get("op"):
            return None           # the other hearing says something else: do nothing
    if pre and got[0] == "routine" and got[1].get("op") == "run":
        got[1]["pre_allowed"] = True
    return got


def asks(text: str) -> tuple[str, dict] | None:
    """After Claude's "I can't" / question for the same words: the same phrases."""
    return _match(text)


# ---- waiting for his answer ------------------------------------------------------------

def waiting() -> bool:
    """A test run or a "Delete ...?" is waiting for his answer (the app sends the next
    words to `answer()` first)."""
    within = float(_cfg.get("answer_within_s", 60))
    now = _clock()
    with _lock:
        return bool((_draft and now - _draft["at"] <= within) or
                    (_del_pending and now - _del_pending["at"] <= within))


def answer(text: str) -> tuple[str, dict] | None:
    """His reply while `waiting()`: ("routine", {"op": "answer", "yes": bool}). Other words
    are no reply: the question is dropped (never saved or deleted) and None lets them run as
    the command they are (2026-12-25: "close popcorn" was taken for a "no")."""
    if not waiting():
        return None
    t = _norm(text)
    yes = _is_yes(t)
    if not yes and not _NO.match(t):
        drop_question()
        return None
    return "routine", {"op": "answer", "yes": yes}


def drop_question() -> None:
    global _draft, _del_pending
    with _lock:
        _draft, _del_pending = None, None


def _answer(yes: bool) -> str:
    global _draft, _del_pending
    with _lock:
        draft, dele = _draft, _del_pending
        _draft, _del_pending = None, None
    if not waiting_ok(draft) and not waiting_ok(dele):
        return "There's nothing waiting for an answer."
    if dele and waiting_ok(dele):
        name = dele["name"]
        if not yes:
            return f"Kept {name}."
        with _lock:
            gone = _store["routines"].pop(name, None)
        _save()
        if not gone:
            return f"There's no routine called {name}."
        return f"Deleted the {name} routine" + (" and its schedule." if routineclock.forget(name) else ".")
    name = draft["name"]
    if not yes:
        return f"Didn't save {name}."
    with _lock:
        _store["routines"][name] = {"steps": list(draft["steps"]),
                                   "made": datetime.now().isoformat(timespec="seconds")}
    _save()
    return f"Saved. Say '{name}' to run it."


def waiting_ok(p: dict | None) -> bool:
    return bool(p) and _clock() - p["at"] <= float(_cfg.get("answer_within_s", 60))


# ---- checking steps --------------------------------------------------------------------

def _check_step(step: str, seen: list | None = None) -> str | None:
    """None when the step can run; else what is wrong (shown to him). seen: gets what was decided."""
    from .agent import hard_request
    hard = hard_request(step)
    if hard:
        return f"that's something I never do ({hard})"
    if _hooks is None or getattr(_hooks, "decide", None) is None:
        return "I can't check steps right now"
    try:
        got = _hooks.decide(step)
    except Exception as e:
        return str(e).strip() or "I can't tell what to do"
    name = got[0] if got else None
    if seen is not None and got:
        seen.append(got)
    if not name or name in ("answer", "ask", "none", "ignore"):
        why = ""
        if got and isinstance(got[1], dict):
            why = str(got[1].get("text") or got[1].get("question") or "").strip()
        return why.rstrip(".") if why else "I can't tell what to do"
    if name in ACTIONS:
        return "a routine can't start another routine"
    if name == "jarvis_shutdown":
        return "a routine can't shut me down"
    return None


def _bad_name(name: str) -> str | None:
    if not name:
        return "What should the routine be called?"
    if name in _RESERVED or name in {_clean_name(v) for v in BUILT_IN.values()}:
        return f"'{name}' is taken by one of my own commands. Pick another name."
    if len(name.split()) > 5:
        return "That name is too long. Pick a name of a few words."
    try:
        from . import commands
        if commands.match(name, "rules") is not None or timers._match(name) is not None:
            return f"'{name}' is already a command. Pick another name."
    except Exception:
        pass
    return None


def _test_run(name: str, steps: list[str]) -> object:
    from .tools import Question
    global _draft, _del_pending
    bad = _bad_name(name)
    if bad:
        return bad
    if not steps:
        return (f"Tell me the steps too, like: 'make a routine called {name or 'movie time'}: "
                "pause Spotify, open Netflix'.")
    most = int(_cfg.get("max_steps", 8))
    if len(steps) > most:
        return f"A routine can have up to {most} steps; that was {len(steps)}."
    problems = []
    for i, s in enumerate(steps, 1):
        why = _check_step(s)
        if why:
            problems.append(f"Step {i}, '{s}': {why}.")
    if problems:
        return "\n".join([f"I didn't save {name}:"] + problems +
                         ["Say the routine again with that step changed."])
    replaces = name in names()
    with _lock:
        _draft = {"name": name, "steps": list(steps), "at": _clock(), "replaces": replaces}
        _del_pending = None
    lines = [f"{_title(name)} will:"] + [f"{i}. {_sentence(s)}" for i, s in enumerate(steps, 1)]
    if replaces:
        lines.append(f"This replaces your old {name}.")
    lines.append("Say 'save it' to keep it.")
    return Question("\n".join(lines))


# ---- running -------------------------------------------------------------------------------

def _cancelled() -> bool:
    fn = getattr(_hooks, "cancelled", None)
    try:
        return bool(fn()) if fn else False
    except Exception:
        return False


def _run_step(step: str) -> object:
    _running.on = True
    try:
        return _hooks.run_command(step, source="routine")
    finally:
        _running.on = False


def run(name: str, pre_allowed: bool = False, done: int = 0, oks: int = 0, free: bool = True, steps: list | None = None) -> object:
    """Run a saved routine, step by step through the normal pipeline. done, oks, steps: it goes on after these, as it was
    when he started it. free False: what can't be taken back asks by itself, his "allowed" isn't for it any more."""
    from .agent import hard_request, is_refusal
    from .tools import Confirm, Question
    steps = steps_of(name) if steps is None else steps
    if not steps:
        return f"There's no routine called {name}."
    if _hooks is None:
        return "Routines can't run right now."
    most = int(_cfg.get("allowed_max", 4))
    lines = [f"{_title(name)}:"]
    for i, step in enumerate(steps[done:], done + 1):
        if _cancelled():
            lines.append("Stopped.")
            break
        if hard_request(step):
            lines.append(f"{i}. {_title(step)}: refused, that's something I never do.")
            break
        try:
            r = _run_step(step)
        except Exception as e:
            lines.append(f"{i}. {_title(step)}: failed ({str(e).strip() or 'error'}).")
            break
        while isinstance(r, Confirm):
            if pre_allowed and oks < most:
                oks += 1
                if not free and not r.kind.startswith("close") and r.kind != "task":
                    did, c = [], r
                    return Question(c.question, name=_title(name), step=c, go=lambda c=c, did=did: (did.append(1), c.resume())[1],
                                    gone=lambda did=did: bool(did), rest=lambda _=False, i=i, oks=oks: run(name, True, i, oks, False, steps))
                try:
                    closing = getattr(_hooks, "closing", None) if r.kind.startswith("close") else None
                    r = closing(r) if closing else r.resume()
                    if closing and isinstance(r, Question):      # his "allowed" was for the closing, not for the loss
                        if steps[i:]:
                            r.name, r.rest = _title(name), lambda free=False, i=i, oks=oks: run(name, True, i, oks, free, steps)
                        return r
                except Exception as e:
                    r = f"failed ({str(e).strip() or 'error'})"
            else:
                why = "it needs 'allowed, allowed'" if not pre_allowed else \
                    f"'allowed, allowed' covers {most} steps at most"
                lines.append(f"{i}. {_title(step)}: not done, {why} ({r.question.rstrip('?')}"
                             f"?). Say '{name}, allowed allowed' to run it all.")
                return "\n".join(lines)
        if isinstance(r, Question):
            lines.append(f"{i}. {_title(step)}: stopped, it asked: {r.text}")
            break
        text = str(r).strip() if r else "done"
        lines.append(f"{i}. {_title(step)}: {text.rstrip('.')}.")
        if is_refusal(text):
            break
    return "\n".join(lines)


# ---- the built-in routines -------------------------------------------------------------

def _paused_line(paused: list[str]) -> str:
    return ("Paused " + ", ".join(paused) + ".") if paused else "Nothing was playing."


def leaving() -> str:
    lines = [_paused_line(_pause_media("all"))]
    nxt = _next_event()
    if nxt:
        lines.append(nxt)
    lines.append(away_on())
    return "\n".join(lines)


def goodnight() -> str:
    lines = ["Goodnight.", _paused_line(_pause_media("all"))]
    vol = int(_cfg.get("goodnight_volume", 20))
    if _hooks is not None:
        try:
            r = _hooks.run_command(f"set PC volume to {vol}", source="routine")
            lines.append(str(r).strip() if r and isinstance(r, str) else f"PC volume {vol}%.")
        except Exception as e:
            lines.append(f"I couldn't set the volume ({str(e).strip() or 'error'}).")
    tom = _tomorrow_event()
    if tom:
        lines.append(tom)
    return "\n".join(lines)


_DISTRACT = re.compile(r"youtube|netflix|prime ?video|jiohotstar|hotstar", re.I)
_BROWSER_TITLE = re.compile(r"(?:brave|chrome|edge|firefox|opera)\s*$", re.I)


def distracting(title: str) -> bool:
    """Is the front window YouTube / Netflix / Prime Video / JioHotstar (a browser tab
    or the app)?"""
    t = (title or "").strip()
    if not t:
        return False
    if _BROWSER_TITLE.search(t) or whichbrowser.bare(t) != t:
        return bool(_DISTRACT.search(t))
    return bool(re.fullmatch(r"(?:netflix|prime video|jiohotstar|hotstar|youtube)", t, re.I))


def study_left() -> float | None:
    if not _study.get("on"):
        return None
    for t in timers.active():
        if t["id"] == _study.get("timer_id"):
            return max(0.0, t["end"] - _clock())
    return None


def _watch_study() -> None:
    global _study_thread
    _study_stop.clear()
    _study_thread = threading.Thread(target=_study_watch, daemon=True, name="jarvis-study")
    _study_thread.start()


def study_start(minutes: int | None = None) -> str:
    if not timers.enabled():
        return "Timers are off, so study mode can't start."
    left = study_left()
    if left is not None:
        return f"Study mode is already on: {timers.dur_text(left, exact=False)} left."
    minutes = int(minutes or _cfg.get("study_minutes", 50))
    try:
        t = timers.add(minutes * 60, name="study mode", kind="study")
    except ValueError as e:
        return str(e)
    _study.clear()
    _study.update(on=True, timer_id=t["id"], start=_clock(), minutes=minutes, nudged=False)
    lines = [f"Study mode on for {timers.dur_text(minutes * 60)} (until "
             f"{timers.clock_text(t['end'])})."]
    paused = _pause_media("videos")
    if paused:
        lines.append(_paused_line(paused))
    pl = str(_cfg.get("study_playlist") or "").strip()
    if pl and _hooks is not None:
        for cmd in (f"play {pl} on Spotify",
                    f"set Spotify volume to {int(_cfg.get('study_volume', 30))}"):
            try:
                _hooks.run_command(cmd, source="routine")
            except Exception:
                log.warning("routines: study step %r failed", cmd, exc_info=True)
        lines.append(f"Playing {pl} on Spotify.")
    lines.append("I'll nudge you once if YouTube or Netflix comes up.")
    _watch_study()
    return "\n".join(lines)


def study_check() -> bool:
    """One look at the front window; True when it nudged. (The watcher calls it; tests
    call it directly.)"""
    if not _study.get("on") or _study.get("nudged"):
        return False
    left = study_left()
    if left is None:
        _study["on"] = False                # its timer was cancelled ("cancel all timers")
        return False
    if not distracting(_front_title()):
        return False
    _study["nudged"] = True
    text = f"Study mode: {timers.dur_text(left, exact=False)} left."
    if _hooks is not None:
        try:
            _hooks.show(text, status="Study mode", color="orange")
        except Exception:
            log.exception("routines: couldn't show the study nudge")
    return True


def _study_watch() -> None:
    every = float(_cfg.get("study_check_s", 3.0))
    while not _study_stop.wait(every):
        if not _study.get("on") or _study.get("nudged"):
            return
        try:
            study_check()
        except Exception:
            log.exception("routines: study check failed")


def study_stop() -> str:
    global _study_thread
    if not _study.get("on"):
        return "Study mode isn't on."
    tid = _study.get("timer_id")
    spent = _clock() - float(_study.get("start") or _clock())
    if tid:
        timers.cancel_id(tid)
    _study["on"] = False
    _study_stop.set()
    t, _study_thread = _study_thread, None
    if t is not None and t.is_alive() and t is not threading.current_thread():
        t.join(1.0)
    return f"Study mode off after {timers.dur_text(spent, exact=False)}."


def _timer_ended(t: dict) -> None:
    if t.get("kind") == "study" and t.get("id") == _study.get("timer_id"):
        _study["on"] = False
        _study_stop.set()


# ---- plans --------------------------------------------------------------------------------

def _list_text() -> str:
    ns = names()
    lines = []
    if ns:
        lines.append("Your routines: " + ", ".join(
            f"{n} ({len(steps_of(n))} step{'s' if len(steps_of(n)) != 1 else ''})"
            for n in ns) + ".")
    else:
        lines.append("You have no routines of your own yet.")
    lines.append("Built in: I'm leaving, study mode, goodnight.")
    return "\n".join(lines)


def _show_text(name: str) -> str:
    builtin = {"leaving": "I'm leaving pauses everything, shows your next event, then "
                          "ignores 'Hey Jarvis' until you touch the keyboard or mouse.",
               "study": "Study mode starts a timer, pauses videos and nudges you once if "
                        "YouTube or Netflix comes up.",
               "goodnight": "Goodnight pauses media, turns the PC volume down and shows "
                            "tomorrow's first event."}
    for k, v in BUILT_IN.items():
        if _clean_name(name) == _clean_name(v):
            return builtin[k]
    steps = steps_of(name)
    if not steps:
        return f"There's no routine called {name}."
    return "\n".join([f"{_title(name)} does:"] +
                     [f"{i}. {_sentence(s)}" for i, s in enumerate(steps, 1)])


def _add_step(name: str, step: str) -> str:
    steps = steps_of(name)
    if not steps:
        return f"There's no routine called {name}."
    step = step.strip(" ,.")
    if not step:
        return "What should I add?"
    if len(steps) >= int(_cfg.get("max_steps", 8)):
        return f"{_title(name)} already has {len(steps)} steps, the most a routine can have."
    why = _check_step(step)
    if why:
        return f"I didn't add '{step}': {why}."
    with _lock:
        _store["routines"][name]["steps"].append(step)
        n = len(_store["routines"][name]["steps"])
    _save()
    return f"Added to {name}: {n}. {_sentence(step)}"


def _remove_step(name: str, index: int | None, step: str = "") -> str:
    steps = steps_of(name)
    if not steps:
        return f"There's no routine called {name}."
    if index is None or index == 0:
        want = _norm(step)
        hits = [i for i, s in enumerate(steps) if want and (want in _norm(s) or
                                                         _norm(s) in want)]
        if not hits:
            return f"{_title(name)} has no step like '{step}'."
        i = hits[0]
    else:
        i = len(steps) - 1 if index == -1 else index - 1
        if not 0 <= i < len(steps):
            return f"{_title(name)} has {len(steps)} step{'s' if len(steps) != 1 else ''}."
    if len(steps) == 1:
        return (f"That's the only step. Say 'delete the {name} routine' to remove the "
                "whole routine.")
    with _lock:
        gone = _store["routines"][name]["steps"].pop(i)
        left = list(_store["routines"][name]["steps"])
    _save()
    return "\n".join([f"Removed '{gone}' from {name}. Now:"] +
                     [f"{k}. {_sentence(s)}" for k, s in enumerate(left, 1)])


def _ask_delete(name: str) -> object:
    from .tools import Question
    global _del_pending, _draft
    if name not in names():
        return f"There's no routine called {name}."
    with _lock:
        _del_pending, _draft = {"name": name, "at": _clock()}, None
    return Question(f"Delete the {name} routine? Say yes or no.")


def plan(name: str, args: dict | None = None):
    """A tools.Plan for "routine" / "away"; None for every other action."""
    if name not in ACTIONS:
        return None
    from .tools import Plan, ToolError
    a = dict(args or {})
    op = str(a.get("op") or "").lower()
    rname = _clean_name(a.get("name") or "")
    off = "Routines are off."

    if name == "away":
        if op in ("on", ""):
            return Plan("Away mode", lambda: away_on() if _on else off)
        if op == "off":
            return Plan("Away mode off", lambda: (away_off() or "Away mode was off.")
                        if _on else off)
        raise ToolError("Away mode is on or off.")

    def guard(fn):
        return lambda: fn() if _on else off

    if op == "answer":
        yes = bool(a.get("yes"))
        return Plan("Routine  ·  answer", guard(lambda: _answer(yes)))
    if op == "create":
        steps = [str(s).strip() for s in a.get("steps") or [] if str(s).strip()]
        if len(steps) == 1:
            steps = split_steps(steps[0]) or steps
        return Plan(f"Routine  ·  test run  ·  {rname or 'new'}",
                    guard(lambda: _test_run(rname, steps)))
    if op == "run":
        if not rname:
            raise ToolError("Which routine?")
        pre = bool(a.get("pre_allowed"))
        return Plan(f"Routine  ·  {rname}", guard(lambda: run(rname, pre)))
    if op == "add_step":
        return Plan(f"Routine  ·  {rname}  ·  add a step",
                    guard(lambda: _add_step(rname, str(a.get("step") or ""))))
    if op == "remove_step":
        try:
            idx = int(a["index"]) if a.get("index") is not None else None
        except (TypeError, ValueError):
            idx = None
        return Plan(f"Routine  ·  {rname}  ·  remove a step",
                    guard(lambda: _remove_step(rname, idx, str(a.get("step") or ""))))
    if op == "delete":
        return Plan(f"Routine  ·  delete {rname}", guard(lambda: _ask_delete(rname)))
    if op == "list":
        return Plan("Routines", guard(_list_text))
    if op == "show":
        return Plan(f"Routine  ·  {rname}", guard(lambda: _show_text(rname)))
    if op in ("schedule", "unschedule") and a.get("say"):
        return Plan("Routine  ·  schedule", guard(lambda: str(a["say"])))
    if op == "schedule":
        return Plan(f"Routine  ·  schedule {rname}", guard(lambda: routineclock.schedule(
            rname, float(a.get("at_ts") or 0), str(a.get("repeat") or ""), str(a.get("at") or ""))))
    if op == "unschedule":
        return Plan(f"Routine  ·  unschedule {rname}", guard(lambda: routineclock.unschedule(
            rname, list(a.get("days") or []), str(a.get("at") or ""))))
    if op == "scheduled":
        return Plan("Scheduled routines", guard(routineclock.list_text))
    if op == "skip":
        return Plan("Routine  ·  skip", guard(routineclock.skip))
    if op == "leaving":
        return Plan("Routine  ·  I'm leaving", guard(leaving))
    if op == "study":
        mins = a.get("minutes")
        try:
            mins = int(mins) if mins else None
        except (TypeError, ValueError):
            mins = None
        return Plan("Routine  ·  study mode", guard(lambda: study_start(mins)))
    if op == "study_stop":
        return Plan("Routine  ·  stop study mode", guard(study_stop))
    if op == "goodnight":
        return Plan("Routine  ·  goodnight", guard(goodnight))
    raise ToolError("I don't know that routine command.")
