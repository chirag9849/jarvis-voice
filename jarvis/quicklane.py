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

- (2026-12-25, his log 4-25 Dec) "Shift to third monitor", "... into third monitor",
  "shift the open settings / the settings tab / the Cloudflare app to third monitor",
  "shift Audacity" (an installed app without its version), "open record box" (heard for
  rekordbox), "press reload", "change my speaker to sound slick four" (a sound output
  Windows has). "Shift everything" is not here: it is every window, not one.
- (2026-12-25, his log 17 Nov - 17 Dec) Second Brain on / off and its buttons, a named song
  on Spotify, a named title on Netflix, "season N episode M" (either order) from his files,
  the nth song of a named list / nth video on this page, "open Wispr Flow", Wi-Fi by name,
  what the API cost, more ways to say his liked songs.

Quality first: the whole request must be one of these shapes (anchored patterns, no
"and then"), the app a known one, the second hearing must say the same or (a fixed
shape only, never a search or a title) ask for nothing itself (`_together`), and the result goes through the same after-checks as Claude's choice
(`brain.sanity_check`); anything else goes to Claude as before. Called from the habit
lane's hook (`app._habit_lane`), so voice, Telegram and the split's parts all use it.
"""
from __future__ import annotations

import functools
import logging
import re
import time

from . import soundalike, whichbrowser

log = logging.getLogger(__name__)

LAST: dict = {}
_ON = False          # app._startup turns it on ([quick] enabled); tests that want it too
_NAMES = tuple       # gives the names of the installed apps (Tools' own index)
_OUTPUTS = tuple     # gives the names of Windows' active sound outputs


def enable(on: bool = True, names=None, outputs=None) -> None:
    global _ON, _NAMES, _OUTPUTS
    _ON, _NAMES, _OUTPUTS = bool(on), names or tuple, outputs or tuple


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


# Two names he says often, as his mic writes them (25 Dec 2026, his log since 17 Nov).
_HEARD_AS = [(re.compile(r"^(?:cloud|clod|claud)(?: ai)?$"), "claude"),
             (re.compile(r"^(?:(?:fly|fight|fire|pile|ai|windows) explorer|"
                         r"(?:file|fly|fight|fire|pile) loader)$"), "file explorer")]


def _app(words: str) -> str | None:
    w = re.sub(r"^(?:my |the |this |that )", "", words.strip())
    w = re.sub(r" (?:app|application|window)$", "", w)
    w = next((name for rx, name in _HEARD_AS if rx.match(w)), w)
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


# A version at the end of an app's name ("audacity 4 0", "rekordbox 7") isn't said.
_VERSION = re.compile(r"(?: \d+)+$")
_VERSION_SHOWN = re.compile(r"(?: \d+(?:\.\d+)*)+$")
# The whole name heard as other words ("record box" = rekordbox, 0.96; 25 Dec 2026).
SOUND_APP = 0.95
SOUND_APP_LEN = 7            # shorter names sound like too many ordinary words


def _refused(words: str) -> bool:
    from .tools import APP_BLOCKLIST
    return bool(_NOT_INSTALLED.match(words) or APP_BLOCKLIST.search(words))


@functools.lru_cache(4)          # the same ~300 names for every command (1 ms)
def _by_name(names: tuple) -> tuple[dict, list]:
    """({normalized name: name}, [(its letters, their sound, name)]) of the installed apps."""
    full = {_norm(n): n for n in names}
    keys = [(_VERSION.sub("", key).replace(" ", ""), name) for key, name in full.items()]
    return full, [(k, soundalike.code(k), name) for k, name in keys]


def _installed(words: str) -> str | None:
    """The installed app these words name in full ("chrome" = "Google Chrome", "vlc" =
    "VLC media player", "audacity" = "Audacity 4.0", "record box" = "rekordbox 7"), else
    None: never a guess from part of a name."""
    w = re.sub(r"^(?:my |the )", "", words.strip())
    w = re.sub(r" (?:app|application|window)$", "", w)
    if not w or _refused(w):
        return None
    names, keys = _by_name(tuple(_NAMES()))
    for full in (w, *(f"{m} {w}" for m in _MAKERS), f"{w} media player"):
        if full in names:
            return names[full]
    said, hits = w.replace(" ", ""), set()
    sound = soundalike.code(said)
    for k, c, name in keys:
        # SOUND_APP needs (nearly) the same sound code: up to 12 letters not one may differ.
        # So the slow score is only asked then (25 Dec 2026: 30 ms -> 1 ms).
        if k == said or (len(said) >= SOUND_APP_LEN and
                         (c == sound or len(sound) > 12
                          and abs(len(c) - len(sound)) <= len(sound) // 12) and
                         soundalike.score(said, k) >= SOUND_APP):
            hits.add(name)
    name = hits.pop() if len(hits) == 1 else None
    return name if name and not _refused(_norm(name)) else None


# Websites Jarvis knows whose name is also an everyday word, a chat or his mail.
_NOT_A_SITE = frozenset({"drive", "docs", "sheets", "tasks", "my tasks", "to do", "todo", "teams",
                         "outlook", "outlook mail", "outlook email", "hotmail", "openai"})
_IN_BROWSER = re.compile(r" (?:in|on) (?:the |my )?(?:brave|browser)(?: browser)?$")


def _site(words: str) -> str | None:
    """The website of tools.WEB_APPS with exactly this name ("google", "reddit in Brave"), as
    Jarvis shows it. Chat apps may be a program here: only without "in Brave"."""
    from .tools import APP_ONLY, CHAT_WEB, WEB_APPS
    w = _IN_BROWSER.sub("", words.strip())
    if w in _NOT_A_SITE or w in APP_ONLY:
        return None
    label = next((site[0] for names, site in WEB_APPS if w in names), None)
    return None if label in CHAT_WEB and w != words.strip() else label


_APP_IN = [(name, re.compile(rf"\b(?:{words})\b")) for name, words in APPS.items()
           if name not in ("Settings", "Calendar", "File Explorer")]     # everyday words


def apps_in(t: str) -> set[str]:
    """The apps these (normalized) words name anywhere: known ones and installed ones."""
    got = {name for name, rx in _APP_IN if rx.search(t)}
    for n in _NAMES():
        key = _VERSION.sub("", _norm(n))
        key = re.sub(rf"^(?:{'|'.join(_MAKERS)}) ", "", key)          # "Microsoft Teams"
        if len(key) >= 4 and f" {key} " in f" {t} " and _app(key) not in got:
            got.add(_app(key) or key)
    return got


def _movable(who: str) -> str | None:
    """The app or folder window these words name, for a move to another screen."""
    who = re.sub(r"^(?:(?:the|my) )?open ", "", who)      # "the open settings"
    who = re.sub(r" tab$", "", who)                       # "the settings tab"
    if re.fullmatch(r"(?:the |my )?second brain(?: screen| window)?", who):
        return "Second Brain"
    app = _app(who)
    if app:
        return app
    f = re.fullmatch(rf"(?:the |my )?{_FOLDER_RX} folder", who)
    if f:
        return f"{_FOLDERS[f.group('folder').removesuffix('s')]} folder"
    name = _installed(who)
    if name is None:
        # "the Cloudflare app": he says it's an app, and one installed app starts so.
        m = re.fullmatch(r"(?:the |my )?([a-z0-9 ]+) (?:app|application)", who)
        said = m.group(1).replace(" ", "") if m else ""   # "cloud flare" = "Cloudflare"
        if len(said) >= 5:
            hits = [n for n in _NAMES() if _norm(n).split()[:1] == [said]]
            if len(hits) == 1 and not _refused(_norm(hits[0])):
                name = hits[0]
    return _VERSION_SHOWN.sub("", name) if name else None


def _speaker(words: str) -> str | None:
    """The one sound output these words name, as Jarvis shows it, else None."""
    from .tools import _short_device
    try:
        outputs = [_short_device(n) for n in _OUTPUTS()]
    except Exception:
        log.debug("couldn't list the sound outputs", exc_info=True)
        return None
    return soundalike.pick_device(words, outputs)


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
_MOVE = re.compile(rf"^(?:move|shift|transfer|bring|put|send|take|throw|drag) (?P<app>.+?) "
                   rf"(?:to|on|onto|over to|in|into) {_SCREEN}$")
# "Shift to third monitor": the window in front.
_MOVE_FRONT = re.compile(rf"^(?:move|shift) (?:to|over to|into) {_SCREEN}$")
# "to third one", "third minor", "monitor screen 1": the end of a move, as his mic writes it
# (25 Dec 2026, 11-24 Dec in his log).
_LOOSE_SCREEN = re.compile(r"^(?P<do>(?:move|shift|transfer|bring|put|send) (?!(?:this|that|it)\b).+ "
                           r"(?:to|on|onto) (?:the |my )?(?:first|second|third)) (?:one|minor|miner|mon)$")
_SCREEN_TWICE = re.compile(r"(?<!this tab to )(?<!that tab to )\b(?:monitor|screen|display) (?=(?:monitor|screen|display) (?:\d|one|two|three)$)")
# "Brave ko teesre monitor pe le jao", "Spotify third monitor pe kholo".
_HI_NTH = {"pehle": "first", "pehli": "first", "dusre": "second", "doosre": "second", "dusri": "second",
           "doosri": "second", "teesre": "third", "tisre": "third", "teesri": "third", "tisri": "third"}
_HI_WHERE = (rf"(?:(?P<n>first|second|third|{'|'.join(_HI_NTH)}) (?:monitor|screen|display)|"
             r"(?:monitor|screen|display) (?P<d>[123])|(?P<p>projector)) (?:pe|par|pr|me|mein)")
_HI_MOVE = (r"(?:(?P<open>kholo|khol do|open karo|open kar do)|le jao|le aao|la do|dalo|daalo|dal do|"
            r"daal do|karo|kar do|bhejo|bhej do|rakho|rakh do|(?:shift|move) (?:karo|kar do))")
_HI_SCREEN = [re.compile(rf"^(?P<app>.+?) (?:ko )?{_HI_WHERE} {_HI_MOVE}$"),
              re.compile(rf"^{_HI_WHERE} (?P<app>.+?) (?:ko )?{_HI_MOVE}$")]


def _in_english(t: str) -> str:
    """A move or "open on a screen" with the screen said loosely or in Hindi, in the words the
    shapes below know."""
    m = next((m for rx in _HI_SCREEN if (m := rx.match(t))), None)
    if m:
        where = f"monitor {m['d']}" if m["d"] else "projector" if m["p"] else \
            f"{_HI_NTH.get(m['n'], m['n'])} monitor"
        return f"{'open' if m['open'] else 'move'} {m['app']} {'on' if m['open'] else 'to'} {where}"
    return _LOOSE_SCREEN.sub(r"\g<do> monitor", _SCREEN_TWICE.sub("", t))


_SPEAKER = re.compile(r"^(?:change|switch|set|shift|move) (?:the |my )?"
                      r"(?:speakers?|audio|sound|audio output|sound output|output)(?: device)? "
                      r"to (?:the |my )?(?P<dev>.{1,40})$")
# "shifted to third monitor" is how a second hearing has his "shift it ..." (22 Dec 2026).
_PAST = re.compile(r"(?i)^\W*(shift|move)(?:ed|d)\b")
_OPEN = re.compile(rf"^(?:open|launch|start|open up|bring up) (?P<app>.+?)"
                   rf"(?: (?:on|in) {_SCREEN})?$")
_KHOLO = re.compile(r"^(?P<app>.+?) (?:kholo|khol do|khol|chalu kar(?:o| do)|open kar(?:o| do))$")
_HI_SEARCH = r"(?:search|dhoondo|dhundo|dhoondho)(?: (?:karo|kar do|karna))?"
_SEARCH_YT = [
    # "YouTube pe lofi search karo" (25 Dec 2026).
    re.compile(rf"^you ?tube (?:pe|par|pr|me|mein) (?P<q>.+?) {_HI_SEARCH}$"),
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
    # "Google pe weather search karo" searched "pe weather search karo" (25 Dec 2026).
    re.compile(rf"^(?:google|net|internet) (?:pe|par|pr|me|mein) (?P<q>.+?) {_HI_SEARCH}$"),
    re.compile(r"^(?:search (?:the web|the internet|google) for|(?:search for|search up|search|"
               r"google|look up)(?: (?:on|in) (?:google|the web|the internet)(?: for)?)?) (?P<q>.+?)"
               r"(?: on (?:google|the web|the internet))?$"),
]
# "Google Maps" / "Google Chrome" is a thing to open, "Google is down" a remark; "google
# <anything else>" is a search. "Google opened a new office here" searched for it (25 Dec 2026,
# rule 27), so what a company does is a remark too: real verbs, as "speed test", "united
# airlines", "will smith" and "can dogs eat rice" are searches.
_DID = (r"(?:opened|launched|released|announced|unveiled|introduced|revealed|changed|removed|deleted|"
        r"hired|moved|started|ended|bought|acquired|sued|fined|crashed|helped|asked|refused|denied|"
        r"agreed|decided|promised|tried|called|emailed|mailed|replied|showed|turned|dropped|increased|"
        r"lowered|partnered|tracked|collected|disabled|enabled|reported|claimed|confirmed|warned|"
        r"admitted|logged|suggested|recommended|redirected|accepted|offered|cancell?ed|"
        r"said|says|makes|made (?!in )|knows|told|paid|gave|took|went|sent|won|"
        r"got (?:a|an|the|me|it|us|my|his|hacked|fined|sued|worse|better|slow|rid)|"
        # These also begin a name ("fixed deposit rates", "banned books", "closed captions").
        r"(?:closed|fixed|updated|upgraded|added|fired|stopped|killed|invested|banned|blocked|failed|"
        r"worked|learned|delayed|raised|reduced|signed|leaked|suspended|charged|locked|loaded|"
        r"finished|rejected|used|wanted|needed|lost)(?=$| (?:to|a|an|the|my|me|our|his|her|their|its?|"
        r"us|them|this|that|some|all|more|another|down|again|today|yesterday|last|\d+)\b))")
_DO = (r"(?:not|never|also|soon|now|probably|still|be|have|do|open|close|launch|release|announce|update|"
       r"change|remove|delete|add|fix|fire|hire|move|stop|start|end|kill|buy|sell|invest|sue|ban|block|"
       r"fail|crash|work|help|ask|refuse|tell|know|show|find|give|take|get|make|let|pay|charge|need|"
       r"want|say|send|call|win|lose|see|track|read|hear|that|this|so|everything|anything)")
_GOOGLE_NOT_SEARCH = re.compile(
    r"^google (?:chrome|maps?|docs?|drive|sheets?|slides?|photos?|calendar|meet|earth|"
    r"translate|play|keep|pay|home|assistant|tasks|account|classroom|lens|news|is|was|has|"
    r"isn't|doesn't|won't|pe|par|pr|me|mein|ko|ka|ki|hai|"
    rf"(?:just |also |finally |already )?{_DID}|(?:will|can|does|did|just) {_DO}|"
    r"(?:will|can|does|did)$)\b")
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
# ---- more shapes that still waited for Claude (25 Dec 2026, his log 17 Nov - 17 Dec) ------
_SPOTIFY_X = re.compile(r"^(?:play|put on|start) (?P<q>.+?) (?:on|in|from) (?:my )?spotify$")
# "Open body cam footage on YouTube": the channel, or the search (tools._youtube_open).
_YOUTUBE_X = re.compile(r"^open (?:up )?(?P<q>.+?) (?:on|in|from) (?:my )?you ?tube$")
# Parts of the site or its player: opened there, not looked up as a name (25 Dec 2026).
_SITE_PART = re.compile(
    r"^(?:(?:the|my|this|your) )?(?:video'?s? )?(?:(?:comments?|description|live chat|replies)\b.*|"
    r"(?:settings|subtitles?|(?:closed )?captions?|audio|quality|speed|playback speed|menu|"
    r"chat|transcript|chapters|queue|notifications?|account|profiles?|search(?: bar| box)?|"
    r"home(?: ?page)?|history|downloads?|subscriptions?|library|watch ?list|list|trending|explore)"
    r"(?: (?:page|section|menu|box|tab|panel|list|settings|options))?)$")
_BY_ARTIST = re.compile(r"^(?:some )?(?:songs|music|tracks) (?:by|from|of) (?P<q>.+)$")
_NETFLIX_X = [re.compile(r"^(?:play|open|watch|start|put on|begin) (?P<q>.+?) on (?:my )?netflix$"),
              # The comma is what tells a title from "play Netflix again".
              re.compile(r"^(?:play|open|watch|put on) netflix(?:, | and (?:play|watch|start|"
                         r"begin|put on) )(?P<q>.+)$")]
# Not one name to look up: "something", "my playlist", "a movie", "the next episode",
# "the third song", "... in full screen". Claude decides those.
_NOT_A_NAME = re.compile(
    r"^(?:some(?:thing|one)?|any(?:thing)?|and|it|this|that|these|those|my|his|her|their|your|next|"
    r"last|latest|new(?:est)?|previous|random|more|other|another|again|music|"
    r"(?:the )?(?:next|last|latest|newest|previous|same|first|second|third|fourth|fifth|"
    r"\d+(?:st|nd|rd|th)) .+)\b|"
    r"^(?:(?:a|an|the) )?(?:[\w'-]+ )?(?:songs?|music|tracks?|movies?|films?|shows?|series|"
    r"episodes?|videos?|playlists?|albums?|podcasts?|mix|radio)$|"
    r"\b(?:playlists?|albums?|podcasts?|shuffle|liked|likes|top \d+|songs|full ?screen|"
    r"monitor|projector|volume|youtube|netflix|spotify|then|and (?:open|pause|play|turn|set|"
    r"close|move|shift))\b|"
    # A time, a yes / no / wait or an order is not a title (25 Dec 2026, a review: "Play X at
    # 5 pm on Spotify" played at once, "Open Netflix, log out" looked for "log out").
    r"\b(?:at (?:\d|noon|night|midnight|one|two|three|four|five|six|seven|eight|nine|ten|"
    r"eleven|twelve)|(?:in|for|after) (?:\d+|an?|one|two|three|five|ten|fifteen|twenty|thirty|"
    r"half an|some|few|a few) (?:sec\w*|min\w*|hours?|while|bit|days?)|later|tomorrow|tonight|"
    r"today|now|(?:this|in the) (?:morning|afternoon|evening|night|weekend)|(?:after|before|once|when|until|"
    r"till|if|unless) .+|on (?:mon|tues|wednes|thurs|fri|satur|sun)day|don'?t|do not|instead|"
    r"\d+ ?[ap] ?m)\b|\b(?:no|wait|please|actually|stop|not|too|loud)$|"
    r"^(?:yes|yeah|yep|no|nope|nah|nahi|wait|ok|okay|please|sorry|hey|actually|never ?mind|not|"
    r"open|close|log|sign|pause|stop|play|resume|continue|mute|unmute|turn|switch|set|skip|go|"
    r"show|search|find|look|shift|move|bring|put|minimi[sz]e|maximi[sz]e|quit|exit|leave|delete|"
    r"remove|cancel|restart|refresh|reload|rewind|download|sign|scroll|click|press|type|tell|"
    r"make|check|add|remind|increase|decrease|lower|raise|select|choose|is|are|was|what|who|"
    r"why|how|where|which|can|could|should|will|i|we|you|he|she|they)\b")
# Hands-free dictation by its app's name: "Open Wispr Flow", as his mic writes it.
_DICTATE = re.compile(r"^(?:open|start|launch|run|activate|turn on) (?:up )?(?:the |my )?"
                      r"(?:wispr|whisper|wisper|whispr) ?flow(?: app)?$")
_WIFI = re.compile(r"^(?:change|switch|connect|shift|move) (?:my |the )?(?:wi-?fi|wi fi|internet|"
                   r"network)(?: connection| network)? (?:to|with) (?:the )?(?!(?:off|on)$)(?P<n>.{2,40}?)"
                   r"(?: (?:wi-?fi|network))?$")
_FROM_FILES = re.compile(r"^(?P<t>(?:play|watch|start|put on|open) .+?),? (?:from|on|in|off) "
                         r"(?:my |the |this )?(?:files?|pc|computer|laptop|drives?|hard drive|"
                         r"downloads)$")
_NTH = r"(?:\d{1,2}(?:st|nd|rd|th)|first|second|third|fourth|fifth|sixth|seventh|eighth|ninth|tenth)"
_NTH_SONG = re.compile(rf"^(?:play|put on|start) (?:the |my )?{_NTH} (?:song|track) (?:from|on|in|"
                       r"of) (?:my |the )?[\w' -]{2,30}?(?: songs| playlist)$")
_NTH_VIDEO = re.compile(rf"^(?:play|open|start|watch|click(?: on)?) (?:the )?{_NTH} (?:video|one|"
                        r"result) (?:from|on|in|of) (?:this|the|my) (?:youtube )?(?:list|page|"
                        r"screen|results)$")

# "Liked songs" is heard as "light / live / line / like songs" (his log 21-24 Nov; 24 Nov
# 00:51 Claude played a playlist called "light songs"), so those count as it too.
LIKED_WORDS = r"(?:liked|like|likes|light|lite|lights|live|line|lied|lyked|life|lifes)"
_LIKED = re.compile(rf"^(?:open spotify and )?(?:(?:play|put on|start|shuffle)(?: spotify(?: and)?)?(?:(?: (?:some )?(?:songs|"
                    rf"music|tracks))? from)? (?:my |the )?|go to my ){LIKED_WORDS} songs"
                    rf"(?: playlist)?(?: on spotify)?(?: (?:on|in|with) shuffl(?:e|ing))?"
                    rf"(?: on spotify)?$|^play my liked song(?: on spotify)?$")


# Tab and page keys, only while Brave is in front (22 Dec 2026): (what he says, the action).
_KEYS = [(re.compile(rf"^(?:{rx})(?: please| now)?$"), action) for rx, action in (
    (r"(?:go to |switch to )?(?:the )?next tab", "next_tab"),
    (r"(?:go to |switch to )?(?:the )?(?:previous|last used) tab", "previous_tab"),
    (r"(?:open |make )?(?:a |the )?new tab|go to a new tab|(?:open |make )?another tab|"
     r"(?:ek )?(?:naya|nayi|new) tab (?:kholo|khol do|open karo|open kar do)", "new_tab"),
    (r"(?:reopen|open again) (?:the |that |my )?(?:last |closed )*tab(?: (?:again|i closed))?",
     "reopen_closed_tab"),
    (r"(?:(?:press|hit) )?(?:refresh|reload)(?: (?:the|this) (?:page|tab|site|website))?",
     "reload"),
    (r"go back(?: (?:a|one) page| to the (?:previous|last) page)?", "page_back"),
    (r"go forward(?: (?:a|one) page)?", "page_forward"),
    (r"zoom in", "zoom_in"), (r"zoom out", "zoom_out"))]


# With the browser named, whatever is in front (25 Dec 2026: "open a new tab in Brave").
_NEW_TAB_NAMED = re.compile(r"^(?:(?:open |make )?(?:a |the )?new|go to a new) tab (?:in|on) (?:the |my )?"
                            r"(?P<app>.+)$")
# The box's look. "Teams" is how one hearing writes "themes" (his log, 18 Nov): decide().
# "Switch to themes" may be the app Teams: only "to the next / other theme" is the look.
_THEME = re.compile(r"^(?:(?:switch|change|toggle) (?:(?:to )?(?:the |my |your )?(?:next |other )|"
                    r"(?:the |my |your )?)themes?|"
                    r"next theme|theme (?:badlo|badal do|change karo|change kar do)|"
                    r"(?:switch|change)(?: the theme)? to (?:the )?(?P<name>glass|sui)(?: theme)?)$")


def _brave_in_front() -> bool:
    from . import wincontrol
    try:
        w = wincontrol.WORLD
        return w.exe_of(w.pid_of(w.foreground())) == whichbrowser.exe()
    except Exception:
        return False


@functools.lru_cache(4096)       # the installed apps' names, over and over (300 of them: 5 ms)
def _norm(text: str) -> str:
    from .commands import normalize
    from .fastlane import no_um
    return no_um(normalize(text or ""))


def _said(text: str, low_part: str) -> str:
    """The words of `low_part` in his hearing's own letters (names keep their case)."""
    parts = [p for p in re.split(r"[^a-z0-9\x80-\U0010ffff]+", low_part) if p]   # any script
    if not parts:
        return low_part
    m = re.search(r"(?<!\w)" + r"[\W_]+".join(re.escape(p) for p in parts) + r"(?!\w)", text or "",
                  re.I)
    return m.group(0) if m else low_part


