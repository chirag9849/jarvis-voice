"""Promise Tracker: what did management say it would do, and did it happen?

Usage:  python promise_tracker.py [folder] [--asof YYYY-MM-DD]
The folder holds .txt / .md transcripts and one actuals.csv. Writes report.html into it.
Plain rules, standard library only. When a rule is unsure the verdict is "can't tell".
"""
import argparse
import calendar
import csv
import html
import re
from collections import Counter, namedtuple
from dataclasses import dataclass
from datetime import date
from pathlib import Path

APPROX = 0.05     # "about 15%" is met within 5% of the target
PARTLY = 0.10     # short by up to 10% of the target counts as "partly"
MIN_DUE = 10      # below this many judged promises the hit rate gets a warning

# ---------------------------------------------------------------- periods
Period = namedtuple("Period", "label start end")
MONTHS = {m.lower(): i for i, m in enumerate(calendar.month_name) if m}
MONTHS.update({m.lower(): i for i, m in enumerate(calendar.month_abbr) if m})
MONTHS["sept"] = 9
MON = "(?:" + "|".join(sorted(MONTHS, key=len, reverse=True)) + r")\b\.?"
ORD = {"first": 1, "second": 2, "third": 3, "fourth": 4}
YEAR = r"(?:FY|fiscal(?: year)?|financial year)\s*'?(\d{4}|\d{2})(?:\s*[-/\u2013]\s*(\d{4}|\d{2}))?(?!\d)"
PERIOD_RE = re.compile(
    rf"(?P<q>(?:\bQ(?P<qn>[1-4])|\b(?P<qw>first|second|third|fourth) quarter|\bH(?P<hn>[12])|"
    rf"\b(?P<hw>first|second) half)\s*(?:of\s+)?(?:the\s+)?{YEAR})"
    rf"|(?P<y>\b{YEAR})"
    rf"|(?P<span>\b(?P<sk>year|quarter) (?:ending|ended)(?: in)?\s+(?:\d{{1,2}}(?:st)?\s+)?(?P<sm>{MON}),?\s+(?P<sy>20\d\d))"
    rf"|(?P<m>\b(?:\d{{1,2}}(?:st|nd|rd|th)?\s+)?(?P<mm>{MON}),?\s+(?P<my>20\d\d))", re.I)


def month_end(y, m):
    return date(y, m, calendar.monthrange(y, m)[1])


def fy_period(fy, part=None):
    """Indian financial year: FY26 runs April 2025 to March 2026."""
    if part is None:
        return Period(f"FY{fy % 100:02d}", date(fy - 1, 4, 1), date(fy, 3, 31))
    kind, n = part
    months = 3 if kind == "Q" else 6
    first = 4 + months * (n - 1)
    last = first + months - 1
    y1, m1 = (fy - 1, first) if first <= 12 else (fy, first - 12)
    y2, m2 = (fy - 1, last) if last <= 12 else (fy, last - 12)
    return Period(f"{kind}{n} FY{fy % 100:02d}", date(y1, m1, 1), month_end(y2, m2))


def _fy(a, b):
    """FY26, FY2026, FY2025-26 and FY25-26 all mean the year ending March 2026."""
    a = int(a) + (2000 if len(a) == 2 else 0)
    if b:
        b = int(b) + (2000 if len(b) == 2 else 0)
        return b if b == a + 1 else None
    return a


def find_periods(text):
    """[(start, end, Period or None)]; None means a period we cannot place."""
    out = []
    for m in PERIOD_RE.finditer(text):
        g, p = m.groupdict(), None
        nums = re.search(YEAR, m.group(0), re.I)
        if g["q"] or g["y"]:
            fy = _fy(*nums.groups())
            part = None
            if g["qn"] or g["qw"]:
                part = ("Q", int(g["qn"] or ORD[g["qw"].lower()]))
            elif g["hn"] or g["hw"]:
                part = ("H", int(g["hn"] or ORD[g["hw"].lower()]))
            p = fy_period(fy, part) if fy else None
        elif g["span"]:
            mon, y = MONTHS[g["sm"].lower().rstrip(".")], int(g["sy"])
            if g["sk"].lower() == "year":
                p = fy_period(y) if mon == 3 else None
            elif mon % 3 == 0:
                p = quarter_of(date(y, mon, 1))
        else:
            mon, y = MONTHS[g["mm"].lower().rstrip(".")], int(g["my"])
            p = Period(f"{calendar.month_abbr[mon]} {y}", date(y, mon, 1), month_end(y, mon))
        out.append((m.start(), m.end(), p))
    return out


