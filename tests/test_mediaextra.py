"""jarvis.mediaextra: song name, the later list, like (after "allowed, allowed") and
continue watching. Fakes only: no real windows, media, Spotify, Brave or data/ files."""
import json
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from jarvis import history, mediaextra as mx
from jarvis import tools
from jarvis.media import Session

YT = "youtube.com/watch?v=abc123"


class World:
    def __init__(self):
        self.win = {"hwnd": 1, "exe": "explorer.exe", "title": "Downloads"}
        self.urls = {}
        self.sessions = []
        self.opened, self.played, self.full = [], [], []
        self.yt_likes, self.sp_likes, self.resumed = [], [], []
        self.yt_liked_state = False
        self.yt_like_result = True
        self.sp_like_result = "liked"
        self.last = None

    def front(self):
        return dict(self.win)

    def url(self, hwnd):
        return self.urls.get(hwnd, "")

    def show_page(self, title, url, hwnd=5):
        self.win = {"hwnd": hwnd, "exe": "brave.exe", "title": title + " - Brave"}
        self.urls[hwnd] = url

    def fakes(self):
        return dict(
            sessions=lambda: list(self.sessions), front=self.front, url=self.url,
            open_url=lambda u, t: self.opened.append((u, t)),
            spotify_play=lambda q: self.played.append(q),
            yt_like=lambda hwnd: (self.yt_likes.append(hwnd), self.yt_like_result)[1],
            yt_liked=lambda hwnd: self.yt_liked_state,
            spotify_like=lambda: (self.sp_likes.append(1), self.sp_like_result)[1],
            full_screen=lambda site: self.full.append(site),
            play_session=lambda s: self.resumed.append(s),
            last_watched=lambda when: self.last,
            clock=lambda: 1_790_000_000.0)


