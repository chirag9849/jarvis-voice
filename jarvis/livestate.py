"""What is open right now, with ids Claude can act on (rebuild 2026-11-27, part A; owner:
"why do these things, like basic things like when switching to a Brave tab, fail at
all?"). Claude used to see a one-line "Right now" summary and pick from narrow actions,
so "go to the jiyein kyu tab" became Ctrl+Tab, a Spotify song or the paid screen agent.

`snapshot()` reads, read-only and fast:
- Brave's tabs (browser.brave_tabs on the tab strip, ~5 ms a window once its strip is
  known, ~50 ms the first time), each with an id "t1".."tN" (Brave windows in Windows'
  z-order, front first, then each window's tabs in order), title, site (jarvis.sites),
  playing (Brave's "Audio playing" mark), showing, its window's id;
- the top-level windows (winfocus.top_windows, ~2 ms), each with an id "w1".."wN"
  (front first), app (exe), title, screen (the owner's numbers, control.monitors),
  minimized, in front.
Private / Incognito / InPrivate windows are left out entirely (their tabs too); Jarvis's
own windows, the desktop, the taskbar and tool windows are not listed.

`Snapshot.text()` is the block for Claude's request (<= TEXT_MAX characters; the tab in
front and playing tabs are kept first when it has to drop some; titles cut at a word).
The ids live for one command: cloud_brain keeps the snapshot it showed Claude (`keep`)
and puts its id into the chosen action's args ("snap"); `resolve_tab` / `resolve_window`
turn an id from THAT snapshot (at most MAX_AGE_S old) into the real tab (read again in
the acting thread, matched by its UI Automation runtime id) or window handle (still
open, same process). An id from another or an old snapshot never resolves.

Time box: the window list is read on the snapshot's own thread; the browser windows'
accessibility names on a second one (_Names: a late name = no title); Brave's tabs on one
long-lived reader thread (so browser's tab-strip cache keeps working), and the caller
never waits more than the budget (BUDGET_S, 0.15 s): late tabs make a partial snapshot
("Brave tabs: not read in time"). A reader still stuck on an earlier read is skipped.

The actions (`browser_op`, `window_op`) reuse jarvis.wincontrol's code paths (its WORLD:
select, bring up, full screen, key presses checked against the window in front, the
close Confirm and its refusals: never Jarvis, File Explorer / the desktop, Windows' own
parts, a game). Closing returns tools.Confirm kind "close" (rule 6: "allowed, allowed").
Every Windows / Brave call here is in `_World` (`WORLD`); tests pass fakes.
"""
from __future__ import annotations

import itertools
import logging
import queue
import re
import threading
import time
from collections import OrderedDict
from dataclasses import dataclass, field, replace

from . import titlemask, whichbrowser

log = logging.getLogger("jarvis.livestate")

BUDGET_S = 0.15            # the longest a command waits for the snapshot
NAMES_S = 0.3              # the longest a look waits for the browser windows' names (a command: NAMES_SHARE of its budget)
NAMES_SHARE = 0.4
MAX_AGE_S = 60.0           # an id older than this never resolves
TEXT_MAX = 1500            # characters of the block in Claude's request
TAB_TITLE_MAX = 56
WIN_TITLE_MAX = 44
MAX_WINDOWS = 14
KEEP = 8                   # snapshots kept for resolving (parallel Claude calls)
ID_TOOLS = ("browser", "window_ctl")   # the tools whose args get the snapshot's id

HEADER = ("Open now. The open Brave tabs and windows are listed with ids; to switch, "
          "close, reload a tab or focus / move / close a window, use browser / window_ctl "
          "with that id; to press a key use keys.")

SHELL_CLASSES = {"Progman", "WorkerW", "Shell_TrayWnd", "Shell_SecondaryTrayWnd",
                 "NotifyIconOverflowWindow", "TopLevelWindowForOverflowXamlIsland"}
BROWSER_EXES = {"brave.exe", "chrome.exe", "msedge.exe", "firefox.exe", "opera.exe",
                "vivaldi.exe", "librewolf.exe", "waterfox.exe"}
whichbrowser.programs(BROWSER_EXES)
# A private window: the browser's own marks in its title (Chromium "(Incognito)", Brave
# "Private" / "New Private Tab" / "Private Window with Tor", Edge "InPrivate", Firefox
# "Private Browsing"). Only checked on browser windows and Brave's tab names.
PRIVATE = re.compile(r"\((?:incognito|private|inprivate)\)\s*$|\[inprivate\]|\binprivate\b|"
                     r"[-\u2013\u2014]\s*(?:private|incognito)(?: browsing| window)?\s*$|"
                     r"\bprivate browsing\s*$|^(?:new private tab|private window with tor|"
                     r"new incognito tab)\b", re.I)
# How browsers mark a private window in other languages, and Tor: at the end of the title, or in brackets there.
_PRIVATE_MARK = re.compile(
    r"(?:[-\u2013\u2014(\[]\s*|^)(?:tor browser|(?:mozilla |firefox |brave |opera |google chrome |microsoft edge )*(?:\w+ )?"
    r"(?:private|incognito|inprivate|inkognito\w*|inc[o\u00f3]gnit[oa]\w*|priv[e\u00e9]e?|privad[oa]|privat(?:e[rsn]?)?|anonym\w*|"
    r"\u043f\u0440\u0438\u0432\u0430\u0442\u043d\w*|\u0438\u043d\u043a\u043e\u0433\u043d\u0438\u0442\u043e|\u9690\u79c1|\u65e0\u75d5|\u7121\u75d5|\u30b7\u30fc\u30af\u30ec\u30c3\u30c8|"
    r"\u30d7\u30e9\u30a4\u30d9\u30fc\u30c8|\uc2dc\ud06c\ub9bf|\u0917\u0941\u092a\u094d\u0924|\u0928\u093f\u091c\u0940)"
    r"(?: (?:browsing|window|tab|mode|with tor|fenster|modus|surfen|navigation|\w*\u0432\u043a\u043b\u0430\u0434\w*))*)\s*[)\]]?\s*$", re.I)
