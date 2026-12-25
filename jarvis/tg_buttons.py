"""Tap-to-run buttons for the Telegram bot (design note: "show me some options based
on whatever I last asked it to do, so that I can just tap on them ... I don't have to type
every time").

Four things, all returning plain Telegram markup dicts (telegram_link / apphooks send them):

- `after(text, reply, last)`: an inline keyboard under the reply to a command: follow-ups
  that fit what just ran, "Again", what he usually does next, what he usually does at
  this time of day.
- `remote()`: the /menu remote-control panel (inline keyboard, fixed ids that never expire).
- `home_keyboard()`: a persistent reply keyboard of his most used safe commands.
- `options(question)`: buttons for a question that lists choices (yes / no, profiles...).

`resolve(data)` turns a tapped callback_data back into the command text, which then goes
through the normal Telegram path, so every rule still applies. Every fixed phrase here is
one Jarvis's local lanes decide (tests/test_tg_buttons.py checks each through the real
matchers), so a tap costs no model call. Nothing here can offer a delete, a message, an
email, a close, money, a password, a shutdown, a screen task, typed text or "allowed,
allowed" (a design rule): allowlisted tools only, plus a word check on every text.

Off until `enable()`. Keeps everything in memory: no data file, nothing written.
"""
from __future__ import annotations

import logging
import re
import secrets
import threading
import time
from collections import Counter, OrderedDict
from datetime import datetime
from pathlib import Path

from .config import DATA_DIR

log = logging.getLogger("jarvis")

DEFAULTS = {
    "enabled": True,
    "ttl_s": 1800.0,            # a button's command stays valid this long (30 min)
    "max_tokens": 200,          # ids kept in memory
    "max_buttons": 6,           # per reply
    "label_len": 24,
    "home_max": 8,              # his keyboard under the message box
    "home_min": 3,              # fewer than this = no keyboard
    "home_refresh_s": 600.0,    # rebuilt at most this often
    "home_min_uses": 2,
    "days": 30,                 # history read
    "max_rows": 6000,           # newest rows only
}

_S: dict = {"on": False, "cfg": dict(DEFAULTS), "now": time.time, "patterns": None,
            "top": None, "rows": None, "tg": None, "data_dir": None, "sync": False}
_lock = threading.RLock()
_tokens: "OrderedDict[str, tuple[str, float]]" = OrderedDict()   # id -> (text, expires)
_by_text: dict[str, str] = {}
_home: dict = {"at": None, "kb": None, "busy": False, "book": {}}


def enable(cfg: dict | None = None, **fakes) -> None:
    """Turn it on. fakes (tests): patterns = a patterns table dict, now = a clock
    returning epoch seconds, top = his top commands (texts or (text, count)), rows =
    command-log rows, tg = Telegram rows (habits.telegram_rows format), data_dir."""
    with _lock:
        _S["cfg"] = dict(DEFAULTS, **(cfg or {}))
        _S["on"] = bool(_S["cfg"].get("enabled", True))
        _S["now"] = fakes.get("now") or time.time
        for k in ("patterns", "top", "rows", "tg", "data_dir"):
            _S[k] = fakes.get(k)
        # With any fake history the keyboard is built on the caller's thread.
        _S["sync"] = any(fakes.get(k) is not None for k in ("top", "rows", "tg", "data_dir"))
        _tokens.clear()
        _by_text.clear()
        _home.update(at=None, kb=None, busy=False, book={})


def disable() -> None:
    with _lock:
        _S.update(on=False, cfg=dict(DEFAULTS), now=time.time, patterns=None, top=None,
                  rows=None, tg=None, data_dir=None, sync=False)
        _tokens.clear()
        _by_text.clear()
        _home.update(at=None, kb=None, busy=False, book={})


def enabled() -> bool:
    return bool(_S["on"])


def _now() -> float:
    return float(_S["now"]())


def _cfg(key: str):
    return _S["cfg"].get(key, DEFAULTS[key])


# ---- the fixed phrases ----------------------------------------------------------------
# key -> (button label, the command text). Each text is one Jarvis decides locally
# (fastlane, commands, quicklane or a feature module); tests/test_tg_buttons.py proves it.

