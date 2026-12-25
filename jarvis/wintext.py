"""Text in other scripts, drawn by Windows itself (2026-12-25: Chinese, Japanese and Korean
came out as empty boxes in the box, and Bengali vowel signs sat in the wrong place).

Pillow on Windows has no text shaper (no "raqm"): it sets one letter after another, so
vowel signs don't move, Arabic doesn't join or run right to left, and emoji families come
apart. Windows' own drawing (GDI, which shapes with Uniscribe) does all of that with the
fonts it ships. A Font here stands in for a Pillow font (size, getlength, getmetrics) and
draws into an ImageDraw. Nothing is loaded until such text appears.
"""
from __future__ import annotations

import ctypes
import sys
import threading
from ctypes import wintypes
from functools import lru_cache

from PIL import Image

SS = 4                      # drawn this many times larger, then averaged down: smooth edges
_lock = threading.Lock()    # one drawing surface, shared


class _Header(ctypes.Structure):                  # BITMAPINFOHEADER
    _fields_ = [("size", wintypes.DWORD), ("width", wintypes.LONG), ("height", wintypes.LONG),
                ("planes", wintypes.WORD), ("bits", wintypes.WORD),
                ("compression", wintypes.DWORD), ("image", wintypes.DWORD),
                ("xppm", wintypes.LONG), ("yppm", wintypes.LONG),
                ("used", wintypes.DWORD), ("important", wintypes.DWORD)]


class _Metrics(ctypes.Structure):                 # the start of TEXTMETRICW
    _fields_ = [("height", wintypes.LONG), ("ascent", wintypes.LONG),
                ("descent", wintypes.LONG), ("rest", ctypes.c_byte * 64)]


@lru_cache(maxsize=1)
def _gdi():
    """(gdi32, a memory drawing surface). Its own handle on gdi32, so the argument types
    set here don't disturb the overlay's."""
    g = ctypes.WinDLL("gdi32")
    H, P = wintypes.HANDLE, ctypes.c_void_p
    for name, res, args in (
            ("CreateCompatibleDC", H, [H]),
            ("CreateFontW", H, [ctypes.c_int] * 5 + [wintypes.DWORD] * 8 + [wintypes.LPCWSTR]),
            ("SelectObject", H, [H, H]),
            ("DeleteObject", wintypes.BOOL, [H]),
            ("GetTextFaceW", ctypes.c_int, [H, ctypes.c_int, wintypes.LPWSTR]),
            ("GetTextMetricsW", wintypes.BOOL, [H, P]),
            ("GetTextExtentPoint32W", wintypes.BOOL, [H, wintypes.LPCWSTR, ctypes.c_int, P]),
            ("GetGlyphIndicesW", wintypes.DWORD,
             [H, wintypes.LPCWSTR, ctypes.c_int, P, wintypes.DWORD]),
            ("CreateDIBSection", H, [H, P, wintypes.UINT, P, H, wintypes.DWORD]),
            ("SetBkMode", ctypes.c_int, [H, ctypes.c_int]),
            ("SetTextColor", wintypes.DWORD, [H, wintypes.DWORD]),
            ("TextOutW", wintypes.BOOL, [H, ctypes.c_int, ctypes.c_int, wintypes.LPCWSTR,
                                         ctypes.c_int]),
            ("GdiFlush", wintypes.BOOL, [])):
        fn = getattr(g, name)
        fn.restype, fn.argtypes = res, args
    dc = g.CreateCompatibleDC(None)
    g.SetBkMode(dc, 1)                            # see-through background
    g.SetTextColor(dc, 0xFFFFFF)                  # white on black = the coverage mask
    return g, dc


def _units(text: str) -> int:
    return len(text.encode("utf-16-le", "replace")) // 2


class Font:
    def __init__(self, handle, size: int, weight: int):
        self.handle, self.size, self.weight = handle, size, weight
        g, dc = _gdi()
        m = _Metrics()
        with _lock:
            g.SelectObject(dc, handle)
            g.GetTextMetricsW(dc, ctypes.byref(m))
        self._ascent, self._descent = m.ascent, m.descent

    def getmetrics(self) -> tuple:
        return round(self._ascent / SS), round(self._descent / SS)

    @lru_cache(maxsize=4000)
    def getlength(self, text: str) -> float:
        g, dc = _gdi()
        size = wintypes.SIZE()
        with _lock:
            g.SelectObject(dc, self.handle)
            g.GetTextExtentPoint32W(dc, text, _units(text), ctypes.byref(size))
        return size.cx / SS

    def has(self, ch: str) -> bool:
        if ord(ch) > 0xFFFF:                      # this call only knows the first plane
            return True
        g, dc = _gdi()
        index = wintypes.WORD()
        with _lock:
            g.SelectObject(dc, self.handle)
            g.GetGlyphIndicesW(dc, ch, 1, ctypes.byref(index), 1)
        return index.value != 0xFFFF

    @lru_cache(maxsize=128)
    def _mask(self, text: str) -> tuple:
        """(coverage image, margin round the text). The margin holds what sticks out."""
        pad = self.size
        w = (int(self.getlength(text)) + 2 * pad + 1) * SS
        h = (-(-(self._ascent + self._descent) // SS) + 2 * pad) * SS
        g, dc = _gdi()
        head = _Header(ctypes.sizeof(_Header), w, -h, 1, 32)
        bits = ctypes.c_void_p()
        with _lock:
            bmp = g.CreateDIBSection(dc, ctypes.byref(head), 0, ctypes.byref(bits), None, 0)
            if not bmp:
                raise OSError("no bitmap for text")
            old = g.SelectObject(dc, bmp)
            g.SelectObject(dc, self.handle)
            g.TextOutW(dc, pad * SS, pad * SS, text, _units(text))
            g.GdiFlush()
            raw = ctypes.string_at(bits, w * h * 4)
            g.SelectObject(dc, old)
            g.DeleteObject(bmp)
        mask = Image.frombytes("RGB", (w, h), raw, "raw", "BGRX").getchannel("G")
        return mask.reduce(SS), pad

    def draw(self, d, xy: tuple, text: str, fill) -> None:
        """Like d.text(xy, text): xy is the left end, at the top of the letters' ascent."""
        mask, pad = self._mask(text)
        d.bitmap((round(xy[0]) - pad, round(xy[1]) - pad), mask, fill=fill)


@lru_cache(maxsize=None)
def font(face: str, size: int, weight: int = 400) -> Font | None:
    """The Windows font of that name, or None (not Windows, or the font isn't there)."""
    if sys.platform != "win32":
        return None
    g, dc = _gdi()
    handle = g.CreateFontW(-size * SS, 0, 0, 0, weight, 0, 0, 0, 1, 4, 0, 4, 0, face)
    got = ctypes.create_unicode_buffer(64)
    with _lock:
        g.SelectObject(dc, handle)
        g.GetTextFaceW(dc, 64, got)
    if got.value.lower() != face.lower():         # Windows quietly picked another one
        return None
    return Font(handle, size, weight)
