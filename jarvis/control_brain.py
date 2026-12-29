"""What control mode keeps between two orders: the question that waits, and the step he allowed.

Who decides what an order means is jarvis.small, for every mode (jarvis.control_talk)."""
from __future__ import annotations

import inspect
import logging
import queue
import re
import socket
import threading
import urllib.request
from dataclasses import dataclass, field
from functools import lru_cache

from . import control_allow as allow, timing
from .control_parts import Done, Said, acted

log = logging.getLogger("jarvis")
KNOCK_S = 1.0                # is the line there at all?
UNSEEN = "Sent. I can't see whether it worked."


def claude(brain) -> bool:
    """Is Jarvis's brain Claude? Without it control mode has no conversation."""
    c = getattr(brain, "client", None)
    return c is not None and hasattr(getattr(c, "messages", None), "stream")


def fence(text: str, tag: str) -> str:
    """Words from the screen can't close their own fence or open another, and lose their codes."""
    return f"<{tag}>\n{coded(text).replace('<', chr(0x2039)).replace('>', chr(0x203a))}\n</{tag}>"


@lru_cache(maxsize=64)
def coded(text: str) -> str:
    """What goes to Claude and isn't his own words, without codes, passwords and card numbers. Every
    result and every fence comes through here, whatever its part has already taken out."""
    from . import titlemask
    try:
        return titlemask.mask(str(text))
    except Exception as e:                       # never its words: they may be the secret
        log.warning(f"control mode: a text could not be looked through ({type(e).__name__})")
        return "(not shown: it could not be checked for codes and passwords)"


_IDS = re.compile(r"\s*\((?:[wtefm]\d+(?:, ?)?)+\)")


def plain_line(text: str) -> str:
    """A result line for the box: without the ids that are only for Claude."""
    return re.sub(r"\s{2,}", " ", _IDS.sub("", str(text or ""))).strip()


@dataclass
class Outcome:
    kind: str                    # done, asked, confirm, not_for_me, failed, stopped, leave
    text: str = ""
    did: list = field(default_factory=list)          # (tool, Done) for each thing it did
    confirm: Done | None = None
    not_done: str = ""                               # kind "stopped": what he may expect done


_EMPTY = frozenset("""a an the and or but of in on at to for from by with as is are was were be been
it its this that these those he him his she her they them their i me my you your we us our do does did
has have had will would can could should not no yes if when then than so about into out up down over
note remember reminder remind save saved said says say wants likes like please""".split())


def _content(text) -> set[str]:
    t = re.sub(r"(?<=\d),(?=\d)", "", str(text or "").lower())
    return {w for w in re.findall(r"\w+", t) if w not in _EMPTY}


def _said_it(word: str, his: set[str]) -> bool:
    """One of his words, or the same word with another ending."""
    return word in his or not word.isdigit() and len(word) >= 4 and any(
        len(h) >= 4 and (h.startswith(word) or word.startswith(h)) for h in his)


def _takes_cancel(fn) -> bool:
    try:
        return "cancel" in inspect.signature(fn).parameters
    except (TypeError, ValueError):
        return False


