"""The on-screen island that shows what Jarvis is hearing and doing.

Since 2026-11-17 (owner: "liquid glass ... like a dynamic island, but at the bottom of my
screen ... quite a bit smaller ... purplish gradient ... some animation"): a small glass
pill at the bottom of the screen, drawn by jarvis.island, that springs open and closed
and grows to fit what it shows, like the iPhone's Dynamic Island.

Tk has to run on the main thread. Every public method on Overlay is safe to call from any
other thread: calls are queued and applied on the Tk thread.

The window is a Windows "layered" window updated with UpdateLayeredWindow, so it has real
per-pixel transparency (soft edges, glow and shadow). It never takes keyboard focus and
clicks pass straight through it, so it can't interrupt typing, games or videos.

Screens: each time it appears it picks a screen (by default the one with the window you're
using) and sizes itself for that screen's scaling (the owner has 125% and 100% screens).
"""
from __future__ import annotations

import ctypes
import logging
import math
import queue
import threading
import time
import tkinter as tk
from ctypes import wintypes

import numpy as np

from . import control_tier, timing
from . import keepoff
from .island import THEME_NAMES, Island, State, dots_pill, spring

log = logging.getLogger("jarvis")

user32 = ctypes.windll.user32
gdi32 = ctypes.windll.gdi32

GWL_EXSTYLE = -20
WS_EX_LAYERED = 0x00080000
WS_EX_TRANSPARENT = 0x00000020
WS_EX_TOOLWINDOW = 0x00000080
WS_EX_NOACTIVATE = 0x08000000
WS_EX_APPWINDOW = 0x00040000
SPI_GETWORKAREA = 0x0030
HWND_TOPMOST = wintypes.HWND(-1)
SWP_NOSIZE, SWP_NOMOVE, SWP_NOACTIVATE, SWP_SHOWWINDOW = 0x1, 0x2, 0x10, 0x40
SW_HIDE = 0

user32.GetWindowLongW.restype = ctypes.c_long
user32.GetWindowLongW.argtypes = [wintypes.HWND, ctypes.c_int]
user32.SetWindowLongW.restype = ctypes.c_long
user32.SetWindowLongW.argtypes = [wintypes.HWND, ctypes.c_int, ctypes.c_long]
user32.GetParent.restype = wintypes.HWND
user32.GetParent.argtypes = [wintypes.HWND]
user32.SetWindowPos.argtypes = [wintypes.HWND, wintypes.HWND, ctypes.c_int, ctypes.c_int,
                                ctypes.c_int, ctypes.c_int, ctypes.c_uint]
user32.ShowWindow.argtypes = [wintypes.HWND, ctypes.c_int]
user32.GetForegroundWindow.restype = wintypes.HWND
user32.GetClassNameW.argtypes = [wintypes.HWND, wintypes.LPWSTR, ctypes.c_int]
user32.MonitorFromWindow.restype = wintypes.HMONITOR
user32.MonitorFromWindow.argtypes = [wintypes.HWND, wintypes.DWORD]
user32.MonitorFromPoint.restype = wintypes.HMONITOR
user32.MonitorFromPoint.argtypes = [wintypes.POINT, wintypes.DWORD]
user32.GetMonitorInfoW.argtypes = [wintypes.HMONITOR, ctypes.c_void_p]
user32.GetDC.restype = wintypes.HDC
user32.GetDC.argtypes = [wintypes.HWND]
user32.ReleaseDC.argtypes = [wintypes.HWND, wintypes.HDC]
gdi32.CreateCompatibleDC.restype = wintypes.HDC
gdi32.CreateCompatibleDC.argtypes = [wintypes.HDC]
gdi32.CreateDIBSection.restype = wintypes.HBITMAP
gdi32.SelectObject.restype = wintypes.HGDIOBJ
gdi32.SelectObject.argtypes = [wintypes.HDC, wintypes.HGDIOBJ]
gdi32.DeleteObject.argtypes = [wintypes.HGDIOBJ]
gdi32.DeleteDC.argtypes = [wintypes.HDC]
MONITOR_DEFAULTTOPRIMARY, MONITOR_DEFAULTTONEAREST = 1, 2
# Every GDI / layered-window call gets its real argument types: without them ctypes passes
# 64-bit handles as 32-bit ints and the call fails (2026-11-17: the first live start of
# the island failed with "int too long to convert"; the tests had faked this function).
gdi32.CreateDIBSection.argtypes = [wintypes.HDC, ctypes.c_void_p, wintypes.UINT,
                                   ctypes.POINTER(ctypes.c_void_p), wintypes.HANDLE,
                                   wintypes.DWORD]
gdi32.CreateCompatibleBitmap.restype = wintypes.HBITMAP
gdi32.CreateCompatibleBitmap.argtypes = [wintypes.HDC, ctypes.c_int, ctypes.c_int]
gdi32.BitBlt.argtypes = [wintypes.HDC, ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_int,
                         wintypes.HDC, ctypes.c_int, ctypes.c_int, wintypes.DWORD]
gdi32.GetDIBits.argtypes = [wintypes.HDC, wintypes.HBITMAP, wintypes.UINT, wintypes.UINT,
                            ctypes.c_void_p, ctypes.c_void_p, wintypes.UINT]
user32.UpdateLayeredWindow.argtypes = [wintypes.HWND, wintypes.HDC,
                                       ctypes.POINTER(wintypes.POINT),
                                       ctypes.POINTER(wintypes.SIZE), wintypes.HDC,
                                       ctypes.POINTER(wintypes.POINT), wintypes.DWORD,
                                       ctypes.c_void_p, wintypes.DWORD]
user32.SetWindowDisplayAffinity.argtypes = [wintypes.HWND, wintypes.DWORD]
# The desktop and taskbar: when one of these is "active", use the mouse's screen.
SHELL_CLASSES = {"Progman", "WorkerW", "Shell_TrayWnd", "Shell_SecondaryTrayWnd"}


class _Rect(ctypes.Structure):
    _fields_ = [("left", ctypes.c_long), ("top", ctypes.c_long),
                ("right", ctypes.c_long), ("bottom", ctypes.c_long)]


class _MonitorInfo(ctypes.Structure):
    _fields_ = [("cbSize", wintypes.DWORD), ("rcMonitor", _Rect), ("rcWork", _Rect),
                ("dwFlags", wintypes.DWORD)]


class _BlendFunction(ctypes.Structure):
    _fields_ = [("BlendOp", ctypes.c_ubyte), ("BlendFlags", ctypes.c_ubyte),
                ("SourceConstantAlpha", ctypes.c_ubyte), ("AlphaFormat", ctypes.c_ubyte)]


class _BitmapInfoHeader(ctypes.Structure):
    _fields_ = [("biSize", wintypes.DWORD), ("biWidth", wintypes.LONG),
                ("biHeight", wintypes.LONG), ("biPlanes", wintypes.WORD),
                ("biBitCount", wintypes.WORD), ("biCompression", wintypes.DWORD),
                ("biSizeImage", wintypes.DWORD), ("biXPelsPerMeter", wintypes.LONG),
                ("biYPelsPerMeter", wintypes.LONG), ("biClrUsed", wintypes.DWORD),
                ("biClrImportant", wintypes.DWORD)]


