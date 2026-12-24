"""Apple TV in its own Windows app, never tv.apple.com in Brave.

Design note: "Similarly, you can also fix things like Prime Video, Hotstar,
Apple TV. Apple TV should run on the Apple TV app on my PC, not the Apple TV browser.
Rest should run on the browser itself." Earlier that evening: "The goal was to make it
fast and also kind of, you know, pre-recorded sort of".

What is known (looked at 2026-11-21, read-only; the app was NOT running, so its window
was never read: the control names below come from Apple's guide for the app on Windows
and from how WinUI apps show up in UI Automation, and must be confirmed live):
- Package AppleInc.AppleTVWin 1.1792.39684.0 (family AppleInc.AppleTVWin_nzyj5cx40ttqa),
  Start AppID AppleInc.AppleTVWin_nzyj5cx40ttqa!App, program AppleTV.exe, a WinUI 3 app
  (Microsoft.UI.Xaml ships in its package). Unlike Brave's pages, its controls are in
  UI Automation: the search box, the results, a title's Play / Resume, the player.
- Apple's key list for the app on Windows: Space = play / pause, Ctrl+Up / Ctrl+Down =
  volume, F1 = help; Alt access keys (Alt, then N F = the search field) are never pressed
  (an Alt tap hid Spotify from accessibility: "Mistakes not to repeat"). There is no
  full-screen key: the player has its own button (top right of the video); users report
  F11 does nothing, so F11 is only the last key tried.
- Its session in Windows' media list should carry "AppleTVWin" in the app id (the Apple
  Music app's carries "AppleMusicWin"): media.MEDIA_IDS has "appletv".
- The package also takes tv.apple.com links and a videos: link; neither is used here.

The flows (every step checked; "terminate" stops any wait):
  open        its window to the front when it runs (Windows' own window list,
              winfocus.top_windows: a game loading held UI Automation desktop looks for
              4-11 s); else started by its AppID, the box saying "Starting Apple TV"
              until its own UI is drawn (sidebar or search box), read-only, every 0.25 s
              up to READY_TIMEOUT.
  play/pause  its media session (that app only), checked by the session's state or its
              sound; then the player's own Play / Pause button; then Space, only while
              the keyboard focus is on nothing Space could press (a focused Buy button
              would be). "Play Apple TV" with nothing paused: a Resume / Continue on
              screen, else "Which show or film?" (the answer plays it).
  play X      its search box (UI Automation value), sent with the box's own search
              button, else Enter while the box has the focus; the result whose name fits
              X best (the one that played last time first); its page's Play / Resume /
              Continue (Invoke); checked playing; full screen like Netflix (a design rule).
              Buy, Rent, Subscribe, free trials, sign-in and anything with a price are
              NEVER pressed (rule 6: money is always blocked): the box says so, red.
  search X    the same search, the results left on screen.
  keys        full screen / exit: the player's own button, then the key, checked;
              forward / back: its skip buttons, else the arrow keys (10 s each,
              control.ACTIONS["apple tv"]); volume: its own level (tools._volume).

Everything that touches the world goes through a Desktop (the real one below); tests
pass a fake one, or patch DESKTOP.
"""
from __future__ import annotations

import ctypes
import difflib
import json
import logging
import re
import subprocess
import threading
import time
from dataclasses import dataclass, field
from pathlib import Path

from . import timing

log = logging.getLogger("jarvis")

FAMILY = "AppleInc.AppleTVWin_nzyj5cx40ttqa"
APP_ID = FAMILY + "!App"
EXE = "appletv.exe"
NAME = "Apple TV"

# The one internal action (a feature-module action and an internal tools.py spec, so it
# also runs when the feature modules are off): appletv {op, title, seconds}.
ACTIONS = frozenset({"appletv"})
OPS = ("open", "play", "pause", "play_pause", "play_title", "open_title", "search",
       "full_screen", "exit_full_screen", "forward", "back", "next", "previous")
DEFAULTS = {"enabled": True, "full_screen": True}

READY_TIMEOUT = 25.0       # s for a starting Apple TV to draw its UI
READY_POLL = 0.25
READY_SETTLE = 1.5         # a drawn UI whose parts this file doesn't know, steady this long
MIN_DRAWN = 25             # controls that make a window "drawn" when no known part shows
WARM_AFTER = 20.0          # running this long and drawn: ready at once
SEARCH_BOX_WAIT = 3.0      # after showing the search page
SEARCH_WAIT = 10.0         # for the results (a running app)
SEARCH_WAIT_COLD = 20.0    # right after a start
DETAILS_WAIT = 10.0        # for a title's page after opening a result
MONEY_SETTLE = 1.0         # a page showing only Buy / Rent: a moment more for a Play
PLAY_WAIT = 12.0           # for a stream to start (DRM, buffering)
STATE_WAIT = 2.5           # for play / pause to show in the media list or the sound
FULL_WAIT = 1.5            # for one full-screen try to show
ANSWER_S = 16.0            # "Which show?" is answered within this (the app listens 15 s)
SOUND = 0.003              # Apple TV louder than this counts as playing
MAX_NODES = 2500           # controls read in one look (a page of tiles is big)
MAX_DEPTH = 40
MIN_SCORE = 0.7            # how well a result's name must fit the title asked
SEEK_STEP = 10             # seconds per arrow key (a skip button says its own)
MAX_SEEK = 30              # presses at most (control.MAX_SEEK_PRESSES)
STOPPED = "I stopped."

NOTES_FILE = Path(__file__).resolve().parent.parent / "data" / "appletv.json"

_CFG: dict = dict(DEFAULTS)
_TOOLS = None              # the app's Tools (stop word, config), set by enable()
_notes_on = False          # remembered picks are written only after enable() (not tests)
_lock = threading.Lock()
_pending: dict = {}        # "Which show?" asked: {"at": clock}


# ---- the words ------------------------------------------------------------------------

_ATV = r"(?:the |my )?(?:apple ?t ?v(?: ?\+| plus)?|tv\.?apple\.?com)(?: app| application)?"
_NAMES_RX = re.compile(r"(?i)\bapple ?t ?v\b|\btv\.?apple\.?com\b")
_POL = re.compile(r"^(?:(?:can you|could you|would you|will you|please|just|now|ok|okay|"
                  r"go ahead and|let's|lets|jarvis|hey jarvis|hi jarvis|kindly) )+")
# Longest first (an alternation takes the first that fits).
_PLAY_V = (r"(?:continue watching|start playing|start watching|i want to watch|"
           r"let me watch|put on|show me|play|watch|stream|start|resume|continue)")
_ON = r"(?:on|in|from|at|using|via|over)"
_HI_PLAY = (r"(?:chalao|chala do|chalado|lagao|laga do|lagado|play karo|play kar do|"
            r"dikhao|dikha do|chala de|laga de)")
_HI_AT = r"(?:pe|par|mein|me|on)"

_TITLE_FORMS = [re.compile(p) for p in (
    rf"^(?:open|launch|start|go to) {_ATV} and (?:then )?{_PLAY_V} (?P<title>.+)$",
    rf"^{_ON} {_ATV},? {_PLAY_V} (?P<title>.+)$",
    rf"^{_PLAY_V} (?P<title>.+?) {_ON} {_ATV}$",
    rf"^{_ATV} {_HI_AT} (?P<title>.+?) {_HI_PLAY}$",
    rf"^(?P<title>.+?) {_ATV} {_HI_AT} {_HI_PLAY}$",
    rf"^(?P<title>.+?) (?:on|in) {_ATV} {_HI_PLAY}$",
)]
_OPEN_TITLE_FORMS = [re.compile(p) for p in (
    rf"^(?:open|show|pull up|bring up|go to) (?P<title>.+?) {_ON} {_ATV}$",
)]
_SEARCH_V = r"(?:search for|search up|search|look up|look for|find)"
_SEARCH_FORMS = [re.compile(p) for p in (
    rf"^(?:open|launch|go to) {_ATV} and {_SEARCH_V} (?P<title>.+)$",
    rf"^search {_ATV} for (?P<title>.+)$",
    rf"^{_ON} {_ATV},? {_SEARCH_V} (?P<title>.+)$",
    rf"^{_SEARCH_V} (?P<title>.+?) {_ON} {_ATV}$",
    rf"^{_ATV} {_HI_AT} (?P<title>.+?) (?:search karo|search kar do|dhundo|dhoondo|"
    rf"dhundho|khojo)$",
)]
_OPEN_FORMS = [re.compile(p) for p in (
    rf"^(?:open|launch|start|run|bring up|pull up|show|show me|go to|switch to|take me to|"
    rf"fire up|load|boot up|get|bring back)(?: up)? {_ATV}$",
    rf"^{_ATV} (?:kholo|khol do|kholdo|khol|open karo|open kar do|chalu karo|chalu kar do|"
    rf"start karo|start kar do|on karo|on kar do)$",
    rf"^(?:switch|go) (?:over )?to {_ATV}$",
)]
# Words that name no title: "play something on Apple TV" is a resume or a question.
_GENERIC = re.compile(
    r"^(?:it|this|that|something|anything|a show|a movie|a film|a series|something good|"
    r"something to watch|the show|the movie|the film|the video|the episode|my show|"
    r"my movie|my series|what i was watching|where i left off|where i left|watching|"
    r"playing|the next episode|next episode|shows?|movies?|films?|tv|tv shows?|stuff|"
    r"content|again|apple tv|apple tv plus|apple tv\+|it again|the next one)$")
