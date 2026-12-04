"""Design note: "Play Echo from my liked songs" searched all of Spotify ("it
cannot play specific songs from my liked songs ... Hardcode it somehow"; the same for his
own playlists). Now: fixed words -> playlist_song -> the list's own "Search in playlist"
box. Fake Spotify tree: never the real Spotify. The lists known by name are made up here
(TEST_LISTS), never read from playlists.owner.json or playlists.local.json."""
import unittest
from types import SimpleNamespace
from unittest import mock

from jarvis import brain, playlists, quicklane, spotify, tools

LIKED = "Liked Songs"
# Made-up lists known by name, in place of the files' own lists ("Meetha Paani" is heard
# as "Mita Pani" or "meetha pani"; "gym" stays unknown).
TEST_LISTS = {"Meetha Paani": (), "Hindi": (),
              "Your All-Time Top Songs": ("all time top", "all time top songs"),
              "My Shazam Tracks": ("shazam",)}


def setUpModule():
    p = mock.patch.object(playlists, "LISTS", dict(TEST_LISTS))
    p.start()
    unittest.addModuleCleanup(p.stop)


def want(song, lst):
    return {"song": song, "list": lst}


class WordsTest(unittest.TestCase):
    def test_a_song_from_one_of_his_lists(self):
        for said, song, lst in (
                ("Play Echo from my light songs.", "Echo", LIKED),
                ("Play Echo from my liked songs.", "Echo", LIKED),
                ("Always play echo from my liked songs.", "echo", LIKED),
                ("play Echo on my light songs", "Echo", LIKED),
                ("Play the song Numb in my likes", "Numb", LIKED),
                ("Play Echo by RSCL from my liked songs on Spotify.", "Echo by RSCL", LIKED),
                ("From my liked songs, play Timeless.", "Timeless", LIKED),
                ("Open Spotify and play Echo from my liked songs", "Echo", LIKED),
                ("Play Lost in Japan from my liked songs", "Lost in Japan", LIKED),
                ("play Hold On from my liked songs", "Hold On", LIKED),
                ("play Cheer Up in Hindi", "Cheer Up", "Hindi"),
                ("play Switch Off from my liked songs", "Switch Off", LIKED),
                ("Play Kesariya from my Hindi playlist.", "Kesariya", "Hindi"),
                ("Play Kesariya in Hindi.", "Kesariya", "Hindi"),
                ("Search Kesariya in my Hindi songs", "Kesariya", "Hindi"),
                ("Play Namastute from Mita Pani.", "Namastute", "Meetha Paani"),
                ("Play Nanchaku from my meetha pani playlist", "Nanchaku", "Meetha Paani"),
                ("Play some Seedhe Maut from my Hindi playlist", "Seedhe Maut", "Hindi"),
                ("play Seedhe Maut songs from my liked songs", "Seedhe Maut", LIKED),
                ("play a Seedhe Maut song from my liked songs", "Seedhe Maut", LIKED),
                ("Hindi playlist se Kesariya chala do", "Kesariya", "Hindi"),
                ("play Sunflower from my shazam playlist", "Sunflower", "My Shazam Tracks"),
                ("play Echo from my gym playlist", "Echo", "gym"),
                ("Play Mr. Brightside from my liked songs.", "Mr Brightside", LIKED)):
            got = playlists.request(said)
            self.assertIsNotNone(got, said)
            self.assertEqual(got["list"], lst, said)
            self.assertEqual(got["song"].lower(), song.lower(), said)

    def test_other_requests_are_left_alone(self):
        for said in ("Play my liked songs.", "Play songs from my liked songs",
                     "play something from my Hindi playlist", "play my Hindi playlist",
                     "play a random song from my liked songs", "shuffle my liked songs",
                     "play the third song on my liked songs", "play song number 2 in Hindi",
                     "play top songs from my Hindi playlist", "play Hindi songs",
                     "add this song to my liked songs", "remove Echo from my liked songs",
                     "don't play Echo from my liked songs", "play this song in Hindi",
                     "play the next song in my liked songs", "play the video in Hindi",
                     "play Mockingjay in Hindi on Netflix", "search how to cook rice in Hindi",
                     "play Kesariya from Brahmastra", "play Lost in Japan",
                     "play Echo on Spotify", "play the news in Hindi",
                     "I liked that song in my playlist"):
            self.assertIsNone(playlists.request(said), said)

    def test_no_model_needs_a_plain_start_and_the_same_second_hearing(self):
        self.assertEqual(playlists.decide("Play Echo from my liked songs.",
                                          "Always play echo from my liked songs."),
                         ("playlist_song", want("Echo", LIKED)))
        self.assertEqual(playlists.decide("Play Echo from my liked songs.", None),
                         ("playlist_song", want("Echo", LIKED)))
        self.assertIsNone(playlists.decide("Play Echo from my liked songs.",
                                           "Play Numb from my liked songs."))
        self.assertIsNone(playlists.decide("Play Echo from my liked songs.", "He joined us."))
        self.assertIsNone(playlists.decide("I told him to play Echo from my liked songs.", None))

    def test_a_screen_he_names_goes_along(self):
        self.assertEqual(playlists.decide("Play Echo from my liked songs on the second monitor",
                                          None),
                         ("playlist_song", {"song": "Echo", "list": LIKED, "monitor": 2}))

    def test_seedhe_maut_is_spelled_right(self):
        for wrong in ("Sidhe Maut", "sidhe maut", "Siddhe Maut", "Seedha Maut"):
            self.assertEqual(playlists.spell(f"{wrong} songs"), "Seedhe Maut songs", wrong)
        self.assertEqual(playlists.spell("Seedha Paani"), "Seedha Paani")   # no "Maut"
        self.assertEqual(playlists.request("play sidhe maut from my Hindi playlist")["song"],
                         "Seedhe Maut")