P: dict[str, tuple[str, str]] = {
    "pause": ("Pause", "pause"),
    "resume": ("Resume", "resume"),
    "next": ("Next", "next"),
    "prev": ("Previous", "previous"),
    "next_song": ("Next song", "next song"),
    "prev_song": ("Previous song", "previous song"),
    "next_ep": ("Next episode", "next episode"),
    "vol_up": ("Volume up", "volume up"),
    "vol_down": ("Volume down", "volume down"),
    "mute": ("Mute", "mute"),
    "unmute": ("Unmute", "unmute"),
    "fs": ("Full screen", "full screen"),
    "nfs": ("Exit full screen", "exit full screen"),
    "scroll_down": ("Scroll down", "scroll down"),
    "scroll_up": ("Scroll up", "scroll up"),
    "popcorn_on": ("Popcorn on", "open popcorn"),
    "popcorn_off": ("Popcorn off", "close popcorn"),
    "cinema_on": ("Cinema on", "open cinema"),
    "cinema_off": ("Cinema off", "close cinema"),
    "jukebox_on": ("Jukebox on", "open jukebox"),
    "jukebox_off": ("Jukebox off", "close jukebox"),
    "lock": ("Lock PC", "lock the PC"),
    "whats_next": ("What's next", "what's next"),
    "today": ("My day", "what's on my plate today"),
    "guardian_log": ("Guardian log", "what did the Guardian do"),
    "timer_left": ("Time left", "timer left"),
    "timer_cancel": ("Cancel timer", "cancel the timer"),
    "bright_up": ("Brighter", "brightness up"),
    "bright_down": ("Dimmer", "brightness down"),
    "screen1": ("To screen 1", "move this to screen 1"),
    "screen2": ("To screen 2", "move this to screen 2"),
    "screen3": ("To screen 3", "move this to screen 3"),
    "play_spotify": ("Resume Spotify", "play Spotify"),
    "play_netflix": ("Resume Netflix", "play Netflix"),
    "play_youtube": ("Resume YouTube", "play YouTube"),
    "play_prime": ("Resume Prime Video", "play Prime Video"),
    "play_hotstar": ("Resume JioHotstar", "play JioHotstar"),
}
FIXED_TEXTS = {t.lower() for _, t in P.values()}

# The panel for /menu, in rows. Ids are fixed ("b:r0"...) so an old panel never dies.
REMOTE_ROWS = [
    ["pause", "resume", "mute"],
    ["prev", "next", "next_ep"],
    ["vol_down", "vol_up", "unmute"],
    ["fs", "nfs"],
    ["scroll_up", "scroll_down"],
    ["popcorn_on", "popcorn_off"],
    ["cinema_on", "cinema_off"],
    ["lock", "whats_next"],
]
_REMOTE_KEYS = [k for row in REMOTE_ROWS for k in row]

# ---- what may be offered --------------------------------------------------------------

# Only these actions are ever suggested (or repeated). No type_text, add_task, timer set,
# whatsapp / email / screen_task, delete / close, money, shutdown, dictate, labels.
SUGGEST_TOOLS = frozenset({
    "media", "volume", "scroll", "window", "app_control", "open_app", "spotify_resume",
    "spotify_play", "youtube_play", "netflix_open", "streaming", "appletv", "next_episode",
    "pick_video", "pick_song", "playlist_song", "video", "phone_scene", "guardian", "stocks",
    "brightness",
    "audio_output", "open_place"})
# What "Again" may repeat: playing and moving things, never anything that creates.
AGAIN_TOOLS = frozenset({
    "media", "volume", "scroll", "window", "spotify_play", "spotify_resume", "youtube_play",
    "netflix_open", "streaming", "appletv", "next_episode", "pick_video", "pick_song",
    "playlist_song",
    "open_app", "brightness"})
# Fine to put on his keyboard (a tap with no argument to get wrong).
HOME_TOOLS = SUGGEST_TOOLS - {"open_place", "pick_video", "pick_song", "playlist_song",
                              "video"}

_NEVER = re.compile(
    r"\b(?:allowed|delet\w*|remov\w*|eras\w*|trash|wipe|format|uninstall|shut ?down|"
    r"power off|restart|reboot|log ?out|sign ?out|sign ?in|close|quit|terminate|e-?mail|"
    r"mail|message|whatsapp|telegram|send|post|tweet|reply|forward|type|typing|dictate|"
    r"password|pin|otp|cvv|card|pay|payment|buy|purchase|order|transfer|upi|bank|money|"
    r"rupees?|rs|subscribe|unsubscribe|permanent\w*|screen ?task|remind\w*|timer for|"
    r"set a timer)\b|[$₹]", re.I)
