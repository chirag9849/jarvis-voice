"""Media extras (owner item 10, 2026-11-20): "what song is this", Jarvis's own later list,
"like this video / song" (after "allowed, allowed") and "continue what I was watching".

- song_id: the title and artist each app reports to Windows' media sessions (free). No
  paid song recognition (no AudD key): nothing reported means NO_NAME.
- later: data/later.json, Jarvis's OWN list (never YouTube's Watch Later): the YouTube /
  Netflix / Prime Video / JioHotstar page in front, or the Spotify track playing. Listed,
  played by number (a page through browser.open_page / Tools._browse_how, a track through
  spotify.play) and removed by number.
- like: rule 6's easier tier. Always a tools.Confirm first, bound to the window and page
  (or the track) it was asked about; on "allowed, allowed": YouTube through
  jarvis.labels.click_named("like") (tools.Failed when that isn't there, so the app's
  second try / screen agent takes it), Spotify through its now-playing bar's own "Add to
  Liked Songs" button (UI Automation Invoke: no key at all, so never an Alt key, see
  "Don't send an Alt key to Spotify" in the author's private notes). Already liked: said, nothing
  pressed (a second press would unlike).
- continue_watching: a paused video session is played again (browser.play_session);
  otherwise the last video page or file from jarvis.history is opened again, and
  YouTube / Netflix go full screen (a design rule).
"""
from __future__ import annotations

import json
import logging
import re
import threading
import time
from pathlib import Path

from jarvis.config import DATA_DIR

from . import timing, whichbrowser

log = logging.getLogger("jarvis")

FILE = DATA_DIR / "later.json"
ACTIONS = frozenset({"song_id", "later", "like", "continue_watching"})
DEFAULTS = {"enabled": True, "later_max": 100}

NO_NAME = "Nothing tells me the song's name. I can't recognise songs by sound."
OFF = "Media extras are off."

_cfg: dict = dict(DEFAULTS)
_on = False
_ex: dict = {}
_tools = None
_lock = threading.Lock()


def enable(cfg: dict | None = None, tools=None, **fakes) -> None:
    """Turn it on (app._startup). tools: the app's Tools (Brave path, file opening).
    fakes (tests): sessions(), front(), url(hwnd), open_url(url, title),
    spotify_play(query), yt_like(hwnd), yt_liked(hwnd), spotify_like(),
    full_screen(site), play_session(session), last_watched(when), clock()."""
    global _cfg, _on, _ex, _tools
    _cfg = dict(DEFAULTS, **(cfg or {}))
    _on = bool(_cfg.get("enabled", True))
    _ex = dict(fakes)
    _tools = tools


def disable() -> None:
    global _cfg, _on, _ex, _tools
    _cfg, _on, _ex, _tools = dict(DEFAULTS), False, {}, None


def enabled() -> bool:
    return _on


def _x(name: str):
    return _ex.get(name) or globals()["_real_" + name]


# ---- the world (each a stand-in in tests) --------------------------------------------------

def _real_clock() -> float:
    return time.time()


def _real_sessions() -> list:
    from .media import shared
    return shared().sessions()


def _real_front() -> dict | None:
    from .history import _real_front as front
    return front()


def _real_url(hwnd: int) -> str:
    from .history import _real_url as url
    return url(hwnd)


def _real_open_url(url: str, title: str | None = None):
    full = url if re.match(r"^[a-z][a-z0-9+.-]*:", url, re.I) else "https://" + url
    if _tools is not None:
        return _tools._browse_how(full, title or None)
    from .browser import open_page
    from .config import DEFAULTS as CFG
    return open_page(whichbrowser.path() or CFG["general"]["browser"], full, title or None)


def _real_spotify_play(query: str):
    from . import spotify
    return spotify.play(query, "track")


def _real_yt_like(hwnd: int):
    """jarvis.labels (another helper's module): click the page's own "like" control."""
    try:
        from . import labels
    except Exception:
        return None
    fn = getattr(labels, "click_named", None)
    if fn is None:
        return None
    try:
        return fn("like", hwnd=hwnd)
    except TypeError:
        return fn("like")


