"""A named stop switch for Jarvis (2026-12-02, the friend Suite): the event `Local\\JarvisStop`.

The Suite stops a part by setting its named event (suite.json: `"stop": {"kind": "event", ...}`). Until now Jarvis had
none, so the Suite killed pythonw processes. When the event is set, Jarvis shuts down through the SAME path as the
voice command "shut down" (`Jarvis.shutdown`): ducked volumes go back, the child servers (llama-server, whisper) and
Second Brain stop, the box says so.

The event is created by the real app start only (`Jarvis._startup`, never a dry run, never a test). The wait runs on one
small daemon thread. The Windows calls go through a private `ctypes.WinDLL("kernel32")`, never the shared
`ctypes.windll` (a type pinned on that breaks other modules, see tests/test_shared_user32.py). Tests pass a fake kernel.
"""
from __future__ import annotations

import ctypes
import ctypes.wintypes as wt
import logging
import threading

log = logging.getLogger(__name__)

STOP_EVENT = "Local\\JarvisStop"
WAIT_OBJECT_0 = 0
ERROR_ALREADY_EXISTS = 183
POLL_MS = 500                 # the wait gives up this often, so stop() is noticed

_thread: threading.Thread | None = None
_closing = threading.Event()


class Kernel:
    """The few kernel32 calls, on a private WinDLL. Replaced by a fake in tests."""

    def __init__(self):
        k = ctypes.WinDLL("kernel32", use_last_error=True)
        k.CreateEventW.restype = wt.HANDLE
        k.CreateEventW.argtypes = [wt.LPVOID, wt.BOOL, wt.BOOL, wt.LPCWSTR]
        k.ResetEvent.restype = wt.BOOL
        k.ResetEvent.argtypes = [wt.HANDLE]
        k.WaitForSingleObject.restype = wt.DWORD
        k.WaitForSingleObject.argtypes = [wt.HANDLE, wt.DWORD]
        k.CloseHandle.restype = wt.BOOL
        k.CloseHandle.argtypes = [wt.HANDLE]
        self._k = k

    def create_event(self, name: str):
        """(handle, already_existed). A manual-reset event that starts unset; handle 0 / None when it failed."""
        handle = self._k.CreateEventW(None, True, False, name)
        existed = ctypes.get_last_error() == ERROR_ALREADY_EXISTS
        return handle, existed

    def reset(self, handle) -> None:
        self._k.ResetEvent(handle)

    def wait(self, handle, ms: int) -> bool:
        """True when the event is set."""
        return self._k.WaitForSingleObject(handle, ms) == WAIT_OBJECT_0

    def close(self, handle) -> None:
        self._k.CloseHandle(handle)


def start(on_stop, kernel=None, name: str = STOP_EVENT) -> threading.Thread | None:
    """Create the event and wait for it on a daemon thread; `on_stop()` runs once when it is set. Returns the thread,
    or None when the event could not be made (Jarvis then simply has no stop switch, the Suite falls back)."""
    global _thread
    if _thread is not None and _thread.is_alive():
        return _thread
    kernel = kernel if kernel is not None else Kernel()
    try:
        handle, existed = kernel.create_event(name)
    except Exception:
        log.exception("stop event: could not be made")
        return None
    if not handle:
        log.warning("stop event %s: could not be made", name)
        return None
    if existed:
        kernel.reset(handle)                  # a stale set state from an earlier run must not stop this one
    _closing.clear()
    _thread = threading.Thread(target=_wait, args=(kernel, handle, on_stop, name), daemon=True, name="stop-event")
    _thread.start()
    log.info("stop event %s is ready", name)
    return _thread


def _wait(kernel, handle, on_stop, name: str) -> None:
    try:
        while not _closing.is_set():
            if kernel.wait(handle, POLL_MS):
                log.info("stop event %s was set: shutting down like \"shut down\"", name)
                try:
                    on_stop()
                except Exception:
                    log.exception("stop event: the shutdown failed")
                return
    finally:
        try:
            kernel.close(handle)
        except Exception:
            pass


def stop(wait: float = 1.0) -> None:
    """Leave the wait (tests, and a shutdown that came by another way)."""
    _closing.set()
    t = _thread
    if t is not None and t is not threading.current_thread():
        t.join(wait)
