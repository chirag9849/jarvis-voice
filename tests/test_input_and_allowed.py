"""Design note: an app's own volume slider (Spotify, YouTube, Netflix, VLC),
"OpenCloud." is Claude, "Press enter" goes to the screen agent, "..., allowed allowed" in
the command itself is the OK, a click / key press stops a command, and "terminate" while
Wispr Flow records isn't a stop. Fakes only: never his real windows, input or volume."""
import threading
import unittest
from types import SimpleNamespace
from unittest import mock

import numpy as np

from jarvis import agent, appvolume, brain, inputwatch, tools
from jarvis import app as app_mod
from jarvis.listener import Listener


class FakeRange:
    def __init__(self, slider):
        self.s = slider
        self.Minimum, self.Maximum = 0.0, 1.0

    @property
    def Value(self):
        return self.s.value

    def SetValue(self, v):
        if self.s.moves:
            self.s.value = v


class FakeSlider:
    def __init__(self, value=1.0, moves=True):
        self.value, self.moves = value, moves

    def GetRangeValuePattern(self):
        return FakeRange(self)


class AppSliderTest(unittest.TestCase):
    def test_sets_and_reads_back(self):
        s = FakeSlider(1.0)
        with mock.patch.object(appvolume, "find_slider", return_value=s):
            self.assertEqual(appvolume.set_level({"spotify.exe"}, 0.1, sleep=lambda t: None),
                             (100, 10))
            self.assertEqual(appvolume.set_level({"spotify.exe"}, step=0.2,
                                                 sleep=lambda t: None), (10, 30))
        with mock.patch.object(appvolume, "find_slider", return_value=FakeSlider(1.0, False)):
            with self.assertRaises(LookupError):
                appvolume.set_level({"brave.exe"}, 0.4, sleep=lambda t: None)
        with mock.patch.object(appvolume, "find_slider", return_value=None):
            with self.assertRaises(LookupError):
                appvolume.set_level({"vlc.exe"}, 0.4, sleep=lambda t: None)

    def test_the_title_word_picks_the_window(self):
        wins = [SimpleNamespace(Name="Netflix - Brave"), SimpleNamespace(Name="YouTube - Brave")]
        seen = []
        with mock.patch.object(appvolume, "windows", return_value=list(wins)), \
                mock.patch.object(appvolume, "_slider",
                                  side_effect=lambda w: seen.append(w.Name) or None):
            self.assertIsNone(appvolume.find_slider({"brave.exe"}, prefer="youtube"))
        self.assertEqual(seen, ["YouTube - Brave", "Netflix - Brave"])

    def test_volume_uses_the_slider_then_puts_the_mixer_back_to_full(self):
        t = tools.Tools.__new__(tools.Tools)
        t.cfg, t.memory = {"general": {}}, mock.Mock()
        t.ducker = mock.Mock()
        t.ducker.app_level.return_value = (0.1, 1.0)
        with mock.patch.object(appvolume, "set_level", return_value=(100, 10)) as sl:
            plan = t.plan("volume", {"direction": "set", "level": 10, "app": "YouTube"})
            self.assertIsNone(plan.run())
        sl.assert_called_once_with({"brave.exe", "chrome.exe", "msedge.exe"}, 0.1, 0.0,
                                   prefer="YouTube")
        t.ducker.app_level.assert_called_once_with({"brave.exe", "chrome.exe", "msedge.exe"},
                                                   1.0)
        self.assertEqual(plan.label, "YouTube volume 10% (was 100%)")

    def test_no_slider_uses_the_mixer(self):
        t = tools.Tools.__new__(tools.Tools)
        t.cfg, t.memory = {"general": {}}, mock.Mock()
        t.ducker = mock.Mock()
        t.ducker.app_level.return_value = (1.0, 0.3)
        with mock.patch.object(appvolume, "set_level", side_effect=LookupError("none")):
            plan = t.plan("volume", {"direction": "set", "level": 30, "app": "vlc"})
            plan.run()
        t.ducker.app_level.assert_called_once_with({"vlc.exe"}, 0.3, 0.0)
        self.assertEqual(plan.label, "VLC volume 30% (was 100%)")


