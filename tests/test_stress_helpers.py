"""Shared fakes for the stress tests (tests/test_stress_*.py, design note: "tests these
edge cases ... So that it is bug free ... when I'm running my PC, it is doing some action.
How will they operate together").

Nothing here touches the owner's windows, keys, Brave, media, volume, mic, Claude, the
model servers or data/: the overlay, brain, tools, ducker and media helper are fakes, and
memory, the command log and the voice log live in temp folders. No tests in this module.
"""
from __future__ import annotations

import threading
import time
from collections import deque
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

import numpy as np

from tests.fakesmall import FakeSmall  # noqa: E402
from jarvis import app as app_mod
from jarvis import listener
from jarvis.memory import Memory
from jarvis.tools import Plan

VISIBLE = ("listening", "partial", "thinking", "final", "working", "message", "hide")


def quiet_logs(test) -> None:
    """Keep the 'jarvis' logger's expected warnings and tracebacks out of the test output
    (without a handler Python prints them to stderr), for the length of one test."""
    import logging
    lg = logging.getLogger("jarvis")
    h = logging.NullHandler()
    lg.addHandler(h)
    old = lg.propagate
    lg.propagate = False
    test.addCleanup(lambda: (lg.removeHandler(h), setattr(lg, "propagate", old)))


def tone(seconds: float = 0.5, amp: float = 0.3) -> np.ndarray:
    t = np.arange(int(16000 * seconds)) / 16000
    return (amp * np.sin(2 * np.pi * 220 * t)).astype(np.float32)


class Done:
    """What Overlay.hide() returns (an event); `on_wait` runs when someone waits on it."""

    def __init__(self, on_wait=None):
        self.on_wait = on_wait

    def wait(self, timeout=None):
        if self.on_wait is not None:
            self.on_wait()
        return True


class FakeOverlay:
    """Records every call, from any thread."""

    def __init__(self):
        self.calls: list[tuple] = []
        self._lock = threading.Lock()
        self.on_hide_wait = None

    def _rec(self, *call):
        with self._lock:
            self.calls.append(call)

    def listening(self, prompt=None):
        self._rec("listening", prompt)

    def partial(self, text):
        self._rec("partial", text)

    def thinking(self, text=None):
        self._rec("thinking", text)

    def final(self, text, action=None):
        self._rec("final", text, action)

    def working(self, status="Working on it", text=None):
        self._rec("working", status, text)

    def message(self, text, status="Jarvis", error=False):
        self._rec("message", text, status, error)

    def level(self, value):
        pass

    def hide(self):
        self._rec("hide")
        return Done(self.on_hide_wait)

    def close(self):
        self._rec("close")

    def identify(self, *a, **k):
        self._rec("identify")

    def set_theme(self, name):
        return name

    # ---- for the asserts ----
    def errors(self):
        return [c for c in self.calls if c[0] == "message" and c[3]]

    def messages(self):
        return [c[1] for c in self.calls if c[0] == "message"]

    def last_visible(self):
        seen = [c for c in self.calls if c[0] in VISIBLE]
        return seen[-1] if seen else None


class FakeDucker:
    def __init__(self):
        self.ducks = self.restores = 0
        self.down = False

    @property
    def active(self):
        return self.down

    def duck(self):
        self.ducks += 1
        self.down = True

    def restore(self, delay: float = 0.0):
        self.restores += 1
        self.down = False

    def wait(self, timeout: float = 3.0):
        pass


class FakeBrain:
    """decide() returns `answer` (a (tool, args) tuple, or a function of the text that
    returns one or raises)."""

    def __init__(self, answer=("ignore", {})):
        self.answer = answer
        self.calls = 0
        self.last_source = "claude"

    def decide(self, text, memory, **kw):
        self.calls += 1
        a = self.answer
        return a(text) if callable(a) else a


class FakeTools:
    """plan(name, args) -> a Plan whose run() records the call. `special` maps a tool
    name to a function (args, ran) -> Plan for other shapes (ask, answer, errors...)."""

    def __init__(self, special: dict | None = None):
        self.ran: list[str] = []
        self.special = special or {}
        self.cancel = None

    def plan(self, name, args=None):
        args = args or {}
        if name in self.special:
            return self.special[name](args, self.ran)
        if name == "answer":
            return Plan("", lambda: args.get("text", ""))
        if name == "ignore":
            return Plan("", lambda: None)
        return Plan(f"{name}  ·  test", lambda: self.ran.append(name))