_ANSWER_NOT = re.compile(
    r"^(?:no|nope|nothing|never ?mind|cancel|stop|leave it|forget it|nahi|kuch nahi|"
    r"rehne do|rehnay do|terminate|not now|skip it)\b")
_COMMAND_START = re.compile(
    r"^(?:open|pause|close|quit|search|turn|set|switch|move|call|send|remind|what|how|"
    r"why|who|when|where|volume|mute|unmute|next|previous|skip|go|make|put|shut|lock|"
    r"tell|show me all|start a timer|add|is|are|can|could|do|does)\b")
# Another app in an answer: a new command, not a title for Apple TV.
_OTHER_APPS = re.compile(r"\b(?:spotify|youtube|you tube|netflix|prime video|hotstar|"
                         r"whatsapp|brave|vlc|chrome|gmail|instagram|telegram)\b")
# The episode part of a title: searched and matched without it ("Ted Lasso season 2").
_EPISODE_PART = re.compile(r"(?i)\s+(?:season|series|episode|ep|part|chapter|s\d{1,2}|"
                           r"s\d{1,2}\s*e\d{1,3})\b.*$")


_LEAD = re.compile(r"(?i)^(?:(?:(?:hey|hi|ok|okay|a|hay|he|hei)\s+)?jarvis\b\s*|"
                   r"(?:hey|hi|ok|okay)\s+)?(?:please\s+|can you\s+|could you\s+)*")
_TAIL = re.compile(r"(?i)\s+(?:please|now|for me|jarvis)$")


def _clean_cased(text: str | None) -> str:
    """commands.normalize's cleaning without the lower-casing, so a title keeps his
    spelling ("Ted Lasso", not "ted lasso"); a "." between letters (tv.apple.com) stays."""
    t = (text or "").replace("﻿", "").strip()
    t = re.sub(r"(?<=\w)\.(?=\w)", "\x00", t)
    t = re.sub(r"[“”\"!?,.;:]+", " ", t).replace("\x00", ".")
    t = re.sub(r"\s+", " ", t).strip()
    t = _LEAD.sub("", t)
    for _ in range(2):
        t = _TAIL.sub("", t)
    for _ in range(3):
        t2 = re.sub(_POL.pattern, "", t, flags=re.I).strip()
        if t2 == t:
            break
        t = t2
    return t.strip()


def _clean(text: str | None) -> str:
    return _clean_cased(text).lower()


def _group(m: re.Match, cased: str, name: str = "title") -> str:
    """The group's words as he spelled them (the match ran on the lower-cased words)."""
    if len(cased) == len(m.string):
        return cased[m.start(name):m.end(name)]
    return m.group(name)


def names_it(text) -> bool:
    """Do the words name Apple TV ("Apple TV", "apple tv+", "AppleTV", "tv.apple.com")?"""
    return bool(text) and isinstance(text, str) and bool(_NAMES_RX.search(text))


def is_session(s) -> bool:
    """Is this media session Apple TV's (its app id has "AppleTV")?"""
    return "appletv" in (getattr(s, "app", "") or "").lower()


def clean_title(title: str | None) -> str:
    """The title alone: "Ted Lasso on Apple TV" -> "Ted Lasso", "the show Severance" ->
    "Severance" (filler at the ends only)."""
    t = " ".join(str(title or "").split()).strip(" .,!?\"'")
    t = re.sub(rf"(?i)\s+{_ON}\s+{_ATV}$", "", t)
    t = re.sub(rf"(?i)^{_ATV}\s+", "", t)
    t = re.sub(r"(?i)^(?:the (?:show|series|movie|film) |(?:show|series|movie|film) )", "", t)
    t = re.sub(r"(?i)\s+(?:please|now|for me)$", "", t)
    return t.strip(" .,!?\"'")


def core_title(title: str) -> str:
    """"Ted Lasso season 2" -> "Ted Lasso": what the search and the match use (the
    page's Play / Resume picks the episode)."""
    core = _EPISODE_PART.sub("", title or "").strip()
    return core or (title or "").strip()


def _title_ok(title: str) -> bool:
    t = (title or "").lower().strip()
    return bool(t) and len(t) <= 80 and not _GENERIC.match(t) and not names_it(t)


def _strip_atv(t: str, with_it: bool) -> str:
    """The words without the Apple TV name (and its "on" / "pe"): "pause apple tv" ->
    "pause it" / "pause"; "apple tv full screen" -> "it full screen" / "full screen"."""
    rx = rf"(?:\s+(?:on|in|for|of|at|from|pe|par|mein|me|ka|ki|ke))?\s+{_ATV}(?:\s+ko)?(?=\s|$)"
    out = re.sub(rx, " it" if with_it else " ", " " + t)
    return " ".join(out.split())


_LANE_OPS = {"pause": "pause", "play": "play", "next": "next", "next_episode": "next",
             "previous": "previous", "full_screen": "full_screen",
             "exit_full_screen": "exit_full_screen", "forward": "forward", "back": "back"}
# Unnamed requests Apple TV takes only while its window is in front: the player keys.
# Play / pause / volume with no app named stay the fast lane's and Claude's (what plays
# decides; rule 39 for volume).
_FRONT_OPS = {"full_screen", "exit_full_screen", "forward", "back"}


def _control(t: str, named: bool):
    """(action, args) for a player request about Apple TV, else None. The words go
    through the fast lane's own grammar (fastlane.parse) with the name taken out."""
    from . import fastlane
    cands = [_strip_atv(t, True), _strip_atv(t, False)] if named else [t]
    for c in cands:
        try:
            req = fastlane.parse(c)
        except Exception:
            log.debug("apple tv: fastlane.parse failed on %r", c, exc_info=True)
            req = None
        if req is None or req.app is not None:
            continue
        if req.lane == "volume":
            if not named:
                return None
            args = {"direction": req.direction, "app": "apple tv"}
            if req.direction == "set":
                args["level"] = int(req.value)
            return "volume", args
        op = _LANE_OPS.get(req.lane)
        if op is None or req.kind == "music":
            return None
        if not named and op not in _FRONT_OPS:
            return None
        args = {"op": op}
        if op in ("forward", "back") and req.value:
            args["seconds"] = int(req.value)
        return "appletv", args
    return None


def _match_one(text: str | None, d=None):
    cased = _clean_cased(text)
    t = cased.lower()
    if not t or len(t) > 140:
        return None
    if names_it(t):
        for rx in _SEARCH_FORMS:
            m = rx.match(t)
            if m:
                title = clean_title(_group(m, cased))
                if _title_ok(title):
                    return "appletv", {"op": "search", "title": title}
        for rx in _TITLE_FORMS:
            m = rx.match(t)
            if m:
                title = clean_title(_group(m, cased))
                if _title_ok(title):
                    return "appletv", {"op": "play_title", "title": title}
                return "appletv", {"op": "play"}          # "play something on Apple TV"
        for rx in _OPEN_TITLE_FORMS:
            m = rx.match(t)
            if m:
                title = clean_title(_group(m, cased))
                if _title_ok(title):
                    return "appletv", {"op": "open_title", "title": title}
        for rx in _OPEN_FORMS:
            if rx.match(t):
                return "appletv", {"op": "open"}
        return _control(t, True)
    # Not named: the player keys, only with Apple TV's window in front.
    got = _control(t, False)
    if got is None:
        return None
    try:
        front = _desk(d).front_is_app()
    except Exception:
        front = False
    return got if front else None


def title_pending(d=None) -> bool:
    """Did Apple TV just ask "Which show or film?" (within ANSWER_S)?"""
    with _lock:
        at = _pending.get("at")
    return at is not None and _desk(d).clock() - at <= ANSWER_S


def _ask_title(d=None) -> None:
    with _lock:
        _pending.clear()
        _pending["at"] = _desk(d).clock()


def _done_asking() -> None:
    with _lock:
        _pending.clear()


