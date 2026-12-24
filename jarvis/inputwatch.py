"""Stop a command when the owner uses the PC (design note: "If I press something on
my PC anywhere, like a click anywhere or typing something, then it by default ends the
Jarvis command and stops it, because that is also a good way to terminate this thing").

How: Windows raw input (WM_INPUT with RIDEV_INPUTSINK) on a hidden window of this module's
own thread, registered ONLY while a command is in progress (`should_arm()`, checked every
0.15 s) and removed right after. No hooks: his mouse and keyboard never wait for Jarvis
(a Python hook would lag his input whenever Jarvis is busy, and in games). Only a mouse
button pressed or a key pressed counts (not moving the mouse, not a key let go). Input
made by software (SendInput: Jarvis's own clicks and keys, the screen agent, Wispr Flow
typing what he dictated) has no device (hDevice NULL) and never counts. A short grace after
arming (GRACE_S) keeps a key he was already pressing at "Hey Jarvis" from counting.

`classify` and `InputWatch.event` are plain logic for tests; `run` is the Windows part.
"""
from __future__ import annotations

import ctypes
import logging
import threading
import time
from ctypes import wintypes as wt

from . import timing

log = logging.getLogger("jarvis")

GRACE_S = 0.5
POLL_MS = 150
WM_INPUT, WM_TIMER, WM_CLOSE, WM_DESTROY = 0x00FF, 0x0113, 0x0010, 0x0002
RIM_TYPEMOUSE, RIM_TYPEKEYBOARD = 0, 1
RIDEV_REMOVE, RIDEV_INPUTSINK = 0x0001, 0x0100
RID_INPUT = 0x10000003
RI_KEY_BREAK = 0x01
# RI_MOUSE_LEFT/RIGHT/MIDDLE/BUTTON_4/BUTTON_5 _DOWN
MOUSE_DOWNS = 0x0001 | 0x0004 | 0x0010 | 0x0040 | 0x0100


# Jarvis's own clicks and keys (audit 2026-12-04: "stopped: he clicked" came 2.2 s after the
# eyes' own click, and while Spotify was starting). Raw input with no device handle is
# ignored, but not every driver / injection path leaves the handle empty, so each click or
# key Jarvis sends registers here first; a press within OWN_WINDOW_S of a registered one
# (a click: also at the same spot) is not his. A real press of his, with nothing of
# Jarvis's just before it, still stops the command.
OWN_WINDOW_S = 0.6
OWN_SPOT_PX = 12
_own: list = []                           # (time, kind, x, y), newest last
_own_lock = threading.Lock()


def own(kind: str = "any", x: int | None = None, y: int | None = None,
        clock=None) -> None:
    """Jarvis is about to send a click ("click"), a key ("key") or either ("any"), at
    (x, y) when it is a click at a known spot. Call it BEFORE sending."""
    timing.effect()                      # the first real thing a command does
    now = (clock or time.monotonic)()
    with _own_lock:
        _own[:] = [o for o in _own if now - o[0] < 5.0][-30:]
        _own.append((now, kind, x, y))


def is_own(kind: str, pos=None, clock=None) -> bool:
    """Is this press (kind "click" / "key", the cursor at `pos` for a click) Jarvis's
    own, by a registered action within OWN_WINDOW_S?"""
    now = (clock or time.monotonic)()
    with _own_lock:
        for t, k, x, y in _own:
            if not 0 <= now - t <= OWN_WINDOW_S or k not in ("any", kind):
                continue
            if kind == "click" and x is not None and pos is not None and \
                    (abs(pos[0] - x) > OWN_SPOT_PX or abs(pos[1] - y) > OWN_SPOT_PX):
                continue
            return True
    return False


def classify(kind: int, device: int, buttons: int = 0, key_flags: int = 0) -> str | None:
    """"click" / "key" for the owner's own press, None for anything else (software input
    with no device, the mouse moving or scrolling, a key let go)."""
    if not device:
        return None
    if kind == RIM_TYPEMOUSE:
        return "click" if buttons & MOUSE_DOWNS else None
    if kind == RIM_TYPEKEYBOARD:
        return None if key_flags & RI_KEY_BREAK else "key"
    return None


