"""Shortcuts and window moves in the apps Jarvis works with.

Design note: Jarvis answered "I can't make the video full screen, click the
button yourself". Anything an app does with a keyboard shortcut, or a window move, is
something Jarvis can do:

    app_control(app, action, seconds, keys)   e.g. youtube full_screen, video player
                                              forward 30 s; action "other" + keys for
                                              any other shortcut of that app
    window(action, app)                       maximize / minimize / restore / front

The model names the action; this file knows each app's keys (tested 2026-11-17: given
raw keys, the 9B model pressed Brave's F11 for a YouTube video, Brave's Back for "go
back 30 seconds", and YouTube's "l" in VLC).

Safety: keys only go to Brave, Spotify and video players, never to chat, mail or
file windows; one shortcut per call (it can't type words); keys that send, delete,
close or paste are refused (validate_keys); and every press first checks the app is
still the window in front, so a key can never land in another app.
"""
from __future__ import annotations

import ctypes
from ctypes import wintypes
import logging
import re
import time

import psutil

from . import timing, whichbrowser
from .winfocus import app_windows, bring_to_front

log = logging.getLogger("jarvis")
user32 = ctypes.windll.user32

PLAYERS = ("vlc.exe", "mpc-hc64.exe", "mpc-hc.exe", "mpc-be64.exe", "potplayermini64.exe",
           "potplayer.exe", "mpv.exe", "wmplayer.exe", "microsoft.media.player.exe",
           "video.ui.exe")
# The apps keys may go to. "youtube" is Brave showing a YouTube tab.
APPS = {"youtube": ("brave.exe",), "brave": ("brave.exe",), "spotify": ("spotify.exe",),
        "video player": PLAYERS, "netflix": ("brave.exe",), "prime": ("brave.exe",),
        "hotstar": ("brave.exe",),
        # Apple TV is its own Windows app, never the website (design note).
        "apple tv": ("appletv.exe",)}
FRIENDLY = {"brave.exe": "Brave", "taskmgr.exe": "Task Manager", "spotify.exe": "Spotify", "vlc.exe": "VLC",
            "whatsapp.exe": "WhatsApp", "whatsapp.root.exe": "WhatsApp",
            "explorer.exe": "File Explorer", "claude.exe": "Claude",
            "wispr flow.exe": "Wispr Flow", "appletv.exe": "Apple TV"}


def friendly(exe: str) -> str:
    """The name of a program's window ("chrome.exe" -> "Chrome" when that's his browser)."""
    if exe and exe == whichbrowser.exe():
        return whichbrowser.name()
    return FRIENDLY.get(exe, exe.removesuffix(".exe"))


def app_exes(app: str) -> tuple:
    """APPS, with the browser Jarvis drives in Brave's place (jarvis.whichbrowser)."""
    return tuple(whichbrowser.exe() if e == whichbrowser.BRAVE.exe else e for e in APPS[app])


def app_name(app: str, default: str | None = None) -> str:
    """APP_NAMES for the box: "Brave", or "The browser" when it's another one."""
    return whichbrowser.text(APP_NAMES[app]) if app in APP_NAMES else \
        app if default is None else default

MODIFIERS = {"ctrl": 0x11, "control": 0x11, "shift": 0x10, "alt": 0x12}
NAMED = {"space": 0x20, "spacebar": 0x20, "esc": 0x1B, "escape": 0x1B, "tab": 0x09,
         "left": 0x25, "up": 0x26, "right": 0x27, "down": 0x28, "home": 0x24, "end": 0x23,
         "pageup": 0x21, "pgup": 0x21, "pagedown": 0x22, "pgdn": 0x22,
         ",": 0xBC, "comma": 0xBC, ".": 0xBE, "period": 0xBE, "/": 0xBF, ";": 0xBA,
         "'": 0xDE, "[": 0xDB, "]": 0xDD, "-": 0xBD, "minus": 0xBD, "=": 0xBB, "`": 0xC0,
         "\\": 0xDC, "plus": 0xBB,
         # Only for the players' own full-screen keys (PLAYER_FULL_KEYS: Alt+Enter,
         # PotPlayer's Enter). The model can never press it: validate_keys refuses
         # every FORBIDDEN_KEYS key first.
         "enter": 0x0D}
NAMED.update({f"f{i}": 0x6F + i for i in range(1, 13)})
# How the model may spell them: "Right Arrow", "ArrowRight", "Page Down", "Esc key".
for _k in ("left", "up", "right", "down"):
    NAMED[_k + "arrow"] = NAMED["arrow" + _k] = NAMED[_k]
NAMED.update({c: ord(c.upper()) for c in "abcdefghijklmnopqrstuvwxyz0123456789"})
# Characters typed with shift: ">" is shift+".", the way YouTube lists "speed up".
SHIFTED = {">": ".", "<": ",", "?": "/", ":": ";", '"': "'", "{": "[", "}": "]", "_": "-",
           "~": "`", "|": "\\", "!": "1", "@": "2", "#": "3", "$": "4", "%": "5", "^": "6",
           "&": "7", "*": "8", "(": "9", ")": "0"}
# Never pressed: they send (enter), delete, or are the Windows key.
FORBIDDEN_KEYS = {"enter", "return", "delete", "del", "backspace", "insert", "win",
                  "windows", "lwin", "rwin", "super", "meta", "cmd", "apps", "menu"}
# Never pressed: close a tab / window / app, quit, print, save, paste, cut.
FORBIDDEN_COMBOS = {("alt", "f4"), ("ctrl", "w"), ("ctrl", "f4"), ("ctrl", "q"),
                    ("ctrl", "shift", "w"), ("ctrl", "shift", "q"), ("ctrl", "p"),
                    ("ctrl", "v"), ("ctrl", "x"), ("ctrl", "shift", "v"),
                    ("ctrl", "s")}
# Spotify's own shortcut list: ctrl+s is shuffle there, not "save".
ALLOWED_IN = {("ctrl", "s"): {"spotify"}}
MAX_TIMES = 10
MAX_SEEK_PRESSES = 30
SHELL_CLASSES = {"Progman", "WorkerW", "Shell_TrayWnd", "Shell_SecondaryTrayWnd"}


class BadKeys(ValueError):
    """A shortcut Jarvis won't press. The message is safe to show the owner."""


def parse_keys(keys: str) -> tuple[list[str], str]:
    """'Ctrl + Shift + N' -> (['ctrl', 'shift'], 'n'); '>' -> (['shift'], '.')."""
    text = keys.strip().lower().replace("control", "ctrl")
    text = re.sub(r"\s*\+\s*", "+", text)
    if "+" not in text and len(text.split()) > 1 and text.split()[0] in MODIFIERS:
        text = "+".join(text.split())               # "ctrl shift t" -> "ctrl+shift+t"
    if text in ("+", "shift++", "ctrl++"):
        text = text[:-1] + "plus"
    parts = [p.strip() for p in text.split("+") if p.strip()]
    if not parts:
        raise BadKeys("Which key?")
    *mods, key = parts
    key = re.sub(r"(key|button)$", "", key.replace(" ", "")) or key.replace(" ", "")
    if key in SHIFTED:
        mods.append("shift")
        key = SHIFTED[key]
    if key in MODIFIERS:                       # "alt" alone opens menus; "ctrl" does nothing
        raise BadKeys(f"I won't press {keys} on its own.")
    for m in mods:
        if m not in MODIFIERS:
            raise BadKeys(f"I won't press {keys}.")
    mods = sorted({"control": "ctrl"}.get(m, m) for m in set(mods))
    order = {"ctrl": 0, "shift": 1, "alt": 2}
    return sorted(mods, key=order.get), key


def validate_keys(app: str, keys: str) -> tuple[list[str], str]:
    mods, key = parse_keys(keys)
    if key in FORBIDDEN_KEYS or key not in NAMED:
        raise BadKeys(f"I won't press {keys}.")
    combo = tuple(mods) + (key,)
    if combo in FORBIDDEN_COMBOS and app not in ALLOWED_IN.get(combo, set()):
        raise BadKeys(f"I won't press {keys}: it can close, save or paste things.")
    return mods, key


