"""The box and the dots keep off the text box, and in control mode the box goes along to the screen that is worked on
(owner, 23 Dec 2026). Pure rules and fakes: no window, no Windows call."""
import unittest
from unittest import mock

import tests  # noqa: F401  (Windows stubs)
from jarvis import keepoff, overlay
from test_move_and_dots import SCREENS, FakeWorld

AREA = (0, 0, 1920, 1040)


class Place(unittest.TestCase):
    def test_above_a_chat_box_at_the_bottom(self):
        self.assertEqual(keepoff.clear_of(900, 980, 120, 30, (400, 950, 1500, 1010), AREA, 10), (900, 910))

    def test_beside_it_nothing_moves(self):
        for box in (None, (0, 0, 0, 0), (400, 200, 1500, 260), (100, 950, 700, 1010)):
            self.assertEqual(keepoff.clear_of(900, 980, 120, 30, box, AREA, 10), (900, 980), box)

    def test_below_when_there_is_no_room_above(self):
        self.assertEqual(keepoff.clear_of(900, 20, 120, 60, (400, 10, 1500, 60), AREA, 10), (900, 70))

    def test_a_document_that_fills_the_screen(self):
        self.assertEqual(keepoff.clear_of(900, 980, 120, 30, (0, 100, 1920, 1040), AREA, 10), (900, 980))

    def test_never_off_the_screen(self):
        for top in range(0, 1000, 40):
            _, y = keepoff.clear_of(900, 700, 400, 300, (0, top, 1920, top + 300), AREA, 10)
            self.assertTrue(0 <= y and y + 300 <= 1040)


class Watch(unittest.TestCase):
    def test_an_old_answer_is_forgotten(self):
        now = [0.0]
        b = keepoff.TextBox(find=lambda: (1, 2, 3, 4), clock=lambda: now[0])
        b.look()
        self.assertIsNone(b.rect())              # not watching
        b._on.set()
        b.look()
        self.assertEqual(b.rect(), (1, 2, 3, 4))
        now[0] = 3.0
        self.assertIsNone(b.rect())

    def test_a_failure_is_no_box(self):
        b = keepoff.TextBox(find=mock.Mock(side_effect=OSError), clock=lambda: 0.0)
        b._on.set()
        b.look()
        self.assertIsNone(b.rect())


class Dots(unittest.TestCase):
    def test_a_pill_steps_up_from_the_box_and_back(self):
        w = FakeWorld(SCREENS)
        d = overlay.OtherScreens(w)
        d.open(2, "glass")
        d.tick(0.0, 1.0)
        (_, size, x, y), other = w.drawn[0], w.drawn[1]
        w.drawn.clear()
        d.tick(0.0, 1.0, (300, y - 20, 1600, 1030))
        self.assertEqual(w.drawn[0][2:], (x, y - 20 - 10 - size[1]))
        self.assertEqual(w.drawn[1][2:], other[2:])         # the other screens stay
        w.drawn.clear()
        d.tick(0.0, 1.0)
        self.assertEqual(w.drawn[0][2:], (x, y))


class Follow(unittest.TestCase):
    def setUp(self):
        o = self.o = overlay.Overlay.__new__(overlay.Overlay)
        o.cfg, o._steady, o._answer_up, o._hiding, o._mon = {}, "Control mode is on", False, None, 1
        o._fit, o._dots_open = mock.Mock(), mock.Mock()
        self.at = 1
        for name, new in (("_monitor", lambda where: self.at), ("monitor_area", lambda h: (h, 1.0))):
            p = mock.patch.object(overlay, name, new)
            p.start()
            self.addCleanup(p.stop)

    def run_s(self, start, seconds):
        for i in range(int(seconds * 10)):
            self.o._follow(start + i / 10)

    def test_the_box_goes_along(self):
        self.run_s(1.0, 1)
        self.at = 2
        self.run_s(2.0, 1.2)
        self.o._fit.assert_called_once_with(2, 1.0)
        self.o._dots_open.assert_called_once_with()
        self.assertEqual(self.o._mon, 2)

    def test_not_for_a_window_that_flashes_up(self):
        self.at = 2
        self.run_s(1.0, 0.4)
        self.at = 1
        self.run_s(1.5, 2)
        self.o._fit.assert_not_called()

    def test_an_answer_or_a_single_command_stays(self):
        self.at = 2
        self.o._answer_up = True
        self.run_s(1.0, 2)
        self.o._answer_up, self.o._steady = False, None
        self.run_s(4.0, 2)
        self.o._fit.assert_not_called()


if __name__ == "__main__":
    unittest.main()