def answer_title(text: str | None) -> str | None:
    """His answer to "Which show or film?" as a title, else None ("never mind", a new
    command, another app named)."""
    cased = _clean_cased(text)
    t = cased.lower()
    if not t or _ANSWER_NOT.match(t):
        return None
    m = re.match(rf"^{_PLAY_V} ", t)
    if m and len(cased) == len(t):
        cased, t = cased[m.end():], t[m.end():]
    if _COMMAND_START.match(t) or _OTHER_APPS.search(t) or len(t.split()) > 12:
        return None
    title = clean_title(cased)
    return title if _title_ok(title) else None


def match(text: str, alt: str | None = None):
    """(action, args) for a clear Apple TV request (a whole request, rule 27), else None.
    Also his answer to Apple TV's own "Which show?" while it is fresh. When a second
    hearing exists and names something else entirely, Claude decides (brain.sanity_check
    still lands Apple TV choices here)."""
    if title_pending():
        title = answer_title(text)
        _done_asking()
        if title:
            log.info("apple tv: %r answers 'Which show?'", text)
            return "appletv", {"op": "play_title", "title": title}
    got = _match_one(text)
    if got is None:
        return None
    if alt and alt.strip() and got[0] == "appletv":
        other = _match_one(alt)
        if other is None and not names_it(alt):
            return None
        if other is not None and (other[0], other[1].get("op")) != (got[0], got[1].get("op")):
            return None
    return got


def asks(text: str):
    """After Claude answered "I can't", asked back or searched: the same whole requests
    match() takes."""
    return _match_one(text)


_PLAY_TOOLS = ("netflix_open", "youtube_play", "video", "spotify_play")


def route(text: str, tool: str, args: dict, *, alt: str | None = None,
          answering: bool = False, multi: bool = False):
    """Claude's choice for words about Apple TV, moved to the app (design note
    20:52: never the browser). None when it isn't about Apple TV or isn't one of these
    choices: the brain's usual checks decide. brain.sanity_check calls it and still
    requires a request to Jarvis (a design rule). A question about Apple TV that Claude
    searched the web for stays a web search. multi: one of several actions from one
    request ("open Apple TV and play X" as two tools): mapped by its own tool only."""
    args = dict(args or {})
    if tool in ACTIONS:
        return None
    if answering:
        if not title_pending():
            return None
        title = clean_title(str(args.get("title") or args.get("query") or "")) \
            or (answer_title(text) or "")
        if tool in _PLAY_TOOLS + ("youtube_search", "web_search", "open_app", "answer",
                                  "ask", "screen_task") and _title_ok(title):
            _done_asking()
            return "appletv", {"op": "play_title", "title": title}
        return None
    said = names_it(text) or names_it(alt)
    if not said:
        # Only the model's arguments say Apple TV: opening it is all that's taken.
        return ("appletv", {"op": "open"}) if tool == "open_app" and names_it(
            args.get("name")) else None
    got = None if multi else (_match_one(text) or (_match_one(alt) if alt else None))
    if got is not None:
        return got
    if tool == "open_app":
        return "appletv", {"op": "open"}
    if tool in _PLAY_TOOLS:
        title = clean_title(str(args.get("title") or args.get("query") or ""))
        return ("appletv", {"op": "play_title", "title": title}) if _title_ok(title) \
            else ("appletv", {"op": "play"})
    if tool == "media":
        op = {"play": "play", "pause": "pause", "play_pause": "play_pause", "next": "next",
              "previous": "previous"}.get(str(args.get("action") or ""))
        return ("appletv", {"op": op}) if op else None
    if tool == "next_episode":
        return "appletv", {"op": "next"}
    if tool == "app_control":
        action = str(args.get("action") or "")
        if action in ("full_screen", "exit_full_screen", "previous"):
            return "appletv", {"op": action}
        if action in ("next", "next_episode"):
            return "appletv", {"op": "next"}
        if action in ("forward", "back"):
            out = {"op": action}
            if args.get("seconds"):
                out["seconds"] = int(args["seconds"])
            return "appletv", out
    return None


# ---- remembered picks -----------------------------------------------------------------

def _words(s: str) -> list[str]:
    s = (s or "").lower().replace("&", " and ")
    s = re.sub(r"[’']", "", s)
    return [w for w in re.split(r"[^a-z0-9ऀ-ॿ]+", s) if w]


def _key(title: str) -> str:
    return " ".join(_words(core_title(title)))


def _load_notes() -> dict:
    try:
        got = json.loads(NOTES_FILE.read_text(encoding="utf-8"))
        return got if isinstance(got, dict) else {}
    except Exception:
        return {}


def remembered(title: str) -> str | None:
    """The result that played the last time this title was asked (its name as shown)."""
    got = _load_notes().get(_key(title))
    return got.get("result") if isinstance(got, dict) else None


def learn(title: str, result: str) -> None:
    """Remember which result played for this title. Only once Jarvis enabled the module:
    tests write nothing unless they point NOTES_FILE at a temp file and enable it."""
    if not _notes_on or not title or not result:
        return
    try:
        notes = _load_notes()
        notes[_key(title)] = {"result": result, "at": time.strftime("%Y-%m-%d %H:%M")}
        if len(notes) > 300:                      # keep the newest
            notes = dict(sorted(notes.items(), key=lambda kv: kv[1].get("at", ""))[-300:])
        NOTES_FILE.parent.mkdir(parents=True, exist_ok=True)
        NOTES_FILE.write_text(json.dumps(notes, indent=1, ensure_ascii=False),
                              encoding="utf-8")
    except Exception:
        log.debug("apple tv: couldn't save a remembered pick", exc_info=True)


# ---- reading its window ---------------------------------------------------------------

def _kind(c) -> str:
    try:
        return c.ControlTypeName or ""
    except Exception:
        return ""


def _name(c) -> str:
    try:
        return (c.Name or "").strip()
    except Exception:
        return ""


def _aid(c) -> str:
    try:
        return c.AutomationId or ""
    except Exception:
        return ""


def _kids(c) -> list:
    try:
        return list(c.GetChildren())
    except Exception:
        return []


def _rect(c):
    try:
        r = c.BoundingRectangle
        return (int(r.left), int(r.top), int(r.right), int(r.bottom))
    except Exception:
        return None


def _offscreen(c) -> bool:
    try:
        return bool(c.IsOffscreen)
    except Exception:
        return False


def _enabled(c) -> bool:
    try:
        return bool(getattr(c, "IsEnabled", True))
    except Exception:
        return True


# UI Automation pattern ids (uiautomation.PatternId). uiautomation 2.0.29 only gives
# GetInvokePattern() & co. to some control classes (a GroupControl has none), so the
# generic GetPattern(id) first, the named getter for anything else (the tests' fakes).
_PATTERNS = {"invoke": (10000, "GetInvokePattern"), "value": (10002, "GetValuePattern"),
             "select": (10010, "GetSelectionItemPattern"),
             "scroll": (10017, "GetScrollItemPattern")}
_WAIT = 0.05               # uiautomation sleeps 0.5 s after each action by default


def _pattern(c, which: str):
    pid, getter = _PATTERNS[which]
    fn = getattr(c, "GetPattern", None)
    if fn is not None:
        try:
            p = fn(pid)
            if p is not None:
                return p
        except Exception:
            pass
    g = getattr(c, getter, None)
    if g is None:
        return None
    try:
        return g()
    except Exception:
        return None


def _call(p, method: str, *args) -> None:
    """A pattern's action without uiautomation's default half-second wait after it."""
    import inspect
    fn = getattr(p, method)
    try:
        takes_wait = "waitTime" in inspect.signature(fn).parameters
    except (TypeError, ValueError):
        takes_wait = False
    if takes_wait:
        fn(*args, waitTime=_WAIT)
    else:
        fn(*args)


def _invoke(c) -> bool:
    try:
        p = _pattern(c, "invoke")
        if p is None:
            return False
        _call(p, "Invoke")
        return True
    except Exception:
        log.debug("apple tv: invoke failed on %r", _name(c), exc_info=True)
        return False


def _select(c) -> bool:
    try:
        p = _pattern(c, "select")
        if p is None:
            return False
        _call(p, "Select")
        return True
    except Exception:
        return False


def _scroll_into_view(c) -> None:
    try:
        p = _pattern(c, "scroll")
        if p is not None:
            _call(p, "ScrollIntoView")
    except Exception:
        pass


# The parts of the window that are never results: WinUI's NavigationView pane and the
# search box's suggestion list.
_SKIP_AIDS = {"PaneRoot", "PaneContentGrid", "MenuItemsHost", "FooterMenuItemsHost",
              "SuggestionsList", "SuggestionsPopup", "PaneHeaderContentBorder",
              "PaneCustomContentBorder", "FooterContentBorder"}


def _skip_pane(c) -> bool:
    return _aid(c) in _SKIP_AIDS


