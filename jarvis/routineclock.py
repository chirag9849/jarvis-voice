"""Routines at a set time (2026-12-25): "run my work setup every weekday at 9", "what's scheduled",
"stop running work setup every day".

jarvis.routines owns the routines and hands the words and plans on to here; jarvis.timers keeps the
times (`add_job`) and its waker calls `tick`. A due one waits for a free moment (at most WAIT_S),
shows "... in 15 seconds. Say stop to skip." and runs. One missed while Jarvis was off or the PC
slept is never run late. A schedule never gives his "allowed": such a routine is refused.
"""
from __future__ import annotations

import logging
import re
import threading
import time
from datetime import datetime

from . import routines, split, timers
from .turn import delayed

log = logging.getLogger("jarvis.routineclock")

COUNT_S = 15
GRACE_S = 1.0                 # a "stop" that waited for the box gets the command's lane
WAIT_S = 600
MISSED_S = 12 * 3600          # older misses are dropped without a word
CHECK_S = 5.0

_stop = threading.Event()     # Jarvis is closing: nothing runs
_skip = threading.Event()
_counting: str | None = None  # the routine whose "Say stop to skip" holds
_told = False                 # the skip was a command: its own box already said so
_thread: threading.Thread | None = None
_mono = time.monotonic        # tests replace these three
_sleep = _stop.wait


def _spawn(fn) -> threading.Thread | None:
    t = threading.Thread(target=fn, daemon=True, name="jarvis-routine-time")
    t.start()
    return t


def start() -> None:
    global _counting, _thread
    _stop.clear()
    _skip.clear()
    _counting, _thread = None, None
    timers.on_jobs(tick)


def stop() -> None:
    _stop.set()
    _skip.set()
    t = _thread
    if t is not None and t.is_alive() and t is not threading.current_thread():
        t.join(1.0)


# ---- the words -------------------------------------------------------------------------

_VERB = r"(?:run|start|do|begin|kick off|activate|trigger|launch|schedule)"
_TAIL = r"(?:to run|to start|to go off|for)"           # "schedule work setup to run (at 9)"
_DAY = (rf"(?:on )?(?:(?:this|next|coming) )?(?:today|tonight|tomorrow|(?:{'|'.join(timers._DAYS)}))"
        rf"(?: {timers._PARTS})?")
_WHEN = (rf"(?:for )?(?:(?P<r>{timers._NO_ADVERB}(?:{timers._REP}))|(?P<t>{timers._REP_TIME})|"
         rf"(?P<d>{_DAY}))")
_FRONT = re.compile(rf"^{_WHEN}(?= |$)")
_BACK = re.compile(rf"(?:^|(?<= )){_WHEN}$")
_SPOKEN = re.compile(rf"\b(at|by|around) ({timers._alt(timers._HOURS)})\b(?! (?:hour|minute|second))")
# Words of a time that can't be set here, beside a routine's name.
_UNREAD = re.compile(rf"(?:{timers._ANY_REPEAT.pattern})|\bin {timers.DUR}\b|\b(?:until|till|except|starting)\b|"
                     rf"\bfor (?:the )?next\b")
_CLOCK = re.compile(r"\b(?:at|by|around) \d{1,2}\b(?! ?(?:percent|%))|\d ?(?:am|pm|baje|o'?clock)\b")

_LIST = re.compile(r"^(?:what's|whats|what is) scheduled$|^what (?:routines )?(?:are|is) scheduled$|"
                   r"^which routines are scheduled$|^(?:show|show me|list|tell me) (?:my |the )?"
                   r"(?:scheduled routines|routine schedules?)$")
