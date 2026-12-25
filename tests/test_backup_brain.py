"""The backup brain, loaded only when needed (design note: "only
when it's required, and then it instantly shuts down"; gone within 3 s; ready ahead while
Claude is out of credit; never while a game runs, rule 31).

A fake llama-server (no process, no GPU), a fake Claude client, a fake clock, fake
jarvis.games and jarvis.gpu_lend. Nothing here starts a real model, calls Claude or reads
the owner's key; deterministic: every wait on a background thread is on an event.
"""
import json
import os
import sys
import tempfile
import threading
import time
import types
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

from jarvis import brain, cloud_brain, credit, speed, spend
from jarvis.brain import BackupBusy, GameRunning, LocalBackup
from jarvis.config import DEFAULTS

from test_stress_helpers import FakeTools, make_app, quiet_logs

_TMP = tempfile.TemporaryDirectory()
_CREDIT = mock.patch.object(credit, "FILE", Path(_TMP.name) / "credit.json")
LLM = dict(DEFAULTS["llm"], port=0, backend="claude", claude_model="claude-haiku-5-5")
REAL_WAIT = 5.0          # longest a test waits for a background thread (never reached)


def setUpModule():
    _CREDIT.start()


def tearDownModule():
    _CREDIT.stop()


class FakeClock:
    """Time moves only when a test says so; wait() returns when the event is set or the
    clock passes the deadline."""

    def __init__(self):
        self.t = 1000.0
        self.cond = threading.Condition()

    def now(self) -> float:
        with self.cond:
            return self.t

    def advance(self, dt: float) -> None:
        with self.cond:
            self.t += dt
            self.cond.notify_all()

    def to(self, t_rel: float, base: float) -> None:
        with self.cond:
            self.t = base + t_rel
            self.cond.notify_all()

    def wait(self, event: threading.Event, timeout) -> bool:
        with self.cond:
            deadline = None if timeout is None else self.t + timeout
            while not event.is_set():
                if deadline is not None and self.t >= deadline:
                    return False
                self.cond.wait(0.005)
        return True


class World:
    """What the fake llama-servers did: events, graphics memory, requests answered."""

    def __init__(self, clock: FakeClock):
        self.clock = clock
        self.events: list[str] = []
        self.gpu_mb = 0
        self.asked: list[str] = []
        self.load_s = 0.0              # fake seconds a load takes
        self.load_gate = None          # an Event the load waits for (None = no wait)
        self.stop_gate = None          # an Event an unload waits for
        self.decide_gate = None
        self.loading = threading.Event()
        self.deciding = threading.Event()
        self.fail_load = False
        self.max_layers = 99           # GPU layers that fit right now

    def make(self, cfg):
        return FakeLlama(self, cfg)


class FakeLlama:
    MB = 2057                          # the light backup's measured graphics memory

    def __init__(self, world: World, cfg: dict):
        self.w, self.cfg, self.running, self.proc = world, cfg, False, None

    def start(self, warm=True, cancel=None):
        self.w.events.append("start")
        self.w.loading.set()
        gate = self.w.load_gate
        while gate is not None and not gate.is_set():
            if cancel is not None and cancel.is_set():
                raise RuntimeError("llama-server: stopped while loading")
            gate.wait(0.005)
        if cancel is not None and cancel.is_set():
            raise RuntimeError("llama-server: stopped while loading")
        if self.w.fail_load:
            raise RuntimeError("out of graphics memory")
        if self.cfg.get("gpu_layers", 99) > self.w.max_layers:
            raise RuntimeError("llama-server exited during startup")     # it didn't fit
        self.w.clock.advance(self.w.load_s)
        self.running = True
        self.w.gpu_mb += self.MB

    def prime(self):
        self.w.events.append("prime")

    def alive(self):
        return self.running

    def stop(self):
        if self.w.stop_gate is not None:
            self.w.events.append("stopping")
            self.w.stop_gate.wait(REAL_WAIT)
        if self.running:
            self.running = False
            self.w.gpu_mb -= self.MB
            self.w.events.append("stop")

    def decide(self, text, memory, **kw):
        assert self.running, "asked while not loaded"
        self.w.deciding.set()
        if self.w.decide_gate is not None:
            self.w.decide_gate.wait(REAL_WAIT)
        self.w.asked.append(text)
        return "media", {"action": "pause"}


