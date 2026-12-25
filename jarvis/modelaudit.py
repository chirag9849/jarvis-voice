"""Check a finance Excel model and write a one-page HTML report (2026-12-25, from his model-audit
prototype). Plain rules on the PC: no model, no network. The workbook is only read.

jarvis.filecheck runs this as `python -m jarvis.modelaudit report.html model.xlsx` with a Python
that has openpyxl (Jarvis's own has not). It prints one line of JSON: how many of each kind, or
{"failed": exception's class}."""
import ast, html, io, json, operator, re, sys
from collections import Counter
from datetime import date, time
from pathlib import Path
from openpyxl import load_workbook
from openpyxl.styles.numbers import is_date_format
from openpyxl.formula.tokenizer import Tokenizer
from openpyxl.utils import get_column_letter as L, column_index_from_string as N

REF = re.compile(r"(?<![A-Za-z_\d.])(\$?)([A-Z]{1,3})(\$?)(\d+)(?![\d(A-Za-z_!])")
SUM = re.compile(r"SUM\(\$?([A-Z]{1,3})\$?(\d+):\$?([A-Z]{1,3})\$?(\d+)\)", re.I)
ERR = re.compile(r"#(REF!|DIV/0!|VALUE!|NAME\?|N/A|NUM!|NULL!)")
EXT = re.compile(r"\[[^\]]+\][^!]*!")
YEAR_TEXT = re.compile(r"(?:(?:FY|CY)\s?'?(?:20)?\d\d|(?:19|20)\d\d)[AEFPB]?", re.I)
OPS = {ast.Add: operator.add, ast.Sub: operator.sub, ast.Mult: operator.mul, ast.Div: operator.truediv}

def is_f(v): return isinstance(v, str) and v.startswith("=")
def is_n(v): return isinstance(v, (int, float)) and not isinstance(v, bool)

def shape(c):
    """Formula with references made relative, so copied formulas look the same."""
    def rel(m):
        col = m[2] if m[1] else f"C[{N(m[2]) - c.column}]"
        row = m[4] if m[3] else f"R[{int(m[4]) - c.row}]"
        return col + row
    return REF.sub(rel, c.value)

def value(wb, ws, ref, seen=()):
    """Number in a cell; works out simple + - * / SUM formulas. None if unknown."""
    v = ws[ref].value
    if v is None: return 0
    if is_n(v): return v
    key = (ws.title, ref)
    if not is_f(v) or key in seen or len(seen) > 200: return None
    seen += (key,)
    def cell(sheet, r):
        x = value(wb, sheet, r, seen)
        if x is None: raise ValueError
        return f"({x!r})"
    def total(m):
        return "(" + "+".join(cell(ws, f"{L(c)}{r}") for r in range(int(m[2]), int(m[4]) + 1)
                              for c in range(N(m[1]), N(m[3]) + 1)) + ")"
    def walk(n):
        if isinstance(n, ast.Constant) and is_n(n.value): return n.value
        if isinstance(n, ast.BinOp) and type(n.op) in OPS: return OPS[type(n.op)](walk(n.left), walk(n.right))
        if isinstance(n, ast.UnaryOp) and isinstance(n.op, ast.USub): return -walk(n.operand)
        raise ValueError
    try:
        text = SUM.sub(total, v[1:])
        text = re.sub(r"(?:'([^']+)'|(\b\w+))!\$?([A-Z]+)\$?(\d+)",
                      lambda m: cell(wb[m[1] or m[2]], m[3] + m[4]), text)
        text = REF.sub(lambda m: cell(ws, m[2] + m[4]), text)
        return walk(ast.parse(text, mode="eval").body)
    except ZeroDivisionError: return "#DIV/0!"
    except Exception: return None

def year_or_date(wb, ws, cached, c):
    v = cached[ws.title][c.coordinate].value if is_f(c.value) else c.value
    if v is None:                        # a formula with no saved result
        if is_date_format(c.number_format): return True
        v = value(wb, ws, c.coordinate)
    if isinstance(v, (date, time)): return True
    if isinstance(v, str): return bool(YEAR_TEXT.fullmatch(v.strip()))
    return is_n(v) and v == int(v) and 1900 <= v <= 2100

