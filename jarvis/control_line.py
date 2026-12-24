"""Control mode: the whole line he says before money goes or something is deleted for good
(owner's messages 334 and 335, 22 Dec 2026).

One word is too little to know his voice by, so the box asks for a line that is made from the step
that waits: "allowed, pay 500 to Ramesh", "allowed, delete tax 2024 for good". `phrase` makes it,
`heard` says whether it was said: "allowed", every number of it and no other one, in any form
("five hundred", "paanch sau", "1.5 lakh"), and the name, where a small hearing slip is fine. Page
text can only make the line longer or odder, never leave an amount out. No Windows, no log.
"""
from __future__ import annotations

import re
from collections import Counter
from dataclasses import dataclass
from pathlib import PureWindowsPath

from . import agent, soundalike
from .control_kinds import amounts
from .control_parts import Step
from .control_said import numbers, tokens
from .control_words import refused, roman, site_words

NAME_WORDS = 2               # of a payee or a place
FILE_WORDS = 3
ALIKE = 0.78                 # soundalike.score of a name: ramish / Ramesh 0.91, rakesh 0.76

_LEAD = r"(?:yes|yeah|yep|ok|okay|haan|han|ji|hey|jarvis|please|sure)"
_START = re.compile(rf"^(?:{_LEAD} )*{agent._ALLOW}(?: (?:and )?{agent._ALLOW}){{0,2}}(?: (?P<rest>.*))?$")
_END = re.compile(rf"^(?P<rest>.*\S)(?: (?:and )?{agent._ALLOW}){{1,3}}$")
_ABOUT = re.compile(r"\b(?:is|are|was|be|say|says|said|if)$")         # "... is allowed": talk
_SMALL = frozenset("""yes yeah yep ok okay haan han ji hey jarvis please sure it that this them go
ahead do now just and the a an to for of in on at with my his her their is by ko karo kar
""".split())
# Ways to say an amount that control_said doesn't read: then nobody knows how much he meant.
_PARTS = frozenset("""half quarter aadha adha aadhe aadhi pauna paune pauni sava sawa savaa double
triple dozen times percent point minus negative""".split())
_MONEY = (("rupees", r"\u20b9|\brs\b|\binr\b|\brupees?\b|\brupa(?:ye|iye|ya|iya)\b"),
          ("dollars", r"\$|\busd\b|\bdollars?\b"), ("euros", r"\u20ac|\beur\b|\beuros?\b"),
          ("pounds", r"\u00a3|\bgbp\b|\bpounds?\b"), ("dirhams", r"\baed\b|\bdirhams?\b"))
_CENTS = {"paise", "paisa", "cents", "cent", "pence"}
_FIRM = frozenset("pvt private ltd limited llp inc co company the mr mrs ms dr shri smt".split())


@dataclass(frozen=True)
class Phrase:
    text: str                    # what he says after "allowed, "
    nums: tuple = ()             # its numbers, in this order
    words: tuple = ()            # the words that must be in it
    site: str = ""               # the site's name, which is said as a whole
    money: frozenset = frozenset()       # the currencies on the page


def _plain(text) -> str:
    t = roman(text).lower().replace(chr(0x2019), "'")
    t = re.sub(r"(?<=\d),(?=\d)", "", t)
    return " ".join(re.sub(r"[^\w' ]+", " ", t).split())


def _money(text) -> frozenset:
    t = re.sub(r"(?<=[a-z])(?=\d)|(?<=\d)(?=[a-z])", " ", str(text or "").lower())
    return frozenset(k for k, p in _MONEY if re.search(p, t))


# ---- his numbers -------------------------------------------------------------------------------

def _said(text) -> tuple[set[tuple], Counter]:
    """Every way to read the numbers in it, and the parts of an amount that were left unread."""
    t = re.sub(r"(?i)\b(rs|inr|usd|aed)\.?(?=\d)", r"\1 ", str(text or ""))
    # "do" is 2, and "give": "paanch sau rupaye do", "bhej do".
    t = re.sub(r"(?i)\b(de|kar|bhej|rupaye|rupees|rupaiye|rs)\.? do\b", r"\1", t)
    ts = tokens(t)
    at, ways, inside = numbers(ts), set(), set()
    odd = Counter(re.findall(r"\d\s*[%*/](?!-)|\dx\d|\d(?:st|nd|rd|th)\b", t.lower()))

    def go(i: int, got: tuple) -> None:
        if len(ways) > 50:
            return
        if i >= len(ts):
            ways.add(tuple(v for v, _ in got))
            return
        for end, v in at.get(i, ()):
            inside.update(range(i, end))
            if end < len(ts) and ts[end] in _CENTS:
                before = [x for x in ts[got[-1][1]:i] if x not in ("and", "aur")] if got else []
                if len(before) == 1 and _money(before[0]) and 0 < v < 100:
                    go(end + 1, (*got[:-1], (got[-1][0] + v / 100, end + 1)))
                else:
                    go(end + 1, (*got, (v / 100, end + 1)))
            else:
                go(end, (*got, (v, end)))
        if i not in at:
            go(i + 1, got)
    go(0, ())
    odd.update(w for i, w in enumerate(ts) if w in _PARTS and i not in inside)
    return ways, odd