class FakeMedia:
    """media.shared(): records which thread paused, returns one paused session."""

    def __init__(self):
        self.pause_threads: list[int] = []
        self.called = threading.Event()
        self.fail = False

    def pause_playing(self, want=""):
        self.pause_threads.append(threading.get_ident())
        self.called.set()
        if self.fail:
            raise RuntimeError("media helper didn't answer (Empty)")
        return [SimpleNamespace(label=lambda: "YouTube in Brave (test)")]

    def summary(self):
        return ""

    def resume(self, paused):
        return 0


def make_app(tmp: str | Path, brain=None, tools=None, dry_run: bool = False):
    """A Jarvis with every outside part faked; memory and command log in `tmp`."""
    a = app_mod.Jarvis.__new__(app_mod.Jarvis)
    tmp = Path(tmp)
    a.cfg = {"overlay": {"hold_ms": 0}, "general": {"stop_word": "terminate"},
             "commands": {"mode": "model", "log": str(tmp / "command_log.jsonl")}}
    a.dry_run = dry_run
    a.memory = Memory(tmp / "memory.json")
    a.overlay = FakeOverlay()
    a.brain = brain if brain is not None else FakeBrain()
    a.small = FakeSmall(a)
    a.tools = tools if tools is not None else FakeTools()
    a.listener = None
    a.whisper = None
    a.ducker = FakeDucker()
    a._busy = threading.Lock()
    a._stopping = False
    a.credit_check = False
    a._pending = None
    a.follow_up = None
    a._cancel = threading.Event()
    a._wake_paused_at = 0.0
    a._wake_paused = None
    a._duck = None
    # Never read the owner's real windows / tabs / media for the "Right now" line.
    a.prefetch_context = lambda: None
    a.shutdowns = []
    a.shutdown = lambda: a.shutdowns.append(1)     # never os._exit in a test
    return a


def make_listener(overlay=None, parakeet: str = "open youtube", strong: bool = True):
    """A Listener ready for _finish (the 'finish' step after end of speech), with fake
    recognisers and voice check. No mic, no models."""
    lis = listener.Listener.__new__(listener.Listener)
    lis.overlay = overlay or FakeOverlay()
    stream = SimpleNamespace(accept_waveform=lambda r, a: None,
                             result=SimpleNamespace(text=parakeet))
    lis.final = SimpleNamespace(create_stream=lambda: stream, decode_stream=lambda s: None)
    lis.voice = SimpleNamespace(score_cmd=lambda a: 0.5, accept=lambda *a: (True, 1.0),
                                probably_owner=lambda v: False)
    lis._wake_voice, lis._wake_s, lis._pause_only, lis._follow = 0.7, 1.0, False, False
    lis._wake_meta = {"stock": 0.6 if strong else 0.05, "personal": 0.99, "voice": 0.7,
                      "echo": "voice", "strong": strong, "unsure": False}
    lis._wake_clip = None
    lis._running = True
    lis._ring = deque(maxlen=21)
    lis._stock_recent = deque(maxlen=6)
    lis.state = "busy"
    lis._follow_request = None
    lis.voicelog = None
    lis.wake = mock.Mock()
    lis.wake.predict.return_value = {"hey_jarvis": 0.0}     # no second "Hey Jarvis"
    lis.wake_name = "hey_jarvis"
    lis.threshold = 0.3
    lis._last_wake = 0.0
    lis.personal = None
    lis.learner = None
    lis.echo = None
    lis.cfg = {"wake": {}}
    return lis


def follow_question(lis) -> str | None:
    """The question the finish thread handed to the listener thread (older code: the
    text; since the 2026-11-18 second-wake work: (generation, text))."""
    req = lis._follow_request
    return req[1] if isinstance(req, tuple) else req


def listening_listener(app, partial: str = "", speech: bool = False, waited_s: float = 0.0,
                       follow: bool = False):
    """A Listener in the 'listening' state for _listen_step, with fake VAD / recogniser."""
    lis = make_listener(app.overlay)
    lis.state = "listening"
    lis.pc_sound = SimpleNamespace(mic_taken=lambda: None, playing=lambda: False,
                                   media_playing=lambda: False)
    lis._watching = False
    lis._audio, lis._raw_audio, lis._raw_block, lis._aec_used = [], [], None, False
    lis._no_box, lis._unsure, lis.stop_word = False, False, "terminate"
    lis.vad = SimpleNamespace(accept_waveform=lambda x: None,
                              is_speech_detected=lambda: speech, empty=lambda: True)
    lis.online = SimpleNamespace(is_ready=lambda s: False, get_result=lambda s: partial)
    lis._stream = SimpleNamespace(accept_waveform=lambda r, x: None)
    lis._partial, lis._speech_at, lis._quiet_since = "", None, None
    lis._t0 = time.monotonic() - waited_s
    lis.stt = {"no_speech_timeout": 5.0, "answer_timeout": 15.0, "max_command": 15.0}
    lis._follow = follow
    return lis
