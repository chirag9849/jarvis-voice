"""Control mode's hands: does an "allowed" inside the order name this step, and which conversation
does "open Rohan" mean?

control_allow.ahead_counts decides whether such an "allowed" counts, and only for a step that has
targets. So a step gets them here only when his order names its button, or the thing it acts on as
the live screen has it, and exactly one thing fits. Whatever else he names must be there too:
"call Rohan" gives nothing while another chat is open. Pure: words in, names out.
"""
from __future__ import annotations

import re

from .control_allow import _ORDER, _words
from .control_order import sends_off

_PRESS = r"(?:press|click|tap|hit|push|choose|select|tick|untick|dab\w+)"
_VERBS = [(k, re.compile(rf"\b(?:{p})\b", re.I)) for k, p in (
    ("video", r"video"), ("call", r"call|ring|dial|phone"), ("join", r"join"),
    ("uninstall", r"uninstall"), ("install", r"install"), ("restart", r"restart|reboot"),
    ("off", r"shut ?down|power off|turn off"), ("reset", r"reset"),
    ("accept", r"accept|agree|consent"), ("unsubscribe", r"unsubscribe"),
    ("subscribe", r"subscribe"), ("unblock", r"unblock"), ("block", r"block"),
    ("report", r"report"), ("invite", r"invite"), ("share", r"share"),
    ("publish", r"publish"), ("post", r"post"), ("submit", r"submit"), ("leave", r"leave"))]
# Words of an order that name nothing.
_FILL = frozenset("""a an the form
this that these it its to of in on at for from with by into my me i
you your him her them his then and or now please just go ahead do can could would will want jarvis
hey okay so up over out allow allowed press click tap hit push choose select tick button option
link page site website web window app application program tab screen open here there first next
also start begin find look search get make sure one turn switch off enable disable set change pc
computer laptop system machine channel video group contact chat message conversation karo kar
dabao dabana dijiye kijiye khol kholo ko ka ki ke pe par se mein is hai""".split())
_WEAK = frozenset("""ok okay yes no go next continue proceed done finish complete confirm it all
open close back more start send post save""".split())
_NOT = re.compile(r"\b(?:don'?t|do not|never|not|without|mat|nahin?|instead of|except|but)\b", re.I)
_POINTS = re.compile(r"\b(?:it|its|him|her|them|there|usko|use|isko|unko)\b", re.I)
_CLAUSE = re.compile(r"[.;:!?\n,]+|\b(?:and|then|aur|phir)\b", re.I)
_BADGE = re.compile(r"^(?:\W|\d|unread|pinned|muted|new|messages?|chats?)+\b", re.I)
_REST = re.compile(r"\b(?:pay|buy|share|send|delete|remove|transfer|install|allow|grant|post|"
                   r"publish|upgrade|trial|order|invite|contacts?|public|everyone|all)\b", re.I)
_TELLS = re.compile(r"\b(?:tell|write|message|send|e?mail|type|say|ask|comment|post|reply|text|"
                    r"answer|bol\w*|likh\w*|bhej\w*)\b", re.I)
TERMS = ("terms", "conditions", "agreement", "licence", "license", "policy")
_VERSION = re.compile(r"v?\d\w*|x64|x86|win\d*|windows|setup|install\w*|amd64|arm64|latest|"
                      r"portable|user|exe|msi", re.I)
_STARTS = re.compile(r"\b(?:open|run|start|launch|install|kho+l\w*|chala\w*)\b", re.I)
_DELETES = re.compile(r"\b(?:delete|remove|trash|bin|recycle|throw|get rid|hata\w*|mita\w*)\b",
                      re.I)


def _doing(text: str) -> set:
    return {k for k, p in _VERBS if p.search(text)}


def first_part(label: str) -> str:
    """A label up to its first comma, number or line, without what a list puts in front
    ("2 unread messages Rohan, 10:32" is "Rohan")."""
    t = _BADGE.sub("", str(label or "")).strip() or str(label or "")
    return re.split(r"[,;|\n]|:\s|\s-\s|\s\d", t)[0].strip()