# A Brave tab that only exists in a private window (its new-tab pages).
PRIVATE_TAB = re.compile(r"^(?:new private tab|private window with tor|new incognito tab)\b",
                         re.I)
WS_EX_TOOLWINDOW, WS_EX_APPWINDOW = 0x80, 0x40000

_ids = itertools.count(1)
LATE_MAX_S = 30.0            # a read of Brave's tabs that came too late is still told of for this long


def now() -> float:
    """The clock for snapshot ages (tests patch it)."""
    return time.monotonic()


# ---- what a snapshot holds -------------------------------------------------------------

@dataclass
class Tab:
    id: str
    title: str
    site: str | None
    playing: bool
    showing: bool
    window: str | None          # the id of its Brave window in the window list
    hwnd: int
    place: int                  # 1-based, in its window
    rid: tuple | None = None    # UI Automation runtime id (stable while the tab lives)
    name: str = ""              # the tab's raw name (Brave's additions included)


@dataclass
class Window:
    id: str
    app: str
    exe: str
    title: str
    screen: int | None
    minimized: bool
    front: bool
    hwnd: int
    pid: int


@dataclass
class Snapshot:
    id: str
    at: float
    tabs: list[Tab] = field(default_factory=list)
    windows: list[Window] = field(default_factory=list)
    partial: bool = False        # Brave's tabs weren't read in time
    old_rows: list = field(default_factory=list)  # ... then the rows of an earlier read that came too late for it
    old_s: float = 0.0                            # ... begun this many seconds ago
    brave_open: bool = False
    ms: float = 0.0

    def tab(self, tab_id: str) -> Tab | None:
        want = _norm_id(tab_id, "t")
        return next((t for t in self.tabs if t.id == want), None)

    def window(self, window_id: str) -> Window | None:
        want = _norm_id(window_id, "w")
        return next((w for w in self.windows if w.id == want), None)

    def fresh(self) -> bool:
        return now() - self.at <= MAX_AGE_S

    def keep(self) -> "Snapshot":
        keep(self)
        return self

    def text(self, limit: int = TEXT_MAX) -> str:
        return render(self, limit)

    def resolve_tab(self, tab_id: str, world=None):
        return _resolve_tab(self, tab_id, world or WORLD)

    def resolve_window(self, window_id: str, world=None):
        return _resolve_window(self, window_id, world or WORLD)


def _norm_id(value, prefix: str) -> str:
    v = re.sub(r"[^a-z0-9]", "", str(value or "").lower())
    if re.fullmatch(r"\d{1,3}", v):
        v = prefix + v
    return v


# ---- the snapshots kept for this command (and parallel ones) ---------------------------

_RECENT: "OrderedDict[str, Snapshot]" = OrderedDict()
_RECENT_LOCK = threading.Lock()


def keep(snap: Snapshot) -> None:
    with _RECENT_LOCK:
        _RECENT[snap.id] = snap
        _RECENT.move_to_end(snap.id)
        while len(_RECENT) > KEEP:
            _RECENT.popitem(last=False)


def find(snap_id: str | None = None) -> Snapshot | None:
    """The snapshot with that id (any age; callers check fresh()), or with no id the
    newest one kept."""
    with _RECENT_LOCK:
        if snap_id:
            return _RECENT.get(str(snap_id))
        return next(reversed(_RECENT.values()), None) if _RECENT else None


def forget() -> None:
    with _RECENT_LOCK:
        _RECENT.clear()


STALE = "I don't have a fresh list of what's open. Say it again."


def _snap_for(snap_id: str | None) -> tuple[Snapshot | None, str]:
    snap = find(snap_id)
    if snap is None:
        return None, STALE
    if not snap.fresh():
        return None, STALE
    return snap, ""


def resolve_tab(tab_id: str, snap_id: str | None = None, world=None):
    """(the tab as a browser.brave_tabs entry read now, "") or (None, why)."""
    snap, why = _snap_for(snap_id)
    if snap is None:
        return None, why
    return _resolve_tab(snap, tab_id, world or WORLD)


def resolve_window(window_id: str, snap_id: str | None = None, world=None):
    """(the Window, still open, "") or (None, why)."""
    snap, why = _snap_for(snap_id)
    if snap is None:
        return None, why
    return _resolve_window(snap, window_id, world or WORLD)


def short(title: str, limit: int) -> str:
    """A title cut at a word, no ellipsis (the box and the prompt)."""
    t = " ".join((title or "").split())
    if len(t) <= limit:
        return t
    cut = t[:limit].rsplit(" ", 1)[0].rstrip(" -|:,")
    return cut or t[:limit]


def _resolve_tab(snap: Snapshot, tab_id: str, world):
    if not snap.fresh():
        return None, STALE
    tab = snap.tab(tab_id)
    if tab is None:
        return None, f"There's no tab {tab_id or '(none named)'} in the list I have."
    gone = f"The \"{short(tab.title, 50)}\" tab isn't open any more."
    try:
        fresh = list(world.fresh_tabs(tab.hwnd) or [])
    except Exception:
        log.info("livestate: couldn't read the tabs of window %s again", tab.hwnd,
                 exc_info=True)
        return None, whichbrowser.text("I couldn't read Brave's tabs.")
    if tab.rid is not None:
        for e in fresh:
            try:
                if world.rid(e["tab"]) == tab.rid:
                    return e, ""
            except Exception:
                continue
    # No runtime id (or it changed): the same title at the same place, else the only tab
    # in that window with that title.
    same = [i for i, e in enumerate(fresh) if (e.get("title") or "") == tab.title]
    for i in same:
        if i + 1 == tab.place:
            return fresh[i], ""
    if len(same) == 1:
        return fresh[same[0]], ""
    return None, gone


