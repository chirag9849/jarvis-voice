"""An amount he said is never dropped in silence between his words and the action
(2026-12-25: "volume down by 20" came back from Claude as "down" and moved 10).
Fakes only: no real volume, keys, windows or screens."""
import unittest
from unittest import mock

from jarvis import brain, tools
from tests.test_volume_and_rules import make_tools


def checked(text, tool, args, **kw):
    """What runs when Claude answers `text` with this action."""
    return brain.sanity_check(text, tool, args, sure=True, **kw)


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
    def test_the_amount_he_said_is_what_it_moves(self):
        for text, way, want in (
                ("Volume down by 20.", "down", 30), ("Turn the volume down 20%.", "down", 30),
                ("Turn it up by twenty five.", "up", 75), ("Volume up 5.", "up", 55),
                ("Decrease the volume by 20 percent please.", "down", 30),
                ("Turn the volume 15 percent down.", "down", 35),
                ("Volume down twice.", "down", 30), ("Volume up three times.", "up", 80),
                ("Turn it up a lot.", "up", 80), ("Make it much quieter.", "down", 20),
                ("Turn the volume down to 30.", "down", 30),
                ("Turn the volume up to max.", "up", 100),
                ("Cut the volume in half.", "down", 25), ("Double the volume.", "up", 100),
                # no amount, or a number about something else: 10, as before
                ("Turn it down a little.", "down", 40), ("Volume up.", "up", 60),
                ("Turn the volume down for 5 minutes.", "down", 40),
                ("Turn the volume down on screen 2.", "down", 40),
                ("Turn it up one more.", "up", 60), ("Turn the volume up at 7.", "up", 60),
                ("Turn the volume down and go to full screen.", "down", 40),
                ("Turn the volume down, move this to 2.", "down", 40),
                ("I like this a lot, turn it up.", "up", 60),
                ("Turn it up, this is Double Trouble.", "up", 60),
                ("Turn it down. By 20.", "down", 30), ("Turn it down to half.", "down", 50)):
            with self.subTest(text):
                tool, args = checked(text, "volume", {"direction": way})
                self.assertEqual(tool, "volume")
                self.assertEqual(volume_after(args)[0], want)

    def test_a_level_by_name_or_an_amount_beside_it(self):
        for text, way, want in (
                ("Full volume.", "up", 100), ("Max volume.", "up", 100),
                ("Volume full kar do.", "up", 100), ("Full awaaz.", "up", 100),
                ("Turn it to max.", "up", 100), ("Half volume.", "down", 50),
                ("Awaaz aadhi kar do.", "down", 50), ("Volume to zero.", "down", 0),
                ("Volume zero kar do.", "down", 0), ("Decrease it by 30.", "down", 20),
                ("Increase it by 30.", "up", 80), ("Isko 30 kam karo.", "down", 20),
                # never louder than the step he meant
                ("Turn it down from full volume.", "down", 40),
                ("Full volume is too loud, lower it.", "down", 40),
                ("Don't put it on full volume.", "up", 60)):
            with self.subTest(text):
                tool, args = checked(text, "volume", {"direction": way})
                self.assertEqual((tool, volume_after(args)[0]), ("volume", want))

    def test_a_set_with_no_level_gets_the_one_he_named(self):
        for text, want in (("Full volume.", 100), ("Half volume.", 50), ("Volume zero.", 0)):
            for second in (None, "Volume."):
                with self.subTest(text, second=second):
                    args = checked(text, "volume", {"direction": "set"}, second=second,
                                   alt=second)[1]
                    self.assertEqual(args, {"direction": "set", "level": want})

    def test_claudes_amount_stays_when_his_words_say_it(self):
        args = {"direction": "down", "level": 30}
        for text in ("Decrease it by 30.", "30 percent less volume.", "30 percent less please."):
            with self.subTest(text):
                self.assertEqual(checked(text, "volume", args)[1], args)

    def test_no_words_is_no_crash(self):
        for args in ({"direction": "up"}, {"direction": "set"}):
            self.assertEqual(checked("", "volume", args), ("ignore", {}))

    def test_a_level_nobody_said_changes_nothing(self):
        self.assertEqual(checked("Turn it down.", "volume", {"direction": "down", "level": 40})[1],
                         {"direction": "down"})
        self.assertEqual(checked("Volume to 40.", "volume", {"direction": "set", "level": 40})[1],
                         {"direction": "set", "level": 40})

    def test_each_part_keeps_its_own_amount(self):
        text = "Turn Spotify down by 20 and turn the PC volume up by 5."
        self.assertEqual(checked(text, "volume", {"direction": "down", "app": "spotify"},
                                 multi=True)[1],
                         {"direction": "down", "app": "spotify", "level": 20})
        self.assertEqual(checked(text, "volume", {"direction": "up"}, multi=True)[1],
                         {"direction": "up", "level": 5})
        self.assertEqual(checked("Skip 30 seconds and turn it down.", "volume",
                                 {"direction": "down"}, multi=True)[1], {"direction": "down"})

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

    def after(self, text, way, before, second=None):
        tool, args = checked(text, "volume", {"direction": way}, second=second, alt=second)
        self.assertEqual(tool, "volume")
        return volume_after(args, before / 100)[0]

    def test_down_is_never_louder_and_up_never_quieter(self):
        for text, way, before, want in (
                ("The volume went up to 100, lower it.", "down", 60, 50),
                ("Turn it down it went to max.", "down", 60, 50),
                ("Turn volume down brightness up to 80.", "down", 30, 20),
                ("Turn the volume down to 30.", "down", 20, 10),
                ("Turn the volume up to 30.", "up", 60, 70),
                ("The volume was up to 100 before, raise it.", "up", 20, 30),
                ("Turn volume up brightness to 80.", "up", 30, 40)):
            with self.subTest(text):
                self.assertEqual(self.after(text, way, before), want)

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

    def test_two_hearings_the_quieter_one(self):
        for text, second, way, want in (
                ("Volume up by 40.", "Volume up by 14.", "up", 64), ("Volume up by 14.", "Volume up by 40.", "up", 64),
                ("Volume up by 40.", "Volume up.", "up", 60), ("Volume up.", "Volume up by 40.", "up", 60),
                ("Turn the volume up to 90.", "Turn the volume up to 60.", "up", 60),
                ("Turn the volume up to 90.", "Turn the volume up by 19.", "up", 60),
                ("Double the volume.", "Trouble the volume.", "up", 60),
                ("Volume down by 12.", "Volume down by 20.", "down", 30),
                ("Volume down by 20.", "Volume down.", "down", 30),
                ("Turn the volume down.", "Turn the volume down to 30.", "down", 30),
                ("Volume down by 20.", "Volume down by twenty.", "down", 30)):
            with self.subTest(text, second=second):
                self.assertEqual(self.after(text, way, 50, second), want)

    def test_a_bare_level_and_many_times(self):
        for text, way, before, want in (
                ("Volume 80 please.", "up", 30, 80), ("Volume 80 please.", "up", 90, 80),
                ("Volume 80.", "down", 30, 20), ("Volume up ten times.", "up", 30, 60),
                ("Volume down ten times.", "down", 60, 0), ("Volume up 80.", "up", 10, 20),
                ("Increase volume 80.", "up", 10, 20)):
            with self.subTest(text, before=before):
                self.assertEqual(self.after(text, way, before), want)


    def test_a_name_that_is_a_level_word_or_nearly_a_level_is_a_plain_step(self):
        for text, way, want in (
                ("Turn up the volume on Max.", "up", 60), ("Raise the sound on Max please.", "up", 60),
                ("Crank the volume on Max.", "up", 60), ("Awaaz Max pe badhao.", "up", 60),
                ("Turn up the song Full Volume.", "up", 60), ("Turn the song Full Volume up.", "up", 60),
                ("Turn up Max volume.", "up", 60), ("Turn down the song Half Volume.", "down", 40),
                ("Turn it up to almost full volume.", "up", 60), ("Turn it up to nearly max volume.", "up", 60),
                ("Turn it up close to full volume.", "up", 60), ("Turn it up halfway to max.", "up", 60),
                ("Turn it up just under full volume.", "up", 60), ("Don't turn it up to max.", "up", 60),
                ("Turn it up not all the way up.", "up", 60), ("Lagbhag full volume karo.", "up", 60),
                # what he does ask for still goes there
                ("Turn it up to full volume.", "up", 100), ("Turn it up full volume.", "up", 100),
                ("Turn the volume up full.", "up", 100), ("Put the volume on max.", "up", 100),
                ("It's too quiet turn it up to max.", "up", 100), ("Volume max pe kar do.", "up", 100),
                ("Turn it all the way up.", "up", 100)):
            with self.subTest(text):
                self.assertEqual(self.after(text, way, 50), want)

    def test_a_set_that_is_no_order_for_a_level_still_asks(self):
        for text in ("Poori awaaz band karo.", "Full volume se kam karo.", "Full volume se neeche karo.",
                     "The max volume should be 50.", "Keep the max volume at 50.", "Set a max volume limit.",
                     "Full volume off.", "Full volume dheere karo.", "Less than full volume.",
                     "Don't set the volume to max."):
            with self.subTest(text):
                args = checked(text, "volume", {"direction": "set"})[1]
                self.assertNotIn("level", args)
        for text, want in (("Poori awaaz kar do.", 100), ("Set the volume to max.", 100),
                           ("Set the max volume to 50.", 50)):
            with self.subTest(text):
                self.assertEqual(checked(text, "volume", {"direction": "set"})[1].get("level"), want)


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
    def test_how_far_how_fast_how_often(self):
        yt = {"app": "youtube"}
        for text, tool, args, want in (
                ("Go back 1 minute 30 seconds.", "app_control", dict(yt, action="back"), {"seconds": 90}),
                ("Go back half a minute.", "app_control", dict(yt, action="back"), {"seconds": 30}),
                ("Play it at double speed.", "app_control", dict(yt, action="faster"),
                 {"action": "speed", "keys": "double speed"}),
                ("Set the speed to 1.5.", "app_control", dict(yt, action="speed"),
                 {"keys": "speed to 1.5"}),
                ("Press escape three times.", "keys", {"keys": "esc"}, {"times": 3}),
                ("Do minute peeche.", "app_control", dict(yt, action="back"), {"seconds": 120}),
                ("Aadha minute aage karo.", "app_control", dict(yt, action="forward"),
                 {"seconds": 30}),
                ("Speed dedh guna karo.", "app_control", dict(yt, action="faster"),
                 {"action": "speed", "keys": "speed 1.5"}),
                ("Play at 1.5 times.", "app_control", dict(yt, action="faster"),
                 {"action": "speed", "keys": "at 1.5 times"}),
                # Claude's own number stays, and no amount adds none
                ("Go back 30 seconds.", "app_control", dict(yt, action="back", seconds=20), {}),
                ("Go back a bit.", "app_control", dict(yt, action="back"), {}),
                ("Make it faster.", "app_control", dict(yt, action="faster"), {}),
                ("Press escape.", "keys", {"keys": "esc"}, {}),
                ("Skip forward 1.5 minutes.", "app_control", dict(yt, action="forward"), {"seconds": 90}),
                ("Slow down, I pressed it 3 times.", "app_control", dict(yt, action="slower"), {}),
                ("Play it at 1.5 times the speed.", "app_control", dict(yt, action="faster"),
                 {"action": "speed", "keys": "1.5 times the speed"})):
            with self.subTest(text):
                self.assertEqual(checked(text, tool, args), (tool, dict(args, **want)))

    def test_times_slower_is_never_faster(self):
        for text, action in (("Speed do guna kam karo.", "slower"), ("Speed do guna kam karo.", "speed"),
                             ("Speed dedh guna kam karo.", "slower"), ("Speed 2 guna kam karo.", "slower"),
                             ("Make it 2x slower.", "slower"), ("Speed do guna slow karo.", "slower")):
            args = {"app": "youtube", "action": action}
            with self.subTest(text, action=action):
                self.assertEqual(checked(text, "app_control", args)[1], args)
        for text, action, keys in (("Speed do guna karo.", "faster", "speed 2"),
                                   ("Slow it down to 1.5x.", "slower", "1.5x")):
            with self.subTest(text):
                self.assertEqual(checked(text, "app_control", {"app": "youtube", "action": action})[1],
                                 {"app": "youtube", "action": "speed", "keys": keys})

    def test_a_wait_word_is_no_length(self):
        for text, action, want in (
                ("Ek minute, aage karo.", "forward", None), ("Ek second, peeche karo.", "back", None),
                ("Achha ek minute. Aage karo.", "forward", None), ("Do minute, aage karo.", "forward", None),
                ("Ek minute ruko, peeche karo.", "back", None), ("Ruko ek minute aage karo.", "forward", None),
                ("One minute, go back.", "back", None), ("Just a second, go back.", "back", None),
                ("Wait a minute, go back.", "back", None), ("Hold on one second go forward.", "forward", None),
                ("One second, go back 30 seconds.", "back", 30),
                ("Ek minute aage karo.", "forward", 60), ("Ek second peeche.", "back", 1),
                ("One minute, thirty seconds back.", "back", 90),
                ("Ek minute, tees second peeche.", "back", 90),
                ("Ek minute tees second aage karo.", "forward", 90),
                ("Peeche do minute.", "back", 120), ("Aage karo do minute.", "forward", 120),
                ("Go back a minute.", "back", 60), ("Go back just a minute.", "back", 60),
                ("One minute back.", "back", 60)):
            args = {"app": "youtube", "action": action}
            with self.subTest(text):
                self.assertEqual(checked(text, "app_control", args)[1].get("seconds"), want)

    def test_the_speed_read_is_one_the_player_knows(self):
        from jarvis import control
        for keys, want in (("double speed", 2.0), ("speed to 1.5", 1.5), ("half speed", 0.5),
                           ("1.5 times", 1.5)):
            self.assertEqual(control.speed_value(keys), want)


class SongsTest(unittest.TestCase):
    def test_skip_two_songs_skips_two(self):
        for text, tool, args, want in (
                ("Skip two songs.", "media", {"action": "next"}, 2),
                ("Skip the next 3 songs on Spotify.", "media", {"action": "next", "app": "spotify"}, 3),
                ("Go back two songs.", "media", {"action": "previous"}, 2),
                ("Next song twice.", "app_control", {"app": "spotify", "action": "next"}, 2),
                ("Next song.", "media", {"action": "next"}, None),
                ("Skip this song.", "media", {"action": "next"}, None),
                ("Skip one song.", "media", {"action": "next"}, None)):
            with self.subTest(text):
                name, got = checked(text, tool, args)
                self.assertEqual((got["action"], got.get("times")), (args["action"], want))
                self.assertEqual(name, "media" if want else tool)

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

    def test_claude_is_not_sent_more(self):
        from jarvis import cloud_brain
        sent = {t["name"]: t for t in cloud_brain.claude_tools()}
        self.assertNotIn("times", str(sent["media"]))
        self.assertNotIn("double", str(sent["volume"]))
        self.assertNotIn("way", sent["volume"]["input_schema"]["properties"])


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
