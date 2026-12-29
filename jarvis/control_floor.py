"""Control mode: who has the floor. While he speaks, and until what he said is read, nothing that can't be
taken back is done, and the next request in the queue doesn't start (design note).

The default is to wait. No list says which words hold a step: every sound of his after the order does, from the
first one on. What lets the step go on is short and closed: a yes, or an order that clearly has nothing to do
with it. A stop ends it the fast way (control_stop, Session). Anything else, known or not: he is asked once more,
with the step named. Nobody's words but his own start or allow anything here.

`Floor` keeps the pieces of speech, `kind` says what one of them means for a step that waits. jarvis.control_live
feeds both; control_brain.Conversation._go passes every waiting step through ControlLive.door."""
from __future__ import annotations

import json
import re
import threading
import time
from dataclasses import dataclass

from . import control_meant, control_mode as cm, control_stop as stops

AFTER_S = 1.5              # the key or click comes no earlier than this after his last word (setting after_s)
TALK_S = 10.0              # he goes on talking: then he is asked, the step isn't kept waiting for ever
CLAUDE_S = 2.5             # Claude was asked ahead what a line means: this long, then it counts as not known
POLL_S = 0.01

# What Claude (or a lane of the PC) does for an order that can't be about a message, a payment or a file that waits.
SIDE = frozenset("volume timer note add_task media play next_episode search find_files list_open open".split())


_DOES = stops._ORDER - {"youtube", "google"}


def things(text) -> set[str]:
    """The words that name something: no small words, no general words for the work, no verbs of an order."""
    return {w for w in stops.words(text) if len(w) > 1 and w not in stops._SMALL and w not in stops._WORK and
            w not in _DOES and w not in stops._VERBS}


def _touches(a: set[str], b: set[str]) -> bool:
    """One thing in both, also with another ending."""
    return any(x == y or min(len(x), len(y)) >= 4 and (x.startswith(y) or y.startswith(x)) for x in a for y in b)


# Where a text goes, when he says it: "... in Excel" at the end, "excel mein ..." at the start.
_INTO = re.compile(r"\b(?:in|into|on|inside)\s+(?:the\s+|my\s+)?(?P<at>\w+(?:\s\w+)?)\W*$|^\W*(?P<lead>\w+(?:\s\w+)?)\s+(?:mein|me|main|pe|par)\b", re.I)
# Calls that name nothing he could have ordered beside the step.
_NO_ORDER = frozenset("say ask not_for_me stop_running undo look_again wait_for_rest join_running jot".split())


@dataclass(frozen=True)
class Thing:
    """An open window or tab, as far as his words can name it."""
    id: str
    window: str                    # the window it is (in)
    names: frozenset               # its app's or site's name
    title: frozenset = frozenset()
    inbox: bool = False            # a chat or mail
    web: bool = False              # a browser window


def _name_words(text) -> frozenset:
    return frozenset(w for w in stops.words(re.sub(r"[^\w' ]|_", " ", str(text or "")))
                     if len(w) > 2 and not w.isdigit() and w not in stops._SMALL and w not in _DOES)


def open_things(state) -> list[Thing]:
    """What is open (control_world.State)."""
    from . import control_see, control_world as world
    out = []
    for w in state.windows:
        web = w.exe == world.browser() or w.exe in world.browsers()
        out.append(Thing(w.id, w.id, _name_words(f"{w.app} {re.sub('[.]exe$', '', w.exe)}"),
                         frozenset() if web else _name_words(world._own_title(w)),
                         not web and bool({"chat", "mail"} & set(control_see.window_kinds(w.exe, w.title or ""))), web))
    for t in state.tabs:
        out.append(Thing(t.id, next((w.id for w in state.windows if w.hwnd == t.hwnd), ""), _name_words(f"{t.site_name} {t.site}"),
                         _name_words(t.title), t.site in world._INBOX or t.site in world._SOCIAL and bool(world._MESSAGES.search(t.title or ""))))
    return out


def target(words: str, live) -> list[Thing]:
    """The one open thing his words name: by its app or site (all of its windows, but one app only), else by its
    title. [] when none or several fit. In words he dictates only the place he says counts."""
    m = _INTO.search(words)
    writes = stops.dictated(words) is not None
    mine = _name_words((m["at"] or m["lead"]) if m else "") if writes else _name_words(words)
    by_name = [x for x in live if x.names & mine]
    if by_name or writes:
        return by_name if len({x.names for x in by_name}) == 1 else []
    by_title = [x for x in live if x.title & mine]
    return by_title if len(by_title) == 1 else []


# His words lean on what was said or done before ("it", "the other one"): then it isn't certain what they are about.
_LEANS = re.compile(r"\b(?:it|its|that|this|these|those|them|there|here|both|same|again|others?|another|"
                    r"ones?|rest|back|usko|isko|woh?|yeh?|wahi|wahan|yahan|doosra|dusra)\b", re.I)