def _exe(hwnd: int) -> str:
    pid = ctypes.c_ulong()
    user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
    try:
        return psutil.Process(pid.value).name().lower()
    except Exception:
        return ""


def _title(hwnd: int) -> str:
    buf = ctypes.create_unicode_buffer(300)
    user32.GetWindowTextW(hwnd, buf, 300)
    return buf.value


def in_front() -> str:
    """One line for the AI model: the app the owner is looking at."""
    hwnd = user32.GetForegroundWindow()
    exe = _exe(hwnd)
    if not exe:
        return ""
    name = friendly(exe)
    title = re.sub(r"\s+-\s+(Brave|YouTube.*)$", "", whichbrowser.bare(_title(hwnd))
                   if exe == whichbrowser.exe() else _title(hwnd)).strip()
    if exe == whichbrowser.exe() and site_of_title(_title(hwnd)) == "youtube":
        name = f"{name} (YouTube)"
    if exe in PLAYERS:
        name += " (video player)"
    return f"In front: {name}" + (f", {title[:80]}" if title else "") + "."


def _brave_tab(hwnd: int) -> str | None:
    """Brave's showing tab, by its window title ("(3) " message counts left out); None
    for any other app or if it can't be read."""
    try:
        if _exe(hwnd) != whichbrowser.exe():
            return None
        return re.sub(r"^\(\d+\)\s*", "", _title(hwnd)).strip()
    except Exception:
        return None


# The page a key is meant for (site -> words its tab's title has). Prime Video and
# JioHotstar (2026-11-20, owner item 5): their tabs say "Prime Video" / "Hotstar".
SITE_WORDS = {"youtube": " - YouTube", "netflix": "Netflix", "prime": "Prime Video",
              "hotstar": "Hotstar"}


def site_of_title(title: str | None) -> str | None:
    """The video site a Brave tab or window title belongs to: "youtube", "netflix",
    "prime", "hotstar" (any other player control knows, APP_NAMES), or None. By the
    site's own title shape (jarvis.sites, 2026-11-21): its name a whole part at the end
    or the start, the end first. A YouTube video called "Invincible Season 5 | Prime
    Video" (seen 2026-11-20) is YouTube; "Top 10 Netflix shows" is nothing."""
    from . import sites
    return sites.of_title(title, among=tuple(s for s in sites.VIDEO if s in APP_NAMES))


def _check_site(hwnd: int, site: str | None) -> None:
    """Keys meant for a site's page ("youtube" / "netflix" / "prime" / "hotstar"): if the
    window is Brave, its showing tab must be that page, else nothing is pressed."""
    want = SITE_WORDS.get(site or "")
    tab = _brave_tab(hwnd) if want else None
    if tab is not None and site_of_title(tab) != site:
        log.info("control: Brave shows %r, not %s; keys stopped", tab, site)
        raise RuntimeError("The tab changed, so I stopped.")


def _press(hwnd: int, mods: list[str], key: str, times: int, site: str | None = None) -> None:
    """Press the shortcut `times` times, checking before each press that the app is
    still in front (a key must never land in another window). In Brave also the tab:
    still the one the first press went to, and the site's page (`site`: "youtube" /
    "netflix") when the keys are meant for one, so a seek never types into a WhatsApp Web
    tab he switched to (stress test 2026-11-18). Modifiers are always released, even if
    something fails halfway."""
    vk_mods = [MODIFIERS[m] for m in mods]
    vk = NAMED[key]
    tab = _brave_tab(hwnd)
    for _ in range(times):
        if user32.GetForegroundWindow() != hwnd:
            raise RuntimeError("The app isn't in front any more, so I stopped.")
        if tab is not None:
            now = _brave_tab(hwnd)
            if now != tab:
                log.info("control: Brave's tab changed (%r -> %r); keys stopped", tab, now)
                raise RuntimeError("The tab changed, so I stopped.")
            _check_site(hwnd, site)
        from . import inputwatch
        inputwatch.own("key")
        try:
            for m in vk_mods:
                user32.keybd_event(m, 0, 0, 0)
            user32.keybd_event(vk, 0, 0, 0)
            user32.keybd_event(vk, 0, 2, 0)
        finally:
            for m in reversed(vk_mods):
                user32.keybd_event(m, 0, 2, 0)
        time.sleep(0.06)


def _youtube_window():
    """(window, tab) of the YouTube video the owner means: the one on screen in the
    Brave window used last, else the only open one. None if there's no video."""
    from .browser import pick_tab, video_tabs
    hits = video_tabs("")
    playing = [h for h in hits if "audio playing" in (h["tab"].Name or "").lower()]
    hit = pick_tab(playing) or pick_tab(hits)
    return (hit["win"], hit["tab"]) if hit else None


def _focus_page(win) -> None:
    """Put the keyboard in the web page (not the address bar or a search box), where
    YouTube listens for its shortcuts."""
    import uiautomation as auto
    try:
        for ctrl, _ in auto.WalkControl(win, maxDepth=12):
            if ctrl.ControlTypeName == "DocumentControl":
                ctrl.SetFocus()
                return
    except Exception:
        log.debug("couldn't focus the page", exc_info=True)


def _site_tab(site: str):
    """(window, tab) of the Brave page of a video site ("prime" / "hotstar"), by
    site_of_title (a YouTube video named "... | Prime Video" is not Prime Video); tab
    None when it's the tab showing in that window. Several tabs: the one playing sound.
    None if no such page is open."""
    from .browser import _tab_items
    hits = []
    for win in app_windows(whichbrowser.exe()):
        try:
            if site_of_title(win.Name) == site:
                return win, None
            for ctrl in _tab_items(win):
                if site_of_title(ctrl.Name) == site:
                    hits.append((win, ctrl))
        except Exception:
            continue
    sound = [h for h in hits if re.search(r"(?i)audio playing|playing audio", h[1].Name or "")]
    return (sound or hits or [None])[0]


def target_window(app: str) -> int:
    """Bring the app's window to the front and return its handle."""
    if app in ("prime", "hotstar"):
        found = _site_tab(app)
        if found is None:
            raise RuntimeError(whichbrowser.text(f"{APP_NAMES[app]} isn't open in Brave."))
        win, tab = found
        if tab is not None:
            try:
                tab.GetSelectionItemPattern().Select()
            except Exception:
                log.debug("couldn't select the %s tab", app, exc_info=True)
        hwnd = win.NativeWindowHandle
        bring_to_front(hwnd)
        time.sleep(0.15)
        _focus_page(win)
        return hwnd
    if app == "netflix":
        # Netflix's own tab (its title shape), not a tab whose title says "Netflix"
        # (2026-11-21); the one showing, else the one making sound.
        found = _site_tab("netflix")
        if found is None:
            raise RuntimeError(whichbrowser.text("Netflix isn't open in Brave."))
        win, tab = found
        if tab is not None:
            try:
                tab.GetSelectionItemPattern().Select()
            except Exception:
                log.debug("couldn't select the Netflix tab", exc_info=True)
        hwnd = win.NativeWindowHandle
        bring_to_front(hwnd)
        time.sleep(0.15)
        _focus_page(win)
        return hwnd
    if app == "youtube":
        found = _youtube_window()
        if found is None:
            raise RuntimeError(whichbrowser.text("No YouTube video is open in Brave."))
        win, tab = found
        try:
            if not tab.GetSelectionItemPattern().IsSelected:
                tab.GetSelectionItemPattern().Select()
        except Exception:
            log.debug("couldn't select the tab", exc_info=True)
        hwnd = win.NativeWindowHandle
        bring_to_front(hwnd)
        time.sleep(0.15)
        _focus_page(win)
        return hwnd
    if app == "spotify":
        from .spotify import _open_window
        win = _open_window()                  # starts Spotify if it isn't running
        wins = [win] if win is not None else []
    else:
        wins = [w for exe in app_exes(app) for w in app_windows(exe)]
    if not wins:
        raise RuntimeError({"spotify": "Spotify didn't open.", "brave": whichbrowser.text("Brave isn't open."),
                            "video player": "No video player is open.",
                            "apple tv": "Apple TV isn't open."}.get(
                                app, f"{app_name(app)} isn't open."))
    hwnd = wins[0].NativeWindowHandle
    if user32.GetForegroundWindow() != hwnd:
        bring_to_front(hwnd)
        time.sleep(0.15)
    return hwnd