def _resolve_window(snap: Snapshot, window_id: str, world):
    if not snap.fresh():
        return None, STALE
    w = snap.window(window_id)
    if w is None:
        return None, f"There's no window {window_id or '(none named)'} in the list I have."
    try:
        alive = world.is_window(w.hwnd) and world.pid_of(w.hwnd) == w.pid
    except Exception:
        alive = False
    if not alive:
        return None, f"{w.app} isn't open any more."
    return w, ""


# ---- reading it ------------------------------------------------------------------------

class _Reader:
    """One long-lived thread for Brave's tabs (UI Automation): browser's tab-strip cache
    is per thread, and a hung read never blocks a command (busy = skipped)."""

    def __init__(self):
        self._jobs: queue.Queue = queue.Queue()
        self._busy = threading.Event()
        self._thread: threading.Thread | None = None
        self._lock = threading.Lock()
        self._last: tuple | None = None          # (begun at, whose, result, note): kept when it came too late, too
        self.took: float | None = None           # seconds the last read that ended needed

    def late(self, tag, max_age: float) -> tuple[float, list] | None:
        """(how old, rows) of the newest read that ended, for what is not dangerous."""
        got = self._last
        if got is None or got[1] != tag or time.monotonic() - got[0] > max_age:
            return None
        return time.monotonic() - got[0], got[2]

    def whole(self, tag) -> tuple | None:
        """(begun at, rows, the note it was asked with) of the newest read that ended."""
        got = self._last
        return None if got is None or got[1] != tag else (got[0], got[2], got[3])

    def ask(self, fn, tag, note=None) -> None:
        """A read for the background: only when the reader is idle, and nobody waits for it."""
        if not self._busy.is_set() and self._jobs.empty():
            self._start()
            self._jobs.put((fn, {"done": threading.Event(), "tag": tag, "note": note}))

    def _start(self) -> None:
        with self._lock:
            if self._thread is None or not self._thread.is_alive():
                self._thread = threading.Thread(target=self._loop, daemon=True,
                                                name="livestate-tabs")
                self._thread.start()

    def _loop(self) -> None:
        while True:
            fn, box = self._jobs.get()
            self._busy.set()
            try:
                began = time.monotonic()
                box["result"] = fn()
                self.took = time.monotonic() - began
                self._last = (began, box["tag"], box["result"], box.get("note"))
            except Exception as e:
                box["error"] = e
            finally:
                self._busy.clear()
                box["done"].set()

    def run(self, fn, timeout: float, tag=None, note=None):
        """fn()'s result, or None when the reader is busy or fn takes longer."""
        if self._busy.is_set() or not self._jobs.empty():
            log.info("livestate: the tab reader is still busy; no tabs this time")
            return None
        self._start()
        box = {"done": threading.Event(), "tag": tag, "note": note}
        self._jobs.put((fn, box))
        if not box["done"].wait(max(0.0, timeout)):
            log.info("livestate: Brave's tabs took over %.0f ms; a partial list",
                     timeout * 1000)
            return None
        if "error" in box:
            log.info("livestate: reading Brave's tabs failed: %s", box["error"])
            return None
        return box["result"]


_READER = _Reader()


class _Names:
    """One long-lived thread for the browser windows' accessibility names (2026-12-25: on a busy PC the
    first one took 247 ms on the snapshot's own thread, and Claude lost the whole window list). A window
    stays what it is, so each is read once; one that can't be read is asked again."""

    def __init__(self):
        self._jobs: queue.Queue = queue.Queue()
        self._thread: threading.Thread | None = None
        self._news = threading.Condition()       # guards each world's _marks and _asked, too

    def marks(self, world, here: list[tuple[int, int]], wait: float) -> dict[tuple[int, int], bool]:
        """{(window, pid): does its name say private} of those known after at most `wait` seconds; a name
        that comes later is there for the next look."""
        with self._news:
            known = world.__dict__.setdefault("_marks", {})
            asked = world.__dict__.setdefault("_asked", {})       # being read: since when
            for k in [k for k in known if k not in here]:
                known.pop(k)
            want = [k for k in here if k not in known]
            for k in want:
                if k not in asked:
                    asked[k] = time.monotonic()
                    self._put((world, k))
            if want:                             # one that hangs isn't waited for at every look
                left = min(wait, max(asked[k] for k in want) + NAMES_S - time.monotonic())
                if not self._news.wait_for(lambda: not any(k in asked for k in want), max(0.0, left)):
                    log.info("livestate: a browser window's name isn't read yet; it goes without its title")
            return dict(known)

    def ready(self, world) -> None:
        """Load what the first read needs, before anybody waits for it."""
        with self._news:
            self._put((world, None))

    def _put(self, job) -> None:
        self._jobs.put(job)
        if self._thread is None or not self._thread.is_alive():
            self._thread = threading.Thread(target=self._loop, daemon=True, name="livestate-names")
            self._thread.start()

    def _loop(self) -> None:
        keep = []                                # Windows' reader stays loaded as long as this thread lives
        while True:
            world, k = self._jobs.get()
            name = ""
            try:
                if k is None:
                    keep[:] = keep or [world.reader()]
                    continue
                name = world.name_of(k[0])
            except Exception:
                log.debug("livestate: couldn't read a window's name", exc_info=True)
            with self._news:
                world._asked.pop(k, None)
                if name:
                    world._marks[k] = private_mark(name)
                self._news.notify_all()


_NAMES = _Names()


