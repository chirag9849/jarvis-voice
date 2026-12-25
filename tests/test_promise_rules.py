"""jarvis.promise_rules: the plain rules that find and judge promises. Made-up company only."""
import tempfile
import unittest
from datetime import date
from pathlib import Path

from jarvis import promise_rules as pt

SAID = date(2025, 5, 20)
ASOF = date(2026, 12, 25)


def one(text):
    found, why = pt.read_sentence(text, SAID)
    assert len(found) == 1, (found, why)
    return found[0]


def check(text, rows):
    """Verdict for one sentence against a small results file."""
    with tempfile.TemporaryDirectory() as d:
        (Path(d) / "2025-05-20.txt").write_text(text, encoding="utf-8")
        (Path(d) / "actuals.csv").write_text("period,metric,value,unit\n" + rows, encoding="utf-8")
        return pt.run(Path(d), ASOF)[0]


class ResultsFile(unittest.TestCase):
    def test_a_file_excel_saved_outside_utf8_is_still_read(self):
        with tempfile.TemporaryDirectory() as d:
            path = Path(d) / "actuals.csv"
            path.write_bytes("period,metric,value,unit,note\nFY26,revenue growth,16,%,audited \u2013 final\n".encode("cp1252"))
            values, _, problems = pt.read_actuals(path)
        self.assertEqual((len(values), problems), (1, []))


class Numbers(unittest.TestCase):
    def test_ranges(self):
        for s in ("15% to 17%", "15-17%", "15\u201317%", "between 15% and 17%", "15 to 17 per cent"):
            p = one(f"We expect revenue growth of {s} in FY26.")
            self.assertEqual((p["metric"], p["target"].lo, p["target"].hi, p["doubt"]), ("revenue growth", 15, 17, ""), s)

    def test_at_least_and_other_bounds(self):
        for s, lo, hi in (("at least 15%", 15, None), ("no less than 15%", 15, None), ("15%+", 15, None),
                          ("over 15%", 15, None), ("15%", 15, 15)):
            t = one(f"We expect EBITDA margin of {s} in FY26.")["target"]
            self.assertEqual((t.lo, t.hi), (lo, hi), s)
        t = one("We will keep capex at not more than Rs 50 crore in FY26.")["target"]
        self.assertEqual((t.lo, t.hi), (None, 50))

    def test_crore_and_lakh(self):
        for s, v in (("Rs 250 crore", 250), ("Rs. 1,200 cr", 1200), ("Rs 50 lakh", 0.5), ("\u20b92 lakh crore", 200000)):
            p = one(f"We plan capex of {s} in FY26.")
            self.assertEqual((p["target"].kind, p["target"].lo, p["doubt"]), ("money", v, ""), s)
        t = one("We plan capex of 90 lakh to 1.2 crore in FY26.")["target"]
        self.assertAlmostEqual(t.lo, 0.9)
        self.assertAlmostEqual(t.hi, 1.2)
        self.assertTrue(one("We plan capex of Rs 250 in FY26.")["doubt"])

    def test_basis_points(self):
        p = one("We expect to expand EBITDA margin by 100 to 150 bps in FY26.")
        self.assertEqual((p["metric"], p["target"].kind, p["target"].lo, p["target"].hi), ("EBITDA margin change", "bps", 100, 150))
        self.assertTrue(one("We expect EBITDA margin to contract by 50 basis points in FY26.")["doubt"])

    def test_from_to_is_a_change(self):
        t = one("We expect to improve EBITDA margin from 14% to 16% in FY26.")["target"]
        self.assertEqual((t.lo, t.hi), (16, 16))


class Sentences(unittest.TestCase):
    def test_negated(self):
        for s in ("We do not expect revenue growth of 15% in FY26.", "We won\u2019t open 40 stores in FY26.",
                  "We are withdrawing our guidance of 15% revenue growth for FY26."):
            found, why = pt.read_sentence(s, SAID)
            self.assertEqual(found, [], s)
            self.assertIn("negated", why)

    def test_hedged(self):
        for s in ("Growth could reach 20% in FY26.", "Revenue growth could reach 20% and we expect 15% in FY26.", "We may target 15% growth in FY26.",
                  "We expect 15% revenue growth in FY26 if demand holds."):
            found, why = pt.read_sentence(s, SAID)
            self.assertEqual(found, [], s)
            self.assertIn("hedged", why)

    def test_may_the_month_is_not_a_hedge(self):
        self.assertEqual(one("We will launch the Pune store by May 2026.")["due"].label, "May 2026")

    def test_past_tense(self):
        for s in ("Revenue grew 14% in FY25.", "We opened 40 stores in FY25.", "We had guided for 15% growth in FY25."):
            self.assertEqual(pt.read_sentence(s, SAID)[0], [], s)

    def test_past_half_is_dropped(self):
        p = one("Revenue grew 14% in FY25, and for FY26 we expect revenue growth of 16%.")
        self.assertEqual((p["target"].lo, p["due"].label, p["doubt"]), (16, "FY26", ""))
        p = one("We expect revenue growth of 16% in FY26 against 14% in FY25.")
        self.assertEqual((p["target"].lo, p["due"].label), (16, "FY26"))

    def test_questions_and_analysts(self):
        got = list(pt.sentences("Analyst, X: You will grow 20% in FY26.\n\nTara, CEO: We will spend Rs. 12.5 crore. Yes."))
        self.assertEqual(got, [("Analyst, X: You will grow 20% in FY26.", False),
                               ("Tara, CEO: We will spend Rs. 12.5 crore.", True), ("Yes.", True)])
        self.assertEqual(pt.read_sentence("Will you target 15% revenue growth in FY26?", SAID), ([], None))

    def test_two_promises_in_one_sentence(self):
        found, _ = pt.read_sentence("We expect revenue growth of 15% and EBITDA margin of 13% in FY26.", SAID)
        self.assertEqual([(p["metric"], p["target"].lo, p["doubt"]) for p in found],
                         [("revenue growth", 15, ""), ("EBITDA margin", 13, "")])

    def test_unsure_means_doubt(self):
        for s in ("We expect 15% in FY26.", "We expect margins of 15% in FY26.", "We expect revenue growth of 15%.",
                  "We expect revenue growth of 15% in Pune in FY26.", "We expect a revenue CAGR of 15% growth by FY28.", "We expect revenue growth of 15% in Q3."):
            self.assertTrue(one(s)["doubt"], s)


