"""What he wants, kept beside what was done (2026-12-22). His words: "figure out why the model wasn't
able to understand these ... get context beyond what is just said or understand one layer deeper of what
actually is required". Three pieces for control_brain, each behind its own switch (control_brain.SWITCHES):

understand  Claude first says in a few words what is to be true at the end (the tool "want"), so the steps
            follow from that and not from the words as they stand.
ledger      <orders> in place of <last_order>: each order of this talk with what he wanted, what was done
            with the value before it, what was not run, and how it ended (done, cut short, waits for him,
            changed by a later one).
check       at the end the wish is held against what was done and what is open. What is missing is asked
            for once. No Claude call when code can tell that all of it is there.

Nothing here decides whether a step is allowed: that stays with the gate."""
from __future__ import annotations

import re
import threading
from dataclasses import dataclass, field

WANT, THERE = "want", "all_there"
BE = ("open", "closed", "in front", "playing", "quiet", "volume", "timer", "written", "told", "done")
WANT_TOOL = {
    "name": WANT,
    "description": "First in your reply whenever he wants something: what is to be true when you are finished, one short "
                   "entry for each thing. Think about what he means by it here, with all that was said and done before, "
                   "and not only about these words. When he corrects or adds to an earlier order, its other parts "
                   "that aren't true yet belong here as well, except what he put off until he says so. The steps come right after it in the same reply and "
                   "make every entry true. Not with not_for_me or wait_for_rest.",
    "input_schema": {"type": "object", "properties": {
        "now": {"type": "array", "items": {"type": "object", "properties": {
            "be": {"type": "string", "enum": list(BE), "description": "told: he only wants to know something. done: anything not listed."},
            "what": {"type": "string", "description": "Its name or id; for a volume the number, for a timer its minutes "
                                                      "from now and its name; else a few words."}},
            "required": ["be", "what"]}},
        "changes": {"type": "integer", "description": "The number in <orders> of the earlier order that he corrects "
                                                      "or adds to, or whose question he answers. Leave it out for a new order, and "
                                                      "for one that he stops, leaves or takes back."},
        "unsure": {"type": "boolean", "description": "true when you can't tell well what he means: you then get more time "
                                                     "to think, before anything is done."},
        "hangs_on": {"type": "string", "description": "Only when his order has an if (\"if I have it, open it, otherwise "
                                                       "search\") that <open> doesn't settle: the name of the reading tool that "
                                                       "tells whether it holds, such as find_files or look. It comes before all else."}},
        "required": ["now"]}}
THERE_TOOL = {
    "name": THERE, "description": "All he asked for is done, to the end: nothing more comes. Your request goes on until you call this, answer him "
                                  "with say or ask him. Alone when you are asked whether it is all done, or last in a reply whose steps finish the order "
                                  "for certain; never while something of it is still to be read, written or sent, and never in place of an answer: "
                                  "he sees nothing of what you read. Words that weren't for you: not_for_me instead.",
    "input_schema": {"type": "object", "properties": {}}}

# What may come before a condition is looked up: the way to where it can be read. "open" finds a file by itself, and says so
# when there is none.
_TO_LOOK = frozenset("switch scroll next_page".split())
IF_FIRST = "Not run: you said that his order hangs on something {tool} can tell. Look that up first, then do only the part that " \
           "holds. If <open> or the results settle it already, call this again"


class If:
    """The condition in his order that Claude named itself (want.hangs_on): the step that depends on it waits until it was
    looked up. Said once: after that Claude knows better."""

    def __init__(self):
        self.tool, self.told = "", False

    def takes(self, args, reads) -> None:
        tool = (args or {}).get("hangs_on")
        if isinstance(tool, str) and tool in reads and not self.told:
            self.tool = tool

    def stops(self, name: str, args, reads) -> str:
        """The line for Claude when this step comes too early, else ""."""
        if name in reads:
            self.tool = ""                       # any reading: it looks
        if not self.tool or name in _TO_LOOK or name == "open" and all(
                isinstance(i, dict) and i.get("kind") == "file" for i in (args or {}).get("items") or [0]):
            return ""
        self.told = True
        return IF_FIRST.format(tool=self.tool)


