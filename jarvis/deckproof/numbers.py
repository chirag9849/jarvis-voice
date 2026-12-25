"""Find the figures and the periods in a piece of text.

Years, dates, page numbers, phone numbers, list markers and names like Q1 or COVID-19 are
not figures. Periods (FY25, 2024-25, Q1 FY25, March 2025) are returned separately, because
they decide which workbook cell a figure should be compared with.
"""
from __future__ import annotations

import re
from dataclasses import dataclass

SCALES = {"trillion": 1e12, "tn": 1e12, "lakh crore": 1e12, "lakh cr": 1e12,
          "billion": 1e9, "bn": 1e9, "b": 1e9, "crore": 1e7, "crores": 1e7, "cr": 1e7, "crs": 1e7,
          "million": 1e6, "millions": 1e6, "mn": 1e6, "mm": 1e6, "m": 1e6,
          "lakh": 1e5, "lakhs": 1e5, "lac": 1e5, "lacs": 1e5, "lk": 1e5,
          "thousand": 1e3, "thousands": 1e3, "k": 1e3, "'000": 1e3, "000s": 1e3}
CUR = {"₹": "INR", "rs": "INR", "rs.": "INR", "inr": "INR", "$": "USD", "us$": "USD",
       "usd": "USD", "€": "EUR", "eur": "EUR", "£": "GBP", "gbp": "GBP"}
_CUR = r"₹|Rs\.?|INR|US\$|USD|\$|€|EUR|£|GBP"
_LONG = (r"lakh\s+crores?|lakh\s+cr|trillion|billion|millions?|crores?|thousands?|lakhs?|lacs?|"
         r"crs?|tn|bn|mn|mm")
_MON = (r"(?:jan(?:uary)?|feb(?:ruary)?|mar(?:ch)?|apr(?:il)?|may|june?|july?|aug(?:ust)?|sept?(?:ember)?|"
        r"oct(?:ober)?|nov(?:ember)?|dec(?:ember)?)")

FIG = re.compile(
    rf"(?P<open>\(\s*)?(?P<sign>[-−\u2013+])?\s?(?P<cur>{_CUR})?\s*(?P<sign2>[-−\u2013])?"
    r"(?P<num>\d{1,3}(?:,\d{2,3})+(?:\.\d+)?|\d+(?:\.\d+)?|\.\d+)"
    rf"(?:\s*(?P<unit>%|per\s?cent\b|percentage\s+points?\b|pps?\b|basis\s+points?\b|bps\b|"
    rf"(?:{_LONG})\b|times\b)|(?P<short>[xX×kKmMbB])(?![A-Za-z0-9]))?"
    r"(?P<close>\s*\))?", re.I)

# Things that hold digits but are not figures. Order matters: longest first.
NOT_FIGURES = [re.compile(p, re.I) for p in (
    r"https?://\S+|www\.\S+|\S+@\S+",
    r"(?<![\d.,])\+\d{1,3}[\s-]?\d[\d\s-]{7,}\d(?![\d,.])",                # +91 98765 43210
    r"(?<![\d.,])\d{5}[\s-]\d{5}(?![\d,.])|(?<![\d.,])0\d{2,4}[\s-]\d{6,8}\b",
    r"(?<![\d.,₹$])[6-9]\d{9}(?![\d,.])",
    r"\b\d{1,2}:\d{2}\b(?:\s*[ap]m)?",
    r"\b(?:pages?|slides?|figure|fig\.?|exhibit|table|chart|note|notes|section|chapter|step|phase|tier|"
    r"appendix|annexure|version|v|iso|top|day|week|month|class|type|part|item|option|level|"
    r"schedule|clause|article|no\.|#)\s*\d+(?:\.\d+)*(?:\s*(?:of|/)\s*\d+)?\b(?!\s*(?:%|crore|lakh|cr\b))",
    r"\b24\s?[x×/]\s?7\b", r"\b\d+(?:st|nd|rd|th)\b", r"^\s*\d{1,2}[.)]\s+(?=\D)",
    r"\[\d{1,2}\]", r"\btop-\d+\b", r"\b\d+(?:\.\d+){2,}\b", r"\bper\s+10+\b", r"\b\d+\s+(?:in|out of)\s+(?:every\s+)?\d+\b(?!\s*%)",
    r"\b\d+(?:\s*-\s*\d+)?[\s-](?:years?|months?|weeks?|hours?|minutes?)\b")]

