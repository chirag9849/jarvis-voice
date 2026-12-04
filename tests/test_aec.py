"""The echo canceller (design note: "it has to recognize the voice that my
... desktop is playing, and then it has to cancel that out"). Made-up signals only:
never the real mic or speakers."""
import unittest

import numpy as np

from jarvis.aec import EchoCancel, FarQueue, StreamResampler

R = 16000


def tone(freq, rate, seconds):
    t = np.arange(int(rate * seconds)) / rate
    return (0.3 * np.sin(2 * np.pi * freq * t)).astype(np.float32)


def peak_freq(x, rate):
    spec = np.abs(np.fft.rfft(x * np.hanning(len(x))))
    return np.fft.rfftfreq(len(x), 1 / rate)[int(spec.argmax())]


class ResamplerTest(unittest.TestCase):
    def test_in_pieces_like_the_loopback(self):
        for rate in (44100, 48000):
            rs = StreamResampler(rate)
            x = tone(1000, rate, 1.0)
            out = np.concatenate([rs(x[i:i + 441]) for i in range(0, len(x), 441)])
            self.assertAlmostEqual(len(out), R, delta=2)
            self.assertAlmostEqual(peak_freq(out[1000:], R), 1000, delta=5)
            # no clicks where the pieces join: the tone stays smooth
            self.assertLess(np.abs(np.diff(out[1000:])).max(), 0.3 * 2 * np.pi * 1000 / R * 1.2)

    def test_too_high_for_16k_is_filtered_out(self):
        rs = StreamResampler(48000)
        out = rs(tone(12000, 48000, 0.5))
        self.assertLess(np.abs(out[800:]).max(), 0.01)


class FarQueueTest(unittest.TestCase):
    def test_leads_by_a_little_and_waits_when_dry(self):
        q = FarQueue()
        q.push("dev", R, np.ones(1000, np.float32))
        self.assertFalse(q.pop(1280).any())              # not primed yet: silence
        q.push("dev", R, np.ones(2000, np.float32))
        got = q.pop(1280)
        self.assertTrue(got.all())
        left = len(q._dev["dev"]["buf"])
        self.assertEqual(left, int(FarQueue.LEAD_S * R))  # keeps only the small reserve
        q.pop(1280)                                       # ran dry: waits for the reserve
        self.assertEqual(q.underflows, 1)
        self.assertFalse(q._dev["dev"]["primed"])

    def test_devices_are_summed_and_old_audio_dropped(self):
        q = FarQueue()
        for name in ("a", "b"):
            q.push(name, R, np.full(int(0.3 * R), 0.25, np.float32))
        self.assertAlmostEqual(float(q.pop(1280)[0]), 0.5, places=5)
        q.push("a", R, np.zeros(int(1.0 * R), np.float32))
        self.assertLessEqual(len(q._dev["a"]["buf"]), int(FarQueue.MAX_S * R))


def echo_scene(seconds=8.0, seed=0):
    """A noise-like "video", heard 60 ms later and quieter by the mic."""
    rng = np.random.default_rng(seed)
    far = (rng.standard_normal(int(R * seconds)) * 0.1).astype(np.float32)
    d = int(0.06 * R)
    near = np.concatenate([np.zeros(d, np.float32), far[:-d] * 0.4])
    near += (rng.standard_normal(len(near)) * 1e-4).astype(np.float32)
    return far, near.astype(np.float32)


def run_live(ec, q, far, near):
    """The loopback pushes every 10 ms; the mic pops 80 ms blocks."""
    out, fed = [], 0
    for k in range(len(near) // 1280):
        upto = min(len(far), (k + 1) * 1280 + int(0.05 * R))
        q.push("dev", R, far[fed:upto])
        fed = upto
        out.append(ec.process(near[k * 1280:(k + 1) * 1280]))
    return np.concatenate(out)


class EchoCancelTest(unittest.TestCase):
    def test_takes_the_pcs_sound_out(self):
        far, near = echo_scene()
        q = FarQueue()
        out = run_live(EchoCancel(q, mode="always"), q, far, near)
        tail = slice(int(R * 4), len(out))
        removed = 10 * np.log10(np.mean(near[tail] ** 2) / np.mean(out[tail] ** 2))
        self.assertGreater(removed, 15)

    def test_while_playing_leaves_a_silent_pc_alone(self):
        q = FarQueue()
        ec = EchoCancel(q, mode="while_playing")
        x = (np.random.default_rng(1).standard_normal(1280) * 0.05).astype(np.float32)
        q.push("dev", R, np.zeros(R, np.float32))
        self.assertIs(ec.process(x), x)                      # untouched, no work done
        self.assertEqual(ec.cleaned, 0)
        far, near = echo_scene(seconds=2.0)
        run_live(ec, q, far, near)
        self.assertGreater(ec.cleaned, 15)                   # cleaned while it plays
        held = ec.cleaned
        for _ in range(10):                                   # keeps going a moment after
            q.push("dev", R, np.zeros(1280, np.float32))
            ec.process(x)
        self.assertEqual(ec.cleaned, held + 10)
        for _ in range(60):
            q.push("dev", R, np.zeros(1280, np.float32))
            ec.process(x)
        self.assertLess(ec.cleaned, held + 70)               # then stops


if __name__ == "__main__":
    unittest.main()
