"""Is the PC playing sound right now?

The webcam mic has no filter, so voices in a video or song reach Jarvis. On
2026-11-17 YouTube voices triggered "Hey Jarvis" three times in a few minutes
(wake 0.30-0.31, voice 0.55-0.57; the owner's own wakes scored voice 0.63-0.84).
While any output device is playing, the listener asks for a closer voice match
before opening the box.

Reads the peak meter of every active output device, so it works whichever speaker
or headphones Brave or Spotify is using. Runs in its own thread: one poll of all
meters takes 0.3 ms, but re-reading the device list takes ~130 ms, which would
stall the mic loop.
"""
from __future__ import annotations

import logging
import os
import threading
import time
from collections import deque

from . import whichbrowser

log = logging.getLogger("jarvis")


# Apps whose sound a media key controls. "Hey Jarvis" while one of these plays = pause.
MEDIA_APPS = {"brave.exe", "chrome.exe", "msedge.exe", "firefox.exe", "opera.exe",
              "spotify.exe", "vlc.exe", "wmplayer.exe", "music.ui.exe", "applemusic.exe",
              "potplayermini64.exe", "mpc-hc64.exe", "mpc-be64.exe", "netflix.exe"}
whichbrowser.programs(MEDIA_APPS)
# Apps that pass the mic on to others rather than listen to the owner themselves.
MIC_MIDDLEMEN = {"nvidia broadcast.exe", "nvcontainer.exe", "audiodg.exe", "svchost.exe",
                 "system idle process", ""}
# Apps that type what he says: while one records he is talking to it, not to Jarvis
# (2026-11-17: dictating to Claude through Wispr Flow woke Jarvis four times in three
# minutes). A call (Google Meet in Brave, Zoom, Teams, Discord) is different: Jarvis
# shares the mic and keeps listening (design note: "That shouldn't be an issue
# unless I ask it to shut down. It shouldn't shut down like this, especially when I'm in
# meets or something": his three "Hey Jarvis" in a Meet at 19:09 were ignored).
DICTATION = ("wispr", "claude", "textinputhost", "voiceaccess", "dragon", "handy")


def is_dictation(app: str | None) -> bool:
    return bool(app) and str(app).lower().startswith(DICTATION)


def pick_mic_apps(active: list[str]) -> tuple[str | None, str | None]:
    """(the dictation app recording, if any; another app recording, if any). A
    dictation app wins when both record (Wispr Flow during a Meet still blocks)."""
    dictating = next((a for a in active if is_dictation(a)), None)
    other = next((a for a in active if not is_dictation(a)), None)
    return dictating, other


# The hands-free twin of a Bluetooth device ("Headset (Sound Slick IV Hands-Free)"):
# only the stereo endpoint ("Headphones (Sound Slick IV)") says the speaker is there.
_HANDS_FREE = ("hands-free", "hands free", "handsfree")


def endpoints(flow: int) -> list:
    """The active output (flow 0) or input (1) devices as Windows' own objects, for GetId and
    Activate. For what is read every few seconds: pycaw's GetAllDevices also reads every
    property of every device, ~120 ms of CPU a call against ~5 ms this way (25 Dec 2026)."""
    from pycaw.pycaw import AudioUtilities
    found = AudioUtilities.GetDeviceEnumerator().EnumAudioEndpoints(flow, 1)      # 1 = active
    return [found.Item(i) for i in range(found.GetCount())]


def output_names() -> list[str]:
    """Names of the active output devices from Windows' own list (Core Audio via pycaw),
    never PortAudio's, which is cached until no stream is open."""
    import comtypes
    try:
        comtypes.CoInitialize()
    except OSError:
        pass
    from pycaw.pycaw import AudioUtilities
    devices = AudioUtilities.GetAllDevices(data_flow=0, device_state=1)   # render, active
    return [str(d.FriendlyName) for d in devices if getattr(d, "FriendlyName", None)]


