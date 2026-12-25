""""Next episode" goes on from what VLC played (2026-12-25). Made-up files only."""
import os
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from jarvis import tools, vlc
from jarvis.memory import Memory


def mrl(path):
    """The address VLC saves, "file:///C:/..." on Windows. jarvis.vlc cuts those three slashes
    off, so a Linux path, which starts with its own "/", needs that one kept."""
    uri = path.as_uri()
    return uri if os.name == "nt" else "file:////" + uri[len("file:///"):]


class NextEpisode(unittest.TestCase):
    def setUp(self):
        d = tempfile.TemporaryDirectory()
        self.addCleanup(d.cleanup)
        self.dir = Path(d.name)
        for n in ("My Show.S01E02.mkv", "My Show.S01E03.mkv", "My Show.S01E04.mkv",
                  "Talk 2.mp4", "Talk 10.mp4", "Zebra.mp4", "Old Show S02E01.mkv",
                  "Old Show S02E02.mkv"):
            (self.dir / n).write_bytes(b"")
        self.t = tools.Tools.__new__(tools.Tools)
        self.t.memory = Memory(self.dir / "memory.json")
        self.t.cfg = {}
        self.t.files = mock.Mock(entries=[], _lock=mock.MagicMock())
        self.ini = self.dir / "vlc-qt-interface.ini"
        self.title = ""
        for p in (mock.patch.object(vlc, "INI", self.ini),
                  mock.patch.object(vlc, "window_title", lambda: self.title),
                  mock.patch.object(tools.Tools, "_netflix_watching", return_value=False)):
            p.start()
            self.addCleanup(p.stop)

    def played(self, *names, at=2e9):
        mrls = ", ".join(mrl(self.dir / n) for n in names)
        self.ini.write_text(f"[RecentsMRL]\nlist={mrls}\ntimes=0\n", encoding="utf-8")
        os.utime(self.ini, (at, at))

    def next(self):
        return self.t._next_episode().label

    def test_after_the_one_vlc_played_not_the_one_jarvis_opened_earlier(self):
        self.t.memory.set_last_video(str(self.dir / "Old Show S02E01.mkv"))
        self.played("My Show.S01E02.mkv")
        self.assertEqual(self.next(), "▶  My Show.S01E03.mkv")

    def test_jarvis_opened_something_after_vlc_saved_its_list(self):
        self.played("My Show.S01E02.mkv", at=1e9)
        self.t.memory.set_last_video(str(self.dir / "Old Show S02E01.mkv"))
        self.assertEqual(self.next(), "▶  Old Show S02E02.mkv")

    def test_the_open_window_wins_and_an_episode_beats_a_later_clip(self):
        self.played("Zebra.mp4", "My Show.S01E02.mkv")
        self.assertEqual(self.next(), "▶  My Show.S01E03.mkv")
        self.played("My Show.S01E02.mkv", "My Show.S01E03.mkv")
        self.title = "My Show.S01E03.mkv"
        self.assertEqual(self.next(), "▶  My Show.S01E04.mkv")

    def test_next_file_counts_numbers_and_never_jumps_to_another_film(self):
        self.played("Talk 2.mp4")
        self.assertEqual(self.next(), "▶  Talk 10.mp4")
        self.played("Talk 10.mp4")
        with self.assertRaisesRegex(tools.ToolError, "no next file after Talk 10.mp4"):
            self.next()

    def test_last_one_says_so_and_an_unknown_title_is_not_guessed(self):
        self.played("My Show.S01E04.mkv")
        with self.assertRaisesRegex(tools.ToolError, "no next file"):
            self.next()
        self.title = "A title from the file's tags"
        with self.assertRaisesRegex(tools.ToolError, "can't tell which file"):
            self.next()

    def two_copies(self):
        """The same file name in two folders, both in the index, each with its own next one."""
        out = []
        for folder in ("one", "two"):
            (self.dir / folder).mkdir()
            for n in ("Part 1.mp4", "Part 2.mp4"):
                (self.dir / folder / n).write_bytes(b"")
            out.append(str(self.dir / folder / "Part 1.mp4"))
        self.t.files.entries = [(p, False, "part 1.mp4", 0.0) for p in out]
        self.title = "Part 1.mp4"
        return out

    def test_two_files_of_the_open_name_are_never_guessed_between(self):
        one, _ = self.two_copies()
        with self.assertRaisesRegex(tools.ToolError, "can't tell which file"):
            self.next()
        self.played("one/Part 1.mp4")            # VLC's list knows one of them: still two
        with self.assertRaisesRegex(tools.ToolError, "can't tell which file"):
            self.next()
        os.remove(one)                           # its old place: only one is left
        self.assertEqual(self.t._last_played(), str(self.dir / "two" / "Part 1.mp4"))

    def test_of_two_files_the_one_jarvis_just_opened(self):
        _, two = self.two_copies()
        self.played("one/Part 1.mp4", at=1e9)
        self.t.memory.set_last_video(two)
        self.assertEqual(self.t._last_played(), two)

    def test_the_only_file_of_the_open_name_is_found_in_the_index(self):
        path = str(self.dir / "My Show.S01E02.mkv")
        self.t.files.entries = [(path, False, "my show.s01e02.mkv", 0.0)]
        self.title = "My Show.S01E02.mkv"
        self.assertEqual(self.next(), "▶  My Show.S01E03.mkv")

    def test_vlc_list_with_quotes_and_web_addresses(self):
        self.ini.write_text('[RecentsMRL]\nlist="file:///C:/a/One,%202.mp4", https://x.test/v, '
                            "file:///C:/a/b%20c.mkv\n", encoding="utf-8")
        self.assertEqual(vlc.recents()[0], [os.path.join("C:" + os.sep, "a", "One, 2.mp4"),
                                            os.path.join("C:" + os.sep, "a", "b c.mkv")])


if __name__ == "__main__":
    unittest.main()
