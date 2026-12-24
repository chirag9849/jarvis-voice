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
from datetime import date
from difflib import SequenceMatcher

from . import control_said as cs
from .control_words import roman

_UNIT = {**dict.fromkeys("second seconds sec secs".split(), 1), **dict.fromkeys("minute minutes min mins minat mint".split(), 60),
         **dict.fromkeys("hour hours hr hrs ghanta ghante ghanton".split(), 3600)}
# What stands before a number that says where, and behind one that says how many or how long.
_PLACE = set("box row line page tab column cell question field option screen step khana dabba slide chapter version".split())
_COUNTS = set("words word lines points paragraphs para sentences bullets characters letters pages".split())
# The number itself stands somewhere else, or comes out of a sum.
_POINTS = re.compile(
    r"\b(?:same|above|below|wahi|wohi|upar|neeche|copied|clipboard|shown|says|from the|jo likha|jitna|as much|"
    r"(?:my|mera|mere|meri|apna|apni|his|her|their|uska|uski) (?:\w+ ){0,2}(?:number|no|phone|mobile|pin|pincode|address|age|dob|"
    r"birthday|birth|account|balance|id|salary|code))\b(?! (?:(?:is|hai|as|to) )?#)", re.I)
# Words of a reckoning. Alone they switch nothing off: "tax 1800" is just 1800 (worked, _open).
_PART = {"half": 0.5, "aadha": 0.5, "aadhi": 0.5, "aadhe": 0.5, "third": 1 / 3, "quarter": 0.25, "chauthai": 0.25,
         "double": 2, "twice": 2, "dugna": 2, "duguna": 2, "doguna": 2, "dogune": 2, "triple": 3, "thrice": 3, "tigna": 3, "teenguna": 3}
_PERCENT = re.compile(r"\b(?:percent|per ?cent|pct|pratishat|gst|tax|discount|interest|tip)\b|%", re.I)
_YEAR = re.compile(r"\b(?:year\w*|annual\w*|sal\w*|saal\w*|month\w*|mahin\w*|week\w*|haft\w*|da(?:y|ily)\w*|din|roz)\b", re.I)
_REST = re.compile(r"\b(?:that|this|it|its|usme|isme|uska|iska|us|is|unka|those|these|them|previous|last|pichhl\w*|old|purana|balance|bill|"
                   r"price|amount|salary|total|rent)\b", re.I)
_SUM = re.compile(r"\b(?:add(?:ed|ing)?|plus|minus|subtract\w*|times|multipl\w+|divided?|split|jod\w*|ghata\w*|guna|half|third|quarter|"
                  r"aadh[aie]|double|twice|triple|du?guna|dugna|percent|per ?cent|less|more|extra)\b|%", re.I)
_ADDS = re.compile(_SUM.pattern + r"|\b(?:sum|total|kul|together|milake|difference)\b", re.I)
# Here a number comes from a rate or a rule that he doesn't say.
_RATE = re.compile(r"\b(?:calculat\w*|work (?:it |that )?out|convert\w*|average|difference|how (?:much|many)|kitn[aei]|hisaab|hisab|emi (?:on|for|of)|"
                   r"(?:in|to|into) (?:rupees|dollars|euros|pounds|inr|usd|celsius|fahrenheit|kelvin|km|kilometers|miles|kg|kilos|feet|cm|meters|"
                   r"inches|grams|litres|liters|minutes|hours|days)|(?:rupees|rupaye|dollars?|celsius|fahrenheit) (?:mein|me))\b", re.I)
# A change to what stands there already, by a number he says: "500 more", "200 kam kar", "add 500 to B4".
_CHANGE = re.compile(r"\b(?:jod\w*|ghata\w*|badha\w*|kam|extra|more|less|minus|subtract\w*|increas\w*|decreas\w*|reduc\w*|raise|lower|"
                     r"cut|off|add # to)\b(?! than\b)", re.I)
