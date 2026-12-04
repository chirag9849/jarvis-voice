"""Sharing the graphics card between Jarvis, the Whisper trainer and the owner's games.

Design note: train the local Whisper while Jarvis stays on ("Why does it need
the entire graphics card for so much?"). The backup brain (llama-server) now loads only
when Claude fails or is paused; when it needs the card, the trainer steps aside. 02:10:
while he plays a GPU-heavy game, nothing of Jarvis's may use the graphics card.

Named Windows objects (Local\\..., nothing on disk, nothing in data/):
  trainer mutex   a handle is held by the trainer for its whole session ("a trainer exists")
  request mutex   a handle is held by Jarvis while it needs the card ("step aside")
  yielded event   set by the trainer whenever it holds no graphics memory (before and
                  between its GPU phases, paused, finished); reset only while it uses the card
Both mutexes are only ever checked for existence (open, close), never waited on: Windows
removes a named object when its last handle closes, so a Jarvis or trainer that crashes
can't leave a request or a session behind (2026-11-18: a request kept as an event
outlived the process that made it, and the trainer would have waited for hours).

Jarvis side (the brain calls these around loading the backup brain; guarded):
  jarvis_needs_gpu(timeout_s=3.0) -> bool   True = go ahead (no trainer, or it confirmed
                                            it freed the card); False = it didn't confirm
                                            within the timeout (it still steps aside as
                                            soon as it sees the request)
  jarvis_done_with_gpu() -> None            the trainer may use the card again
  trainer_running() -> bool
Trainer side (scripts/whisper_improve.py):
  TrainerSession()                          context manager for the whole session
  yield_requested() -> bool                 cheap, also from the trainer's GPU worker
  Pauser(...).reason() / .blocking()        why to get off the card now / why not to start
  wait_until_clear(...)                     wait until nothing blocks (Jarvis done, no game,
                                            enough free memory)

No torch, no numpy: the train venv and the Jarvis venv both import it.
"""
from __future__ import annotations

import threading
import time
from dataclasses import dataclass

@dataclass(frozen=True)
class Names:
    trainer: str = "Local\\JarvisWhisperTrainer"
    request: str = "Local\\JarvisGpuWanted"
    yielded: str = "Local\\JarvisGpuYielded"


NAMES = Names()

_SYNCHRONIZE = 0x00100000
_WAIT_OBJECT_0 = 0
_ERROR_ALREADY_EXISTS = 183


class Win32:
    """The few kernel32 calls, with argument and result types (64-bit handles)."""

    def __init__(self):
        import ctypes
        from ctypes import wintypes
        k = ctypes.WinDLL("kernel32", use_last_error=True)
        h, b, d, s = wintypes.HANDLE, wintypes.BOOL, wintypes.DWORD, wintypes.LPCWSTR
        for name, args, res in (
                ("CreateMutexW", [ctypes.c_void_p, b, s], h),
                ("OpenMutexW", [d, b, s], h),
                ("CreateEventW", [ctypes.c_void_p, b, b, s], h),
                ("SetEvent", [h], b),
                ("ResetEvent", [h], b),
                ("WaitForSingleObject", [h, d], d),
                ("CloseHandle", [h], b)):
            fn = getattr(k, name)
            fn.argtypes, fn.restype = args, res
        self._k, self._ctypes = k, ctypes

    def mutex_exists(self, name: str) -> bool:
        hd = self._k.OpenMutexW(_SYNCHRONIZE, False, name)
        if hd:
            self._k.CloseHandle(hd)
        return bool(hd)

    def create_mutex(self, name: str):
        """(handle, existed_before)."""
        hd = self._k.CreateMutexW(None, False, name)
        existed = self._ctypes.get_last_error() == _ERROR_ALREADY_EXISTS
        if not hd:
            raise OSError(f"CreateMutexW failed ({self._ctypes.get_last_error()})")
        return hd, existed

    def event(self, name: str):
        """Create or open a manual-reset event (starts unset when new)."""
        hd = self._k.CreateEventW(None, True, False, name)
        if not hd:
            raise OSError(f"CreateEventW failed ({self._ctypes.get_last_error()})")
        return hd

    def set(self, hd) -> None:
        if not self._k.SetEvent(hd):
            raise OSError(f"SetEvent failed ({self._ctypes.get_last_error()})")

    def reset(self, hd) -> None:
        if not self._k.ResetEvent(hd):
            raise OSError(f"ResetEvent failed ({self._ctypes.get_last_error()})")

    def wait(self, hd, ms: int) -> bool:
        return self._k.WaitForSingleObject(hd, max(0, int(ms))) == _WAIT_OBJECT_0

    def is_set(self, hd) -> bool:
        return self.wait(hd, 0)

    def close(self, hd) -> None:
        if hd:
            self._k.CloseHandle(hd)


