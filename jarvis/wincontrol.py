"""Tabs, closing and single key presses, done directly (design note/27: typed in
Telegram, "Play the jiyein kyu tab" became a Spotify song, "Open jiyein kyu tab full
screen" was dropped, "Go to jiyein kyu tab" became Ctrl+Tab, "Open 2nd last tab in
fullscreen" became Ctrl+1; "close this tab" / "close Spotify" went to the slow paid screen
agent and often failed; "Press f" got "Press F for what?" and then a paid screen task. He
taught: "When the user asks to specifically press a key, just press it without asking").

Three internal actions (a contract other code is written against, keep the shapes):

- `tab_switch {query, n, from_end, full_screen}` (+ `play: True` when he said play):
  a Brave tab by its name (fuzzy on the title's words: Hinglish in Latin letters, small
  typos, "kyu" for "Kyun") or by its place ("the 2nd tab", "the last tab", "the second
  last tab", counted in the Brave window in front, else the one used last). The tab is
  selected (UI Automation), Brave comes up; "play" then plays a paused YouTube / Netflix
  video there (browser._play_if_paused / netflix_flow.resume); full screen through the
  site's own full-screen helper (YouTube / Netflix / Prime Video / JioHotstar) or Brave's
  F11 (control.app_control). No match: one clear line, never another action, no question.
- `close_thing {what: "tab" | "app" | ..., app}`: a tab ("" = the one showing, else the tab
  named `app`) closes with Ctrl+W in Brave, pressed through control._press (Brave must
  still be in front and still show that tab); an app (`app` its name, "" = the window in
  front) gets WM_CLOSE (PostMessage) on its top window, never Alt+F4. Rule 6: closing is
  the easier tier, so the plan returns `tools.Confirm(question, resume, kind="close")`.
  One tab has at_once=True and goes without asking (owner, 29 Dec 2026); for the rest only his "allowed, allowed" (or "allowed, allowed" in the command, or Telegram's
  full access; in control mode his own spoken words are enough, app._control_gives) runs
  it. Never closed: Jarvis itself, the desktop / taskbar, parts of Windows, a game, a
  window whose app can't be told. More `what` values (design note): "folder" (a
  folder window by its name, "" = the one in front or the only one), "folders" (all of
  them), "it" (the window in front; in Brave only the tab showing), "other" (the other
  window of that app), "several" (+ `things`: [[what, app], ...]) and "all" (app
  "windows" | "tabs"; kind "close_all", which is always asked).
- `press_key {key, times}`: one key (or a modifier combination control.validate_keys
  allows) on the window in front, `times` 1-10, with no question and no screen agent.
  Enter alone goes to typer.press_enter (design note): a chat box asks first, a
  public box / the Run box / blocked pages never. Refused with a clear line: Delete,
  Backspace, the Windows key, Enter with modifiers and every
  combination control.validate_keys refuses (close, save, paste...); anything while a
  GPU game runs (rule 31, jarvis.games, guarded import). A bare number while the numbered
  tags of jarvis.labels show is left to labels ("press 5" = click tag 5).

Whole-request phrases only (a design rule): "I closed the tab", "the tab is open", "press
release" are None. A second hearing must decide the same. Every Windows / Brave call is
in `_World` (`WORLD`), so tests pass a fake and never touch real windows, Brave or the
keyboard. Off until `enable()` (app startup).
"""
from __future__ import annotations

import difflib
import inspect
import logging
import os
import re
import threading
import time

from . import sites, timing, titlemask, whichbrowser
from .scroll import _Win32

log = logging.getLogger("jarvis.wincontrol")

ACTIONS = frozenset({"tab_switch", "close_thing", "press_key"})
DEFAULTS = {"enabled": True}

MAX_TIMES = 10
CLOSE_WAIT_S = 2.0          # how long a WM_CLOSE gets before "it's still open"
WORD_OK = 0.75              # a query word matches a title word this close (difflib)
SHORT_TITLE = 60            # characters of a tab title in the box / question

_cfg: dict = dict(DEFAULTS)
_on = False


def enable(cfg: dict | None = None) -> None:
    global _cfg, _on
    _cfg = dict(DEFAULTS, **(cfg or {}))
    _on = bool(_cfg.get("enabled", True))


def disable() -> None:
    global _cfg, _on
    _cfg, _on = dict(DEFAULTS), False


def enabled() -> bool:
    return _on


# ---- words: shared ---------------------------------------------------------------------

_LEAD = re.compile(r"^(?:(?:can you|could you|would you|will you|please|kindly|just|jarvis|"
                   r"okay|ok|hey|bro|yaar|now|and|then) )+")
_TAIL = re.compile(r"(?: (?:please|now|for me|jarvis|yaar|bro|quickly|right now|na))+$")
_NUMW = {"one": 1, "two": 2, "three": 3, "four": 4, "five": 5, "six": 6, "seven": 7,
         "eight": 8, "nine": 9, "ten": 10, "ek": 1, "do": 2, "teen": 3, "char": 4,
         "chaar": 4, "paanch": 5, "panch": 5, "once": 1, "twice": 2, "thrice": 3}
_TIMES = re.compile(r"(?:^| )(?:(?P<n>\d{1,2}|one|two|three|four|five|six|seven|eight|nine|"
                    r"ten|ek|do|teen|char|chaar|paanch|panch) (?:more )?(?:times?|baar|bar)|"
                    r"(?P<w>once|twice|thrice))(?= |$)")


def _norm(text: str) -> str:
    from .commands import normalize
    t = normalize(text or "")
    t = re.sub(r"[‘’`]", "'", t)
    t = re.sub(r"(?:^| )'|'(?= |$)", " ", t)          # quotes around a name, not "don't"
    t = " ".join(t.split())
    for _ in range(3):
        t2 = _TAIL.sub("", _LEAD.sub("", t)).strip()
        if t2 == t:
            break
        t = t2
    return whichbrowser.spoken(t)


def _one_request(text: str) -> str:
    """ "Press F. Press F." -> one request; else the words."""
    parts = [_norm(p) for p in re.split(r"[.!?]+(?:\s|$)", text or "")]
    parts = [p for p in parts if p]
    if len(parts) > 1 and len(set(parts)) == 1:
        return parts[0]
    return _norm(text)


def _parse(t: str) -> tuple[str, dict] | None:
    if not t:
        return None
    for fn in (_parse_close, _parse_tab, _parse_press):
        got = fn(t)
        if got is not None:
            return got
    return None


def _labels_showing() -> bool:
    try:
        from . import labels
        return bool(labels._showing())
    except Exception:
        return False


def match(text: str, alt: str | None = None) -> tuple[str, dict] | None:
    if not _on:
        return None
    got = _parse(_one_request(text))
    if got is None:
        return None
    if got[0] == "press_key" and re.fullmatch(r"\d", got[1]["key"]) and _labels_showing():
        return None                     # "press 5" with the numbers up is labels' click
    if alt and alt.strip():
        other = _parse(_one_request(alt))
        if other != got:
            return None                 # the other hearing says otherwise
    return got


def asks(text: str, alt: str | None = None) -> tuple[str, dict] | None:
    return match(text, alt)


# ---- words: tab_switch -----------------------------------------------------------------

_ORD = {"first": 1, "1st": 1, "pehla": 1, "pehli": 1, "pahla": 1, "pahli": 1,
        "second": 2, "2nd": 2, "doosra": 2, "dusra": 2, "doosri": 2, "dusri": 2,
        "third": 3, "3rd": 3, "teesra": 3, "tisra": 3, "teesri": 3, "tisri": 3,
        "fourth": 4, "4th": 4, "chautha": 4, "chauthi": 4, "fifth": 5, "5th": 5,
        "sixth": 6, "6th": 6, "seventh": 7, "7th": 7, "eighth": 8, "8th": 8,
        "ninth": 9, "9th": 9, "tenth": 10, "10th": 10}
_LAST = r"(?:last|aakhri|akhri|aakhiri|akhiri|final)"
_ORD_RX = r"(?:" + "|".join(sorted(_ORD, key=len, reverse=True)) + r"|\d{1,2}(?:st|nd|rd|th))"

_SW_VERB = (r"(?:go (?:back )?to|goto|get me to|switch (?:over |back )?to|change to|"
            r"move to|jump (?:back )?to|take me to|head (?:over )?to|open(?: up)?|"
            r"show(?: me)?|bring up|pull up|select|pick|focus(?: on)?|"
            r"(?P<play>play|resume|continue|put on|start))")
_HI_VERB = (r"(?:(?:pe|par|per|mein|me) )?(?:kholo|khol do|kholiye|khol|open karo|"
            r"open kar do|dikhao|dikha do|dikhaiye|jao|jaao|chalo|le chalo|switch karo|"
            r"switch kar do|(?P<hplay>chalao|chala do|chalaiye|lagao|laga do|play karo|"
            r"play kar do))")
_FS = re.compile(r"(?:^| )(?:and )?(?:(?:make it|put it|go|make|put it in|then) )?"
                 r"(?:in |on |into |to )?(?:full ?screen|fullscreen)(?: mode)?"
                 r"(?: (?:mein|me|main|mai|pe|par|karo|kar do|kardo))?(?= |$)")
_FS_NOT = re.compile(r"\b(?:exit|leave|without|not|no|don'?t|never|band|out of|quit|"
                     r"stop|un)\s*(?:the )?(?:in |on |into )?(?:full ?screen|fullscreen)")
_IN_BRAVE = r"(?: (?:in|on|of) (?:the )?(?:brave|browser))?"

_TAB_A = re.compile(rf"^{_SW_VERB} (?P<what>.+?) tab{_IN_BRAVE}$")
_TAB_B = re.compile(rf"^(?P<what>.+?) (?:wala |waala |vala |wali |waali |vali )?tab "
                    rf"{_HI_VERB}$")
_TAB_N = re.compile(rf"^{_SW_VERB} (?:the )?tab (?:number |no |num )?"
                    rf"(?P<num>\d{{1,2}}|one|two|three|four|five|six|seven|eight|nine|ten)"
                    rf"{_IN_BRAVE}$")

# Words that make it some other tab request (a new / closed / next tab, several tabs) or
# not a tab's name at all.
_NOT_NAME = {"new", "incognito", "private", "another", "blank", "empty", "closed", "next",
             "previous", "prev", "other", "all", "these", "those", "same", "this", "it",
             "current", "more", "extra", "recent", "recently", "reopen", "fresh",
             "number", "numbers", "jarvis", "tabs", "tab", "spare", "duplicate",
             # Hindi "new / other tab" (jarvis.fastlane's "X naye tab mein kholo")
             "naye", "nayi", "naya", "nai", "nya", "dusre", "doosre", "aur", "khali"}