# What each app does with its keys: action -> (keys, seconds per press for seeking).
# Full screen is a toggle in every app, so Jarvis checks the window first (_is_full).
# No play / pause here: the media action does that (2026-11-17 bench: with play_pause in
# this list, "play the Sidemen video" turned into a pause key).
ACTIONS: dict[str, dict[str, tuple[str, float | None]]] = {
    "youtube": {
        "full_screen": ("f", None), "exit_full_screen": ("esc", None),
        "forward": ("l", 10), "back": ("j", 10),
        "faster": ("shift+.", None), "slower": ("shift+,", None),
        "next": ("shift+n", None), "previous": ("shift+p", None), "restart": ("0", None),
        "captions": ("c", None), "subtitles": ("c", None), "theatre": ("t", None),
        "mute": ("m", None), "volume_up": ("up", None), "volume_down": ("down", None),
    },
    "netflix": {               # Netflix in Brave
        "full_screen": ("f", None), "exit_full_screen": ("esc", None),
        "forward": ("right", 10), "back": ("left", 10), "mute": ("m", None),
        "volume_up": ("up", None), "volume_down": ("down", None),
    },
    # Prime Video and JioHotstar in Brave (2026-11-20, owner item 5). Prime Video: space
    # and f are on Amazon's own help page ("Keyboard Shortcuts on Prime Video"); the
    # arrows (10 s / volume) and m are from third-party lists, not tried here. JioHotstar
    # has no published list: the usual web-player keys (its Disney+ Hotstar player
    # used them), not tried here. Play / pause goes through Windows' media session.
    "prime": {
        "full_screen": ("f", None), "exit_full_screen": ("esc", None),
        "forward": ("right", 10), "back": ("left", 10), "mute": ("m", None),
        "volume_up": ("up", None), "volume_down": ("down", None),
    },
    "hotstar": {
        "full_screen": ("f", None), "exit_full_screen": ("esc", None),
        "forward": ("right", 10), "back": ("left", 10), "mute": ("m", None),
        "volume_up": ("up", None), "volume_down": ("down", None),
    },
    "brave": {
        "full_screen": ("f11", None), "exit_full_screen": ("f11", None),
        "next_tab": ("ctrl+tab", None), "previous_tab": ("ctrl+shift+tab", None),
        # 2026-11-18: "switch to the second tab" became next_tab; Brave's own ctrl+1..8
        # jump to that tab, ctrl+9 to the last one.
        **{f"tab_{n}": (f"ctrl+{n}", None) for n in range(1, 9)},
        "last_tab": ("ctrl+9", None),
        "page_back": ("alt+left", None), "page_forward": ("alt+right", None),
        "reload": ("f5", None), "zoom_in": ("ctrl+plus", None),
        "zoom_out": ("ctrl+minus", None), "zoom_reset": ("ctrl+0", None),
        "scroll_down": ("pagedown", None), "scroll_up": ("pageup", None),
        "reopen_closed_tab": ("ctrl+shift+t", None),
    },
    "spotify": {
        "next": ("ctrl+right", None), "previous": ("ctrl+left", None),
        "shuffle": ("ctrl+s", None), "repeat": ("ctrl+r", None),
        "forward": ("shift+right", 5), "back": ("shift+left", 5),
        "volume_up": ("ctrl+up", None), "volume_down": ("ctrl+down", None),
        "like": ("alt+shift+b", None),
    },
    "video player": {          # VLC's keys (VLC is the owner's player for .mp4 / .mkv)
        "full_screen": ("f", None), "exit_full_screen": ("esc", None),
        "forward": ("alt+right", 10), "back": ("alt+left", 10),
        "faster": ("]", None), "slower": ("[", None), "next": ("n", None),
        "previous": ("p", None), "subtitles": ("v", None), "captions": ("v", None),
        "audio_track": ("b", None), "mute": ("m", None),
        "volume_up": ("ctrl+up", None), "volume_down": ("ctrl+down", None),
    },
    # The Apple TV app (jarvis.appletv, design note). Apple's own list for it on
    # Windows: Space plays / pauses (jarvis.appletv presses it, only with a safe focus),
    # Ctrl+Up / Ctrl+Down change the volume. No full-screen key there: app_control hands
    # full screen to jarvis.appletv (the player's own button, checked; F11 last, users say
    # it does nothing). The arrows are the usual player keys, not on Apple's list, not
    # tried here.
    "apple tv": {
        "full_screen": ("f11", None), "exit_full_screen": ("esc", None),
        "forward": ("right", 10), "back": ("left", 10),
        "volume_up": ("ctrl+up", None), "volume_down": ("ctrl+down", None),
    },
}
# Netflix things with no dependable key (2026-11-18 probe: "Netflix has no subtitles",
# "next episode" opened the drives' Modern Family, "skip the intro" became a 90 s seek):
# the eyes click Netflix's own button, only on its player page (browser.netflix_control).
NETFLIX_EYES = {"next_episode", "next", "subtitles", "captions", "skip_intro", "speed"}
# Actions that aren't one key: speed to a value, skip intro, the next episode.
SPECIAL = {"speed", "skip_intro", "next_episode"}
ACTION_NAMES = sorted({a for table in ACTIONS.values() for a in table} | {"other"} | SPECIAL)
APP_NAMES = {"youtube": "YouTube", "spotify": "Spotify", "video player": "Video player",
             "brave": "Brave", "netflix": "Netflix", "prime": "Prime Video",
             "hotstar": "JioHotstar", "apple tv": "Apple TV"}
# Pages in Brave that are video players with their own keys (title word -> app). Read
# through site_of_title (YouTube first).
SITES = {" - YouTube": "youtube", "Netflix": "netflix", "Prime Video": "prime",
         "Hotstar": "hotstar"}


def netflix_can(action: str) -> bool:
    return action in ACTIONS["netflix"] or action in NETFLIX_EYES


def special(app: str, action: str, keys: str | None = None) -> bool:
    """Does this action run its own way (the eyes, several presses) instead of one
    shortcut from ACTIONS?"""
    if app == "netflix" and action in NETFLIX_EYES and action not in ACTIONS["netflix"]:
        return True
    if action in SPECIAL:
        return True
    return app == "youtube" and action in ("other", "faster", "slower") and \
        speed_value(keys, strict=True) is not None


_SPEED_WORDS = {"normal": 1.0, "regular": 1.0, "default": 1.0, "usual": 1.0,
                "double": 2.0, "twice": 2.0, "half": 0.5, "one and a half": 1.5,
                "one point five": 1.5, "one point two five": 1.25, "two": 2.0,
                "one": 1.0}


def speed_value(text: str | None, strict: bool = False) -> float | None:
    """The playback speed asked for: "1.5x", "speed 1.5", "2x speed", "normal", "double".
    None if the words name no speed. strict: the words must say it's a speed (keys of
    action other: "ctrl+1" is a shortcut, "speed 1.5x" a speed)."""
    t = (text or "").lower().replace(",", ".")
    if strict and not re.search(r"speed|rate|times|\d\s*x\b|\bnormal\b|\bdouble\b|"
                                r"\bhalf\b", t):
        return None
    m = re.search(r"(\d+(?:\.\d+)?|\.\d+)\s*(?:x\b|times\b)?", t)
    if m:
        v = float(m.group(1))
        return v if 0 < v <= 16 else None
    for words, v in sorted(_SPEED_WORDS.items(), key=lambda kv: -len(kv[0])):
        if re.search(rf"\b{words}\b", t):
            return v
    return None


YOUTUBE_SPEEDS = [0.25 * i for i in range(1, 9)]          # 0.25x ... 2x with its keys


