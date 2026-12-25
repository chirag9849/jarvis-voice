"""Read a deck into figures, each with the words, period and unit that belong to it."""
from __future__ import annotations

import re
from dataclasses import dataclass, field

from .numbers import (BREAK, NEUTRAL, SOFT, Fig, norm, period_names, scan, stem, unit_hint, words)

_GROW = re.compile(r"\b(grew|grow[ns]?|growing|growth|up|rose|ris(?:e|en|ing)|increas\w*|jump\w*|climb\w*|cagr|yoy|qoq|"
                   r"surg\w*|gain\w*|higher|declin\w*|fell|fall\w*|down|drop\w*|decreas\w*|lower|shr[aiu]nk\w*|slip\w*|"
                   r"contract\w*|chang\w*|chg|variance)\b", re.I)
_FALL = re.compile(r"\b(declin\w*|fell|fall\w*|down|drop\w*|decreas\w*|lower|shr[aiu]nk\w*|slip\w*|contract\w*|"
                   r"loss(?:es)?|negative|outflow|narrow\w*|de-?growth)\b", re.I)


@dataclass
class Item:
    """One figure on a slide."""
    slide: int
    where: str                      # text, table, chart, notes
    fig: Fig
    text: str                       # what to show in the report
    span: tuple                     # where the figure sits in that text
    names: frozenset                # words that name the item
    context: frozenset              # slide title, table heading, chart title
    periods: frozenset
    period_sure: bool               # written next to the figure, not taken from the title
    structured: bool = False        # table or chart: the label is certain
    growth: bool = False
    falling: bool = False
    range_: tuple = ()              # (first year, last year) for a CAGR
    before: bool = False            # "from ₹X", "against ₹X": the earlier value
    qoq: bool = False
    cagr: bool = False
    added: bool = False             # "added 85 beds": a change, not the level
    group: tuple = ()               # sentence or table it belongs to
    cell: tuple = ()                # (row, column) in a table

    @property
    def label(self) -> str:
        return " ".join(sorted(self.names))


@dataclass
class Table:
    slide: int
    id: tuple
    rows: list                      # texts
    items: dict = field(default_factory=dict)   # (r, c) -> Item


@dataclass
class Deck:
    items: list = field(default_factory=list)
    tables: list = field(default_factory=list)
    skipped: list = field(default_factory=list)
    slides: int = 0


def _shapes(shapes):
    for s in shapes:
        if hasattr(s, "shapes"):                    # a group
            yield from _shapes(s.shapes)
        else:
            yield s


def _para_text(p) -> str:
    """The paragraph without raised footnote marks."""
    out = []
    for r in p._p.iter():
        tag = r.tag.rsplit("}", 1)[-1]
        if tag == "t":
            pr = r.getparent().find("{*}rPr")
            if pr is not None and int(pr.get("baseline") or 0) > 0:
                continue
            if r.getparent().tag.endswith("}fld") and "slidenum" in (r.getparent().get("type") or ""):
                continue
            out.append(r.text or "")
        elif tag == "br":
            out.append(" ; ")
    return "".join(out)


def _phrases(masked: str):
    """Runs of naming words: 'EBITDA margin', 'revenue in North'. (start, end, words)"""
    toks = [(m.start(), m.end(), m.group()) for m in re.finditer(r"[A-Za-z][A-Za-z&'’]*|[^\sA-Za-z]", norm(masked))]
    out, cur, soft = [], None, False
    for a, b, w in toks:
        lw, s = w.lower(), stem(w)
        if not w[0].isalpha():
            if w in "-/&" and cur:
                continue
            cur, soft = None, False
        elif lw in BREAK:
            cur, soft = None, False
        elif lw in SOFT:
            soft = cur is not None
        else:
            if cur is None:
                cur = [a, b, set()]
                out.append(cur)
            cur[1] = b
            if s not in NEUTRAL and len(s) > 1:
                cur[2].add(s)
            soft = False
    return [(a, b, frozenset(w)) for a, b, w in out if w]


def _sentences(text: str):
    a = 0
    for m in re.finditer(r"(?<=[^\d\s][.!?])\s+(?=[A-Z₹$\d(])|(?<=\d[.!?])\s+(?=[A-Z])|\s*[;•|]\s*|\n", text):
        if re.search(r"\b(?:Rs|approx|vs|no)\.$", text[:m.start()], re.I):
            continue
        yield a, text[a:m.start()]
        a = m.end()
    yield a, text[a:]


