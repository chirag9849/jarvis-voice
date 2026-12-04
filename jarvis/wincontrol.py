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
  video there (browser._play_if_paused / browser.netflix_resume); full screen through the
  site's own full-screen helper (YouTube / Netflix / Prime Video / JioHotstar) or Brave's
  F11 (control.app_control). No match: one clear line, never another action, no question.
- `close_thing {what: "tab" | "app", app}`: a tab ("" = the one showing, else the tab
  named `app`) closes with Ctrl+W in Brave, pressed through control._press (Brave must
  still be in front and still show that tab); an app (`app` its name, "" = the window in
  front) gets WM_CLOSE (PostMessage) on its top window, never Alt+F4. Rule 6: closing is
  the easier tier, so the plan returns `tools.Confirm(question, resume, kind="close")`
  and only his "allowed, allowed" (or "allowed, allowed" in the command, or Telegram's
  full access) runs it. Never closed: Jarvis itself, File Explorer / the desktop /
  taskbar, parts of Windows, a game, a window whose app can't be told.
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
import logging
import os
import re
import time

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
    return t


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
        args = {"query": name, "n": 0, "from_end": False, "full_screen": fs}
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
            "second brain", "the second brain", "my eyes", "your eyes", "mouth"}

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


def _parse_close(t: str) -> tuple[str, dict] | None:
    if not re.search(r"\b(?:close|shut|exit|quit|band|hatao|hata)\b", t):
        return None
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
        if name is None:
            return None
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
    if name in APP_WORDS:
        return "close_thing", {"what": "app", "app": APP_WORDS[name]}
    if name in SITE_WORDS:
        return "close_thing", {"what": "app", "app": SITE_WORDS[name]}
    if kind in ("app", "application", "program", "window") and name not in _NAME_FILL and \
            len(name.split()) <= 3 and not any(w in _NOT_NAME for w in name.split()):
        return "close_thing", {"what": "app", "app": name}
    return None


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

class _World:
    """The real calls. Tests pass a fake with the same methods."""

    def tabs(self) -> list[dict]:
        """browser.brave_tabs(): {"win", "tab", "name", "title", "site", "audible",
        "showing"} in window order (the window used last first)."""
        from . import browser
        return browser.brave_tabs()

    def hwnd_of(self, win) -> int:
        return int(getattr(win, "NativeWindowHandle", 0) or 0)

    def foreground(self) -> int:
        from . import control
        return int(control.user32.GetForegroundWindow() or 0)

    def showing_title(self, win) -> str:
        from . import sites
        return sites.clean(getattr(win, "Name", "") or "")

    def select(self, tab) -> None:
        tab.GetSelectionItemPattern().Select()

    def bring_up(self, win) -> bool:
        from . import browser
        return bool(browser._bring_up(win))

    def remember(self, site: str | None, win, tab) -> None:
        from . import browser
        if site in getattr(browser, "REUSE_SITES", ()):
            browser.remember_tab(site, win, tab)

    def play(self, site: str, win, tab) -> str | None:
        from . import browser
        if site == "youtube":
            browser._play_if_paused(win, tab)
            return None
        if site == "netflix":
            return browser.netflix_resume(win, wait_s=0.5)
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

    def press(self, hwnd: int, mods: list[str], key: str, times: int) -> None:
        """control._press: checks before every press that the window is still in front
        (and in Brave that its tab didn't change). Raises RuntimeError when it isn't."""
        from . import control
        control._press(hwnd, mods, key, times)

    def windows(self) -> list[tuple[int, int, str]]:
        from . import winfocus
        return winfocus.top_windows()

    def pid_of(self, hwnd: int) -> int:
        import ctypes
        from ctypes import wintypes
        pid = wintypes.DWORD(0)
        ctypes.windll.user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
        return int(pid.value)

    def exe_of(self, pid: int) -> str:
        try:
            import psutil
            return (psutil.Process(pid).name() or "").lower()
        except Exception:
            return ""

    def class_name(self, hwnd: int) -> str:
        import ctypes
        buf = ctypes.create_unicode_buffer(256)
        ctypes.windll.user32.GetClassNameW(hwnd, buf, 256)
        return buf.value

    def is_window(self, hwnd: int) -> bool:
        import ctypes
        u = ctypes.windll.user32
        return bool(u.IsWindow(hwnd)) and bool(u.IsWindowVisible(hwnd))

    def post_close(self, hwnd: int) -> bool:
        import ctypes
        return bool(ctypes.windll.user32.PostMessageW(hwnd, 0x0010, 0, 0))   # WM_CLOSE

    def gaming(self) -> bool:
        try:
            from . import games
        except Exception:
            return False
        try:
            return bool(games.is_gaming())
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

