"""Play something on the Spotify desktop app without the Web API.

Spotify stopped issuing new developer apps in late 2025, so instead this opens
Spotify's own search and presses the top result's Play button through Windows
UI Automation. The mouse doesn't move and focus isn't needed.
"""
from __future__ import annotations

import logging
import os
import re
import subprocess
import threading
import time
import urllib.parse
from dataclasses import dataclass, field

import psutil

from . import timing
from .names import name_words
from .sites import plain

log = logging.getLogger("jarvis")


def _spotify_window():
    import uiautomation as auto
    pids = {p.pid for p in psutil.process_iter(["name"])
            if (p.info["name"] or "").lower() == "spotify.exe"}
    if not pids:
        return None
    for w in auto.GetRootControl().GetChildren():
        if w.ProcessId in pids and w.ControlTypeName == "WindowControl" and w.Name:
            return w
    return None


def _words(text: str) -> set[str]:
    return {w for w in re.split(r"[^a-z0-9]+", plain(text)) if len(w) > 1}


def _top_result(win, query: str):
    """(play button, row description) for the first search result, if it matches."""
    import uiautomation as auto
    grid = None
    for ctrl, _ in auto.WalkControl(win, maxDepth=40):
        if ctrl.ControlTypeName == "DataGridControl" and ctrl.Name == "Search results":
            grid = ctrl
            break
    if grid is None:
        return _search_play(win, query)      # the "All" page: no results grid
    row = grid.GetFirstChildControl()
    while row is not None and row.ControlTypeName != "DataItemControl":
        row = row.GetFirstChildControl()
    if row is None:
        return None, ""
    button, desc, title, artist = _result_row(row)
    q = _words(query) - {"by", "song", "the", "on", "spotify", "play"}
    fit = q & _words(desc + " " + (row.Name or ""))
    if q and not fit:
        return None, desc          # still showing the previous search
    from .playlists import _VERSION, _plain_title, key, other_version
    if not _VERSION.search(plain(query)) and other_version(query, title):
        # A live / karaoke / sped up one on top: the plain song just under it, if it is there
        # and fits his words as well. By the same artist: "Roses" by somebody else is another
        # song. Only a karaoke, cover or tribute is always by somebody else.
        anyone = re.search(r"\b(?:karaoke|cover|tribute)\b", plain(title))
        for _ in range(4):
            row = row.GetNextSiblingControl()
            if row is None:
                break
            b, d, t, a = _result_row(row)
            if b is not None and not other_version(query, t) and \
                    key(_plain_title(t)) == key(_plain_title(title)) and \
                    (anyone or a and key(a) == key(artist)) and \
                    len(q & _words(d + " " + (row.Name or ""))) >= len(fit):
                log.info("spotify: %r is another version; taking %r", desc, d)
                return b, d
    return button, desc


def _result_row(row):
    """(play button, its texts in one line, the title, the first artist) of a search
    result's row."""
    import uiautomation as auto
    texts, button = [], None
    for ctrl, _ in auto.WalkControl(row, maxDepth=8):
        if ctrl.ControlTypeName in ("TextControl", "HyperlinkControl") and ctrl.Name:
            texts.append(ctrl.Name)
        if button is None and ctrl.ControlTypeName == "ButtonControl" and \
                (ctrl.Name or "").startswith("Play"):
            button = ctrl
    texts = list(dict.fromkeys(t.strip() for t in texts if t.strip(" •,")))
    artist = next((t for t in texts[1:] if t.lower() not in ("e", "explicit", "music video")), "")
    return button, " ".join(texts), texts[0] if texts else "", artist


# Parts of the window that are never the search's results.
_NOT_RESULTS = ("Now playing bar", "Player controls", "Your Library")
_QUERY_FILLER = {"by", "song", "the", "on", "spotify", "play", "artist"}


def _walk(ctrl, depth: int = 0, max_depth: int = 40):
    """(control, depth, names of its named ancestors) in document order, skipping the
    player bar and the library."""
    stack: list[str] = []

    def go(c, d, names):
        for ch in c.GetChildren():
            name = ch.Name or ""
            if name in _NOT_RESULTS:
                continue
            yield ch, d + 1, names
            if d + 1 < max_depth:
                yield from go(ch, d + 1, names + ([name] if name else []))
    yield from go(ctrl, depth, stack)


def _search_play(win, query: str):
    """(Play button, what it plays) for the first search result the query names, on any
    search layout (2026-11-18 03:47: Spotify's default "All" search page has a top
    result card and a short song list, no "Search results" grid, so nothing played). A
    button called just "Play" takes its name from the nearest named part around it.
    Only on the search page for this query; (None, "") otherwise."""
    q = _words(query) - _QUERY_FILLER
    on_search = False
    for ctrl, _, names in _walk(win):
        kind, name = ctrl.ControlTypeName, (ctrl.Name or "").strip()
        if kind == "DocumentControl" and name.lower().startswith("search for"):
            on_search = bool(q & _words(name)) if q else plain(query) in plain(name)
            if not on_search:
                return None, ""                  # still the previous search
        if not on_search or kind != "ButtonControl" or not name.startswith("Play"):
            continue
        label = name[4:].strip()
        if not label:
            label = next((n for n in reversed(names) if not n.startswith("Play")), "")
        if label and (not q or q & _words(label)):
            return ctrl, label
    return None, ""


def _bring_to_front(win) -> None:
    """Spotify (Chromium) throttles itself in the background and then ignores
    or delays spotify: links, so it has to be the active window."""
    from .winfocus import bring_to_front
    bring_to_front(win.NativeWindowHandle)


def _front_for_link(win, sleep) -> None:
    """In front, and a moment for it to notice; no wait when it was in front already."""
    import ctypes
    hwnd = getattr(win, "NativeWindowHandle", None)
    there = bool(hwnd) and ctypes.windll.user32.GetForegroundWindow() == hwnd
    _bring_to_front(win)
    if not there:
        sleep(0.3)


def state() -> str:
    """One line for the AI model: is Spotify closed, paused, or playing what. Spotify's
    window title is "Spotify Premium" (or Free) when nothing plays, "Song - Artist" when
    something does."""
    w = _spotify_window()
    if w is None:
        return "Spotify is closed."
    title = (w.Name or "").strip()
    if not title or title.lower().startswith("spotify"):
        return "Spotify is open, paused."
    return f"Spotify is playing: {title}."


# ---- Ready after a start (design note) ------------------------------------------
# "Spotify always is very laggy when it opens the first time if the app is closed. Make
# something for that so that it automatically detects when the screen is on, and then it
# searches and plays the audio ... locally with very limited graphics card usage and zero
# cost." 2026-11-20 11:38: "Open Spotify and play Sexy Magic" started Spotify and sent the
# search link ~1.3 s after its window showed; Spotify, still loading, dropped it, no search
# page came, and after 18 s the eyes started. Now Spotify is started, then watched through
# UI Automation (read-only: no screenshots, clicks, keys or focus; no GPU, no cost) until
# its own UI is drawn. Only then the search link goes, and again when no search page
# shows. What "drawn" looks like, read live 2026-11-21 (read-only, a running Spotify):
# the page is a DocumentControl named like the page ("Listen to X | Spotify", "Spotify -
# Home"); the top bar has "Go back" / "Home" buttons and the search box, a ComboBox "What
# do you want to play?"; the player bar is a GroupControl "Now playing bar" holding
# "Player controls" with "Play" / "Pause". Until the page draws, the window holds only the
# CEF frame's ~140 unnamed controls (refresh_vocab, 2026-11-18). Left alone it drew in
# 4-9 s; taking the focus from it while it starts left it empty for 30 s+, so nothing is
# brought up here until it's drawn (a minimized window is restored: it draws nothing).

READY_TIMEOUT = 25.0      # s for a starting Spotify to draw its UI (left alone: 4-9 s)
READY_EXTEND = 8.0        # once more when its window is up but not drawn at the end
READY_POLL = 0.25         # s between looks (one look: ~145 controls, ~115 ms, CPU only)
REFIND_EVERY = 4          # looks between fresh window lookups (~50 ms each) while waiting
READY_SETTLE = 1.5        # a partly drawn UI (page + one more part) counts once steady
WARM_AFTER = 60.0         # Spotify running this long: drawn (no look; warm plays as before)
SEARCH_WAIT = 15.0        # s for the search's result on a running Spotify (as before)
SEARCH_WAIT_COLD = 25.0   # right after a start
SEARCH_WAIT_UNREADY = 10.0  # when it never looked drawn: try the link, but not for long
SEARCH_POLL = 0.25
RESEND_AFTER = 3.0        # no search page this long after the link: send it again
RESEND_MAX = 2
RESUME_EXTRA_COLD = 6.0   # resume: more time for the player's Play right after a start
PREWARM = False           # [spotify] prewarm: start it minimized when Jarvis starts
PREWARM_DELAY = 20.0      # s after Jarvis's start (sign-in is busy enough)

_SEARCH_BOX = re.compile(r"(?i)^(?:what do you want to (?:play|listen to)|search)\b")
_NAV = ("Home", "Go back", "Go forward")
_PLAYER_GROUPS = ("Player controls", "Now playing bar")


def configure(cfg: dict | None) -> None:
    """[spotify] in config.toml (defaults in jarvis.config): ready_timeout,
    search_wait_cold, prewarm, prewarm_delay_s. Applied by startup()."""
    global READY_TIMEOUT, SEARCH_WAIT_COLD, PREWARM, PREWARM_DELAY, UNBLANK_ON
    s = (cfg or {}).get("spotify") or {}
    try:
        UNBLANK_ON = bool(s.get("unblank", True))
        READY_TIMEOUT = float(s.get("ready_timeout", READY_TIMEOUT))
        SEARCH_WAIT_COLD = float(s.get("search_wait_cold", SEARCH_WAIT_COLD))
        PREWARM = bool(s.get("prewarm", PREWARM))
        PREWARM_DELAY = float(s.get("prewarm_delay_s", PREWARM_DELAY))
    except (TypeError, ValueError):
        log.warning("spotify: bad [spotify] settings %r; kept the defaults", s)


class Stopped(Exception):
    """The command was stopped ("terminate", a second "Hey Jarvis") while Spotify was
    being waited for: nothing more is done."""


_stop = None              # the running command's stop event (bind_stop)


