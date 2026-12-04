"""The two prototypes from the ambition round in the app's decision flow: OFF by default
(nothing changes), and what each does when it is turned on. Fake app, fake brain, a
made-up history; nothing runs on real windows."""
import os
import sys
import time
import unittest
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from jarvis import askgate, config, nearcmd  # noqa: E402
from test_habits import Lane, SPOTIFY, history, run, wired_app  # noqa: E402

GARBLED = ("Hope in Spotify.", {"alt": "Open Spotty fly."})    # the habit lane misses it


class OffByDefaultTest(unittest.TestCase):
    def tearDown(self):
        nearcmd.disable()
        askgate.disable()

    def test_the_settings_shipped(self):
        # 2026-12-04 (owner): nearcmd on, askgate in shadow for a week.
        self.assertIs(config.DEFAULTS["nearcmd"]["enabled"], True)
        self.assertIs(config.DEFAULTS["nearcmd"]["shadow"], False)
        self.assertIs(config.DEFAULTS["askgate"]["enabled"], False)
        self.assertIs(config.DEFAULTS["askgate"]["shadow"], True)
        nearcmd.enable(dict(config.DEFAULTS["nearcmd"]), rows=history())
        askgate.enable(dict(config.DEFAULTS["askgate"]))
        self.assertTrue(nearcmd.enabled())
        self.assertFalse(askgate.enabled())
        self.assertTrue(askgate.shadowing())

    def test_both_off_by_one_setting(self):
        nearcmd.enable({"enabled": False}, rows=history())
        askgate.enable({"shadow": False})
        self.assertFalse(nearcmd.enabled() or nearcmd.shadowing())
        self.assertFalse(askgate.enabled() or askgate.shadowing())

    def test_off_the_model_decides_exactly_as_before(self):
        for text, meta in [("Yeah.", {"alt": "Bye."}), GARBLED,
                           ("Play something nice.", {})]:
            a, mod = wired_app()
            with Lane(history()), mock.patch.object(nearcmd, "repair") as rep, \
                    mock.patch.object(askgate, "check") as chk:
                entry = run(a, mod, text, meta)
            a.brain.decide.assert_called_once()
            self.assertEqual(a.brain.decide.call_args.args[0], text)
            self.assertEqual(entry["source"], "model")
            self.assertNotIn("near", entry)
            self.assertNotIn("askgate", entry)
            rep.assert_not_called()
            chk.assert_not_called()

    def test_off_an_answer_reaches_the_model_as_heard(self):
        a, mod = wired_app()
        pending = {"question": "Which speaker: Alpha, or Beta?", "request": "change speaker",
                   "at": time.monotonic(), "rounds": 1}
        with Lane(history()):
            run(a, mod, "the second one", {"alt": "the second one"}, pending)
        self.assertEqual(a.brain.decide.call_args.args[0], "the second one")


class AskGateOnTest(unittest.TestCase):
    def setUp(self):
        askgate.enable({"enabled": True})

    def tearDown(self):
        askgate.disable()

    def test_words_that_ask_nothing_never_reach_the_model(self):
        a, mod = wired_app()
        with Lane(history()):
            entry = run(a, mod, "Yeah.", {"alt": "Bye."})
        a.brain.decide.assert_not_called()
        self.assertEqual((entry["tool"], entry["source"], entry["brain"]),
                         ("ignore", "gate", "gate"))
        self.assertTrue(entry["askgate"]["drop"])
        # The same path as an "ignore" from the model: no other action is planned.
        self.assertEqual([c.args[0] for c in a.tools.plan.call_args_list], ["ignore"])

    def test_a_request_still_goes_to_the_model(self):
        for text, meta in [("Play something nice.", {}), GARBLED,
                           ("See you next time!", {"alt": "Netflix."})]:
            a, mod = wired_app()
            with Lane(history()):
                entry = run(a, mod, text, meta)
            a.brain.decide.assert_called_once()
            self.assertEqual(entry["source"], "model")
            self.assertFalse(entry["askgate"]["drop"])

    def test_a_hard_tier_request_is_never_dropped(self):
        # "pay the electricity bill" has no command word the gate knows, but the normal
        # path refuses it in red: the gate must leave it to that path.
        from jarvis import agent
        for text, meta in [("pay the electricity bill", {}),
                           ("Okay.", {"alt": "buy it"}),
                           ("format the C drive", {}),
                           ("post this on twitter", {})]:
            a, mod = wired_app()
            a.brain.decide.return_value = ("answer", {"text": agent.HARD_MSG})
            with Lane(history()):
                entry = run(a, mod, text, meta)
            a.brain.decide.assert_called_once()
            self.assertEqual(entry["source"], "model", text)
            self.assertFalse(entry["askgate"]["drop"], text)
            self.assertIn("hard-tier", entry["askgate"]["why"], text)
            self.assertEqual(entry["tool"], "answer", text)
            self.assertTrue(agent.is_refusal(agent.HARD_MSG))

    def test_an_answer_to_jarvis_is_never_dropped(self):
        a, mod = wired_app()
        pending = {"question": "Which show?", "request": "play netflix",
                   "at": time.monotonic(), "rounds": 1}
        with Lane(history()):
            run(a, mod, "Yeah.", {"alt": "Yeah."}, pending)
        a.brain.decide.assert_called_once()

    def test_shadow_changes_nothing_and_logs(self):
        askgate.enable({"shadow": True})
        a, mod = wired_app()
        with Lane(history()):
            entry = run(a, mod, "Yeah.", {"alt": "Bye."})
        a.brain.decide.assert_called_once()
        self.assertEqual(entry["source"], "model")
        self.assertTrue(entry["askgate"]["shadow"])


