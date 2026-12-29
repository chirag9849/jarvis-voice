"""Jarvis's eyes: look at one app window, then click, until a job is done.

Why (design note: "we need to give it eyes ... it can quickly look, decide, and
take actions"): some jobs can't be done with shortcuts, and some pages can't be read as
text (jarvis.control_see reads most, Netflix's too). Then Claude Haiku sees a screenshot of
that ONE window and clicks, using Anthropic's computer-use tools (computer_toolset_20260801).

Guard rails (rule 6: nothing risky; rule 23: Jarvis does it itself):
  - only the window it was given; screenshots of nothing else; never saved
  - only these actions: look, click, double-click, move, scroll, wait, a few safe keys
    (no typing, no Enter, no dragging, no right-click)
  - before every action: still the window in front (the owner switching away stops it),
    the point is inside that window, the page is still an allowed one (for Netflix:
    browse / search / title / watch, never account, profiles or sign-out)
  - a few turns at most and a time limit; the stop word ("terminate") stops it
  - the cursor goes back where it was

Screenshots are made with Windows' own BitBlt and saved as PNG with zlib (no Pillow).
"""
from __future__ import annotations

import contextlib
import ctypes
import logging
import struct
import threading
from types import SimpleNamespace
import zlib
from ctypes import wintypes

import numpy as np

from . import timing

log = logging.getLogger("jarvis")
user32 = ctypes.windll.user32
gdi32 = ctypes.windll.gdi32
# Real argument / return types: 64-bit handles must not pass as 32-bit ints (2026-11-17,
# the island's first live start failed that way).
user32.GetDC.restype = wintypes.HDC
user32.GetDC.argtypes = [wintypes.HWND]
user32.ReleaseDC.argtypes = [wintypes.HWND, wintypes.HDC]
gdi32.CreateCompatibleDC.restype = wintypes.HDC
gdi32.CreateCompatibleDC.argtypes = [wintypes.HDC]
gdi32.CreateCompatibleBitmap.restype = wintypes.HBITMAP
gdi32.CreateCompatibleBitmap.argtypes = [wintypes.HDC, ctypes.c_int, ctypes.c_int]
gdi32.SelectObject.restype = wintypes.HGDIOBJ
gdi32.SelectObject.argtypes = [wintypes.HDC, wintypes.HGDIOBJ]
gdi32.DeleteObject.argtypes = [wintypes.HGDIOBJ]
gdi32.DeleteDC.argtypes = [wintypes.HDC]
gdi32.BitBlt.argtypes = [wintypes.HDC, ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_int,
                         wintypes.HDC, ctypes.c_int, ctypes.c_int, wintypes.DWORD]
gdi32.GetDIBits.argtypes = [wintypes.HDC, wintypes.HBITMAP, wintypes.UINT, wintypes.UINT,
                            ctypes.c_void_p, ctypes.c_void_p, wintypes.UINT]

TOOLSET = "computer_toolset_20260801"
# Every member the toolset has; only ALLOWED stay on.
MEMBERS = ("screenshot", "zoom", "left_click", "right_click", "middle_click", "double_click",
           "triple_click", "left_click_drag", "mouse_move", "left_mouse_down",
           "left_mouse_up", "cursor_position", "scroll", "type", "key", "hold_key", "wait")
MAX_LONG_EDGE = 1280          # screenshot size sent to Claude (web pages: ~1280x720)


# ---- seeing -------------------------------------------------------------------------------

def _per_monitor_dpi() -> None:
    """Physical pixels for this thread, so window rects, screenshots and clicks agree
    on the 125% main screen."""
    try:
        user32.SetThreadDpiAwarenessContext(ctypes.c_void_p(-4))   # PER_MONITOR_AWARE_V2
    except Exception:
        pass


# May a picture of this window leave the PC? Asked before every one that goes to a model (here, the
# screen agent, a summary). None: normal Jarvis, each caller's own rules as they were. Control mode
# sets its rule round everything it does (control_talk.Talk).
_rules: list = []
_rules_lock = threading.Lock()


@contextlib.contextmanager
def guarded(rule):
    """rule(hwnd, exe, title, url) -> why no picture of it may go, or "". For all threads, as the
    work may go on in another one; two requests side by side each keep it until they end."""
    mine = [rule]
    with _rules_lock:
        _rules.append(mine)
    try:
        yield
    finally:
        with _rules_lock:
            _rules[:] = [x for x in _rules if x is not mine]


def rule_now():
    """For a task that goes on by itself: it keeps the rule it began under."""
    with _rules_lock:
        return _rules[-1][0] if _rules else None


