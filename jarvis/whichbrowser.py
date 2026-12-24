"""Which browser Jarvis drives, in one place (2026-12-22: a friend without Brave).

`setup(cfg)` runs once when Jarvis starts (app.main) and picks it:
  1. `[general] browser` in config.toml, when that program is on this PC;
  2. else an installed browser built on Chromium (Windows' default one first, then
     Chrome, Edge, Brave, Vivaldi, Opera, Chromium): Jarvis reads its tabs and address bar;
  3. else Windows' default browser, whichever it is (pages open; tabs may not be readable).
The path goes back into cfg["general"]["browser"], so every page opens in it. Until setup
runs (tests, scripts), and whenever it is Brave, every function here gives the values that
were written in the code before: "brave.exe", "Brave", texts unchanged.

Inside the code the browser keeps its old key "brave" (app_control's app, control.APPS):
`key()` turns the words for the real one into it. The rest asks here:
  exe()      its program ("chrome.exe"), for window, tab and sound look ups
  name()     its own name ("Chrome"), for Claude and for window look ups
  text(s)    a text for the user, written with "Brave": "the browser" for another one
  named(s)   a text for Claude, written with "Brave": the browser's own name
  bare(t)    a window title without what this browser adds at the end
"""
from __future__ import annotations

import logging
import ntpath
import os
import re
import sys
from dataclasses import dataclass

log = logging.getLogger("jarvis")


@dataclass(frozen=True)
class Kind:
    exe: str
    name: str                       # how the user says it
    said: str                       # regex: the words for it
    tail: str = ""                  # regex: what it adds to a window title, after " - "
    start: tuple = ()               # its names in the Start menu
    bars: tuple = ("Address and search bar",)     # its address bar's accessible names
    filler: tuple = ()              # words of its name that never name a song or a video


BRAVE = Kind("brave.exe", "Brave", r"brave(?: browser)?", "Brave", ("Brave",))
# "Microsoft\W*Edge": Windows gets a zero-width space between the two words.
KINDS = (
    Kind("chrome.exe", "Chrome", r"(?:google )?chrome(?: browser)?",
         r"Google Chrome(?: - [^-]+)?", ("Google Chrome", "Chrome"), filler=("chrome",)),
    Kind("msedge.exe", "Edge", r"(?:microsoft )?edge(?: browser)?",
         r"(?:(?:Personal|Work|Guest|InPrivate|\[InPrivate\]|Profile \d+) - )?Microsoft\W*Edge",
         ("Microsoft Edge", "Edge")),
    BRAVE,
    Kind("vivaldi.exe", "Vivaldi", r"vivaldi(?: browser)?", "Vivaldi", ("Vivaldi",),
         ("Search or enter an address", "Address and search bar")),
    Kind("opera.exe", "Opera", r"opera(?: gx)?(?: browser)?", "Opera(?: GX)?",
         ("Opera Browser", "Opera", "Opera GX Browser"),
         ("Address field", "Address and search bar")),
    Kind("chromium.exe", "Chromium", r"chromium(?: browser)?", "Chromium", ("Chromium",),
         filler=("chromium",)),
)
BY_EXE = {k.exe: k for k in KINDS}
FIREFOX = Kind("firefox.exe", "Firefox", r"(?:mozilla )?firefox(?: browser)?", "Mozilla Firefox",
               ("Firefox",), ("Search with Google or enter address", "Search or enter address"),
               ("firefox",))
# Where they install, under Program Files, Program Files (x86) and the user's AppData\Local.
PLACES = {
    "chrome.exe": r"Google\Chrome\Application\chrome.exe",
    "msedge.exe": r"Microsoft\Edge\Application\msedge.exe",
    "brave.exe": r"BraveSoftware\Brave-Browser\Application\brave.exe",
    "vivaldi.exe": r"Vivaldi\Application\vivaldi.exe",
    "opera.exe": r"Programs\Opera\opera.exe",
    "chromium.exe": r"Chromium\Application\chromium.exe",
}


@dataclass(frozen=True)
class Browser:
    path: str = ""
    kind: Kind = BRAVE
    why: str = "not looked for yet"


_now = Browser()
_sets: list = []                    # (set, what use() put in it, which words): track, programs


# ---- finding it --------------------------------------------------------------------------

