"""His mic and camera in an open call (2026-12-25): "mute me", "unmute me", "mute my mic",
"turn my camera off / on", "camera off", in Microsoft Teams (app or web), Zoom, or Google Meet (web).
Fixed phrases on the PC: no model, no cost. Plain "mute", "mute it" or "mute Spotify" stay the
speaker's and the apps' volume.

The apps' own shortcuts only flip, so the button's name is read first ("Mute" = the mic is on,
"Unmute" = it is off), it is pressed only when the state differs, and it is read again after. It is
pressed through UI Automation; the shortcut only when that press fails, the state is still read and
the call window is really in front, and the window he had in front comes back. A state that can't be
read: nothing is pressed. Windows' own microphone setting is never touched, so Jarvis goes on
hearing him while the call app is muted.

Windows shortcuts, from each app's own help page (read 2026-12-25):
- Teams: Ctrl+Shift+M mic, Ctrl+Shift+O camera (desktop only, the web has no camera key)
  https://support.microsoft.com/en-us/office/keyboard-shortcuts-for-microsoft-teams-2e8e2a70-e8d8-4a19-949b-4c36dd5292d2
- Zoom: Alt+A mic, Alt+V camera
  https://support.zoom.com/hc/en/article?id=zm_kb&sysparm_article=KB0067050
- Google Meet: Ctrl+D mic, Ctrl+E camera
  https://support.google.com/meet/answer/15738543

Off until `enable()` (app._startup); tests pass a fake `WORLD`."""
from __future__ import annotations

import logging
import re
import time

from . import whichbrowser

log = logging.getLogger("jarvis.callmute")

ACTIONS = frozenset({"call_mute"})
DEFAULTS = {"enabled": True}

NAMES = {"teams": "Teams", "zoom": "Zoom", "meet": "Meet"}
KEYS = {("teams", "mic"): "ctrl+shift+m", ("teams", "camera"): "ctrl+shift+o",
        ("teamsweb", "mic"): "ctrl+shift+m",
        ("zoom", "mic"): "alt+a", ("zoom", "camera"): "alt+v",
        ("meet", "mic"): "ctrl+d", ("meet", "camera"): "ctrl+e"}
TEAMS_EXES = {"ms-teams.exe", "teams.exe", "msteams.exe"}
HOSTS = {"meet": {"meet.google.com"},
         "teamsweb": {"teams.microsoft.com", "teams.live.com", "teams.cloud.microsoft"}}
VERIFY_S = 2.0              # how long the button gets to show its new name

OFF = "Call buttons are off."
AT_PC = "That needs you at the PC, so I didn't do it."
NO_CALL = "No call is open."

COMMANDS = [
    {"bucket": "meetings", "action": "call_mute",
     "say": ["mute me", "unmute me", "mute my mic", "turn my camera off", "camera on", "mute me in Zoom"],
     "does": "Turns your mic or camera off or on in your Teams, Zoom or Google Meet call.",
     "notes": ["free, no AI", "only when the button's state can be read", "'mute' alone is still the PC's sound",
               "Jarvis still hears you while you are muted"]},
]

_on = False
_hooks = None
_tools = None


def enable(cfg: dict | None = None, hooks=None, tools=None) -> None:
    global _on, _hooks, _tools
    _on, _hooks, _tools = bool((cfg or {}).get("enabled", True)), hooks, tools


def stop() -> None:
    global _on, _hooks, _tools
    _on, _hooks, _tools = False, None, None


# ---- the words ---------------------------------------------------------------------------

_POL = r"(?:(?:and|so|okay|ok|hey|jarvis|please|also|just|now|quickly|can you|could you|would you|will you) )*"
_TAIL = r"(?: (?:please|now|for me|jarvis|quickly|yaar))*"
_MIC = r"(?:mic|mike|microphone)"
_CAM = r"(?:camera|webcam)"
_WHERE = (r"(?: (?:in|on) (?:(?:the|this|my) )?(?:(?P<app>(?:microsoft )?teams|zoom|google meet|g ?meet|meet)"
          r"(?: (?:call|meeting))?|call|meeting))?")
_RX = re.compile(_POL + "(?:" + "|".join((
    rf"(?P<mute>mute|unmute) (?:me|myself|my {_MIC})",
    rf"(?:turn|switch) (?P<m1>on|off) my {_MIC}",
    rf"(?:turn|switch) my {_MIC} (?P<m2>on|off)",
    rf"(?:turn|switch) (?P<c1>on|off) (?:(?:my|the) {_CAM}|my video)",
    rf"(?:turn|switch) (?:(?:my|the) {_CAM}|my video) (?P<c2>on|off)",
    rf"(?:my )?{_CAM} (?P<c3>on|off)",
)) + ")" + _WHERE + _TAIL)


