"""Control mode: wait until something has changed on a page, in a chat, in a window or in Downloads (23 Dec 2026).

One tool, `watch`: "write that to the other chat, and when it has answered tell me what it says". Claude calls it once and hears
one line when it is over; in between nobody asks Claude anything. It reads here on the PC the way `look` does (control_see.See
.glance: the same block rules, on a thread of its own), at most every PAUSE_S seconds and never more than a small share of the
time (SHARE), and not at all while he games or the PC is locked. It takes no mouse, no focus and no picture, and never
switches a tab: a tab that isn't showing can't be read, so there only its title is watched, and the line says so.

What it gives back are Jarvis's own sentences without a word of the page: Claude reads the page itself with `look`, by the rules
for that. (control_watch is something else: the live map of what is open.)

A part returns Done(need="wait", wait=...). wait(stop) blocks until it is over or the event `stop` is set, and returns that line."""
from __future__ import annotations

import logging
import threading
import time
from dataclasses import dataclass

from .control_parts import Done, Own

log = logging.getLogger("jarvis")

NAME = "watch"
PAUSE_S = 2.0              # between two readings, and ...
SHARE = 0.08               # ... never more than this part of the time is spent reading
STILL_S = 5.0              # an answer that stood still so long is finished, when a button of the time it grew is gone ...
LONG_STILL_S = 20.0        # ... and after this when the buttons are the same: it may only be thinking
NOTHING_S = 120.0          # nothing moved from the start: it was ready before, or never began. Claude looks
MINUTES, MOST = 10, 120
FIRST_S = 3.0              # his own look goes first; the first reading waits so long for it
STOPPED = "The watching was stopped."

SPEC = {
    "name": NAME,
    "description": (
        "Wait, without asking you meanwhile, until something is ready: an answer in a chat you wrote to, a page that works on "
        "something, a progress, a download. For \"tell me when ...\", \"wait until ...\", \"look after it until it has answered\", "
        "and before you read an answer that is still being written. You then get one line and go on: read what is there now with "
        "look. It switches nothing and doesn't touch the mouse. Only a page that is showing can be read (its window may "
        "stand beside others); of a tab behind another one it sees the title alone, and says so. Not for a time: that is "
        "timer."),
    "input_schema": {"type": "object", "properties": {
        "where": {"type": "string", "description": "a window or tab id, or \"downloads\". Leave it out for what is in front."},
        "until": {"type": "string", "enum": ["done", "changes", "text", "gone"], "description":
                  "done: it was changing and has stopped (an answer, a progress, a download is finished). changes: anything new is "
                  "there (a reply came). text: the words in `text` are there. gone: they are no longer there."},
        "text": {"type": "string", "description": "for text and gone: a few words as the page shows them"},
        "minutes": {"type": "number", "description": f"how long at most ({MINUTES} when he didn't say, {MOST} at most)"}},
        "required": ["until"]},
    "reads": True}


@dataclass(frozen=True)
class Glance:
    """What one reading found: it stays in memory here."""
    lines: tuple = ()                      # its text, secrets already hidden
    buttons: frozenset = frozenset()       # the names of its buttons


def _flat(text) -> str:
    return " ".join(str(text or "").casefold().split())


class Growth:
    """Has something that was changing come to its end? Told by the readings alone, not by any words in them."""

    def __init__(self, first: Glance, now: float):
        self.last, self.began, self.since = first, now, now
        self.moved = False
        self.during: set = set()           # the buttons there were while it changed

    def add(self, g: Glance, now: float) -> str:
        """"done", "nothing" or "" (not yet)."""
        if g.lines != self.last.lines:
            self.moved, self.since = True, now
            self.during |= self.last.buttons
        self.last = g
        still = now - self.since
        if not self.moved:
            return "nothing" if still >= NOTHING_S else ""
        # A chat has a button to stop the answer only while it writes, a page one to cancel the upload.
        return "done" if still >= (STILL_S if self.during - g.buttons else LONG_STILL_S) else ""


