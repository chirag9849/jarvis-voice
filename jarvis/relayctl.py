"""Relay control by voice (Relay v4, 2026-11-28; "pause Relay", "shut down Relay").

"Relay" is the owner's model-suggestion helper: the Relay server on 127.0.0.1:8765 (the chip
in Claude on Brave, the Open WebUI and Claude Code hooks use it) and the desk helper (a
PowerShell script that suggests a model in the Claude desktop app).

What Jarvis does, and never more:
- pause / resume: POST /api/pause (optional minutes) and /api/resume on the Relay server.
- status: GET /api/pause, plus whether the desk helper runs.
- stop: pause until resumed, then end the desk helper (only powershell.exe processes whose
  command line holds relay\\deskhelper\\DeskHelper.ps1; nothing else is touched).
- start: resume; start the Relay server through its Startup shortcut when it does not
  answer; start the desk helper (hidden powershell on DeskHelper.ps1, no VBScript) when it is not running.
- NEVER stops the Relay server itself: Open WebUI and Claude Code use it.

Everything outside the module goes through a `World` (HTTP, process list, kill, launches),
so tests use a fake one and never touch a real process, shortcut or network.

`parse(text)` reads the words (the fixed rule in commands.py and brain.sanity_check use it),
`route(...)` is brain.sanity_check's check ("shut down Relay" is never jarvis_shutdown),
`control(action, minutes, world)` does the work and returns the short line for the box.
"""
from __future__ import annotations

import json
import logging
import os
import re
import subprocess
import time
from pathlib import Path
from typing import Callable

log = logging.getLogger("jarvis")

TOOL = "relay_control"
ACTIONS = ("pause", "resume", "stop", "start", "status")
MAX_MINUTES = 60 * 24 * 7

BASE_URL = "http://127.0.0.1:8765"
PAUSE_PATH = "/api/pause"
RESUME_PATH = "/api/resume"
HELPER_MARK = "relay\\deskhelper\\deskhelper.ps1"         # compared in lower case
HELPER_PS1 = str(Path(__file__).resolve().parent.parent.parent / "relay-public" / "relay"
                  / "deskhelper" / "DeskHelper.ps1")   # next to this folder
# The same start line as Relay's own Get-RelayLaunch "desk" (13 Dec 2026): no wscript, since
# Windows can have VBScript switched off.
HELPER_ARGS = ["powershell.exe", "-NoProfile", "-STA", "-ExecutionPolicy", "Bypass",
               "-WindowStyle", "Hidden", "-File"]
SERVER_SHORTCUT = "Relay Server.lnk"
HTTP_TIMEOUT_S = 2.0
SERVER_WAIT_S = 20.0            # after starting the server: how long to wait for it
SERVER_POLL_S = 0.5

CANT_REACH = "I can't reach Relay."


# ---- the outside world (tests pass a fake) ---------------------------------------------

