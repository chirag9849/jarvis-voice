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
    # The real window was found when Spotify was open (2026-12-25); also for `discover -s tests`.
    w = mock.patch.object(spotify, "_spotify_window", return_value=None)
    w.start()
    unittest.addModuleCleanup(w.stop)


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

    def slow_open(self, said_list, row_name, scan_s):
        """The library look takes `scan_s` seconds (a long library, a slow Spotify), then
        the click shows the list. Returns the buttons of the third row."""
        start = self.home()
        shows, buttons = self.three(f"{row_name} - playlist by Kiran | Spotify", row_name)
        clock = FakeClock()

        def open_lib(win, rx, sleep=None):
            if not rx.search(row_name):
                return ""
            clock.t += scan_s
            start._kids = shows._kids
            return row_name
        with mock.patch.object(spotify, "open_from_library", side_effect=open_lib), \
                mock.patch.object(spotify, "_open_window", return_value=start):
            spotify.play_nth(3, said_list, sleep=clock.sleep, clock=clock.now)
        return buttons

    def test_a_slow_library_look_leaves_time_to_see_the_list(self):
        # Audit 2026-12-04 17:17: the 10 s deadline was set before the library look, which
        # took 17 s, so a list that had opened was reported as "couldn't open".
        buttons = self.slow_open("gym", "Gym", scan_s=15.0)
        self.assertEqual([b.invoked for b in buttons], [0, 0, 1])

    def test_his_own_list_opens_the_proven_way_after_a_slow_look(self):
        buttons = self.slow_open("hindi", "Hindi", scan_s=15.0)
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


class ScrollView:
    """A fake virtualized song list: only the rows in view exist (as Spotify draws
    ~30-50 at a time), and the view scrolls by ScrollPattern percent."""

    def __init__(self, songs, shown=20, start_pct=0.0, readable=True):
        self.songs = songs                      # [(pos, title)], the whole list in order
        self.shown, self.pct, self.readable = shown, start_pct, readable
        self.buttons = {}
        self.grid = Ctrl("DataGridControl", "Hindi")
        self.grid.GetChildren = self.drawn
        self.grid.GetParentControl = lambda: self
        self.VerticallyScrollable = True
        self.VerticalViewSize = 100.0 * shown / max(1, len(songs))
        self.scrolls = []

    # the view's own pattern
    def GetPattern(self, _id):
        return self if self.readable else None

    def GetParentControl(self):
        return None

    @property
    def VerticalScrollPercent(self):
        return self.pct

    def SetScrollPercent(self, _h, v):
        self.scrolls.append(v)
        self.pct = v

    def drawn(self):
        first = int(round((len(self.songs) - self.shown) * self.pct / 100.0))
        first = max(0, min(first, len(self.songs) - self.shown))
        out = [Ctrl("HeaderControl", "header"),
               Ctrl("DataItemControl", "# Title Album Date added")]
        for pos, title in self.songs[first:first + self.shown]:
            row, button = song_row(pos, title)
            self.buttons.setdefault(title, []).append(button)
            out.append(row)
        return out

    def played(self):
        return [t for t, bs in self.buttons.items() if any(b.invoked for b in bs)]

    def window(self):
        library = Ctrl("DataGridControl", "Your Library",
                       [song_row(3, "Hindi Pinned Downloaded Playlist")[0]])
        doc = Ctrl("DocumentControl", "Spotify - Hindi", [self.grid])
        return Ctrl("WindowControl", "Spotify Premium", [library, doc])


