"""Control mode: his later order wins (22 Dec 2026).

Orders overlap: "count down eighteen minutes for the cake", and at once "sorry, twenty eight". The
first one's step may land after the second one's, whatever the second one cancelled. So each step
is kept here with the order it was for, and before a step is run it is held against what a later
order of his did: the same kind of thing with the same name or target is not done any more. When
the older one landed first and the later order's step was planned without knowing it, the older one
is taken back. Pure: no Windows, no log; control_brain._run is the only caller.
"""
from __future__ import annotations

import re
import threading
import time
from dataclasses import dataclass, field
from typing import Any, Callable

from . import soundalike
from .control_mode import meaning
from .control_words import roman

KEEP = 60
# Quick ones that never wait for a window: one at a time, so that nothing lands between the look
# at what was done and the step itself.
QUICK = frozenset(("timer", "volume"))
# In a correction ("no, ...", "sorry, ...") the same tool again takes the place of the older step.
_NOT_SWAPPED = frozenset("timer volume undo stop_running say ask not_for_me look_again".split())


# "Wait, make it six", "six kar do usko": the thing he ordered just before, another way. Only when that is all
# he says: "remind me in five minutes to turn it off" and "open paint and put it on the left" are orders of
# their own, and both stand.
_FIRST = r"^(?:(?:hey|ok|okay|jarvis|hmm+|um|uh|oh|arre|wait|ruko|please|and|just|so|well|no|nahi|sorry|actually|" \
         r"yeah|yes|can you|could you|i'?d|let'?s) )*"
_MAKE_IT = re.compile(rf"{_FIRST}(?:(?:make|do|set|change|turn|put|call|have) (?:it|that|this)\b|(?:usko|isko|use|ise) .*\bkar)|"
                      r"^(?:\w+ ){1,4}kar(?:o| do| de| dena)? (?:usko|isko|ise)$|\brather\b|\binstead\b", re.I)
# ... and then something new after it.
_AND_NEW = re.compile(r"\b(?:and|then|phir|aur) (?:then |also |please )?(?:open|set|start|play|remind|close|write|type|send|"
                      r"show|find|search|add|put on|kholo|lagao|chalao)\b", re.I)


def _key(text) -> str:
    ws = re.findall(r"\w+", roman(text).lower())
    return " ".join(w for w in ws if w not in ("the", "my", "a", "for", "timer", "reminder"))


def _same(a: str, b: str) -> bool:
    """One name, also when the two hearings spell it differently ("chay", "chai")."""
    return a == b or bool(a and b) and bool(soundalike.code(a)) and \
        soundalike.code(a) == soundalike.code(b) and soundalike.score(a, b) >= 0.8


@dataclass
class Order:
    """One thing he said, and when."""
    words: str
    seq: int
    at: float = 0.0

    def after(self, other: "Order") -> bool:
        return self.at > other.at if self.at and other.at else self.seq > other.seq

    @property
    def corrects(self) -> bool:
        what = meaning(self.words)[0]
        return what == "correct" or what != "add" and _MAKE_IT.search(self._flat()) is not None

    @property
    def only_corrects(self) -> bool:
        """"Put it on the left and open paint": what it opens is something new."""
        return self.corrects and not _AND_NEW.search(self._flat())

    def _flat(self) -> str:
        return " ".join(re.sub(r"[^\w' ]", " ", roman(self.words)).split())


@dataclass
class Ran:
    order: Order
    tool: str
    args: dict
    landed: float = 0.0                          # 0: it is running
    undo: Callable | None = None
    gone: bool = field(default=False)


def _timer(old: Order, a: dict, new: Order, b: dict) -> bool:
    """Does what the later order did with a timer (b) take the place of the older step (a)?"""
    mine, its = _key(a.get("name") or a.get("text")), _key(b.get("name") or b.get("text"))
    if b.get("do") == "cancel":
        return a.get("do") != "cancel" and bool(
            b.get("all") or not its or _same(its, mine) or
            not mine and set(its.split()) <= set(_key(old.words).split()))
    if mine and _same(mine, its):
        return True                              # an older cancel of that name too: this one stays
    return a.get("do") != "cancel" and new.corrects and not (mine and its)


def _volume(a: dict, b: dict) -> bool:
    if _key(a.get("app")) != _key(b.get("app")):
        return False
    return b.get("level") is not None and (a.get("level") is not None or a.get("by") is not None) or \
        b.get("mute") is not None and a.get("mute") is not None


def overrides(old: Order, tool: str, a: dict, new: Order, b: dict) -> bool:
    """Is step a of the older order over, now that a later one did step b with the same tool?"""
    if tool == "timer":
        return _timer(old, a, new, b)
    if tool == "volume":
        return _volume(a, b)
    if tool == "play":                           # one thing plays there: the last he asked for
        return a.get("where") == b.get("where") or new.corrects
    if tool in ("type_text", "rewrite", "fill"):
        return new.corrects and a.get("id") == b.get("id")
    return new.only_corrects and tool not in _NOT_SWAPPED


class Later:
    """The steps of this session, each with its order."""

    def __init__(self):
        self.one = threading.RLock()
        self._lock = threading.Lock()
        self._ran: list[Ran] = []

    def clear(self) -> None:
        with self._lock:
            self._ran = []

    def _others(self, order: Order, tool: str) -> list[Ran]:
        with self._lock:
            return [r for r in self._ran if r.tool == tool and r.order.seq != order.seq and not r.gone]

    def over(self, order: Order, tool: str, args: dict, knew: float = 0.0) -> bool:
        """Did a later order do this already, in its own way? knew: a long job stood still for that order and planned this
        step afterwards, knowing what was done. Only what he set himself (volume, timer, what plays) still counts then."""
        return any(r.order.after(order) and overrides(order, tool, args, r.order, r.args) and not (
                       tool not in ("timer", "volume", "play") and r.landed and r.landed < knew)
                   for r in self._others(order, tool))

    def fitted(self, order: Order, tool: str, args: dict) -> dict:
        """"Volume thirty", "a bit louder": the louder one was quicker, and still counts."""
        if tool != "volume" or args.get("level") is None:
            return args
        by = sum(int(r.args.get("by") or 0) for r in self._others(order, tool)
                 if r.order.after(order) and _key(r.args.get("app")) == _key(args.get("app")))
        return {**args, "level": max(0, min(100, int(args["level"]) + by))} if by else args

    def replaced(self, order: Order, tool: str, args: dict, planned: float) -> list[Ran]:
        """Steps of older orders that this one takes the place of, though whoever planned it
        (at `planned`) couldn't know that they had landed: they are to be taken back."""
        if tool != "timer" or args.get("do") in ("cancel", "change") or meaning(order.words)[0] == "add":
            return []
        out = [r for r in self._others(order, tool) if order.after(r.order) and r.landed > planned and
               r.undo is not None and overrides(r.order, tool, r.args, order, args)]
        for r in out:
            r.gone = True
        return out

    def begin(self, order: Order, tool: str, args: dict) -> Ran:
        r = Ran(order, tool, dict(args))
        with self._lock:
            self._ran = [*self._ran, r][-KEEP:]
        return r

    def landed(self, r: Ran, done: Any) -> None:
        """How it went. One that failed took nobody's place; a cancel that found nothing did."""
        r.landed, r.undo = time.monotonic(), getattr(done, "undo", None)
        r.gone = not (getattr(done, "ok", False) or getattr(done, "unsure", False) or
                      r.args.get("do") == "cancel") or bool(getattr(done, "ask", ""))
