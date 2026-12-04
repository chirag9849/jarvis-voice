"""Design note: "open Spotify and play the third song on the list" pressed play on
whatever was there. Now pick_song plays the Nth row of the song list showing, by the
row's own Play button, and the eyes look at once when there is no list. Fake Spotify
tree, fake media sessions: never the real Spotify."""
import unittest
from types import SimpleNamespace
from unittest import mock

from jarvis import brain, playlists, spotify, tools

# Made-up lists known by name (as in test_playlist_song), never the files' own lists.
TEST_LISTS = {"Meetha Paani": (), "Hindi": (),
              "Your All-Time Top Songs": ("all time top", "all time top songs"),
              "My Shazam Tracks": ("shazam",)}


def setUpModule():
    p = mock.patch.object(playlists, "LISTS", dict(TEST_LISTS))
    p.start()
    unittest.addModuleCleanup(p.stop)


class Ctrl:
    def __init__(self, kind, name="", kids=()):
        self.ControlTypeName, self.Name, self._kids = kind, name, list(kids)
        self.invoked = 0

    def GetChildren(self):
        return list(self._kids)

    def GetInvokePattern(self):
        return SimpleNamespace(Invoke=lambda: setattr(self, "invoked", self.invoked + 1))


def song_row(pos, title, playing=False):
    button = Ctrl("ButtonControl", ("Pause " if playing else "Play ") + title)
    label = f"{pos} {title}" if pos else title
    return Ctrl("DataItemControl", label, [
        Ctrl("GroupControl", title, [Ctrl("DataItemControl", "", [button]),
                                     Ctrl("DataItemControl", title)])]), button


def window(page, rows, grid_name=None):
    grid = Ctrl("DataGridControl", grid_name or page,
                [Ctrl("HeaderControl", "header")] + rows)
    library = Ctrl("DataGridControl", "Your Library", [song_row(1, "Hindi")[0]])
    doc = Ctrl("DocumentControl", f"Spotify - {page}", [grid])
    return Ctrl("WindowControl", "Spotify Premium", [library, doc])


class FakeClock:
    def __init__(self):
        self.t = 0.0

    def now(self):
        return self.t

    def sleep(self, s):
        self.t += s