_NAME_FILL = {"the", "a", "an", "my", "that", "of", "wala", "waala", "vala", "wali",
              "waali", "vali", "wale", "waale", "ka", "ki", "ke", "uss", "us", "woh", "wo"}


def _place(what: str) -> tuple[int, bool] | None:
    """(n, from_end) for "2nd", "last", "second last", "last but one", "teesra"."""
    w = re.sub(r"^(?:the|my|that) ", "", what.strip())
    w = re.sub(r"^very ", "", w)
    m = re.fullmatch(rf"{_LAST}(?: one)?", w)
    if m:
        return 1, True
    m = re.fullmatch(rf"{_LAST} but (?P<k>one|two|three|1|2|3)", w)
    if m:
        k = m.group("k")
        return 1 + (int(k) if k.isdigit() else {"one": 1, "two": 2, "three": 3}[k]), True
    m = re.fullmatch(rf"(?P<o>{_ORD_RX})(?: (?:to|from)(?: the)?)? (?:{_LAST}|end)", w)
    if m:
        return _ord(m.group("o")), True
    m = re.fullmatch(rf"(?P<o>{_ORD_RX})(?: (?:from|on) the (?:left|start|beginning))?", w)
    if m:
        return _ord(m.group("o")), False
    return None


def _ord(word: str) -> int:
    if word in _ORD:
        return _ORD[word]
    return int(re.match(r"\d+", word).group(0))


def _name(what: str) -> str | None:
    """The tab's name as he said it, or None when these words aren't a name."""
    words = what.split()
    if not words or len(words) > 8:
        return None
    if any(w in _NOT_NAME for w in words):
        return None
    if "full" in words or "fullscreen" in words:
        return None
    keep = [w for w in words if w not in _NAME_FILL]
    while keep and keep[0] in _NAME_FILL:
        keep = keep[1:]
    if not keep or not re.search(r"[a-z0-9]{2}", " ".join(keep)):
        return None
    return " ".join(keep)


def _site_place(name: str) -> tuple[int, bool, str]:
    """ "first youtube" -> (1, False, "youtube"): which of that site's tabs. Only before a site's
    name: "second brain" is a tab's own name (2026-12-25, his log: "Go to the first YouTube tab"
    looked for a tab called "first youtube")."""
    first, _, rest = name.partition(" ")
    place = _place(first) if rest in SITE_KEYS else None
    return (*place, rest) if place else (0, False, name)


def _tab_args(what: str, play: bool, fs: bool) -> tuple[str, dict] | None:
    place = _place(what)
    if place is not None:
        n, from_end = place
        if not 1 <= n <= 50:
            return None
        args = {"query": "", "n": n, "from_end": from_end, "full_screen": fs}
    else:
        name = _name(what)
        if name is None:
            return None
        n, from_end, name = _site_place(name)
        args = {"query": name, "n": n, "from_end": from_end, "full_screen": fs}
    if play:
        args["play"] = True
    return "tab_switch", args


def _parse_tab(t: str) -> tuple[str, dict] | None:
    if not re.search(r"\btab\b", t):
        return None
    fs = False
    if _FS.search(t):
        if _FS_NOT.search(t):
            return None
        t2 = _FS.sub(" ", t, count=1)
        t = " ".join(t2.split())
        fs = True
        if _FS.search(t):
            return None                                  # "full screen ... full screen"
        t = re.sub(r" (?:and|then)$", "", t)
        t = re.sub(r"^(?:make|put|turn) ", "open ", t)  # "make the X tab full screen"
    m = _TAB_N.match(t)
    if m:
        num = m.group("num")
        n = int(num) if num.isdigit() else _NUMW[num]
        return _tab_args(f"{n}th" if n > 3 else {1: "first", 2: "second", 3: "third"}[n],
                         bool(m.group("play")), fs)
    m = _TAB_A.match(t)
    if m:
        return _tab_args(m.group("what"), bool(m.group("play")), fs)
    m = _TAB_B.match(t)
    if m:
        return _tab_args(m.group("what"), bool(m.group("hplay")), fs)
    return None


# ---- words: close_thing ----------------------------------------------------------------

_CLOSE = r"(?:close(?: out| down)?|shut|exit|quit)"
_HI_CLOSE = r"(?:band karo|band kar do|band kardo|band kar dijiye|band karna|close karo|" \
            r"close kar do|close kardo|hatao|hata do)"
_THIS = r"(?:this|the|that|current|my|yeh|ye|is|iss)"

# Known apps: what he says -> the name Jarvis looks for. Sites close as their Brave tab.
APP_WORDS = {
    "spotify": "spotify", "brave": "brave", "brave browser": "brave", "browser": "brave",
    "the browser": "brave", "vlc": "vlc", "vlc player": "vlc", "vlc media player": "vlc",
    "video player": "video player", "media player": "video player",
    "whatsapp": "whatsapp", "whats app": "whatsapp", "telegram": "telegram",
    "claude": "claude", "claude app": "claude", "discord": "discord", "steam": "steam",
    "epic games": "epic games", "epic games launcher": "epic games", "epic": "epic games",
    "notepad": "notepad", "word": "word", "microsoft word": "word", "excel": "excel",
    "microsoft excel": "excel", "powerpoint": "powerpoint", "outlook": "outlook",
    "teams": "teams", "microsoft teams": "teams", "zoom": "zoom", "obs": "obs",
    "obs studio": "obs", "chrome": "chrome", "google chrome": "chrome", "edge": "edge",
    "microsoft edge": "edge", "firefox": "firefox", "apple tv": "apple tv",
    "wispr flow": "wispr flow", "wispr": "wispr flow", "whisper flow": "wispr flow",
    "task manager": "task manager", "settings": "settings", "calculator": "calculator",
    "photos": "photos", "paint": "paint", "file explorer": "file explorer",
    "explorer": "file explorer", "windows explorer": "file explorer",
}
SITE_WORDS = {"youtube": "youtube", "you tube": "youtube", "netflix": "netflix",
              "prime video": "prime video", "prime": "prime video",
              "amazon prime": "prime video", "hotstar": "hotstar", "jiohotstar": "hotstar",
              "jio hotstar": "hotstar", "gmail": "gmail", "chatgpt": "chatgpt",
              "chat gpt": "chatgpt"}
# A tab's name -> the site whose own tab it is (jarvis.sites keys).
SITE_KEYS = {"youtube": "youtube", "netflix": "netflix", "prime video": "prime",
             "prime": "prime", "hotstar": "hotstar", "jiohotstar": "hotstar"}
_NOT_APP = {"it", "this", "that", "them", "him", "her", "door", "window", "app", "eyes",
            "numbers", "number", "labels", "label", "tags", "tag", "full screen",
            "fullscreen", "jarvis", "yourself", "down", "up", "all", "everything",
            "the door", "ad", "the ad", "popup", "the popup", "pop up", "dialog",
            "second brain", "the second brain", "my eyes", "your eyes", "mouth",
            "control mode", "the control mode"}

_CLOSE_TAB = re.compile(rf"^{_CLOSE} (?:{_THIS} )?(?:current )?tab{_IN_BRAVE}$|"
                        rf"^(?:{_THIS} )?(?:current )?tab {_HI_CLOSE}$")
_CLOSE_NAMED_TAB = re.compile(rf"^{_CLOSE} (?:the |my |that )?(?P<name>.+?) tab{_IN_BRAVE}$|"
                              rf"^(?:the )?(?P<hname>.+?) (?:wala |waala |vala )?tab "
                              rf"{_HI_CLOSE}$")
_CLOSE_WIN = re.compile(rf"^{_CLOSE} (?:{_THIS} )(?:window|app|application|program)$|"
                        rf"^{_CLOSE} window$|"
                        rf"^(?:{_THIS} )(?:window|app) {_HI_CLOSE}$")
_CLOSE_APP = re.compile(rf"^{_CLOSE} (?:the |my )?(?P<name>[a-z0-9][a-z0-9 .+-]{{0,30}}?)"
                        rf"(?P<kind> app| application| program| window| player)?$|"
                        rf"^(?:the |my )?(?P<hname>[a-z0-9][a-z0-9 .+-]{{0,30}}?)"
                        rf"(?P<hkind> app| window)? {_HI_CLOSE}$")


_ALL = r"(?:all|every)(?: of)?(?: (?:the|my|these|those))?(?: open)?"
_CLOSE_IT = re.compile(r"^close (?:it|this|that)(?: one)?(?: down)?$")
_CLOSE_OTHER = re.compile(rf"^{_CLOSE} (?:the )?other (?:one|window|folder)$")
_CLOSE_FOLDERS = re.compile(rf"^{_CLOSE} {_ALL} (?:folders?|file explorers?)(?: windows?)?$")
_CLOSE_ALL = re.compile(rf"^{_CLOSE} (?:everything|{_ALL} (?:windows?|apps?|applications?|"
                        rf"programs?|(?P<tabs>(?:brave )?tabs?)))$")
_CLOSE_FOLDER = re.compile(rf"^{_CLOSE} (?:{_THIS} )?(?:(?P<name>.+?) )?folder(?: window)?$|"
                           rf"^(?:{_THIS} )?(?:(?P<hname>.+?) )?folder {_HI_CLOSE}$")
_FOLDER_WORDS = {"downloads", "documents", "my documents"}     # said without "folder"
_A_FOLDER = re.compile(rf"\b{_ALL} folders?\b(?! and)")


def closes_all(text: str) -> bool:
    """ "close everything", "close all my tabs" (not "all folders": nothing is lost there):
    asked once, in control mode too (design note)."""
    t = _A_FOLDER.sub(" ", _norm(text))
    return bool(re.search(r"\b(?:close|shut|quit|exit|kill|band)\b", t) and
                re.search(r"\b(?:all|every|everything|sab|sabhi|saare|sare|saari)\b", t))


def says_close(text: str) -> bool:
    """Do his words ask to close something at all?"""
    t = _norm(text)
    return bool(_CLOSES.search(t) or _HI_CLOSES.search(t))


_CLOSES = re.compile(r"\b(?:clos\w+|shut|quit|exit(?! (?:the )?full)|kill|end|dismiss|"
                     r"get rid of|remove)\b")
_HI_CLOSES = re.compile(rf"\b(?:{_HI_CLOSE}|band|hatao|hata)\b")
# Words that don't say which window ("this one", "the window", "it down please").
_NO_NAME = {"it", "this", "that", "them", "these", "those", "the", "my", "one", "other",
            "current", "window", "windows", "app", "apps", "application", "program", "thing",
            "screen", "down", "out", "now", "please", "for", "me", "here", "jarvis", "yaar",
            "bro", "yeh", "ye", "is", "iss", "isko", "ko"}