class LoadListsTest(unittest.TestCase):
    """The names come from files next to the package, never from the code (the author's
    own lists are in his private playlists.owner.json; a user's in playlists.local.json)."""

    def write(self, root, name, text):
        (root / name).write_text(text, encoding="utf-8")

    def test_files_first_then_spotifys_own_lists(self):
        import tempfile
        from pathlib import Path
        with tempfile.TemporaryDirectory() as d:
            root = Path(d)
            self.write(root, "playlists.owner.json", '{"Road trip": [], "Gym Mix": ["gym"]}')
            self.write(root, "playlists.local.json", '{"Gym Mix": ["workout"], "Chill": []}')
            got = playlists.load_lists(root)
        self.assertEqual(list(got), ["Road trip", "Gym Mix", "Chill",
                                     "Your All-Time Top Songs", "My Shazam Tracks"])
        self.assertEqual(got["Gym Mix"], ("workout",))         # the later file wins

    def test_missing_or_damaged_files_leave_spotifys_lists(self):
        import tempfile
        from pathlib import Path
        with tempfile.TemporaryDirectory() as d:
            root = Path(d)
            self.write(root, "playlists.local.json", '{"Cut off": [')
            self.write(root, "playlists.owner.json", '["not", "a", "dict"]')
            got = playlists.load_lists(root)
        self.assertEqual(got, playlists.SPOTIFY_LISTS)

    def test_a_file_saved_with_a_byte_order_mark_still_loads(self):
        # PowerShell 5's Set-Content -Encoding UTF8 starts the file with a BOM.
        import tempfile
        from pathlib import Path
        with tempfile.TemporaryDirectory() as d:
            root = Path(d)
            (root / "playlists.local.json").write_text('{"Chill": ["chill"]}',
                                                       encoding="utf-8-sig")
            got = playlists.load_lists(root)
        self.assertEqual(got["Chill"], ("chill",))

    def test_the_code_names_no_personal_list(self):
        self.assertEqual(set(playlists.SPOTIFY_LISTS),
                         {"Your All-Time Top Songs", "My Shazam Tracks"})


