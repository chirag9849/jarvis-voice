"""Timers and same-day reminders in the box (design note, item 2).

"Set a 25 minute timer", "a 10 minute timer called pasta", "timer for 90 seconds",
"how long is left on the pasta timer", "cancel all timers", "remind me at 6 to call mom",
"remind me in 20 minutes to check the oven", "25 minute ka timer lagao".

A reminder for a later day ("remind me tomorrow at 6 to ...", "on Friday") is not a timer:
`match()` gives the Guardian's `add_task` (jarvis/guardian.py, which asks "allowed,
allowed" first).

When one ends there is no chime and no Windows notification (rule 7: his notifications
are off for good). An orange box shows on the active screen and stays until his own key
press or click: `hooks.show_until_input(text, status="Timer", color="orange")`.
- A GPU game running (`hooks.is_gaming()`): the box may not show over a full-screen game,
  so it waits and shows when the game ends (checked every `game_check_s`), saying how late.
- Jarvis busy with a command (`hooks.busy()`): shown right after (checked every second).

Saved in `FILE` (data/timers.json), so timers survive a restart of Jarvis; one that ended
while Jarvis was off is shown once at the next start ("While I was off, your pasta timer
ended at 5:42 pm."). Waiting boxes are saved too, so a restart never loses one.

One waker thread (`start(hooks)` / `stop()`): it sleeps until the next end (at most 60 s
at a time, so a changed PC clock is noticed) and is woken on every change; no polling
while nothing is due. Nothing runs after "shut down" (a design rule): `stop()`.

Off until `enable()` (app._startup). Tests pass a fake clock, a temp FILE and fake hooks.
Times are the PC clock's (IST), 12-hour ("5:42 pm").
"""
from __future__ import annotations

import json
import logging
import math
import re
import threading
import time
import uuid
from datetime import datetime, timedelta, tzinfo
from pathlib import Path
from typing import Callable

from .config import DATA_DIR

log = logging.getLogger("jarvis.timers")

ACTIONS = frozenset({"timer"})
FILE = DATA_DIR / "timers.json"

DEFAULTS = {
    "enabled": True,
    # Longest timer or same-day reminder. Anything later is a Guardian task.
    "max_hours": 24,
    # Most timers and reminders at once.
    "max_timers": 20,
    # While a GPU game runs, how often to check whether it ended (a waiting box only).
    "game_check_s": 5.0,
    # While Jarvis is busy with a command, how often to check (a waiting box only).
    "busy_check_s": 1.0,
    # A box shown this much after its end says how late it is.
    "late_note_s": 90,
}

# The tool Claude sees (the coordinator adds it to tools.py's specs).
TOOL_SPEC = {
    "name": "timer",
    "description": ("Timers and same-day reminders shown in the box. op: set (seconds, "
                    "optional name), left (optional name), cancel (optional name, or "
                    "all=true), remind (text plus seconds from now, or at = 'HH:MM' 24-hour "
                    "today). A reminder for another day is add_task, not this."),
    "input_schema": {
        "type": "object",
        "properties": {
            "op": {"type": "string", "enum": ["set", "left", "cancel", "remind"]},
            "seconds": {"type": "integer"},
            "name": {"type": "string"},
            "at": {"type": "string"},
            "text": {"type": "string"},
            "all": {"type": "boolean"},
        },
        "required": ["op"],
    },
}

COMMANDS = [
    {"bucket": "timers", "action": "timer",
     "say": ["set a 25 minute timer", "a 10 minute timer called pasta",
             "timer for 90 seconds", "25 minute ka timer lagao"],
     "does": "Starts a timer. When it ends, an orange box stays until you touch the "
             "keyboard or mouse.",
     "notes": ["no sound, box only", "several at once", "survives a restart of Jarvis",
               "Hindi works"]},
    {"bucket": "timers", "action": "timer",
     "say": ["how much time is left", "how long is left on the pasta timer",
             "check my timers", "kitna time bacha hai"],
     "does": "Says how long each timer and reminder has left.",
     "notes": ["Hindi works"]},
    {"bucket": "timers", "action": "timer",
     "say": ["cancel the timer", "cancel the pasta timer", "cancel all timers",
             "timer band karo"],
     "does": "Cancels one timer or reminder, or all of them.",
     "notes": ["Hindi works"]},
    {"bucket": "timers", "action": "timer",
     "say": ["remind me at 6 to call mom", "remind me in 20 minutes to check the oven",
             "set a reminder for 5:30 to leave"],
     "does": "A reminder later today, shown in an orange box at that time. 'At 6' means "
             "6 pm; say 'morning' for am.",
     "notes": ["today only: 'remind me tomorrow ...' adds a Guardian task instead",
               "no sound, box only"]},
]

_cfg: dict = dict(DEFAULTS)
_on = False
_clock: Callable[[], float] = time.time
_tz: tzinfo | None = None
_hooks = None

_lock = threading.RLock()
_timers: list[dict] = []          # {"id", "kind", "name", "text", "seconds", "start", "end"}
_pending: list[dict] = []         # boxes waiting to show: {"text", "end", "why", "offline"}
_ended: list[tuple[float, str]] = []   # (end, short line) for "while you were away"
_end_listeners: list[Callable[[dict], None]] = []

_wake = threading.Condition()
_thread: threading.Thread | None = None
_stop = threading.Event()


# ---- switching on and off ----------------------------------------------------------------

def enable(cfg: dict | None = None, clock: Callable[[], float] | None = None,
           tz: tzinfo | None = None, hooks=None) -> None:
    """Turn timers on (app._startup) and load the saved ones. cfg: [timers] overrides;
    clock: time.time stand-in (tests); tz: fixed time zone (tests; default the PC's)."""
    global _cfg, _on, _clock, _tz, _hooks
    _cfg = dict(DEFAULTS, **(cfg or {}))
    _on = bool(_cfg.get("enabled", True))
    _clock = clock or time.time
    _tz = tz
    if hooks is not None:
        _hooks = hooks
    with _lock:
        _timers.clear()
        _pending.clear()
        _ended.clear()
    if _on:
        _load()


