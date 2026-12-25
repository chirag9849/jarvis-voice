"""Control mode's hands: act inside the page or app in front (design note, part D).

Claude names a thing by the id jarvis/control_see.py gave it (e7); this module does one action
on it and says what truly changed. Nothing here decides what he meant.

One action, in this order (Hands._act):
  1. The stop word and corrections (cancel), and his own mouse and keyboard: while he uses the
     PC nothing is done; after BUSY_S of that it gives up. He always wins.
  2. The control is read again, live: gone, disabled, or another name or kind than Claude saw
     ("Archive" became "Delete") = not touched.
  3. Which kind of step it is NOW (jarvis/control_kinds.py; owner's message 334, full access):
     A, ordinary or easy to take back: done at once.
     B, it reaches other people, money or safety, or can't be taken back: nothing is done; Done
        has a Step with one line that says exactly what will happen, read from the live page,
        and a fingerprint of it. go() does that one step, once, and only if all of it is still
        the same; else it asks anew.
     C, a password, a code, a card number, a CAPTCHA: the cursor goes to the box and he does it.
     A flat no is left for what can't be done: gone, covered, greyed out, no text box.
  4. The control's own accessibility action (Invoke, Value, Toggle, Select, RangeValue): it
     doesn't move his mouse and doesn't need the window in front. A real click only when the
     control has none, only while the point still belongs to it, and the cursor goes back.
  5. Watching for the result (Settle) every 50 ms: done once something changed and then held
     still for 100 ms. No fixed wait. Nothing changed = ok False.

Text goes in at once when he orders writing, filling, searching or a draft; without such words
of his (a page may have asked for it) it waits for his OK. No text goes out by itself: Enter in
a chat, a Send or a Post button always wait, with the words and to whom.

"Terminate" (cancel) is looked at before every key and click, also between two letters; keys and
buttons that are held are let go, and what was typed by then is told.

Downloads (owner's yes 2026-12-22): a document or picture he asks for comes at once, everything
else waits; the rules are jarvis/control_fetch.py. What arrived is checked and named; a file
that could be a program is opened only with his OK.

A step that was sent and whose end isn't known is `unsure` (Done), never a plain failure: it
must not be done again before a look. A dialog nobody expected holds the steps after it.

Desk is the Windows side; tests use a fake with the same methods.
"""
from __future__ import annotations

import hashlib
import logging
import os
import re
import threading
import time
from dataclasses import dataclass, field, replace

import numpy as np

from . import agent, control_aim as aims, control_fetch as fetch, control_gate as gate, control_keys, \
    control_kinds as kinds, control_mail as mails, control_number, control_order, control_said, \
    control_see, control_world as world, labels, passwords, typer
from . import control_excel as excel, control_loss as losses, control_meant, control_tier
from .control_parts import Done, Step, acted

log = logging.getLogger("jarvis")

POLL_S = 0.05          # a look this often while something settles
STILL_S = 0.1          # this long without a change = settled
START_S = 1.2          # nothing changed by then: it did nothing
LOADS_S = 0.8          # at the top or end: so long it is waited whether more loads there
LOADS, LOADING_S = 40, 20.0      # ... and so often, or so long, it is scrolled on
SETTLE_S = 3.0         # a page that never holds still (a video) is left at this
BUSY_S = 3.0           # wait at most this long for him to let go of mouse and keyboard
QUIET_S = 0.35         # ... which is: no input of his for this long
CELL = 10              # a cell of the small picture changed (0-255; a text cursor is about 6)
CHUNK = 40             # characters typed between two checks that all is still well
PAGE_TRIES = 25        # pages scrolled at most while looking for a text
MANY_PAGES = 10        # so many at once, for "right to the end", are Claude's guess at how long the page is
SLOW = {"notepad.exe"}  # Windows 11 Notepad loses letters of a burst: one at a time there
LETTER_S = 0.015       # ... this far apart
AGAIN_S = 10.0         # a press that showed nothing is looked at once more for this long
GOES_ON_S = 900.0      # "taxi too, 2100" goes on from a cell filled at most this long ago
HELD_S = 0.4           # calls of one reply come this close together
FETCH_START_S = 6.0    # no file by then: none was sent (4 when the page did change)
FETCH_S = 30.0         # a download is watched at most this long
MAX_TEXT = 4000
MAX_FILL = 5000        # Excel rows filled down at most

EDIT = agent.EDIT_TYPES
LETTER = 600                                         # letters of a mail in the question
_DOCUMENTS = fetch.SAFE                              # what opening can't run anything
DOCS = {"winword.exe", "notepad.exe", "wordpad.exe", "onenote.exe", "powerpnt.exe"}
BUSY = "You were using the mouse or keyboard, so I waited and did nothing more."
RIGHT_DOWN, RIGHT_UP = 0x0008, 0x0010      # MOUSEEVENTF_RIGHTDOWN, _RIGHTUP
_MENU_MOVES = frozenset({"up", "down", "left", "right", "home", "end"})     # in an open menu
MOVED_ON = "Another window came to the front, so I stopped."
CHANGED = "That changed since he was asked, so nothing was done. Look again."
HIS_S = 1.5            # he typed a password and let go of the keys for this long: done
MAYBE = "It may or may not have happened. Don't do it again: look first."


@dataclass
class Live:
    """One control as it is at this moment. Facts a control doesn't have are None."""
    name: str = ""
    role: str = ""                         # UI Automation's name: ButtonControl, EditControl ...
    rect: tuple = (0, 0, 0, 0)
    enabled: bool = True
    value: str | None = None
    readonly: bool | None = None
    password: bool = False
    ticked: bool | None = None
    chosen: bool | None = None
    opened: bool | None = None
    number: float | None = None
    low: float = 0.0
    high: float = 0.0
    lines: bool = False                    # a box that takes more than one line
    aid: str = ""
    cls: str = ""
    help: str = ""
    kind: str = ""                         # the app's own word for it ("search box")
    can: frozenset = frozenset()           # press tick choose open value range default
    does: str = ""                         # its default action, in the app's words ("click")

    def facts(self) -> tuple:
        return (self.name, self.enabled, self.value, self.ticked, self.chosen, self.opened,
                self.number)

    def said(self) -> str:
        return " ".join((self.name or self.aid or self.role.replace("Control", "")).split())


@dataclass
class El:
    """An element Claude saw: what it was then, and how to reach it now."""
    id: str
    ref: object
    hwnd: int
    name: str
    role: str
    row: str = ""                          # the text of the list row it sits in
    tip: str = ""                          # its tooltip as it is, only to judge: never shown


@dataclass
class Look:
    """What is in front, small: enough to notice a change, never kept."""
    front: int
    title: str
    grid: np.ndarray | None = None


def _plain_title(t: str) -> str:
    """Without the count of new messages in front, which changes by itself."""
    return re.sub(r"^\(\d+\+?\)\s*", "", t or "")


def _shown(exe: str, title: str, inbox: bool = False) -> str:
    """A window's title as a line may show it: without codes and passwords, "" for a private
    window. inbox: the page is a mail or a chat, whatever its title says. What a step is
    checked by stays the real title."""
    t = world.shown(world.Win(0, 0, (exe or "").lower(), "", _plain_title(title)))
    return control_see.mask(t, True, inbox=True) if inbox and t else t


# How he may call an app that has another name on its file.
_APP_NAMES = {"winword.exe": ("Word", "Microsoft Word"), "excel.exe": ("Excel", "Microsoft Excel"),
              "powerpnt.exe": ("PowerPoint", "Microsoft PowerPoint"),
              "onenote.exe": ("OneNote", "Microsoft OneNote")}
# Parts of a chat window's title that are the app's or the browser's, never a person's.
_CHAT_APP = re.compile(
    r"(?:microsoft |google |facebook )?(?:whatsapp(?: web| business)?|telegram(?: web)?|teams|"
    r"slack|discord|messenger|signal|skype|chats?|instagram|brave|chrome|edge|"
    r"(?:mozilla )?firefox)", re.I)
# A page's title that says the site or the part of it, and no person: "Instagram • Messages", "(2) Messaging".
_NO_CHAT = re.compile(r"\W*(?:\d+\W+)?(?:(?:instagram|facebook|linkedin|messenger|messages?|messaging|inbox|chats?|direct|google|microsoft|telegram|whatsapp|"
                      r"slack|discord|teams|brave|notifications?|home|for|web|new|x|twitter)\b\W*)+", re.I)


# The one thing a program's save question is about, in its own words, and the button that loses it.
_CHANGES_TO = re.compile(r"\bchanges(?: (?:that )?you (?:have )?made)? (?:to|in) (.+?)\s*\?",
                         re.I | re.S)
_ANY_DOC = re.compile(r"\W*(?:(?:this|the|your|these|an?|it) ?)?(?:files?|documents?|workbooks?|"
                      r"presentations?|notebooks?|changes)?\W*", re.I)
_LOSES = re.compile(r"\W*(?:(?:close |exit |quit )?without saving|do(?: not|n['\u2019]?t) save|no)"
                    r"\W*", re.I)


def _of_site(host: str) -> tuple:
    """The names of a site: its whole address, and the plain name of a well-known one only at
    its own addresses ("instagram.evil.example" and "amazon.shop" are not theirs)."""
    host = re.sub(r"^www\.", "", host or "")
    brand = labels.site_name(host)
    return ((host, brand) if brand else host,) if host else ()


def _of_title(title: str) -> tuple:
    """Whose chat a window's title says is open; every part that isn't the app must be named."""
    parts = [x.strip() for x in re.split(r"\s[-|\u2013\u2014\u00b7]\s", _plain_title(title))]
    return tuple(x for x in parts if x and not _CHAT_APP.fullmatch(x))


def _letter(parts: list) -> str:
    """The words of a mail for the question: all of them, or as many as can be read at a glance
    and how many are left (the box itself wraps and never cuts)."""
    text = " ".join(" ".join(parts).split()).replace("\"", "'")
    if len(text) <= LETTER:
        return f"\"{text}\""
    head = text[:LETTER].rsplit(" ", 1)[0] if " " in text[:LETTER] else text[:LETTER]
    left = len(text[len(head):].split())
    return f"\"{head}\" and {left} more {'word' if left == 1 else 'words'}"


def _of_mail(boxes: list) -> tuple:
    """Everyone a mail goes to, () when one of those boxes can't be read or is empty (its
    names may be there as separate labels). A shown name counts for its address only when the
    address has it too: whoever wrote the mail he answers chose that name."""
    out = []
    values = [v.strip() for n, v in boxes if _TO_BOX.match(n)]
    if not all(values):
        return ()
    for v in values:
        for one in filter(None, (x.strip() for x in re.split(";" if ";" in v else ",", v))):
            m = re.fullmatch(r"(.*?)\s*<([^<>\s]+@[^<>\s]+)>", one)
            name, at = (m[1].strip(" \"'"), m[2]) if m else ("", one)
            local = at.split("@")[0].lower()
            if name and all(w in local for w in agent.norm_text(name).split()):
                out.append((name, at))
            else:
                out += [x for x in (name, at) if x]
    return tuple(out)


@dataclass
class Brought:
    """A text that a key or a click of Jarvis put in a box without typing it: pasted, or filled
    in by the page. The next Enter, Search or Submit takes it along like a typed one."""
    hwnd: int
    host: str
    text: str                      # in memory only; "" when nobody can read it
    fine: bool = False             # his own words, or he ordered just this


# He orders what the clipboard holds: "paste it there", "search for what I copied".
_PASTES = re.compile(r"\b(?:paste\w*|chipka\w*|clipboard|copied|copy\b.*\b(?:to|into|in|on|mein|"
                     r"me|and|aur|kar\w*))\b", re.I)
_PASTE_KEYS = {"ctrl+v", "ctrl+shift+v", "shift+insert"}
_COPIES = re.compile(r"^\W*(?:copy|cut)\b", re.I)
_PASTE_LABEL = re.compile(r"\bpaste\b|\bchipka", re.I)
# Their search looks on this PC only: nothing goes out while he types.
_AT_HOME = DOCS | {"explorer.exe", "excel.exe", "code.exe", "cursor.exe", "calculatorapp.exe",
                   "systemsettings.exe"}


_UNREAD = "a text that I can't read"


# Before the texts of _which: nobody can tell which box the button belongs to.
_WHICH = ". I can't tell which of these texts it takes: "
_ELSEWHERE = ". Its own box looks empty, and in another one stands "


_WHICH_MAIL = "two mails are open and I can't tell which one it sends: "


def _quoted(text: str) -> str:
    return text if text is _UNREAD else _letter([text])


def _gained(before: str, after: str) -> str:
    """What came into the text between these two looks at it."""
    a, b = before or "", after or ""
    i = 0
    while i < min(len(a), len(b)) and a[i] == b[i]:
        i += 1
    while i and b[i - 1].isalnum() and b[i:i + 1].isalnum():
        i -= 1                                       # from the start of its word
    j = 0
    while j < min(len(a), len(b)) - i and a[-1 - j] == b[-1 - j]:
        j += 1
    return b[i:len(b) - j].strip()


def _ids(el: El) -> list[str]:
    return [el.id] if re.fullmatch(r"e\d+", el.id) else []


class Ask(Exception):
    """Kind B: his "allowed" is needed first. key: exactly what it is for."""

    def __init__(self, line: str, key: tuple, money: bool = False, for_good: bool = False,
                 about: dict | None = None):
        super().__init__(line)
        self.line, self.key, self.money, self.for_good = line, key, money, for_good
        self.about = about or {}       # Step's targets, among and text


class Which(Exception):
    """More than one conversation fits his words: he says which."""


def _which(fit: list[str]) -> Which:
    return Which("Which one: " + ", ".join(f"\"{_word(n, 40)}\"" for n in fit[:5][:-1]) + f" or \"{_word(fit[:5][-1], 40)}\"?")


class Him(Exception):
    """Kind C: only he can do this. ready(): he has done it."""

    def __init__(self, line: str, ready):
        super().__init__(line)
        self.line, self.ready = line, ready


def _print(key: tuple) -> str:
    """A fingerprint of what he is asked about: it holds a message or an amount, so never the
    words themselves."""
    return hashlib.sha256(repr(key).encode("utf-8", "replace")).hexdigest()[:24]


# Keys that change no text: an "undo" after them still means what was typed before.
_LIGHT_KEYS = frozenset(("ctrl+s", "ctrl+c", "ctrl+insert", "ctrl+a"))


def _light(done: Done) -> Done:
    """Nothing of his was changed by this, so it stands in the way of no older undo."""
    done.light = True
    return done


def _maybe(d: Done) -> Done:
    """It was sent, and what came of it isn't known."""
    d.unsure = True
    return d


class Stopped(Exception):
    """The stop word, a correction, or his own hands on the PC."""


class Settle:
    """Has the screen changed because of an action, and does it hold still again? Fed with
    looks; no clock and no Windows in it. A part that already moved before (a playing video)
    counts for neither; one that never stops moving doesn't hold the wait up."""

    def __init__(self, before: Look, noisy: np.ndarray | None, facts: tuple | None):
        self.before, self.facts0 = before, facts
        self.noisy = None if noisy is None else self.boxes(noisy)
        self.last, self.last_facts, self.still = before, facts, None
        self.runs: np.ndarray | None = None
        self.changed = False
        self.what: list[str] = []

    @staticmethod
    def cells(a: Look, b: Look) -> np.ndarray | None:
        if a.grid is None or b.grid is None:
            return None
        if a.grid.shape != b.grid.shape:
            return np.ones(b.grid.shape[:2], bool)
        d = np.abs(a.grid.astype(np.int16) - b.grid.astype(np.int16))
        return (d.max(axis=2) if d.ndim == 3 else d) > CELL

    @staticmethod
    def boxes(moving: np.ndarray) -> np.ndarray:
        """Each group of moving cells as its whole rectangle: a playing video always has a few
        cells that happen to look the same in two pictures, and those move a moment later."""
        out, left = moving.copy(), {(int(r), int(c)) for r, c in np.argwhere(moving)}
        while left:
            todo = [left.pop()]
            group = list(todo)
            while todo:
                r, c = todo.pop()
                near = {(r + i, c + j) for i in (-2, -1, 0, 1, 2) for j in (-2, -1, 0, 1, 2)} & left
                left -= near
                todo += near
                group += near
            rows, cols = [r for r, _ in group], [c for _, c in group]
            out[min(rows):max(rows) + 1, min(cols):max(cols) + 1] = True
        return out

    def _quiet(self, cells):
        if cells is None:
            return None
        if self.noisy is not None and self.noisy.shape == cells.shape:
            cells = cells & ~self.noisy
        return cells

    def add(self, now: Look, facts: tuple | None, t: float) -> None:
        step = self._quiet(self.cells(self.last, now))
        moving = False
        if step is not None:
            if self.runs is None or self.runs.shape != step.shape:
                self.runs = np.zeros(step.shape, int)
            self.runs = np.where(step, self.runs + 1, 0)
            moving = bool((step & (self.runs < 6)).any())     # over 6 looks: it plays
        same = not moving and facts == self.last_facts and \
            (now.front, now.title) == (self.last.front, self.last.title)
        if not same or self.still is None:
            self.still = t
        self.last, self.last_facts = now, facts
        total = self._quiet(self.cells(self.before, now))
        self.what = []
        if now.front != self.before.front:
            self.what.append("window")
        elif _plain_title(now.title) != _plain_title(self.before.title):
            self.what.append("title")
        if facts != self.facts0:
            self.what.append("gone" if facts is None else "control")
        if total is not None and total.any():
            self.what.append("screen")
        self.changed = self.changed or bool(self.what)

    def done(self, t: float) -> bool:
        return self.changed and self.still is not None and t - self.still >= STILL_S - 1e-6


@dataclass
class Place:
    """The window an element is in, and what kind of page it shows now."""
    hwnd: int
    exe: str
    title: str
    host: str
    page: str
    why: str
    rect: tuple
    care: str = ""                         # "money", "account", "store" (kinds.care_of)
    deals: bool = False                    # a cart, checkout or plan page (kinds.deal_page)
    cart: bool = False                     # the cart's own page (kinds.cart_page)

    @property
    def name(self) -> str:
        if not self.host and self.exe in _APP_NAMES:
            return _APP_NAMES[self.exe][0]           # "Word", not "Winword"
        return labels.place_name(self.exe, self.host,
                                 "" if self.exe else _shown("", self.title))


@dataclass
class Job:
    """One call: his words, whether to stop, the elements as they were when it began, and the
    one thing his "allowed" covers."""
    said: str
    cancel: object = None
    ok: tuple = ()                 # what he allowed: the keys of Ask
    els: dict = field(default_factory=dict)
    skip: bool = False             # cancel was already set when his OK came: not about this
    sent: bool = False             # something was really pressed, typed or written
    raise_it: bool = False         # rewrite and undo may bring their own window back in front
    seen: list = field(default_factory=list)     # of ok: what came up again, still the same
    probe: bool = False            # only looks what would be asked now; nothing is done
    trust: bool = False            # a part of a step he allowed as a whole
    swaps: bool = False            # the new text takes the place of the one typed last
    carry: str = ""                # a page's words in a box, which this step would send along
    pasted: bool = False           # ... they were pasted there, not typed
    asked: bool = False            # this step has a question of its own (_need saw it)
    filling: bool = False          # a field of `fill`: nothing goes out before its Submit
    double: bool = False           # a double click: it opens what it is on
    keys: bool = False             # typed letter by letter: a web page's search sees no set value

    def stopped(self) -> bool:
        c = self.cancel
        if c is None or self.skip:
            return False
        return bool(c.is_set() if hasattr(c, "is_set") else c())


@dataclass
class RightMenu:
    """The menu of a right click that is open now, and what it is the menu of."""
    el: El                         # what was right-clicked
    thing: str                     # by the name he knows it by
    before: tuple                  # See.menu_before: what was there without it
    menu: object                   # See.Menu; None: something came up that nobody can read
    look: Look                     # the window with it open
    old: tuple                     # where his cursor was ...
    spot: tuple                    # ... and where the click left it
    used: bool = False             # something in it was chosen or moved to

    @property
    def ids(self) -> tuple:
        return self.menu.ids if self.menu is not None else ()

    @property
    def windows(self) -> tuple:
        return self.menu.windows if self.menu is not None else ()


@dataclass
class Wrote:
    """What was typed last: `rewrite` and undo touch this and nothing else."""
    el: El
    host: str
    text: str
    before: str | None             # what the whole box held before; None: unreadable
    after: str | None              # what it held right after
    cleared: bool = False          # it took the place of what was there before
    sep: str = ""                  # the new line or space typed in front of it
    tail: str = ""                 # the new line typed after it (at the start of a document)


# ---- his words -----------------------------------------------------------------------------

_LEAD = re.compile(r"^\W*(?:(?:actually|no|and|also|then|now|okay|ok|please|jarvis|hey)\W+)*", re.I)
_PUTS = re.compile(r"^(?:put|fill|add|note|new note|search|look for|find|set|rename|call|name|"
                   r"change|daalo|dalo|bharo)\b", re.I)
_SPLIT = re.compile(r"[.;:!?\n]+|,|\b(?:and|then|aur|phir)\b", re.I)
_DULL = frozenset("""the a an your my box field text enter type here please of for in to and or edit
input value optional required""".split())


# A blocked word that is only the thing a harmless verb is about: "Download report", "Show
# reply", "View share price". Never money, passwords, deleting or installing.
# "Open" in a folder window starts what is selected; these others only show something.
_STARTS_IT = re.compile(r"^\W*(?:open|khol\w*)\b(?!\W*(?:file location|folder location|menu|"
                        r"in (?:a )?(?:new|terminal)))", re.I)
_VIEWS = re.compile(r"^\W*(?:view|show|see|read|open|go to|browse|find|preview|print|expand|"
                    r"collapse|hide|sort|filter|fetch)\b(?!\W+to\b)", re.I)
_THING = re.compile(r"\b(?:report|review|reply|comment|post|tweet|story|rate|share(?=\s+\w)|"
                    r"block(?=\s+\w))\b(?!\W+(?:an?|the|this|that|it|him|her|them|as|to|with|via|"
                    r"on|for|now|all|user|person|people|profile|account|channel|group|page|post|"
                    r"comment|message|video|photo|ad|abuse|spam|scam|content|problem|issue|bug|"
                    r"dialog|box|form|menu|sheet|window|panel|options?|link|button)\b)", re.I)
_ALSO = re.compile(r"(\s*(?:[,;&+/|]|\b(?:and|or|then)\b)\s*)", re.I)


def by_verb(label: str) -> str:
    """The label as the click rules should read it: judged by its own verb. In each part that
    begins with a harmless one, a blocked word that is only its object counts for nothing;
    "Report user", "Open and report" and "Open to reply" stay what they are."""
    def part(t: str) -> str:
        m = _VIEWS.match(t)
        if not m:
            return t
        return t[:m.end()] + _THING.sub(
            lambda k: k[0] if re.search(r"\bto\W+$", t[m.end():m.end() + k.start()], re.I)
            else "item", t[m.end():])
    return "".join(part(t) for t in _ALSO.split(label or ""))


def _squash(s: str) -> str:
    return re.sub(r"[\W_]+", "", str(s or "").lower())


def _codes_come(exe: str, title: str, url: str) -> bool:
    """Mail, a chat, his phone's SMS or a notification, as part C tells them."""
    found = control_see.url_kinds(url) if url else control_see.window_kinds(exe, title)
    return bool({"mail", "chat"} & set(found) or control_see._NOTICE.search(f"{exe} {title}"))


def _his(said) -> list[str]:
    """Everything he said that this request is about."""
    out = [str(said), getattr(said, "alt", "") or "", getattr(said, "request", "") or ""]
    return [s for s in out if s.strip()]


# "Right to the end", "all the way up", "sabse neeche": the whole way, not "the end of chapter two" and not "until ...".
_WHOLE_WAY = re.compile(
    r"\bto (?:the|its) (?:\w+ )?(?:(?P<end>end|bottom)|top|start|beginning)\b(?! of (?!(?:the|this|that) (?:\w+ )?(?:page|chat|list|article|document|site|feed)\b))|"
    r"\ball the way (?:(?P<down>down)|up)\b|\b(?:sab ?se|ek ?dum|bilkul) (?:(?P<neeche>nee?che|end|aakhir\w*)|u+par)\b", re.I)
_NOT_THE_WAY = re.compile(r"\b(?:not|don['\u2019]?t|never|mat|nahi|until|till|before|unless|then)\b", re.I)


def _whole_way(said) -> str:
    """Does he want the very end (or top) of what is in front? "": neither, or both."""
    ways = {"end" if any(m.groupdict().values()) else "top" for s in _his(said) if not _NOT_THE_WAY.search(s)
            for m in _WHOLE_WAY.finditer(s)}
    return ways.pop() if len(ways) == 1 else ""


def _he_reads(line: str, said) -> str:
    """The question he says yes to, without secrets of a page. A code that he dictated himself stands
    in it as it will be typed, also a wrong one in its place: he could not see the slip otherwise."""
    his = {d for s in _his(said) for d in (*re.findall(r"\d{3,}", s), *control_number.digits_said(s))}
    mine = [d for d in dict.fromkeys(re.findall(r"(?<!\w)\d{3,}(?!\w)", line or ""))
            if d in his or len(d) <= 8 and any(len(d) == len(h) for h in his)][:200]
    for i, d in enumerate(mine):
        line = re.sub(rf"(?<!\w){d}(?!\w)", chr(0xE000 + i), line)
    line = control_see.mask(line, True)
    for i, d in enumerate(mine):
        line = line.replace(chr(0xE000 + i), d)
    return line


def _earlier(said) -> list[str]:
    return [str(s) for s in getattr(said, "texts", ()) or ()]


_SAME_LINE = re.compile(r"\b(?:same|this|usi|isi) line\b|\bright after (?:it|that|this)\b", re.I)
_NOT_THAT = re.compile(r"\W*(?:(?:no|ok|okay|please|and|but)\W+)*(?:don'?t|do not|never|stop|mat)\b", re.I)     # he forbids it
_NEXT_LINE = re.compile(r"\b(?:next|new|nayi|agli|another|separate|fresh) "
                        r"(?:line|paragraph)\b", re.I)


def asks_writing(said) -> bool:
    """A clause of his sentence starts as a command to write something (agent's rule for
    typing without a question, for every clause: "actually, write ... here")."""
    for s in _his(said):
        for clause in [s, *_SPLIT.split(s)]:
            c = _LEAD.sub("", clause)
            if c and (agent.types_as_command(c) or _PUTS.match(c)):
                return True
    return False


# "next to it put ...", "in the next column put ...": where, then the order.
_WHERE = re.compile(
    r"^(?:(?:right |just )?(?:next to|beside|below|under|above|after|before|in|into|to|on) "
    r"(?:it|that|this|them|there|here|(?:(?:the|my) )?(?:(?:next|last|same|new|other) )?"
    r"(?:column|row|cell|one|notes?|notepad|doc|document|word))|there|here)[\s,]+", re.I)
_CAN_YOU = re.compile(r"^(?:(?:can|could|would|will) you|just|kindly|yaar)\W+", re.I)
_ORDER = re.compile(r"^(?:put|fill|add|write|type|enter|set|save|copy|paste|jot|note|insert)\b"
                    r"(?!\W+(?:of|is|was|are|were)\b)", re.I)
_PUT_DOWN = re.compile(r"^(?:write|type|note|jot|paste)\b|"
                       r"\b(?:in|into|to|here|there|down|below)\b", re.I)
_ORDER_HI = re.compile(r"\b(?:mein|main|me|par|pe)\b.*\b(?:daal|dal|likh|rakh|add kar|save kar|"
                       r"copy kar|paste kar|note kar)(?:o|na|do|dena|\b)", re.I)
_NOT_HI = re.compile(r"\b(?:mat|nahi|nahin|na)\b|\?|\b(?:kya|kyu|kyun|kaun|don't|not)\b", re.I)
_POINTS = re.compile(r"\b(?:that|this|it|these|those|them|both|all|answer|summary|list|results?|"
                     r"points|your|usko|isko|use|ise|ye|yeh|woh|wo)\b", re.I)


def orders(said) -> list[str]:
    """The clauses in which he clearly orders something to be put, written or saved."""
    out = []
    for s in dict.fromkeys([str(said), str(getattr(said, "request", "") or "")]):
        for clause in dict.fromkeys([s, *_SPLIT.split(s)]):
            c, was = clause.replace("\u2019", "'").strip(), None
            while c != was:
                was, c = c, _CAN_YOU.sub("", _WHERE.sub("", _LEAD.sub("", c)))
            if _ORDER.match(c) or _ORDER_HI.search(c) and not _NOT_HI.search(c):
                out.append(c)
    return out


# "Reply that I'm late", "draft a mail to Riya", "fill my city": Claude finds the words.
_DRAFTS = re.compile(r"^(?:reply|respond|answer|draft|compose|send|message|text|e?mail|tell|ask|"
                     r"say|wish|thank|invite|comment|post|rewrite|translate|fill|complete|"
                     r"continue|finish|summari[sz]e|help me|insert|log ?in|sign ?in|"
                     r"(?:make|create|prepare) (?:an?|some|the))\b"
                     r"(?!\W+(?:me|us)\b(?! (?:a|an|the|with|to)\b))", re.I)
_DRAFTS_HI = re.compile(r"\b(?:likh|bhej|bhar|daal|dal|type kar|reply kar|jawab de|bol|keh)"
                        r"(?:o|na|do|dena|de|ke|\b)", re.I)
_NO_ORDER = re.compile(r"^put (?:on|off)\b(?! (?:a|the|my) (?:list|note))|"
                       r"^(?:don't|do not|never|should|shall|did|does|do|is|was|has|have|what|"
                       r"why|who|when|how|where)\b", re.I)


def orders_text(said) -> bool:
    """Does he order that something is written, filled in, searched for or answered?"""
    for s in dict.fromkeys([str(said), str(getattr(said, "request", "") or "")]):
        for clause in dict.fromkeys([s, *_SPLIT.split(s)]):
            c, was = clause.replace("\u2019", "'").strip(), None
            while c != was:
                was, c = c, _CAN_YOU.sub("", _WHERE.sub("", _LEAD.sub("", c)))
            if c and not _NO_ORDER.match(c) and (
                    agent.types_as_command(c) or _PUTS.match(c) or _ORDER.match(c) or
                    _DRAFTS.match(c) or
                    (_DRAFTS_HI.search(c) or _ORDER_HI.search(c)) and not _NOT_HI.search(c)):
                return True
    return False


_LONG = re.compile(r"\S*@\S*|\S*\d[\d,. -]{2,}\S*")


def _tells(text: str, said, facts) -> bool:
    """A search or a question to an AI that holds a number or an address he didn't say: it
    may come from a private page, and would leave the PC."""
    had = _squash(" ".join([*_his(said), *_earlier(said), *facts]))
    return any(_squash(m) not in had and not in_words(m, said, facts)
               for m in _LONG.findall(text) if _squash(m))


# Boxes only he fills: passwords, codes, card numbers (owner's message 334).
_HIS_OWN = re.compile(r"\b(?:card|debit|credit)\b(?!\W*(?:message|note|text|greeting))|cvv|cvc|"
                      r"\botp\b|one[- ]time|verification|passcode|password|\bpin\b(?! ?code)|"
                      r"security code|2fa|two[- ]factor|captcha", re.I)
_IS_CARD = re.compile(r"\bcard\b|cvv|cvc|debit|credit|expir", re.I)
_IS_CODE = re.compile(r"\botp\b|one[- ]time|verification|2fa|two[- ]factor|passcode", re.I)
_WIPES = re.compile(r"\b(?:rm|del|erase|rd|rmdir|format|remove-item|ri|diskpart|clean|reset|drop|"
                    r"cipher|sdelete|mkfs|dd|clear-\w+)\b|[>|&;`$]", re.I)
# A command line, cut where another command begins. What counts is the command itself, not a word in its text ("echo delete me").
_PROMPT = re.compile(r"^(?:PS )?(?:[A-Za-z]:\\[^>|&;]*>|[\w.@:~/ \[\]()+-]{0,80}[$#%] )\s*")
_NEXT_COMMAND = re.compile(r"[|&;\n(){}`]+|\$\(")
_LEADS_IN = re.compile(r"^(?:[\"'\s@.&]+|(?:sudo|doas|nohup|xargs|time|start|call|exec|env|runas|if not|do|for\b.*?\bdo|forfiles\b.*?/c|cmd(?:\.exe)?|(?:powershell|pwsh)(?:\.exe)?|bash|sh|zsh|"
                       r"wsl(?:\.exe)?)\s+(?:(?:/[ckqs]|-\w+)\s+)*[\"']?)+", re.I)