# Words that make a QUESTION off limits for buttons (deletes stay typed, rule 6).
_DANGER = re.compile(
    r"\ballowed\b|\bdelet\w*|\bremov\w*|\beras\w*|\btrash\b|\bwipe\b|\buninstall\w*|"
    r"\bshut ?down\b|\blog ?out\b|\bsign ?out\b|\bpassword\b|\bpin\b|\botp\b|\bcvv\b|"
    r"\bcard\b|\bpay\w*|\bbuy\b|\bpurchas\w*|\border\b|\btransfer\b|\bupi\b|\bbank\b|"
    r"\bmoney\b|\bsend\w*|\bpost\w*|\be-?mail\b|\baccount\b|\bpermanent\w*|[$₹]", re.I)
# For one choice (a title or a name: "Money Heist" is fine, "delete all" is not).
_OPT_BAD = re.compile(r"\ballowed\b|\bdelet\w*|\bpassword\b|\bshut ?down\b|\bclose\b|\bquit\b|"
                      r"\buninstall\w*|\bsend\b|\btype\b|[$₹]", re.I)
_EMOJI = re.compile("[\U0001F000-\U0001FFFF←-⇿⌀-⏿☀-➿"
                    "⬀-⯿️‍]")
_GENERIC_LABELS = {"play from the drives", "open a folder", "youtube", "search the web"}


def _norm(text: str) -> str:
    return re.sub(r"[^a-z0-9 ]+", "", str(text or "").lower().replace("'", "")).strip()


def _ok_text(text: str | None) -> bool:
    """Is this command text fine to put on a button? The fixed phrases always are."""
    t = " ".join(str(text or "").split())
    if not t or len(t) > 120 or t.startswith("/"):
        return False
    if t.lower() in FIXED_TEXTS:
        return True
    if _NEVER.search(t):
        return False
    try:
        from .habits import safe_words
        # "play my liked songs" is a playlist, not the like tier's "like" (brain.liked_songs)
        return bool(safe_words(re.sub(r"\bliked songs?\b", "songs", t, flags=re.I)))
    except Exception:
        log.debug("tg_buttons: safety check failed", exc_info=True)
        return False


def _choice_ok(text: str) -> bool:
    """One choice from a question (a name or title): lighter than _ok_text, so
    "Money Heist" passes and "delete all" does not."""
    t = " ".join(str(text or "").split())
    if not t or len(t) > 40 or _OPT_BAD.search(t):
        return False
    try:
        from .habits import safe_words
        return bool(safe_words(t))
    except Exception:
        return False


def _plain(label: str) -> str:
    return " ".join(_EMOJI.sub("", str(label or "")).split())


def _short(text: str, n: int | None = None) -> str:
    """A button label from a command text: first letter up, cut at a word, no emoji."""
    n = n or _cfg("label_len")
    t = _plain(text).strip(" .,!?;:\"'")
    if not t:
        return ""
    t = t[0].upper() + t[1:]
    if len(t) <= n:
        return t
    cut = t[:n].rsplit(" ", 1)[0]
    return (cut if len(cut) >= 4 else t[:n]).strip(" ,.-")


# ---- tokens ---------------------------------------------------------------------------

def _token(text: str, loose: bool = False) -> str:
    """callback_data for a command text: "b:" + a short random id, valid ttl_s. Same text
    again while valid keeps its id (so a re-sent keyboard doesn't fill the table)."""
    now = _now()
    key = ("\x00" if loose else "") + text        # loose: a choice (a title), see resolve
    with _lock:
        _sweep(now)
        tid = _by_text.get(key)
        if tid and tid in _tokens:
            _tokens.move_to_end(tid)
            _tokens[tid] = (key, now + _cfg("ttl_s"))
            return "b:" + tid
        while True:
            tid = secrets.token_urlsafe(5)
            if tid not in _tokens and not tid.startswith("r"):
                break
        _tokens[tid] = (key, now + _cfg("ttl_s"))
        _by_text[key] = tid
        while len(_tokens) > _cfg("max_tokens"):
            old, (otext, _) = _tokens.popitem(last=False)
            if _by_text.get(otext) == old:
                del _by_text[otext]
        return "b:" + tid


