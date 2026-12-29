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
from dataclasses import dataclass, field, replace
from functools import lru_cache

from . import sites, titlemask, whichbrowser
from .control_parts import Done, Step

log = logging.getLogger("jarvis.control_world")

BUDGET_S = 0.08            # the longest snapshot() waits for a read under way
FRESH_S = 0.3              # a read this young is not repeated
SLOW_EVERY_S = 1.0         # what plays, volume, screens: read again after this
CHANGED_WAIT_S = 1.0       # after a change of ours, snapshot() waits this long for a new look


# What the PC does that changes neither the volume nor what plays.
SILENT = frozenset("bring show_tab place put_back timer timer_drop timer_put_back remind_on".split())
RECENT_S = 2.0             # ... and what plays is read more often for this long
TITLE_MAX = 60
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


# A tab with nothing of his in it yet.
TIDY_S = 2.0           # after an order, before the tabs nobody needs go


_BLANK = re.compile(r"^\W*(?:new (?:private )?(?:tab|window)|start ?page|about:blank|brave|)\W*$", re.I)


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
        return titlemask.mask(text)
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
        dear = {self.showing, *self.before, *self.opened}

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


# ---- World -------------------------------------------------------------------------------------

class World:
    """The part (control_parts.Part), and snapshot() -> State. One per control mode session."""

    def __init__(self, app=None, pc=None):
        if pc is None:
            from .control_pc import PC
            pc = PC(app)
        self.pc = pc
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
        self._ready = threading.Event()
        self._reading = False
        self._read_lock = threading.Lock()
        self._opened: dict[str, str] = {}        # id -> its site / app when we opened it
        self._for: dict[str, str] = {}           # id -> the order it was opened for
        self._came_at: dict[str, float] = {}     # id -> when it was first seen; Jarvis's own keys to open it don't count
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
        self._tabs_at, self._acted_at = -1e9, -1e9     # when the list we hold was read; when we last did something
        self._list_titles: dict[int, str] = {}   # window -> its title when that list was read
        self._read_logged = -1e9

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
            self.begin()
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
        """The PC does something: what was read before it is old, also when it fails."""
        try:
            return getattr(self.pc, name)(*args)
        finally:
            self._changed(name not in ("volume", "mute"), name not in SILENT)

    def forget(self) -> None:
        """A step was done: a new look starts now."""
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

    def _refresh_slow(self) -> None:
        since = self.pc.clock() - self._slow_at
        recent = self.pc.clock() - self._changed_at < RECENT_S and since > FRESH_S
        if getattr(self.pc, "sync", False) or recent or self._slow_got < self._slow_need:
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
        at = s.looking_at()
        if at and (not self._trail or self._trail[-1] != at):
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
        sig = (tuple((w.id, w.title, w.screen, w.minimized, w.front, w.side) for w in s.windows),
               tuple((t.id, t.title, t.showing, t.playing, t.place) for t in tabs))
        s.version = old.version + (sig != self._sig)
        self._sig = sig
        self._state = s
        return s


    # ---- open


    def _ours(self, x: Win | Tab) -> bool:
        """This session opened it and it is still the same thing."""
        was = self._opened.get(x.id)
        return was is not None and was == (x.site_name if isinstance(x, Tab) else x.app)

    def tidy(self) -> list[str]:
        """After an order: what it opened long ago and nobody needs goes, in the background. Never while a step runs
        and never by a way that takes the keyboard: a tab that can't be closed quietly stays."""
        from . import control_ask, control_tidy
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
                t.showing or t.playing or
                kind == control_tidy.START and t.id in self._his_hand))      # his question may stand there, not sent
        gone = []
        for i in control_tidy.done_with(facts):
            t = s.get(i)
            if len([x for x in s.tabs if x.window == t.window]) < 2:
                break
            if t.old and self.pc.tab_state(t) != ("there", t.title):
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


    # ---- close


    def close_for(self, confirm, cancel=None) -> Done:
        """A closing step of a routine that he allowed. A window that stays open with unsaved work is asked about."""
        if cancel is not None and cancel.is_set():
            return Done(False, STOPPED)
        wins = [w for w in self._look().windows if (w.hwnd, "") in confirm.closes]
        busy = {w.id for w in wins if self.pc.asking(w)}
        got = confirm.resume()
        if not isinstance(got, (str, type(None))):
            return Done(False, "", ask=str(getattr(got, "text", "") or getattr(got, "question", "")), need="choice")
        self._changed()
        s = self._look()
        left = [w for w in wins if s.get(w.id) is not None and w.id not in busy]
        return Done(not left, str(got or "Closed."), ask=self._unsaved(left, len(wins) - len(left)), need="choice")

    def gone(self, closes: tuple) -> bool:
        """Is none of what Confirm.closes names open any more? When it names nothing, nobody can tell."""
        s = self._look()
        return bool(closes) and not any((w.hwnd, "") in closes for w in s.windows) and not any(
            {(t.hwnd, t.title), (t.hwnd, t.name)} & set(closes) for t in s.tabs)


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


