"""When Claude and the backup brain both fail, the command log row says so and the box
says so in plain words (11-12 Dec 2026: 13 commands lost with no outcome)."""
import unittest
from unittest import mock

from tests.test_followup import _jarvis


class BrainFailureLogged(unittest.TestCase):
    def test_failure_is_recorded_and_shown(self):
        j = _jarvis(False)
        shown = []

        def boom(*a, **k):
            raise TimeoutError("Claude took too long")

        entry = {"heard": "open spotify on the second monitor"}
        with mock.patch.object(j, "_ask_brain", boom), \
                mock.patch.object(j, "_context_now", lambda *a, **k: ""), \
                mock.patch.object(j, "_flash", lambda t, **k: shown.append((t, k))), \
                mock.patch("time.sleep", lambda s: None), \
                self.assertLogs("jarvis", level="ERROR"):
            j._decide_and_act(entry["heard"], 0.0, None, entry,
                              {"alt": "the second hearing is different", "strong": True})
        self.assertEqual(entry["outcome"], "error: the brain failed")
        self.assertEqual(entry["brain"], "failed")
        self.assertIn("TimeoutError", entry["brain_error"])
        self.assertIn("model_ms", entry)
        self.assertEqual(len(shown), 1)
        self.assertIn("both failed", shown[0][0])
        self.assertNotIn("TimeoutError", shown[0][0])     # the log's word, not his (2026-12-25)
        self.assertTrue(shown[0][1].get("error"))


if __name__ == "__main__":
    unittest.main()