def bind_stop(stop) -> None:
    """The stop of the command about to run (Tools.cancel): every wait here ends at once
    when it's set (2026-11-20 11:38: a second "Hey Jarvis" waited for the search to give
    up). None: nothing to watch."""
    global _stop
    _stop = stop


def _stopped(stop=None) -> bool:
    s = stop if stop is not None else _stop
    if s is None:
        return False
    try:
        return bool(s.is_set()) if hasattr(s, "is_set") else bool(s())
    except Exception:
        return False


def _check_stop(stop=None) -> None:
    if _stopped(stop):
        raise Stopped("stopped")


def _say(status: str, text: str | None = None) -> None:
    """A line in the box while an action runs (jarvis.progress; nothing elsewhere)."""
    try:
        from . import progress
        progress.say(status, text)
    except Exception:
        log.debug("spotify: couldn't show progress", exc_info=True)


def _minimized(win) -> bool:
    try:
        import ctypes
        return bool(ctypes.windll.user32.IsIconic(int(win.NativeWindowHandle or 0)))
    except Exception:
        return False


def ui_signals(win, max_depth: int = 32) -> dict:
    """What of Spotify's own UI is drawn, read-only (GetChildren only): "page" (the
    page's title, "" while it loads), "search" (the search box), "nav" (Home / Go back),
    "player" (the player bar's Play / Pause), "count" (controls looked at). Leaves out
    the big lists (track grids, the library) and stops once everything is found, so a
    look reads the frame, the top bar, the sidebar and the player bar (~150-300 controls),
    never the page's songs."""
    sig = {"page": "", "search": False, "nav": False, "player": False, "count": 0}
    seen_doc = False
    stack = [(k, 1, False) for k in reversed(_kids(win))]
    while stack:
        c, d, in_player = stack.pop()
        sig["count"] += 1
        try:
            kind, name = c.ControlTypeName, (c.Name or "").strip()
        except Exception:
            continue
        if kind == "DocumentControl" and name and not seen_doc:
            seen_doc = True
            t = page_title(name)
            sig["page"] = "" if t.lower() == "spotify" else t
        elif kind in ("ComboBoxControl", "EditControl") and _SEARCH_BOX.match(name):
            sig["search"] = True
        elif kind == "ButtonControl":
            if name in _NAV:
                sig["nav"] = True
            elif in_player and name in ("Play", "Pause"):
                sig["player"] = True
        if sig["page"] and sig["search"] and sig["nav"] and sig["player"]:
            break
        if d >= max_depth or kind == "DataGridControl" or name == "Your Library":
            continue
        inside = in_player or (kind == "GroupControl" and name in _PLAYER_GROUPS)
        stack.extend((k, d + 1, inside) for k in reversed(_kids(c)))
    return sig


def is_ready(sig: dict) -> bool:
    """Drawn for sure: a page, the search box and the player bar."""
    return bool(sig.get("page")) and bool(sig.get("search")) and bool(sig.get("player"))


def _partly(sig: dict):
    """(search, nav, player) when a page and at least one of them are drawn, else None:
    counts as drawn once it stayed the same READY_SETTLE s (a part renamed by an update
    must not leave Jarvis waiting for it)."""
    if not sig.get("page"):
        return None
    key = (bool(sig.get("search")), bool(sig.get("nav")), bool(sig.get("player")))
    return key if any(key) else None


def _sig_text(sig: dict) -> str:
    parts = [k for k in ("search", "nav", "player") if sig.get(k)]
    page = sig.get("page") or ""
    return (f"page {page[:40]!r}" if page else "no page") + \
        (", " + ", ".join(parts) if parts else "") + f", {sig.get('count', 0)} controls"


@dataclass
class Ready:
    """What ensure_ready / wait_ready found: the window (None: none came up), whether its
    UI is drawn, whether Spotify was (re)started or still starting (cold), how long it
    took, the last look's signals."""
    win: object
    ready: bool
    cold: bool = False
    waited: float = 0.0
    signals: dict = field(default_factory=dict)


def _find_window():
    try:
        return _spotify_window()
    except Exception:
        log.debug("spotify: couldn't list windows", exc_info=True)
        return None


def wait_ready(timeout: float | None = None, *, stop=None, sleep=time.sleep,
               clock=time.monotonic) -> Ready:
    """Look every READY_POLL s until Spotify's window is up and its UI drawn
    (is_ready, or a page plus one part steady for READY_SETTLE s). At the end, a window
    that is up but not drawn gets READY_EXTEND s more once. Read-only: never brings
    anything up. Raises Stopped when the command is stopped."""
    timeout = READY_TIMEOUT if timeout is None else timeout
    start = clock()
    end = start + timeout
    extended = False
    win, sig = None, {}
    steady, since = None, 0.0
    looks = 0
    blank_since, nudges = None, 0       # window up, no page: blank (2026-11-24)
    while True:
        _check_stop(stop)
        # The window found is looked at again; a fresh lookup only every REFIND_EVERY
        # looks, or when the last look read nothing (it closed, or was replaced).
        w = win if (win is not None and looks % REFIND_EVERY and sig.get("count")) \
            else _find_window()
        looks += 1
        if w is not None:
            win = w
            try:
                sig = ui_signals(w)
            except Exception:
                log.debug("spotify: couldn't read its UI", exc_info=True)
                sig = {}
            if is_ready(sig):
                if nudges:
                    log.info("spotify: drawn after %d nudge(s)", nudges)
                return Ready(win, True, True, clock() - start, sig)
            if UNBLANK_ON and sig.get("count") and not sig.get("page"):
                # Its window is up but nothing drawn: blank until it moves (owner
                # 2026-11-24). Nudge it, stronger each time, until a page shows.
                now = clock()
                if blank_since is None:
                    blank_since = now
                elif nudges < len(NUDGE_AT) and now - blank_since >= NUDGE_AT[nudges]:
                    did = nudge(w, nudges)
                    nudges += 1
                    log.info("spotify: window up but blank for %.1f s (%s); nudge %d: %s",
                             now - blank_since, _sig_text(sig), nudges, did)
            elif sig.get("page"):
                blank_since = None
            key = _partly(sig)
            if key is None:
                steady = None
            elif key != steady:
                steady, since = key, clock()
            elif clock() - since >= READY_SETTLE:
                log.info("spotify: partly drawn but steady (%s); going on", _sig_text(sig))
                return Ready(win, True, True, clock() - start, sig)
        if clock() >= end:
            if not extended and win is not None:
                extended = True
                end = clock() + READY_EXTEND
                log.info("spotify: still drawing after %.0f s (%s); %.0f s more",
                         clock() - start, _sig_text(sig), READY_EXTEND)
                continue
            log.warning("spotify: not drawn after %.0f s (%s)", clock() - start,
                        _sig_text(sig) if win is not None else "no window")
            return Ready(win, False, True, clock() - start, sig)
        sleep(READY_POLL)


def _launch() -> None:
    timing.effect()
    os.startfile("spotify:")


def _age() -> float | None:
    """Seconds since Spotify started (its oldest process), None when it isn't running."""
    try:
        times = [p.info["create_time"] for p in psutil.process_iter(["name", "create_time"])
                 if (p.info["name"] or "").lower() == "spotify.exe" and p.info["create_time"]]
    except Exception:
        return None
    return max(0.0, time.time() - min(times)) if times else None


def ensure_ready(*, stop=None, launch=None, sleep=time.sleep, clock=time.monotonic,
                 timeout: float | None = None) -> Ready:
    """Spotify's window with its UI drawn. Running for WARM_AFTER s: at once, no look
    (warm plays stay as fast as before). Running for less: one look (~115 ms), and if
    it isn't drawn yet (he opened it a moment ago), waited for, the box saying "Waiting
    for Spotify". Not running (or no window, e.g. in the tray): started (`launch`, else
    the spotify: link) and waited for, "Starting Spotify". Ready.cold tells the callers
    to allow more time for what follows."""
    t0 = clock()
    _check_stop(stop)
    win = _find_window()
    if win is not None:
        age = _age()
        if age is not None and age >= WARM_AFTER:
            return Ready(win, True, False, 0.0, {})
        try:
            sig = ui_signals(win)
        except Exception:
            log.debug("spotify: couldn't read its UI", exc_info=True)
            sig = {}
        if is_ready(sig):
            return Ready(win, True, False, 0.0, sig)
        if _minimized(win):
            # A running Spotify reads fine minimized (2026-11-21), but one that never
            # drew (started minimized) may wait to be shown before it draws.
            _bring_to_front(win)
        log.info("spotify: open but not drawn yet (%s); waiting for it", _sig_text(sig))
        _say("Waiting for Spotify")
    else:
        log.info("spotify: not running (or no window); starting it")
        _say("Starting Spotify")
        (launch or _launch)()
    r = wait_ready(timeout, stop=stop, sleep=sleep, clock=clock)
    r.waited = clock() - t0
    if r.ready:
        log.info("spotify: ready %.1f s after the start (%s)", r.waited, _sig_text(r.signals))
    if r.win is not None:
        # Started now, or a moment ago and not drawn yet: blank until it moves.
        _unblank_after_start(r.win)
    return r


# ---- the blank window after a cold start (design note) ----------------------------
# "When I open the app, it stays blank. If you open the app from Jarvis, it stays blank,
# but as soon as you move it a little bit on the screen or click anywhere on the screen,
# somehow the things appear." Spotify (Chromium) draws its UI tree (UI Automation says
# ready) but not its pixels until the window moves or changes. So after every start from
# scratch: move it 1 px and back (invisible), then look at it (a free screen read) and, if
# it's still one flat colour, harder nudges: a forced redraw, then a quick restore /
# maximize for a maximized window. Never a click (a click could start a song).

UNBLANK_SETTLE = 0.4      # s after "ready" before the first nudge (paint catches up)
UNBLANK_CHECK = 0.6       # s after a nudge before looking again
BLANK_STD = 4.0           # a window whose pixels vary less than this is blank
BLANK_RANGE = 30          # ... and whose darkest / lightest differ less than this


