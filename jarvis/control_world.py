"""WORLD, part B of control mode as one conversation (design note): what is open, with
ids that stay the same, and acting on it by id: apps, windows, Brave's tabs, files, media,
volume, search, timers, notes. The contract is jarvis/control_parts.py.

Two halves:
- `World` (no Windows in it): ids, order numbers, what this session opened and closed, where
  he was before, the close rules, the tools, and a second look after every action. A failed
  action is never reported as done: every tool reads again and says what is true then.
- `control_pc.PC`: the real calls, all through the code Jarvis already has (livestate, wincontrol,
  browser, tools.Tools, media, files, timers, control). Tests give World a fake one
  (tests/fake_world.py), so the rules under test are these very lines.

Ids: a window is its handle + process, a tab its UI Automation runtime id; `w3` / `t12` are
given once and never to another thing. When Brave gives no runtime ids, tabs are followed by
title and place, and one that can't be followed for sure gets a new id (never a wrong one).

Speed: `begin()` starts a read and returns at once (call it when he starts to speak);
`snapshot()` waits at most BUDGET_S. Windows and tabs are read fresh; what plays, the volume
and the screens come from a slower reader's last answer. Nothing here runs on the
microphone's thread.

Closing (rule 6, and his wish of 2026-12-22): what this session opened, still the same thing,
closes without a question; something of his closes when his words name it clearly (`_clear`);
anything else, three or more of his windows, and a browser with several tabs ask once
("allowed, allowed", Done.need "ok"). Closing is always the normal close, so an app with
unsaved work asks him itself and nothing is lost. wincontrol's refusals hold always.
"""
from __future__ import annotations

import difflib
import logging
import re
import threading
import traceback
from collections import Counter
from dataclasses import dataclass, field, replace
from datetime import timedelta
from functools import lru_cache
from pathlib import PureWindowsPath
from urllib.parse import unquote

from . import control_doubt, control_loss, control_meant, control_number, control_tier, control_timer, control_words, sites, whichbrowser
from .control_parts import Done, Said, Step

log = logging.getLogger("jarvis.control_world")

BUDGET_S = 0.08            # the longest snapshot() waits for a read under way
FRESH_S = 0.3              # a read this young is not repeated
READ_WAIT_S = 1.5          # a tool may wait this long for a real look
SLOW_EVERY_S = 1.0         # what plays, volume, screens: read again after this
OPEN_WAIT_S = 6.0          # an app gets this long to show its window
NEW_TAB_S = 1.5            # a new tab in front with another title than the name: so long for the title to fit
UNPROVEN_S = 2.4           # a page or folder with no sign of it: handed back, and waited for on if asked again
LOOK_EVERY_S = 0.5         # while waiting: a full look this often; between, only the window in front
LATE_S = 30.0              # ... so long the same open in the same order waits on and starts nothing
LOG_OVER_S = 2.0           # a wait longer than this says in the log which sign was missing
CLOSE_WAIT_S = 2.5
CHANGED_WAIT_S = 1.0       # after a change of ours, snapshot() waits this long for a new look
# What the PC does that changes neither the volume nor what plays.
SILENT = frozenset("bring show_tab place put_back timer timer_drop timer_put_back remind_on".split())
RECENT_S = 2.0             # ... and what plays is read more often for this long
SETTLE_S = 1.2             # a switch, a move, a pause: this long to show
STEP_S = 0.12
LAST_S = 0.6               # after "terminate": only looks, so what it says of the last step is true
TITLE_MAX = 60
UNREAD = "I can't read whether something in it would be lost"
ASK_WINDOWS = 3            # this many of his windows at once: one question first
MAX_IDS = 40
STOPPED = "Stopped."

EXPLORER = "explorer.exe"
_KNOWN = frozenset("chrome.exe msedge.exe firefox.exe opera.exe vivaldi.exe".split())


def browser() -> str:
    """The program of the browser Jarvis drives: Brave by default, else the one that is on this PC
    (jarvis.whichbrowser). Where a comment here says Brave, it means this one."""
    return whichbrowser.exe()


def browsers() -> frozenset:
    """The other ones: their tabs aren't read here, so a title is only one of an unknown number of pages."""
    exe = browser()
    return _KNOWN if exe == whichbrowser.BRAVE.exe else (_KNOWN | {whichbrowser.BRAVE.exe}) - {exe}


def called() -> str:
    """Its name, for the lines."""
    return whichbrowser.name()


class Problem(Exception):
    """An action that couldn't be done; the message is a plain sentence."""


class Halted(Problem):
    """He said "terminate": nothing more is done."""

    def __init__(self):
        super().__init__(STOPPED)


class Choice(Exception):
    """The PC's code has to ask which one ("Which one: Netflix, or YouTube?")."""


class NeedOk(Exception):
    """The PC's code wants "allowed, allowed": (question, go, what kind of step it is)."""

    def __init__(self, question: str, go, step: Step | None = None):
        super().__init__(question)
        self.go, self.step = go, step


# ---- what is open ------------------------------------------------------------------------

@dataclass
class Win:
    hwnd: int
    pid: int
    exe: str
    app: str
    title: str = ""
    screen: int | None = None
    minimized: bool = False
    front: bool = False
    side: str = ""             # "left" / "right" half, "full", "" = anything else
    id: str = ""
    nth: int = 1               # 1st, 2nd... window of its app, as first seen
    of: int = 1


@dataclass
class Tab:
    hwnd: int                  # its Brave window
    title: str
    site: str = ""             # a jarvis.sites key ("" = a site it doesn't know)
    site_name: str = ""
    playing: bool = False
    showing: bool = False
    place: int = 1             # 1 = leftmost, in its window
    rid: tuple | None = None
    name: str = ""             # the raw name in the tab strip
    id: str = ""
    window: str = ""
    private: bool = False      # in a private window
    old: bool = False          # from an earlier read: looked at again before anything is done that can't be taken back
    nth: int = 1               # 1st, 2nd... tab of its site, left to right over all windows
    of: int = 1


@dataclass
class Raw:
    """One read of the PC (PC.read)."""
    windows: list[Win] = field(default_factory=list)      # front first
    tabs: list[Tab] = field(default_factory=list)
    tabs_ok: bool = True       # False: Brave's tabs weren't readable this time
    age: float | None = None   # ... then, when set: tabs are those of a read begun this long ago


@dataclass
class Slow:
    """What takes longer to read (PC.slow)."""
    screens: list[dict] = field(default_factory=list)     # {"number", "name"}
    playing: list[str] = field(default_factory=list)      # "Spotify (Arijit Singh - ...)"
    paused: list[str] = field(default_factory=list)
    volume: int | None = None
    muted: bool = False


@dataclass
class Gone:
    id: str
    what: Win | Tab
    at: float
    by: str                    # "jarvis" or "him"
    url: str = ""
    ours: bool = False         # this session had opened it


def _where(e: BaseException) -> str:
    """An error for the log: what it is and where, never its words (a title may be in them)."""
    return f"{type(e).__name__}\n" + "".join(traceback.format_tb(e.__traceback__)).rstrip()


def alone(closed: list[Gone]) -> list[Gone]:
    """Without the tabs that went together with their whole window."""
    return [g for g in closed if not (isinstance(g.what, Tab) and any(
        x.id == g.what.window and x.at == g.at for x in closed))]


def short(text: str, limit: int = TITLE_MAX) -> str:
    t = " ".join((text or "").replace('"', "'").split())
    if len(t) <= limit:
        return t
    return t[:limit].rsplit(" ", 1)[0].rstrip(" -|:,") or t[:limit]


def _own_title(w: Win) -> str:
    """The window's title without the app's name: "Budget.docx - Word" -> "Budget.docx"."""
    t = (w.title or "").strip()
    if w.exe == EXPLORER:
        t = re.sub(r"\s+-\s+File Explorer$", "", t)
    elif w.exe == browser():
        t = re.sub(r"\s+-\s+Brave$", "", whichbrowser.bare(t))
    else:
        t = re.sub(rf"\s+[-\u2013\u2014|]\s+(?:Microsoft )?{re.escape(w.app)}$", "", t, flags=re.I)
    return "" if t.lower() == w.app.lower() else t


TIDY_S = 2.0           # after an order, before the tabs nobody needs go

# A tab with nothing of his in it yet.
_BLANK = re.compile(r"^\W*(?:new (?:private )?(?:tab|window)|start ?page|about:blank|brave|)\W*$", re.I)


def _filled(s, empty: set) -> set:
    """Of the tabs that were empty, the ones that show a page now."""
    return {t.id for t in s.tabs if t.id in empty and not _BLANK.match(t.title or "")}


def _file_kind(file: str) -> str:
    from . import control_fetch
    return re.sub(r" \(\.\w+\)$", "", control_fetch.wrong_type(file)) or "a program"


def _program(item: dict) -> tuple[str, str] | None:
    """(file, host) when this address is the file of a program, an archive or macros, so that opening it downloads one. Pages about a file (a wiki,
    code on GitHub) and what is searched for are none."""
    from . import control_fetch, labels
    from .agent import page_host
    kind, name = str(item.get("kind") or "app"), str(item.get("name") or "").strip().strip("<>\"' ")
    if kind in ("file", "folder") or kind != "address" and "/" not in name or re.match(r"[a-z]:[\\/]", name, re.I):
        return None
    url = name if "://" in name else f"https://{name}"
    path = url.split("#")[0]
    if re.search(r"/(?:wiki|blob)/", path.split("?")[0], re.I):
        return None
    path = re.sub(r"(?<=[?&])(?:q|query|search\w*|k|s|p|text|title|term)=[^&]*", "", path, flags=re.I)
    ends = sorted(control_fetch._ends(path) & (
        control_fetch.PROGRAMS | control_fetch.ARCHIVES | control_fetch.MACROS) - control_fetch._PAGES)
    if not ends:
        return None
    files = [x for x in re.split(r"[/?&=;]+", unquote(path)) if x.lower().rstrip(" .").endswith(f".{ends[0]}")]
    return short(files[-1] if files else f"a file (.{ends[0]})", 60), labels.plain_host(page_host(url))


# ---- a title as it may be read ---------------------------------------------------------------
# A title is words from outside: "482913 is your code - Gmail", a chat's last message. Claude,
# the box, a result and the log get shown(), without codes and passwords. What he said is matched
# with the real title, here on the PC (_names, _fits, _clear, Step.targets).

# Sites whose tab names are words of a mail or a chat; on the others only a page about messages.
_INBOX = frozenset("whatsapp gmail outlook telegram discord slack teams instagram_dm".split())
_SOCIAL = frozenset(("", "instagram", "linkedin", "x", "reddit"))
_MESSAGES = re.compile(r"\b(?:messages?|messaging|messenger|sms|chats?|direct|dms?|notifications?)\b", re.I)
_HIDDEN = "(title hidden)"


@lru_cache(maxsize=2000)
def _seen(exe: str, site: str | None, title: str, raw: str = "") -> tuple[str, tuple, bool]:
    """(the title without its secrets, what was taken out: (secret, what stands there now)...,
    is it a private browser window?). site: a tab's; None for a window. raw: the window's whole
    title, when `title` is only a part of it."""
    try:
        from . import control_see
        whole = raw or title
        kinds = control_see.window_kinds(exe, whole)
        if "private window" in kinds:
            return "", (), True
        if site is None:
            inbox = "mail" in kinds or "chat" in kinds or bool(control_see._NOTICE.search(f"{exe} {whole}"))
        else:
            inbox = site in _INBOX
        if not inbox and (site or "") in _SOCIAL and (site is not None or exe in browsers()):
            from . import agent
            inbox = agent.classify(exe, whole)[0] in ("look", "chat") or bool(_MESSAGES.search(whole))
        hide = control_see.Hide(bool(kinds) or inbox, inbox)
        safe = hide(title).replace(", look on the screen]", "]")
        # A number hidden for the words around it is known only in there: older lines cut titles.
        gone = {n: "[number hidden]" for n in re.findall(r"\d[\d -]{2,}\d", title) if n not in safe}
        return safe, tuple({**gone, **hide.found}.items()), False
    except Exception as e:                       # rather no title than one with a code in it
        log.info("control world: a title could not be looked through (%s)", type(e).__name__)
        return _HIDDEN, (), False


def is_private(x: Win | Tab) -> bool:
    """A private browser window, or a tab in one."""
    return getattr(x, "private", False) or _of(x)[2]


def _of(x: Win | Tab) -> tuple[str, tuple, bool]:
    if isinstance(x, Tab):
        return _seen(browser(), x.site or "", x.title or "")
    return _seen(x.exe, None, _own_title(x), x.title or "")


def shown(x: Win | Tab) -> str:
    """Its own title (a window's without the app's name), as it may leave the PC; "" for a
    private window. Not for matching his words: the real title is for that."""
    return "" if is_private(x) else _of(x)[0]


@lru_cache(maxsize=500)
def hidden(text: str) -> str:
    """What plays, or a file's name, without codes and passwords."""
    try:
        from . import control_see
        return control_see.mask(text)
    except Exception as e:
        log.info("control world: a name could not be looked through (%s)", type(e).__name__)
        return _HIDDEN


def app_name(w: Win) -> str:
    """The app's name. A Store app is called by its window's title (livestate._app_name)."""
    if is_private(w):
        return f"a private window of {w.app}"
    return short(_seen(w.exe, None, w.title or "")[0], 30) or "App" \
        if w.exe == "applicationframehost.exe" and w.app and w.title.startswith(w.app) else w.app


def label(x: Win | Tab, limit: int = 44) -> str:
    """How a line names it: 'YouTube tab "Lo-fi beats"', 'Word "Budget.docx"'."""
    t = shown(x)
    if isinstance(x, Tab):
        if is_private(x):
            return f"a tab in a private window of {called()}"
        site = f"{x.site_name} tab" if x.site_name else "tab"
        return f'{site} "{short(t, limit)}"' if t else site
    if is_private(x):
        return app_name(x)
    if x.exe == EXPLORER:
        return f'folder "{short(t, limit)}"' if t else "File Explorer"
    if x.exe == browser():
        return f"{called()} window"
    return f'{app_name(x)} "{short(t, limit)}"' if t else app_name(x)


@dataclass
class State:
    """control_parts.State, with the lists the tools and the tests look at."""
    version: int = 0           # another one when a window or tab changed
    windows: list[Win] = field(default_factory=list)
    tabs: list[Tab] = field(default_factory=list)
    tabs_ok: bool = True
    tabs_age: float = 0.0      # seconds, of a list that a later read than the last whole one brought
    slow: Slow = field(default_factory=Slow)
    timers: list[str] = field(default_factory=list)
    front: str = ""
    showing: str = ""
    opened: list[str] = field(default_factory=list)
    closed: list[Gone] = field(default_factory=list)      # newest last
    before: list[str] = field(default_factory=list)       # where he was, newest first
    used: list[str] = field(default_factory=list)         # ... all of them, the one he is in first
    marks: dict[str, str] = field(default_factory=dict)   # his name for it -> id
    files: list[tuple] = field(default_factory=list)      # (id, name) it fetched or renamed
    at: float = 0.0
    age: float = 0.0           # seconds, when an older read had to do
    stale: bool = False        # ... one from before something Jarvis did

    def get(self, id_: str) -> Win | Tab | None:
        return next((x for x in [*self.windows, *self.tabs] if x.id == id_), None)

    def looking_at(self) -> str:
        """The tab in front, else the window in front."""
        return self.showing or self.front

    # ---- the text Claude reads

    def _tab_line(self, t: Tab, title: int) -> str:
        site = f"{t.site_name} {t.nth} of {t.of}" if t.site_name and t.of > 1 else \
            (t.site_name or "other site")
        last = t.of > 1 and t.site_name and next(
            (i for i in self.used if (x := self.get(i)) is not None and getattr(x, "site_name", "") == t.site_name), "")
        flags = [f for f in ("showing" if t.showing else "", "the one he used last" if last == t.id else "",
                             "empty" if _BLANK.match(t.title or "") else "", "plays sound" if t.playing else "",
                             "you opened it" if t.id in self.opened else "") if f]
        if is_private(t):
            return f"{t.id} {label(t)}"
        return f'{t.id} [{t.place}] {site}: "{short(shown(t), title)}"' + \
            (f" ({', '.join(flags)})" if flags else "")

    def _win_line(self, w: Win, title: int) -> str:
        n = sum(1 for t in self.tabs if t.window == w.id)
        t = "" if w.exe == browser() else shown(w)
        flags = [f for f in ("IN FRONT" if w.front else "",
                             f"screen {w.screen}" if w.screen and len(self.slow.screens) > 1 else "",
                             "minimised" if w.minimized else
                             {"left": "left half", "right": "right half"}.get(w.side, ""),
                             f"{n} tabs" if n else "",
                             "you opened it" if w.id in self.opened else "") if f]
        app = f"{app_name(w)} {w.nth} of {w.of}" if w.of > 1 and not is_private(w) else app_name(w)
        return f"{w.id} {app}" + (f': "{short(t, title)}"' if t else "") + \
            (f" ({', '.join(flags)})" if flags else "")

    def _tabs(self, title: int, keep: set | None) -> list[str]:
        out = []
        for w in [w for w in self.windows if any(t.window == w.id for t in self.tabs) and
                  not is_private(w)]:
            mine = [t for t in self.tabs if t.window == w.id]
            shown = [t for t in mine if keep is None or t.id in keep]
            out.append(f"{called()} tabs in {w.id}, left to right [place]:")
            out += [self._tab_line(t, title) for t in shown]
            if len(shown) < len(mine):
                left: dict[str, int] = {}
                for t in mine:
                    if t not in shown:
                        left[t.site_name or "other site"] = left.get(t.site_name or "other site", 0) + 1
                out.append(f"+{len(mine) - len(shown)} more tabs not shown here (" +
                           ", ".join(f"{k} {v}" for k, v in left.items()) +
                           "): list_open shows them")
        return out

    def _render(self, title: int, keep: set | None, wins: int) -> str:
        lines = []
        if self.age > 2:
            lines.append(f"(as it was {self.age:.0f} seconds ago)")
        if self.stale:
            lines.append("(as it was before the last step: look_again to see what it changed)")
        s = self.slow
        if len(s.screens) > 1:
            lines.append("Screens: " + "; ".join(f"{m['number']} = {m.get('name') or 'screen'}"
                                                 for m in s.screens))
        if self.windows:
            lines.append("Windows, front first:")
            lines += [self._win_line(w, title) for w in self.windows[:wins]]
            if len(self.windows) > wins:
                lines.append(f"+{len(self.windows) - wins} more windows: list_open shows them")
        else:
            lines.append("No windows are open.")
        lines += self._tabs(title, keep)
        if not self.tabs_ok:
            ago = f": about {self.tabs_age:.0f} s ago" if self.tabs_age >= 1 else ""
            lines.append(f"{called()}'s tabs could not be read just now" +
                         (f" (these are from before{ago})." if self.tabs else "."))
        elif any(w.exe == browser() for w in self.windows) and not self.tabs:
            lines.append(f"{called()} is open, but no tabs were read.")
        from . import control_ask
        ai = control_ask.line_for(self)
        if ai:
            lines.append(ai)
        there = [x for x in (self.get(i) for i in self.before) if x is not None]
        if there:
            lines.append("Before this he was in: " + ", then ".join(
                f"{x.id} {label(x, 30)}" for x in there[:3]))
        ours = [x for x in (self.get(i) for i in self.opened) if x is not None]
        if ours:
            lines.append("You opened in this session, oldest first: " +
                         ", ".join(f"{x.id} {label(x, 24)}" for x in ours[-8:]))
        shut = alone(self.closed)
        if shut:
            lines.append("Closed lately, newest first (reopen takes the id): " + ", ".join(
                f"{g.id} {label(g.what, 30)}{' by him' if g.by == 'him' else ''}"
                for g in reversed(shut[-5:])))
        if self.marks:
            lines.append("He asked to remember: " + ", ".join(
                f'"{k}" = {v}' for k, v in self.marks.items()))
        if self.files:
            lines.append("Files you fetched or renamed, oldest first (open takes the id): " + ", ".join(
                f'{i} "{short(hidden(n), 40)}"' for i, n in self.files[-4:]))
        lines.append("Playing: " + ("; ".join(short(hidden(p), 70) for p in s.playing) or "nothing") +
                     ("; paused: " + "; ".join(short(hidden(p), 70) for p in s.paused) if s.paused else ""))
        if s.volume is not None:
            lines.append(f"Volume: {s.volume}" + (" (muted)" if s.muted else ""))
        if self.timers:
            lines.append("Timers: " + "; ".join(self.timers))
        return "\n".join(lines)

    def text(self, max_chars: int = 2500) -> str:
        """Everything when it fits; else shorter titles, then fewer tabs (the one showing, the
        ones with sound, the ones just used and each site's first stay longest). It always
        says what it left out."""
        for title in (TITLE_MAX, 40, 26):
            out = self._render(title, None, 99)
            if len(out) <= max_chars:
                return out
        dear = {self.showing, *self.before, *self.opened, *self.marks.values()}

        def rank(t: Tab) -> int:
            return 0 if t.id in dear or t.showing else 1 if t.playing else \
                2 if t.site_name and t.nth == 1 else 3
        order = [t.id for t in sorted(self.tabs, key=rank)]
        lo, hi = 0, len(order)
        for wins in (99, 12, 6):
            if len(self._render(26, set(), wins)) <= max_chars:
                break
        while lo < hi:                               # the most tabs that still fit
            mid = (lo + hi + 1) // 2
            if len(self._render(26, set(order[:mid]), wins)) <= max_chars:
                lo = mid
            else:
                hi = mid - 1
        return self._render(26, set(order[:lo]), wins)[:max_chars]


# ---- ids -----------------------------------------------------------------------------------