class _World:
    """The real calls (read-only, except the window actions at the end). Tests pass a
    fake with the same methods."""

    fast = None                                  # tab_cached.read, once a trial proved it

    def __init__(self):
        self._exe: dict[int, tuple[float, str]] = {}
        self._mons: tuple[float, list] | None = None

    def windows(self) -> list[tuple[int, int, str]]:
        from . import winfocus
        return winfocus.top_windows()

    def foreground(self) -> int:
        import ctypes
        return int(ctypes.windll.user32.GetForegroundWindow() or 0)

    def own_pid(self) -> int:
        import os
        return os.getpid()

    def exe_of(self, pid: int) -> str:
        t = time.monotonic()
        got = self._exe.get(pid)
        if got and t - got[0] < 60:
            return got[1]
        try:
            import psutil
            exe = (psutil.Process(pid).name() or "").lower()
        except Exception:
            exe = ""
        if len(self._exe) > 256:
            self._exe.clear()
        self._exe[pid] = (t, exe)
        return exe

    def name_of(self, hwnd: int) -> str:
        """The window's accessibility name, "" when it can't be read (a window that hangs isn't asked)."""
        try:
            import ctypes

            import uiautomation as auto
            if ctypes.windll.user32.IsHungAppWindow(hwnd):
                return ""
            try:
                keep = auto.UIAutomationInitializerInThread(debug=False)     # noqa: F841  (COM lives as long as it does)
            except Exception:
                pass                             # this thread has it already, in another way
            return auto.ControlFromHandle(hwnd).Name or ""
        except Exception:
            log.debug("livestate: couldn't read a window's name", exc_info=True)
            return ""

    def reader(self):
        """UI Automation, loaded for this thread as long as the result is kept."""
        import uiautomation as auto
        return auto.UIAutomationInitializerInThread(debug=False)

    def class_name(self, hwnd: int) -> str:
        import ctypes
        buf = ctypes.create_unicode_buffer(128)
        ctypes.windll.user32.GetClassNameW(hwnd, buf, 128)
        return buf.value

    def ex_style(self, hwnd: int) -> int:
        import ctypes
        return int(ctypes.windll.user32.GetWindowLongW(hwnd, -20) or 0) & 0xFFFFFFFF

    def owner(self, hwnd: int) -> int:
        import ctypes
        return int(ctypes.windll.user32.GetWindow(hwnd, 4) or 0)       # GW_OWNER

    def minimized(self, hwnd: int) -> bool:
        import ctypes
        return bool(ctypes.windll.user32.IsIconic(hwnd))

    def screens(self, hwnds: list[int]) -> dict[int, int | None]:
        """The owner's screen number of each window (control.monitors, kept 10 s)."""
        from . import control
        t = time.monotonic()
        if self._mons is None or t - self._mons[0] > 10:
            self._mons = (t, control.monitors())
        mons = self._mons[1]
        out = {}
        for h in hwnds:
            try:
                out[h] = control.monitor_of(h, mons)
            except Exception:
                out[h] = None
        return out

    def read_tabs(self, hwnds: list[int]) -> list[dict]:
        """Plain data only (this runs on the reader thread): {"hwnd", "name", "title",
        "site", "audible", "showing", "place", "rid"} per tab, windows in the given
        order. A window whose tabs say it is private is dropped whole."""
        if self.fast is not None:                # tab_cached: proven equal and faster this session
            try:
                got = self.fast(hwnds)
                if got or not hwnds:
                    return got
                log.info("livestate: the cached tab read gave nothing; today's read from here on")
            except Exception as e:
                log.info("livestate: the cached tab read failed (%s); today's read from here on", type(e).__name__)
            self.fast = None
        out = []
        for h in hwnds:
            for i, e in enumerate(self.fresh_tabs(h)):
                out.append({"hwnd": h, "name": e.get("name") or "",
                            "title": e.get("title") or "", "site": e.get("site"),
                            "audible": bool(e.get("audible")),
                            "showing": bool(e.get("showing")), "place": i + 1,
                            "rid": self.rid(e.get("tab"))})
        return out

    def fresh_tabs(self, hwnd: int) -> list[dict]:
        """browser.brave_tabs entries of one Brave window, read in this thread."""
        import uiautomation as auto
        from . import browser
        win = auto.ControlFromHandle(hwnd)
        if win is None:
            return []
        return browser.brave_tabs(wins=[win])

    def rid(self, tab) -> tuple | None:
        from . import browser
        return browser._rid(tab) if tab is not None else None

    def is_window(self, hwnd: int) -> bool:
        import ctypes
        u = ctypes.windll.user32
        return bool(u.IsWindow(hwnd)) and bool(u.IsWindowVisible(hwnd))

    def pid_of(self, hwnd: int) -> int:
        import ctypes
        from ctypes import wintypes
        pid = wintypes.DWORD(0)
        ctypes.windll.user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
        return int(pid.value)

    # ---- window actions (window_op) ----
    def show(self, hwnd: int, cmd: int) -> bool:
        from . import control
        return control.show(hwnd, cmd)

    def bring_up(self, hwnd: int) -> bool:
        from . import winfocus
        return bool(winfocus.bring_up(hwnd))

    def move_to_screen(self, hwnd: int, number: int) -> str | None:
        from . import control
        return control.move_asked(hwnd, int(number))


WORLD = _World()


def _app_name(exe: str, title: str) -> str:
    from . import control, wincontrol
    if exe == "applicationframehost.exe":
        return short(title, 30) or "App"
    if exe and exe == whichbrowser.exe():
        return whichbrowser.name()
    return wincontrol.NAMES.get(exe) or control.FRIENDLY.get(exe) or \
        (exe.removesuffix(".exe").title() if exe else "App")


def private_mark(*names: str) -> bool:
    """Does a browser window's title or accessibility name say that it is private? Chromium says
    "(Incognito)" only in the second. The one check, also for control_see and history."""
    return any(PRIVATE.search(n or "") or _PRIVATE_MARK.search(n or "") for n in names)


def _private(exe: str, title: str) -> bool:
    return exe in BROWSER_EXES and private_mark(title)