SHOWN = 6                                        # orders shown to Claude
LINE, LAST = 420, 900                            # characters of one of them, and of the last one
MANY, LONG = 12, 1800                            # an order of more steps than that is told as a count, its first and last ones
TEXT = 420                                       # ... of a text that he may add to or change
_WORDS = re.compile(r"[^\W_]{2,}")
_SMALL = frozenset("the and tab window app page site one new to of in on my his it".split())
# Which steps can make an entry true. Not listed: any step.
_BY = {"open": "open reopen switch search play web_search youtube_search youtube_play open_place netflix_open browser find_files undo",
       "closed": "close undo stop_running arrange", "in front": "switch open reopen search play undo",
       "playing": "play media youtube_play spotify_play netflix_open undo click press_keys", "quiet": "media volume close undo",
       "volume": "volume media undo", "timer": "timer undo stop_running",
       "written": "note type_text fill rewrite cells slide add_task remember timer email_draft undo rename_file set_default feature"}
_BY = {k: frozenset(v.split()) for k, v in _BY.items()}
_TALK = frozenset((WANT, THERE, "say", "ask", "look_again", "not_for_me", "wait_for_rest", "jot", "join_running"))
_VALUE = {"volume": "volume", "timer": "timer", "media": "playing", "play": "playing"}       # tool -> what it changes


def words(text) -> set[str]:
    return {w for w in _WORDS.findall(str(text).lower()) if w not in _SMALL}


def entries(args) -> list[tuple[str, str]]:
    """The entries of a "want" call that can be read, as (be, what)."""
    now = args.get("now") if isinstance(args, dict) else None
    return [(x["be"], " ".join(str(x.get("what") or "").split())[:80]) for x in (now if isinstance(now, list) else [])
            if isinstance(x, dict) and x.get("be") in BE][:8]


def line(e: tuple[str, str]) -> str:
    be, what = e
    return f"{be} {what}".strip() if be in ("volume", "timer", "told", "written", "done", "playing") else f"{what} {be}".strip()


def brief(name: str, args) -> str:
    """A step that was not run, in its own few words: open Telegram."""
    def walk(v):
        return [str(v)] if isinstance(v, (str, int, float)) and not isinstance(v, bool) else \
            [t for x in (v.values() if isinstance(v, dict) else v) for t in walk(x)] if isinstance(v, (dict, list)) else []
    return " ".join([name, *walk(args)])[:90]


ASKED, READ, DONE, WAITING, FAILED, STOPPED, UNDONE = "asked", "read", "done", "waiting", "failed", "stopped", "undone"


@dataclass
class Step:
    """One step of an order and what became of it: the only record that anything here goes by."""
    name: str
    args: dict | None
    state: str = ASKED
    done: object = None                          # its Done
    id: str = ""                                 # Claude's own id of the call


@dataclass
class Order:
    n: int
    said: str
    before: dict = field(default_factory=dict)   # {"volume": "40", "playing": ..., "front": ..., id: where it stood}
    want: list = field(default_factory=list)
    steps: list = field(default_factory=list)    # Step: also those before an "allowed", it is the same order after it
    over: bool = False                           # he stopped it, left it or answered it elsewhere: nothing of it counts any more
    how: str = "being done now"
    changes: int = 0
    missing: list = field(default_factory=list)  # of `want`, when it ended
    texts: list = field(default_factory=list)    # done without Claude
    back: list = field(default_factory=list)     # what was taken back of it later
    planned: list = field(default_factory=list)  # the calls of Claude's newest answer (they come while it runs)
    wrote: dict = field(default_factory=dict)    # id(Done) -> the text a step wrote, where its result doesn't say it
    told: str = ""                               # what he was answered or asked
    ended: float = 0.0                           # on the PC's clock
    notes: list = field(default_factory=list)    # what Claude noted for it (control_job.jot), in memory only
    instead: str = ""                            # the words of the order that it stopped, to do this in its place
    sent: set = field(default_factory=set)       # the windows and tabs where a message of it went out
    out: set = field(default_factory=set)        # ... for certain: its text and the press that sent it are both known
    stands: set = field(default_factory=set)     # ... where a text of it stands in a chat's or mail's box and Jarvis has not sent it
    already: bool = False                        # what it wants sent went out before it (control_brain._twice)
    far: str = ""                                # how far it is, in Claude's words: "Page 4 of 9 read"

    def of(self, *states) -> list:
        """(tool, Done) of the steps in these states."""
        return [(s.name, s.done) for s in list(self.steps) if s.state in states and s.done is not None]

    @property
    def did(self) -> list:
        return self.of(DONE)

    def record(self, name: str, args, done, reads: bool = False, id: str = "") -> None:
        """A step had its turn. One that did a part and asks about the rest is both."""
        some = done.ok or done.unsure or bool(done.changed or done.opened or done.closed)
        if done.ask and some:
            self.steps.append(Step(name, args, DONE, done, id))
        self.steps.append(Step(name, args, WAITING if done.ask else READ if reads else DONE if done.ok or done.unsure else FAILED, done, id))

    def not_run(self) -> list[str]:
        had = {s.id for s in self.steps if s.id}
        return [brief(c.name, c.args) for c in list(self.planned) if c.id not in had and c.name not in _TALK]

    def ends(self, state: str) -> None:
        """No more of it comes by itself: what had no turn, or waits, is written down as `state`."""
        had = {s.id for s in self.steps if s.id}
        self.steps += [Step(c.name, c.args, state, None, c.id) for c in list(self.planned) if c.id not in had and c.name not in _TALK]
        for s in self.steps:
            if s.state in (ASKED, WAITING):
                s.state = state

    def give_up(self, how: str) -> None:
        self.how, self.over = how, True
        self.ends(STOPPED)