def _ids_in(args) -> list[str]:
    """The window and tab ids in a call's arguments, wherever they are."""
    if isinstance(args, dict):
        return [i for v in args.values() for i in _ids_in(v)]
    if isinstance(args, list):
        return [i for v in args for i in _ids_in(v)]
    return [args] if isinstance(args, str) and re.fullmatch(r"[wte]\d+", args) else []


def _its_own(words: str, did, live) -> list[Thing]:
    """What an order beyond SIDE is about, when that is certain: he names one open thing, nothing in the line
    points back, and Claude's calls act on no other window."""
    if _LEANS.search(words) or cm.meaning(words)[0] or any(n in _NO_ORDER for n, _ in did if n != "say"):
        return []
    hit = target(words, live)
    ids = {i for n, a in did if n not in SIDE for i in _ids_in(a) if i[0] in "wt"}
    return hit if ids <= {x.id for x in hit} else []


@dataclass(frozen=True)
class About:
    """What an order of its own is about, to be held against the step once that is known."""
    named: frozenset = frozenset()
    ids: frozenset = frozenset()


def about(words: str, did, live=()) -> About:
    """All he and Claude's calls name in it."""
    hit = {x.id for x in _its_own(words, did or [], live)} | {i for _, a in did or [] for i in _ids_in(a)}
    given = " ".join(json.dumps(a, default=str) for n, a in did or [] if n not in ("say", "search", "note"))
    return About(_name_words(words) | _name_words(given), frozenset(hit))


def clash(it: About, step, live, front=()) -> bool:
    """Is that order about the app, page, chat or text of the step that waits? front: the ids of what is in front:
    the step's place when it doesn't say one itself."""
    from . import control_see
    place = _name_words(" ".join(str(p) for p in step.place))
    around = {w for t in (step.line, *step.targets, *step.among) for w in _name_words(t if isinstance(t, str) else " ".join(map(str, t)))}
    if _touches(set(it.named), place | (around - stops._WORK)):
        return True
    sends = bool(step.text) or bool(stops._SENDING.search(" ".join(stops.words(step.line))))
    its = {x for x in live if place & (x.names | x.title)}
    if not its:
        its = {x for x in live if x.id in front or sends and x.inbox}
    if any("." in str(p).strip(".") for p in step.place) and not any(x.id != x.window for x in its):
        its |= {x for x in live if x.web}            # a site whose tab isn't seen: any browser may hold it
    others = {n for x in live if x not in its for n in x.names}
    if sends and any({"chat", "mail"} & set(control_see.window_kinds(w + ".exe", w)) for w in it.named - others):
        return True                                  # a program for messages, open or not
    ids = {i for x in its for i in (x.id, x.window)}           # a page goes with the window it is in
    return bool(ids & it.ids) or any(it.named & x.names for x in its)


def kind(words: str, alt: str, running: str, judge, quick: bool = False, did=None, live=()) -> str:
    """What he said while `running` (the orders and the step, in words) was under way: "yes", "own" (an order of
    its own that has nothing to do with it), "?" (he is asked), or "" (only Claude's answer can tell).
    did: that answer, as [(tool, args)]; None: not there yet. live: what is open (open_things)."""
    hearings = [t for t in (words, alt) if t]
    if any(stops.read(t) for t in hearings) and not stops.own_order(words, running, judge):
        return "?"
    if control_meant.agrees(words, alt) == "yes" or cm.meaning(words)[0] == "resume":
        return "yes"
    small = stops._SMALL | _DOES
    mine, theirs = things(words), {w for w in stops.words(running) if w not in small and len(w) > 1}
    asks = judge(words) is not None and cm._ASKING.match(cm.plain(words)) is not None      # "what time is it"
    if not mine and not asks or _touches(set(stops.words(words)) - small, theirs):
        return "?"                                   # nothing of its own is named, or the same thing
    if quick:
        return "own"
    if stops.dictated(words) is None and (any(stops.read(p) for p in stops._PARTS.split(words) if p.strip()) or
                                          stops.read(words.split()[-1]) in ("wait", "no")):
        return "?"                                   # "close Excel, wait"
    if did is None:
        return ""
    names = {n for n, _ in did}
    if names == {"say"}:                             # answered, nothing touched
        return "own" if asks else "?"
    if "note" in names and stops.dictated(words) is not None and not any(w.startswith("note") for w in stops.words(words)):
        return "?"                                   # "write 6 instead of 5": a note, or the message?
    if not names <= SIDE | {"say"}:                  # closes, writes, moves: only what he names himself
        return "own" if _its_own(words, did, live) else "?"
    given = things(re.sub(r"[^\w' ]", " ", " ".join(json.dumps(a, default=str) for n, a in did if n != "say")))
    return "own" if names - {"say"} and not _touches(given, theirs) else "?"