PERIODS = [(re.compile(p, re.I), k) for p, k in (
    (rf"\b\d{{1,2}}[/.-](\d{{1,2}})[/.-](\d{{4}}|\d{{2}})\b", "dmy"),
    (rf"\b\d{{1,2}}(?:st|nd|rd|th)?[\s-]+({_MON})[\s,'-]+(\d{{4}}|\d{{2}})\b", "mon"),
    (rf"\b({_MON})\s+\d{{1,2}}(?:st|nd|rd|th)?,?\s+(\d{{4}})\b", "mon"),
    (rf"\b({_MON})[\s'’-]*(\d{{4}}|\d{{2}})\b(?!\s*(?:%|crore|lakh|cr\b))", "mon"),
    (rf"\b\d{{1,2}}(?:st|nd|rd|th)?\s+{_MON}\b", "skip"),
    (r"\b(Q[1-4]|H[12]|9M|[1-4]Q)[\s'’-]*(?:FY|CY)?[\s'’-]*(?:(?:19|20)\d\d\s*[-\u2013/]\s*(\d{2})\b|(\d{4}|\d{2})\b)?[AEFPB]?\b", "part"),
    (r"\bFY[\s'’]*(?:19|20)\d\d\s*[-\u2013/]\s*(?:20)?(\d{2})\b", "fy"),
    (r"\b(?:FY|CY)[\s'’]*(\d{4}|\d{2})[AEFPB]?\b", "fy"),
    (r"(?<![\d.,₹$€£-])(?:19|20)\d\d\s*[-\u2013/]\s*(\d{2})(?![\d,.%]\d|\d|%)", "fy"),
    (rf"(?<![\d.,₹$€£])((?:19|20)\d\d)[AEFP]?(?![\d%]|[.,]\d|\s*(?:%|bps|{_LONG})\b|[A-Za-z])", "year"),
)]
APPROX = re.compile(r"(?:~|≈|\babout|\baround|\bapprox(?:imately|\.)?|\bnearly|\balmost|\bover|"
                    r"\bmore than|\bclose to|\bsome|\bc\.|\bup to|\bupwards of)\s*(?:₹|Rs\.?|\$)?\s*$", re.I)


@dataclass
class Fig:
    raw: str
    start: int
    end: int
    num: float                  # as shown, with its sign
    decimals: int = 0
    scale: float | None = None  # what one shown unit is worth; None = not said
    kind: str = "num"           # num, pct, bps (always held in bps), x
    cur: str | None = None
    signed: bool = False        # a minus sign, a plus sign or brackets on the slide
    approx: bool = False

    @property
    def half(self) -> float:
        """Half of the last digit shown: the rounding the slide itself allows."""
        return 0.5 * 10 ** -self.decimals

    @property
    def small_count(self) -> bool:
        """'3 pillars', '5 cities': worth checking, never worth an alarm on its own."""
        return (self.kind == "num" and self.scale is None and not self.cur
                and self.decimals == 0 and abs(self.num) <= 20)


def _year(s: str) -> int:
    y = int(s)
    return y if y > 99 else 2000 + y


def _period_name(kind: str, m: re.Match) -> str | None:
    if kind == "skip":
        return None
    if kind == "dmy":
        mon, y = int(m.group(1)), _year(m.group(2))
        return str(y) if mon in (3, 12) else f"M{mon} {y}"
    if kind == "mon":
        mon = "janfebmaraprmayjunjulaugsepoctnovdec".index(m.group(1)[:3].lower()) // 3 + 1
        y = _year(m.group(2))
        return str(y) if mon in (3, 12) else f"M{mon} {y}"
    if kind == "part":
        p = m.group(1).upper()
        p = "Q" + p[0] if p[-1] == "Q" else p
        y = m.group(2) or m.group(3)
        return f"{p} {_year(y)}" if y else p
    return str(_year(m.group(1)))