class World:
    """Everything that touches the PC. Each method may raise OSError (down, denied)."""

    def get(self, path: str) -> dict:
        import requests
        r = requests.get(BASE_URL + path, timeout=HTTP_TIMEOUT_S)
        r.raise_for_status()
        return r.json()

    def post(self, path: str, body: dict) -> dict:
        import requests
        r = requests.post(BASE_URL + path, json=body, timeout=HTTP_TIMEOUT_S)
        r.raise_for_status()
        return r.json()

    def helper_processes(self) -> list[int]:
        """Process ids of the desk helper: powershell.exe whose command line holds the
        helper script's path. Read through Windows' process table (CIM), so this query's
        own command line never names the script."""
        cmd = ("Get-CimInstance Win32_Process -Filter \"Name='powershell.exe'\" | "
               "Select-Object ProcessId,CommandLine | ConvertTo-Json -Compress")
        out = subprocess.run(
            ["powershell.exe", "-NoProfile", "-NonInteractive", "-Command", cmd],
            capture_output=True, text=True, timeout=20,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0)).stdout.strip()
        return pids_from_table(json.loads(out) if out else [], os.getpid())

    def kill(self, pid: int) -> None:
        subprocess.run(["taskkill", "/PID", str(int(pid)), "/F"], capture_output=True,
                       timeout=15, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))

    def start_server(self) -> bool:
        """Open the Startup shortcut "Relay Server.lnk". False when it isn't there."""
        lnk = startup_folder() / SERVER_SHORTCUT
        if not lnk.exists():
            return False
        os.startfile(str(lnk))                       # runs the shortcut, like a double click
        return True

    def start_helper(self) -> bool:
        if not Path(HELPER_PS1).exists():
            return False
        subprocess.Popen(HELPER_ARGS + [HELPER_PS1, "-NoAuto"],
                         creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        return True

    def sleep(self, seconds: float) -> None:
        time.sleep(seconds)

    def now(self) -> float:
        return time.time()


def startup_folder() -> Path:
    return Path(os.environ.get("APPDATA", "")) / "Microsoft" / "Windows" / "Start Menu" / \
        "Programs" / "Startup"


def pids_from_table(rows, own_pid: int = 0) -> list[int]:
    """The desk helper's process ids from CIM rows ({ProcessId, CommandLine}; one dict when
    there is a single row). Only a powershell.exe command line holding the script's path."""
    if isinstance(rows, dict):
        rows = [rows]
    pids = []
    for row in rows or []:
        try:
            pid = int(row.get("ProcessId"))
            line = str(row.get("CommandLine") or "").lower().replace("/", "\\")
        except (AttributeError, TypeError, ValueError):
            continue
        if pid and pid != own_pid and HELPER_MARK in line:
            pids.append(pid)
    return pids


# ---- what the owner said ---------------------------------------------------------------

_NUMS = {"a": 1, "an": 1, "one": 1, "two": 2, "three": 3, "four": 4, "five": 5, "six": 6,
         "seven": 7, "eight": 8, "nine": 9, "ten": 10, "eleven": 11, "twelve": 12,
         "fifteen": 15, "twenty": 20, "thirty": 30, "forty five": 45, "forty": 40,
         "fifty": 50, "sixty": 60}
_NUM = r"(?:\d+|forty five|" + "|".join(sorted((n for n in _NUMS if n != "forty five"),
                                               key=len, reverse=True)) + r")"
_DUR = re.compile(
    r"\b(?:for|about|around|next|another)?\s*(?:"
    r"(?P<half>half an? hour|half hour)"
    r"|(?:an? |one )?hour and a half"
    r"|(?P<n>" + _NUM + r")(?P<half2> and a half)? (?P<u>hours?|hrs?|minutes?|mins?)"
    r")\b")

_NAME_WORDS = (r"(?:relay|re lay|rely|railay|model suggestions?|model suggester|"
               r"suggestions? chip|suggestion helper|desk helper)")
_NAME_TAIL = (r"(?:\s+(?:chip|helper|desk helper|desk app|app|server|suggestions?|button|"
              r"popup|pop up|bubble|badge|helpers))?")
_NAME = (r"(?:(?:the|my|our|your)\s+)?" + _NAME_WORDS + _NAME_TAIL +
         r"(?!\s+(?:race|races|team|station|attack|baton))\b")
NAME_RE = re.compile(r"\b" + _NAME_WORDS + r"\b")

_PAUSE = r"(?:pause|snooze|mute|silence|hush|put\s+on\s+hold|hold|take\s+a\s+break\s+from)"
_RESUME = r"(?:resume|unpause|un\s+pause|unmute|continue|carry\s+on\s+with|restart)"
_STOP = (r"(?:shut\s*down|shut\s+off|shut|turn\s+off|switch\s+off|power\s+off|close|quit|"
         r"kill|stop|disable|exit|end|deactivate|turn\s+down)")
_START = (r"(?:start|turn\s+on|switch\s+on|power\s+on|open|launch|run|enable|activate|boot|"
          r"bring\s+up|fire\s+up|bring\s+back|wake\s+up|reactivate)")
_UP = r"(?:\s+up)?"

_FILL = re.compile(r"^(?:(?:hey\s+|ok\s+|okay\s+)?jarvis\s+|please\s+|can\s+you\s+|could\s+you\s+|"
                   r"would\s+you\s+|will\s+you\s+|go\s+ahead\s+and\s+|i\s+want\s+you\s+to\s+|"
                   r"i\s+need\s+you\s+to\s+|let'?s\s+|just\s+|now\s+|so\s+|and\s+|then\s+)+")
_TAIL_FILL = re.compile(r"\b(?:for\s+now|for\s+a\s+(?:while|bit|moment|minute|second|sec)|"
                        r"for\s+me|please|right\s+now|now|thanks|thank\s+you|today|"
                        r"for\s+the\s+moment|until\s+(?:i|you|we)\s+\w+(?:\s+\w+){0,3}|"
                        r"till\s+(?:i|you|we)\s+\w+(?:\s+\w+){0,3}|until\s+resumed|"
                        r"temporarily|again|back)\b")


def _plain(text: str) -> str:
    t = str(text or "").lower().replace("\ufeff", "")
    t = t.replace("\u2019", "'")
    t = re.sub(r"[^a-z0-9' ]+", " ", t)
    return re.sub(r"\s+", " ", t).strip()


def mentions(text: str) -> bool:
    """The words name Relay (or its model suggestions)."""
    return bool(NAME_RE.search(_plain(text)))


def minutes_in(text: str) -> int | None:
    """"for an hour" -> 60, "half an hour" -> 30, "20 minutes" -> 20, "an hour and a half"
    -> 90. None: no length said (until resumed). Capped at a week."""
    t = _plain(text)
    m = _DUR.search(t)
    if not m:
        return None
    if m.group("half"):
        return 30
    if m.group("n") is None:
        return 90                                    # "an hour and a half"
    n = float(m.group("n")) if m.group("n").isdigit() else float(_NUMS[m.group("n")])
    unit = m.group("u")
    mins = n * (60 if unit.startswith(("hour", "hr")) else 1)
    if m.group("half2"):
        mins += 30 if unit.startswith(("hour", "hr")) else 0.5
    return max(1, min(MAX_MINUTES, int(round(mins))))


def _rest_ok(rest: str) -> bool:
    """What follows the command is only a length of time or filler ("for an hour", "for
    now", "please"), so a longer sentence that merely names Relay never matches."""
    rest = _DUR.sub(" ", " " + rest + " ")
    rest = _TAIL_FILL.sub(" ", rest)
    rest = re.sub(r"\b(?:for|about|around|next|another|and|the|a|an)\b", " ", rest)
    return not rest.strip()


_STATUS_STATE = (r"(?:on|off|up|running|paused|pause|working|active|enabled|disabled|alive|"
                 r"awake|ok|okay|there|live|started|stopped|switched on|turned on|"
                 r"switched off|turned off|doing|closed|open)")
_FORMS: list[tuple[str, re.Pattern]] = [
    # "is Relay on", "is the relay chip running", "is relay paused right now"
    ("status", re.compile(rf"^(?:is|are|was)\s+{_NAME}(?:\s+(?:still|currently|even|really))?"
                          rf"(?:\s+{_STATUS_STATE})?(?P<rest>.*)$")),
    ("status", re.compile(rf"^(?:(?:what|what's|whats)\s+(?:is\s+)?(?:the\s+)?)?{_NAME}(?:'s)?"
                          rf"\s+(?:status|state)(?P<rest>.*)$")),
    ("status", re.compile(rf"^(?:(?:tell me|show me|let me know|check)\s+(?:if\s+|whether\s+)?"
                          rf"|check\s+on\s+)(?:is\s+)?{_NAME}(?:\s+is)?"
                          rf"(?:\s+{_STATUS_STATE})?(?P<rest>.*)$")),
    ("status", re.compile(rf"^how(?:'s|\s+is)\s+{_NAME}(?:\s+doing)?(?P<rest>.*)$")),
    ("status", re.compile(rf"^(?:is|are)\s+(?:the\s+)?(?:model suggestions?|suggestions?)"
                          rf"\s+{_STATUS_STATE}(?P<rest>.*)$")),
    # "turn Relay back on", "switch the relay chip on", "turn relay off"
    ("resume", re.compile(rf"^(?:turn|switch|put|bring|start)\s+{_NAME}\s+back\s+(?:on|up)"
                          rf"(?P<rest>.*)$")),
    ("start", re.compile(rf"^(?:turn|switch|power)\s+{_NAME}\s+on(?P<rest>.*)$")),
    ("stop", re.compile(rf"^(?:turn|switch|power|shut)\s+{_NAME}\s+(?:off|down)(?P<rest>.*)$")),
    # verb first
    ("pause", re.compile(rf"^{_PAUSE}\s+{_NAME}(?P<rest>.*)$")),
    ("resume", re.compile(rf"^{_RESUME}\s+{_NAME}(?P<rest>.*)$")),
    ("stop", re.compile(rf"^{_STOP}{_UP}\s+{_NAME}(?P<rest>.*)$")),
    ("start", re.compile(rf"^{_START}{_UP}\s+{_NAME}(?P<rest>.*)$")),
    # name first: "relay off", "relay, pause", "Relay status"
    ("pause", re.compile(rf"^{_NAME}\s+(?:{_PAUSE}|on\s+hold)(?P<rest>.*)$")),
    ("resume", re.compile(rf"^{_NAME}\s+(?:{_RESUME}|back\s+on)(?P<rest>.*)$")),
    ("stop", re.compile(rf"^{_NAME}\s+(?:off|{_STOP})(?P<rest>.*)$")),
    ("start", re.compile(rf"^{_NAME}\s+(?:on|{_START})(?P<rest>.*)$")),
    ("status", re.compile(rf"^{_NAME}\s+(?:status|state)(?P<rest>.*)$")),
]


def parse(text: str) -> tuple[str, dict] | None:
    """(RELAY_CONTROL, {"action": ..., "minutes"?: n}) when the words ask for Relay to be
    paused, resumed, shut down, started or looked at; None for anything else. A length of
    time ("for an hour") turns "pause" and "turn off" into a timed pause."""
    t = _FILL.sub("", _plain(text))
    if not t:
        return None
    for action, rx in _FORMS:
        m = rx.match(t)
        if not m or not _rest_ok(m.group("rest")):
            continue
        minutes = minutes_in(m.group("rest")) if action in ("pause", "stop") else None
        if action == "stop" and minutes:
            action = "pause"                          # "turn off Relay for an hour" = pause
        args: dict = {"action": action}
        if action == "pause" and minutes:
            args["minutes"] = minutes
        return TOOL, args
    return None


def route(text: str, tool: str, args: dict, *, multi: bool = False,
          answering: bool = False) -> tuple[str, dict] | None:
    """brain.sanity_check's Relay check: the action to take instead of the model's, or
    None to leave the model's choice to the usual checks.
    - the words ask for Relay: relay_control, whatever the model picked (jarvis_shutdown
      for "shut down Relay", media pause for "pause Relay", open_app for "start Relay").
    - jarvis_shutdown for words that name Relay but not Jarvis and don't parse: never turn
      Jarvis off for those; ask.
    - relay_control the words don't ask for: ignore (a design rule), except as the answer to
      Jarvis's own question."""
    got = parse(text)
    named = mentions(text)
    if tool == TOOL:
        if got is not None:
            return got
        if answering:
            return None
        return ("ignore", {}) if not named else None
    if got is None:
        if tool == "jarvis_shutdown" and named and not re.search(r"\bjarvis\b",
                                                                _plain(text)):
            return "ask", {"question": "What should I do with Relay?"}
        return None
    if multi and tool not in ("jarvis_shutdown", "open_app", "media", "app_control",
                              "screen_task"):
        return None
    return got


# ---- the work --------------------------------------------------------------------------

def _clock_text(epoch: float) -> str:
    t = time.localtime(epoch)
    hour = t.tm_hour % 12 or 12
    return f"{hour}:{t.tm_min:02d} {'AM' if t.tm_hour < 12 else 'PM'}"


def _length(minutes: int) -> str:
    if minutes % 60 == 0:
        h = minutes // 60
        return "1 hour" if h == 1 else f"{h} hours"
    if minutes < 60:
        return "1 minute" if minutes == 1 else f"{minutes} minutes"
    return f"{minutes} minutes"


def _paused_line(state: dict, world) -> str:
    until = state.get("until")
    if isinstance(until, (int, float)) and not isinstance(until, bool):
        return f"Relay is paused until {_clock_text(until)}."
    return "Relay is paused until you resume it."


def server_up(world) -> bool:
    try:
        world.get(PAUSE_PATH)
        return True
    except Exception:
        return False


def _helper_pids(world) -> list[int] | None:
    try:
        return list(world.helper_processes())
    except Exception:
        log.warning("relay: couldn't list the desk helper", exc_info=True)
        return None


def _pause(minutes, world) -> dict:
    return world.post(PAUSE_PATH, {"minutes": minutes} if minutes else {})


def control(action: str, minutes: int | None = None, world=None) -> str:
    """Do one Relay action; the short plain line for the box. Never raises."""
    world = world or World()
    action = str(action or "").lower()
    try:
        if action == "pause":
            try:
                state = _pause(minutes, world)
            except Exception:
                return CANT_REACH
            if minutes:
                return f"Relay paused for {_length(int(minutes))}."
            return _paused_line(state, world)
        if action == "resume":
            try:
                world.post(RESUME_PATH, {})
            except Exception:
                return CANT_REACH
            return "Relay is back on."
        if action == "status":
            return _status(world)
        if action == "stop":
            return _stop(world)
        if action == "start":
            return _start(world)
    except Exception:
        log.exception("relay_control %s failed", action)
        return "Something went wrong with Relay."
    return "I can't do that with Relay."


def _status(world) -> str:
    try:
        st = world.get(PAUSE_PATH)
    except Exception:
        return "Relay isn't running."
    helper = _helper_pids(world)
    tail = "" if helper is None else (" Desk helper on." if helper else " Desk helper off.")
    if st.get("paused"):
        return _paused_line(st, world) + tail
    return "Relay is on." + tail


def _stop(world) -> str:
    """Pause until resumed, then end the desk helper. The Relay server stays up."""
    paused = True
    try:
        _pause(None, world)
    except Exception:
        paused = False
    pids = _helper_pids(world)
    killed = 0
    for pid in pids or []:
        try:
            world.kill(pid)
            killed += 1
        except Exception:
            log.warning("relay: couldn't end the desk helper (pid %s)", pid, exc_info=True)
    log.info("relay stop: paused=%s, desk helper processes ended=%d", paused, killed)
    if not paused and not killed:
        return CANT_REACH if pids is not None else "I couldn't stop Relay."
    if not paused:
        return "I closed the desk helper, but couldn't reach Relay's server to pause it."
    return "Relay is off. Say start Relay to bring it back."


def _start(world) -> str:
    """Resume; bring the server up if it isn't answering; start the desk helper if it
    isn't running."""
    started_server = False
    if not server_up(world):
        try:
            started_server = bool(world.start_server())
        except Exception:
            log.warning("relay: couldn't start the server", exc_info=True)
        if not started_server:
            return "Relay's server isn't running and I couldn't start it."
        waited = 0.0
        while waited < SERVER_WAIT_S and not server_up(world):
            world.sleep(SERVER_POLL_S)
            waited += SERVER_POLL_S
        if not server_up(world):
            return "I started Relay's server, but it isn't answering yet."
    try:
        world.post(RESUME_PATH, {})
    except Exception:
        return CANT_REACH
    note = ""
    pids = _helper_pids(world)
    if pids is not None and not pids:
        try:
            note = "" if world.start_helper() else " (I couldn't find the desk helper)"
        except Exception:
            log.warning("relay: couldn't start the desk helper", exc_info=True)
            note = " (I couldn't start the desk helper)"
    return "Relay is on." + note
