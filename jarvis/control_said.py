"""Is a value in his own words, also when he said it in another form? (control mode's hands)

"three" is 3, "twenty one hundred" and "do hazaar ek sau" are 2100, "Thursday" is a date in
the week around today, "five thirty pm" is 17:30. Only what he said in another form counts:
part of a number he said ("one hundred" in "twenty one hundred") is not his. No Windows, no
clock of its own but `today`.
"""
from __future__ import annotations

import re
from datetime import date

_TOKEN = re.compile(r"\d{1,3}(?:,\d{2,3})+(?![\d,])(?:\.\d+)?|\d+(?:\.\d+)?|[^\W\d_]+\d*[^\W_]*"
                    r"|(?<![\w.)])-(?=\s?\d)")
_ONES = {w: i for i, w in enumerate(
    "zero one two three four five six seven eight nine ten eleven twelve thirteen fourteen "
    "fifteen sixteen seventeen eighteen nineteen".split())}
_TENS = {w: 10 * i for i, w in enumerate(
    "twenty thirty forty fifty sixty seventy eighty ninety".split(), 2)}
_HINDI = {"ek": 1, "do": 2, "teen": 3, "char": 4, "chaar": 4, "paanch": 5, "panch": 5, "chhe": 6,
          "chhah": 6, "che": 6, "saat": 7, "aath": 8, "nau": 9, "das": 10, "dus": 10,
          "gyarah": 11, "barah": 12, "baarah": 12, "terah": 13, "chaudah": 14, "pandrah": 15,
          "solah": 16, "satrah": 17, "atharah": 18, "unnees": 19, "unnis": 19, "bees": 20,
          "ikkis": 21, "baees": 22, "tees": 30, "pachees": 25, "pachis": 25, "paintees": 35,
          "chalis": 40, "chaalis": 40, "paintalis": 45, "pachas": 50, "pachaas": 50,
          "pachpan": 55, "saath": 60, "sattar": 70, "pachattar": 75, "assi": 80, "nabbe": 90,
          "dedh": 1.5, "derh": 1.5, "dhai": 2.5, "dhaai": 2.5, "adhai": 2.5,
          "एक": 1, "दो": 2, "तीन": 3, "चार": 4, "पांच": 5, "पाँच": 5, "छह": 6, "छः": 6, "सात": 7,
          "आठ": 8, "नौ": 9, "दस": 10, "ग्यारह": 11, "बारह": 12, "पंद्रह": 15, "बीस": 20,
          "पच्चीस": 25,
          "तीस": 30, "चालीस": 40, "पचास": 50, "साठ": 60, "सत्तर": 70, "अस्सी": 80, "नब्बे": 90}
# The rest of the Hindi numbers, in the spellings the recognisers write.
_HINDI |= {w: n for n, ws in {
    23: "teis teyis", 24: "chaubis chaubees", 26: "chhabbis chabbis chhabbees", 27: "sattais satais sattaees", 28: "atthais athais atthaees",
    29: "untis unattis", 31: "ikattis iktis", 32: "battis", 33: "taintis tentis", 34: "chauntis", 35: "paintis", 36: "chhattis chattis",
    37: "saintis", 38: "adtis artis", 39: "untalis", 41: "iktalis", 42: "bayalis byalis", 43: "taintalis", 44: "chavalis chauvalis",
    46: "chhiyalis chiyalis", 47: "saintalis", 48: "adtalis artalis", 49: "unchas", 51: "ikyavan", 52: "bavan", 53: "tirpan", 54: "chauvan",
    56: "chhappan chappan", 57: "sattavan", 58: "atthavan", 59: "unsath", 60: "saanth", 61: "iksath", 62: "basath", 63: "tirsath",
    64: "chausath", 65: "painsath", 66: "chhiyasath", 67: "sadsath", 68: "adsath", 69: "unhattar", 71: "ikhattar", 72: "bahattar",
    73: "tihattar", 74: "chauhattar", 75: "pachhattar", 76: "chhihattar", 77: "satattar", 78: "athattar", 79: "unasi", 81: "ikyasi",
    82: "bayasi", 83: "tirasi", 84: "chaurasi", 85: "pachasi", 86: "chhiyasi", 87: "satasi", 88: "athasi", 89: "navasi", 91: "ikyanve",
    92: "banve", 93: "tiranve", 94: "chauranve", 95: "pachanve", 96: "chhiyanve", 97: "sattanve", 98: "atthanve", 99: "ninyanve"
}.items() for w in ws.split()}
_BIG = {"thousand": 1e3, "k": 1e3, "hazaar": 1e3, "hazar": 1e3, "hajar": 1e3, "lakh": 1e5,
        "lakhs": 1e5, "lac": 1e5, "crore": 1e7, "crores": 1e7, "million": 1e6, "billion": 1e9,
        "हज़ार": 1e3, "हजार": 1e3, "लाख": 1e5, "करोड़": 1e7}
