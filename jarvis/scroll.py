"""Scroll the window in front (design note, after "Scroll" was dropped about ten
times between 19:30 and 20:01 while "Scroll tab" only ever scrolled Brave: "if I'm asking
it to scroll, it basically means whatever is open right now on the screen is something
you scroll one ... full page notch").

Action `scroll {direction: "down" | "up" | "left" | "right", pages: 1-10, amount: "page" | "bit"}`:

- the window in front (GetForegroundWindow), whatever app it is. Not Jarvis's own window,
  not the desktop / taskbar, not a video player (the wheel changes the volume there), not
  a minimized window, and nothing while a GPU game runs (rule 31: the wheel switches
  weapons in a game);
- the mouse wheel (SendInput, MOUSEEVENTF_WHEEL) over the middle of the window's client
  area: the cursor is saved, moved there, the wheel turns, the cursor goes back at once
  (the same as jarvis.eyes). His own clicks / keys still stop a command: the wheel is
  software input, which jarvis.inputwatch ignores;
- one "page" = enough notches for ~85% of the window's height at ~100 px a notch (scaled
  by the window's DPI), at least 3; "bit" = 3 notches. `pages` repeats it;
- left and right: the wheel sideways where his pointer is, as one row of many is meant (the
  middle when it is outside the window). Most places don't go sideways, so the strip around
  that point is compared before and after, and it says so when nothing moved.

Fixed phrases only (a design rule): the whole request must be a scroll request ("scroll",
"scroll down a bit", "scroll the page up", "page down", "neeche scroll karo", "keep
scrolling"); talk about scrolling ("I was scrolling Instagram", "stop scrolling", "the
scroll bar") is not. A second hearing must decide the same.

Every Windows call is in `_Win32` (`WIN`), so tests pass a fake and never touch the real
mouse or windows. Off until `enable()` (app startup).
"""
from __future__ import annotations

import logging
import os
import re
import time

from . import timing

log = logging.getLogger("jarvis.scroll")

ACTIONS = frozenset({"scroll"})
DEFAULTS = {"enabled": True}

NOTCH = 120                 # WHEEL_DELTA
PX_PER_NOTCH = 100          # what one notch moves in most apps at 100% scaling
PAGE_SHARE = 0.85           # one "page" = this share of the window's height
MIN_NOTCHES = 3
MAX_NOTCHES = 25            # per page
BIT_NOTCHES = 3
MAX_PAGES = 10
WAYS = ("down", "up", "left", "right")
STRIP_PX = 150              # sideways: this much above and below the pointer is compared
PAGE_GAP_S = 0.12           # between pages (smooth-scrolling apps)
SETTLE_S = 0.05             # wheel delivered before the cursor goes back

SHELL_CLASSES = {"Progman", "WorkerW", "Shell_TrayWnd", "Shell_SecondaryTrayWnd"}
# The wheel turns the volume in these, it doesn't scroll.
NO_SCROLL_EXES = {"vlc.exe", "mpc-hc.exe", "mpc-hc64.exe", "mpc-be.exe", "mpc-be64.exe",
                  "potplayer.exe", "potplayermini.exe", "potplayermini64.exe",
                  "potplayer64.exe", "wmplayer.exe", "mpv.exe"}

_cfg: dict = dict(DEFAULTS)
_on = False


def enable(cfg: dict | None = None) -> None:
    global _cfg, _on
    _cfg = dict(DEFAULTS, **(cfg or {}))
    _on = bool(_cfg.get("enabled", True))


def disable() -> None:
    global _cfg, _on
    _cfg, _on = dict(DEFAULTS), False


def enabled() -> bool:
    return _on


# ---- the words ---------------------------------------------------------------------------

_SCROLL = r"scro{1,2}l{1,3}"                       # scroll, scrol, scrolll, scrool (typed)
_SCROLLING = r"scro{1,2}l{1,3}ing"
_N = (r"\d{1,2}|one|two|three|four|five|six|seven|eight|nine|ten|a|an|ek|teen|char|chaar|"
      r"paanch|panch|a few|few|a couple of|a couple")
_NUM = {"one": 1, "two": 2, "three": 3, "four": 4, "five": 5, "six": 6, "seven": 7,
        "eight": 8, "nine": 9, "ten": 10, "a": 1, "an": 1, "ek": 1, "do": 2, "teen": 3,
        "char": 4, "chaar": 4, "paanch": 5, "panch": 5,
        "a few": 3, "few": 3, "a couple of": 2, "a couple": 2}     # as commands._word_number

