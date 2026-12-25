"""Several windows in one command (2026-12-25).

"Shift everything to the third monitor" went to Claude, which moved one window or looked for
an app called "Everything" (5 requests on 23 and 25 Dec). Here, with no model:
- `move_windows {which: all | name | back, name, screen}`: every open window, any one open
  window by its name ("shift Audacity to the third monitor"), and "undo" / "put everything
  back".
- The same "undo" / "put it back" / "change it back" for the last main screen, sound output,
  volume or one-window move: that action calls `forget()` when it starts and `note()` (or
  `one()` for a window) with how to go back. One place for all of them, the last action only,
  once: an undo is never undone.
- `half_windows {left, right, screen}`: "put Excel on the left and Brave on the right", "Excel
  and Brave side by side", "put Excel on the left half of screen 2". Each name must fit exactly
  one open window, else that name is said and nothing moves. "The left screen" stays a screen.

What it says is what it saw afterwards: each window's screen is read again, only windows
that really moved are counted, and the ones that refused are named (by program, never by
title). Left alone: minimised windows, Jarvis's own, the desktop, tool windows, the game that
runs, any full-screen program that isn't a browser or a video player (it may be a game or a
show), and, for "everything", DJ programs. Nothing moves onto a screen a show is full on.

Fixed phrases, whole request only. Off until enable(). `WORLD` holds every real call (tests
pass a fake).
"""
from __future__ import annotations

import functools
import logging
import re
import threading
import time
from dataclasses import dataclass

log = logging.getLogger("jarvis.stage")

ACTIONS = frozenset({"move_windows",
                     "half_windows"})
UNDO_S = 600.0                      # "undo" is about the last move for this long
SOUND_S = 120.0                     # ... and about a volume or sound output (2026-12-25)

_on = False
_hooks = None
# The last thing "undo" is about: {"tool", "at", "moved": [Saved]} for windows, else
# {"tool", "at", "what", "still", "back"} (note()).
_last: dict | None = None
_lock = threading.Lock()


def enable(cfg: dict | None = None, hooks=None) -> None:
    global _on, _hooks, _last
    _on, _hooks, _last = True, hooks, None


def stop() -> None:
    global _on, _hooks, _last
    _on, _hooks, _last = False, None, None


# ---- what the last action left -------------------------------------------------------------

def on() -> bool:
    return _on


def forget() -> None:
    """An action "undo" could be about starts: what was before it doesn't count any more."""
    global _last
    _last = None


def moved() -> bool:
    """Is "undo" about moved windows?"""
    return bool(_last and _last["tool"] in ACTIONS)


def note(tool: str, what: str, still, back) -> None:
    """An action worked. still(): is everything as it left it? back(): undo it, and the line
    for the box."""
    global _last
    if _on:
        _last = {"tool": tool, "at": WORLD.clock(), "what": what, "still": still, "back": back}


def one(tool: str, hwnd: int, number: int, move):
    """move() takes this window to that screen: its place before and after, for "undo"."""
    global _last
    if not _on:
        return move()
    saved = None
    try:
        mons, r = WORLD.screens(), WORLD.row(hwnd)
        if WORLD.same(r.hwnd, r.pid, r.exe):          # not minimised
            saved = _saved(r, number, mons)
    except Exception:
        log.warning("stage: couldn't note where the window was", exc_info=True)
    said = move()
    try:
        if saved and saved.was != number:
            mons = WORLD.screens()
            if WORLD.screen_of(hwnd, mons) == number:
                saved.left = _spot(hwnd, number, mons)
                _last = {"tool": tool, "at": WORLD.clock(), "moved": [saved]}
    except Exception:
        log.warning("stage: couldn't note where the window went", exc_info=True)
    return said


# ---- the real calls ------------------------------------------------------------------------

@dataclass
class Row:
    hwnd: int
    pid: int
    exe: str
    title: str
    app: str            # the program's name: all that is ever shown or logged


