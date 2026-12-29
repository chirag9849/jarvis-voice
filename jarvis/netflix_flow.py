"""Netflix's player, by its known states, without the eyes in the common cases (owner, 21 Nov
2026: "you know the 2-3 states Netflix is in, in which you have to do what").

Titles by name are jarvis.streaming_flow's; here is what only Netflix needs. A player shows nothing
to Windows until the mouse moves, so it is started by a click on its middle. Before that click
Windows' own OCR (CPU, free) reads the middle of the page: "Who's watching?" goes to
jarvis.profiles, an account or plan message is never clicked, and "Are you still watching?" gets its
"Continue watching".

The states (the address of the Netflix tab, plus Windows' media list):
  1. a player is listed: playing -> nothing to do; paused -> browser.play_session
  2. /watch/<id> with no player listed (a slept or reloaded tab, autoplay blocked): wait a moment
     for a player that starts by itself, else click the middle of the page, checked (resume)
  3. a title's id: netflix.com/watch/<id> starts it, a series where he left off (play_id)
  4. a sign-in or account page: never clicked (a design rule); the box says what to do

Every step is checked; the eyes are the last try (browser.netflix_eyes_play). Everything that
touches the world goes through a Desktop; tests pass a fake one, or patch DESKTOP.
"""
from __future__ import annotations

import ctypes
import logging
import re
import time
from dataclasses import dataclass
from ctypes import wintypes

from . import whichbrowser

log = logging.getLogger("jarvis")
user32 = ctypes.windll.user32

POLL_S = 0.15            # how often the media list is read while waiting
CONFIRM_S = 0.3          # still playing this much later (Netflix can bounce back to paused)
SWITCH_WAIT_S = 0.5      # a background tab just shown: a moment for a player to appear
ASLEEP_WAIT_S = 4.0      # a sleeping tab reloads when shown: wait longer before clicking
# After a click, how long a playing player has to show up. 2.0 until 2026-11-22 12:48:
# Netflix took ~3 s to start after the first click, so the second click paused it ("it
# opened Netflix, played it, and then paused it").
CHECK_S = 4.0
CLICKS = 2               # clicks on the player's centre before the eyes look
URL_EVERY_S = 0.6        # while waiting, the address is read this often (~50-300 ms each)
STOPPED = "I stopped."   # the stop word or his own click: never None (no full screen)
SOUND = 0.003            # Brave louder than this counts as playing (no media list)

_HOST = r"^(?:https?://)?(?:www\.)?netflix\.com(?:/[a-z]{2}(?:-[a-z]{2})?)?"
_WATCH = re.compile(_HOST + r"/watch/(\d+)", re.I)
_TITLE = re.compile(_HOST + r"/title/(\d+)", re.I)
_JBV = re.compile(r"[?&]jbv=(\d+)", re.I)
_SEARCH = re.compile(_HOST + r"/search\b", re.I)
_NETFLIX_HOST = re.compile(_HOST + r"(?:[/?#]|$)", re.I)


@dataclass(frozen=True)
class Page:
    kind: str            # watch | details | search | browse | never | other | none
    id: str = ""         # the Netflix id (watch, details)
    url: str = ""


def page(url: str | None) -> Page:
    """Which Netflix state an address shows. "never": a page nothing may click on
    (profiles, sign-in, account...: browser._NETFLIX_NEVER, and pages Netflix's own
    allowed list doesn't name)."""
    from . import browser
    u = (url or "").strip()
    if not u:
        return Page("none")
    if not _NETFLIX_HOST.match(u):
        return Page("other", url=u)
    path = re.split(r"[?#]", u, maxsplit=1)[0]
    if browser._NETFLIX_NEVER.search(path) or not browser._NETFLIX_OK.match(u):
        return Page("never", url=u)
    m = _WATCH.match(u)
    if m:
        return Page("watch", m.group(1), u)
    m = _TITLE.match(u) or _JBV.search(u)
    if m:
        return Page("details", m.group(1), u)
    if _SEARCH.match(u):
        return Page("search", url=u)
    return Page("browse", url=u)