# "higher than FY24", "(FY24: ...": a period only used for comparison
_BASE = re.compile(r"(\b(than|over|vs\.?|versus|against|from|since)|\()\s*$", re.I)
_BARE = {"day", "hour", "unit", "tonne", "ton", "km"}            # "3.8 days" still needs its caption
_PLAN_WORDS = {"budget", "target", "plan", "forecast", "guidance", "estimate"}
_ADDED = re.compile(r"\b(added|adding|opened|opening|new|additional|another|extra)\s*$", re.I)
_SHORT = re.compile(r"\b(quarter|month|week|half)\b", re.I)


def _read_sentence(text, slide, where, ctx, title_periods, unit, vocab, near="", gid=(), carry=()):
    """`carry`: the period named earlier in the same paragraph."""
    figs, periods, masked = scan(text)
    if not figs:
        return []
    phrases = _phrases(masked)
    known = [p for p in phrases if p[2] & _PLAN_WORDS or any(v <= p[2] for v in vocab)]
    pool = known or phrases
    used, out, last = set(), [], None
    named = [p for p in periods if p[2]]
    main = [p for p in named if not _BASE.search(text[:p[0]])]
    for i, f in enumerate(figs):
        lo = figs[i - 1].end if i else 0
        hi = figs[i + 1].start if i + 1 < len(figs) else len(text)
        after = [p for p in pool if p[0] >= f.end and p[0] < hi]
        prev = [p for p in pool if p[1] <= f.start]
        pick = None
        tail = re.sub(r"[\x00\s]+", " ", masked[f.end:after[0][0]]).strip().lower() if after else None
        if after and tail in ("", "of", "in", "as", "of the", "in the"):
            fresh = prev and prev[-1][0] >= lo and prev[-1] not in used
            if not fresh:
                pick = after[0]
                used.add(pick)
        if pick is None and prev:
            pick = prev[-1]
        if pick is None and after:
            pick = after[0]
        names = pick[2] if pick else frozenset()
        if near and names <= _BARE:
            names |= words(near)
        if last and names and names <= _PLAN_WORDS:             # "against a budget of ₹258 crore"
            names |= last.names
        # the period written closest to the figure
        lead = masked[lo:f.start].replace("\x00", " ").rstrip().lower()
        before = bool(re.search(r"\b(from|against|versus|vs\.?|compared (?:with|to)|over)\s*(?:₹|rs\.?|\$)?$", lead))
        nxt = [p for p in named if f.end <= p[0] < hi]
        # "from X in FY24 to Y": a period after the figure belongs to it when only small words sit between
        nxt = [p for p in nxt if not re.search(r"[,;]", text[f.end:p[0]]) and
               not ("(" in text[f.end:p[0]] and text[p[1]:p[1] + 1] != ")") and
               not re.search(r"\b(than|over|vs|versus|against|from|since)\b", text[f.end:p[0]], re.I) and
               len(re.findall(r"[A-Za-z]+", masked[f.end:p[0]])) <= 4]
        prv = [p for p in named if p[1] <= f.start and (p in main or p[0] >= lo)]
        cagr = bool(re.search(r"\bcagr\b", text, re.I)) and f.kind == "pct"
        rng = ()
        if cagr and len({p[2] for p in named}) == 2:
            ys = sorted({p[2] for p in named})
            rng = (ys[0], ys[1]) if all(y.isdigit() for y in ys) else ()
        if nxt:
            per, sure = {nxt[0][2]}, True
        elif prv and not before:
            per, sure = {prv[-1][2]}, True
        elif before and named:
            base = last.periods if last else {named[-1][2]}
            per, sure = {_back(x) for x in base}, False
        elif main and not before:
            per, sure = {max(p[2] for p in main)}, len(main) == 1
        elif carry and not before:
            per, sure = set(carry), False
        elif near and period_names(near):
            per, sure = set(period_names(near)[:1]), True
        elif before and len(title_periods) == 1:
            per, sure = {_back(next(iter(title_periods)))}, False
        else:
            per, sure = (set(title_periods), False) if len(title_periods) == 1 else (set(), False)
        if _SHORT.search(text) and per and all(x.isdigit() for x in per):
            per, sure = {"part of " + next(iter(per))}, False       # "for the quarter": never the full year
        seg = text[lo:f.start] + " " + text[f.end:min(hi, f.end + 25)]
        growth = f.kind in ("pct", "bps") and bool(_GROW.search(seg)) and \
            not (f.kind == "pct" and re.search(r"\b(to|at|of)\s*$", text[lo:f.start]) and not
                 re.search(r"\b(growth|cagr|increase|decline|rise|drop|fall)\b[^.]{0,25}\bof\s*$", text[lo:f.start], re.I))
        if f.scale is None and f.kind == "num" and f.cur and unit[1]:
            f.scale = unit[1]
        head = f"{near.strip()} | " if near else ""             # a big number is shown with its caption
        it = Item(slide, where, f, head + text.strip(), (0, 0), names, ctx, frozenset(per), sure,
                  growth=growth, falling=bool(_FALL.search(text[lo:f.start])), range_=rng, before=before,
                  qoq=bool(re.search(r"\bq-?o-?q\b|sequential|quarter[- ]on[- ]quarter", text, re.I)),
                  cagr=cagr, added=bool(_ADDED.search(text[lo:f.start])), group=gid)
        pad = len(text) - len(text.lstrip()) - len(head)
        it.span = (f.start - pad, f.end - pad)
        out.append(it)
        last = it
    return out


