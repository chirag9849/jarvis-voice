"""What Jarvis costs while nothing happens (25 Dec 2026). Fake devices and clocks only: no
sound, no mic, no windows."""
import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

WINDOWS = sys.platform == "win32"


class FakeEndpoint:
    """Windows' own device object: an id, and interfaces on request."""

    def __init__(self, dev_id, sessions=()):
        self.dev_id, self.sessions = dev_id, list(sessions)

    def GetId(self):
        return self.dev_id

    def Activate(self, *_):
        sessions = self.sessions
        enum = SimpleNamespace(GetCount=lambda: len(sessions), GetSession=lambda i: sessions[i])
        face = SimpleNamespace(GetSessionEnumerator=lambda: enum, of=self.dev_id)
        face.QueryInterface = lambda _: face
        return face


def fake_session(pid):
    ctl = SimpleNamespace(GetProcessId=lambda: pid, pid=pid)
    ctl.QueryInterface = lambda _: ctl
    return ctl


@unittest.skipUnless(WINDOWS, "needs pycaw")
class ListingDevices(unittest.TestCase):
    """The lists read every few seconds take ids only, never every property of every device."""

    def setUp(self):
        from pycaw.pycaw import AudioUtilities
        self.outputs = [FakeEndpoint("out-a"), FakeEndpoint("out-b")]
        self.inputs = [FakeEndpoint("mic", [fake_session(11), fake_session(0)])]
        self.named = []

        def enum(flow, state):
            self.assertEqual(state, 1)                        # active devices only
            found = list(self.inputs if flow == 1 else self.outputs)
            return SimpleNamespace(GetCount=lambda: len(found), Item=lambda i: found[i])

        def create(dev):
            self.named.append(dev.dev_id)
            return SimpleNamespace(FriendlyName=f"Name of {dev.dev_id}")

        speakers = FakeEndpoint("out-a", [fake_session(21), fake_session(22), fake_session(0)])
        enumerator = SimpleNamespace(EnumAudioEndpoints=enum,
                                     GetDefaultAudioEndpoint=lambda flow, role: speakers)
        heavy = mock.Mock(side_effect=AssertionError("reads every property of every device"))
        for name, value in (("GetDeviceEnumerator", lambda: enumerator), ("CreateDevice", create),
                            ("GetAllDevices", heavy), ("GetAllSessions", heavy),
                            ("GetSpeakers", heavy)):
            patch = mock.patch.object(AudioUtilities, name, value)
            patch.start()
            self.addCleanup(patch.stop)

    def test_loopback_reads_a_name_once_and_follows_plugging(self):
        from jarvis.loopback import Loopback
        lb = Loopback()
        first = lb._devices()
        self.assertEqual({k: n for k, (_, n) in first.items()},
                         {"out-a": "Name of out-a", "out-b": "Name of out-b"})
        self.assertIs(first["out-a"][0], self.outputs[0])     # the object _Device activates
        lb._devices()
        self.assertEqual(self.named, ["out-a", "out-b"])
        unplugged = self.outputs.pop(0)
        self.outputs.append(FakeEndpoint("out-c"))
        self.assertEqual(sorted(lb._devices()), ["out-b", "out-c"])
        self.outputs.append(unplugged)                        # plugged back in
        self.assertEqual(lb._devices()["out-a"][1], "Name of out-a")
        self.assertEqual(self.named, ["out-a", "out-b", "out-c", "out-a"])

    def test_meters_and_sessions(self):
        from jarvis.pcaudio import OutputMeter
        self.assertEqual([m.of for m in OutputMeter._read_meters()], ["out-a", "out-b"])
        names = {11: "Wispr Flow.exe", 21: "brave.exe", 22: "steam.exe"}
        with mock.patch("psutil.Process",
                        lambda pid: SimpleNamespace(name=lambda: names[pid])):
            self.assertEqual([a for a, _ in OutputMeter._read_capture_sessions()], ["Wispr Flow"])
            self.assertEqual([m.pid for m in OutputMeter._read_media_sessions()], [21])


class PersonalWakeBuffer(unittest.TestCase):
    """The personal wake model keeps 1 s of audio instead of 10: same features, same scores,
    right after start, after the buffer has filled many times over, and after a reset."""

    def test_same_features_and_scores_with_a_short_buffer(self):
        import tempfile
        from collections import deque
        from pathlib import Path

        import numpy as np

        from jarvis import wakeword as W
        rng = np.random.default_rng(3)
        audio = [(rng.standard_normal(1280) * rng.uniform(0.005, 0.3)).astype(np.float32)
                 for _ in range(60)]                          # 4.8 s: well past the 1 s kept
        odd = [audio[0][:700], np.concatenate(audio[1:4])[:3000], audio[4][:580]]
        dim = W.FRAMES * 96
        model = {"w": rng.standard_normal(dim).astype(np.float32) / 100, "b": np.float32(0),
                 "mean": np.zeros(dim, np.float32), "std": np.ones(dim, np.float32)}
        with tempfile.TemporaryDirectory() as d:
            W.save(model, 0.5, Path(d) / "m.npz")

            def run(full: bool):
                # openWakeWord starts (and resets) its features from random noise: same seed,
                # or two runs never match.
                np.random.seed(7)
                m = W.PersonalWake(Path(d) / "m.npz")
                if full:
                    m.features.raw_data_buffer = deque(maxlen=10 * W.RATE)     # as openWakeWord makes it
                else:
                    self.assertLessEqual(m.features.raw_data_buffer.maxlen, W.RATE)
                out = []
                for turn in range(2):
                    for chunk in audio + odd + audio[:10]:
                        score = m.score(chunk)
                        out.append(np.append(m.last, score))
                    np.random.seed(8)
                    m.reset()
                return np.array(out)

            np.testing.assert_array_equal(run(full=False), run(full=True))


