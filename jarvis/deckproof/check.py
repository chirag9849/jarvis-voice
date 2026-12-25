"""Compare the deck's figures with the workbooks, with each other, and with their own sums.

False alarms are the main risk, so the rules lean towards silence:
- a figure is compared only with cells that carry the same item, period and kind of number;
- if any plausible cell agrees, the figure is fine;
- a cell with the same value but another label is mentioned, never counted as a source;
- each doubt (period taken from the title, unit not written, label only partly the same)
  lowers how sure the finding is.
"""
from __future__ import annotations

import re
from collections import defaultdict
from dataclasses import dataclass, field, replace

from .book import BCell, Book, show
from .deck import _PLAN_WORDS as _PLAN
from .deck import Deck, Item, _back
from .numbers import SCALES

SURE, LIKELY, CHECK, NONE = 3, 2, 1, 0
LEVEL = {SURE: "Sure", LIKELY: "Likely", CHECK: "Worth a look", NONE: "No source"}
KINDS = {"mismatch": "Differs from workbook", "sum": "Wrong total", "change": "Wrong change",
         "conflict": "Two values in the deck", "nosource": "No source"}
_COST = re.compile(r"cost|expens|\btax|depreciation|amorti|interest|capex|opex|outflow|less\b|write[- ]?off|loss", re.I)
_CHANGE = re.compile(r"growth|\byoy\b|y-o-y|\bqoq\b|change|\bchg\b|variance|cagr", re.I)
_TOTAL = re.compile(r"^\s*(?:(sub)[- ]?|grand )?total\b|\btotal\s*$", re.I)
_MEASURE = set("""sale ebitda ebit pat pbt margin profit cost volume headcount store capex opex share price customer order
debt cash loan deposit user asset tonne unit spend expense tax""".split())
_OTHERS = {"peer", "industry", "market", "competitor"}


@dataclass
class Finding:
    item: Item
    kind: str
    level: int
    why: str                        # one plain sentence
    place: str = ""                 # workbook cell
    file: str = ""
    expected: str = ""
    diff: str = ""
    size: float = 0.0
    also: list = field(default_factory=list)


@dataclass
class Result:
    findings: list
    matched: int
    total: int
    warnings: list


# --- comparing two numbers ----------------------------------------------------------------

def _value(it: Item) -> float:
    """The figure with the direction the words give it: 'fell 5%' is -5%."""
    return -it.fig.num if it.growth and it.falling and it.fig.num > 0 else it.fig.num


def _expected(it: Item, c: BCell):
    """The cell in the unit the slide uses, and whether that unit had to be assumed."""
    f = it.fig
    if f.kind in ("pct", "bps", "x") or (f.scale is None and c.scale is None):
        return c.value, False
    if f.scale and c.scale:
        return c.value * c.scale / f.scale, False
    opts = {c.value} if f.scale is None else {c.value / f.scale}
    opts |= {c.value * (c.scale or s) / (f.scale or s) for s in {1, *SCALES.values()}}
    v = abs(f.num) or 1e-9
    return min(opts, key=lambda x: abs(abs(x) - v)), True


def _agrees(it: Item, exp: float, extra: float = 0.0) -> bool:
    v, tol = _value(it), it.fig.half * 1.0001 + extra + 1e-9
    if it.fig.approx:
        tol = max(tol, abs(exp) * 0.05)
    if abs(v - exp) <= tol:
        return True
    # costs and losses are written with and without brackets; that is not a fault
    loose = _COST.search(it.text) or (it.falling and not it.growth)
    return bool(loose and not it.growth and abs(abs(v) - abs(exp)) <= tol)


def _slip(v: float, exp: float, half: float) -> int:
    """10, 100, ... when the digits are the same but the size is not."""
    for p in (10, 100, 1000, 1e5, 1e7):
        for e in (exp * p, exp / p):
            if e and abs(v - e) <= max(half * 1.0001, abs(e) * 0.0005):
                return int(p)
    return 0


def _amount(it: Item, x: float) -> str:
    f = it.fig
    if f.kind == "pct":
        return show(x, True)
    if f.kind == "bps":
        return f"{x:,.0f} bps"
    if f.kind == "x":
        return f"{x:,.2f}".rstrip("0").rstrip(".") + "x"
    d = max(f.decimals, 0) + (1 if abs(x) < 1000 else 0)
    s = show(round(x, d), False, f.scale, f.cur)
    return s