def disable() -> None:
    """Back to off (tests): stops the thread, forgets everything in memory."""
    global _cfg, _on, _clock, _tz, _hooks
    stop()
    _cfg, _on, _clock, _tz, _hooks = dict(DEFAULTS), False, time.time, None, None
    with _lock:
        _timers.clear()
        _pending.clear()
        _ended.clear()
    _end_listeners.clear()


def enabled() -> bool:
    return _on


def on_end(fn: Callable[[dict], None]) -> None:
    """Call fn(timer) when a timer ends (jarvis.routines: study mode ends with its timer)."""
    if fn not in _end_listeners:
        _end_listeners.append(fn)


# ---- the file ------------------------------------------------------------------------------

def _load() -> None:
    try:
        data = json.loads(Path(FILE).read_text(encoding="utf-8"))
    except FileNotFoundError:
        return
    except Exception:
        log.warning("timers: couldn't read %s; starting empty", FILE, exc_info=True)
        return
    if not isinstance(data, dict):
        # Valid JSON of the wrong shape (hunt 2026-12-03): the module still starts.
        log.warning("timers: %s isn't a timers file; starting empty", FILE)
        return
    now = _clock()
    offline = []

    def items(key: str) -> list:
        v = data.get(key)
        return v if isinstance(v, list) else []
    with _lock:
        for t in items("timers"):
            try:
                t = {"id": str(t["id"]), "kind": str(t.get("kind") or "timer"),
                     "name": str(t.get("name") or ""), "text": str(t.get("text") or ""),
                     "seconds": int(t.get("seconds") or 0), "start": float(t["start"]),
                     "end": float(t["end"])}
                if not (math.isfinite(t["start"]) and math.isfinite(t["end"])):
                    continue
            except (KeyError, TypeError, ValueError, AttributeError, OverflowError):
                continue
            if t["end"] <= now:
                offline.append(t)
            else:
                _timers.append(t)
        for p in items("pending"):
            if isinstance(p, dict) and p.get("text"):
                try:
                    end = float(p.get("end") or now)
                except (TypeError, ValueError):
                    end = now
                if not math.isfinite(end):
                    end = now
                _pending.append({"text": str(p["text"]), "end": end,
                                 "why": str(p.get("why") or ""),
                                 "offline": bool(p.get("offline"))})
        for t in sorted(offline, key=lambda x: x["end"]):
            _pending.append({"text": offline_text(t, now), "end": t["end"], "why": "",
                             "offline": True})
            _ended.append((t["end"], short_line(t)))
        _timers.sort(key=lambda x: x["end"])
    if offline:
        _save()
        for t in offline:
            _tell_listeners(t)


def _save() -> None:
    if not _on:
        return
    with _lock:
        data = {"timers": list(_timers), "pending": list(_pending)}
    p = Path(FILE)
    try:
        p.parent.mkdir(parents=True, exist_ok=True)
        tmp = p.with_suffix(".tmp")
        tmp.write_text(json.dumps(data, indent=1, ensure_ascii=False), encoding="utf-8")
        tmp.replace(p)
    except Exception:
        log.warning("timers: couldn't save %s", FILE, exc_info=True)


# ---- words for times -------------------------------------------------------------------

def _dt(ts: float) -> datetime:
    return datetime.fromtimestamp(ts, tz=_tz) if _tz else \
        datetime.fromtimestamp(ts).astimezone()


def now_dt() -> datetime:
    return _dt(_clock())


def clock_text(ts: float) -> str:
    """5:42 pm (12-hour, the PC's time zone)."""
    d = _dt(ts)
    return f"{d.hour % 12 or 12}:{d.minute:02d} {'am' if d.hour < 12 else 'pm'}"


def _plural(n: int, word: str) -> str:
    return f"{n} {word}{'' if n == 1 else 's'}"


def dur_text(seconds: float, exact: bool = True) -> str:
    """"1 hour 30 minutes", "10 minutes", "6 minutes 20 seconds". exact False: no
    seconds once it is an hour or more."""
    s = max(0, int(round(seconds)))
    h, rest = divmod(s, 3600)
    m, sec = divmod(rest, 60)
    bits = []
    if h:
        bits.append(_plural(h, "hour"))
    if m:
        bits.append(_plural(m, "minute"))
    if sec and (exact or not h):
        bits.append(_plural(sec, "second"))
    return " ".join(bits) or "0 seconds"


def _day_words(ts: float, now: float) -> str:
    """"" for today, "yesterday", else "on Tue 18 Nov"."""
    d, n = _dt(ts).date(), _dt(now).date()
    if d == n:
        return ""
    if (n - d).days == 1:
        return "yesterday "
    return f"on {d:%a} {d.day} {d:%b} "


def _title(name: str) -> str:
    return name[:1].upper() + name[1:]


def end_text(t: dict) -> str:
    """The box line when it ends."""
    if t["kind"] == "reminder":
        return f"Reminder: {t['text']} ({clock_text(t['end'])})."
    if t["kind"] == "study":
        return f"Study mode is done ({dur_text(t['seconds'])}). Time for a break."
    if t["name"]:
        return f"{_title(t['name'])} timer is done ({dur_text(t['seconds'])})."
    return f"Timer is done ({dur_text(t['seconds'])})."


def short_line(t: dict) -> str:
    """For "while you were away": "your pasta timer ended at 5:42 pm"."""
    at = clock_text(t["end"])
    if t["kind"] == "reminder":
        return f"your reminder to {t['text']} was due at {at}"
    if t["kind"] == "study":
        return f"study mode ended at {at}"
    if t["name"]:
        return f"your {t['name']} timer ended at {at}"
    return f"your {dur_text(t['seconds'], exact=False)} timer ended at {at}"