_KIND_WORDS = {"window", "windows", "tab", "tabs", "app", "apps", "application", "program"}


_QUIT_IT = re.compile(r"^(?:(?:please|jarvis|ok|okay|hey|can you|could you|just) )*"
                      r"quit (?:it|this|that)(?: please)?$")


def quit_talk(part: str) -> bool:
    """"Quit it" / "quit this": talk to someone in the room, never a close by itself."""
    return bool(_QUIT_IT.match(_norm(part)))


def _bare_parts(text: str):
    """The unnamed rest of each close in his words ("close it": {"it"}), when it names nothing."""
    for part in re.split(r"[.,;:!?]+|\b(?:and|then|aur|phir)\b", (text or "").lower()):
        t = _norm(part)
        if quit_talk(t):
            continue
        hi, en = _HI_CLOSES.search(t), _CLOSES.search(t)
        if not (hi or en):
            continue
        rest = set((t[:hi.start()] if hi else t[en.end():]).split())
        if rest <= _NO_NAME and not ("other" in rest and _closed and
                                     WORLD.clock() - _closed[2] < OTHER_S):
            yield rest


def bare_close(text: str) -> bool:
    """Do his words close something without saying what ("close it", "close the window")?
    In control mode that may be talk in the room (app._may_close)."""
    return any(True for _ in _bare_parts(text))


def unnamed_close(text: str) -> bool:
    """A close that names no app or site: bare ("close it") or by kind ("close this tab",
    "close this window"). These close what was in front, so they follow is_his_last."""
    if bare_close(text):
        return True
    got = match(text)
    return bool(got and got[0] == "close_thing" and got[1].get("what") in ("it", "tab", "app")
                and not got[1].get("app"))


def vague_close(text: str) -> bool:
    """A bare close that doesn't even say what kind ("close it", "band karo"), unlike
    "close this tab" or "close this window"."""
    return any(not (r & _KIND_WORDS) for r in _bare_parts(text))


_shut: tuple | None = None  # (world, when) a window was closed
OPENERS = ("open_app", "open_place", "youtube_play", "netflix_open")
OPEN_S = 30.0      # an open command this recent (or still running) makes "close it" careful
READ_S = 0.3       # note_start reads windows and tabs for at most this long
_start: dict | None = None    # {"world", "at", "running", "ok", "wins", "tabs", "tabs_ok"}


def _opens(tool: str, args: dict | None) -> bool:
    args = args or {}
    if tool == "steps":
        return any(_opens(str(s.get("tool") or ""), s.get("args")) for s in args.get("steps") or [])
    return tool in OPENERS or (tool == "window" and args.get("action") in
                               ("front", "maximize", "restore"))


def _tab_id(world, tab):
    """A tab's stable id (UI Automation runtime id), None when the world can't give one."""
    try:
        got = world.tab_id(tab)
        return tuple(got) if got is not None else None
    except Exception:
        return None


def _snapshot(world) -> tuple[set, set, bool]:
    """(window handles, tab ids, tab list readable) now. Raises when the windows can't be read."""
    wins = {h for h, _p, _t in world.windows()}
    try:
        tabs = list(world.tabs())
        ids = {i for i in (_tab_id(world, t["tab"]) for t in tabs) if i is not None}
        return wins, ids, bool(tabs)       # an empty list is unreadable (errors are swallowed)
    except Exception:
        return wins, set(), False


def note_start(tool: str, args: dict | None, world=None) -> None:
    """Call when an open command BEGINS (before it runs): one snapshot of the windows and
    Brave's tab ids, read on its own thread for at most READ_S. Other tools change nothing."""
    global _start
    if not _opens(tool, args):
        return
    world = world or WORLD
    mine = _start = {"world": world, "at": world.clock(), "running": True, "ok": False,
                     "wins": set(), "tabs": set(), "tabs_ok": False}

    def read():
        com = None
        if world is WORLD:                  # UI Automation needs COM on this thread too
            try:
                import comtypes
                comtypes.CoInitialize()
                com = comtypes
            except Exception:
                pass
        try:
            wins, ids, tabs_ok = _snapshot(world)
            if _start is mine:
                mine.update(wins=wins, tabs=ids, tabs_ok=tabs_ok, ok=True)
        except Exception:
            log.debug("couldn't read the windows at the start", exc_info=True)
        finally:
            if com is not None:
                try:
                    com.CoUninitialize()
                except Exception:
                    pass

    th = threading.Thread(target=read, daemon=True)
    th.start()
    th.join(READ_S)                     # a hanging Brave must not hold up the open
    if th.is_alive():
        mine["ok"] = False              # too late: unreadable, so "close it" asks


def note_failed(tool: str, args: dict | None, world=None) -> None:
    """An open command failed (or raised): nothing was opened, so nothing is new."""
    global _start
    if _opens(tool, args):
        _start = None


def note_done(tool: str, args: dict | None, world=None, ok: bool = True) -> None:
    """An open command is over (it only stops "still running")."""
    if not ok:
        note_failed(tool, args, world)
    elif _opens(tool, args) and _start is not None:
        _start["running"] = False


def _tab_key(world, hwnd: int):
    """(place, title) of the tab showing in that Brave window, None when it isn't one."""
    try:
        if world.exe_of(world.pid_of(hwnd)) != whichbrowser.exe():
            return None
        mine = [t for t in world.tabs() if world.hwnd_of(t["win"]) == hwnd]
        for i, t in enumerate(mine):
            if t.get("showing"):
                return (i, t.get("title") or "")
    except Exception:
        pass
    return None


def _showing_id(world, hwnd: int):
    """(is it a Brave window, id of the tab it shows or None)."""
    try:
        if world.exe_of(world.pid_of(hwnd)) != whichbrowser.exe():
            return False, None
        for t in world.tabs():
            if world.hwnd_of(t["win"]) == hwnd and t.get("showing"):
                return True, _tab_id(world, t["tab"])
    except Exception:
        pass
    return True, None


FRONT_S = 0.3      # the record of the front window, at the start of his speech, takes at most this


def _read_front(world) -> dict:
    hwnd = world.foreground()
    if not hwnd:
        raise ValueError("nothing in front")
    exe = world.exe_of(world.pid_of(hwnd))
    title = ""
    for h, _p, t in world.windows():
        if h == hwnd:
            title = t or ""
            break
    brave, tid = _showing_id(world, hwnd)
    if brave and tid is None:
        raise ValueError("no tab id")           # can't tell tabs apart: no record
    return {"hwnd": hwnd, "exe": exe, "tab": tid, "title": title}


def front_start(world=None) -> dict:
    """Record the front window (hwnd, exe, Brave tab id) when his speech STARTS. Returns at
    once; a daemon thread fills it in, and it counts only when done within FRONT_S (a late or
    failed read stays "ok": False and the close reads the front at decision time as before)."""
    world = world or WORLD
    rec = {"ok": False}
    t0 = world.clock()

    def read():
        com = None
        if world is WORLD:
            try:
                import comtypes
                comtypes.CoInitialize()
                com = comtypes
            except Exception:
                pass
        try:
            got = _read_front(world)
            if world.clock() - t0 <= FRONT_S:
                rec.update(got, ok=True)
        except Exception:
            log.debug("couldn't record the front window", exc_info=True)
        finally:
            if com is not None:
                try:
                    com.CoUninitialize()
                except Exception:
                    pass

    threading.Thread(target=read, daemon=True, name="front-start").start()
    return rec


def front_moved(rec, world=None) -> str:
    """"" when there is no usable record or the front is still the one recorded; else the
    name of the window (tab) in front now, for the question."""
    if not rec or not rec.get("ok"):
        return ""
    world = world or WORLD
    try:
        now = _read_front(world)
    except Exception:
        return "another window"                 # recorded, but now unreadable: ask
    if now["hwnd"] == rec["hwnd"] and now["tab"] == rec["tab"]:
        return ""
    return now["title"] or NAMES.get(now["exe"], now["exe"]) or "another window"


BROWSER_EXES = {"brave.exe","chrome.exe", "msedge.exe", "firefox.exe"}
whichbrowser.programs(BROWSER_EXES)
TERMINAL_EXES = {"windowsterminal.exe", "wt.exe", "cmd.exe", "powershell.exe", "pwsh.exe",
                 "conhost.exe", "openconsole.exe", "mintty.exe", "wezterm-gui.exe",
                 "alacritty.exe"}


def is_his_last(world=None, said: str = "", front: int = 0) -> bool:
    """May a bare "close it" close the window (tab) in front with no question? `front`:
    the window in front when he started speaking, else the one in front now."""
    world = world or WORLD
    hwnd = front or world.foreground()
    if not hwnd:
        return False
    if vague_close(said):                 # "close it" says nothing about the kind
        try:
            exe = world.exe_of(world.pid_of(hwnd))
            if exe in BROWSER_EXES or exe in TERMINAL_EXES or world.gaming():
                return False              # they lose things without a save prompt
        except Exception:
            return False
    s = _start if _start is not None and _start["world"] is world else None
    if s is None or not (s["running"] or world.clock() - s["at"] <= OPEN_S):
        return True                        # no open command lately
    if not s["ok"]:
        return False                       # the list could not be read: ask
    if hwnd not in s["wins"]:
        return True                        # a window that did not exist when it started
    brave, tid = _showing_id(world, hwnd)
    return bool(brave and s["tabs_ok"] and tid is not None and tid not in s["tabs"])


_FILL = {"close", "this", "the", "window", "windows", "with", "all", "its", "tabs", "and", "in",
         "it"}


def names_it(text: str, question: str) -> bool:
    """Do his words name what this question would close? Claude read "close the window
    behind you" as the window in front."""
    if match(text) is not None:
        return True                      # a fixed phrase: the name came from his words
    return bool((set(_norm(question).split()) - _FILL) & set(_norm(text).split()))


def ends_call(app: str | None, question: str) -> bool:
    """Would the close in this question end the call `app` has the mic for
    (pcaudio.call_app: a program's name without .exe)?"""
    if not app:
        return False
    q = question.lower()
    exe = f"{app}.exe".lower()
    name = NAMES.get(exe, app).lower()
    if name in q or bare_close(q) or (name in ("brave", "chrome", "edge", "firefox") and
                                      re.search(r"\btab\b", q)):
        return True
    if exe == whichbrowser.exe() and re.search(r"\b(?:browser|tabs?)\b", q) and \
            not whichbrowser.is_brave():
        return True                      # "Close the browser with all 5 tabs?"
    # A helper program has the mic (WhatsApp's and Zoom's): any app that makes calls.
    return exe not in NAMES and bool(
        re.search(r"\b(?:zoom|teams|whatsapp|telegram|discord|slack|skype)\b", q))


