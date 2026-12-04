"""The clean stop (2026-12-02): Jarvis's named event Local\\JarvisStop, the contract's stop_fallback and task_name.
Fake kernel and fake World only; nothing real is signalled."""
import threading
import time
import unittest
from pathlib import Path

from suite import status, tasks
from suite.contract import ContractError, validate
from suite.context import make_ctx

from jarvis import stopevent

from tests.suite_fakes import FakeWorld, temp_root, write_part

FALLBACK = {"kind": "command", "value": ["powershell.exe", "-NoProfile", "-Command", "Stop-Process -Name pythonw"]}


class FakeKernel:
    def __init__(self, existed=False, handle=7, fails=False):
        self.existed, self.handle, self.fails = existed, handle, fails
        self.names, self.resets, self.closed = [], [], []
        self.set = threading.Event()
        self.waits = 0

    def create_event(self, name):
        if self.fails:
            raise OSError("no")
        self.names.append(name)
        return self.handle, self.existed

    def reset(self, handle):
        self.resets.append(handle)
        self.set.clear()

    def wait(self, handle, ms):
        self.waits += 1
        return self.set.wait(0.01)

    def close(self, handle):
        self.closed.append(handle)


class StopEventTests(unittest.TestCase):
    def tearDown(self):
        stopevent.stop(2.0)
        stopevent._thread = None

    def test_the_event_name_is_the_one_in_suite_json(self):
        import json
        data = json.loads((Path(__file__).resolve().parent.parent / "suite.json").read_text(encoding="utf-8"))
        self.assertEqual(data["stop"], {"kind": "event", "value": stopevent.STOP_EVENT})
        self.assertEqual(stopevent.STOP_EVENT, "Local\\JarvisStop")
        # no kill-by-command-line fallback: it ended ANY "-m jarvis" on the PC, the owner's own Jarvis too. The
        # Suite's last resort now ends only programs in the part's own venv (release check 2026-12-04).
        self.assertNotIn("stop_fallback", data)

    def test_setting_the_event_runs_the_stop_once(self):
        kernel, got = FakeKernel(), threading.Event()
        thread = stopevent.start(got.set, kernel=kernel)
        self.assertEqual(kernel.names, ["Local\\JarvisStop"])
        self.assertFalse(got.is_set())
        kernel.set.set()
        self.assertTrue(got.wait(3))
        thread.join(3)
        self.assertEqual(kernel.closed, [7])                      # the handle is let go

    def test_an_old_set_event_is_reset_at_start(self):
        kernel = FakeKernel(existed=True)
        kernel.set.set()
        got = threading.Event()
        stopevent.start(got.set, kernel=kernel)
        time.sleep(0.1)
        self.assertEqual(kernel.resets, [7])
        self.assertFalse(got.is_set())

    def test_no_event_means_no_thread(self):
        self.assertIsNone(stopevent.start(lambda: None, kernel=FakeKernel(fails=True)))
        self.assertIsNone(stopevent.start(lambda: None, kernel=FakeKernel(handle=0)))

    def test_a_failing_shutdown_does_not_escape(self):
        kernel, done = FakeKernel(), threading.Event()

        def boom():
            done.set()
            raise RuntimeError("x")
        thread = stopevent.start(boom, kernel=kernel)
        kernel.set.set()
        self.assertTrue(done.wait(3))
        thread.join(3)
        self.assertFalse(thread.is_alive())

    def test_stop_leaves_the_wait(self):
        kernel = FakeKernel()
        thread = stopevent.start(lambda: None, kernel=kernel)
        stopevent.stop(3.0)
        self.assertFalse(thread.is_alive())

    def test_uses_a_private_windll(self):
        text = (Path(stopevent.__file__)).read_text(encoding="utf-8")
        self.assertIn('ctypes.WinDLL("kernel32"', text)
        self.assertNotIn("ctypes.windll", text.replace("`ctypes.windll`", ""))

    def test_the_app_calls_shutdown_and_starts_only_on_real_starts(self):
        try:
            from jarvis.app import Jarvis
        except Exception as err:                                  # pragma: no cover
            self.skipTest(f"the app does not import here: {err}")
        calls = []
        app = Jarvis.__new__(Jarvis)
        app.shutdown = lambda: calls.append("shutdown")
        app._on_stop_event()
        self.assertEqual(calls, ["shutdown"])
        source = (Path(__file__).resolve().parent.parent / "jarvis" / "app.py").read_text(encoding="utf-8")
        at = source.index("stopevent.start(self._on_stop_event)")
        self.assertIn("if not self.dry_run", source[max(0, at - 300):at])