def offline_text(t: dict, now: float) -> str:
    line = short_line(t)
    day = _day_words(t["end"], now)
    if day:
        # The last " at " is the time's: a reminder's own words may hold one ("look at
        # the oven"; it read "look yesterday at the oven", 2026-12-21).
        head, _, at = line.rpartition(" at ")
        line = f"{head} {day}at {at}"
    return f"While I was off, {line}."


def ended_since(ts: float) -> list[str]:
    """Short lines for timers that ended at or after ts (away mode's "welcome back")."""
    with _lock:
        return [line for end, line in _ended if end >= ts]


# ---- the timers --------------------------------------------------------------------------

def active() -> list[dict]:
    with _lock:
        return [dict(t) for t in sorted(_timers, key=lambda x: x["end"])]


def add(seconds: float, name: str = "", kind: str = "timer", text: str = "", most_days: int = 0) -> dict:
    """Start one. Raises ValueError with a box-ready message when it can't. most_days: control mode's
    reminders for another day may lie further ahead than max_hours."""
    if not _on:
        raise ValueError("Timers are off.")
    seconds = int(round(seconds))
    if seconds < 1:
        raise ValueError("How long should the timer be?")
    most = int(float(_cfg.get("max_hours", 24)) * 3600)
    if seconds > max(most, most_days * 86400):
        raise ValueError(f"Timers go up to {_plural(int(_cfg.get('max_hours', 24)), 'hour')}. "
                         "For later, ask me to add a task.")
    now = _clock()
    with _lock:
        if len(_timers) >= int(_cfg.get("max_timers", 20)):
            raise ValueError("That's too many timers at once. Cancel one first.")
        name = _clean_name(name)
        if name and kind == "timer":
            names = {x["name"] for x in _timers}
            if name in names:
                k = 2
                while f"{name} {k}" in names:
                    k += 1
                name = f"{name} {k}"
        t = {"id": uuid.uuid4().hex[:10], "kind": kind, "name": name, "text": text.strip(),
             "seconds": seconds, "start": now, "end": now + seconds}
        _timers.append(t)
        _timers.sort(key=lambda x: x["end"])
    _save()
    _poke()
    return dict(t)


def _clean_name(name: str) -> str:
    n = re.sub(r"\s+", " ", str(name or "")).strip(" .,").lower()
    n = re.sub(r"^(?:the|my|a|an)\s+", "", n)
    n = re.sub(r"\s+(?:timer|reminder)$", "", n)
    return "" if n in _NOT_NAMES else n


def _find(name: str, timers: list[dict]) -> list[dict]:
    n = _clean_name(name)
    if not n:
        return []
    exact = [t for t in timers if t["name"] == n or (t["kind"] == "reminder" and
                                                   t["text"].lower() == n)]
    if exact:
        return exact
    return [t for t in timers if (t["name"] and (n in t["name"] or t["name"] in n)) or
            (t["kind"] == "reminder" and n in t["text"].lower())]


def has_named(name: str) -> bool:
    with _lock:
        return bool(_find(name, _timers))


def _what(t: dict) -> str:
    if t["kind"] == "reminder":
        return f"Reminder to {t['text']}"
    if t["kind"] == "study":
        return "Study mode"
    return _title(t["name"]) if t["name"] else "Timer"


def left_text(name: str = "") -> str:
    now = _clock()
    with _lock:
        ts = sorted(_timers, key=lambda x: x["end"])
        if not ts:
            return "No timers running."
        if name:
            hits = _find(name, ts)
            if not hits:
                others = ", ".join(f"{_what(t).lower() if not t['name'] else t['name']}"
                                   for t in ts)
                return f"No timer called {_clean_name(name) or name}. Running: {others}."
            ts = hits
    lines = []
    for t in ts:
        left = math.ceil(max(0.0, t["end"] - now))
        if t["kind"] == "reminder":
            lines.append(f"{_what(t)}: at {clock_text(t['end'])}, in "
                         f"{dur_text(left, exact=False)}.")
        else:
            lines.append(f"{_what(t)}: {dur_text(left, exact=left < 3600)} left.")
    return "\n".join(lines)


def _ends_at(t: dict, at: str) -> bool:
    """Does this timer end at the clock time he said ("12:46", "12:46 pm")?"""
    m = re.fullmatch(r"(\d{1,2}):?(\d{2})(?: ?(am|pm))?", at)
    if not m:
        return False
    d = _dt(t["end"])
    return (int(m[1]) % 12 == d.hour % 12 and int(m[2]) == d.minute
            and (not m[3] or (m[3] == "am") == (d.hour < 12)))


def cancel(name: str = "", every: bool = False, at: str = "", seconds: int = 0) -> str:
    """Cancel one (by name, by the time it ends, by its length), the only one, or all; the
    box line."""
    with _lock:
        if not _timers:
            return "No timers running."
        if every:
            gone = list(_timers)
        elif name:
            gone = _find(name, _timers)
            if not gone:
                return f"No timer called {_clean_name(name) or name}."
            gone = gone[:1]
        elif at or seconds:
            # "Stop the 12:46 timer" / "cancel the 35 minute timer" (29 Nov 2026 12:43: it
            # became a to-do called "Stop the 12:46 timer").
            gone = [t for t in _timers if (_ends_at(t, at) if at else
                                           t["kind"] == "timer" and t["seconds"] == seconds)]
            if not gone:
                return (f"No timer ends at {at}." if at else
                        f"No timer of {dur_text(seconds)} is running.")
            gone = gone[:1]
        elif len(_timers) == 1:
            gone = list(_timers)
        else:
            names = ", ".join(_what(t).lower() if not t["name"] else t["name"]
                              for t in sorted(_timers, key=lambda x: x["end"]))
            return (f"You have {len(_timers)} running: {names}. Say which one, or "
                    "'cancel all timers'.")
        ids = {t["id"] for t in gone}
        _timers[:] = [t for t in _timers if t["id"] not in ids]
    _save()
    _poke()
    if len(gone) > 1:
        return f"Cancelled {len(gone)} timers."
    t = gone[0]
    if t["kind"] == "reminder":
        return f"Cancelled the reminder to {t['text']}."
    if t["kind"] == "study":
        return "Cancelled the study mode timer."
    return f"Cancelled the {t['name']} timer." if t["name"] else "Cancelled the timer."


