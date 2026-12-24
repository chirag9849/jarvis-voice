"""Control mode: the cells of an open Excel sheet, through Excel itself. (Out of control_hands.py, 2026-12-22, attack 7.)

An account number put in as a number loses its zeros and every digit after the fifteenth, and an undo that wrote the
bare text back did the same to what he had. So such a value goes in as text, what a cell held is kept with its format
and its apostrophe, and after each step the cell is read again: the box says what Excel really shows."""
from __future__ import annotations

import re

from . import control_words

_NUMBER = re.compile(r"\s*[+-]?[\d.,]+\s*%?\s*")
_KIND = r"(?:sheet|file|workbook|excel|tab|wali|wala|wale|vali|vala|vale)"


def as_text(value: str) -> bool:
    """Would Excel lose digits of this: a zero in front, more than fifteen of them, the + of a phone number?"""
    v = re.sub(r"[\s-]", "", value) if re.fullmatch(r"\+?\d[\d\s-]*\d", value.strip()) else value.strip()
    if not re.fullmatch(r"\+?\d+", v) or re.fullmatch(r"\s*\d+(?:-\d+)+\s*", value) and len(v) < 10:
        return False
    digits = v.lstrip("+")
    return len(digits) > 15 or len(digits) > 1 and digits[0] == "0" or v[0] == "+" and len(digits) >= 10


def _number(v: str) -> float | None:
    try:
        n = float(re.sub(r"[,\s%]", "", v))
        return n / 100 if v.strip().endswith("%") else n
    except ValueError:
        return None


def same(value: str, got: str) -> bool:
    """Does a cell that gives `got` hold what was put in?"""
    v = value[1:] if value.startswith("'") else value
    if v.startswith("="):
        return got.startswith("=")
    a, b = _number(v), _number(got)
    if got == v or as_text(v):
        return got == v
    return a is not None and b is not None and abs(a - b) <= 1e-9 * max(1.0, abs(a))


def _plain(text: str) -> str:
    return " ".join(re.findall(r"[^\W_]+", control_words.roman(text).lower()))


def named(places: list[tuple[str, str]], here: tuple[str, str], said: str, value: str) -> list[tuple[str, str]]:
    """The other workbook or sheet that his words name ("put 500 in B4 of the budget"), [] when they name none or the
    one in front. places: every open (workbook, sheet); its first one of a workbook is the sheet in front there."""
    now, val = _plain(said), set(_plain(value).split())

    def says(name: str) -> bool:
        words = [w for w in _plain(re.sub(r"\.\w{2,5}$", "", name)).split() if len(w) > 2 and w not in ("sheet", "copy", "final", "new", "book", "the")]
        return any(w not in val and re.search(
            rf"\b(?:in|of|on|from)(?: (?:the|my|that|other))*(?: \w+)? {re.escape(w)}\b|\b{re.escape(w)}(?: \w+)? (?:{_KIND}|mein|me|main|ki|ka|ke)\b|"
            rf"\b{_KIND} (?:called |named )?{re.escape(w)}\b", now) for w in words)
    if says(here[0]) or says(here[1]):
        return []
    sheets = [p for p in places if p[0] == here[0] and p != here and says(p[1])]
    books = list({p[0]: p for p in reversed(places) if p[0] != here[0] and says(p[0])}.values())
    return sheets or books


def headings(hwnd: int, cols: list[str], last: int, x=None) -> dict | None:
    """{column: titlemask.head_kind of the lowest such heading above row `last`} of the sheet in this window;
    None: Excel can't be asked (a cell is being edited, or it is another Excel)."""
    from . import titlemask
    if x is None:
        import comtypes.client
        x = comtypes.client.GetActiveObject("Excel.Application", dynamic=True)
    sheet = next((w.ActiveSheet for w in x.Windows if int(w.Hwnd) == int(hwnd)), None)
    if sheet is None:
        return None
    out = {}
    for c in cols:
        v = sheet.Range(f"{c}1:{c}{max(2, min(last, 20_000))}").Value2
        kinds = [k for r in v if isinstance(r[0], str) and (k := titlemask.head_kind(" ".join(r[0].split())))]
        if kinds:
            out[c] = kinds[-1]
    return out