def _sweep(now: float) -> None:
    for tid in [k for k, (_, exp) in _tokens.items() if exp <= now]:
        text = _tokens.pop(tid)[0]
        if _by_text.get(text) == tid:
            del _by_text[text]


def resolve(data: str) -> str | None:
    """The command text for a tapped callback_data, or None (unknown, expired, off)."""
    if not _S["on"] or not isinstance(data, str) or not data.startswith("b:"):
        return None
    tid = data[2:]
    if len(data.encode("utf-8", "replace")) > 64 or not tid:
        return None
    if data == MOVE_DATA:
        return "/move"
    if re.fullmatch(r"r\d{1,2}", tid):
        i = int(tid[1:])
        return P[_REMOTE_KEYS[i]][1] if i < len(_REMOTE_KEYS) else None
    now = _now()
    with _lock:
        _sweep(now)
        hit = _tokens.get(tid)
        if not hit:
            return None
        key = hit[0]
    text = key.lstrip("\x00")
    if key.startswith("\x00"):
        return text if _choice_ok(text) else None
    return text if _ok_text(text) else None


# ---- keyboards ------------------------------------------------------------------------

def _rows_of(buttons: list[dict]) -> list[list[dict]]:
    n = len(buttons)
    if n == 0:
        return []
    wide = any(len(b["text"]) > 14 for b in buttons)
    per = 2 if (wide or n == 4) else 3
    return [buttons[i:i + per] for i in range(0, n, per)]


def _inline(items: list[tuple[str, str]], loose: bool = False) -> dict | None:
    """items: (label, command text) -> {"inline_keyboard": ...}."""
    buttons = []
    for label, text in items[:_cfg("max_buttons")]:
        label = _short(label)
        if label and text:
            buttons.append({"text": label, "callback_data": _token(text, loose)})
    return {"inline_keyboard": _rows_of(buttons)} if buttons else None


def remote() -> dict:
    """The /menu panel: a remote control. Fixed ids "b:r0".. that resolve() always knows."""
    rows, i = [], 0
    for row in REMOTE_ROWS:
        out = []
        for key in row:
            out.append({"text": P[key][0], "callback_data": f"b:r{i}"})
            i += 1
        rows.append(out)
    rows.append([{"text": MOVE_LABEL, "callback_data": MOVE_DATA}])
    return {"inline_keyboard": rows}


# ---- move a window to a screen (rule 82, design note) ------------------------------
# One tap: /move (or the "Move a window" button) lists his open windows with a button
# per other screen. Each button is "move <app> to screen N", which the quick lane decides
# with no model. Only apps the quick lane knows, so a tap does exactly what saying it would.

MOVE_LABEL = "Move a window"
MOVE_DATA = "b:mv"                          # fixed, like the remote's "b:rN"
MOVE_ROWS = 8


def _screens() -> list[int]:
    """The numbers of the screens that are on (2 and 3 while screen 1 is off, 2026-12-25)."""
    try:
        from . import control
        return [m["number"] for m in control.monitors()] or [1, 2, 3]
    except Exception:
        log.debug("tg_buttons: couldn't list the screens", exc_info=True)
        return [1, 2, 3]


def _open_windows() -> list:
    from . import livestate
    return livestate.build(deadline=time.monotonic()).windows     # windows only, no tabs


def move_panel(windows: list | None = None, screens: int | None = None) -> tuple[str, dict | None]:
    """(reply text, inline keyboard or None) for /move."""
    from .quicklane import _app
    if windows is None:
        try:
            windows = _open_windows()
        except Exception:
            log.info("tg_buttons: couldn't list the windows", exc_info=True)
            windows = []
    numbers = range(1, screens + 1) if screens else _screens()
    rows, lines, seen = [], [], set()
    for w in windows:
        name = _app(str(getattr(w, "app", "") or "").lower())
        if not name or name in seen:
            continue
        seen.add(name)
        on = getattr(w, "screen", None)
        buttons = []
        for s in numbers:
            text = f"move {name} to screen {s}"
            if s != on and _ok_text(text):
                buttons.append({"text": f"{name} to {s}", "callback_data": _token(text)})
        if buttons:
            rows.append(buttons)
            lines.append(f"{name}: screen {on}" if on else name)
        if len(rows) >= MOVE_ROWS:
            break
    if not rows:
        return "No window I can move is open.", None
    return "Move a window. Tap where it goes.\n" + "\n".join(lines), {"inline_keyboard": rows}