def cancel_id(tid: str) -> bool:
    with _lock:
        before = len(_timers)
        _timers[:] = [t for t in _timers if t["id"] != tid]
        gone = len(_timers) != before
    if gone:
        _save()
        _poke()
    return gone


def put_back(records: list[dict]) -> None:
    """Cancelled ones again, each with its own id and end (control mode's undo). One whose time has
    come meanwhile ends at once, so that nothing is missed."""
    keys = ("id", "kind", "name", "text", "seconds", "start", "end")
    with _lock:
        there = {t["id"] for t in _timers}
        _timers.extend({k: r[k] for k in keys} for r in records if r["id"] not in there)
        _timers.sort(key=lambda x: x["end"])
    _save()
    _poke()


# ---- the waker -------------------------------------------------------------------------

def _tell_listeners(t: dict) -> None:
    for fn in list(_end_listeners):
        try:
            fn(dict(t))
        except Exception:
            log.exception("timers: an end listener failed")


def _hook(name: str, default=False):
    h = _hooks
    fn = getattr(h, name, None) if h is not None else None
    if fn is None:
        return default
    try:
        return fn()
    except Exception:
        log.debug("timers: hooks.%s failed", name, exc_info=True)
        return default


def tick() -> float | None:
    """Ends what is due and shows what may show now. Returns seconds until it should run
    again (None = nothing to wait for). The thread calls it; tests call it directly."""
    now = _clock()
    with _lock:
        due = [t for t in _timers if t["end"] <= now]
        if due:
            ids = {t["id"] for t in due}
            _timers[:] = [t for t in _timers if t["id"] not in ids]
            for t in due:
                _pending.append({"text": end_text(t), "end": t["end"], "why": "",
                                 "offline": False})
                _ended.append((t["end"], short_line(t)))
            del _ended[:-50]
    if due:
        _save()
        for t in due:
            _tell_listeners(t)
    wait = _flush(now)
    with _lock:
        nxt = min((t["end"] for t in _timers), default=None)
    left = None if nxt is None else max(0.0, nxt - now)
    if wait is None:
        return left
    return wait if left is None else min(wait, left)


SHOW_TRIES, SHOW_AGAIN_S = 20, 5.0       # a box that failed to show


def _flush(now: float) -> float | None:
    """Show the waiting boxes when nothing is in the way; else seconds to check again."""
    with _lock:
        if not _pending:
            return None
    if _hooks is None:
        return float(_cfg.get("busy_check_s", 1.0))
    if _hook("is_gaming"):
        with _lock:
            for p in _pending:
                p["why"] = p["why"] or "game"
        return float(_cfg.get("game_check_s", 5.0))
    if _hook("busy"):
        return float(_cfg.get("busy_check_s", 1.0))
    with _lock:
        items, _pending[:] = list(_pending), []
    lines = []
    for p in items:
        text = p["text"]
        late = now - p["end"]
        if not p.get("offline") and late >= float(_cfg.get("late_note_s", 90)):
            why = " during your game" if p.get("why") == "game" else ""
            text = (f"{text} It ended at {clock_text(p['end'])}{why}, "
                    f"{dur_text(late, exact=False)} ago.")
        lines.append(text)
    text = "\n".join(lines)
    try:
        _hooks.show_until_input(text, status="Timer", color="orange")
    except Exception:
        log.exception("timers: couldn't show %r", text)
        # Kept and tried again: the box is the only sign that a timer or reminder ended.
        again = [dict(p, tries=int(p.get("tries") or 0) + 1) for p in items]
        again = [p for p in again if p["tries"] < SHOW_TRIES]
        with _lock:
            _pending[:0] = again
        _save()
        return SHOW_AGAIN_S if again else None
    _save()
    return None


def _poke() -> None:
    with _wake:
        _wake.notify_all()


def _loop() -> None:
    while not _stop.is_set():
        try:
            delay = tick()
        except Exception:
            log.exception("timers: tick failed")
            delay = 5.0
        with _wake:
            if _stop.is_set():
                break
            # At most a minute at a time: a PC clock change or sleep is noticed.
            _wake.wait(60.0 if delay is None else min(max(delay, 0.05), 60.0))


def start(hooks=None) -> None:
    """Start the one waker thread (app._startup, after enable)."""
    global _thread, _hooks
    if hooks is not None:
        _hooks = hooks
    if not _on or (_thread is not None and _thread.is_alive()):
        return
    _stop.clear()
    _thread = threading.Thread(target=_loop, daemon=True, name="jarvis-timers")
    _thread.start()


def stop() -> None:
    """Stop the thread (shut down, rule 8). Returns within ~1 s."""
    global _thread
    _stop.set()
    _poke()
    t, _thread = _thread, None
    if t is not None and t.is_alive() and t is not threading.current_thread():
        t.join(1.0)


def running() -> bool:
    return _thread is not None and _thread.is_alive()


# ---- the words -------------------------------------------------------------------------

_ONES = {"one": 1, "two": 2, "three": 3, "four": 4, "five": 5, "six": 6, "seven": 7,
         "eight": 8, "nine": 9}
_TEENS = {"ten": 10, "eleven": 11, "twelve": 12, "thirteen": 13, "fourteen": 14,
          "fifteen": 15, "sixteen": 16, "seventeen": 17, "eighteen": 18, "nineteen": 19}
_TENS = {"twenty": 20, "thirty": 30, "forty": 40, "fifty": 50, "sixty": 60, "seventy": 70,
         "eighty": 80, "ninety": 90}
