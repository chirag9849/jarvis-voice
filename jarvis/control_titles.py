"""Control mode: does a step carry the title of a window or a tab that he didn't point at?

Claude sees the titles of all that is open, so nothing has to be read for one to leave the PC: a
chat's name in an address, a search with the name of a document. A title belongs to him only when
his words point at it: "search this" for what is in front, or a word of the title, its app or its
site for any other.

Pure but for World.snapshot(). It only answers; the question is control_brain's."""
from __future__ import annotations

import logging
import re
from urllib.parse import unquote_plus

log = logging.getLogger("jarvis")

_SMALL = frozenset("""the and for with from this that your you are was not but all new home page tab
window inbox chat chats untitled document www com org net html http https google search brave chrome
edge firefox explorer microsoft visual studio code file files""".split())
# He means what is in front of him.
_POINTS = re.compile(
    r"\b(?:this|that|these|those|it|its|here|current|same|yeh?|ye|ise|isko|isse|iska|iski|iske|is|"
    r"usko|wahi|yahi|yahan|front|open now|(?:i'?m|i am|i was|we'?re|been) \w+ing|"
    r"the (?:page|video|song|article|movie|film|show|episode|site|product|item|post|title|document|"
    r"mail|email|chat|person|place|company|book|news|match|game|topic))\b|"
    r"\u092f\u0939|\u0907\u0938|\u092f\u0947", re.I)
_OTHERS = re.compile(r"\b(?:other|last|previous|next|first|second|third|left|right|both|all|open|"
                     r"every|which)\b.{0,20}\b(?:tabs?|windows?|pages?|screens?|monitors?)\b",
                     re.I)


def _words(text) -> list[str]:
    text = unquote_plus(str(text or "")).lower().replace("_", " ")
    return [w for w in re.findall(r"[^\W_]+", text) if len(w) > 2 or w.isdigit()]


def _same(a: str, b: str) -> bool:
    return a == b or min(len(a), len(b)) >= 4 and (a.startswith(b) or b.startswith(a))


def in_a_title(text: str, his, front: tuple = (), others=(), address: bool = False,
               now=None) -> bool:
    """text: what would leave the PC; his: all he said, now: the running order (else the last of
    them); front, others: (title, app or site) of
    what is in front and of the rest. Two words of a title in an address, three in a search, or
    all the title has."""
    said = [w for t in his for w in _words(t)]
    order = " ".join(str(t or "") for t in (now if now is not None else list(his)[-1:]))
    has = {w for w in _words(text) if w not in _SMALL and not any(_same(w, s) for s in said)}
    if len(has) < 2:
        return False
    for i, (title, place) in enumerate([front or ("", ""), *others]):
        where = _words(place)
        core = {w for w in _words(title) if w not in _SMALL and w not in where}
        new = has & core
        if len(new) < 2 or not address and len(new) < 3 and new != core:
            continue
        if i == 0 and _POINTS.search(order) or _OTHERS.search(order) or any(
                _same(w, s) for w in core | {w for w in where if w not in _SMALL} for s in said):
            continue
        return True
    return False


def leaves(name: str, args: dict) -> bool:
    """Opening a file, a window or a program sends nothing out; opening an address does."""
    return name != "open" or any(
        i.get("kind") == "address" or re.search(r"[/?]", str(i.get("name") or ""))
        for i in args.get("items") or () if isinstance(i, dict))


def carried(world, text: str, his, address: bool = False) -> bool:
    """in_a_title, with the titles that are open now."""
    try:
        s = world.snapshot()
        at, seen = s.looking_at(), []
        for x in [*s.windows, *s.tabs]:
            place = getattr(x, "site", "") or getattr(x, "app", "") or getattr(x, "exe", "")
            seen.append((x.id, str(x.title or ""), str(place)))
        here = s.get(at)
        near = {at, getattr(here, "window", "")}     # the browser's own window has the tab's title
    except Exception:
        log.debug("control mode: which titles are open?", exc_info=True)
        return False
    front = next(((t, p) for i, t, p in seen if i == at), ("", ""))
    return in_a_title(text, his, front, [(t, p) for i, t, p in seen if i not in near], address,
                      list(his)[-3:])                # the order, as heard twice, and its request