def _diff_text(it: Item, v: float, exp: float) -> str:
    d = v - exp
    sign = "+" if d > 0 else "-"
    if it.fig.kind == "pct":
        return f"{sign}{abs(d):,.2f}".rstrip("0").rstrip(".") + " points"
    rel = f" ({d / abs(exp) * 100:+,.1f}%)" if exp else ""
    return sign + _amount(it, abs(d)) + rel


# --- finding the cells a figure should be compared with -----------------------------------

class Index:
    def __init__(self, book: Book):
        self.by_word = defaultdict(list)
        self.rows = defaultdict(dict)               # (row id, kind) -> {period: cell}
        self.cells = book.cells
        for c in book.cells:
            c.growth = bool(_CHANGE.search(c.label))
            for w in c.key:
                self.by_word[w].append(c)
            if len(c.periods) == 1 and not c.growth:
                self.rows[(c.row, c.kind)].setdefault(next(iter(c.periods)), c)
        self.vocab = {c.key for c in book.cells if c.key}

    def labelled(self, it: Item, names=None):
        """[(tier, cell)]: 0 same item, 1 the workbook's name is longer, 2 the slide's is."""
        names = it.names if names is None else names
        seen, out = set(), []
        for w in names:
            for c in self.by_word.get(w, ()):
                if id(c) in seen:
                    continue
                seen.add(id(c))
                said, has = names & _PLAN, (c.key | c.context) & _PLAN
                if (said != has and (said or not it.context & _PLAN)) or (names ^ c.key) & _OTHERS:
                    continue
                missing = c.key - names - it.context
                extra = names - c.key - c.context
                if missing and extra:
                    continue
                if it.fig.cur and c.cur and it.fig.cur != c.cur:
                    continue
                if missing and len(missing) > 2:
                    continue
                out.append((1 if missing else 2 if extra else 0, c))
        return out


def _same_period(it: Item, c) -> bool:
    return not it.periods or not c.periods or it.periods == c.periods


def _ago(p: str, it: Item) -> str:
    if it.qoq and p[:1] == "Q":
        q, y = int(p[1]), int(p[3:] or 0)
        return f"Q{q - 1} {y}" if q > 1 else f"Q4 {y - 1}"
    return _back(p)


def _derived(it: Item, idx: Index, names=None):
    """Growth, CAGR, basis-point and margin figures the workbook implies but does not list."""
    out = []
    f = it.fig
    want = "num" if f.kind == "pct" else "pct"
    if f.kind == "pct" and "margin" in it.names and not it.growth:
        top = it.names - {"margin"}
        top = {frozenset({"gross"}): frozenset({"gross", "profit"}), frozenset({"net"}): frozenset({"pat"}),
               frozenset({"operating"}): frozenset({"operating", "profit"})}.get(top, top)
        for c in (c for w in top for c in idx.by_word.get(w, ()) if c.key == top and c.kind == "num"):
            whose = (c.key - {"ebitda", "ebit", "pat", "pbt", "gross", "operating", "profit"}) | {"sale"}
            for r in idx.by_word.get("sale", ()):       # a segment's margin is on that segment's revenue
                if r.key != whose or r.kind != "num" or r.growth:
                    continue
                if (r.book, r.sheet, r.periods) == (c.book, c.sheet, c.periods) and r.value:
                    out.append((0, _made(c, r, c.value / r.value * 100, "divided by")))
        return out
    if not (it.growth or f.kind == "bps"):
        return out
    for tier, c in idx.labelled(it, names):
        if c.kind != want or c.growth or len(c.periods) != 1:
            continue
        p = next(iter(c.periods))
        row = idx.rows[(c.row, c.kind)]
        if it.range_:
            if p != it.range_[1] or it.range_[0] not in row:
                continue
            a, n = row[it.range_[0]], int(p) - int(it.range_[0])
        elif it.cagr:
            continue
        else:
            a, n = row.get(_ago(p, it)), 1
        if a is None or not a.value:
            continue
        if want == "pct":
            out.append((tier, _made(c, a, (c.value - a.value) * 100, "less")))
        elif a.value > 0 and c.value > 0:
            out.append((tier, _made(c, a, ((c.value / a.value) ** (1 / n) - 1) * 100, "against")))
    return out


def _made(c, a, v, word):
    m = replace(c, value=v, addr=f"{c.addr} {word} {a.addr}", shown="")
    m.growth = True
    m.made = True
    return m