_SPECIAL = {"a": 1, "an": 1, "half": 0.5, "half a": 0.5, "half an": 0.5, "a couple of": 2,
            "couple of": 2, "a few": 3, "ek": 1, "do": 2, "teen": 3, "char": 4, "chaar": 4,
            "paanch": 5, "panch": 5, "das": 10, "pandrah": 15, "bees": 20, "pachees": 25,
            "tees": 30, "chalees": 40, "chalis": 40, "pachaas": 50, "pachas": 50,
            "dedh": 1.5, "dhai": 2.5, "aadha": 0.5, "aadhe": 0.5}


def _alt(words) -> str:
    return "|".join(sorted((re.escape(w) for w in words), key=len, reverse=True))


_NUM = (rf"(?:\d+(?:\.\d+)?|(?:{_alt(_TENS)})(?: (?:{_alt(_ONES)}))?|{_alt(_TEENS)}|"
        rf"{_alt(_ONES)}|{_alt(_SPECIAL)})")
_UNIT = (r"(?:seconds?|secs?|minutes?|mins?|minat|hours?|hrs?|ghante|ghanta|ghanton)")
_PIECE = rf"(?:{_NUM}(?: and a half)? {_UNIT}(?: and a half)?)"
_PIECE_G = re.compile(rf"(?P<n>{_NUM})(?P<h1> and a half)? (?P<u>{_UNIT})(?P<h2> and a half)?")
DUR = rf"(?:{_PIECE}(?:(?: and)? {_PIECE}){{0,2}})"


def _num_value(s: str) -> float | None:
    s = s.strip()
    if re.fullmatch(r"\d+(?:\.\d+)?", s):
        return float(s)
    if s in _SPECIAL:
        return float(_SPECIAL[s])
    if s in _ONES:
        return float(_ONES[s])
    if s in _TEENS:
        return float(_TEENS[s])
    parts = s.split()
    if parts and parts[0] in _TENS:
        return float(_TENS[parts[0]] + (_ONES.get(parts[1], 0) if len(parts) > 1 else 0))
    return None


def parse_duration(words: str) -> int | None:
    """"1 hour 30 minutes" -> 5400; "an hour and a half" -> 5400; None if none."""
    total, found = 0.0, False
    for m in _PIECE_G.finditer(words or ""):
        n = _num_value(m["n"])
        if n is None:
            continue
        if m["h1"] or m["h2"]:
            n += 0.5
        u = m["u"]
        mult = 1 if u.startswith("s") else 3600 if u.startswith(("h", "g")) else 60
        total += n * mult
        found = True
    return int(round(total)) if found and total > 0 else None


def _norm(text: str) -> str:
    """commands.normalize, keeping "1.5" and "6:30" and reading "p.m." as "pm"."""
    from .commands import normalize
    t = str(text or "")
    t = re.sub(r"(\d)\.(\d)", "\\1\u2024\\2", t)
    t = re.sub(r"(\d):(\d)", "\\1\u2236\\2", t)
    t = re.sub(r"\b([ap])\.\s?m\b\.?", r"\1m", t, flags=re.I)
    t = re.sub(r"(?<=[a-z0-9])-(?=[a-z0-9])", " ", t, flags=re.I)
    t = normalize(t).replace("\u2024", ".").replace("\u2236", ":")
    t = re.sub(r"\s+jarvis$", "", t).strip()
    return t


_NOT_NAMES = {"", "new", "quick", "short", "another", "countdown", "the", "a", "my", "this",
              "that", "current", "one", "all", "every", "both", "running", "active"}
_NAME = r"[a-z][a-z']*(?: [a-z][a-z']*){0,3}"
_SETV = (r"(?:set|start|put on|put|make|create|add|begin|run|give me|i need|i want|"
         r"can i get|could i get|get me)")
_ART = r"(?:a |an |one |another |the |my )?(?:new )?"

_SET = [
    re.compile(rf"^(?:{_SETV} )?(?:me )?(?:up )?{_ART}(?P<dur>{DUR}) (?:long )?(?:timer|reminder)"
               rf"(?: (?:called|named|for|labelled|labeled) (?P<name>{_NAME}))?$"),
    re.compile(rf"^(?:{_SETV} )?(?:me )?(?:up )?{_ART}timer (?:for|of|on) (?P<dur>{DUR})"
               rf"(?: (?:called|named|for) (?P<name>{_NAME}))?$"),
    re.compile(rf"^(?:{_SETV} )(?:me )?{_ART}(?P<name>{_NAME}) timer (?:for|of) (?P<dur>{DUR})$"),
    re.compile(rf"^(?:{_SETV} )?(?:me )?{_ART}timer (?:called|named|for) (?P<name>{_NAME}) "
               rf"(?:for|of) (?P<dur>{DUR})$"),
    re.compile(rf"^(?P<dur>{DUR}) (?:ka|ki|ke) timer(?: (?:laga|lagao|laga do|lagado|"
               rf"set karo|set kar do|chalu karo|chala do|start karo|start kar do|rakho|"
               rf"rakh do|lagana))?$"),
    re.compile(rf"^timer (?:laga|lagao|laga do|lagado|set karo|set kar do|start karo|"
               rf"chalu karo) (?P<dur>{DUR}) (?:ka|ki|ke)$"),
]

# A timer to a clock time ("set a 12:45 PM timer", 29 Nov 2026 12:11: "I can't set timers
# yet"). A bare "timer for 5:30" may mean minutes and seconds: it needs am / pm, "until" or
# "o'clock".
_AT = r"\d{1,2}(?::\d{2})?"
_SET_AT = [
    re.compile(rf"^(?:{_SETV} )?(?:me )?(?:up )?{_ART}(?P<at>{_AT} ?(?:am|pm)) timer$"),
    re.compile(rf"^(?:{_SETV} )?(?:me )?(?:up )?{_ART}timer (?:for|at|to|until|till) "
               rf"(?P<at>{_AT} ?(?:am|pm))$"),
    re.compile(rf"^(?:{_SETV} )?(?:me )?(?:up )?{_ART}timer (?:until|till) "
               rf"(?P<at>{_AT})(?: o'?clock)?$"),
    re.compile(rf"^(?:{_SETV} )?(?:me )?(?:up )?{_ART}timer (?:for|at|to) (?P<at>{_AT}) "
               rf"(?:o'?clock)$"),
]


