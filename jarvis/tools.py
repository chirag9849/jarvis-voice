"""Everything Jarvis is allowed to do.

This list is the safety boundary. There is deliberately no tool that deletes,
sends, posts, buys, closes unsaved work, shuts down the PC or runs arbitrary
commands. The language model can only pick from these, and its arguments are
checked before anything runs. WhatsApp chats are only ever opened, never
written to.
"""
from __future__ import annotations

import ctypes
import glob
import json
import logging
import os
import re
import subprocess
import threading
import time
import urllib.parse
from dataclasses import dataclass
from pathlib import Path
from typing import Callable

import requests

from . import games, soundalike, timing, vlc, whichbrowser
from .appletv import OPS as _ATV_OPS
from .config import DATA_DIR
from .control import ACTION_NAMES
from .files import (AUDIO, VIDEO, FileIndex, NoDrive, direct_place, next_episode,
                    next_in_folder, place_words, safe_to_open, split_drive)
from .island import ownlook
from .memory import NOT_KEPT, Memory, keeps_out
from .names import name_words

log = logging.getLogger("jarvis")
user32 = ctypes.windll.user32
UA = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
      "(KHTML, like Gecko) Chrome/130.0 Safari/537.36")

SEARCH_URLS = {
    "google": "https://www.google.com/search?q={}",
    "brave": "https://search.brave.com/search?q={}",
    "duckduckgo": "https://duckduckgo.com/?q={}",
    "bing": "https://www.bing.com/search?q={}",
}
# An AI chat with the prompt sent (tools.ai_ask; his default: jarvis.defaults "ai").
AI_URLS = {
    "chatgpt": "https://chatgpt.com/?q={}",
    "claude": "https://claude.ai/new?q={}",
    "perplexity": "https://www.perplexity.ai/search?q={}",
}
# A compose page with the fields filled (tools.email_draft; default: defaults "email").
COMPOSE_URLS = {
    "gmail": ("https://mail.google.com/mail/u/0/?",
              {"view": "cm", "fs": "1", "to": "", "su": "", "body": ""}),
    "outlook": ("https://outlook.live.com/mail/0/deeplink/compose?",
                {"to": "", "subject": "", "body": ""}),
}
VK = {"play_pause": 0xB3, "next": 0xB0, "previous": 0xB1, "mute": 0xAD,
      "volume_down": 0xAE, "volume_up": 0xAF}
# Start-menu entries Jarvis must never launch by voice.
APP_BLOCKLIST = re.compile(r"uninstall|remove|reset|format|recovery|cleanup|clean up|"
                           r"registry|regedit|diskpart|bitlocker", re.I)
MAX_ARG = 200


class ToolError(Exception):
    """Bad tool name or arguments. The message is safe to show the user."""


@dataclass
class Plan:
    label: str                               # shown under the transcript
    run: Callable[[], str | None]            # does the work; may return text to show
    prefetch: Callable[[], None] | None = None   # slow lookups, run while the box is up
    shutdown: bool = False                   # turn Jarvis itself off afterwards
    ask: str | None = None                   # a question back to the owner; Jarvis then listens
    before_ask: Callable[[], None] | None = None   # shown before the question (e.g. Netflix)


class Failed(str):
    """An action's result that says it did NOT reach the goal: nothing found, nothing
    played, couldn't do it (design note: "Fred again top 10 songs" searched,
    found nothing and just stopped). A plain str to everything that doesn't know it (the
    box shows it as a message); the small agent goes on from there
    (app._hand_over). Never for a safety refusal, a stop ("terminate", his click), an
    answer or a question: those stay ordinary text / Question. `tried`: what was tried
    and how it failed."""

    def __new__(cls, text: str, tried=(), reason: str = "not_found"):
        s = super().__new__(cls, text)
        s.tried = [str(t) for t in tried if t]
        s.reason = reason
        return s


# What an action says when it may have worked and nobody could see it (jarvis.winfocus.seen).
_UNSEEN = re.compile(r"\bbut (?:I )?couldn't see (?:it|a text box)\b|\bdoesn't say whether it did\b")


def unconfirmed(result) -> bool:
    """Neither done nor failed: it says so itself (.result, control_parts.Done) or in its words."""
    if getattr(result, "result", "") == "unconfirmed":
        return True
    return isinstance(result, str) and len(result) < 300 and bool(_UNSEEN.search(result))


@dataclass
class Question:
    """Returned by Plan.run when the action finds it must ask after all.
    on_answer (2026-11-20, the feature modules: a routine's "save it?", a timer's "which
    one?"): his answer goes straight back to the action that asked: on_answer(text)
    returns a result like Plan.run (text, Question, Confirm, Failed), or None when the
    words aren't an answer to it (then they run as a new command)."""
    text: str
    on_answer: Callable[[str], object] | None = None
    # A routine that stopped to ask in control mode: go() does it all the same (None: his answer is for a window's own
    # question), gone() is it closed (or done) by now?, rest(free) the steps after it. free: he said "allowed" to this
    # question; else a step that can't be taken back asks by itself. step: such a step's own question. name: the routine.
    go: Callable[[], object] | None = None
    gone: Callable[[], bool] | None = None
    rest: Callable[[bool], object] | None = None
    step: Confirm | None = None
    name: str = ""


@dataclass
class Confirm:
    """Returned by Plan.run: an easier-tier action (design note: sending a
    chat message, signing in, settings, subscribe, closing windows...) that needs his
    separate "allowed, allowed" first. The app asks `question`; on "allowed, allowed"
    it calls resume() once (which may return a message, a Question or another Confirm).
    Anything else, silence or "terminate": nothing is done. `given`: his spoken command in
    control mode was the OK, he never said "allowed" (app._control_gives, 2026-12-22). `ahead`: how many such
    questions of one command an "allowed" said ahead in it answers; 0: he must see this one first. `at_once`: a like,
    follow, save or one tab: the app calls resume() without asking (app._at_once)."""
    question: str
    resume: Callable[[], object]
    kind: str = ""
    given: bool = False
    # What a closing closes: (hwnd, the tab's title, "" = the whole window) each; () = it isn't known.
    closes: tuple = ()
    ahead: int = 4
    at_once: bool = False


def _q(text: str) -> str:
    return urllib.parse.quote_plus(text)


_TOP_WORD = r"(?:top|best|most popular|popular|biggest)"
_TOP_AFTER = re.compile(r"(?i)^(?P<a>.+?)(?:'s|\u2019s)?\s+" + _TOP_WORD +
                        r"\s*(?P<n>\d{1,2})?\s+(?:songs?|tracks?|hits)$")
_TOP_BEFORE = re.compile(r"(?i)^" + _TOP_WORD + r"\s*(?P<n>\d{1,2})?\s+(?:songs?|tracks?|"
                         r"hits)\s+(?:by|of|from)\s+(?P<a>.+)$")


_NOT_ARTISTS = {"hindi", "english", "punjabi", "bollywood", "hollywood", "party", "workout",
                "latest", "new", "old", "my", "your", "all", "time", "songs", "gaane"}


def top_songs_of(query: str) -> tuple[str, int] | None:
    """(artist, n) when a Spotify query asks for an artist's top songs ("Fred again top
    10 songs", "top 5 songs by Arijit Singh", "Arijit's most popular songs"), else None;
    n is 0 when no number was said. A class of phrasing, not single phrases (a design rule)."""
    q = " ".join(str(query or "").split()).strip(" .,!?")
    for rx in (_TOP_BEFORE, _TOP_AFTER):
        m = rx.match(q)
        words = name_words(m.group("a")) if m else []
        if m and 1 <= len(words) <= 5 and not (
                set(words) & _NOT_ARTISTS or re.search(r"\d0s$|^(?:19|20)\d\d$", words[-1])):
            return m.group("a").strip(), int(m.group("n") or 0)
    return None


SWITCHED_NOTE = "That video was already open, so I switched to its tab."
SWITCHED_PAGE = "That page was already open, so I switched to its tab."


def _tap(vk: int, times: int = 1) -> None:
    from . import inputwatch
    inputwatch.own("key")
    for _ in range(times):
        user32.keybd_event(vk, 0, 0, 0)
        user32.keybd_event(vk, 0, 2, 0)  # key up
        time.sleep(0.01)


def _spotify_failed(tried=()) -> "Failed":
    """Spotify's own buttons didn't start it: the small agent goes on (app._hand_over)."""
    return Failed("Opened Spotify, but couldn't start it. Press play there.", tried, "not_started")


def _first_youtube_video(query: str, newest: bool = False) -> tuple[str, str] | None:
    """(video id, title) of the top YouTube result, without an API key.
    newest: sort results by upload date (YouTube's own filter)."""
    params = {"search_query": query}
    if newest:
        params["sp"] = "CAI="
    r = requests.get("https://www.youtube.com/results", params=params,
                     headers={"User-Agent": UA, "Accept-Language": "en-US,en;q=0.9"},
                     timeout=6)
    m = re.search(r"var ytInitialData = (\{.*?\});</script>", r.text, re.S)
    if m:
        try:
            stack = [json.loads(m.group(1))]
            while stack:                      # depth-first, in page order
                node = stack.pop()
                if isinstance(node, dict):
                    vr = node.get("videoRenderer")
                    if isinstance(vr, dict) and vr.get("videoId"):
                        runs = (vr.get("title") or {}).get("runs") or [{}]
                        return vr["videoId"], runs[0].get("text", "")
                    stack.extend(reversed(list(node.values())))
                elif isinstance(node, list):
                    stack.extend(reversed(node))
        except ValueError:
            pass
    m = re.search(r'"videoId":"([\w-]{11})"', r.text)
    return (m.group(1), "") if m else None


def _note_list(query: str, url: str) -> None:
    """Remember a YouTube list page Jarvis opens (its tab is titled by the search, or the
    channel's name), so it's never taken for a video later (browser.video_tabs)."""
    from .browser import note_list_page
    note_list_page(query)
    m = re.search(r"youtube\.com/@([^/?#]+)", url or "")
    if m:
        note_list_page(m.group(1))               # "@ThinkSchool" titles "Think School"


def _plain(text: str) -> str:
    text = text.lower().replace("’", "'").replace("'s ", " ").replace("'s", "")
    return " ".join(name_words(text))


# Windows Settings pages for screen goals with no app (2026-11-28: "Open extend monitor
# settings" from Telegram went to the YouTube window in front and gave up).
_SETTINGS_WORD = re.compile(r"\bsettings?\b", re.I)
_APP_SETTINGS = re.compile(r"\b(?:brave|chrome|edge|firefox|browser|youtube|netflix|"
                           r"spotify|whatsapp|telegram|discord|instagram|gmail|outlook|"
                           r"prime|hotstar|steam|vlc|claude|wispr|handy|apple tv|"
                           r"tab|site|page|account|profile|game|jarvis)\b", re.I)
_SETTINGS_PAGES = (
    (r"display|monitors?|screens?|extend|duplicate|resolution|scal(?:e|ing)|"
     r"night light|refresh rate|hdr|projector", "display"),
    (r"bluetooth", "bluetooth"),
    (r"wi-?fi|network|internet", "network-wifi"),
    (r"sound|audio|volume|speakers?|mic(?:rophone)?|headphones?", "sound"),
)


def settings_page(goal: str) -> str | None:
    """The ms-settings page a goal is about ("" = Settings home), or None when it isn't
    about Windows Settings (no "settings" word, or an app's own settings)."""
    g = str(goal or "")
    if not _SETTINGS_WORD.search(g) or _APP_SETTINGS.search(g):
        return None
    for words, page in _SETTINGS_PAGES:
        if re.search(rf"\b(?:{words})\b", g, re.I):
            return page
    return ""


# 2026-11-18: "open my Downloads folder" won the file index by a thin margin over other
# folders named downloads. The standard Windows folders are checked first; a place he
# saved by name in memory still wins (it is read before this).
_WINDOWS_FOLDERS = {"downloads": "Downloads", "download": "Downloads",
                    "documents": "Documents", "document": "Documents",
                    "desktop": "Desktop", "pictures": "Pictures",
                    "music": "Music", "videos": "Videos"}
# 2026-12-25: their places are asked of Windows (OneDrive may hold them), never put together.
_KNOWN_IDS = {"Downloads": "374DE290-123F-4565-9164-39C4925E467B",
              "Documents": "FDD39AD0-238F-46AF-ADB4-6C85480369C7",
              "Desktop": "B4BFCC3A-DB2C-424C-B029-7FE99A87C641",
              "Pictures": "33E28130-4E1E-4676-835A-98395C3BC3BB",
              "Music": "4BD8D571-6D19-48D3-BE97-422220080E43",
              "Videos": "18989B1D-99B5-455B-841C-AB7C74E4DDFC"}


def known_folder(name: str) -> str:
    """Where Windows says that folder of his is; "" when it can't say."""
    try:
        import uuid
        from ctypes import wintypes
        guid = (ctypes.c_ubyte * 16).from_buffer_copy(uuid.UUID(_KNOWN_IDS[name]).bytes_le)
        shell, ole = ctypes.WinDLL("shell32"), ctypes.WinDLL("ole32")
        shell.SHGetKnownFolderPath.argtypes = [ctypes.c_void_p, wintypes.DWORD, wintypes.HANDLE,
                                               ctypes.POINTER(ctypes.c_void_p)]
        ole.CoTaskMemFree.argtypes = [ctypes.c_void_p]
        out = ctypes.c_void_p()
        try:
            hr = shell.SHGetKnownFolderPath(ctypes.byref(guid), 0, None, ctypes.byref(out))
            return ctypes.wstring_at(out.value) if hr == 0 and out.value else ""
        finally:
            ole.CoTaskMemFree(out)
    except Exception:
        log.debug("couldn't ask Windows for a folder", exc_info=True)
        return ""


def windows_folder(query: str) -> str | None:
    """The user's own Downloads / Documents / Desktop / Pictures / Music / Videos folder
    for "my downloads", "downloads folder", "the downloads"; None for anything else or
    when it doesn't exist."""
    key = _plain(query)
    key = re.sub(r"^(?:open |go to )?(?:the |my )+", "", key)
    key = re.sub(r"(?: folder| directory)$", "", key).strip()
    name = _WINDOWS_FOLDERS.get(key)
    if not name:
        return None
    path = known_folder(name)
    return path if os.path.isdir(path) else None


def _fuzzy_pick(said: str, options: dict[str, str],
                generic: dict[str, tuple[str, ...]] | None = None) -> str | None:
    """The option the user most likely meant, or None if nothing fits clearly."""
    import difflib
    s = _plain(said)
    s = re.sub(r"\b(my|the|to|on|wifi|wi fi|network|internet|device|output|sound|audio)\b",
               " ", s).strip()
    s = " ".join(s.split())
    if not s:
        return None
    plain = {_plain(k): v for k, v in options.items()}
    if s in plain:
        return plain[s]
    contains = [v for p, v in plain.items() if s in p or (len(p) > 2 and p in s)]
    if len(contains) == 1:
        return contains[0]
    if generic and s in generic:
        hits = [v for p, v in plain.items() if any(g in p for g in generic[s])
                and "broadcast" not in p and "voicemeeter" not in p]
        if len(hits) == 1:
            return hits[0]
    words = set(s.split())
    overlap = [(len(words & set(p.split())), v) for p, v in plain.items()]
    best = max(overlap, default=(0, None))
    if best[0] and sum(1 for n, _ in overlap if n == best[0]) == 1:
        return best[1]
    close = difflib.get_close_matches(s, list(plain), n=2, cutoff=0.6)
    if len(close) == 1 or (close and difflib.SequenceMatcher(None, s, close[0]).ratio() > 0.85):
        return plain[close[0]]
    return None