class FakeClaude:
    """messages.create: an answer, an error, or a wait for `gate` (a slow Claude)."""

    def __init__(self, error=None, gate=None):
        self.error, self.gate, self.calls = error, gate, 0
        self.messages = self
        self.started = threading.Event()

    def create(self, **req):
        self.calls += 1
        self.started.set()
        if self.gate is not None:
            self.gate.wait(REAL_WAIT)
        if self.error is not None:
            raise self.error
        usage = SimpleNamespace(input_tokens=300, output_tokens=30,
                                cache_read_input_tokens=3000, cache_creation_input_tokens=0)
        return SimpleNamespace(stop_reason="tool_use", usage=usage, content=[
            SimpleNamespace(type="tool_use", name="media", input={"action": "play",
                                                                  "app": "netflix"})])


class FakeLend:
    def __init__(self, answer=True):
        self.answer, self.calls = answer, []

    def jarvis_needs_gpu(self, timeout_s=3.0):
        self.calls.append(("needs", timeout_s))
        return self.answer

    def jarvis_done_with_gpu(self):
        self.calls.append(("done",))


def until(cond, what: str) -> None:
    t = time.monotonic()
    while not cond():
        if time.monotonic() - t > REAL_WAIT:
            raise AssertionError(f"timed out waiting for {what}")
        time.sleep(0.002)


class Base(unittest.TestCase):
    def setUp(self):
        quiet_logs(self)
        saved = sys.modules.get("anthropic")
        mod = types.ModuleType("anthropic")
        mod.BadRequestError = type("BadRequestError", (Exception,), {})
        sys.modules["anthropic"] = mod
        self.addCleanup(lambda: sys.modules.__setitem__("anthropic", saved) if saved
                        else sys.modules.pop("anthropic", None))
        self.clock = FakeClock()
        self.t0 = self.clock.now()
        self.w = World(self.clock)
        self.game = None
        self.lend = None
        self.paused = False
        for p in (mock.patch.object(brain, "gaming", lambda: self.game),
                  mock.patch.object(brain, "gpu_lend", lambda: self.lend),
                  mock.patch.object(cloud_brain, "gaming", lambda: self.game),
                  mock.patch.object(spend, "paused",
                                    lambda api: self.paused and api == "anthropic"),
                  mock.patch.object(cloud_brain, "_user_env_key", lambda: ""),
                  mock.patch.dict(os.environ, {"ANTHROPIC_API_KEY": ""})):
            p.start()
            self.addCleanup(p.stop)

    def at(self, s: float) -> None:
        """Set the fake clock to `s` seconds after the test's start."""
        self.clock.to(s, self.t0)

    def claude_brain(self, client, start=False, **cfg) -> cloud_brain.ClaudeBrain:
        b = cloud_brain.ClaudeBrain(dict(LLM, **cfg), client=client, clock=self.clock,
                                    make_local=self.w.make)
        self.loading_shown: list[str] = []
        b.on_loading = self.loading_shown.append
        if start:
            b.START_WAIT_S = REAL_WAIT
            b.start()
        else:
            b.backup = LocalBackup(b.cfg, idle_s=float(cfg.get("backup_idle_s", 2.5)),
                                   clock=self.clock, make=self.w.make,
                                   want_ready=b._want_ready)
        self.addCleanup(b.stop)
        return b

    def decide_in_thread(self, b, text="play netflix") -> dict:
        box: dict = {}

        def run():
            try:
                box["out"] = b.decide(text, None)
            except Exception as e:
                box["error"] = e
            box["done"] = True
        th = threading.Thread(target=run, daemon=True)
        th.start()
        box["thread"] = th
        return box


