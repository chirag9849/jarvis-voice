"""Stress: the owner using his PC while Jarvis acts (design note: "when I'm running my
PC, it is doing some action. How will they operate together"). He clicks another window
mid-action, a key press fails half way, he changes a volume during the turn-down.

Fake user32 / fake audio sessions only: no real key, window or volume is touched.
"""
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from jarvis import control, duck


class FakeUser32:
    """GetForegroundWindow follows a script; keybd_event records (vk, up)."""

    def __init__(self, fronts, fail_on_vk=None):
        self.fronts = list(fronts)
        self.events = []
        self.fail_on_vk = fail_on_vk

    def GetForegroundWindow(self):
        return self.fronts.pop(0) if len(self.fronts) > 1 else self.fronts[0]

    def keybd_event(self, vk, scan, flags, extra):
        if vk == self.fail_on_vk and not flags:
            raise OSError("SendInput blocked")
        self.events.append((vk, bool(flags & 2)))


class KeysOnlyToTheRightWindowTest(unittest.TestCase):
    def setUp(self):
        p = mock.patch.object(control.time, "sleep")
        p.start()
        self.addCleanup(p.stop)

    def presses(self, u, vk):
        return [e for e in u.events if e == (vk, False)]

    def test_he_clicks_another_window_mid_seek(self):
        # "Forward 60 seconds" = six presses of "l"; after the second he clicks WhatsApp.
        u = FakeUser32([100, 100, 555])
        with mock.patch.object(control, "user32", u):
            with self.assertRaises(RuntimeError):
                control._press(100, [], "l", 6)
        self.assertEqual(len(self.presses(u, control.NAMED["l"])), 2)

    def test_modifiers_always_released(self):
        for fronts, fail in (([100], control.NAMED["right"]), ([100, 100, 7], None)):
            u = FakeUser32(fronts, fail_on_vk=fail)
            with self.subTest(fronts=fronts, fail=fail), \
                    mock.patch.object(control, "user32", u):
                try:
                    control._press(100, ["ctrl", "shift"], "right", 3)
                except (OSError, RuntimeError):
                    pass
                for mod in (control.MODIFIERS["ctrl"], control.MODIFIERS["shift"]):
                    downs = u.events.count((mod, False))
                    ups = u.events.count((mod, True))
                    self.assertEqual(downs, ups, "a modifier left held down")

    def test_he_switches_brave_to_whatsapp_mid_seek(self):
        # Same window in front, but he clicked the WhatsApp Web tab after the second "l":
        # the rest must not type "llll" into a chat.
        u = FakeUser32([100])

        def tab(hwnd):
            pressed = len(self.presses(u, control.NAMED["l"]))
            return "Sidemen - YouTube - Brave" if pressed < 2 else "(2) WhatsApp - Brave"
        with mock.patch.object(control, "user32", u), \
                mock.patch.object(control, "_brave_tab", side_effect=tab):
            with self.assertRaises(RuntimeError):
                control._press(100, [], "l", 6, site="youtube")
        self.assertEqual(len(self.presses(u, control.NAMED["l"])), 2)

    def test_speed_keys_only_on_the_youtube_tab(self):
        u = FakeUser32([9])
        with mock.patch.object(control, "user32", u), \
                mock.patch.object(control, "target_window", return_value=9), \
                mock.patch.object(control, "_brave_tab", return_value="WhatsApp - Brave"):
            with self.assertRaises(RuntimeError):
                control.youtube_speed(1.5)
        self.assertEqual(u.events, [])

    def test_no_key_when_brave_shows_another_site(self):
        u = FakeUser32([100])
        with mock.patch.object(control, "user32", u), \
                mock.patch.object(control, "_brave_tab", return_value="WhatsApp - Brave"):
            with self.assertRaises(RuntimeError):
                control._press(100, [], "f", 1, site="youtube")
        self.assertEqual(u.events, [])

    def test_message_count_in_the_title_isnt_a_tab_change(self):
        titles = {"t": "(1) Sidemen - YouTube - Brave"}
        with mock.patch.object(control, "_exe", return_value="brave.exe"), \
                mock.patch.object(control, "_title", side_effect=lambda h: titles["t"]):
            first = control._brave_tab(100)
            titles["t"] = "(2) Sidemen - YouTube - Brave"
            self.assertEqual(control._brave_tab(100), first)
        with mock.patch.object(control, "_exe", return_value="vlc.exe"):
            self.assertIsNone(control._brave_tab(100))       # not Brave: window check only

    def test_app_control_sends_youtube_keys_only_to_a_youtube_tab(self):
        with mock.patch.object(control, "target_window", return_value=9), \
                mock.patch.object(control, "pick_app", side_effect=lambda a, b: a), \
                mock.patch.object(control, "_press") as press, \
                mock.patch.object(control.user32, "GetForegroundWindow", return_value=9):
            control.app_control("youtube", "forward", 30)
            control.app_control("spotify", "next")
        self.assertEqual(press.call_args_list[0].kwargs.get("site"), "youtube")
        self.assertIsNone(press.call_args_list[1].kwargs.get("site"))

    def test_dangerous_keys_refused_whatever_the_model_says(self):
        for keys in ("enter", "ctrl+w", "alt+f4", "ctrl+v", "ctrl+s", "delete", "win+l",
                     "ctrl+enter", "shift+delete"):
            with self.subTest(keys):
                with self.assertRaises(control.BadKeys):
                    control.validate_keys("brave", keys)


class VolumeDuringTheFadeTest(unittest.TestCase):
    """He drags a volume slider (or another app starts playing) while Jarvis turns the
    video down or back up: his level wins, a new app isn't touched."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        p = mock.patch.object(duck.time, "sleep")
        p.start()
        self.addCleanup(p.stop)

    def test_he_turns_it_up_on_the_way_back_up(self):
        class Vol:
            def __init__(self, level):
                self.level, self.sets = level, 0

            def GetMasterVolume(self):
                return self.level

            def SetMasterVolume(self, v, ctx):
                self.sets += 1
                self.level = v
                if self.sets == 6:           # 2nd step back up: he grabs the slider
                    self.level = 1.0
        brave = Vol(0.6)
        later = Vol(0.9)                      # Spotify started while ducked
        sessions = [("brave.exe", 1, 1, brave)]
        d = duck.Ducker(Path(self.tmp.name) / "d.json", lister=lambda: sessions,
                        sync=True, duck_to=0.15)
        d.duck()
        sessions.append(("spotify.exe", 2, 1, later))
        d.restore()
        self.assertEqual(brave.level, 1.0)    # his, not 0.6
        self.assertEqual(later.level, 0.9)    # never touched
        self.assertEqual(later.sets, 0)


if __name__ == "__main__":
    unittest.main()
