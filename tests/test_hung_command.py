"""A command that hangs (stuck in a call that ignores "terminate") must never block "shut
down" or leave Jarvis silent (25 Dec 2026). The hung command here is a tool that waits on an
event; the waits are shortened, the exit timer is faked and nothing real runs."""
import tempfile
import threading
import unittest
from types import SimpleNamespace
from unittest import mock

from jarvis import app as app_mod
from tests.test_stress_helpers import FakeBrain, FakeTools, make_app


class HungCommandTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.a = a = make_app(tmp.name, FakeBrain(("open_app", {"name": "youtube"})), FakeTools())
        a.SHUT_WAIT_S, a.HUNG_S, a.STUCK_NOTE_S = 0.3, 0.6, 0.05
        self.release, self.inside, self.ran = threading.Event(), threading.Event(), []
        self.addCleanup(self.release.set)

        def handle(text, meta=None):
            self.ran.append(text)
            if text == "hang":
                a._cancel.clear()                    # as every command does at its start
                a._cmd_gen = (meta or {}).get("gen", a._gen)
                self.inside.set()
                self.release.wait(20)                # "terminate" changes nothing here

        a._handle = handle
        p = mock.patch.object(app_mod.os, "_exit")
        self.exit = p.start()
        self.addCleanup(p.stop)
        self.exits = []
        real_timer = threading.Timer

        def timer(s, fn, *a_, **k):
            if s == a.EXIT_S:
                self.exits.append(s)
                return mock.Mock()
            return real_timer(s, fn, *a_, **k)
        q = mock.patch.object(app_mod.threading, "Timer", timer)
        q.start()
        self.addCleanup(q.stop)

    def said(self):
        return [str(m) for m in self.a.overlay_real.calls if "stuck" in str(m)]

    def hang(self, gen=None):
        self.a.overlay_real = self.a.overlay
        t = threading.Thread(target=self.a.handle, args=("hang", {"gen": gen or 0}), daemon=True)
        t.start()
        self.assertTrue(self.inside.wait(5))
        return t

    def handle(self, text, meta=None, timeout=5):
        t = threading.Thread(target=self.a.handle, args=(text, meta or {}), daemon=True)
        t.start()
        t.join(timeout)
        self.assertFalse(t.is_alive(), f"{text!r} still waits")

    def test_shut_down_goes_past_a_hung_command(self):
        self.hang()
        self.a.restart_for_wake(1)                   # "Hey Jarvis" again
        self.handle("shut down", {"gen": 1})
        self.assertEqual(self.a.shutdowns, [1])
        self.assertEqual(self.exits, [self.a.EXIT_S])       # off even if a part hangs too
        self.assertIs(self.a.overlay, self.a.overlay_real)  # so "Turning off" shows

    def test_shut_down_waits_for_a_command_that_does_stop(self):
        t = self.hang()
        threading.Timer(0.05, self.release.set).start()
        self.handle("shut down")
        t.join(5)
        self.assertEqual(self.a.shutdowns, [])       # the normal way, through _handle
        self.assertEqual(self.ran, ["hang", "shut down"])

    def shut_down_then(self, act):
        """"Shut down" behind the hung command, then act() while it waits."""
        self.hang()
        self.a.restart_for_wake(1)
        self.a.duck_for_wake(True)
        self.a.command_in_flight(1)
        t = threading.Thread(target=self.a.handle, args=("shut down", {"gen": 1}),
                             daemon=True)
        t.start()
        threading.Event().wait(0.05)
        act()
        t.join(5)
        self.assertFalse(t.is_alive())
        self.assertEqual(self.a.shutdowns, [])

    def test_a_second_hey_jarvis_replaces_shut_down(self):
        self.shut_down_then(lambda: self.a.restart_for_wake(2))
        self.assertIsNotNone(self.a._duck)           # the new listen's
        self.assertNotIn("Not turned off.", self.a.overlay_real.messages())

    def test_a_click_takes_shut_down_back_and_says_so(self):
        self.a.NOTE_S = 0.05
        self.shut_down_then(lambda: self.a._input_stop("click"))
        self.assertEqual(self.a.overlay_real.messages(), ["Not turned off."])
        self.assertEqual(self.a.overlay_real.last_visible(), ("hide",))
        self.assertIsNone(self.a._duck)
        self.assertFalse(self.a.ducker.down)
        self.assertFalse(self.a._stop_box)

    def test_a_control_mode_order_behind_a_hung_command(self):
        for dropped, notes in ((True, 0), (False, 1)):
            with self.subTest(dropped=dropped):
                if not dropped:
                    self.a._cancel.set()
                else:
                    self.hang()
                    self.a._cancel.set()
                self.handle("open notepad", {"gen": SimpleNamespace(gen=3, dropped=dropped)})
                self.assertEqual(len(self.said()), notes)

    def test_an_unsure_shut_down_does_not_go_past(self):
        self.hang()
        t = threading.Thread(target=self.a.handle, args=("shut down", {"unsure": True}),
                             daemon=True)
        t.start()
        t.join(0.8)
        self.assertEqual(self.a.shutdowns, [])

    def test_a_new_command_behind_a_hung_one_is_told_not_kept_for_later(self):
        t = self.hang()
        self.a.restart_for_wake(1)
        self.a.duck_for_wake(True)
        self.handle("pause", {"gen": 1})
        self.assertEqual(len(self.said()), 1)
        self.assertIsNone(self.a._duck)              # the sound is back up
        self.assertFalse(self.a.ducker.down)
        self.release.set()
        t.join(5)
        self.assertEqual(self.ran, ["hang"])         # it never runs by surprise

    def test_a_long_command_nobody_stopped_is_waited_for(self):
        t = self.hang()
        w = threading.Thread(target=self.a.handle, args=("pause", {}), daemon=True)
        w.start()
        w.join(1.2)                                  # twice HUNG_S
        self.assertTrue(w.is_alive())
        self.assertEqual(self.said(), [])
        self.release.set()
        w.join(5)
        t.join(5)
        self.assertEqual(self.ran, ["hang", "pause"])

    def test_terminate_on_a_hung_command_says_so(self):
        self.hang()
        self.a._heard_stop()
        for _ in range(400):
            if self.said():
                break
            threading.Event().wait(0.01)
        self.assertEqual(len(self.said()), 1)
        self.assertFalse(self.a._stop_box)

    def test_terminate_on_a_command_that_stops_says_nothing_more(self):
        t = self.hang()
        self.a._heard_stop()
        self.release.set()
        t.join(5)
        threading.Event().wait(0.8)
        self.assertEqual(self.said(), [])


if __name__ == "__main__":
    unittest.main()
