"""Tests for tools/notes_hygiene.py on made-up notes in temp folders (never the real files)."""
import datetime
import os
import shutil
import sys
import tempfile
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import notes_hygiene as nh  # noqa: E402

TODAY = datetime.date(2026, 12, 14)
PARA = ("The public copy is generated from the private repo and never edited by hand, and a friend version is "
        "the public copy plus the PIN and activation files with the same installer and the same app for everyone.")

OPEN = """# Open

## 1. His messages, newest last

### Message 10, 2026-12-01 10:00 IST
- **10.1** a thing. DONE (abc)
- **10.2** another. ANSWERED

### Message 11, 2026-12-02 10:00 IST
- **11.1** a thing. DONE
- **11.2** still going. BUILDING

### Message 12, 2026-12-13 10:00 IST
- **12.1** fresh. DONE

## 2. Everything not done
"""
PROGRESS = """# P

## Orchestrator status, 2026-12-13 15:51 IST (message 233)

- 14 Dec 00:10 message 260: a.

## Orchestrator status, 2026-12-02 15:00 IST (message 2)

- old thing.
"""
RULES = """# R

## Owner's rules

1. Never do X. %s

## Prompt log

- 2026-11-20 10:00 IST (message 1): old entry that is long enough.
- 2026-12-13 10:00 IST (message 2): newer.
""" % PARA
CLAUDE = """# C

On 2026-11-22 at 12:58 the lane was built and fixed for the second hearing to decide the same thing.

%s

Real index line.
""" % PARA


class HygieneTests(unittest.TestCase):
    def setUp(self):
        self.d = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.d, True)
        self.root = os.path.join(self.d, "jarvis")
        os.makedirs(os.path.join(self.root, ".claude"))
        os.makedirs(os.path.join(self.d, "relay"))
        for n, t in (("OPEN_ITEMS.md", OPEN), ("PROGRESS.md", PROGRESS), ("the author's private notes", RULES),
                     ("CLAUDE.md", CLAUDE)):
            with open(os.path.join(self.root, n), "w") as f:
                f.write(t)
        with open(os.path.join(self.root, ".claude", "notes_files.txt"), "w") as f:
            f.write("# c\n/CLAUDE.md\n/PROGRESS.md\n/OPEN_ITEMS.md\n/the author's private notes\n/MISSING.md\n")
        with open(os.path.join(self.d, "relay", "CLAUDE.md"), "w") as f:
            f.write("# Relay\n\n%s\n" % PARA)
        self.before = {n: open(os.path.join(self.root, n)).read() for n in os.listdir(self.root) if n.endswith(".md")}

    def rep(self):
        return nh.analyse(self.root, TODAY, repos_dir=self.d)

    def test_files_and_budgets(self):
        r = self.rep()
        labels = {f["file"] for f in r["files"]}
        self.assertEqual(labels, {"CLAUDE.md", "PROGRESS.md", "OPEN_ITEMS.md", "the author's private notes", "relay/CLAUDE.md"})
        by = {f["file"]: f for f in r["files"]}
        self.assertEqual(by["CLAUDE.md"]["budget"], 6144)
        self.assertEqual(by["PROGRESS.md"]["budget"], 30 * 1024)
        self.assertEqual(by["the author's private notes"]["budget"], 60 * 1024)

    def test_duplicates_across_files(self):
        r = self.rep()
        groups = [g for g in r["duplicates"] if "relay/CLAUDE.md" in g["files"]]
        self.assertEqual(len(groups), 1)
        self.assertGreaterEqual(groups[0]["copies"], 3)  # CLAUDE.md, relay, the author's private notes rule 1
        self.assertGreater(r["headline"]["duplicate_extra_bytes"], 0)

    def test_stale_blocks(self):
        r = self.rep()
        st = {(s["file"], s["date"]) for s in r["stale"]}
        self.assertIn(("OPEN_ITEMS.md", "2026-12-01"), st)          # all items closed, 13 days old
        self.assertNotIn(("OPEN_ITEMS.md", "2026-12-02"), st)        # one item still building
        self.assertNotIn(("OPEN_ITEMS.md", "2026-12-13"), st)        # fresh
        self.assertIn(("PROGRESS.md", "2026-12-02"), st)             # old status section
        self.assertNotIn(("PROGRESS.md", "2026-12-13"), st)

    def test_history_and_prompt_log(self):
        r = self.rep()
        by = {f["file"]: f for f in r["files"]}
        self.assertEqual(by["CLAUDE.md"]["history_only"], 1)
        self.assertEqual(by["the author's private notes"]["old_prompt_log_entries"], 1)
        self.assertGreater(by["OPEN_ITEMS.md"]["closed_item_bytes"], 0)

    def test_changes_nothing_and_json(self):
        import json
        out = []
        nh.main(["--root", self.root, "--repos-dir", self.d, "--today", "2026-12-14", "--json"], out=out.append)
        data = json.loads(out[0])
        self.assertIn("headline", data)
        after = {n: open(os.path.join(self.root, n)).read() for n in os.listdir(self.root) if n.endswith(".md")}
        self.assertEqual(self.before, after)
        out2 = []
        nh.main(["--root", self.root, "--repos-dir", self.d, "--today", "2026-12-14"], out=out2.append)
        self.assertIn("Proposed moves", out2[0])

    def test_near_duplicate(self):
        with open(os.path.join(self.d, "relay", "CLAUDE.md"), "w") as f:
            f.write("# Relay\n\n%s plus a few extra words at the end\n" % PARA)
        r = self.rep()
        self.assertTrue(any(not g["exact"] for g in r["duplicates"]))


if __name__ == "__main__":
    unittest.main()