def _real_yt_liked(hwnd: int) -> bool | None:
    """Is the video already liked? YouTube's like button ("like this video along with N
    other people") is a toggle. None when it can't be read."""
    try:
        import uiautomation as auto
        win = auto.ControlFromHandle(hwnd)
        b = win.ButtonControl(searchDepth=40, RegexName=r"(?i)^like this video")
        if not b.Exists(1.0, 0.2):
            return None
        return int(b.GetTogglePattern().ToggleState) == 1
    except Exception:
        return None


SPOTIFY_ADD = "Add to Liked Songs"
SPOTIFY_SAVED = "Add to playlist"       # the same button once the track is liked


def _real_spotify_like() -> str:
    """'liked' / 'already' / 'no_spotify' / 'no_button'. The now-playing bar's own button
    through UI Automation Invoke: no key press, no mouse, no focus change."""
    import uiautomation as auto
    from .spotify import _spotify_window
    win = _spotify_window()
    if win is None:
        return "no_spotify"
    bar = None
    for c, _ in auto.WalkControl(win, maxDepth=16):
        if (c.Name or "") == "Now playing bar":
            bar = c
            break
    if bar is None:
        return "no_button"

    def button():
        for c, _ in auto.WalkControl(bar, maxDepth=4):
            if c.ControlTypeName == "ButtonControl" and c.Name in (SPOTIFY_ADD, SPOTIFY_SAVED):
                return c
        return None
    b = button()
    if b is None:
        return "no_button"
    if b.Name == SPOTIFY_SAVED:
        return "already"
    timing.effect()
    b.GetInvokePattern().Invoke()
    time.sleep(0.6)
    b = button()
    return "liked" if b is not None and b.Name == SPOTIFY_SAVED else "unsure"


def _real_full_screen(site: str):
    from . import browser
    if site == "youtube":
        return browser.youtube_full_screen()
    if site == "netflix":
        return browser.netflix_full_screen()
    return None


def _real_play_session(s):
    from . import browser
    from .media import shared
    return browser.play_session(shared(), s)


def _real_last_watched(when: str = ""):
    from . import history
    if not history.enabled():
        return None
    return history.last_watched(when=when)


# ---- pages ---------------------------------------------------------------------------------

_SITES = [
    ("youtube", re.compile(r"^(?:https?://)?(?:www\.|m\.)?(?:youtube\.com|youtu\.be)/", re.I)),
    ("netflix", re.compile(r"^(?:https?://)?(?:www\.)?netflix\.com/", re.I)),
    ("prime", re.compile(r"^(?:https?://)?(?:www\.)?(?:primevideo\.com|amazon\.[a-z.]+/"
                         r"(?:gp/video|.*/dp/))", re.I)),
    ("hotstar", re.compile(r"^(?:https?://)?(?:www\.)?(?:hotstar\.com|jiohotstar\.com)/", re.I)),
]
SITE_NAMES = {"youtube": "YouTube", "netflix": "Netflix", "prime": "Prime Video",
              "hotstar": "JioHotstar"}
# Pages that are a list or a menu, not one thing to come back to.
_NOT_ONE = re.compile(r"(?:youtube\.com/?(?:$|\?|feed/|results)|netflix\.com/(?:[a-z-]+/)?"
                      r"(?:browse|search|login|account|profiles)|/(?:account|settings|"
                      r"signin|login)\b)", re.I)
_WATCH = {"youtube": re.compile(r"youtube\.com/(?:watch|shorts/)|youtu\.be/", re.I),
          "netflix": re.compile(r"netflix\.com/(?:[a-z-]+/)?watch/", re.I)}


def site_of(url: str) -> str:
    return next((name for name, rx in _SITES if rx.search(url or "")), "")


def page_title(title: str) -> str:
    from .history import clean_title
    t = clean_title(title)
    return re.sub(r"\s+-\s+(?:YouTube|Netflix|Prime Video|JioHotstar|Disney\+ Hotstar)$",
                  "", t).strip() or t