def _parse_several(t: str) -> tuple[str, dict] | None:
    """ "close Notepad and Calculator": every part a thing to close by itself, else None."""
    m = re.match(rf"^{_CLOSE} (?P<rest>.+ and .+)$", t)
    if not m:
        return None
    things = []
    for part in re.split(r" and (?:also |then )?", m.group("rest")):
        got = _parse_close("close " + re.sub(rf"^{_CLOSE} ", "", part))
        if got is None:
            return None
        what, app = got[1]["what"], got[1]["app"]
        if what not in ("tab", "app", "folder", "folders") or \
                not (app or what.startswith("folder")):
            return None
        things.append([what, app])
    return "close_thing", {"what": "several", "app": "", "things": things}


def _open_now(name: str) -> tuple[str, dict] | None:
    """A name not in the lists, when a window he has open now is that app's (its whole
    program name: "close the windows" is not Windows Terminal) or a folder with exactly
    that name; never by another window's title."""
    if len(name.split()) > 4:
        return None
    try:
        if find_apps(name, exact=True):
            return "close_thing", {"what": "app", "app": name}
        if any(_squash(_folder_title(w[3])) == _squash(name) for w in _folders(WORLD)):
            return "close_thing", {"what": "folder", "app": name}
    except Exception:
        log.exception("couldn't read the open windows")
    return None


def _parse_close(t: str) -> tuple[str, dict] | None:
    if not re.search(r"\b(?:close|shut|exit|quit|band|hatao|hata)\b", t):
        return None
    if " and " in t:
        got = _parse_several(t)
        if got:
            return got
    if _CLOSE_IT.match(t):
        return "close_thing", {"what": "it", "app": ""}
    if _CLOSE_OTHER.match(t):
        return "close_thing", {"what": "other", "app": ""}
    if _CLOSE_FOLDERS.match(t):
        return "close_thing", {"what": "folders", "app": ""}
    m = _CLOSE_ALL.match(t)
    if m:
        return "close_thing", {"what": "all", "app": "tabs" if m.group("tabs") else "windows"}
    m = _CLOSE_FOLDER.match(t)
    if m:
        name = (m.group("name") or m.group("hname") or "").strip()
        if name and _name(name) is None:
            return None                         # "the other folder", "these folder"
        return "close_thing", {"what": "folder", "app": name}
    if _CLOSE_TAB.match(t):
        return "close_thing", {"what": "tab", "app": ""}
    if _CLOSE_WIN.match(t):
        return "close_thing", {"what": "app", "app": ""}
    m = _CLOSE_NAMED_TAB.match(t)
    if m:
        what = (m.group("name") or m.group("hname") or "").strip()
        if _place(what) is not None:
            return None                         # "close the last tab": not by place here
        name = _name(what)
        if name is None or _site_place(name)[0]:
            return None                         # "close the first YouTube tab": the same
        return "close_thing", {"what": "tab", "app": SITE_WORDS.get(name, name)}
    m = _CLOSE_APP.match(t)
    if not m:
        return None
    name = (m.group("name") or m.group("hname") or "").strip()
    kind = (m.group("kind") or m.group("hkind") or "").strip()
    if f"{name} {kind}".strip() in APP_WORDS:
        name, kind = f"{name} {kind}".strip(), ""         # "video player", "claude app"
    if not name or name in _NOT_APP or re.search(r"\b(?:tab|tabs|full|screen)\b", name):
        return None
    if name in SITE_WORDS and kind not in ("app", "application", "program"):
        return "close_thing", {"what": "tab", "app": SITE_WORDS[name]}
    if name in _FOLDER_WORDS and not kind:
        return "close_thing", {"what": "folder", "app": name.removeprefix("my ")}
    if APP_WORDS.get(name) == "file explorer":
        return "close_thing", {"what": "folder", "app": ""}
    if name in APP_WORDS:
        return "close_thing", {"what": "app", "app": APP_WORDS[name]}
    if name in SITE_WORDS:
        return "close_thing", {"what": "app", "app": SITE_WORDS[name]}
    if kind in ("app", "application", "program") and name not in _NAME_FILL and \
            len(name.split()) <= 3 and not any(w in _NOT_NAME for w in name.split()):
        return "close_thing", {"what": "app", "app": name}
    return _open_now(name) if kind in ("", "window") else None


# ---- words: press_key ------------------------------------------------------------------

# Spoken key -> the name control.NAMED knows (or a refused key, kept so the plan can say
# why it isn't pressed instead of the request going to the screen agent).
KEY_WORDS = {
    "space": "space", "spacebar": "space", "space bar": "space",
    "escape": "esc", "esc": "esc", "escape button": "esc",
    "tab": "tab", "home": "home", "end": "end",
    "page up": "pageup", "pageup": "pageup", "page down": "pagedown", "pagedown": "pagedown",
    "left": "left", "right": "right", "up": "up", "down": "down",
    "comma": ",", "period": ".", "full stop": ".", "dot": ".", "slash": "/",
    "forward slash": "/", "minus": "-", "dash": "-", "hyphen": "-", "plus": "plus",
    "equals": "=", "equal": "=", "semicolon": ";", "backtick": "`",
    "zero": "0", "one": "1", "two": "2", "three": "3", "four": "4", "five": "5",
    "six": "6", "seven": "7", "eight": "8", "nine": "9",
    # refused at run time (said, so not left to the screen agent)
    "enter": "enter", "return": "enter", "delete": "delete", "del": "delete",
    "backspace": "backspace", "back space": "backspace", "insert": "insert",
    "windows": "win", "windows key": "win", "win": "win", "window key": "win",
}
for _d in ("left", "right", "up", "down"):
    KEY_WORDS[f"{_d} arrow"] = KEY_WORDS[f"arrow {_d}"] = KEY_WORDS[f"{_d}arrow"] = _d
for _i in range(1, 13):
    KEY_WORDS[f"f{_i}"] = KEY_WORDS[f"f {_i}"] = f"f{_i}"
for _c in "abcdefghijklmnopqrstuvwxyz0123456789":
    KEY_WORDS.setdefault(_c, _c)
_MODS = {"ctrl": "ctrl", "control": "ctrl", "ctl": "ctrl", "shift": "shift", "alt": "alt"}
REFUSED = {"enter", "delete", "backspace", "insert", "win"}
# Keys that "press the X button" may mean; any other "X button" is a button on screen.
_BUTTON_KEYS = {"space", "esc", *REFUSED, *(f"f{i}" for i in range(1, 13))}

_PRESS_VERB = r"(?:press|hit|tap|push|smash)"
_HI_PRESS = r"(?:dabao|daba do|dabaiye|daba de|press karo|press kar do|press kardo|" \
            r"press kijiye|hit karo)"
_PRESS_A = re.compile(rf"^{_PRESS_VERB}(?: on)? (?P<rest>.+)$")
_PRESS_B = re.compile(rf"^(?P<rest>.+?) {_HI_PRESS}$")


def _key_spec(rest: str) -> tuple[str, int] | None:
    """(key, times) from "the right arrow twice", "f5", "ctrl shift t", "escape 3 times"."""
    times = 1
    m = _TIMES.search(rest)
    if m:
        times = int(m.group("n")) if (m.group("n") or "").isdigit() else \
            _NUMW.get(m.group("n") or m.group("w"))
        rest = (rest[:m.start()] + " " + rest[m.end():]).strip()
        if _TIMES.search(rest):
            return None
    rest = rest.replace("+", " plus ")
    rest = " ".join(rest.split())
    rest = re.sub(r"^(?:the |a )?(?:letter |key |button )?", "", rest)
    button = bool(re.search(r" button$", rest))
    rest = re.sub(r" (?:key|button|keys)$", "", rest).strip()
    rest = re.sub(r"^the ", "", rest)
    if not rest:
        return None
    words = rest.split()
    mods: list[str] = []
    while len(words) > 1 and words[0] in _MODS:
        mods.append(_MODS[words[0]])
        words = words[1:]
        if len(words) > 1 and words[0] in ("plus", "and"):
            words = words[1:]
    key_said = " ".join(words)
    key = KEY_WORDS.get(key_said)
    if key is None:
        return None
    if button and not mods and len(key) > 1 and key not in _BUTTON_KEYS:
        return None             # "press the home button": a button on screen (labels)
    if len(set(mods)) != len(mods):
        return None
    times = max(1, min(int(times or 1), MAX_TIMES))
    return "+".join(mods + [key]), times


def _parse_press(t: str) -> tuple[str, dict] | None:
    m = _PRESS_A.match(t) or _PRESS_B.match(t)
    if not m:
        return None
    rest = m.group("rest").strip()
    if not rest or rest.startswith(("number ", "no ", "label ", "tag ")):
        return None
    got = _key_spec(rest)
    if got is None:
        return None
    key, times = got
    return "press_key", {"key": key, "times": times}


# ---- the world (every Windows / Brave call; tests pass a fake) -------------------------