class _Ids:
    """Gives each window and tab its id, once."""

    def __init__(self):
        self._by_key: dict[tuple, str] = {}
        self._next = {"w": 0, "t": 0}
        self._loose: dict[int, list[tuple[str, str, str]]] = {}   # hwnd: [(id, title, site)]

    def seed(self, key: tuple, id_: str) -> None:
        """An id decided elsewhere (the tests' scenes)."""
        self._by_key[key] = id_
        self._bump(id_)

    def _bump(self, id_: str) -> None:
        m = re.fullmatch(r"([a-z])(\d+)", id_)
        if m and m[1] in self._next:
            self._next[m[1]] = max(self._next[m[1]], int(m[2]))

    def new(self, kind: str) -> str:
        used = set(self._by_key.values())
        while True:
            self._next[kind] += 1
            if f"{kind}{self._next[kind]}" not in used:
                return f"{kind}{self._next[kind]}"

    def window(self, w: Win) -> str:
        key = ("w", w.hwnd, w.pid)
        if key not in self._by_key:
            self._by_key[key] = self.new("w")
        return self._by_key[key]

    def tabs(self, tabs: list[Tab]) -> None:
        loose: dict[int, list[Tab]] = {}
        for t in tabs:
            if t.rid is None:
                loose.setdefault(t.hwnd, []).append(t)
                continue
            key = ("t", t.hwnd, tuple(t.rid))
            if key not in self._by_key:
                self._by_key[key] = self.new("t")
            t.id = self._by_key[key]
        for hwnd, mine in loose.items():
            self._follow(hwnd, mine)

    def _follow(self, hwnd: int, mine: list[Tab]) -> None:
        """Tabs with no runtime id: the same title in the same order is the same tab; one
        whose title changed in between keeps its id only on the same site."""
        old = self._loose.get(hwnd, [])
        a = [o[1] for o in old]
        b = [t.title for t in mine]
        for op, i1, i2, j1, j2 in difflib.SequenceMatcher(None, a, b, autojunk=False).get_opcodes():
            if op == "equal" or (op == "replace" and i2 - i1 == j2 - j1 and all(
                    old[i1 + k][2] and old[i1 + k][2] == mine[j1 + k].site
                    for k in range(i2 - i1))):
                for k in range(i2 - i1):
                    mine[j1 + k].id = old[i1 + k][0]
        for t in mine:
            t.id = t.id or self.new("t")
        self._loose[hwnd] = [(t.id, t.title, t.site) for t in mine]


# ---- his words -----------------------------------------------------------------------------

def _plain(text: str) -> str:
    return " ".join(re.findall(r"[^\W_]+", control_words.roman(text).lower().replace("'", "")))


_THIS = re.compile(r"\b(?:this|current|yeh|ye|isko|ise|isse|yahi|here)\b")
_IT = re.compile(r"\b(?:it|that|that one|usko|use|wo|woh)\b")
# Which one of a row: 1 = first or leftmost, -1 = last or rightmost.
_NTH = {**{w: n for n, words in enumerate(("first left leftmost pehla pehle pehli pahla pahle", "second doosra "
        "doosre doosri dusra dusre dusri", "third teesra teesre teesri tisra", "fourth chautha chauthi",
        "fifth paanchva", "sixth", "seventh", "eighth", "ninth", "tenth"), 1) for w in words.split()},
        **{w: -1 for w in "last right rightmost aakhri akhri aakhiri".split()}}
_HOW_MANY_N = {"both": 2, "dono": 2, "donon": 2, "donno": 2, "two": 2, "2": 2, "three": 3, "3": 3, "teen": 3, "teeno": 3, "teenon": 3,
               "tino": 3, "four": 4, "4": 4, "char": 4, "chaar": 4, "chaaro": 4, "charo": 4, "chaaron": 4, "charon": 4, "five": 5,
               "5": 5, "paanch": 5, "paancho": 5, "panch": 5, "pancho": 5, "six": 6, "6": 6, "seven": 7, "7": 7, "eight": 8, "8": 8}
_HOW_MANY = re.compile(r"\b(both|dono[n]?|donno|teeno[n]?|tino|chaa?ro[n]?|paa?ncho|pancho)\b|"
                       r"\b(?:all|the|those|these|them|in|un|sab|saare|sare) (two|three|four|five|six|seven|eight|"
                       r"[2-8]|teen|chaa?r|paa?nch)\b")
_SPARES_THEM = re.compile(r"\b(?:nahi|nahin|mat|not|dont(?! (?:need|want))|never|keep|leave|rakh\w*|reh?ne|rehn[ae]|stay)\b")
_NUM = r"both|two|three|four|five|six|seven|eight|[2-8]|do|dono[n]?|teen|teeno[n]?|tino|chaa?r|chaa?ro[n]?|paa?nch|paa?ncho"
_REST = r"(?:other|others|rest|remaining|baa?ki|d[ou]o?sr[aei])"
_OTHER_N = re.compile(rf"\b{_REST}(?: (?:of|ke|ki|ka|wale|wali|the))* ({_NUM})\b|\b({_NUM}) (?:of the )?{_REST}\b")
_COUNT = {"two": 2, "2": 2, "do": 2, "three": 3, "3": 3, "teen": 3, "four": 4, "4": 4, "five": 5, "5": 5}
_NOT = re.compile(r"\b(?:not|except|but|nahi|nahin)\b\s+([^,.;!?]*)")
_KEEP = re.compile(r"\b(?:except|but)\b\s+([^,.;!?]*)")
_OTHER = re.compile(r"\b(?:other|others|another|rest|baaki|baki|d[ou]o?sr[aei])\b")
# "The other one", "doosri wali": one thing, not "the others" or "the other two".
_ONE_OTHER = re.compile(r"\b(?:the other(?! (?:two|three|four|ones|tabs|windows|apps)\b)|d[ou]o?sr[ai](?! (?:sab|dono)\b))\b")
_ALL = re.compile(r"\b(?:all|every|everything|both|all of them|them|these|those|two|sab|sabhi|"
                  r"saar[ei]|dono[n]?|inko|except|but)\b")
# An order to close all there is, and nothing besides ("close everything, allowed").
_EVERY = re.compile(r"(?:(?:hey|jarvis|please|now|allowed|can|you|just|the|my|of|open) )*(?:(?:close|shut|quit|exit) "
                    r"(?:down )?(?:everything|all)|sab(?: kuch)? band)(?: (?:of|the|my|open|tabs?|windows?|apps?|"
                    r"programs?|please|now|allowed|kar\w*|do))*")
# "All" of what he names in the same words. "Them", "those", "both", "two" say less.
_EACH = re.compile(r"\b(?:all|every|each|sab|sabhi|saare|saari|sare|sari)\b")
_SEVERAL = re.compile(r"\b(?:windows|documents|docs|files|sheets|workbooks|folders|programs|apps)\b")
# What such an order may say besides the names. Any other word may be a condition ("the ones about
# tax"), and then it is no order for all of them.
_ORDER_WORDS = frozenset("""close shut quit exit down kill band bandh kar karo kardo karna karke do de dena dijiye
hey jarvis please now abhi jaldi just can could you ok okay and aur all every each other others rest baaki baki
doosre doosri dusre dusri sab sabhi saare saari sare sari the my mere meri of open opened khule hue ko ke ki ka
for me yaar bhai single one ones windows window apps app programs program documents document docs files file sheets sheet
workbooks folders folder too also allowed microsoft google""".split())
# He says himself what is to happen to unsaved work: nothing to ask him about it.
_SAVING = re.compile(r"\b(?:(?:dont|do not|without|bina) )?(?:sav(?:e|ing)|discard)\b(?: (?:it|them|changes|"
                     r"everything|kiye|karke))*")
_CLOSES = re.compile(r"\b(?:close|shut|quit|exit|kill|bandh?)\b")
_TELLS_HINDI = re.compile(r"\bwal[aei]\b|\b(?:ka|ki|ke)\b.*\bbandh?\b", re.I)
_FILLS_HINDI = re.compile(r"wal[aei]|k[aei]|ko|wo|woh|vo|voh|ye|yeh|yah|is|us|jo|hai|bandh?|kar\w*|do|de|dena|na|ab|abhi|zara|please|bhai|"
                          r"doosr[aei]|dusr[aei]|pehl[aei]|aakhri|sab\w*|saare|sare|ek|dono|agl[aei]|pichl[aei]|ise|use|isko|usko|"
                          r"jarvis|hey|ok|haan|to|toh|hi|bhi", re.I)
_BACK = re.compile(r"\b(?:undo|back|wapas|vapas|(?:how|as|like) it was|pehle jaisa)\b")
_SAVES = re.compile(r"\bsav(?:e|ing)\b|\bdiscard\b", re.I)
# What he wants to keep, piece by piece of his words: "don't close Word", "keep Word open", "Word band
# mat karna", "not the budget". A piece without a verb goes with the one before it.
_SHUT = r"(?:clos(?:e|ing)|shut(?:ting)?|quit(?:ting)?|exit(?:ing)?|kill(?:ing)?|bandh?)"
_DO = r"(?:kar\w*|kijiye\w*)"
_SPARE = re.compile(
    rf"\b(?:dont|do not|never|no need to|not to) (?:you |ever |dare |please |want (?:you )?to |also |just |even )*{_SHUT}\b|"
    rf"\b(?:keep|leave)\b(?! \w+ing\b).*\b(?:open|alone|running|there|up|as it is|as is|it|this|that)\b|^keep \w|"
    rf"\b{_SHUT} (?:mat|na|nahi|nahin) {_DO}\b|\b{_SHUT} (?:mat|nahi|nahin)$|\b(?:mat|nahi|nahin) {_SHUT}\b(?! ho| hu)|"
    rf"\b{_SHUT} {_DO} (?:mat|nahi|nahin)\b(?! ho| hu)|"
    rf"\bkhul[aeiy]\w* (?:hi )?(?:rakh|r[ea]ha?n|chh?o[dr])\w*|\br[ea]ha?n[ae] d[eoi]\w*|"
    rf"\bchh?o[dr]\w* ?(?:ke|kar|do|de|dena)?\b|(?:^|\w )(?:nahi|nahin|mat)$")
_SPARE_NOT = re.compile(r"\bwhy (?:dont|do not) (?:you|we)\b|\b(?:dont|do not|never) (?:forget|fail)\b|\bbhool\w*|"
                        r"\b(?:dont|do not|never) (?:keep|leave)\b|\bchh?o[dr]\w* (?:mat|nahi|nahin)\b")
_BUT_NOT = re.compile(r"(?:^| )(?:but |and |bas )?(?:not|except|excluding|besides) (?!clos|shut|quit|"
                      r"open|work|us(?:e|ing)\b|need|want|read|watch|respond|look|sure|me\b|now\b|yet\b|only\b|just\b|"
                      r"sav|do\b|going)(.*)$|^(.*?)(?: ke| ko)? (?:alawa|siwa\w*|sivay\w*|chh?o[dr] ?(?:ke|kar))\b")
_ONLY = re.compile(r"^(?:just|only|bas|sirf|but|instead)\b|\b(?:close|shut|quit|exit|kill|bandh?)\b")
_ANYTHING = re.compile(r"\b(?:anything|any|everything|all|nothing|kuch|koi|kisi|sab)\b")
_PIECES = re.compile(
    r"[,.;:!?]+(?=\s)|\b(?:and|then|aur|phir|lekin|par|magar|whereas)\b|"
    r"(?<!\bwhy)(?<!\bgoogle)(?<!\bthe)(?<!\bto)(?<!\bmy)(?<!\bclose)(?<!don't)(?<!\bdont)(?<!\bnot)(?<!\bnever)\s(?=(?:don't|dont|do not|never|keep|leave)\s)|"
    r"(?<!\bdo)(?<!\bthe)\s(?=(?:not|except|excluding|besides|but)\s)|(?<=\bopen)\s(?=(?:close|shut|quit|exit|kill)\s)")
_KEEP_WORDS = re.compile(rf"\b(?:keep|leave|dont|do|not|never|open|mat|nahi|nahin|r[ea]ha?ne|karna|karo|kar|{_SHUT})\b")


def _spared(words: str) -> list[tuple[str, str]]:
    """His words in pieces: ("keep", what stays), ("close", what goes), ("", neither)."""
    low = f" {control_words.roman(words).lower().replace(chr(0x2019), chr(39))} "
    low = re.sub(r"\bapart from\b|\bother than\b|\bexcept(?:ing)? for\b", "except", low)
    out: list[tuple[str, str]] = []
    for raw in _PIECES.split(low):
        t = " ".join(_SAVING.sub(" ", _plain(raw)).split())
        if not t:
            continue
        m = _BUT_NOT.search(t)
        if _SPARE_NOT.search(t):
            out.append(("close", t))
        elif not re.fullmatch(r"keep|leave", t) and _SPARE.search(t) and "chahiye" not in t and not (
                m and m[2]):
            out.append(("keep", " ".join(_KEEP_WORDS.sub(" ", t).split())))
        elif m:
            head = (t[:m.start()] if m[1] is not None else t[m.end():]).strip()
            if head and m[1] is not None:
                out.append(("close" if _ONLY.search(head) else out[-1][0] if out else "", head))
            out.append(("keep", (m[1] if m[1] is not None else m[2]).strip()))
            if head and m[1] is None:            # "budget ke alawa saare Excel band karo"
                out.append(("close", head))
        elif _ONLY.search(t) or re.match(r"i mean(?:t)?\b", t) and out and out[-1][0] == "keep" and \
                re.match(r"\W*(?:no\W+)?not\b", low) and all(what != "close" for what, _ in out):
            out.append(("close", t))             # "no not settings, I meant calculator": that one instead
        else:                                    # "don't close Word and Excel"
            out.append((out[-1][0] if out else "", t))
    return out


_SOFT_WORDS = {"the", "a", "an", "my", "and", "or", "of", "to", "in", "on", "for", "with", "tab",
               "tabs", "window", "windows", "one", "new", "app", "page", "file", "video", "how",
               "what", "this", "that", "you", "your", "all", "close", "open", "com", "www", "from",
               "untitled", "document", "home", "is", "it", "at", "by", "microsoft", "google"}
_KIND_WORDS = {"folder": "explorer", "folders": "explorer", "browser": "brave"}


def _names(x: Win | Tab) -> tuple[set[str], set[str]]:
    """(its app's / site's words, its title's words)."""
    if isinstance(x, Tab):
        kind = {_plain(x.site_name).replace(" ", ""), *_plain(x.site_name).split(), x.site}
        title = x.title
    else:
        stem = x.exe.removesuffix(".exe")
        kind = {_plain(x.app).replace(" ", ""), *_plain(x.app).split(), stem.lower()}
        if x.exe == EXPLORER:
            kind |= {"folder", "folders", "explorer"}
        if x.exe == browser():
            kind |= {"browser"}
        title = _own_title(x)
    return {k for k in kind if len(k) >= 2} - _SOFT_WORDS, \
        {w for w in _plain(title).split() if len(w) >= 3} - _SOFT_WORDS


def _kind_said(x: Win | Tab, words: str) -> bool:
    """Do his words say this thing's app or site?"""
    said, glued = set(words.split()), words.replace(" ", "")
    return any(k in said or (len(k) >= 5 and k in glued) for k in _names(x)[0])


def _left_out(x: Win | Tab, words: str) -> bool:
    """Does "not the home" speak of it? Told apart from the rest, a common word names it too."""
    apart = _SOFT_WORDS & {"home", "new", "untitled", "document", "microsoft", "google"}
    return bool(_title_said(x, words) or
                apart & set(words.split()) & set(_plain(x.title).split()))


def _title_said(x: Win | Tab, words: str) -> set[str]:
    """The words of its title that are in what he said."""
    said, glued = set(words.split()), words.replace(" ", "")
    out = {t for t in _names(x)[1] if t in said or
           (len(t) >= 5 and difflib.get_close_matches(t, said, 1, 0.84))}
    # "Lo-fi": two short words that are one name.
    whole = [re.sub(r"[\W_]", "", t.lower()) for t in str(x.title).split() if re.search(r"\w-\w", t)]
    return out | {t for t in whole if len(t) >= 4 and t in glued}


def _named(x: Win | Tab, words: str) -> bool:
    """Do his words say this thing's app, site or title?"""
    return _kind_said(x, words) or bool(_title_said(x, words))


def _places(words: str) -> list[int]:
    """The places in a row that his words name: "the first and the third" -> [1, 3], "the last
    two" -> [-1, -2]."""
    out, w = [], words.split()
    for i, t in enumerate(w):
        m = re.fullmatch(r"(\d{1,2})(?:st|nd|rd|th)", t)
        n = int(m[1]) if m else _NTH.get(t)
        if n is None:
            continue
        many = _COUNT.get(w[i + 1], 1) if i + 1 < len(w) and n in (1, -1) else 1
        out += [n + (k if n > 0 else -k) for k in range(many)]
    return out


def _fits(want: str, x: Win | Tab, kind: str = "") -> bool:
    """Is this window / tab what "open <want>" was meant to bring?"""
    from . import wincontrol
    q = _plain(want)
    if not q:
        return False
    if kind in ("file", "folder"):
        stem = _plain(PureWindowsPath(want).stem if kind == "file" else PureWindowsPath(want).name or want)
        return isinstance(x, Win) and (
            stem in _plain(x.title) or wincontrol.name_score(stem, x.title) >= wincontrol.WORD_OK)
    squash = q.replace(" ", "")
    hay = [x.site_name, x.site, x.title] if isinstance(x, Tab) else \
        [x.app, x.exe.removesuffix(".exe"), x.title]
    if any(h and (squash in _plain(h).replace(" ", "") or
                  (len(_plain(h)) >= 4 and _plain(h).replace(" ", "") in squash)) for h in hay):
        return True
    return any(wincontrol.name_score(q, h) >= wincontrol.WORD_OK for h in hay if h)


# ---- files by their name ----

_FILE_END = re.compile(r"\.(pdf|docx?|docm|rtf|odt|xlsx?|xlsm|csv|ods|pptx?|pptm|txt|md|epub|jpe?g|png|webp|"
                       r"gif|heic|mp4|mkv|avi|mov|mp3|wav|m4a|flac)\b(?!\.\w)", re.I)
# Programs whose windows are each a file of his, also when Windows hides the ending.
_FILE_APPS = frozenset("winword.exe excel.exe powerpnt.exe notepad.exe wordpad.exe acrobat.exe acrord32.exe "
                       "photos.exe vlc.exe".split())
_FILE_SITES = frozenset(("Google Docs", "Google Sheets", "Google Slides"))
_FILE_DULL = {"my", "the", "a", "an", "file", "document"}


def _file_words(name: str) -> tuple[list[str], str]:
    """("Term_paper v2.docx") -> (["term", "paper", "v2"], "docx")."""
    m = None
    for m in _FILE_END.finditer(name):
        pass
    stem = name[:m.start()] if m else name
    return _plain(stem).split(), m[1].lower() if m else ""


def _says_file(name: str, file: str) -> int:
    """Do the words he gave name this file? 0 no, 1 all of them are in its name, 2 they are
    its whole name."""
    want, end = _file_words(name)
    want = [w for w in want if w not in _FILE_DULL] or want
    have, has = _file_words(file)
    if not want or end and has and end != has:
        return 0
    if want == have or "".join(want) == "".join(have):
        return 2
    return int(any(w not in _FILE_DULL for w in want) and all(
        any(t == w or len(w) > 3 and t.startswith(w) for t in have) for w in want))


def _open_file(x: Win | Tab) -> str:
    """The name of the file this window or tab shows, or ""."""
    if isinstance(x, Tab):
        file = x.site_name in _FILE_SITES or not x.site_name and _FILE_END.search(x.title)
        return re.sub(r" - Google (?:Docs|Sheets|Slides)$", "", x.title) if file else ""
    if x.exe in (browser(), EXPLORER) or x.exe not in _FILE_APPS and not _FILE_END.search(x.title):
        return ""
    return _own_title(x)




_NOT_ITSELF = frozenset(".tmp .crdownload .part .partial .ini .lnk .url".split())


_OTHER_PC = re.compile(r"\W*?(?:[\\/]{2,}|file:[\\/]*)(?!\w:)([^\\/\s]+)", re.I)     # \\server\share, file://server/share


def why_ask(path: str, by_id: bool = False) -> str:
    """What this file is, when it isn't opened before he says "allowed"; "" for the kinds that can't run anything
    (by_id: one of his own files, found by its name or its id: every such kind; else documents, videos and music).
    A program, a script, an archive, a file with macros, or one that can't be told."""
    from . import control_fetch
    from .files import SAFE_EXT
    leaf = PureWindowsPath(path).name
    ends = leaf.lower().rstrip(". ").split(".")[1:]
    end = ends[-1] if ends else ""
    if ":" in leaf or not ends or f".{end}" not in SAFE_EXT and not (by_id and end in control_fetch.SAFE) or \
            leaf != leaf.rstrip(". ") or not control_fetch.right_name(leaf):
        return control_fetch.kind_of(leaf) or control_fetch._why(end)
    return ""


# ---- the tools' specs ------------------------------------------------------------------------

def _obj(props: dict, required: list[str] | None = None) -> dict:
    return {"type": "object", "properties": props, "required": required or [],
            "additionalProperties": False}


