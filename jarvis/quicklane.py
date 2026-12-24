"""Common command shapes decided with no model (design note: "can you find more ways
to make it even faster again? Maybe hardcoding some more commands ... Without losing any
quality").

From his command log (21-24 Nov), what Claude still decided (~1.9 s each) that has a
clear shape and one right answer:

- "Full screen Brave" / "Exit full screen Brave" / "Full screen my Brave browser"
- "Bring Brave browser to screen three", "Shift Spotify to third monitor", "Bring
  signal RGB to third monitor", "move this to the second monitor"
- "Open Prime Video", "Open settings", "Open WhatsApp" (a known app, nothing else)
- "Search Hunger Games franchise list", "Search X on YouTube"
- "Play songs from my liked songs"
- (2026-12-22, control mode's trial: each took a 2.4 s Claude call) "Open the Downloads
  folder" (Windows' own six), "Open Notepad" (an installed app by its whole name), "Switch
  to X", "Minimise / maximise / restore X" (or "this window", "the Downloads folder")

Quality first: the whole request must be one of these shapes (anchored patterns, no
"and then"), the app a known one, the second hearing must say the same or be a close
hearing of it, and the result goes through the same after-checks as Claude's choice
(`brain.sanity_check`); anything else goes to Claude as before. Called from the habit
lane's hook (`app._habit_lane`), so voice, Telegram and the split's parts all use it.
"""
from __future__ import annotations

import logging
import re
import time

from . import whichbrowser

log = logging.getLogger(__name__)

LAST: dict = {}
_ON = False          # app._startup turns it on ([quick] enabled); tests that want it too
_NAMES = tuple       # gives the names of the installed apps (Tools' own index)


def enable(on: bool = True, names=None) -> None:
    global _ON, _NAMES
    _ON, _NAMES = bool(on), names or tuple


def enabled() -> bool:
    return _ON

# Known apps: canonical name -> the words for it. Only these are opened or moved here.
APPS: dict[str, str] = {
    "Brave": r"brave(?: browser)?|(?:the |my )?browser|brave window",
    "Spotify": r"spotify(?: app)?",
    "VLC": r"vlc(?: media player| player)?|(?:the )?video player|(?:the )?media player",
    "Claude": r"claude(?: app)?|claude ai",
    "ChatGPT": r"chat ?gpt",
    "WhatsApp": r"whats ?app",
    "Gmail": r"gmail",
    "YouTube": r"you ?tube",
    "Netflix": r"netflix",
    "Prime Video": r"(?:amazon )?prime video|amazon prime",
    "JioHotstar": r"(?:jio ?)?hotstar|disney (?:plus )?hotstar",
    "Apple TV": r"apple ?tv",
    "Settings": r"(?:windows |pc )?settings",
    "File Explorer": r"file explorer|explorer|my files",
    "Telegram": r"telegram",
    "Discord": r"discord",
    "Steam": r"steam",
    "SignalRGB": r"signal ?rgb",
    "Calendar": r"(?:google )?calendar",
    "Google Tasks": r"google tasks",
    "Behance": r"behance",
}
# Opened by their own action, not open_app (what Claude picks for them).
_OPEN_AS = {"WhatsApp": ("whatsapp_open", {}), "Apple TV": ("appletv", {"op": "open"})}
# Not opened here: they have their own meaning ("open my files" = a folder, a video
# player with nothing to play).
_NOT_OPEN = {"File Explorer", "VLC"}

_APP_RX = [(name, re.compile(rf"^(?:{words})$")) for name, words in APPS.items()]


def _app(words: str) -> str | None:
    w = re.sub(r"^(?:my |the |this |that )", "", words.strip())
    w = re.sub(r" (?:app|application|window)$", "", w)
    for name, rx in _APP_RX:
        if rx.match(w):
            return whichbrowser.name() if name == "Brave" else name
    return whichbrowser.name() if whichbrowser.is_it(w) else None      # "chrome", when it's that


