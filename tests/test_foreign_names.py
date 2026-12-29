"""Names in other scripts and accented Latin survive the play path (25 Dec 2026: "play 晴天 by
周杰伦 on spotify" searched Spotify for just "by"). Nothing here opens or plays anything."""
import unittest

from jarvis import playlists, quicklane, spotify, tools

NAMES = ["晴天 by 周杰伦", "तुम ही हो", "夜に駆ける", "봄날", "يا ليلي", "கண்ணான கண்ணே", "Beyoncé Halo", "Rosalía"]


class SaidTest(unittest.TestCase):
    def test_the_query_keeps_his_letters(self):
        for name in NAMES:
            self.assertEqual(quicklane._said(f"Play {name} on Spotify.", name.lower()), name)

    def test_the_quick_lane(self):
        tool, args, _ = quicklane._named_media("play 晴天 by 周杰伦 on spotify",
                                               "play 晴天 by 周杰伦 on spotify")
        self.assertEqual((tool, args["query"]), ("spotify_play", "晴天 by 周杰伦"))

    def test_english_and_hinglish_as_before(self):
        self.assertEqual(quicklane._said("Play Tum Hi-Ho on Spotify", "tum hi ho"), "Tum Hi-Ho")
        self.assertEqual(spotify._words("Don’t Stop (feat. A R Rahman)"),
                         {"don", "stop", "feat", "rahman"})
        self.assertEqual(spotify._key("Fred again.."), "fredagain")
        self.assertEqual(playlists.key("Meetha Paani"), playlists.key("mita pani"))


class MatchTest(unittest.TestCase):

    def test_accents_match_plain_spelling(self):
        self.assertEqual(spotify._words("Beyoncé"), spotify._words("beyonce"))
        self.assertEqual(spotify._key("Rosalía"), "rosalia")

    def test_top_songs_and_liked(self):
        self.assertEqual(tools.top_songs_of("周杰伦 top 5 songs"), ("周杰伦", 5))
        self.assertNotEqual(tools._plain("晴天 library"), "library")


class _Ctrl:
    def __init__(self, kind, name, kids=()):
        self.ControlTypeName, self.Name, self.kids = kind, name, list(kids)

    def GetChildren(self):
        return self.kids


class ResultTest(unittest.TestCase):
    def page(self, searched):
        return _Ctrl("WindowControl", "Spotify", [_Ctrl("DocumentControl", f"Search for {searched}", [
            _Ctrl("ButtonControl", "Play Tum Hi Ho by Arijit Singh")])])

    def test_a_romanised_result_on_his_own_search_page_plays(self):
        self.assertIsNotNone(spotify._search_play(self.page("तुम ही हो"), "तुम ही हो")[0])

    def test_the_previous_search_does_not(self):
        self.assertIsNone(spotify._search_play(self.page("kesariya"), "तुम ही हो")[0])
        self.assertIsNone(spotify._search_play(self.page("kesariya"), "晴天")[0])


if __name__ == "__main__":
    unittest.main()