_N = r"(?:the |my )?(?P<name>.+?)(?: routine)?"
_GO = r"(?:stop|cancel|delete|remove)"
_OFF = [re.compile(p) for p in (
    rf"^(?:stop|cancel) (?P<running>running|scheduling) {_N}$",
    rf"^{_GO} (?:the |my )?scheduled {_N}$",
    rf"^{_GO} (?:the )?schedule (?:for|of) {_N}$",
    rf"^{_GO} {_N} schedule$",
    rf"^unschedule {_N}$",
    rf"^(?:stop|cancel) (?P<bare>){_N}$",                 # only with "every ..." said
)]
_SKIP = re.compile(r"^(?:no |hey )?(?:stop|skip|cancel)(?: it| that| this)?(?: routine)?(?: please)?$|"
                   r"^(?:don't|dont) run (?:it|that)$|^not now$")


def _peel(t: str) -> tuple[list[str], list[str], list[str], str]:
    """(repeats, clock times, days, what is left), taken off both ends."""
    found: dict[str, list[str]] = {"r": [], "t": [], "d": []}
    while m := _FRONT.match(t) or _BACK.search(t):
        found[m.lastgroup].append(m[m.lastgroup])
        t = (t[:m.start()] + t[m.end():]).strip()
    return found["r"], found["t"], found["d"], t


def match(t: str) -> tuple[str, dict] | None:
    """t: the words, normalised by jarvis.routines."""
    if _LIST.match(t):
        return "routine", {"op": "scheduled"}
    midnight = "midnight" in t
    t = _SPOKEN.sub(lambda m: f"{m[1]} {timers._HOURS[m[2]]}", timers._spoken_clock(t))
    if mixed := _mixed(t):
        return mixed
    reps, times, days, core = _peel(t)
    if midnight:
        times = ["at midnight" if x == "at 12 am" else x for x in times]
    off = _unschedule(reps, times, days, core)
    if off is not False:
        return off
    return _schedule(reps, times, days, core)


def _say(name: str, text: str, op: str = "schedule") -> tuple[str, dict]:
    return "routine", {"op": op, "name": name, "say": text}


def _looks_like_one(name: str, said_routine: bool) -> bool:
    return said_routine or name.endswith("setup")


def _mixed(t: str) -> tuple[str, dict] | None:
    """A routine and a time said with something else ("run work setup at 9 and open Spotify",
    "run work setup and open Spotify at 9"): nothing is done and he is told to say them
    separately. Claude can't schedule, so left to it the routine ran at once. Also a routine
    and a time without "run" ("work setup every day at 9")."""
    known = routines.names()
    if not known:
        return None
    nrx = "|".join(re.escape(n) for n in sorted(known, key=len, reverse=True))
    ask = rf"{_VERB} (?:the |my )?(?:{nrx})\b"
    blank = re.sub(rf"\b(?:{nrx})\b", lambda m: "_" * len(m[0]), t)   # "lights and music" is one name
    cuts = [0, *(i for m in split._JOIN.finditer(blank) for i in m.span()), len(t)]
    segs: list[str] = []
    for a, b in zip(cuts[::2], cuts[1::2]):
        seg = split._LEAD.sub("", t[a:b])
        # "open Spotify, run work setup at 9": the comma is gone by now.
        m = re.match(rf"^(?P<pre>.+?)(?<! to) (?P<ask>{ask}.*)$", seg)
        if m and split._tokens(m["pre"])[:1] and split._tokens(m["pre"])[0] in split.VERBS \
                and not split._absorbs(m["pre"]):
            segs += [m["pre"], m["ask"]]
        else:
            segs.append(seg)
    name, timed = "", False
    for seg in segs:
        reps, times, days, core = _peel(seg)
        m = re.match(rf"^(?:(?P<verb>{_VERB}) )?(?:the |my )?(?P<name>{nrx})(?: routine)?(?P<rest> .*)?$", core)
        if m and (m["verb"] or not m["rest"] and (reps or times)):
            name, rest = m["name"], m["rest"] or ""
            later = any(not re.search(r"today|tonight", d) for d in days)
            if len(segs) == 1:          # alone: _schedule's, unless it can't read it
                timed = not m["verb"] or bool(_CLOCK.search(rest)) and not _UNREAD.search(rest)
            else:
                timed = timed or bool(reps or times or later or _CLOCK.search(rest) or _UNREAD.search(rest))
        elif split._absorbs(seg):
            break                       # "remind me to ...": the rest is its words
        elif not (split.is_question(seg) or split._DATED.search(seg)):    # those keep their own time
            timed = timed or bool(reps) or delayed(seg)
    if not (name and timed):
        return None
    return _say(name, f"I did nothing. Say them separately: the routine with its time, like "
                      f"'run {name} every day at 9', then the rest.")


