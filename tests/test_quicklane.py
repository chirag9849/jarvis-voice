"""The quick lane (design note: "make it even faster again ... without losing any
quality"): common shapes Claude used to decide, from his real command log. Pure words:
no windows, no Claude."""
import unittest

from jarvis import pace, quicklane as q


class ShapesTest(unittest.TestCase):
    def test_his_real_commands(self):
        cases = [
            ("Full screen my Brave browser.", "Fullscreen my brave browser.",
             ("app_control", {"app": "brave", "action": "full_screen"})),
            ("Exit full screen Brave.", "Exit Fullscreen Brave",
             ("app_control", {"app": "brave", "action": "exit_full_screen"})),
            ("Shift Spotify to third monitor.", "Shift Spotify to the third monitor",
             ("window", {"action": "move", "app": "Spotify", "monitor": 3})),
            ("Bring signal RGB to third monitor.", "Bring signal RGB to third monitor.",
             ("window", {"action": "move", "app": "SignalRGB", "monitor": 3})),
            ("Move this to the second monitor", None,
             ("window", {"action": "move", "monitor": 2})),
            ("Open Prime Video.", "Open prime video.", ("open_app", {"name": "Prime Video"})),
            ("Open settings.", "Open Settings", ("open_app", {"name": "Settings"})),
            ("Open WhatsApp.", "Open WhatsApp.", ("whatsapp_open", {})),
            ("Open Netflix on third monitor.", None,
             ("open_app", {"name": "Netflix", "monitor": 3})),
            ("Search Hunger Games franchise list.", "Search Hunger Games franchise list.",
             ("web_search", {"query": "Hunger Games franchise list"})),
            ("Search for Dragon Ball Z.", "search for Dragon Ball Z.",
             ("web_search", {"query": "Dragon Ball Z"})),
            ("Search Robert Pattinson James Bond Reddit.", None,
             ("web_search", {"query": "Robert Pattinson James Bond", "site": "reddit.com"})),
            ("Search Hunger Games 1 and 2 recap on YouTube.",
             "Search Hunger Games One and Two Recap on YouTube.",
             ("youtube_search", {"query": "Hunger Games 1 and 2 recap"})),
            ("Play songs from my liked songs.", "Play songs from my liked songs.",
             ("spotify_play", {"query": "liked songs", "kind": "playlist"})),
        ]
        for text, alt, want in cases:
            with self.subTest(text=text):
                self.assertEqual(q.decide(text, alt), want)

    def test_folders_and_windows(self):
        """Design note: "open the downloads folder" took 2.4 s of Claude."""
        front = {"action": "front"}
        cases = {
            "Open the downloads folder.": ("open_place", {"query": "Downloads",
                                                          "kind": "folder"}),
            "open downloads": ("open_place", {"query": "Downloads", "kind": "folder"}),
            "show me my pictures folder": ("open_place", {"query": "Pictures",
                                                          "kind": "folder"}),
            "open notepad": ("open_app", {"name": "Notepad"}),
            "open chrome": ("open_app", {"name": "Google Chrome"}),
            "open VLC": ("open_app", {"name": "VLC media player"}),
            "open file explorer": ("open_app", {"name": "File Explorer"}),
            "switch to Spotify": ("open_app", {"name": "Spotify"}),
            "switch to notepad": ("window", dict(front, app="Notepad")),
            "switch to Brave": ("window", dict(front, app="Brave")),
            "switch to VLC": ("window", dict(front, app="VLC")),
            "go to the downloads folder": ("open_place", {"query": "Downloads",
                                                          "kind": "folder"}),
            "switch to the downloads folder": ("window", dict(front,
                                                              app="Downloads folder")),
            "minimise Spotify": ("window", {"action": "minimize", "app": "Spotify"}),
            "minimise the downloads folder": ("window", {"action": "minimize",
                                                         "app": "Downloads folder"}),
            "minimize it": ("window", {"action": "minimize"}),
            "maximise this window": ("window", {"action": "maximize"}),
            "maximise notepad": ("window", {"action": "maximize", "app": "Notepad"}),
            "restore Brave": ("window", {"action": "restore", "app": "Brave"}),
        }
        names = ["Notepad", "Google Chrome", "VLC media player", "File Explorer",
                 "Wispr Flow", "Terminal", "Task Manager", "Uninstall Steam", "Music"]
        q.enable(True, names=lambda: names)
        self.addCleanup(q.enable, False)
        for text, want in cases.items():
            with self.subTest(text=text):
                self.assertEqual(q.decide(text, text), want)
        for text in ("open music", "open Wispr Flow", "open terminal", "open task manager",
                     "open pictures", "minimise the volume", "open notes",
                     "open the downloads folder on the second screen", "switch to dark mode",
                     "restore my session", "uninstall steam", "open uninstall steam"):
            with self.subTest(text=text):
                self.assertIsNone(q.decide(text, text))
        self.assertIsNone(q.decide("open notepad", "open one pad"))

    def test_claude_still_decides_the_rest(self):
        for text, alt in [
                ("Bring Brave browser to screen three.", "Bring brave brothers, bring faith."),
                ("Search why the stock ASDS is falling down.",       # Claude knew ASTS
                 "Search why the stock ASTS is falling down."),
                ("Search do I need what do I", "Search do I need what do I"),   # cut off
                ("Open the Jarvis chat on Claude.", None),
                ("Open spotify and play Kesariya", None),
                ("search cats on spotify", None),
                ("search my second brain for habits", None),
                ("search it up", None),
                ("Open my files", None),
                ("Open the projector", None),
                ("Turn my third monitor to the main monitor.", None),
                ("full screen", None),                                # the fast lane's
                ("move Brave", None),                                 # no screen
                ("Shift the VLC media player to my second monitor.",
                 "Shif the VLC media player to my second monitor.")]:
            with self.subTest(text=text):
                self.assertIsNone(q.decide(text, alt))

    def test_after_checks_can_say_no(self):
        from unittest import mock
        with mock.patch("jarvis.brain.sanity_check", return_value=("ask", {"question": "?"})):
            self.assertIsNone(q.decide("Open settings.", None))
            self.assertIn("after-checks", q.LAST["why"])