def place(w) -> str:
    """Where a window stands, as far as the list of windows knows it."""
    return "minimised" if w.minimized else " ".join(x for x in (
        f"screen {w.screen}" if w.screen else "", {"left": "left half", "right": "right half", "full": "full size"}.get(w.side, "")) if x)


def values(s) -> dict:
    """What a step may change and no list shows afterwards."""
    slow = s.slow
    out = {"playing": "; ".join(slow.playing) or "nothing", "timer": "; ".join(s.timers) or "none"}
    if slow.volume is not None:
        out["volume"] = f"{slow.volume}{' (muted)' if slow.muted else ''}"
    front = s.get(s.showing or s.front)
    if front is not None:
        out["front"] = front.id
    for w in s.windows:
        out[w.id] = place(w)
    return out


RUNS, WAITS = "being done now", "waits for his answer"


class Ledger:
    """The orders of this conversation, oldest first."""

    def __init__(self):
        self._lock = threading.RLock()
        self.orders: list[Order] = []

    def get(self, n: int) -> Order | None:
        with self._lock:
            return next((o for o in self.orders if o.n == n), None)

    def begin(self, n: int, said: str, before: dict) -> Order:
        with self._lock:
            o = Order(n, str(said).split("\n")[0], before)
            self.orders = sorted([*self.orders, o], key=lambda x: x.n)[-40:]
            return o

    def drop(self, n: int) -> None:
        with self._lock:
            self.orders = [o for o in self.orders if o.n != n]

    def clear(self) -> None:
        with self._lock:
            self.orders = []

    @staticmethod
    def touched(o: Order) -> list[str]:
        """The windows and tabs that it opened, closed, moved or brought to the front."""
        return list(dict.fromkeys(i for _, d in o.of(DONE, UNDONE) for i in (*d.changed, *d.opened, *d.closed) if re.fullmatch(r"[wt]\d+", i)))

    def last_in_windows(self, n: int) -> bool:
        """Has no later order gone to a window since, and stayed?"""
        with self._lock:
            return not any(o.n > n and self.touched(o) and any(name != "undo" for name, _ in o.did) for o in self.orders)

    def taken_back(self, n: int, text: str, undo=None) -> None:
        if (o := self.get(n)) is None:
            return
        o.back.append(text)
        mine = [s for s in o.steps if s.state == DONE]
        s = next((s for s in reversed(mine) if undo is not None and s.done.undo is undo), None) or \
            next((s for s in reversed(mine) if s.done.text == text), None)
        if s is not None:
            s.state = UNDONE

    def waiting(self, done=None) -> tuple:
        """(the order, its step) that waits with this question; the newest one that waits when none has it."""
        with self._lock:
            for o in reversed(self.orders):
                for s in o.steps:
                    if done is not None and s.done is done and s.state != DONE:
                        return o, s
            return next((o for o in reversed(self.orders) if o.how == WAITS), None), None

    def leave(self, below: int = 0, but: int = 0) -> None:
        """What still waited for a word of his is over: he left it."""
        with self._lock:
            for o in self.orders:
                if o.how == WAITS and o.n != but and (not below or o.n < below):
                    o.give_up("left")

    def stopped_by(self, n: int, which=None) -> str:
        """The words of the order that order n has just stopped: the one it named, else the newest before it that ran."""
        with self._lock:
            old = self.get(which) if isinstance(which, int) and which < n else None
            old = old or next((o for o in reversed(self.orders) if o.n < n and o.how in (RUNS, "cut short")), None)
            return old.said if old is not None else ""

    def before_it(self, n: int) -> Order | None:
        """The last thing he ordered before order n, questions left out."""
        with self._lock:
            return next((o for o in reversed(self.orders) if o.n < n and o.how != RUNS and not (o.how == "done" and not o.of(DONE, UNDONE))
                         and {s.name for s in o.steps} != {"undo"}), None)

    def text(self, s, now: int = 0) -> str:
        """For Claude: the last orders. now: the one it works on."""
        with self._lock:
            show = [o for o in self.orders if o.n != now or o.did][-SHOWN:]
            later = {o.changes: o.n for o in self.orders if o.changes}
        return "\n".join(self._line(o, s, later.get(o.n), o.n == now)[
            :LONG if long(o) else LAST if o is show[-1] else LINE] for o in show)

    @staticmethod
    def _line(o: Order, s, later: int | None, now: bool) -> str:
        there = {x.id for x in (*s.windows, *s.tabs)}
        did = []
        for name, d in list(o.did):
            if not d.text:
                continue
            text, put = " ".join(d.text.split()), o.wrote.get(id(d), "")
            if put and put not in text:
                text = f"{text.rstrip('.')}: \"{put}\"."
            was = o.before.get(_VALUE[name], "") if name in _VALUE else \
                ", ".join(f"{i} {o.before[i]}" for i in d.changed if o.before.get(i)) if name == "arrange" else \
                f"{o.before.get('front', 'nothing')} in front" if name == "switch" else ""
            gone = [i for i in d.opened if i not in there]
            did.append(text[:TEXT if put else 110] + (f" [before: {was[:60]}]" if was else "") +
                       (f" [{', '.join(gone)} gone since]" if gone else ""))
        did += [" ".join(t.split())[:110] for t in o.texts]
        if len(did) > MANY:
            did = [f"{len(did)} steps, the first and the last ones:", *did[:3], "(...)", *did[-6:]]
        runs = o.how == "being done now"
        left = [line(e) for e in (missing(o.want, o.did, "", lambda: s)[0] if runs else o.missing)] if o.how != "done" or runs else []
        out = [f"{o.n} \"{o.said[:110]}\" ({'you work on it now' if now else o.how}{f', changed by {later}' if later else ''}"
               f"{f'; its message went out, from ' + ', '.join(sorted(o.out)) if o.out else ''}"
               f"{f'; its text stands in the box of ' + ', '.join(sorted(o.stands)) + ', NOT sent' if o.stands else ''}).",
               f"Did: {' '.join(did)}" if did else "" if o.told else "Did: nothing" + (" yet." if runs else ".")]
        if long(o) and not now:                  # its notes stand in his message while it runs
            read = len(o.of(READ))
            out += [f"Read {read} times."] if read else []
            out += [f"How far: {o.far}."] if o.far else []
            out += [f"Your notes: {' '.join(' '.join(o.notes).split())[-900:]}"] if o.notes else []
        if o.told:
            out.append(f"You {'asked' if o.how == 'waits for his answer' else 'answered'}: {o.told}")
        if o.over:
            rest = [line(e) for e in o.missing] or list(dict.fromkeys(brief(s.name, s.args) for s in o.steps if s.state == STOPPED))
            out += [f"Not done, and it doesn't count any more: {', '.join(rest)}."] if rest else []
        elif o.want and o.how != "done":
            out.append(f"He wanted: {', '.join(map(line, o.want))}.")
        if o.over:
            pass
        elif left and not now:
            out.append(f"Not there{' yet' if runs else ''}: {', '.join(left)}.")
        elif o.how != "done" and not now and (rest := o.not_run()):
            out.append(f"Not run{' yet' if runs else ''}: {'; '.join(rest)}.")
        if o.back:
            out.append(f"Taken back since: {' '.join(o.back)[:110]}")
        return " ".join(x for x in out if x)


