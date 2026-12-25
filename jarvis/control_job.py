"""Control mode: an order that takes long (23 Dec 2026). Skydive did a hundred spoken pieces with five to seven jobs
at once and some of 50 to 996 actions; ours stopped after 14 questions and did one order after the other.

The pure pieces, without Windows, network or log; control_brain drives them:

- Job       one request on its way. It stands still only between two steps, so there is never more than one that acts.
- Progress  did this round of steps bring anything? The end of a long order comes from that, not from a count.
- lighten, fold   what was read and used is shortened, so that a long talk stays affordable.
- jot       what Claude notes for this order. In memory only, gone with the mode.
"""
from __future__ import annotations

import json
import re
import threading
import time

from .control_parts import Done, Said

MAX_STEPS = 120              # questions to Claude in one order: only a ceiling, Progress ends it long before
# Ordinary orders take one to three questions and a few seconds. From here on it is a job: other orders come in between.
LONG_STEPS, LONG_S = 3, 8.0
SLICE_S = 20.0               # two long jobs: each goes on for so long, then the other one
ALIVE = 4                    # long jobs that take turns; a fifth waits until one is over
UP_AFTER = 6                 # after so many questions the stronger model takes over (switch up)
STALE_UP, STALE_END = 4, 8   # rounds in a row that brought nothing new: the stronger model, the end
# A reading is new when so much of it wasn't read before in this order, or so many words with letters: a long chat that is
# scrolled up shows a few more lines each time, a page that only counts on shows other numbers.
NEW_PART, NEW_WORDS = 0.1, 5

JOT, JOIN = "jot", "join_running"
_ORDER = {"type": "integer", "description": "its number in <orders>, when more than one is under way"}
TOOLS = [
    {"name": JOT, "description": "Only for a request that takes many steps (several pages, places or files): note in short what you "
                                 "found there. Your notes are shown to you with every question until it is over, while older readings "
                                 "are cut. Put it in the same reply as the next steps.",
     "input_schema": {"type": "object", "properties": {
         "found": {"type": "string", "description": "only what is new, with its source"},
         "progress": {"type": "string", "description": "how far you are, for his box, at most 8 words: Page 4 of 9 read"},
         "anew": {"type": "boolean", "description": "true: this takes the place of all your notes"}}}},
    {"name": JOIN, "description": "Only when a long job of his is under way (<running> or <meanwhile> says so) and these words belong to it: they add to it, "
                                  "change it, or are to be done when it is over. They are handed to that job. Use it alone.",
     "input_schema": {"type": "object", "properties": {"order": _ORDER}}},
]
NAMES = frozenset(t["name"] for t in TOOLS)
NOTES = 6000                 # characters of notes for one order
FAR_WORDS = 10               # a longer line about how far it is would not fit the box: not shown

# Anthropic keeps the start of a talk only as long as it stays word for word, so both come seldom and in one go.
LIGHT, LIGHT_KEEP = 24000, 2         # characters of older readings in one order (the newest two left out): over it they are cut
FOLD, FOLD_KEEP = 70000, 10          # ... and of the whole order: the oldest rounds go
STORE_ROUNDS, STORE_KEEP = 8, 3      # what stays of a long order once it is over

_VARY = re.compile(r"\b\d{1,2}:\d{2}(?::\d{2})?(?:\s*[ap]m)?\b|\b\d+ (?:seconds?|secs?|minutes?|mins?) ago\b|\b[wtef]\d+\b", re.I)
_WORD = re.compile(r"[^\W_]+")


class Job:
    """One request, from its first question to its end."""

    def __init__(self, seq: int, said):
        self.seq, self.said, self.order = seq, said, seq         # order: its number in the ledger
        self.steps = None                        # control_brain._turn, which yields where it may stand still
        self.asked, self.began, self.since = 0, time.monotonic(), 0.0
        self.halted = self.over = False
        self.fixed = False                       # something was sent, bought or deleted, or can't be taken back
        self.kept: tuple = (None, None, None, None, False)
        self.home, self.acts = "", 0             # its own window, while another one may be in front
        self.tell = ""                           # one line for Claude when it goes on
        self.wait, self.line = None, ""          # Done.wait it stands still for, and what came of it
        self.turn: list = []
        self.spare: list = []                    # questions to Claude asked early, dropped when it is over
        self.out = None
        self.notes: list[str] = []
        self.far = ""
        self.did: list = []                      # names of its steps, for control_talk
        self._more: list = []                    # (Said, whose) that he added meanwhile
        self._lock = threading.Lock()

    def long(self) -> bool:
        return self.asked >= LONG_STEPS or self.asked > 0 and time.monotonic() - self.began > LONG_S

    def add(self, said, whose=None) -> bool:
        """Words of his that belong to it. False: it is over, so they are an order of their own."""
        with self._lock:
            if not self.over:
                self._more.append((said, whose))
            return not self.over

    def more(self) -> list:
        with self._lock:
            got, self._more = self._more, []
        return got

    @property
    def adds(self) -> bool:
        """He said more to it, which Claude hasn't seen yet."""
        with self._lock:
            return bool(self._more)

    @property
    def asleep(self) -> bool:
        """It waits for something (Done.wait) that hasn't come yet."""
        return self.wait is not None and not self.line

    def takes_up(self) -> bool:
        """It goes on, unless it was stopped where it stood."""
        with self._lock:
            self.halted = False
            return not self.over

    def dropped(self) -> bool:
        """He stops it where it stands. False: it goes on already, or is over."""
        with self._lock:
            got = self.halted and not self.over
            if got:
                self.over, self.halted = True, False
            return got

    def ends(self, sure: bool = True) -> bool:
        """It ends now, unless (sure = False) he has just added something."""
        with self._lock:
            if self._more and not sure:
                return False
            self.over = True
            return True