def youtube_speed(value: float) -> str | None:
    """Set the YouTube video's speed: "slower" until it can't go lower (0.25x, whatever
    the speed was), then "faster" up to the value. YouTube's keys go in steps of 0.25 up
    to 2x; a value between is rounded, and the box says so."""
    target = min(YOUTUBE_SPEEDS, key=lambda s: (abs(s - value), s))
    hwnd = target_window("youtube")
    if user32.GetForegroundWindow() != hwnd:
        raise RuntimeError("Couldn't bring the app to the front.")
    # Only on the YouTube page (_press then keeps every press on that same tab).
    _check_site(hwnd, "youtube")
    _press(hwnd, ["shift"], ",", len(YOUTUBE_SPEEDS))
    up = YOUTUBE_SPEEDS.index(target)
    if up:
        _check_site(hwnd, "youtube")
        _press(hwnd, ["shift"], ".", up)
    log.info("control: YouTube speed %.2fx (asked %.2fx)", target, value)
    if abs(target - value) > 1e-6:
        why = ("the fastest" if value > YOUTUBE_SPEEDS[-1] else
               "the slowest" if value < YOUTUBE_SPEEDS[0] else "the nearest speed")
        return f"Set YouTube to {target:g}x, {why} its keys reach."
    return None


def netflix_in_front() -> bool:
    """Is the window in front Brave showing Netflix?"""
    fg = user32.GetForegroundWindow()
    return _exe(fg) == whichbrowser.exe() and site_of_title(_title(fg)) == "netflix"


# The video in Brave and Brave itself are easy to mix up (the 9B asked Brave for
# "theatre mode"): an action only the other one has goes there.
SIBLING = {"brave": "youtube", "youtube": "brave"}


def pick_app(app: str, action: str, front_title: str | None = None) -> str:
    """The app that really does this action. Full screen in a browser showing a YouTube
    video means the video's full screen, not the browser's; Netflix in front takes what
    Netflix can do (subtitles, next episode...)."""
    if app in ("brave", "youtube", "netflix"):
        # The page in front decides: Netflix in front = Netflix's own keys, and full
        # screen in a browser showing a video means the video's full screen.
        if front_title is None:
            fg = user32.GetForegroundWindow()
            front_title = _title(fg) if _exe(fg) == whichbrowser.exe() else ""
        site = site_of_title(front_title)
        if site == "netflix" and netflix_can(action):
            return "netflix"
        if site in ("prime", "hotstar") and action in ACTIONS[site]:
            return site                      # Prime Video / JioHotstar in front: theirs
        if site == "youtube" and app == "brave" and action == "full_screen":
            return "youtube"
    if app == "video player" and action in ACTIONS["apple tv"] and front_title is None:
        # The Apple TV app in front is the player meant (the model can't name it: its
        # app list stays the same; design note).
        try:
            if _exe(user32.GetForegroundWindow()) == "appletv.exe":
                return "apple tv"
        except Exception:
            pass
    if action not in ACTIONS.get(app, {}) and action in ACTIONS.get(SIBLING.get(app, ""), {}):
        return SIBLING[app]
    if app == "brave" and action in SPECIAL:
        return "youtube"                     # a browser has no speed or intro: the video
    return app


def describe(app: str, action: str, seconds: int | None = None,
             keys: str | None = None) -> str:
    """What the box says the control does ("full screen", "speed 1.5x"), for the app
    pick_app chose; BadKeys (a message for the owner) when it can't be done."""
    name = app_name(app)
    if special(app, action, keys):
        if app == "netflix" and action != "speed":
            return {"next": "next episode", "captions": "subtitles"}.get(
                action, action.replace("_", " "))
        if action == "skip_intro":
            raise BadKeys(f"{name} has no Skip Intro button. Say \"skip 90 seconds\" to "
                          "jump ahead.")
        if action == "next_episode":
            if "next" in ACTIONS.get(app, {}):
                return "next"
            raise BadKeys(f"{name} has no next episode.")
        if app not in ("youtube", "netflix"):
            raise BadKeys(f"I can set an exact speed on YouTube and Netflix. For {name}, "
                          "say faster or slower.")
        v = speed_value(keys, strict=action != "speed")
        if v is None:
            raise BadKeys("What speed? Say it like 1.5x.")
        return f"speed {v:g}x"
    mods, key, presses = resolve(app, action, seconds, keys)
    what = action.replace("_", " ") if action != "other" else "+".join(
        [m.capitalize() for m in mods] + [key.upper() if len(key) == 1 else key])
    if seconds and action in ("forward", "back"):
        # What the presses really do (2026-12-25: "skip 10 minutes" said 600 s, went 300).
        step = ACTIONS[app][action][1] or int(seconds)
        what += f" {presses * step} s"
        if int(seconds) > presses * step and presses == MAX_SEEK_PRESSES:
            what += ", the most at once"
    return what


def resolve(app: str, action: str, seconds: int | None = None,
            keys: str | None = None) -> tuple[list[str], str, int]:
    """(modifiers, key, presses) for an action, or BadKeys with a message for the owner."""
    if action == "other":
        if not keys:
            raise BadKeys("Which shortcut?")
        mods, key = validate_keys(app, keys)
        return mods, key, 1
    table = ACTIONS.get(app, {})
    if action not in table:
        what = action.replace("_", " ")
        raise BadKeys(f"{app_name(app)} has no {what}.")
    combo, step = table[action]
    mods, key = validate_keys(app, combo)
    presses = 1
    if step and seconds:
        presses = max(1, min(MAX_SEEK_PRESSES, round(int(seconds) / step)))
    return mods, key, presses


PLAYING = 0.002        # a player louder than this over ~1 s is playing


def player_playing(seconds: float = 1.0, exes=PLAYERS) -> bool:
    """Is a video player (VLC...) making sound? VLC 3 isn't in Windows' media list, so
    Jarvis listens to it instead (2026-11-17: "pause VLC" got "it isn't playing")."""
    from .pcaudio import process_peak
    try:
        return process_peak(exes, seconds) > PLAYING
    except Exception:
        log.debug("couldn't read the players' sound", exc_info=True)
        return False


def player_play_pause(action: str) -> str | None:
    """Play or pause the video player with its own key (space), only if it's in the
    other state, then check it changed. Returns a message if it didn't work."""
    if not [w for exe in PLAYERS for w in app_windows(exe)]:
        return "No video player is open."
    playing = player_playing()
    if action == "pause" and not playing:
        return "The video player isn't playing."
    if action == "play" and playing:
        return "The video player is already playing."
    hwnd = target_window("video player")
    _press(hwnd, [], "space", 1)
    log.info("control: %s in the video player (space)", action)
    time.sleep(0.4)
    if player_playing(1.0) != (action == "pause"):
        return None
    # The key didn't do it: the eyes click the player's own button (design note
    # 21:05: the eyes for anything the normal way doesn't manage).
    from . import eyes
    job = (f"This is a video player (VLC). {action.capitalize()} the video: click the "
           "play / pause button in its control bar at the bottom (move the mouse over the "
           "video first if the bar is hidden). Click nothing else.")
    worked, res = eyes.fallback(job, hwnd, what="the video player",
                                check=lambda: player_playing(1.5) == (action == "play"))
    if worked:
        return None
    return f"The video player didn't {action}" + (", even after I clicked." if res else ".")


