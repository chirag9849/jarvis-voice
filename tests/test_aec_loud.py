"""Echo cancelling with LOUD music (design note: "for it to catch 'Hey Jarvis'
when a song or something is playing at a loud volume ... go back to how Zoom does it").
Made-up signals only: never the real mic, speakers or files under data/."""
import unittest

import numpy as np

from jarvis.aec import (AlignedEcho, DelayFinder, EchoCancel, FarQueue, KalmanEcho,
                        make_canceller)

R = 16000
B = 1280
LIVE = AlignedEcho.KALMAN          # the settings Jarvis runs with


def music(seconds, seed=0):
    """Noise-like "music": coloured noise with a slow beat, like a song's spectrum."""
    rng = np.random.default_rng(seed)
    x = rng.standard_normal(int(R * seconds))
    from scipy.signal import lfilter
    x = lfilter([1.0], [1.0, -0.7], x)
    t = np.arange(len(x)) / R
    x *= 0.6 + 0.4 * np.abs(np.sin(2 * np.pi * 1.0 * t))
    return (x / np.sqrt(np.mean(x ** 2)) * 0.1).astype(np.float32)


def voice(seconds, seed=1):
    """A made-up voice: a 140 Hz buzz with syllables (4 a second)."""
    rng = np.random.default_rng(seed)
    t = np.arange(int(R * seconds)) / R
    buzz = sum(np.sin(2 * np.pi * 140 * k * t + rng.uniform(0, 6)) / k for k in range(1, 20))
    syll = np.clip(np.sin(2 * np.pi * 4 * t), 0, None) ** 2
    v = buzz * syll
    return (v / np.sqrt(np.mean(v ** 2)) * 0.1).astype(np.float32)


def room(x, seed=2, nonlin=False):
    """The PC's sound at the mic: a direct path 2 ms late plus a 60 ms decaying tail.
    nonlin: a loud speaker squashing its peaks first."""
    rng = np.random.default_rng(seed)
    if nonlin:
        p = 4 * np.sqrt(np.mean(x ** 2))
        x = np.tanh(3.0 * x / p) * p / 3.0
    h = rng.standard_normal(int(0.06 * R)) * np.exp(-np.arange(int(0.06 * R)) / (0.015 * R))
    h *= 0.3
    h[:32] = 0
    h[32] = 1.0
    return np.convolve(x, h)[: len(x)].astype(np.float32)


def db(a, b):
    return 10 * np.log10(np.mean(a ** 2) / (np.mean(b ** 2) + 1e-15))


def voice_kept(out, v):
    """How loud the voice's own spectral peaks are in out, vs the voice alone (dB). Blind
    to phase (AEC3's high-pass filter shifts it) and to small delays."""
    def spec(x):
        fr = np.lib.stride_tricks.sliding_window_view(x, 512)[::256] * np.hanning(512)
        return np.abs(np.fft.rfft(fr, axis=1)) ** 2
    n = min(len(out), len(v))
    O, V = spec(out[:n]), spec(v[:n])
    m = V > 0.05 * V.max(axis=1, keepdims=True)
    m &= V.sum(axis=1, keepdims=True) > 0.1 * V.sum(axis=1).max()
    return float(10 * np.log10(O[m].sum() / V[m].sum()))