def _pool(it: Item, idx: Index):
    f = it.fig
    if f.kind == "bps":
        return _derived(it, idx)
    want = "pct" if f.kind == "pct" else "num"
    pool = [(t, c) for t, c in idx.labelled(it) if c.kind == want and (want == "num" or c.growth == it.growth)]
    if it.cagr:
        pool = [(t, c) for t, c in pool if re.search("cagr", c.label, re.I)]
    if want == "num":
        pool = [(t, c) for t, c in pool if not c.growth or it.growth]
    return pool + (_derived(it, idx) if f.kind == "pct" else [])


def against_books(it: Item, idx: Index):
    """(True, cell) agrees, (Finding, None) differs, (None, None) nothing to compare with."""
    pool = _pool(it, idx)
    v, f = _value(it), it.fig
    near = [(t, c) for t, c in pool if _same_period(it, c) or (it.before and not it.period_sure)]
    for t, c in sorted(near, key=lambda x: x[0]):
        if _agrees(it, _expected(it, c)[0]):
            return True, c
    fit = [(t, c) for t, c in pool if _same_period(it, c)]
    if not fit:
        return None, None
    tier = min(t for t, _ in fit)
    fit = [c for t, c in fit if t == tier]
    # an item read straight from a cell beats one worked out from two
    fit = [c for c in fit if not hasattr(c, "made")] or fit
    best = min(fit, key=lambda c: abs(v - _expected(it, c)[0]))
    exp, assumed = _expected(it, best)
    rel = abs(v - exp) / max(abs(exp), 1e-9)
    slip = 0 if f.kind in ("pct", "bps") else _slip(v, exp, f.half)
    if it.added or assumed and slip:
        return None, None
    if tier == 2 and not (slip or rel <= 0.15):
        return None, None
    if f.small_count and not it.structured and tier:
        return None, None
    level, doubt = SURE, []
    if tier == 1:
        level, _ = level - 1, doubt.append(f'the workbook calls it "{best.label}"')
    if tier == 2:
        level, _ = CHECK, doubt.append("the slide's wording is not quite the workbook's")
    if it.periods and best.periods and not it.period_sure:
        level, _ = level - 1, doubt.append("the period is taken from the words around it")
    if bool(it.periods) != bool(best.periods) and len({c.periods for c in fit}) > 1:
        level, _ = level - 2, doubt.append("the slide does not say which period")
    if assumed:
        level, _ = level - 1, doubt.append("one side does not give a unit")
    if len({round(_expected(it, c)[0], 6) for c in fit}) > 1 and it.periods:
        level, _ = level - 1, doubt.append("the workbook has more than one cell with this label")
    flipped = abs(abs(v) - abs(exp)) <= f.half * 1.0001
    if rel > 0.6 and not slip and not flipped and f.kind != "pct":
        level, _ = level - 1, doubt.append("the gap is large, so it may be a different item")
    if f.approx:
        level -= 1
    if level < CHECK:
        return None, None                           # too many doubts to call it a fault
    why = f"The workbook has {_amount(it, exp)}."
    other = next((c for t, c in pool if t == 0 and not _same_period(it, c) and len(c.periods) == 1
                  and abs(v - _expected(it, c)[0]) <= f.half * 1.0001), None)
    if flipped:
        why = f"The size is right but the sign is opposite: the workbook has {_amount(it, exp)}."
        level = max(level - (0 if it.growth or f.signed else 1), CHECK)
    elif slip:
        why = f"Same digits, wrong size: {slip:,} times out. The workbook has {_amount(it, exp)}."
    elif other is not None:
        why = f"This is the {_say(next(iter(other.periods)))} value ({other.place}). The workbook has {_amount(it, exp)} for this period."
    elif abs(v - exp) <= f.half * 2.0001:
        why = f"Out by the last digit, probably rounding: the workbook has {_amount(it, exp)}."
        level = min(level, CHECK)
    expected = _amount(it, exp)
    if f.kind == "num" and f.scale and best.scale and f.scale != best.scale:
        why = why.replace(expected, best.shown)         # in the workbook's own unit
        expected = best.shown
    level = max(level, CHECK)
    if doubt and level < SURE:
        why += " Less sure because " + " and ".join(doubt) + "."
    return Finding(it, "mismatch", level, why, best.place, best.book, expected,
                   _diff_text(it, v, exp), rel), None


def _say(p: str) -> str:
    return re.sub(r"(\d{4})$", lambda m: "FY" + m.group(1)[2:], p)


# --- arithmetic on the slide ---------------------------------------------------------------

