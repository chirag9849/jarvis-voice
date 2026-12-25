"""For the tests of the file checkers: openpyxl and python-pptx are not in Jarvis's .venv, so under
it each test file runs itself again with the MarkItDown tool's Python (as jarvis.filecheck does)."""
import importlib.util
import os
import subprocess
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
PYTHON = Path(os.environ.get("APPDATA") or "") / "uv" / "tools" / "markitdown" / "Scripts" / "python.exe"
HERE = all(importlib.util.find_spec(m) for m in ("openpyxl", "pptx"))


def rerun(test: unittest.TestCase, module: str) -> None:
    if not PYTHON.is_file():
        test.skipTest("no openpyxl / python-pptx on this PC")
    got = subprocess.run([str(PYTHON), "-X", "utf8", "-m", "unittest", module], cwd=ROOT,
                         capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=300)
    test.assertEqual(got.returncode, 0, got.stderr[-4000:])
    ran = next(line for line in got.stderr.splitlines() if line.startswith("Ran "))
    test.assertNotEqual(ran.split()[1], "0", got.stderr)
    print(f"\n  in MarkItDown's Python: {ran}")