def live(pipe, far, ref, mic, lead_s, stall_at=None):
    """The listener's timing: the loopback pushes 10 ms packets, the reference LEAD_S
    ahead of its echo in the mic; the mic thread cleans 80 ms blocks."""
    out, fed, lead = [], 0, int(lead_s * R)
    for k in range(len(mic) // B):
        target = min(len(ref), ((k + 1) * B + lead) // 160 * 160)
        if stall_at is not None and stall_at <= k < stall_at + 2:
            target = fed                       # the loopback thread is held up 160 ms
        while fed + 160 <= target:
            far.push("dev", R, ref[fed:fed + 160])
            fed += 160
        out.append(np.asarray(pipe.process(mic[k * B:(k + 1) * B]), np.float32))
    return np.concatenate(out)


def scene(seconds, delay_s, nonlin=False, seed=0):
    """(reference, echo at the mic): the echo trails the reference by delay_s."""
    ref = music(seconds + 1, seed)
    d = int(delay_s * R)
    echo = room(np.concatenate([np.zeros(d, np.float32), ref]), seed + 2, nonlin)
    return ref, echo[: int(seconds * R)]


class DelayFinderTest(unittest.TestCase):
    def feed(self, f, mic, ref):
        for k in range(len(mic) // B):
            f.add(mic[k * B:(k + 1) * B], ref[k * B:(k + 1) * B])
        return f.delay

    def test_finds_delays_past_aec3s_reach(self):
        for delay_s in (0.33, 0.65):                    # AEC3 stops near 0.5 s
            ref, echo = scene(6.0, delay_s)
            got = self.feed(DelayFinder(), echo, ref[: len(echo)])
            self.assertIsNotNone(got)
            self.assertAlmostEqual(got / R, delay_s + 0.002, delta=0.0015)   # + direct path

    def test_his_voice_alone_finds_nothing(self):
        ref = music(6.0)
        f = DelayFinder()
        self.assertIsNone(self.feed(f, voice(6.0), ref))
        self.assertLess(f.confidence, DelayFinder.MIN_CONF)

    def test_silent_pc_keeps_the_last_delay(self):
        ref, echo = scene(6.0, 0.3)
        f = DelayFinder()
        d = self.feed(f, echo, ref[: len(echo)])
        self.assertEqual(self.feed(f, voice(4.0), np.zeros(4 * R, np.float32)), d)

    def test_small_wobble_ignored_big_change_followed(self):
        ref, echo = scene(6.0, 0.3)
        f = DelayFinder()
        d = self.feed(f, echo, ref[: len(echo)])
        ref2, echo2 = scene(5.0, 0.3 + 0.004, seed=5)    # 4 ms: below MOVE_S
        self.assertEqual(self.feed(f, echo2, ref2[: len(echo2)]), d)
        ref3, echo3 = scene(5.0, 0.4, seed=6)            # 100 ms: a new delay
        self.assertAlmostEqual(self.feed(f, echo3, ref3[: len(echo3)]) / R, 0.402, delta=0.0015)


class KalmanEchoTest(unittest.TestCase):
    def run_aligned(self, ec, mic, ref, margin=int(0.024 * R)):
        """The reference fed `margin` samples ahead of its echo, like AlignedEcho does,
        in 80 ms blocks."""
        r = np.concatenate([ref[margin:], np.zeros(margin, np.float32)])
        return np.concatenate([ec.process(mic[i:i + B], r[i:i + B])
                               for i in range(0, len(mic) - B + 1, B)])

    def test_fixed_latency_for_mic_blocks(self):
        """The mic's 80 ms blocks are whole hops: n_fft - hop late, nothing else changed
        while the PC's sound is silent."""
        ec = KalmanEcho()
        x = np.zeros(5 * B, np.float32)
        x[1000] = 0.5
        out = np.concatenate([ec.process(x[i:i + B], np.zeros(B, np.float32))
                              for i in range(0, len(x), B)])
        self.assertEqual(ec.latency, 256)
        self.assertEqual(int(np.argmax(np.abs(out))), 1000 + ec.latency)
        self.assertAlmostEqual(float(out[1000 + ec.latency]), 0.5, places=3)

    def test_flush_drops_old_audio_keeps_the_filter(self):
        """Cancelling resumes after a silent spell: nothing from before leaks out."""
        ref = music(2.0)
        ec = KalmanEcho(**LIVE)
        self.run_aligned(ec, room(ref), ref)
        z = np.zeros(B, np.float32)
        self.assertGreater(float(np.abs(ec.process(z, z)).max()), 1e-4)   # the old tail
        learnt = ec.W.copy()
        ec.flush()
        self.assertEqual(float(np.abs(ec.process(z, z)).max()), 0.0)
        self.assertTrue(np.array_equal(ec.W, learnt))

    def test_any_block_size_keeps_its_length(self):
        ec = KalmanEcho()
        sizes = (333, 1280, 1000, 1387, 7, 2000)
        outs = [ec.process(np.ones(n, np.float32) * 0.01, np.zeros(n, np.float32))
                for n in sizes]
        self.assertEqual([len(o) for o in outs], list(sizes))
        self.assertLess(ec.latency, 512)

    def test_takes_out_a_linear_echo(self):
        ref = music(8.0)
        echo = room(ref)
        ec = KalmanEcho(**LIVE)
        out = self.run_aligned(ec, echo, ref)
        lat = ec.latency
        self.assertGreater(db(echo[4 * R:7 * R], out[4 * R + lat:7 * R + lat]), 22)   # ~30
        # 50% overlap (the class's plain defaults) does less: ~17 dB in eval_aec's room
        plain = KalmanEcho()
        out2 = self.run_aligned(plain, echo, ref)
        self.assertGreater(db(echo[4 * R:7 * R], out2[4 * R + plain.latency:7 * R + plain.latency]),
                           12)

    def test_residual_suppressor_takes_more_of_the_leftovers(self):
        """res: what the linear filter leaves goes further down (a video's "Okay,
        Charles" fired his model from -50..-67 dBFS leftovers, 2026-11-18)."""
        ref = music(8.0)
        echo = room(ref)
        on, off = KalmanEcho(**LIVE), KalmanEcho(**{**LIVE, "res": 0.0})
        a, b = self.run_aligned(on, echo, ref), self.run_aligned(off, echo, ref)
        lat = on.latency
        seg = slice(5 * R + lat, 7 * R + lat)
        self.assertGreater(db(echo[5 * R:7 * R], a[seg]), db(echo[5 * R:7 * R], b[seg]) + 2)
        self.assertLess(on.leak, 0.2)                    # it measured a small leftover

    def test_keeps_his_voice_where_aec3_mutes_it(self):
        """The music 10 dB louder than him at the mic (live 2026-11-18, up to ~18 dB): the
        Kalman canceller lets his voice through; AEC3's suppressor takes it out with the
        music (his clips over a song at -10 dB: his model's median 0.03 through AEC3)."""
        from pywebrtc_audio import EchoCanceller
        ref = music(8.0)
        echo = room(ref)
        v = np.zeros(len(echo), np.float32)
        seg = slice(5 * R, 7 * R)
        v[seg] = voice(2.0) * np.sqrt(np.mean(echo ** 2) / 10.0) / 0.1
        ec = KalmanEcho(**LIVE)
        out = self.run_aligned(ec, echo + v, ref)
        lat = ec.latency
        kept_k = voice_kept(out[5 * R + lat:7 * R + lat], v[seg])
        a = self.run_aligned(EchoCanceller(sample_rate=R, num_channels=1), echo + v, ref)
        kept_a = voice_kept(a[5 * R + 128:7 * R + 128], v[seg])   # AEC3: 8 ms late
        self.assertLess(abs(kept_k), 1.5)                    # ~0.05 dB
        self.assertLess(kept_a, kept_k - 6)                  # ~-19..-30 dB
        # and the filter didn't fall apart while he talked: echo still removed after
        self.assertGreater(db(echo[7 * R:8 * R - B], out[7 * R + lat:8 * R - B + lat]), 20)

    def test_cubed_reference_helps_a_squashing_speaker(self):
        ref = music(8.0)
        echo = room(ref, nonlin=True)
        lat = KalmanEcho(**LIVE).latency
        lin = self.run_aligned(KalmanEcho(**{**LIVE, "nl_taps": 0}), echo, ref)
        nl = self.run_aligned(KalmanEcho(**LIVE), echo, ref)
        tail = slice(5 * R + lat, 7 * R + lat)
        self.assertGreater(db(echo[5 * R:7 * R], nl[tail]),             # ~20 vs ~13 dB
                           db(echo[5 * R:7 * R], lin[tail]) + 4)


class AlignedEchoTest(unittest.TestCase):
    def test_long_delay_aec3_cannot_reach(self):
        """The reference 650 ms ahead of its echo (a Bluetooth headset): past AEC3's
        ~500 ms search, still removed once lined up."""
        ref, echo = scene(10.0, 0.0)
        mic = echo + (np.random.default_rng(3).standard_normal(len(echo)) * 1e-4) \
            .astype(np.float32)
        tail = slice(7 * R, 9 * R)
        q1 = FarQueue()
        old = live(EchoCancel(q1, mode="always"), q1, ref, mic, lead_s=0.65)
        q2 = FarQueue()
        new_pipe = AlignedEcho(q2, mode="always")
        new = live(new_pipe, q2, ref, mic, lead_s=0.65)
        lat = new_pipe.latency
        self.assertLess(db(mic[tail], old[tail]), 6)
        self.assertGreater(db(mic[tail], new[tail.start + lat:tail.stop + lat]), 12)
        self.assertAlmostEqual(new_pipe.finder.delay / R, 0.65 - FarQueue.LEAD_S + 0.002,
                               delta=0.012)

    def test_while_playing_leaves_a_silent_pc_alone(self):
        q = FarQueue()
        ec = AlignedEcho(q, mode="while_playing")
        x = (np.random.default_rng(1).standard_normal(B) * 0.05).astype(np.float32)
        for _ in range(5):
            q.push("dev", R, np.zeros(B, np.float32))
            self.assertIs(ec.process(x), x)
        self.assertEqual(ec.cleaned, 0)

    def test_gets_back_after_the_reference_jumps(self):
        """The loopback thread held up: FarQueue runs dry and re-primes, so the reference
        stream jumps against the mic. The delay is found again and the echo goes."""
        ref, echo = scene(14.0, 0.0)
        q = FarQueue()
        pipe = AlignedEcho(q, mode="always")
        out = live(pipe, q, ref, echo, lead_s=0.36, stall_at=int(6 * R / B))
        lat = pipe.latency
        self.assertGreater(q.underflows, 0)
        self.assertGreater(db(echo[11 * R:13 * R], out[11 * R + lat:13 * R + lat]), 12)

    def test_status_line(self):
        q = FarQueue()
        self.assertIn("delay ? ms", AlignedEcho(q).status())


class ChoiceTest(unittest.TestCase):
    def test_engine_switch(self):
        from jarvis.config import DEFAULTS
        self.assertEqual(DEFAULTS["audio"]["echo_engine"], "kalman")
        q = FarQueue()
        self.assertIsInstance(make_canceller(q, "while_playing", "kalman"), AlignedEcho)
        self.assertIsInstance(make_canceller(q, "while_playing", "aec3"), EchoCancel)
        self.assertIsInstance(make_canceller(q, "always", "AEC3 "), EchoCancel)
        self.assertEqual(make_canceller(q, "always", "kalman").mode, "always")


if __name__ == "__main__":
    unittest.main()
