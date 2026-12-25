"""Watch the mic itself (design note: "Yes, build it").

What happened that day: from about 16:37 his Lenovo webcam mic sent only ~63% of its audio
(a USB fault: 30,592 samples a second for 48,000). A third of his voice was dropped in tiny
pieces before any app got it, so Jarvis, Wispr Flow and a direct recording all heard
chopped words ("Hey Jarvis" -> "Hey Douglas"). Unplugging and replugging the webcam fixed
it. While it was unplugged Jarvis fell back to the default mic (NVIDIA Broadcast) and
stayed there after the webcam came back, until a restart.

Two parts, both used by `jarvis.listener.Listener._run`:
- `DeliveryMeter`: how much audio the mic delivers against the clock. Two 10 s windows in
  a row under 90% -> "low" (the box says so); back over 90% -> "ok". Windows where Jarvis
  itself fell behind (the stream's overflow flag) or the PC stalled are not judged.
- `named_mic_present(name)`: is the mic he chose (config `audio.device`, part of its name)
  an active Windows recording device again? Windows' own device list (Core Audio via
  pycaw), not PortAudio's, which is cached until no stream is open. Called on its own
  short thread while Jarvis listens on the fallback mic.

Tests: `tests/test_micwatch.py` (fake clock, fake device list; never the real mic).
"""
from __future__ import annotations

import logging

log = logging.getLogger("jarvis.micwatch")

WINDOW_S = 10.0          # judge the delivered audio over this long
LOW_SHARE = 0.90         # under this share of real time = the mic is dropping sound
LOW_WINDOWS = 2          # this many low windows in a row before saying so (20 s)
STALL_S = 2.0            # one read this slow = a stall (sleep, a device change), not judged
WARN_AGAIN_S = 600.0     # while it stays low, say it again this often
RECHECK_S = 5.0          # on the fallback mic, look for his mic this often


class DeliveryMeter:
    """Feed it every mic read: `step(frames, overflow, now)`. Returns "low" at the end of
    a window when the mic has delivered under LOW_SHARE for LOW_WINDOWS windows in a row,
    "ok" at the end of the first good window after a low spell, else None. `share` is the
    last judged window's delivery (1.0 = all of it)."""

    def __init__(self, rate: int, window_s: float = WINDOW_S, low_share: float = LOW_SHARE,
                 low_windows: int = LOW_WINDOWS, stall_s: float = STALL_S):
        self.rate, self.window_s = rate, window_s
        self.low_share, self.low_windows, self.stall_s = low_share, low_windows, stall_s
        self.share: float | None = None
        self.low_run = 0             # low windows in a row
        self.low = False             # said "low" and not yet "ok"
        self._start = None           # start of the window being counted
        self._last = None            # time of the last read
        self._frames = 0
        self._spoiled = False        # Jarvis fell behind in this window: don't judge it
        self._warm = False           # the first window after (re)opening is skipped

    def reset(self) -> None:
        """A new stream: start over (keeps whether a low spell was reported)."""
        self._start = self._last = None
        self._frames, self._spoiled, self._warm, self.low_run = 0, False, False, 0

    def step(self, frames: int, overflow: bool, now: float) -> str | None:
        if self._start is None:
            self._start = self._last = now
            return None
        if now - self._last > self.stall_s:      # a stall: begin a fresh window
            self._start, self._frames, self._spoiled = now, 0, False
            self._last = now
            return None
        self._last = now
        self._frames += frames
        if overflow:
            self._spoiled = True
        span = now - self._start
        if span < self.window_s:
            return None
        share = self._frames / (span * self.rate)
        spoiled, warm = self._spoiled, self._warm
        self._start, self._frames, self._spoiled, self._warm = now, 0, False, True
        if spoiled or not warm:
            return None
        self.share = share
        if share < self.low_share:
            self.low_run += 1
            if self.low_run >= self.low_windows:
                self.low = True
                return "low"
            return None
        self.low_run = 0
        if self.low:
            self.low = False
            return "ok"
        return None


