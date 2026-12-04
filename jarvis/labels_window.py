"""The window that shows click-by-number tags (jarvis.labels) over the window in front.

Owner item 6 (2026-11-20): "show numbers" puts small numbered tags on the clickable
things of the window in front, like Windows Voice Access. This is the window that draws
them: its own Win32 layered window on its own thread with its own message loop (not a
second Tk root), transparent except the tags, click-through, topmost, never takes the
focus, and left out of screen captures (WDA_EXCLUDEFROMCAPTURE), so the OCR and the eyes
never see the tags.

Look (Sui): black tags, white mono numbers, a thin blue border.

Rules from past mistakes (JARVIS_RULES "Mistakes not to repeat"):
  - layered only while hidden: the window is created layered and hidden, drawn with
    UpdateLayeredWindow while hidden, then shown without activation;
  - every ctypes call has argtypes / restype (our own WinDLL handle, so nobody else's
    argument types change);
  - every Win32 call that can fail is checked and logged.

Positions are physical pixels: the window thread is per-monitor DPI aware (V2), and the
tags are sized by the target window's own scale (main screen 125%, others 100%).
"""
from __future__ import annotations

import ctypes
import logging
import queue
import threading
from ctypes import wintypes
from dataclasses import dataclass

from PIL import Image, ImageDraw

log = logging.getLogger("jarvis")

# ---- look ------------------------------------------------------------------------------------

TAG_BG = (0, 0, 0, 235)
TAG_FG = (255, 255, 255, 255)
TAG_BORDER = (30, 108, 255, 255)          # island.SUI_BLUE
BASE_FONT_PX = 12                         # at 100% scale
BASE_PAD_X, BASE_PAD_Y = 4, 2


def scale_of_dpi(dpi: int | float | None) -> float:
    """96 dpi = 1.0 (100%), 120 = 1.25 (his main screen)."""
    try:
        d = float(dpi or 96)
    except (TypeError, ValueError):
        d = 96.0
    return max(0.5, min(4.0, d / 96.0))


def tag_size(label: str, scale: float) -> tuple[int, int]:
    """(width, height) of one tag in physical pixels. Mono font: every digit is the same
    width (Consolas: 0.55 em), so this needs no font to measure."""
    font_px = max(8, round(BASE_FONT_PX * scale))
    char_w = max(1, round(font_px * 0.55))
    pad_x, pad_y = max(2, round(BASE_PAD_X * scale)), max(1, round(BASE_PAD_Y * scale))
    border = max(1, round(scale))
    w = char_w * max(1, len(label)) + 2 * pad_x + 2 * border
    h = font_px + 2 * pad_y + 2 * border
    return w, h


@dataclass
class Tag:
    label: str
    x: int            # top-left, physical screen pixels
    y: int
    w: int
    h: int


def layout(items: list[tuple[str, tuple[int, int, int, int]]],
           bounds: tuple[int, int, int, int], scale: float) -> list[Tag]:
    """Tags for (label, target rect) pairs: each at its target's top-left corner, kept
    inside `bounds` (the target window), nudged right (then down) when it would cover an
    earlier tag."""
    left, top, right, bottom = bounds
    placed: list[Tag] = []
    for label, (l, t, r, b) in items:
        w, h = tag_size(label, scale)
        x = min(max(l, left), max(left, right - w))
        y = min(max(t, top), max(top, bottom - h))
        for attempt in range(6):
            hit = next((p for p in placed if x < p.x + p.w and p.x < x + w
                        and y < p.y + p.h and p.y < y + h), None)
            if hit is None:
                break
            if attempt < 3 and hit.x + hit.w + w <= right:
                x = hit.x + hit.w + 1
            else:
                y = min(hit.y + hit.h + 1, max(top, bottom - h))
        placed.append(Tag(label, x, y, w, h))
    return placed