# (kind, regex) tried in order at the start of what's left; each must end at a word end.
_PIECES = [
    ("down", r"down(?:wards?)?|downward|neeche|niche|neche|nichey|nichhe|nichay|neechay"),
    ("up", r"up(?:wards?)?|upward|upar|uppar|oopar|ooper|upper"),
    ("left", r"(?:to(?:wards)? the )?left|baa?ye(?:in|n)?"),
    ("right", r"(?:to(?:wards)? the )?right|daa?ye(?:in|n)?"),
    # "do baar" (twice) before the Hindi "kar do"
    ("times", rf"(?:by )?(?P<n>{_N}|do) (?:more )?(?:times?|baar|bar)"),
    ("times", r"(?P<w>twice|thrice|once)"),
    ("pages", rf"(?:by )?(?:(?P<n>{_N}|do) )?(?:full |whole |entire )?pages?"
              r"(?: notch(?:es)?)?"),
    ("bit", r"(?:just )?(?:a )?(?:tiny |little |small |wee )*(?:bit|little|touch|notch|smidge)"
            r"(?: (?:more|aur))?|slightly|thoda(?: sa)?(?: (?:aur|more))?|halka sa"),
    ("times", r"(?P<n>a few|a couple) more"),      # 2026-12-25: was one page
    ("more", r"(?:some |a little |aur )?more|again|further|aur|phir se|ek baar aur"),
    ("obj", r"(?:(?:the|this|that|my|current) )?(?:tabs?|tav|page|window|screen|list|feed|"
            r"chat|document|doc|app|thing|site|website|pdf|article)|it|this|that|here"),
    ("hindi", r"kar(?:o|do|de|dena|en|ein|iye|na)?(?: (?:do|de|dena|na|dijiye))?|kijiye|"
              r"kijie|karke"),
    ("tail", r"na|yaar|bro|jarvis|please|now|for me|quickly"),
    ("count", rf"(?P<n>\d{{1,2}})"),               # "scroll down 3"
]
_PIECE_RX = [(kind, re.compile(rf"(?:{rx})(?= |$)")) for kind, rx in _PIECES]
_LEAD = re.compile(r"^(?:(?:can you|could you|please|just|jarvis|okay|ok|go|hey|bro|yaar|"
                   r"now) )+")

# "page down", "go down a page", "move one page up", "press page down"
_PAGE_KEY = re.compile(rf"^(?:(?:go|move|press|hit|do) )?(?:(?:one|a|1|ek) )?page "
                       rf"(?P<d>down|up)(?: (?:key|button))?"
                       rf"(?: (?:(?P<n>{_N}) times?|(?P<n2>\d{{1,2}}|twice)))?$")
_GO_PAGE = re.compile(rf"^(?:go|move|jump) (?P<d>down|up) (?:by )?(?P<n>{_N}) pages?$|"
                      rf"^(?:go|move|jump) (?P<n2>{_N}) pages? (?P<d2>down|up)$")


def _norm(text: str) -> str:
    from .commands import normalize
    return normalize(re.sub(r"\bright now\b", "now", text or "", flags=re.I))      # normalize leaves "right" of it


def _count(word: str | None) -> int | None:
    if not word:
        return None
    w = word.strip()
    if w.isdigit():
        return int(w)
    return _NUM.get(w)


def _result(direction: str, pages: int, bit: bool) -> tuple[str, dict]:
    pages = max(1, int(pages or 1))                  # plan() keeps to MAX_PAGES and says so
    return "scroll", {"direction": direction, "pages": pages,
                      "amount": "bit" if bit else "page"}


def _pieces(words: str, got: dict) -> bool:
    """Read `words` as scroll pieces into `got`; False on anything else."""
    rest = words.strip()
    while rest:
        for kind, rx in _PIECE_RX:
            m = rx.match(rest)
            if not m:
                continue
            g = m.groupdict()
            if kind in WAYS:
                if got["dir"] not in (None, kind):
                    return False                     # "scroll up down"
                got["dir"] = kind
            elif kind in ("times", "pages", "count"):
                n = _count(g.get("n")) if g.get("n") else \
                    {"twice": 2, "thrice": 3, "once": 1}.get(g.get("w") or "")
                if kind == "pages":
                    got["page_word"] = True
                    n = n or 1
                if n is None:
                    return False
                if got["n"] is not None and got["n"] != n:
                    return False
                got["n"] = n
            elif kind == "bit":
                got["bit"] = True
            elif kind == "obj":
                got["obj"] += 1
                if got["obj"] > 1:
                    return False
            rest = rest[m.end():].strip()
            break
        else:
            return False
    return True


