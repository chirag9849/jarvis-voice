"""Opening pages in the browser (jarvis.whichbrowser: Brave for the owner; "Brave" in this
file means whichever one it is) the way the owner expects:
  - Brave comes to the front (it used to open behind other windows)
  - if the page is already open in a tab, switch to that tab instead of a duplicate,
    and if it's a paused YouTube video, start it playing
"""
from __future__ import annotations

import logging
import os
import re
import subprocess
import threading
import time
from pathlib import Path

from . import timing
from . import sites, titlemask, whichbrowser
from .names import name_words
from .winfocus import app_windows, bring_to_front

log = logging.getLogger("jarvis")


def _norm(text: str) -> str:
    return re.sub(r"\s+", " ", re.sub(r"[^\w ]", " ", text.lower())).strip()


_USED: list[tuple] = []                          # (window handle, runtime id) of tabs he was in, the last at the end


def used_tab(hwnd, rid) -> None:
    """He, or Jarvis for him, was in this tab: of several tabs of a site the last one is meant."""
    if hwnd and rid:
        key = (int(hwnd), tuple(rid))
        _USED[:] = [k for k in _USED if k != key][-40:] + [key]


def _used_at(win, tab) -> int:
    """Its place among the used ones, 0: never."""
    if not _USED:
        return 0
    key = (getattr(win, "NativeWindowHandle", None), _rid(tab))
    return next((n for n, k in enumerate(_USED, 1) if k == key), 0)


def find_tab(title: str, site: str | None = None):
    """(window, tab) whose tab name contains the page title, or None. site ("prime",
    "whatsapp": jarvis.sites): a tab OF that site, by the site's own title shape, never a
    tab whose title only mentions it (2026-11-21 20:49: "Open Prime Video" switched to a
    YouTube video named "... | Prime Video"); among them the one with the title in its
    name, then the one he was in last (used_tab), then the one showing in its window."""
    want = _norm(title or "")[:60]
    if site is None and len(want) < 4:
        return None
    best, best_score = None, (-1,)
    part = None                              # a tab that only has the title in its name
    for win in app_windows(whichbrowser.exe()):
        try:
            for ctrl in _tab_items(win):
                name = ctrl.Name or ""
                if site is None:
                    if want in _norm(name):
                        if _norm(_video_title(sites.clean(name)))[:60] == want:
                            return win, ctrl
                        part = part or (win, ctrl)
                    continue
                if sites.of_title(name) != site:
                    continue
                score = (bool(len(want) >= 4 and want in _norm(name)), _used_at(win, ctrl),
                         sites.clean(name) == sites.clean(getattr(win, "Name", "") or ""))
                if score > best_score:
                    best, best_score = (win, ctrl), score
                if score == (True, 0, True) and not _USED:
                    return best
        except Exception:
            log.debug("tab scan failed", exc_info=True)
    return best or part


def _same_video(title: str, tab_name: str) -> bool:
    """Is that tab the YouTube video called `title`? A short name must be the whole title:
    "Stay" is not "Stay With Me", nor a mail that has the word."""
    want, have = _norm(title)[:60], _norm(_video_title(sites.clean(tab_name)))
    return sites.of_title(tab_name) == "youtube" and \
        (have[:60] == want or len(want) >= 20 and want in have)


# ---- Brave's tabs, read cheaply (2026-11-21) --------------------------------------------
# Walking a whole Brave window for its tabs took ~290 ms (26 tabs, measured 21 Nov); the
# tabs sit in one container (BraveTabContainer) 7 levels down, found in ~45 ms by going
# only through the views that lead there, and read again in ~3-5 ms once remembered.
_TAB_PATH = re.compile(r"RootView|NonClientView|FrameView|BrowserView|TopContainer|"
                       r"TabStrip|TabContainer")
_TAB_STRIPS: dict = {}          # (thread, window handle) -> the container of its tabs


def _find_tab_strip(win):
    """(container, its tab items) of a Brave window through the views that lead to its
    tab strip; None when the layout is another one (the caller walks everything)."""
    stack = [(win, 0)]
    while stack:
        node, depth = stack.pop()
        kids = list(node.GetChildren() or [])
        items = [k for k in kids if k.ControlTypeName == "TabItemControl"]
        if items:
            return node, items
        if depth < 9:
            nxt = [k for k in kids if _TAB_PATH.search(k.ClassName or "")]
            stack.extend((k, depth + 1) for k in reversed(nxt))
    return None


def _tab_items(win) -> list:
    """The tabs (TabItemControls) of a Brave window: its remembered tab container, else
    found through the views that lead there, else a walk of the whole window (raises
    what the walk raises)."""
    hwnd = getattr(win, "NativeWindowHandle", None)
    key = (threading.get_ident(), hwnd) if isinstance(hwnd, int) else None
    strip = _TAB_STRIPS.get(key) if key else None
    if strip is not None:
        try:
            items = [k for k in strip.GetChildren() if k.ControlTypeName == "TabItemControl"]
            if items:
                return items
        except Exception:
            pass
        _TAB_STRIPS.pop(key, None)
    try:
        found = _find_tab_strip(win)
    except Exception:
        found = None
    if found is not None:
        if key:
            if len(_TAB_STRIPS) > 32:
                _TAB_STRIPS.clear()
            _TAB_STRIPS[key] = found[0]
        return found[1]
    import uiautomation as auto
    return [c for c, _ in auto.WalkControl(win, maxDepth=14)
            if c.ControlTypeName == "TabItemControl"]


def brave_tabs(wins=None) -> list[dict]:
    """Every Brave tab, in window order (the window used last first): {"win", "tab",
    "name", "title" (Brave's additions taken off), "site" (jarvis.sites), "audible"
    (Brave's "Audio playing" mark), "showing" (the tab its window shows)}. wins: Brave's
    UI Automation windows when the caller has them. A window that can't be read is left
    out. ~5 ms a window once its tab strip is known, ~50 ms the first time."""
    out: list[dict] = []
    for win in (app_windows(whichbrowser.exe()) if wins is None else wins):
        try:
            showing = sites.clean(getattr(win, "Name", "") or "")
            for ctrl in _tab_items(win):
                name = ctrl.Name or ""
                title = sites.clean(name)
                out.append({"win": win, "tab": ctrl, "name": name, "title": title,
                            "site": sites.of_title(name), "audible": sites.audible(name),
                            "showing": bool(title) and title == showing})
        except Exception:
            log.debug("couldn't read a Brave window's tabs", exc_info=True)
    return out


# Words that say how, not which: "OPEN BRAVE AND PLAY THE sidemen VIDEO THAT I WAS JUST
# WATCHING" names only "sidemen".
FILLER = {"the", "a", "an", "that", "this", "my", "video", "videos", "one", "i", "was",
          "were", "just", "watching", "youtube", "on", "from", "of", "which", "some", "any",
          "clip", "again", "before", "me", "in", "brave", "it", "play", "open", "watch",
          "resume", "continue", "put", "start", "show", "go", "back", "to", "and", "can",
          "you", "please", "hey", "jarvis", "now", "for", "is", "browser", "tab", "where",
          "left", "off", "earlier", "had", "have", "been"}
whichbrowser.track(FILLER)


def _words(text: str) -> list[str]:
    return name_words(sites.plain(text))


def _video_title(tab_name: str) -> str:
    """'(2) SIDEMEN MAFIA IS BACK - YouTube - Part of group Yt - Memory usage - 585 MB'
    -> 'SIDEMEN MAFIA IS BACK'. Empty for YouTube's home page."""
    if re.match(r"^(?:\(\d+\)\s*)?YouTube\b", tab_name):
        return ""
    title = re.split(r"\s+-\s+YouTube\b", tab_name, maxsplit=1)[0]
    return re.sub(r"^\(\d+\)\s*", "", title).strip()


# YouTube pages that list videos rather than play one, by their tab title (2026-11-18
# probe: with a search-results tab on screen, "dusra video chala do" and "the last video
# on this list" played that tab as if it were a video). A tab's address can only be read
# for the tab showing in its window, so the pages Jarvis opens as lists (a search, a
# channel) are also remembered here by title, for when they're in the background.
_LIST_TITLES: dict[str, float] = {}
LIST_KEEP_S = 12 * 3600
_LIST_PAGE_TITLES = {"subscriptions", "history", "watch later", "liked videos", "library",
                     "you", "trending", "explore", "playlists", "your videos", "downloads",
                     "shorts", "music", "gaming", "news", "sports", "live"}


def note_list_page(title: str) -> None:
    """Jarvis opened a YouTube list page (a search for `title`, a channel called that)."""
    key = _squash(title)
    if len(key) >= 2:
        _LIST_TITLES[key] = time.time()


def _is_list_title(title: str) -> bool:
    key = _squash(title)
    if title.strip().lower() in _LIST_PAGE_TITLES:
        return True
    t = _LIST_TITLES.get(key)
    return t is not None and time.time() - t < LIST_KEEP_S


def video_tabs(query: str, lists: bool = False) -> list[dict]:
    """Open YouTube tabs in Brave whose title has every word the owner named (close
    spellings count: "sideman" finds "SIDEMEN"). An empty query matches every video
    tab. Each hit: win, tab, title, selected (the tab showing in its window), z (0 =
    the Brave window used last), list (a search, channel or other list page, not a
    video). List pages are left out unless `lists`: they're no video to play, and the
    eyes pick from them (pick_on_page)."""
    import difflib

    want = [w for w in _words(query) if w not in FILLER]
    hits = []
    for z, win in enumerate(app_windows(whichbrowser.exe())):
        try:
            showing_url = None                         # read once per window, if needed
            for ctrl in _tab_items(win):
                name = ctrl.Name or ""
                # YouTube's own tabs ("... - YouTube"), not a page that names it (a Gmail
                # "YouTube Premium receipt" was a "video" before, 2026-11-21).
                if sites.of_title(name) != "youtube":
                    continue
                title = _video_title(name)
                have = _words(title)
                if not title or not all(
                        any(difflib.SequenceMatcher(None, w, t).ratio() >= 0.8 for t in have)
                        for w in want):
                    continue
                try:
                    selected = bool(ctrl.GetSelectionItemPattern().IsSelected)
                except Exception:
                    selected = False
                is_list = _is_list_title(title)
                if selected and not is_list:
                    if showing_url is None:
                        showing_url = active_url(win, wait=0.2)
                    is_list = is_youtube_list(showing_url)
                if is_list and not lists:
                    continue
                hits.append({"win": win, "tab": ctrl, "title": title, "selected": selected,
                             "z": z, "list": is_list})
        except Exception:
            log.debug("tab scan failed", exc_info=True)
    return hits