class _World:
    clock = staticmethod(time.monotonic)
    sleep = staticmethod(time.sleep)

    def rows(self) -> list[Row]:
        """The windows he would call open, topmost first (livestate's own filter; private
        browser windows too, but without their title)."""
        from . import livestate as ls
        w, out = ls.WORLD, []
        me = w.own_pid()
        for hwnd, pid, title in w.windows():
            ok, exe = ls._listed(w, hwnd, pid, "-" if title else "", me)
            if ok and not w.minimized(hwnd):
                shown = title.rsplit(" - ", 1)[-1] if exe == "applicationframehost.exe" else ""
                out.append(Row(hwnd, pid, exe, "" if ls._private(exe, title) else title,
                               ls._app_name(exe, shown)))
        return out

    def row(self, hwnd: int) -> Row:
        from . import livestate as ls
        pid = ls.WORLD.pid_of(hwnd)
        exe = ls.WORLD.exe_of(pid)
        return Row(hwnd, pid, exe, "", ls._app_name(exe, ""))

    def screens(self) -> list[dict]:
        from . import control
        return control.monitors()

    def screen_of(self, hwnd: int, mons: list[dict]) -> int | None:
        from . import control
        return control.monitor_of(hwnd, mons)

    def same(self, hwnd: int, pid: int, exe: str) -> bool:
        """Still that very window, and not minimised (Windows reuses handles)."""
        from . import livestate as ls
        w = ls.WORLD
        return w.is_window(hwnd) and not w.minimized(hwnd) and w.pid_of(hwnd) == pid and \
            w.exe_of(pid) == exe

    def full(self, hwnd: int) -> bool:
        """Full screen, not just maximised on a screen without a taskbar."""
        import ctypes
        from . import control
        u = ctypes.windll.user32
        framed = u.GetWindowLongW(hwnd, -16) & 0x00C40000        # WS_CAPTION | WS_THICKFRAME
        return control._is_full(hwnd) and not (u.IsZoomed(hwnd) and framed)

    def zoomed(self, hwnd: int) -> bool:
        import ctypes
        return bool(ctypes.windll.user32.IsZoomed(hwnd))

    def hung(self, hwnd: int) -> bool:
        """Frozen, or no answer within half a second (Windows calls it hung only after 5 s):
        asked before anything that would wait on the program."""
        import ctypes
        u = ctypes.windll.user32
        return bool(u.IsHungAppWindow(hwnd)) or not u.SendMessageTimeoutW(   # WM_NULL, ABORTIFHUNG
            hwnd, 0, 0, 0, 0x0002, 500, ctypes.byref(ctypes.c_size_t()))

    def rect(self, hwnd: int) -> tuple[int, int, int, int]:
        """Where it is; for a maximised window, where it goes when it isn't any more."""
        import ctypes
        from ctypes import wintypes

        class Placement(ctypes.Structure):
            _fields_ = [("length", wintypes.UINT), ("flags", wintypes.UINT),
                        ("show", wintypes.UINT), ("low", wintypes.POINT),
                        ("high", wintypes.POINT), ("normal", wintypes.RECT)]
        u, r = ctypes.windll.user32, wintypes.RECT()
        if u.IsZoomed(hwnd):
            p = Placement(length=ctypes.sizeof(Placement))
            u.GetWindowPlacement(hwnd, ctypes.byref(p))
            r = p.normal
        else:
            u.GetWindowRect(hwnd, ctypes.byref(r))
        return r.left, r.top, r.right, r.bottom

    def move(self, hwnd: int, number: int, front: bool) -> None:
        from . import control
        control.move_to_monitor(hwnd, number, front=front, nowait=True)

    def place(self, hwnd: int, rect: tuple, zoomed: bool) -> None:
        import ctypes
        from . import control
        u = ctypes.windll.user32
        l, t, r, b = rect
        if u.IsZoomed(hwnd):
            control._show(hwnd, 9, True)
        for _ in range(2):      # screens of another scale: the first one resizes it
            u.SetWindowPos(hwnd, None, l, t, r - l, b - t, 0x0004 | 0x0010 | 0x4000)
        if zoomed:
            control._show(hwnd, 3, True)

    def snap(self, hwnd: int, side: str, work: tuple) -> None:
        """To the left / right half of a screen's work area, on top, never waiting for the program."""
        import ctypes
        from . import control, control_pc, timing
        u = ctypes.windll.user32
        timing.effect()
        if u.IsZoomed(hwnd):
            if not control._show(hwnd, 9, True):
                u.ShowWindowAsync(hwnd, 3)          # that one is still queued
                return
            self.sleep(0.1)
        for _ in range(2):      # screens of another scale: the first one resizes it
            x, y, cx, cy = control_pc.half(work, side, control_pc.PC._margin(hwnd, self.rect(hwnd)))
            u.SetWindowPos(hwnd, None, x, y, cx, cy, 0x0010 | 0x4000)      # HWND_TOP, no activate

    def dialogs(self, owners: set) -> list[tuple[int, int]]:
        """(window, owner) of these windows' open dialogs: Windows leaves them where they are."""
        from . import livestate as ls
        w = ls.WORLD
        got = [(h, w.owner(h)) for h, _, _ in w.windows() if not w.ex_style(h) & 0x80]   # tool palettes
        return [(h, o) for h, o in got if o in owners]

    def foreground(self) -> int:
        from . import livestate
        return livestate.WORLD.foreground()

    def bring_up(self, hwnd: int) -> bool:
        from . import winfocus
        return bool(winfocus.bring_up(hwnd))

    def game(self, r: Row) -> bool:
        """A window of the game running now, full screen or not."""
        from . import games
        from .wincontrol import _squash
        name = _squash(games.gpu_game() or "") if games.is_playing() else ""
        return len(name) >= 4 and (name in _squash(r.title) or name in _squash(r.exe))

WORLD = _World()


# ---- the words -----------------------------------------------------------------------------

_VERB = r"(?:shifts?|shif|move|bring|put|send|take|throw|drag)"      # "shif": heard 23 Dec
_ALL_OF = (r"(?:every ?thing|every ?day|sab kuch|every (?:open )?window|"
           r"all (?:of )?(?:my |the )?(?:open )?(?:windows|apps|programs))")
_BACK = re.compile(
    r"(?:undo(?: (?:that|it))?"
    r"|(?:put|move|shift|bring|send) (?:them(?: all)?|it all|every ?thing|all (?:of )?(?:them|"
    r"(?:my |the )?windows)) back(?: (?:where|how) (?:it|they) (?:was|were))?)")