def switch(query: str = "", n: int = 0, from_end: bool = False, full_screen: bool = False,
           play: bool = False, world=None) -> str:
    """Go to the tab. Returns the line for the box."""
    world = world or WORLD
    try:
        tabs = world.tabs()
    except Exception:
        log.exception("couldn't read Brave's tabs")
        return "I couldn't read Brave's tabs."
    if not tabs:
        return "Brave isn't open, so there's no tab to go to."
    if query:
        hit = find_named(query, tabs, world)
        if hit is None:
            return f"I couldn't find a tab called \"{query}\" in Brave."
    else:
        hit, count = find_place(n, from_end, tabs, world)
        if hit is None:
            return (f"That Brave window has only {count} tab{'s' if count != 1 else ''}, "
                    f"so there's no {_place_words(n, from_end)} tab.")
    title = short(hit.get("title") or hit.get("name") or "")
    win, tab, site = hit["win"], hit["tab"], hit.get("site")
    try:
        world.select(tab)
    except Exception:
        log.info("wincontrol: couldn't select the tab %r", title, exc_info=True)
        return f"I found the \"{title}\" tab, but couldn't switch to it."
    world.sleep(0.2)
    if not world.bring_up(win):
        return f"I switched to the \"{title}\" tab, but couldn't bring Brave to the front."
    try:
        world.remember(site, win, tab)
    except Exception:
        log.debug("couldn't remember the tab", exc_info=True)
    notes = []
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
             title, query, n, from_end, full_screen, play)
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

NO_EXPLORER = "I don't close File Explorer, the desktop or the taskbar."
NO_JARVIS = "That's me. Say \"shut down\" to turn me off."
NO_WINDOWS = "That's part of Windows, so I didn't close it."
NO_GAME = "A game is running there, so I didn't close it."
NO_NAME = "I couldn't tell which app that window is, so I didn't close it."


def _app_name(exe: str, fallback: str = "") -> str:
    return NAMES.get(exe) or (fallback.title() if fallback else exe.removesuffix(".exe"))


def find_app(want: str, world=None) -> tuple[int, int, str, str] | None:
    """(hwnd, pid, exe, title) of the app's top window, by the app's own program (never
    a window or tab title, except a store app's frame), topmost first."""
    world = world or WORLD
    want = (want or "").strip().lower()
    exes = APP_EXES.get(want)
    frame = FRAME_TITLES.get(want, want if want not in APP_EXES else "")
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
                return hwnd, pid, exe, title
        else:
            stem = _squash(exe.removesuffix(".exe"))
            if stem == sq or (len(sq) >= 4 and stem.startswith(sq)) or \
                    _squash(NAMES.get(exe, "")) == sq:
                return hwnd, pid, exe, title
        if exe == FRAME_HOST and frame and _squash(title).startswith(_squash(frame)):
            return hwnd, pid, exe, title
    return None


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
        return NO_EXPLORER
    if exe in NEVER_JARVIS or "jarvis" in exe:
        return NO_JARVIS
    if exe in NEVER_WINDOWS and not (exe == FRAME_HOST and title):
        return NO_WINDOWS
    if world.gaming():
        game = _squash(world.game_name())
        if exe not in KNOWN_EXES or (len(game) >= 4 and (game in _squash(title) or
                                                         game in _squash(exe))):
            return NO_GAME
    return None


def _close_window_now(hwnd: int, pid: int, name: str, world) -> str:
    """WM_CLOSE to that window (after his OK), checked."""
    if not world.is_window(hwnd) or world.pid_of(hwnd) != pid:
        return f"{name} is already closed."
    if not world.post_close(hwnd):
        return f"Windows didn't let me close {name}."
    end = world.clock() + CLOSE_WAIT_S
    while world.clock() < end:
        world.sleep(0.2)
        if not world.is_window(hwnd):
            log.info("wincontrol: closed %s", name)
            return f"Closed {name}."
    log.info("wincontrol: %s still open after WM_CLOSE", name)
    return f"I asked {name} to close, but it's still open (it may be asking you something)."


def _close_tab_now(hit: dict, world) -> str:
    """Ctrl+W on that tab (after his OK): shown, Brave in front, still that tab."""
    win, tab = hit["win"], hit["tab"]
    title = short(hit.get("title") or hit.get("name") or "")
    want = hit.get("title") or ""
    hwnd = world.hwnd_of(win)
    if not hwnd or not world.is_window(hwnd):
        return "That Brave window is gone, so nothing was closed."
    if world.showing_title(win) != want:
        try:
            world.select(tab)
        except Exception:
            return f"The \"{title}\" tab is gone, so nothing was closed."
        world.sleep(0.2)
    if not world.bring_up(win):
        return "I couldn't bring Brave to the front, so I didn't close the tab."
    if world.showing_title(win) != want:
        return f"Brave isn't showing the \"{title}\" tab, so I didn't close anything."
    if world.foreground() != hwnd:
        return "Brave isn't in front any more, so I didn't close the tab."
    try:
        world.press(hwnd, ["ctrl"], "w", 1)
    except RuntimeError as e:
        return str(e) or "I stopped before closing the tab."
    log.info("wincontrol: closed the tab %r", title)
    return f"Closed the \"{title}\" tab."