def known_output_names() -> list[str]:
    """Names of every output device Windows knows, in any state (active, disabled,
    unplugged, not present: a paired Bluetooth speaker that is off is still listed)."""
    import comtypes
    try:
        comtypes.CoInitialize()
    except OSError:
        pass
    from pycaw.pycaw import AudioUtilities
    devices = AudioUtilities.GetAllDevices(data_flow=0, device_state=0xF)   # render, all
    return [str(d.FriendlyName) for d in devices if getattr(d, "FriendlyName", None)]


def output_states() -> list[tuple[str, str]]:
    """(name, state) of every output device Windows knows: "Active" (plugged in and
    working), "Disabled", "NotPresent", "Unplugged" ("Unknown" if pycaw can't say). A
    paired Bluetooth speaker that is off is listed, as "Unplugged" or "NotPresent"."""
    import comtypes
    try:
        comtypes.CoInitialize()
    except OSError:
        pass
    from pycaw.pycaw import AudioUtilities
    out = []
    for d in AudioUtilities.GetAllDevices(data_flow=0, device_state=0xF):
        if not getattr(d, "FriendlyName", None):
            continue
        st = getattr(d, "state", None)
        out.append((str(d.FriendlyName), str(getattr(st, "name", st) or "Unknown")))
    return out


def active_names(states) -> list[str]:
    """Only the ACTIVE devices' names out of (name, state) pairs: any other state
    (Disabled, NotPresent, Unplugged, Unknown) is not on."""
    return [n for n, st in states if str(st).strip().lower() == "active"]


def speaker_report(name_part: str, states=None) -> str:
    """What Windows says about the devices matching name_part, for the log: "Sound Slick
    (Unplugged); ..." or "no device matches". Never raises."""
    part = (name_part or "").strip().lower()
    try:
        found = (states or output_states)()
    except Exception as e:
        return f"output list unreadable ({e.__class__.__name__})"
    mine = [f"{n} ({st})" for n, st in found if part and part in str(n).lower()]
    return "; ".join(mine) if mine else "no device matches"


def speaker_known(name_part: str, names=None) -> bool | None:
    """Does Windows know an output device whose name contains name_part, in any state?
    False = no such device (renamed, or not paired with this PC); None = can't tell."""
    part = (name_part or "").strip().lower()
    if not part:
        return None
    try:
        found = (names or known_output_names)()
    except Exception:
        log.debug("couldn't list every output device", exc_info=True)
        return None
    if not found:
        return None
    return any(part in str(n).lower() for n in found)


def speaker_present(name_part: str, names=None, states=None) -> bool | None:
    """Is an active output device whose name contains name_part listed (the speaker is
    on and connected)? None = can't tell: no name, the list can't be read, or it is
    empty (this PC always has some output, so an empty list is a failed read). The
    hands-free twin of a Bluetooth device never counts. `names`: a function giving the
    list of ACTIVE names; `states`: a function giving (name, state) pairs, of which only
    "Active" counts (tests pass fakes)."""
    part = (name_part or "").strip().lower()
    if not part:
        return None
    try:
        found = active_names(states()) if states else (names or output_names)()
    except Exception:
        log.debug("couldn't list the output devices", exc_info=True)
        return None
    if not found:
        return None
    return any(part in str(n).lower() and not any(h in str(n).lower() for h in _HANDS_FREE)
               for n in found)


# Every caller only asks "louder than 0.0005 to 0.003?": past this the answer is yes, and
# listening on can't change it (2026-12-25: "pause VLC" listened 1.6 s to a playing video).
LOUD_ENOUGH = 0.01


