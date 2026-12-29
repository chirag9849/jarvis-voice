"""Claude can't be reached and there is no local model to take over (design note): the box says why and
nothing is done. No ANTHROPIC_API_KEY (2026-12-02) says the key is missing. Nothing here calls Claude or reads a
real key."""
import os
import sys
import tempfile
import types
import unittest
from pathlib import Path
from unittest import mock

from jarvis import cloud_brain, credit, spend
from jarvis.config import DEFAULTS

LLM = dict(DEFAULTS["llm"], backend="claude")


class NoKeyTest(unittest.TestCase):
    def setUp(self):
        mod = types.ModuleType("anthropic")
        mod.BadRequestError = type("BadRequestError", (Exception,), {})
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        for p in (mock.patch.dict(sys.modules, {"anthropic": mod}),
                  mock.patch.object(spend, "paused", lambda api: False),
                  mock.patch.object(credit, "FILE", Path(tmp.name) / "credit.json"),
                  mock.patch.object(cloud_brain, "_user_env_key", lambda: ""),
                  mock.patch.dict(os.environ, {"ANTHROPIC_API_KEY": ""})):
            p.start()
            self.addCleanup(p.stop)

    def started(self, **cfg):
        b = cloud_brain.ClaudeBrain(dict(LLM, **cfg))
        with self.assertLogs("jarvis", "INFO"):
            b._start_claude()                 # no key: Claude stays off
        self.assertFalse(b.claude_ok)
        b._retry_claude = lambda: None
        return b

    def test_an_old_config_that_names_the_backup_is_ignored(self):
        with self.assertNoLogs("jarvis", "WARNING"):
            b = cloud_brain.ClaudeBrain(dict(LLM, backup="on_demand", backup_model="m.gguf", backup_idle_s=2.5))
        self.assertFalse(hasattr(b, "backup"))

if __name__ == "__main__":
    unittest.main()