class _World(_Win32):
    """The real calls. Tests pass a fake with the same methods."""

    def tabs(self) -> list[dict]:
        """browser.brave_tabs(): {"win", "tab", "name", "title", "site", "audible",
        "showing"} in window order (the window used last first)."""
        from . import browser
        return browser.brave_tabs()

    def hwnd_of(self, win) -> int:
        return int(getattr(win, "NativeWindowHandle", 0) or 0)

    def tab_id(self, tab):
        """A tab's UI Automation runtime id (stable while the tab lives), None if unknown."""
        from . import browser
        return browser._rid(tab)

    def showing_title(self, win) -> str:
        return sites.clean(getattr(win, "Name", "") or "")

    def select(self, tab) -> None:
        tab.GetSelectionItemPattern().Select()

    def bring_up(self, win) -> bool:
        from . import browser
        return bool(browser._bring_up(win, quick=True))

    def remember(self, site: str | None, win, tab) -> None:
        from . import browser
        if site in getattr(browser, "REUSE_SITES", ()):
            browser.remember_tab(site, win, tab)

    def play(self, site: str, win, tab) -> str | None:
        from . import browser, netflix_flow
        if site == "youtube":
            browser._play_if_paused(win, tab)
            return None
        if site == "netflix":
            return netflix_flow.resume(win, wait_s=0.5)
        return None

    def full_screen(self, site: str | None) -> str | None:
        from . import browser, control
        if site == "youtube":
            return browser.youtube_full_screen(wait_s=4.0)
        if site == "netflix":
            return browser.netflix_full_screen()
        if site in ("prime", "hotstar"):
            return browser.player_full_screen(site, wait_s=4.0)
        return control.app_control("brave", "full_screen")

    def drafts(self, hwnd: int) -> bool:
        from .control_hands import Desk
        return Desk().drafts(hwnd)

    def press(self, hwnd: int, mods: list[str], key: str, times: int) -> None:
        """control._press: checks before every press that the window is still in front
        (and in Brave that its tab didn't change). Raises RuntimeError when it isn't."""
        from . import control
        control._press(hwnd, mods, key, times)

    def windows(self) -> list[tuple[int, int, str]]:
        from . import winfocus
        return winfocus.top_windows()

    def exe_of(self, pid: int) -> str:
        try:
            import psutil
            return (psutil.Process(pid).name() or "").lower()
        except Exception:
            return ""

    def is_window(self, hwnd: int) -> bool:
        import ctypes
        u = ctypes.windll.user32
        return bool(u.IsWindow(hwnd)) and bool(u.IsWindowVisible(hwnd))

    def post_close(self, hwnd: int) -> bool:
        import ctypes
        timing.effect()
        return bool(ctypes.windll.user32.PostMessageW(hwnd, 0x0010, 0, 0))   # WM_CLOSE

    def gaming(self) -> bool:
        try:
            from . import games
        except Exception:
            return False
        try:
            return bool(games.is_playing())
        except Exception:
            log.exception("game check failed")
            return False

    def game_name(self) -> str:
        try:
            from . import games
            return str(games.gpu_game() or "")
        except Exception:
            return ""

    def own_pid(self) -> int:
        return os.getpid()

    def press_enter(self, times: int = 1):
        from . import typer
        return typer.press_enter(times)

    def sleep(self, s: float) -> None:
        time.sleep(s)

    def clock(self) -> float:
        return time.monotonic()


WORLD = _World()


# ---- finding tabs ----------------------------------------------------------------------

def _words(text: str) -> list[str]:
    return re.findall(r"[^\W_]+", (text or "").lower())


def _squash(text: str) -> str:
    return "".join(_words(text))


_PHON = (("ph", "f"), ("ee", "i"), ("oo", "u"), ("aa", "a"), ("w", "v"), ("z", "j"),
         ("q", "k"), ("ck", "k"), ("sh", "s"), ("bh", "b"), ("dh", "d"), ("gh", "g"),
         ("kh", "k"), ("th", "t"), ("y", "i"))


def _phon(w: str) -> str:
    """Hinglish spellings closer together: "jiyein" / "jiyen", "kyun" / "kyu",
    "dobaara" / "dobara"."""
    for a, b in _PHON:
        w = w.replace(a, b)
    w = re.sub(r"(.)\1+", r"\1", w)
    w = re.sub(r"(?<=[aeiou])n$", "", w)
    return w


def _word_sim(q: str, t: str) -> float:
    if q == t:
        return 1.0
    if len(q) >= 3 and t.startswith(q):
        return 0.92
    r = difflib.SequenceMatcher(None, q, t).ratio()
    pq, pt = _phon(q), _phon(t)
    if pq and pq == pt:
        return max(r, 0.95)
    if len(pq) >= 3 and pt.startswith(pq):
        r = max(r, 0.9)
    return max(r, difflib.SequenceMatcher(None, pq, pt).ratio())


_SOFT = {"video", "song", "page", "site", "website", "one", "wala", "movie", "show"}


def name_score(query: str, title: str) -> float:
    """How well a tab's title fits the name he said: 1.0 when its letters are in the
    title ("think school" in "ThinkSchool"), else the mean of each word's best match in
    the title; 0 when a word he said isn't there (soft words like "video" may be
    missing)."""
    qs = [w for w in _words(query) if w not in _NAME_FILL]
    if not qs:
        return 0.0
    tw = _words(title)
    if not tw:
        return 0.0
    sq = _squash(" ".join(qs))
    if len(sq) >= 3 and sq in _squash(title):
        return 1.0
    scores = []
    for q in qs:
        best = max(_word_sim(q, t) for t in tw)
        if best < WORD_OK:
            if q in _SOFT:
                continue
            return 0.0
        scores.append(best)
    if not scores:
        return 0.0
    return round(sum(scores) / len(scores), 3)


def _front_win(tabs: list[dict], world) -> object | None:
    """The Brave window in front, else the window used last (the first one listed)."""
    fg = world.foreground()
    for t in tabs:
        if world.hwnd_of(t["win"]) == fg:
            return t["win"]
    return tabs[0]["win"] if tabs else None


def _same_win(a, b, world) -> bool:
    return a is b or (world.hwnd_of(a) and world.hwnd_of(a) == world.hwnd_of(b))


def find_named(query: str, tabs: list[dict], world=None) -> dict | None:
    """The tab he calls by name. A site's name ("youtube", "netflix") is that site's own
    tab (jarvis.sites), never a tab that only mentions it. Several fits: the best score,
    then the one showing in the front window, then the front window, then list order."""
    world = world or WORLD
    if not tabs:
        return None
    front = _front_win(tabs, world)
    site = SITE_KEYS.get(" ".join(_words(query)))
    if site:
        hits = [(1.0, i, t) for i, t in enumerate(tabs) if t.get("site") == site]
    else:
        hits = []
        for i, t in enumerate(tabs):
            s = max(name_score(query, t.get("title") or ""), name_score(query, t.get("name")
                                                                        or ""))
            if s > 0:
                hits.append((s, i, t))
    if not hits:
        return None

    def rank(h):
        s, i, t = h
        in_front = _same_win(t["win"], front, world)
        return (round(s, 2), bool(t.get("showing")) and in_front, in_front,
                bool(t.get("audible")), -i)
    return max(hits, key=rank)[2]


def find_place(n: int, from_end: bool, tabs: list[dict], world=None) -> tuple[dict | None, int]:
    """(the Nth tab of the front Brave window (from the end when from_end), how many tabs
    that window has)."""
    world = world or WORLD
    front = _front_win(tabs, world)
    mine = [t for t in tabs if _same_win(t["win"], front, world)]
    if not mine or n < 1 or n > len(mine):
        return None, len(mine)
    return (mine[-n] if from_end else mine[n - 1]), len(mine)


def showing_tab(tabs: list[dict], world=None) -> dict | None:
    """The tab showing in the front Brave window (else the window used last)."""
    world = world or WORLD
    front = _front_win(tabs, world)
    mine = [t for t in tabs if _same_win(t["win"], front, world)]
    return next((t for t in mine if t.get("showing")), None)


def short(title: str, limit: int = SHORT_TITLE) -> str:
    """A tab title short enough for one line, cut at a word (no ellipsis)."""
    t = " ".join((title or "").split())
    if len(t) <= limit:
        return t
    cut = t[:limit].rsplit(" ", 1)[0].rstrip(" -|:,")
    return cut or t[:limit]


def _ordinal(n: int) -> str:
    if 10 <= n % 100 <= 20:
        suf = "th"
    else:
        suf = {1: "st", 2: "nd", 3: "rd"}.get(n % 10, "th")
    return f"{n}{suf}"


def _place_words(n: int, from_end: bool) -> str:
    if from_end:
        return "last" if n == 1 else f"{_ordinal(n)} last"
    return _ordinal(n)


# ---- tab_switch ------------------------------------------------------------------------

def _seen(ok, world, wait_s: float = 1.0) -> bool:
    from . import winfocus
    return winfocus.seen(ok, wait_s, world.sleep)


def _tab_now(hit: dict, world) -> dict | None:
    """That very tab in a fresh list, None when it is gone; the old entry, not showing, when nobody can tell."""
    me = world.tab_id(hit["tab"])
    try:
        tabs = world.tabs()
    except Exception:
        me = None
    return next((t for t in tabs if world.tab_id(t["tab"]) == me), None) if me else {**hit, "showing": False}


def switch(query: str = "", n: int = 0, from_end: bool = False, full_screen: bool = False,
           play: bool = False, world=None) -> str:
    """Go to the tab. Returns the line for the box."""
    world = world or WORLD
    try:
        tabs = world.tabs()
    except Exception:
        log.exception("couldn't read Brave's tabs")
        return whichbrowser.text("I couldn't read Brave's tabs.")
    if not tabs:
        return whichbrowser.text("Brave isn't open, so there's no tab to go to.")
    if query and n and query in SITE_KEYS:
        front = _front_win(tabs, world)          # that site's tabs, counted from the window in front
        mine = sorted((t for t in tabs if t.get("site") == SITE_KEYS[query]),
                      key=lambda t: _same_win(t["win"], front, world) == from_end)
        if n > len(mine):
            many = f"{len(mine)} {query.title()} tab{'s' if len(mine) != 1 else ''}"
            return f"There {'is' if len(mine) == 1 else 'are'} only {many} open." if mine else \
                f"There's no {query.title()} tab open."
        hit = mine[-n] if from_end else mine[n - 1]
    elif query:
        hit = find_named(query, tabs, world)
        if hit is None:
            return whichbrowser.text("I couldn't find a tab called \"{}\" in Brave.").format(query)
    else:
        hit, count = find_place(n, from_end, tabs, world)
        if hit is None:
            return (whichbrowser.text("That Brave window has only ") +
                    f"{count} tab{'s' if count != 1 else ''}, "
                    f"so there's no {_place_words(n, from_end)} tab.")
    title = short(hit.get("title") or hit.get("name") or "")
    win, tab, site = hit["win"], hit["tab"], hit.get("site")
    try:
        world.select(tab)
    except Exception:
        log.info("wincontrol: couldn't select the tab %r", _log_title(hit), exc_info=True)
        return f"I found the \"{title}\" tab, but couldn't switch to it."
    want = hit.get("title") or ""
    if want and not _seen(lambda: world.showing_title(win) == want, world, 0.4):
        now = _tab_now(hit, world)               # a title may change as it shows
        if not (now and now["showing"]):
            return f"I picked the \"{title}\" tab, but couldn't see it come up."
    if not world.bring_up(win):
        return whichbrowser.text("I switched to the \"{}\" tab, but couldn't bring Brave to the "
                                 "front.").format(title)
    try:
        world.remember(site, win, tab)
    except Exception:
        log.debug("couldn't remember the tab", exc_info=True)
    notes = []
    if play or full_screen:
        world.sleep(0.2)               # what comes next acts on the page: a moment to show
    if play and site in ("youtube", "netflix"):
        try:
            r = world.play(site, win, tab)
        except Exception:
            log.exception("playing in the switched tab")
            r = "It didn't start. Press play there."
        if r:
            notes.append(str(r))
    if full_screen:
        try:
            r = world.full_screen(site if site in ("youtube", "netflix", "prime", "hotstar")
                                  else None)
        except Exception as e:
            log.info("wincontrol: full screen failed: %s", e)
            r = "I couldn't make it full screen."
        if r and r != "It's already full screen.":
            notes.append(str(r))
    log.info("wincontrol: switched to tab %r (query %r, n %s, from_end %s, fs %s, play %s)",
             _log_title(hit), query, n, from_end, full_screen, play)
    line = f"Switched to the \"{title}\" tab."
    return " ".join([line] + notes)


