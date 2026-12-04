"""A YouTube video Jarvis starts goes full screen, like Netflix (design note).
The browser side is faked (browser.youtube_full_screen, video_tabs, switch_and_play,
pick_on_page): no real window, tab or key."""
import unittest
from unittest import mock

from jarvis import browser, tools

ON = {"general": {"youtube_full_screen": True}}
HIT = {"title": "SIDEMEN MURDER MYSTERY DINNER", "tab": None, "win": None}


def make(cfg):
    t = tools.Tools.__new__(tools.Tools)
    t.cfg = cfg
    return t


class Fakes:
    def __init__(self, full_note=None, hits=(HIT,)):
        self.full_calls = 0
        self.full_note = full_note
        self.hits = list(hits)

    def full(self):
        self.full_calls += 1
        return self.full_note

    def __enter__(self):
        self.ps = [mock.patch.object(browser, "youtube_full_screen", side_effect=self.full,
                                     create=True),
                   mock.patch.object(browser, "video_tabs", side_effect=lambda *a, **k: self.hits),
                   mock.patch.object(browser, "pick_tab", side_effect=lambda h: h[0] if h else None),
                   mock.patch.object(browser, "switch_and_play", return_value=None),
                   mock.patch.object(browser, "pick_on_page", return_value=None),
                   mock.patch.object(browser, "front_page", return_value=None)]
        for p in self.ps:
            p.start()
        return self

    def __exit__(self, *a):
        for p in reversed(self.ps):
            p.stop()


class YouTubeFullScreenTest(unittest.TestCase):
    def test_an_open_video_played_goes_full_screen(self):
        with Fakes() as f:
            out = make(ON)._video("sidemen").run()
        self.assertIsNone(out)
        self.assertEqual(f.full_calls, 1)

    def test_a_found_video_goes_full_screen(self):
        t = make(ON)
        with Fakes(hits=()) as f, \
                mock.patch.object(tools, "_first_youtube_video", return_value=("abc", "T")), \
                mock.patch.object(tools.Tools, "_browse_how", return_value="opened",
                                  create=True):
            out = t._youtube_search_play("think school").run()
        self.assertIsNone(out)
        self.assertEqual(f.full_calls, 1)

    def test_switched_to_its_tab_still_goes_full_screen(self):
        t = make(ON)
        with Fakes(hits=(), full_note="The video is playing, but I couldn't make it full "
                                      "screen.") as f, \
                mock.patch.object(tools, "_first_youtube_video", return_value=("abc", "T")), \
                mock.patch.object(tools.Tools, "_browse_how", return_value="switched",
                                  create=True):
            out = t._youtube_search_play("think school").run()
        self.assertEqual(f.full_calls, 1)
        self.assertIn(tools.SWITCHED_NOTE, out)
        self.assertIn("couldn't make it full screen", out)

    def test_nothing_found_means_no_full_screen(self):
        t = make(ON)
        with Fakes(hits=()) as f, \
                mock.patch.object(tools, "_first_youtube_video", return_value=None), \
                mock.patch.object(tools, "_note_list"), \
                mock.patch.object(tools.Tools, "_browse", create=True):
            out = t._youtube_search_play("zzqx").run()
        self.assertIsInstance(out, tools.Failed)
        self.assertEqual(f.full_calls, 0)

    def test_the_nth_open_tab_goes_full_screen(self):
        with Fakes() as f:
            out = make(ON)._pick_video(1, tabs=True).run()
        self.assertIsNone(out)
        self.assertEqual(f.full_calls, 1)

    def test_a_failed_pick_isnt_made_full_screen(self):
        with Fakes() as f, mock.patch.object(browser, "pick_on_page",
                                             return_value="There's no second video there."), \
                mock.patch.object(browser, "tab_named", return_value=HIT), \
                mock.patch.object(tools.Tools, "_need_eyes", create=True):
            out = make(ON)._pick_video(2, tab="sidemen").run()
        self.assertIsNotNone(out)
        self.assertEqual(f.full_calls, 0)

    def test_off_in_settings_or_missing(self):
        for cfg in ({"general": {}}, {"general": {"youtube_full_screen": True,
                                                  "video_full_screen": False}}, {}):
            with Fakes() as f:
                make(cfg)._video("sidemen").run()
            self.assertEqual(f.full_calls, 0, cfg)


if __name__ == "__main__":
    unittest.main()
