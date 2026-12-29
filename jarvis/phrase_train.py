"""One recorded line: the take and its checks, for jarvis.control_voice_setup."""
from __future__ import annotations

import json
import re
import time
from pathlib import Path

import numpy as np

SHORTCUT_DIR = Path.home() / "Desktop" / "Jarvis_training"
RATE = 16000
BLOCK = 1280
WAIT_S = 10.0                 # for him to start speaking
MAX_LINE_S = 15.0             # one line at most
END_SILENCE_S = 1.0           # quiet that ends a line ("Hey Jarvis, ... open" may pause)
PRE_S = 0.6                   # kept before speech, like the live listener
TAIL_S = 0.4                  # kept after the last loud moment
MISSES_TO_STOP = 2            # lines in a row with no speech at all: he has stepped away


def take_line(rec, wait_s: float = WAIT_S, max_s: float = MAX_LINE_S,
              clock=time.monotonic) -> tuple[np.ndarray | None, dict]:
    """Record one line: from PRE_S before speech starts until the voice detector has
    heard END_SILENCE_S of quiet (rec.vad is set up with it). (clip or None, info):
    info["waited"] no speech in wait_s; info["cut_off"] still talking at max_s."""
    rec.vad.reset()
    blocks: list[np.ndarray] = []
    start = last = None
    t0 = clock()
    info: dict = {}
    while True:
        x = rec._read()
        blocks.append(x)
        rec.vad.accept_waveform(x)
        speaking = rec.vad.is_speech_detected()
        while not rec.vad.empty():
            rec.vad.pop()
        n = len(blocks) * BLOCK
        if speaking:
            if start is None:
                start = max(0, n - int(PRE_S * RATE))     # like enroll.take_command
            last = n
        elif start is not None:
            break
        if start is None and clock() - t0 > wait_s:
            return None, {"waited": True}
        if start is not None and (n - start) / RATE > max_s:
            info["cut_off"] = True
            break
    audio = np.concatenate(blocks)
    end = n if info.get("cut_off") else last
    return trim_end(audio[start:end]), info


def _frames(clip: np.ndarray, hop: int = 320) -> np.ndarray:
    k = len(clip) // hop
    if k == 0:
        return np.zeros(1, np.float32)
    return np.sqrt(np.mean(clip[:k * hop].reshape(k, hop) ** 2, axis=1))


def speech_span(clip: np.ndarray, hop: int = 320) -> tuple[int, int]:
    """(first, last+1) sample of the loud part: 20 ms frames at 10%+ of the loudest."""
    e = _frames(clip, hop)
    loud = np.nonzero(e >= 0.1 * e.max())[0] if e.max() > 0 else []
    if len(loud) == 0:
        return 0, 0
    return int(loud[0] * hop), int((loud[-1] + 1) * hop)


def trim_end(clip: np.ndarray) -> np.ndarray:
    """Keep TAIL_S after the last loud moment (the detector's 1 s of quiet isn't needed)."""
    if clip is None or len(clip) == 0:
        return clip
    _, end = speech_span(clip)
    return clip[:min(len(clip), end + int(TAIL_S * RATE))] if end else clip


def expected_seconds(text: str) -> float:
    return 0.33 * max(1, len(re.findall(r"[A-Za-z0-9']+", text)))


def check_take(clip: np.ndarray | None, text: str, info: dict) -> tuple[bool, str]:
    """(usable, what to tell him if not)."""
    if clip is None or len(clip) == 0:
        return False, "I didn't hear anything."
    peak = float(np.abs(clip).max())
    if peak < 0.03:
        return False, "That was too quiet. A bit louder, please."
    if float(np.mean(np.abs(clip) >= 0.985)) > 0.002:
        return False, "That was too loud (it clipped). A little softer."
    if info.get("cut_off"):
        return False, "That ran on too long."
    a, b = speech_span(clip)
    spoken = (b - a) / RATE
    want = expected_seconds(text)
    if spoken < max(0.3, 0.4 * want):
        return False, "That was cut short."
    if spoken > 2.5 * want + 2.0:
        return False, "That was much longer than the line."
    return True, ""


def make_recorder(cfg: dict):
    """enroll.Recorder on the configured mic, its voice detector waiting END_SILENCE_S
    (a pause after "Hey Jarvis," must not end the line)."""
    from .enroll import Recorder
    c = json.loads(json.dumps(cfg))
    c["stt"]["min_silence"] = END_SILENCE_S
    return Recorder(c)
