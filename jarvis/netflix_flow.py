"""Netflix by its known states, without the eyes in the common cases.

Design note: "the Netflix thing that I ask it to do: it always looks at my screen,
then clicks. I think we can speed up the process much faster now because you know the
2-3 states Netflix is in, in which you have to do what." And: run locally, very little
graphics card, zero cost.

What Jarvis can read cheaply (checked read-only on 2026-11-21): Brave's address bar, its
tab names ("... - Memory usage - 585 MB"), window titles and Windows' media sessions.
Brave does NOT expose the web page itself to UI Automation (the page's document holds one
empty "NativeViewHost" pane), so Netflix's buttons and search results can't be read or
invoked; a click at a known place is the only page action. Before every click, Windows'
own OCR (CPU, free, the helper labels.py uses) reads the middle of the page: "Who's
watching?" (seen on a fresh Netflix page whose address wasn't a profiles page, 2026-11-18
23:33) or an account / plan message -> no click; "Continue Watching" -> that button.

The states (the address of the Netflix tab, plus Windows' media list):
  1. a Netflix player is listed: playing -> nothing to do; paused -> browser.play_session
     (Netflix's space key, then a click on the player's centre, then the eyes)
  2. /watch/<id> with no player listed (a slept or reloaded tab, autoplay blocked, the
     "weird pause"): bring the tab up, wait a moment for a player that starts by itself,
     else click the middle of the page (what the eyes did on every run: 2026-11-20 13:19,
     2026-11-21 03:12 and 12:59 all clicked the player's centre), checked: a playing
     player must show up; a second click only if nothing played
  3. a title's details (/title/<id>, ?jbv=<id> on browse or search): open
     netflix.com/watch/<id>, which starts that title (a series where he left off)
  4. a title asked ("play Breaking Bad on Netflix"): a link learned from an earlier run
     goes straight to /watch/<id>; else Netflix's search and the eyes (as before), and the
     show's id seen on the way is remembered for next time
  5. a sign-in or account page: never clicked (a design rule); the box says what to do. The
     profile picker ("Who's watching?", 2026-11-22) goes to jarvis.profiles: his saved
     profile is clicked (OCR, checked), else he is asked which one; never Manage / Add /
     Edit, a Kids profile or a profile lock
  6. no Netflix tab: tools asks "Which show?" after opening netflix.com/browse (as before)

Every step is checked; when the quick way doesn't start it, the eyes look as the last try
(browser.netflix_eyes_play). Netflix that Jarvis starts still goes full screen
(tools._then_full_screen).

Everything that touches the world goes through a Desktop (the real one below); tests pass
a fake one, or patch DESKTOP.
"""
from __future__ import annotations

import ctypes
import difflib
import logging
import re
import time
from dataclasses import dataclass, field
from ctypes import wintypes

from . import whichbrowser
from .names import name_words
from .sites import plain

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
AUTOPLAY_WAIT_S = 4.0    # a /watch page Jarvis just opened usually starts by itself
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
# "The Office Season 3 Episode 2": one episode, never a show's saved link.
_EPISODE = re.compile(r"(?i)\b(?:season|episode|ep)\b|\bs\d{1,2}\s*e\d{1,3}\b")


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


def watch_url(vid: str) -> str:
    return f"https://www.netflix.com/watch/{vid}"


def id_of(url: str | None) -> str | None:
    """The id in a Netflix watch / details link, else None."""
    p = page(url)
    return p.id if p.kind in ("watch", "details") else None


