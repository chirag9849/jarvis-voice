"""Faults that made Jarvis hang, go deaf, act on half an answer or lose a command (found by
injecting them, 2026-12-25). Local stand-ins only: no internet, no mic, nothing paid."""
import os
import tempfile
import threading
import time
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

import anthropic
import httpx2 as httpx

from jarvis import autostart, cloud_brain, eyes, files, listener, summarize, timing, voiceid
from jarvis.brain import Brain
import test_robustness
import test_timing
from test_timing import events, sse


class Body(httpx.SyncByteStream):
    """The parts of an answer, then an error if the line broke."""
    def __init__(self, parts, error=None):
        self.parts, self.error = parts, error

    def __iter__(self):
        yield from self.parts
        if self.error:
            raise self.error


def pings(gate):
    while not gate.wait(0.05):
        yield b"event: ping\ndata: {\"type\": \"ping\"}\n\n"


class ClaudeTest(unittest.TestCase):
    """The real SDK over a stand-in line. bodies: what each call in turn gets."""

    def brain(self, *bodies, limit=8.0):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        timing.enable({"first_token": True}, Path(tmp.name) / "timing.jsonl")
        self.addCleanup(timing.disable)
        self.gate = threading.Event()              # lets a stuck answer go at the end
        self.addCleanup(self.gate.set)
        self.asked, left = [], list(bodies)

        def handler(req):
            self.asked.append(req)
            got = left.pop(0)
            return got() if callable(got) else httpx.Response(
                200, headers={"content-type": "text/event-stream"}, stream=got)
        client = anthropic.Anthropic(api_key="test", max_retries=0, http_client=httpx.Client(
            transport=httpx.MockTransport(handler)))
        b = cloud_brain.ClaudeBrain({"port": 0, "claude_timeout": limit}, client=client)
        b.speed, b.cancel = {"keepalive_s": 30}, threading.Event()
        self.charged = []
        p = mock.patch.object(cloud_brain.credit, "charge",
                              lambda *a, **k: self.charged.append(k.get("command")))
        p.start()
        self.addCleanup(p.stop)
        return b, client

    def ask(self, b, client):
        """b's answer or error, on a thread of its own so a hang fails the test."""
        out = {}

        def run():
            t = time.perf_counter()
            try:
                out["resp"] = b._create_on(client, dict(test_timing.StreamTest.REQ, timeout=b.timeout))
            except Exception as e:
                out["err"] = e
            out["s"] = time.perf_counter() - t
        th = threading.Thread(target=run, daemon=True)
        th.start()
        th.join(5)
        self.assertFalse(th.is_alive(), "still waiting for Claude")
        return out

    def whole(self):
        return Body([sse(*events())])

    def test_half_a_tool_call_is_never_an_answer(self):
        half = Body([sse(*events()[:7])])          # ends cleanly inside the arguments
        out = self.ask(*self.brain(half, self.whole()))
        self.assertEqual(out["resp"].content[-1].input, {"action": "pause"})
        self.assertEqual(len(self.asked), 2)
        out = self.ask(*self.brain(Body([sse(*events()[:7])]), Body([sse(*events()[:7])])))
        self.assertIsInstance(out["err"], anthropic.APIConnectionError)

    def test_a_line_that_breaks_or_an_empty_answer_gets_one_fresh_try(self):
        broken = Body([sse(*events()[:4])], httpx.RemoteProtocolError("peer closed"))
        for bad in (broken, Body([])):
            out = self.ask(*self.brain(bad, self.whole()))
            self.assertEqual(out["resp"].content[-1].input, {"action": "pause"})
            self.assertEqual(len(self.asked), 2)

    def test_a_stream_of_pings_ends_at_the_limit(self):
        b, client = self.brain(None, limit=0.3)
        self.brain_body(client, lambda: httpx.Response(
            200, headers={"content-type": "text/event-stream"}, stream=Body(pings(self.gate))))
        out = self.ask(b, client)
        self.assertIsInstance(out["err"], anthropic.APITimeoutError)
        self.assertLess(out["s"], 3)

    def brain_body(self, client, make):
        client._client._transport = httpx.MockTransport(lambda req: make())

    def stuck(self):
        """A brain whose call waits for self.gate (as a hung name lookup) and then answers."""
        b, client = self.brain()

        def make():
            self.gate.wait(20)
            return httpx.Response(200, headers={"content-type": "text/event-stream"},
                                  stream=self.whole())
        self.brain_body(client, make)
        return b, client

    def test_terminate_ends_the_wait_and_a_late_answer_is_still_counted(self):
        b, client = self.stuck()
        threading.Timer(0.2, b.cancel.set).start()
        with mock.patch.object(cloud_brain.spend, "_command", "cmd1"):
            out = self.ask(b, client)
        self.assertLess(out["s"], 2)
        self.assertEqual(len(self.charged), 0)
        self.gate.set()
        for _ in range(100):
            if self.charged:
                break
            time.sleep(0.02)
        self.assertEqual(self.charged, ["cmd1"])

    def test_terminate_does_not_end_the_start_up_check(self):
        b, client = self.stuck()
        b._call_timeout = 5
        b.cancel.set()
        threading.Timer(0.3, self.gate.set).start()
        self.assertIn("resp", self.ask(b, client))

    def test_after_terminate_nothing_else_is_asked(self):
        b, _ = self.brain()
        b.claude_ok, b.backup = True, None

        def decide(*a, **k):
            b.cancel.set()
            raise anthropic.APITimeoutError(request=None)
        with mock.patch.object(Brain, "decide", decide):
            self.assertEqual(b._decide("play something", None, {}, {}), ("ignore", {}))

    def test_a_start_without_internet_tries_claude_again_without_a_backup(self):
        b, _ = self.brain()
        b.claude_ok, b.backup = False, None
        with mock.patch.object(b, "_retry_claude") as again:
            with self.assertRaises(RuntimeError):
                b._decide("play something", None, {}, {})
        again.assert_called_once()