class PlayNthTest(unittest.TestCase):
    def nth(self, win, n):
        clock = FakeClock()
        with mock.patch.object(spotify, "_open_window", return_value=win):
            return spotify.play_nth(n, sleep=clock.sleep, clock=clock.now)

    def test_the_third_numbered_row(self):
        rows = [song_row(i, t) for i, t in ((2, "Two"), (1, "One"), (3, "Three"))]
        win = window("Liked Songs", [r for r, _ in rows])
        self.assertEqual(self.nth(win, 3), "3 Three")
        self.assertEqual([b.invoked for _, b in rows], [0, 0, 1])   # sorted by number

    def test_search_results_without_numbers(self):
        rows = [song_row(0, t) for t in ("Kesariya", "Chaleya", "Apna Bana Le")]
        win = window("Search for Kesariya | Spotify", [r for r, _ in rows],
                     grid_name="Search results")
        self.nth(win, 2)
        self.assertEqual([b.invoked for _, b in rows], [0, 1, 0])

    def test_the_song_already_playing_is_left_alone(self):
        row, button = song_row(1, "One", playing=True)
        self.nth(window("Liked Songs", [row]), 1)
        self.assertEqual(button.invoked, 0)

    def test_home_mixes_are_not_a_song_list(self):
        # 11:08: row 3 of Home's "Made For Kiran" shelf ("Daily Mix 2") was played.
        rows = [song_row(0, t) for t in ("Daily Mix 1", "Daily Mix 2", "Daily Mix 3")]
        win = window("Web Player: Listen to Music", [r for r, _ in rows],
                     grid_name="Made For Kiran")
        with self.assertRaises(LookupError):
            self.nth(win, 3)
        self.assertEqual([b.invoked for _, b in rows], [0, 0, 0])

    def test_a_named_list_is_opened_first(self):
        mixes = [song_row(0, t)[0] for t in ("Daily Mix 1", "Daily Mix 2", "Daily Mix 3")]
        home = window("Web Player: Listen to Music", mixes, grid_name="Made For Kiran")
        liked = [song_row(i, t) for i, t in ((1, "One"), (2, "Two"), (3, "Three"))]
        liked_win = window("Liked Songs", [r for r, _ in liked])
        opened = []

        def open_lib(win, rx, sleep=None):
            opened.append(rx.pattern)
            home._kids = liked_win._kids       # Spotify now shows Liked Songs
            return "Liked Songs Pinned Playlist"
        with mock.patch.object(spotify, "open_from_library", side_effect=open_lib):
            clock = FakeClock()
            with mock.patch.object(spotify, "_open_window", return_value=home):
                spotify.play_nth(3, "Liked Songs", sleep=clock.sleep, clock=clock.now)
        self.assertEqual(len(opened), 1)
        self.assertEqual([b.invoked for _, b in liked], [0, 0, 1])

    def open_and_pick(self, start, shows, said_list, row_name, n=3):
        """Spotify shows `start`; a click on the library row named `row_name` shows
        `shows`. Returns the library rows asked for that matched."""
        opened = []

        def open_lib(win, rx, sleep=None):
            if not rx.search(row_name):
                return ""
            opened.append(row_name)
            start._kids = shows._kids
            return row_name
        clock = FakeClock()
        with mock.patch.object(spotify, "open_from_library", side_effect=open_lib), \
                mock.patch.object(spotify, "_open_window", return_value=start):
            spotify.play_nth(n, said_list, sleep=clock.sleep, clock=clock.now)
        return opened

    def three(self, page, grid_name):
        rows = [song_row(i, t) for i, t in ((1, "One"), (2, "Two"), (3, "Three"))]
        return window(page, [r for r, _ in rows], grid_name), [b for _, b in rows]

    def home(self):
        mixes = [song_row(0, t)[0] for t in ("Daily Mix 1", "Daily Mix 2", "Daily Mix 3")]
        return window("Web Player: Listen to Music", mixes, grid_name="Made For Kiran")

    # Seen live 2026-11-28 22:14: a playlist page is titled "Hindi - playlist by Kiran"
    # but its song list is named "Hindi"; while a song plays, the title is the song.
    def test_a_playlist_page_is_titled_unlike_its_song_list(self):
        shows, buttons = self.three("Hindi - playlist by Kiran | Spotify", "Hindi")
        self.assertEqual(self.open_and_pick(self.home(), shows, "hindi", "Hindi"),
                         ["Hindi"])
        self.assertEqual([b.invoked for b in buttons], [0, 0, 1])

    def test_a_named_list_while_a_song_plays(self):
        song = "Echo • RSCL, Repiet, Julia Kleijn"
        for name, row in (("Liked Songs", "Liked Songs Pinned Playlist"),
                          ("hindi", "Hindi")):
            start = self.home()
            start._kids[1].Name = song
            shows, buttons = self.three("x", "Liked Songs" if "Liked" in row else row)
            shows._kids[1].Name = song
            self.assertEqual(self.open_and_pick(start, shows, name, row), [row], name)
            self.assertEqual([b.invoked for b in buttons], [0, 0, 1], name)

    def test_a_list_showing_while_a_song_plays_is_not_opened_again(self):
        shows, buttons = self.three("x", "Hindi")
        shows._kids[1].Name = "Kesariya • Pritam"
        self.assertEqual(self.open_and_pick(shows, shows, "hindi", "Hindi"), [])
        self.assertEqual([b.invoked for b in buttons], [0, 0, 1])

    def test_his_way_of_saying_a_playlist_finds_it(self):
        shows, buttons = self.three("Meetha Paani - playlist by Kiran | Spotify",
                                    "Meetha Paani")
        opened = self.open_and_pick(self.home(), shows, "meetha pani",
                                    "Meetha Paani Playlist • Kiran")
        self.assertEqual(len(opened), 1)
        self.assertEqual([b.invoked for b in buttons], [0, 0, 1])

    def test_another_playlist_with_a_longer_name_is_not_taken_for_it(self):
        other, wrong = self.three("Hindi Hits - playlist by X | Spotify", "Hindi Hits")
        shows, buttons = self.three("Hindi - playlist by Kiran | Spotify", "Hindi")
        self.assertEqual(self.open_and_pick(other, shows, "hindi", "Hindi"), ["Hindi"])
        self.assertEqual([b.invoked for b in wrong], [0, 0, 0])
        self.assertEqual([b.invoked for b in buttons], [0, 0, 1])

    def test_a_list_not_in_the_library(self):
        home = window("Web Player: Listen to Music", [], grid_name="Made For Kiran")
        clock = FakeClock()
        with mock.patch.object(spotify, "open_from_library", return_value=""), \
                mock.patch.object(spotify, "_open_window", return_value=home):
            with self.assertRaises(LookupError):
                spotify.play_nth(2, "Gym", sleep=clock.sleep, clock=clock.now)

    def test_no_list_or_too_few_rows(self):
        home = Ctrl("WindowControl", "Spotify Premium",
                    [Ctrl("DocumentControl", "Spotify - Home", [Ctrl("GroupControl", "Mixes")])])
        with self.assertRaises(LookupError):
            self.nth(home, 3)
        with self.assertRaises(LookupError):
            self.nth(window("Liked Songs", [song_row(1, "One")[0]]), 3)


