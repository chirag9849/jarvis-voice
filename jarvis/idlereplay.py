"""Replay logged commands through the local model while the owner is away.

Design note: "Automatically when idle." The local model isn't loaded for
every command any more (02:00), so how often it would have chosen what Claude chose is
measured by replaying logged commands through it (jarvis.learnlocal.replay). This runs
that inside Jarvis, only in an idle moment, and gets out of the way at once.

A session starts only when ALL of these hold (checked every replay_check_s):
  1. He's away: no keyboard or mouse input for replay_away_s (10 min). Music or a video
     playing doesn't count as activity, but a full-screen window in front (a video he's
     watching, a game) blocks it.
  2. No game (jarvis.games.is_gaming(); rule 31: never during a game). If that module
     isn't there it counts as no game; if it raises, as a game.
  3. Jarvis is idle: the app's busy() (a command, a question, a screen task, a
     dictation, "Hey Jarvis" listening) and needed() (the backup brain is wanted for a
     real command) are both False.
  4. It's worth it: replay_min_new new confirmed commands since the last replay, or a
     day since then and replay_min_new_day new.
  5. Right before loading: the graphics card has the model's memory plus
     replay_margin_mb free (unless the backup model is loaded already).
While it runs, 1-3 are re-checked every replay_watch_s; the first one that fails stops
it: the model is unloaded at once (within ~1 s), an answer still in flight is thrown
away, and the next idle period carries on where it stopped (replayed commands are
skipped). Start, stop and why go to the log, with one summary line per session.

The model comes from a loader (load / decide / unload), read at run time, so it's
always the model the backup brain uses:
  CallbackLoader   wraps Jarvis's own on-demand backup loader (the way to use it inside
                   Jarvis: no second llama-server next to the backup's).
  OwnServerLoader  its own llama-server on a spare port, for scripts/replay_local.py.

Wired 2026-11-18 (jarvis.app._start_replay): a CallbackLoader over the Claude brain's
backup_loader (load("replay") / decide(why="replay") / release()), busy = the app is
listening, deciding, asking, ducked or had a command in the last minute, needed = the
loader's needed(), gaming = jarvis.brain.gaming. Its BackupBusy / GameRunning end a
session like any other stop.
"""
from __future__ import annotations

import ctypes
import json
import logging
import subprocess
import threading
import time
from ctypes import wintypes
from pathlib import Path

from . import learnlocal

log = logging.getLogger("jarvis")


# ---- the PC: input, full screen, graphics memory, games ----------------------------------

class _LASTINPUTINFO(ctypes.Structure):
    _fields_ = [("cbSize", wintypes.UINT), ("dwTime", wintypes.DWORD)]


class _MONITORINFO(ctypes.Structure):
    _fields_ = [("cbSize", wintypes.DWORD), ("rcMonitor", wintypes.RECT),
                ("rcWork", wintypes.RECT), ("dwFlags", wintypes.DWORD)]


_user32 = ctypes.WinDLL("user32", use_last_error=True)
_kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
_user32.GetLastInputInfo.argtypes = [ctypes.POINTER(_LASTINPUTINFO)]
_user32.GetLastInputInfo.restype = wintypes.BOOL
_kernel32.GetTickCount.argtypes = []
_kernel32.GetTickCount.restype = wintypes.DWORD
_user32.GetForegroundWindow.argtypes = []
_user32.GetForegroundWindow.restype = wintypes.HWND
_user32.GetWindowRect.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.RECT)]
_user32.GetWindowRect.restype = wintypes.BOOL
_user32.MonitorFromWindow.argtypes = [wintypes.HWND, wintypes.DWORD]
_user32.MonitorFromWindow.restype = wintypes.HMONITOR
_user32.GetMonitorInfoW.argtypes = [wintypes.HMONITOR, ctypes.POINTER(_MONITORINFO)]
_user32.GetMonitorInfoW.restype = wintypes.BOOL
_user32.GetClassNameW.argtypes = [wintypes.HWND, wintypes.LPWSTR, ctypes.c_int]
_user32.GetClassNameW.restype = ctypes.c_int
_DESKTOP = {"Progman", "WorkerW", "Shell_TrayWnd"}


def idle_input_seconds() -> float:
    """Seconds since the last keyboard or mouse input in this session (0 if unknown,
    which never counts as away)."""
    info = _LASTINPUTINFO(cbSize=ctypes.sizeof(_LASTINPUTINFO))
    if not _user32.GetLastInputInfo(ctypes.byref(info)):
        return 0.0
    return ((_kernel32.GetTickCount() - info.dwTime) & 0xFFFFFFFF) / 1000.0


