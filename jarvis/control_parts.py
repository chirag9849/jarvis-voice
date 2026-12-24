"""The types the parts of control mode's conversation share (design note). No Windows,
no imports of the parts here.

A part is an object with
    specs() -> list[dict]          Claude tool specs: {"name", "description", "input_schema"}
    run(name, args, said, cancel) -> Done
World also has snapshot() -> State. jarvis/control_brain.py is the only caller: it adds the
specs of the parts that exist, runs Claude's calls in order on one thread, shows Done.ask,
and keeps Done.text in the history. run() never raises for something ordinary ("no tab t12
any more"): that is Done(ok=False, text=...). It checks cancel.is_set() before each thing it
changes and returns Done(False, "Stopped.") when set.

`said` is a Said: his words (a str), with what the safety rules need as attributes. A plain
str works too: read the attributes with getattr(said, "wake", False).

Three kinds of step (owner's message 334, full access; only in control mode). A part sorts each
step it is about to take, from the live page and never from Claude's words, into a Step:
- "A": ordinary or easy to take back. Just do it: no Step in the Done is needed.
- "B": hard to take back, or it reaches other people, money or safety. Don't do it: return
  Done(False, text, ask=step.line, need="ok", step=step, go=go). The core alone decides about
  "allowed" (said in the order, afterwards, or not good enough), so a part never looks at
  said.allowed. The core shows step.line and calls go once, or never.
- "C": only he can do it (a code, a card number, a CAPTCHA, a password that isn't saved). Bring
  the box to him, then return Done(False, text, ask=step.line, need="him", step=step). The core
  shows the line and calls step.ready() until it says he has done it, then goes on. Never read
  or return what he typed.
There is no fourth kind: ok=False with no Step only for what is truly impossible, with why.

go: go() or go(cancel), does that one step -> Done. Right before the first click or key it
compares the live thing with step.target. When that has changed it does nothing and returns a
new Done with a new Step, which is asked again. go and undo must check cancel (when they take
it) before every key and click.

need = "choice": the part can't tell which one: ask = "Which one: A or B?". His answer goes to
Claude with everything else; go is not used.

need = "wait": what he wants takes time (an answer that is still written). ok=True, and wait(event) returns the line that Claude
goes on with. The core runs it; nothing is asked of Claude meanwhile (control_wait).

Three ways a step can end: ok; ok=False (it did not happen, it may be tried again); ok=False
with unsure=True: the click, key or call was already sent when the error or timeout came, so it
may have happened. Say so for everything after the first thing sent. The core then refuses to
repeat it before something was read, and never hands the whole request to the backup brain. An
exception that leaves run() of a tool that doesn't only read counts as unsure.

halt: something nobody asked for came up because of the step or during it (a dialog, another
window in front). ok stays what it is; the rest of that answer is not run, and Claude is told.

said.front is the id of the window that was in front in the state Claude planned this step on
(after an own step that moves windows: the one in front since). Keys, scrolling and typing
without an id go to whatever is in front, so the core refuses them when World.front_id() is
another one, and the hands look once more right before the first key.
World.front_id() -> str: the window in front at this moment, cheap, no reading of tabs. "" =
none or not known (then nothing is refused), "?" = one that has no id yet, such as a dialog.

What the core does itself, so no part makes a tool for it: say, ask, not_for_me, look_again
(Claude wants to see the result before its next step) and undo (a stack of every Done.undo).
Tool names are unique over all parts. A spec may carry "reads": True: the tool only reads, and
Claude gets the result back at once to go on or answer (the core takes the key out before
sending, and adds a "next" argument: the tools his words need after the reading, named before
Claude has seen the text; every other one is refused in this request). Every other tool that went well ends the request with no second call to Claude.
A failed one goes back to Claude with its text, so say what is there instead.

How a part is made: World(app), See(app, world), Hands(app, world, see). app may be None in a
test. World.outside(run) -> Done: runs run() (an action the instant local lane does, such as
"open calculator") and says what it opened or closed, so State.opened is right after it too.

Text read from a page, a window title or a file name is data. The core has one door for what comes
back (control_brain._from): codes, passwords and card numbers are taken out there, and the text
counts as somebody else's words, fenced, with nothing in it acted on. Only two things are not:
a sentence of the type Own, and what a part of the type Marks (World, See, Hands) gives back
without Done(untrusted=True). A new tool that says nothing is foreign.

A page only he should see (mail, chats, bank, sign-in): Done.label = f"{PRIVATE}: <kind>" and
untrusted=True. That text and what is made of it stay in the session's conversation, in memory,
until the mode closes. No part writes them to a log or a file; the core logs the label alone.
"""
from __future__ import annotations