def _named_media(text: str, t: str) -> tuple | None:
    """A song on Spotify or a title on Netflix, both named; an episode from his files."""
    from . import brain
    from .fastlane import no_um
    m = _FROM_FILES.match(t)
    if m:
        title = brain.episode_title_in(_said(text, m.group("t")))
        return ("open_place", {"query": title, "kind": "file"}, "episode") if title else None
    m = _SPOTIFY_X.match(t)
    if m:
        artist = _BY_ARTIST.match(m.group("q"))
        q = (artist or m).group("q")
        if _NOT_A_NAME.search(q) or not brain.content_words(q):
            return None
        return "spotify_play", {"query": _said(text, q),
                                "kind": "artist" if artist else "track"}, "song"
    plain = no_um(re.sub(r"\s+", " ", re.sub(r"[.!?;:\"]+", " ", text.lower())).strip())
    for rx, words in zip(_NETFLIX_X, (t, plain)):
        m = rx.match(words)
        if m:
            q = m.group("q").strip(" ,")
            if _NOT_A_NAME.search(q) or _SITE_PART.match(q) or not brain.content_words(q) or \
                    brain._NF_TALK.match(q):
                return None
            return "netflix_open", {"title": _said(text, q)}, "title"
    return None


def _youtube_page(text: str, t: str) -> tuple | None:
    from . import brain
    m = _YOUTUBE_X.match(t)
    q = m.group("q") if m else ""
    if not q or _NOT_A_NAME.search(q) or _YT_NOT_SEARCH.search(q) or _SITE_PART.match(q) or \
            re.search(r"\b(?:tab|window|channel|app)\b", q) or not brain.content_words(q):
        return None
    return "youtube_open", {"query": _said(text, q)}, "title"