def _named_private(world, wins: list[tuple[int, int, str, str]], wait: float = NAMES_S) -> tuple[set[int], set[int]]:
    """(the browser windows whose accessibility name says private, those whose name can't be read or isn't
    read after `wait` seconds: nobody knows yet that these are ordinary)."""
    here = [(h, pid) for h, pid, _, exe in wins if exe in BROWSER_EXES]
    known = _NAMES.marks(world, here, wait)
    return {h for h, pid in here if known.get((h, pid))}, {h for h, pid in here if (h, pid) not in known}


def _listed(world, hwnd: int, pid: int, title: str, me: int) -> tuple[bool, str]:
    """(list this window?, its exe)."""
    if not title or pid == me:
        return False, ""
    try:
        if world.class_name(hwnd) in SHELL_CLASSES:
            return False, ""
        ex = world.ex_style(hwnd)
        if ex & WS_EX_TOOLWINDOW and not ex & WS_EX_APPWINDOW:
            return False, ""
        if world.owner(hwnd) and not ex & WS_EX_APPWINDOW:
            return False, ""
        exe = world.exe_of(pid)
    except Exception:
        return False, ""
    from . import wincontrol
    if not exe or exe in wincontrol.NEVER_JARVIS:
        return False, ""                  # Jarvis's own helpers and unknown programs
    if exe in wincontrol.NEVER_WINDOWS and exe != "applicationframehost.exe":
        return False, ""
    if _private(exe, title):
        return False, ""
    return True, exe


def brave_windows(world) -> list[tuple[int, str]]:
    """(window, title) of his browser's windows whose tabs may be read: none that is or may be private."""
    wins = [(h, pid, t, whichbrowser.exe()) for h, pid, t in world.windows()
            if _listed(world, h, pid, t, -1) == (True, whichbrowser.exe())]
    private, unread = _named_private(world, wins)
    return [(h, t) for h, _, t, _ in wins if h not in private | unread]


def warm() -> None:
    """At the start, in the background: load the reader and read the names of the browser windows that are
    open, so that the first command finds them. Never raises."""
    world = WORLD

    def go() -> None:
        try:
            _NAMES.ready(world)
            me = world.own_pid()
            wins = [(h, pid, t, *_listed(world, h, pid, t, me)) for h, pid, t in world.windows()]
            _named_private(world, [(h, pid, t, exe) for h, pid, t, ok, exe in wins if ok], 0.0)
        except Exception:
            log.debug("livestate: couldn't get the names ready", exc_info=True)
    threading.Thread(target=go, daemon=True, name="livestate-warm").start()


def build(world=None, deadline: float | None = None, names_by: float | None = None, early=None) -> Snapshot:
    """One snapshot (see the module's notes). deadline: time.monotonic() by which Brave's
    tabs must be in; names_by: the same for the browser windows' names (default NAMES_S from
    then). early(snapshot): gets the window list as soon as it is there, before the tabs."""
    world = world or WORLD
    t0 = time.monotonic()
    deadline = t0 + BUDGET_S if deadline is None else deadline
    snap = Snapshot(id=f"s{next(_ids)}", at=now())
    try:
        raw = list(world.windows() or [])
    except Exception:
        log.info("livestate: couldn't list the windows", exc_info=True)
        raw = []
    try:
        fg = int(world.foreground() or 0)
    except Exception:
        fg = 0
    try:
        me = int(world.own_pid())
    except Exception:
        me = -1
    kept: list[tuple[int, int, str, str]] = []
    for hwnd, pid, title in raw:
        ok, exe = _listed(world, hwnd, pid, title, me)
        if ok:
            kept.append((hwnd, pid, title, exe))
    wait = NAMES_S if names_by is None else max(0.0, names_by - time.monotonic())
    private, unread = _named_private(world, kept, wait)     # an unread one stays, without its title and tabs
    kept = [(h, pid, titlemask.GONE if h in unread else t, exe) for h, pid, t, exe in kept if h not in private]
    brave = [h for h, _, _, exe in kept if exe == whichbrowser.exe()]
    snap.brave_open = bool(brave)
    if fg and any(h == fg for h, _, _, _ in kept):
        kept.sort(key=lambda w: w[0] != fg)           # the window in front first
    shown = kept[:MAX_WINDOWS]
    for extra in kept[MAX_WINDOWS:]:                  # Brave windows always listed
        if extra[3] == whichbrowser.exe():
            shown.append(extra)
    try:
        screens = world.screens([h for h, _, _, _ in shown]) or {}
    except Exception:
        screens = {}
    win_id: dict[int, str] = {}
    for i, (hwnd, pid, title, exe) in enumerate(shown):
        wid = f"w{i + 1}"
        win_id[hwnd] = wid
        try:
            mini = bool(world.minimized(hwnd))
        except Exception:
            mini = False
        snap.windows.append(Window(id=wid, app=_app_name(exe, title), exe=exe,
                                   title=title, screen=screens.get(hwnd), minimized=mini,
                                   front=hwnd == fg, hwnd=hwnd, pid=pid))
    if early is not None:
        early(replace(snap, tabs=[], windows=list(snap.windows), partial=bool(brave)))
    if brave:
        order = [h for h, _, _, exe in kept if exe == whichbrowser.exe() and h not in unread]
        left = deadline - time.monotonic()
        titles = {h: t for h, _, t, exe in kept if exe == whichbrowser.exe()}
        rows = _READER.run(lambda: world.read_tabs(order), left, id(world), titles) if left > 0 else None
        if rows is None:
            snap.partial = True
            got = _READER.late(id(world), LATE_MAX_S)
            if got is not None:
                private = {r["hwnd"] for r in got[1] if PRIVATE_TAB.search(r.get("name") or "")}
                snap.old_s = got[0]
                snap.old_rows = [r for r in got[1] if r["hwnd"] in set(order) - private]
                snap.windows = [w for w in snap.windows if w.hwnd not in private]
        else:
            private = {r["hwnd"] for r in rows if PRIVATE_TAB.search(r.get("name") or "")}
            n = 0
            for r in rows:
                if r["hwnd"] in private:
                    continue
                n += 1
                snap.tabs.append(Tab(id=f"t{n}", title=r.get("title") or "",
                                     site=r.get("site"), playing=bool(r.get("audible")),
                                     showing=bool(r.get("showing")),
                                     window=win_id.get(r["hwnd"]), hwnd=r["hwnd"],
                                     place=int(r.get("place") or 0), rid=r.get("rid"),
                                     name=r.get("name") or ""))
            if private:
                snap.windows = [w for w in snap.windows if w.hwnd not in private]
    snap.ms = round((time.monotonic() - t0) * 1000, 1)
    return snap