def open_videos_summary(limit: int = 8) -> str:
    """One line for the AI model: the YouTube videos open in Brave, * = on screen, and
    the YouTube list pages (searches, channels) apart, so a list isn't taken for a
    video."""
    hits = video_tabs("", lists=True)
    videos = [h for h in hits if not h["list"]]
    pages = [h for h in hits if h["list"]]
    app = whichbrowser.name()                    # brain._tab_title_words reads "open in <it>"
    out = (f"YouTube videos open in {app} (* = the tab on screen): " + " | ".join(
        ("* " if h["selected"] else "") + h["title"] for h in videos[:limit])
        if videos else f"No YouTube videos are open in {app}.")
    if pages:
        # Few words of its own: the brain reads words after "open in Brave" as titles.
        out += " YouTube list pages, not videos: " + " | ".join(
            ("* " if h["selected"] else "") + h["title"] for h in pages[:4]) + "."
    return out


def pick_tab(hits: list[dict]) -> dict | None:
    """The one the owner means: the tab showing in the Brave window used last, else the
    only match. None when it's a real choice between several."""
    showing = sorted((h for h in hits if h["selected"]), key=lambda h: h["z"])
    if showing:
        return showing[0]
    return hits[0] if len(hits) == 1 else None


def switch_and_play(hit: dict) -> None:
    """Show that tab, bring Brave to the front and start the video if it's paused."""
    hit["tab"].GetSelectionItemPattern().Select()
    bring_to_front(hit["win"].NativeWindowHandle)
    log.info("browser: switched to the open video %r", titlemask.shown(hit["title"], whichbrowser.exe(), "youtube"))
    remember_tab("youtube", hit["win"], hit["tab"])      # the next YouTube request reuses it
    _play_if_paused(hit["win"], hit["tab"])


def _brave_sound(seconds: float) -> float:
    """Loudest sound Brave makes over the next `seconds` (0.0 if silent); back at once when
    it is over pcaudio.LOUD_ENOUGH."""
    import comtypes
    from pycaw.pycaw import AudioUtilities, IAudioMeterInformation

    from .pcaudio import LOUD_ENOUGH
    try:
        comtypes.CoInitialize()
    except OSError:
        pass
    meters = []
    for s in AudioUtilities.GetAllSessions():
        try:
            if s.Process and s.Process.name().lower() == whichbrowser.exe():
                meters.append(s._ctl.QueryInterface(IAudioMeterInformation))
        except Exception:
            continue
    peak, end = 0.0, time.monotonic() + seconds
    while time.monotonic() < end:
        peak = max([peak] + [m.GetPeakValue() for m in meters])
        if peak > LOUD_ENOUGH:
            break
        time.sleep(0.05)
    return peak


# ---- a site's video that Windows' media list doesn't show (2026-11-21) -----------------
# Windows' media list lags Netflix in Brave: Paused while it played (20:30), no Netflix at
# all (20:43), so "pause Netflix" went to Claude and could pause another video. Brave's
# own "Audio playing" mark on the tab says what plays.
PAUSE_KEYS = {"netflix": 0x20, "prime": 0x20, "hotstar": 0x20, "youtube": 0x4B}
QUIET = 0.0005       # Brave's loudest sound under this: nothing comes out (a paused video)
PAUSE_CHECK_S = 3.0  # Brave keeps "Audio playing" ~2 s after the sound stops


def site_sounding(site: str, tabs: list | None = None) -> bool:
    """Does a tab of that site make sound (Brave's "Audio playing" mark)? Reads Brave's
    tabs when not given (~5-50 ms). False when they can't be read."""
    try:
        tabs = brave_tabs() if tabs is None else tabs
    except Exception:
        log.debug("couldn't read Brave's tabs", exc_info=True)
        return False
    return any(t.get("site") == site and t.get("audible") for t in tabs)


def pause_site_tab(site: str, tabs: list | None = None, sleep=None, clock=None) -> str | None:
    """Pause a site's video in Brave by its own key, for when Windows lists no player of
    it playing: its tab that makes sound is shown (when its window shows another tab),
    Brave comes up, the site's key goes to the page (space; YouTube "k"), and it's
    checked: Brave goes quiet (when no other tab makes sound) or the tab's sound mark
    goes. The key is a toggle, so nothing is pressed on a silent tab. None when it
    paused, else a note for the box. sleep / clock: for tests."""
    sleep = sleep or time.sleep
    clock = clock or time.monotonic
    name = sites.name(site)
    vk = PAUSE_KEYS.get(site)
    if vk is None:
        return f"I can't pause {name} from here."
    tabs = brave_tabs() if tabs is None else tabs
    mine = [t for t in tabs if t.get("site") == site and t.get("audible")]
    if not mine:
        return f"{name} isn't playing."
    hit = next((t for t in mine if t.get("showing")), mine[0])
    alone = not any(t.get("audible") for t in tabs if t is not hit)
    win = hit["win"]
    from .control import _title, site_of_title
    if not hit.get("showing"):
        hit["tab"].GetSelectionItemPattern().Select()
        # Until its window shows the site, 0.3 s at most (2026-12-25: was always 0.3 s).
        for _ in range(6):
            sleep(0.05)
            if site_of_title(_title(win.NativeWindowHandle)) == site:
                break
    if not _bring_up(win, quick=True):
        return f"I couldn't bring {name} up to pause it."
    if site_of_title(_title(win.NativeWindowHandle)) != site:
        log.info("browser: Brave doesn't show %s any more; no key pressed", name)
        return "The tab changed, so I didn't press anything."
    if not _press_page_key(win, vk):
        return f"I couldn't reach {name}'s page to pause it."
    log.info("browser: no %s player listed playing; pressed its pause key on its tab", name)
    end = clock() + PAUSE_CHECK_S
    while True:
        sleep(0.25)
        if alone and _brave_sound(0.3) < QUIET:
            return None
        try:
            if not sites.audible(hit["tab"].Name or ""):
                return None
        except Exception:
            log.debug("couldn't read the tab's name again", exc_info=True)
        if clock() >= end:
            break
    log.info("browser: %s still sounds like it plays after its pause key", name)
    return f"I pressed pause on {name}, but it still seems to play."


def _youtube_session(title: str):
    """The media session of the YouTube video with this title, or None."""
    want = _norm(title)[:40]
    if len(want) < 4:
        return None
    try:
        from .media import shared
        for s in shared().sessions():
            if s.browser and s.site is None and want in _norm(s.title):
                return s
    except Exception:
        log.debug("couldn't read media sessions", exc_info=True)
    return None


def show_session(s):
    """Bring the browser tab of a media session to the front (after "play the video"
    the owner expects to see it, not only hear it). Returns its window, or None."""
    try:
        if s.site == "netflix":
            page = netflix_page()
            if page is not None:
                bring_to_front(page[0].NativeWindowHandle)
                return page[0]
            return None
        site = SESSION_SITES.get(s.site or "")
        if site is not None:
            # Prime Video / JioHotstar (2026-11-20): the site's own tab with that title,
            # never a YouTube video named "... | Prime Video" (2026-11-21), else the
            # site's tab.
            hit = find_tab(s.title, site=site) if s.title else None
            if hit is None:
                from .control import _site_tab
                hit = _site_tab(site)
            if hit:
                win, tab = hit
                if tab is not None:
                    tab.GetSelectionItemPattern().Select()
                bring_to_front(win.NativeWindowHandle)
                return win
            return None
        if s.site is None and s.title:
            hit = find_tab(s.title)
            if hit:
                win, tab = hit
                tab.GetSelectionItemPattern().Select()
                bring_to_front(win.NativeWindowHandle)
                return win
    except Exception:
        log.info("couldn't show the tab", exc_info=True)
    return None


def _now_playing(ms, s) -> bool:
    """Does Windows list that session (same app, same title or site) as playing now?"""
    try:
        return any(x.playing for x in ms.sessions() if x.app == s.app and
                   (x.title == s.title or (s.site and x.site == s.site)))
    except Exception:
        return False


def _session_playing(ms, s, wait_s: float) -> bool:
    """Is that session playing within wait_s, and still playing a moment later (Netflix
    can bounce straight back to paused)?"""
    end = time.monotonic() + wait_s
    while time.monotonic() < end:
        if _now_playing(ms, s):              # a look is ~2 ms (2026-12-25: was every 0.3 s)
            time.sleep(0.5)
            return _now_playing(ms, s)
        time.sleep(0.1)
    return False


def _bring_up(win, tries: int = 3, force: bool = False, quick: bool = False) -> bool:
    """Is that Brave window in front? A few tries to put it there. When it can't, the
    log says which app is in front (2026-11-17 20:43 "couldn't bring it up" left no
    clue: the Netflix tab was in the window already in front). quick: back once it is in
    front at two looks in a row, not after a fixed 0.25 s. Only where no picture of the
    window is taken next: one brought up a moment ago may not be drawn yet."""
    import ctypes
    user32 = ctypes.windll.user32
    if win is None:
        return False
    hwnd = win.NativeWindowHandle
    for i in range(tries):
        if user32.GetForegroundWindow() == hwnd:
            return True
        bring_to_front(hwnd, force=force and i == tries - 1)
        if not quick:
            time.sleep(0.25)
            continue
        looks = 0
        for _ in range(10):
            time.sleep(0.025)
            looks = looks + 1 if user32.GetForegroundWindow() == hwnd else 0
            if looks == 2:
                return True
    if user32.GetForegroundWindow() == hwnd:
        return True
    try:
        from .control import _exe
        front = _exe(user32.GetForegroundWindow()) or "nothing"
    except Exception:
        front = "?"
    log.info("browser: couldn't bring Brave to the front (%s is in front)", front)
    return False


def _press_page_key(win, vk: int) -> bool:
    """Press a site's own key in the web page of a Brave window that is in front (the
    keyboard goes to the page first, never the address bar or a search box)."""
    import ctypes
    user32 = ctypes.windll.user32
    from .control import _focus_page
    _focus_page(win)
    if user32.GetForegroundWindow() != win.NativeWindowHandle:
        return False
    from . import inputwatch
    inputwatch.own("key")
    user32.keybd_event(vk, 0, 0, 0)
    user32.keybd_event(vk, 0, 2, 0)
    return True


