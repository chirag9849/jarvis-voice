"""Control mode: the cells of an open Excel sheet, through Excel itself. (Out of control_hands.py, 2026-12-22, attack 7.)

An account number put in as a number loses its zeros and every digit after the fifteenth, and an undo that wrote the
bare text back did the same to what he had. So such a value goes in as text, what a cell held is kept with its format
and its apostrophe, and after each step the cell is read again: the box says what Excel really shows."""
from __future__ import annotations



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


