"""Jarvis's eyes: look at one app window, then click, until a job is done.

Why (design note: "we need to give it eyes ... it can quickly look, decide, and
take actions"): some jobs can't be done with shortcuts. Netflix's page can't be read by
Jarvis (Brave doesn't expose it), so "play Stranger Things on Netflix" stopped at the
search results. With eyes, Claude Haiku sees a screenshot of that ONE window and clicks
the show, then Play, using Anthropic's computer-use tools (computer_toolset_20260801).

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

import base64
import contextlib
import ctypes
import logging
import re
import struct
import threading
import time
import zlib
from ctypes import wintypes
from dataclasses import dataclass, field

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
ALLOWED = {"screenshot", "left_click", "double_click", "mouse_move", "scroll", "key", "wait"}
# Keys the model may press: moving around a page and closing a pop-up, nothing that
# submits or edits (Enter, Delete, typing are off).
SAFE_KEYS = {"space": 0x20, "escape": 0x1B, "esc": 0x1B, "left": 0x25, "up": 0x26,
             "right": 0x27, "down": 0x28, "page_down": 0x22, "pagedown": 0x22,
             "page_up": 0x21, "pageup": 0x21, "home": 0x24, "end": 0x23}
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

def _click(x: int, y: int, double: bool = False) -> None:
    from . import inputwatch
    inputwatch.own("click", x, y)             # so the input watch knows it isn't his
    user32.SetCursorPos(x, y)
    time.sleep(0.05)
    for _ in range(2 if double else 1):
        user32.mouse_event(0x0002, 0, 0, 0, 0)       # left down
        user32.mouse_event(0x0004, 0, 0, 0, 0)       # left up
        time.sleep(0.08)


def _scroll(direction: str, amount: int) -> None:
    clicks = max(1, min(int(amount or 3), 10))
    timing.effect()
    if direction in ("up", "down"):
        user32.mouse_event(0x0800, 0, 0, 120 * clicks * (1 if direction == "up" else -1), 0)
    else:
        user32.mouse_event(0x01000, 0, 0, 120 * clicks * (1 if direction == "right" else -1), 0)


def _key(vk: int, times: int) -> None:
    from . import inputwatch
    inputwatch.own("key")
    for _ in range(times):
        user32.keybd_event(vk, 0, 0, 0)
        user32.keybd_event(vk, 0, 2, 0)
        time.sleep(0.06)


# ---- one job ----------------------------------------------------------------------------

@dataclass
class Result:
    ok: bool
    said: str = ""           # Claude's last words (DONE / PROFILE / NOT_FOUND / ...)
    stopped: str = ""        # why Jarvis stopped it, if it did
    steps: int = 0
    actions: list = field(default_factory=list)
    reached: str = ""        # page_ok saw the job's goal and ended it (Reached)


class Stop(Exception):
    pass


class Reached(Stop):
    """Raised by a page_ok's after_act(hwnd) when the page shows what the job was for
    (Netflix's search: the title's details opened, 2026-11-27): Jarvis carries on itself,
    no more paid turns. run() returns it as Result.reached, said "REACHED"."""


# A page_ok callable may carry two extras (2026-11-27, Netflix's search scrolled for 12 s+
# until he stopped it): `deadline` (time.monotonic() seconds; past it the job stops with
# "took too long", checked before every turn and action) and `after_act(hwnd)` (called
# after each turn's actions, before the fresh screenshot; may raise Reached or Stop).
def _deadline(page_ok):
    d = getattr(page_ok, "deadline", None)
    return d if isinstance(d, (int, float)) and not isinstance(d, bool) else None


def _after_act(page_ok):
    """page_ok's after_act, only when its class defines one (a Mock's made-up one isn't)."""
    if page_ok is None or not callable(getattr(type(page_ok), "after_act", None)):
        return None
    return page_ok.after_act


