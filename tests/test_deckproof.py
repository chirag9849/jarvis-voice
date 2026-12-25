"""jarvis.deckproof: the numbers of a deck against a workbook. Invented data, temp files only."""
import contextlib
import io
import json
import tempfile
import unittest
from pathlib import Path

import office_python

from jarvis.deckproof import __main__ as worker
from jarvis.deckproof import numbers, proof, report

if office_python.HERE:
    from openpyxl import Workbook
    from pptx import Presentation
    from pptx.util import Inches


def figs(t):
    return [(f.num, f.scale, f.kind) for f in numbers.scan(t)[0]]


class Numbers(unittest.TestCase):
    def test_not_figures(self):
        for t in ("14 May 2025", "FY2024-25", "2023-24", "Q1 FY25", "Mar-25", "page 4 of 9", "98200 12345",
                  "+91 22 4000 1234", "24x7", "COVID-19", "B2B and 4G", "12/03/2025", "in 2019", "10:30 am",
                  "3rd", "top 5", "Tier 2", "a@57", "3-year plan", "version 1.2.3", "Revenue[1]"):
            self.assertEqual(figs(t), [], t)

    def test_figures(self):
        for t, want in (("Rs. 1,240 cr", (1240, 1e7, "num")), ("\u20b91.2 lakh crore", (1.2, 1e12, "num")),
                        ("(4.2%)", (-4.2, None, "pct")), ("-5%", (-5, None, "pct")), ("80 bps", (80, None, "bps")),
                        ("0.8 pp", (80, None, "bps")), ("2.1x", (2.1, None, "x")), ("$4.1bn", (4.1, 1e9, "num")),
                        ("10,00,000", (1e6, None, "num")), ("margin 15%", (15, None, "pct")),
                        ("North \u2013 45", (45, None, "num"))):
            self.assertEqual(figs(t), [want], t)
        self.assertEqual(figs("10-12%"), [(10, None, "pct"), (12, None, "pct")])
        self.assertEqual(figs("10\u201312%"), [(10, None, "pct"), (12, None, "pct")])

    def test_periods(self):
        for t, want in (("FY2024-25", ["2025"]), ("Q4 FY25", ["Q4 2025"]), ("31 March 2025", ["2025"]),
                        ("FY26E", ["2026"]), ("FY2024\u201325", ["2025"])):
            self.assertEqual(numbers.period_names(t), want, t)


