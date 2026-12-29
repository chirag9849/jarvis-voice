"""An amount he said is never dropped in silence between his words and the action
(2026-12-25: "volume down by 20" came back from Claude as "down" and moved 10).
Fakes only: no real volume, keys, windows or screens."""
import unittest
from unittest import mock

from jarvis import tools
from tests.test_volume_and_rules import make_tools


def volume_after(args, before=0.5):
    """The PC's level after this volume action, and what the box says."""
    now = [before]

    def fake(level=None):
        was = now[0]
        if level is not None:
            now[0] = level
        return was
    with mock.patch.object(tools, "system_volume", side_effect=fake):
        plan = make_tools().plan("volume", args)
        plan.run()
    return round(now[0] * 100), plan.label


class VolumeTest(unittest.TestCase):

    def test_the_box_says_it_and_an_app_moves_as_far(self):
        self.assertEqual(volume_after({"direction": "down", "level": 20})[1],
                         "Volume 30% (was 50%)")
        from jarvis import appvolume
        with mock.patch.object(appvolume, "set_level", side_effect=LookupError), \
                mock.patch.object(appvolume, "level", return_value=None):
            for args, call in (({"direction": "down", "level": 20}, mock.call(mock.ANY, None, -0.2)),
                               ({"direction": "half"}, mock.call(mock.ANY, 0.4, 0.0))):
                t = make_tools()
                t.ducker = mock.Mock()
                t.ducker.app_level.return_value = (0.8, 0.4)
                t.plan("volume", dict(args, app="spotify")).run()
                self.assertIn(call, t.ducker.app_level.call_args_list)

    def test_the_keys_go_as_far_when_the_exact_way_fails(self):
        with mock.patch.object(tools, "system_volume", side_effect=OSError), \
                mock.patch.object(tools, "_tap") as tap:
            make_tools().plan("volume", {"direction": "down", "level": 20}).run()
        tap.assert_called_once_with(tools.VK["volume_down"], 10)


class NeverLouderTest(unittest.TestCase):
    """A strict review (25 Dec 2026): an upward surprise is the one thing that must not
    happen; in doubt it is the plain 10 step, the way Claude said."""

    def test_an_app_too(self):
        from jarvis import appvolume
        for way, level, before, want in (("down", 100, 60, 50), ("up", 30, 60, 70), ("down", 40, 60, 40)):
            args = {"direction": "set", "level": level, "way": way, "app": "spotify"}
            for slider in (True, False):
                with self.subTest(way=way, slider=slider), \
                        mock.patch.object(appvolume, "level", return_value=before if slider else None), \
                        mock.patch.object(appvolume, "set_level", return_value=(before, want),
                                          side_effect=None if slider else LookupError) as put:
                    t = make_tools()
                    t.ducker = mock.Mock()
                    t.ducker.app_level.return_value = (before / 100, want / 100)
                    t.plan("volume", args).run()
                    if slider:
                        self.assertAlmostEqual(put.call_args.args[1], want / 100)
                        if way == "down":        # its Windows level going back to full is louder
                            t.ducker.app_level.assert_not_called()
                    else:
                        self.assertAlmostEqual(t.ducker.app_level.call_args.args[1], want / 100)

    def test_the_keys_go_one_plain_step_when_the_level_cannot_be_read(self):
        with mock.patch.object(tools, "system_volume", side_effect=OSError), \
                mock.patch.object(tools, "_tap") as tap:
            make_tools().plan("volume", {"direction": "set", "level": 80, "way": "down"}).run()
        tap.assert_called_once_with(tools.VK["volume_down"], 5)


class SeekTest(unittest.TestCase):
    def test_the_box_says_how_far_the_presses_really_go(self):
        from jarvis import control
        for app, seconds, want in (("youtube", 120, "forward 120 s"),
                                   ("youtube", 600, "forward 300 s, the most at once"),
                                   ("spotify", 180, "forward 150 s, the most at once"),
                                   ("netflix", 15, "forward 20 s")):
            self.assertEqual(control.describe(app, "forward", seconds), want)

    def test_a_long_skip_of_his_says_it_too(self):
        from jarvis import control, fastlane
        name, args = fastlane._key_hit("youtube", "forward", 900)
        with mock.patch.object(control, "pick_app", side_effect=lambda app, action: app):
            self.assertIn("300 s, the most at once", make_tools().plan(name, args).label)


class ControlTest(unittest.TestCase):

    def test_the_speed_read_is_one_the_player_knows(self):
        from jarvis import control
        for keys, want in (("double speed", 2.0), ("speed to 1.5", 1.5), ("half speed", 0.5),
                           ("1.5 times", 1.5)):
            self.assertEqual(control.speed_value(keys), want)


class SongsTest(unittest.TestCase):

    def test_it_presses_next_that_often_and_says_so(self):
        from jarvis import media
        song = mock.Mock(playing=True, status="Playing", browser=False, app="Spotify.exe")
        song.label.return_value = "Spotify"
        ms = mock.Mock()
        ms.sessions.return_value = [song]
        t = make_tools()
        t._pause = lambda s: False
        with mock.patch.object(media, "shared", return_value=ms):
            plan = t.plan("media", {"action": "next", "times": 2})
            self.assertIsNone(plan.run())
            self.assertEqual(plan.label, "Next ×2  ·  Spotify")
            self.assertEqual(ms.act.call_count, 2)
            ms.act.side_effect = [True, False]
            self.assertEqual(plan.run(), "It skipped 1 of 2, then stopped.")


class BrightnessTest(unittest.TestCase):
    def test_how_much_and_which_screen(self):
        from jarvis.pccontrol import _one
        for text, screen, how in (
                ("Brightness down by 20.", "front", {"step": -20}),
                ("Increase the brightness by 20 percent.", "front", {"step": 20}),
                ("Turn down the brightness on screen 2 by ten.", "2", {"step": -10}),
                ("Turn down the brightness by 10% on screen 2.", "2", {"step": -10}),
                ("Brightness up 5.", "front", {"step": 5}),
                ("Dim both screens by 40.", "all", {"step": -40}),
                ("Dim screen 2 a bit.", "2", {"step": -15}),
                ("Make it a lot brighter.", "front", {"step": 30}),
                ("Make it 20% darker.", "front", {"step": -20}),
                ("Increase the brightness to 70.", "front", {"level": 70}),
                ("Brightness down to 30%.", "front", {"level": 30}),
                # as before
                ("Dim screen 2.", "2", {"step": -30}), ("Brighter.", "front", {"step": 15}),
                ("Brightness 40.", "front", {"level": 40})):
            with self.subTest(text):
                self.assertEqual(_one(text), ("brightness", dict(how, screen=screen)))
        for text in ("Brightness down by 300.", "Dim the lights a bit.", "It got a lot darker.",
                     "Make it by 20."):
            with self.subTest(text):
                self.assertIsNone(_one(text))


class ScrollTest(unittest.TestCase):
    def test_how_far(self):
        from jarvis import scroll
        for text, label in (
                ("scroll down a few more", "down 3 pages"), ("scroll down a few pages", "down 3 pages"),
                ("scroll up a couple of pages", "up 2 pages"), ("page down twice", "down 2 pages"),
                ("page down 5", "down 5 pages"), ("scroll down a bit three times", "down a bit ×3"),
                ("scroll down 50 pages", "down 10 pages, the most at once"),
                ("scroll down some more", "down 1 page"), ("page down", "down 1 page")):
            with self.subTest(text):
                self.assertEqual(scroll.plan(*scroll._parse(text)).label, f"Scroll  ·  {label}")


if __name__ == "__main__":
    unittest.main()