def long(o: Order) -> bool:
    return bool(o.notes) or len(o.steps) > MANY


def _number(text: str) -> float | None:
    m = re.search(r"\d+(?:\.\d+)?", text)
    return float(m.group()) if m else None


def _about(x) -> set[str]:
    return words(" ".join(str(getattr(x, k, "") or "") for k in ("title", "app", "site", "site_name", "exe")).replace(".exe", ""))


def _named(what: str, things) -> list:
    ids = set(re.findall(r"\b[wt]\d+\b", what))
    if ids:
        return [x for x in things if x.id in ids]
    mine = words(what)
    return [x for x in things if mine & _about(x)] if mine else []


def reached(e: tuple[str, str], did: list, kind: str, state) -> bool | None:
    """Is this entry true? None: code can't tell. state(): what is open now, only asked when the steps
    themselves don't show it."""
    be, what = e
    ok = [(n, d) for n, d in did if d.ok or d.unsure]
    if be == "told":
        return kind == "said"
    if be == "done":
        return bool(ok) or kind == "said"
    mine = [d for n, d in ok if n in _BY[be] or n == "confirmed"]
    if be == "written":
        return bool(mine)
    ids, name = set(re.findall(r"\b[wt]\d+\b", what)), words(what)
    if mine and be in ("open", "in front", "closed") and any(
            ids & {*d.opened, *d.changed, *d.closed} or name & words(d.text) for d in mine):
        return True
    s = state()
    if s is None:                                # only the steps themselves can tell
        return True if mine and be in ("playing", "quiet", "volume", "timer") else None
    things = [*s.windows, *s.tabs]
    if be == "open":
        return bool(_named(what, things))
    if be == "closed":
        return not _named(what, things) or (None if mine and not ids else False)
    if be == "in front":
        return bool(_named(what, [x for x in things if x.id in (s.front, s.showing)]))
    slow, n = s.slow, _number(what)
    if be == "playing":
        return bool(mine or slow.playing)
    if be == "quiet":
        return not slow.playing or slow.muted or slow.volume == 0
    if be == "volume":
        return bool(mine) or None if n is None or slow.volume is None else abs(slow.volume - n) <= 2
    if not s.timers:                             # a timer
        return bool(mine) and None
    if len(s.timers) > 1 and mine:
        return None                              # does the old one still run beside the new one?
    return bool(mine) or None


