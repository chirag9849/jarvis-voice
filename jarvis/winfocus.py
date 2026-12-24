"""Bring another app's window to the front from Jarvis (a background process).

Windows normally blocks background apps from taking focus, so a plain
SetForegroundWindow just flashes the taskbar. SwitchToThisWindow works, with
an AttachThreadInput fallback. No key presses: an Alt tap opens Chromium apps'
menus (see the author's private notes).
"""
from __future__ import annotations

import ctypes

import psutil

from . import timing

user32 = ctypes.windll.user32


SW_SHOWMAXIMIZED, SW_MINIMIZE, SW_RESTORE = 3, 6, 9


def bring_to_front(hwnd: int, force: bool = False) -> bool:
    """Put that window in front; True if it is. force: when Windows still refuses (a
    shell panel such as Quick settings in front: 2026-11-18 15:27, "when I asked it to
    open Brave, it didn't bring it to the foreground"), minimise and restore it, which
    Windows lets through. Only for a page just opened or switched to: on a full-screen
    video it would end the full screen."""
    if not hwnd:
        return False
    if user32.IsIconic(hwnd):
        timing.effect()
        user32.ShowWindow(hwnd, SW_RESTORE)
    if user32.GetForegroundWindow() == hwnd:
        return True
    timing.effect()
    user32.SwitchToThisWindow(hwnd, True)
    if user32.GetForegroundWindow() != hwnd:
        fg_thread = user32.GetWindowThreadProcessId(user32.GetForegroundWindow(), None)
        me = ctypes.windll.kernel32.GetCurrentThreadId()
        user32.AttachThreadInput(me, fg_thread, True)
        user32.SetForegroundWindow(hwnd)
        user32.BringWindowToTop(hwnd)
        user32.AttachThreadInput(me, fg_thread, False)
    if user32.GetForegroundWindow() != hwnd and force:
        zoomed = bool(user32.IsZoomed(hwnd))
        user32.ShowWindow(hwnd, SW_MINIMIZE)
        user32.ShowWindow(hwnd, SW_SHOWMAXIMIZED if zoomed else SW_RESTORE)
        user32.SetForegroundWindow(hwnd)
    return user32.GetForegroundWindow() == hwnd


def bring_up(hwnd: int, tries: int = 3, sleep=None) -> bool:
    """bring_to_front, checked, a few tries 0.2 s apart; the last one the hard way."""
    import time
    sleep = sleep or time.sleep
    for i in range(tries):
        if bring_to_front(hwnd, force=i == tries - 1):
            return True
        if i < tries - 1:
            sleep(0.2)
    return False


def top_windows() -> list[tuple[int, int, str]]:
    """(hwnd, pid, title) of the visible, titled top-level windows, topmost first, from
    Windows' own list. No UI Automation and no window messages (InternalGetWindowText),
    so a window that isn't responding can't hold it up: 2026-11-21 20:29, while Cities:
    Skylines II loaded, listing the desktop through UI Automation took 4-11 s per look
    ("move Brave to the first monitor" moved 10 s after it was decided). ~1-2 ms."""
    from ctypes import wintypes
    out: list[tuple[int, int, str]] = []
    pid = wintypes.DWORD()
    cloaked = ctypes.c_int()
    dwm = getattr(ctypes.windll, "dwmapi", None)

    @ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)
    def each(hwnd, _):
        try:
            if not user32.IsWindowVisible(hwnd):
                return True
            if dwm is not None and not dwm.DwmGetWindowAttribute(
                    hwnd, 14, ctypes.byref(cloaked), ctypes.sizeof(cloaked)) and cloaked.value:
                return True                       # DWMWA_CLOAKED: hidden store-app frames
            buf = ctypes.create_unicode_buffer(512)
            if not user32.InternalGetWindowText(hwnd, buf, 512) or not buf.value:
                return True
            user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
            out.append((int(hwnd), int(pid.value), buf.value))
        except Exception:
            pass
        return True

    user32.EnumWindows(each, 0)
    return out


def app_windows(exe_name: str) -> list:
    """Top-level UI Automation windows of a process, most recently used first. Found in
    Windows' own window list (top_windows), so UI Automation only ever touches this
    app's windows, never a hung one elsewhere on the desktop (2026-11-21)."""
    import uiautomation as auto
    pids = {p.pid for p in psutil.process_iter(["name"])
            if (p.info["name"] or "").lower() == exe_name.lower()}
    if not pids:
        return []
    found = []
    for hwnd, pid, _ in top_windows():
        if pid not in pids:
            continue
        try:                                  # it can close mid-scan
            w = auto.ControlFromHandle(hwnd)
            if w is not None and w.ControlTypeName == "WindowControl" and w.Name:
                found.append(w)
        except Exception:
            continue
    return found
