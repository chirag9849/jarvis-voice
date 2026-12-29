"""Full look with Opus 5.6, 2026-12-22: a failure that was kept as a success."""
import tempfile
import unittest
from types import SimpleNamespace

from jarvis import tools
from jarvis.apphooks import AppHooks
from jarvis.tools import Failed, Plan
from tests.test_stress_helpers import make_app


class Base(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.app = make_app(self.tmp.name)


class StepsTests(Base):
    def test_a_routine_step_that_is_several_actions_can_be_checked(self):
        steps = [{"tool": "media", "args": {"action": "pause"}},
                 {"tool": "volume", "args": {"level": 20}}]
        self.app._decide_words = lambda text: ("steps", {"steps": steps})
        self.app._plan_for = lambda name, args: Plan(f"{name} {sorted(args)[0]}", lambda: None)
        name, _args, label = AppHooks.decide(SimpleNamespace(app=self.app), "pause and volume 20")
        self.assertEqual((name, label), ("steps", "media action  ·  then  volume level"))

    def test_a_failed_step_makes_the_whole_command_failed(self):
        out = {"a": "Playing.", "b": Failed("I couldn't find that song.")}
        self.app.tools.screen_allowed = False                    # nobody to go on after the failure
        self.app._plan_for = lambda name, args: Plan(name, lambda: out[name])
        got = self.app._run_decided("steps", {"steps": [("a", {}), ("b", {})]}, "x", "telegram")
        self.assertEqual(got, "Playing. I couldn't find that song.")
        self.assertIsInstance(got, Failed)

    def test_steps_that_worked_stay_plain(self):
        self.app._plan_for = lambda name, args: Plan(name, lambda: "Ok.")
        got = self.app._run_decided("steps", {"steps": [("a", {}), ("b", {})]}, "x", "telegram")
        self.assertEqual(got, "Ok. Ok.")
        self.assertNotIsInstance(got, Failed)


class ConfirmedTests(Base):
    def run_it(self, result, done=None):
        def go():
            if done is not None:
                self.app.tools.agent_report = {"done": done}
            return result
        entry = {}
        confirm = tools.Confirm('Send "late" to Riya on WhatsApp?', go, "send")
        self.app._run_confirmed("allowed allowed", "tell Riya late", confirm, entry, {})
        return entry["outcome"], self.app.memory.recent[-1]["did"]

    def test_a_message_that_was_not_sent_is_never_remembered_as_sent(self):
        for result, done in (("I couldn't find Riya's chat.", False),
                             (Failed("I couldn't find Riya's chat."), None)):
            outcome, did = self.run_it(result, done)
            self.assertTrue(outcome.startswith("failed (confirmed)"), outcome)
            self.assertTrue(did.startswith("failed"), did)

    def test_a_message_that_was_sent_still_is(self):
        outcome, did = self.run_it("Sent.", True)
        self.assertTrue(outcome.startswith("done (confirmed)"))
        self.assertTrue(did.startswith("done after 'allowed'"))


if __name__ == "__main__":
    unittest.main()
