"""Commands from his real log that did the wrong thing, with the tool Claude chose then.
Pure words: no windows, no Claude, no browser."""
import unittest
from unittest import mock

from jarvis import brain, commands, config, fastlane, pccontrol, tools


def check(text, tool, args, second=None, **kw):
    return brain.sanity_check(text, tool, args, alt=second, second=second, **kw)


class PrimaryMonitor(unittest.TestCase):
    def test_his_ways_of_asking(self):
        for said, n in {"Make screen to the primary monitor.": "2",
                        "Make screen second the primary monitor.": "2",
                        "Set screen to as my primary monitor.": "2",
                        "Shift third monitor to my primary monitor.": "3",
                        "It's make third monitor my primary monitor.": "3"}.items():
            with self.subTest(said):
                self.assertEqual(pccontrol.asks(said), ("primary_monitor", {"screen": n}))

    def test_moving_a_window_there_stays_a_move(self):
        for said in ("move this to my main monitor", "shift this to the primary monitor",
                     "move Brave to my primary monitor", "put this on the main screen"):
            with self.subTest(said):
                self.assertIsNone(pccontrol.asks(said))


class Episodes(unittest.TestCase):
    def test_season_and_episode_the_way_he_said_them(self):
        for tool, key in (("open_place", "query"), ("netflix_open", "title")):
            got = brain.unswap_episode("Play Hannibal Episode 1 Season 3 from my files.", None,
                                       tool, {key: "Hannibal Season 1 Episode 3"})
            self.assertEqual(got[key], "Hannibal season 3 episode 1")

    def test_only_an_exact_swap_is_changed(self):
        said = "Play Hannibal Episode 1 Season 3"
        for args, second in (({"title": "Hannibal Season 3 Episode 1"}, None),
                             ({"title": "Hannibal Season 1 Episode 4"}, None),
                             ({"title": "Hannibal"}, None),
                             ({"title": "Hannibal S1E3"}, "Play Hannibal Episode 3 Season 1")):
            with self.subTest(args=args):
                self.assertEqual(brain.unswap_episode(said, second, "netflix_open", args), args)

    def test_the_title_is_not_lost(self):
        said, play = "Play Hannibal season 1 episode 3.", {"action": "play", "app": "netflix"}
        with mock.patch.object(brain, "_on_drives", lambda t: False):
            self.assertEqual(check(said, "media", play),
                             ("netflix_open", {"title": "Hannibal season 1 episode 3"}))
        with mock.patch.object(brain, "_on_drives", lambda t: True):
            self.assertEqual(check(said, "media", play),
                             ("open_place", {"query": "Hannibal season 1 episode 3",
                                             "kind": "file"}))
        self.assertIsNone(brain.episode_title_in("play the next episode"))
        self.assertIsNone(brain.episode_title_in("play season 2 episode 3"))


class WrongTool(unittest.TestCase):
    def test_switch_alone_is_not_the_theme(self):
        for sure in (True, None):
            self.assertEqual(check("Switch hearing tool.", "theme", {"name": "glass"},
                                   "Switch hearing tool", sure=sure)[0], "ignore")
        for said in ("Switch the theme", "change the look", "switch to glass"):
            with self.subTest(said):
                self.assertEqual(check(said, "theme", {"name": "glass"}, sure=True)[0], "theme")

    def test_second_brain_from_the_second_hearing(self):
        self.assertEqual(check("Stop secondary.", "ignore", {}, "Stop Second Brain"),
                         ("stop_second_brain", {}))
        self.assertEqual(check("What a day we had there.", "ignore", {}, "Stop Second Brain"),
                         ("ignore", {}))


class Unmute(unittest.TestCase):
    """"Unmute" pressed the mute key, which flips it: with the sound on it went silent."""

    def test_every_way_in_says_unmute(self):
        self.assertEqual(commands.match("unmute"), ("media", {"action": "unmute"}))
        self.assertEqual(commands.match("mute"), ("media", {"action": "mute"}))
        self.assertEqual(fastlane.parse("unmute").direction, "off")
        self.assertEqual(fastlane.parse("mute").direction, None)
        self.assertEqual(check("unmute the PC", "media", {"action": "mute"}),
                         ("media", {"action": "unmute"}))

    def test_it_only_ever_turns_the_sound_on(self):
        t = tools.Tools(config.DEFAULTS, mock.MagicMock())
        with mock.patch.object(tools, "_tap") as key, \
                mock.patch.object(tools, "system_unmute", return_value=False) as on:
            self.assertEqual(t.plan("media", {"action": "unmute"}).run(),
                             "The sound was already on.")
            on.return_value = True
            self.assertIsNone(t.plan("media", {"action": "unmute"}).run())
            key.assert_not_called()


class WebAddress(unittest.TestCase):
    def test_a_site_opens_and_a_file_name_does_not(self):
        self.assertEqual(tools.web_address("Somesite.io"), "somesite.io")
        self.assertEqual(tools.web_address("https://a.co.in/"), "a.co.in")
        for name in ("setup.exe", "notes.txt", "VLC", "node.js", "a b.com", ".com"):
            self.assertIsNone(tools.web_address(name), name)

    def test_open_goes_to_the_browser(self):
        t = tools.Tools(config.DEFAULTS, mock.MagicMock())
        with mock.patch.object(t, "find_app", lambda n: None), \
                mock.patch.object(t, "_browse_how") as go:
            plan = t._open_app("Somesite.io")
            self.assertEqual(plan.label, "Opening somesite.io")
            plan.run()
            go.assert_called_once_with("https://somesite.io")
            with self.assertRaises(tools.ToolError):
                t._open_app("Nosuchthing")


if __name__ == "__main__":
    unittest.main()
