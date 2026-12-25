"""Which site a Brave tab, window or media session is (design note: "Just now I
asked it to open Prime Video, and it firstly went to a YouTube video that had Prime
Video written on it, but that was not the main part of the title").

One place decides it, the same way everywhere:
  - from the address when it is known (netflix.com, primevideo.com, hotstar.com, ...);
  - else from the title in the site's OWN shape: a YouTube tab ends in "- YouTube",
    Netflix's is "Netflix", Prime Video's "Prime Video: <title>" or "... | Prime Video",
    JioHotstar's "... - Watch on JioHotstar". The site's name has to be a whole part of
    the title at its start or end; the END wins ("Invincible | Prime Video - YouTube" is
    YouTube). A title that merely contains "Netflix" somewhere is nothing.
  - a media session (Windows' media list) only by the strict shapes: its title is the
    site's name or starts with it ("Prime Video: The Boys"), and it names no artist
    (YouTube puts the channel there: a YouTube trailer "... | Netflix" is no Netflix).

Pure text, no Windows calls: browser.py reads the tabs, this says what they are.

    of_url("https://www.primevideo.com/detail/0ABC")      -> "prime"
    of_title("Prime Video: The Boys - Audio playing")     -> "prime"
    of_title("Invincible | Prime Video - YouTube - Brave") -> "youtube"
    of_session("Netflix", "")                              -> "netflix"
    clean("(2) Sidemen - YouTube - Memory usage - 90 MB")  -> "Sidemen - YouTube"
    audible("x - Audio playing - Memory usage - 90 MB")    -> True
"""
from __future__ import annotations

import re
import unicodedata

from . import whichbrowser
from dataclasses import dataclass

# The players among the sites (the fast lane, control's keys, the media list).
VIDEO = ("youtube", "netflix", "prime", "hotstar", "appletv", "jiocinema")
NAMES = {"youtube": "YouTube", "netflix": "Netflix", "prime": "Prime Video",
         "hotstar": "JioHotstar", "appletv": "Apple TV", "jiocinema": "JioCinema"}
# jarvis.media's Session.site words for the sites it knows (kept as they were).
SESSION_WORDS = {"netflix": "netflix", "prime": "prime video", "hotstar": "hotstar",
                 "jiocinema": "jiocinema"}


@dataclass(frozen=True)
class Site:
    key: str
    name: str                 # regex: the site's name as a whole part of a title
    url: str                  # regex: the address after "https://", from its start
    tail: str | None = None   # regex: another way its titles end ("Watch on JioHotstar")
    start: bool = True        # may its name start a title ("Prime Video: The Boys")?


_TLD = r"(?:in|com|co\.uk|de|ca|com\.au|co\.jp|fr|it|es|ae|sg|nl)"
_HOST_END = r"(?=[/?#:]|$)"
_HOTSTAR = r"(?:Jio ?[Hh]otstar|Disney\+ ?Hotstar|Hotstar)"