class Waits:
    """The tool, for the See that offers it."""

    def __init__(self, see, world, clock=time.monotonic, off=None, sleep=None):
        """sleep(stop, seconds) -> bool: was it stopped meanwhile? A test has a made-up one."""
        self.see, self.world, self.clock = see, world, clock
        self.sleep = sleep if sleep is not None else lambda stop, s: stop.wait(s)
        self.off = off if off is not None else self._off

    def _off(self) -> str:
        """"game" or "locked": then nothing is read (the live map knows)."""
        source = getattr(getattr(self.world, "map", None), "source", None)
        try:
            return str(source.off() or "") if source is not None else ""
        except Exception:
            return ""

    @staticmethod
    def label(args: dict) -> str:
        what = "the download" if str(args.get("where") or "").lower() == "downloads" else "it"
        return f"Watching {what}. \"Stop watching\" ends it"

    # ---- what is watched ----

    def _place(self, where: str):
        """(the window or tab, "") of an id; of a browser window the tab that shows now."""
        s = self.world.snapshot()
        x = s.get(where or s.looking_at())
        if x is None:
            return None, "There is no such window or tab. Take an id from <open>." if where else "Nothing is in front."
        return next((t for t in s.tabs if t.window == x.id and t.showing), x) if x in s.windows else x, ""

    def _now(self, id_: str):
        """(it, may its page be read now?); (None, False) when it is gone."""
        s = self.world.snapshot()
        x = s.get(id_)
        if x is None:
            return None, False
        w = s.get(x.window) if getattr(x, "window", "") else x
        return x, getattr(x, "showing", True) is not False and not getattr(w, "minimized", False)

    # ---- the tool ----

    def run(self, args: dict, said, cancel=None) -> Done:
        until, text = str(args.get("until") or "done"), _flat(args.get("text"))
        try:
            minutes = min(MOST, max(0.1, float(args.get("minutes") or MINUTES)))
        except (TypeError, ValueError):
            minutes = MINUTES
        where = str(args.get("where") or "").strip().lower()
        if until in ("text", "gone") and not text:
            return Done(False, Own("Not begun: say in `text` which words it waits for."))
        if where == "downloads":
            return self._downloads(until, minutes)
        x, why = self._place(where)
        if x is None:
            return Done(False, Own(why))
        id_, shows = x.id, self._now(x.id)[1]
        if not shows:
            if until in ("text", "gone"):
                return Done(False, Own(f"{id_} isn't showing, and a page behind another one can't be read. Switch to it first if he "
                                       "wants that; else only its title can be watched, with until = changes."),
                            his="I can't read that page while it isn't showing. I can only watch its title.")
            first = None
        else:
            first = self._first(id_, said, cancel)
            if isinstance(first, Done):
                return first
            there = text in _flat(" ".join(first.lines)) if text else False
            if until == "text" and there:
                return Done(True, Own("Those words are there already."))
            if until == "gone" and not there:
                return Done(True, Own("Those words aren't there now."))
        log.info(f"control mode: watches for {until}, at most {minutes:g} minutes, "
                 f"{'the page' if shows else 'only the title'}")
        title = str(getattr(x, "title", "") or "")
        return Done(True, Own("Watching."), need="wait",
                    wait=lambda stop: self._wait(id_, until, text, minutes, first, title, said, stop))

    def _first(self, id_: str, said, cancel):
        end = self.clock() + FIRST_S
        while (g := self.see.glance(id_, said, cancel)) is None:
            if self.clock() >= end or self.sleep(cancel if cancel is not None else threading.Event(), 0.1):
                return Done(False, Own("The page couldn't be read just now. Try again in a moment."))
        return g

    def _wait(self, id_: str, until: str, text: str, minutes: float, first: Glance | None, title: str, said, stop) -> str:
        t0 = self.clock()
        end, took, hidden, gone = t0 + minutes * 60, 0.0, 0.0, 0
        grows = Growth(first, t0) if first is not None else None
        seen, new, title_at, no = first, 0, 0.0, 0
        while True:
            pause = max(PAUSE_S, took * (1 / SHARE - 1))
            if self.sleep(stop, pause):
                return Own(STOPPED)
            now = self.clock()
            if now >= end:
                return self._over(until, minutes, hidden, now - t0, grows)
            if self.off():
                hidden += pause
                continue
            x, shows = self._now(id_)
            if x is None:                        # one list without it may be a slip
                gone += 1
                if gone >= 2:
                    return Own(f"{id_} was closed, so there is nothing more to watch.")
                continue
            gone = 0
            t = str(getattr(x, "title", "") or "")
            if not shows:
                hidden += pause
                if until in ("text", "gone"):
                    continue
                if t != title:
                    title, title_at = t, now
                if title_at and now - title_at >= (0 if until == "changes" else STILL_S):
                    return Own(f"The title of {id_} has changed. Its page isn't showing, so nobody could read whether it is ready: "
                               "switch to it and look, if his words ask for that, else tell him just this.")
                continue
            title, title_at = t, 0.0
            began = time.monotonic()
            g = self.see.glance(id_, said, stop)
            took = time.monotonic() - began
            if stop.is_set():
                return Own(STOPPED)
            if g is None:                        # he had a look himself, or the page didn't answer
                continue
            if isinstance(g, Done):
                no += 1
                if g.ask or no >= 5:             # it became a private page, or it can't be read any more
                    return Own(f"{id_} can't be read any more, so the watching ended. "
                               "Tell him so, or look at it if his words ask for that.")
                continue
            no = 0
            if not self._now(id_)[1]:            # another tab came up while it was read: that was not it
                continue
            if until in ("text", "gone"):
                if (text in _flat(" ".join(g.lines))) == (until == "text"):
                    return Own("Those words are there now." if until == "text" else "Those words are gone now.")
                continue
            if grows is None:                    # it shows only now: from here on
                grows, seen = Growth(g, now), g
                continue
            if until == "changes":
                new = new + 1 if set(g.lines) != set(seen.lines) else 0
                if new >= 2:                     # not only a flicker
                    return Own(f"Something has changed in {id_}. Look at it to know what.")
                continue
            how = grows.add(g, now)
            if how == "done":
                return Own(f"{id_} was changing and stands still now: what it was doing is ready. Look at it.")
            if how:
                return Own(f"Nothing has moved in {id_} for {NOTHING_S / 60:g} minutes: it was ready before, or it hasn't begun. "
                           "Look at it.")

    @staticmethod
    def _over(until: str, minutes: float, hidden: float, whole: float, grows) -> str:
        line = f"The {minutes:g} minutes are over and it hasn't come."
        if until == "done" and grows is not None and grows.moved:
            line = f"The {minutes:g} minutes are over and it is still changing."
        if hidden > whole / 10:
            line += " For part of that time the page couldn't be read (it wasn't showing, a game ran or the PC was locked), " \
                    "so it may have come all the same."
        return Own(line + (" Look at it before you tell him: what stood there when the watching began isn't counted" + (
            ", and nobody could read its page: switch to it first" if hidden and grows is None else "") + "."))

    # ---- a download ----

    def _coming(self) -> tuple[frozenset, frozenset] | None:
        """(the files in Downloads that aren't whole yet, the others with their sizes); None: it can't be read."""
        from .control_fetch import _PARTIAL
        got = self.world.pc.downloads()
        if got is None:
            return None
        part = frozenset(n for n in got if _PARTIAL.search(n))
        return part, frozenset((n, size) for n, (size, *_) in got.items() if n not in part and size > 0)

    def _downloads(self, until: str, minutes: float) -> Done:
        first = self._coming()
        if first is None:
            return Done(False, Own("The Downloads folder can't be read."))
        if until in ("text", "gone"):
            return Done(False, Own("In downloads it can only wait for done or changes."))
        if until == "done" and not first[0]:
            return Done(True, Own("No download is under way: it is there already, or it hasn't begun. find_files shows the newest."))
        return Done(True, Own("Watching."), need="wait", wait=lambda stop: self._load(until, minutes, first, stop))

    def _load(self, until: str, minutes: float, first: tuple, stop) -> str:
        t0, last, since = self.clock(), first, self.clock()
        while not self.sleep(stop, PAUSE_S):
            now, got = self.clock(), self._coming()
            if got is not None and got != last:
                last, since = got, now
            new = {n for n, _ in last[1]} - {n for n, _ in first[1]}
            if until == "changes" and new or until == "done" and not first[0] & last[0] and now - since >= PAUSE_S:
                return Own("The download is finished. find_files shows the newest file in Downloads." if new else
                           "Nothing is being downloaded any more, and no new file came: it was stopped or it failed.")
            if now - t0 >= minutes * 60:
                return Own(f"The {minutes:g} minutes are over and the download isn't finished. Tell him so.")
        return Own(STOPPED)


def out(wait, stop: threading.Event, done_with=None, every_s: float = 0.1) -> str:
    """The plain way to run a wait: here and now, in a thread of its own, until it is over, `stop` is set or done_with() says that
    something else comes first."""
    end, box = threading.Event(), []

    def go() -> None:
        try:
            box.append(wait(end))
        except Exception as e:
            log.warning("control mode: the watching broke (%s)", type(e).__name__)
    t = threading.Thread(target=go, daemon=True, name="control-wait")
    t.start()
    why = ""
    while t.is_alive():
        if stop.wait(every_s):
            why = STOPPED
        elif done_with is not None and done_with():
            why = "Not watched to the end: he asked for something else, and that comes first. Tell him that this isn't watched any more."
        if why:
            end.set()
            return Own(why)
    return box[0] if box else Own("The watching broke off. Look at it, or tell him.")
