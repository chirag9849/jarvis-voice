"""ElevenLabs Scribe v3 Live (realtime) as the cloud hearing (2026-11-18; owner: "1.5 seconds
is too much"). The socket opens at the wake, audio goes from the start of speech, the commit
at its end; _finish waits for the committed text. Also the lead's hedge rule: Whisper and
Parakeet agreeing on fixed command words don't wait for Scribe.

A fake websocket only: nothing here touches the network, the mic, the GPU, the registry
key, data/ or his windows. Threads wait on Events / joins with generous bounds."""
import base64
import json
import logging
import queue
import tempfile
import threading
import time
import unittest
from collections import deque
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

import numpy as np

from jarvis import listener, scribe, spend, voicelog
from jarvis.speechmodels import OnDemand
from jarvis.listener import Listener


# No test here may open a real ElevenLabs socket (review 2026-11-18): the real connector is
# replaced for the whole module, and its use fails the module.
_NO_SOCKET = mock.patch.object(scribe, "ws_connect",
                               side_effect=AssertionError("a test tried a real socket"))


def setUpModule():
    _NO_SOCKET.start()


def tearDownModule():
    used = _NO_SOCKET.target.ws_connect.called
    _NO_SOCKET.stop()
    if used:
        raise AssertionError("a test called the real scribe.ws_connect")

# Made up; must never reach a log or URL. Built at run time so secret scanners never flag it.
KEY = "sk_" + "test_live_" + "5e4d3c2b1a09f8e7d6c5b4a3"
WAIT = 5.0           # an upper bound; every wait below normally ends in milliseconds
CFG = {"cloud": "elevenlabs", "cloud_mode": "realtime", "cloud_live_model": "scribe_v3_live",
       "cloud_live_url": scribe.LIVE_URL, "cloud_language": "en", "cloud_live_wait": WAIT,
       "cloud_live_open_timeout": 2.0, "cloud_live_idle": 10.0, "cloud_keepalive": 0,
       "cloud_rest": 120, "cloud_app_terms": list(scribe.APP_TERMS),
       "cloud_max_keyterms": 50}
REPLY = "Open Think School on YouTube."


def block(amp=0.3, n=listener.BLOCK):
    t = np.arange(n) / listener.RATE
    return (amp * np.sin(2 * np.pi * 220 * t)).astype(np.float32)


def wait_for(cond, timeout=WAIT):
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        if cond():
            return True
        time.sleep(0.005)
    return cond()


# ------------------------------------------------------------------ a fake ElevenLabs
class FakeWS:
    """One websocket: the messages Jarvis sent, and an inbox the receiver reads."""

    def __init__(self, server, url, headers):
        self.server, self.url, self.headers = server, url, headers
        self.sent: list[dict] = []
        self.inbox: queue.Queue = queue.Queue()
        self.closed = threading.Event()
        self.close_code = None

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        self.close()
        return False

    def push(self, msg):
        self.inbox.put(msg)

    def drop(self):
        """The server closes the socket (a network drop)."""
        self.close_code = 1011
        self.inbox.put(None)

    def send(self, raw):
        if self.closed.is_set() or self.close_code == 1011:
            raise ConnectionError("the socket is closed")
        m = json.loads(raw)
        self.sent.append(m)
        self.server.on_message(self, m)

    def __iter__(self):
        while True:
            item = self.inbox.get()
            if item is None:
                return
            yield json.dumps(item, ensure_ascii=False)

    def close(self):
        if not self.closed.is_set():
            self.close_code = self.close_code or 1000
            self.closed.set()
            self.inbox.put(None)

    def audio(self) -> bytes:
        return b"".join(base64.b64decode(m["audio_base_64"]) for m in self.sent)

    def commits(self) -> int:
        return sum(1 for m in self.sent if m["commit"])


class HandshakeRefused(Exception):
    """Like websockets' InvalidStatus: .response.status_code / .body."""

    def __init__(self, status, body):
        super().__init__(f"server rejected WebSocket connection: HTTP {status}")
        self.response = SimpleNamespace(status_code=status, body=json.dumps(body).encode())


class FakeServer:
    """connect(url, headers, timeout) in the shape of scribe.ws_connect.
    gate: the open waits for it (a slow open). hold: the answer waits for it (a slow
    answer). fail: raised on open. on_open(ws), on_audio(ws, msg): extra behaviour."""

    def __init__(self, reply=REPLY):
        self.reply = reply
        self.sockets: list[FakeWS] = []
        self.gate = self.hold = self.fail = None
        self.on_open = self.on_audio = None

    def connect(self, url, headers, timeout):
        if self.gate is not None:
            self.gate.wait(WAIT)
        if self.fail is not None:
            raise self.fail
        ws = FakeWS(self, url, dict(headers))
        self.sockets.append(ws)
        ws.push({"message_type": "session_started", "session_id": "s1", "config": {}})
        if self.on_open is not None:
            self.on_open(ws)
        return ws

    def on_message(self, ws, m):
        if m["audio_base_64"] and self.on_audio is not None:
            self.on_audio(ws, m)
        if m["commit"]:
            def answer():
                if self.hold is not None:
                    self.hold.wait(WAIT)
                ws.push({"message_type": "partial_transcript", "text": self.reply})
                ws.push({"message_type": "committed_transcript", "text": self.reply})
            if self.hold is None:
                answer()
            else:
                threading.Thread(target=answer, daemon=True).start()


class LogCatcher(logging.Handler):
    def __init__(self):
        super().__init__(logging.DEBUG)
        self.lines = []

    def emit(self, record):
        line = record.getMessage()
        if record.exc_info:
            line += logging.Formatter().formatException(record.exc_info)
        self.lines.append(line)

    def text(self):
        return "\n".join(self.lines)


class Base(unittest.TestCase):
    """spend on with temp files (ledger, pause state); logs caught; never the real key."""

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.dir = Path(tmp.name)
        self.logs = LogCatcher()
        lg = logging.getLogger("jarvis")
        level = lg.level
        lg.setLevel(logging.DEBUG)
        lg.addHandler(self.logs)
        self.addCleanup(lambda: (lg.removeHandler(self.logs), lg.setLevel(level)))
        for p in (mock.patch.object(scribe, "find_key", return_value=""),
                  *(mock.patch.object(spend, n, getattr(spend, n))
                    for n in ("LEDGER", "STATE", "COMMAND_LOG"))):
            p.start()
            self.addCleanup(p.stop)
        self.toasts = []
        spend.enable({"usd_to_inr": 88}, ledger=self.dir / "spend.jsonl",
                     state=self.dir / "spend_state.json",
                     command_log=self.dir / "command_log.jsonl",
                     notify=lambda *a: self.toasts.append(a))
        self.addCleanup(spend.disable)
        self.server = FakeServer()
        self.addCleanup(self.release)

    def release(self):
        for ev in (self.server.gate, self.server.hold):
            if ev is not None:
                ev.set()

    def make_scribe(self, **cfg):
        return scribe.Scribe(dict(CFG, **cfg), key=KEY, session=mock.Mock(),
                             connect=self.server.connect)

    def ledger(self):
        return spend.read_ledger(self.dir / "spend.jsonl")