class Pending:
    """A snapshot being read on its own thread; get() waits at most the budget."""

    def __init__(self, world=None, budget_s: float = BUDGET_S):
        self._world = world or WORLD
        self._t0 = time.monotonic()
        self._deadline = self._t0 + budget_s
        self._names_by = self._t0 + budget_s * NAMES_SHARE
        self._done = threading.Event()
        self.snap: Snapshot | None = None
        self._early: Snapshot | None = None      # the windows alone, until the whole is there
        threading.Thread(target=self._work, daemon=True, name="livestate").start()

    def _work(self) -> None:
        try:
            self.snap = build(self._world, self._deadline, self._names_by,
                              lambda s: setattr(self, "_early", s))
        except Exception:
            log.exception("livestate: the snapshot failed")
        finally:
            self._done.set()

    def get(self) -> Snapshot | None:
        """The snapshot, or None when even the window list wasn't read in time."""
        self._done.wait(max(0.0, self._deadline + 0.02 - time.monotonic()))
        return self.snap or self._early


def begin(world=None, budget_s: float = BUDGET_S) -> Pending:
    return Pending(world, budget_s)


def snapshot(world=None, budget_s: float = BUDGET_S) -> Snapshot | None:
    """What's open right now (never blocks more than budget_s)."""
    return begin(world, budget_s).get()


# ---- the block for Claude ------------------------------------------------------------

def _tab_line(t: Tab) -> str:
    flags = [f for f in (t.site, "showing" if t.showing else "",
                         "playing" if t.playing else "") if f]
    return f"{t.id} \"{short(titlemask.shown(t.title, whichbrowser.exe(), t.site or ''), TAB_TITLE_MAX)}\"" + \
        (f" ({', '.join(flags)})" if flags else "")


def _win_line(w: Window) -> str:
    bits = [b for b in (f"screen {w.screen}" if w.screen else "",
                        "in front" if w.front else "",
                        "minimized" if w.minimized else "") if b]
    title = short(w.title, WIN_TITLE_MAX)
    app = w.app
    safe = short(titlemask.shown(w.title, w.exe), WIN_TITLE_MAX)      # no codes to Claude
    if w.exe == "applicationframehost.exe" and safe != title:         # named by its title
        app = short(safe, 30) or "App"
    shown = f" \"{safe}\"" if title and title.lower() != w.app.lower() else ""
    return f"{w.id} {app}{shown}" + (f" ({', '.join(bits)})" if bits else "")


def _tab_priority(snap: Snapshot) -> list[Tab]:
    front = next((w.hwnd for w in snap.windows if w.front and w.exe == whichbrowser.exe()), None)
    front = front if front is not None else (snap.tabs[0].hwnd if snap.tabs else None)

    def rank(t: Tab):
        if t.showing and t.hwnd == front:
            return 0
        if t.playing:
            return 1
        if t.showing:
            return 2
        return 3
    return sorted(snap.tabs, key=lambda t: (rank(t), t.hwnd != front, snap.tabs.index(t)))


def _render(snap: Snapshot, tabs: set, wins: set) -> str:
    lines = [whichbrowser.named(HEADER)]
    if snap.partial:
        lines.append(whichbrowser.named("Brave tabs: not read in time."))
    elif snap.tabs:
        groups: list[str] = []
        order: list[int] = []
        for t in snap.tabs:
            if t.hwnd not in order:
                order.append(t.hwnd)
        for h in order:
            mine = [t for t in snap.tabs if t.hwnd == h]
            listed = [_tab_line(t) for t in mine if t.id in tabs]
            if not listed:
                continue
            wid = mine[0].window or whichbrowser.name()
            more = len(mine) - len(listed)
            tail = f"; +{more} more" if more else ""
            groups.append(f"{wid}: " + "; ".join(listed) + tail)
        if groups:
            lines.append(whichbrowser.named("Brave tabs (per window, in tab order): ") +
                         " | ".join(groups))
    elif snap.brave_open:
        lines.append(whichbrowser.named("Brave tabs: none read."))
    else:
        lines.append(whichbrowser.named("Brave isn't open."))
    listed = [_win_line(w) for w in snap.windows if w.id in wins]
    if listed:
        more = len(snap.windows) - len(listed)
        lines.append("Windows (front first): " + "; ".join(listed) +
                     (f"; +{more} more" if more else ""))
    return "\n".join(lines)


def render(snap: Snapshot, limit: int = TEXT_MAX) -> str:
    """The block, at most `limit` characters: windows up to about a third of it, then
    tabs by priority (the tab showing in front, playing ones, showing ones, the rest)."""
    tabs: set = set()
    wins: set = set()
    for w in snap.windows:
        wins.add(w.id)
        if len(_render(snap, tabs, wins)) > limit // 3 + len(HEADER):
            wins.discard(w.id)
            break
    for t in _tab_priority(snap):
        tabs.add(t.id)
        if len(_render(snap, tabs, wins)) > limit:
            tabs.discard(t.id)
    for w in snap.windows:                       # room left: more windows
        if w.id not in wins:
            wins.add(w.id)
            if len(_render(snap, tabs, wins)) > limit:
                wins.discard(w.id)
    out = _render(snap, tabs, wins)
    return out if len(out) <= limit else out[:limit].rsplit(";", 1)[0]


# ---- acting on it ----------------------------------------------------------------------