_HUNDRED = {"hundred", "sau", "सौ"}
# Hindi numbers that are common words otherwise: only before "hazaar" or a unit, or among Hindi words.
_UNSURE = {"do", "bees", "saath", "che", "tees", "assi"}
_COUNTED = set("minute minutes minat mint second ghante ghanta baje din hafte mahine rupaye rupees percent log baar".split())
_HINDI_TALK = re.compile(r"\b(?:mein|karo|kar|likho|likh|daalo|dalo|daal|bhi|ka|ki|ke|hai|aur|"
                         r"rakho|wala|rupaye|baje)\b", re.I)


_PARTS = {"sadhe": 0.5, "saadhe": 0.5, "sarhe": 0.5, "sava": 0.25, "sawa": 0.25, "savaa": 0.25, "paune": -0.25, "pone": -0.25, "pauney": -0.25,
          "\u0938\u093e\u0922\u093c\u0947": 0.5, "\u0938\u0935\u093e": 0.25, "\u092a\u094c\u0928\u0947": -0.25}


def tokens(text: str) -> list[str]:
    s = str(text or "").replace("\u2212", "-")
    s = re.sub(r"[\u0900-\u097f]+", lambda m: " " + m[0] + " ", s)
    out = []
    for w in re.findall(r"[\u0900-\u097f]+|[^\u0900-\u097f]+", s):
        out += [w] if re.match(r"[\u0900-\u0965\u0970-\u097f]", w) else _TOKEN.findall(w)
    return [t.lower() for t in out]


def _small(ts: list[str], i: int, hindi: bool) -> float | None:
    t = ts[i]
    if t[:1].isdigit():
        try:
            return float(t.replace(",", ""))
        except ValueError:
            return None
    if t in _ONES or t in _TENS:
        return float(_ONES.get(t, _TENS.get(t, 0)))
    if t in _HINDI:
        after = ts[i + 1] if i + 1 < len(ts) else ""
        if t in _UNSURE and not hindi and after not in _BIG and after not in _HUNDRED and after not in _COUNTED:
            return None
        return float(_HINDI[t])
    return None


def numbers(ts: list[str]) -> dict[int, list[tuple[int, float]]]:
    """{first token: [(token after it, value)]} of every number said, each as a whole."""
    out: dict[int, list] = {}
    hindi, i = bool(_HINDI_TALK.search(" ".join(ts))), 0
    while i < len(ts):
        start, sign, half = i, 1, 0.0
        if ts[i] in ("-", "minus", "negative") and i + 1 < len(ts):
            sign, i = -1, i + 1
        if ts[i] in _PARTS and i + 1 < len(ts):
            # "sava lakh" is a quarter more than one, "paune do hazaar" a quarter less than two.
            half, i = _PARTS[ts[i]], i + 1
        total, cur, seen, by_word, j = 0.0, None, False, False, i
        pair = None                                  # "twenty twenty six": a year
        while j < len(ts):
            t = ts[j]
            v = _small(ts, j, hindi)
            if v is not None:
                word = not t[:1].isdigit()
                if cur is None and (not total or by_word and v < 1000):
                    cur = v
                elif cur is not None and word and v < 10 and cur >= 20 and cur % 10 == 0 and \
                        cur % 100 >= 20 and t in _ONES:
                    cur += v
                elif cur is not None and by_word and cur >= 100 and cur % 100 == 0 and v < 100:
                    cur += v
                elif cur is not None and word and not total and pair is None and \
                        10 <= cur < 100 and 10 <= v < 100 and cur == int(cur):
                    pair, cur = cur, v
                else:
                    break
                by_word = by_word if cur != v or total else False
            elif t in _HUNDRED and (cur is None or cur < 100) and pair is None:
                cur, by_word = ((1 if cur is None else cur) + half) * 100, True
                half = 0.0
            elif t in _BIG and (seen or t != "k") and (cur is not None or not total) and \
                    pair is None:
                total += ((1 if cur is None else cur) + half) * _BIG[t]
                cur, by_word, half = None, True, 0.0
            elif t in ("and", "aur") and cur is not None and ts[j + 1:j + 3] in (["a", "half"], ["a", "quarter"]) and pair is None:
                half, j = half + (0.5 if ts[j + 2] == "half" else 0.25), j + 2       # "two and a half thousand"
            elif t == "point" and cur is not None and j + 1 < len(ts) and \
                    (_small(ts, j + 1, hindi) or 10) < 10:
                k, d = j + 1, ""
                while k < len(ts) and (_small(ts, k, hindi) is not None) and \
                        _small(ts, k, hindi) < 10:
                    d += str(int(_small(ts, k, hindi)))
                    k += 1
                cur, j = cur + float("0." + d), k - 1
            elif t == "and" and by_word and ts[j - 1] in _HUNDRED | set(_BIG) and \
                    j + 1 < len(ts) and _small(ts, j + 1, hindi) is not None:
                # "two hundred and five", or 200 and 5: both are his.
                out.setdefault(start, []).append((j, sign * (total + (cur or 0))))
                v = _small(ts, j + 1, hindi)
                out.setdefault(j + 1, []).append((j + 2, v))
            else:
                break
            seen, j = True, j + 1
        if seen:
            value = total + (cur or 0) + half
            if pair is not None:
                value = pair * 100 + cur
            out.setdefault(start, []).append((j, sign * value))
            i = j
        else:
            i = start + 1
    return out