def _one(text: str) -> dict | None:
    from .commands import normalize
    m = _RX.fullmatch(normalize((text or "").replace("\u2019", "'")))
    if not m:
        return None
    g = m.groupdict()
    camera = g["c1"] or g["c2"] or g["c3"]
    to = camera or g["m1"] or g["m2"] or ("off" if g["mute"] == "mute" else "on")
    said = g["app"] or ""
    app = "teams" if "teams" in said else "zoom" if said == "zoom" else "meet" if said else ""
    return {"what": "camera" if camera else "mic", "to": to, "app": app}


def match(text: str, alt: str | None = None):
    """Whole requests only (a design rule). Two hearings that differ: neither."""
    if not _on:
        return None
    got = _one(text)
    if alt and alt.strip():
        other = _one(alt)
        if got is None or other is None:
            # "unmute me" / "on mute me": others would hear or see him, so both must say it
            # (False: extras tries two close hearings one by one after a None)
            return False if (got or other or {}).get("to") == "on" else None
        if other != got:
            return False
    return ("call_mute", got) if got else None


# ---- the buttons ---------------------------------------------------------------------------

_SHORTCUT = re.compile(r"\((?:[^)]*\+[^)]*|[a-z])\)|\b(?:alt|ctrl|shift) ?\+")
_HINT = re.compile(r"currently (un)?(muted|started|stopped)")
_ART = r"(?:(?:my|the|your) )?"
_BUTTONS = [(what, on, re.compile(rx)) for what, on, rx in (
    ("mic", True, rf"mute(?: {_ART}(?:{_MIC}|audio))?|(?:turn off|disable) {_ART}{_MIC}|turn {_MIC} off"),
    ("mic", False, rf"unmute(?: {_ART}(?:{_MIC}|audio))?|(?:turn on|enable) {_ART}{_MIC}|turn {_MIC} on"),
    ("camera", True, rf"(?:turn off|stop|disable) {_ART}(?:{_CAM}|video)|turn (?:{_CAM}|video) off"),
    ("camera", False, rf"(?:turn on|start|enable) {_ART}(?:{_CAM}|video)|turn (?:{_CAM}|video) on"),
)]
_LEAVE = re.compile(r"leave(?: call| meeting)?|hang up|end(?: call| meeting)?")


def _clean(raw: str) -> str:
    """"Mute mic (Ctrl+Shift+M)" / "Mute, currently unmuted, Alt+A" -> "mute mic" / "mute"."""
    t = re.sub(r"\([^)]*\)", " ", raw.lower())
    t = re.split(r",| [-\u2013] |\b(?:alt|ctrl|shift) ?\+", t)[0]
    return " ".join(t.split()).strip(" .:")


def _read_button(raw: str) -> tuple[str, bool, bool, bool] | None:
    """(what, is it on now, the name says mic / camera, it carries a shortcut or a state), or None."""
    low = raw.lower()
    name = _clean(raw)
    for what, on, rx in _BUTTONS:
        if not rx.fullmatch(name):
            continue
        hint = _HINT.search(low)
        if hint:
            on = bool(hint[1]) if hint[2] == "muted" else (hint[2] == "started") != bool(hint[1])
        named = bool(hint or re.search(rf"\b(?:{_MIC}|audio)\b" if what == "mic" else rf"\b{_CAM}\b|\bmy\b", name))
        return what, on, named, bool(hint or _SHORTCUT.search(low))
    return None


class _Win:
    """One window that may hold a call."""

    def __init__(self, hwnd: int, app: str, kind: str):
        self.hwnd, self.app, self.kind = hwnd, app, kind
        self.leave, self.found, self.usable = False, [], True


def _scan(w, win: _Win) -> int:
    buttons = w.buttons(win.hwnd)
    win.leave = any(_LEAVE.fullmatch(_clean(n)) for _, n in buttons)
    # A bare "Mute" counts only in a call or with its shortcut on it: a voice note's player has one too.
    win.found = [(ref, *got[:3]) for ref, n in buttons for got in [_read_button(n)]
                 if got and (got[2] or got[3] or win.leave)]
    return len(buttons)