class RowKindsTest(unittest.TestCase):
    """Audit 2026-12-04: "the third song" counted the rows on screen. Each kind of row
    Spotify draws, on a fake tree: never the real Spotify."""

    nth = PlayNthTest.nth

    SONGS = [(i, f"Song {i}") for i in range(1, 101)]

    def test_scrolled_down_counts_from_the_top_of_the_list(self):
        view = ScrollView(self.SONGS, shown=20, start_pct=50.0)
        self.assertEqual(self.nth(view.window(), 3), "3 Song 3")
        self.assertEqual(view.played(), ["Song 3"])          # not "Song 43"
        self.assertEqual(view.scrolls[0], 0.0)

    def test_at_the_top_no_scroll(self):
        view = ScrollView(self.SONGS, shown=20)
        self.nth(view.window(), 3)
        self.assertEqual(view.played(), ["Song 3"])
        self.assertEqual(view.scrolls, [])

    def test_a_song_below_the_drawn_rows_is_scrolled_to(self):
        view = ScrollView(self.SONGS, shown=20)
        self.assertEqual(self.nth(view.window(), 45), "45 Song 45")
        self.assertEqual(view.played(), ["Song 45"])

    def test_past_the_end_of_the_list(self):
        view = ScrollView(self.SONGS[:30], shown=20)
        with self.assertRaises(LookupError):
            self.nth(view.window(), 31)
        self.assertEqual(view.played(), [])

    def test_scrolled_and_the_view_unreadable_never_guesses(self):
        # No scroll pattern: rows 41-60 with no gaps could be a scrolled list. The eyes
        # look (LookupError), never row 43.
        view = ScrollView(self.SONGS, shown=20, start_pct=50.0, readable=False)
        with self.assertRaises(LookupError):
            self.nth(view.window(), 3)
        self.assertEqual(view.played(), [])

    def test_the_header_row_never_counts(self):
        rows = [song_row(i, t) for i, t in ((1, "One"), (2, "Two"), (3, "Three"))]
        header = Ctrl("DataItemControl", "# Title Album Date added Duration",
                      [Ctrl("ButtonControl", "Play header")])
        win = window("Liked Songs", [header] + [r for r, _ in rows])
        self.nth(win, 1)
        self.assertEqual([b.invoked for _, b in rows], [1, 0, 0])

    def test_the_recommended_block_is_never_the_list(self):
        rec = [song_row(i, f"Rec {i}") for i in (1, 2, 3)]
        recommended = Ctrl("DataGridControl",
                           "Recommended based on what's in this playlist",
                           [r for r, _ in rec])
        mine = [song_row(i, t) for i, t in ((1, "One"), (2, "Two"), (3, "Three"))]
        win = window("Hindi", [r for r, _ in mine], grid_name="Hindi")
        doc = win._kids[1]
        doc._kids = [recommended] + doc._kids      # drawn first, still not the list
        self.nth(win, 3)
        self.assertEqual([b.invoked for _, b in mine], [0, 0, 1])
        self.assertEqual([b.invoked for _, b in rec], [0, 0, 0])
        # A page whose own list is empty: the recommended block isn't taken instead.
        doc._kids = [Ctrl("DataGridControl", "Hindi", []), recommended]
        with self.assertRaises(LookupError):
            self.nth(win, 3)
        self.assertEqual([b.invoked for _, b in rec], [0, 0, 0])

    def test_an_album_with_two_discs(self):
        d1 = [song_row(i, f"A{i}") for i in (1, 2, 3)]
        disc = Ctrl("DataItemControl", "Disc 2", [Ctrl("ButtonControl", "Play Disc 2")])
        d2 = [song_row(i, f"B{i}") for i in (1, 2, 3)]
        win = window("Album", [r for r, _ in d1] + [disc] + [r for r, _ in d2])
        self.nth(win, 3)
        self.assertEqual([b.invoked for _, b in d1 + d2], [0, 0, 1, 0, 0, 0])

    def test_a_filtered_list_counts_what_he_sees(self):
        # "Search in playlist" left showing: the songs keep their own numbers.
        rows = [song_row(i, t) for i, t in ((4, "Namastute"), (9, "11K"), (12, "Kesariya"))]
        win = window("Hindi", [r for r, _ in rows])
        self.nth(win, 3)
        self.assertEqual([b.invoked for _, b in rows], [0, 0, 1])

    def test_a_song_gone_from_spotify_is_not_skipped_over(self):
        rows = [song_row(1, "One"), song_row(2, "Two")]
        gone = Ctrl("DataItemControl", "3 Play by Various Artists", [])
        four = song_row(4, "Four")
        win = window("Hindi", [r for r, _ in rows] + [gone, four[0]])
        with self.assertRaises(LookupError):          # the eyes look; never song 4
            self.nth(win, 3)
        self.assertEqual(four[1].invoked, 0)

    def test_a_pinned_library_row_is_never_counted(self):
        rows = [song_row(i, t) for i, t in ((1, "One"), (2, "Two"))]
        win = window("Hindi", [r for r, _ in rows])
        win._kids[0]._kids = [song_row(3, "Hindi Pinned Downloaded Playlist")[0]]
        with self.assertRaises(LookupError):
            self.nth(win, 3)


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


