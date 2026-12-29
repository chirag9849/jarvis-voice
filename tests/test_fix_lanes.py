"""What a review of 25 Dec 2026 found in the fast and quick lanes: a film's line starting
Spotify, the wrong video, half of "play in full screen", and names read as remarks or the
other way round. Pure words and made-up players: no windows, no Claude."""
import unittest
from unittest import mock

from jarvis import fastlane, passwords, quicklane as q
from jarvis.fastlane import Item, State

YOUTUBE = dict(front_title="Lofi - YouTube - Brave", url="https://www.youtube.com/watch?v=abc")
NETFLIX = dict(front_title="Netflix - Brave", url="https://www.netflix.com/watch/1")
OTHER = dict(front_title="News - Brave", url="https://example.com/")
FILM = dict(front_exe="vlc.exe", front_title="Film.mkv - VLC media player", player_open=True)
PLAY = ("media", {"action": "play"})
RESUME = ("spotify_resume", {})
SOME = ("Play some music.", "Play my music.")
MUSIC = ("Play the music.", "Play music.", "Gaana chalao.")


def st(*sessions, **more):
    more.setdefault("front_exe", "brave.exe")
    return State(tuple(Item("x", status, "t", site) for site, status in sessions), **more)


def full(app):
    return "app_control", {"app": app, "action": "full_screen"}


class Fast(unittest.TestCase):
    def check(self, state, want, *said):
        for text in said:
            for alt in (None, text):
                with self.subTest(text, alt=alt, state=state):
                    self.assertEqual(fastlane.decide(text, alt, state), want)

    def test_music_never_starts_over_a_film(self):
        self.check(st(**FILM), None, *SOME, *MUSIC)
        self.check(st(("spotify", "Paused"), **FILM), None, *SOME, *MUSIC)
        self.check(st(player_open=True, front_exe="code.exe"), None, *SOME, *MUSIC)
        # Netflix plays though Windows doesn't list it: its tab makes sound.
        tab = ({"site": "netflix", "audible": True},)
        self.check(st(tabs=tab, **NETFLIX), None, *SOME, *MUSIC)
        self.check(st(), RESUME, *SOME, *MUSIC)
        self.check(st(player_open=True, front_exe="code.exe"), RESUME, "Play Spotify.")

    def test_control_mode_reads_no_more_into_the_words(self):
        with mock.patch.object(passwords, "CONTROL_ON", True):
            self.check(st(), None, *SOME)
            self.check(st(("spotify", "Paused")), None, SOME[0])
            self.check(st(**FILM), None, *SOME, *MUSIC)

    def test_any_music_stays_music_for_the_other_readers(self):
        self.assertEqual(fastlane.parse("Play the music.").kind, "music")      # appletv asks

    def test_what_is_on_the_screen_is_the_video_there(self):
        said = ("Play what's on my screen.", "Play the tab.", "Play this tab.")
        for front in (NETFLIX, YOUTUBE, OTHER):
            self.check(st(("spotify", "Paused"), **front), None, *said)
        self.check(st(("netflix", "Paused"), **YOUTUBE), None, *said)
        self.check(st(("youtube", "Paused"), **OTHER), None, *said)
        self.check(st(("netflix", "Paused"), **NETFLIX), PLAY, *said)
        self.check(st(("netflix", "Paused"), front_exe="code.exe"), PLAY, *said)
        self.check(st(("spotify", "Paused"), front_exe="spotify.exe"), PLAY, said[0])
        self.check(st(("spotify", "Paused"), front_exe="spotify.exe"), None, *said[1:])
        self.check(st(**FILM), None, *said[1:])
        self.check(st(**FILM), ("media", {"action": "play", "app": "vlc"}), said[0])

    def test_play_in_full_screen_is_never_half_done(self):
        said = ("Play this video in full screen.", "Play it in full screen.")
        music = ("spotify", "Playing")
        self.check(st(("youtube", "Paused"), music, **YOUTUBE), None, *said)
        self.check(st(("netflix", "Paused"), music, **NETFLIX), None, *said,
                   "Play Netflix in full screen.")
        self.check(st(("netflix", "Paused"), ("youtube", "Playing"), **NETFLIX), None, *said)
        self.check(st(**FILM), None, *said)
        self.check(st(("netflix", "Playing"), **NETFLIX), full("netflix"), *said)
        self.check(st(("youtube", "Playing"), music, **YOUTUBE), full("youtube"), *said)
        self.check(st(("netflix", "Paused"), **NETFLIX), PLAY, *said)
        tab = ({"site": "netflix", "audible": True},)
        self.check(st(tabs=tab, **NETFLIX), full("netflix"), *said)