def _windows(w) -> list[_Win]:
    """The windows that hold a call now."""
    from . import agent
    out = []
    for hwnd, exe, title in w.windows():
        url = None
        if exe in TEAMS_EXES:
            win = _Win(hwnd, "teams", "teams")
        elif exe == "zoom.exe":
            win = _Win(hwnd, "zoom", "zoom")
        elif exe in agent.BROWSERS or exe == whichbrowser.exe():
            if re.match(r"(?:\(\d+\) ?)?(?:google )?meet ?[-\u2013\u2014:]", title, re.I):
                win = _Win(hwnd, "meet", "meet")
            elif "microsoft teams" in title.lower():
                win = _Win(hwnd, "teams", "teamsweb")
            else:
                continue
            url = w.url(hwnd)
            if url and agent._host_path(url)[0] not in HOSTS[win.kind]:
                continue                 # a video or a page that is only called that
        else:
            continue
        n = _scan(w, win)
        if not win.found and not win.leave and (url is not None or n <= 4):
            w.sleep(0.5)                 # a browser or a web view builds its list at the first look
            _scan(w, win)
        if url == "" and not win.leave:
            win.usable = False           # a browser window that can't be proven to be the call
        if win.found or win.leave or (win.kind == "meet" and url is not None) or \
                (win.kind == "zoom" and re.match(r"zoom (?:meeting|webinar)", title, re.I)):
            out.append(win)
    return out


def _state(w, wins: list[_Win], what: str) -> tuple[bool, object, _Win] | None:
    """(is it on, its button, its window), or None when that can't be told for sure."""
    wins = [x for x in wins if x.usable]
    wins = [x for x in wins if x.leave] or wins
    got = [(on, ref, win, named) for win in wins for ref, kind, on, named in win.found
           if kind == what and not w.in_list(ref)]           # a button in a list row is another person's
    got = [x for x in got if w.showing(x[1])] or got
    got = [x for x in got if x[3]] or got
    if not got or len({x[0] for x in got}) != 1:
        return None
    return got[0][:3]


def _again(w, win: _Win, what: str):
    _scan(w, win)
    return _state(w, [win], what)


def _verify(w, win: _Win, what: str, want: bool):
    """The state once it is the wanted one, else what it reads after VERIFY_S."""
    end = w.clock() + VERIFY_S
    while True:
        now = _again(w, win, what)
        if now and now[0] == want or w.clock() >= end:
            return now
        w.sleep(0.2)


def _call_elsewhere(w) -> str:
    """The app of a call that no window shows ("" = none): Zoom or Teams holds the mic, or a
    Meet / Teams call is a tab behind another one."""
    app = str(w.call_app() or "").lower()
    if app == "zoom":
        return "zoom"
    if app + ".exe" in TEAMS_EXES:
        return "teams"
    titles = w.tab_titles()
    if any(re.match(r"(?:\(\d+\) ?)?meet ?[-\u2013\u2014]", t, re.I) for t in titles):
        return "meet"
    if app + ".exe" == whichbrowser.exe() and any("microsoft teams" in t.lower() for t in titles):
        return "teams"
    return ""


# ---- doing it ------------------------------------------------------------------------------

def _done(what: str, want: bool, app: str, already: bool = False) -> str:
    was = "already " if already else ""
    if what == "mic":
        return f"You're {was}{'unmuted' if want else 'muted'} in {app}."
    return f"Your camera is {was}{'on' if want else 'off'} in {app}."


def _blind(what: str, app: str) -> str:
    return f"I can't see your {'mic' if what == 'mic' else 'camera'} button in {app}, so I left it."


def _cancelled() -> bool:
    try:
        return bool(_hooks is not None and _hooks.cancelled())
    except Exception:
        return False


def run(what: str, to: str, app: str = "") -> str:
    """The box text for one request."""
    if not _on:
        return OFF
    want = to == "on"
    if want and _tools is not None and getattr(_tools, "screen_allowed", True) is False:
        return AT_PC
    w = WORLD
    thing = "mic" if what == "mic" else "camera"
    try:
        w.prepare()
        wins = _windows(w)
        if app:
            wins = [x for x in wins if x.app == app]
        apps = sorted({x.app for x in wins})
        if not apps:
            other = _call_elsewhere(w)
            if other and (not app or app == other):
                return _blind(what, NAMES[other])
            return f"No {NAMES[app]} call is open." if app else NO_CALL
        if len(apps) > 1:
            front = w.foreground()
            apps = [x.app for x in wins if x.hwnd == front] or apps
            if len(apps) > 1:
                return (f"Calls are open in {' and '.join(NAMES[a] for a in apps)}. Say which: "
                        f"{'unmute' if want else 'mute'} me in {NAMES[apps[0]]}."
                        if what == "mic" else
                        f"Calls are open in {' and '.join(NAMES[a] for a in apps)}. Say which: "
                        f"camera {to} in {NAMES[apps[0]]}.")
            wins = [x for x in wins if x.app == apps[0]]
        name = NAMES[apps[0]]
        got = _state(w, wins, what)
        if got is None:
            return _blind(what, name)
        on, ref, win = got
        if on == want:
            return _done(what, want, name, already=True)
        if _cancelled():
            return ""
        before = w.foreground()
        try:
            if not w.press_button(ref):
                now = _again(w, win, what)
                if not now or now[0] != want:       # the button can't be pressed: its shortcut
                    keys = KEYS.get((win.kind, what))
                    if not keys or w.gaming() or not w.bring_up(win.hwnd) or w.foreground() != win.hwnd:
                        return f"I couldn't press the {thing} button in {name}, so I left it."
                    now = _again(w, win, what)      # read once more with the window in front
                    if now is None:
                        return _blind(what, name)
                    if now[0] != want:
                        try:
                            w.press_keys(win.hwnd, keys)
                        except RuntimeError:
                            return f"I couldn't press the {thing} button in {name}, so I left it."
            now = _verify(w, win, what, want)
        finally:
            if before and before != win.hwnd and w.foreground() == win.hwnd:
                w.bring_up(before)               # not when he has gone to another window himself
        log.info("callmute: %s %s in %s: %s", thing, to, win.kind,
                 "unread" if now is None else "done" if now[0] == want else "unchanged")
        if now is None:
            return f"I pressed it, but I can't see if your {thing} is {to} now. Check {name}."
        if now[0] != want:
            return f"I pressed it, but {name} still shows your {thing} {'on' if now[0] else 'off'}. Check it."
        return _done(what, want, name)
    except Exception as e:
        log.warning("callmute failed (%s)", type(e).__name__)
        return f"I couldn't check your call, so look at your {thing} yourself."