# ---- follow-ups that fit what just ran ------------------------------------------------

_SITE_KEYS = {"spotify": "play_spotify", "netflix": "play_netflix", "youtube": "play_youtube",
              "prime": "play_prime", "prime video": "play_prime", "hotstar": "play_hotstar",
              "jiohotstar": "play_hotstar"}
_PLAYS = {"youtube_play", "video", "pick_video", "netflix_open", "spotify_play",
          "spotify_resume", "pick_song", "playlist_song", "streaming", "appletv",
          "next_episode",
          "open_place"}


def _steps(last: dict) -> list[tuple[str, dict]]:
    tool = last.get("tool")
    args = last.get("args") if isinstance(last.get("args"), dict) else {}
    if tool == "steps":
        return [(s.get("tool"), dict(s.get("args") or {})) for s in args.get("steps") or []
                if isinstance(s, dict) and s.get("tool")]
    return [(tool, dict(args))] if tool else []


def _app_of(tool: str, a: dict) -> str:
    if tool in ("spotify_play", "spotify_resume", "pick_song", "playlist_song"):
        return "spotify"
    if tool == "netflix_open":
        return "netflix"
    if tool in ("youtube_play", "video", "pick_video"):
        return "youtube"
    if tool == "next_episode":
        return "netflix"
    if tool == "appletv":
        return "appletv"
    if tool == "streaming":
        return str(a.get("site") or "").lower()
    return str(a.get("app") or "").lower()


def _playing_keys(app: str) -> list[str]:
    if app == "spotify":
        return ["pause", "next_song", "prev_song", "vol_up", "vol_down"]
    if app in ("netflix", "prime", "prime video", "hotstar", "jiohotstar", "appletv",
               "vlc", "video player"):
        return ["pause", "next_ep", "fs", "vol_up", "vol_down"]
    return ["pause", "next", "fs", "vol_up", "vol_down"]


def _follow_keys(tool: str, a: dict) -> list[str]:
    """The fixed-phrase keys that fit an action just done (see P)."""
    app = _app_of(tool, a)
    act = str(a.get("action") or a.get("op") or "").lower()
    if tool == "media":
        if act == "pause":
            return [_SITE_KEYS.get(app, "resume")]
        if act == "mute":
            return ["unmute", "vol_up"]
        if act in ("next", "previous"):
            step = ["next_song", "prev_song"] if app == "spotify" else ["next", "prev"]
            return step + ["pause", "vol_up", "vol_down"]
        if act in ("play", "play_pause"):
            return _playing_keys(app)
        return []
    if tool == "streaming" or tool == "appletv":
        if "pause" in act:
            return [_SITE_KEYS.get(app, "resume")]
        return _playing_keys(app)
    if tool in _PLAYS:
        return _playing_keys(app)
    if tool == "volume":
        up = ["vol_up", "vol_down"]
        keys = up if str(a.get("direction")) != "down" else up[::-1]
        return keys + ["mute"]
    if tool == "scroll":
        return ["scroll_up", "scroll_down"] if a.get("direction") == "up" else \
            ["scroll_down", "scroll_up"]
    if tool == "window" and act == "move":
        cur = a.get("monitor")
        return [f"screen{n}" for n in (1, 2, 3) if n != cur]
    if tool == "app_control":
        if act == "full_screen":
            return ["nfs", "pause", "vol_up", "vol_down"]
        if act == "exit_full_screen":
            return ["fs", "pause"]
        return []
    if tool == "phone_scene":
        scene = str(a.get("scene") or "")
        on = str(a.get("state") or "On").lower() == "on"
        table = {"popcorn": ("popcorn_on", "popcorn_off"), "projector": ("cinema_on", "cinema_off"),
                 "speaker": ("jukebox_on", "jukebox_off")}.get(scene)
        return [table[1 if on else 0]] if table else []
    if tool == "timer":
        return ["timer_cancel"] if act == "left" else ["timer_left", "timer_cancel"]
    if tool == "brightness":
        return ["bright_up", "bright_down"]
    if tool == "guardian":
        return ["today", "guardian_log"] if a.get("ask") == "next" else ["whats_next"]
    return []


# ---- history: patterns and phrases ----------------------------------------------------