# ------------------------------------------------------------------ the session alone
class LiveSession(Base):
    def test_url_header_and_keyterm_limits(self):
        sc = self.make_scribe()
        url = sc.live_url_for(["Jarvis", "Think School"])
        self.assertTrue(url.startswith("wss://api.elevenlabs.io/v1/speech-to-text/realtime?"))
        for part in ("model_id=scribe_v3_live", "audio_format=pcm_16000",
                     "commit_strategy=manual", "language_code=en", "keyterms=Jarvis",
                     "keyterms=Think+School"):
            self.assertIn(part, url)
        self.assertNotIn(KEY, url)
        long = ["x" * 21, "Dhruv Rathee"] + [f"Name {i}" for i in range(60)]
        terms = scribe.live_keyterms(long)
        self.assertEqual(terms[0], "Dhruv Rathee")
        self.assertEqual(len(terms), 50)
        self.assertTrue(all(len(t) <= 20 for t in terms))

    def test_the_default_lets_it_detect_the_language(self):
        # Design note: "en" dropped the Hindi words of "Hey Jarvis, gaana band
        # karo" ("Hey, Jarvis, ."). The default now sends no language_code.
        from jarvis.config import DEFAULTS
        self.assertEqual(DEFAULTS["stt"]["cloud_language"], "")
        cfg = {k: v for k, v in CFG.items() if k != "cloud_language"}
        sc = scribe.Scribe(cfg, key=KEY, session=mock.Mock(), connect=self.server.connect)
        self.assertNotIn("language_code", sc.live_url_for(["Jarvis"]))
        sc = self.make_scribe(cloud_language="")
        self.assertNotIn("language_code", sc.live_url_for(["Jarvis"]))

    def test_blocks_wait_for_a_slow_open_and_go_out_in_order(self):
        self.server.gate = threading.Event()
        sc = self.make_scribe()
        call = sc.open_live(SimpleNamespace(known_names=lambda: ["Think School"]))
        blocks = [block(0.05 + 0.02 * i) for i in range(12)]   # ~1 s, all different
        for b in blocks:
            call.feed(b)                     # never waits, though nothing is open yet
        call.finish()
        self.assertFalse(call.done)
        self.server.gate.set()               # the socket opens now
        self.assertTrue(call.wait(WAIT))
        self.assertEqual(call.text, REPLY)
        self.assertIsNone(call.error)
        self.assertGreaterEqual(call.ms, 0)
        ws = self.server.sockets[0]
        self.assertEqual(ws.audio(), scribe.pcm16(np.concatenate(blocks)))
        self.assertTrue(ws.sent[-1]["commit"])
        self.assertEqual(ws.commits(), 1)
        self.assertTrue(all(m["sample_rate"] == 16000 and
                            m["message_type"] == "input_audio_chunk" for m in ws.sent))
        # a backlog goes out in messages of 0.5 s at most
        self.assertTrue(all(len(base64.b64decode(m["audio_base_64"])) <= scribe.LIVE_MSG_BYTES
                            for m in ws.sent))
        self.assertEqual(ws.headers, {"xi-api-key": KEY})
        self.assertIn("keyterms=Think+School", ws.url)
        call.close()
        self.assertTrue(ws.closed.wait(WAIT))
        self.assertTrue(call._thread.join(WAIT) is None and not call._thread.is_alive())
        self.assertAlmostEqual(call.seconds, 12 * listener.BLOCK / 16000)

    def test_each_session_is_one_ledger_line_at_the_realtime_price(self):
        sc = self.make_scribe()
        call = sc.open_live(SimpleNamespace(known_names=lambda: []))
        call.feed(block(n=32000))                       # 2 s
        call.finish()
        self.assertTrue(call.wait(WAIT))
        call.command = "20261118-014500-001"
        call.close()
        call._thread.join(WAIT)
        (line,) = self.ledger()
        self.assertEqual((line["api"], line["model"], line["purpose"], line["command"]),
                         ("elevenlabs", "scribe_v3_live", "hearing", "20261118-014500-001"))
        self.assertEqual(line["units"], {"seconds": 2.0, "keyterms": len(scribe.APP_TERMS)})
        self.assertAlmostEqual(line["usd"], 2.0 * 0.30 / 3600, places=8)
        self.assertAlmostEqual(sc.sent_today(), 2.0)
        self.assertAlmostEqual(spend.scribe_cost(3600, "scribe_v3_live", 5), 0.30)
        self.assertAlmostEqual(spend.scribe_cost(3600, "scribe_v3_live"), 0.22)
        self.assertAlmostEqual(spend.scribe_cost(3600, "scribe_v3", 5), 0.25)  # batch as before

    def test_a_socket_drop_mid_command_is_a_failure_not_out_of_credit(self):
        self.server.on_audio = lambda ws, m: ws.drop()
        call = self.make_scribe().open_live()
        call.feed(block())
        call.feed(block())
        call.finish()
        self.assertTrue(call.wait(WAIT))
        self.assertIn("connection", str(call.error))
        self.assertEqual(call.text, "")
        self.assertFalse(spend.paused("elevenlabs"))

    def test_quota_exceeded_pauses_elevenlabs_and_nothing_opens_after(self):
        self.server.on_open = lambda ws: ws.push(
            {"message_type": "quota_exceeded", "error": "This request exceeds your quota."})
        sc = self.make_scribe()
        call = sc.open_live()
        call.feed(block())
        call.finish()
        self.assertTrue(call.wait(WAIT))
        self.assertIn("out of credit", str(call.error))
        self.assertTrue(spend.paused("elevenlabs"))
        self.assertEqual(len(self.toasts), 1)
        nxt = sc.open_live()
        self.assertTrue(nxt.wait(WAIT))
        self.assertEqual(nxt.skipped, "paused or resting")
        self.assertEqual(len(self.server.sockets), 1)       # no new socket while paused

    def test_rate_limits_and_server_errors_are_not_out_of_credit(self):
        for msg in ({"message_type": "rate_limited", "error": "Too many requests"},
                    {"message_type": "resource_exhausted", "error": "busy"},
                    {"message_type": "transcriber_error", "error": "oops"}):
            with self.subTest(msg=msg["message_type"]):
                self.server.on_open = lambda ws, msg=msg: ws.push(msg)
                call = self.make_scribe().open_live()
                call.feed(block())
                call.finish()
                self.assertTrue(call.wait(WAIT))
                self.assertIn(msg["message_type"], str(call.error))
                self.assertFalse(spend.paused("elevenlabs"))

    def test_a_refused_open_pauses_only_for_billing(self):
        cases = ((402, {"detail": {"status": "payment_required", "message": "Pay"}}, True),
                 (429, {"detail": {"status": "too_many_concurrent_requests"}}, False),
                 (503, {"detail": "unavailable"}, False),
                 (401, {"detail": {"status": "invalid_api_key"}}, False))
        for status, body, billing in cases:
            with self.subTest(status=status):
                spend.resume("elevenlabs")
                self.server.fail = HandshakeRefused(status, body)
                call = self.make_scribe().open_live()
                call.feed(block())
                call.finish()
                self.assertTrue(call.wait(WAIT))
                self.assertIn(f"HTTP {status}", str(call.error))
                self.assertEqual(spend.paused("elevenlabs"), billing)
                self.assertNotIn(KEY, str(call.error))
        self.server.fail = TimeoutError()
        call = self.make_scribe().open_live()
        self.assertTrue(call.wait(WAIT))
        self.assertIn("couldn't connect (TimeoutError)", str(call.error))

    def test_a_refused_connection_keeps_the_windows_code_and_host(self):
        e = OSError(13, f"no socket for {KEY}", None, 10013)
        e.winerror = 10013                      # Linux drops the 4th argument
        self.assertEqual(type(e), PermissionError)
        self.server.fail = e
        sc = self.make_scribe()
        call = sc.open_live()
        self.assertTrue(call.wait(WAIT))
        host = scribe.urlsplit(sc.live_url).hostname
        self.assertEqual(str(call.error),
                         f"couldn't connect (PermissionError), WinError 10013, {host}")

    def test_cancel_closes_at_once_and_a_late_answer_is_ignored(self):
        self.server.hold = threading.Event()
        call = self.make_scribe().open_live()
        call.feed(block())
        call.finish()
        self.assertTrue(wait_for(lambda: self.server.sockets and
                                 self.server.sockets[0].commits() == 1))
        call.cancel("terminate")
        self.assertTrue(call.done)
        self.assertTrue(call.cancelled)
        self.assertIn("cancelled (terminate)", str(call.error))
        ws = self.server.sockets[0]
        self.assertTrue(ws.closed.wait(WAIT))
        self.server.hold.set()                     # the answer comes after: ignored
        call._thread.join(WAIT)
        self.assertEqual(call.text, "")
        call.feed(block())                         # after a cancel: nothing queued
        self.assertEqual(call._q.qsize(), 0)

    def test_an_unused_socket_closes_and_opens_again_with_the_speech(self):
        call = self.make_scribe(cloud_live_idle=0.05).open_live()
        self.assertTrue(wait_for(lambda: self.server.sockets and
                                 self.server.sockets[0].closed.is_set()))
        self.assertEqual(self.server.sockets[0].sent, [])
        call.feed(block())
        call.finish()
        self.assertTrue(call.wait(WAIT))
        self.assertEqual(call.text, REPLY)
        self.assertEqual(len(self.server.sockets), 2)
        call.close()

    def test_no_speech_in_it_is_an_empty_answer(self):
        self.server.on_message = lambda ws, m: ws.push(
            {"message_type": "insufficient_audio_activity", "error": "No speech"}) \
            if m["commit"] else None
        call = self.make_scribe().open_live()
        call.feed(block(0.02))
        call.finish()
        self.assertTrue(call.wait(WAIT))
        self.assertEqual((call.text, call.error), ("", None))
        call.close()

    def test_batch_mode_opens_no_socket_and_keeps_warm_as_before(self):
        sc = self.make_scribe(cloud_mode="batch")
        self.assertFalse(sc.live)
        self.assertEqual(sc.wait_s, 1.5)
        self.assertTrue(self.make_scribe().live)
        self.assertEqual(self.make_scribe().wait_s, WAIT)
        self.assertEqual(scribe.Scribe({}, key=KEY, session=mock.Mock()).wait_s, 0.8)
        with mock.patch.object(threading, "Thread") as th:
            self.make_scribe().start()              # realtime: nothing to keep warm
            th.assert_not_called()