def scan(text: str) -> tuple[list[Fig], list[tuple[int, int, str | None]], str]:
    """(figures, periods as (start, end, name), text with periods and non-figures blanked)."""
    masked = text
    periods = []

    def blank(s, a, b):
        return s[:a] + "\x00" * (b - a) + s[b:]

    for rx in NOT_FIGURES[:5]:
        for m in list(rx.finditer(masked)):
            masked = blank(masked, *m.span())
    for rx, kind in PERIODS:
        for m in list(rx.finditer(masked)):
            periods.append((m.start(), m.end(), _period_name(kind, m)))
            masked = blank(masked, *m.span())
    for rx in NOT_FIGURES[5:]:
        for m in list(rx.finditer(masked)):
            masked = blank(masked, *m.span())
    figs = []
    for m in FIG.finditer(masked):
        a, b = m.start("num"), m.end()
        before = masked[a - 1] if a else " "
        if (before.isalnum() or before in "._/#") and not m.group("cur"):
            continue                                                    # B2B, A4, 1/2
        end = m.end("unit") if m.group("unit") else m.end("short") if m.group("short") else m.end("num")
        if end < len(masked) and (masked[end].isalpha() and not m.group("unit")):
            continue                                                    # 4G, 3D
        if masked[end:end + 2].startswith("/") and masked[end + 1:end + 2].isdigit():
            continue
        s = m.group("num")
        num, dec = float(s.replace(",", "")), len(s.partition(".")[2])
        sign = m.group("sign") or m.group("sign2")
        start = next(m.start(g) for g in ("open", "sign", "cur", "sign2", "num") if m.group(g))
        brackets = bool(m.group("open") and m.group("close"))
        if m.group("open") and not brackets:
            start = next(m.start(g) for g in ("sign", "cur", "sign2", "num") if m.group(g))
        if sign and sign != "+":
            prev = masked[start - 1:start] or " "
            gap = masked[m.end("sign"):a] if m.group("sign") else ""
            if prev.isalpha() and not gap and not m.group("cur"):
                continue                                                # COVID-19
            word_before = prev.isalnum() or prev in "%)\x00"
            if word_before or gap.startswith(" "):
                sign = None                                             # a range or a dash
                start = next(m.start(g) for g in ("cur", "num") if m.group(g))
        unit = re.sub(r"\s+", " ", (m.group("unit") or m.group("short") or "").lower())
        kind, scale = "num", None
        if unit in ("%", "percent", "per cent"):
            kind = "pct"
        elif unit.startswith(("percentage", "pp")):
            kind, num = "bps", num * 100
            dec -= 2
        elif unit in ("bps",) or unit.startswith("basis"):
            kind = "bps"
        elif unit in ("x", "×", "times"):
            kind = "x"
        elif unit:
            scale = SCALES.get(unit, SCALES.get(unit.rstrip("s")))
        neg = brackets and not text[m.start():m.end()].strip().startswith("(+")
        # "(12%)" in running text is usually an aside, not a minus: only whole cells count.
        if brackets and text.strip() != text[m.start():m.end()].strip():
            neg = brackets = False
            start = next(m.start(g) for g in ("sign", "cur", "sign2", "num") if m.group(g))
        if (sign and sign != "+") or neg:
            num = -num
        cur = m.group("cur")
        stop = m.end() if brackets else end
        figs.append(Fig(text[start:stop].strip(), start, stop, num, dec, scale, kind,
                        CUR.get(cur.lower()) if cur else None, bool(sign) or brackets,
                        bool(APPROX.search(text[:start])) or text[stop:stop + 1] == "+"))
    # "10-12%" and "₹40-45 crore": the first number takes the second one's unit
    for f, g in zip(figs, figs[1:]):
        if re.fullmatch(r"\s*(?:-|\u2013|to)\s*", text[f.end:g.start]) and f.kind == "num" and f.scale is None:
            f.kind, f.scale, f.cur = g.kind, g.scale, f.cur or g.cur
    for a, b in ((f.start, f.end) for f in figs):
        masked = blank(masked, a, b)
    return figs, sorted(periods), masked


_UNIT_HINT = re.compile(rf"(?P<cur>{_CUR})?\s*(?:in\s+)?(?<![A-Za-z])(?P<unit>{_LONG}|'000|000s)\b", re.I)
_CUR_ONLY = re.compile(rf"(?<![A-Za-z])(?P<cur>{_CUR})(?![A-Za-z])", re.I)