class NamesItTest(Base):
    """2026-12-25: with Claude down the backup moved Brave for words that never named it."""

    def ask(self, answer, text, claude=None, **kw):
        b = self.claude_brain(claude or FakeClaude(error=RuntimeError("no network")))
        with mock.patch.object(FakeLlama, "decide", lambda *a, **k: answer):
            return b.decide(text, None, **kw), b

    def test_an_app_he_never_named_is_not_touched(self):
        move = {"action": "move", "app": "brave", "monitor": 3}
        for text, answer in (
                ("Shift everything to third monitor.", ("window", move)),
                ("Shift Notion app to third monitor.", ("window", move)),
                ("Turn speaker volume to 60.",
                 ("volume", {"direction": "set", "level": 60, "app": "spotify"})),
                ("Pause Netflix.", ("media", {"action": "pause", "app": "youtube"})),
                ("Make", ("media", {"action": "play", "app": "youtube"}))):
            with self.subTest(text=text):
                out, b = self.ask(answer, text)
                self.assertEqual(out, ("answer", {"text": cloud_brain.NOT_SURE}))
                self.assertEqual(b.last_source, "none")
                self.assertEqual(b.last_backup["backup_unsure"], list(answer))

    def test_what_he_named_is_done(self):
        move = {"action": "move", "app": "brave", "monitor": 3}
        for text, answer, kw in (
                ("Shift Brave to third monitor.", ("window", move), {}),
                ("Shift Brain to third monitor.", ("window", move),
                 {"alt": "Shift Brave to third monitor."}),
                ("That's it. Pause.", ("media", {"action": "pause", "app": "netflix"}), {}),
                ("The second one", ("audio_output", {"device": "TV"}),
                 {"answering": True, "context": 'You asked: "Which speaker: Desk, TV?"'}),
                ("Say hi", ("ask", {"question": "To whom?"}), {})):
            with self.subTest(text=text):
                out, b = self.ask(answer, text, **kw)
                self.assertEqual(out, answer)
                self.assertEqual(b.last_source, "local")

    def test_the_answer_got_ready_while_claude_was_slow_is_checked_too(self):
        gate, asked = threading.Event(), threading.Event()

        def decide(*a, **k):
            asked.set()
            return "window", {"action": "move", "app": "brave", "monitor": 3}

        c = FakeClaude(error=TimeoutError("4 s"), gate=gate)
        b = self.claude_brain(c)
        with mock.patch.object(FakeLlama, "decide", decide):
            box = self.decide_in_thread(b, "shift everything to third monitor")
            until(c.started.is_set, "Claude's call")
            self.at(4.0)
            until(asked.is_set, "the backup's answer")
            gate.set()
            until(lambda: box.get("done"), "the decision")
        self.assertEqual(box["out"], ("answer", {"text": cloud_brain.NOT_SURE}))