def _enable_dpi_awareness() -> None:
    try:
        ctypes.windll.shcore.SetProcessDpiAwareness(2)  # per-monitor aware
    except Exception:
        try:
            user32.SetProcessDPIAware()
        except Exception:
            pass


def _work_area() -> tuple[int, int, int, int]:
    """Main screen minus the taskbar (fallback when a screen can't be read)."""
    r = _Rect()
    user32.SystemParametersInfoW(SPI_GETWORKAREA, 0, ctypes.byref(r), 0)
    return r.left, r.top, r.right, r.bottom


def _monitor(where: str):
    """The screen to use. "active": the one with the window you're using (if that's the
    desktop or taskbar, the mouse's screen); "mouse": the mouse's screen; "primary": the
    main screen."""
    if where == "active":
        fg = user32.GetForegroundWindow()
        if fg:
            cls = ctypes.create_unicode_buffer(64)
            user32.GetClassNameW(fg, cls, 64)
            if cls.value not in SHELL_CLASSES:
                return user32.MonitorFromWindow(fg, MONITOR_DEFAULTTONEAREST)
        where = "mouse"
    if where == "mouse":
        pt = wintypes.POINT()
        if user32.GetCursorPos(ctypes.byref(pt)):
            return user32.MonitorFromPoint(pt, MONITOR_DEFAULTTONEAREST)
    return user32.MonitorFromPoint(wintypes.POINT(0, 0), MONITOR_DEFAULTTOPRIMARY)


def monitor_area(h) -> tuple[tuple[int, int, int, int], float]:
    """(work area, scale) of one monitor handle."""
    mi = _MonitorInfo()
    mi.cbSize = ctypes.sizeof(mi)
    if not h or not user32.GetMonitorInfoW(h, ctypes.byref(mi)):
        return _work_area(), user32.GetDpiForSystem() / 96.0
    dpi_x, dpi_y = ctypes.c_uint(96), ctypes.c_uint(96)
    try:
        shcore = ctypes.windll.shcore
        shcore.GetDpiForMonitor.argtypes = [wintypes.HMONITOR, ctypes.c_int,
                                            ctypes.POINTER(ctypes.c_uint),
                                            ctypes.POINTER(ctypes.c_uint)]
        shcore.GetDpiForMonitor(h, 0, ctypes.byref(dpi_x), ctypes.byref(dpi_y))
    except Exception:
        pass
    w = mi.rcWork
    return (w.left, w.top, w.right, w.bottom), dpi_x.value / 96.0


_MONITORENUMPROC = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HMONITOR, wintypes.HDC,
                                      ctypes.POINTER(_Rect), wintypes.LPARAM)
# No argtypes on EnumDisplayMonitors: `user32` is shared by the whole app, and pinning our
# callback type here broke control.monitors() (2026-11-28, tests/test_shared_user32.py).


def all_monitors() -> list:
    """Every screen's monitor handle (EnumDisplayMonitors)."""
    found = []

    def cb(h, _dc, _rect, _lp):
        found.append(h)
        return True
    try:
        user32.EnumDisplayMonitors(None, None, _MONITORENUMPROC(cb), 0)
    except Exception:
        log.debug("overlay: couldn't list the screens", exc_info=True)
    return found


class _DotWindows:
    """The real windows for OtherScreens (tests pass a fake)."""

    def __init__(self, root):
        self.root = root
        self.tops = []

    def monitors(self) -> list:
        return all_monitors()

    def area(self, h):
        return monitor_area(h)

    def new_window(self) -> int:
        top = tk.Toplevel(self.root)
        top.withdraw()
        top.overrideredirect(True)
        top.update_idletasks()
        hwnd = user32.GetParent(top.winfo_id())
        make_layered(hwnd)                         # hidden first, then layered
        self.tops.append(top)
        return hwnd

    def capture(self, hwnd, excluded: bool) -> None:
        try:
            user32.SetWindowDisplayAffinity(wintypes.HWND(hwnd), 0x11 if excluded else 0)
        except Exception:
            pass

    def draw(self, hwnd, img, x: int, y: int) -> bool:
        return update_layered(hwnd, img, x, y)

    def show(self, hwnd) -> None:
        user32.SetWindowPos(hwnd, HWND_TOPMOST, 0, 0, 0, 0,
                            SWP_NOMOVE | SWP_NOSIZE | SWP_NOACTIVATE | SWP_SHOWWINDOW)

    def hide(self, hwnd) -> None:
        user32.ShowWindow(hwnd, SW_HIDE)


class OtherScreens:
    """The small "..." pills on the screens the island is NOT on, while it is up (rule 83,
    design note: "If I'm running it on, suppose, monitor 1, the other two monitors
    also show triple dots"). Same place as the island (bottom or top centre), fading with
    it, redrawn about 12 times a second at most."""
    FRAME_S = 0.08

    def __init__(self, world):
        self.world = world
        self.pool: list[int] = []                  # windows made so far, reused
        self.spots: list[tuple[int, float, int, int]] = []    # (hwnd, scale, x, y)
        self.rooms: list[tuple] = []               # the same pills: (width, height, work area)
        self.shown = False
        self._last = None
        self._failed = False

    def open(self, main, theme: str, position: str = "bottom", margin: float = 28,
             excluded: bool = True) -> int:
        """Place a pill on every screen but `main`; returns how many."""
        self.close()
        self.theme = theme
        try:
            others = [h for h in self.world.monitors() if h and h != main]
        except Exception:
            others = []
        for i, h in enumerate(others):
            try:
                (left, top, right, bottom), s = self.world.area(h)
                while len(self.pool) <= i:
                    self.pool.append(self.world.new_window())
                hwnd = self.pool[i]
                self.world.capture(hwnd, excluded)
                w, ph = dots_pill(s, theme).size
                gap = int(margin * 0.6 * s) + round(10 * s)
                x = left + (right - left - w) // 2
                y = top + gap if position == "top" else bottom - gap - ph
                self.spots.append((hwnd, s, x, y))
                self.rooms.append((w, ph, (left, top, right, bottom)))
            except Exception:
                log.warning("overlay: couldn't place the dots on a screen", exc_info=True)
        return len(self.spots)

    def tick(self, t: float, opacity: float, keep=None) -> None:
        """keep: the text box he or Jarvis writes in; a pill steps aside for it."""
        if not self.spots:
            return
        key = (int(t / self.FRAME_S), round(opacity, 2), keep)
        if key == self._last:
            return
        self._last = key
        for (hwnd, s, x, y), (w, ph, area) in zip(self.spots, self.rooms):
            x, y = keepoff.clear_of(x, y, w, ph, keep, area, round(10 * s))
            ok = self.world.draw(hwnd, dots_pill(s, self.theme, t, opacity), x, y)
            if not ok and not self._failed:
                self._failed = True
                log.error("overlay: Windows refused to draw the dots (error %s)", last_error)
        if not self.shown:
            for hwnd, *_ in self.spots:
                self.world.show(hwnd)
            self.shown = True

    def close(self) -> None:
        if self.shown:
            for hwnd, *_ in self.spots:
                try:
                    self.world.hide(hwnd)
                except Exception:
                    pass
        self.spots, self.rooms, self.shown, self._last = [], [], False, None


