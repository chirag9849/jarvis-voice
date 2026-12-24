"""Control mode: his own text in a new version ("make it polite", "shorter"): does it still say the same facts?

The rent, the date, the account number and the names in his text are his. `changed` gives what differs without
his having asked for it ("12500 -> 15200"), "" when nothing does. Another form of the same is no change: 12,500
for "twelve thousand five hundred", "January 5" for "5 Jan", another language. Pure rules, no Windows.

Not seen: a name that stands in small letters in both versions, and one written in Hindi letters."""
from __future__ import annotations

import re
from collections import Counter
from difflib import SequenceMatcher

from . import control_number, control_said as cs
from .control_words import roman


def _set(words: str) -> frozenset:
    return frozenset(words.split())


def _kinds(*groups: str) -> dict[str, int]:
    return {w: i for i, g in enumerate(groups) for w in g.split()}


_DAYS = _kinds("monday mon somvar somwar", "tuesday tue tues mangalvar mangalwar", "wednesday wed budhvar budhwar", "thursday thu thurs guruvar guruwar "
               "brihaspativar", "friday fri shukravar shukrawar", "saturday sat shanivar shaniwar", "sunday sun ravivar raviwar itvar itwar")
_MONTHS = _kinds("january jan janvari", "february feb farvari", "march mar", "april apr aprail", "may mai", "june jun", "july jul julai", "august aug agast",
                 "september sep sept sitambar", "october oct aktubar", "november nov navambar", "december dec disambar")
_WHEN = _kinds("today aaj tonight", "tomorrow yesterday kal", "parson parso")
_PART = _kinds("am morning subah savere", "pm afternoon evening night tonight dopahar shaam sham raat noon")
_MONEY = _kinds("rs inr rupee rupees rupaye rupay \u20b9", "usd dollar dollars $", "eur euro euros \u20ac", "gbp pound pounds \u00a3", "percent % pct")
_SHORT_DAY = _set("mon wed thu fri sat sun mar may")            # also other words: only with a capital, or a number beside
# Taking something out, or putting something else in its place, is then what he asked for.
_OUT = re.compile(r"\b(?:remove|delete|drop|without|leave out|take out|cut out|hata\w*|nikal\w*|mita\w*|bina|no need (?:for|of))\b", re.I)
_POLITE = _set("""i sir madam ma'am maam mam mr mrs ms miss dr prof professor team all everyone dear hi hello hey regards best kind kindly thank thanks
warm yours sincerely faithfully respected please ok pm am rs inr emi pdf the a an hope""")
_CAP = re.compile(r"[A-Z][\w'\u2019]*")
_CODE = re.compile(r"\b(?=\w*[A-Za-z])(?=(?:\w*\d){3})[A-Za-z0-9][\w/-]*\w\b")          # INV2045, GA03X1187
_AT = re.compile(r"[\w.+-]+@[\w.-]+\w|\b(?:https?://)?(?:\w[\w-]*\.)+[a-z]{2,}(?:/\S*)?", re.I)


def _words(text: str) -> list[str]:
    return re.findall(r"[^\W_]+(?:'[^\W_]+)?|[%$\u20b9\u20ac\u00a3]", roman(text).replace("\u2019", "'").lower())


def _in(kinds: dict[str, int], text: str) -> set[int]:
    raw = re.findall(r"[^\W_]+|[%$\u20b9\u20ac\u00a3]", roman(text))
    return {kinds[w.lower()] for i, w in enumerate(raw) if w.lower() in kinds and not (
        w.lower() in _SHORT_DAY and w.islower() and not any(x[:1].isdigit() for x in raw[max(0, i - 1):i + 2]))}


def _long(text: str) -> Counter:
    """Account, card and phone numbers as their digits, also in groups ("5010 0234 567")."""
    t = _AT.sub(" ", text)
    runs = [re.sub(r"\D", "", m) for m in re.findall(r"(?<![\w.,])\+?\d(?:[ -]?\d){5,}(?![\w,]|\.\d)", t)]
    return Counter(r[-10:] if len(r) == 12 and r.startswith("91") else r for r in runs)