_DESTROYS = re.compile(r"^(?:(?:del|erase|rd|rmdir|rm|ri|unlink|remove-(?!variable|module|event|job|alias|psdrive)\w+|clear-(?:recyclebin|content|disk|item)|format(?:-volume)?|diskpart|cipher|"
                       r"sdelete(?:64)?|shred|mkfs(?:\.\w+)?|dd|vssadmin)(?:\.exe|\.com)?\"?(?=\s|$|/)(?!\s+(?:--?(?:help|version)|/\?)\s*$)|"
                       r"git\s+(?:-\S+\s+)*(?:clean|reset\s+.*--hard|push\s+.*(?:--force|-f\b)|(?:checkout|restore)\s+(?:--\s+)?\.|branch\s+-D|stash\s+(?:drop|clear))|"
                       r"reg(?:\.exe)?\s+delete|find\b.*\s-(?:delete|exec(?:dir)?\s+rm)\b|robocopy\b.*/(?:mir|purge)\b)", re.I)
_TURNS_OFF = re.compile(r"^(?:shutdown|stop-computer|restart-computer|logoff|poweroff|reboot|halt)(?:\.exe)?(?=\s|$)(?!\s+[/-](?:a|\?)\b)", re.I)
# It gives somebody the right to his PC or his files.
_LETS_IN = re.compile(r"^(?:net1?(?:\.exe)?\s+(?:user|localgroup)\b.*\s/add\b|new-localuser\b|add-localgroupmember\b|"
                      r"icacls(?:\.exe)?\b.*\s/grant\b|chmod\s+(?:-\S+\s+)*0?777\b)", re.I)
_TAKES_OFF = re.compile(r"^(?:(?:winget|choco|scoop|pipx?\d?(?:\.\d+)?|uv pip|py(?:thon)?[\d.]*\s+-m\s+pip|npm|pnpm|yarn|conda|apt(?:-get)?|brew|snap)(?:\.exe)?\s+(?:-\S+\s+)*"
                        r"(?:uninstall|remove|purge|autoremove)\b|msiexec(?:\.exe)?\b.*\s/(?:x|uninstall)\b)", re.I)
# What it runs can't be read in the line: it comes from the net, or it is written in code.
_UNSEEN = re.compile(r"\s-e(?:nc?|ncodedcommand)?\s+[A-Za-z0-9+/=]{8,}|\b(?:iex|invoke-expression)\b|\bmshta\b.*https?:|"
                     r"\b(?:curl|wget|iwr|irm|invoke-\w+)\b.*\|\s*(?:sudo\s+)?(?:ba|z|da)?sh\b", re.I)
# Windows' own tools that fetch, run or change the system from one line (2026-12-25; certutil went at once). What
# only shows something ("certutil -hashfile", "sc query", "reg query", "schtasks /query") is none of them.
_PROGRAM = r"\.(?:exe|msix?|bat|cmd|ps1|vbs|hta|scr|dll)\b"
_WINDOWS_TOOL = re.compile(
    r"^(?:[^\s\"']*[\\/])?(?:"
    r"certutil(?:\.exe)?\b.*\s[-/](?:urlcache|url|decode(?:hex)?|(?:add|del|repair)store|import\w*|setreg|delreg|f)\b|"
    r"bitsadmin(?:\.exe)?\b.*\s/(?:transfer|create|addfile\w*|setnotifycmdline|resume|complete)\b|start-bitstransfer\b|certreq(?:\.exe)?\b.*\s-post\b|"
    r"(?:mshta|regsvr32|regsvcs|regasm|installutil|cmstp|odbcconf|pcalua)(?:\.exe)?\s+[^\s?]|rundll32(?:\.exe)?\s+(?!user32(?:\.dll)?\s*,\s*lockworkstation)\S|"
    r"(?:[wc]script|msiexec)(?:\.exe)?\b.*(?:https?:|\\\\)|(?:curl|wget|iwr|irm|invoke-(?:webrequest|restmethod))(?:\.exe)?\s.*" + _PROGRAM + r"|"
    r"reg(?:\.exe)?\s+(?:add|import|restore|load|unload|copy)\b|regedit(?:\.exe)?\b.*\s(?:/s|\S+\.reg)\b|(?:set|new)-itemproperty\b.*\bhk(?:lm|cu|cr|ey)|"
    r"schtasks(?:\.exe)?\b.*\s/(?:create|change|delete|run|end)\b|(?:register|set|start|enable|disable)-scheduledtask\b|"
    r"sc(?:\.exe)?\s+(?:\\\\\S+\s+)?(?:create|config|start|stop|failure|sdset|privs)\b|net1?(?:\.exe)?\s+(?:stop|start\s+\S|share\s+\S+=|accounts\s+/)|"
    r"(?:new|set|stop|start|restart|suspend)-service\b|bcdedit(?:\.exe)?\s+/(?!enum|v\b|\?)|bootrec(?:\.exe)?\s+/|"
    r"wmic(?:\.exe)?\b.*\b(?:call|create|delete|set|uninstall)\b|invoke-(?:wmi|cim)method\b|"
    r"netsh(?:\.exe)?\b.*\s(?:add|set|delete|reset|import|exec|install|uninstall)\b|(?:set|new|enable|disable)-netfirewall\w*|"
    r"dism(?:\.exe)?\b.*/(?:enable|disable|add|remove|apply|set-|restorehealth|startcomponentcleanup)|(?:enable|disable)-windowsoptionalfeature\b|"
    r"set-executionpolicy\b|(?:set|add)-mppreference\b|takeown(?:\.exe)?\s+/(?!\?)|icacls(?:\.exe)?\b.*\s/(?:setowner|reset|deny|remove)|"
    r"wevtutil(?:\.exe)?\s+(?:cl|clear-log|sl)\b|manage-bde(?:\.exe)?\b.*\s-(?:off|on|unlock|protectors)\b|disable-bitlocker\b|"
    r"wbadmin(?:\.exe)?\s+delete\b|(?:wsl(?:\.exe)?\s+)?--(?:unregister|import)\b|cmdkey(?:\.exe)?\s+/(?:add|generic|delete))", re.I)
_BUTTONS = ("ButtonControl", "SplitButtonControl", "MenuItemControl", "HyperlinkControl",
            "CheckBoxControl")
_ROWS = ("ListItemControl", "DataItemControl", "TreeItemControl")
_APP_STORES = re.compile(r"(?:^|\.)(?:chromewebstore\.google|play\.google|apps\.microsoft|"
                         r"microsoftedge\.microsoft)\.com$")
_TO_BOX, _SUBJECT = mails.LABEL, mails.SUBJECT

_SMALL = frozenset("""a an the of for in on at to and or is are was were be been it its they them
their he she his her this that these those with by from as per about has have had will would can
also then so but which who used says said""".split())
_NEGATES = re.compile(r"\b(?:not|no|never|without|nahi|nahin)\b|n['\u2019]t\b", re.I)
_REWORD = re.compile(r"\b(?:short\w*|brief\w*|summar\w*|reword\w*|rephrase\w*|simpl\w*|polite\w*|"
                     r"formal\w*|bullets?|points|own words|chota|chhota)\b", re.I)
_DIGITS = re.compile(r"\d[\d,]*(?:\.\d+)?")
# He only closes the talk: that changes nothing.
_ONLY_THANKS = re.compile(
    r"\W*(?:(?:ok|okay|thanks?|thank you|thx|great|good|nice|cool|fine|perfect|super|awesome|done|"
    r"alright|all right|shukriya|dhanyavaad|dhanyawad|theek hai|thik hai|theek|thik|achh?a|badhiya|"
    r"sahi hai|bas|that'?s (?:it|all|good|fine|great|perfect)|very much|so much|a lot|jarvis|yaar|"
    r"bro|man|mast|got it|looks? good|for now|no|yes|yeah|yep|haan?|ji|sahi|hai|(?:i )?(?:like|love)|it|that|this|is|'?s|"
    r"right|correct|exactly|bilkul|very|so|really)\b\W*)+", re.I)
# He orders something else ("play some music"): his text isn't what he talks about.
_ELSE = re.compile(r"\b(?:open|kholo?|khol\w*|close|play|pause|resume|chala\w*|baja\w*|volume|mute|unmute|brightness|scroll|search|google|dhoond\w*|"
                   r"timer|alarm|remind\w*|minimi[sz]e|maximi[sz]e|screenshot|switch to|go to|show me|dikha\w*|launch|start)\b", re.I)
_ANEW = re.compile(r"\b(?:translat\w*|rewrit\w*|change\w*|correct\w*|fix\w*|make|again|instead|"
                   r"longer|better|english|hindi|likh\w*|badal\w*|kar(?:o|na|de|do)?|friendl\w*|"
                   r"nicer|spell\w*|grammar)\b", re.I)


_WRITES_IT = re.compile(r"\b(?:word|line|sentence|text|spelling|para\w*|mail|message|letter|it say\w*|likh\w*|writ\w*|instead|nahi|not|badal\w*|chang\w*|"
                        r"add|remove|hata\w*)\b", re.I)


# He orders that what stands there makes room. "Write", "add" and "put" don't.
_INSTEAD = re.compile(
    r"\b(?:replac\w*|overwrit\w*|rewrit\w*|re-?do|instead|chang\w*|correct\w*|fix\w*|edit\w*|updat\w*|translat\w*|rephras\w*|"
    r"reword\w*|short\w*|brief\w*|longer|simpl\w*|polish\w*|polite\w*|formal\w*|friendl\w*|nicer|better|grammar|spell\w*|summar\w*|"
    r"clear|empty|erase|delete|remove|wipe|start (?:over|again|fresh)|from scratch|only (?:this|that)|make (?:it|this|that|the)|"
    r"(?:into|in|to) (?:english|hindi|bullets?|points)|not \w+|nahi|badal\w*|badl\w*|hata\w*|mita\w*|sahi|theek|thik|ki jagah|"
    r"chh?ota|naya|phir se|dobara)\b", re.I)


def orders_replacing(said) -> bool:
    return any(_INSTEAD.search(t) for t in _his(said))


def _keeps_most(new: str, old: str) -> bool:
    """Is the old text still in the new one, so that nothing of it goes?"""
    a, b = (re.findall(r"\w+", t.lower()) for t in (old, new))
    return not a or sum(1 for w in a if w in b) >= 0.8 * len(a)


def wants_change(said) -> bool:
    """May what he says now mean "change that text"? Not a thank-you, nor a question about
    something else ("what time is it")."""
    his = [s.replace("\u2019", "'") for s in _his(said)]
    return any(not _ONLY_THANKS.fullmatch(s) and (
        not kinds.only_asks(s) and not (_ELSE.search(s) and not _WRITES_IT.search(s)) or _REWORD.search(s) or
        _ANEW.search(s) and not _ELSE.search(s)) for s in his)


def from_shown(text: str, said) -> bool:
    """Is this what Jarvis itself showed him in this talk, whole or shortened? Every number,
    "not" and address in it was there, and nearly all its words (fewer when he asked for other
    words)."""
    shown = "\n".join(str(s) for s in getattr(said, "shown", ()) or ())
    if not shown.strip():
        return False
    had = "\n".join([shown, *_his(said)])
    bits = lambda s: [b for b in re.split(r"(?<=[.!?])\s+|\n", s) if b.strip()]
    big = lambda s: set(agent._words(s)) - _SMALL
    for b in bits(text):                             # "do not pay" is never cut to "pay"
        like = max(bits(had), key=lambda h: len(big(h) & big(b)))
        if bool(_NEGATES.search(b)) != bool(_NEGATES.search(like)):
            return False
    if any(a.strip(".,()") not in had for a in re.findall(r"\S*(?:://|www\.|@)\S*", text)):
        return False
    digits = {_number(n) for n in _DIGITS.findall(had)}
    if any(_number(n) not in digits for n in _DIGITS.findall(text)) or \
            {n for n in control_said.values(text) if n > 2} - control_said.values(had) - digits:
        return False
    have = set(agent._words(had))
    words = [w for w in agent._words(text) if w not in _SMALL and not w.isdigit()]
    if any(w not in have and w not in _SMALL for n in re.findall(
            r"(?<=[\w,;] )[A-Z]\w+", text) for w in agent._words(n)):
        return False                                 # a name that nobody mentioned
    known = sum(w in have or w + "s" in have or w.removesuffix("s") in have or
                len(w) > 4 and any(h.startswith(w[:-2]) for h in have)
                for w in words)                  # "word limit" for "2,500 words"
    return known >= len(words) * (0.5 if any(_REWORD.search(s) for s in _his(said)) else 0.8)


# A box for an amount, as clean() spells it; one that says nothing but "0.00" is one too.
_AMOUNT_BOX = re.compile(
    r"\b(?:amount|sum|price|budget|rent|salary|income|fare|tip|donation|loan|principal|deposit|"
    r"total|rupees|rs|inr|rashi|raashi|rakam|raqam|kimat|keemat|mulya?|rupaye|rupye|paise|"
    r"paisa|amt|(?:you|to) (?:pay|send))\b|"
    r"[\u20b9$\u20ac\u00a3]", re.I)
_COUNTS = re.compile(r"\b(?:how many|number of|no\.? of|count|quantity|qty|guests?|people|persons?|passengers?|travell?ers?|adults?|"
                     r"children|seats?|rooms?|nights?|days?|tickets?|members?|age|kitne)\b", re.I)
# What stands around a value that somebody only says: "we are six", "it's for Asha", "hum chhe log hain".
_AROUND_IT = frozenset("""we i it its is are am were the a an my our for from to at in on of just only and so ok okay yes no there
total all will be me main mein hum humlog log hai hain hoon tha se ko ka ki ke ye yeh sirf bas""".split())


def _only_the_value(part: str, text: str, label: str) -> bool:
    """Is this part of his order nothing but the value (and what the box is called)?"""
    value = {w for w in agent._words(text)}
    rest = [w for w in agent._words(re.sub(r"['\u2019]s\b", "", part)) if w not in value | _AROUND_IT | set(agent._words(label or ""))]
    return bool(re.search(r"\w", part)) and (not rest or len(rest) == 1 and in_words(text, rest[0]) and in_words(rest[0], rest[0]))


_NO_LABEL = re.compile(r"\W*[0.,]*\W*")
_ONLY_AMOUNT = re.compile(r"\W*(?:(?:rs|inr|usd|eur)\b\.?)?\s*[\u20b9$\u20ac\u00a3]?\s*"
                          r"(\d[\d,]*(?:\.\d+)?)\s*(?:/-|rs\.?|rupees|rupaye)?\s*", re.I)
_FILLERS = frozenset("""write type put enter fill send pay the a rs inr rupees rupaye rupye ka ki ke
ko amount as it to""".split())


def _taken_back(v: float, said: str) -> bool:
    """"not 14,000", "don't type 14,000", "14,000 nahi"."""
    ts = control_said.tokens(re.sub(r"\bdo(?:n['\u2019]?t| not)\b", "never", said, flags=re.I))
    for i, ends in control_said.numbers(ts).items():
        for j, n in ends:
            if n == v:
                a, b = i - 1, j
                while a >= 0 and ts[a] in _FILLERS:
                    a -= 1
                while b < len(ts) and ts[b] in _FILLERS:
                    b += 1
                if a >= 0 and ts[a] in ("not", "never") or \
                        b < len(ts) and ts[b] in ("nahi", "nahin", "mat", "नहीं"):
                    return True
    return False


def his_amount(text: str, said) -> bool:
    """Is this one number, that he said in this talk in any form, and didn't take back: not
    "not 14,000" or "14,000 nahi", nor the old one when he has just said another of its size?"""
    m = _ONLY_AMOUNT.fullmatch(text)
    if not m or all(kinds.only_asks(s) for s in _his(said)):
        return False
    v, now = _number(m[1]), str(said)
    if _taken_back(v, now):
        return False
    new = control_said.values(now)
    if v in new:
        return True
    return not any(v / 10 < n < v * 10 for n in new) and \
        any(v in control_said.values(s) for s in [*_his(said), *_earlier(said)])


def names(said, label: str) -> bool:
    """Do his words name this box ("my city" for "City *")?"""
    have = {w for s in _his(said) for w in agent._words(s)}
    want = [w for w in agent._words(label) if w not in _DULL and len(w) > 1]
    return any(w in have for w in want)


def in_words(text: str, said, more=()) -> bool:
    """The text, whole and in a row, in his own words (or in `more`: facts he told Jarvis);
    a number, a date or a time also when he said it in another form ("three" for 3)."""
    t, w = _squash(text), " ".join(agent._words(text))
    return bool(t) and any(f" {w} " in f" {' '.join(agent._words(s))} " or
                           len(t) >= 6 and t in _squash(s) or    # "wi-fi" for "wifi"
                           control_said.same(text, s)
                           for s in [*_his(said), *_earlier(said), *more])


def _number(s: str) -> float:
    n = float(re.sub(r"[^\d.]", "", s))
    return -n if s.strip().startswith("-") else n


def cell_in_words(value: str, said, more=()) -> bool:
    """A cell's value, exactly as he said it: a number by its size and sign, a formula letter
    for letter (its signs count), a text like any text."""
    if value.startswith("="):
        bare = lambda s: re.sub(r"\s+", "", s.lower())
        return any(bare(value) in bare(s) for s in _his(said))
    if re.fullmatch(r"\s*[+-]?\d[\d,]*(?:\.\d+)?\s*%?\s*", value):
        share = value.strip().endswith("%")
        return any(_number(value) in control_said.values(s) for s in _his(said)
                   if not share or re.search(r"%|per ?cent", s, re.I))
    return in_words(value, said, more)


_DICTATING = frozenset("""next new line lines row write type add put note bullet point points comma full stop period dash colon
heading paragraph and also then now please ok okay jarvis likho likh do agli nayi line""".split())


def _dictates(text: str, said) -> bool:
    """Is his line this text and nothing else but words of dictating ("new line, pay electricity bill")?"""
    from .control_live import judge
    t = " ".join(agent._words(text))
    for h in _his(said):
        s = f" {' '.join(agent._words(h))} "
        rest = set(s.replace(f" {t} ", " ", 1).split()) if t and f" {t} " in s else None
        # The whole line typed as it is: not when it is an order itself ("scroll down").
        if rest is not None and rest <= _DICTATING and (rest or judge(h) is None):
            return True
    return False


def _word(s: str, n: int = 60) -> str:
    s = " ".join(str(s or "").split())
    return s if len(s) <= n else s[:n - 1].rstrip() + "\u2026"


_TIME = re.compile(r"^\s*(?:(\d+)\s*:\s*)?(\d+)\s*:\s*(\d{1,2})\s*$")


def seconds(v) -> int | None:
    if isinstance(v, (int, float)) and not isinstance(v, bool):
        return int(v) if v >= 0 else None
    m = _TIME.match(str(v or ""))
    if m:
        return int(m[1] or 0) * 3600 + int(m[2]) * 60 + int(m[3])
    m = re.fullmatch(r"\s*(\d+)\s*", str(v or ""))
    return int(m[1]) if m else None


_CELL = re.compile(r"\$?([A-Z]{1,3})\$?([1-9]\d{0,6})", re.I)


def _col(name: str) -> int:
    n = 0
    for c in name.upper():
        n = n * 26 + ord(c) - 64
    return n


def _col_name(n: int) -> str:
    out = ""
    while n:
        n, r = divmod(n - 1, 26)
        out = chr(65 + r) + out
    return out


_IT = re.compile(r"\b(?:it|that|isko|ise|usko|use|wo|woh)\b", re.I)
_IT_ONLY = frozenset("""it that isko ise usko use wo woh make change set put write turn update correct to into as be now no not please ok
okay sorry actually wait and jarvis hey instead kar karo kardo do de dena dijiye likh likho nahi nahin ko bana banao""".split())


_MAKES = re.compile(r"^\W*(?:(?:no|actually|sorry|please|wait|and|ok|okay|hey|jarvis|now|nahi|nahin|can you|could you)\W+)*"
                    r"(?:make|change|set|update|turn|correct)\b|\b(?:kar|bana|badal) ?(?:o|do|de|dena|dijiye|dijiyega)\b", re.I)


def _changes(said) -> bool:
    """Does he order that a value is put in or changed? No question, no "don't"."""
    his = [s.replace("\u2019", "'") for s in _his(said)]
    if any(re.search(r"\b(?:don't|dont|do not|never|mat)\b", s, re.I) for s in his) or all(kinds.only_asks(s) for s in his):
        return False
    return bool(orders(said) or asks_writing(said) or any(_MAKES.search(s) for s in his))


def _names_cell(said, col: str, row: int) -> bool:
    return any(re.search(rf"\b{col}\W?{row}\b", s, re.I) for s in _his(said))


# Formulas that reach out of the workbook (a web address, another program).
_REACHES_OUT = re.compile(r"webservice|hyperlink|filterxml|rtd\s*\(|call\s*\(|register|\||https?:|"
                          r"\\\\|image\s*\(", re.I)
_RENAMES = re.compile(r"^(?:rename|call|name|change|give|save|title)\b|\bnaa?m\b|"
                      r"\brename kar", re.I)
_FAR = re.compile(r"\[|\\|\bindirect\s*\(", re.I)       # another file, or nobody can tell what
_EMPTIES = re.compile(r"\b(?:empty|clear|blank|remove|delete|erase|hata\w*|khali)\b", re.I)
_NEXT = re.compile(r"^\W*(?:next(?: page)?|go to (?:the )?next page|older(?: posts)?|"
                   r"next results|[\u203a\u00bb\u2192>])\W*$", re.I)
_AGO = re.compile(r"\b\d+ ?(?:s|secs?|seconds?|m|mins?|minutes?|h|hrs?|hours?)(?: ago)?\b|"
                  r"\bjust now\b", re.I)
# Buttons that are there to open a dialog.
_OPENS = re.compile(r"(?:\u2026|\.\.\.)\s*$|^\W*(?:save as|open|print|find|replace|options|"
                    r"settings|preferences|properties|new|insert|browse|choose|select|upload|"
                    r"attach|export|import|more|edit)\b", re.I)
_SEEK = re.compile(r"seek|progress|timeline|scrub|playback position|\btime\b", re.I)
_SYSTEM_DIR = re.compile(r"^[a-z]:[\\/](?:windows|program files(?: \(x86\))?|programdata|"
                         r"\$recycle\.bin|system volume information)(?:[\\/]|$)", re.I)


def _spec(name, text, props, required=()):
    return {"name": name, "description": text,
            "input_schema": {"type": "object", "properties": props,
                             "required": list(required)}}


_ID = {"type": "string", "description": "Id from elements or find, like e7."}


# A program by its whole path, or by any path when its name says that it is one. "./format" is a project's own script.
_BY_PATH = re.compile(r"(?:(?:[a-z]:|%\w+%|\$env:\w+|\\\\|[\\/](?=(?:usr|s?bin)[\\/]))[^\s\"']*[\\/]([^\s\\/\"']+)|"
                      r"[^\s\"']*[\\/]([^\s\\/\"']+\.(?:exe|com)))(?=\s|$)", re.I)


def _bare(part: str) -> str:
    """A command without what leads in to it, and its program without its folder and its quotes, so that the lists above
    see it: '"C:\\Windows\\System32\\sc.exe" stop x' is 'sc.exe stop x', without quotes too (2026-12-25)."""
    for _ in range(4):                           # "C:\...\cmd.exe /c C:\...\sc.exe stop x"
        at = _LEADS_IN.match(part)
        rest = part[at.end():] if at else part
        q = at.group()[-1:] if at and at.group()[-1:] in ("'", '"') else "\"'"       # none: the line was cut in a folder, "(x86)"
        m = re.match(rf"(?:[^\s{q}]*[\\/](?:[^{q}]*?[\\/])?)?([^\s\\/{q}]+)[{q}](?=[\s/]|$)", rest) or _BY_PATH.match(rest)
        if not m:
            return rest
        part = f"{m.group(m.lastindex)} {rest[m.end():].lstrip()}"
    return part


def command_does(text: str) -> str:
    """What a command line does that nobody can take back: "deletes", "off" (the PC), "unseen" (nobody can read what it
    runs), "lets in" (somebody gets a right), "uninstalls" (a program), "system" (a tool of Windows fetches, runs or
    changes something), "" = none of these."""
    text = _PROMPT.sub("", next((x for x in reversed(str(text or "").splitlines()) if x.strip()), ""))   # a window gives all it shows
    parts = [_LEADS_IN.sub("", p.strip()) for p in _NEXT_COMMAND.split(text)]
    parts += [b for b in (_bare(p.strip()) for p in _NEXT_COMMAND.split(text)) if b not in parts]      # only ever finds more
    return "deletes" if any(map(_DESTROYS.match, parts)) else "off" if any(map(_TURNS_OFF.match, parts)) else \
        "lets in" if any(map(_LETS_IN.match, parts)) else "unseen" if _UNSEEN.search(text) else \
        "uninstalls" if any(map(_TAKES_OFF.match, parts)) else "system" if any(map(_WINDOWS_TOOL.match, parts)) else ""