def heading(wb, ws, cached, line):
    """A row or column of years or dates, two at least: =B1+1 there is no line left out of a total."""
    held = [c for c in line if is_n(c.value) or is_f(c.value) or isinstance(c.value, date)]
    return len(held) >= 2 and all(year_or_date(wb, ws, cached, c) for c in held)

def row_total(c):
    """=SUM of cells to its left in its own row."""
    m = SUM.fullmatch(c.value[1:])
    return bool(m) and int(m[2]) == int(m[4]) == c.row and N(m[3].upper()) < c.column

class Found(list):
    balance = False                      # were a balance sheet's totals found and compared?

def audit(path):
    data = Path(path).read_bytes()
    wb = load_workbook(io.BytesIO(data))
    cached = load_workbook(io.BytesIO(data), data_only=True)
    out = []
    balance = False
    def add(sev, kind, ws, cell, why):
        out.append(dict(severity=sev, kind=kind, sheet=ws.title, cell=cell,
                        formula=str(ws[cell].value), why=why))
    for ws in wb.worksheets:
        labels = {}
        for row in ws.iter_rows():
            first = next((c for c in row if isinstance(c.value, str) and c.value.strip() and not is_f(c.value)), None)
            if first: labels[first.value.strip().lower().replace("&", "and")] = (first.row, first.column)
            for c in row:
                v, at = c.value, c.coordinate
                seen = cached[ws.title][at].value
                if is_f(v):
                    nums = [t.value for t in Tokenizer(v).items if t.type == "OPERAND" and t.subtype == "NUMBER"
                            and float(t.value) not in (0, 1, 12, 100)]
                    if nums: add("Medium", "hardcode", ws, at, f"Number {', '.join(nums)} is typed into the formula; changing the inputs will not change it.")
                    if EXT.search(v): add("Medium", "external", ws, at, "Links to another file, which can be missing or out of date.")
                    for m in SUM.finditer(v):
                        c1, r1, c2, r2 = N(m[1]), int(m[2]), N(m[3]), int(m[4])
                        if c1 == c2: edges = [(r1 - 1, c1), (r2 + 1, c1)]
                        elif r1 == r2: edges = [(r1, c1 - 1), (r1, c2 + 1)]
                        else: continue
                        for r, k in edges:
                            if r < 1 or k < 1 or (r, k) == (c.row, c.column): continue
                            x = ws.cell(r, k).value
                            year = is_n(x) and x == int(x) and 1900 <= x <= 2100
                            line = ws[r] if c1 == c2 else ws[L(k)]
                            if (is_n(x) and not year) or (is_f(x) and "SUM(" not in x.upper()
                                                          and not heading(wb, ws, cached, line)):
                                add("High", "sum", ws, at, f"SUM stops next to {L(k)}{r}, which holds a number; a line may be left out of the total.")
                if isinstance(v, str) and (ERR.search(v) or ERR.fullmatch(str(seen)) or (is_f(v) and seen is None and value(wb, ws, at) == "#DIV/0!")):
                    add("High", "error", ws, at, "Shows or refers to an Excel error, which spreads to every cell that uses it.")
            # row checks: skip text, and anything before the first formula
            forms = [c for c in row if is_f(c.value)]
            if len(forms) < 2: continue
            for c in row:
                if is_n(c.value) and c.column > forms[0].column:
                    add("High", "overwritten", ws, c.coordinate, "A typed number sits in a row of formulas; it will not update.")
            # a total at the end of the row is meant to differ
            end = [c for c in row if is_f(c.value) or is_n(c.value)][-1]
            kin = [c for c in forms if not (c is end and row_total(c))]
            if len(kin) < 2: continue
            pattern, count = Counter(shape(c) for c in kin).most_common(1)[0]
            if count < 2 or count * 2 <= len(kin): continue
            for c in kin[1:]:
                head = str(ws.cell(1, c.column).value).lower()
                if shape(c) != pattern and "total" not in head and not any(
                        f["sheet"] == ws.title and f["cell"] == c.coordinate for f in out):
                    add("High", "inconsistent", ws, c.coordinate, "Formula differs from the others in this row.")
        assets = labels.get("total assets")
        claims = [labels[k] for k in ("total liabilities and equity", "total equity and liabilities") if k in labels]
        if not claims and {"total liabilities", "total equity"} <= labels.keys():
            claims = [labels["total liabilities"], labels["total equity"]]
        if assets and claims:
            rows = [assets] + claims
            for k in range(max(col for _, col in rows) + 1, ws.max_column + 1):
                cells = [f"{L(k)}{r}" for r, _ in rows]
                if not any(is_n(ws[x].value) or is_f(ws[x].value) for x in cells): continue
                balance = True
                vals = [cached[ws.title][x].value for x in cells]
                vals = [v if is_n(v) else value(wb, ws, x) for x, v in zip(cells, vals)]
                if not all(is_n(v) for v in vals):
                    add("Low", "unchecked", ws, cells[0], "Balance could not be worked out; open and save in Excel, then rerun.")
                elif abs(vals[0] - sum(vals[1:])) > 0.5:
                    add("High", "balance", ws, cells[0], f"Balance sheet is out by {vals[0] - sum(vals[1:]):,.2f}.")
    found = Found(sorted(out, key=lambda f: ["High", "Medium", "Low"].index(f["severity"])))
    found.balance = balance
    return found