class Windows:
    """What this PC says. Tests pass a fake with the same three methods."""

    def is_file(self, path: str) -> bool:
        return os.path.isfile(path)

    def default(self) -> str:
        """The open command of the program Windows opens web pages with, "" if unknown."""
        prog = self._read("HKEY_CURRENT_USER", r"Software\Microsoft\Windows\Shell\Associations"
                          r"\UrlAssociations\https\UserChoice", "ProgId")
        return self._read("HKEY_CLASSES_ROOT", prog + r"\shell\open\command") if prog else ""

    def places(self, exe: str) -> list[str]:
        """Where that browser may be: Windows' App Paths, then its usual folders."""
        key = "Software\\Microsoft\\Windows\\CurrentVersion\\App Paths\\" + exe
        out = [self._read(hive, key) for hive in ("HKEY_CURRENT_USER", "HKEY_LOCAL_MACHINE")]
        for env in ("ProgramFiles", "ProgramFiles(x86)", "LOCALAPPDATA"):
            root = os.environ.get(env)
            if root:
                out.append(ntpath.join(root, PLACES[exe]))
        return out

    @staticmethod
    def _read(hive: str, path: str, name: str = "") -> str:
        if sys.platform != "win32":
            return ""
        import winreg
        try:
            with winreg.OpenKey(getattr(winreg, hive), path) as k:
                return str(winreg.QueryValueEx(k, name)[0] or "")
        except OSError:
            return ""


def kind_of(path: str) -> Kind:
    exe = ntpath.basename((path or "").replace("/", "\\")).lower()
    if exe == "launcher.exe" and "opera" in path.lower():
        exe = "opera.exe"                   # Opera's starter; its windows are opera.exe's
    if exe in BY_EXE:
        return BY_EXE[exe]
    if exe == FIREFOX.exe:
        return FIREFOX
    stem = exe.removesuffix(".exe")
    return Kind(exe, stem.title(), re.escape(stem) + "(?: browser)?", re.escape(stem.title()),
                (stem.title(),))


def _program(command: str) -> str:
    """The .exe in a path or an open command ('"C:\\...\\chrome.exe" --single-argument %1')."""
    c = os.path.expandvars((command or "").strip())
    m = re.match(r'"([^"]+)"', c) or re.match(r"(.+?\.exe)(?=\s|$)", c, re.I)
    return m.group(1) if m else ""


def find(configured: str | None = None, pc=None) -> Browser:
    """The browser to drive (see the top). Nothing found: `configured` as it was, so pages
    still go to Windows (browser.open_page), and it is treated as Brave, as before."""
    pc = pc or Windows()
    configured = str(configured or "").strip()
    if configured and pc.is_file(configured):
        return Browser(configured, kind_of(configured), "named in config.toml")
    default = _program(pc.default())
    if default and not pc.is_file(default):
        default = ""
    if default and kind_of(default).exe in BY_EXE:
        return Browser(default, kind_of(default), "Windows' default browser")
    for exe in BY_EXE:
        for place in pc.places(exe):
            path = _program(place)
            if path and pc.is_file(path):
                return Browser(path, kind_of(path), "installed on this PC")
    if default:
        return Browser(default, kind_of(default), "Windows' default browser, not Chromium")
    return Browser(configured, BRAVE, "no browser found")


def setup(cfg: dict, pc=None) -> Browser:
    """Once at start: find it, and put its path (and its name, for the hearing) in cfg."""
    general = cfg.setdefault("general", {})
    try:
        found = find(general.get("browser"), pc)
    except Exception:
        log.exception("couldn't look for a browser")
        return _now
    use(found)
    if found.path and found.path != general.get("browser"):
        general["browser"] = found.path
    if not is_brave():
        terms = (cfg.get("stt") or {}).get("cloud_app_terms")
        if isinstance(terms, list):
            cfg["stt"]["cloud_app_terms"] = [name() if t == "Brave" else t for t in terms]
    log.info("browser: %s (%s)", found.kind.exe, found.why)
    return found


def use(found: Browser | None = None) -> None:
    """Drive this browser from now on (None: back to how it is before setup)."""
    global _now
    for words, added, _what in _sets:
        words -= added
        added.clear()
    _now = found or Browser()
    for entry in _sets:
        _add(*entry)


# ---- asking about it ---------------------------------------------------------------------

def current() -> Browser:
    return _now


def is_brave() -> bool:
    return _now.kind.exe == BRAVE.exe


def path() -> str:
    """Where it is; "" when it was not looked for or not found."""
    return _now.path