def render(tags: list[Tag], scale: float) -> tuple[Image.Image, int, int] | None:
    """One RGBA picture holding every tag (transparent elsewhere) and its screen
    position: (image, x, y). None for no tags."""
    if not tags:
        return None
    x0 = min(t.x for t in tags)
    y0 = min(t.y for t in tags)
    x1 = max(t.x + t.w for t in tags)
    y1 = max(t.y + t.h for t in tags)
    img = Image.new("RGBA", (max(1, x1 - x0), max(1, y1 - y0)), (0, 0, 0, 0))
    d = ImageDraw.Draw(img)
    font_px = max(8, round(BASE_FONT_PX * scale))
    try:
        from .island import mono_font
        font = mono_font(font_px)
    except Exception:
        from PIL import ImageFont
        font = ImageFont.load_default()
    border = max(1, round(scale))
    radius = max(2, round(3 * scale))
    for t in tags:
        box = (t.x - x0, t.y - y0, t.x - x0 + t.w - 1, t.y - y0 + t.h - 1)
        d.rounded_rectangle(box, radius=radius, fill=TAG_BG, outline=TAG_BORDER, width=border)
        cx = (box[0] + box[2] + 1) / 2
        cy = (box[1] + box[3] + 1) / 2
        d.text((cx, cy), t.label, fill=TAG_FG, font=font, anchor="mm")
    return img, x0, y0


# ---- the real window ---------------------------------------------------------------------------

_u32 = ctypes.WinDLL("user32", use_last_error=True)
_k32 = ctypes.WinDLL("kernel32", use_last_error=True)
LRESULT = ctypes.c_ssize_t
WNDPROC = ctypes.WINFUNCTYPE(LRESULT, wintypes.HWND, wintypes.UINT, wintypes.WPARAM,
                             wintypes.LPARAM)


class WNDCLASSEXW(ctypes.Structure):
    _fields_ = [("cbSize", wintypes.UINT), ("style", wintypes.UINT), ("lpfnWndProc", WNDPROC),
                ("cbClsExtra", ctypes.c_int), ("cbWndExtra", ctypes.c_int),
                ("hInstance", wintypes.HINSTANCE), ("hIcon", wintypes.HICON),
                ("hCursor", wintypes.HANDLE), ("hbrBackground", wintypes.HBRUSH),
                ("lpszMenuName", wintypes.LPCWSTR), ("lpszClassName", wintypes.LPCWSTR),
                ("hIconSm", wintypes.HICON)]


_u32.DefWindowProcW.argtypes = [wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM]
_u32.DefWindowProcW.restype = LRESULT
_u32.RegisterClassExW.argtypes = [ctypes.POINTER(WNDCLASSEXW)]
_u32.RegisterClassExW.restype = wintypes.ATOM
_u32.CreateWindowExW.argtypes = [wintypes.DWORD, wintypes.LPCWSTR, wintypes.LPCWSTR,
                                 wintypes.DWORD, ctypes.c_int, ctypes.c_int, ctypes.c_int,
                                 ctypes.c_int, wintypes.HWND, wintypes.HMENU,
                                 wintypes.HINSTANCE, wintypes.LPVOID]
_u32.CreateWindowExW.restype = wintypes.HWND
_u32.DestroyWindow.argtypes = [wintypes.HWND]
_u32.DestroyWindow.restype = wintypes.BOOL
_u32.ShowWindow.argtypes = [wintypes.HWND, ctypes.c_int]
_u32.ShowWindow.restype = wintypes.BOOL
_u32.IsWindowVisible.argtypes = [wintypes.HWND]
_u32.IsWindowVisible.restype = wintypes.BOOL
_u32.SetWindowPos.argtypes = [wintypes.HWND, wintypes.HWND, ctypes.c_int, ctypes.c_int,
                              ctypes.c_int, ctypes.c_int, wintypes.UINT]
_u32.SetWindowPos.restype = wintypes.BOOL
_u32.GetMessageW.argtypes = [ctypes.POINTER(wintypes.MSG), wintypes.HWND, wintypes.UINT,
                             wintypes.UINT]
_u32.GetMessageW.restype = wintypes.BOOL
_u32.TranslateMessage.argtypes = [ctypes.POINTER(wintypes.MSG)]
_u32.TranslateMessage.restype = wintypes.BOOL
_u32.DispatchMessageW.argtypes = [ctypes.POINTER(wintypes.MSG)]
_u32.DispatchMessageW.restype = LRESULT
_u32.PostMessageW.argtypes = [wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM]
_u32.PostMessageW.restype = wintypes.BOOL
_u32.PostQuitMessage.argtypes = [ctypes.c_int]
_u32.PostQuitMessage.restype = None
_u32.SetWindowDisplayAffinity.argtypes = [wintypes.HWND, wintypes.DWORD]
_u32.SetWindowDisplayAffinity.restype = wintypes.BOOL
_u32.GetWindowRect.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.RECT)]
_u32.GetWindowRect.restype = wintypes.BOOL
_u32.GetWindowLongW.argtypes = [wintypes.HWND, ctypes.c_int]
_u32.GetWindowLongW.restype = wintypes.LONG
_u32.SetThreadDpiAwarenessContext.argtypes = [ctypes.c_void_p]
_u32.SetThreadDpiAwarenessContext.restype = ctypes.c_void_p
_k32.GetModuleHandleW.argtypes = [wintypes.LPCWSTR]
_k32.GetModuleHandleW.restype = wintypes.HMODULE

