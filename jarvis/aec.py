"""Echo cancelling for the mic, the way meeting apps do it (design note:
"it has to recognize the voice that my Windows, like my desktop, is playing, and then
it has to cancel that out. How does Zoom typically do it ...").

What the PC plays (every output device, from the loopback thread) is the reference.
WebRTC's AEC3 (pywebrtc-audio, Apache-2.0) learns how that sound comes back into the
mic (room, headphone leak, the webcam mic's own processing) and subtracts it, every
10 ms, before the wake word models, the voice check and speech-to-text hear the mic.

Timing: AEC3 needs the reference no LATER than its echo in the mic (it finds the exact
delay itself). The loopback thread pushes what it captures; the mic thread pops one
mic block's worth per block, keeping only LEAD_S queued (a reserve for the loopback
thread's next read), so the reference is as fresh as possible. Simulated on his own
clips (2026-11-17 22:40), delays 20-400 ms: 20-29 dB of a video on speakers removed,
the video's best personal-wake score 0.57-0.95 -> 0.12-0.45, his "Hey Jarvis" over
it 0.65-0.89 -> 0.78-0.99. A deep queue (0.16 s) made the reference late and failed
below 140 ms of delay.

2026-11-18 (loud music, audio.echo_engine "kalman", the default): AEC3's suppressor is
built for human ears; with the music louder than him it muted his "Hey Jarvis" along
with the music (his model's median 0.04 at 10 dB under a song). AlignedEcho lines the
reference up itself (DelayFinder: the loopback leads the mic by ~360 ms here, past
AEC3's reach at times), cancels with a Kalman filter and suppresses only where the
leftover echo outweighs the rest: median 0.97 there, words heard as without music.
"""
from __future__ import annotations

import logging
import math
import os
import threading
from pathlib import Path

import numpy as np

log = logging.getLogger("jarvis")
RATE = 16000


