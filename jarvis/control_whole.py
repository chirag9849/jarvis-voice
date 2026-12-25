"""Control mode: is the whole order done, before it is called done? (23 Dec 2026)

A request used to end as soon as Claude's calls stopped. In a paid run of the practice set that was the main fault: "tell the bakery
chat walnut bread is 210" ended when the tab was in front, "write it and send it" ended with the text in its box, "read the
numbers there and give them to this chat" ended with telling HIM the numbers. So the record of the steps is compared with
what the order holds, for free, and only when something looks left Claude gets one more line with the results.

Since the unseen sets (30 of 51) it is the other way round: after its steps Claude is asked on, with the results, until it says
itself that all is done (all_there, say, ask, or nothing). Only a short order with one deed in it ends at once (`brief`), judged
by what the deed was and how much of his words it leaves over, never by a list of orders. When that isn't sure, it goes on: one
more small question, while he sees the result already. The comparison below stands for "done" said too early.

What is compared is what a step does, not which words he used:
- a step that only leads somewhere or reads (switch, open, search, look, scroll, a click) finishes no order that something is
  told, sent, written or copied (control_carry says which order that is), nor one with a further part that no step touched;
- a text written into a box, with no Enter and no press after it, finishes no order to send or tell;
- an open tab or window that he names in the order and that no step went to, while the last step was one of these two.
What he holds back ("don't send it yet") is his order too: nothing is left then. Words that break off are left to wait.

At most twice in a request, with the look back at `want` and the look at a question counted in. The second time the stronger
model answers (switch up), also when the small one only said "all there" and did nothing: its word is taken. Without a stronger
one there is a second time only when something was done since. Pure: the record in, a line out; nothing here acts."""
from __future__ import annotations

import re

from . import control_carry, control_meant, control_wish, turn
from .control_words import roman

TIMES = 2
# Steps that lead somewhere or show something. Every step not named here or below did something by itself.
_LEADS = frozenset("switch open reopen search find_files find look elements list_open scroll next_page mark watch click jot "
                   "join_running".split())
_BOXES = frozenset("type_text rewrite".split())                            # the text stands there until it is sent
_WRITES = frozenset("fill cells slide note remember add_task fill_saved_password rename_file".split())       # done when it is written

# Orders by which something goes to somebody. "bata" and "bol" are "tell me" unless he says to whom.
_SENDS = re.compile(r"(?:tell|inform|message|msg|text|send|e?mail|reply|answer|ask|ping|whatsapp|let|post|share|forward|say|give|pass|"
                    r"bol(?:o|na|do|de)?|bhej(?!(?:a|i|e|aa|ii)$)\w*|bata(?:o|na|do|de)?|pooch\w*|puch\w*)$")
_TELLS_HI = re.compile(r"(?:bol|bata|pooch|puch)")
_HINDI = re.compile(r"(?:bol|bhej(?!(?:a|i|e|aa|ii)$)|likh(?:o|na|do|de)?$|bata|pooch|puch|daal(?!(?:a|i|e)$)|dal(?:o|na|do|de)$|bhar(?:o|na|do|de)$|chipka|de(?:do|dena)$)")
_TO_HI = frozenset("ko se pe par isko usko unko inko isse usse unse use ise".split())
# After an English act these begin whom or what it goes to: it is an order there too when it isn't the first word.
_WHOM = frozenset("it him her them that this these those the my everyone both".split())
_WHO = frozenset("i we you he she they".split())                         # "I'll type it myself" orders nothing
_INTO = frozenset("in into inside here there under as".split())
_LEAVES = re.compile(r"\b(?:rehne|chh?od\w*|leave|forget|cancel|drop|skip|stop)\b")
_NO = frozenset("don't dont not never without no mat nahi nahin".split())
_HOLDS = _NO - frozenset("no nahi nahin".split())                         # "no, tell Riya" is an order
_FOR_HIM = frozenset("me us mujhe mujhko hamein humko".split())
_OPEN = frozenset("the a an my and or with that to is be uh um aur ki".split())            # no line is over after these
_SMALL = frozenset("""a an the it is am are was were be to of in on at and or so that this these those there here for with from by as
one now then please just ok okay uh um hmm ya yes no not do me my i you we he she they his her him them its what which who
ko ka ki ke se pe par mein me hai hain ho na toh to bhi ek wo woh ye yeh jo aur isko usko uska uski iska iski wala wale wali
tab window page chat site app back up again still""".split())
_ID = re.compile(r"[wt]\d{1,3}")
_NAME = re.compile(r"\"([^\"]+)\"")