def _walk(root, *, limit: int = MAX_NODES, max_depth: int = MAX_DEPTH, skip=None):
    """(control, depth, ancestors) under `root`, in document order, by GetChildren only;
    at most `limit` controls; subtrees of controls `skip` says yes to are left out."""
    stack = [(k, 1, ()) for k in reversed(_kids(root))]
    n = 0
    while stack and n < limit:
        c, d, path = stack.pop()
        n += 1
        yield c, d, path
        if d >= max_depth or (skip is not None and skip(c)):
            continue
        kids = _kids(c)
        if kids:
            p2 = path + (c,)
            stack.extend((k, d + 1, p2) for k in reversed(kids))


_NAV = re.compile(r"(?i)^(?:home|watch now|apple tv\+?|apple tv plus|store|library|search|"
                  r"mls|mls season pass|sports|movies|tv shows|kids|channels|up next|"
                  r"recently added|downloaded|genres|settings|account|back|go back|"
                  r"navigation|open navigation|close navigation|menu)$")
_NAV_KINDS = {"ListItemControl", "TabItemControl", "ButtonControl", "HyperlinkControl",
              "MenuItemControl", "TreeItemControl"}
_BUTTONS = {"ButtonControl", "SplitButtonControl", "HyperlinkControl", "MenuItemControl",
            "CheckBoxControl"}
_SEARCH_WORD = re.compile(r"(?i)\bsearch|searchbox|search_box|searchtextbox")
_SIGNIN = re.compile(r"(?i)\b(?:sign ?in|log ?in|sign ?up|create (?:an? )?(?:apple )?"
                     r"(?:account|id)|apple account|apple id|password)\b")
_WELCOME = re.compile(r"(?i)\bwelcome to apple tv\b|^get started$|\bterms and conditions\b")
_MONEY = re.compile(
    r"(?i)\b(?:buy|rent|rental|purchase|pre-?order|subscribe|subscription|free trial|"
    r"try (?:it |\w+ )?free|start (?:your )?(?:free )?trial|get apple tv|get apple one|"
    r"upgrade|redeem|gift|add to cart|check ?out|pay|payment|billing|accept (?:the )?"
    r"(?:free )?(?:trial|offer)|join (?:now|apple)|unlock|price)\b|[$€£₹"
    r"¥]\s?\d|\b\d+(?:[.,]\d+)?\s?(?:rs|inr|usd)\b")
_PLAY = re.compile(r"(?i)^(?:play|resume|continue(?: watching)?|watch now|watch|start "
                   r"watching|keep watching|play episode|play movie|play film)\b")
_RESUME = re.compile(r"(?i)^(?:resume|continue(?: watching)?|keep watching)\b")
_NOT_PLAY = re.compile(r"(?i)\b(?:trailers?|preview|teaser|clips?|bonus|extras?|sneak peek|"
                       r"behind the scenes|featurette|playlist|play next|up next|add to|"
                       r"next episode|watchlist)\b")
# The player's own buttons (one look reads them all: player_controls). No bare "Back" /
# "Forward": a page's Back button would leave the page.
_PLAYER_RX = {
    "play": re.compile(r"(?i)^(?:play|resume)$"),
    "pause": re.compile(r"(?i)^pause$"),
    "full": re.compile(r"(?i)^(?:enter |go )?full ?(?:screen|window)$|^maximi[sz]e video$"),
    "exit_full": re.compile(r"(?i)^(?:exit|leave|close) full ?(?:screen|window)$|"
                            r"^back to window$|^restore window$"),
    "skip_fwd": re.compile(r"(?i)^(?:(?:skip|jump|seek) (?:forward|ahead)|fast forward|"
                           r"forward \d+ seconds?)(?: \d+ seconds?)?$"),
    "skip_back": re.compile(r"(?i)^(?:(?:skip|jump|seek) back(?:ward)?|rewind|"
                            r"back \d+ seconds?)(?: \d+ seconds?)?$"),
    "next": re.compile(r"(?i)^(?:next episode|play next episode|skip to next episode)$"),
}
_FULL_AID = re.compile(r"(?i)full ?(?:screen|window)")
_VIEW_KEYS = ("full", "exit_full", "skip_fwd", "skip_back")
# Controls whose focus makes Space unsafe (Space presses a focused button, ticks a box).
_PRESSABLE = {"ButtonControl", "HyperlinkControl", "ListItemControl", "MenuItemControl",
              "CheckBoxControl", "RadioButtonControl", "SplitButtonControl",
              "TabItemControl", "EditControl", "ComboBoxControl", "TreeItemControl",
              "DataItemControl"}


def _is_search_box(c) -> bool:
    if _kind(c) not in ("EditControl", "ComboBoxControl"):
        return False
    try:
        help_ = c.HelpText or ""
    except Exception:
        help_ = ""
    return bool(_SEARCH_WORD.search(" ".join((_name(c), _aid(c), help_))))


def signals(root, limit: int = 1500) -> dict:
    """What of Apple TV's own UI is drawn, read-only: "search" (its search box), "nav"
    (a sidebar item: Home, Store, Library...), "player" (the player's buttons), "signin"
    / "welcome" (a sign-in or first-run screen), "count" (controls read)."""
    sig = {"search": False, "nav": False, "player": False, "signin": False,
           "welcome": False, "count": 0}
    for c, _, _ in _walk(root, limit=limit):
        sig["count"] += 1
        kind, name = _kind(c), _name(c)
        if _is_search_box(c):
            sig["search"] = True
        elif kind in _NAV_KINDS and _NAV.match(name):
            sig["nav"] = True
        elif kind == "ButtonControl" and any(rx.match(name) for rx in _PLAYER_RX.values()):
            sig["player"] = True
        if kind in ("ButtonControl", "HyperlinkControl") and _SIGNIN.search(name):
            sig["signin"] = True
        if kind in ("TextControl", "ButtonControl") and _WELCOME.search(name):
            sig["welcome"] = True
        if sig["search"] and sig["nav"]:
            break
    sig["ready"] = sig["search"] or sig["nav"] or sig["player"]
    sig["blocked"] = (sig["signin"] or sig["welcome"]) and not sig["ready"]
    return sig


def _sig_text(sig: dict) -> str:
    parts = [k for k in ("search", "nav", "player", "signin", "welcome") if sig.get(k)]
    return (", ".join(parts) or "nothing known") + f", {sig.get('count', 0)} controls"


def player_controls(root) -> dict:
    """The player's own buttons in one look: play, pause, full, exit_full, skip_fwd,
    skip_back, next (the first of each), and "view": a player is showing (a full-screen
    or skip button is there), so its Play / Pause are the player's, not a page's."""
    out: dict = {}
    if root is None:
        return {"view": False}
    for c, _, _ in _walk(root, skip=_skip_pane):
        if _kind(c) not in _BUTTONS:
            continue
        name = _name(c)
        if _MONEY.search(name) or _SIGNIN.search(name):
            continue
        for key, rx in _PLAYER_RX.items():
            if key not in out and name and rx.match(name):
                out[key] = c
        if not name and "full" not in out and _FULL_AID.search(_aid(c)):
            out["full"] = c                      # an unnamed toggle known by its id
    out["view"] = any(k in out for k in _VIEW_KEYS)
    return out


def find_search_box(root):
    """(box, its ancestors) or (None, ()). A box named / labelled "Search" first; else
    the window's only text box."""
    edits = []
    for c, _, path in _walk(root):
        if _is_search_box(c):
            return c, path
        if _kind(c) == "EditControl":
            edits.append((c, path))
    return edits[0] if len(edits) == 1 else (None, ())


def _query_button(box_path):
    """The search box's own "search" button (WinUI's AutoSuggestBox: QueryButton)."""
    for anc in reversed(box_path[-3:]):
        for c, _, _ in _walk(anc, limit=60, max_depth=4):
            if _kind(c) != "ButtonControl":
                continue
            if _aid(c) == "QueryButton" or re.match(r"(?i)^(?:search|submit search|go)$",
                                                     _name(c)):
                return c
    return None


# ---- matching a result to the title ---------------------------------------------------

def _first_part(label: str) -> str:
    """"Ted Lasso, Comedy, TV Show" / "Ted Lasso - Season 1" / "Ted Lasso. 2020" ->
    "Ted Lasso" (the title part of a result's name)."""
    return re.split(r",|\s[-–·|]\s|\.\s", label or "", maxsplit=1)[0].strip()


def score(query: str, label: str) -> float:
    """How well a result's name fits the title asked, 0-1."""
    q = _words(query)
    first = _words(_first_part(label))
    whole = _words(label)
    if not q or not whole:
        return 0.0
    qs = " ".join(q)
    if qs == " ".join(first) or qs == " ".join(whole):
        return 1.0
    if " ".join(whole).startswith(qs + " ") or " ".join(first).startswith(qs + " "):
        return 0.9

    def has(w: str, pool: list[str]) -> bool:
        return w in pool or any(len(w) > 3 and difflib.SequenceMatcher(None, w, p).ratio()
                                >= 0.85 for p in pool)
    cover = sum(1 for w in q if has(w, whole)) / len(q)
    ref = " ".join(first) or " ".join(whole)
    seq = difflib.SequenceMatcher(None, qs, ref).ratio()
    return round(0.6 * cover + 0.4 * seq, 3)


