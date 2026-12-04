"""[speed] keepalive_s (jarvis.speed, 2026-12-02): fakes only, no network, no paid call.

The real anthropic SDK is used, with its network replaced by a fake (httpcore's mock
backend): nothing leaves this machine."""
import json
import os
import sys
import tempfile
import threading
import unittest
from pathlib import Path
from unittest import mock

import anthropic
from anthropic._constants import DEFAULT_CONNECTION_LIMITS, DEFAULT_TIMEOUT

import httpx2 as httpx   # the SDK's own HTTP library (anthropic 2.9.0)
try:                     # its connection library is httpcore2; a plain install has no httpcore
    import httpcore2 as httpcore
    from httpcore2._backends.mock import MockBackend, MockStream
except ImportError:
    import httpcore
    from httpcore._backends.mock import MockBackend, MockStream

from jarvis import cloud_brain, credit, spend, speed

_TMP = tempfile.TemporaryDirectory()
_CREDIT = mock.patch.object(credit, "FILE", Path(_TMP.name) / "credit.json")


def setUpModule():
    _CREDIT.start()


def tearDownModule():
    _CREDIT.stop()


def _reply() -> bytes:
    body = json.dumps({
        "id": "msg_1", "type": "message", "role": "assistant", "model": "claude-haiku-5-5",
        "content": [{"type": "tool_use", "id": "tu_1", "name": "media",
                     "input": {"action": "pause"}}],
        "stop_reason": "tool_use", "stop_sequence": None,
        "usage": {"input_tokens": 300, "output_tokens": 30, "cache_read_input_tokens": 3000,
                  "cache_creation_input_tokens": 0}}).encode()
    return (b"HTTP/1.1 200 OK\r\nContent-Type: application/json\r\n"
            b"Content-Length: " + str(len(body)).encode() + b"\r\n\r\n" + body)


class Stream(MockStream):
    def __init__(self, buffer, sent):
        super().__init__(buffer)
        self.sent = sent

    def write(self, buffer, timeout=None):
        self.sent.append(bytes(buffer))


class Net(MockBackend):
    """Counts the TCP connections; each one can answer `per_conn` requests."""

    def __init__(self, per_conn=5):
        super().__init__([])
        self.per_conn, self.opened, self.sent = per_conn, 0, []

    def connect_tcp(self, *a, **k):
        self.opened += 1
        return Stream([_reply()] * self.per_conn, self.sent)


class Clock:
    """httpcore's own clock (time.monotonic in its http11 module), moved by hand."""

    def __init__(self):
        self.t = 1000.0
        self.time = mock.Mock()
        self.time.monotonic = lambda: self.t


def _brain(sp):
    b = cloud_brain.ClaudeBrain({"port": 0, "claude_model": "claude-haiku-5-5",
                                 "backup": "off", "live_state": False}, speed=sp)
    with mock.patch.dict(os.environ, {"ANTHROPIC_API_KEY": "sk-ant-test-not-real"}), \
            mock.patch.object(spend, "paused", lambda api: True):   # no start-up call
        b._start_claude()
    b.claude_ok = True
    return b


class Base(unittest.TestCase):
    def setUp(self):
        for p in (mock.patch.object(cloud_brain, "gaming", lambda: None),
                  mock.patch.object(credit, "charge", lambda *a, **k: None)):
            p.start()
            self.addCleanup(p.stop)


def _pool(b):
    return b.client._client._transport._pool


def _http11_module():
    """The module whose time.monotonic sets and checks the keep-alive expiry."""
    try:
        import httpcore2._sync.http11 as m
        return m
    except ImportError:
        return httpcore._sync.http11


class OffIsUnchanged(Base):
    def test_no_speed_section_builds_the_sdk_default_client(self):
        for sp in (None, {}, {"keepalive_s": 0}, dict(speed.DEFAULTS)):
            b = _brain(sp)
            ref = anthropic.Anthropic(api_key="sk-ant-test-not-real", timeout=b.timeout,
                                      max_retries=0)
            pool, rpool = _pool(b), ref._client._transport._pool
            for f in ("_max_connections", "_max_keepalive_connections", "_keepalive_expiry",
                      "_http1", "_http2", "_retries"):
                self.assertEqual(getattr(pool, f), getattr(rpool, f), f)
            self.assertEqual(pool._keepalive_expiry, 5.0)
            self.assertEqual(b.client.timeout, ref.timeout)
            self.assertEqual(b.client._client.timeout, ref._client.timeout)
            self.assertEqual(b.client.max_retries, 0)
            self.assertEqual(type(b.client._client), type(ref._client))
            self.assertIsNone(speed.http_client(sp and sp.get("keepalive_s") or 0))

    def test_config_default_is_off(self):
        from jarvis.config import DEFAULTS
        self.assertEqual(DEFAULTS["speed"], {"keepalive_s": 0.0})
        self.assertEqual(speed.settings(None), {"keepalive_s": 0.0})

    def test_off_never_takes_the_retry_path(self):
        b = _brain(None)
        calls = []

        def create(**req):
            calls.append(req)
            raise anthropic.APIConnectionError(request=httpx.Request("POST", "https://x"))
        b.client = mock.Mock()
        b.client.messages.create = create
        with self.assertRaises(anthropic.APIConnectionError):
            b._create(model="m")
        self.assertEqual(len(calls), 1)


