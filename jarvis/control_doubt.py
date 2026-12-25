"""Did he order this closing at all, and of several things? (2026-12-22, from the first runs with a
model on this PC.)

World checks WHICH window or tab his words mean; that he wants something closed was taken from the
brain. A weaker brain closed Word for "make it smaller", both windows for "close it" and two lists
for "that list". So here, for every brain alike: words that say nothing of closing, or that speak of
one thing while several would go, are answered with one question. Nothing is refused, and a yes
closes them.
"""
from __future__ import annotations

import re

from . import control_words

# Any way to say that something goes. Wide on purpose: a word too many costs nothing, World still
# checks which one is meant; a word too few costs him one question.
_GOES = re.compile(
    r"\b(?:clos\w*|cloth\w*|clau[sz]e|shut\w*|quit\w*|exit\w*|kill\w*|ends?|bandh?|khat[ua]?m|khatt?am|hata\w*|ud+a|uda\w*|nikal\w*|"
    r"done|finish\w*|over|rid|away|remov\w*|clear\w*|clean\w*|drop\w*|dismiss\w*|bye|gone|leave|lose|"
    r"ditch|dump|toss|bin|trash|scrap|chuck|kick|off|stop\w*|enough|useless|except|keep\w*|bas|bass|"
    r"(?:can|could|should|must|may|to|let (?:it|them|that|this|those|these)) go|(?:get|take) (?:\w+ ){1,4}out|"
    r"(?:dont|don't|do not|no|not|never|nahi|nahin|na) (?:\w+ ){0,3}(?:need\w*|want\w*|use\w*|chaa?hi\w*|zaroora?t\w*|kaam)|"
    r"(?:need\w*|want\w*|chaa?hi\w*|zaroora?t\w*|kaam) (?:\w+ ){0,3}(?:nahi|nahin|na|no more|gone|closed)|"
    r"jaa?ne d\w+|bhaga\w*|saaf|saf|mita\w*|delete\w*|chho?d\w*|chod\w*|rakh\w*|ho ?gay?[aei]|ho ?gy[aei])\b")

# That he speaks of more than one thing.
_MANY = re.compile(
    r"\b(?:all|every\w*|each|both|several|others?|rest|them|these|those|they|two|three|four|five|six|seven|eight|"
    r"nine|ten|[2-9]|\d\d|donn?on?|teeno?n?|tino|cha+ro?n?|paa?ncho?n?|sab\w*|saa?r[aei]|baa?ki\w*|d[ou]o?sre|[ui]n ?ko|"
    r"[ui]nhe\w*|do (?:cheez|tab|window|app|file)\w*|and|aur|plus|also|too|bhi|only|sirf|except|but|apart|"
    r"siv[ao]\w*|chho?d\w*|everything|anything|kuch)\b|[,&+]")
_NO_PLURAL = frozenset("this is was has yes its as us does always please plus news settings docs notes sheets slides "
                       "maps photos files teams".split())


# What the recogniser writes for "close": the same sounds in another word, first in the line (after "please").
_LIKE_CLOSE = re.compile(r"\W*(?:(?:please|jarvis|hey|ok|okay|now|and|then|just|yes|no|can you|could you)\W+)*"
                         r"((?:c|k)l(?:o|oa|ow|au)(?:th|dh)?e?[sz]?e?s?)\W+(?!(?:is|are|were|was|for|on|in|at|from|to)\b)(?=\w)", re.I)


def like_close(words, things=None) -> str:
    """The word that was most likely "close" ("clothes" in "clothes the reddit tab"), "" when there is none. things: the names of
    what is open, each by itself; then all the rest must be one of them ("clothes, show me some on Amazon" isn't)."""
    m = _LIKE_CLOSE.match(str(words or ""))
    if not m or m[1].lower() in ("close", "closes", "clo", "klo"):
        return ""
    if things is not None:
        rest = set(re.findall(r"\w+", str(words)[m.end(1):].lower()))
        mine = [set(re.findall(r"\w+", t.lower())) for t in things]
        if not ("this" in rest <= _TO_IT and rest & {"tab", "window"} or
                any(rest - _TO_IT and rest - _TO_IT <= t and m[1].lower() not in t for t in mine)):
            return ""
    return m[1]


_TO_IT = frozenset("the this tab tabs window app one please jarvis".split())


def _heard(said) -> list[str]:
    return [control_words.roman(h).lower().replace(chr(0x2019), "'")
            for h in (str(said), str(getattr(said, "alt", "") or "")) if h.strip()]


def _several(words: str, titles: list[str]) -> bool:
    """Can these words mean several things: a word for many, a plural, or each by a word of its own?"""
    if _MANY.search(words):
        return True
    said = re.findall(r"\w+", words)
    if any(len(w) > 3 and w.endswith("s") and not w.endswith("ss") and w not in _NO_PLURAL and
           not any(re.search(rf"\b{re.escape(w)}\b", t) for t in titles) for w in said):
        return True                              # "close the notepads"; a title may end in s
    own = [set(re.findall(r"\w+", t)) for t in titles]
    return all(any(w in mine and sum(w in o for o in own) == 1 for w in said if len(w) > 2) for mine in own)