# Web services that open in the browser, not as apps (design note): name words ->
# (label, address, a word in the tab's title so an open tab is reused).
WEB_APPS = [
    (("whatsapp", "whats app", "watsapp"), ("WhatsApp", "https://web.whatsapp.com", "WhatsApp")),
    (("gmail", "google mail"), ("Gmail", "https://mail.google.com", "Gmail")),
    (("youtube", "you tube"), ("YouTube", "https://www.youtube.com", "YouTube")),
    (("netflix",), ("Netflix", "https://www.netflix.com/browse", "Netflix")),
    (("chatgpt", "chat gpt", "openai"), ("ChatGPT", "https://chatgpt.com", "ChatGPT")),
    (("behance",), ("Behance", "https://www.behance.net", "Behance")),
    (("amazon",), ("Amazon", "https://www.amazon.in", "Amazon")),
    (("flipkart", "flip kart"), ("Flipkart", "https://www.flipkart.com", "Flipkart")),
    (("tasks", "google tasks", "my tasks", "to do", "todo"),
     ("Google Tasks", "https://tasks.google.com", "Google Tasks")),
    (("calendar", "google calendar"), ("Calendar", "https://calendar.google.com", "Google Calendar")),
    (("google drive", "drive"), ("Google Drive", "https://drive.google.com", "Google Drive")),
    (("google docs", "docs"), ("Google Docs", "https://docs.google.com", "Google Docs")),
    (("google sheets", "sheets"), ("Google Sheets", "https://sheets.google.com", "Sheets")),
    # 2026-11-18: "open Instagram messages" opened the home page. Before plain Instagram.
    (("instagram messages", "instagram message", "instagram dms", "instagram dm",
      "instagram inbox", "instagram chats", "instagram direct", "insta dms", "insta dm",
      "insta messages", "instagram direct messages"),
     ("Instagram Messages", "https://www.instagram.com/direct/inbox/", "Instagram")),
    (("instagram", "insta"), ("Instagram", "https://www.instagram.com", "Instagram")),
    # 2026-11-18: chat apps he doesn't have installed ("I couldn't find an app called
    # Discord"); an installed one still wins in _open_app (CHAT_WEB).
    (("telegram",), ("Telegram", "https://web.telegram.org/a/", "Telegram")),
    (("discord",), ("Discord", "https://discord.com/app", "Discord")),
    (("slack",), ("Slack", "https://app.slack.com/client", "Slack")),
    (("microsoft teams", "ms teams", "teams"),
     ("Teams", "https://teams.microsoft.com/", "Microsoft Teams")),
    (("linkedin", "linked in"), ("LinkedIn", "https://www.linkedin.com", "LinkedIn")),
    (("twitter", "x.com"), ("X", "https://x.com", " / X")),
    (("reddit",), ("Reddit", "https://www.reddit.com", "Reddit")),
    (("hotstar", "jiohotstar"), ("JioHotstar", "https://www.hotstar.com", "Hotstar")),
    (("prime video", "amazon prime"), ("Prime Video", "https://www.primevideo.com", "Prime Video")),
    (("google maps", "maps"), ("Google Maps", "https://maps.google.com", "Google Maps")),
    (("google",), ("Google", "https://www.google.com", "Google")),
    (("notion",), ("Notion", "https://www.notion.so", "Notion")),
    (("figma",), ("Figma", "https://www.figma.com", "Figma")),
    (("canva",), ("Canva", "https://www.canva.com", "Canva")),
    (("outlook", "outlook mail", "hotmail", "outlook email"),
     ("Outlook", "https://outlook.office.com/mail/", "Outlook")),
]
# "Open my email" = his default email app's mailbox (jarvis.defaults, 2026-11-18).
_MAIL_WORDS = ("email", "e-mail", "emails", "mail", "mails", "inbox", "my mails")
# His Outlook on the web by [general] outlook_account: (mailbox, compose page).
OUTLOOK_WEB = {
    "work": ("https://outlook.office.com/mail/",
             "https://outlook.office.com/mail/deeplink/compose?"),
    "personal": ("https://outlook.live.com/mail/0/",
                 "https://outlook.live.com/mail/0/deeplink/compose?"),
}


# An app's own volume (tools._volume): the names he uses -> its processes, its name.
_VOLUME_APPS = [
    # The Apple TV app (jarvis.appletv, 2026-11-21): its own process, not the browser.
    (("apple tv", "appletv", "apple t v"), {"appletv.exe"}, "Apple TV"),
    (("spotify",), {"spotify.exe"}, "Spotify"),
    (("youtube",), {"brave.exe", "chrome.exe", "msedge.exe"}, "YouTube"),
    (("netflix",), {"brave.exe", "chrome.exe", "msedge.exe"}, "Netflix"),
    (("prime video", "prime", "amazon prime"), {"brave.exe", "chrome.exe", "msedge.exe"},
     "Prime Video"),
    (("hotstar", "jiohotstar"), {"brave.exe", "chrome.exe", "msedge.exe"}, "JioHotstar"),
    (("brave", "browser", "video", "chrome"), {"brave.exe", "chrome.exe", "msedge.exe"},
     "The browser"),
    (("vlc", "player", "media player"), {"vlc.exe"}, "VLC"),
    (("discord",), {"discord.exe"}, "Discord"),
]


def volume_app(name: str | None) -> tuple[set, str]:
    """(process names, shown name) for an app's own volume; (set(), "") for the PC's."""
    low = (name or "").lower().strip()
    if not low or low in ("pc", "system", "computer", "laptop", "windows", "master", "all"):
        return set(), ""
    for words, exes, shown in _VOLUME_APPS:
        if any(w in low for w in words) or ("brave" in words and whichbrowser.is_it(low)):
            if "brave.exe" in exes:
                exes = exes | {whichbrowser.exe()}
            return set(exes), shown
    word = re.sub(r"[^a-z0-9]", "", low.split()[0])
    return ({f"{word}.exe"}, name.strip().title()) if word else (set(), "")


def system_volume(level: float | None = None) -> float:
    """The PC's master volume, 0-1 (pycaw, the default output device). With level: set
    it; returns the level before. Tests patch this (never the real volume)."""
    import comtypes
    try:
        comtypes.CoInitialize()
    except OSError:
        pass
    from pycaw.pycaw import AudioUtilities
    ev = AudioUtilities.GetSpeakers().EndpointVolume
    before = float(ev.GetMasterVolumeLevelScalar())
    if level is not None:
        timing.effect()
        want = max(0.0, min(1.0, float(level)))
        ev.SetMasterVolumeLevelScalar(want, None)
        if timing.current() is not None:
            timing.saw(abs(float(ev.GetMasterVolumeLevelScalar()) - want) < 0.02)
    return before


def _near(level: float | None, want: float) -> bool:
    return level is not None and abs(level - want) < 0.015


def default_outputs(roles=(1, 2)) -> dict[int, str]:
    """Windows' default sound output by role (1 sound, 2 calls; role 0 goes with 1 in Windows'
    own settings, and each read costs ms): device ids, {} when unread. Tests patch this."""
    try:
        import comtypes
        try:
            comtypes.CoInitialize()
        except OSError:
            pass
        from pycaw.pycaw import AudioUtilities
        enum = AudioUtilities.GetDeviceEnumerator()
        return {role: enum.GetDefaultAudioEndpoint(0, role).GetId() for role in roles}
    except Exception:
        log.debug("couldn't read the default sound output", exc_info=True)
        return {}


def set_outputs(by_role: dict[int, str]) -> None:
    """Make these the default sound outputs (role 0 with role 1). Tests patch this."""
    from pycaw.pycaw import AudioUtilities
    from pycaw.constants import ERole
    for dev_id in dict.fromkeys(by_role.values()):
        AudioUtilities.SetDefaultDevice(dev_id, roles=[
            role for role, r in ((ERole.eConsole, 1), (ERole.eMultimedia, 1),
                                 (ERole.eCommunications, 2)) if by_role.get(r) == dev_id])


def system_unmute() -> bool:
    """The PC's sound back on; True when it was muted. Tests patch this."""
    import comtypes
    try:
        comtypes.CoInitialize()
    except OSError:
        pass
    from pycaw.pycaw import AudioUtilities
    ev = AudioUtilities.GetSpeakers().EndpointVolume
    was = bool(ev.GetMute())
    if was:
        timing.effect()
        ev.SetMute(0, None)
        if timing.current() is not None:
            timing.saw(not ev.GetMute())
    return was


def outlook_web(cfg: dict | None) -> tuple[str, str]:
    """(mailbox, compose page) of his Outlook on the web, never the site's front page
    (2026-11-18 11:40: outlook.live.com showed a sign-in instead of his mail)."""
    kind = ((cfg or {}).get("general") or {}).get("outlook_account", "work")
    return OUTLOOK_WEB.get(kind, OUTLOOK_WEB["work"])
# These stay apps (design note: "File Explorer, VLC, Claude ... open in apps";
# Spotify too: playing songs by voice works through the Spotify app).
APP_ONLY = ("file explorer", "explorer", "files", "vlc", "media player", "claude", "spotify")
# Web chat apps whose installed app wins when there is one (2026-11-18).
CHAT_WEB = {"Telegram": "telegram", "Discord": "discord", "Slack": "slack", "Teams": "teams"}
# The program of an app from the Start menu list, when it can be told: the .exe in its
# AppID, or these (store apps and Brave have no path there). File Explorer is left out:
# "open File Explorer" means a new window.
_APP_EXES = {"brave": "brave.exe", "claude": "claude.exe", "spotify": "spotify.exe",
             "vlc media player": "vlc.exe", "steam": "steam.exe", "discord": "discord.exe",
             "outlook": "olk.exe", "whatsapp": "whatsapp.root.exe",
             "notepad": "notepad.exe"}


def _app_exe(app: dict) -> str | None:
    aid = str(app.get("AppID") or "")
    if re.match(r"^[a-zA-Z]:\\", aid) and aid.lower().endswith(".exe"):
        return Path(aid).name.lower()
    if not whichbrowser.is_brave() and app.get("Name") in whichbrowser.start_names():
        return whichbrowser.exe()
    return _APP_EXES.get(str(app.get("Name") or "").lower())
# "Play my liked songs": the owner's library, never a search for a public playlist.
_LIKED = re.compile(r"(?:(?:my |the |all my )?liked(?: songs?| tracks?| music)?"
                    r"|(?:my |all my )(?:saved|favou?rites?|loved)(?: songs?| tracks?| music)?"
                    r"|(?:saved|favou?rite|loved) (?:songs|tracks|music)"
                    r"|(?:my )?(?:spotify )?library|my likes)(?: playlist)?(?: on spotify)?")
# Explorer's list of the drives.
THIS_PC = {"this pc", "my pc", "this computer", "my computer", "computer", "all drives",
           "my drives", "drives", "all my drives"}


# Each site's own search page, by WEB_APPS label (2026-11-17 probe: "Search for wireless
# earbuds on Amazon" / "Search Behance for logo designs" lost the words). Only result
# pages: nothing is typed into a page and nothing is bought. No ChatGPT: its address
# would send the words as a prompt.
SITE_SEARCH = {
    "Amazon": "https://www.amazon.in/s?k={}",
    "Flipkart": "https://www.flipkart.com/search?q={}",
    "Behance": "https://www.behance.net/search/projects?search={}",
    "YouTube": "https://www.youtube.com/results?search_query={}",
    "Google": "https://www.google.com/search?q={}",
    "Google Maps": "https://www.google.com/maps/search/{}",
    "Reddit": "https://www.reddit.com/search/?q={}",
    "LinkedIn": "https://www.linkedin.com/search/results/all/?keywords={}",
    "X": "https://x.com/search?q={}",
    "Google Drive": "https://drive.google.com/drive/search?q={}",
    "Gmail": "https://mail.google.com/mail/u/0/#search/{}",
    "Netflix": "https://www.netflix.com/search?q={}",
}


def site_search(site: str, query: str) -> tuple[str, str] | None:
    """(label, address) of that site's search for the words, if the site has one."""
    hit = web_app(site)
    words = (query or "").strip()
    if hit is None or hit[0] not in SITE_SEARCH or not words:
        return None
    quote = urllib.parse.quote if hit[0] in ("Google Maps", "Gmail") else _q
    return hit[0], SITE_SEARCH[hit[0]].format(quote(words))


_SITE_AT_END = re.compile(r"^(?:search(?: for)?\s+)?(.+)\s+(on|in|at|from|over)\s+"
                          r"(?:the\s+)?([a-z][a-z .]{1,20}?)(?:\s+(?:website|site|app))?$")
_QUESTION = re.compile(r"(?:what|what's|whats|who|who's|whose|how|why|when|where|which|"
                       r"is|are|was|were|do|does|did|can|could|should|will|would)\b")
# Working there is about the company, not its shop or films (2026-12-25: "internships at Amazon"
# opened Amazon's shop, "internships at Google" lost the word Google). "on Netflix" stays the site.
_WORK_THERE = re.compile(r"\b(?:jobs?|internships?|interns?|careers?|vacanc(?:y|ies)|openings?|hiring|"
                         r"salar(?:y|ies)|interviews?|placements?|layoffs?|employees?|recruiters?|"
                         r"(?:product|program|project|account) managers?|ceo)\b")
_SITE_FIRST = re.compile(r"^(?:search\s+)?([a-z][a-z .]{1,20}?)\s+(?:for|search(?: for)?)\s+"
                         r"(.+)$")


def site_in_query(query: str) -> tuple[str, str] | None:
    """A search whose words name the site to search on: "wireless earbuds on Amazon",
    "Behance for logo designs" -> (site, words). None for an ordinary web search."""
    q = " ".join(re.findall(r"[a-z0-9'.&+-]+", (query or "").lower()))
    m = _SITE_AT_END.match(q)
    # "What's new on Netflix", "how to return an order on Amazon" ask ABOUT the site.
    # His own things kept there ("job offer letter in Google Drive") stay on that site.
    if m and _WORK_THERE.search(m.group(1)) and (m.group(2) == "at" or m.group(2) == "in" and (
            web_app(m.group(3)) or ("",))[0] not in ("Gmail", "Google Drive", "YouTube", "Reddit", "LinkedIn", "X")):
        return None
    if m and not _QUESTION.match(m.group(1)) and web_app(m.group(3)) and \
            web_app(m.group(3))[0] in SITE_SEARCH:
        return m.group(3), m.group(1)
    m = _SITE_FIRST.match(q)
    if m and web_app(m.group(1)) and web_app(m.group(1))[0] in SITE_SEARCH:
        return m.group(1), m.group(2)
    return None


# "Open somesite.io" (his log): a web address, never a file ("setup.exe", "notes.txt").
_ADDRESS = re.compile(r"(?:https?://)?((?:[a-z0-9](?:[a-z0-9-]*[a-z0-9])?\.)+(?:com|org|net|"
                      r"io|ai|in|co|dev|app|me|so|gg|tv|xyz|info|edu|gov|uk|us|eu|ac))/?")


def web_address(name: str) -> str | None:
    """The address in `name` ("notion.so"), or None when it isn't one."""
    m = _ADDRESS.fullmatch((name or "").strip().rstrip(".").lower())
    return m.group(1) if m else None


_CLAUDE = re.compile(r"^(?:my )?claude(?: ai| chat| tab| website| site)?$", re.I)      # not "Claude app", "Claude Code"


def is_claude(name: str) -> bool:
    return _CLAUDE.match(_plain(name)) is not None


def web_app(name: str, cfg: dict | None = None) -> tuple[str, str, str] | None:
    """(label, url, tab title) if `name` is a web service that opens in the browser."""
    key = " ".join(re.findall(r"[a-z0-9.]+", (name or "").lower()))
    key = re.sub(r"^(?:the|my)\s+|\s+(?:app|website|site|web)$", "", key).strip()
    stay = tuple((cfg or {}).get("general", {}).get("app_only", APP_ONLY))
    if not key or any(key == a or key.startswith(a + " ") for a in stay):
        return None

    def made(site):
        if site[0] == "Outlook":                     # his mailbox, not the front page
            return ("Outlook", outlook_web(cfg)[0], "Outlook")
        return site
    if key in _MAIL_WORDS or (any(re.search(rf"\b{w}\b", key) for w in _MAIL_WORDS)
                              and not re.search(r"\b(?:gmail|outlook|hotmail|insta(?:gram)?|"
                                                r"slack|teams|discord|telegram)\b", key)):
        from . import defaults                       # "open my email": his default app
        key = defaults.get("email", cfg)
    for names, site in WEB_APPS:
        if key in names:
            return made(site)
    for names, site in WEB_APPS:                     # "whatsapp web", "open gmail inbox"
        if any(re.search(rf"\b{re.escape(n)}\b", key) for n in names if len(n) > 3):
            return made(site)
    return None


_MUSIC_WORDS = {"music", "song", "songs", "gaana", "gaane", "track", "tracks", "spotify",
                "album", "playlist", "podcast", "audio"}
# A streaming site the model names -> its jarvis.sites key (its tab can be paused by its own
# key when Windows' media list doesn't show it playing).
_TAB_SITE = {"netflix": "netflix", "prime": "prime", "prime video": "prime",
             "amazon prime": "prime", "amazon prime video": "prime", "hotstar": "hotstar",
             "jiohotstar": "hotstar", "jio hotstar": "hotstar"}
_VIDEO_WORDS = {"video", "videos", "youtube", "netflix", "prime", "hotstar", "film", "movie",
                "show", "episode", "series", "brave", "browser"}
whichbrowser.track(_VIDEO_WORDS)
_PLAYER_WORDS = {"vlc", "video player", "player", "media player"}


def _media_kind(want: str, sessions: list) -> str:
    """What kind of app the owner named: "music", "video" (a browser tab), "player" (VLC)
    or "" (can't tell). From the media sessions it names when there are any (Spotify is
    music, a Brave tab is a video), else from the word ("pause the song" with Spotify
    closed is still music)."""
    w = (want or "").lower().strip()
    if w in _PLAYER_WORDS:
        return "player"
    named = [s for s in sessions if s.matches(w)]
    if named and all(s.browser for s in named):
        return "video"
    if named and not any(s.browser for s in named):
        return "player" if any(s.matches("vlc") for s in named) else "music"
    words = set(re.findall(r"[a-z]+", w))
    if words & _MUSIC_WORDS:
        return "music"
    return "video" if words & _VIDEO_WORDS else ""


def _short_device(name: str) -> str:
    """'Speakers (iFi (by AMR) HD+ USB Audio)' -> 'iFi speakers'-ish short label."""
    m = re.match(r"(.+?)\s*\((.+)\)$", name)
    if not m:
        return name
    kind, maker = m.group(1), m.group(2)
    maker = re.sub(r"\s*\(.*?\)|NVIDIA High Definition Audio|High Definition Audio|USB Audio",
                   "", maker).strip()
    if kind.lower() in ("speakers", "headphones", "headset"):
        return f"{maker} {kind.lower()}".strip()
    return kind


