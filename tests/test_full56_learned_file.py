"""A damaged data/learned_fixes.json is kept, never silently written over (full run
2026-12-22): it also holds the fixes he undid, which must not be learnt again."""
import tempfile
import unittest
from pathlib import Path

from jarvis import selflearn


class DamagedFile(unittest.TestCase):
    def test_a_copy_is_kept_and_it_is_logged(self):
        with tempfile.TemporaryDirectory() as tmp:
            p = Path(tmp) / "learned_fixes.json"
            p.write_text('{"version": 1, "dropped": {"play it": 1}, "fixes": {"a', "utf-8")
            half = p.read_bytes()
            with self.assertLogs("jarvis", "WARNING"):
                st = selflearn.load_store(p)
            self.assertTrue(selflearn.save_store(st, p))
            self.assertEqual((Path(tmp) / "learned_fixes.json.bad").read_bytes(), half)

    def test_no_file_is_quiet(self):
        with tempfile.TemporaryDirectory() as tmp:
            with self.assertNoLogs("jarvis", "WARNING"):
                selflearn.load_store(Path(tmp) / "learned_fixes.json")
            self.assertEqual(list(Path(tmp).iterdir()), [])


if __name__ == "__main__":
    unittest.main()