def _table_checks(t):
    """Totals and change columns inside one table. Yields (item, expected, parts, kind, extra)."""
    n_rows, n_cols = len(t.rows), max(len(r) for r in t.rows)
    is_total = [bool(r and _TOTAL.search(t.rows[r][0])) for r in range(n_rows)]
    for c in range(1, n_cols):
        block, subs = [], []
        for r in range(1, n_rows):
            it = t.items.get((r, c))
            lab = t.rows[r][0]
            if not is_total[r]:
                if it and not re.search(r"of which|margin|growth|%|per ", lab, re.I) and not it.growth:
                    block.append((it, -1 if re.match(r"\s*(less|minus)\b", lab, re.I) and it.fig.num > 0 else 1))
                continue
            if it and not it.growth and it.fig.kind in ("num", "pct"):
                parts = [x for x in block if x[0].fig.kind == it.fig.kind]
                share = it.fig.kind == "num" or re.search(r"share|mix|% of", t.rows[0][c], re.I)
                options = [p for p in (parts, subs) if len(p) >= 2]
                if options and share:
                    sums = [sum(p.fig.num * s for p, s in o) for o in options]
                    k = min(range(len(sums)), key=lambda i: abs(sums[i] - it.fig.num))
                    yield it, sums[k], [p for p, _ in options[k]], "sum", sum(p.fig.half for p, _ in options[k])
                subs.append((it, 1))
            if it and re.match(r"\s*sub", lab, re.I):
                block = []
    heads = t.rows[0]
    for c in range(1, n_cols):
        if _TOTAL.search(heads[c]):
            for r in range(1, n_rows):
                it = t.items.get((r, c))
                parts = [t.items[(r, k)] for k in range(1, c) if (r, k) in t.items]
                if it and len(parts) >= 2 and all(p.fig.kind == "num" for p in parts + [it]):
                    yield it, sum(p.fig.num for p in parts), parts, "sum", sum(p.fig.half for p in parts)
        if _CHANGE.search(heads[c]) and not re.search("cagr", heads[c], re.I):
            for r in range(1, n_rows):
                it = t.items.get((r, c))
                if not it:
                    continue
                cols = sorted((next(iter(x.periods)), k) for k in range(1, n_cols)
                              if (x := t.items.get((r, k))) and k != c and x.period_sure and not x.growth
                              and next(iter(x.periods)).isdigit() and x.fig.kind != "bps")
                if len(cols) < 2:
                    continue
                old, new = t.items[(r, cols[-2][1])], t.items[(r, cols[-1][1])]
                got = _change(it, old, new)
                if got:
                    yield it, got[0], [old, new], "change", got[1]


def _change(it, old, new):
    a, b = old.fig.num, new.fig.num
    if old.fig.kind != new.fig.kind or (old.fig.scale and new.fig.scale and old.fig.scale != new.fig.scale):
        return None
    if it.fig.kind == "pct" and old.fig.kind == "num" and a > 0:
        return (b / a - 1) * 100, (new.fig.half / a + abs(b) * old.fig.half / a ** 2) * 100
    if it.fig.kind == "bps" and old.fig.kind == "pct":
        return (b - a) * 100, (old.fig.half + new.fig.half) * 100
    if it.fig.kind == "num" and old.fig.kind == "num":
        return b - a, old.fig.half + new.fig.half
    return None


def _sentence_checks(items):
    groups = defaultdict(list)
    for it in items:
        if it.group and not it.structured:
            groups[it.group].append(it)
    for g in groups.values():
        change = [i for i in g if i.growth and not i.cagr]
        base = [i for i in g if i.before and not i.growth]
        if len(change) != 1 or len(base) != 1:
            continue
        new = [i for i in g if not i.before and not i.growth and i.names == base[0].names
               and i.fig.kind == base[0].fig.kind]
        if len(new) == 1 and change[0].names == new[0].names:
            got = _change(change[0], base[0], new[0])
            if got:
                yield change[0], got[0], [base[0], new[0]], "change", got[1]


# --- putting it together -------------------------------------------------------------------