class HeardTest(unittest.TestCase):
    def test_open_cloud_is_claude(self):
        self.assertEqual(brain.sanity_check("OpenCloud.", "open_app", {"name": "OneDrive"},
                                            None, alt="Open Cloud"),
                         ("open_app", {"name": "Claude"}))
        for said in ("Open OneDrive.", "Open my cloud drive."):
            self.assertEqual(brain.sanity_check(said, "open_app", {"name": "OneDrive"},
                                                None), ("open_app", {"name": "OneDrive"}))

    def test_enter_goes_to_the_screen_agent(self):
        self.assertTrue(tools._screen_can("I won't press Enter: it can send.", "Enter"))
        self.assertFalse(tools._screen_can("I won't press ctrl+w: it can close.", "ctrl+w"))


class AllowedAheadTest(unittest.TestCase):
    def test_split(self):
        cases = {"Send hi to Priya on WhatsApp, allowed allowed.":
                 "Send hi to Priya on WhatsApp",
                 "Allowed, allowed. Press enter on Claude.": "Press enter on Claude",
                 "Press enter, allow it, allow it": "Press enter",
                 "allowed allowed": None, "It is allowed": None,
                 "Is this allowed?": None}
        for said, want in cases.items():
            self.assertEqual(agent.allowed_ahead(said), want, said)

    def bare_app(self):
        a = app_mod.Jarvis.__new__(app_mod.Jarvis)
        a._run_confirmed = mock.Mock()
        a.overlay, a.memory = mock.Mock(), mock.Mock()
        a.cfg = {"agent": {}}
        a._answer_window = mock.Mock()
        return a

    def test_the_ok_given_ahead_is_used_up_to_the_cap(self):
        a = self.bare_app()
        confirm = SimpleNamespace(question="Press Enter in Claude?", resume=lambda: None)
        meta, entry = {"pre_allowed": True}, {}
        for _ in range(a.PRE_ALLOWED_MAX):
            a._ask_confirm("press enter", confirm, entry, meta)
        self.assertEqual(a._run_confirmed.call_count, a.PRE_ALLOWED_MAX)
        a._ask_confirm("press enter", confirm, entry, meta)          # one more: asks
        self.assertEqual(a._run_confirmed.call_count, a.PRE_ALLOWED_MAX)
        a.overlay.message.assert_called_once()

    def test_never_from_an_unsure_wake(self):
        a = self.bare_app()
        confirm = SimpleNamespace(question="Send hi?", resume=lambda: None)
        a._ask_confirm("send hi", confirm, {}, {"pre_allowed": True, "unsure": True})
        a._run_confirmed.assert_not_called()


class Clock:
    def __init__(self):
        self.t = 100.0

    def __call__(self):
        return self.t