_BACK_IT = re.compile(
    r"undo(?: (?:that|it|this|the last (?:one|thing|change)))?"
    r"|(?:put|move|shift|bring|send|change|switch|set|turn) (?:it|that) back"
    r"(?: (?:to )?(?:where|how|what) it was)?")
_PLACE = r"(?: back)? (?P<to>over to|to|into|onto|on|in) (?P<where>.+)"
# "Just everything to third monitor", "gifts everything to ...": a real mishearing of "shift".
_ALL = re.compile(rf"(?:{_VERB} {_ALL_OF}{_PLACE}|(?:just|gifts) {_ALL_OF} (?P<to2>to) (?P<where2>.+))")
_ONE = re.compile(rf"{_VERB} (?P<name>.+?){_PLACE}")
# "Open Task Manager in third monitor": a move only when exactly one window of that app is open (25 Dec 2026).
_OPEN_ON = re.compile(r"open (?P<name>.+?) (?P<to>on|in) (?P<where>.+)")
_BARE = re.compile(r"(?:the )?(first|second|third|fourth|1st|2nd|3rd|4th)(?: one)?")
# Words that are no window's name: they point at something, or say what is in a window.
_POINTS = frozenset("""it its this that these those them they him her me one ones other another both all every
everything back and or from tab tabs folder folders video videos movie film show episode song music playlist
picture photo image page site website chat message game cursor mouse box volume sound audio brightness screen
monitor display projector text file files""".split())


@dataclass
class Said:
    kind: str                # all | name | back | no (a move, but not for this file)
    screen: str = ""         # pccontrol's spec: "3", "left", "projector", "front"
    name: str = ""


def _norm(text: str) -> str:
    from .commands import normalize
    return re.sub(r"[^\w' ]+", " ", normalize(text or "")).strip()


def _screen(words: str, to: str) -> str | None:
    """The screen, "?" when words name one but not which, None when it is no screen."""
    from . import pccontrol
    m = re.fullmatch(pccontrol._SCREEN, words)
    if m is None:
        bare = _BARE.fullmatch(words) if to.endswith("to") else None
        return str(pccontrol._NUM[bare.group(1)]) if bare else None
    if m.group("all") or m.group("side") in ("main", "primary") or \
            not any(m.groupdict().values()) or m.group("this") and words.startswith("the "):
        return "?"
    return pccontrol._screen_spec(m)


def _clean(name: str) -> str:
    name = re.sub(r"^(?:my |the |open |opened )+", "", name)
    return re.sub(r" (?:app|application|program|window)$", "", name).strip()


def _read(text: str) -> Said | None:
    t = _norm(text)
    if _BACK_IT.fullmatch(t):
        return Said("back")
    if _BACK.fullmatch(t):
        return Said("back", name="them")
    m = _ALL.fullmatch(t)
    if m:
        spec = _screen(m.group("where") or m.group("where2"), m.group("to") or m.group("to2"))
        if spec is None:
            return None
        if spec == "?":
            return Said("no")
        if re.search(r"\bevery ?day\b", t) and _find("everyday"):
            return Said("name", spec, "everyday")      # a window really called that
        return Said("all", spec)
    m = _ONE.fullmatch(t)
    spec = _screen(m.group("where"), m.group("to")) if m else None
    if spec is None:
        return None
    name = _clean(m.group("name"))
    words = name.split()
    if spec == "?" or not words or len(words) > 5 or _POINTS & set(words):
        return Said("no", spec.strip("?"))
    return Said("name", spec, name)


def _within(name: str, text: str) -> bool:
    """Whole words only: "cloud flare" is in "Cloudflare WARP", "cloud" is not."""
    want = "".join(re.findall(r"[^\W_]+", name.lower()))
    have = re.findall(r"[^\W_]+", (text or "").lower())
    for i in range(len(have)):
        got = ""
        for w in have[i:]:
            got += w
            if got == want:
                return len(want) >= 3
            if not want.startswith(got):
                break
    return False


def _find(name: str) -> list[Row]:
    """The open windows with that name: the program's first, then the window's title."""
    rows = WORLD.rows()
    got = [r for r in rows if _within(name, r.app) or _within(name, r.exe.removesuffix(".exe"))]
    return got or [r for r in rows if _within(name, r.title)]


def _known(name: str) -> str | None:
    from . import quicklane
    return quicklane._app(name)


# ---- the words for the two halves of a screen