def values(text: str) -> set[float]:
    return {v for ends in numbers(tokens(text)).values() for _, v in ends}


def said_text(text: str, words: str) -> bool:
    """The text, whole and in a row, in his words, with its numbers in any form."""
    a, b = tokens(text), tokens(words)
    na, nb = numbers(a), numbers(b)
    if not a or not na and not nb:
        return False

    def match(i: int, j: int) -> bool:
        if i == len(a):
            return True
        if j >= len(b):
            return False
        if any(v == w and match(e, f) for e, v in na.get(i, ()) for f, w in nb.get(j, ())):
            return True
        return i not in na and a[i] == b[j] and match(i + 1, j + 1)
    return any(match(0, j) for j in range(len(b)))


# ---- dates and times -----------------------------------------------------------------------

_DAYS = "monday tuesday wednesday thursday friday saturday sunday".split()
_DAY_HI = {"somvar": 0, "mangalvar": 1, "budhvar": 2, "guruvar": 3, "shukravar": 4,
           "shanivar": 5, "ravivar": 6, "itvar": 6}
_MONTHS = "jan feb mar apr may jun jul aug sep oct nov dec".split()
_MON = r"(jan|feb|mar|apr|may|jun|jul|aug|sep|oct|nov|dec)[a-z]*"
_ORDINAL = {w: i for i, w in enumerate(
    "first second third fourth fifth sixth seventh eighth ninth tenth eleventh twelfth "
    "thirteenth fourteenth fifteenth sixteenth seventeenth eighteenth nineteenth twentieth".split(),
    1)} | {"thirtieth": 30}


def _date(y: int | None, m: int, d: int, today: date) -> date | None:
    try:
        if y is not None:
            return date(y + 2000 if y < 100 else y, m, d)
        near = [date(today.year + k, m, d) for k in (-1, 0, 1)]
        return min(near, key=lambda x: abs((x - today).days))
    except ValueError:
        return None


def as_date(value: str, today: date) -> date | None:
    """A value that is one date: 2026-12-24, 24/12/2026 (day first), 24 Dec, Thu 24 Dec."""
    v = " ".join(str(value or "").lower().replace(",", " ").split())
    v = re.sub(rf"^(?:{'|'.join(d[:3] for d in _DAYS)})[a-z]*\.? ", "", v)
    m = re.fullmatch(r"(\d{4})[-/.](\d{1,2})[-/.](\d{1,2})", v)
    if m:
        return _date(int(m[1]), int(m[2]), int(m[3]), today)
    m = re.fullmatch(r"(\d{1,2})[-/.](\d{1,2})(?:[-/.](\d{4}|\d{2}))?", v)
    if m and (m[3] or "." not in v):
        a, b = int(m[1]), int(m[2])
        d, mo = (b, a) if b > 12 else (a, b)
        return _date(int(m[3]) if m[3] else None, mo, d, today)
    m = re.fullmatch(rf"(\d{{1,2}})(?:st|nd|rd|th)?[ -]{_MON}(?:[ -](\d{{4}}|\d{{2}}))?", v)
    if m:
        return _date(int(m[3]) if m[3] else None, _MONTHS.index(m[2]) + 1, int(m[1]), today)
    m = re.fullmatch(rf"{_MON} (\d{{1,2}})(?:st|nd|rd|th)?(?: (\d{{4}}))?", v)
    if m:
        return _date(int(m[3]) if m[3] else None, _MONTHS.index(m[1]) + 1, int(m[2]), today)
    return None