def blocked_message(url: str) -> str:
    """What the box says on a page Jarvis never clicks on."""
    path = re.split(r"[?#]", url or "", maxsplit=1)[0].lower()
    if "profile" in path:
        return "Netflix is asking who's watching. Pick your profile, then ask me again."
    if re.search(r"login|signin|sign-in", path):
        return "Netflix wants you to sign in first. Do that there, then ask me again."
    return "Netflix is on one of its account pages, which I don't touch. Start it there."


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

    def pause(self, sessions) -> None:
        from .media import shared
        shared().pause(list(sessions))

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

    def window(self, hwnd):
        import uiautomation as auto
        return auto.ControlFromHandle(hwnd)

    def netflix_window(self, wait_s: float):
        from . import browser
        return browser.netflix_window(wait_s=wait_s)

    def play_paused(self, s):
        """A paused Netflix player: browser.play_session (key, click, eyes, checked)."""
        from . import browser
        from .media import shared
        return browser.play_session(shared(), s)

    def eyes_play(self, win):
        from . import browser
        return browser.netflix_eyes_play(win)

    def profile_gate(self, win):
        """The "Who's watching?" page (jarvis.profiles): the saved profile clicked (the
        free OCR look, else the eyes: the page's address or OCR said it is the picker),
        a question, a message, or None (off / no picker)."""
        from . import profiles
        from .browser import netflix_picker_ok
        return profiles.handle("netflix", win, seen=True, page_ok=netflix_picker_ok,
                               url=self.url(win))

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

    last_stats = ""      # the last picture OCR got: size, brightness, spread (for the log)

    def gray(self, region):
        """The screen rectangle as one gray byte a pixel (what OCR reads)."""
        from . import eyes
        g = gray_of(eyes.capture(region))
        self.last_stats = picture_stats(g)
        return g

    def recognize(self, gray) -> list[dict]:
        return _ocr_helper().recognize(gray)

    def ocr(self, region) -> list[dict]:
        """Windows' own OCR (on the CPU, free) of a screen rectangle: lines {"t": text,
        "w": [[word, x, y, w, h], ...]} in pixels of that rectangle. Raises if it can't."""
        return self.recognize(self.gray(region))

    def page_area(self, win):
        """The page's rectangle on the screen (below Brave's toolbar), or None."""
        from . import eyes
        eyes._per_monitor_dpi()              # physical pixels, like the clicks
        return _page_area(win, eyes.window_rect(int(win.NativeWindowHandle)))

    def click_result(self, hwnd, point, what: str) -> bool:
        from .streaming_flow import _click_at as click
        return click(hwnd, point[0], point[1], what)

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
            from .profiles import Gate
            return Gate(blocked_message("netflix.com/ProfilesGate"))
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


def picture_stats(gray) -> str:
    """"1920x877 mean 21 sd 30": enough in the log to tell a blank capture from a page."""
    try:
        h, w = gray.shape[:2]
        return f"{w}x{h} mean {float(gray.mean()):.0f} sd {float(gray.std()):.0f}"
    except Exception:
        return ""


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
_CONTINUE = re.compile(r"^\W*continue\s*watching\W*$", re.I)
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


def _click_at(hwnd: int, x: int, y: int) -> bool:
    cursor = wintypes.POINT()
    user32.GetCursorPos(ctypes.byref(cursor))
    try:
        if user32.GetForegroundWindow() != hwnd:
            return False
        user32.SetCursorPos(x, y)
        time.sleep(0.05)
        user32.mouse_event(0x0002, 0, 0, 0, 0)       # left down
        user32.mouse_event(0x0004, 0, 0, 0, 0)       # left up
        time.sleep(0.05)
        log.info("netflix: clicked the player at %d,%d", x, y)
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


def _profile(win, d):
    """The profile picker handed to jarvis.profiles: None (off, or no picker shows), a
    profiles.Picked, a PickerAsk or a message."""
    fn = getattr(d, "profile_gate", None)
    if fn is not None:
        return fn(win)
    from . import profiles
    return profiles.handle("netflix", win, seen=True)


def _blocked(win, d, url: str) -> str:
    """A page never clicked on: the profile picker goes to jarvis.profiles first."""
    from .profiles import picker_url
    if win is not None and picker_url("netflix", url):
        got = _profile(win, d)
        if got is not None:
            return got
    return blocked_message(url)


def _wait_playing(d, wait_s: float, win=None, cancel=None) -> bool | str:
    """True once a Netflix player plays (and still does CONFIRM_S later) within wait_s;
    False if not. With `win`, its address is watched too: a page nothing may click on
    (who's watching, sign-in) ends the wait with the box's message. A stop ends it with
    STOPPED."""
    end = d.clock() + wait_s
    look_at = d.clock()                      # the address is read every URL_EVERY_S
    while True:
        if _stopped(cancel):
            return STOPPED
        if _playing_now(d, sound=True):
            d.sleep(CONFIRM_S)
            if _playing_now(d, sound=True):
                return True
        if win is not None and d.clock() >= look_at:
            look_at = d.clock() + URL_EVERY_S
            p = page(d.url(win))
            if p.kind == "never":
                log.info("netflix: the page went to one I never click on")
                got = _blocked(win, d, p.url)
                if not _back_on_player(got, win, d):
                    return got
                # His profile picked and Netflix went on to the player asked for: keep
                # waiting here (a run again would open a second tab).
                end = max(end, d.clock() + AUTOPLAY_WAIT_S)
        if d.clock() >= end:
            return False
        d.sleep(POLL_S)


