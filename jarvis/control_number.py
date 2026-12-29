"""Control mode: is a number that a step types, sets or chooses the number he said?

He says "pachees hazaar", Claude writes 50000: nobody sees it before it stands in a bank's box. So the
numbers of a step are held against the numbers of his words. Only a swap counts: a number in the step
that he didn't say, while one he did say, and of about its size, is left out. A number he only pointed at
("the same as above", "my phone number") and one that only counts or places things ("box 2", "200 words") is no swap. Nor is one worked out for him: with
all its parts in his words it must be what comes out ("20 percent of 500" is 100, not 50); with a part that stands
elsewhere ("half of that", "50 dollars in rupees") anything but his own number misheard or turned round will do.
"Add 500 more" is a sum with the number that stands there, and of "500, no, 600" only the 600 is his.
Two hearings of the same words with different numbers ("fifty", "fifteen") are his to settle, whichever Claude took.

It only answers. What is done with the answer (back to Claude once, then a question) is control_brain's.
Pure: no Windows, no clock of its own but `today`."""
from __future__ import annotations

import re

from . import control_said as cs

# What stands before a number that says where, and behind one that says how many or how long.
_PLACE = set("box row line page tab column cell question field option screen step khana dabba slide chapter version".split())
_COUNTS = set("words word lines points paragraphs para sentences bullets characters letters pages".split())
# Words of a reckoning. Alone they switch nothing off: "tax 1800" is just 1800 (worked, _open).
_PART = {"half": 0.5, "aadha": 0.5, "aadhi": 0.5, "aadhe": 0.5, "third": 1 / 3, "quarter": 0.25, "chauthai": 0.25,
         "double": 2, "twice": 2, "dugna": 2, "duguna": 2, "doguna": 2, "dogune": 2, "triple": 3, "thrice": 3, "tigna": 3, "teenguna": 3}
_PERCENT = re.compile(r"\b(?:percent|per ?cent|pct|pratishat|gst|tax|discount|interest|tip)\b|%", re.I)
_YEAR = re.compile(r"\b(?:year\w*|annual\w*|sal\w*|saal\w*|month\w*|mahin\w*|week\w*|haft\w*|da(?:y|ily)\w*|din|roz)\b", re.I)
_SUM = re.compile(r"\b(?:add(?:ed|ing)?|plus|minus|subtract\w*|times|multipl\w+|divided?|split|jod\w*|ghata\w*|guna|half|third|quarter|"
                  r"aadh[aie]|double|twice|triple|du?guna|dugna|percent|per ?cent|less|more|extra)\b|%", re.I)
_ADDS = re.compile(_SUM.pattern + r"|\b(?:sum|total|kul|together|milake|difference)\b", re.I)
_DAYS_OFF = re.compile(r"\b(?:days?|weeks?|months?|din|hafte|mahine|after|before|from|next|last|baad|pehle)\b", re.I)


def _found(text: str) -> tuple[list, list]:
    """(the numbers as (value, word before, word after, its words), all other words with # for each number)"""
    text = re.sub(r"(?<=\d)\s?(L|Cr|K|M|Lac)\b(?!\w)", lambda m: {"l": " lakh", "c": " crore", "k": " thousand", "m": " million"}[m[1][0].lower()], text)
    text = re.sub(r"(\d{1,3}(?:,\d{2,3})+),(?=\s|$)", r"\1 ", text)              # "Rs 4,800, due on"
    ts = cs.tokens(re.sub(r"(\d)(?:st|nd|rd|th)\b", r"\1 ", text))
    got, i, rest = cs.numbers(ts), 0, []
    out = []
    while i < len(ts):
        if i in got:
            j, v = max(got[i])
            out.append((v, ts[i - 1] if i else "", ts[j] if j < len(ts) else "", ts[i:j]))
            rest += ["minus", "#"] if ts[i] == "minus" else ["#"]
            i = j
        else:
            rest.append(ts[i])
            i += 1
    return out, rest


def _said(words: str) -> tuple[list[float], list[float], str]:
    """(every number in his words, those that are meant as a value, his words without them)"""
    got, rest = _found(words)
    every = sorted({v for v in cs.values(words)} | {v for v, *_ in got})
    meant = [v for v, before, after, _ in got
             if before not in _PLACE and after not in _COUNTS and after not in ("wala", "wali", "wale")]
    return every, meant, " ".join(rest)


def digits_said(words: str) -> list[str]:
    """What he may have said digit by digit or in groups: "98765 43210", "nine eight seven"."""
    out, run, more = [], "", 1
    ts = [*cs.tokens(words), ""]
    for i, t in enumerate(ts):
        if t in ("double", "triple") and ts[i + 1] and 0 <= (cs._small([ts[i + 1]], 0, True) or 0) < 10:
            more = 2 if t == "double" else 3             # "double nine eight seven"
            continue
        v = cs._small([t], 0, True) if t else None
        if v is not None and v == int(v) and (t.isdigit() or v < 100):
            run, more = run + (t if t.isdigit() else str(int(v))) * more, 1
        elif run:
            if t not in cs._BIG and t not in cs._HUNDRED:        # "25 thousand" is not 25
                out.append(run)
            run = ""
    return out


def worked(words: str, before=()) -> set[float]:
    """What comes out of a reckoning in his words. before: numbers of before that it may be about."""
    got, rest = _found(words)
    line, vals = " ".join(rest), [v for v, *_ in got]
    all_ = [*vals, *before]
    out = set()
    parts = [_PART[w] for w in rest if w in _PART]
    for f in parts:
        out |= {v * f for v in all_} | {v * (1 + f) for v in all_ if f < 1}
    if _PERCENT.search(line):
        for p in vals:
            if 0 < p <= 100:
                for v in all_:
                    if v != p:
                        out |= {v * p / 100, v * (100 + p) / 100, v * (100 - p) / 100}
    if len(vals) > 1 or before and vals and _SUM.search(line):
        if len(vals) > 2:
            out |= {sum(vals), sum(vals) / len(vals), vals[0] - sum(vals[1:])}
        if re.search(r"\baverage\b|\bbeech\b|\bavg\b", line):
            out |= {sum(vals) / len(vals)}
        for i, a in enumerate(all_):
            for b in all_[i + 1:]:
                if 1 in (a, b) and not _ADDS.search(line):
                    continue                     # "ek litre ... aur 75 diye": 76 is a slip, not a sum
                if _SUM.search(line) or re.search(r"\b(?:into|each|per|by|x|se|from|between|for|sum|total|kul|difference|and|aur)\b", line):
                    out |= {a + b, abs(a - b), a * b, *({a / b} if b else ()), *({b / a} if a else ())}
                if _DAYS_OFF.search(line):
                    out |= {a + b, a + b - 1, abs(a - b), abs(a - b) + 1}       # "teen din ki chutti 24 se": 24 to 26
    if len(set(m.lower()[:2] for m in _YEAR.findall(line))) > 1 or re.search(r"\b(?:yearly|annual\w*|per year|salana)\b", line):
        out |= {v * k for v in all_ for k in (12, 52, 365, 4, 7, 30)} | {v / k for v in all_ for k in (12, 52, 365, 4, 7, 30)}
    return out - set(vals)


def _plain(v: float) -> str:
    return str(int(v)) if v == int(v) else f"{v:g}"