# ---- close_thing -----------------------------------------------------------------------

# What each known app's windows are (exe names, lower case).
APP_EXES = {
    "spotify": {"spotify.exe"}, "brave": {"brave.exe"}, "vlc": {"vlc.exe"},
    "video player": {"vlc.exe", "mpc-hc64.exe", "mpc-hc.exe", "mpc-be64.exe",
                     "potplayermini64.exe", "potplayer.exe", "mpv.exe", "wmplayer.exe",
                     "microsoft.media.player.exe", "video.ui.exe"},
    "whatsapp": {"whatsapp.exe", "whatsapp.root.exe"}, "telegram": {"telegram.exe"},
    "claude": {"claude.exe"}, "discord": {"discord.exe"},
    "steam": {"steam.exe", "steamwebhelper.exe"}, "epic games": {"epicgameslauncher.exe"},
    "notepad": {"notepad.exe"}, "word": {"winword.exe"}, "excel": {"excel.exe"},
    "powerpoint": {"powerpnt.exe"}, "outlook": {"outlook.exe", "olk.exe"},
    "teams": {"ms-teams.exe", "teams.exe"}, "zoom": {"zoom.exe"},
    "obs": {"obs64.exe", "obs.exe"}, "chrome": {"chrome.exe"}, "edge": {"msedge.exe"},
    "firefox": {"firefox.exe"}, "apple tv": {"appletv.exe"},
    "wispr flow": {"wispr flow.exe"}, "task manager": {"taskmgr.exe"},
    "settings": {"systemsettings.exe"}, "calculator": {"calculatorapp.exe", "calc.exe"},
    "photos": {"photos.exe"}, "paint": {"mspaint.exe"}, "file explorer": {"explorer.exe"},
}
# Store apps show their window under ApplicationFrameHost: found by the window's title.
FRAME_HOST = "applicationframehost.exe"
FRAME_TITLES = {"settings": "settings", "calculator": "calculator", "photos": "photos",
                "apple tv": "apple tv"}
NAMES = {"spotify.exe": "Spotify", "brave.exe": "Brave", "vlc.exe": "VLC",
         "whatsapp.exe": "WhatsApp", "whatsapp.root.exe": "WhatsApp",
         "telegram.exe": "Telegram", "claude.exe": "Claude", "discord.exe": "Discord",
         "steam.exe": "Steam", "steamwebhelper.exe": "Steam",
         "epicgameslauncher.exe": "Epic Games", "notepad.exe": "Notepad",
         "winword.exe": "Word", "excel.exe": "Excel", "powerpnt.exe": "PowerPoint",
         "outlook.exe": "Outlook", "olk.exe": "Outlook", "ms-teams.exe": "Teams",
         "teams.exe": "Teams", "zoom.exe": "Zoom", "obs64.exe": "OBS", "chrome.exe": "Chrome",
         "msedge.exe": "Edge", "firefox.exe": "Firefox", "appletv.exe": "Apple TV",
         "wispr flow.exe": "Wispr Flow", "taskmgr.exe": "Task Manager",
         "systemsettings.exe": "Settings", "calculatorapp.exe": "Calculator",
         "photos.exe": "Photos", "mspaint.exe": "Paint", "explorer.exe": "File Explorer"}
KNOWN_EXES = set().union(*APP_EXES.values()) - {"explorer.exe"}
SHELL_CLASSES = {"Progman", "WorkerW", "Shell_TrayWnd", "Shell_SecondaryTrayWnd"}
NEVER_EXPLORER = {"explorer.exe"}
NEVER_JARVIS = {"python.exe", "pythonw.exe", "py.exe", "pyw.exe"}
NEVER_WINDOWS = {"dwm.exe", "csrss.exe", "winlogon.exe", "logonui.exe", "lockapp.exe",
                 "searchhost.exe", "searchapp.exe", "startmenuexperiencehost.exe",
                 "shellexperiencehost.exe", "textinputhost.exe", "sihost.exe",
                 "ctfmon.exe", "fontdrvhost.exe", "applicationframehost.exe",
                 "systemsettingsbroker.exe", "consent.exe", "credentialuibroker.exe"}

FOLDER_CLASSES = {"CabinetWClass", "ExploreWClass"}     # explorer.exe's folder windows

NO_EXPLORER = "I don't close the desktop or the taskbar."
NO_JARVIS = "That's me. Say \"shut down\" to turn me off."
NO_WINDOWS = "That's part of Windows, so I didn't close it."
NO_GAME = "A game is running there, so I didn't close it."
NO_BRAIN = "That's Second Brain, so I didn't close it."
NO_NAME = "I couldn't tell which app that window is, so I didn't close it."


def _app_name(exe: str, fallback: str = "") -> str:
    if exe and exe == whichbrowser.exe():
        return whichbrowser.name()
    return NAMES.get(exe) or (fallback.title() if fallback else exe.removesuffix(".exe"))


def find_app(want: str, world=None) -> tuple[int, int, str, str] | None:
    """The app's top window (find_apps)."""
    return next(iter(find_apps(want, world)), None)


def find_apps(want: str, world=None, exact: bool = False) -> list[tuple[int, int, str, str]]:
    """(hwnd, pid, exe, title) of the app's windows, by the app's own program (never
    a window or tab title, except a store app's frame), topmost first. exact: a name not
    in APP_EXES must be the whole program name or frame title, not its beginning."""
    world = world or WORLD
    out = []
    want = (want or "").strip().lower()
    exes = {whichbrowser.exe()} if whichbrowser.key(want) == "brave" else APP_EXES.get(want)
    frame = FRAME_TITLES.get(want, want if exes is None else "")
    sq = _squash(want)
    for hwnd, pid, title in world.windows():
        try:
            if world.class_name(hwnd) in SHELL_CLASSES:
                continue
            exe = world.exe_of(pid)
        except Exception:
            continue
        if not exe:
            continue
        if exes is not None:
            if exe in exes:
                out.append((hwnd, pid, exe, title))
                continue
        else:
            stem = _squash(exe.removesuffix(".exe"))
            if stem == sq or (not exact and len(sq) >= 4 and stem.startswith(sq)) or \
                    _squash(NAMES.get(exe, "")) == sq:
                out.append((hwnd, pid, exe, title))
                continue
        if exe == FRAME_HOST and frame and (
                _squash(title) == sq if exact and exes is None else
                _squash(title).startswith(_squash(frame))):
            out.append((hwnd, pid, exe, title))
            continue
    return out


def _folder_title(title: str) -> str:
    """ "Downloads and 2 more tabs - File Explorer" -> "Downloads" (a full path: its end)."""
    t = re.sub(r"\s+-\s+File Explorer$", "", title or "")
    t = re.sub(r" and \d+ more tabs?$", "", t).strip()
    return t.rstrip("\\").rsplit("\\", 1)[-1] or t


def _folders(world) -> list[tuple[int, int, str, str]]:
    """His open folder windows (hwnd, pid, exe, title), topmost first."""
    return [w for w in find_apps("file explorer", world)
            if world.class_name(w[0]) in FOLDER_CLASSES]


def _refusal(hwnd: int, pid: int, exe: str, title: str, world) -> str | None:
    if not hwnd:
        return "There's no window in front to close."
    try:
        if world.class_name(hwnd) in SHELL_CLASSES:
            return NO_EXPLORER
    except Exception:
        return NO_NAME
    if pid and pid == world.own_pid():
        return NO_JARVIS
    if not exe:
        return NO_NAME
    if exe in NEVER_EXPLORER:
        # A folder window closes like any other (design note); explorer.exe itself
        # (the desktop, the taskbar) never.
        return None if world.class_name(hwnd) in FOLDER_CLASSES else NO_EXPLORER
    if exe in NEVER_JARVIS or "jarvis" in exe:
        return NO_JARVIS
    if "second brain" in (title or "").lower() or "secondbrain" in exe:
        return NO_BRAIN
    if exe in NEVER_WINDOWS and not (exe == FRAME_HOST and title):
        return NO_WINDOWS
    if world.gaming():
        game = _squash(world.game_name())
        if exe not in KNOWN_EXES or (len(game) >= 4 and (game in _squash(title) or
                                                         game in _squash(exe))):
            return NO_GAME
    return None


# The program whose window was closed last: (world, exe, when), for "close the other one".
OTHER_S = 60.0
_closed: tuple | None = None


def _remember_closed(pid: int, world) -> None:
    global _closed
    _closed = (world, world.exe_of(pid), world.clock())


def _closed_one(world) -> None:
    global _shut
    _shut = (world, world.clock())


def _close_window_now(hwnd: int, pid: int, name: str, world) -> str:
    """WM_CLOSE to that window (after his OK), checked."""
    if not world.is_window(hwnd) or world.pid_of(hwnd) != pid:
        return f"{name[:1].upper()}{name[1:]} is already closed."
    if not world.post_close(hwnd):
        from . import winfocus
        return winfocus.admin_line(hwnd, name, "close it. The X in its corner does.") or \
            f"Windows didn't let me close {name}."
    _closed_one(world)
    end = world.clock() + CLOSE_WAIT_S
    while world.clock() < end:
        world.sleep(0.2)
        if not world.is_window(hwnd):
            _remember_closed(pid, world)
            log.info("wincontrol: closed %s", name)
            return f"Closed {name}."
    log.info("wincontrol: %s still open after WM_CLOSE", name)
    return f"I asked {name} to close, but it's still open (it may be asking you something)."


def _log_title(hit: dict) -> str:
    """The tab's title for the log, without codes and passwords."""
    return short(titlemask.shown(hit.get("title") or hit.get("name"), whichbrowser.exe(), hit.get("site") or ""))


def tab_of(hit: dict, world) -> tuple:
    """Confirm.closes for one tab."""
    title = hit.get("title") or hit.get("name") or ""
    return ((world.hwnd_of(hit["win"]), title),) if title else ()


