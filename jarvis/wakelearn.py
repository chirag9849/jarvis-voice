"""The personal "Hey Jarvis" detector keeps learning from real use.

Why (2026-11-17): trained on 74 "Hey Jarvis" clips but only ~1 minute of the owner's
ordinary talk, the personal model fired on the owner's own speech (four false wakes in
three minutes while he dictated). The fix is more of the owner's everyday talk, and the
only place that exists is the mic Jarvis already listens to.

What is kept: the wake model's speech features (16 x 96 numbers per 2 s window, from
openWakeWord's embedding model). Never audio: the words can't be played back or
recovered from them. Stored in data/wake_live/, at most MAX_MB, oldest dropped first.

Labels, chosen so a mistake is unlikely:
  - talk (negative): moments the personal model rated 0.05+ but below its trigger, with
    the stock model quiet, and no wake within 3 s before or 12 s after (so a missed
    "Hey Jarvis" the owner repeats is never kept). While another app records (Wispr Flow
    dictation, a call) every such moment counts: the owner is talking to that app.
  - a false wake (negative): the AI judged the words weren't for Jarvis ("ignore") and
    the owner didn't try again within 20 s; or "Hey Jarvis" paused a video that was
    playing again within 8 s.
  - a real wake (positive): the command was carried out (or a question answered), or a
    pause stuck.
Anything else is dropped.

Retraining runs in a separate low-priority process (wake_train --retrain --auto) once
enough new data has come in, and only replaces the model if it isn't worse on held-out
data. The listener reloads the model file when it changes.
"""
from __future__ import annotations

import json
import logging
import os
import re
import subprocess
import sys
import threading
import time
from collections import deque
from pathlib import Path

import numpy as np

from .config import DATA_DIR, ROOT

log = logging.getLogger("jarvis")
LIVE_DIR = DATA_DIR / "wake_live"
STATE_FILE = LIVE_DIR / "retrain.json"
DIM = 16 * 96
MAX_MB = 150
RETRAIN_EVERY_S = 2 * 3600       # at most this often
RETRAIN_NEW_NEG = 600            # new talk windows needed before a retrain...
RETRAIN_NEW_POS = 8              # ...or this many new real wakes


def empty_live() -> dict:
    z = np.zeros(0, np.float32)
    return {"neg": np.zeros((0, DIM), np.float16), "neg_stock": z, "neg_s6": z,
            "neg_t": np.zeros(0), "pos": np.zeros((0, DIM), np.float16), "pos_stock": z,
            "pos_s6": z, "pos_t": np.zeros(0), "idle_s": 0.0}


def _files(folder: Path | None = None) -> list[Path]:
    return sorted((folder or LIVE_DIR).glob("live_*.npz"))


def load_live(folder: Path | None = None) -> dict:
    """Everything collected so far (unreadable files are skipped)."""
    out = {k: [v] for k, v in empty_live().items() if k != "idle_s"}
    idle = 0.0
    for f in _files(folder):
        try:
            with np.load(f) as d:
                for side in ("neg", "pos"):
                    if d[side].ndim != 2 or d[side].shape[1] != DIM:
                        raise ValueError("wrong shape")
                    for k in ("", "_stock", "_s6", "_t"):
                        out[side + k].append(d[side + k])
                idle += float(d["idle_s"])
        except Exception:
            log.warning("skipping unreadable wake data %s", f.name)
    live = {k: np.concatenate(v) for k, v in out.items()}
    live["idle_s"] = idle
    return live