class OnDemandTest(Base):
    def test_nothing_local_at_start_when_claude_works(self):
        b = self.claude_brain(FakeClaude(), start=True)
        self.assertTrue(b.claude_ok)
        self.assertIsInstance(b.backup_loader, LocalBackup)
        self.assertEqual(self.w.events, [])
        self.assertEqual(self.w.gpu_mb, 0)
        self.assertFalse(b.backup_loader.is_loaded())

    def test_claude_fine_never_loads(self):
        b = self.claude_brain(FakeClaude())
        for _ in range(3):
            self.assertEqual(b.decide("play netflix", None),
                             ("media", {"action": "play", "app": "netflix"}))
            self.assertEqual(b.last_source, "claude")
            self.assertEqual(b.last_backup, {"backup_loaded": False, "backup_load_ms": None})
            b.backup_loader.tick()
        self.assertEqual(self.w.events, [])
        self.assertEqual(self.loading_shown, [])

    def test_claude_error_loads_answers_and_unloads_after_idle(self):
        self.w.load_s = 1.1
        b = self.claude_brain(FakeClaude(error=TimeoutError("slow network")))
        out = b.decide("pause the video", None)
        self.assertEqual(out, ("media", {"action": "pause"}))
        self.assertEqual(b.last_source, "local")
        self.assertEqual(self.loading_shown, ["error"])            # the box said so
        self.assertEqual(b.last_backup, {"backup_loaded": True, "backup_load_ms": 1100,
                                         "backup_why": "error"})
        self.assertEqual(self.w.events, ["start"])                  # no prime: asked at once
        self.assertEqual(self.w.gpu_mb, FakeLlama.MB)
        used = self.clock.now()
        loader = b.backup_loader
        self.clock.to(2.4, used)
        loader.tick()
        self.assertTrue(loader.is_loaded())                         # 2.4 s: still there
        self.clock.to(2.5, used)
        loader.tick()
        self.assertFalse(loader.is_loaded())                        # 2.5 s: gone
        self.assertEqual(self.w.gpu_mb, 0)
        self.assertEqual(self.w.events, ["start", "stop"])
        # The next failure loads it again.
        b.decide("pause the video", None)
        self.assertEqual(self.w.events, ["start", "stop", "start"])

    def test_slow_claude_warms_at_4s_and_claude_still_wins(self):
        gate = threading.Event()
        b = self.claude_brain(FakeClaude(gate=gate))
        self.w.load_gate = threading.Event()        # the load takes a while
        box = self.decide_in_thread(b)
        until(b.client.started.is_set, "Claude's call")
        self.at(3.9)
        time.sleep(0.05)
        self.assertEqual(self.w.events, [])                         # 3.9 s: nothing yet
        self.at(4.0)
        until(self.w.loading.is_set, "the warm load")               # 4.0 s: loading
        self.assertEqual(self.loading_shown, ["slow"])
        self.at(4.5)
        gate.set()                                                   # Claude answers at 4.5 s
        until(lambda: box.get("done"), "the decision")
        self.assertEqual(box["out"], ("media", {"action": "play", "app": "netflix"}))
        self.assertEqual(b.last_source, "claude")
        self.assertEqual(b.last_backup, {"backup_loaded": True, "backup_load_ms": None,
                                         "backup_why": "slow"})
        self.w.load_gate.set()                                       # the load finishes
        loader = b.backup_loader
        until(lambda: loader.is_loaded() and not loader.needed(), "the load")
        self.assertEqual(self.w.asked, [])                           # local not asked
        loader.tick()
        self.assertTrue(loader.is_loaded())
        self.at(7.0)                                                 # 2.5 s after its load
        loader.tick()
        self.assertFalse(loader.is_loaded())
        self.assertEqual(self.w.gpu_mb, 0)

    def test_slow_claude_that_then_fails_uses_the_warm_answer(self):
        gate = threading.Event()
        client = FakeClaude(gate=gate, error=TimeoutError("4 s"))
        b = self.claude_brain(client)
        box = self.decide_in_thread(b)
        until(client.started.is_set, "Claude's call")
        self.at(4.0)
        until(lambda: self.w.asked, "the backup's answer")
        gate.set()                                                   # Claude times out
        until(lambda: box.get("done"), "the decision")
        self.assertEqual(box["out"], ("media", {"action": "pause"}))
        self.assertEqual(b.last_source, "local")
        self.assertEqual(self.w.events, ["start"])                   # loaded once
        self.assertEqual(len(self.w.asked), 1)                       # asked once

    def test_claude_is_not_cut_off_when_the_backup_warms_up(self):
        # Audit 2026-12-04: the client timeout (4.0) equalled backup_warm_after_s, so the
        # call died the second the backup began to load. The default limit is longer now.
        b = self.claude_brain(FakeClaude())
        self.assertGreater(b.timeout, b.warm_after)
        self.assertEqual(b.warm_after, 4.0)

    def test_backup_off_and_always(self):
        off = self.claude_brain(FakeClaude(error=ConnectionError("offline")),
                                start=False, backup="off")
        off.backup = None
        with self.assertRaises(ConnectionError):
            off.decide("pause", None)
        b = self.claude_brain(FakeClaude(), start=True, backup="always")
        self.assertEqual(self.w.events, ["start", "prime"])          # loaded at start
        self.assertIsNone(b.backup_loader.idle_s)
        self.assertEqual(b.warm_after, 0.0)                          # in parallel, at once
        self.assertEqual(b.decide("play netflix", None)[0], "media")
        self.assertEqual(b.last_source, "claude")
        self.at(600)
        b.backup_loader.tick()
        self.assertTrue(b.backup_loader.is_loaded())                 # never unloads

    def test_config_builds_the_light_backup(self):
        cfg = brain.backup_config(LLM)
        args = brain.Brain(cfg).server_args()
        self.assertIn("Qwen3-4B-Instruct-2507-Q4_K_M.gguf", args[2])
        joined = " ".join(args)
        for part in ("-ngl 20", "-c 12288", "-ctk q8_0", "-ctv q8_0", "--no-warmup",
                     "-fit off", "-lm none", "--parallel 1"):
            self.assertIn(part, joined)
        self.assertEqual(DEFAULTS["llm"]["backup_idle_s"], 2.5)
        self.assertEqual(DEFAULTS["llm"]["backup_warm_after_s"], 4.0)   # owner 03:40
        self.assertEqual(DEFAULTS["llm"]["backup"], "on_demand")
        # The always-loaded local brain keeps the whole model on the GPU.
        self.assertIn("-ngl 99", " ".join(brain.Brain(LLM).server_args()))