def _until(at: str) -> int | None:
    """Seconds from now to the next time the clock shows `at` ("12:45 pm", "6")."""
    m = re.fullmatch(r"(\d{1,2})(?::(\d{2}))?(?: ?(am|pm))?", at.strip())
    if not m:
        return None
    h, mi, ap = int(m[1]), int(m[2] or 0), m[3]
    if h > 23 or mi > 59 or (ap and not 1 <= h <= 12):
        return None
    if ap:
        h = h % 12 + (12 if ap == "pm" else 0)
    now = now_dt()
    end = now.replace(hour=h, minute=mi, second=0, microsecond=0)
    step = timedelta(hours=24 if ap or h == 0 or h > 12 else 12)
    while end <= now:
        end += step
    if step == timedelta(hours=12) and end - step > now:
        end -= step                     # "until 3" at 1 pm is 3 pm, not 3 am
    return math.ceil((end - now).total_seconds())


# What he may add after "the 12:46 timer": "that we set", "I started earlier".
_THAT_SET = (r"(?: (?:that |which )?(?:i|we|you)(?:'ve| have| had)? (?:just )?"
             r"(?:set|started|made|put on|said)(?: (?:earlier|before|just now))?)?")

_LEFT_GENERIC = re.compile(
    r"^(?:how (?:much|long)(?: time)?|how many (?:minutes|seconds|hours)|what's the time|"
    r"whats the time|time) (?:is |are |do i have |have i got |do we have )?(?:still )?"
    r"(?:left|remaining|to go)(?P<tail> (?:on|for|in) .+)?$")
_LEFT_TIMER = [
    re.compile(rf"^(?:how long (?:until|till|before|for)|when (?:does|will)) (?:the |my )?"
               rf"(?:(?P<name>{_NAME}) )?(?:timer|reminder)(?: (?:end|ends|go off|goes off|"
               rf"be done|finish|finishes|ring|rings|done))?$"),
    re.compile(rf"^(?:check|show|show me|what are|what's|whats|list|any|how are|how's|hows)"
               rf" (?:the |my |on the |on my )?(?:running |active )?"
               rf"(?:(?P<name>{_NAME}) )?(?:timers?|reminders?)(?: status)?$"),
    re.compile(r"^(?:timers?|reminders?) (?:status|left|check)$"),
    re.compile(r"^(?:timer (?:mein|me|ka) )?(?:kitna|kitne) (?:time |samay |minute |der )?"
               r"(?:bacha|baki|baaki|reh gaya|rah gaya)(?: hai| he)?$"),
]

_CANCELV = (r"(?:cancel|stop|delete|remove|clear|end|kill|turn off|switch off|forget|"
            r"scrap|abort|dismiss)")
_CANCEL_ALL = re.compile(rf"^{_CANCELV} (?:all|all the|all my|all of my|every|both|my|the)?"
                         r" ?(?:the )?(?:timers|reminders|timers and reminders)$")
_CANCEL_ALL2 = re.compile(rf"^{_CANCELV} (?:all|everything|every timer)$")
_CANCEL_ONE = [
    re.compile(rf"^{_CANCELV} (?:the |my |that |this |current )?(?:(?P<name>{_NAME}) )?"
               rf"(?:timer|reminder)$"),
    re.compile(rf"^{_CANCELV} (?:the |my )?(?:timer|reminder) (?:called|named|for|to|about) "
               rf"(?P<name>.+)$"),
    re.compile(rf"^(?:(?:the )?(?P<name>{_NAME}) )?(?:timer|reminder) (?:band|cancel|hata|"
               rf"khatam|stop) (?:karo|kar do|kardo|do)$"),
]

_CANCEL_WHEN = [
    re.compile(rf"^{_CANCELV} (?:the |my |that |this )?(?P<at>\d{{1,2}}:\d{{2}}(?: ?(?:am|pm))?|"
               rf"\d{{3,4}}(?: ?(?:am|pm))?|\d{{1,2}} ?(?:am|pm)) (?:timer|reminder){_THAT_SET}$"),
    re.compile(rf"^{_CANCELV} (?:the |my |that |this )?(?P<dur>{DUR}) timer{_THAT_SET}$"),
]
_CANCEL_THAT = re.compile(rf"^{_CANCELV} (?:the |my |that |this )?timer{_THAT_SET}$")

_REMIND = re.compile(r"^(?:(?:set|add|create|make|put) (?:me )?(?:a |an )?reminder"
                     r"|remind me|reminder)(?P<rest> .+)$")
# A day other than today: a Guardian task, not a timer.
_LATER_DAY = re.compile(
    r"\b(?:tomorrow|tmrw|tomorow|day after|kal|parso|next week|weekend|monday|tuesday|"
    r"wednesday|thursday|friday|saturday|sunday|mon|tue|tues|wed|thu|thur|thurs|fri|sat|"
    r"sun|january|february|march|april|june|july|august|september|october|november|"
    r"december|jan|feb|mar|apr|jun|jul|aug|sep|sept|oct|nov|dec|\d{1,2}(?:st|nd|rd|th)|"
    r"\d{1,2}/\d{1,2}|in (?:\d+|a|an|one|two|three|a few|a couple of) (?:days?|weeks?|"
    r"months?)|next month)\b")
_TIME = (r"(?:\d{1,2}(?::\d{2})?(?: ?(?:am|pm))?(?: (?:o'?clock|o clock|baje))?)")
_TODAY_BITS = (r"(?:(?: in the)? (?:morning|evening|afternoon|night)| tonight| today|"
               r" this (?:morning|evening|afternoon))*")
