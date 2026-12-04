"""Voice setup reads the voiceprint file and closes it again (an open NpzFile locks the
file on Windows, so the voiceprint couldn't be rewritten). Same fix as wakeword.py,
voiceid.py and wake_train.py."""
import ast
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import numpy as np

from jarvis import enroll


class ReadNpzTest(unittest.TestCase):
    def test_values_are_copied_and_the_file_is_closed(self):
        opened = []
        real = np.load

        def spy(*a, **k):
            f = real(*a, **k)
            opened.append(f)
            return f
        with tempfile.TemporaryDirectory() as d:
            f = Path(d) / "voiceprint.npz"
            np.savez(f, wake=np.ones((2, 3), np.float32), threshold=np.float32(0.4),
                     wake_threshold=np.float32(0.5))
            with mock.patch.object(enroll.np, "load", spy):
                got = enroll._read_npz(f)
            self.assertTrue(opened)
            self.assertTrue(all(z.fid is None for z in opened))       # closed
            self.assertEqual(sorted(got), ["threshold", "wake", "wake_threshold"])
            self.assertEqual(float(got["wake"].sum()), 6.0)            # values in memory
            self.assertAlmostEqual(float(got["wake_threshold"]), 0.5, places=5)
            # The same keys and values as the old dict(np.load(...)).
            with real(f) as z:
                old = dict(z)
            self.assertEqual(sorted(old), sorted(got))
            for k in old:
                np.testing.assert_array_equal(old[k], got[k])
            # The file can be replaced and read again (what recalibrate and setup do).
            np.savez(f, **got, extra=np.float32(1))
            self.assertIn("extra", enroll._read_npz(f))

    def test_every_np_load_in_enroll_is_closed(self):
        tree = ast.parse(Path(enroll.__file__).read_text(encoding="utf-8"))
        in_with = {id(item.context_expr) for node in ast.walk(tree)
                   if isinstance(node, ast.With) for item in node.items}
        loads = [n for n in ast.walk(tree) if isinstance(n, ast.Call)
                 and isinstance(n.func, ast.Attribute) and n.func.attr == "load"
                 and isinstance(n.func.value, ast.Name) and n.func.value.id == "np"]
        self.assertTrue(loads)
        self.assertTrue(all(id(n) in in_with for n in loads),
                        "np.load outside a with block in jarvis/enroll.py")


if __name__ == "__main__":
    unittest.main()