class Progress:
    """Does the order get on?"""

    def __init__(self):
        self._words: set[str] = set()
        self._steps: set[str] = set()
        self._round = False
        self._acted = 0                          # steps that were no readings
        self.stale = 0

    def saw(self, name: str, args, done: Done, reads: bool) -> None:
        if not (done.ok or done.unsure or done.ask):
            return
        text = _VARY.sub(" ", str(done.text)).lower()
        if reads and not done.image:
            words = set(_WORD.findall(text))
            fresh = words - self._words
            new = len(fresh) >= max(1, len(words) * NEW_PART) or sum(not w.isdigit() for w in fresh) >= NEW_WORDS
            self._words |= words
        else:                                    # the same step with the same result again is none, nor another picture
            self._acted += not reads             # of what nothing was done to since
            sign = f"{name} {json.dumps(args, sort_keys=True, default=str)} {text} {self._acted if reads else ''}"
            new = sign not in self._steps
            self._steps.add(sign)
        self._round = self._round or new

    def round_over(self) -> bool:
        """Did these steps bring anything? stale: how many rounds in a row did not."""
        new, self._round = self._round, False
        self.stale = 0 if new else self.stale + 1
        return new


def jot(notes: list[str], args: dict) -> Done:
    """Claude's note for this order. Full: it is told so, nothing is dropped behind its back."""
    text = str(args.get("found") or "").strip()
    old = [] if args.get("anew") is True else notes
    if len(text) + sum(map(len, old)) > NOTES:
        return Done(False, f"Not noted: your notes are full ({NOTES} characters). Note all of it again, shorter, with anew = true.")
    if text or args.get("anew") is True:
        notes[:] = [*old, *([text] if text else [])]
    return Done(True, "Noted.")


def joined(said, more) -> Said:
    """His order with what he added to it. An "allowed" in the added words counts for nothing here, so it can't reach
    back to a step of before; what was read and typed for the order still belongs to it."""
    new = Said(f"{said}. {more}")
    vars(new).update(vars(said))
    new.request = f"{said.request or said}. {more}"
    new.alt = ""
    return new


# ---- a long talk stays affordable -----------------------------------------------------------------

def _size(x) -> int:
    return len(json.dumps(x, default=str))


def _texts(m: dict) -> list[dict]:
    return [c for b in m["content"] if b.get("type") == "tool_result" for c in b["content"]]


def lighten(turn: list[dict], cut) -> bool:
    """Over LIGHT the older readings of this order lose their end (cut(message)). Pictures too. A new list for what changes: the old one may be on its way."""
    reads = [i for i, m in enumerate(turn) if any(
        len(c.get("text", "")) > 1000 and c["text"].startswith("<from_screen>") or c.get("type") == "image" for c in _texts(m))]
    reads = reads[:-LIGHT_KEEP]
    if sum(2000 if c.get("type") == "image" else len(c.get("text", "")) for i in reads for c in _texts(turn[i])) <= LIGHT:
        return False
    for i in reads:
        turn[i] = m = json.loads(json.dumps(turn[i], default=str))
        for b in m["content"]:
            if b.get("type") == "tool_result":
                b["content"] = [c for c in b["content"] if c.get("type") != "image"] or [{"type": "text", "text": "(A picture, not kept.)"}]
        cut([m])
    return True


def fold(turn: list[dict], over: int = FOLD, keep: int = FOLD_KEEP) -> bool:
    """Its oldest rounds go, once all of it is over `over` characters: a line for each step stands in their place, with
    his words. The newest `keep` rounds stay whole."""
    if len(turn) <= 2 * keep + 1 or _size(turn) <= over:
        return False
    at = next((i for i in range(len(turn) - 2 * keep, len(turn)) if turn[i]["role"] == "assistant"), len(turn))
    names, lines, his = {}, [], []
    for m in turn[1:at]:
        for b in m["content"]:
            if b.get("type") == "tool_use":
                names[b["id"]] = b["name"]
            elif b.get("type") == "tool_result" and names.get(b["tool_use_id"]) not in NAMES:
                text = " ".join(str(b["content"][0].get("text", "")).split())
                lines.append(f"{names.get(b['tool_use_id'], '')}: {'read' if text.startswith('<from_screen>') else text[:90]}")
            elif b.get("type") == "text" and m["role"] == "user":
                his.append(b)                    # what he added on the way is never lost
    if len(lines) > 30:
        lines = [*lines[:5], f"({len(lines) - 30} more)", *lines[-25:]]
    first = dict(turn[0], content=[*(b for b in turn[0]["content"] if not str(b.get("text", "")).startswith(FOLDED)), *his, {
        "type": "text", "text": f"{FOLDED} {' | '.join(lines)})"}])
    turn[:] = [first, *turn[at:]]
    return True


FOLDED = "(Your first steps for this, shortened:"
