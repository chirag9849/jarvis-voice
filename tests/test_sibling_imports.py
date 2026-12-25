"""Test files import helpers from other test files as top-level modules. That must work
both under `discover -s tests` and under `python -m unittest tests.test_x`, on Windows
too (where the Linux shim does nothing), so tests/__init__.py puts this folder on the path."""
import ast
import os
import subprocess
import sys
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)


class SiblingImportTest(unittest.TestCase):
    def test_the_package_puts_the_tests_folder_on_the_path_on_every_platform(self):
        # Pretend to be Windows, so the Linux shim adds nothing: only __init__ may do it.
        # On Linux the fakes and jarvis.spotify (tests/_real_windows.py) are loaded first:
        # neither can be once the platform says win32. On Windows the shim does nothing.
        shim = os.path.join(HERE, "_linux_shim.py")
        code = ("import runpy, sys; runpy.run_path(%r)['install'](); " % shim +
                "import jarvis.spotify; sys.platform = 'win32'; "
                "sys.path[:] = [p for p in sys.path if p.rstrip('/\\\\') != %r]; "
                "import tests; print(%r in sys.path)" % (HERE, HERE))
        out = subprocess.run([sys.executable, "-c", code], cwd=ROOT, capture_output=True,
                             text=True, timeout=60)
        self.assertEqual(out.stdout.strip(), "True", out.stderr)

    def test_every_sibling_import_names_a_test_module(self):
        names = {f[:-3] for f in os.listdir(HERE) if f.endswith(".py")}
        bad = []
        for f in sorted(os.listdir(HERE)):
            if not f.endswith(".py"):
                continue
            with open(os.path.join(HERE, f), encoding="utf-8") as fh:
                tree = ast.parse(fh.read())
            for n in ast.walk(tree):
                if isinstance(n, ast.ImportFrom) and n.level == 0 and n.module:
                    top = n.module.split(".")[0]
                    if top.startswith("test_") and top not in names:
                        bad.append((f, n.module))
        self.assertEqual(bad, [])

    def test_backup_brain_loads_as_a_package_module(self):
        out = subprocess.run([sys.executable, "-m", "unittest", "tests.test_backup_brain"],
                             cwd=ROOT, capture_output=True, text=True, timeout=300)
        self.assertEqual(out.returncode, 0, out.stderr[-2000:])


if __name__ == "__main__":
    unittest.main()