class Base(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        p = mock.patch.object(mx, "FILE", Path(self.tmp.name) / "later.json")
        p.start()
        self.addCleanup(p.stop)
        self.w = World()
        mx.enable({}, **self.w.fakes())
        self.addCleanup(mx.disable)

    def run_plan(self, name, args=None):
        return mx.plan(name, args or {}).run()

    def saved(self):
        return json.loads(mx.FILE.read_text(encoding="utf-8"))["items"]


class SongTest(Base):
    def test_playing(self):
        self.w.sessions = [Session("Spotify.exe", "Playing", "Somebody", "Gotye"),
                           Session("Brave", "Paused", "Some video", "Channel")]
        self.assertEqual(self.run_plan("song_id"), "Somebody by Gotye (Spotify).")

    def test_youtube_song(self):
        self.w.sessions = [Session("Brave", "Playing", "Kesariya (Official Video)", "Sony Music")]
        self.assertEqual(self.run_plan("song_id"),
                         "Kesariya (Official Video) by Sony Music (YouTube in Brave).")

    def test_paused_only(self):
        self.w.sessions = [Session("Spotify.exe", "Paused", "Somebody", "Gotye")]
        self.assertEqual(self.run_plan("song_id"),
                         "Nothing is playing. Paused: Somebody by Gotye (Spotify).")

    def test_nothing(self):
        self.w.sessions = [Session("Brave", "Playing", "", "")]
        self.assertEqual(self.run_plan("song_id"), mx.NO_NAME)
        self.w.sessions = []
        self.assertEqual(self.run_plan("song_id"), mx.NO_NAME)


class LaterTest(Base):
    def test_add_youtube_page(self):
        self.w.show_page("Cats compilation - YouTube", YT)
        out = self.run_plan("later", {"do": "add"})
        self.assertEqual(out, "Saved for later, number 1: Cats compilation (YouTube).")
        self.assertEqual(self.saved()[0]["url"], YT)
        self.assertEqual(self.run_plan("later", {"do": "add"}),
                         "It's already on your later list, number 1.")

    def test_add_spotify_track(self):
        self.w.sessions = [Session("Spotify.exe", "Playing", "Somebody", "Gotye")]
        out = self.run_plan("later", {"do": "add"})
        self.assertIn("Somebody by Gotye (Spotify)", out)
        self.assertEqual(self.saved()[0]["kind"], "track")

    def test_page_in_front_wins_over_spotify(self):
        self.w.sessions = [Session("Spotify.exe", "Playing", "Somebody", "Gotye")]
        self.w.show_page("Stranger Things - Netflix", "netflix.com/title/80057281")
        self.assertIn("Stranger Things (Netflix)", self.run_plan("later", {"do": "add"}))

    def test_nothing_to_save(self):
        self.w.show_page("YouTube", "youtube.com/")            # a list, not one thing
        self.assertEqual(self.run_plan("later", {"do": "add"}),
                         "Nothing to save. Open a video or play a song first.")
        self.w.show_page("Wikipedia", "en.wikipedia.org/wiki/Cat")
        self.assertIn("Nothing to save", self.run_plan("later", {"do": "add"}))
        self.assertFalse(mx.FILE.exists())

    def fill(self):
        self.w.show_page("Cats compilation - YouTube", YT)
        self.run_plan("later", {"do": "add"})
        self.w.show_page("Stranger Things - Netflix", "netflix.com/title/80057281", hwnd=6)
        self.run_plan("later", {"do": "add"})
        self.w.win = {"hwnd": 9, "exe": "spotify.exe", "title": "Spotify Premium"}
        self.w.sessions = [Session("Spotify.exe", "Paused", "Somebody", "Gotye")]
        self.run_plan("later", {"do": "add"})

    def test_list_play_remove(self):
        self.fill()
        self.assertEqual(self.run_plan("later", {"do": "list"}),
                         "Later list: 1. Cats compilation (YouTube); 2. Stranger Things "
                         "(Netflix); 3. Somebody by Gotye (Spotify).")
        self.assertEqual(self.run_plan("later", {"do": "play", "n": 1}),
                         "Opened Cats compilation (YouTube).")
        self.assertEqual(self.w.opened, [(YT, "Cats compilation")])
        self.assertEqual(self.w.full, ["youtube"])                # rule 53
        self.run_plan("later", {"do": "play", "n": 2})
        self.assertEqual(self.w.full, ["youtube"])                # a title page: no
        self.assertEqual(self.run_plan("later", {"do": "play", "n": -1}),
                         "Playing Somebody by Gotye (Spotify).")
        self.assertEqual(self.w.played, ["Somebody Gotye"])
        self.assertIn("has 3 items", self.run_plan("later", {"do": "play", "n": 7}))
        self.assertEqual(self.run_plan("later", {"do": "remove", "n": 1}),
                         "Removed Cats compilation (YouTube) from your later list.")
        self.assertEqual(len(self.saved()), 2)
        self.assertIn("2 items", self.run_plan("later", {"do": "clear"}))
        self.assertEqual(self.run_plan("later", {"do": "list"}), "Your later list is empty.")

    def test_spotify_fails(self):
        self.fill()
        mx._ex["spotify_play"] = mock.Mock(side_effect=TimeoutError("no"))
        out = self.run_plan("later", {"do": "play", "n": 3})
        self.assertIsInstance(out, tools.Failed)

    def test_bad_args(self):
        with self.assertRaises(tools.ToolError):
            mx.plan("later", {"do": "play", "n": "x"})
        with self.assertRaises(tools.ToolError):
            mx.plan("later", {"do": "eat"})


class LikeTest(Base):
    def test_video_confirm_then_like(self):
        self.w.show_page("Cats compilation - YouTube", YT)
        c = self.run_plan("like", {"target": "video"})
        self.assertTrue(c.at_once)
        self.assertEqual(c.question,
                         "Like this YouTube video, Cats compilation? Say 'allowed, allowed'.")
        self.assertEqual(self.w.yt_likes, [])                    # nothing before the OK
        self.assertEqual(c.resume(), "Liked Cats compilation.")
        self.assertEqual(self.w.yt_likes, [5])

    def test_page_changed(self):
        self.w.show_page("Cats compilation - YouTube", YT)
        c = self.run_plan("like", {"target": "video"})
        self.w.show_page("Dogs - YouTube", "youtube.com/watch?v=dog", hwnd=5)
        self.assertEqual(c.resume(), "The page changed, so I didn't like anything.")
        self.assertEqual(self.w.yt_likes, [])

    def test_already_liked(self):
        self.w.show_page("Cats compilation - YouTube", YT)
        self.w.yt_liked_state = True
        c = self.run_plan("like", {"target": "video"})
        self.assertEqual(c.resume(), "You already like this video.")
        self.assertEqual(self.w.yt_likes, [])

    def test_labels_missing_is_failed(self):
        self.w.show_page("Cats compilation - YouTube", YT)
        self.w.yt_like_result = None
        out = self.run_plan("like", {"target": "video"}).resume()
        self.assertIsInstance(out, tools.Failed)

    def test_a_question_from_the_click_is_not_reported_as_liked(self):
        self.w.show_page("Cats compilation - YouTube", YT)
        self.w.yt_like_result = tools.Confirm("Click it?", lambda: "Clicked.")
        self.assertIs(self.run_plan("like", {"target": "video"}).resume(), self.w.yt_like_result)

    def test_real_yt_like_without_labels(self):
        # Also hide the package attribute: once another test file imported labels,
        # `from . import labels` finds it there and sys.modules alone doesn't hide it
        # (failed only when run after the labels tests, 2026-11-27).
        import jarvis
        with mock.patch.dict(sys.modules, {"jarvis.labels": None}), \
                mock.patch.object(jarvis, "labels", None, create=True):
            self.assertIsNone(mx._real_yt_like(5))

    def test_no_youtube_in_front(self):
        self.w.show_page("Wikipedia", "en.wikipedia.org/wiki/Cat")
        self.assertEqual(self.run_plan("like", {"target": "video"}), "No YouTube video is in front.")

    def test_song(self):
        self.w.sessions = [Session("Spotify.exe", "Playing", "Somebody", "Gotye")]
        c = self.run_plan("like", {"target": "song"})
        self.assertTrue(c.at_once)
        self.assertEqual(c.question, "Like Somebody by Gotye on Spotify? Say 'allowed, allowed'.")
        self.assertEqual(self.w.sp_likes, [])
        self.assertEqual(c.resume(), "Added Somebody to your Liked Songs.")
        self.w.sp_like_result = "already"
        self.assertEqual(c.resume(), "Somebody is already in your Liked Songs.")
        self.w.sp_like_result = "no_button"
        self.assertIsInstance(c.resume(), tools.Failed)

    def test_song_changed(self):
        self.w.sessions = [Session("Spotify.exe", "Playing", "Somebody", "Gotye")]
        c = self.run_plan("like", {"target": "song"})
        self.w.sessions = [Session("Spotify.exe", "Playing", "Other", "Band")]
        self.assertEqual(c.resume(), "The song changed, so I didn't like anything.")
        self.assertEqual(self.w.sp_likes, [])

    def test_no_spotify(self):
        self.assertEqual(self.run_plan("like", {"target": "song"}), "Nothing is playing on Spotify.")


class ContinueTest(Base):
    def test_paused_video_plays_again(self):
        s = Session("Brave", "Paused", "Cats compilation", "")
        self.w.sessions = [Session("Spotify.exe", "Paused", "Somebody", "Gotye"), s]
        out = self.run_plan("continue_watching")
        self.assertEqual(self.w.resumed, [s])
        self.assertIn("Playing", out)
        self.assertEqual(self.w.opened, [])

    def test_from_history_netflix(self):
        self.w.last = {"url": "netflix.com/watch/8123", "title": "Netflix", "path": ""}
        out = self.run_plan("continue_watching", {"when": "last night"})
        self.assertEqual(self.w.opened, [("netflix.com/watch/8123", None)])
        self.assertEqual(self.w.full, ["netflix"])
        self.assertIn("Opened", out)

    def test_from_history_file(self):
        self.w.last = {"url": "", "title": "Movie.mkv", "path": r"E:\Movies\Movie.mkv"}
        got = []
        history.enable({}, open_file=lambda p: got.append(p))
        self.addCleanup(history.disable)
        self.assertEqual(self.run_plan("continue_watching"), "Opened Movie.mkv again.")
        self.assertEqual(got, [r"E:\Movies\Movie.mkv"])

    def test_nothing(self):
        self.assertIsInstance(self.run_plan("continue_watching"), tools.Failed)


class MatchTest(unittest.TestCase):
    POS = {
        "what song is this": ("song_id", {}), "what's playing": ("song_id", {}),
        "which song is this": ("song_id", {}), "ye kaunsa gaana hai": ("song_id", {}),
        "what's this song": ("song_id", {}), "who sings this": ("song_id", {}),
        "Hey Jarvis, what song is playing?": ("song_id", {}),
        "save this for later": ("later", {"do": "add"}),
        "add this to my later list": ("later", {"do": "add"}),
        "watch this later": ("later", {"do": "add"}),
        "what's on my later list": ("later", {"do": "list"}),
        "play the first thing on my later list": ("later", {"do": "play", "n": 1}),
        "play number 2 from my later list": ("later", {"do": "play", "n": 2}),
        "open the last one from my later list": ("later", {"do": "play", "n": -1}),
        "remove the first thing from my later list": ("later", {"do": "remove", "n": 1}),
        "like this video": ("like", {"target": "video"}),
        "like this song": ("like", {"target": "song"}),
        "add this song to my liked songs": ("like", {"target": "song"}),
        "ye video like karo": ("like", {"target": "video"}),
        "continue what I was watching": ("continue_watching", {"when": ""}),
        "continue what I was watching last night": ("continue_watching", {"when": "last night"}),
        "resume my show": ("continue_watching", {"when": ""}),
    }
    NEG = ["this song is great", "I like this video", "I like this song", "like and subscribe",
           "smash that like button", "what song should I play", "which song do you like",
           "I'll watch this later", "I'll save this for later", "he said like this video",
           "like this", "like it", "what's the plan", "remove it", "continue",
           "show me my watch later", "add this to watch later", "save this to watch later",   # YouTube's list
           "the later list is long", "I was watching that last night"]

    def test_positives(self):
        for said, want in self.POS.items():
            self.assertEqual(mx.match(said), want, said)

    def test_negatives(self):
        for said in self.NEG:
            self.assertIsNone(mx.match(said), said)

    def test_alt_disagrees(self):
        self.assertIsNone(mx.match("like this video", alt="I like this video"))
        self.assertIsNone(mx.match("remove the first thing from my later list",
                                   alt="remove the first thing from my letter list"))
        self.assertIsNotNone(mx.match("what song is this", alt="what's on this"))
        self.assertEqual(mx.match("like this video", alt="like this video"),
                         ("like", {"target": "video"}))

    def test_commands_examples_match(self):
        for c in mx.COMMANDS:
            for say in c["say"]:
                got = mx.match(say)
                self.assertIsNotNone(got, say)
                self.assertEqual(got[0], c["action"], say)

    def test_off(self):
        mx.disable()
        self.assertEqual(mx.plan("song_id", {}).run(), mx.OFF)
        self.assertIsNone(mx.plan("recall", {}))


if __name__ == "__main__":
    unittest.main()