def claude_ran_now(decided: tuple, *hearings: str | None) -> tuple[str, dict] | None:
    """Claude can't schedule: "kindly run work setup at 9" came back as "run it now". The line to
    say instead, when one hearing holds a time that isn't another order's own ("remind me at 9")."""
    name, args = decided
    steps = [(s.get("tool"), s.get("args") or {}) for s in args.get("steps", [])] if name == "steps" else [decided]
    run = next((a for n, a in steps if n == "routine" and a.get("op") == "run"), None)
    if run is None:
        return None
    for text in hearings:
        t = _SPOKEN.sub(lambda m: f"{m[1]} {timers._HOURS[m[2]]}", timers._spoken_clock(timers._norm(text or "")))
        for seg in split._JOIN.split(t)[::3]:
            seg = split._LEAD.sub("", seg)
            if split._absorbs(seg):
                break
            if split.is_question(seg) or split._DATED.search(seg):
                continue
            reps, times, _days, _core = _peel(seg)
            if reps or times or delayed(seg):
                who = str(run.get("name") or "it")
                return _say(who, f"I did nothing. Say the routine with its time by itself, like "
                                 f"'run {who} every day at 9'.")
    return None


def _schedule(reps, times, days, core) -> tuple[str, dict] | None:
    known = routines.names()
    if known:                  # "every 2 hours", "until friday": said, never run now instead
        nrx = "|".join(re.escape(n) for n in sorted(known, key=len, reverse=True))
        m = re.match(rf"^(?:(?P<pre>.+?) )??{_VERB} (?:the |my )?(?P<name>{nrx})(?: routine)?(?: (?P<post>(?!{_TAIL}$).+))?$", core)
        if m and (m["pre"] or m["post"]) and (not m["pre"] or _UNREAD.match(m["pre"])) and \
                (not m["post"] or _UNREAD.search(m["post"])):
            return _say(m["name"], "I can set a routine for a clock time: once, every day, every weekday "
                                   "or on named days.")
    if not (reps or times or days):
        return None
    m = re.match(rf"^{_VERB} (?:the |my )?(?P<name>.+?)(?P<r> routine)?(?: {_TAIL})?$", core)
    if not m:
        return None
    name = routines._clean_name(m["name"])
    if not times and not reps and all(re.search(r"today|tonight", d) for d in days):
        return None                                  # "run work setup today" is now
    if name not in known:
        if name in {routines._clean_name(v) for v in routines.BUILT_IN.values()}:
            return _say(name, "Only your own routines can be scheduled, not I'm leaving, study mode or goodnight.")
        if not _looks_like_one(name, bool(m["r"])):
            return None                              # "play my morning playlist": today's handling
        have = f"Your routines: {', '.join(known)}." if known else "You have no routines of your own yet."
        return _say(name, f"There's no routine called {name}. {have}")
    if len(reps) > 1 or len(times) > 1 or len(days) > 1 or (reps and days):
        return _say(name, "I can set one time at once. Say it like 'run work setup every day at 9'.")
    if not times:
        return _say(name, f"What time? Say 'run {name} every day at 9'.")
    time_words, when = times[0], reps[0] if reps else days[0] if days else ""
    # "My morning routine at 7" is 7 am, "night routine at 11" 11 pm.
    if not re.search(rf"\b(?:am|pm|tonight|{timers._PARTS})\b|midnight", f"{time_words} {when}"):
        if re.search(r"\bmorning\b", name):
            time_words += " in the morning"
        elif re.search(r"\b(?:night|evening)\b", name):
            time_words += " at night"
    if reps:
        got = timers._repeat(f"remind me {reps[0]} {time_words} to xyz")
        if not got:
            return _say(name, "I couldn't read that time. Say it like 'every day at 9'.")
        return "routine", {"op": "schedule", "name": name, "repeat": got["repeat"], "at": got["at"]}
    return _once(name, time_words, when)