class Hands:
    """Part D of control mode. Hands(app, world, see); desk: the Windows side; known: () ->
    texts he told Jarvis about himself (his name, city), which may be typed when he asks."""

    def __init__(self, app=None, world=None, see=None, *, desk=None, known=None,
                 clock=time.monotonic, sleep=time.sleep):
        self.app, self.world, self.see = app, world, see
        self._desk, self.known = desk, known
        self.clock, self.sleep = clock, sleep
        self.wrote: Wrote | None = None
        self.lifted: Wrote | None = None             # ... and what an undo just took out again
        self._url: tuple = (0, "", "", -9.0)
        self._last_look: dict[int, float] = {}
        self._quiet: dict[str, tuple] = {}         # presses that showed nothing yet
        self._inbox = False                          # this call was in a mail, a chat ...
        self._held: list | None = None               # a dialog nobody expected: his words, when
        self._request: fetch.Request | None = None   # the downloads he asked for last
        self.filled: list[tuple] = []                # Excel cells written: book, col, row, when
        self.got: list[str] = []                     # files that arrived, by path
        self._sending: tuple | None = None           # the message that an OK was asked for
        self._stop = None                            # the cancel of an undo that runs
        self._wrong: set[str] = set()                # may be programs: opened with his OK
        self._brought: list[Brought] = []            # what came into a box without being typed
        self._copied: str | None = None              # what page Jarvis copied from last: its kind
        self._shown_him: set[tuple] = set()          # (site, text) he allowed to go there
        self._menu: RightMenu | None = None          # a right click's menu that is open

    @property
    def desk(self):
        if self._desk is None:
            self._desk = Desk()
        return self._desk

    # ---- for the core ----------------------------------------------------------------------

    def specs(self) -> list[dict]:
        s = {"type": "string"}
        return [
            _spec("click", "Press, open, tick or choose one thing in the page or app. Ticking and "
                  "choosing are safe to repeat: something already so stays so. A Download, "
                  "Save as or Export button works only when he asks for that file himself; the "
                  "result names the file that arrived.",
                  {"id": _ID, "how": {"type": "string",
                                      "enum": ["press", "double", "tick", "untick", "mouse", "right"],
                                      "description": "Default press. mouse: a real click, only "
                                                     "after press changed nothing. right: only shows "
                                                     "the thing's own menu, with ids to click next; when "
                                                     "he asks for a right click, or what he wants is "
                                                     "only in that menu."},
                   "option": {**s, "description": "For a drop-down: the entry to choose."}},
                  ["id"]),
            _spec("type_text", "Write text into a box, or where the cursor is when no id is given. "
                  "Only his words, or text he asked for. enter says whether it goes out.",
                  {"id": _ID, "text": s,
                   "mode": {"type": "string", "enum": ["replace", "add"],
                            "description": "Default: replace in a one-line box, add elsewhere."},
                   "place": {"type": "string", "enum": ["start", "end"],
                             "description": "Add it at the top or the end of a note or document."},
                   "enter": {"type": "boolean", "description": "true: Enter is pressed after it, so it is searched, "
                             "asked or sent: when he wants an answer or results, or says to send it. false: it only "
                             "stands there, when he asked to write or type it and not to send it."}},
                  ["text"]),
            _spec("fill", "Fill several boxes of a form in one go. value: text, true / false for "
                  "a tick box, or a drop-down's entry. Empty text empties a search box. Doesn't "
                  "submit it.",
                  {"fields": {"type": "array", "items": {
                      "type": "object", "properties": {
                          "id": _ID, "value": {"type": ["string", "boolean", "number"]}},
                      "required": ["id", "value"]}}}, ["fields"]),
            _spec("rewrite", "Replace the text you typed last with a new version of it (more "
                  "polite, bullet points, shorter). Touches nothing else in the box. Empty text "
                  "takes out exactly what you typed.",
                  {"text": s}, ["text"]),
            _spec("press_keys", "Press a key in the window in front: page keys, an app's own "
                  "letter keys, ctrl+plus / ctrl+minus (bigger, smaller), Enter, Escape, Tab.",
                  {"keys": {**s, "description": "Like \"escape\" or \"ctrl+plus\"."},
                   "times": {"type": "integer"}}, ["keys"]),
            _spec("scroll", "Scroll the page or list in front: by pages, to its top or end (it goes on by itself while more loads), to an "
                  "element, or until a text shows.",
                  {"to": {"type": "string", "enum": ["down", "up", "top", "end"]},
                   "pages": {"type": "number"}, "id": _ID,
                   "until": {**s, "description": "Stop where this text shows."}}),
            _spec("next_page", "Go to the next page of results or of a document.", {}),
            _spec("go_to_time", "Move the video on the page to a time.",
                  {"time": {**s, "description": "Like 2:00 or 1:02:30, or seconds."}}, ["time"]),
            _spec("slide", "Set a slider to a value, or make the window in front wider / taller "
                  "by moving one edge.",
                  {"id": _ID, "to": {"type": "number", "description": "On the slider's scale."},
                   "percent": {"type": "number"},
                   "edge": {"type": "string", "enum": ["left", "right", "top", "bottom"]},
                   "by": {"type": "integer", "description": "Pixels, outward; minus = inward."}}),
            _spec("cells", "Put a value or formula into a cell of the open Excel sheet, and copy "
                  "it down if asked.",
                  {"cell": {**s, "description": "Like C4."}, "value": s,
                   "down_to": {"type": "integer", "description": "Copy down to this row."},
                   "down": {"type": "boolean",
                            "description": "Copy down to the end of the table beside it."}},
                  ["cell", "value"]),
            _spec("rename_file", "Give a file or folder a new name; without a path, the one "
                  "selected in the folder in front, else the one just downloaded. The ending "
                  "(.pdf) stays.",
                  {"name": s, "path": s}, ["name"]),
        ]

    def run(self, name: str, args: dict, said: str = "", cancel=None) -> Done:
        if name not in _TOOLS:
            return Done(False, f"There is no tool {name!r} here.")
        self._ready_thread()
        args = {k: v for k, v in dict(args or {}).items() if not str(k).startswith("_")}
        job = Job(said, cancel)
        held = self._held
        if held is not None:
            # Something came up that nobody expected: the rest of the same reply was planned
            # without it. After a look (a later reply) the steps go on.
            if held[0] is said and self.clock() - held[1] < HELD_S:
                held[1] = self.clock()
                self._inbox = False
                return self._no_secrets(Done(
                    False, f"Not run: \"{held[2]}\" came up first. Look, then decide again.",
                    untrusted=True), said)
            self._held = None
        if self._menu is not None and not (name == "press_keys" or name == "click" and str(
                args.get("id") or "").strip() in self._menu.ids and args.get("how") != "right"):
            self.order_ends()                        # it goes on somewhere else
        return self._run(name, args, job)

    def _run(self, name: str, args: dict, job: Job) -> Done:
        self._inbox = False
        done = self._do(name, args, job)
        if self._menu is not None and job.sent and args.get("how") != "right":
            done = self._after_entry(name, args, done)
        return self._no_secrets(done, job.said)

    def _no_secrets(self, done: Done, said: str = "") -> Done:
        """No code, password or full account number in what goes back or into the box; the
        step's fingerprint is made of the real words. In a mail, a chat, an SMS or a
        notification a short number that says nothing about itself may be a code: it is hidden
        in what goes back and in a list to choose from, not in the question he says yes to."""
        for part in ("text", "ask", "halt"):
            t = getattr(done, part)
            t = control_see.mask(t, True) if part != "ask" or done.need == "choice" else _he_reads(t, said)
            if part != "ask" or done.need == "choice":
                t = self._no_codes(t, said)
            setattr(done, part, t)
        if done.step is not None:
            done.step = replace(done.step, line=_he_reads(done.step.line, said))
        return done

    def _no_codes(self, text: str, said: str) -> str:
        """The numbers that he said himself stay."""
        if not re.search(r"\d", text or ""):
            return text
        if not self._inbox:
            try:
                self._place(int(self.desk.foreground() or 0))        # what came up since
            except Exception:
                log.debug("hands: which page is it?", exc_info=True)
        if not self._inbox:
            return text
        his = [w for w in dict.fromkeys(re.findall(r"\w*\d\w*", " ".join(_his(said))))][:200]
        for i, w in enumerate(his):
            text = re.sub(rf"(?<!\w){re.escape(w)}(?!\w)", chr(0xE000 + i), text)
        text = control_see.mask(text, True, inbox=True)
        for i, w in enumerate(his):
            text = text.replace(chr(0xE000 + i), w)
        return text

    def _do(self, name: str, args: dict, job: Job) -> Done:
        self._sending = None
        try:
            self._check_stop(job)
            if name not in gate.WEIGHED:             # a way to act that nobody weighed
                self._need(job, "unknown", f"Do \"{_word(name)}\": I don't know what it does", name)
            return self._run_undoable(getattr(self, "_t_" + name)(job, args))
        except Ask as a:
            return self._waits(name, args, job, a)
        except Him as h:
            return self._his(h)
        except Which as w:
            return Done(False, str(w), ask=str(w), need="choice", untrusted=True)
        except Stopped as e:
            return Done(False, str(e) or "Stopped.")
        except agent.Refused as e:
            return Done(False, str(e))
        except (KeyError, TypeError, ValueError) as e:
            log.info("hands: %s: bad arguments (%s)", name, type(e).__name__)
            if job.sent:
                return _maybe(Done(False, MAYBE))
            return Done(False, f"{name} can't be done with those values.")
        except Exception:
            log.exception("hands: %s failed", name)
            if job.sent:
                return _maybe(Done(False, MAYBE))
            return Done(False, "That didn't work: the app didn't take it.")

    def _run_undoable(self, done: Done) -> Done:
        """Its undo stops at "terminate" too."""
        fn = done.undo
        if fn is None or getattr(fn, "stops", False):
            return done

        def undo(cancel=None):
            was, self._stop = self._stop, cancel or self._stop
            self._inbox = False
            try:
                return self._no_secrets(fn())
            finally:
                self._stop = was
        undo.stops = True
        done.undo = undo
        return done

    def _waits(self, name: str, args: dict, job: Job, a: Ask) -> Done:
        """Kind B: nothing done yet. go() does this one thing, once, everything checked again;
        the elements are the ones he was asked about, not whatever has their id by now."""
        had, els, used = tuple(job.seen), dict(job.els), []

        def go(cancel=None) -> Done:
            if used:
                return Done(False, "That was done already.")
            used.append(1)
            self._ready_thread()
            return self._run(name, args, Job(job.said, cancel or job.cancel, (*had, a.key),
                                             self._fresh(els),
                                             skip=cancel is None and job.stopped()))

        def now() -> str:
            self._ready_thread()
            probe = Job(job.said, None, had, self._fresh(els), probe=True)
            try:
                getattr(self, "_t_" + name)(probe, args)
            except Ask as b:
                return _print(b.key)
            except Exception:
                log.debug("hands: what he was asked about is gone")
            return ""
        return Done(False, "Not done yet: it waits for his yes.", ask=a.line, go=go,
                    step=Step("B", a.line, _print(a.key), a.money, a.for_good, now=now, must=control_tier.few(),
                              **{**self._where(job), **a.about}))

    def unnamed(self, name: str, args: dict, said, cancel=None) -> tuple[bool, str, Done | None]:
        """A step that Claude didn't foresee when it read the page: (does he order this press by what the
        control says?, the step in words for him, the question it has of its own). It only looks. An
        "allowed" from before never answers that question: nobody had thought of this step then."""
        if name == "click" and args.get("how") == "right":
            return True, "", None                    # it shows a menu and does nothing
        self._ready_thread()
        job, fits, line, own = Job(said, cancel, probe=True), False, "", None
        try:
            if name == "click":
                el = self._el(job, args.get("id"))
                now, p = self._live(el), self._place(el.hwnd)
                label = str(args.get("option") or self._label(now) or now.help or "")
                what = f"\"{_word(control_see.mask(label))}\"" if label else "a button without a name"
                fits = now.role == "EditControl" or bool(label) and (self._ordered(job, label) or not args.get(
                    "option") and self._picks(job, el, now, p, label) or now.role in gate.SWITCHES and any(
                        gate.stays_in(label, s) for s in _his(said)))
                line = f"Press {what} {'on' if p.host else 'in'} {p.name}"
            elif name == "press_keys":
                p = self._place(int(self.desk.foreground() or 0))
                line = f"Press {_word(str(args.get('keys') or 'a key'))} in {p.name}"
            if name in ("click", "press_keys", "type_text", "fill") and args.get("how") != "double":
                getattr(self, "_t_" + name)(job, dict(args))
        except Ask as a:
            own = self._waits(name, args, Job(said, cancel, els=dict(job.els), seen=list(job.seen)), a)
        except Exception as e:                       # it says so itself when it is really run
            log.debug("hands: nothing to ask about %s (%s)", name, type(e).__name__)
        if name == "press_keys" and line and own is None:
            own = self._this_window(name, args, said, line)
        return fits, line, own

    def _this_window(self, name: str, args: dict, said, line: str) -> Done:
        """A yes to keys that need none of their own: for the window he was asked about only."""
        def at() -> str:
            self._ready_thread()
            try:
                hwnd = int(self.desk.foreground() or 0)
                p = self._place(hwnd)
                return _print((hwnd, p.exe, p.host, _plain_title(p.title)))
            except Exception:
                log.debug("hands: which window is it?", exc_info=True)
                return ""
        was, used = at(), []

        def go(cancel=None) -> Done:
            if used:
                return Done(False, "That was done already.")
            used.append(1)
            if not was or at() != was:               # another window came up: asked anew, with it
                return self.unnamed(name, args, said, cancel)[2] or Done(False, CHANGED)
            return self._run(name, args, Job(said, cancel))
        return Done(False, "Not done yet: it waits for his yes.", ask=line, go=go,
                    step=Step("B", line, was, now=at, easy="do"))

    def _where(self, job: Job) -> dict:
        """What the page or app of this step is called, and is it one Jarvis knows as such: a
        web page may call itself anything."""
        try:
            hwnd = next((e.hwnd for e in job.els.values()), 0) or int(self.desk.foreground() or 0)
            p = self._place(hwnd)
        except Exception:
            log.debug("hands: which page is it?", exc_info=True)
            return {}
        if p.host:
            return {"place": _of_site(p.host), "known": any(
                agent._on(p.host, h) for h in (*agent.CHAT_HOSTS, *agent.MAIL_HOSTS))}
        if p.exe in agent.BROWSERS:
            return {}
        names = (*(_APP_NAMES.get(p.exe) or ()), p.name, re.sub(r"\.exe$", "", p.exe))
        return {"place": tuple(dict.fromkeys(n for n in names if n)), "known": True}

    def _his(self, h: Him) -> Done:
        return Done(False, "Only he can do this part.", ask=h.line, need="him",
                    step=Step("C", h.line, ready=h.ready))

    def _fresh(self, els: dict) -> dict:
        """The same controls, with the names they have now: a changed one is asked anew."""
        out = {}
        for eid, el in els.items():
            now = self.desk.live(el.ref)
            same = now is not None and now.role == el.role
            out[eid] = replace(el, name=now.name, row=self._row(el.ref)) if same else el
        return out

    def _ready_thread(self) -> None:
        prepare = getattr(self.desk, "prepare", None)
        if prepare:
            prepare()

    # ---- asking ----------------------------------------------------------------------------

    def _need(self, job: Job, kind: str, line: str, *key, money: bool = False,
              for_good: bool = False, about: dict | None = None, sure: bool = False) -> None:
        """A step of kind B: go on when he allowed exactly this, else ask. about: what it acts
        on, by its names on the live screen; without it an "allowed" in his order never counts.
        sure: he is asked in "few" too."""
        job.asked = True
        if job.carry and kind not in ("delete", "download", "unsaved", "key", "type"):
            about = None                             # words he hasn't seen: a fresh yes
            if _squash(job.carry) not in _squash(line):
                line += ", with " + ("a text that was put there, not typed" if job.pasted else
                                     "words from what I read") + f": {_quoted(job.carry)}"
        key = (kind, line, *key)
        if job.trust:
            return
        if not sure and not job.carry and control_tier.goes(kind, money, for_good, str(getattr(job.said, "leads_to", "") or "")):
            job.seen.append(key)                     # only the riskiest steps are asked about
            return
        if key not in job.ok:
            if not job.probe:
                log.info("hands: he is asked, kind %s%s%s", kind, ", money" if money else "", ", for good" if for_good else "")
            raise Ask(line, key, money, for_good, about)
        job.seen.append(key)

    def _may_do(self, job: Job) -> None:
        """Right before anything is done: a probe ends here, and so does an OK for something
        that didn't come up again."""
        if job.probe:
            raise Stopped("Nothing to ask.")
        if any(k not in job.seen for k in job.ok):
            raise agent.Refused(CHANGED)

    def _his_text(self, job: Job, text: str, place: Place, box: str, label: str,
                  el: El | None = None) -> bool:
        """May this be typed at once: does he order writing, or are it his own words?"""
        said, facts = job.said, self._facts()
        if self._rewrites(job, text, place, box, el):
            return True                              # undone in one step, and nothing is sent by it
        if box in ("other", "note") and not getattr(said, "unsure", False) and (
                his_amount(text, said) and (
                    _AMOUNT_BOX.search(kinds.clean(label)) or _NO_LABEL.fullmatch(label) or
                    self.wrote is not None and el is not None and
                    self.wrote.host == place.host and self._box_of(self.wrote, el)) or
                # What he ordered to write before, and it isn't written yet.
                not _ONLY_AMOUNT.fullmatch(text) and
                not all(kinds.only_asks(s) for s in _his(said)) and
                any(orders_text(t) and in_words(text, t) for t in _earlier(said))):
            return True                              # nothing is paid or sent by it
        if getattr(said, "unsure", False) or box == "terminal":
            return False
        if box == "note" and not _ONLY_AMOUNT.fullmatch(text) and not getattr(said, "secret", False) and \
                self._local(place) and not control_meant.only_asks(said) and not any(
                    kinds.only_asks(s) or control_meant.elsewhere(s.lower()) or _NOT_THAT.match(s) for s in _his(said)):
            return True                              # his own open text on this PC: taken back in one step
        if box in ("other", "note") and not _ONLY_AMOUNT.fullmatch(text) and \
                not all(kinds.only_asks(s) for s in _his(said)) and \
                (_dictates(text, said) or box == "note" and not _squash(text)):
            return True                              # his own words, or a full stop: undone in one step
        if box in ("search", "ai") and _tells(text, said, facts):
            return False                             # it would go out with the next Enter
        if in_words(text, said, facts) and names(said, label) or el is not None and box == "other" and \
                not all(kinds.only_asks(s) for s in _his(said)) and self._fits_only_here(text, said, el, label, place):
            return True                              # what he just said, in the box it is for: nothing is sent by it
        return orders_text(said) or \
            box in ("search", "ai") and agent.ungrounded(text, " ".join(
                [*_his(said), *_earlier(said), *facts])) is None

    def _fits_only_here(self, text: str, said, el: El, label: str, p: Place) -> bool:
        """A value he just said ("from mein Pune, to mein Goa", "we are six") for an empty box of a form: does he call the
        box by its name, a little word too ("From"), or is it the only empty one that such a value fits?"""
        if not in_words(text, said) or _HIS_OWN.search(label or ""):
            return False
        live = self.desk.live(el.ref)
        if live is None or (live.value or "").strip():
            return False                             # what stands there would go
        words, own = {w for s in _his(said) for w in agent._words(s)}, agent._words(label or "")
        if own and own[0] in words and own[0] in ("from", "to", "for", "in", "on", "date", "name") and any(
                re.search(rf"\b{own[0]}\b(?:\W+(?:mein|me|main|is|ko|se|should be|will be))?\W+{re.escape(' '.join(agent._words(text)))}\b",
                          " ".join(agent._words(s))) for s in _his(said)):
            return True
        if not any(_only_the_value(part, text, label) for s in _his(said) for part in kinds._CLAUSES.split(s)):
            return False                             # "I told him to write the report" says no value
        number, fits = re.search(r"\d", text) is not None, []
        try:
            for ref, name, _ in self.desk.controls(p.hwnd, *EDIT)[:60]:
                now = self.desk.live(ref)
                if now is None or now.password or (now.value or "").strip() or self._box(
                        El("box", ref, p.hwnd, name, now.role), now, p)[0] != "other":
                    continue
                counts = bool(_COUNTS.search(name or ""))
                if counts == number or not number and not name:
                    fits.append(ref)
        except Exception:
            log.debug("hands: couldn't read the boxes", exc_info=True)
            return False
        return len(fits) == 1 and (fits[0] is el.ref or self._one(fits[0], el.ref))

    def _local(self, p: Place) -> bool:
        """Is this a text open in a program on this PC that nobody else sees change: not a OneNote page, not a
        Word or PowerPoint file that is saved online as he types? What can't be told is not."""
        if p.host or p.page != "ok" or p.exe not in DOCS - {"onenote.exe"}:
            return False
        if p.exe in ("notepad.exe", "wordpad.exe"):
            return True
        try:
            return getattr(self.desk, "online", lambda *a: None)(p.exe, p.title) is False
        except Exception:
            log.debug("hands: couldn't tell where the document is saved", exc_info=True)
            return False

    def local_text(self, args: dict, said) -> bool:
        """Would this type_text only add to such a text? It only looks (control_brain)."""
        self._ready_thread()
        try:
            job = Job(said, None, probe=True)
            if args.get("id"):
                el = self._el(job, args["id"])
            else:
                ref, hwnd = self.desk.focused_ref(), int(self.desk.foreground() or 0)
                f = self.desk.live(ref)
                el = El("cursor", ref, hwnd, f.name, f.role)
            now, p = self._live(el), self._place(el.hwnd)
            return self._typable(job, el, now, p, str(args.get("text") or "")) == "note" and self._local(p)
        except Exception:                            # it says so itself when it is really run
            return False

    def last_text(self) -> str:
        """What was typed last for him, also when it was just taken out to be written anew."""
        w = self.wrote or self.lifted
        return w.text if w is not None else ""

    def version_of(self, name: str, args: dict, said) -> str:
        """The text of his that this step puts a new version in the place of, "" when it does no such thing.
        It only looks (control_brain holds the two against each other)."""
        w = self.wrote or self.lifted
        if w is None or not w.text.strip() or name not in ("type_text", "rewrite"):
            return ""
        if name == "rewrite":
            return w.text
        self._ready_thread()
        try:
            if args.get("id"):
                el = self._el(Job(said, None, probe=True), args["id"])
                ref, one = el.ref, el.role in EDIT and not self._live(el).lines
            else:
                ref, one = self.desk.focused_ref(), False
            if ref is None or not (w.el.ref is ref or w.el.ref == ref or self._one(w.el.ref, ref)):
                return ""
        except Exception:                            # it says so itself when it is really run
            return ""
        mode = args.get("mode") or ("replace" if one else "add")
        return w.text if self.wrote is None or mode == "replace" else ""

    def _rewrites(self, job: Job, text: str, place: Place, box: str, el: El | None) -> bool:
        """Is this the text typed just before for him in this very box, in a new version (a word put
        right, shorter, more polite, another language)? That is his text and his to change. Not with a
        page's words (Said.foreign), not an amount, and not when he only asks something."""
        said, w = job.said, self.wrote or self.lifted
        return w is not None and el is not None and bool(w.text.strip()) and \
            box not in ("search", "ai", "terminal", "secret", "address") and \
            (w.el.hwnd, w.host) == (el.hwnd, place.host) and self._box_of(w, el) and \
            not getattr(said, "secret" if box == "note" and self._local(place) else "foreign", False) and \
            not getattr(said, "unsure", False) and \
            not _ONLY_AMOUNT.fullmatch(text) and wants_change(said) and \
            (self.wrote is None or job.swaps)

    def _may_write(self, job: Job, text: str, place: Place, box: str, label: str,
                   el: El | None = None) -> None:
        if not self._his_text(job, text, place, box, label, el):
            where = f"\"{label}\" on {place.name}" if label else place.name
            self._need(job, "type", f"Type \"{text}\" into {where}", place.hwnd, place.host)

    def _facts(self) -> list[str]:
        """What he told Jarvis to remember about himself (his name, his city)."""
        try:
            if self.known is None:
                return [str(f) for f in self.app.memory.data.get("facts") or ()] if self.app \
                    else []
            return [str(t) for t in self.known()]
        except Exception:
            log.debug("hands: no facts about him", exc_info=True)
            return []

    # ---- reading things --------------------------------------------------------------------

    def _el(self, job: Job, eid) -> El:
        eid = str(eid or "").strip()
        if eid in job.els:
            return job.els[eid]
        ref, hwnd, tip = _control(self.see, eid)
        now = self.desk.live(ref)
        if now is None:
            raise agent.Refused(f"{eid} is gone: the page changed. List the elements again.")
        el = job.els[eid] = El(eid, ref, hwnd or int(self.desk.foreground() or 0), now.name,
                               now.role, self._row(ref), tip)
        return el

    def _row(self, ref) -> str:
        """The row's text, without what changes by itself ("5 min ago")."""
        return _AGO.sub("", " ".join(str(self.desk.row(ref) or "").split()))

    def _live(self, el: El) -> Live:
        now = self.desk.live(el.ref)
        if now is None:
            raise agent.Refused(f"\"{_word(el.name) or el.id}\" is gone: the page changed.")
        if now.role != el.role or (agent.norm_text(now.name) or now.name) != \
                (agent.norm_text(el.name) or el.name):
            raise agent.Refused(f"That is not \"{_word(el.name) or el.id}\" any more (now "
                                f"\"{_word(now.said())}\"), so I didn't touch it. Look again.")
        if el.row and self._row(el.ref) != el.row:
            raise agent.Refused(f"\"{_word(now.said())}\" belongs to another row now, so I left "
                                "it. Look again.")
        if not now.enabled:
            raise agent.Refused(f"\"{_word(now.said())}\" is greyed out right now.")
        return now

    def _place(self, hwnd: int) -> Place:
        """The window's page, judged now. Its address is read again when the title changed or
        after 2 s (reading it is the slow part)."""
        d = self.desk
        exe, title = (d.exe(hwnd) or "").lower(), d.title(hwnd) or ""
        url = ""
        if exe in agent.BROWSERS:
            h, t, u, at = self._url
            if (h, t) == (hwnd, title) and u and self.clock() - at < 2.0:
                url = u
            else:
                url = d.url(hwnd) or ""
                if not url and h == hwnd and t == title:
                    url = u                          # full screen hides the address bar
                self._url = (hwnd, title, url, self.clock())
        page, why = agent.classify(exe, title, url)
        host, parts, _ = agent._host_path(url) if url else ("", [], "")
        page = kinds.page_of(page, host)
        # Codes arrive there; it holds for this call, also when the window is gone after it.
        self._inbox = self._inbox or page in ("chat", "look") or _codes_come(exe, title, url)
        return Place(hwnd, exe, title, agent.page_host(url) if url else "", page, why,
                     tuple(d.rect(hwnd)), kinds.care_of(exe, host, parts, title, page),
                     kinds.deal_page(url, title), kinds.cart_page(url, title))

    def _texts(self, hwnd: int) -> list[str]:
        """What the window shows, for the line he reads. In memory only."""
        try:
            return [t for t in self.desk.texts(hwnd) if str(t or "").strip()]
        except Exception:
            log.debug("hands: couldn't read the window's texts", exc_info=True)
            return []

    def _box(self, el: El, now: Live, p: Place) -> tuple[str, dict]:
        """What typing here would be (typer.box_kind), and the box as typer knows it."""
        f = {"type": now.role, "name": now.name, "aid": now.aid, "cls": now.cls,
             "help": now.help, "ltype": now.kind, "password": now.password, "hwnd": p.hwnd,
             "rect": now.rect, "value": now.value, "value_ok": now.readonly is not None,
             "readonly": now.readonly}
        kind = typer.box_kind(f, p.exe, p.host and f"https://{p.host}/", p.page, p.rect)
        if kind == "secret" and not now.password and not _HIS_OWN.search(
                f"{now.name} {now.aid} {now.help}"):
            kind = "other"                           # a UPI id, an IBAN: he may have it typed
        if kinds.terminal(p.exe):
            kind = "terminal"
        if not kind and now.role == "DocumentControl" and p.exe in DOCS:
            kind = "other"                           # Word's page doesn't say it takes text
        return kind, f

    # ---- before, during and after one action -------------------------------------------------

    def _check_stop(self, job: Job) -> None:
        if job.stopped():
            raise Stopped("Stopped.")

    def _his_turn(self, job: Job) -> None:
        """He is using the mouse or keyboard: wait for him, a little."""
        self._may_do(job)
        self._check_stop(job)
        from . import progress
        if progress.hold():                          # control mode's own pause
            self._check_stop(job)
        end = self.clock() + BUSY_S
        while self.desk.his_input() < QUIET_S:
            if self.clock() >= end:
                raise Stopped(BUSY)
            self.sleep(POLL_S)
            self._check_stop(job)

    def _still_free(self, job: Job, hwnd: int) -> None:
        """Right before a click or a key: he isn't using the PC and the window is in front."""
        self._check_stop(job)
        if self.desk.his_input() < QUIET_S:
            raise Stopped(BUSY)
        self._front(hwnd)

    def _front(self, hwnd: int) -> None:
        d, m = self.desk, self._menu
        fg = int(d.foreground() or 0)
        if not d.same_window(fg, hwnd) and not (m is not None and m.el.hwnd == hwnd and fg in m.windows):
            raise Stopped(MOVED_ON)

    def _as_planned(self, job: Job) -> None:
        """Keys without an id go to whatever is in front: still what Claude saw there?"""
        saw, now = getattr(job.said, "front", ""), getattr(self.world, "front_id", None)
        if isinstance(saw, str) and saw and callable(now) and (now() or saw) != saw:
            raise Stopped(MOVED_ON)

    def _bring(self, job: Job, hwnd: int) -> None:
        """Mouse and keys go to what is in front: the element's own window, or nothing."""
        self._may_do(job)
        d = self.desk
        if job.raise_it and not d.same_window(int(d.foreground() or 0), hwnd):
            if not d.bring_up(hwnd):
                raise agent.Refused("Its window isn't in front and couldn't be brought there.")
        self._front(hwnd)

    def _act(self, job: Job, hwnd: int, do, el: El | None = None, now: Live | None = None,
             start_s: float = START_S) -> Settle:
        """do(), then wait until its result shows and holds still."""
        d = self.desk
        a = d.look(hwnd)
        if self.clock() - self._last_look.get(hwnd, -99.0) > 5.0:
            self.sleep(0.035)                        # one frame of a video: does it play?
        self._his_turn(job)
        if el is not None:
            fresh = self._live(el)
            if now is not None and fresh.name != now.name:
                raise agent.Refused("It changed at the last moment, so I didn't touch it.")
            now = fresh
        b = d.look(hwnd)
        s = Settle(b, Settle.cells(a, b), now.facts() if now else None)
        s.live, s.ref = now, el.ref if el is not None else None
        self._check_stop(job)
        try:
            do()
        except (Ask, Stopped, agent.Refused):
            raise                                    # it says itself how far it got
        except Exception:
            job.sent = True
            raise
        job.sent = True
        t0 = self.clock()
        while True:
            self.sleep(POLL_S)
            t = self.clock()
            live = d.live(el.ref) if el is not None else None
            s.add(d.look(hwnd), live.facts() if live else None, t)
            s.live = live
            if s.done(t) or t - t0 >= (SETTLE_S if s.changed else start_s) or (
                    job.stopped() and t - t0 >= 0.4):    # what it did is still told
                break
        self._last_look[hwnd] = self.clock()
        if el is not None and el.row and s.live is not None:
            el.row = self._row(el.ref)               # "unread" went out of it: still its row
        if s.changed:
            self._url = (0, "", "", -9.0)
        forget = getattr(self.see, "forget", None)
        if callable(forget):
            forget()                                 # what was read ahead is old now
        s.ms = round((self.clock() - t0) * 1000)
        return s

    @staticmethod
    def _titled(p: Place) -> str:
        return _shown(p.exe, p.title, p.page in ("chat", "look"))

    def _happened(self, s: Settle, p: Place) -> str:
        """What truly changed, in a few words (a title is read from the screen)."""
        if "window" in s.what:
            t = _shown(self.desk.exe(s.last.front), s.last.title)
            return f"\"{_word(t)}\" is in front now" if t else "another window is in front now"
        if "title" in s.what:
            t = _shown(p.exe, s.last.title)
            return f"the page is now \"{_word(t)}\"" if t else "another page is open now"
        live = getattr(s, "live", None)
        if "control" in s.what and live is not None:
            return f"it now says \"{_word(live.said())}\"" if live.name != s.facts0[0] else \
                "it changed"
        return "something moved, not confirmed"      # pixels only: that proves little

    def _surprise(self, job: Job, s: Settle, done: Done, expected: bool = False) -> Done:
        """A dialog nobody expected came up: what was planned after this step waits."""
        if "window" in s.what and not expected and self.desk.is_dialog(s.last.front):
            title = _word(_shown(self.desk.exe(s.last.front), s.last.title)) or "a dialog"
            self._held = [job.said, self.clock(), title]
            done.halt = f"\"{title}\" came up"
        return done

    # ---- click -------------------------------------------------------------------------------

    @staticmethod
    def _label(now: Live) -> str:
        return now.name or re.sub(r"(?<=[a-z])(?=[A-Z])|[_-]+", " ", now.aid)

    def _judge(self, job: Job, el: El, now: Live, p: Place, what: str = "",
               fetching: bool = False) -> None:
        """_judge_it, and a button that would take a page's words in a box here along asks."""
        text = "" if fetching else self._carried(job, p)
        if text and not (kinds.takes(self._label(now) or now.help, now.role) or
                         _holds(now.name, text)):
            text = ""                                # a menu, a tab, play, another link
        job.carry, job.asked = text, False
        try:
            self._judge_it(job, el, now, p, what, fetching)
            if text and not job.asked:
                name = _word(now.name or control_see.mask(now.help))
                self._carry(job, p, text, f"Press \"{name}\"" if name else
                            "Press a button without a name", now.role, now.name)
        finally:
            job.carry = ""

    def _carry(self, job: Job, p: Place, text: str, do: str, *key) -> None:
        self._need(job, "carries", f"{do} {'on' if p.host else 'in'} {p.name}: it sends "
                                   f"{_quoted(text)}, " + (
                                       "which was put there, not typed" if job.pasted else
                                       "with words from what I read"),
                   p.hwnd, p.host, *key, text)
        self._told(job, p, text)

    def _told(self, job: Job, p: Place, text: str) -> None:
        """He allowed this very text to go to this site: not asked a second time."""
        if not job.probe:
            self._shown_him.add((p.host or p.exe, _squash(text)))
            self._brought = [b for b in self._brought if b.text or (b.hwnd, b.host) != (
                p.hwnd, p.host)]

    def _carried(self, job: Job, p: Place) -> str:
        """The text with a page's words that stands in a box of this window now, whole: typed
        (Said.borrowed) or come there in another way (Brought); "" when none does. A box that
        can't be read: what was put there last."""
        known = {t for at, t in self._shown_him if at == (p.host or p.exe)}
        texts = [t for t in getattr(job.said, "borrowed", ()) or () if _squash(t)]
        came = [b for b in self._brought if (b.hwnd, b.host) == (p.hwnd, p.host) and not b.fine]
        came = [b for b in came if not b.text or not any(_squash(b.text) in k for k in known)]
        texts = [t for t in texts if not any(_squash(t) in k for k in known)]
        if control_tier.few() and not control_meant.only_asks(job.said):
            came = []                            # his order is the yes for what he had put there (message 378)
        got, job.pasted = self._standing(p, texts), False
        if not got and came:
            got, job.pasted = self._standing(p, [b.text for b in came if b.text], True), True
        if not got and any(not b.text for b in came):
            return _UNREAD
        return got

    def _standing(self, p: Place, texts: list[str], whole: bool = False) -> str:
        """The first of these texts that stands in a box of this window; whole: all that is in
        that box, for a text that is only a part of what goes out."""
        w, held = self.wrote, []
        try:
            for ref, _, _ in self.desk.controls(p.hwnd, *EDIT, "ComboBoxControl")[:80]:
                live = self.desk.live(ref)
                if live is not None and not live.password:
                    held.append(live.value or "")
        except Exception:
            log.debug("hands: couldn't read the boxes", exc_info=True)
        if w is not None and (w.el.hwnd, w.host) == (p.hwnd, p.host):
            live = self.desk.live(w.el.ref)
            if live is not None:
                held.append(w.text if live.value is None else live.value)
        for t in texts:
            a = _squash(t)
            for v in held:
                b = _squash(v)
                if a and (a == b or len(a) > 3 and a in b):
                    return v if whole else t
                if len(b) > 5 and b in a:            # the box kept only a part of it
                    return v
        return ""

    # ---- what comes into a box without being typed -------------------------------------------

    def _cursor_box(self, ref=None) -> tuple | None:
        """(the box the cursor is in, its text), None when it is in none."""
        try:
            ref = self.desk.focused_ref() if ref is None else ref
            now = self.desk.live(ref) if ref is not None else None
        except Exception:
            log.debug("hands: couldn't read the box with the cursor", exc_info=True)
            return None
        if now is None or now.password or now.role not in EDIT and now.role != "DocumentControl":
            return None
        return ref, now.value

    def _came(self, job: Job, p: Place, before: tuple | None, label: str = "",
              pasted: bool = False) -> None:
        """After a key or a click: did a text come into the box that nobody typed? It counts as a
        page's words, unless it is his own, he ordered it, or the button itself showed it."""
        now = self._cursor_box()
        if now is None:
            return
        same = before is not None and (before[0] is now[0] or self._one(before[0], now[0]))
        if not same and not pasted:
            return                                   # another page, with its own words in it
        old = before[1] if same else ""
        text = _gained(old or "", now[1] or "") if now[1] is not None else \
            (self._clip() if pasted else "")
        if now[1] is not None and not text or now[1] is None and not pasted:
            return
        a, b = _squash(text), _squash(label)
        if a and (b and (a in b or b in a and len(b) > 3) or in_words(text, job.said, ())):
            return
        self._brought = [*self._brought, Brought(p.hwnd, p.host, text, self._his_paste(
            job) if pasted else False)][-20:]

    def _box_of(self, w: Wrote, el: El) -> bool:
        """Is this the box that text went into? Windows gives the same box another handle each time it is
        asked where the cursor is, so the handles alone don't say it."""
        return w.el.ref is el.ref or w.el.ref == el.ref or self._one(w.el.ref, el.ref)

    def _one(self, a, b) -> bool:
        try:
            return bool(self.desk._same(a, b))
        except Exception:
            return False

    def _his_paste(self, job: Job) -> bool:
        """He orders pasting, and it isn't a private page that Jarvis copied: that he sees first."""
        return self._copied != "private" and any(_PASTES.search(s) for s in _his(job.said))

    def _clip(self, whole: bool = False) -> str:
        """The text on the clipboard, read only when Jarvis is about to paste it: never logged or
        kept in a file. "" when there is none, or a password program marked it as secret."""
        try:
            text = str(self.desk.clipboard() or "")
            return text if whole else text.strip()
        except Exception:
            log.debug("hands: couldn't read the clipboard", exc_info=True)
            return ""

    def _copying(self, p: Place) -> None:
        self._copied = "private" if p.page in ("look", "chat", "blocked") or \
            p.care in ("money", "account") or self._inbox else "page"

    _typed_there = (0, "")                       # (window, what went into its command line since the last Enter)
    _blind_enter = 0                             # the command window whose line nobody could read when Enter was about to be pressed

    def _into_terminal(self, p: Place, text: str) -> None:
        """Most command windows don't tell what stands in their line, so it is kept until Enter, in memory only."""
        hwnd, old = self._typed_there
        self._typed_there = (p.hwnd, (old if hwnd == p.hwnd else "") + text)

    def _may_paste(self, job: Job, p: Place, el, now, kind: str) -> None:
        """Pasting is typing: the same question as for a typed text, with the text. In a box that
        sends while he types (a search with suggestions, the address bar) a page's words are gone
        with the paste itself."""
        text = self._clip()
        if kind == "terminal" and text:
            whole = self._clip(True)
            if any(map(command_does, whole.splitlines()[:whole.count("\n")])):
                raise agent.Refused("Not pasted: a command window runs each line of it at once, and one of them deletes, turns the PC off or "
                                    "runs what nobody can read. Type the one that he wants with type_text.")
            if not job.probe:
                self._into_terminal(p, text)
        label = _word(now.name, 40) if now is not None else ""
        where = (f"\"{label}\" {'on' if p.host else 'in'} " if label else "") + p.name
        if text and in_words(text, job.said, ()) or self._his_paste(job):
            return
        if not text:
            if not kind:
                self._need(job, "type", f"Paste what is on the clipboard into {where}: I can't "
                                        "read what it is", p.hwnd, p.host)
            return                                   # what it was shows in the box, and then asks
        live = kind == "address" or kind == "search" and (p.host or p.exe not in _AT_HOME)
        if not live and (kind in ("search", "ai", "chat", "public") or
                         kind and orders_text(job.said)):
            return                                   # it goes out with Enter or Send, and asks then
        self._need(job, "type", f"Paste {_letter([text])} into {where}" + (
            ": it may be sent while it is typed" if live else ""), p.hwnd, p.host, text)
        self._told(job, p, text)

    # ---- the boxes a button belongs to -------------------------------------------------------

    def _drafts(self, p: Place, el: El | None) -> tuple[list[tuple], bool]:
        """([(text, box name, ref)] that this button takes along, is that sure?): the texts in the
        boxes of its own form, the smallest part of the page around it with a box. Where that
        can't be told, all the texts that stand in a box here, and False."""
        got, w = [], self.wrote
        w = w if w is not None and (w.el.hwnd, w.host) == (p.hwnd, p.host) else None
        try:
            boxes = [(r, n) for r, n, _ in self.desk.controls(p.hwnd, *EDIT)[:60]]
        except Exception:
            log.debug("hands: couldn't read the boxes", exc_info=True)
            boxes = []
        if w is not None and not any(r is w.el.ref or self._one(r, w.el.ref) for r, _ in boxes):
            boxes.append((w.el.ref, w.el.name))
        for ref, name in boxes:
            now = self.desk.live(ref)
            if now is None or now.password:
                continue
            mine = w is not None and (ref is w.el.ref or self._one(ref, w.el.ref))
            if not mine and self._box(El("box", ref, p.hwnd, name, now.role), now, p)[0] in (
                    "", "search", "address", "secret", "terminal"):
                continue
            text = now.value if now.value is not None else w.text if mine else ""
            got.append(((text or "").strip(), now.name or name, ref))
        full = [x for x in got if x[0]]
        if len(full) < 2 and len(got) < 2:
            return full, True
        own = None
        try:
            own = self.desk.belongs(el.ref, [r for _, _, r in got]) if el is not None else None
        except Exception:
            log.debug("hands: couldn't tell which box the button belongs to", exc_info=True)
        if own:
            mine = [x for x in full if any(x[2] is r or self._one(x[2], r) for r in own)]
            if mine:
                return mine, True
            return full, False                       # its own box is empty, as far as one can read
        return full, len(full) < 2

    @staticmethod
    def _which(drafts: list[tuple], sure: bool) -> str:
        """These texts for the question: one, all of one form, or "I can't tell which"."""
        if len(drafts) == 1:
            return f"\"{drafts[0][0]}\""
        each = [f"\"{t}\"" + (f" (in \"{_word(n, 40)}\")" if n else "") for t, n, _ in drafts]
        return " and ".join(each) if sure else " or ".join(each)

    def _judge_it(self, job: Job, el: El, now: Live, p: Place, what: str = "",
                  fetching: bool = False) -> None:
        """The kind of this step, by the control as it is now and what is around it: A returns,
        B asks, C is his. fetching: the download rules (_may_fetch) let its download word pass;
        every other word counts."""
        name = own = self._label(now)
        words = re.search(r"[^\W_]", now.name or "") is not None
        more = list(dict.fromkeys(x for x in (
            now.help, el.tip, "" if words else self._label(replace(now, name=""))) if x))
        if now.role == "EditControl":
            return                                   # only the cursor goes there
        around = [(r, n) for r, n in self.desk.around(el.ref)]
        role = kinds.acting(now.role, now.can, now.does, around, p.deals)
        if role != now.role and own and not p.deals and p.page not in ("chat", "look") and any(
                kinds.opens_it(own, s) for s in _his(job.said)):
            role = now.role                          # the card or the story he asked to open
        shown = [x for x in dict.fromkeys((own, "" if words else control_see.mask(
            now.help or el.tip))) if x]
        do = what or (f"Press \"{_word(shown[0])}\"" + (
            f" ({_word(shown[1])})" if shown[1:] else "") if shown else
                      "Press a button without a name")
        if not shown and not what and control_tier.few() and str(getattr(job.said, "leads_to", "") or "") == "unsure" and \
                not any(map(gate.points, _his(job.said))):
            raise agent.Refused("This control has no name, and you don't know what it does. Not pressed: take a look at it "
                                "first, then say what it leads to, or use another way.")
        thing = self._thing(el, now)                 # an entry of a right click's menu acts on that
        if thing:
            el, do = replace(el, row=thing), f"{do} on \"{_word(control_see.mask(thing), 80)}\""
        do = f"{do} {'on' if p.host else 'in'} {p.name}"
        key = (p.hwnd, p.host, now.role, now.name, now.help, el.row, _plain_title(p.title))
        if p.exe == "explorer.exe" and now.role in agent.COMMAND_TYPES and not \
                self.desk.is_dialog(p.hwnd) and \
                _STARTS_IT.match(kinds.clean(own or now.help or el.tip)):
            return self._may_open(job, p)            # the ribbon's or the menu's "Open"
        if fetch.warned(name, now.role, [n for _, n in around]):
            return self._need(job, "run", f"{do}: the browser warns that this file may be "
                                          "dangerous", *key,
                              about=self._aim(job, p, own, press=True))
        runs = gate.starts(self._step(job, el, now, p, role, own, [
            *around, *([("TextControl", thing)] if thing else [])], more))
        if runs is not None:
            file = fetch.opens(self._near(el, around))[0]
            return self._need(job, "run", f"{do}: {runs.why}", *key, runs.why,
                              about=aims.programs(job.said, [file], ()) if file else None)
        for n in self._wrong:
            if any(n in (a or "") for a in [name, *[a for _, a in around]]):
                return self._need(job, "run", f"Open \"{n}\", which may be a program", *key,
                                  about=aims.programs(job.said, [n], ()))
        if fetching:
            name = fetch.plain(name, self.desk.is_dialog(p.hwnd))
            around = [(r, fetch.plain(n)) for r, n in around]
        elif fetch.named(name, now.role, now.value or ""):
            return self._need(job, "download", f"{do}: it may save a file", *key,
                              about=self._aim(job, p, own, el.row))
        sends = any(kinds.risky(n, r, p.page, p.host) == "send" for r, n in [
            (role, name), *[("ButtonControl", x) for x in more], *around])
        if sends and p.page == "chat":
            return self._send_ok(job, p, el)
        if sends and p.page == "look":
            return self._mail_ok(job, p, el)
        if any(kinds.installs(x, p.exe, p.host, p.title) for x in (own, *more)) and \
                now.role in agent.COMMAND_TYPES | {"HyperlinkControl"} and not any(
                    kinds.risky(x) == "pay" for x in (own, *more)):
            around, name = [], "Install"             # "Get", "Update"
        r = kinds.of(by_verb(name), role, [(r, by_verb(n)) for r, n in around],
                     "ok" if fetching else p.page, p.exe, p.host,
                     self.desk.settings_section(p.hwnd) if p.page == "settings" else None,
                     lambda: self._texts(p.hwnd), self.desk.is_dialog(p.hwnd),
                     "" if fetching else p.care, [by_verb(x) for x in more],
                     (now.value or "") if now.role == "HyperlinkControl" else "",
                     all(kinds.only_asks(s) for s in _his(job.said)), p.deals and not fetching,
                     self._near(el, around) if kinds.bare(name) and p.host else ())
        if r is None and not fetching:               # no harm found is no proof (control_gate)
            step = self._step(job, el, now, p, role, own or next(iter(more), ""), around)
            r = gate.control(step) or gate.proven(step)
        if r is not None and r.what == "unknown" and self.desk.is_dialog(p.hwnd) and losses.leaves(own):
            r = None                                 # "Keep both files", "Skip": all stays as it is
        loss = losses.lost(losses.Step(
            name=own if words else now.help or el.tip, dialog=self.desk.is_dialog(p.hwnd),
            texts=lambda: self._texts(p.hwnd), his=tuple(_his(job.said)))) if now.role in agent.COMMAND_TYPES else None
        if fetching and loss is not None and not loss.what:
            loss = None
        if loss is not None and loss.asks and (r is None or not fetching and r.what in ("unknown", "unnamed")
                                               and self._asked_for(job, r, now, p, own, around, el)):
            return self._need(job, "loses", do + loss.says, *key, loss.quote)
        if fetching and (r is None or r.what == "unknown" or r.what == "run" and self._request.any):
            return                                   # he allowed that file just now
        # Neither "no harm found" nor his order is the last word: the gate has that.
        last = None if fetching or self.desk.is_dialog(p.hwnd) and losses.leaves(own) else gate.held(self._step(
            job, el, now, p, role, own or next(iter(more), ""), around))
        if control_tier.few() and not fetching and not control_tier.grave(r):
            # A name that sounds mild ("Accept", "Send", "Yes to All") doesn't hide what the rest says.
            step = self._step(job, el, now, p, role, own or next(iter(more), ""), around)
            worse = last if control_tier.grave(last) else gate.lets_in(step) or gate.pc_goes(step)
            if worse is not None:
                r = last = worse
            elif self._loses(loss, p, own) and not self._asked_for(job, r or last, now, p, own, around, el):
                return self._need(job, "loses", do + loss.says, *key, loss.quote)
        if now.role in _ROWS and not fetching and {getattr(x, "what", "unknown") for x in (r, last)} == {"unknown"} and \
                self._chat_he_named(job, now, p):
            return
        if r is None and last is None:
            return
        r = r or last
        if r.what == "delete" and r.for_good and p.host and not any(
                map(kinds.wipes, (own, *more, r.why, *(n for _, n in around)))) and \
                control_keys.has_bin(p.exe, p.host, p.title):
            r = replace(r, for_good=False)           # one plain allowed: it can be put back
        elif r.what == "delete" and control_keys.in_the_bin(p.title) and (
                p.host or p.exe == "explorer.exe") and control_keys.has_bin(p.exe, p.host):
            r = replace(r, for_good=True)
        if not getattr(job.said, "unsure", False) and self._asked_for(
                job, r, now, p, own, around, el):
            if last is None:
                return                               # his order asks for this press
            r = last
        if r.kind == "C":
            raise Him(f"Tick or solve the \"I'm not a robot\" check on {p.name}",
                      self._done_by_him(el, p))
        extra, facts = self._detail(r, own, el, p)
        if thing and not facts and extra.startswith(", at "):
            extra = ""                               # the line names it already
        many = r.what in ("post", "send") and any(isinstance(f, tuple) for f in facts)
        about = None if many else self._aim(
            job, p, own if words else now.help or el.tip, el.row, r.what, now.ticked,
            r.what == "post" and not re.match(r"\W*report\b", own, re.I))
        if r.what == "delete" and not r.for_good:
            files = p.exe == "explorer.exe"
            if not (files and any(self.desk.is_folder(f) for f in facts)):
                named = about if p.page == "look" and not facts and \
                    control_order.pressed(own, str(job.said)) else None
                about = aims.deleted(job.said, facts or [el.row or _plain_title(p.title)],
                                     self._beside(p)) or named       # a mail, to the bin
        elif agent.EXEC_RE.search(own) and r.what == "run":
            about = aims.programs(job.said, [own], self._beside(p)) or about
        if about or many:
            pass
        elif r.what == "post" and facts:
            about = {"targets": _of_site(p.host), "text": facts[0]}
        elif r.what == "unsaved":
            about = {"targets": _of_site(p.host)} if p.host else self._app_of(p)
        if r.what == "unsaved" and not p.host and p.exe not in agent.BROWSERS and \
                _LOSES.fullmatch(own):
            doc = self._unsaved_doc(p)
            do, facts = f"Close {doc or p.name}{f' in {p.name}' if doc else ''} without saving?", \
                (*facts, doc)
            # With the button's name when it says that, for the answer "allowed, press don't save".
            press = "press " if re.search(r"n['\u2019]?t save|not save", own, re.I) else ""
            extra = f" If you {press}don't save, what isn't saved is lost" + (
                "" if doc else ". I can't read which document it is")
            about = self._app_of(p)                  # the button's own name says no app
            if doc and about:
                about["targets"] = ((*self._names_of(p), doc),)
        if loss is not None and loss.what and r.what != "unsaved" and (
                loss.kind == "replace" or r.what not in ("delete", "send", "post", "pay")):
            extra += f". {loss.what[0].upper()}{loss.what[1:]}"
        self._need(job, r.what, do + extra, *key, *facts, money=r.money, for_good=r.for_good,
                   about=about)

    def _loses(self, loss, p: Place, own: str) -> bool:
        """A press that nobody ordered in a program's question: does it lose something, or can the question or the button
        not be read here at all?"""
        if loss is None or not loss.asks:
            return False
        return bool(loss.what) or self.desk.is_dialog(p.hwnd) and not (own and gate.readable(loss.quote))

    def _step(self, job: Job, el: El, now: Live, p: Place, role: str, name: str, around=(), more=()) -> gate.Step:
        """What the gate has to know of this control. What stands beside it is read only where a choice may
        be about who gets in."""
        near = [n for _, n in around]
        if role in gate.ROWS | gate.SWITCHES | {"ComboBoxControl"}:
            near = list(dict.fromkeys([*near, *(n for n in self._near(el, around) if len(n) <= 60)]))[:12]
        return gate.Step(gate.role_of(role, around), name, tuple(near), p.page, p.exe, p.host, p.title, self.desk.is_dialog(p.hwnd),
                         lambda: self._texts(p.hwnd), (now.value or "") if role == "HyperlinkControl" else "",
                         tuple(_his(job.said)), role in gate.ROWS and p.exe not in agent.BROWSERS and
                         self._way(now, p, "press") == "choose", job.filling, lambda: self._near(el, around), tuple(more),
                         job.double, tuple(getattr(job.said, "wish", ()) or ()), tuple(getattr(job.said, "titles", ()) or ()),
                         str(getattr(job.said, "leads_to", "") or ""), self._searching)

    def _searching(self) -> str:
        """What stands in the search box that has the cursor: the list under it is its suggestions."""
        try:
            box = self.desk.live(self.desk.focused_ref())
        except Exception:
            return ""
        return str(box.value or "") if box is not None and box.role in EDIT and re.search(
            r"\b(?:search|find|khoj\w*)\b", str(box.name or ""), re.I) else ""

    def _near(self, el: El, around) -> list[str]:
        """The text that this button belongs to: the smallest part of the page around it that says
        something. [] when nobody can read it."""
        try:
            near = [str(t) for t in self.desk.near(el.ref)]
        except Exception:
            log.debug("hands: couldn't read the text beside it", exc_info=True)
            near = []
        return [n for n in dict.fromkeys([*(n for _, n in around), *near]) if n.strip()]

    def _asked_for(self, job: Job, r, now: Live, p: Place, own: str, around,
                   el: El) -> bool:
        """Does his order ask for this control, which nobody knows?"""
        his = _his(job.said)
        if p.deals and now.role == "CheckBoxControl" and (
                r.what == "unknown" or r.what == "account" and not agent.money_host(p.host)):
            return any(kinds.tick_named(own, s, now.ticked) for s in his)
        if r.what == "delete" and p.cart and p.care in ("", "store") and \
                p.page in ("ok", "blocked"):
            near = [n for _, n in around] + (
                self._texts(p.hwnd) if self.desk.is_dialog(p.hwnd) else [])
            return any(kinds.takes_out(own, s, el.row, near) for s in his)
        # What the risk check found by the text beside it, or in any other word, stands: here come
        # only a bare "Accept", "Allow" or "OK" that nobody knows, and what the page itself is.
        if p.page in ("ok", "blocked", "signin") and r.what in (
                "unknown", "unnamed", "terms", "access", "account", "security") and (
                not r.why or r.what == "terms" and kinds.of_cookies([r.why])):
            near = self._near(el, around) if kinds.notice_button(own) else []
            if any(kinds.notice(own, s, near, lambda: self._texts(p.hwnd),
                                p.care == "money" or p.deals) for s in his):
                return True
        if p.page in ("chat", "look") and not r.why and gate.opens_file(own, his):
            return True                              # "Report.pdf": the words of a file's name do nothing
        if r.what not in ("unknown", "unnamed"):
            return False
        if any(kinds.plays(own, s, p.host, p.exe) or not p.deals and kinds.keeps(own, s)
               for s in his):
            return True
        if p.page in ("chat", "look"):
            return r.what == "unknown" and self._conversation(job, now, p, own)
        return self._ordered(job, own, now.role) or self._picks(job, el, now, p, own, around) or \
            not p.deals and any(kinds.filters(own, s, [n for _, n in around], p.title,
                                              lambda: self._texts(p.hwnd)) for s in his)

    def _picks(self, job: Job, el: El, now: Live, p: Place, own: str, around=None) -> bool:
        """Is it the one of several plain choices on an ordinary page that he means ("the blue one")?"""
        if p.deals or p.care in ("money", "account") or not own or getattr(job.said, "unsure", False):
            return False
        around = self.desk.around(el.ref) if around is None else around
        step = self._step(job, el, now, p, kinds.acting(now.role, now.can, now.does, around, p.deals), own, around)
        try:
            others = [n for _, n, _ in self.desk.controls(p.hwnd, *_BUTTONS)]
        except Exception:
            log.debug("hands: couldn't read the other buttons", exc_info=True)
            return False                             # nobody can tell that only one fits
        return gate.picks(step, others)

    @staticmethod
    def _ordered(job: Job, label: str, role: str = "ButtonControl") -> bool:
        said, asked = job.said, str(getattr(job.said, "asked", "") or "")
        return any(gate.ordered(label, s, role) for s in _his(said)) or bool(
            asked and re.match(r"\W*(?:yes|yeah|ok|okay|sure|haan|do it|go ahead)\b", said, re.I)
            and label and f"\"{label}\"" in asked and kinds.ordered(label, f"press {label}"))

    def _aim(self, job: Job, p: Place, label: str, row: str = "", what: str = "",
             ticked: bool | None = None, press: bool = False, box: str = "") -> dict | None:
        """What an "allowed" inside his order must name for this button (control_aim.aim)."""
        said = job.said
        if not getattr(said, "allowed", False) or job.probe:
            return None
        already = "on|enable|tick" if ticked else "off|disable|untick"
        if ticked is not None and re.search(rf"\b(?:{already})\b", str(said), re.I):
            return None                              # he wants what it is already
        chat, names, rows = p.page == "chat", [], []
        around = [p.name, p.host, row, box]
        try:
            for _, n, role in self.desk.controls(p.hwnd, *_BUTTONS, *_ROWS):
                (rows if role in _ROWS else names).append(n)
        except Exception:
            log.debug("hands: couldn't read the other buttons", exc_info=True)
            return None                              # nobody can tell that only one fits
        who = self._chat_who(p) if chat else ()
        around += who or _of_title(p.title)
        if what == "run":
            if p.host and not _APP_STORES.search(p.host):
                press = True                         # any page can call itself "VLC"
            elif not p.host:
                around += self._texts(p.hwnd)
        if label in names:
            names.remove(label)
        if row and len(aims.fitting(aims.said_of(row, said), rows)) == 1:
            names = []                               # the one in the row he named
        got = aims.aim(said, label, around, names, chat, press, orders_text(said),
                       aims.TERMS if what == "terms" else ())
        if got and who:
            got["among"] = self._like_it(job, p, tuple(t for t in got["targets"] if set(
                t.split()) <= {w for n in who for w in agent.norm_text(n).split()}))
        return got

    def _chat_who(self, p: Place) -> tuple:
        """Whose chat is open: the message box says it, or the window's title."""
        try:
            for _, name, _ in self.desk.controls(p.hwnd, *EDIT):
                to = re.search(r"\bto\s+(.{2,40})$", name or "", re.I)
                if to:
                    return (to[1].strip(),)
        except Exception:
            log.debug("hands: couldn't read whose chat it is", exc_info=True)
        return _of_title(p.title)

    def _beside(self, p: Place) -> list[str]:
        return [n for _, n, _ in self.desk.controls(p.hwnd, *_ROWS)]

    def _chat_he_named(self, job: Job, now: Live, p: Place) -> bool:
        """WhatsApp shows by its place and its time that this row is a chat: then any part of its name will do, and nobody has to
        wonder whether the rest of it is a command. Two chats that his words fit: he says which."""
        from . import control_chat
        if not control_chat.is_whatsapp(p) or "Which one: " in str(getattr(job.said, "asked", "")):
            return False
        try:
            fit = control_chat.Chats(self).named(now, " ".join(_his(job.said)))
        except (Stopped, agent.Refused):
            raise
        except Exception:
            log.debug("hands: couldn't read the list of chats", exc_info=True)
            return False
        if len(fit) > 1:
            raise _which(fit)
        return bool(fit) and not getattr(job.said, "unsure", False)

    def _conversation(self, job: Job, now: Live, p: Place, own: str) -> bool:
        """A conversation that the app shows as a button: he named it, and only it fits."""
        said = job.said
        his = " ".join(_his(said))
        words = aims.meant(own, his)
        if kinds.never_named(own) or not words and not kinds.he_named(own, his):
            return False
        if "Which one: " in str(getattr(said, "asked", "")):
            return True                              # he has just answered that
        names = [n for _, n, _ in self.desk.controls(p.hwnd, now.role, *_ROWS)
                 if not kinds.never_named(n)]
        fit = aims.fitting(words, names) if words else []
        if len(fit) > 1:
            raise _which(fit)
        return gate.conversation(own, his, now.role)

    @staticmethod
    def _names_of(p: Place) -> tuple:
        return _APP_NAMES.get(p.exe) or (p.name,)

    def _unsaved_doc(self, p: Place) -> str:
        """The document that a program's save question is about: from the question itself, its
        "File name" box, or the title of the window it belongs to. "" when none of them says it."""
        own = {agent.norm_text(n) for n in (*self._names_of(p), p.name)}
        ends = "|".join(map(re.escape, (*self._names_of(p), p.name)))

        def name(t: str) -> str:
            t = " ".join(re.sub(r"[\"?:|<>*]+", " ", re.split(r"[\\/]", str(t or ""))[-1]).split())
            t = _word(t.strip("'\u2018\u2019\u201c\u201d ."), 60)
            t = re.sub(rf"\s+[-\u2013\u2014]\s+(?:{ends})$", "", t, flags=re.I)
            return "" if agent.norm_text(t) in own or _ANY_DOC.fullmatch(t) else t

        def asked():
            for t in self._texts(p.hwnd):
                m = _CHANGES_TO.search(str(t))
                yield control_see.mask(m[1], True) if m else ""

        def box():
            for n, v in self.desk.boxes(p.hwnd):
                if re.match(r"\W*file ?name\b", n or "", re.I):
                    yield control_see.mask(v, True)

        def title():
            yield _shown(p.exe, p.title)
            yield _shown(p.exe, self.desk.owner_title(p.hwnd))
        for read in (asked, box, title):
            try:
                got = next(filter(None, map(name, read())), "")
            except Exception:
                log.debug("hands: couldn't read which document it is", exc_info=True)
                continue
            if got:
                return got
        return ""

    def _app_of(self, p: Place) -> dict:
        """The app this window is of, and its other windows: any of them could be meant."""
        try:
            others = self.desk.same_app(p.hwnd)
        except Exception:
            log.debug("hands: couldn't look for the app's other windows", exc_info=True)
            return {}
        names = self._names_of(p)
        return {"targets": (names,), "among": tuple(f"{n} {t}." for t in others for n in names)}

    def _detail(self, r, name: str, el: El, p: Place) -> tuple[str, tuple]:
        """What the line adds, all of it read from the page: how much and to whom, which files,
        which text; and what of the page the OK is for."""
        if r.money:
            texts = self._texts(p.hwnd)
            much, who = kinds.amount(name, texts), kinds.payee(texts)
            return ": " + (much or "I can't read how much") + (
                f" to {who}" if who else ", I can't read to whom"), (much, who)
        if r.what == "delete" and p.exe == "explorer.exe":
            files = self.desk.selected_files(p.hwnd)
            if files:
                return ": " + self._files(files), tuple(files)
        if r.what == "delete" and not el.row and not r.why:
            rows = self._chosen(p)
            if rows:
                return f": {self._files(rows)}", tuple(rows)
        if r.what in ("post", "send"):
            drafts, sure = self._drafts(p, el)
            if drafts:
                texts = tuple(t for t, _, _ in drafts)
                return (": " if sure else _WHICH if len(drafts) > 1 else _ELSEWHERE) + \
                    self._which(drafts, sure), texts if sure and len(texts) == 1 else (texts,)
        if r.what == "run":
            return ": it installs or runs a program", ()
        if r.what == "unsaved":
            return f": what isn't saved is lost (\"{_word(r.why or self._titled(p), 100)}\")", \
                (r.why,)
        if r.why:
            return f": \"{r.why}\"", (r.why,)
        if el.row:
            return f", at \"{_word(el.row, 80)}\"", ()
        extra = "" if r.what != "unknown" else ": I don't know what it does"
        title = agent.BROWSER_SUFFIX.sub("", self._titled(p)).strip()
        if title and agent.norm_text(title) != agent.norm_text(p.name):
            extra += f", with \"{_word(title, 100)}\" open"
        return extra, ()                             # the title is in every key

    def _chosen(self, p: Place) -> list[str]:
        """The rows that are selected or ticked, when a "Delete" stands for all of them."""
        out: list = []
        try:
            out = [_word(x, 80) for x in self.desk.chosen(p.hwnd) if str(x or "").strip()]
            for i, (ref, name, _) in enumerate(self.desk.controls(p.hwnd, "CheckBoxControl")):
                now = self.desk.live(ref) if i < 200 else None
                row = self._row(ref) if now is not None and now.ticked else ""
                if now is None or not now.ticked or re.match(r"\W*select(?: all)?\W*$", name or
                                                             "", re.I) and not row:
                    continue
                if row or p.page == "look":
                    what = _word(row or name, 80) or "a row without a name"
                    if what not in out or not (row or name):
                        out.append(what)
        except Exception:
            log.debug("hands: couldn't read what is selected", exc_info=True)
        return out

    @staticmethod
    def _files(paths: list[str]) -> str:
        names = [f"\"{re.split(r'[\\/]', x.rstrip('/' + chr(92)))[-1]}\"" for x in paths]
        return ", ".join(names[:12]) + (f" and {len(names) - 12} more" if len(names) > 12 else "")

    # ---- what only he can do -----------------------------------------------------------------

    def password_waits(self) -> bool:
        """Is a box that is his (a password, a code) in front and still empty, or is he typing?"""
        try:
            self._ready_thread()
            hwnd, ref = int(self.desk.foreground() or 0), self.desk.focused_ref()
            now = self.desk.live(ref) if hwnd and ref is not None else None
            if now is None:
                return False
            el = El("cursor", ref, hwnd, now.name, now.role)
            return self._box(el, now, self._place(hwnd))[0] == "secret" and (
                not now.value or self.desk.his_input() < HIS_S)
        except Exception:
            log.debug("hands: couldn't look at the password box", exc_info=True)
            return False

    def _done_by_him(self, el: El, p: Place):
        """He has done it: something is in the box (never what), or the page went on; and he
        has let go of the keys."""
        d, t0 = self.desk, self.clock()

        def ready() -> bool:
            self._ready_thread()
            if d.his_input() < HIS_S:
                return False
            now, touched = d.live(el.ref), d.his_input() < self.clock() - t0
            if now is None or _plain_title(d.title(p.hwnd)) != _plain_title(p.title):
                return True
            return bool(now.value) or now.ticked is True or \
                touched and now.role in EDIT and not now.value and not d.has_focus(el.ref)
        return ready

    def _by_him(self, job: Job, el: El, now: Live, p: Place, line: str) -> None:
        """The cursor goes into the box; the rest is his."""
        ready = self._done_by_him(el, p)
        if not self.desk.has_focus(el.ref):
            job.raise_it = True
            try:
                self._his_turn(job)
                self._cursor_in(job, el)
            except (agent.Refused, Stopped):
                self._check_stop(job)
                if job.probe:
                    raise
                log.debug("hands: the cursor didn't go into his box")
        raise Him(line, ready)

    def _his_line(self, now: Live, p: Place) -> str:
        label = f"{now.name} {now.aid} {now.help}"
        what = "the card details" if _IS_CARD.search(label) else \
            "the letters from the picture" if re.search("captcha", label, re.I) else \
            "the code" if _IS_CODE.search(label) or not now.password and re.search(
                r"\bcode\b", label, re.I) else \
            "your PIN" if re.search(r"\bpin\b", label, re.I) else "your password"
        return f"Type {what} into \"{_word(now.said(), 40)}\" on {p.name}"

    # ---- downloads (the rules: control_fetch) ------------------------------------------------

    def _may_fetch(self, job: Job, el: El, now: Live, p: Place) -> fetch.Request | None:
        """A click that fetches a file: at once when his own words ask for it, the kind is right
        as far as can be told, and he named that many; else it waits. None: an ordinary click."""
        name, link = self._label(now), now.value or ""
        r = self._request
        if r is not None and not r.same(job.said):
            r = None
        follows = r is not None and r.waits          # the menu its first click opened
        brings = fetch.brings(name, now.role, link) if p.host or p.exe in agent.BROWSERS or link and \
            now.role == "HyperlinkControl" else ""   # a link in a mail or a document as well
        if not fetch.named(name, now.role, link) and not follows and not brings:
            return None
        n = fetch.asked(job.said)
        why = brings or fetch.wrong_type(name, link, [a for _, a in self.desk.around(el.ref)])
        if r is None:
            r = self._request = fetch.Request(job.said, max(n, 1), fetch.Watch(
                self.desk.downloads()))
        r.said, r.limit = job.said, max(n, r.limit)
        if r.clicks:
            r.watch.add(self.desk.downloads(), self.clock())
        full = r.watch.count >= r.limit
        if why or full or not n or getattr(job.said, "unsure", False):
            leaf = re.split(r"[\\/]", (link or "").split("?")[0].rstrip("/"))[-1]
            file = f" (\"{_word(leaf)}\")" if "." in leaf else ""
            self._need(job, "download", f"Press \"{_word(name)}\"{file} on {p.name}: " + (
                f"it fetches {why}" if why else "one more file than you asked for" if full else
                "it saves a file"), p.hwnd, p.host, now.role, now.name, link, el.row,
                about=None if full else self._aim(job, p, name, el.row))
            r.any, r.limit = r.any or bool(why), r.limit + full
        if r.clicks >= 2 * r.limit + 2:
            raise agent.Refused("I tried that often enough: no file came.")
        return r

    def _landed(self, job: Job, el: El, s: Settle, p: Place, name: str,
                r: fetch.Request) -> Done:
        """What truly arrived in the Downloads folder because of this click."""
        d, w, t0 = self.desk, r.watch, self.clock()
        web = p.exe in agent.BROWSERS
        while True:
            w.add(d.downloads(), self.clock())
            new, coming, t = w.files, w.coming, self.clock() - t0
            wrong = [n for n in coming if fetch.wrong_type(n)]
            if new and not coming or wrong and not r.any or job.stopped():
                break
            if t >= (FETCH_S if new or coming else (4.0 if s.changed else FETCH_START_S) if web
                     else 1.0):
                break
            self.sleep(2 * POLL_S)
        r.waits = not new and not coming
        w.tell(new)
        other = [n for n in new if not fetch.right_file(n)]
        self._wrong |= set(other)                    # opening one waits for his OK
        bad = other + wrong if not r.any else []
        good = [n for n in new if n not in bad]
        ids, said = _ids(el), []
        for n in good:
            path = os.path.join(d.downloads_dir(), n)
            self.got.append(path)
            fid = self._file_id(path)
            ids += [fid] if fid else []
            said.append(f"Downloaded \"{n}\" ({fid or path}).")
        if bad:
            self._wrong |= set(bad)
            said.append(f"The page sent \"{bad[0]}\". That is not a document, picture or "
                        "spreadsheet, so I won't open it by myself. It is in Downloads.")
        late = [n for n in coming if n not in bad]
        if late:
            said.append(f"\"{late[0]}\" isn't complete yet: it is still coming, or the browser "
                        "asks about it.")
        if said:
            done = Done(not bad and not late, " ".join(said), changed=ids, untrusted=True)
            return _maybe(done) if late and not bad else done
        if job.stopped():
            return _maybe(Done(False, f"Pressed \"{name}\", then you stopped me. A file may still "
                                      "come.", untrusted=True))
        if s.changed and not web:                    # an app's own Save as window
            return self._surprise(job, s, Done(True, f"Clicked \"{name}\": "
                                                     f"{self._happened(s, p)}. No file yet.",
                                               changed=ids, untrusted=True), True)
        what = f" ({self._happened(s, p)})" if s.changed else ""
        return _maybe(Done(False, f"Pressed \"{name}\"{what}, but no file arrived in Downloads in "
                                  "time. If it opened a menu, choose the file type there.",
                           changed=ids, untrusted=True))

    def _file_id(self, path: str, was: str = "") -> str:
        """The id World gives a file ("f3"), when it can: "open it" goes by that."""
        give = getattr(self.world, "file_id", None)
        try:
            return str(give(path, was) or "") if callable(give) else ""
        except Exception:
            log.debug("hands: no id for the file", exc_info=True)
            return ""

    def _send_ok(self, job: Job, p: Place, el: El | None) -> None:
        """Sending a chat message: the exact words in the box and to whom, asked every time."""
        w, box, text = self.wrote, None, ""
        w = w if w is not None and (w.el.hwnd, w.host) == (p.hwnd, p.host) else None
        drafts, sure = [], True
        if el is not None:
            box = self.desk.live(el.ref)
            box = box if box is not None and box.role in EDIT else None
        if box is None:
            if w is not None and self.desk.live(w.el.ref) is None:
                raise agent.Refused("The message box is gone, so I sent nothing.")
            drafts, sure = self._drafts(p, el)
            if sure and len(drafts) == 1:            # the box this button belongs to
                el = El("box", drafts[0][2], p.hwnd, drafts[0][1], "EditControl")
                if w is not None and (w.el.ref is el.ref or self._one(w.el.ref, el.ref)):
                    el = w.el
                box, drafts = self.desk.live(el.ref), []
            elif not drafts:
                box, el = (self.desk.live(w.el.ref), w.el) if w is not None else self._chat_box(p)
        if box is not None:
            text = box.value.strip() if box.value is not None else (w.text if w else "")
        to = re.search(r"\bto\s+(.{2,40})$", (box.name if box else "") or "", re.I)
        title, seen = _plain_title(p.title), self._titled(p)
        who = f"to {to[1].strip()} in {p.name}" if to else \
            f"in {p.name}, where \"{_word(seen)}\" is open" \
            if seen and agent.norm_text(title) != agent.norm_text(p.name) else \
            f"in {p.name} (I can't read to whom)"
        if drafts:
            each = self._which(drafts, sure)
            line = f"Send {each} {who}" if sure else \
                f"Press Send {who}" + (_WHICH if len(drafts) > 1 else _ELSEWHERE) + each
            wrong = self._not_theirs(job, p, " ".join(t for t, _, _ in drafts))
            self._sending = ([(El("box", r, p.hwnd, n, "EditControl"), t) for t, n, r in drafts],
                             "", "")
            return self._need(job, "send", wrong + line, p.hwnd, p.host, title,
                              tuple(t for t, _, _ in drafts), sure=wrong.startswith("This is"))
        line = f"Send \"{text}\" {who}" if text else \
            f"Press Send {who}: I can't read the message"
        file = box is not None and re.search(r"\bcaption\b", box.name or "", re.I)
        if file:                                     # a picture or file is about to go with it
            line = (f"Send \"{text}\"" if text else "Press Send") + \
                f" {who}, with the picture or file that is shown there"
        self._sending = ([(el, text)] if box is not None else [], text, "")
        if wrong := self._not_theirs(job, p, text):
            return self._need(job, "send", wrong + line, p.hwnd, p.host, title, text, sure=wrong.startswith("This is"))
        names = (to[1].strip(),) if to else _of_title(title)
        about = text and not file and {"targets": names, "among": self._like_it(job, p, names),
                          "text": aims.greeting_off(text, names, job.said)}
        self._need(job, "send", line, p.hwnd, p.host, title, text,
                   about=None if file else self._pressed(job, p) or about or None)

    def _not_theirs(self, job: Job, p: Place, text: str) -> str:
        """The beginning of the question, when the open chat isn't that of the person he named, or nobody can read whose it is
        (25 Dec 2026: "tell Priya" went to whoever's chat was open). "": it is, or he named nobody. Another name asks in "few"
        too; an unreadable one only where sending is asked about anyway (a page that never says it would ask every time)."""
        from . import control_chat
        if not control_chat.not_theirs(job.said, text, [], self._beside(p)):
            return ""                                # nobody named: nothing is read for it
        try:
            whose = [w for w in self._chat_who(p) if not _CHAT_APP.fullmatch(w) and not _NO_CHAT.fullmatch(w)]
            for _, name, _ in self.desk.controls(p.hwnd, *EDIT):
                m = re.match(r"\W*message (?:to )?[@#]?(\w.{1,40})$", name or "", re.I)
                whose += [m[1].strip()] if m else []
            if not whose and control_chat.is_whatsapp(p):
                whose = [w for w in [control_chat.Chats(self).over()] if w]
        except (Stopped, agent.Refused):
            raise
        except Exception:
            log.debug("hands: couldn't read whose chat it is", exc_info=True)
            whose = []
        whose = [re.sub(r"^group\s+", "", w, flags=re.I) for w in whose]
        if not control_chat.not_theirs(job.said, text, whose, self._beside(p)):
            return ""
        log.info("hands: the open chat isn't the one he named, or can't be read: he is asked")
        return f"This is {_word(whose[0], 40)}'s chat. " if whose else "I can't read whose chat this is. "

    def _pressed(self, job: Job, p: Place) -> dict | None:
        """His order is to press Send or Enter, by that name, and names nobody else."""
        return self._aim(job, p, "Send", press=True) or self._aim(job, p, "Enter", press=True)

    def _like_it(self, job: Job, p: Place, names: tuple) -> tuple:
        """The rows of the chat list that begin with this name, when there is more than its
        own: "Rohan" and "Rohan Sharma" both fit "send it to Rohan"."""
        if not getattr(job.said, "allowed", False) or job.probe:
            return ()                                # only an "allowed" in the order needs it
        out = []
        try:
            for _, name, _ in self.desk.controls(p.hwnd, "ListItemControl", "DataItemControl"):
                row = re.sub(r"^(?:\W|\d|unread|pinned|muted|new|messages?|chats?)+\b", "",
                             agent.norm_text(name), flags=re.I).split()
                for n in names:
                    first = agent.norm_text(n).split()
                    if first and row[:len(first)] == first:
                        out.append(f"{name}.")
        except Exception:
            log.debug("hands: couldn't read the chat list", exc_info=True)
        return tuple(out) if len(out) > 1 else ()

    def _chat_box(self, p: Place) -> tuple:
        """The one message box with something in it, when he wrote it himself."""
        got = []
        try:
            for ref, name, role in self.desk.controls(p.hwnd, "EditControl"):
                now = self.desk.live(ref)
                el = El("box", ref, p.hwnd, name, role)
                if now is not None and (now.value or "").strip() and \
                        self._box(el, now, p)[0] == "chat":
                    got.append((now, el))
        except Exception:
            log.debug("hands: couldn't look for the message box", exc_info=True)
        return got[0] if len(got) == 1 else (None, None)

    def _mail_ok(self, job: Job, p: Place, el: El | None = None) -> None:
        """Sending a mail: to everybody it goes to, by name, and its subject, from the open mail
        itself; how many more there are when the window has folded them away."""
        try:
            boxes = list(self.desk.boxes(p.hwnd))
        except Exception:
            log.debug("hands: couldn't read the mail's boxes", exc_info=True)
            boxes = []
        got, nodes = self._receivers(p, el, boxes)
        try:
            files, sign = mails.attached(nodes)
        except Exception:
            log.debug("hands: couldn't read the mail's files", exc_info=True)
            files, sign = [], False
        to = got.lines()
        about = got.subject or next(
            (v.strip() for n, v in boxes if _SUBJECT.match(n) and v.strip()), "")
        self._sending = ([], "", "mail")
        w = self.wrote
        body = [v.strip() for n, v in boxes if v.strip() and not _TO_BOX.match(n) and
                not _SUBJECT.match(n) and not re.match(r"\W*(?:search|from)\b", n, re.I)]
        if w is not None and (w.el.hwnd, w.host) == (p.hwnd, p.host) and w.text.strip() and not any(
                _squash(w.text) in _squash(v) for _, v in boxes):
            body.append(w.text.strip())              # else it is there already
        # Two mails are open: the one around this button, or both and that nobody can tell.
        two, lost_in = sum(bool(_SUBJECT.match(n)) for n, _ in boxes) > 1, False
        if two:
            its = [n for n in nodes if n[1] in mails.BOXES]
            here = {_squash(n[3]) for n in its if n[3]}
            mine = [b for b in body if _squash(b) in here]
            lost_in = sum(bool(_SUBJECT.match(n[2] or "")) for n in its) != 1 or not mine and \
                len(body) > 1
            body = body if lost_in else mine or body
            about = got.subject if not lost_in else ""
        # A name beside a box may be anybody's: whoever wrote the mail he answers chose it.
        names = () if got.folded or got.unread or got.guess or any(
            "@" not in n for _, n in got.chips) else _of_mail(
            [("To", f"{n};") for _, n in got.who] if got.chips else boxes)
        # Without its words nobody can tell a name in the mail from the one it goes to.
        about_it = {"targets": names, "text": " ".join([about, *(aims.greeting_off(
            b, [n for t in names for n in ((t,) if isinstance(t, str) else t)], job.said)
            for b in body)])} if body else None
        more = got.folded
        folded = f"{more} more {'person' if more == 1 else 'people'} that the window doesn't name"
        lost = (" and one receiver I can't read" if got.unread == 1 else
                f" and {got.unread} receivers I can't read") if got.unread else ""
        line = "Send the mail" + (f" \"{_word(about, 100)}\"" if about else "")
        if len(to) > 5:
            line += f" to {len(to)} people" + (f" and {folded}" if more else "") + lost
        elif to:
            line += f" to {', '.join(to)}" + (f" and {folded}" if more else "") + lost + (
                ", that's all I can read" if got.guess and not more else "")
        elif more:
            line += f" to {more} {'person' if more == 1 else 'people'} that the window doesn't " \
                    f"name{lost}"
        elif lost:
            line += " to" + lost.removeprefix(" and")
        if files:
            line += f", with {self._files(files)} attached,"
        line += f" in {p.name}: " + (
            _WHICH_MAIL + " or ".join(_letter([b]) for b in body) if lost_in and len(body) > 1 else
            _letter(body) if body else "I can't read what it says")
        unseen = not files and (sign or mails.says_attached(about, *body, *_his(job.said)))
        if unseen:
            line += ". I can't see whether files are attached"
        if more:
            line += ". Say \"show them\" to see all the names first"
        elif not to:
            line += ". I can't read who gets it: check the \"To\" line first"
        elif got.guess or lost:
            line += ". Check the \"To\" line first"
        if len(to) > 5:
            line += ":\n" + "\n".join(to)
        # Files that he didn't name, or two mails: his "allowed" from before knew nothing of it.
        new = two or unseen or any(not self._names_file(job, f) for f in files)
        self._need(job, "send", line, p.hwnd, p.host, tuple(boxes), tuple(to), more, got.unread,
                   tuple(files), about=None if new else (
                       None if more or lost or not to or got.guess else self._pressed(job, p)) or
                   about_it)

    @staticmethod
    def _names_file(job: Job, file: str) -> bool:
        """Did he say this file's name ("send Riya the salaries file")? All of its words,
        numbers and the ending aside."""
        words = set(re.findall(r"[^\W\d_]{2,}", os.path.splitext(file)[0].lower()))
        return bool(words) and any(words <= set(re.findall(r"[^\W\d_]{2,}", s.lower()))
                                   for s in _his(job.said))

    def _receivers(self, p: Place, el: El | None, boxes: list) -> tuple[mails.Receivers, list]:
        """Who the open mail goes to: the names beside the boxes, and what is in them. And the
        mail as it was read."""
        read, got, nodes = getattr(self.desk, "mail", None), mails.Receivers(), ()
        try:
            nodes = list(read(p.hwnd, el.ref if el is not None else None) if read else ())
            got = mails.receivers(nodes)
            got.guess = got.guess or bool(read) and not nodes
        except Exception:
            log.debug("hands: couldn't read who gets the mail", exc_info=True)
            got.guess = True
        if not got.who or got.guess:                 # what the boxes themselves say
            seen = [[mails.field_of(n), one] for n, v in boxes if _TO_BOX.match(n)
                    for one in mails.split(v)]
            if seen:
                got.who, got.chips = seen, []
        return got, list(nodes)

    def _sent(self, s: Settle, p: Place, how: str) -> Done | None:
        """Did what was just sent really go? None: nothing was sent."""
        (sent, text, mail), self._sending = self._sending or ([], None, ""), None
        if text is None:
            return None
        d, end = self.desk, self.clock() + 1.5
        while True:
            if mail:
                live = getattr(s, "live", None)
                gone = how != "keys" and live is None or \
                    any(re.search(r"\bsent\b", t, re.I) for t in self._texts(p.hwnd) if len(t) < 60)
            else:
                gone = False
                for el, text in sent:
                    live = d.live(el.ref)
                    gone = live is None or live.value is not None and bool(text) and \
                        not _holds(live.value, text)     # an empty box says nothing about what went
                    if gone:
                        break
            if gone:
                return Done(True, "Sent the mail." if mail else f"Sent \"{text}\" in {p.name}.",
                            changed=[] if mail else _ids(el))
            if self.clock() >= end:
                return _maybe(Done(False, "Pressed Send, but I can't see that it went out. "
                                          "Look before you send it again."))
            self.sleep(2 * POLL_S)
            if mail and how != "keys":
                s.live = d.live(s.ref)

    def _t_click(self, job: Job, args: dict) -> Done:
        el, how = self._el(job, args.get("id")), str(args.get("how") or "press")
        now, p = self._live(el), self._place(el.hwnd)
        name = _word(now.said())
        if how == "right":
            return self._right(job, el, now, p)
        if args.get("option"):
            return self._choose(job, el, now, p, str(args["option"]), args)
        if now.role == "EditControl" and how == "press":
            return self._into(job, el, p, name)
        state = now.ticked if now.ticked is not None else now.chosen
        if how in ("tick", "untick"):
            if state is None:
                raise agent.Refused(f"\"{name}\" is not something to tick.")
            if state == (how == "tick"):
                return Done(True, f"\"{name}\" was already {'ticked' if state else 'not ticked'}.",
                            changed=_ids(el))
        s, at = self._quiet.pop(el.id, (None, -99.0)) if not job.probe else (None, -99.0)
        if s is not None and el.id != "next" and self.clock() - at < AGAIN_S:
            s.add(self.desk.look(el.hwnd), now.facts(), self.clock())
            s.live = now
            if {"window", "title", "control"} & set(s.what):
                return Done(True, f"The first press on \"{name}\" worked after all: "
                                  f"{self._happened(s, p)}. Not pressed again.",
                            changed=_ids(el), untrusted=True)
        r, job.double = self._may_fetch(job, el, now, p), how == "double"
        self._judge(job, el, now, p, fetching=r is not None)
        if how == "double" and p.exe == "explorer.exe":
            if now.role in ("ListItemControl", "DataItemControl") and "choose" in now.can:
                self.desk.do(el.ref, "choose")       # so that its real name can be read
                self.sleep(POLL_S)
            self._may_open(job, p)
        if r is not None and not job.probe:
            r.clicks += 1
            r.waits = True
        way = self._way(now, p, how)
        before = self._cursor_box()
        other = self.desk.chosen_beside(el.ref) if way == "choose" else None
        s = self._act(job, el.hwnd, lambda: self._do_click(job, el, p, way, how), el, now)
        self._came(job, p, before, f"{now.said()} {el.row}", bool(_PASTE_LABEL.search(name)))
        if _COPIES.match(name):
            self._copying(p)
        if r is not None:
            return self._landed(job, el, s, p, name, r)
        sent = self._sent(s, p, "click")
        if sent is not None:
            return sent
        if not s.changed:
            self._quiet[el.id] = (s, self.clock())
            return _maybe(Done(False, f"Pressed \"{name}\", but nothing changed so far.",
                               untrusted=True))
        live = getattr(s, "live", None)
        text, undo = f"Clicked \"{name}\": {self._happened(s, p)}.", None
        if live is not None and live.ticked is not None and live.ticked != now.ticked:
            text = f"{'Ticked' if live.ticked else 'Unticked'} \"{name}\"."
            undo = lambda: self._back_tick(el, live.ticked)
        elif live is not None and live.chosen and not now.chosen:
            text = f"Chose \"{name}\"."
            undo = (lambda: self._back_choose(el, other)) if other is not None else None
        elif p.exe in agent.BROWSERS and s.what[:1] == ["title"]:
            undo = lambda: self._back_page(p.hwnd, s.last.title)
        if how in ("tick", "untick") and (live is None or (
                live.ticked if live.ticked is not None else live.chosen) != (how == "tick")):
            return Done(False, f"\"{name}\" didn't take the tick.", untrusted=True)
        return self._surprise(job, s, Done(True, text, changed=_ids(el), undo=undo,
                                           untrusted=True, box=now.role in EDIT),
                              way == "open" or bool(_OPENS.search(name)))

    # ---- a right click and its menu ------------------------------------------------------------

    def _thing(self, el: El, now: Live) -> str:
        """What this menu entry acts on, "" when it is no entry of a right click's menu."""
        m = self._menu
        return m.thing if m is not None and (el.id in m.ids or el.id == "cursor" and
                                             now.role == "MenuItemControl") else ""

    def _right(self, job: Job, el: El, now: Live, p: Place) -> Done:
        """It shows the thing's own menu and does nothing else, so it asks nothing. What is in the
        menu goes through the gate when it is pressed (_judge_it), as what it is: for this thing."""
        self._may_do(job)
        d, before = self.desk, (None, None)
        try:
            before = self.see.menu_before(el.id)
        except Exception:
            log.debug("hands: what is there before the menu?", exc_info=True)
        old = d.cursor()
        s = self._act(job, el.hwnd, lambda: self._do_click(job, el, p, "mouse", "right"), el, now)
        menu = None
        try:
            menu = self.see.menu(el.id, before)
        except Exception:
            log.debug("hands: the menu can't be read", exc_info=True)
        thing = now.name or el.row or _plain_title(p.title)
        if p.exe == "explorer.exe":                  # the click selects what it is on
            thing = ", ".join(re.split(r"[\\/]", f)[-1] for f in d.selected_files(p.hwnd)[:5]) or thing
        what = f"Right-clicked \"{_word(control_see.mask(now.name or el.row)) or 'it'}\""
        spot = d.cursor()
        if menu is None and not s.changed:
            d.set_cursor(*old)
            return _maybe(Done(False, f"{what}, but no menu came up.", untrusted=True))
        self._menu = RightMenu(el, thing, before, menu, d.look(el.hwnd), old, spot)
        if not self._menu.ids:
            return Done(True, f"{what}. Something came up, but its entries can't be read. If it is the menu: "
                              "press_keys with down, up, enter or escape; a picture shows it.",
                        changed=_ids(el), untrusted=True, menu=True, his=f"{what}.")
        return Done(True, f"{what}. Its menu is open, nothing in it is pressed yet:\n{menu.text}",
                    changed=_ids(el), untrusted=True, menu=True, his=f"{what}.")

    def _still_up(self, m: RightMenu) -> bool:
        if m.menu is not None and (m.ids or m.windows):
            return bool(self.see.menu_up(m.menu))
        now = self.desk.look(m.el.hwnd)              # nobody can read it: does all look as it did with it?
        cells = Settle.cells(m.look, now)
        return now.front == m.look.front and cells is not None and not cells.any()

    def _after_entry(self, name: str, args: dict, done: Done) -> Done:
        """An entry or a key was pressed: is the menu gone, or did it open a smaller one?"""
        m = self._menu
        m.used = True
        try:
            if m.ids or m.windows:
                up = self._still_up(m)
            else:                                    # only the arrows leave one open that can't be read
                up = name == "press_keys" and str(args.get("keys") or "").strip().lower() in _MENU_MOVES
                m.look = self.desk.look(m.el.hwnd)
            if up and m.ids:
                again = self.see.menu(m.el.id, m.before)
                if again is not None and again.ids:
                    fresh = set(again.ids) - set(m.ids)
                    m.menu = again
                    if fresh:
                        done.his = done.text
                        done.text += f"\nThe menu shows more now:\n{again.text}"
        except Exception:
            log.debug("hands: is the menu still open?", exc_info=True)
            up = False
        if not up:
            self._menu = None
            self._cursor_back(m)
        done.menu = up and done.ok
        return done

    def _cursor_back(self, m: RightMenu) -> None:
        if self.desk.cursor() == m.spot:             # he hasn't taken the mouse since
            self.desk.set_cursor(*m.old)

    def order_ends(self, well: bool = False) -> None:
        """No menu of ours stays open by accident: Escape, once, and only while it is there, its window is in
        front and he isn't using the PC. well: "right click this" was all he wanted, so the menu is what he
        asked for: it stays, and his next words may choose from it."""
        if well and self._menu is not None and not self._menu.used:
            return
        m, self._menu = self._menu, None
        if m is None:
            return
        try:
            self._ready_thread()
            d = self.desk
            fg = int(d.foreground() or 0)
            if (d.same_window(fg, m.el.hwnd) or fg in m.windows) and self._still_up(m) and \
                    d.his_input() >= QUIET_S:
                d.press([], "escape")
                self._cursor_back(m)
        except Exception:
            log.debug("hands: the menu could not be closed", exc_info=True)

    def _menu_key(self, job: Job, p: Place, el, now, mods: list, key: str) -> None:
        """A key while a right click's menu is open: moving in it and closing it are free. Enter presses
        the entry it is on. A letter picks one that nobody can name beforehand, so it asks."""
        if not mods and key in _MENU_MOVES | {"escape"}:
            return
        if not mods and key in ("enter", "space") and el is not None and now.role == "MenuItemControl":
            return self._judge(job, el, now, p)
        thing = _word(control_see.mask(self._menu.thing), 80)
        self._need(job, "risky", f"Press {'+'.join([*mods, key])} in the menu of \"{thing}\": I can't read what "
                                 "it chooses there", p.hwnd, p.host, thing)

    def _into(self, job: Job, el: El, p: Place, name: str) -> Done:
        """A click on a text box: the cursor goes there, and nothing else happens."""
        self._his_turn(job)
        self._cursor_in(job, el)
        return _light(Done(True, f"The cursor is in \"{name}\".", changed=_ids(el), untrusted=True))

    def _may_open(self, job: Job, p: Place) -> None:
        """Opening what is selected in a folder window: documents and folders at once; what is
        or may be a program waits."""
        files = self.desk.selected_files(p.hwnd)
        if not files:
            return self._need(job, "run", "Open what is selected in the folder: I can't read what "
                                          "it is", p.hwnd, p.title)
        odd = [f for f in files if not self.desk.is_folder(f) and
               os.path.splitext(f)[1].lower().lstrip(".") not in _DOCUMENTS or
               not fetch.right_name(f)]
        if odd:
            self._need(job, "run", f"Open {self._files(odd)} from \"{_word(self._titled(p))}\": it "
                                   "is or may be a program", p.hwnd, *files,
                       about=aims.programs(job.said, odd, self._beside(p)))

    @staticmethod
    def _way(now: Live, p: Place, how: str) -> str:
        """The control's own action for this, "mouse" when it has none."""
        if how in ("double", "mouse"):
            return "mouse"
        order = ("tick", "choose", "press", "open", "default")
        if now.role in ("ListItemControl", "TreeItemControl", "DataItemControl") and \
                p.exe not in agent.BROWSERS:
            order = ("choose", "tick")               # Invoke would open it
        elif now.role not in ("CheckBoxControl", "RadioButtonControl", "TabItemControl"):
            order = ("press", "tick", "open", "choose", "default")
        return next((w for w in order if w in now.can), "focus" if now.role in EDIT else "mouse")

    def _do_click(self, job: Job, el: El, p: Place, way: str, how: str) -> None:
        d = self.desk
        if way != "mouse":
            return d.do(el.ref, way)
        self._bring(job, el.hwnd)
        d.show(el.ref)
        now = self._live(el)
        l, t, r, b = now.rect
        x, y = (l + r) // 2, (t + b) // 2
        wl, wt, wr, wb = d.rect(el.hwnd)
        menu = self._menu is not None and el.id in self._menu.ids and self._menu.windows    # it may stick out
        if r - l < 2 or b - t < 2 or not (menu or wl <= x < wr and wt <= y < wb):
            raise agent.Refused(f"\"{_word(now.said())}\" isn't on screen.")
        if not d.owns(el.ref, x, y):
            raise agent.Refused(f"Something else covers \"{_word(now.said())}\", so I didn't "
                                "click.")
        self._still_free(job, el.hwnd)
        old = d.cursor()
        right = {"right": True} if how == "right" else {}
        if d.click(x, y, 2 if how == "double" else 1, job.stopped, **right) is False:
            d.set_cursor(*old)
            raise Stopped("Stopped. Clicked nothing.")
        if right:
            return                                   # moving the mouse now could close the menu
        if d.cursor() == (x, y):                     # he hasn't taken the mouse since
            d.set_cursor(*old)

    def _option_risk(self, name: str, p: Place, job: Job, el: El, now: Live, known: bool = False) -> str:
        """What choosing this entry may do, "" when it is proven to do nothing that matters. known: only what
        the word itself says, before the entry's real name was read off the list."""
        risk = kinds.risky(name, "ButtonControl", p.page, p.host)
        if risk and gate.only_shows(name, now.said()):
            risk = ""
        if risk or known or agent.norm_text(now.value or "") == agent.norm_text(name):
            return risk
        r = gate.option(name, now.said(), self._step(job, el, now, p, now.role, now.said(),
                                                     self.desk.around(el.ref)))
        return r.what if r is not None else ""

    def _need_option(self, job: Job, el: El, now: Live, p: Place, want: str) -> None:
        what = self._option_risk(want, p, job, el, now)
        self._need(job, "choose", f"Choose \"{_word(want, 100)}\" in \"{_word(now.said())}\" on "
                                  f"{p.name}", p.hwnd, p.host, now.name, want,
                   money=what == "pay" or p.care == "money",
                   about=self._aim(job, p, want, box=now.name))

    def _choose(self, job: Job, el: El, now: Live, p: Place, want: str,
                args: dict | None = None) -> Done:
        """One entry of a drop-down, by its text."""
        name = _word(now.said())
        if fetch.named(want, "ButtonControl"):
            raise agent.Refused("That entry saves a file: click it by its own id.")
        self._judge(job, el, now, p, f"Set \"{name}\" to \"{_word(want)}\"")
        if self._option_risk(want, p, job, el, now, known=True):
            self._need_option(job, el, now, p, want)
        if agent.norm_text(now.value or "") == agent.norm_text(want):
            return Done(True, f"\"{name}\" was already \"{_word(want)}\".", changed=_ids(el))
        self._his_turn(job)
        self._live(el)
        entries = self.desk.options(el.ref)
        w = agent.norm_text(want)
        hit = [o for o in entries if agent.norm_text(o[1]) == w] or \
              [o for o in entries if w and w in agent.norm_text(o[1])]
        if len(hit) != 1:
            self.desk.do(el.ref, "shut")
            have = ", ".join(_word(n, 30) for _, n in entries[:12]) or "nothing"
            return Done(False, f"\"{name}\" has no single entry like \"{_word(want)}\". It has: "
                               f"{have}.", untrusted=True)
        if self._option_risk(hit[0][1], p, job, el, now):
            if agent.norm_text(hit[0][1]) == w:
                try:
                    self._need_option(job, el, now, p, hit[0][1])
                except Exception:
                    self.desk.do(el.ref, "shut")
                    raise
        if self._option_risk(hit[0][1], p, job, el, now) and agent.norm_text(hit[0][1]) != w:
            self.desk.do(el.ref, "shut")
            if job.trust or args is None:
                raise agent.Refused(f"\"{name}\" has \"{_word(hit[0][1])}\", not just "
                                    f"\"{_word(want)}\", so I left it.")
            args["option"] = hit[0][1]               # asked, and looked up again, as it is
            self._need_option(job, el, now, p, hit[0][1])
        old = now.value
        s = self._act(job, el.hwnd, lambda: self.desk.do(hit[0][0], "choose"), el, now)
        live = getattr(s, "live", None)
        if live is None or agent.norm_text(live.value or "") != agent.norm_text(hit[0][1]):
            return Done(False, f"\"{name}\" didn't take \"{_word(want)}\".", untrusted=True)
        return Done(True, f"Set \"{name}\" to \"{_word(hit[0][1])}\".", changed=_ids(el),
                    untrusted=True,
                    undo=(lambda: self._back_option(el, hit[0][1], old)) if old else None)

    # ---- typing ------------------------------------------------------------------------------

    def _t_type_text(self, job: Job, args: dict) -> Done:
        text = str(args.get("text") or "")
        if args.get("id"):
            el = self._el(job, args["id"])
        elif "cursor" in job.els:
            el = job.els["cursor"]
        else:
            ref = self.desk.focused_ref()
            f = self.desk.live(ref) if ref is not None else None
            term = (self.desk.exe(int(self.desk.foreground() or 0)) or "").lower()
            if f is None or not (f.role in EDIT or f.role == "DocumentControl" or
                                 kinds.terminal(term)):
                raise agent.Refused("The cursor isn't in a text box: say which box, by its id.")
            el = job.els["cursor"] = El("cursor", ref, int(self.desk.foreground() or 0), f.name,
                                        f.role)
        now, p = self._live(el), self._place(el.hwnd)
        if "\n" in text and not now.lines and self._box(el, now, p)[0] == "ai":
            now = replace(now, lines=True)           # the box of an AI chat takes lines, also when it doesn't say so
        kind = self._typable(job, el, now, p, text)
        one = now.role in EDIT and not now.lines
        asked = args.get("mode")
        place = str(args.get("place") or "") if asked != "replace" else ""
        if place == "start" and one:
            raise agent.Refused("Only a note or a document has a start to write at.")
        if place:
            asked = "add"
        mode = asked or ("replace" if one and (el.id != "cursor" or
                                                          kind == "search") else "add")
        if mode == "replace" and now.role not in EDIT:
            mode = "add"                             # a whole document is never replaced
        w = self.wrote
        if mode == "replace" and self._stays(job, el, now, kind, text):
            mode = asked = "add"
        label = _word(now.name, 40)
        job.swaps = asked == "replace" and w is not None and self._box_of(w, el) and (
            now.value is None or _holds(now.value, w.text))
        if job.swaps and self._rewrites(job, text, p, kind, el) and not args.get("enter"):
            return self._t_rewrite(job, {"text": text})      # only that text; the rest of the page stays
        if kind == "note" and mode == "replace" and (now.value or "").strip():
            kind = "other"                           # what he wrote there would be gone
        self._may_write(job, text, p, kind, label, el)
        if kind == "terminal" and not job.probe:
            self._into_terminal(p, text)
        if kind == "search" and not args.get("enter") and (p.host or p.exe not in _AT_HOME) and \
                (p.host or p.exe, _squash(text)) not in self._shown_him and any(
                    _squash(t) == _squash(text) for t in getattr(job.said, "borrowed", ()) or ()):
            self._need(job, "type", f"Type {_quoted(text)} into "      # suggestions: gone at once
                                    f"{f'\"{label}\" on ' if label else ''}{p.name}: it may be "
                                    "sent while it is typed, with words from what I read",
                       p.hwnd, p.host, text)
            self._told(job, p, text)
        done = self._write(job, el, now, p, text, mode,
                           place or ("end" if asked == "add" else ""))
        if not done.ok or not args.get("enter"):
            return done
        again = Job(job.said, job.cancel, els=job.els, skip=job.skip)
        entered = self._run("press_keys", {"keys": "enter", "_in": el}, again)
        entered.text = f"{done.text} {entered.text}"
        entered.changed = done.changed
        entered.undo = entered.undo or (None if entered.ok else done.undo)
        return entered

    def _stays(self, job: Job, el: El, now: Live, kind: str, text: str) -> bool:
        """A box of several lines holds text that isn't Jarvis's own, and he ordered no replacing: the new text
        goes under it."""
        old, w = (now.value or "").strip(), self.wrote
        return bool(old) and (now.lines or now.role == "DocumentControl") and \
            kind not in ("search", "terminal", "ai") and not _keeps_most(text, old) and \
            not (w is not None and self._box_of(w, el) and _same_text(old, w.text)) and not orders_replacing(job.said)

    def _typable(self, job: Job, el: El, now: Live, p: Place, text: str) -> str:
        """What this box is; a password box is his (Him)."""
        kind, f = self._box(el, now, p)
        if not text.strip() and (text or kind != "search"):      # "" takes a search out again
            raise agent.Refused("There is nothing to type.")
        if len(text) > MAX_TEXT:
            raise agent.Refused(f"That is too long to type (at most {MAX_TEXT} characters).")
        # A tab makes the columns of a table in a document; in a form it would go to the next box.
        if any((ord(c) < 32 and c not in ("\n\t" if kind == "note" else "\n")) or ord(c) == 127 for c in text):
            raise agent.Refused("Only plain text can be typed.")
        if kind == "secret":
            self._by_him(job, el, now, p, self._his_line(now, p))
        if "\n" in text and (not now.lines or kind == "terminal"):
            raise agent.Refused("That box takes one line only.")
        if not kind:
            raise agent.Refused(f"\"{_word(now.said())}\" doesn't take text.")
        if kind == "address":
            raise agent.Refused("That's the address bar: open the page or search instead.")
        if passwords.spoken(text):
            self._by_him(job, el, now, p, f"Type it yourself into \"{_word(now.said(), 40)}\" on "
                                          f"{p.name}: there is a password in it")
        if kind == "other" and p.exe in DOCS and p.page == "ok" and (
                now.lines or now.role == "DocumentControl"):
            return "note"                            # the page itself, not a box of a dialog
        return kind

    def _sep(self, job: Job, el: El, now: Live, p: Place, text: str, end: bool) -> str:
        """What goes in front of added text: a new line in a note or document, a space in a box
        of one line or a chat; his "same line" / "next line" wins. Read where the cursor is."""
        at = self.desk.caret(el.ref)
        if at is None:
            at = (re.split(r"[\r\n]", now.value or "")[-1], "")
        left, right = at
        if not left or text[:1] == "\n":
            return ""                                # an empty line: that is its place
        his = " ".join(_his(job.said))
        one = now.role in EDIT and not now.lines
        if _NEXT_LINE.search(his) and not one:
            return "\n"
        here = one or right.strip() or _SAME_LINE.search(his) or \
            self._box(el, now, p)[0] in ("chat", "ai", "search") or \
            not end and el.id == "cursor" and left[-1:].isspace()     # in his own sentence
        if not here:
            return "\n"
        return "" if left[-1:].isspace() or re.match(r"[\s,.;:!?)]", text) else " "

    def _write(self, job: Job, el: El, now: Live, p: Place, text: str, mode: str,
               place: str = "") -> Done:
        """Put the text in; through the control itself where that is safe, else with keys.
        place: "end" goes behind what is there, wherever the cursor is; "start" before it, on a
        line of its own."""
        self._may_do(job)
        d, name, sep, tail = self.desk, _word(now.said()), "", ""
        before = now.value
        if not text and before is not None and not before.strip():
            return Done(True, f"\"{name}\" was already empty.", changed=_ids(el), untrusted=True)
        if mode == "add" and before and now.role in EDIT and not now.lines:
            sep = "" if before[-1:].isspace() or re.match(r"[\s,.;:!?)]", text) else " "
            want = before + sep + text if el.id != "cursor" else None     # else at the cursor
        else:
            want = text if mode == "replace" or not before else None
        direct = want is not None and "value" in now.can and now.readonly is False and not job.keys and \
            not (now.lines and d.chromium(el.hwnd))   # web editors lose track of a set value

        def took(v) -> bool:
            """The text is in there now, and not only because it was before."""
            if not text:
                return not (v or "").strip()
            if mode == "replace":
                return _arrived("", v, text) and (not before or not _same_text(v, before))
            return _arrived(before, v, text) or "\n" in text and \
                _arrived(_no_marks(before), _no_marks(v), _no_marks(text))
        s, typed, redo = None, text, False
        if direct:
            def put():
                d.set_value(el.ref, want)            # stopped right after it, the text stands there
                self.wrote = Wrote(el, p.host, text, before, None, mode == "replace" and bool(before), sep)
            s = self._act(job, el.hwnd, put, el, now, start_s=0.4)
            live = getattr(s, "live", None)
            if live is None or not (_same_text(live.value, want) or took(live.value)):
                log.info("hands: the box didn't keep a set value, typing it")
                direct, now = False, self._live(el)
                if mode == "add" and _same_text(now.value, before):
                    sep = ""                         # typed at the end, it is found again there
                elif mode == "add":
                    typed, redo = want, True         # it holds something of it: all of it again
        clear, self.lifted = redo or not text or mode == "replace" and bool(before), None
        if not direct:
            self.wrote = None
            add = mode == "add" and not redo

            def keys():
                nonlocal typed, sep, tail
                self._cursor_in(job, el)
                if add and place == "start":
                    self._still_free(job, el.hwnd)
                    d.press(["ctrl"], "home")
                    line = d.caret(el.ref)           # the first line: has it anything in it?
                    line = line[1] if line else "?" if before is None else \
                        re.split(r"[\r\n]", before)[0]
                    tail = "\n" if line and text[-1:] != "\n" else ""
                    typed = text + tail
                    return self._keys_in(job, el, typed, clear)
                if add and (place or el.id != "cursor" and (
                        not was_in or now.role in EDIT and not now.lines)):
                    self._still_free(job, el.hwnd)
                    d.press(["ctrl"], "end")
                if add:
                    sep = self._sep(job, el, now, p, text, place == "end")
                    typed = sep + text
                self._keys_in(job, el, typed, clear)
            was_in = d.has_focus(el.ref)
            try:
                s = self._act(job, el.hwnd, keys, el, now)
                self._mend(job, el, s, "" if clear else before, typed)
            except Stopped as e:                     # in the middle of a long text
                w, live = self.wrote, d.live(el.ref)
                if w is None:
                    raise
                w.host, w.before, w.cleared = p.host, before, clear
                if sep and w.text.startswith(sep):
                    w.sep, w.text = sep, w.text[len(sep):]
                if tail and w.text == typed:
                    w.tail, w.text = tail, text
                w.after = live.value if live is not None else None
                said = str(e)
                if job.stopped():
                    n = min(len(sep) + len(w.text), len(typed))
                    said = f"Stopped. Typed {n} of {len(typed)} letters into \"{name}\", sent " \
                           "nothing."
                return Done(False, said, changed=_ids(el), undo=self._undo_wrote(w),
                            untrusted=True)
        live = getattr(s, "live", None)
        after = live.value if live is not None else None
        self.wrote = Wrote(replace(el, name=live.name if live else el.name), p.host, text,
                           before, after, mode == "replace" and bool(before), sep, tail)
        if after is not None and not (took(after) or mode == "replace" and
                                      _same_text(after, text)):
            return Done(False, f"Typed into \"{name}\", but the box shows something else.",
                        undo=self._undo_wrote(self.wrote), untrusted=True)
        if not s.changed:
            return _maybe(Done(False, f"Typed into \"{name}\", but the box doesn't show it.",
                               undo=self._undo_wrote(self.wrote), untrusted=True))
        if job.stopped():
            return Done(False, f"Stopped. Typed \"{_word(text)}\" into \"{name}\", sent nothing.",
                        changed=_ids(el),
                        undo=self._undo_wrote(self.wrote))
        gone = f" (it held \"{_word(before)}\")" if mode == "replace" and before else ""
        self._typed_on(p, el, text)
        if not text:
            return Done(True, f"\"{name}\" is empty now{gone}.", changed=_ids(el),
                        undo=self._undo_wrote(self.wrote), untrusted=True)
        return Done(True, f"Typed \"{text}\" into \"{name}\"{gone}.", changed=_ids(el),
                    undo=self._undo_wrote(self.wrote), untrusted=True)

    def _typed_on(self, p: Place, el: El, text: str) -> None:
        """The world knows what stands on a page unsent: it doesn't close that page without a word."""
        tell, now = getattr(self.world, "typed", None), self._live(el)
        if tell is None or self._box(el, now, p)[0] in ("search", "address"):
            return

        def held() -> bool:
            live = self.desk.live(el.ref)
            return live is not None and (live.value is None or _holds(live.value, text))
        tell(el.hwnd, text, held)

    def _mend(self, job: Job, el: El, s: Settle, before: str | None, text: str) -> None:
        """Letters of the end that never arrived are typed once more; nothing else is touched.
        Text that is wrong in its middle stays as it is: the caller says so."""
        for _ in range(2):
            live = self.desk.live(el.ref)
            if live is None or live.value is None or before is None:
                return
            s.live = live
            rest = _missing(before, live.value, text)
            if not rest:
                return
            log.info("hands: %d letters didn't arrive, typing them again", len(rest))
            try:
                self._cursor_in(job, el)
                self._still_free(job, el.hwnd)
                self._type_keys(job, el, rest)
            except Stopped:
                more = self.wrote.text if self.wrote else ""
                self.wrote = Wrote(el, "", text[:len(text) - len(rest)] + more, None, None)
                raise
            self.sleep(2 * POLL_S)
        s.live = self.desk.live(el.ref)

    def _cursor_in(self, job: Job, el: El) -> None:
        """The cursor goes into this box and is really there."""
        d = self.desk
        self._bring(job, el.hwnd)
        if not d.has_focus(el.ref):
            d.do(el.ref, "focus")
            end = self.clock() + 0.6
            while not d.has_focus(el.ref):
                if self.clock() >= end:
                    raise agent.Refused("The cursor doesn't go into that box, so I didn't type.")
                self.sleep(0.02)

    def _keys_in(self, job: Job, el: El, text: str, clear: bool) -> None:
        d = self.desk
        self._cursor_in(job, el)
        self._still_free(job, el.hwnd)
        if el.id == "cursor":
            self._as_planned(job)
        if clear:
            d.press(["ctrl"], "a")
            if not text:
                return d.press([], "backspace")
        self._type_keys(job, el, text)

    def _type_keys(self, job: Job, el: El, text: str) -> None:
        d, sent = self.desk, 0
        exe = (d.exe(el.hwnd) or "").lower()
        slow, own = exe in SLOW, exe in DOCS
        for part in re.findall(rf"\n|[^\n]{{1,{CHUNK}}}", text):
            if job.stopped() or sent and (       # a long text: still ours to type?
                    d.his_input() < QUIET_S or not d.has_focus(el.ref) or
                    not d.same_window(int(d.foreground() or 0), el.hwnd)):
                break
            if part == "\n":
                d.press([] if own else ["shift"], "enter")     # a new line, never a send
                sent += 1
                continue
            for bit in part if slow else (part,):
                n = d.type_text(bit, job.stopped)    # it looks before every letter
                n = len(bit) if n is None else n
                sent += n
                if n < len(bit):
                    break
                if slow:
                    self.sleep(LETTER_S)
        if sent < len(text):
            if sent:
                self.wrote = Wrote(el, "", text[:sent], None, None)
            raise Stopped(f"Stopped typing after \"\u2026{text[max(0, sent - 25):sent]}\"."
                          if sent else "Stopped. Typed nothing.")

    def _t_rewrite(self, job: Job, args: dict) -> Done:
        """Exactly what was typed last becomes the new text."""
        new, w = str(args.get("text") or ""), self.wrote
        if w is None:
            raise agent.Refused("I haven't typed anything here yet that could be changed.")
        if not new.strip():
            return self._put_back(w, None)
        job.raise_it = True
        now, p = self._live(w.el), self._place(w.el.hwnd)
        if p.host != w.host:
            raise agent.Refused("That page isn't open any more.")
        self._typable(job, w.el, now, p, new)
        if getattr(job.said, "secret" if self._local(p) else "foreign", False) and not orders_text(job.said) or \
                not wants_change(job.said):          # a page's words, or he asked for no change
            self._need(job, "type", f"Type \"{new}\" into {p.name}", p.hwnd, p.host)
        old = w.text
        if w.after is not None and not w.cleared and not _same_text(now.value, w.after):
            w = replace(w, before=None)              # he wrote on in this box: only this text may go later
        try:
            s = self._swap(job, w, now, new)
        except Stopped as e:
            part = self.wrote
            if part is None or part.text == w.text:
                raise
            live = self.desk.live(w.el.ref)
            n = self.wrote = Wrote(w.el, w.host, part.text, w.before, live.value if live else None,
                                   w.cleared, w.sep, w.tail)
            return Done(False, f"Stopped. The old text is gone, {len(n.text)} of {len(new)} "
                               "letters of the new one are there." if job.stopped() else str(e),
                        changed=_ids(w.el), undo=lambda: self._put_back(n, old), untrusted=True)
        live = getattr(s, "live", None)
        after = live.value if live is not None else None
        if not s.changed or (after is not None and not _holds(after, new)):
            return Done(False, "The box didn't take the new text.", untrusted=True)
        n = self.wrote = Wrote(w.el, w.host, new, w.before, after, w.cleared, w.sep,
                               w.tail)
        return Done(True, f"It now says \"{new}\".", changed=_ids(w.el),
                    undo=lambda: self._put_back(n, old))

    def _swap(self, job: Job, w: Wrote, now: Live, new: str) -> Settle:
        """The typed text -> new; the rest of the box stays letter for letter."""
        d, held, spot, cut, more = self.desk, now.value, -1, len(w.sep), len(w.tail)
        if held is not None:
            flat, mine = _flat(held), _fold(w.text)
            seen = _fold(flat)                       # same length: the places are the same
            n = seen.count(mine)
            if not n:
                raise agent.Refused("The text there was changed since, so I left it alone.")
            spot = seen.find(mine) if n == 1 else -1
            if n > 1 and w.before is not None and _same_text(w.after, held) and not w.cleared:
                spot = _place_of(_fold(w.before), seen,
                                 _fold(w.sep) + mine + w.tail)        # his own twin
                spot += len(w.sep) if spot >= 0 else 0
            if spot < 0 or new or seen[max(0, spot - cut):spot] != w.sep:
                cut = 0                              # else with what was put before and after it
            if spot < 0 or new or seen[spot + len(mine):][:more] != w.tail:
                more = 0
            if spot >= 0 and "value" in now.can and now.readonly is False and \
                    now.role in EDIT and not (now.lines and d.chromium(w.el.hwnd)):
                want = flat[:spot - cut] + new + flat[spot + len(w.text) + more:]
                s = self._act(job, w.el.hwnd, lambda: d.set_value(w.el.ref, want), w.el, now)
                live = getattr(s, "live", None)
                if live is not None and (_same_text(live.value, want) or
                                         new and _arrived(held, live.value, new)):
                    return s
                now = self._live(w.el)

        def by_keys():
            self._cursor_in(job, w.el)
            nth = _fold(held or "")[:spot].count(_fold(w.text)) if spot >= 0 else None
            if not d.select_text(w.el.ref, w.text, nth):
                raise agent.Refused("I can't tell exactly where that text is, so I left it.")
            if new:
                return self._type_keys(job, w.el, new)
            for key in ["backspace", *["right", "backspace"] * more, *["backspace"] * cut]:
                self._check_stop(job)                # the text, the line after it, the one before
                d.press([], key)
        return self._act(job, w.el.hwnd, by_keys, w.el, now)

    def _plan_fill(self, job: Job, fields: list) -> list[tuple]:
        """[(what, element, value)]: every field is read and judged, and asked about in one
        question, before the first one is touched. A password box comes last: that is his."""
        plan, ask, his, chosen, money, risky = [], [], [], [], False, False
        if not fields:
            raise agent.Refused("There is nothing to fill in.")
        for f in fields[:40]:
            el, v = self._el(job, f.get("id")), f.get("value")
            now, p = self._live(el), self._place(el.hwnd)
            if isinstance(v, bool):
                if now.ticked is None and now.chosen is None:
                    raise agent.Refused(f"\"{_word(now.said())}\" is not something to tick.")
                look = Job(job.said, job.cancel, els=job.els, filling=True)
                try:
                    if v != (now.ticked if now.ticked is not None else now.chosen):
                        self._judge(look, el, now, p, f"{'Tick' if v else 'Untick'} "
                                                      f"\"{_word(now.said())}\"")
                except Ask as a:
                    ask.append(a.line)
                    money = money or a.money
                plan.append(("tick", el, v))
            elif now.role == "ComboBoxControl" and now.readonly is not False:
                chosen.append(f"{_word(now.said(), 40)}: \"{v}\"")
                look = Job(job.said, job.cancel, els=job.els, filling=True)
                what = self._option_risk(str(v), p, look, el, now)
                risky, money = risky or bool(what), money or what == "pay" or \
                    bool(what) and p.care == "money"
                plan.append(("option", el, str(v)))
            elif self._box(el, now, p)[0] == "secret":
                his.append(("his", el, ""))
            else:
                kind = self._typable(job, el, now, p, str(v))
                kind = "other" if kind == "note" else kind    # a form is filled, never a note
                label = _word(now.name, 40)
                if not self._his_text(job, str(v), p, kind, label, el):
                    ask.append(f"{label or el.id}: \"{v}\"")
                else:                                # one question shows all that would stand there
                    chosen.append(f"{label or el.id}: \"{v}\"")
                plan.append(("text", el, str(v)))
        if ask or risky:                             # one question shows every choice too
            p = self._place(plan[0][1].hwnd)
            self._need(job, "type",
                       f"Fill in on {p.name}: " + "; ".join([*ask, *chosen]), p.hwnd, p.host,
                       money=money)
        return plan + his

    def _t_fill(self, job: Job, args: dict) -> Done:
        plan = self._plan_fill(job, args.get("fields") or [])
        self._may_do(job)
        done, undos = [], []

        def back():
            bad = [r.text for r in (u() for u in reversed(undos)) if isinstance(r, Done)
                   and not r.ok]
            return Done(not bad, " ".join(bad) or f"The {len(undos)} fields are as they were.")
        for i, (what, el, v) in enumerate(plan):
            sub = Job(job.said, job.cancel, els=job.els, skip=job.skip, trust=bool(job.seen), filling=True)
            if what == "his":
                try:
                    now, p = self._live(el), self._place(el.hwnd)
                    self._by_him(sub, el, now, p, self._his_line(now, p))
                except (Stopped, agent.Refused) as e:
                    return Done(False, f"Filled {i} of {len(plan)}: {e}", changed=done,
                                undo=back if undos else None, untrusted=True)
                except Him as h:
                    r = self._his(h)
                    r.text = f"Filled in {i} of {len(plan)}. The rest is his: {h.line}."
                    r.changed, r.undo = done, back if undos else None
                    return r
            try:
                self._check_stop(sub)
                now, p = self._live(el), self._place(el.hwnd)
                if what == "text":
                    kind = self._typable(sub, el, now, p, v)
                    r = self._write(sub, el, now, p, v, *(("replace",) if now.role in EDIT and not self._stays(
                        sub, el, now, kind, v) else ("add", "end") if now.role in EDIT else ("add",)))
                elif what == "option":
                    r = self._choose(sub, el, now, p, v)
                else:
                    r = self._t_click(sub, {"id": el.id, "how": "tick" if v else "untick"})
            except (Stopped, agent.Refused, Ask) as e:
                r = Done(False, str(e))
            except Exception:
                log.exception("hands: a field failed")
                r = _maybe(Done(False, MAYBE)) if sub.sent else \
                    Done(False, "The app didn't take it.")
            if r.undo:
                undos.append(r.undo)
            if not r.ok:
                rest = ", ".join(_word(e.name, 30) or e.id for _, e, _ in plan[i:])
                got = Done(False, f"Filled {i} of {len(plan)}: {r.text} Not done: {rest}.",
                           changed=done, undo=back if undos else None, untrusted=True)
                return _maybe(got) if getattr(r, "unsure", False) else got
            done.append(el.id)
        said = "; ".join(f"{_word(e.name, 30) or e.id}: {'ticked' if v is True else 'emptied' if v == '' else v}"
                         for _, e, v in plan)
        return Done(True, f"Filled in {said}. Not submitted.", changed=done, undo=back,
                    untrusted=True)

    # ---- keys --------------------------------------------------------------------------------

    def _t_press_keys(self, job: Job, args: dict) -> Done:
        d, keys = self.desk, str(args.get("keys") or "")
        box = args.get("_in")
        hwnd = box.hwnd if box else int(d.foreground() or 0)
        if not hwnd or d.is_shell(hwnd):
            raise agent.Refused("There is no window in front for that key.")
        p = self._place(hwnd)
        ref = box.ref if box else d.focused_ref()
        now = d.live(ref) if ref is not None else None
        el = box or (El("cursor", ref, hwnd, now.name, now.role) if now else None)
        kind, f = self._box(el, now, p) if now else ("", None)
        mods, key = self._may_press(job, keys, p, el, now, kind, f)
        combo = "+".join(mods + [key])
        times = 1 if key in ("enter", "delete") else max(1, min(int(args.get("times") or 1), 50))

        def go():
            if box is None:
                self._as_planned(job)
            for i in range(times):
                if job.stopped():
                    raise Stopped(f"Stopped. Pressed {combo} {i} of {times} times.")
                if i and d.his_input() < QUIET_S:
                    raise Stopped(BUSY)
                self._front(hwnd)
                if box is not None and not d.has_focus(box.ref):
                    raise Stopped("The cursor left the box, so I didn't press Enter.")
                d.press(mods, key)
        if box is not None:
            self._cursor_in(job, box)
        s = self._act(job, hwnd, go, el, now)
        if combo in ("enter", "ctrl+c", "escape", "esc"):
            self._typed_there, self._blind_enter = (0, ""), 0        # the command line is empty again
        if combo in ("ctrl+c", "ctrl+x", "ctrl+insert"):
            self._copying(p)
        elif key not in {*agent.NAV_KEYS, "enter", "backspace", "delete"} and combo not in (
                "ctrl+z", "ctrl+y", "ctrl+shift+z"):
            was = (ref, now.value) if now is not None else None
            self._came(job, p, was, pasted=combo in _PASTE_KEYS)
        n = f" {times} times" if times > 1 else ""
        sent = self._sent(s, p, "keys")
        if sent is not None:
            return sent
        live = d.live(ref) if now is not None else None
        same = now is None or live is None or _same_text(live.value, now.value)
        light = _light if same and (key in agent.NAV_KEYS or combo in _LIGHT_KEYS) else (lambda x: x)
        if not s.changed:
            return light(_maybe(Done(False, f"Pressed {combo}{n}, but nothing changed.")))
        back = {"+": "-", "=": "-", "-": "+"}.get(key) if mods == ["ctrl"] else None
        undo = (lambda: self._again_keys(hwnd, mods, back, times)) if back else None
        return light(self._surprise(job, s, Done(True, f"Pressed {combo}{n}: {self._happened(s, p)}.",
                                                 undo=undo, untrusted=True), bool(mods)))

    def _may_press(self, job: Job, keys: str, p: Place, el, now, kind: str, f) -> tuple:
        """(modifiers, key) when this key may be pressed here at once; else it is asked."""
        got = agent.parse_keys(keys)
        mods = sorted({t for t in got if t in agent.MOD_NAMES})
        rest = [t for t in got if t not in agent.MOD_NAMES]
        if len(rest) != 1:
            raise agent.Refused("One key at a time (with ctrl, shift or alt).")
        key = rest[0]
        if len(key) == 1 and key.isalpha() and key.isupper():
            key, mods = key.lower(), sorted({*mods, "shift"})
        if len(key) > 1 and key not in {**agent.VK, **_MORE_VK}:
            raise agent.Refused(f"There is no key called \"{_word(key)}\".")
        combo = "+".join(mods + [key])
        if (*mods, key) in agent.CLOSE_KEYS:
            raise agent.Refused("Closing has its own tool: use that one, with the id.")
        if combo == "win+x" and not any(control_keys.named(mods, key, s) for s in _his(job.said)):
            raise agent.Refused("In that menu two letters turn the PC off. Open what he wants by its name instead.")
        if self._menu is not None and (p.hwnd == self._menu.el.hwnd or p.hwnd in self._menu.windows):
            self._menu_key(job, p, el, now, mods, key)
            return mods, key
        box = bool(kind) and kind != "terminal" or now is None and p.exe in DOCS | {"excel.exe"}
        if len(key) == 1 and mods in ([], ["shift"]) and (
                box or kind == "terminal" or p.exe in DOCS | {"excel.exe"}):
            raise agent.Refused("That would write in the text: use type_text.")
        if key == "enter" and mods != ["alt"]:
            self._enter_ok(job, p, kind, el, now, mods)
        elif key == "space" and not mods and now is not None and now.role not in EDIT and \
                kinds.presses(now.role):
            self._judge(job, el, now, p)
        elif p.exe == "explorer.exe" and not box and combo in ("delete", "shift+delete", "ctrl+d"):
            files = self.desk.selected_files(p.hwnd)
            if not files:
                raise agent.Refused("Nothing is selected in the folder in front.")
            gone = combo == "shift+delete" or control_keys.in_the_bin(p.title)
            self._need(job, "delete", (f"Delete for good: {self._files(files)}" if gone else
                                       f"Move to the Recycle Bin: {self._files(files)}"),
                       p.hwnd, *files, for_good=gone, about=None if gone or any(
                           map(self.desk.is_folder, files)) else
                       aims.deleted(job.said, files, self._beside(p)))
        elif combo in _PASTE_KEYS and p.exe != "explorer.exe":
            self._may_paste(job, p, el, now, kind or ("other" if box else ""))
        else:
            r = control_keys.judge(mods, key, p.page, p.exe, p.host, p.title, box, _his(job.said),
                                   p.care, p.deals)
            loss = losses.lost(losses.Step("save", his=tuple(_his(job.said)))) if combo == "ctrl+s" and r is None and not any(
                control_keys.named(mods, key, s) for s in _his(job.said)) else None
            if loss is not None and loss.asks:
                name = _word(self._titled(p))
                self._need(job, "key", f"Save {f'\"{name}\"' if name else 'the file'} in {p.name}{loss.says}", p.hwnd, p.host, _plain_title(p.title))
            if r is not None:
                self._may_key(job, p, mods, key, r)
        return mods, key

    def _may_key(self, job: Job, p: Place, mods: list, key: str, r: control_keys.Key) -> None:
        """This key waits: what it does here, and with what."""
        combo, title = "+".join([*mods, key]), _plain_title(p.title)
        at = f", with \"{_word(self._titled(p))}\" open" if self._titled(p) else ""
        if r.what == "reload":
            return self._need(job, "key", f"Load the page again {'on' if p.host else 'in'} "
                                          f"{p.name}: what is being paid or filled in there may be "
                                          f"lost or go twice{at}", p.hwnd, p.host, title,
                              about=self._aim(job, p, "refresh") or self._aim(job, p, "reload"))
        about = None if r.for_good else self._aim(job, p, " ".join([*mods, key]), press=True) or \
            self._aim(job, p, " ".join([*mods, key]).replace("ctrl", "control"), press=True)
        rows = self._chosen(p) if r.what == "delete" else []
        if rows:
            at = f": {self._files(rows)}"
            about = about or (None if r.for_good else
                              aims.deleted(job.said, rows, self._beside(p)))
        does = f"it {r.does}" if r.does else "I don't know what it does there"
        self._need(job, "delete" if r.what == "delete" else "key",
                   f"Press {combo} in {p.name}: {does}{at}", p.hwnd, p.host, title, *rows,
                   for_good=r.for_good, about=about)

    def _enter_ok(self, job: Job, p: Place, kind: str, el, now, mods=()) -> None:
        """_enter_it; an Enter that would take a page's words in a box here along asks."""
        lines = now is not None and (now.lines or now.role == "DocumentControl")
        on_it = now is not None and now.role not in EDIT    # _judge has its own look at it
        new_line = list(mods) == ["shift"] or lines and not mods and kind not in (
            "search", "ai", "chat", "public", "terminal")
        inside = p.exe in ("explorer.exe", "excel.exe") or now is not None and (
            _TO_BOX.match(now.name) or _SUBJECT.match(now.name))     # it sends nothing yet
        text = "" if new_line or inside or on_it else self._carried(job, p)
        job.carry, job.asked = text, False
        try:
            self._enter_it(job, p, kind, el, now, mods)
            if text and not job.asked:
                name = _word(now.name, 40) if now is not None else ""
                self._carry(job, p, text, "Press Enter" + (f" in \"{name}\"" if name else ""))
        finally:
            job.carry = ""

    def _enter_it(self, job: Job, p: Place, kind: str, el, now, mods=()) -> None:
        """Enter: free in a search box, a text of several lines and where he says "press enter";
        one that sends, posts, runs, pays or submits something waits."""
        mods = list(mods)
        text = (now.value or "").strip() if now is not None and now.role in EDIT else ""
        w = self.wrote
        if not text and w is not None and el is not None and w.el.hwnd == p.hwnd:
            text = w.text
        where = f"\"{_word(now.name, 40)}\" on {p.name}" if now is not None and now.name else p.name
        key = (p.hwnd, p.host, _plain_title(p.title), mods, text)
        lines = now is not None and (now.lines or now.role == "DocumentControl")
        editor = p.exe in {"code.exe", "cursor.exe"} and lines and not re.search(
            r"terminal|command|input", f"{now.name} {now.aid}", re.I)
        if kind == "terminal" or not editor and typer._run_box(
                typer.Ctx(p.hwnd, p.exe, p.title, "", p.page, "", p.rect)):
            typed = self._typed_there
            shows = text or (now.value or "" if now is not None else "")
            does = next(filter(None, map(command_does, (shows, typed[1] if typed[0] == p.hwnd else ""))), "") if control_tier.few() else ""
            if does == "uninstalls" and gate.takes_off(_his(job.said)):
                does = ""                            # his own words
            if control_tier.few() and not shows.strip() and typed[0] != p.hwnd and self._blind_enter != p.hwnd and not any(
                    map(agent._PRESS_ENTER.search, _his(job.said))):
                if not job.probe:
                    self._blind_enter = p.hwnd       # told once: it has looked then
                raise agent.Refused(f"I can't read what stands in {p.name}, and Enter would run it. Look at it first. Press Enter again "
                                    "only if what stands there is what he asked for.")
            if does:                                 # an ordinary command goes; this one nobody can take back
                text = (typed[1] if typed[0] == p.hwnd else "") or shows.strip().splitlines()[-1]
                line = {"deletes": "which deletes for good", "off": "which turns the PC off or signs you out",
                        "lets in": "which gives somebody a right on this PC", "unseen": "and I can't read what that runs",
                        "uninstalls": "which takes a program off the PC",
                        "system": "which fetches or runs something, or changes Windows itself"}[does]
                return self._need(job, {"deletes": "delete", "lets in": "access"}.get(does, "risky"),
                                  "Run \"" + text.replace(chr(34), chr(39)) + f"\" in {p.name}, {line}", *key, for_good=does == "deletes",
                                  about={"say": "run the deleting command"} if does == "deletes" else None)     # nobody can say "rm -rf" aloud
            return self._need(job, "run", f"Run \"{text}\" in {p.name}" if text else
                              f"Press Enter in {p.name}: it runs what stands there", *key,
                              about=self._command(job, text, p))
        on_it = now is not None and now.role not in EDIT and kinds.presses(now.role)
        if p.exe == "explorer.exe" and kind != "search" and not self.desk.is_dialog(p.hwnd) and \
                not (on_it and now.role in agent.COMMAND_TYPES):
            if not text:
                return self._may_open(job, p)
            if re.search("address", now.name if now else "", re.I) or re.search(
                    r"[\\/]", text) or agent.EXEC_RE.search(text):
                self._need(job, "run", f"Open \"{text}\": it may start a program", *key)
            return                                   # a new name for a file
        if kind == "public" and not (lines and mods == ["shift"]):
            return self._need(job, "post", f"Post \"{text}\" on {p.name}" if text else
                              f"Press Enter in {where}: it may post", *key,
                              about=self._aim(job, p, "Enter", press=True) or text and {
                                  "targets": _of_site(p.host), "text": text})
        if kind == "search" or kind == "ai" and "ctrl" not in mods or mods == ["shift"]:
            return
        if on_it:                                    # Enter presses what the cursor is on
            return self._judge(job, el, now, p)
        if p.page == "ok" and kind and now is not None and kinds.MESSAGE_BOX.match(now.name):
            return self._send_ok(job, p, el)         # a chat on a site nobody knows as one
        if p.page == "look":
            if mods:
                return self._mail_ok(job, p, el)
        elif p.page == "chat" and (now is None or kind):
            return self._send_ok(job, p, el)
        if now is not None and now.role not in EDIT and now.name and \
                now.role != "DocumentControl":
            return self._judge(job, el, now, p)
        he_said = any(agent._PRESS_ENTER.search(x) for x in _his(job.said))
        if not kind and gate.enter(
                self._step(job, el, now, p, now.role, self._label(now)) if now is not None and el is not None else None,
                p.exe in DOCS | {"excel.exe"} or lines, self.desk.is_dialog(p.hwnd), he_said) is not None:
            return self._need(job, "submit", f"Press {'+'.join([*mods, 'Enter'])} in {where}: I can't read what it "
                                             "would press", *key)
        if p.page in ("look", "signin") or lines and not mods or p.exe == "excel.exe":
            return
        r = kinds.of("Continue", "ButtonControl", [], p.page, p.exe, p.host, "",
                     lambda: self._texts(p.hwnd), self.desk.is_dialog(p.hwnd), p.care) if \
            kind or p.page == "blocked" or self.desk.is_dialog(p.hwnd) else None
        if r is not None:
            more, facts = self._detail(r, "", el or El("front", None, p.hwnd, "", ""), p)
            return self._need(job, r.what, f"Press Enter in {where}{more}", *key, *facts,
                              money=r.money, for_good=r.for_good,
                              about=self._aim(job, p, "Enter", press=True))
        if mods or kind and not he_said:
            self._need(job, "submit", f"Press {'+'.join([*mods, 'Enter'])} in {where}: it may send "
                                      "the form", *key,
                       about=self._aim(job, p, "Submit form") or
                       self._aim(job, p, "Enter", press=True))

    @staticmethod
    def _command(job: Job, text: str, p: Place) -> dict | None:
        """A command line that he said himself, word for word; one that deletes never counts."""
        if not text or _WIPES.search(text) or not in_words(text, str(job.said)):
            return None
        return {"targets": (text,)}

    # ---- moving around -------------------------------------------------------------------------

    def _t_scroll(self, job: Job, args: dict) -> Done:
        d = self.desk
        if args.get("id"):
            el = self._el(job, args["id"])
            now = self._live(el)
            self._place(el.hwnd)
            if d.showing(el.ref):
                return Done(True, f"\"{_word(now.said())}\" is on screen.", changed=_ids(el))
            self._act(job, el.hwnd, lambda: d.show(el.ref), el, now)
            ok = d.showing(el.ref)
            return _light(Done(ok, f"Scrolled to \"{_word(now.said())}\"." if ok else
                        f"\"{_word(now.said())}\" didn't come into view.", changed=_ids(el),
                        untrusted=True))
        hwnd = int(d.foreground() or 0)
        if not hwnd or d.is_shell(hwnd):
            raise agent.Refused("There is no window in front to scroll.")
        his = _whole_way(job.said)
        to = str(args.get("to") or args.get("until") and his or "down")
        if to not in ("down", "up", "top", "end"):
            raise ValueError(to)
        pages = max(0.2, min(float(args.get("pages") or 1), 20.0))
        # He said "right to the end": all of it at once (25 Dec 2026: page by page it stopped half way down a long page).
        if his == {"down": "end", "up": "top"}.get(to) and (args.get("until") or pages >= MANY_PAGES):
            to = his
        if args.get("until"):
            return self._scroll_until(job, hwnd, str(args["until"]), to)
        self._as_planned(job)
        if to in ("top", "end"):
            return self._scroll_whole(job, hwnd, to)
        s = self._act(job, hwnd, lambda: self._wheel(job, hwnd, to, pages), start_s=0.5)
        if not s.changed:
            return Done(False, "It didn't scroll: " + (
                "that is the end." if to in ("down", "end") else "that is the top."))
        back = {"down": "up", "up": "down"}.get(to)
        return Done(True, f"Scrolled {to}.", undo=lambda: self._scroll_back(hwnd, back, pages))

    def _scroll_whole(self, job: Job, hwnd: int, to: str) -> Done:
        """To the real top or end: a chat or list that loads more there is scrolled on until nothing new comes, for a
        while. "Terminate" and another order of his come in between."""
        place, t0, n = "start" if to == "top" else "end", self.clock(), 0
        while True:
            s = self._act(job, hwnd, lambda: self._wheel(job, hwnd, to, 1), start_s=LOADS_S if n else 0.5)
            if not s.changed:
                break
            n += 1
            self._check_stop(job)
            other = getattr(job.said, "gives_way", None)
            why = "another order of his comes first" if other is not None and other() else \
                "it goes on for long" if n >= LOADS or self.clock() - t0 > LOADING_S else ""
            if why:
                return _light(Done(True, f"Scrolled {'up' if to == 'top' else 'down'} {n} times and more kept coming. The {place} is NOT "
                                         f"reached yet, {why}: read what is there, and scroll to the {to} again for the rest."))
        if not n:
            return Done(False, f"It didn't scroll: that is the {to}.")
        return _light(Done(True, f"Scrolled to the {to}. Nothing more loads: this is the {place} of it."))

    def _wheel(self, job: Job, hwnd: int, to: str, pages: float) -> None:
        self._front(hwnd)
        self.desk.wheel(hwnd, to, pages, job.stopped)

    def _scroll_until(self, job: Job, hwnd: int, text: str, way: str) -> Done:
        """To a text: straight there when the page has it already, else page by page (long
        pages load more as they go). way "end" or "top": all the way when the page doesn't have it."""
        d = self.desk
        self._place(hwnd)
        for n in range(PAGE_TRIES + 1):
            self._check_stop(job)
            there = d.text_at(hwnd, text)
            if there == "showing":
                return Done(True, f"\"{text}\" is on screen.")
            if there and not n:
                self._act(job, hwnd, lambda: d.show_text(hwnd, text), start_s=0.5)
                if d.text_at(hwnd, text) == "showing":
                    return Done(True, f"Scrolled to \"{text}\".")
            if way in ("top", "end"):
                r = self._scroll_whole(job, hwnd, way)
                if not d.text_at(hwnd, text):
                    return replace(r, text=f"{r.text} \"{text}\" isn't on it.")
                self._act(job, hwnd, lambda: d.show_text(hwnd, text), start_s=0.5)
                return Done(True, f"Scrolled to \"{text}\".")
            s = self._act(job, hwnd, lambda: self._wheel(job, hwnd, way, 1), start_s=0.8)
            if not s.changed:
                break
        return Done(False, f"I scrolled to the {'top' if way == 'up' else 'end'} and "
                           f"\"{text}\" didn't show." if n < PAGE_TRIES else
                    f"I scrolled {PAGE_TRIES} pages and \"{text}\" didn't show.")

    def _t_next_page(self, job: Job, args: dict) -> Done:
        front = int(self.desk.foreground() or 0)
        p = self._place(front)
        for ref, name, role in self.desk.controls(front, "HyperlinkControl", "ButtonControl"):
            if _NEXT.match(name):
                job.els["next"] = El("next", ref, front, name, role)
                return self._t_click(job, {"id": "next"})
        if p.exe in agent.BROWSERS and not p.title.lower().split(" - ")[0].endswith(".pdf"):
            return Done(False, "I see no next-page button here. Scroll, or list the elements.")
        return self._t_press_keys(job, {"keys": "pagedown"})

    def _t_go_to_time(self, job: Job, args: dict) -> Done:
        """A time in the video: its own time slider, else YouTube's keys (start, then 10 s and
        5 s steps)."""
        at = seconds(args.get("time"))
        if at is None:
            raise agent.Refused("I need a time like 2:00.")
        shown = f"{at // 60}:{at % 60:02d}"
        d, front = self.desk, int(self.desk.foreground() or 0)
        p = self._place(front)
        el = now = None
        for ref, name, role in d.controls(front, "SliderControl"):
            live = d.live(ref) if _SEEK.search(name) else None
            if live is not None and live.number is not None and live.high > 0:
                el, now = El("video", ref, front, live.name, live.role), live
                break
        if now is not None and at > now.high > 60:
            return Done(False, f"The video is only {int(now.high) // 60}:"
                               f"{int(now.high) % 60:02d} long.")
        old = now.number if now else None
        if now is not None and "range" in now.can and now.high > 60:
            s = self._act(job, el.hwnd, lambda: d.set_number(el.ref, at), el, now, start_s=0.6)
            live = getattr(s, "live", None)
            if live is not None and live.number is not None and abs(live.number - at) <= 5:
                return Done(True, f"The video is at {shown}.", changed=_ids(el),
                            undo=lambda: self._guard(lambda: self._t_go_to_time(
                                self._undo_job(), {"time": int(old)})))
        if not (p.host == "youtube.com" or p.host.endswith(".youtube.com")):
            return Done(False, "This player's time can't be set from here.")
        ref = d.focused_ref()
        f = d.live(ref) if ref is not None else None
        if f is not None and f.role in EDIT:
            raise agent.Refused("The cursor is in a text box, so the player's keys would type "
                                "into it.")

        def keys():
            self._front(front)
            for k in ["0"] + ["l"] * (at // 10) + ["right"] * (at % 10 // 5):
                self._check_stop(job)
                self._front(front)
                d.press([], k)
        s = self._act(job, front, keys)
        live = d.live(el.ref) if el is not None else None
        if live is not None and live.number is not None:
            if abs(live.number - at) > 12:
                return Done(False, f"The video didn't go to {shown}.")
        elif not s.changed:
            return Done(False, f"The video didn't go to {shown}.")
        return Done(True, f"The video is at about {shown}.")

    def _t_slide(self, job: Job, args: dict) -> Done:
        d = self.desk
        if args.get("edge"):
            return self._edge(job, str(args["edge"]), int(args.get("by") or 0))
        el = self._el(job, args.get("id"))
        now, p = self._live(el), self._place(el.hwnd)
        name = _word(now.said())
        if now.number is None or now.high <= now.low:
            raise agent.Refused(f"\"{name}\" is not a slider.")
        if args.get("percent") is not None:
            to = now.low + (now.high - now.low) * float(args["percent"]) / 100
        else:
            to = float(args["to"])
        to = max(now.low, min(to, now.high))
        self._judge(job, el, now, p, f"Set \"{name}\" to {to:g}")
        old, near = now.number, max((now.high - now.low) * 0.03, 1e-6)
        if abs(old - to) < 1e-6:
            return Done(True, f"\"{name}\" was already at {to:g}.", changed=_ids(el))
        s = None
        if "range" in now.can:
            s = self._act(job, el.hwnd, lambda: d.set_number(el.ref, to), el, now)
        live = getattr(s, "live", None)
        if live is None or live.number is None or abs(live.number - to) > near:
            s = self._act(job, el.hwnd, lambda: self._drag(job, el, to), el, self._live(el))
            live = getattr(s, "live", None)
        if live is None or live.number is None or live.number == old:
            return Done(False, f"\"{name}\" didn't move.")
        return Done(abs(live.number - to) <= near * 2, f"\"{name}\" is at {live.number:g} (was "
                    f"{old:g}).", changed=_ids(el), untrusted=True,
                    undo=lambda: self._back_slider(el, live.number, old))

    def _drag(self, job: Job, el: El, to: float) -> None:
        """The slider's own handle, inside the slider only."""
        d = self.desk
        self._bring(job, el.hwnd)
        now = self._live(el)
        l, t, r, b = now.rect
        tall = b - t > r - l

        def at(v):
            k = (v - now.low) / (now.high - now.low)
            return ((l + r) // 2, round(b - 1 - k * (b - t - 2))) if tall else \
                (round(l + 1 + k * (r - l - 2)), (t + b) // 2)
        a, z = at(now.number), at(to)
        if not d.owns(el.ref, *a) or not d.owns(el.ref, *z):
            raise agent.Refused("Something covers the slider, so I didn't move it.")
        self._still_free(job, el.hwnd)
        old = d.cursor()
        if d.drag(a, z, job.stopped) is False:
            raise Stopped("Stopped while the slider moved: it is somewhere on the way.")
        if d.cursor() == z:
            d.set_cursor(*old)

    def _edge(self, job: Job, edge: str, by: int) -> Done:
        d, i = self.desk, {"left": 0, "top": 1, "right": 2, "bottom": 3}[edge]
        hwnd = int(d.foreground() or 0)
        if not hwnd or d.is_shell(hwnd) or not by:
            raise agent.Refused("There is nothing to move.")
        old = tuple(d.rect(hwnd))
        new = list(old)
        new[i] += by if i > 1 else -by
        if new[2] - new[0] < 200 or new[3] - new[1] < 150:
            raise agent.Refused("The window can't be that small.")
        self._act(job, hwnd, lambda: d.move_window(hwnd, tuple(new)), start_s=0.4)
        got = tuple(d.rect(hwnd))
        if got == old:
            return Done(False, "The window's edge didn't move.")

        def back():
            if tuple(d.rect(hwnd)) != got:
                return Done(False, "The window was moved since, so I left it.")
            d.move_window(hwnd, old)
            return Done(True, "The window is as it was.")
        return Done(True, f"Moved the window's {edge} edge.", undo=back)

    # ---- Excel and files -------------------------------------------------------------------------

    def _t_cells(self, job: Job, args: dict) -> Done:
        """One cell, and down from it. Through Excel itself, so nothing is typed or clicked."""
        m = _CELL.fullmatch(str(args.get("cell") or "").strip())
        value = str(args.get("value") if args.get("value") is not None else "")
        if not m:
            raise agent.Refused("I need one cell, like C4.")
        value = value if value.strip() else ""       # "" empties them
        if value.lstrip().startswith("="):
            value = value.strip()                    # a space in front hides no formula
        if value and not value.startswith("=") and value.lstrip()[:1] in "+-@" and \
                not re.fullmatch(r"\s*[+-]?[\d.,]+%?\s*", value):
            value = "'" + value                      # text, never a formula by accident
        col, row = m[1].upper(), int(m[2])
        if excel.as_text(value):
            value = "'" + value                      # its zeros in front and its last digits stay
        plain = value[1:] if value.startswith("'") else value
        cell, x = f"{col}{row}", self.desk.cells()
        if x is None:
            raise agent.Refused("No Excel workbook is open that I can write to.")
        where, places, called = x.where(), x.places(), _names_cell(job.said, col, row)
        if called:                                   # "B4 of the budget": that one, not the one in front
            for his in _his(job.said):
                if other := excel.named(places, where, his, plain):
                    if len(other) > 1:
                        which = " or ".join(dict.fromkeys(b if b != where[0] else n for b, n in other))
                        return Done(False, "Nothing is written yet.", ask=f"Which one: {which}?", need="choice")
                    x = x.on(other[0]) or x
                    where = x.where()
                    break
        of = where[0] + (f", {where[1]}" if sum(b == where[0] for b, _ in places) > 1 else "")
        last = row
        if args.get("down_to"):
            last = int(args["down_to"])
        elif args.get("down"):
            last = x.last_row(cell)
            if last <= row:
                return Done(False, f"I can't tell how far down {cell} should go: say which row.")
        if not row <= last <= 1_048_576 or last - row > MAX_FILL:
            raise agent.Refused("I can't copy it that far down.")
        area = cell if last == row else f"{cell}:{col}{last}"
        old = x.read(area)
        named = called or last == row and self._next_cell(job, x, where, col, row, old)
        full = [o for o in old if o not in ("", None)]
        if [str(o) for o in old] == [plain] * len(old):
            return Done(True, f"{area} of {of} already holds {plain}." if value else
                        f"{area} of {of} is empty already.")
        why = ""
        if last == row and full and value:           # one value of his: at once when he ordered this very change
            named = named or self._that_cell(job, x, where, places, col, row, plain)
            why = x.held(cell)
            if named and not why and self._says_value(job.said, col, row, plain) and _changes(job.said):
                full = []
        was_shown = x.shown(cell) if last == row and old[0] not in ("", None) else ""
        self._may_put(job, value, area, where, named, full, why)
        self._his_turn(job)
        if not x.ready():
            return Done(False, "Excel is busy (a cell is being edited), so I wrote nothing.")
        self._check_stop(job)
        was = x.snap(area)
        job.sent = True
        acted()
        x.write(cell, [value])
        if last > row:
            x.fill_down(area)
        now = x.read(area)
        if now == old or value and now[0] in ("", None):
            return Done(False, f"Excel didn't take it: {cell} of {of} still holds "
                               f"\"{_word(old[0] or 'nothing')}\".", untrusted=True)

        def back():
            y = self.desk.cells()
            y = y.on(where) if y is not None else None
            if y is None:
                return Done(False, f"{where[0]} isn't open any more, so I couldn't put {area} back.")
            if y.read(area) != now:
                return Done(False, f"{area} was changed since, so I left it.")
            if not y.ready():
                return Done(False, "Excel is busy (a cell is being edited), so nothing is put back yet.")
            same = y.restore(area, was)
            self.filled = [f for f in self.filled if f[:3] != (where, _col(col), row)]
            return Done(True, f"{area} of {of} is as it was.") if same else Done(
                False, f"I put {area} of {of} back, but Excel doesn't show quite the same as before: it now holds "
                       f"\"{_word(y.read(cell)[0])}\", it held \"{_word(old[0])}\". Look at it.", unsure=True)
        self.filled = [*self.filled[-19:], (where, _col(col), row, self.clock())]
        if value and last == row and old[0] not in ("", None):
            shown = _word(was_shown if was_shown.strip("# ") else old[0])
            shows = "" if excel.same(value, now[0]) else f" Excel shows it as \"{_word(x.shown(cell))}\"."
            return Done(True, f"{cell}: {shown} to {_word(plain)}, in {of}.{shows}", undo=back)
        had = f" (it held \"{_word(old[0])}\")" if old[0] not in ("", None) else ""
        if not value:
            return Done(True, f"Emptied {area} of {of}{had}.", undo=back)
        shows = "" if excel.same(value, now[0]) else f" Excel shows it as \"{_word(x.shown(cell))}\"."
        return Done(True, f"Put {plain} into {cell} of {of}{had}" + (
            f" and copied it down to {col}{last}." if last > row else ".") + shows, undo=back)

    @staticmethod
    def _says_value(said, col: str, row: int, plain: str) -> bool:
        """Is this value in his words now? The 4 of "B4" is no value."""
        return any(cell_in_words(plain, _Now(re.sub(rf"\b{col}\W?{row}\b", " ", s, flags=re.I))) for s in _his(said))

    def _that_cell(self, job: Job, x, where: tuple, places: list, col: str, row: int, plain: str) -> bool:
        """He named no cell, and it is clearly this one: "make it 600" right after it was filled, or "change the rent
        to 600" when one row is called Rent and holds this one value."""
        his, n = _his(job.said), _col(col)
        if any(re.search(r"\b[a-z]{1,3}\d{1,7}\b", s, re.I) or excel.named(places, where, s, plain) for s in his):
            return False                             # another cell, sheet or workbook
        last = self.filled[-1] if self.filled else None
        if last and last[:3] == (where, n, row) and self.clock() - last[3] < GOES_ON_S and any(
                _IT.search(s) and set(re.findall(r"[^\W\d_]+", s.lower().replace(plain.lower(), " "))) <= _IT_ONLY for s in his):
            return True
        left = [(k, str(v)) for k in range(n - 1, max(0, n - 9), -1)
                if (v := x.read(f"{_col_name(k)}{row}")[0]) and not str(v).startswith("=") and re.search(r"[^\W\d_]", str(v))]
        if not left:
            return False
        k, name = left[0]
        says = lambda v: re.search(r"[^\W\d_]", v) and any(in_words(v, _Now(s)) for s in his)
        called = [v for v in map(str, x.read(f"{_col_name(k)}1:{_col_name(k)}{row + 300}")) if says(v)]
        values = [c for c in range(max(1, n - 8), n + 13) if c != k and x.read(f"{_col_name(c)}{row}")[0] not in ("", None)]
        return called == [name] and values == [n]

    def _may_put(self, job: Job, value: str, area: str, where: tuple, named: bool,
                 full: list, why: str = "") -> None:
        """May this go into these cells without a question? full: what it would replace; why: what speaks against
        writing over it."""
        said, ordered = job.said, orders(job.said) or _EMPTIES.search(" ".join(_his(job.said)))
        out = value.startswith("=") and (_REACHES_OUT.search(value) or _FAR.search(value) or
                                         kinds.unknown_function(value))
        if not full and not out and not getattr(said, "unsure", False) and (
                ordered or cell_in_words(value, said, self._facts()) and
                (named or asks_writing(said)) or
                # A sum he asked for in other words ("B column ka total B12 mein"): undone in one step.
                named and value.startswith("=") and not all(kinds.only_asks(s) for s in _his(said))):
            return
        value = value[1:] if value.startswith("'") else value
        what = f"Put \"{value}\" into {area}" if value else f"Empty {area}"
        more = "" if not full else f", in place of \"{_word(full[0])}\"" + (f" ({why})" if why else "") if value and ":" not in area \
            else f", in place of {len(full)} value{'s' if len(full) > 1 else ''} (first: \"{_word(full[0])}\")"
        mine = named and ordered and not out and (not value or in_words(value, said))
        self._need(job, "delete" if not value else "type", f"{what} of {where[0]}{more}" + (
            ": this formula reaches outside the workbook" if out else ""), *where, value, *full,
                   about={**({"targets": (area,)} if mine else {}), **({"easy": "do"} if value and not out else {})})

    def _next_cell(self, job: Job, x, where: tuple, col: str, row: int, old: list) -> bool:
        """He named no cell, and it is clear all the same: an empty one that goes on from what
        was just filled ("taxi bhi, 2100"), or the one in the row whose name he said."""
        done = [f[1:3] for f in self.filled
                if f[0] == where and self.clock() - f[3] < GOES_ON_S]
        if not done or old[0] not in ("", None):
            return False
        n, lr = _col(col), done[-1][1]
        if row in (lr, lr + 1) and min(abs(n - c) for c, _ in done) <= 1:
            return True
        return n in {c for c, _ in done} and any(
            isinstance(v := x.read(f"{_col_name(k)}{row}")[0], str) and v.strip() and
            not v.startswith("=") and re.search(r"[^\W\d_]", v) and in_words(v, _Now(job.said))
            for k in range(max(1, n - 4), n))

    def _t_rename_file(self, job: Job, args: dict) -> Done:
        d, new = self.desk, " ".join(str(args.get("name") or "").split())
        front = int(d.foreground() or 0)
        chosen = d.selected_files(front)
        path = str(args.get("path") or "")
        find = getattr(self.world, "file_path", None)
        if re.fullmatch(r"f\d+", path) and callable(find):
            path = str(find(path) or "")
        if not path and not chosen and self.got:
            path = self.got[-1]                      # "rename it": what just arrived
        if not path:
            if len(chosen) != 1:
                return Done(False, "Nothing is selected in the folder in front, so I don't know "
                            "which file." if not chosen else
                            f"{len(chosen)} files are selected: one at a time.")
            path = chosen[0]
        if not os.path.isabs(path) or not os.path.exists(path):
            raise agent.Refused("That file isn't there.")
        path = os.path.normpath(path)
        folder, old = os.path.split(path)
        m = None if os.path.isdir(path) else re.fullmatch(r"(.+)(\.(?=\w*[A-Za-z])\w{1,10})", old)
        stem, end = m.groups() if m else (old, "")
        if not old:
            raise agent.Refused("A drive has no name to change here.")
        if end and new.lower().endswith(end.lower()):
            new = new[:-len(end)]
        if not new or re.search(r'[<>:"/\\|?*\x00-\x1f]|[. ]$', new) or \
                re.fullmatch(r"(?:con|prn|aux|nul|com\d|lpt\d)", new, re.I):
            raise agent.Refused("A file can't have that name.")
        runs = bool(end and agent.EXEC_RE.search(new))    # "x.exe": another ending, a program
        full = new if runs else new + end
        target = os.path.join(folder, full)
        if full == old:
            return Done(True, f"It is already called \"{old}\".")
        if os.path.exists(target) and full.lower() != old.lower():
            return Done(False, f"There is already a \"{full}\" in that folder.")
        same = lambda c: os.path.normcase(os.path.normpath(c))
        mine = same(path) in [same(c) for c in [*chosen, *self.got]]
        self._may_rename(job, old, stem, new, full, path, mine, runs)
        self._his_turn(job)
        self._check_stop(job)
        acted()
        try:
            os.rename(path, target)
        except OSError as e:
            log.info("hands: rename failed (%s)", type(e).__name__)
            return Done(False, f"\"{old}\" is open in a program or locked, so it kept its name.")

        def back():
            if not os.path.exists(target) or os.path.exists(path) and full.lower() != old.lower():
                return Done(False, f"\"{full}\" isn't there any more, or \"{old}\" exists again.")
            os.rename(target, path)
            self._moved(target, path)
            return Done(True, f"It is called \"{old}\" again.")
        self._moved(path, target)
        fid = self._file_id(target, path)
        return Done(True, f"Renamed \"{old}\" to \"{full}\"" + (f" ({fid})." if fid else "."),
                    changed=[fid] if fid else [], undo=back, untrusted=True)

    def _may_rename(self, job: Job, old: str, stem: str, new: str, full: str, path: str,
                    mine: bool, runs: bool = False) -> None:
        why = ": Windows or a program needs that name" if _SYSTEM_DIR.match(path) else \
            ": then it opens as a program" if runs else ""
        ordered = any(_RENAMES.search(_CAN_YOU.sub("", _LEAD.sub("", c)))
                      for x in _his(job.said) for c in [x, *_SPLIT.split(x)])
        # The new name is his own and it is undone in one step: which file it was is said afterwards.
        if why or getattr(job.said, "unsure", False) or not ordered or \
                not (mine or in_words(stem, job.said) or in_words(new, job.said)):
            self._need(job, "rename", f"Rename \"{old}\" to \"{full}\"{why}", path,
                       about={"targets": ((os.path.splitext(old)[0], old),)} if ordered and
                       not _SYSTEM_DIR.match(path) and (
                           mine or in_words(stem, str(job.said))) else None)

    def _moved(self, old: str, new: str) -> None:
        self.got = [new if os.path.normcase(g) == os.path.normcase(old) else g for g in self.got]

    # ---- undo: only what is still exactly as it was left ----------------------------------

    def _undo_job(self) -> Job:
        return Job("", self._stop, raise_it=True)

    def _undo_wrote(self, w: Wrote):
        return lambda: self._put_back(w, None)

    def _put_back(self, w: Wrote, old: str | None) -> Done:
        """old: the text it was before a rewrite; None: before the typing."""
        def work():
            job, now = self._undo_job(), self._live(w.el)
            self._place(w.el.hwnd)
            since = w.after is not None and now.value is not None and \
                not _same_text(now.value, w.after)
            if since and (old is not None or w.cleared):
                raise agent.Refused("The box was changed since, so I left it.")
            whole = not since and old is None and w.before is not None and now.role in EDIT and \
                "value" in now.can and now.readonly is False and \
                not (now.lines and self.desk.chromium(w.el.hwnd))
            if whole:
                s = self._act(job, w.el.hwnd,
                              lambda: self.desk.set_value(w.el.ref, w.before), w.el, now)
            else:
                s = self._swap(job, w, now, old or "")
                if old is None and w.before and w.cleared:     # what it had replaced
                    self._keys_in(job, w.el, w.before, False)
            self.lifted = w if old is None else None
            self.wrote = None if old is None else \
                Wrote(w.el, w.host, old, w.before, getattr(s.live, "value", None), w.cleared,
                      w.sep, w.tail)
            if not s.changed:
                raise agent.Refused("The box didn't take it back.")
            return Done(True, (f"\"{_word(now.said(), 40)}\" says \"{_word(w.before)}\" again." if w.cleared and w.before
                               else "The text is gone again.") if old is None else
                        f"It says \"{old}\" again.", changed=_ids(w.el),
                        undo=(lambda: self._again(w)) if old is None and not since else None)
        return self._guard(work)

    def _again(self, w: Wrote) -> Done:
        """What an undo took out stands there again, as it was."""
        def work():
            job, now = self._undo_job(), self._live(w.el)
            self._place(w.el.hwnd)
            if w.before is not None and now.value is not None and not _same_text(now.value, w.before):
                raise agent.Refused("The box was changed since, so I left it.")
            if w.after is not None and now.role in EDIT and "value" in now.can and \
                    now.readonly is False and not (now.lines and self.desk.chromium(w.el.hwnd)):
                s = self._act(job, w.el.hwnd, lambda: self.desk.set_value(w.el.ref, w.after), w.el, now)
            else:
                s = self._act(job, w.el.hwnd, lambda: self._keys_in(
                    job, w.el, w.sep + w.text + w.tail, w.cleared), w.el, now)
            if not s.changed:
                raise agent.Refused("The box didn't take it back.")
            self.wrote, self.lifted = w, None
            return Done(True, f"It says \"{w.text}\" again.", changed=_ids(w.el), undo=self._undo_wrote(w))
        return self._guard(work)

    def _guard(self, work) -> Done:
        try:
            return work()
        except (agent.Refused, Stopped) as e:
            return Done(False, str(e))
        except Exception:
            log.exception("hands: undo failed")
            return _maybe(Done(False, "I can't tell whether it was put back: look first."))

    def _back_tick(self, el: El, state: bool) -> Done:
        def work():
            now = self._live(el)
            self._place(el.hwnd)
            if now.ticked != state:
                raise agent.Refused("It was changed since, so I left it.")
            s = self._act(self._undo_job(), el.hwnd, lambda: self.desk.do(el.ref, "tick"), el, now)
            return Done(s.changed, f"\"{_word(now.said())}\" is {'not ' if state else ''}ticked "
                        "again.", changed=_ids(el))
        return self._guard(work)

    def _back_choose(self, el: El, other) -> Done:
        def work():
            now = self._live(el)
            self._place(el.hwnd)
            was = self.desk.live(other)
            if not now.chosen or was is None:
                raise agent.Refused("It was changed since, so I left it.")
            s = self._act(self._undo_job(), el.hwnd, lambda: self.desk.do(other, "choose"), el, now)
            return Done(s.changed, f"\"{_word(was.said())}\" is chosen again.")
        return self._guard(work)

    def _back_option(self, el: El, state: str, old: str) -> Done:
        def work():
            now = self._live(el)
            if agent.norm_text(now.value or "") != agent.norm_text(state):
                raise agent.Refused("It was changed since, so I left it.")
            return self._choose(Job("", self._stop, trust=True), el, now, self._place(el.hwnd), old)
        return self._guard(work)

    def _back_slider(self, el: El, state: float, old: float) -> Done:
        def work():
            now = self._live(el)
            self._place(el.hwnd)
            if now.number != state:
                raise agent.Refused("It was moved since, so I left it.")
            do = (lambda: self.desk.set_number(el.ref, old)) if "range" in now.can else \
                (lambda: self._drag(self._undo_job(), el, old))
            s = self._act(self._undo_job(), el.hwnd, do, el, now)
            return Done(s.changed, f"\"{_word(now.said())}\" is at {old:g} again.",
                        changed=_ids(el))
        return self._guard(work)

    def _back_page(self, hwnd: int, title: str) -> Done:
        def work():
            self._front(hwnd)
            if self.desk.title(hwnd) != title:
                raise agent.Refused("Another page is open since, so I left it.")
            s = self._act(self._undo_job(), hwnd, lambda: self.desk.press(["alt"], "left"))
            return Done(s.changed, "Went back to the page before." if s.changed else
                        "The page didn't go back.")
        return self._guard(work)

    def _again_keys(self, hwnd: int, mods: list, key: str, times: int) -> Done:
        def work():
            job = self._undo_job()

            def go():
                for _ in range(times):
                    self._check_stop(job)
                    self._front(hwnd)
                    self.desk.press(mods, key)
            s = self._act(job, hwnd, go)
            return Done(s.changed, "It is as big as before.")
        return self._guard(work)

    def _scroll_back(self, hwnd: int, way: str, pages: float) -> Done:
        def work():
            self._front(hwnd)
            job = self._undo_job()
            s = self._act(job, hwnd, lambda: self._wheel(job, hwnd, way, pages))
            return Done(s.changed, f"Scrolled {way} again.")
        return self._guard(work)


class _Now(str):
    """Only the words of this moment, without what he said before."""


_TOOLS = frozenset(n[3:] for n in dir(Hands) if n.startswith("_t_"))


def _flat(s) -> str:
    return str(s or "").replace("\r\n", "\n").replace("\r", "\n")


def _fold(s) -> str:
    """As it was typed, where a box stores it with its own quotes, spaces or line ends."""
    return _flat(s).translate({0x2018: "'", 0x2019: "'", 0x201c: '"', 0x201d: '"', 0xa0: " "})


def _same_text(a, b) -> bool:
    return a is not None and _fold(a).rstrip() == _fold(b).rstrip()


def _missing(before: str, after: str, text: str) -> str:
    """The end of `text` that isn't in the box, when all that is new there is its beginning."""
    b, a, t = _fold(before), _fold(after), _fold(text)
    n = len(a) - len(b)
    if not 0 < n < len(t):
        return ""
    for i in range(len(b) + 1):
        if a[:i] != b[:i]:
            break
        if a[i + n:] == b[i:] and t.startswith(a[i:i + n]):
            return _flat(text)[n:]
    return ""


def _place_of(before: str, after: str, piece: str) -> int:
    """Where `piece` was put into `before` to make `after`; -1 when it wasn't."""
    n = len(piece)
    for i in range(len(before), -1, -1):
        if after[i:i + n] == piece and after[:i] == before[:i] and \
                after[i + n:].rstrip() == before[i:].rstrip():
            return i
    return -1


def _arrived(before, after, text: str) -> bool:
    """The box holds the text now, once more than before."""
    if after is None or not _holds(after, text):
        return False
    t = _squash(text)
    return not before or not t or _squash(after).count(t) > _squash(before).count(t)


def _no_marks(text) -> str:
    """Without "1." and "2)": a chat box makes a list of a line that begins so, and its text is without the number then."""
    return re.sub(r"(?<![\w.,])\d{1,2}[.)](?=\s)", "", str(text or ""))


def _holds(value: str, text: str) -> bool:
    return _squash(text) in _squash(value) if _squash(text) else text.strip() in value


# ---- elements from part C ------------------------------------------------------------------------

def _control(see, eid: str):
    """(control, window, tooltip) for an id, found again NOW by part C, which gives an id to one
    control only and refuses private pages. Refused, with its reason, when it isn't there."""
    get = getattr(see, "element", None)
    el = get(eid) if callable(get) and eid else None
    if el is None:
        raise agent.Refused(f"There is no {eid or 'such element'}: list the elements again.")
    again = getattr(see, "refind", None)
    if not callable(again):
        return el.ref, int(getattr(el, "hwnd", 0) or 0), ""
    got = again(eid)
    if not got.ok:
        raise agent.Refused(got.why)
    raw = got.raw
    return (raw.control() if hasattr(raw, "control") else raw), int(el.hwnd or 0), \
        str(getattr(got, "help", "") or "")


# ---- the Windows side ----------------------------------------------------------------------

_IDS = {50000 + i: n + "Control" for i, n in enumerate(
    "Button Calendar CheckBox ComboBox Edit Hyperlink Image ListItem List Menu MenuBar MenuItem "
    "ProgressBar RadioButton ScrollBar Slider Spinner StatusBar Tab TabItem Text ToolBar ToolTip "
    "Tree TreeItem Custom Group Thumb DataGrid DataItem Document SplitButton Window Pane Header "
    "HeaderItem Table TitleBar Separator SemanticZoom AppBar".split())}
_P = {"role": 30003, "ltype": 30004, "name": 30005, "enabled": 30010, "aid": 30011, "cls": 30012,
      "help": 30013, "about": 30159, "password": 30019, "offscreen": 30022,
      "rect": 30001, "value": 30045, "readonly": 30046, "number": 30047, "low": 30049,
      "high": 30050, "fixed": 30048,
      "opened": 30070, "win": 30020, "chosen": 30079, "ticked": 30086, "aria": 30102,
      "default": 30100}
_CAN = {"press": 30031, "value": 30043, "range": 30033, "tick": 30041, "choose": 30036,
        "open": 30028}
_PATTERN = {"press": 10000, "value": 10002, "range": 10003, "open": 10005, "choose": 10010,
            "text": 10014, "tick": 10015, "into_view": 10017, "default": 10018, "scroll": 10004}
_INTERFACE = {"press": "Invoke", "value": "Value", "range": "RangeValue",
              "open": "ExpandCollapse", "choose": "SelectionItem", "text": "Text",
              "tick": "Toggle", "into_view": "ScrollItem", "scroll": "Scroll",
              "default": "LegacyIAccessible"}


_MORE_VK = {"insert": 0x2D, "delete": 0x2E, "win": 0x5B, "menu": 0x5D, "printscreen": 0x2C,
            **{f"f{i}": 0x6F + i for i in range(1, 13)}}


class _Client(threading.local):
    """UI Automation's client and the one-call read of a control, one set per thread (as
    jarvis/control_see.py has it)."""
    made = False

    def make(self) -> "_Client":
        if not self.made:
            import comtypes
            import comtypes.client
            try:
                comtypes.CoInitializeEx(0)
            except OSError:
                pass                                 # this thread was set up before
            self.core = comtypes.client.GetModule("UIAutomationCore.dll")
            self.ua = comtypes.client.CreateObject("{ff48dba4-60ef-4201-aa87-54103eef594e}",
                                                   interface=self.core.IUIAutomation)
            self.all = self.ua.CreateCacheRequest()
            for pid in {*_P.values(), *_CAN.values()}:
                self.all.AddProperty(pid)
            self.made = True
        return self


class Desk(agent.Desktop):
    """agent.Desktop (window in front, title, address, clicks, keys) plus the controls' own
    actions. Every method is one step; the order and the checks are Hands'."""

    def __init__(self):
        super().__init__()
        self._client = _Client()

    def prepare(self) -> None:
        from . import eyes
        eyes._per_monitor_dpi()
        self._client.make()

    def _ua(self):
        return self._client.make().ua

    @staticmethod
    def _raw(ref):
        return getattr(ref, "Element", ref)          # a uiautomation.Control or the element

    def _pattern(self, ref, what: str):
        p = self._raw(ref).GetCurrentPattern(_PATTERN[what])
        if not p:
            raise RuntimeError(f"no {what} pattern")
        return p.QueryInterface(getattr(self._client.make().core,
                                        f"IUIAutomation{_INTERFACE[what]}Pattern"))

    def live(self, ref) -> Live | None:
        """Everything about the control in one call across to the app."""
        try:
            e = self._raw(ref).BuildUpdatedCache(self._client.make().all)
            get = lambda k: e.GetCachedPropertyValue(_P[k])
            can = {k for k, pid in _CAN.items() if e.GetCachedPropertyValue(pid) is True}
            r = e.CachedBoundingRectangle
            role = _IDS.get(int(get("role") or 0), "")
            aria = str(get("aria") or "").lower()
            if get("default") and not can & {"press", "tick", "choose", "open"}:
                can.add("default")
            return Live(
                str(get("name") or ""), role, (r.left, r.top, r.right, r.bottom),
                bool(get("enabled")), str(get("value") or "") if "value" in can else None,
                bool(get("readonly")) if "value" in can else None, bool(get("password")),
                {0: False, 1: True}.get(get("ticked")) if "tick" in can else None,
                bool(get("chosen")) if "choose" in can else None,
                get("opened") in (1, 2) if "open" in can and get("opened") != 3 else None,
                float(get("number")) if "range" in can else None,
                float(get("low") or 0) if "range" in can else 0.0,
                float(get("high") or 0) if "range" in can else 0.0,
                role == "DocumentControl" or "multiline=true" in aria or
                self._win32_lines(get("win"), str(get("cls") or "")), str(get("aid") or ""),
                str(get("cls") or ""), self._tip(get("help"), get("about")),
                str(get("ltype") or ""),
                frozenset(can - ({"range"} if get("fixed") else set())),
                str(get("default") or ""))
        except Exception:
            log.debug("hands: the control is gone", exc_info=True)
            return None

    @staticmethod
    def _tip(*texts) -> str:
        """The help text and the description (a web page's tooltip is there), each once."""
        return " / ".join(dict.fromkeys(" ".join(t.split()) for t in texts
                                        if isinstance(t, str) and t.strip()))

    @staticmethod
    def _win32_lines(win, cls: str) -> bool:
        """An old-style edit box with several lines (ES_MULTILINE)."""
        if not win or "edit" not in cls.lower():
            return False
        import ctypes
        return bool(ctypes.windll.user32.GetWindowLongW(int(win), -16) & 0x0004)

    def around(self, ref) -> list[tuple[str, str]]:
        """(role, name) of up to 3 parents, as agent.Desktop.labels_at gives them."""
        out = []
        try:
            walk, e = self._ua().ControlViewWalker, self._raw(ref)
            for _ in range(3):
                e = walk.GetParentElement(e)
                role = _IDS.get(e.CurrentControlType, "") if e else ""
                if not role or role in ("WindowControl", "PaneControl", "DocumentControl"):
                    break
                out.append((role, e.CurrentName or ""))
        except Exception:
            log.debug("hands: couldn't read what is around it", exc_info=True)
        return out

    def near(self, ref) -> list[str]:
        """The texts of the smallest part of the page around this control that says something: for
        a button of a notice, what the notice says."""
        walk, e = self._ua().ControlViewWalker, self._raw(ref)
        own = agent.norm_text(e.CurrentName or "")
        for _ in range(8):
            e = walk.GetParentElement(e)
            role = _IDS.get(e.CurrentControlType, "") if e else ""
            if not role or role in ("WindowControl", "DocumentControl"):
                break
            out = [e.CurrentName or "", *(n for _, n in self._names_in(e, 50020, 50005))]
            out = [t for t in out if t.strip() and agent.norm_text(t) != own]
            if sum(map(len, out)) >= 25:
                return out[:200]
        return []

    def row(self, ref) -> str:
        """The text of the list row this control sits in, "" when it is in none."""
        try:
            walk, e = self._ua().ControlViewWalker, self._raw(ref)
            for _ in range(4):
                e = walk.GetParentElement(e)
                role = _IDS.get(e.CurrentControlType, "") if e else ""
                if not role or role in ("WindowControl", "PaneControl", "DocumentControl"):
                    break
                if role in ("ListItemControl", "DataItemControl", "TreeItemControl"):
                    if e.CurrentName:
                        return e.CurrentName
                    kid, out = walk.GetFirstChildElement(e), []
                    while kid and len(out) < 8:
                        out.append(kid.CurrentName or "")
                        kid = walk.GetNextSiblingElement(kid)
                    return " | ".join(o for o in out if o)
        except Exception:
            log.debug("hands: couldn't read its row", exc_info=True)
        return ""

    def texts(self, hwnd: int) -> list[str]:
        """The texts that show in this window, from top to bottom."""
        ua = self._ua()
        req = ua.CreateCacheRequest()
        req.AddProperty(30005)
        cond = ua.CreateAndCondition(ua.CreatePropertyCondition(30003, 50020),
                                     ua.CreatePropertyCondition(30022, False))
        arr = ua.ElementFromHandle(hwnd).FindAllBuildCache(4, cond, req)
        return [arr.GetElement(i).CachedName or "" for i in range(min(arr.Length if arr else 0,
                                                                      600))]

    def boxes(self, hwnd: int) -> list[tuple[str, str]]:
        """(name, what is in it) of the text boxes that show, for a mail's To and Subject."""
        out = []
        for ref, name, _ in self.controls(hwnd, "EditControl", "ComboBoxControl")[:40]:
            now = self.live(ref) if self.showing(ref) else None
            if now is not None and not now.password:
                out.append((name, now.value or ""))
        return out

    def mail(self, hwnd: int, ref=None) -> list[tuple]:
        """(depth, role, name, value, tooltip) of the open mail around this control, from top to
        bottom: the smallest part of the window that has its subject or its "To" too, so
        another open mail isn't read along."""
        ua, best = self._ua(), None
        e = self._raw(ref) if ref is not None else self._raw(self.focused_ref())
        for _ in range(40):
            role = _IDS.get(e.CurrentControlType, "") if e else ""
            whole = role in ("WindowControl", "DocumentControl")
            if not role or whole and best is not None:
                break
            seen = self._names_in(e, 50004, 50003, 50000, 50005, 50031)
            about = sum(r in EDIT and bool(_SUBJECT.match(n)) for r, n in seen)
            if about > 1:                        # two open mails
                break
            to = any(mails.is_to(r, n) for r, n in seen)
            if about or to:
                best = e
            if about and to or whole:
                break
            e = ua.ControlViewWalker.GetParentElement(e)
        req = ua.CreateCacheRequest()
        for k in ("role", "name", "value", "help", "about", "password"):
            req.AddProperty(_P[k])
        req.TreeScope = 7                            # itself and everything in it
        req.TreeFilter = ua.ControlViewCondition
        out: list = []

        def walk(e, depth: int) -> None:
            if len(out) > 3000:
                raise ValueError("too much to read")
            get = lambda k: e.GetCachedPropertyValue(_P[k])
            text = lambda v: v if isinstance(v, str) else ""
            if get("password") is not True:
                out.append((depth, _IDS.get(int(get("role") or 0), ""), text(get("name")),
                            text(get("value")), self._tip(get("help"), get("about"))))
            kids = e.GetCachedChildren()
            for i in range(kids.Length if kids else 0):
                walk(kids.GetElement(i), depth + 1)
        if best is not None:                         # else nobody can tell which mail it is
            walk(best.BuildUpdatedCache(req), 0)
        return out

    def belongs(self, ref, boxes: list) -> list | None:
        """Which of these boxes this button belongs to: those in the smallest part of the window
        around it that holds one. None when that is only the page or the window itself."""
        walk, e = self._ua().ControlViewWalker, self._raw(ref)
        kinds_ = sorted({int(self._raw(b).CurrentControlType) for b in boxes})
        for _ in range(30):
            e = walk.GetParentElement(e)
            role = _IDS.get(e.CurrentControlType, "") if e else ""
            if not role or role in ("WindowControl", "DocumentControl"):
                return None
            inside = self._below(e, *kinds_)
            mine = [b for b in boxes if any(self._same(b, x) for x in inside)]
            if mine:
                return mine
        return None

    def clipboard(self) -> str:
        """The text on the clipboard; "" when it is no text or a program marked it as secret."""
        import ctypes

        from . import wispr
        u = ctypes.windll.user32
        for name in ("ExcludeClipboardContentFromMonitorProcessing", "Clipboard Viewer Ignore"):
            if u.IsClipboardFormatAvailable(u.RegisterClipboardFormatW(name)):
                return ""
        return wispr.clipboard_text()

    def _names_in(self, e, *types) -> list[tuple]:
        """(role, name) of everything of these kinds in this part of the window."""
        ua, cond = self._ua(), None
        for t in types:
            c = ua.CreatePropertyCondition(30003, t)
            cond = c if cond is None else ua.CreateOrCondition(cond, c)
        req = ua.CreateCacheRequest()
        req.AddProperty(30003)
        req.AddProperty(30005)
        arr = e.FindAllBuildCache(4, cond, req)
        got = (arr.GetElement(i) for i in range(arr.Length if arr else 0))
        return [(_IDS.get(x.CachedControlType, ""), x.CachedName or "") for x in got]

    def chosen(self, hwnd: int) -> list[str]:
        """The names of the list rows that are selected, for a "Delete" of all of them."""
        ua = self._ua()
        req = ua.CreateCacheRequest()
        req.AddProperty(30005)
        req.AddProperty(30003)
        rows = [i for i, v in _IDS.items() if v in ("ListItemControl", "DataItemControl")]
        kind = ua.CreateOrCondition(*(ua.CreatePropertyCondition(30003, i) for i in rows))
        arr = ua.ElementFromHandle(hwnd).FindAllBuildCache(4, ua.CreateAndCondition(
            kind, ua.CreatePropertyCondition(30079, True)), req)     # SelectionItemIsSelected
        return [arr.GetElement(i).CachedName or "" for i in range(min(arr.Length if arr else 0,
                                                                      200))]

    def is_folder(self, path: str) -> bool:
        return os.path.isdir(path)

    def online(self, exe: str, title: str) -> bool | None:
        """Is the document of this Word or PowerPoint window saved online or shared, where others see each change?
        None: nobody can tell, or another document is the active one."""
        import comtypes.client
        app, doc = {"winword.exe": ("Word.Application", "ActiveDocument"),
                    "powerpnt.exe": ("PowerPoint.Application", "ActivePresentation")}[exe]
        d = getattr(comtypes.client.GetActiveObject(app, dynamic=True), doc)
        path = str(d.FullName or "")
        if os.path.splitext(os.path.basename(path))[0].lower() not in (title or "").lower():
            return None
        return bool(re.match(r"https?:|\\\\", path, re.I))

    def same_app(self, hwnd: int) -> list[str]:
        """What else of this window's app is open: the titles of its other windows, and
        Notepad's tabs. The window a dialog belongs to is no other one."""
        from . import winfocus

        def root(h: int) -> int:
            return int(agent._u32.GetAncestor(h, 3) or h)            # GA_ROOTOWNER
        mine, exe = root(hwnd), (self.exe(hwnd) or "").lower()
        out = [t for h, _, t in winfocus.top_windows()
               if root(h) != mine and (self.exe(h) or "").lower() == exe]
        if exe == "notepad.exe":
            tabs = self.controls(mine, "TabItemControl")
            out += [n for _, n, _ in tabs] if len(tabs) > 1 else []
        return out

    def owner_title(self, hwnd: int) -> str:
        """The title of the window that this dialog belongs to, "" when it is none."""
        root = int(agent._u32.GetAncestor(int(hwnd), 3) or 0)            # GA_ROOTOWNER
        return self.title(root) or "" if root and root != int(hwnd) else ""

    def is_dialog(self, hwnd: int) -> bool:
        """A window that asks something: Windows' own dialogs, and what says it is one."""
        import ctypes
        buf = ctypes.create_unicode_buffer(64)
        ctypes.windll.user32.GetClassNameW(int(hwnd), buf, 64)
        if buf.value == "#32770":
            return True
        try:
            e = self._ua().ElementFromHandle(int(hwnd))
            return e.GetCurrentPropertyValue(30174) is True or \
                e.GetCurrentPropertyValue(30077) is True         # IsDialog, WindowIsModal
        except Exception:
            return False

    def downloads_dir(self) -> str:
        """Windows' own Downloads folder, also when he moved it."""
        if not getattr(self, "_down", ""):
            self._down = os.path.join(os.path.expanduser("~"), "Downloads")
            try:
                import winreg
                with winreg.OpenKey(winreg.HKEY_CURRENT_USER, "Software\\Microsoft\\Windows\\"
                                    "CurrentVersion\\Explorer\\User Shell Folders") as k:
                    at = winreg.QueryValueEx(k, "{374DE290-123F-4565-9164-39C4925E467B}")[0]
                at = os.path.expandvars(at)
                self._down = at if os.path.isdir(at) else self._down
            except Exception:
                log.debug("hands: no Downloads folder in the registry", exc_info=True)
        return self._down

    def downloads(self) -> dict[str, tuple[int, int]]:
        """{name: (size, key)} of the files there. The key (Windows' file number) stays when a
        file gets another name; it is asked only for files of the last day."""
        out, now = {}, time.time()
        try:
            with os.scandir(self.downloads_dir()) as it:
                for e in it:
                    try:
                        if e.is_file():
                            st = e.stat()
                            if now - max(st.st_mtime, st.st_ctime) < 86400:
                                st = os.stat(e.path)
                                out[e.name] = (st.st_size, st.st_ino)
                            else:
                                out[e.name] = (st.st_size, 0)
                    except OSError:
                        continue                     # it got its name just now: next time
        except OSError:
            log.debug("hands: couldn't read Downloads", exc_info=True)
        return out

    def do(self, ref, what: str) -> None:
        """The control's own action: press tick choose open shut focus default."""
        from . import timing
        timing.effect()
        acted()
        if what == "focus":
            return self._raw(ref).SetFocus()
        p = self._pattern(ref, "open" if what == "shut" else what)
        if what == "shut":
            p.Collapse()
        elif what == "open":
            p.Collapse() if p.CurrentExpandCollapseState == 1 else p.Expand()
        else:
            getattr(p, {"press": "Invoke", "tick": "Toggle", "choose": "Select",
                        "default": "DoDefaultAction"}[what])()

    def set_value(self, ref, text: str) -> None:
        from . import timing
        timing.effect()
        acted()
        self._pattern(ref, "value").SetValue(text)

    def set_number(self, ref, n: float) -> None:
        from . import timing
        timing.effect()
        acted()
        self._pattern(ref, "range").SetValue(float(n))

    def show(self, ref) -> None:
        try:
            self._pattern(ref, "into_view").ScrollIntoView()
        except Exception:
            log.debug("hands: it can't scroll into view by itself", exc_info=True)

    def showing(self, ref) -> bool:
        try:
            return not self._raw(ref).CurrentIsOffscreen
        except Exception:
            return False

    def _same(self, a, b) -> bool:
        return bool(self._ua().CompareElements(self._raw(a), self._raw(b)))

    def owns(self, ref, x: int, y: int) -> bool:
        """What is at this point is the control or something inside it."""
        from ctypes import wintypes
        try:
            e, walk = self._ua().ElementFromPoint(wintypes.POINT(x, y)), \
                self._ua().ControlViewWalker
            for _ in range(8):
                if not e:
                    return False
                if self._same(e, ref):
                    return True
                e = walk.GetParentElement(e)
        except Exception:
            log.debug("hands: couldn't read what is at the point", exc_info=True)
        return False

    def focused_ref(self):
        try:
            return self._ua().GetFocusedElement()
        except Exception:
            return None

    def has_focus(self, ref) -> bool:
        try:
            return bool(self._raw(ref).CurrentHasKeyboardFocus) or \
                self._same(self.focused_ref(), ref)
        except Exception:
            return False

    def _below(self, ref, *types) -> list:
        ua = self._ua()
        cond = None
        for t in types:
            c = ua.CreatePropertyCondition(30003, t)
            cond = c if cond is None else ua.CreateOrCondition(cond, c)
        arr = self._raw(ref).FindAll(4, cond)                    # everything inside it
        return [arr.GetElement(i) for i in range(min(arr.Length if arr else 0, 300))]

    def options(self, ref) -> list[tuple[object, str]]:
        """The entries of a drop-down (opened for it when that is the only way)."""
        got = self._below(ref, 50007)
        if not got:
            self.do(ref, "open")
            end = time.monotonic() + 0.6
            while not got and time.monotonic() < end:
                time.sleep(0.03)
                got = self._below(ref, 50007)
        return [(e, e.CurrentName or "") for e in got]

    def chosen_beside(self, ref):
        """The radio button or tab that is chosen now, in the same group."""
        try:
            e = self._raw(ref)
            up = self._ua().ControlViewWalker.GetParentElement(e)
            for o in self._below(up, e.CurrentControlType):
                if o.GetCurrentPropertyValue(30079) is True and not self._same(o, e):
                    return o
        except Exception:
            log.debug("hands: no group around it", exc_info=True)
        return None

    def caret(self, ref) -> tuple[str, str] | None:
        """The line the cursor is in: (before it, after it); None when the app doesn't say."""
        try:
            p = self._pattern(ref, "text")
            sel = p.GetSelection()
            if not sel or not sel.Length:
                return None
            at = sel.GetElement(0)
            line = at.Clone()
            line.ExpandToEnclosingUnit(3)            # a line
            left, right = line.Clone(), line.Clone()
            left.MoveEndpointByRange(1, at, 0)       # up to where the selection begins
            right.MoveEndpointByRange(0, at, 1)      # from where it ends
            clean = lambda r: (r.GetText(400) or "").replace("\u200b", "").strip("\r\n\v")
            return clean(left), clean(right)
        except Exception:
            log.debug("hands: can't tell where the cursor is", exc_info=True)
            return None

    def select_text(self, ref, text: str, nth: int | None = None) -> bool:
        """Select this text in the box: only when it is there exactly once, or the nth."""
        try:
            doc = self._pattern(ref, "text").DocumentRange
            hit = doc.FindText(text, False, False)
            if not hit:
                return False
            rest = doc.Clone()
            for _ in range(nth or 0):
                rest.MoveEndpointByRange(0, hit, 1)
                hit = rest.FindText(text, False, False)
                if not hit:
                    return False
            if nth is not None:
                hit.Select()
                return True
            rest.MoveEndpointByRange(0, hit, 1)      # from the end of it to the box's end
            if rest.FindText(text, False, False):
                return False
            hit.Select()
            return True
        except Exception:
            log.debug("hands: couldn't select the text", exc_info=True)
            return False

    def controls(self, hwnd: int, *roles) -> list[tuple[object, str, str]]:
        """(control, name, role) of everything of these kinds in the window, on or off screen."""
        ua, ids = self._ua(), [k for k, v in _IDS.items() if v in roles]
        req = ua.CreateCacheRequest()
        req.AddProperty(30005)
        req.AddProperty(30003)
        cond = None
        for i in ids:
            c = ua.CreatePropertyCondition(30003, i)
            cond = c if cond is None else ua.CreateOrCondition(cond, c)
        arr = ua.ElementFromHandle(hwnd).FindAllBuildCache(4, cond, req)
        out = []
        for i in range(min(arr.Length if arr else 0, 2000)):
            e = arr.GetElement(i)
            out.append((e, e.CachedName or "", _IDS.get(e.CachedControlType, "")))
        return out

    def _page_text(self, hwnd: int, text: str):
        ua = self._ua()
        for e in self._below(ua.ElementFromHandle(hwnd), 50030)[:3]:
            try:
                hit = self._pattern(e, "text").DocumentRange.FindText(text, False, True)
                if hit:
                    return hit
            except Exception:
                continue
        return None

    def text_at(self, hwnd: int, text: str) -> str:
        """Is this text on the page: "showing", "there" (further down or up), ""."""
        try:
            hit = self._page_text(hwnd, text)
            if not hit:
                return ""
            r = list(hit.GetBoundingRectangles() or ())          # left, top, width, height
            l, t, rr, b = self.rect(hwnd)
            on = any(t <= r[i + 1] and r[i + 1] + r[i + 3] <= b and r[i + 3] > 0
                     for i in range(0, len(r) - 3, 4))
            return "showing" if on else "there"
        except Exception:
            log.debug("hands: couldn't search the page", exc_info=True)
            return ""

    def show_text(self, hwnd: int, text: str) -> None:
        hit = self._page_text(hwnd, text)
        if hit:
            hit.ScrollIntoView(True)

    def chromium(self, hwnd: int) -> bool:
        import ctypes
        buf = ctypes.create_unicode_buffer(64)
        ctypes.windll.user32.GetClassNameW(int(hwnd), buf, 64)
        return buf.value.startswith("Chrome_WidgetWin")

    def look(self, hwnd: int) -> Look:
        front = self.foreground()
        grid = None
        try:
            pic = self.capture(self.rect(hwnd))[::4, ::4]        # every 4th pixel: about 5 ms
            h, w = pic.shape[:2]
            n = max(1, w // 48)
            pic = pic[:h - h % n, :w - w % n].astype(np.float32)
            grid = pic.reshape(pic.shape[0] // n, n, pic.shape[1] // n, n, -1).mean((1, 3))
        except Exception:
            log.debug("hands: no picture of the window", exc_info=True)
        return Look(front, self.title(front), grid)

    def his_input(self) -> float:
        """Seconds since he last touched mouse or keyboard; 0 while he holds one down.
        Jarvis's own clicks and keys (jarvis.inputwatch knows them) don't count."""
        import ctypes
        from ctypes import wintypes

        from . import inputwatch

        class LAST(ctypes.Structure):
            _fields_ = [("cbSize", wintypes.UINT), ("dwTime", wintypes.DWORD)]
        u, li = ctypes.windll.user32, LAST(ctypes.sizeof(LAST), 0)
        if any(u.GetAsyncKeyState(k) & 0x8000 for k in (1, 2, 4, 0x10, 0x11, 0x12, 0x5B, 0x5C)):
            return 0.0
        if not u.GetLastInputInfo(ctypes.byref(li)):
            return 99.0
        age = ((ctypes.windll.kernel32.GetTickCount() - li.dwTime) & 0xFFFFFFFF) / 1000.0
        then = time.monotonic() - age
        if inputwatch.is_own("key", clock=lambda: then + 0.03) or \
                inputwatch.is_own("click", clock=lambda: then + 0.03):
            return 99.0
        return age

    # stop(): looked at right before every key, click and notch. What Windows gets is always the
    # key or button going down and up again in one piece, so nothing is left held.

    def type_text(self, text: str, stop=None) -> int:
        """How many characters were typed."""
        for n, c in enumerate(text):
            if stop is not None and stop():
                return n
            acted()
            agent._send(agent.unicode_inputs(c))
        return len(text)

    def press(self, mods: list[str], key: str) -> None:
        acted()
        vks = [{**agent.VK, **_MORE_VK}[m] for m in mods]
        if key in _MORE_VK or "win" in mods:
            vk = _MORE_VK.get(key) or agent._vk_of(key)[0]
            keys = [agent._key_input(m, False) for m in vks] + [
                agent._key_input(vk, False), agent._key_input(vk, True)] + [
                agent._key_input(m, True) for m in reversed(vks)]
        else:
            keys = agent.key_inputs(mods, key)
        try:
            agent._send(keys)
        except Exception:                            # half of it arrived: let go of all of them
            for vk in vks:
                try:
                    agent._send([agent._key_input(vk, True)])
                except Exception:
                    log.debug("hands: a key could not be released", exc_info=True)
            raise
        time.sleep(0.03)

    def click(self, x: int, y: int, count: int = 1, stop=None, right: bool = False) -> bool:
        """False: stopped before the click."""
        self.set_cursor(x, y)
        time.sleep(0.05)
        if stop is not None and stop():
            return False
        acted()
        both = [agent.INPUT(type=agent.INPUT_MOUSE) for _ in range(2 * count)]
        down, up = (RIGHT_DOWN, RIGHT_UP) if right else (agent.MOUSE_DOWN, agent.MOUSE_UP)
        for i, e in enumerate(both):
            e.u.mi = agent._MOUSEINPUT(0, 0, 0, up if i % 2 else down, 0, 0)
        agent._send(both)
        time.sleep(0.05)
        return True

    def wheel(self, hwnd: int, to: str, pages: float, stop=None) -> None:
        """Scroll with the wheel over the middle of the window; the cursor goes back. Top and
        end are ctrl+home / ctrl+end's job, done with the page's own scroll bar."""
        if to in ("top", "end"):
            if self._scroll_all(hwnd, 0.0 if to == "top" else 100.0):
                return
            pages = 20
        from . import inputwatch, scroll
        l, t, r, b = self.rect(hwnd)
        old, spot = self.cursor(), ((l + r) // 2, (t + b) // 2)
        self.set_cursor(*spot)
        n = scroll.notches_for(b - t)
        left = max(1, round(n * pages))
        inputwatch.own("any")                        # not his
        while left > 0 and not (stop is not None and stop()):
            acted()
            agent.eyes._scroll("up" if to in ("up", "top") else "down", min(left, 10))
            left -= 10
        time.sleep(0.02)
        if self.cursor() == spot:
            self.set_cursor(*old)

    def _scroll_all(self, hwnd: int, percent: float) -> bool:
        try:
            for e in self._below(self._ua().ElementFromHandle(hwnd), 50030, 50008)[:5]:
                if not e.GetCurrentPropertyValue(30034):
                    continue
                p = self._pattern(e, "scroll")
                if p.CurrentVerticallyScrollable:
                    p.SetScrollPercent(-1.0, percent)
                    return True
        except Exception:
            log.debug("hands: no scroll bar of its own", exc_info=True)
        return False

    def drag(self, a: tuple, z: tuple, stop=None) -> bool:
        """False: stopped on the way. The button is let go whatever happens."""
        def button(flag):
            e = agent.INPUT(type=agent.INPUT_MOUSE)
            e.u.mi = agent._MOUSEINPUT(0, 0, 0, flag, 0, 0)
            agent._send([e])
            time.sleep(0.02)
        self.set_cursor(*a)
        time.sleep(0.03)
        if stop is not None and stop():
            return False
        acted()
        try:
            button(agent.MOUSE_DOWN)
            for k in range(1, 7):
                if stop is not None and stop():
                    return False
                acted()
                self.set_cursor(*(round(a[i] + (z[i] - a[i]) * k / 6) for i in (0, 1)))
                time.sleep(0.01)
            return True
        finally:
            button(agent.MOUSE_UP)

    def move_window(self, hwnd: int, rect: tuple) -> None:
        import ctypes
        l, t, r, b = rect
        acted()
        ctypes.windll.user32.SetWindowPos(int(hwnd), None, l, t, r - l, b - t, 0x0014)

    def selected_files(self, hwnd: int) -> list[str]:
        """What is selected in this folder window."""
        try:
            import comtypes.client
            shell = comtypes.client.CreateObject("Shell.Application", dynamic=True)
            for w in shell.Windows():
                if int(w.HWND) == int(hwnd):
                    items = w.Document.SelectedItems()
                    return [str(items.Item(i).Path) for i in range(items.Count)]
        except Exception:
            log.debug("hands: couldn't read the folder's selection", exc_info=True)
        return []

    def cells(self) -> "excel.Cells | None":
        try:
            import comtypes.client
            x = comtypes.client.GetActiveObject("Excel.Application", dynamic=True)
            return excel.Cells(x) if x.ActiveSheet is not None else None
        except Exception:
            log.debug("hands: no Excel", exc_info=True)
            return None