def screen(where: str = "active") -> tuple[tuple[int, int, int, int], float]:
    """(work area as left, top, right, bottom in real pixels, scale) for the chosen
    screen. The work area leaves out the taskbar; scale is 1.0 at 100%, 1.25 at 125%."""
    return monitor_area(_monitor(where))


def _reset_layered(hwnd) -> None:
    """Layered style off and on again: clears a state in which Windows refuses
    UpdateLayeredWindow on the window (error 87)."""
    style = user32.GetWindowLongW(hwnd, GWL_EXSTYLE)
    user32.SetWindowLongW(hwnd, GWL_EXSTYLE, style & ~WS_EX_LAYERED)
    user32.SetWindowLongW(hwnd, GWL_EXSTYLE, style | WS_EX_LAYERED)


def make_layered(hwnd) -> None:
    """Hide a window and make it a click-through tool window that never takes focus and
    that UpdateLayeredWindow can draw. 2026-11-17: the island never appeared because its
    Tk window was made layered while showing and then hidden; in that order Windows
    refuses every UpdateLayeredWindow (error 87, invalid parameter) and the window stays
    a 1 x 1 pixel. Hidden first, layered from scratch, it works."""
    user32.ShowWindow(hwnd, SW_HIDE)
    style = user32.GetWindowLongW(hwnd, GWL_EXSTYLE)
    style = (style | WS_EX_TRANSPARENT | WS_EX_TOOLWINDOW | WS_EX_NOACTIVATE) & ~WS_EX_APPWINDOW
    user32.SetWindowLongW(hwnd, GWL_EXSTYLE, style & ~WS_EX_LAYERED)
    user32.SetWindowLongW(hwnd, GWL_EXSTYLE, style | WS_EX_LAYERED)


last_error = 0          # Windows' error code of the last failed update_layered
SHAKE_S = 0.5           # the restricted box shakes this long,
SHAKE_PX = 9            # this far each way at first (x the screen's scale),
SHAKE_HZ = 9.0          # this many times a second, dying away
# Written answers (control mode): how long a page stays.
READ_WPM = 200          # reading speed, words a minute
PAGE_MIN_S = 6.0        # a page is never up for less than this
LINGER_S = 4.0          # the last page stays this much longer, then the box fades
CHIPS = {"listening": "Listening", "working": "Working"}
CARD_TITLES = {"step": "Waiting for \u201callowed\u201d",
               "money": "\u20b9 MONEY \u00b7 waiting for \u201callowed\u201d",
               "delete": "DELETE FOR GOOD \u00b7 waiting for \u201callowed\u201d",
               "hand": "Your turn", "stopped": "Stopped.", "expired": "Time ran out"}
ASK_ALLOWED = 'Say "allowed" to do it, or "terminate"'
# money and deleting for good: one word is not enough, `line` ends with what to say
ASK_STOP = 'Or say "terminate"'
SAY = " Say: "
HAND_BACK = "Type it yourself, I'll carry on."
STOPPED_HOLD_S = 1.0    # late calls of the stopped run can't cover "Stopped." this long


def plain_line(text: str) -> str:
    """One line as it is: no line breaks (a name from a page must not forge a second
    line) and no characters that turn the writing round ("exe.pdf")."""
    bad = {*range(0x202a, 0x202f), *range(0x2066, 0x206a), 0x200e, 0x200f, 0x061c}
    return " ".join("".join(c for c in str(text) if ord(c) not in bad).split())


def read_seconds(words: int) -> float:
    return max(PAGE_MIN_S, words * 60.0 / READ_WPM)


class _Answer:
    """The answer or question in the box (kept after it fades, so "more" brings it back)."""

    def __init__(self, text: str, choices: tuple = (), question: bool = False,
                 timeout: float | None = None):
        self.text, self.choices, self.question = text, choices, question
        self.card = ""          # "step" / "money" / "delete" / "hand" / "stopped" / "expired"
        self.ask = ""           # a card's second line
        self.seconds = 0.0      # a permission's time to live
        self.page = 0
        self.held = False
        self.chip = ""          # "Listening" / "Working"
        self.hint = ""          # control(..., hint): stays until changed
        self.note = ""          # what else was said meanwhile (heard words, a message)
        self.note_red = False
        now = time.monotonic()
        self.page_t0 = self.fed = now
        self.until = now + timeout if timeout else None      # a question's time limit
        self.floor_w = 0
        self.floor_h: dict = {}




def shake_dx(dt: float, scale: float = 1.0) -> int:
    """Sideways offset dt seconds into the shake (0 outside it), like shaking a head."""
    if dt < 0 or dt >= SHAKE_S:
        return 0
    return round(SHAKE_PX * scale * math.sin(2 * math.pi * SHAKE_HZ * dt)
                 * (1 - dt / SHAKE_S))