@dataclass
class Hit:
    score: float
    order: int
    target: object
    name: str
    offscreen: bool = False


_CLICKABLE = {"ListItemControl", "ButtonControl", "HyperlinkControl", "DataItemControl",
              "TreeItemControl"}
# A tile drawn by a repeater can be a plain group: its text's group, close above it.
_TILE_GROUPS = {"GroupControl", "CustomControl"}


def _tile_of(path: tuple):
    """The clickable part a result's text sits in: the nearest clickable ancestor, else a
    group at most 3 levels up; None (a page's own heading is no result)."""
    for a in reversed(path):
        if _kind(a) in _CLICKABLE:
            return a
    for a in list(reversed(path))[:3]:
        if _kind(a) in _TILE_GROUPS:
            return a
    return None


def results(root, title: str, prefer: str | None = None) -> list[Hit]:
    """The results that fit the title, best first: a control's own name, or a text in
    it (a tile's own name can be its data class's), its clickable tile the target.
    Sidebar, suggestions, prices, sign-in and action buttons ("Play Ted Lasso") left
    out; the one that played last time (prefer) first."""
    hits: list[Hit] = []
    seen = set()
    for i, (c, _, path) in enumerate(_walk(root, skip=_skip_pane)):
        kind = _kind(c)
        if kind not in _CLICKABLE and kind != "TextControl":
            continue
        name = _name(c)
        if not name or _NAV.match(name) or _MONEY.search(name) or _SIGNIN.search(name) \
                or _PLAY.match(name) or _is_search_box(c):
            continue
        s = score(title, name)
        if s < MIN_SCORE:
            continue
        target = c if kind in _CLICKABLE else _tile_of(path)
        if target is None:
            continue
        key = (_kind(target), _rect(target), _name(target))
        if key in seen:
            continue
        seen.add(key)
        preferred = bool(prefer) and _words(_first_part(name)) == _words(
            _first_part(prefer))
        if preferred:
            s += 0.5
        hits.append(Hit(s, i, target, name, _offscreen(target)))
        if preferred or (s >= 1.0 and not prefer and not hits[-1].offscreen):
            break          # nothing can beat it: the rest of a big page isn't read
    hits.sort(key=lambda h: (-h.score, h.offscreen, h.order))
    return hits


def page_buttons(root, before: frozenset = frozenset()) -> dict:
    """A title's page: its first Play / Resume / Continue (not a trailer), and what it
    offers that is money (Buy, Rent, Subscribe, a trial, a price) or a sign-in. Buttons
    in `before` (there before the result was opened) don't count."""
    out = {"play": None, "play_name": "", "money": "", "signin": ""}
    if root is None:
        return out
    for c, _, _ in _walk(root, skip=_skip_pane):
        if _kind(c) not in ("ButtonControl", "HyperlinkControl", "SplitButtonControl"):
            continue
        name = _name(c)
        if not name or (_kind(c), name, _rect(c)) in before or not _enabled(c):
            continue
        if _MONEY.search(name):
            out["money"] = out["money"] or name
        elif _SIGNIN.search(name):
            out["signin"] = out["signin"] or name
        elif out["play"] is None and _PLAY.match(name) and not _NOT_PLAY.search(name):
            out["play"], out["play_name"] = c, name
            break                 # its first Play is the one pressed; the rest can wait
    return out


def _buttons_now(root) -> frozenset:
    if root is None:
        return frozenset()
    return frozenset((_kind(c), _name(c), _rect(c)) for c, _, _ in _walk(root, skip=_skip_pane)
                     if _kind(c) in ("ButtonControl", "HyperlinkControl",
                                     "SplitButtonControl") and _name(c))


# ---- the real world -------------------------------------------------------------------

class Desktop:
    """Apple TV's window, its UI Automation tree, Windows' media list, its sound, keys and
    the mouse, for real. Tests replace DESKTOP with a fake one."""

    def clock(self) -> float:
        return time.monotonic()

    def sleep(self, s: float) -> None:
        time.sleep(s)

    def say(self, status: str, text: str | None = None) -> None:
        try:
            from . import progress
            progress.say(status, text)
        except Exception:
            log.debug("apple tv: couldn't show progress", exc_info=True)

    _pid_cache: tuple = (0.0, frozenset())

    def pids(self) -> set:
        """AppleTV.exe's processes. A found set is kept 2 s (listing every process takes
        ~100 ms on this PC; the waits look every 0.25 s)."""
        import psutil
        at, found = self._pid_cache
        if found and time.monotonic() - at < 2.0 and all(psutil.pid_exists(p) for p in found):
            return set(found)
        found = frozenset(p.pid for p in psutil.process_iter(["name"])
                          if (p.info["name"] or "").lower() == EXE)
        self._pid_cache = (time.monotonic(), found)
        return set(found)

    def age(self) -> float | None:
        """Seconds since Apple TV started, None when it isn't running."""
        import psutil
        try:
            times = [p.info["create_time"] for p in psutil.process_iter(["name", "create_time"])
                     if (p.info["name"] or "").lower() == EXE and p.info["create_time"]]
        except Exception:
            return None
        return max(0.0, time.time() - min(times)) if times else None

    def window(self) -> int:
        """Its main window (Windows' own list, topmost first), 0 when none."""
        pids = self.pids()
        if not pids:
            return 0
        from .winfocus import top_windows
        for hwnd, pid, title in top_windows():
            if pid in pids and title.strip():
                return int(hwnd)
        return 0

    def root(self, hwnd: int):
        import uiautomation as auto
        try:
            return auto.ControlFromHandle(hwnd)
        except Exception:
            log.debug("apple tv: no UI Automation for its window", exc_info=True)
            return None

    def launch(self) -> None:
        timing.effect()
        subprocess.Popen(["explorer.exe", f"shell:AppsFolder\\{APP_ID}"])

    def minimized(self, hwnd: int) -> bool:
        return bool(ctypes.windll.user32.IsIconic(hwnd))

    def bring_up(self, hwnd: int) -> bool:
        from .winfocus import bring_up
        return bring_up(hwnd)

    def front(self) -> int:
        return int(ctypes.windll.user32.GetForegroundWindow() or 0)

    def front_is_app(self) -> bool:
        from .control import _exe
        hwnd = self.front()
        return bool(hwnd) and _exe(hwnd) == EXE

    def is_full(self, hwnd: int) -> bool:
        from .control import _is_full
        return _is_full(hwnd)

    def press(self, hwnd: int, keys: str) -> bool:
        """One shortcut to its window, only while it is in front (control._press checks
        right before the press)."""
        from .control import _press, parse_keys
        mods, key = parse_keys(keys)
        try:
            _press(hwnd, mods, key, 1)
            return True
        except RuntimeError as e:
            log.info("apple tv: %s not pressed (%s)", keys, e)
            return False

    def focused(self):
        """The control with the keyboard focus as (kind, name, is it Apple TV's), or None
        when it can't be read."""
        import uiautomation as auto
        try:
            f = auto.GetFocusedControl()
            if f is None:
                return None
            return _kind(f), _name(f), f.ProcessId in self.pids()
        except Exception:
            return None

    def has_focus(self, ctrl) -> bool:
        try:
            return bool(ctrl.HasKeyboardFocus)
        except Exception:
            return False

    def set_focus(self, ctrl) -> bool:
        try:
            ctrl.SetFocus()
            return True
        except Exception:
            return False

    def set_value(self, ctrl, text: str) -> bool:
        try:
            p = _pattern(ctrl, "value")
            if p is None:
                return False
            _call(p, "SetValue", text)
            try:
                return (p.Value or "").strip().lower() == text.strip().lower()
            except Exception:
                return True
        except Exception:
            log.debug("apple tv: couldn't type in its search", exc_info=True)
            return False

    def sessions(self):
        """Apple TV's media sessions (a list), None when Windows' list can't be read."""
        from .media import shared
        try:
            return [s for s in shared().sessions() if is_session(s)]
        except Exception:
            log.debug("apple tv: media list unreadable", exc_info=True)
            return None

    def act(self, cmd: str, s) -> bool:
        from .media import shared
        try:
            if cmd == "pause":
                return shared().pause([s]) == 1
            return shared().act(cmd, s)
        except Exception:
            log.debug("apple tv: media %s failed", cmd, exc_info=True)
            return False

    def sound(self, seconds: float) -> float:
        from .pcaudio import process_peak
        try:
            return process_peak((EXE,), seconds)
        except Exception:
            return 0.0

    def click(self, hwnd: int, ctrl) -> bool:
        """A left click in the middle of a control, only when Apple TV is in front, the
        point is inside its window and no other window sits on it; the cursor goes
        back."""
        from ctypes import wintypes
        user32 = ctypes.windll.user32
        r = _rect(ctrl)
        if r is None or r[2] - r[0] < 4 or r[3] - r[1] < 4:
            return False
        x, y = (r[0] + r[2]) // 2, (r[1] + r[3]) // 2
        if user32.GetForegroundWindow() != hwnd:
            return False
        wr = wintypes.RECT()
        if not user32.GetWindowRect(hwnd, ctypes.byref(wr)) or not (
                wr.left <= x < wr.right and wr.top <= y < wr.bottom):
            return False
        hit = user32.WindowFromPoint(wintypes.POINT(x, y))
        if not hit or user32.GetAncestor(hit, 2) != hwnd:            # GA_ROOT
            log.info("apple tv: something covers %d,%d; no click", x, y)
            return False
        cursor = wintypes.POINT()
        user32.GetCursorPos(ctypes.byref(cursor))
        try:
            from . import inputwatch
            inputwatch.own("click", x, y)
            user32.SetCursorPos(x, y)
            time.sleep(0.05)
            user32.mouse_event(0x0002, 0, 0, 0, 0)
            user32.mouse_event(0x0004, 0, 0, 0, 0)
            time.sleep(0.05)
            log.info("apple tv: clicked %r at %d,%d", _name(ctrl), x, y)
            return True
        finally:
            user32.SetCursorPos(cursor.x, cursor.y)

    def eyes_full_screen(self, hwnd: int) -> bool:
        """The last try: the eyes click the player's full-screen button (paid, rare)."""
        try:
            from . import eyes
            if eyes.get() is None:
                return False
            job = ("This is the Apple TV app playing a video. Make the video full screen: "
                   "move the mouse over the video so its controls show, then click the "
                   "full-screen button (top right of the video). Click nothing else.")
            worked, _ = eyes.fallback(job, hwnd, what="Apple TV",
                                      check=lambda: self.is_full(hwnd))
            return bool(worked)
        except Exception:
            log.debug("apple tv: the eyes couldn't make it full screen", exc_info=True)
            return False


