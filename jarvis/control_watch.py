"""Control mode's live map: what is open and what the front page says, kept up to date while the
mode is open, so that it is known already when he speaks.

Windows says itself what changes (WinEvents, and UI Automation's events for the window in front). An event
reads nothing, it only marks what is old now; one worker reads that part again (the windows and tabs through
World, the page through See, by See's own rules for private pages), with a pause after every read that keeps
it under CPU of one core. An event can be missed: the window in front is compared once a second and all
is looked at again after FULL_S.

It is for reading only. Before a press the control is looked up again as it is then (See.refind).

    Watch.lately() -> list[str]     what changed in the last minutes, newest first, for Claude
    Watch.fresh()  -> int           age of the list of windows and tabs in ms; -1 = don't trust it now

All of it is in memory. The log gets counts and times. It is off while a game runs or the PC is locked, and at
once when the mode closes.
"""
from __future__ import annotations

import functools
import logging
import threading
import time
from collections import deque

log = logging.getLogger("jarvis")

POLL_S = 0.25              # how often the worker looks whether something is to be done
CHECK_S = 1.0              # ... whether a game runs or the PC is locked, and the front window
SETTLE_S = 0.15            # so long nothing more changes before a part is read again ...
SETTLE_MAX_S = 1.0         # ... but it isn't put off longer than this
GAP_S = 0.3                # the pause after a read, at the least
GAP_MAX_S = 6.0
CPU = 0.08                 # the share of the time that may go into reading
FULL_S = 5.0               # a look at everything although no event came ...
AWAY_S = 60.0              # ... and when he has touched nothing for so long
FULL_AWAY_S = 30.0
PAGE_S = 5.0               # the same for the page (See takes one for up to PRE_S)
READ_S = 3.0               # the longest the worker waits for one read
STORM = 200                # so many page events in a second: that page is never still
KEEP_S = 300.0
KEEP = 40
LINES = 8
SAME_S = 30.0              # the same thing about the same window once in this time
TICK_S = 0.05              # Windows' clock of his last key goes in steps
SLICE_S = 0.1              # a wait for a read looks this often whether the read should end
RESTLESS = 4               # so many page reads made for nothing (it changed at once): then rarer ...
RESTLESS_MAX_S = 30.0      # ... down to one in this time, until he touches something
NOISY = 150                # so many page events in a second: they are switched off for ...
CALM_S, CALM_MAX_S = 5.0, 60.0       # ... this long, each time twice as long
STUCK_S = 5.0              # a program that doesn't answer for so long: its thread is left behind ...
LEFT = 3                   # ... so often at most
KINDS = ("window", "front", "page", "menu", "focus", "selection", "dialog", "loaded")