def id_of(url: str | None) -> str | None:
    """The id in a Netflix watch / details link, else None."""
    p = page(url)
    return p.id if p.kind in ("watch", "details") else None


def tab_asleep(tab) -> bool:
    """A Brave tab without "Memory usage" in its name has no page loaded (Brave put it
    to sleep): showing it reloads Netflix, which takes a few seconds."""
    name = getattr(tab, "Name", None) if tab is not None else None
    return isinstance(name, str) and bool(name) and "memory usage" not in name.lower()


def wait_after_switch(tab) -> float:
    return ASLEEP_WAIT_S if tab_asleep(tab) else SWITCH_WAIT_S


# ---- the real world -------------------------------------------------------------------

class Desktop:
    """Brave, Windows' media list and the mouse, for real. Each method looks up the
    browser function it uses when called, so tests that patch browser.* reach here too."""

    def clock(self) -> float:
        return time.monotonic()

    def sleep(self, s: float) -> None:
        time.sleep(s)

    def say(self, status: str, text: str) -> None:
        from . import progress
        progress.say(status, text)

    def sessions(self):
        """Netflix's media sessions (a list), or None when the list can't be read."""
        from . import browser
        return browser._netflix_sessions()

    def brave_sound(self) -> float:
        from . import browser
        try:
            return browser._brave_sound(0.3)
        except Exception:
            return 0.0

    def site_sounding(self) -> bool:
        """A Netflix tab carries Brave's "Audio playing" mark (browser.site_sounding,
        ~5-50 ms): it plays even when Windows' media list doesn't say so."""
        from . import browser
        try:
            return browser.site_sounding("netflix")
        except Exception:
            return False

    def other_brave_playing(self) -> bool:
        """Another video in Brave (YouTube...) is playing: then Brave's sound isn't
        Netflix's."""
        from .media import shared
        try:
            return any(s.browser and s.playing and s.site != "netflix"
                       for s in shared().sessions())
        except Exception:
            return True                           # can't tell: don't trust the sound

    def url(self, win) -> str:
        from . import browser
        try:
            u = browser.active_url(win, wait=0.3)
        except Exception:
            return ""
        return u if isinstance(u, str) else ""

    def title(self, hwnd) -> str:
        from .control import _title
        try:
            t = _title(hwnd)
        except Exception:
            return ""
        return t if isinstance(t, str) else ""

    def front(self) -> int:
        return user32.GetForegroundWindow()

    def is_brave(self, hwnd) -> bool:
        from .control import _exe
        try:
            return _exe(hwnd) == whichbrowser.exe()
        except Exception:
            return False

    def bring_up(self, win) -> bool:
        from . import browser
        return bool(browser._bring_up(win))

    def play_paused(self, s):
        """A paused Netflix player: browser.play_session (key, click, eyes, checked)."""
        from . import browser
        from .media import shared
        return browser.play_session(shared(), s)

    def warm(self) -> None:
        """Start the OCR helper in the background (~0.9 s the first time) while the flow
        waits for a player, so the look before a click takes only ~0.2 s."""
        import threading

        def go():
            try:
                helper = _ocr_helper()
                if getattr(helper, "_proc", None) is None:
                    import numpy as np
                    helper.recognize(np.zeros((16, 16), np.uint8))
            except Exception:
                log.debug("netflix: OCR warm-up failed", exc_info=True)
        threading.Thread(target=go, daemon=True, name="netflix-ocr-warm").start()

    def gray(self, region):
        """The screen rectangle as one gray byte a pixel (what OCR reads)."""
        from . import eyes
        return gray_of(eyes.capture(region))

    def recognize(self, gray) -> list[dict]:
        return _ocr_helper().recognize(gray)

    def ocr(self, region) -> list[dict]:
        """Windows' own OCR (on the CPU, free) of a screen rectangle: lines {"t": text,
        "w": [[word, x, y, w, h], ...]} in pixels of that rectangle. Raises if it can't."""
        return self.recognize(self.gray(region))

    def click_play(self, win) -> bool | str:
        """Read the middle of the page (local OCR), then left-click it and put the cursor
        back: Netflix's "Continue Watching" button when it asks, else the middle of the
        page (what the eyes clicked every time). Never on "Who's watching?" or an account
        / plan message (a design rule): then the box's text instead. False when it can't look or
        that Brave window isn't in front."""
        from . import eyes
        try:
            hwnd = int(win.NativeWindowHandle)
        except Exception:
            return False
        eyes._per_monitor_dpi()              # physical pixels, like the eyes' clicks
        area = _page_area(win, eyes.window_rect(hwnd))
        if area is None:
            log.info("netflix: no page area to click in")
            return False
        region = _middle(area)
        try:
            lines = self.ocr(region)
        except Exception as e:
            log.info("netflix: couldn't read the page (%s); not clicking", e)
            return False
        kind, point = judge_words(lines, region)
        if kind == "gate":
            log.info("netflix: the page asks who's watching; not clicking the player")
            return False
        if kind == "account":
            log.info("netflix: the page shows an account / plan message; not clicking")
            return ACCOUNT_NOTE
        if point is None:
            point = ((area[0] + area[2]) // 2, (area[1] + area[3]) // 2)
        if user32.GetForegroundWindow() != hwnd:
            return False
        return _click_at(hwnd, *point)


def gray_of(rgb):
    """An RGB picture (h, w, 3) as gray bytes (ITU-R 601 weights). The sums are done in
    32 bits: in 16 bits (until 2026-11-27) 255 * 587 wrapped round, so every pixel
    brighter than ~65 folded back down (white text came out as 58 on Netflix's 20 dark
    background, grey names as 62) and OCR read little or nothing on dark pages."""
    import numpy as np
    img = np.asarray(rgb).astype(np.uint32)
    g = (img[..., 0] * 299 + img[..., 1] * 587 + img[..., 2] * 114) // 1000
    return np.clip(g, 0, 255).astype(np.uint8)


_OCR = None


def _ocr_helper():
    """The OCR helper labels.py uses (one PowerShell process, closed with Jarvis); ours
    when labels hasn't started one."""
    global _OCR
    from . import labels
    inst = getattr(labels, "_inst", None)
    helper = getattr(getattr(inst, "_desk", None), "ocr_helper", None)
    if helper is not None:
        return helper
    if _OCR is None:
        _OCR = labels.OcrHelper()
    return _OCR


# Words on the page that mean "never click here" (a design rule) or "click this one".
_GATE = re.compile(r"who\W{0,2}s?\s*watching|manage\s*profiles?|add\s*profile", re.I)
_ACCOUNT = re.compile(r"too many (?:people|devices|screens|streams)|upgrade (?:your )?plan|"
                      r"update (?:your )?payment|your membership|netflix household|"
                      r"part of (?:the|your) (?:netflix )?household|sign in", re.I)
_CONTINUE = re.compile(r"^\W*(?:(?:yes,? )?(?:continue|keep|still)\s*(?:watching|playing)|yes,? continue|resume)"
                       r"\W*$", re.I)
ACCOUNT_NOTE = ("Netflix is showing an account or plan message, which I don't click "
                "through. Look at it there.")


def judge_words(lines, region) -> tuple[str, tuple[int, int] | None]:
    """What OCR read in the middle of the page: ("gate" | "account" | "continue" | "",
    the point to click for "continue" in screen pixels, else None)."""
    text = " ".join(str(ln.get("t", "")) for ln in lines or [] if isinstance(ln, dict))
    if _GATE.search(text):
        return "gate", None
    if _ACCOUNT.search(text):
        return "account", None
    for ln in lines or []:
        if not isinstance(ln, dict) or not _CONTINUE.match(str(ln.get("t", ""))):
            continue
        words = [w for w in ln.get("w") or [] if isinstance(w, (list, tuple)) and len(w) >= 5]
        if not words:
            continue
        x0 = min(w[1] for w in words)
        y0 = min(w[2] for w in words)
        x1 = max(w[1] + w[3] for w in words)
        y1 = max(w[2] + w[4] for w in words)
        return "continue", (region[0] + (x0 + x1) // 2, region[1] + (y0 + y1) // 2)
    return "", None


def _doc_rect(win):
    """The web page's rectangle in a Brave window, or None: the largest DocumentControl
    (a side panel, such as Brave's assistant, is a smaller page of its own)."""
    import uiautomation as auto
    best, area = None, 0
    try:
        for ctrl, _ in auto.WalkControl(win, maxDepth=12):
            if ctrl.ControlTypeName == "DocumentControl":
                r = ctrl.BoundingRectangle
                a = max(0, r.right - r.left) * max(0, r.bottom - r.top)
                if a > area:
                    best, area = (r.left, r.top, r.right, r.bottom), a
    except Exception:
        log.debug("netflix: couldn't read the page's rectangle", exc_info=True)
    return best


def _page_area(win, rect) -> tuple[int, int, int, int] | None:
    """The page's rectangle (below Brave's toolbar), else the window's. None for a
    window too small to hold a player."""
    left, top, right, bottom = rect
    if right - left < 200 or bottom - top < 150:
        return None
    doc = _doc_rect(win)
    if doc is not None:
        dl, dt, dr, db = doc
        if (dr - dl >= 200 and db - dt >= 150 and dl >= left - 10 and dt >= top - 10
                and dr <= right + 10 and db <= bottom + 10):
            return dl, dt, dr, db
    return left, top, right, bottom


def _middle(area) -> tuple[int, int, int, int]:
    """The part of the page OCR reads: where "Who's watching?", its profiles and
    "Manage Profiles", or a "Continue Watching" question sit (a sixth in from each
    side and from the top, an eighth up from the bottom)."""
    left, top, right, bottom = area
    w, h = right - left, bottom - top
    return left + w // 6, top + h // 6, right - w // 6, bottom - h // 8


def _click_at(hwnd: int, x: int, y: int, what: str = "the player") -> bool:
    cursor = wintypes.POINT()
    user32.GetCursorPos(ctypes.byref(cursor))
    try:
        if user32.GetForegroundWindow() != hwnd:
            return False
        user32.SetCursorPos(int(x), int(y))
        time.sleep(0.05)
        user32.mouse_event(0x0002, 0, 0, 0, 0)       # left down
        user32.mouse_event(0x0004, 0, 0, 0, 0)       # left up
        time.sleep(0.05)
        log.info("video page: clicked %s at %d,%d", what, x, y)
        return True
    finally:
        user32.SetCursorPos(cursor.x, cursor.y)


DESKTOP = Desktop()


def _desk(d):
    return d if d is not None else DESKTOP


# ---- checks ---------------------------------------------------------------------------

def _playing_now(d, sound: bool = False) -> bool:
    """sound: Brave's own sound counts too (after a click). Windows' media list can lag
    behind a click: 2026-11-21 20:30 it still said Paused while Netflix played, and the
    eyes ran 9 s ($0.0009) only to find it playing. Not when another Brave video plays."""
    ss = d.sessions()
    if ss is not None and any(s.playing for s in ss):
        return True
    # Its tab's "Audio playing" mark (2026-11-21): the media list often lists no Netflix
    # at all while it plays, and a click on a playing player pauses it.
    tab = getattr(d, "site_sounding", None)
    if tab is not None and tab():
        return True
    if ss is None:                           # no media list: Brave's sound says it
        return d.brave_sound() > SOUND
    if sound and d.brave_sound() > SOUND:
        other = getattr(d, "other_brave_playing", None)
        return not (other() if other is not None else True)
    return False


def _stopped(cancel) -> bool:
    """The stop word ("terminate") or his own click/key stopped the command."""
    try:
        return cancel is not None and bool(cancel.is_set())
    except Exception:
        return False


def _wait_playing(d, wait_s: float, win, cancel=None) -> bool | str:
    """True once a Netflix player plays (and still does CONFIRM_S later) within wait_s; False if not, or when the page
    went to one nothing may click on (who's watching, sign-in). A stop ends it with STOPPED."""
    end = d.clock() + wait_s
    look_at = d.clock()                      # the address is read every URL_EVERY_S
    while True:
        if _stopped(cancel):
            return STOPPED
        if _playing_now(d, sound=True):
            d.sleep(CONFIRM_S)
            if _playing_now(d, sound=True):
                return True
        if d.clock() >= look_at:
            look_at = d.clock() + URL_EVERY_S
            if page(d.url(win)).kind == "never":
                log.info("netflix: the page went to one I never click on")
                return False
        if d.clock() >= end:
            return False
        d.sleep(POLL_S)


def _why_not_click(win, d) -> str:
    """"" when a click on the player is allowed, else why not."""
    hwnd = win.NativeWindowHandle
    if d.front() != hwnd:
        return "Brave isn't in front"
    if not d.is_brave(hwnd):
        return "the window isn't Brave"
    url = d.url(win)
    if url:
        kind = page(url).kind
        return "" if kind == "watch" else f"not Netflix's player page ({kind})"
    return "" if d.title(hwnd).startswith("Netflix") else "not Netflix"     # full screen hides the address


def click_until_playing(win, d=None, clicks: int = CLICKS, cancel=None) -> bool | str:
    """Click the middle of Netflix's player page until it plays: True when it plays, False when it didn't, or a message
    (an account page, or STOPPED). Never clicks a Netflix that plays (a click would pause it)."""
    d = _desk(d)
    for n in range(clicks):
        if _stopped(cancel):
            return STOPPED
        # After a click Brave's own sound counts too: a player that started late must
        # never get a second click (it pauses it, 2026-11-22 12:48).
        if _playing_now(d, sound=n > 0):
            log.info("netflix: playing")
            return True
        why = _why_not_click(win, d)
        if why:
            log.info("netflix: not clicking (%s)", why)
            return False
        clicked = d.click_play(win)
        if isinstance(clicked, str):             # an account message
            return clicked
        if not clicked:
            log.info("netflix: the click didn't happen")
            return False
        log.info("netflix: clicked the player's centre (try %d)", n + 1)
        got = _wait_playing(d, CHECK_S + 0.5 * n, win, cancel)
        if got:
            return got
    return False


# ---- the states -----------------------------------------------------------------------

def resume(win, wait_s: float = 0.0, d=None, cancel=None) -> str | None:
    """State 2: Netflix on /watch/ with no player listed. A moment for a player that
    starts by itself (wait_s: a tab just shown), a paused one goes to play_session, else
    the player's centre is clicked, checked; the eyes as the last try. None when it
    plays, else a message for the box (never None after a stop: no full screen then)."""
    d = _desk(d)
    d.say("Working on it", "Netflix: starting it")
    d.warm()
    front = d.bring_up(win)
    end = d.clock() + wait_s
    while True:
        if _stopped(cancel):
            return STOPPED
        ss = d.sessions()
        if ss:
            if any(s.playing for s in ss):
                log.info("netflix: started by itself")
                return None
            paused = next((s for s in ss if s.status == "Paused"), None)
            if paused is not None:
                log.info("netflix: a paused player showed up; playing it")
                return d.play_paused(paused)
        if d.clock() >= end:
            break
        d.sleep(POLL_S)
    if front:
        got = click_until_playing(win, d, cancel=cancel)
        if got is True:
            return None
        if isinstance(got, str):
            return got
    if _stopped(cancel):
        return STOPPED
    from .browser import NETFLIX_STUCK
    from .tools import Failed
    return Failed(NETFLIX_STUCK)


def warm(d=None) -> None:
    """Get the look before a click ready while something else waits (play_session)."""
    _desk(d).warm()


def click_paused(win, d=None) -> bool:
    """State 1 after Netflix's space key did nothing: one click on the player's centre, checked."""
    return click_until_playing(win, d, clicks=1) is True


# ---- titles ---------------------------------------------------------------------------