def front_page() -> dict | None:
    """The video site page in front: {hwnd, url, title, site}, else None."""
    f = _x("front")()
    if not f or (f.get("exe") or "").lower() != whichbrowser.exe():
        return None
    url = _x("url")(f.get("hwnd")) or ""
    site = site_of(url)
    if not site:
        return None
    return {"hwnd": f.get("hwnd"), "url": url, "title": page_title(f.get("title", "")),
            "site": site}


def _spotify(sessions) -> object | None:
    sp = [s for s in sessions if "spotify" in str(getattr(s, "app", "")).lower()
          and getattr(s, "title", "")]
    return next((s for s in sp if s.status == "Playing"), sp[0] if sp else None)


def _sessions() -> list:
    try:
        return list(_x("sessions")())
    except Exception as e:
        log.info("mediaextra: media sessions failed (%s)", e)
        return []


# ---- song_id -----------------------------------------------------------------------------

def song_now() -> str:
    ss = [s for s in _sessions() if getattr(s, "title", "")]
    playing = [s for s in ss if s.status == "Playing"]
    use = playing or [s for s in ss if s.status == "Paused"]
    if not use:
        return NO_NAME

    def one(s) -> str:
        app = s.label().split(" (")[0].split(" in ")[-1] if hasattr(s, "label") else s.app
        if getattr(s, "browser", False):
            where = s.site.title() if s.site else "YouTube"
            app = f"{where} in {app}"
        return f"{s.title}" + (f" by {s.artist}" if s.artist else "") + f" ({app})"
    lead = "" if playing else "Nothing is playing. Paused: "
    return lead + "; ".join(one(s) for s in use) + "."


# ---- the later list --------------------------------------------------------------------------

def load() -> list[dict]:
    with _lock:
        try:
            d = json.loads(FILE.read_text(encoding="utf-8"))
        except Exception:
            return []
    items = d.get("items", []) if isinstance(d, dict) else []
    return [i for i in items if isinstance(i, dict) and i.get("title")]


def _save(items: list[dict]) -> None:
    with _lock:
        FILE.parent.mkdir(parents=True, exist_ok=True)
        tmp = FILE.with_suffix(".json.tmp")
        tmp.write_text(json.dumps({"items": items}, ensure_ascii=False, indent=1),
                       encoding="utf-8")
        tmp.replace(FILE)


def _name(i: dict) -> str:
    if i.get("kind") == "track":
        return f"{i['title']}" + (f" by {i['artist']}" if i.get("artist") else "") + \
            " (Spotify)"
    return f"{i['title']} ({SITE_NAMES.get(i.get('site', ''), whichbrowser.text('Brave'))})"


def what_to_save() -> dict | None:
    page = front_page()
    if page and not _NOT_ONE.search(page["url"]) and page["title"]:
        return {"kind": "page", "title": page["title"], "url": page["url"],
                "site": page["site"]}
    f = _x("front")() or {}
    s = _spotify(_sessions())
    if s is not None and (s.status == "Playing" or "spotify" in
                          (f.get("exe") or "").lower()):
        return {"kind": "track", "title": s.title, "artist": s.artist}
    return None


def later_add() -> str:
    item = what_to_save()
    if item is None:
        return "Nothing to save. Open a video or play a song first."
    items = load()
    for n, i in enumerate(items, 1):
        same = (i.get("url") and i.get("url") == item.get("url")) or (
            i.get("kind") == "track" == item["kind"] and
            i.get("title", "").lower() == item["title"].lower() and
            i.get("artist", "").lower() == item.get("artist", "").lower())
        if same:
            return f"It's already on your later list, number {n}."
    item["added"] = round(_x("clock")(), 1)
    items.append(item)
    items = items[-int(_cfg.get("later_max", 100)):]
    _save(items)
    return f"Saved for later, number {len(items)}: {_name(item)}."