class KeepAliveOn(Base):
    def test_same_limits_and_timeouts_except_the_keepalive(self):
        b = _brain({"keepalive_s": 60})
        pool = _pool(b)
        self.assertEqual(pool._keepalive_expiry, 60.0)
        self.assertEqual(pool._max_connections, DEFAULT_CONNECTION_LIMITS.max_connections)
        self.assertEqual(pool._max_keepalive_connections,
                         DEFAULT_CONNECTION_LIMITS.max_keepalive_connections)
        ref = anthropic.Anthropic(api_key="k", timeout=b.timeout, max_retries=0)
        self.assertEqual(b.client.timeout, ref.timeout)
        self.assertEqual(b.client._client.timeout, DEFAULT_TIMEOUT)
        self.assertEqual(b.client.max_retries, 0)

    def _two_calls(self, sp, gap):
        b = _brain(sp)
        net = Net()
        _pool(b)._network_backend = net
        clock = Clock()
        # the SDK's pool (httpcore2 in anthropic 2.9.0) reads its own module's clock
        mod = _http11_module()
        with mock.patch.object(mod, "time", clock.time):
            first = b.decide("pause the video", None)
            clock.t += gap
            second = b.decide("pause the video", None)
        self.assertEqual(first, second)
        return net

    def test_second_call_within_60_s_reuses_the_connection(self):
        self.assertEqual(self._two_calls({"keepalive_s": 60}, 30).opened, 1)
        self.assertEqual(self._two_calls({"keepalive_s": 60}, 59).opened, 1)
        self.assertEqual(self._two_calls({"keepalive_s": 60}, 61).opened, 2)
        # today's (SDK default 5 s): a new connection after 8 s
        self.assertEqual(self._two_calls(None, 8).opened, 2)
        self.assertEqual(self._two_calls(None, 3).opened, 1)

    def test_requests_are_byte_identical_on_and_off(self):
        sent = {}
        for name, sp in (("off", None), ("on", {"keepalive_s": 60})):
            b = _brain(sp)
            net = Net()
            _pool(b)._network_backend = net
            b.decide("play seedhe maut on spotify", None, context="Right now: nothing",
                     alt="play sidhe maut on spotify")
            sent[name] = b"".join(net.sent)
        self.assertEqual(sent["on"], sent["off"])
        self.assertIn(b'"cache_control":{"type":"ephemeral","ttl":"1h"}', sent["on"])

    def _failing(self, errors):
        b = _brain({"keepalive_s": 60})
        calls = []

        def create(**req):
            calls.append(req)
            if errors:
                raise errors.pop(0)
            return "ok"
        b.client = mock.Mock()
        b.client.messages.create = create
        return b, calls

    def _closed(self):
        return anthropic.APIConnectionError(request=httpx.Request("POST", "https://x"))

    def test_closed_connection_is_retried_exactly_once(self):
        b, calls = self._failing([self._closed()])
        self.assertEqual(b._create(model="m", x=1), "ok")
        self.assertEqual(len(calls), 2)
        self.assertEqual(calls[0], calls[1])
        b, calls = self._failing([self._closed(), self._closed(), self._closed()])
        with self.assertRaises(anthropic.APIConnectionError):
            b._create(model="m")
        self.assertEqual(len(calls), 2)          # never twice

    def test_timeout_is_never_retried(self):
        b, calls = self._failing([anthropic.APITimeoutError(
            request=httpx.Request("POST", "https://x"))])
        with self.assertRaises(anthropic.APITimeoutError):
            b._create(model="m")
        self.assertEqual(len(calls), 1)

    def test_slow_failure_is_not_retried(self):
        b, calls = self._failing([self._closed()])
        t = iter([100.0, 101.5])
        with mock.patch.object(cloud_brain.time, "monotonic", lambda: next(t)):
            with self.assertRaises(anthropic.APIConnectionError):
                b._create(model="m")
        self.assertEqual(len(calls), 1)

    def test_terminate_or_second_wake_stops_the_fresh_try(self):
        # Both set the app's _cancel (app._heard_stop, app.restart_for_wake); start_brain
        # hands that event to the brain as brain.cancel.
        b, calls = self._failing([self._closed()])
        b.cancel = threading.Event()
        b.cancel.set()
        with self.assertRaises(anthropic.APIConnectionError):
            b._create(model="m")
        self.assertEqual(len(calls), 1)

    def test_app_hands_its_stop_event_to_the_brain(self):
        src = Path(cloud_brain.__file__).with_name("app.py").read_text(encoding="utf-8")
        self.assertIn('brain = make_brain(self.cfg["llm"], speed=self.cfg.get("speed"))\n'
                      '                    brain.cancel = self._cancel', src)
        self.assertEqual(src.count("self._cancel.set()") >= 2, True)


class SameBehaviourWithKeepAliveOn(unittest.TestCase):
    """The backup brain's head start (backup_warm_after_s), the out-of-credit pause and
    the rest of the Claude brain's tests pass unchanged with keep-alive forced on."""

    def test_brain_suites_with_keepalive_on(self):
        import tests.test_backup_brain as tb
        import tests.test_cloud_brain as tc
        suite = unittest.TestSuite()
        for m in (tb, tc):
            suite.addTests(unittest.defaultTestLoader.loadTestsFromModule(m))
        with mock.patch.dict(speed.DEFAULTS, {"keepalive_s": 60.0}), \
                open(os.devnull, "w") as quiet:
            res = unittest.TextTestRunner(stream=quiet, verbosity=0).run(suite)
        self.assertGreater(res.testsRun, 20)
        self.maxDiff = None
        self.assertEqual([t for _, t in res.failures + res.errors], [])