# Installed apps whose names mean something else, have their own action, or are Claude's to
# judge (a terminal, security).
_NOT_INSTALLED = re.compile(
    r"^(?:everything|music|songs?|videos?|pictures|movies|games?|mail|notes|player|second brain|relay|"
    r"jarvis|control mode|wispr(?: flow)?|.*\b(?:terminal|powershell|command prompt|cmd|"
    r"task manager|security|control panel)\b.*)$")
_MAKERS = ("google", "microsoft", "mozilla", "windows")


def _installed(words: str) -> str | None:
    """The installed app these words name in full ("chrome" = "Google Chrome", "vlc" =
    "VLC media player"), else None: never a guess from part of a name."""
    from .tools import APP_BLOCKLIST
    w = re.sub(r"^(?:my |the )", "", words.strip())
    w = re.sub(r" (?:app|application|window)$", "", w)
    if not w or _NOT_INSTALLED.match(w) or APP_BLOCKLIST.search(w):
        return None
    names = {_norm(n): n for n in _NAMES()}
    for full in (w, *(f"{m} {w}" for m in _MAKERS), f"{w} media player"):
        if full in names:
            return names[full]
    return None


_FOLDERS = {"download": "Downloads", "document": "Documents", "desktop": "Desktop",
            "picture": "Pictures", "music": "Music", "video": "Videos"}
_FOLDER_RX = r"(?P<folder>downloads?|documents?|desktop|pictures?|music|videos?)"
_OPEN_FOLDER = [
    re.compile(rf"^(?:open(?: up)?|launch|bring up|show(?: me)?|go to|take me to) "
               rf"(?:the |my )?{_FOLDER_RX} (?:folder|directory)$"),
    re.compile(r"^open(?: up)? (?:the |my )?(?P<folder>downloads|documents)$"),
]
_WINDOW = re.compile(r"^(?P<do>minimi[sz]e|maximi[sz]e|restore|(?:switch|go) (?:over |back )?to) "
                     r"(?P<app>.+)$")
_THIS_WINDOW = re.compile(r"^(?:(?:this|that|the)(?: (?:window|app))|this|that|it|window)$")


def _window_shape(m) -> tuple | None:
    """ "minimise X" / "switch to X" for a known or installed app, a folder of Windows' own
    six, or the window in front."""
    do, who = m.group("do"), m.group("app").strip()
    action = {"min": "minimize", "max": "maximize", "res": "restore"}.get(do[:3], "front")
    if _THIS_WINDOW.match(who):
        if action == "front" or (action == "restore" and "window" not in who):
            return None
        return "window", {"action": action}, "window"
    f = re.fullmatch(rf"(?:the |my )?{_FOLDER_RX} folder", who)
    if f:
        name = _FOLDERS[f.group("folder").removesuffix("s")]
        return "window", {"action": action, "app": f"{name} folder"}, "window"
    app = _app(who)
    if app and action == "front" and app not in _NOT_OPEN and app != whichbrowser.name():
        tool, args = _OPEN_AS.get(app, ("open_app", {"name": app}))
        return tool, dict(args), "window"       # up if it runs, opened if not
    app = app or _installed(who)
    return ("window", {"action": action, "app": app}, "window") if app else None


_SCREEN = (r"(?:the |my )?(?:(?:first|second|third|1st|2nd|3rd|one|two|three|main|left|right|"
           r"middle|big|projector)(?: (?:monitor|screen|display))?|(?:monitor|screen|display) "
           r"(?:\d|one|two|three)|projector)")
_FS = r"(?:full ?screen|full-screen)"
_JOIN = re.compile(r"\b(?:and then|then|and (?:also )?(?:open|play|pause|move|shift|close|"
                   r"turn|search|type|send|bring|put|full ?screen|exit|set|mute))\b")