# No change: he says what it becomes, or says something once more.
_BECOMES = re.compile(r"\b(?:(?:badha|ghata|kam|kar) ?(?:ke|kar)|karke|to) (?:rs |rupees )?#|# (?:tak|kar|kar de|kar do)$|\bonce more\b|\bmore time\b|\bse (?:kam|zyada)\b", re.I)
# "Five, no, six": he takes the first one back.
_BACK = frozenset("no nahi nahin nai nope sorry actually rather oops wait".split())
_FILL = frozenset("no nahi nahin sorry actually rather oops wait make it that it's its i mean meant matlab ji the at to arre arey balki rs".split())
_NUMBERED = _PLACE | set("flat house room roll plot seat gate account phone mobile bill order serial".split())
_DO = re.compile(r"\b(jod|ghata|badha|kar|kam|likh|bhar|daal|dal|laga|bana|hata) do(?=\s*(?:$|[.,!?]|aur\b|and\b|na\b|yaar\b|please\b))", re.I)
_TWICE = re.compile(r"\b(?:double|twice|dugna|duguna|dogun\w*)\b", re.I)
_BY = re.compile(r"\b(?:by|more|less|up|down|higher|lower|louder|quieter|increase|decrease|raise|reduce|badha\w*|ghata\w*|kam|"
                 r"zyada|jyada|thoda|aur)\b", re.I)
_OTHER = {*_COUNTS, *"times time baar bar log people person videos tabs".split()}
_LATER = re.compile(r"\b(?:in|after|baad|mein|me|from now)\b", re.I)
_CLOCK = re.compile(r"\b(?:baje|o'?clock|[ap]\.?m|half past|quarter past|quarter to)\b|\b(?:at|till|until|by) \w|\d:\d\d", re.I)
_DAYS_OFF = re.compile(r"\b(?:days?|weeks?|months?|din|hafte|mahine|after|before|from|next|last|baad|pehle)\b", re.I)
_MONTH = re.compile(rf"\b{cs._MON}\b", re.I)
_DATES = re.compile(r"\b\d{4}-\d{1,2}-\d{1,2}\b|\b\d{1,2}[/.-]\d{1,2}[/.-]\d{2,4}\b", re.I)
_TIMES = re.compile(r"\b\d{1,2}:\d{2}(?::00)?\s*(?:[ap]m)?\b", re.I)
_ONE_SOUND = re.compile(r"\b(to|too|for) (?=hundred|thousand|lakh|crore)")
_AN = re.compile(r"\b(?:an?|ek) (?=(?:hour|minute|ghanta|ghante|second)\b)", re.I)
_LONG = 25                                       # words: a text Claude writes, not one he dictates


def last_word(words: str) -> str:
    """His words without a number that he took back in the same breath: "five, no, six", "600, not 500"."""
    words = _DO.sub(r"\1 de", str(words or ""))
    ts = cs.tokens(words)
    if not (_BACK | {"not", "mean", "meant"}) & set(ts):
        return words
    got, spans, i = cs.numbers(ts), [], 0
    while i < len(ts):
        j = max(got[i])[0] if i in got else i + 1
        spans += [(i, j)] if i in got else []
        i = j
    gone = set()
    for (i, j), (k, _) in zip(spans, spans[1:]):
        at = next((n for n in range(j, min(j + 6, k)) if (ts[n] in _BACK or ts[n] in ("mean", "meant") and ts[n - 1] == "i") and
                   not (ts[n] == "no" and ts[n - 1] in _NUMBERED)), None)
        if at is not None and all(t in _FILL for t in ts[at + 1:k]):
            gone |= {*range(i, j), *range(at, k)}
    left = [s for s in spans if s[0] not in gone]
    for i, j in left:
        if len(left) > 1 and (i and ts[i - 1] == "not" or ts[j:] in (["nahi"], ["nahin"])):
            gone |= {i - 1, *range(i, j)} if i and ts[i - 1] == "not" else {*range(i, j)}
            break
    return " ".join(t for n, t in enumerate(ts) if n not in gone) if gone else words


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