def aim(said, label: str, around=(), others=(), whole: bool = False, press: bool = False,
        dictates: bool = False, thing=()) -> dict | None:
    """Step's targets and among when his order names this button; None: it doesn't, or it isn't
    clear. around: the names of what the button stands in and acts on (title, site, row, person):
    whatever else he names must be there. others: the labels of the other buttons. whole: the
    whole order counts, not only its part about the button. press: only "press <label>".
    dictates: he has something written, so a word may belong to that text.
    thing: what it acts on, when he may name that and not the label ("accept the terms")."""
    order = str(said)
    name, mine = first_part(label), _words(first_part(label))
    if not mine or not getattr(said, "allowed", False) or getattr(said, "unsure", False):
        return None
    clauses = [c for c in _CLAUSE.split(order) if c and _words(c) and _words(c) != ["allowed"]]
    if set(mine) <= set(_words(order)) and not any(set(mine) <= set(_words(c)) for c in clauses):
        clauses = [order]                        # "Terms and conditions"
    for c in clauses:
        his = _words(c)
        if _NOT.search(c) and not _NOT.search(name):
            continue
        hit = [w for w in mine if w in his]
        doing, wants = _doing(name), _doing(c)
        same = doing and doing <= wants
        if doing and wants & {"call", "video"} and doing & {"call", "video"} and \
                ("video" in doing) != ("video" in wants):
            continue
        explicit = re.search(rf"\b{_PRESS}\b(?:\W+(?:on|the|that|this))*\W+" +
                             r"\W+".join(map(re.escape, mine)) + r"\b", " ".join(his), re.I)
        explicit = explicit or sends_off(label, c)
        if (press or set(mine) <= _WEAK) and not explicit:
            continue
        begins = next((w for w in his if w not in _FILL or w in ("call", "video")), "")
        if dictates and not explicit and not (any(
                k in doing and p.fullmatch(begins) for k, p in _VERBS) and not _TELLS.search(
                    order[:order.index(c)])):
            continue                             # it may be a word of what he dictates
        rest = [w for w in mine if w not in his]
        if rest and not sends_off(label, c) and (not same and (not hit or mine[0] not in hit) or len(rest) > 4 or
                     _REST.search(" ".join(rest))):
            continue
        left = set() if sends_off(label, c) else set(       # "it" is the form then
            _words(order if whole or _POINTS.search(c) else c)) - set(mine) - _FILL - \
            {w for k, p in _VERBS if k in doing for w in _words(order) if p.fullmatch(w)}
        known = {w for a in (*around, *thing) for w in _words(a)}
        if left - known:
            continue                             # he names something that isn't here
        said_of = [w for w in hit if w not in _ORDER]
        if explicit and not said_of:
            said_of = mine                       # "press Delete", "press Allow": the button itself
        out: list = [" ".join(said_of)] if said_of else []
        for a in around:                         # and what it acts on, as far as he named it
            part = " ".join(w for w in dict.fromkeys(_words(a)) if w in left and w not in _ORDER)
            if part:
                out.append(part)
        if not said_of:
            out += [tuple(thing)] if left & {w for a in thing for w in _words(a)} else []
        if not out or {"allow", "allowed"} & set(mine) and not explicit:
            continue
        twins = [o for o in others if _twin(mine, hit, doing, "video" in wants, o)]
        if twins:
            continue
        return {"targets": tuple(dict.fromkeys(out)), "button": name}
    return None


def _twin(mine: list, hit: list, doing: set, video: bool, other: str) -> bool:
    """Would the same words fit this other button too?"""
    theirs, does = _words(first_part(other)), _doing(first_part(other))
    if not theirs or "call" in doing and ("video" in does) != video:
        return False
    if hit:
        return set(hit) <= set(theirs)
    return bool(doing) and doing <= does


