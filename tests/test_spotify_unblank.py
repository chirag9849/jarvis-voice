"""Spotify opens blank until its window moves (design note: "as soon as you move it
a little bit on the screen or click anywhere on the screen, somehow the things appear").
Fake window, fake pixels: never a real window or the real screen."""
import unittest
from types import SimpleNamespace
from unittest import mock

import numpy as np

from jarvis import spotify

FLAT = np.full((400, 600, 3), 18, dtype=np.uint8)            # Spotify's blank dark window
DRAWN = FLAT.copy()
DRAWN[60:90, 40:300] = 230                                    # text
DRAWN[150:350, 100:280] = np.random.default_rng(1).integers(0, 255, (200, 180, 3))


class FakeWin32:
    def __init__(self, shots, zoomed=False, iconic=False):
        self.shots = list(shots)          # what each look sees, in order
        self.calls = []
        self._zoomed, self._iconic = zoomed, iconic
        self.pos = (100, 50)

    def rect(self, hwnd):
        return self.pos[0], self.pos[1], self.pos[0] + 600, self.pos[1] + 400

    def visible_rect(self, hwnd):
        return self.rect(hwnd)

    def zoomed(self, hwnd):
        return self._zoomed

    def iconic(self, hwnd):
        return self._iconic

    def move(self, hwnd, x, y):
        self.calls.append(("move", x, y))
        self.pos = (x, y)

    def redraw(self, hwnd):
        self.calls.append(("redraw",))

    def remaximize(self, hwnd):
        self.calls.append(("remaximize",))

    def resize(self, hwnd, w, h):
        self.calls.append(("resize", w, h))

    def away_and_back(self, hwnd):
        self.calls.append(("away_and_back",))

    def min_restore(self, hwnd):
        self.calls.append(("min_restore",))

    def pixels(self, rect):
        self.calls.append(("look",))
        return self.shots.pop(0) if self.shots else DRAWN


WIN = SimpleNamespace(NativeWindowHandle=4242)


class UnblankTest(unittest.TestCase):
    def test_blank_or_not(self):
        self.assertTrue(spotify.looks_blank(FLAT))
        self.assertFalse(spotify.looks_blank(DRAWN))
        self.assertTrue(spotify.looks_blank(np.full((300, 300, 3), 250, np.uint8)))

    def test_always_moves_one_pixel_and_back(self):
        w = FakeWin32([DRAWN])
        self.assertEqual(spotify.unblank(WIN, w32=w, sleep=lambda s: None), "moved")
        self.assertEqual(w.calls[:2], [("move", 101, 50), ("move", 100, 50)])
        self.assertEqual(w.pos, (100, 50))                       # back where it was
        self.assertNotIn(("redraw",), w.calls)

    def test_still_blank_gets_a_redraw(self):
        w = FakeWin32([FLAT, DRAWN])
        self.assertEqual(spotify.unblank(WIN, w32=w, sleep=lambda s: None), "redrawn")
        self.assertIn(("redraw",), w.calls)

    def test_maximized_gets_redrawn_then_remaximized(self):
        w = FakeWin32([FLAT, FLAT, DRAWN], zoomed=True)
        self.assertEqual(spotify.unblank(WIN, w32=w, sleep=lambda s: None), "remaximized")
        self.assertNotIn("move", [c[0] for c in w.calls])        # never moves a maximized one
        self.assertIn(("remaximize",), w.calls)

    def test_gives_up_and_says_so(self):
        w = FakeWin32([FLAT] * 5)
        self.assertEqual(spotify.unblank(WIN, w32=w, sleep=lambda s: None), "still blank")

    def test_minimized_or_no_window_is_left_alone(self):
        w = FakeWin32([], iconic=True)
        self.assertEqual(spotify.unblank(WIN, w32=w, sleep=lambda s: None), "minimized")
        self.assertEqual(w.calls, [])
        self.assertEqual(spotify.unblank(SimpleNamespace(NativeWindowHandle=0), w32=w),
                         "no window")

    def test_off_by_default_until_jarvis_starts(self):
        # Tests never switch it on, so no fake window reaches real Windows calls.
        with mock.patch.object(spotify, "unblank") as nudge:
            spotify._unblank_after_start(WIN)
        nudge.assert_not_called()
        with mock.patch.object(spotify, "UNBLANK_ON", True), \
                mock.patch.object(spotify, "unblank", return_value="moved") as nudge:
            spotify._unblank_after_start(WIN)
        nudge.assert_called_once_with(WIN)

    def test_a_start_from_scratch_nudges_it(self):
        with mock.patch.object(spotify, "UNBLANK_ON", True), \
                mock.patch.object(spotify, "unblank", return_value="moved") as nudge, \
                mock.patch.object(spotify, "_find_window", return_value=None), \
                mock.patch.object(spotify, "_say"), \
                mock.patch.object(spotify, "wait_ready",
                                  return_value=spotify.Ready(WIN, True, True, 4.0, {})):
            spotify.ensure_ready(launch=lambda: None)
        nudge.assert_called_once_with(WIN)

    def test_open_spotify_nudges_it(self):
        with mock.patch.object(spotify, "UNBLANK_ON", True), \
                mock.patch.object(spotify, "unblank", return_value="moved") as nudge, \
                mock.patch.object(spotify, "_say"), \
                mock.patch.object(spotify, "_bring_to_front"), \
                mock.patch.object(spotify, "wait_ready",
                                  return_value=spotify.Ready(WIN, True, True, 4.0, {})):
            self.assertIsNone(spotify.wait_opened())
        nudge.assert_called_once_with(WIN)

    def test_a_warm_spotify_is_not_touched(self):
        with mock.patch.object(spotify, "UNBLANK_ON", True), \
                mock.patch.object(spotify, "unblank") as nudge, \
                mock.patch.object(spotify, "_find_window", return_value=WIN), \
                mock.patch.object(spotify, "_age", return_value=600.0):
            spotify.ensure_ready()
        nudge.assert_not_called()