def process_peak(exes, seconds: float = 1.0) -> float:
    """Loudest sound these processes (e.g. vlc.exe) make over the next `seconds`, on any
    output device; back at once when it is over LOUD_ENOUGH (silence takes the full
    time). For apps Windows' media list doesn't show (VLC 3, 2026-11-17)."""
    import comtypes
    from comtypes import CLSCTX_ALL
    from pycaw.pycaw import (AudioUtilities, IAudioMeterInformation, IAudioSessionControl2,
                             IAudioSessionManager2)
    import psutil
    try:
        comtypes.CoInitialize()
    except OSError:
        pass
    want = {e.lower() for e in exes}
    meters = []
    for d in AudioUtilities.GetAllDevices(data_flow=0, device_state=1):
        try:
            mgr = d._dev.Activate(IAudioSessionManager2._iid_, CLSCTX_ALL, None) \
                .QueryInterface(IAudioSessionManager2)
            en = mgr.GetSessionEnumerator()
            for i in range(en.GetCount()):
                try:
                    ctl = en.GetSession(i)
                    pid = ctl.QueryInterface(IAudioSessionControl2).GetProcessId()
                    if pid and psutil.Process(pid).name().lower() in want:
                        meters.append(ctl.QueryInterface(IAudioMeterInformation))
                except Exception:
                    continue
        except Exception:
            continue
    if not meters:
        return 0.0
    peak, end = 0.0, time.monotonic() + seconds
    while time.monotonic() < end:
        peak = max([peak] + [m.GetPeakValue() for m in meters])
        if peak > LOUD_ENOUGH:
            break
        time.sleep(0.05)
    return peak