def later_list() -> str:
    items = load()
    if not items:
        return "Your later list is empty."
    return "Later list: " + "; ".join(f"{n}. {_name(i)}" for n, i in enumerate(items, 1)) + "."


def _index(items: list, n: int) -> int | None:
    if not items:
        return None
    i = len(items) - 1 if n == -1 else n - 1
    return i if 0 <= i < len(items) else None


def later_play(n: int):
    from jarvis import tools
    items = load()
    i = _index(items, n)
    if i is None:
        return "Your later list is empty." if not items else \
            f"Your later list has {len(items)} item{'s' if len(items) != 1 else ''}."
    item = items[i]
    if item.get("kind") == "track":
        q = f"{item['title']} {item.get('artist', '')}".strip()
        try:
            _x("spotify_play")(q)
        except Exception as e:
            return tools.Failed(f"I couldn't play {item['title']} on Spotify.",
                                [f"spotify.play({q!r}) failed: {e}"])
        return f"Playing {_name(item)}."
    _x("open_url")(item["url"], item["title"])
    note = _watch_full_screen(item["url"], item.get("site", ""))
    return note or f"Opened {_name(item)}."


def _watch_full_screen(url: str, site: str):
    """Rule 53: a video Jarvis starts goes full screen (YouTube / Netflix watch pages)."""
    if site in _WATCH and _WATCH[site].search(url):
        try:
            return _x("full_screen")(site)
        except Exception:
            log.debug("full screen failed", exc_info=True)
    return None


def later_remove(n: int) -> str:
    items = load()
    i = _index(items, n)
    if i is None:
        return "Your later list is empty." if not items else \
            f"Your later list has {len(items)} item{'s' if len(items) != 1 else ''}."
    gone = items.pop(i)
    _save(items)
    return f"Removed {_name(gone)} from your later list."


def later_clear() -> str:
    n = len(load())
    _save([])
    return f"Cleared your later list ({n} item{'s' if n != 1 else ''})." if n else \
        "Your later list was already empty."


# ---- like ----------------------------------------------------------------------------------

def like_plan_run(target: str = ""):
    """The Confirm for "like this video / song", bound to what's in front now."""
    from jarvis import tools
    page = front_page()
    want_video = target == "video" or (not target and page and page["site"] == "youtube")
    if want_video:
        if not page or page["site"] != "youtube" or not _WATCH["youtube"].search(page["url"]):
            return "No YouTube video is in front."
        hwnd, url, title = page["hwnd"], page["url"], page["title"]

        def resume():
            now = _x("front")() or {}
            if now.get("hwnd") != hwnd or (_x("url")(hwnd) or "") != url:
                return "The page changed, so I didn't like anything."
            if _x("yt_liked")(hwnd) is True:
                return "You already like this video."
            try:
                out = _x("yt_like")(hwnd)
            except Exception as e:
                out = None
                log.info("like: labels failed (%s)", e)
            if out is None or out is False:
                return tools.Failed("I couldn't press like on the video.",
                                    ["jarvis.labels.click_named('like') missing or failed "
                                     f"on {url}"])
            return out if isinstance(out, str) else f"Liked {title}."
        return tools.Confirm(f"Like this YouTube video, {title}? Say 'allowed, allowed'.",
                             resume, "like")
    s = _spotify(_sessions())
    if s is None:
        return "Nothing is playing on Spotify."
    key = (s.title, s.artist)

    def resume_song():
        now = _spotify(_sessions())
        if now is None or (now.title, now.artist) != key:
            return "The song changed, so I didn't like anything."
        try:
            got = _x("spotify_like")()
        except Exception as e:
            got = f"error {e}"
        if got == "liked":
            return f"Added {s.title} to your Liked Songs."
        if got == "already":
            return f"{s.title} is already in your Liked Songs."
        if got == "unsure":
            return f"I pressed like on {s.title}, but couldn't check it."
        return tools.Failed("I couldn't find Spotify's like button.",
                            [f"Spotify now-playing bar 'Add to Liked Songs': {got}"])
    what = f"{s.title}" + (f" by {s.artist}" if s.artist else "")
    return tools.Confirm(f"Like {what} on Spotify? Say 'allowed, allowed'.", resume_song,
                         "like")