def _back_on_player(got, win, d) -> bool:
    """A profile was just picked (profiles.Picked) and the tab shows Netflix's player."""
    from .profiles import Picked
    return isinstance(got, Picked) and page(d.url(win)).kind == "watch"


def _why_not_click(win, d) -> tuple[str, str | None]:
    """("", None) when a click on the player is allowed; else (why, message for the box
    or None = let the eyes try)."""
    hwnd = win.NativeWindowHandle
    if d.front() != hwnd:
        return "Brave isn't in front", None
    if not d.is_brave(hwnd):
        return "the window isn't Brave", None
    url = d.url(win)
    if url:
        p = page(url)
        if p.kind == "never":
            return "a page I never click on", _blocked(win, d, url)
        if p.kind != "watch":
            return f"not Netflix's player page ({p.kind})", None
    elif not d.title(hwnd).startswith("Netflix"):     # full screen hides the address
        return "not Netflix", None
    return "", None


def click_until_playing(win, d=None, clicks: int = CLICKS, cancel=None) -> bool | str:
    """Click the middle of Netflix's player page until it plays: True when it plays,
    False when it didn't (the eyes are next), or a message (a page never clicked on, or
    STOPPED). Never clicks a Netflix that plays (a click would pause it: he may have
    pressed play himself meanwhile)."""
    d = _desk(d)
    for n in range(clicks):
        if _stopped(cancel):
            return STOPPED
        # After a click Brave's own sound counts too: a player that started late must
        # never get a second click (it pauses it, 2026-11-22 12:48).
        if _playing_now(d, sound=n > 0):
            log.info("netflix: playing")
            return True
        why, msg = _why_not_click(win, d)
        if why:
            if _back_on_player(msg, win, d):     # the picker's own address, profile picked
                log.info("netflix: profile picked; back on the player")
                waited = _wait_playing(d, AUTOPLAY_WAIT_S, win, cancel)
                if waited:
                    return waited
                continue
            log.info("netflix: not clicking (%s)", why)
            return msg if msg is not None else False
        clicked = d.click_play(win)
        if isinstance(clicked, str):             # who's watching / an account message
            from .profiles import Gate
            if not isinstance(clicked, Gate):
                return clicked
            got = _profile(win, d)
            if got is None:
                return clicked
            if _back_on_player(got, win, d):
                # His profile is chosen and Netflix is back on the player: carry on here.
                log.info("netflix: profile picked; back on the player")
                waited = _wait_playing(d, AUTOPLAY_WAIT_S, win, cancel)
                if waited:
                    return waited
                continue
            return got
        if not clicked:
            log.info("netflix: the click didn't happen")
            return False
        log.info("netflix: clicked the player's centre (try %d)", n + 1)
        got = _wait_playing(d, CHECK_S + 0.5 * n, win, cancel)
        if got:
            if got is True:
                log.info("netflix: playing after the click")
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
    log.info("browser: no Netflix player; the eyes look for its play button")
    return d.eyes_play(win)