def report(path, found):
    e = html.escape
    keys = ("severity", "sheet", "cell", "formula", "why")
    rows = "".join("<tr class='%s'>%s</tr>" % (f["severity"], "".join(
        f"<td data-l='{k}'>{e(f[k])}</td>" for k in keys)) for f in found)
    n = Counter(f["severity"] for f in found)
    unbalanced = "" if found.balance else ("<p><strong>The balance sheet was not checked: no rows for total "
        "assets and total liabilities and equity were found.</strong></p>")
    return f"""<!doctype html><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<meta http-equiv="Content-Security-Policy" content="default-src 'none'; style-src 'unsafe-inline'">
<title>Model audit</title><style>
body{{margin:0;padding:24px;font:15px system-ui,sans-serif;color:#1d232b}}h1{{margin:0 0 4px;overflow-wrap:anywhere}}
table{{width:100%;border-collapse:collapse;margin-top:16px}}td,th{{text-align:left;vertical-align:top;padding:8px;border-bottom:1px solid #ddd;overflow-wrap:anywhere}}
td:nth-child(4){{font-family:Consolas,monospace}}.High td:first-child{{color:#b00020;font-weight:700}}.Medium td:first-child{{color:#a35c00;font-weight:700}}
@media(max-width:700px){{body{{padding:12px}}thead{{display:none}}table,tbody,tr,td{{display:block}}tr{{border:1px solid #ddd;border-radius:8px;margin-bottom:10px}}
td{{border:0;padding:4px 10px}}td::before{{content:attr(data-l) ": ";color:#777;font:12px system-ui}}}}</style>
<h1>Model audit: {e(Path(path).name)}</h1>
<p>{len(found)} findings: {n["High"]} high, {n["Medium"]} medium, {n["Low"]} low. No finding does not prove the model is right.</p>
{unbalanced}
<table><thead><tr>{"".join(f"<th>{k.title()}</th>" for k in keys)}</tr></thead><tbody>{rows}</tbody></table>"""

def main(argv):
    out, src = argv
    try:
        found = audit(src)
        Path(out).write_text(report(src, found), encoding="utf-8")
    except Exception as e:
        print(json.dumps({"failed": type(e).__name__}))
        return 1
    # a cell counts once, however many of its sides showed the fault
    counts = Counter(k for k, _, _ in {(f["kind"], f["sheet"], f["cell"]) for f in found})
    print(json.dumps(dict(counts, nobalance=not found.balance)))
    return 0

if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