class SilentOutputs(unittest.TestCase):
    """Six outputs, silent most of the day: no FFT and no filter for silence, same numbers."""

    def test_envelope(self):
        import numpy as np

        from jarvis import loopback as L
        noise = (np.random.default_rng(1).standard_normal(4800) * 0.1).astype(np.float32)
        env = L.Envelope(48000)
        env.add(noise, 1.0)
        before = env.series(-1e9)[1]
        with mock.patch.object(L.np.fft, "rfft", side_effect=AssertionError("FFT of silence")):
            env.add(np.zeros(9600, np.float32), 2.0)
        t, e = env.series(1.5)
        self.assertEqual(len(e), 10)                          # 200 ms of 20 ms frames
        self.assertTrue((e == np.log10(L.FLOOR)).all())
        env.add(noise, 3.0)
        np.testing.assert_array_equal(env.series(2.5)[1], before)

    def test_resampler(self):
        import numpy as np

        from jarvis.aec import StreamResampler
        noise = (np.random.default_rng(2).standard_normal(4800) * 0.1).astype(np.float32)
        zeros = np.zeros(9600, np.float32)
        a, b = StreamResampler(48000), StreamResampler(48000)
        for i, x in enumerate([zeros, noise, zeros, zeros, noise[:471], zeros]):
            # b never sees an exact zero, so it always filters, as before
            got, want = a(x), b(x if x.any() else np.full(len(x), 1e-30, np.float32))
            self.assertEqual(len(got), len(want), i)
            np.testing.assert_allclose(got, want, rtol=0, atol=1e-9, err_msg=str(i))
        with mock.patch("jarvis.aec._sosfilt", side_effect=AssertionError("filtered silence")):
            self.assertEqual(len(a(zeros)), 3200)             # rung out by the zeros above

    def test_reading_a_device(self):
        """Packets of one read, turned to mono together: sound, silence and flagged silence."""
        import ctypes

        import numpy as np

        from jarvis.loopback import _Device
        rng = np.random.default_rng(4)
        for bits, kind in ((32, np.float32), (16, np.int16)):
            sound = (rng.standard_normal((480, 2)) * (0.1 if bits == 32 else 3000)).astype(kind)
            quiet = np.zeros((480, 2), kind)
            for packets in ([(sound, 0), (quiet, 0), (sound, 2)], [(quiet, 0), (sound, 2)]):
                left = [(p, f, ctypes.create_string_buffer(p.tobytes())) for p, f in packets]
                freed = []
                d = _Device.__new__(_Device)
                d.bits, d.ch, d.align, d.rate, d.last_data = bits, 2, bits // 4, 48000, 0.0
                d.cap = SimpleNamespace(
                    GetNextPacketSize=lambda: len(left[0][0]) if left else 0,
                    GetBuffer=lambda: (ctypes.addressof(left[0][2]), len(left[0][0]),
                                       left[0][1], 0, 0),
                    ReleaseBuffer=lambda n: freed.append((n, left.pop(0))))
                scale = 1 if bits == 32 else 32768
                want = np.concatenate([
                    np.zeros(len(p), np.float32) if f & 2 else
                    (p.astype(np.float32) / scale).mean(axis=1) for p, f in packets])
                got = d.read()
                self.assertEqual(got.dtype, np.float32)
                np.testing.assert_array_equal(got, want)
                self.assertEqual([n for n, _ in freed], [480] * len(packets))


