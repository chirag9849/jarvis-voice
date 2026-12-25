"""Read a workbook into labelled values.

The idea comes from Second Brain's model check: a number means nothing on its own, so every
numeric cell carries its row label, its column heading, its period and its unit. Files are
opened read only and never saved.
"""
from __future__ import annotations

import re
import warnings
from dataclasses import dataclass, field
from datetime import date, datetime
from pathlib import Path

from .numbers import period_names, unit_hint, words

_RATIO = re.compile(r"%|margin|growth|percent|\brate\b|yield|\bcagr\b|\bshare\b|\bro[ce]e?\b", re.I)

_COUNT = re.compile(r"\b(head\s?count|employees|staff strength|stores|outlets|customers|users|clients|beds|dealers|branches|"
                    r"plants|units|days|orders|transactions|subscribers|members|per |ratio|multiple|turns|times)\b|\(x\)|\(no|\(#|/", re.I)


@dataclass
class BCell:
    book: str
    sheet: str
    addr: str
    value: float                    # as stored
    label: str                      # for the report: "Revenue, FY25"
    key: frozenset                  # words of its row label and column heading
    context: frozenset              # words of its section and sheet name
    periods: frozenset
    row: tuple                      # same item, other periods share this
    kind: str = "num"               # num or pct (value then held in percent)
    scale: float | None = None
    cur: str | None = None
    shown: str = ""

    @property
    def place(self) -> str:
        return f"{self.sheet}!{self.addr}"


@dataclass
class Book:
    cells: list = field(default_factory=list)
    warnings: list = field(default_factory=list)


def _is_num(v) -> bool:
    return isinstance(v, (int, float)) and not isinstance(v, bool) and v == v


def _yearish(v) -> bool:
    return _is_num(v) and float(v).is_integer() and 1990 <= v <= 2100


def _head_text(v) -> str:
    if isinstance(v, (datetime, date)):
        return f"{v.day:02d}/{v.month:02d}/{v.year}"
    return str(int(v)) if _yearish(v) else str(v).strip()


def show(v: float, pct: bool, scale=None, cur=None) -> str:
    if pct:
        return f"{v:,.2f}".rstrip("0").rstrip(".") + "%"
    s = f"{v:,.2f}".rstrip("0").rstrip(".") if abs(v) < 1e15 else f"{v:g}"
    name = {1e12: " trillion", 1e9: " billion", 1e7: " crore", 1e6: " million", 1e5: " lakh", 1e3: " thousand"}
    return ({"INR": "₹", "USD": "$", "EUR": "€", "GBP": "£"}.get(cur, "") + s + name.get(scale, "")).replace("₹-", "-₹")


def load(paths) -> Book:
    out = Book()
    for p in paths:
        _load_one(Path(p), out)
    return out


def _load_one(path: Path, out: Book) -> None:
    import openpyxl
    with warnings.catch_warnings():
        warnings.simplefilter("ignore")
        wb = openpyxl.load_workbook(path, data_only=True)
        wf = openpyxl.load_workbook(path, data_only=False, read_only=True)
    unsaved = 0
    # a hidden sheet is often an old version: a number found only there does not "agree"
    hidden = [ws.title for ws in wb.worksheets if ws.sheet_state != "visible"]
    if hidden:
        out.warnings.append(f"{path.name}: hidden sheets were skipped: {', '.join(hidden)}.")
    for ws in wf.worksheets:
        if ws.title in hidden:
            continue
        vals = wb[ws.title]
        for row in ws.iter_rows():
            for c in row:
                if c.data_type == "f" and vals.cell(c.row, c.column).value is None:
                    unsaved += 1
    wf.close()
    if unsaved:
        out.warnings.append(f"{path.name}: {unsaved} formulas have no saved result, so they could not be "
                            "compared. Open the file in Excel, save it, and run again.")
    for ws in wb.worksheets:
        if ws.title in hidden:
            continue
        merged = {}
        for rng in ws.merged_cells.ranges:
            top = ws.cell(rng.min_row, rng.min_col).value
            for r in range(rng.min_row, rng.max_row + 1):
                for c in range(rng.min_col, rng.max_col + 1):
                    merged[(r, c)] = top
        heads: dict[int, list] = {}         # column -> [(row, text)], one or two lines of heading
        section, sheet_unit, last_num_row = "", unit_hint(ws.title), 0
        for row in ws.iter_rows():
            items = [(c, c.value if c.value is not None else merged.get((c.row, c.column))) for c in row]
            items = [(c, v) for c, v in items if v is not None and v != ""]
            if not items:
                continue
            r = items[0][0].row
            nums = [v for _, v in items if _is_num(v)]
            header = (nums and len(nums) >= 2 and all(_yearish(v) for v in nums)) or not nums
            if header:
                texts = [(c, _head_text(v)) for c, v in items]
                if len(texts) == 1 or len({t for _, t in texts}) == 1:
                    t = texts[0][1]
                    u = unit_hint(t)
                    sheet_unit = (u[0] or sheet_unit[0], u[1] or sheet_unit[1])
                    if last_num_row or not heads:
                        section = t
                    if len(texts) == 1:
                        continue
                u = unit_hint(texts[0][1])              # "₹ crore" in the corner covers the table
                if u[1] and texts[0][0].column == 1:
                    sheet_unit = (u[0] or sheet_unit[0], u[1])
                for c, t in texts:
                    old = heads.get(c.column, [])
                    heads[c.column] = ([old[-1]] if old and old[-1][0] == r - 1 and last_num_row < old[-1][0] else []) + [(r, t)]
                continue
            last_num_row = r
            left, left_col = [], 0
            for c, v in items:
                if isinstance(v, (str, datetime, date)) or (not left and _yearish(v) and c is items[0][0]):
                    if not any(_is_num(x) and not _yearish(x) for y, x in items if y.column < c.column):
                        left.append(_head_text(v))
                        left_col = c.column
            row_label = " ".join(left)
            for c, v in items:
                if not _is_num(v) or c.column <= left_col:
                    continue
                col_label = " ".join(t for _, t in heads.get(c.column, []))
                both = f"{row_label} | {col_label}"
                fmt = c.number_format or ""
                pct = "%" in fmt or (bool(_RATIO.search(both)) and "%" in both) or \
                    (bool(re.search(r"margin|growth|cagr", both, re.I)) and abs(v) <= 1.5)
                val = float(v)
                if pct and ("%" in fmt or abs(v) <= 1):
                    val *= 100
                cur, scale = None, None
                if not pct:
                    for t in (row_label, col_label, fmt.replace('"', "")):
                        u = unit_hint(t)
                        cur, scale = cur or u[0], scale or u[1]
                    if not _COUNT.search(both):             # "₹ crore" over the sheet is not for people or shops
                        cur, scale = cur or sheet_unit[0], scale or sheet_unit[1]
                per = period_names(both) or period_names(section) or period_names(ws.title)
                key = words(both)
                name = ", ".join(x for x in (row_label, col_label) if x) or ws.title
                out.cells.append(BCell(path.name, ws.title, c.coordinate, val, name, key,
                                       words(section) | words(ws.title), frozenset(per),
                                       (path.name, ws.title, key), "pct" if pct else "num", scale, cur,
                                       show(val, pct, scale, cur)))
    wb.close()