_STATIC_PHRASE = {"projector + speaker on": "open popcorn", "projector + speaker off": "close popcorn",
                  "projector on": "open cinema", "projector off": "close cinema",
                  "speaker on": "open jukebox", "speaker off": "close jukebox",
                  "next episode": "next episode"}
_LABEL_OK = re.compile(r"^(?:play|open|move|pause)\s+\S", re.I)


def _table() -> dict:
    if _S["patterns"] is not None:
        return _S["patterns"]
    try:
        from . import patterns
        return patterns.table() or {}
    except Exception:
        return {}


def _label(tool: str, args: dict) -> str | None:
    try:
        from . import patterns
        return patterns.label(tool, args)
    except Exception:
        return None


def _clean_heard(text: str) -> str:
    t = " ".join(str(text or "").split())
    t = re.sub(r"^(?:hey |ok |okay )?jarvis[,.!?\s]+", "", t, flags=re.I)
    return t.strip(" .!?,;")


def _read_history() -> tuple[list[dict], list[dict]]:
    if _S["rows"] is not None or _S["tg"] is not None:
        return list(_S["rows"] or []), list(_S["tg"] or [])
    from . import habits
    d = Path(_S["data_dir"] or DATA_DIR)
    rows = habits.read_jsonl(d / "command_log.jsonl")
    tg = habits.telegram_rows(habits.read_log_lines(d))
    return rows, tg


def _recent(rows: list[dict]) -> list[dict]:
    """Newest rows only, inside the days window; rows with no readable time are kept
    only when they are among the newest."""
    cut = _now() - _cfg("days") * 86400
    out = []
    for r in rows[-_cfg("max_rows"):]:
        try:
            ts = datetime.strptime(r["t"], "%Y-%m-%d %H:%M:%S").timestamp()
        except (KeyError, ValueError, TypeError):
            out.append(r)
            continue
        if ts >= cut:
            out.append(r)
    return out


def _row_ok(r: dict, tools: frozenset) -> list[tuple[str, dict]] | None:
    """A clean, finished, single-action row of an allowed tool -> its (tool, args)."""
    if not str(r.get("outcome") or "").startswith("done"):
        return None
    if r.get("source") in ("wake", "owner") or r.get("answering") or r.get("second_try"):
        return None
    heard = _clean_heard(r.get("heard"))
    if not heard:
        return None
    other = _clean_heard(r.get("heard_2"))
    if other and _norm(other) != _norm(heard):
        return None                            # the two hearings disagree: not a clean phrase
    steps = _steps({"tool": r.get("tool"), "args": r.get("args")})
    if len(steps) != 1 or steps[0][0] not in tools:
        return None
    tool, args = steps[0]
    if tool == "app_control":
        try:
            from .habits import safe_controls
            if args.get("action") not in safe_controls():
                return None
        except Exception:
            return None
    return steps


def _phrases(rows: list[dict], tg: list[dict]) -> tuple[dict[str, Counter], Counter]:
    """(label -> Counter of the words he used, Counter of every clean phrase), Telegram
    typing counted double (those are exact words)."""
    by_label: dict[str, Counter] = {}
    every: Counter = Counter()
    for weight, group in ((1, _recent(rows)), (2, tg)):
        for r in group:
            steps = _row_ok(r, SUGGEST_TOOLS)
            if not steps:
                continue
            said = _clean_heard(r.get("heard"))
            if not _ok_text(said):
                continue
            every[said] += weight
            lab = _label(*steps[0])
            if lab:
                by_label.setdefault(lab, Counter())[said] += weight
    return by_label, every


def _book() -> dict[str, str]:
    """label -> the words he most often used for it (built with the keyboard, once)."""
    if _home["at"] is None:
        home_keyboard()
    return _home.get("book") or {}


def _phrase_for(label: str) -> str | None:
    """A command text for a patterns label ("play Liked Songs on Spotify")."""
    low = label.lower()
    if low.startswith("exit full screen"):
        return P["nfs"][1]
    if low.startswith("full screen"):
        return P["fs"][1]
    if label in _STATIC_PHRASE:
        return _STATIC_PHRASE[label]
    if label in _GENERIC_LABELS:
        return None
    said = _book().get(label)
    if said and _ok_text(said):
        return said
    if _LABEL_OK.match(label) and _ok_text(label):
        return label
    return None