SYSTEM = """You are Jarvis's eyes on the user's Windows PC. You see screenshots of ONE \
app window and act in it with the mouse, to finish one small job for the user. The \
screenshots are the whole window; coordinates are pixels in them.

Rules:
- Do only what the job needs, in as few steps as possible. Several actions in one turn \
are fine when you're sure (e.g. click, then wait 2 s).
- After each turn of actions you get a fresh screenshot.
- Never touch account, profile management, settings, billing, plan, sign out, \
download, share, rating, like, follow, subscribe, "add to", delete or "remove" controls, \
and never open "more" (three-dot) menus. Never type (you can't).
- Pop-ups that block the page (cookie banners, "still watching?"): Escape or the plain \
close / continue button.
- Finish with one word on its own line, no tool call: DONE when the job is finished, \
NOT_FOUND if what was asked for isn't there, PROFILE if the app asks who is watching \
(unless the job itself is picking a profile there), \
STUCK if you can't do it."""


class Eyes:
    def __init__(self, client, model: str, cancel: threading.Event | None = None,
                 max_turns: int = 8, time_limit: float = 45.0):
        self.client = client
        self.model = model
        self.cancel = cancel
        self.max_turns = max_turns
        self.time_limit = time_limit
        self.usage = {"in": 0, "cached": 0, "written": 0, "out": 0}
        self._cost = 0.0             # dollars so far, per response at this model's prices

    def tools(self) -> list[dict]:
        return [{"type": TOOLSET,
                 "configs": {m: {"enabled": m in ALLOWED} for m in MEMBERS},
                 "cache_control": {"type": "ephemeral"}}]

    def run(self, job: str, hwnd: int, page_ok=None) -> Result:
        """Do `job` in window `hwnd`. page_ok(hwnd) -> bool: is the window still on a
        page this job may act on (checked before every action)."""
        res = Result(ok=False)
        from . import spend
        if spend.paused("anthropic"):
            # Out of credit (jarvis.spend): no call until he says "resume Claude".
            res.stopped = "Claude is paused: out of credit"
            log.info("eyes: not looking: %s", res.stopped)
            return res
        _per_monitor_dpi()
        start = time.monotonic()
        cursor = wintypes.POINT()
        user32.GetCursorPos(ctypes.byref(cursor))
        self._scale, self._rect = 1.0, window_rect(hwnd)
        try:
            messages = [{"role": "user", "content": [
                {"type": "text", "text": f"Job: {job}"}, self._shot(hwnd)]}]
            for turn in range(self.max_turns):
                self._check(hwnd, page_ok, start, act=False)
                resp = self.client.messages.create(
                    model=self.model, max_tokens=1024, system=SYSTEM, tools=self.tools(),
                    thinking={"type": "disabled"}, output_config={"effort": "low"},
                    cache_control={"type": "ephemeral"}, messages=messages)
                self._count(resp.usage)
                res.steps = turn + 1
                if getattr(resp, "stop_reason", "") == "max_tokens":
                    raise Stop("Claude's answer was cut off")    # its last call may be half
                calls = [b for b in resp.content if b.type == "tool_use"]
                text = " ".join(b.text for b in resp.content if b.type == "text").strip()
                if not calls:
                    res.said = (text.split() or ["STUCK"])[-1].strip(".*:").upper()
                    res.ok = res.said == "DONE"
                    log.info("eyes: finished after %d turn(s): %s (%r)", turn + 1, res.said,
                             text[:120])
                    return res
                messages.append({"role": "assistant",
                                 "content": [b.model_dump(exclude_none=True)
                                             for b in resp.content]})
                messages.append({"role": "user",
                                 "content": self._do_all(calls, hwnd, page_ok, start, res)})
            res.stopped = "too many steps"
            log.info("eyes: stopped after %d turns", self.max_turns)
            return res
        except Reached as e:
            res.reached, res.said = str(e), "REACHED"
            log.info("eyes: reached: %s", e)
            return res
        except Stop as e:
            res.stopped = str(e)
            log.info("eyes: stopped: %s", e)
            return res
        except Exception as e:
            from . import credit
            if not credit.out_of_credit(e):
                raise
            credit.mark_empty()                # Claude paused, he's told once (jarvis.spend)
            res.stopped = "Claude credit ran out"
            log.warning("eyes: stopped: %s", res.stopped)
            return res
        finally:
            user32.SetCursorPos(cursor.x, cursor.y)

    # ---- helpers ------------------------------------------------------------------------

    def _count(self, u) -> None:
        self.usage["in"] += u.input_tokens or 0
        self.usage["cached"] += getattr(u, "cache_read_input_tokens", 0) or 0
        self.usage["written"] += getattr(u, "cache_creation_input_tokens", 0) or 0
        self.usage["out"] += u.output_tokens or 0
        from . import credit, spend
        credit.charge(u, model=self.model, purpose="eyes")   # credit count + spend ledger
        # The one price table (review 2026-11-18: this was Haiku's prices, hard-coded).
        self._cost = getattr(self, "_cost", 0.0) + spend.claude_cost(spend.claude_units(u),
                                                                     self.model)

    def cost_usd(self) -> float:
        return getattr(self, "_cost", 0.0)

    def _shot(self, hwnd: int) -> dict:
        why = picture_no(hwnd)
        if why:
            raise Stop(why)
        self._rect = window_rect(hwnd)
        img, self._scale = downscale(capture(self._rect))
        return {"type": "image", "source": {"type": "base64", "media_type": "image/png",
                                            "data": base64.b64encode(png_bytes(img)).decode()}}

    def _check(self, hwnd: int, page_ok, start: float, act: bool = True) -> None:
        from . import progress
        if progress.hold() and not (self.cancel is not None and self.cancel.is_set()):
            # Control mode: he used the PC meanwhile, so the picture this act comes from
            # is old. Never act on it; the caller may try again from a new one.
            raise Stop("you used the PC, so what I saw may be old")
        if self.cancel is not None and self.cancel.is_set():
            raise Stop("stopped by the stop word")
        if time.monotonic() - start > self.time_limit:
            raise Stop("took too long")
        limit = _deadline(page_ok)
        if limit is not None and time.monotonic() > limit:
            raise Stop("took too long")
        if user32.GetForegroundWindow() != hwnd:
            raise Stop("another window came to the front")
        if act and page_ok is not None and not page_ok(hwnd):
            raise Stop("the page isn't one I may act on")

    def _point(self, coord) -> tuple[int, int]:
        if not (isinstance(coord, (list, tuple)) and len(coord) == 2):
            raise ValueError("a coordinate [x, y] is needed")
        x, y = (float(c) for c in coord)
        left, top, right, bottom = self._rect
        sx, sy = round(left + x / self._scale), round(top + y / self._scale)
        if not (left <= sx < right and top <= sy < bottom):
            raise ValueError("that point is outside the window")
        return sx, sy

    def _do_all(self, calls, hwnd, page_ok, start, res: Result) -> list[dict]:
        out, failed, acted = [], False, False
        for i, c in enumerate(calls):
            base = {"type": "tool_result", "tool_use_id": c.id, "toolset_name": "computer"}
            if failed:
                out.append(dict(base, is_error=True, content="Not executed: an earlier "
                                "computer action in this turn failed."))
                continue
            try:
                content = self._do(c.name, dict(c.input or {}), hwnd, page_ok, start)
                acted = acted or c.name != "screenshot"
                res.actions.append(c.name)
                out.append(dict(base, content=content))
            except Stop:
                raise
            except Exception as e:
                failed = True
                log.info("eyes: %s refused/failed: %s", c.name, e)
                out.append(dict(base, is_error=True, content=f"Error: {e}"))
        if acted and not failed:
            # A fresh look after acting, so the next turn needn't ask for one.
            time.sleep(0.6)
            after = _after_act(page_ok)
            if after is not None:
                after(hwnd)                      # may end the job: Reached / Stop
            out[-1]["content"] = [{"type": "text", "text": "OK. The window now:"},
                                  self._shot(hwnd)]
        return out

    def _do(self, name: str, inp: dict, hwnd: int, page_ok, start: float):
        if name not in ALLOWED:
            raise ValueError(f"{name} isn't allowed here")
        if name == "screenshot":
            self._check(hwnd, page_ok, start, act=False)
            return [self._shot(hwnd)]
        if name == "wait":
            time.sleep(max(0.0, min(float(inp.get("duration", 1)), 3.0)))
            return [{"type": "text", "text": "OK"}]
        self._check(hwnd, page_ok, start)
        if inp.get("text") and name != "key":
            raise ValueError("no modifier keys")
        if name in ("left_click", "double_click"):
            x, y = self._point(inp.get("coordinate"))
            if window_rect(hwnd) != self._rect:
                raise ValueError("the window moved: take a new screenshot first")
            _click(x, y, double=name == "double_click")
            log.info("eyes: %s at %d,%d", name, x, y)
        elif name == "mouse_move":
            x, y = self._point(inp.get("coordinate"))
            user32.SetCursorPos(x, y)
        elif name == "scroll":
            if inp.get("coordinate"):
                user32.SetCursorPos(*self._point(inp["coordinate"]))
            _scroll(str(inp.get("scroll_direction", "down")), inp.get("scroll_amount", 3))
        elif name == "key":
            k = re.sub(r"[\s-]+", "_", str(inp.get("text", "")).strip().lower())
            if k not in SAFE_KEYS:
                raise ValueError(f"the key {inp.get('text')!r} isn't allowed")
            _key(SAFE_KEYS[k], max(1, min(int(inp.get("repeat", 1) or 1), 5)))
        time.sleep(0.25)
        return [{"type": "text", "text": "OK"}]


