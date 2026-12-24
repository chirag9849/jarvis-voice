"""Keeps what Jarvis heard, so the hearing can be improved from real use.

Why (design note: "for the next few days, just collect all the recordings
that I say, along with what it's writing it as ... It has to capture it in a way that it
also captures what I actually meant, so that I can work on the recording after a few
days"): there's no test set of his real commands, and the names he uses are where the
speech models fail.

Per command that reached speech-to-text (real or not):
  data/voice_log/<day>/<id>.wav       the command audio exactly as the speech models got it
  data/voice_log/<day>/<id>_raw.wav   the mic before echo cancelling (only when it ran)
  data/voice_log/<day>/<id>_wake.wav  the ~2 s before it ("Hey Jarvis", or what woke it)
  data/voice_log/index.jsonl          one line: every hearing (Whisper, Whisper in Hindi,
                                      Parakeet, the streaming one), wake scores, whether
                                      it was dropped and why, and "after": the command
                                      just before it when that was under 30 s earlier
                                      (a retry usually says what he meant)
data/command_log.jsonl has the same id ("audio") with what Jarvis decided and did.
Nothing leaves the PC. At most MAX_MB, oldest days dropped first. Off: [stt] keep_audio.
"""
from __future__ import annotations

import json
import logging
import shutil
import threading
import time
import wave
from pathlib import Path

import numpy as np

from . import titlemask
from .config import DATA_DIR

log = logging.getLogger("jarvis")
FOLDER = DATA_DIR / "voice_log"
RATE = 16000
MAX_MB = 2000
RETRY_S = 30.0
TRIM_EVERY = 25          # check the size on the first save, then every 25th
LOG_MAX_BYTES = 20 * 1024 * 1024   # index.jsonl, command_log.jsonl: then moved to <name>.1


def rotate_if_big(path: Path, max_bytes: int | None = None) -> bool:
    """A line-per-entry log over max_bytes (LOG_MAX_BYTES) becomes <name>.1, replacing the
    older one, so it can't grow for ever (stress test 2026-11-18). Never raises. True if
    it moved."""
    max_bytes = LOG_MAX_BYTES if max_bytes is None else max_bytes
    try:
        if not path.is_file() or path.stat().st_size <= max_bytes:
            return False
        path.replace(path.with_name(path.name + ".1"))
    except FileNotFoundError:
        return False
    except OSError:
        log.debug("couldn't rotate %s", path, exc_info=True)
        return False
    log.info("%s was over %d MB; moved it to %s.1", path.name, max_bytes // (1024 * 1024),
             path.name)
    return True


def _write_wav(path: Path, audio: np.ndarray) -> None:
    with wave.open(str(path), "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(RATE)
        w.writeframes((np.clip(np.asarray(audio, np.float32), -1, 1) * 32767)
                      .astype(np.int16).tobytes())


class VoiceLog:
    def __init__(self, folder: Path | None = None, max_mb: float = MAX_MB,
                 clock=time.time, sync: bool = False):
        self.folder = Path(folder or FOLDER)
        self.max_mb = max_mb
        self.clock = clock
        self.sync = sync
        self._lock = threading.Lock()
        self._last: tuple[str, float] | None = None
        self._n = 0
        self._saves = 0

    def new_id(self) -> str:
        now = self.clock()
        with self._lock:
            self._n = (self._n + 1) % 1000
            return time.strftime("%Y%m%d-%H%M%S", time.localtime(now)) + f"-{self._n:03d}"

    def save(self, cid: str, audio: np.ndarray, info: dict, raw: np.ndarray | None = None,
             wake: np.ndarray | None = None) -> None:
        """Returns at once; the files are written on a background thread."""
        now = self.clock()
        with self._lock:
            after = self._last[0] if self._last and now - self._last[1] <= RETRY_S else None
            self._last = (cid, now)
        row = {"id": cid, "t": time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(now)),
               "after": after, "seconds": round(len(audio) / RATE, 2),
               "echo_cancelled": raw is not None, **info}
        job = (cid, np.array(audio, np.float32), None if raw is None else np.array(raw, np.float32),
               None if wake is None else np.array(wake, np.float32), row)
        if self.sync:
            self._write(*job)
        else:
            threading.Thread(target=self._write, args=job, daemon=True, name="voice-log").start()

    def _write(self, cid, audio, raw, wake, row) -> None:
        try:
            day = self.folder / cid[:8]
            day.mkdir(parents=True, exist_ok=True)
            _write_wav(day / f"{cid}.wav", audio)
            if raw is not None:
                _write_wav(day / f"{cid}_raw.wav", raw)
            if wake is not None and len(wake):
                _write_wav(day / f"{cid}_wake.wav", wake)
            # A code or a password he said: the sound stays, its words are not written (nor half of
            # them, to learn from).
            secret = titlemask.said(row) != row
            with self._lock:
                rotate_if_big(self.folder / "index.jsonl")
                if not secret:
                    with open(self.folder / "index.jsonl", "a", encoding="utf-8") as f:
                        f.write(json.dumps(row, ensure_ascii=False) + "\n")
                self._saves += 1
                if (self._saves - 1) % TRIM_EVERY == 0:
                    self._trim()
        except Exception:
            log.exception("couldn't keep the command's audio")

    @staticmethod
    def _size(folder: Path) -> int:
        total = 0
        for f in folder.glob("*.wav"):
            try:
                total += f.stat().st_size
            except OSError:
                pass
        return total

    def _trim(self) -> None:
        """Only the dated day folders (YYYYMMDD) count and go, oldest first; anything
        else in the folder (his labelled clips later, say) is never touched."""
        days = sorted(p for p in self.folder.iterdir()
                      if p.is_dir() and len(p.name) == 8 and p.name.isdigit())
        sizes = {d: self._size(d) for d in days}
        total = sum(sizes.values())
        while len(days) > 1 and total > self.max_mb * 1024 * 1024:
            d = days.pop(0)
            total -= sizes[d]
            shutil.rmtree(d, ignore_errors=True)
            log.info("voice log: over %d MB, dropped %s", self.max_mb, d.name)