_FULL = [
    ("full_screen", re.compile(rf"^(?:make |put |turn )?(?P<app>.+?) (?:in |into |to )?{_FS}"
                               rf"(?: mode)?$")),
    ("full_screen", re.compile(rf"^(?:go |make it |put it )?{_FS} (?:on |in |for |of )?"
                               rf"(?P<app>.+)$")),
    ("exit_full_screen", re.compile(rf"^(?:exit|leave|close|quit|get out of|come out of|"
                                    rf"turn off|end) (?:the )?{_FS}(?: mode)? (?:on |in |of |"
                                    rf"for )?(?P<app>.+)$")),
    ("exit_full_screen", re.compile(rf"^(?:exit|leave|close|quit|get out of|take) (?P<app>.+?)"
                                    rf" (?:out of |from )?{_FS}(?: mode)?$")),
]
_MOVE = re.compile(rf"^(?:move|shift|bring|put|send|take|throw|drag) (?P<app>.+?) "
                   rf"(?:to|on|onto|over to|in) {_SCREEN}$")
_OPEN = re.compile(rf"^(?:open|launch|start|open up|bring up) (?P<app>.+?)"
                   rf"(?: (?:on|in) {_SCREEN})?$")
_KHOLO = re.compile(r"^(?P<app>.+?) (?:kholo|khol do|khol|chalu kar(?:o| do)|open kar(?:o| do))$")
_SEARCH_YT = [
    # The longer lead first: "search for lofi on YouTube" searched "for lofi" (2026-12-21).
    re.compile(r"^(?:search for|search up|search|look up|find)(?: me)? (?P<q>.+?) (?:on|in) "
               r"you ?tube$"),
    re.compile(r"^(?:search you ?tube(?: for)?|you ?tube search(?: for)?|you ?tube for) "
               r"(?P<q>.+)$"),
    re.compile(r"^you ?tube (?P<bare>.+)$"),
]
# "YouTube pause", "YouTube full screen", "YouTube pe gaana lagao": YouTube first, then what
# to do there, not a search for those words (2026-12-21). Claude (or another lane) decides.
_YT_DO = (r"(?:play|pause|stop|resume|continue|next|previous|last|back|forward|skip|rewind|"
          r"mute|unmute|volume|louder|quieter|full ?screen|exit|close|open|minimi[sz]e|"
          r"maximi[sz]e|refresh|reload|scroll|captions?|subtitles?|speed|like|subscribe|"
          r"band|chalu|rok\w*|ruk\w*|chala\w*|laga\w*|baja\w*|khol\w*|karo|kar|do)")
_YT_NOT_SEARCH = re.compile(
    rf"^{_YT_DO}\b|\b{_YT_DO}$|^(?:pe|par|ko|mein|me|on|in|to|and|is|was|isn't|has|"
    r"doesn't|won't|app|tab|window|video|shorts?|history|settings|home|home ?page|"
    r"subscriptions?|library|playlists?|watch later|premium|music)\b")
_SEARCH_WEB = [
    re.compile(r"^(?:search (?:the web|the internet|google) for|(?:search for|search up|search|"
               r"google|look up)(?: (?:on|in) (?:google|the web|the internet)(?: for)?)?) (?P<q>.+?)"
               r"(?: on (?:google|the web|the internet))?$"),
]
# "Google Maps" / "Google Chrome" is a thing to open, "Google is down" a remark; "google
# <anything else>" is a search.
_GOOGLE_NOT_SEARCH = re.compile(
    r"^google (?:chrome|maps?|docs?|drive|sheets?|slides?|photos?|calendar|meet|earth|"
    r"translate|play|keep|pay|home|assistant|tasks|account|classroom|lens|news|is|was|has|"
    r"isn't|doesn't|won't)\b")
# "Search Robert Pattinson James Bond Reddit": Reddit's own search, like Claude's choice.
_ON_REDDIT = re.compile(r"^(?P<q>.+?)(?: on| in| from)? reddit$")
# A sentence cut off ("Search do I need what do I", 2026-11-21): Claude decides.
_CUT_OFF = {"i", "a", "an", "the", "to", "of", "what", "do", "does", "is", "are", "my",
            "and", "or", "for", "with", "on", "in", "at", "about", "if", "that", "which",
            "how", "why", "when", "where", "who", "should", "can", "could", "would", "will"}
# A search that belongs somewhere else (its own action, or Claude decides).
_SEARCH_ELSEWHERE = re.compile(
    r"\b(?:on|in) (?:my )?(?:spotify|netflix|prime|hotstar|apple ?tv|amazon|flipkart|"
    r"whats ?app|gmail|mail|email|second brain|notes|files|drive|drives|computer|pc|"
    r"chat ?gpt|claude|telegram|this page|the page|this tab|history)\b|"
    r"\b(?:second brain|my notes|my files)\b|^(?:it|that|this|it up|that up|this up)$")