def _near(a: float, b: float) -> bool:
    """Could one be a slip for the other: about the same size, or the same digits with other zeros?"""
    a, b = abs(a), abs(b)
    if not a or not b:
        return True
    bare = lambda x: f"{x:f}".replace(".", "").strip("0")
    return bare(a) == bare(b) or 0.1 <= a / b <= 10


def _turned(a: float, b: float) -> bool:
    """One for the other by a slip: the digits in another order or with other zeros, or thirteen for thirty."""
    a, b = abs(a), abs(b)
    ds = lambda v: re.sub(r"\D", "", f"{v:g}" if v < 1e5 else f"{v:.0f}").strip("0")
    if not ds(a) or not ds(b) or a == b:
        return False
    if len(ds(a)) > 1 and sorted(ds(a).replace("0", "")) == sorted(ds(b).replace("0", "")) or ds(a) == ds(b):
        return True
    teen = lambda x, y: len(ds(x)) == 2 and ds(x)[0] == "1" and ds(x)[1] == ds(y) and ds(x)[1] > "2"
    return teen(a, b) or teen(b, a)


def _is_one(v: float, of) -> bool:
    """Is v one of these, rounded as it stands?"""
    tail = f"{v:g}".partition(".")[2]
    return any(abs(v - o) <= max(0.5 * 10 ** -len(tail), 1e-9) + 1e-9 or abs(o) >= 1000 and abs(v - o) <= 1 for o in of)


def anew(words: str) -> bool:
    """"No, make it 5000": the number he says now stands in the place of those before it."""
    words = last_word(words)
    _, meant, rest = _said(words)
    return bool(meant) and cs.tokens(words)[0] in _BACK and not _open(rest) and not _SUM.search(rest)


def _open(rest: str) -> bool:
    """Does the reckoning need something that isn't in his words: a rate, or the number on the screen?
    rest: his words with # for each number."""
    if rest.count("#") < 2 and _CHANGE.search(rest) and not _BECOMES.search(rest):
        return True
    return bool(_RATE.search(rest)) or bool(_SUM.search(rest) and _REST.search(rest) and (
        rest.count("#") < 2)) and not re.search(r"\b(?:in|into|to|mein|me) (?:the |that |this )?(?:\w+ )?(?:box|field|cell|column|row|list|form|sheet)\b", rest)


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


def total(words, old, value: float) -> float | None:
    """The end he named, when Claude added the parts instead: "five more, twenty in all" while it stands at 15 is 20, not the
    25 that it made of the two numbers. words: his order as it was heard, each way. old: what it stands at (a timer: its length,
    or what is left). None: Claude's value stays. Only the reckoning tells it, no word of his: the last number is what the one
    before it makes of the old value, and Claude's value is neither that nor a step from the old one."""
    for heard in words:
        got = [v for v, *_ in _found(last_word(heard))[0]]
        if len(got) < 2:
            continue
        a, b = got[-2:]
        for o in old:
            for sign in (1, -1):
                if a > 0 and abs(o + sign * a - b) < 0.01 and abs(b + sign * a - value) < 0.01 and \
                        all(abs(abs(value - o) - v) > 0.01 for v in (a, b)):
                    return b
    return None


_IN_ALL = (re.compile(r"\b(?:total|kul|altogether|overall|makes)(?: (?:of|is|hai|ho|to|it))? #(?! (?:more|aur|extra|zyada|kam|less)\b)"),
           re.compile(r"# (?:\w+ )?(?:in (?:all|total)|total|altogether|overall|kul)\b"))


def in_all(words) -> float | None:
    """The end he states with a word for it ("five more, total twenty"), beside the difference. It wins over the difference,
    wherever the thing stands. None: he states none, or his hearings differ."""
    ends = set()
    for heard in (h for h in words if h):
        got, rest = _found(last_word(heard))
        line = " ".join(rest)
        m = next((m for p in _IN_ALL if (m := p.search(line))), None) if len(got) == 2 else None
        ends.add(got[line[:m.end()].count("#") - 1][0] if m else None)
    return ends.pop() if len(ends) == 1 else None