_S = {"type": "string"}
SPECS = [
    {"name": "open",
     "description": "Open one or several apps, sites, web addresses, folders or files in one "
                    "call. One that is already open comes to the front instead; new=true opens "
                    "another one. A file: words of its name are enough: one that is open is shown, "
                    "else the newest that fits opens and the others are named; with folder and "
                    "pick it takes the newest or biggest file in there (name may then be empty). Any kind of file: "
                    "to run or install a program that was downloaded, open that file; the PC asks him first.",
     "input_schema": _obj({"items": {"type": "array", "minItems": 1, "maxItems": 8, "items": _obj({
         "kind": {**_S, "enum": ["app", "site", "address", "folder", "file"]},
         "name": {**_S, "description": "its name, address, path or f id"},
         "folder": {**_S, "description": "files only: the folder to take it from"},
         "pick": {**_S, "enum": ["newest", "biggest"]},
         "new": {"type": "boolean"}}, ["kind", "name"])}}, ["items"])},
    {"name": "switch",
     "description": "Bring a window or a Brave tab to the front, by id.",
     "input_schema": _obj({"id": _S}, ["id"])},
    {"name": "close",
     "description": "Close windows and Brave tabs by id, one or many in one call. Closing a "
                    "Brave window's id closes every tab in it. Apps with unsaved work ask him "
                    "themselves. If it is not clear which one he means, ask him instead.",
     "input_schema": _obj({"ids": {"type": "array", "items": _S, "minItems": 1,
                                   "maxItems": MAX_IDS}}, ["ids"])},
    {"name": "reopen",
     "description": "Bring back something that was closed. id from 'Closed lately'; without an "
                    "id the last one closed.",
     "input_schema": _obj({"id": _S})},
    {"name": "arrange",
     "description": "Place windows by id: left or right half, full (maximised), minimise, "
                    "restore, or another screen. Several at once, such as one left and one "
                    "right. screen is the screen's number; other_screen takes the next one.",
     "input_schema": _obj({"items": {"type": "array", "minItems": 1, "maxItems": 8, "items": _obj({
         "id": _S, "to": {**_S, "enum": ["left", "right", "full", "minimise", "restore",
                                         "other_screen", "screen"]},
         "screen": {"type": "integer"}}, ["id", "to"])}}, ["items"])},
    {"name": "media",
     "description": "Control what is already open and plays: play (resume), pause, next, "
                    "previous; for a video also forward, back (seconds), full_screen, "
                    "exit_full_screen, captions. what = the player when more than one is "
                    "listed: spotify, youtube, netflix, prime video, vlc. id = a tab to show and "
                    "play. For a new song or video use play.",
     "input_schema": _obj({"do": {**_S, "enum": ["play", "pause", "next", "previous", "forward",
                                                 "back", "full_screen", "exit_full_screen",
                                                 "captions"]},
                           "what": _S, "id": _S, "seconds": {"type": "integer"}}, ["do"])},
    {"name": "play",
     "description": "Find and play a song, playlist, video, film or show by name.",
     "input_schema": _obj({"query": _S, "where": {**_S, "enum": ["spotify", "youtube", "netflix"]},
                           "newest": {"type": "boolean"}}, ["query", "where"])},
    {"name": "volume",
     "description": "Set the volume. level 0 to 100, or by = how much up (+) or down (-), or "
                    "mute true / false. app only when he names one app's own volume.",
     "input_schema": _obj({"level": {"type": "integer"}, "by": {"type": "integer"},
                           "mute": {"type": "boolean"}, "app": _S})},
    {"name": "search",
     "description": "Search the web, or a site by name (youtube, amazon, flipkart, gmail, maps, "
                    "...) and show the results. site 'this' = the site showing now. When he is in an AI chat, or "
                    "just had it opened, and names no other place, his search is a question for it: ai_ask. where = true only when he "
                    "himself, in whatever words, asks where the place you both see is or how to get "
                    "there: then site 'maps' and query = its name and area, nothing else.",
     "input_schema": _obj({"query": _S, "site": _S, "where": {"type": "boolean"}}, ["query"])},
    {"name": "find_files",
     "description": "Find files or folders on his drives. name = words of its name (may be "
                    "empty with a folder). pick: best match, newest or biggest. Gives f ids that "
                    "open takes. To just open one, use open. When no name fits it shows the newest files there.",
     "reads": True,
     "input_schema": _obj({"name": _S, "folder": _S,
                           "kind": {**_S, "enum": ["any", "file", "folder", "document", "video",
                                                   "audio"]},
                           "pick": {**_S, "enum": ["best", "newest", "biggest"]}})},
    {"name": "timer",
     "description": "Timers and reminders: set (minutes / seconds, name), remind (text, and minutes "
                    "or at = 24 hour HH:MM; the day is taken from his own words, so give day = "
                    "YYYY-MM-DD only when he didn't say it), cancel (name, or all=true). change: one that "
                    "is there gets another length or time, never set a second one for that: by = minutes "
                    "more or (-) less, or its new minutes, at or text; name = which one, without it the newest.",
     "input_schema": _obj({"do": {**_S, "enum": ["set", "remind", "change", "cancel"]},
                           "minutes": {"type": "number"}, "by": {"type": "number"}, "seconds": {"type": "integer"},
                           "name": _S, "text": _S, "at": _S, "day": _S, "all": {"type": "boolean"}}, ["do"])},
    {"name": "note",
     "description": "Save a note in his own words to his notes (Second Brain). When he has a note or a text open "
                    "in front, he more likely wants it written there: type_text. corrects = true: the whole new version "
                    "of the note you saved last (a word changed, something added).",
     "input_schema": _obj({"text": _S, "corrects": {"type": "boolean"}}, ["text"])},
    {"name": "mark",
     "description": "Remember a window or tab under a name he can use later ('remember this "
                    "tab'). Going back is switch with its id.",
     "input_schema": _obj({"id": _S, "name": _S}, ["id"])},
    {"name": "list_open",
     "description": "The complete list of open windows and tabs, or only those with a word in "
                    "their app, site or title. Only needed when the list you have says some "
                    "are not shown.",
     "reads": True,
     "input_schema": _obj({"word": _S})},
]


# ---- World -------------------------------------------------------------------------------------