class Watch:
    """source: Windows' events (WinEvents below) or made-up ones: open(mark) -> bool, close(),
    front(hwnd), off() -> why not now, title(hwnd) -> (exe, title) or None, idle_s(); if it can say it, also
    since(hwnd) -> when it began to hear that window's page (None: it doesn't), and alive()."""

    def __init__(self, world, source, clock=time.monotonic):
        self.world, self.source, self.clock = world, source, clock
        self.live = False                        # the events come in
        self._stop = threading.Event()
        self._wake = threading.Event()
        self._lock = threading.Lock()
        self._list = self._page = 0.0            # when the oldest mark not read yet came; 0: none
        self._last = self._page_mark = -1e9      # the newest mark, and the newest of the page
        self._second, self._in_second = 0, 0
        self._stormy = False
        self._said: dict[tuple, float] = {}      # (kind, hwnd) -> when, to be put into words
        self._lines: deque = deque(maxlen=KEEP)  # (when, text)
        self._state = None                       # the last list that was compared
        self._key = self._front = None
        self._list_at = self._page_at = self._check_at = self._next = -1e9
        self._restless = 0                       # page reads in a row that a change made useless at once
        self.counts = dict.fromkeys(("events", "lists", "pages", "pictures", "missed", "storms"), 0)
        self.busy_s, self._began = 0.0, clock()

    # ---- for the others ----

    def lately(self) -> list[str]:
        if not self.live:
            return []
        now = self.clock()
        with self._lock:
            got = [(now - at, text) for at, text in self._lines if now - at <= KEEP_S]
        return [f"{_ago(s)}: {text}" for s, text in reversed(got)][:LINES]

    def fresh(self) -> int:
        at = getattr(getattr(self.world, "_state", None), "at", 0.0)
        age = self.clock() - at
        return int(1000 * age) if self.live and at and not self._list and 0 <= age <= FULL_AWAY_S + READ_S else -1

    def still(self, at: float) -> bool:
        """Has nothing in the front page changed since this moment, as far as Windows says? Not if its events
        weren't heard all that time: then silence says nothing."""
        since = self._since()
        return self.live and not self._stormy and self._page_mark < at and since is not None and since <= at

    def _since(self) -> float | None:
        ask = getattr(self.source, "since", None)
        return -1e9 if ask is None else ask(self._front) if self._front else None

    def mark(self, kind: str, hwnd: int = 0) -> None:
        """An event came. Called for each of thousands: it reads nothing and never waits long.
        "off": the PC is being locked, so it ends here and now; the worker looks when it may go on."""
        if kind == "off" and self.live:
            self._check_at = -1e9
            self._close()
            self._wake.set()
        if self._stop.is_set() or kind not in KINDS:
            return
        now, wake = self.clock(), False
        with self._lock:
            self.counts["events"] += 1
            self._last = now
            if kind in ("window", "front", "dialog"):
                wake, self._list = not self._list, self._list or now
            if kind != "window":
                wake, self._page = wake or not self._page, self._page or now
                self._page_mark = now
                if int(now) != self._second:
                    self._second, self._in_second = int(now), 0
                self._in_second += 1
                if self._in_second > STORM and not self._stormy:
                    self._stormy = True
                    self.counts["storms"] += 1
            if kind in ("dialog", "selection", "loaded") and (len(self._said) < KEEP or (kind, hwnd) in self._said):
                self._said[kind, hwnd] = now
        if wake:
            self._wake.set()

    # ---- on and off ----

    def start(self) -> bool:
        """False: Windows gives no events here, and nothing was started."""
        self.world.map = self                    # so that World.stop finds it while it still opens
        try:
            ok = bool(self.source.off() or self._open())
        except Exception as e:
            log.info("control watch: no events (%s)", type(e).__name__)
            ok = False
        if self._stop.is_set():                  # the mode ended meanwhile
            self._close()
            return True
        if not ok:
            self._close()
            self.world.map = None
            return False
        threading.Thread(target=self._loop, daemon=True, name="control-watch").start()
        return True

    def stop(self) -> None:
        if self._stop.is_set():
            return
        self._stop.set()
        self._wake.set()
        self._close()
        c, took = self.counts, max(1e-3, self.clock() - self._began)
        log.info("control watch: %.0f s, %d events, %d lists, %d pages, %d pictures, %d missed, %d storms, "
                 "reading %.1f%% of the time", took, c["events"], c["lists"], c["pages"], c["pictures"], c["missed"],
                 c["storms"], 100 * self.busy_s / took)

    def _open(self) -> bool:
        self.live = bool(self.source.open(self.mark))
        now = self.clock()
        with self._lock:
            self._list = self._page = self._page_mark = now
        self._front = self._key = None
        return self.live

    def _close(self) -> None:
        """Nothing of it is kept, also not the page."""
        self.live = False
        try:
            self.source.close()
        except Exception as e:
            log.info("control watch: the events didn't end (%s)", type(e).__name__)
        self._wipe()

    def _wipe(self) -> None:
        with self._lock:
            self._lines.clear()
            self._said.clear()
        self._state = self._key = self._front = None
        see = getattr(self.world, "looks", None)
        if see is not None:
            see.drop()

    # ---- the worker ----

    def _loop(self) -> None:
        while not self._stop.is_set():
            self._wake.wait(POLL_S)
            self._wake.clear()
            if self._stop.is_set():
                break
            try:
                self.turn()
            except Exception as e:               # the reads at the start of his words go on as ever
                log.info("control watch: a turn failed (%s)", type(e).__name__)
                self._next = self.clock() + GAP_MAX_S
                self._stop.wait(CHECK_S)

    def turn(self) -> None:
        """One go: is it allowed now, what is old, read that."""
        was = self.live
        try:
            self._turn()
        finally:
            if not self.live and (was or self._state is not None):       # it closed meanwhile, on another thread
                self._wipe()

    def _allowed(self) -> bool:
        """No game, not locked, and the events still come. What can't be told counts as no."""
        self._check_at = self.clock()
        try:
            why = self.source.off()
        except Exception as e:
            why = f"not known: {type(e).__name__}"
        if self.live and not why and not getattr(self.source, "alive", lambda: True)():
            log.info("control watch: Windows' events ended by themselves")
            self._close()                        # opened anew at the next turn
        elif self.live and why:
            log.info("control watch: off (%s)", why)
            self._close()
        return not why

    def _await(self, over, limit: float, go_on=lambda: True) -> bool:
        """Wait for a read, but not through the start of a game, the lock screen or the end of the mode."""
        end = time.monotonic() + limit
        while not over.wait(SLICE_S):
            if self.clock() - self._check_at >= CHECK_S:
                self._allowed()
            if self._stop.is_set() or not self.live or time.monotonic() >= end or not go_on():
                return False
        return self.live

    def _turn(self) -> None:
        now = self.clock()
        if now - self._check_at >= CHECK_S:
            allowed = self._allowed()
            if self._stop.is_set():
                return
            if allowed and not self.live:
                self._open()
            if self.live:
                self._look_after(now)
            if self._stop.is_set():              # it closed while this opened the events again
                self._close()
        if not self.live or getattr(self.world, "_acting", 0):
            return
        if self.world._state is not self._state:
            self._compare()
        idle = self.source.idle_s()
        if now - idle > max(self._page_at, self._page_mark) + TICK_S and self._page_at > 0:
            with self._lock:                     # he scrolled or clicked, whether an event came or not
                self._page, self._page_mark = self._page or now, now - idle
                self._last = max(self._last, now - idle)
        if now - idle > self._page_at + TICK_S:
            self._restless = 0
        away = idle > AWAY_S
        with self._lock:
            waiting = [t for t in (self._list, self._page) if t]
            if waiting and now - self._last < SETTLE_S and now - min(waiting) < SETTLE_MAX_S:
                return
        if not self._page:                       # belongs to the read just made, so it doesn't wait for the pause
            self._picture()
        if now < self._next:
            return
        if self._list or now - self._list_at >= (FULL_AWAY_S if away else FULL_S):
            self._read(self._read_list)
        elif self._restless >= RESTLESS and \
                now - self._page_at < min(RESTLESS_MAX_S, 2.0 ** (self._restless - RESTLESS + 1)):
            return                               # a clock or a player's time: read when he speaks, and now and then
        elif self._page or not away and now - self._page_at >= (PAGE_S if self._kept() else CHECK_S):
            self._read(self._read_page)

    def _kept(self) -> bool:
        """Is there a read of the page? One that a look used up is gone."""
        return getattr(getattr(self.world, "looks", None), "_pre", None) is not None

    def _look_after(self, now: float) -> None:
        """Once a second, without any event: is the window in front the one we know?"""
        key = self.world.pc.front_key()
        if key != self._key:
            known, self._key, self._restless = self._key is not None, key, 0
            with self._lock:
                if known and not self._list and self._last < now - 2 * CHECK_S:
                    self.counts["missed"] += 1
                self._list = self._list or now
                self._page, self._page_mark = self._page or now, now
        if self._stormy and int(now) > self._second + 1:
            self._stormy = False                 # it is still again: from now on it counts

    def _read(self, what) -> None:
        t = self.clock()
        try:
            what()
        finally:
            took = self.clock() - t
            self.busy_s += took
            see = getattr(self.world, "looks", None)
            if see is not None and not self.live:        # it closed while this was read
                see.drop()
            self._next = self.clock() + min(GAP_MAX_S, max(GAP_S, took * (1 / CPU - 1)))

    def _read_list(self) -> None:
        with self._lock:                         # what is marked from here on is newer than this read
            self._list = 0.0
        self._list_at = self.clock()
        self.counts["lists"] += 1
        if getattr(self.world, "_reading", False):       # begun before the mark: it may not have the change
            self._await(self.world._ready, READ_S)
        before = self.world._state
        self.world.begin()
        self._await(self.world._ready, READ_S)
        if not self.live:
            return
        if self.world._state is before:          # it failed or hangs
            with self._lock:
                self._list = self._list or self.clock()
            return
        self._compare()

    def _read_page(self) -> None:
        see = getattr(self.world, "looks", None)
        if see is None or self._stormy or self._shut() is not False:
            with self._lock:
                self._page = 0.0
            self._page_at = self.clock()
            return                               # it is read when he speaks, as without the map
        if self._since() is None:                # its events aren't heard (yet), so a read would be worth nothing
            with self._lock:
                self._page = self._page or self.clock()
            return
        self._restless = self._restless + 1 if self._page_mark >= self._page_at else 0
        with self._lock:
            self._page = 0.0
        self._page_at = self.clock()
        self.counts["pages"] += 1
        key, had = self.world.pc.front_key(), getattr(see, "_pre", None)
        if not see.stand(0):                     # a look of his is under way, or a step was just done
            with self._lock:
                self._page = self._page or self.clock()
            return
        snap = see._pre
        if snap is None or snap is had:
            return

        def same() -> bool:                      # another tab or page: it may be a private one
            return not self._list or self.world.pc.front_key() == key
        self._await(snap.over, READ_S, same)
        if self.live and self.world.pc.front_key() != key and see._pre is snap and snap.standing:
            see.drop()                           # ends it too; what was read of it is gone

    def _picture(self) -> None:
        see = getattr(self.world, "looks", None)
        if see is not None and see.wants_picture():
            self.counts["pictures"] += 1
            self._read(see.picture_ahead)

    def _shut(self) -> bool | None:
        """Is the window in front one of the private kinds, by its title alone? None: not known.
        (See looks at the address before anything in the page is touched.)"""
        w = next((w for w in self.world._state.windows if w.front), None)
        return None if w is None else _kinds(w)

    # ---- what changed, in words ----

    def _compare(self) -> None:
        from .control_world import called, is_private, label
        old, new = self._state, self.world._state
        if not new.at:                           # nothing was read yet
            return
        self._state = new
        now, lines = self.clock(), []
        front = next((w for w in new.windows if w.front), None)

        def name(x) -> str:
            if is_private(x):
                return ""                        # nothing at all is said about a private window
            return (getattr(x, "app", "") or f"a page in {called()}") if _kinds(x) else label(x)

        if old is not None:
            was, here = ({x.id: x for x in (*s.windows, *s.tabs)} for s in (old, new))
            by = {g.id: g.by for g in new.closed}
            full = old.tabs_ok and new.tabs_ok
            for i, x in here.items():
                if i not in was and (full or i[0] == "w"):
                    lines.append((name(x), "opened" + " by Jarvis" * (i in new.opened)))
            for i, x in was.items():
                if i not in here and (full or i[0] == "w"):
                    lines.append((name(x), "closed" + " by Jarvis" * (by.get(i) == "jarvis")))
            at, at0 = here.get(new.showing or new.front), old.showing or old.front
            if at is not None and at.id in was:
                if at.id != at0:
                    lines.append((name(at), "came to the front"))
                elif was[at.id].title != at.title:
                    lines.append((name(at), "is what shows in front now"))
        with self._lock:
            told, self._said = self._said, {}
        for kind, hwnd in told:
            if kind == "dialog":
                got = self.source.title(hwnd)    # None: it is gone already
                t = _dialog(*got) if got and not (front is not None and _kinds(front)) else ""
                lines.append((f'the dialog "{t}"' if t else "", "appeared"))
                continue
            w = next((w for w in new.windows if w.hwnd == hwnd), None)
            if w is not None:
                x = next((t for t in new.tabs if t.window == w.id and t.showing), w)
                lines.append(("" if is_private(w) else name(x),
                              "finished loading" if kind == "loaded" else "had its selection or cursor moved"))
        with self._lock:
            for who, what in lines:
                text = f"{who} {what}"
                if who and not any(t == text and now - at < SAME_S for at, t in self._lines):
                    self._lines.append((now, text))
        hwnd = front.hwnd if front is not None and not _kinds(front) else 0
        if hwnd != self._front:                  # the page's own events, never of a private window
            self._front = hwnd
            self.source.front(hwnd)