# ---- continue watching -----------------------------------------------------------------------

def continue_watching(when: str = ""):
    from jarvis import tools
    if not when:
        paused = [s for s in _sessions() if s.status == "Paused" and s.title and
                  "spotify" not in s.app.lower() and (getattr(s, "browser", False) or
                                                       "vlc" in s.app.lower())]
        if paused:
            s = paused[0]
            out = _x("play_session")(s)
            return out if isinstance(out, str) else f"Playing {s.label()} again."
    c = _x("last_watched")(when)
    if not c:
        return tools.Failed("I don't remember a video you were watching" +
                            (f" {when}." if when else "."),
                            [f"history.last_watched({when!r}) found none"])
    if c.get("url"):
        site = site_of(c["url"])
        # Netflix's tabs are all called "Netflix": open the episode's own address.
        title = None if site in ("netflix", "prime", "hotstar") else page_title(c["title"])
        _x("open_url")(c["url"], title)
        note = _watch_full_screen(c["url"], site)
        return note or f"Opened {page_title(c['title'])} again."
    if c.get("path"):
        from . import history
        out = history._open_file(c["path"])
        return out if isinstance(out, str) else f"Opened {Path(c['path']).name} again."
    return tools.Failed(f"I know you watched {c['title']}, but not where it was.",
                        [f"history candidate without an address or file: {c['title']!r}"])


# ---- matching -------------------------------------------------------------------------------

_ORD = {"first": 1, "1st": 1, "one": 1, "second": 2, "2nd": 2, "two": 2, "third": 3,
        "3rd": 3, "three": 3, "fourth": 4, "4th": 4, "four": 4, "fifth": 5, "5th": 5,
        "five": 5, "sixth": 6, "six": 6, "seventh": 7, "seven": 7, "eighth": 8, "eight": 8,
        "ninth": 9, "nine": 9, "tenth": 10, "ten": 10, "last": -1, "pehla": 1, "pehli": 1,
        "doosra": 2, "dusra": 2, "teesra": 3, "tisra": 3}
_N = r"(?P<n>first|1st|second|2nd|third|3rd|fourth|4th|fifth|5th|sixth|seventh|eighth|" \
     r"ninth|tenth|last|\d{1,2}|one|two|three|four|five|six|seven|eight|nine|ten)"
_LIST = r"(?:my|the) (?:later list|list for later|watch later list|watch later|later)"
_THIS = r"(?:this|that|it|this one|this video|this song|this track|this show|this page|" \
        r"this episode|this movie|this film)"

_SONG_RX = [re.compile(p) for p in (
    r"^(?:what|which)(?:'s|s| is)? (?:song|track) (?:is (?:this|that|it|playing|on)|"
    r"this is|that is|was (?:that|this|just playing)|am i listening to|is playing|"
    r"is that|is this|'s playing|s playing|'s this|s this|'s that|playing)$",
    r"^(?:what|which)(?:'s|s| is) (?:this|that) (?:song|track)$",
    r"^what(?:'s|s| is) playing(?: (?:right now|on spotify|on youtube))?$",
    r"^what(?:'s|s| is) (?:the )?(?:name of (?:this|the|that) )?(?:song|track)"
    r"(?: (?:playing|that's playing|that is playing|on spotify))?$",
    r"^(?:name|identify|recognise|recognize|tell me) (?:this|the|that) (?:song|track)$",
    r"^(?:tell me )?what song (?:this|that) is$",
    r"^who (?:sings|sang|is singing) (?:this|that)(?: song)?$",
    r"^(?:ye|yeh|ya|yah) (?:kaunsa|kaun sa|konsa|kon sa|kaun) (?:gaana|gana|song) "
    r"(?:hai|he|chal raha hai|baj raha hai)$",
    r"^(?:kaunsa|konsa|kaun sa|kon sa) (?:gaana|gana|song) (?:chal raha hai|baj raha hai|"
    r"hai ye|hai yeh)$",
    r"^(?:is|iss) (?:gaane|gane|song) ka naam kya hai$",
)]

