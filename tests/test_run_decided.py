"""app.Jarvis._run_decided for several steps (Telegram, routines): 2026-11-21 21:20 a
Telegram "Play the last tab which is prime video" became Claude's steps
[{"tool": "app_control", ...}, {"tool": "media", ...}] and failed with a KeyError,
because each dict was unpacked as (name, args). Fakes only."""
import unittest
from types import SimpleNamespace

from jarvis import app


class Plan(SimpleNamespace):
    def __init__(self, result):
        super().__init__(ask=None, shutdown=False, prefetch=None, run=lambda: result)


def make():
    j = app.Jarvis.__new__(app.Jarvis)
    ran = []

    def plan_for(name, args):
        ran.append((name, args))
        return Plan(f"did {name}")
    j._plan_for = plan_for
    return j, ran


class RunDecidedStepsTest(unittest.TestCase):
    def test_claude_shaped_steps_run_in_order(self):
        j, ran = make()
        steps = {"steps": [{"tool": "app_control", "args": {"app": "brave", "action": "last_tab"}},
                           {"tool": "media", "args": {"action": "play", "app": "Prime Video"}}]}
        out = j._run_decided("steps", steps, "Play the last tab which is prime video",
                             "telegram")
        self.assertEqual([n for n, _ in ran], ["app_control", "media"])
        self.assertEqual(ran[1][1], {"action": "play", "app": "Prime Video"})
        self.assertEqual(out, "did app_control did media")

    def test_pairs_still_work(self):
        j, ran = make()
        out = j._run_decided("steps", {"steps": [("media", {"action": "pause"})]}, "pause",
                             "routine")
        self.assertEqual(ran, [("media", {"action": "pause"})])
        self.assertEqual(out, "did media")


if __name__ == "__main__":
    unittest.main()