class InputWatchTest(unittest.TestCase):
    def test_classify(self):
        C = inputwatch.classify
        self.assertEqual(C(0, 123, buttons=0x0001), "click")
        self.assertEqual(C(0, 123, buttons=0x0004), "click")          # right button
        self.assertIsNone(C(0, 123, buttons=0x0002))                  # left button up
        self.assertIsNone(C(0, 123, buttons=0x0400))                  # the wheel
        self.assertIsNone(C(0, 123, buttons=0))                       # moving
        self.assertEqual(C(1, 55, key_flags=0), "key")
        self.assertIsNone(C(1, 55, key_flags=1))                      # key let go
        self.assertIsNone(C(0, 0, buttons=0x0001))                    # software (no device)
        self.assertIsNone(C(1, 0, key_flags=0))

    def test_arm_grace_once_disarm(self):
        clock, fired, armed = Clock(), [], [True]
        w = inputwatch.InputWatch(lambda: armed[0], fired.append, clock=clock)
        self.assertFalse(w.event("click"))                            # not armed yet
        self.assertTrue(w.tick())
        self.assertFalse(w.event("key"))                              # in the grace
        clock.t += inputwatch.GRACE_S + 0.1
        self.assertFalse(w.event(None))
        self.assertTrue(w.event("click"))
        self.assertFalse(w.event("click"))                            # once per command
        self.assertEqual(fired, ["click"])
        armed[0] = False
        self.assertFalse(w.tick())
        self.assertIsNone(w.tick())
        armed[0] = True
        self.assertTrue(w.tick())                                     # the next command
        clock.t += 1.0
        self.assertTrue(w.event("key"))
        self.assertEqual(fired, ["click", "key"])

    def armed_watch(self):
        inputwatch._own.clear()
        self.addCleanup(inputwatch._own.clear)
        clock, fired = Clock(), []
        w = inputwatch.InputWatch(lambda: True, fired.append, clock=clock)
        w.tick()
        clock.t += 2.0
        return w, clock, fired

    def test_a_click_right_after_jarvis_own_click_is_not_his(self):
        # Audit 2026-12-04 17:34: "he clicked" 2.2 s after the eyes' own click.
        w, clock, fired = self.armed_watch()
        inputwatch.own("click", 136, 716, clock=clock)
        clock.t += 0.3
        self.assertFalse(w.event("click", (138, 714), device=0x1234))
        self.assertEqual(fired, [])

    def test_his_click_elsewhere_or_later_still_stops(self):
        w, clock, fired = self.armed_watch()
        inputwatch.own("click", 136, 716, clock=clock)
        clock.t += 0.3
        self.assertTrue(w.event("click", (900, 300), device=7))        # another spot
        self.assertEqual(fired, ["click"])
        w, clock, fired = self.armed_watch()
        inputwatch.own("click", 136, 716, clock=clock)
        clock.t += inputwatch.OWN_WINDOW_S + 0.1                        # too long after
        self.assertTrue(w.event("click", (136, 716), device=7))
        w, clock, fired = self.armed_watch()                            # nothing of ours
        self.assertTrue(w.event("click", (136, 716), device=7))

    def test_own_keys_and_any(self):
        w, clock, fired = self.armed_watch()
        inputwatch.own("key", clock=clock)
        self.assertFalse(w.event("key"))
        self.assertTrue(w.event("click", (5, 5)))       # a key of ours is no click cover
        w, clock, fired = self.armed_watch()
        inputwatch.own("any", clock=clock)              # SendInput in jarvis.agent
        self.assertFalse(w.event("click", (5, 5)))

    def test_the_eyes_click_registers_before_it_sends(self):
        from jarvis import eyes
        inputwatch._own.clear()
        self.addCleanup(inputwatch._own.clear)
        seen = []
        fake = SimpleNamespace(
            SetCursorPos=lambda x, y: seen.append(("pos", inputwatch.is_own("click", (x, y)))),
            mouse_event=lambda *a: None)
        with mock.patch.object(eyes, "user32", fake), mock.patch.object(eyes.time, "sleep"):
            eyes._click(136, 716)
        self.assertEqual(seen, [("pos", True)])

    def bare_app(self, state="idle", busy=False, taken=None):
        a = app_mod.Jarvis.__new__(app_mod.Jarvis)
        a._stopping, a.follow_up = False, None
        a._busy = threading.Lock()
        if busy:
            a._busy.acquire()
        a._handle_done = False
        a.listener = SimpleNamespace(state=state, stop_for_input=mock.Mock(),
                                     pc_sound=SimpleNamespace(mic_taken=lambda: taken))
        a._heard_stop = mock.Mock()
        return a

    def test_when_the_app_arms(self):
        self.assertFalse(self.bare_app()._input_should_arm())
        self.assertTrue(self.bare_app(state="listening")._input_should_arm())
        self.assertTrue(self.bare_app(busy=True)._input_should_arm())
        self.assertFalse(self.bare_app(state="busy", taken="Wispr Flow")._input_should_arm())

    def test_what_a_press_stops(self):
        a = self.bare_app(state="listening")
        a._input_stop("click")
        a.listener.stop_for_input.assert_called_once()
        a._heard_stop.assert_not_called()
        a = self.bare_app(state="busy", busy=True)
        a._input_stop("key")
        a._heard_stop.assert_called_once_with("You used the PC")

    def test_the_listener_drops_the_listen(self):
        lis = Listener.__new__(Listener)
        lis.pc_sound = SimpleNamespace(mic_taken=lambda: None)
        lis._drop_for_other_app = mock.Mock()
        lis._wake_gate = mock.Mock(return_value="")
        lis.stop_for_input()
        lis._listen_step(np.zeros(1280, np.float32), app="APP")
        lis._drop_for_other_app.assert_called_once_with("APP", "the mouse or keyboard",
                                                        why="he used the PC")
        self.assertFalse(lis._input_stop)


