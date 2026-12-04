"""Rule 82 (Telegram: move a window to a screen in one tap) and rule 83 (the "..." pills
on the other screens while the box is up), design note. Fakes only: made-up
windows, a fake window layer for the pills, the fake Telegram link. No real window,
screen or network is touched."""
from __future__ import annotations

import types
import unittest
from unittest import mock

import numpy as np

from jarvis import island, overlay, telegram_link as tg, tg_buttons as tb
from test_tg_buttons import Base, decided
from test_tg_wiring import FakeButtons, WiringBase


def win(app, screen=None):
    return types.SimpleNamespace(app=app, screen=screen, minimized=False)


class MovePanelTest(Base):
    def test_a_row_per_app_and_a_button_per_other_screen(self):
        text, kb = tb.move_panel([win("Spotify", 1), win("Brave", 2), win("Spotify", 3),
                                  win("Notepad", 1), win("VLC")], screens=3)
        rows = kb["inline_keyboard"]
        labels = [[b["text"] for b in r] for r in rows]
        self.assertEqual(labels, [["Spotify to 2", "Spotify to 3"],
                                  ["Brave to 1", "Brave to 3"],
                                  ["VLC to 1", "VLC to 2", "VLC to 3"]])
        self.assertEqual(text, "Move a window. Tap where it goes.\n"
                               "Spotify: screen 1\nBrave: screen 2\nVLC")
        for r in rows:
            for b in r:
                said = tb.resolve(b["callback_data"])
                app, n = b["text"].rsplit(" to ", 1)
                self.assertEqual(said, f"move {app} to screen {n}")
                self.assertEqual(tuple(decided(said)),
                                 ("window", {"action": "move", "app": app, "monitor": int(n)}))

    def test_telegram_and_unknown_apps_are_left_out(self):
        text, kb = tb.move_panel([win("Telegram", 1), win("Notepad", 2)], screens=3)
        self.assertEqual((text, kb), ("No window I can move is open.", None))

    def test_no_windows_or_a_failed_read(self):
        with mock.patch.object(tb, "_open_windows", side_effect=OSError("no")):
            self.assertIsNone(tb.move_panel(screens=3)[1])
        with mock.patch.object(tb, "_open_windows", return_value=[win("Spotify", 2)]), \
                mock.patch.object(tb, "_screen_count", return_value=2):
            _, kb = tb.move_panel()
        self.assertEqual([b["text"] for b in kb["inline_keyboard"][0]], ["Spotify to 1"])

    def test_at_most_eight_rows(self):
        apps = ["Spotify", "Brave", "VLC", "Claude", "ChatGPT", "Gmail", "YouTube",
                "Netflix", "Prime Video", "JioHotstar"]
        _, kb = tb.move_panel([win(a, 1) for a in apps], screens=3)
        self.assertEqual(len(kb["inline_keyboard"]), tb.MOVE_ROWS)


class MoveButtons(FakeButtons):
    def __init__(self):
        super().__init__()
        self.known["b:mv"] = "/move"
        self.panels = 0

    def move_panel(self):
        self.panels += 1
        return "Move a window. Tap where it goes.", {"inline_keyboard": [[
            {"text": "Spotify to 2", "callback_data": "b:s2"}]]}


class MoveWiringTest(WiringBase):
    def setUp(self):
        super().setUp()
        self.b = MoveButtons()
        self.pb.stop()
        self.pb = mock.patch.object(tg, "_buttons", return_value=self.b)
        self.pb.start()

    def check_panel(self):
        (chat, text), = self.drained()
        self.assertEqual(chat, 777)
        self.assertTrue(text.startswith("Move a window"))
        self.assertEqual(text.markup["inline_keyboard"][0][0]["text"], "Spotify to 2")
        self.assertEqual(self.hooks.commands, [])          # nothing ran on the PC
        self.assertEqual(self.b.panels, 1)

    def test_slash_move(self):
        tg.handle(self.msg("/move"))
        self.check_panel()

    def test_the_keyboard_button(self):
        tg.handle(self.msg("Move a window"))
        self.check_panel()

    def test_the_remote_button(self):
        tg.handle(self.tap("b:mv"))
        self.assertEqual(tg._st["side"][-1][0], "answerCallbackQuery")
        self.check_panel()

    def test_help_and_menu_name_it(self):
        self.assertIn("/move", tg.HELP)


