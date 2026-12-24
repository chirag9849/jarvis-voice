"""scripts/control_see_time.py --tree: the list of a window's panes and documents, on made-up ones. The run itself
needs Windows."""
import importlib.util
import unittest
from pathlib import Path

spec = importlib.util.spec_from_file_location("control_see_time", Path(__file__).resolve().parent.parent / "scripts" / "control_see_time.py")
see_time = importlib.util.module_from_spec(spec)
spec.loader.exec_module(see_time)


def node(i, kind, name="", kids=(), **kw):
    return {"id": (i,), "type": kind, "name": name, "cls": "C", "frame": "F", "aria": "", "off": False,
            "rect": (10, 20, 110, 220), "in": list(kids), **kw}


class Tree(unittest.TestCase):
    def test_it_goes_into_panes_and_never_into_a_document(self):
        doc = node(3, 50030, "Page", [node(4, 50020, "words of the page")])
        got = see_time.walk(node(1, 50032, kids=[node(2, 50033, kids=[doc]), node(5, 50000, "Got it")]), lambda n: n["in"])
        self.assertEqual([(d, n["id"][0]) for d, n in got], [(0, 1), (1, 2), (2, 3), (1, 5)])
        many = node(1, 50033, kids=[node(i, 50000) for i in range(2, 900)])
        self.assertEqual(len(see_time.walk(many, lambda n: n["in"], 50)), 50)

    def test_when_each_one_came_and_which_went_away(self):
        now, top, late, gone = [0.0], node(1, 50033), node(2, 50030), node(3, 50030)

        def look():
            return [("window", 0, top)] + ([("window", 1, gone)] if now[0] < 0.5 else []) + (
                [("window", 1, late)] if now[0] >= 0.95 else [])
        got = see_time.watch(look, lambda: now[0], lambda s: now.__setitem__(0, now[0] + s), 2.0)
        self.assertEqual([(n["id"][0], went, 0 if at == 0 else 1) for at, went, _, _, n in got],
                         [(1, False, 0), (2, False, 1), (3, True, 0)])
        self.assertAlmostEqual(got[1][0], 1000, delta=60)
        self.assertEqual(see_time.watch(lambda: [], lambda: now[0], lambda s: now.__setitem__(0, now[0] + s), 1.0), [])

    def test_a_row_cuts_the_name(self):
        r = see_time.row(120.4, True, "window", 1, node(1, 50030, "x" * 60, off=True, aria="dialog", kids=[]) | {"kids": 0})
        for part in ("120 ms", "DOCUMENT class=C framework=F", "'" + "x" * 40 + "'", "100x200", "aria=dialog", "OFFSCREEN", "0 children", "gone"):
            self.assertIn(part, r)
        self.assertNotIn("x" * 41, r)


if __name__ == "__main__":
    unittest.main()