def _parse(t: str) -> tuple[str, dict] | None:
    """(action, args) for one normalized request, else None."""
    for form in (t, _LEAD.sub("", t).strip()):
        m = _PAGE_KEY.match(form)
        if m:
            n = m.group("n") or m.group("n2")
            return _result(m.group("d"), 2 if n == "twice" else _count(n) or 1, False)
        m = _GO_PAGE.match(form)
        if m:
            d = m.group("d") or m.group("d2")
            return _result(d, _count(m.group("n") or m.group("n2")) or 1, False)
    t = _LEAD.sub("", t).strip()
    if not t:
        return None
    words = t.split()
    idx = [i for i, w in enumerate(words) if re.fullmatch(_SCROLL, w)]
    ing = [i for i, w in enumerate(words) if re.fullmatch(_SCROLLING, w)]
    if len(idx) + len(ing) != 1:
        return None
    if ing:
        # "keep scrolling", "continue scrolling (down)", "start scrolling": only after
        # those words ("I was scrolling", "stop scrolling", "doom scrolling" aren't asks).
        i = ing[0]
        if i != 1 or words[0] not in ("keep", "continue", "start"):
            return None
        before = ""
    else:
        i = idx[0]
        before = " ".join(words[:i])
    after = " ".join(words[i + 1:])
    got = {"dir": None, "n": None, "bit": False, "obj": 0, "page_word": False}
    if before:
        # Hinglish puts the direction first ("neeche scroll karo", "thoda upar scroll
        # karo"); an object or Hindi verb never comes before the scroll word.
        probe = dict(got)
        if not _pieces(before, probe) or probe["obj"]:
            return None
        if re.search(r"\b(?:kar\w*|kijiye|kijie|na|yaar|bro|jarvis|then)\b", before):
            return None
        got = probe
    if not _pieces(after, got):
        return None
    if got["bit"] and got["page_word"]:
        return None                                  # "a bit of a page": unclear
    return _result(got["dir"] or "down", got["n"] or 1, got["bit"])


def _one_request(text: str) -> str:
    """ "Scroll. Scroll." / "Scroll down. Scroll down." -> one request; else the words."""
    parts = [_norm(p) for p in re.split(r"[.!?]+", text or "")]
    parts = [p for p in parts if p]
    if len(parts) > 1 and len(set(parts)) == 1:
        return parts[0]
    return _norm(text)


def match(text: str, alt: str | None = None) -> tuple[str, dict] | None:
    if not _on:
        return None
    t = _one_request(text)
    if not t:
        return None
    got = _parse(t)
    if got is None:
        return None
    if alt and alt.strip():
        a = _one_request(alt)
        if a and _parse(a) != got:
            return None                              # the other hearing says otherwise
    return got


def asks(text: str, alt: str | None = None) -> tuple[str, dict] | None:
    return match(text, alt)


# ---- Windows -----------------------------------------------------------------------------