class World:
    """The part (control_parts.Part), and snapshot() -> State. One per control mode session."""

    def __init__(self, app=None, pc=None):
        if pc is None:
            from .control_pc import PC
            pc = PC(app)
        self.pc = pc
        self._mine = threading.local()           # .cancel: what stops the step on this thread
        pc.stopped = self._stopped               # its own waits and repeats end with it too
        self._lock = threading.RLock()
        self._ids = _Ids()
        self._state = State()
        self._sig: object = None
        self._slow = Slow()
        self._slow_at = -1e9
        self._slow_busy = False
        # What a read is worth goes by when it began, not when it ended.
        self._changes = 0                        # things done so far, by any part
        self._changed_at = -1e9
        self._read_of = 0                        # _changes when the newest look began
        self._slow_n = self._slow_got = self._slow_need = 0     # reads begun, kept, needed
        self._own = (0, 0, -1e9)                 # thread, _changes, when: a step of ours ended
        self._ready = threading.Event()
        self._reading = False
        self._read_lock = threading.Lock()
        self._opened: dict[str, str] = {}        # id -> its site / app when we opened it
        self._for: dict[str, str] = {}           # id -> the order it was opened for
        self._came_at: dict[str, float] = {}     # id -> when it was first seen; Jarvis's own keys to open it don't count
        self._was_in: dict[str, dict] = {}         # id -> what was in it then (PC.inside)
        self._typed: dict[str, tuple] = {}       # id of a tab -> (its title, what was typed there, does it still stand there?)
        self._seen: set[str] = set()             # came to the front when he pointed ("show me that one")
        self._closed: list[Gone] = []
        self._closing: dict[str, str] = {}       # ids being closed by us -> the tab's address
        self._ever: dict[str, Win | Tab] = {}
        self._trail: list[str] = []              # where he was himself, newest last
        self._came_back: set[str] = set()            # ... to which he came back
        self._his_hand: set[str] = set()         # tabs that Jarvis opened, in which he may have done something
        self._shown_at: dict[str, float] = {}    # id of a tab -> when it last showed in its window
        self._found: dict[str, str] = {}         # id of a tab with the results of a search -> its title then
        self._orders: list[str] = []             # his orders in this talk, for how old a tab is
        self._tidying: threading.Timer | None = None
        self.asks = None                         # control_ask.Asks (control_talk.make_parts)
        self._acting = 0                         # steps under way: a change of front is ours, not his
        self._last: list[str] = []               # what the last action was about
        self._shut_words: tuple = ()             # his last order to close something, in both hearings
        self._dealt: list[str] = []              # ... and the ones before it, the latest at the end
        self._marks: dict[str, str] = {}
        self._files: dict[str, str] = {}         # f1 -> path
        self._note = ""                          # the last note he had saved in this talk
        self._timers_gone: list[dict] = []       # the ones that went last, whole (timers_back)
        self._timer_off_by = ("", "")            # the order that cancelled one last, and what that one was called
        self._timers: dict[str, dict] = {}       # id of a timer he set in this talk -> {"words", "day"}
        self._fetched: list[str] = []            # ids of files it downloaded or renamed
        self._tabs_at, self._acted_at = -1e9, -1e9     # when the list we hold was read; when we last did something
        self._list_titles: dict[int, str] = {}   # window -> its title when that list was read
        from .control_own import Owner
        self.owner = Owner(self, browser())      # which tab was ours, when no whole read ends in time
        self._read_logged = -1e9
        self._late: tuple | None = None          # an open handed back early: (order, launched at, [(item's key, what for)], what was there)
        self._stop_watch: threading.Event | None = None
        self.map = None                          # control_watch.Watch, while the mode is open
        self.looks = None                        # See, which reads the page for it

    def specs(self) -> list[dict]:
        return [dict(s, description=whichbrowser.named(s["description"])) for s in SPECS]

    # ---- reading

    def begin(self) -> None:
        """Start a read and return at once (when he starts to speak)."""
        if getattr(self.pc, "sync", False):
            return
        with self._lock:
            if self._reading:
                return
            self._reading = True
            self._ready = threading.Event()
        threading.Thread(target=self._bg, daemon=True, name="control-world-read").start()

    def _bg(self) -> None:
        try:
            self._read()
        except Exception:
            log.exception("control world: the read failed")
        finally:
            with self._lock:
                self._reading = False
                self._ready.set()

    def snapshot(self, budget_s: float = BUDGET_S) -> State:
        """What is open now, in at most budget_s; an older look says how old it is. After
        something was done only a look that began later counts, for at most CHANGED_WAIT_S."""
        if getattr(self.pc, "sync", False):
            return self._read()
        if self._old():
            end = self.pc.clock() + max(budget_s, CHANGED_WAIT_S)
            for _ in range(3):                   # one under way is waited for, then a new one
                if not self._old() or (left := end - self.pc.clock()) <= 0:
                    break
                self.begin()
                self._ready.wait(left)
        elif self.pc.clock() - self._state.at > FRESH_S:
            known = self.map is not None and self.map.fresh() >= 0
            self.begin()
            if not known:                        # else Windows said that nothing changed since
                self._ready.wait(budget_s)
        with self._lock:
            s = self._state
            s.stale = self._old()
            s.age = max(0.0, self.pc.clock() - s.at) if s.at else 0.0
            return s

    # ---- after something was done

    def _changed(self, windows: bool = True, sound: bool = True) -> None:
        """Something was just done: every read that began before this is old."""
        with self._lock:
            if windows:
                self._changes += 1
                self._acted_at = self.pc.clock()
            if sound:
                self._slow_need = self._slow_n + 1
                self._changed_at = self.pc.clock()

    def _old(self) -> bool:
        return self._read_of < self._changes or self._slow_got < self._slow_need

    def _act(self, name: str, *args):
        """The PC does something: what was read before it is old, also when it fails. The one
        place for it, so that nothing at all is done after "terminate"."""
        if self._stopped():
            raise Halted
        try:
            return getattr(self.pc, name)(*args)
        finally:
            self._changed(name not in ("volume", "mute"), name not in SILENT)

    def forget(self) -> None:
        """The core: a step was done, by whichever part. World's own steps have looked by
        then; for the others a new look starts now."""
        thread, n, at = self._own
        self._own = (0, 0, -1e9)
        if thread == threading.get_ident() and n == self._changes and self.pc.clock() - at < 0.1:
            return
        self._changed()
        self.begin()

    def _look(self) -> State:
        """A real look now, for a tool (it may wait)."""
        return self._read()

    def _read(self) -> State:
        with self._read_lock:
            of = self._changes
            raw = self.pc.read()
            for x in (*raw.windows, *raw.tabs):  # looked through here, not when the text is due
                _of(x)
            self._refresh_slow()
            try:
                timers = list(self.pc.timers())
            except Exception:
                timers = []
            with self._lock:
                s = self._absorb(raw, timers)
                self._read_of = of
            self._log_read(s)
            return s

    def _log_read(self, s: State) -> None:
        """How long Brave's tabs take on this PC: at the first look that knows, then at most every 10 minutes."""
        info = getattr(self.pc, "read_info", None)
        if info is None or self.pc.clock() - self._read_logged < 600:
            return
        took, late = info()
        if took is not None:
            self._read_logged = self.pc.clock()
            log.info(f"control world: tab read windows={sum(w.exe == browser() for w in s.windows)} "
                     f"tabs={len(s.tabs)} ms={took * 1000:.0f} late={int(late)}")

    def _refresh_slow(self, now: bool = False) -> None:
        since = self.pc.clock() - self._slow_at
        recent = self.pc.clock() - self._changed_at < RECENT_S and since > FRESH_S
        # In the middle of a tool only what asks for it: run() reads it once at the end.
        if getattr(self.pc, "sync", False) or now or not self._acting and (
                recent or self._slow_got < self._slow_need):
            self._read_slow()
            return
        if self._slow_busy or since < SLOW_EVERY_S:
            return
        self._slow_busy = True

        def go():
            try:
                self._read_slow()
            finally:
                self._slow_busy = False
        threading.Thread(target=go, daemon=True, name="control-world-slow").start()

    def _read_slow(self) -> None:
        """What plays, the volume, the screens; dropped when a later read or something Jarvis
        did overtook it."""
        with self._lock:
            self._slow_n += 1
            n = self._slow_n
        try:
            got = self.pc.slow()
        except Exception:
            log.info("control world: volume and media weren't read", exc_info=True)
            got = None
        with self._lock:
            if n < max(self._slow_need, self._slow_got):
                return
            if got is None:                      # not known is better than what it was before
                got = self._slow if self._slow_got >= self._slow_need else \
                    Slow(screens=self._slow.screens)
            self._slow = self._state.slow = got
            self._slow_got, self._slow_at = n, self.pc.clock()

    def _absorb(self, raw: Raw, timers: list[str]) -> State:
        old = self._state
        for w in raw.windows:
            w.id = self._ids.window(w)
        here = {w.hwnd: w.id for w in raw.windows}
        private = {w.hwnd for w in raw.windows if is_private(w)}
        titles = {w.hwnd: sites.clean(w.title) for w in raw.windows if w.exe == browser()}
        made = None if raw.age is None else self.pc.clock() - raw.age
        if raw.tabs_ok:
            tabs = raw.tabs
            self._ids.tabs(tabs)
            self._tabs_at, self._list_titles = self.pc.clock(), titles
        else:
            if made is not None and made > max(self._tabs_at, self._acted_at):
                tabs = [t for t in raw.tabs if t.hwnd in here]   # a late read, newer than what we hold and did
                self._ids.tabs(tabs)
                self._tabs_at, self._list_titles = made, {}
            else:                                # the last list, of windows still here
                tabs = [t for t in old.tabs if t.hwnd in here]
            tabs = [replace(t, old=True) for t in tabs]
            for hwnd, title in titles.items():   # which one shows: the window's own title says it now
                if title == self._list_titles.get(hwnd):
                    continue
                mine = [t for t in tabs if t.hwnd == hwnd]
                same = [t for t in mine if t.title == title]
                if len(same) == 1 or not any(t.showing for t in same):
                    for t in mine:
                        t.showing = len(same) == 1 and t is same[0]
        for t in tabs:
            t.window = here.get(t.hwnd, "")
            t.private = t.hwnd in private
        # As they are listed for Claude, and as he sees them: the window in front first.
        order = {w.hwnd: i for i, w in enumerate(raw.windows)}
        tabs = sorted(tabs, key=lambda t: (order.get(t.hwnd, 99), t.place))
        count: dict[str, int] = {}
        for t in tabs:
            if t.site_name:
                count[t.site_name] = count.get(t.site_name, 0) + 1
                t.nth = count[t.site_name]
        for t in tabs:
            t.of = count.get(t.site_name, 1)
        s = State(windows=raw.windows, tabs=tabs, tabs_ok=raw.tabs_ok, slow=self._slow,
                  timers=timers, at=self.pc.clock())
        if not raw.tabs_ok and self._tabs_at > -1e9:
            s.tabs_age = max(0.0, s.at - self._tabs_at)
        s.front = next((w.id for w in s.windows if w.front), "")
        s.showing = next((t.id for t in tabs if t.showing and t.window == s.front), "") \
            if s.front else ""
        now = {x.id for x in [*s.windows, *s.tabs]}
        for x in [*old.tabs, *old.windows]:       # a window after its tabs: it is the last closed
            if x.id not in now and not any(g.id == x.id for g in self._closed):
                mine = x.id in self._closing
                self._closed.append(Gone(x.id, x, self.pc.clock(), "jarvis" if mine else "him",
                                         self._closing.pop(x.id, ""), x.id in self._opened))
        self._closed = [g for g in self._closed if g.id not in now][-20:]
        for x in [*s.windows, *s.tabs]:
            self._ever[x.id] = x
            self._came_at.setdefault(x.id, s.at)
        # Windows of one app are counted as they were first seen: a switch must not turn
        # "Word 1" into "Word 2".
        first = {i: n for n, i in enumerate(self._ever)}
        for w in s.windows:
            same = sorted((x.id for x in s.windows if (x.exe, x.app) == (w.exe, w.app)), key=first.get)
            w.nth, w.of = same.index(w.id) + 1, len(same)
        self._opened = {i: v for i, v in self._opened.items() if i in now or not raw.tabs_ok and i.startswith("t")}
        self._marks = {k: v for k, v in self._marks.items() if v in now}
        at = s.looking_at()
        if at and not self._acting and (not self._trail or self._trail[-1] != at):
            if at in self._trail:
                self._came_back.add(at)
            self._trail = [i for i in self._trail if i != at][-20:] + [at]
            x = s.get(at)
            if isinstance(x, Tab):
                self.pc.was_in(x)
        for t in tabs:
            if t.showing:
                self._shown_at[t.id] = s.at
                if t.id in self._opened and t.id not in self._his_hand and (got := self.pc.last_input()) is not None and \
                        not got[1] and got[0] > self._came_at[t.id]:
                    self._his_hand.add(t.id)     # he used the PC while it showed: what he typed there nobody can read later
        s.opened = list(self._opened)
        s.closed = list(self._closed)
        s.before = [i for i in reversed(self._trail) if i in now and i != at][:4]
        s.used = [i for i in reversed(self._trail) if i in now]
        s.marks = dict(self._marks)
        s.files = [(i, PureWindowsPath(self._files[i]).name) for i in self._fetched]
        sig = (tuple((w.id, w.title, w.screen, w.minimized, w.front, w.side) for w in s.windows),
               tuple((t.id, t.title, t.showing, t.playing, t.place) for t in tabs))
        s.version = old.version + (sig != self._sig)
        self._sig = sig
        self._state = s
        return s

    # ---- knowing where he was (optional)

    def watch(self, every_s: float = 1.0) -> None:
        """Notice where he goes himself between requests ("what I was doing before", "the one I
        just closed"): by Windows' own events (control_watch), and where there are none the window in front is
        looked at once a second, and the whole list is read only when it changed. stop() ends it."""
        if self._stop_watch is not None or self.map is not None:
            return
        trial = getattr(self.pc, "try_cached", None)
        if trial is not None:
            try:
                trial()
            except Exception as e:
                log.info("control world: the cached tab read wasn't tried: %s", type(e).__name__)
        events = getattr(self.pc, "events", None)
        if events is not None:
            from .control_watch import Watch
            live = Watch(self, events(), self.pc.clock)
            if live.start():
                self.map = live
                return
        self._stop_watch = stop = threading.Event()

        def loop():
            last = None
            while not stop.wait(every_s):
                try:
                    now = self.pc.front_key()
                except Exception:
                    continue
                if now != last and not self._acting:
                    last = now
                    self.begin()
        threading.Thread(target=loop, daemon=True, name="control-world-watch").start()

    def stop(self) -> None:
        self.owner.drop()
        if self._tidying is not None:
            self._tidying.cancel()
        live, self.map = self.map, None
        if live is not None:
            live.stop()
        if self._stop_watch is not None:
            self._stop_watch.set()
            self._stop_watch = None

    def front_id(self) -> str:
        """The window in front at this moment, without reading the tabs. "" = none or not
        known, "?" = one that has no id yet, such as a dialog."""
        try:
            key = self.pc.front_key()
        except Exception:
            return ""
        hwnd = key[0] if isinstance(key, tuple) else key
        if not hwnd:
            return ""
        with self._lock:
            return next((w.id for w in self._state.windows if w.hwnd == hwnd), "?")

    # ---- files by id

    def _file_key(self, path: str) -> str:
        same = PureWindowsPath(path)             # Windows' names: case and slashes don't count
        key = next((k for k, v in self._files.items() if PureWindowsPath(v) == same), "")
        if not key:
            key = f"f{len(self._files) + 1}"
            self._files[key] = str(path)
        return key

    def file_id(self, path: str, was: str = "") -> str:
        """The id (f3) of a file this session fetched or renamed. was: its path before, so it
        keeps its id: "rename it to final", then "open it"."""
        if not path:
            return ""
        with self._lock:
            old = next((k for k, v in self._files.items()
                        if PureWindowsPath(v) == PureWindowsPath(was)), "") if was else ""
            if old:
                self._files[old] = str(path)
            key = old or self._file_key(path)
            self._fetched = [k for k in self._fetched if k != key] + [key]
            return key

    def has(self, kind: str, name: str) -> bool:
        """Is there a program, a folder, a file or a site of Jarvis's own table with just this name (or id)?"""
        if name.lower() in self._files:
            return True
        try:
            return bool(self.pc.has(kind, name))
        except Exception:
            log.debug("control world: is there such a thing?", exc_info=True)
            return False

    def file_path(self, id_: str) -> str:
        """The path behind such an id, "" when there is none."""
        with self._lock:
            return self._files.get(str(id_ or "").strip().lower(), "")

    # ---- running a tool

    def run(self, name: str, args: dict, said: str, cancel) -> Done:
        do = getattr(self, "_do_" + str(name), None)
        if do is None or not any(s["name"] == name for s in SPECS):
            return Done(False, f"There is no action called {name}.")
        args = args if isinstance(args, dict) else {}
        if cancel is not None and cancel.is_set():
            return Done(False, STOPPED)
        acting = False
        was, self._mine.cancel = getattr(self._mine, "cancel", None), cancel
        try:
            self._look_first()                   # where he is now, before anything changes
            order = str(getattr(said, "request", "") or said)
            if order and order not in self._orders[-1:]:
                self._orders = [*self._orders, order][-60:]
            if isinstance(said, Said) and not hasattr(said, "_when"):
                said._when = self._as_he_spoke(said)     # the first step for these words
                said._dealt = list(self._dealt)
            acting = self._act_now(1)
            out = do(args, said)
            if self._slow_got < self._slow_need:
                self._refresh_slow(now=True)
        except Problem as e:
            out = Done(False, str(e))
        except Choice as e:
            out = Done(False, str(e), ask=str(e), need="choice")
        except NeedOk as e:
            go = e.go
            out = Done(False, "He has to say it is allowed first.", ask=str(e), step=self._placed(e.step),
                       go=lambda cancel=None: self._guard(go, cancel))
        except Exception as e:
            log.error("control world: %s failed: %s", name, _where(e))
            out = Done(False, f"Something went wrong with {name}, so check what is open before "
                              "saying it is done.", unsure=True)
        finally:
            if acting:
                self._act_now(-1)
            self._mine.cancel = was
        self._own = (threading.get_ident(), self._changes, self.pc.clock())
        for i in out.opened:
            self._for[i] = str(getattr(said, "request", "") or said)
        self._opened_by_us(out.opened)
        self._later(self._clean(out))
        about = out.opened or [i for i in out.changed if i not in out.closed] or out.closed
        if about:
            self._last = about
            self._dealt = [*(i for i in self._dealt if i not in about), *about][-20:]
        return out

    def outside(self, run, wait_s: float = 2.0) -> Done:
        """run() is an action the core does without a tool (the instant local lane: "open
        calculator"): what it opened and closed is noticed like a tool's own."""
        s0 = self._look()
        had = {x.id for x in [*s0.windows, *s0.tabs]}
        at = s0.looking_at()
        self._act_now(1)
        try:
            try:
                got = run()
            except Exception as e:
                log.info("control world: an outside action failed: %s", _where(e))
                return self._clean(Done(False, str(e) or "That didn't work."))

            self._changed()

            def moved(s: State) -> bool:
                return {x.id for x in [*s.windows, *s.tabs]} != had or s.looking_at() != at
            s = self._until(moved, wait_s)
            self._refresh_slow(now=True)
        finally:
            self._act_now(-1)
        self._own = (threading.get_ident(), self._changes, self.pc.clock())
        there = {x.id: x for x in [*s.windows, *s.tabs]}
        opened = self._surely_new(s0, s, [i for i in there if i not in had])
        for w in [there[i] for i in opened if isinstance(there[i], Win)]:
            inside = [i for i in opened if isinstance(there[i], Tab) and there[i].window == w.id]
            if inside and w.exe != browser():
                opened = [i for i in opened if i not in inside]
        closed = [i for i in had if i not in there]
        for i in opened:
            x = there[i]
            self._opened[i] = x.site_name if isinstance(x, Tab) else x.app
            self._for[i] = ""
        for g in self._closed:
            if g.id in closed:
                g.by = "jarvis"
        s.opened = list(self._opened)
        self._opened_by_us(opened)
        front = [i for i in (s.showing, s.front) if i and s.looking_at() != at][:1]
        changed = opened or front
        self._last = changed or closed or self._last
        self._dealt = [*(i for i in self._dealt if i not in changed), *changed][-20:]
        text = got if isinstance(got, str) and got else ""
        if opened:
            text = (text + " " if text else "") + "Opened " + ", ".join(
                f"{label(there[i])} ({i})" for i in opened) + "."
        elif closed:
            text = (text + " " if text else "") + "Closed " + ", ".join(
                f"{label(self._ever[i])} ({i})" for i in closed) + "."
        elif front:
            text = (text + " " if text else "") + \
                f"{label(there[front[0]])} ({front[0]}) is in front."
        shut = self._way_back(s, opened)
        return self._clean(Done(
            True, text or "Done.", changed=changed, opened=opened, closed=closed,
            undo=(lambda cancel=None: self._guard(shut, cancel))
            if opened else (lambda cancel=None: self._guard(lambda: self._go_back(at), cancel))
            if front and at else None))

    def _clean(self, out: Done) -> Done:
        """The older actions name a tab or window by its real title ("Closed the ... tab."): the
        same secrets are taken out of their lines and questions. A step's targets stay as they
        are, for his words; they never leave the PC."""
        with self._lock:
            things = [*self._ever.values(), *self._state.windows, *self._state.tabs]
        swap: dict[str, str] = {}
        for x in things:
            t, found, _ = _of(x)
            swap.update(found)
            if is_private(x):
                for name in (x.title, *(short(x.title, n) for n in (60, 50, 44, 40, 30))):
                    if len(name) > 3:
                        swap[name] = "private page"
        def clean(text: str) -> str:
            for raw in sorted(swap, key=len, reverse=True):
                if raw in text:
                    text = re.sub(rf"(?<!\w){re.escape(raw)}(?!\w)", lambda m: swap[raw], text)
            return text
        if swap:
            out.text, out.ask = clean(out.text), clean(out.ask)
            if out.step is not None:
                out.step = replace(out.step, line=clean(out.step.line))
        return out

    def _act_now(self, n: int) -> bool:
        with self._lock:
            self._acting += n
        return True

    def _later(self, out: Done) -> Done:
        """Its way back runs later, with the same nets and a "terminate" of its own."""
        if out.undo is not None:
            back = out.undo
            out.undo = lambda cancel=None: self._guard(back, cancel)
        return out

    def _guard(self, go, cancel=None) -> Done:
        """Something he allowed, or an undo, run later: the same nets as run(). cancel: its own
        "terminate"; that the request it comes from was stopped since doesn't stop it."""
        return self._clean(self._guarded(go, cancel))

    def _guarded(self, go, cancel) -> Done:
        was, self._mine.cancel = getattr(self._mine, "cancel", None), cancel
        self._act_now(1)
        try:
            if self._stopped():
                raise Halted
            got = go()
            return self._later(got) if isinstance(got, Done) else Done(True, str(got or "Done."))
        except Problem as e:
            return Done(False, str(e))
        except Choice as e:
            return Done(False, str(e), ask=str(e), need="choice")
        except NeedOk as e:                      # it wants more than he allowed
            again = e.go
            return Done(False, "He has to say it is allowed first.", ask=str(e), step=self._placed(e.step),
                        go=lambda cancel=None: self._guard(again, cancel))
        except Exception as e:
            log.error("control world: an allowed action failed: %s", _where(e))
            return Done(False, "Something went wrong: it may be half done.", unsure=True)
        finally:
            self._act_now(-1)
            self._mine.cancel = was

    def _placed(self, step: Step | None) -> Step | None:
        """The step with what is in front as its fingerprint: allowed for this page only."""
        def now() -> str:
            x = self._state.get(self._state.looking_at())
            return "" if x is None else f"{x.id} {re.sub(r'[(]?[0-9]+[)]?', '', x.title)}"
        return None if step is None else replace(step, target=now(), now=lambda: (self._look(), now())[1])

    def _stopped(self) -> bool:
        """Did he say "terminate" to the step on this thread? Another request beside it has its
        own."""
        c = getattr(self._mine, "cancel", None)
        return c is not None and c.is_set()

    @staticmethod
    def _halt(done: int, many: int, what: str, left: list[str]) -> str:
        """After "terminate": "Stopped: 1 of 3 closed. Left as they were: Word (w2), Paint (w3)."."""
        if len(left) > 6:
            left = [*left[:5], f"{len(left) - 5} more"]
        return f"Stopped: {done} of {many} {what}." + (
            f" Left as {'they were' if len(left) > 1 else 'it was'}: {', '.join(left)}." if left else "")

    def _until(self, good, wait_s: float, slow: bool = False) -> State:
        """Look until good(state), he stops it (then LAST_S more, for what was just done), or the
        time is up; the last look."""
        end = self.pc.clock() + wait_s
        halted = False
        while True:
            if slow:
                self._refresh_slow(now=True)
            s = self._look()
            if not halted and self._stopped():
                halted, end = True, min(end, self.pc.clock() + LAST_S)
            if good(s) or self.pc.clock() >= end:
                return s
            self.pc.sleep(STEP_S)

    def _id(self, s: State, value, what: str = "") -> Win | Tab:
        """The thing with that id, or Problem saying what is there now."""
        want = str(value or "").strip().strip("[]\"'")
        hit = s.get(want) or s.get(re.sub(r"[^a-z0-9]", "", want.lower()))
        if hit is not None:
            return hit
        was = self._ever.get(want)
        if was is None:
            raise Problem(f"There is nothing with the id {want or '(none)'}. " + self._near(s, None))
        raise Problem(f"{label(was)} ({want}) is not open any more. " + self._near(s, was))

    @staticmethod
    def _near(s: State, was: Win | Tab | None) -> str:
        if isinstance(was, Tab):
            same = [t for t in s.tabs if t.site_name == was.site_name] or s.tabs
        elif was is not None:
            same = [w for w in s.windows if w.exe == was.exe] or s.windows
        else:
            same = [*s.windows]
        return "Open now: " + (", ".join(f"{x.id} {label(x, 30)}" for x in same[:8]) or "nothing") + "."

    # ---- open

    @staticmethod
    def _surely_new(before: State, s: State, ids, many: int = 1, filled: set = frozenset()) -> list[str]:
        """Of these, the ones a launch of ours surely made: only they may ever be closed without asking. What a
        missing or half list before can't prove is his. many: how many things were started."""
        had_w = {w.id for w in before.windows}
        old = {t.id: t for t in before.tabs}
        rids = {t.rid for t in before.tabs if t.rid is not None}
        here = {t.id for t in s.tabs}
        moved = {t.title for t in before.tabs if t.id not in here and not _BLANK.match(t.title or "")}
        out = []
        for i in ids:
            x = s.get(i)
            if isinstance(x, Win):
                if i in had_w or x.exe == browser() and not (s.tabs_ok and sum(t.window == i for t in s.tabs) <= many):
                    continue                     # Brave with a restored session is full of his tabs
            elif not isinstance(x, Tab) or not (before.tabs_ok and s.tabs_ok):
                continue
            elif i not in filled:                # (filled: the empty tab that took the page)
                if i in old or x.rid is not None and x.rid in rids or x.title in moved:
                    continue
                if x.window in had_w:            # its window's strip was read before, and grew by ours alone
                    was = sum(t.window == x.window for t in before.tabs)
                    grew = sum(t.window == x.window for t in s.tabs) - was
                    if not was or not 1 <= grew <= many or many == 1 and not x.showing:
                        continue
                elif not x.showing:
                    continue
            elif many == 1 and not x.showing:
                continue
            out.append(i)
        return out

    def _within(self, go, end: float) -> tuple[bool, object]:
        """go() only looks: on a thread of its own, so that one window that doesn't answer holds up neither the wait nor
        his "stop". (False, None): not over by `end`, or LAST_S after he stopped it; nobody waits for it any more."""
        if getattr(self.pc, "sync", False):
            return True, go()
        got, failed, over, halted = [], [], threading.Event(), False

        def run():
            try:
                got.append(go())
            except Exception as e:
                failed.append(e)
            finally:
                over.set()
        threading.Thread(target=run, daemon=True, name="control-world-look").start()
        while not over.wait(0.02):
            if not halted and self._stopped():
                halted, end = True, min(end, self.pc.clock() + LAST_S)
            if self.pc.clock() >= end:
                return False, None
        if failed:
            raise failed[0]
        return True, got[0]

    def _look_first(self) -> State:
        """The look before something is done. A window that hangs, or an earlier look still held up by it: nothing is
        done blindly, and "stop" is heard."""
        known, s = self._within(self._look, self.pc.clock() + OPEN_WAIT_S)
        if known:
            return s
        if self._stopped():
            raise Halted
        raise Problem("A window isn't answering, so I can't see what is open. Nothing was done: try it again in a moment.")

    def _await(self, done, wait_s: float) -> tuple[State, str, tuple[float, int, float]]:
        """_until for something that was started: between full looks (a long tab strip is slow to read) only the
        window in front and its title are asked. done(state, waited) -> "" or why the wait is over.
        A look that isn't over in time ends the wait, "unproven": what was last seen, with nothing in front and no
        tabs read, so nothing is claimed from it.
        -> the last look, why, (seconds waited, full looks, the slowest one)."""
        start = self.pc.clock()
        end = start + wait_s
        halted, s, key, at, took, slowest, looks = False, None, None, start, 0.0, 0.0, 0
        while True:
            if not halted and self._stopped():
                halted, end = True, min(end, self.pc.clock() + LAST_S)
            t0 = self.pc.clock()
            try:
                known, now = self._within(self.pc.front_key, max(end, t0 + LAST_S))
            except Exception:
                known, now = True, object()      # not known: look
            over = self.pc.clock() >= end
            if not known or s is None or over or now != key or self.pc.clock() - at >= max(LOOK_EVERY_S, 2 * took):
                if known:
                    key, t0 = now, self.pc.clock()
                    known, seen = self._within(self._look, max(end, t0 + LAST_S))
                if not known:
                    at = self.pc.clock()
                    return replace(s or self._state, tabs_ok=False, front="", showing=""), \
                        "stopped" if self._stopped() else "unproven", (at - start, looks, max(slowest, at - t0))
                s = seen
                at = self.pc.clock()
                took, looks = at - t0, looks + 1
                slowest = max(slowest, took)
                why = done(s, at - start)
                if why or over or at >= end:
                    return s, why or ("stopped" if halted else "time"), (at - start, looks, slowest)
            self.pc.sleep(STEP_S)

    def _log_wait(self, what: str, before: State, s: State, had: set, why: str, how: tuple) -> None:
        """Which sign was missing, for the next real session. Fixed words and numbers only, and in the line
        itself: control mode blanks text arguments."""
        waited, looks, slowest = how
        if waited <= LOG_OVER_S:
            return
        tabs = sum(t.id not in had for t in s.tabs)
        wins = sum(w.id not in had for w in s.windows)
        title = {w.id: w.title for w in before.windows}.get(s.front)
        log.info(f"control world: {what} waited={waited:.1f} looks={looks} slowest_look={slowest:.2f} ended={why} "
                 f"tabs_read={int(before.tabs_ok)}/{int(s.tabs_ok)} "
                 f"tabs={len(before.tabs)}/{len(s.tabs)} new_tabs={tabs} new_windows={wins} "
                 f"front_changed={int(s.front != before.front)} "
                 f"front_title_changed={int(title is not None and title != getattr(s.get(s.front), 'title', None))}")

    def _do_open(self, a: dict, said, fetches: bool = False, runs: dict | None = None) -> Done:
        """fetches: he allowed the program that this address downloads. runs: he allowed these files, as they
        were when he was asked (path -> what the disk said of it)."""
        items = [i for i in a.get("items") or [] if isinstance(i, dict) and
                 (str(i.get("name") or "").strip() or i.get("folder"))]
        if not items:
            raise Problem("Open what? No name was given.")
        fetch = [i for i in items if _program(i)] if not fetches else []
        if fetch and len(fetch) < len(items):    # the rest now, and he is asked about that one alone
            out = self._do_open({"items": [i for i in items if i not in fetch]}, said)
            out.ok, out.text = False, f"{out.text} Not opened: {', '.join(_program(i)[0] for i in fetch)}, a file " \
                "that would be downloaded. Open it on its own, then he is asked."
            return out
        if fetch:
            (file, host), more = _program(fetch[0]), len(fetch) - 1
            line = f"Download \"{file}\" from {host}" + (f" and {more} more" if more else "") + f": it is {_file_kind(file)}"
            raise NeedOk(line, lambda: self._do_open({"items": items}, said, True), Step(
                "B", line, must=True, targets=() if more else ((file, re.sub(r"\.\w+$", "", file)), (host,)), place=(host,)))
        from . import control_gate as gate
        acts = [i for i in items if str(i.get("kind")) == "address" and gate.address(str(i.get("name") or ""))] \
            if not fetches else []
        if acts:                                     # opening it is what does it
            from . import labels
            from .agent import page_host
            hosts = tuple(dict.fromkeys(page_host(str(i.get("name"))) for i in acts))
            line = f"Open an address on {', '.join(map(labels.plain_host, hosts))} that may do something by being opened (" \
                f"{short(', '.join(gate.address(str(i.get('name'))).why for i in acts), 60)})"
            raise NeedOk(line, lambda: self._do_open({"items": items}, said, True), Step("B", line, place=hosts))
        before = self._state
        had = {x.id for x in [*before.windows, *before.tabs]}
        empty = {t.id for t in before.tabs if _BLANK.match(t.title or "")}
        front0 = before.looking_at()
        order = self._orders[-1] if self._orders else ""
        items = items[:8]
        keys = [(*(str(i.get(k) or "").strip().lower() for k in ("kind", "name", "folder")), bool(i.get("new")))
                for i in items]
        late_one = self._late if self._late and self._late[0] == order and self.pc.clock() - self._late[1] < LATE_S else None
        waits: dict[int, tuple] = {}             # which of these were started already -> what for
        left = list(late_one[2]) if late_one else []
        for n, key in enumerate(keys):
            if (hit := next((x for x in left if x[0] == key), None)) is not None:
                left.remove(hit)
                waits[n] = hit[1]
        again = bool(items) and len(waits) == len(items)
        self._late = late_one if waits and not again else None
        launched: list[tuple] = []               # (key, what for)
        wants, lines, ok, which = [], [], True, ""
        shown_now, notes = [], {}                # files that were open already; path -> its others
        odd: dict[str, str] = {}                 # path -> what it is: he is asked first
        rest: list[str] = []                     # what "terminate" left undone
        for n, it in enumerate(items):
            kind, name = str(it.get("kind") or "app"), str(it.get("name") or "").strip()
            shown, by_id = name, name.lower() in self._files
            try:
                if again:                        # handed back early: waited for on, not started twice
                    started, (before, had, empty, front0) = late_one[1], late_one[3]
                    had, empty = set(had), set(empty)
                    wants.append(waits[n])
                    launched.append((keys[n], waits[n]))
                    continue
                if n in waits:                   # beside something new: what was there then is not what is there now
                    ok = False
                    lines.append(f"{waits[n][2]} was started a moment ago, so it isn't started twice. Open it on its own to wait for it.")
                    continue
                if by_id:
                    name = self._files[name.lower()]
                    kind = "folder" if self.pc.is_folder(name) else "file"
                elif pc := next((m[1] for x in (name, str(it.get("folder") or "")) if (m := _OTHER_PC.match(x))), ""):
                    # Only to look whether it is there already signs in to that computer.
                    if pc.lower() not in f"{said} {getattr(said, 'alt', '')}".lower():
                        raise Problem(f"Not opened: that is on another computer ({pc[:40]}), and he didn't name it.")
                elif kind == "file" and not re.match(r"[a-z]:[\\/]", name, re.I):
                    x, name, others = self._which_file(
                        name, str(it.get("folder") or "").strip(), str(it.get("pick") or "best"),
                        bool(it.get("new")))
                    if x is not None:            # it is open: that very one
                        self._show(x)
                        shown_now.append(x.id)
                        up = self._is_up(self._state, x.id)
                        ok = ok and up
                        lines.append(f"{label(x)} ({x.id}) " + (
                            "was already open; it is in front now" if up else
                            "is open, but it did not come to the front") + f"{others}.")
                        continue
                    notes[name] = others
                    by_id = True                 # found among his own files: as good as an id
                if kind == "file" and not self.pc.is_folder(name):
                    shown = PureWindowsPath(name).name or name
                    what = why_ask(name, by_id)
                    if what and (runs is None or name not in runs or runs[name] != self.pc.stamp(name)):
                        if self.pc.stamp(name) is None:
                            raise Problem(f"{shown} is not there any more.")
                        if what == "still downloading":
                            raise Problem(f"{shown} is still downloading: it can be opened when it is all there.")
                        odd[name] = what
                        continue
                if kind in ("app", "site") and not it.get("new") and (t := self._ai_tab(name)) is not None:
                    was = self._state.showing == t.id
                    up = was or self._is_up(self._show(t), t.id)
                    shown_now.append(t.id)
                    ok = ok and up
                    lines.append(f"{label(t)} ({t.id}) was already open" + ("; it is in front now." if up else
                                 ", but it did not come to the front."))
                    continue
                started = self.pc.clock()
                got = self._act("launch", kind, name, bool(it.get("new")))
                wants.append((kind, name, shown, got or ""))
                launched.append((keys[n], wants[-1]))
            except Halted:
                rest = [str(i.get("name") or i.get("folder")) for i in items[n:]]
                break
            except Problem as e:
                ok = False
                lines.append(str(e))
            except Choice as e:
                which = which or str(e)
                ok = False
        back = (lambda: self._go_back(front0)) if front0 and shown_now else None

        def halt() -> None:
            """What he needs to know after "terminate"; no question any more."""
            nonlocal ok, which
            if self._stopped():
                ok, which = False, ""
                lines.append(f"{STOPPED} Not opened: {', '.join(rest)}." if rest else STOPPED)
        if odd and not wants and not shown_now and not lines and not which and not self._stopped():
            raise self._may_run(odd, said)
        if odd:                                  # the rest now, and he is asked about that one alone
            ok = False
            lines.append(f"Not opened: {', '.join(PureWindowsPath(p).name for p in odd)}. Open it on its own, then he is asked.")
        if not wants:
            halt()
            return Done(ok and bool(shown_now), " ".join([*lines, which]).strip(), changed=shown_now,
                        ask=which, need="choice", undo=back)

        def new_of(s: State) -> list:
            return [x for x in [*s.windows, *s.tabs] if x.id not in had]

        # Of several only the last one stays in front. One that shows itself in a window which was there already
        # has come when that window was in front, or when nothing new came of it for a moment.
        there, since = set(), self.pc.clock()

        def settled(s: State) -> bool:
            had.difference_update(_filled(s, empty))         # an empty tab was used: it counts as new
            if len(wants) > 1:
                there.update((s.front, s.showing) if self.pc.clock() - since < SETTLE_S else had)
            return all(self._came(s, w, had, front0, there=there) for w in wants)
        at_start = (set(had), set(empty))
        brave = any(w.exe == browser() for w in before.windows)

        def quick(w) -> bool:                    # nothing has to start for it; a program may take its time
            return w[3] == "page" and brave or w[0] == "folder"

        def done(s: State, waited: float) -> str:
            if settled(s):
                return "proven"
            if again:
                return ""
            one = wants[0] if len(wants) == 1 else None
            tab = s.get(s.showing)
            if one and one[3] == "page" and before.tabs_ok and tab is not None and tab.id not in had \
                    and not tab.site and waited >= (UNPROVEN_S if _BLANK.match(tab.title or "") else NEW_TAB_S):
                return "new_tab"                 # redirected, still loading, a title of its own
            front = s.looking_at()
            if waited < UNPROVEN_S or front and front not in had:       # something new in front may be it
                return ""
            if all(quick(w) for w in wants if not self._came(s, w, had, front0, there=there)):
                return "unproven"
            other = one and s.front and s.front != before.front and s.front in had      # an old window came up
            return "unproven" if other and all(w.id in had for w in s.windows) else ""
        wait_s = max(1.0, OPEN_WAIT_S - (self.pc.clock() - started)) if again else OPEN_WAIT_S
        s, why, how = self._await(done, wait_s)
        kinds = ",".join(w[0] if w[0] in ("app", "site", "address", "file", "folder") else "other" for w in wants)
        self._log_wait(f"open kinds={kinds} pages={sum(w[3] == 'page' for w in wants)} again={int(again)}",
                       before, s, had, why, how)
        opened, changed, taken, late = [], list(shown_now), set(shown_now), False
        pages = [w for w in wants if w[3] == "page"]
        for w in wants:
            hit = self._came(s, w, had, front0, taken, there)
            if hit is None:                      # one new thing and nothing else explains it
                new = [x for x in new_of(s) if x.id not in taken and x.id == s.looking_at()]
                if len(new) == 1 and len(wants) == 1:
                    hit = new[0]
            if hit is None:
                ok = False
                late = True                      # it may still come: not to be started twice
                line = f"{w[2]} was started, but nothing of it is on the screen yet."
                if why == "unproven":
                    seen = s.get(s.looking_at() if s.tabs_ok else s.front)
                    if not s.tabs_ok and w[3] == "page":
                        line += f" {called()}'s tabs couldn't be read."
                    if seen is not None:
                        line += f" In front now: {label(seen)} ({seen.id}), which I can't tell is it."
                    if self._late is None or self._late[2] is launched:
                        self._late = (order, started, launched, (before, *at_start, front0))
                        line += " Opening it again now only waits longer and starts nothing twice."
                lines.append(line)
                continue
            taken.add(hit.id)
            changed.append(hit.id)
            if hit.id in had:
                lines.append(f"{label(hit)} ({hit.id}) was already open"
                             f"{'; it is in front now' if hit.id in (s.front, s.showing) else ''}"
                             f"{notes.get(w[1]) or ''}.")
            else:
                win = s.get(hit.window) if isinstance(hit, Tab) else None
                mine = self._surely_new(before, s, [hit.id, *([win.id] if win else [])], len(wants),
                                        _filled(s, at_start[1]))
                if hit.id not in mine:           # it may be one of his own: never ours on a guess
                    lines.append(f"{label(hit)} ({hit.id}) is there"
                                 f"{'; it is in front now' if hit.id in (s.front, s.showing) else ''}"
                                 f"{notes.get(w[1]) or ''}.")
                    continue
                opened.append(hit.id)
                if win is not None and win.id in mine:          # Brave itself started for it
                    self._opened[win.id] = win.app
                self._opened[hit.id] = hit.site_name if isinstance(hit, Tab) else hit.app
                lines.append(f"Opened {label(hit)} ({hit.id}){notes.get(w[1]) or ''}.")
        if len(pages) == 1 and not again and not self._stopped() and not (before.tabs_ok and s.tabs_ok):
            self.owner.add(started, order, self._fits_tab(*pages[0][:2]), before)
        s.opened = list(self._opened)
        halt()
        ids = list(opened)
        return Done(ok, " ".join(lines), changed=changed, opened=opened, ask=which,
                    need="choice" if which else "ok", unsure=late,
                    undo=self._way_back(s, ids) if ids else back)

    def _fits_tab(self, kind: str, name: str):
        """Is a tab what was started: by the site of the address, else by its name."""
        def fits(t: Tab) -> bool:
            site = sites.of_url(name) if kind == "address" else None
            return bool(site and t.site == site) or bool(self.pc.fits(kind, name, t)) or _fits(name, t, kind)
        return fits

    def _ai_tab(self, name: str) -> Tab | None:
        """"Open Claude": the tab of it that is open, the one he was in last."""
        from . import control_ask
        ai = control_ask.which(name)
        mine = [t for t in self._state.tabs if ai and t.site == ai and not is_private(t)]
        used = self._state.used
        return min(mine, key=lambda t: (used.index(t.id) if t.id in used else len(used), -t.place), default=None)

    def lately_in(self) -> list:
        """The windows and tabs he was in, the latest first."""
        s = self._state
        return [x for x in (s.get(i) for i in s.used) if x is not None]

    def send_tab(self, t: Tab, url: str) -> bool:
        """This tab goes to that address. False: it wasn't safe, nothing was done."""
        try:
            self._act_now(1)
            return bool(self._act("send_tab", t, url))
        except (Problem, Halted):
            return False
        finally:
            self._act_now(-1)

    # ---- tidying up (control_tidy)

    def tidy(self) -> list[str]:
        """After an order: what it opened long ago and nobody needs goes, in the background. Never while a step runs
        and never by a way that takes the keyboard: a tab that can't be closed quietly stays."""
        from . import control_ask, control_tidy
        if self._acting or self._stopped():
            return []
        s, now, facts = self._look(), self.pc.clock(), []
        if not s.tabs_ok and not (s.tabs and s.tabs_age):
            return []
        for t in s.tabs:
            if t.id not in self._opened or is_private(t):
                continue
            blank = bool(_BLANK.match(t.title or ""))
            kind = control_tidy.EMPTY if blank else control_tidy.RESULTS if self._found.get(t.id) == t.title else \
                control_tidy.START if control_ask.is_fresh(t.title) else ""
            if not kind:
                continue
            at = next((n for n in range(len(self._orders) - 1, -1, -1) if self._orders[n] == self._for.get(t.id)), None)
            facts.append(control_tidy.Tab(
                t.id, kind, self._ours(t), 0.0 if t.showing else now - self._shown_at.get(t.id, now),
                len(self._orders) - 1 - at if at is not None else len(self._orders), t.id in self._came_back,
                t.showing or t.playing or t.id in self._marks.values() or bool(self._holds(t)) or
                kind == control_tidy.START and t.id in self._his_hand))      # his question may stand there, not sent
        gone = []
        for i in control_tidy.done_with(facts):
            t = s.get(i)
            if self._acting or self._stopped() or len([x for x in s.tabs if x.window == t.window]) < 2:
                break
            if t.old and self._one(t) != ("there", t.title):
                continue                         # an old list: it shows now, changed, or can't be read
            self._closing[i] = ""
            if not self.pc.close_quiet(t):
                self._closing.pop(i, None)
                break
            gone.append(i)
        if gone:
            self._look()
            log.info("control world: tidied up %d old tab(s)", len(gone))
        return gone

    def tidy_soon(self) -> None:
        """An order is over: tidy up in a moment, beside whatever comes next."""
        def go() -> None:
            try:
                self.tidy()
            except Exception as e:
                log.info("control world: tidying up failed: %s", _where(e))
        if getattr(self.pc, "sync", False):
            go()
        elif self._tidying is None or not self._tidying.is_alive():
            self._tidying = threading.Timer(TIDY_S, go)
            self._tidying.daemon = True
            self._tidying.start()

    _KEEPS = ("_ids", "_opened", "_for", "_trail", "_came_back", "_shown_at", "_his_hand", "_found", "_orders")

    def keepsake(self) -> dict:
        """What the next session goes on with, when he turns the mode on again soon: ids and where he was, no text of a page."""
        return {k: getattr(self, k) for k in self._KEEPS}

    def go_on_from(self, kept: dict) -> None:
        for k in self._KEEPS:
            if k in kept:
                setattr(self, k, kept[k])

    def _may_run(self, odd: dict, said) -> NeedOk:
        """The one question before a program, or a file nobody can tell, is started: which file it is, from where, and
        whether Windows knows who made it. A file that changed since is asked about anew."""
        from . import control_aim
        says = []
        for path, what in odd.items():
            p = PureWindowsPath(path)
            who = self.pc.publisher(path)
            says.append(f"\"{re.sub(r'[^ -~\u00a0-\u1fff]', '?', p.name)}\" from {p.parent.name or p.drive}, which is {what}"
                        + (f"; {who}" if who else ""))
        try:
            near = [PureWindowsPath(h["path"]).name for path in odd for h in
                    self.pc.find("", str(PureWindowsPath(path).parent), "file", "newest")]
        except Problem:
            near = []
        was = {path: self.pc.stamp(path) for path in odd}
        line = f"Open {' and '.join(says)}"
        items = [{"kind": "file", "name": path} for path in odd]
        return NeedOk(line, lambda: self._do_open({"items": items}, said, True, was),
                      Step("B", line, **(control_aim.programs(said, list(odd), near) or {})))

    def _way_back(self, s: State, ids: list[str]):
        """The way back from opening these, as they came (s): what he made his own since stays open: a browser
        window in which he opened tabs, a tab that shows another site."""
        ids = list(ids)
        came = {**{t.id: t.title or "" for t in s.tabs if t.window in ids or t.id in ids},
                **{w.id: _own_title(w) for w in s.windows if w.id in ids}}
        site = {t.id: t.site_name for t in s.tabs if t.id in ids}

        def filled(t: Tab) -> bool:
            return bool(_BLANK.match(came.get(t.id, "x"))) and not _BLANK.match(t.title or "")

        def back() -> Done:
            s, his, lines, asks = self._look(), [], [], []
            for x in [x for x in (s.get(i) for i in ids) if x is not None]:
                went = ""
                if isinstance(x, Tab) and (x.site_name != site.get(x.id, x.site_name) or filled(x)) and not self._holds(x):
                    went = "he went on in it since"
                elif isinstance(x, Win) and x.exe in (*browsers(), browser()):
                    tabs = [t for t in s.tabs if t.window == x.id]
                    new = [t for t in tabs if not self._ours(t) and (t.id not in came or filled(t))]
                    if new or not tabs and came.get(x.id) != _own_title(x):
                        went = "he opened " + (f"{len(new)} tab{'s' * (len(new) != 1)}" if new else "something else") + " in it since"
                if went:
                    his.append(x.id)
                    lines.append(f"{label(x)} ({x.id}) stays open: {went}.")
                    continue
                inside = [x] if isinstance(x, Tab) else [t for t in s.tabs if t.window == x.id]
                loss = control_loss.lost(control_loss.Step("close", unsent=next(filter(None, map(self._holds, inside)), ""),
                                                           changed=self._changed_in(x, inside, came)))
                if loss is not None and loss.asks:
                    asks.append((x, loss))
            left = [i for i in ids if i not in his]
            if asks:                                 # nothing goes before he says so
                there = [x for x in (s.get(i) for i in left) if x is not None]
                line = f"Close {' and '.join(label(x, 36) for x in there[:4])}{' and more' * (len(there) > 4)}? In {label(asks[0][0], 36)}{asks[0][1].says}"
                keys = [(x.id, x.title if isinstance(x, Tab) else "") for x in there]
                return Done(False, " ".join(["Nothing is closed yet: he is asked first.", *lines]), ask=line, step=Step("B", line, easy="do"),
                            go=lambda cancel=None: self._guard(lambda: self._shut_same(keys, None), cancel))
            out = self._shut(left) if left else Done(False, "")
            return replace(out, ok=out.ok and not his, text=" ".join([*([out.text] if out.text else []), *lines]))
        return back

    def _which_file(self, name: str, folder: str, pick: str, new: bool = False):
        """The one file he means: (what shows it already, "", what to say of the others) or
        (None, its path, what to say of the others that fit). His very words as a whole name win, then the one that is
        open, then the newest. Choice when nothing tells two apart."""
        folder = self._files.get(folder.lower(), folder)
        there = [] if new or folder or pick != "best" else self._open_files(name)
        more = "; also open: " + ", ".join(f"{label(x)} ({x.id})" for x in there[1:4]) \
            if len(there) > 1 else ""
        if there and _says_file(name, _open_file(there[0])) == 2:
            return there[0], "", more
        hits = self.pc.find(name, folder, "file", pick)
        leaf = lambda h: PureWindowsPath(h["path"]).name
        # What is still on its way, and what only points at another file, not while there is a whole one.
        hits = [h for h in hits if PureWindowsPath(h["path"]).suffix.lower() not in _NOT_ITSELF] or hits
        say = lambda h: hidden(leaf(h))
        whole = [h for h in hits if pick == "best" and _says_file(name, leaf(h)) == 2]
        if there and not whole:
            return there[0], "", more
        where = f" in {folder}" if folder else ""
        if not hits:
            raise Problem(f'No file called "{name}"{where} was found.' if name else
                          f"No file was found{where}.")
        if pick != "best":
            return None, hits[0]["path"], ""
        top = hits[0].get("score") or 0
        # Which folder or drive it is in, and its age, move a score by less than this; files of
        # programs and games are further off.
        fit = whole or [h for h in hits if (h.get("score") or 0) >= top - 0.45 and
                        _says_file(name, leaf(h))]
        sure = bool(fit)
        fit = fit or [h for h in hits if (h.get("score") or 0) >= top - 0.05]
        leafs: dict[str, dict] = {}              # of copies with one name, the newest
        for h in sorted(fit, key=lambda h: h.get("mtime", 0), reverse=True):
            leafs.setdefault(leaf(h).lower(), h)
        best = list(leafs.values())
        if len(best) == 1:
            return None, best[0]["path"], ""
        if not sure or best[0].get("mtime", 0) == best[1].get("mtime", 0):
            raise Choice("Which one: " + ", ".join(map(say, best[:3])) +
                         (" or another one" if len(best) > 3 else "") + "?")
        rest = [say(h) for h in best[1:4]] if len(best) <= 4 else \
            [*map(say, best[1:3]), f"{len(best) - 3} more"]
        names = rest[0] + " is" if len(rest) == 1 else \
            ", ".join(rest[:-1]) + " and " + rest[-1] + " are"
        return None, best[0]["path"], f", the newest; {names} there too"

    def _open_files(self, name: str) -> list[Win | Tab]:
        """Windows and tabs that show a file these words name: whole names first, then the
        one he had in front last."""
        s = self._state
        fit = [(_says_file(name, _open_file(x)), x) for x in [*s.windows, *s.tabs] if _open_file(x)]
        at = s.looking_at()
        return [x for n, x in sorted((p for p in fit if p[0]), key=lambda p: (-p[0], p[1].id != at))]

    def _came(self, s: State, want: tuple, had: set, front0: str, taken: set = frozenset(),
              there: set = frozenset()):
        """The window / tab an open brought: a new one that fits its name, else the one that
        fits and is in front (or in `there`)."""
        kind, name, _, page = want
        things = [*s.tabs, *s.windows] if kind in ("site", "address") or page else \
            [*s.windows, *s.tabs]
        things = [x for x in things if x.id not in taken]
        fit = [x for x in things if self.pc.fits(kind, name, x) or _fits(name, x, kind)]
        new = [x for x in fit if x.id not in had]
        if new:
            return new[0]
        if kind == "address":
            new = [t for t in s.tabs if t.id not in had and t.id not in taken]
            return new[0] if new else None
        return next((x for x in fit if x.id in (s.showing, s.front)), None) or \
            next((x for x in fit if x.id in there), None)

    # ---- switch

    def _do_switch(self, a: dict, said) -> Done:
        s = self._state
        x = self._id(s, a.get("id"))
        back = s.looking_at()
        if x.id in (s.showing, s.front) and not (isinstance(x, Win) and x.minimized):
            return Done(True, f"{label(x)} ({x.id}) is already in front.", changed=[x.id])
        s = self._show(x)
        if not self._is_up(s, x.id):
            now = s.get(s.looking_at())
            return Done(False, f"{label(x)} ({x.id}) did not come to the front. In front now: "
                               f"{label(now) + ' (' + now.id + ')' if now else 'nothing'}.")
        if control_doubt.points(said, _places):
            self._seen.add(x.id)
        return Done(True, f"{label(x)} ({x.id}) is in front.", changed=[x.id],
                    undo=lambda: self._go_back(back))

    @staticmethod
    def _is_up(s: State, id_: str) -> bool:
        return id_ in (s.showing, s.front)

    def _show(self, x: Win | Tab) -> State:
        why = self._act("show_tab", x) if isinstance(x, Tab) else self._act("bring", x)
        s = self._until(lambda s: self._is_up(s, x.id), SETTLE_S)
        if not s.tabs_ok and isinstance(x, Tab) and not self._is_up(s, x.id):
            t, got = s.get(x.id), self._one(x)   # the list is old: that one tab is asked
            if t is not None and got and got[0] == "showing" and t.window == s.front:
                t.showing, s.showing = True, t.id
        if why and not self._is_up(s, x.id):
            raise Problem(why)
        return s

    def front_again(self, id_: str, cancel=None) -> Done:
        """After an undo: what was in front before that order is in front again."""
        return self._guard(lambda: self._go_back(id_), cancel)

    def _go_back(self, id_: str) -> Done:
        x = self._look().get(id_)
        if x is None:
            return Done(False, "What was in front before is not open any more.")
        s = self._show(x)
        return Done(self._is_up(s, id_), f"{label(x)} ({id_}) is in front again.", changed=[id_])

    # ---- close

    def _as_he_spoke(self, said) -> tuple[State, list[str]]:
        """What was open and in front, and what was dealt with last, when he said it: "this"
        and "it" mean that, whatever Jarvis or he brought to the front since."""
        s, rec = self._state, getattr(said, "front0", None)
        if isinstance(rec, dict) and rec.get("ok"):      # taken as he began to speak
            w = next((w for w in s.windows if w.hwnd == rec.get("hwnd")), None)
            if w is not None:
                mine = [t for t in s.tabs if t.window == w.id]
                rid = tuple(rec.get("tab") or ())
                t = next((t for t in mine if rid and tuple(t.rid or ()) == rid), None) or \
                    next((t for t in mine if t.showing), None)
                s = replace(s, front=w.id, showing=t.id if t else "")
        # One order may have taken several steps: "it" is all of them, not only the last one.
        group = [i for i in getattr(said, "group", ()) or () if s.get(i) is not None]
        return s, group if self._last and set(self._last) <= set(group) else list(self._last)

    def _clear(self, s: State, x: Win | Tab, said, many: int) -> bool:
        """Is it plain that he means this one? Claude decided that he wants something closed;
        here only which one is checked, against both hearings of his words. False = ask."""
        if getattr(said, "unsure", False):
            return False
        then, last = getattr(said, "_when", None) or (s, self._last)
        was = then.get(x.id)
        if was is not None:                      # judged by what he saw; else it came since
            s, x = then, was
        hearings = [control_words.roman(h) for h in (str(said), str(getattr(said, "alt", "") or "")) if h.strip()]
        means = [self._means(s, x, h, said, many, last) for h in hearings]
        return any(means) and False not in means

    @staticmethod
    def _keeps(s: State, x: Win | Tab, words: str, last: list[str]) -> bool:
        """Did he say that this one stays: "don't close Word", "all Excel windows, not the budget"?
        A later "close ..." that names it as closely takes that back."""
        things, own, before = [*s.windows, *s.tabs], _plain(x.title), ""
        here, kept = x.id in (s.showing, s.front), 0         # 1 = by its app, 2 = by its title

        def by(text: str) -> int:
            if _left_out(x, text):
                return 2
            return 1 if _kind_said(x, text) and not any(
                _left_out(y, text) and _kind_said(y, text) for y in things) else 0
        for what, text in _spared(words):
            how, anyone = by(text), any(_named(y, text) or _left_out(y, text) for y in things)
            if what == "keep" and not anyone:
                if _THIS.search(text):
                    how = 2 if here else 0
                elif _ANYTHING.search(text):
                    how = 1
                elif before and (_IT.search(text) or not text):
                    how = by(before)             # "save Word but don't close it"
                elif _IT.search(text) or not text:
                    how = 2 if here or x.id in last else 0       # "don't close it"
            if what == "keep" and not (text and f"not {text.split()[0]}" in own):       # a "Do not disturb" page
                kept = max(kept, how)
            elif what == "close" and how >= kept:
                kept = 0
            if anyone:
                before = text
        return kept > 0

    def _kept(self, s: State, x: Win | Tab, said) -> bool:
        """The same, in either hearing of his words, by what he saw then."""
        if said is None:
            return False
        then, last = getattr(said, "_when", None) or (s, self._last)
        x = then.get(x.id) or x
        now = [h for h in (str(said), str(getattr(said, "alt", "") or "")) if h.strip()]
        request = str(getattr(said, "request", "") or "") if getattr(said, "asked", "") else ""
        return any(self._keeps(then, x, h, last) for h in now) or bool(request) and not any(
            _named(x, _plain(h)) for h in now) and self._keeps(then, x, request, last)

    def _means(self, s: State, x: Win | Tab, words: str, said, many: int,
               last: list[str]) -> bool | None:
        """True: these words mean x. False: they name another one. None: they don't say."""
        request = str(getattr(said, "request", "") or "")
        asked = str(getattr(said, "asked", "") or "")
        now = _plain(f"{request} {words}" if asked else words)
        here = x.id in (s.showing, s.front)
        chose = self._chose(s, x, words, asked) if asked and many == 1 else None
        if chose is False:
            return False
        # Never by the title of the one page that shows, and "this tab" is not all of it.
        x_is_browser = isinstance(x, Win) and x.exe in browsers()
        if x_is_browser and re.search(r"\btabs?\b", now) and not _EACH.search(now):
            return None
        same = self._alike(s, x)
        others = [y for y in (s.tabs if isinstance(x, Tab) else s.windows) if y.id != x.id]
        keep = " ".join(_plain(m) for m in _KEEP.findall(words.lower()))
        if keep:                                 # "all except this one"
            rest = _plain(_KEEP.sub(" ", words.lower()))
            if _THIS.search(keep) and here or _named(x, keep) and not _named(x, rest) or \
                    _title_said(x, keep) - _title_said(x, rest):
                return False
        if many == 1:                            # "the budget one, not the home": home is out
            no = " ".join(_plain(m) for m in _NOT.findall(words.lower()))
            if no and not _left_out(x, no):
                same = [y for y in same if y.id == x.id or not _left_out(y, no)]
                others = [y for y in others if not _left_out(y, no)]
        if _OTHER_N.search(now):                 # "the other two": those, or he is asked
            return x.id in self._other_ones(s, f"{request} {words}" if asked else words, said) or None
        mine = set() if x_is_browser else _title_said(x, now)
        if mine and not any(mine <= _title_said(y, now) for y in others):
            return True
        kind = _kind_said(x, now)
        if kind and len(same) == 1:
            return True
        places = _places(_plain(words))
        if _OTHER.search(now) and control_doubt.goes_on(said, [" ".join(set.union(*_names(x)))], self._shut_words) and \
                [i for i in getattr(said, "_dealt", self._dealt) if s.get(i) is not None] == [x.id]:
            return True                          # "dusra wala bhi": of what he dealt with, only this one is left
        if places:
            row = self._row(s, x, now, said, same, kind, last)
            if x.id in row:
                at = row.index(x.id)
                hit = at + 1 in places or at - len(row) in places
                return hit != bool(many > 1 and _NOT.search(words.lower()))
            if not _OTHER.search(now):
                return False
        if kind and here and many > 1 and len(same) > 1 and re.search(r"\bothers?\b", now) and \
                not _THIS.search(now):
            return False                         # "close the other Notepads": not the one in front
        just = x.id in last and len(last) <= max(1, many) and \
            (x.id not in self._opened or self._ours(x)) and not self._elsewhere(s, x, words)    # still what it was then
        if kind or mine:                         # one of several that fit what he named
            if many > 1 or here or just or _ALL.search(now):
                return True
        if _THIS.search(now) and here or just:
            return True
        if _IT.search(now) and here and not any(s.get(i) for i in last):
            return True
        if _ALL.search(now) and many > 1 and (
                x.id in last or isinstance(x, Tab) and re.search(r"\btabs?\b", now)):
            return True
        if _OTHER.search(now):
            return True if len(same) == 2 or many > 1 or \
                x.id in (getattr(said, "known", ()) or ()) else None
        return chose or many > 1 and x.id in self._counted(s, words, said, many) or None

    def _counted(self, s: State, words: str, said, many: int) -> set[str]:
        """He says how many ("teeno uda de", "both of them can go"): the things meant by it, when only one
        group has that number: those his last orders were about, one by one, or all there is of the kind he
        talks about. Empty when the number isn't the one of this step."""
        if getattr(said, "unsure", False):
            return set()
        if _OTHER_N.search(_plain(words)):
            got = self._other_ones(s, words, said)
            return got if len(got) == many else set()
        part = next((p for p in re.split(r"(?<=[,.;!?])\s", words) if _HOW_MANY.search(_plain(p))), "")
        m = _HOW_MANY.search(_plain(part))
        if not m or _HOW_MANY_N.get(m[1] or m[2]) != many or _SPARES_THEM.search(_plain(part)) or \
                "?" in part and not _CLOSES.search(_plain(part)):
            return set()
        dealt = [i for i in getattr(said, "_dealt", self._dealt) if s.get(i) is not None][-many:]
        if len(dealt) == many and len({type(s.get(i)) for i in dealt}) == 1:
            return set(dealt)
        before = " ".join(_plain(t) for t in (getattr(said, "texts", ()) or ())[-3:])
        kinds = {frozenset(y.id for y in self._alike(s, x)) for x in [*s.tabs, *s.windows] if _kind_said(x, before)}
        fit = [k for k in kinds if len(k) == many]
        return set(fit[0]) if len(fit) == 1 else set()

    def _other_ones(self, s: State, words: str, said) -> set[str]:
        """"Close the other two", after three were shown: the two that he didn't just deal with. A group is
        what his last orders were about, or all there is of a kind he talks about; it counts only when it
        is one bigger than his number and holds the thing he dealt with last (that one may be gone by now).
        Two groups that say different things, or him looking at another one by now: empty, he is asked."""
        piece = next((p for p in map(_plain, re.split(r"[,.;:!]|\b(?:and|aur|then|phir)\b", words, flags=re.I))
                      if _OTHER_N.search(p)), "")
        m, then = _OTHER_N.search(piece), (getattr(said, "_when", None) or (s, ()))[0]
        if m is None or _SPARES_THEM.search(piece) or not _CLOSES.search(piece) and control_meant.only_asks(words):
            return set()
        n = _HOW_MANY_N.get(m[1] or m[2]) or _COUNT.get(m[1] or m[2]) or 0
        dealt = list(getattr(said, "_dealt", self._dealt))
        if not dealt or not n:
            return set()
        last = dealt[-1]
        gone = then.get(last) is None
        if not gone and last not in (then.showing, then.front):
            return set()
        row = [i for i in dealt[:-1] if then.get(i) is not None and i[0] == last[0]]
        said_before = " ".join([_plain(words), *(_plain(t) for t in (getattr(said, "texts", ()) or ())[-3:])])
        kinds = [{y.id for y in self._alike(then, x)} for x in [*then.tabs, *then.windows]
                 if x.id[0] == last[0] and _kind_said(x, said_before)]
        found = {frozenset(g - {last}) for g in ([set(row)] if len(row) == n else []) + [
            k for k in kinds if gone or last in k] if len(g - {last}) == n}
        return set(next(iter(found))) if len(found) == 1 else set()

    def _chose(self, s: State, x: Win | Tab, words: str, asked: str) -> bool | None:
        """Jarvis asked "which one?" and these words are his answer. None: x was not in that question. True:
        his choice, however he puts it ("the one with the goods"). False: they name another one of them, ask
        something back, or have a no that is not about the others ("factory wali nahi")."""
        row = self._asked_row(s, asked)
        if len(row) < 2 or x.id not in row:
            return None
        now = _plain(words)
        no = re.search(r"\b(?:not|nahi|nahin)\b", now)
        rest = re.sub(r"\bnot (?=\w)|(?<=\w) (?:nahi|nahin)\b", " ", now, count=1)
        if control_meant.only_asks(words) or not rest.split() or \
                set(control_words.in_full(rest)) & control_words.NOES:
            return False                         # "neither", "leave them", "wait"
        mine = _title_said(x, now)
        if any(_title_said(y, now) - mine for i in row if i != x.id and (y := s.get(i)) is not None):
            return bool(no) and not mine
        return not (no and mine)

    @staticmethod
    def _alike(s: State, x: Win | Tab) -> list:
        """The things of its kind, as listed: tabs of the same site, windows of the same app."""
        return [t for t in s.tabs if t.site_name == x.site_name and (x.site_name or t.id == x.id)] \
            if isinstance(x, Tab) else sorted((w for w in s.windows if (w.exe, w.app) ==
                                               (x.exe, x.app)), key=lambda w: w.nth)

    def _row(self, s: State, x: Win | Tab, now: str, said, same: list, kind: bool,
             last: list[str]) -> list[str]:
        """The row in which "the second one" counts, as ids in order."""
        tab = isinstance(x, Tab)
        in_window = tab and re.search(r"\bwindow\b", now)
        if in_window:
            same = [t for t in same if t.window == x.window]
        if x.id in s.opened and re.search(r"\b(?:you|opened|khol\w*)\b", now):
            return [i for i in s.opened if isinstance(s.get(i), type(x))]
        if kind:
            return [y.id for y in same]
        asked = self._asked_row(s, str(getattr(said, "asked", "") or ""))
        if x.id in asked:
            return asked
        if tab and re.search(r"\btabs?\b", now) or in_window:
            front = s.front if not in_window and any(t.window == s.front for t in s.tabs) else x.window
            return [t.id for t in s.tabs if t.window == front]
        before = [_plain(t) for t in (getattr(said, "texts", ()) or ())][-3:]
        if len(same) > 1 and any(_kind_said(x, t) for t in before):
            return [y.id for y in same]
        if x.id in last and len(last) > 1:
            return list(last)
        if tab:
            return [t.id for t in s.tabs if t.window == x.window]
        side = {"left": 0, "right": 2}
        return [y.id for y in (same if len(same) > 1 else
                               sorted(s.windows, key=lambda w: (w.screen or 0, side.get(w.side, 1))))]

    @staticmethod
    def _asked_row(s: State, asked: str) -> list[str]:
        """The things Jarvis's own question named, in its order."""
        words = _plain(asked).split()
        if not words:
            return []
        names = {x.id: set.union(*_names(x)) | {x.id} for x in [*s.tabs, *s.windows]}
        at = {}
        for i, own in names.items():
            spots = [words.index(w) for w in own if w in words and
                     sum(w in n for n in names.values()) == 1]
            if spots:
                at[i] = min(spots)
        return sorted(at, key=at.get)

    def _ours(self, x: Win | Tab) -> bool:
        """This session opened it and it is still the same thing."""
        was = self._opened.get(x.id)
        return was is not None and was == (x.site_name if isinstance(x, Tab) else x.app)

    def _free(self, s: State, x: Win | Tab, said, many: int) -> bool:
        """Jarvis opened it and may close it: for this very order, or at words that speak of closing and name no
        other one ("close these two", "close all you opened"). "Close YouTube" is no word for the page of a form."""
        if not self._ours(x):
            return False
        if self._for.get(x.id, "") in {str(said), str(getattr(said, "request", "") or said)}:
            return True
        then, last = getattr(said, "_when", None) or (s, self._last)
        hearings = [control_words.roman(h) for h in (str(said), str(getattr(said, "alt", "") or "")) if h.strip()]
        means = [self._means(then, then.get(x.id) or x, h, said, many, last) for h in hearings]
        back = _BACK.search(" ".join(hearings).lower()) is not None
        if not back and control_doubt.closing(said, [" ".join(set.union(*_names(x)))], self._shut_words):
            return False                         # nothing in his words speaks of closing
        if True in means or not hearings:
            return True
        return False not in means and (back or not any(self._elsewhere(then, x, h) for h in hearings))

    @staticmethod
    def _elsewhere(s: State, x: Win | Tab, words: str) -> bool:
        """He names another open thing by its app or site, not this one, and points at nothing ("close youtube").
        What he keeps ("all but youtube") is no such name."""
        now = _plain(" ".join(_KEEP.sub(" ", t) for what, t in _spared(words.lower()) if what != "keep"))
        return not _named(x, now) and not control_doubt.points_at(now) and any(
            _kind_said(y, now) for y in [*s.tabs, *s.windows] if y.id != x.id)

    def _opened_by_us(self, ids) -> None:
        """The keys that opened these were Jarvis's own."""
        got = self.pc.last_input() if ids else None
        for i in ids:
            if got is not None and got[1]:
                self._came_at[i] = max(got[0], self._came_at.get(i, got[0]))
        things = [x for x in map(self._state.get, ids) if isinstance(x, Win) or x is not None and x.showing]
        if not things:
            return
        if getattr(self.pc, "sync", False):
            self._note_inside(things)
        else:
            threading.Thread(target=self._note_inside, args=(things, 6), daemon=True, name="control-world-opened").start()

    def _note_inside(self, things: list, times: int = 1) -> None:
        """What is in them before he does anything there. A page goes on loading, so it is read a few times. A moved
        mouse can't be told from a key: once it was 2 seconds there, text that comes with an input counts as his."""
        for n in range(times):
            if n:
                self.pc.sleep(0.7)
            again = []
            for x in things:
                got, old = self.pc.inside(x, False), self._was_in.get(x.id)
                if got is None:
                    again.append(x)
                    continue
                if self._touched(x) and self.pc.clock() - self._came_at.get(x.id, 0.0) > 2:
                    got = {**got, "texts": old["texts"] if old else ()}
                self._was_in[x.id] = got
                if n < 2 or got != old:
                    again.append(x)
            things = again
            if not things:
                return

    def _changed_in(self, x: Win | Tab, inside: list, came: dict[str, str]) -> str:
        """What he would lose if this, which Jarvis opened, is closed; "" = nothing. The mouse alone is nothing."""
        web = isinstance(x, Tab) or x.exe in (*browsers(), browser())
        if any(re.match(r"[*\u25cf]", _own_title(y) if isinstance(y, Win) else y.title or "") for y in [x, *inside]) or \
                isinstance(x, Win) and (_own_title(x).endswith("*") or self.pc.asking(x)):
            return "it has changes that aren't saved"
        if web and self.pc.downloading(self._came_at.get(x.id, 0.0)):
            return "a download from it may still be running"
        if not self._touched(x):
            return ""
        for y in inside or [x]:
            if isinstance(y, Tab) and not y.showing:     # only a page that shows can be read; closing shows it too
                try:
                    y = self._show(y).get(y.id) or y
                except Problem:
                    return UNREAD
            now, was = self.pc.inside(y), self._was_in.get(y.id) or self._was_in.get(x.id)
            if now is None or now.get("blind"):
                return UNREAD
            if now["address"] != was["address"] if was else came.get(y.id) != (
                    _own_title(y) if isinstance(y, Win) else y.title or ""):
                return "it shows something else than what I opened"
            if Counter(now["texts"]) - Counter(was["texts"] if was else ()):
                return "there is text in it that wasn't there when I opened it, and it would be lost"
        return ""

    def _touched(self, x: Win | Tab) -> bool:
        """A key, a click or the mouse since this came up? Also when nobody can tell."""
        got, came = self.pc.last_input(), self._came_at.get(x.id)
        return got is None or came is None or got[0] > came

    def typed(self, hwnd: int, text: str, held) -> None:
        """The hands put this in a box of the page that shows in this window. held() -> does it still stand there?"""
        s = self._state
        w = next((w for w in s.windows if w.hwnd == hwnd), None)
        t = next((t for t in s.tabs if w is not None and t.window == w.id and t.showing), None)
        if t is not None and text:
            self._typed[t.id] = (t.title, text, held)

    def _holds(self, x: Win | Tab) -> str:
        """What was typed on this page and not sent, or "". Another title: the page went on, with it. A page that
        shows is looked at; of one behind others nobody knows, so it counts as held."""
        title, text, held = self._typed.get(x.id, ("", "", None))
        if not isinstance(x, Tab) or not text or x.title != title:
            return ""
        if x.showing:
            try:
                if not held():                   # sent, or taken out again
                    self._typed.pop(x.id, None)
                    return ""
            except Exception as e:
                log.info("control world: a box could not be read: %s", _where(e))
        return text

    def _do_close(self, a: dict, said) -> Done:
        s = self._state
        ids = list(dict.fromkeys(str(i) for i in a.get("ids") or []))[:MAX_IDS]
        if not ids:
            raise Problem("Close what? No id was given.")
        things, lines = [], []
        for i in ids:
            try:
                x = self._id(s, i)
            except Problem as e:
                lines.append(str(e))
                continue
            if x not in things:
                things.append(x)
        if len(things) == 1:
            things = [self._tab_said(s, things[0], said)]
        wins = [x for x in things if isinstance(x, Win)]
        tabs = [x for x in things if isinstance(x, Tab) and x.window not in {w.id for w in wins}]
        for w in list(wins):
            no = self.pc.refusal(w)
            if no:
                wins.remove(w)
                lines.append(f"{label(w)} ({w.id}): {no}")
        for w in [w for w in s.windows if w.exe == browser() and w not in wins]:
            mine = [t for t in s.tabs if t.window == w.id]
            if len(mine) > 1 and all(t in tabs for t in mine):
                wins.append(w)                   # every tab of it: that is the whole browser
                tabs = [t for t in tabs if t not in mine]
        todo = [*wins, *tabs]
        if not todo:
            return Done(False, " ".join(lines) or "Nothing was closed.")
        if len(todo) == 1 and (which := self._which_other(s, todo[0], said)):
            return Done(False, which, ask=which, need="choice")
        why, easy = self._must_ask(s, wins, tabs, said)
        if said is not None and not control_doubt.closing(said, [" ".join(set.union(*_names(x))) for x in todo], self._shut_words):
            self._shut_words = tuple(str(h) for h in (said, getattr(said, "alt", "")) if h)       # "paint too" goes on from it
        self._last = [x.id for x in todo]        # "it" from now on, whatever comes of it
        if why:
            keys = [(x.id, x.title if isinstance(x, Tab) else "") for x in todo]
            return Done(False, " ".join([*lines, "Nothing is closed yet: he has to allow it first."]),
                        ask=why, go=lambda cancel=None: self._guard(lambda: self._shut_same(keys, said), cancel),
                        step=replace(self._close_step(s, why, wins, tabs, said), easy=easy, must=not easy))
        out = self._shut([x.id for x in todo], said)
        if lines:
            out.ok = False
            out.text = " ".join([out.text, *lines])
        return out

    def _which_other(self, s: State, x: Win | Tab, said) -> str:
        """"Shut the other one" while several others are open, and nothing says which: the question. "": it is clear."""
        words = [_plain(control_words.roman(str(h)).lower()) for h in (said, getattr(said, "alt", "")) if h]
        if not words or getattr(said, "goes_on", False) or self._ours(x) and self._for.get(x.id) == str(said) or \
                not all(_ONE_OTHER.search(w) and not _named(x, w) for w in words) or self._clear(s, x, said, 1):
            return ""
        then, row = (getattr(said, "_when", None) or (s,))[0], s.tabs if isinstance(x, Tab) else s.windows
        rest = [y for y in row if y.id not in (then.front, then.showing) and (
            y.window == x.window if isinstance(x, Tab) else not self.pc.refusal(y))]
        names = list(dict.fromkeys(label(y, 36) for y in rest))
        return f"Which one shall I close: {', '.join(names[:3])}{' or another one' if len(names) > 3 else ''}?" if len(rest) > 1 else ""

    def _tab_said(self, s: State, x: Win | Tab, said) -> Win | Tab:
        """Brave's window was chosen, yet one hearing of his words says "tab" ("Close this app." / "Close this tab.",
        23 Dec 2026): the tab that shows is closed, which loses less and can come back. Never all of Brave."""
        def one_tab(h: str) -> bool:
            now = _plain(control_words.roman(h))
            return bool(re.search(r"\btab\b", now)) and not re.search(r"\bwindows?\b", now) and not any(
                p.search(now) for p in (_EACH, _NOT, _KEEP))
        if not isinstance(x, Win) or x.exe != browser() or not any(
                one_tab(str(h)) for h in (said, getattr(said, "alt", "")) if h):
            return x
        if not s.tabs_ok:
            raise Problem(f"He said tab, not all of {called()}, and {called()}'s tabs could not be read just now: look_again, "
                          "then give the tab's id.")
        t = next((t for t in s.tabs if t.window == x.id and t.showing), None)
        if t is None or not self._clear(s, t, said, 1):
            raise Problem(f"He said tab, not all of {called()}: give the id of the tab he means, or ask him which one.")
        return t

    def _close_step(self, s: State, why: str, wins: list[Win], tabs: list[Tab], said) -> Step:
        """What these are called, so that an "allowed" in the order can count: each by its app or
        site, and by its title when there are more of that kind; or all there is, when he says so."""
        def names(x) -> tuple:
            # The title of a browser is only one tab of it.
            whole = isinstance(x, Win) and (x.exe == browser() or x.exe in browsers())
            own = (x.site_name,) if isinstance(x, Tab) else (x.app, *(["browser"] if whole else []))
            title = "" if whole else x.title if isinstance(x, Tab) else _own_title(x)
            alone = len(self._alike(s, x)) == 1
            return tuple(dict.fromkeys(n for n in (*(own if alone else ()), title) if n))
        todo = [*wins, *tabs]
        now = _plain(str(said))
        if _EVERY.fullmatch(now):
            shut = {w.id for w in wins}
            if re.search(r"\btabs?\b", now):     # every tab, and no window but the browser's
                all_of_it = s.tabs_ok and s.tabs and all(w.exe == browser() for w in wins) and \
                    {t.id for t in s.tabs if t.window not in shut} <= {t.id for t in tabs}
            else:
                all_of_it = {w.id for w in s.windows if not self.pc.refusal(w)} <= shut
            if all_of_it:
                return Step("B", why, targets=("all",), whole=True)
        if _NOT.search(now) or any(self._kept(s, x, said) for x in todo):
            return Step("B", why)
        ids = {x.id for x in todo}
        return Step("B", why, targets=tuple(names(x) for x in todo), among=tuple(
            x.title for x in [*s.windows, *s.tabs] if x.id not in ids and x.title))

    def _loses(self, tabs: list[Tab], things: list, said) -> str:
        """The question when text of his in one of these tabs goes with them, or ""."""
        lost = [t for t in tabs if self._holds(t)]
        loss = control_loss.lost(control_loss.Step("close", unsent=self._holds(lost[0]), his=(
            str(said), str(getattr(said, "alt", "") or "")))) if lost else None
        return "" if loss is None or not loss.asks else \
            f"Close {' and '.join(label(x, 36) for x in (things or lost)[:3])}? In {label(lost[0], 36)}{loss.says}"

    def close_for(self, confirm, cancel=None) -> Done:
        """A closing that an older part of Jarvis does (a step of a routine that he allowed): the same loss rule,
        before it and after it. What it closes isn't known, or not seen here: every tab counts."""
        def go():
            s, named = self._look(), confirm.closes
            wins = [w for w in s.windows if (w.hwnd, "") in named]
            tabs = [t for t in s.tabs if (t.hwnd, t.title) in named or (t.hwnd, t.name) in named]
            known = bool(named) and {h for h, _ in named} <= {x.hwnd for x in [*wins, *tabs]}
            loses = self._loses([t for t in s.tabs if not known or t in tabs or t.hwnd in {w.hwnd for w in wins}], [*wins, *tabs], "")
            if loses:
                return Done(False, "Nothing is closed yet.", ask=loses, go=confirm.resume)
            busy = {w.id for w in wins if self.pc.asking(w)}
            got = confirm.resume()
            if not isinstance(got, (str, type(None))):
                return Done(False, "", ask=str(getattr(got, "text", "") or getattr(got, "question", "")), need="choice")
            s = self._look()
            left = [w for w in wins if s.get(w.id) is not None and w.id not in busy]
            return Done(not left, str(got or "Closed."), ask=self._unsaved(left, len(wins) - len(left)), need="choice")
        return self._guard(go, cancel)

    def gone(self, closes: tuple) -> bool:
        """Is none of what Confirm.closes names open any more? When it names nothing, nobody can tell."""
        s = self._look()
        return bool(closes) and not any((w.hwnd, "") in closes for w in s.windows) and not any(
            {(t.hwnd, t.title), (t.hwnd, t.name)} & set(closes) for t in s.tabs)

    def _must_ask(self, s: State, wins: list[Win], tabs: list[Tab], said) -> tuple[str, str]:
        """The one question to ask before closing these, or "", and "close" when a plain yes is enough for it: it
        only asks whether he ordered this at all, and what goes can be opened again."""
        shut = {w.id for w in wins}
        lost = [t for t in s.tabs if (t in tabs or t.window in shut) and self._holds(t)]
        loses = self._loses(lost, [*wins, *tabs], said)
        if loses:
            return loses, ""
        many = len(wins) + len(tabs)
        kept = [x for x in [*wins, *tabs] if self._kept(s, x, said)]     # also what Jarvis opened
        said_not = bool(kept)                    # he told it to leave that one open
        his = [x for x in [*wins, *tabs] if x in kept or not self._free(s, x, said, many)]
        easy = ""
        if his and not kept and control_doubt.closing(said, [" ".join(set.union(*_names(x))) for x in [*wins, *tabs]], self._shut_words):
            kept, easy = his, "close"            # did he order this at all, and of so many?
        if len(tabs) == 1 and not wins and not kept and self._said_in_hindi(s, tabs[0], said):
            return "", ""                        # "mausam wala tab band karo": it can be opened again
        kept = kept or self._not_his(his, said)
        whole = []
        counted = many > 1 and not any(w.exe in (*browsers(), browser()) for w in wins) and any(
            {x.id for x in [*wins, *tabs]} == self._counted(s, control_words.roman(h), said, many)
            for h in (str(said), str(getattr(said, "alt", "") or "")) if h.strip())
        if his and not kept and (counted or self._all_named(s, wins, tabs, said)) and all(self._clear(s, x, said, many) for x in his):
            return "", ""                        # "close all Word windows": he said it himself
        for w in wins:
            if w.exe in browsers() and w in his and not self._clear(s, w, said, many):
                whole.append((w, 0))
            if w.exe == browser():
                mine = [t for t in s.tabs if t.window == w.id]
                if not s.tabs_ok or (len(mine) != 1 and not (mine and all(self._ours(t) for t in mine))):
                    whole.append((w, len(mine)))
        his_words = [_plain(h) for h in (str(said), str(getattr(said, "alt", "") or "")) if h.strip()]
        if control_tier.few() and not said_not and (not whole or not any(re.search(r"\btabs?\b", h) for h in his_words) and all(
                any(_named(w, h) for h in his_words) for w, _ in whole)):      # a whole browser only by its name
            return "", ""                        # tabs and windows open again, and unsaved work still asks (_loses, Windows)
        if not whole and not kept and len([w for w in wins if w in his]) < ASK_WINDOWS and \
                all(self._clear(s, x, said, many) for x in his):
            return "", ""
        parts = []
        counts = {w.id: n for w, n in whole}
        for x in [*wins, *tabs]:
            if x.id in counts:
                n = counts[x.id]
                parts.append(f"{app_name(x) if x.exe in browsers() or is_private(x) else called()} with all " + (
                    f"{n} tabs" if s.tabs_ok and n else "its tabs"))
            else:
                # Two of a like name: so much of it that he can tell them apart.
                same = [y for y in s.windows if y.id != x.id and label(y, 36) == label(x, 36)] if isinstance(x, Win) else ()
                parts.append(label(x, 90 if same else 36))
        if len(parts) > 6:
            parts = parts[:5] + [f"{many - 5} more"]
        listed = parts[0] if len(parts) == 1 else ", ".join(parts[:-1]) + " and " + parts[-1]
        return f"Close {listed}?" + self._not_saved(wins, many), "" if whole or lost or many > 3 else easy

    def _not_saved(self, wins: list[Win], many: int) -> str:
        """For the question: which of these documents hold work that isn't saved. "" when all are."""
        told = {w.id: getattr(self.pc, "unsaved", lambda w: False)(w) for w in wins[:12]}
        out = ""
        for state, one, more in ((True, "has unsaved work", "have unsaved work"), (None, "may have unsaved work", "may have unsaved work")):
            names = [app_name(w) if is_private(w) or not shown(w) else f"\"{short(shown(w), 60)}\"" for w in wins[:12] if told[w.id] is state]
            if names:
                out += f" {'It' if many == 1 else ' and '.join([', '.join(names[:-1]), names[-1]] if names[1:] else names)} " + (
                    more if names[1:] else one) + "."
        return out + (" I ask again before any of that is lost." if out else "")

    def _said_in_hindi(self, s: State, x: Tab, said) -> bool:
        """He orders one tab closed and tells in Hindi which: his words can't stand in its English title, so the one
        that was picked is taken, as long as they name no other thing that is open. Nothing of his is lost by it."""
        if getattr(said, "unsure", False) or str(getattr(said, "asked", "") or ""):
            return False
        then, last = getattr(said, "_when", None) or (s, self._last)
        for h in (control_words.roman(t) for t in (str(said), str(getattr(said, "alt", "") or "")) if t.strip()):
            now = _plain(h)
            tells = [w for w in now.split() if w not in _SOFT_WORDS and not _FILLS_HINDI.fullmatch(w)]
            if not _TELLS_HINDI.search(now) or not tells or _spared(h.lower()) and any(k == "keep" for k, _ in _spared(h.lower())) or \
                    self._means(then, then.get(x.id) or x, h, said, 1, last) is False or \
                    any(_named(y, now) for y in (*then.tabs, *then.windows) if y.id not in (x.id, x.window)):
                return False
        return True

    def _not_his(self, things: list, said) -> list:
        """Those the brain picked for "these two" or "it", of which he never spoke (control_doubt)."""
        then = (getattr(said, "_when", None) or (self._state, ()))[0]

        def named(x, words: str) -> bool:
            return _named(x, words) or isinstance(x, Win) and x.exe == browser() and any(
                _named(t, words) for t in then.tabs if t.window == x.id and t.showing)
        return control_doubt.picked(said, things, named, _places, {then.front, then.showing, *self._seen})

    def _all_named(self, s: State, wins: list[Win], tabs: list[Tab], said) -> bool:
        """Do his words order every one of these by the name of its app: "close all Word windows",
        "saare Excel band karo", "close the other Notepads"? Then a number of windows, or of tabs
        in a browser, is no reason to ask. Any word that isn't understood here is one."""
        if getattr(said, "unsure", False) or not wins:
            return False
        then, last = getattr(said, "_when", None) or (s, self._last)
        return any(self._orders_all(s, then, last, wins, tabs, h) for h in (
            str(said), str(getattr(said, "alt", "") or "")) if h.strip())

    def _orders_all(self, s: State, then: State, last: list[str], wins: list[Win], tabs: list[Tab],
                    words: str) -> bool:
        low = control_words.roman(words).lower().replace(chr(0x2019), "'")
        kept = " ".join(_plain(m) for m in _NOT.findall(low))
        rest = _SAVING.sub(" ", _plain(_NOT.sub(" ", low)))
        if not _CLOSES.search(rest):
            return False
        things = [*wins, *tabs]
        if not all(_kind_said(x, rest) for x in things) or kept and any(
                _title_said(x, kept) or x.id in (then.showing, then.front) and _THIS.search(kept) for x in things):
            return False
        names = {n for x in things for k in _names(x)[0] for n in (k, k + "s")}
        glued = rest
        for x in things:                         # "power point", "note pads"
            for k in _names(x)[0]:
                if len(k) >= 5:
                    glued = re.sub(r"\b" + r" ?".join(map(re.escape, k)) + r"s?\b", " ", glued)
        many = _HOW_MANY.search(rest)                # "paint, calculator, notepad, teeno band kar": as many as he names
        if many:
            if (_HOW_MANY_N.get(many[1] or many[2]) or 0) != len(things):
                return False
            glued = re.sub(rf"\b{many[1] or many[2]}\b", " ", glued)
        if set(glued.split()) - names - _ORDER_WORDS:
            return False
        each, other = _EACH.search(rest), re.search(r"\b(?:others?|rest|baa?ki|d[ou]o?sr[ei])\b", rest)
        front = {then.showing, then.front}
        for w in wins:
            same = self._alike(s, w)
            left = [y for y in same if y not in wins]
            spared = [y for y in left if kept and (
                _title_said(y, kept) or y.id in front and _THIS.search(kept))]
            if other and not kept:               # the one he looks at or was working with
                spared = [y for y in left if y.id in front] or [y for y in left if y.id in last]
                if len(left) != 1:
                    return False
            if len(spared) != len(left):
                return False                     # one stays open, and he didn't say so
            if not (each or other) and (w.exe == browser() or w.exe in browsers()):
                return False
        one_each = not tabs and all(len(self._alike(s, w)) == 1 for w in wins)     # each by its name
        return bool(each or other or one_each or _SEVERAL.search(rest) or
                    any(k + "s" in rest.split() for w in wins for k in _names(w)[0]))

    def _shut_same(self, keys: list[tuple[str, str]], said="") -> Done:
        """After his OK: only what is still the thing he was asked about."""
        s = self._look()
        ids, lines = [], []
        for id_, title in keys:
            x = s.get(id_)
            if x is None:
                was = self._ever.get(id_)
                lines.append(f"{label(was) if was else id_} was already closed.")
            elif isinstance(x, Tab) and x.title != title:
                lines.append(f"{id_} shows something else now ({label(x)}), so it stayed open.")
            else:
                ids.append(id_)
        if not ids:
            return Done(False, " ".join(lines))
        out = self._shut(ids, said)
        out.text = " ".join([out.text, *lines])
        return out

    def _shut(self, ids: list[str], said=None) -> Done:
        """Close them the normal way, look, and say what is true. said: his order; what stays open
        with unsaved work is then asked in one question. None: an undo, which asks nothing."""
        s = self._look()
        looking, front = s.showing, s.front
        things = [x for x in (s.get(i) for i in ids) if x is not None]
        for w in [x for x in things if isinstance(x, Win)]:
            no = self.pc.refusal(w)
            if no:
                return Done(False, f"{label(w)} ({w.id}): {no} Nothing was closed.")
        why: dict[str, str] = {}
        busy = {x.id for x in things if isinstance(x, Win) and self.pc.asking(x)}
        for x in things:                         # "terminate" counts before every single one
            self._closing[x.id] = ""
            try:
                if isinstance(x, Tab):
                    got = self._one(x) if x.old else ("there", x.title)
                    if got is None or got[0] != "gone" and got[1] != x.title:
                        why[x.id] = (f"{label(x)} ({x.id}) stayed open: its list was old and " +
                                     ("it couldn't be read again." if got is None else "it shows something else now."))
                        continue
                    why[x.id], self._closing[x.id] = ("", "") if got[0] == "gone" else self._act("close_tab", x)
                else:
                    for t in s.tabs:             # its tabs go with it, by us
                        if t.window == x.id:
                            self._closing.setdefault(t.id, "")
                    why[x.id] = self._act("close_window", x)
            except Halted:
                break
        tried = [x for x in things if x.id in why]
        start, unread = self.pc.clock(), {}

        def shut(s: State) -> bool:
            if not s.tabs_ok and not unread and self.pc.clock() - start >= 0.4:
                unread.update(self._drop_gone(s, [x for x in tried if isinstance(x, Tab)]))
            return not any(s.get(x.id) for x in tried)
        s = self._until(shut, CLOSE_WAIT_S)
        gone = [x for x in tried if s.get(x.id) is None]
        heard = list(s.slow.playing)
        if any(p.lower().startswith((x.site_name if isinstance(x, Tab) else x.app).lower() or "?")
               for x in gone for p in heard):    # its music goes from Windows' list a bit later
            s = self._until(lambda s: s.slow.playing != heard, 0.6, slow=True)
        left = [x for x in tried if s.get(x.id) is not None]
        for x in left:
            self._closing.pop(x.id, None)
        for i in [i for i in self._closing if s.get(i)]:
            self._closing.pop(i, None)
        s = self._look_again_at(looking, front, s) if any(isinstance(x, Tab) for x in tried) else s
        lines = []
        if gone:
            names = [f"{label(x)} ({x.id})" for x in gone]
            lines.append("Closed " + (", ".join(names[:-1]) + " and " + names[-1]
                                      if len(names) > 1 else names[0]) + ".")
        told = said is not None and _SAVES.search(f"{said} {getattr(said, 'alt', '')}")
        for x in left:
            lines.append(why[x.id] or (unread.get(x.id)) or (
                f"{label(x)} ({x.id}) is still open: it is probably asking whether to save. "
                "Nothing in it was lost; " + (
                    "he said what he wants, so answer that dialog now: switch to "
                    f"{x.id}, list its buttons with elements (without a window id) and press the one "
                    "he means." if told else "he decides there.") if isinstance(x, Win) else
                f"{label(x)} ({x.id}) is still open: the page may be asking something."))
        stopped = self._stopped()
        if stopped:
            lines.append(self._halt(len(gone), len(things), "closed", [
                f"{label(x)} ({x.id})" for x in things if x not in tried]))
        if not things:
            lines.append("Those are not open any more.")
        s.opened = list(self._opened)
        shut = [x.id for x in gone]
        ask = "" if said is None or stopped or _SAVES.search(f"{said} {getattr(said, 'alt', '')}") else \
            self._unsaved([x for x in left if isinstance(x, Win) and x.id not in busy and not why[x.id]],
                          len(gone))
        return Done(bool(gone) and not left and not stopped, " ".join(lines), ask=ask,
                    unsure=any(x.id in unread for x in left),
                    need="choice" if ask else "ok", closed=shut,
                    changed=[*shut, *(x.id for x in left if ask)], undo=(lambda: self._bring_back(shut)) if shut else None)

    def _one(self, t: Tab) -> tuple[str, str] | None:
        ask = getattr(self.pc, "tab_state", None)
        return ("there", t.title) if ask is None else ask(t)

    def _drop_gone(self, s: State, tabs: list[Tab]) -> dict[str, str]:
        """The tab list can't be read after a close: each one's own window says whether it went. What went leaves
        the list; -> id -> the line for one nobody can tell of."""
        unknown = {}
        for x in tabs:
            if s.get(x.id) is None:
                continue
            got = self._one(x)
            if got is None:
                unknown[x.id] = f"I can't read {called()}'s tabs now, so I don't know whether {label(x)} ({x.id}) closed."
            elif got[0] == "gone":
                s.tabs = [t for t in s.tabs if t.id != x.id]
                self._closed.append(Gone(x.id, x, self.pc.clock(), "jarvis", self._closing.pop(x.id, ""),
                                         x.id in self._opened))
        return unknown

    def _unsaved(self, left: list[Win], gone: int) -> str:
        """The one question about the windows that hold work he hasn't saved, by name, or "".
        Nothing in them is lost: closing without saving is a step of its own."""
        asks = [w for w in left if self.pc.asking(w) or re.match(r"[*\u25cf]", _own_title(w)) or
                _own_title(w).endswith("*")]
        if not asks:
            return ""
        def listed(ws: list[Win]) -> str:
            names = [label(w, 36) for w in ws]
            names = names if len(names) <= 6 else [*names[:5], f"{len(names) - 5} more"]
            return names[0] if len(names) == 1 else ", ".join(names[:-1]) + " and " + names[-1]
        many = len(asks) > 1
        behind = [w for w in left if w not in asks and w.exe in {a.exe for a in asks}]
        return (f"Closed {gone}. " if gone else "") + f"{listed(asks)} " + (
            "are" if many else "is") + " still open with unsaved work. Save " + (
            "them, or close them" if many else "it, or close it") + " without saving?" + (
            f" {listed(behind)} can only close after that." if behind else "")

    def _look_again_at(self, showing: str, front: str, s: State) -> State:
        """Closing tabs shows them one by one: end where he was looking."""
        want = s.get(showing) or s.get(front)
        if want is None or self._is_up(s, want.id) or self._stopped():
            return s
        try:
            return self._show(want)
        except Problem:
            return s

    # ---- reopen

    def _do_reopen(self, a: dict, said) -> Done:
        want = str(a.get("id") or "").strip()
        if want:
            g = next((g for g in self._closed if g.id == want), None)
            if g is None:
                x = self._state.get(want)
                if x is not None:
                    return Done(False, f"{label(x)} ({want}) is still open.")
                raise Problem(f"I know nothing closed with the id {want}." + self._closed_list())
        else:
            g = self._last_closed()
            if g is None:
                raise Problem("Nothing was closed that I know of.")
        return self._bring_back([g.id])

    def _last_closed(self) -> Gone | None:
        return next(reversed(alone(self._closed)), None)

    def _closed_list(self) -> str:
        if not self._closed:
            return ""
        return " Closed lately: " + ", ".join(f"{g.id} {label(g.what, 30)}"
                                              for g in reversed(alone(self._closed)[-5:])) + "."

    def _bring_back(self, ids: list[str]) -> Done:
        lines, opened, ok = [], [], True
        late = False                             # one may still come: he, or Claude, looks before it is asked for again
        unsure: list[str] = []                   # back, but not surely what we brought: never closed for that
        for n, i in enumerate(ids):
            g = next((g for g in self._closed if g.id == i), None)
            if g is None:
                ok = False
                lines.append(f"{i} is not in my list of closed things.")
                continue
            try:
                s0 = self._look_first()
            except Halted:
                break
            except Problem as e:
                ok = False
                lines.append(f"{label(g.what)} was not brought back. {e}")
                break
            had = {x.id for x in [*s0.windows, *s0.tabs]}
            newest = [c for c in self._closed if isinstance(c.what, Tab)][-1:] == [g]
            try:
                note = self._act("reopen", g.what, g.url, newest)
            except Halted:
                break
            except Problem as e:
                ok = False
                lines.append(str(e))
                continue
            tab = isinstance(g.what, Tab)

            def back(s: State):
                new = [x for x in (s.tabs if tab else s.windows) if x.id not in had]
                fit = [x for x in new if (x.site_name == g.what.site_name if tab else
                                          x.exe == g.what.exe)]
                return (fit or new or [None])[0]
            s, why, how = self._await(
                lambda s, waited: "proven" if back(s) else
                "unproven" if tab and waited >= UNPROVEN_S and not s.tabs_ok else "", OPEN_WAIT_S)
            self._log_wait(f"reopen tab={int(tab)}", s0, s, had, why, how)
            x = back(s)
            if x is None:
                ok, late = False, True
                lines.append(f"{label(g.what)} did not come back, or not yet" + (
                    "." if self._stopped() else ": look before asking again." if s.tabs_ok or not tab else
                    f", or {called()}'s tabs couldn't be read: look before asking again."))
                continue
            self._closed = [c for c in self._closed if c is not g]
            if tab and not self._surely_new(s0, s, [x.id]):
                unsure.append(x.id)
            else:
                if g.ours:
                    self._opened[x.id] = x.site_name if tab else x.app
                opened.append(x.id)
            lines.append(f"{label(x)} is back, now {x.id}." + (f" {note}" if note else ""))
            s.opened, s.closed = list(self._opened), list(self._closed)
        if self._stopped():
            ok = False
            lines.append(self._halt(len(opened) + len(unsure), len(ids), "brought back", [
                f"{label(g.what)} ({g.id})" for g in self._closed if g.id in ids]))
        return Done(ok, " ".join(lines), changed=[*opened, *unsure], opened=opened, unsure=late,
                    undo=self._way_back(self._state, opened) if opened else None)

    # ---- arrange

    def _do_arrange(self, a: dict, said, sure: bool = False) -> Done:
        s = self._state
        items = [i for i in a.get("items") or [] if isinstance(i, dict)]
        if not items:
            raise Problem("Move what? No id was given.")
        jobs = []
        for it in items[:8]:
            x = self._id(s, it.get("id"))
            if isinstance(x, Tab):
                w = s.get(x.window)
                if w is None:
                    raise Problem(f"I can't tell which window {x.id} is in.")
                if not x.showing:
                    self._show(x)
                x = w
            to = str(it.get("to") or "")
            screens = [m["number"] for m in self._slow.screens] or [1]
            n = it.get("screen")
            if to == "screen" and n not in screens:
                raise Problem(f"There is no screen {n}. Screens: {', '.join(map(str, screens))}.")
            if to == "other_screen":
                if len(screens) < 2:
                    raise Problem("There is only one screen.")
                cur = x.screen if x.screen in screens else screens[0]
                n, to = screens[(screens.index(cur) + 1) % len(screens)], "screen"
            if to in ("left", "right") and n is not None and n not in screens:
                n = None
            if (x.id, to) not in [(j[0].id, j[1]) for j in jobs]:
                jobs.append((x, to, n))
        away = [] if sure else self._not_his([x for x, to, _ in jobs if to == "minimise" and not self._ours(x)], said)
        if away:                                 # it would go out of his sight, and he never spoke of it
            why = f"Minimise {' and '.join(label(x, 36) for x in away)}?"
            return Done(False, "Nothing is moved yet: he is asked first.", ask=why, step=Step("B", why, easy="do"),
                        go=lambda cancel=None: self._guard(lambda: (self._look(), self._do_arrange(a, said, True))[1],
                                                           cancel))
        lines, done, was, ok = [], [], [], True
        for x, to, n in jobs:
            before = self.pc.placement(x)
            try:
                why = self._act("place", x, to, n)
            except Halted:
                break
            was.append((x, before))
            want = {"minimise": lambda w: w.minimized,
                    "screen": lambda w: w.screen == n and not w.minimized,
                    "full": lambda w: w.side == "full" and not w.minimized,
                    "restore": lambda w: not w.minimized and w.side != "full",
                    }.get(to, lambda w: w.side == to and not w.minimized)
            s = self._until(lambda s: (w := s.get(x.id)) is not None and want(w), SETTLE_S)
            w = s.get(x.id)
            if w is not None and want(w):
                done.append(x.id)
                where = {"minimise": "is minimised", "screen": f"is on screen {n}",
                         "full": "fills its screen", "restore": "is back to its normal size",
                         }.get(to, f"is on the {to} half")
                lines.append(f"{label(x)} ({x.id}) {where}.")
            else:
                ok = False
                lines.append(why or f"{label(x)} ({x.id}) did not move.")

        if self._stopped():
            ok = False
            lines.append(self._halt(len(done), len(jobs), "moved", [
                f"{label(x)} ({x.id})" for x, *_ in jobs[len(was):]]))

        def undo() -> Done:
            for n, (x, p) in enumerate(todo := was[::-1]):
                try:
                    self._act("put_back", x, p)
                except Halted:
                    return Done(False, self._halt(n, len(todo), "put back", [
                        f"{label(x)} ({x.id})" for x, _ in todo[n:]]), changed=done)
            self._look()
            return Done(True, "The windows are back where they were.", changed=done)
        return Done(ok, " ".join(lines), changed=done, undo=undo if done or was and self._stopped() else None)

    # ---- media and volume

    def _do_media(self, a: dict, said) -> Done:
        do = str(a.get("do") or "")
        what = str(a.get("what") or "").strip()
        if a.get("id"):
            x = self._id(self._state, a["id"])
            if not isinstance(x, Tab):
                what = what or x.app
            elif do == "play":
                self._show(x)
                self._act("play_tab", x)
                s = self._until(lambda s: (t := s.get(x.id)) is not None and t.playing, SETTLE_S * 3)
                t = s.get(x.id)
                return Done(bool(t and t.playing), f"{label(x)} ({x.id}) " +
                            ("plays." if t and t.playing else "is in front, but it makes no sound "
                             "yet."), changed=[x.id], undo=lambda: self._pause())
            else:
                what = what or x.site_name
        self._refresh_slow(now=True)
        before = (list(self._slow.playing), list(self._slow.paused))
        note = self._act("media", do, what, a.get("seconds"))
        if do not in ("play", "pause", "next", "previous"):
            return Done(not note, note or f"{do.replace('_', ' ')} done.")

        def good(s: State) -> bool:
            now = (s.slow.playing, s.slow.paused)
            if do == "pause":
                return len(now[0]) < len(before[0])
            if do == "play":
                return len(now[0]) > len(before[0])
            return now[0] != before[0]
        if note:                                 # a sentence is a reason it didn't
            return Done(False, note)
        s = self._until(good, SETTLE_S * 2, slow=True)
        plays = "; ".join(s.slow.playing) or "nothing"
        if not good(s):
            return Done(False, f"I pressed {do}, but nothing changed. Playing: {plays}.",
                        unsure=self._stopped())
        back = {"pause": "play", "play": "pause"}.get(do)
        return Done(True, {"pause": "Paused. ", "play": "Playing. "}.get(do, "Skipped. ") +
                    f"Playing now: {plays}.", undo=(lambda: self._again(back, what)) if back else None)

    def _again(self, do: str, what: str) -> Done:
        before = (len(self._slow.playing), len(self._slow.paused))
        note = self._act("media", do, what, None)
        if not note:                             # Windows tells of it a moment later
            self._until(lambda s: (len(s.slow.playing), len(s.slow.paused)) != before, SETTLE_S,
                        slow=True)
        return Done(not note, note or {"play": "Playing again.", "pause": "Paused again."}[do])

    def _pause(self) -> Done:
        return self._again("pause", "")

    def _do_play(self, a: dict, said) -> Done:
        q, where = str(a.get("query") or "").strip(), str(a.get("where") or "youtube")
        if not q:
            raise Problem("Play what? No name was given.")
        s0 = self._state
        had = {x.id for x in [*s0.windows, *s0.tabs]}
        before = list(self._slow.playing)
        note = self._act("play", q, where, bool(a.get("newest")))

        def new(s):
            return [x for x in [*s.tabs, *s.windows] if x.id not in had]

        s = self._until(lambda s: s.slow.playing and (s.slow.playing != before or new(s)),
                        OPEN_WAIT_S, slow=True)
        opened = [x.id for x in new(s) if isinstance(x, Tab) and x.site_name.lower().startswith(where[:7])
                  or isinstance(x, Win) and (where in x.app.lower() or x.exe == browser())]
        came, opened = opened, self._surely_new(s0, s, opened)
        for i in opened:
            x = s.get(i)
            self._opened[i] = x.site_name if isinstance(x, Tab) else x.app
        s.opened = list(self._opened)
        plays = "; ".join(s.slow.playing) or "nothing"
        ok = bool(s.slow.playing) and (s.slow.playing != before or bool(came)) and not note
        return Done(ok, (note + " " if note else "") + (f"Playing now: {plays}." if ok else
                    f"It has not started for sure. Playing: {plays}."),
                    changed=came, opened=opened, undo=self._pause if ok else None,
                    unsure=not ok and self._stopped())

    def _do_volume(self, a: dict, said) -> Done:
        app = str(a.get("app") or "").strip()
        mute, level, by = a.get("mute"), a.get("level"), a.get("by")
        if mute is not None and level is None and by is None:
            was = self._slow.muted
            self._act("mute", bool(mute))
            s = self._until(lambda s: s.slow.muted == bool(mute), SETTLE_S, slow=True)
            ok = s.slow.muted == bool(mute)
            return Done(ok, f"The sound is {'off' if s.slow.muted else 'on'}.",
                        undo=lambda: (self._act("mute", was), Done(True, "The sound is as before."))[1])
        if level is None and by is None:
            raise Problem("What volume? Give level or by.")
        try:
            level = None if level is None else max(0, min(100, int(level)))
            by = None if by is None else max(-100, min(100, int(by)))
        except (TypeError, ValueError):
            raise Problem("The volume must be a number from 0 to 100.") from None
        if level is None and by and (end := control_number.in_all([str(said), getattr(said, "alt", "") or ""])) is not None:
            level, by = max(0, min(100, int(end))), None
        if level is not None and not app:        # "ten more, fifty in all"
            stands = [] if self._slow.volume is None else [self._slow.volume]
            level = int(control_number.total([str(said), getattr(said, "alt", "") or ""], stands, level) or level)
        was, now = self._act("volume", level, by, app)
        self._refresh_slow(now=True)
        name = f"{app} volume" if app else "Volume"
        undo = None if was is None else \
            (lambda: (self._act("volume", was, None, app), Done(True, f"{name} is {was} again."))[1])
        if level is not None and abs(now - level) > 2:
            return Done(False, f"{name} is {now}, not {level}.", undo=undo)
        return Done(True, f"{name} is {now}" + (f" (was {was})." if was is not None else "."),
                    undo=undo)

    # ---- search, files

    def _do_search(self, a: dict, said) -> Done:
        q, site = str(a.get("query") or "").strip(), str(a.get("site") or "").strip()
        s = self._state
        if not q:
            raise Problem("Search for what? No words were given.")
        if site.lower() in ("this", "this site", "here", "current"):
            t = s.get(s.showing)
            if t is None:
                raise Problem(f"No {called()} tab is in front, so there is no site to search on.")
            site = t.site_name
            if not site:
                raise Problem("I don't know that site's own search page: use the page's search box.")
        from . import control_ask
        if self.asks is not None and control_ask.which(site):
            return self.asks.ask(q, site, "", said, getattr(self._mine, "cancel", None))
        had = {t.id for t in s.tabs}
        old = {t.id: t.title for t in s.tabs}
        empty = {i for i, title in old.items() if _BLANK.match(title or "")}
        started = self.pc.clock()
        name = self._act("search", q, site)

        def came(s: State):
            had.difference_update(_filled(s, empty))
            new = [t for t in s.tabs if t.id not in had]
            return (new or [t for t in s.tabs if t.id == s.showing and old.get(t.id) != t.title]
                    or [None])[0]
        before = s
        s, why, how = self._await(
            lambda s, waited: "proven" if came(s) else "unproven" if waited >= UNPROVEN_S and not s.tabs_ok else "",
            OPEN_WAIT_S)
        self._log_wait("search", before, s, had, why, how)
        t = came(s)
        if not (before.tabs_ok and s.tabs_ok) and not self._stopped():
            self.owner.add(started, self._orders[-1] if self._orders else "", self._fits_tab("", q), before)
        if t is None:
            unread = "" if s.tabs_ok else f" {called()}'s tabs couldn't be read, so look before asking again."
            return Done(False, f'I asked {name} for "{q}", but no results page is showing yet.{unread}',
                        unsure=self._stopped() or bool(unread))
        fresh = self._surely_new(before, s, [t.id], filled=_filled(s, empty)) if t.id not in had else []
        for i in fresh:
            self._opened[i] = t.site_name
            self._found[i] = t.title
        s.opened = list(self._opened)
        return Done(True, f'{name} results for "{q}" are in {t.id}.', changed=[t.id], opened=fresh,
                    undo=self._way_back(s, fresh) if fresh else None)

    def _do_find_files(self, a: dict, said) -> Done:
        """A search never hides what is there: another kind than asked for is shown with its kind, and when no name
        fits, the newest of the folder, so that "that thing that just finished" can be found."""
        from . import control_fetch
        name, folder = str(a.get("name") or "").strip(), str(a.get("folder") or "").strip()
        folder = self._files.get(folder.lower(), folder)
        kind, pick = str(a.get("kind") or "any"), str(a.get("pick") or "best")
        if not name and not folder:
            raise Problem("Which file? Give words of its name, or a folder.")
        if not name and pick == "best":
            pick = "newest"                      # nothing to go by: what came last is what he means most often
        hits, none = self.pc.find(name, folder, kind, pick), ""
        where = f" in {folder}" if folder else ""
        there = ", ".join(f"{x.id} {label(x)}" for x in self._open_files(name)[:4]) \
            if name and kind != "folder" else ""
        if not hits and there:
            return Done(True, f"Open already: {there}. No other file was found{where}.", untrusted=True)
        if not hits and kind not in ("any", "folder"):       # there, but of another kind than Claude thought
            hits = self.pc.find(name, folder, "any", pick)
            none = f"No {kind}{f' called "{name}"' if name else ''}{where}, but this is there" if hits else ""
        if not hits:
            none = f'Nothing called "{name}"{where} was found' if name else f"Nothing was found{where}"
            try:
                hits = self.pc.find("", folder or "Downloads", "any", "newest")[:5]
            except Problem:
                hits = []
            if not hits:
                return Done(False, f"{none}.")
            none += f". The newest in {folder or 'Downloads'}"
        lines, over = [], len(hits) - 6
        for h in hits[:6]:
            key = self._file_key(h["path"])
            more = [m for m in ("" if h.get("folder") else control_fetch.kind_of(h["path"]), h.get("size_text"), h.get("when")) if m]
            lines.append(f'{key} {"folder " if h.get("folder") else ""}"{h["path"]}"' +
                         (f" ({', '.join(more)})" if more else ""))
        return Done(True, (f"{none}: " if none else {"newest": "Newest first: ", "biggest": "Biggest first: "}.get(pick, "Found: "))
                    + "; ".join(lines) + (f"; and {over} more" if over > 0 else "") + (f". Open already: {there}" if there else ""), untrusted=True)

    # ---- timers, notes, marks, the whole list

    def _do_timer(self, a: dict, said) -> Done:
        do = str(a.get("do") or "")
        if do == "cancel":
            return self._timer_off(a, said)
        if do == "change":
            return self._timer_change(a, said)
        n0 = len(self.pc.timers())
        try:
            secs = int(round(float(a.get("minutes") or 0) * 60)) + int(a.get("seconds") or 0)
        except (TypeError, ValueError):
            raise Problem("How long should it be?") from None
        text, name, at = str(a.get("text") or ""), str(a.get("name") or ""), str(a.get("at") or "").strip()
        if do == "set" and at and not secs:      # "wake me at seven"
            do, text = "remind", text or name or "Alarm"
        words = self._timer_words(said)
        when, now = None, self.pc.now()
        if do == "remind" and text and at:
            when, why = control_timer.due(words, at, now, text, str(a.get("day") or ""), self._day_of(text))
            if why:
                return Done(False, "Not set yet: the day isn't clear.", ask=why, need="choice")
        elif do == "remind" and secs and not re.search(r"\b(?:minutes?|mins?|hours?|ghant\w+|minat)\b", control_timer._line(str(said))):
            days = control_timer.days(words[0], now.date(), text)[0]
            if len(days) == 1 and days[0] != (now + timedelta(seconds=secs)).date():
                return Done(False, f"Not set: he said {control_timer.day_text(days[0], now.date())}, and that is another day. "
                                   "Give the time as at, not as minutes.")
        ids0 = self.pc.timer_ids()
        if when is not None:
            note = self._act("remind_on", when, text)
        else:
            note = self._act("timer", do, secs, name, text, at, False)
        n1 = len(self.pc.timers())
        ok = n1 > n0
        new = [i for i in self.pc.timer_ids() if i not in ids0]
        for i in new:
            self._timers.pop(i, None)
            self._timers[i] = {"words": " ".join([*words, self._timer_gone(said)]), "text": text,
                               "day": when.date() if when is not None else None}
        self._look()
        if ok and do == "remind" and control_timer.REPEATS.search(control_timer._line(str(said))):
            note = f"{note} It rings once: I can't repeat it."
        if ok and n1 > 1:
            note = f"{note} Set now: {'; '.join(self.pc.timers())}."
        return Done(ok, note, undo=(lambda: Done(all([self._act("timer_drop", i) for i in new]),
                                                 "That timer is off again.")) if new else None)

    def _timer_change(self, a: dict, said) -> Done:
        """Another length, time or text for one that is there: the old one goes only when the new one runs."""
        there = [{**r, "words": self._timers.get(r["id"], {}).get("words", "")} for r in self.pc.timer_records()]
        new = {k: a[k] for k in ("minutes", "seconds", "at", "day", "text") if a.get(k)}
        if not there:
            if a.get("by") or not new or set(new) == {"text"}:
                return Done(False, "No timers running.")
            return self._do_timer({**new, "name": a.get("name"), "do": "remind" if "text" in new else "set"}, said)
        latest = next((i for i in reversed(self._timers) if any(r["id"] == i for r in there)), "")
        words = [str(said), *([said.alt] if getattr(said, "alt", "") else [])]
        which, why = control_timer.to_change(there, str(a.get("name") or "").strip(), words, latest)
        if why:
            return Done(False, why, ask="" if why.startswith("No ") else why, need="choice")
        r = next(x for x in self.pc.timer_records() if x["id"] == which["id"])
        if r.get("repeat"):                      # changed, it would ring once and the series would be gone
            return Done(False, f"Not changed: {r['label']} comes {r['repeat']}. Cancel it, then say the new one, "
                               "like \"remind me every day at 8 to ...\".")
        reminder, back = r["kind"] == "reminder", lambda: self._act("timer_put_back", [r])
        try:
            secs = float(a.get("minutes") or 0) * 60 + float(a.get("seconds") or 0)
            by = float(a.get("by") or 0) * 60
        except (TypeError, ValueError):
            raise Problem("How long should it be?") from None
        if secs and not new.get("at"):
            left = float(r.get("left", 0)) / 60
            stands = [float(r.get("seconds") or 0) / 60 or float(r.get("minutes") or 0), *({int(left), int(left) + 1} if left else ())]
            secs = 60 * (control_number.total(words, stands, secs / 60) or secs / 60)
        if by and not secs and not new.get("at") and (end := control_number.in_all(words)):
            secs = 60 * end                      # "five more, twenty in all"
        if by and not secs and not new.get("at"):
            secs = float(r.get("left", float(r.get("minutes") or 0) * 60)) + by
            if secs < 1:
                return Done(False, f"Not changed: {r['label']} has less than that left.")
        if not secs and not new.get("at") and not (reminder and new.get("text")):
            raise Problem("What should it be changed to?")
        self._act("timer_drop", r["id"])
        self._timer_off_by = (str(said), which["words"])         # "the pasta one" is still what he called it
        try:
            if secs or new.get("at"):
                got = self._do_timer({"do": "remind" if reminder else "set", "seconds": round(secs), "at": new.get("at", ""),
                                      "day": new.get("day", ""), "name": r.get("name") or "",
                                      "text": new.get("text") or r.get("text") or ""}, said)
            else:                                # only its words: the time it had stays
                self._act("timer_put_back", [{**r, "text": new["text"]}])
                got = Done(True, f"Reminder: {new['text']}.", undo=lambda: Done(bool(self._act("timer_drop", r["id"])), ""))
        except BaseException:
            self.pc.timer_put_back([r])
            raise
        if not got.ok or got.ask or got.undo is None:
            back()
            self._look()
            return got
        off = got.undo
        for i in list(self._timers)[-1:]:        # "two more" is no name of it: he calls it what he did
            self._timers[i]["words"] = which["words"]

        def undo() -> Done:
            ok = off().ok
            back()
            self._look()
            return Done(ok, f"Set again, with the time it had: {r['label']}.")
        self._look()
        note = got.text.split(" Set now:")[0]
        return Done(True, f"Changed {r['label']}. {note}", undo=undo)

    def timer_now(self, a: dict, said) -> Done:
        """The instant lane's timer (jarvis.timers' own words for it: op, seconds, at, name, text, all)."""
        do = str(a.get("op") or "")
        name = str(a.get("name") or (a.get("at") or "") * (do == "cancel"))
        return self.run("timer", {"do": do, "seconds": a.get("seconds") or 0, "name": name, "text": a.get("text") or "",
                                  "at": "" if do == "cancel" else a.get("at") or "", "all": bool(a.get("all"))}, said, None)

    @staticmethod
    def _timer_words(said) -> list[str]:
        """His words, in each hearing, then the order that they go on from."""
        return list(dict.fromkeys(str(w) for w in (said, getattr(said, "alt", ""), getattr(said, "request", "")) if str(w or "").strip()))

    def _timer_gone(self, said) -> str:
        """What the one was called that this order took off just now: "no, nine" after "eleven minutes for the pasta"."""
        was = self._timer_off_by
        return was[1] if was[0] == str(said) else ""

    def timers_back(self) -> str:
        """The ones just cancelled run again, with the time they had; what they are called, or ""."""
        ids = {r["id"] for r in self._timers_gone}
        self._act("timer_put_back", self._timers_gone)
        self._look()
        there = [r for r in self.pc.timer_records() if r["id"] in ids]
        return control_timer.listed(there) if there else ""

    def timers_off_again(self) -> None:
        for r in self._timers_gone:
            self._act("timer_drop", r["id"])
        self._look()

    def _day_of(self, text: str):
        """The day of a reminder of this talk with the same text: "make it 8" moves only its time."""
        mine = control_timer._words(text)
        return next((t["day"] for t in reversed(self._timers.values()) if t["day"] and mine and mine & control_timer._words(t["text"])), None)

    def _timer_off(self, a: dict, said) -> Done:
        """Cancel what he means, name it, and keep it so that it can be put back."""
        there = [{**r, "words": self._timers.get(r["id"], {}).get("words", "")} for r in self.pc.timer_records()]
        if not there:
            return Done(False, "No timers running.")
        latest = next((i for i in reversed(self._timers) if any(r["id"] == i for r in there)), "")
        words = [str(said), *([said.alt] if getattr(said, "alt", "") else [])]
        from .timers import stay_text
        for r in there:                          # "the daily reminder", "the repeating one" name it too
            if r.get("repeat"):
                r["words"] += f" {r['repeat']} repeating" + " daily" * (r["repeat"] == "every day")
        stay, every = control_timer.repeat_stays(there, str(a.get("name") or ""), words)
        there = [r for r in there if r not in stay]
        if every and control_timer.only_reminders(words):    # "all my reminders" is not the pasta timer
            there = [r for r in there if r.get("kind") == "reminder"]
        kept = stay_text(stay) if every or not there else ""
        if not there:
            return Done(False, f"Nothing was cancelled.{kept}")
        gone, why, yes = control_timer.meant(there, str(a.get("name") or "").strip(), bool(a.get("all")), words,
                                             str(getattr(said, "request", "") or ""), latest)
        ids = [r["id"] for r in gone]

        def go() -> Done:
            now = [r for r in self.pc.timer_records() if r["id"] in ids]
            if not now:
                return Done(True, "It is off already.")
            self._timer_off_by = (str(said), " ".join(r["words"] for r in gone))
            self._timers_gone = now
            for r in now:
                self._act("timer_drop", r["id"])
            left = [r for r in self.pc.timer_records() if r["id"] in ids]
            rest = self.pc.timers()
            self._look()

            def back() -> Done:
                self._act("timer_put_back", now)
                there = {r["id"] for r in self.pc.timer_records()}
                self._look()
                return Done(all(r["id"] in there for r in now), f"Set again, with the time they had: {control_timer.listed(now)}."
                            if len(now) > 1 else f"Set again, with the time it had: {now[0]['label']}.")
            off = [r for r in now if r not in left]
            return Done(not left, (f"Cancelled {control_timer.listed(off)}." if off else "Nothing was cancelled.") +
                        (f" Still set: {'; '.join(rest)}." if rest else "") + kept, undo=back if off else None)
        if not why:
            return go()
        if not yes:
            return Done(False, why, ask="" if why.startswith("No ") else why, need="choice")
        return Done(False, "Nothing is cancelled yet: he is asked first.", ask=why, step=Step("B", why, easy="do"),
                    go=lambda cancel=None: self._guard(go, cancel))

    def _do_note(self, a: dict, said) -> Done:
        text = str(a.get("text") or "").strip()
        if not text:
            raise Problem("What should the note say?")
        got, before, self._note = self.pc.note(text), self._note, text
        if a.get("corrects") is True and before and before != text:
            got += f" The one before it (\"{short(before, 60)}\") is still there too: I can't take a note out of Second Brain."
        return Done(True, got)

    def _do_mark(self, a: dict, said) -> Done:
        x = self._id(self._state, a.get("id"))
        name = short(str(a.get("name") or "") or label(x, 30), 40)
        self._marks[name] = x.id
        self._state.marks = dict(self._marks)
        return Done(True, f'I remember {label(x)} ({x.id}) as "{name}".', changed=[x.id],
                    undo=lambda: (self._marks.pop(name, None), Done(True, "Forgotten."))[1])

    def _do_list_open(self, a: dict, said) -> Done:
        s, word = self._state, _plain(a.get("word"))
        if not word:
            return Done(True, s._render(TITLE_MAX, None, 99), untrusted=True)
        hits = [x for x in [*s.windows, *s.tabs] if _named(x, word) or _fits(word, x)]
        lines = [s._tab_line(x, 80) if isinstance(x, Tab) else s._win_line(x, 80) for x in hits]
        return Done(True, "\n".join(lines) or f'Nothing open has "{word}" in its name. ' +
                    self._near(s, None), untrusted=True)
