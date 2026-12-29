"""What the PC itself is playing, as sound (Windows "loopback" of every output device),
so the listener can tell the owner's voice from the video's.

Why (2026-11-17): with a video playing, voices in the video set off the "Hey Jarvis"
detector trained on the owner (13 pauses in 5 minutes, 18:00-18:06), and Spotify's own
music paused itself. The webcam mic has no echo filter, so it hears the speakers. But
Jarvis can hear exactly what the PC plays: if, when "Hey Jarvis" fires, the mic heard
no more sound than the speakers explain, it was the PC. A voice in the room adds sound
the PC didn't play.

How: pycaw's IAudioClient in loopback mode on every active output device (the owner's
default is headphones, but a browser can play on other speakers), polled in its own
thread. No download. Keeps only loudness per 80 ms in memory; nothing is saved.
"""
from __future__ import annotations

import ctypes
import logging
import threading
import time
from collections import deque
from ctypes import HRESULT, POINTER, c_ubyte, c_uint32, c_ulonglong
from ctypes.wintypes import DWORD

import numpy as np

log = logging.getLogger("jarvis")
STEP_S = 0.08
_CAPTURE = None


def _capture_interface():
    global _CAPTURE
    if _CAPTURE is None:
        from comtypes import COMMETHOD, GUID, IUnknown

        class IAudioCaptureClient(IUnknown):
            _iid_ = GUID("{C8ADBD64-E71E-48a0-A4DE-185C395CD317}")
            _methods_ = (
                COMMETHOD([], HRESULT, "GetBuffer",
                          (["out"], POINTER(POINTER(c_ubyte)), "ppData"),
                          (["out"], POINTER(c_uint32), "pNumFramesToRead"),
                          (["out"], POINTER(DWORD), "pdwFlags"),
                          (["out"], POINTER(c_ulonglong), "pu64DevicePosition"),
                          (["out"], POINTER(c_ulonglong), "pu64QPCPosition")),
                COMMETHOD([], HRESULT, "ReleaseBuffer", (["in"], c_uint32, "NumFramesRead")),
                COMMETHOD([], HRESULT, "GetNextPacketSize",
                          (["out"], POINTER(c_uint32), "pNumFramesInNextPacket")),
            )
        _CAPTURE = IAudioCaptureClient
    return _CAPTURE


