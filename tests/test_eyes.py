"""Jarvis's eyes, offline: a fake screen, a fake mouse, a fake Claude. Nothing here may
touch the owner's real mouse, keyboard or windows (eyes.user32 is always a mock)."""
import struct
import unittest
import zlib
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


class EyesTest(unittest.TestCase):
    def setUp(self):
        self.u = mock.Mock()
        self.u.GetForegroundWindow.return_value = HWND
        patches = [
            mock.patch.object(eyes, "user32", self.u),
            mock.patch.object(eyes, "window_rect", return_value=(100, 50, 2020, 1130)),
            mock.patch.object(eyes, "capture",
                              return_value=np.zeros((1080, 1920, 3), np.uint8)),
        ]
        for p in patches:
            p.start()
            self.addCleanup(p.stop)

    def test_crop(self):
        img = np.arange(5 * 8 * 3, dtype=np.uint8).reshape(5, 8, 3)
        part = eyes.crop(img, (100, 50), (102, 51, 105, 53))
        self.assertEqual(part.shape, (2, 3, 3))
        self.assertTrue((part == img[1:3, 2:5]).all())
        self.assertIsNone(eyes.crop(img, (100, 50), (0, 0, 10, 10)))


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
    """A results page that can't be read: the eyes find the title, as the last way."""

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