class AfterClaudeTest(unittest.TestCase):
    def check(self, said, tool, args, **kw):
        return brain.sanity_check(said, tool, args, **kw)

    def test_claudes_search_of_all_spotify_becomes_the_list(self):
        self.assertEqual(self.check("Play Echo from my light songs.", "spotify_play",
                                    {"query": "Echo", "kind": "track"}),
                         ("playlist_song", want("Echo", LIKED)))

    def test_claudes_spelling_is_a_second_try(self):
        got = self.check("Play Kesaria in Hindi.", "spotify_play",
                         {"query": "Kesariya", "kind": "track"})
        self.assertEqual(got, ("playlist_song",
                               {"song": "Kesaria", "list": "Hindi", "also": "Kesariya"}))

    def test_other_choices_for_the_same_words(self):
        for tool, args in (("spotify_resume", {}), ("ask", {"question": "Which Echo?"}),
                           ("screen_task", {"goal": "play Echo from liked songs"}),
                           ("media", {"action": "play"})):
            self.assertEqual(self.check("Play Echo from my liked songs.", tool, args)[0],
                             "playlist_song", tool)

    def test_whole_list_and_numbers_stay_as_they_were(self):
        self.assertEqual(self.check("Play my liked songs.", "spotify_play",
                                    {"query": "liked songs", "kind": "playlist"})[0],
                         "spotify_play")
        self.assertEqual(self.check("Play the third song on my liked songs.", "spotify_play",
                                    {"query": "liked songs", "kind": "playlist"})[0],
                         "pick_song")

    def test_another_step_of_the_same_request_is_left_alone(self):
        self.assertEqual(self.check("Open WhatsApp and play Echo from my liked songs",
                                    "open_app", {"name": "WhatsApp"}, multi=True)[0],
                         "open_app")

    def test_talk_to_someone_else_stays_ignored(self):
        self.assertEqual(self.check("He told me to play Echo from my liked songs.",
                                    "ignore", {})[0], "ignore")

    def test_the_words_ask_for_it(self):
        self.assertTrue(brain.has_evidence("playlist_song", "play echo from my liked songs"))
        self.assertTrue(brain.starts_playback("playlist_song", {}))


class LaneTest(unittest.TestCase):
    def test_the_local_lane_takes_it_before_habits(self):
        from jarvis import app, habits
        fake = SimpleNamespace(_extras_on=lambda: False)
        entry = {}
        with mock.patch.object(quicklane, "enabled", return_value=True), \
                mock.patch.object(habits, "enabled", return_value=True), \
                mock.patch.object(habits, "decide",
                                  return_value=("spotify_play", {"query": "Echo"})):
            got = app.Jarvis._habit_lane(fake, "Play Echo from my liked songs.", None, None,
                                         entry)
        self.assertEqual(got, ("playlist_song", want("Echo", LIKED)))
        self.assertTrue((entry.get("quick") or {}).get("hit"))


# ---- a fake Spotify with a "Search in playlist" box -------------------------------------

class Ctrl:
    def __init__(self, kind, name="", kids=(), on_invoke=None):
        self.ControlTypeName, self.Name, self._kids = kind, name, list(kids)
        self.invoked, self.on_invoke = 0, on_invoke

    def GetChildren(self):
        return list(self._kids)

    def GetInvokePattern(self):
        def go():
            self.invoked += 1
            if self.on_invoke:
                self.on_invoke()
        return SimpleNamespace(Invoke=go)


class Box(Ctrl):
    def __init__(self, on_value):
        super().__init__("EditControl", "Search in playlist")
        self.value, self.values, self.on_value = "", [], on_value

    def GetValuePattern(self):
        def set_value(v):
            self.value = v
            self.values.append(v)
            self.on_value()
        return SimpleNamespace(SetValue=set_value)


class FakeList:
    """One list's page: a header with the search button / box, and the filtered grid."""

    def __init__(self, name, songs, title=None, start="Home", library_button=None,
                 playing=""):
        self.playing = playing
        self.name, self.songs = name, songs
        self.title = title or name
        self.played = []
        self.rows_seen = {}
        self.box = Box(self.render)
        self.button = Ctrl("ButtonControl", "Search in playlist", on_invoke=self.open_box)
        self.header = Ctrl("GroupControl", "header", [self.button])
        self.page = Ctrl("GroupControl", "page")
        self.doc = Ctrl("DocumentControl", playing or f"Spotify - {start}", [self.page])
        row_name = name
        self.lib_button = Ctrl("ButtonControl", library_button or name,
                               on_invoke=self.show)
        library = Ctrl("DataGridControl", "Your Library", [
            Ctrl("DataItemControl", row_name,
                 [Ctrl("ButtonControl", f"Play {name}"), self.lib_button])])
        self.win = Ctrl("WindowControl", "Spotify Premium", [library, self.doc])

    def show(self):
        self.doc.Name = self.playing or (
            self.title if " - " in self.title else f"Spotify - {self.title}")
        self.render()

    def open_box(self):
        self.header._kids = [self.box]

    def render(self):
        words = self.box.value.lower().split()
        hits = [(i, t, a) for i, (t, a) in enumerate(self.songs, 1)
                if all(w in f"{t} {a}".lower() for w in words)]
        rows = []
        for i, t, a in hits:
            play = Ctrl("ButtonControl", f"Play {t} by {a}",
                        on_invoke=lambda t=t: self.played.append(t))
            rows.append(Ctrl("DataItemControl", f"{i} {t}",
                             [Ctrl("DataItemControl", "", [play])]))
        grid = Ctrl("DataGridControl", self.name, rows)
        other = Ctrl("DataGridControl", "Recommended based on what's in this playlist", [
            Ctrl("DataItemControl", "1 Other", [Ctrl("ButtonControl", "Play Other by X")])])
        self.page._kids = [self.header] + ([grid] if hits else []) + [other]