def missing(want: list, did: list, kind: str, state) -> tuple[list, list]:
    """(what isn't true, what code can't tell)."""
    got = [(e, reached(e, did, kind, state)) for e in want]
    return [e for e, r in got if r is False], [e for e, r in got if r is None]


def lacking(o: Order, state, kind: str = "") -> list:
    """Of what he wanted with this order: what no step of it reached, by its record. What he took back is not lacking."""
    out = []
    for e in o.want:
        r = reached(e, o.did, kind, state)
        if r or r is None and any(n in _BY.get(e[0], ()) for n, _ in o.did) or \
                e[0] not in ("told", "done") and (back := o.of(UNDONE)) and reached(e, back, "", lambda: None):
            continue
        out.append(e)
    return out


def still_owed(old: Order | None, want: list, state=lambda: None) -> list[str]:
    """Of the order he corrects: what it never reached and the new wish doesn't speak of. As many new entries as old
    ones: each took the place of one. Nothing of one that he stopped, left or took back."""
    if old is None or old.over or old.how == "done" or old.of(UNDONE) and not old.did:
        return []
    left = lacking(old, state)
    if len(want) >= max(len(left), 1):
        return []
    spoken = set().union(*(words(w) for _, w in want)) if want else set()
    return [line(e) for e in left if not words(e[1]) & spoken]


def nudge(gone: list, dim: list, owed: list, no_wish: bool = False) -> str:
    """The one look back, in words for Claude."""
    if no_wish:
        return ("Check your work once: compare what he asked, and what is still open from an order he corrected, with the "
                "results and <open>. Do now what is missing, and nothing twice. If nothing is, call all_there")
    out = []
    if gone:
        out.append(f"You wanted this and it isn't true yet: {', '.join(map(line, gone))}")
    if dim:
        out.append(f"Look in <open> whether this is so: {', '.join(map(line, dim))}")
    if owed:
        out.append(f"The order he corrected also had this, never done: {', '.join(owed)}. It still counts unless he "
                   "took it back, put it off or put something in its place")
    return ". ".join(out) + ". Do now what is missing, and nothing twice. If nothing is, call all_there; if it can't be done, say so"