_LATER_RX = [(do, re.compile(p)) for do, p in (
    ("add", rf"^(?:save|add|put|keep) {_THIS}(?: (?:for|to|in|on|into) "
            rf"(?:later|{_LIST}))$"),
    ("add", rf"^(?:save|add|put) {_THIS} to watch later$"),
    ("add", rf"^(?:add|put) (?:it |this |that )?(?:to|on|in) {_LIST}$"),
    ("add", r"^(?:watch|listen to) (?:this|it|this one) later$"),
    ("add", r"^(?:isko|ise|ye|yeh) (?:later list|baad ke liye) (?:mein|me) "
            r"(?:daal do|dal do|daalo|save karo|add karo)$"),
    ("list", rf"^what(?:'s|s| is| are)? (?:on|in) {_LIST}$"),
    ("list", rf"^(?:show|read|tell)(?: me)? {_LIST}$"),
    ("list", r"^what did i save for later$"),
    ("list", r"^what(?:'s|s| is| have i) saved for later$"),
    ("play", rf"^(?:play|open|watch|start|put on) (?:the )?{_N}(?: (?:thing|one|item|"
             rf"video|song|track|show))? (?:on|from|in) {_LIST}$"),
    ("play", rf"^(?:play|open|watch|start|put on) (?:number|item) {_N} (?:on|from|in) "
             rf"{_LIST}$"),
    ("play", rf"^(?:play|open|watch|start) something (?:on|from) {_LIST}$"),
    ("remove", rf"^(?:remove|delete|drop|take|cross|strike) (?:the )?{_N}(?: (?:thing|one|"
               rf"item|video|song|track|show))?(?: off)? (?:from|off|on|of) {_LIST}$"),
    ("remove", rf"^(?:remove|delete|drop) (?:number|item) {_N} (?:from|off) {_LIST}$"),
    ("clear", rf"^(?:clear|empty) {_LIST}$"),
)]

_LIKE_RX = [re.compile(p) for p in (
    r"^(?:like|thumbs up) (?:this|the|that) (?P<t>video|song|track)$",
    r"^give (?:this|the|that) (?P<t>video|song|track) a (?:like|thumbs up)$",
    r"^(?:add|save) (?:this|it|the|that)(?: (?P<t>song|track))? to (?:my )?liked songs$",
    r"^(?:ye|yeh|is|iss) (?P<t>video|gaane|gaana|gane|song) (?:ko )?like (?:karo|kar do|kardo)$",
)]

_CONT_RX = [re.compile(p) for p in (
    r"^(?:continue|resume|keep|carry on|pick up|go back to)(?: watching| with)? "
    r"(?:what|where) i (?:was watching|left off|stopped)(?: (?P<when>last night|yesterday|"
    r"earlier|earlier today|this morning|today))?$",
    r"^(?:continue|resume|start|play|put on)(?: watching)? my (?:show|series|movie|episode|"
    r"video)(?: (?:again|from where i left off))?$",
    r"^(?:continue|resume)(?: watching)? (?:the |my )?(?:show|series|movie|episode|video) "
    r"i was watching(?: (?P<when>last night|yesterday|earlier|earlier today|this morning|"
    r"today))?$",
    r"^(?:continue|resume) watching$",
    r"^(?:jo (?:main|mai) (?:kal raat |kal )?dekh raha tha (?:wo|woh|vo|wahi) "
    r"(?:chalao|lagao|laga do|continue karo)|(?:wahi|wo|woh) chalao jo (?:main|mai) "
    r"(?:kal raat |kal )?dekh raha tha)$",
)]


def _n(word: str) -> int:
    w = word.lower()
    return int(w) if w.isdigit() else _ORD.get(w, 1)


