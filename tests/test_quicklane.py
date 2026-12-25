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
        for text in ("open music", "open terminal", "open task manager",
                     "open pictures", "minimise the volume", "open notes",
                     "open the downloads folder on the second screen", "switch to dark mode",
                     "restore my session", "uninstall steam", "open uninstall steam"):
            with self.subTest(text=text):
                self.assertIsNone(q.decide(text, text))
        # One garbled hearing stands in no clear one's way (2026-12-25).
        self.assertEqual(q.decide("open notepad", "open one pad"),
                         ("open_app", {"name": "Notepad"}))

    def test_claude_still_decides_the_rest(self):
        for text, alt in [
                ("Search why the stock ASDS is falling down.",       # Claude knew ASTS
                 "Search why the stock ASTS is falling down."),
                ("Search do I need what do I", "Search do I need what do I"),   # cut off
                ("Open the Jarvis chat on Claude.", None),
                ("Open spotify and play Kesariya", None),
                ("search cats on spotify", None),
                ("search it up", None),
                ("Open my files", None),
                ("Open the projector", None),
                ("Turn my third monitor to the main monitor.", None),
                ("full screen", None),                                # the fast lane's
                ("move Brave", None)]:                                # no screen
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


APPS = ["Settings", "Audacity 4.0", "Prism", "rekordbox 7", "rekordbox.com", "Google Chrome",
        "Cloudflare One Client", "Wispr Flow", "Windows PowerShell", "Task Manager",
        "Everything", "Remote Desktop Connection", "Windows Security", "Windows Backup"]
OUTPUTS = ["Voicemeeter Input (VB-Audio Voicemeeter VAIO)", "Headphones (Sound Slick IV)",
           "Speakers (iFi (by AMR) HD+ USB Audio)", "XB253Q (NVIDIA High Definition Audio)",
           "Line (2- DDJ-FLX4)"]


class CommonCommandsTest(unittest.TestCase):
    """2026-12-25: shapes Claude decided again and again (4-25 Dec)."""

    def setUp(self):
        q.enable(True, names=lambda: APPS, outputs=lambda: OUTPUTS)
        self.addCleanup(q.enable, False)

    def move(self, app=None, monitor=3):
        args = {"action": "move", "monitor": monitor}
        if app:
            args["app"] = app
        return "window", args

    def test_moves(self):
        for text, alt, want in [
                ("Shift to third monitor.", None, self.move()),
                ("Move over to the second screen", None, self.move(monitor=2)),
                ("Shift it to third monitor.", "shifted to third monitor.", self.move()),
                ("Shift the settings tab to third monitor.",
                 "Shift the Settings tab to 3rd monitor.", self.move("Settings")),
                ("Shift the open settings to third monitor.", None, self.move("Settings")),
                ("Shift Audacity to third monitor.", "Shift Audacity to 3rd Monitor",
                 self.move("Audacity")),
                ("Shift Prism into third monitor.", None, self.move("Prism")),
                ("Transfer chrome to monitor two", None, self.move("Google Chrome", 2)),
                ("Shift Cloudflare app to third monitor.",
                 "Shift Cloud Flare app to third monitor.",
                 self.move("Cloudflare One Client")),
                ("move the downloads folder to the first monitor", None,
                 self.move("Downloads folder", 1))]:
            with self.subTest(text):
                self.assertEqual(q.decide(text, alt), want)

    def test_moves_that_stay_with_claude(self):
        for text, alt in [
                ("Shift everything to third monitor.", None),       # every window: not here
                ("Shift all windows to third monitor.", None),
                ("Shift the everything app to third monitor.", None),
                ("Shift Everyday into third monitor.", None),        # no such app
                ("Shift Cloudflare to third monitor.", None),        # part of a name
                ("Move the windows app to third monitor", None),     # several start so
                ("Shift to primary monitor", None),
                ("I shifted to third monitor", None),
                ("Shifted to third monitor.", None),                 # only a second hearing
                ("Third monitor.", None),
                ("move on to the second screen", None)]:
            with self.subTest(text=text):
                self.assertIsNone(q.decide(text, alt))

    def test_apps_by_their_whole_name_heard_otherwise(self):
        want = ("open_app", {"name": "rekordbox 7"})
        for text, alt in [("Open Rekordbox.", "Open record box."),
                          ("Open record box.", "Open record box")]:
            with self.subTest(text):
                self.assertEqual(q.decide(text, alt), want)
        # Never a terminal or a tool by a near name, nor part of a name.
        for text in ("open power shell", "open task manager",
                     "open record", "open brief", "open remote desktop now then"):
            with self.subTest(text):
                self.assertIsNone(q.decide(text, text))

    def test_speaker(self):
        want = ("audio_output", {"device": "Sound Slick IV headphones"})
        for text, alt in [
                ("Change my speaker to sound slick four.",
                 "Change my speaker to Sound Slick 4"),
                ("Change my speaker to SoundClick 4.", "Change my speaker to Soundtrick 4."),
                ("Switch the speaker to Soundslick.", "Switch the speaker to sound slick.")]:
            with self.subTest(text):
                self.assertEqual(q.decide(text, alt), want)
        self.assertEqual(q.decide("set the audio output to iFi speakers"),
                         ("audio_output", {"device": "iFi HD+ speakers"}))
        for text, alt in [("Change the speaker.", None), ("change speaker to", None),
                          ("change speaker to sound sleep", None),
                          ("change my speaker to Bluetooth", None),
                          ("change my speaker to headphones which are WXM4", None),
                          ("change my speaker to sound slick", "change my speaker to iFi"),
                          ("set Spotify audio to sound slick", None)]:
            with self.subTest(text=text):
                self.assertIsNone(q.decide(text, alt))

    def test_reload_only_with_brave_in_front(self):
        from unittest import mock
        with mock.patch.object(q, "_brave_in_front", return_value=True):
            self.assertEqual(q.decide("Press reload.", "Press Reload."),
                             ("app_control", {"app": "brave", "action": "reload"}))
        with mock.patch.object(q, "_brave_in_front", return_value=False):
            self.assertIsNone(q.decide("Press reload.", "Press Reload."))