_WHEN_AT = re.compile(rf"(?:at|by|around|for) (?P<t>{_TIME}){_TODAY_BITS}"
                      rf"|(?P<t2>\d{{1,2}}(?::\d{{2}})? ?(?:am|pm)){_TODAY_BITS}")
_WHEN_IN = re.compile(rf"(?:in|after) (?P<dur>{DUR})")


def _split_remind(rest: str) -> tuple[str, str] | None:
    """(when words, what) from what follows "remind me"; None if no time is in it."""
    rest = rest.strip()
    lead = re.match(rf"^(?:(?:today|tonight) )?(?P<w>(?:{_WHEN_IN.pattern}|"
                    rf"{_WHEN_AT.pattern}))(?:,)? (?:to |that |about |ki )?(?P<what>.+)$", rest)
    if lead:
        return lead["w"], lead["what"]
    tail = re.match(rf"^(?:to |that |about )?(?P<what>.+?) (?P<w>(?:{_WHEN_IN.pattern}|"
                    rf"{_WHEN_AT.pattern}))$", rest)
    if tail:
        return tail["w"], tail["what"]
    return None


def _clock_of(words: str, now: datetime) -> tuple[int, int] | None:
    """"at 6" -> (18, 0): today's clock time for the words. No am / pm: 1-7 o'clock
    are pm unless "morning" (like guardian.resolve_when), and a morning hour already gone
    today with no "morning" said means the evening one."""
    m = re.search(r"(?P<h>\d{1,2})(?::(?P<m>\d{2}))?(?: ?(?P<ap>am|pm))?", words)
    if not m:
        return None
    h, mi, ap = int(m["h"]), int(m["m"] or 0), m["ap"]
    if h > 23 or mi > 59:
        return None
    if ap == "pm" and h < 12:
        h += 12
    elif ap == "am" and h == 12:
        h = 0
    elif not ap and h < 12:
        evening = re.search(r"\b(?:evening|night|tonight|afternoon|shaam|raat)\b", words)
        morning = re.search(r"\b(?:morning|subah)\b", words)
        if evening or (not morning and 1 <= h <= 7):
            h += 12
        elif not morning and now.replace(hour=h, minute=mi, second=0, microsecond=0) <= now:
            h += 12
    if not ap and 12 <= h <= 16 and int(m["h"]) <= 12 and \
            re.search(r"\b(?:night|tonight|raat)\b", words):
        h -= 12                          # "at 12 tonight" is midnight, not noon
    return h, mi


def _remind(t: str, raw: str) -> tuple[str, dict] | None:
    m = re.fullmatch(rf"remind me (?:again )?{_WHEN_IN.pattern}(?: please)?", t)
    if m and parse_duration(m["dur"]):
        # No words for what: the plain countdown, like "set a 35 minute reminder".
        return "timer", {"op": "set", "seconds": parse_duration(m["dur"])}
    m = _REMIND.match(t)
    if not m:
        return None
    rest = m["rest"].strip()
    if _LATER_DAY.search(rest):
        from . import guardian
        # "remind me tomorrow at 6 to call mom": the day first, then what.
        lead = re.match(r"^(?P<when>(?:on |by |this |next |the |at |around |in )?"
                        r"(?:[\w:]+ ?){1,6}?) (?:to|that|about) (?P<what>.+)$", rest)
        if lead and _LATER_DAY.search(lead["when"]) and \
                guardian._WHEN_START.match(lead["when"]):
            title, when = lead["what"].strip(), lead["when"].strip()
        else:
            got = guardian.adds(raw) or guardian.adds(t)
            if not got:
                return None
            title, when = got["title"], got["when"]
        if not re.search(r"[a-z]{2}", title.lower()) or not when:
            return None
        return "add_task", {"title": title[:1].upper() + title[1:], "when": when}
    parts = _split_remind(rest)
    if not parts:
        return None
    when, what = parts
    what = re.sub(r"^(?:to|that|about|i need to|i have to|i should)\s+", "", what.strip())
    what = re.sub(r"\s+(?:today|tonight)$", "", what).strip()
    if not re.search(r"[a-z]{2}", what):
        return None
    im = _WHEN_IN.fullmatch(when)
    if im:
        secs = parse_duration(im["dur"])
        return ("timer", {"op": "remind", "seconds": secs, "text": what}) if secs else None
    if rest.startswith("tonight "):
        when += " tonight"               # "remind me tonight at 12": the word was split off
    hm = _clock_of(when, now_dt())
    if hm is None:
        return None
    return "timer", {"op": "remind", "at": f"{hm[0]:02d}:{hm[1]:02d}", "text": what}


def _match(text: str) -> tuple[str, dict] | None:
    t = _norm(text)
    if not t:
        return None
    for rx in _SET:
        m = rx.match(t)
        if m:
            secs = parse_duration(m["dur"])
            if not secs:
                continue
            name = _clean_name(m.groupdict().get("name") or "")
            args = {"op": "set", "seconds": secs}
            if name:
                args["name"] = name
            return "timer", args
    for rx in _SET_AT:
        m = rx.match(t)
        secs = _until(m["at"]) if m else None
        if secs:
            return "timer", {"op": "set", "seconds": secs}
    if _CANCEL_ALL.match(t) or (_CANCEL_ALL2.match(t) and active()):
        return "timer", {"op": "cancel", "all": True}
    if _CANCEL_THAT.match(t):
        return "timer", {"op": "cancel"}
    for rx in _CANCEL_WHEN:
        m = rx.match(t)
        if m:
            g = m.groupdict()
            if g.get("dur"):
                return "timer", {"op": "cancel", "seconds": parse_duration(g["dur"])}
            at = re.sub(r"^(\d{1,2})(\d{2})\b", r"\1:\2", g["at"])
            at = re.sub(r"^(\d{1,2})(?= ?[ap]m)", r"\1:00", at)
            return "timer", {"op": "cancel", "at": at}
    for rx in _CANCEL_ONE:
        m = rx.match(t)
        if m:
            name = _clean_name(m.groupdict().get("name") or "")
            return "timer", ({"op": "cancel", "name": name} if name else {"op": "cancel"})
    for rx in _LEFT_TIMER:
        m = rx.match(t)
        if m:
            name = _clean_name(m.groupdict().get("name") or "")
            return "timer", ({"op": "left", "name": name} if name else {"op": "left"})
    m = _LEFT_GENERIC.match(t)
    if m:
        tail = (m["tail"] or "").strip()
        if not tail:
            # "How much time is left" alone is ours only while something runs (else it
            # may be about a video or a match).
            return ("timer", {"op": "left"}) if active() else None
        name_words = re.sub(r"^(?:on|for|in) ", "", tail)
        says_timer = re.search(r"\b(?:timers?|reminders?)$", name_words)
        name = _clean_name(name_words)
        if says_timer:
            return "timer", ({"op": "left", "name": name} if name else {"op": "left"})
        if name and has_named(name):
            return "timer", {"op": "left", "name": name}
        return None
    return _remind(t, text)


