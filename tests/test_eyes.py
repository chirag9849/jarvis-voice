"""Jarvis's eyes, offline: a fake screen, a fake mouse, a fake Claude. Nothing here may
touch the owner's real mouse, keyboard or windows (eyes.user32 is always a mock)."""
import struct
import threading
import unittest
import zlib
from types import SimpleNamespace
from unittest import mock

import numpy as np

import tempfile
from pathlib import Path

from jarvis import browser, credit, eyes, netflix_flow, tools

HWND = 4242
# A Netflix that starts goes full screen with the real Brave's "f" key: never in tests.
_NO_FULL_SCREEN = mock.patch.object(browser, "netflix_full_screen", return_value=None)
# The click on Netflix's player (netflix_flow, 2026-11-21) moves the real mouse, and its
# look first starts a Windows OCR helper.
_NO_CLICK = mock.patch.object(netflix_flow.Desktop, "click_play", return_value=False)
_NO_OCR = mock.patch.object(netflix_flow.Desktop, "warm")
# Its tab check reads his real Brave tabs (2026-11-21): never in tests.
_NO_TABS = mock.patch.object(netflix_flow.Desktop, "site_sounding", return_value=False)
# Fake Claude calls must never come off the owner's real credit count.
_TMP = tempfile.TemporaryDirectory()
_CREDIT = mock.patch.object(credit, "FILE", Path(_TMP.name) / "credit.json")
# A fixed action that "couldn't" tries the screen agent: its real window lookup and a
# real ScreenTask must never run here (review 2026-11-18).
_NO_SCREEN = mock.patch.object(tools.Tools, "_run_screen",
                               return_value="(the screen agent, faked in tests)")


def setUpModule():
    _NO_FULL_SCREEN.start()
    _CREDIT.start()
    _NO_SCREEN.start()
    _NO_CLICK.start()
    _NO_OCR.start()
    _NO_TABS.start()


def tearDownModule():
    _NO_FULL_SCREEN.stop()
    _CREDIT.stop()
    _NO_SCREEN.stop()
    _NO_CLICK.stop()
    _NO_OCR.stop()
    _NO_TABS.stop()


def block(kind, **kw):
    b = SimpleNamespace(type=kind, **kw)
    b.model_dump = lambda exclude_none=True: {k: v for k, v in vars(b).items()
                                              if k != "model_dump"}
    return b


def click(x, y, i=1):
    return block("tool_use", id=f"t{i}", name="left_click", toolset_name="computer",
                 input={"coordinate": [x, y]})


class FakeClient:
    """Answers with the next list of blocks each turn; remembers what it was sent."""
    def __init__(self, turns):
        self.turns = list(turns)
        self.sent = []
        self.messages = self

    def create(self, **req):
        self.sent.append(req)
        blocks = self.turns.pop(0)
        return SimpleNamespace(content=blocks, stop_reason="end_turn", usage=SimpleNamespace(
            input_tokens=1000, output_tokens=50, cache_read_input_tokens=0,
            cache_creation_input_tokens=0))