# ------------------------------------------------------------------ the hedge rule
class HindiLettersChoice(unittest.TestCase):
    """What Scribe wrote for batch 1's Hinglish lines once it detected the language
    (2026-11-18 03:05, the owner's own clips)."""
    GAANA = "ए जार्विस गाना "             "बंद करो।"          # e jarvis gaana band karo
    MIXED = "अरे, Jarvis, वो Sidemen वाला "             "video चला दो।"          # are, Jarvis, vo Sidemen ...

    def hear(self, cloud, whisper):
        return scribe.choose(cloud, (whisper, whisper.lower()),
                             {"whisper": whisper, "parakeet": whisper.lower(),
                              "streaming": "", "hindi": ""})

    def test_hindi_letters_are_the_hindi_line_and_english_stays_main(self):
        for cloud, whisper in ((self.GAANA, "Please stop singing"),
                               (self.MIXED, "I will play the side wind video")):
            c = self.hear(cloud, whisper)
            self.assertEqual((c.text, c.hindi, c.won), (whisper, cloud, "whisper"))

    def test_no_english_hearing_uses_its_roman_letters(self):
        c = scribe.choose(self.MIXED, ("", ""), {"whisper": "", "parakeet": "",
                                                 "streaming": "", "hindi": ""})
        self.assertEqual(c.won, "scribe")
        self.assertIn("jarvis, vo sidemen vala video chala do", c.text.lower())
        self.assertEqual(c.hindi, self.MIXED)


class Hedge(unittest.TestCase):
    def test_agreeing_fixed_command_words_need_no_wait(self):
        for w, p in (("Pause the video.", "pause the video"),
                     ("Full screen", "full screen."),
                     ("Uh, play Netflix.", "play netflix"),
                     ("Shut down.", "shut down"),
                     ("Make my third monitor my primary monitor.",
                      "make my third monitor my primary monitor"),
                     ("Turn the volume down a bit.", "turn the volume down a bit")):
            with self.subTest(w=w):
                self.assertTrue(scribe.local_is_enough(w, p))

    def test_disagreement_a_name_or_a_made_up_text_waits(self):
        for w, p in (("Pause the video.", "pass the video"),
                     ("Play Kesariya.", "play kesariya"),
                     ("Open Think School on YouTube.", "open think school on youtube"),
                     ("Thank you.", "thank you"),
                     ("", ""),
                     ("Play some lo-fi music.", "play some lo fi music")):
            with self.subTest(w=w):
                self.assertFalse(scribe.local_is_enough(w, p))