def _close_tab(name: str, world):
    from .tools import Confirm
    try:
        tabs = world.tabs()
    except Exception:
        log.exception("couldn't read Brave's tabs")
        return "I couldn't read Brave's tabs."
    if not tabs:
        return "Brave isn't open, so there's no tab to close."
    if name:
        hit = find_named(name, tabs, world)
        if hit is None:
            return f"I couldn't find a tab called \"{name}\" in Brave."
    else:
        hit = showing_tab(tabs, world)
        if hit is None:
            return "I couldn't tell which Brave tab is showing, so I didn't close anything."
    title = short(hit.get("title") or hit.get("name") or "") or "this"
    return Confirm(f"Close the \"{title}\" tab in Brave?",
                   lambda: _close_tab_now(hit, world), kind="close")


def close(what: str = "tab", app: str = "", world=None):
    """The Confirm for closing (or a line saying why not). Its resume does it."""
    from .tools import Confirm
    world = world or WORLD
    what = "app" if str(what).lower() == "app" else "tab"
    app = " ".join(str(app or "").lower().split())
    if what == "tab":
        return _close_tab(app, world)
    if app in ("", "this", "it", "window", "this window", "app", "this app", "front"):
        hwnd = world.foreground()
        pid = world.pid_of(hwnd) if hwnd else 0
        exe = world.exe_of(pid) if pid else ""
        title = ""
        for h, p, t in world.windows():
            if h == hwnd:
                title = t
                break
        no = _refusal(hwnd, pid, exe, title, world)
        if no:
            return no
        name = _app_name(exe)
        if exe == FRAME_HOST:
            name = short(title, 30)
        return Confirm(f"Close this {name} window?",
                       lambda: _close_window_now(hwnd, pid, name, world), kind="close")
    found = find_app(app, world)
    if found is None:
        # A site, or an app open only as a Brave tab (WhatsApp Web): its tab.
        try:
            tabs = world.tabs()
        except Exception:
            tabs = []
        if tabs and len(_squash(app)) >= 3 and find_named(app, tabs, world):
            return _close_tab(app, world)
        return f"I don't see {app.title() if app in APP_WORDS.values() else app} open."
    hwnd, pid, exe, title = found
    no = _refusal(hwnd, pid, exe, title, world)
    if no:
        return no
    name = _app_name(exe, app)
    if exe == FRAME_HOST:
        name = short(title, 30) or app.title()
    question = (f"Close {name}?" if exe != "brave.exe" else
                "Close the Brave window, with all its tabs?")
    return Confirm(question, lambda: _close_window_now(hwnd, pid, name, world),
                   kind="close")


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
    try:
        world.press(hwnd, mods, k, times)
    except RuntimeError as e:
        return str(e) or "I stopped pressing."
    log.info("wincontrol: pressed %s x%d", "+".join(mods + [k]), times)
    label = key_label(key)
    return f"Pressed {label}" + (f" {times} times." if times > 1 else ".")


# ---- plans -----------------------------------------------------------------------------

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
        what = "app" if str(a.get("what") or "").lower() == "app" else "tab"
        app = " ".join(str(a.get("app") or "").split())
        if what == "tab":
            label = f"Close  ·  {app} tab" if app else "Close  ·  this tab"
        else:
            label = f"Close  ·  {app}" if app else "Close  ·  this window"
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
    {"bucket": "apps", "action": "close_thing", "title": "Close a tab or an app",
     "say": ["close this tab", "close the YouTube tab", "close Spotify", "quit Spotify",
             "close this window", "tab band karo"],
     "does": "Closes the Brave tab (Ctrl+W, with Brave still in front and still on that "
             "tab) or the app's window (a normal close, never Alt+F4), after your "
             "\"allowed, allowed\".",
     "notes": ["fixed phrase", "asks for allowed, allowed", "never closes Jarvis, File "
               "Explorer, the taskbar or a game"]},
    {"bucket": "apps", "action": "press_key", "title": "Press a key",
     "say": ["press f", "press space", "hit escape", "press k",
             "press the right arrow twice", "press f5", "f dabao"],
     "does": "Presses that key on the window in front, up to 10 times, with no question. "
             "Enter works too (it asks first in a chat, where it sends). Delete, Backspace, "
             "the Windows key and keys that close, save or paste are never pressed.",
     "notes": ["fixed phrase", "Hindi works", "works from Telegram too",
               "never while a game runs"]},
]