class InputWatch:
    def __init__(self, should_arm, on_input, clock=time.monotonic):
        self.should_arm = should_arm      # () -> bool: a command is in progress
        self.on_input = on_input          # (kind) -> None: stop it
        self.clock = clock
        self.armed_at: float | None = None
        self._fired = False
        self._thread: threading.Thread | None = None
        self._hwnd = None

    # ---- logic (tests) -----------------------------------------------------------------

    def tick(self) -> bool | None:
        """Every POLL_MS: arm or disarm. True: arm now, False: disarm now, None: as is."""
        try:
            want = bool(self.should_arm())
        except Exception:
            log.debug("input watch: should_arm failed", exc_info=True)
            want = False
        if want and self.armed_at is None:
            self.armed_at, self._fired = self.clock(), False
            return True
        if not want and self.armed_at is not None:
            self.armed_at = None
            return False
        return None

    def event(self, kind: str | None, pos=None, device: int = 0) -> bool:
        """One raw input event, classified; True when it stopped the command. pos: the
        cursor then; device: the raw input's device handle (logged)."""
        if kind is None or self.armed_at is None or self._fired:
            return False
        if self.clock() - self.armed_at < GRACE_S:
            return False
        if is_own(kind, pos, self.clock):
            log.info("input watch: a %s at %s right after Jarvis's own action; not his",
                     kind, pos)
            return False
        log.info("input watch: his %s (device %#x, cursor %s)", kind, device or 0, pos)
        self._fired = True                # once per command
        try:
            self.on_input(kind)
        except Exception:
            log.exception("input watch: stopping failed")
        return True

    # ---- Windows ----------------------------------------------------------------------

    def start(self) -> None:
        if self._thread is None or not self._thread.is_alive():
            self._thread = threading.Thread(target=self.run, daemon=True, name="inputwatch")
            self._thread.start()

    def stop(self) -> None:
        if self._hwnd:
            ctypes.windll.user32.PostMessageW(self._hwnd, WM_CLOSE, 0, 0)

    def run(self) -> None:
        try:
            self._run()
        except Exception:
            log.exception("input watch stopped working")

    def _run(self) -> None:
        user32 = ctypes.WinDLL("user32", use_last_error=True)
        kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
        LRESULT = ctypes.c_ssize_t
        WNDPROC = ctypes.WINFUNCTYPE(LRESULT, wt.HWND, wt.UINT, wt.WPARAM, wt.LPARAM)

        class WNDCLASSW(ctypes.Structure):
            _fields_ = [("style", wt.UINT), ("lpfnWndProc", WNDPROC),
                        ("cbClsExtra", ctypes.c_int), ("cbWndExtra", ctypes.c_int),
                        ("hInstance", wt.HINSTANCE), ("hIcon", wt.HICON),
                        ("hCursor", wt.HANDLE), ("hbrBackground", wt.HBRUSH),
                        ("lpszMenuName", wt.LPCWSTR), ("lpszClassName", wt.LPCWSTR)]

        class RAWINPUTDEVICE(ctypes.Structure):
            _fields_ = [("usUsagePage", wt.USHORT), ("usUsage", wt.USHORT),
                        ("dwFlags", wt.DWORD), ("hwndTarget", wt.HWND)]

        class RAWINPUTHEADER(ctypes.Structure):
            _fields_ = [("dwType", wt.DWORD), ("dwSize", wt.DWORD),
                        ("hDevice", wt.HANDLE), ("wParam", wt.WPARAM)]

        class RAWMOUSE(ctypes.Structure):
            _fields_ = [("usFlags", wt.USHORT), ("_pad", wt.USHORT),
                        ("usButtonFlags", wt.USHORT), ("usButtonData", wt.USHORT),
                        ("ulRawButtons", wt.ULONG), ("lLastX", wt.LONG),
                        ("lLastY", wt.LONG), ("ulExtraInformation", wt.ULONG)]

        class RAWKEYBOARD(ctypes.Structure):
            _fields_ = [("MakeCode", wt.USHORT), ("Flags", wt.USHORT),
                        ("Reserved", wt.USHORT), ("VKey", wt.USHORT),
                        ("Message", wt.UINT), ("ExtraInformation", wt.ULONG)]

        class _DATA(ctypes.Union):
            _fields_ = [("mouse", RAWMOUSE), ("keyboard", RAWKEYBOARD)]

        class RAWINPUT(ctypes.Structure):
            _fields_ = [("header", RAWINPUTHEADER), ("data", _DATA)]

        user32.DefWindowProcW.restype = LRESULT
        user32.DefWindowProcW.argtypes = [wt.HWND, wt.UINT, wt.WPARAM, wt.LPARAM]
        user32.GetRawInputData.argtypes = [wt.HANDLE, wt.UINT, ctypes.c_void_p,
                                           ctypes.POINTER(wt.UINT), wt.UINT]
        user32.GetRawInputData.restype = wt.UINT
        user32.RegisterRawInputDevices.argtypes = [ctypes.POINTER(RAWINPUTDEVICE), wt.UINT,
                                                   wt.UINT]
        user32.CreateWindowExW.restype = wt.HWND
        user32.CreateWindowExW.argtypes = [wt.DWORD, wt.LPCWSTR, wt.LPCWSTR, wt.DWORD,
                                           ctypes.c_int, ctypes.c_int, ctypes.c_int,
                                           ctypes.c_int, wt.HWND, wt.HANDLE, wt.HINSTANCE,
                                           wt.LPVOID]
        user32.SetTimer.argtypes = [wt.HWND, ctypes.c_size_t, wt.UINT, ctypes.c_void_p]
        user32.PostMessageW.argtypes = [wt.HWND, wt.UINT, wt.WPARAM, wt.LPARAM]
        size_hdr = ctypes.sizeof(RAWINPUTHEADER)
        buf = ctypes.create_string_buffer(256)

        def register(on: bool) -> None:
            devs = (RAWINPUTDEVICE * 2)()
            for i, usage in enumerate((2, 6)):          # mouse, keyboard
                devs[i].usUsagePage = 1
                devs[i].usUsage = usage
                devs[i].dwFlags = RIDEV_INPUTSINK if on else RIDEV_REMOVE
                devs[i].hwndTarget = self._hwnd if on else None
            if not user32.RegisterRawInputDevices(devs, 2, ctypes.sizeof(RAWINPUTDEVICE)):
                log.warning("input watch: couldn't %s raw input (error %d)",
                            "turn on" if on else "turn off", ctypes.get_last_error())

        def proc(hwnd, msg, wparam, lparam):
            try:
                if msg == WM_INPUT:
                    size = wt.UINT(ctypes.sizeof(buf))
                    got = user32.GetRawInputData(lparam, RID_INPUT, buf, ctypes.byref(size),
                                                 size_hdr)
                    if got not in (0, 0xFFFFFFFF):
                        ri = RAWINPUT.from_buffer_copy(buf.raw[:ctypes.sizeof(RAWINPUT)])
                        h = ri.header
                        kind = classify(h.dwType, h.hDevice or 0,
                                        ri.data.mouse.usButtonFlags,
                                        ri.data.keyboard.Flags)
                        pt = wt.POINT()
                        user32.GetCursorPos(ctypes.byref(pt))
                        self.event(kind, (pt.x, pt.y), int(h.hDevice or 0))
                elif msg == WM_TIMER:
                    change = self.tick()
                    if change is not None:
                        register(change)
                elif msg == WM_CLOSE:
                    if self.armed_at is not None:
                        register(False)
                    user32.DestroyWindow(hwnd)
                    return 0
                elif msg == WM_DESTROY:
                    user32.PostQuitMessage(0)
                    return 0
            except Exception:
                log.debug("input watch: message failed", exc_info=True)
            return user32.DefWindowProcW(hwnd, msg, wparam, lparam)

        self._proc = WNDPROC(proc)              # kept alive with the object
        hinst = kernel32.GetModuleHandleW(None)
        wc = WNDCLASSW()
        wc.lpfnWndProc = self._proc
        wc.hInstance = hinst
        wc.lpszClassName = "JarvisInputWatch"
        user32.RegisterClassW(ctypes.byref(wc))
        self._hwnd = user32.CreateWindowExW(0, "JarvisInputWatch", "Jarvis input watch", 0,
                                            0, 0, 0, 0, None, None, hinst, None)
        if not self._hwnd:
            log.warning("input watch: no window (error %d)", ctypes.get_last_error())
            return
        user32.SetTimer(self._hwnd, 1, POLL_MS, None)
        log.info("input watch on: a click or key press stops a command in progress")
        msg = wt.MSG()
        while user32.GetMessageW(ctypes.byref(msg), None, 0, 0) > 0:
            user32.TranslateMessage(ctypes.byref(msg))
            user32.DispatchMessageW(ctypes.byref(msg))
