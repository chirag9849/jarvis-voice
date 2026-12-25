"""The fast lane for basic player commands (owner item 5, 2026-11-20: "faster basic
commands, with extensive testing on all main players I will use like Netflix, Prime,
Hotstar, VLC, YouTube").

A clear, whole request ("pause", "next song", "skip 30 seconds", "Prime full screen",
"YouTube volume 40", "mute Netflix") with a clear target skips Claude (~1-2 s saved).
The target is clear when exactly one thing plays, or the app is named, or (for keys)
the player is the window in front. Anything else returns None and Claude decides.

    state = fastlane.snapshot()                  # cheap: media sessions + the front window
    hit = fastlane.decide(text, alt, state)      # ("media", {...}) / ("volume", {...}) /
                                                 # ("app_control", {...}) / ("next_episode",
                                                 # {}) / ("fast_media", {...}) or None

Existing actions where tools.py already builds the plan (media, volume, app_control,
next_episode); one internal action, fast_media {app, action, value, title}, for Prime
Video / JioHotstar keys and for a session that jarvis.media's names can't pick out
exactly (plan() below).

2026-11-21: Windows' media list lags Netflix in Brave (Paused while it plays, or none at
all), so a play / pause of a named site, or a plain "pause" with nothing listed playing,
also reads Brave's tabs (State.sounding: the "Audio playing" mark; ~20-50 ms, only then):
"pause Netflix" -> fast_media pause -> browser.pause_site_tab (its own key on its tab,
checked); "play Netflix" while its tab sounds -> "already playing". And "open <web app>
in a new tab" -> new_tab {site} (new_tab(), its address in a new Brave tab, no model).

Rule 27: every pattern is a whole request (anchored); "he said pause", "don't stop me
now", "next time", "volume of sales" never match. When a second hearing exists, it must
say the same request or ask for nothing itself (`_heard`, 2026-12-25). Rule 39: volume with no app named is
the PC's; with an app, that app's own slider (tools._volume). Full screen is a toggle:
control.app_control / browser.player_full_screen check the window first.
"""
from __future__ import annotations

import ctypes
import functools
import logging
import re
import time
from dataclasses import dataclass, field, replace

from . import whichbrowser
from .commands import _WORDNUM, _word_number, normalize

log = logging.getLogger("jarvis")

ACTIONS = frozenset({"fast_media", "new_tab"})
DEFAULTS = {"on": True, "full_screen_on_resume": True}

_CFG: dict = {}
_ON = False
_TOOLS = None            # the app's jarvis.tools.Tools (its config: Brave, Outlook account)
# The last decision's timing, for the command log: {"lane", "snapshot_ms",
# "decide_ms", "hit", "tabs_ms"}.
LAST: dict = {}


def enable(cfg: dict | None = None, tools=None) -> None:
    """Turn the lane on (the app calls it at start-up). cfg: the [fastlane] section;
    tools: the app's Tools (extras.enable_all passes it)."""
    global _ON, _CFG, _TOOLS
    _CFG = {**DEFAULTS, **(cfg or {})}
    _ON = bool(_CFG.get("on", True))
    _TOOLS = tools


def enabled() -> bool:
    return _ON


def disable() -> None:
    global _ON
    _ON = False


# ---- what's playing and what's in front ------------------------------------------------

SITES = ("youtube", "netflix", "prime", "hotstar")
NAMES = {"youtube": "YouTube", "netflix": "Netflix", "prime": "Prime Video",
         "hotstar": "JioHotstar", "spotify": "Spotify", "vlc": "VLC"}
# Sites whose Brave tab says whether they play ("Audio playing") and that pause with
# their own key there when Windows' media list lags (browser.pause_site_tab).
TAB_SITES = ("netflix", "prime", "hotstar", "youtube")


@dataclass(frozen=True)
class Item:
    """One media session: app id, state, title, and the player it is ("youtube",
    "netflix", "prime", "hotstar", "spotify", "vlc", "browser" = a browser video of an
    unknown site, or "other")."""
    app: str
    status: str
    title: str
    site: str
    raw: object = field(default=None, compare=False, repr=False)

    @property
    def playing(self) -> bool:
        return self.status == "Playing"

    @property
    def paused(self) -> bool:
        return self.status == "Paused"

    @property
    def app_key(self) -> str:
        return self.site


@dataclass
class State:
    sessions: tuple = ()
    front_exe: str = ""
    front_title: str = ""
    url: str = ""                 # Brave's showing tab in the front window, "" if unknown
    player_open: bool = False     # a video player (VLC...) has a window
    sessions_ok: bool = True
    taken_ms: float = 0.0
    # Brave's tabs (browser.brave_tabs), read only when a decision needs them (2026-11-21:
    # Windows' media list lags Netflix); tab_reader reads them, None in replays / tests.
    tabs: tuple | None = None
    tab_reader: object = field(default=None, repr=False, compare=False)
    tabs_ms: float | None = None
    brave_titles: tuple = ()      # the Brave windows' own titles (their showing tabs)
    sound_reader: object = field(default=None, repr=False, compare=False)

    def playing(self) -> list[Item]:
        return [s for s in self.sessions if s.playing]

    def paused(self) -> list[Item]:
        return [s for s in self.sessions if s.paused]

    def brave_tabs(self) -> tuple:
        """Brave's tabs, read once (~5 ms, ~50 ms the first time per window); () when
        there's no reader or they can't be read."""
        if self.tabs is None:
            if self.tab_reader is None:
                return ()
            t0 = time.perf_counter()
            try:
                self.tabs = tuple(self.tab_reader() or ())
            except Exception:
                log.debug("fastlane: Brave's tabs unreadable", exc_info=True)
                self.tabs = ()
            self.tabs_ms = round((time.perf_counter() - t0) * 1000, 1)
        return self.tabs

    def sounding(self) -> set[str]:
        """The video sites whose tab in Brave makes sound (Brave's "Audio playing"
        mark). Tabs unreadable: the site a Brave window shows when it's the only video
        site shown, Brave makes sound and no Brave video of another site is listed
        playing."""
        tabs = self.brave_tabs()
        if tabs:
            return {t.get("site") for t in tabs
                    if t.get("audible") and t.get("site") in TAB_SITES}
        if self.tab_reader is None or self.sound_reader is None:
            return set()
        from .control import site_of_title
        shown = {site_of_title(t) for t in self.brave_titles} & set(TAB_SITES)
        if len(shown) != 1:
            return set()
        site = next(iter(shown))
        if any(s.playing and s.site not in (site, "spotify", "vlc", "other")
               for s in self.sessions):
            return set()
        try:
            loud = float(self.sound_reader()) > 0.003
        except Exception:
            loud = False
        return {site} if loud else set()

    def site_playing(self, site: str) -> bool:
        """Does that site play: its session says so, or its tab makes sound?"""
        if any(s.playing and s.site == site for s in self.sessions):
            return True
        return site in TAB_SITES and site in self.sounding()

    @property
    def front_site(self) -> str | None:
        """The player the owner is looking at: "youtube" / "netflix" / "prime" /
        "hotstar" (Brave on that site's player page), "spotify", "vlc", or None."""
        from .control import PLAYERS, site_of_title
        exe = (self.front_exe or "").lower()
        if exe == "spotify.exe":
            return "spotify"
        if exe in PLAYERS:
            return "vlc"
        if exe != whichbrowser.exe():
            return None
        site = site_of_title(self.front_title)
        if site is None or not self.url:
            return site                   # no address (full screen): the title decides
        from . import browser
        if site == "youtube":
            return site if browser._YOUTUBE_OK.match(self.url) else None
        if site == "netflix":
            return site if browser.is_netflix_show(self.url) else None
        return site if browser.site_url(self.url) == site and \
            browser.site_url_ok(site, self.url) else None