def _plain(v: float) -> str:
    return str(int(v)) if v == int(v) else f"{v:g}"


def _each(vs) -> list[str]:
    """Each number once, however many hearings it stands in."""
    return list(dict.fromkeys(_plain(v) for v in vs))


def _text(text: str, his: list[str], today: date | None, before=()) -> str:
    """The number that he said and that is missing in this text, where another stands for it."""
    now = " . ".join(h for h in his if h)
    dates = [m[0] for m in _DATES.finditer(text)] or ([text] if cs.as_date(text, today or date.today()) else [])
    for d in dates:
        text = text.replace(d, " ")
        if (_MONTH.search(now) or re.search(r"\btari\w+\b|\bdate\b", now)) and _said(now)[1] and not _DAYS_OFF.search(now) and \
                not any(cs.said_date(d, h, today) for h in his) and cs.as_date(d, today or date.today()):
            got = cs.as_date(d, today or date.today())
            if _MONTH.search(now) or got.day not in _said(now)[0]:
                return _MONTH.sub(lambda m: m[0], " ".join(_each(_said(now)[1]))) + (
                    f" {m[0]}" if (m := _MONTH.search(now)) else "")
    for m in list(_TIMES.finditer(text)):
        text = text.replace(m[0], " ")
        if why := _clock(m[0], his):
            return why
    mine, _ = _found(text)
    if not mine or len(text.split()) > _LONG:
        return ""
    every, meant, rest = _said(now)
    typed = [v for v, *_ in mine]
    runs = [r for h in his for r in digits_said(h)]
    digits = lambda ts: re.sub(r"\D", "", "".join(ts))
    his_own = lambda v, ts: v in every or any(len(r) > 1 and digits(ts) in (r, "91" + r, "0" + r) for r in runs) or \
        1900 <= v < 2100 and v % 100 in every
    # "6.2 crore" as "NPV: 6.2", with the unit in its heading. A bare "25" for "25 thousand" is no such thing.
    short = {float(d) for d in re.findall(rf"(?<![\d.,])(\d+(?:\.\d+)?) ?(?:{'|'.join(cs._BIG)})\b", now)} if \
        re.search(r"[^\W\d_]{2}", text) else set()
    odd = [v for v, _, _, ts in mine if not his_own(v, ts) and v not in short]
    whole = re.sub(r"\D", "", text)
    if not odd or len(whole) > 5 and whole.removeprefix("91").lstrip("0") in {r.lstrip("0") for r in runs}:
        return ""
    out = worked(now, before)
    odd = [o for o in odd if not _is_one(o, out)]
    if not odd:
        return ""
    if _TWICE.search(rest) and meant and not _open(rest):
        return f"double {_plain(meant[-1])}"
    if _POINTS.search(rest) or _open(rest):
        turned = [v for v in meant if v not in typed and any(_turned(v, o) for o in odd)]
        return _plain(turned[0]) if turned else ""
    joined = [float(r) for r in runs if len(r) > 5]
    gone = [v for v in [*joined, *meant] if v not in typed and v != 1]
    if all(any(o in (a * b, a + b) for a in meant for b in meant if a is not b and (1 not in (a, b) or _ADDS.search(rest))) for o in odd):
        return ""                                    # "5 hours at 500": worked out from his
    if _SUM.search(rest) and any(_near(x, o) for x in out for o in odd):
        return " and ".join(_each(meant))
    for v in [*gone, *(x for x in short if x not in typed)]:
        if any(_near(v, o) for o in odd):
            return _plain(v)
    return ""


# Which hours a part of the day means. "Raat 1 baje" is 01:00, "subah 12" nobody says.
_PARTS = ((r"morning|subah|sub[ae]h|saver[ea]|breakfast", range(3, 12)), (r"noon|afternoon|dopahar|dopaher|dupahar|lunch", range(11, 18)),
          (r"evening|shaa?m", range(15, 24)), (r"night|tonight|raa?t|dinner|midnight|aadhi raat", (*range(18, 24), 0, 1, 2, 3, 4)))