def _kinds(x) -> bool:
    """A private kind of page or program, by its title and program."""
    from . import control_see
    from .control_world import browser, is_private
    return is_private(x) or bool(control_see.window_kinds(getattr(x, "exe", browser()), x.title or ""))


def _dialog(exe: str, title: str) -> str:
    from . import control_see
    from .control_world import hidden, short
    return "" if not title or control_see.window_kinds(exe, title) else short(hidden(title), 60)


def _ago(s: float) -> str:
    return f"{max(1, round(s))} s ago" if s < 60 else f"{round(s / 60)} min ago"


# ---- Windows' side -----------------------------------------------------------------------------

# Without 0x800B (something moved): the mouse pointer alone sends it hundreds of times a second. A window he
# moved ends with 0x000B; one that a program moved is seen at the next full look.
RANGES = ((0x0003, 0x0007), (0x000B, 0x000B), (0x0010, 0x0011), (0x0016, 0x0017), (0x0105, 0x0105),
          (0x0020, 0x0020), (0x8000, 0x8009), (0x800C, 0x800C), (0x800E, 0x800E), (0x8015, 0x8018))
_FRONT, _DIALOG, _DESKTOP, _LOADED, _FOCUS = 0x0003, 0x0010, 0x0020, 0x0105, 0x8005
_MENUS = (0x0004, 0x0005, 0x0006, 0x0007)
_WINDOWS = (0x000B, 0x0016, 0x0017, 0x8000, 0x8001, 0x8002, 0x8003, 0x800C, 0x8017, 0x8018)
_SELECTED = (0x8006, 0x8007, 0x8008, 0x8009)