# ---- shared instance ------------------------------------------------------------------------

_eyes: Eyes | None = None
starting: threading.Thread | None = None   # gets Claude, and so the eyes, ready at a start


def configure(client, model: str, cancel: threading.Event | None = None) -> None:
    """Called by the app once the Claude brain works."""
    global _eyes
    _eyes = Eyes(client, model, cancel)


def get() -> Eyes | None:
    return _eyes


def ready() -> bool:
    """They are on. In the first seconds after a start they still come up (2026-12-25)."""
    if get() is None and starting is not None and starting is not threading.current_thread():
        starting.join(10)
    return get() is not None


def fallback(job: str, hwnd: int, check=None, page_ok=None,
             what: str = "it") -> tuple[bool, Result | None]:
    """The eyes as the last try when the normal way didn't work (design note:
    "I would rather the eyes work on any stuff where it's probably not picking up with
    the normal one"). Only for media apps (Netflix, YouTube, Spotify, the video player),
    never chats or mail: a click there could send something. The island shows that
    Jarvis is looking while they work. Returns (worked, result): worked = check() after
    the eyes (their own DONE when there's no check); (False, None) if they aren't ready."""
    e = get()
    if e is None:
        log.info("eyes: not ready, so no second try for %s", what)
        return False, None
    from . import progress
    progress.say("Looking at the screen", f"{what}: clicking it myself")
    res = e.run(job, hwnd, page_ok=page_ok)
    log.info("eyes: %s -> ok=%s said=%s stopped=%r steps=%d actions=%s cost=$%.4f",
             what, res.ok, res.said, res.stopped, res.steps, res.actions, e.cost_usd())
    if check is None or res.said in ("NOT_FOUND", "PROFILE"):   # nothing was clicked
        return res.ok, res
    progress.say("Checking", f"{what}: did it work?")
    return bool(check()), res