class WisprTerminateTest(unittest.TestCase):
    def test_no_stop_ear_while_another_app_records(self):
        lis = Listener.__new__(Listener)
        lis.pc_sound = SimpleNamespace(mic_taken=lambda: "Wispr Flow")
        lis._watch_speech = mock.Mock()
        lis._score_wake_models = mock.Mock(return_value=(0.0, 0.0))
        lis._check_stop = mock.Mock()
        lis._second_wake = mock.Mock()
        lis.stop_model = lis.personal = object()
        lis._busy_step(np.zeros(1280, np.float32), app=None)
        lis._watch_speech.assert_called_once()           # the dictation's quiet watch
        lis._check_stop.assert_not_called()
        lis._second_wake.assert_not_called()


class WhatsAppAndTaskbarTest(unittest.TestCase):
    """14:39-14:42: "click on the Spotify icon in the taskbar" went nowhere; "text Ankit
    Chakraborty on WhatsApp" only said it had no number."""
    def test_taskbar_is_open_app(self):
        self.assertEqual(brain.sanity_check(
            "Click on the Spotify icon in the taskbar.", "screen_task",
            {"goal": "Click on the Spotify icon in the taskbar", "app": "taskbar"}, None),
            ("open_app", {"name": "Spotify"}))
        self.assertIsNone(brain.taskbar_app("click the icon in the taskbar", {}))

    def make(self, number=None):
        t = tools.Tools.__new__(tools.Tools)
        t.cfg = {"general": {"browser": "x", "country_code": "91"}, "whatsapp": {"web": True}}
        t.memory = mock.Mock()
        t.memory.contact.return_value = number
        t.cancel = threading.Event()
        t._browse_how = mock.Mock(return_value="switched")
        t._screen_ready = lambda: True
        t._run_screen = mock.Mock(return_value="Ankit's chat is open.")
        return t

    def test_no_number_searches_whatsapp(self):
        t = self.make()
        with mock.patch.object(t.cancel, "wait", return_value=False):
            out = t.plan("whatsapp_open", {"contact": "Ankit Chakraborty"}).run()
        self.assertEqual(out, "Ankit's chat is open.")
        goal, app, grants = t._run_screen.call_args.args
        self.assertEqual(app, "whatsapp")
        self.assertEqual(grants, [{"kind": "open_chat", "to": "Ankit Chakraborty",
                                   "host": "web.whatsapp.com"}])
        self.assertIn("Never type in the message box", goal)
        t._browse_how.assert_called_once_with("https://web.whatsapp.com", "WhatsApp")

    def test_a_saved_number_opens_the_chat_directly(self):
        t = self.make("9800000000")
        t.plan("whatsapp_open", {"contact": "Mom"}).run()
        t._run_screen.assert_not_called()
        t._browse_how.assert_called_once_with(
            "https://web.whatsapp.com/send?phone=919800000000", None)


if __name__ == "__main__":
    unittest.main()