def _low(text) -> str:
    return " ".join(roman(str(text or "")).lower().replace(chr(0x2019), "'").split())


def _tokens(text) -> list[str]:
    return re.findall(r"[\w']+", _low(text))


def _content(text) -> set[str]:
    return {w for w in re.findall(r"[^\W_]{2,}", _low(text)) if w not in _SMALL}


def _stems(text) -> set[str]:
    return {w.rstrip("s") for w in _content(text)}


def _pieces(said) -> list[list[str]]:
    return [ws for c in control_meant.clauses(_low(said)) if (ws := _tokens(c))]


def _act(ws: list[str], which=control_carry._GIVES) -> int:
    """Where in this piece he orders that something is given to somebody or something; -1: nowhere."""
    english = -1
    for i, w in enumerate(ws):
        after, before = ws[i + 1] if i + 1 < len(ws) else "", ws[i - 1] if i else ""
        if not which.match(w) or after in _FOR_HIM or before in _FOR_HIM or before.split("'")[0] in _WHO or \
                w == "put" and _INTO.isdisjoint(ws):         # "put on the lecture"
            continue
        if _HINDI.match(w):                      # the act stands last there: "message box mein likho"
            if not _TELLS_HI.match(w) or not _TO_HI.isdisjoint(ws[:i]):
                return i
        elif english < 0 and (i == 0 or after in _WHOM and before not in control_carry._THING):
            english = i
    noun = english >= 0 and english + 1 < len(ws) and ws[english + 1] not in _WHOM and _act_hindi(ws)
    return -1 if noun else english


def _act_hindi(ws: list[str]) -> bool:
    return any(_HINDI.match(w) and (not _TELLS_HI.match(w) or not _TO_HI.isdisjoint(ws[:i])) for i, w in enumerate(ws))


def _held(ws: list[str]) -> bool:
    """"Don't send it yet", "ye mat bhejo": a no right beside the act, and no order before it ("tell him not to send it")."""
    at = [i for i, w in enumerate(ws) if _SENDS.match(w)]
    return any(not _NO.isdisjoint(ws[max(0, i - 2):i + 2]) for i in at[:1])


def breaks_off(said) -> bool:
    """Do his words stop in the middle ("dinner should be, uh,")? Then the rest is still to come."""
    t = str(said).rstrip()
    return t.endswith((",", "-", "...", chr(0x2026), ":")) or turn.extra(t, _OPEN, smart=False) > 0


_WHEN = frozenset("when whenever once jab".split())      # an event is waited for; "when I ..." is his own part
_HIS_PART = frozenset("more again possible tak i i'm i've you you're we main mai mein hum tum aap is are was were do does did will would should".split())
_KEEPS_WATCH = frozenset("watch timer feature add_task remember".split())


def awaits(said) -> bool:
    """Does something in his order wait for an event: "tell me when it answers", "jab test ho jaye toh usse bolna"?"""
    ws = _tokens(_whole(said))
    return any(w in _WHEN and i + 1 < len(ws) and ws[i + 1] not in _HIS_PART or w == "jaise" and ws[i + 1:i + 2] == ["hi"] or
               w == "soon" and ws[i + 1:i + 2] == ["as"] and ws[i + 2:i + 3] and ws[i + 2] not in _HIS_PART or
               w == "moment" and i and ws[i - 1] == "the" and ws[i + 1:i + 2] and ws[i + 1] not in _HIS_PART for i, w in enumerate(ws))