@functools.lru_cache(1)
def _half_rx() -> tuple:
    from . import pccontrol
    scr = re.sub(r"\?P<\w+>", "?:", pccontrol._SCREEN)
    verb = r"(?:shifts?|move|bring|put|send|keep|place|snap|set|arrange)"
    end = (r"(?:rakh(?:o|na|do| do| dena)?|kar(?:o|na|do| do| dena)|laga(?:o|na|do| do| dena)|"
           r"daa?l(?:o|na|do| do| dena))")

    def at(n: int, half: str = "(?: half| side)?") -> str:
        return (rf"(?:(?:over to|on|to|in|at|onto) )?(?:the |my )?(?P<s{n}>left|right)(?: hand)?{half}"
                rf"(?: (?:of|on) (?P<scr{n}>{scr}))?")

    def mein(n: int, half: str = "(?: half| side)?") -> str:
        return (rf"(?:(?P<scr{n}>{scr}) (?:ke|ki|ka|pe|par|mein|me) )?(?P<s{n}>left|right){half}"
                r"(?: (?:mein|me|pe|par|ki taraf|taraf))?")
    first = rf"(?:(?P<scr0>{scr}) (?:pe|par|mein|me) )?"
    return tuple(re.compile(x) for x in (
        rf"{verb} (?P<a>.+?) {at(1)}(?: and)?(?: {verb})? (?P<b>.+?) {at(2)}",
        rf"{first}(?P<a>.+?)(?: ko)? {mein(1)}(?: aur| and)? (?P<b>.+?)(?: ko)? {mein(2)} {end}",
        rf"(?:(?:{verb}|show(?: me)?) )?{first}(?P<a>.+?) (?:and|aur) (?P<b>.+?)(?: ko)?"
        rf"(?: (?P<scr1>{scr}) (?:pe|par|mein|me))? (?:side by side|saath saath)"
        rf"(?: (?:on|of) (?P<scr2>{scr}))?(?: {end})?",
        rf"{verb} (?P<a>.+?) {at(1, ' half')}",
        rf"{first}(?P<a>.+?)(?: ko)? {mein(1, ' half')} {end}"))


def _read_half(text: str) -> tuple[dict, str] | str | None:
    """({"left": name, "right": name}, screen or ""), "no" (halves, but not for this file), None."""
    t = _norm(text)
    m = next((m for m in (rx.fullmatch(t) for rx in _half_rx()) if m), None)
    if m is None:
        return None
    g = m.groupdict()
    names = [_clean(g[k]) for k in ("a", "b") if g.get(k)]
    sides = [g.get("s1") or "left", g.get("s2") or "right"][:len(names)]
    screens = set()
    for words in filter(None, (g.get(k) for k in ("scr0", "scr1", "scr2"))):
        if not re.fullmatch(r"(?:the |my )?(?:screen|monitor|display)", words):     # else: where it is
            screens.add(_screen(words, "on") or "?")
    if len(set(sides)) < len(names) or len(screens) > 1 or "?" in screens:
        return "no"
    for n in names:
        words = set(n.split())
        if not words or len(words) > 5 or words & {"left", "right", "half", "side", "window", "windows"} or \
                _POINTS & words and not _known(n):
            return "no"
        raw = re.search(r"\W+".join(map(re.escape, n.split())), text, re.I)
        if raw and "," in raw.group():    # "Excel, Brave and Claude side by side": three
            return "no"
    return dict(zip(sides, names)), "".join(screens)


def _open(name: str) -> list[Row]:
    """`_find`, also by the usual name of an app he calls something else ("browser")."""
    known = _known(name)
    return known and _find(known) or _find(name)


# "Open Spotify and Claude side by side": he wants a closed one opened, which is Claude's.
_OPENS = re.compile(r"\b(?:open|launch|start|run|khol(?:o|na|do|kar)?|chala(?:o|na|do)|chalu)\b", re.I)


def _match_half(text: str, other: str | None, a, b):
    """match() when a hearing asks for halves (`a`, `b`: _read_half of the two)."""
    from . import quicklane
    if a is None:                         # b alone: extras takes it when the two are close
        return False if b == "no" or _read(text) or _OPENS.search(text) else None
    if a == "no" or b == "no" or other and b is None and _read(other):
        return False
    want, screen = a
    if b and (b[1] != screen or b[0].keys() != want.keys()):
        return False
    if _elsewhere(text, other):
        return False
    out, real = {}, False
    for side, name in want.items():
        got = {r.hwnd for r in _open(name)}
        ok = bool(got or _known(name) or quicklane._installed(name))
        name2 = b[0][side] if b else name
        if name2 != name:
            got2 = {r.hwnd for r in _open(name2)}
            ok2 = bool(got2 or _known(name2) or quicklane._installed(name2))
            if ok and ok2 and (got != got2 or not got):
                return False
            if ok2 and not ok:            # misheard in the first one
                name, ok = name2, True
        out[side], real = name, real or ok
    if not real:
        return None                       # no app at all ("the title on the left"): Claude
    if _OPENS.search(f"{text} {other or ''}") and not all(_open(n) for n in out.values()):
        return False if other else None   # False: extras must not take the hearing without "open"
    return "half_windows", {**out, **({"screen": screen} if screen else {})}


def _elsewhere(text: str, alt: str | None) -> bool:
    """A lane after this one has its own answer for these words, or he taught a rule about
    them: they keep their way."""
    from . import brain, habits, quicklane, selflearn
    return bool(brain.taught_first(text, alt) or
                quicklane.enabled() and quicklane.decide(text, alt) or
                habits.enabled() and habits.decide(text, alt) or
                selflearn.enabled() and selflearn.decide(text, alt))