_YOUTUBE_OK = re.compile(r"^(?:https?://)?(?:www\.|m\.)?youtube\.com/"
                         r"(?:watch|shorts/|live/|embed/)", re.I)
_YOUTUBE_NEVER = re.compile(r"account|studio|upload|premium|paid_memberships|signin|"
                            r"logout|signout|channel_switcher", re.I)


def youtube_page_ok(hwnd: int) -> bool:
    """Is that Brave window on a YouTube video page the eyes may click in? In full
    screen the address bar is hidden: then only if YouTube is in the title."""
    import ctypes

    import uiautomation as auto
    url = active_url(auto.ControlFromHandle(hwnd))
    if not url:
        buf = ctypes.create_unicode_buffer(300)
        ctypes.windll.user32.GetWindowTextW(hwnd, buf, 300)
        return sites.of_title(buf.value) == "youtube"     # its own title shape
    path = re.split(r"[?#]", url, maxsplit=1)[0]
    return bool(_YOUTUBE_OK.match(url)) and not _YOUTUBE_NEVER.search(path)


_YOUTUBE_ANY = re.compile(r"^(?:https?://)?(?:www\.|m\.)?youtube\.com(?:[/?#]|$)", re.I)


def is_youtube_page(url: str) -> bool:
    return bool(_YOUTUBE_ANY.match(url or ""))


def is_youtube_list(url: str) -> bool:
    """A YouTube page that lists videos (search results, home, a channel, a playlist,
    subscriptions), not a video's own page."""
    path = re.split(r"[?#]", url or "", maxsplit=1)[0]
    return bool(_YOUTUBE_ANY.match(url or "")) and not _YOUTUBE_OK.match(url) and \
        not _YOUTUBE_NEVER.search(path)


def youtube_any_page_ok(hwnd: int) -> bool:
    """Is that Brave window on a YouTube page (a list or a video) the eyes may click in
    to open a video? Never account, studio, sign-in pages."""
    import ctypes

    import uiautomation as auto
    url = active_url(auto.ControlFromHandle(hwnd))
    if not url:
        buf = ctypes.create_unicode_buffer(300)
        ctypes.windll.user32.GetWindowTextW(hwnd, buf, 300)
        return sites.of_title(buf.value) == "youtube"     # its own title shape
    path = re.split(r"[?#]", url, maxsplit=1)[0]
    return bool(_YOUTUBE_ANY.match(url)) and not _YOUTUBE_NEVER.search(path)


ORDINAL_WORD = {1: "first", 2: "second", 3: "third", 4: "fourth", 5: "fifth", 6: "sixth",
                7: "seventh", 8: "eighth", 9: "ninth", 10: "tenth"}


def nth_word(n: int) -> str:
    return ORDINAL_WORD.get(n, f"number {n}")


def youtube_pick_job(n: int) -> str:
    nth = nth_word(n)
    return (
        f"This is YouTube in the browser. The user asked to play the {nth} video in the "
        "list on this page. Count the videos the way a person reads the list: top to "
        "bottom, and left to right where they sit in a grid. Don't count ads (marked "
        "Sponsored or Ad), Shorts, channels, playlists, mixes or the filter chips at the "
        "top. On a video's own page the list is the one beside or below the video. "
        "If the page is still loading, wait 2 seconds first. "
        f"Scroll down if fewer than {n} videos are visible. Then click the {nth} video's "
        "title or thumbnail once and wait 2 seconds. Click nothing else (never Subscribe, "
        "a channel name or a menu). DONE when that video's page has opened; NOT_FOUND if "
        f"the list has fewer than {n} videos.")


def _tab_title(name: str) -> str:
    """A tab's own title without Brave's and YouTube's additions."""
    name = re.sub(r"^\(\d+\)\s*", "", name or "")
    return re.split(r"\s+-\s+(?:YouTube|Memory usage|Part of group|Audio playing|"
                    r"Playing audio)\b", name, maxsplit=1)[0].strip()


def _squash(text: str) -> str:
    return "".join(_words(text or ""))


def tab_named(name: str) -> dict | None:
    """The open Brave tab the owner calls by name ("the Think School tab"): what he said
    is in its title (spaces don't count: "ThinkSchool"; close spellings do). Several:
    the one whose title is mostly those words ("Think School video" over "review video
    from Think School"), then the one showing, then the window used last. Each hit:
    win, tab, title, selected, z."""
    import difflib

    want = _squash(name)
    words = [w for w in _words(name) if w not in FILLER]
    if len(want) < 3:
        return None
    hits = []
    for z, win in enumerate(app_windows(whichbrowser.exe())):
        try:
            for ctrl in _tab_items(win):
                full = ctrl.Name or ""
                title = _tab_title(full)
                have = _words(full)
                if want not in _squash(full) and not (words and all(
                        any(difflib.SequenceMatcher(None, w, t).ratio() >= 0.8 for t in have)
                        for w in words)):
                    continue
                rest = _squash(" ".join(w for w in _words(title) if w not in FILLER))
                try:
                    selected = bool(ctrl.GetSelectionItemPattern().IsSelected)
                except Exception:
                    selected = False
                hits.append({"win": win, "tab": ctrl, "title": title or full,
                             "selected": selected, "z": z,
                             "cover": round(min(1.0, len(want) / max(1, len(rest))), 2)})
        except Exception:
            log.debug("tab scan failed", exc_info=True)
    if not hits:
        return None
    return max(hits, key=lambda h: (h["cover"], h["selected"], -h["z"]))


def front_page() -> dict | None:
    """The Brave window the owner is looking at (the one in front, else the one used
    last) and the address of the tab it shows: {"win", "url"}. None without Brave."""
    import ctypes
    wins = app_windows(whichbrowser.exe())
    if not wins:
        return None
    fg = ctypes.windll.user32.GetForegroundWindow()
    win = next((w for w in wins if w.NativeWindowHandle == fg), wins[0])
    return {"win": win, "url": active_url(win)}


def wait_youtube_page(wait_s: float = 8.0) -> bool:
    """After opening a YouTube page: wait until the Brave window in front shows it
    (its title ends in "- YouTube"), then a moment for the thumbnails."""
    import ctypes
    end = time.monotonic() + wait_s
    while time.monotonic() < end:
        page = front_page()
        if page is not None:
            buf = ctypes.create_unicode_buffer(300)
            ctypes.windll.user32.GetWindowTextW(page["win"].NativeWindowHandle, buf, 300)
            if " - YouTube" in buf.value and is_youtube_page(page["url"]):
                time.sleep(1.5)
                return True
        time.sleep(0.3)
    log.info("browser: the YouTube page didn't show within %.0f s", wait_s)
    return False


def _opened_video(win, before: str, wait_s: float) -> bool:
    """Did that window go to a video page (a new one) within wait_s?"""
    end = time.monotonic() + wait_s
    while True:
        url = active_url(win)
        if url and url != before and _YOUTUBE_OK.match(url):
            return True
        if time.monotonic() >= end:
            return False
        time.sleep(0.1)


def _play_opened(win) -> None:
    """YouTube starts a video it opens; if Windows lists it paused, play it."""
    import ctypes
    time.sleep(1.0)                          # sooner, the title is still the old video's
    buf = ctypes.create_unicode_buffer(300)
    ctypes.windll.user32.GetWindowTextW(win.NativeWindowHandle, buf, 300)
    s = _youtube_session(_window_video(buf.value))
    if s is not None and not s.playing:
        from .media import shared
        if shared().act("play", s):
            log.info("browser: the opened video was paused; played it")


def pick_on_page(n: int, hit: dict | None = None) -> str | None:
    """Open the Nth video in the list on a YouTube page, by looking at it (the eyes):
    `hit` = a tab from tab_named (shown first), else the Brave page in front. Returns a
    message when it couldn't, None when the video opened."""
    nth = nth_word(n)
    if hit is not None:
        try:
            hit["tab"].GetSelectionItemPattern().Select()
        except Exception:
            log.info("browser: couldn't show the %r tab",
                     titlemask.shown(hit["title"], whichbrowser.exe()), exc_info=True)
        win = hit["win"]
        time.sleep(0.4)                               # let the tab paint
    else:
        page = front_page()
        if page is None:
            return whichbrowser.text("Brave isn't open.")
        win = page["win"]
    if not _bring_up(win):
        return whichbrowser.text("I couldn't bring Brave up to look at the list.")
    before = active_url(win)
    if before and not _YOUTUBE_ANY.match(before):
        return "That page isn't YouTube. I can only pick videos from YouTube pages."
    from . import eyes
    log.info("browser: looking for the %s video on %s", nth, before or "the page")
    worked, res = eyes.fallback(youtube_pick_job(n), win.NativeWindowHandle,
                                check=lambda: _opened_video(win, before, 4.0),
                                page_ok=youtube_any_page_ok, what=f"the {nth} video")
    if worked:
        _play_opened(win)
        return None
    if res is None:
        return "I need my eyes for that, and they aren't on (Claude isn't ready)."
    if res.said == "NOT_FOUND":
        return f"I don't see a {nth} video in that list."
    if res.stopped:
        return f"I stopped ({res.stopped})."
    return f"I couldn't open the {nth} video. Click it there."


YOUTUBE_PLAY_JOB = (
    "This is a YouTube video in the browser, and it is paused or hasn't started. Make it "
    "play: click its play button (bottom left of the video, or the big one in the "
    "middle). If an ad shows a Skip button, you may click Skip. Click nothing else, and "
    "never click the video once it plays (that pauses it).")