def _value(text: str) -> float | None:
    ways, _ = _said(text)
    one = next(iter(ways), ())
    return one[0] if len(ways) == 1 and len(one) == 1 else None


# ---- the line ----------------------------------------------------------------------------------

def _name(text: str, most: int) -> str:
    """As much of a name as he can say: its first words, and a short number among them."""
    t = re.sub(r"(?<=[a-z])(?=[A-Z])|[_\W]+", " ", roman(str(text or "").split("@")[0]))
    out: list[str] = []
    for w in t.split():
        if len(out) == most or out and w.lower() in _FIRM:
            break
        if w.isdigit() and len(w) <= 4 or w.isalpha() and len(w) > 1 and w.lower() not in _FIRM:
            out.append(w)
    return " ".join(out)


def _place(text: str) -> str:
    """The site or the app, as he can say it."""
    return " ".join(site_words(text)) or _name(text, NAME_WORDS)


def _quoted(text: str) -> list[str]:
    return re.findall(r'"([^"]*)"', text)


def _made(before: str, name: str, after: str = "", nums=(), money=frozenset(), site: str = "") -> Phrase:
    """name: what must be heard as well, its numbers too. site: the address it stands for."""
    text = " ".join(x for x in (before, name, after) if x)
    ways, _ = _said(text)                        # as his own words are read
    at = site_words(site)
    ws = _plain(name).split()
    if at and ws[-len(at):] == _plain(" ".join(at)).split():
        ws = ws[:-len(at)]                       # heard as a whole (_has_site)
    return Phrase(text, next(iter(ways)) if len(ways) == 1 else tuple(nums),
                  tuple(w for w in ws if not w.isdigit() and w not in _SMALL), " ".join(at), money)


def _files(names: list[str], more: int = 0) -> Phrase:
    n = len(names) + more
    if n != 1:
        return _made(f"delete {n}", "files", "for good")
    stem = re.sub(r"\.[A-Za-z]\w{0,4}$", "", names[0])
    return _made("delete", _name(stem, FILE_WORDS) or "the file", "for good")


def _button(line: str) -> Phrase:
    """'Press "Delete forever" on Gmail, at "Old invoice"': the button and what it is about."""
    m = re.match(r'(?:Press )?"(?P<name>[^"]*)"(?: (?P<how>on|in) (?P<place>[^,:"]*))?(?P<rest>.*)$', line)
    if m is None:
        return _made("", _name(line, 4) or "go on")
    label = _name(m["name"], FILE_WORDS) or "press the button"
    about = [n for n in (_name(q, FILE_WORDS) for q in _quoted(m["rest"])) if n]
    if about:
        return _made("", f"{label} {about[-1]}")
    place = _place(m["place"])
    return _made("", f"{label} {m['how']} {place}" if place else label, site=m["place"])


_PAYS = re.compile(r"^.*: [^\"]*?\d[^\"]*? to (?P<who>.+)$", re.S)
_FILL = re.compile(r'^Fill in on (?P<place>[^:"]*): (?P<rest>.*)$', re.S)


def phrase(step: Step) -> Phrase:
    """What he is asked to say for this step."""
    line = " ".join(str(step.line or "").split())
    if step.say:
        return _made("", step.say)
    if step.files:
        return _files([PureWindowsPath(p).name for p in step.files])
    if not step.money:
        names = _quoted(line) if line.startswith("Delete for good") else []
        more = re.search(r" and (\d+) more$", line)
        return _files(names, int(more[1]) if more else 0) if names else _button(line)
    m = _FILL.match(line)
    if m:
        got = [(k.strip().lower(), v) for k, v in re.findall(r'([^:;"]+): "([^"]*)"', m["rest"])]
        much = [v for k, v in got if re.search(r"amount|how much|price|total", k)]
        who = [v for k, v in got if re.search(r"payee|name|beneficiary|recipient|\bto\b", k)]
        place = _place(m["place"])
        if much and all(_value(v) is not None for v in much):
            name = _name(who[0], NAME_WORDS) if who else ""
            return _made(f"fill in {' or '.join(much)} {'for' if name else 'on'}", name or place, "",
                         [_value(v) for v in much], _money(m["rest"]), "" if name else m["place"])
        return _made("", f"fill in the form on {place}")
    texts, nums = [], []
    for a in amounts([line]):                    # also one that stands in a button's name
        v = _value(a)
        if v is not None and v not in nums:
            nums.append(v)
            texts.append(re.sub(r"[^\d.,]+", "", a).strip(".,"))
    if not nums:
        return _button(line)
    money, m = _money(" ".join(amounts([line]))), _PAYS.match(line)
    much = " or ".join(texts)
    if len(money) == 1 and "rupees" not in money:
        much += f" {next(iter(money))}"
    who = _name(m["who"], NAME_WORDS) if m and not line.endswith("I can't read to whom") else ""
    if who:
        return _made(f"pay {much} to", who, "", nums, money)
    m = re.search(r'" (on|in) ([^,:"]*)', line)
    place = _place(m[2]) if m else ""
    return _made(f"pay {much}{f' {m[1]}' if place else ''}", place, "", nums, money, m[2] if m else "")


