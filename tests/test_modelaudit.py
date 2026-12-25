"""jarvis.modelaudit: typed numbers, broken rows and balance errors. Invented data, temp files only."""
import contextlib
import datetime
import hashlib
import io
import json
import tempfile
import unittest
from pathlib import Path

import office_python

if office_python.HERE:
    from openpyxl import Workbook

    from jarvis import modelaudit


def build(path, faults):
    wb = Workbook()
    ws = wb.active
    ws.title = "Model"
    ws.append(["Line", 2026, 2027, 2028, 2029])
    rows = {2: ["Product sales", 100], 3: ["Service sales", 50], 4: ["Total revenue"], 5: ["Cost"], 6: ["Margin"],
            8: ["Cash"], 9: ["Plant"], 10: ["Total assets"], 11: ["Total liabilities"], 12: ["Total equity"]}
    for r, row in rows.items():
        for k, v in enumerate(row, 1):
            ws.cell(r, k, v)
    for i, c in enumerate("BCDE"):
        p = "BCDE"[i - 1]
        if i:
            ws[c + "2"] = f"={p}2*(1+Inputs!$B$1)"
            ws[c + "3"] = f"={p}3*(1+Inputs!$B$1)"
        ws[c + "4"] = f"=SUM({c}2:{c}3)"
        ws[c + "5"] = f"={c}4*Inputs!$B$2"
        ws[c + "6"] = f"={c}4-{c}5"
        ws[c + "8"] = f"={c}6"
        ws[c + "9"] = 200
        ws[c + "10"] = f"=SUM({c}8:{c}9)"
        ws[c + "11"] = 80
        ws[c + "12"] = f"={c}10-{c}11"
    x = wb.create_sheet("Inputs")
    x.append(["Growth", 0.1])
    x.append(["Cost share", 0.6])
    for cell, v in faults.items():
        sheet, at = cell.split("!")
        wb[sheet][at] = v
    wb.save(path)


FAULTS = {
    "Model!C5": "=C4*0.6",                       # hard-coded number
    "Model!D6": "=D4+D5",                        # differs from neighbours
    "Model!D2": 130,                             # input typed over a formula
    "Inputs!B4": "=#REF!",                       # error
    "Inputs!B5": "=B1/0",                        # divide by zero
    "Inputs!B6": "='[other.xlsx]Sheet1'!A1",     # other file
    "Model!E4": "=SUM(E2:E2)",                   # misses a row
    "Model!E12": 999,                            # does not balance (and overwritten)
}
PLANTED = {("hardcode", "Model!C5"), ("inconsistent", "Model!D6"), ("overwritten", "Model!D2"),
           ("error", "Inputs!B4"), ("error", "Inputs!B5"), ("external", "Inputs!B6"),
           ("sum", "Model!E4"), ("overwritten", "Model!E12"), ("balance", "Model!E10")}