class SpeakerSoundTest(unittest.TestCase):
    def test_speaker_sound_is_the_pcs_volume(self):
        from jarvis import fastlane
        got = fastlane.parse("Put speaker sound to 60.")
        self.assertEqual((got.lane, got.app, got.value), ("volume", None, 60))
        self.assertIsNone(fastlane.parse("put the sound to 60"))


class SpeakerToolTest(unittest.TestCase):
    """The device Claude or the lane names, as the tool finds it (nothing is switched)."""

    def plan(self, device):
        from unittest import mock
        from jarvis import tools
        t = tools.Tools.__new__(tools.Tools)
        t.memory = mock.Mock(data={})
        t.output_devices = lambda: [(n, f"id{i}") for i, n in enumerate(OUTPUTS)]
        t.sleeping_outputs = lambda: []
        return t._audio_output(device)

    def test_a_number_as_said(self):
        for device in ("SoundClick 4", "Sound click four", "Sounds like four",
                       "Sound Slick 4", "Sound Slick IV headphones"):
            with self.subTest(device):
                plan = self.plan(device)
                self.assertIsNone(plan.ask)
                self.assertIn("Sound Slick IV", plan.label)

    def test_still_asks_when_nothing_fits(self):
        for device in ("Bluetooth", "my TV", "Sounds like one", "WXM4"):
            with self.subTest(device):
                self.assertTrue(self.plan(device).ask.startswith("Which speaker:"))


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