DESKTOP = Desktop()


def _desk(d):
    return d if d is not None else DESKTOP


class _Stop(Exception):
    pass


def _stopped(cancel) -> bool:
    if cancel is None:
        return False
    try:
        return bool(cancel.is_set() if hasattr(cancel, "is_set") else cancel())
    except Exception:
        return False


def _check(cancel) -> None:
    if _stopped(cancel):
        raise _Stop()


class Restricted(str):
    """A refusal the box shows red ("Restricted", rule 32; agent.is_refusal reads it)."""
    restricted = True


def money_message(title: str, offer: str) -> Restricted:
    what = f"{title} needs" if title else "That needs"
    return Restricted(f"{what} buying, renting or a subscription on Apple TV (it offers "
                      f"\"{offer}\"). I never pay or subscribe: its page is open if you "
                      "want to do that yourself.")


SIGN_IN_MSG = "Apple TV wants you to sign in. Do that there yourself, then ask me again."


# ---- getting it ready -----------------------------------------------------------------

@dataclass
class Ready:
    hwnd: int
    root: object
    ready: bool
    cold: bool = False
    waited: float = 0.0
    signals: dict = field(default_factory=dict)


def ensure_ready(d=None, cancel=None, *, timeout: float | None = None) -> Ready:
    """Apple TV's window with its own UI drawn. Running and drawn: at once. Not running:
    started by its AppID, the box saying "Starting Apple TV", then looked at read-only
    every READY_POLL s until its sidebar, search box or player shows (a drawn window
    whose parts aren't known counts once steady for READY_SETTLE s, or at once when it
    has run for WARM_AFTER s). A sign-in or first-run screen ends the wait (blocked).
    Raises _Stop on "terminate"."""
    d = _desk(d)
    t0 = d.clock()
    _check(cancel)
    hwnd = d.window()
    cold = False
    if not hwnd:
        log.info("apple tv: not running (or no window); starting it")
        d.say("Starting Apple TV", None)
        d.launch()
        cold = True
    elif d.minimized(hwnd):
        d.bring_up(hwnd)
    end = t0 + (READY_TIMEOUT if timeout is None else timeout)
    root, sig = None, {}
    steady, since = None, 0.0
    said_wait = cold
    while True:
        _check(cancel)
        hwnd = d.window() or hwnd
        if hwnd:
            root = d.root(hwnd)
            sig = signals(root) if root is not None else {}
            if sig.get("ready") or sig.get("blocked"):
                return Ready(hwnd, root, bool(sig.get("ready")), cold, d.clock() - t0, sig)
            count = sig.get("count", 0)
            if count >= MIN_DRAWN:
                age = d.age()
                if not cold and age is not None and age >= WARM_AFTER:
                    log.info("apple tv: running %.0f s and drawn (%s)", age, _sig_text(sig))
                    return Ready(hwnd, root, True, cold, d.clock() - t0, sig)
                if steady is None or abs(count - steady) > 3:
                    steady, since = count, d.clock()
                elif d.clock() - since >= READY_SETTLE:
                    log.info("apple tv: drawn and steady (%s)", _sig_text(sig))
                    return Ready(hwnd, root, True, cold, d.clock() - t0, sig)
            if not said_wait:
                d.say("Waiting for Apple TV", None)
                said_wait = True
        if d.clock() >= end:
            log.warning("apple tv: not ready after %.0f s (%s)", d.clock() - t0,
                        _sig_text(sig) if hwnd else "no window")
            return Ready(hwnd, root, False, cold, d.clock() - t0, sig)
        d.sleep(READY_POLL)


def _not_ready(r: Ready) -> str:
    if not r.hwnd:
        return "Apple TV didn't open."
    if r.signals.get("signin"):
        return Restricted(SIGN_IN_MSG)
    if r.signals.get("welcome"):
        return "Apple TV is showing its welcome screen. Finish it there, then ask me again."
    return "Apple TV is open but still loading."


# ---- the flows ------------------------------------------------------------------------

def open_app(d=None, cancel=None) -> str | None:
    """"Open Apple TV": its window to the front; started and waited for when it isn't
    running. Never the website."""
    d = _desk(d)
    try:
        hwnd = d.window()
        if hwnd and not d.minimized(hwnd) and d.bring_up(hwnd):
            log.info("apple tv: running; its window is in front")
            return None
        r = ensure_ready(d, cancel)
    except _Stop:
        return STOPPED
    if r.hwnd:
        d.bring_up(r.hwnd)
    if r.ready:
        log.info("apple tv: open and ready in %.1f s", r.waited)
        return None
    return _not_ready(r)


def _wait_state(d, want: str, wait: float = STATE_WAIT, cancel=None) -> bool:
    """Does Apple TV reach "Playing" / "Paused" within `wait` s? Its media session says
    so; for "Playing" its sound counts too (Windows' list lagged Netflix by seconds,
    2026-11-21); with no session listed, silence counts as paused."""
    end = d.clock() + wait
    while True:
        _check(cancel)
        ss = d.sessions()
        if ss:
            if want == "Playing" and any(s.status == "Playing" for s in ss):
                return True
            if want == "Paused" and any(s.status == "Paused" for s in ss) and \
                    not any(s.status == "Playing" for s in ss):
                return True
        if want == "Playing" and d.sound(0.3) > SOUND:
            return True
        if want == "Paused" and not ss and d.sound(0.3) <= SOUND:
            return True
        if d.clock() >= end:
            return False
        d.sleep(0.2)


def _space_ok(d) -> bool:
    """Space only when the keyboard focus is in Apple TV and on nothing Space would press
    (a focused Buy or Rent button would be), or on the player's own Play / Pause."""
    f = d.focused()
    if f is None:
        return False
    kind, name, mine = f
    if not mine:
        return False
    if kind in _PRESSABLE:
        return kind == "ButtonControl" and bool(re.match(r"(?i)^(?:play|pause)$", name))
    return True


def _press_space(d, hwnd: int) -> bool:
    return d.bring_up(hwnd) and _space_ok(d) and d.press(hwnd, "space")


def pause(d=None, cancel=None) -> str | None:
    """Windows' pause for Apple TV's session, then the player's Pause, then Space;
    each checked."""
    d = _desk(d)
    try:
        ss = d.sessions()
        playing = [s for s in ss or [] if s.playing]
        if playing:
            if d.act("pause", playing[0]) and _wait_state(d, "Paused", cancel=cancel):
                return None
            log.info("apple tv: Windows' pause didn't take; its own controls")
        hwnd = d.window()
        if not hwnd:
            return "Apple TV isn't open."
        if not playing and d.sound(0.4) <= SOUND:
            return "Apple TV isn't playing."
        pc = player_controls(d.root(hwnd))
        btn = pc.get("pause") if pc.get("view") else None
        if btn is not None and _invoke(btn) and _wait_state(d, "Paused", cancel=cancel):
            return None
        if _press_space(d, hwnd) and _wait_state(d, "Paused", cancel=cancel):
            return None
        return "Apple TV didn't pause."
    except _Stop:
        return STOPPED