_kernel_obj = None


def _kernel(kernel=None):
    global _kernel_obj
    if kernel is not None:
        return kernel
    if _kernel_obj is None:
        try:
            _kernel_obj = Win32()
        except (OSError, AttributeError, ImportError):
            return None
    return _kernel_obj


# ---- Jarvis side -----------------------------------------------------------------------------

class _JarvisState:
    def __init__(self):
        self.lock = threading.Lock()
        self.count = 0
        self.req = None
        self.yielded = None
        self.kernel = None


_jarvis = _JarvisState()


def trainer_running(*, kernel=None, names: Names = NAMES) -> bool:
    k = _kernel(kernel)
    return bool(k and k.mutex_exists(names.trainer))


def jarvis_needs_gpu(timeout_s: float = 3.0, *, kernel=None, names: Names = NAMES) -> bool:
    """Ask a running trainer to get off the graphics card and wait (up to timeout_s) until
    it says it has. The request stays up until jarvis_done_with_gpu() (calls nest), so a
    trainer that starts meanwhile waits too; it ends by itself if Jarvis closes. Never
    raises."""
    k = _kernel(kernel)
    if k is None:
        return True
    try:
        with _jarvis.lock:
            if _jarvis.count == 0 or _jarvis.req is None:
                _jarvis.req = k.create_mutex(names.request)[0]
                _jarvis.yielded = k.event(names.yielded)
                _jarvis.kernel = k
            _jarvis.count += 1
            yielded = _jarvis.yielded
        if not k.mutex_exists(names.trainer):
            return True
        return k.wait(yielded, int(max(0.0, timeout_s) * 1000))
    except OSError:
        return True


def jarvis_done_with_gpu(*, kernel=None, names: Names = NAMES) -> None:
    """Jarvis no longer needs the card (each jarvis_needs_gpu call gets one of these)."""
    with _jarvis.lock:
        if _jarvis.count <= 0:
            return
        _jarvis.count -= 1
        if _jarvis.count:
            return
        k = _jarvis.kernel or _kernel(kernel)
        if k:
            k.close(_jarvis.req)
            k.close(_jarvis.yielded)
        _jarvis.req = _jarvis.yielded = _jarvis.kernel = None


# ---- trainer side ----------------------------------------------------------------------------

class AlreadyTraining(RuntimeError):
    pass