class EyesTest(unittest.TestCase):
    def setUp(self):
        self.u = mock.Mock()
        self.u.GetForegroundWindow.return_value = HWND
        self.clicks = []
        patches = [
            mock.patch.object(eyes, "user32", self.u),
            mock.patch.object(eyes, "window_rect", return_value=(100, 50, 2020, 1130)),
            mock.patch.object(eyes, "capture",
                              return_value=np.zeros((1080, 1920, 3), np.uint8)),
            mock.patch.object(eyes, "_click",
                              side_effect=lambda x, y, double=False: self.clicks.append((x, y))),
            mock.patch.object(eyes.time, "sleep"),
        ]
        for p in patches:
            p.start()
            self.addCleanup(p.stop)

    def run_eyes(self, turns, page_ok=None, cancel=None):
        client = FakeClient(turns)
        e = eyes.Eyes(client, "claude-haiku-5-5", cancel=cancel)
        return e.run("play Dark", HWND, page_ok=page_ok), client

    def test_only_safe_members_are_on(self):
        cfg = eyes.Eyes(None, "m").tools()[0]["configs"]
        on = {m for m, c in cfg.items() if c["enabled"]}
        self.assertEqual(on, eyes.ALLOWED)
        self.assertNotIn("type", on)
        self.assertNotIn("left_click_drag", on)
        self.assertEqual(set(cfg), set(eyes.MEMBERS))

    def test_click_then_done(self):
        res, client = self.run_eyes([[click(640, 360)], [block("text", text="It's playing.\nDONE")]])
        self.assertTrue(res.ok)
        self.assertEqual(res.said, "DONE")
        # 1280-wide screenshot of a 1920-wide window: coordinates scale back up.
        self.assertEqual(self.clicks, [(100 + 960, 50 + 540)])
        # The result after acting carries a fresh screenshot.
        results = client.sent[1]["messages"][-1]["content"]
        self.assertEqual(results[0]["toolset_name"], "computer")
        self.assertEqual(results[0]["content"][1]["type"], "image")
        self.u.SetCursorPos.assert_called()           # cursor put back at the end

    def test_a_window_that_moved_is_not_clicked_where_it_was(self):
        # Seen at one place, then moved while Claude was thinking.
        seen = [(100, 50, 2020, 1130)]
        look = block("tool_use", id="s", name="screenshot", toolset_name="computer", input={})
        turns = [[click(640, 360)], [look], [click(640, 360)], [block("text", text="**DONE:**")]]
        client = FakeClient(turns)
        create = client.create

        def moving(**req):
            if len(client.sent) == 0:
                seen[0] = (500, 50, 2420, 1130)
            return create(**req)
        client.create = moving
        with mock.patch.object(eyes, "window_rect", side_effect=lambda hwnd: seen[0]):
            res = eyes.Eyes(client, "claude-haiku-5-5").run("play Dark", HWND)
        self.assertTrue(client.sent[1]["messages"][2]["content"][0]["is_error"])
        self.assertEqual(self.clicks, [(500 + 960, 50 + 540)])       # from the new picture only
        self.assertEqual(res.said, "DONE")

    def test_a_cut_off_answer_is_not_acted_on(self):
        client = FakeClient([[click(640, 360)]])
        create = client.create

        def cut(**req):
            r = create(**req)
            r.stop_reason = "max_tokens"
            return r
        client.create = cut
        res = eyes.Eyes(client, "claude-haiku-5-5").run("play Dark", HWND)
        self.assertFalse(res.ok)
        self.assertEqual(self.clicks, [])

    def test_enter_and_typing_are_refused(self):
        key = block("tool_use", id="k", name="key", toolset_name="computer",
                    input={"text": "Return"})
        typed = block("tool_use", id="y", name="type", toolset_name="computer",
                      input={"text": "hello"})
        res, client = self.run_eyes([[key], [typed], [block("text", text="STUCK")]])
        self.assertFalse(res.ok)
        self.u.keybd_event.assert_not_called()
        for turn in (1, 2):
            r = client.sent[turn]["messages"][-1]["content"][0]
            self.assertTrue(r["is_error"])

    def test_safe_key_is_pressed(self):
        esc = block("tool_use", id="k", name="key", toolset_name="computer",
                    input={"text": "Escape"})
        self.run_eyes([[esc], [block("text", text="DONE")]])
        self.assertEqual(self.u.keybd_event.call_args_list[0].args[0], 0x1B)

    def test_a_point_outside_the_window_is_refused(self):
        res, _ = self.run_eyes([[click(5000, 10)], [block("text", text="STUCK")]])
        self.assertEqual(self.clicks, [])

    def test_after_a_failure_the_rest_of_the_turn_is_skipped(self):
        res, client = self.run_eyes([[click(5000, 10, 1), click(10, 10, 2)],
                                     [block("text", text="STUCK")]])
        self.assertEqual(self.clicks, [])
        results = client.sent[1]["messages"][-1]["content"]
        self.assertIn("Not executed", results[1]["content"])

    def test_owner_switching_windows_stops_it(self):
        self.u.GetForegroundWindow.return_value = 999
        res, _ = self.run_eyes([[click(10, 10)]])
        self.assertFalse(res.ok)
        self.assertIn("another window", res.stopped)
        self.assertEqual(self.clicks, [])

    def test_leaving_the_allowed_pages_stops_it(self):
        res, _ = self.run_eyes([[click(10, 10)]], page_ok=lambda h: False)
        self.assertIn("page", res.stopped)
        self.assertEqual(self.clicks, [])

    def test_stop_word_stops_it(self):
        cancel = threading.Event()
        cancel.set()
        res, _ = self.run_eyes([[click(10, 10)]], cancel=cancel)
        self.assertIn("stop word", res.stopped)

    def test_turn_limit(self):
        res, _ = self.run_eyes([[click(10, 10, i)] for i in range(8)])
        self.assertFalse(res.ok)
        self.assertEqual(res.stopped, "too many steps")

    def test_after_act_can_end_the_job_once_its_goal_shows(self):
        # 2026-11-27: Netflix's details opened, then the eyes scrolled for 12 s+.
        class Watch:
            calls = 0

            def __call__(self, hwnd):
                return True

            def after_act(self, hwnd):
                Watch.calls += 1
                raise eyes.Reached("the details of 70281312 opened")
        res, client = self.run_eyes([[click(640, 360)], [click(10, 10, 2)]], page_ok=Watch())
        self.assertEqual(res.said, "REACHED")
        self.assertIn("70281312", res.reached)
        self.assertFalse(res.ok)
        self.assertEqual(len(client.sent), 1)                 # no second paid turn
        self.assertEqual(len(self.clicks), 1)
        self.assertEqual(Watch.calls, 1)

    def test_a_page_ok_deadline_stops_it(self):
        class Late:
            deadline = 0.0                                  # long past

            def __call__(self, hwnd):
                return True
        res, client = self.run_eyes([[click(10, 10)]], page_ok=Late())
        self.assertEqual(res.stopped, "took too long")
        self.assertEqual(client.sent, [])                   # not even one paid turn
        self.assertEqual(self.clicks, [])

    def test_a_mocks_made_up_extras_are_ignored(self):
        ok = mock.Mock(return_value=True)
        res, _ = self.run_eyes([[click(640, 360)], [block("text", text="DONE")]], page_ok=ok)
        self.assertTrue(res.ok)
        ok.after_act.assert_not_called()

    def test_crop(self):
        img = np.arange(5 * 8 * 3, dtype=np.uint8).reshape(5, 8, 3)
        part = eyes.crop(img, (100, 50), (102, 51, 105, 53))
        self.assertEqual(part.shape, (2, 3, 3))
        self.assertTrue((part == img[1:3, 2:5]).all())
        self.assertIsNone(eyes.crop(img, (100, 50), (0, 0, 10, 10)))

    def test_profile_and_not_found_words(self):
        for word in ("PROFILE", "NOT_FOUND"):
            res, _ = self.run_eyes([[block("text", text=f"Netflix asks who's watching.\n{word}")]])
            self.assertEqual(res.said, word)
            self.assertFalse(res.ok)