def _norm(text: str) -> str:
    return re.sub(r"\s+", " ", re.sub(r"[^\w ]", " ", (text or "").lower())).strip()


def session_site(s, brave_titles: list[str] | None = None) -> str:
    """Which player a media session is. A browser session is matched to the Brave
    window showing it (its title is in the window's title, which says the site); a
    session in a background tab by the site's own session shape (jarvis.sites: "Netflix",
    "Prime Video: The Boys", no artist; Netflix names its session so, seen 2026-11-20),
    else "browser" (unknown: a YouTube video can be called "... | Prime Video")."""
    app = (getattr(s, "app", "") or "").lower()
    browser_ = bool(getattr(s, "browser", False))
    if not browser_:
        if "spotify" in app:
            return "spotify"
        if any(w in app for w in ("vlc", "player", "mpc", "potplayer", "mpv")):
            return "vlc"
        return "other"
    from . import sites
    from .control import site_of_title
    t = _norm(getattr(s, "title", ""))
    title, artist = getattr(s, "title", "") or "", getattr(s, "artist", "") or ""
    if not artist.strip() and sites.whole_name(title) in SITES:
        # Titled just "Netflix": that site, even when a YouTube tab's title says
        # "Top 10 Netflix shows" (it contains the word, 2026-11-21).
        return sites.whole_name(title)
    if len(t) >= 4:
        for wt in brave_titles or ():
            if t in _norm(wt):
                return site_of_title(wt) or "browser"
    own = sites.of_session(getattr(s, "title", ""), getattr(s, "artist", ""), among=SITES)
    return own or "browser"


def _top_windows() -> list[tuple[int, str, str]]:
    """(hwnd, exe, title) of the visible top-level windows with a title (EnumWindows;
    a few ms)."""
    import psutil
    user32 = ctypes.windll.user32
    out: list = []
    names: dict = {}
    proc = ctypes.WINFUNCTYPE(ctypes.c_bool, ctypes.c_void_p, ctypes.c_void_p)

    def cb(hwnd, _):
        try:
            if not user32.IsWindowVisible(hwnd):
                return True
            n = user32.GetWindowTextLengthW(hwnd)
            if n <= 0:
                return True
            buf = ctypes.create_unicode_buffer(n + 1)
            user32.GetWindowTextW(hwnd, buf, n + 1)
            pid = ctypes.c_ulong()
            user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
            if pid.value not in names:
                try:
                    names[pid.value] = psutil.Process(pid.value).name().lower()
                except Exception:
                    names[pid.value] = ""
            out.append((int(hwnd), names[pid.value], buf.value))
        except Exception:
            pass
        return True
    user32.EnumWindows(proc(cb), 0)
    return out


def _front_url(hwnd: int) -> str:
    """The front Brave window's address, one quick look (no waiting: a hidden bar in
    full screen gives "")."""
    try:
        import uiautomation as auto

        from .browser import active_url
        return active_url(auto.ControlFromHandle(hwnd), wait=0) or ""
    except Exception:
        return ""


def snapshot() -> State | None:
    """What plays and what's in front, from the real modules. None while the lane is
    off. Cheap (measured 2026-11-20, scripts/probe_players.py): media list ~3 ms warm,
    windows ~5 ms, the address bar 0-40 ms only with Brave in front."""
    if not _ON:
        return None
    from . import control, media
    t0 = time.perf_counter()
    ok = True
    try:
        sessions = media.shared().sessions()
    except Exception:
        log.debug("fastlane: media sessions unreadable", exc_info=True)
        sessions, ok = [], False
    try:
        wins = _top_windows()
    except Exception:
        wins = []
    fg = control.user32.GetForegroundWindow()
    exe = control._exe(fg) if fg else ""
    title = control._title(fg) if fg else ""
    url = _front_url(fg) if exe == whichbrowser.exe() else ""
    brave = [t for _, e, t in wins if e == whichbrowser.exe()]
    items = tuple(Item(s.app, s.status, s.title, session_site(s, brave), s)
                  for s in sessions)
    hwnds = [h for h, e, _ in wins if e == whichbrowser.exe()]
    return State(items, exe, title, url,
                 any(e in control.PLAYERS for _, e, _ in wins), ok,
                 round((time.perf_counter() - t0) * 1000, 1),
                 tab_reader=(lambda: _read_tabs(hwnds)) if hwnds else None,
                 brave_titles=tuple(brave), sound_reader=_brave_peak)


def _read_tabs(hwnds: list[int]) -> list[dict]:
    """Brave's tabs in these windows (browser.brave_tabs), read when a decision needs
    them."""
    import uiautomation as auto

    from . import browser
    wins = []
    for h in hwnds:
        try:
            w = auto.ControlFromHandle(h)
            if w is not None and w.ControlTypeName == "WindowControl":
                wins.append(w)
        except Exception:
            continue
    return browser.brave_tabs(wins)


def _brave_peak() -> float:
    """Brave's loudest sound over 0.15 s (only when its tabs can't be read)."""
    from . import browser
    return browser._brave_sound(0.15)


# ---- the words ------------------------------------------------------------------------

_APP_WORDS = [
    ("youtube", r"youtube|you tube"),
    ("netflix", r"netflix"),
    ("prime", r"amazon prime(?: video)?|prime video|prime|amazon video"),
    ("hotstar", r"jio ?hotstar|disney hotstar|disney plus hotstar|hotstar"),
    ("spotify", r"spotify|sportify"),         # his mic writes both (25 Dec 2026)
    # "the VLC media player" (2026-11-21 02:06: "Play the VLC media player." went to Claude).
    ("vlc", r"vlc(?: media player| player)?|the video player|video player|media player|"
            r"the player"),
]
_APPW = "(?:" + "|".join(w for _, w in _APP_WORDS) + ")"
_KIND = r"(?:video|song|track|music|movie|film|show|episode|one|gaana|gana)"
_OBJ = (rf"(?:it|this|that|(?:the |this |that |my )?(?:{_APPW}(?: (?:video|music|song|"
        rf"movie|film|show|episode|player|app))?|{_KIND}))")
_ON_APP = rf"(?: (?:on|in) (?:the )?{_APPW}(?: app| player)?)?"
_HI_DO = r"(?:karo|kar do|kardo|kar de|do|dena|na)"
_FS = r"(?:full ?screen|full-screen)"
_NUM = rf"(?P<n>\d{{1,4}}|{_WORDNUM}|a few|few|a couple of|couple of)"
# With a verb only ("skip half a minute"; "a minute back" may be talk; 25 Dec 2026).
_NUM_A = _NUM[:-1] + r"|half a|(?:one|two) and a half|a)"
_PARTS = {"half a": 0.5, "one and a half": 1.5, "two and a half": 2.5, "a": 1}
_UNIT = r"(?P<u>seconds?|secs?|sec|s|minutes?|mins?|min)"


def _rx(*parts: str) -> list[re.Pattern]:
    return [re.compile(rf"^(?:{p})$") for p in parts]