def play_session(ms, s) -> str | None:
    """Play a paused browser video, show it, and make sure it really plays.
    Netflix: its own play key (space) in the page first, then the eyes click its play
    button (design note: Netflix's "weird pause" needs a click, space doesn't
    do it). Windows' play never started Netflix (20:07, 20:43): only used when Brave
    can't be brought up. YouTube and the rest: Windows' play (it works there), their own
    key ("k"), then the eyes.
    2026-12-25: a video that is no site's of its own (YouTube) is told to play first and shown
    while it starts: Windows' play goes to that session, needs no window, and left 0.95 s
    after the decision. Netflix, Prime Video and JioHotstar are shown first, as before."""
    told = s.site is None and ms.act("play", s)
    win = show_session(s)
    front = _bring_up(win, quick=s.site != "netflix")
    if s.site == "netflix":
        if not front:
            ms.act("play", s)                         # needs no window in front
            if _session_playing(ms, s, 1.5):
                return None
            return "It didn't start, and I couldn't bring Netflix up. Press play there."
        time.sleep(0.3)                               # the tab was just switched to
        if _now_playing(ms, s):
            return None
        # 2026-11-21: the eyes clicked the player's centre every time; do that next,
        # checked, after a free local look (netflix_flow), and keep the eyes as the last
        # try. Its OCR helper gets ready while space is tried.
        from . import netflix_flow
        netflix_flow.warm()
        if _press_page_key(win, 0x20):
            log.info("browser: pressed Netflix's play key")
            if _session_playing(ms, s, 1.5):
                return None
        clicked = netflix_flow.click_paused(win)
        if clicked is True:
            return None
        if isinstance(clicked, str):                  # "Which profile?" / picked (profiles)
            return clicked
        return netflix_eyes_play(win)                 # look at the page and click play
    if not told:
        time.sleep(0.4)
        ms.act("play", s)
    if _session_playing(ms, s, 2.0 if told else 1.5):
        return None
    if not front:
        return "It didn't start, and I couldn't bring it up. Press play there."
    site = SESSION_SITES.get(s.site or "")
    # The site's own play key: YouTube's "k"; Prime Video's / JioHotstar's space (a
    # toggle: pressed only while Windows still lists it as not playing).
    if _now_playing(ms, s):
        return None
    if _press_page_key(win, 0x20 if site else 0x4B):
        log.info("browser: Windows' play didn't start %s; pressed its own key", s.label())
        if _session_playing(ms, s, 2.0):
            return None
    if not _bring_up(win):
        return "It didn't start. Press play there."
    from . import eyes
    job, ok = ((PLAYER_PLAY_JOB.format(name=PLAYER_NAMES[site]), PAGE_OK[site])
               if site else (YOUTUBE_PLAY_JOB, youtube_page_ok))
    worked, res = eyes.fallback(job, win.NativeWindowHandle,
                                check=lambda: _session_playing(ms, s, 3.0),
                                page_ok=ok, what="the video")
    if worked:
        return None
    if res is not None and res.stopped:
        return f"I stopped ({res.stopped}). Press play there."
    return ("It didn't start, even after I clicked. Press play there." if res is not None
            else "It didn't start. Press play there.")


def _play_if_paused(win, tab) -> None:
    """After switching to a YouTube tab whose video is paused or finished, press Play
    (2026-11-17: Jarvis switched to the Sidemen tab and the video just sat there).
    Brave's accessibility tree doesn't show YouTube's play button, so this presses
    YouTube's own play/pause key "k", and only when Brave is silent (if it's already
    playing, "k" would pause it) and Brave is the window in front."""
    import ctypes
    user32 = ctypes.windll.user32
    try:
        # Windows' media session says exactly whether it plays (silence doesn't: a
        # muted or quiet video looked paused, and "k" then paused it; review 2026-11-17).
        s = _youtube_session(_video_title(tab.Name or ""))
        if s is None:                              # not listed (yet): a moment, once more
            time.sleep(0.3)
            s = _youtube_session(_video_title(tab.Name or ""))
        if s is not None:
            from .media import shared
            if s.playing:
                log.info("browser: video in that tab is already playing")
                return
            if shared().act("play", s):
                log.info("browser: played the paused video")
                return
            # Windows' play was refused: YouTube's own key, as for a video it doesn't list.
        name = (tab.Name or "").lower()
        if "audio playing" in name or "playing audio" in name or _brave_sound(0.6) > 0.003:
            log.info("browser: video in that tab is already playing")
            return
        if user32.GetForegroundWindow() != win.NativeWindowHandle:
            log.info("browser: Brave isn't in front, so not pressing play")
            return
        from .control import _focus_page
        _focus_page(win)                           # never type "k" into a search box
        if user32.GetForegroundWindow() != win.NativeWindowHandle:
            return
        user32.keybd_event(0x4B, 0, 0, 0)          # "k"
        user32.keybd_event(0x4B, 0, 2, 0)
        log.info("browser: pressed play; Brave sound after: %.3f", _brave_sound(1.5))
    except Exception:
        log.exception("couldn't press play in the switched tab")


def active_url(win, wait: float = 0.5) -> str:
    """The address of the tab showing in this Brave window ("" if it can't be read).
    Brave shows it without "https://", e.g. "netflix.com/watch/81234567?trackId=...".
    A full-screen window hides the bar and it doesn't come by itself: one look there, no
    waiting for it (2026-12-25: a look that finds none takes ~0.7 s, one search ~0.33 s)."""
    try:
        from .control import _is_full
        hwnd = getattr(win, "NativeWindowHandle", None)
        if wait and isinstance(hwnd, int) and _is_full(hwnd):
            wait = 0
        for i, bar_name in enumerate(whichbrowser.bars()):
            bar = win.EditControl(searchDepth=12, Name=bar_name)
            if bar.Exists(wait if i == 0 else 0, 0.1):
                return bar.GetValuePattern().Value or ""
    except Exception:
        log.debug("couldn't read the address bar", exc_info=True)
    return ""


def netflix_tab():
    """(window, tab) of the Netflix tab without changing anything; tab is None when
    it's the tab showing in that window. None if no Netflix tab is open. Several Netflix
    tabs (a details page opened its player in a new tab 2026-11-21 to 11-27; now Jarvis
    keeps one Netflix tab, open_page reuse): the one
    showing in a window, else the one playing sound, else the newest (rightmost)."""
    from .control import site_of_title     # a YouTube video named "...Netflix..." isn't it
    hits = []
    for win in app_windows(whichbrowser.exe()):
        try:
            if site_of_title(win.Name) == "netflix":
                return win, None
            for ctrl in _tab_items(win):
                if site_of_title(ctrl.Name) == "netflix":
                    hits.append((win, ctrl))
        except Exception:
            continue
    sound = [h for h in hits if re.search(r"(?i)audio playing|playing audio", h[1].Name or "")]
    return (sound or hits[-1:] or [None])[0]


def netflix_page(found=None):
    """Show the Netflix tab in its Brave window (not brought to the front yet) and read
    its address: (window, url), or None if no Netflix tab is open. found: the (window,
    tab) netflix_tab gave a moment ago (saves walking Brave's tabs again, ~0.25 s)."""
    if found is None:
        found = netflix_tab()
    if found is None:
        return None
    win, tab = found
    if tab is None:
        return win, active_url(win)
    try:
        tab.GetSelectionItemPattern().Select()
    except Exception:
        log.debug("couldn't select the Netflix tab; looking again", exc_info=True)
        again = netflix_tab()                  # it closed or moved since: look again
        if again is None:
            return None
        win, tab = again
        if tab is None:
            return win, active_url(win)
        try:
            tab.GetSelectionItemPattern().Select()
        except Exception:
            log.debug("couldn't select the Netflix tab", exc_info=True)
    # The address bar follows the switch a moment later: read it until it shows Netflix
    # (2026-11-21; was a fixed 0.25 s), at most 0.6 s.
    end = time.monotonic() + 0.6
    while True:
        time.sleep(0.05)
        url = active_url(win, wait=0.2)
        if "netflix." in url.lower() or time.monotonic() >= end:
            return win, url


def netflix_window(wait_s: float = 6.0) -> int | None:
    """The Brave window in front once it shows a Netflix page (after opening one)."""
    import ctypes
    user32 = ctypes.windll.user32
    end = time.monotonic() + wait_s
    while time.monotonic() < end:
        hwnd = user32.GetForegroundWindow()
        buf = ctypes.create_unicode_buffer(300)
        user32.GetWindowTextW(hwnd, buf, 300)
        from .control import _exe
        if _exe(hwnd) == whichbrowser.exe() and sites.of_title(buf.value) == "netflix":
            return hwnd
        time.sleep(0.05)
    return None


# Netflix pages the eyes may act on, and ones they never may (account, profiles, plan).
_NETFLIX_OK = re.compile(r"^(?:https?://)?(?:www\.)?netflix\.com(?:/[a-z]{2}(?:-[a-z]{2})?)?"
                         r"(?:/(?:browse|search|title|watch|latest|genre|kids)\b.*)?/?$",
                         re.I)
_NETFLIX_NEVER = re.compile(r"account|signout|logout|login|profiles|manage|plan|billing|"
                            r"settings|password|email|security|cancel", re.I)


def netflix_page_ok(hwnd: int) -> bool:
    """Is that Brave window still on a Netflix page the eyes may act on? A playing video
    in full screen hides the address bar: then it's fine only if Netflix is the title."""
    import ctypes

    import uiautomation as auto
    url = active_url(auto.ControlFromHandle(hwnd))
    if not url:
        buf = ctypes.create_unicode_buffer(300)
        ctypes.windll.user32.GetWindowTextW(hwnd, buf, 300)
        return sites.of_title(buf.value) == "netflix"
    path = re.split(r"[?#]", url, maxsplit=1)[0]       # "Planet Earth" in a search is fine
    return bool(_NETFLIX_OK.match(url)) and not _NETFLIX_NEVER.search(path)


_NETFLIX_PICKER = re.compile(r"^(?:https?://)?(?:www\.)?netflix\.com(?:/[a-z]{2}(?:-[a-z]{2})?)?"
                             r"/ProfilesGate/?$", re.I)


def netflix_picker_ok(hwnd: int) -> bool:
    """The eyes picking his profile (jarvis.profiles.eyes_pick): any page netflix_page_ok
    allows, plus Netflix's own "Who's watching?" address /ProfilesGate (never Manage /
    Edit profiles, account or sign-in pages)."""
    if netflix_page_ok(hwnd):
        return True
    import uiautomation as auto
    url = active_url(auto.ControlFromHandle(hwnd))
    return bool(_NETFLIX_PICKER.match(re.split(r"[?#]", url or "", maxsplit=1)[0]))


def netflix_playing(wait_s: float = 4.0) -> bool:
    """Did a Netflix video start (Windows lists it as playing, or Brave makes sound)?"""
    end = time.monotonic() + wait_s
    while time.monotonic() < end:
        ss = _netflix_sessions()
        if ss and any(s.playing for s in ss):
            return True
        time.sleep(0.1)
    return _brave_sound(0.5) > 0.003