# Each player's own full-screen keys, in the order tried (design note: full
# screen "for VLC player or any other player"). Every one toggles, so a key is pressed
# only while the window isn't full screen, and the next one only if the last didn't do
# it. Fixed here, never from the model (Enter is refused everywhere else). Looked up
# 2026-11-20 in the players' key lists (VideoLAN wiki and hotkey lists, mpv's default
# input.conf, Microsoft's Movies & TV keyboard page, MPC-HC / MPC-BE / PotPlayer / WMP
# shortcut lists); not tried on this PC:
#   VLC: f. Its F11 is the "fullscreen interface" (menus and all), not the video's.
#   mpv: f ("cycle fullscreen"). Enter there skips to the NEXT file: never pressed.
#   MPC-HC, MPC-BE: Alt+Enter.
#   PotPlayer: Enter; Alt+Enter is its full screen keeping the aspect ratio.
#   Windows Media Player (legacy, wmplayer.exe): Alt+Enter.
#   Media Player (Windows 11's new one): F11; some guides say Alt+Enter.
#   Films & TV (video.ui.exe): Alt+Enter (Microsoft's own list); F11 does nothing there.
PLAYER_FULL_KEYS = {
    "vlc.exe": ("f",), "mpv.exe": ("f",),
    "mpc-hc64.exe": ("alt+enter",), "mpc-hc.exe": ("alt+enter",),
    "mpc-be64.exe": ("alt+enter",),
    "potplayermini64.exe": ("enter", "alt+enter"), "potplayer.exe": ("enter", "alt+enter"),
    "wmplayer.exe": ("alt+enter",),
    "microsoft.media.player.exe": ("f11", "alt+enter"),
    "video.ui.exe": ("alt+enter",),
}
FRONT_AFTER_S = 3.0     # no title with the file's name by then: a player in front counts
FULL_CHECK_S = 1.5      # how long one key gets to make the window full screen
_full_key: dict = {}    # player -> the key that worked last: tried first (a key that does nothing costs FULL_CHECK_S)


def _player_exe(hwnd: int) -> str:
    """The player (one of PLAYERS) a window belongs to, "" if none. Store apps (Media
    Player, Films & TV) sit in a frame owned by another process (ApplicationFrameHost
    .exe; on this PC explorer.exe owns some frames too): the app inside it counts."""
    exe = _exe(hwnd)
    if exe not in PLAYERS:
        inner = user32.FindWindowExW(hwnd, None, "Windows.UI.Core.CoreWindow", None)
        exe = _exe(inner) if inner else ""
    return exe if exe in PLAYERS else ""


def _find_player(want: str, front: bool) -> tuple[str, int] | None:
    """(exe, hwnd) of the player showing the file: a player window whose title has its
    name; with `front`, else the player window in front (Media Player and Films & TV
    don't put the file's name in their title)."""
    for exe in PLAYERS:
        for w in app_windows(exe):
            title = re.sub(r"[^\w]+", " ", (w.Name or "").lower())
            if want and want in title:
                return exe, w.NativeWindowHandle
    if front:
        hwnd = user32.GetForegroundWindow()
        exe = _player_exe(hwnd) if hwnd else ""
        if exe:
            return exe, hwnd
    return None


def _full_within(hwnd: int, wait_s: float, sleep) -> bool:
    """Is the window full screen within wait_s? Checked every 0.25 s."""
    steps = max(1, round(wait_s / 0.25))
    for i in range(steps + 1):
        if _is_full(hwnd):
            return True
        if i < steps:
            sleep(0.25)
    return False


def _player_full_screen(exe: str, hwnd: int, sleep) -> bool:
    """That player's window in front, then its full-screen keys one at a time, each
    checked, until it is full screen. Nothing pressed while it is (a toggle)."""
    sleep(0.6)                                     # let it start drawing the video
    if user32.GetForegroundWindow() != hwnd:
        bring_to_front(hwnd)
        sleep(0.2)
        if user32.GetForegroundWindow() != hwnd:
            log.info("control: couldn't bring %s to the front; no full-screen key", exe)
            return _is_full(hwnd)
    combos = sorted(PLAYER_FULL_KEYS.get(exe, ("f",)), key=lambda c: c != _full_key.get(exe))
    for i, combo in enumerate(combos):
        if i:
            sleep(0.3)                             # a late toggle shows before the next key
        if _is_full(hwnd):
            log.info("control: %s is full screen", exe)
            return True
        mods, key = parse_keys(combo)
        _press(hwnd, mods, key, 1)
        if _full_within(hwnd, FULL_CHECK_S, sleep):
            _full_key[exe] = combo
            log.info("control: %s full screen (%s)", exe, combo)
            return True
        log.info("control: %s didn't go full screen with %s", exe, combo)
    return False


def full_screen_when_open(name: str, wait_s: float = 10.0, sleep=None, clock=None) -> bool:
    """After opening a video file: wait (up to wait_s) for the player to show it, then
    full screen with that player's own keys (PLAYER_FULL_KEYS), each checked, the next
    one only if the last didn't do it, nothing while it's full screen already (a
    toggle). The player is the one whose title has the file's name; after
    FRONT_AFTER_S, a player window in front counts too. True when the window ended full
    screen. Never raises. sleep / clock: for tests."""
    sleep = sleep or time.sleep
    clock = clock or time.monotonic
    want = re.sub(r"[^\w]+", " ", name.lower()).strip()[:30]
    start = clock()
    while True:
        found = _find_player(want, front=clock() - start >= min(FRONT_AFTER_S, wait_s))
        if found is not None:
            break
        if clock() - start >= wait_s:
            log.info("control: no player showed %r; not full screen", name)
            return False
        sleep(0.3)
    exe, hwnd = found
    try:
        return _player_full_screen(exe, hwnd, sleep)
    except Exception as e:                         # it left the front, closed...
        log.info("control: %s full screen stopped: %s", exe, e,
                 exc_info=not isinstance(e, RuntimeError))
        return False


def _is_full(hwnd: int) -> bool:
    """Does the window cover its whole screen (full screen, not just maximized)?"""
    from ctypes import wintypes

    class MONITORINFO(ctypes.Structure):
        _fields_ = [("cbSize", wintypes.DWORD), ("rcMonitor", wintypes.RECT),
                    ("rcWork", wintypes.RECT), ("dwFlags", wintypes.DWORD)]
    r = wintypes.RECT()
    if not user32.GetWindowRect(hwnd, ctypes.byref(r)):
        return False
    mi = MONITORINFO()
    mi.cbSize = ctypes.sizeof(MONITORINFO)
    mon = user32.MonitorFromWindow(hwnd, 2)
    if not user32.GetMonitorInfoW(mon, ctypes.byref(mi)):
        return False
    m = mi.rcMonitor
    if user32.IsZoomed(hwnd) and r.left < m.left and r.right > m.right:
        return False          # maximised where no taskbar shows: its hidden borders stick out
    return r.left <= m.left and r.top <= m.top and r.right >= m.right and r.bottom >= m.bottom


def _settled(hwnd: int) -> None:
    """Wait (0.6 s at most) until its place and size stay the same for 50 ms."""
    seen: list = []

    def same() -> bool:
        r = wintypes.RECT()
        user32.GetWindowRect(hwnd, ctypes.byref(r))
        seen.append((r.left, r.top, r.right, r.bottom, bool(user32.IsZoomed(hwnd))))
        return len(seen) > 1 and seen[-1] == seen[-2]
    _so(same, 0.6)