def update_layered(hwnd, img, x: int, y: int) -> bool:
    """Put an RGBA image on a layered window at (x, y), with per-pixel alpha. False if
    Windows refused it (the error code is in `last_error`); one retry after resetting
    the layered style first. Check the result: a refused call raises nothing."""
    global last_error
    w, h = img.size
    arr = np.asarray(img, np.uint8)
    a = arr[..., 3:4].astype(np.uint16)
    bgr = (arr[..., 2::-1].astype(np.uint16) * a // 255).astype(np.uint8)   # premultiplied
    bgra = np.ascontiguousarray(np.concatenate([bgr, arr[..., 3:4]], axis=2))
    screen_dc = user32.GetDC(None)
    mem = gdi32.CreateCompatibleDC(screen_dc)
    bmi = _BitmapInfoHeader(ctypes.sizeof(_BitmapInfoHeader), w, -h, 1, 32, 0, 0, 0, 0, 0, 0)
    bits = ctypes.c_void_p()
    bmp = gdi32.CreateDIBSection(mem, ctypes.byref(bmi), 0, ctypes.byref(bits), None, 0)
    try:
        ctypes.memmove(bits, bgra.ctypes.data, w * h * 4)
        old = gdi32.SelectObject(mem, bmp)
        size = wintypes.SIZE(w, h)
        src = wintypes.POINT(0, 0)
        dst = wintypes.POINT(x, y)
        blend = _BlendFunction(0, 0, 255, 1)                  # AC_SRC_OVER, AC_SRC_ALPHA

        def draw() -> bool:
            return bool(user32.UpdateLayeredWindow(
                wintypes.HWND(hwnd), screen_dc, ctypes.byref(dst), ctypes.byref(size), mem,
                ctypes.byref(src), 0, ctypes.byref(blend), 2))                  # ULW_ALPHA
        ok = draw()
        if not ok:
            last_error = ctypes.windll.kernel32.GetLastError()
            _reset_layered(hwnd)
            ok = draw()
        gdi32.SelectObject(mem, old)
        return ok
    finally:
        gdi32.DeleteObject(bmp)
        gdi32.DeleteDC(mem)
        user32.ReleaseDC(None, screen_dc)


def _settings_file():
    from .config import DATA_DIR
    return DATA_DIR / "settings.json"


def _saved_theme(cfg: dict) -> str:
    import json
    try:
        name = json.loads(_settings_file().read_text(encoding="utf-8")).get("theme")
    except Exception:
        name = None
    if not isinstance(name, str):
        name = None
    name = name or cfg.get("theme", "glass")
    return name if name in THEME_NAMES else "glass"


def _save_theme(name: str) -> None:
    """Remember the theme in data/settings.json. A broken file (not JSON, not an object)
    starts again from the defaults instead of blocking every later save (stress test
    2026-11-18: once it was corrupt, "switch theme" was never remembered again); the
    broken one is kept as settings.json.bad."""
    import json
    import logging
    log = logging.getLogger("jarvis")
    try:
        f = _settings_file()
        data = {}
        if f.exists():
            try:
                data = json.loads(f.read_text(encoding="utf-8"))
            except Exception:
                data = None
            if not isinstance(data, dict):
                log.warning("settings: %s isn't readable; starting it again", f.name)
                try:
                    f.replace(f.with_name(f.name + ".bad"))
                except OSError:
                    pass
                data = {}
        data["theme"] = name
        f.parent.mkdir(parents=True, exist_ok=True)
        f.write_text(json.dumps(data), encoding="utf-8")
    except Exception:
        log.warning("settings: couldn't save the theme", exc_info=True)


class Overlay:
    FAST_MS, SLOW_MS = 16, 42        # frame time while morphing / while settled (~24 fps)
    boxes = 0                        # goes up when the box changes (Jarvis.held_by)

    def __init__(self, cfg: dict):
        _enable_dpi_awareness()
        self.cfg = cfg
        # A call is on (set by the app): the box shows in screen shares (_capture_mode).
        self.in_call = None
        self._q: queue.Queue = queue.Queue()
        self._hwnd_cache = None
        self._visible = False
        self._hiding: threading.Event | None = None
        self._level = 0.0            # mic level 0..1, written from the audio thread
        self.st = State()
        self.island: Island | None = None
        self.theme = _saved_theme(cfg)
        self.work, self.s = (0, 0, 1920, 1040), 1.0
        self._fit_key = None
        # Spring state: current size (w, h) and speeds; opacity.
        self._w = self._h = 0.0
        self._vw = self._vh = 0.0
        self._op, self._op_target = 0.0, 0.0
        self._shimmer_at = -10.0
        self._shake_at = -10.0                   # the restricted box's shake (shake_dx)
        self._page_t0 = 0.0                      # when the current text appeared (paging)
        self._dark = True             # dark text on the light glass, until it reads dark
        self._t0 = time.monotonic()
        self.rect = (0, 0, 0, 0)     # last on-screen island position, physical pixels
        self.width = 0

        root = self.root = tk.Tk()
        root.withdraw()
        root.overrideredirect(True)
        root.attributes("-topmost", True)
        root.geometry("1x1+0+0")
        self._fit(*screen(self._where()))
        root.deiconify()
        root.update_idletasks()
        self._hwnd()                 # hides it and makes it layered (in that order)
        self._drawn = False          # first frame logged once
        self._refused = False        # Windows refused to draw it (logged once)

        # Other Tk callbacks: pythonw has no console, so their errors went nowhere.
        root.report_callback_exception = lambda *err: log.error("a box callback failed",
                                                                exc_info=err)
        root.after(20, self._poll)
        root.after(self.SLOW_MS, self._tick)

    # ---- public API, safe from any thread ---------------------------------

    def _put(self, name: str, args: tuple) -> None:
        """Queue a box change with its text masked now (jarvis.redact), while the caller's
        run still holds its words: drawn up to 20 ms later, a word held for that run only
        could be released by then (join check finding N6). _poll_once masks again."""
        from .redact import mask
        if name != "control":            # that one sits beside the box that's up
            self.boxes += 1
        self._q.put((name, tuple(mask(a) if isinstance(a, str) else a for a in args)))

    def listening(self, prompt: str | None = None) -> None:
        """Start listening; `prompt` (e.g. Jarvis's question) stays until words arrive."""
        self._put("listening", (prompt,))

    def partial(self, text: str) -> None:
        self._put("partial", (text,))

    def thinking(self, text: str | None = None) -> None:
        self._put("thinking", (text,))

    def final(self, text: str, action: str | None = None) -> None:
        self._put("final", (text, action))

    def working(self, status: str = "Working on it", text: str | None = None) -> None:
        """An action is running: keep showing that (design note: "it has to keep
        showing me that it's thinking about it or working on it")."""
        self._put("working", (status, text))

    def message(self, text: str, status: str = "Jarvis", error: bool = False,
                full: bool = False) -> None:
        """full: every line shown (a long answer to read), not cut after three."""
        self._put("message", (text, status, error, full))

    def restricted(self, text: str, status: str = "Restricted") -> None:
        """A request Jarvis refuses: red, with a short shake (design note: "it
        should show red-colored restricted text on the box, and it should shake a little
        bit and then disappear"). The caller hides it."""
        self._put("restricted", (text, status))

    def prompt(self, text: str, status: str, note: str | None = None) -> None:
        """Ask the user to say something; the orb follows the mic level."""
        self._put("prompt", (text, status, note))

    def level(self, value: float) -> None:
        self._level = max(0.0, min(1.0, value))

    def identify(self, monitors: list[dict], seconds: float = 4.0) -> None:
        """Show each screen's number in the middle of that screen ("which monitor is
        which", design note). monitors: control.monitors()."""
        self._q.put(("identify", (monitors, seconds)))

    def set_theme(self, name: str) -> str:
        """"glass", "sui" or "next"; remembered across restarts. Returns the new theme."""
        if name in THEME_NAMES:
            new = name
        else:                                    # "next": the other one
            new = THEME_NAMES[(THEME_NAMES.index(self.theme) + 1) % len(THEME_NAMES)]
        self._q.put(("theme", (new,)))
        _save_theme(new)
        return new

    _steady = None           # control mode: the small box shown while nothing else is
    _steady_up = False

    def steady(self, text: str | None) -> None:
        """Control mode is on: a small box stays whenever the box would be hidden, so it is
        always plain that Jarvis listens. None: as before."""
        self._put("steady", (text,))

    # ---- written answers, questions, control mode's state (2026-12-22) ------------

    def answer(self, text: str) -> None:
        """A written answer to read: comfortable lines, paragraphs, "1." / "-" lists and
        **bold**; never cut, in pages ("1 of 2") if long. It stays for its reading time
        and then fades, unless held. A later listening() / working() / message() goes
        inside its box instead of replacing it."""
        self._put("answer", (text,))

    def answer_add(self, piece: str) -> None:
        """The next piece of an answer that is still arriving (the first one opens it)."""
        self._q.put(("answer_add", (piece,)))     # masked once joined, not by piece

    def answer_next(self) -> None:
        """"More": the next page (brings a faded answer back)."""
        self._put("answer_turn", (1,))

    def answer_back(self) -> None:
        self._put("answer_turn", (-1,))

    def hold(self) -> None:
        """Keep the answer up: no page turning, no fading, until clear() or a new one."""
        self._put("hold", ())

    def question(self, text: str, choices=(), timeout: float | None = None) -> None:
        """"Jarvis asks": stays until clear(), a new answer / question, or `timeout` s."""
        from .redact import mask
        self._put("question", (text, tuple(mask(str(c)) for c in choices), timeout))

    def permission(self, line: str, money: bool = False, for_good: bool = False,
                   seconds: float = 60) -> None:
        """A step waiting for "allowed": `line` says exactly what will happen, shown
        whole, with how to answer and a countdown; money and deleting for good look
        different. Only another card, answer or question, or clear(), takes it away;
        after `seconds` it says it was not done."""
        self._put("card", ("delete" if for_good else "money" if money else "step",
                           line, ASK_STOP if money or for_good else ASK_ALLOWED.replace("allowed", control_tier.ask_word(), 1),
                           float(seconds)))

    def hand_over(self, what: str = "") -> None:
        """His turn (a password, a code, a CAPTCHA); stays until clear() or the next
        card or answer."""
        self._put("card", ("hand", what, HAND_BACK, 0.0))

    def stopped(self, done: str = "", not_done: str = "") -> None:
        """"Stopped.": whole in the very next frame, over anything, no animation."""
        if done and not_done:
            done, not_done = "Done: " + done, "Not done: " + not_done
        self._q.put(("stopped", (done, not_done)))

    def control(self, state: str | None, hint: str = "") -> None:
        """Control mode's quiet state: "listening", "working" or None, and a one-line
        hint. Beside an answer if one is up, else a small box; (None, "") closes it."""
        self._put("control", (state, hint))

    def clear(self) -> threading.Event:
        """Close the answer, question and control state (a steady box comes back)."""
        done = threading.Event()
        self._q.put(("clear", (done,)))
        return done

    def hide(self) -> threading.Event:
        self.boxes += 1
        done = threading.Event()
        self._q.put(("hide", (done,)))
        return done

    def call(self, fn) -> None:
        """Run fn(root) on the Tk thread: another module's small window (jarvis.passwords)."""
        self._q.put(("call", (fn,)))

    _kept_out = False          # out_of_pictures: nothing puts the box back into captures

    def out_of_pictures(self, on: bool) -> threading.Event:
        """True: the box and the other screens' dots stay on screen but out of screen
        captures, also during a call (jarvis.showclaude, 2026-12-25); set once they are.
        False: back to what shows_in_shares says."""
        done = threading.Event()

        def work(_root) -> None:
            dots = getattr(self, "_dots", None)
            pills = [s[0] for s in dots.spots] if dots is not None else []
            self._kept_out = on
            if on:
                ok = True
                for h in [self._hwnd(), *pills]:
                    ok = bool(user32.SetWindowDisplayAffinity(wintypes.HWND(h), 0x11)) and ok
                self._capture_set = None              # so the next look sets it again
                if ok:
                    done.set()
            else:
                self._capture_mode()
                for h in pills:
                    dots.world.capture(h, self._live)
                done.set()
        self.call(work)
        return done

    def close(self) -> None:
        self._q.put(("close", ()))

    def run(self) -> None:
        self.root.mainloop()

    # ---- Tk-thread internals ----------------------------------------------

    def _hwnd(self):
        if self._hwnd_cache is None:
            self.root.update_idletasks()
            hwnd = user32.GetParent(self.root.winfo_id())
            make_layered(hwnd)
            self._hwnd_cache = hwnd
            # Live glass: Jarvis reads what's behind the island each frame to blur and
            # bend it. Keeping the island itself out of screen captures makes that work
            # (and keeps it out of the eyes' screenshots). Side effect: it doesn't show
            # in screenshots or recordings. `overlay.live_glass = false` turns this off.
            self._live = False
            if self.cfg.get("live_glass", True):
                try:
                    self._live = bool(user32.SetWindowDisplayAffinity(
                        wintypes.HWND(hwnd), 0x11))                 # WDA_EXCLUDEFROMCAPTURE
                except Exception:
                    self._live = False
            import logging
            logging.getLogger("jarvis").info("island: theme %s, live glass %s", self.theme,
                                             "on" if self._live else "off")
        return self._hwnd_cache

    def shows_in_shares(self) -> bool:
        """Should the box show in screen shares and recordings this time? `overlay
        in_screen_shares`: "calls" (default: while a call has the mic, Meet or Zoom),
        "always" or "never" (design note 19:2x: "make it so that it's visible on
        Google Meets or Zoom Meets"; it was always kept out of captures for live glass)."""
        mode = str(self.cfg.get("in_screen_shares", "calls")).lower()
        if mode in ("always", "never"):
            return mode == "always"
        try:
            return bool(self.in_call and self.in_call())
        except Exception:
            return False

    def _capture_mode(self) -> None:
        """Each time the box appears: in captures (no live glass, which reads the screen
        and would see itself) or out of them with live glass, as shows_in_shares says."""
        hwnd = self._hwnd()
        if self._kept_out:
            return
        live = bool(self.cfg.get("live_glass", True)) and not self.shows_in_shares()
        if live == getattr(self, "_live", False) and \
                getattr(self, "_capture_set", None) is not None:
            return
        try:
            ok = bool(user32.SetWindowDisplayAffinity(wintypes.HWND(hwnd),
                                                      0x11 if live else 0))
        except Exception:
            ok = False
        self._live = live and ok
        if getattr(self, "_capture_set", None) != self._live:
            import logging
            logging.getLogger("jarvis").info(
                "island: %s", "out of screen captures, live glass" if self._live else
                "shows in screen shares (a call is on), plain glass")
        self._capture_set = self._live

    _poll_failed: frozenset = frozenset()    # kinds of failure already logged

    def _poll(self) -> None:
        """The next look is always booked: one bad update froze the box for good, without
        a word in the log (found 25 Dec 2026)."""
        try:
            self._poll_once()
        except Exception as e:
            kind = f"{type(e).__name__}: {e}"[:200]
            if kind not in self._poll_failed and len(self._poll_failed) < 50:
                self._poll_failed |= {kind}
                log.exception("a change to the box failed; the box goes on")
        finally:
            self.root.after(20, self._poll)

    def _poll_once(self) -> None:
        try:
            while True:
                name, args = self._q.get_nowait()
                # A password typed from Telegram is never drawn (jarvis.redact: dots).
                from .redact import mask
                args = tuple(mask(a) if isinstance(a, str) else a for a in args)
                getattr(self, "_do_" + name)(*args)
        except queue.Empty:
            pass

    def _where(self) -> str:
        return str(self.cfg.get("screen", "active")).lower()

    def _fit(self, work: tuple[int, int, int, int], scale: float) -> None:
        """Size the island for one screen: its scaling (100%, 125%...) and its width."""
        if (work, scale) == self._fit_key:
            return
        self._fit_key = (work, scale)
        self.work, self.s = work, scale
        self.margin = int(float(self.cfg.get("margin", 28)) * 0.6 * scale)
        # Long text grows to 90% of THIS screen's width (its own pixels), then taller
        # (design note): the island gets the screen's size, not just a cap.
        self.island = Island(scale, max_w=work[2] - work[0] - 2 * self.margin,
                             theme=self.theme, screen_w=work[2] - work[0],
                             screen_h=work[3] - work[1])

    def _target(self) -> tuple[int, int]:
        isl = self.island
        if self.st.mode == "answer":
            return self._answer_target(isl)
        lay = isl.layout(self.st)
        if lay.pages > 1:                         # last resort only: page through the text
            page = int((time.monotonic() - self._page_t0) / isl.PAGE_S)
            lay = isl.layout(self.st, page)
        self._layout = lay
        self._layout = lay
        return lay.w, lay.h

    def _set(self, **kw) -> None:
        if self._steady_up:
            self._steady_up = False
            self._fit(*screen(self._where()))    # it has been up for long: his screen now
        kw.setdefault("restricted", False)       # red only for the restricted message
        kw.setdefault("full", False)             # every line only for a full message
        if kw.get("text", self.st.text) != self.st.text:
            self._page_t0 = time.monotonic()      # new words start on their first page
        for k, v in kw.items():
            setattr(self.st, k, v)
        if not self._visible or self._hiding is not None:
            self._show()
        timing.shown(self.st.mode)

    def _show(self) -> None:
        if self._hiding is not None:              # came back while fading out
            self._hiding.set()
            self._hiding = None
        if not self._visible:
            self._capture_mode()
            # Pick the screen each time it appears (not while it's up, so it never jumps
            # mid-command when Jarvis brings Brave forward on another screen).
            self._mon = _monitor(self._where())
            self._fit(*screen(self._where()))
            self._watch_text_box(True)
            self._dots_open()
            tw, th = self._target()
            # Springs open from a small pill, like the Dynamic Island.
            self._w, self._h = tw * 0.55, self.island.h0 * 0.8
            self._vw = self._vh = 0.0
            self._op = 0.0
            user32.SetWindowPos(self._hwnd(), HWND_TOPMOST, 0, 0, 0, 0,
                                SWP_NOMOVE | SWP_NOSIZE | SWP_NOACTIVATE)
            self._render()
            user32.SetWindowPos(self._hwnd(), HWND_TOPMOST, 0, 0, 0, 0,
                                SWP_NOMOVE | SWP_NOSIZE | SWP_NOACTIVATE | SWP_SHOWWINDOW)
            self._visible = True
        self._op_target = float(self.cfg.get("opacity", 1.0))

    def _do_listening(self, prompt: str | None = None) -> None:
        if self._next_order():
            return
        if self._answer_up:
            return self._aside(chip="Listening", note=prompt or "")
        self._set(mode="listening", status="Listening for your answer" if prompt else "Listening",
                  text=prompt or "", action="", error=False, dim_text=bool(prompt))

    def _do_partial(self, text: str) -> None:
        if self._next_order():
            return
        if self._answer_up:
            return self._aside(note=text or "")
        if self.st.mode not in ("listening", "thinking") or not self._visible:
            return
        self.st.text, self.st.dim_text = text or "", True

    def _do_thinking(self, text: str | None) -> None:
        if self._next_order():
            return
        if self._answer_up:
            return self._aside(chip="Working", note=text or "")
        kw = {"mode": "thinking", "status": "Working on it", "dim_text": False, "action": "",
              "error": False}
        if text:
            kw["text"] = text
        self._set(**kw)

    def _do_working(self, status: str, text: str | None) -> None:
        if self._next_order():
            return
        if self._answer_up:
            return self._aside(chip="Working",
                               note=text or ("" if status == "Working on it" else status))
        kw = {"mode": "thinking", "status": status, "action": "", "error": False,
              "dim_text": False}
        if text:
            kw["text"] = text
        self._set(**kw)

    def _do_final(self, text: str, action: str | None) -> None:
        if self._next_order():
            return
        if self._answer_up:
            return self._aside(chip="", note=action or text)
        self._set(mode="done", status="Got it", text=text, action=action or "", error=False,
                  dim_text=False)
        self._shimmer_at = time.monotonic()

    def _do_message(self, text: str, status: str, error: bool, full: bool = False) -> None:
        if self._answer_up:
            if self._ans.card or (not full and len(text) <= 200):     # a short word: under the answer
                return self._aside(chip="", note=text, red=error)
            self._answer_up = False               # a long reply takes the box
        self._set(mode="message", status=status, text=text, action="", error=error,
                  dim_text=False, full=full)
        self._shimmer_at = time.monotonic()

    def _do_restricted(self, text: str, status: str) -> None:
        if self._answer_up:
            self._shake_at = time.monotonic()
            return self._aside(chip="", note=text, red=True)
        self._set(mode="message", status=status, text=text, action="", error=True,
                  dim_text=False, restricted=True)
        self._shimmer_at = self._shake_at = time.monotonic()

    def _do_prompt(self, text: str, status: str, note: str | None) -> None:
        if self._answer_up:
            return self._aside(chip="Listening", note=" ".join(x for x in (text, note) if x))
        self._set(mode="listening", status=status, text=text, action=note or "",
                  error=False, dim_text=False)

    def _do_steady(self, text: str | None) -> None:
        was, self._steady = self._steady_up, text
        if text and (was or not self._visible or self._hiding is not None):
            self._show_steady()
        elif not text and was:
            self._steady_up = False
            self._do_hide(threading.Event())

    def _show_steady(self) -> None:
        self._set(mode="message", status="Control mode", text=self._steady, action="",
                  error=False, dim_text=True)
        self._steady_up = True

    def _do_hide(self, done: threading.Event) -> None:
        if self._answer_up:                      # an answer outlives the action that hid it
            self._aside(chip="", note="")
            done.set()
            return
        self._control_up = False
        if self._steady:
            if not self._steady_up:
                self._show_steady()
            done.set()
            return
        if not self._visible:
            done.set()
            return
        if self._hiding is not None:
            self._hiding.set()
        self._hiding = done
        self._op_target = 0.0

    # ---- answers (Tk thread) -------------------------------------------------------

    _ans: _Answer | None = None
    _answer_up = False                # it is what the box shows now
    _control_up = False               # the small control box is what the box shows now

    def _do_answer(self, text: str) -> None:
        if text.startswith("Stopped."):          # the stop's report: at once, over anything
            return self._do_stopped(text[len("Stopped."):].strip(), "")
        self._open_answer(_Answer(text))

    def _do_answer_add(self, piece: str) -> None:
        from .redact import mask
        a = self._ans
        if a is not None and a.card and self._answer_up:
            return                               # a late stream must not cover a card
        if a is None or a.question or a.card:
            return self._open_answer(_Answer(mask(piece)))
        a.text = mask(a.text + piece)
        a.fed = time.monotonic()
        if not self._answer_up:                  # it faded during a long gap: back, same page
            a.page_t0 = a.fed
            self._answer_show()
        else:
            self._answer_refresh()

    def _do_question(self, text: str, choices: tuple, timeout: float | None) -> None:
        self._open_answer(_Answer(text, choices, question=True, timeout=timeout))

    def _do_card(self, kind: str, text: str, ask: str, seconds: float) -> None:
        text = plain_line(text)
        if ask == ASK_STOP:                      # what to say goes on its own line
            head, say, words = text.rpartition(SAY)     # the last one is the core's
            if say:
                text = head + "\n" + say.lstrip() + words
        a = _Answer(text)
        a.card, a.ask, a.seconds = kind, ask, seconds
        if seconds:
            a.until = a.page_t0 + seconds
        self._open_answer(a)
        self._instant()

    def _do_stopped(self, done: str, not_done: str) -> None:
        a = _Answer("\n".join(plain_line(x) for x in (done, not_done) if x))
        a.card = "stopped"
        self._open_answer(a)
        self._instant()

    def _instant(self) -> None:
        """This frame shows the whole card: no spring, no fade."""
        self._hiding, was = None, self._hiding
        if was is not None:
            was.set()
        self._shake_at = self._shimmer_at = -10.0
        self._w, self._h = self._target()
        self._vw = self._vh = 0.0
        self._op = self._op_target = float(self.cfg.get("opacity", 1.0))
        self._render()

    def _card_just_stopped(self) -> bool:
        a = self._ans
        return bool(self._answer_up and a.card == "stopped"
                    and time.monotonic() - a.page_t0 < STOPPED_HOLD_S)

    def _next_order(self) -> bool:
        """"Stopped." gives way to what comes next, but not to the stopped run's late
        calls. True: this call is to be ignored."""
        a = self._ans
        if not (self._answer_up and a.card in ("stopped", "expired")):
            return False
        if self._card_just_stopped():
            return True
        self._answer_up = False
        return False

    def _open_answer(self, a: _Answer) -> None:
        old = self._ans
        if old is not None and self._answer_up and not old.card:
            a.hint = old.hint
        self._ans = a
        self._answer_show()

    def _answer_show(self) -> None:
        if self._steady_up or self._control_up:
            self._steady_up = self._control_up = False
            self._mon = _monitor(self._where())
            self._fit(*screen(self._where()))    # up for long: his screen now
        self._answer_up = True
        a = self._ans
        status = CARD_TITLES[a.card] if a.card else "Jarvis asks" if a.question else "Jarvis"
        self.st = State("answer", status, extra=self._answer_extra())
        if not self._visible or self._hiding is not None:
            self._show()
        timing.shown(self.st.mode)

    def _answer_extra(self) -> dict:
        a = self._ans
        note = "  ".join(x for x in (a.note, a.hint) if x)
        if a.card:
            left = max(0.0, a.until - time.monotonic()) if a.seconds and a.until else None
            return {"card": a.card, "text": a.text, "ask": a.ask, "note": note,
                    "note_red": a.note_red,
                    "secs": None if left is None else math.ceil(left - 1e-6),
                    "frac": None if left is None else round(left / a.seconds, 3)}
        return {"text": a.text or "\u2026", "choices": a.choices, "question": a.question,
                "chip": a.chip, "note": note, "note_red": a.note_red,
                "floor_w": a.floor_w, "floor_h": a.floor_h.get(a.page, 0)}

    def _answer_refresh(self) -> None:
        self.st.extra = self._answer_extra()

    def _answer_target(self, isl) -> tuple[int, int]:
        lay = isl.layout(self.st, self._ans.page if self._ans else 0)
        a = self._ans
        if a is not None and self._answer_up:    # it only grows while you read it
            a.page = lay.page
            a.floor_w = max(a.floor_w, lay.w)
            a.floor_h[a.page] = max(a.floor_h.get(a.page, 0), lay.h)
        self._layout = lay
        return lay.w, lay.h

    def _aside(self, chip: str | None = None, note: str | None = None,
               red: bool = False) -> None:
        """Something happened while an answer is up: show it in the box, keep the answer."""
        a = self._ans
        if chip is not None:
            a.chip = chip
        if note is not None:
            if a.note and not note:              # the foot goes: the box may shrink again
                a.floor_h.clear()
            a.note, a.note_red = note, red
        self._answer_refresh()

    def _do_control(self, state: str | None, hint: str) -> None:
        chip = CHIPS.get(state or "", "")
        if self._answer_up:
            if self._ans.hint and not hint:
                self._ans.floor_h.clear()
            self._ans.hint = hint
            return self._aside(chip=chip)
        if not chip and not hint:
            if self._control_up:
                self._do_hide(threading.Event())
            return
        self._set(mode="thinking" if state == "working" else "message",
                  status="Control mode" if chip else "Jarvis",
                  text=hint or chip, action="", error=False, dim_text=not hint)
        self._control_up = True

    def _do_answer_turn(self, step: int) -> None:
        a = self._ans
        if a is None or a.card:                  # "more" never revives a dead request
            return
        a.page_t0 = a.fed = time.monotonic()
        if not self._answer_up:
            self._answer_show()                  # builds the layout: the pages are known
        lay = self.island.layout(self.st, a.page)
        a.page = max(0, min(lay.pages - 1, lay.page + step))
        self._answer_refresh()

    def _do_hold(self) -> None:
        a = self._ans
        if a is None or a.card:
            return
        a.held, a.until = True, None
        if not self._answer_up:
            self._answer_show()

    def _do_clear(self, done: threading.Event) -> None:
        self._ans = None
        was = self._answer_up or self._control_up
        self._answer_up = self._control_up = False
        if was:
            self._do_hide(done)
        else:
            done.set()

    def _answer_tick(self, now: float) -> None:
        """Turn the page when it has been read; fade after the last one."""
        a = self._ans
        if not self._answer_up or a is None or a.held:
            return
        if a.card:
            return self._card_tick(a, now)
        if a.question:
            if a.until is not None and now >= a.until:
                return self._answer_fade()
        lay = self.island.layout(self.st, a.page)
        read = read_seconds(lay.words)
        if a.page < lay.pages - 1:
            if now - a.page_t0 >= read:
                a.page, a.page_t0 = a.page + 1, now
                self._answer_refresh()
        elif a.question:
            if lay.pages > 1 and now - a.page_t0 >= read:      # round again, until answered
                a.page, a.page_t0 = 0, now
                self._answer_refresh()
        elif now >= max(a.page_t0 + read, a.fed) + LINGER_S:
            self._answer_fade()

    def _card_tick(self, a: _Answer, now: float) -> None:
        if a.card == "hand":
            return
        if a.seconds:                            # waiting for "allowed"
            if now < a.until:
                return self._answer_refresh()
            line = "Not done: " + a.text.split("\n")[0]
            a.card, a.text, a.ask, a.seconds = "expired", line, "", 0.0
            a.note, a.page_t0, a.until = "", now, None
            self.st.status = CARD_TITLES["expired"]
            return self._answer_refresh()
        if now - a.page_t0 >= read_seconds(len(a.text.split())):
            self._answer_fade()

    def _answer_fade(self) -> None:
        self._answer_up = False
        self._do_hide(threading.Event())

    def _do_theme(self, name: str) -> None:
        self.theme = name
        self._fit_key = None                     # rebuilt for the new look
        if self._visible:
            self._fit(self.work, self.s)         # same screen while it's up
        else:
            self._fit(*screen(self._where()))

    def _do_call(self, fn) -> None:
        try:
            fn(self.root)
        except Exception as e:                   # never the text: a password may be in it
            import logging
            logging.getLogger("jarvis").error("a window didn't open (%s)", type(e).__name__)

    def _do_close(self) -> None:
        self.root.quit()

    def _do_identify(self, monitors: list[dict], seconds: float) -> None:
        self._clear_badges()
        self._badges = []
        for m in monitors:
            try:
                _work, s = monitor_area(m["handle"])
                isl = Island(s * 1.6, theme=self.theme)
                st = State("done", (m.get("name") or "").capitalize(), f"Screen {m['number']}")
                lay = isl.layout(st)
                img = isl.frame(st, lay.w, lay.h, t=time.monotonic() - self._t0, lay=lay)
                top = tk.Toplevel(self.root)
                top.withdraw()
                top.overrideredirect(True)
                top.update_idletasks()               # its top-level window exists now
                hwnd = user32.GetParent(top.winfo_id())
                make_layered(hwnd)                    # hidden first, then layered
                left, top_, right, bottom = m["rect"]
                x = left + (right - left - img.width) // 2
                y = top_ + (bottom - top_ - img.height) // 2
                if not update_layered(hwnd, img, x, y):
                    raise OSError(f"Windows refused to draw it (error {last_error})")
                user32.SetWindowPos(hwnd, HWND_TOPMOST, 0, 0, 0, 0,
                                    SWP_NOMOVE | SWP_NOSIZE | SWP_NOACTIVATE | SWP_SHOWWINDOW)
                self._badges.append(top)
            except Exception:
                import logging
                logging.getLogger("jarvis").exception("couldn't show screen %s", m.get("number"))
        self.root.after(int(seconds * 1000), self._clear_badges)

    def _clear_badges(self) -> None:
        for b in getattr(self, "_badges", []):
            try:
                b.destroy()
            except Exception:
                pass
        self._badges = []

    # ---- animation ----------------------------------------------------------------

    def _render(self) -> None:
        isl = self.island
        # The spring overshoots a little: never past the screen (2026-11-18, long text).
        w = min(max(isl.h0, round(self._w)), self.work[2] - self.work[0] - 2 * isl.pad)
        h = min(max(round(isl.h0 * 0.6), round(self._h)),
                self.work[3] - self.work[1] - 2 * isl.pad)
        t = time.monotonic() - self._t0
        sh = (time.monotonic() - self._shimmer_at) / 0.7
        self.st.level += (self._level - self.st.level) * 0.35
        p, m = isl.pad, isl.margin
        left, top, right, bottom = self.work
        fw, fh = w + 2 * p, h + 2 * p
        x = left + (right - left - fw) // 2 + shake_dx(time.monotonic() - self._shake_at,
                                                       self.s)
        y = (top + self.margin - p if self.cfg.get("position") == "top"
             else bottom - self.margin - fh + p)
        cx, cy = keepoff.clear_of(x + p, y + p, w, h, self._text_box(), self.work, round(12 * self.s))
        x, y = cx - p, cy - p
        behind = None
        if getattr(self, "_live", False) and self.theme == "glass":   # Sui is solid
            try:
                from PIL import Image

                from .eyes import capture
                behind = Image.fromarray(capture((x + p - m, y + p - m,
                                                  x + p + w + m, y + p + h + m)))
            except Exception:
                behind = None
        img = isl.frame(self.st, w, h, t, opacity=self._op,
                        shimmer=sh if 0 <= sh <= 1 else -1, lay=self._layout,
                        backdrop=behind, dark_text=self._dark)
        # Text colour follows the glass, with a margin so it doesn't flicker over video.
        lum = getattr(isl, "last_luminance", 0.7)
        if self._dark and lum < 0.50:
            self._dark = False
        elif not self._dark and lum > 0.62:
            self._dark = True
        ok = update_layered(self._hwnd(), img, x, y)
        import logging
        if not ok and not self._refused:          # once, not every frame
            logging.getLogger("jarvis").error(
                "island: Windows refused to draw it (error %s); it can't be seen", last_error)
        elif ok and not self._drawn:
            logging.getLogger("jarvis").info("island: first frame drawn at (%d, %d), %d x %d",
                                             x, y, img.width, img.height)
            self._drawn = True
        self._refused = not ok
        self.rect = (x + p, y + p, w, h)
        self.width = w

    def _tick(self) -> None:
        delay = self._tick_once()
        self.root.after(delay if self._visible else 120, self._tick)

    def _tick_once(self) -> int:
        """One animation step; returns how long to wait for the next one (ms)."""
        delay = self.SLOW_MS
        try:
            if self._visible:
                self._answer_tick(time.monotonic())
                self._follow(time.monotonic())
                tw, th = self._target()
                if self._hiding is not None:      # shrink back into a small pill
                    tw, th = tw * 0.6, self.island.h0 * 0.8
                now = time.monotonic()
                elapsed = min(0.06, max(0.004, now - getattr(self, "_last_tick", now)))
                self._last_tick = now
                steps = max(1, round(elapsed / (1 / 120)))      # real time, small steps
                damping = 33.0 if self._answer_up else 22.0     # answers never bounce
                for _ in range(steps):
                    self._w, self._vw = spring(self._w, self._vw, tw, elapsed / steps,
                                               damping=damping)
                    self._h, self._vh = spring(self._h, self._vh, th, elapsed / steps,
                                               damping=damping)
                step = 0.105             # in and out about 167 ms
                self._op = (min(self._op_target, self._op + step) if self._op_target > self._op
                            else max(self._op_target, self._op - step))
                moving = (abs(self._w - tw) > 0.5 or abs(self._h - th) > 0.5
                          or abs(self._vw) > 1 or self._op != self._op_target)
                delay = self.FAST_MS if moving else self.SLOW_MS
                if self._hiding is not None and self._op <= 0.0:
                    user32.ShowWindow(self._hwnd(), SW_HIDE)
                    self._dots_close()
                    self._watch_text_box(False)
                    self._visible = False
                    self.st = State()
                    self._hiding.set()
                    self._hiding = None
                else:
                    self._render()
                    self._dots_tick()
        except Exception:
            import logging
            logging.getLogger("jarvis").exception("island frame failed")
        return delay

    # ---- the "..." on the other screens (a design rule) --------------------------------

    def _dots_open(self) -> None:
        if not self.cfg.get("other_screens", False):
            return
        try:
            if getattr(self, "_dots", None) is None:
                self._dots = OtherScreens(_DotWindows(self.root))
            self._dots.open(_monitor(self._where()), self.theme,
                            str(self.cfg.get("position", "bottom")),
                            float(self.cfg.get("margin", 28)),
                            excluded=self._kept_out or not self.shows_in_shares())
        except Exception:
            log.warning("overlay: the other screens' dots failed", exc_info=True)

    _box = None                       # keepoff.TextBox, while the box shows

    def _text_box(self):
        return self._box.rect() if self._box is not None else None

    def _watch_text_box(self, on: bool) -> None:
        if self._box is None and on:
            self._box = keepoff.TextBox()
        if self._box is not None:
            self._box.watch(on)

    _mon, _away_since, _looked = None, None, 0.0

    def _follow(self, now: float) -> None:
        """Control mode's box is up for long: it goes along to the screen that is worked on, else only the dots are
        there. An answer he may be reading stays, and so does the box of a single command."""
        if not (self._steady or self._control_up) or self._answer_up or self._hiding is not None or \
                now - self._looked < 0.25:
            return
        self._looked, at = now, _monitor(self._where())
        if not at or at == self._mon:
            self._away_since = None
        elif self._away_since is None:
            self._away_since = now               # a window that only flashes up doesn't count
        elif now - self._away_since >= 0.5:
            self._away_since, self._mon = None, at
            self._fit(*monitor_area(at))
            self._dots_open()

    def _dots_tick(self) -> None:
        d = getattr(self, "_dots", None)
        if d is not None:
            try:
                d.tick(time.monotonic() - self._t0, self._op, self._text_box())
            except Exception:
                log.warning("overlay: the other screens' dots failed", exc_info=True)
                d.close()

    def _dots_close(self) -> None:
        d = getattr(self, "_dots", None)
        if d is not None:
            d.close()