class LiveLearner:
    HOP = 3              # keep every 3rd 80 ms step (0.24 s apart, like training)
    WAIT_S = 12.0        # a talk window is kept only if no wake follows within this
    BEFORE_S = 3.0       # ...or came this long before it
    RETRY_S = 20.0       # an "ignored" wake is a false one unless retried within this
    MIN_SCORE = 0.05     # below this the personal model is plainly not fooled: nothing to learn
    STOCK_MAX = 0.1      # the stock model thinking "Hey Jarvis": not safe to call it talk
    FLUSH_S = 300.0
    # Over music a window this high is his drowned "Hey Jarvis", never kept as talk. (Not
    # without music: his everyday talk scores 0.5-0.8 all day, 2026-11-18 check of 4,166
    # windows, and those are what keep false wakes down.)
    NEAR_SCORE = 0.35

    def __init__(self, folder: Path | None = None, clock=time.time):
        self.folder = folder or LIVE_DIR
        self.clock = clock
        self._lock = threading.Lock()
        self._pending: deque = deque()
        self._neg: list = []
        self._pos: list = []
        self._recent: deque = deque(maxlen=3)
        self._wakes: deque = deque(maxlen=50)
        self._event: dict | None = None
        self._suspects: list[dict] = []
        self._steps = 0
        self._idle_s = 0.0
        self._last_flush = clock()

    # ---- listener thread ---------------------------------------------------------

    def observe(self, feats, personal: float, stock: float, s6: float, trigger: float,
                mic_taken: bool = False, playing: bool = False) -> None:
        """Every idle 80 ms step. playing: the PC is playing sound."""
        if feats is None:
            return
        now = self.clock()
        self._steps += 1
        self._idle_s += 0.08
        item = (now, np.asarray(feats, np.float16), float(stock), float(s6))
        self._recent.append(item)
        if self._steps % self.HOP == 0 and stock < self.STOCK_MAX:
            if mic_taken:       # the owner is talking to another app: talk...
                # ...but not what scores like "Hey Jarvis": he dictates ABOUT Jarvis and
                # says "Hey Jarvis" in it (2026-11-17 22:55: those windows, kept as
                # talk, made every retrain fail its own checks).
                keep = 0.02 <= personal < trigger
            elif playing and personal >= self.NEAR_SCORE:
                # A near miss over music is his "Hey Jarvis" the music drowned (2026-11-18
                # 16:03: six tries over Spotify at 0.58-0.78 were all kept as talk).
                keep = False
            else:
                keep = self.MIN_SCORE <= personal < trigger
            if keep:
                self._pending.append(item)
        self._settle(now)
        if now - self._last_flush > self.FLUSH_S:
            self.flush()

    def mark_wake(self) -> None:
        """Jarvis reacted to a wake word (accepted or not): talk near it isn't safe."""
        with self._lock:
            self._wakes.append(self.clock())

    def woke(self, strong: bool = True) -> dict:
        """An accepted wake. Returns its event; the label comes later (outcome).
        strong: the stock model was sure or the owner's voice matched. Only those can be
        learnt as real: a false wake whose words happened to run an action must never
        teach the model to wake on that (2026-11-17: a show's line and "action here"
        were learnt as real wakes)."""
        now = self.clock()
        with self._lock:
            self._wakes.append(now)
            self._event = {"t": now, "windows": list(self._recent), "strong": strong}
            return self._event

    # ---- any thread ------------------------------------------------------------------

    def outcome(self, label: str | None, event: dict | None = None) -> None:
        """label: "pos" (a real wake), "neg" (a false one), "neg?" (false unless the
        owner tries again soon), None (unknown: dropped). event defaults to the last
        wake that has no label yet."""
        with self._lock:
            if event is None:
                event, self._event = self._event, None
            elif event is self._event:
                self._event = None
            if event is None or not event["windows"] or label is None:
                return
            if label == "pos" and not event.get("strong", True):
                return                       # not sure it was the owner: learn nothing
            if label == "pos":
                # One time for the whole event so its windows count as one wake.
                self._pos.extend((event["t"], f, st, s6) for _, f, st, s6 in event["windows"])
            elif label == "neg":
                self._neg.extend(event["windows"])
            elif label == "neg?":
                self._suspects.append(event)

    def _settle(self, now: float) -> None:
        with self._lock:
            wakes = list(self._wakes)
            while self._pending and now - self._pending[0][0] > self.WAIT_S:
                item = self._pending.popleft()
                t = item[0]
                if not any(t - self.BEFORE_S <= w <= t + self.WAIT_S for w in wakes):
                    self._neg.append(item)
            keep = []
            for ev in self._suspects:
                if any(ev["t"] < w <= ev["t"] + self.RETRY_S for w in wakes):
                    continue                 # tried again: it was probably meant
                if now - ev["t"] > self.RETRY_S:
                    self._neg.extend(ev["windows"])
                else:
                    keep.append(ev)
            self._suspects = keep

    def flush(self, wait: bool = False) -> None:
        with self._lock:
            neg, pos = self._neg, self._pos
            self._last_flush = self.clock()
            if not neg and not pos:
                return                       # idle time carries over to the next file
            idle, self._idle_s = self._idle_s, 0.0
            self._neg, self._pos = [], []
        th = threading.Thread(target=self._write, args=(neg, pos, idle), daemon=not wait,
                              name="wake-data")
        th.start()
        if wait:
            th.join(10)

    def _write(self, neg: list, pos: list, idle: float) -> None:
        try:
            self.folder.mkdir(parents=True, exist_ok=True)

            def cols(items):
                if not items:
                    return (np.zeros((0, DIM), np.float16), np.zeros(0, np.float32),
                            np.zeros(0, np.float32), np.zeros(0))
                return (np.stack([f for _, f, _, _ in items]).astype(np.float16),
                        np.array([st for _, _, st, _ in items], np.float32),
                        np.array([s6 for _, _, _, s6 in items], np.float32),
                        np.array([t for t, _, _, _ in items], np.float64))
            n, n_st, n_s6, n_t = cols(neg)
            p, p_st, p_s6, p_t = cols(pos)
            events = len(np.unique(np.round(p_t, 0))) if len(p_t) else 0
            name = f"live_{time.strftime('%Y%m%d-%H%M%S')}_n{len(n)}_p{events}.npz"
            tmp = self.folder / (name + ".tmp")
            with open(tmp, "wb") as fh:
                np.savez_compressed(fh, neg=n, neg_stock=n_st, neg_s6=n_s6, neg_t=n_t,
                                    pos=p, pos_stock=p_st, pos_s6=p_s6, pos_t=p_t,
                                    idle_s=np.float64(idle))
            os.replace(tmp, self.folder / name)
            log.info("wake learning: kept %d talk windows and %d real wakes", len(n), events)
            self._trim()
        except Exception:
            log.exception("couldn't save wake learning data")

    def _trim(self) -> None:
        files = _files(self.folder)
        total = sum(f.stat().st_size for f in files)
        while files and total > MAX_MB * 1024 * 1024:
            f = files.pop(0)
            total -= f.stat().st_size
            f.unlink(missing_ok=True)
        for t in self.folder.glob("*.tmp"):            # left by a crash mid-write
            if time.time() - t.stat().st_mtime > 3600:
                t.unlink(missing_ok=True)


