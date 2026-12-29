"""Tap-to-run buttons for the Telegram bot (design note: "show me some options based
on whatever I last asked it to do, so that I can just tap on them ... I don't have to type
every time").

Four things, all returning plain Telegram markup dicts (telegram_link / apphooks send them):

- `home_keyboard()`: ONE persistent reply keyboard, rebuilt and sent with every command
  reply (`after()`): up to 4 buttons that fit what he just did (by voice or Telegram), then
  what he does most, recent days counting more. Actions are grouped by what was DONE
  (tool + args), never by the heard words, so a mishearing can't become a button.
- `remote()`: the /menu remote-control panel (inline keyboard, fixed ids that never expire).
- `options(question)`: buttons for a question that lists choices (yes / no, profiles...).
- `move_panel()`: /move.

A keyboard button's words arrive as a typed command; `resolve(data)` turns a tapped
callback_data back into one. Both go through the normal Telegram path, so every rule still
applies. Nothing here can offer a delete, a message, an email, a close, money, a password, a
shutdown, a screen task, typed text or "allowed, allowed" (a design rule): only the actions
`_say` names, plus a word check on every text.

Off until `enable()`. Reads the command log once, then only what was added; writes nothing.
"""
from __future__ import annotations

import ast
import json
import logging
import re
import secrets
import threading
import time
from collections import Counter, OrderedDict
from datetime import datetime
from pathlib import Path

from . import titlemask
from .config import DATA_DIR

log = logging.getLogger("jarvis")

DEFAULTS = {
    "enabled": True,
    "ttl_s": 1800.0,            # a button's command stays valid this long (30 min)
    "max_tokens": 200,          # ids kept in memory
    "max_buttons": 6,           # choices under a question
    "label_len": 24,
    "home_max": 8,              # suggestions on the keyboard
    "home_min": 4,              # fewer from his history (a new PC): fixed phrases fill up
    "related_max": 4,           # of them, for what he just did
    "max_rows": 6000,           # newest actions kept
}

# The ranking (tuned 2026-12-29 on the older half of his month).
HALF_LIFE_D = 10.0              # a use this old counts half
SAME_HOUR = 0.5                 # extra weight for a use within 2 hours of this time of day
RELATED_S = 6 * 3600.0          # after this long, "what he just did" no longer counts
NEXT_S = 1800.0                 # two actions this close: one followed the other
HABIT_D = 21.0                  # a habit: used on two different days, and again in this long

_S: dict = {"on": False, "cfg": dict(DEFAULTS), "now": time.time, "rows": None, "tg": None,
            "data_dir": None, "uses": None, "log": None, "pos": 0}
_lock = threading.RLock()
_tokens: "OrderedDict[str, tuple[str, float]]" = OrderedDict()   # id -> (text, expires)
_by_text: dict[str, str] = {}


def enable(cfg: dict | None = None, **fakes) -> None:
    """Turn it on. fakes (tests): now = a clock returning epoch seconds, rows = command-log
    rows, tg = Telegram rows (telegram_rows format), data_dir."""
    with _lock:
        _S["cfg"] = dict(DEFAULTS, **(cfg or {}))
        _S["on"] = bool(_S["cfg"].get("enabled", True))
        _S["now"] = fakes.get("now") or time.time
        for k in ("rows", "tg", "data_dir"):
            _S[k] = fakes.get(k)
        _S.update(uses=None, log=None, pos=0)
        _tokens.clear()
        _by_text.clear()


def disable() -> None:
    enable({"enabled": False})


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
    "timer_left": ("Time left", "timer left"),
    "timer_cancel": ("Cancel timer", "cancel the timer"),
    "bright_up": ("Brighter", "brightness up"),
    "bright_down": ("Dimmer", "brightness down"),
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


