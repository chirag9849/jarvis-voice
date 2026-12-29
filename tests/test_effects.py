"""Never "done" for what didn't happen (28 Dec 2026). The fakes lie as Windows does: the call says yes and nothing
changed, the change comes 400 ms late, or the window jumps back. Nothing here touches the real PC."""
from __future__ import annotations

import sys
import unittest
from types import SimpleNamespace
from unittest import mock

from jarvis import appletv, appvolume, control, pccontrol as pc, stage, tools, typer, wincontrol as wc, winfocus
from tests import test_appletv, test_handy_hearing, test_pccontrol as pct, test_stage, test_typer, test_wincontrol as wct

ADMIN = mock.patch.object(control, "as_admin", lambda hwnd: True)


class Late:
    """What Windows says: `was` until `after_s` on this clock, then `now`."""

    def __init__(self, was, now, after_s=0.4):
        self.t, self.was, self.now, self.after_s = 0.0, was, now, after_s

    def sleep(self, s):
        self.t += s

    def __call__(self):
        return self.now if self.t >= self.after_s else self.was


class Seen(unittest.TestCase):
    pass


    def test_at_once_late_and_never(self):
        for x, ok, spent in ((Late(0, 1, 0), True, 0), (Late(0, 1), True, 0.45), (Late(0, 1, 9), False, 1.0)):
            self.assertIs(winfocus.seen(lambda: x() == 1, 1.0, x.sleep), ok)
            self.assertLessEqual(x.t, spent + 0.001)            # a yes costs nothing

    def test_a_window_that_comes_up_late_is_in_front(self):
        front = Late(1, 7, 0.25)
        user32 = mock.Mock()
        user32.GetForegroundWindow = lambda: front()
        user32.IsIconic.return_value = 0
        with mock.patch.object(winfocus, "user32", user32), mock.patch.object(winfocus.time, "sleep", front.sleep), \
                mock.patch.object(winfocus.ctypes, "windll", mock.Mock()):
            self.assertTrue(winfocus.bring_up(7))
        user32.ShowWindow.assert_not_called()                   # and was never minimised for it


class Tabs(unittest.TestCase):
    pass


    def setUp(self):
        self.w = wct.brave_world()

    def test_a_tab_that_never_shows_is_not_switched_to(self):
        self.w.select = lambda tab: None
        self.assertNotIn("Switched", wc.switch("chatgpt", world=self.w))

    def test_a_title_that_changes_as_it_shows(self):
        select = self.w.select

        def shows(tab):
            select(tab)
            self.w._tabs[-1]["win"].Name = "(1) ChatGPT"
        self.w.select = shows
        self.assertIn("Switched", wc.switch("chatgpt", world=self.w))

    def test_a_page_that_asks_before_it_closes(self):
        self.w.close_works = False
        out = wc.close("tab", "", world=self.w).resume()
        self.assertNotIn("Closed", out)
        self.assertIn("couldn't see it go", out)

    def test_its_neighbour_has_the_same_title(self):
        win = self.w._tabs[0]["win"]
        self.w._tabs.insert(1, wct.entry(win, "Inbox (3) - Gmail"))
        self.assertIn("Closed", wc.close("tab", "", world=self.w).resume())

    def test_the_program_runs_as_administrator(self):
        self.w.add_app(300, 9, "taskmgr.exe", "Task Manager")
        self.w.fg = 300
        self.w.post_close = lambda hwnd: False
        with ADMIN:
            for out in (wc._close_window_now(300, 9, "Task Manager", self.w), wc.press("f5", world=self.w)):
                self.assertIn("runs as administrator", out)
        self.assertEqual(self.w.pressed, [])