class PausedTest(Base):
    def test_out_of_credit_keeps_it_ready_until_resume(self):
        b = self.claude_brain(FakeClaude())
        loader = b.backup_loader
        self.paused = True
        loader.tick()                                                # loaded ahead
        self.assertEqual(self.w.events, ["start", "prime"])
        self.assertEqual(loader.last_load["why"], "paused")
        for i in range(3):
            self.at(10 * (i + 1))                                    # 10 s apart
            self.assertEqual(b.decide("pause the video", None), ("media", {"action": "pause"}))
            self.assertEqual(b.last_source, "local")
            self.assertFalse(b.last_backup["backup_loaded"])         # it was ready
            loader.tick()
            self.assertTrue(loader.is_loaded())
        self.assertEqual(b.client.calls, 0)                          # Claude not called
        self.assertEqual(self.loading_shown, [])
        self.paused = False                                          # "resume Claude"
        loader.tick()
        self.assertFalse(loader.is_loaded())                         # idle long enough
        self.assertEqual(self.w.gpu_mb, 0)

    def test_just_paused_loads_for_this_command_with_the_box_line(self):
        self.paused = True
        b = self.claude_brain(FakeClaude())
        self.assertEqual(b.decide("pause the video", None)[0], "media")
        self.assertEqual(self.loading_shown, ["paused"])
        self.assertEqual(b.last_backup["backup_why"], "paused")

    def test_claude_running_out_mid_command_uses_the_backup(self):
        client = FakeClaude(error=RuntimeError("Your credit balance is too low"))
        b = self.claude_brain(client)
        with mock.patch.object(credit, "mark_empty",
                               lambda *a: setattr(self, "paused", True)):
            self.assertEqual(b.decide("pause the video", None)[0], "media")
        self.assertEqual(b.last_source, "local")
        self.assertEqual(self.loading_shown, ["paused"])
        b.backup_loader.tick()
        self.assertTrue(b.backup_loader.is_loaded())                 # kept ready now

    def test_paused_at_start_loads_and_primes(self):
        self.paused = True
        b = self.claude_brain(FakeClaude(), start=True)
        self.assertTrue(b.backup_loader.is_loaded())
        self.assertEqual(self.w.events, ["start", "prime"])

    def test_claude_down_at_start_loads_it(self):
        b = self.claude_brain(FakeClaude(error=ConnectionError("no internet")), start=True)
        self.assertFalse(b.claude_ok)
        self.assertTrue(b.backup_loader.is_loaded())
        self.assertEqual(b.backup_loader.last_load["why"], "claude down")
        self.assertEqual(b.decide("pause", None)[0], "media")
        self.assertEqual(b.last_source, "local")

    def test_claude_back_unloads_at_once(self):
        b = self.claude_brain(FakeClaude(error=ConnectionError("no internet")), start=True)
        loader = b.backup_loader
        self.assertTrue(loader.is_loaded())
        b.claude_ok = True                                           # the retry worked
        loader.tick()
        self.assertFalse(loader.is_loaded())
        self.assertEqual(self.w.gpu_mb, 0)


class Conn(Exception):
    pass


class Timeo(Conn):
    pass