SONGS = [("Echoes of You", "Nobody"), ("Echo", "RSCL, Repiet, Julia Kleijn"),
         ("Timeless", "The Weeknd, Playboi Carti"), ("Namastute", "Seedhe Maut"),
         ("11K", "Seedhe Maut"), ("Kesariya", "Pritam, Arijit Singh")]


class Clock:
    t = 0.0

    def now(self):
        return self.t

    def sleep(self, s):
        self.t += s


class PlayFromListTest(unittest.TestCase):
    def run_it(self, fake, lst, song, **kw):
        clock = Clock()
        with mock.patch.object(spotify, "_open_window", return_value=fake.win), \
                mock.patch.object(spotify, "_find_window", return_value=fake.win), \
                mock.patch.object(spotify, "_bring_to_front"), \
                mock.patch.object(spotify.os, "startfile",
                                  side_effect=lambda uri: fake.show()) as start:
            try:
                return spotify.play_from_list(lst, song, sleep=clock.sleep,
                                              clock=clock.now, **kw)
            finally:
                self.started = start

    def test_the_exact_title_wins_in_liked_songs(self):
        fake = FakeList(LIKED, SONGS)
        got = self.run_it(fake, LIKED, "Echo")
        self.assertEqual(fake.played, ["Echo"])
        self.assertEqual(got["title"], "Echo")
        self.assertEqual(self.started.call_args.args, (spotify.LIKED_URI,))
        self.assertEqual(fake.box.value, "", "the filter is cleared")

    def test_title_and_artist(self):
        fake = FakeList(LIKED, SONGS)
        self.run_it(fake, LIKED, "Echo by RSCL")
        self.assertEqual(fake.played, ["Echo"])

    def test_a_playlist_opens_from_the_collapsed_library(self):
        fake = FakeList("Meetha Paani", SONGS,
                        title="Meetha Paani - playlist by Kiran",
                        library_button="Meetha Paani Pinned Downloaded Playlist • Kiran")
        self.run_it(fake, "Meetha Paani", "Namastute")
        self.assertEqual(fake.lib_button.invoked, 1)
        self.assertEqual(fake.played, ["Namastute"])
        self.assertEqual(fake.box.value, "")
        self.started.assert_not_called()

    def test_it_knows_the_list_while_a_song_plays(self):
        # Live 2026-11-28 22:07: while a song plays, the page's name is the song, so
        # the Hindi page that had opened was reported as "Spotify didn't open your Hindi".
        song = "Echo • RSCL, Repiet, Julia Kleijn"
        fake = FakeList("Meetha Paani", SONGS, playing=song,
                        library_button="Meetha Paani Pinned Downloaded Playlist " + chr(8226) + " Kiran")
        self.run_it(fake, "meetha paani", "Namastute")
        self.assertEqual(fake.played, ["Namastute"])
        self.assertEqual(fake.lib_button.invoked, 1)
        showing = FakeList(LIKED, SONGS, playing=song)
        showing.show()
        self.run_it(showing, LIKED, "Timeless")
        self.assertEqual(showing.played, ["Timeless"])
        self.started.assert_not_called()

    def test_a_list_already_showing_is_not_opened_again(self):
        fake = FakeList("Hindi", SONGS, title="Hindi - playlist by Kiran")
        fake.show()
        self.run_it(fake, "Hindi", "Kesariya")
        self.assertEqual(fake.lib_button.invoked, 0)
        self.assertEqual(fake.played, ["Kesariya"])

    def test_a_misheard_name_is_corrected_from_his_names(self):
        fake = FakeList(LIKED, SONGS)
        got = self.run_it(fake, LIKED, "Kesaria", known=["Kesariya", "Timeless"])
        self.assertEqual(fake.played, ["Kesariya"])
        self.assertEqual(got["title"], "Kesariya")

    def test_claudes_spelling_is_tried(self):
        fake = FakeList(LIKED, SONGS)
        self.run_it(fake, LIKED, "Time Less", also="Timeless")
        self.assertEqual(fake.played, ["Timeless"])

    def test_one_right_word_is_enough_when_the_song_still_sounds_like_it(self):
        fake = FakeList(LIKED, SONGS)
        self.run_it(fake, LIKED, "Namastute song")
        self.assertEqual(fake.played, ["Namastute"])

    def test_a_song_that_is_not_there_plays_nothing(self):
        fake = FakeList(LIKED, SONGS)
        with self.assertRaises(LookupError) as got:
            self.run_it(fake, LIKED, "Echo Park Blues")
        self.assertIn("Liked Songs", str(got.exception))
        self.assertEqual(fake.played, [])
        self.assertEqual(fake.box.value, "", "the filter is cleared")

    def test_a_playlist_he_does_not_have(self):
        fake = FakeList("Hindi", SONGS)
        with self.assertRaises(LookupError) as got:
            self.run_it(fake, "gym", "Echo")
        self.assertIn("gym", str(got.exception))
        self.assertEqual(fake.played, [])

    def test_the_old_library_row_still_opens(self):
        name = "Liked Songs Pinned Playlist"
        row = Ctrl("DataItemControl", name, [Ctrl("ButtonControl", name)])
        self.assertIsNotNone(spotify._row_button(row))
        row = Ctrl("DataItemControl", "Hindi", [Ctrl("ButtonControl", "Play Hindi"),
                                                Ctrl("ButtonControl", "Hindi mix extra")])
        self.assertIsNone(spotify._row_button(row))