def play(d=None, cancel=None) -> object:
    """"Play / resume Apple TV": a paused Apple TV plays (its session, the player's Play,
    Space), checked. Nothing paused: open it (started if needed), then the player's Play
    or a Resume / Continue on screen, else "Which show or film?"."""
    from .tools import Failed, Question
    d = _desk(d)
    try:
        ss = d.sessions()
        if ss and any(s.playing for s in ss):
            return "Apple TV is already playing."
        paused = [s for s in ss or [] if s.status == "Paused"]
        if paused:
            if d.act("play", paused[0]) and _wait_state(d, "Playing", cancel=cancel):
                return None
            hwnd = d.window()
            if hwnd:
                pc = player_controls(d.root(hwnd))
                btn = pc.get("play") if pc.get("view") else None
                if btn is not None and _invoke(btn) and _wait_state(d, "Playing",
                                                                     cancel=cancel):
                    return None
                if _press_space(d, hwnd) and _wait_state(d, "Playing", cancel=cancel):
                    return None
            return Failed("Apple TV didn't start playing.",
                          ["Windows' play, the player's Play button and Space on the "
                           "paused Apple TV session; it stayed paused"], "not_started")
        r = ensure_ready(d, cancel)
        if r.hwnd:
            d.bring_up(r.hwnd)
        if not r.ready:
            return _not_ready(r)
        root = d.root(r.hwnd) or r.root
        pc = player_controls(root)
        btn = pc.get("play") if pc.get("view") else None
        if btn is None:
            got = page_buttons(root)
            if got["play"] is not None and _RESUME.match(got["play_name"]):
                btn = got["play"]
        if btn is not None:
            log.info("apple tv: pressing %r", _name(btn))
            if _invoke(btn) or d.click(r.hwnd, btn):
                if _wait_state(d, "Playing", wait=PLAY_WAIT, cancel=cancel):
                    return None
                return Failed("Apple TV didn't start playing.",
                              [f"pressed {_name(btn)!r} on its page; nothing played"],
                              "not_started")
        _ask_title(d)
        return Question("Which show or film on Apple TV?")
    except _Stop:
        return STOPPED


def play_pause(d=None, cancel=None):
    d = _desk(d)
    ss = d.sessions()
    if ss and any(s.playing for s in ss):
        return pause(d, cancel)
    return play(d, cancel)


def _activate(d, hwnd: int, ctrl) -> bool:
    """Open a result: its Invoke, else a click on it (a grid's tile often only selects
    through UI Automation), scrolled into view first."""
    if _invoke(ctrl):
        return True
    if _offscreen(ctrl):
        _scroll_into_view(ctrl)
    return d.click(hwnd, ctrl)


def search(d, r: Ready, title: str, cancel=None) -> str | None:
    """Type the title in Apple TV's search and send it. None when sent, else why not."""
    from .tools import Failed
    root = d.root(r.hwnd) or r.root
    box, path = find_search_box(root) if root is not None else (None, ())
    if box is None and root is not None:
        nav = next((c for c, _, _ in _walk(root) if _kind(c) in _NAV_KINDS and
                    re.match(r"(?i)^search$", _name(c))), None)
        if nav is not None:
            if not _invoke(nav) and not _select(nav):
                d.click(r.hwnd, nav)
            end = d.clock() + SEARCH_BOX_WAIT
            while box is None and d.clock() < end:
                _check(cancel)
                d.sleep(0.2)
                root = d.root(r.hwnd) or root
                box, path = find_search_box(root)
    if box is None:
        return Failed("I couldn't find Apple TV's search box.",
                      ["looked for its search box and the sidebar's Search; neither "
                       "showed"], "no_search")
    if not d.set_value(box, title):
        return Failed(f"I couldn't type {title} into Apple TV's search.",
                      ["its search box took no text through UI Automation"], "no_search")
    d.sleep(0.15)
    q = _query_button(path)
    if q is not None and _invoke(q):
        log.info("apple tv: searched %r (its search button)", title)
        return None
    if d.set_focus(box) and d.has_focus(box) and d.press(r.hwnd, "enter"):
        # Enter only into the search box itself: a search, nothing else (a design rule).
        log.info("apple tv: searched %r (Enter in its search box)", title)
        return None
    log.info("apple tv: typed %r; no search button and no focus for Enter", title)
    return None                      # it may search as it's typed: the results tell


def play_title(title: str, d=None, cancel=None, *, start: bool = True,
               only_search: bool = False) -> object:
    """"Play X on Apple TV": search, the best-fitting result, its Play / Resume, checked.
    start False: its page only ("open X on Apple TV"). only_search: the results only.
    Never a Buy / Rent / Subscribe / trial / sign-in control (a design rule)."""
    from .tools import Failed
    d = _desk(d)
    title = clean_title(title)
    if not _title_ok(title):
        return play(d, cancel)
    core = core_title(title)
    try:
        r = ensure_ready(d, cancel)
        if r.hwnd:
            d.bring_up(r.hwnd)
        if not r.ready:
            return _not_ready(r)
        d.say("Searching Apple TV", core)
        out = search(d, r, core, cancel)
        if out is not None:
            return out
        if only_search:
            return None
        prefer = remembered(core)
        end = d.clock() + (SEARCH_WAIT_COLD if r.cold else SEARCH_WAIT)
        hits: list[Hit] = []
        root = None
        while True:
            _check(cancel)
            d.sleep(0.3)
            root = d.root(r.hwnd)
            hits = results(root, core, prefer) if root is not None else []
            if hits or d.clock() >= end:
                break
        if not hits:
            return Failed(f"I couldn't find {title} on Apple TV. Its search is open.",
                          [f"searched Apple TV for {core!r}; no result's name fit it"])
        pick = hits[0]
        log.info("apple tv: %r -> result %r (score %.2f, %d fit)", core, pick.name,
                 pick.score, len(hits))
        d.say("Opening on Apple TV", pick.name)
        before = _buttons_now(root)
        if not _activate(d, r.hwnd, pick.target):
            return Failed(f"I found {pick.name} on Apple TV but couldn't open it.",
                          [f"result {pick.name!r} took neither Invoke nor a click"],
                          "not_started")
        if not start:
            return None
        end = d.clock() + DETAILS_WAIT
        money_at = None
        got = page_buttons(None)
        while True:
            _check(cancel)
            d.sleep(0.3)
            got = page_buttons(d.root(r.hwnd), before)
            if got["play"] is not None:
                break
            if got["money"] or got["signin"]:
                money_at = d.clock() if money_at is None else money_at
                if d.clock() - money_at >= MONEY_SETTLE:
                    break
            if d.clock() >= end:
                break
        if got["play"] is None:
            if got["money"]:
                log.info("apple tv: %r offers only %r; refused (a design rule)", pick.name,
                         got["money"])
                return money_message(pick.name, got["money"])
            if got["signin"]:
                return Restricted(SIGN_IN_MSG)
            return Failed(f"I opened {pick.name} on Apple TV but found no Play button.",
                          [f"opened result {pick.name!r}; its page showed no Play / "
                           "Resume / Continue"], "not_started")
        btn, name = got["play"], got["play_name"]
        d.say("Starting it", f"{pick.name}: {name}")
        log.info("apple tv: pressing %r on %r", name, pick.name)
        if not (_invoke(btn) or d.click(r.hwnd, btn)):
            return Failed(f"I couldn't press Play on {pick.name}.",
                          [f"{name!r} on {pick.name!r} took neither Invoke nor a click"],
                          "not_started")
        if not _wait_state(d, "Playing", wait=PLAY_WAIT, cancel=cancel):
            return Failed(f"I pressed {name} on {pick.name}, but it didn't start.",
                          [f"pressed {name!r} on {pick.name!r}; no Apple TV playback "
                           "showed in Windows' media list or its sound"], "not_started")
        learn(core, pick.name)
        return None
    except _Stop:
        return STOPPED


def _full_within(d, hwnd: int, want: bool, wait: float = FULL_WAIT) -> bool:
    end = d.clock() + wait
    while True:
        if d.is_full(hwnd) == want:
            return True
        if d.clock() >= end:
            return False
        d.sleep(0.25)


FULL_KEYS = ("f11",)       # users report F11 does nothing there; the one key tried
EXIT_KEYS = ("esc",)