class ImageTest(unittest.TestCase):
    def test_png_round_trip(self):
        rng = np.random.default_rng(1)
        img = rng.integers(0, 256, (37, 53, 3), dtype=np.uint8)
        data = eyes.png_bytes(img)
        self.assertEqual(data[:8], b"\x89PNG\r\n\x1a\n")
        w, h = struct.unpack(">II", data[16:24])
        self.assertEqual((w, h), (53, 37))
        i = data.index(b"IDAT")
        n = struct.unpack(">I", data[i - 4:i])[0]
        raw = np.frombuffer(zlib.decompress(data[i + 4:i + 4 + n]), np.uint8).reshape(37, 1 + 53 * 3)
        self.assertTrue((raw[:, 0] == 2).all())                    # "Up" filter
        rows = np.cumsum(raw[:, 1:].astype(np.int64), axis=0) % 256  # undo it
        self.assertTrue((rows.astype(np.uint8).reshape(37, 53, 3) == img).all())

    def test_downscale(self):
        img = np.full((1080, 1920, 3), 200, np.uint8)
        small, scale = eyes.downscale(img)
        self.assertEqual(small.shape, (720, 1280, 3))
        self.assertAlmostEqual(scale, 1280 / 1920)
        self.assertTrue((small == 200).all())
        same, s = eyes.downscale(np.zeros((500, 800, 3), np.uint8))
        self.assertEqual((same.shape, s), ((500, 800, 3), 1.0))