WS_POPUP = 0x80000000
WS_EX_LAYERED, WS_EX_TRANSPARENT = 0x00080000, 0x00000020
WS_EX_TOOLWINDOW, WS_EX_NOACTIVATE, WS_EX_TOPMOST = 0x00000080, 0x08000000, 0x00000008
EX_STYLE = WS_EX_LAYERED | WS_EX_TRANSPARENT | WS_EX_TOOLWINDOW | WS_EX_NOACTIVATE | \
    WS_EX_TOPMOST
GWL_EXSTYLE = -20
SW_HIDE, SW_SHOWNOACTIVATE = 0, 4
HWND_TOPMOST = wintypes.HWND(-1)
SWP_NOSIZE, SWP_NOMOVE, SWP_NOACTIVATE, SWP_SHOWWINDOW = 0x1, 0x2, 0x10, 0x40
WM_APP = 0x8000
WDA_EXCLUDEFROMCAPTURE = 0x11
CLASS_NAME = "JarvisClickLabels"
_class_atom = 0
_class_lock = threading.Lock()


def _wndproc(hwnd, msg, wparam, lparam):
    return _u32.DefWindowProcW(hwnd, msg, wparam, lparam)


_WNDPROC = WNDPROC(_wndproc)        # kept alive for the life of the process


def _register_class() -> int:
    global _class_atom
    with _class_lock:
        if _class_atom:
            return _class_atom
        wc = WNDCLASSEXW()
        wc.cbSize = ctypes.sizeof(WNDCLASSEXW)
        wc.lpfnWndProc = _WNDPROC
        wc.hInstance = _k32.GetModuleHandleW(None)
        wc.lpszClassName = CLASS_NAME
        atom = _u32.RegisterClassExW(ctypes.byref(wc))
        if not atom:
            err = ctypes.get_last_error()
            if err != 1410:                  # ERROR_CLASS_ALREADY_EXISTS
                raise OSError(f"RegisterClassExW failed (error {err})")
            atom = 1
        _class_atom = atom
        return atom