class ThirdSongAudit1204(unittest.TestCase):
    """Audit 2026-12-04 17:16: "Play the third song from my Hindi playlist" took 50 s."""

    SAID = "Play the third song from my Hindi playlist."

    def test_the_replay_of_that_command(self):
        got = brain.sanity_check(self.SAID, "spotify_play",
                                 {"query": "third song from Hindi playlist",
                                  "kind": "playlist"})
        self.assertEqual(got, ("pick_song", {"n": 3, "list": "hindi"}))
        t = tools.Tools.__new__(tools.Tools)
        with mock.patch.object(spotify, "play_nth", return_value="3 Three") as nth, \
                mock.patch("jarvis.media.shared", return_value=FakeSessions(True)), \
                mock.patch.object(tools, "_spotify_eyes") as eyes, \
                mock.patch.object(tools.time, "sleep"):
            self.assertIsNone(t._pick_song(**got[1]).run())
        nth.assert_called_once_with(3, "hindi")
        eyes.assert_not_called()

    def test_the_eyes_job_never_double_clicks_or_clicks_a_link(self):
        t = tools.Tools.__new__(tools.Tools)
        with mock.patch.object(spotify, "play_nth", side_effect=LookupError("x")), \
                mock.patch("jarvis.media.shared", return_value=FakeSessions(False)), \
                mock.patch.object(tools, "_spotify_eyes", return_value="eyes") as eyes, \
                mock.patch.object(tools.time, "sleep"):
            t._pick_song(3, "hindi").run()
        job = eyes.call_args.args[0]
        self.assertIn("Never click a song's title", job)
        self.assertIn("do not double-click", job)
        self.assertNotIn("double-click that", job)
        self.assertEqual(eyes.call_args.kwargs["guard"], "hindi")

    def test_a_library_row_may_carry_what_spotify_adds(self):
        rx = spotify.library_row_rx("Hindi")
        for name in ("Hindi", "Hindi Playlist \u2022 Kiran",
                     "Hindi Pinned Downloaded Playlist \u2022 Kiran",
                     "hindi pinned playlist \u2022 Kiran"):
            self.assertTrue(rx.search(name), name)
        for name in ("Hindi Hits", "Hindi Hits Playlist \u2022 X", "Old Hindi"):
            self.assertFalse(rx.search(name), name)

    def test_a_missed_library_row_logs_the_rows_it_saw(self):
        win = window("Home", [])
        with self.assertLogs("jarvis", level="INFO") as cap:
            got = spotify.open_from_library(win, spotify.library_row_rx("Gym"),
                                            sleep=lambda s: None)
        self.assertEqual(got, "")
        text = "\n".join(cap.output)
        self.assertIn("no library row matches", text)
        self.assertIn("rows seen (1)", text)
        self.assertIn("Hindi", text)

    def test_the_guard_ends_a_click_that_leaves_the_list(self):
        from jarvis import eyes
        pages = iter(["Home", "Hindi", "Hindi", "Some Album"])
        g = tools.ListGuard(world=lambda win: next(pages), expect="hindi")
        g.after_act(1)                 # Home: not the named list yet
        g.after_act(1)                 # Hindi: the list to stay on
        g.after_act(1)                 # still Hindi
        with self.assertRaises(eyes.Stop) as cm:
            g.after_act(1)             # an album page: a wrong click
        self.assertEqual(str(cm.exception), "left the list")
        self.assertTrue(g(1))          # the guard never blocks an action itself

    def test_a_wrong_click_goes_back_and_tries_once_more(self):
        from jarvis import eyes
        calls = []

        def fallback(job, hwnd, check=None, page_ok=None, what=""):
            calls.append(page_ok)
            if len(calls) == 1:
                return False, eyes.Result(ok=False, stopped="left the list")
            return True, eyes.Result(ok=True, said="DONE")
        win = SimpleNamespace(NativeWindowHandle=5)
        with mock.patch.object(spotify, "_spotify_window", return_value=win), \
                mock.patch.object(spotify, "go_back", return_value=True) as back, \
                mock.patch.object(eyes, "get", return_value=object()), \
                mock.patch.object(eyes, "fallback", side_effect=fallback), \
                mock.patch("jarvis.winfocus.bring_to_front"), \
                mock.patch.object(tools.time, "sleep"):
            out = tools._spotify_eyes("job", "the third song", guard="hindi")
        self.assertIsNone(out)
        back.assert_called_once()
        self.assertEqual(len(calls), 2)
        self.assertIsInstance(calls[0], tools.ListGuard)


