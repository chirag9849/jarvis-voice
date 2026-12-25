"""Tests for tools/ci_linux.py. The test run itself is faked: these never start the suite."""
import os
import re
import sys
import tempfile
import unittest
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import ci_linux  # noqa: E402

OUTPUT = """..F.E
======================================================================
FAIL: test_a (test_one.Cls.test_a)
----------------------------------------------------------------------
AssertionError: 1 != 2
======================================================================
FAIL: test_s (test_one.Cls.test_s) (s='x (y)')
----------------------------------------------------------------------
======================================================================
FAIL: test_s (test_one.Cls.test_s) (s='z')
----------------------------------------------------------------------
======================================================================
ERROR: setUpClass (test_two.Other)
----------------------------------------------------------------------
======================================================================
ERROR: test_three (unittest.loader._FailedTest.test_three)
----------------------------------------------------------------------
Ran 5 tests in 0.010s

FAILED (failures=3, errors=2)
"""


class ParseTests(unittest.TestCase):
    def test_ids_from_fail_and_error_lines(self):
        self.assertEqual(ci_linux.failed_ids(OUTPUT),
                         {"test_one.Cls.test_a", "test_one.Cls.test_s", "test_two.Other",
                          "unittest.loader._FailedTest.test_three"})

    def test_ran_count(self):
        self.assertEqual(ci_linux.ran_count(OUTPUT), 5)
        self.assertIsNone(ci_linux.ran_count("Traceback (most recent call last):\n  boom"))

    def test_compare(self):
        new, fixed = ci_linux.compare({"a", "b"}, {"b", "c"})
        self.assertEqual((new, fixed), (["a"], ["c"]))


class MainTests(unittest.TestCase):
    def setUp(self):
        fd, self.known = tempfile.mkstemp(suffix=".txt")
        os.close(fd)
        self.addCleanup(os.remove, self.known)
        p = mock.patch.object(ci_linux, "KNOWN", self.known)
        p.start()
        self.addCleanup(p.stop)
        p = mock.patch.object(ci_linux.sys, "platform", "linux")
        p.start()
        self.addCleanup(p.stop)

    def go(self, argv, output, alone=lambda test_id: False):
        lines = []
        rc = ci_linux.main(argv, run=lambda: output, out=lines.append, alone=alone)
        return rc, "\n".join(lines)

    def test_write_then_compare_is_green(self):
        self.assertEqual(self.go(["--write"], OUTPUT)[0], 0)
        self.assertEqual(ci_linux.read_known(self.known),
                         ci_linux.failed_ids(OUTPUT))
        rc, text = self.go([], OUTPUT)
        self.assertEqual(rc, 0, text)

    def test_a_new_failure_is_red(self):
        ci_linux.write_known({"test_one.Cls.test_a"}, self.known)
        rc, text = self.go([], OUTPUT)
        self.assertEqual(rc, 1)
        self.assertIn("NEW FAILURES (3)", text)
        self.assertIn("test_two.Other", text)

    def test_every_new_failure_shows_its_traceback_cut_to_size(self):
        bar, rule = "=" * 70 + "\n", "-" * 70 + "\n"
        frames = "".join("  frame %d\n" % n for n in range(200))
        output = ("..\n" + bar + "ERROR: test_a (test_one.Cls.test_a)\n" + rule +
                  "Traceback (most recent call last):\n" + frames + "AttributeError: first cause\n\n" +
                  bar + "FAIL: test_b (test_one.Cls.test_b)\n" + rule +
                  "AssertionError: second cause\n\n" + rule + "Ran 2 tests in 0.1s\n\nFAILED\n")
        rc, text = self.go([], output)
        self.assertEqual(rc, 1)
        for want in ("Traceback (most recent call last):", "AttributeError: first cause",
                     "AssertionError: second cause", "lines cut"):
            self.assertIn(want, text)
        self.assertNotIn("frame 100\n", text)
        blocks = ci_linux.failure_blocks(output)
        self.assertEqual(len(blocks["test_one.Cls.test_a"].split("\n")), ci_linux.BLOCK_LINES)
        self.assertTrue(blocks["test_one.Cls.test_b"].endswith("second cause"))

    def test_a_new_failure_that_passes_alone_is_flaky_not_red(self):
        ci_linux.write_known(ci_linux.failed_ids(OUTPUT) - {"test_one.Cls.test_a"}, self.known)
        tried = []
        rc, text = self.go([], OUTPUT, alone=lambda i: tried.append(i) or True)
        self.assertEqual(rc, 0, text)
        self.assertEqual(tried, ["test_one.Cls.test_a"])
        self.assertIn("flaky (failed in the whole run, passed alone): test_one.Cls.test_a", text)
        rc, text = self.go([], OUTPUT, alone=lambda i: False)
        self.assertEqual(rc, 1)
        self.assertIn("NEW FAILURES (1)", text)

    def test_many_new_failures_are_not_run_again(self):
        tried = []
        with mock.patch.object(ci_linux, "RERUN_MAX", 2):
            rc, text = self.go([], OUTPUT, alone=lambda i: tried.append(i) or True)
        self.assertEqual(rc, 1)
        self.assertEqual(tried, [])

    def test_a_known_failure_that_passes_is_only_reported(self):
        ci_linux.write_known(ci_linux.failed_ids(OUTPUT) | {"test_gone.X.test_y"}, self.known)
        rc, text = self.go([], OUTPUT)
        self.assertEqual(rc, 0)
        self.assertIn("now passes (known list can drop it): test_gone.X.test_y", text)

    def test_a_broken_run_is_red(self):
        rc, text = self.go([], "Traceback (most recent call last):\nImportError: boom\n")
        self.assertEqual(rc, 1)
        self.assertIn("did not finish", text)

    def test_windows_is_refused(self):
        with mock.patch.object(ci_linux.sys, "platform", "win32"):
            rc, text = self.go([], OUTPUT)
        self.assertEqual(rc, 2)

    def test_hidden_packages_raise_import_error(self):
        with tempfile.TemporaryDirectory() as d:
            ci_linux._hide(d)
            for name in ci_linux.HIDDEN:
                with open(os.path.join(d, name, "__init__.py"), encoding="utf-8") as f:
                    self.assertIn("raise ImportError", f.read())


