"""The second request to a slow Claude (2026-12-25): no first token after second_try_after_s,
the same question once more; the first whole answer wins and the other is closed.

Fake clients and a server on this PC only (no network, no key, nothing billed); short times,
and every answer waits on an event, so no test depends on how fast this PC is."""
import json
import socket
import tempfile
import threading
import time
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

import anthropic
import httpx2

from jarvis import cloud_brain, credit, spend, timing
from jarvis.config import DEFAULTS

from test_stress_helpers import quiet_logs

AFTER = 0.1              # the tests' second_try_after_s
REQ = dict(model="claude-haiku-5-5", max_tokens=50, messages=[{"role": "user", "content": "x"}])
REQUEST = httpx2.Request("POST", "https://x")


def answer(tokens=300, stop="tool_use", name="media", args=None):
    usage = SimpleNamespace(input_tokens=tokens, output_tokens=30, cache_read_input_tokens=3000,
                            cache_creation_input_tokens=0)
    args = args or {"action": "play", "app": "netflix"}
    return SimpleNamespace(stop_reason=stop, usage=usage,
                           content=[SimpleNamespace(type="tool_use", name=name, input=args)])


def refused():
    return anthropic.APIConnectionError(request=REQUEST)


class Scripted:
    """messages.create: the n-th call waits for its gate, then answers or raises."""

    def __init__(self, *turns):
        self.turns = [t if isinstance(t, tuple) else (None, t) for t in turns]
        self.calls, self.lock = [], threading.Lock()
        self.messages = self

    def create(self, **req):
        with self.lock:
            gate, out = self.turns[min(len(self.calls), len(self.turns) - 1)]
            self.calls.append(req)
        if gate is not None:
            gate.wait(5)
        if isinstance(out, BaseException):
            raise out
        return out


class Base(unittest.TestCase):
    def setUp(self):
        quiet_logs(self)
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        d = self.dir = Path(tmp.name)
        for p in (mock.patch.object(credit, "FILE", d / "credit.json"),
                  mock.patch.object(cloud_brain, "_user_env_key", lambda: "")):
            p.start()
            self.addCleanup(p.stop)
        spend.enable({}, ledger=d / "spend.jsonl", state=d / "state.json", command_log=d / "c.jsonl")
        self.addCleanup(spend.disable)

    def brain(self, client, after=AFTER, timeout=5.0, **cfg):
        b = cloud_brain.ClaudeBrain({"port": 0, "claude_model": "claude-haiku-5-5",
                                     "second_try_after_s": after, "claude_timeout": timeout, **cfg},
                                    client=client)
        b.cancel = threading.Event()
        return b

    def gate(self) -> threading.Event:
        e = threading.Event()
        self.addCleanup(e.set)
        return e

    def rows(self):
        return sorted((r["purpose"], r["units"]["in"], r["units"]["cache_read"], r["units"]["out"])
                      for r in spend.read_ledger(self.dir / "spend.jsonl"))

    def over(self, *names) -> bool:
        """The requests' threads are over."""
        names = names or ("claude-call",)
        until = time.monotonic() + 4
        while time.monotonic() < until:
            if not any(t.name in names for t in threading.enumerate()):
                return True
            time.sleep(0.01)
        return False

    def later(self, s: float, gate: threading.Event) -> None:
        t = threading.Timer(s, gate.set)
        t.start()
        self.addCleanup(t.cancel)


class SecondRequestTest(Base):
    def test_defaults(self):
        self.assertEqual(DEFAULTS["llm"]["second_try_after_s"], 3.0)
        b = cloud_brain.ClaudeBrain({"port": 0}, client=Scripted(answer()))
        self.assertEqual(b.second_try_after, 3.0)

    def test_not_for_the_start_up_check_or_the_quick_retry(self):
        for name in ("_call_timeout", "limit"):
            gate = self.gate()
            c = Scripted((gate, answer()))
            b = self.brain(c)
            self.later(0.4, gate)
            if name == "limit":
                cloud_brain._STATE.limit = 3.0
                self.addCleanup(setattr, cloud_brain._STATE, "limit", None)
            else:
                b._call_timeout = 30.0
            b._ask_on(c, dict(REQ))
            self.assertEqual(len(c.calls), 1, name)

    def test_a_cut_off_answer_waits_for_the_other(self):
        first, second = self.gate(), self.gate()
        half = answer(stop="max_tokens")
        c = Scripted((first, half), (second, answer()))
        b = self.brain(c)
        self.later(0.3, first)
        self.later(0.6, second)
        self.assertEqual(b._ask_on(c, dict(REQ)).stop_reason, "tool_use")
        self.assertEqual(len(c.calls), 2)
        c = Scripted((self.opened(0.3), half), (self.opened(0.4), RuntimeError("broke")))
        self.assertIs(self.brain(c)._ask_on(c, dict(REQ)), half)     # nothing better: the caller asks again

    def opened(self, s: float) -> threading.Event:
        gate = self.gate()
        self.later(s, gate)
        return gate


class FailureTest(Base):

    def test_no_fallback_after_two_requests(self):
        gate = self.gate()
        direct = Scripted((gate, refused()), refused())
        fallback = Scripted(answer())
        b = self.brain(direct, claude_fallback_url="https://x/anthropic",
                       claude_connect_timeout_s=-0.4)        # second request at AFTER
        b.fallback_client = fallback
        self.later(0.4, gate)
        with self.assertRaises(anthropic.APIConnectionError):
            b._create(**REQ)
        self.assertEqual((len(direct.calls), len(fallback.calls)), (2, 0))