def quarter_of(d):
    fy = d.year + (1 if d.month >= 4 else 0)
    return fy_period(fy, ("Q", ((d.month - 4) % 12) // 3 + 1))


# ---------------------------------------------------------------- numbers
NUM = r"\d[\d,]*(?:\.\d+)?"
UNIT = (r"%|per ?cent\b|percentage points?\b|basis points?\b|bps\b|lakh crores?\b|crores?\b|cr\b|lakhs?\b|"
        r"million\b|mn\b|billion\b|bn\b")
CUR = r"(?:Rs\.?|\u20b9|INR|US\$|USD|\$)"
NUM_RE = re.compile(
    rf"(?P<cur>{CUR})?\s*(?<![\w.])(?P<a>{NUM})\s*(?P<ua>{UNIT})?"
    rf"(?:\s*(?P<sep>to|and|-|\u2013|\u2014)\s*(?P<cur2>{CUR})?\s*(?P<b>{NUM})(?![\w])\s*(?P<ub>{UNIT})?)?", re.I)
STORE_NOUN = r"(?:stores?|outlets?|showrooms?|restaurants?|branches)\b"
STORE_AFTER = re.compile(rf"\s*(?:(?:new|more|additional|net|company-owned|further)\s+)*{STORE_NOUN}", re.I)
CRORE = {"lakh crore": 1e5, "crore": 1, "cr": 1, "lakh": 0.01, "million": 0.1, "mn": 0.1, "billion": 100, "bn": 100}
WORDS = {w: i for i, w in enumerate("one two three four five six seven eight nine ten eleven twelve thirteen fourteen "
                                    "fifteen sixteen seventeen eighteen nineteen twenty".split(), 1)}
WORDS.update(thirty=30, forty=40, fifty=50, sixty=60, seventy=70, eighty=80, ninety=90, hundred=100)

MIN_BEFORE = (r"at least|minimum(?: of)?|no less than|not less than|not (?:fall |go |be )?below|more than|over|above|"
              r"upwards of|north of|in excess of|exceed(?:ing)?|cross(?:ing)?")
MAX_BEFORE = (r"at most|maximum(?: of)?|no more than|not more than|not (?:to )?exceed(?:ing)?|up ?to|below|under|"
              r"less than|within|capped at")
APX_BEFORE = r"around|about|approximately|approx\.?|close to|roughly|nearly|almost|~|in the region of"
STRICT = re.compile(r"more than|over|above|north of|in excess of|exceed|cross|below|under|less than", re.I)


@dataclass
class Target:
    kind: str            # pct, bps, money (in crore), count, unclear
    lo: float = None
    hi: float = None
    approx: bool = False
    strict: bool = False
    pos: int = 0
    end: int = 0
    before: str = ""
    why: str = ""        # set when the number was read but its meaning is unclear

    def text(self):
        if self.kind == "unclear":
            return "not clear"
        f = lambda v: show(v, self.kind)
        if self.lo is not None and self.hi is not None:
            s = f(self.lo) if self.lo == self.hi else f"{f(self.lo)} to {f(self.hi)}"
            return ("about " if self.approx else "") + s
        word = ("more than " if self.strict else "at least ") if self.hi is None else (
            "less than " if self.strict else "at most ")
        return word + f(self.lo if self.hi is None else self.hi)


def show(v, kind):
    n = f"{v:,.2f}".rstrip("0").rstrip(".")
    return {"pct": f"{n}%", "bps": f"{n} bps", "money": f"Rs {n} crore"}.get(kind, n)


def to_unit(num, unit, cur):
    """(kind, value). Money comes back in crore."""
    v = float(num.replace(",", ""))
    u = re.sub(r"s$", "", (unit or "").lower()) if (unit or "").lower() != "bps" else "bps"
    if u in ("%", "percent", "per cent"):
        return "pct", v
    if u.startswith("percentage point"):
        return "bps", v * 100
    if u in ("bps", "basis point"):
        return "bps", v
    if u in CRORE:
        return "money", v * CRORE[u]
    return ("rupees" if cur else "bare"), v


def find_targets(text):
    """Every number in the text that could be a target. Periods must be blanked out first."""
    out, prev = [], 0
    # number words, only in front of a store noun ("forty new stores")
    word_re = re.compile(rf"\b({'|'.join(WORDS)})\b(?={STORE_AFTER.pattern})", re.I)
    text = word_re.sub(lambda m: str(WORDS[m.group(1).lower()]).ljust(len(m.group(1))), text)
    at = 0
    while m := NUM_RE.search(text, at):
        g = m.groupdict()
        end, b = m.end(), g["b"]
        before = text[prev:m.start()]
        if b and g["sep"].lower() == "and" and not re.search(r"\bbetween\s*$", before, re.I):
            # "40 stores and 15%": not a range; read only the first number here
            b, g["ub"] = None, None
            end = m.end("ua") if g["ua"] else m.end("a")
        at = end
        stores = STORE_AFTER.match(text, end)
        unit_a = g["ua"] or (g["ub"] if b else None)
        unit_b = g["ub"] or g["ua"]
        ka, va = to_unit(g["a"], unit_a, g["cur"])
        kb, vb = to_unit(b, unit_b, g["cur"] or g["cur2"]) if b else (ka, va)
        t = Target(ka, va, vb, pos=m.start(), end=end, before=before)
        if stores:
            scale = {"lakh": 1e7, "crore": 1e7}.get(re.sub("s$", "", (unit_a or "").lower()), 1)
            t.kind, t.lo, t.hi = "count", va * scale, vb * scale
        elif ka == "bare":
            if not re.search(r"(?:store count|number of stores)\b[^.;]{0,30}$", before, re.I):
                continue                      # "our 3 plants", "Phase 2": not a target
            t.kind = "count"
        if re.search(r"\$|USD", (g["cur"] or "") + (g["cur2"] or ""), re.I):
            t.kind, t.why = "unclear", "the amount is not in rupees"
        elif t.kind == "rupees":
            t.kind, t.why = "unclear", "rupee amount without crore or lakh"
        elif ka != kb and not stores:
            t.kind, t.why = "unclear", "the two ends of the range use different units"
        lead = lambda pat: re.search(rf"(?:^|(?<=[\s(])|(?=~))({pat})\s*(?:an?\s+)?$", before, re.I)
        after = text[end:end + 14]
        if b:
            if re.search(r"\bfrom\s*$", before, re.I):
                if re.search(r"(improv|increas|rais|expand|grow|mov|tak|go|lower|cut|revis|reduc|ris)\w*\b[^.;]*$",
                             before, re.I):
                    t.lo = t.hi               # "improve from 14% to 16%": the target is 16%
                else:
                    t.why = "'from X to Y' could be a range or a change"
            elif t.lo > t.hi:
                t.why = "the range runs backwards"
            if lead(APX_BEFORE):
                t.approx = True
        elif re.match(r"\s*(?:\+|plus\b|or (?:more|higher|above)\b)", after, re.I):
            t.hi = None
        elif re.match(r"\s*or (?:less|lower|below)\b", after, re.I):
            t.lo = None
        elif lead(MIN_BEFORE) or lead(MAX_BEFORE):
            # "no less than" also ends in "less than": the longer wording is the one that was said
            lows, highs = (len(m.group(1)) if m else 0 for m in (lead(MIN_BEFORE), lead(MAX_BEFORE)))
            word = lead(MIN_BEFORE if lows > highs else MAX_BEFORE).group(1)
            t.strict = bool(STRICT.search(word)) and not re.match(r"not?\b", word, re.I)
            if lows > highs:
                t.hi = None
            else:
                t.lo = None
        elif lead(APX_BEFORE):
            t.approx = True
        out.append(t)
        prev = end
    return out


# ---------------------------------------------------------------- metrics
METRICS = [  # name, pattern, which way is good (+1 more, -1 less, 0 close to plan), measured on a day?
    ("same-store sales", r"same[- ]stores? sales|like[- ]for[- ]like(?: sales)?|SSSG", 1, False),
    ("gross margin", r"gross margins?", 1, False),
    ("EBITDA margin", r"EBITDA margins?", 1, False),
    ("operating margin", r"(?:operating(?: profit)?|EBIT) margins?", 1, False),
    ("net margin", r"(?:net profit|PAT|net) margins?", 1, False),
    ("margin (type not stated)", r"margins?", 1, False),
    ("revenue", r"revenues?|sales|top[- ]?line|turnover", 1, False),
    ("capex", r"capex|capital expenditure", 0, False),
    ("net debt", r"net debt", -1, True),
    ("EBITDA", r"EBITDA", 1, False),
    ("net profit", r"net profit|PAT|profit after tax", 1, False),
]
METRIC_RE = re.compile("|".join(rf"(?P<m{i}>\b(?:{p})\b)" for i, (_, p, _, _) in enumerate(METRICS)), re.I)
INFO = {n: (d, stock) for n, _, d, stock in METRICS}
INFO.update({"new stores": (1, False), "store count": (1, True)})
GROWTH = re.compile(r"\b(grow\w*|increas\w*|ris(?:e|ing)|higher)\b", re.I)
FALL = re.compile(r"\b(declin\w*|de-?grow\w*|fall\w*|drop\w*|contract(?:ion|ing)?|shrink\w*|lower by|dip)\b", re.I)


def find_metrics(text):
    return [(m.start(), METRICS[int(m.lastgroup[1:])][0]) for m in METRIC_RE.finditer(text)]


def info(metric):
    return INFO[re.sub(r" (growth|change)$", "", metric)]


def store_metric(before, noun):
    if re.search(r"\bto (?:reach|have|cross|take)\b|\b(store count|number of stores|total of|network of)\b", before, re.I) \
            and not re.search(r"\b(new|additional|more)\b", noun, re.I):
        return "store count"
    opens = re.search(r"\b(open|add|opening|adding|addition|roll(?:ing)? out|launch)\b", before, re.I) \
        or re.search(r"\b(new|additional|more)\b", noun, re.I)
    total = re.search(r"\b(reach|cross|have|operate)\b", before, re.I)
    if opens and not total:
        return "new stores"
    if total and not opens:
        return "store count"
    return None


# ---------------------------------------------------------------- sentences
ABBR = re.compile(r"\b(?:Rs|Mr|Mrs|Ms|Dr|approx|vs|No|Ltd|Inc|St|cr|" + "|".join(calendar.month_abbr[1:]) + r")\.$", re.I)
SPEAKER = re.compile(r"^\W{0,3}([A-Z][^:.?!\n]{1,70}):\s")
OUTSIDER = re.compile(r"\b(analyst|moderator|operator|question|participant|investor)\b", re.I)


def sentences(text):
    """(quote, is_management). Every quote is an exact slice of the text."""
    mgmt = True
    for para in re.finditer(r"(?:[^\n]|\n(?!\s*\n))+", text):
        # a new speaker may start on any line
        for block in re.split(r"\n(?=\W{0,3}[A-Z][^:.?!\n]{1,70}:\s)", para.group(0)):
            sp = SPEAKER.match(block.lstrip())
            if sp:
                mgmt = not OUTSIDER.search(sp.group(1))
            start = 0
            for m in re.finditer(r"[.?!]+[\"')\u201d]*(?=\s|$)|\n(?=\s*[-*\u2022] )", block):
                if m.group(0) == "." and ABBR.search(block[start:m.end()]):
                    continue
                if block[start:m.end()].strip():
                    yield block[start:m.end()].strip(), mgmt
                start = m.end()
            if block[start:].strip():
                yield block[start:].strip(), mgmt


FORWARD = re.compile(
    r"\b(expect(?:s|ing)?|(?:is|are|be) expected|anticipat(?:e|es|ing)|will|won't|we'll|shall|should|target(?:s|ing)?|"
    r"aim(?:s|ing)?|plan(?:s|ning)?|intend(?:s|ing)?|guid(?:e|es|ing|ance)|on track|committed to|going to|"
    r"confident of|outlook|look(?:ing)? to|(?:is|are) (?:planned|targeted|scheduled|slated))\b", re.I)
PAST = re.compile(
    r"\b((?:had|was|were|been) \w+ed\b|had (?:said|a target|plan)|we said|guided|expected(?! to| in| by| at)|"
    r"delivered|achieved|grew|reported|recorded|stood at|came in|ended|opened|launched|closed|spent|added|missed|"
    r"exceeded|improved|completed|commissioned|rose|fell)\b", re.I)
SOFT_NEG = re.compile(r"\b(?:no|not) (?:less|more) than\b|\bnot (?:to )?exceed(?:ing)?\b", re.I)
NEGATED = re.compile(r"\b(not|never|cannot|no longer|no plans?|neither|nor|unlikely|withdraw\w*|suspend\w*|"
                     r"defer\w*|no (?:new )?guidance)\b|n't\b", re.I)
HEDGED = re.compile(r"\b(could|might|possibl[ey]|perhaps|potential(?:ly)?|hope(?:s|ful|fully)?|if|unless|subject to|"
                    r"assuming|provided|depend(?:s|ing|ent)?|aspir\w+|ambition|explor(?:e|ing)|evaluat(?:e|ing)|"
                    r"consider(?:ing)?|would like|would|maybe|whether|try(?:ing)?)\b", re.I)
VAGUE = re.compile(r"\b(?:low|mid|high|early|late)?[- ]?(?:teens|twenties|thirties)\b|\b(?:single|double|triple)[- ]digits?\b", re.I)
COMPARE = re.compile(r"(?:\b(?:compared (?:to|with)|as against|against|versus|vs\.?|up from|down from)|(?<=%) from)\b[^,;]*", re.I)
OTHER_SCOPE = [
    (re.compile(r"\b(segment|division|vertical|category|online|e-?commerce|standalone|subsidiary|exports?|"
                r"international|overseas|business unit|this business|region)\b", re.I),
     "it is about one part of the business, not the whole company"),
    (re.compile(r"\b(?:in|from|across) (?:the )?(?!Rs)[A-Z][a-z]+|\bmarkets?\b"), "it seems to be about one place or market"),
    (re.compile(r"\b(CAGR|run[- ]rate|annuali[sz]ed|exit(?:ing)?|per (?:year|quarter|month|annum)|every (?:year|quarter)|"
                r"each (?:year|quarter)|sequential\w*|quarter[- ]on[- ]quarter|QoQ|medium[- ]term|long[- ]term|"
                r"next (?:few|two|three|four|five|\d+) (?:years|quarters)|cumulative\w*|average)\b", re.I),
     "it is an average, a run-rate or a multi-year goal"),
    (re.compile(r"\b(excluding|adjusted|before one-?offs?|ex-)", re.I), "the number is adjusted in a way the results may not match"),
]
EVENT = re.compile(r"\b(launch(?:ing)?|commission(?:ing)?|commence|start|go live|complete|open|inaugurate|roll out|"
                   r"(?:launched|commissioned|completed|opened|operational|live))\b", re.I)


@dataclass
class Promise:
    said: date
    said_text: str
    source: str
    quote: str
    metric: str = "not recognised"
    target: Target = None
    due: Period = None
    doubt: str = ""
    actual: str = "-"
    verdict: str = ""
    reason: str = ""
    note: str = ""
    repeat: bool = False

    @property
    def is_event(self):
        return self.metric == "launch / completion"

    def target_text(self):
        if self.is_event:
            return "done by the due period"
        return self.target.text() if self.target else "not clear"


def blank(text, spans):
    for a, b in spans:
        text = text[:a] + " " * (b - a) + text[b:]
    return text


def drop_past_clauses(s):
    """Blank the clauses that report the past, so '14% in FY25' is never read as a target."""
    cuts = [0] + [m.start() for m in re.finditer(
        r"[;,]\s|\b(?:but|while|whereas)\b|\band\b(?=\s+(?:for|we|our|this|the|now|expect|will|plan|target|in)\b)", s, re.I)] + [len(s)]
    spans = [(a, b) for a, b in zip(cuts, cuts[1:]) if PAST.search(s[a:b])]
    return blank(s, spans)


def read_sentence(quote, said):
    """(promises, set_aside_reason). Each promise is a dict of metric, target, due, doubt."""
    s = quote.replace("\u2019", "'").replace("\n", " ").replace("\xa0", " ")
    soft = re.search(r"\b(?:could|might|may|hope|aspire)\b", s)   # looks ahead too, but only to be left out
    if not (FORWARD.search(s) or soft) or s.rstrip("\"' ").endswith("?"):
        return [], None
    has_date = bool(find_periods(s))
    vague = VAGUE.search(s)
    if not (has_date or vague or find_targets(blank(s, [p[:2] for p in find_periods(s)]))):
        return [], None                              # no number and no date: nothing to check
    neg = NEGATED.search(SOFT_NEG.sub(" ", s))
    if neg:
        return [], f"negated or withdrawn (\"{neg.group(0)}\")"
    hedge = HEDGED.search(s) or re.search(r"\bmay\b", s)   # lower case only: "May 2026" is a month
    if hedge:
        return [], f"hedged (\"{hedge.group(0)}\"), so not a firm promise"
    if PAST.search(s) and not re.search(r"\b(?:is|are|be) \w+ed\b", s):
        s = drop_past_clauses(s)
        if not FORWARD.search(s):
            return [], "about the past, or mixes past and future"
    s = COMPARE.sub(lambda m: " " * len(m.group(0)), s)
    found = find_periods(s)
    masked = blank(s, [p[:2] for p in found])
    ahead = [p for p in found if p[2] is None or said is None or p[2].end >= said]
    if found and not ahead:
        return [], "the period it names was already over"
    targets = find_targets(masked)
    if vague and not targets:
        return [], f"vague number (\"{vague.group(0).strip()}\")"
    if not targets:
        ev = EVENT.search(masked)
        if ev and ahead:
            one = len({p[2] for p in ahead}) == 1
            return [dict(metric="launch / completion", target=None, due=ahead[0][2] if one else None,
                         doubt="" if one and ahead[0][2] else "the due date is not clear")], None
        return [], "has a date but nothing that can be measured"

    scope = next((why for rx, why in OTHER_SCOPE if rx.search(masked)), "")
    # Metrics: counts belong to stores; the rest pair up only when there is one way to do it.
    others = [t for t in targets if t.kind != "count"]
    marks = find_metrics(masked)
    names = {n for _, n in marks}
    order = "".join(k for _, k in sorted([(p, "M") for p, _ in marks] + [(t.pos, "N") for t in others]))
    paired = {}
    if len(names) == 1:
        paired = {id(t): marks[0][1] for t in others}
    elif len(marks) == len(others) and order in ("MN" * len(marks), "NM" * len(marks)):
        paired = {id(t): n for t, (_, n) in zip(others, marks)}
    # Periods: one for all, or one per number in the same strict order.
    dues, porder = [None] * len(targets), ""
    if len({p[2] for p in ahead}) == 1:
        dues = [ahead[0][2]] * len(targets)
    elif len(ahead) == len(targets):
        porder = "".join(k for _, k in sorted([(p[0], "P") for p in ahead] + [(t.pos, "N") for t in targets]))
        if porder in ("PN" * len(targets), "NP" * len(targets)):
            dues = [p[2] for p in ahead]

    out = []
    for t, due in zip(targets, dues):
        doubt, name = t.why, None
        if t.kind == "count":
            noun = STORE_AFTER.match(masked, t.end)
            name = store_metric(t.before, noun.group(0) if noun else "")
            doubt = doubt or ("" if name else "new stores or total stores is not clear")
        else:
            name = paired.get(id(t))
            if not name:
                doubt = doubt or ("I cannot tell which number belongs to which metric" if names
                                  else "I do not recognise the metric")
            elif sum(paired.get(id(o)) == name for o in others) > 1 and len({d for d in dues if d}) < 2:
                doubt = doubt or "several numbers for one metric"
            elif t.kind == "pct" and "margin" not in name:
                if FALL.search(masked):
                    doubt = doubt or "it talks of a fall"
                elif GROWTH.search(masked) and name not in ("capex", "net debt"):
                    name += " growth"
                else:
                    doubt = doubt or "a percentage, but of what is not stated"
            elif t.kind == "bps":
                if "margin" in name and re.search(r"\b(improv|expan|increas|ris|higher|better)\w*", masked, re.I) \
                        and not FALL.search(masked):
                    name += " change"
                else:
                    doubt = doubt or "basis points without a clear direction"
            elif t.kind == "money" and "margin" in name:
                doubt = doubt or "a margin cannot be a rupee amount"
            if name and t.kind in ("pct", "money") and re.search(r"\bby\s*$", t.before) and not name.endswith(" growth"):
                doubt = doubt or "a change, not a level"
            if name and name.startswith("margin"):
                doubt = doubt or "which margin is not stated"
        base = re.sub(r" (growth|change)$", "", name or "")
        if not doubt and t.lo is None and base and info(name)[0] == 1:
            doubt = "a ceiling on something that should rise is not a promise I can judge"
        if not doubt and scope:
            doubt = scope
        if not doubt and due is None:
            doubt = "the due period is not clear" if ahead else "no due period is stated"
        out.append(dict(metric=name or "not recognised", target=t, due=due, doubt=doubt))
    return out, None


# ---------------------------------------------------------------- input files
def said_when(name, text):
    """(date or None, text to show) from the file name, then the first line."""
    first = next((l for l in text.splitlines() if l.strip()), "")
    quarter = None
    for where in (re.sub(r"[_]+", " ", name), first):
        m = re.search(r"\b(20\d\d)-(\d\d)-(\d\d)\b", where)
        if m:
            try:
                d = date(*map(int, m.groups()))
                return d, f"{d.day} {d:%b %Y}"
            except ValueError:
                pass
        m = re.search(rf"\b(\d{{1,2}})(?:st|nd|rd|th)?\s+({MON}),?\s+(20\d\d)\b", where, re.I)
        if m:
            try:
                d = date(int(m.group(3)), MONTHS[m.group(2).lower().rstrip(".")], int(m.group(1)))
                return d, f"{d.day} {d:%b %Y}"
            except ValueError:
                pass
        quarter = quarter or next((p for _, _, p in find_periods(where.replace("-", " ")) if p and p.label[0] == "Q"), None)
    if quarter:
        return quarter.end, f"{quarter.label} call (day not given)"
    return None, "date not given"


def read_actuals(path):
    """({(metric, start, end): (value, kind)}, [events], [problems])"""
    values, events, problems = {}, [], []
    if not path.exists():
        return values, events, [f"{path.name} is missing, so nothing can be checked"]
    with open(path, encoding="utf-8-sig", errors="replace", newline="") as f:   # Excel's CSV is cp1252
        for i, row in enumerate(csv.DictReader(f), 2):
            row = {(k or "").strip().lower(): (v or "").strip() for k, v in row.items() if isinstance(v, (str, type(None)))}
            metric, raw, unit = row.get("metric", ""), row.get("value", ""), row.get("unit", "")
            ps = [p for _, _, p in find_periods(row.get("period", "")) if p]
            if len(ps) != 1:
                problems.append(f"line {i}: period \"{row.get('period', '')}\" not understood")
                continue
            p = ps[0]
            ev = re.match(r"(?:launch|event)\s*:\s*(.+)", metric, re.I)
            if ev:
                if raw.lower() not in ("done", "not done"):
                    problems.append(f"line {i}: an event needs the value \"done\" or \"not done\"")
                else:
                    events.append((ev.group(1), p, raw.lower() == "done"))
                continue
            num = re.fullmatch(rf"-?{NUM}", raw.rstrip("% "))
            stores = re.search(STORE_NOUN, metric, re.I)
            marks = find_metrics(metric)
            if not num or not (stores or marks):
                problems.append(f"line {i}: metric \"{metric}\" or value \"{raw}\" not understood")
                continue
            v = float(num.group(0).replace(",", ""))
            if marks:
                name = marks[0][1]
                cur = re.search(CUR, unit, re.I)
                u = re.sub(CUR, "", unit, flags=re.I).strip() or ("%" if raw.endswith("%") else "")
                kind, one = to_unit("1", u, cur)
                if kind not in ("pct", "money") or re.search(r"\$|USD", unit, re.I):
                    problems.append(f"line {i}: unit \"{unit}\" not understood")
                    continue
                v *= one
                if kind == "pct" and "margin" not in name:
                    name += " growth"
            else:
                kind = "count"
                name = ("new stores" if re.search(r"new|open|add", metric, re.I)
                        else "store count" if re.search(r"count|total|number", metric, re.I) else None)
                if not name:
                    problems.append(f"line {i}: say \"new stores\" or \"store count\", not \"{metric}\"")
                    continue
            key = (name, p.start, p.end)
            if key in values and values[key] != (v, kind):
                problems.append(f"line {i}: a second, different value for {name} in {p.label}; neither is used")
                values[key] = None
            elif key not in values:
                values[key] = (v, kind)
    return values, events, problems


# ---------------------------------------------------------------- verdicts
def year_before(p):
    return p.start.replace(year=p.start.year - 1), month_end(p.end.year - 1, p.end.month)


def look_up(metric, due, values):
    """(value, kind, how it was found) or (None, None, why not)."""
    base = re.sub(r" (growth|change)$", "", metric)
    get = lambda name, a, b: values.get((name, a, b))
    if info(metric)[1]:                               # measured on a day: any period with that last day
        hits = {v for (n, _, b), v in values.items() if n == metric and b == due.end and v}
        if len(hits) == 1:
            return (*hits.pop(), "")
        return None, None, "the results file has no single figure for this"
    if due.label[:3] in calendar.month_abbr and not due.label.startswith("FY"):
        return None, None, "a month is given, but not the period the figure covers"
    if not metric.endswith(" change") and get(metric, due.start, due.end):
        return (*get(metric, due.start, due.end), "")
    now, then = get(base, due.start, due.end), get(base, *year_before(due))
    if metric != base and now and then:
        if metric.endswith(" change"):
            return round((now[0] - then[0]) * 100, 6), "bps", f"{show(*then)} to {show(*now)}"
        if then[0] > 0:
            return round((now[0] / then[0] - 1) * 100, 6), "pct", f"worked out from {show(*then)} to {show(*now)}"
    return None, None, "the results file does not have the figure needed"


def judge_number(t, v, direction):
    """met / partly / missed for a value against a target."""
    lo, hi = t.lo, t.hi
    if lo is not None and hi is not None:
        if direction == 1:
            hi = None
        elif direction == -1:
            lo = None
        if direction == 0 and t.lo == t.hi or t.approx:   # a plain spending plan is met within 5%
            lo = None if lo is None else lo - APPROX * abs(lo)
            hi = None if hi is None else hi + APPROX * abs(hi)
    eps = 1e-9
    low_ok = lo is None or (v > lo + eps if t.strict else v >= lo - eps)
    high_ok = hi is None or (v < hi - eps if t.strict else v <= hi + eps)
    if low_ok and high_ok:
        return "met"
    edge = t.lo if not low_ok else t.hi
    return "partly" if edge > 0 and abs(v - edge) <= PARTLY * edge + eps else "missed"


def judge(p, values, events, asof):
    if p.doubt:
        p.verdict, p.reason = "can't tell", p.doubt
        return
    if p.is_event:
        words = lambda s: set(re.findall(r"[a-z0-9]+", s.lower()))
        rows = [e for e in events if words(e[0]) <= words(p.quote)]
        if len({e[0].lower() for e in rows}) > 1:
            p.verdict, p.reason = "can't tell", "more than one event in the results file fits"
            return
        done = sorted((e[1] for e in rows if e[2]), key=lambda x: x.end)
        if done:
            p.actual = f"done in {done[0].label}"
            if done[0].end <= p.due.end:
                p.verdict = "met"
            elif done[0].start > p.due.end:
                p.verdict, p.reason = "partly", "it happened, but late"
            else:
                p.verdict, p.reason = "can't tell", "the results file is not exact enough about when"
        elif p.due.end >= asof:
            p.verdict = "not due yet"
        elif any(e[1].end >= p.due.end for e in rows):
            p.verdict, p.actual = "missed", "not done"
        else:
            p.verdict, p.reason = "can't tell", "the results file does not say if it happened"
        return
    if p.due.end >= asof:
        p.verdict = "not due yet"
        return
    v, kind, how = look_up(p.metric, p.due, values)
    if v is None or kind != p.target.kind:
        p.verdict, p.reason = "can't tell", how or "the results use a different unit"
        return
    p.actual, p.reason = show(v, kind), how
    p.verdict = judge_number(p.target, v, info(p.metric)[0])


def mark_repeats(promises):
    """The same target for the same period said again counts once; a changed target is noted."""
    last = {}
    for p in sorted(promises, key=lambda p: p.said or date.min):
        if p.doubt or p.due is None:
            continue
        what = p.metric
        if p.is_event:
            what += " " + " ".join(sorted(set(re.findall(r"[A-Z][a-z]+", p.quote))))
        old = last.get((what, p.due))
        if old:
            if old.target_text() == p.target_text():
                p.repeat, p.note = True, f"same as on {old.said_text}, counted once"
            else:
                p.note = f"was {old.target_text()} on {old.said_text}"
        last[(what, p.due)] = p


def score(promises):
    c = Counter(p.verdict for p in promises if not p.repeat)
    judged = c["met"] + c["partly"] + c["missed"]
    return c, judged


def run(folder, asof):
    promises, aside, files = [], [], []
    invented = False
    for path in sorted(folder.iterdir()):
        if path.suffix.lower() not in (".txt", ".md") or not path.is_file():
            continue
        text = path.read_text(encoding="utf-8-sig", errors="replace")
        invented = invented or "INVENTED EXAMPLE" in text
        said, said_text = said_when(path.stem, text)
        files.append(path.name)
        for quote, mgmt in sentences(text):
            if not mgmt:
                continue
            found, why = read_sentence(quote, said)
            if why:
                aside.append((said, said_text, path.name, quote, why))
            promises += [Promise(said, said_text, path.name, quote, **d) for d in found]
    values, events, problems = read_actuals(folder / "actuals.csv")
    for p in promises:
        judge(p, values, events, asof)
    mark_repeats(promises)
    promises.sort(key=lambda p: p.said or date.min)
    return promises, aside, files, problems, invented


# ---------------------------------------------------------------- page
CSS = """
:root{--bg:#f6f7f9;--card:#fff;--ink:#1b2430;--soft:#5b6675;--line:#dde2e8}
*{box-sizing:border-box}
body{margin:0;padding:24px 32px;background:var(--bg);color:var(--ink);font:16px/1.45 "Segoe UI",system-ui,sans-serif}
h1{margin:0;font-size:28px}h2{margin:32px 0 8px;font-size:20px}p{margin:6px 0}.soft{color:var(--soft)}
.banner{background:#fff3cd;color:#5c4400;border:1px solid #e6cf80;border-radius:8px;padding:10px 14px;margin:14px 0}
.tiles{display:grid;grid-template-columns:2fr repeat(5,1fr);gap:12px;margin:16px 0}
.tile{background:var(--card);border:1px solid var(--line);border-radius:10px;padding:12px 16px}
.tile b{display:block;font-size:28px;line-height:1.2}
table{width:100%;border-collapse:collapse;background:var(--card);border:1px solid var(--line)}
th,td{text-align:left;vertical-align:top;padding:10px 12px;border-bottom:1px solid var(--line);overflow-wrap:anywhere}
th{font-size:14px;color:var(--soft)}td.quote{width:36%}
small{display:block;color:var(--soft)}
.v{display:inline-block;padding:2px 10px;border-radius:99px;font-weight:600;white-space:nowrap;background:#e8ebef;color:#39424e}
.met{background:#d5f0dd;color:#0f5a2a}.missed{background:#fbdcda;color:#8a1a14}.partly{background:#ffe9c2;color:#6e4600}
.notdueyet{background:#dbe8fb;color:#174a8c}
@media(max-width:900px){body{padding:16px 12px}.tiles{grid-template-columns:1fr 1fr}.tile:first-child{grid-column:1/-1}
table,tbody,tr,td,td.quote{display:block;width:100%}thead{display:none}tr{border-bottom:6px solid var(--bg);padding:8px 0}
td{border:0;padding:4px 12px}td::before{content:attr(data-l);display:block;font-size:13px;color:var(--soft)}}
"""
E = lambda s: html.escape(str(s), quote=True)


def table(heads, rows):
    """rows hold ready HTML; every cell was escaped by the caller."""
    body = "".join("<tr>" + "".join(
        f'<td data-l="{E(h)}"{" class=quote" if h == "Exact quote" else ""}>{c}</td>' for h, c in zip(heads, r)) + "</tr>"
        for r in rows)
    return f"<table><thead><tr>{''.join(f'<th>{E(h)}</th>' for h in heads)}</tr></thead><tbody>{body}</tbody></table>"


def page(promises, aside, files, problems, invented, asof):
    c, judged = score(promises)
    rate = f"{round(100 * c['met'] / judged)}%" if judged else "no rate yet"
    small = lambda s: f"<small>{E(s)}</small>" if s else ""
    rows = [(E(p.said_text) + small(p.source), f"&ldquo;{E(p.quote)}&rdquo;", E(p.metric), E(p.target_text()) + small(p.note),
             E(p.due.label if p.due else "not clear"), E(p.actual),
             f'<span class="v {re.sub("[^a-z]", "", p.verdict)}">{E(p.verdict)}</span>' + small(p.reason)) for p in promises]
    side = [(E(st) + small(src), f"&ldquo;{E(q)}&rdquo;", E(why)) for _, st, src, q, why in aside]
    tiles = [(f"{rate}", f"hit rate: {c['met']} met out of {judged} due and judged")] + [
        (c[k], label) for k, label in (("met", "met"), ("partly", "partly"), ("missed", "missed"),
                                       ("not due yet", "not due yet"), ("can't tell", "can't tell"))]
    warn = (f'<p class="banner"><b>Small sample.</b> Only {judged} promises are due and judged, under {MIN_DUE}. '
            "Do not read the hit rate as a track record.</p>") if judged < MIN_DUE else ""
    return f"""<!DOCTYPE html>
<html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<meta http-equiv="Content-Security-Policy" content="default-src 'none'; style-src 'unsafe-inline'">
<title>Promise Tracker</title><style>{CSS}</style></head><body>
<h1>Promise Tracker</h1><p class="soft">What management said it would do, and whether it happened. Checked as of {asof.day} {asof:%B %Y}, from {len(files)} transcripts.</p>
{'<p class="banner"><b>Invented example.</b> The company, the people, the transcripts and the results here are all made up.</p>' if invented else ''}
<div class="tiles">{''.join(f'<div class="tile"><b>{E(a)}</b>{E(b)}</div>' for a, b in tiles)}</div>{warn}
{'<p class="banner"><b>Results file:</b> ' + '; '.join(map(E, problems)) + '</p>' if problems else ''}
<h2>Promises</h2>{table(["Date said", "Exact quote", "Metric", "Target", "Due", "Actual", "Verdict"], rows)}
<h2>Read, but not treated as promises</h2><p class="soft">These look ahead and have a number or a date, but are not firm enough to score. Check them yourself.</p>
{table(["Date said", "Exact quote", "Why it was left out"], side)}
<h2>How the verdicts work</h2>
<p>Met: the low end of the target was reached. &ldquo;About&rdquo; allows {APPROX:.0%} of the target. Capex must land in its range, or within {APPROX:.0%} of a single figure.
Partly: outside by no more than {PARTLY:.0%} of the target, or a launch that came late. Partly does not count as met in the hit rate.
The same promise repeated on a later call counts once. A changed target counts as its own promise.
FY26 means April 2025 to March 2026.</p>
</body></html>"""


def main():
    ap = argparse.ArgumentParser(description="Check management promises against results.")
    ap.add_argument("folder", nargs="?", default=str(Path(__file__).parent / "sample"))
    ap.add_argument("--asof", type=date.fromisoformat, default=date.today())
    a = ap.parse_args()
    folder = Path(a.folder)
    result = run(folder, a.asof)
    out = folder / "report.html"
    out.write_text(page(*result, a.asof), encoding="utf-8")
    c, judged = score(result[0])
    print(f"{len(result[0])} promises, {judged} judged, {c['met']} met. {len(result[1])} left out. Report: {out}")


if __name__ == "__main__":
    main()
