"""Turn the playing apps down while Jarvis listens, instead of pausing them.

Why (2026-11-17, 19:03): "Hey Jarvis" over a video paused it at once (a design rule), so every
false wake was a stopped video. The trained wake model sometimes fires on the owner's
own talk (19:03:20: voice 0.55; it was his voice, so the PC-sound check said "voice"),
and nothing can tell that from a real "Hey Jarvis" until the words after it are heard.
Turning the video down, the way phones do, makes those words clear, and a false wake
is a short dip instead of a pause. The words then decide (jarvis.app): "pause" pauses,
another request runs and the sound comes back, and nothing said after a sure wake
pauses (rule 18's bare "Hey Jarvis").

Per-app volume through Windows' audio sessions on every output device (pycaw, no
download). Windows remembers an app's volume, so the original levels go to
data/ducked.json before anything changes; the next start puts them back if Jarvis died
while ducked. Restoring only touches a session still at the level Jarvis set, so a
volume the owner changed meanwhile is left alone.

Depth and fade (2026-11-17 23:30, owner: "If we are running echo cancellation ... it
won't have an issue, right? ... help me at least notice it less"): simulated on his 22
recorded commands with a video leaking into the mic, Whisper's word errors rose every
step the duck got gentler (clean 25%; at 15% volume 45-62% raw / 54-79% echo-cancelled,
at 35% 58-73% / 61-95%, not turned down 67-109% / 84-87%), and echo cancelling did not
make up for it: AEC3 also takes some of his words out when the video in its reference is
much louder than his voice at the mic. So the depth stays 15% (`[wake] duck_to`), and
what made it noticeable, the instant drop, is now a short fade (FADE_S, even steps in
dB), the same way back up.
"""
from __future__ import annotations

import json
import logging
import math
import os
import queue
import threading
import time
from dataclasses import dataclass
from pathlib import Path

from .config import DATA_DIR

log = logging.getLogger("jarvis")
STATE_FILE = DATA_DIR / "ducked.json"
DUCK_TO = 0.15           # of the app's own volume (about -16 dB); [wake] duck_to
MAX_DUCK_S = 45.0        # safety: never stay down longer, whatever happens
FADE_S = 0.15            # fade down over this long (an instant drop is what you notice)
FADE_STEPS = 4
RAMP_S = 0.25            # fade back up over this long
RAMP_STEPS = 5


def _steps(start: float, end: float, n: int) -> list[float]:
    """n levels from start (excluded) to end (included), even steps in dB, so the fade
    sounds even (even steps in volume would drop most of the way in the first step)."""
    if start <= 0 or end <= 0:
        return [start + (end - start) * i / n for i in range(1, n + 1)]
    ratio = (end / start) ** (1.0 / n)
    out = [start * ratio ** i for i in range(1, n + 1)]
    out[-1] = end
    return out


def _same(cur: float, expect: float) -> bool:
    """Is the level still the one Jarvis set? (Else the owner moved it: leave it.)"""
    return abs(cur - expect) <= max(0.003, 0.03 * expect)


def _config_level() -> float:
    try:
        from .config import load_config
        level = float(load_config()["wake"].get("duck_to", DUCK_TO))
    except Exception:
        return DUCK_TO
    return min(1.0, max(0.02, level))


@dataclass
class _Ducked:
    exe: str
    pid: int
    original: float
    ducked: float
    vol: object = None   # ISimpleAudioVolume (COM, lives on the worker thread)
    levels: tuple = ()   # the fade's steps down, ending at ducked


def _media_apps() -> set:
    from .pcaudio import MEDIA_APPS
    return MEDIA_APPS