class ToolTest(unittest.TestCase):
    def run_plan(self, result, playing=True, **args):
        t = tools.Tools.__new__(tools.Tools)
        t.cancel = None
        sessions = SimpleNamespace(sessions=lambda: [SimpleNamespace(
            playing=playing, matches=lambda w: w == "spotify")])
        with mock.patch.object(spotify, "play_from_list", side_effect=result) as play, \
                mock.patch("jarvis.media.shared", return_value=sessions), \
                mock.patch.object(spotify, "resume") as resume, \
                mock.patch.object(spotify, "bind_stop"), \
                mock.patch.object(playlists, "known_names", return_value=[]), \
                mock.patch.object(tools.time, "sleep"), \
                mock.patch.object(tools.time, "monotonic",
                                  side_effect=iter(range(0, 1000)).__next__):
            plan = t._playlist_song(**args)
            out = plan.run()
        return plan, out, play, resume

    def test_it_plays_and_says_nothing_more(self):
        _, out, play, resume = self.run_plan(
            lambda *a, **k: {"title": "Echo", "artists": "RSCL"}, song="Echo", list=LIKED)
        self.assertIsNone(out)
        self.assertEqual(play.call_args.args, (LIKED, "Echo", ""))
        resume.assert_not_called()

    def test_another_title_is_named_in_the_box(self):
        _, out, _, _ = self.run_plan(
            lambda *a, **k: {"title": "Kesariya", "artists": "Pritam"}, song="Kesaria",
            list="Hindi")
        self.assertIn("Kesariya", out)

    def test_not_found_is_said_plainly(self):
        def missing(*a, **k):
            raise LookupError('I couldn\'t find "Zzz" in your Hindi playlist.')
        _, out, _, _ = self.run_plan(missing, song="Zzz", list="Hindi")
        self.assertEqual(out, 'I couldn\'t find "Zzz" in your Hindi playlist.')

    def test_the_label_spells_the_name_right(self):
        plan, _, _, _ = self.run_plan(lambda *a, **k: {"title": "11K", "artists": "x"},
                                      song="Sidhe Maut", list="Hindi")
        self.assertIn("Seedhe Maut", plan.label)

    def test_a_search_of_all_spotify_is_spelled_right_too(self):
        t = tools.Tools.__new__(tools.Tools)
        self.assertIn("Seedhe Maut", t._spotify_play("Sidhe Maut").label)

    def test_it_is_a_known_action(self):
        self.assertEqual(tools.validate("playlist_song", {"song": "Echo", "list": LIKED}),
                         {"song": "Echo", "list": LIKED})
        self.assertEqual(tools._move_target("playlist_song", {}), "Spotify")


if __name__ == "__main__":
    unittest.main()