class FakeSessions:
    def __init__(self, playing):
        self.playing = playing

    def sessions(self):
        return [SimpleNamespace(playing=self.playing, matches=lambda w: w == "spotify")]


class PickSongToolTest(unittest.TestCase):
    def run_plan(self, nth, playing=True):
        t = tools.Tools.__new__(tools.Tools)
        with mock.patch.object(spotify, "play_nth", side_effect=nth), \
                mock.patch("jarvis.media.shared", return_value=FakeSessions(playing)), \
                mock.patch.object(tools, "_spotify_eyes", return_value="eyes") as eyes, \
                mock.patch.object(tools.time, "sleep"):
            out = t._pick_song(3).run()
        return out, eyes

    def test_plays_from_the_list(self):
        out, eyes = self.run_plan(lambda n, name=None: "3 Three")
        self.assertIsNone(out)
        eyes.assert_not_called()

    def test_no_list_means_the_eyes_at_once(self):
        out, eyes = self.run_plan(LookupError("no song list"))
        self.assertEqual(out, "eyes")
        job, what = eyes.call_args.args
        self.assertIn("third song", job)
        self.assertEqual(what, "the third song")

    def test_not_playing_after_the_click_means_the_eyes(self):
        out, eyes = self.run_plan(lambda n, name=None: "3 Three", playing=False)
        eyes.assert_called_once()


class RoutingTest(unittest.TestCase):
    def test_the_words(self):
        for said, n in (("open Spotify and play the third song on the list.", 3),
                        ("play track number 2", 2), ("teesra gaana chala do", 3),
                        ("play the first song", 1)):
            self.assertEqual(brain.nth_song(said), {"n": n}, said)
        for said in ("play the third video on this list", "play the second song on youtube",
                     "the third song was great", "open Spotify"):
            self.assertIsNone(brain.nth_song(said), said)

    def test_claude_resume_becomes_the_pick(self):
        self.assertEqual(brain.sanity_check("open Spotify and play the third song on the list.",
                                            "spotify_resume", {}), ("pick_song", {"n": 3}))
        self.assertEqual(brain.sanity_check("Play the third song on my liked songs.",
                                            "spotify_play", {"query": "liked songs",
                                                             "kind": "playlist"}),
                         ("pick_song", {"n": 3, "list": "Liked Songs"}))
        self.assertEqual(brain.nth_song("play the second song from my Hindi playlist"),
                         {"n": 2, "list": "hindi"})
        self.assertEqual(tools.Tools._screen_goal(None, "pick_song", {"n": 3}),
                         "play the third song on the list in Spotify")


class SpendWordsTest(unittest.TestCase):
    """2026-11-18 11:04: his spend questions got a web search and a "Didn't catch that"."""
    def test_any_wording_about_the_api_costs(self):
        for said, args in (
                ("What has been the cost for running these APIs for the last few days?",
                 {"days": 3}),
                ("Track the API charges that I have incurred so far.", {"period": "all"}),
                ("how much has Claude cost us this week", {"api": "anthropic",
                                                           "period": "week"})):
            self.assertEqual(brain.sanity_check(said, "web_search", {"query": "x"}),
                             ("spend", args), said)

    def test_other_costs_and_statements_are_not(self):
        for said, tool, args in (("How much does Netflix cost?", "web_search",
                                  {"query": "netflix cost"}),
                                 ("the API costs are high", "ignore", {}),
                                 ("what is the charger price", "web_search",
                                  {"query": "charger price"})):
            self.assertEqual(brain.sanity_check(said, tool, args), (tool, args), said)


if __name__ == "__main__":
    unittest.main()