class AppWiringTest(unittest.TestCase):
    def test_the_lane_decides_before_claude_and_is_logged(self):
        import sys
        from unittest import mock
        sys.path.insert(0, __file__.rsplit("\\", 1)[0].rsplit("/", 1)[0])
        from test_extras_wiring import app_with_extras, decide
        a, mod = app_with_extras(("open_app", {"name": "Settings"}))
        with mock.patch.object(q, "_ON", True), \
                mock.patch("jarvis.habits.enabled", return_value=False), \
                mock.patch("jarvis.split.voice", return_value=None):
            entry = decide(a, mod, "Open settings.", {"alt": "Open Settings"})
        a.brain.decide.assert_not_called()
        self.assertEqual((entry["tool"], entry["source"]), ("open_app", "quick"))
        self.assertEqual(entry["quick"]["hit"][0], "open_app")

    def test_off_means_claude(self):
        import sys
        from unittest import mock
        sys.path.insert(0, __file__.rsplit("\\", 1)[0].rsplit("/", 1)[0])
        from test_extras_wiring import app_with_extras, decide
        a, mod = app_with_extras(("open_app", {"name": "Settings"}))
        with mock.patch.object(q, "_ON", False), \
                mock.patch("jarvis.habits.enabled", return_value=False), \
                mock.patch("jarvis.split.voice", return_value=None):
            decide(a, mod, "Open settings.", {"alt": "Open Settings"})
        a.brain.decide.assert_called_once()


class LikedSongsTest(unittest.TestCase):
    """His mic gives "liked songs" as light / live / line / life songs (18, 21, 24 Nov);
    Claude twice searched a playlist "light songs"."""

    def test_quick_lane(self):
        for t in ("Play songs from my light songs.", "play my life songs", "play my live songs",
                  "play my line songs on spotify", "Play my liked songs"):
            self.assertEqual(q.decide(t, t), ("spotify_play", {"query": "liked songs",
                                                               "kind": "playlist"}), t)

    def test_claude_choice_is_corrected(self):
        from jarvis import brain
        for a in ({"query": "light songs", "kind": "playlist"}, {"query": "Life Songs"},
                  {"query": "my live songs"}):
            self.assertEqual(brain.liked_songs(a), {"query": "liked songs", "kind": "playlist"})
        for a in ({"query": "Lights"}, {"query": "live songs of arijit"},
                  {"query": "Life Goes On"}):
            self.assertEqual(brain.liked_songs(a), a)


class PaceTest(unittest.TestCase):
    def test_text_only_is_instant_and_the_phone_scene_short(self):
        self.assertEqual(pace.timing("answer", {"text": "x"})[0], 0.0)
        self.assertEqual(pace.timing("ask", {"question": "x"})[0], 0.0)
        self.assertEqual(pace.timing("phone_scene", {"scene": "projector"})[0], pace.START_S)
        self.assertEqual(pace.timing("type_text", {"text": "hi"})[0], pace.START_S)
        self.assertEqual(pace.timing("dictate", {})[0], 0.9)          # the mic: full wait
        self.assertEqual(pace.timing("answer", {"text": "x"}, {"unsure": True})[0], 0.9)


class YouTubeAndGoogleTest(unittest.TestCase):
    def test_the_search_is_his_words_only(self):
        for said, want in {
                "Search for lofi beats on YouTube.": ("youtube_search", "lofi beats"),
                "find me a video on tyres on YouTube": ("youtube_search", "a video on tyres"),
                "Search the web for cats": ("web_search", "cats"),
                "Search Google for best laptops": ("web_search", "best laptops"),
                "Search on Google for cats": ("web_search", "cats"),
                "YouTube Sidemen among us": ("youtube_search", "Sidemen among us")}.items():
            with self.subTest(said):
                self.assertEqual(q.decide(said), (want[0], {"query": want[1]}))

    def test_a_control_or_an_app_name_is_not_a_search(self):
        for said in ("YouTube pause", "YouTube next video", "YouTube full screen",
                     "YouTube on the second screen", "YouTube pe gaana lagao",
                     "YouTube band karo", "YouTube mute", "Google Chrome", "Google Maps",
                     "Google is down"):
            with self.subTest(said):
                self.assertIsNone(q.decide(said))


if __name__ == "__main__":
    unittest.main()