def sse(*events) -> bytes:
    return "".join(f"event: {e['type']}\ndata: {json.dumps(e)}\n\n" for e in events).encode()


START = sse({"type": "message_start", "message": {
    "id": "m", "type": "message", "role": "assistant", "model": "claude-haiku-5-5", "content": [],
    "stop_reason": None, "stop_sequence": None,
    "usage": {"input_tokens": 1000, "cache_read_input_tokens": 500,
              "cache_creation_input_tokens": 0, "output_tokens": 2}}})
BLOCK = sse({"type": "content_block_start", "index": 0,
             "content_block": {"type": "text", "text": ""}},
            {"type": "content_block_delta", "index": 0, "delta": {"type": "text_delta", "text": "Hi"}})
REST = sse({"type": "content_block_stop", "index": 0},
           {"type": "message_delta", "delta": {"stop_reason": "end_turn", "stop_sequence": None},
            "usage": {"output_tokens": 30}},
           {"type": "message_stop"})
PING = sse({"type": "ping"})


class StreamTest(Base):
    """The real SDK on real lines to a server here."""

    def setUp(self):
        super().setUp()
        timing.enable({}, self.dir / "timing.jsonl")
        self.addCleanup(timing.disable)

    def client(self, *scripts):
        """The n-th connection gets the n-th script: bytes are sent, a float waits; "ping" pings
        until the client hangs up, which sets closed[n]."""
        srv = socket.create_server(("127.0.0.1", 0))
        self.addCleanup(srv.close)
        self.lines, self.closed = 0, [threading.Event() for _ in scripts]

        def serve(line, script, closed):
            with line:
                got = b""
                while b"\r\n\r\n" not in got:
                    got += line.recv(65536)
                head, _, body = got.partition(b"\r\n\r\n")
                size = int(next(h.split(b":")[1] for h in head.lower().split(b"\r\n")
                                if h.startswith(b"content-length")))
                while len(body) < size:
                    body += line.recv(65536)
                try:
                    line.sendall(b"HTTP/1.1 200 OK\r\ncontent-type: text/event-stream\r\n"
                                 b"connection: close\r\n\r\n")
                    for p in script:
                        if p == "ping":
                            until = time.monotonic() + 8
                            while time.monotonic() < until:
                                line.sendall(PING)
                                time.sleep(0.03)
                        else:
                            time.sleep(p) if isinstance(p, float) else line.sendall(p)
                except OSError:
                    closed.set()

        def accept():
            for script, closed in zip(scripts, self.closed):
                try:
                    line, _ = srv.accept()
                except OSError:
                    return
                self.lines += 1
                threading.Thread(target=serve, args=(line, script, closed), daemon=True).start()
        threading.Thread(target=accept, daemon=True).start()
        c = anthropic.Anthropic(api_key="test", max_retries=0,
                                base_url=f"http://127.0.0.1:{srv.getsockname()[1]}")
        self.addCleanup(c.close)
        return c

    def test_an_answer_that_has_begun_gets_no_second_request(self):
        c = self.client([START, BLOCK, 0.6, REST])
        resp = self.brain(c, after=0.3)._ask_on(c, dict(REQ))
        self.assertEqual((resp.usage.output_tokens, self.lines), (30, 1))

    def test_the_loser_is_closed_at_once_and_its_tokens_counted(self):
        c = self.client([START, "ping"], [START, BLOCK, REST])
        spend.set_command("c1")
        self.addCleanup(spend.end_command)
        b = self.brain(c, after=0.3)
        resp = b._ask_on(c, dict(REQ))
        self.assertEqual(resp.usage.output_tokens, 30)
        self.assertTrue(self.closed[0].wait(1.5), "the loser's line stayed open")
        self.assertTrue(self.over())
        self.assertEqual(self.rows(), [("brain", 1000, 500, 2)])   # the winner: _count, not here
        self.assertEqual(spend.read_ledger(self.dir / "spend.jsonl")[0]["command"], "c1")

    def test_a_loser_with_no_token_counts_is_an_estimate(self):
        c = self.client(["ping"], [START, BLOCK, REST])
        b = self.brain(c, after=0.3)
        b._ask_on(c, dict(REQ))
        self.assertTrue(self.closed[0].wait(1.5))
        self.assertTrue(self.over())
        self.assertEqual(self.rows(), [("brain (estimate)", 1000, 500, 0)])

    def test_stop_closes_both(self):
        c = self.client([START, "ping"], [START, "ping"])
        b = self.brain(c)
        threading.Timer(0.6, b.cancel.set).start()
        with mock.patch.object(cloud_brain, "LEFT_S", 0.2), \
                self.assertRaises(anthropic.APITimeoutError):
            b._ask_on(c, dict(REQ))
        self.assertEqual(self.lines, 2)
        for closed in self.closed:
            self.assertTrue(closed.wait(2), "a line stayed open")
        self.assertTrue(self.over())
        self.assertEqual(self.rows(), [("brain", 1000, 500, 2)] * 2)


if __name__ == "__main__":
    unittest.main()
