"""Control mode with `asks = "few"`: words that were read somewhere go somewhere else. His order for it is the yes, nobody asks
him (owner, message 378, 23 Dec 2026: "basically unrestricted"). "See what the other chat found and tell this chat the result"
is such an order, and so is "fill this in from my CV".

Two things are left out instead, and he is told so in one line:
- a step that reaches others and that no order of his is for: he only asked something, or said nothing of giving, sending or
  writing, and Claude hadn't named the step before it read a page for him. Then the page asked for it, not he.
- what stood on a bank, payment, tax, account or sign-in page and goes out, when his words don't point at it ("tell Riya I am
  late" is no order to tell her his balance). A private page of any kind counts for an address that carries it along.

What counts here are his own words and what Claude had planned before the page, never what a page says. "careful" has its own
rules (control_brain._carries). Pure: words in, yes or no out. The words of private pages stay in memory, in this session.

Known limits: a page's words put another way are not noticed, nor a name that stands alone."""
from __future__ import annotations

import re

from . import control_meant
from .control_words import in_full, roman

PEOPLE = frozenset(("mail", "chat"))       # their words are what one passes on; the other private pages are only his

# He orders that something goes somewhere: is told, sent, written, copied or filled in. Stems of the acts, in both languages.
_GIVES = re.compile(
    r"(?:tell|inform|message|msg|text|send|e?mail|write|reply|answer|say|ask|ping|whatsapp|let|post|publish|share|forward|copy|"
    r"paste|put|fill\w*|enter|type|note|save|add|submit|pass|give|report|draft|remind|remember|update|"
    r"bol|bol(?:o|na|do|de)|bhej\w*|likh(?:o|na|do|de)?|bata(?:o|na|do|de)?|pooch\w*|puch\w*|daal\w*|dal(?:o|na|do|de)|bhar\w*|"
    r"chipka\w*|jod\w*|de ?do|de ?dena|yaad)$")
_FOR_HIM = frozenset("me us mujhe mujhko hamein humko".split())            # "tell me": that goes to nobody else
_THING = frozenset("the a an this that my your his her its their our last new did does do it is was what which".split())     # "the message"
_NO = frozenset("don't dont not never without no mat nahi nahin".split())
_TO_WRITER = frozenset("reply replies respond jawab".split())
# He points at something instead of saying it.
_POINTS = frozenset("it its this these those them what whatever which when where who how here there rest everything all same both "
                    "ye yeh wo woh isko iska iski ise isse usko uska uski use usse inko unko yahan wahan jo kya kitna kab kahan sab".split())
_OWNED = frozenset("the my his her their our mera meri mere apna apni apne uska uski iska iski".split())
_LOOKS = re.compile(r"(?:read|see|look|check|find|get|take|dekh\w*|padh\w*|nikaal\w*)$")
_FOUND = frozenset("result results answer answers".split())
_LEADS_ON = frozenset("that ki".split())   # "tell her that I'm late": it points at nothing, unless the line ends there


def _orders(said, asks: bool = False) -> list[list[str]]:
    """The pieces of his order that aren't questions, each as its words (`asks`: the questions too)."""
    own = str(getattr(said, "request", "") or "") or str(said or "")
    out = []
    for c in control_meant.clauses(" ".join(roman(own).lower().replace(chr(0x2019), "'").split())):
        ws = re.findall(r"[\w']+", c)
        if ws and _NO.isdisjoint(ws) and (asks or not control_meant.only_asks(c)):
            out.append(ws)
    return out


def _acts(ws: list[str]) -> list[int]:
    """Where in this piece he orders to give something to somebody or something else."""
    out = []
    for i, w in enumerate(ws):
        after, before = ws[i + 1] if i + 1 < len(ws) else "", ws[i - 1] if i else ""
        if _GIVES.match(w) and after not in _FOR_HIM and before not in _THING | _FOR_HIM:
            out.append(i)
    return out


def gives(said) -> bool:
    """Do his words order that something is told, sent, written, copied or filled in?"""
    return not control_meant.only_asks(said) and any(_acts(ws) for ws in _orders(said))


def points(said, text: str, page=frozenset()) -> bool:
    """Do his words point at what was read, for this text: "tell her what it says", "send mom my balance", "reply"? What he
    says himself in the order is no pointing: "tell Riya it is raining"."""
    if not gives(said):
        return False
    pieces = _orders(said, asks=True)            # "check my balance and tell mom": the first half is a question
    goes = set(in_full(text)) | set(re.findall(r"[\w']+", str(text).lower()))
    looks = any(_LOOKS.match(ws[0]) for ws in pieces)
    for ws in pieces:
        acts = _acts(ws)
        if not acts:
            continue
        if not _TO_WRITER.isdisjoint(ws):
            return True                          # it goes back to whoever wrote it
        to = acts[0] + 1                         # "tell my mom ...", "tell her ...": to whom, not what
        for i, w in enumerate(ws):
            last = i + 1 == len(ws)
            if i != to and w in _POINTS and w not in goes or w in _LEADS_ON | _FOUND and w not in goes and (
                    last or w not in _LEADS_ON):
                return True
            if i != to and w in _OWNED and not last and (ws[i + 1] in page or ws[i + 1] not in goes and not _GIVES.match(ws[i + 1])):
                return True
        if looks and goes.isdisjoint(ws[to + 1:]):
            return True                          # "read the other chat and tell this one": he says nothing himself
    return False


class Kept:
    """What would give a private page away: its numbers, and any two of its words that stood side by side."""

    def __init__(self, empty=frozenset()):
        self.empty = empty
        self.clear()

    def clear(self) -> None:
        self.words: set = set()                  # of the pages that are only his
        self._only, self._any = (set(), set()), (set(), set())

    def _parts(self, text: str) -> tuple[list, set]:
        t = re.sub(r"(?<=\d),(?=\d)", "", str(text or "").lower())
        ws = [w for w in re.findall(r"\w+", t) if w not in self.empty and not re.fullmatch(r"[ewtf]\d+", w)]
        numbers = {w for w in ws if sum(map(str.isdigit, w)) >= 3 and not re.fullmatch(r"(?:19|20)\d\d", w)}
        return ws, numbers

    def take(self, kinds: str, text: str) -> None:
        """A page of these kinds ("bank, sign-in") was read. Of no known kind: then it is only his."""
        ws, numbers = self._parts(str(text).partition("\n")[2] or text)          # the first line is Jarvis's own
        only = not {k.strip() for k in str(kinds).split(",")} <= PEOPLE
        for held in (self._any, self._only)[:1 + only]:
            held[0].update(numbers)
            held[1].update(zip(ws, ws[1:]))
        if only:
            self.words.update(ws)

    def brings(self, text: str, his, any_page: bool = False) -> bool:
        """Is something of them in this text that he didn't say himself?"""
        numbers, pairs = self._any if any_page else self._only
        ws, mine = self._parts(text)
        return bool((mine & numbers) - set(his)) or any(
            p in pairs and not (p[0] in his and p[1] in his) for p in zip(ws, ws[1:]))