class OnlyTheFilterOfScipy(unittest.TestCase):
    """The one scipy function used, without the 58 MB of scipy.signal around it."""

    def test_same_filter_and_same_sound(self):
        import numpy as np
        from scipy.signal import butter, sosfilt

        from jarvis import aec
        x = (np.random.default_rng(5).standard_normal(4800) * 0.1).astype(np.float32)
        for rate in (22050, 32000, 44100, 48000, 88200, 96000, 192000):
            want = butter(8, 7200, fs=rate, output="sos")
            got = aec._lowpass(7200, rate)
            np.testing.assert_allclose(got, want, rtol=1e-12, atol=0)
            y, zi = aec._load_filter()(want, x, np.zeros((4, 2)))
            y0, zi0 = sosfilt(want, x, zi=np.zeros((4, 2)))
            np.testing.assert_array_equal(y, y0)
            np.testing.assert_array_equal(zi, zi0)
        with self.assertRaises(ValueError):                   # as scipy says: too low a rate
            aec.StreamResampler(8000)

    def test_scipy_signal_is_not_loaded_and_is_the_fallback(self):
        import subprocess
        code = ("import sys, numpy as np\nfrom unittest import mock\nfrom jarvis import aec\n"
                "x = np.ones(480, np.float32)\na = aec.StreamResampler(48000)(x)\n"
                "assert 'scipy.signal' not in sys.modules\n"
                "with mock.patch('importlib.util.spec_from_file_location', side_effect=OSError):\n"
                "    aec._filter = None\n    b = aec.StreamResampler(48000)(x)\n"
                "assert 'scipy.signal' in sys.modules and (a == b).all()\n")
        got = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True)
        self.assertEqual(got.returncode, 0, got.stderr)


class StreamedFeatures(unittest.TestCase):
    """openWakeWord's embedding model fed only the new 80 ms: the features it gives whole."""

    def setUp(self):
        import numpy as np

        from jarvis import wakeword as W
        self.np, self.W = np, W
        self.dir = tempfile.TemporaryDirectory()
        self.addCleanup(self.dir.cleanup)
        dim = W.FRAMES * 96
        self.file = Path(self.dir.name) / "m.npz"
        W.save({"w": np.random.default_rng(3).standard_normal(dim).astype(np.float32) / 100,
                "b": np.float32(0), "mean": np.zeros(dim, np.float32),
                "std": np.ones(dim, np.float32)}, 0.5, self.file)

    def load(self):
        self.np.random.seed(7)               # openWakeWord starts its features from noise
        return self.W.PersonalWake(self.file)

    def test_same_features_through_resets_and_uneven_chunks(self):
        np = self.np
        from jarvis.wakestream import StreamEmbedding
        rng = np.random.default_rng(6)
        audio = (rng.standard_normal(40 * 1280) * np.repeat(rng.uniform(0, .3, 40), 1280)) \
            .astype(np.float32)
        audio[8 * 1280:14 * 1280] = 0
        with mock.patch.object(self.W.PersonalWake, "_stream_features"):
            whole = self.load()
        fast = self.load()
        self.assertIsInstance(fast.features.embedding_model_predict, StreamEmbedding)
        self.assertIsNone(fast.features.embedding_model)
        for turn, size in enumerate((1280, 700, 3000, 1280)):
            for m in (whole, fast):
                np.random.seed(turn)
                m.reset()
            for i in range(0, len(audio) - size, size):
                a, b = whole.score(audio[i:i + size]), fast.score(audio[i:i + size])
                np.testing.assert_allclose(fast.last, whole.last, rtol=0, atol=1e-3)
                self.assertAlmostEqual(a, b, places=4)

    def test_only_the_new_frames_are_worked_out(self):
        np = self.np
        fast = self.load().features.embedding_model_predict
        seen, real = [], fast._run
        fast._run = lambda frames, state: seen.append(len(frames)) or real(frames, state)
        mel = np.random.default_rng(1).normal(3, 2, (120, 32)).astype(np.float32)
        for start in (0, 8, 16, 17, 25, 25):     # 17 and the second 25 don't continue
            fast(mel[None, start:start + 76, :, None])
        self.assertEqual(seen, [76, 8, 8, 76, 8, 76])

    def test_a_model_it_does_not_know_is_run_whole(self):
        with mock.patch("jarvis.wakestream.streaming", side_effect=ValueError("other model")), \
                self.assertLogs("jarvis", "WARNING"):
            m = self.load()
        self.assertIsNotNone(m.features.embedding_model)
        m.score(self.np.zeros(1280, self.np.float32))


class RetrainWaitsForGames(unittest.TestCase):
    """Rule 31: the wake retrain, like the other background jobs, waits while a game runs."""

    def test_no_retrain_during_a_game_then_one_after_it(self):
        from jarvis import app, games, wakelearn
        jarvis = SimpleNamespace(_stopping=False)
        slept = [0]
        gaming = [True]
        started = []                        # the 15-minute round each retrain started in

        def sleep(_):
            slept[0] += 1
            if slept[0] == 2 * 15 * 60:     # two rounds with a game, then it ends
                gaming[0] = False
            if slept[0] == 3 * 15 * 60 + 1:
                jarvis._stopping = True

        def start():
            started.append(slept[0] // (15 * 60))
            return SimpleNamespace(poll=lambda: None)

        with mock.patch.object(app.time, "sleep", sleep), \
                mock.patch.object(games, "is_gaming", lambda: gaming[0]), \
                mock.patch.object(wakelearn, "retrain_due", lambda _: True), \
                mock.patch.object(wakelearn, "start_retrain", start):
            app.Jarvis._wake_learning_loop(jarvis)
        self.assertEqual(started, [2])      # none in round 1; the game ends as round 2 is checked


if __name__ == "__main__":
    unittest.main()