def meaning(event: int, obj: int, top: bool, in_front: bool) -> str:
    """What an event of Windows marks; "" for nothing. obj: 0 = the window itself. top: it is a window of its
    own, not a part of one. in_front: it is in the window in front."""
    if event == _FRONT:
        return "front"
    if event == _DIALOG:
        return "dialog"
    if event in _MENUS:
        return "menu"
    if obj == 0 and top and event in _WINDOWS:
        return "window"
    if not in_front:
        return ""
    return "loaded" if event == _LOADED else "selection" if event in _SELECTED else \
        "focus" if event == _FOCUS else "page"


# UI Automation, for the window in front only: event ids and the properties that are watched.
_UIA = {20003: "menu", 20006: "loaded", 20007: "menu", 20012: "selection", 20013: "selection",
        20014: "selection", 20015: "page"}
_UIA_PROPS = (30005, 30010, 30045, 30086)        # name, enabled, value, tick
_BELOW = 7                                       # the element and all that is in it


@functools.lru_cache(maxsize=None)
def _user():
    """user32 and the type of GetLastInputInfo's answer. Our own handle: its types are nobody else's."""
    import ctypes
    from ctypes import wintypes

    class Info(ctypes.Structure):
        _fields_ = [("cbSize", wintypes.UINT), ("dwTime", wintypes.DWORD)]
    u = ctypes.WinDLL("user32", use_last_error=True)
    u.Info = Info
    u.GetLastInputInfo.argtypes = [ctypes.POINTER(Info)]
    u.GetAncestor.argtypes, u.GetAncestor.restype = [wintypes.HWND, wintypes.UINT], wintypes.HWND
    u.GetForegroundWindow.argtypes, u.GetForegroundWindow.restype = [], wintypes.HWND
    u.PostThreadMessageW.argtypes = [wintypes.DWORD, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM]
    u.GetMessageW.argtypes = [ctypes.POINTER(wintypes.MSG), wintypes.HWND, wintypes.UINT, wintypes.UINT]
    u.PeekMessageW.argtypes = [*u.GetMessageW.argtypes, wintypes.UINT]
    u.DispatchMessageW.argtypes = [ctypes.POINTER(wintypes.MSG)]
    u.DispatchMessageW.restype = ctypes.c_ssize_t
    u.UnhookWinEvent.argtypes = [wintypes.HANDLE]
    u.OpenInputDesktop.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
    u.OpenInputDesktop.restype = wintypes.HANDLE
    u.CloseDesktop.argtypes = u.IsWindow.argtypes = [wintypes.HANDLE]
    return u


