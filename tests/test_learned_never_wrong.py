"""The lanes that answer without Claude because Jarvis learnt them never answer a sentence that
only looks like the learnt one (25 Dec 2026): another number, name or direction, "don't" / "mat
karo", a correction, an undone run. Made-up words, temp files and fakes only."""
import unittest

from jarvis import quicklane, soundalike  # noqa: E402


class DiffersTest(unittest.TestCase):
    def test_other_requests(self):
        for a, b in (("Open Spotify", "Don't open Spotify"), ("Netflix chalao", "Netflix mat chalao"),
                     ("volume to 40", "volume to 14"), ("screen two", "third screen"),
                     ("fifth video", "fifty video"), ("turn it on", "turn it off"),
                     ("go to the next tab", "go to the previous tab")):
            self.assertTrue(soundalike.differs(a, b), (a, b))
            self.assertTrue(soundalike.differs(b, a), (b, a))

    def test_the_same_request_heard_twice(self):
        for a, b in (("shift it to monitor 3", "shift it to the third one"),
                     ("shift it to third monitor", "shift it to turd monitor"),
                     ("the WH-1000XM4", "the WH 1000 XM 4"), ("No, open Spotify", "Open Spotify"),
                     ("volume up", "volume app")):
            self.assertIsNone(soundalike.differs(a, b), (a, b))


class QuickTest(unittest.TestCase):
    def test_he_says_not_to(self):
        for s in ("Search for gold price mat karo", "Play Breaking Bad on Netflix nahi",
                  "Don't show how much we have spent today", "Open Settings, not that one",
                  "Search for gold price, no don't", "Search YouTube for lofi, do not",
                  "Search for lofi, do not"):
            self.assertIsNone(quicklane.decide(s), s)
            self.assertIsNone(quicklane.decide(s, s), s)

    def test_titles_and_searches_with_such_words_still_work(self):
        for s, tool in (("Search for why not to skip breakfast", "web_search"),
                        ("Search for yoga mat price", "web_search"),
                        ("Search for yoga mat", "web_search"),
                        ("Search for to be or not", "web_search"),
                        ("Play Never Have I Ever on Netflix", "netflix_open")):
            got = quicklane.decide(s)
            self.assertEqual(got and got[0], tool, s)


if __name__ == "__main__":
    unittest.main()