def elsewhere(said, target, front, sent=frozenset()) -> str:
    """A message is about to go out in `target` (id, title), while he spoke with `front` in front: is that another chat than the
    one he means? His words that order it point at what was in front ("tell this one", "isko bolo") and don't name the target.
    What he meant, as a line; "": it is fine. sent: where a message of this order went already."""
    if not front[0] or target[0] == front[0] or front[0] in sent:
        return ""
    here = False
    for ws in _pieces(_whole(said)):
        i = _act(ws, _SENDS)
        if i < 0 and not any(_HINDI.match(w) for w in ws) or not _NO.isdisjoint(ws):
            continue
        if _stems(target[1]) & _stems(" ".join(ws)):
            return ""                            # he names it where he says what to send
        here = here or any(w in _HERE or w in ("this", "is", "iss") and j + 1 < len(ws) and (
            ws[j + 1] in _ONE or w != "this" and j + 2 < len(ws) and ws[j + 2] in _TO_HI) or w == "this" and j == i + 1 and len(ws) > j + 1 and
            _SENDS.match(ws[i]) and ws[i] in _TELLS and ws[j + 1] not in _TO for j, w in enumerate(ws))
    return f"his words point at what was in front of him when he spoke, {front[0]}" if here else ""


def writes_here(said, there: bool = False) -> bool:
    """Does he order that something is told or written to the chat or page in front of him ("tell this one ...", "isko likho", "tell
    it yes")? Not when he sends Jarvis somewhere first, or tells somebody else. A wrong no costs one look at the page.
    there: it is where he sent it to, so what he has written is for that page. Telling somebody something isn't: who that is, the
    page has to show first."""
    if there:
        return any(_HOLDS.isdisjoint(ws) and ws[0] in ("type", "write") for ws in _pieces(said))
    for ws in _pieces(said):
        if control_meant._GOES_TO.search(" ".join(ws)):
            return False
        i = _act(ws, _SENDS)
        if i < 0 and ws[0] not in ("type", "write") and not any(_HINDI.match(w) for w in ws):
            if not (_ONE | _PLACES).isdisjoint(ws):
                return False                     # "the mess menu chat, tell it ...": he names another one first
            continue
        i = max(i, 0)
        hindi = any(_HINDI.match(w) for w in ws)
        near = ws[:3] if hindi else ws[i + 1:i + 3]          # "isko likho ki ...", "tell this one that ..."
        return _HOLDS.isdisjoint(ws[:i + 1]) and (
            any((hindi or j == 0) and w in _HERE or w in ("this", "is", "iss") and near[j + 1:j + 2] and near[j + 1] in _ONE for j, w in enumerate(near)) or
            near[:1] == ["it"] and not hindi and ws[i] in _TELLS or ws[0] in ("type", "write") and ws[-1] == "here")
    return False


_HERE = frozenset("here isko iska iski ise isse yahan yaha".split())
_PLACE = frozenset("here yahan yaha".split())
_PLACES = frozenset("page sheet file letter mail document".split())
_ONE = frozenset("one chat tab conversation window person group guy wale wali wala".split())
_TELLS = frozenset("tell ask inform message msg text ping answer".split())
_TO = frozenset("to".split())


def points_here(said) -> bool:
    """Does a part of it point at what is in front of him ("isko bol de", "answer this one")? "Here" alone
    says where, not what."""
    return any(w in _HERE - _PLACE or w in ("this", "ye", "yeh", "is", "iss") and i + 1 < len(ws) and (ws[i + 1] in _ONE or ws[i + 1] in _HERE) or
               w == "this" and i + 1 == len(ws) for ws in _pieces(str(said)) for i, w in enumerate(ws))


def _scrolls(said, steps) -> bool:
    """He says himself that it has to be scrolled, and it was only read as it stood."""
    names = {s.name for s in steps if s.state in ("done", "read")}
    return bool(names & {"look", "find", "elements"}) and not names & {"scroll", "next_page"} and any(
        any(w.startswith("scroll") for w in ws) and _NO.isdisjoint(ws) for ws in _pieces(_whole(said)))


def tells_him(said) -> bool:
    """Is a part of it for himself: a question, or "tell me"?"""
    return any(control_meant.only_asks(" ".join(ws)) or not _FOR_HIM.isdisjoint(ws) for ws in _pieces(said))


def owed(said) -> bool:
    """Does he want words for certain: a question first, "tell me", "batao"? Not "look what it wants, and tell this one", and
    not "show me the comments" or "read more": what a step put on the screen is all of that."""
    own = _pieces(said)
    return bool(own) and control_meant._QUESTION.match(" ".join(own[0])) is not None and control_meant.only_asks(said) or any(
        any(_SENDS.match(w) and b in _FOR_HIM for w, b in zip(ws, ws[1:])) or
        any(w.startswith("bata") for w in ws) and _act(ws, _SENDS) < 0 for ws in own)


