"""Control mode: does he want his work saved, or not (22 Dec 2026, after the sixth review)? Pure rules.

`wish` answers "save" (said outright, and nothing in his words is against it), "lose" (he says that it need not
be), "unsure" (both, a doubt, a question, or two hearings that differ) or "" (he says nothing about it).

A no or a doubt beside "save", before it or after it, in either language, is never a yes to save: his old file
would be written over. It is no "allowed" to drop unsaved work either: that question still has to be answered."""
from __future__ import annotations

import re

from .control_words import in_full, roman


def _set(words: str) -> frozenset:
    return frozenset(words.split())


_SAVE = re.compile(r"(?:sav(?:e|es|ed|ing)|sev|seve?|bacha\w*|sambhal\w*|surakshit)$")
_KEEP = _set("keep keeping rakh rakho rakhna rakhlo rakhe")          # the changes, not the window
_CHANGES = _set("changes change edits edit badlav work kaam")
_LOSE = _set("discard discarded discarding lose losing unsaved")
_NO = _set("""no not nope nah never nahi nahin nai naa na mat without bina bagair baghair neither nor nothing none hardly
rather instead skip skipping forget leave rehne rahane rahne chhod chhodo chhoda chod chodo bother stop cancel useless pointless point waste""")
_DOUBT = _set("""maybe perhaps possibly shayad sayad whether if agar pata unsure either later baad kya why kyu kyun kyon question or ya""")
_ASKS = re.compile(r"^(?:do|does|did|is|are|was|has|have|can|could|will|would|may|shall|should) (?:i|we|it|this|that|you)\b")
_CAN_YOU = re.compile(r"^(?:can|could|will|would) you\b")
# After a verb "na" only presses him: "save kar na", "save karo na" is a yes.
_PLEASE_NA = re.compile(r"\b(kar\w*|do|de|lo|le|save|sev) na\b(?! (?:kar|ho))")
_PARTS = re.compile(r"[,.;:!?\n]+|\b(?:and|but|then|so|aur|phir|fir|lekin|magar)\b", re.I)
# In a part with nothing but these, a no is about what was asked, not about saving.
_LITTLE = _set("""yes yeah ok okay haan han ji please it that this them do i you the my is hai ko karo kar jarvis hey allowed allow""")


# "Don't close it without saving", "bina save kiye band mat karna": two noes, and he wants it saved.
_NOT_WITHOUT = re.compile(r"\b(?:do not|never) (?:close|quit|exit|leave|shut|end|kill) (?:\w+ ){0,3}(?:without|before|until|unless)\b|"
                          r"\b(?:bina|bagair|baghair)\b.*\b(?:band|close|exit|quit)\w* (?:mat|na)\b|\b(?:band|close|exit|quit) (?:mat|na) \w+ (?:bina|bagair|baghair)\b")


def _part(words: list[str]) -> str:
    t = _PLEASE_NA.sub(r"\1", " ".join(words))
    t = re.sub(r"\bdo not (?:close|quit|exit|lose|forget to|delete|shut)\b", " ", t)       # "don't lose it"
    ws = t.split()
    if any(_SAVE.match(w) for w in ws) and _NOT_WITHOUT.search(" ".join(words)) and not (_DOUBT - {"without"}) & set(ws):
        return "save"
    about = any(_SAVE.match(w) for w in ws) or bool(_KEEP & set(ws) and _CHANGES & set(ws))
    if not about:
        return "lose" if _LOSE & set(ws) else ""
    against = bool((_NO | _LOSE) & set(ws))
    doubt = bool(_DOUBT & set(ws)) or bool(_ASKS.match(t) and not _CAN_YOU.match(t))
    if doubt:
        return "unsure"
    if against and re.match(r"(?:no|nope|nah|nahi|nahin) (?:save|keep|sev)\b", t) and \
            not (_NO | _LOSE) & set(ws[1:]):
        return "unsure"                          # "no save it": "no, save it" or "no saving"
    return "lose" if against else "save"


def _one(text) -> str:
    """One hearing."""
    parts = [p for p in (in_full(x) for x in _PARTS.split(roman(text).replace(chr(0x2019), "'"))) if p]
    got = [_part(p) for p in parts]
    said = {g for g in got if g}
    if not said:
        return ""
    if len(said) > 1:
        return "unsure"
    one = said.pop()
    last = max(i for i, g in enumerate(got) if g)
    if one == "save" and any((_NO | _DOUBT) & set(p) and set(p) <= _NO | _DOUBT | _LITTLE for p in parts[last + 1:]):
        return "unsure"                          # "save it, no"
    return one


def wish(said) -> str:
    """What he says now counts before what he said earlier in the same request."""
    for hearings in ((str(said), getattr(said, "alt", "") or ""), (getattr(said, "request", "") or "",)):
        got = {w for w in map(_one, hearings) if w}
        if got:
            return got.pop() if len(got) == 1 else "unsure"
    return ""


def without(text) -> str:
    """His words without the part that says it need not be saved: what is left may hold his "allowed"."""
    out = []
    for p in _PARTS.split(roman(text).replace(chr(0x2019), "'")):
        ws = in_full(p)
        if _part(ws) == "lose":
            ws = [w for w in ws if not (_SAVE.match(w) or w in _NO or w in _LOSE or w in _CHANGES or w in _FOR_IT)]
        out += ws
    return " ".join(out)


# The whole of "don't save it", in the words of either language, and nothing more.
_ONLY_LOSE = re.compile(
    r"(?<!\w)(?:(?:do )?not (?:save|sev)|without (?:saving|save)|no saving|discard|lose|(?:bina|bagair|baghair) (?:save|sev)(?: (?:kiye|kiya|kie|kare|karke|kar))?|"
    r"(?:save|sev) (?:mat|nahi|nahin|na) (?:kar|karo|karna|kardo)|mat (?:save|sev) (?:kar|karo|karna))"
    r"(?: (?:it|them|this|that|isko|usko|(?:the |my |any |all )*(?:changes|edits)))?(?= |$)")


def beside(text) -> str | None:
    """What he says next to "don't save", as it is: "i will do it" is no order to close. None: he doesn't say that."""
    said = " ".join(in_full(text))
    rest = _ONLY_LOSE.sub(" ", said)
    return None if rest == said else " ".join(rest.split())


_FOR_IT = _set("""need needed needs want do does will would i you to it them the any my is am are there for of with about worry care press click tap
hit choose just karne karna karane kiye kiya kie kare kar karo ki ka ko hai zaroorat zarurat jarurat zaroori anything these this that keep""")
