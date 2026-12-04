"""The mic watch (jarvis.micwatch, design note): a mic that drops audio is reported in
the box, and Jarvis goes back to his own mic after a fallback. Fakes only: a fake clock,
fake streams, a fake device list. Never the real mic, devices or box."""
import threading
import time
import unittest
from types import SimpleNamespace
from unittest import mock

import numpy as np

from jarvis import listener, micwatch

RATE, BLOCK = 16000, 1280


def feed(meter, share, seconds, start=0.0, overflow_at=None):
    """Reads of BLOCK frames arriving as a mic delivering `share` of real time would."""
    t, out = start, []
    step = BLOCK / RATE / share
    while t < start + seconds:
        t += step
        out.append(meter.step(BLOCK, overflow_at is not None and abs(t - overflow_at) < step, t))
    return t, [v for v in out if v]


class DeliveryMeterTest(unittest.TestCase):
    def test_a_full_mic_says_nothing(self):
        m = micwatch.DeliveryMeter(RATE)
        _, said = feed(m, 1.0, 60)
        self.assertEqual(said, [])
        self.assertAlmostEqual(m.share, 1.0, places=2)

    def test_the_webcam_at_63_percent_is_low_after_two_windows(self):
        m = micwatch.DeliveryMeter(RATE)
        t, said = feed(m, 0.637, 25)          # warm-up window + 1 low window: not yet
        self.assertEqual(said, [])
        t, said = feed(m, 0.637, 12, start=t)
        self.assertEqual(said, ["low"])
        self.assertAlmostEqual(m.share, 0.637, places=2)

    def test_back_to_full_says_ok_once(self):
        m = micwatch.DeliveryMeter(RATE)
        t, said = feed(m, 0.6, 40)
        self.assertIn("low", said)
        t, said = feed(m, 1.0, 40, start=t)
        # the window that straddles the change can still be low; then "ok" exactly once
        self.assertEqual(said[-1], "ok")
        self.assertEqual(said.count("ok"), 1)
        self.assertLessEqual(said.count("low"), 1)

    def test_jarvis_falling_behind_is_not_the_mic(self):
        # overflow = the reads came too late and PortAudio dropped audio: not judged
        m = micwatch.DeliveryMeter(RATE)
        t, _ = feed(m, 1.0, 11)
        said = []
        for k in range(4):
            t, s = feed(m, 0.5, 10, start=t, overflow_at=t + 5)
            said += s
        self.assertEqual(said, [])

    def test_a_stall_starts_a_fresh_window(self):
        m = micwatch.DeliveryMeter(RATE)
        t, _ = feed(m, 1.0, 15)
        self.assertIsNone(m.step(BLOCK, False, t + 30))   # the PC slept 30 s
        t, said = feed(m, 1.0, 25, start=t + 30)
        self.assertEqual(said, [])
        self.assertAlmostEqual(m.share, 1.0, places=2)

    def test_reset_skips_the_first_window_again(self):
        m = micwatch.DeliveryMeter(RATE)
        t, _ = feed(m, 1.0, 30)
        m.reset()
        t, said = feed(m, 0.5, 15, start=t)    # warm-up after reopening + not 2 windows
        self.assertEqual(said, [])


class GateAndTextTest(unittest.TestCase):
    def test_says_it_once_then_every_ten_minutes(self):
        g = micwatch.WarnGate(again_s=600)
        self.assertTrue(g.low(0))
        self.assertFalse(g.low(10))
        self.assertFalse(g.low(599))
        self.assertTrue(g.low(600))
        self.assertTrue(g.ok())
        self.assertFalse(g.ok())
        self.assertTrue(g.low(601))

    def test_texts(self):
        t = micwatch.low_text(0.637, "Microphone Array (Lenovo FHD Webcam Audio)")
        self.assertIn("64%", t)
        self.assertIn("Unplug the webcam", t)
        self.assertIn("Unplug the mic", micwatch.low_text(0.5, "Microphone (Blue Yeti)"))
        f = micwatch.fallback_text("Lenovo FHD Webcam", "Microphone (NVIDIA Broadcast)")
        self.assertIn("Lenovo FHD Webcam", f)
        self.assertIn("NVIDIA Broadcast", f)
        for text in (t, f):
            self.assertNotIn("—", text)

    def test_named_mic_present(self):
        names = lambda: ["Microphone (NVIDIA Broadcast)",
                         "Microphone Array (Lenovo FHD Webcam Audio)"]
        self.assertTrue(micwatch.named_mic_present("lenovo fhd webcam", names))
        self.assertFalse(micwatch.named_mic_present("Blue Yeti", names))
        self.assertFalse(micwatch.named_mic_present("", names))

        def broken():
            raise OSError("COM")
        self.assertFalse(micwatch.named_mic_present("Lenovo", broken))


