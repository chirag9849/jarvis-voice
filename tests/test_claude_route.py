"""The second route to Claude (Cloudflare AI Gateway). Fake clients only: no network."""
import os
import sys
import threading
import types
import unittest
from types import SimpleNamespace
from unittest import mock

from jarvis import cloud_brain
from jarvis.brain import Brain

URL = "https://gateway.ai.cloudflare.com/v1/acct/gw/anthropic"


class Conn(Exception):
    pass


class Timeo(Conn):
    pass


class Status(Exception):
    pass


class FakeTimeout:
    def __init__(self, total, connect=None):
        self.total, self.connect = total, connect


class Client:
    """messages.create answers, or raises the queued error."""
    def __init__(self, err=None, **kw):
        self.err, self.kw, self.calls = err, kw, 0
        self.messages = self

    def create(self, **req):
        self.calls += 1
        if self.err is not None:
            raise self.err
        return "ok"


def fake_anthropic(made):
    mod = types.ModuleType("anthropic")
    mod.BadRequestError = type("BadRequestError", (Status,), {})
    mod.APIConnectionError = Conn
    mod.APITimeoutError = Timeo
    mod.Timeout = FakeTimeout

    def make(**kw):
        c = Client(**kw)
        made.append(c)
        return c
    mod.Anthropic = make
    return mod


class RouteTest(unittest.TestCase):
    def setUp(self):
        self.made = []
        saved = sys.modules.get("anthropic")
        sys.modules["anthropic"] = fake_anthropic(self.made)
        self.addCleanup(lambda: sys.modules.__setitem__("anthropic", saved)
                        if saved is not None else sys.modules.pop("anthropic", None))
        self.now = [1000.0]
        for p in (mock.patch.object(cloud_brain, "_user_env_key", lambda: ""),
                  mock.patch.dict(os.environ, {"ANTHROPIC_API_KEY": "sk-test"}),
                  mock.patch.object(cloud_brain.time, "monotonic", lambda: self.now[0])):
            p.start()
            self.addCleanup(p.stop)

    def brain(self, direct, fallback=None, url=URL, **cfg):
        b = cloud_brain.ClaudeBrain({"port": 0, "claude_fallback_url": url, **cfg},
                                    client=direct)
        b.fallback_client = fallback
        return b

    def test_direct_ok(self):
        d, f = Client(), Client()
        b = self.brain(d, f)
        self.assertEqual(b._create(), "ok")
        self.assertEqual((d.calls, f.calls, b.last_route), (1, 0, "direct"))

    def test_connection_error_goes_to_fallback_and_sticks(self):
        d, f = Client(err=Conn("blocked")), Client()
        b = self.brain(d, f)
        self.assertEqual(b._create(), "ok")
        self.assertEqual((d.calls, f.calls, b.last_route), (1, 1, "fallback"))
        self.now[0] += 100                       # still stuck: no direct try
        b._create()
        self.assertEqual((d.calls, f.calls), (1, 2))

    def test_timeout_counts_as_connection_error(self):
        d, f = Client(err=Timeo("slow")), Client()
        self.assertEqual(self.brain(d, f)._create(), "ok")
        self.assertEqual(f.calls, 1)

    def test_stick_expires_and_direct_is_tried_again(self):
        d, f = Client(err=Conn("blocked")), Client()
        b = self.brain(d, f, claude_fallback_stick_s=60)
        b._create()
        self.now[0] += 61
        d.err = None                              # the network is open again
        b._create()
        self.assertEqual((d.calls, f.calls, b.last_route), (2, 1, "direct"))

    def test_status_error_does_not_switch(self):
        d, f = Client(err=Status("401")), Client()
        b = self.brain(d, f)
        with self.assertRaises(Status):
            b._create()
        self.assertEqual(f.calls, 0)

    def test_both_fail_raises_the_fallbacks_error(self):
        d, f = Client(err=Conn("a")), Client(err=Conn("b"))
        b = self.brain(d, f)
        with self.assertRaises(Conn) as cm:
            b._create()
        self.assertEqual(str(cm.exception), "b")
        self.assertEqual(f.calls, 1)
        self.assertEqual(b._fallback_until, 0.0)   # a failed fallback is not chosen

    def test_cancelled_command_gets_no_fallback(self):
        d, f = Client(err=Conn("blocked")), Client()
        b = self.brain(d, f)
        b.cancel = threading.Event()
        b.cancel.set()
        with self.assertRaises(Conn):
            b._create()
        self.assertEqual(f.calls, 0)

    def test_empty_url_builds_no_second_client_and_the_old_client(self):
        with mock.patch.object(Brain, "decide", lambda *a, **k: None), \
                mock.patch.object(cloud_brain.spend, "paused", lambda *_: True):
            b = cloud_brain.ClaudeBrain({"port": 0, "claude_timeout": 8.0})
            b._start_claude()
        self.assertEqual(len(self.made), 1)
        self.assertIsNone(b.fallback_client)
        self.assertEqual(self.made[0].kw, {"api_key": "sk-test", "timeout": 8.0,
                                           "max_retries": 0})

    def test_url_builds_second_client_with_connect_limit(self):
        with mock.patch.object(Brain, "decide", lambda *a, **k: None), \
                mock.patch.object(cloud_brain.spend, "paused", lambda *_: True):
            b = cloud_brain.ClaudeBrain({"port": 0, "claude_timeout": 8.0,
                                         "claude_fallback_url": URL})
            b._start_claude()
        direct, second = self.made
        self.assertNotIn("base_url", direct.kw)
        self.assertEqual(second.kw["base_url"], URL)
        self.assertEqual(second.kw["api_key"], "sk-test")
        self.assertEqual(second.kw["max_retries"], 0)
        self.assertEqual((direct.kw["timeout"].total, direct.kw["timeout"].connect), (8.0, 3.0))

    def test_warm_up_uses_the_fallback(self):
        d, f = Client(err=Conn("blocked")), Client()
        b = self.brain(d, f)
        self.assertEqual(b._create(timeout=30.0), "ok")   # the warm-up passes timeout
        self.assertEqual(f.calls, 1)


class LogEntryTest(unittest.TestCase):
    def test_default_route_is_direct(self):
        with mock.patch.object(cloud_brain, "_user_env_key", lambda: ""):
            b = cloud_brain.ClaudeBrain({"port": 0}, client=Client())
        self.assertEqual(b.last_route, "direct")


if __name__ == "__main__":
    unittest.main()
