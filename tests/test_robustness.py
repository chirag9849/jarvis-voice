"""Jarvis, voice setup and the mic test must never end up running with no box
(2026-11-17: the mic test crashed before showing anything and kept the
"already open" lock). These cover the mic paths that led there."""
import threading
import unittest
from types import SimpleNamespace
from unittest import mock

import numpy as np

from jarvis import listener, mictest


class HealthLineTest(unittest.TestCase):
    """25 Dec 2026 05:33: four MemoryErrors, and nothing in the log said what ran out."""
    def test_the_line(self):
        from jarvis import app
        line = app._health()
        self.assertRegex(line, r"^health: memory \d+ MB, private \d+ MB, threads \d+")
        if app.os.name == "nt":
            self.assertRegex(line, r", free commit [1-9]\d* MB$")

    def test_every_ten_minutes_until_the_end_even_when_it_fails(self):
        from jarvis import app
        j = SimpleNamespace(_stopping=False, HEALTH_S=app.Jarvis.HEALTH_S)
        slept, lines = [], iter([MemoryError(), "health: x"])

        def sleep(s):
            slept.append(s)
            j._stopping = len(slept) == 2
        with mock.patch.object(app.time, "sleep", sleep), \
                mock.patch.object(app, "_health", side_effect=lines), \
                self.assertLogs("jarvis", "INFO") as logs:
            app.Jarvis._health_loop(j)
        self.assertEqual((slept, logs.output), ([600.0, 600.0], ["INFO:jarvis:health: x"]))


class FakeOverlay:
    def __init__(self):
        self.messages = []
        self.closed = False

    def message(self, text, status="Jarvis", error=False):
        self.messages.append((text, error))

    def hide(self):
        e = threading.Event()
        e.set()
        return e

    def close(self):
        self.closed = True

    def __getattr__(self, name):          # prompt, thinking, level, ...
        return lambda *a, **k: None


class FakeStream:
    def __init__(self, fail_start=False, **kw):
        self.fail_start, self.closed = fail_start, False

    def start(self):
        if self.fail_start:
            raise RuntimeError("Error starting stream")

    def close(self):
        self.closed = True


class OpenMicTest(unittest.TestCase):
    def test_retries_then_works(self):
        made = []

        def stream(**kw):
            made.append(FakeStream(fail_start=len(made) < 2))
            return made[-1]

        with mock.patch.object(listener.sd, "InputStream", side_effect=stream):
            s = listener.open_mic(5, tries=3, wait=0)
        self.assertIs(s, made[2])
        self.assertTrue(made[0].closed and made[1].closed)   # failed tries are closed

    def test_gives_up_after_tries(self):
        with mock.patch.object(listener.sd, "InputStream",
                               side_effect=lambda **kw: FakeStream(fail_start=True)):
            with self.assertRaises(RuntimeError):
                listener.open_mic(5, tries=2, wait=0)


class MicTestNoMicsTest(unittest.TestCase):
    def setUp(self):
        # mictest.run makes its output folder: a temp one, never data/mictest (review
        # 2026-11-18).
        import tempfile
        from pathlib import Path
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        p = mock.patch.object(mictest, "OUT", Path(tmp.name) / "mictest")
        p.start()
        self.addCleanup(p.stop)

    def test_no_mic_shows_a_message_and_closes(self):
        ov = FakeOverlay()
        with mock.patch.object(mictest, "input_mics", return_value=[(1, "Mic A")]), \
                mock.patch.object(mictest, "open_mic", side_effect=RuntimeError("busy")), \
                mock.patch.object(mictest.time, "sleep"):
            mictest.run(ov, {"audio": {"device": "Mic A"}})
        self.assertTrue(any("Couldn't open any microphone" in t for t, _ in ov.messages))
        self.assertTrue(ov.closed)

    def test_any_crash_still_closes_the_box(self):
        ov = FakeOverlay()
        with mock.patch.object(mictest, "input_mics", side_effect=OSError("no audio")), \
                mock.patch.object(mictest.time, "sleep"):
            mictest.run(ov, {"audio": {"device": "x"}})
        self.assertTrue(any(err for _, err in ov.messages))
        self.assertTrue(ov.closed)