def _nth_shape(t: str) -> tuple | None:
    """ "Play the third song from my Hindi playlist", "the second video on this list"."""
    from . import brain
    if _NTH_SONG.match(t):
        pick = brain.nth_song(re.sub(rf"\b{LIKED_WORDS} songs$", "liked songs", t))
        return ("pick_song", pick, "nth") if pick and pick.get("list") else None
    if _NTH_VIDEO.match(t):
        pick = brain.nth_pick(t)
        return ("pick_video", pick, "nth") if pick else None
    return None


def _second_brain(text: str, t: str) -> tuple | None:
    from . import secondbrain
    if not (secondbrain.SB_RE.search(t) or "notes" in t or "review" in t or "recap" in t):
        return None
    got = secondbrain.button(text)
    return (*got, "second brain") if got else None


def _screen(text: str) -> int | None:
    from .brain import screen_number
    try:
        return screen_number(text, strict=True)
    except Exception:
        return None


def _decide_one(text: str):
    """(tool, args, kind) for one hearing, else None."""
    t = _norm(text)
    if not t or len(t) > 160:
        return None
    t = _in_english(t)
    if _LIKED.match(t.replace("spotify-", "spotify ")):
        return "spotify_play", {"query": "liked songs", "kind": "playlist"}, "liked"
    got = _named_media(text, t)
    if got is not None:                  # "open Netflix and play X" is one request
        return got
    if _JOIN.search(t):
        return None
    if _DICTATE.match(t):
        return "dictate", {}, "dictate"
    got = _youtube_page(text, t) or _nth_shape(t) or _second_brain(text, t)
    if got is not None:
        return got
    m = _WIFI.match(t)
    if m:
        return "wifi_connect", {"network": _said(text, m.group("n"))}, "wifi"
    from .brain import asks_spend
    if asks_spend(text):
        from .commands import _spend_args
        return "spend", _spend_args(t), "spend"
    from . import patterns
    if patterns.enabled():
        got = patterns.usual(t)          # "play my usual" (2026-11-24): his own habit
        if got is not None:
            return got[0], got[1], "usual"
    m = _THEME.match(t)
    if m:
        return "theme", {"name": m["name"] or "next"}, "theme"
    m = _NEW_TAB_NAMED.match(t)
    if m:
        return ("app_control", {"app": "brave", "action": "other", "keys": "ctrl+t"}, "key") \
            if _app(m["app"]) == whichbrowser.name() else None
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
    m = _SPEAKER.match(t)
    if m:
        dev = _speaker(m.group("dev"))
        if dev:
            return "audio_output", {"device": dev}, "speaker"
    if _MOVE_FRONT.match(t):
        n = _screen(t)
        return ("window", {"action": "move", "monitor": n}, "move") if n else None
    m = _MOVE.match(t)
    if m:
        n = _screen(t)
        who = m.group("app").strip()
        if n:
            if re.fullmatch(r"(?:this|that|it)(?: (?:window|app|tab|thing))?", who):
                return "window", {"action": "move", "monitor": n}, "move"
            app = _movable(who)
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
        if app is None or app == "VLC":            # a video player with nothing to play
            app = _installed(m.group("app")) or _site(m.group("app"))
            return ("open_app", {"name": app}, "open") if app and \
                not re.search(rf"(?:on|in) {_SCREEN}$", t) else None
        if app:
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
            if bare and (_YT_NOT_SEARCH.search(bare) or _SITE_PART.match(bare)):
                return None
            q = _query(text, bare or m.group("q"))
            return ("youtube_search", {"query": q}, "search") if q else None
    for rx in _SEARCH_WEB:
        m = rx.match(t)
        if m:
            if _SEARCH_ELSEWHERE.search(t) or \
                    rx is not _SEARCH_WEB[0] and _GOOGLE_NOT_SEARCH.match(t):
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


