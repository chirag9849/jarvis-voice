"""The saved copy of the file index (2026-12-25): used at once after a start, never
trusted for a file that is gone, and a damaged one is built again. Temporary folders only."""
import os
import shutil
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

from jarvis import files


class Saved(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.disk = self.root / "disk"
        (self.disk / "Holiday Clips").mkdir(parents=True)
        self.clip = self.disk / "Holiday Clips" / "beach.mp4"
        self.clip.write_bytes(b"")
        data = self.root / "app" / "data"
        data.mkdir(parents=True)
        for name, value in (("DATA_DIR", data), ("INDEX", data / "file_index.tsv"), ("SHARED", None),
                            ("_fixed_drives", lambda: [str(self.disk)])):
            p = mock.patch.object(files, name, value)
            p.start()
            self.addCleanup(p.stop)
        files.FileIndex().build()

    def paths(self, fi, q, kind="file"):
        return [h.path for h in fi.search(q, kind)]

    def wait(self, fi):
        end = time.time() + 10
        while fi.building and time.time() < end:
            time.sleep(0.01)
        self.assertFalse(fi.building)

    def age(self, seconds):
        then = time.time() - seconds
        os.utime(files.INDEX, (then, then))

    def test_saved_copy_answers_before_any_walk(self):
        with mock.patch.object(files.FileIndex, "_walk", side_effect=AssertionError("walked")):
            fi = files.FileIndex()
            fi.refresh_in_background()           # a fresh copy: no walk
            self.assertEqual(self.paths(fi, "beach"), [str(self.clip)])
        self.assertFalse(fi.building)

    def test_a_copy_cut_short_is_built_again(self):
        whole = files.INDEX.read_bytes()
        self.assertFalse(files.FileIndex().damaged)
        rows = whole.splitlines(True)
        for cut in (b"".join(rows[:-1]), b"".join(rows[:-2]), whole[:-len(rows[-1]) - 5]):
            files.INDEX.write_bytes(cut)
            self.assertTrue(files.FileIndex().damaged)

    def test_new_file_is_found_after_the_refresh(self):
        new = self.disk / "Holiday Clips" / "mountain.mp4"
        new.write_bytes(b"")
        self.age(files.MAX_AGE_S + 60)
        fi = files.FileIndex()
        fi.refresh_in_background()
        self.wait(fi)
        self.assertEqual(self.paths(fi, "mountain"), [str(new)])

    def test_deleted_file_is_not_offered_and_is_looked_for_again(self):
        moved = self.disk / "beach.mp4"
        self.clip.rename(moved)
        self.age(files.GONE_AGE_S + 60)
        fi = files.FileIndex()
        self.assertEqual(self.paths(fi, "beach"), [])
        self.wait(fi)
        self.assertEqual(self.paths(fi, "beach"), [str(moved)])

    def test_a_gone_file_does_not_rescan_a_copy_just_made(self):
        self.clip.unlink()
        with mock.patch.object(files.FileIndex, "build") as build:
            self.assertEqual(self.paths(files.FileIndex(), "beach"), [])
        build.assert_not_called()

    def test_renamed_folder(self):
        (self.disk / "Holiday Clips").rename(self.disk / "Summer Clips")
        fi = files.FileIndex()
        self.assertEqual(self.paths(fi, "holiday clips", "folder"), [])
        self.assertIsNone(fi.folder_for("holiday clips"))
        fi.build()
        self.assertEqual(self.paths(fi, "summer clips", "folder"), [str(self.disk / "Summer Clips")])

    def listed(self, fi):
        """Build once; the folders whose names were read."""
        seen = []
        real = os.scandir

        def spy(path):
            seen.append(os.path.relpath(path, self.disk))
            return real(path)

        with mock.patch.object(files.os, "scandir", spy):
            fi.build()
        return sorted(seen)

    def test_refresh_lists_only_changed_folders_and_finds_a_deep_change(self):
        deep = self.disk / "Holiday Clips" / "2025" / "May"
        deep.mkdir(parents=True)
        files.FileIndex().build()
        fi = files.FileIndex()
        self.assertEqual(self.listed(fi), ["."])          # a root is always listed
        time.sleep(0.05)
        (deep / "new.mp4").write_bytes(b"")               # changes May's time only
        self.assertEqual(self.listed(fi), [".", os.path.join("Holiday Clips", "2025", "May")])
        self.assertEqual(self.paths(fi, "new"), [str(deep / "new.mp4")])
        rows = [e[:3] for e in fi.entries]
        fi._full_at = 0
        self.assertIn("Holiday Clips", self.listed(fi))   # a week on: all of them again
        self.assertEqual([e[:3] for e in fi.entries], rows)   # same answer, same order

    def test_a_change_in_what_is_kept_lists_every_folder_again(self):
        with mock.patch.object(files, "RULES", "another"):
            self.assertIn("Holiday Clips", self.listed(files.FileIndex()))

    def test_android_build_leftovers_are_left_out_but_not_his_own_folder(self):
        for d in ("app/Build/intermediates/dex", "Course/intermediates"):
            (self.disk / d).mkdir(parents=True)
            (self.disk / d / "notes.txt").write_bytes(b"")
        # A copy from before the rule, in the format without a first line: listed anew.
        files.INDEX.write_text(f"D\t1\t{self.disk / 'app'}\n", encoding="utf-8")
        fi = files.FileIndex()
        seen = self.listed(fi)
        self.assertNotIn(os.path.join("app", "Build", "intermediates"), seen)
        self.assertEqual(self.paths(fi, "notes"), [str(self.disk / "Course" / "intermediates" / "notes.txt")])

    def test_a_folder_that_could_not_be_read_is_read_next_time(self):
        real = os.scandir

        def flaky(path):
            if path.endswith("Holiday Clips"):
                raise PermissionError(path)
            return real(path)

        fi = files.FileIndex()
        fi._full_at = 0
        with mock.patch.object(files.os, "scandir", flaky):
            fi.build()
        self.assertEqual(self.paths(fi, "beach"), [])
        fi = files.FileIndex()
        fi.build()
        self.assertEqual(self.paths(fi, "beach"), [str(self.clip)])

    def test_next_episode_skips_a_gone_file(self):
        season = self.disk / "Show"
        season.mkdir()
        names = [season / f"Show.S01E0{n}.mkv" for n in (1, 2)]
        for p in names:
            p.write_bytes(b"")
        fi = files.FileIndex()
        fi.build()
        self.assertEqual(files.next_episode(fi, str(names[0])), str(names[1]))
        names[1].unlink()
        self.assertIsNone(files.next_episode(fi, str(names[0])))

    def test_damaged_file_is_built_again(self):
        for junk in (b"\x00\xff\xfe junk", b"F\tnot-a-number\tx\n", b"half a li", b""):
            with self.subTest(junk=junk):
                files.INDEX.write_bytes(junk)
                fi = files.FileIndex()            # used to raise: Jarvis would not start
                fi.refresh_in_background()
                self.wait(fi)
                self.assertEqual(self.paths(fi, "beach"), [str(self.clip)])

    def test_disk_not_connected(self):
        shutil.rmtree(self.disk)
        fi = files.FileIndex()
        self.assertEqual(self.paths(fi, "beach"), [])
        fi.build()
        self.assertEqual(fi.entries, [])


if __name__ == "__main__":
    unittest.main()