# ---- retraining ------------------------------------------------------------------------

def _counts(f: Path) -> tuple[int, int]:
    m = re.search(r"_n(\d+)_p(\d+)\.npz$", f.name)
    return (int(m.group(1)), int(m.group(2))) if m else (0, 0)


def _state() -> dict:
    try:
        return json.loads(STATE_FILE.read_text(encoding="utf-8"))
    except Exception:
        return {}


def note_attempt(**info) -> None:
    LIVE_DIR.mkdir(parents=True, exist_ok=True)
    STATE_FILE.write_text(json.dumps({"last_attempt": time.time(), **info}, indent=2),
                          encoding="utf-8")


def retrain_due(model_file: Path) -> bool:
    """Enough new data since the model was made, and no attempt in the last 2 hours."""
    if not model_file.exists():
        return False
    if time.time() - float(_state().get("last_attempt", 0)) < RETRAIN_EVERY_S:
        return False
    since = model_file.stat().st_mtime
    new_neg = new_pos = 0
    for f in _files():
        if f.stat().st_mtime > since:
            n, p = _counts(f)
            new_neg, new_pos = new_neg + n, new_pos + p
    return new_neg >= RETRAIN_NEW_NEG or new_pos >= RETRAIN_NEW_POS


def start_retrain() -> subprocess.Popen | None:
    """Retrain in a separate low-priority process, tied to Jarvis's lifetime."""
    exe = ROOT / ".venv" / "Scripts" / "pythonw.exe"
    exe = exe if exe.exists() else Path(sys.executable)
    note_attempt(started=time.strftime("%Y-%m-%d %H:%M"))
    proc = subprocess.Popen([str(exe), "-m", "jarvis.wake_train", "--retrain", "--auto"],
                            cwd=str(ROOT), stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                            creationflags=subprocess.CREATE_NO_WINDOW | 0x00004000)
    try:
        from .brain import _kill_with_parent      # "shut down" must end it too (a design rule)
        _kill_with_parent(proc)
    except Exception:
        log.exception("couldn't tie the retrain to Jarvis's lifetime")
    log.info("wake learning: retraining in the background (pid %d)", proc.pid)
    return proc