def _last_label(last: dict) -> str | None:
    st = _steps(last)
    return _label(*st[-1]) if st else None


def _pattern_next(last: dict) -> list[str]:
    try:
        from . import patterns
        lab = _last_label(last)
        if not lab:
            return []
        got = patterns.next_after(_table(), lab)
        phrase = _phrase_for(got[0]) if got else None
        return [phrase] if phrase else []
    except Exception:
        log.debug("tg_buttons: patterns failed", exc_info=True)
        return []


def _by_time() -> list[str]:
    try:
        from . import patterns
        data = _table()
        band = patterns.band(datetime.fromtimestamp(_now()).hour)
        counter = (data.get("by_time") or {}).get(band) or {}
        out = []
        for lab, n in Counter(counter).most_common(8):
            if n < patterns.MIN_COUNT or patterns._REACTIVE.match(lab):
                continue
            ph = _phrase_for(lab)
            if ph:
                out.append(ph)
        return out
    except Exception:
        log.debug("tg_buttons: by_time failed", exc_info=True)
        return []


def _label_for(text: str) -> str:
    low = text.strip().lower()
    for lab, t in P.values():
        if t.lower() == low:
            return lab
    return _short(text)


# ---- after a command ------------------------------------------------------------------

def after(text: str, reply: str, last: dict | None) -> dict | None:
    """The inline keyboard to attach to the reply for a command, or None."""
    if not _S["on"]:
        return None
    try:
        asked = options(reply) if reply else None
        if asked:
            return asked
        if reply and reply.strip().endswith("?"):
            return None                               # Jarvis asked something: no follow-ups
        if not last or not last.get("ok", True):
            return None
        tool = last.get("tool")
        if not tool or tool in ("ignore", "answer", "ask"):
            return None
        steps = _steps(last)
        if not steps:
            return None
        ltool, largs = steps[-1]
        seen: set[str] = set()

        def pick(pairs: list[tuple[str, str]]) -> list[tuple[str, str]]:
            out = []
            for label, cmd in pairs:
                n = _norm(cmd)
                if n and n not in seen and _ok_text(cmd):
                    seen.add(n)
                    out.append((label, cmd))
            return out

        said = _norm(text)
        follow = []
        if ltool in SUGGEST_TOOLS or ltool == "timer":
            follow = pick([P[k] for k in _follow_keys(ltool, largs)])
        again = []
        paused = re.search(r"pause|mute", str(largs.get("action") or largs.get("op") or ""))
        if (text or "").strip() and all(t in AGAIN_TOOLS for t, _ in steps) and not paused:
            again = pick([("Again", text.strip())])
        nxt = pick([(_label_for(ph), ph) for ph in _pattern_next(last) if _norm(ph) != said])
        usual = pick([(_label_for(ph), ph) for ph in _by_time() if _norm(ph) != said])
        room = _cfg("max_buttons")
        items = follow[:max(1, room - len(again) - len(nxt))] + again + nxt
        items = (items + usual)[:room]
        return _inline(items)
    except Exception:
        log.exception("tg_buttons: after failed")
        return None


# ---- his keyboard ---------------------------------------------------------------------

def _build_home() -> dict | None:
    cfg = _S["cfg"]
    top = _S["top"]
    book: dict[str, str] = {}
    if top is not None:
        every = Counter()
        for x in top:
            every[str(x if isinstance(x, str) else x[0])] += 1 if isinstance(x, str) else int(x[1])
    else:
        rows, tg = _read_history()
        by_label, every = _phrases(rows, tg)
        for lab, c in by_label.items():
            book[lab] = sorted(c.items(), key=lambda kv: (-kv[1], len(kv[0])))[0][0]
    _home["book"] = book
    seen: set[str] = set()
    picks: list[str] = []
    for said, n in sorted(every.items(), key=lambda kv: (-kv[1], len(kv[0]))):
        if n < cfg.get("home_min_uses", 2) and top is None:
            continue
        words = said.split()
        if len(said) > 30 or len(words) > 5 or not _ok_text(said):
            continue
        if top is None and said.lower() in {t.lower() for t in picks}:
            continue
        key = _norm(said)
        if key in seen:
            continue
        seen.add(key)
        picks.append(said)
        if len(picks) >= cfg["home_max"]:
            break
    if len(picks) < cfg["home_min"]:
        return None
    labels = [(_plain(p)[:1].upper() + _plain(p)[1:]) for p in picks]
    rows_kb = [[{"text": t} for t in labels[i:i + 2]] for i in range(0, len(labels), 2)]
    rows_kb.append([{"text": MOVE_LABEL}])                           # opens /move (a design rule)
    return {"keyboard": rows_kb, "resize_keyboard": True, "is_persistent": True}