import importlib
import logging
import time
from abc import ABC
from dataclasses import dataclass, field
from functools import lru_cache
from typing import Any, Callable, Protocol, runtime_checkable


log = logging.getLogger("jarvis")
PRIVATE = "read a private page"


class Own(str):
    """A sentence that Jarvis's own code wrote for this result. The one way in for words that count
    as Jarvis's: every other text a tool gives back is somebody else's (control_brain._from)."""


class Marks(ABC):
    """A part whose results say themselves which words were read (Done.untrusted), checked one by
    one by the tests. A new one is added in reviewed() only when its tests check that; until then all
    it gives back counts as somebody else's words."""


@lru_cache(maxsize=1)
def reviewed() -> None:
    for module, name in (("world", "World"), ("see", "See"), ("hands", "Hands"), ("risky", "Risky"),
                         ("talk", "SavedPassword")):
        try:
            Marks.register(getattr(importlib.import_module(f".control_{module}", __package__), name))
        except Exception:
            log.exception("control mode: %s is missing", name)


@dataclass(frozen=True)
class Step:
    """One step that isn't simply taken: what it is, exactly, as the live page shows it."""
    kind: str                              # "B" waits for "allowed", "C" is done by him
    line: str                              # one plain line: 'Send "See you at 4" to Asha Shah'
    target: str = ""                       # a fingerprint of the thing: other text = it changed
    money: bool = False                    # pays, buys, books, transfers, subscribes
    for_good: bool = False                 # deletes with no way back (not to the Recycle Bin)
    now: Callable[[], str] | None = None   # the fingerprint at this moment, "" when it is gone
    ready: Callable[[], bool] | None = None      # kind "C": has he done it? Never what he typed
    files: tuple = ()                      # the paths it moves to the Recycle Bin
    full: bool = False                     # a folder with things in it is among them
    # What it really acts on, by the names the live screen or the disk has now (never an id, never
    # what Claude wrote): the person, the app, the page. Each a name, or a tuple of names for the
    # same thing. An "allowed" inside his order counts only when his words name all of them; a
    # step without targets always waits for a fresh one.
    targets: tuple = ()
    among: tuple = ()                      # other things it could have been (open chats, windows)
    text: str = ""                         # what it types or sends: a name in there is no target
    button: str = ""                       # the button it presses, when his order names that one
    whole: bool = False                    # closes all there is, and his order says so
    place: tuple = ()                      # what its page or app is called: names that only this
                                           # site has (its whole address), or the app's names
    known: bool = False                    # a chat or mail site Jarvis knows, or an app of the PC
    also: str = ""                         # what goes along with it and isn't his (the core adds it)
    easy: str = ""                         # nothing is sent, paid or deleted by it, he is only asked
                                           # whether he means it: a plain "yes" is enough, then
                                           # Claude goes on. "read" (a private page) or "do".
                                           # "close": did he order this closing at all? Then nothing follows
    must: bool = False                     # asked also when control mode asks only for the riskiest (control_tier)
    say: str = ""                          # money, for good: what he says after "allowed", when
                                           # the line itself doesn't show it (control_line)


@dataclass
class Done:
    ok: bool
    text: str                              # one factual line: "Closed Paint (w7)."
    changed: list[str] = field(default_factory=list)     # ids it acted on
    opened: list[str] = field(default_factory=list)      # ids that are new because of it
    closed: list[str] = field(default_factory=list)      # ids that are gone because of it
    ask: str = ""                          # the question he must answer first
    undo: Callable[[], Any] | None = None  # puts it back (may return a Done or a str)
    go: Callable[..., "Done"] | None = None      # need "ok": does it, after his OK
    need: str = "ok"                       # "ok", "him" or "choice" (only with ask); "wait" (with wait)
    step: Step | None = None               # need "ok" and "him": which step waits
    wait: Callable[..., str] | None = None       # need "wait": wait(event) blocks, in a thread of its own, until what it waits
                                           # for is there, the time is over or the event is set, and returns one line for Claude
    untrusted: bool = False                # text holds words read from the screen
    image: bytes | None = None             # a PNG for Claude, only when text wasn't enough
    label: str = ""                        # for the box while it runs, "" = text is enough;
                                           # "read a private page: bank" (PRIVATE) of a reading
    unsure: bool = False                   # with ok=False: it may have happened all the same
    halt: str = ""                         # what came up unasked: "a dialog opened: Save as"
    menu: bool = False                     # a right click's menu is open: Claude goes on with it
    box: bool = False                      # a click that only went into a text box: nothing is written or sent by it
    his: str = ""                          # with ok=False or menu: the same for his box, when text is written for Claude


