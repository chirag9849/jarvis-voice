"""Media faults hunted on 25 Dec 2026 with fakes only: names in Hindi or with accents, a live /
karaoke / sped up version on top, a tab that only shares a word with the video, Windows
refusing "play", two videos of one browser, two shows with close names. Never the real
Spotify, windows, keys, media or data/."""
import unittest
from types import SimpleNamespace
from unittest import mock

from jarvis import browser, media, netflix_flow, playlists, sites, spotify, streaming_flow
from jarvis.media import Session
from tests import test_pick_song as pick, test_playlist_song as lists
from tests.test_spotify_cold import Ctrl, World, play

HINDI = "\u0915\u0947\u0938\u0930\u093f\u092f\u093e"          # Kesariya
HINDI_2 = "\u0924\u0941\u092e \u0939\u0940 \u0939\u094b"      # Tum Hi Ho


def row(title, artist, played):
    return Ctrl("DataItemControl", f"{title} {artist}", [
        Ctrl("ButtonControl", f"Play {title} by {artist}",
             on_invoke=lambda: played.append(title)),
        Ctrl("TextControl", title), Ctrl("HyperlinkControl", artist)])


class NamesTest(unittest.TestCase):
    def test_accents_and_hindi_names_compare(self):
        self.assertEqual(sites.plain("Beyonc\u00e9"), "beyonce")
        self.assertEqual(sites.plain(HINDI), HINDI)
        self.assertEqual(playlists.score("Senorita", "Se\u00f1orita"), 100)
        self.assertEqual(playlists.score(HINDI, HINDI), 100)
        self.assertEqual(playlists.score(HINDI, HINDI_2), 0)
        self.assertEqual(spotify._alike("Beyonce", "Beyonc\u00e9"), 1.0)

    def test_an_added_version_he_did_not_ask_for(self):
        other = playlists.other_version
        self.assertTrue(other("Echo", "Echo - Live at Wembley"))
        self.assertTrue(other("Echo", "Echo (Sped Up)"))
        self.assertTrue(other("Echo", "Echo [Karaoke Version]"))
        self.assertFalse(other("Echo live", "Echo - Live"))
        self.assertFalse(other("Live Forever", "Live Forever"))
        self.assertFalse(other("Echo", "Echo (feat. Someone) - Remastered 2011"))


class SpotifySearchTest(unittest.TestCase):
    def setUp(self):
        spotify.bind_stop(None)
        import uiautomation as auto

        def walk(ctrl, maxDepth=40):             # over the fake controls, also where there is no UI Automation
            for kid in ctrl.GetChildren():
                yield kid, 1
                if maxDepth > 1:
                    yield from walk(kid, maxDepth - 1)
        walking = mock.patch.object(auto, "WalkControl", side_effect=walk)
        walking.start()
        self.addCleanup(walking.stop)

    def top(self, query, *songs):
        self.played = []
        grid = Ctrl("DataGridControl", "Search results",
                    [row(t, a, self.played) for t, a in songs])
        win = Ctrl("WindowControl", "Spotify Premium", [Ctrl("DocumentControl", "x", [grid])])
        button, desc = spotify._top_result(win, query)
        if button is not None:
            button.GetInvokePattern().Invoke()
        return self.played, desc

    def test_the_plain_song_under_a_karaoke_one(self):
        self.assertEqual(self.top("Echo", ("Echo (Karaoke Version)", "Singalong"),
                                  ("Echo", "RSCL"))[0], ["Echo"])

    def test_the_version_he_asks_for_or_the_only_one_stays(self):
        live = ("Echo - Live", "RSCL")
        self.assertEqual(self.top("Echo live", live, ("Echo", "RSCL"))[0], ["Echo - Live"])
        self.assertEqual(self.top("Echo", live, ("Other", "RSCL"))[0], ["Echo - Live"])
        # the plain one is by somebody else than he named
        self.assertEqual(self.top("Echo by RSCL", live, ("Echo", "Nobody"))[0],
                         ["Echo - Live"])

    def test_the_same_name_by_another_artist_is_another_song(self):
        remix = ("Roses - Imanbek Remix", "SAINt JHN")
        self.assertEqual(self.top("Roses", remix, ("Roses", "The Chainsmokers"))[0], [remix[0]])
        self.assertEqual(self.top("Roses", remix, ("Roses", "The Chainsmokers"),
                                  ("Roses", "SAINt JHN"))[1], "Roses SAINt JHN")

    def test_a_version_he_asked_for_in_other_words_stays(self):
        for asked, top, plain in (
                ("Kesariya lofi", ("Kesariya (Lo-Fi Mix)", "Pritam"), ("Kesariya", "Pritam")),
                ("Echo karaoke", ("Echo (Instrumental Version)", "RSCL"), ("Echo", "RSCL"))):
            self.assertEqual(self.top(asked, top, plain)[0], [top[0]])

    def test_an_accent_he_did_not_say(self):
        self.assertEqual(self.top("Beyonce", ("Halo", "Beyonc\u00e9"))[0], ["Halo"])

    def test_a_hindi_name_never_plays_the_search_before_it(self):
        w = World(running=True, results_after=1.5, page_after=1.0)
        w.search = ("Sexy Magic", -100.0)            # an old search still on the page
        real = w._title

        def title():
            # the old page stands until the new one is there
            if w.search[0] != "Sexy Magic" and w.t < w.search[1] + w.page_after:
                return "Search for Sexy Magic | Spotify"
            return real()
        build = w._build

        def built():
            if w.search[0] != "Sexy Magic" and w.t < w.search[1] + w.page_after:
                now, w.search = w.search, ("Sexy Magic", -100.0)
                try:
                    return build()
                finally:
                    w.search = now
            return build()
        w._title, w._build = title, built
        w._window_kids = built
        self.assertEqual(play(w, HINDI), HINDI)
        self.assertEqual(w.playing, HINDI)


