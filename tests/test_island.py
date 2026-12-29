"""The box as an island (2026-11-17 redesign), without putting anything on screen: window
calls and the layered-window update are replaced by fakes."""
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

from jarvis import island, overlay

# His saved theme (data/settings.json) must not steer these tests, and a theme switch
# must not be saved there (review 2026-11-18).
_TMP = tempfile.TemporaryDirectory()
_SETTINGS = mock.patch.object(overlay, "_settings_file",
                              return_value=Path(_TMP.name) / "settings.json")


def setUpModule():
    _SETTINGS.start()


def tearDownModule():
    _SETTINGS.stop()


class IslandDrawTest(unittest.TestCase):
    def test_small_and_grows_to_fit(self):
        isl = island.Island(1.25, max_w=2000)
        short = isl.layout(island.State("listening", "Listening", ""))
        long = isl.layout(island.State("message", "Jarvis", "word " * 60))
        self.assertLessEqual(short.w, round(260 * 1.25))       # compact pill
        self.assertLessEqual(isl.max_w, round(420 * 1.25))      # the small width
        # Design note: long text is never cut ("..."): wider, then taller.
        self.assertGreater(long.w, isl.max_w)
        self.assertLessEqual(long.w, isl.wide_w)
        self.assertEqual(" ".join(long.lines).split(), ["word"] * 60)
        self.assertFalse(any("…" in x or "..." in x for x in long.lines))
        self.assertGreater(long.h, short.h)

    def test_frame_has_soft_transparent_edges(self):
        isl = island.Island(1.0)
        st = island.State("done", "Got it", "Play Sidhe Maut on Spotify",
                          action="♫  Spotify  ·  Sidhe Maut")
        lay = isl.layout(st)
        img = isl.frame(st, lay.w, lay.h, t=1.0, lay=lay)
        self.assertEqual(img.size, (lay.w + 2 * isl.pad, lay.h + 2 * isl.pad))
        a = img.getchannel("A")
        self.assertEqual(a.getpixel((0, 0)), 0)                  # corner: see-through
        mid = a.getpixel((img.width // 2, img.height // 2))
        self.assertGreater(mid, 200)                             # body: solid
        faded = isl.frame(st, lay.w, lay.h, t=1.0, opacity=0.5, lay=lay)
        self.assertLess(faded.getchannel("A").getpixel((img.width // 2, img.height // 2)), mid)

    def test_the_spring_overshoots_a_little_then_settles(self):
        x, v, peak = 0.0, 0.0, 0.0
        for _ in range(240):
            x, v = island.spring(x, v, 100.0, 1 / 120)
            peak = max(peak, x)
        self.assertGreater(peak, 100.0)                          # a slight overshoot
        self.assertLess(peak, 115.0)
        self.assertAlmostEqual(x, 100.0, delta=1.0)


class OverlayStateTest(unittest.TestCase):
    """The overlay's queue and animation, with nothing shown on the real screen."""
    def setUp(self):
        self.frames = []
        patches = [mock.patch.object(overlay, "update_layered",
                                     side_effect=lambda h, img, x, y: self.frames.append(
                                         (img.size, x, y)) or True),
                   mock.patch.object(overlay.user32, "SetWindowPos"),
                   mock.patch.object(overlay.user32, "ShowWindow"),
                   # the box keeps off the text box he types in: not the real one here
                   mock.patch.object(overlay.Overlay, "_text_box", return_value=None),
                   mock.patch.object(overlay, "screen",
                                     return_value=((0, 0, 1920, 1040), 1.25))]
        for p in patches:
            p.start()
            self.addCleanup(p.stop)
        self.ov = overlay.Overlay({"position": "bottom", "screen": "active", "margin": 28,
                                   "opacity": 1.0,
                                   overlay.CAPTURE_KEY: False})   # never read the real screen
        self.addCleanup(self.ov.root.destroy)

    def pump(self, n=40):
        for _ in range(n):
            self.ov._poll_once()
            self.ov._tick_once()

    def test_listen_think_done_hide(self):
        ov = self.ov
        ov.listening()
        self.pump()
        self.assertTrue(ov._visible)
        self.assertEqual(ov.st.status, "Listening")
        ov.partial("play netflix")
        self.pump(5)
        self.assertEqual(ov.st.text, "play netflix")
        ov.final("Play Netflix", "▶  Netflix")
        self.pump()
        self.assertEqual(ov.st.mode, "done")
        (w, h), x, y = self.frames[-1]
        self.assertLess(w, 700)                                  # small
        self.assertGreater(y, 1040 - 200)                        # at the bottom
        self.assertAlmostEqual(x + w / 2, 960, delta=2)          # centred
        done = ov.hide()
        self.pump(60)
        self.assertTrue(done.is_set())
        self.assertFalse(ov._visible)

    def test_working_state(self):
        ov = self.ov
        ov.final("Play Netflix", "▶  Netflix")
        self.pump()
        ov.working("Looking at the screen", "Netflix: clicking it myself")
        self.pump()
        self.assertTrue(ov._visible)
        self.assertEqual((ov.st.mode, ov.st.status, ov.st.text),
                         ("thinking", "Looking at the screen", "Netflix: clicking it myself"))

    def test_a_message_while_fading_out_comes_back(self):
        ov = self.ov
        ov.message("Stopped.")
        self.pump()
        first = ov.hide()
        self.pump(2)
        ov.message("Didn't catch that.")
        self.pump()
        self.assertTrue(first.is_set())                          # the earlier hide is over
        self.assertTrue(ov._visible)
        self.assertEqual(ov.st.text, "Didn't catch that.")

    def test_control_mode_shrinks_to_a_logo_and_opens_for_an_order(self):
        """Control mode is on: the notice, then a small round logo; an order opens the box, a
        question stays, and it is gone when the mode ends (design note)."""
        ov, logo = self.ov, round(44 * 1.25)
        now = [1000.0]
        with mock.patch.object(overlay, "time", SimpleNamespace(monotonic=lambda: now[0])):
            def run(seconds):
                for _ in range(round(seconds / 0.05)):
                    self.pump(1)
                    now[0] += 0.05
            ov.steady("Control mode is on")
            ov.hide()
            run(1.2)
            self.assertEqual((ov.st.mode, ov.st.text), ("message", "Control mode is on"))
            run(1.5)
            self.assertEqual(ov.st.mode, "logo")
            self.assertEqual(ov.rect[2:], (logo, logo))
            self.assertAlmostEqual(ov.rect[0] + logo / 2, 960, delta=1)      # bottom centre
            a, b = self.frames[-1], None
            run(0.6)
            b = self.frames[-1]
            self.assertEqual(a, b)                                 # same place and size
            ov.partial("open youtube")                             # no "Hey Jarvis"
            run(0.5)
            self.assertEqual((ov.st.mode, ov.st.text), ("listening", "open youtube"))
            self.assertGreater(ov.rect[2], logo)
            ov.working("Working on it", "open youtube")
            run(0.5)
            self.assertEqual(ov.st.mode, "thinking")
            ov.hide()
            run(1.0)
            self.assertEqual((ov.st.mode, ov.rect[2]), ("logo", logo))
            ov.question("Which one?", ["Paint", "Calculator"])
            run(60)
            self.assertEqual(ov.st.mode, "answer")
            ov.clear()
            run(1.0)
            self.assertEqual(ov.st.mode, "logo")
            ov.steady(None)
            run(1.0)
            self.assertFalse(ov._visible)

    def test_the_logo_moves_and_loops(self):
        for theme in island.THEME_NAMES:
            isl = island.Island(1.5, theme=theme)
            a, b = isl.logo(0.0), isl.logo(isl.LOGO_S / 4)
            self.assertEqual(a.size, (isl.logo_d + 2 * isl.pad,) * 2)
            self.assertNotEqual(a.tobytes(), b.tobytes())          # it moves
            self.assertIs(isl.logo(isl.LOGO_S), a)                 # drawn once, then repeated
            self.assertNotEqual(isl.logo(0.0, level=1.0).tobytes(), a.tobytes())  # he speaks



class IslandWhileWorkingTest(unittest.TestCase):
    """Design note: "While it runs, it has to keep showing me that it's
    thinking about it or working on it. Otherwise, I don't know when it has stopped."
    The island stays up during the action and hides only when it's over."""
    def app(self):
        from jarvis import app as app_mod
        a = app_mod.Jarvis.__new__(app_mod.Jarvis)
        a.overlay = mock.Mock()
        a.dry_run = False
        a.SLOW_S = 0.05
        self.calls = a.overlay.method_calls
        return a

    def names(self):
        return [c[0] for c in self.calls]

    def test_a_slow_action_says_working_then_hides(self):
        import time

        from jarvis.tools import Plan
        a = self.app()
        self.assertIsNone(a._run_plan(Plan("▶  Netflix", lambda: time.sleep(0.3)), "play netflix"))
        self.assertEqual(self.names(), ["working", "hide"])
        self.assertEqual(self.calls[0][1], ("Working on it", "▶  Netflix"))

    def test_a_quick_action_just_hides(self):
        from jarvis.tools import Plan
        a = self.app()
        a._run_plan(Plan("Open YouTube", lambda: None), "open youtube")
        self.assertEqual(self.names(), ["hide"])

    def test_progress_from_inside_the_action_then_nothing_after(self):
        from jarvis import progress
        from jarvis.tools import Plan
        a = self.app()

        def run():
            progress.say("Looking at the screen", "Netflix: clicking it myself")
            return "Netflix didn't start, even after I clicked. Press play there."
        out = a._run_plan(Plan("▶  Netflix", run), "play netflix")
        self.assertIn("even after I clicked", out)
        self.assertEqual(self.calls[0][1], ("Looking at the screen", "Netflix: clicking it myself"))
        self.assertNotIn("hide", self.names())           # the message is shown instead
        progress.say("Late", "nothing")                    # the action is over
        self.assertEqual(len(self.calls), 1)

    def test_a_question_back_is_not_hidden(self):
        from jarvis.tools import Plan, Question
        a = self.app()
        a._run_plan(Plan("▶  Netflix", lambda: Question("Which show?")), "play netflix")
        self.assertNotIn("hide", self.names())

    def test_a_crash_still_hides_and_stops_progress(self):
        from jarvis import progress
        from jarvis.tools import Plan
        a = self.app()

        def boom():
            raise RuntimeError("boom")
        with self.assertRaises(RuntimeError):
            a._run_plan(Plan("x", boom), "x")
        self.assertEqual(self.names(), ["hide"])
        self.assertIsNone(progress._sink)


class ThemeAndScreensTest(unittest.TestCase):
    def test_the_box_is_black_and_blocky(self):
        st = island.State("done", "Got it", "Play Dark on Netflix", action="▶  Netflix  ·  Dark")
        s = island.Island(1.25, theme="sui")
        ls = s.layout(st)
        img = s.frame(st, ls.w, ls.h, t=1.0, lay=ls)
        # The body's typical pixel, not one point: a single probe lands on a letter when
        # the font differs (Linux / Mac have no Segoe UI).
        import numpy as np
        body = np.asarray(img)[s.pad:s.pad + ls.h, s.pad:s.pad + ls.w // 2, :3].sum(-1)
        self.assertLess(float(np.median(body)), 200)             # black body
        self.assertEqual(s.radius(ls.h), round(5 * 1.25))        # blocky corners

    def test_theme_switch_is_remembered(self):
        import tempfile
        from pathlib import Path
        with tempfile.TemporaryDirectory() as d, \
                mock.patch.object(overlay, "_settings_file", return_value=Path(d) / "s.json"):
            self.assertEqual(overlay._saved_theme({}), "sui")
            overlay._save_theme("sui")
            self.assertEqual(overlay._saved_theme({}), "sui")
            overlay._save_theme("nonsense")
            self.assertEqual(overlay._saved_theme({}), "sui")

    def test_owner_screen_numbers(self):
        from jarvis import control
        fake = [  # left 60 Hz projector, middle 240 Hz main, right 144 Hz
            {"handle": 1, "rect": (-1920, 0, 0, 1080), "work": (-1920, 0, 0, 1040),
             "primary": False, "device": "D1"},
            {"handle": 2, "rect": (0, 0, 1920, 1080), "work": (0, 0, 1920, 1040),
             "primary": True, "device": "D3"},
            {"handle": 3, "rect": (1920, 0, 3840, 1080), "work": (1920, 0, 3840, 1040),
             "primary": False, "device": "D2"}]
        hz = {"D1": 60, "D2": 144, "D3": 240}

        def enum(_a, _b, cb, _c):
            for m in fake:
                cb(m["handle"], None, None, None)
            return 1
        with mock.patch.object(control, "_refresh", side_effect=lambda d: hz[d]), \
                mock.patch.object(control.user32, "EnumDisplayMonitors",
                                  side_effect=lambda a, b, cb, c: enum(a, b, cb, c)), \
                mock.patch.object(control.user32, "GetMonitorInfoW",
                                  side_effect=lambda h, ref: self._fill(ref, fake[h.value - 1])):
            ms = control.monitors()
        got = {m["number"]: (m["device"], m["name"]) for m in ms}
        self.assertEqual(got[1][0], "D2")                        # 144 Hz = 1
        self.assertEqual(got[2][0], "D3")                        # 240 Hz = 2
        self.assertEqual(got[3][0], "D1")                        # the projector = 3
        self.assertIn("projector", got[3][1])

    @staticmethod
    def _fill(ref, m):
        mi = ref._obj
        for i, v in enumerate(m["rect"]):
            mi.rcMonitor[i] = v
        for i, v in enumerate(m["work"]):
            mi.rcWork[i] = v
        mi.dwFlags = 1 if m["primary"] else 0
        mi.szDevice = m["device"]
        return 1

    def test_play_on_screen_moves_the_window_after(self):
        from jarvis import control, tools
        t = tools.Tools.__new__(tools.Tools)
        t.cfg = {"general": {}}
        order = []
        with mock.patch.object(tools.Tools, "_browse_how", side_effect=lambda *a: order.append("open")), \
                mock.patch.object(control, "window",      # by name; never his real window
                                  side_effect=lambda op, app, n: order.append(f"{op} {app} {n}")):
            plan = t.plan("open_app", {"name": "ChatGPT", "monitor": 3})
            plan.run()
        self.assertEqual(order, ["open", "move ChatGPT 3"])
        self.assertIn("screen 3", plan.label)

    def test_theme_is_a_tool_only_with_two_looks(self):
        from jarvis import tools
        self.assertEqual("theme" in [s["name"] for s in tools.SPECS], len(island.THEME_NAMES) > 1)



class RealWindowsCallsTest(unittest.TestCase):
    """The real window calls, end to end, on a made-up screen far outside every real one,
    so nothing appears on the owner's screens. 2026-11-17: the first live start crashed
    in a faked call; the second never showed the island at all: Windows refused every
    UpdateLayeredWindow (error 87) without raising, and the old test here only checked
    that nothing raised. These check the window really got drawn, shown and hidden."""
    OFF = (-9000, -9000, -7080, -7960)          # a 1920 x 1040 "screen" off every real one

    def run_tk(self, ov, seconds):
        import time
        end = time.monotonic() + seconds
        while time.monotonic() < end:
            ov.root.update()
            time.sleep(0.01)

    def rect(self, hwnd):
        import ctypes
        r = overlay._Rect()
        overlay.user32.GetWindowRect(hwnd, ctypes.byref(r))
        return r.left, r.top, r.right, r.bottom

    def test_the_island_really_draws_shows_and_hides(self):
        import numpy as np

        from jarvis import eyes
        results = []
        real = overlay.update_layered

        def spy(*a):
            ok = real(*a)
            results.append(ok)
            return ok
        gray = lambda r: np.full((r[3] - r[1], r[2] - r[0], 3), 90, np.uint8)  # noqa: E731
        with mock.patch.object(overlay, "screen", return_value=(self.OFF, 1.25)), \
                mock.patch.object(overlay, "update_layered", side_effect=spy), \
                mock.patch.object(eyes, "capture", side_effect=gray):   # never the real screen
            ov = overlay.Overlay({"position": "bottom", "screen": "active", "margin": 28,
                                  "opacity": 1.0, overlay.CAPTURE_KEY: True,
                                  "theme": island.THEME_NAMES[-1]})       # the one that reads
            try:
                hwnd = ov._hwnd()
                for _ in range(2):                                 # show, hide, show again
                    ov.message("Testing the island")
                    self.run_tk(ov, 0.8)
                    self.assertTrue(results and all(results), results)
                    self.assertTrue(overlay.user32.IsWindowVisible(hwnd))
                    left, top, right, bottom = self.rect(hwnd)
                    self.assertGreater(right - left, 100)          # not the 1 x 1 pixel
                    self.assertGreaterEqual(left, self.OFF[0])
                    self.assertLessEqual(right, self.OFF[2])
                    self.assertLessEqual(bottom, self.OFF[3])
                    self.assertGreater(top, self.OFF[3] - 200)      # at the bottom
                    done = ov.hide()
                    self.run_tk(ov, 0.8)
                    self.assertTrue(done.is_set())
                    self.assertFalse(overlay.user32.IsWindowVisible(hwnd))
            finally:
                ov.root.destroy()

    def test_screen_number_badges_really_show(self):
        ov = overlay.Overlay({overlay.CAPTURE_KEY: False})
        try:
            ov.identify([{"handle": None, "rect": self.OFF, "number": 2, "name": "middle"}],
                        seconds=0.5)
            self.run_tk(ov, 0.2)
            self.assertEqual(len(ov._badges), 1)
            hwnd = overlay.user32.GetParent(ov._badges[0].winfo_id())
            self.assertTrue(overlay.user32.IsWindowVisible(hwnd))
            left, top, right, bottom = self.rect(hwnd)
            self.assertGreater(right - left, 50)
            self.assertTrue(self.OFF[0] < left < right < self.OFF[2])
            self.run_tk(ov, 0.6)
            self.assertEqual(ov._badges, [])                       # cleared after `seconds`
        finally:
            ov.root.destroy()

    def test_the_old_order_is_what_broke_it(self):
        # Made layered while showing, then hidden: Windows refuses to draw (error 87).
        # The reset in update_layered recovers even then.
        import tkinter as tk

        from PIL import Image
        root = tk.Tk()
        root.withdraw()
        root.overrideredirect(True)
        root.geometry(f"1x1+{self.OFF[0]}+{self.OFF[1]}")
        root.deiconify()
        root.update_idletasks()
        try:
            hwnd = overlay.user32.GetParent(root.winfo_id())
            style = overlay.user32.GetWindowLongW(hwnd, overlay.GWL_EXSTYLE)
            overlay.user32.SetWindowLongW(hwnd, overlay.GWL_EXSTYLE, style | overlay.WS_EX_LAYERED)
            overlay.user32.ShowWindow(hwnd, overlay.SW_HIDE)
            img = Image.new("RGBA", (40, 20), (200, 200, 220, 180))
            overlay.last_error = 0
            self.assertTrue(overlay.update_layered(hwnd, img, self.OFF[0], self.OFF[1]))
            self.assertEqual(overlay.last_error, 87)       # the first try was refused
        finally:
            root.destroy()

    def test_capture_returns_pixels(self):
        from jarvis import eyes
        a = eyes.capture((0, 0, 4, 4))
        self.assertEqual(a.shape, (4, 4, 3))


class PollTest(unittest.TestCase):
    """One bad update must not freeze the box (25 Dec 2026): the next look is always booked."""

    def test_the_updates_after_a_bad_one_still_run(self):
        import queue
        ov = overlay.Overlay.__new__(overlay.Overlay)
        ov._q, booked, done = queue.Queue(), [], []
        ov.root = mock.Mock(after=lambda ms, fn: booked.append(fn))
        ov._do_level = mock.Mock(side_effect=ValueError("bad"))
        ov._do_hide = lambda ev: done.append(ev)
        for item in (("level", (1,)), ("level", (1,)), ("hide", ("e",))):
            ov._q.put(item)
        with self.assertLogs("jarvis", "ERROR") as logs:
            ov._poll()
            for _ in range(3):
                booked.pop()()
        self.assertEqual(done, ["e"])
        self.assertEqual(len(booked), 1)                 # and it goes on
        self.assertEqual(len(logs.records), 1)           # the same failure: one line


if __name__ == "__main__":
    unittest.main()
