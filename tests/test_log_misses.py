"""Commands from his real log that did the wrong thing, with the tool Claude chose then.
Pure words: no windows, no Claude, no browser."""
import unittest
from unittest import mock

from jarvis import config, pccontrol, tools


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


class Unmute(unittest.TestCase):
    """"Unmute" pressed the mute key, which flips it: with the sound on it went silent."""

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