_CHANGES = ("set", "cancel", "remind")


def match(text: str, alt: str | None = None) -> tuple[str, dict] | None:
    """Fixed-phrase routing for clear, whole timer / reminder requests (a design rule)."""
    got = _match(text)
    if got is None or not alt or not alt.strip():
        return got
    changes = got[0] == "add_task" or got[1].get("op") in _CHANGES
    if not changes:
        return got
    other = _match(alt)
    if other is None:
        if re.search(r"\b(?:timers?|remind|reminders?|yaad)\b", alt.lower()):
            return got
        return None                  # the other hearing says something else: no change
    if other[0] != got[0] or other[1].get("op") != got[1].get("op"):
        return None
    return got


_FILLER = re.compile(r"^(?:i want you to|i'd like you to|i would like you to|go ahead and|"
                     r"quickly|just|please|kindly|jarvis|could you please|can you please|"
                     r"would you|will you)\s+")


def asks(text: str) -> tuple[str, dict] | None:
    """A looser check after Claude said "I can't" / asked back: the same phrases with
    polite filler around them."""
    t = _norm(text)
    for _ in range(3):
        t2 = _FILLER.sub("", t)
        if t2 == t:
            break
        t = t2
    t = re.sub(r"\s+(?:for me|please|quickly|right now|now|jarvis)$", "", t)
    return _match(t)


# ---- plans --------------------------------------------------------------------------------

def _at_today(at: str) -> float | None:
    m = re.fullmatch(r"(\d{1,2}):(\d{2})", str(at or "").strip())
    if not m:
        return None
    h, mi = int(m[1]), int(m[2])
    if h > 23 or mi > 59:
        return None
    now = now_dt()
    return now.replace(hour=h, minute=mi, second=0, microsecond=0).timestamp()


def _set_text(t: dict) -> str:
    ends = clock_text(t["end"])
    if t["name"]:
        return f"Timer set: {t['name']}, {dur_text(t['seconds'])} (ends {ends})."
    return f"Timer set: {dur_text(t['seconds'])} (ends {ends})."


def plan(name: str, args: dict | None = None):
    """A tools.Plan for the "timer" action; None for every other action."""
    if name not in ACTIONS:
        return None
    from .tools import Plan, ToolError
    a = dict(args or {})
    op = str(a.get("op") or "").lower()
    if op not in ("set", "left", "cancel", "remind"):
        raise ToolError("Say set, check, cancel or remind for a timer.")
    tname = _clean_name(a.get("name") or "")

    if op == "set":
        try:
            secs = int(round(float(a.get("seconds") or 0)))
        except (TypeError, ValueError):
            secs = 0
        if secs < 1:
            raise ToolError("How long should the timer be?")

        def run_set() -> str:
            try:
                return _set_text(add(secs, tname))
            except ValueError as e:
                return str(e)
        label = f"Timer  ·  {tname + ', ' if tname else ''}{dur_text(secs)}"
        return Plan(label, run_set)

    if op == "left":
        return Plan(f"Timer  ·  time left{'  ·  ' + tname if tname else ''}",
                    lambda: left_text(tname) if _on else "Timers are off.")

    if op == "cancel":
        every = bool(a.get("all"))
        at = str(a.get("at") or "").strip().lower()
        try:
            secs = int(a.get("seconds") or 0)
        except (TypeError, ValueError):
            secs = 0
        what = "all" if every else (tname or at or (dur_text(secs) if secs else "timer"))
        return Plan(f"Timer  ·  cancel {what}",
                    lambda: cancel(tname, every, at, secs) if _on else "Timers are off.")

    text = re.sub(r"\s+", " ", str(a.get("text") or "")).strip().rstrip(".")
    if not text:
        raise ToolError("What should I remind you about?")
    secs_in = a.get("seconds")
    at = str(a.get("at") or "").strip()

    def run_remind() -> str:
        if not _on:
            return "Timers are off."
        if secs_in:
            try:
                t = add(float(secs_in), kind="reminder", text=text)
            except (TypeError, ValueError) as e:
                return str(e) if isinstance(e, ValueError) and str(e) else \
                    "How long until the reminder?"
            return (f"Reminder set: {text} in {dur_text(t['seconds'], exact=False)} "
                    f"({clock_text(t['end'])}).")
        when = _at_today(at)
        if when is None:
            return "What time should I remind you?"
        now = _clock()
        if when <= now and int(at.split(":")[0]) < 5:
            when += 86400                # "at 1 am" said in the evening: this coming night
        if when <= now:
            return (f"{clock_text(when)} has already passed today. For tomorrow, say "
                    f"'remind me tomorrow at {clock_text(when)}'.")
        try:
            t = add(when - now, kind="reminder", text=text)
        except ValueError as e:
            return str(e)
        return f"Reminder set: {text} at {clock_text(t['end'])}."
    if not secs_in and not at:
        raise ToolError("What time should I remind you?")
    return Plan(f"Reminder  ·  {text}", run_remind)