def unit_hint(text: str) -> tuple[str | None, float | None]:
    """The unit a heading or label gives, such as '(₹ crore)' or 'USD mn'."""
    text = re.sub(r"\d[\d,.]*\s*(?:" + _LONG + r")\b", " ", str(text or ""), flags=re.I)
    m = _UNIT_HINT.search(text)
    c = _CUR_ONLY.search(text)
    cur = CUR.get((m and m.group("cur") or c and c.group("cur") or "").lower())
    unit = re.sub(r"\s+", " ", m.group("unit").lower()) if m else ""
    return cur, SCALES.get(unit, SCALES.get(unit.rstrip("s"))) if unit else None


# --- words ------------------------------------------------------------------------------

# Each stand-in must be no longer than what it replaces: norm() keeps positions.
_SAME = [(re.compile(p, re.I), r) for p, r in (
    (r"\brevenues?\s+from\s+operations\b|\bnet\s+(?:sales|revenues?)\b|\bturnover\b|\btop[- ]?line\b|\bsales\s+revenue\b|"
     r"\brevenues?\b", "sales"),
    (r"\bprofit\s+after\s+tax(?:es)?\b|\bnet\s+(?:profit|income)\b|\bbottom[- ]?line\b", "pat"),
    (r"\bprofit\s+before\s+tax\b", "pbt"),
    (r"\bhead\s?count\b|\bnumber\s+of\s+employees\b|\bemployees\b|\bemployee\s+count\b", "headcount"),
    (r"\b(?:number|no\.?)\s+of\s+", " "), (r"\bstore\s+count\b", "stores"),
    (r"\bcapital\s+expenditure\b", "capex"), (r"\bopex\b|\boperating\s+expenses\b", "opex"),
    (r"\bday'?s?\s+sales\s+outstanding\b", "dso"),
    (r"\byear[- ](?:on|over)[- ]year\b|\by-o-y\b|\by/y\b", "yoy"),
    (r"\bquarter[- ](?:on|over)[- ]quarter\b|\bq-o-q\b", "qoq"))]
# Words that carry no meaning for "which item is this"
NEUTRAL = set("""total overall our company consolidated reported annual full year quarter yearly fy cy yoy qoq
strong record robust healthy solid steady highest lowest best ever new now just only also still
amount value figure number particular metric item description unit net-net crore cr lakh lac million mn
billion bn thousand inr usd eur gbp r rupee dollar percent pct growth grew grow cagr change chg increase decrease
decline up down improvement expansion contraction key highlight summary performance trend overview snapshot
financial actual period ended march jan feb mar apr may jun jul aug sep oct nov dec series chart table
level run rate last this previous prior next same time high low mix vs data all around about approximately nearly
over almost more than close""".split()) - {"rate", "mix"}
BREAK = set("""a an the is are was were be been being has have had will would could should can may to and or but while with
we it its they that which who as on into than then stood reached came grew rose fell declined dropped
increased decreased improved expanded contracted widened narrowed jumped climbed slipped shrank hit crossed
touched reported delivered posted recorded generated earned added opened closed ended remained expects expect
targets versus vs against compared reaching driven led due because after before during across through until
up down not no making totalling totaling per-se gives equals means moved went doubled tripled now by at higher better worse worth stand stands every each""".split())
SOFT = {"of", "in", "from", "for", "per"}


def norm(text: str) -> str:
    for rx, r in _SAME:
        # keep the length, so positions in the sentence stay true
        text = rx.sub(lambda m: r[:len(m.group())].ljust(len(m.group())), text)
    return text


def stem(w: str) -> str:
    w = w.lower().strip("'’")
    if w.endswith("ies") and len(w) > 4:
        return w[:-3] + "y"
    return w[:-1] if len(w) > 3 and w.endswith("s") and not w.endswith(("ss", "us", "is")) else w


def words(text: str) -> frozenset:
    """The meaningful words of a label: no units, periods, numbers or filler."""
    _, _, masked = scan(str(text or ""))
    out = set()
    for w in re.findall(r"[A-Za-z][A-Za-z&'’]*", norm(masked)):
        s = stem(w)
        if s not in NEUTRAL and w.lower() not in BREAK and s not in SOFT and len(s) > 1:
            out.add(s)
    return frozenset(out)


def period_names(text: str) -> list[str]:
    return [p for _, _, p in scan(str(text or ""))[1] if p]