def _other_half(value: str, his: list[str], text: str = "") -> str:
    """08:00 for "eight in the evening": the part of the day that he said and that this hour isn't in. text: what
    the reminder says; a part of the day in there ("evening prayers") says nothing of when."""
    m = re.match(r"\s*(\d{1,2}):\d{2}", value)
    now, inside = roman(" . ".join(his)).lower(), roman(text).lower()
    said = [(w[0], hours) for p, hours in _PARTS if (w := re.search(rf"\b(?:{p})\b", now)) and w[0] not in inside]
    return "" if not m or not said or any(int(m[1]) in hours for _, hours in said) else said[0][0]


def _clock(value: str, his: list[str], text: str = "") -> str:
    now = " . ".join(h for h in his if h)
    if part := _other_half(value, his, text):
        return f"{re.sub(chr(92) + 's+', ' ', ' '.join(_each(_said(now)[1])))} ({part})"
    meant = [v for v in _said(now)[1] if 0 <= v < 25 or v == int(v) and 100 <= v < 2400]
    if not meant or not _CLOCK.search(now) or any(cs.said_time(value, h) or value.strip() in h for h in his):
        return ""
    m = re.match(r"(\d{1,2}):(\d{2})", value.strip())
    at = int(m[1]) * 60 + int(m[2])
    named = any(re.search(rf"\b(?:{p})\b", roman(now).lower()) for p, _ in _PARTS)      # "nine at night"
    if any(round(v * 60) % 720 == at % 720 for v in meant if named or v != int(v)) or re.search(r"\b(?:half|quarter|aadh\w*)\b", now, re.I):
        return ""                                    # "sava paanch baje"; "quarter to six" is Claude's to work out
    got, _ = _found(now)
    if any(after in _UNIT and round((o + sign * v * _UNIT[after] / 3600) * 60) % 720 == at % 720
           for v, _, after, _ in got for o, *_ in got for sign in (1, -1)):
        return ""                                    # "3 baje se 2 ghante baad"
    if _LATER.search(now) and any(after in _UNIT for _, _, after, _ in got) and not re.search(r"\b(?:baje|[ap]\.?m)\b", now, re.I):
        return ""                                    # "in twenty minutes"
    return re.sub(r"\s+", " ", " ".join(_each(meant))) + " o'clock"


