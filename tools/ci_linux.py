#!/usr/bin/env python3
"""Run the unit tests on Linux and fail only on failures that are not already known.

Jarvis is a Windows program, so some tests fail on Linux for Windows reasons (paths,
Win32 behaviour, fonts). Those test ids are listed, one per line, in
tests/linux_known_failures.txt; tests/LINUX_STATUS.md says why each file fails.

This script runs `python -m unittest discover -s tests` from the repo root with tkinter
and sounddevice hidden, so a machine that has them gives the same result as one that has
not (tests/_linux_shim.py then stands in for both). A test outside the known list that
fails is run once more on its own: if it passes then, it is reported as flaky and does
not fail the run (a slow machine, thread timing). The traceback of every new failure is
printed, each cut to BLOCK_LINES lines. The script exits 1 when a test outside
the known list fails twice, or when the run itself breaks. A known failure that now
passes is only reported.

    python tools/ci_linux.py            run and compare (what the GitHub Actions job runs)
    python tools/ci_linux.py --write    run and save the current failures as the known list
"""
from __future__ import annotations

import argparse
import os
import re
import subprocess
import sys
import tempfile

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
KNOWN = os.path.join(ROOT, "tests", "linux_known_failures.txt")
HIDDEN = ("tkinter", "sounddevice")
LINE = re.compile(r"^(?:FAIL|ERROR): \S+ \(([^)\s]+)\)", re.M)
RAN = re.compile(r"^Ran (\d+) tests? in ", re.M)
RERUN_MAX = 10       # more new failures than this is a real break, not flakiness
BLOCK_LINES = 40     # most lines printed of one new failure's traceback


def failed_ids(output: str) -> set[str]:
    """Test ids of every FAIL / ERROR line in unittest's output (subtests count once)."""
    return set(LINE.findall(output))


def failure_blocks(output: str) -> dict[str, str]:
    """Each failed test's first FAIL / ERROR block, by test id. A long one keeps its first
    and last lines: where it started and what the error was."""
    blocks: dict[str, str] = {}
    for part in re.split(r"^={70}\n", output, flags=re.M):
        m = LINE.match(part)
        if not m:
            continue
        lines = re.split(r"^-{70}\nRan \d+ ", part, flags=re.M)[0].rstrip().split("\n")
        if len(lines) > BLOCK_LINES:
            head = BLOCK_LINES // 2
            tail = BLOCK_LINES - head - 1
            lines = lines[:head] + ["  ... %d lines cut ..." % (len(lines) - head - tail)] + lines[-tail:]
        blocks.setdefault(m.group(1), "\n".join(lines))
    return blocks


def ran_count(output: str) -> int | None:
    m = RAN.search(output)
    return int(m.group(1)) if m else None


def read_known(path: str | None = None) -> set[str]:
    path = path or KNOWN
    if not os.path.isfile(path):
        return set()
    with open(path, encoding="utf-8") as f:
        return {ln.strip() for ln in f if ln.strip() and not ln.startswith("#")}


def write_known(ids: set[str], path: str | None = None) -> None:
    path = path or KNOWN
    with open(path, "w", encoding="utf-8", newline="\n") as f:
        f.write("# Test ids that fail on Linux for Windows-only reasons (tests/LINUX_STATUS.md).\n")
        f.write("# Written by: python tools/ci_linux.py --write\n")
        for i in sorted(ids):
            f.write(i + "\n")


def compare(failed: set[str], known: set[str]) -> tuple[list[str], list[str]]:
    """(new failures, known failures that now pass), both sorted."""
    return sorted(failed - known), sorted(known - failed)


def _hide(folder: str) -> None:
    """Packages that raise ImportError, put first on PYTHONPATH."""
    for name in HIDDEN:
        os.makedirs(os.path.join(folder, name), exist_ok=True)
        with open(os.path.join(folder, name, "__init__.py"), "w", encoding="utf-8") as f:
            f.write("raise ImportError('hidden by tools/ci_linux.py')\n")


def _unittest(args: list[str], timeout: float) -> str:
    """unittest's output for `python -m unittest <args>` from the repo root, with the
    HIDDEN packages hidden."""
    with tempfile.TemporaryDirectory(prefix="ci_linux_") as hide:
        _hide(hide)
        env = dict(os.environ)
        env["PYTHONPATH"] = os.pathsep.join(p for p in (hide, env.get("PYTHONPATH")) if p)
        env.setdefault("PYTHONDONTWRITEBYTECODE", "1")
        p = subprocess.run([sys.executable, "-m", "unittest", *args],
                           cwd=ROOT, env=env, capture_output=True, text=True,
                           encoding="utf-8", errors="replace", timeout=timeout)
    return (p.stdout or "") + (p.stderr or "")


def run_tests(timeout: float = 3000) -> str:
    """The whole suite. It takes about 35 minutes since control mode (24 Dec 2026): its tests really wait."""
    return _unittest(["discover", "-s", "tests"], timeout)


def passes_alone(test_id: str, timeout: float = 300) -> bool:
    """True when a test that failed in the whole run passes when run on its own, found
    the same way (discover in tests/, only its file, only its name)."""
    module, _, rest = test_id.partition(".")
    if not rest or not os.path.isfile(os.path.join(ROOT, "tests", module + ".py")):
        return False
    try:
        output = _unittest(["discover", "-s", "tests", "-p", module + ".py", "-k", test_id],
                           timeout)
    except subprocess.TimeoutExpired:
        return False
    return bool(ran_count(output)) and not failed_ids(output) and \
        re.search(r"^OK\b", output, re.M) is not None


def main(argv: list[str] | None = None, run=run_tests, out=print,
         alone=passes_alone) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--write", action="store_true", help="save the current failures as the known list")
    a = ap.parse_args(argv)
    if sys.platform == "win32":
        out("On Windows run the whole suite instead: python -m unittest discover -s tests")
        return 2
    output = run()
    n = ran_count(output)
    if n is None:
        out(output[-3000:])
        out("STOP: the test run did not finish (no 'Ran N tests' line).")
        return 1
    failed = failed_ids(output)
    if a.write:
        write_known(failed)
        out("Ran %d tests. Saved %d known failures to %s." % (n, len(failed), KNOWN))
        return 0
    new, fixed = compare(failed, read_known())
    flaky = [i for i in new if alone(i)] if 0 < len(new) <= RERUN_MAX else []
    new = [i for i in new if i not in flaky]
    out("Ran %d tests: %d failed, %d of them known Windows-only failures, %d flaky, %d new."
        % (n, len(failed), len(failed) - len(new) - len(flaky), len(flaky), len(new)))
    for i in fixed:
        out("  now passes (known list can drop it): " + i)
    for i in flaky:
        out("  flaky (failed in the whole run, passed alone): " + i)
    if new:
        blocks = failure_blocks(output)
        for i in new:
            out("\n" + blocks.get(i, "no traceback block found for " + i))
        out("\nNEW FAILURES (%d):" % len(new))
        for i in new:
            out("  " + i)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