class GameRuleTest(Base):
    """Rule 31 (design note, a hard rule): no backup brain while a game runs."""

    def test_claude_fine_only_claude(self):
        self.game = "Counter-Strike 2"
        gate = threading.Event()
        b = self.claude_brain(FakeClaude(gate=gate))
        box = self.decide_in_thread(b)
        until(b.client.started.is_set, "Claude's call")
        self.at(3.0)
        time.sleep(0.05)
        gate.set()
        until(lambda: box.get("done"), "the decision")
        self.assertEqual(box["out"][0], "media")
        self.assertEqual(self.w.events, [])                          # no warm load

    def test_claude_error_during_a_game_says_so(self):
        self.game = "Fortnite"
        b = self.claude_brain(FakeClaude(error=TimeoutError("slow")))
        self.assertEqual(b.decide("pause", None), ("answer", {"text": cloud_brain.GAME_DOWN}))
        self.assertEqual(self.w.events, [])
        self.assertEqual(b.last_backup["backup_skipped"], "game: Fortnite")

    def flaky(self, *errors):
        """A Claude that fails with these, then answers; and the limit of each call."""
        sys.modules["anthropic"].APIConnectionError = Conn
        sys.modules["anthropic"].APITimeoutError = Timeo
        c, left, c.limits, plain = FakeClaude(), list(errors), [], FakeClaude.create

        def create(**req):
            c.limits.append(req.get("timeout"))
            c.error = left.pop(0) if left else None
            return plain(c, **req)
        c.create = create
        return c

    @mock.patch.dict(speed.DEFAULTS, {"keepalive_s": 0.0})     # counts this retry only, not keep-alive's fresh try
    def test_no_connection_during_a_game_is_tried_once_more(self):
        # 18 Dec 2026 21:23: "Pause." was lost to one timeout during a game.
        self.game = "Fortnite"
        for err in (Conn("refused"), Timeo("slow")):
            b = self.claude_brain(self.flaky(err))
            self.assertEqual(b.decide("play netflix", None)[0], "media")
            self.assertEqual((b.last_source, b.client.limits), ("claude", [None, b.QUICK_RETRY_LIMIT_S]))
        b = self.claude_brain(self.flaky(Conn("a"), Conn("b"), Conn("c")))
        self.assertEqual(b.decide("pause", None), ("answer", {"text": cloud_brain.GAME_DOWN}))
        self.assertEqual((b.last_source, b.client.calls), ("none", 2))   # "none": the app's own lanes
        self.assertEqual(self.w.events, [])

    @mock.patch.dict(speed.DEFAULTS, {"keepalive_s": 0.0})     # counts this retry only, not keep-alive's fresh try
    def test_no_second_try_for_other_errors_a_stop_or_with_a_backup(self):
        self.game = "Fortnite"
        b = self.claude_brain(self.flaky(ValueError("a bug")))
        b.decide("pause", None)
        self.assertEqual(b.client.calls, 1)
        b = self.claude_brain(self.flaky(Conn("refused")))
        b.cancel = threading.Event()
        plain = b.client.create

        def stopped(**req):
            b.cancel.set()
            return plain(**req)
        b.client.create = stopped
        self.assertEqual(b.decide("pause", None), ("ignore", {}))
        self.assertEqual(b.client.calls, 1)
        self.game = None
        b = self.claude_brain(self.flaky(Conn("refused")))
        b.decide("play netflix", None)
        self.assertEqual((b.client.calls, b.last_source), (1, "local"))

    def test_paused_during_a_game_says_so(self):
        self.game = "EA SPORTS FC"
        self.paused = True
        b = self.claude_brain(FakeClaude())
        self.assertEqual(b.decide("pause", None),
                         ("answer", {"text": cloud_brain.GAME_PAUSED}))
        self.assertIn("resume Claude", cloud_brain.GAME_PAUSED)
        b.backup_loader.tick()
        self.assertEqual(self.w.events, [])                          # not loaded ahead

    def test_a_game_unloads_a_ready_one_at_once_and_it_comes_back_after(self):
        self.paused = True
        b = self.claude_brain(FakeClaude())
        loader = b.backup_loader
        loader.tick()
        self.assertTrue(loader.is_loaded())
        self.game = "Counter-Strike 2"
        loader.tick()
        self.assertFalse(loader.is_loaded())
        self.assertEqual(self.w.gpu_mb, 0)
        with self.assertRaises(GameRunning):
            loader.load()                                            # the replay too
        self.game = None
        loader.tick()
        self.assertTrue(loader.is_loaded())                          # still paused: back