def _paragraph(text, slide, where, ctx, title_periods, unit, vocab, near, gid):
    out, carry = [], ()
    for off, sent in _sentences(text):
        out += _read_sentence(sent, slide, where, ctx, title_periods, unit, vocab, near, gid + (off,), carry)
        carry = period_names(sent)[-1:] or carry
    return out


def _back(p: str) -> str:
    head, _, y = p.rpartition(" ")
    return f"{head} {int(y) - 1}".strip() if y.isdigit() else p


def _table(shape, slide, ctx, title_periods, unit, deck, vocab):
    rows = [[c.text.strip() for c in r.cells] for r in shape.table.rows]
    if len(rows) < 2:
        return
    tid = (slide, "table", shape.shape_id)
    t = Table(slide, tid, rows)
    hdr_unit = unit_hint(rows[0][0])
    unit = (hdr_unit[0] or unit[0], hdr_unit[1] or unit[1])
    for r, row in enumerate(rows):
        for c, txt in enumerate(row):
            figs, pers, masked = scan(txt)
            if not figs and r and c and re.fullmatch(r"(?:19|20)\d\d", txt):
                figs = [Fig(txt, 0, 4, float(txt))]         # 2010 inside a table body is a value
            if not figs or not r:
                continue
            if c == 0 or re.search(r"[A-Za-z]{3,}", masked) and len(words(txt)) > 1:
                deck.items += _read_sentence(txt, slide, "table", ctx, title_periods, unit, vocab, gid=(tid, r, c))
                continue
            f, head, lab = figs[0], rows[0][c], row[0]
            cu, sc = unit_hint(head)
            lu = unit_hint(lab)
            both = f"{lab} | {head}"
            if f.kind == "num" and re.search(r"%", both):
                f.kind = "pct"
            elif f.kind == "num" and re.search(r"\bbps\b", both, re.I):
                f.kind = "bps"
            if f.kind == "num" and f.scale is None:
                f.scale = sc or lu[1] or unit[1]
                f.cur = f.cur or cu or lu[0] or unit[0]
            per = period_names(both)
            chg = bool(_GROW.search(head)) or bool(re.search(r"growth", lab, re.I))
            it = Item(slide, "table", f, f"{lab} | {head} | {txt}", (0, 0), words(both), ctx,
                      frozenset(per[:1] or (title_periods if len(title_periods) == 1 else ())), bool(per),
                      structured=True, growth=chg and f.kind in ("pct", "bps"), group=tid, cell=(r, c))
            a = len(lab) + len(head) + 6 + f.start
            it.span = (a, a + f.end - f.start)
            t.items[(r, c)] = it
            deck.items.append(it)
    deck.tables.append(t)


def _decimals(v: float, fmt: str) -> int:
    m = re.search(r"0\.(0+)", fmt or "")
    if m:
        return len(m.group(1))
    if fmt and re.search(r"0", fmt) and fmt != "General":
        return 0
    return min(6, len(repr(round(v, 6)).partition(".")[2].rstrip("0")))


def _chart(shape, slide, ctx, title_periods, unit, deck):
    ch = shape.chart
    title = ch.chart_title.text_frame.text if ch.has_title and ch.chart_title.has_text_frame else ""
    axis = ""
    try:
        if ch.value_axis.has_title:
            axis = ch.value_axis.axis_title.text_frame.text
    except ValueError:
        pass                                        # pie charts have no axis
    cu, sc = unit_hint(f"{title} {axis}")
    unit = (cu or unit[0], sc or unit[1])
    for plot in ch.plots:
        cats = [str(c) for c in plot.categories]
        for s in plot.series:
            name = "" if re.fullmatch(r"Series\s*\d+", s.name or "") else (s.name or "")
            fmt = s._element.findtext(".//{*}numCache/{*}formatCode") or "General"
            for cat, v in zip(cats, s.values):
                if v is None:
                    continue
                both = f"{name} | {cat}"
                pct = "%" in fmt or "%" in f"{title} {axis} {name}"
                num = v * 100 if "%" in fmt else v
                su = unit_hint(name)
                f = Fig("", 0, 0, num, _decimals(num, fmt), None if pct else su[1] or unit[1],
                        "pct" if pct else "num", None if pct else su[0] or unit[0], num < 0)
                f.raw = f"{num:,.{f.decimals}f}" + ("%" if pct else "")
                per = period_names(both)
                names = words(both)
                if not words(name):
                    names |= words(title)
                txt = " | ".join(x for x in (name or title, cat, f.raw) if x)
                deck.items.append(Item(slide, "chart", f, txt, (len(txt) - len(f.raw), len(txt)), names,
                                       ctx | words(title), frozenset(per[:1] or title_periods if per or len(title_periods) == 1 else ()),
                                       bool(per), structured=True,
                                       growth=pct and bool(re.search(r"growth|yoy", f"{name} {title}", re.I)),
                                       group=(slide, "chart", shape.shape_id)))