class Base(unittest.TestCase):
    def setUp(self):
        self.tmp = temp_root()
        self.root = Path(self.tmp.name)
        (self.root / "suite").mkdir()
        self.world = FakeWorld()

    def tearDown(self):
        self.tmp.cleanup()

    def ctx_with(self, **over):
        write_part(self.root, "jarvis", running={"kind": "mutex", "value": "Local\\J"}, **over)
        ctx = make_ctx(self.root, self.world, self.root / "suite")
        ctx.state.record_install("windows", ["jarvis"], "3.12", self.world.now())
        return ctx


class FallbackTests(Base):
    def stop(self, **over):
        return validate({"id": "x", "title": "X", "about": "A.", "start": ["pythonw", "-m", "x"],
                         "running": {"kind": "mutex", "value": "Local\\X"}, "platforms": ["windows"],
                         "requirements": "r.txt", **over}, self.root)

    def test_contract_accepts_a_command_fallback_with_a_stop(self):
        part = self.stop(stop={"kind": "event", "value": "Local\\XStop"}, stop_fallback=FALLBACK)
        self.assertEqual(part.stop_fallback, FALLBACK)

    def test_contract_refuses_a_fallback_without_a_stop_or_not_a_command(self):
        with self.assertRaises(ContractError):
            self.stop(stop_fallback=FALLBACK)
        with self.assertRaises(ContractError):
            self.stop(stop={"kind": "event", "value": "Local\\XStop"},
                      stop_fallback={"kind": "event", "value": "Local\\Other"})

    def test_task_name_rules(self):
        self.assertEqual(self.stop(task_name="Sub-Agent 05 - Rain").task_name, "Sub-Agent 05 - Rain")
        for bad in ("a\\b", "a/b", "x" * 81, "a:b", "   "):
            with self.assertRaises(ContractError):
                self.stop(task_name=bad)
        self.assertEqual(tasks.task_name("x"), "Suite - x")
        self.assertEqual(tasks.task_name("x", "Sub-Agent 05 - Rain"), "Sub-Agent 05 - Rain")

    def test_the_event_alone_stops_a_part_that_listens(self):
        ctx = self.ctx_with(stop={"kind": "event", "value": "Local\\JarvisStop"}, stop_fallback=FALLBACK)
        self.world.mutexes.add("Local\\J")
        orig = self.world.event_signal
        self.world.event_signal = lambda name: (self.world.mutexes.discard("Local\\J"), orig(name))[1]
        ok, _ = status.stop_part(ctx, ctx.part("jarvis"), wait_s=0)
        self.assertTrue(ok)
        self.assertEqual(self.world.events, ["Local\\JarvisStop"])
        self.assertEqual(self.world.ran, [])                       # the kill command was not needed

    def test_the_kill_command_is_used_when_the_event_is_refused(self):
        ctx = self.ctx_with(stop={"kind": "event", "value": "Local\\JarvisStop"}, stop_fallback=FALLBACK)
        self.world.mutexes.add("Local\\J")
        self.world.event_ok = False
        from suite.world import Ran
        self.world.run_hook = lambda argv, cwd, inp: (self.world.mutexes.discard("Local\\J"), Ran(0, ""))[1]
        ok, _ = status.stop_part(ctx, ctx.part("jarvis"), wait_s=0)
        self.assertTrue(ok)
        self.assertEqual(len(self.world.ran), 1)

    def test_the_kill_command_is_used_when_the_event_did_not_end_the_part(self):
        ctx = self.ctx_with(stop={"kind": "event", "value": "Local\\JarvisStop"}, stop_fallback=FALLBACK)
        self.world.mutexes.add("Local\\J")                         # an old Jarvis: nobody listens, the mutex stays
        from suite.world import Ran
        self.world.run_hook = lambda argv, cwd, inp: (self.world.mutexes.discard("Local\\J"), Ran(0, ""))[1]
        ok, _ = status.stop_part(ctx, ctx.part("jarvis"), wait_s=0)
        self.assertTrue(ok)
        self.assertEqual(self.world.events, ["Local\\JarvisStop"])
        self.assertEqual(len(self.world.ran), 1)


if __name__ == "__main__":
    unittest.main()