class ListenerMicLossTest(unittest.TestCase):
    def test_a_mic_that_stays_gone_is_said_and_tried_again_never_shutdown(self):
        """25 Dec 2026: until then Jarvis turned itself off after 30 s."""
        ov = FakeOverlay()
        app = SimpleNamespace(shutdown=mock.Mock())
        lis = listener.Listener.__new__(listener.Listener)
        lis._running, lis.state, lis.overlay = True, "idle", ov
        lis._follow_request = None
        clock, pauses, told = Clock(), [], []

        def sleep(s):
            clock.t += s
            pauses.append(s)
            if clock.t > 1500:                   # 1,400 s without a mic
                lis._running = False

        def open_stream():
            told.append(lis._mic_told_at)
            raise RuntimeError("mic gone")

        lis._open_stream = open_stream
        with mock.patch.object(listener.time, "sleep", sleep), \
                mock.patch.object(listener.time, "monotonic", clock), \
                mock.patch.object(listener, "_refresh_devices"), \
                self.assertLogs("jarvis", "WARNING") as logs:
            lis._run(app)
        app.shutdown.assert_not_called()
        said = [t for t, err in ov.messages if err and "isn't working" in t]
        self.assertEqual(len(said), 3)           # after 30 s, then every 10 minutes
        self.assertEqual(pauses[0], 2.0)
        self.assertEqual(max(pauses), listener.MIC_RETRY_MAX_S)
        self.assertEqual(sum(1 for r in logs.records if r.exc_info), 1)   # one traceback

    def test_a_question_waiting_when_the_mic_goes_is_dropped(self):
        """Else it is asked when the mic is back, hours later, without "Hey Jarvis"."""
        for asked, pending in ((dict(_follow_request=(0, "Which show?")), None),
                               (dict(_relisten_gen=0), None),
                               (dict(_follow_request=(0, "Sure?")), {"confirm": object()})):
            with self.subTest(asked=asked, pending=pending):
                ov = FakeOverlay()
                app = SimpleNamespace(cancel_follow_up=mock.Mock(), _pending=pending)
                app.cancel_follow_up.side_effect = lambda: setattr(app, "_pending", None)
                lis = listener.Listener.__new__(listener.Listener)
                lis.state, lis.overlay = "busy", ov
                lis._state_lock = threading.Lock()
                lis._mic_told_at = 990.0             # told 10 s ago: he hears why again
                for k, v in asked.items():
                    setattr(lis, k, v)
                lis._say_mic_gone(app, 1000.0)
                app.cancel_follow_up.assert_called_once()
                self.assertEqual(lis.state, "idle")
                self.assertFalse(lis._asked_to_listen())
                # "Not confirmed" keeps the box; the note comes at the next try.
                self.assertEqual(len(ov.messages), 0 if pending else 1)
                lis._say_mic_gone(app, 1004.0)
                self.assertEqual(len(ov.messages), 1)

    def test_a_running_command_keeps_its_state_when_the_mic_goes(self):
        lis = listener.Listener.__new__(listener.Listener)
        lis.state, lis.overlay = "busy", FakeOverlay()
        lis._state_lock = threading.Lock()
        app = SimpleNamespace(cancel_follow_up=mock.Mock())
        lis._say_mic_gone(app, 1000.0)
        app.cancel_follow_up.assert_not_called()
        self.assertEqual((lis.state, lis.overlay.messages), ("busy", []))

    def test_it_says_so_when_the_mic_is_back(self):
        ov = FakeOverlay()
        lis = listener.Listener.__new__(listener.Listener)
        lis._running, lis.state, lis.overlay = True, "idle", ov
        lis._mic_told_at = 5.0
        lis._step = lambda x, app: None
        n = {"n": 0}

        class Stream(FakeStream):
            def read(self, k):
                n["n"] += 1
                if n["n"] >= 60:
                    lis._running = False
                return np.zeros((k, 1), np.float32), False
        lis._open_stream = lambda: Stream()
        lis.cfg = {"audio": {"mic_watch": False}}
        lis._run(SimpleNamespace(shutdown=mock.Mock()))
        self.assertEqual([t for t, _ in ov.messages], ["Your mic works again."])
        self.assertEqual(lis._mic_told_at, 0.0)

    def test_reopens_after_a_short_dropout(self):
        ov = FakeOverlay()
        app = SimpleNamespace(shutdown=mock.Mock())
        lis = listener.Listener.__new__(listener.Listener)
        lis._running, lis.state, lis.overlay = True, "busy", ov
        lis.MIC_GRACE_S = 30
        reads = {"n": 0}

        class Stream(FakeStream):
            def read(self, n):
                reads["n"] += 1
                if reads["n"] >= 3:
                    lis._running = False          # stop the test after a few reads
                return np.zeros((n, 1), np.float32), False

        lis._open_stream = mock.Mock(side_effect=[RuntimeError("blip"), Stream()])
        lis._busy_step = lambda x, app: None     # the stop-word ear isn't under test here
        lis._follow_request = None
        with mock.patch.object(listener.time, "sleep"), \
                mock.patch.object(listener, "_refresh_devices"):
            lis._run(app)
        self.assertEqual(lis._open_stream.call_count, 2)
        app.shutdown.assert_not_called()