def is_netflix_show(url: str) -> bool:
    """A show or film page with its player (not the home, a title's details or search)."""
    return bool(re.search(r"netflix\.com/watch/\d+", url or ""))


def _netflix_sessions():
    from .media import shared
    try:
        return [s for s in shared().sessions() if s.matches("netflix")]
    except Exception:
        log.debug("couldn't read media sessions", exc_info=True)
        return None


NETFLIX_PLAY_JOB = (
    "This is Netflix in the browser, on a show's or film's page, and the video is not "
    "playing. Make it play: click its Play or Resume button (a big play icon in the "
    "middle of the video, or the play button at the bottom left), or the continue / "
    "\"Continue watching\" button if Netflix asks whether you're still watching. If the "
    "page is still loading, wait 2 seconds and look again. Click nothing else, and "
    "never click the video itself once it plays (that pauses it).")


NETFLIX_FULL_JOB = (
    "This is Netflix in the browser, playing a video. Make it full screen: move the mouse "
    "over the video so its controls show, then click the full-screen button at the bottom "
    "right of the player. Never click the video itself (that pauses it). Click nothing "
    "else.")


def _wait_full(hwnd: int, wait_s: float, sleep=None, clock=None) -> bool:
    from .control import _is_full
    sleep = sleep or time.sleep
    clock = clock or time.monotonic
    end = clock() + wait_s
    while True:
        if _is_full(hwnd):
            return True
        if clock() >= end:
            return False
        sleep(0.05)


def netflix_full_screen() -> str | None:
    """Netflix full screen once Jarvis has started it (design note: "it
    didn't make it full screen by default. Let's do that."). Netflix's own key "f"
    through control.app_control (it checks first: "f" again would leave full screen),
    checked; if the key didn't do it, the eyes click the full-screen button. None if
    it's full screen, else a note for the box."""
    import ctypes

    from . import eyes, progress
    from .control import app_control
    progress.say("Working on it", "Netflix: full screen")
    try:
        if app_control("netflix", "full_screen"):        # "It's already full screen."
            return None
    except Exception as e:
        log.warning("Netflix full screen failed: %s", e)
        return "Netflix is playing, but I couldn't make it full screen."
    hwnd = ctypes.windll.user32.GetForegroundWindow()
    if _wait_full(hwnd, 1.5):
        log.info("browser: Netflix is full screen")
        return None
    worked, _ = eyes.fallback(NETFLIX_FULL_JOB, hwnd, check=lambda: _wait_full(hwnd, 1.5),
                              page_ok=netflix_page_ok, what="Netflix full screen")
    return None if worked else "Netflix is playing, but I couldn't make it full screen."


YOUTUBE_FULL_JOB = (
    "This is a YouTube video in the browser, playing. Make it full screen: move the mouse "
    "over the video so its controls show (they hide after a few seconds; move it again if "
    "they did), then click the full-screen button at the bottom right of the player (four "
    "corners, the last button in the bar). If the video already fills the whole screen, "
    "click nothing. Never click the video itself (that pauses it). Click nothing else.")
YOUTUBE_FULL_NOTE = "The video is playing, but I couldn't make it full screen."
_YOUTUBE_SHORTS = re.compile(r"^(?:https?://)?(?:www\.|m\.)?youtube\.com/shorts/", re.I)


def _youtube_video_in_front(wait_s: float, sleep, clock):
    """Wait (up to wait_s) for Brave in front on a YouTube video's page, its title
    already YouTube's (control._press only keys a page whose tab says " - YouTube").
    (what, win): "video", "shorts", "full" (already full screen: the address bar is
    hidden then, the title still says YouTube), or (None, None) if it never showed."""
    from . import control
    end = clock() + wait_s
    while True:
        page = front_page()
        if page is not None:
            win = page["win"]
            hwnd = win.NativeWindowHandle
            if control.user32.GetForegroundWindow() == hwnd:
                url = page["url"] or ""
                title = win.Name or ""
                path = re.split(r"[?#]", url, maxsplit=1)[0]
                if _YOUTUBE_SHORTS.match(url):
                    return "shorts", win
                if _YOUTUBE_OK.match(url) and not _YOUTUBE_NEVER.search(path) and \
                        " - YouTube" in title and not _page_left(hwnd, title, clock()):
                    return "video", win
                if not url and sites.of_title(title) == "youtube" and control._is_full(hwnd):
                    return "full", win
        if clock() >= end:
            return None, None
        sleep(0.1)


# The page a tab was sent away from: window -> (its title, when). Its address bar shows the new
# address at once while the old page still stands there. In 3 of 3 full-screen tries of 23 and
# 24 Dec 2026 the first key, ~1.5 s after the address was sent, did nothing and the second did.
_LEFT: dict = {}
LEFT_S = 3.0             # still that title after this long: the same video was asked for again
PLAYER_UP_S = 1.0        # a player Windows doesn't list by then is keyed anyway
NEW_PLAYER_UP_S = 2.0    # the same after a tab was sent to a new address


def _window_video(title: str) -> str:
    """The video's name in the title of the window that shows it."""
    return _video_title(re.sub(r"\s+-\s+Brave$", "", whichbrowser.bare(title)))


def _page_left(hwnd: int, title: str, now: float) -> bool:
    old, at = _LEFT.get(hwnd, ("", 0.0))
    return bool(old) and 0 <= now - at < LEFT_S and _window_video(title) == old


def _wait_player(win, sleep, clock) -> None:
    """Until Windows lists the video of that page (its player is up then and takes keys),
    PLAYER_UP_S at most, NEW_PLAYER_UP_S when the tab was just sent there."""
    sent = 0 <= clock() - _LEFT.get(win.NativeWindowHandle, ("", -99.0))[1] < 10.0
    end = clock() + (NEW_PLAYER_UP_S if sent else PLAYER_UP_S)
    while _youtube_session(_window_video(win.Name or "")) is None and clock() < end:
        sleep(0.1)


def _youtube_full_key(win) -> bool:
    """YouTube's own full-screen key ("f") in that Brave window, with the checks
    control.app_control makes: the window in front, the page focused, only on a
    YouTube page, and never when it's full screen already ("f" toggles). True when it
    was full screen already (nothing pressed). RuntimeError when Brave isn't in front
    any more or the tab changed.
    Not app_control itself: it picks the YouTube tab again (the one playing sound, in
    the window used last), which can be another video while the new one is still
    silent; this keys the window that was just checked."""
    from . import control
    hwnd = win.NativeWindowHandle
    if control.user32.GetForegroundWindow() != hwnd:
        raise RuntimeError(whichbrowser.text("Brave isn't in front any more."))
    if control._is_full(hwnd):
        return True
    control._focus_page(win)                       # never "f" into a search box
    mods, key, _ = control.resolve("youtube", "full_screen")
    control._press(hwnd, mods, key, 1, site="youtube")
    return False


def youtube_full_screen(wait_s: float = 8.0, sleep=None, clock=None) -> str | None:
    """A YouTube video Jarvis opened goes full screen, like Netflix (design note
    11:15: "after it opens the video, it also should automatically full screen like it
    does in Netflix"). Waits up to wait_s for Brave in front on the video's page, then for
    its player (_wait_player), then YouTube's own key (only if it isn't full screen already:
    "f" toggles), checked; once more if the first key came before the player took keys;
    then the eyes click the full-screen button. Shorts have no full screen: nothing
    pressed. None once it's full screen (or a Short), else a note for the box. Never
    raises. sleep / clock: for tests."""
    from . import eyes, progress
    sleep = sleep or time.sleep
    clock = clock or time.monotonic
    try:
        progress.say("Working on it", "YouTube: full screen")
        what, win = _youtube_video_in_front(wait_s, sleep, clock)
        if what == "shorts":
            log.info("browser: a YouTube Short has no full screen; left as it is")
            return None
        if what == "full":
            log.info("browser: YouTube is already full screen")
            return None
        if win is None:
            log.info("browser: no YouTube video page in front within %.0f s; not full "
                     "screen", wait_s)
            return YOUTUBE_FULL_NOTE
        hwnd = win.NativeWindowHandle
        _wait_player(win, sleep, clock)            # it comes up and takes keys
        for attempt in (1, 2):
            if attempt == 2:
                sleep(0.8)                         # the first key came too early?
            if _youtube_full_key(win):
                log.info("browser: YouTube is already full screen")
                return None
            if _wait_full(hwnd, 1.5, sleep, clock):
                log.info("browser: YouTube is full screen")
                return None
            log.info("browser: YouTube's full-screen key didn't take (try %d)", attempt)
        if eyes.get() is None:
            log.info("browser: YouTube isn't full screen, and the eyes aren't on")
            return YOUTUBE_FULL_NOTE
        worked, _ = eyes.fallback(YOUTUBE_FULL_JOB, hwnd,
                                  check=lambda: _wait_full(hwnd, 1.5, sleep, clock),
                                  page_ok=youtube_page_ok, what="YouTube full screen")
        if worked:
            log.info("browser: YouTube is full screen (the eyes clicked it)")
            return None
        return YOUTUBE_FULL_NOTE
    except Exception as e:
        log.info("browser: YouTube full screen stopped: %s", e,
                 exc_info=not isinstance(e, RuntimeError))
        return YOUTUBE_FULL_NOTE


# ---- Prime Video and JioHotstar (owner item 5, 2026-11-20) --------------------------
# First-class players like Netflix and YouTube: play / pause through Windows' media
# session, their own keys for seeking, mute and full screen (control.ACTIONS["prime"] /
# ["hotstar"]), the eyes only on their own player pages.

# jarvis.media's Session.site words -> the site names control uses.
SESSION_SITES = {"prime video": "prime", "hotstar": "hotstar"}
PLAYER_NAMES = {"prime": "Prime Video", "hotstar": "JioHotstar"}
_PRIME_OK = re.compile(r"^(?:https?://)?(?:www\.)?(?:primevideo\.com(?:[/?#]|$)|"
                       r"amazon\.(?:in|com|co\.uk|de|ca|com\.au|co\.jp|fr|it|es)/"
                       r"(?:[^?#]*/)?(?:gp/video/|dp/))", re.I)