LANES: list[tuple[str, list[re.Pattern]]] = [
    ("pause", _rx(
        rf"(?:pause|stop)(?: {_OBJ})?{_ON_APP}",
        rf"{_APPW} (?:pause|stop)",
        rf"(?:{_OBJ} )?(?:pause|band|rok) {_HI_DO}",
        rf"(?:{_OBJ} )?(?:roko|rok do|rok dena)",
    )),
    ("play", _rx(
        rf"(?:resume|unpause|un pause|continue)(?: {_OBJ})?{_ON_APP}",
        rf"(?:resume|continue) (?:playing|watching|listening)(?: {_OBJ})?{_ON_APP}",
        rf"play(?: {_OBJ})?{_ON_APP}(?: again)?",
        rf"{_APPW} (?:resume|play|continue)",
        # What is open there already (25 Dec 2026, his words for the paused video).
        r"play (?:what's|what is|whatever's|whatever is) on (?:my |the |this )?(?:screen|tab|browser)"
        r"(?: right)?",                               # "right now": normalize takes the "now"
        rf"play (?:the |this |that |my )?(?:{_APPW} )?tab",
        rf"play {_APPW} (?:that's|that is|which is) (?:already )?(?:open )?(?:on|in) (?:my |the )?"
        r"(?:screen|browser|tab)",
        rf"(?:{_OBJ} )?(?:chalao|chala do|chalu karo|chalu kar do|play karo|play kar do|"
        rf"resume karo|resume kar do)",
    )),
    ("next_episode", _rx(
        rf"(?:play |start |go to |put on |skip to )?(?:the )?next episode{_ON_APP}",
        r"(?:agla|agle|aage ka) episode(?: chalao| lagao| chala do)?",
    )),
    ("next", _rx(
        rf"(?:next|skip)(?: (?:song|track|video|one|gaana|gana))?{_ON_APP}",
        rf"(?:play|go to|skip to) (?:the )?next(?: (?:song|track|video|one))?{_ON_APP}",
        rf"skip (?:this|the|that)(?: (?:song|track|video|one))?{_ON_APP}",
        r"(?:agla|agli|next) (?:gaana|gana|song|video|track)(?: chalao| lagao| chala do|"
        r" bajao)?",
    )),
    ("previous", _rx(
        rf"(?:previous|prev)(?: (?:song|track|video|one))?{_ON_APP}",
        rf"(?:play|go to|go back to|skip to|back to) (?:the )?previous(?: (?:song|track|"
        rf"video|one))?{_ON_APP}",
        r"(?:pichhla|pichla|pehle wala) (?:gaana|gana|song|video)(?: chalao| lagao)?",
    )),
    ("mute", _rx(
        rf"(?:mute|unmute)(?: {_OBJ}| the (?:sound|audio|volume))?{_ON_APP}",
        rf"{_APPW} (?:mute|unmute)",
        rf"(?:awaaz|awaz|sound) band {_HI_DO}",
    )),
    ("exit_full_screen", _rx(
        rf"(?:exit|leave|close|quit|get out of|come out of|turn off|end|escape|stop)"
        rf"(?: the)? {_FS}(?: mode)?{_ON_APP}",
        rf"(?:exit|leave) {_FS} (?:on|in) {_APPW}",
        r"(?:make it |go (?:back )?to |back to )?(?:small|normal|smaller) screen",
        rf"{_FS} (?:off|band karo|band kar do|hatao|hata do)",
        r"un ?full ?screen",
    )),
    ("full_screen", _rx(
        rf"(?:go |make it |make this |make that |put it |put it in |switch to |turn on |"
        rf"enter |go to |open in )?{_FS}(?: mode)?{_ON_APP}",
        rf"(?:make|put) {_OBJ} (?:in |into )?{_FS}",
        rf"{_FS} (?:{_OBJ}|{_HI_DO})",
        rf"{_APPW} {_FS}",
    )),
    # "Play this video in full screen" (7 Dec 2026): play when nothing does (Netflix, Prime and
    # JioHotstar then go full screen themselves, rule 53), else full screen.
    ("play_full", _rx(rf"(?:play|watch) {_OBJ}{_ON_APP} (?:in |on )?{_FS}(?: mode)?")),
    ("forward", _rx(
        rf"(?:skip|jump|fast forward|fast-forward|forward|seek)(?: forward| ahead)?"
        rf"(?: by)? {_NUM_A} {_UNIT}(?: forward| ahead)?{_ON_APP}",
        rf"(?:go|move)(?: forward| ahead)(?: by)? {_NUM_A} {_UNIT}{_ON_APP}",
        rf"{_NUM} {_UNIT} (?:forward|ahead|aage)(?: {_HI_DO})?{_ON_APP}",
        rf"(?:fast forward|fast-forward|skip ahead)(?: it| a bit| a little)?{_ON_APP}",
    )),
    ("back", _rx(
        rf"(?:rewind|go back|jump back|skip back|move back|seek back)(?: by)? {_NUM_A} "
        rf"{_UNIT}{_ON_APP}",
        rf"(?:back|backward|backwards)(?: by)? {_NUM} {_UNIT}{_ON_APP}",
        rf"{_NUM} {_UNIT} (?:back|backward|backwards|behind|peeche|piche)(?: {_HI_DO})?{_ON_APP}",
        rf"rewind(?: it| a bit| a little)?{_ON_APP}",
    )),
]

# Volume: (direction, patterns); "set" ones carry the level as group n. "PC volume" names
# the PC's own volume (rule 39; 2026-11-18..20: "Set PC volume to 24 / 55%" all went to
# Claude): no app.
_VOL_UP = r"(?:up|louder|higher)"
# "Turn speaker volume to 40" (2026-11-23 02:20, Claude: the PC's volume, 1.5-9 s).
_PC = (r"(?:(?:my |the )?(?:pc|pc's|computer|computer's|system|laptop|windows|speaker|"
       r"speakers|master|overall|main) )")