class MoreShapesTest(unittest.TestCase):
    """25 Dec 2026: plain requests that still waited 3-4 s for Claude. Each shape with
    made-up names it never saw, and near-misses that ask for something else."""

    def setUp(self):
        q.enable(True, names=lambda: ["Notepad", "Discord", "Audacity 4.0"])
        self.addCleanup(q.enable, False)

    def check(self, cases):
        for said, want in cases.items():
            text, alt = said if isinstance(said, tuple) else (said, None)
            with self.subTest(text=text, alt=alt):
                self.assertEqual(q.decide(text, alt), want)

    def test_a_named_song_on_spotify(self):
        self.check({
            "Play Blue Harbour on Spotify.": ("spotify_play", {"query": "Blue Harbour",
                                                               "kind": "track"}),
            "Play songs by Paper Lanterns on Spotify.": (
                "spotify_play", {"query": "Paper Lanterns", "kind": "artist"}),
            "Play Stay With Me on Spotify": ("spotify_play", {"query": "Stay With Me",
                                                              "kind": "track"}),
            "Play Blue Harbour at 5 pm on Spotify": None,
            "Play Blue Harbour later on Spotify": None,
            "Play Blue Harbour after this on Spotify": None,
            "Play my workout playlist on Spotify": None, "Play sad songs on Spotify": None,
            "Play something on Spotify": None, "Play it on Spotify": None,
            "Play the next song on Spotify": None, "Play the new album on Spotify": None,
            "Play Blue Harbour on Spotify and open Brave": None,
            ("Play Blue Harbour on Spotify.", "Play Glue Barber on Spotify."): None})

    def test_a_named_title_on_netflix(self):
        got = ("netflix_open", {"title": "Harbour Lights"})
        self.check({
            "Watch Harbour Lights on Netflix": got, "Play Netflix, Harbour Lights": got,
            "Open Netflix and begin Harbour Lights": got,
            "Play Netflix, uh, Harbour Lights": got,
            "Play Netflix, wait": None, "Play Netflix, no": None, "Open Netflix, log out": None,
            "Watch Harbour Lights tomorrow on Netflix": None,
            "Watch Harbour Lights in 10 minutes on Netflix": None,
            "Play Netflix, please": None, "Play Netflix, and mute it": None,
            "Play Netflix, full screen": None, "Play a movie on Netflix": None,
            "Open Netflix and play the next episode": None,
            "I was watching Harbour Lights on Netflix": None})

    def test_an_episode_from_his_files_in_either_order(self):
        got = ("open_place", {"query": "Harbour Lights season 4 episode 2", "kind": "file"})
        self.check({
            "Play Harbour Lights Episode 2 Season 4 from my files.": got,
            "Watch Harbour Lights season 4 episode 2 on my PC": got,
            "Play Harbour Lights from my files": None,
            "Delete Harbour Lights season 4 episode 2 from my files": None})

    def test_the_nth_song_and_video(self):
        self.check({
            "Play the second song from my Gym playlist": ("pick_song", {"n": 2, "list": "gym"}),
            "Open the fourth video on this page": ("pick_video", {"n": 4, "screen": True}),
            "Play the second song": None, "Delete the second song from my gym playlist": None,
            "Like the fourth video on this page": None,
            "Play the fourth video on this page and mute it": None})

    def test_dictation_by_its_apps_name(self):
        self.check({
            "Open, Whisper Flow.": ("dictate", {}),
            ("Start Wispr Flow", "Start whisper slow."): ("dictate", {}),
            ("Open Whisper Flow", "It's raining outside"): None,
            ("Open Whisper Flow", "Open the window slowly"): None,
            ("Open Wispr Flow.", "Close Wispr Flow."): None,
            "Open Whisper Flow settings": None, "Close Wispr Flow": None})

    def test_wifi_by_name(self):
        self.check({
            "Change my Wi-Fi to Lake House 5G": ("wifi_connect", {"network": "Lake House 5G"}),
            "Switch the Wi-Fi to off": None, "Switch the internet off": None,
            "Change the Wi-Fi password to kettle": None})

    def test_what_the_api_cost(self):
        self.check({"How much did the APIs cost today?": ("spend", {"period": "today"}),
                    "How much does Netflix cost?": None})

    def test_liked_songs_said_other_ways(self):
        got = ("spotify_play", {"query": "liked songs", "kind": "playlist"})
        self.check({
            "Go to my liked songs": got, "Play my liked songs on shuffle": got,
            "Play Spotify, liked songs": got, "Open Spotify and play my liked songs": got,
            "Play live songs by Paper Lanterns": None, "Delete my liked songs": None})

    def test_one_garbled_hearing_does_not_stop_a_clear_one(self):
        third = ("window", {"action": "move", "app": "Brave", "monitor": 3})
        self.check({
            ("Open Brave.", "Open braces."): ("open_app", {"name": "Brave"}),
            ("Shift Brave to third monitor", "Shift rave the third mountain"): third,
            ("Who took it? Shift Brave to third monitor.", "Shift Brave to third monitor."): third,
            ("Bring Brave browser to screen three.", "Bring brave brothers, bring faith."): third,
            # A review, 25 Dec 2026: the other hearing turns it round or names another thing.
            ("Shift to third monitor", "Shift to main monitor"): None,
            ("Shift Brave to third monitor", "I moved Brave to the third monitor"): None,
            ("Switch to Spotify", "Switch off Spotify"): None,
            ("Switch to Spotify", "Switch from Spotify"): None,
            ("Open Settings", "Open sound settings"): None,
            ("Open Discord", "Open the door"): None,
            ("Open Netflix", "I love Netflix"): None,
            ("Play my liked songs", "Play my Hindi songs"): None,
            ("Play my liked songs", "Delete my liked songs"): None,
            ("Open Notepad. She said that already.", "Open Notepad. She said that already."): None,
            # The other hearing asks for something itself: Claude picks.
            ("Open Notepad", "Open Notepad settings"): None,
            ("Open Spotify", "Don't open Spotify"): None,
            ("Open Spotify", "Open Discord please"): None,
            ("Open Spotify.", "Close it."): None,
            ("Shift Brave to third monitor", "Shift Brave to second mountain"): None,
            ("Shift Brave to third monitor", "Shift Discord to third mountain"): None,
            # Free words are never taken from one hearing.
            ("Search for red kettles", "Church bread kettles"): None,
            ("Call them. Shift Brave to third monitor.", "Shift Brave to third monitor."): None})

    def test_an_app_name_with_the_same_sound_is_still_found(self):
        """The slow score is skipped only where it could not have reached SOUND_APP."""
        q.enable(True, names=lambda: ["rekordbox 7", "Extraordinary Gentlemen Manager"])
        self.check({
            "Open record box": ("open_app", {"name": "rekordbox 7"}),
            "Open extra ordinary gentlemen manager": (
                "open_app", {"name": "Extraordinary Gentlemen Manager"}),
            "Open recorder": None})


if __name__ == "__main__":
    unittest.main()