def foreground_full_screen() -> bool:
    """Is the window in front covering its whole screen (a full-screen video or game)?"""
    hwnd = _user32.GetForegroundWindow()
    if not hwnd:
        return False
    buf = ctypes.create_unicode_buffer(64)
    if _user32.GetClassNameW(hwnd, buf, 64) and buf.value in _DESKTOP:
        return False
    return covers_screen(hwnd)


def covers_screen(hwnd: int) -> bool:
    """Does this window reach every edge of its screen?"""
    rect = wintypes.RECT()
    if not _user32.GetWindowRect(hwnd, ctypes.byref(rect)):
        return False
    mon = _user32.MonitorFromWindow(hwnd, 2)               # MONITOR_DEFAULTTONEAREST
    info = _MONITORINFO(cbSize=ctypes.sizeof(_MONITORINFO))
    if not mon or not _user32.GetMonitorInfoW(mon, ctypes.byref(info)):
        return False
    m = info.rcMonitor
    return (rect.left <= m.left and rect.top <= m.top and rect.right >= m.right
            and rect.bottom >= m.bottom)


def free_gpu_mb() -> int | None:
    """Free graphics memory in MB (nvidia-smi), None if it can't be read."""
    try:
        out = subprocess.run(["nvidia-smi", "--query-gpu=memory.free",
                              "--format=csv,noheader,nounits"], capture_output=True,
                             text=True, timeout=10, creationflags=0x08000000)
        return int(out.stdout.strip().splitlines()[0])
    except Exception:
        return None


def default_gaming():
    """jarvis.games.is_gaming if it exists (being built 2026-11-18); else "no game"."""
    try:
        from .games import is_gaming
        return is_gaming
    except Exception:
        return lambda: False


# ---- loaders: load / decide / unload -------------------------------------------------------

def _gives_way(e: BaseException) -> bool:
    """The backup loader's own "not now" (jarvis.brain.BackupBusy: a real command needs
    it; GameRunning: rule 31), by name so this module needn't import the brain."""
    return type(e).__name__ in ("BackupBusy", "GameRunning")


def model_need_mb(path: Path) -> int:
    """Graphics memory a GGUF model needs, roughly: its size plus a quarter, plus the
    context. Unknown file: 6 GB (the old 9B), so it errs towards not loading."""
    try:
        return int(Path(path).stat().st_size / 1024 / 1024 * 1.25 + 300)
    except OSError:
        return 6000


class CallbackLoader:
    """Jarvis's own on-demand backup loader, given as functions (wiring plan):
    load() loads (or keeps) the backup model, decide(text, context=, alt=, answering=,
    hindi=) asks it, unload() lets it go (the loader may keep it for a real command that
    wants it), model_name() the model file it uses, need_mb() / is_loaded() optional."""

    def __init__(self, load, decide, unload, model_name, need_mb=None, is_loaded=None):
        self._load, self._decide, self._unload = load, decide, unload
        self._name, self._need, self._loaded = model_name, need_mb, is_loaded

    def model_name(self) -> str:
        return str(self._name() if callable(self._name) else self._name)

    def need_mb(self) -> int:
        return int(self._need()) if self._need else 6000

    def is_loaded(self) -> bool:
        return bool(self._loaded()) if self._loaded else False

    def load(self) -> None:
        self._load()

    def decide(self, item) -> tuple[str, dict]:
        return self._decide(item.heard, context=item.raw_context, alt=item.heard_2 or None,
                            answering=item.answering, hindi=item.heard_hi or None)

    def unload(self) -> None:
        self._unload()


class OwnServerLoader:
    """Its own llama-server through jarvis.brain.Brain on a spare port (never 8765, Relay's, or
    8775, the backup brain's).
    llm_cfg() gives the [llm] settings at run time; the backup's model file is
    `backup_model` (the on-demand backup brain's, 2026-11-18), else `backup_model_path`,
    else `model_path`; its layers / cache / arguments are the backup's
    (brain.backup_config), so its answers count as the same model's."""

    def __init__(self, llm_cfg, port: int = 8777, brain_cls=None):
        self._cfg_fn = llm_cfg
        self.port = port
        self._brain_cls = brain_cls
        self._brain = None
        self._lock = threading.Lock()

    def model_path(self) -> Path:
        llm = self._cfg_fn()
        p = Path(llm.get("backup_model") or llm.get("backup_model_path") or llm["model_path"])
        if not p.is_absolute():
            from .config import ROOT
            p = ROOT / p
        return p

    def model_name(self) -> str:
        return self.model_path().name

    def need_mb(self) -> int:
        return model_need_mb(self.model_path())

    def is_loaded(self) -> bool:
        return self._brain is not None

    def load(self) -> None:
        cls = self._brain_cls
        if cls is None:
            from .brain import Brain as cls
        cfg = dict(self._cfg_fn())
        try:
            from .brain import backup_config
            cfg = backup_config(cfg)          # the backup's GPU layers, cache, arguments
        except Exception:
            log.debug("no brain.backup_config; using [llm] as it is", exc_info=True)
        cfg["model_path"] = str(self.model_path())
        cfg["port"] = self.port
        brain = cls(cfg)
        with self._lock:
            self._brain = brain               # set first: unload() can stop a slow start
        brain.start()

    def decide(self, item) -> tuple[str, dict]:
        brain = self._brain
        if brain is None:
            raise RuntimeError("the model was unloaded")
        return brain.decide(item.heard, None, context=item.raw_context,
                            alt=item.heard_2 or None, answering=item.answering,
                            hindi=item.heard_hi or None)

    def unload(self) -> None:
        with self._lock:
            brain, self._brain = self._brain, None
        if brain is not None:
            brain.stop()