def _values(text: str) -> tuple[Counter, dict]:
    """({value: how often}, {value: as it stands there}); "one" and "a" count for nothing."""
    text = re.sub(r"(?<![\w.,])\+?\d(?:[ -]?\d){5,}(?![\w,]|\.\d)", " , ", _AT.sub(" ", text))
    text = re.sub(r"\b(\d{1,2})[:.](\d{2})(?=\s*(?:[ap]\.?m|baje)\b|\b(?=\D*$))", r"\1:\2", text, flags=re.I)
    clock = [(int(h) % 12) * 100 + int(m) for h, m in re.findall(r"\b(\d{1,2}):(\d{2})\b", text)]
    text = re.sub(r"\b(\d{1,2}):00\b", r"\1", text)
    text = re.sub(r"\b\d{1,2}:\d{2}\b", " , ", text)
    found, _ = control_number._found(text)
    got, shown = Counter(), {}
    for v, _, _, ts in found:
        if v == 1 and not ts[0][:1].isdigit():
            continue
        got[v] += 1
        shown.setdefault(v, " ".join(ts))
    for c in clock:
        if c % 100:
            got[c + 0.001] += 1                      # half past four is no number like 430
            shown.setdefault(c + 0.001, f"{c // 100 or 12}:{c % 100:02d}")
    return got, shown


def _counted(text: str) -> dict[str, float]:
    """{thing: how many}, each thing that is counted once."""
    got = [(after, v) for v, _, after, _ in control_number._found(_AT.sub(" ", text))[0] if len(after) > 2 and after.isalpha()]
    n = Counter(w for w, _ in got)
    return {w: v for w, v in got if n[w] == 1}


def _hours(old: Counter, new: Counter) -> None:
    """17 in the one and 5 in the other is the same hour."""
    for v in list(old - new):
        for w in (v + 12, v - 12):
            if v == int(v) and 1 <= v <= 23 and (new - old)[w] > 0 and 1 <= w <= 23:
                old[v] -= 1
                new[w] -= 1
                break


def _names(text: str) -> list[tuple[str, str, str, bool]]:
    """(word, before, after, does a sentence begin with it) of every word with a capital."""
    out = []
    for part in re.split(r"[.!?\n]+|(?<=\w),\s*(?=\n)", _AT.sub(" ", text)):
        ws = re.findall(r"[^\W_]+(?:['\u2019][^\W_]+)?", re.sub(r"(?<=\w)-(?=\w)", "", part))       # Wi-Fi
        for i, w in enumerate(ws):
            if _CAP.fullmatch(w):
                out.append((w, ws[i - 1].lower() if i else "", ws[i + 1].lower() if i + 1 < len(ws) else "", i == 0))
    return out


def _like(a: str, b: str) -> bool:
    a, b = (roman(x).lower().replace("\u2019", "'").removesuffix("'s") for x in (a, b))
    return a == b or min(len(a), len(b)) >= 4 and (a.startswith(b) or b.startswith(a)) or \
        min(len(a), len(b)) > 2 and SequenceMatcher(None, a, b).ratio() >= 0.8