class DotsPillTest(unittest.TestCase):
    def test_size_scales(self):
        self.assertEqual(island.dots_pill(1.0).size, (island.DOTS_W, island.DOTS_H))
        self.assertEqual(island.dots_pill(1.5).size,
                         (round(island.DOTS_W * 1.5), round(island.DOTS_H * 1.5)))

    def test_both_themes_and_the_dots_move(self):
        for theme in ("glass", "sui"):
            a = np.asarray(island.dots_pill(1.0, theme, 0.0))
            b = np.asarray(island.dots_pill(1.0, theme, 0.3))
            self.assertGreater(a[..., 3].max(), 200, theme)
            self.assertFalse(np.array_equal(a, b), theme)

    def test_opacity(self):
        self.assertEqual(np.asarray(island.dots_pill(1.0, "glass", 0, 0.0))[..., 3].max(), 0)
        full = np.asarray(island.dots_pill(1.0, "glass", 0, 1.0))[..., 3].max()
        half = np.asarray(island.dots_pill(1.0, "glass", 0, 0.5))[..., 3].max()
        self.assertLess(half, full)


class FakeWorld:
    def __init__(self, monitors):
        self.mons = monitors          # handle -> ((l, t, r, b), scale)
        self.made, self.drawn, self.shown, self.hidden, self.caps = 0, [], [], [], []

    def monitors(self):
        return list(self.mons)

    def area(self, h):
        return self.mons[h]

    def new_window(self):
        self.made += 1
        return 100 + self.made

    def capture(self, hwnd, excluded):
        self.caps.append((hwnd, excluded))

    def draw(self, hwnd, img, x, y):
        self.drawn.append((hwnd, img.size, x, y))
        return True

    def show(self, hwnd):
        self.shown.append(hwnd)

    def hide(self, hwnd):
        self.hidden.append(hwnd)


SCREENS = {1: ((0, 0, 1920, 1040), 1.0), 2: ((1920, 0, 4480, 1400), 1.25),
           3: ((-1920, 0, 0, 1040), 1.0)}


class OtherScreensTest(unittest.TestCase):
    def test_a_pill_on_every_other_screen(self):
        w = FakeWorld(SCREENS)
        d = overlay.OtherScreens(w)
        self.assertEqual(d.open(2, "glass"), 2)
        self.assertEqual(w.caps, [(101, True), (102, True)])
        d.tick(0.0, 1.0)
        (h1, s1, x1, y1), (h3, s3, x3, y3) = w.drawn
        self.assertEqual((h1, h3), (101, 102))
        self.assertEqual(x1, (1920 - s1[0]) // 2)                 # centred on screen 1
        self.assertEqual(x3, -1920 + (1920 - s3[0]) // 2)
        self.assertEqual(y1, 1040 - (int(28 * 0.6) + 10) - s1[1])  # at the bottom
        self.assertEqual(w.shown, [101, 102])

    def test_top_position(self):
        w = FakeWorld(SCREENS)
        d = overlay.OtherScreens(w)
        d.open(1, "sui", position="top", excluded=False)
        d.tick(0.0, 1.0)
        gap = lambda s: int(28 * 0.6 * s) + round(10 * s)
        self.assertEqual([y for *_, y in w.drawn], [0 + gap(1.25), 0 + gap(1.0)])
        self.assertEqual({c[1] for c in w.caps}, {False})

    def test_redraws_only_on_a_new_frame_and_shows_once(self):
        w = FakeWorld(SCREENS)
        d = overlay.OtherScreens(w)
        d.open(1, "glass")
        d.tick(0.00, 1.0)
        d.tick(0.01, 1.0)                                         # same frame
        self.assertEqual(len(w.drawn), 2)
        d.tick(0.20, 1.0)
        d.tick(0.20, 0.5)                                         # fading
        self.assertEqual(len(w.drawn), 6)
        self.assertEqual(w.shown, [101, 102])

    def test_close_hides_and_windows_are_reused(self):
        w = FakeWorld(SCREENS)
        d = overlay.OtherScreens(w)
        d.open(1, "glass")
        d.tick(0.0, 1.0)
        d.close()
        self.assertEqual(sorted(w.hidden), [101, 102])
        d.open(3, "glass")
        self.assertEqual(w.made, 2)                               # no new windows
        d.close()                                                 # never shown: no hide
        self.assertEqual(len(w.hidden), 2)

    def test_one_screen_means_no_pills(self):
        w = FakeWorld({1: SCREENS[1]})
        d = overlay.OtherScreens(w)
        self.assertEqual(d.open(1, "glass"), 0)
        d.tick(0.0, 1.0)
        self.assertEqual((w.made, w.drawn, w.shown), (0, [], []))

    def test_off_unless_the_config_says_so(self):
        ov = types.SimpleNamespace(cfg={}, _dots=None)
        with mock.patch.object(overlay, "OtherScreens", side_effect=AssertionError("drawn")):
            overlay.Overlay._dots_open(ov)
        self.assertIsNone(ov._dots)


if __name__ == "__main__":
    unittest.main()