class Clock:
    def __init__(self):
        self.t = 100.0

    def __call__(self):
        return self.t


class BlockFailedTest(unittest.TestCase):
    """25 Dec 2026 05:33: a MemoryError in the wake model was taken for a dead mic, and
    Jarvis was some 25 s from turning itself off."""

    def run_blocks(self, step, seconds=120, state="idle", **attrs):
        clock, ov = Clock(), FakeOverlay()
        lis = listener.Listener.__new__(listener.Listener)
        lis._running, lis.state, lis.overlay = True, state, ov
        lis.cfg = {"audio": {"mic_watch": False}}
        lis._reset_wake, lis._ring = mock.Mock(), []
        lis._follow = False
        for k, v in attrs.items():
            setattr(lis, k, v)
        lis._step = lambda x, app: step(lis, x)

        class Stream(FakeStream):
            def read(self, n):
                clock.t += n / listener.RATE
                if clock.t > 100 + seconds:
                    lis._running = False
                return np.zeros((n, 1), np.float32), False

        lis._open_stream = mock.Mock(side_effect=lambda: Stream())
        app = SimpleNamespace(shutdown=mock.Mock(), command_dropped=mock.Mock(),
                              wake_ended=mock.Mock())
        with mock.patch.object(listener.time, "monotonic", clock), \
                mock.patch.object(listener.time, "sleep",
                                  lambda s: setattr(clock, "t", clock.t + s)), \
                mock.patch.object(listener, "_refresh_devices"), \
                self.assertLogs("jarvis", "INFO") as logs:
            listener.log.info("start")
            lis._run(app)
        return lis, app, ov, logs.records

    def test_every_block_failing_never_shuts_down_or_reopens_the_mic(self):
        def step(lis, x):
            raise MemoryError()
        lis, app, ov, logs = self.run_blocks(step)
        app.shutdown.assert_not_called()
        self.assertEqual(lis._open_stream.call_count, 1)     # the mic itself is fine
        errors = [r for r in logs if r.levelname == "ERROR"]
        self.assertEqual(len(errors), 2)                     # once a minute, 1,500 failures
        self.assertIs(errors[0].exc_info[0], MemoryError)
        self.assertFalse(any("microphone failed" in r.getMessage() for r in logs))
        self.assertEqual(len(ov.messages), 1)                # and he is told, once
        self.assertIn("can't process", ov.messages[0][0])

    def test_one_failed_block_is_skipped_and_the_listen_goes_on(self):
        n = {"n": 0}

        def step(lis, x):
            n["n"] += 1
            if n["n"] == 5:
                raise MemoryError()
        lis, app, ov, _ = self.run_blocks(step, seconds=3, state="listening")
        self.assertEqual(lis.state, "listening")
        self.assertEqual(ov.messages, [])
        self.assertGreater(n["n"], 30)
        self.assertTrue(lis._reset_due)

    def test_a_listen_whose_blocks_keep_failing_ends_and_says_so(self):
        def step(lis, x):
            raise MemoryError()
        lis, app, ov, _ = self.run_blocks(step, seconds=2, state="listening")
        self.assertEqual(lis.state, "idle")
        app.wake_ended.assert_called_once_with(False)        # the sound comes back up
        self.assertIn("say it again", ov.messages[0][0])

    def test_a_command_lost_on_its_way_to_the_finish_thread_leaves_no_busy_state(self):
        def step(lis, x):
            if lis.state == "listening":
                lis.state = "busy"
                raise RuntimeError("can't start new thread")
        lis, app, ov, _ = self.run_blocks(step, seconds=1, state="listening")
        self.assertEqual(lis.state, "idle")                  # not deaf for good
        app.command_dropped.assert_called_once_with(0)
        self.assertEqual(len(ov.messages), 1)

    def test_a_question_that_could_not_open_leaves_no_busy_state(self):
        def step(lis, x):
            if lis._follow_request is not None:
                lis._follow_request = None
                raise MemoryError()
        lis, app, ov, _ = self.run_blocks(step, seconds=1, state="busy",
                                          _follow_request=(0, "Which one?"))
        self.assertEqual(lis.state, "idle")

    def test_a_running_command_is_left_alone(self):
        def step(lis, x):
            raise MemoryError()
        lis, app, ov, _ = self.run_blocks(step, seconds=20, state="busy")
        self.assertEqual(lis.state, "busy")
        self.assertEqual(ov.messages, [])