class WarnGate:
    """Say a "low" once, then again every `again_s` while it lasts. `ok()` ends a spell
    and says whether one was shown (then a short "back to normal" note is worth it)."""

    def __init__(self, again_s: float = WARN_AGAIN_S):
        self.again_s = again_s
        self._shown_at = None

    def low(self, now: float) -> bool:
        if self._shown_at is None or now - self._shown_at >= self.again_s:
            self._shown_at = now
            return True
        return False

    def ok(self) -> bool:
        shown = self._shown_at is not None
        self._shown_at = None
        return shown


def low_text(share: float, name: str) -> str:
    """The box text for a mic that drops sound."""
    pct = max(0, min(99, int(round(share * 100))))
    what = "the webcam" if "webcam" in name.lower() else "the mic"
    return (f"Your mic is only sending {pct}% of the sound, so I'll mishear you. "
            f"Unplug {what} and plug it back in.")


def fallback_text(wanted: str, using: str) -> str:
    """The box text when his mic is missing and Jarvis listens on another one."""
    return (f"Your mic ({wanted}) isn't there, so I'm listening on {using} "
            f"until it's back.")


def any_mic(name_part: str) -> bool:
    """Is the mic name in the settings just "Microphone" (config.example.toml), no mic of its own?
    A headset is called "Headset (...)", so nobody's mic is missing when that name isn't there."""
    return str(name_part or "").strip().lower() in ("", "microphone")


BLOCKED = ("Windows is blocking your microphone. Open Settings, Privacy & security, Microphone, and "
           "turn on \"Microphone access\" and \"Let desktop apps access your microphone\".")
NO_MIC = "I can't find a microphone. Plug one in, or connect your headset. I'll keep looking."
GONE = ("The microphone isn't working, so I can't hear you. Check that it's plugged in. I'll keep "
        "trying.")
_CONSENT = r"Software\Microsoft\Windows\CurrentVersion\CapabilityAccessManager\ConsentStore\microphone"


def blocked() -> bool:
    """Is the microphone switched off for apps like this one in Windows' privacy settings? Reads
    three registry values; anything unclear = no."""
    try:
        import winreg
    except ImportError:
        return False
    for root, path in ((winreg.HKEY_LOCAL_MACHINE, _CONSENT), (winreg.HKEY_CURRENT_USER, _CONSENT),
                       (winreg.HKEY_CURRENT_USER, _CONSENT + r"\NonPackaged")):
        try:
            with winreg.OpenKey(root, path) as key:
                if winreg.QueryValueEx(key, "Value")[0] == "Deny":
                    return True
        except OSError:
            pass
    return False


def gone_text(error="") -> str:
    """The box text for a mic that can't be opened: what is wrong and what to do."""
    if blocked():
        return BLOCKED
    return NO_MIC if "querying device -1" in str(error) else GONE     # PortAudio: no default mic


def setup_failed(what: str, error) -> str:
    """The last words of a voice set-up window that failed."""
    text = gone_text(error)
    if text != GONE:
        return text.replace(" I'll keep looking.", "") + " Then start this again."
    return f"{what} failed. Start it again. If it fails again, the reason is in data/jarvis.log."


def capture_names() -> list[str]:
    """Names of the active Windows recording devices (Core Audio, pycaw)."""
    import comtypes
    try:
        comtypes.CoInitialize()
    except OSError:
        pass
    from pycaw.pycaw import AudioUtilities
    from pycaw.constants import DEVICE_STATE, EDataFlow
    devices = AudioUtilities.GetAllDevices(data_flow=EDataFlow.eCapture.value,
                                           device_state=DEVICE_STATE.ACTIVE.value)
    return [str(d.FriendlyName) for d in devices if getattr(d, "FriendlyName", None)]


def named_mic_present(name_part: str, names=None) -> bool:
    """Is a recording device whose name contains name_part active? Any failure = no."""
    if not name_part:
        return False
    try:
        found = capture_names() if names is None else names()
    except Exception:
        log.debug("couldn't list the recording devices", exc_info=True)
        return False
    return any(name_part.lower() in n.lower() for n in found)