def said_date(value: str, words: str, today: date | None = None) -> bool:
    today = today or date.today()
    d = as_date(value, today)
    if d is None:
        return False
    w, off = str(words or "").lower(), (d - today).days
    near = {0: r"today|aaj|tonight|आज", 1: r"(?<!after )tomorrow|kal|कल", -1: r"yesterday|kal|कल",
            2: r"day after tomorrow|parso|परसों", -2: r"day before yesterday|parso|परसों"}
    if off in near and re.search(rf"(?:\b|(?<!\w))(?:{near[off]})(?!\w)", w):
        return True
    for name in [_DAYS[d.weekday()], *(k for k, n in _DAY_HI.items() if n == d.weekday())]:
        for m in re.finditer(rf"(?:\b(next|coming|this|last|past|agle|pichhle)\s+)?\b{name}\b", w):
            lo, hi = {"next": (1, 14), "agle": (1, 14), "coming": (1, 7), "last": (-14, -1),
                      "past": (-14, -1), "pichhle": (-14, -1)}.get(m[1] or "", (-7, 7))
            if lo <= off <= hi:
                return True
    month = _MONTHS[d.month - 1]
    named = re.search(rf"\b{month}[a-z]*\b", w)
    if not named and (re.search(rf"\b{_MON}\b", w) or abs(off) > 31):
        return False
    ts = tokens(re.sub(r"(\d)(?:st|nd|rd|th)\b", r"\1", w))
    days = {int(v) for ends in numbers(ts).values() for _, v in ends if v == int(v)}
    for i, t in enumerate(ts):
        if t in _ORDINAL:
            n = _ORDINAL[t]
            days.add(n + _TENS[ts[i - 1]] if n < 10 and i and ts[i - 1] in _TENS else n)
    ordinal = re.search(r"\d(?:st|nd|rd|th)\b", w) or any(t in _ORDINAL for t in ts)
    return d.day in days and bool(named or ordinal)


def said_time(value: str, words: str) -> bool:
    """17:30 for "five thirty pm" or "half past five"."""
    m = re.fullmatch(r"\s*(\d{1,2}):(\d{2})(?::00)?\s*(am|pm)?\s*", str(value or ""), re.I)
    if not m:
        return False
    h, mi = int(m[1]), int(m[2])
    if m[3]:
        h = h % 12 + (12 if m[3].lower() == "pm" else 0)
    ts = tokens(re.sub(r"\b([ap])\.?\s?m\b\.?", r"\1m", str(words or "").lower()))
    n = [int(v) if (v := _small(ts, i, True)) is not None and v == int(v) else None
         for i in range(len(ts))]
    at = lambda i: ts[i] if 0 <= i < len(ts) else ""
    for i, hour in enumerate(n):
        if hour is None or not 0 <= hour <= 23:
            continue
        j, minute = i + 1, 0
        if at(i - 1) == "past" and at(i - 2) in ("half", "quarter"):
            minute = 30 if at(i - 2) == "half" else 15
        elif j < len(ts) and n[j] is not None and 10 <= n[j] <= 59:
            minute, j = n[j], j + 1
            if minute in _TENS.values() and j < len(ts) and at(j) in _ONES and 0 < n[j] < 10:
                minute, j = minute + n[j], j + 1
        half = at(j) if at(j) in ("am", "pm") else ""
        clock = half or minute or at(j) in ("baje", "o", "oclock") or at(i - 1) in ("at", "past")
        hours = {hour} if hour > 12 else {hour % 12 + 12} if half == "pm" else \
            {hour % 12} if half == "am" else {hour % 12, hour % 12 + 12}
        if clock and minute == mi and h in hours:
            return True
    return False


def same(value: str, words: str, today: date | None = None) -> bool:
    """The whole value in another form of his own."""
    return said_text(value, words) or said_date(value, words, today) or said_time(value, words)