# ---- the runner ------------------------------------------------------------------------------

class IdleReplay:
    GPU_RETRY_S = 60.0          # graphics memory short: look again after this

    def __init__(self, lane, loader, *, busy=lambda: False, needed=lambda: False,
                 idle_input=idle_input_seconds, gaming=None, full_screen=foreground_full_screen,
                 gpu_free=free_gpu_mb, clock=time.time, write: bool = True):
        self.lane, self.loader = lane, loader
        self.busy, self.needed = busy, needed
        self.idle_input = idle_input
        self.gaming = gaming if gaming is not None else default_gaming()
        self.full_screen, self.gpu_free = full_screen, gpu_free
        self.clock, self.write = clock, write
        self.cfg = lane.cfg
        self._quit = threading.Event()        # Jarvis is shutting down
        self._halt = threading.Event()        # the current session must stop
        self.reason = ""                      # why it last didn't run / stopped
        self.summaries: list[str] = []
        self._thread: threading.Thread | None = None
        self._gpu_wait_until = 0.0            # time.monotonic(): don't ask nvidia-smi before
        self._gpu_said = False                # "not enough graphics memory" logged already

    @property
    def path(self) -> Path:
        return Path(self.lane.data_dir) / learnlocal.REPLAY_FILE

    # The conditions ---------------------------------------------------------------------
    def blocked(self) -> str | None:
        """Why it can't run right now (points 1-3), or None."""
        try:
            if self.gaming():
                return "a game is running"
        except Exception:
            return "a game may be running (couldn't tell)"
        try:
            if self.busy():
                return "Jarvis is busy"
            if self.needed():
                return "the backup brain is needed"
        except Exception:
            return "couldn't tell whether Jarvis is busy"
        try:
            away = float(self.idle_input())
        except Exception:
            return "couldn't read the last keyboard or mouse input"
        if away < float(self.cfg["replay_away_s"]):
            return "he used the keyboard or mouse"
        try:
            if self.full_screen():
                return "a full-screen window is in front"
        except Exception:
            return "couldn't read the window in front"
        return None

    def todo(self) -> tuple[list, str]:
        """(commands to replay, the model) if it's worth a session (point 4), else ([], why)."""
        lane = self.lane
        if self.clock() - lane.refreshed_at > float(lane.cfg["refresh_s"]):
            lane.refresh(write=self.write)
        model = self.loader.model_name()
        done = set(learnlocal.load_replays(self.path, model))
        with lane._lock:
            items = list(lane.items)
        todo = learnlocal.replay_candidates(items, done)
        new = sum(1 for i in todo if i.label == "confirmed")
        last = learnlocal.last_replay_time(self.path, model)
        day = last is None or self.clock() - last >= float(self.cfg["replay_day_s"])
        if new >= int(self.cfg["replay_min_new"]) or \
                (day and new >= int(self.cfg["replay_min_new_day"])):
            # Confirmed ones first (they decide routing), newest first.
            todo.sort(key=lambda i: (i.label != "confirmed", -learnlocal._ts(i.t)))
            return todo[:int(self.cfg["replay_max"])], model
        return [], f"not worth it yet ({new} new confirmed commands for {model})"

    # One check ------------------------------------------------------------------------------
    def try_once(self) -> dict | None:
        """Look once; run a session if everything allows. Returns its summary or None."""
        if not self.cfg.get("auto_replay", True):
            return None
        why = self.blocked()
        if why:
            self.reason = why
            self._gpu_said = False             # a new idle period may say it again
            return None
        if time.monotonic() < self._gpu_wait_until:
            return None                        # the graphics card was full a moment ago
        todo, model = self.todo()
        if not todo:
            self.reason = model
            return None
        if not self.loader.is_loaded():
            need = self.loader.need_mb() + int(self.cfg["replay_margin_mb"])
            free = self.gpu_free()
            if free is None or free < need:
                self.reason = f"not enough graphics memory ({free} MB free, {need} needed)"
                # nvidia-smi at most once a minute, the log line once per idle period.
                self._gpu_wait_until = time.monotonic() + self.GPU_RETRY_S
                if not self._gpu_said:
                    self._gpu_said = True
                    log.info("local replay: not loading %s: %s", model, self.reason)
                return None
        self._gpu_said = False
        return self._session(todo, model)

    def _session(self, todo: list, model: str) -> dict:
        self._halt.clear()
        state = {"reason": "finished", "done": False}
        log.info("local replay: starting, %d commands for %s", len(todo), model)
        unloaded = threading.Event()

        def unload_once() -> None:
            if not unloaded.is_set():
                unloaded.set()
                try:
                    self.loader.unload()
                except Exception:
                    log.exception("local replay: unloading failed")

        def watch() -> None:
            # Every replay_watch_s: the first thing that says stop unloads the model.
            while not state["done"]:
                why = "Jarvis is shutting down" if self._quit.is_set() else self.blocked()
                if why:
                    state["reason"] = why
                    self._halt.set()
                    unload_once()
                    return
                self._halt.wait(float(self.cfg["replay_watch_s"]))

        watcher = threading.Thread(target=watch, daemon=True, name="replay-watch")
        watcher.start()
        n = agree = compared = errors = 0
        t0 = self.clock()
        try:
            if not self._halt.is_set():
                self.loader.load()
            for item in todo:
                if self._halt.is_set():
                    break
                rec = {"id": item.id, "model": model,
                       "t": time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(self.clock()))}
                t1 = time.monotonic()
                try:
                    tool, args = self.loader.decide(item)
                    rec["local"] = {"tool": tool, "args": args}
                except Exception as e:
                    if self._halt.is_set():
                        break                      # cut off by the stop: not an answer
                    if _gives_way(e):
                        # A real command wants the backup brain (brain.BackupBusy) or a
                        # game started (brain.GameRunning): stop, it's not an answer.
                        state["reason"] = ("the backup brain is needed"
                                           if type(e).__name__ == "BackupBusy"
                                           else "a game is running")
                        self._halt.set()
                        break
                    rec["error"] = f"{type(e).__name__}: {str(e)[:120]}"
                    errors += 1
                if self._halt.is_set():
                    break                          # an answer that came after the stop
                rec["ms"] = round((time.monotonic() - t1) * 1000)
                self._append(rec)
                n += 1
                ok = learnlocal.agrees(item, rec.get("local"))
                if ok is not None:
                    compared += 1
                    agree += ok
        except Exception as e:
            if self._halt.is_set():
                pass
            elif _gives_way(e):                    # e.g. a game started while it loaded
                state["reason"] = ("the backup brain is needed"
                                   if type(e).__name__ == "BackupBusy" else "a game is running")
            else:
                state["reason"] = f"failed: {type(e).__name__}: {str(e)[:120]}"
                log.exception("local replay failed")
        finally:
            state["done"] = True
            self._halt.set()
            unload_once()
            watcher.join(2.0)
        self.reason = state["reason"]
        line = (f"local replay: replayed {n} commands, local agreed with Claude {agree} "
                f"times (of {compared} it could be compared on)"
                + (f", {errors} failed" if errors else "")
                + f"; {self.reason}; {self.clock() - t0:.0f} s; the model is unloaded")
        log.info(line)
        self.summaries.append(line)
        if n:
            try:
                self.lane.refresh(write=self.write)
            except Exception:
                log.exception("local replay: couldn't refresh the counts")
        return {"replayed": n, "agreed": agree, "compared": compared, "errors": errors,
                "reason": self.reason, "model": model}

    def _append(self, rec: dict) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with open(self.path, "a", encoding="utf-8") as f:
            f.write(json.dumps(rec, ensure_ascii=False) + "\n")

    # The thread -------------------------------------------------------------------------------
    def run_forever(self) -> None:
        while not self._quit.is_set():
            try:
                self.try_once()
            except Exception:
                log.exception("local replay check failed")
            self._quit.wait(float(self.cfg["replay_check_s"]))

    def start(self) -> None:
        if self._thread is None or not self._thread.is_alive():
            self._thread = threading.Thread(target=self.run_forever, daemon=True,
                                            name="local-replay")
            self._thread.start()

    def stop(self, wait: float = 3.0) -> None:
        """Jarvis is shutting down: stop and unload."""
        self._quit.set()
        self._halt.set()
        if self._thread is not None:
            self._thread.join(wait)