def play_id(vid: str, open_url, d=None, cancel=None) -> str | None:
    """States 3 and 4: open netflix.com/watch/<id> (a title's details, or a show he
    played before) and make sure it plays: Netflix usually starts it by itself; else
    the player's centre is clicked, then the eyes. A Netflix playing elsewhere is paused
    first (one at a time). open_url(url) opens a page in Brave (tools._browse: since
    2026-11-27 in the open Netflix tab, one Netflix tab, else a new one)."""
    d = _desk(d)
    if _stopped(cancel):
        return STOPPED
    d.say("Working on it", "Netflix: opening it")
    d.warm()
    playing = [s for s in (d.sessions() or []) if s.playing]
    if playing:
        log.info("netflix: pausing the Netflix that plays before opening another")
        d.pause(playing)
    url = watch_url(vid)
    open_url(url)
    hwnd = d.netflix_window(6.0)
    if hwnd is None:
        log.info("netflix: Brave didn't show Netflix after opening %s", url)
        return "I opened it on Netflix, but couldn't see it start. Press play there."
    win = d.window(hwnd)
    got = _wait_playing(d, AUTOPLAY_WAIT_S, win, cancel)
    if got is True:
        log.info("netflix: watch/%s started by itself", vid)
        return None
    if isinstance(got, str):
        return got
    got = click_until_playing(win, d, cancel=cancel)
    if got is True:
        return None
    if isinstance(got, str):
        return got
    if _stopped(cancel):
        return STOPPED
    log.info("netflix: watch/%s didn't start; the eyes look", vid)
    return d.eyes_play(win)


def showing_search(title: str, d=None) -> bool:
    """Brave in front shows Netflix's search for this title (a request run again after a
    profile pick uses it instead of opening a second tab)."""
    d = _desk(d)
    try:
        hwnd = d.front()
        if not hwnd or not d.is_brave(hwnd):
            return False
        url = d.url(d.window(hwnd))
    except Exception:
        return False
    if page(url).kind != "search":
        return False
    import urllib.parse
    q = urllib.parse.parse_qs(urllib.parse.urlsplit(
        url if "://" in url else "https://" + url).query).get("q") or [""]
    return _norm(q[0]) == _norm(title)


def warm(d=None) -> None:
    """Get the look before a click ready while something else waits (play_session)."""
    _desk(d).warm()


def click_paused(win, d=None):
    """State 1 after Netflix's space key did nothing: one click on the player's centre,
    checked. True when it plays; the profile picker's answer (profiles.PickerAsk /
    Picked, or a lock / Kids note) as it is, for play_session to hand on; else False."""
    got = click_until_playing(win, d, clicks=1)
    if got is True:
        return True
    from .profiles import PickerAsk, Picked
    if isinstance(got, (PickerAsk, Picked)):
        return got
    return False


# ---- learning titles ------------------------------------------------------------------

def _norm(text: str) -> str:
    return " ".join(name_words(plain((text or "").lower().replace("'s", ""))))


_SMALL = {"the", "a", "an", "of", "show", "series", "movie", "film", "tv", "netflix"}


def another_title(a: str, b: str) -> bool:
    """Two saved names (_norm) that are close but not the same show or film: a number only
    one has ("Extraction 2"), or a whole word more ("Money Heist Korea", "Suits LA")."""
    wa, wb = set(a.split()), set(b.split())
    extra = wa ^ wb
    return any(w.isdigit() for w in extra) or bool((wa < wb or wb < wa) and extra - _SMALL)


def names_episode(title: str) -> bool:
    return bool(_EPISODE.search(title or ""))


def saved_id(memory, title: str) -> str | None:
    """The Netflix id saved for this title (memory "shows": title -> link). An episode
    ("Season 3 Episode 2") only by its exact name; a show also by a close name."""
    shows = getattr(memory, "data", None)
    shows = shows.get("shows") if isinstance(shows, dict) else None
    if not isinstance(shows, dict) or not shows:
        return None
    want = _norm(title)
    if not want:
        return None
    table = {_norm(k): v for k, v in shows.items() if isinstance(v, str)}
    if want in table:
        return id_of(table[want])
    if names_episode(title):
        return None
    best, score = None, 0.0
    for k, v in table.items():
        if not k or names_episode(k) or another_title(k, want):
            continue
        short, long_ = sorted((k, want), key=len)
        r = difflib.SequenceMatcher(None, k, want).ratio()
        if short in long_ and len(short) >= max(4, 0.6 * len(long_)):
            r = max(r, 0.9)
        if r > score:
            best, score = v, r
    return id_of(best) if best is not None and score >= 0.85 else None


FIND_S = 12.0            # finding a title on Netflix's search, all of it: then he is asked
RESULTS_S = 2.0          # the free OCR look for the title among the results
OPEN_S = 1.5             # the title's details open this soon after a click on it