class _Win32:
    """The few Windows calls the nudge uses (tests pass a fake)."""

    def __init__(self):
        import ctypes
        from ctypes import wintypes
        self.ct, self.wt = ctypes, wintypes
        self.u = ctypes.windll.user32

    def rect(self, hwnd: int) -> tuple[int, int, int, int]:
        r = self.wt.RECT()
        self.u.GetWindowRect(hwnd, self.ct.byref(r))
        return r.left, r.top, r.right, r.bottom

    def visible_rect(self, hwnd: int) -> tuple[int, int, int, int]:
        from . import eyes
        eyes._per_monitor_dpi()
        return eyes.window_rect(hwnd)

    def zoomed(self, hwnd: int) -> bool:
        return bool(self.u.IsZoomed(hwnd))

    def iconic(self, hwnd: int) -> bool:
        return bool(self.u.IsIconic(hwnd))

    def move(self, hwnd: int, x: int, y: int) -> None:
        # SWP_NOSIZE | SWP_NOZORDER | SWP_NOACTIVATE
        self.u.SetWindowPos(hwnd, None, int(x), int(y), 0, 0, 0x0001 | 0x0004 | 0x0010)

    def redraw(self, hwnd: int) -> None:
        # SWP_FRAMECHANGED | NOSIZE | NOMOVE | NOZORDER | NOACTIVATE, then RedrawWindow
        # RDW_INVALIDATE | RDW_ERASE | RDW_FRAME | RDW_ALLCHILDREN | RDW_UPDATENOW
        self.u.SetWindowPos(hwnd, None, 0, 0, 0, 0, 0x0020 | 0x0001 | 0x0002 | 0x0004 | 0x0010)
        self.u.RedrawWindow(hwnd, None, None, 0x0001 | 0x0004 | 0x0400 | 0x0080 | 0x0100)

    def remaximize(self, hwnd: int) -> None:
        self.u.ShowWindow(hwnd, 9)        # SW_RESTORE
        self.u.ShowWindow(hwnd, 3)        # SW_MAXIMIZE

    def resize(self, hwnd: int, w: int, h: int) -> None:
        # SWP_NOMOVE | SWP_NOZORDER | SWP_NOACTIVATE
        self.u.SetWindowPos(hwnd, None, 0, 0, int(w), int(h), 0x0002 | 0x0004 | 0x0010)

    def away_and_back(self, hwnd: int) -> None:
        """What his click elsewhere does: another window (the taskbar) takes the front,
        then Spotify gets it back."""
        tray = self.u.FindWindowW("Shell_TrayWnd", None)
        if tray:
            self.u.SetForegroundWindow(tray)
            time.sleep(0.15)
        from .winfocus import bring_to_front
        bring_to_front(hwnd)

    def min_restore(self, hwnd: int) -> None:
        zoomed = bool(self.u.IsZoomed(hwnd))
        self.u.ShowWindow(hwnd, 6)        # SW_MINIMIZE
        time.sleep(0.2)
        self.u.ShowWindow(hwnd, 3 if zoomed else 9)
        from .winfocus import bring_to_front
        bring_to_front(hwnd)

    def pixels(self, rect):
        from . import eyes
        return eyes.capture(rect)