def full_screen(d=None, *, quiet: bool = False) -> str | None:
    """The player's own full-screen button (Invoke), checked; then F11; then the eyes.
    Nothing pressed when it already is (it toggles). quiet: after a start (no
    "already")."""
    d = _desk(d)
    hwnd = d.window()
    if not hwnd:
        return "Apple TV isn't open."
    if d.is_full(hwnd):
        return None if quiet else "It's already full screen."
    if d.front() != hwnd and not d.bring_up(hwnd):
        return "I couldn't bring Apple TV to the front."
    d.sleep(0.4)                                   # the player draws its controls
    btn = player_controls(d.root(hwnd)).get("full")
    if btn is not None and _invoke(btn) and _full_within(d, hwnd, True):
        log.info("apple tv: full screen (its button)")
        return None
    for keys in FULL_KEYS:
        if d.is_full(hwnd):
            return None
        if d.front() == hwnd and d.press(hwnd, keys) and _full_within(d, hwnd, True):
            log.info("apple tv: full screen (%s)", keys)
            return None
    if d.is_full(hwnd) or d.eyes_full_screen(hwnd):
        return None
    return "Apple TV didn't go full screen."


def exit_full_screen(d=None) -> str | None:
    """The player's exit button (or its full-screen toggle), then Esc; checked."""
    d = _desk(d)
    hwnd = d.window()
    if not hwnd:
        return "Apple TV isn't open."
    if not d.is_full(hwnd):
        return "It isn't full screen."
    pc = player_controls(d.root(hwnd))
    btn = pc.get("exit_full") or pc.get("full")
    if btn is not None and _invoke(btn) and _full_within(d, hwnd, False):
        return None
    for keys in EXIT_KEYS:
        if (d.front() == hwnd or d.bring_up(hwnd)) and d.press(hwnd, keys) and \
                _full_within(d, hwnd, False):
            return None
    return "Apple TV didn't leave full screen."


def _button_step(name: str) -> int:
    m = re.search(r"(?i)(\d+) ?(?:seconds?|secs?|s)\b", name or "")
    return int(m.group(1)) if m else SEEK_STEP


def seek(op: str, seconds: int | None = None, d=None, cancel=None) -> str | None:
    """Forward / back: its own skip buttons (Invoke; a button that says "15 seconds"
    steps 15), else the arrow keys at 10 s each."""
    d = _desk(d)
    hwnd = d.window()
    if not hwnd:
        return "Apple TV isn't open."
    want = int(seconds or SEEK_STEP)
    btn = player_controls(d.root(hwnd)).get("skip_fwd" if op == "forward" else "skip_back")
    if btn is not None:
        step = _button_step(_name(btn))
        presses = max(1, min(MAX_SEEK, round(want / step)))
        done = 0
        while done < presses and not _stopped(cancel) and _invoke(btn):
            done += 1
            d.sleep(0.08)
        if done == presses:
            return None
        if done:
            return STOPPED if _stopped(cancel) else None
    if d.front() != hwnd and not d.bring_up(hwnd):
        return "I couldn't bring Apple TV to the front."
    key = "right" if op == "forward" else "left"
    for _ in range(max(1, min(MAX_SEEK, round(want / SEEK_STEP)))):
        if _stopped(cancel):
            return STOPPED
        if not d.press(hwnd, key):
            return "Apple TV isn't in front any more, so I stopped."
    return None


def skip_track(op: str, d=None, cancel=None) -> str | None:
    """Next / previous: Windows' media session, else the player's Next Episode."""
    d = _desk(d)
    ss = d.sessions() or []
    target = ([s for s in ss if s.playing] or ss)[:1]
    if target and d.act(op, target[0]):
        return None
    hwnd = d.window()
    if op == "next" and hwnd:
        btn = player_controls(d.root(hwnd)).get("next")
        if btn is not None and _invoke(btn):
            return None
    if not target and not hwnd:
        return "Apple TV isn't open."
    return "Apple TV can't skip from here."


# ---- plans ----------------------------------------------------------------------------

def _full_on(cfg: dict | None) -> bool:
    g = ((cfg or {}).get("general") or {})
    return bool(_CFG.get("full_screen", True)) and bool(g.get("video_full_screen", True))


def then_full_screen(run, cfg: dict | None = None, d=None):
    """A video Apple TV started goes full screen (rule 53, like Netflix): only when it
    started (None back)."""
    def wrapped():
        out = run()
        if out is None and _full_on(cfg):
            return full_screen(d, quiet=True)
        return out
    return wrapped


def make_plan(op: str, title: str = "", seconds: int | None = None, *, tools=None, d=None):
    """The Plan for one Apple TV op (labels like Netflix's)."""
    from . import tools as T
    tl = tools if tools is not None else _TOOLS
    cancel = getattr(tl, "cancel", None)
    cfg = getattr(tl, "cfg", None) or {}
    op = str(op or "").strip()
    if op not in OPS:
        raise T.ToolError(f"Apple TV can't {op.replace('_', ' ') or 'do that'}.")
    title = clean_title(title)
    if op in ("play_title", "open_title", "search") and not _title_ok(title):
        op = "play" if op == "play_title" else "open"

    def timed(run):
        def wrapped():
            t0 = time.perf_counter()
            try:
                return run()
            finally:
                log.info("apple tv: %s ran in %.0f ms", op, (time.perf_counter() - t0) * 1000)
        return wrapped
    if op == "open":
        return T.Plan("Opening Apple TV", timed(lambda: open_app(d, cancel)))
    if op == "play":
        return T.Plan("▶  Apple TV", timed(then_full_screen(lambda: play(d, cancel),
                                                                 cfg, d)))
    if op == "play_pause":
        return T.Plan("Play / pause  ·  Apple TV",
                      timed(then_full_screen(lambda: play_pause(d, cancel), cfg, d)))
    if op == "pause":
        return T.Plan("Pause  ·  Apple TV", timed(lambda: pause(d, cancel)))
    if op == "play_title":
        return T.Plan(f"▶  Apple TV  ·  {title}", timed(then_full_screen(
            lambda: play_title(title, d, cancel), cfg, d)))
    if op == "open_title":
        return T.Plan(f"Apple TV  ·  {title}",
                      timed(lambda: play_title(title, d, cancel, start=False)))
    if op == "search":
        return T.Plan(f"Apple TV  ·  search {title}",
                      timed(lambda: play_title(title, d, cancel, only_search=True)))
    if op == "full_screen":
        return T.Plan("Apple TV  ·  full screen", timed(lambda: full_screen(d)))
    if op == "exit_full_screen":
        return T.Plan("Apple TV  ·  exit full screen", timed(lambda: exit_full_screen(d)))
    if op in ("forward", "back"):
        secs = max(1, min(int(seconds or SEEK_STEP), SEEK_STEP * MAX_SEEK))
        return T.Plan(f"Apple TV  ·  {op} {secs} s",
                      timed(lambda: seek(op, secs, d, cancel)))
    return T.Plan(f"{op.capitalize()}  ·  Apple TV",
                  timed(lambda: skip_track(op, d, cancel)))


def plan(name: str, args: dict):
    """The Plan for appletv {op, title, seconds}; None for other names."""
    if name not in ACTIONS:
        return None
    args = dict(args or {})
    return make_plan(str(args.get("op") or ""), str(args.get("title") or ""),
                     args.get("seconds"))


# ---- the feature-module contract ------------------------------------------------------

def enable(cfg: dict | None = None, tools=None) -> None:
    """Called once by extras.enable_all (never in tests): [appletv] settings, the app's
    Tools (stop word, config), remembered picks written from now on."""
    global _CFG, _TOOLS, _notes_on
    _CFG = {**DEFAULTS, **(cfg or {})}
    if tools is not None:
        _TOOLS = tools
    _notes_on = True


def stop() -> None:
    _done_asking()


COMMANDS = [
    {"bucket": "videos", "action": "appletv",
     "say": ["open Apple TV", "play Ted Lasso on Apple TV", "Apple TV pe Severance chalao",
             "open Apple TV and play Slow Horses", "search Apple TV for Severance",
             "open Silo on Apple TV"],
     "does": "Apple TV in its own app on this PC, never the website: opens it, finds the "
             "show or film by name, presses its Play or Resume and goes full screen.",
     "notes": ["never buys, rents or subscribes", "goes full screen",
               "'terminate' stops it", "asks back when vague"]},
    {"bucket": "videos", "action": "appletv",
     "say": ["pause Apple TV", "resume Apple TV", "Apple TV full screen",
             "exit full screen on Apple TV", "skip 30 seconds on Apple TV",
             "next episode on Apple TV"],
     "does": "Apple TV's player: play, pause, full screen, skip and next episode, through "
             "Windows' media controls and the app's own buttons.",
     "notes": ["full screen and skip work on Apple TV in front without naming it"]},
]
