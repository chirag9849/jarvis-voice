"""`python -m jarvis` off Windows says so in one line (2026-12-02: a Mac or Linux Python
with tkinter got a raw "module 'ctypes' has no attribute 'windll'" traceback)."""
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


@unittest.skipIf(sys.platform == "win32", "the Windows start is the real one")
class EntryPointTest(unittest.TestCase):
    def test_other_platforms_get_one_clear_line(self):
        # A Python that has tkinter (python.org's Mac installer has it): a stand-in package.
        stub = Path(tempfile.mkdtemp()) / "tkinter"
        stub.mkdir()
        (stub / "__init__.py").write_text("", encoding="utf-8")
        (stub / "font.py").write_text("", encoding="utf-8")
        env = dict(os.environ, PYTHONPATH=str(stub.parent))
        p = subprocess.run([sys.executable, "-m", "jarvis", "--type", "--dry-run"], cwd=ROOT,
                           capture_output=True, text=True, timeout=60, env=env)
        self.assertEqual(p.returncode, 1)
        self.assertIn("Windows 11 only", p.stderr)
        self.assertNotIn("Traceback", p.stderr)


if __name__ == "__main__":
    unittest.main()
