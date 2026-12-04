"""Jarvis, voice setup and the mic test must never end up running with no box
(2026-11-17: the mic test crashed before showing anything and kept the
"already open" lock). These cover the mic paths that led there."""
import threading
import time
import unittest
from types import SimpleNamespace
from unittest import mock

from jarvis import listener, mictest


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
    def test_turns_jarvis_off_when_the_mic_never_comes_back(self):
        ov = FakeOverlay()
        app = SimpleNamespace(shutdown=mock.Mock())
        lis = listener.Listener.__new__(listener.Listener)
        lis._running, lis.state, lis.overlay = True, "idle", ov
        lis.MIC_GRACE_S = 0.05
        lis._follow_request = None
        lis._open_stream = mock.Mock(side_effect=RuntimeError("mic gone"))
        with mock.patch.object(listener.time, "sleep"), \
                mock.patch.object(listener, "_refresh_devices"):
            t0 = time.monotonic()
            while lis._running and not app.shutdown.called and time.monotonic() - t0 < 5:
                lis._run(app)
        app.shutdown.assert_called_once()
        self.assertTrue(any("turned off" in t for t, _ in ov.messages))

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
                import numpy as np
                return np.zeros((n, 1), np.float32), False

        lis._open_stream = mock.Mock(side_effect=[RuntimeError("blip"), Stream()])
        lis._busy_step = lambda x, app: None     # the stop-word ear isn't under test here
        lis._follow_request = None
        with mock.patch.object(listener.time, "sleep"), \
                mock.patch.object(listener, "_refresh_devices"):
            lis._run(app)
        self.assertEqual(lis._open_stream.call_count, 2)
        app.shutdown.assert_not_called()


if __name__ == "__main__":
    unittest.main()