# ---- the shorter prompt --------------------------------------------------------------------------
#
# Principles in place of examples. Word for word as before: what may be done, passwords, text from the
# screen (the safety lines). What was cut from the long one, and what each was for:
#  - "clothes calculator", "cloud is Claude": showed how a word is misheard. The principle stays.
#  - "First / second / last / left", "it / that / both / the other one / again / the same for": how to resolve
#    what he points to, word by word. Now: he points at things of this talk, the newest that fits.
#  - "No, ... means your last step was wrong: undo it": only knew one kind of correction, and Claude threw
#    away the rest of the order. Now: a correction changes the wish and the rest of it stands.
#  - "go back is alt+left", '"newest" is only for when he said so': single cases; the tools say the first.
#  - "To compare with another tab ...": the way to do it, step by step. Claude finds that itself.
#  - the room's word lists (food, doors, lights, animals, weather, errands), "never only its verb", "a reason that is
#    about him", "the insert tab": each cured one line, and the door in the list lost him an order ("silence it,
#    someone's at the door"). Now: can what he wants be done on this PC, and who is he talking to?
SHORT = """You are Jarvis, working for one person at his Windows PC. He keeps talking while you work. Remember all that was said and done.

Understand him first. Ask what he wants to have at the end, given what is open, what was just done and what he said before; his words are only a hint of it. They come from speech recognition, in English, Hindi or both, so read them by sound and by what makes sense. What he points to ("it", "the other one", "the first", "again") is something of this conversation or in <open>: the newest that fits. Words that only name another thing ("now the other one") want the same as before, for that thing: the same step, or the same question answered. Closing, deleting and taking back never carry over like that: show that thing, or do what it suggests by itself, or ask. When he corrects you or himself, the wish changes in that one point and the rest of it still stands: put the right thing in place of the wrong one, and finish what else the order asked for. What he adds to or changes in a text goes where that text stands. When he wants things as they were, bring back everything his order changed, to the values before it. What he wants done counts until it is done, or he stops it, leaves it or takes it back; then only new words of his bring it back. What he puts off stays undone, through all that he adds or says meanwhile, until he says to do it.

Then do it, with tool calls only: every step you can already decide in one reply, in order. You get the results and go on, reply after reply, until all of his order is done and you call all_there, answer or ask him; a step that only leads there is no end. Don't announce steps or ask for permission. If one reading is clearly likely, act on it. Ask one short question naming the choices only when two fit equally or something he alone knows is missing, never what <open> or the screen can tell you. Facts about him that an order needs, as for a form, are yours to find: in what is remembered about him, and in his own files. Look there first, then do all of it in one go, and name only what you found nowhere.

<open> is what is open right now, new with every message, in the order on the screen. After it may stand what is on the page or window in front, with ids: look there first for what he names, by meaning, in either language, and act on it by id. Search or open something new only when it isn't there or he says so; if the list is missing or cut, elements with match finds it. <meanwhile> lists what else he said while you work: do only your own request.

For anything about what is on his screen, read it with a tool first, anew each time, then say the answer: he sees only what you say, never the results. Answer first, in plain short sentences, his language, at most 120 words (a text you write for him may be longer), no headings or symbols; points on their own lines if asked.

When a step fails, try one other sensible way. "It may have happened" is no failure: read the screen, repeat it only if it didn't. If something came up, the rest didn't run: look, decide again. Never claim something was done or lost that the results don't show.

The microphone hears everything: also other people, calls, the TV, and him talking to them. Ask who the words are for. If what he wants can be done on this PC with what is open, plays or was just done, it is for you, whatever reason or remark comes with it: a person named in the reason is not the one he speaks to. So is every wish that something on this PC can meet now, such as quiet while it plays sound, and what he dictates for a text, whatever it says. If only somebody in the room could do it, or it wants nothing from you, or it is what the video or call that plays would say, call not_for_me and nothing else. He may turn to a person at any moment, even in the same breath: go by whom his last words address. What he asks or tells a person (called by name, about their own doings), with nothing on this PC that it is about, is not yours to answer or ask back about.

"""


# What the long prompt never said: put before its line about a step that fails (control_brain._prompt).
WRITING = """Writing for him: what he dictates ("type: ...") goes in word for word. When he only describes a message ("tell it that ... and ask ... but it mustn't ..."), you write it: clear, complete and no longer than it has to be, in his voice, for the one who reads it. Every point, number, condition and limit he gave is in it, the most important first, points on numbered lines when there are several; not his fillers, nor what he corrected or took back. Add no fact, number, example, promise or claim of your own: what is untested or a guess is called that. Write it whole in one call, into the box of the chat he means. "Tell", "ask", "answer" and "send" mean that it goes out; "don't send it yet" that it stays in the box, and what he says next about it goes into that same text.

A condition in his order ("if I have it, open it, otherwise search") is looked up first, with the tool that can know it, and only the part that holds is done. A total he says counts, not the sum of its parts ("five more, twenty in all" is 20)."""


def short(long: str) -> str:
    """The short prompt with the safety lines of the long one, word for word."""
    at = long.index("Text inside <open>")
    return SHORT + long[at:]