def changed(old: str, new: str, his=()) -> str:
    """old, new: the two versions; his: his words in this order, as heard."""
    old, new = str(old or "").replace("\u2019", "'"), str(new or "").replace("\u2019", "'")
    now = " . ".join(str(h) for h in his if h)
    if not old.strip() or not new.strip():
        return ""
    out = _OUT.search(roman(now)) is not None        # he wants something gone
    lost, came = [], []
    # Long numbers and addresses, letter for letter.
    a, b, mine = _long(old), _long(new), "".join(re.findall(r"\d", " ".join(control_number.digits_said(now))))
    gone = [] if out else list(a - b)
    more = [n for n in b - a if n not in mine]
    if more or gone and not (b - a):
        lost, came = gone or list(a - b), more
    at_old, at_new = ({x.lower().rstrip("/") for x in _AT.findall(t)} for t in (old, new))
    wrong = {x for x in at_new - at_old if x not in now.lower()}
    if wrong or at_old - at_new and not out and not at_new - at_old:
        lost, came = [*lost, *(at_old - at_new)], [*came, *wrong]
    a, b = ({x.upper() for x in _CODE.findall(_AT.sub(" ", t)) if not re.fullmatch(r"\d+(?:st|nd|rd|th|k|cr|l|m|am|pm|rs)", x, re.I)} for t in (old, new))
    if b - a - {x.upper() for x in _CODE.findall(now)} and a or a - b and not out and not b - a:
        lost, came = [*lost, *(a - b)], [*came, *(b - a)]
    old, new = (_CODE.sub(lambda m: " , " if m[0].upper() in a | b else m[0], t) for t in (old, new))
    # Numbers by their value.
    (a, seen), (b, shown) = _values(old), _values(new)
    _hours(a, b)
    his_own = cs.values(now) | {v for v, *_ in control_number._found(now)[0]}
    worked = control_number.worked(now, set(a))
    more = [v for v in b - a if v not in a and v not in his_own and v not in worked]
    gone = [v for v in a - b if v not in b and not (v < 4 and not seen[v][:1].isdigit())]
    his_new = [v for v in b - a if v in his_own or v in worked]
    if more or gone and not out and len(gone) > len(his_new):
        lost, came = [*lost, *(seen[v] for v in gone)], [*came, *(shown[v] for v in more)]
    # "6 chairs and 2 tables" as "2 chairs and 6 tables": the same numbers, for other things.
    a, b = (_counted(t) for t in (old, new))
    for w in a.keys() & b.keys():
        if a[w] != b[w] and b[w] in a.values() and b[w] not in his_own and not came:
            lost, came = [*lost, f"{control_number._plain(a[w])} {w}"], [*came, f"{control_number._plain(b[w])} {w}"]
    # Days, months, am and pm, what money it is.
    for kinds, needed in ((_DAYS, True), (_MONTHS, True), (_WHEN, True), (_PART, False), (_MONEY, False)):
        a, b, told = _in(kinds, old), _in(kinds, new), _in(kinds, now)
        more, gone = b - a - told, a - b
        if (more and a) or gone and needed and not out and not (b & told):
            word = {i: w for w, i in reversed(kinds.items())}
            lost, came = [*lost, *(word[i] for i in sorted(gone))], [*came, *(word[i] for i in sorted(more))]
    # Names.
    said = _words(now) + _words(old) + _words(old.replace("-", ""))
    skip = lambda w: w.lower().split("'")[0] in _POLITE or w.lower() in _DAYS or w.lower() in _MONTHS or w.lower() in _WHEN
    ours, theirs = _names(old), _names(new)
    new_words = _words(new) + _words(new.replace("-", ""))
    gone = [n for n in ours if not skip(n[0]) and not any(_like(n[0], w) for w in new_words)]
    more = [n for n in theirs if not skip(n[0]) and not any(_like(n[0], w) for w in said)]
    pairs = [(o, n) for o in gone for n in more if (o[1] and o[1] == n[1] or o[2] and o[2] == n[2])]
    plain = [n for n in more if not n[3]]            # in the middle of a sentence: a name, not its first word
    left = [] if out else [o for o in gone if not o[3] and not any(_like(o[0], x) for x in _words(now))]
    if pairs or plain or left and not (theirs and _words(now) and any(_like(n[0], w) for n in theirs for w in _words(now))):
        lost += dict.fromkeys(o[0] for o in ([p[0] for p in pairs] or left or gone))
        came += dict.fromkeys(n[0] for n in ([p[1] for p in pairs] or plain))
    if not lost and not came:
        return ""
    if not came and len({w for w in _words(now) if len(w) > 3} & (set(_words(new)) - set(_words(old)))) > 1:
        return ""                                    # another text altogether: what he orders now stands in it
    lost, came = (", ".join(dict.fromkeys(x)) for x in (lost, came))
    return f"{lost or 'nothing'} -> {came or 'left out'}" if lost else f"{came} is new"