def plan(name: str, args: dict | None = None):
    if name not in ACTIONS:
        return None
    from .tools import Plan, ToolError
    a = args or {}
    what, to, app = a.get("what"), a.get("to"), str(a.get("app") or "")
    if what not in ("mic", "camera") or to not in ("on", "off") or app and app not in NAMES:
        raise ToolError("Say mute me, unmute me, camera off or camera on.")
    label = f"Camera {to}" if what == "camera" else "Unmute me" if to == "on" else "Mute me"
    return Plan(label, lambda: run(what, to, app))


# ---- the real PC ---------------------------------------------------------------------------

class _World:
    """The real calls. Tests pass a fake with the same methods."""

    def __init__(self):
        self._desk = None

    def prepare(self) -> None:
        from .control_hands import Desk
        self._desk = Desk()                  # UI Automation, set up for this thread
        self._desk.prepare()

    def windows(self) -> list[tuple[int, str, str]]:
        """(window, program, title) of every visible window."""
        import psutil
        from . import winfocus
        out = []
        for hwnd, pid, title in winfocus.top_windows():
            try:
                out.append((hwnd, (psutil.Process(pid).name() or "").lower(), title))
            except Exception:
                continue
        return out

    def url(self, hwnd: int) -> str:
        return self._desk.url(hwnd)

    def buttons(self, hwnd: int) -> list[tuple[object, str]]:
        try:
            return [(ref, n) for ref, n, _ in self._desk.controls(hwnd, "ButtonControl", "SplitButtonControl")]
        except Exception:
            log.debug("callmute: couldn't read a window's buttons", exc_info=True)
            return []

    def in_list(self, ref) -> bool:
        return any(r in ("ListItemControl", "DataItemControl", "TreeItemControl") for r, _ in self._desk.around(ref))

    def showing(self, ref) -> bool:
        return self._desk.showing(ref)

    def press_button(self, ref) -> bool:
        """Invoke (or Toggle) it through UI Automation. False: it can't be pressed that way."""
        for pattern, method in (("press", "Invoke"), ("tick", "Toggle")):
            try:
                getattr(self._desk._pattern(ref, pattern), method)()
                return True
            except Exception:
                continue
        return False

    def press_keys(self, hwnd: int, keys: str) -> None:
        """One shortcut, only while that window is in front (control._press)."""
        from . import control
        control._press(hwnd, *control.parse_keys(keys), 1)

    def foreground(self) -> int:
        return self._desk.foreground()

    def bring_up(self, hwnd: int) -> bool:
        from . import winfocus
        return bool(winfocus.bring_up(hwnd))

    def gaming(self) -> bool:
        try:
            from . import games
            return bool(games.is_playing())
        except Exception:
            return False

    def call_app(self) -> str:
        """The program recording from the mic now (rule 48's call check), "" if none."""
        try:
            return str(_hooks.app.listener.pc_sound.call_app() or "")
        except Exception:
            return ""

    def tab_titles(self) -> list[str]:
        try:
            from . import browser
            return [t["title"] for t in browser.brave_tabs()]
        except Exception:
            return []

    def sleep(self, s: float) -> None:
        time.sleep(s)

    def clock(self) -> float:
        return time.monotonic()


WORLD = _World()