# ------------------------------------------------------------------ through the listener
class FakeWake:
    def __init__(self):
        self.score = 0.0

    def predict(self, x):
        return {"hey_jarvis": self.score}

    def reset(self):
        pass


class FakePersonal:
    threshold, gate, play_gate = 0.9, 0.03, 0.03

    def __init__(self):
        self.mine, self.last = 0.0, None

    def score(self, x):
        return self.mine

    def reset(self):
        pass


class FakeOnline:
    def __init__(self):
        self.text = ""

    def create_stream(self):
        return SimpleNamespace(accept_waveform=lambda rate, x: None, input_finished=lambda: None)

    def is_ready(self, s):
        return False

    def get_result(self, s):
        return self.text


class FakeVAD:
    speech = False

    def reset(self):
        pass

    def accept_waveform(self, x):
        pass

    def is_speech_detected(self):
        return self.speech

    def empty(self):
        return True

    def pop(self):
        pass


class FakeFinal:
    """Parakeet: the queued texts in turn. gates: per decode, an Event it waits for
    first (a slow decode)."""

    def __init__(self, *texts):
        self.texts = list(texts)
        self.gates: list = []
        self.decodes = 0

    def create_stream(self):
        return SimpleNamespace(accept_waveform=lambda rate, a: None,
                               result=SimpleNamespace(text=""))

    def decode_stream(self, st):
        n, self.decodes = self.decodes, self.decodes + 1
        if n < len(self.gates) and self.gates[n] is not None:
            self.gates[n].wait(WAIT)
        st.result.text = self.texts.pop(0) if self.texts else ""


class FakePC:
    taken = None

    def playing(self):
        return False

    def media_playing(self):
        return False

    def mic_taken(self):
        return self.taken


class FakeWhisper:
    """Whisper's face: `shared` = one server for both passes. Records the passes in order
    and whether two ran at once; hi_texts / hi_gates: per Hindi call, its answer and an
    Event it waits for first."""
    ready = True

    def __init__(self, en="Open things school on YouTube.", shared=False, hi_texts=(),
                 hi_gates=(), on_demand=False, load_gate=None):
        self.cfg = {"hindi": True, "timeout": 3.0, "hindi_timeout": 0.2}
        self.en, self.shared = en, shared
        # The Hindi server on demand (owner 02:46): want_hindi loads it; load_gate: an
        # Event the load waits for (a slow start).
        self.hindi_on_demand, self.hindi_ready = on_demand, not on_demand
        self.wants: list[str] = []
        self.load_gate = load_gate
        self.hi_texts, self.hi_gates = list(hi_texts), list(hi_gates)
        self.calls: list[str] = []
        self.overlap = False
        self._busy = 0
        self._lock = threading.Lock()

    def want_hindi(self, why):
        self.wants.append(why)
        loaded = threading.Event()

        def load():
            if self.load_gate is not None:
                self.load_gate.wait(WAIT)
            self.hindi_ready = True
            loaded.set()
        threading.Thread(target=load, daemon=True).start()
        return loaded

    def transcribe(self, audio, timeout=None, language=None):
        with self._lock:
            n = sum(1 for c in self.calls if c == "hi")
            self.calls.append(language or "en")
            self._busy += 1
            self.overlap = self.overlap or self._busy > 1
        try:
            if language != "hi":
                return self.en
            if n < len(self.hi_gates) and self.hi_gates[n] is not None:
                self.hi_gates[n].wait(WAIT)
            return self.hi_texts[n] if n < len(self.hi_texts) else ""
        finally:
            with self._lock:
                self._busy -= 1


class ListenerBase(Base):
    def make(self, whisper="Open things school on YouTube.",
             parakeet=("open think cool on youtube",), dry_run=False, wh=None, **cfg):
        self.sc = self.make_scribe(**cfg)
        self.handled = []
        self.wh = wh if wh is not None else FakeWhisper(whisper)
        self.app = SimpleNamespace(
            scribe=self.sc, whisper=self.wh, dry_run=dry_run, follow_up=None,
            memory=SimpleNamespace(known_names=lambda: ["Think School"]),
            handle=lambda text, meta: self.handled.append((text, meta)),
            wake_ended=mock.Mock(), cancel_follow_up=mock.Mock(), request_stop=mock.Mock(),
            restart_for_wake=mock.Mock(return_value=False), duck_for_wake=mock.Mock(),
            command_in_flight=mock.Mock(), command_dropped=mock.Mock())
        lis = Listener.__new__(Listener)
        lis.cfg = {"wake": {}}
        lis.state = "idle"
        lis._running = True
        lis._ring = deque(maxlen=21)
        lis._stock_recent = deque(maxlen=6)
        lis.wake, lis.wake_name, lis.threshold = FakeWake(), "hey_jarvis", 0.3
        lis.personal = FakePersonal()
        lis.stop_model = None
        lis.overlay = mock.Mock()
        lis.voice = SimpleNamespace(score_wake=lambda a: 0.7, score_cmd=lambda a: 0.5,
                                    wake_is_plausible=lambda v, **k: True,
                                    accept=lambda *a: (True, 1.0),
                                    probably_owner=lambda v: False)
        lis.pc_sound = FakePC()
        lis.online, lis.vad = FakeOnline(), FakeVAD()
        lis.final = FakeFinal(*parakeet)
        lis.stt = {"no_speech_timeout": 30, "max_command": 30}
        lis.stop_word = "terminate"
        lis._app = self.app
        lis._wake_voice, lis._wake_s = 0.7, 1.6
        lis._wake_meta = {"stock": 0.5, "personal": 0.99, "voice": 0.7, "echo": "voice",
                          "strong": True, "unsure": False}
        lis._wake_clip = block(n=16000)
        lis._check_model_file = lambda now: None
        lis._last_wake, lis._mic_hint_at = 0.0, float("-inf")   # hint never shown yet
        lis.voicelog = voicelog.VoiceLog(self.dir / "voice_log", sync=True)
        self.lis = lis
        self.addCleanup(lambda: (lis._close_live("test over"), lis._cancel_flight("test over")))
        return lis

    def wake(self):
        self.lis._begin(0.7, 1.6)
        self.lis._last_wake = time.monotonic() - 10.0     # a second wake may count

    def speak(self, quiet=10, loud=6, amp=0.3, words="open think school"):
        lis = self.lis
        lis.vad.speech = False
        for _ in range(quiet):
            lis._step(block(0.002), self.app)              # before he speaks
        lis.vad.speech, lis.online.text = True, words
        for _ in range(loud):
            lis._step(block(amp), self.app)

    def end(self):
        """The end of speech: the commit goes out, _finish runs; wait for it."""
        lis = self.lis
        lis.vad.speech = False
        before = lis._finisher
        lis._step(block(0.002), self.app)
        self.assertIsNot(lis._finisher, before)    # _finish started (it may be done already)
        lis._finisher.join(WAIT)
        self.assertFalse(lis._finisher.is_alive())

    def live_words(self, words):
        """Scribe's live text while he talks."""
        self.server.on_audio = lambda ws, m: ws.push({"message_type": "partial_transcript", "text": words})

    def heard_live(self):
        until = time.monotonic() + WAIT
        while not self.lis._live.partial and time.monotonic() < until:
            time.sleep(0.01)

    def rows(self):
        f = self.dir / "voice_log" / "index.jsonl"
        return [json.loads(x) for x in f.read_text("utf-8").splitlines()] if f.exists() else []