class _Win32:
    """The real Windows calls (tests pass a fake with the same methods)."""

    def __init__(self):
        self._u32 = None

    def _user32(self):
        if self._u32 is None:
            import ctypes
            from ctypes import wintypes
            u = ctypes.WinDLL("user32", use_last_error=True)
            u.GetForegroundWindow.restype = wintypes.HWND
            u.GetWindowThreadProcessId.argtypes = [wintypes.HWND,
                                                   ctypes.POINTER(wintypes.DWORD)]
            u.GetWindowThreadProcessId.restype = wintypes.DWORD
            u.IsIconic.argtypes = [wintypes.HWND]
            u.IsWindowVisible.argtypes = [wintypes.HWND]
            u.GetClassNameW.argtypes = [wintypes.HWND, wintypes.LPWSTR, ctypes.c_int]
            u.GetWindowTextW.argtypes = [wintypes.HWND, wintypes.LPWSTR, ctypes.c_int]
            u.GetClientRect.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.RECT)]
            u.ClientToScreen.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.POINT)]
            u.WindowFromPoint.argtypes = [wintypes.POINT]
            u.WindowFromPoint.restype = wintypes.HWND
            u.GetAncestor.argtypes = [wintypes.HWND, ctypes.c_uint]
            u.GetAncestor.restype = wintypes.HWND
            u.GetCursorPos.argtypes = [ctypes.POINTER(wintypes.POINT)]
            u.SetCursorPos.argtypes = [ctypes.c_int, ctypes.c_int]
            try:
                u.GetDpiForWindow.argtypes = [wintypes.HWND]
                u.GetDpiForWindow.restype = ctypes.c_uint
            except AttributeError:
                pass
            self._u32 = u
        return self._u32

    def foreground(self) -> int:
        return int(self._user32().GetForegroundWindow() or 0)

    def pid_of(self, hwnd: int) -> int:
        import ctypes
        from ctypes import wintypes
        pid = wintypes.DWORD(0)
        self._user32().GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
        return int(pid.value)

    def exe_of(self, pid: int) -> str:
        """The process's .exe name, lower case ("" when it can't be read)."""
        from .games import WinSources
        return os.path.basename(WinSources().path_of(pid) or "").lower()

    def title(self, hwnd: int) -> str:
        import ctypes
        buf = ctypes.create_unicode_buffer(1024)
        self._user32().GetWindowTextW(hwnd, buf, 1024)
        return buf.value

    def class_name(self, hwnd: int) -> str:
        import ctypes
        buf = ctypes.create_unicode_buffer(256)
        self._user32().GetClassNameW(hwnd, buf, 256)
        return buf.value

    def is_minimized(self, hwnd: int) -> bool:
        u = self._user32()
        return bool(u.IsIconic(hwnd)) or not bool(u.IsWindowVisible(hwnd))

    def client_rect(self, hwnd: int) -> tuple[int, int, int, int]:
        """(left, top, width, height) of the client area, in screen pixels."""
        import ctypes
        from ctypes import wintypes
        u = self._user32()
        r = wintypes.RECT()
        if not u.GetClientRect(hwnd, ctypes.byref(r)):
            return 0, 0, 0, 0
        p = wintypes.POINT(0, 0)
        u.ClientToScreen(hwnd, ctypes.byref(p))
        return int(p.x), int(p.y), int(r.right - r.left), int(r.bottom - r.top)

    def dpi(self, hwnd: int) -> int:
        try:
            return int(self._user32().GetDpiForWindow(hwnd) or 96)
        except Exception:
            return 96

    def root_at(self, x: int, y: int) -> int:
        from ctypes import wintypes
        u = self._user32()
        h = u.WindowFromPoint(wintypes.POINT(x, y))
        if not h:
            return 0
        return int(u.GetAncestor(h, 2) or h)         # GA_ROOT

    def get_cursor(self) -> tuple[int, int]:
        import ctypes
        from ctypes import wintypes
        p = wintypes.POINT()
        self._user32().GetCursorPos(ctypes.byref(p))
        return int(p.x), int(p.y)

    def set_cursor(self, x: int, y: int) -> None:
        self._user32().SetCursorPos(int(x), int(y))

    def picture(self, box: tuple[int, int, int, int]):
        from .eyes import capture
        return capture(box)

    def wheel(self, notches: int, sideways: bool = False) -> int:
        """`notches` wheel steps where the cursor is: + up, - down; sideways + right, - left. Returns events sent."""
        import ctypes

        from .agent import INPUT, _MOUSEINPUT

        n = abs(int(notches))
        if not n:
            return 0
        delta = NOTCH if notches > 0 else -NOTCH
        arr = (INPUT * n)()
        for k in range(n):
            arr[k].type = 0                          # INPUT_MOUSE
            arr[k].u.mi = _MOUSEINPUT(0, 0, ctypes.c_uint32(delta).value,
                                       0x1000 if sideways else 0x0800, 0, 0)
        u = self._user32()
        timing.effect()
        u.SendInput.argtypes = [ctypes.c_uint, ctypes.c_void_p, ctypes.c_int]
        return int(u.SendInput(n, ctypes.cast(arr, ctypes.c_void_p), ctypes.sizeof(INPUT)))

    def sleep(self, s: float) -> None:
        time.sleep(s)


WIN = _Win32()


def _gaming() -> bool:
    try:
        from . import games
    except Exception:
        return False
    try:
        return bool(games.is_playing())
    except Exception:
        log.exception("game check failed")
        return False


def notches_for(height_px: int, dpi: int = 96, amount: str = "page") -> int:
    """Wheel notches for one page (or one bit) of a client area this tall."""
    if amount == "bit":
        return BIT_NOTCHES
    logical = height_px * 96.0 / float(dpi or 96)
    n = round(PAGE_SHARE * logical / PX_PER_NOTCH)
    return max(MIN_NOTCHES, min(MAX_NOTCHES, int(n)))


def _way(direction) -> str:
    d = str(direction or "down").lower()
    return d if d in WAYS else "down"


def _point_in(win, hwnd: int, left: int, top: int, w: int, h: int, pid: int):
    """A point in the client area that really is this window (not something on top of
    it): the middle, else the middle of the upper or lower third."""
    for fy in (0.5, 1 / 3, 2 / 3):
        x, y = left + w // 2, top + int(h * fy)
        root = win.root_at(x, y)
        if root == hwnd or (root and win.pid_of(root) in (pid, os.getpid())):
            return x, y
    return None