_PRIME_NEVER = re.compile(r"account|settings|signin|sign-in|/ap/|logout|signout|subscri|"
                          r"payment|purchase|/buy|cart|checkout|order|wallet|/pin|parental|"
                          r"manage|billing|password|signup|join|redeem|gift|offer", re.I)
_HOTSTAR_OK = re.compile(r"^(?:https?://)?(?:www\.)?(?:jio)?hotstar\.com(?:[/?#]|$)", re.I)
_HOTSTAR_NEVER = re.compile(r"subscri|paywall|payment|plans?\b|account|settings|login|"
                            r"logout|signin|sign-in|parental|manage|billing|upgrade|"
                            r"checkout|redeem|offer", re.I)


def site_url(url: str | None) -> str | None:
    """The video site of an address: "youtube" (any youtube.com page), "netflix",
    "prime" (primevideo.com, Amazon's /gp/video/ and /dp/ pages), "hotstar"
    (hotstar.com, jiohotstar.com); None for anything else (Amazon's shop pages too)."""
    u = url or ""
    if _YOUTUBE_ANY.match(u):
        return "youtube"
    if re.match(r"^(?:https?://)?(?:www\.)?netflix\.com(?:[/?#]|$)", u, re.I):
        return "netflix"
    if _PRIME_OK.match(u):
        return "prime"
    if _HOTSTAR_OK.match(u):
        return "hotstar"
    return None


def site_url_ok(site: str, url: str) -> bool:
    """May the eyes act on this page of that site? Never account, plan, payment or
    sign-in pages."""
    path = re.split(r"[?#]", url or "", maxsplit=1)[0]
    if site == "prime":
        return bool(_PRIME_OK.match(url or "")) and not _PRIME_NEVER.search(path)
    if site == "hotstar":
        return bool(_HOTSTAR_OK.match(url or "")) and not _HOTSTAR_NEVER.search(path)
    return False


def _site_page_ok(site: str, hwnd: int) -> bool:
    """That Brave window on the site's page the eyes may act on. In full screen the
    address bar is hidden: then only if the window title is the site's."""
    import ctypes

    import uiautomation as auto

    from .control import site_of_title
    url = active_url(auto.ControlFromHandle(hwnd))
    if not url:
        buf = ctypes.create_unicode_buffer(300)
        ctypes.windll.user32.GetWindowTextW(hwnd, buf, 300)
        return site_of_title(buf.value) == site
    return site_url_ok(site, url)


def prime_page_ok(hwnd: int) -> bool:
    return _site_page_ok("prime", hwnd)


def hotstar_page_ok(hwnd: int) -> bool:
    return _site_page_ok("hotstar", hwnd)


PAGE_OK = {"prime": prime_page_ok, "hotstar": hotstar_page_ok}
PLAYER_PLAY_JOB = (
    "This is {name} in the browser, on a video that is paused or hasn't started. Make it "
    "play: click its play button (in the middle of the video or at the bottom left of "
    "the player; move the mouse over the video first if the controls are hidden). Click "
    "nothing else, never a plan, subscribe or account button, and never click the video "
    "itself once it plays (that pauses it).")
PLAYER_FULL_JOB = (
    "This is {name} in the browser, playing a video. Make it full screen: move the mouse "
    "over the video so its controls show, then click the full-screen button (four "
    "corners, usually bottom right or top right of the player). If the video already "
    "fills the whole screen, click nothing. Never click the video itself (that pauses "
    "it). Click nothing else.")


def _site_in_front(site: str, wait_s: float, sleep, clock):
    """Wait (up to wait_s) for Brave in front showing the site's page (its title says
    so; the address, when readable, is the site's and not an account page). (what, win):
    "page", "full" (already full screen: address bar hidden), or (None, None)."""
    from . import control
    end = clock() + wait_s
    while True:
        page = front_page()
        if page is not None:
            win = page["win"]
            hwnd = win.NativeWindowHandle
            if control.user32.GetForegroundWindow() == hwnd and \
                    control.site_of_title(win.Name or "") == site:
                url = page["url"] or ""
                if url and site_url_ok(site, url):
                    return "page", win
                if not url and control._is_full(hwnd):
                    return "full", win
        if clock() >= end:
            return None, None
        sleep(0.1)


def player_full_screen(site: str, wait_s: float = 6.0, sleep=None, clock=None) -> str | None:
    """Prime Video or JioHotstar full screen, like netflix_full_screen (rule 53: videos
    Jarvis starts go full screen; the coordinator calls it after a resume or a start).
    Waits for Brave in front on the site's page, then the site's own key "f" only while
    the window isn't full screen ("f" toggles), checked; once more if the first key came
    too early; then the eyes click the full-screen button. None once it's full screen,
    else a note for the box. Never raises. sleep / clock: for tests."""
    from . import control, eyes, progress
    sleep = sleep or time.sleep
    clock = clock or time.monotonic
    name = PLAYER_NAMES.get(site, site)
    note = f"{name} is playing, but I couldn't make it full screen."
    if site not in PLAYER_NAMES:
        return note
    try:
        progress.say("Working on it", f"{name}: full screen")
        what, win = _site_in_front(site, wait_s, sleep, clock)
        if what == "full":
            log.info("browser: %s is already full screen", name)
            return None
        if win is None:
            log.info("browser: no %s page in front within %.0f s; not full screen",
                     name, wait_s)
            return note
        hwnd = win.NativeWindowHandle
        sleep(0.5)                                 # the player takes keys
        for attempt in (1, 2):
            if attempt == 2:
                sleep(0.8)
            if control.user32.GetForegroundWindow() != hwnd:
                raise RuntimeError(whichbrowser.text("Brave isn't in front any more."))
            if control._is_full(hwnd):             # a toggle: never pressed twice
                log.info("browser: %s is full screen", name)
                return None
            control._focus_page(win)               # never "f" into a search box
            mods, key, _ = control.resolve(site, "full_screen")
            control._press(hwnd, mods, key, 1, site=site)
            if _wait_full(hwnd, 1.5, sleep, clock):
                log.info("browser: %s is full screen", name)
                return None
            log.info("browser: %s's full-screen key didn't take (try %d)", name, attempt)
        if eyes.get() is None:
            return note
        worked, _ = eyes.fallback(PLAYER_FULL_JOB.format(name=name), hwnd,
                                  check=lambda: _wait_full(hwnd, 1.5, sleep, clock),
                                  page_ok=PAGE_OK[site], what=f"{name} full screen")
        return None if worked else note
    except Exception as e:
        log.info("browser: %s full screen stopped: %s", name, e,
                 exc_info=not isinstance(e, RuntimeError))
        return note


def netflix_player_ok(hwnd: int) -> bool:
    """Netflix's player page (/watch/), the only page the controls below may click on.
    In full screen the address bar is hidden: then the title must be Netflix's."""
    import uiautomation as auto
    url = active_url(auto.ControlFromHandle(hwnd))
    if url and not is_netflix_show(url):
        return False
    return netflix_page_ok(hwnd)


_NETFLIX_SHOW_CONTROLS = ("move the mouse over the video so its controls show (they hide "
                          "after a few seconds; move it again if they did). Never click "
                          "the video itself (that pauses it).")
NETFLIX_CONTROL_JOBS = {
    "next_episode": (
        "This is Netflix in the browser, playing a show. Go to the next episode: "
        + _NETFLIX_SHOW_CONTROLS + " Then click the Next Episode button in the control "
        "bar at the bottom (an arrow with a bar, near the right), or a \"Next Episode\" "
        "button if one shows on the video. Click nothing else. DONE once the next "
        "episode starts; NOT_FOUND if there's no next-episode button (a film, or the "
        "last episode)."),
    "subtitles": (
        "This is Netflix in the browser, playing a video. Turn its subtitles {how}: "
        + _NETFLIX_SHOW_CONTROLS + " Then click the Audio & Subtitles button in the "
        "control bar at the bottom right (a speech-bubble icon), and under Subtitles "
        "click {pick}. Then move the mouse away so the menu closes. Click nothing else. "
        "DONE when it's chosen; NOT_FOUND if there is no such menu."),
    "skip_intro": (
        "This is Netflix in the browser, playing a show. If a \"Skip Intro\" (or \"Skip "
        "Recap\") button shows on the video, usually bottom right, click it once. If "
        "there isn't one, move the mouse over the video once and look again. Click "
        "nothing else. DONE after clicking it; NOT_FOUND if there's no such button."),
    "speed": (
        "This is Netflix in the browser, playing a video. Set its playback speed to "
        "{speed}: " + _NETFLIX_SHOW_CONTROLS + " Then click the Playback Speed button in "
        "the control bar at the bottom (a speedometer icon) and choose {speed} (1x is "
        "\"1x (Normal)\"). Click nothing else. DONE when it's chosen; NOT_FOUND if there "
        "is no such button."),
}
NETFLIX_SPEEDS = [0.5, 0.75, 1.0, 1.25, 1.5]
_LANGUAGES = {"english", "hindi", "spanish", "french", "german", "japanese", "korean",
              "tamil", "telugu", "punjabi", "marathi", "bengali", "arabic", "portuguese",
              "italian", "chinese", "urdu", "malayalam", "kannada", "gujarati"}