_BIT = r"(?: (?:a (?:little )?bit|a little|slightly))?"
_KA = rf"(?:{_APPW} (?:ka |ki |ke )?|{_PC}(?:ka |ki )?)?"           # "Spotify ka volume"
_ZARA = r"(?:(?:thoda|thodi|zara|aur|thoda sa|thodi si) )*"
_LEVEL = rf"(?P<n>\d{{1,3}}|{_WORDNUM})(?: ?(?:percent|%))?"
VOLUME: list[tuple[str, list[re.Pattern]]] = [
    ("up", _rx(
        rf"(?:{_APPW} |{_PC})?volume up{_ON_APP}",
        rf"turn (?:it|this|that|the volume|the sound|{_OBJ}) up{_BIT}{_ON_APP}",
        rf"turn up (?:the )?(?:volume|sound)(?: (?:of|on|in|for) (?:the )?{_APPW})?",
        rf"(?:increase|raise|boost) (?:the )?(?:{_APPW} )?volume(?: (?:of|on|in|for) "
        rf"(?:the )?{_APPW})?",
        rf"(?:make it )?louder{_ON_APP}",
        rf"{_KA}(?:awaaz|awaz|volume) {_ZARA}(?:badhao|badha do|tez karo|tez kar do|zyada karo|"
        r"zyada kar do|up karo|up kar do)",
    )),
    ("down", _rx(
        rf"(?:{_APPW} |{_PC})?volume down{_ON_APP}",
        rf"turn (?:it|this|that|the volume|the sound|{_OBJ}) down{_BIT}{_ON_APP}",
        rf"turn down (?:the )?(?:volume|sound)(?: (?:of|on|in|for) (?:the )?{_APPW})?",
        rf"(?:decrease|lower|reduce) (?:the )?(?:{_APPW} )?volume(?: (?:of|on|in|for) "
        rf"(?:the )?{_APPW})?",
        rf"(?:make it )?(?:quieter|softer){_ON_APP}",
        rf"{_KA}(?:awaaz|awaz|volume) {_ZARA}(?:kam karo|kam kar do|dheere karo|dheere kar do|"
        r"dheemi karo|ghatao|down karo|down kar do)",
    )),
    ("set", _rx(
        rf"(?:set |change |put |turn |make )?(?:the )?(?:{_APPW} |{_PC})?volume(?: (?:of|on|in|for) "
        rf"(?:the )?{_APPW})? (?:to |at )?{_LEVEL}",
        rf"{_KA}(?:awaaz|awaz|volume) (?:ko )?{_LEVEL} (?:pe |par |tak )?(?:set )?(?:karo|kar do|kardo|rakho)",
        rf"(?:set|turn|put) (?:the )?{_APPW}(?: volume)? (?:to|at) {_LEVEL}",
        # "Put speaker sound to 60" (13 Dec, Claude: the PC's volume).
        rf"(?:set|change|put|turn) (?:the )?{_PC}sound (?:to|at) {_LEVEL}",
        # "increase volume to 60%" sets it (2026-11-18 23:31, Claude: set 60).
        rf"(?:increase|raise|boost|decrease|lower|reduce|bring|take) (?:the )?(?:{_APPW} |"
        rf"{_PC})?volume(?: (?:of|on|in|for) (?:the )?{_APPW})? (?:up |down )?(?:to|till) "
        rf"{_LEVEL}",
    )),
]


@dataclass(frozen=True)
class Request:
    lane: str                 # pause, play, next, previous, next_episode, mute,
    #                           full_screen, exit_full_screen, forward, back, volume
    app: str | None = None    # the app named
    kind: str | None = None   # "video" / "music" when only that is named
    value: int | None = None  # seconds for a seek, level for volume set
    direction: str | None = None   # volume: up / down / set; mute: off = "unmute"


def _named(t: str) -> tuple[str | None, str | None]:
    """(app, kind) the words name."""
    for key, words in _APP_WORDS:
        if re.search(rf"\b(?:{words})\b", t):
            return key, None
    if re.search(r"\b(?:song|track|music|gaana|gana)\b", t):
        return None, "music"
    if re.search(r"\b(?:video|movie|film|show|episode)\b", t):
        return None, "video"
    return None, None


# No song said: any music, so Spotify's (25 Dec 2026; "play that song" is Claude's).
_ANY_MUSIC = re.compile(r"^(?:play (?:the )?music|(?:music|gaana|gana) (?:chalao|chala do|"
                        r"chalu karo|chalu kar do|play karo|play kar do))$")
# Read as "play the music" by `decide` only, and not in control mode: requests come without the
# wake word there, where this is a line from a film.
_SOME_MUSIC = re.compile(r"(?i)\bplay (?:some|my) music(?=[.!]?\s*$)")
# "Play what's on my screen", "play the tab": the video he looks at, never Spotify behind it.
_SHOWN = re.compile(r"^play (?:what|(?:(?:the|this|that|my) )?tab$)")


def _seconds(m: re.Match | None) -> int | None:
    if m is None or not m.groupdict().get("n"):
        return 10                                   # "rewind", "fast forward"
    unit = m["u"] or "s"
    if m["n"] in _PARTS:                            # "half a minute"; "go back a second" is talk
        return int(_PARTS[m["n"]] * 60) if unit.startswith("m") else None
    n = _word_number(m["n"])
    if not n:
        return None
    return n * 60 if unit.startswith("m") else n