@unittest.skipUnless(office_python.HERE, "needs openpyxl")
class Audit(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.dir = Path(tmp.name)

    def run_on(self, faults):
        p = self.dir / "m.xlsx"
        build(p, faults)
        before = hashlib.sha256(p.read_bytes()).hexdigest()
        found = modelaudit.audit(p)
        self.assertEqual(before, hashlib.sha256(p.read_bytes()).hexdigest())
        return {(f["kind"], f"{f['sheet']}!{f['cell']}") for f in found}

    def test_clean(self):
        self.assertEqual(self.run_on({}), set())

    def test_planted(self):
        self.assertEqual(self.run_on(FAULTS), PLANTED)

    def test_a_long_chain_is_not_worked_out_forever(self):
        wb = Workbook()
        ws = wb.active
        ws.append(["x", 1, 1])
        for r in range(2, 120):
            ws.append(["x", f"=B{r - 1}+C{r - 1}", f"=C{r - 1}+B{r - 1}"])
        wb.save(self.dir / "c.xlsx")
        # as if Excel had saved every result: nothing is worked out again
        real = modelaudit.load_workbook

        def saved(data, **kw):
            book = real(data, **kw)
            if kw.get("data_only"):
                for row in book.active.iter_rows(min_row=2, min_col=2):
                    for c in row:
                        c.value = 1
            return book
        modelaudit.load_workbook = saved
        self.addCleanup(setattr, modelaudit, "load_workbook", real)
        self.assertEqual(modelaudit.audit(self.dir / "c.xlsx"), [])

    def found(self, rows, dates=()):
        """audit() of one sheet given as {cell: value}."""
        wb = Workbook()
        wb.active.title = "M"
        for at, v in rows.items():
            wb.active[at] = v
        for at in dates:
            wb.active[at].number_format = "dd-mmm-yy"
        wb.save(self.dir / "s.xlsx")
        got = modelaudit.audit(self.dir / "s.xlsx")
        return {(f["kind"], f["cell"]) for f in got}, got.balance

    def test_balance_labels_in_column_b(self):
        sheet = {"B3": "Total assets", "C3": 1000, "B4": "Total liabilities and equity", "C4": 950}
        self.assertEqual(self.found(sheet), ({("balance", "C3")}, True))
        self.assertEqual(self.found(dict(sheet, C4=1000)), (set(), True))

    def test_no_balance_rows_is_said(self):
        for rows in ({"A1": "Sales", "B1": 5}, {"A1": "Total assets", "B1": 5},
                     {"A1": "Total assets", "A2": "Total liabilities and equity"}):
            self.assertEqual(self.found(rows), (set(), False), rows)
        code, got = self.worker(self.dir / "r.html", self.dir / "s.xlsx")
        self.assertEqual((code, got), (0, {"nobalance": True}))
        self.assertIn("balance sheet was not checked", (self.dir / "r.html").read_text(encoding="utf-8"))
        build(self.dir / "m.xlsx", {})
        self.assertFalse(self.worker(self.dir / "r.html", self.dir / "m.xlsx")[1]["nobalance"])
        self.assertNotIn("was not checked", (self.dir / "r.html").read_text(encoding="utf-8"))

    def test_year_headings_above_a_sum(self):
        base = {"A1": "Year", "B1": 2025, "C1": "=B1+1", "D1": "=C1+1", "A2": "Product", "A3": "Services",
                "A4": "Total revenue"}
        for c in "BCD":
            base.update({f"{c}2": 100, f"{c}3": 100, f"{c}4": f"=SUM({c}2:{c}3)"})
        self.assertEqual(self.found(base)[0], set())
        dated = dict(base, B1=datetime.date(2025, 3, 31), C1="=B1+365", D1="=C1+365")
        self.assertNotIn("sum", {k for k, _ in self.found(dated, dates=("C1", "D1"))[0]})
        # a real line left out, typed or worked out, is still found
        self.assertEqual(self.found(dict(base, C4="=SUM(C3:C3)"))[0], {("sum", "C4")})
        self.assertEqual(self.found(dict(base, C2="=B2", D2="=C2", C4="=SUM(C3:C3)"))[0], {("sum", "C4")})

    def test_a_total_column_is_not_a_different_formula(self):
        base = {"A3": "Item", "B3": "Q1", "C3": "Q2", "D3": "Q3", "E3": "FY25", "A4": "Units", "A5": "Price",
                "A6": "Revenue", "E6": "=SUM(B6:D6)"}
        for c, n in zip("BCD", (10, 20, 30)):
            base.update({f"{c}4": n, f"{c}5": 5, f"{c}6": f"={c}4*{c}5"})
        self.assertEqual(self.found(base)[0], set())
        self.assertEqual(self.found(dict(base, D6="=D4+D5"))[0], {("inconsistent", "D6")})

    def worker(self, out, src):
        said = io.StringIO()
        with contextlib.redirect_stdout(said):
            code = modelaudit.main([str(out), str(src)])
        return code, json.loads(said.getvalue())

    def test_worker_counts_and_report_shows_formulas_as_text(self):
        build(self.dir / "m.xlsx", dict(FAULTS, **{"Model!C6": '=C4-C5+7&"<script>alert(1)</script>"'}))
        code, got = self.worker(self.dir / "r.html", self.dir / "m.xlsx")
        self.assertEqual(code, 0)
        self.assertEqual({k: got[k] for k in ("balance", "error", "sum", "overwritten", "external")},
                         {"balance": 1, "error": 2, "sum": 1, "overwritten": 2, "external": 1})
        page = (self.dir / "r.html").read_text(encoding="utf-8")
        self.assertNotIn("<script", page)
        self.assertIn("&lt;script&gt;", page)
        self.assertIn("default-src 'none'", page)

    def test_worker_error_is_only_its_class(self):
        (self.dir / "bad.xlsx").write_bytes(b"secret words, not a zip")
        code, got = self.worker(self.dir / "r.html", self.dir / "bad.xlsx")
        self.assertEqual((code, set(got)), (1, {"failed"}))
        self.assertNotIn("secret", got["failed"])


class Elsewhere(unittest.TestCase):
    @unittest.skipIf(office_python.HERE, "they ran here")
    def test_in_markitdown_python(self):
        office_python.rerun(self, "tests.test_modelaudit")


if __name__ == "__main__":
    unittest.main()