def netflix_control(action: str, detail: str = "") -> str | None:
    """Netflix's own buttons for what has no dependable key: the next episode,
    subtitles, Skip Intro, speed (2026-11-18 probe: "Netflix has no subtitles", "next
    episode" opened the drives' next episode, "skip the intro" became a 90 s seek). The
    eyes click them, only on Netflix's player page. None when done, else a note."""
    from . import control, eyes
    action = {"next": "next_episode", "captions": "subtitles"}.get(action, action)
    try:
        hwnd = control.target_window("netflix")    # shows the tab, in front, page focused
    except RuntimeError as e:
        return str(e)
    if not netflix_player_ok(hwnd):
        return "Netflix isn't playing a show right now."
    if eyes.get() is None:
        if action == "skip_intro" and control.user32.GetForegroundWindow() == hwnd:
            control._press(hwnd, [], "s", 1)       # Netflix's skip-intro key, unchecked
            log.info("browser: no eyes; pressed Netflix's skip-intro key")
            return None
        return "I need my eyes for that on Netflix, and they aren't on (Claude isn't ready)."
    job = NETFLIX_CONTROL_JOBS[action]
    what = {"next_episode": "Netflix's next episode", "subtitles": "Netflix's subtitles",
            "skip_intro": "Netflix's Skip Intro", "speed": "Netflix's speed"}[action]
    if action == "subtitles":
        said = (detail or "").lower()
        lang = next((w.title() for w in re.findall(r"[a-z]+", said) if w in _LANGUAGES), "")
        if re.search(r"\boff\b", said):
            job = job.format(how="off", pick="Off")
        else:
            job = job.format(how="on", pick=(f"{lang}" if lang else
                                             "English (or Off if English is already on)"))
    elif action == "speed":
        v = control.speed_value(detail) or 1.0
        v = min(NETFLIX_SPEEDS, key=lambda s: abs(s - v))
        job = job.format(speed=f"{v:g}x")
    win = None
    before = ""
    if action == "next_episode":
        import uiautomation as auto
        win = auto.ControlFromHandle(hwnd)
        before = active_url(win)
    worked, res = eyes.fallback(job, hwnd, page_ok=netflix_player_ok, what=what)
    if res is not None and res.said == "NOT_FOUND":
        return {"next_episode": "There's no next episode button (a film, or the last "
                                "episode?).",
                "skip_intro": "There's no Skip Intro button right now.",
                "subtitles": "I couldn't find Netflix's subtitles menu.",
                "speed": "I couldn't find Netflix's speed button."}[action]
    if res is not None and res.stopped:
        return f"I stopped ({res.stopped})."
    if not worked:
        return "I couldn't do that on Netflix."
    if action == "next_episode" and before:
        time.sleep(1.5)
        after = active_url(win)
        if after and after == before:
            return "Netflix didn't go to the next episode."
    return None


def netflix_eyes_play(win) -> str | None:
    """The last try for a Netflix video that won't start: the eyes look at the page and
    click its play button. None if it plays afterwards, else a message for the box."""
    from . import eyes, netflix_flow, profiles
    # "Who's watching?" first, by the free OCR look (2026-11-26 23:58: the picker showed
    # over a search page, the eyes were paid to say PROFILE and the box told him to pick
    # it himself): his saved profile is clicked (profiles.handle), else he is asked.
    got = profiles.handle("netflix", win, wait_s=0.0, page_ok=netflix_picker_ok)
    if got is not None:
        return got
    try:
        url = active_url(win)
    except Exception:
        url = ""
    url = url if isinstance(url, str) else ""
    if netflix_flow.page(url).kind in ("search", "browse"):
        # No show on this page: nothing for the eyes to press (they'd start whatever the
        # home page shows). Ask, like "play Netflix" on the home page.
        from .tools import Question
        log.info("browser: Netflix is on %r, not a show; asking which", url[:40])
        return Question("Which show?")
    if eyes.get() is None:
        return "Netflix didn't start. Press play there."
    if not _bring_up(win):
        return "Netflix didn't start, and I couldn't bring it up. Press play there."
    worked, res = eyes.fallback(NETFLIX_PLAY_JOB, win.NativeWindowHandle,
                                check=lambda: netflix_playing(wait_s=4.0),
                                page_ok=netflix_page_ok, what="Netflix")
    if worked:
        return None
    if res is None:
        return "Netflix didn't start. Press play there."
    if res.said == "PROFILE":
        # The picker (2026-11-22): his saved profile (OCR, else the eyes click it:
        # profiles.handle), or "Which profile?".
        got = profiles.handle("netflix", win, seen=True, page_ok=netflix_picker_ok, url=url)
        if got is not None:
            return got
        return "Netflix is asking who's watching. Pick your profile, then ask me again."
    if res.stopped:
        return f"I stopped ({res.stopped}). Press play on Netflix."
    return "Netflix didn't start, even after I clicked. Press play there."


def netflix_resume(win, wait_s: float = 0.0, cancel=None) -> str | None:
    """Netflix open on a show but Windows lists no Netflix player (2026-11-17: "play
    Netflix" only switched to the tab). Bring it up; if a player appears (playing, or
    paused: then play_session), use it; otherwise click the player's centre, checked,
    and only then the eyes (netflix_flow.resume, 2026-11-21: the eyes clicked the same
    spot every time, 4-5 s and a paid call each). 2026-11-17 20:59: no player listed,
    space did nothing; the owner (21:05): that "weird pause" needs a click, not space.
    wait_s: a tab just switched to gets that long for a player to appear by itself.
    cancel: the stop word's event (no click, no eyes once it's set)."""
    from . import netflix_flow
    return netflix_flow.resume(win, wait_s=wait_s, cancel=cancel)


# ---- One tab per site (design note) -----------------------------------------------
# "When I ask it to play a certain song on YouTube, it just opens new tabs every time ...
# when I ask for a different song on YouTube right after, or within a certain time frame
# after, shouldn't it just search on that particular tab and play? ... sometimes Netflix
# is open, it opens a new tab for some new search." The rules (open_page(reuse=True)):
#   YouTube: the tab Jarvis used for YouTube last (opened, navigated or switched to), if
#     that was under YOUTUBE_REUSE_S ago and the tab still shows YouTube; else an idle
#     YouTube home tab (title just "YouTube", no sound); else a new tab (remembered).
#   Netflix / Prime Video / JioHotstar: the site's open tab (one tab per site): the one
#     showing in a window, else the one with sound, else the one Jarvis used last, else
#     the newest. No time limit: he wants one Netflix tab.
#   Never: a tab of another site, a tab on an account / sign-in / settings page of its
#     site (the site's NEVER pattern), or when the address bar can't be reached safely.
#     Then a new tab, as before.
# A reused tab is navigated in place: shown, Brave in front, Ctrl+L, the address typed
# with SendInput (never the clipboard), Delete (drops Chromium's inline autocompletion,
# which would otherwise send a longer address from history), checked, Enter.
REUSE_SITES = ("youtube", "netflix", "prime", "hotstar")
YOUTUBE_REUSE_S = 30 * 60
_SITE_NEVER = {"youtube": _YOUTUBE_NEVER, "netflix": _NETFLIX_NEVER, "prime": _PRIME_NEVER,
               "hotstar": _HOTSTAR_NEVER}   # a tab on such a page is never navigated away
_LAST_TABS: dict[str, dict] = {}     # site -> {"rid", "hwnd", "at", "url"}
_LAST_LOCK = threading.Lock()
NEW_TAB_WAIT_S = 1.5                 # looking for the new tab after opening one


def _rid(tab) -> tuple | None:
    """A Brave tab's UI Automation runtime id (stable while the tab lives), or None."""
    try:
        rid = tab.GetRuntimeId()
        return tuple(int(x) for x in rid) if rid else None
    except Exception:
        return None


def remember_tab(site: str, win, tab, url: str = "", clock=None) -> None:
    """Jarvis just used this tab for the site: the next request can find it again."""
    rid = _rid(tab) if tab is not None else None
    if rid is None or site not in REUSE_SITES:
        return
    with _LAST_LOCK:
        _LAST_TABS[site] = {"rid": rid, "hwnd": getattr(win, "NativeWindowHandle", None),
                            "at": (clock or time.monotonic)(), "url": url or ""}


def forget_tabs() -> None:
    with _LAST_LOCK:
        _LAST_TABS.clear()


def _last(site: str) -> dict | None:
    with _LAST_LOCK:
        got = _LAST_TABS.get(site)
        return dict(got) if got else None


def _find_rid(rid, tabs) -> dict | None:
    return next((t for t in tabs if _rid(t["tab"]) == rid), None) if rid else None


def reuse_target(site: str, tabs: list | None = None, clock=None,
                 within_s: float | None = None) -> tuple[dict | None, str]:
    """(a brave_tabs entry to navigate, why) for a page of this site, or (None, why a new
    tab opens). See the rules above."""
    if site not in REUSE_SITES:
        return None, f"{site} isn't a one-tab site"
    tabs = brave_tabs() if tabs is None else tabs
    now = (clock or time.monotonic)()
    last = _last(site)
    if site == "youtube":
        within = YOUTUBE_REUSE_S if within_s is None else within_s
        if last and within > 0:
            age = now - last["at"]
            if age <= within:
                hit = _find_rid(last["rid"], tabs)
                if hit is None:
                    why = "the YouTube tab I used last is closed"
                elif hit["site"] != "youtube":
                    why = f"the YouTube tab I used last shows {hit['title']!r} now"
                else:
                    return hit, f"the YouTube tab I used {age / 60:.0f} min ago"
            else:
                why = f"the YouTube tab I used last was {age / 60:.0f} min ago (over " \
                      f"{within / 60:.0f})"
        else:
            why = "no YouTube tab of mine yet" if within > 0 else "YouTube tab reuse is off"
        home = next((t for t in tabs if t["site"] == "youtube" and t["title"] == "YouTube"
                     and not t["audible"]), None)
        if home is not None:
            return home, f"an idle YouTube home tab ({why})"
        return None, why
    mine = [t for t in tabs if t["site"] == site]
    if not mine:
        return None, f"no {sites.name(site)} tab is open"
    hit = next((t for t in mine if t["showing"]), None) or \
        next((t for t in mine if t["audible"]), None) or \
        (_find_rid(last["rid"], mine) if last else None) or mine[-1]
    return hit, f"the open {sites.name(site)} tab"


def _bare(url: str) -> str:
    u = re.sub(r"^[a-z][a-z0-9+.-]*://", "", (url or "").strip(), flags=re.I).lower()
    return re.sub(r"^www\.", "", u).rstrip("/")


def _in_address_bar(f: dict | None, hwnd) -> bool:
    if not f or (f.get("name") or "") not in whichbrowser.bars():
        return False
    top = f.get("hwnd")
    return not top or not hwnd or int(top) == int(hwnd)


class _Keys:
    """The real side of navigate_tab: the window in front, Brave up, keys (SendInput, the
    clipboard is never touched), the focused element, the address. Tests pass a fake."""

    def front(self) -> int:
        import ctypes
        return int(ctypes.windll.user32.GetForegroundWindow() or 0)

    def bring_up(self, win) -> bool:
        return _bring_up(win, force=True)

    def press(self, mods: list[str], key: str) -> None:
        from . import agent
        agent._send(agent.key_inputs(mods, key))
        time.sleep(0.03)

    def vk(self, code: int) -> None:
        from . import agent
        agent._send([agent._key_input(code, False), agent._key_input(code, True)])
        time.sleep(0.03)

    def type_text(self, text: str) -> None:
        from . import agent
        agent._send(agent.unicode_inputs(text))

    def focused(self) -> dict | None:
        from .agent import focused_info
        return focused_info()

    def url(self, win) -> str:
        return active_url(win, wait=0.2)

    def sleep(self, s: float) -> None:
        time.sleep(s)

    def clock(self) -> float:
        return time.monotonic()