def _close_tab_now(hit: dict, world, ask: bool = False):
    """Ctrl+W on that tab: shown, Brave in front, still that tab. ask: he is asked first when text stands in a box there."""
    win, tab = hit["win"], hit["tab"]
    title = short(hit.get("title") or hit.get("name") or "")
    want = hit.get("title") or ""
    hwnd = world.hwnd_of(win)
    if not hwnd or not world.is_window(hwnd):
        return whichbrowser.text("That Brave window is gone, so nothing was closed.")
    if world.showing_title(win) != want:
        try:
            world.select(tab)
        except Exception:
            return f"The \"{title}\" tab is gone, so nothing was closed."
        world.sleep(0.2)
    if not world.bring_up(win):
        return whichbrowser.text("I couldn't bring Brave to the front, so I didn't close the tab.")
    if world.showing_title(win) != want:
        return whichbrowser.text("Brave isn't showing the \"{}\" tab, so I didn't close "
                                 "anything.").format(title)
    if world.foreground() != hwnd:
        return whichbrowser.text("Brave isn't in front any more, so I didn't close the tab.")
    if ask and world.drafts(hwnd):
        from .tools import Confirm
        return Confirm(f"Text stands in a box of the \"{title}\" tab. Close it anyway?", lambda: _close_tab_now(hit, world), kind="close", closes=tab_of(hit, world))
    try:
        world.press(hwnd, ["ctrl"], "w", 1)
    except RuntimeError as e:
        return str(e) or "I stopped before closing the tab."
    if not _seen(lambda: not world.is_window(hwnd) or world.showing_title(win) != want, world) and \
            _tab_now(hit, world):                # else its neighbour has the same title
        return f"I asked the \"{title}\" tab to close, but couldn't see it go (it may be asking you something)."
    log.info("wincontrol: closed the tab %r", _log_title(hit))
    return f"Closed the \"{title}\" tab."


def _close_tab(name: str, world):
    from .tools import Confirm
    try:
        tabs = world.tabs()
    except Exception:
        log.exception("couldn't read Brave's tabs")
        return whichbrowser.text("I couldn't read Brave's tabs.")
    if not tabs:
        return whichbrowser.text("Brave isn't open, so there's no tab to close.")
    if name:
        hit = find_named(name, tabs, world)
        if hit is None:
            return whichbrowser.text("I couldn't find a tab called \"{}\" in Brave.").format(name)
    else:
        hit = showing_tab(tabs, world)
        if hit is None:
            return whichbrowser.text("I couldn't tell which Brave tab is showing, so I didn't "
                                     "close anything.")
    title = short(hit.get("title") or hit.get("name") or "") or "this"
    return Confirm(whichbrowser.text("Close the \"{}\" tab in Brave?").format(title),
                   lambda: _close_tab_now(hit, world, True), kind="close",
                   closes=tab_of(hit, world), at_once=True)


def _window_name(win: tuple, app: str = "") -> str:
    hwnd, pid, exe, title = win
    if exe in NEVER_EXPLORER:
        return f"the {_folder_title(title)} folder"
    if exe == FRAME_HOST:
        return short(title, 30) or app.title()
    return _app_name(exe, app)


def _ask_close(win: tuple, world, question: str = "", app: str = ""):
    """The Confirm for that window, or the line saying why it stays open."""
    from .tools import Confirm
    hwnd, pid, exe, title = win
    no = _refusal(hwnd, pid, exe, title, world)
    if no:
        return no
    name = _window_name(win, app)
    if exe in NEVER_EXPLORER or not question:
        question = (f"Close {name}?" if exe != whichbrowser.exe() else
                    whichbrowser.text("Close the Brave window, with all its tabs?"))
    if exe == whichbrowser.exe():
        try:
            n = sum(1 for t in world.tabs() if world.hwnd_of(t["win"]) == hwnd)
        except Exception:
            n = 0
        if n > 1:
            question = whichbrowser.text(f"Close Brave with all {n} tabs?")
        elif n < 1:                       # tabs unreadable: still a whole browser
            question = whichbrowser.text("Close Brave with all its tabs?")
    return Confirm(question.replace("{name}", name),
                   lambda: _close_window_now(hwnd, pid, name, world), kind="close", closes=((hwnd, ""),))


def _labels_of(wins: list[tuple]) -> list[str]:
    """What tells these windows apart: their titles, or their apps when those differ."""
    if len({w[2] for w in wins}) > 1:
        return [_window_name(w) for w in wins]
    out = []
    for w in wins:
        name = _window_name(w)
        title = _folder_title(w[3]) if w[2] in NEVER_EXPLORER else \
            re.sub(rf"\s+-\s+{re.escape(name)}$", "", w[3], flags=re.I)
        out.append(short(title, 40))
    return out


def _one_of(wins: list[tuple], world, app: str = ""):
    """Close the one of these in front, or the only one, else ask which."""
    from .tools import Question
    front = world.foreground()
    labels = _labels_of(wins)
    first = {}                              # same name twice: the topmost
    for win, label in zip(wins, labels):
        first.setdefault(label, win)
        if win[0] == front:
            return _ask_close(win, world, app=app)
    if len(first) == 1:
        return _ask_close(wins[0], world, app=app)

    def answer(text: str):
        said = _norm(text)
        place = _place(re.sub(r" (?:one|window|folder)$", "", said))
        if place is not None:
            n, from_end = place
            i = len(first) - n if from_end else n - 1
            return _ask_close(list(first.values())[i], world, app=app) \
                if 0 <= i < len(first) else None
        scores = {label: name_score(said, label) for label in first}
        best = max(scores.values())
        hits = [label for label, sc in scores.items() if sc == best]
        if best < WORD_OK or len(hits) != 1:
            return None
        return _ask_close(first[hits[0]], world, app=app)
    return Question(f"Which one: {', '.join(list(first)[:6])}?", on_answer=answer)


def _front(world) -> tuple[int, int, str, str]:
    hwnd = world.foreground()
    pid = world.pid_of(hwnd) if hwnd else 0
    return (hwnd, pid, world.exe_of(pid) if pid else "",
            next((t for h, _, t in world.windows() if h == hwnd), ""))


def _close_folder(name: str, world):
    wins = _folders(world)
    if name:
        exact = [w for w in wins if _squash(_folder_title(w[3])) == _squash(name)]
        wins = exact or [w for w in wins if name_score(name, _folder_title(w[3])) >= WORD_OK]
    if not wins:
        return f"I don't see the {name.title()} folder open." if name else \
            "I don't see a folder open."
    return _one_of(wins, world)


def _closable(world) -> list[tuple]:
    """Every window that may be closed (never Jarvis, the desktop, a game...)."""
    out = []
    for hwnd, pid, title in world.windows():
        win = (hwnd, pid, world.exe_of(pid), title)
        if _refusal(*win, world) is None:
            out.append(win)
    return out


def _close_other(world):
    """ "close the other one": the other window of the app he just closed one of, or of
    the app in front, or the only other window. Never Brave (a window full of tabs)."""
    front = _front(world)
    others = [w for w in _closable(world) if w[0] != front[0] and w[2] != whichbrowser.exe()]
    exe = front[2]
    if _closed and _closed[0] is world and world.clock() - _closed[2] < OTHER_S:
        exe = _closed[1]
        if front[2] == exe and exe != whichbrowser.exe() and _refusal(*front, world) is None:
            others.insert(0, front)         # the one left, now in front itself
    same = [w for w in others if w[2] == exe]
    if not others:
        return "I don't see another window to close."
    return _one_of(same or others, world)


def _close_many(wins: list[tuple], world, cancel=None) -> str:
    """WM_CLOSE to each (after his OK). One that asks him something stays open. cancel: only
    control mode gives one; once it is set ("terminate") no other window is closed."""
    wins = [w for w in wins if world.is_window(w[0]) and world.pid_of(w[0]) == w[1]]
    rest: list[tuple] = []
    for i, w in enumerate(wins):
        if cancel is not None and cancel.is_set():
            wins, rest = wins[:i], wins[i:]
            break
        world.post_close(w[0])
        _closed_one(world)
    end = world.clock() + CLOSE_WAIT_S
    left = wins
    while left and world.clock() < end:
        world.sleep(0.2)
        left = [w for w in left if world.is_window(w[0])]
    n = len(wins) - len(left)
    log.info("wincontrol: closed %d windows, %d still open", n, len(left))
    line = f"Closed {n} window{'' if n == 1 else 's'}."
    if left:
        names = ", ".join(dict.fromkeys(_window_name(w) for w in left))
        line += f" Still open (maybe asking you something): {names}."
    if rest:
        line += f" Left alone: {', '.join(dict.fromkeys(_window_name(w) for w in rest))}."
    return line


def _close_all(which: str, world):
    from .tools import Confirm
    if which == "tabs":
        tabs = world.tabs()
        hwnds = dict.fromkeys(world.hwnd_of(t["win"]) for t in tabs)
        wins = [(h, world.pid_of(h), whichbrowser.exe(), "") for h in hwnds if h]
        question = whichbrowser.text(f"Close all {len(tabs)} tabs in Brave?")
    else:
        wins = _closable(world)
        names = list(dict.fromkeys(_window_name(w) for w in wins))
        more = f" and {len(names) - 6} more" if len(names) > 6 else ""
        question = f"Close all {len(wins)} windows ({', '.join(names[:6])}{more})?"
    if not wins:
        return "I don't see anything open to close."
    return Confirm(question, lambda cancel=None: _close_many(wins, world, cancel), kind="close_all",
                   closes=tuple((w[0], "") for w in wins))


def _close_several(things: list, world):
    """One question for all of them; what can't be closed is said at the end."""
    from .tools import Confirm
    asks, lines = [], []
    for what, app in things:
        out = close(what, app, world)
        if isinstance(out, Confirm):
            asks.append(out)
        elif isinstance(out, str):
            lines.append(out)
        else:
            lines.append(f"More than one {app or 'folder'} window is open, so I left those.")
    if not asks:
        return " ".join(lines)
    names = [re.sub(r"^Close |\?$", "", c.question) for c in asks]
    said = " and ".join(filter(None, [", ".join(names[:-1]), names[-1]]))

    def resume(cancel=None):
        done = []
        for c in asks:
            if cancel is not None and cancel.is_set():
                break
            out = c.resume(cancel) if cancel is not None and "cancel" in inspect.signature(c.resume).parameters else c.resume()
            done.append(out if isinstance(out, str) else f"I left this one open. {out.question}")
        return " ".join(done + lines)
    return Confirm(f"Close {said}?", resume, kind="close",
                   closes=tuple(x for c in asks for x in c.closes) if all(c.closes for c in asks) else ())