def safe_words(text: str | None) -> bool:
    """His words ask for nothing in either safety tier (a design rule): not the hard tier
    (agent.hard_request, brain.must_refuse) and not the easier one (agent.easy_request:
    close, sign in, consent, account actions, settings). Can't tell: no."""
    if not text:
        return True
    try:
        from .agent import easy_request, hard_request
        from .brain import must_refuse
        return not (hard_request(text) or easy_request(text) or must_refuse(text))
    except Exception:
        log.debug("tg_buttons: couldn't check the safety tiers", exc_info=True)
        return False


_TG = re.compile(r"^(\d{4}-\d\d-\d\d \d\d:\d\d:\d\d),\d+ INFO telegram (.+?) -> (\w+) "
                 r"(\{.*\})\s*$")
_LINE_T = re.compile(r"^(\d{4}-\d\d-\d\d \d\d:\d\d:\d\d),\d+ ")


def _ts(t: str | None) -> float:
    try:
        return datetime.strptime(str(t), "%Y-%m-%d %H:%M:%S").timestamp()
    except (TypeError, ValueError):
        return 0.0


def read_jsonl(path: Path) -> list[dict]:
    rows = []
    for p in (path.with_name(path.name + ".1"), path):      # the rotated one first
        try:
            with open(p, encoding="utf-8") as f:
                for line in f:
                    line = line.strip()
                    if not line:
                        continue
                    try:
                        row = json.loads(line)
                    except ValueError:
                        continue
                    if isinstance(row, dict) and not titlemask.hid(row):
                        rows.append(row)
        except OSError:
            continue
    return rows


def read_log_lines(data_dir: Path) -> list[str]:
    out: list[str] = []
    for name in ("jarvis.log.2", "jarvis.log.1", "jarvis.log"):
        try:
            with open(Path(data_dir) / name, encoding="utf-8", errors="replace") as f:
                out.extend(f.readlines())
        except OSError:
            continue
    return out


def telegram_rows(lines) -> list[dict]:
    """His Telegram commands from data/jarvis.log* (apphooks: "telegram 'Next' -> media
    {'action': 'next'}"). The log keeps no outcome: "done" unless a failure line follows
    before the next command; things the phone may not run are left out."""
    from .apphooks import PHONE_BLOCKED
    out: list[dict] = []
    for i, raw in enumerate(lines):
        m = _TG.match(raw.rstrip("\n"))
        if not m:
            continue
        try:
            text, args = ast.literal_eval(m.group(2)), ast.literal_eval(m.group(4))
        except (ValueError, SyntaxError, TypeError, MemoryError, RecursionError):
            continue                    # a line that nests deeply is skipped too (hunt 2026-12-03)
        if not isinstance(text, str) or not isinstance(args, dict) or titlemask.hid([text, args]):
            continue
        name = m.group(3)
        if name in PHONE_BLOCKED:
            continue
        outcome = "done"
        t0 = _ts(m.group(1))
        for later in lines[i + 1:i + 40]:
            lt = _LINE_T.match(later)
            if lt and _ts(lt.group(1)) - t0 > 20:
                break
            if " INFO telegram '" in later or ' INFO telegram "' in later:
                break
            if "telegram: the command failed" in later or "Traceback" in later:
                outcome = "failed"
                break
        out.append({"t": m.group(1), "heard": text, "tool": name, "args": args,
                    "source": "telegram", "outcome": outcome})
    return out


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


# ---- what he did ----------------------------------------------------------------------
# A use is (epoch, hour, tool, button text or None): what was DONE, after resolving.

_NO_ACTION = (None, "", "ignore", "answer", "ask", "conversation", "answer_to_module")
_FAILED = re.compile(r"\b(?:couldn'?t|didn'?t|can'?t|isn'?t|don'?t|i stopped)\b", re.I)
_SCENES = {"popcorn": "popcorn", "projector": "cinema", "speaker": "jukebox"}