class Quick(unittest.TestCase):
    def setUp(self):
        q.enable(True, names=lambda: ["Microsoft Teams", "Spotify"])
        self.addCleanup(q.enable, False)

    def test_parts_of_a_site_are_not_names(self):
        for part in ("settings", "comments", "the comments", "the comment section", "captions",
                     "subscriptions", "the description", "live chat", "history", "notifications"):
            for said in (f"Open {part} on YouTube.", f"YouTube {part}."):
                with self.subTest(said):
                    self.assertIsNone(q.decide(said, said))
        for part in ("settings", "subtitles", "the account page", "the menu"):
            with self.subTest(part):
                self.assertIsNone(q.decide(f"Open {part} on Netflix.", None))
        self.assertEqual(q.decide("Open street food tours on YouTube.", None),
                         ("youtube_open", {"query": "street food tours"}))
        self.assertEqual(q.decide("Open Dark on Netflix.", None),
                         ("netflix_open", {"title": "Dark"}))

    def test_google_searches(self):
        for what in ("speed test", "need for speed", "united airlines", "will smith",
                     "red dead redemption", "wicked cast", "fixed deposit rates", "just dance",
                     "can dogs eat rice", "ed sheeran", "used cars", "made in heaven",
                     "will it rain on Friday", "closed captions", "breed of dog"):
            for alt in (None, f"Google {what}."):
                with self.subTest(what, alt=alt):
                    self.assertEqual(q.decide(f"Google {what}.", alt),
                                     ("web_search", {"query": what}))

    def test_google_remarks(self):
        for what in ("opened a new office here", "said it would", "fired 200 people",
                     "closed the office", "will launch it soon", "will not open", "can do that",
                     "just announced a phone", "used to be better", "launched something",
                     "did that already", "crashed", "told me so", "got a new boss", "is down",
                     "made a phone", "will be there", "knows everything"):
            with self.subTest(what):
                self.assertIsNone(q.decide(f"Google {what}.", f"Google {what}."))

    def test_teams_is_no_theme(self):
        following = ("theme", {"name": "next"}) if len(q.THEME_NAMES) > 1 else None
        for pair in (("Switch to teams.", "Switch to themes."), ("Switch to themes.", "Switch to teams."),
                     ("Switch to Teams.", "Switch to Teams."), ("Switch teams.", "Switch to themes."),
                     ("Switch to my teams.", "Switch to my themes."), ("Change to teams.", "Change to themes."),
                     ("Switch to teams.", None), ("Switch to themes.", None)):
            with self.subTest(pair):
                self.assertNotEqual((q.decide(*pair) or ("",))[0], "theme")
        # Two words for one app: the swap no longer hides it.
        self.assertEqual(q.decide("Open Teams.", "Open themes."), ("open_app", {"name": "Microsoft Teams"}))
        for pair in (("Switch themes.", "Switch teams."), ("Switch teams.", "Switch themes."),
                     ("Change the theme.", None), ("Switch to the next theme.", "Switch to the next team.")):
            with self.subTest(pair):
                self.assertEqual(q.decide(*pair), following)


if __name__ == "__main__":
    unittest.main()