class ThroughTheListener(ListenerBase):
    def test_a_command_streams_from_the_start_of_speech_and_scribe_wins(self):
        lis = self.make()
        self.wake()
        live = lis._live
        self.assertIsNotNone(live)
        lis.vad.speech = False
        for _ in range(10):
            lis._step(block(0.002), self.app)
        self.assertFalse(lis._live_fed)            # nothing before speech starts
        self.assertEqual(live._q.qsize(), 0)
        self.speak(quiet=0)
        audio = np.concatenate(lis._audio)[lis._speech_at:]
        self.assertGreater(lis._speech_at, 0)      # the 0.6 s look-back, not the whole wait
        self.end()
        audio = np.concatenate(lis._audio)[lis._speech_at:]
        text, meta = self.handled[0]
        self.assertEqual(text, REPLY)
        self.assertEqual(meta["alt"], "Open things school on YouTube.")    # Whisper
        ws = self.server.sockets[0]
        self.assertEqual(ws.audio(), scribe.pcm16(audio))
        self.assertEqual(ws.commits(), 1)
        self.assertTrue(ws.sent[-1]["commit"])
        self.assertTrue(ws.closed.wait(WAIT))
        self.assertEqual(ws.headers, {"xi-api-key": KEY})
        self.assertNotIn(KEY, ws.url)
        self.assertIn("keyterms=Think+School", ws.url)
        row = self.rows()[0]
        self.assertEqual((row["hearing"], row["scribe"], row["scribe_mode"], row["hedge"]),
                         ("scribe", REPLY, "realtime", False))
        self.assertFalse(row["scribe_late"])
        self.assertIsInstance(row["scribe_ms"], int)
        self.assertIn("hearing: scribe; scribe live", self.logs.text())
        self.assertIn("after he stopped", self.logs.text())
        self.assertIsNone(lis._live_flight)
        live._thread.join(WAIT)
        (line,) = self.ledger()
        self.assertEqual((line["model"], line["command"]), ("scribe_v3_live", row["id"]))
        self.assertAlmostEqual(line["units"]["seconds"], len(audio) / 16000, places=2)
        self.assertNotIn(KEY, self.logs.text())

    def test_hedge_fixed_words_heard_alike_do_not_wait(self):
        self.server.hold = threading.Event()        # Scribe would answer late
        self.live_words("pause the video")
        lis = self.make(whisper="Pause the video.")
        self.wake()
        self.speak()
        self.heard_live()
        t0 = time.monotonic()
        self.end()
        self.assertLess(time.monotonic() - t0, WAIT / 2)   # no cloud_live_wait (5 s here)
        self.assertEqual(self.handled[0][0], "Pause the video.")
        row = self.rows()[0]
        self.assertEqual((row["hedge"], row["hearing"], row["scribe_late"]),
                         (True, "whisper", None))
        self.assertTrue(self.server.sockets[0].closed.wait(WAIT))
        self.assertEqual(self.sc._strikes, 0)
        self.assertIn("local hearing enough", self.logs.text())

    def test_a_name_waits_for_scribe(self):
        self.server.reply = "Play Kesariya by Arijit Singh."
        self.server.hold = threading.Event()
        lis = self.make(whisper="Play Kesariya.", parakeet=("play kesariya",))
        self.wake()
        self.speak(words="play kesariya")
        threading.Timer(0.05, self.server.hold.set).start()   # answers after a moment
        self.end()
        self.assertEqual(self.handled[0][0], "Play Kesariya by Arijit Singh.")
        self.assertFalse(self.rows()[0]["hedge"])

    def test_socket_slow_to_open_still_gets_all_the_audio(self):
        self.server.gate = threading.Event()
        lis = self.make()
        self.wake()
        self.speak()
        self.assertEqual(self.server.sockets, [])  # still opening
        self.server.gate.set()
        self.end()
        audio = np.concatenate(lis._audio)[lis._speech_at:]
        self.assertEqual(self.handled[0][0], REPLY)
        self.assertEqual(self.server.sockets[0].audio(), scribe.pcm16(audio))

    def test_socket_drop_mid_command_falls_back_to_whisper(self):
        self.server.on_audio = lambda ws, m: ws.drop()
        self.make()
        self.wake()
        self.speak()
        self.end()
        self.assertEqual(self.handled[0][0], "Open things school on YouTube.")
        row = self.rows()[0]
        self.assertEqual(row["hearing"], "whisper")
        self.assertIn("connection", row["scribe_error"])
        self.assertFalse(spend.paused("elevenlabs"))
        self.assertEqual(self.sc._strikes, 1)

    def test_quota_error_falls_back_and_pauses_the_next_commands(self):
        self.server.on_open = lambda ws: ws.push(
            {"message_type": "quota_exceeded", "error": "This request exceeds your quota."})
        lis = self.make(parakeet=("open think cool on youtube", "open think cool on youtube"))
        self.wake()
        self.speak()
        self.end()
        self.assertEqual(self.handled[0][0], "Open things school on YouTube.")
        self.assertTrue(spend.paused("elevenlabs"))
        lis.state = "idle"
        self.wake()                                # the next command: no socket at all
        self.assertTrue(lis._live.wait(WAIT))
        self.assertEqual(lis._live.skipped, "paused or resting")
        self.speak()
        self.end()
        self.assertEqual(len(self.server.sockets), 1)
        self.assertEqual(self.handled[1][0], "Open things school on YouTube.")
        self.assertIsNone(self.rows()[1]["scribe"])

    def test_terminate_while_speaking_closes_the_session_at_once(self):
        lis = self.make()
        self.wake()
        self.speak()
        live = lis._live
        self.assertTrue(wait_for(lambda: self.server.sockets and self.server.sockets[0].sent))
        lis.online.text = "open think school terminate"
        lis._step(block(), self.app)
        self.assertEqual(lis.state, "idle")
        self.assertIsNone(lis._live)
        self.assertTrue(live.cancelled)
        ws = self.server.sockets[0]
        self.assertTrue(ws.closed.wait(WAIT))
        self.assertEqual(ws.commits(), 0)
        self.assertEqual(self.handled, [])

    def test_terminate_while_it_is_being_heard_drops_the_session(self):
        self.server.hold = threading.Event()        # Scribe hasn't answered yet
        lis = self.make()
        self.wake()
        self.speak()
        lis.vad.speech = False
        lis._step(block(0.002), self.app)          # end of speech: committed, _finish waits
        self.assertEqual(lis.state, "busy")
        live = lis._live_flight
        self.assertIsNotNone(live)
        self.assertTrue(wait_for(lambda: self.server.sockets[0].commits() == 1))
        lis.online.text = "terminate"
        lis._step(block(), self.app)               # the busy ear hears it
        self.assertTrue(live.cancelled)
        self.assertTrue(self.server.sockets[0].closed.wait(WAIT))
        lis._finisher.join(WAIT)
        self.assertFalse(lis._finisher.is_alive())
        self.app.request_stop.assert_called_once()
        row = self.rows()[0]
        self.assertIn("cancelled (terminate)", row["scribe_error"])
        self.assertEqual(row["hearing"], "whisper")
        self.assertEqual(self.sc._strikes, 0)      # his own stop is not a strike

    def test_a_second_wake_mid_stream_closes_it_and_opens_a_new_one(self):
        lis = self.make()
        self.wake()
        self.speak(words="open youtube")
        first = lis._live
        self.assertTrue(wait_for(lambda: len(self.server.sockets) == 1 and
                                 self.server.sockets[0].sent))
        lis.wake.score = 0.6                        # "Hey Jarvis" again
        lis._step(block(), self.app)
        self.assertEqual(lis._gen, 1)
        self.assertTrue(first.cancelled)
        self.assertTrue(self.server.sockets[0].closed.wait(WAIT))
        self.assertEqual(self.server.sockets[0].commits(), 0)
        self.assertIsNot(lis._live, first)
        lis.wake.score = 0.0
        self.speak(words="open netflix")
        self.end()
        self.assertEqual(len(self.server.sockets), 2)
        self.assertEqual(self.server.sockets[1].commits(), 1)
        self.assertEqual(self.handled[0][0], REPLY)

    def test_a_second_wake_while_it_is_being_heard_cancels_it(self):
        self.server.hold = threading.Event()
        lis = self.make()
        self.wake()
        self.speak()
        lis.vad.speech = False
        lis._step(block(0.002), self.app)
        live = lis._live_flight
        self.assertTrue(wait_for(lambda: self.server.sockets[0].commits() == 1))
        lis._last_wake = time.monotonic() - 10.0
        lis.wake.score = 0.6
        lis._step(block(), self.app)               # busy: starts over
        self.assertTrue(live.cancelled)
        self.assertEqual(lis.state, "listening")
        lis._finisher.join(WAIT)
        self.assertEqual(self.handled, [])          # the old command is dropped
        self.assertIn("a second Hey Jarvis started over", self.rows()[0]["dropped"])

    def test_no_speech_after_the_wake_sends_nothing(self):
        lis = self.make()
        lis.stt["no_speech_timeout"] = 0.0
        self.wake()
        live = lis._live
        lis._step(block(0.002), self.app)
        self.assertEqual(lis.state, "idle")
        self.assertTrue(live.cancelled)
        live._thread.join(WAIT)
        self.assertFalse(live._thread.is_alive())
        self.assertTrue(all(ws.sent == [] for ws in self.server.sockets))
        self.assertEqual(self.ledger(), [])

    def test_dry_run_sends_nothing(self):
        lis = self.make(dry_run=True)
        self.wake()
        self.assertIsNone(lis._live)
        self.speak()
        self.end()
        self.assertEqual(self.server.sockets, [])
        self.assertEqual(self.handled[0][0], "Open things school on YouTube.")

    def test_nothing_while_another_app_records(self):
        lis = self.make()
        lis.pc_sound.taken = "Wispr Flow"
        self.wake()
        self.assertIsNone(lis._live)
        self.assertEqual(self.server.sockets, [])

    def test_too_quiet_speech_sends_nothing(self):
        lis = self.make()
        self.wake()
        live = lis._live
        self.speak(amp=0.005)
        self.assertFalse(lis._live_fed)
        self.end()
        self.assertTrue(live.cancelled)
        live._thread.join(WAIT)
        self.assertTrue(all(ws.sent == [] for ws in self.server.sockets))
        self.assertEqual(self.handled, [])

    def test_batch_mode_still_posts_after_he_stops(self):
        lis = self.make(cloud_mode="batch", cloud_wait=WAIT)
        session = mock.Mock()
        session.post.return_value = SimpleNamespace(status_code=200,
                                                    json=lambda: {"text": "Batch text."})
        self.sc.session = session
        self.wake()
        self.assertIsNone(lis._live)
        self.speak()
        self.end()
        self.assertEqual(self.server.sockets, [])
        self.assertEqual(self.handled[0][0], "Batch text.")
        self.assertEqual(self.rows()[0]["scribe_mode"], "batch")