class Cells:
    """One sheet in Excel, the one in front unless on() took another. Values are the formulas as typed."""

    def __init__(self, x, sheet=None):
        self.x, self.sheet = x, sheet if sheet is not None else x.ActiveSheet

    def where(self) -> tuple[str, str]:
        return str(self.sheet.Parent.Name), str(self.sheet.Name)

    def places(self) -> list[tuple[str, str]]:
        """Every open (workbook, sheet), the sheet in front first in its workbook."""
        out = []
        for b in self.x.Workbooks:
            first = str(b.ActiveSheet.Name)
            out += [(str(b.Name), n) for n in [first, *(str(s.Name) for s in b.Worksheets if str(s.Name) != first)]]
        return out

    def on(self, where: tuple[str, str]) -> "Cells | None":
        for b in self.x.Workbooks:
            for s in b.Worksheets if str(b.Name) == where[0] else ():
                if str(s.Name) == where[1]:
                    return Cells(self.x, s)
        return None

    def ready(self) -> bool:
        try:
            return bool(self.x.Ready) and bool(self.x.Interactive)
        except Exception:
            return False                             # a cell is being edited

    def read(self, area: str) -> list[str]:
        v = self.sheet.Range(area).Formula
        return [str(r[0] or "") for r in v] if isinstance(v, tuple) else [str(v or "")]

    def shown(self, cell: str) -> str:
        return str(self.sheet.Range(cell).Text or "")

    def write(self, area: str, values: list[str]) -> None:
        """As he would type it: "5/1/2027" is the day that his Windows takes it for."""
        rng = self.sheet.Range(area)
        for i, v in enumerate(values, 1):
            c = rng.Cells(i, 1)
            if v.startswith("="):
                c.Formula = v
            else:
                c.FormulaLocal = v

    def fill_down(self, area: str) -> None:
        """The first cell into the ones below it: what it holds and how its number looks, not its colours."""
        rng = self.sheet.Range(area)
        top = rng.Cells(1, 1)
        rng.NumberFormat = top.NumberFormat
        if top.HasFormula:
            rng.FormulaR1C1 = top.FormulaR1C1
        else:
            rng.Formula = ("'" if top.PrefixCharacter else "") + str(top.Formula or "")

    def snap(self, area: str) -> list[tuple]:
        """What each cell holds, whole: (its formula, is it text, its apostrophe, its number format)."""
        rng = self.sheet.Range(area)
        vals, value2 = self.read(area), rng.Value2
        value2 = [r[0] for r in value2] if isinstance(value2, tuple) else [value2]
        form, pre = rng.NumberFormat, rng.PrefixCharacter       # None when they differ in it
        out = []
        for i, (v, v2) in enumerate(zip(vals, value2), 1):
            c = rng.Cells(i, 1) if form is None or pre is None else None
            f, p = (c.NumberFormat, c.PrefixCharacter) if c is not None else (form, pre)
            out.append((v, isinstance(v2, str) and not v.startswith("="), str(p or ""), str(f or "General")))
        return out

    def held(self, cell: str) -> str:
        """Why he is asked before what this cell holds is written over; "" when it is a plain value that restore()
        brings back whole."""
        try:
            b, c = self.sheet.Parent, self.sheet.Range(cell)
            if self.sheet.ProtectContents:
                return "the sheet is protected"
            if b.MultiUserEditing or re.match(r"https?:", str(b.FullName), re.I):
                return "the workbook is shared or online"
            was, v2 = str(c.Formula or ""), c.Value2
            if c.HasFormula or was.startswith("="):
                return "it holds a formula"
            if isinstance(v2, int) and not isinstance(v2, bool) and was.startswith("#"):
                return "it holds an error of Excel's"
            f = c.Font                               # None: not the same in all of its text
            if isinstance(v2, str) and None in (f.Name, f.Size, f.Color, f.Bold, f.Italic, f.Underline, f.Strikethrough):
                return "a part of its text looks different, and undo couldn't bring that back"
        except Exception:
            return "I can't tell whether undo could bring it back"
        return ""

    def restore(self, area: str, was: list[tuple]) -> bool:
        """Put back, then read again: is it really as it was?"""
        rng = self.sheet.Range(area)
        for i, (v, text, pre, form) in enumerate(was, 1):
            c = rng.Cells(i, 1)
            c.NumberFormat = form
            c.Formula = "'" + v if v and (pre or text and form != "@" and not re.fullmatch(r"[^\W\d_][^\W_ ]*(?: [^\W_]+)*", v)) else v
        return [(v, t, f) for v, t, _, f in self.snap(area)] == [(v, t, f) for v, t, _, f in was]

    def last_row(self, cell: str) -> int:
        """The last row of the table this cell belongs to or touches."""
        rng = self.sheet.Range(cell)
        for c in (rng, rng.Offset(0, -1) if rng.Column > 1 else rng, rng.Offset(0, 1)):
            reg = c.CurrentRegion
            if reg.Rows.Count > 1:
                return int(reg.Row + reg.Rows.Count - 1)
        return int(rng.Row)