# ---- what he said ------------------------------------------------------------------------------

def _alike(want: str, got: str) -> bool:
    if soundalike.same_spelling(want, got):
        return True
    a, b = sorted((want, got.replace(" ", "").replace("'", "")), key=len)
    if len(a) >= 3 and b.startswith(a) and b[len(a):] in ("s", "es", "d", "ed"):
        return True
    return bool(soundalike.code(want)) and soundalike.code(want) == soundalike.code(got) and \
        soundalike.score(want, got) >= ALIKE


def _has(words: tuple, text: str) -> bool:
    """Is every word of the name in it, each as one to four words he said, or all as one?"""
    said = text.split()
    runs = [" ".join(said[i:i + n]) for n in range(1, 5) for i in range(len(said) - n + 1)]
    whole = " ".join(words)
    return any(_alike(whole, r) for r in runs) or all(any(_alike(w, r) for r in runs) for w in words)


def _has_site(site: str, text: str) -> bool:
    """Is it the name of this site, whole, that he said? The word that pays is no part of it ("pay ... on
    myntra" is not myntra-pay), nor is a name it only begins with, or that of another site he knows."""
    from .labels import SITE_NAMES
    said = re.sub(r"\bpay\b", " ", re.sub(r"\bdot (?:com|in)\b", " ", text), count=1).split()
    runs = {" ".join(said[i:i + n]) for n in range(1, 5) for i in range(len(said) - n + 1)}
    whole = site.replace(" ", "")
    if any(r.replace(" ", "") == whole for r in runs):
        return True
    return any(_alike(site, r) and not whole.startswith(r.replace(" ", "")) and r.replace(" ", "") not in SITE_NAMES
               for r in runs if r.split()[0] not in _SMALL and r.split()[-1] not in _SMALL)


def outside(text: str, line: str, slips: bool = False) -> list[str]:
    """What he said that the line doesn't say: a name, a number, a thing or a verb. slips: a small
    hearing slip of one of its words is that word (and its numbers were held against it before)."""
    ts, known = tokens(text), _plain(line).split()
    same = _alike if slips else soundalike.same_spelling
    values = {v for got in numbers(tokens(line)).values() for _, v in got}
    counted: set = set()
    for i, got in numbers(ts).items():
        for end, v in got:
            if slips or v in values:
                counted.update(range(i, end))
    ws = [w for i, t in enumerate(ts) if i not in counted for w in _plain(t).split()]
    ok: set = set()
    for n in range(1, 5):                        # "ram esh", "what's app"
        for i in range(len(ws) - n + 1):
            one = " ".join(ws[i:i + n])
            if any(same(k, one) or k == one.replace(" ", "") for k in known) or n == 1 and any(
                    one == a + b for a, b in zip(known, known[1:])):
                ok.update(range(i, i + n))
    return [w for i, w in enumerate(ws) if i not in ok and w not in _SMALL]


def _allow(text: str) -> str | None:
    """What stands around his "allowed"; None: it isn't there as one."""
    t = _plain(text)
    m = _START.match(t)
    if m:
        return re.sub(rf" {agent._ALLOW}$", "", m["rest"] or "")
    m = _END.match(t)
    return m["rest"] if m and not _ABOUT.search(m["rest"]) else None


def heard(text, alt, step: Step) -> str:
    """"yes", or why not: "no", "short" (only the word), "amount", "name", "unclear", "other"."""
    text, alt, ph = str(text or ""), str(alt or ""), phrase(step)
    sure = agent.ALLOWISH.search(_plain(text)) is not None
    if sure and (refused(text, ph.text) or refused(alt, ph.text)):       # "Stop N Shop" is none
        return "no"
    rest = _allow(text)
    if rest is None:
        return "unclear" if sure and _allow(alt) is not None else "other"
    if not [w for w in rest.split() if w not in _SMALL]:
        return "short"
    ways, odd = _said(text)
    money = _money(text)
    if ph.nums not in ways or odd - _said(ph.text)[1] or money and money - ph.money:
        return "amount"
    if ph.words and not _has(ph.words, rest) or ph.site and not _has_site(ph.site, rest):
        return "name"
    rest = re.sub(r"\bdot (?=(?:com|in|co|net|org)\b)", "", rest)
    if [w for w in outside(rest, f"{ph.text} {step.line} {step.also}", True) if not _money(w) and w not in _CENTS]:
        return "unclear"                         # something that the box doesn't say
    if _plain(alt):
        ways, _ = _said(alt)
        if any(ways) and ph.nums not in ways:
            return "amount"                      # the two hearings differ about how much
        if not agent.ALLOWISH.search(alt):
            return "unclear"
    return "yes"