def read(path, vocab) -> Deck:
    """`vocab`: the item names the workbooks use, as word sets."""
    from pptx import Presentation
    prs = Presentation(str(path))
    deck = Deck()
    for n, slide in enumerate(prs.slides, 1):
        deck.slides = n
        shapes = list(_shapes(slide.shapes))
        title_shape = slide.shapes.title
        title = title_shape.text_frame.text if title_shape is not None else ""
        ctx = words(title)
        title_periods = frozenset(period_names(title))
        captions = [s.text_frame.text for s in shapes if s.has_text_frame]
        unit = (None, None)
        for t in [title] + captions:
            m = re.search(r"\((?:[^()]*)\)|^\s*(?:all )?(?:figures|amounts|values)?\s*in\s+.*|₹\s*(?:in )?(?:crore|cr|lakh|mn|million)\b", t, re.I)
            if m and unit[1] is None and not re.search(r"\d", m.group()):
                unit = unit_hint(m.group())
        boxes = []
        for s in shapes:
            if s.has_text_frame:
                boxes.append((s, [_para_text(p) for p in s.text_frame.paragraphs]))
        for s in shapes:
            if getattr(s, "has_table", False) and s.has_table:
                _table(s, n, ctx, title_periods, unit, deck, vocab)
            elif getattr(s, "has_chart", False) and s.has_chart:
                before = len(deck.items)
                try:
                    _chart(s, n, ctx, title_periods, unit, deck)
                except (ValueError, KeyError, AttributeError):
                    pass                            # a chart type python-pptx cannot read
                if len(deck.items) == before:
                    deck.skipped.append(f"Slide {n}: a chart of a type that could not be read.")
            elif s._element.tag.endswith("}graphicFrame"):
                deck.skipped.append(f"Slide {n}: SmartArt or an embedded object. Its numbers are not read.")
            elif s._element.tag.endswith("}pic"):
                deck.skipped.append(f"Slide {n}: a picture. Numbers inside pictures are not read.")
        for s, paras in boxes:
            if s.is_placeholder and s.placeholder_format.type in (13, 15, 16):
                continue                                    # slide number, footer, date
            whole = " ".join(paras).strip()
            if re.fullmatch(r"\d{1,3}", whole) and int(whole) == n:
                continue                                    # a page number typed by hand
            for i, text in enumerate(paras):
                near = ""
                figs, _, masked = scan(text)
                if figs and all(p[2] <= _BARE for p in _phrases(masked)):
                    near = _nearby(s, paras, i, boxes, title_shape)
                deck.items += _paragraph(text, n, "text", ctx, title_periods, unit, vocab, near, (n, s.shape_id, i))
        if slide.has_notes_slide and slide.notes_slide.notes_text_frame is not None:
            for i, p in enumerate(slide.notes_slide.notes_text_frame.paragraphs):
                deck.items += _paragraph(_para_text(p), n, "notes", ctx, title_periods, unit, vocab, "", (n, "notes", i))
    return deck


def _nearby(shape, paras, i, boxes, title_shape) -> str:
    """The caption of a big number: the next line, the line above, or the closest box."""
    for j in (i + 1, i - 1):
        if 0 <= j < len(paras) and _phrases(scan(paras[j])[2]) and not scan(paras[j])[0]:
            return paras[j]
    best, dist = "", 1.6e6                                  # about 1.7 inches
    cx, cy = shape.left + shape.width / 2, shape.top + shape.height / 2
    for s, ps in boxes:
        t = " ".join(ps)
        if s is shape or (title_shape is not None and s.shape_id == title_shape.shape_id) or scan(t)[0] or not words(t):
            continue
        d = abs(s.left + s.width / 2 - cx) + abs(s.top + s.height / 2 - cy)
        if d < dist:
            best, dist = t, d
    return best