# What a garbled second hearing can't change: the words come from a short fixed list.
_CLOSED = {"open", "move", "full", "window", "dictate", "spend"}


def _misheard_brain(alt: str) -> str:
    """ "Close my second dream" -> "Close my second brain": the other hearing, or both when one
    of them sounds nearly the same (_both_misheard)."""
    def fix(m):
        near = soundalike.score("second brain", m.group(0)) >= 0.7
        return "second brain" if near and m.group(1) not in _SECOND_THINGS else m.group(0)
    return re.sub(r"(?i)\bsecond(?: ([a-z]+)|ary)\b", fix, alt)


_SECOND_THINGS = {"screen", "monitor", "display", "tab", "one", "window", "video", "song", "app",
                  "page", "chat", "episode", "season", "drive", "browser", "time", "part",
                  "fan", "bank", "branch", "frame", "chrome", "bracket", "light", "file",
                  "plan", "brand", "brief", "brave", "place", "lane", "line", "round"}
BOTH_BRAIN = 0.8            # "train" / "drain" / "dream" / "rain" 0.81-0.89; "secondary" 0.71


def _both_misheard(text: str, alt: str) -> tuple | None:
    """ "Open second train." / "Open secondary.": Second Brain on, off or moved, though neither
    hearing has its name (25 Dec 2026, 25 Nov in his log)."""
    # Not "the second drain": that may be a drain.
    heard = [m.group(0) for x in (text, alt) for m in [re.search(r"(?<!the )\bsecond(?: [a-z]+|ary)\b", _norm(x))] if m]
    if len(heard) != 2 or max(soundalike.score("second brain", h) for h in heard) < BOTH_BRAIN:
        return None
    a, b = _decide_one(_misheard_brain(text)), _decide_one(_misheard_brain(alt))
    ok = a and b and a[:2] == b[:2] and (a[0] in ("start_second_brain", "stop_second_brain") or
                                         a[0] == "window" and a[1].get("app") == "Second Brain")
    return (*a[:2], "misheard brain") if ok else None