class PassesAloneTests(unittest.TestCase):
    def test_runs_only_that_test_from_its_own_file(self):
        seen = []
        ok = "test_x (test_one.Cls.test_x) ... ok\n\nRan 1 test in 0.1s\n\nOK\n"
        with mock.patch.object(ci_linux, "_unittest", lambda args, t: seen.append(args) or ok), \
                mock.patch.object(ci_linux.os.path, "isfile", return_value=True):
            self.assertTrue(ci_linux.passes_alone("test_one.Cls.test_x"))
        self.assertEqual(seen, [["discover", "-s", "tests", "-p", "test_one.py",
                                 "-k", "test_one.Cls.test_x"]])

    def test_a_second_failure_or_no_test_is_not_a_pass(self):
        bad = "FAIL: test_x (test_one.Cls.test_x)\n\nRan 1 test in 0.1s\n\nFAILED (failures=1)\n"
        none = "\nRan 0 tests in 0.0s\n\nNO TESTS RAN\n"
        with mock.patch.object(ci_linux.os.path, "isfile", return_value=True):
            for output in (bad, none):
                with mock.patch.object(ci_linux, "_unittest", lambda args, t, o=output: o):
                    self.assertFalse(ci_linux.passes_alone("test_one.Cls.test_x"))
        self.assertFalse(ci_linux.passes_alone("unittest.loader._FailedTest.test_three"))


class KnownListTests(unittest.TestCase):
    """tests/linux_known_failures.txt and tests/LINUX_STATUS.md must agree: every known
    failure is in a file the status table marks FAIL, with a reason."""

    def test_every_known_failure_is_explained(self):
        root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
        with open(os.path.join(root, "tests", "LINUX_STATUS.md"), encoding="utf-8") as f:
            rows = {m.group(1): (m.group(2).strip(), m.group(3).strip()) for m in re.finditer(
                r"^\| (test_\w+) \| [^|]* \| ([^|]*) \| ([^|]*) \|$", f.read(), re.M)}
        known = ci_linux.read_known(os.path.join(root, "tests", "linux_known_failures.txt"))
        self.assertTrue(known)
        for test_id in sorted(known):
            module = test_id.split(".")[0]
            self.assertIn(module, rows, test_id)
            after, why = rows[module]
            self.assertTrue(after.startswith("FAIL"), test_id)
            self.assertTrue(why, test_id)


if __name__ == "__main__":
    unittest.main()