def app_control(app: str, action: str, seconds: int | None = None,
                keys: str | None = None) -> str | None:
    """Do it. Returns a note for the box when nothing needed doing."""
    app = pick_app(app, action)
    if app == "apple tv" and action in ("full_screen", "exit_full_screen"):
        # The Apple TV app has no full-screen key: its player's own button, checked
        # (jarvis.appletv), its key from ACTIONS only as a later try.
        from . import appletv
        resolve(app, action, seconds, keys)            # BadKeys if it can't be done
        return appletv.full_screen() if action == "full_screen" else \
            appletv.exit_full_screen()
    if special(app, action, keys):
        describe(app, action, seconds, keys)           # BadKeys if it can't be done
        if app == "netflix":
            from .browser import netflix_control
            return netflix_control(action, keys or "")
        if action == "next_episode":
            action = "next"
        else:                                          # a speed (describe checked it)
            return youtube_speed(speed_value(keys, strict=action != "speed"))
    mods, key, presses = resolve(app, action, seconds, keys)
    hwnd = target_window(app)
    if user32.GetForegroundWindow() != hwnd:
        raise RuntimeError("Couldn't bring the app to the front.")
    site = app if app in SITE_WORDS else None     # its keys only on its own page
    if action in ("full_screen", "exit_full_screen") and app in (
            "youtube", "brave", "netflix", "prime", "hotstar", "video player"):
        # Full screen toggles everywhere: nothing pressed when it's already that way
        # (2026-11-20: the video player was keyed blind before).
        full = _is_full(hwnd)
        if (action == "full_screen") == full:
            return "It's already full screen." if full else "It isn't full screen."
        if app == "video player" and action == "full_screen":
            exe = _player_exe(hwnd)
            if exe and exe != "vlc.exe":
                # That player's own keys (PLAYER_FULL_KEYS), each checked.
                ok = _player_full_screen(exe, hwnd, time.sleep)
                return None if ok else "The video player didn't go full screen."
        if action == "exit_full_screen":
            # A YouTube video leaves full screen with Esc, Brave's own (F11) mode only
            # with F11: try Esc, and F11 if the window is still full screen. A video
            # player only gets Esc (VLC's F11 is its "full screen interface").
            _press(hwnd, [], "esc", 1, site=site)
            if not _so(lambda: not _is_full(hwnd), 0.6) and app != "video player":
                _press(hwnd, [], "f11", 1, site=site)
            log.info("control: left full screen in %s", app)
            return None
    _press(hwnd, mods, key, presses, site=site)
    log.info("control: %s in %s (%s x%d)", action, app, "+".join(mods + [key]), presses)
    return None


# ---- windows -------------------------------------------------------------------

def find_window(app: str, tabs: bool = True) -> int | None:
    """The top window of an app by name ("brave", "spotify", "whatsapp", "vlc"), or the
    window in front when app is empty. tabs False: the program's own windows only; no browser
    window counts by its title, and no tab is shown."""
    # "the Cloudflare app", "settings window": the name without those words (2026-12-25).
    bare = re.sub(r"^(?:the|my) | (?:app|application|program|window)$", "", (app or "").strip().lower())
    if bare in ("other", "active", "that", "second", "last", "next"):      # "the other window" names none
        bare = ""
    want = re.sub(r"[^a-z0-9]", "", bare if len(bare) > 2 else (app or "").lower())
    if not want or want in ("it", "this", "window", "app", "current", "front", "thiswindow"):
        hwnd = user32.GetForegroundWindow()
        buf = ctypes.create_unicode_buffer(64)
        user32.GetClassNameW(hwnd, buf, 64)
        # The desktop and taskbar aren't windows the owner means.
        return None if not hwnd or buf.value in SHELL_CLASSES else hwnd
    if want in ("youtube", "browser") or whichbrowser.is_it(app):
        want = re.sub(r"[^a-z0-9]", "", whichbrowser.name().lower())
    if want in ("videoplayer", "player", "video"):
        for exe in PLAYERS:
            wins = app_windows(exe)
            if wins:
                return wins[0].NativeWindowHandle
        return None
    folder = re.fullmatch(r"(?:the |my )?(.+?) folder", (app or "").strip(), re.I)
    if folder:                             # "the Downloads folder": a folder window only
        from . import wincontrol as wc
        return next((w[0] for w in wc._folders(wc.WORLD) if wc._squash(
            wc._folder_title(w[3])) == wc._squash(folder.group(1))), None)
    # Windows' own window list, not UI Automation's desktop: a window that isn't
    # responding (a game loading, 2026-11-21 20:29) held every look up for 4-11 s.
    from . import winfocus
    from .history import BROWSER_EXES
    wins = []
    cls = ctypes.create_unicode_buffer(64)
    for hwnd, _, name in winfocus.top_windows():
        try:
            user32.GetClassNameW(hwnd, cls, 64)
            if cls.value in SHELL_CLASSES:        # the desktop and taskbar aren't apps
                continue
            exe = _exe(hwnd)
            title = name if tabs or exe.lower() not in BROWSER_EXES else ""
            wins.append((hwnd, re.sub(r"[^a-z0-9]", "", friendly(exe).lower()),
                re.sub(r"[^a-z0-9]", "", title.lower())))
        except Exception:
            continue
    # The app's own name first ("spotify" is Spotify, not a Brave tab called Spotify),
    # then window titles.
    for hwnd, name, _ in wins:
        if want in name or (len(name) >= 4 and name in want):
            return hwnd
    for hwnd, _, title in wins:
        if len(want) >= 4 and want in title:
            return hwnd
    hwnd = _tab_window(app) if tabs else None
    if hwnd is None and len(want) >= 5:
        # Heard a little off ("record box" for rekordbox), as "open record box" already allows
        # (2026-12-25): the program's own name only, never a title.
        import difflib
        close = difflib.get_close_matches(want, [name for _, name, _ in wins], n=1, cutoff=0.85)      # 0.8 took Steam for Teams
        hwnd = next((h for h, name, _ in wins if name in close), None)
    return hwnd


def _tab_window(app: str) -> int | None:
    """A web app (WhatsApp, Gmail...) open in a Brave tab that isn't the one showing:
    Brave's window title only has the showing tab's, so "move WhatsApp to my second
    monitor" found nothing (2026-11-18 probe). Show that tab, then it's that window."""
    from . import sites
    from .browser import find_tab, tab_named
    from .tools import web_app
    site = web_app(app)
    hit = None
    if site is not None:
        # The site's own tab (its title shape), not one whose title mentions it.
        key = sites.of_url(site[1])
        found = find_tab(site[2], site=key) if key else find_tab(site[2])
        hit = {"win": found[0], "tab": found[1]} if found else None
    elif len(re.sub(r"[^a-z0-9]", "", app.lower())) >= 4:
        hit = tab_named(app)
    if hit is None:
        return None
    try:
        hit["tab"].GetSelectionItemPattern().Select()
        time.sleep(0.2)                                   # let the tab paint
    except Exception:
        log.info("control: couldn't show the %s tab", app, exc_info=True)
        return None
    log.info("control: showed the %s tab for a window action", app)
    return hit["win"].NativeWindowHandle


class _MonitorInfoEx(ctypes.Structure):
    _fields_ = [("cbSize", ctypes.c_ulong), ("rcMonitor", ctypes.c_long * 4),
                ("rcWork", ctypes.c_long * 4), ("dwFlags", ctypes.c_ulong),
                ("szDevice", ctypes.c_wchar * 32)]


# The owner's screen numbers, by refresh rate (2026-11-17: "the 240 Hz monitor being the
# second monitor, the 144 Hz monitor being the first monitor, and the projector being the
# third"): screen 1 = 144 Hz, 2 = 240 Hz, 3 = 60 Hz (the projector). `[screens] by_refresh`
# in config.toml; screens not listed follow, left to right.
SCREEN_ORDER = [144, 240, 60]
SCREEN_NAMES = {60: "projector"}


class _DevMode(ctypes.Structure):
    _fields_ = [("dmDeviceName", ctypes.c_wchar * 32), ("dmSpecVersion", ctypes.c_ushort),
                ("dmDriverVersion", ctypes.c_ushort), ("dmSize", ctypes.c_ushort),
                ("dmDriverExtra", ctypes.c_ushort), ("dmFields", ctypes.c_ulong),
                ("dmPositionX", ctypes.c_long), ("dmPositionY", ctypes.c_long),
                ("dmDisplayOrientation", ctypes.c_ulong),
                ("dmDisplayFixedOutput", ctypes.c_ulong), ("dmColor", ctypes.c_short),
                ("dmDuplex", ctypes.c_short), ("dmYResolution", ctypes.c_short),
                ("dmTTOption", ctypes.c_short), ("dmCollate", ctypes.c_short),
                ("dmFormName", ctypes.c_wchar * 32), ("dmLogPixels", ctypes.c_ushort),
                ("dmBitsPerPel", ctypes.c_ulong), ("dmPelsWidth", ctypes.c_ulong),
                ("dmPelsHeight", ctypes.c_ulong), ("dmDisplayFlags", ctypes.c_ulong),
                ("dmDisplayFrequency", ctypes.c_ulong)]