def _ours_last() -> bool:
    """Is what `_last` holds the last thing Jarvis did? ("undo" alone.)"""
    if _last is None or WORLD.clock() - _last["at"] > (
            SOUND_S if _last["tool"] in ("volume", "audio_output") else UNDO_S):
        return False
    app = getattr(_hooks, "app", None)
    cmd = getattr(app, "_last_cmd", None)
    if _last["tool"] in ACTIONS:
        did = cmd
        if cmd and cmd.get("tool") == "steps":       # its last step (2026-12-25)
            did = ((cmd.get("args") or {}).get("steps") or [cmd])[-1]
        return not cmd or did.get("tool") in ACTIONS or cmd.get("at", 0) <= _last["at"]
    # The others also run inside routines, timers, "open X on screen 2" and tries thrown away
    # (jarvis.early): only his own command for exactly that. Control mode has its own undo.
    if not cmd or getattr(app, "control", None) is not None or cmd.get("at", 0) < _last["at"]:
        return False
    a = cmd.get("args") or {}
    if cmd.get("tool") in ACTIONS:
        return a.get("which") == "back"         # an undo that was stopped or in the way
    return cmd.get("tool") == _last["tool"] and \
        a.get("action", a.get("op", "move")) == "move"        # "window": also minimise, identify


def _open_on(text: str) -> tuple[str, str, Row] | None:
    """(screen, name, window) of "open <app> on <screen>" with that app's one window open. None: not that, so it goes
    the way it did before (opening it, a page, a file, Claude)."""
    m = _OPEN_ON.fullmatch(_norm(text))
    spec = _screen(m.group("where"), m.group("to")) if m else None
    if spec is None or spec == "?":
        return None
    name = _clean(m.group("name"))
    words = name.split()
    if not words or len(words) > 5 or _POINTS & set(words):
        return None
    hit = _find(name)                     # what the move itself takes
    if len(hit) != 1:
        return None
    r = hit[0]                            # by its program or whole title: not a window that only speaks of the name
    if not (_within(name, r.app) or _within(name, r.exe.removesuffix(".exe")) or _norm(r.title) == name):
        return None
    return spec, name, r


def placing(text: str) -> tuple[bool, str, str] | None:
    """(said with "open"?, name, screen) of "open / move <name> on <screen>" and nothing else, for control mode.
    None: not that, or no one screen is named ("the main screen", "this screen", "all screens")."""
    t = _norm(text)
    m = _OPEN_ON.fullmatch(t) or _ONE.fullmatch(t)
    spec = _screen(m.group("where"), m.group("to")) if m else None
    if spec in (None, "?", "front"):
        return None
    name = _clean(m.group("name"))
    words = name.split()
    if name == "this":                    # the window in front; "this to the second" may be anything
        if _BARE.fullmatch(m.group("where")):
            return None
    elif not words or len(words) > 5 or _POINTS & set(words):
        return None
    return m.re is _OPEN_ON, name, spec


def match(text: str, alt: str | None = None):
    """(name, args), None (not for this file), or False: the two hearings ask for different
    things, so extras must not take one of them alone."""
    if not _on or not text:
        return None
    other = alt if alt and alt.strip() else None
    ha, hb = _read_half(text), _read_half(other) if other else None
    if ha or hb:
        return _match_half(text, other, ha, hb)
    a, b = _read(text), _read(other) if other else None
    if a is None:
        got = _open_on(text)
        if got is None:
            return None
        spec, name, win = got
        two = _open_on(other) if other else None
        if _elsewhere(text, other) or two and (two[0], two[2].hwnd) != (spec, win.hwnd) or \
                b and (b.kind != "name" or b.screen != spec or {r.hwnd for r in _find(b.name)} - {win.hwnd}):
            return False
        return "move_windows", {"which": "name", "name": name, "screen": spec}
    if a.kind == "no" or b and (b.kind == "no" or b.screen != a.screen or
                                (b.kind == "back") != (a.kind == "back")):
        return False
    if a.kind == "back":
        if not _ours_last():
            return None
        # "Put them back" is no volume; and the second hearing must say it too (extras.match
        # still takes two that sound alike).
        if _last["tool"] not in ACTIONS and (a.name or other and b is None):
            return None
        return "move_windows", {"which": "back"}
    if a.kind == "all":
        if b and b.kind == "name" and (_known(b.name) or _find(b.name) or _elsewhere(other, None)):
            return False
        return "move_windows", {"which": "all", "screen": a.screen}
    if _known(a.name) or _elsewhere(text, other):
        return False
    hit = _find(a.name)
    if len(hit) != 1:
        return None                       # none, or which one: Claude, as before
    if b and (b.kind == "all" or _known(b.name) or _elsewhere(other, None) or
              {r.hwnd for r in _find(b.name)} - {hit[0].hwnd}):
        return False
    return "move_windows", {"which": "name", "name": a.name, "screen": a.screen}


def whole_only(hit: tuple, words: str) -> bool:
    """Not as one part of a longer sentence (jarvis.split): "... and put it back" may be talk
    or about that sentence. Moved windows keep their own words there."""
    return hit == ("move_windows", {"which": "back"}) and not (
        _last and _last["tool"] in ACTIONS and _BACK.fullmatch(_norm(words)))


# ---- moving --------------------------------------------------------------------------------

@dataclass
class Saved:
    """Where a window was. Its place counts from its screen's corner: a new main display
    moves every coordinate."""
    hwnd: int
    pid: int
    exe: str
    app: str
    was: int
    to: int
    rect: tuple
    zoomed: bool
    full: bool
    left: tuple | None = None       # one(): its place and zoom after the move


def _cancelled() -> bool:
    fn = getattr(_hooks, "cancelled", None)
    return bool(fn and fn())


def _windows(n: int) -> str:
    return "1 window" if n == 1 else f"{n} windows"