def _once(name: str, time_words: str, day: str) -> tuple[str, dict]:
    now = timers.now_dt()
    today = re.search(r"today|tonight", day)
    # A later day reads like a repeat: "on Saturday at 9" is 9 am, whenever it's said.
    ref = now.replace(hour=0, minute=0, second=0, microsecond=0) if day and not today else now
    said = f"{time_words} {day}".replace("sham", "shaam")
    hm = timers._clock_of(said, ref)
    if hm is None:
        return _say(name, "I couldn't read that time. Say it like 'every day at 9'.")
    late = 1 if hm[0] < 5 and re.search(r"night|midnight", said) else 0    # "Saturday night at 1"
    stamp = now.timestamp()
    if today:
        ahead = [1 if late and now.hour >= 5 else 0]
    elif "tomorrow" in day:
        ahead = [1 + late]
    elif day:
        wd = next(i for i, d in enumerate(timers._DAYS) if d in day)
        ahead = [k for k in range(9) if (now.weekday() + k - late) % 7 == wd]
    else:
        ahead = [0, 1]
    for k in ahead:
        ts = timers._on_day(stamp, k, hm)[1]
        if ts > stamp:
            return "routine", {"op": "schedule", "name": name, "at_ts": ts}
    return _say(name, "That time has passed today.")


def _unschedule(reps, times, days, core):
    """The plan to end a schedule, None for words that aren't ours, False to read on as a schedule."""
    m = next((m for rx in _OFF if (m := rx.match(core))), None)
    if not m:
        return False
    bare = "bare" in m.groupdict()
    if bare and not reps:
        return None
    name = routines._clean_name(m["name"])
    mine = [j for j in timers.jobs() if j["name"] == name]
    if not mine:
        plain = m.groupdict().get("running") == "running" and not (reps or times or days)
        if name in routines.names():
            return None if plain else _say(name, f"{routines._title(name)} isn't scheduled.", "unschedule")
        if not plain and not bare and _looks_like_one(name, core.endswith(" routine")):
            return _say(name, f"{routines._title(name)} isn't scheduled.", "unschedule")
        return None
    return "routine", {"op": "unschedule", "name": name, "days": [*reps, *days], "at": times[0] if times else ""}


# ---- the plans --------------------------------------------------------------------------

def _when_text(j: dict, next_too: bool = True) -> str:
    """"every weekday at 9:00 am (next: tomorrow)", "today at 7:00 pm"."""
    ts = j["end"] if j["end"] is not None else j["wait"]
    d, today = datetime.fromtimestamp(ts, timers.now_dt().tzinfo), timers.now_dt().date()
    ahead = (d.date() - today).days
    day = "today" if ahead == 0 else "tomorrow" if ahead == 1 else f"{d:%a} {d.day} {d:%b}"
    if not j.get("repeat"):
        return f"{day if ahead < 2 else 'on ' + day} at {timers.clock_text(ts)}"
    text = f"{timers._rep_text(j['repeat'])} at {timers.clock_text(ts)}"
    return f"{text} (next: {day})" if next_too else text


def _asks(step: str, tool: str, args: dict) -> bool:
    """Would the decided action want his "allowed"? (Should one slip past, the run stops at
    that step: a schedule never gives it.)"""
    from .agent import easy_request
    a = args or {}
    if tool == "steps":
        return any(_asks(step, s.get("tool"), s.get("args")) for s in a.get("steps") or [])
    if tool in ("like", "add_task", "second_brain_do", "close_thing"):
        return True
    if (tool == "app_control" and a.get("action") == "like") or (tool in ("window_ctl", "browser") and a.get("op") == "close"):
        return True
    if tool in ("handy", "type_text", "dictate", "press_key"):
        return bool(re.search(r"\bsend\b", step))
    if tool == "screen_task":
        return bool(a.get("message") or easy_request(str(a.get("goal") or step)))
    return False