def _sessions() -> list:
    """(exe, pid, state, ISimpleAudioVolume) for every app session on every active output
    device. Runs on the worker thread (COM)."""
    import psutil
    from comtypes import CLSCTX_ALL
    from pycaw.pycaw import (AudioUtilities, IAudioSessionControl2, IAudioSessionManager2,
                             ISimpleAudioVolume)
    me = os.getpid()
    out = []
    for d in AudioUtilities.GetAllDevices(data_flow=0, device_state=1):
        try:
            mgr = d._dev.Activate(IAudioSessionManager2._iid_, CLSCTX_ALL, None) \
                .QueryInterface(IAudioSessionManager2)
            en = mgr.GetSessionEnumerator()
            for i in range(en.GetCount()):
                try:
                    ctl = en.GetSession(i)
                    ctl2 = ctl.QueryInterface(IAudioSessionControl2)
                    pid = ctl2.GetProcessId()
                    if pid in (0, me):
                        continue
                    exe = psutil.Process(pid).name().lower()
                    out.append((exe, pid, ctl2.GetState(), ctl.QueryInterface(ISimpleAudioVolume)))
                except Exception:
                    continue
        except Exception:
            continue
    return out


class Ducker:
    """duck() / restore() return at once; the work happens in order on one COM thread."""

    def __init__(self, state_file: Path = STATE_FILE, lister=_sessions, sync: bool = False,
                 duck_to: float | None = None):
        self.state_file = state_file
        self.duck_to = _config_level() if duck_to is None else float(duck_to)
        self._list = lister
        self._ducked: list[_Ducked] = []
        # Saved levels that couldn't be put back yet: the app's audio session went away
        # while it was down (tab or Brave closed, Brave restarted its audio), or the app
        # wasn't running at start-up. Windows keeps such an app at 15%, so they stay in
        # the file and are put back when the app shows up again (next duck, next start).
        self._kept: list[dict] = []
        self._deadline = 0.0
        self._jobs: queue.Queue = queue.Queue()
        self._sync = sync
        self._thread: threading.Thread | None = None

    # ---- public -------------------------------------------------------------------------

    @property
    def active(self) -> bool:
        return bool(self._ducked)

    def duck(self) -> None:
        self._submit(self._do_duck)

    def restore(self, delay: float = 0.0) -> None:
        self._submit(lambda: self._do_restore(delay))

    def recover(self) -> None:
        """At startup: put back levels left down by a Jarvis that died while ducked."""
        self._submit(self._do_recover)

    def app_level(self, exes: set, level: float | None = None,
                  step: float = 0.0, timeout: float = 3.0) -> tuple[float | None, float | None]:
        """One app's own volume in the Windows mixer (design note: "change
        Spotify volume" changed the PC volume): level 0-1 to set, or step (+/-) from
        where it is; neither only reads. Returns (before, after); before is the level
        before a duck when that app is turned down for a wake. Setting it takes the app
        out of the duck, so turning back up after the command doesn't undo it. Runs on
        the COM thread; (None, None) when no such app is playing sound."""
        box: dict = {}
        done = threading.Event()

        def job() -> None:
            try:
                box["out"] = self._do_app_level(set(exes), level, step)
            except Exception as e:
                box["err"] = e
            finally:
                done.set()
        self._submit(job)
        if not done.wait(timeout):
            raise TimeoutError("the volume job didn't finish")
        if "err" in box:
            raise box["err"]
        return box["out"]

    def _do_app_level(self, exes: set, level: float | None, step: float):
        before = after = None
        vols = []
        for exe, pid, state, vol in self._list():
            if exe not in exes:
                continue
            d = next((d for d in self._ducked if d.pid == pid and d.exe == exe), None)
            try:
                cur = d.original if d is not None else float(vol.GetMasterVolume())
            except Exception:
                continue
            before = cur if before is None else max(before, cur)
            vols.append(vol)
        if before is None or (level is None and not step):
            return before, before
        after = round(max(0.0, min(1.0, level if level is not None else before + step)), 3)
        for vol in vols:
            try:
                vol.SetMasterVolume(after, None)
            except Exception:
                log.debug("volume: couldn't set an app session", exc_info=True)
        keep = [d for d in self._ducked if d.exe not in exes]
        if len(keep) != len(self._ducked):
            self._ducked = keep
            if keep:
                self._save(keep)
            else:
                self._clear()
        return before, after

    def wait(self, timeout: float = 3.0) -> None:
        """Until every job so far is done (shutdown, tests)."""
        done = threading.Event()
        self._submit(done.set)
        done.wait(timeout)

    # ---- worker ---------------------------------------------------------------------------

    def _submit(self, job) -> None:
        if self._sync:
            job()
            return
        if self._thread is None or not self._thread.is_alive():
            self._thread = threading.Thread(target=self._work, daemon=True, name="duck")
            self._thread.start()
        self._jobs.put(job)

    def _work(self) -> None:
        import comtypes
        try:
            comtypes.CoInitialize()
        except OSError:
            pass
        while True:
            try:
                job = self._jobs.get(timeout=1.0)
            except queue.Empty:
                job = None
            try:
                if job is not None:
                    job()
                if self._ducked and time.monotonic() > self._deadline:
                    log.warning("duck: still down after %.0f s; turning back up", MAX_DUCK_S)
                    self._do_restore(0.0)
            except Exception:
                log.exception("duck job failed")

    def _do_duck(self) -> None:
        if self._ducked:                      # already down (a second wake)
            self._deadline = time.monotonic() + MAX_DUCK_S
            return
        if self._kept:
            # An app left down earlier is back: its level first, so this duck saves and
            # restores the real one (not the 15% Windows kept for it).
            try:
                fixed, self._kept = self._put_back(self._kept, self._list())
                if fixed:
                    log.info("duck: put back %d app volume(s) left down earlier", fixed)
            except Exception:
                log.debug("duck: couldn't put the kept volumes back", exc_info=True)
        apps = _media_apps()
        found = []
        for exe, pid, state, vol in self._list():
            if exe not in apps or state != 1:          # 1 = AudioSessionStateActive
                continue
            try:
                level = float(vol.GetMasterVolume())
            except Exception:
                continue
            if level <= 0.01:
                continue
            low = round(level * self.duck_to, 4)
            found.append(_Ducked(exe, pid, level, low, vol,
                                 tuple(_steps(level, low, FADE_STEPS))))
        if not found:
            log.info("duck: nothing playing to turn down")
            return
        self._save(found)                     # before changing anything (see the docstring)
        live = list(found)
        for i in range(FADE_STEPS):
            for d in list(live):
                try:
                    if i and not _same(float(d.vol.GetMasterVolume()), d.levels[i - 1]):
                        live.remove(d)        # the owner moved it mid-fade: his now
                        continue
                    d.vol.SetMasterVolume(d.levels[i], None)
                except Exception:
                    log.debug("duck: couldn't turn %s down", d.exe, exc_info=True)
            if i < FADE_STEPS - 1 and live:
                time.sleep(FADE_S / FADE_STEPS)
        if len(live) < len(found):
            if live:
                self._save(live)
            else:
                self._clear()
        if not live:
            return
        self._ducked = live
        self._deadline = time.monotonic() + MAX_DUCK_S
        log.info("duck: turned down %s (to %.0f%%)", ", ".join(sorted({d.exe for d in live})),
                 self.duck_to * 100)

    def _do_restore(self, delay: float) -> None:
        if not self._ducked:
            return
        if delay > 0:
            time.sleep(delay)
        ducked, self._ducked = self._ducked, []
        ups = {id(d): [d.ducked] + _steps(d.ducked, d.original, RAMP_STEPS) for d in ducked}
        settled: set = set()                    # back up, or the owner's level now
        failed: list[_Ducked] = []
        for i in range(1, RAMP_STEPS + 1):
            for d in ducked:
                if id(d) in settled:
                    continue
                try:
                    if not _same(float(d.vol.GetMasterVolume()), ups[id(d)][i - 1]):
                        settled.add(id(d))      # the owner changed it: leave it alone
                        continue
                    d.vol.SetMasterVolume(ups[id(d)][i], None)
                except Exception:
                    # The session went away while down (stress test 2026-11-18: the file
                    # was deleted anyway, and Windows kept the app at 15% for good).
                    settled.add(id(d))
                    failed.append(d)
            if i < RAMP_STEPS:
                time.sleep(RAMP_S / RAMP_STEPS)
        if failed:
            self._kept += [self._entry(d) for d in failed]
            log.warning("duck: couldn't turn %s back up (its sound went away); keeping its "
                        "level to put back later", ", ".join(sorted({d.exe for d in failed})))
        self._clear()
        log.info("duck: volume back for %s", ", ".join(sorted({d.exe for d in ducked})))

    def _do_recover(self) -> None:
        """Never raises: a file of the wrong shape (hand-edited, a future format) is
        cleared instead of failing at every start."""
        try:
            saved = _valid(json.loads(self.state_file.read_text(encoding="utf-8")))
        except FileNotFoundError:
            return
        except Exception:
            log.warning("duck: %s isn't readable; clearing it", self.state_file.name)
            saved = []
        try:
            fixed, left = self._put_back(saved, self._list())
        except Exception:
            log.warning("duck: couldn't read the apps' volumes", exc_info=True)
            fixed, left = 0, saved              # try again next time
        self._kept = left
        self._clear()
        if fixed:
            log.info("duck: put back %d app volume(s) left down by the last run", fixed)

    @staticmethod
    def _put_back(saved: list[dict], sessions: list) -> tuple[int, list[dict]]:
        """Put saved levels back for the apps running now. (number fixed, entries left:
        apps not running now, at most 3 days old)."""
        fixed, seen = 0, set()
        for exe, pid, _state, vol in sessions:
            for i, d in enumerate(saved):
                if exe != d["exe"]:
                    continue
                seen.add(i)
                try:
                    cur, low, orig = float(vol.GetMasterVolume()), d["ducked"], d["original"]
                    # Down, or anywhere on the way down or back up (Jarvis died
                    # mid-fade): from the ducked level to just under the original.
                    if _same(cur, low) or low <= cur < orig - max(0.003, 0.03 * orig):
                        vol.SetMasterVolume(orig, None)
                        fixed += 1
                except Exception:
                    continue
        # An app that isn't running now keeps its saved level for the next start
        # (Windows remembers its volume: Brave closed while down stays at 15%), for at
        # most 3 days.
        left = [d for i, d in enumerate(saved) if i not in seen and
                time.time() - d["t"] < 3 * 86400]
        return fixed, left

    # ---- the file ----------------------------------------------------------------------

    @staticmethod
    def _entry(d: _Ducked) -> dict:
        return {"exe": d.exe, "pid": d.pid, "original": d.original, "ducked": d.ducked,
                "levels": list(d.levels), "t": time.time()}

    def _save(self, found: list[_Ducked]) -> None:
        """The levels about to change, and any kept from before (see _kept)."""
        try:
            self.state_file.parent.mkdir(exist_ok=True)
            self.state_file.write_text(json.dumps(
                [self._entry(d) for d in found] + self._kept), encoding="utf-8")
        except Exception:
            log.warning("duck: couldn't save the volumes", exc_info=True)

    def _clear(self) -> None:
        """Nothing is down now: the file keeps only the levels still to put back."""
        if self._kept:
            try:
                self.state_file.write_text(json.dumps(self._kept), encoding="utf-8")
            except Exception:
                log.debug("duck: couldn't keep the saved volumes", exc_info=True)
            return
        try:
            self.state_file.unlink()
        except FileNotFoundError:
            pass
        except Exception:
            log.debug("duck: couldn't remove %s", self.state_file, exc_info=True)


def _valid(saved) -> list[dict]:
    """The well-formed entries of ducked.json: {exe, original, ducked, t?}, levels in
    (0, 1]. Anything else is dropped."""
    if not isinstance(saved, list):
        return []
    out = []
    for d in saved:
        if not isinstance(d, dict) or not isinstance(d.get("exe"), str):
            continue
        try:
            orig, low = float(d["original"]), float(d["ducked"])
            t = float(d.get("t", time.time()))
        except (KeyError, TypeError, ValueError):
            continue
        if not (0 < low <= 1 and 0 < orig <= 1 and math.isfinite(t)):
            continue
        out.append(dict(d, original=orig, ducked=low, t=t))
    return out