class TrainerSession:
    """Held for the whole training session. While not on the card (start, between GPU
    phases, paused) it keeps the yielded event set; gpu_taken() / gpu_released() around
    GPU work."""

    def __init__(self, *, kernel=None, names: Names = NAMES):
        self.k = _kernel(kernel)
        self.names = names
        self.mutex = self.yielded = None
        self.on_gpu = False

    def __enter__(self) -> "TrainerSession":
        if self.k is None:
            return self
        hd, existed = self.k.create_mutex(self.names.trainer)
        if existed:
            self.k.close(hd)
            raise AlreadyTraining("another Whisper trainer is running")
        self.mutex = hd
        self.yielded = self.k.event(self.names.yielded)
        self.k.set(self.yielded)
        return self

    def should_yield(self) -> bool:
        """Jarvis wants the card (its request mutex exists)."""
        return bool(self.k and self.k.mutex_exists(self.names.request))

    def gpu_taken(self) -> None:
        self.on_gpu = True
        if self.k and self.yielded is not None:
            self.k.reset(self.yielded)

    def gpu_released(self) -> None:
        self.on_gpu = False
        if self.k and self.yielded is not None:
            self.k.set(self.yielded)

    def __exit__(self, *exc) -> None:
        if self.k is None:
            return
        try:
            if self.yielded is not None:
                self.k.set(self.yielded)
        finally:
            for hd in (self.yielded, self.mutex):
                self.k.close(hd)
            self.yielded = self.mutex = None


def yield_requested(*, kernel=None, names: Names = NAMES) -> bool:
    """Has Jarvis asked for the card? Cheap (open + close a handle, microseconds); for
    the trainer's GPU worker process, which doesn't hold the session."""
    k = _kernel(kernel)
    return bool(k and k.mutex_exists(names.request))


def _game_name(is_gaming) -> str | None:
    if is_gaming is None:
        return None
    try:
        g = is_gaming()
    except Exception:
        return None
    if not g:
        return None
    return g if isinstance(g, str) else "a game"


class Pauser:
    """Why the trainer should get off the card now: Jarvis asked, a GPU-heavy game is
    running (owner 02:10), or free graphics memory fell under min_free_mb. The game and
    memory checks cost more, so they run at most every game_every_s / mem_every_s."""

    def __init__(self, yield_requested_fn, is_gaming=None, free_mb=None, min_free_mb: int = 512,
                 game_every_s: float = 2.0, mem_every_s: float = 10.0, clock=time.monotonic):
        self.yield_requested = yield_requested_fn
        self.is_gaming = is_gaming
        self.free_mb = free_mb
        self.min_free_mb = min_free_mb
        self.game_every_s, self.mem_every_s = game_every_s, mem_every_s
        self.clock = clock
        self._game_at = self._mem_at = float("-inf")
        self._game = None
        self._short = None

    def reason(self) -> str | None:
        if self.yield_requested():
            return "Jarvis needs the graphics card"
        now = self.clock()
        if self.is_gaming is not None and now - self._game_at >= self.game_every_s:
            self._game_at = now
            self._game = _game_name(self.is_gaming)
        if self._game:
            return f"{self._game} is running"
        if self.free_mb is not None and now - self._mem_at >= self.mem_every_s:
            self._mem_at = now
            try:
                free = self.free_mb()
            except Exception:
                free = None
            self._short = free if free is not None and free < self.min_free_mb else None
        if self._short is not None:
            return f"graphics memory is short ({self._short} MB free)"
        return None

    def blocking(self, need_mb: int = 0) -> str | None:
        """Why not to start GPU work now (everything checked fresh): Jarvis is using the
        card, a game runs, or less than need_mb is free."""
        if self.yield_requested():
            return "Jarvis is using the graphics card"
        game = _game_name(self.is_gaming)
        if game:
            return f"{game} is running"
        if self.free_mb is not None and need_mb:
            try:
                free = self.free_mb()
            except Exception:
                free = None
            if free is not None and free < need_mb:
                return f"only {free} MB of graphics memory free (needs {need_mb})"
        return None


def wait_until_clear(blocking, max_wait_s: float, poll_s: float = 5.0, sleep=time.sleep,
                     clock=time.monotonic, on_wait=None) -> str | None:
    """Wait until blocking() returns None. Returns None when clear, else the last reason
    when max_wait_s ran out. on_wait(reason) is told each new reason (for the log)."""
    deadline = clock() + max_wait_s
    last = None
    while True:
        why = blocking()
        if why is None:
            return None
        if why != last and on_wait is not None:
            on_wait(why)
        last = why
        if clock() >= deadline:
            return why
        sleep(poll_s)