def _refusal(name: str) -> str:
    for i, step in enumerate(routines.steps_of(name), 1):
        seen: list = []
        why = routines._check_step(step, seen)
        if not why and any(_asks(step, got[0], got[1]) for got in seen):
            why = "it needs 'allowed, allowed', and a schedule never gives that"
        if why:
            return f"I didn't schedule {name}. Step {i}, '{step}': {why}."
    return ""


def schedule(name: str, at_ts: float = 0.0, repeat: str = "", at: str = "") -> str:
    if name not in routines.names():
        return f"There's no routine called {name}."
    if not timers.enabled():
        return "Timers are off, so I can't schedule routines."
    no = _refusal(name)
    if no:
        return no
    try:
        job, new = timers.add_job(name, at_ts, repeat, at)
    except ValueError as e:
        return str(e)
    text = f"{'Scheduled' if new else 'Already scheduled'}: {name} {_when_text(job)}."
    other = [_when_text(j, False) for j in timers.jobs() if j["name"] == name and j["id"] != job["id"]]
    if other:
        text += f" It's also set {', and '.join(other)}. Say 'stop running {name}' to end them."
    return text


def list_text() -> str:
    jobs = timers.jobs()
    if not jobs:
        return "No routine is scheduled."
    return "\n".join(["Scheduled:"] + [f"{routines._title(j['name'])}: {_when_text(j)}." for j in jobs])


def unschedule(name: str, days: list | None = None, at: str = "") -> str:
    mine = [j for j in timers.jobs() if j["name"] == name]
    if not mine:
        return f"{routines._title(name)} isn't scheduled."
    want: set = set()
    for d in days or []:
        if re.search(r"today|tonight|tomorrow", d):
            if any(j.get("repeat") for j in mine):
                return f"I can't skip just one day. Say 'stop running {name}' to end it."
            continue
        want |= timers._days_of(d) or timers._days_of("every " + re.sub(r"^(?:on )?(?:(?:this|next|coming) )?", "", d).split()[0]) or set()
    hit = mine
    if want:
        hit = [j for j in hit if (timers._days_of(j["repeat"]) if j.get("repeat") else
                                  {datetime.fromtimestamp(j["end"] or j["wait"], timers.now_dt().tzinfo).weekday()}) <= want]
    if at and (m := re.search(r"(\d{1,2})(?:[: ](\d{2}))?", at)):
        want_hm = (int(m[1]) % 12, int(m[2] or 0))
        def hm(j):
            d = datetime.fromtimestamp(j["end"] or j["wait"], timers.now_dt().tzinfo)
            return d.hour % 12, d.minute
        hit = [j for j in hit if hm(j) == want_hm]
    if not hit:
        return (f"Nothing like that. {routines._title(name)} is set {', and '.join(_when_text(j, False) for j in mine)}. "
                f"Say 'stop running {name}' to end it.")
    timers.drop_jobs({j["id"] for j in hit})
    return f"Stopped: {name} {', and '.join(_when_text(j, False) for j in hit)}. The routine itself stays."


def forget(name: str) -> bool:
    """The routine was deleted: its schedules go too."""
    ids = {j["id"] for j in timers.jobs() if j["name"] == name}
    if ids:
        timers.drop_jobs(ids)
    return bool(ids)


# ---- the time has come ------------------------------------------------------------------

def counting() -> bool:
    return _counting is not None


def skips(text: str) -> bool:
    """"Hey Jarvis, stop" while "Say stop to skip" holds."""
    name = _counting
    if name is None:
        return False
    t = routines._norm(text)
    return bool(_SKIP.match(t)) or t in (f"skip {name}", f"stop {name}", f"cancel {name}")


def skip(told: bool = True) -> str:
    global _told
    name = _counting
    if name is None:
        return "Nothing is counting down."
    _told = told
    _skip.set()
    return f"Skipped {name}."