HINDI = "थिंक स्कूल"


class WhisperPasses(ListenerBase):
    """One server for both passes (design note): English first; the Hindi pass
    only when Scribe can't be the main hearing (review: whisper-server serves one request
    at a time and keeps decoding after a client gives up)."""

    def test_scribe_answered_so_no_hindi_pass(self):
        wh = FakeWhisper(shared=True, hi_texts=[HINDI])
        self.make(wh=wh)
        self.wake()
        self.speak()
        self.end()
        self.assertEqual(self.handled[0][0], REPLY)
        self.assertEqual(wh.calls, ["en"])
        self.assertEqual(self.handled[0][1]["hindi"], "")

    def test_scribe_failed_so_hindi_goes_after_english(self):
        self.server.on_audio = lambda ws, m: ws.drop()
        wh = FakeWhisper(shared=True, hi_texts=[HINDI])
        self.make(wh=wh)
        self.wake()
        self.speak()
        self.end()
        self.assertEqual(wh.calls, ["en", "hi"])
        self.assertFalse(wh.overlap)               # never two at once on one server
        text, meta = self.handled[0]
        self.assertEqual(text, "Open things school on YouTube.")
        self.assertEqual(meta["hindi"], HINDI)

    def test_the_hedge_sends_no_hindi(self):
        self.server.hold = threading.Event()
        wh = FakeWhisper("Pause the video.", shared=True, hi_texts=[HINDI])
        self.live_words("pause the video")
        self.make(wh=wh)
        self.wake()
        self.speak()
        self.heard_live()
        self.end()
        self.assertEqual(wh.calls, ["en"])
        self.assertTrue(self.rows()[0]["hedge"])

    def test_without_scribe_the_hindi_pass_is_waited_for(self):
        wh = FakeWhisper(shared=True, hi_texts=[HINDI])
        self.make(wh=wh, dry_run=True)
        self.wake()
        self.speak()
        self.end()
        self.assertEqual(wh.calls, ["en", "hi"])
        self.assertEqual(self.handled[0][1]["hindi"], HINDI)

    def test_two_servers_run_hindi_alongside_without_waiting_for_it(self):
        gate = threading.Event()
        self.addCleanup(gate.set)
        wh = FakeWhisper(shared=False, hi_texts=[HINDI], hi_gates=[gate])
        self.make(wh=wh)
        self.wake()
        self.speak()
        t0 = time.monotonic()
        self.end()
        self.assertLess(time.monotonic() - t0, WAIT / 2)
        self.assertEqual(self.handled[0][0], REPLY)
        self.assertEqual(self.handled[0][1]["hindi"], "")
        self.assertIn("hi", wh.calls)

    def test_a_late_hindi_answer_never_reaches_the_next_command(self):
        gate = threading.Event()
        self.addCleanup(gate.set)
        wh = FakeWhisper(shared=False, hi_texts=["पहला", "दूसरा"], hi_gates=[gate, None])
        lis = self.make(wh=wh, parakeet=("open think cool on youtube",) * 2)
        self.wake()
        self.speak()
        self.end()                                 # Scribe answered; Hindi 1 still running
        self.assertEqual(self.handled[0][1]["hindi"], "")
        self.server.on_audio = lambda ws, m: ws.drop()   # command 2: Scribe fails
        lis.state = "idle"
        self.wake()
        self.speak()
        self.end()
        gate.set()                                 # the first Hindi answer comes late
        time.sleep(0.05)
        self.assertEqual(self.handled[1][1]["hindi"], "दूसरा")
        self.assertEqual(self.handled[0][1]["hindi"], "")

    def test_a_second_wake_while_heard_sends_no_hindi_for_the_old_command(self):
        self.server.hold = threading.Event()
        wh = FakeWhisper(shared=True, hi_texts=[HINDI])
        lis = self.make(wh=wh)
        self.wake()
        self.speak()
        lis.vad.speech = False
        lis._step(block(0.002), self.app)
        self.assertTrue(wait_for(lambda: self.server.sockets[0].commits() == 1))
        lis._last_wake = time.monotonic() - 10.0
        lis.wake.score = 0.6
        lis._step(block(), self.app)               # starts over
        lis._finisher.join(WAIT)
        self.assertEqual(wh.calls, ["en"])

    def test_while_a_game_runs_whisper_is_not_used(self):
        wh = FakeWhisper(shared=True, hi_texts=[HINDI])
        wh.ready = False                           # stopped: the game has the GPU
        self.make(wh=wh)
        self.wake()
        self.speak()
        self.end()
        self.assertEqual(wh.calls, [])
        text, meta = self.handled[0]
        self.assertEqual(text, REPLY)              # Scribe alone: no backup is loaded for it
        self.assertEqual(meta["alt"], "")