# "Liked songs" is heard as "light / live / line / like songs" (his log 21-24 Nov; 24 Nov
# 00:51 Claude played a playlist called "light songs"), so those count as it too.
LIKED_WORDS = r"(?:liked|like|likes|light|lite|lights|live|line|lied|lyked|life|lifes)"
_LIKED = re.compile(rf"^(?:play|put on|start|shuffle)(?: (?:some )?(?:songs|music|tracks) "
                    rf"from)? (?:my |the )?{LIKED_WORDS} songs(?: playlist)?(?: on spotify)?$")


# Tab and page keys, only while Brave is in front (22 Dec 2026): (what he says, the action).
_KEYS = [(re.compile(rf"^(?:{rx})(?: please| now)?$"), action) for rx, action in (
    (r"(?:go to |switch to )?(?:the )?next tab", "next_tab"),
    (r"(?:go to |switch to )?(?:the )?(?:previous|last used) tab", "previous_tab"),
    (r"(?:open |make )?(?:a |the )?new tab", "new_tab"),
    (r"(?:reopen|open again) (?:the |that |my )?(?:last |closed )*tab(?: (?:again|i closed))?",
     "reopen_closed_tab"),
    (r"(?:refresh|reload)(?: (?:the|this) (?:page|tab|site|website))?", "reload"),
    (r"go back(?: (?:a|one) page| to the (?:previous|last) page)?", "page_back"),
    (r"go forward(?: (?:a|one) page)?", "page_forward"),
    (r"zoom in", "zoom_in"), (r"zoom out", "zoom_out"))]


def _brave_in_front() -> bool:
    from . import wincontrol
    try:
        w = wincontrol.WORLD
        return w.exe_of(w.pid_of(w.foreground())) == whichbrowser.exe()
    except Exception:
        return False


def _norm(text: str) -> str:
    from .commands import normalize
    return normalize(text or "")


def _said(text: str, low_part: str) -> str:
    """The words of `low_part` in his hearing's own letters (names keep their case)."""
    parts = re.findall(r"[a-z0-9]+", low_part)
    if not parts:
        return low_part
    m = re.search(r"\b" + r"[\W_]+".join(re.escape(p) for p in parts) + r"\b", text or "",
                  re.I)
    return m.group(0) if m else low_part


def _screen(text: str) -> int | None:
    from .brain import screen_number
    try:
        return screen_number(text, strict=True)
    except Exception:
        return None