def collapse(t: str) -> str:
    """One request said again in one breath is one request: "pause pause pause" ->
    "pause", "play netflix play netflix" -> "play netflix", "pause pause the video" ->
    "pause the video" (2026-11-21 02:17: "Pause. Pause. Pause." went to Claude, which
    ignored it)."""
    ws = (t or "").split()
    n = len(ws)
    for size in range(1, n // 2 + 1):
        if n % size == 0 and ws[:size] * (n // size) == ws:
            return " ".join(ws[:size])
    return " ".join(w for i, w in enumerate(ws) if i == 0 or w != ws[i - 1])


# "Hit play", "press the pause button", "press next on YouTube": the player's own button
# by name is that request (2026-11-21: "Play. Hit play." and Telegram's "Press next on
# youtube" went to Claude).
_CONTROL_WORD = r"(?:play|pause|resume|next|previous|prev|mute|unmute|full ?screen|skip)"
_PRESS = re.compile(rf"^(?:press|hit|click|tap)(?: on)?(?: the)? (?={_CONTROL_WORD}\b)")
_BUTTON = re.compile(rf"^({_CONTROL_WORD}(?: song| track| video)?) button\b")


# "Shift, uh, Chrome to third monitor" (11 Dec 2026): a pause for thought says nothing.
_UM = re.compile(r"\b(?:uh+|um+|uhm)\b(?! huh)\s*")


def no_um(t: str) -> str:
    return _UM.sub("", t).strip()


def _clean(text: str | None) -> str:
    t = no_um(normalize(text or ""))
    t = re.sub(r"\s+jarvis$", "", t).strip()
    t = collapse(t)
    t = _BUTTON.sub(r"\1", _PRESS.sub("", t))
    return t


@functools.lru_cache(256)        # several lanes ask it of the same hearings
def parse(text: str | None) -> Request | None:
    """The basic request these words make, or None. Whole requests only (a design rule).
    Several sentences that each make the same request ("Play. Hit play.", "Pause. Pause
    Netflix.") are that request; one that doesn't makes it None."""
    req = _parse_one(_clean(text))
    if req is not None:
        return req
    parts = [p for p in re.split(r"[.!?;]+", text or "") if p.strip()]
    if len(parts) < 2:
        return None
    reqs = [_parse_one(_clean(p)) for p in parts]
    if any(r is None for r in reqs):
        return None
    first = reqs[0]
    if any((r.lane, r.value, r.direction) != (first.lane, first.value, first.direction)
           for r in reqs):
        return None
    named = [r for r in reqs if r.app]
    if len({r.app for r in named}) > 1:
        return None
    return named[0] if named else first


def _parse_one(t: str) -> Request | None:
    if not t or len(t) > 80:
        return None
    app, kind = _named(t)
    for lane, rxs in LANES:
        for rx in rxs:
            m = rx.match(t)
            if m:
                value = _seconds(m) if lane in ("forward", "back") else None
                if lane in ("forward", "back") and not value:
                    return None
                if lane == "play" and app is None and _SHOWN.match(t):
                    kind = "tab" if t.endswith(" tab") and "what" not in t else "shown"
                if lane == "mute" and "unmute" in t:
                    return Request(lane, app, kind, value, "off")
                return Request(lane, app, kind, value)
    for direction, rxs in VOLUME:
        for rx in rxs:
            m = rx.match(t)
            if m:
                level = None
                if direction == "set":
                    level = _word_number(m["n"])
                    if level is None or level > 100:
                        return None
                return Request("volume", app, kind, level, direction)
    return None


def _same(a: Request, b: Request) -> bool:
    """Does the second hearing say the same request? The app may be missing in it."""
    return (a.lane, a.value, a.direction) == (b.lane, b.value, b.direction) and \
        (b.app is None or b.app == a.app)


# ---- one clear hearing, one garbled (25 Dec 2026) ---------------------------------------
# "Pause Netflix." with "We have script time." waited 3-4 s for Claude, which then did what
# the clear hearing said: every time in his log before 18 Dec (68 of 68, bare "play" aside).
# So a clear whole request stands, unless the other hearing asks for something itself.

_NEGATED = re.compile(r"\b(?:not|never|cannot|(?:do|does|did|is|was|wo|ca|would|should)n'?t)\b")
_NUMBER_WORDS = {"first": 1, "1st": 1, "second": 2, "2nd": 2, "third": 3, "3rd": 3}
_MORE = re.compile(r"^(?: (?:and|please|now|jarvis))*$")
PAUSE_SOUND = 0.55          # "Boss" / "Buzz" for "pause" 0.57; "but" 0.36
PLAY_CLOSE = 0.6            # starting something: the whole phrase must sound like it
CLOSE = 0.5                 # anything else but a pause ("it's raining" / "open Whisper Flow")
# A review of 1,304 made-up pairs (25 Dec 2026): one of these in the other hearing only
# turns the request round, or is about something else ("switch off Spotify").
_DECIDES = set("""up down off on in out left right front back main primary middle big projector all
    everything first second third fourth last previous next other another new old exit leave
    delete cancel quit close kill uninstall clear remove empty stop pause mute unmute undo
    brightness bright timer alarm light lights temperature no nope nah nahi nahin na mat bas
    band from keep let playing love hate like download upload share buy sell forget
    door doors email mail code codex team teams stream history window sun gear risk cost
    without instead wait later after before until if when unless""".split())
_ASKED = re.compile(r"\?|^(?:(?:and|so|but|or|well|hey|jarvis) )*(?:what|whats|who|whos|which|when|"
                    r"where|why|how|is|are|am|was|were|do|does|did|should|shall|can i|can we|"
                    r"could we|will|would|has|have|kya|kaun|kab|kahan|kaise)\b|"
                    r"\b(?:kya|kaun|kab|kahan|kaise|kitna|hai)$")
_TELLS = re.compile(r"^(?:(?:and|so|but|well|yeah|no) )*(?:i|i'\w+|he|she|we|they|it takes)\b")
_LEAD_IN = set("""please jarvis hey ok okay so and now then just yeah yes can could would you oh
    the a my""".split())


def _numbers(t: str) -> set[int]:
    return {_NUMBER_WORDS[w] for w in t.split() if w in _NUMBER_WORDS} | \
        {_word_number(w) for w in re.findall(rf"\b(?:\d{{1,4}}|{_WORDNUM})\b", t)}


def backs(text: str, alt: str, value: int | None = None, must: bool = False) -> bool:
    """May the clear request `text` stand though the other hearing, `alt`, makes no
    request? Not when alt says no, asks for something else, says more after the same
    words, names another app or another number. must: alt has to say the number too (a
    volume or a skip misheard is loud)."""
    from . import quicklane, soundalike
    from .brain import _LEAD_FILLER, _clauses, _request_clause, talks_to_others
    a, t = no_um(normalize(alt)), no_um(normalize(text))
    if not a or len(a.split()) > 12 or _NEGATED.search(alt.lower().replace("’", "'")) or \
            talks_to_others(alt):
        return False
    at = f" {a} ".find(f" {t} ")
    if at >= 0 and not _MORE.match(f" {a} "[at + len(t) + 1:].rstrip()):
        return False                        # "open Claude" / "open Claude Code"
    verb = t.split()[0]
    for words in _clauses(alt.lower()):
        first = (_LEAD_FILLER.sub("", no_um(" ".join(words))).split() or [""])[0]
        if _request_clause(words) and first != verb and \
                soundalike.score(verb, first) < PAUSE_SOUND:
            return False                    # "pause Spotify" / "close Spotify"
    if quicklane.apps_in(a) - quicklane.apps_in(t):
        return False
    from .turn import one_sided, unsure_words
    said_a, said_t = a.split(), t.split()
    if one_sided(text, alt) or unsure_words(alt) or (set(said_a) - set(said_t)) & _DECIDES:
        return False
    stops = verb in ("pause", "stop")
    if _TELLS.search(a) or f"un{verb}" in said_a:
        return False                        # "I hate Netflix", "he opened the camera"
    things = set(said_t[1:]) - _LEAD_IN
    if _ASKED.search(alt.lower().strip()) and (
            not stops or not things & set(said_a) or re.search(r"\b(?:paus|stop)", a)):
        return False                        # "How was Netflix?" is a misheard "pause Netflix"
    if not stops and things and things <= set(said_a) and any(
            soundalike.score(verb, w) < PAUSE_SOUND
            for w in set(said_a) - set(said_t) - _LEAD_IN):
        return False                        # the same thing and more: "sound settings"
    if verb in said_a and set(said_a[:said_a.index(verb)]) - _LEAD_IN or \
            at > 0 and set(a[:at].split()) - _LEAD_IN:
        return False                        # his words inside a sentence: "I love the next song"
    if "volume" in said_t and not {"volume", "sound"} & set(said_a):
        return False                        # "set brightness to 80", "my grandma is 80"
    if not stops and soundalike.score(t, a) < (PLAY_CLOSE if verb in _STARTS else CLOSE):
        return False
    said = _numbers(a)
    return value in said if must else value is None or not said or value in said


_STARTS = {"play", "resume", "continue", "start", "chalao", "chala"}
# After a request, only this is still for Jarvis; "Next. That is what she wanted." is talk.
_TO_JARVIS = re.compile(r"^(?:(?:please|now|thanks|thank you|ok|okay|jarvis|hey jarvis)\b ?)+$|\bjarvis\b")


def _in_part(text: str, parse_one):
    """The one request in several sentences whose others ask for nothing ("Where is it?
    Shift Brave to the second monitor."), else None. Counts only when both hearings have it.
    It comes last, unless what follows is said to Jarvis."""
    from .brain import _clauses, _request_clause, talks_to_others
    from .turn import unsure_words
    parts = [p for p in re.split(r"[.!?;]+", text or "") if p.strip()]
    if not 2 <= len(parts) <= 4 or _NEGATED.search(text.lower().replace("’", "'")) or \
            talks_to_others(text):
        return None
    got = [(p, parse_one(p)) for p in parts]
    if sum(g is not None for _, g in got) != 1 or any(
            unsure_words(p) or any(_request_clause(c) for c in _clauses(p.lower()))
            for p, g in got if g is None):
        return None
    at = next(i for i, (_, g) in enumerate(got) if g is not None)
    if not all(_TO_JARVIS.search(" ".join(re.findall(r"[a-z']+", p.lower())))
               for p, _ in got[at + 1:]):
        return None
    return next(g for _, g in got if g is not None)


def _heard(text: str, alt: str) -> Request | None:
    """The request two hearings make together, else None."""
    a, b = parse(text), parse(alt)
    if a and b:
        return a if _same(a, b) else None
    from .soundalike import score
    if a is None:
        if b == Request("pause") and len(text.split()) == 1 and \
                score("pause", text) >= PAUSE_SOUND:
            return b                        # "Boss!" / "Pause"
        a = _in_part(text, parse)
        b = b or _in_part(alt, parse)
        return a if a and b and _same(a, b) else None
    b = _in_part(alt, parse)
    if b is not None:
        return a if _same(a, b) else None
    if a.lane == "play" and a.app is None and a.kind is None:
        return None                         # a bare "play" on one hearing is never enough
    if a.lane == "volume" and not re.search(r"\b(?:volume|sound)\b", normalize(alt)):
        return None                         # "turn it up" / "turn it off"
    return a if backs(text, alt, a.value, must=a.value is not None) else None


# ---- where it goes ------------------------------------------------------------------

KEYS = {"full_screen", "exit_full_screen", "forward", "back", "mute"}
CAN = {s: set(KEYS) for s in ("youtube", "netflix", "prime", "hotstar", "vlc")}
CAN["spotify"] = {"forward", "back"}
_SEEK_STEP = {"youtube": 10, "netflix": 10, "prime": 10, "hotstar": 10, "vlc": 10,
              "spotify": 5}
_CONTROL_APP = {"youtube": "youtube", "netflix": "netflix", "vlc": "video player",
                "spotify": "spotify"}
_MEDIA_WORD = {"youtube": "youtube", "netflix": "netflix", "spotify": "spotify",
               "vlc": "vlc", "prime": "prime", "hotstar": "hotstar"}


def _key_hit(site: str, lane: str, seconds: int | None) -> tuple[str, dict] | None:
    if lane not in CAN.get(site, ()):
        return None
    args: dict = {"action": lane}
    if lane in ("forward", "back"):
        step = _SEEK_STEP[site]
        # What the presses really do; more than they can stays as asked, so the box says it
        # went less far (control.describe, 2026-12-25).
        seconds = max(1, int(int(seconds or step) / step + 0.5)) * step
        args["seconds" if site in _CONTROL_APP else "value"] = seconds
    if site in _CONTROL_APP:
        return "app_control", {"app": _CONTROL_APP[site], **args}
    return "fast_media", {"app": site, **args}


def _kind_ok(item: Item, kind: str | None) -> bool:
    if kind in ("music", "any music"):
        return item.site == "spotify"
    if kind in ("video", "shown", "tab"):
        return item.site in SITES or item.site in ("browser", "vlc")
    return True


def _session_hit(lane: str, item: Item, state: State, alone: bool) -> tuple[str, dict] | None:
    """pause / play / next / previous of one session. alone: it is the only session in
    that state, so the media action needs no app."""
    site = item.site
    if lane == "next" and site == "netflix":
        return "app_control", {"app": "netflix", "action": "next_episode"}
    if lane in ("next", "previous") and site in ("prime", "hotstar", "netflix", "browser"):
        return None                       # no dependable skip there: Claude / the screen
    if alone:
        return "media", {"action": lane}
    word = _MEDIA_WORD.get(site)
    if word and item.raw is not None and hasattr(item.raw, "matches"):
        want = [s for s in state.sessions if (s.playing if lane != "play" else s.paused)]
        hits = [s for s in want if s.raw is not None and s.raw.matches(word)]
        if hits == [item]:
            return "media", {"action": lane, "app": word}
    if site in SITES:
        return "fast_media", {"app": site, "action": lane, "title": item.title}
    return None


def _volume_hit(req: Request, state: State) -> tuple[str, dict] | None:
    args: dict = {"direction": req.direction}
    if req.direction == "set":
        args["level"] = int(req.value)
    target = req.app
    if target is None and req.kind:
        # "turn the video up": the one video / song playing.
        hits = [s for s in state.playing() if _kind_ok(s, req.kind)]
        if len(hits) != 1 or hits[0].site not in NAMES:
            return None
        target = hits[0].site
    if target is None:
        return "volume", args             # rule 39: no app named = the PC's volume
    word = {"youtube": "youtube", "netflix": "netflix", "spotify": "spotify",
            "vlc": "vlc"}.get(target)
    if word is None:                      # Prime Video / JioHotstar: Brave's slider
        word = {"prime": "prime video", "hotstar": "hotstar"}[target]
        try:
            from .tools import volume_app
            if whichbrowser.exe() not in volume_app(word)[0]:
                word = "brave"            # tools doesn't know the site's name yet
        except Exception:
            word = "brave"
    return "volume", {**args, "app": word}


def _route(req: Request, state: State) -> tuple[str, dict] | None:
    lane = req.lane
    if lane == "volume":
        return _volume_hit(req, state)
    if lane == "play_full":
        # Full screen alone only when the video meant plays (25 Dec 2026: with Spotify playing, the
        # paused video went full screen and stayed paused). YouTube's and VLC's play stays small:
        # Claude's.
        own = {"netflix", "prime", "hotstar"}
        meant = req.app or (state.front_site if state.front_site != "spotify" else None)
        if state.site_playing(meant) if meant else \
                any(_kind_ok(s, "video") for s in state.playing()):
            return _route(replace(req, lane="full_screen"), state)
        if state.playing() or meant and meant not in own or \
                not {s.site for s in state.paused()} <= own:
            return None
        return _route(replace(req, lane="play"), state)
    if lane == "mute" and req.app is None and req.kind is None:
        return "media", {"action": "unmute" if req.direction == "off" else "mute"}
    if not state.sessions_ok and lane in ("pause", "play", "next", "previous"):
        return None
    front = state.front_site

    if lane in KEYS:
        if req.app:
            return _key_hit(req.app, lane, req.value)
        if front in CAN and lane in CAN[front] and _kind_ok(
                Item("", "", "", front), req.kind):
            return _key_hit(front, lane, req.value)
        # What plays and can do it (a video of an unknown site counts: it may be meant).
        hits = [s for s in state.playing() if _kind_ok(s, req.kind) and (
            lane in CAN.get(s.site, ()) or s.site == "browser")]
        if len(hits) == 1 and hits[0].site in CAN:
            return _key_hit(hits[0].site, lane, req.value)
        if not state.playing() and state.player_open and front == "vlc":
            return _key_hit("vlc", lane, req.value)
        return None

    if lane == "next_episode":
        target = req.app
        if target is None:
            playing = state.playing()
            if len(playing) == 1:
                target = playing[0].site
            elif not playing:
                target = front
        if target == "netflix":
            return "app_control", {"app": "netflix", "action": "next_episode"}
        if target == "vlc" or (target is None and not state.playing() and state.player_open):
            return "next_episode", {}                 # the drives' next episode
        return None

    if lane == "play" and req.kind in ("music", "any music") and front == "vlc":
        return None                       # its film may run (not in Windows' list): Claude
    if lane == "play" and not any(s.site == "spotify" for s in state.sessions) and (
            req.app == "spotify" or req.kind == "any music" and not state.playing() and
            not state.player_open and not state.sounding()):
        return "spotify_resume", {}       # not in Windows' list: opened, then its play button
    if req.kind == "tab" and front in ("vlc", "spotify"):
        return None                       # no tab in front
    # pause / play / next / previous through Windows' media sessions
    if req.app == "vlc" or (req.app is None and front == "vlc" and not state.playing()
                            and lane in ("pause", "play")):
        if lane in ("pause", "play") and state.player_open:
            return "media", {"action": lane, "app": "vlc"}
        return None
    pool = state.playing() if lane != "play" else state.paused()
    if req.app:
        mine = [s for s in pool if s.site == req.app]
        if lane == "play" and any(s.playing and s.site == req.app for s in state.sessions):
            return None                   # already playing: Claude says so / decides
        if req.app in TAB_SITES and lane in ("pause", "play"):
            hit = _by_tab(lane, req.app, mine, state)
            if hit is not None:
                return hit
    else:
        mine = [s for s in pool if _kind_ok(s, req.kind)]
        if req.kind in ("shown", "tab") and (
                front or (state.front_exe or "").lower() == whichbrowser.exe()):
            mine = [s for s in pool if s.site == (front or "browser")]   # not another one behind it
        if lane == "play" and state.playing():
            return None                   # one plays, another is paused: which?
    if lane == "pause" and not mine and req.app is None and req.kind != "music" \
            and not state.playing() and state.player_open:
        return "media", {"action": "pause"}           # VLC (not in Windows' list)
    if lane == "pause" and req.app is None and req.kind != "music" and not state.playing():
        # Nothing listed playing, but one video site's tab in Brave makes sound
        # (Windows' list lags Netflix, 2026-11-21): that one.
        heard = sorted(state.sounding())
        if len(heard) == 1:
            return "fast_media", {"app": heard[0], "action": "pause"}
    if len(mine) != 1:
        return None
    return _session_hit(lane, mine[0], state, alone=len(pool) == 1)


def _by_tab(lane: str, site: str, mine: list, state: State) -> tuple[str, dict] | None:
    """"pause Netflix" / "play Netflix" by Brave's own tab when Windows' media list lags
    (2026-11-21: Paused while Netflix played at 20:30, no Netflix at all at 20:43; both
    went to Claude). Pause: nothing of it listed playing, but its tab makes sound -> its
    own key on its tab (fast_media). Play: its tab makes sound -> "already playing" (the
    play flow would have pressed a toggle); nothing of Netflix listed -> its own open /
    resume flow (media, tools._media). None: the session way below decides."""
    if lane == "pause":
        if mine or site not in state.sounding():
            return None
        return "fast_media", {"app": site, "action": "pause"}
    if site in state.sounding():
        return "fast_media", {"app": site, "action": "play"}
    if site == "netflix" and not any(s.site == site for s in state.sessions):
        return "media", {"action": "play", "app": "netflix"}
    return None


# ---- "open X in a new tab" (design note: "when I asked it to open it on a new
# tab, it took so long doing so many weird steps": Claude sent it to the screen agent,
# ~30 s and paid). Any web app Jarvis opens by name (tools.WEB_APPS, rule 22), its address
# in a new Brave tab, no model.
_NEW = r"(?:new|fresh|separate|different|another|other)"
_NEW_TAB = [
    re.compile(r"^(?:open|launch|load|start|pull up|bring up|go to|put|show)(?: up)? "
               rf"(?P<site>.+?) (?:in|on|into|onto|with|as|at) (?:a |an |another |one more "
               rf"|the )?{_NEW}(?: browser)? tab$"),
    re.compile(rf"^(?:open |start |make |create )?(?:a |an |another )?{_NEW} (?:browser )?"
               r"tab (?:with|for|of|on|to|and open|and go to|and load|and show) "
               r"(?P<site>.+)$"),
    re.compile(r"^(?:open )?(?P<site>.+?) (?:ko )?(?:naye|nayi|naya|new|nai) tab "
               r"(?:me|mein|main|mai|par|pe) (?:kholo|khol do|khol de|open karo|open kar do|"
               r"chalao|chala do|lagao)$"),
]
_SITE_WORDS = re.compile(r"^(?:the|my)\s+|\s+(?:app|website|web site|site|web|page|"
                         r"home ?page)$")


def new_tab(text: str | None) -> str | None:
    """The web app's name when the words ask to open it in a new tab ("open Prime Video
    on a new tab", "open a new tab with Gmail", "YouTube naye tab mein kholo"), else
    None. The name must be one Jarvis opens exactly (tools.WEB_APPS or his email),
    never a guess ("open the Prime Video trailer in a new tab" is no web app)."""
    t = collapse(re.sub(r"\s+jarvis$", "", normalize(text or "")).strip())
    if not t or len(t) > 80:
        return None
    m = next((m for m in (rx.match(t) for rx in _NEW_TAB) if m), None)
    if m is None:
        return None
    words = m["site"].strip()
    for _ in range(3):
        words = _SITE_WORDS.sub("", words).strip()
    try:
        from .tools import _MAIL_WORDS, WEB_APPS
    except Exception:
        return None
    key = " ".join(re.findall(r"[a-z0-9.]+", words))
    if key in _MAIL_WORDS or any(key in names for names, _ in WEB_APPS):
        return key
    return None


def _new_tab_hit(text: str, alt: str | None) -> tuple[str, dict] | None:
    """("new_tab", {"site": name}) when both hearings ask for the same web app in a new
    tab (or the second is a close hearing of the first: one misheard word)."""
    key = new_tab(text)
    if key is None:
        return None
    if alt and alt.strip():
        other = new_tab(alt)
        if other is None:
            try:
                from .extras import close_hearings
                if not close_hearings(text, alt):
                    return None
            except Exception:
                return None
        elif _web_label(other) != _web_label(key):
            return None
    return "new_tab", {"site": key}


def _web_label(key: str) -> str | None:
    try:
        from .tools import web_app
        site = web_app(key, getattr(_TOOLS, "cfg", None))
    except Exception:
        return None
    return site[0] if site else None


def decide(text: str, alt: str | None = None, state: State | None = None) \
        -> tuple[str, dict] | None:
    """The action for a clear basic request with a clear target, else None (Claude
    decides). alt: the second hearing, see _heard."""
    t0 = time.perf_counter()
    from .brain import taught_first
    if taught_first(text, alt):
        LAST.clear()
        LAST.update(lane=None, hit=None, snapshot_ms=getattr(state, "taken_ms", None),
                    decide_ms=round((time.perf_counter() - t0) * 1000, 2))
        log.info("fastlane: %r is in a rule he taught: Claude, who reads it", text)
        return None
    from .turn import one_sided
    tab = None if one_sided(text, alt) else _new_tab_hit(text, alt)
    if tab is not None:
        LAST.clear()
        LAST.update(lane="new_tab", hit=list(tab), snapshot_ms=getattr(state, "taken_ms", None),
                    decide_ms=round((time.perf_counter() - t0) * 1000, 2))
        log.info("fastlane: %r -> %s (fast; decide %.2f ms)", text, tab, LAST["decide_ms"])
        return tab
    from . import passwords
    if not passwords.CONTROL_ON:                 # control mode is on: maybe no wake word
        text, alt = (h and _SOME_MUSIC.sub("play the music", h) for h in (text, alt))
    req = parse(text)
    out = None
    why = ""
    if alt and alt.strip():
        both = _heard(text, alt)
        if both is None and req is not None:
            why = "the second hearing says something else"
        req = both or req
    if req is None:
        why = "no basic request"
    elif why:
        pass
    elif state is None:
        why = "no state"
    else:
        if req.lane == "play" and req.kind == "music" and any(
                _ANY_MUSIC.match(_clean(h)) for h in (text, alt) if h):
            req = replace(req, kind="any music")
        out = _route(req, state)
        why = "" if out else "target unclear"
    LAST.clear()
    LAST.update(lane=req.lane if req else None, hit=list(out) if out else None,
                snapshot_ms=getattr(state, "taken_ms", None),
                decide_ms=round((time.perf_counter() - t0) * 1000, 2))
    if getattr(state, "tabs_ms", None) is not None:
        LAST["tabs_ms"] = state.tabs_ms             # Brave's tabs were read for this one
    if req is not None:
        log.info("fastlane: %r -> %s (%s; decide %.2f ms, snapshot %s ms%s)", text,
                 out, why or "fast", LAST["decide_ms"], LAST["snapshot_ms"],
                 f", tabs {LAST['tabs_ms']} ms" if "tabs_ms" in LAST else "")
    return out


# ---- the plan for fast_media ----------------------------------------------------------

_LABELS = {"pause": "Pause", "play": "Play", "next": "Next", "previous": "Previous"}


def _find_sessions(app: str, title: str | None):
    """(media sessions object, that player's sessions now), the exact title first."""
    from . import media
    ms = media.shared()
    try:
        brave = [t for _, e, t in _top_windows() if e == whichbrowser.exe()]
    except Exception:
        brave = []
    found = [s for s in ms.sessions() if session_site(s, brave) == app]
    if title:
        exact = [s for s in found if s.title == title]
        found = exact or found
    return ms, found


def plan(name: str, args: dict):
    """The Plan for fast_media {app, action, value, title}: Prime Video / JioHotstar
    keys (control.app_control, checked: front window, its own tab, full screen state)
    and play / pause / next / previous of one player's session. None for other names."""
    if name not in ACTIONS:
        return None
    if name == "new_tab":
        return _new_tab_plan(args)
    from . import tools
    from .control import BadKeys, app_control, app_name, describe
    args = dict(args or {})
    app = str(args.get("app") or "")
    action = str(args.get("action") or "")
    value = args.get("value")
    title = args.get("title") or None
    if app not in SITES and app not in ("spotify", "vlc"):
        raise tools.ToolError(f"I can't control {app or 'that'} from here.")
    shown = NAMES.get(app, app)

    def timed(run):
        def wrapped():
            t0 = time.perf_counter()
            try:
                return run()
            finally:
                log.info("fastlane: %s %s ran in %.0f ms", app, action,
                         (time.perf_counter() - t0) * 1000)
        return wrapped

    if action in KEYS:
        capp = _CONTROL_APP.get(app, app)
        try:
            what = describe(capp, action, value)
        except BadKeys as e:
            raise tools.ToolError(str(e))

        def run_key():
            try:
                return app_control(capp, action, value)
            except (RuntimeError, BadKeys) as e:
                return str(e)
        return tools.Plan(f"{app_name(capp, shown)}  ·  {what}", timed(run_key))

    if action not in _LABELS:
        raise tools.ToolError(f"{shown} can't {action.replace('_', ' ')} from here.")

    def run_session():
        ms, found = _find_sessions(app, title)
        from . import browser, media
        if action == "pause":
            playing = [s for s in found if s.playing]
            if not playing:
                if app in TAB_SITES:
                    # Windows lists none of it playing; its tab in Brave may still make
                    # sound (the list lags Netflix): its own key there, checked.
                    return browser.pause_site_tab(app)
                return f"{shown} isn't playing."
            return media.pause_checked(ms, playing)
        if action == "play":
            if app in TAB_SITES and not any(s.playing for s in found) and \
                    browser.site_sounding(app):
                # Its tab makes sound though Windows says Paused / nothing: it plays, and
                # its play key is a toggle (2026-11-21 20:30).
                return f"{shown} is already playing."
            paused = [s for s in found if s.status == "Paused"]
            if not paused:
                return (f"{shown} is already playing." if any(s.playing for s in found)
                        else f"{shown} has nothing paused.")
            pick = paused[0]
            if not pick.browser:
                return media.play_checked(ms, pick)
            out = browser.play_session(ms, pick)
            if out is None and app in browser.PLAYER_NAMES and \
                    _CFG.get("full_screen_on_resume", True):
                return browser.player_full_screen(app)          # rule 53
            return out
        target = ([s for s in found if s.playing] or found)[:1]
        if not target:
            return f"{shown} isn't open."
        return None if ms.act(action, target[0]) else "That app can't skip from here."
    return tools.Plan(f"{_LABELS[action]}  ·  {shown}", timed(run_session))


def _new_tab_plan(args: dict):
    """new_tab {site}: that web app's address (tools.web_app: his Outlook account, his
    default email) in a NEW Brave tab, Brave brought up and checked (browser.open_page
    with no title: no tab is reused). Nothing typed, nothing clicked."""
    from . import browser, tools
    words = str((args or {}).get("site") or "").strip()
    cfg = getattr(_TOOLS, "cfg", None)
    site = tools.web_app(words, cfg) if words else None
    if site is None:
        raise tools.ToolError(f"I don't know a website called {words or 'that'}.")
    label, url, _ = site
    path = (((cfg or {}).get("general") or {}).get("browser") or _CFG.get("browser") or "")

    def run():
        t0 = time.perf_counter()
        browser.open_page(str(path), url)
        log.info("fastlane: %s opened in a new tab in %.0f ms", label,
                 (time.perf_counter() - t0) * 1000)
        return None
    return tools.Plan(f"Opening {label}  ·  new tab", run)


# ---- the commands page ----------------------------------------------------------------

COMMANDS = [
    {"bucket": "videos", "action": "media",
     "say": ["pause", "pause Netflix", "resume the video", "play Prime Video",
             "Hotstar pause"],
     "does": "Pauses or plays the video that's on, with no wait for the AI.",
     "notes": ["fast when one thing plays or you name the app",
               "Netflix, Prime Video, JioHotstar, YouTube, VLC", "Hindi works: video roko"]},
    {"bucket": "videos", "action": "fast_media",
     "say": ["pause Prime Video", "Hotstar full screen", "skip 10 seconds on Prime",
             "mute Hotstar"],
     "does": "Prime Video and JioHotstar in Brave: play, pause, full screen, skip and mute "
             "with their own keys, checked on their own tab.",
     "notes": ["fast when one thing plays or you name the app",
               "pause works even when Windows doesn't list it playing"]},
    {"bucket": "web", "action": "new_tab",
     "say": ["open Prime Video in a new tab", "open YouTube on a new tab",
             "open a new tab with Gmail", "WhatsApp naye tab mein kholo"],
     "does": "Opens that website in a new Brave tab straight away, with no wait for the AI.",
     "notes": ["any website Jarvis opens by name", "Hindi works"]},
    {"bucket": "videos", "action": "app_control",
     "say": ["full screen", "Prime Video full screen", "exit full screen",
             "skip 30 seconds", "rewind 10 seconds"],
     "does": "Full screen and seeking with the player's own keys.",
     "notes": ["full screen is never pressed twice", "works on the player in front"]},
    {"bucket": "videos", "action": "next_episode",
     "say": ["next episode", "play the next episode on Netflix", "agla episode chalao"],
     "does": "Netflix's next episode, or the next file from your drives in VLC.",
     "notes": ["Prime Video and JioHotstar: the AI does it on screen"]},
    {"bucket": "videos", "action": "volume",
     "say": ["YouTube volume 40", "turn Netflix down", "Hotstar volume up",
             "mute YouTube"],
     "does": "That player's own volume; with no app named, the PC's volume.",
     "notes": ["Hindi works: awaaz kam karo"]},
    {"bucket": "music", "action": "media",
     "say": ["next song", "previous song", "pause the music", "resume Spotify",
             "Spotify volume to 30"],
     "does": "Spotify's basic controls, with no wait for the AI.",
     "notes": ["fast when one thing plays or you name Spotify",
               "Hindi works: agla gaana chalao"]},
]