class FollowUp1204(unittest.TestCase):
    """Audit 2026-12-04 17:33 / 17:34 (second live run)."""

    def test_the_list_is_kept_however_he_says_it(self):
        for said in ("Play the third song from my Hindi playlist.",
                     "play the third song from Hindi playlist",
                     "Play the third song from Hindi.",
                     "play the third song in my hindi list",
                     "play the third song from hindi and then pause"):
            self.assertEqual(brain.nth_song(said), {"n": 3, "list": "hindi"}, said)
        for said in ("play the third song on the list", "play the third song from the top",
                     "play the third song", "play the third song on spotify"):
            self.assertEqual(brain.nth_song(said), {"n": 3}, said)

    def test_the_other_hearing_may_name_the_list(self):
        got = brain.sanity_check("play the third song", "spotify_resume", {},
                                 alt="play the third song from my hindi playlist")
        self.assertEqual(got, ("pick_song", {"n": 3, "list": "hindi"}))

    def test_a_continuation_with_a_full_sentence_keeps_its_own_list(self):
        last = {"tool": "pick_song", "args": {"n": 3, "list": "hindi"}, "age": 20.0}
        got = brain.sanity_check("Play the third song from my Hindi playlist.",
                                 "spotify_play", {"query": "third song hindi"}, last=last)
        self.assertEqual(got, ("pick_song", {"n": 3, "list": "hindi"}))

    def test_a_real_continuation_keeps_the_earlier_list(self):
        last = {"tool": "pick_song", "args": {"n": 3, "list": "hindi"}, "age": 20.0}
        got = brain.sanity_check("play the third song again", "spotify_resume", {},
                                 last=last)
        self.assertEqual(got, ("pick_song", {"n": 3, "list": "hindi"}))
        got = brain.sanity_check("play the third song from my Meetha Paani playlist",
                                 "spotify_resume", {}, last=last)
        self.assertEqual(got[1]["list"], "meetha paani")      # his new words override

    def test_the_playing_song_has_no_number_in_its_row_name(self):
        rows = [song_row(1, "One")[0], song_row(2, "Two")[0]]
        playing, button = song_row(0, "Echo")
        rows += [playing, song_row(4, "Four")[0]]
        win = window("Hindi", rows)
        clock = FakeClock()
        with mock.patch.object(spotify, "_open_window", return_value=win):
            spotify.play_nth(3, sleep=clock.sleep, clock=clock.now)
        self.assertEqual(button.invoked, 1)

    def test_an_unnumbered_row_is_not_taken_without_both_neighbours(self):
        rows = [song_row(1, "One")[0], song_row(0, "Echo")[0], song_row(4, "Four")[0]]
        clock = FakeClock()
        with mock.patch.object(spotify, "_open_window", return_value=window("Hindi", rows)):
            with self.assertLogs("jarvis", level="INFO") as cap, \
                    self.assertRaises(LookupError):
                spotify.play_nth(3, sleep=clock.sleep, clock=clock.now)
        self.assertIn("song 3 not found; rows drawn", "\n".join(cap.output))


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