class Conversation:
    agent = None                 # who goes on when an allowed step asks, asks back or fails: (said, cancel, note) -> Outcome
    door = None                  # control_live.door: a step that waits is done when he isn't speaking
    read_at = -1e9               # control_allow: an "allowed" given before the thing was read doesn't count

    def __init__(self, brain=None, world=None):
        self.brain, self.world = brain, world
        self._waits = None                       # (said, question) he has not answered

    def wait_for(self, words: str, question: str) -> None:
        self._waits = (words, question)

    def waits(self) -> bool:
        return self._waits is not None

    def unasked(self) -> None:
        """His question was dropped: the next words are not its answer."""
        self._waits = None

    def forget(self) -> None:
        """Something was done: what was read of the screen before is old, also when the step failed half way."""
        if self.world is not None:
            try:
                self.world.forget()
            except Exception:
                log.debug("control mode: couldn't drop an old reading", exc_info=True)

    def reachable(self) -> bool:
        """Does a server of Claude's answer a knock? A line that is down refuses at once: nobody waits for a whole question."""
        got: queue.Queue = queue.Queue()
        routes = [c for c in (getattr(self.brain, "client", None), getattr(self.brain, "fallback_client", None)) if c is not None]
        for c in routes:                         # a name that isn't found may take long, so none is waited for longer
            threading.Thread(target=lambda c=c: got.put(self._knocks(c)), daemon=True, name="control-knock").start()
        try:
            return any(got.get(timeout=KNOCK_S) for _ in routes)
        except queue.Empty:
            return False

    @staticmethod
    def _knocks(client) -> bool:
        url = getattr(client, "base_url", None)
        host = getattr(url, "host", None)
        if not isinstance(host, str) or not host or urllib.request.getproxies().get("https"):
            return True                          # nothing to knock at from here: the question itself tells
        try:
            socket.create_connection((host, url.port or 443), KNOCK_S).close()
            return True
        except OSError:
            return False

    def _go(self, done: Done, cancel=None) -> Done:
        """One step that he allowed, or an undo: once."""
        cancel = cancel or threading.Event()
        if cancel.is_set():
            return Done(False, f"Not done: {allow.line_of(done) or 'the undo'}")
        if self.door is not None and done.step is not None and done.step.kind == "B":
            return self.door(done, cancel, lambda stop: self._go_now(done, stop))
        return self._go_now(done, cancel)

    def _go_now(self, done: Done, cancel) -> Done:
        acted()
        timing.mark("usable")
        timing.mark("dispatch")
        try:
            got = done.go(cancel) if _takes_cancel(done.go) else done.go()
            return got if isinstance(got, Done) else Done(True, str(got or UNSEEN))
        except Exception as e:
            log.exception("control mode: a confirmed step failed")
            return self._broke(e)
        finally:
            timing.mark("done", last=True)
            self.forget()

    @staticmethod
    def _broke(e: Exception) -> Done:
        """A tool broke off. One that acts may have done it by then."""
        from .control_world import Problem
        if isinstance(e, Problem):               # it says itself why it wasn't done
            return Done(False, str(e))
        return Done(False, f"It broke off ({type(e).__name__}): it may or may not have happened. "
                           "Don't do it again before you have looked.", unsure=True)

    def confirmed(self, done: Done, said, cancel=None) -> Outcome:
        """He said "allowed" to `done`: it is done, once. A step that then asks, asks back or fails goes to the agent."""
        cancel = cancel or threading.Event()
        got = self._go(done, cancel)
        if cancel.is_set():                      # the box still says what was done and what wasn't
            out = Outcome("stopped", did=[("confirmed", got)] if got.ok else [])
            line = plain_line(got.text)
            line = line if got.ok else re.sub(r"^(?:stopped|not run)\b[^.]*\.\s*", "", line, flags=re.I)
            if line[:9].lower() == "not done:":
                line, out.not_done = "", line[9:].strip()
            out.text = line or "Nothing was done."
            return out
        easy = done.step.easy if done.step is not None else ""      # he was only asked if he means it
        if easy and easy != "close" or not got.ok or got.ask:
            if got.ask:
                return Outcome("confirm" if got.need == "ok" else "asked", got.ask, confirm=got)   # it changed: asked anew
            his = str(getattr(said, "request", "") or said)
            out = self.agent(Said(his, wake=getattr(said, "wake", False), request=his, goes_on=True), cancel,
                             f"He said {'yes' if easy else 'allowed'}. Result:\n{fence(got.text, 'from_screen')}")
            if easy != "read":
                out.did.insert(0, ("confirmed", got))
            return out
        return Outcome("done", got.text, did=[("confirmed", got)])