class BackupOnlyWhenNeeded(ListenerBase):
    """No speech model is loaded while the cloud or Whisper has the words (29 Dec 2026)."""

    def on_demand(self, lis, words="open think cool on youtube"):
        self.loads, self.heard = [], []

        def load():
            time.sleep(0.3)                        # a real load takes about 2 s
            self.loads.append(1)
            final = FakeFinal(words)
            decode = final.decode_stream
            final.decode_stream = lambda st: (self.heard.append(1), decode(st))
            return final
        lis.final = OnDemand("backup", load, 300)
        lis._pieces = None

    def test_scribe_and_whisper_in_the_backup_is_not_loaded(self):
        lis = self.make()
        self.on_demand(lis)
        self.wake()
        self.speak()
        self.end()
        self.assertEqual(self.handled[0][0], REPLY)
        self.assertEqual(self.loads, [])
        self.assertIn("parakeet", self.rows()[0]["skipped"])
        # Scribe fails, Whisper has the words: still no load.
        self.server.on_audio = lambda ws, m: ws.drop()
        lis.state = "idle"
        self.wake()
        self.speak()
        self.end()
        self.assertEqual(self.handled[1][0], "Open things school on YouTube.")
        self.assertEqual(self.loads, [])

    def test_a_cloud_failure_loads_it_and_the_words_already_spoken_are_heard(self):
        self.server.on_audio = lambda ws, m: ws.drop()
        wh = FakeWhisper()
        wh.ready = False                           # a game has the graphics card
        lis = self.make(wh=wh)
        self.on_demand(lis)
        given = []
        real = lis._hear_final
        lis._hear_final = lambda a: given.append(len(a)) or real(a)
        self.wake()
        self.speak()
        self.end()
        self.assertEqual(self.handled[0][0], "open think cool on youtube")
        self.assertEqual((self.loads, self.heard), ([1], [1]))
        self.assertEqual(given, [len(np.concatenate(lis._audio)[lis._speech_at:])])   # all of it
        self.assertIn("Loading the backup", str(lis.overlay.message.call_args))

    def test_the_hedge_needs_no_backup(self):
        self.server.hold = threading.Event()
        self.live_words("pause the video")
        lis = self.make(whisper="Pause the video.")
        self.on_demand(lis)
        self.wake()
        self.speak()
        self.heard_live()
        self.end()
        self.assertTrue(self.rows()[0]["hedge"])
        self.assertEqual(self.loads, [])