@unittest.skipUnless(office_python.HERE, "needs openpyxl and python-pptx")
class Decks(unittest.TestCase):
    """Small decks against one workbook."""

    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory()
        cls.dir = Path(cls.tmp.name)
        wb = Workbook()
        ws = wb.active
        ws.title = "P&L"
        for r in (["\u20b9 crore", "FY23", "FY24", "FY25"], ["Revenue from operations", 986.2, 1107.5, 1248.4],
                  ["Other income", 12.1, 14.4, 9.8], ["Employee cost", -101.0, -118.2, -131.9],
                  ["EBITDA", 131.2, 156.2, 186.0], ["EBITDA margin", .13304, .14104, .14899],
                  ["Profit after tax", 71.3, 88.1, 102.4], ["Dealers", 412, 431, 1250]):
            ws.append(r)
        for c in ws[6]:
            c.number_format = "0.0%"
        b = wb.create_sheet("Budget")
        for r in (["\u20b9 crore", "FY25"], ["Revenue from operations", 1300.0], ["EBITDA", 200.0]):
            b.append(r)
        cls.xlsx = cls.dir / "m.xlsx"
        wb.save(cls.xlsx)

    @classmethod
    def tearDownClass(cls):
        cls.tmp.cleanup()

    def deck(self, *slides):
        p = Presentation()
        for title, *lines in slides:
            s = p.slides.add_slide(p.slide_layouts[5])
            s.shapes.title.text = title
            tf = s.shapes.add_textbox(Inches(.6), Inches(1.6), Inches(8.5), Inches(1.6)).text_frame
            tf.text = lines[0]
            for t in lines[1:]:
                tf.add_paragraph().text = t
        path = self.dir / "d.pptx"
        p.save(path)
        return path

    def alarms(self, *slides):
        _, res = proof(self.deck(*slides), [self.xlsx])
        return [(f.item.fig.raw, f.kind, f.level) for f in res.findings if f.kind != "nosource"]

    def test_right_numbers_raise_no_alarm(self):
        self.assertEqual(self.alarms(
            ["FY25 in brief",
             "Revenue of \u20b91,248 crore, EBITDA of \u20b9186 crore and PAT of \u20b9102 crore.",
             "Revenue grew 12.7% to \u20b91,248.4 crore from \u20b91,107.5 crore.",
             "Net sales were INR 12.5 billion in FY25; EBITDA was Rs 18,600 lakh.",
             "EBITDA margin expanded 80 bps to 14.9%.",
             "Revenue CAGR of 12.5% over FY23-FY25.",
             "Other income fell 32% in FY25."],
            ["Beyond the model", "Digital revenue was \u20b9310 crore in FY25.",
             "About 35% of revenue came from the top 5 cities.", "Peer EBITDA margin is 11.2%."]), [])

    def test_faults(self):
        for line, raw, level in (("Revenue was \u20b91,428 crore in FY25.", "\u20b91,428 crore", 3),
                                 ("Revenue was \u20b91,248 lakh in FY25.", "\u20b91,248 lakh", 3),
                                 ("Revenue was \u20b91,107 crore in FY25.", "\u20b91,107 crore", 3),
                                 ("Revenue fell 12.7% in FY25.", "12.7%", 3),
                                 ("PAT was \u20b9103 crore in FY25.", "\u20b9103 crore", 1)):
            self.assertEqual(self.alarms(["Update", line]), [(raw, "mismatch", level)], line)

    def test_same_item_two_values(self):
        self.assertEqual(self.alarms(["a", "Brand recall was 62% in FY25."], ["b", "Brand recall was 58% in FY25."]),
                         [("58%", "conflict", 3)])

    def test_formula_without_saved_result_is_reported(self):
        from jarvis.deckproof import book
        wb = Workbook()
        wb.active.append(["Revenue", 1, 2, "=B1+C1"])
        wb.save(self.dir / "f.xlsx")
        self.assertIn("1 formulas have no saved result", book.load([self.dir / "f.xlsx"]).warnings[0])

    def test_hidden_sheets_are_not_a_source(self):
        wb = Workbook()
        wb.active.title = "Live"
        for r in (["\u20b9 crore", "FY25"], ["Revenue", 500]):
            wb.active.append(r)
        for title, state in (("Old", "hidden"), ("Older", "veryHidden")):
            old = wb.create_sheet(title)
            old.sheet_state = state
            for r in (["\u20b9 crore", "FY25"], ["Revenue", 450], ["EBITDA", 90]):
                old.append(r)
        wb.save(self.dir / "h.xlsx")
        d, res = proof(self.deck(["x", "Revenue was \u20b9450 crore in FY25.", "EBITDA was \u20b990 crore in FY25."]),
                       [self.dir / "h.xlsx"])
        self.assertEqual(res.matched, 0)
        self.assertEqual(sorted((f.item.fig.raw, f.kind) for f in res.findings),
                         [("\u20b9450 crore", "mismatch"), ("\u20b990 crore", "nosource")])
        self.assertIn("hidden sheets were skipped: Old, Older.", report.html("d.pptx", ["h.xlsx"], d, res))

    def test_report_runs_nothing_from_the_file(self):
        d, res = proof(self.deck(["x", "Revenue <script>alert(1)</script> was \u20b91,428 crore in FY25."]),
                       [self.xlsx])
        page = report.html("<b>d.pptx", ["m.xlsx"], d, res)
        self.assertNotIn("<script", page)
        self.assertNotIn("<b>d", page)
        self.assertIn("default-src 'none'", page)

    def worker(self, *argv):
        said = io.StringIO()
        with contextlib.redirect_stdout(said):
            code = worker.main([str(a) for a in argv])
        return code, json.loads(said.getvalue())

    def test_worker_counts_and_report(self):
        path = self.deck(["Update", "Revenue was \u20b91,428 crore in FY25.", "PAT was \u20b9103 crore in FY25.",
                          "EBITDA was \u20b9186 crore in FY25."])
        code, got = self.worker(self.dir / "r.html", path, self.xlsx)
        self.assertEqual(code, 0)
        self.assertEqual(got, {"mismatch": 1, "sum": 0, "change": 0, "conflict": 0, "look": 1, "matched": 1,
                               "quiet": 0, "unsaved_formulas": False})
        self.assertIn("1,428", (self.dir / "r.html").read_text(encoding="utf-8"))

    def test_worker_error_is_only_its_class(self):
        (self.dir / "bad.pptx").write_bytes(b"secret words, not a zip")
        code, got = self.worker(self.dir / "r2.html", self.dir / "bad.pptx", self.xlsx)
        self.assertEqual((code, set(got)), (1, {"failed"}))
        self.assertNotIn("secret", got["failed"])


class Elsewhere(unittest.TestCase):
    @unittest.skipIf(office_python.HERE, "they ran here")
    def test_in_markitdown_python(self):
        office_python.rerun(self, "tests.test_deckproof")


if __name__ == "__main__":
    unittest.main()