class RaceTest(Base):
    def test_a_request_during_unload_waits_and_reloads(self):
        b = self.claude_brain(FakeClaude(error=TimeoutError("x")))
        loader = b.backup_loader
        b.decide("one", None)
        self.at(3.0)
        self.w.stop_gate = threading.Event()
        unloading = threading.Thread(target=loader.tick, daemon=True)
        unloading.start()
        until(lambda: "stopping" in self.w.events, "the unload")
        box = self.decide_in_thread(b, "two")
        time.sleep(0.05)
        self.assertNotIn("done", box)                                # waits for the unload
        self.w.stop_gate.set()
        until(lambda: box.get("done"), "the decision")
        unloading.join(REAL_WAIT)
        self.assertEqual(box["out"], ("media", {"action": "pause"}))
        self.assertEqual([e for e in self.w.events if e in ("start", "stop")],
                         ["start", "stop", "start"])
        self.assertEqual(self.w.gpu_mb, FakeLlama.MB)
        self.assertEqual(loader.loads, 2)

    def test_no_idle_unload_while_a_command_uses_it(self):
        b = self.claude_brain(FakeClaude(error=TimeoutError("x")))
        loader = b.backup_loader
        b.decide("one", None)
        self.w.decide_gate = threading.Event()
        self.w.deciding.clear()
        box = self.decide_in_thread(b, "two")
        until(self.w.deciding.is_set, "the second answer")
        self.at(60)
        loader.tick()                                                # busy: no unload
        self.assertTrue(loader.is_loaded())
        self.w.decide_gate.set()
        until(lambda: box.get("done"), "the decision")
        loader.tick()
        self.assertTrue(loader.is_loaded())                          # just used
        self.at(62.5)
        loader.tick()
        self.assertFalse(loader.is_loaded())

    def test_shutdown_during_a_load(self):
        self.lend = FakeLend()
        b = self.claude_brain(FakeClaude(error=TimeoutError("x")))
        self.w.load_gate = threading.Event()                         # never opens
        box = self.decide_in_thread(b)
        until(self.w.loading.is_set, "the load")
        t = time.monotonic()
        b.stop()                                                     # Jarvis shuts down
        until(lambda: box.get("done"), "the decision")
        self.assertLess(time.monotonic() - t, REAL_WAIT)
        self.assertIn("error", box)
        self.assertFalse(b.backup_loader.is_loaded())
        self.assertEqual(self.w.gpu_mb, 0)
        self.assertEqual(self.lend.calls, [("needs", 3.0), ("done",)])
        with self.assertRaises(RuntimeError):
            b.decide("pause", None)                                  # no new load

    def test_the_watch_thread_unloads_on_the_fake_clock(self):
        b = self.claude_brain(FakeClaude(error=TimeoutError("x")))
        loader = b.backup_loader
        loader.start_watch()
        b.decide("one", None)
        used = self.clock.now()
        self.clock.to(2.4, used)
        time.sleep(0.05)
        self.assertTrue(loader.is_loaded())
        self.clock.to(2.6, used)
        until(lambda: not loader.is_loaded(), "the idle unload")
        self.assertEqual(self.w.gpu_mb, 0)
        b.stop()
        until(lambda: not loader._watch.is_alive(), "the watch to end")