def _together(text: str, alt: str) -> tuple | None:
    """What the two hearings ask for together, else None. A close hearing with another name
    ("ASDS" / "ASTS" stock, 2026-11-17) goes to Claude, which picks the right one."""
    from . import fastlane
    alt = _PAST.sub(r"\1", alt)
    a, b = _decide_one(text), _decide_one(alt)
    if a is None:
        a, b = fastlane._in_part(text, _decide_one), b or fastlane._in_part(alt, _decide_one)
        if a is None or b is None:
            return _both_misheard(text, alt)
    elif b is None:
        if a[2] == "second brain":
            b = _decide_one(_misheard_brain(alt))
        else:
            b = fastlane._in_part(alt, _decide_one)
        if b is None:
            ok = a[2] in _CLOSED and fastlane.backs(text, alt, a[1].get("monitor")) and \
                not soundalike.differs(text, alt)
            return a if ok else None
    return a if a[0] == b[0] and _plain(a[1]) == _plain(b[1]) else None


# "Search X mat karo", "don't show ...", "open X, not that one" (25 Dec 2026): not a request for X,
# or not all of it. Only at the start or the end: "Do Not Disturb" can be a title.
_SAYS_NOT = re.compile(r"^(?:no )?(?:do ?n[o']?t|never|mat|not (?:that|this)(?: one)?|i did ?n[o']?t "
                       r"(?:say|ask|mean))\b(?! disturb)|"
                       r"\b(?:mat|nahi|nahin|not|don'?t|do not|(?:mat|nahi) (?:kar\w*|khol\w*|chala\w*|"
                       r"baja\w*|laga\w*|chahiye)|(?:but )?not (?:now|(?:the |that |this )(?:other )?one))$")