@dataclass
class IdNotes:
    """page_ok for the eyes on Netflix's search that also notes the ids the address
    shows on the way (the show's details: ?jbv=<id>), so a show played once goes
    straight to /watch/<id> the next time.

    2026-11-27 (Brooklyn Nine-Nine, 19:31 and 23:09: the eyes opened the show and then
    scrolled for 12 s+ until he stopped them): stop_on_details ends the eyes as soon as
    the details open (after_act raises eyes.Reached; a later action check says no), and
    the flow opens /watch/<id> itself (free, checked, learned). deadline (monotonic s):
    the eyes stop with "took too long" past it. An id the address already showed before
    the eyes acted is never counted (a modal left open from before). The tab's title
    ("Brooklyn Nine-Nine - Netflix") is kept per id, so learn() can refuse another show."""
    ok: object                                   # the real page_ok(hwnd)
    read: object = None                          # read(hwnd) -> address (tests)
    details: list = field(default_factory=list)
    stop_on_details: bool = False
    deadline: float | None = None
    read_title: object = None                    # read_title(hwnd) -> window title (tests)
    titles: dict = field(default_factory=dict)   # id -> the tab's title when it showed
    before: set = field(default_factory=set)     # ids showing before the eyes acted
    _looked: bool = False

    def _note(self, hwnd) -> str | None:
        """Read the address; a new details id is noted. Returns the id now showing."""
        try:
            url = self.read(hwnd) if self.read is not None else _read_url(hwnd)
            p = page(url)
        except Exception:
            log.debug("netflix: couldn't note the address", exc_info=True)
            return None
        first, self._looked = not self._looked, True
        if p.kind != "details":
            return None
        if first:
            self.before.add(p.id)
        if p.id in self.before:
            return None
        if not self.details or self.details[-1] != p.id:
            self.details.append(p.id)
            try:
                if self.read_title is not None:
                    t = self.read_title(hwnd)
                else:                     # a faked address (tests) never reads a real title
                    t = _read_title(hwnd) if self.read is None else ""
                self.titles[p.id] = t if isinstance(t, str) else ""
            except Exception:
                self.titles[p.id] = ""
        return p.id

    def __call__(self, hwnd) -> bool:
        vid = self._note(hwnd)
        if vid is not None and self.stop_on_details:
            log.info("netflix: the eyes opened details %s; Jarvis takes over", vid)
            return False                  # the eyes stop; the flow opens /watch/<id>
        return self.ok(hwnd)

    def after_act(self, hwnd) -> None:
        """Called by the eyes after each turn's actions (eyes._after_act)."""
        from . import eyes
        vid = self._note(hwnd)
        if vid is not None and self.stop_on_details:
            raise eyes.Reached(f"the details of {vid} opened")
        if self.deadline is not None and time.monotonic() > self.deadline:
            raise eyes.Stop("took too long")

    @property
    def found(self) -> str | None:
        """The last title's details the eyes opened, or None."""
        return self.details[-1] if self.details else None