def _say(tool: str, args: dict) -> str | None:
    """The command for an action done. This is also the allowlist: a tool not named here
    (typing, chats, email, screen tasks, timers, shutdown...) is never offered."""
    def arg(key: str) -> str:
        return " ".join(str(args.get(key) or "").split())

    act = arg("action").lower()
    app = arg("app") or arg("name")
    app = app[:1].upper() + app[1:]
    screen = arg("monitor") or arg("screen")
    screen = screen if re.fullmatch(r"[1-9]", screen) else ""
    query = arg("query") or arg("title")
    if tool == "media":
        if act not in ("play", "pause", "next", "previous", "mute", "unmute"):
            return None
        if act in ("play", "pause") and app:
            return f"{act.title()} {app}"
        return "Resume" if act == "play" else act.title()
    if tool == "volume":
        if arg("direction") in ("up", "down"):
            return f"Volume {arg('direction')}"
        return f"Set volume to {arg('level')}" if arg("level").isdigit() else None
    if tool == "scroll":
        return f"Scroll {arg('direction')}" if arg("direction") in ("up", "down") else None
    if tool == "open_app" and app:
        return f"Open {app} on screen {screen}" if screen else f"Open {app}"
    if tool == "window" and act == "move" and screen:
        return f"Move {app or 'this'} to screen {screen}"
    if tool == "move_windows" and screen:
        what = "everything" if arg("which") == "all" else arg("name")
        return f"Move {what} to screen {screen}" if what else None
    if tool == "primary_monitor" and screen:
        return f"Make screen {screen} primary"
    if tool == "app_control":
        return {"full_screen": "Full screen", "exit_full_screen": "Exit full screen",
                "next_episode": "Next episode"}.get(act)
    if tool == "next_episode":
        return "Next episode"
    if tool == "spotify_resume":
        return "Play Spotify"
    if tool == "spotify_play" and query:
        return "Play my liked songs" if query.lower() == "liked songs" else f"Play {query} on Spotify"
    if tool == "netflix_open":
        return f"Play {query} on Netflix" if query else "Open Netflix"
    if tool == "youtube_play" and query:
        return f"Play the newest {query} video" if args.get("newest") else f"Play {query} on YouTube"
    if tool in ("streaming", "appletv"):
        site = arg("site").lower()
        site = {"prime": "Prime Video", "hotstar": "JioHotstar", "": "Apple TV"}.get(site, site.title())
        if arg("op") == "pause":
            return f"Pause {site}"
        if arg("op") in ("play", "play_title"):
            return f"Play {query} on {site}" if query else f"Play {site}"
        return None
    if tool == "phone_scene" and args.get("scene") in _SCENES:
        verb = "Close" if arg("state").lower() == "off" else "Open"
        return f"{verb} {_SCENES[args['scene']]}"
    if tool == "audio_output" and arg("device"):
        return f"Switch the speaker to {arg('device')}"
    if tool == "brightness" and isinstance(args.get("step"), (int, float)):
        return "Brightness up" if args["step"] > 0 else "Brightness down"
    if tool == "start_second_brain":
        return "Open Second Brain"
    if tool == "guardian" and args.get("ask") == "next":
        return "What's next"
    return None


def _steps(row: dict) -> list[tuple[str, dict]]:
    tool = row.get("tool")
    args = row.get("args") if isinstance(row.get("args"), dict) else {}
    if tool == "steps":
        return [(s.get("tool"), dict(s.get("args") or {})) for s in args.get("steps") or []
                if isinstance(s, dict)]
    return [(tool, args)]


def _done(when: float, row: dict) -> list[tuple]:
    out = []
    hour = datetime.fromtimestamp(when).hour
    for tool, args in _steps(row):
        if tool not in _NO_ACTION:
            text = _say(tool, args)
            out.append((when, hour, tool, text if text and len(text) <= 40 and _ok_text(text) else None))
    return out


def _uses(rows: list[dict]) -> list[tuple]:
    """The commands that worked, from command-log or Telegram rows."""
    out = []
    for r in rows:
        outcome = str(r.get("outcome") or "")
        if not outcome.startswith("done") or _FAILED.search(outcome) or r.get("answering") \
                or r.get("source") in ("wake", "owner"):
            continue
        try:
            when = datetime.strptime(str(r["t"])[:19], "%Y-%m-%d %H:%M:%S").timestamp()
        except (KeyError, ValueError):
            continue
        out += _done(when, r)
    return out