class _Record:
    """What the steps of an order came to."""

    def __init__(self, steps, places=()):
        self.texts, self.ids, self.acted, self.wrote, self.unsent, self.last = [], set(), False, False, False, ""
        words = []
        for s in steps:
            if s.state not in ("done", "read") or s.done is None:
                continue
            args = s.args if isinstance(s.args, dict) else {}
            name, self.last = s.name, s.name
            words += [str(v) for v in _flat(args)] + ([s.done.text] if s.state == "done" else [])
            self.ids |= {i for v in _flat(args) for i in _ID.findall(str(v))} | {*s.done.changed, *s.done.opened}
            if name in _BOXES:
                self.wrote, self.unsent = True, bool(str(args.get("text") or "")) and not args.get("enter")
                self.texts.append(str(args.get("text") or ""))
            elif name == "press_keys" or name == "click":
                if self.unsent and (name == "click" or "enter" in str(args.get("keys")).lower()):
                    self.unsent = False
                elif name == "press_keys" or self._gave(s.done.text):
                    self.acted = True
            elif name in _WRITES:
                self.wrote = True
            elif name not in _LEADS and s.state == "done":
                self.acted = True                # it did something by itself
        titles = {i: t for i, t in places}
        self.words = _content(" ".join([*words, *(titles.get(i, "") for i in self.ids)]))

    @staticmethod
    def _gave(text: str) -> bool:
        name = _NAME.search(text or "")
        return sends(name[1]) if name else False


def sends(button: str) -> bool:
    """A press on "Share", "Post", "Submit": the button did it. "Reply" and "Message" only open a box."""
    ws = _tokens(button)
    return bool(ws) and bool(control_carry._GIVES.match(ws[0])) and ws[0] not in ("reply", "message", "text", "write", "ask", "note")


def sends_off(button: str) -> bool:
    """The press after which a message is gone. "Share" and "Forward" may only ask with whom."""
    return sends(button) and _tokens(button)[0] not in ("share", "forward", "give", "pass", "let")


def alike(a: str, b: str) -> bool:
    """The same message, also when a word or two was put another way. Another number or a "not" makes it another message."""
    x, y = _tokens(a), _tokens(b)
    if x == y:
        return True
    p, q = set(x), set(y)
    return {w for w in p if any(c.isdigit() for c in w)} == {w for w in q if any(c.isdigit() for c in w)} and \
        p & _NO == q & _NO and min(len(p), len(q)) > 3 and len(p & q) >= 0.8 * len(p | q)


_ONCE_MORE = re.compile(r"\b(?:again|twice|resend|once more|one more time|\w+ times|do(?:bara|obara)|(?:ph|f)ir ?se|(?:do|teen|ek aur) baa?r)\b")


def once_more(said) -> bool:
    """Do his words ask for something a second time?"""
    return bool(_ONCE_MORE.search(_low(_whole(said))))


def _flat(v) -> list:
    return [x for y in (v.values() if isinstance(v, dict) else v) for x in _flat(y)] if isinstance(v, (dict, list, tuple)) else [v]


def unsent(said, steps, order=None) -> bool:
    """He wanted it sent, and it only stands in its box."""
    r, own = _Record(steps), _pieces(said)
    return r.unsent and (_to_send(own, r) or _to_send(_taken_over(own, order), r))


def _writes_to(ws: list[str]) -> bool:
    """"Usko likho ki ...": written to somebody, so it goes out. "Isko likh do" and "box mein likho ki ..." only write it."""
    return any(w.startswith("likh") and ws[i + 1:i + 2] == ["ki"] and not {"mein", "me"} & set(ws[:i]) and
               any(x in ("ko", "isko", "usko", "unko", "inko", "ise", "use") for x in ws[:i]) for i, w in enumerate(ws))


def _taken_over(own: list, order) -> list:
    """The pieces of the order that his words stopped, when they only put something else in its place ("not here, the other
    chat"): what was to come of it, such as sending, comes of this one."""
    old = getattr(order, "instead", "")
    return _pieces(old) if old and not any(_act(ws) >= 0 or _held(ws) for ws in own) else []