VK_DELETE, VK_ESCAPE = 0x2E, 0x1B


_NEWTAB_URL = re.compile(r"^(?:about:(?:blank|newtab)|[a-z]+://(?:newtab|new-tab-page)/?)?$", re.I)


def navigate_tab(win, tab, url: str, site: str | None, keys=None) -> bool:
    """Show that tab and send it to url (see the rules above). True once Enter was
    pressed on the right address; False (nothing sent) when it wasn't safe: the caller
    opens a new tab."""
    k = keys or _Keys()
    hwnd = getattr(win, "NativeWindowHandle", None)
    try:
        tab.GetSelectionItemPattern().Select()
    except Exception:
        log.info("browser: couldn't show the %s tab to reuse it", site, exc_info=True)
        return False
    if not k.bring_up(win) or k.front() != hwnd:
        log.info("browser: couldn't bring Brave up to reuse its %s tab", site)
        return False
    # The address bar follows a tab switch a moment later (netflix_page): read it until
    # it shows the site, at most 0.6 s, before judging what the tab is on.
    before = k.url(win)
    end = k.clock() + 0.6

    def there(url: str) -> bool:                 # site None: the empty tab
        return bool(_NEWTAB_URL.match(url)) if site is None else sites.of_url(url) == site
    while before and not there(before) and k.clock() < end:
        k.sleep(0.05)
        before = k.url(win)
    if site is None and before and not there(before):
        log.info("browser: something stands in the empty tab's address bar; leaving it")
        return False
    if before:
        now_site = sites.of_url(before)
        if now_site is not None and now_site != site:
            log.info("browser: the tab shows %s now, not %s; not reusing it", now_site, site)
            return False
        never = _SITE_NEVER.get(site)
        if never is not None and never.search(before.split("?")[0]):
            log.info("browser: the %s tab is on %r; leaving it, a new tab", site, before[:60])
            return False
    for attempt in range(2):
        if k.front() != hwnd:
            return False
        k.press(["ctrl"], "l")
        if any(k.sleep(0.03) or _in_address_bar(k.focused(), hwnd) for _ in range(5)):
            break
        if attempt == 0:
            # A video in full screen hides the address bar: Esc ends full screen first.
            log.info("browser: the address bar didn't take the focus; Esc, then again")
            k.vk(VK_ESCAPE)
            k.sleep(0.4)
    else:
        log.info("browser: couldn't reach the address bar of the %s tab", site)
        return False
    if k.front() != hwnd:
        return False
    k.type_text(url)
    k.vk(VK_DELETE)                  # Chromium's inline completion, if any, goes
    k.sleep(0.05)
    typed = k.url(win)
    if _bare(typed) != _bare(url) or k.front() != hwnd or \
            not _in_address_bar(k.focused(), hwnd):
        log.info("browser: the address bar shows %r, not the address typed; undoing it",
                 (typed or "")[:80])
        k.vk(VK_ESCAPE)
        k.vk(VK_ESCAPE)
        return False
    if site == "youtube":
        _LEFT[hwnd] = (_window_video(getattr(win, "Name", "") or ""), k.clock())
    k.press([], "enter")
    log.info("browser: sent the %s tab from %s to %s", site, _bare(before)[:60] or "?",
             _bare(url)[:80])
    return True


def _reuse_site_tab(site: str, url: str, within_s: float | None, keys=None) -> bool:
    """open_page's reuse: the site's tab navigated to url (and remembered), True; else
    False with the reason in the log."""
    try:
        tabs = brave_tabs()
        hit, why = reuse_target(site, tabs, within_s=within_s)
    except Exception:
        log.debug("couldn't look for a %s tab to reuse", site, exc_info=True)
        return False
    if hit is None:
        log.info("browser: a new tab for %s: %s", site, why)
        return False
    log.info("browser: reusing %s for %s (%r)", why, url[:80],
             titlemask.shown(hit["title"], whichbrowser.exe(), site)[:60])
    try:
        ok = navigate_tab(hit["win"], hit["tab"], url, site, keys=keys)
    except Exception:
        log.info("browser: reusing the %s tab failed; a new tab", site, exc_info=True)
        return False
    if ok:
        remember_tab(site, hit["win"], hit["tab"], url)
    else:
        log.info("browser: a new tab for %s: the tab couldn't be reused safely", site)
    return ok


def _remember_new(site: str, before: set, url: str, wait_s: float | None = None,
                  sleep=time.sleep, clock=time.monotonic) -> None:
    """After opening a new tab: find it (a tab that wasn't there before; the one showing
    first) and remember it for the next request. Not found in time: nothing kept."""
    end = clock() + (NEW_TAB_WAIT_S if wait_s is None else wait_s)
    while True:
        try:
            new = [t for t in brave_tabs() if _rid(t["tab"]) not in before]
        except Exception:
            new = []
        if new:
            t = next((x for x in new if x["showing"]), new[0])
            remember_tab(site, t["win"], t["tab"], url)
            log.info("browser: remembered the new %s tab", site)
            return
        if clock() >= end:
            log.info("browser: couldn't find the new %s tab to remember it", site)
            return
        sleep(0.1)


# ---- an empty new tab is used before another one is opened (design note: "it still chooses
# to open it in another new tab instead of that already free new tab that's open") ----------------
_EMPTY = re.compile(r"^new tab$", re.I)          # never "New Private Tab"
_ADDRESS_MAX = 1500                              # a longer address isn't typed


def empty_tab() -> dict | None:
    """An open tab with nothing in it, one that shows first."""
    return max((t for t in brave_tabs() if _EMPTY.match((t["title"] or "").strip())),
               key=lambda t: bool(t["showing"]), default=None)


def _into_empty(url: str, site: str | None, keys=None) -> bool:
    """The address goes into an empty tab. False: there is none, or it wasn't safe."""
    if len(url) > _ADDRESS_MAX or not url.isprintable():
        return False
    try:
        hit = empty_tab()
        if hit is None or not navigate_tab(hit["win"], hit["tab"], url, None, keys=keys):
            return False
    except Exception:
        log.info("browser: the empty tab couldn't be used; a new tab", exc_info=True)
        return False
    if site in REUSE_SITES:
        remember_tab(site, hit["win"], hit["tab"], url)
    log.info("browser: used the empty tab that was open")
    return True


def open_page(browser: str, url: str, title: str | None = None,
              site: str | None = None, reuse: bool = False,
              reuse_s: float | None = None) -> str:
    """Open url in Brave (or switch to its tab) and bring Brave to the front.
    Returns "switched", "reused" or "opened". title: an open tab with that page title is
    reused. site (jarvis.sites, a web app's own site): an open tab of that site is
    reused, by the site's own title shape; a title that is just the name of the
    address's site ("Prime Video" for primevideo.com, "WhatsApp" for web.whatsapp.com)
    means the same (2026-11-21 20:49: "Open Prime Video" switched to a YouTube video
    named "... | Prime Video"). reuse (2026-11-27): a YouTube / Netflix / Prime Video /
    JioHotstar address goes into that site's tab (the rules above; reuse_s: the YouTube
    window, default YOUTUBE_REUSE_S). Otherwise a new tab."""
    url_site = sites.of_url(url)
    one_tab = reuse and url_site in REUSE_SITES
    if site is None and title and sites.whole_name(title) and \
            sites.whole_name(title) == url_site:
        site = sites.whole_name(title)
    if title or site:
        hit = find_tab(title or "", site=site)
        if hit and site is None and "youtube.com/watch" in url and \
                not _same_video(title or "", hit[1].Name or ""):
            hit = None
        if hit:
            win, tab = hit
            try:
                tab.GetSelectionItemPattern().Select()
                _bring_up(win, force=True)
                log.info("browser: switched to the open tab for %r",
                         titlemask.shown(title, whichbrowser.exe(), site or "") or site)
                if url_site in REUSE_SITES:
                    remember_tab(url_site, win, tab, url)
                if "youtube.com/watch" in url:
                    _play_if_paused(win, tab)
                return "switched"
            except Exception:
                log.debug("couldn't select tab", exc_info=True)

    if one_tab and _reuse_site_tab(url_site, url, reuse_s):
        return "reused"
    if _into_empty(url, url_site):
        return "opened"
    before = None
    if one_tab:
        try:
            before = {_rid(t["tab"]) for t in brave_tabs()}
        except Exception:
            before = None
    if browser and Path(browser).exists():
        timing.effect()
        subprocess.Popen([browser, url])
    else:
        timing.effect()
        os.startfile(url)
    # Brave opens the tab in its last-used window but may stay behind other apps.
    front_brave()
    if before is not None:
        _remember_new(url_site, before, url)
    return "opened"


def _front_exe() -> str:
    """The program of the window in front, lower case ("" if it can't be read)."""
    import ctypes
    try:
        from .control import _exe
        return (_exe(ctypes.windll.user32.GetForegroundWindow()) or "").lower()
    except Exception:
        return ""


def front_brave(wait_s: float = 4.0, sleep=time.sleep, clock=time.monotonic) -> bool:
    """After a page is asked for: Brave in front, checked. 2026-11-18 15:27 ("when I
    asked it to open Brave, it didn't bring it to the foreground"): Jarvis tried once,
    0.15 s after asking Brave for the page, never checked, with Quick settings in
    front. Now it tries until Brave is in front (up to wait_s; Brave may still be
    starting), the third try and later the hard way (bring_to_front force)."""
    end = clock() + wait_s
    tries = 0
    sleep(0.15)
    while True:
        if _front_exe() == whichbrowser.exe():
            return True
        wins = app_windows(whichbrowser.exe())
        if wins:
            tries += 1
            if bring_to_front(wins[0].NativeWindowHandle, force=tries >= 3):
                return True
        if clock() >= end:
            break
        sleep(0.2)
    log.info("browser: couldn't bring Brave to the front after %d tries (%s is in front)",
             tries, _front_exe() or "nothing")
    return False