class NearOnTest(unittest.TestCase):
    def tearDown(self):
        nearcmd.disable()

    def test_repaired_words_are_decided_by_the_local_lanes(self):
        a, mod = wired_app()
        with Lane(history()):
            nearcmd.enable({"enabled": True}, rows=history())
            with mock.patch.object(nearcmd, "repair", return_value="open spotify") as rep:
                entry = run(a, mod, *GARBLED)
        rep.assert_called_once_with("Hope in Spotify.", "Open Spotty fly.")
        a.brain.decide.assert_not_called()
        self.assertEqual((entry["tool"], entry["args"], entry["source"], entry["brain"]),
                         (SPOTIFY[0], SPOTIFY[1], "near", "near"))
        self.assertEqual(entry["near"]["decided"], list(SPOTIFY))
        self.assertEqual(entry["model_ms"], 0)

    def test_no_lane_takes_the_repaired_words_the_model_gets_his_words(self):
        a, mod = wired_app()
        with Lane(history()):
            nearcmd.enable({"enabled": True}, rows=history())
            with mock.patch.object(nearcmd, "repair", return_value="sing me a lullaby"):
                entry = run(a, mod, *GARBLED)
        a.brain.decide.assert_called_once()
        self.assertEqual(a.brain.decide.call_args.args[0], "Hope in Spotify.")
        self.assertEqual(entry["source"], "model")

    def test_repaired_words_never_shut_jarvis_down(self):
        a, mod = wired_app()
        with Lane(history()):
            nearcmd.enable({"enabled": True}, rows=history())
            with mock.patch.object(nearcmd, "repair", return_value="shut down"):
                entry = run(a, mod, "Shot gown.", {"alt": "Shut town"})
        self.assertNotEqual(entry.get("tool"), "jarvis_shutdown")
        a.brain.decide.assert_called_once()

    def test_a_hard_request_is_never_repaired(self):
        # agent.hard_request words (deleting, money...) go to the model as heard, which
        # refuses them; the near lane never turns them into a phrase he usually says.
        a, mod = wired_app()
        with Lane(history()):
            nearcmd.enable({"enabled": True}, rows=history())
            with mock.patch.object(nearcmd, "repair", return_value="open spotify") as rep:
                run(a, mod, "Delete all my files.", {"alt": "Delete all my files"})
        rep.assert_not_called()
        a.brain.decide.assert_called_once()

    def test_never_after_an_unsure_wake(self):
        a, mod = wired_app()
        with Lane(history()):
            nearcmd.enable({"enabled": True}, rows=history())
            with mock.patch.object(nearcmd, "repair", return_value="open spotify") as rep:
                run(a, mod, GARBLED[0], dict(GARBLED[1], unsure=True))
        rep.assert_not_called()
        a.brain.decide.assert_called_once()

    def test_shadow_changes_nothing_and_logs(self):
        a, mod = wired_app()
        with Lane(history()):
            nearcmd.enable({"shadow": True}, rows=history())
            with mock.patch.object(nearcmd, "repair_with", return_value=(
                    nearcmd.Repair("open spotify", 0.9, "open_app", 3), "")):
                entry = run(a, mod, *GARBLED)
        a.brain.decide.assert_called_once()
        self.assertEqual(entry["source"], "model")
        self.assertEqual(entry["near"]["hit"], "open spotify")
        self.assertTrue(entry["near"]["shadow"])

    def test_an_answer_is_read_as_the_option_it_names(self):
        a, mod = wired_app()
        pending = {"question": "Which speaker: Alpha Box, or Beta Phones?",
                   "request": "change speaker", "at": time.monotonic(), "rounds": 1}
        with Lane(history()):
            nearcmd.enable({"enabled": True}, rows=history())
            entry = run(a, mod, "the second one", {"alt": "The second one."}, pending)
        a.brain.decide.assert_called_once()
        self.assertEqual(a.brain.decide.call_args.args[0], "Beta Phones")
        self.assertEqual(a.brain.decide.call_args.kwargs["alt"], "Beta Phones")
        self.assertEqual(entry["near"]["answer"], "Beta Phones")

    def test_an_unclear_answer_reaches_the_model_as_heard(self):
        a, mod = wired_app()
        pending = {"question": "Which speaker: Alpha Box, or Beta Phones?",
                   "request": "change speaker", "at": time.monotonic(), "rounds": 1}
        with Lane(history()):
            nearcmd.enable({"enabled": True}, rows=history())
            run(a, mod, "hmm not sure", {"alt": "I'm not sure"}, pending)
        self.assertEqual(a.brain.decide.call_args.args[0], "hmm not sure")


if __name__ == "__main__":
    unittest.main()