@functools.lru_cache(maxsize=None)
def _kernel():
    import ctypes
    from ctypes import wintypes
    k = ctypes.WinDLL("kernel32", use_last_error=True)
    k.GetTickCount.argtypes, k.GetTickCount.restype = [], wintypes.DWORD
    k.GetCurrentThreadId.argtypes, k.GetCurrentThreadId.restype = [], wintypes.DWORD
    return k


class WinEvents:
    """The real events. Reads no text but a dialog's title; needs Windows."""

    def __init__(self):
        self._mark = None
        self._id = self._hwnd = 0                # the thread with the hooks while it lives; the window in front
        self._gate = threading.Lock()            # _id is a living thread's: Windows gives the numbers out again
        self._new, self._end, self._quit = threading.Event(), threading.Event(), threading.Event()
        self._on = (0, 0.0)                      # the window whose page is heard, and since when
        self._busy = 0.0                         # since when a program is asked for its events
        self._left = self._ended = 0             # threads left behind, and threads that took their handlers away

    # ---- the PC as it is ----

    def off(self) -> str:
        from . import games
        if games.is_playing():
            return "game"
        return "locked" if self._locked() else ""

    def _locked(self) -> bool:
        import ctypes
        from ctypes import wintypes
        u = _user()
        desk = u.OpenInputDesktop(0, False, 1)
        if not desk:
            return True                          # the sign-in screen, or Windows' own question
        u.CloseDesktop(desk)
        try:                                     # WTSSessionInfoEx: 0 = locked, also behind the clock picture
            w = ctypes.WinDLL("wtsapi32")
            w.WTSQuerySessionInformationW.argtypes = [wintypes.HANDLE, wintypes.DWORD, ctypes.c_int,
                                                      ctypes.POINTER(ctypes.c_void_p), ctypes.POINTER(wintypes.DWORD)]
            w.WTSFreeMemory.argtypes, w.WTSFreeMemory.restype = [ctypes.c_void_p], None
            p, n = ctypes.c_void_p(), wintypes.DWORD()
            if not w.WTSQuerySessionInformationW(None, 0xFFFFFFFF, 25, ctypes.byref(p), ctypes.byref(n)):
                return False
            try:
                return n.value >= 20 and ctypes.c_long.from_address(p.value + 16).value == 0
            finally:
                w.WTSFreeMemory(p)
        except Exception as e:
            log.debug("control watch: is it locked? (%s)", type(e).__name__)
            return False

    def idle_s(self) -> float:
        import ctypes
        u = _user()
        i = u.Info(ctypes.sizeof(u.Info), 0)
        if not u.GetLastInputInfo(ctypes.byref(i)):
            return 0.0
        return ((_kernel().GetTickCount() - i.dwTime) & 0xFFFFFFFF) / 1000

    def title(self, hwnd: int) -> tuple[str, str] | None:
        from . import control
        try:
            if not _user().IsWindow(hwnd):
                return None
            return (control._exe(hwnd) or "").lower(), control._title(hwnd) or ""
        except Exception:
            return None

    # ---- the events ----

    @staticmethod
    def _in_front(root) -> bool:
        return root == _user().GetForegroundWindow()

    def open(self, mark) -> bool:
        self.close()
        self._mark, self._end, up, ok = mark, threading.Event(), threading.Event(), []
        threading.Thread(target=self._hooks, args=(self._end, up, ok), daemon=True,
                         name="control-watch-events").start()
        up.wait(3.0)
        if not ok:
            self.close()
            return False
        self._listen()
        return True

    def close(self) -> None:
        self._mark = None                        # from here on nothing is marked
        self._hwnd, self._on = 0, (0, 0.0)
        with self._gate:
            self._end.set()
            if self._id:
                _user().PostThreadMessageW(self._id, 0x0012, 0, 0)           # WM_QUIT
            self._id = 0
        self._quit.set()
        self._new.set()

    def alive(self) -> bool:
        return bool(self._id)

    def front(self, hwnd: int) -> None:
        self._hwnd = int(hwnd or 0)
        if self._busy and time.monotonic() - self._busy > STUCK_S and self._left < LEFT:
            self._left += 1                      # the last window's program hangs: its thread ends when it can
            log.info("control watch: a program didn't answer, its thread is left behind (%d)", self._left)
            self._listen()
        self._new.set()

    def since(self, hwnd: int) -> float | None:
        on, at = self._on
        return at if hwnd and on == hwnd else None

    def _listen(self) -> None:
        """A new thread for the page's events; the one before is told to end."""
        self._quit.set()
        self._new.set()
        self._quit, self._new, self._busy, self._on = threading.Event(), threading.Event(), 0.0, (0, 0.0)
        threading.Thread(target=self._pages, args=(self._quit, self._new), daemon=True,
                         name="control-watch-page").start()

    def _hooks(self, end, up, ok) -> None:
        import ctypes
        from ctypes import wintypes
        hooks, me, u = [], 0, None
        try:
            u = _user()
            proc = ctypes.WINFUNCTYPE(None, wintypes.HANDLE, wintypes.DWORD, wintypes.HWND, wintypes.LONG,
                                      wintypes.LONG, wintypes.DWORD, wintypes.DWORD)
            u.SetWinEventHook.argtypes = [wintypes.DWORD, wintypes.DWORD, wintypes.HMODULE, proc, wintypes.DWORD,
                                          wintypes.DWORD, wintypes.DWORD]
            u.SetWinEventHook.restype = wintypes.HANDLE
            msg = wintypes.MSG()
            u.PeekMessageW(ctypes.byref(msg), None, 0, 0, 0)     # the thread has its queue now

            def came(_hook, event, hwnd, obj, _child, _thread, _at):
                mark = self._mark
                if mark is None or end.is_set() or not hwnd and event != _DESKTOP:
                    return
                try:
                    if event == _DESKTOP:                # the sign-in screen, or Windows' own question
                        mark("off")
                        return
                    root = u.GetAncestor(hwnd, 2)                # GA_ROOT; None: it is gone already
                    kind = meaning(event, obj, root in (None, hwnd), self._in_front(root))
                    if kind:
                        mark(kind, int(hwnd if kind == "dialog" else root or hwnd))
                except Exception:
                    pass                         # an error must not go back into Windows
            keep = proc(came)
            hooks = [h for lo, hi in RANGES if (h := u.SetWinEventHook(lo, hi, None, keep, 0, 0, 2))]
            if len(hooks) == len(RANGES):        # 2: not of this program's own windows
                with self._gate:
                    if not end.is_set():
                        self._id = me = int(_kernel().GetCurrentThreadId())
                        ok.append(True)
            up.set()
            while ok and not end.is_set() and u.GetMessageW(ctypes.byref(msg), None, 0, 0) > 0:
                u.DispatchMessageW(ctypes.byref(msg))
        except Exception as e:
            log.info("control watch: Windows' events (%s)", type(e).__name__)
        finally:
            with self._gate:
                if me and self._id == me:
                    self._id = 0
            for h in hooks:
                u.UnhookWinEvent(h)
            up.set()

    def _pages(self, end, new) -> None:
        """Its own many-threaded thread, as Microsoft asks: handlers are added and taken away here only, never in
        a handler. Python's comtypes makes the thread that first imports it a one-threaded one, where no event
        would ever arrive: so another thread imports it."""
        noisy, count = threading.Event(), [0, 0]
        try:
            import ctypes
            import sys
            if "comtypes" not in sys.modules:
                first = threading.Thread(target=__import__, args=("comtypes.client",), daemon=True)
                first.start()
                first.join(20)
            import comtypes.client

            from .control_see import _Uia
            uia = _Uia()
            uia.make()
            kind, more = ctypes.c_int(-1), ctypes.c_int()
            ctypes.WinDLL("ole32").CoGetApartmentType(ctypes.byref(kind), ctypes.byref(more))
            if kind.value != 1:
                raise RuntimeError("this thread can't get events")
            core = comtypes.client.GetModule("UIAutomationCore.dll")

            def tell(kind: str) -> None:
                mark = self._mark
                if mark is None or not kind or end.is_set():
                    return
                now = int(time.monotonic())
                if now != count[0]:
                    count[:] = now, 0
                count[1] += 1
                if count[1] > NOISY:
                    self._on = (0, 0.0)
                    noisy.set()
                    new.set()
                mark(kind, self._hwnd)

            class Handler(comtypes.COMObject):
                _com_interfaces_ = [core.IUIAutomationEventHandler, core.IUIAutomationStructureChangedEventHandler,
                                    core.IUIAutomationPropertyChangedEventHandler]

                def HandleAutomationEvent(self, sender, event):
                    tell(_UIA.get(event, ""))

                def HandleStructureChangedEvent(self, sender, change, rid):
                    tell("page")

                def HandlePropertyChangedEvent(self, sender, prop, value):
                    tell("page")
            handler = Handler()
            props = (ctypes.c_int * len(_UIA_PROPS))(*_UIA_PROPS)
        except Exception as e:                   # WinEvents alone then, and no page is read ahead
            log.info("control watch: no page events (%s)", type(e).__name__)
            return

        def add(hwnd: int) -> None:
            el = uia.iu.ElementFromHandle(hwnd)
            for event in _UIA:
                uia.iu.AddAutomationEventHandler(event, el, _BELOW, None, handler)
            uia.iu.AddStructureChangedEventHandler(el, _BELOW, None, handler)
            uia.iu.AddPropertyChangedEventHandlerNativeArray(el, _BELOW, None, handler, props, len(props))
        self._keep(end, new, noisy, add, uia.iu.RemoveAllEventHandlers)

    def _keep(self, end, new, noisy, add, remove) -> None:
        """The page's events of the window in front, and of no other, until end. A window that fails is tried
        again; one with too many events is left alone for a while."""
        on = want = tries = 0
        ended = self._ended
        again, pause, since = 0.0, CALM_S, 0.0
        while not end.is_set():
            new.wait(1.0)
            new.clear()
            hwnd, now = 0 if end.is_set() else self._hwnd, time.monotonic()
            if hwnd != want:
                want, tries, again, pause = hwnd, 0, 0.0, CALM_S
                noisy.clear()
            elif noisy.is_set():
                noisy.clear()
                again, pause = now + pause, min(CALM_MAX_S, 2 * pause)
                log.debug("control watch: too many page events")
            elif on and now - since > CALM_MAX_S:
                pause = CALM_S
            hwnd = hwnd if now >= again and tries < LEFT else 0
            lost, ended = ended != self._ended, self._ended      # an older thread's "remove all" may mean ours too
            if hwnd == on and not (on and lost):
                continue
            self._mine(end, busy=now)
            try:
                if on:
                    self._mine(end, on=(0, 0.0))
                    remove()
                    on = 0
                if hwnd:
                    add(hwnd)
                    on, since = hwnd, time.monotonic()
                    if hwnd == self._hwnd and not noisy.is_set():
                        self._mine(end, on=(hwnd, since))
            except Exception as e:
                tries, on = tries + 1, 0
                log.info("control watch: no events of this window (%s)", type(e).__name__)
                self._quietly(remove)            # those that were added before it failed
            self._mine(end, busy=0.0)
        self._quietly(remove)
        self._ended += 1

    def _mine(self, end, busy: float | None = None, on: tuple | None = None) -> None:
        if not end.is_set():                     # a thread that was left behind has no say any more
            self._busy = self._busy if busy is None else busy
            self._on = self._on if on is None else on

    @staticmethod
    def _quietly(remove) -> None:
        try:
            remove()
        except Exception as e:
            log.debug("control watch: the page's events didn't end (%s)", type(e).__name__)