def picture_no(hwnd: int = 0, exe: str | None = None, title: str = "", url: str = "", rule=None) -> str:
    """Why no picture of this window may go to a model; "" when it may. exe None: only the window
    is known, the rule finds the rest itself."""
    rule = rule or rule_now()
    if rule is None:
        return ""
    try:
        return str(rule(int(hwnd or 0), exe, title, url) or "")
    except Exception as e:
        log.warning("eyes: couldn't check whether a picture may go (%s)", type(e).__name__)
        return "I can't tell whether that window is private, so I took no picture of it."


def window_rect(hwnd: int) -> tuple[int, int, int, int]:
    """The window's visible rectangle on screen (left, top, right, bottom)."""
    r = wintypes.RECT()
    try:
        ctypes.windll.dwmapi.DwmGetWindowAttribute(wintypes.HWND(hwnd), 9, ctypes.byref(r),
                                                   ctypes.sizeof(r))   # extended frame
    except Exception:
        user32.GetWindowRect(hwnd, ctypes.byref(r))
    if r.right <= r.left:
        user32.GetWindowRect(hwnd, ctypes.byref(r))
    return r.left, r.top, r.right, r.bottom


def capture(rect: tuple[int, int, int, int]) -> np.ndarray:
    """What's on screen in this rectangle, as an RGB array (h, w, 3)."""
    left, top, right, bottom = rect
    w, h = max(1, right - left), max(1, bottom - top)
    screen = user32.GetDC(0)
    mem = gdi32.CreateCompatibleDC(screen)
    bmp = gdi32.CreateCompatibleBitmap(screen, w, h)
    old = gdi32.SelectObject(mem, bmp)
    try:
        gdi32.BitBlt(mem, 0, 0, w, h, screen, left, top, 0x00CC0020)   # SRCCOPY

        class BMI(ctypes.Structure):
            _fields_ = [("biSize", wintypes.DWORD), ("biWidth", wintypes.LONG),
                        ("biHeight", wintypes.LONG), ("biPlanes", wintypes.WORD),
                        ("biBitCount", wintypes.WORD), ("biCompression", wintypes.DWORD),
                        ("biSizeImage", wintypes.DWORD), ("biXPelsPerMeter", wintypes.LONG),
                        ("biYPelsPerMeter", wintypes.LONG), ("biClrUsed", wintypes.DWORD),
                        ("biClrImportant", wintypes.DWORD)]
        bmi = BMI(ctypes.sizeof(BMI), w, -h, 1, 32, 0, 0, 0, 0, 0, 0)   # top-down BGRA
        buf = (ctypes.c_ubyte * (w * h * 4))()
        gdi32.GetDIBits(mem, bmp, 0, h, buf, ctypes.byref(bmi), 0)
        img = np.frombuffer(buf, np.uint8).reshape(h, w, 4)
        return img[:, :, 2::-1].copy()                                  # BGRA -> RGB
    finally:
        gdi32.SelectObject(mem, old)
        gdi32.DeleteObject(bmp)
        gdi32.DeleteDC(mem)
        user32.ReleaseDC(0, screen)


def capture_window(hwnd: int, rect: tuple[int, int, int, int]) -> np.ndarray | None:
    """The window's own drawing of a screen rectangle (PrintWindow with
    PW_RENDERFULLCONTENT), as an RGB array, or None. The second way to see a page when the
    screen copy came back blank (profiles' look, 2026-11-27: OCR read nothing on his
    Netflix picker while the eyes saw it). Never raises."""
    try:
        wr = wintypes.RECT()
        if not user32.GetWindowRect(wintypes.HWND(hwnd), ctypes.byref(wr)):
            return None
        w, h = wr.right - wr.left, wr.bottom - wr.top
        if w <= 0 or h <= 0:
            return None
        screen = user32.GetDC(0)
        mem = gdi32.CreateCompatibleDC(screen)
        bmp = gdi32.CreateCompatibleBitmap(screen, w, h)
        old = gdi32.SelectObject(mem, bmp)
        try:
            user32.PrintWindow.argtypes = [wintypes.HWND, wintypes.HDC, wintypes.UINT]
            if not user32.PrintWindow(wintypes.HWND(hwnd), mem, 2):
                return None

            class BMI(ctypes.Structure):
                _fields_ = [("biSize", wintypes.DWORD), ("biWidth", wintypes.LONG),
                            ("biHeight", wintypes.LONG), ("biPlanes", wintypes.WORD),
                            ("biBitCount", wintypes.WORD), ("biCompression", wintypes.DWORD),
                            ("biSizeImage", wintypes.DWORD),
                            ("biXPelsPerMeter", wintypes.LONG),
                            ("biYPelsPerMeter", wintypes.LONG), ("biClrUsed", wintypes.DWORD),
                            ("biClrImportant", wintypes.DWORD)]
            bmi = BMI(ctypes.sizeof(BMI), w, -h, 1, 32, 0, 0, 0, 0, 0, 0)
            buf = (ctypes.c_ubyte * (w * h * 4))()
            gdi32.GetDIBits(mem, bmp, 0, h, buf, ctypes.byref(bmi), 0)
            img = np.frombuffer(buf, np.uint8).reshape(h, w, 4)[:, :, 2::-1]
        finally:
            gdi32.SelectObject(mem, old)
            gdi32.DeleteObject(bmp)
            gdi32.DeleteDC(mem)
            user32.ReleaseDC(0, screen)
        return crop(img, (wr.left, wr.top), rect)
    except Exception:
        log.debug("eyes: PrintWindow failed", exc_info=True)
        return None