# "Search YouTube for yoga mat", "search for forget me not": the last word is what he looks for.
# Not "search YouTube for lofi, do not".
_LOOKED_FOR = re.compile(r"^search\b.* for .*\w (?:mat|(?<!\bdo )not)$")


def _says_not(said: str) -> bool:
    return bool(_SAYS_NOT.search(said[:said.rfind(" ")] if _LOOKED_FOR.search(said) else said))


def decide(text: str, alt: str | None = None):
    """(tool, args) for a whole request with a clear shape, else None (Claude decides)."""
    t0 = time.perf_counter()
    LAST.clear()
    LAST.update(hit=None, why="")
    try:
        two = bool(alt and alt.strip())
        if any(_says_not(_norm(x)) for x in (text, alt or "")):
            LAST["why"] = "he says not to"
            return None
        if two and re.search(r"(?i)\bthemes?\b", f"{text} {alt}"):
            both = [re.sub(r"(?i)\bteams?\b", "theme", x) for x in (text, alt)]
            if all(_THEME.match(_norm(x)) for x in both):    # not "open Teams" / "open themes"
                text, alt = both
        got = _together(text, alt) if two else _decide_one(text)
        if got and not two and re.search(r"\b(?:minor|miner|mon)$", _norm(text)):
            got = None                      # "third minor" needs a second hearing to agree
        if got is None:
            LAST["why"] = "the second hearing says something else" if two and \
                _decide_one(text) else "no shape"
            return None
        tool, args, kind = got
        if kind == "misheard brain":
            text, alt = _misheard_brain(text), _misheard_brain(alt)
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
