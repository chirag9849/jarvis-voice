"""How much control mode asks (owner, messages 367, 368 and 378, 23 Dec 2026).

`[control_mode] asks`: "careful" (the default here) asks for every step that isn't proven harmless. "few" (his PC): "only the
most dangerous activities need a permission". Then his order itself is the yes for what it names, as if he had said "allowed"
in it, a question that only wants to know whether he means it isn't asked, and a button nobody knows is pressed.

Still asked in "few", each time, because nobody can take it back (378: "basically unrestricted with only like a very few
amount of things being asked that can completely delete something"): paying, deleting for good, losing work that isn't
saved, turning the PC off, and a password or access given away that his order doesn't name. What a page asks for is
never his order: control_brain leaves that out.

"Allowed" is easier in "few" too: he says it twice ("allowed, allowed") and one that is caught is enough, also as "allow" or
"aloud". (`word`, `quick`.) Money and deleting for good still want his own voice (jarvis.control_allow)."""

import re
import threading

from .control_words import in_full, roman

_few = False
_normal = threading.local()           # .on: this thread carries out an order of normal mode


_ALLOW = re.compile(r"\b(?:h?allow(?:ed|s|ing|it|ed ?it)?|al+ou?[dt]|all? ?out|al+a+ud|elou?d|a ?lou?d|loud|a ?lot|allot(?:ed|s)?|hollowed)\b", re.I)
_REST = frozenset("yes yeah yep ok okay haan han ji hey jarvis please sure it that this do and is i said say the to go ahead a".split())
_NO = frozenset("no not nahi mat dont never stop cancel wait ruko terminate".split())


def set_from(cfg: dict) -> None:
    global _few
    _few = str((cfg or {}).get("asks") or "").strip().lower() == "few"


def few() -> bool:
    return _few and not getattr(_normal, "on", False)


def ask_word() -> str:
    """What the box asks him to say."""
    return "allowed, allowed" if few() else "allowed"


def _bare(text) -> str:
    return " ".join(re.sub(r"[^\w' ]+", " ", roman(str(text or "")).lower().replace(chr(0x2019), "'")).split())


def word(text) -> int:
    """How many times is "allowed" in it, when it holds nothing but that and small words? 0: it isn't one."""
    t = _bare(text)
    if not t or not _NO.isdisjoint(in_full(t)) or not _NO.isdisjoint(t.replace("'", "").split()):
        return 0
    rest, n = _ALLOW.subn(" ", t)
    return n if n and not set(rest.split()) - _REST else 0


def quick(*hearings) -> int:
    """The same for all hearings of one piece of speech: one that has the word is enough, a no in any of them is none."""
    for t in hearings:
        t = _bare(t)
        if t and (not _NO.isdisjoint(in_full(t)) or not _NO.isdisjoint(t.replace("'", "").split())):
            return 0
    return max((word(t) for t in hearings), default=0)


_OLD_ASKS = re.compile(r"\b(?:forget|passwords?|passcode|uninstall\w*|format|unsaved|without saving|shut(?:ting)? ?down|restart|sign out of windows|turn (?:the|this|my) (?:pc|computer|laptop) off)\b", re.I)


def lasting(question: str) -> bool:
    """Is this question of an older part about something that nobody can take back?"""
    from . import agent
    return not {"money", "delete"}.isdisjoint(agent.hard_kinds(question, screen=True)) or _OLD_ASKS.search(question) is not None


def old_goes(kind: str, question: str, words: str) -> bool:
    """An older part's own question (tools.Confirm): does it go at once? Not when it, or his order, has anything in it
    that is still asked about."""
    return few() and not lasting(question)


_TWICE = re.compile(rf"(?:^|\s){_ALLOW.pattern}\W+{_ALLOW.pattern}\W*$", re.I)


def ends_twice(text) -> bool:
    """Live words over the PC's own sound: do they end in "allowed, allowed"? A video doesn't say that."""
    return _TWICE.search(_bare(text)) is not None