class LabelWindow:
    """The tags' window. Every public method is safe from any thread: work is queued to
    the window's own thread. `show(items, bounds, scale)` / `hide()` / `close()`.
    `excluded`: True when Windows agreed to leave it out of screen captures (else
    jarvis.labels hides it before an OCR capture)."""

    START_TIMEOUT_S = 3.0

    def __init__(self):
        self.hwnd = 0
        self.excluded = False
        self.visible = False
        self.last_ok: bool | None = None       # did the last draw work?
        self._jobs: queue.Queue = queue.Queue()
        self._ready = threading.Event()
        self._thread: threading.Thread | None = None
        self._error: str = ""
        self._lock = threading.Lock()

    # ---- thread ----

    def _ensure(self) -> bool:
        with self._lock:
            if self._thread is not None and self._thread.is_alive() and self.hwnd:
                return True
            self._ready.clear()
            self._thread = threading.Thread(target=self._loop, daemon=True,
                                            name="click-labels")
            self._thread.start()
        if not self._ready.wait(self.START_TIMEOUT_S) or not self.hwnd:
            log.warning("labels: the tag window didn't start (%s)", self._error or "timeout")
            return False
        return True

    def _loop(self) -> None:
        try:
            _u32.SetThreadDpiAwarenessContext(ctypes.c_void_p(-4))   # PER_MONITOR_AWARE_V2
        except Exception:
            log.debug("labels: no per-monitor DPI for the tag thread", exc_info=True)
        try:
            _register_class()
            hwnd = _u32.CreateWindowExW(EX_STYLE, CLASS_NAME, "Jarvis labels", WS_POPUP,
                                        -32000, -32000, 1, 1, None, None,
                                        _k32.GetModuleHandleW(None), None)
            if not hwnd:
                raise OSError(f"CreateWindowExW failed (error {ctypes.get_last_error()})")
            self.hwnd = int(hwnd)
            self.excluded = bool(_u32.SetWindowDisplayAffinity(hwnd, WDA_EXCLUDEFROMCAPTURE))
            if not self.excluded:
                log.info("labels: tags can't be left out of captures (error %s); hidden "
                         "during OCR instead", ctypes.get_last_error())
        except Exception as e:
            self._error = str(e)
            log.warning("labels: tag window failed", exc_info=True)
            self._ready.set()
            return
        self._ready.set()
        msg = wintypes.MSG()
        while True:
            r = _u32.GetMessageW(ctypes.byref(msg), None, 0, 0)
            if r == 0 or r == -1:
                break
            if msg.message == WM_APP:
                if not self._drain():
                    break
                continue
            _u32.TranslateMessage(ctypes.byref(msg))
            _u32.DispatchMessageW(ctypes.byref(msg))
        try:
            if self.hwnd:
                _u32.DestroyWindow(wintypes.HWND(self.hwnd))
        finally:
            self.hwnd = 0
            self.visible = False

    def _drain(self) -> bool:
        while True:
            try:
                job, done = self._jobs.get_nowait()
            except queue.Empty:
                return True
            try:
                if job is None:
                    return False
                job()
            except Exception:
                log.warning("labels: tag window job failed", exc_info=True)
            finally:
                if done is not None:
                    done.set()

    def _post(self, job, wait: float = 2.0) -> bool:
        done = threading.Event()
        self._jobs.put((job, done))
        if not self.hwnd or not _u32.PostMessageW(wintypes.HWND(self.hwnd), WM_APP, 0, 0):
            return False
        return done.wait(wait)

    # ---- on the window thread ----

    def _do_show(self, items, bounds, scale) -> None:
        from .overlay import update_layered
        hwnd = self.hwnd
        if self.visible:
            # Layered windows are drawn while hidden (rule from 2026-11-17).
            _u32.ShowWindow(wintypes.HWND(hwnd), SW_HIDE)
            self.visible = False
        pic = render(layout(items, bounds, scale), scale)
        if pic is None:
            self.last_ok = True
            return
        img, x, y = pic
        ok = bool(update_layered(hwnd, img, x, y))
        self.last_ok = ok
        if not ok:
            log.warning("labels: Windows refused to draw the tags")
            return
        _u32.ShowWindow(wintypes.HWND(hwnd), SW_SHOWNOACTIVATE)
        if not _u32.SetWindowPos(wintypes.HWND(hwnd), HWND_TOPMOST, 0, 0, 0, 0,
                                 SWP_NOSIZE | SWP_NOMOVE | SWP_NOACTIVATE | SWP_SHOWWINDOW):
            log.info("labels: SetWindowPos topmost failed (error %s)", ctypes.get_last_error())
        self.visible = bool(_u32.IsWindowVisible(wintypes.HWND(hwnd)))

    def _do_hide(self) -> None:
        if self.hwnd:
            _u32.ShowWindow(wintypes.HWND(self.hwnd), SW_HIDE)
        self.visible = False

    # ---- public ----

    def show(self, items: list[tuple[str, tuple[int, int, int, int]]],
             bounds: tuple[int, int, int, int], scale: float) -> bool:
        """Draw these tags (label, target rect) inside bounds and show them. True if
        Windows drew them."""
        if not self._ensure():
            return False
        self.last_ok = None
        if not self._post(lambda: self._do_show(items, bounds, scale)):
            return False
        return bool(self.last_ok)

    def hide(self) -> None:
        if self.hwnd:
            self._post(self._do_hide)

    def close(self) -> None:
        if self.hwnd:
            self._jobs.put((None, None))             # the loop ends on this job
            _u32.PostMessageW(wintypes.HWND(self.hwnd), WM_APP, 0, 0)
        t = self._thread
        if t is not None:
            t.join(1.0)
        self._thread = None

    def rect(self) -> tuple[int, int, int, int]:
        """The window's rectangle in physical pixels (read on its own per-monitor-aware
        thread: a DPI-unaware thread would get scaled numbers)."""
        r = wintypes.RECT()
        if self.hwnd:
            self._post(lambda: _u32.GetWindowRect(wintypes.HWND(self.hwnd), ctypes.byref(r)))
        return r.left, r.top, r.right, r.bottom