class HungReadTest(unittest.TestCase):
    """A mic read that never returns: Jarvis was deaf and looked fine."""

    def make(self, streams):
        ov = FakeOverlay()
        lis = listener.Listener.__new__(listener.Listener)
        lis._running, lis.state, lis.overlay = True, "idle", ov
        lis.cfg = {"audio": {"mic_watch": False}}
        lis.blocks = []
        lis._step = lambda x, app: lis.blocks.append(threading.current_thread())
        lis._open_stream = lambda: next(streams)
        self.app = SimpleNamespace(shutdown=mock.Mock())
        self.addCleanup(setattr, lis, "_running", False)
        return lis, ov

    def begin(self, lis):
        lis._thread = threading.Thread(target=lis._run, args=(self.app,), daemon=True)
        lis._thread.start()

    def look(self, lis, times):
        seen, looks = None, 0
        for _ in range(times):
            seen, looks = lis._look_at_read(self.app, seen, looks)

    def wait(self, cond):
        for _ in range(1000):
            if cond():
                return True
            threading.Event().wait(0.005)
        return False

    def stream(self, gate):
        """Its first read hangs until `gate` is set."""
        class Hangs(FakeStream):
            def read(self, n):
                gate.wait(20)
                return np.zeros((n, 1), np.float32), False
        s = Hangs()
        self.addCleanup(gate.set)
        return s

    def works(self):
        class Works(FakeStream):
            def read(self, n):
                threading.Event().wait(0.002)
                return np.zeros((n, 1), np.float32), False
        return Works()

    def test_a_hung_read_is_left_behind_and_the_mic_opened_again(self):
        gate = threading.Event()
        hung = self.stream(gate)
        lis, ov = self.make(iter([hung, self.works()]))
        with mock.patch.object(listener, "_refresh_devices") as refresh:
            self.begin(lis)
            first = lis._thread
            self.assertTrue(self.wait(lambda: lis._reading))
            self.look(lis, listener.READ_HUNG_LOOKS)         # the first look only notes it
            self.assertIs(lis._thread, first)
            self.look(lis, listener.READ_HUNG_LOOKS + 1)
            self.assertIsNot(lis._thread, first)
            self.assertTrue(self.wait(lambda: len(lis.blocks) > 5))
            self.assertIn("stopped answering", ov.messages[0][0])
            lis._refresh()                                   # it would close the hung stream
            refresh.assert_not_called()
            gate.set()                                       # the old read returns after all
            first.join(5)
            self.assertFalse(first.is_alive())
            self.assertTrue(hung.closed)
            self.assertNotIn(first, lis.blocks)              # and does nothing with it
            lis._refresh()
            refresh.assert_called_once()

    def test_reads_that_return_are_never_a_hang(self):
        lis, ov = self.make(iter([self.works()]))
        self.begin(lis)
        first, seen, looks = lis._thread, None, 0
        for _ in range(30):
            seen, looks = lis._look_at_read(self.app, seen, looks)
            threading.Event().wait(0.006)
        self.assertIs(lis._thread, first)
        self.assertEqual(ov.messages, [])

    def test_a_mic_that_always_hangs_is_given_up_with_a_word(self):
        gate = threading.Event()
        lis, ov = self.make(iter(lambda: self.stream(gate), None))
        self.begin(lis)
        for _ in range(listener.READ_HUNG_MAX + 1):
            self.assertTrue(self.wait(lambda: lis._reading))
            self.look(lis, listener.READ_HUNG_LOOKS + 1)
        last = lis._thread
        self.look(lis, listener.READ_HUNG_LOOKS + 1)
        self.assertIs(lis._thread, last)                     # no thread after thread
        self.assertIn("doesn't answer", ov.messages[-1][0])
        self.assertNotIn(last, lis._hung)                    # plugged in again: it goes on
        self.app.shutdown.assert_not_called()


if __name__ == "__main__":
    unittest.main()