def open_result(hwnd, title: str, notes: IdNotes, d=None, cancel=None) -> str:
    """The free look before the paid eyes (25 Dec 2026: each eyes turn took 4 to 6 s and
    he stopped 6 of 9 requests): OCR finds the title among the search results and clicks
    it. "opened": its details show (notes.found has the id); "watch": its player opened;
    "gate": "Who's watching?" shows; "": not found, the eyes are next. Clicks only on the
    search page, on a title read at the same place twice (the page has settled)."""
    from .streaming_flow import title_spot
    d = _desk(d)
    name = re.sub(r"\W*\b(?:season|episode) \d+\b.*$", "", title, flags=re.I).strip()
    try:
        win = d.window(hwnd)
        if win is None or not name:
            return ""
        end, last, read = d.clock() + RESULTS_S, None, None
        while True:
            if _stopped(cancel) or d.front() != hwnd:
                return ""
            region = d.page_area(win)
            if region is None:
                return ""
            lines = d.ocr(region)
            kind, _ = judge_words(lines, region)
            if kind in ("gate", "account"):
                return "gate" if kind == "gate" else ""
            # The top fifth: the search box and Netflix's row of related titles.
            spot = title_spot(lines, region, name, skip_top=0.2)
            want, seen = _norm(name), _norm(spot[1]) if spot else ""
            only = set(want.split()) - _SMALL
            if another_title(want, seen) or len(only) == 1 and not only <= set(seen.split()):
                spot = None                  # "Squid Game: The Challenge", "Monsters" for "Monster"
            point = spot[0] if spot else None
            if point and last and max(abs(point[0] - last[0]), abs(point[1] - last[1])) <= 12:
                break
            text = [str(ln.get("t", "")) for ln in lines or [] if isinstance(ln, dict)]
            if d.clock() >= end or (point is None and len(text) >= 8 and text == read):
                return ""                    # the results are there; the title isn't readable
            last, read = point, text
            d.sleep(0.2)
        if not notes(hwnd) or page(d.url(win)).kind != "search" or _stopped(cancel):
            return ""
        if not d.click_result(hwnd, point, f"Netflix's result {spot[1]!r}"):
            return ""
        end = d.clock() + OPEN_S
        while d.clock() < end and not _stopped(cancel):
            d.sleep(POLL_S)
            if notes._note(hwnd) is not None:
                return "opened"
            if page(d.url(win)).kind == "watch":
                return "watch"
        log.info("netflix: the click on %r opened nothing", spot[1])
    except Exception:
        log.info("netflix: couldn't look for the title by OCR", exc_info=True)
    return ""


def _read_url(hwnd) -> str:
    d = DESKTOP
    return d.url(d.window(hwnd))


def _read_title(hwnd) -> str:
    return DESKTOP.title(hwnd)


def _title_words(text: str) -> str:
    """A title as words, digits spelt the same way ("Brooklyn 99" = "Brooklyn Nine Nine")."""
    nums = {"0": "zero", "1": "one", "2": "two", "3": "three", "4": "four", "5": "five",
            "6": "six", "7": "seven", "8": "eight", "9": "nine"}
    t = _norm(text)
    t = re.sub(r"\d", lambda m: f" {nums[m.group(0)]} ", t)
    return " ".join(t.split())


def page_title_of(window_title: str) -> str:
    """"Brooklyn Nine-Nine - Netflix - Brave" -> "Brooklyn Nine-Nine"; "" for Netflix's
    own pages ("Netflix", "Home - Netflix")."""
    t = re.sub(r"\s+-\s+(?:Brave|Memory usage.*)$", "", whichbrowser.bare(window_title).strip(),
               flags=re.I)
    t = re.sub(r"\s+-\s+Brave$", "", t, flags=re.I)
    m = re.match(r"^(.*?)\s+[-|]\s+Netflix$", t, re.I)
    if not m:
        return ""
    name = m.group(1).strip()
    return "" if _norm(name) in ("", "netflix", "home", "search", "browse") else name


def title_matches(asked: str, shown: str) -> bool | None:
    """Is the page's title the show asked for? None when the page didn't say."""
    shown = page_title_of(shown) if re.search(r"(?i)netflix", shown or "") else (shown or "")
    a, s = _title_words(asked), _title_words(shown)
    if not s:
        return None
    if not a:
        return False
    if a in s or s in a:
        return True
    return difflib.SequenceMatcher(None, a, s).ratio() >= 0.75


def learn(memory, title: str, notes: IdNotes) -> str | None:
    """After the eyes played (or opened) `title` from Netflix's search: remember the
    show's id seen on the way (memory "shows", title -> netflix.com/watch/<id>). Not for
    one episode (the eyes may have started where he left off instead), and not when the
    tab's title named another show (the eyes' "best match" was something else). Returns
    the id, or None. Never raises."""
    try:
        if not notes.details or names_episode(title) or not _norm(title):
            return None
        remember = getattr(memory, "remember", None)
        if remember is None:
            return None
        vid = notes.details[-1]
        shown = (getattr(notes, "titles", None) or {}).get(vid, "")
        if title_matches(title, shown) is False:
            log.info("netflix: not learning %r: the page was %r", title.strip(), shown)
            return None
        remember("shows", watch_url(vid), name=title.strip())
        log.info("netflix: learned %r -> watch/%s", title.strip(), vid)
        return vid
    except Exception:
        log.info("netflix: couldn't remember the show's link", exc_info=True)
        return None