def _rebuild_home() -> None:
    try:
        kb = _build_home()
    except Exception:
        log.exception("tg_buttons: home keyboard failed")
        kb = None
    with _lock:
        _home.update(kb=kb, at=_now(), busy=False)


def home_keyboard() -> dict | None:
    """His most used safe commands as a persistent reply keyboard (labels are the command
    text), or None without enough history. Cached; rebuilt at most every home_refresh_s,
    in the background once a first one exists."""
    if not _S["on"]:
        return None
    with _lock:
        at = _home["at"]
        fresh = at is not None and _now() - at < _cfg("home_refresh_s")
        if fresh:
            return _home["kb"]
        if _home["busy"]:
            return _home["kb"]
        _home["busy"] = True
        background = at is not None and not _S["sync"]
    if background:
        threading.Thread(target=_rebuild_home, daemon=True, name="tg-home").start()
        return _home["kb"]
    _rebuild_home()
    return _home["kb"]


# ---- questions with choices -----------------------------------------------------------

_YN = re.compile(r"^(?:type|should|shall|do|did|does|is|are|can|will|would|want|use|open|play|"
                 r"continue|go ahead|ok)\b", re.I)
_LISTS = [re.compile(r"\bI see[:,]?\s+(?P<seg>.+)$", re.I),
          re.compile(r"\b(?:did|do) you mean[:,]?\s+(?P<seg>.+)$", re.I),
          re.compile(r"\b(?:between|one of|options?|choices?)[:,]?\s+(?P<seg>.+)$", re.I),
          re.compile(r":\s+(?P<seg>[^:]+)$")]
_NONE = {"none", "neither", "something else", "anything else", "other", "others", "nothing"}


def _split_options(seg: str) -> list[str]:
    seg = seg.strip().rstrip("?.! ")
    parts = re.split(r",\s*(?:or\s+)?|\s+or\s+", seg)
    out, seen = [], set()
    for p in parts:
        p = re.sub(r"^(?:and|or|maybe|either)\s+", "", p.strip().strip("\"'`.?! "), flags=re.I)
        p = p.strip("\"'`.?! ")
        n = len(p.split())
        if not p or n > 6 or len(p) > 40 or p.lower() in _NONE or p.lower() in seen:
            continue
        seen.add(p.lower())
        out.append(p)
    return out


def options(question: str) -> dict | None:
    """Buttons for a question that lists choices (or asks yes / no): each button's command
    text is the choice itself, which is how it would be typed. Never for a question about
    "allowed, allowed", deleting, sending, money or passwords."""
    if not _S["on"]:
        return None
    q = " ".join(str(question or "").split())
    if not q or len(q) > 400 or "?" not in q:
        return None
    choices: list[str] = []
    lead = q                                   # the question without its list of choices
    for rx in _LISTS:
        m = rx.search(q)
        if m:
            choices = _split_options(m.group("seg"))
            if len(choices) >= 2:
                lead = q[:m.start("seg")]
                break
    if len(choices) < 2 and not _YN.match(q) and re.search(r"\bor\b", q):
        if re.search(r"\bprofile\b|^which\b", q, re.I) or len(q.split()) <= 12:
            choices = _split_options(q.split("?")[0])
            lead = ""
    if _DANGER.search(lead if len(choices) >= 2 else q):
        return None
    if len(choices) >= 2:
        if re.search(r"\bprofile\b", q, re.I):
            choices = [c for c in choices if not re.search(r"\bkids?\b", c, re.I)]
        try:
            from .habits import safe_words
            choices = [c for c in choices if safe_words(c) and not _OPT_BAD.search(c)]
        except Exception:
            choices = []
        choices = choices[:_cfg("max_buttons")]
        if len(choices) >= 2:
            return _inline([(c, c) for c in choices], loose=True)
        return None
    if _DANGER.search(q):
        return None
    if q.endswith("?") and _YN.match(q) and len(q) <= 200:
        return _inline([("Yes", "yes"), ("No", "no")], loose=True)
    return None