def _load_filter():
    """scipy.signal.sosfilt for one stream: (sos, x, zi) -> (y, zi). The same compiled code,
    loaded from its own file: importing scipy.signal takes 58 MB for this one function (25 Dec
    2026). Same bits out. All of scipy.signal when that file is not as expected."""
    try:
        from importlib import machinery, util
        folder = Path(util.find_spec("scipy").origin).parent / "signal"
        spec = util.spec_from_file_location("_sosfilt", next(
            f for end in machinery.EXTENSION_SUFFIXES for f in folder.glob("_sosfilt" + end)))
        module = util.module_from_spec(spec)
        spec.loader.exec_module(module)
        in_place = module._sosfilt
    except Exception as e:
        log.info("sound filter: using all of scipy.signal (%s: %s)", type(e).__name__, e)
        # One maths thread, or it sets aside 490 MB (see __main__); children start clean.
        mine = "OPENBLAS_NUM_THREADS" not in os.environ
        if mine:
            os.environ["OPENBLAS_NUM_THREADS"] = "1"
        try:
            from scipy.signal import sosfilt
        finally:
            if mine:
                del os.environ["OPENBLAS_NUM_THREADS"]
        return lambda sos, x, zi: sosfilt(sos, x, zi=zi)

    def run(sos: np.ndarray, x: np.ndarray, zi: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
        y, zi = np.array(x, np.float64)[None], np.array(zi, np.float64)[None]
        in_place(sos, y, zi)
        return y[0], zi[0]
    return run


_filter = None              # _load_filter's function, once something plays


def _sosfilt(sos: np.ndarray, x: np.ndarray, zi: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    global _filter
    if _filter is None:
        _filter = _load_filter()
    return _filter(sos, x, zi)


def _lowpass(cut: float, rate: float, order: int = 8) -> np.ndarray:
    """scipy.signal.butter(order, cut, fs=rate, output="sos"), equal to the last bit or two."""
    if not 0 < cut < rate / 2:
        raise ValueError(f"can't filter at {cut:.0f} Hz in sound of {rate:.0f} Hz")
    k, rows, gain = math.tan(math.pi * cut / rate), [], 1.0
    for i in range(order // 2):                          # the sharpest section last
        c = 2 * math.cos(math.pi * (2 * i + 1) / (2 * order))
        a = 1 + c * k + k * k
        gain *= k * k / a
        rows.append([1.0, 2.0, 1.0, 1.0, 2 * (k * k - 1) / a, (1 - c * k + k * k) / a])
    sos = np.array(rows)
    sos[0, :3] *= gain
    return sos


class StreamResampler:
    """Any rate -> 16 kHz for a stream that comes in pieces: a low-pass (state kept
    between pieces) then interpolation at a running position."""

    def __init__(self, rate_in: int, rate_out: int = RATE):
        self.rate_in, self.rate_out = int(rate_in), int(rate_out)
        self.step = self.rate_in / self.rate_out
        self.same = self.rate_in == self.rate_out
        if not self.same:
            self.sos = _lowpass(0.45 * self.rate_out, self.rate_in)
            self.zi = np.zeros((len(self.sos), 2))
            self.rung_out = True           # nothing left in the filter from earlier sound
        self.pos = 0.0                     # next output position, in input samples
        self.prev = np.zeros(1, np.float32)   # the last input sample (for interpolation)

    def __call__(self, x: np.ndarray) -> np.ndarray:
        x = np.asarray(x, np.float32)
        if self.same or not len(x):
            return x if self.same else np.zeros(0, np.float32)
        # Silence through a filter that has rung out is silence: not run (25 Dec 2026, most of
        # the day six silent outputs were being filtered).
        silent = self.rung_out and not x.any()
        if silent:
            y = x
        else:
            y, self.zi = _sosfilt(self.sos, x, self.zi)
            self.rung_out = bool(np.abs(self.zi).max() < 1e-12)
        # Output positions are counted from this piece's first sample (index 1 in y below).
        idx = np.arange(self.pos, len(x) - 1e-9, self.step)
        self.pos = (idx[-1] + self.step - len(x)) if len(idx) else self.pos - len(x)
        if silent and not self.prev.any():
            return np.zeros(len(idx), np.float32)
        y = np.concatenate([self.prev, y.astype(np.float32)])   # y[0] = last time's last
        out = np.interp(idx + 1.0, np.arange(len(y)), y).astype(np.float32)
        self.prev = y[-1:]
        return out


class FarQueue:
    """What every output device plays, at 16 kHz, as one stream the mic thread pops in
    step with the mic. One queue per device (they come in at different moments), summed
    when popped."""
    LEAD_S = 0.04           # kept queued after each pop (the loopback reads every 10 ms)
    MAX_S = 0.40            # more queued than this (a stall, clock drift): drop the oldest

    def __init__(self, rate: int = RATE):
        self.rate = rate
        self._lock = threading.Lock()
        self._dev: dict[str, dict] = {}
        self.underflows = 0
        self.always = False     # "always" mode: the loopback reads every 10 ms even in silence

    def push(self, name: str, rate: int, x: np.ndarray) -> None:
        with self._lock:
            d = self._dev.get(name)
            if d is None or d["rs"].rate_in != int(rate):
                d = self._dev[name] = {"rs": StreamResampler(rate, self.rate),
                                       "buf": np.zeros(0, np.float32), "primed": False}
            d["buf"] = np.concatenate([d["buf"], d["rs"](x)])
            limit = int(self.MAX_S * self.rate)
            if len(d["buf"]) > limit:
                d["buf"] = d["buf"][len(d["buf"]) - int(self.LEAD_S * self.rate):]

    def pop(self, n: int) -> np.ndarray:
        out = np.zeros(n, np.float32)
        lead = int(self.LEAD_S * self.rate)
        with self._lock:
            for d in self._dev.values():
                buf = d["buf"]
                if not d["primed"]:
                    # Start once LEAD_S is queued (+ this block): the reference leads.
                    if len(buf) < lead + n:
                        continue
                    d["primed"] = True
                    buf = buf[len(buf) - lead - n:]
                if len(buf) >= n:
                    out += buf[:n]
                    d["buf"] = buf[n:]
                else:                          # ran dry: wait for LEAD_S again
                    out[:len(buf)] += buf
                    d["buf"] = np.zeros(0, np.float32)
                    d["primed"] = False
                    self.underflows += 1
        return out


class EchoCancel:
    """The mic with what the PC plays taken out (AEC3). One instance, mic thread only.
    mode "while_playing": only while the reference has had sound in the last HOLD_S
    (the mic passes through untouched otherwise, saving the work); "always": every
    block (design note: "test it both ways ... I'll tell you what to do")."""
    HOLD_S = 3.0
    SOUND = 1e-4            # reference peak above this = the PC is playing something

    def __init__(self, far: FarQueue, rate: int = RATE, mode: str = "while_playing"):
        from pywebrtc_audio import EchoCanceller
        self.far = far
        self.rate = rate
        self.mode = mode
        self.ec = EchoCanceller(sample_rate=rate, num_channels=1)
        self.blocks = self.cleaned = 0
        self._sound_left = 0           # blocks to keep cancelling after the last sound

    def process(self, x: np.ndarray) -> np.ndarray:
        ref = self.far.pop(len(x))
        self.blocks += 1
        if self.mode != "always":
            if len(ref) and float(np.abs(ref).max()) > self.SOUND:
                self._sound_left = int(self.HOLD_S * self.rate / len(x))
            elif self._sound_left > 0:
                self._sound_left -= 1
            else:
                return x                       # the PC is silent: nothing to take out
        self.cleaned += 1
        return self.ec.process(np.asarray(x, np.float32), ref)

    def status(self) -> str:
        return f"aec3, reference underflows {self.far.underflows}"


# ---- Loud music (design note: "for it to catch 'Hey Jarvis' when a song or
# something is playing at a loud volume ... go back to how Zoom does it") ----------------

class DelayFinder:
    """How far the PC's sound in the mic trails the reference stream: GCC-PHAT on a 4 kHz
    copy over the last WIN_S, every EVERY_S (meeting apps align the reference the same
    way before the canceller). Live 2026-11-18 the loopback led the mic by 340-380 ms on
    his headphones, up to ~600 ms at times; AEC3's own search stops near 500 ms."""
    DECIM = 4
    WIN_S = 2.0
    MAX_S = 1.0             # longest delay looked for
    EVERY_S = 0.5
    BAND = (250.0, 1800.0)  # where music and voices both have energy at the mic
    MIN_CONF = 0.08         # PHAT peak (0..1) below this: his voice or noise, keep the old
    AGREE_S = 0.002         # two estimates this close in a row = a new delay
    MOVE_S = 0.008          # smaller changes than this are ignored (the filter keeps up)

    def __init__(self, rate: int = RATE):
        self.rate = rate
        r4 = rate // self.DECIM
        self.win, self.max = int(self.WIN_S * r4), int(self.MAX_S * r4)
        n = self.win + self.max
        self.mic = np.zeros(n, np.float32)
        self.ref = np.zeros(n, np.float32)
        self.filled = 0
        self.nfft = 1 << int(np.ceil(np.log2(2 * self.win + self.max)))
        f = np.fft.rfftfreq(self.nfft, 1.0 / r4)
        self.band = (f >= self.BAND[0]) & (f <= self.BAND[1])
        self._norm = 2.0 * self.band.sum() / self.nfft      # a perfect match's peak
        self._lags = (np.arange(self.max + 1) - self.max) % self.nfft
        self.every = int(self.EVERY_S * rate)
        self._since = 0
        self.delay: int | None = None        # in samples at `rate`
        self.confidence = 0.0
        self.estimates = 0
        self._cand: int | None = None

    def add(self, mic: np.ndarray, ref: np.ndarray) -> int | None:
        k = len(mic) // self.DECIM * self.DECIM
        if k:
            m4 = np.asarray(mic[:k], np.float32).reshape(-1, self.DECIM).mean(axis=1)
            r4 = np.asarray(ref[:k], np.float32).reshape(-1, self.DECIM).mean(axis=1)
            j = len(m4)
            self.mic[:-j], self.mic[-j:] = self.mic[j:], m4
            self.ref[:-j], self.ref[-j:] = self.ref[j:], r4
            self.filled = min(len(self.mic), self.filled + j)
        self._since += len(mic)
        if self._since >= self.every and self.filled >= len(self.mic):
            self._since = 0
            self._estimate()
        return self.delay

    def _estimate(self) -> None:
        r = self.ref
        if float(np.abs(r[-self.win:]).max()) < 1e-4:
            return                               # the PC is silent: nothing to find
        M = np.fft.rfft(self.mic[-self.win:], self.nfft)
        R = np.fft.rfft(r, self.nfft)
        X = M * np.conj(R)
        X = np.where(self.band, X / (np.abs(X) + 1e-12), 0)
        c = np.fft.irfft(X, self.nfft)[self._lags]
        d = int(np.argmax(c))
        conf = float(c[d]) / self._norm
        self.confidence = conf
        self.estimates += 1
        if conf < self.MIN_CONF:
            self._cand = None
            return
        d16 = d * self.DECIM
        agree = int(self.AGREE_S * self.rate)
        if self._cand is not None and abs(d16 - self._cand) <= agree:
            if self.delay is None or abs(d16 - self.delay) > int(self.MOVE_S * self.rate):
                self.delay = d16
        self._cand = d16


class KalmanEcho:
    """A linear echo canceller: in each frequency band a short filter over the last TAPS
    frames of the (delay-aligned) reference, adapted by a frequency-domain Kalman filter
    (Enzner & Vary). Its step shrinks by itself while his voice is in the mic (double
    talk), where NLMS-style cancellers go wrong. res > 0: a residual suppressor sized by
    how much echo the filter really leaves (Speex's "leak": the error power's regression on
    the echo estimate's), down to gmin only where that residual outweighs the rest. AEC3's
    suppressor is sized for human ears and mutes whole bands with his voice in them when
    the music is louder than him (2026-11-18, scripts/eval_aec.py)."""

    def __init__(self, n_fft: int = 512, hop: int = 256, taps: int = 8, a: float = 0.9995,
                 p0: float = 1.0, q: float = 1e-5, res: float = 0.0, gmin: float = 1.0,
                 nl_taps: int = 0):
        self.n, self.hop, self.L, self.NL = n_fft, hop, taps, nl_taps
        self.win = np.sqrt(np.hanning(n_fft + 1)[:-1]).astype(np.float32)
        self.scale = 2.0 * hop / n_fft
        k = n_fft // 2 + 1
        self.W = np.zeros((k, taps + nl_taps), np.complex64)
        self.X = np.zeros((k, taps + nl_taps), np.complex64)
        self.P = np.full((k, taps + nl_taps), p0, np.float32)
        self.ms = 1e-4                                    # the reference's mean square
        self.a2, self.q = a * a, q
        self.psi = np.zeros(k, np.float32)
        self.res, self.gmin = res, gmin
        self.g = np.ones(k, np.float32)
        self.Eh = np.zeros(k, np.float32)                # residual suppressor's state
        self.Yh = np.zeros(k, np.float32)
        self.Es = np.zeros(k, np.float32)
        self.pey, self.pyy = 0.0, 1e-20
        self.leak = 1.0
        self.mbuf = np.zeros(n_fft, np.float32)
        self.rbuf = np.zeros(n_fft, np.float32)
        self.ola = np.zeros(n_fft, np.float32)
        self.pend_m = np.zeros(0, np.float32)
        self.pend_r = np.zeros(0, np.float32)
        # n_fft - hop samples late for blocks in whole hops (the mic's 1280 = 5 x 256);
        # other sizes add up to one hop once (process pads the first short return).
        self.latency = n_fft - hop
        self.out = np.zeros(0, np.float32)

    def _frame(self, m: np.ndarray, r: np.ndarray) -> np.ndarray:
        h = self.hop
        self.mbuf[:-h], self.mbuf[-h:] = self.mbuf[h:], m
        self.rbuf[:-h], self.rbuf[-h:] = self.rbuf[h:], r
        Y = np.fft.rfft(self.mbuf * self.win)
        X, L = self.X, self.L
        X[:, 1:L] = X[:, :L - 1]
        X[:, 0] = np.fft.rfft(self.rbuf * self.win)
        if self.NL:
            # A loud speaker squashes its peaks: the cubed reference (scaled to the same
            # level) as extra taps lets the filter take out that distortion too.
            self.ms = 0.99 * self.ms + 0.01 * max(float(np.mean(r * r)), 1e-10)
            X[:, L + 1:] = X[:, L:-1]
            X[:, L] = np.fft.rfft(self.rbuf ** 3 * (self.win / (3.873 * self.ms)))
        W, P = self.W, self.P
        P *= self.a2
        P += (1.0 - self.a2) * (W.real ** 2 + W.imag ** 2) + self.q
        Yh = (W * X).sum(axis=1)
        E = Y - Yh
        Xp = X.real ** 2 + X.imag ** 2
        S = (P * Xp).sum(axis=1)
        Ee = E.real ** 2 + E.imag ** 2
        self.psi = 0.5 * self.psi + 0.5 * np.maximum(Ee - S, 1e-10)
        D = (S + self.psi + 1e-12)[:, None]
        W += (P / D) * np.conj(X) * E[:, None]
        P *= 1.0 - P * Xp / D
        if self.res > 0:
            # How much of the echo estimate is still in the error (his voice doesn't
            # follow the echo estimate, so it doesn't count): the residual's share.
            Yp = Yh.real ** 2 + Yh.imag ** 2
            dE, dY = Ee - self.Eh, Yp - self.Yh
            self.Eh += 0.35 * dE
            self.Yh += 0.35 * dY
            pyy = float((dY * dY).sum())
            if pyy > 1e-20:
                self.pey = 0.95 * self.pey + 0.05 * float((dE * dY).sum())
                self.pyy = 0.95 * self.pyy + 0.05 * pyy
            self.leak = min(max(self.pey / self.pyy, 0.003), 1.0)
            self.Es = 0.5 * self.Es + 0.5 * Ee
            g = np.maximum(self.gmin, 1.0 - self.res * self.leak * Yp / (self.Es + 1e-12))
            self.g = np.minimum(g, 0.5 * self.g + 0.5)       # fall fast, rise in ~2 frames
            E = E * self.g
        self.ola += np.fft.irfft(E, self.n).astype(np.float32) * self.win * self.scale
        out = self.ola[:h].copy()
        self.ola[:-h], self.ola[-h:] = self.ola[h:], 0.0
        return out

    def flush(self) -> None:
        """Forget the audio in flight but keep what the filter learnt: cancelling resumes
        after the PC was silent, and old frames would leak into the first new ones."""
        for b in (self.mbuf, self.rbuf, self.ola):
            b[:] = 0.0
        self.X[:] = 0
        self.out = np.zeros(len(self.out) + len(self.pend_m), np.float32)
        self.pend_m = self.pend_r = np.zeros(0, np.float32)

    def process(self, mic: np.ndarray, ref: np.ndarray) -> np.ndarray:
        """mic and the aligned reference, the same length; returns that many samples,
        n_fft - hop samples late."""
        n = len(mic)
        self.pend_m = np.concatenate([self.pend_m, np.asarray(mic, np.float32)])
        self.pend_r = np.concatenate([self.pend_r, np.asarray(ref, np.float32)])
        got = [self.out]
        h = self.hop
        while len(self.pend_m) >= h:
            got.append(self._frame(self.pend_m[:h], self.pend_r[:h]))
            self.pend_m, self.pend_r = self.pend_m[h:], self.pend_r[h:]
        allout = np.concatenate(got)
        if len(allout) < n:
            self.latency += n - len(allout)
            allout = np.concatenate([np.zeros(n - len(allout), np.float32), allout])
        self.out = allout[n:]
        return allout[:n]


class AlignedEcho:
    """Echo cancelling with the reference lined up first: the reference stream (FarQueue,
    in step with the mic) is kept for HIST_S, DelayFinder says where its sound lands in
    the mic, and the canceller gets the reference from that far back (minus MARGIN_S,
    so the filter also sees the start of the echo). engine "kalman" (KalmanEcho) or
    "aec3" (WebRTC AEC3 with the aligned reference). Same modes as EchoCancel."""
    HOLD_S = EchoCancel.HOLD_S
    SOUND = EchoCancel.SOUND
    HIST_S = 1.4
    MARGIN_S = {"kalman": 0.024, "aec3": 0.06}
    # 75% overlap (1024 / 256) took out ~27 dB of a song in a room vs ~17 at 50%, for
    # ~10 ms of CPU per second; the cubed reference (nl_taps) helps a loud speaker that
    # squashes its peaks; the leak-sized suppressor (res, gmin) halved his model's false
    # wakes on a video's leftovers (0.5-1.5 -> 0.3-0.8 a minute) with the same words heard
    # and his clips kept (scripts/eval_aec.py, 2026-11-18).
    KALMAN = {"n_fft": 1024, "hop": 256, "taps": 10, "nl_taps": 4, "res": 2.0, "gmin": 0.1}

    def __init__(self, far: FarQueue, rate: int = RATE, mode: str = "while_playing",
                 engine: str = "kalman", **kw):
        self.far, self.rate, self.mode, self.engine = far, rate, mode, engine
        self.finder = DelayFinder(rate)
        self.hist = np.zeros(int(self.HIST_S * rate), np.float32)
        self.margin = int(self.MARGIN_S.get(engine, 0.03) * rate)
        if engine == "aec3":
            from pywebrtc_audio import EchoCanceller
            self.ec = EchoCanceller(sample_rate=rate, num_channels=1)
        else:
            self.ec = KalmanEcho(**{**self.KALMAN, **kw})
        self.blocks = self.cleaned = 0
        self._sound_left = 0
        self._shift: int | None = None
        self._paused = True                      # passed the mic through last block

    @property
    def latency(self) -> int:
        return getattr(self.ec, "latency", 0)

    def _aligned(self, n: int, ref: np.ndarray) -> np.ndarray | None:
        d = self.finder.delay
        if d is None:
            return ref if self.engine == "aec3" else None
        # The filter stays valid across a new delay (after a FarQueue re-prime): the
        # aligned reference puts the echo back where the filter learnt it.
        self._shift = min(max(0, d - self.margin), len(self.hist) - n)
        end = len(self.hist) - self._shift
        return self.hist[end - n:end]

    def status(self) -> str:
        """For the log at a wake over the PC's sound."""
        d = self.finder.delay
        return (f"{self.engine}, delay {'?' if d is None else round(d * 1000 / self.rate)} ms "
                f"(match {self.finder.confidence:.2f}), reference underflows "
                f"{self.far.underflows}")

    def process(self, x: np.ndarray) -> np.ndarray:
        n = len(x)
        ref = self.far.pop(n)
        self.blocks += 1
        h = self.hist
        h[:-n], h[-n:] = h[n:], ref
        self.finder.add(x, ref)
        if self.mode != "always":
            if len(ref) and float(np.abs(ref).max()) > self.SOUND:
                self._sound_left = int(self.HOLD_S * self.rate / n)
            elif self._sound_left > 0:
                self._sound_left -= 1
            else:
                self._paused = True
                return x
        r = self._aligned(n, ref)
        if r is None:
            self._paused = True
            return x                              # no delay yet (the first ~1-2 s)
        if self._paused and isinstance(self.ec, KalmanEcho):
            self.ec.flush()
        self._paused = False
        self.cleaned += 1
        return self.ec.process(np.asarray(x, np.float32), np.ascontiguousarray(r))


def make_canceller(far: FarQueue, mode: str = "while_playing", engine: str = "kalman"):
    """The listener's echo canceller (audio.echo_engine). "kalman" (default since
    2026-11-18): reference lined up by DelayFinder, Kalman filter, a suppressor only where
    the leftover echo outweighs the rest, so his voice keeps its shape over loud music.
    "aec3": the 2026-11-17 WebRTC AEC3."""
    if str(engine).strip().lower() == "aec3":
        return EchoCancel(far, mode=mode)
    return AlignedEcho(far, mode=mode)