class Clock:
    def __init__(self):
        self.t = 0.0

    def now(self):
        return self.t

    def sleep(self, s):
        self.t += s


BLANK_SIG = {"page": "", "search": False, "nav": False, "player": False, "count": 139}
DRAWN_SIG = {"page": "Home", "search": True, "nav": True, "player": True, "count": 400}


class NudgeWhileStartingTest(unittest.TestCase):
    """2026-11-24 22:35 live: "no page, 139 controls" for 25 s, the first fix never ran
    (it waited for "ready"), he clicked, and the click stopped the command."""

    def run_start(self, draws_after: int, on=True):
        done = []

        def fake_nudge(win, level, **k):
            done.append(level)
            return f"level {level}"

        def signals(win):
            return DRAWN_SIG if len(done) >= draws_after else BLANK_SIG
        c = Clock()
        with mock.patch.object(spotify, "UNBLANK_ON", on), \
                mock.patch.object(spotify, "_find_window", return_value=WIN), \
                mock.patch.object(spotify, "ui_signals", side_effect=signals), \
                mock.patch.object(spotify, "nudge", side_effect=fake_nudge):
            r = spotify.wait_ready(stop=None, sleep=c.sleep, clock=c.now)
        return r, done, c.t

    def test_blank_spotify_is_nudged_and_drawn(self):
        r, done, t = self.run_start(draws_after=1)
        self.assertTrue(r.ready)
        self.assertEqual(done, [0])
        self.assertLess(t, 4.0)                     # ~2.5 s, not 25 s

    def test_stronger_nudges_until_it_draws(self):
        r, done, t = self.run_start(draws_after=3)
        self.assertTrue(r.ready)
        self.assertEqual(done, [0, 1, 2])
        self.assertLess(t, 10.0)

    def test_gives_up_after_the_last_nudge_and_says_not_drawn(self):
        r, done, t = self.run_start(draws_after=99)
        self.assertFalse(r.ready)
        self.assertEqual(done, [0, 1, 2, 3, 4])

    def test_off_means_no_nudges(self):
        r, done, t = self.run_start(draws_after=0, on=False)
        self.assertEqual(done, [])

    def test_the_nudges_escalate(self):
        w = FakeWin32([])
        out = [spotify.nudge(WIN, i, w32=w) for i in range(5)]
        self.assertEqual(out, ["moved 1 px", "away and back", "resized 1 px",
                               "minimized and restored", "resized 1 px"])
        self.assertEqual(w.calls[:2], [("move", 101, 50), ("move", 100, 50)])
        self.assertIn(("resize", 601, 400), w.calls)
        self.assertIn(("resize", 600, 400), w.calls)        # back to its size
        z = FakeWin32([], zoomed=True)
        self.assertEqual(spotify.nudge(WIN, 0, w32=z), "redrawn")
        self.assertEqual(spotify.nudge(WIN, 2, w32=z), "remaximized")
        self.assertNotIn("move", [c[0] for c in z.calls])


if __name__ == "__main__":
    unittest.main()