def _added(path: Path) -> list[dict]:
    """The command-log rows written since the last look (all of them the first time)."""
    try:
        with open(path, "rb") as f:
            if f.seek(0, 2) < _S["pos"]:
                _S["pos"] = 0                          # rotated: a new file
            f.seek(_S["pos"])
            data = f.read()
    except OSError:
        return []
    data = data[:data.rfind(b"\n") + 1]                # a half-written line waits
    _S["pos"] += len(data)
    rows = []
    for line in data.decode("utf-8", "replace").split("\n"):
        try:
            row = json.loads(line)
        except ValueError:
            continue
        if isinstance(row, dict) and not titlemask.hid(row):
            rows.append(row)
    return rows


def _history() -> list[tuple]:
    """His uses, oldest first. The files are read once, then only what the log gained."""
    new: list[tuple] = []
    if _S["uses"] is None:
        _S["uses"] = []
        if _S["rows"] is not None or _S["tg"] is not None:
            new = _uses((_S["rows"] or []) + (_S["tg"] or []))
        else:
            d = Path(_S["data_dir"] or DATA_DIR)
            _S["log"] = d / "command_log.jsonl"
            new = _uses(read_jsonl(d / "command_log.jsonl.1")
                        + telegram_rows(read_log_lines(d)))
    if _S["log"]:
        new += _uses(_added(_S["log"]))
    if new:
        _S["uses"] += new
        _S["uses"].sort(key=lambda u: u[0])
        del _S["uses"][:-_cfg("max_rows")]
    return _S["uses"]


# ---- the ranking ----------------------------------------------------------------------

_PAIRS = [("full screen", "Exit full screen"), ("volume up", "Volume down"),
          ("scroll down", "Scroll up"), ("brightness up", "Brightness down"),
          ("open popcorn", "Close popcorn"), ("open cinema", "Close cinema"),
          ("open jukebox", "Close jukebox")]
_PLAYING = ("spotify_play", "spotify_resume", "youtube_play", "netflix_open", "next_episode",
            "video", "pick_video", "pick_song", "playlist_song")
_SITES = ("netflix", "spotify", "youtube", "prime video", "jiohotstar", "apple tv")   # "play X" resumes
_FILL = ["Pause", "Resume", "Next", "Volume up", "Volume down", "What's next"]


def _natural(tool: str, text: str) -> list[str]:
    """What goes with an action, whether or not he has a habit of it yet."""
    low = text.lower()
    if tool == "timer":
        return ["Timer left", "Cancel the timer"]
    if low.startswith("pause"):
        return ["Play" + text[5:] if low[6:] in _SITES else "Resume"]
    if low.startswith(("play ", "resume", "next", "previous")) or \
            tool in _PLAYING and not low.startswith("open "):
        return ["Pause", "Next episode" if "netflix" in low else "Next"]
    if tool == "move_windows" and low:
        return ["Put them back"]
    for a, b in _PAIRS:
        if low in (a, b.lower()):
            return [b if low == a else a[:1].upper() + a[1:]]
    if low.startswith("open ") and low[5:] in _SITES:
        return ["Play" + text[4:]]
    return []