# Jarvis's own actions and what validate() lets through; the feature modules have theirs (jarvis.extras).
SPECS = [
    {"name": "web_search", "required": ["query"], "parameters": {
        "query": {"type": "string"},
        "site": {"type": "string"}}},
    {"name": "youtube_search", "parameters": {"query": {"type": "string"}}, "required": ["query"]},
    {"name": "netflix_open", "required": ["title"], "parameters": {
        "title": {"type": "string"},
        "monitor": {"type": "integer", "max": 9}}},
    {"name": "spotify_play", "required": ["query"], "parameters": {
        "query": {"type": "string"},
        "kind": {"type": "string", "enum": ["track", "artist", "album", "playlist", "top_songs"]},
        "count": {"type": "integer", "max": 50}}},
    {"name": "spotify_resume", "parameters": {}, "required": []},
    {"name": "open_app", "required": ["name"], "parameters": {
        "name": {"type": "string"},
        "monitor": {"type": "integer", "max": 9}}},
    {"name": "open_place", "required": ["query"], "parameters": {
        "query": {"type": "string"},
        "kind": {"type": "string", "enum": ["folder", "file", "any"]},
        "monitor": {"type": "integer", "max": 9}}},
    {"name": "whatsapp_open", "required": [], "parameters": {
        "contact": {"type": "string"},
        "voice_note": {"type": "boolean"}}},
    {"name": "next_episode", "parameters": {}, "required": []},
    {"name": "media", "required": ["action"], "parameters": {
        "action": {"type": "string", "enum": ["play", "pause", "play_pause", "next", "previous",
        "mute"], "own": ["unmute"]},
        "app": {"type": "string"},
        "times": {"type": "integer", "max": 10, "hidden": True}}},
    {"name": "volume", "required": ["direction"], "parameters": {
        "direction": {"type": "string", "enum": ["up", "down", "set"], "own": ["half", "double"]},
        "level": {"type": "integer"},
        "app": {"type": "string"},
        "way": {"type": "string", "enum": ["up", "down"], "hidden": True}}},
    {"name": "remember", "required": ["text"], "parameters": {
        "text": {"type": "string", "len": 400},
        "kind": {"type": "string", "enum": ["fact", "contact", "place", "show", "device", "rule"]},
        "name": {"type": "string"}}},
    {"name": "answer", "parameters": {"text": {"type": "string", "len": 2000}}, "required": ["text"]},
    {"name": "ask", "parameters": {"question": {"type": "string", "len": 600}}, "required": ["question"]},
    {"name": "audio_output", "parameters": {"device": {"type": "string"}}, "required": ["device"]},
    {"name": "wifi_connect", "parameters": {"network": {"type": "string"}}, "required": ["network"]},
    {"name": "app_control", "required": ["app", "action"], "parameters": {
        "app": {"type": "string", "enum": ["youtube", "netflix", "spotify", "video player", "brave"]},
        "action": {"type": "string", "enum": ACTION_NAMES},
        "seconds": {"type": "integer", "max": 600},
        "keys": {"type": "string"}}},
    {"name": "window", "required": ["action"], "parameters": {
        "action": {"type": "string", "enum": ["maximize", "minimize", "restore", "front", "move",
        "identify"]},
        "app": {"type": "string"},
        "monitor": {"type": "integer", "max": 9}}},
    *([ownlook.TOOL] if ownlook else []),
    {"name": "dictate", "parameters": {}, "required": []},
    {"name": "screen_task", "parameters": {"goal": {"type": "string", "len": 600}}, "required": ["goal"]},
    {"name": "ignore", "parameters": {}, "required": []},
    {"name": "jarvis_shutdown", "parameters": {}, "required": []},
    {"name": "ai_ask", "required": ["prompt"], "parameters": {
        "prompt": {"type": "string", "len": 1000}, "app": {"type": "string"}}},
    {"name": "email_draft", "required": ["subject", "body"], "parameters": {
        "to": {"type": "string"},
        "name": {"type": "string"},
        "subject": {"type": "string"},
        "body": {"type": "string", "len": 2000},
        "app": {"type": "string"}}},
    {"name": "forget_rule", "parameters": {"about": {"type": "string"}}, "required": []},
    {"name": "set_default", "required": ["kind", "app"], "parameters": {
        "kind": {"type": "string", "enum": ["email", "ai", "search"]},
        "app": {"type": "string"}}},
    {"name": "start_second_brain", "parameters": {}, "required": []},
    {"name": "stop_second_brain", "parameters": {}, "required": []},
    {"name": "second_brain_ask", "parameters": {"text": {"type": "string", "len": 1000}}, "required": ["text"]},
    {"name": "second_brain_do", "parameters": {"which": {"type": "integer", "max": 9}}, "required": []},
    {"name": "second_brain_control", "required": ["action"], "parameters": {
        "action": {"type": "string", "enum": ["pause", "resume", "search", "clear", "bring_back",
        "show_me", "open_note", "note", "review", "tour", "presenter"]},
        "text": {"type": "string", "len": 1000}}},
    {"name": "add_task", "required": ["title"], "parameters": {
        "title": {"type": "string", "len": 200},
        "when": {"type": "string", "len": 80},
        "minutes": {"type": "integer", "max": 600},
        "priority": {"type": "string", "len": 4}}},
    {"name": "keys", "required": ["keys"], "parameters": {
        "keys": {"type": "string", "len": 40},
        "times": {"type": "integer", "max": 10}}},
    {"name": "playlist_song", "required": ["song", "list"], "parameters": {
        "song": {"type": "string"},
        "list": {"type": "string"},
        "also": {"type": "string"},
        "monitor": {"type": "integer", "max": 9}}},
    {"name": "credit", "parameters": {"set": {"type": "string"}, "add": {"type": "string"}}, "required": []},
    {"name": "appletv", "required": ["op"], "parameters": {
        "op": {"type": "string", "enum": list(_ATV_OPS)},
        "title": {"type": "string"},
        "seconds": {"type": "integer", "max": 600}}},
    {"name": "relay_control", "required": ["action"], "parameters": {
        "action": {"type": "string", "enum": ["pause", "resume", "stop", "start", "status"]},
        "minutes": {"type": "integer", "max": 10080}}},
]
SPEC_BY_NAME = {s["name"]: s for s in SPECS}

# Fixed actions whose "couldn't" is handed to the small agent (design note:
# "rather start solving for it"; rule 23: never "press play there"), and the words in
# their messages that mean it couldn't, not "nothing to do" (isn't open / playing).
CAN_FAIL = {"app_control", "media", "spotify_play", "spotify_resume", "netflix_open", "next_episode"}
_COULDNT = re.compile(r"\b(?:press|click) (?:play|it) there\b|\bcouldn't (?:start|pause|"
                      r"open|make|do|bring|turn|switch|change|set|skip|find netflix's)\b|"
                      r"\bdidn't (?:start|go|work|change|turn)\b", re.I)
_NOTHING_TO_DO = re.compile(r"^I stopped\b|isn't open|not open|isn't playing|aren't on|"
                            r"isn't ready|didn't find|which one", re.I)


_MOVE_TARGET = {"spotify_play": "Spotify", "spotify_resume": "Spotify", "pick_song": "Spotify",
                "playlist_song": "Spotify", "netflix_open": "Netflix",
                "whatsapp_open": "WhatsApp"}


def _move_target(name: str, args: dict) -> str | None:
    """The app whose window "... on the Nth monitor" moves, when the action names it
    (open_app's name, Spotify's plays, Netflix); None: the window that came up in front."""
    if name == "open_app":
        n = str(args.get("name") or "").strip()
        return n or None
    if name == "media":
        app = str(args.get("app") or "").strip()
        return app if app and app.lower() not in ("video player", "vlc") else None
    return _MOVE_TARGET.get(name)


def moves_what_opened(steps: list[dict]) -> list[dict]:
    """ "Open Spotify and move it to screen 2": the move belongs to the program just opened
    (open_app's monitor waits for its window); alone it moved whatever was in front while the
    program started (2026-12-25)."""
    out: list[dict] = []
    for st in steps:
        a, prev = st.get("args") or {}, out[-1] if out else {}
        if st.get("tool") == "window" and a.get("action") == "move" and a.get("monitor") and not a.get("app") \
                and prev.get("tool") == "open_app" and not (prev.get("args") or {}).get("monitor"):
            out[-1] = {**prev, "args": {**prev["args"], "monitor": a["monitor"]}}
        else:
            out.append(st)
    return out


def validate(name: str, args: dict | None) -> dict:
    spec = SPEC_BY_NAME.get(name)
    if spec is None:
        raise ToolError(f"I can't do that ({name}).")
    args = dict(args or {})
    clean: dict = {}
    for key, rule in spec["parameters"].items():
        if key not in args or args[key] in (None, ""):
            continue
        value = args[key]
        if rule["type"] == "string":
            value = str(value).strip()[:int(rule.get("len", MAX_ARG))]
            if "brave" in rule.get("enum", ()):
                value = whichbrowser.key(value)      # Claude may name the browser itself
            if "enum" in rule and value not in rule["enum"] and \
                    value not in rule.get("own", ()):
                raise ToolError(f"Bad value for {key}: {value}")
        elif rule["type"] == "integer":
            try:
                value = max(0, min(int(rule.get("max", 100)), int(value)))
            except (TypeError, ValueError):
                raise ToolError(f"Bad number for {key}: {value}")
        elif rule["type"] == "boolean":
            value = value is True or str(value).lower() in ("true", "yes", "1")
        clean[key] = value
    missing = [k for k in spec["required"] if k not in clean]
    if missing:
        raise ToolError(f"Missing {', '.join(missing)} for {name}.")
    return clean


def _read_apps(path: Path) -> list[dict]:
    """The Start menu apps saved at the last start (data/apps.json), or [] when the file
    is missing or unreadable. A damaged file must never stop Jarvis from starting: the
    list is read again from Windows a moment later (Tools._refresh_apps)."""
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        return []
    except (OSError, ValueError):
        log.warning("%s isn't readable; the app list is read again from Windows", path.name)
        return []
    if isinstance(data, dict):
        data = [data]
    if not isinstance(data, list):
        return []
    return [a for a in data if isinstance(a, dict) and isinstance(a.get("Name"), str)]


# Apps the Start menu doesn't list (games, mostly): 6 "open <app>" failed in his log, "GTA 6"
# among them, a shortcut on the public desktop. Read from files only, and only when the
# Start menu has no match (2026-12-25).
_ROMAN = {r: str(i) for i, r in enumerate(
    "ii iii iv v vi vii viii ix x xi xii xiii xiv xv xvi".split(), 2)}
MORE_APPS_S = 300                     # read again after this long (new installs)
SOUNDS_MIN, SOUNDS_MARGIN, NEAR_MIN = 0.85, 0.15, 0.55


def _desktop_dirs() -> list[str]:
    home, public = os.path.expanduser("~"), os.environ.get("PUBLIC", r"C:\Users\Public")
    drive = os.environ.get("OneDrive")
    return [os.path.join(d, "Desktop") for d in (home, drive, public) if d]


_SETUP = re.compile(r"setup|install|uninst", re.I)
_GAME_LINK = re.compile(r"^URL=(?:steam|com\.epicgames\.launcher):", re.I | re.M)


def _shortcut_target(path: str) -> str:
    """What a .lnk points at, read through Windows (nothing is run or saved)."""
    try:
        import comtypes
        import comtypes.client
        try:
            comtypes.CoInitialize()
        except OSError:
            pass                        # this thread has COM already, in the other mode
        shell = comtypes.client.CreateObject("WScript.Shell", dynamic=True)
        return str(shell.CreateShortcut(path).TargetPath)
    except Exception:
        log.debug("couldn't read the shortcut %s", path, exc_info=True)
        return ""


def _opens_a_program(path: str) -> bool:
    """A .lnk to a program, or a .url that is a game launcher's link. Never a document
    ("salary" must not open "Salary Slip March.lnk"), a web page or an installer."""
    if path.lower().endswith(".url"):
        try:
            return bool(_GAME_LINK.search(Path(path).read_text("utf-8", errors="ignore")))
        except OSError:
            return False
    target = _shortcut_target(path)
    return target.lower().endswith(".exe") and not _SETUP.search(target.rsplit("\\", 1)[-1])


def installed_apps() -> list[dict]:
    """Desktop shortcuts to programs and games (also one folder down), Steam games, Epic
    games. "extra": AppID is a path or a launcher link, opened as it is."""
    out = []

    def add(name: str, target: str) -> None:
        if name and not APP_BLOCKLIST.search(name) and not _SETUP.search(name):
            out.append({"Name": name, "AppID": target, "extra": True})

    for d in _desktop_dirs():
        for pattern in ("*", os.path.join("*", "*")):
            for f in sorted(glob.glob(os.path.join(glob.escape(d), pattern))):
                stem, ext = os.path.splitext(os.path.basename(f))
                if ext.lower() in (".lnk", ".url") and _opens_a_program(f):
                    add(re.sub(r" - Shortcut$|\.exe\b", "", stem), f)
    try:
        for root in games.steam_roots():
            for lib in games.steam_libraries(root):
                for f in glob.glob(os.path.join(glob.escape(lib), "steamapps", "appmanifest_*.acf")):
                    text = Path(f).read_text("utf-8", errors="ignore")
                    appid = re.search(r'"appid"\s+"(\d+)"', text)
                    name = re.search(r'"name"\s+"([^"]*)"', text)
                    if appid and name and "Redistributable" not in name.group(1):
                        add(name.group(1), f"steam://rungameid/{appid.group(1)}")
    except OSError:
        log.debug("couldn't read the Steam libraries", exc_info=True)
    manifests = os.path.join(os.environ.get("PROGRAMDATA", r"C:\ProgramData"),
                             "Epic", "EpicGamesLauncher", "Data", "Manifests")
    for f in glob.glob(os.path.join(glob.escape(manifests), "*.item")):
        try:
            j = json.loads(Path(f).read_text("utf-8", errors="ignore"))
            ids = "%3A".join(str(j[k]) for k in ("CatalogNamespace", "CatalogItemId", "AppName"))
            add(str(j["DisplayName"]),
                f"com.epicgames.launcher://apps/{ids}?action=launch&silent=true")
        except (OSError, ValueError, KeyError, TypeError):
            continue
    return out


def _name_words(text: str) -> list[str]:
    """"The Witcher III" -> ["witcher", "3"]; "GTA6" and "GTA six" -> ["gta", "6"]."""
    out = []
    for w in re.findall(r"[a-z0-9]+", str(text).lower().replace("'", "").replace("\u2019", "")):
        w = _ROMAN.get(w) or soundalike._COUNT.get(w) or w
        out += re.findall(r"[a-z]+|\d+", w)
    return out[1:] if len(out) > 1 and out[0] == "the" else out


def pick_app(said: str, apps: list[dict]) -> tuple[dict | None, list[str]]:
    """(the one app clearly meant, []) or (None, the nearest two names). Clearly meant: the
    same name, its initials ("GTA 6" is "Grand Theft Auto VI"), its first words, or a name
    that sounds the same and no other close. Two that fit are never chosen between, and
    another number is never the same app."""
    import difflib
    q = _name_words(said)
    while len(q) > 1 and q[-1] in ("app", "game"):
        q.pop()
    if not q:
        return None, []
    joined, figures = "".join(q), [w for w in q if w.isdigit()]
    seen: dict[str, tuple[dict, list[str]]] = {}
    for a in apps:
        ws = _name_words(a["Name"])
        if ws and not re.match(r"https?:", str(a.get("AppID") or ""), re.I):
            seen.setdefault("".join(ws), (a, ws))

    def initials(ws: list[str]) -> list[str]:
        """"gta6", and "gta" for when he says no number; [] for a one-word name."""
        plain = [w for w in ws if not w.isdigit()]
        if len(plain) < 2:
            return []
        return ["".join(w if w.isdigit() else w[0] for w in ws), "".join(w[0] for w in plain)]

    hits = [seen[joined][0]] if joined in seen else [
        a for a, ws in seen.values()
        if (len(joined) >= 3 and joined in initials(ws)[:1 if figures else 2])
        or (len(joined) >= 4 and any(joined == "".join(ws[:n]) for n in range(1, len(ws))))
        or (len(q) >= 2 and any(ws[i:i + len(q)] == q for i in range(1, len(ws))))]
    scored = sorted(((soundalike.score(" ".join(q), " ".join(ws)), a, ws)
                     for a, ws in seen.values()), key=lambda s: -s[0])
    if not hits and scored and len(joined) >= 4:
        best, a, ws = scored[0]
        if best >= SOUNDS_MIN and (not figures or figures == [w for w in ws if w.isdigit()]) \
                and (len(scored) == 1 or best - scored[1][0] >= SOUNDS_MARGIN):
            hits = [a]
    if len(hits) == 1:
        return hits[0], []
    if hits:
        return None, [a["Name"] for a in hits[:2]]
    near = sorted(((max([n] + [difflib.SequenceMatcher(None, joined, i).ratio()
                               for i in initials(ws)]), a["Name"])
                   for n, a, ws in scored), key=lambda s: -s[0])
    return None, [name for n, name in near[:2] if n >= NEAR_MIN]


