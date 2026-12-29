import time
import unittest

from jarvis.files import FileIndex, _episode_tokens, safe_to_open


class Episodes(unittest.TestCase):
    def test_tokens(self):
        self.assertEqual(_episode_tokens(["modern", "family", "season", "2", "episode", "5"]),
                         ["modern", "family", "s02e05"])
        self.assertEqual(_episode_tokens(["season", "two", "episode", "eleven"]), ["s02e11"])
        self.assertEqual(_episode_tokens(["mindhunter", "episode", "3"]), ["mindhunter", "e03"])


class Search(unittest.TestCase):
    def setUp(self):
        now = time.time()
        fi = FileIndex.__new__(FileIndex)
        import threading
        fi._lock = threading.Lock()
        fi.building = False
        fi.there = lambda path: True     # these files are on no disk
        rows = [
            (r"C:\Users\Sam\Downloads", True),
            (r"E:\Steam\steamui\movies", True),
            (r"F:\Movies", True),
            (r"F:\Movies\Interstellar (2014) 1080p.mkv", False),
            (r"F:\Movies\Interstellar behind the scenes.pdf", False),
            (r"F:\Saved Downloads\Modern Family Season 2\Modern.Family.S02E05.1080p.mkv", False),
            (r"F:\Saved Downloads\Modern Family Season 2\Modern.Family.S02E06.1080p.mkv", False),
            (r"F:\Saved Downloads\Modern Family Season 2", True),
        ]
        fi.entries = [(p, d, p.rsplit("\\", 1)[-1].lower(), now) for p, d in rows]
        self.fi = fi

    def top(self, q, kind="any"):
        hits = self.fi.search(q, kind)
        return hits[0].path if hits else None

    def test_folder_prefers_real_over_app_internals(self):
        self.assertEqual(self.top("movies", "folder"), r"F:\Movies")

    def test_movie_prefers_video_file(self):
        self.assertEqual(self.top("interstellar movie", "file"),
                         r"F:\Movies\Interstellar (2014) 1080p.mkv")

    def test_episode(self):
        self.assertTrue(self.top("modern family season 2 episode 6").endswith("S02E06.1080p.mkv"))

    def test_a_full_file_name_finds_that_file(self):
        for name in ("Modern.Family.S02E06.1080p.mkv", "Interstellar (2014) 1080p.mkv", "interstellar behind the scenes.pdf"):
            self.assertEqual(self.top(name).lower().rsplit("\\", 1)[-1], name.lower())
        self.assertTrue(self.top("modern.family.s02e05.mkv").endswith("S02E05.1080p.mkv"))     # a shorter name: still no word "mkv"

    def test_missing_episode_does_not_fall_back_to_other_show(self):
        self.assertIsNone(self.top("succession season 2 episode 5"))

    def test_app_internals_alone_are_not_good_enough(self):
        self.fi.entries = [e for e in self.fi.entries if not e[0].startswith("F:\\Movies")]
        hits = self.fi.search("movies", "folder")
        self.assertTrue(not hits or hits[0].score < 0.5)

    def test_next_episode_same_season_then_next_season(self):
        from jarvis.files import next_episode
        base = r"F:\Saved Downloads\Modern Family Season 2\Modern.Family."
        self.assertEqual(next_episode(self.fi, base + "S02E05.1080p.mkv"), base + "S02E06.1080p.mkv")
        self.fi.entries.append((r"F:\TV\Modern Family S03\Modern Family S03E01 Dude Ranch.mkv", False,
                                "modern family s03e01 dude ranch.mkv", 0))
        self.assertEqual(next_episode(self.fi, base + "S02E06.1080p.mkv"),
                         r"F:\TV\Modern Family S03\Modern Family S03E01 Dude Ranch.mkv")
        self.assertIsNone(next_episode(self.fi, r"F:\Movies\Interstellar (2014) 1080p.mkv"))

    def test_safe_to_open_blocks_programs(self):
        self.assertFalse(safe_to_open(r"C:\Windows\System32\cmd.exe"))


if __name__ == "__main__":
    unittest.main()