def _decide_one(text: str):
    """(tool, args, kind) for one hearing, else None."""
    t = _norm(text)
    if not t or len(t) > 160 or _JOIN.search(t):
        return None
    if _LIKED.match(t):
        return "spotify_play", {"query": "liked songs", "kind": "playlist"}, "liked"
    from . import patterns
    if patterns.enabled():
        got = patterns.usual(t)          # "play my usual" (2026-11-24): his own habit
        if got is not None:
            return got[0], got[1], "usual"
    for action, rx in _FULL:
        m = rx.match(t)
        if m and _app(m.group("app")) == whichbrowser.name():
            return "app_control", {"app": "brave", "action": action}, "full"
    for rx, action in _KEYS:
        if rx.match(t):
            if not _brave_in_front():
                return None
            return "app_control", {"app": "brave", "action": "other", "keys": "ctrl+t"} \
                if action == "new_tab" else {"app": "brave", "action": action}, "key"
    m = _MOVE.match(t)
    if m:
        n = _screen(t)
        who = m.group("app").strip()
        if n:
            if re.fullmatch(r"(?:this|that|it)(?: (?:window|app|tab|thing))?", who):
                return "window", {"action": "move", "monitor": n}, "move"
            app = _app(who)
            if app:
                return "window", {"action": "move", "app": app, "monitor": n}, "move"
        return None
    for rx in _OPEN_FOLDER:
        m = rx.match(t)
        if m:
            name = _FOLDERS[m.group("folder").removesuffix("s")]
            return "open_place", {"query": name, "kind": "folder"}, "open"
    m = _WINDOW.match(t)
    if m:
        return _window_shape(m)
    m = _OPEN.match(t) or _KHOLO.match(t)
    if m:
        app = _app(m.group("app"))
        if app is None or app in _NOT_OPEN:
            app = _installed(m.group("app"))
            return ("open_app", {"name": app}, "open") if app and \
                not re.search(rf"(?:on|in) {_SCREEN}$", t) else None
        if app and app not in _NOT_OPEN:
            tool, args = _OPEN_AS.get(app, ("open_app", {"name": app}))
            args = dict(args)
            if re.search(rf"(?:on|in) {_SCREEN}$", t):
                n = _screen(t)
                if not n or tool != "open_app":
                    return None
                args["monitor"] = n
            return tool, args, "open"
        return None
    for rx in _SEARCH_YT:
        m = rx.match(t)
        if m:
            bare = m.groupdict().get("bare")
            if bare and _YT_NOT_SEARCH.search(bare):
                return None
            q = _query(text, bare or m.group("q"))
            return ("youtube_search", {"query": q}, "search") if q else None
    for rx in _SEARCH_WEB:
        m = rx.match(t)
        if m:
            if _SEARCH_ELSEWHERE.search(t) or _GOOGLE_NOT_SEARCH.match(t):
                return None
            low_q, site = m.group("q"), None
            r = _ON_REDDIT.match(low_q)
            if r:
                low_q, site = r.group("q"), "reddit.com"
            q = _query(text, low_q)
            if not q:
                return None
            args = {"query": q}
            if site:
                args["site"] = site
            return "web_search", args, "search"
    return None


def _query(text: str, low_q: str) -> str | None:
    from .brain import content_words
    q = low_q.strip()
    if not q or _SEARCH_ELSEWHERE.search(q) or not content_words(q):
        return None
    words = q.split()
    if len(words) > 20 or words[-1] in _CUT_OFF:
        return None
    return _said(text, q).strip(" .,!?;:\"'")


def decide(text: str, alt: str | None = None):
    """(tool, args) for a whole request with a clear shape, else None (Claude decides)."""
    t0 = time.perf_counter()
    LAST.clear()
    LAST.update(hit=None, why="")
    try:
        got = _decide_one(text)
        if got is None:
            LAST["why"] = "no shape"
            return None
        tool, args, kind = got
        if alt and alt.strip():
            # The second hearing must come to the very same thing. A close hearing with
            # another name ("ASDS" / "ASTS" stock, 2026-11-17) goes to Claude, which picks
            # the right one; so does a garbled second hearing.
            other = _decide_one(alt)
            if other is None or other[0] != tool or _plain(other[1]) != _plain(args):
                LAST["why"] = "the second hearing says something else"
                return None
        from .brain import sanity_check
        checked = sanity_check(text, tool, dict(args), alt=alt)
        if not checked or checked[0] != tool:
            LAST["why"] = f"after-checks said {checked[0] if checked else None}"
            return None
        LAST.update(hit=[tool, checked[1]], kind=kind)
        return tool, dict(checked[1])
    except Exception:
        log.exception("quick lane failed on %r", text)
        LAST["why"] = "error"
        return None
    finally:
        LAST["ms"] = round((time.perf_counter() - t0) * 1000, 2)


_NUMBERS = {"one": "1", "two": "2", "three": "3", "four": "4", "five": "5", "six": "6",
            "seven": "7", "eight": "8", "nine": "9", "ten": "10", "first": "1st",
            "second": "2nd", "third": "3rd"}


def _plain(args: dict) -> dict:
    """Arguments compared across hearings: case, punctuation and "One" / "1" don't count
    ("Hunger Games One and Two Recap" = "Hunger Games 1 and 2 recap")."""
    def p(v):
        if not isinstance(v, str):
            return v
        words = re.findall(r"[a-z0-9]+", v.lower())
        return " ".join(_NUMBERS.get(w, w) for w in words)
    return {k: p(v) for k, v in (args or {}).items()}