def crop(img: np.ndarray, origin: tuple[int, int],
         rect: tuple[int, int, int, int]) -> np.ndarray | None:
    """The part of an image (its top-left at screen point `origin`) under a screen
    rectangle, or None when they don't overlap."""
    x0, y0 = rect[0] - origin[0], rect[1] - origin[1]
    x1, y1 = rect[2] - origin[0], rect[3] - origin[1]
    h, w = img.shape[:2]
    x0, y0, x1, y1 = max(0, x0), max(0, y0), min(w, x1), min(h, y1)
    if x1 <= x0 or y1 <= y0:
        return None
    return np.ascontiguousarray(img[y0:y1, x0:x1])


def downscale(img: np.ndarray, max_long: int = MAX_LONG_EDGE) -> tuple[np.ndarray, float]:
    """Box-average down to max_long on the long edge. Returns (image, scale)."""
    h, w = img.shape[:2]
    scale = min(1.0, max_long / max(w, h))
    if scale >= 1.0:
        return img, 1.0
    nw, nh = max(1, round(w * scale)), max(1, round(h * scale))
    xs = np.linspace(0, w, nw + 1).astype(int)[:-1]
    ys = np.linspace(0, h, nh + 1).astype(int)[:-1]
    f = img.astype(np.float32)
    f = np.add.reduceat(f, ys, axis=0) / np.diff(np.append(ys, h))[:, None, None]
    f = np.add.reduceat(f, xs, axis=1) / np.diff(np.append(xs, w))[None, :, None]
    return np.clip(f + 0.5, 0, 255).astype(np.uint8), nw / w


def png_bytes(img: np.ndarray) -> bytes:
    """A PNG of an RGB array (each row stored as the difference from the row above)."""
    h, w = img.shape[:2]
    rows = img.reshape(h, w * 3)
    up = np.empty_like(rows)
    up[0] = rows[0]
    up[1:] = rows[1:] - rows[:-1]                       # uint8 wraps: PNG's "Up" filter
    raw = np.hstack([np.full((h, 1), 2, np.uint8), up]).tobytes()

    def chunk(kind: bytes, data: bytes) -> bytes:
        return struct.pack(">I", len(data)) + kind + data + \
            struct.pack(">I", zlib.crc32(kind + data) & 0xFFFFFFFF)
    return (b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", w, h, 8, 2, 0, 0, 0))
            + chunk(b"IDAT", zlib.compress(raw, 6)) + chunk(b"IEND", b""))


# ---- acting -------------------------------------------------------------------------------


def _scroll(direction: str, amount: int) -> None:
    clicks = max(1, min(int(amount or 3), 10))
    timing.effect()
    if direction in ("up", "down"):
        user32.mouse_event(0x0800, 0, 0, 120 * clicks * (1 if direction == "up" else -1), 0)
    else:
        user32.mouse_event(0x01000, 0, 0, 120 * clicks * (1 if direction == "right" else -1), 0)


# ---- one job ----------------------------------------------------------------------------

# ---- shared instance ------------------------------------------------------------------------

_eyes: SimpleNamespace | None = None
starting: threading.Thread | None = None   # gets Claude, and so the eyes, ready at a start


def configure(client, model: str, cancel: threading.Event | None = None) -> None:
    """Called by the app once Claude answers: the client that whatever sends a picture uses."""
    global _eyes
    _eyes = SimpleNamespace(client=client, model=model, cancel=cancel)


def get() -> SimpleNamespace | None:
    return _eyes


def ready() -> bool:
    """They are on. In the first seconds after a start they still come up (2026-12-25)."""
    if get() is None and starting is not None and starting is not threading.current_thread():
        starting.join(10)
    return get() is not None