class GpuLendTest(Base):
    def test_missing_module_just_loads(self):
        self.lend = None
        b = self.claude_brain(FakeClaude(error=TimeoutError("x")))
        self.assertEqual(b.decide("pause", None)[0], "media")
        self.assertTrue(b.backup_loader.is_loaded())

    def test_trainer_steps_aside_and_gets_it_back_after_the_unload(self):
        self.lend = FakeLend(True)
        b = self.claude_brain(FakeClaude(error=TimeoutError("x")))
        b.decide("pause", None)
        self.assertEqual(self.lend.calls, [("needs", 3.0)])
        self.at(10)
        b.backup_loader.tick()
        self.assertEqual(self.lend.calls, [("needs", 3.0), ("done",)])

    def test_trainer_refusing_still_loads_for_his_command(self):
        self.lend = FakeLend(False)
        b = self.claude_brain(FakeClaude(error=TimeoutError("x")))
        self.assertEqual(b.decide("pause", None)[0], "media")
        self.assertEqual(b.last_source, "local")
        self.at(10)
        b.backup_loader.tick()
        self.assertEqual(self.lend.calls, [("needs", 3.0), ("done",)])

    def test_graphics_memory_short_fewer_layers(self):
        # 2026-11-18 smoke test: with ~2.0 GB free, 20 layers didn't fit and it quit.
        self.w.max_layers = 12
        b = self.claude_brain(FakeClaude(error=TimeoutError("x")))
        self.assertEqual(b.decide("pause", None)[0], "media")
        self.assertEqual(b.backup_loader.last_load["gpu_layers"], 10)
        self.assertEqual(self.w.events, ["start", "start"])
        self.w.max_layers = -1                                       # nothing fits at all
        b.backup_loader.unload("test")
        with self.assertRaises(RuntimeError):
            b.decide("pause", None)

    def test_a_failed_load_hands_the_gpu_back(self):
        self.lend = FakeLend(True)
        self.w.fail_load = True
        b = self.claude_brain(FakeClaude(error=TimeoutError("x")))
        with self.assertRaises(RuntimeError):
            b.decide("pause", None)
        self.assertEqual(self.lend.calls, [("needs", 3.0), ("done",)])


class ReplayShareTest(Base):
    """The idle replay (jarvis.idlereplay) shares the loader; real commands win."""

    def loader(self):
        b = self.claude_brain(FakeClaude(error=TimeoutError("x")))
        return b, b.backup_loader

    def test_hold_keeps_it_and_release_unloads_at_once(self):
        b, loader = self.loader()
        self.assertEqual(loader.model_name, "Qwen3-4B-Instruct-2507-Q4_K_M.gguf")
        self.assertEqual(LocalBackup.CONFIG_KEY, "backup_model")
        loader.load()
        self.assertEqual(loader.decide("pause the video")[0], "media")   # replay's decide
        self.at(100)
        loader.tick()
        self.assertTrue(loader.is_loaded())                          # held: no idle unload
        loader.release()
        self.assertFalse(loader.is_loaded())                         # at once, not 2.5 s
        self.assertEqual(self.w.gpu_mb, 0)

    def test_release_while_a_command_needs_it_keeps_it_for_the_command(self):
        b, loader = self.loader()
        loader.load()
        self.w.decide_gate = threading.Event()
        box = self.decide_in_thread(b, "real command")
        until(self.w.deciding.is_set, "the command's answer")
        self.assertTrue(loader.needed())
        with self.assertRaises(BackupBusy):
            loader.decide("replay line")                             # the command wins
        loader.release()
        self.assertTrue(loader.is_loaded())                          # kept for the command
        self.w.decide_gate.set()
        until(lambda: box.get("done"), "the decision")
        self.assertFalse(loader.needed())
        loader.tick()
        self.assertTrue(loader.is_loaded())
        self.at(2.5)
        loader.tick()
        self.assertFalse(loader.is_loaded())                         # then the idle rule

    def test_a_command_uses_a_replay_loaded_model_at_once(self):
        b, loader = self.loader()
        loader.load()
        n = len(self.w.events)
        self.assertEqual(b.decide("pause", None)[0], "media")
        self.assertEqual(len(self.w.events), n)                      # no second load
        self.assertEqual(self.loading_shown, [])


class CommandLogTest(Base):
    def test_backup_fields_reach_the_command_log(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        b = self.claude_brain(FakeClaude(error=TimeoutError("x")))
        self.w.load_s = 1.2
        app = make_app(tmp.name, b, FakeTools())
        with mock.patch("jarvis.media.shared", side_effect=RuntimeError("no media here")):
            app.handle("pause the video", {"strong": True})
        lines = (Path(tmp.name) / "command_log.jsonl").read_text(encoding="utf-8").splitlines()
        entry = json.loads(lines[-1])
        self.assertEqual(entry["brain"], "local")
        self.assertIs(entry["backup_loaded"], True)
        self.assertEqual(entry["backup_load_ms"], 1200)
        self.assertEqual(entry["backup_why"], "error")


if __name__ == "__main__":
    unittest.main()