def _rank() -> list[str]:
    """The keyboard's command texts, best first."""
    now = _now()
    uses = _history()
    often: Counter = Counter()
    days: dict[str, set] = {}
    last: dict[str, float] = {}
    screens: Counter = Counter()
    shown: dict[str, str] = {}
    hour = datetime.fromtimestamp(now).hour
    weights = []
    for when, at, _, text in uses:
        w = 0.5 ** ((now - when) / (HALF_LIFE_D * 86400))
        weights.append(w)
        if text:
            key = text.lower()
            shown[key] = text
            days.setdefault(key, set()).add(datetime.fromtimestamp(when).toordinal())
            last[key] = when
            often[key] += w * (1 + SAME_HOUR * (abs((at - hour + 12) % 24 - 12) <= 2))
            screens.update({n: w for n in re.findall(r"screen (\d)", key)})

    habit = {k for k in often if len(days[k]) > 1 and now - last[k] <= HABIT_D * 86400}

    related: list[str] = []
    just = None
    if uses and now - uses[-1][0] <= RELATED_S:
        _, _, tool, text = uses[-1]
        kind = text if tool == "open_app" else tool     # after Netflix is not after Claude
        just = (text or "").lower()
        # What he did next after this kind of action (the very same one counts triple).
        then: Counter = Counter()
        times: Counter = Counter()
        repeats = before = 0
        for i in range(1, len(uses)):
            prev, cur = uses[i - 1], uses[i]
            if cur[0] - prev[0] > NEXT_S or (prev[3] if tool == "open_app" else prev[2]) != kind:
                continue
            same = (prev[3] or "").lower() == just
            before += same
            if cur[3]:
                key = cur[3].lower()
                repeats += same and key == just
                then[key] += weights[i] * (3 if same else 1)
                times[key] += 1
        if repeats >= 3 and repeats * 4 >= before:
            related.append(just)                       # he often does it again
            just = None
        related += _natural(tool, text or "")
        if text:
            # The same action on the screen he uses most besides this one.
            here = re.search(r"screen (\d)", text)
            for n, _ in screens.most_common():
                if here and n != here[1]:
                    related.append(text[:here.start(1)] + n + text[here.end(1):])
                    break
            if text.startswith("Open "):               # what he plays there
                there = " on " + text[5:].lower()
                related += sorted((k for k in habit if k.endswith(there)), key=often.get,
                                  reverse=True)[:2]
        related += [k for k, _ in then.most_common() if times[k] > 1 and k in habit]

    out: dict[str, str] = {}

    def take(texts, limit: int) -> None:
        for t in texts:
            key = t.lower()
            if len(out) >= limit:
                return
            if key != just and key not in out and _ok_text(t):
                out[key] = shown.get(key, t)

    take(related, _cfg("related_max"))
    # "move this" is no use from the phone on its own: he can't see what is in front.
    take((k for k, _ in often.most_common() if k in habit and not k.startswith("move this ")),
         _cfg("home_max"))
    if len(out) < _cfg("home_min"):                    # too little history (a new PC)
        take(_FILL, _cfg("home_max"))
    return [t[:1].upper() + t[1:] for t in out.values()]


def home_keyboard() -> dict | None:
    """The one reply keyboard, built from what he has done up to now. The texts are the
    commands themselves. None only when off or broken."""
    if not _S["on"]:
        return None
    try:
        with _lock:
            labels = _rank()
    except Exception:
        log.exception("tg_buttons: keyboard failed")
        return None
    rows: list[list[dict]] = []
    for t in labels:
        # Two to a row while both are short, so a phone never cuts one.
        if rows and len(rows[-1]) == 1 and max(len(t), len(rows[-1][0]["text"])) <= 24:
            rows[-1].append({"text": t})
        else:
            rows.append([{"text": t}])
    rows.append([{"text": MOVE_LABEL}])                           # opens /move (a design rule)
    return {"keyboard": rows, "resize_keyboard": True, "is_persistent": True}


def after(text: str, reply: str, last: dict | None) -> dict | None:
    """What to send with the reply for a command: the choices a question lists, else the
    keyboard. `last` is what the Telegram command did (the command log never has those)."""
    if not _S["on"]:
        return None
    try:
        asked = options(reply) if reply else None
        if asked:
            return asked
        if last and last.get("ok", True) and not _FAILED.search(reply or ""):
            with _lock:
                _history().extend(_done(_now(), last))
    except Exception:
        log.exception("tg_buttons: after failed")
    return home_keyboard()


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