def _refresh(device: str) -> int:
    dm = _DevMode()
    dm.dmSize = ctypes.sizeof(_DevMode)
    try:
        if user32.EnumDisplaySettingsW(device, -1, ctypes.byref(dm)):
            return int(dm.dmDisplayFrequency)
    except Exception:
        pass
    return 0


def monitors() -> list[dict]:
    """The screens, with the owner's numbers (SCREEN_ORDER: by refresh rate; others left
    to right after them): number, rect and work area (physical pixels), primary, hz,
    name ("right, 144 Hz")."""
    found = []
    proc = ctypes.WINFUNCTYPE(ctypes.c_int, ctypes.c_void_p, ctypes.c_void_p,
                              ctypes.c_void_p, ctypes.c_void_p)

    def cb(hmon, hdc, rect, data):
        mi = _MonitorInfoEx()
        mi.cbSize = ctypes.sizeof(mi)
        if user32.GetMonitorInfoW(ctypes.c_void_p(hmon), ctypes.byref(mi)):
            found.append({"handle": hmon, "rect": tuple(mi.rcMonitor), "work": tuple(mi.rcWork),
                          "primary": bool(mi.dwFlags & 1), "device": mi.szDevice})
        return 1
    user32.EnumDisplayMonitors(None, None, proc(cb), 0)
    found.sort(key=lambda m: (m["rect"][0], m["rect"][1]))
    n = len(found)
    for i, m in enumerate(found):
        m["hz"] = _refresh(m["device"])
        place = ("left" if i == 0 else "right" if i == n - 1 else "middle") if n > 1 else ""
        what = SCREEN_NAMES.get(m["hz"]) or (f"{m['hz']} Hz" if m["hz"] else "")
        m["name"] = ", ".join(x for x in (place, what, "main" if m["primary"] else "") if x)
    order = [int(h) for h in SCREEN_ORDER]
    used: set = set()

    def rank(m) -> tuple:
        # The first screen with each listed refresh rate takes that place in the order.
        hz = 60 if m["hz"] == 59 and 59 not in order else m["hz"]     # 59.94 Hz: Windows says 59
        if hz in order and hz not in used:
            used.add(hz)
            return (0, order.index(hz))
        return (1, m["rect"][0], m["rect"][1])
    ranked = sorted(found, key=lambda m: (m["rect"][0], m["rect"][1]))
    keys = {id(m): rank(m) for m in ranked}
    found.sort(key=lambda m: keys[id(m)])
    # 2026-12-25: a listed screen keeps its number while another one is off (with screen 1
    # off, the projector became "screen 2"). The others take the numbers left over.
    listed = {keys[id(m)][1] + 1 for m in found if keys[id(m)][0] == 0}
    spare = (n for n in range(1, len(order) + len(found) + 1) if n not in listed)
    for m in found:
        k = keys[id(m)]
        m["number"] = k[1] + 1 if k[0] == 0 else next(spare)
    found.sort(key=lambda m: m["number"])
    return found


def no_screen(number: int, mons: list[dict]) -> str:
    """The line for a screen that isn't there."""
    if 1 <= number <= len(SCREEN_ORDER) and mons:
        name = SCREEN_NAMES.get(int(SCREEN_ORDER[number - 1]))
        return f"Screen {number}{f' (the {name})' if name else ''} isn't on. Windows only sees " \
               f"{' and '.join(str(m['number']) for m in mons)}."
    return f"You have {len(mons)} screens: say 1 to {len(mons)}."


def monitor_of(hwnd: int, mons: list[dict] | None = None) -> int | None:
    """The number of the screen a window is (mostly) on."""
    mons = mons or monitors()
    h = user32.MonitorFromWindow(hwnd, 2)
    for m in mons:
        if m["handle"] == h:
            return m["number"]
    return None


def screens_summary() -> str:
    """One line for the AI model: the screens and where the window in front is."""
    mons = monitors()
    if len(mons) < 2:
        return ""
    parts = [f"{m['number']} = {m['name']}" if m["name"] else str(m["number"]) for m in mons]
    front = monitor_of(user32.GetForegroundWindow(), mons)
    tail = f" The window in front is on screen {front}." if front else ""
    return "Screens (the user's numbers): " + "; ".join(parts) + "." + tail


def _show(hwnd: int, cmd: int, nowait: bool = False) -> bool:
    """ShowWindow: 9 restore, 3 maximize. nowait (jarvis.stage, 2026-12-25): posted, so a
    frozen program can't hold Jarvis, then watched for a second. False: it didn't happen."""
    if not nowait:
        user32.ShowWindow(hwnd, cmd)
        return True
    user32.ShowWindowAsync(hwnd, cmd)
    for _ in range(20):
        if bool(user32.IsZoomed(hwnd)) == (cmd == 3):
            return True
        time.sleep(0.05)
    return False


def _so(ok, wait_s: float = 1.0) -> bool:
    """Did the step really happen? Looked at once, then for up to a second (2026-12-25: 86 of
    88 window commands said "done" and nobody had looked)."""
    for _ in range(round(wait_s / 0.05)):
        if ok():
            return True
        time.sleep(0.05)
    return False


def show(hwnd: int, cmd: int) -> bool:
    """ShowWindow: 3 maximize, 6 minimize, 9 restore. False: it isn't so afterwards (a program
    run as administrator doesn't listen to Jarvis)."""
    small = bool(user32.IsIconic(hwnd))
    timing.effect()
    user32.ShowWindow(hwnd, cmd)
    done = _so({3: lambda: user32.IsZoomed(hwnd) or _is_full(hwnd),
                6: lambda: user32.IsIconic(hwnd) or not user32.IsWindowVisible(hwnd),
                # From the taskbar it comes back as it was, so maximised is right too.
                9: lambda: not user32.IsIconic(hwnd) and
                (small or not user32.IsZoomed(hwnd))}[cmd])
    timing.saw(done)
    return done


def is_in_front(hwnd: int) -> bool:
    """That window is in front, or a window it owns is (its own dialog, 2026-12-25)."""
    fg = user32.GetForegroundWindow()
    return fg == hwnd or bool(fg) and int(user32.GetAncestor(fg, 3) or 0) == hwnd    # GA_ROOTOWNER


def as_admin(hwnd: int) -> bool:
    """That window's program runs as administrator (Task Manager always does): Windows lets no
    ordinary program move, close or press anything in it (2026-12-25: "didn't move", no reason)."""
    pid = wintypes.DWORD()
    user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
    if not pid.value:
        return False
    k32 = ctypes.WinDLL("kernel32", use_last_error=True)
    adv = ctypes.WinDLL("advapi32", use_last_error=True)
    k32.OpenProcess.restype = wintypes.HANDLE
    k32.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
    k32.CloseHandle.argtypes = [wintypes.HANDLE]
    adv.OpenProcessToken.argtypes = [wintypes.HANDLE, wintypes.DWORD, ctypes.POINTER(wintypes.HANDLE)]
    proc = k32.OpenProcess(0x1000, False, pid.value)      # PROCESS_QUERY_LIMITED_INFORMATION
    if not proc:
        return ctypes.get_last_error() == 5
    token = wintypes.HANDLE()
    try:
        ok = adv.OpenProcessToken(proc, 0x0008, ctypes.byref(token))      # TOKEN_QUERY
        refused = not ok and ctypes.get_last_error() == 5                 # refused: it is above Jarvis
        if ok:
            k32.CloseHandle(token)
        return refused
    finally:
        k32.CloseHandle(proc)


def admin_line(name: str) -> str:
    return f"{name} runs as administrator, so Windows doesn't let me move it. Win + Shift + arrow does."


def unmoved(action: str, name: str) -> str:
    """The line for a window that didn't do it."""
    return f"{name} didn't " + {"restore": "go back to its normal size",
                                "front": "come to the front"}.get(action, action) + "."