class SummaryTest(unittest.TestCase):
    def setUp(self):
        self.gate, self.cancel, self.asked = threading.Event(), threading.Event(), []
        self.addCleanup(self.gate.set)
        summarize.enable({}, client=SimpleNamespace(messages=SimpleNamespace(create=self.create)))
        self.addCleanup(summarize.disable)
        for p in (mock.patch.object(eyes, "_eyes", SimpleNamespace(cancel=self.cancel)),
                  mock.patch("jarvis.credit.charge")):
            p.start()
            self.addCleanup(p.stop)

    def create(self, **kw):
        self.asked.append(kw)
        self.gate.wait(4)
        return SimpleNamespace(content=[SimpleNamespace(type="text", text="About tea.")],
                               usage=None, stop_reason="end_turn")

    def test_terminate_ends_the_wait(self):
        threading.Timer(0.2, self.cancel.set).start()
        t = time.perf_counter()
        with self.assertRaisesRegex(summarize.ClaudeDown, "Stopped"):
            summarize.ask_claude("summary", [{"text": "tea"}])
        self.assertLess(time.perf_counter() - t, 2)

    def test_it_has_its_own_time_limit(self):
        self.gate.set()                    # the shared client's is 8 s, too short for a page
        self.assertEqual(summarize.ask_claude("summary", [{"text": "tea"}]), "About tea.")
        self.assertEqual(self.asked[0]["timeout"], 45.0)


class PortAudio:
    """sounddevice's own rule: closing it when it isn't running is an error."""
    def __init__(self):
        self.on, self.fail = True, 1

    def _terminate(self):
        if not self.on:
            raise RuntimeError("PortAudio not initialized")
        self.on = False

    def _initialize(self):
        if self.fail:
            self.fail -= 1
            raise RuntimeError("the audio service is restarting")
        self.on = True


