"""The Claude brain option (no network here: a fake client)."""
import os
import sys
import types
import unittest
from types import SimpleNamespace

import tempfile
from pathlib import Path
from unittest import mock

from jarvis import cloud_brain, credit

# Fake Claude calls must never come off the owner's real credit count.
_TMP = tempfile.TemporaryDirectory()
_CREDIT = mock.patch.object(credit, "FILE", Path(_TMP.name) / "credit.json")


def setUpModule():
    _CREDIT.start()


def tearDownModule():
    _CREDIT.stop()


class FakeBadRequest(Exception):
    pass


def fake_anthropic():
    mod = types.ModuleType("anthropic")
    mod.BadRequestError = FakeBadRequest
    return mod


class FakeClient:
    def __init__(self, blocks, reject_any=False):
        self.blocks = blocks
        self.reject_any = reject_any
        self.calls = []
        self.messages = self

    def create(self, **req):
        self.calls.append(req)
        if self.reject_any and req["tool_choice"]["type"] == "any":
            raise FakeBadRequest("tool_choice: type any is not supported for this model")
        usage = SimpleNamespace(input_tokens=300, output_tokens=30,
                                cache_read_input_tokens=3000, cache_creation_input_tokens=0)
        return SimpleNamespace(content=self.blocks, usage=usage, stop_reason="tool_use")


class ClaudeBrainTest(unittest.TestCase):
    def setUp(self):
        self._saved = sys.modules.get("anthropic")
        sys.modules["anthropic"] = fake_anthropic()
        # A background Claude start must never find the owner's real key (env or HKCU)
        # and make a paid call, even after tearDown removed the fake anthropic module.
        for p in (mock.patch.object(cloud_brain, "_user_env_key", lambda: ""),
                  mock.patch.dict(os.environ, {"ANTHROPIC_API_KEY": ""})):
            p.start()
            self.addCleanup(p.stop)

    def tearDown(self):
        if self._saved is None:
            sys.modules.pop("anthropic", None)
        else:
            sys.modules["anthropic"] = self._saved

    def brain(self, client):
        return cloud_brain.ClaudeBrain({"port": 0, "claude_model": "claude-haiku-5-5"},
                                       client=client)

    def _stops(self, *turns):
        """A client whose answers end with these (stop_reason, blocks)."""
        class Turns(FakeClient):
            def create(self, **req):
                resp = FakeClient.create(self, **req)
                resp.stop_reason, resp.content = turns[min(len(self.calls), len(turns)) - 1]
                return resp
        return Turns([])

    def test_claude_is_tried_again_seconds_after_a_try_not_minutes(self):
        b = cloud_brain.ClaudeBrain({"port": 0})
        b.claude_ok = False
        from unittest import mock
        with mock.patch.object(b.clock, "now", lambda: 1000.0), \
                mock.patch.object(cloud_brain.threading, "Thread") as th:
            b._last_try = 999.0
            b._retry_claude()
            th.assert_not_called()
            b._last_try = 996.0
            b._retry_claude()
        th.assert_called_once()

if __name__ == "__main__":
    unittest.main()