class Floor:
    """Every piece of his speech, by its number, from the first sound until it is read."""

    def __init__(self, clock=time.monotonic):
        self._lock, self.clock = threading.Lock(), clock
        self._open: dict[int, object] = {}           # still speaking, or not read yet
        self._asked: dict[int, float] = {}           # Claude is asked what it means, since
        self._read: dict[int, str] = {}              # "?": he is asked
        self._about: dict[int, About] = {}           # "own": what it is about
        self._clash = None                           # is that about the step at the door? (door)
        self.last = -1e9                             # the end of his last word

    def begin(self, uid: int, u=None) -> None:
        with self._lock:
            self._open.setdefault(uid, u)

    def has(self, uid: int) -> bool:
        return uid in self._open

    def spoke(self, uid: int, at: float) -> None:
        if uid in self._open:
            self.last = max(self.last, at)

    def over(self, uid: int, at: float) -> None:
        if uid in self._open:
            self.last = at

    def settle(self, uid: int, what: str) -> None:
        """What it was: "yes", "own", "?", "asked" (Claude decides, `answer`), "" (no words at all)."""
        with self._lock:
            if self._open.pop(uid, self) is self:
                return
            if what == "asked":
                self._asked[uid] = self.clock()
            else:
                self._note(uid, what)

    def door(self, clash, after: int = -1) -> None:
        """A step stands at the door (clash(About) knows it), or None: it is done. What he said since its order and
        counted as another matter is held against it, now and as long as it stands there."""
        with self._lock:
            self._clash, said = clash, [(i, it) for i, it in self._about.items() if i > after]
        hit = [i for i, it in said if clash is not None and clash(it)]       # it looks at the PC: never under the lock
        with self._lock:
            self._read.update((i, "?") for i in hit)

    def answer(self, uid: int, what: str, it: About | None = None) -> None:
        while True:
            clash = self._clash
            now = "?" if what == "own" and it is not None and clash is not None and clash(it) else what
            with self._lock:                         # (Claude may be quicker than the hearing's own end)
                if clash is not self._clash:
                    continue                         # a step came to the door meanwhile
                was = self._asked.pop(uid, None) is not None, self._open.pop(uid, self) is not self
                if any(was):                         # only the first answer counts
                    if what == "own" and it is not None:
                        self._about[uid] = it
                        for i in sorted(self._about)[:-20]:
                            del self._about[i]
                    self._note(uid, now)
                return

    def _note(self, uid: int, what: str) -> None:
        if what == "yes":                            # it settles what he said before it as well
            self._read = {i: w for i, w in self._read.items() if i > uid}
        elif what == "?":
            self._read[uid] = what
            for i in sorted(self._read)[:-50]:
                del self._read[i]

    def open(self, after: int = -1) -> list:
        """The pieces after `after` that aren't read yet."""
        with self._lock:
            return [u for i, u in self._open.items() if i > after]

    def doubt(self, after: int) -> bool:
        with self._lock:
            now = self.clock()
            return any(i > after for i in self._read) or any(
                i > after and now - t > CLAUDE_S for i, t in self._asked.items())

    def thinking(self, after: int) -> bool:
        with self._lock:
            now = self.clock()
            return any(i > after and now - t <= CLAUDE_S for i, t in self._asked.items())

    def wait(self, after: int, gone, after_s: float = AFTER_S) -> str:
        """Until the floor is free: "go", "ask" (he said something that isn't clear), "gone" (stopped)."""
        t0 = self.clock()
        while not gone():
            if self.open(after):
                if self.clock() - t0 > TALK_S:
                    return "ask"
            elif self.doubt(after):
                return "ask"
            elif not self.thinking(after) and self.clock() >= self.last + after_s:
                return "go"
            time.sleep(POLL_S)
        return "gone"


class Stop(threading.Event):
    """The stop of one step that waits: his real one (`parent`), and any doubt that comes up while the step is
    being done, up to its last key. A part only asks is_set() and wait(), as ever."""

    def __init__(self, parent, floor: Floor, after: int):
        super().__init__()
        self.parent, self.floor, self.after = parent, floor, after

    def doubt(self) -> bool:
        return not self.parent.is_set() and self.floor.doubt(self.after)

    def is_set(self) -> bool:
        return super().is_set() or self.parent.is_set() or self.floor.doubt(self.after)

    def wait(self, timeout=None) -> bool:
        """The time is over only when he isn't speaking then."""
        end = None if timeout is None else time.monotonic() + timeout
        while not self.is_set():
            now = time.monotonic()
            if end is not None and now >= end and (not self.floor.open(self.after) or now >= end + TALK_S):
                return False
            time.sleep(POLL_S if end is None or now >= end else min(POLL_S, max(0.0, end - now)))
        return True