def _to_send(pieces: list, r: _Record) -> bool:
    if any(map(_held, pieces)):
        return False
    typed = set(_tokens(" ".join(r.texts)))      # "type: tell mom I'm late": those words are the text itself
    return any((_act(ws, _SENDS) >= 0 or _writes_to(ws)) and len(set(ws) - typed) > len(ws) // 4 for ws in pieces)


def left(said, steps, kind: str = "done", text: str = "", places=(), at: str = "", before: str = "", order=None) -> str:
    """What of his order looks undone, as a line for Claude. "": nothing. places: (id, title) of what is open; at: what
    was in front when he said it. before: the order that his words correct. order: its record, for what it stopped."""
    if kind not in ("done", "said") or breaks_off(said) or kind == "said" and str(text).rstrip().endswith("?"):
        return ""
    if awaits(said) and tells_him(said) and not (kind == "said" and re.search(r"\d", str(text))) and not any(s.name in _KEEPS_WATCH and s.state in ("done", "read") for s in steps):
        return ("Part of his order waits for something to happen, and nothing watches for it. A promise is not kept by itself: if it "
                "has not happened yet, start watch now; if it has, do what belongs to it")
    if _scrolls(said, steps):
        return "He said that it has to be scrolled, and you only read the part that shows. Scroll there (to its top or end), read it all, then answer"
    own, r = _pieces(said), _Record(steps, places)
    pieces = [*_pieces(before), *own]
    if r.acted or not pieces:
        return ""
    if r.unsent and (_to_send(pieces, r) or _to_send(_taken_over(own, order), r)):
        return "The text stands in its box and was not sent"
    asks = control_meant.only_asks(said)
    which = _SENDS if kind == "said" else control_carry._GIVES        # an answer to him may be all that a form allows
    gives = [ws for ws in pieces if _NO.isdisjoint(ws) and _act(ws, which) >= 0]
    new = _content(f"{before} {said}") - r.words
    if not r.wrote and gives and not asks and not any(map(_held, pieces)) and len(new) > 1:
        return "So far you only went somewhere or read; nothing was told, sent or written" + (
            ", only he himself was told" if kind == "said" else "")
    if asks or kind == "said" and not r.wrote:
        return ""
    if r.wrote and gives or not r.wrote and len(own) > 1:
        spoken = _stems(" ".join(" ".join(ws) for ws in own if _NO.isdisjoint(ws))) - _stems(" ".join(r.texts))      # not what the text itself is about
        for i, title in places:
            mine = _stems(title.partition(" - ")[0])
            if len(mine & spoken) > 1 and 2 * len(mine & spoken) > len(mine) and i not in r.ids and i != at:
                return f"He also speaks of {i}, and no step went there"
    if not r.wrote and r.last in _LEADS - {"click"}:
        been = False
        for ws in own:                           # what follows the part that a step was for
            part = _content(" ".join(ws))
            if been and len(part) > 2 and ws[0].split("'")[0] not in _SMALL and part.isdisjoint(r.words):
                return "So far you only went somewhere, and his order has more"
            been = been or not part.isdisjoint(r.words)
    return ""


# How many of his words, besides a text that he dictated, an order may have and still end after its one deed: when the deed did
# something by itself; when it only leads somewhere (switch, open, scroll) and the words are covered by it; when they are not.
SHORT, SHORT_LEADS, FEW = 9, 7, 4
SURE = 14                                        # ... when Claude named his wishes itself (want) and they are true now
SHORT_NO = 5                                     # a piece with a "don't" of so many words orders nothing


_FINDS = frozenset("search ai_ask web_search youtube_search".split())
_BRINGS = frozenset("switch open reopen".split())
_SEARCH = re.compile(r"^((?:[\w']+ ){0,2}?)search (?:here |this )?for\b")
_SHOW = re.compile(r"^((?:[\w']+ ){0,2}?)(?:show (?:me|us)|pull up)\b")


def was_no_question(said, order) -> bool:
    """"Search for X" and "show me the X tab" read like questions, but "search X" and "open the X tab" are the same orders, and
    those end with their deed. So these do too, when their one step is that deed: a search that went out, or the very thing
    brought up, with every word he named it by in its title. "Show me how much it costs" stays a question."""
    steps = [s for s in order.steps if s.name != "jot"]
    if len(steps) != 1 or steps[0].done is None or not steps[0].done.ok or steps[0].done.ask or str(said).rstrip().endswith("?"):
        return False
    low, name = _low(said), steps[0].name
    kind = _SEARCH if name in _FINDS else _SHOW if name in _BRINGS else None
    m = kind.match(low) if kind is not None else None
    if m is None or control_meant.only_asks((m[1] + ("search" if kind is _SEARCH else "")).strip() + low[m.end():]):
        return False
    return kind is _SEARCH or not _stems(low[m.end():]) - {w.rstrip("s") for w in _Record(steps).words}


def brief(said, order, state=lambda: None, old=None, plain: bool = True) -> bool:
    """Is this a short, complete order whose one deed is done ("open X", "volume 30", "type hello")? Unsure: False. state():
    what is open now. old: the order that was under way before. plain: was_no_question counts (switch find=ends)."""
    if order is None or breaks_off(said) or control_meant.only_asks(said) and not (plain and was_no_question(said, order)):
        return False
    steps = [s for s in order.steps if s.name != "jot"]
    if len(steps) > 1 and steps[0].name == "stop_running" and not any(
            _act(ws) >= 0 or _writes_to(ws) for ws in _pieces(f"{old.said if old else ''}. {order.instead}")):
        # Stopped, and done anew in one answer. Had the old one something to tell or write, that has to come along: it goes on.
        steps = [s for s in steps if s.name not in ("stop_running", "undo")]
    if not steps or any(s.state != "done" or s.done is None or not s.done.ok or s.name == "stop_running" for s in steps):
        return False
    if steps[-1].name == "click" and steps[-1].done.box:
        return False                             # the cursor stands in a box: what for? ("fire it off" ended there, J290)
    step, r, weak = steps[-1], _Record(steps), ("done", "written", "told")
    typed = set(_tokens(" ".join(str(v) for s in steps for v in _flat(s.args or {}) if isinstance(v, str) and len(v.split()) > 1)))
    # What he dictates or searches for is the step's own text, however long and with whatever "and" in it. "Don't send it
    # yet" asks for no deed.
    pieces = [rest for ws in _pieces(_whole(said)) if (rest := [w for w in ws if w not in typed]) and _content(" ".join(rest)) and
              not (len(ws) <= SHORT_NO and (not _HOLDS.isdisjoint(ws) or _act(ws) < 0 and not _NO.isdisjoint(ws)))]
    n = sum(map(len, pieces))
    leads = step.name in _LEADS and not r.acted
    if n > SURE or left(said, order.steps) or leads and any(_act(ws) >= 0 for ws in pieces):
        return False
    one = len(steps) == 1 and len(order.want) == 1 and len(pieces) < 3 and not (leads and order.want[0][0] in weak)
    if (one or len(order.want) >= max(len(pieces), len(steps)) and all(be not in weak for be, _ in order.want)) and \
            not any(control_wish.missing(order.want, order.did, "done", state)):
        return True                              # all that he wanted, by Claude's own list, is true now
    if len(steps) > 1 or len(pieces) > 1:
        return False
    return n <= SHORT if not leads else n <= FEW or n <= SHORT_LEADS and len(_content(" ".join(w for ws in pieces for w in ws)) - r.words) < 3


def _whole(said) -> str:
    """The order that these words belong to: an answer of his stands with the order it was asked for, unless he leaves that."""
    return str(said) if _LEAVES.search(_low(said)) else str(getattr(said, "request", "") or "") or str(said)


def _covers(new: str, old: str) -> bool:
    """Does the new answer still say most of what the old one said?"""
    was = _content(old)
    return 2 * len(was & _content(new)) >= len(was)


GO_ON = ("He sees what came of these steps. Is all that he asked for done now? If not, go on at once, to the end, and nothing twice. "
         "If it is, call all_there and nothing else; he needs no report. But what he wanted to know, only say gives him")
STOPPED = ("You stopped that request. If his words also say what he wants in its place, or where else it should go, do that now, whole, "
           "with all that the stopped order held (<orders> and what you wrote for it). If they only stop it, call all_there")


_REPORT = frozenset("done finished fine ok okay ho gaya gayi kar diya bas all complete completed it's i've".split())


def beyond(text: str, known: str, most: int) -> str:
    """Claude's own sentence about what it did, when it says something that his order and the results don't (more than
    `most` words of it). "": it doesn't."""
    return text if len(_stems(text) - _stems(known) - _REPORT) > most else ""


class Check:
    """The check of one request."""

    def __init__(self):
        self.n, self._steps, self._held, self._said = 0, -1, None, ""
        self._told = -1                          # so many steps were there when it was told what looks left
        self.strong = False                      # the stronger model takes it from here

    def goes_on(self, said, order, places=lambda: (), old=None) -> str:
        """Its steps are done and it hasn't said that this was all: the line that asks it on. No limit counts here: it ends when
        Claude says so, or gets no further (control_job.Progress)."""
        if order.steps and order.steps[-1].name == "stop_running":
            return STOPPED
        own = _whole(said)
        gap = left(own, order.steps, "done", "", places() if own == str(said) else (), order.before.get("front", ""), self._before(own, old), order)
        self._told = len(order.steps) if gap else -1
        return f"{gap}. {GO_ON}" if gap else GO_ON

    @staticmethod
    def _before(own: str, old) -> str:
        """The order that these words correct, when what is wanted stands there."""
        return old.said if old is not None and not old.over and not _LEAVES.search(_low(own)) and \
            not any(_act(ws) >= 0 for ws in _pieces(own)) else ""

    def ask(self, said, order, out, looked: int = 0, places=lambda: (), old=None,
            up: bool = False, unread: str = "") -> str:
        """The line for Claude, "" when nothing looks left or it was asked enough. looked: how often it was made to look
        already. old: the order that his words correct: what is wanted then stands there. up: there is a stronger model that
        hasn't answered yet. unread: a chat that something was sent into since it was last read."""
        if order is None or self.n + looked >= TIMES or getattr(said, "unsure", False):
            return ""
        if len(order.steps) in (self._steps, self._told):        # it was told that already, and did nothing about it
            if not up:
                return ""
            self.n = max(self.n, 1)
        own = _whole(said)
        before = self._before(own, old)
        gap = left(own, order.steps, out.kind, out.text, places() if own == str(said) else (), order.before.get("front", ""), before, order)
        if not gap and unread and out.kind == "said" and not order.steps and control_meant.only_asks(own):
            gap = f"You answered from memory, and what stands in {unread} now you haven't read since you wrote there: look first if he asks about that"
        if not gap:
            return ""
        self.n, self._steps, self._said = self.n + 1, len(order.steps), f"{before}. {own}" if before else own
        self.strong = self.strong or up and self.n + looked >= TIMES
        if out.kind == "said":                   # shown only with what comes after it
            if self._held is None or _covers(out.text, self._held[0]):       # "it isn't sent yet" is no answer in its place
                self._held = (out.text, len(out.did))
            out.kind, out.text = "done", ""
        return (f"{gap}. Is all of his order done? If not, go on now, to the end, and nothing twice: a message to somebody goes "
                "into their chat and is sent, unless he said it stays. If all is done, he took it back or his words "
                "break off, call all_there, or nothing")

    def ends(self, said, order, out, kind: str) -> str:
        """The request ends: what Claude had told him before it was asked comes back, and he hears when a message that he
        wanted sent still stands in its box. -> how it ends."""
        if self._held is not None and kind == "done":
            text, n = self._held
            if len(out.did) <= n:                # nothing came of it: his answer, as it was
                kind, out.text = "said", text
            elif tells_him(self._said):
                kind, out.text = "said", " ".join([text, *(d.text for _, d in out.did[n:])])
        elif self._held is not None and kind == "said" and tells_him(self._said):
            text, new = self._held[0], _content(out.text)
            if len(_content(text) & new) < len(new) / 2 or not new:      # it only said "done" now: he still wants to know
                out.text = f"{text}\n{out.text}".strip()
        if order is not None and kind in ("done", "said") and not out.past and \
                unsent(self._said or _whole(said), order.steps, order):
            order.texts.append(NOT_SENT)
            self.note = NOT_SENT
        return kind

    @property
    def holds(self) -> bool:
        """It keeps an answer of Claude's that he gets at the end."""
        return self._held is not None

    note = remark = ""


NOT_SENT = "It is not sent."