def _names(rows) -> str:
    seen = list(dict.fromkeys(r.app for r in rows))
    return seen[0] if len(seen) == 1 else ", ".join(seen[:-1]) + " and " + seen[-1]


def _player(exe: str) -> bool:
    """Full screen here is a page or a film, which control moves and puts back full screen."""
    from . import control, livestate
    return exe in control.PLAYERS or exe in livestate.BROWSER_EXES


def _own_screen(r: Row) -> bool:
    """Full screen and not a browser or a player: maybe a game, never touched."""
    return WORLD.full(r.hwnd) and not _player(r.exe)


def _in_the_way(rows: list[Row]) -> str:
    fg = WORLD.foreground()
    r = next((r for r in rows if r.hwnd == fg), None)
    return f"{r.app} is full screen in front, so I changed nothing." if r and _own_screen(r) else ""


def _show_on(rows: list[Row], screens: set) -> str:
    """A full-screen show or game on a screen windows would go to: they'd be raised over it."""
    mons = WORLD.screens()
    for r in rows:
        n = WORLD.screen_of(r.hwnd, mons)
        if n in screens and _own_screen(r):
            return f"{r.app} is full screen on screen {n}, so I changed nothing."
    return ""


def _there(hwnd: int, number: int) -> bool:
    for i in range(11):         # moves are posted: up to a second for the program to do it
        if WORLD.screen_of(hwnd, WORLD.screens()) == number:
            return True
        if i < 10:
            WORLD.sleep(0.1)
    return False


def _spot(hwnd: int, number: int | None, mons: list[dict]) -> tuple | None:
    """(place from that screen's corner, maximised?), None when there is no such screen."""
    corner = next((m["rect"] for m in mons if m["number"] == number), None)
    if corner is None:
        return None
    l, t, r, b = WORLD.rect(hwnd)
    return (l - corner[0], t - corner[1], r - corner[0], b - corner[1]), WORLD.zoomed(hwnd)


def _saved(r: Row, number: int, mons: list[dict]) -> Saved | None:
    was = WORLD.screen_of(r.hwnd, mons)
    spot = _spot(r.hwnd, was, mons)
    return spot and Saved(r.hwnd, r.pid, r.exe, r.app, was, number, *spot, WORLD.full(r.hwnd))


def _touched(s: Saved, mons: list[dict]) -> bool:
    """one(): moved, resized or (un)maximised on that screen since? A few pixels are the
    program's own late touch."""
    if s.left is None or s.full:
        return False
    rect, zoomed = _spot(s.hwnd, s.to, mons)
    return zoomed != s.left[1] or any(abs(a - b) > 10 for a, b in zip(rect, s.left[0]))


def _shift(r: Row, number: int, mons: list[dict], front: bool) -> Saved | None:
    """Move one window; its old place when it really is on the new screen, else None."""
    if WORLD.hung(r.hwnd):
        return None
    s = _saved(r, number, mons)
    if s is None:
        return None
    for _ in range(2):
        try:
            if s.full:                    # leaving full screen needs it in front
                WORLD.bring_up(r.hwnd)
            WORLD.move(r.hwnd, number, front or s.full)
        except Exception as e:
            log.info("stage: %s didn't move (%s)", r.exe, type(e).__name__)
        if _there(r.hwnd, number):
            return s
    return None


def _number(spec: str, mons: list[dict]) -> int | str:
    from . import pccontrol
    hit = pccontrol.resolve_screens(spec, mons)
    return hit if isinstance(hit, str) else hit[0]["number"]


def _move(which: str, spec: str, name: str = "") -> str:
    global _last
    mons, rows = WORLD.screens(), WORLD.rows()
    number = _number(spec, mons)
    if isinstance(number, str):
        return number
    stay = _in_the_way(rows)
    if stay:
        return stay
    want = rows if which == "all" else _find(name)
    if not want:
        return "There are no open windows to move." if which == "all" else \
            f"I couldn't find an open window called {name}."
    todo = [r for r in want if WORLD.screen_of(r.hwnd, mons) != number]
    if not todo:
        return f"{'Everything' if which == 'all' else _names(want)} is already on screen {number}."
    stay = _show_on(rows, {number})
    if stay:
        return stay
    from . import games
    # A DJ program isn't "played" (games.CARD_ONLY) but a set runs on it: only by name.
    dj = [r for r in todo if which == "all" and r.exe in games.CARD_ONLY]
    alone = [r for r in todo if r not in dj and (_own_screen(r) or WORLD.game(r))]
    todo = [r for r in todo if r not in alone and r not in dj]
    single = which == "name"
    front, moved, refused, stopped = WORLD.foreground(), [], [], False
    for r in reversed(todo):              # from the bottom up, so their order stays
        if _cancelled():
            stopped = True
            break
        got = _shift(r, number, mons, single)
        if got:
            moved.append(got)
            _last = {"tool": "move_windows", "at": WORLD.clock(), "moved": moved}
        else:
            refused.append(r)
    if not single and any(r.hwnd == front for r in rows) and WORLD.foreground() != front \
            and not WORLD.hung(front):
        WORLD.bring_up(front)
    if stopped:
        return f"Stopped: {len(moved)} of {_windows(len(todo))} moved." + \
            (" Say undo to put them back." if moved else "")
    out = []
    if moved:
        out.append(f"Moved {moved[0].app if single else _windows(len(moved))} to screen {number}.")
    from . import control
    admin = [r for r in refused if control.as_admin(r.hwnd)]
    if admin:
        out.append(control.admin_line(_names(admin[:1])))
        refused = [r for r in refused if r not in admin]
    if refused:
        out.append(f"{_names(refused)} didn't move.")
    if alone:
        out.append(f"I left {_names(alone)} alone: full screen or a game.")
    if dj:
        out.append(f"I left {_names(dj)} alone: a DJ program.")
    mons = WORLD.screens()
    behind = {o for h, o in WORLD.dialogs({s.hwnd for s in moved})
              if WORLD.screen_of(h, mons) != number}
    if behind:
        out.append(f"A dialog of {_names([s for s in moved if s.hwnd in behind])} stayed behind.")
    return " ".join(out)