class OutputMeter:
    REFRESH_S = 10.0          # re-read the device list this often (speakers change)
    SESSIONS_S = 2.0          # re-read which apps have audio this often
    MIC_EVERY = 4             # check who records from the mics every 4th poll (~0.3 s)
    MIC_GRACE_S = 1.5         # still "taken" this long after the other app stops

    def __init__(self, window_s: float = 1.5, poll_s: float = 0.08):
        self._poll_s = poll_s
        self._recent: deque[float] = deque(maxlen=max(1, round(window_s / poll_s)))
        self._media: deque[float] = deque(maxlen=max(1, round(window_s / poll_s)))
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None
        self._mic_app: str | None = None       # a dictation app recording from a mic now
        self._mic_until = 0.0
        self._call_app: str | None = None      # another app recording (a call): no block

    def start(self) -> None:
        if self._thread is None:
            self._stop.clear()
            self._thread = threading.Thread(target=self._loop, daemon=True, name="pc-sound")
            self._thread.start()

    def stop(self) -> None:
        self._stop.set()
        self._thread = None

    def playing(self, level: float = 0.02) -> bool:
        """True if any output device made sound in the last ~1.5 s."""
        return bool(self._recent) and max(self._recent) >= level

    def media_playing(self, level: float = 0.01) -> bool:
        """True if a media app (browser, Spotify, video player) made sound in the last
        ~1.5 s, so a media key will pause it (and not start something else)."""
        return bool(self._media) and max(self._media) >= level

    def mic_taken(self) -> str | None:
        """The name of a dictation app recording from a microphone right now (or in the
        last 1.5 s): Wispr Flow, Claude's voice input. The owner is then talking to that
        app, not to Jarvis (2026-11-17: dictating to Claude through Wispr Flow woke
        Jarvis four times in three minutes). A call never counts (DICTATION)."""
        if self._mic_app and time.monotonic() <= self._mic_until:
            return self._mic_app
        return None

    def call_app(self) -> str | None:
        """An app other than dictation recording from a mic now (a call: Meet in Brave,
        Zoom, Teams, Discord), else None. Blocks nothing; the box uses it to show in
        screen shares (design note)."""
        return self._call_app

    @staticmethod
    def _read_capture_sessions() -> list:
        """(app name, session) for every app with a session on any active mic."""
        import psutil
        from comtypes import CLSCTX_ALL
        from pycaw.pycaw import IAudioSessionControl2, IAudioSessionManager2
        me = os.getpid()
        found = []
        for d in endpoints(1):                                                # inputs
            try:
                mgr = d.Activate(IAudioSessionManager2._iid_, CLSCTX_ALL, None)                     .QueryInterface(IAudioSessionManager2)
                sessions = mgr.GetSessionEnumerator()
                for i in range(sessions.GetCount()):
                    ctl = sessions.GetSession(i).QueryInterface(IAudioSessionControl2)
                    pid = ctl.GetProcessId()
                    if pid in (0, me):
                        continue
                    try:
                        name = psutil.Process(pid).name()
                    except Exception:
                        continue
                    if name.lower() not in MIC_MIDDLEMEN:
                        found.append((name.removesuffix(".exe"), ctl))
            except Exception:
                continue
        return found

    @staticmethod
    def _read_media_sessions() -> list:
        # The default output's apps, asked for directly: pycaw's GetAllSessions first reads
        # every property of that device (23 ms every 2 s against 2 ms, 25 Dec 2026).
        import psutil
        from comtypes import CLSCTX_ALL
        from pycaw.pycaw import (AudioUtilities, IAudioMeterInformation, IAudioSessionControl2,
                                 IAudioSessionManager2)
        speakers = AudioUtilities.GetDeviceEnumerator().GetDefaultAudioEndpoint(0, 1)  # output, multimedia
        sessions = speakers.Activate(IAudioSessionManager2._iid_, CLSCTX_ALL, None) \
            .QueryInterface(IAudioSessionManager2).GetSessionEnumerator()
        meters = []
        for i in range(sessions.GetCount()):
            try:
                ctl = sessions.GetSession(i).QueryInterface(IAudioSessionControl2)
                pid = ctl.GetProcessId()
                if pid and psutil.Process(pid).name().lower() in MEDIA_APPS:
                    meters.append(ctl.QueryInterface(IAudioMeterInformation))
            except Exception:
                continue
        return meters

    @staticmethod
    def _read_meters() -> list:
        from comtypes import CLSCTX_ALL
        from pycaw.pycaw import IAudioMeterInformation
        meters = []
        for d in endpoints(0):                                                # outputs
            try:
                meters.append(d.Activate(IAudioMeterInformation._iid_, CLSCTX_ALL, None)
                              .QueryInterface(IAudioMeterInformation))
            except Exception:
                continue
        return meters

    def _loop(self) -> None:
        import comtypes
        try:
            comtypes.CoInitialize()       # COM objects stay in this thread
        except OSError:
            pass
        meters, refreshed = [], -1e9
        media, media_refreshed = [], -1e9
        mics, polls, taken_by = [], 0, None
        while not self._stop.is_set():
            try:
                now = time.monotonic()
                if now - refreshed > self.REFRESH_S:
                    meters, refreshed = self._read_meters(), now
                    # Which apps have a mic session: every 10 s is enough (an app that
                    # already has one, like Wispr Flow, is checked every 0.3 s below).
                    mics = self._read_capture_sessions()
                if now - media_refreshed > self.SESSIONS_S:
                    media, media_refreshed = self._read_media_sessions(), now
                self._recent.append(max((m.GetPeakValue() for m in meters), default=0.0))
                self._media.append(max((m.GetPeakValue() for m in media), default=0.0))
                polls += 1
                if polls % self.MIC_EVERY == 0:
                    recording = []
                    for name, ctl in mics:
                        try:
                            if ctl.GetState() == 1:          # AudioSessionStateActive
                                recording.append(name)
                        except Exception:
                            continue
                    dictating, other = pick_mic_apps(recording)
                    if dictating:
                        self._mic_app, self._mic_until = dictating, now + self.MIC_GRACE_S
                    self._call_app = other
                    active = dictating or other
                    if active != taken_by:
                        log.info("mic: %s", (f"{active} is recording" + (
                            "" if dictating else " (a call or another app: Jarvis keeps "
                            "listening)")) if active else f"{taken_by} stopped recording")
                        taken_by = active
            except Exception:
                log.debug("output meter failed", exc_info=True)
                refreshed = media_refreshed = -1e9      # re-read everything next time
                self._recent.append(0.0)
                self._media.append(0.0)
            self._stop.wait(self._poll_s)
