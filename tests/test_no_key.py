"""First run with no ANTHROPIC_API_KEY (2026-12-02): when the local backup can't answer
either, the box says the key is missing instead of "Something went wrong". Nothing here
starts a model, calls Claude or reads a real key."""
import os
import sys
import tempfile
import types
import unittest
from pathlib import Path
from unittest import mock

from jarvis import brain, cloud_brain, credit, spend
from jarvis.config import DEFAULTS
from tests.test_backup_brain import FakeClock, World

LLM = dict(DEFAULTS["llm"], port=0, backend="claude", claude_model="claude-haiku-5-5")


class NoKeyTest(unittest.TestCase):
    def setUp(self):
        saved = sys.modules.get("anthropic")
        mod = types.ModuleType("anthropic")
        mod.BadRequestError = type("BadRequestError", (Exception,), {})
        sys.modules["anthropic"] = mod
        self.addCleanup(lambda: sys.modules.__setitem__("anthropic", saved) if saved
                        else sys.modules.pop("anthropic", None))
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.w = World(FakeClock())
        for p in (mock.patch.object(brain, "gaming", lambda: None),
                  mock.patch.object(brain, "gpu_lend", lambda: None),
                  mock.patch.object(cloud_brain, "gaming", lambda: None),
                  mock.patch.object(spend, "paused", lambda api: False),
                  mock.patch.object(credit, "FILE", Path(tmp.name) / "credit.json"),
                  mock.patch.object(cloud_brain, "_user_env_key", lambda: ""),
                  mock.patch.dict(os.environ, {"ANTHROPIC_API_KEY": ""}),
                  self.assertLogs("jarvis", "INFO")):
            p.start() if hasattr(p, "start") else p.__enter__()
            self.addCleanup(p.stop if hasattr(p, "stop") else lambda p=p: p.__exit__(
                None, None, None))

    def started(self, **cfg):
        b = cloud_brain.ClaudeBrain(dict(LLM, **cfg), clock=self.w.clock,
                                    make_local=self.w.make)
        b._start_claude()                 # no key: Claude stays off
        self.assertFalse(b.claude_ok)
        return b

    def test_no_key_and_no_backup_says_so(self):
        b = self.started(backup="off")
        b.backup = None
        self.assertEqual(b.decide("play some lofi", None),
                         ("answer", {"text": cloud_brain.NO_KEY}))

    def test_no_key_and_a_backup_that_fails_to_load_says_so(self):
        self.w.fail_load = True
        b = self.started()
        b.start = lambda: None
        b.backup = brain.LocalBackup(b.cfg, idle_s=2.5, clock=self.w.clock,
                                     make=self.w.make, want_ready=lambda: None)
        self.assertEqual(b.decide("play some lofi", None),
                         ("answer", {"text": cloud_brain.NO_KEY}))

    def test_no_key_but_a_working_backup_answers(self):
        b = self.started()
        b.backup = brain.LocalBackup(b.cfg, idle_s=2.5, clock=self.w.clock,
                                     make=self.w.make, want_ready=lambda: None)
        self.assertEqual(b.decide("pause", None)[0], "media")
        self.assertEqual(b.last_source, "local")

    def test_with_a_key_a_failed_backup_still_raises(self):
        self.w.fail_load = True
        b = self.started()
        b.no_key = False                  # Claude failed for another reason
        b.backup = brain.LocalBackup(b.cfg, idle_s=2.5, clock=self.w.clock,
                                     make=self.w.make, want_ready=lambda: None)
        with self.assertRaises(RuntimeError):
            b.decide("pause", None)


if __name__ == "__main__":
    unittest.main()