def looks_blank(img) -> bool:
    """One flat colour (Spotify's blank window), not its UI (text, covers, buttons)."""
    import numpy as np
    a = np.asarray(img, dtype=np.float32)
    if a.size == 0:
        return False
    if a.ndim == 3:
        a = a.mean(axis=2)
    h, w = a.shape[:2]
    # The middle of the window, every 4th pixel (the title bar and borders left out).
    core = a[h // 8: h - h // 16: 4, w // 16: w - w // 16: 4]
    if core.size == 0:
        return False
    return float(core.std()) < BLANK_STD and float(core.max() - core.min()) < BLANK_RANGE


def unblank(win, *, w32=None, sleep=time.sleep) -> str:
    """Make a freshly started Spotify draw. Returns what it did, for the log: "moved",
    "redrawn", "remaximized", "still blank", or why it didn't ("minimized", "no
    window"). The 1 px move always runs (he sees it blank every time); the rest only
    while the window still looks blank."""
    try:
        hwnd = int(win.NativeWindowHandle or 0)
    except Exception:
        hwnd = 0
    if not hwnd:
        return "no window"
    try:
        w = w32 or _Win32()
        if w.iconic(hwnd):
            return "minimized"
        sleep(UNBLANK_SETTLE)
        did = "moved"
        if not w.zoomed(hwnd):
            left, top, _, _ = w.rect(hwnd)
            w.move(hwnd, left + 1, top)
            w.move(hwnd, left, top)
        else:
            w.redraw(hwnd)
            did = "redrawn"
        for step in ("redraw", "remaximize"):
            sleep(UNBLANK_CHECK)
            try:
                blank = looks_blank(w.pixels(w.visible_rect(hwnd)))
            except Exception:
                log.debug("spotify: couldn't look at the window", exc_info=True)
                return did
            if not blank:
                return did
            if step == "redraw":
                w.redraw(hwnd)
                did = "redrawn"
            elif w.zoomed(hwnd):
                w.remaximize(hwnd)
                did = "remaximized"
            else:
                left, top, right, bottom = w.rect(hwnd)
                w.move(hwnd, left + 2, top + 2)
                w.move(hwnd, left, top)
                did = "moved twice"
        sleep(UNBLANK_CHECK)
        try:
            if looks_blank(w.pixels(w.visible_rect(hwnd))):
                return "still blank"
        except Exception:
            pass
        return did
    except Exception:
        log.debug("spotify: the nudge failed", exc_info=True)
        return "failed"


# While it starts (2026-11-24 22:35, live: "no page, 139 controls" for 25 s until he
# clicked; the first fix only ran after "ready", which a blank Spotify never reaches).
# A blank Spotify shows its window and a few controls but no page in UI Automation, so
# that is the sign; a page appearing is the proof it worked. Seconds after the window
# first showed with no page, and what each nudge does (stronger each time).
NUDGE_AT = (2.5, 5.0, 8.0, 11.0, 15.0)
NUDGE_STEPS = ("move", "away_and_back", "resize", "min_restore", "resize")


def nudge(win, level: int, *, w32=None) -> str:
    """One nudge of a blank, starting Spotify (NUDGE_STEPS[level]); returns what it did."""
    try:
        hwnd = int(win.NativeWindowHandle or 0)
    except Exception:
        hwnd = 0
    if not hwnd:
        return "no window"
    step = NUDGE_STEPS[min(level, len(NUDGE_STEPS) - 1)]
    try:
        w = w32 or _Win32()
        if w.iconic(hwnd) and step != "min_restore":
            return "minimized"
        zoomed = w.zoomed(hwnd)
        if step == "move":
            if zoomed:
                w.redraw(hwnd)
                return "redrawn"
            left, top, _, _ = w.rect(hwnd)
            w.move(hwnd, left + 1, top)
            w.move(hwnd, left, top)
            return "moved 1 px"
        if step == "away_and_back":
            w.away_and_back(hwnd)
            return "away and back"
        if step == "resize":
            if zoomed:
                w.remaximize(hwnd)
                return "remaximized"
            left, top, right, bottom = w.rect(hwnd)
            w.resize(hwnd, right - left + 1, bottom - top)
            w.resize(hwnd, right - left, bottom - top)
            return "resized 1 px"
        w.min_restore(hwnd)
        return "minimized and restored"
    except Exception:
        log.debug("spotify: the nudge failed", exc_info=True)
        return "failed"


def _unblank_after_start(win) -> None:
    if win is None or not UNBLANK_ON:
        return
    out = unblank(win)
    log.info("spotify: started from scratch; window nudged so it draws (%s)", out)


# [spotify] unblank (default true in jarvis.config). Off until configure() at Jarvis's
# start, so a test with a fake window never makes real Windows calls.
UNBLANK_ON = False


def wait_opened(stop=None, *, sleep=time.sleep, clock=time.monotonic) -> str | None:
    """"Open Spotify" just started it (tools._launch_app): the box says "Starting
    Spotify" until its UI is drawn, then its window comes to the front (it takes the
    front itself while starting; nothing else is brought up meanwhile). None when it's
    ready, else a line for the box."""
    _say("Starting Spotify")
    r = wait_ready(stop=stop, sleep=sleep, clock=clock)
    if r.win is not None:
        _bring_to_front(r.win)
        _unblank_after_start(r.win)       # it opens blank until it moves (2026-11-24)
    if r.ready:
        log.info("spotify: opened and ready in %.1f s", r.waited)
        return None
    if r.win is None:
        return "Spotify didn't open."
    return "Spotify is open but still loading."


def player_button(win):
    """The player bar's own Play / Pause (inside "Now playing bar" / "Player controls",
    which come before the page in the tree), never a page's big Play; None when the
    player bar isn't drawn."""
    for c, _ in _descend(win, max_depth=40, skip=("Your Library",)):
        try:
            kind, name = c.ControlTypeName, (c.Name or "")
        except Exception:
            continue
        if kind == "GroupControl" and name in _PLAYER_GROUPS:
            for k, _ in _descend(c, max_depth=6):
                if k.ControlTypeName == "ButtonControl" and (k.Name or "") in ("Play", "Pause"):
                    return k
            return None
    return None


def _any_play_button(win):
    """The first button named just Play / Pause anywhere (the old way, for a layout with
    no "Player controls")."""
    for c, _ in _descend(win, max_depth=40, skip=("Your Library",)):
        if c.ControlTypeName == "ButtonControl" and (c.Name or "") in ("Play", "Pause"):
            return c
    return None


def _on_search(win, query: str) -> bool:
    """Is the page showing Spotify's search for this query?"""
    page = current_page(win)
    if not page.lower().startswith("search for"):
        return False
    q = _words(query) - _QUERY_FILLER
    return bool(q & _words(page)) if q else plain(query) in plain(page)


# Optional, off by default ([spotify] prewarm, the owner's choice): start Spotify minimized
# in the background when Jarvis starts, so the first "play X" finds it warm.
_DETACHED = 0x00000008 | 0x00000200      # DETACHED_PROCESS | CREATE_NEW_PROCESS_GROUP
_BREAKAWAY = 0x01000000                  # CREATE_BREAKAWAY_FROM_JOB


def _spotify_exe() -> str | None:
    """Spotify's own program where its desktop installer puts it (%APPDATA%\\Spotify),
    or None (the Microsoft Store version can't be started minimized this way)."""
    p = os.path.join(os.environ.get("APPDATA", ""), "Spotify", "Spotify.exe")
    return p if os.path.isfile(p) else None


def _running() -> bool:
    return any((p.info["name"] or "").lower() == "spotify.exe"
               for p in psutil.process_iter(["name"]))


def _gaming() -> bool:
    try:
        from . import games
        return bool(games.is_playing())
    except Exception:
        return False


def _start_minimized(exe: str) -> None:
    cmd = [exe, "--minimized"]
    kw = dict(stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
              stderr=subprocess.DEVNULL, close_fds=True)
    try:
        subprocess.Popen(cmd, creationflags=_DETACHED | _BREAKAWAY, **kw)
    except OSError:
        subprocess.Popen(cmd, creationflags=_DETACHED, **kw)   # a job that won't let go


def prewarm(*, running=None, gaming=None, exe=None, start=None) -> str:
    """Start Spotify minimized in the background (`Spotify.exe --minimized`, as its own
    "open at sign-in" does), never taking the focus. Not when it runs already or a game
    runs (a design rule). Returns what it did, for the log."""
    if (running or _running)():
        return "already running"
    if (gaming or _gaming)():
        return "a game runs; not started"
    path = exe if exe is not None else _spotify_exe()
    if not path:
        return "Spotify.exe not found; not started"
    (start or _start_minimized)(path)
    return f"started minimized ({path})"


def startup(cfg: dict | None, *, sleep=time.sleep):
    """At Jarvis's start (app._startup; never in dry runs or tests): the [spotify]
    settings, and with prewarm on, prewarm() on its own thread after PREWARM_DELAY s.
    Returns that thread, or None."""
    configure(cfg)
    if not PREWARM:
        return None

    def go() -> None:
        sleep(PREWARM_DELAY)
        try:
            log.info("spotify prewarm: %s", prewarm())
        except Exception:
            log.exception("spotify prewarm failed")
    t = threading.Thread(target=go, daemon=True, name="spotify-prewarm")
    t.start()
    return t


def _song_play_button(row):
    """A song row's own Play / Pause button (the play-on-hover one), or None."""
    stack = list(_kids(row))
    while stack:
        c = stack.pop(0)
        if c.ControlTypeName == "ButtonControl" and \
                (c.Name or "").startswith(("Play", "Pause")):
            return c
        stack.extend(_kids(c))
    return None


def list_rows(grid) -> list:
    """The song rows of a list, in its order: numbered rows (playlists, Liked Songs,
    albums) by number; the search's "Search results" rows as they come. Any other grid
    (Home's shelves of mixes: 11:08 "Daily Mix 2") has none."""
    rows = track_rows(grid)
    if rows:
        return sorted(rows, key=_row_pos)
    if (grid.Name or "") != "Search results":
        return []
    return [r for r in _kids(grid)
            if r.ControlTypeName == "DataItemControl" and (r.Name or "").strip()]


def _grid_named(win, rx):
    """The song list on screen whose own name matches `rx`, else None."""
    for c, _ in _descend(win, skip=_SKIP_SUBTREES + ("Related music videos",)):
        name = (c.Name or "").strip()
        if c.ControlTypeName == "DataGridControl" and not _side_grid(name) \
                and rx.search(name):
            return c
    return None


def library_row_rx(name: str):
    """A library row of his list `name`, whole: the plain name, or the name followed by
    what Spotify adds ("Playlist • owner", and on the collapsed sidebar "Pinned
    Downloaded Playlist • owner"). "Hindi" is never "Hindi Hits"."""
    return re.compile(r"(?i)^" + re.escape(name.strip()) +
                      r"(?: (?:Pinned|Downloaded|Playlist)\b.*)?$")


def _open_list(win, name: str, timeout: float, sleep, clock):
    """The song grid of his library list `name` ("Liked Songs", a playlist), opened from
    the library the way one click on it does (never Play); None if it isn't there. The
    list is known by the song grid's own name: the page's title adds "- playlist by ..."
    and, while a song plays, is the song's name."""
    from . import playlists
    found = playlists.resolve(name.lower())    # "meetha pani" -> the list "Meetha Paani"
    if found:
        name = found[0]
    if re.match(r"(?i)^liked", name):
        row = grid = LIKED
    else:
        exact = re.escape(name.strip())
        # A name of his must match whole ("Hindi" isn't "Hindi Hits"); others by start.
        grid = re.compile(rf"(?i)^{exact}" + ("$" if name in playlists.LISTS else ""))
        row = library_row_rx(name) if name in playlists.LISTS else \
            re.compile(rf"(?i)^{exact}")
    if name in playlists.LISTS and row is not LIKED:
        # One shared, proven way to show one of his lists (play_from_list's `_show_list`:
        # the page's own wait after the click, the window looked up again each time).
        try:
            win, shown = _show_list(win, name, sleep, clock)
        except LookupError:
            return None
        grid = re.compile(rf"(?i)^{re.escape(shown)}$")
    else:
        end = clock() + timeout
        while not current_page(win) and clock() < end:
            _check_stop()
            sleep(0.3)                         # a Spotify just started: let it draw
        if _grid_named(win, grid) is None:
            if not open_from_library(win, row, sleep=sleep):
                return None
    # A new deadline once the list is clicked: looking it up in the library can take
    # longer than `timeout` (audit 2026-12-04: the old one had run out by then, so a list
    # that had opened was reported as "couldn't open").
    end = clock() + max(timeout, LIST_TIMEOUT)
    while clock() < end:
        _check_stop()
        win = _find_window() or win
        try:
            g = _grid_named(win, grid)
            if g is not None and list_rows(g):
                return g
        except Exception:                      # the page is being re-made (a COM error)
            log.debug("spotify: page not ready", exc_info=True)
        sleep(0.3)
    return None


def play_nth(n: int, list_name: str | None = None, timeout: float = 10.0,
             sleep=time.sleep, clock=time.monotonic) -> str:
    """Play the Nth song of a song list with that row's own Play button (owner
    2026-11-18 10:59: "play the third song on the list" pressed play on whatever was
    there). list_name ("Liked Songs", a playlist of his): opened from the library first
    (11:08: "the third song on my liked songs" played Home's third tile). None: the song
    list showing (a playlist, Liked Songs, an album, search results). Starts Spotify if
    it isn't running, never taking the focus while it starts. Returns the row's name;
    raises LookupError when there's no such list or fewer than n rows."""
    win = _open_window()
    if win is None:
        raise LookupError("Spotify didn't open")
    if list_name:
        grid = _open_list(win, list_name, timeout, sleep, clock)
        if grid is None:
            raise LookupError(f"couldn't open {list_name!r} from the library")
        name = grid.Name or ""
        return _play_row(grid, n, sleep=sleep,
                         regrid=lambda: track_grid(win, name) or None)
    end = clock() + timeout
    grid = None
    while True:
        try:
            grid = track_grid(win)
            if grid is not None and list_rows(grid):
                break
            if current_page(win) and clock() > end - timeout + 2.0:
                grid = None
                break                          # a page with no song list (Home's tiles)
        except Exception:
            log.debug("spotify page not ready", exc_info=True)
        if clock() >= end:
            break
        _check_stop()
        sleep(0.3)
    if grid is None:
        raise LookupError("no song list on Spotify's page")
    name = grid.Name or ""
    return _play_row(grid, n, sleep=sleep, regrid=lambda: track_grid(win, name) or None)


def _nth_row(rows: list, n: int, at_top: bool | None):
    """The Nth song of the list from the rows Spotify has drawn. Numbered rows (a
    playlist, Liked Songs, an album) by their own number, never by their place among
    the drawn rows: the list is virtualized, so when it is scrolled down the first row
    drawn is song 41, not song 1 (audit 2026-12-04, "the third song"). Rows that are no
    song (the header, an album's "Disc 2") have no number and never count. An album's
    second disc numbers again from 1: the first row with that number (disc 1) wins.
    A list filtered by its "Search in playlist" box keeps the songs' own numbers with
    gaps ("4 Namastute", "9 11K"): seen from the top and not starting at 1, the rows
    count in their order, as he sees them. Unnumbered rows (search results) count in
    their order. None = not among these rows."""
    numbered = [r for r in rows if _row_pos(r)]
    if not numbered:
        return rows[n - 1] if 0 < n <= len(rows) else None
    for r in numbered:                       # sorted by number, stable: disc 1 first
        if _row_pos(r) == n:
            return r
    pos = sorted({_row_pos(r) for r in numbered})
    gaps = pos[-1] - pos[0] + 1 > len(pos)
    # Filtered: seen from the top (the view at 0 %), or, when the view can't be read,
    # numbers with gaps (a scrolled list's drawn rows are always a run with no gaps).
    if pos[0] > 1 and (at_top is True or (at_top is None and gaps)):
        return numbered[n - 1] if n <= len(numbered) else None
    return None


def _find_row(grid, n: int, sleep, regrid, settle: float = 0.15, wait: float = 1.5,
              max_steps: int = 200):
    """(the Nth song's row or None, the rows drawn last). When it isn't drawn, the
    list's view is scrolled to the top and then down a screen at a time (as read_tracks
    does) until that number shows or the list ends. The view is left where the song is."""
    def rows() -> list:
        nonlocal grid
        got = list_rows(grid)
        if not got and regrid is not None:   # the grid was re-made: find it again
            grid = regrid() or grid
            got = list_rows(grid)
        return got

    cur = rows()
    sp = scroller(grid) if any(_row_pos(r) for r in cur) else None
    at_top = None if sp is None else _pct(sp) <= 0.0
    row = _nth_row(cur, n, at_top)
    if row is not None or sp is None:
        return row, cur
    if not at_top:
        before = frozenset(_row_pos(r) for r in cur)
        sp.SetScrollPercent(-1, 0.0)
        cur = _wait_rows(rows, before, sleep, settle, wait)
        row = _nth_row(cur, n, True)
        if row is not None:
            return row, cur
    pct, still = 0.0, 0
    for _ in range(max_steps):
        _check_stop()
        top = max((_row_pos(r) for r in cur), default=0)
        if pct >= 100.0 or (top and top >= n) or still >= 3:
            break
        try:
            view = float(sp.VerticalViewSize)
        except Exception:
            view = 5.0
        pct = min(100.0, pct + max(0.2, view * 0.75))
        before = frozenset(_row_pos(r) for r in cur)
        sp.SetScrollPercent(-1, pct)
        cur = _wait_rows(rows, before, sleep, settle, wait)
        row = _nth_row(cur, n, False)
        if row is not None:
            return row, cur
        still = still + 1 if frozenset(_row_pos(r) for r in cur) == before else 0
    return None, cur


def _flanked_row(grid, n: int):
    """The row between song n-1 and song n+1 that has no number of its own, in the order
    Spotify draws them: the song playing now may show a sound-bars icon in place of its
    number, so its row's name has none (audit 2026-12-04 17:34: "the list shows 28 songs"
    with song 3 on screen). Only when both neighbours are drawn right beside it."""
    kids = [k for k in _kids(grid) if k.ControlTypeName == "DataItemControl"]
    for i in range(1, len(kids) - 1):
        if not _row_pos(kids[i]) and _row_pos(kids[i - 1]) == n - 1 and \
                _row_pos(kids[i + 1]) == n + 1 and (kids[i].Name or "").strip():
            return kids[i]
    return None


def _play_row(grid, n: int, sleep=time.sleep, regrid=None) -> str:
    row, rows = _find_row(grid, n, sleep, regrid)
    if row is None:
        row = _flanked_row(grid, n)
        if row is not None:
            log.info("spotify: song %d has no number in its row name (%r): the row "
                     "between %d and %d", n, (row.Name or "")[:60], n - 1, n + 1)
    if row is None:
        shown = max((_row_pos(r) for r in rows), default=0) or len(rows)
        try:
            sp = scroller(grid)
            at = "no scroller" if sp is None else f"view at {_pct(sp):.0f}%"
        except Exception:
            at = "scroller unreadable"
        log.info("spotify: song %d not found; rows drawn: %s; %s", n,
                 sorted(_row_pos(r) for r in rows)[:60], at)
        raise LookupError(f"the list shows {shown} songs")
    button = _song_play_button(row)
    if button is None:
        raise LookupError("that row has no play button")
    if (button.Name or "").startswith("Pause"):
        return row.Name or ""                 # it is the song playing now
    timing.effect()
    button.GetInvokePattern().Invoke()
    log.info("spotify: played song %d of the list: %r", n, (row.Name or "")[:80])
    return row.Name or ""


def _open_window(wait_s: float | None = None, stop=None):
    """Spotify's window once its own UI is drawn (ensure_ready), starting Spotify first
    if it isn't running and never taking the focus while it starts. After the wait, the
    window as it is (None if none came up)."""
    return ensure_ready(stop=stop, timeout=wait_s).win


def _playing_now(win) -> bool:
    """Does the player bar say it plays (its button reads Pause), or the window's title
    name a song (it reads "Spotify Premium" while nothing plays)?"""
    b = player_button(win)
    if b is not None and (b.Name or "") == "Pause":
        return True
    title = (getattr(win, "Name", "") or "").strip()
    return bool(title) and not title.lower().startswith("spotify")


def resume(timeout: float = 8.0, *, stop=None, sleep=time.sleep,
           clock=time.monotonic) -> str:
    """Open Spotify and carry on playing (2026-11-17: "play Spotify" was searched for a
    song called "Sportify"). Presses the player bar's own Play button ("Player controls";
    any plain Play / Pause button when there's no such bar); leaves it alone if music is
    already playing. Right after a start (2026-11-21) it waits for Spotify's UI first,
    and checks the press took: still "Play" 3 s later means pressed too early, so once
    more. Returns "playing" or "already playing"."""
    r = ensure_ready(stop=stop, sleep=sleep, clock=clock)
    win = r.win
    if win is None:
        raise RuntimeError("Spotify didn't open")
    _bring_to_front(win)
    deadline = clock() + timeout + (RESUME_EXTRA_COLD if r.cold else 0.0)
    while clock() < deadline:
        _check_stop(stop)
        win = _find_window() or win
        try:
            ctrl = player_button(win) or _any_play_button(win)
            if ctrl is not None and ctrl.Name == "Pause":
                log.info("spotify: already playing")
                return "already playing"
            if ctrl is not None and ctrl.Name == "Play":
                timing.effect()
                ctrl.GetInvokePattern().Invoke()
                log.info("spotify: pressed play%s",
                         f" ({r.waited:.1f} s after the start)" if r.cold else "")
                if r.cold:
                    _make_sure_it_plays(win, sleep, clock, stop)
                return "playing"
        except Stopped:
            raise
        except Exception:
            log.debug("spotify not ready yet", exc_info=True)
        sleep(0.3)
    raise TimeoutError("Couldn't find Spotify's play button")


def _make_sure_it_plays(win, sleep, clock, stop=None, wait: float = 3.0) -> bool:
    """After pressing Play right after a start: wait up to `wait` s for it to play; a
    player button still reading "Play" then means the press came too early, so it's
    pressed once more. True when it plays (or a second press went)."""
    end = clock() + wait
    while clock() < end:
        sleep(0.3)
        _check_stop(stop)
        w = _find_window() or win
        try:
            if _playing_now(w):
                return True
        except Exception:
            log.debug("spotify: couldn't read the player", exc_info=True)
    try:
        w = _find_window() or win
        b = player_button(w)
        if b is not None and (b.Name or "") == "Play":
            timing.effect()
            b.GetInvokePattern().Invoke()
            log.info("spotify: the first press didn't take (too early); pressed play again")
            return True
    except Exception:
        log.debug("spotify: couldn't press play again", exc_info=True)
    return False


LIKED_URI = "spotify:collection:tracks"


def _liked_button(win):
    """The Liked Songs page's own big play button (Spotify names it "Play Liked Songs",
    "Pause Liked Songs" while that plays), never the player bar's plain "Play"."""
    import uiautomation as auto
    for ctrl, _ in auto.WalkControl(win, maxDepth=40):
        if ctrl.ControlTypeName == "ButtonControl" and \
                re.fullmatch(r"(?:Play|Pause) Liked Songs", (ctrl.Name or "").strip()):
            return ctrl
    return None


def play_liked(timeout: float = 12.0) -> str:
    """Play the owner's Liked Songs (2026-11-18 probe: "play my liked songs" searched for
    a public playlist called that): open his library's Liked Songs and press its play
    button through UI Automation. Returns "playing" or "already playing". Spotify not
    running: started and waited for first (_open_window); the link goes once more when
    Liked Songs hasn't opened RESEND_AFTER s later."""
    win = _open_window()
    if win is None:
        raise RuntimeError("Spotify didn't open")
    _front_for_link(win, time.sleep)           # Spotify ignores links in the background
    timing.effect()
    os.startfile(LIKED_URI)
    sent_at, resent = time.monotonic(), False
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        time.sleep(0.4)
        _check_stop()
        win = _spotify_window() or win
        try:
            button = _liked_button(win)
        except Exception:
            log.debug("spotify not ready yet", exc_info=True)
            continue
        if button is None:
            if not resent and time.monotonic() - sent_at >= RESEND_AFTER and \
                    not LIKED.match(current_page(win)):
                resent = True
                _bring_to_front(win)
                time.sleep(0.3)
                timing.effect()
                os.startfile(LIKED_URI)
                log.info("spotify: Liked Songs didn't open; sent the link again")
            continue
        if (button.Name or "").startswith("Pause"):
            log.info("spotify: Liked Songs already playing")
            return "already playing"
        timing.effect()
        button.GetInvokePattern().Invoke()
        log.info("spotify: played Liked Songs")
        return "playing"
    raise TimeoutError("Spotify didn't show Liked Songs' play button")


def play(query: str, kind: str = "track", timeout: float | None = None, *, stop=None,
         sleep=time.sleep, clock=time.monotonic, opener=None) -> str:
    """Search Spotify and press the top result's Play; returns a short description of
    what started playing. Spotify not running: started, and the search goes only once
    its UI is drawn (ensure_ready; 2026-11-20 11:38 a link sent while it loaded was
    dropped). No search page RESEND_AFTER s after the link: sent again (at most
    RESEND_MAX times). The results are polled, longer right after a start."""
    q = f"artist:{query}" if kind == "artist" else query
    opener = opener or os.startfile
    r = ensure_ready(stop=stop, launch=lambda: opener("spotify:"), sleep=sleep,
                     clock=clock)
    win = r.win
    if win is None:
        log.warning("spotify: no window came up for %r", query)
        raise TimeoutError("Spotify didn't open")
    link = f"spotify:search:{urllib.parse.quote(q)}"
    # A Hindi name has no letters to know its results by (they are often written in Latin
    # ones): the search still showing is known by what it shows now.
    blind, old = not _words(query) - _QUERY_FILLER, ""
    if blind:
        try:
            old = _top_result(win, query)[1]
        except Exception:
            log.debug("spotify: couldn't read the page before the search", exc_info=True)
    _front_for_link(win, sleep)               # Spotify ignores links in the background
    if r.cold:
        _say("Searching Spotify", query)
    timing.effect()
    opener(link)
    if timeout is None:
        timeout = SEARCH_WAIT if not r.cold else (
            SEARCH_WAIT_COLD if r.ready else SEARCH_WAIT_UNREADY)
    deadline = clock() + timeout
    sent_at, resends, desc = clock(), 0, ""
    old_until = sent_at + RESEND_AFTER
    while clock() < deadline:
        sleep(SEARCH_POLL)
        _check_stop(stop)
        win = _find_window() or win
        try:
            button, desc = _top_result(win, query)
            if old and desc == old and not _on_search(win, query) and (
                    clock() < old_until or
                    current_page(win).lower().startswith("search for")):
                button = None                  # still the previous search
            if button is not None:
                timing.effect()
                button.GetInvokePattern().Invoke()
                log.info("spotify: played top result %r for %r%s", desc, query,
                         f" ({r.waited:.1f} s after the start)" if r.cold else "")
                return desc
            if resends < RESEND_MAX and clock() - sent_at >= RESEND_AFTER and \
                    not _on_search(win, query):
                resends += 1
                _bring_to_front(win)
                sleep(0.3)
                timing.effect()
                opener(link)
                sent_at = clock()
                log.info("spotify: no search page for %r yet; sent the search again (%d)",
                         query, resends)
        except Stopped:
            raise
        except Exception:
            log.debug("spotify not ready yet", exc_info=True)
    log.warning("spotify: no playable result for %r (last seen %r)", query, desc)
    raise TimeoutError("Spotify didn't show a result to play")


# ---- An artist's top songs (design note) ---------------------------------
# "Play Fred again's top 10 songs" searched the whole phrase and found nothing. Now: the
# artist's own page (the artist result of a search for the NAME), the Popular list on it
# ("See more" for the second five), its first row's own Play button. Played from that
# list, Spotify carries on down the same Popular list, so the next songs follow. Only
# Spotify's own buttons through UI Automation: no keys, no mouse. Tree shapes are from
# the other pages read live on 2026-11-18; the artist page's own names are not read yet,
# so every lookup is by kind and words, never by an exact name (needs a live check).

TOP_DEFAULT = 10
# True: also add rows 2..N to the queue (row menu "Add to queue"). Off: it would play
# those songs twice (the queue first, then the Popular list again from row 2).
QUEUE_TOP = False
_SEE_MORE = re.compile(r"(?i)^(?:see|show) more\b")


def _key(text: str) -> str:
    """Letters and digits only, lower case: "Fred again.." == "fred again"."""
    return "".join(name_words(plain(text)))


def _alike(a: str, b: str) -> float:
    import difflib
    ka, kb = _key(a), _key(b)
    if not ka or not kb:
        return 0.0
    if ka == kb:
        return 1.0
    return difflib.SequenceMatcher(None, ka, kb).ratio()


def artist_link(win, artist: str):
    """(link, its name): the search page's link to the artist's own page: a hyperlink or
    button named like the artist (never Play / Follow...), best match first."""
    best, best_score = None, 0.0
    on_search = False
    for ctrl, _, _names in _walk(win):
        kind, name = ctrl.ControlTypeName, (ctrl.Name or "").strip()
        if kind == "DocumentControl" and name.lower().startswith("search for"):
            on_search = (_alike(name[len("search for"):].split("|")[0], artist) >= 0.6
                         or bool(_words(artist) & _words(name)))
            continue
        if not on_search or kind not in ("HyperlinkControl", "ButtonControl") or not name:
            continue
        if _NEVER_INVOKE.match(name):
            continue
        score = _alike(name, artist)
        if score > best_score + 1e-9:
            best, best_score = (ctrl, name), score
    if best is not None and best_score >= 0.72:
        return best
    return None, ""


def _on_artist_page(win, label: str) -> bool:
    return _alike(current_page(win), label) >= 0.8


def popular_rows(win):
    """(grid, rows) of the artist page's Popular list: the grid named "Popular", else
    the first track grid with numbered rows."""
    grids = []
    for c, _ in _descend(win, skip=_SKIP_SUBTREES + ("Related music videos",)):
        if c.ControlTypeName == "DataGridControl" and (c.Name or "") not in _SIDE_GRIDS:
            grids.append(c)
    grids.sort(key=lambda g: 0 if "popular" in (g.Name or "").lower() else 1)
    for g in grids:
        rows = list_rows(g)
        if rows:
            return g, rows
    return None, []


def _see_more(win):
    for c, _ in _descend(win, max_depth=40, skip=_SKIP_SUBTREES):
        if c.ControlTypeName == "ButtonControl" and _SEE_MORE.match((c.Name or "").strip()):
            return c
    return None


def _queue_row(win, row, sleep, clock, timeout: float = 3.0) -> bool:
    """Add one row's song to the queue with its own "More options" button and the menu's
    "Add to queue" (UI Automation, no mouse). False if either isn't there."""
    import uiautomation as auto
    more = None
    for c, _ in _descend(row, max_depth=8):
        if c.ControlTypeName == "ButtonControl" and (
                c.Name or "").lower().startswith("more options"):
            more = c
            break
    if more is None:
        return False
    timing.effect()
    more.GetInvokePattern().Invoke()
    end = clock() + timeout
    while clock() < end:
        # The menu is a window of its own (same process), so look at those too.
        tops = [win] + [w for w in _kids(auto.GetRootControl())
                        if getattr(w, "ProcessId", None) == getattr(win, "ProcessId", 0)
                        and w is not win]
        for top in tops:
            for c, _ in _descend(top, max_depth=12):
                if c.ControlTypeName == "MenuItemControl" and (
                        c.Name or "").strip().lower() == "add to queue":
                    timing.effect()
                    c.GetInvokePattern().Invoke()
                    return True
        sleep(0.2)
    return False


def play_top(artist: str, count: int = TOP_DEFAULT, timeout: float = 25.0,
             sleep=time.sleep, clock=time.monotonic, opener=None,
             queue: bool | None = None) -> dict:
    """Open `artist`'s page (the artist result of a search for the name) and play their
    most popular song; the Popular list then carries on through the next ones. Returns
    {"artist": the page's name, "first": the song, "songs": [titles shown, up to count],
    "queued": how many were added to the queue}. Raises LookupError saying which step
    failed (no artist result / page / songs / play button)."""
    count = max(1, min(int(count or TOP_DEFAULT), 50))
    opener = opener or os.startfile
    win = _open_window()
    if win is None:
        raise LookupError("Spotify didn't open")
    _front_for_link(win, sleep)
    timing.effect()
    opener(f"spotify:search:{urllib.parse.quote(artist)}")
    end = clock() + timeout
    label = ""
    while clock() < end and not label:
        sleep(0.4)
        _check_stop()
        try:
            win = _spotify_window() or win
            link, name = artist_link(win, artist)
            if link is not None:
                timing.effect()
                link.GetInvokePattern().Invoke()
                label = name
                log.info("spotify: opened the artist %r for %r", name, artist)
        except Exception:
            log.debug("spotify: search page not ready", exc_info=True)
    if not label:
        raise LookupError(f"no artist called {artist!r} on Spotify's search")
    while clock() < end:
        _check_stop()
        try:
            if _on_artist_page(win, label) and popular_rows(win)[1]:
                break
        except Exception:
            log.debug("spotify: artist page not ready", exc_info=True)
        sleep(0.3)
    else:
        raise LookupError(f"{label}'s page showed no popular songs")
    grid, rows = popular_rows(win)
    if len(rows) < count:
        more = _see_more(win)
        if more is not None:
            timing.effect()
            more.GetInvokePattern().Invoke()
            until = min(end, clock() + 3.0)
            while clock() < until and len(rows) < count:
                sleep(0.3)
                grid, rows = popular_rows(win)
    names = [(r.Name or "") for r in rows[:count]]
    first = _play_row(grid, 1)
    queued = 0
    if QUEUE_TOP if queue is None else queue:
        for r in rows[1:count]:
            try:
                queued += bool(_queue_row(win, r, sleep, clock))
            except Exception:
                log.debug("spotify: couldn't queue a song", exc_info=True)
                break
    log.info("spotify: %s's top songs from the Popular list: %d shown, %d queued", label,
             len(names), queued)
    return {"artist": label, "first": first, "songs": names, "queued": queued}


# ---- Reading his lists, read-only ---------------------------------------------------
# For the name dictionary (design note: "liked songs ... the top 200, 300 songs
# and the latest 200, 300, just the names"; scripts/refresh_vocab.py). Nothing here plays,
# likes, follows or adds: the only things ever invoked are a library row's own button (a
# single click on it opens that page) and "Go back". Works with Spotify behind other
# windows: the page scrolls through UI Automation's ScrollPattern (read live 2026-11-18
# 10:28, Spotify 1.3.9: rows load while another window is in front, no mouse, no keys).
#
# Tree (Spotify desktop, 2026-11-18): the page is a DocumentControl "Spotify – Liked
# Songs" / "Your All-Time Top Songs | Spotify Playlist"; its track list a DataGridControl
# named like the page; each row a DataItemControl "12 Play <title> by <artists>" with
# cells: position (+ Play button), title (title text + one link per artist), album link,
# date added, duration. The library is the DataGridControl "Your Library": rows
# "<name> Playlist • Made for X" holding a ButtonControl of the same name.

_SCROLL_PATTERN = 10004                      # UIA_ScrollPatternId
_SIDE_GRIDS = ("Your Library", "Related music videos")
# Grids on a list's page that are not its songs: the "Recommended based on what's in
# this playlist" block under a playlist (its rows are numbered from 1 again), the queue
# in the side panel. Never "the list" for "the third song" (audit 2026-12-04).
_NOT_THE_LIST = re.compile(r"(?i)^(?:Recommended\b|Next in queue\b|Queue\b|Now playing\b)")


def _side_grid(name: str) -> bool:
    n = (name or "").strip()
    return n in _SIDE_GRIDS or bool(_NOT_THE_LIST.match(n))
_SKIP_SUBTREES = ("Now playing bar", "Player controls", "Your Library")
TOP_LISTS = re.compile(r"^(?:Your All-Time Top Songs|Your Top Songs 20\d\d|On Repeat|"
                       r"Repeat Rewind)\b")
LIKED = re.compile(r"^Liked Songs\b")
_POS = re.compile(r"^(\d+)\s")
_NEVER_INVOKE = re.compile(r"^(?:Play|Pause|Like|Save|Add|Remove|Follow|Unfollow|Delete|"
                           r"Download|Enable|Shuffle)\b", re.I)


def _kids(c) -> list:
    try:
        return list(c.GetChildren())
    except Exception:
        return []


def _descend(c, max_depth: int = 45, skip: tuple = ()):
    """Every control under `c`, in document order, by GetChildren only (no UIA search);
    the subtrees of controls named in `skip` are left out (not the controls)."""
    stack = [(k, 1) for k in reversed(_kids(c))]
    while stack:
        k, d = stack.pop()
        yield k, d
        try:
            name = k.Name or ""
        except Exception:
            name = ""
        if d < max_depth and name not in skip:
            stack.extend((x, d + 1) for x in reversed(_kids(k)))


def page_title(doc_name: str) -> str:
    """"Spotify – Liked Songs" -> "Liked Songs"; "Your All-Time Top Songs | Spotify
    Playlist" -> "Your All-Time Top Songs"; "Search for X | Spotify" stays as it is."""
    n = (doc_name or "").strip()
    m = re.match(r"^Spotify\s*[\u2013\u2014-]\s*(.+)$", n)
    if m:
        return m.group(1).strip()
    m = re.match(r"^(.+?)\s*\|\s*Spotify\b", n)
    if m and not n.lower().startswith("search for"):
        return m.group(1).strip()
    return n


def current_page(win) -> str:
    """The page showing ("Liked Songs", "Your All-Time Top Songs", "Home"...), "" while
    Spotify is still loading."""
    for c, _ in _descend(win, skip=_SKIP_SUBTREES):
        if c.ControlTypeName == "DocumentControl" and (c.Name or "").strip():
            t = page_title(c.Name)
            return "" if t == "Spotify" else t
    return ""


def track_grid(win, name: str = ""):
    """The page's track list (never the library or the side panel's grids); the one
    named `name` when given."""
    for c, _ in _descend(win, skip=_SKIP_SUBTREES + ("Related music videos",)):
        if c.ControlTypeName == "DataGridControl":
            n = c.Name or ""
            if not _side_grid(n) and (not name or n == name):
                return c
    return None


def _row_pos(row) -> int:
    m = _POS.match(row.Name or "")
    return int(m.group(1)) if m else 0


def track_rows(grid) -> list:
    """The grid's track rows (those named "<position> ..."), not the header row."""
    return [r for r in _kids(grid) if r.ControlTypeName == "DataItemControl" and _row_pos(r)]


def row_track(row) -> dict | None:
    """{"pos", "title", "artists"} from one track row, or None. The title cell holds the
    title as text and a link per artist (the album is a cell of its own); when a title
    is itself a link (web-player layout), the first link is the title."""
    pos = _row_pos(row)
    cells = [c for c in _kids(row) if c.ControlTypeName == "DataItemControl"]
    rname = (row.Name or "").strip()
    if not pos or len(cells) < 2 or re.match(r"^\d+\s+(?:Play|Pause)\s+by\b", rname):
        return None          # a song no longer on Spotify: "176 Play by Various Artists"
    texts: list[str] = []
    links: list[str] = []

    def go(c, in_link: bool, depth: int) -> None:
        for k in _kids(c):
            kind, n = k.ControlTypeName, (k.Name or "").strip()
            if kind == "HyperlinkControl":
                if n:
                    links.append(n)
                if depth < 6:
                    go(k, True, depth + 1)
                continue
            if kind == "TextControl" and n and not in_link and n.strip(" ,•") and \
                    not texts:
                texts.append(n)
            if depth < 6:
                go(k, in_link, depth + 1)

    go(cells[1], False, 0)
    if texts:
        title, artists = texts[0], links
    elif links:
        title, artists = links[0], links[1:]
    else:
        return None
    if " " in rname and title not in rname:
        return None          # the row says another title: not a layout we know
    out: list[str] = []
    for a in artists:
        if a and a != title and a not in out:
            out.append(a)
    return {"pos": pos, "title": title, "artists": out}


def scroller(ctrl):
    """The ScrollPattern of the nearest ancestor that scrolls up and down (the page's
    main view for a track grid, the sidebar for the library), or None."""
    c = ctrl
    for _ in range(14):
        try:
            c = c.GetParentControl()
        except Exception:
            return None
        if c is None:
            return None
        try:
            sp = c.GetPattern(_SCROLL_PATTERN)
            if sp and sp.VerticallyScrollable:
                return sp
        except Exception:
            continue
    return None


def _pct(sp) -> float:
    try:
        v = float(sp.VerticalScrollPercent)
        return v if v >= 0 else 0.0
    except Exception:
        return 0.0


def _wait_rows(get, before: frozenset, sleep, settle: float, wait: float) -> list:
    """The rows after a scroll: polled until their positions changed and then stayed
    the same for one more look (Spotify renders the new rows ~0.2-0.5 s later, maybe in
    parts), or `wait` runs out."""
    rows = get()
    last = frozenset(_row_pos(r) for r in rows)
    t = 0.0
    while t < wait:
        sleep(settle)
        t += settle
        rows = get()
        now = frozenset(_row_pos(r) for r in rows)
        if now != before and now == last:
            break
        last = now
    return rows


def read_tracks(win, name: str, limit: int, *, sleep=time.sleep, settle: float = 0.15,
                wait: float = 1.5, max_steps: int = 200,
                report: dict | None = None) -> list[dict]:
    """Up to `limit` songs of the track list `name` on the page showing, in the list's
    order ({"pos", "title", "artists"}). The list is virtualized (~30-50 rows exist at
    a time), so the page's view is scrolled down with ScrollPattern one screen at a
    time until there are enough songs or the end; then put back where it was.
    `report` (a dict) gets "skipped" (rows that are no song: gone from Spotify) and
    "missing" (positions never seen: the scroll jumped past them)."""
    grid = track_grid(win, name)
    if grid is None:
        raise RuntimeError(f"no '{name}' track list on the page")

    def rows() -> list:
        nonlocal grid
        got_rows = track_rows(grid)
        if not got_rows:                         # the grid was re-made: find it again
            grid = track_grid(win, name) or grid
            got_rows = track_rows(grid)
        return got_rows

    sp = scroller(grid)
    start = _pct(sp) if sp is not None else 0.0
    got: dict[int, dict] = {}
    skipped: set[int] = set()

    def take(rs) -> int:
        new = 0
        for r in rs:
            p = _row_pos(r)
            if not p or p in got or p in skipped:
                continue
            t = row_track(r)
            if t:
                got[p] = t
            else:
                skipped.add(p)
            new += 1
        return new

    try:
        cur = rows()
        if sp is not None and start > 0:
            sp.SetScrollPercent(-1, 0.0)
            cur = _wait_rows(rows, frozenset(_row_pos(r) for r in cur), sleep, settle, wait)
        take(cur)
        pct, still, steps = 0.0, 0, 0
        while sp is not None and len(got) < limit and steps < max_steps and pct < 100.0:
            try:
                view = float(sp.VerticalViewSize)
            except Exception:
                view = 5.0
            pct = min(100.0, pct + max(0.2, view * 0.75))   # screens overlap
            before = frozenset(_row_pos(r) for r in cur)
            sp.SetScrollPercent(-1, pct)
            steps += 1
            cur = _wait_rows(rows, before, sleep, settle, wait)
            if take(cur):
                still = 0
            else:
                still += 1
                if still >= 3:
                    break
    finally:
        if sp is not None:
            try:
                sp.SetScrollPercent(-1, start)
            except Exception:
                log.debug("spotify: couldn't put the scroll back", exc_info=True)
    out = [got[p] for p in sorted(got)][:max(0, limit)]
    if report is not None:
        top = out[-1]["pos"] if out else 0
        report["skipped"] = sorted(p for p in skipped if p <= top)
        report["missing"] = sorted(set(range(1, top + 1)) - set(got) - skipped)
    return out


def sort_order(win) -> str:
    """How the track list on the page is sorted ("Recently added" = newest first on
    Liked Songs, "Custom order", "Title"...), "" if the page shows no sort box. The
    search box is a named combo box; the sort box has no name."""
    for c, _ in _descend(win, skip=_SKIP_SUBTREES):
        if c.ControlTypeName == "ComboBoxControl" and not (c.Name or "").strip():
            for k, _ in _descend(c, max_depth=3):
                if k.ControlTypeName == "TextControl" and (k.Name or "").strip():
                    return k.Name.strip()
    return ""


def library_grid(win):
    for c, _ in _descend(win, skip=("Now playing bar", "Player controls")):
        if c.ControlTypeName == "DataGridControl" and (c.Name or "") == "Your Library":
            return c
    return None


def _library_rows(lib) -> list:
    return [r for r in _kids(lib) if r.ControlTypeName == "DataItemControl" and
            (r.Name or "").strip()]


def _scan_library(win, want, sleep, settle: float = 0.3):
    """Go down Your Library (scrolled with ScrollPattern, put back after) calling
    want(row) on each row until it returns something; returns that, or None. The
    library is virtualized too (~25 rows exist at a time)."""
    lib = library_grid(win)
    if lib is None:
        return None
    for r in _library_rows(lib):
        hit = want(r)
        if hit is not None:
            return hit
    sp = scroller(lib)
    if sp is None:
        return None
    start = _pct(sp)
    try:
        pct = 0.0
        sp.SetScrollPercent(-1, 0.0)
        sleep(settle)
        while True:
            for r in _library_rows(lib):
                hit = want(r)
                if hit is not None:
                    return hit
            if pct >= 100.0:
                return None
            try:
                view = float(sp.VerticalViewSize)
            except Exception:
                view = 10.0
            pct = min(100.0, pct + max(2.0, view * 0.8))
            sp.SetScrollPercent(-1, pct)
            sleep(settle)
    finally:
        try:
            sp.SetScrollPercent(-1, start)
        except Exception:
            pass


def library_names(win, sleep=time.sleep) -> list[str]:
    """Every row name in Your Library ("Your All-Time Top Songs Playlist • Made for X")."""
    seen: dict[str, None] = {}

    def note(r):
        seen.setdefault((r.Name or "").strip(), None)
        return None
    _scan_library(win, note, sleep)
    return list(seen)


def _row_button(row):
    """A library row's own button (named like the row, or since 2026-11-28 the row's name
    plus "Pinned Downloaded Playlist • <owner>", as on his collapsed sidebar): a single
    click on it opens the page. Never a Play / Pause / like / add button."""
    name = (row.Name or "").strip()
    for c, _ in _descend(row, max_depth=5):
        if c.ControlTypeName != "ButtonControl":
            continue
        own = (c.Name or "").strip()
        if (own == name or (own.startswith(name + " ") and "•" in own)) and \
                not _NEVER_INVOKE.match(own):
            return c
    return None


def open_from_library(win, pattern, sleep=time.sleep) -> str:
    """Open the first library item whose name matches `pattern` (a regex) the way a
    single click on its row does; returns the row's name, "" if not found."""
    rx = re.compile(pattern) if isinstance(pattern, str) else pattern

    def want(r):
        # Invoked here, while the row is still drawn: the library's scroll is put back
        # only afterwards (a row scrolled away is gone from the tree).
        n = (r.Name or "").strip()
        if rx.search(n):
            b = _row_button(r)
            if b is not None:
                timing.effect()
                b.GetInvokePattern().Invoke()
                log.info("spotify: opened %r from the library (read-only)", n)
                return n
        return None
    seen: list[str] = []

    def note(r):
        seen.append((r.Name or "").strip())
        return want(r)
    got = _scan_library(win, note, sleep) or ""
    if not got:
        # Audit 2026-12-04: "couldn't open 'hindi'" named no rows. Titles only.
        lib = library_grid(win)
        log.info("spotify: no library row matches %s; rows seen (%d): %s; library %s; "
                 "scroller %s", rx.pattern, len(seen), seen[:40],
                 "not found" if lib is None else "found",
                 "none" if lib is None or scroller(lib) is None else "yes")
    return got


def go_back(win) -> bool:
    """Spotify's own "Go back" (page history), like its arrow button."""
    for c, _ in _descend(win, max_depth=30, skip=_SKIP_SUBTREES):
        if c.ControlTypeName == "ButtonControl" and (c.Name or "") == "Go back":
            try:
                timing.effect()
                c.GetInvokePattern().Invoke()
                return True
            except Exception:
                return False
    return False


def wait_page(win, title: str, timeout: float = 8.0, sleep=time.sleep,
              clock=time.monotonic):
    """The track grid of page `title` once it shows (with rows), else None."""
    end = clock() + timeout
    while True:
        try:
            if current_page(win) == title:
                g = track_grid(win, title)
                if g is not None and track_rows(g):
                    return g
        except Exception:
            log.debug("spotify: page not ready", exc_info=True)
        if clock() >= end:
            return None
        sleep(0.3)


# ---- A named song from one of his lists (design note) ------------------------
# "Play Echo from my liked songs" searched all of Spotify. Now: the list's own page, its
# "Search in playlist" box (read live 2026-11-28: it filters by title and artist, works
# with Spotify behind other windows, and the grid goes when nothing matches), then the
# best row's own Play button. The box is cleared and the scroll put back afterwards.
LIST_TIMEOUT = 12.0       # s for the list's page and its search box to show
FILTER_MIN = 0.6          # s the box gets to filter before its rows are read
FILTER_MAX = 2.5
FILTER_SCREENS = 8        # screens of filtered rows looked through for the exact title
_BOX = "Search in playlist"
_ROW_PLAY = re.compile(r"^(?:Play|Pause) (.+) by (.+)$")


def _on_list(page: str, name: str) -> str:
    """The list's name as its page gives it when the page showing is that list, else ""."""
    shown = re.sub(r"(?i)\s+-\s+playlist\b.*$", "", page or "").strip()
    return shown if shown.lower() == name.strip().lower() else ""


def _shows_list(win, name: str) -> str:
    """The list's name when the page showing is that list, else "". While a song plays,
    Spotify names the page after the song, so the song list's own name tells too."""
    shown = _on_list(current_page(win), name)
    if shown:
        return shown
    grid = _list_grid(win, name.strip())
    return (grid.Name or "").strip() if grid is not None else ""


def _show_list(win, name: str, sleep, clock):
    """Open the list (Liked Songs by its link, a playlist by one click on its library row,
    never Play). Returns (window, the list's name as Spotify writes it)."""
    liked = name.lower() == "liked songs"
    end = clock() + LIST_TIMEOUT
    while not current_page(win) and clock() < end:
        _check_stop()
        sleep(0.3)                             # a Spotify just started: let it draw
    shown = _shows_list(win, name)
    if shown:
        return win, shown
    resend_at = None
    if liked:
        _bring_to_front(win)                   # Spotify ignores links in the background
        sleep(0.3)
        timing.effect()
        os.startfile(LIKED_URI)
        resend_at = clock() + RESEND_AFTER
    else:
        rx = library_row_rx(name)
        if not open_from_library(win, rx, sleep=sleep):
            raise LookupError(f"I couldn't find a playlist called {name} in your Spotify "
                              "library.")
    end = clock() + LIST_TIMEOUT
    while clock() < end:
        sleep(0.3)
        _check_stop()
        win = _find_window() or win
        try:
            shown = _shows_list(win, name)
        except Exception:
            log.debug("spotify: page not ready", exc_info=True)
            continue
        if shown:
            return win, shown
        if resend_at is not None and clock() >= resend_at:
            resend_at = None
            _bring_to_front(win)
            sleep(0.3)
            timing.effect()
            os.startfile(LIKED_URI)
            log.info("spotify: Liked Songs didn't open; sent the link again")
    raise LookupError(f"Spotify didn't open your {name}.")


def _find_named(win, kind: str, name: str):
    for c, _ in _descend(win, skip=_SKIP_SUBTREES):
        if c.ControlTypeName == kind and (c.Name or "") == name:
            return c
    return None


def _filter_box(win, sleep, clock):
    """The list page's "Search in playlist" box, opened with its own button if needed."""
    end = clock() + LIST_TIMEOUT
    pressed = False
    while True:
        try:
            box = _find_named(win, "EditControl", _BOX)
            if box is not None:
                return box
            if not pressed:
                button = _find_named(win, "ButtonControl", _BOX)
                if button is not None:
                    timing.effect()
                    button.GetInvokePattern().Invoke()
                    pressed = True
        except Exception:
            log.debug("spotify: page not ready", exc_info=True)
        if clock() >= end:
            raise LookupError("I couldn't find the search box on that Spotify list.")
        _check_stop()
        sleep(0.25)
        win = _find_window() or win


def _list_grid(win, shown: str):
    for c, _ in _descend(win, skip=_SKIP_SUBTREES + ("Related music videos",)):
        if c.ControlTypeName == "DataGridControl" and \
                (c.Name or "").strip().lower() == shown.lower():
            return c
    return None


def _drawn_songs(grid) -> list:
    """(title, artists, play button) for each song row drawn, from the button's name."""
    out = []
    for row in track_rows(grid) if grid is not None else []:
        button = _song_play_button(row)
        m = _ROW_PLAY.match((button.Name or "") if button is not None else "")
        if m:
            out.append((m.group(1), m.group(2), button))
    return out


def _filtered(win, shown: str, box, words: str, sleep, clock):
    """Type `words` into the box, wait for the list to stop changing, return its grid
    (None: nothing matches)."""
    box.GetValuePattern().SetValue(words)
    start, last = clock(), None
    while True:
        sleep(0.25)
        _check_stop()
        try:
            now = tuple((t, a) for t, a, _ in _drawn_songs(_list_grid(win, shown)))
        except Exception:                      # the grid is being re-made (a COM error)
            log.debug("spotify: rows changing", exc_info=True)
            now = None
        waited = clock() - start
        if waited >= FILTER_MAX or (now is not None and now == last and waited >= FILTER_MIN):
            return _list_grid(win, shown)
        last = now


def _press_best(win, shown: str, grid, rate, fits, sleep) -> dict | None:
    """Press Play on the best of the filtered rows that fit (the first of equals), looking
    a few screens down for an exact title. Rows only exist while drawn, so a row found
    further down is scrolled back to before its button is pressed."""
    sp = scroller(grid)
    start = _pct(sp) if sp is not None else 0.0
    best = None                                # (score, title, artists, scroll position)

    def press(title, artists, button):
        if not (button.Name or "").startswith("Pause"):    # "Pause": playing already
            timing.effect()
            button.GetInvokePattern().Invoke()
        sleep(0.3)
        log.info("spotify: played %r by %r from %s", title, artists, shown)
        return {"title": title, "artists": artists}

    try:
        pct = 0.0
        if sp is not None and start > 0:
            sp.SetScrollPercent(-1, 0.0)
            sleep(0.4)
        for _ in range(FILTER_SCREENS):
            grid = _list_grid(win, shown) or grid
            for title, artists, button in _drawn_songs(grid):
                n = rate(title, artists)
                if not fits(n, title):
                    continue
                if n >= 100:
                    return press(title, artists, button)
                if best is None or n > best[0]:
                    best = (n, title, artists, pct)
            if sp is None or pct >= 100.0:
                break
            try:
                view = float(sp.VerticalViewSize)
            except Exception:
                view = 20.0
            pct = min(100.0, pct + max(0.5, view * 0.75))
            sp.SetScrollPercent(-1, pct)
            sleep(0.4)
            _check_stop()
        if best is None:
            return None
        if sp is not None:
            sp.SetScrollPercent(-1, best[3])
            sleep(0.4)
        for title, artists, button in _drawn_songs(_list_grid(win, shown) or grid):
            if (title, artists) == best[1:3]:
                return press(title, artists, button)
        return None
    finally:
        if sp is not None:
            try:
                sp.SetScrollPercent(-1, start)
            except Exception:
                log.debug("spotify: couldn't put the scroll back", exc_info=True)


def play_from_list(list_name: str, song: str, also: str = "", *, known: list | None = None,
                   sleep=time.sleep, clock=time.monotonic) -> dict:
    """Play `song` from his list `list_name` and only from it: all of Spotify is never
    searched. `also`: another spelling (Claude's). `known`: his song and artist names, to
    correct a misheard one. Returns {"title", "artists"}; raises LookupError with a line
    for the box."""
    from . import playlists
    win = _open_window()
    if win is None:
        raise LookupError("Spotify didn't open.")
    win, shown = _show_list(win, list_name, sleep, clock)
    box = _filter_box(win, sleep, clock)
    fixed = playlists.correct(song, known or [])

    # (words to type, must the row also fit the song he named?)
    tries = [(song, False)]
    if " by " in song.lower():
        tries.append((re.split(r"(?i)\s+by\s+(?!.*\s+by\s+)", song, maxsplit=1)[0], False))
    tries += [(also, True), (fixed, True)]
    longest = sorted((w for w in re.findall(r"[\w']+", song) if len(w) >= 4), key=len,
                     reverse=True)[:3]
    tries += [(w, True) for w in longest]
    if len(song) > 4:
        tries.append((song[:4], True))

    done: set[str] = set()
    try:
        for words, must_fit in tries:
            if not words or words.lower() in done:
                continue
            done.add(words.lower())
            grid = _filtered(win, shown, box, words, sleep, clock)
            if grid is None:
                continue                       # nothing matches these words
            # A corrected spelling counts as the song's name too.
            names = [song] + [w for w in (also, words if words == fixed else "") if w]

            def rate(title, artists, names=names):
                return max(playlists.score(w, title, artists) for w in names)

            def fits(n, title, must_fit=must_fit):
                return not must_fit or n >= 45 or playlists.alike(song, title) >= 0.7

            got = _press_best(win, shown, grid, rate, fits, sleep)
            if got:
                return got
    finally:
        try:
            box.GetValuePattern().SetValue("")
        except Exception:
            log.warning("spotify: couldn't clear the playlist's search box", exc_info=True)
    where = "your Liked Songs" if list_name.lower() == "liked songs" \
        else f"your {shown} playlist"
    raise LookupError(f'I couldn\'t find "{song}" in {where}.')
