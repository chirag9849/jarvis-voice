"""scripts/askgate_week.py: the week's verdict on [askgate] in shadow. Made-up rows only."""
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "scripts"))

import askgate_week as wk  # noqa: E402


def row(t, heard, drop, tool="ignore", **more):
    r = {"t": f"2026-12-05 10:{t:02d}:00", "heard": heard, "source": "model",
         "brain": "claude", "tool": tool, "model_ms": 900,
         "askgate": {"drop": drop, "why": "x", "ms": 0.1, "shadow": True}}
    r.update(more)
    return r


class Week(unittest.TestCase):
    def test_counts(self):
        rows = [row(0, "a", True),                       # ignored anyway
                row(2, "b", True),                       # ignored, said again (next at +1 min)
                row(3, "c", False, tool="media"),
                row(10, "d", True, tool="media"),        # acted, kept: LOST
                row(20, "e", True, tool="media"),        # acted, then undone (label)
                row(30, "f", True, tool="ask"),
                {"t": "2026-12-05 10:40:00", "heard": "g", "source": "model"}]  # no field
        conf = [{"t": "2026-12-05 10:20:00", "label": "wrong"}]
        res = wk.run(rows, conf)
        c = res["counts"]
        self.assertEqual(c["looked at"], 6)
        self.assertEqual(c["would drop"], 5)
        self.assertEqual(c["Claude calls it would save"], 5)
        self.assertEqual(c["ignored anyway"], 1)
        self.assertEqual(c["ignored, said again"], 1)
        self.assertEqual(c["acted, kept (LOST)"], 1)
        self.assertEqual(c["acted, then undone"], 1)
        self.assertEqual(c["question / answer"], 1)
        self.assertEqual(res["seconds of model wait it would save"], 4.5)
        self.assertIn("too little data", res["verdict"])

    def test_verdicts(self):
        many = [row(i, "a", i % 2 == 0) for i in range(0, 50, 2)]
        self.assertIn("turn it on", wk.run(many)["verdict"])
        lost = many + [row(55, "z", True, tool="media"), row(57, "y", True, tool="media")]
        lost[-2]["t"] = "2026-12-05 11:00:00"
        lost[-1]["t"] = "2026-12-05 11:05:00"
        self.assertIn("keep it in shadow", wk.run(lost)["verdict"])

    def test_since(self):
        self.assertEqual(wk.run([row(0, "a", True)], since=4e9)["counts"]["looked at"], 0)


if __name__ == "__main__":
    unittest.main()