def _half_of(hwnd: int, number: int) -> str:
    """The half of that screen it fills now, "" for none."""
    from .control_pc import side_of
    work = next((m["work"] for m in WORLD.screens() if m["number"] == number), None)
    return "" if work is None or WORLD.zoomed(hwnd) else side_of(WORLD.rect(hwnd), work)


def _to_half(r: Row, side: str, number: int, mons: list[dict]) -> tuple[Saved | None, bool]:
    """(its old place when it moved at all, does it fill that half now?)"""
    if WORLD.hung(r.hwnd):
        return None, False
    if _half_of(r.hwnd, number) == side:
        return None, True
    s = _saved(r, number, mons)
    if s is None:
        return None, False
    work = next(m["work"] for m in mons if m["number"] == number)
    done = False
    try:
        WORLD.snap(r.hwnd, side, work)
        for i in range(11):               # posted: up to a second for the program to do it
            done = _half_of(r.hwnd, number) == side
            if done or i == 10:
                break
            WORLD.sleep(0.1)
    except Exception as e:
        log.info("stage: %s didn't go to its half (%s)", r.exe, type(e).__name__)
    mons = WORLD.screens()
    s.to = WORLD.screen_of(r.hwnd, mons)
    s.left = _spot(r.hwnd, s.to, mons)
    return (s if s.left and (s.to, *s.left) != (s.was, s.rect, s.zoomed) else None), done


def _halves(want: dict, spec: str) -> str:
    """want: {"left": name, "right": name}, or one of them."""
    global _last
    mons, rows = WORLD.screens(), WORLD.rows()
    stay = _in_the_way(rows)
    if stay:
        return stay
    todo, wrong = {}, []
    for side, name in want.items():
        got = _open(name)
        if len(got) == 1:
            todo[side] = got[0]
        else:
            wrong.append(f"There are {len(got)} open windows called {name}." if got else
                         f"I couldn't find an open window called {name}.")
    if wrong:
        return " ".join(wrong) + " Nothing was moved."
    if len({r.hwnd for r in todo.values()}) < len(todo):
        return f"Both names are the same {_names(todo.values())} window. Nothing was moved."
    number = _number(spec, mons) if spec else WORLD.screen_of(next(iter(todo.values())).hwnd, mons)
    if not isinstance(number, int):
        return number or "I couldn't tell which screen that is."
    stay = _show_on(rows, {number})
    if stay:
        return stay
    alone = [r for r in todo.values() if WORLD.full(r.hwnd) or WORLD.game(r)]
    if alone:
        return f"{_names(alone)}: full screen or a game, so I changed nothing."
    front, moved, there, refused = WORLD.foreground(), [], {}, []
    for side, r in todo.items():
        if _cancelled():
            return f"Stopped: {len(moved)} of {_windows(len(todo))} moved." + \
                (" Say undo to put them back." if moved else "")
        saved, done = _to_half(r, side, number, mons)
        if saved:
            moved.append(saved)
            _last = {"tool": "half_windows", "at": WORLD.clock(), "moved": moved}
        if done:
            there[side] = r
        else:
            refused.append(f"{r.app} didn't go to the {side} half.")
    # Both on top of what covered them; the one he was in keeps the keyboard.
    for r in sorted(there.values(), key=lambda r: r.hwnd == front):
        WORLD.bring_up(r.hwnd)
    said = [f"{r.app} is on the {side} half" for side, r in there.items()]
    return " ".join(([f"{' and '.join(said)} of screen {number}."] if said else []) + refused)


def _home(s: Saved) -> bool:
    """Is it really back in its old place on the same screen (half_windows)?"""
    for i in range(11):
        rect, zoomed = _spot(s.hwnd, s.was, WORLD.screens()) or ((), None)
        if zoomed == s.zoomed and (zoomed or all(abs(a - b) <= 10 for a, b in zip(rect, s.rect))):
            return True
        if i < 10:
            WORLD.sleep(0.1)
    return False