def _spans(words: str) -> tuple[set[float], set[int]]:
    """(the times in his words in seconds, each said as one: "2 minutes 30", "1 hour 5 minutes 20", "ten twenty",
    the places of the numbers that are only a part of one)"""
    got, ts = _found(words)
    at, out, parts, i = [n for n, t in enumerate(ts) if t == "#"], set(), set(), 0
    while i < len(got):
        total, last, j, joined = 0.0, 0, i, True
        while j < len(got):
            v, _, after, _ = got[j]
            gap = at[j] - at[j - 1] if j > i else 0
            if j > i and gap != 2 and not (gap == 3 and ts[at[j] - 1] in ("and", "aur")):
                break
            unit = _UNIT.get(after, 0) or (last // 60 if last > 1 and after not in _OTHER else 0)
            if not unit or last and (unit >= last or v >= 60):
                break
            total, last, j, joined = total + v * unit, unit, j + 1, joined and gap != 3
        if total:
            out.add(total)
            if joined and j - i > 1:
                parts |= set(range(i, j))
        i = max(j, i + 1)
    for n, (v, *_) in enumerate(got):                # no unit at all: "one thirty", "twelve forty five"
        near = [v]
        while n + len(near) < len(got) and at[n + len(near)] - at[n] == len(near):
            near.append(got[n + len(near)][0])
        end = got[n + len(near) - 1][2]
        near = [int(v) // 100, int(v) % 100, *near[1:]] if v == int(v) and 100 <= v < 10000 else near
        if 2 <= len(near) <= 3 and all(x < 60 for x in near[1:]) and end not in _UNIT:
            t = sum(x * 60 ** k for k, x in enumerate(reversed(near)))
            out |= {t, t * 60} if len(near) == 2 else {t}
    return out, parts


def _timer(seconds: float, his: list[str], clock: bool = False) -> str:
    now = _AN.sub("1 ", " . ".join(h for h in his if h))
    whole, parts = _spans(now)
    got = [g for n, g in enumerate(_found(now)[0]) if g[2] not in _COUNTS and n not in parts]
    with_unit = [v * _UNIT[after] for v, _, after, _ in got if after in _UNIT]
    if re.search(r"\b(?:half|quarter|aadh\w*|pau\w*|less|more|extra|badha\w*)\b", " ".join(_found(now)[1]), re.I):
        return ""
    if clock and not with_unit and _CLOCK.search(now):
        return ""                                    # "at six": the minutes until then are worked out
    if any(abs(s - seconds) < 1 for s in whole):
        return ""
    if parts and not got:
        return " ".join(dict.fromkeys(f"{_plain(v)} {after if after in _UNIT else ''}".strip() for v, _, after, _ in _found(now)[0]))
    if re.search(r"\b(?:aur|and|ek|one|another|other|dusr\w*)\b", now) and with_unit:
        units = {_UNIT[after] for *_, after, _ in got if after in _UNIT}         # "10 minute ka timer aur ek 5 ka"
        if any(before in ("ek", "one", "another", "for", "aur", "and") and after not in _UNIT and abs(v * u - seconds) < 1
               for v, before, after, _ in got for u in units):
            return ""
    sums = {0.0}
    for v in with_unit or [k * v for v, *_ in got for k in (1, 60, 3600)]:
        sums |= {s + v for s in sums}
    if len(sums) == 1 or any(s and abs(s - seconds) < 1 for s in sums):
        return ""
    units = " ".join(dict.fromkeys(f"{_plain(v)} {after}".strip() for v, _, after, _ in got if after in _UNIT or with_unit))
    return units or " ".join(_each(v for v, *_ in got))


def torn(his) -> tuple[float, float] | None:
    """The first number on which two hearings of the same words differ ("fifty" and "fifteen" thousand)."""
    his = [last_word(h) for h in his if h]
    for i, a in enumerate(his):
        for b in his[i + 1:]:
            (x, rx), (y, ry) = (_found(_ONE_SOUND.sub(lambda m: "two " if m[1][0] == "t" else "four ", roman(h).lower())) for h in (a, b))
            if not x or len(x) != len(y) or SequenceMatcher(None, rx, ry).ratio() < 0.6:
                continue
            for (v, *_), (w, *_) in zip(x, y):
                if v != w and not (digits_said(a) and digits_said(a) == digits_said(b)):
                    return v, w
    return None


def both(two) -> str:
    return " or ".join(_plain(v) for v in two)


def _has(name: str, args: dict, two) -> bool:
    """Does this step hold one of these two numbers (a time also in its own form)?"""
    got = {float(v) for v in args.values() if isinstance(v, (int, float)) and not isinstance(v, bool)}
    texts = [str(v) for k, v in args.items() if isinstance(v, str) and k != "id"]
    texts += [str(f.get("value")) for f in args.get("fields") or () if isinstance(f, dict)]
    got |= {v for t in texts for v in cs.values(t) | {x for x, *_ in _found(t)[0]}}
    return any(v in got for v in two)


def on_page(text: str) -> frozenset:
    """The numbers that stand on what was read."""
    return frozenset(cs.values(re.sub(r"\b[ewtf]\d+\b", " ", str(text or ""))))


def _from_page(text: str, his: str, page, beside: str) -> bool:
    """Is every number of this text one he said, one that was read, or a read one changed by his ("one night more")? Not when it
    stands for his own: a number of his that this step has nowhere, and here is another for it, alone ("4" where he said five)
    or for the same thing ("4 people", he said five people). beside: all that the step writes."""
    mine, (every, meant, rest) = _found(text)[0], _said(his)
    if not page or not mine:
        return False
    change, used = bool(_CHANGE.search(rest) or _SUM.search(rest)), set()
    typed = {v for v, *_ in _found(beside)[0]}
    for v in typed if change else ():
        used |= {*sorted(h for h in meant if h not in typed and v not in every and any(v in (p + h, p - h, p * h) for p in page))[:1]}
    ways = {x for p in page for h in (every if change else ()) for x in (p + h, p - h, p * h)}
    new = [(v, after) for v, _, after, _ in mine if v not in every]
    if any(v not in page and v not in ways for v, _ in new):
        return False
    gone = [(v, after) for v, before, after, _ in _found(his)[0] if v in meant and v not in typed and v not in used and
            before not in _THOSE]
    if len(re.findall(r"\w+", text)) == 1:
        return not any(_near(v, g) for v, _ in new for g, _ in gone)
    return not any(_turned(v, g) or a and a.rstrip("s") == b.rstrip("s") for v, a in new for g, b in gone)


_THOSE = frozenset("those these the in un last first other".split())      # "change those two": it counts things


def odd(name: str, args: dict, his, earlier=(), today: date | None = None, page=frozenset()) -> str:
    """What he said ("25000") where this step has another number for it; "" when there is nothing odd.
    his: his words in this order; earlier: what he said before in this talk; page: the numbers on what was read for it."""
    his = [str(h).lower().replace("\u2019", "'") for h in ([his] if isinstance(his, str) else his) if h]
    his = [last_word(h) for h in his]
    if not his or not any(cs.values(h) for h in his):
        return ""
    now = " . ".join(his)
    two = torn(his)
    if two and _has(name, args, two):
        return both(two)
    if name in ("volume", "slide"):
        every, meant, _ = _said(now)
        to = args.get("level") if name == "volume" else args.get("percent")
        got = to if to is not None else args.get("by")
        if not isinstance(got, (int, float)) or isinstance(got, bool) or not meant or abs(got) in every:
            return ""
        return "" if to is not None and (_BY.search(now) or _open(_said(now)[2]) or got in worked(now)) else _plain(meant[-1])
    if name == "timer":
        if args.get("do") == "cancel":
            return ""
        if args.get("at"):
            return _clock(str(args["at"]), his, str(args.get("text") or ""))
        s = float(args.get("minutes") or abs(float(args.get("by") or 0))) * 60 + float(args.get("seconds") or 0)
        return _timer(s, his, True) if s else ""
    if name == "media" and args.get("seconds"):
        return _timer(float(args["seconds"]), his)
    if name == "go_to_time":
        at = [int(x) for x in re.findall(r"\d+", str(args.get("time") or ""))][-3:]
        s = sum(x * 60 ** i for i, x in enumerate(reversed(at)))
        bare = "".join([str(at[0]), *(f"{x:02d}" for x in at[1:])]) if at else ""
        return "" if not at or any(bare.lstrip("0") == x.lstrip("0") for h in his for x in digits_said(h)) else _timer(s, his)
    if name == "press_keys":
        n = [v for v, _, after, _ in _found(now)[0] if after in ("times", "time", "baar", "bar")]
        return _plain(n[-1]) if n and (args.get("times") or 1) not in n else ""
    before = {v for h in earlier for v in cs.values(str(h))}
    texts = [str(v) for v in (args.get("text"), args.get("prompt"), args.get("query"), args.get("value"), args.get("option"), args.get("name") if name != "timer" else None)
             if isinstance(v, (str, int, float)) and not isinstance(v, bool)]
    texts += [str(f.get("value")) for f in args.get("fields") or () if isinstance(f, dict) and f.get("value") is not None]
    for t in texts:
        if page and _from_page(t, now, page, " . ".join(texts)):
            continue
        why = _text(t, his, today, before)
        if why and not (before & {v for v, *_ in _found(t)[0]} and not any(
                _near(v, n) for v in before & cs.values(t) for n in _said(now)[1])):
            return why
    return ""