def exe() -> str:
    return _now.kind.exe


def name() -> str:
    return _now.kind.name


def bars() -> tuple:
    return _now.kind.bars


def media_id() -> str:
    """What Windows' media list calls it, somewhere in its id ("Chrome", "Vivaldi.X7...")."""
    return exe().removesuffix(".exe")


def start_names() -> tuple:
    return _now.kind.start


def is_it(words: str | None) -> bool:
    """Do these words name the browser Jarvis drives, when that isn't Brave? ("Chrome",
    "my browser".) Always False with Brave: the code knows its words itself."""
    if is_brave():
        return False
    w = " ".join(str(words or "").lower().split())
    return bool(re.fullmatch(rf"(?:the |my )?(?:web )?(?:browser|brave|{_now.kind.said})"
                             r"(?: window)?", w)) or w == _now.kind.exe.removesuffix(".exe")


def key(app):
    """The app's key inside the code: "brave" for the browser Jarvis drives, else as it is."""
    return "brave" if is_it(app) else app


def spoken(t: str) -> str:
    """Lower-case words of a fixed phrase, with the browser's own name where a phrase may
    say "brave" ("close this tab in chrome", "close all chrome tabs"). As it is with Brave."""
    if is_brave():
        return t
    t = re.sub(rf"\b(in|on|of) (?:the )?{_now.kind.said}$", r"\1 brave", t)
    return re.sub(rf"\b(all(?: of)?(?: the| my)?(?: open)?) {_now.kind.said} tabs?$",
                  r"\1 brave tabs", t)


def _add(words: set, added: set, what) -> None:
    new = set(what(_now.kind)) - words
    words |= new
    added |= new


def track(words: set) -> set:
    """A set of words that hold no name of a song or a video: it gets this browser's name
    too (never "edge", "opera" or "vivaldi": those are names of music as well)."""
    return _keep(words, lambda k: k.filler)


def programs(exes: set) -> set:
    """A set of browsers' programs: the one Jarvis drives is always in it."""
    return _keep(exes, lambda k: (k.exe,))


def _keep(words: set, what) -> set:
    entry = (words, set(), what)
    _sets.append(entry)
    _add(*entry)
    return words


def grounds(app: str) -> set:
    """The extra words that name `app` outright: the browser's own, for "brave"."""
    return {name().lower()} if app == "brave" and not is_brave() else set()


# ---- texts and titles --------------------------------------------------------------------

_NOT_SEARCH = r"(?! Search\b)"
_AFTER = re.compile(r"\b((?:the|this|that|these|a|an|my|your|every|any|open|new|which)(?: open)?) Brave\b"
                    + _NOT_SEARCH, re.I)
_BEFORE = re.compile(r"\bBrave(?= (?:tabs?|windows?|pages?|browser)\b)")
_START = r"(?:(?<=^)|(?<=[.!?:] )|(?<=\n))"


def text(s: str) -> str:
    """A text for the user, written with "Brave": the same with Brave, "the browser" with
    another one ("Brave isn't open." -> "The browser isn't open.")."""
    if is_brave() or "Brave" not in s:
        return s
    s = s.replace("Brave browser", "browser")
    s = _AFTER.sub(r"\1 browser", s)
    s = re.sub(_START + r"Brave(?= (?:tabs?|windows?|pages?)\b)", "Browser", s)
    s = _BEFORE.sub("browser", s)
    s = re.sub(_START + r"Brave\b" + _NOT_SEARCH, "The browser", s)
    return re.sub(r"\bBrave\b" + _NOT_SEARCH, "the browser", s)


def named(s: str) -> str:
    """A text for Claude, written with "Brave": the browser's own name. The key "brave"
    (app_control's app) stays."""
    if is_brave():
        return s
    return re.sub(r"\bBrave\b" + _NOT_SEARCH, name(), s)


def bare(title: str | None) -> str:
    """A window's title without what the browser Jarvis drives adds at its end ("- Google
    Chrome", " and 3 more pages - Personal - Microsoft Edge"). As it is with Brave, whose
    own ending the callers take off."""
    t = title or ""
    if is_brave() or not _now.kind.tail:
        return t
    return re.sub(rf"(?: and \d+ more pages?)?\s+[-\u2013\u2014]\s+(?:{_now.kind.tail})"
                  r"(?: \((?:Incognito|InPrivate|Private|Guest)\))?\s*$", "", t)