# Order matters only for addresses (the first match wins): Prime Video before Amazon's
# shop, Maps before Google, Instagram's messages before Instagram, Docs / Sheets by path.
SITES: tuple[Site, ...] = (
    Site("youtube", r"YouTube", r"(?:www\.|m\.|music\.)?(?:youtube\.com|youtu\.be)" + _HOST_END,
         start=False),
    Site("netflix", r"Netflix(?: India| Official Site)?", r"(?:www\.)?netflix\.com" + _HOST_END),
    Site("prime", r"(?:Amazon )?Prime Video",
         r"(?:www\.)?(?:primevideo\.com" + _HOST_END + r"|amazon\." + _TLD +
         r"/(?:[^?#]*/)?gp/video/)"),
    Site("hotstar", _HOTSTAR, r"(?:www\.)?(?:jio)?hotstar\.com" + _HOST_END,
         tail=r"\b(?:on|at) " + _HOTSTAR + r"$"),
    Site("jiocinema", r"Jio ?Cinema", r"(?:www\.)?jiocinema\.com" + _HOST_END),
    Site("appletv", r"Apple TV\+?", r"tv\.apple\.com" + _HOST_END),
    Site("whatsapp", r"WhatsApp(?: Web)?", r"web\.whatsapp\.com" + _HOST_END),
    Site("gmail", r"Gmail", r"mail\.google\.com" + _HOST_END),
    Site("chatgpt", r"ChatGPT", r"(?:chatgpt\.com|chat\.openai\.com)" + _HOST_END),
    Site("claude", r"Claude", r"(?:www\.)?claude\.ai" + _HOST_END),
    Site("perplexity", r"Perplexity", r"(?:www\.)?perplexity\.ai" + _HOST_END),
    Site("gemini", r"(?:Google )?Gemini", r"gemini\.google\.com" + _HOST_END),
    Site("behance", r"Behance", r"(?:www\.)?behance\.net" + _HOST_END),
    Site("amazon", r"Amazon(?:\." + _TLD + r")?", r"(?:www\.)?amazon\." + _TLD + _HOST_END),
    Site("flipkart", r"Flipkart(?:\.com)?", r"(?:www\.)?flipkart\.com" + _HOST_END),
    Site("tasks", r"(?:Google )?Tasks", r"tasks\.google\.com" + _HOST_END),
    Site("calendar", r"(?:Google )?Calendar", r"calendar\.google\.com" + _HOST_END),
    Site("drive", r"Google Drive", r"drive\.google\.com" + _HOST_END),
    Site("docs", r"Google Docs", r"docs\.google\.com/document"),
    Site("sheets", r"(?:Google )?Sheets", r"(?:docs\.google\.com/spreadsheets|"
                                          r"sheets\.google\.com" + _HOST_END + ")"),
    Site("instagram_dm", r"Direct", r"(?:www\.)?instagram\.com/direct\b", start=False),
    Site("instagram", r"Instagram", r"(?:www\.)?instagram\.com" + _HOST_END),
    Site("telegram", r"Telegram(?: Web(?: [AKZ])?)?", r"web\.telegram\.org" + _HOST_END),
    Site("discord", r"Discord", r"(?:www\.)?discord\.com" + _HOST_END),
    Site("slack", r"Slack", r"(?:app\.)?slack\.com" + _HOST_END),
    Site("teams", r"(?:Microsoft )?Teams", r"teams\.(?:microsoft|live)\.com" + _HOST_END),
    Site("linkedin", r"LinkedIn", r"(?:www\.)?linkedin\.com" + _HOST_END),
    Site("x", r"X|Twitter", r"(?:www\.|mobile\.)?(?:x|twitter)\.com" + _HOST_END, start=False),
    Site("reddit", r"Reddit|r/\w+(?: on Reddit)?", r"(?:www\.|old\.)?reddit\.com" + _HOST_END),
    Site("maps", r"Google Maps", r"(?:maps\.google\.com" + _HOST_END + r"|(?:www\.)?google\."
                                 r"(?:com|co\.in)/maps)"),
    Site("google", r"Google(?: Search)?",
         r"(?:www\.)?google\.(?:com|co\.in)(?:/(?:search|webhp)?(?=[?#]|$)|[?#]|$)"),
    Site("notion", r"Notion", r"(?:www\.)?notion\.(?:so|site)" + _HOST_END),
    Site("figma", r"Figma", r"(?:www\.)?figma\.com" + _HOST_END),
    Site("canva", r"Canva", r"(?:www\.)?canva\.com" + _HOST_END),
    Site("outlook", r"Outlook(?: Web)?", r"outlook\.(?:office|office365|live)\.com" + _HOST_END),
)
BY_KEY = {s.key: s for s in SITES}
# Names as the sites write them (case counts: "netflix" in a sentence is no title shape).
_NAME = {s.key: re.compile(rf"(?:{s.name})") for s in SITES}
_URL = [(s.key, re.compile(s.url, re.I)) for s in SITES]
_TAILS = [(s.key, re.compile(s.tail)) for s in SITES if s.tail]

# What sites put between a page's own title and their name: " - ", " | ", a middle dot, a
# bullet, an en or em dash, " / " (X), " :: " (Behance), ": " ("Prime Video: The Boys").
_SEP = re.compile(r"\s+[-|\u2013\u2014\u00b7\u2022/]\s+|\s*::\s*|\s+:\s+|(?<=\w):\s+")