def _hook(name: str, *args, default=None):
    fn = getattr(routines._hooks, name, None)
    return default if fn is None else fn(*args)


def _blocker() -> str:
    """Why it can't run now, "" when the moment is free."""
    for name, why in (("locked", "the PC was locked"), ("rekordbox_open", "rekordbox was open"),
                      ("is_gaming", "a game was on"), ("recording", "you were in a call or recording"),
                      ("in_command", "you were in the middle of a command")):
        try:
            if _hook(name):
                return why
        except Exception:
            log.debug("routineclock: the %s check failed", name, exc_info=True)
    return ""


def tick(now: float) -> float | None:
    """The timers' waker: something may be due. Seconds until it wants another look."""
    global _thread
    due = [j for j in timers.jobs() if j["wait"] is not None]
    if not due:
        return None
    if routines._hooks is None or _thread is not None and _thread.is_alive():
        return CHECK_S
    missed = [j for j in due if j["wait"] < timers.loaded_at() or now - j["wait"] > WAIT_S]
    if missed:
        lines = [f"{j['name']} ({timers._day_words(j['wait'], now)}{timers.clock_text(j['wait'])})"
                 for j in missed if now - j["wait"] < MISSED_S]
        off = all(j["wait"] < timers.loaded_at() for j in missed)
        for j in missed:
            timers.job_done(j["id"])
        if lines:
            timers.note(f"Not run, {'I was off' if off else 'the PC was asleep'}: {', '.join(lines)}.")
        due = [j for j in due if j not in missed]
    if due:
        _thread = _spawn(lambda: _fire(due[0]))
        return CHECK_S
    return None


def _now() -> float:
    return timers.now_dt().timestamp()


def _there(job: dict) -> bool:
    return any(j["id"] == job["id"] and j["wait"] == job["wait"] for j in timers.jobs())


def _fire(job: dict) -> None:
    try:
        _wait_and_run(job)
    except Exception:
        log.exception("routineclock: %s failed", job["name"])
        timers.job_done(job["id"])
        timers.note(f"I couldn't run {job['name']} at its time.")


def _wait_and_run(job: dict) -> None:
    global _counting, _told
    name, last, why = job["name"], job["wait"] + WAIT_S, ""
    while not _stop.is_set() and _there(job):
        if _now() > last:
            timers.job_done(job["id"])
            timers.note(f"Skipped {name}: {why or 'its time passed'}{' for 10 minutes' if why else ''}.")
            return
        why = _blocker()
        if why:
            _sleep(CHECK_S)
            continue
        _skip.clear()
        _told, _counting = False, name
        t0 = _mono()
        try:
            _hook("countdown_ears", lambda: skip(told=False))
            _hook_show(f"{routines._title(name)} in {COUNT_S} seconds. Say stop to skip.", COUNT_S)
            while _mono() - t0 < COUNT_S + GRACE_S and not _skip.is_set():
                _sleep(0.5)
            # A command begun meanwhile may be his "stop".
            while _hook("in_command") and not _skip.is_set() and _mono() - t0 < COUNT_S * 2:
                _sleep(0.5)
        finally:
            _counting = None
            _hook("countdown_ears", None)
        if _stop.is_set() or not _there(job):
            return
        if _skip.is_set():
            timers.job_done(job["id"])
            if not _told:
                _hook_show(f"Skipped {name}.", None)
            return
        why = _blocker()
        if why or _now() > last + COUNT_S * 3:      # (or the PC slept in the countdown)
            continue

        def go() -> object:
            timers.job_done(job["id"])              # once: a crash in it can't run it again
            return routines.run(name)               # never pre_allowed

        if _hook("run_scheduled", f"Routine  ·  {name}", go, default=False):
            return
        why = "you were in the middle of a command"
        _sleep(CHECK_S)


def _hook_show(text: str, hold: float | None) -> None:
    fn = getattr(routines._hooks, "show", None)
    if fn is not None:
        fn(text, status="Routine", hold_s=hold)