def close(what: str = "tab", app: str = "", world=None, things: list | None = None):
    """The Confirm for closing (or a line saying why not, or which one). Its resume does
    it. "Close it" carries `recheck`: control mode asks it again, just before the key is
    sent, whether the window (and tab) in front is still the one his command opened."""
    world = world or WORLD
    got = _close(what, app, world, things)
    if _what(what) == "it" and hasattr(got, "resume"):
        hwnd0 = world.foreground()
        id0 = _showing_id(world, hwnd0)[1]
        key0 = _tab_key(world, hwnd0)

        def still_it() -> bool:          # the very window (and tab) decided on, just now
            if world.foreground() != hwnd0:
                return False
            if id0 is not None:
                return _showing_id(world, hwnd0)[1] == id0
            return _tab_key(world, hwnd0) == key0
        got.recheck = still_it
    return got


def _close(what: str, app: str, world, things: list | None):
    from .tools import Confirm
    what = _what(what)
    app = " ".join(str(app or "").lower().split())
    if what == "several":
        return _close_several(things or [], world)
    if what == "all":
        return _close_all(app, world)
    if what == "other":
        return _close_other(world)
    if what == "folder" or (what == "app" and APP_WORDS.get(app) == "file explorer"):
        return _close_folder(app if what == "folder" else "", world)
    if what == "folders":
        wins = _folders(world)
        if len(wins) < 2:
            return _close_folder("", world)
        return Confirm(f"Close all {len(wins)} folders?", lambda cancel=None: _close_many(
            wins, world, cancel), kind="close", closes=tuple((w[0], "") for w in wins))
    if what == "it":
        front = _front(world)
        if front[2] == whichbrowser.exe() and any(world.hwnd_of(t["win"]) == front[0]
                                           for t in world.tabs()):
            return _close_tab("", world)    # the tab he looks at, never the whole window
        front_win = _front(world)
        label = _labels_of([front_win])[0] if front_win[0] else ""
        name = _window_name(front_win) if front_win[0] else ""
        ask = (f"Close {name}, {label}?" if label and label.lower() != name.lower()
               and front_win[2] not in NEVER_EXPLORER else "Close this {name} window?")
        return _ask_close(front_win, world, ask)
    if what == "tab":
        return _close_tab(app, world)
    if app in ("", "this", "it", "window", "this window", "app", "this app", "front"):
        return _ask_close(_front(world), world, "Close this {name} window?")
    wins = find_apps(app, world, exact=True) or find_apps(app, world)
    if not wins:
        # A site, or an app open only as a Brave tab (WhatsApp Web): its tab.
        try:
            tabs = world.tabs()
        except Exception:
            tabs = []
        if tabs and len(_squash(app)) >= 3 and find_named(app, tabs, world):
            return _close_tab(app, world)
        return f"I don't see {app.title() if app in APP_WORDS.values() else app} open."
    return _one_of(wins, world, app)


# ---- press_key -------------------------------------------------------------------------

_KEY_NAMES = {"space": "Space", "esc": "Escape", "tab": "Tab", "home": "Home", "end": "End",
              "pageup": "Page Up", "pagedown": "Page Down", "left": "the left arrow",
              "right": "the right arrow", "up": "the up arrow", "down": "the down arrow",
              "plus": "+", "enter": "Enter", "delete": "Delete", "backspace": "Backspace",
              "insert": "Insert", "win": "the Windows key"}


def key_label(key: str) -> str:
    parts = [p for p in str(key or "").lower().split("+") if p]
    if not parts:
        return "that key"
    *mods, k = parts
    name = _KEY_NAMES.get(k) or k.upper()
    if not mods:
        return name
    return "+".join([m.title() for m in mods] + [_KEY_NAMES.get(k, k.upper())
                                                 .replace("the ", "")])


def key_refusal(key: str) -> str | None:
    """Why that key isn't pressed, or None."""
    parts = [p for p in str(key or "").lower().split("+") if p]
    if not parts:
        return "Which key?"
    k = parts[-1]
    if k == "enter":
        # Alone: typer.press_enter decides (chat asks, posting never...). 2026-11-28
        return "I only press Enter on its own." if len(parts) > 1 else None
    if k in ("delete", "backspace"):
        return f"I don't press {_KEY_NAMES[k]}: it deletes things."
    if k == "win" or any(p in ("win", "windows") for p in parts):
        return "I don't press the Windows key."
    if k == "insert":
        return "I don't press Insert."
    from . import control
    try:
        control.validate_keys("", "+".join(parts))
    except control.BadKeys as e:
        return str(e)
    return None


def press(key: str, times: int = 1, world=None) -> str:
    """Press it on the window in front. Returns the line for the box."""
    world = world or WORLD
    try:
        times = max(1, min(int(times or 1), MAX_TIMES))
    except (TypeError, ValueError):
        times = 1
    no = key_refusal(key)
    if no:
        return no
    if world.gaming():
        return "A game is running, so I didn't press anything (keys do things in games)."
    if str(key).strip().lower() == "enter":
        return world.press_enter(times)   # typer's Enter rules (design note)
    from . import control
    mods, k = control.validate_keys("", "+".join(p for p in str(key).lower().split("+")
                                                  if p))
    hwnd = world.foreground()
    if not hwnd:
        return "There's no window in front to press it in."
    try:
        if world.class_name(hwnd) in SHELL_CLASSES:
            return "There's no window in front to press it in, only the desktop."
    except Exception:
        pass
    if world.pid_of(hwnd) == world.own_pid():
        return "That's my own window, so I didn't press anything."
    from . import winfocus
    if no := winfocus.admin_line(hwnd, _app_name(world.exe_of(world.pid_of(hwnd)), ""),
                                 "press keys in it. Press it yourself there."):
        return no
    try:
        world.press(hwnd, mods, k, times)
    except RuntimeError as e:
        return str(e) or "I stopped pressing."
    log.info("wincontrol: pressed %s x%d into %s", "+".join(mods + [k]), times,
             world.exe_of(world.pid_of(hwnd)) or "?")
    label = key_label(key)
    return f"Pressed {label}" + (f" {times} times." if times > 1 else ".")


# ---- plans -----------------------------------------------------------------------------

def _what(what) -> str:
    w = str(what or "").lower()
    return w if w in ("app", "folder", "folders", "it", "other", "several", "all") else "tab"


def _int(v, default: int = 0) -> int:
    try:
        return int(v)
    except (TypeError, ValueError):
        return default


def plan(name: str, args: dict | None = None):
    if name not in ACTIONS:
        return None
    from .tools import Plan
    a = dict(args or {})
    if name == "tab_switch":
        query = " ".join(str(a.get("query") or "").split())
        n = max(0, _int(a.get("n"), 0))
        from_end = bool(a.get("from_end"))
        fs = bool(a.get("full_screen"))
        play = bool(a.get("play"))
        if not query and n < 1:
            n, from_end = (1, True) if from_end else (0, False)
        if not query and n < 1:
            return Plan("Tab", lambda: "Which tab? Say its name or its place, like the "
                                       "second tab.")
        what = query or f"{_place_words(n, from_end)} tab"
        label = f"Tab  ·  {what}" + ("  ·  play" if play else "") + \
            ("  ·  full screen" if fs else "")
        return Plan(label, lambda: switch(query, n, from_end, fs, play))
    if name == "close_thing":
        what = _what(a.get("what"))
        app = " ".join(str(a.get("app") or "").split())
        if what == "tab":
            label = f"Close  ·  {app} tab" if app else "Close  ·  this tab"
        elif what == "app":
            label = f"Close  ·  {app}" if app else "Close  ·  this window"
        else:
            things = [t for t in a.get("things") or [] if len(t) == 2]
            label = "Close  ·  " + {
                "folder": f"{app} folder".strip(), "folders": "all folders",
                "it": "this", "other": "the other one", "all": f"all {app}",
                "several": ", ".join(str(t[1] or t[0]) for t in things)}[what]
            return Plan(label, lambda: close(what, app, things=things))
        return Plan(label, lambda: close(what, app))
    key = str(a.get("key") or "").strip().lower()
    times = max(1, min(_int(a.get("times"), 1) or 1, MAX_TIMES))
    return Plan(f"Press  ·  {key_label(key)}" + (f" x{times}" if times > 1 else ""),
                lambda: press(key, times))


COMMANDS = [
    {"bucket": "web", "action": "tab_switch", "title": "Go to a Brave tab by name or place",
     "say": ["go to the jiyein kyu tab", "play the jiyein kyu tab",
             "open the jiyein kyu tab full screen", "switch to the YouTube tab",
             "open the 2nd last tab in full screen", "go to the third tab",
             "jiyein kyu tab kholo"],
     "does": "Finds the Brave tab by the words of its title (close spellings work) or by "
             "its place in the window in front, shows it and brings Brave up. Play starts "
             "a paused YouTube or Netflix video there; full screen makes it full screen.",
     "notes": ["fixed phrase", "Hindi works", "works from Telegram too",
               "never opens anything else when no tab fits"]},
    {"bucket": "apps", "action": "close_thing", "title": "Close a tab, an app or a folder",
     "say": ["close this tab", "close the YouTube tab", "close Spotify", "quit Spotify",
             "close this window", "close the Downloads folder", "close all folders",
             "close it", "close the other one", "close Notepad and Calculator",
             "close all windows", "tab band karo"],
     "does": "Closes the Brave tab (Ctrl+W, with Brave still in front and still on that "
             "tab), the folder or the app's window (a normal close, never Alt+F4, so an "
             "unsaved file still asks you). One tab goes at once; a window, an app, a folder "
             "or several things after your \"allowed, allowed\". In control mode those close "
             "straight away too; \"close everything\", \"close it\" without \"Hey Jarvis\", an "
             "app you're in a call with and closing without saving ask there.",
     "notes": ["fixed phrase", "one tab: at once; windows and several: asks", "never closes "
               "Jarvis, the desktop, the taskbar or a game"]},
    {"bucket": "apps", "action": "press_key", "title": "Press a key",
     "say": ["press f", "press space", "hit escape", "press k",
             "press the right arrow twice", "press f5", "f dabao"],
     "does": "Presses that key on the window in front, up to 10 times, with no question. "
             "Enter works too (it asks first in a chat, where it sends). Delete, Backspace, "
             "the Windows key and keys that close, save or paste are never pressed.",
     "notes": ["fixed phrase", "Hindi works", "works from Telegram too",
               "never while a game runs"]},
]
