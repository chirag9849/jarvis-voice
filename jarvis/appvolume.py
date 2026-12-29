"""An app's own volume slider (design note: "turn the Spotify slider down to
whatever number I told"; 12:25: "make sure this volume slider thing is fixed everywhere,
like Netflix, YouTube, wherever, VLC").

The slider is found through UI Automation in the app's own windows (a slider whose name
says "volume": Spotify's "Change volume"; a video player's "Volume"), set with its
RangeValue pattern (no click, no key, no focus) and read back. LookupError when there is
no such slider or it didn't move: the caller then uses the app's level in the Windows
mixer (jarvis.duck.Ducker.app_level).

Checked 2026-11-18 12:27 (read-only): Spotify has "Change volume" (0-1, writable); Brave
showed no volume slider then (no video player in front); VLC wasn't running.
Tests replace `windows` / `_slider` (never the owner's real apps).
"""
from __future__ import annotations

import logging
import re
import time

log = logging.getLogger("jarvis")
_VOLUME = re.compile(r"(?i)\bvolume\b")
_NOT = re.compile(r"(?i)\b(?:mute|unmute|boost|normali[sz]e)\b")


def windows(exes: set) -> list:
    """The top-level windows of these processes, in Windows' order (front first)."""
    import psutil
    import uiautomation as auto
    pids = {p.pid for p in psutil.process_iter(["name"])
            if (p.info["name"] or "").lower() in exes}
    if not pids:
        return []
    return [w for w in auto.GetRootControl().GetChildren()
            if w.ProcessId in pids and w.ControlTypeName == "WindowControl"]


def _slider(win):
    """The first volume slider in a window, else None."""
    import uiautomation as auto
    t0 = time.monotonic()
    for ctrl, _ in auto.WalkControl(win, maxDepth=45):
        if time.monotonic() - t0 > 3.0:
            break
        name = ctrl.Name or ""
        if ctrl.ControlTypeName == "SliderControl" and _VOLUME.search(name) and \
                not _NOT.search(name):
            return ctrl
    return None


def find_slider(exes: set, prefer: str = ""):
    """The app's volume slider; prefer: a word in the window title to try first
    ("youtube", "netflix": Brave can have several windows)."""
    wins = windows(exes)
    if prefer:
        wins.sort(key=lambda w: prefer.lower() not in (w.Name or "").lower())
    for w in wins:
        s = _slider(w)
        if s is not None:
            return s
    return None


def level(exes: set, prefer: str = "") -> int | None:
    """Where the app's own slider is, in percent; None without one."""
    slider = find_slider(exes, prefer)
    if slider is None:
        return None
    rv = slider.GetRangeValuePattern()
    lo, hi = float(rv.Minimum), float(rv.Maximum)
    return round((float(rv.Value) - lo) / ((hi - lo) or 1.0) * 100)


def set_level(exes: set, level: float | None = None, step: float = 0.0, prefer: str = "",
              settle_s: float = 0.6, sleep=time.sleep) -> tuple[int, int]:
    """Set the app's own slider: level 0-1, or step (+/-) from where it is. Returns
    (before, after) in percent; LookupError when there's no slider or it didn't move."""
    from . import winfocus
    slider = find_slider(exes, prefer)
    if slider is None:
        raise LookupError("no volume slider")
    rv = slider.GetRangeValuePattern()
    lo, hi = float(rv.Minimum), float(rv.Maximum)
    span = (hi - lo) or 1.0
    before = (float(rv.Value) - lo) / span
    want = level if level is not None else before + step
    want = round(max(0.0, min(1.0, want)), 3)
    rv.SetValue(lo + want * span)

    def now() -> float:
        return (float(slider.GetRangeValuePattern().Value) - lo) / span
    sleep(0.1)                                   # a slider that jumps back does it at once
    if not winfocus.seen(lambda: abs(now() - want) <= 0.03, settle_s, sleep):
        raise LookupError(f"the slider didn't move ({now():.2f}, wanted {want:.2f})")
    return round(before * 100), round(now() * 100)