def _return(moved: list[Saved]) -> tuple[int, list[Saved], list[Saved], bool]:
    """Put windows back: (how many, changed since, refused, stopped)."""
    done, changed, refused = 0, [], []
    front, mine = WORLD.foreground(), {s.hwnd for s in moved}
    for i, s in enumerate(moved):
        if _cancelled():
            return done, changed, refused, True
        mons = WORLD.screens()
        corner = next((m["rect"] for m in mons if m["number"] == s.was), None)
        if not WORLD.same(s.hwnd, s.pid, s.exe) or WORLD.screen_of(s.hwnd, mons) != s.to or \
                _touched(s, mons):
            changed.append(s)             # closed, minimised or moved by him: his
            continue
        if corner is None or WORLD.hung(s.hwnd):
            refused.append(s)
            continue
        try:
            if s.full or WORLD.full(s.hwnd):
                WORLD.bring_up(s.hwnd)
                WORLD.move(s.hwnd, s.was, True)
            else:
                l, t, r, b = s.rect
                WORLD.place(s.hwnd, (l + corner[0], t + corner[1], r + corner[0], b + corner[1]),
                            s.zoomed)
                if not _there(s.hwnd, s.was):
                    WORLD.move(s.hwnd, s.was, False)
        except Exception as e:
            log.info("stage: %s didn't go back (%s)", s.exe, type(e).__name__)
        if _there(s.hwnd, s.was) and (s.was != s.to or _home(s)):
            done += 1
        else:
            refused.append(s)
    if front in mine and WORLD.foreground() != front and not WORLD.hung(front):
        WORLD.bring_up(front)
    return done, changed, refused, False


def _back(last: dict | None) -> str:
    """`last`: what "back" was about when the command was planned. A step before this one
    ("volume 20 and put everything back") has its own record by now (2026-12-25)."""
    global _last
    if last is None and moved():
        last = _last
    if last is None:
        return "There's nothing to put back."
    if "back" in last:
        _last = None
        try:
            return last["back"]() if last["still"]() else \
                f"The {last['what']} changed since, so I left it alone."
        except Exception:
            log.warning("undo: the %s didn't go back", last["what"], exc_info=True)
            return f"I couldn't put the {last['what']} back."
    rows = WORLD.rows()
    stay = _in_the_way(rows) or _show_on(rows, {s.was for s in last["moved"]})
    if stay:
        return stay
    done, changed, refused, stopped = _return(last["moved"])
    if stopped:
        _last = last
        return f"Stopped: {done} of {_windows(len(last['moved']))} put back."
    _last = None
    out = [f"Put {_windows(done)} back."] if done else ["Nothing was put back."]
    if changed:
        out.append(f"{_names(changed)} changed since: left alone.")
    if refused:
        out.append(f"{_names(refused)} didn't move.")
    return " ".join(out)


# ---- plans ---------------------------------------------------------------------------------

def plan(name: str, args: dict | None = None):
    """Plain text back, never tools.Failed: that asks Claude for another way, and a window
    that refuses to move here won't move for Claude either."""
    if name not in ACTIONS:
        return None
    from .tools import Plan
    a = dict(args or {})
    if a.get("which") == "back":
        last = _last
        label, fn = "↩  Put back", lambda: _back(last)
    elif name == "half_windows":
        want = {side: str(a[side]) for side in ("left", "right") if a.get(side)}
        label = "🪟  " + "  ·  ".join(f"{who.title()} {side}" for side, who in want.items())
        where = str(a.get("screen") or "")
        if where:
            label += f"  ·  screen {where}" if where.isdigit() else f"  ·  {where} screen"

        def fn():
            return _halves(want, where)
    else:
        which = "name" if a.get("which") == "name" else "all"
        who = str(a.get("name") or "")
        screen = str(a.get("screen") or "")
        where = f"screen {screen}" if screen.isdigit() else \
            "this screen" if screen == "front" else f"{screen} screen"
        label = f"🪟  {who.title() if which == 'name' else 'Everything'}  ·  {where}"

        def fn():
            return _move(which, screen, who)

    def run() -> str:
        with _lock:
            return fn() if _on else "Moving windows is off."
    return Plan(label, run)


COMMANDS = [
    {"bucket": "apps", "action": "move_windows", "title": "Move every window, or any one by name",
     "say": ["shift everything to the third monitor", "move all my windows to screen 2",
             "shift Audacity to the third monitor", "undo", "put everything back"],
     "does": "Moves the open windows to that screen and says how many really moved and which "
             "refused. Maximised windows stay maximised. \"Undo\" puts them back where they were, "
             "for 10 minutes.",
     "notes": ["fixed phrase", "no Claude call", "leaves minimised windows and full-screen games alone",
               "DJ programs move only by name"]},
    {"bucket": "apps", "action": "half_windows", "title": "Two windows next to each other",
     "say": ["put Excel on the left and Brave on the right", "Excel and Brave side by side",
             "put Excel on the left half of screen 2", "Excel ko left mein aur Brave ko right mein rakho"],
     "does": "Gives each window its half of the screen you name, else of the screen the left one is "
             "on. If a name fits no open window, or more than one, it says which and moves nothing. "
             "\"Undo\" puts them back, for 10 minutes.",
     "notes": ["fixed phrase", "no Claude call", "\"the left screen\" still means that screen"]},
    {"bucket": "pc", "action": "move_windows", "title": "Undo the last change",
     "say": ["undo that", "put it back", "change it back"],
     "does": "Right after a volume, sound output or main display change, or moving one window: "
             "puts that one thing back as it was, for 10 minutes. If you changed it yourself since, "
             "it is left alone and the box says so.",
     "notes": ["fixed phrase", "no Claude call", "the last action only, once"]},
]