class LikedVersionTest(unittest.TestCase):
    """The list's own search with another version first."""
    run_it = lists.PlayFromListTest.run_it

    def test_the_plain_song_before_its_other_version(self):
        for asked in ("Kesariya", "Kesariya by Pritam"):
            fake = lists.FakeList(lists.LIKED, [("Kesariya - Lofi", "Pritam"),
                                    ('Kesariya (From "Brahmastra")', "Pritam")])
            self.run_it(fake, lists.LIKED, asked)
            self.assertEqual(fake.played, ['Kesariya (From "Brahmastra")'], asked)


class LongListTest(unittest.TestCase):
    def test_a_song_far_down_a_list_of_2500(self):
        view = pick.ScrollView([(i, f"Song {i}") for i in range(1, 2501)])
        row, _ = spotify._find_row(view.grid, 2400, lambda s: None, None)
        self.assertIsNotNone(row)
        self.assertEqual(spotify._row_pos(row), 2400)


class TabsTest(unittest.TestCase):
    def tabs(self, *names):
        self.win = SimpleNamespace(Name="", NativeWindowHandle=7)
        made = [SimpleNamespace(Name=n, GetSelectionItemPattern=lambda: SimpleNamespace(
            IsSelected=False, Select=lambda: None), GetRuntimeId=lambda n=n: (len(n),))
            for n in names]
        for p in (mock.patch.object(browser, "app_windows", return_value=[self.win]),
                  mock.patch.object(browser, "_tab_items", return_value=made)):
            p.start()
            self.addCleanup(p.stop)
        return made

    def test_the_tab_with_that_very_title_wins(self):
        made = self.tabs("Stay safe online - Google Docs", "Stay - YouTube")
        self.assertIs(browser.find_tab("Stay")[1], made[1])

    def test_a_video_never_switches_to_a_tab_that_shares_a_word(self):
        same = browser._same_video
        self.assertFalse(same("Stay", "Stay safe online - Google Docs"))
        self.assertFalse(same("Stay", "Stay With Me - YouTube"))
        self.assertTrue(same("Stay", "(2) Stay - YouTube - Audio playing"))
        self.tabs("Stay safe online - Google Docs")
        with mock.patch.object(browser, "_play_if_paused") as play_it, \
                mock.patch.object(browser, "_bring_up"), \
                mock.patch.object(browser, "_into_empty", return_value=False), \
                mock.patch.object(browser, "front_brave"), \
                mock.patch.object(browser.os, "startfile") as start:
            how = browser.open_page("", "https://www.youtube.com/watch?v=a", "Stay")
        self.assertEqual(how, "opened")
        start.assert_called_once()
        play_it.assert_not_called()

    def test_a_hindi_name_is_not_every_video(self):
        self.tabs("Sidemen - YouTube", f"{HINDI} - YouTube")
        self.assertEqual([h["title"] for h in browser.video_tabs(HINDI)], [HINDI])


class PausedVideoTest(unittest.TestCase):
    def test_windows_refusing_play_leaves_youtubes_own_key(self):
        import ctypes

        from jarvis import control
        u = ctypes.windll.user32
        win, tab = SimpleNamespace(NativeWindowHandle=42), SimpleNamespace(Name="A song - YouTube")
        ms = SimpleNamespace(act=lambda c, s: False)
        with mock.patch.object(browser, "_brave_sound", return_value=0.0), \
                mock.patch.object(browser, "_youtube_session",
                                  return_value=Session("Brave", "Paused", "A song")), \
                mock.patch.object(media, "shared", return_value=ms), \
                mock.patch.object(control, "_focus_page"), \
                mock.patch.object(u, "GetForegroundWindow", return_value=42), \
                mock.patch.object(u, "keybd_event") as key:
            browser._play_if_paused(win, tab)
        self.assertEqual(key.call_count, 2)

    def test_resume_never_starts_another_video_of_the_browser(self):
        ms = media.MediaSessions()
        gone = Session("Brave", "Playing", "Closed video")
        one, two = Session("Brave", "Paused", "One"), Session("Brave", "Paused", "Two")
        with mock.patch.object(ms, "act", return_value=True) as act:
            with mock.patch.object(ms, "sessions", return_value=[one, two]):
                self.assertEqual(ms.resume([gone]), 0)
            act.assert_not_called()
            with mock.patch.object(ms, "sessions", return_value=[one]):
                self.assertEqual(ms.resume([gone]), 1)      # its title changed


class CloseShowsTest(unittest.TestCase):
    def test_another_show_with_a_close_name(self):
        memory = SimpleNamespace(data={"shows": {
            "Money Heist": "https://www.netflix.com/watch/1",
            "Extraction": "https://www.netflix.com/watch/2",
            "The Office": "https://www.netflix.com/watch/3"}})
        find = netflix_flow.saved_id
        self.assertEqual(find(memory, "money heist"), "1")
        self.assertIsNone(find(memory, "Money Heist Korea"))
        self.assertIsNone(find(memory, "Extraction 2"))
        self.assertEqual(find(memory, "Office"), "3")

    def test_the_same_on_prime_video(self):
        links = streaming_flow.Links()
        url = "https://www.primevideo.com/detail/0ABCDEFGH"
        links.data = {"prime": {"Citadel": url}}
        self.assertEqual(links.get("prime", "citadel"), url)
        self.assertIsNone(links.get("prime", "Citadel 2"))


if __name__ == "__main__":
    unittest.main()