def run(deck: Deck, book: Book) -> Result:
    idx = Index(book)
    items = [i for i in deck.items]
    found, ok, fixed = {}, set(), {}
    for it in items:
        res, _ = against_books(it, idx)
        if res is True:
            ok.add(id(it))
        elif res:
            found[id(it)] = res

    checks = [x for t in deck.tables for x in _table_checks(t)] + list(_sentence_checks(items))
    for it, exp, parts, kind, extra in checks:
        if _agrees(it, exp, extra):
            if id(it) not in found:
                ok.add(id(it))
            continue
        v = _value(it)
        rel = abs(v - exp) / max(abs(exp), 1e-9)
        wrong_part = any(id(p) in found and found[id(p)].level >= LIKELY for p in parts)
        names = " and ".join(_where(p) for p in parts) if kind == "change" else f"the {len(parts)} parts"
        said = (f"The {len(parts)} parts shown add up to {_amount(it, exp)}." if kind == "sum"
                else f"{names} give {_amount(it, exp)}.")
        if id(it) in found:
            found[id(it)].also.append("On the slide itself: " + said)
            continue
        if wrong_part and id(it) in ok:
            continue                                # the part is the fault, and it is already listed
        if kind == "sum" and rel > 0.6:
            continue                                # the table is not built the way we read it
        level = SURE
        if id(it) in ok:
            level, said = CHECK, said + " The figure itself agrees with the workbook, so a row may be missing."
        elif wrong_part:
            level, said = CHECK, said + " One of those numbers is itself in doubt."
        elif it.fig.approx or abs(v - exp) <= 2 * it.fig.half + extra:
            level = CHECK
        found[id(it)] = Finding(it, kind, level, said, "", "", _amount(it, exp), _diff_text(it, v, exp), rel)

    _conflicts(items, found, ok)

    values = defaultdict(list)
    for c in idx.cells:
        values[round(abs(c.value), 1)].append(c)
    for it in items:
        if id(it) in ok or id(it) in found or it.fig.small_count:
            continue
        twin = next((c for c in values.get(round(abs(it.fig.num), 1), ())
                     if (c.kind == "pct") == (it.fig.kind == "pct") and abs(abs(c.value) - abs(it.fig.num)) <= it.fig.half), None)
        why = "No cell in the workbook has this item and period."
        if twin is not None:
            why += f' The same value is in {twin.place}, but that is "{twin.label}".'
        found[id(it)] = Finding(it, "nosource", NONE, why)
    out = sorted(found.values(), key=lambda f: (-f.level, f.kind == "nosource", -min(f.size, 1), f.item.slide))
    counted = [i for i in items if not i.fig.small_count or id(i) in ok or id(i) in found]
    return Result(out, len(ok), len(counted), book.warnings + sorted(set(deck.skipped)))


def _where(it: Item) -> str:
    return it.fig.raw


def _conflicts(items, found, ok):
    groups = defaultdict(list)
    for it in items:
        if not it.names or it.fig.small_count or it.fig.kind == "bps" or (it.before and not it.period_sure):
            continue
        measure = it.names & _MEASURE or it.context & _MEASURE
        groups[(it.names, it.periods, it.fig.kind, it.growth, frozenset(measure))].append(it)
    for (names, periods, *_), g in groups.items():
        for k, it in enumerate(g):
            if id(it) in ok:
                continue
            for other in g:
                if other is it or other.group == it.group or _alike(it, other):
                    continue
                note = f"Slide {other.slide} ({other.where}) shows {other.fig.raw} for the same item."
                if id(it) in found:
                    f = found[id(it)]
                    if f.kind != "conflict" and len(f.also) < 2 and note not in f.also:
                        f.also.append(note)
                    break
                if id(other) in found or (id(other) not in ok and g.index(other) > k):
                    continue                        # the pair is reported once, on the later one
                a, b = it.fig.num * (it.fig.scale or 1), other.fig.num * (other.fig.scale or 1)
                if (it.fig.scale is None) != (other.fig.scale is None):
                    continue
                rel = abs(a - b) / max(abs(b), 1e-9)
                level = SURE if periods and it.period_sure and other.period_sure else LIKELY
                if rel > 0.6 or not periods:
                    level -= 1
                found[id(it)] = Finding(it, "conflict", max(level, CHECK), note, f"Slide {other.slide}", "",
                                        other.fig.raw, _diff_text(it, it.fig.num, b / (it.fig.scale or 1)), rel)
                break


def _alike(a: Item, b: Item) -> bool:
    x, y = a.fig, b.fig
    sx, sy = x.scale or 1, y.scale or 1
    tol = max(x.half * sx, y.half * sy) * 1.0001 + 1e-9
    va, vb = _value(a) * sx, _value(b) * sy
    if x.approx or y.approx:
        tol = max(tol, abs(vb) * 0.05)
    return abs(va - vb) <= tol or ((x.scale is None) != (y.scale is None) and abs(x.num - y.num) <= max(x.half, y.half))