# A short line that takes its verb from the order just before it ("close calculator", then "paint bhi", "and
# this", "no not settings, I meant calculator"). A closed list: any other word in it, and he is asked.
_LINKS = frozenset("""too also as well and aur bhi the a an one ones other others another dusra dusre dusri doosra doosre
doosri wala wale wali this that these those it them both ye yeh wo woh isko usko inko unko isse usse ko ab abhi now then next no
i meant mean matlab please jarvis hey app window tab""".split())
_HERE = frozenset("""other others another dusra dusre dusri doosra doosre doosri this that these those it them both ye yeh wo
woh isko usko inko unko isse usse""".split())
_NOT_X = re.compile(r"\bnot (?:the )?\w+(?: \w+)?(?=\s*[,.;]|\s+(?:but|i)\b)")


def goes_on(said, names: list[str], before: tuple) -> bool:
    """Is it a line without a verb right after an order to close something? before: the words of the last such
    order, as World heard them; the session's words must end with exactly those, or something else came since."""
    texts = tuple(getattr(said, "texts", ()) or ())
    if not before or texts[-len(before):] != tuple(before) or getattr(said, "unsure", False):
        return False
    own = set(re.findall(r"\w+", " ".join(names).lower()))
    for w in _heard(said):
        rest = re.findall(r"\w+", _NOT_X.sub(" ", w))
        if not 0 < len(rest) <= 8 or not set(rest) <= _LINKS | own or not set(rest) & (own - _LINKS | _HERE):
            return False
    return True


# "Haan, band karo": a yes to "Close Paint?" in the words of the question itself.
_AGREES = re.compile(r"(?:(?:yes|yeah|yep|sure|ok|okay|haan|han|ji|please|jarvis) )*(?:close|shut|band)"
                     r"(?: (?:it|this|that|them|both|isko|usko|ise|use|inko|unko|down|kar|karo|kardo|do|de|dena|please))*|"
                     r"(?:(?:yes|yeah|haan|han|ji|ok|okay) )*(?:it|this|that|isko|usko|ise|use) band(?: (?:kar|karo|kardo|do|de|dena))*")


def agrees(said, alt: str = "") -> bool:
    """Every hearing of it says so, and says nothing else."""
    got = [" ".join(re.findall(r"\w+", control_words.roman(h).lower())) for h in (str(said), str(alt or "")) if h.strip()]
    return bool(got) and all(_AGREES.fullmatch(w) for w in got)


def closing(said, names: list[str], before: tuple = ()) -> bool:
    """Is there a doubt that he ordered to close these? names: app or site and title of each. before: see
    `goes_on`. His answer to a question of Jarvis is not judged here: it counts together with that question."""
    if str(getattr(said, "asked", "") or "") or getattr(said, "goes_on", False):
        return False
    words = _heard(said)
    if not words:
        return False
    if not any(_GOES.search(w) for w in words) and not goes_on(said, names, before):
        return True
    low = [n.lower() for n in names]
    return len(names) > 1 and not any(_several(w, low) for w in words)


# He speaks of all there is, or of what is left: then no single thing has to be named.
_ALL = re.compile(r"\b(?:all|every\w*|each|sab\w*|saa?r[aei]|kuch|others?|rest|baa?ki\w*|d[ou]o?sr[aei]|except|but|"
                  r"only|sirf|keep\w*|leave|apart|siv[ao]\w*|chho?d\w*|rakh\w*)\b")

# He points instead of naming.
_POINTS = re.compile(r"\b(?:it|this|that|these|those|them|they|both|two|three|four|five|donn?on?|teeno?n?|tino|cha+ro?n?|"
                     r"[ui]n ?(?:ko|dono\w*|teeno\w*|sab)|[ui]nhe\w*|is ?ko|us ?ko|ise|use|ye|yeh|yah|wo|woh|voh|vo|isse|usse)\b")


def points_at(words: str) -> bool:
    """Is there an "it", "this one", "those" in his words?"""
    return _POINTS.search(words) is not None


def points(said, places) -> bool:
    """Does he point ("show me that one", "the last of them", "the other") and name nothing? What came to
    the front for that is what he saw and meant from then on."""
    return any(_POINTS.search(w) or places(" ".join(re.findall(r"\w+", w))) or
               re.search(r"\b(?:others?|next|previous|d[ou]o?sr[aei]|agl[aei]|pichl[aei]|beech|middle)\b", w) for w in _heard(said))


def picked(said, things: list, named, places, here) -> list:
    """Those of his things that the brain picked and he never spoke of. "Close these two" points at what was
    dealt with last, and that may be a window the brain itself had taken wrongly. named(x, words): do
    these words say its app, site or title? places(words): "the second", "the left one", which World
    checks against the row he saw. here: the ids that were in front as he spoke, which "this"
    and "both" may well mean without a name."""
    if str(getattr(said, "asked", "") or "") or getattr(said, "goes_on", False):
        return []
    now = _heard(said)
    if not any(_POINTS.search(w) for w in now) or any(_ALL.search(w) or places(" ".join(re.findall(r"\w+", w))) for w in now):
        return []
    spoken = [*now, *(control_words.roman(t).lower() for t in getattr(said, "texts", ()) or ())]
    plain = [" ".join(re.findall(r"\w+", w)) for w in spoken]
    return [x for x in things if x.id not in here and not any(named(x, w) for w in plain)]