class _Device:
    """Loopback of one output device."""

    def __init__(self, dev, name: str):
        from pycaw.api.audioclient import IAudioClient
        self.name = name
        self.client = dev.Activate(IAudioClient._iid_, 23, None).QueryInterface(IAudioClient)
        fmt = self.client.GetMixFormat()
        f = fmt.contents
        self.rate, self.ch = int(f.nSamplesPerSec), int(f.nChannels)
        self.bits, self.align = int(f.wBitsPerSample), int(f.nBlockAlign)
        if self.bits not in (16, 32):
            raise RuntimeError(f"unsupported mix format ({self.bits}-bit)")
        self.client.Initialize(0, 0x00020000, 10_000_000, 0, fmt, None)  # shared, loopback
        self.cap = self.client.GetService(_capture_interface()._iid_) \
            .QueryInterface(_capture_interface())
        self.client.Start()
        self.pending: list = []
        self.last_data = time.monotonic()

    def read(self) -> np.ndarray:
        """Everything captured since the last call, mono. Silence when nothing plays
        (Windows then sends no packets at all)."""
        out = []
        while self.cap.GetNextPacketSize() > 0:
            data, frames, flags, _, _ = self.cap.GetBuffer()
            if frames:
                out.append(bytes(frames * self.align) if flags & 0x2 else
                           ctypes.string_at(data, frames * self.align))
            self.cap.ReleaseBuffer(frames)
        now = time.monotonic()
        if out:
            self.last_data = now
            x = np.frombuffer(b"".join(out), np.float32 if self.bits == 32 else np.int16)
            if not x.any():                    # an app playing silence (25 Dec 2026)
                return np.zeros(len(x) // self.ch, np.float32)
            if self.bits != 32:
                x = x.astype(np.float32) / 32768
            return x.reshape(-1, self.ch).mean(axis=1).astype(np.float32)
        if now - self.last_data > 0.2:
            n = int((now - self.last_data) * self.rate)
            self.last_data = now
            return np.zeros(n, np.float32)
        return np.zeros(0, np.float32)

    def close(self) -> None:
        try:
            self.client.Stop()
        except Exception:
            pass


FRAME_S = 0.02                 # the frame-by-frame check's frames (20 ms)
BAND = (300.0, 3400.0)         # speech band: room hum and bass don't count
FLOOR = 1e-9


class Envelope:
    """Speech-band loudness (log10 power) of a stream, every 20 ms, with monotonic
    times. Fed as the audio arrives; keeps the last keep_s seconds."""

    def __init__(self, rate: int, keep_s: float = 12.0):
        self.rate = rate
        self.n = max(1, int(round(rate * FRAME_S)))
        self.win = np.hanning(self.n).astype(np.float32)
        f = np.fft.rfftfreq(self.n, 1.0 / rate)
        self.band = (f >= BAND[0]) & (f <= BAND[1])
        self.pending = np.zeros(0, np.float32)
        self.frames: deque = deque(maxlen=int(keep_s / FRAME_S))

    def add(self, x: np.ndarray, t_end: float) -> None:
        """x: the newest samples, the last of them heard at t_end."""
        buf = np.concatenate([self.pending, np.asarray(x, np.float32)])
        k = len(buf) // self.n
        if k:
            fr = buf[: k * self.n]
            if fr.any():
                fr = fr.reshape(k, self.n) * self.win
                e = np.log10((np.abs(np.fft.rfft(fr, axis=1)) ** 2)[:, self.band].sum(axis=1)
                             + FLOOR)
            else:                          # silence: the floor, no FFT needed (25 Dec 2026)
                e = np.full(k, np.log10(FLOOR))
            rest = len(buf) - k * self.n
            for i in range(k):
                self.frames.append((t_end - (rest + (k - 1 - i) * self.n) / self.rate,
                                    float(e[i])))
        self.pending = buf[k * self.n:]

    def series(self, since: float) -> tuple[np.ndarray, np.ndarray]:
        got = [f for f in list(self.frames) if f[0] >= since]
        if not got:
            return np.zeros(0), np.zeros(0)
        a = np.array(got)
        return a[:, 0], a[:, 1]


def _maxfilt(e: np.ndarray, k: int) -> np.ndarray:
    out = e.copy()
    for i in range(1, min(k, len(e))):
        out[i:] = np.maximum(out[i:], e[:-i])
    return out


def above_pc(mic: tuple[np.ndarray, np.ndarray],
             outputs: dict[str, tuple[np.ndarray, np.ndarray]], now: float,
             tail_s: float = 1.2, hist_s: float = 6.0) -> dict | None:
    """Frame by frame, was the mic louder than what the PC played can explain?
    (design note: videos kept waking Jarvis while his own shouted "Hey
    Jarvis" was dropped). The PC's sound reaches the mic late and changed (room,
    headphone leak, the webcam mic's own processing), so: find the delay from the
    seconds before (when the mic mostly heard the PC), predict the mic from the PC's
    sound with that delay, a gain and its echo tail, and count the frames of the last
    tail_s (where the "Hey Jarvis" was) that are 6 dB or more above the prediction.
    Returns {"above", "r", "lag_ms", "device", "pc_level"} or None when it can't tell.
    pc_level: how loud the PC's sound was at the mic in those frames (log10 power)."""
    mt, me = mic
    keep = (mt >= now - hist_s - tail_s) & (mt <= now)     # now may lie a moment back (jarvis.listen_after)
    mt, me = mt[keep], me[keep]
    if len(mt) < int((hist_s * 0.5 + tail_s) / FRAME_S):
        return None
    split = mt < now - tail_s
    if split.sum() < 50 or (~split).sum() < 10:
        return None
    best = None
    for name, (lt, le) in outputs.items():
        if len(lt) < 50 or le.max() < -6:
            continue
        lo = float(le.min())
        for lag in np.arange(-0.2, 0.61, FRAME_S):
            sh = np.interp(mt - lag, lt, le, left=lo, right=float(le[-1]))
            a, b = me[split], sh[split]
            if a.std() < 1e-6 or b.std() < 1e-6:
                continue
            r = float(np.corrcoef(a, b)[0, 1])
            if best is None or r > best[0]:
                best = (r, float(lag), name, sh)
    if best is None:
        return None
    r, lag, name, sh = best
    pred_pc = _maxfilt(sh, 8)                            # echo tails up to ~160 ms
    floor = float(np.percentile(me[split], 10))
    active = sh[split] > np.percentile(sh[split], 30)
    if active.sum() < 20:
        return None
    gain = float(np.median((me[split] - sh[split])[active]))
    at_mic = pred_pc + gain
    pred = np.maximum(floor + 0.3, at_mic)
    res = (me - pred)[~split]
    return {"above": int((res >= 0.6).sum()), "r": round(r, 2),
            "lag_ms": int(round(lag * 1000)), "device": name,
            "pc_level": round(float(np.median(at_mic[~split])), 2)}


RETRY_S = 60.0                 # a device that can't be heard is tried again after this
# Windows' own words for the usual two, as they come from COM (signed).
_COM_WHY = {0x8889000A - 2 ** 32: "another app has it to itself",     # DEVICE_IN_USE
            0x88890004 - 2 ** 32: "it was unplugged or changed"}      # DEVICE_INVALIDATED


def _why(e: Exception) -> str:
    return _COM_WHY.get(getattr(e, "hresult", None)) or f"{type(e).__name__}: {e}"


class Loopback:
    """Loudness (mean square per 80 ms step, with monotonic times) of what each output
    device plays, and its speech-band loudness every 20 ms (Envelope)."""
    KEEP_S = 90.0
    SOUND_S = 20.0               # the sound itself, kept this long for jarvis.listen_after
    CHECK_DEVICES_S = 5.0

    def __init__(self):
        self._lock = threading.Lock()
        self._steps: dict[str, deque] = {}
        self._env: dict[str, Envelope] = {}
        self._sound: dict[str, deque] = {}     # (time, rate, samples)
        self.far = None          # jarvis.aec.FarQueue when the echo canceller is on
        self._sound_at = -1e9    # when an output device last had sound
        self.ok = False
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None
        self._names: dict[str, str] = {}     # output device id -> its name, read once

    def start(self) -> None:
        if self._thread is None:
            self._stop.clear()
            self._thread = threading.Thread(target=self._loop, daemon=True, name="loopback")
            self._thread.start()

    def stop(self) -> None:
        self._stop.set()
        self._thread = None

    def steps(self, since: float) -> dict[str, list[tuple[float, float]]]:
        with self._lock:
            return {name: [s for s in q if s[0] >= since] for name, q in self._steps.items()}

    def envelopes(self, since: float) -> dict[str, tuple[np.ndarray, np.ndarray]]:
        with self._lock:
            return {name: e.series(since) for name, e in self._env.items()}

    def sound(self, since: float) -> list[tuple[float, int, np.ndarray]]:
        """What each output device played since then: (when last heard, rate, samples)."""
        with self._lock:
            got = [[c for c in q if c[0] > since] for q in self._sound.values()]
        return [(g[-1][0], g[-1][1], np.concatenate([c[2] for c in g])) for g in got if g]

    def _add(self, d: _Device, mono: np.ndarray) -> None:
        hop = int(d.rate * STEP_S)
        with self._lock:
            env = self._env.get(d.name)
            if env is None or env.rate != d.rate:
                env = self._env[d.name] = Envelope(d.rate)
            now = time.monotonic()
            env.add(mono, now)
            q = self._sound.setdefault(d.name, deque())
            if mono.any():                       # silence isn't kept: six outputs are silent most of the day
                q.append((now, d.rate, mono))
            while q and q[0][0] < now - self.SOUND_S:
                q.popleft()
        d.pending.append(mono)
        buf = np.concatenate(d.pending)
        n = len(buf) // hop
        if n:
            now = time.monotonic()
            seg = buf[: n * hop].reshape(n, hop)
            ms = np.mean(seg * seg, axis=1) if seg.any() else np.zeros(n)
            with self._lock:
                q = self._steps.setdefault(d.name, deque(maxlen=int(self.KEEP_S / STEP_S)))
                for i in range(n):
                    q.append((now - (n - 1 - i) * STEP_S, float(ms[i])))
        d.pending[:] = [buf[n * hop:]] if n * hop < len(buf) else []

    def _devices(self) -> dict:
        from pycaw.pycaw import AudioUtilities
        from .pcaudio import endpoints
        out, names = {}, {}
        for dev in endpoints(0):                        # active outputs
            try:
                dev_id = dev.GetId()
                # The name means reading all the device's properties: only for a new device (25 Dec 2026).
                names[dev_id] = self._names.get(dev_id) or AudioUtilities.CreateDevice(dev).FriendlyName
                out[dev_id] = (dev, names[dev_id] or dev_id)
            except Exception:
                continue
        self._names = names
        return out

    def _loop(self) -> None:
        import comtypes
        try:
            comtypes.CoInitialize()
        except OSError:
            pass
        open_: dict[str, _Device] = {}
        failed: dict[str, float] = {}      # device -> when to try it again
        said: set[tuple[str, str]] = set()   # (device, why) already in the log (25 Dec
        # 2026: DJ software holds its controller for itself for hours, and the same
        # traceback every minute was 42% of the log)
        checked = -1e9
        while not self._stop.is_set():
            now = time.monotonic()
            if now - checked > self.CHECK_DEVICES_S:
                checked = now
                try:
                    present = self._devices()
                except Exception:
                    log.debug("couldn't list output devices", exc_info=True)
                    present = None
                if present is not None:
                    for dev_id in [k for k in open_ if k not in present]:
                        open_.pop(dev_id).close()
                    for dev_id in [k for k in failed if k not in present]:
                        del failed[dev_id]           # unplugged: tried at once when it's back
                    for dev_id, (dev, name) in present.items():
                        if dev_id in open_ or now < failed.get(dev_id, -1e9):
                            continue
                        try:
                            open_[dev_id] = _Device(dev, name)
                            log.info("loopback: hearing %s (%d Hz)", name, open_[dev_id].rate)
                            said = {s for s in said if s[0] != dev_id}
                        except Exception as e:
                            failed[dev_id] = now + RETRY_S
                            if (dev_id, _why(e)) not in said:
                                said.add((dev_id, _why(e)))
                                log.info("loopback: can't hear %s: %s (trying again quietly)",
                                         name, _why(e))
                self.ok = bool(open_)
            for dev_id, d in list(open_.items()):
                try:
                    x = d.read()
                    if len(x):
                        self._add(d, x)
                        if self.far is not None:          # the echo canceller's reference
                            self.far.push(d.name, d.rate, x)
                            if float(np.abs(x).max()) > 1e-4:
                                self._sound_at = time.monotonic()
                except Exception as e:
                    log.info("loopback: lost %s: %s", d.name, _why(e))
                    d.close()
                    open_.pop(dev_id, None)
                    failed[dev_id] = time.monotonic() + RETRY_S
            # Windows buffers 1 s; 30 ms polls are plenty for loudness. The echo
            # canceller wants its reference fresh: 10 ms while something plays (or
            # always, in its "always" mode), jarvis.aec.
            fast = self.far is not None and (
                getattr(self.far, "always", False) or time.monotonic() - self._sound_at < 3.0)
            self._stop.wait(0.01 if fast else 0.03)
        for d in open_.values():
            d.close()
        self.ok = False


class EchoJudge:
    """Did the mic hear more than the speakers played? (a voice in the room vs the PC)

    Keeps the mic's loudness per step. How loud each output device is at the mic (its
    coupling) is learnt continuously from moments that device is playing, using a low
    percentile so the owner's own talking doesn't inflate it. Headphones get ~0."""
    WINDOW_S = 1.2          # the "Hey Jarvis" just before the detector fired
    LEARN_S = 45.0          # coupling learnt over this much recent time
    MIN_LEARN = 8           # 1 s windows with that device playing before it's trusted
    EXCESS = 1.8            # mic sound >= 1.8x what the speakers explain = a real voice
    QUIET = 1e-6            # mean square below this: that device isn't really playing

    # The frame-by-frame check (above_pc), design note. Levels from a
    # simulation on his own "Hey Jarvis" clips with room / headphone-leak paths:
    VOICE_FRAMES = 5        # >= 5 frames (100 ms) 6 dB over the PC's sound = a real voice
    PC_ONLY_FRAMES = 1      # <= 1 such frame, and the mic follows the PC's sound...
    PC_ONLY_R = 0.4
    QUIET_PC_DB = 0.8       # ...and the PC's sound at the mic is 8 dB+ under his voice
    _voice_level: float | None = None

    def __init__(self, loop: Loopback, rate: int = 16000):
        self.loop = loop
        self._mic: deque = deque(maxlen=int(90 / STEP_S))   # (t, ms)
        self._mic_env = Envelope(rate)

    def mic_step(self, x: np.ndarray, t: float | None = None) -> None:
        t = t if t is not None else time.monotonic()
        self._mic.append((t, float(np.mean(x * x))))
        self._mic_env.add(x, t)

    @classmethod
    def voice_level(cls) -> float | None:
        """How loud his "Hey Jarvis" is at this mic (log10 speech-band power of its loud
        frames), from his wake training clips. None without them."""
        if cls._voice_level is None:
            try:
                from .config import DATA_DIR
                from .testaudio import read_wav
                levels = []
                for f in sorted((DATA_DIR / "wake_train").glob("pos_*.wav"))[:40]:
                    env = Envelope(16000)
                    env.add(read_wav(f), 0.0)
                    _, e = env.series(-1e9)
                    if len(e):
                        levels.append(float(np.percentile(e, 80)))
                cls._voice_level = float(np.median(levels)) if levels else float("nan")
            except Exception:
                log.debug("no voice level", exc_info=True)
                cls._voice_level = float("nan")
        return None if np.isnan(cls._voice_level) else cls._voice_level

    def room_check(self, now: float | None = None) -> dict | None:
        """The frame-by-frame check (above_pc) plus its verdict: "voice" (a voice the PC
        didn't play), "pc" (only the PC's sound, and it's quiet at the mic, e.g.
        headphones leaking), or "unsure"."""
        if not self.loop.ok:
            return None
        now = now if now is not None else time.monotonic()
        try:
            got = above_pc(self._mic_env.series(now - 8.0), self.loop.envelopes(now - 9.0),
                           now)
        except Exception:
            log.debug("frame check failed", exc_info=True)
            return None
        if got is None:
            return None
        voice = self.voice_level()
        quiet_pc = voice is not None and got["pc_level"] <= voice - self.QUIET_PC_DB
        if got["above"] >= self.VOICE_FRAMES:
            got["verdict"] = "voice"
        elif got["above"] <= self.PC_ONLY_FRAMES and got["r"] >= self.PC_ONLY_R and quiet_pc:
            got["verdict"] = "pc"
        else:
            got["verdict"] = "unsure"
        got["voice_level"] = None if voice is None else round(voice, 2)
        return got

    @staticmethod
    def _windows(steps: list, edges: np.ndarray, size: float) -> np.ndarray:
        if not steps:
            return np.zeros(len(edges))
        arr = np.array(steps)
        return np.array([arr[(arr[:, 0] > a) & (arr[:, 0] <= a + size), 1].sum()
                         for a in edges])

    def judge(self, now: float | None = None) -> tuple[str, float]:
        """("voice" | "echo" | "unknown", excess ratio). "voice": the mic heard sound
        the PC didn't play (or the PC is silent); "echo": the PC's own sound explains
        what the mic heard; "unknown": not enough to tell (just started playing)."""
        if not self.loop.ok:
            return "unknown", 0.0
        now = now if now is not None else time.monotonic()
        devices = self.loop.steps(now - self.LEARN_S - 2)
        mic = [s for s in self._mic if s[0] >= now - self.LEARN_S - 2]
        if not mic:
            return "unknown", 0.0
        win = {n: sum(e for t, e in st if t > now - self.WINDOW_S) for n, st in devices.items()}
        playing = {n: e for n, e in win.items() if e / (self.WINDOW_S / STEP_S) > self.QUIET}
        wm = sum(e for t, e in mic if t > now - self.WINDOW_S)
        if not playing:
            return "voice", float("inf")       # the PC is silent: the sound came from the room
        edges = np.arange(now - self.LEARN_S, now - self.WINDOW_S - 1.0, 1.0)
        m = self._windows(mic, edges, 1.0)
        per = {n: self._windows(devices[n], edges, 1.0) for n in devices}
        total = sum(per.values()) if per else np.zeros(len(edges))
        noise = float(np.percentile(m, 10)) / (1.0 / STEP_S) if len(m) else 0.0
        expected = noise * (self.WINDOW_S / STEP_S)
        for n, e in playing.items():
            lp = per[n]
            mine = (lp > self.QUIET * (1.0 / STEP_S)) & (lp >= 0.8 * total)
            if mine.sum() < self.MIN_LEARN:
                return "unknown", 0.0
            gain = float(np.percentile(m[mine] / lp[mine], 30))
            expected += gain * e
        if expected <= 0:
            return "unknown", 0.0
        excess = wm / expected
        return ("voice" if excess >= self.EXCESS else "echo"), float(excess)