class Pc(unittest.TestCase):
    pass


    def tearDown(self):
        pc.disable()

    def test_brightness_and_input_are_read_back(self):
        ddc, clock = pct._enable()
        put, ddc.set = ddc.set, lambda h, code, value: None     # yes, and nothing happens
        self.assertIn("stayed at 50%", pct.run("brightness", {"screen": "1", "level": 70}))
        self.assertIn("I told screen 1", pct.run("monitor_input", {"screen": "1", "input": "hdmi 2"}))
        get, at = ddc.get, clock.t
        ddc.set = put
        ddc.get = lambda h, code: (50, 100) if clock.t < at + 0.4 else get(h, code)
        self.assertEqual(pct.run("brightness", {"screen": "1", "level": 70}), "Screen 1 brightness 70%.")

    def test_headphones_that_stay_connected(self):
        bt = pct.FakeBt([pct._dev("AirPods Pro", connected=True)])
        bt.send = lambda f, prop: True
        pct._enable(bt=bt)
        self.assertIn("still connected", pct.run("headphones", {"op": "disconnect", "name": ""}))

    def test_the_default_speaker(self):
        fake = {"pycaw.pycaw": SimpleNamespace(AudioUtilities=mock.Mock()), "pycaw.constants": SimpleNamespace(ERole=mock.Mock())}
        for x, fails in ((Late("old", "new"), False), (Late("old", "new", 9), True), (Late(None, None), False)):
            with mock.patch.dict(sys.modules, fake), mock.patch.object(winfocus.time, "sleep", x.sleep), \
                    mock.patch.object(tools, "default_outputs", lambda roles: {1: x()}):
                if fails:
                    self.assertRaises(OSError, pc._set_output, "new")
                else:
                    pc._set_output("new")

    def test_an_apps_own_slider(self):
        at = Late(1.0, 0.4)
        rv = SimpleNamespace(Minimum=0.0, Maximum=1.0, SetValue=lambda v: None)
        slider = SimpleNamespace(GetRangeValuePattern=lambda: SimpleNamespace(Value=at(), **vars(rv)))
        with mock.patch.object(appvolume, "find_slider", return_value=slider):
            self.assertEqual(appvolume.set_level({"x.exe"}, 0.4, sleep=at.sleep), (100, 40))


class Typing(test_typer.Base):
    pass


    def world(self, focus="ListItemControl", exe="explorer.exe"):
        return self.on(test_typer.FakeWorld(exe=exe, title="Downloads", url="", focus=focus and {
            "type": focus, "name": "a", "hwnd": 100}), check_s=0.8)

    def test_keys_that_nothing_took(self):
        w = self.world()
        out = self.run_plan({"text": "paint", "enter": True})
        self.assertIn("no text box", out)
        self.assertFalse(out.startswith("Typed"))
        self.assertNotIn("enter", w.events)                     # Enter would open what is chosen there

    def test_a_box_that_shows_them_late(self):
        w, x = self.world(), Late(None, test_typer.edit("", value="paint"))
        w.sleep, look = x.sleep, w.focused
        w.focused = lambda: x() or look()
        self.assertEqual(self.run_plan({"text": "paint"}), 'Typed "paint" in Explorer.')

    def test_nobody_can_tell(self):
        for focus in (None, "PaneControl"):
            w = self.world(focus)
            w.sleep = lambda s: self.fail("waited for nothing")
            self.assertEqual(self.run_plan({"text": "paint"}), f'Typed "paint" in Explorer{typer.UNSEEN}.')

    def test_an_administrators_window(self):
        w = self.world()
        with ADMIN:
            self.assertIn("runs as administrator", self.run_plan({"text": "paint"}))
            self.assertIn("runs as administrator", typer.press_enter())
        self.assertEqual(w.events, [])


class AppleTv(test_appletv.Base):
    pass


    def test_a_skip_that_stops_half_way(self):
        w = self.use(test_appletv.World(page="player"))
        with mock.patch.object(appletv, "_invoke", side_effect=[True, False]):
            self.assertEqual(appletv.seek("forward", 30, w), "Apple TV skipped only 15 of 30 seconds.")


class Handy(unittest.TestCase):
    dictate = test_handy_hearing.HandyRunTest.run_dictation

    def test_words_that_never_arrived(self):
        with mock.patch.object(typer, "takes_text", lambda: False):
            self.assertIn("there's no text box here", self.dictate()[0])
        with mock.patch.object(typer, "takes_text", lambda: None):
            self.assertEqual(self.dictate()[0], 'Handy typed: "hi there"')


class Stage(test_stage.Base):
    pass


    def desk(self):
        w = test_stage.desk()
        p = mock.patch.object(stage, "WORLD", w)
        p.start()
        self.addCleanup(p.stop)
        return w

    def test_a_window_that_jumps_back(self):
        w = self.desk()
        sleep = w.sleep

        def jumps(s):
            sleep(s)
            w.w(2).screen = 1
        w.sleep = jumps
        self.assertEqual(stage._move("name", "3", "claude"), "Claude didn't move.")

    def test_an_administrators_window_is_named_at_once(self):
        w = self.desk()
        with ADMIN:
            self.assertIn("runs as administrator", stage._move("name", "3", "claude"))
        self.assertEqual((w.did, w.t), ([], 1000.0))


if __name__ == "__main__":
    unittest.main()