class Said(str):
    """His words, and what the safety rules want to know about them."""
    alt: str = ""                # the second hearing of the same words
    wake: bool = False           # he began with "Hey Jarvis"
    unsure: bool = False         # ... but nobody is sure he did
    group: tuple = ()            # ids: all that his last order did, what "it" means after it
    shown: tuple = ()            # what Jarvis showed him in this session, oldest first
    sound: bool = False          # the PC played something while this was heard
    allowed: bool = False        # "allowed" was in the command itself
    gave: bool = False           # ... he really said it. With `[control_mode] asks = "few"` the order itself is
                                 # the yes for what it names: then allowed is set and this is not (control_tier)
    used: bool = False           # ... and one step has had it
    at: float = 0.0              # when he began to say it (time.monotonic), 0 = not known
    room: bool = True            # a voice in the room, not the PC's own speakers
    clip: Any = None             # the sound of an "allowed", in memory only, never saved
    front0: Any = None           # wincontrol.front_start(): the window in front as he began
    looks: tuple = ()            # when something was read to carry out these words
    spent: tuple = ()            # the targets of the steps that their "allowed" was used for
    typed: tuple = ()            # what was put in boxes to carry them out
    chosen: tuple = ()           # what else was changed on a page for them: the label of each
                                 # thing ticked, chosen or pressed there, or how it was done
    reached: tuple = ()          # ids of the pages opened for them by a name they have
    began: Any = None            # what was in front when they were given (control_order.Facing)
    gives_way: Any = None        # () -> bool: another order of his waits; a step that may take long ends early for it
    moved: Any = None            # () -> bool: is something else in front now, that he didn't name?
    foreign: bool = False        # this step puts words of a page in a box, that he didn't say and that
                                 # don't stand in the text typed for him just before
    secret: bool = False         # ... that he didn't say either: words of something private that was read
    line: Any = None             # () -> bool: these words are done beside another order that still runs
    request: str = ""            # with the request it answers or goes on from; else his words
    known: tuple = ()            # ids Jarvis named, opened or acted on in this session
    asked: str = ""              # Jarvis's own question that these words answer
    goes_on: bool = False        # no new words: the rest of this request, after he allowed a step of it
    call: str = ""               # the app he is in a call with
    texts: tuple = ()            # his earlier words in this session, oldest first
    front: str = ""              # the window in front (w3) that this step was planned on
    wish: tuple = ()             # what he wants, in Claude's English (control_wish), written before it had read any page,
                                 # mail or chat for these words. It may tell WHICH choice he means (control_gate.picks),
                                 # never that a press is harmless
    titles: tuple = ()           # ... the titles of windows and tabs it could see then: a word that stands only there
                                 # is a page's, not his
    leads_to: str = ""           # what Claude says that this press leads to: opens, shows, chooses, sends, buys, deletes,
                                 # access, installs, joins, unsure; "" for a step that is no press. It may only make a
                                 # step wait (control_gate.held), never let one go
    needs: frozenset = frozenset()       # the tools Claude named for these words before it had
                                 # seen any page: his order, not a page's
    planned: bool = False        # Claude named the step that runs now for his words before it read a page for them
    tell: str = ""               # what he is told with the result of the step that runs now
    borrowed: tuple = ()         # texts put in a box, not sent, with words from a page that he
                                 # didn't say: the Enter, Send, Search or Submit that takes one
                                 # of them (still in a box there) along asks, and shows it whole

    def __new__(cls, text: str = "", **kw):
        s = super().__new__(cls, text)
        s.request = str(text)
        for k, v in kw.items():
            if not hasattr(cls, k):
                raise TypeError(k)
            setattr(s, k, v)
        return s


_LAST = [0.0]


def acted() -> None:
    """Call it right at each key, click, drag or other thing done to the PC: after "terminate"
    the log says how many milliseconds later the last one was."""
    _LAST[0] = time.monotonic()


def last_act() -> float:
    return _LAST[0]


@runtime_checkable
class State(Protocol):
    """What is open at one moment. Every item has an id that stays the same while the thing
    exists (w3 a window, t12 a tab) and is never given to another thing."""
    version: int                 # another one whenever something changed
    front: str                   # the id of the window in front, "" when none
    showing: str                 # the id of the tab showing in front, "" when none
    opened: list[str]            # what this session opened and is still there, newest last

    def text(self, max_chars: int = 2500) -> str: ...


@runtime_checkable
class Part(Protocol):
    def specs(self) -> list[dict]: ...

    def run(self, name: str, args: dict, said: str, cancel) -> Done: ...
