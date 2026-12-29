"""Control mode, 22 Dec 2026: he leaves it on for hours. Many mixed orders, stops and "allowed"s in one session, and then
nothing is held, nothing is left over and no thread stays. JARVIS_LONG=500 for the long one. Fakes only."""
import ast
import unittest
from pathlib import Path

class NoTestChangesTheOthers(unittest.TestCase):
    def test_nothing_is_replaced_for_good_by_an_import(self):
        """`time.sleep = ...` at the top of one file took every wait out of all tests run in the same process."""
        for f in sorted(Path(__file__).parent.glob("*.py")):
            for n in ast.parse(f.read_text(encoding="utf-8")).body:
                for t in n.targets if isinstance(n, ast.Assign) else ():
                    self.assertNotIsInstance(t, ast.Attribute, f"{f.name}:{n.lineno} {ast.unparse(n)[:80]}")


if __name__ == "__main__":
    unittest.main()
