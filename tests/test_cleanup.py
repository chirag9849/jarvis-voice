import os
import subprocess
import tempfile
import time
import unittest
from pathlib import Path

from jarvis.cleanup import clean

DAY = 86400


class Cleanup(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name) / "Temp"
        self.outside = Path(self.tmp.name) / "Outside"
        self.root.mkdir()
        self.outside.mkdir()
        # "now" five days ahead makes everything created today look 5 days old
        self.later = time.time() + 5 * DAY

    def tearDown(self):
        self.tmp.cleanup()

    def make(self, rel, size=10, base=None):
        p = (base or self.root) / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_bytes(b"x" * size)
        return p

    def test_old_files_go_recent_files_stay(self):
        old = self.make("installer_junk/setup.tmp", 1000)
        recent = self.make("app_cache/live.dat")
        future = time.time() + 6 * DAY            # touched "after" the cutoff
        os.utime(recent, (future, future))
        res = clean(self.root, 4, now=self.later)
        self.assertFalse(old.exists())
        self.assertFalse(old.parent.exists())     # empty old folder removed
        self.assertTrue(recent.exists())
        self.assertEqual(res.files, 1)
        self.assertEqual(res.bytes, 1000)

    def test_nothing_young_is_touched(self):
        f = self.make("a.txt")
        res = clean(self.root, 4)                 # real "now": file is seconds old
        self.assertTrue(f.exists())
        self.assertEqual(res.files, 0)

    def test_dry_run_deletes_nothing(self):
        f = self.make("a.txt", 50)
        res = clean(self.root, 4, dry_run=True, now=self.later)
        self.assertTrue(f.exists())
        self.assertEqual((res.files, res.bytes), (1, 50))

    def test_claude_folder_is_skipped(self):
        f = self.make("claude/session/notes.md")
        clean(self.root, 4, now=self.later)
        self.assertTrue(f.exists())

    def test_files_in_use_are_skipped(self):
        f = self.make("locked.log")
        with open(f, "rb"):
            res = clean(self.root, 4, now=self.later)
        self.assertTrue(f.exists())
        self.assertEqual(res.skipped, 1)

    def test_junctions_are_never_followed(self):
        precious = self.make("keep_me.docx", base=self.outside)
        subprocess.run(["cmd", "/c", "mklink", "/J", str(self.root / "link"), str(self.outside)],
                       check=True, capture_output=True)
        clean(self.root, 4, now=self.later)
        self.assertTrue(precious.exists())
        self.assertTrue((self.root / "link").exists())


if __name__ == "__main__":
    unittest.main()