def match(text: str, alt: str | None = None) -> tuple[str, dict] | None:
    from jarvis.commands import normalize
    t = normalize(text)
    if not t:
        return None
    for rx in _SONG_RX:
        if rx.match(t):
            return "song_id", {}
    for do, rx in _LATER_RX:
        m = rx.match(t)
        if m:
            args = {"do": do}
            if "n" in rx.groupindex:
                args["n"] = _n(m.group("n") or "first") if m.group("n") else 1
            elif do == "play":
                args["n"] = 1
            got = ("later", args)
            break
    else:
        got = None
        for rx in _LIKE_RX:
            m = rx.match(t)
            if m:
                tgt = (m.groupdict().get("t") or "song").lower()
                got = ("like", {"target": "video" if tgt == "video" else "song"})
                break
        if got is None:
            for rx in _CONT_RX:
                m = rx.match(t)
                if m:
                    got = ("continue_watching", {"when": (m.groupdict().get("when") or "")})
                    break
    if got is None:
        return None
    # These change something: when the other hearing heard something else, leave it.
    if alt and alt.strip() and got[0] in ("like", "continue_watching") or (
            alt and alt.strip() and got[0] == "later" and got[1]["do"] in
            ("remove", "clear", "play")):
        other = match(alt)
        if other is None or other[0] != got[0]:
            return None
    return got


def asks(text: str) -> tuple[str, dict] | None:
    return match(text)


# ---- the plan -------------------------------------------------------------------------------

def plan(name: str, args: dict | None):
    from jarvis import tools
    if name not in ACTIONS:
        return None
    args = dict(args or {})
    if not _on:
        return tools.Plan("Media extras", lambda: OFF)
    if name == "song_id":
        return tools.Plan("♫  What's playing", song_now)
    if name == "later":
        do = args.get("do", "list")
        n = args.get("n", 1)
        try:
            n = int(n)
        except (TypeError, ValueError):
            raise tools.ToolError("Which number on the later list?")
        if n == 0 or n < -1:
            raise tools.ToolError("Which number on the later list?")
        runs = {"add": later_add, "list": later_list, "play": lambda: later_play(n),
                "remove": lambda: later_remove(n), "clear": later_clear}
        if do not in runs:
            raise tools.ToolError("I didn't get what to do with the later list.")
        return tools.Plan(f"Later list  ·  {do}", runs[do])
    if name == "like":
        target = args.get("target", "")
        if target not in ("", "video", "song"):
            raise tools.ToolError("Like a video or a song?")
        return tools.Plan(f"Like  ·  {target or 'this'}", lambda: like_plan_run(target))
    when = str(args.get("when", "") or "")
    return tools.Plan("▶  Continue watching", lambda: continue_watching(when))


COMMANDS = [
    {"bucket": "music", "action": "song_id",
     "say": ["what song is this", "what's playing", "which song is this",
             "who sings this", "ye kaunsa gaana hai"],
     "does": "Says the title and artist that Spotify, YouTube or a player reports.",
     "notes": ["free, from Windows' media list", "can't recognise a song by sound",
               "works during games", "Hindi works"]},
    {"bucket": "videos", "action": "later",
     "say": ["save this for later", "watch this later", "what's on my later list",
             "play the first thing on my later list", "remove number 2 from my later list"],
     "does": "Jarvis's own later list: the video page in front or the song playing, "
             "listed, played and removed by number.",
     "notes": ["not YouTube's Watch Later", "YouTube, Netflix, Prime Video, JioHotstar, "
               "Spotify"]},
    {"bucket": "videos", "action": "like",
     "say": ["like this video", "like this song", "add this song to my liked songs",
             "ye video like karo"],
     "does": "Likes the YouTube video in front or the Spotify song playing.",
     "notes": ["needs 'allowed, allowed'", "already liked: says so, presses nothing"]},
    {"bucket": "videos", "action": "continue_watching",
     "say": ["continue what I was watching", "resume my show",
             "continue what I was watching last night", "continue watching"],
     "does": "Plays the paused video again, or reopens the last video you watched.",
     "notes": ["uses the history (last 30 days)", "goes full screen"]},
]
