"""jarvis.pace: the wait before an action and the least time the box stays up. Pure
functions: no clock, no windows."""
import unittest

from jarvis import pace


class TimingTest(unittest.TestCase):
    def test_one_word_undo_acts_at_once(self):
        for tool, args in [("media", {"action": "pause"}), ("media", {"action": "play"}),
                           ("app_control", {"app": "youtube", "action": "full_screen"}),
                           ("window", {"action": "move", "monitor": 2}),
                           ("volume", {"direction": "up"}), ("theme", {"name": "sui"})]:
            with self.subTest(tool=tool):
                before, linger = pace.timing(tool, args)
                self.assertEqual(before, 0.0)
                self.assertGreater(linger, 0.0)

    def test_the_primary_screen_changes_at_once(self):
        self.assertEqual(pace.timing("primary_monitor", {"screen": 3})[0], 0.0)
        self.assertEqual(pace.timing("primary_monitor", {}, {"unsure": True})[0], 0.9)

    def test_openers_decided_on_this_pc_do_not_wait(self):
        self.assertEqual(pace.local_now("open_app", pace.START_S, "rule"), 0.0)
        self.assertEqual(pace.local_now("open_app", pace.START_S, "habit"), 0.0)
        for tool, before, source in [("open_app", pace.START_S, "model"),
                                     ("open_app", pace.START_S, None),
                                     ("open_app", 0.9, "rule"),       # an unsure wake
                                     ("type_text", pace.START_S, "rule"),
                                     ("phone_scene", pace.START_S, "rule")]:
            self.assertEqual(pace.local_now(tool, before, source), before, (tool, source))

    def test_starting_something_waits_a_little(self):
        before, linger = pace.timing("youtube_play", {"query": "x"})
        self.assertEqual(before, pace.START_S)
        self.assertGreater(linger, 0.0)
        self.assertEqual(pace.timing("spotify_play", {"query": "x"}, base=0.2)[0], 0.2)

    def test_the_same_move_by_claudes_list_waits_as_little(self):
        # 2026-12-25: "window" moved a window at once, "window_ctl" after 0.9 s.
        for tool, ops in (("window_ctl", ("focus", "minimize", "maximize", "restore", "move")),
                          ("browser", ("switch", "full_screen"))):
            for op in ops:
                self.assertEqual(pace.timing(tool, {"op": op}, base=0.9)[0], 0.0, (tool, op))
        for tool, op in (("window_ctl", "close"), ("window_ctl", None), ("browser", "close"),
                         ("browser", "navigate"), ("browser", "reload"), ("keys", "focus"),
                         ("browser", "back"), ("browser", "forward")):
            self.assertEqual(pace.timing(tool, {"op": op}, base=0.9), (0.9, 0.0), (tool, op))
        self.assertEqual(pace.timing("window_ctl", {"op": "move"}, {"unsure": True}, base=0.9),
                         (0.9, 0.0))
        self.assertEqual(pace.timing("pick_song", {"n": 1}, base=0.9)[0], pace.START_S)

    def test_heavier_things_keep_the_full_wait(self):
        for tool, args in [("screen_task", {"goal": "x"}), ("audio_output", {"device": "x"}),
                           ("wifi_connect", {"network": "x"}), ("dictate", {}),
                           ("app_control", {"app": "brave", "action": "other",
                                            "keys": "ctrl+w"}), ("unknown_tool", {})]:
            with self.subTest(tool=tool):
                self.assertEqual(pace.timing(tool, args, base=0.9), (0.9, 0.0))
        self.assertEqual(pace.timing("app_control", {"app": "brave", "action": "other",
                                                     "keys": "ctrl+t"}, base=0.9)[0], 0.0)

    def test_unsure_wake_keeps_the_full_wait(self):
        self.assertEqual(pace.timing("media", {"action": "pause"}, {"unsure": True}),
                         (0.9, 0.0))

    def test_control_mode_acts_at_once(self):
        # Design note: "It is supposed to do things extremely fast."
        for tool in ("open_app", "clock", "confirmed", "video"):
            self.assertEqual(pace.timing(tool, {}, {"control": []})[0], 0.0, tool)
        for tool in ("screen_task", "wifi_connect", "audio_output", "dictate", "type_text"):
            self.assertEqual(pace.timing(tool, {}, {"control": []}), pace.timing(tool, {}), tool)
        self.assertEqual(pace.timing("clock", {}, {"control": [], "unsure": True}), (0.9, 0.0))

    def test_steps_take_the_longest(self):
        steps = [{"tool": "window", "args": {"action": "move"}},
                 {"tool": "video", "args": {"query": "x"}}]
        self.assertEqual(pace.for_steps(steps), (pace.START_S, pace.LINGER_S))
        self.assertEqual(pace.for_steps([]), (0.9, 0.0))
        self.assertEqual(pace.for_steps(steps + [{"tool": "screen_task"}])[0], 0.9)

    def test_zero_hold_means_no_waits(self):
        for tool, args in [("media", {"action": "pause"}), ("youtube_play", {"query": "x"}),
                           ("screen_task", {"goal": "x"})]:
            self.assertEqual(pace.timing(tool, args, base=0.0), (0.0, 0.0))
        self.assertEqual(pace.for_steps([{"tool": "window", "args": {}}], base=0), (0.0, 0.0))

    def test_linger_left(self):
        self.assertAlmostEqual(pace.linger_left(10.0, 10.2, 0.7), 0.5)
        self.assertEqual(pace.linger_left(10.0, 12.0, 0.7), 0.0)


if __name__ == "__main__":
    unittest.main()