class Periods(unittest.TestCase):
    def test_year_ends_in_march(self):
        for s in ("FY26", "FY2026", "FY 2025-26", "FY25-26", "financial year 2025-26", "year ending March 2026"):
            p = pt.find_periods(s)[0][2]
            self.assertEqual((p.start, p.end), (date(2025, 4, 1), date(2026, 3, 31)), s)

    def test_quarters_and_halves(self):
        for s, a, b in (("Q1 FY26", date(2025, 4, 1), date(2025, 6, 30)), ("Q4 FY26", date(2026, 1, 1), date(2026, 3, 31)),
                        ("third quarter of FY26", date(2025, 10, 1), date(2025, 12, 31)),
                        ("H2 FY26", date(2025, 10, 1), date(2026, 3, 31)),
                        ("quarter ending June 2025", date(2025, 4, 1), date(2025, 6, 30))):
            p = pt.find_periods(s)[0][2]
            self.assertEqual((p.start, p.end), (a, b), s)


class Verdicts(unittest.TestCase):
    def test_met_partly_missed(self):
        for v, want in ((15.2, "met"), (18, "met"), (14, "partly"), (9, "missed")):
            p = check("We expect revenue growth of 15% to 17% in FY26.", f"FY26,revenue growth,{v},%\n")[0]
            self.assertEqual(p.verdict, want, v)

    def test_not_due_and_no_figure(self):
        self.assertEqual(check("We expect EBITDA margin of 15% in FY27.", "")[0].verdict, "not due yet")
        self.assertEqual(check("We expect EBITDA margin of 15% in FY26.", "")[0].verdict, "can't tell")
        self.assertEqual(check("We expect EBITDA margin of 15% in FY26.", "Q4 FY26,EBITDA margin,16,%\n")[0].verdict, "can't tell")

    def test_conflicting_results_are_not_used(self):
        rows = "FY26,EBITDA margin,16,%\nFY26,EBITDA margin,12,%\n"
        self.assertEqual(check("We expect EBITDA margin of 15% in FY26.", rows)[0].verdict, "can't tell")

    def test_lakh_result_against_crore_target(self):
        self.assertEqual(check("We will keep capex below Rs 2 crore in FY26.", "FY26,capex,150,lakh\n")[0].verdict, "met")

    def test_launch(self):
        s = "We will launch the Pune plant by Q3 FY26."
        for row, want in (("Q3 FY26,launch: Pune plant,done,", "met"), ("Q4 FY26,launch: Pune plant,done,", "partly"),
                          ("Q3 FY26,launch: Pune plant,not done,", "missed"), ("Q3 FY26,launch: Goa plant,done,", "can't tell")):
            self.assertEqual(check(s, row + "\n")[0].verdict, want, row)

    def test_repeat_counts_once(self):
        ps = check("We expect EBITDA margin of 15% in FY26. We expect EBITDA margin of 15% in FY26.", "FY26,EBITDA margin,16,%\n")
        self.assertEqual(pt.score(ps)[1], 1)


class Page(unittest.TestCase):
    def test_his_text_is_escaped(self):
        ps = check("<script>alert(1)</script> We expect EBITDA margin of 15% in FY26.", "")
        out = pt.page(ps, [(SAID, "x", "<b>f", "<img src=x>", "y")], ["f"], ["<i>bad"], False, ASOF)
        for bad in ("<script", "<img", "<i>", "<b>f"):
            self.assertNotIn(bad, out)

    def test_small_sample_warning_and_exact_quotes(self):
        folder = Path(__file__).parent / "promises_sample"
        early = date(2025, 12, 1)               # only the promises for periods up to September 2025 are due by then
        self.assertIn("Small sample", pt.page(*pt.run(folder, early), early))
        res = pt.run(folder, ASOF)
        self.assertTrue(res[0])
        for p in res[0]:
            self.assertIn(p.quote, (folder / p.source).read_text(encoding="utf-8"))
        ten = [pt.Promise(SAID, "", "", "", verdict="met") for _ in range(10)]
        self.assertNotIn("Small sample", pt.page(ten, [], [], [], False, ASOF))


if __name__ == "__main__":
    unittest.main()