def run(direction: str = "down", pages: int = 1, amount: str = "page", win=None) -> str:
    """Scroll the window in front. Returns the line for the box."""
    win = win or WIN
    direction = _way(direction)
    amount = "bit" if str(amount).lower() == "bit" else "page"
    try:
        pages = max(1, min(int(pages or 1), MAX_PAGES))
    except (TypeError, ValueError):
        pages = 1
    if _gaming():
        return "A game is running, so I didn't scroll (the wheel does things in games)."
    hwnd = win.foreground()
    if not hwnd:
        return "There's no window in front to scroll."
    pid = win.pid_of(hwnd)
    if pid == os.getpid():
        return "That's my own window, so there's nothing to scroll."
    if win.class_name(hwnd) in SHELL_CLASSES:
        return "There's no window in front to scroll, only the desktop."
    if win.is_minimized(hwnd):
        return "The window in front is minimized, so I didn't scroll."
    exe = win.exe_of(pid) if pid else ""
    if exe in NO_SCROLL_EXES:
        return "That's a video player: the wheel changes its volume, so I didn't scroll."
    left, top, w, h = win.client_rect(hwnd)
    if w <= 0 or h <= 0:
        return "I couldn't find where to scroll in that window."
    saved, side = win.get_cursor(), direction in ("left", "right")
    x, y = saved
    here = side and left <= x < left + w and top <= y < top + h and win.root_at(x, y) == hwnd
    point = saved if here else _point_in(win, hwnd, left, top, w, h, pid)
    if point is None:
        return "Something is over the window in front, so I didn't scroll."
    each = notches_for(w if side else h, win.dpi(hwnd), amount)
    sign = 1 if direction in ("up", "right") else -1
    sent, moved = 0, True
    strip = (left, max(top, point[1] - STRIP_PX), left + w, min(top + h, point[1] + STRIP_PX))
    try:
        win.set_cursor(*point)
        if side:
            win.sleep(PAGE_GAP_S)                    # what the pointer lights up isn't the scroll
            was = win.picture(strip)
        for p in range(pages):
            if p:
                win.sleep(PAGE_GAP_S)
            sent += win.wheel(sign * each, True) if side else win.wheel(sign * each)
        win.sleep(PAGE_GAP_S * 2 if side else SETTLE_S)
        if side:
            now = win.picture(strip)
            moved = was is None or now is None or was.shape != now.shape or (was != now).mean() > 0.01
    finally:
        win.set_cursor(*saved)
    log.info("scroll %s: %d x %d notches (%s) in %s at %s, sent %d", direction, pages, each,
             amount, exe or win.class_name(hwnd), point, sent)
    if sent == 0:
        return "Windows didn't take the scroll (that window may be running as admin)."
    if not moved:
        return f"Nothing moved {direction} there: it is at its end, or your pointer isn't on something that goes sideways."
    how = "a bit" if amount == "bit" else ("" if pages == 1 else f"{pages} pages")
    return f"Scrolled {direction}{' ' + how if how else ''}."


def plan(name: str, args: dict | None = None):
    if name not in ACTIONS:
        return None
    from .tools import Plan
    a = dict(args or {})
    direction = _way(a.get("direction"))
    amount = "bit" if str(a.get("amount") or "page").lower() == "bit" else "page"
    try:
        pages = max(1, min(int(a.get("pages") or 1), MAX_PAGES))
    except (TypeError, ValueError):
        pages = 1
    how = "a bit" if amount == "bit" else ("1 page" if pages == 1 else f"{pages} pages")
    if amount == "bit" and pages > 1:
        how += f" ×{pages}"
    if str(a.get("pages") or "").isdigit() and int(a["pages"]) > MAX_PAGES:
        how += ", the most at once"
    return Plan(f"Scroll  ·  {direction} {how}",
                lambda: run(direction, pages, amount))


COMMANDS = [
    {"bucket": "apps", "action": "scroll", "title": "Scroll the window in front",
     "say": ["scroll", "scroll down", "scroll up", "scroll down a bit",
             "scroll down 3 pages", "page down", "neeche scroll karo", "scroll right"],
     "does": "Scrolls whatever window is in front by about one page (down unless you say "
             "up), with the mouse wheel over its middle. The cursor goes back where it was. "
             "Left and right move the row that your pointer is on.",
     "notes": ["fixed phrase", "Hindi works", "works from Telegram too",
               "never while a game runs"]},
]