class NetflixWithEyesTest(unittest.TestCase):
    def test_without_eyes_it_just_opens_the_search(self):
        t = tools.Tools.__new__(tools.Tools)
        t.memory = SimpleNamespace(show=lambda title: None)
        with mock.patch.object(eyes, "_eyes", None), \
                mock.patch.object(tools.Tools, "_browse") as browse:
            t.plan("netflix_open", {"title": "Dark"}).run()
        self.assertIn("search?q=Dark", browse.call_args.args[0])

    def test_with_eyes_it_finds_and_plays(self):
        from jarvis import browser
        t = tools.Tools.__new__(tools.Tools)
        t.memory = SimpleNamespace(show=lambda title: None)
        fake = mock.Mock()
        fake.run.return_value = eyes.Result(ok=True, said="DONE", steps=2)
        fake.cost_usd.return_value = 0.002
        with mock.patch.object(eyes, "_eyes", fake), \
                mock.patch.object(tools.Tools, "_browse"), \
                mock.patch.object(tools.time, "sleep"), \
                mock.patch.object(browser, "netflix_window", return_value=HWND), \
                mock.patch.object(browser, "netflix_playing", return_value=True):
            out = t.plan("netflix_open", {"title": "Dark"}).run()
        self.assertIsNone(out)
        job, hwnd = fake.run.call_args.args
        self.assertIn('"Dark"', job)
        self.assertEqual(hwnd, HWND)

    def test_outcomes_become_plain_messages(self):
        from jarvis import browser
        t = tools.Tools.__new__(tools.Tools)
        t.memory = SimpleNamespace(show=lambda title: None)
        for res, want in ((eyes.Result(ok=False, said="PROFILE"), "who's watching"),
                          (eyes.Result(ok=False, said="NOT_FOUND"), "couldn't find"),
                          (eyes.Result(ok=False, stopped="took too long"), "results are open")):
            fake = mock.Mock()
            fake.run.return_value = res
            fake.cost_usd.return_value = 0.0
            with mock.patch.object(eyes, "_eyes", fake), \
                    mock.patch.object(tools.Tools, "_browse"), \
                    mock.patch.object(tools.time, "sleep"), \
                    mock.patch.object(browser, "netflix_window", return_value=HWND), \
                    mock.patch.object(browser, "netflix_playing", return_value=False):
                out = t.plan("netflix_open", {"title": "Dark"}).run()
            self.assertIn(want, getattr(out, "text", out))   # a Question past 12 s

    def test_page_rules(self):
        from jarvis import browser
        ok = lambda url: bool(browser._NETFLIX_OK.match(url)) and not \
            browser._NETFLIX_NEVER.search(url.split("?")[0])   # noqa: E731
        for url in ("netflix.com/search?q=Planet+Earth", "www.netflix.com/browse",
                    "netflix.com/title/80057281", "netflix.com/watch/8007?trackId=1"):
            self.assertTrue(ok(url), url)
        for url in ("netflix.com/YourAccount", "netflix.com/SignOut", "netflix.com/ManageProfiles",
                    "google.com/search?q=netflix.com/browse", "netflix.com.evil.com/browse"):
            self.assertFalse(ok(url), url)


if __name__ == "__main__":
    unittest.main()