class Tools:
    def __init__(self, cfg: dict, memory: Memory):
        self.cfg = cfg
        self.memory = memory
        self._apps: list[dict] = []
        self._apps_file = DATA_DIR / "apps.json"
        self._apps = _read_apps(self._apps_file)
        threading.Thread(target=self._refresh_apps, daemon=True).start()
        self.files = FileIndex()
        self.files.refresh_in_background()

    # ---- entry point ------------------------------------------------------

    def plan(self, name: str, args: dict | None = None) -> Plan:
        args = validate(name, args)
        from .guided import REFUSED, refuses
        if refuses(name, args):
            raise ToolError(REFUSED)             # his guided mic test runs: safe list only
        monitor = args.pop("monitor", None) if name != "window" else None
        plan = getattr(self, "_" + name)(**args)
        if name in CAN_FAIL and plan.ask is None:
            plan.run = self._fail_if_couldnt(plan.run)
        if monitor and plan.ask is None:
            # "Play X on monitor 2" (design note): do it, then move the window that
            # came up to that screen.
            run = plan.run
            target = _move_target(name, args)

            def run_then_move() -> str | None:
                from . import control, winfocus
                from .control import move_front_to, window
                front = control.user32.GetForegroundWindow()
                there = {w[0] for w in winfocus.top_windows()}
                out = run()
                own = name == "open_app" and self._own_window(target)
                if target:
                    # The app it opened, by name: "Open Spotify on third monitor" (2026-11-24
                    # 00:51) moved Brave, which was in front while Spotify started.
                    try:
                        time.sleep(0.5)
                        # Whatever open said ("still loading"), a window that is there is moved.
                        moved = (window("move", target, int(monitor), tabs=False) if own
                                 else window("move", target, int(monitor)))
                        return out or moved
                    except Exception as e:
                        if out:
                            return out       # no window of it: nothing else is moved for it
                        if own:
                            return self._move_when_open(target, int(monitor), front, there)
                        log.info("couldn't move %s by name (%s); moving the front window",
                                 target, e)
                moved = move_front_to(int(monitor))
                return out or moved
            plan.run = run_then_move
            plan.label = f"{plan.label}  ·  screen {monitor}"
        return plan

    def _own_window(self, app: str | None) -> bool:
        """A program with windows of its own: a browser window or tab whose title names it isn't it
        (2026-12-25: "open rekordbox on screen 3" moved Brave, which showed a rekordbox video)."""
        from .history import BROWSER_EXES
        if not app or web_app(app, self.cfg) is not None or is_claude(app) or whichbrowser.is_it(app):
            return False
        if web_address(app):                                  # "open github.com on screen 2": a page
            return False
        hit = self.find_app(app) if getattr(self, "_apps", None) else None
        if hit and re.match(r"https?:", str(hit.get("AppID") or ""), re.I):       # a link in the Start menu
            return False
        return (_app_exe(hit) if hit else f"{app.strip().lower()}.exe") not in BROWSER_EXES

    OPEN_WAIT_S = 12.0           # a program's first window (rekordbox, a launcher)

    def _move_when_open(self, app: str, number: int, front: int, there: set) -> str | None:
        """The program is still starting: wait for its window, by name or as a new one in
        front, then move that. Never the window that was in front all along (2026-12-25:
        "open rekordbox on third monitor" moved Brave, 1.3 s after the start)."""
        from . import control
        now = control.user32.GetForegroundWindow()
        if now != front and now in there:
            return control.move_front_to(number)             # it was open: brought to the front
        # The program as open_app found it: "7-zip" is "7-Zip File Manager", whose window is 7zFM's.
        hit = self.find_app(app) if getattr(self, "_apps", None) else None
        program = self._program_of((hit or {}).get("Name") or app)
        starter = re.search(r"update|launch|proxy|setup", program, re.I)       # its window is another program's
        end = time.monotonic() + self.OPEN_WAIT_S
        while time.monotonic() < end:
            for name in filter(None, (app, program)):
                if control.find_window(name, tabs=False):
                    return control.window("move", name, number, tabs=False)
            now = control.user32.GetForegroundWindow()
            if (not program or starter) and now and now != front and now not in there and \
                    control.find_window("") == now:
                return control.move_front_to(number)
            if self._pause(0.4):
                return None                                  # "terminate"
        return f"{app} hasn't opened a window yet, so I didn't move anything."

    # ---- helpers ----------------------------------------------------------

    def _browse(self, url: str, title: str | None = None) -> None:
        """Opens in Brave and brings it to the front. A YouTube / Netflix / Prime Video /
        JioHotstar address goes into that site's tab (design note: "it just opens
        new tabs every time"; browser.open_page reuse): YouTube's tab Jarvis used within
        `[general] youtube_tab_reuse_min` (30), the site's one tab for the others."""
        self._browse_how(url, title, reuse=True)

    @staticmethod
    def _said_how(how, url: str = "") -> str | None:
        """What open_app says after opening a page: only that an open tab was switched to,
        never the bare word (it read as a window brought forward when none was). A video
        only for a YouTube watch page."""
        if how != "switched":
            return None
        return SWITCHED_NOTE if "youtube.com/watch" in url or "youtu.be/" in url else SWITCHED_PAGE

    def _browse_how(self, url: str, title: str | None = None, site: str | None = None,
                    reuse: bool = False) -> str:
        """Like _browse, but reuses an open tab with the same page title instead
        of opening a duplicate. Returns "switched", "reused" (reuse: the site's tab was
        sent to the address) or "opened". site (jarvis.sites): an open tab OF that site is
        reused, by its own title shape (never a YouTube video that only names it,
        2026-11-21). Without reuse and title, a new tab ("open X in a new tab")."""
        from .browser import open_page
        g = self.cfg["general"]
        if not reuse:
            return open_page(g["browser"], url, title, site=site)
        mins = g.get("youtube_tab_reuse_min")
        try:
            reuse_s = None if mins is None else max(0.0, float(mins)) * 60
        except (TypeError, ValueError):
            reuse_s = None
        return open_page(g["browser"], url, title, site=site, reuse=True, reuse_s=reuse_s)

    def _refresh_apps(self) -> None:
        try:
            out = subprocess.run(
                ["powershell", "-NoProfile", "-Command",
                 "Get-StartApps | Select-Object Name, AppID | ConvertTo-Json -Compress"],
                capture_output=True, text=True, timeout=30,
                creationflags=subprocess.CREATE_NO_WINDOW)
            apps = json.loads(out.stdout or "[]")
            if isinstance(apps, dict):
                apps = [apps]
            apps = [a for a in apps if a.get("Name") and not APP_BLOCKLIST.search(a["Name"])]
            if apps:
                self._apps = apps
                # Write a copy, then swap it in: a stop in the middle of a plain write left
                # a cut-off file that stopped every later start (2026-12-02).
                tmp = self._apps_file.with_suffix(".tmp")
                tmp.write_text(json.dumps(apps, indent=1), encoding="utf-8")
                tmp.replace(self._apps_file)
        except Exception:
            pass

    def find_app(self, name: str) -> dict | None:
        import difflib
        key = name.lower().strip()
        names = {a["Name"].lower(): a for a in self._apps}
        if key not in names and whichbrowser.is_it(key):    # "my browser", "Edge" when it's that
            key = next((n.lower() for n in whichbrowser.start_names() if n.lower() in names), key)
        if key in names:
            return names[key]
        starts = [a for n, a in names.items() if n.startswith(key)]
        if starts:
            return min(starts, key=lambda a: len(a["Name"]))
        contains = [a for n, a in names.items() if key in n]
        if contains:
            return min(contains, key=lambda a: len(a["Name"]))
        hit = difflib.get_close_matches(key, list(names), n=1, cutoff=0.7)
        if hit:
            return names[hit[0]]
        return pick_app(key, self._apps + self._more_apps())[0]

    def _more_apps(self) -> list[dict]:
        """installed_apps(), kept for MORE_APPS_S."""
        at, apps = getattr(self, "_more", (None, []))
        if at is None or time.monotonic() - at > MORE_APPS_S:
            apps = installed_apps()
            self._more = (time.monotonic(), apps)
        return apps

    def _no_app(self, name: str) -> str:
        near = pick_app(name, getattr(self, "_apps", []) + self._more_apps())[1]
        return f"I couldn't find an app called {name}." + (
            f" The nearest are {' and '.join(near)}." if len(near) > 1 else
            f" The nearest is {near[0]}." if near else "")

    @staticmethod
    def _launch_app(app: dict, stop=None, page: bool = True, new: bool = False) -> str | None:
        """Opens an app; one that is already running comes to the front instead. 2026-11-18
        15:28 ("when I asked it to open Brave, it didn't bring it to the foreground"):
        starting Brave again opens a second Brave window (rule 13 says never). Spotify
        started here: the box says "Starting Spotify" until its UI is drawn, then it comes
        to the front (design note; spotify.wait_opened)."""
        exe = _app_exe(app)
        if exe and not new:
            from .winfocus import app_windows, bring_up
            try:
                wins = app_windows(exe)
            except Exception:
                log.debug("couldn't list %s windows", exe, exc_info=True)
                wins = []
            if wins:
                from .control import is_in_front
                if bring_up(wins[0].NativeWindowHandle) or is_in_front(wins[0].NativeWindowHandle):
                    timing.saw(True)                 # it is the window in front
                    log.info("open: %s is running; its window is in front", exe)
                    return
                if exe == whichbrowser.exe():
                    log.info("open: Brave is running but Windows kept it behind")
                    timing.saw(False)
                    return f"{whichbrowser.name()} is open, but it didn't come to the front."
        app_id = app["AppID"]
        if app.get("extra") or re.match(r"^[a-zA-Z]:\\", app_id):
            timing.effect()
            os.startfile(app_id)
        else:
            timing.effect()
            subprocess.Popen(["explorer.exe", f"shell:AppsFolder\\{app_id}"])
        if exe == "spotify.exe":
            from . import spotify
            try:
                return spotify.wait_opened(stop, page=page)
            except spotify.Stopped:
                return None
        return None

    # ---- tools ------------------------------------------------------------

    def _ai_ask(self, prompt: str, app: str = "") -> Plan:
        """An AI chat in Brave with the prompt sent (a new tab): the one he named, else his
        default (jarvis.defaults, ChatGPT at first). Asking an AI is like a search: nothing
        goes to a person (design note)."""
        from . import defaults
        key = defaults.resolve("ai", app) or defaults.get("ai", self.cfg)
        words = " ".join(str(prompt).split())
        url = AI_URLS[key].format(urllib.parse.quote(words, safe=""))
        return Plan(f"{defaults.name('ai', key)}  ·  {words}", lambda: self._browse(url))

    def _email_draft(self, subject: str, body: str, to: str = "", name: str = "",
                     app: str = "") -> Plan:
        """An email written for him, left ready in a compose window (design note:
        "go up to the stage of the email being typed and ready, so that the sending
        (pressing the send button) is done by me"): Gmail or Outlook on the web, the one he
        named, else his default (jarvis.defaults). Jarvis only opens the compose page with
        the fields filled; it never presses Send. to: only a real address."""
        from . import defaults
        key = defaults.resolve("email", app) or defaults.get("email", self.cfg)
        addr = to.strip()
        if not re.fullmatch(r"[^@\s,;]+@[^@\s,;]+\.[a-z]{2,}", addr, re.I):
            addr = ""
        base, fields = COMPOSE_URLS[key]
        if key == "outlook":
            base = outlook_web(self.cfg)[1]          # his account's own compose page
        values = dict(fields)
        values["to"] = addr
        values["su" if "su" in values else "subject"] = subject.strip()
        values["body"] = body.strip()
        url = base + urllib.parse.urlencode(values, quote_via=urllib.parse.quote)
        who = addr or " ".join(name.split())
        shown = defaults.name("email", key)

        def run() -> str:
            if self.remote and self.typed is None and self._unsendable(f"{subject} {body}"):
                # From Telegram: never money details or a password in an email (it would
                # also sit in the compose address in Brave's history; review 2026-11-22).
                return "I never put money details, a password or a code in an email."
            self._browse(url)
            if self.email_allowed:
                return self._send_draft(shown, who, addr)
            return (f"The email is ready in {shown}{f' for {who}' if who else ''}. Check it"
                    f"{'' if addr else ', add the address'}, then press Send yourself.")
        return Plan(f"✉  {shown} draft{f'  ·  {who}' if who else ''}  ·  {subject.strip()}",
                    run)

    SEND_DRAFT_GOAL = "Click Send on the open email draft"

    @staticmethod
    def _unsendable(words: str) -> bool:
        """Money words, password / code words or a held secret (jarvis.redact)."""
        from . import agent, apphooks, redact
        return bool(agent.money_words(words) or apphooks.names_secret(words) or
                    redact.held(words))

    def _send_draft(self, shown: str, who: str, addr: str):
        """From his Telegram chat only (email_allowed, design note): the draft
        just opened is sent by the screen agent (one Send click in the compose window).
        Never without a real address."""
        if not addr:
            return (f"The email is ready in {shown}{f' for {who}' if who else ''}, but I "
                    "didn't send it: there's no email address. Add it and press Send.")
        # Typed without limits: the Send of the email he asked for, and nothing else.
        own = None if self.typed is None else [{"kind": "typed", "word": "email",
                                                "named": "email", "said": self.typed.words}]
        out = self._run_screen(f"{self.SEND_DRAFT_GOAL} to {addr}", None, own)
        if isinstance(out, (Confirm, Question)):
            return out
        if (self.agent_report or {}).get("done"):
            return f"Sent the email to {addr}."
        return (f"The email is ready in {shown} for {addr}, but I couldn't send it"
                + (f": {out}" if isinstance(out, str) and out else "."))

    def _set_default(self, kind: str, app: str) -> Plan:
        """His default app for email, AI chat or web search, by voice (design note
        11:25: "I ask it to set the new default to Outlook"). Jarvis's own preference, like
        the theme: no OK needed."""
        from . import defaults

        def run() -> str:
            try:
                key = defaults.set_default(kind, app)
            except ValueError as e:
                return str(e)
            return (f"Done: {defaults.KIND_NAMES[kind]} now uses "
                    f"{defaults.name(kind, key)}.")
        return Plan(f"Default  ·  {kind}  ·  {app}", run)

    def _web_search(self, query: str, site: str | None = None) -> Plan:
        """A web search; a site the user named ("earbuds on Amazon", site "behance")
        gets that site's own search page instead of Google."""
        named = (site, query) if site else site_in_query(query)
        found = site_search(*named) if named else None
        if found is not None and found[0] != "Google":
            label, url = found
            words = named[1]

            def run() -> None:
                if label == "YouTube":
                    _note_list(words, url)               # a list page, not a video
                self._browse(url)
            return Plan(f"{label} search  ·  {words}", run)
        if found is not None:
            query = named[1]                             # "X on Google": Google for X
        elif site and site.lower() not in query.lower() and \
                (web_app(site) or ("",))[0] != "Google":
            query = f"{query} {site}"                    # a site with no search page of its own
        from . import defaults
        engine = defaults.get("search", getattr(self, "cfg", None) or {})
        url = SEARCH_URLS.get(engine, SEARCH_URLS["google"]).format(_q(query))
        return Plan(f"Search  ·  {query}", lambda: self._browse(url))

    def _youtube_search(self, query: str) -> Plan:
        url = f"https://www.youtube.com/results?search_query={_q(query)}"

        def run() -> None:
            _note_list(query, url)
            self._browse(url)
        return Plan(f"YouTube search  ·  {query}", run)

    def _video(self, query: str = "", newest: bool = False) -> Plan:
        """A video he named: the open tab that has it, else the first on YouTube."""
        from .browser import pick_tab, switch_and_play, video_tabs
        hits = [] if newest else video_tabs(query)
        if hits:
            hit = pick_tab(hits)
            if hit is None:
                titles = [h["title"] for h in hits[:3]]
                return self._ask("Which one: " + ", or ".join(titles) + "?")
            return Plan(f"▶  {hit['title']}", self._youtube_full(lambda: switch_and_play(hit)))
        if not query.strip():
            return self._ask("Which video? The latest one, or something specific?")
        return self._youtube_search_play(query, newest)

    def _youtube_search_play(self, query: str, newest: bool = False) -> Plan:
        found: dict = {}

        def prefetch() -> None:
            try:
                found["hit"] = _first_youtube_video(query, newest)
            except Exception:
                found["hit"] = None

        def run() -> str | None:
            if "hit" not in found:
                prefetch()
            hit = found.get("hit")
            if not hit:
                url = f"https://www.youtube.com/results?search_query={_q(query)}"
                _note_list(query, url)
                self._browse(url)
                return Failed(f"I couldn't find a video for {query}. YouTube's search is "
                              "open.", [f"YouTube's search for {query!r} gave no video "
                                        "to play"])
            vid, title = hit
            how = self._browse_how(f"https://www.youtube.com/watch?v={vid}", title or None,
                                   reuse=True)
            return SWITCHED_NOTE if how == "switched" else None

        return Plan(f"▶  YouTube  ·  {query}{'  (newest)' if newest else ''}",
                    self._youtube_full(run), prefetch)

    def _netflix_open(self, title: str) -> Plan:
        """A link he saved himself; every other title is the small agent's, from Netflix's own search."""
        if re.fullmatch(r"(?:the )?(?:next|agla|agle|aage ka) (?:episode|ep|one)", _plain(title)):
            return self._app_control("netflix", "next_episode")
        from . import netflix_flow
        saved = self.memory.show(title)
        if saved and not netflix_flow.id_of(saved):
            return Plan(f"▶  Netflix  ·  {title}", lambda: self._browse(saved))

        def run() -> str:
            self._browse(f"https://www.netflix.com/search?q={_q(title)}")
            return Failed(f"Netflix's search for {title} is open. It isn't played yet.")
        return Plan(f"▶  Netflix  ·  {title}", run)

    def _credit(self, set: str | None = None, add: str | None = None) -> Plan:
        """The owner's Claude credit (design note: warn when $2-3 is left). "My
        Claude credit is 87 dollars" sets the count; "I topped up Claude with 20 dollars"
        adds to it; "how much Claude credit is left" tells it."""
        from . import credit
        if set or add:
            try:
                usd = float(set or add)
            except ValueError:
                raise ToolError("How much? Say it like \"my Claude credit is 87 dollars\".")
            if set:
                return Plan(f"Claude credit  ·  ${usd:.2f}",
                            lambda: f"Got it: ${credit.set_balance(usd):.2f} of Claude "
                                    f"credit. I'll tell you when about ${credit.WARN_AT:.0f} "
                                    "is left.")

            def top_up() -> str:
                left = credit.remaining()
                if left is None:
                    return (f"Noted the ${usd:.2f} top-up, but I don't know the total. Look "
                            f"at {credit.REFILL} and tell me: \"my Claude credit is 87 "
                            "dollars\".")
                now = credit.set_balance(max(left, 0.0) + usd)
                return (f"Added ${usd:.2f}: about ${now:.2f} of Claude credit now (my "
                        "estimate). Tell me the balance the console shows to be exact.")
            return Plan(f"Claude credit  ·  +${usd:.2f}", top_up)

        def tell() -> str:
            left = credit.remaining()
            if left is None:
                return ("I don't know your Claude balance yet. Look at "
                        f"{credit.REFILL} and tell me: \"my Claude credit is 87 dollars\".")
            return f"About ${max(left, 0.0):.2f} of Claude credit left (my estimate)."
        return Plan("", tell)

    def _youtube_full(self, run):
        """A YouTube video that Jarvis started goes full screen, like Netflix (owner,
        2026-11-20 11:15: "when I ask it to play some YouTube video, after it opens the
        video, it also should automatically full screen like it does in Netflix"). Only
        once it started (None back, or the "switched to its tab" note); a note from the
        full-screen step is added to that. `general.youtube_full_screen` (off when a
        hand-made config lacks it, so tests never touch real windows) and
        `video_full_screen` both have to be on."""
        def wrapped():
            out = run()
            g = (getattr(self, "cfg", None) or {}).get("general", {})
            if not (g.get("youtube_full_screen", False) and g.get("video_full_screen", True)):
                return out
            if out is not None and not (type(out) is str and out == SWITCHED_NOTE):
                return out                    # a question, a failure, a stop: nothing more
            from .browser import youtube_full_screen
            note = youtube_full_screen()
            return " ".join(x for x in (out, note) if x) or None
        return wrapped

    def _then_full_screen(self, run, site: str = "netflix"):
        """Netflix that Jarvis started goes full screen (design note: "it
        didn't make it full screen by default. Let's do that."). Only when it started
        (None back); `general.video_full_screen = false` turns it off. site "prime
        video" / "hotstar" (2026-11-20): browser.player_full_screen."""
        def wrapped():
            out = run()
            cfg = (getattr(self, "cfg", None) or {}).get("general", {})
            if out is None and cfg.get("video_full_screen", True):
                if site != "netflix":
                    from .browser import SESSION_SITES, player_full_screen
                    return player_full_screen(SESSION_SITES[site])
                from .browser import netflix_full_screen
                return netflix_full_screen()
            return out
        return wrapped

    def _spotify_play(self, query: str, kind: str = "track", count: int = 0) -> Plan:
        from .playlists import spell
        query = spell(query)                     # "Seedhe Maut" (design note)
        if _LIKED.fullmatch(_plain(query)):
            return self._spotify_liked()
        # "Fred again top 10 songs" is the artist's page, never a search for those words
        # (design note), whatever kind the model gave it.
        top = top_songs_of(query)
        if kind == "top_songs" or top:
            artist, n = top or (query, 0)
            return self._spotify_top(artist, int(count or n or 10))

        def run() -> str | None:
            from . import spotify
            spotify.bind_stop(self.cancel)       # "terminate" ends a wait for Spotify
            try:
                spotify.play(query, kind)
            except spotify.Stopped:
                return None
            except Exception as e:
                log.warning("spotify play failed: %s", e)
                return _spotify_failed([f"Spotify's search for {query!r} "
                                                  f"(kind {kind}): {e}"])
            return None
        return Plan(f"♫  Spotify  ·  {query}", run)

    def _spotify_top(self, artist: str, count: int = 10) -> Plan:
        """An artist's top songs (design note: "search the artist name, go to
        their page, and then find some of their songs ... cue the songs after playing the
        first one"): spotify.play_top opens the artist's page and plays the first of the
        Popular list, which then carries on down it. Spotify's own buttons first, the
        eyes if they can't."""
        count = max(1, min(int(count or 10), 50))

        def run() -> str | None:
            from . import progress, spotify
            from .media import shared
            spotify.bind_stop(self.cancel)
            tried = []
            try:
                progress.say("Looking for the artist", artist)
                info = spotify.play_top(artist, count)
                end = time.monotonic() + 3.0
                while time.monotonic() < end:
                    if any(s.playing for s in shared().sessions() if s.matches("spotify")):
                        shown = len(info.get("songs") or [])
                        if shown and shown < count:
                            return f"Playing {info['artist']}'s top songs ({shown} showed)."
                        return None
                    time.sleep(0.3)
                tried.append(f"opened {info.get('artist')}'s page and pressed play on the "
                             "first popular song, but nothing started")
            except spotify.Stopped:
                return None
            except LookupError as e:
                log.info("spotify top songs: %s", e)
                tried.append(f"Spotify's own buttons: {e}")
            except Exception as e:
                log.warning("spotify top songs failed: %s", e)
                tried.append(f"Spotify's own buttons: {e}")
            return _spotify_failed(tried)
        return Plan(f"♫  Spotify  ·  {artist}'s top {count} songs", run)

    def _spotify_liked(self) -> Plan:
        """"Play my liked songs" (2026-11-18 probe: it searched Spotify for a public
        "Liked Songs" playlist): his own Liked Songs, from his library."""
        def run() -> str | None:
            from . import spotify
            spotify.bind_stop(self.cancel)
            try:
                spotify.play_liked()
            except spotify.Stopped:
                return None
            except Exception as e:
                log.warning("spotify liked songs failed: %s", e)
                return _spotify_failed()
            return None
        return Plan("♫  Spotify  ·  Liked Songs", run)

    def _playlist_song(self, song: str, list: str, also: str = "") -> Plan:  # noqa: A002
        """A named song from his Liked Songs or a playlist of his (design note:
        "play Echo from my liked songs" searched all of Spotify): spotify.play_from_list,
        then a check that Spotify plays. Not there: it says so and plays nothing else (no
        screen agent, which would go looking across Spotify)."""
        from . import playlists
        song = playlists.spell(" ".join(song.split()))
        name = " ".join(list.split())
        also = playlists.spell(" ".join(also.split()))

        def run() -> str | None:
            from . import progress, spotify
            from .media import shared
            spotify.bind_stop(self.cancel)       # "terminate" ends a wait for Spotify
            progress.say(f"Looking in {name}", song)
            try:
                got = spotify.play_from_list(name, song, also,
                                             known=playlists.known_names())
                end = time.monotonic() + 3.0
                while time.monotonic() < end:
                    if any(s.playing for s in shared().sessions() if s.matches("spotify")):
                        break
                    time.sleep(0.3)
                else:
                    spotify.resume()             # pressed, but nothing plays yet
            except spotify.Stopped:
                return None
            except LookupError as e:
                log.info("spotify list: %s", e)
                return str(e)
            except Exception as e:
                log.warning("spotify list play failed: %s", e)
                return f"I couldn't play \"{song}\" from {name} in Spotify."
            asked = re.split(r"(?i)\s+by\s+", song)[0]
            if max(playlists.score(w, got["title"]) for w in (song, asked)) < 95:
                # Not the words he said: name what plays, so a wrong pick shows.
                return f"Playing {got['title']} by {got['artists']}."
            return None
        return Plan(f"♫  Spotify  ·  {song}  ·  {name}", run)

    def _spotify_resume(self) -> Plan:
        def run() -> str | None:
            from . import spotify
            spotify.bind_stop(self.cancel)
            try:
                spotify.resume()
            except spotify.Stopped:
                return None
            except Exception as e:
                log.warning("spotify resume failed: %s", e)
                return _spotify_failed()
            return None
        return Plan("♫  Spotify  ·  play", run)

    def _open_app(self, name: str) -> Plan:
        if _plain(name) in THIS_PC:
            return self._this_pc()
        from . import appletv
        if appletv.names_it(name):
            # Apple TV is its own Windows app, never tv.apple.com (design note
            # 20:52): its window up, started and waited for when closed.
            return self._appletv("open")
        site = web_app(name, self.cfg)
        if site is not None:
            # Design note: everything opens in the browser except File Explorer,
            # VLC, Claude (and Spotify): "WhatsApp opened the app, not my browser".
            label, url, title = site
            if label in CHAT_WEB:
                app = self.find_app(CHAT_WEB[label])
                if app is not None and CHAT_WEB[label] in str(app.get("Name", "")).lower():
                    return Plan(f"Opening {app['Name']}", lambda: self._launch_app(app))
            if re.search(r"\b(?:new|another|separate|fresh) (?:browser )?tab\b", name.lower()):
                # "Prime Video in a new tab": its address in a new tab, nothing reused.
                return Plan(f"Opening {label}  ·  new tab", lambda: self._said_how(self._browse_how(url), url))
            # An open tab of that site is reused, found by the site's own title shape
            # (browser.open_page with jarvis.sites, 2026-11-21 20:49: "Open Prime Video"
            # switched to a YouTube video named "... | Prime Video").
            return Plan(f"Opening {label}", lambda: self._said_how(self._browse_how(url, title), url))
        if is_claude(name):
            return Plan("Opening Claude", lambda: self._open_claude(name))
        app = self.find_app(name)
        if app is None:
            address = web_address(name)
            if address:
                return Plan(f"Opening {address}",
                            lambda: self._said_how(self._browse_how(f"https://{address}"), address))
            raise ToolError(self._no_app(name))
        return Plan(f"Opening {app['Name']}", lambda: self._launch_app(app, self.cancel))

    def _open_claude(self, name: str = "claude"):
        """Design note: "when I ask it to open Claude, it keeps opening it in new tabs, or doesn't find the
        open Claude tab". The tab he was in last, else an empty tab that is open, else his Claude app (2026-11-17),
        else a new tab."""
        app = None if self.claude_tab() else self.find_app("claude")
        if app is not None:
            return self._launch_app(app, self.cancel)
        return self._said_how(self._browse_how("https://claude.ai/new", site="claude"))

    @staticmethod
    def claude_tab():
        """The open tab Claude goes into: the Claude tab he was in last, else an empty one; None without either."""
        from . import browser
        try:
            return browser.find_tab("", site="claude") or browser.empty_tab()
        except Exception:
            log.info("claude: the tabs couldn't be read", exc_info=True)
            return None

    def _this_pc(self) -> Plan:
        """"Open this PC" / "my computer": Explorer's list of drives."""
        def run() -> None:
            timing.effect()
            subprocess.Popen(["explorer.exe", "shell:MyComputerFolder"])
        return Plan("This PC", run)

    def _open_place(self, query: str, kind: str = "any") -> Plan:
        """A folder or file: a saved place, a drive or a path that exists (opened as it
        is), else the best match on the drives, on the drive named if one is."""
        if _plain(query) in THIS_PC:
            return self._this_pc()
        path = self.memory.place(query)
        note = None
        if not (path and Path(path).exists()):
            path = windows_folder(query) if kind in ("folder", "any") else None
        if not (path and Path(path).exists()):
            try:
                path = direct_place(query)
            except NoDrive as e:
                raise ToolError(str(e))
            if path is None:
                path, note = self._search_place(query, kind)
        if not safe_to_open(path):
            raise ToolError("I only open folders, videos, music and documents.")
        plan = self._open_file_plan(path)
        if note:
            run = plan.run
            plan.run = lambda: run() or note
        return plan

    def _search_place(self, query: str, kind: str) -> tuple[str, str | None]:
        """(path, note for the box): the best match on the drive named; not there but on
        another drive: that one, saying so."""
        hits = self.files.search(query, kind)
        if hits and hits[0].score >= 0.5:
            return hits[0].path, None
        drive, rest = split_drive(query)
        if drive:
            # On another drive: only a folder or file with just that name ("Saved
            # Downloads"), never a loose match ("movies" -> "Movie Quote Bot").
            elsewhere = [h for h in self.files.search(rest, kind, any_drive=True)
                         if h.exact and h.score >= 0.5]
            if elsewhere:
                found = elsewhere[0].path
                return found, f"That isn't on the {drive} drive. I opened {found}."
        more = " I'm still indexing your drives." if self.files.building else ""
        where = f" on the {drive} drive" if drive else ""
        raise ToolError(f"I couldn't find \"{rest if drive else query}\"{where}.{more}")

    def _open_file_plan(self, path: str) -> Plan:
        is_video = Path(path).suffix.lower() in VIDEO
        icon = "▶  " if is_video or Path(path).suffix.lower() in AUDIO else ""
        name = Path(path).name or f"{path[:1].upper()} drive"     # "F:\" -> "F drive"

        def run() -> None:
            timing.effect()
            os.startfile(path)
            if is_video:
                self.memory.set_last_video(path)
                if self.cfg.get("general", {}).get("video_full_screen", True):
                    # Design note: a video from the drives plays full screen.
                    from .control import full_screen_when_open
                    full_screen_when_open(Path(path).stem)
        return Plan(f"{icon}{name}", run)

    @staticmethod
    def _netflix_watching() -> bool:
        """Is a Netflix show what "next episode" means: a Netflix player playing, or
        paused with Netflix in front? (2026-11-18 probe: with Netflix playing, "next
        episode" opened the drives' next Modern Family.)"""
        try:
            from .media import shared
            ss = [s for s in shared().sessions() if s.matches("netflix")]
        except Exception:
            return False
        if any(s.playing for s in ss):
            return True
        if not ss:
            return False
        try:
            from .control import netflix_in_front
            return netflix_in_front()
        except Exception:
            return False

    def _next_episode(self) -> Plan:
        if self._netflix_watching():
            return self._app_control("netflix", "next_episode")
        last = self._last_played()
        if not last:
            raise ToolError("I don't know what you were watching yet. Ask me to open an episode first.")
        nxt = next_episode(self.files, last) or next_in_folder(last)
        if not nxt:
            raise ToolError(f"There's no next file after {Path(last).name} in its folder.")
        return self._open_file_plan(nxt)

    def _last_played(self) -> str:
        """The video "next episode" goes on from: the one VLC's window has, else the newer
        of VLC's recent list and the last file Jarvis opened (jarvis.vlc)."""
        mine = self.memory.data.get("last_video") or ""
        recent, at = vlc.recents()
        recent = [p for p in recent if Path(p).suffix.lower() in VIDEO]
        jarvis_newer = bool(mine) and float(self.memory.data.get("last_video_at") or 0) > at
        title = vlc.window_title()
        if title:
            low = title.lower()
            found = {os.path.normcase(p): p for p in recent + [mine]
                     if p and low in (Path(p).name.lower(), Path(p).stem.lower())}
            for path, is_dir, name, _ in getattr(getattr(self, "files", None), "entries", None) or []:
                if not is_dir and name == low:
                    found.setdefault(os.path.normcase(path), path)
            if len(found) > 1:           # a file that moved is still in VLC's list or the index
                found = {k: p for k, p in found.items() if os.path.exists(p)} or found
            if len(found) == 1:
                return next(iter(found.values()))
            # A title of its own, or two files of that name (2026-12-25: 127 video names in the
            # index are on two or more files): only the one Jarvis just opened is sure.
            if jarvis_newer and (not found or os.path.normcase(mine) in found):
                return mine
            raise ToolError("I can't tell which file VLC has open.")
        # An episode before a clip he looked at after it.
        seen = next((p for p in recent if re.search(r"(?i)s\d{1,2} ?e\d{1,3}", Path(p).name)),
                    recent[0] if recent else "")
        return mine if jarvis_newer or not seen else seen

    def _whatsapp_open(self, contact: str | None = None, voice_note: bool = False) -> Plan:
        """WhatsApp in the browser (design note: "it opened the WhatsApp app, not
        my browser"). `whatsapp.web = false` in config goes back to the app."""
        web = self.cfg.get("whatsapp", {}).get("web", True)
        app = None if web else self.find_app("WhatsApp")

        def open_whatsapp(phone: str | None = None) -> None:
            if web:
                # A chat opens with an empty message box; no text is passed, so nothing
                # can be sent.
                url = ("https://web.whatsapp.com/send?phone=" + phone) if phone \
                    else "https://web.whatsapp.com"
                self._browse_how(url, None if phone else "WhatsApp")
            elif phone:
                timing.effect()
                os.startfile(f"whatsapp://send?phone={phone}")
            else:
                timing.effect()
                self._launch_app(app) if app else os.startfile("whatsapp:")

        if not contact:
            return Plan("Opening WhatsApp", lambda: open_whatsapp())
        number = self.memory.contact(contact)

        def phone_digits(num: str) -> str:
            d = re.sub(r"\D", "", num)
            return self.cfg["general"].get("country_code", "91") + d if len(d) == 10 else d

        chats = self._chats()
        if chats is not None:
            def by_name() -> object:
                got = chats(contact, open_whatsapp,
                            (lambda: open_whatsapp(phone_digits(number))) if number else None)
                if not voice_note or isinstance(got, (Failed, Question)):
                    return got
                return Failed(f"{got or 'The chat is open.'} The voice note isn't played yet: press its play "
                              "button.", reason="not_played")
            return Plan(f"WhatsApp  ·  {contact}", by_name)

        if not number or voice_note:
            # WhatsApp's own search finds the person, and the note's play button is on the page: the small agent's.
            digits = phone_digits(number) if number else None

            def show() -> str:
                open_whatsapp(digits)
                return Failed(f"WhatsApp is open, but {contact}'s " +
                              ("voice note isn't played yet." if voice_note else "chat isn't: I don't have the number."))
            return Plan(f"WhatsApp  ·  {contact}", show)
        digits = re.sub(r"\D", "", number)
        if len(digits) == 10:
            digits = self.cfg["general"].get("country_code", "91") + digits
        return Plan(f"WhatsApp  ·  {contact}", lambda: open_whatsapp(digits))

    def _chats(self):
        """What opens a chat by its name on the page's own controls: while control mode works on a
        request, where no picture of a chat may go out, so the screen agent can't. None: the usual way."""
        from . import eyes
        return self.chat_by_name if self.chat_by_name is not None and eyes.rule_now() is not None else None

    def _media(self, action: str, app: str | None = None, times: int = 1) -> Plan:
        """Play / pause / skip exactly the app meant, through Windows' media sessions
        (jarvis.media). The global media key goes to whatever Windows picks (on this PC
        a headphone keep-alive), so it's only the fallback."""
        labels = {"play_pause": "Play / pause", "next": "Next", "previous": "Previous",
                  "mute": "Mute / unmute", "play": "Play", "pause": "Pause"}
        if action == "mute":
            return Plan(labels[action], lambda: _tap(VK["mute"]))
        if action == "unmute":
            # The mute key only flips it: "unmute" with the sound on turned it off.
            def unmute() -> str | None:
                try:
                    return None if system_unmute() else "The sound was already on."
                except Exception:
                    log.warning("couldn't read the PC's mute; using the key", exc_info=True)
                    _tap(VK["mute"])
            return Plan("Unmute", unmute)
        want = (app or "").strip()
        from . import appletv
        if appletv.names_it(want) and action in ("play", "pause", "play_pause", "next",
                                                 "previous"):
            # The Apple TV app: its session, its own buttons and keys, checked
            # (jarvis.appletv, 2026-11-21); "play" with nothing paused opens it and asks.
            return self._appletv(action)
        try:
            from .media import pause_checked, play_checked, shared
            ms = shared()
            every = ms.sessions()                # read once (review 2026-11-18)
            sessions = [x for x in every if x.matches(want)]
        except Exception:
            log.warning("media sessions unavailable; using the media key", exc_info=True)
            key = VK["play_pause"] if action in ("play", "pause", "play_pause") else VK[action]
            return Plan(labels[action], lambda: _tap(key))
        playing = [x for x in sessions if x.playing]
        paused = [x for x in sessions if x.status == "Paused"]
        from .control import player_play_pause, player_playing
        player = want.lower() in ("video player", "vlc", "player", "media player")
        if action in ("play", "pause", "play_pause") and not sessions and player:
            # VLC 3 isn't in Windows' media list: use its own key, checked by its sound
            # (2026-11-17: "pause VLC" got "Video Player isn't playing" three times).
            if action == "play_pause":
                action = "pause" if player_playing() else "play"
            return Plan(f"{labels[action]}  ·  Video player",
                        lambda: player_play_pause(action))
        if action == "play_pause":
            action = "pause" if playing else "play"
        if action == "pause":
            if not playing and (player or not want) and player_playing(0.6):
                # "Pause" with nothing listed playing, or "pause VLC" (VLC 3 isn't in
                # Windows' list, even when another player sits paused there), but the
                # video player makes sound: its own key, never the browser's video.
                return Plan("Pause  ·  Video player", lambda: player_play_pause("pause"))
            if not playing and want and _media_kind(want, every) == "video":
                site = _TAB_SITE.get(want.lower())
                if site is not None:
                    # Windows' media list lags Netflix in Brave (2026-11-21 20:30 / 20:43:
                    # Paused or absent while it played): its tab making sound says it
                    # plays; its own key on its tab, checked (browser.pause_site_tab).
                    from . import browser, sites
                    if browser.site_sounding(site):
                        return Plan(f"Pause  ·  {sites.name(site)}",
                                    lambda: browser.pause_site_tab(site))
                # The model named a video app, but another video plays (21:59: "pause
                # the video" -> YouTube while Netflix played: "Youtube isn't playing").
                # A video is a video: pause the one that plays. Never for music ("pause
                # the song" with Spotify paused) or the video player (review 2026-11-18).
                others = [x for x in every if x.playing and x.browser]
                if others:
                    log.info("pause %s: not playing; pausing %s instead", want,
                             ", ".join(x.label() for x in others))
                    playing = others
            if not playing:
                return Plan("", lambda: f"{want.title() or 'Nothing'} isn't playing." if want
                            else "Nothing is playing.")
            return Plan(f"Pause  ·  {', '.join(x.label() for x in playing)}",
                        lambda: pause_checked(ms, playing, stop=self.cancel))
        if action == "play":
            if not paused:
                if playing:
                    return Plan("", lambda: f"{playing[0].label()} is already playing.")
                return self._open_to_play(want)
            pick = self._pick_paused(paused)
            if pick is None:
                names = [x.label() for x in paused]
                return self._ask("Which one: " + ", or ".join(names) + "?")
            def play_it() -> str | None:
                if pick.browser:
                    # A video: show it, and check it really plays (Netflix ignored
                    # Windows' play twice on 2026-11-17).
                    from .browser import play_session
                    return play_session(ms, pick)
                return play_checked(ms, pick, stop=self.cancel)
            if pick.browser and pick.site == "netflix":
                play_it = self._then_full_screen(play_it)
            elif pick.browser and pick.site in ("prime video", "hotstar"):
                # Prime Video and JioHotstar that Jarvis starts go full screen too (rule
                # 53, design note item 5; browser.player_full_screen checks first).
                play_it = self._then_full_screen(play_it, site=pick.site)
            elif appletv.is_session(pick):
                play_it = appletv.then_full_screen(play_it, self.cfg)   # rule 53 too
            return Plan(f"Play  ·  {pick.label()}", play_it)
        # next / previous: what's playing, else the one paused session meant
        target = playing[:1] or ([self._pick_paused(paused)] if paused else [])
        target = [x for x in target if x is not None]
        many = f" ×{times}" if times > 1 else ""
        if not target:
            return Plan(labels[action] + many, lambda: _tap(VK[action], max(1, times)))
        t = target[0]

        def skip() -> str | None:
            for i in range(max(1, times)):
                if i and self._pause(0.6):            # the player takes each one in
                    return None                       # "terminate"
                if not ms.act(action, t):
                    return f"It skipped {i} of {times}, then stopped." if i else \
                        "That app can't skip from here."
            return None
        return Plan(f"{labels[action]}{many}  ·  {t.label()}", skip)

    def _pick_paused(self, paused: list):
        """Which paused one "play" means: what Jarvis itself paused last, else the app
        in front, else the only one. None = ask."""
        from .media import recently_paused
        mine = [x for x in paused if (x.app, x.title) in recently_paused()]
        if len(mine) == 1:
            return mine[0]
        try:
            from .control import _exe
            front = _exe(user32.GetForegroundWindow())
        except Exception:
            front = ""
        if front:
            near = [x for x in paused if front.removesuffix(".exe") in x.app.lower()]
            if len(near) == 1:
                return near[0]
        return paused[0] if len(paused) == 1 else None

    def _open_to_play(self, want: str) -> Plan:
        """"Play Netflix" with nothing of it open: open it."""
        w = want.lower()
        if w in ("spotify", "music", "song", "songs"):
            return self._spotify_resume()
        if w in ("netflix",):
            return self._netflix_play()
        if w in ("youtube", "video", "the video"):
            return self._video()
        if w in ("prime", "prime video", "amazon prime", "amazon prime video", "hotstar",
                 "jiohotstar", "jio hotstar"):
            url, name = ("https://www.hotstar.com", "JioHotstar") if "hotstar" in w else ("https://www.primevideo.com", "Prime Video")

            def show():                       # the site's open tab, else a new one
                self._browse(url)
                return Failed(f"{name} is open, but nothing plays yet.")
            return Plan(f"▶  {name}", show)
        return Plan("", lambda: f"{want.title()} isn't open." if want
                    else "Nothing is paused right now.")

    def _netflix_play(self) -> Plan:
        """"Play Netflix" when Windows lists no Netflix player: an open player page's own play button. Every other page
        is brought up, or Netflix opened, and the small agent goes on from there."""
        from . import netflix_flow
        from .browser import netflix_page, netflix_tab
        from .winfocus import bring_to_front

        def run():
            found = netflix_tab()
            page = netflix_page(found) if found else None        # switches to the tab, reads its address
            if page is None:
                self._browse("https://www.netflix.com/browse")
                return Failed("Netflix opens now. Nothing plays yet: go on with the first title in its Continue Watching row, "
                              "and ask which show only when it has none.")
            if netflix_flow.page(page[1]).kind == "watch":
                wait_s = netflix_flow.wait_after_switch(found[1]) if found[1] is not None else 0.0
                return netflix_flow.resume(page[0], wait_s=wait_s, cancel=self.cancel)
            bring_to_front(page[0].NativeWindowHandle)
            return Failed("Netflix is open, but nothing plays yet.")
        return Plan("▶  Netflix", self._then_full_screen(run))

    ducker = None        # set by the app: jarvis.duck.Ducker (an app's own volume)

    def _volume(self, direction: str, level: int | None = None, app: str = "",
                way: str = "") -> Plan:
        """The PC's volume, or one app's own (design note: "Spotify volume to
        80%" changed the PC's). Exact levels, and the label says what it was ("was 24%")
        so "change it back" can go back (Recent commands). up / down go by level, 10 when
        he said no amount (2026-12-25: "down by 20" moved 10). way: a set that may only go
        that way; a level on the other side is a plain 10 step instead."""
        if direction == "set" and level is None:
            raise ToolError("What volume level?")
        exes, shown = volume_app(app)
        step = {"up": 1, "down": -1}.get(direction, 0) * (level or 10) / 100
        scale = {"half": 0.5, "double": 2.0}.get(direction)       # of what it is now
        target = None if direction != "set" else max(0, min(100, int(level))) / 100
        by = f" {level}%" if step and level else ""
        quieter = "down" in (direction, way) or direction == "half"

        def goal(now: float) -> float:
            """Where it goes from now (0-1)."""
            to = now * (scale or 1) + step if target is None else target
            if way and (to > now if way == "down" else to < now):
                to = now + (0.1 if way == "up" else -0.1)
            return round(max(0.0, min(1.0, to)), 3)
        if exes:
            def run_app() -> str:
                from . import stage                  # "undo"
                from .duck import Ducker
                stage.forget()
                ducker = self.ducker or Ducker()
                # The app's own slider first (design note: "turn the Spotify
                # slider down to whatever number I told"; 12:25: "everywhere, like
                # Netflix, YouTube, wherever, VLC"), its Windows mixer level back to full
                # so the two don't multiply. No slider (or it didn't move): the mixer.
                from . import appvolume
                want = target
                try:
                    if scale or way:
                        at = appvolume.level(exes, app)
                        if at is None:
                            raise LookupError("no volume slider")
                        want = goal(at / 100)
                    was, now = appvolume.set_level(exes, want, step, prefer=app)
                except Exception as e:
                    log.info("volume: %s's own slider didn't take it (%s); its mixer "
                             "level instead", shown, e)
                else:
                    mixer, left = None, 1.0
                    plan.label = f"{shown} volume {now}% (was {was}%)"
                    try:
                        if step > 0 or way == "up" or direction == "double":
                            # Back to full made "up a little" jump from 30% to 100%
                            # (review 2026-12-25): only a full slider moves the mixer, a step.
                            if was >= 100:
                                mixer, left = ducker.app_level(exes, None, step or 0.1)
                                if mixer is not None:
                                    plan.label = (f"{shown} volume {round(left * 100)}% "
                                                  f"(was {round(mixer * 100)}%)")
                        elif not quieter:     # back to full could make "down" louder
                            mixer = ducker.app_level(exes, 1.0)[0]
                    except Exception:
                        log.debug("volume: %s's mixer level", shown, exc_info=True)

                    def slider_still() -> bool:
                        at = appvolume.level(exes, app)
                        return at is not None and abs(at - now) <= 2 and (
                            mixer is None or _near(ducker.app_level(exes)[0], left))

                    def slider_back() -> str:
                        got = appvolume.set_level(exes, was / 100, prefer=app)[1]
                        if mixer is not None:
                            ducker.app_level(exes, mixer)
                        return f"{shown} volume back to {got}%."
                    stage.note("volume", f"{shown} volume", slider_still, slider_back)
                    return None
                want = target
                if scale or way:
                    at = ducker.app_level(exes)[0]
                    want = None if at is None else goal(at)
                before, after = ducker.app_level(exes, want, step)
                if before is None:
                    return f"{shown} isn't playing any sound, so it has no volume to set."
                plan.label = (f"{shown} volume {round(after * 100)}% "
                              f"(was {round(before * 100)}%)")

                def mixer_back() -> str:
                    ducker.app_level(exes, before)
                    return f"{shown} volume back to {round(before * 100)}%."
                stage.note("volume", f"{shown} volume",
                           lambda: _near(ducker.app_level(exes)[0], after), mixer_back)
                return None
            what = f"{shown} volume" + (f" {level}%" if target is not None else
                                        f" {direction}{by}")
            plan = Plan(what, run_app)
            return plan

        def run() -> str | None:
            from . import stage                      # "undo"
            stage.forget()
            try:
                before = system_volume()
                after = goal(before)
                system_volume(after)
            except Exception:
                log.warning("volume: the exact level failed; volume keys instead",
                            exc_info=True)
                if scale:
                    return "I couldn't read the volume, so I left it as it is."
                if way:                                # where it is now isn't known
                    _tap(VK[f"volume_{way}"], 5)
                elif target is not None:
                    _tap(VK["volume_down"], 50)        # each press is 2%
                    _tap(VK["volume_up"], round(target * 50))
                else:
                    _tap(VK["volume_up" if step > 0 else "volume_down"],
                         max(1, round(abs(step) * 50)))
                return
            plan.label = f"Volume {round(after * 100)}% (was {round(before * 100)}%)"
            # The level belongs to the output it was set on.
            out = default_outputs((1,)) if stage.on() else None

            def back() -> str:
                system_volume(before)
                return f"Volume back to {round(before * 100)}%."
            stage.note("volume", "volume", lambda: default_outputs((1,)) == out and
                       _near(system_volume(), after), back)
        plan = Plan(f"Volume {level}%" if target is not None else f"Volume {direction}{by}", run)
        return plan

    def _forget_rule(self, about: str = "") -> Plan:
        def run() -> str:
            gone = self.memory.forget_rule(about)
            return f"Forgot the rule: {gone}." if gone else "I have no rule like that."
        return Plan("Forgetting a rule", run)

    def _remember(self, text: str, kind: str = "fact", name: str | None = None) -> Plan:
        if kind == "rule":
            # Taught by voice (design note): kept and followed from now on.
            def learn() -> str:
                rule = self.memory.learn_rule(text)
                return (f"Learned: {rule}.\nSay \"forget that rule\" to undo it."
                        if rule else NOT_KEPT if keeps_out(text) else
                        "I didn't get the rule.")
            return Plan("Learning a rule", learn)
        table = {"contact": "contacts", "place": "places", "show": "shows",
                 "device": "devices"}.get(kind, "facts")
        if table == "devices" and name:
            dev = _fuzzy_pick(text, {n: n for n, _ in self.output_devices()})
            if dev:
                nick = _plain(name)
                return Plan(f"Saving  ·  {nick} = {_short_device(dev)}",
                            lambda: self.memory.remember("devices", dev, nick))
        if table == "places":
            # A spoken path is rarely exact ("E drive study notes"), so match it to
            # a real folder, but only one that clearly is it (files.folder_for). If
            # nothing fits, keep it as a plain note and say so: never claim a place that
            # isn't there (2026-11-17 probe: "my projects folder is in D drive projects"
            # saved Audacity4\Projects on C; there's no D drive).
            name = re.sub(r"[^\w &'-]", "", name or "").strip() or None
            note = f"{name}: {text}" if name else text
            why = "I couldn't find that folder"
            try:
                path = direct_place(text)
            except NoDrive as e:
                path, why = None, str(e).split(". Your")[0]
            else:
                if path is None:
                    # The words said for where it is; only when they name nothing, the
                    # name he gave it ("remember my Downloads folder").
                    said = text if place_words(text) else (name or "")
                    path = self.files.folder_for(said) if said else None
            if path:
                name = name or Path(path).name or path
                return Plan(f"Saving  ·  {name} = {path}",
                            lambda: self.memory.remember("places", path, name))

            def save_note() -> str:
                if self.memory.remember("facts", note) == NOT_KEPT:
                    return NOT_KEPT
                return f"{why}, so I saved it as a note, not as a folder."
            return Plan("Saving to memory", save_note)
        return Plan("Saving to memory", lambda: self.memory.remember(table, text, name))

    def _answer(self, text: str) -> Plan:
        return Plan("", lambda: text)

    def _ask(self, question: str) -> Plan:
        return Plan("", lambda: None, ask=question)

    # ---- speaker -------------------------------------------------------------

    @staticmethod
    def output_devices() -> list[tuple[str, str]]:
        """(name, id) of every active speaker / headphone output."""
        from pycaw.pycaw import AudioUtilities
        devs = AudioUtilities.GetAllDevices(data_flow=0, device_state=1)  # render, active
        return [(d.FriendlyName, d.id) for d in devs if d.FriendlyName]

    @staticmethod
    def sleeping_outputs() -> list[str]:
        """Sound outputs Windows knows that aren't there now (off, unplugged)."""
        from . import pcaudio
        try:
            return [n for n, state in pcaudio.output_states() if state in ("Unplugged", "NotPresent")]
        except Exception:
            log.debug("couldn't list the sleeping sound outputs", exc_info=True)
            return []

    def _audio_output(self, device: str) -> Plan:
        devices = self.output_devices()
        alias = _fuzzy_pick(device, {k: k for k in self.memory.data.get("devices", {})})
        wanted = self.memory.data["devices"][alias] if alias else device
        shorts = [_short_device(n) for n, _ in devices]
        name = devices[shorts.index(wanted)][0] if shorts.count(wanted) == 1 else \
            _fuzzy_pick(wanted, {n: n for n, _ in devices}, generic={
                "headphones": ("headphone", "headset"), "headset": ("headset", "headphone"),
                "speakers": ("speakers",), "speaker": ("speakers",)})
        if not name:
            # 25 Dec 2026: "SoundClick 4" asked "which speaker?" for "Sound Slick IV".
            got = soundalike.pick_device(wanted, shorts)
            name = devices[shorts.index(got)][0] if got else None
        if not name:
            # 25 Dec 2026: a Bluetooth speaker that sleeps isn't in the list; "which speaker?"
            # with all the others never said why his was missing.
            asleep = [s for s in map(_short_device, self.sleeping_outputs()) if s not in shorts]
            got = _fuzzy_pick(wanted, {s: s for s in asleep}) or soundalike.pick_device(wanted, asleep)
            if got:
                return Plan(f"🔊  Sound  ·  {got}", lambda: f"{got} isn't connected: turn it on, "
                            "then ask again. I left the sound as it was.")
            options = ", ".join(_short_device(n) for n, _ in devices)
            return self._ask(f"Which speaker: {options}?")
        dev_id = dict(devices)[name]

        def run() -> str | None:
            from . import stage                      # "undo"
            stage.forget()
            was = default_outputs() if stage.on() else {}
            set_outputs({1: dev_id, 2: dev_id})
            for _ in range(10):                      # looked at (2026-12-25), {}: not readable
                now = default_outputs((1,)).get(1) if stage.on() else None
                if now in (None, dev_id):
                    break
                time.sleep(0.05)
            # 2026-12-25: judged on the sound (role 1) only; calls may keep their own speaker.
            timing.saw(now == dev_id if now else None)
            if now not in (None, dev_id):
                return f"Windows didn't switch the sound to {_short_device(name)}."

            def back() -> str:
                names = {i: n for n, i in self.output_devices()}
                if any(i not in names for i in was.values()):
                    return "The speaker from before isn't connected any more, so I left the sound."
                set_outputs(was)
                if default_outputs((1,)) != {1: was[1]}:
                    return "Windows didn't switch the sound back."
                return f"Sound is back on {_short_device(names[was[1]])}."
            if 1 in was and set(was.values()) != {dev_id}:
                stage.note("audio_output", "sound output",
                           lambda: default_outputs((1,)) == {1: dev_id}, back)
        return Plan(f"🔊  Sound  ·  {_short_device(name)}", run)

    # ---- Wi-Fi ---------------------------------------------------------------

    @staticmethod
    def _netsh(*args: str) -> str:
        # netsh writes UTF-8 when its output is captured (names like "Dev’s iPhone").
        # A time limit: a stuck Wi-Fi service would otherwise hang the command, and with
        # it Jarvis (review 2026-11-17).
        try:
            raw = subprocess.run(["netsh", "wlan", *args], capture_output=True, timeout=10,
                                 creationflags=subprocess.CREATE_NO_WINDOW).stdout
        except subprocess.TimeoutExpired:
            raise ToolError("Windows' Wi-Fi isn't answering right now.")
        return raw.decode("utf-8", errors="replace")

    @classmethod
    def wifi_profiles(cls) -> list[str]:
        return [m.strip() for m in re.findall(r"All User Profile\s*:\s*(.+)",
                                              cls._netsh("show", "profiles"))]

    @classmethod
    def wifi_current(cls) -> str | None:
        m = re.search(r"^\s*SSID\s*:\s*(.+)$", cls._netsh("show", "interfaces"), re.M)
        return m.group(1).strip() if m else None

    @staticmethod
    def wifi_scan() -> bool:
        """Ask Windows for a fresh list of nearby networks, the scan its Wi-Fi panel
        starts when it opens. 2026-11-18 15:27 (owner: "it didn't even open the Wi-Fi
        section to change it first. If I kept that tab open, then it changed the
        Wi-Fi"): netsh only connects to networks in Windows' last scan, so a network
        that came in range later was "out of range". True if a scan was asked for."""
        import ctypes
        from ctypes import wintypes
        try:
            wlan = ctypes.windll.wlanapi
        except OSError:
            return False

        class Guid(ctypes.Structure):
            _fields_ = [("data", ctypes.c_ubyte * 16)]

        class Info(ctypes.Structure):
            _fields_ = [("guid", Guid), ("desc", ctypes.c_wchar * 256),
                        ("state", wintypes.DWORD)]

        class InfoList(ctypes.Structure):
            _fields_ = [("count", wintypes.DWORD), ("index", wintypes.DWORD),
                        ("items", Info * 1)]

        handle, version = wintypes.HANDLE(), wintypes.DWORD()
        if wlan.WlanOpenHandle(2, None, ctypes.byref(version), ctypes.byref(handle)):
            return False
        asked = False
        try:
            found = ctypes.POINTER(InfoList)()
            if wlan.WlanEnumInterfaces(handle, None, ctypes.byref(found)):
                return False
            try:
                n = found.contents.count
                items = (Info * n).from_address(ctypes.addressof(found.contents.items)) \
                    if n else []
                for info in items:
                    if wlan.WlanScan(handle, ctypes.byref(info.guid), None, None, None) == 0:
                        asked = True
            finally:
                wlan.WlanFreeMemory(found)
        finally:
            wlan.WlanCloseHandle(handle, None)
        return asked

    @classmethod
    def wifi_visible(cls) -> set[str]:
        """The networks in Windows' last scan."""
        return {m.strip() for m in re.findall(r"^\s*SSID\s+\d+\s*:\s*(.+)$",
                                              cls._netsh("show", "networks"), re.M)}

    def _pause(self, seconds: float) -> bool:
        """Wait; True if the command was stopped meanwhile."""
        if self.cancel is not None:
            return bool(self.cancel.wait(seconds))
        time.sleep(seconds)
        return False

    def _wifi_fresh(self, name: str, wait_s: float = 5.0) -> bool:
        """A fresh scan, then up to wait_s for `name` to be in it. False if it isn't (or
        the command was stopped)."""
        asked = self.wifi_scan()
        log.info("wifi: fresh scan %s, waiting for %r", "asked" if asked else "not possible",
                 name)
        for _ in range(int(wait_s / 0.5)):
            if self._pause(0.5):
                return False
            if name in self.wifi_visible():
                return True
        return False

    def _wifi_connect(self, network: str) -> Plan:
        profiles = self.wifi_profiles()
        name = _fuzzy_pick(network, {p: p for p in profiles})
        if not name:
            return self._ask(f"Which network: {', '.join(profiles)}?")

        def run() -> str | None:
            if self.wifi_current() == name:
                return f"Already on {name}."
            for attempt in (1, 2):
                if attempt == 2 or name not in self.wifi_visible():
                    self._wifi_fresh(name)
                if self.cancel is not None and self.cancel.is_set():
                    return None
                out = self._netsh("connect", f"name={name}")
                if "not available" not in out.lower():
                    for _ in range(16):
                        if self._pause(0.5):
                            return None
                        if self.wifi_current() == name:
                            return f"Connected to {name}."
                log.info("wifi: not on %r after try %d (%s)", name, attempt,
                         " ".join(out.split())[:120])
            return f"Couldn't connect to {name}. It may be out of range."
        return Plan(f"📶  Wi-Fi  ·  {name}", run)

    # ---- app shortcuts and windows (design note: never "do it yourself") ------

    def _app_control(self, app: str, action: str, seconds: int | None = None,
                     keys: str | None = None) -> Plan:
        from .control import BadKeys, app_control, app_name, describe, pick_app
        try:
            app = pick_app(app, action)
            what = describe(app, action, seconds, keys)
        except BadKeys as e:
            # No shortcut for it ("YouTube has no quality"): the small agent uses the app's own menus.
            return Plan(f"{app}  ·  {str(action).replace('_', ' ')}", lambda said=str(e): Failed(said))

        def run() -> str | None:
            try:
                return app_control(app, action, seconds, keys)
            except (RuntimeError, BadKeys) as e:
                return str(e)
        if action == "like":
            # A like goes on his order (owner, 29 Dec 2026); the question is for app._at_once.
            question = f"Like what's playing in {app_name(app)}?"
            if app == "spotify":
                # Never an Alt key to Spotify (it hides the whole app from accessibility,
                # "Mistakes not to repeat"): its own "Add to Liked Songs" button through
                # accessibility instead (jarvis.mediaextra, 2026-11-20).
                def run() -> str | None:
                    from .mediaextra import _real_spotify_like
                    got = _real_spotify_like()
                    return {"liked": "Liked it on Spotify.",
                            "already": "You already like this song."}.get(got) or Failed(
                        "Spotify isn't open." if got == "no_spotify" else "I couldn't find Spotify's like button.")
            return Plan(f"{app_name(app)}  ·  {what}",
                        lambda: Confirm(question, run, "like", at_once=True))
        return Plan(f"{app_name(app)}  ·  {what}", run)

    show_screens = None          # set by the app: shows each screen's number

    def _program_of(self, app: str | None) -> str:
        """The program behind a Start menu name whose window is called something else
        (2026-12-25, his log: "Shift Cloudflare app to third monitor" looked for "Cloudflare
        One Client"; its window is Cloudflare WARP). "" when Windows' list doesn't say."""
        want = (app or "").strip().lower()
        hit = next((a for a in getattr(self, "_apps", None) or [] if a["Name"].lower() == want), {})
        m = re.search(r"([^\\]+)\.exe$", str(hit.get("AppID") or ""), re.I)
        return m.group(1) if m and m.group(1).lower() != want else ""

    def _window(self, action: str, app: str | None = None, monitor: int | None = None) -> Plan:
        from .control import window
        if action == "identify":
            return Plan("Screen numbers",
                        lambda: self.show_screens() if self.show_screens else None)

        def run() -> str | None:
            try:
                return window(action, app or "", monitor)
            except RuntimeError as e:
                program = self._program_of(app)
                if program:
                    try:
                        return window(action, program, monitor)
                    except RuntimeError:
                        pass
                return str(e)
        words = {"maximize": "Maximize", "minimize": "Minimize", "restore": "Restore",
                 "front": "Bring up", "move": "Move"}
        where = f" to screen {monitor}" if action == "move" and monitor else ""
        return Plan(f"{words[action]}  ·  {app or 'this window'}{where}", run)

    # ---- general tools with live state (rebuild 2026-11-27, part A) ------------------
    # The ids come from jarvis.livestate's snapshot that Claude was shown ("snap"); the
    # work reuses jarvis.wincontrol (tab select / bring up / full screen / checked key
    # presses / the close Confirm and its refusals).

    def _new_tab(self, url: str) -> None:
        self._browse_how(url)                        # no title, no reuse: a fresh tab

    def _keys(self, keys: str, times: int | None = None) -> Plan:
        from . import livestate, wincontrol
        key = livestate.key_spec(keys)
        n = max(1, min(int(times or 1), wincontrol.MAX_TIMES))
        return Plan(f"Press  ·  {wincontrol.key_label(key)}" + (f" x{n}" if n > 1 else ""),
                    lambda: wincontrol.press(key, n))

    set_theme = None             # set by the app: changes the island's look

    listener = None              # set by the app: the mic listener (dictate watches it)
    cancel = None                # set by the app: the stop word's event

    def _dictate(self) -> Plan:
        """"Hey Jarvis, open Wispr Flow" (design note): hands-free dictation that
        stops when he goes quiet and lands on the clipboard (jarvis.wispr)."""
        def run() -> str | None:
            from . import progress, wispr
            return wispr.dictate(self.listener, self.cancel, say=progress.say)
        return Plan("Wispr Flow  ·  dictation", run)

    # ---- Second Brain (jarvis.secondbrain; design note: "whenever I say that
    # activate my second brain to Jarvis, it will open ..."). Jarvis only starts it, asks
    # it to close, and appends lines to its heard file; never open_app (that would find
    # Jarvis's own pythonw window). Not running: the box says so, nothing else happens,
    # and it is never started by an ask or an implement.

    # ---- Relay (jarvis.relayctl; design note). Pause / resume / stop / start /
    # status of his model-suggestion helper: the Relay server's pause endpoints and the
    # desk helper process. Never stops the Relay server itself.

    def _relay_control(self, action: str, minutes: int = 0) -> Plan:
        from . import relayctl
        labels = {"pause": "pausing", "resume": "resuming", "stop": "shutting down",
                  "start": "starting", "status": "checking"}
        return Plan("Relay  ·  " + labels.get(action, action),
                    lambda: relayctl.control(action, int(minutes or 0) or None))

    def _second_brain_off(self) -> Plan | None:
        from . import secondbrain
        if not secondbrain.enabled():
            return Plan("Second Brain  ·  off", lambda: secondbrain.OFF_IN_SETTINGS)
        if not secondbrain.is_running(fresh=True):
            return Plan("Second Brain  ·  not on", lambda: secondbrain.NOT_ON)
        return None

    def _start_second_brain(self) -> Plan:
        from . import secondbrain
        if not secondbrain.enabled():
            return Plan("Second Brain  ·  off", lambda: secondbrain.OFF_IN_SETTINGS)
        if secondbrain.is_running(fresh=True):
            return Plan("Second Brain  ·  already on", lambda: "Second Brain is already on.")
        return Plan("Second Brain  ·  starting", secondbrain.start)

    def _stop_second_brain(self) -> Plan:
        from . import secondbrain
        if not secondbrain.enabled():
            return Plan("Second Brain  ·  off", lambda: secondbrain.OFF_IN_SETTINGS)
        if not secondbrain.is_running(fresh=True):
            return Plan("Second Brain  ·  not on", lambda: "Second Brain isn't on.")

        def run() -> str:
            return "Closing Second Brain." if secondbrain.stop() else "Second Brain isn't on."
        return Plan("Second Brain  ·  closing", run)

    def _second_brain_ask(self, text: str) -> Plan:
        from . import secondbrain
        words = secondbrain.strip_address(text) or " ".join(str(text).split())
        off = self._second_brain_off()
        if off is not None:
            return off

        def run() -> str:
            if not secondbrain.is_running(fresh=True):
                return secondbrain.NOT_ON
            if secondbrain.tell("ask", words):
                return "Asked Second Brain. Its answer shows in its panel."
            return "I couldn't pass that to Second Brain."
        return Plan(f"Second Brain  ·  {words}", run)

    def _second_brain_do(self, which: int = 0) -> Plan:
        """Second Brain carries out a suggestion it already shows with an Implement button
        (an Excel cell with undo, copying text, opening a note). Rule 6: a value typed into
        a field is the easier tier, so it waits for "allowed, allowed" (Claude's default
        2026-11-19, `[second_brain] confirm_do`; the owner may drop it)."""
        from . import secondbrain
        which = int(which or 0)
        off = self._second_brain_off()
        if off is not None:
            return off
        what = "its newest suggestion" if not which else f"suggestion {which}"

        def send() -> str:
            if not secondbrain.is_running(fresh=True):
                return secondbrain.NOT_ON
            if secondbrain.tell("do", which=which):
                return f"Second Brain is carrying out {what}."
            return "I couldn't pass that to Second Brain."
        sb_cfg = (self.cfg.get("second_brain") or {}) if isinstance(
            getattr(self, "cfg", None), dict) else {}
        if sb_cfg.get("confirm_do", True):
            run = lambda: Confirm(f"Have Second Brain carry out {what}?", send,  # noqa: E731
                                  kind="second_brain")
        else:
            run = send
        return Plan(f"Second Brain  ·  implement {what}", run)

    # Box line for each panel button (Second Brain itself does the work).
    _SB_CONTROL = {"pause": ("pause", "Second Brain paused."),
                   "resume": ("resume", "Second Brain is watching again."),
                   "clear": ("clear the panel", "Cleared the panel."),
                   "bring_back": ("bring the cards back", "Bringing the cards back."),
                   "show_me": ("show me", "Pointing at the newest suggestion."),
                   "open_note": ("open the note", "Opening the note."),
                   # 2026-11-20 (owner: "Build the hey jarvis note this thing ... day and
                   # week in review, and presenter mode and model tour").
                   "tour": ("model tour", "Starting the model tour in Second Brain.")}
    _SB_PRESENTER = {"on": "Presenter mode on.", "off": "Presenter mode off.",
                     "": "Switching presenter mode."}

    def _second_brain_control(self, action: str, text: str = "") -> Plan:
        """Second Brain's panel buttons by voice (design note, "Build voice
        commands"): one heard line whose kind is the action. No "allowed, allowed": each
        is undone in one word or only reads / shows (pause / resume watching, a search of
        his notes, clear with 12 s to bring the cards back, point, open his own note).
        2026-11-20: note (his words into his own vault, with what is on screen), review
        (day / week), tour, presenter (on / off / switch): none sends, deletes or pays."""
        from . import secondbrain
        raw = " ".join(str(text or "").split())
        words = raw if action in ("search", "note") else ""
        if action == "review":
            words = "week" if "week" in raw.lower() else "day"
        elif action == "presenter":
            words = raw.lower() if raw.lower() in ("on", "off") else ""
        off = self._second_brain_off()
        if off is not None:
            return off
        if action == "search" and not words:
            return Plan("", lambda: None, ask=secondbrain.ASK_SEARCH)
        if action == "search":
            label, said = f"search {words}", f"Searching your notes for {words}."
        elif action == "note":
            label = f"note: {words}" if words else "note what's on screen"
            said = "Noted in Second Brain." if words else \
                "Noted what's on your screen in Second Brain."
        elif action == "review":
            label = f"{words} in review"
            said = f"Your {words} in review is coming up in Second Brain."
        elif action == "presenter":
            label = f"presenter mode {words or 'switch'}"
            said = self._SB_PRESENTER[words]
        else:
            label, said = self._SB_CONTROL[action]

        def run() -> str:
            if not secondbrain.is_running(fresh=True):
                return secondbrain.NOT_ON
            if secondbrain.tell(action, words):
                return said
            return "I couldn't pass that to Second Brain."
        return Plan(f"Second Brain  ·  {label}", run)

    def _add_task(self, title: str, when: str = "", minutes: int = 0,
                  priority: str = "") -> Plan:
        """A task on his list through the Guardian (jarvis.guardian, design note).
        A write to his account: "allowed, allowed" first (rule 6, `[guardian]
        confirm_add`), never after an unsure wake."""
        from . import guardian
        return guardian.add_plan(title, when, minutes or None, priority,
                                 confirm=guardian.confirm_add(),
                                 allowed=bool(self.screen_allowed))

    def _theme(self, name: str) -> Plan:
        def run() -> str | None:
            if self.set_theme is None:
                return "I can't change the look from here."
            now = self.set_theme(name)
            return f"Switched to the {'Sui' if now == 'sui' else now} theme."
        return Plan(f"Theme  ·  {name}", run)

    # ---- the screen agent (jarvis.agent; design note: "anything that's not on
    # this list doesn't need to get force feeded into it, and rather start solving for it")

    heard: str | None = None     # set by the app: his words, when one action was asked for
    chat_by_name = None          # set by control mode: Old._open_chat (see _chats)
    screen_allowed = True        # set by the app: False after an unsure wake (a design rule)
    # Set by apphooks only for a delete request from his Telegram chat that he OK'd with
    # a typed "allowed, allowed" (design note). Never by voice.
    delete_allowed = False
    # Also set by apphooks only, for every command from his Telegram chat with full access
    # (design note: "Allow putting passwords and sending emails, not money"):
    # remote = the easier tier is OK'd ahead (an "any" grant for the screen agent);
    # secrets_allowed = typing his password / sign-in code into its box; email_allowed =
    # pressing Send on an email (drafts, replies, forwards). Never by voice.
    remote = False
    secrets_allowed = False
    email_allowed = False
    # His typed words (agent.Typed) while a Telegram command runs without limits
    # ([telegram_link] unrestricted, design note), else None. Set by apphooks only.
    typed = None
    agent_report: dict | None = None   # the last screen task, for the command log

    def _hard_ok(self, goal: str, ignore: str = "") -> bool:
        """Every hard-tier part of a screen goal is one this Telegram command may do:
        deleting (after his OK), email, entering a password or code. Never money, posts,
        chat admin, system changes. Voice: only when there is no hard part."""
        from . import agent
        named = agent.typed_kinds(self.typed.words, ignore)[1] if self.typed else ()
        if agent.money_words(goal or "") and "money" not in named:
            return False                    # card / CVV / UPI / PIN / bank words: never
        kinds = agent.hard_kinds(goal, ignore=ignore, screen=True)
        if not kinds:
            return True
        for k in kinds:
            if k in named:
                continue                    # he typed it himself, without limits
            if k == "delete" and self.delete_allowed and not agent.DELETE_NEVER.search(
                    agent._plain(goal)):
                continue
            if k == "email" and self.email_allowed:
                continue
            if k == "security" and self.secrets_allowed and agent.secret_entry(goal):
                continue
            return False
        return True

    def _his_goal(self, goal: str, ignore: str = "") -> str:
        """A goal Claude worded with a hard-tier kind he didn't type: his own words instead."""
        return goal if self.typed is None or self._hard_ok(goal, ignore) else self.typed.words

    _MAILISH = re.compile(r"\b(?:e-?mails?|mails?|gmail|outlook|inbox|repl(?:y|ies)|forward|"
                          r"send|draft)\b", re.I)

    def _remote_grants(self, goal: str, ignore: str = "") -> list[dict]:
        """The whole-task grants of a Telegram command's screen task (jarvis.agent)."""
        from . import agent
        out = []
        if self.delete_allowed and "delete" in agent.hard_kinds(goal, ignore=ignore,
                                                                 screen=True):
            out.append({"kind": "delete"})
        if self.secrets_allowed:
            out.append({"kind": "secret"})
        if self.email_allowed and self._MAILISH.search(goal or ""):
            out.append({"kind": "email"})
        if self.remote:
            out.append({"kind": "any"})
        if self.typed is not None:
            asked, named = agent.typed_kinds(self.typed.words, ignore)
            out.append({"kind": "typed", "word": " ".join(sorted(asked)),
                        "named": " ".join(sorted(named)), "said": self.typed.words})
        return out

    def _screen_ready(self) -> bool:
        from . import eyes
        return bool(self.screen_allowed and eyes.get() is not None
                    and (self.cfg.get("agent") or {}).get("enabled", True))

    def _screen_task(self, goal: str) -> Plan:
        """What only a typed "allowed, allowed" opens (Telegram: deleting, sending an email, a typed password), done on
        screen by the older agent, which knows that OK. Everything else is the small agent's (jarvis.small)."""
        from . import agent
        goal = self._his_goal(" ".join(str(goal).split()))
        label = f"On screen  ·  {goal}"           # whole: the box grows (a design rule)
        hard = agent.hard_request(goal, screen=True)
        if hard and self._hard_ok(goal):
            hard = None                     # OK'd from Telegram: _run_screen grants it
        elif not hard and self.remote and not self._hard_ok(goal):
            hard = "money"                  # card / CVV / UPI words from Telegram
        if hard:
            log.info("screen task %r is hard tier (%s): refused", goal, hard)
            return Plan(label, lambda: agent.HARD_MSG)
        if agent.easy_request(goal) and not self.remote:
            return Plan(label, lambda: self._ask_first(goal, None))
        return Plan(label, lambda: self._run_screen(goal, None))

    # The words for "the window in front" (no app named).
    _FRONT = ("", "it", "this", "screen", "window", "front", "this window", "current",
              "the window")

    @staticmethod
    def _open_settings(page: str) -> None:
        """Windows Settings on that page (tests replace it)."""
        try:
            timing.effect()
            os.startfile(f"ms-settings:{page}")
            time.sleep(0.6)
        except Exception:
            log.debug("couldn't open ms-settings:%s", page, exc_info=True)

    def _ask_first(self, goal: str, app: str | None) -> Confirm:
        """An easier-tier goal ("close this tab", "turn on dark mode"): "allowed,
        allowed" first, for one action of that kind, bound to the window in front and its
        page when no app is named."""
        from . import agent
        kind = agent.easy_request(goal)
        grant = dict({"kind": kind}, **self._bind(app))
        return Confirm(f"{goal[:1].upper()}{goal[1:].rstrip('.?!')}?",
                       lambda: self._run_screen(goal, app, [grant]),
                       agent.confirm_kind(kind, goal, goal))

    def _bind(self, app: str | None) -> dict:
        """{"hwnd", "host"} of the window in front, read as he's asked, when the task
        works in the window in front (no app named): his OK covers that window and page
        only. A named app is found again by name."""
        if re.sub(r"[^a-z ]", "", str(app or "").lower()).strip() not in self._FRONT:
            return {}
        try:
            hwnd, host = self._front_now()
        except Exception:
            log.debug("couldn't read the window in front", exc_info=True)
            return {}
        return {"hwnd": int(hwnd), "host": host} if hwnd else {}

    @staticmethod
    def _front_now() -> tuple[int, str]:
        """(the window in front, its page's host). Read only; tests replace it."""
        from . import agent
        d = agent.Desktop()
        hwnd = d.foreground()
        if not hwnd or d.is_shell(hwnd):
            return 0, ""
        return int(hwnd), agent.page_host(d.url(hwnd))

    def _run_screen(self, goal: str, app: str | None = None,
                    grants: list | None = None) -> object:
        """Hand the goal to the screen agent in that app's window (Netflix / YouTube tabs
        are brought up first). Returns the message for the box, or a Confirm when it
        reached an easier-tier action (the re-run gets only that one new grant, bound to
        the window, page and control it asked about).

        Every way into the agent comes through here (review 2026-11-18: the fallback after
        a fixed action skipped the tiers): a hard-tier goal is refused, and an
        easier-tier one asks "allowed, allowed" first unless he already said it."""
        from . import agent, guided, progress, spend
        if self.cancel is not None and self.cancel.is_set():
            return None
        if guided.refuses("screen_task", {"goal": goal, "app": app}):
            return guided.REFUSED               # also as another action's fallback

        def field(g, k, default=""):
            return getattr(g, k, default) if isinstance(g, agent.Grant) else \
                dict(g).get(k, default)
        # A confirmed message's own words don't make the goal hard ("I'll pay later").
        typed = " ".join(str(field(g, "text")) for g in grants or [])
        if self.typed is not None:
            # Claude sees no password: SECRET1 stands for it in the goal and the message.
            goal, typed = self.typed.hide(goal), self.typed.hide(typed)
            grants = [dict(g, text=self.typed.hide(g["text"])) if isinstance(g, dict) and
                      g.get("text") else g for g in grants or []]
            goal = self._his_goal(goal, typed)
        hard = agent.hard_request(goal, ignore=typed, screen=True)
        if (hard or self.remote) and not self._hard_ok(goal, typed):
            log.info("screen task %r is hard tier (%s): refused", goal, hard)
            self.agent_report = self._no_screen_task(goal, app, agent.HARD_MSG)
            return agent.HARD_MSG
        # His Telegram chat (2026-11-22): deleting after his typed "allowed, allowed",
        # his password, sending email and the easier tier, for this whole task.
        extra = self._remote_grants(goal, typed)
        have = {field(g, "kind") for g in grants or []}
        extra = [g for g in extra if g["kind"] not in have]
        if extra:
            log.info("screen task %r: OK'd from Telegram: %s", goal,
                     ", ".join(g["kind"] for g in extra))
            grants = list(grants or []) + extra
        if not grants and agent.easy_request(goal):
            log.info("screen task %r is the easier tier: asking first", goal)
            return self._ask_first(goal, app)
        if str(app or "").lower() in ("settings", "windows settings", "system settings"):
            page = settings_page(goal)
            if page:
                self._open_settings(page)
        window, problem = self._screen_window(app)
        if problem:
            self.agent_report = self._no_screen_task(goal, app, problem)
            return problem
        bound = next((int(field(g, "hwnd", 0) or 0) for g in grants or []
                      if field(g, "hwnd", 0)), 0)
        if window is None and bound:
            window = bound                      # the window he said "allowed" for
        switches = self._switch_limit()
        task = agent.ScreenTask(goal, window, progress.say, self.cancel,
                                cfg=self.cfg.get("agent"), grants=grants,
                                command=spend.current_command(), switch_apps=switches,
                                opener=self._switch_open if switches else None,
                                **({"secrets": self.typed.secrets} if self.typed else {}))
        res = task.run()
        self.agent_report = {"goal": goal, "app": app or "", "done": res.done,
                             "message": res.message, "steps": res.steps,
                             "cost": round(res.cost, 5),
                             "tries": [f"{t.tier}: {t.status}" for t in res.tries],
                             "grants": [g.describe() for g in task.grants]}
        if not res.confirm:
            timing.saw(res.done)             # it looked at the screen before it said so
        if getattr(task, "switched", None):
            self.agent_report["switched"] = list(task.switched)   # program names only
        if res.confirm:
            c = res.confirm
            new = {"kind": c["kind"], "text": c.get("text", ""), "word": c.get("word", ""),
                   "label": c.get("label", ""), "hwnd": c.get("hwnd", 0) or 0,
                   "host": c.get("host", "")}
            self.agent_report["asks"] = c["question"]

            def resume():
                # Typing he didn't say "allowed" for: typed only, no Enter after it.
                return self._run_screen(goal, app, [dict(new, enter=not (
                    ask.given and c["kind"] == "type"))])
            ask = Confirm(c["question"], resume, agent.confirm_kind(
                c["kind"], c["question"], goal, new["text"]))
            return ask
        return res.message

    @staticmethod
    def _no_screen_task(goal: str, app: str | None, why: str) -> dict:
        """The log's report of a screen task that never started: not done."""
        return {"goal": goal, "app": app or "", "done": False, "message": why, "steps": 0,
                "cost": 0.0, "tries": [], "grants": []}

    def _switch_limit(self) -> int:
        """How many times a screen task may move to another app: only a task from his
        Telegram chat with full access (`remote`; design note: "it's fine if it
        switches apps through the Telegram thing"), `[agent] remote_switch_apps` on,
        at most `remote_max_switches`. 0 for every voice task."""
        if not self.remote:
            return 0
        a = (self.cfg.get("agent") or {}) if isinstance(getattr(self, "cfg", None),
                                                       dict) else {}
        if not a.get("remote_switch_apps", True):
            return 0
        try:
            return max(0, int(a.get("remote_max_switches", 3)))
        except (TypeError, ValueError):
            return 0

    def _switch_open(self, name: str) -> None:
        """Opens an app the screen task names and wants (Telegram only): a web app in
        Brave (its tab reused), else the installed app. The never-list is checked again
        on the app found."""
        from . import agent
        why = agent.switch_refusal(name)
        his = self.typed is not None and agent.ScreenTask._names_in(name, self.typed.words)
        if why and not his:
            raise ToolError(why)
        site = web_app(name, self.cfg)
        if site is not None:
            label, url, title = site
            if agent.switch_refusal(label) and not his:
                raise ToolError(agent.switch_refusal(label))
            self._browse_how(url, title)
            return
        app = self.find_app(name)
        if app is None:
            raise ToolError(self._no_app(name))
        exe = (_app_exe(app) or "").replace("/", "\\").rsplit("\\", 1)[-1].lower()
        if not his and (agent.switch_refusal(str(app.get("Name", ""))) or
                        exe in agent.BLOCKED_EXES):
            raise ToolError(agent.switch_refusal(str(app.get("Name", "")))
                            or "Jarvis never switches to a system tool.")
        self._launch_app(app, self.cancel)

    @classmethod
    def _screen_window(cls, app: str | None):
        """(window for the agent, problem): an app name or handle, None = the window in
        front. Netflix and YouTube: their tab is shown and Brave brought up first."""
        a = re.sub(r"[^a-z ]", "", str(app or "").lower()).strip()
        if a in cls._FRONT:
            return None, None
        if a in ("netflix", "youtube"):
            from .control import target_window
            try:
                return target_window(a), None
            except RuntimeError as e:
                buf = ctypes.create_unicode_buffer(300)
                user32.GetWindowTextW(user32.GetForegroundWindow(), buf, 300)
                if a == "youtube" and " - YouTube" in buf.value:
                    return None, None             # a YouTube list page in front
                return None, str(e)
        if a in ("vlc", "video player", "player", "media player"):
            return "video player", None
        if a in ("apple tv", "appletv", "apple tv app"):
            from . import appletv                 # its own window (jarvis.appletv)
            hwnd = appletv.DESKTOP.window()
            return (int(hwnd), None) if hwnd else (None, "Apple TV isn't open.")
        if a in ("browser", "brave") or whichbrowser.is_it(a):
            return "brave", None
        if a in ("settings", "windows settings", "system settings"):
            # Windows Settings: opened if it isn't (opening it changes nothing; the
            # agent asks before any change, and its security pages are never touched).
            from .control import find_window
            try:
                hwnd = find_window("settings")
                if not hwnd:
                    timing.effect()
                    os.startfile("ms-settings:")
                    for _ in range(15):
                        time.sleep(0.2)
                        hwnd = find_window("settings")
                        if hwnd:
                            break
                if hwnd:
                    return int(hwnd), None
            except Exception:
                log.debug("couldn't open Windows Settings", exc_info=True)
            return None, "I couldn't open Windows Settings."
        return str(app), None

    def _fail_if_couldnt(self, run):
        """The fixed action; a result saying it couldn't is Failed, so another way is tried (rule 23:
        never "do it yourself")."""
        def run_or_failed():
            out = run()
            if isinstance(out, str) and _COULDNT.search(out) and not _NOTHING_TO_DO.search(out) \
                    and not (self.cancel is not None and self.cancel.is_set()):
                return Failed(out)
            return out
        return run_or_failed

    def _appletv(self, op: str, title: str = "", seconds: int | None = None) -> Plan:
        """The Apple TV app (jarvis.appletv, design note: "Apple TV should run
        on the Apple TV app on my PC, not the Apple TV browser")."""
        from . import appletv
        return appletv.make_plan(op, title, seconds, tools=self)

    def _ignore(self) -> Plan:
        return Plan("", lambda: None)

    def _jarvis_shutdown(self) -> Plan:
        return Plan("Turning Jarvis off. Start it again from the desktop or the Start menu.",
                    lambda: None, shutdown=True)
