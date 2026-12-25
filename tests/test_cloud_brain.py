"""The Claude brain option (no network here: a fake client)."""
import os
import sys
import time
import types
import unittest
from types import SimpleNamespace

import tempfile
from pathlib import Path
from unittest import mock

from jarvis import cloud_brain, credit
from jarvis.tools import SPECS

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


def tool_use(name, args):
    return SimpleNamespace(type="tool_use", name=name, input=args)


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

    def test_every_public_action_is_a_strict_tool(self):
        tools = cloud_brain.claude_tools()
        names = {t["name"] for t in tools}
        self.assertEqual(names, {s["name"] for s in SPECS if not s.get("internal")})
        # Strict where there are arguments, in order, up to the API's limit of 20 (the
        # rest are checked by tools.validate; 2026-11-18: 21 tools with arguments).
        with_args = [t for t in tools if t["input_schema"]["properties"]]
        for i, t in enumerate(with_args):
            self.assertEqual(t["strict"], i < cloud_brain.STRICT_MAX, t["name"])
        for t in tools:
            if not t["input_schema"]["properties"]:
                self.assertFalse(t["strict"], t["name"])
            self.assertFalse(t["input_schema"]["additionalProperties"])
        self.assertEqual(sum(t["strict"] for t in tools), 20)       # the API's limit

    def test_request_shape_and_answer(self):
        c = FakeClient([tool_use("media", {"action": "pause"})])
        b = self.brain(c)
        self.assertEqual(b.decide("pause the video", None), ("media", {"action": "pause"}))
        req = c.calls[0]
        self.assertEqual(req["model"], "claude-haiku-5-5")
        self.assertEqual(req["tool_choice"], {"type": "any"})
        self.assertEqual(req["thinking"], {"type": "adaptive"})   # helped Hindi titles
        self.assertNotIn("temperature", req)          # Haiku 5.5 rejects sampling params
        # The fixed prompt stays cached an hour (2026-11-20: his commands are often 5-60
        # minutes apart, and the 5-minute copy kept being stored again).
        self.assertEqual(req["system"][0]["cache_control"], {"type": "ephemeral", "ttl": "1h"})
        self.assertNotIn("Tools:\n", req["system"][0]["text"])   # sent as real tools
        self.assertGreater(b.cost_usd(), 0)

    def test_cache_lifetime_setting_and_its_price(self):
        c = FakeClient([tool_use("media", {"action": "pause"})])
        b = cloud_brain.ClaudeBrain({"port": 0, "claude_model": "claude-haiku-5-5",
                                     "claude_cache_ttl": "5m"}, client=c)
        b.decide("pause the video", None)
        self.assertEqual(c.calls[0]["system"][0]["cache_control"], {"type": "ephemeral"})
        for ttl, want in (("1h", 0.20), ("5m", 0.125), ("weird", 0.20)):
            b = cloud_brain.ClaudeBrain({"port": 0, "claude_model": "claude-haiku-5-5",
                                         "claude_cache_ttl": ttl}, client=FakeClient([]))
            b.usage.update(written=1_000_000)
            self.assertAlmostEqual(b.cost_usd(), want, places=6, msg=ttl)

    def test_same_after_checks_as_the_local_model(self):
        # The words must ask for the action (a design rule), whichever model decides.
        c = FakeClient([tool_use("youtube_play", {"query": "cats"})])
        self.assertEqual(self.brain(c).decide("he joined us", None), ("ignore", {}))

    def test_falls_back_to_auto_if_forcing_is_refused(self):
        c = FakeClient([tool_use("media", {"action": "pause"})], reject_any=True)
        b = self.brain(c)
        self.assertEqual(b.decide("pause", None)[0], "media")
        self.assertEqual(c.calls[-1]["tool_choice"], {"type": "auto"})
        self.assertFalse(b.force)

    def test_text_instead_of_a_tool_is_an_answer(self):
        c = FakeClient([SimpleNamespace(type="text", text="It's 7 PM.")])
        self.assertEqual(self.brain(c).decide("what time is it", None),
                         ("answer", {"text": "It's 7 PM."}))

    def _stops(self, *turns):
        """A client whose answers end with these (stop_reason, blocks)."""
        class Turns(FakeClient):
            def create(self, **req):
                resp = FakeClient.create(self, **req)
                resp.stop_reason, resp.content = turns[min(len(self.calls), len(turns)) - 1]
                return resp
        return Turns([])

    def test_a_cut_off_answer_is_asked_again_with_room(self):
        # A long email didn't fit in 400 tokens and the half-written draft was opened.
        half = tool_use("email_draft", {"to": "professor", "body": "I need two mo"})
        full = tool_use("email_draft", {"to": "professor", "body": "I need two more days"})
        c = self._stops(("max_tokens", [half]), ("tool_use", [full]))
        b = self.brain(c)
        tool, args = b.decide("email my professor that I need two more days", None)
        self.assertEqual((tool, args["body"]), ("email_draft", "I need two more days"))
        self.assertGreater(c.calls[1]["max_tokens"], c.calls[0]["max_tokens"])
        self.assertEqual(b.usage["calls"], 2)               # both are paid for

    def test_a_half_written_call_never_runs(self):
        half = tool_use("email_draft", {"to": "professor", "body": "I need two mo"})
        for stop in ("max_tokens", "schema_enforcement_failed"):
            with self.subTest(stop), self.assertRaises(RuntimeError):
                self.brain(self._stops((stop, [half]))).decide(
                    "email my professor that I need two more days", None)

    def test_a_refusal_says_so(self):
        self.assertEqual(self.brain(self._stops(("refusal", []))).decide("do that", None),
                         ("answer", {"text": cloud_brain.DECLINED}))

    def test_claude_failing_uses_the_local_answer(self):
        class Down(FakeClient):
            def create(self, **req):
                raise TimeoutError("slow network")
        b = self.brain(Down([]))
        b.backup = SimpleNamespace(decide=lambda *a, **k: ("media", {"action": "pause"}))
        self.assertEqual(b.decide("pause", None), ("media", {"action": "pause"}))
        self.assertEqual(b.last_source, "local")

    def test_claude_answer_wins_when_it_comes(self):
        c = FakeClient([tool_use("media", {"action": "play", "app": "netflix"})])
        b = self.brain(c)
        b.backup = SimpleNamespace(decide=lambda *a, **k: ("ignore", {}))
        self.assertEqual(b.decide("play netflix", None),
                         ("media", {"action": "play", "app": "netflix"}))
        self.assertEqual(b.last_source, "claude")

    def test_offline_at_start_runs_on_the_local_model(self):
        b = cloud_brain.ClaudeBrain({"port": 0})
        b.claude_ok = False
        b._last_try = time.monotonic()       # no background retry in this test
        b.backup = SimpleNamespace(decide=lambda *a, **k: ("media", {"action": "pause"}))
        self.assertEqual(b.decide("pause", None)[0], "media")
        self.assertEqual(b.last_source, "local")

    def test_claude_off_is_retried_in_the_background(self):
        # 2026-11-17: one slow first call left Claude off for the whole session.
        b = cloud_brain.ClaudeBrain({"port": 0})
        b.claude_ok = False
        b._last_try = b.clock.now() - b.DOWN_RETRY_S - 1   # the last try was long ago
        b.backup = SimpleNamespace(decide=lambda *a, **k: ("media", {"action": "pause"}))
        from unittest import mock
        with mock.patch.object(cloud_brain.threading, "Thread") as th:
            b.decide("pause", None)
            b.decide("pause", None)
        th.assert_called_once()                       # once, not on every command
        self.assertEqual(th.call_args.kwargs["target"], b._start_claude)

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

    def test_no_backup_and_claude_down_raises(self):
        class Down(FakeClient):
            def create(self, **req):
                raise ConnectionError("offline")
        with self.assertRaises(ConnectionError):
            self.brain(Down([])).decide("pause", None)

    def test_backend_switch(self):
        self.assertIsInstance(cloud_brain.make_brain({"port": 0, "backend": "claude"}),
                              cloud_brain.ClaudeBrain)
        self.assertNotIsInstance(cloud_brain.make_brain({"port": 0}), cloud_brain.ClaudeBrain)


if __name__ == "__main__":
    unittest.main()
