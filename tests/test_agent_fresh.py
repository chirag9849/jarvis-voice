"""Screen tasks on the faster way ([realtime] agent): a click never lands on a screen that
changed after Claude's picture, and the wait after an action ends when the window is still."""
import unittest
from unittest import mock

import numpy as np

from jarvis import agent, realtime
from test_agent import Base, Clock, FakeDesktop, H, click, text

DONE = [text("DONE: it is done.")]


class FreshTest(Base):
    fast = True

    def setUp(self):
        p = mock.patch.object(realtime, "uses", lambda part: self.fast and part == "agent")
        p.start()
        self.addCleanup(p.stop)

    def changing(self, d, how, times=1):
        """Something changes while Claude thinks about its first `times` answers."""
        left = [times]

        def on_create(req):
            if left[0]:
                left[0] -= 1
                how(d)
        return on_create

    def shade(self, d):
        d.shade += 60

    def test_a_changed_spot_is_not_clicked(self):
        d = FakeDesktop()
        res, client, d, _ = self.run_task(
            {H: [[text("Click it"), click(300, 200)], [text("Again"), click(310, 210)], DONE]},
            desktop=d, on_create=self.changing(d, self.shade))
        self.assertEqual(d.clicks, [(410, 260, 1)])            # only the second one
        r = self.results(client, 1)[0]
        self.assertFalse(r.get("is_error"))
        self.assertIn("NOT done", r["content"][0]["text"])
        self.assertEqual(r["content"][1]["type"], "image")       # a fresh look with it
        self.assertTrue((res.done, res.message)[0])

    def test_a_moved_window_is_not_clicked(self):
        d = FakeDesktop()

        def move(d):
            d.r = (200, 50, 1160, 590)
        _, client, d, _ = self.run_task(
            {H: [[text("Click it"), click(300, 200)], [text("Again"), click(300, 200)], DONE]},
            desktop=d, on_create=self.changing(d, move))
        self.assertEqual(d.clicks, [(500, 250, 1)])            # where the window is now

    def test_the_rest_of_the_batch_waits_for_the_new_picture(self):
        d = FakeDesktop()
        _, client, d, _ = self.run_task(
            {H: [[text("Both"), click(300, 200, 1), click(500, 300, 2)], DONE]},
            desktop=d)
        self.assertEqual(len(d.clicks), 1)       # the first one changed the screen

    def test_a_playing_video_can_still_be_clicked(self):
        d = FakeDesktop()
        res, _, d, _ = self.run_task(
            {H: [[text("Click it"), click(300, 200)]] * 2 + [DONE]},
            desktop=d, on_create=self.changing(d, self.shade, times=9))
        self.assertEqual(len(d.clicks), 1)

    def test_a_change_elsewhere_doesnt_matter(self):
        d = FakeDesktop()
        d.corner = 0
        flat = d.capture

        def capture(rect):
            img = flat(rect)
            img[:100, :100] = d.corner
            return img
        d.capture = capture
        _, _, d, _ = self.run_task(
            {H: [[text("Click it"), click(300, 200)], DONE]}, desktop=d,
            on_create=self.changing(d, lambda d: setattr(d, "corner", 200)))
        self.assertEqual(len(d.clicks), 1)

    def test_switched_off_it_clicks_as_before(self):
        self.fast = False
        d = FakeDesktop()
        _, _, d, _ = self.run_task(
            {H: [[text("Click it"), click(300, 200)], DONE]}, desktop=d,
            on_create=self.changing(d, self.shade))
        self.assertEqual(len(d.clicks), 1)

    def waits(self, frames, fast=True):
        """How long _settle waits when the window looks like frames[n] at look n."""
        clock, n = Clock(), [0]
        t = agent.ScreenTask("x", None, lambda *a: None, None, client=None, cfg={},
                             desktop=FakeDesktop(), clock=clock)
        t._fast, t.hwnd = fast, 1

        def capture(rect):
            n[0] += 1
            return np.full((90, 160, 3), frames[min(n[0], len(frames)) - 1], np.uint8)
        t.d.capture = capture

        def sleep(s):
            clock.t += s
            return False
        t._sleep = sleep
        before = agent._fingerprint(np.zeros((90, 160, 3), np.uint8))
        self.assertFalse(t._settle(before, 0.7))
        return round(clock.t, 2)

    def test_the_wait(self):
        self.assertLessEqual(self.waits([50]), 0.41)             # there at once, and still
        self.assertGreaterEqual(self.waits([50, 90, 130, 130]), 0.5)     # still moving
        self.assertAlmostEqual(self.waits([0]), 0.7, delta=0.1)  # nothing yet: as before
        self.assertAlmostEqual(self.waits([50, 100] * 9), 0.7, delta=0.1)    # a video
        self.assertAlmostEqual(self.waits([50], fast=False), 0.7)

    def test_terminate_during_the_wait(self):
        t = agent.ScreenTask("x", None, lambda *a: None, None, client=None, cfg={},
                             desktop=FakeDesktop(), clock=Clock())
        t._fast, t.hwnd, t._sleep = True, 1, lambda s: True
        self.assertTrue(t._settle(None, 0.7))


if __name__ == "__main__":
    unittest.main()