def move_to_monitor(hwnd: int, number: int, front: bool = True,
                    nowait: bool = False) -> str | None:
    """Move a window to screen `number` (1 = leftmost), keeping it maximized / full
    screen if it was. Returns a message if it can't. front False (jarvis.stage, several
    windows): it goes on top without taking the keyboard. nowait (jarvis.stage): never
    wait inside Windows for the program."""
    mons = monitors()
    dest = next((m for m in mons if m["number"] == number), None)
    if dest is None:
        return no_screen(number, mons)
    if not nowait and user32.IsIconic(hwnd):
        # Out of the taskbar first (2026-12-25): placing a minimised window doesn't change
        # where it comes back, so it came up on its old screen and the box said nothing.
        timing.effect()
        user32.ShowWindow(hwnd, 9)
    if monitor_of(hwnd, mons) == number:
        if front and not nowait:
            bring_to_front(hwnd)                          # there, but maybe behind others
            if user32.IsIconic(hwnd):
                timing.saw(False)
                return f"{friendly(_exe(hwnd))} didn't move: it is still minimised."
        return None
    full = _is_full(hwnd)
    exe = _exe(hwnd)
    app = "brave" if exe == whichbrowser.exe() else "video player" if exe in PLAYERS else ""
    if full and app:
        # Full screen doesn't move between screens: leave it, move, then go back in.
        try:
            app_control(app if app != "brave" else _brave_site(hwnd), "exit_full_screen")
            _so(lambda: not _is_full(hwnd), 1.0)          # F11 jumps back to its old place first
            _settled(hwnd)
        except Exception:
            full = False
    placement_max = bool(user32.IsZoomed(hwnd))
    later = 0x4000 if nowait else 0                       # SWP_ASYNCWINDOWPOS
    if placement_max:
        timing.effect()
        if not _show(hwnd, 9, nowait):                    # SW_RESTORE
            user32.ShowWindowAsync(hwnd, 3)               # that one is still queued
            return "That window isn't responding."
        _so(lambda: not user32.IsZoomed(hwnd), 0.5)
    r = wintypes.RECT()
    user32.GetWindowRect(hwnd, ctypes.byref(r))
    wl, wt, wr, wb = dest["work"]
    w = min(r.right - r.left, wr - wl)
    h = min(r.bottom - r.top, wb - wt)
    x, y = wl + (wr - wl - w) // 2, wt + (wb - wt - h) // 2
    timing.effect()
    # Twice: onto a screen of another scale the first one makes it resize itself. (A maximised
    # one gets that screen's size anyway.)
    for _ in range(2 if nowait or not placement_max else 1):
        user32.SetWindowPos(hwnd, None, x, y, w, h, 0x0004 | 0x0010 | later)   # NOZORDER | NOACTIVATE
    if placement_max:
        # Maximised before it is there, it would fill its old screen.
        _so(lambda: monitor_of(hwnd, mons) == number, 0.5)
        timing.effect()
        _show(hwnd, 3, nowait)                            # SW_MAXIMIZE
    if front:
        bring_to_front(hwnd)
    else:
        user32.SetWindowPos(hwnd, None, 0, 0, 0, 0, 0x0001 | 0x0002 | 0x0010 | later)  # HWND_TOP, no activate
    if full and app:
        _settled(hwnd)
        try:
            app_control(app if app != "brave" else _brave_site(hwnd), "full_screen")
        except Exception:
            log.debug("couldn't go back to full screen", exc_info=True)
    if not nowait:                                        # jarvis.stage looks itself
        there = _so(lambda: monitor_of(hwnd, mons) == number)
        timing.saw(there)
        if not there:
            at = monitor_of(hwnd, mons)
            log.info("control: %s didn't move to screen %d", exe, number)
            if as_admin(hwnd):
                return admin_line(friendly(exe))
            return f"{friendly(exe)} didn't move" + (f": it is still on screen {at}." if at else ".")
    log.info("control: moved %s to screen %d", exe, number)
    if full and app and not nowait and not _so(lambda: _is_full(hwnd), 2.0):
        timing.saw(False)
        return f"{friendly(exe)} is on screen {number}, but it didn't go back to full screen."
    return None


def _running_game(hwnd: int) -> bool:
    from . import stage
    row = stage.WORLD.row(hwnd)
    if stage._player(row.exe):
        return False                                      # a video about the game, not the game
    row.title = _title(hwnd)
    return stage.WORLD.game(row)


def move_asked(hwnd: int, number: int) -> str | None:
    """A move he asked for by voice: move_to_monitor, but never the game that is running, never
    waiting on a frozen program, and one that is there already is brought up and named
    (2026-12-25: four of the last nine moves did nothing and said "done", three of them about
    another window than he meant)."""
    from . import livestate, stage
    w = stage.WORLD
    name = livestate._app_name(w.row(hwnd).exe, _title(hwnd))
    if _running_game(hwnd):
        return f"I left {name} alone: it's the game that is running."
    for _ in range(6):                                    # one still loading gets 3 s
        t = time.monotonic()
        if not w.hung(hwnd):
            break
        time.sleep(max(0.0, 0.5 - (time.monotonic() - t)))
    else:
        return f"{name} didn't move: it isn't answering."
    if not user32.IsIconic(hwnd) and w.screen_of(hwnd, w.screens()) == number:
        # Not bring_up: its last try minimises and restores, which breaks a full-screen film.
        up = bring_to_front(hwnd) or _so(lambda: is_in_front(hwnd), 0.5)
        timing.saw(True)
        return f"{name} is already on screen {number}" + ("." if up else ", but it didn't come to the front.")
    return move_to_monitor(hwnd, number)


def move_front_to(number: int, settle_s: float = 0.8) -> str | None:
    """After opening or playing something: move the window that came up (the one in
    front) to screen `number`."""
    time.sleep(settle_s)
    hwnd = user32.GetForegroundWindow()
    cls = ctypes.create_unicode_buffer(64)
    user32.GetClassNameW(hwnd, cls, 64)
    if not hwnd or cls.value in SHELL_CLASSES:
        return "I couldn't tell which window to move."
    if _running_game(hwnd):                               # it kept the front (2026-12-25)
        return "I couldn't move it: the game that is running is in front."
    return move_to_monitor(hwnd, number)


def _brave_site(hwnd: int) -> str:
    return site_of_title(_title(hwnd)) or "brave"


def front_and_small(hwnd: int) -> tuple[int, bool]:
    """(the window in front, is `hwnd` minimised), for jarvis.early's way back."""
    return int(user32.GetForegroundWindow() or 0), bool(user32.IsIconic(hwnd))


def put_back(hwnd: int, small: bool, front: int) -> None:
    """Undo a minimise / bring to front: the window as it was, and what was in front."""
    timing.effect()
    if small and not user32.IsIconic(hwnd):
        user32.ShowWindow(hwnd, 7)               # SW_SHOWMINNOACTIVE
    elif not small and user32.IsIconic(hwnd):
        user32.ShowWindow(hwnd, 9)               # SW_RESTORE
    if front and user32.IsWindow(front):
        bring_to_front(front)


def window(action: str, app: str = "", monitor: int | None = None, tabs: bool = True) -> str | None:
    if action == "identify":
        return None                                       # the app shows the numbers
    from . import stage                                   # keeps a move's place for "undo"
    stage.forget()
    hwnd = find_window(app) if tabs else find_window(app, tabs=False)
    if hwnd is None:
        raise RuntimeError(f"I couldn't find {app or 'that window'}.")
    if action == "move":
        if not monitor:
            raise RuntimeError("Which screen? Say a number, like screen 2.")
        n = int(monitor)
        return stage.one("window", hwnd, n, lambda: move_asked(hwnd, n))
    if action == "front":
        done = bool(bring_to_front(hwnd)) or _so(lambda: is_in_front(hwnd))
        timing.saw(done)
    else:
        done = show(hwnd, {"maximize": 3, "minimize": 6, "restore": 9}[action])
        if action != "minimize":
            bring_to_front(hwnd)
    if not done:
        log.info("control: window %s didn't work on %s", action, _exe(hwnd))
        return unmoved(action, friendly(_exe(hwnd)))
    log.info("control: window %s %s", action, _exe(hwnd))