class FakeOverlay:
    def __init__(self):
        self.messages = []

    def message(self, text, status="Jarvis", error=False, full=False):
        self.messages.append((text, status, error))

    def hide(self):
        pass


class FakeClock:
    def __init__(self):
        self.t = 1000.0

    def __call__(self):
        return self.t


class ListenerMicTest(unittest.TestCase):
    """listener._run with fake streams and a fake clock."""

    def make(self, cfg=None):
        lis = listener.Listener.__new__(listener.Listener)
        lis._running, lis.state, lis.overlay = True, "idle", FakeOverlay()
        lis.cfg = cfg or {"audio": {"device": "Lenovo FHD Webcam"}}
        lis._follow_request = None
        lis._step = lambda x, app: None          # wake models etc. not under test
        lis.MIC_GRACE_S = 30
        return lis

    def stream(self, lis, clock, share, reads, after=None):
        class Stream:
            n = 0

            def read(self, n):
                Stream.n += 1
                clock.t += n / RATE / share
                if Stream.n >= reads:
                    if after:
                        after()
                    else:
                        lis._running = False
                return np.zeros((n, 1), np.float32), False

            def close(self):
                pass
        return Stream()

    def test_a_mic_dropping_a_third_shows_the_box_note(self):
        lis, clock = self.make(), FakeClock()
        lis._open_stream = mock.Mock(return_value=self.stream(lis, clock, 0.63, 500))
        with mock.patch.object(listener.time, "monotonic", clock), \
                mock.patch.object(listener.time, "sleep"):
            lis._run(SimpleNamespace(shutdown=mock.Mock()))
        notes = [m for m in lis.overlay.messages if "only sending" in m[0]]
        self.assertEqual(len(notes), 1)          # once, not every window
        self.assertIn("63%", notes[0][0])
        self.assertTrue(notes[0][2])             # error colour

    def test_no_note_while_a_command_runs(self):
        lis, clock = self.make(), FakeClock()
        lis.state = "busy"
        lis._open_stream = mock.Mock(return_value=self.stream(lis, clock, 0.63, 500))
        with mock.patch.object(listener.time, "monotonic", clock), \
                mock.patch.object(listener.time, "sleep"):
            lis._run(SimpleNamespace(shutdown=mock.Mock()))
        self.assertEqual(lis.overlay.messages, [])

    def test_a_full_mic_shows_nothing(self):
        lis, clock = self.make(), FakeClock()
        lis._open_stream = mock.Mock(return_value=self.stream(lis, clock, 1.0, 800))
        with mock.patch.object(listener.time, "monotonic", clock), \
                mock.patch.object(listener.time, "sleep"):
            lis._run(SimpleNamespace(shutdown=mock.Mock()))
        self.assertEqual(lis.overlay.messages, [])

    def test_mic_watch_off_shows_nothing(self):
        lis, clock = self.make({"audio": {"device": "Lenovo", "mic_watch": False}}), FakeClock()
        lis._open_stream = mock.Mock(return_value=self.stream(lis, clock, 0.5, 500))
        with mock.patch.object(listener.time, "monotonic", clock), \
                mock.patch.object(listener.time, "sleep"):
            lis._run(SimpleNamespace(shutdown=mock.Mock()))
        self.assertEqual(lis.overlay.messages, [])

    def test_switches_back_to_his_mic_when_it_returns(self):
        lis, clock = self.make(), FakeClock()
        opened = []

        def open_stream():
            # first open: his mic missing (fallback); second: his mic again
            fallback = not opened
            opened.append("fallback" if fallback else "his")
            lis._on_fallback, lis._mic_name = fallback, (
                "Microphone (NVIDIA Broadcast)" if fallback else
                "Microphone Array (Lenovo FHD Webcam Audio)")
            lis._named_back = False
            return self.stream(lis, clock, 1.0, 10_000 if fallback else 5)

        lis._open_stream = open_stream
        looks = []

        def look():
            looks.append(clock.t)
            if len(looks) >= 2:                  # back on the second look
                lis._named_back = True

        lis._look_for_mic = look
        refresh = mock.Mock()
        with mock.patch.object(listener.time, "monotonic", clock), \
                mock.patch.object(listener.time, "sleep"), \
                mock.patch.object(listener, "_refresh_devices", refresh):
            lis._run(SimpleNamespace(shutdown=mock.Mock()))
        self.assertEqual(opened, ["fallback", "his"])
        refresh.assert_called_once()             # PortAudio re-read with the stream closed
        self.assertEqual(len(looks), 2)
        self.assertAlmostEqual(looks[1] - looks[0], micwatch.RECHECK_S, delta=0.2)
        self.assertTrue(any("Back on your own mic" in m[0] for m in lis.overlay.messages))
        self.assertEqual(lis._look_every, micwatch.RECHECK_S)

    def test_switch_that_lands_on_the_fallback_again_backs_off(self):
        lis, clock = self.make(), FakeClock()
        opens = {"n": 0}

        def open_stream():
            opens["n"] += 1
            lis._on_fallback, lis._mic_name = True, "Microphone (NVIDIA Broadcast)"
            lis._named_back = False
            if opens["n"] >= 3:
                return self.stream(lis, clock, 1.0, 3)
            return self.stream(lis, clock, 1.0, 10_000)

        lis._open_stream = open_stream
        lis._look_for_mic = lambda: setattr(lis, "_named_back", True)
        with mock.patch.object(listener.time, "monotonic", clock), \
                mock.patch.object(listener.time, "sleep"), \
                mock.patch.object(listener, "_refresh_devices"):
            lis._run(SimpleNamespace(shutdown=mock.Mock()))
        self.assertEqual(opens["n"], 3)
        self.assertEqual(lis._look_every, micwatch.RECHECK_S * 4)   # 5 -> 10 -> 20 s

    def test_open_stream_notes_a_fallback_once(self):
        lis = self.make()
        with mock.patch.object(listener, "find_input_device", return_value=(None, False)), \
                mock.patch.object(listener.sd, "query_devices",
                                  return_value={"name": "Microphone (NVIDIA Broadcast)"}), \
                mock.patch.object(listener, "open_mic", return_value="stream"):
            self.assertEqual(lis._open_stream(), "stream")
            lis._open_stream()
        self.assertTrue(lis._on_fallback)
        notes = [m for m in lis.overlay.messages if "isn't there" in m[0]]
        self.assertEqual(len(notes), 1)
        with mock.patch.object(listener, "find_input_device", return_value=(7, True)), \
                mock.patch.object(listener.sd, "query_devices",
                                  return_value={"name": "Microphone Array (Lenovo FHD "
                                                        "Webcam Audio)"}), \
                mock.patch.object(listener, "open_mic", return_value="stream"):
            lis._open_stream()
        self.assertFalse(lis._on_fallback)

    def test_look_for_mic_runs_off_the_listener_thread(self):
        lis = self.make()
        seen = {}

        def present(name):
            seen["thread"] = threading.current_thread().name
            seen["name"] = name
            return True

        with mock.patch.object(micwatch, "named_mic_present", present):
            lis._look_for_mic()
            t0 = time.monotonic()
            while lis._looking and time.monotonic() - t0 < 2:
                time.sleep(0.01)
        self.assertTrue(lis._named_back)
        self.assertEqual(seen["thread"], "mic-look")
        self.assertEqual(seen["name"], "Lenovo FHD Webcam")


if __name__ == "__main__":
    unittest.main()