def greeting_off(text: str, names, said) -> str:
    """The text without the name its own greeting has ("Hi Riya, ..."), when his order names
    her as the one it goes to ("mail Riya that ..."): then her name there says nothing new."""
    m = re.match(r"\W*(?:hi+|hello|hey+|dear|namaste|good (?:morning|afternoon|evening))\b",
                 text, re.I)
    if not m:
        return text
    his, mine = _words(said), {w for n in names for w in _words(n)}
    to: set = set()
    for i, w in enumerate(his):
        if re.fullmatch(r"to|tell|mail|e?mail|message|msg|text|ask|ping|whatsapp|write|send|"
                        r"answer|reply", w):
            for x in his[i + 1:]:
                if x not in mine and x not in ("and", "my", "to", "aur"):
                    break
                to.add(x)
        elif w == "ko":
            for x in reversed(his[:i]):
                if x not in mine and x != "aur":
                    break
                to.add(x)
    if re.search(rf"\b(?:hi+|hello|hey+|dear|namaste|morning|afternoon|evening) "
                 rf"(?:{'|'.join(map(re.escape, mine)) or '-'})\b", " ".join(his)):
        return text                              # he dictated the greeting himself
    head, rest = text[:m.end()], text[m.end():]
    while (n := re.match(r"\W*([^\W_]+)", rest)) and set(_words(n[1])) <= (mine & to) | {"and"}:
        rest = rest[n.end():]
    return head + rest


# ---- which conversation -----------------------------------------------------------------------

_OPEN = re.compile(r"\b(?:open|kho+l\w*|show|go to|switch to|bring up|read|see|check|jump to|"
                   rf"{_PRESS})\b", re.I)


def meant(label: str, his: str) -> frozenset:
    """The words of this conversation's name that he said, when he asks to open one."""
    if not _OPEN.search(his):
        return frozenset()
    return frozenset(w for w in _words(first_part(label)) if len(w) > 1 and w not in _FILL and
                     w not in _WEAK and w not in ("show", "read", "see", "check", "chats",
                                                  "messages", "unread")) & frozenset(_words(his))


def said_of(label: str, said) -> frozenset:
    """The words of this row's name that he said."""
    return frozenset(w for w in _words(first_part(label)) if w not in _FILL) & \
        frozenset(_words(said))


def fitting(words: frozenset, names) -> list[str]:
    """The names, each once, that have all these words as whole words."""
    return list(dict.fromkeys(
        p for p in map(first_part, names) if words and words <= set(_words(p))))


def programs(said, files, beside) -> dict | None:
    """Starting these programs, when he names each: "install VLC" for "vlc-3.0.20-win64.exe"."""
    if not getattr(said, "allowed", False) or not _STARTS.search(str(said)) or \
            _NOT.search(str(said)):
        return None
    out = []
    for f in files:
        stem = re.sub(r"\.\w{2,5}$", "", re.split(r"[\\/]", f)[-1])
        short = " ".join(w for w in _words(stem) if not _VERSION.fullmatch(w))
        out.append(tuple(dict.fromkeys(x for x in (stem, short) if x)))
    mine = {re.split(r"[\\/]", f)[-1].lower() for f in files}
    return {"targets": tuple(out), "among": tuple(
        f"{b}." for b in beside if b.lower() not in mine and
        b.lower() not in {re.sub(r"\.\w{2,5}$", "", m) for m in mine})}


def deleted(said, things, beside) -> dict | None:
    """Deleting these rows or files (never for good), when he names each and only it fits."""
    if not getattr(said, "allowed", False) or not things or not _DELETES.search(str(said)) or \
            _NOT.search(str(said)):
        return None
    his, out = set(_words(said)), []
    for t in things:
        name = re.sub(r"\.\w{2,5}$", "", first_part(re.split(r"[\\/]", t)[-1]))
        say = [w for w in _words(name) if w in his and w not in _FILL | _ORDER]
        others = fitting(frozenset(say), beside)
        if not say or len(others) > 1 or not others and set(_words(name)) - set(say):
            return None
        out.append(" ".join(say))
    return {"targets": tuple(out)}
