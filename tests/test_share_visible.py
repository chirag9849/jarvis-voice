"""2026-11-18 19:2x (owner: "make it so that it's visible on Google Meets or Zoom
Meets"): the box kept itself out of every screen capture (live glass reads the screen
behind it), so his screen share never showed it. During a call it now shows, with plain
glass. Fakes only: no real window, Tk or capture."""
import unittest
from types import SimpleNamespace
from unittest import mock

from jarvis import overlay
from jarvis.pcaudio import OutputMeter


class FakeUser32:
    def __init__(self):
        self.affinity = []

    def SetWindowDisplayAffinity(self, hwnd, value):
        self.affinity.append(value)
        return 1


def box(mode="calls", call=False, live_glass=True):
    o = overlay.Overlay.__new__(overlay.Overlay)
    o.cfg = {"in_screen_shares": mode, "live_glass": live_glass}
    o.in_call = lambda: call
    o._hwnd = lambda: 5
    o._live = False
    return o


class ShareVisibleTest(unittest.TestCase):
    def mode(self, o):
        u = FakeUser32()
        with mock.patch.object(overlay, "user32", u):
            o._capture_mode()
        return u.affinity, o._live

    def test_no_call_keeps_live_glass_out_of_captures(self):
        self.assertEqual(self.mode(box()), ([0x11], True))

    def test_a_call_shows_it_in_shares_with_plain_glass(self):
        self.assertEqual(self.mode(box(call=True)), ([0], False))

    def test_always_and_never(self):
        self.assertEqual(self.mode(box("always")), ([0], False))
        self.assertEqual(self.mode(box("never", call=True)), ([0x11], True))

    def test_live_glass_off_is_always_capturable(self):
        self.assertEqual(self.mode(box(live_glass=False)), ([0], False))

    def test_switches_back_after_the_call_and_not_every_time(self):
        o = box(call=True)
        u = FakeUser32()
        with mock.patch.object(overlay, "user32", u):
            o._capture_mode()
            o._capture_mode()                     # same state: no second call
            o.in_call = lambda: False
            o._capture_mode()
        self.assertEqual(u.affinity, [0, 0x11])
        self.assertTrue(o._live)

    def test_a_broken_call_check_counts_as_no_call(self):
        o = box()
        o.in_call = mock.Mock(side_effect=RuntimeError("gone"))
        self.assertFalse(o.shows_in_shares())

    def test_the_meter_reports_a_call_not_dictation(self):
        m = OutputMeter()
        self.assertIsNone(m.call_app())
        m._call_app = "brave"
        self.assertEqual(m.call_app(), "brave")
        self.assertIsNone(m.mic_taken())          # a call blocks nothing

    def test_the_app_asks_the_listeners_meter(self):
        from jarvis.app import Jarvis
        j = Jarvis.__new__(Jarvis)
        j.listener = SimpleNamespace(pc_sound=SimpleNamespace(call_app=lambda: "Zoom"))
        self.assertTrue(j._in_call())
        j.listener = None
        self.assertFalse(j._in_call())


if __name__ == "__main__":
    unittest.main()