class HindiOnDemand(ListenerBase):
    """Large-v3 for English, the turbo Hindi server loaded only when the Hindi line can
    matter (design note: "Large-v3, Hindi on demand")."""

    def test_a_normal_command_never_loads_the_hindi_server(self):
        wh = FakeWhisper(on_demand=True, hi_texts=[HINDI])
        self.make(wh=wh)
        self.wake()
        self.speak()
        self.end()
        self.assertEqual(self.handled[0][0], REPLY)
        self.assertEqual((wh.wants, wh.calls), ([], ["en"]))

    def test_a_scribe_failure_loads_it_and_the_hindi_pass_follows_english(self):
        self.server.on_audio = lambda ws, m: ws.drop()
        wh = FakeWhisper(on_demand=True, hi_texts=[HINDI])
        self.make(wh=wh)
        self.wake()
        self.speak()
        self.end()
        self.assertEqual(wh.wants, ["ElevenLabs didn't answer in time"])
        self.assertEqual(wh.calls, ["en", "hi"])
        self.assertEqual(self.handled[0][1]["hindi"], HINDI)

    def test_a_slow_load_does_not_hold_up_the_command(self):
        gate = threading.Event()
        self.addCleanup(gate.set)
        self.server.on_audio = lambda ws, m: ws.drop()
        wh = FakeWhisper(on_demand=True, hi_texts=[HINDI], load_gate=gate)
        self.make(wh=wh)
        self.wake()
        self.speak()
        t0 = time.monotonic()
        self.end()
        self.assertLess(time.monotonic() - t0, 1.5)    # its Hindi limit here is 0.2 s
        self.assertEqual(wh.calls, ["en"])
        self.assertEqual(self.handled[0][1]["hindi"], "")
        self.assertIn("whisper_hi", self.rows()[0]["skipped"])
        self.assertIn("isn't up yet", self.logs.text())


class ReviewFixes(ListenerBase):
    def test_silence_after_a_question_leaves_the_note_up(self):
        lis = self.make()
        lis.stt["answer_timeout"] = 0.0
        lis._begin(0.7, 1.6, prompt="Say 'allowed, allowed' to go ahead.")
        lis.overlay.reset_mock()
        lis._step(block(0.002), self.app)
        self.assertEqual(lis.state, "idle")
        self.app.cancel_follow_up.assert_called_once()
        lis.overlay.hide.assert_not_called()       # "Not confirmed..." stays a moment
        self.assertGreater(lis._hide_at, time.monotonic())
        lis._hide_at = time.monotonic() - 0.01     # its time is up: the next block hides it
        lis._step(block(0.002), self.app)
        lis.overlay.hide.assert_called_once()
        self.assertEqual(lis._hide_at, 0.0)

    def test_a_too_quiet_answer_shows_the_note_before_any_hide(self):
        lis = self.make()
        lis._begin(0.7, 1.6, prompt="Which show?")
        lis.overlay.reset_mock()
        self.speak(amp=0.005)
        self.end()
        self.app.cancel_follow_up.assert_called_once()
        lis.overlay.hide.assert_not_called()
        self.assertGreater(lis._hide_at, 0.0)
        lis._begin(0.7, 1.6)                       # a new listen owns the box: no late hide
        self.assertEqual(lis._hide_at, 0.0)

    def test_a_wake_with_nothing_said_still_hides_at_once(self):
        lis = self.make()
        lis.stt["no_speech_timeout"] = 0.0
        self.wake()
        lis.overlay.reset_mock()
        lis._step(block(0.002), self.app)
        lis.overlay.hide.assert_called_once()

    def test_no_live_session_while_sound_plays(self):
        lis = self.make()
        lis._begin(0.7, 1.6, pause_only=True)
        self.assertIsNone(lis._live)
        self.speak()
        self.end()
        self.assertEqual(self.server.sockets, [])

    def test_a_type_error_inside_handle_does_not_run_it_twice(self):
        self.make()
        calls = []

        def handle(text, meta):
            calls.append(text)
            raise TypeError("inside the action")
        self.app.handle = handle
        self.wake()
        self.speak()
        self.end()
        self.assertEqual(len(calls), 1)
        self.assertIn("failed to finish command", self.logs.text())


class Billing(Base):
    def test_only_explicit_credit_words_pause(self):
        cases = (("error", "You have exceeded your concurrency quota.", False),
                 ("error", "quota", False),
                 ("error", "This request exceeds your quota of 10000. You have 0 credits "
                           "remaining.", True),
                 ("error", "Insufficient credits for this request", True))
        for kind, msg, pauses in cases:
            with self.subTest(msg=msg):
                spend.resume("elevenlabs")
                self.server.on_open = lambda ws, m={"message_type": kind, "error": msg}: \
                    ws.push(m)
                call = self.make_scribe().open_live()
                call.feed(block())
                call.finish()
                self.assertTrue(call.wait(WAIT))
                self.assertIsNotNone(call.error)
                self.assertEqual(spend.paused("elevenlabs"), pauses)

    def test_unusual_activity_falls_back_without_a_pause(self):
        self.server.on_open = lambda ws: ws.push(
            {"message_type": "detected_unusual_activity",
             "error": "Unusual activity detected. Free Tier usage disabled."})
        call = self.make_scribe().open_live()
        call.feed(block())
        call.finish()
        self.assertTrue(call.wait(WAIT))
        self.assertIn("detected_unusual_activity", str(call.error))
        self.assertFalse(spend.paused("elevenlabs"))
        self.assertIn("flagged unusual activity", self.logs.text())

    def test_unusual_activity_at_the_open_is_not_a_pause_either(self):
        self.server.fail = HandshakeRefused(401, {"detail": {
            "status": "detected_unusual_activity",
            "message": "Unusual activity detected. Free Tier usage disabled."}})
        call = self.make_scribe().open_live()
        self.assertTrue(call.wait(WAIT))
        self.assertIn("detected_unusual_activity", str(call.error))
        self.assertFalse(spend.paused("elevenlabs"))


class SpendReport(Base):
    def test_the_report_counts_realtime_against_its_own_free_minutes(self):
        now = time.time()
        spend.record("elevenlabs", "scribe_v3_live", {"seconds": 90.0, "keyterms": 10},
                     spend.scribe_cost(90, "scribe_v3_live", 10), "hearing", now=now)
        text = spend.format_report(spend.summarize({}, now=now + 1))   # no credit file
        self.assertIn("1.5 min of audio; free tier about 1% used this month "
                      "(1.5 of 150 min realtime)", text)
        spend.record("elevenlabs", "scribe_v3", {"seconds": 270.0, "keyterms": 10},
                     spend.scribe_cost(270, "scribe_v3", 10), "hearing", now=now)
        text = spend.format_report(spend.summarize({}, now=now + 1))
        self.assertIn("(1.5 of 150 min realtime, 4.5 of 270 min batch)", text)
        self.assertIn("free tier about 3% used", text)


if __name__ == "__main__":
    unittest.main()