# What Brave adds to a tab's name or a window's title, at the end.
_BRAVE_TAIL = re.compile(
    r"\s+-\s+(?:Audio playing|Playing audio|Audio muted|Tab muted|Muted|"
    r"Memory usage\s*-\s*[\d.,]+\s*[KMGT]?B|Network error|Crashed|Pinned|"
    r"Brave(?: Beta| Nightly)?)\s*$", re.I)
_GROUP = re.compile(r"\s+-\s+Part of group\b.*$", re.I)
_COUNT = re.compile(r"^\(\d+\+?\)\s*")          # "(3) " unread counts (YouTube, WhatsApp)
_AUDIBLE = re.compile(r"\s-\s(?:Audio playing|Playing audio)\b", re.I)


def plain(text: str | None) -> str:
    """Lower case, accents off Latin letters ("Beyonc\u00e9" = "beyonce"); other scripts stay
    as they are (a Hindi vowel sign is part of its word)."""
    t = unicodedata.normalize("NFKD", text or "")
    return unicodedata.normalize("NFC", re.sub("[\u0300-\u036f]", "", t)).lower()


def clean(title: str | None) -> str:
    """A tab's or window's own title, without what Brave adds ("- Audio playing",
    "- Memory usage - 90 MB", "- Part of group Yt", "- Brave") or an unread count."""
    t = whichbrowser.bare(title).strip()       # another browser's own ending; Brave's below
    for _ in range(8):
        t2 = _GROUP.sub("", _BRAVE_TAIL.sub("", t)).strip()
        if t2 == t:
            break
        t = t2
    return _COUNT.sub("", t).strip()


def audible(name: str | None) -> bool:
    """Brave marks a tab that makes sound ("... - Audio playing"; it stays ~2 s after the
    sound stops)."""
    return bool(_AUDIBLE.search(name or ""))


def _parts(title: str) -> list[str]:
    return [p.strip() for p in _SEP.split(title) if p and p.strip()]


def _named(part: str) -> str | None:
    for s in SITES:
        if _NAME[s.key].fullmatch(part):
            return s.key
    return None


def _judge(t: str, start: bool = True) -> str | None:
    """The site of a cleaned title: its end first (a whole part, or a site's own ending),
    then its start."""
    parts = _parts(t)
    if not parts:
        return None
    site = _named(parts[-1])
    if site is not None:
        return site
    for key, rx in _TAILS:
        if rx.search(t):
            return key
    if start and len(parts) > 1:
        site = _named(parts[0])
        if site is not None and BY_KEY[site].start:
            return site
    return None


def of_title(title: str | None, among=None) -> str | None:
    """The site a Brave tab name or window title says it is, by the site's own title shape;
    None when it says none. among: only these sites count (a title of another site is
    None, never the next best)."""
    site = _judge(clean(title))
    if among is not None and site not in among:
        return None
    return site


def of_url(url: str | None, among=None) -> str | None:
    """The site of an address ("netflix.com/watch/8123", "https://www.primevideo.com/...")."""
    u = re.sub(r"^[a-z][a-z0-9+.-]*://", "", (url or "").strip(), flags=re.I)
    if not u:
        return None
    site = next((key for key, rx in _URL if rx.match(u)), None)
    if among is not None and site not in among:
        return None
    return site


def of_session(title: str | None, artist: str | None = "", among=VIDEO) -> str | None:
    """The site of a browser's media session by the strict shapes only: the title is the
    site's name ("Netflix"), or starts with it ("Prime Video: The Boys: Episode 3"), or
    ends with it, and the session names no artist (YouTube's sessions carry the channel:
    a trailer "Squid Game | Netflix" by the channel "Netflix" is YouTube)."""
    if (artist or "").strip():
        return None
    t = (title or "").strip()
    if not t:
        return None
    site = _judge(t)
    if site is None or (among is not None and site not in among):
        return None
    return site


def whole_name(text: str | None) -> str | None:
    """The site whose name the whole text is ("Netflix", "JioHotstar"), else None."""
    return _named(clean(text)) if text else None


def of_page(url: str | None = None, title: str | None = None, among=None) -> str | None:
    """The address when it is known, else the title."""
    site = of_url(url, among) if url else None
    return site if site is not None else of_title(title, among)


def name(site: str | None) -> str:
    """How the box names a site ("Prime Video")."""
    return NAMES.get(site or "", (site or "").replace("_", " ").title())