_PLAYER_SITES = ("youtube", "netflix", "prime", "hotstar")
_PAGE_KEYS = {"reload": ([], "f5"), "back": (["alt"], "left"), "forward": (["alt"], "right")}
_SCHEME = re.compile(r"^[a-z][a-z0-9+.-]*:", re.I)
_HOST = re.compile(r"^(?:localhost|[\w-]+(?:\.[\w-]+)+)(?::\d{1,5})?(?:[/?#].*)?$", re.I)


def clean_url(url: str) -> str | None:
    """An http(s) address to open, "" for none, None for one never opened (javascript:,
    file:, data:, the browser's own pages) or words that aren't an address."""
    u = (url or "").strip().strip("<>\"' ")
    if not u:
        return ""
    if re.match(r"^https?://\S+$", u, re.I):
        return u[:500]
    if _SCHEME.match(u) and not re.match(r"^[\w.-]+:\d", u):
        return None
    if " " in u or not _HOST.match(u):
        return None
    return ("https://" + u)[:500]


def _tab_title(hit: dict) -> str:
    return short(hit.get("title") or hit.get("name") or "", 60) or "this"


def _log_title(hit: dict) -> str:
    """The same for the log, without codes and passwords."""
    return short(titlemask.shown(hit.get("title") or hit.get("name"), whichbrowser.exe(), hit.get("site") or ""), 60)


def _showing(wc) -> dict | None:
    from . import wincontrol
    try:
        tabs = wc.tabs()
    except Exception:
        log.info("livestate: couldn't read Brave's tabs", exc_info=True)
        return None
    return wincontrol.showing_tab(tabs, wc) if tabs else None


def _target(tab_id: str, snap: str, query: str, wc, world) -> tuple[dict | None, str]:
    """The tab an op means: its id, else (query) the tab with that name, else the tab
    showing in Brave's front window."""
    from . import wincontrol
    if tab_id:
        return resolve_tab(tab_id, snap or None, world)
    if query:
        try:
            tabs = wc.tabs()
        except Exception:
            return None, whichbrowser.text("I couldn't read Brave's tabs.")
        if not tabs:
            return None, whichbrowser.text("Brave isn't open.")
        hit = wincontrol.find_named(query, tabs, wc)
        return (hit, "") if hit else (None, f"I couldn't find a tab called \"{query}\".")
    hit = _showing(wc)
    return (hit, "") if hit else \
        (None, whichbrowser.text("I couldn't tell which Brave tab is showing."))


def _show(hit: dict, wc) -> str | None:
    """Select the tab and bring Brave up (wincontrol.switch's steps); None when it's up,
    else why not."""
    win, tab, site = hit["win"], hit["tab"], hit.get("site")
    title = _tab_title(hit)
    if not hit.get("showing"):
        try:
            wc.select(tab)
        except Exception:
            log.info("livestate: couldn't select the tab %r", _log_title(hit), exc_info=True)
            return f"I found the \"{title}\" tab, but couldn't switch to it."
        wc.sleep(0.2)
    if not wc.bring_up(win):
        return whichbrowser.text("I switched to the \"{}\" tab, but couldn't bring Brave to the "
                                 "front.").format(title)
    try:
        wc.remember(site, win, tab)
    except Exception:
        log.debug("couldn't remember the tab", exc_info=True)
    return None


def browser_op(op: str, tab_id: str = "", url: str = "", query: str = "", snap: str = "",
               *, opener=None, search_url=None, navigator=None, url_of=None, world=None,
               wc=None):
    """One `browser` action. Returns the line for the box, or a tools.Confirm (close).
    opener(url): a new Brave tab with url (tools); search_url(query): his search
    engine's address; navigator: browser.navigate_tab, url_of(win): the address Brave
    shows (browser.active_url) (tests pass fakes)."""
    from . import wincontrol
    from .tools import Confirm
    wc = wc or wincontrol.WORLD
    world = world or WORLD
    op = (op or "").strip().lower()
    if op in ("navigate", "new_tab"):
        address = clean_url(url)
        if address is None and url and not query:
            query, address = url, ""            # words, not an address: search for them
        elif address is None:
            return "I won't open that kind of address."
        if not address and query and search_url is not None:
            address = search_url(query)
        if not address:
            return "Which page? Say its address or what to search for."
        hit, why = None, ""
        if op == "navigate":
            hit, why = resolve_tab(tab_id, snap or None, world) if tab_id else \
                (_showing(wc), "")
            if hit is None and tab_id:
                return why or "I couldn't tell which tab to use."
        if hit is None:                   # a new tab asked for, or no Brave tab to use
            if opener is None:
                return "I couldn't open a new tab."
            opener(address)
            return f"Opened {_host(address)} in a new tab."
        from . import browser, sites
        nav = navigator or browser.navigate_tab
        site = hit.get("site")
        if site is None:
            # navigate_tab only sends a tab that is on the site it is told; a tab whose
            # title names no site: what its address says now.
            try:
                read = url_of or (lambda win: browser.active_url(win, wait=0.5))
                if not _show(hit, wc):
                    site = sites.of_url(read(hit["win"]) or "")
            except Exception:
                log.debug("couldn't read the tab's address", exc_info=True)
        try:
            ok = nav(hit["win"], hit["tab"], address, site)
        except Exception:
            log.info("livestate: navigating the tab failed", exc_info=True)
            ok = False
        if ok:
            if site in getattr(browser, "REUSE_SITES", ()) and sites.of_url(address) == site:
                try:
                    browser.remember_tab(site, hit["win"], hit["tab"], address)
                except Exception:
                    pass
            return f"Opened {_host(address)} in the \"{_tab_title(hit)}\" tab."
        if opener is not None:
            opener(address)
            return f"That tab couldn't be used safely, so {_host(address)} opened in a " \
                   f"new tab."
        return "I couldn't use that tab."
    if op not in ("switch", "close", "reload", "back", "forward", "full_screen"):
        return f"I can't do \"{op}\" to a tab."
    if op == "switch" and not tab_id and not query:
        return "Which tab? Say its name."
    hit, why = _target(tab_id, snap, query, wc, world)
    if hit is None:
        return why
    title = _tab_title(hit)
    if op == "close":
        return Confirm(whichbrowser.text("Close the \"{}\" tab in Brave?").format(title),
                       lambda: wincontrol._close_tab_now(hit, wc), kind="close",
                       closes=wincontrol.tab_of(hit, wc))
    no = _show(hit, wc)
    if no:
        return no
    if op == "switch":
        log.info("livestate: switched to tab %r (%s)", _log_title(hit), tab_id or query)
        return f"Switched to the \"{title}\" tab."
    if op == "full_screen":
        site = hit.get("site")
        try:
            r = wc.full_screen(site if site in _PLAYER_SITES else None)
        except Exception as e:
            log.info("livestate: full screen failed: %s", e)
            r = "I couldn't make it full screen."
        line = f"The \"{title}\" tab is full screen."
        return str(r) if r and r != "It's already full screen." else line
    mods, key = _PAGE_KEYS[op]
    hwnd = wc.hwnd_of(hit["win"])
    if wc.foreground() != hwnd:
        return whichbrowser.text("Brave isn't in front, so I didn't press anything.")
    try:
        wc.press(hwnd, mods, key, 1)
    except RuntimeError as e:
        return str(e) or "I stopped."
    did = {"reload": "Reloaded", "back": "Went back on", "forward": "Went forward on"}[op]
    return f"{did} the \"{title}\" tab."