class MicTest(unittest.TestCase):
    make, begin, look, wait, works = (getattr(test_robustness.HungReadTest, n) for n in (
        "make", "begin", "look", "wait", "works"))

    def test_the_device_list_works_again_after_one_failed_refresh(self):
        pa = PortAudio()
        with mock.patch.object(listener, "sd", pa):
            listener._refresh_devices()
            self.assertFalse(pa.on)
            listener._refresh_devices()
        self.assertTrue(pa.on)

    def test_the_wait_at_sign_in_too(self):
        pa = PortAudio()
        pa.query_hostapis = lambda: [{"name": "Windows WASAPI"}]
        pa.query_devices = lambda: [{"max_input_channels": 1, "hostapi": 0, "name": "Mic"}]
        with mock.patch.dict("sys.modules", sounddevice=pa):
            self.assertFalse(autostart.mic_ready("Mic"))
            self.assertTrue(autostart.mic_ready("Mic"))

    def hung(self, lis, ov):
        with mock.patch.object(listener, "_refresh_devices"):
            self.begin(lis)
            first = lis._thread
            time.sleep(0.2)
            self.look(lis, listener.READ_HUNG_LOOKS + 1)
            self.assertIsNot(lis._thread, first)
            self.assertTrue(self.wait(lambda: len(lis.blocks) > 5))
            return first

    def test_opening_a_mic_that_hangs_is_left_behind(self):
        gate, late, opened = threading.Event(), self.works(), []
        lis, ov = self.make(iter([]))

        def opening():
            opened.append(1)
            if len(opened) == 1:
                gate.wait(20)
                return late
            return self.works()
        lis._open_stream = opening
        self.addCleanup(gate.set)
        first = self.hung(lis, ov)
        gate.set()                             # it opens after all: closed, never listened to
        first.join(5)
        self.assertFalse(first.is_alive())
        self.assertTrue(late.closed)
        self.assertNotIn(first, lis.blocks)

    def test_closing_a_mic_that_hangs_is_left_behind(self):
        gate = threading.Event()
        self.addCleanup(gate.set)
        bad = self.works()
        bad.read = mock.Mock(side_effect=RuntimeError("unplugged"))
        bad.close = lambda: gate.wait(20)
        lis, ov = self.make(iter([bad, self.works()]))
        self.hung(lis, ov)


class DamagedFileTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.dir = Path(tmp.name)

    def test_a_damaged_line_in_the_file_index_is_left_out(self):
        idx = self.dir / "file_index.tsv"
        good = os.path.join("C:" + os.sep, "a", "tea.txt").encode()     # a path of this system
        idx.write_bytes(b"F\t1.0\t" + good + b"\nF\t12\nF\tx\tC:\\b\n\xff\x00\n")
        with mock.patch.object(files, "INDEX", idx), mock.patch.object(files, "SHARED", None):
            f = files.FileIndex()
            self.assertEqual([e[2] for e in f.entries], ["tea.txt"])
            with mock.patch.object(f, "build") as build:
                f.refresh_in_background()
                time.sleep(0.1)
            build.assert_called_once()              # and made again at once

    def test_a_damaged_voiceprint_ends_the_start_only_with_the_voice_check_on(self):
        bad = self.dir / "voiceprint.npz"
        bad.write_bytes(b"PK\x03\x04 cut")
        v = voiceid.VoiceID.__new__(voiceid.VoiceID)
        v.wake_ref = v.cmd_ref = None
        v.threshold, v.wake_floor, v.wake_threshold = 0.5, 0.2, None
        with mock.patch.object(voiceid, "VOICEPRINT", bad):
            v.cfg = {"enabled": False}
            v.load()
            self.assertFalse(v.enrolled)
            v.cfg = {"enabled": True}
            with self.assertRaises(Exception):
                v.load()


if __name__ == "__main__":
    unittest.main()