def _host(url: str) -> str:
    m = re.match(r"^[a-z]+://(?:www\.)?([^/?#]+)", url or "", re.I)
    return m.group(1) if m else (url or "the page")


_SHOW_CMD = {"minimize": 6, "maximize": 3, "restore": 9}


def window_op(op: str, window_id: str = "", monitor: int | None = None, snap: str = "",
              *, world=None, wc=None):
    """One `window_ctl` action. Returns the line for the box, or a tools.Confirm (close).
    No id: the window in front."""
    from . import stage, wincontrol
    from .tools import Confirm
    stage.forget()                           # keeps a move's place for "undo"
    wc = wc or wincontrol.WORLD
    world = world or WORLD
    op = (op or "").strip().lower()
    if op not in ("focus", "close", "minimize", "maximize", "restore", "move"):
        return f"I can't do \"{op}\" to a window."
    if window_id:
        w, why = resolve_window(window_id, snap or None, world)
        if w is None:
            return why
        hwnd, pid, exe, title, name = w.hwnd, w.pid, w.exe, w.title, w.app
    else:
        hwnd = int(wc.foreground() or 0)
        pid = wc.pid_of(hwnd) if hwnd else 0
        exe = wc.exe_of(pid) if pid else ""
        title = next((t for h, _, t in wc.windows() if h == hwnd), "")
        name = _app_name(exe, title)
    if not hwnd:
        return "There's no window in front."
    if op == "close":
        no = wincontrol._refusal(hwnd, pid, exe, title, wc)
        if no:
            return no
        question = whichbrowser.text("Close the Brave window, with all its tabs?") \
            if exe == whichbrowser.exe() else f"Close {name}?"
        return Confirm(question, lambda: wincontrol._close_window_now(hwnd, pid, name, wc),
                       kind="close", closes=((hwnd, ""),))
    try:
        if wc.class_name(hwnd) in SHELL_CLASSES:
            return "That's the desktop or the taskbar, not a window."
    except Exception:
        pass
    if pid and pid == wc.own_pid():
        return "That's my own window."
    if op == "focus":
        from . import control
        return f"Brought up {name}." if world.bring_up(hwnd) or control.is_in_front(hwnd) else \
            f"Windows kept {name} behind."
    if op == "move":
        if not monitor:
            return "Which screen? Say a number, like screen 2."
        try:
            r = stage.one("window_ctl", hwnd, int(monitor),
                          lambda: world.move_to_screen(hwnd, int(monitor)))
        except Exception as e:
            log.info("livestate: moving %s failed: %s", name, e)
            return f"I couldn't move {name}."
        return r or f"Moved {name} to screen {int(monitor)}."
    done = world.show(hwnd, _SHOW_CMD[op])
    if op != "minimize":
        world.bring_up(hwnd)
    if done is False:
        from . import control
        return control.unmoved(op, name)
    return {"minimize": "Minimized", "maximize": "Maximized",
            "restore": "Restored"}[op] + f" {name}."


# ---- keys: Claude's spellings into wincontrol's ------------------------------------------

_KEY_MODS = {"ctrl": "ctrl", "control": "ctrl", "ctl": "ctrl", "shift": "shift",
             "alt": "alt", "win": "win", "windows": "win", "cmd": "win", "meta": "win",
             "super": "win"}


def key_spec(keys: str) -> str:
    """"Ctrl + Shift + T", "ctrl shift t", "Escape", "Page Down", "Right Arrow", "F" ->
    wincontrol's "ctrl+shift+t", "esc", "pagedown", "right", "f"."""
    from . import wincontrol
    t = " ".join(str(keys or "").lower().replace("_", " ").split())
    t = re.sub(r"\s*\+\s*", "+", t)
    if "+" not in t:
        words = t.split()
        mods = []
        while len(words) > 1 and words[0] in _KEY_MODS:
            mods.append(words.pop(0))
        t = "+".join(mods + [" ".join(words)]) if mods else t
    parts = [p.strip() for p in t.split("+") if p.strip()]
    if not parts:
        return ""
    *mods, key = parts
    mods = [_KEY_MODS.get(m, m) for m in mods]
    key = re.sub(r"\s+(?:key|button)$", "", key).strip()
    key = wincontrol.KEY_WORDS.get(key, key)
    return "+".join(mods + [key])
