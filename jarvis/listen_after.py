""""Undo" or "try again" without "Hey Jarvis", right after a command that did something (owner, 29 Dec 2026).

Nothing is ducked, shown or logged while it listens. Each sentence is heard on this PC, and only a whole sentence
that jarvis.again.alone takes is a command; everything else is dropped. A video must never change anything: while the
PC plays, the sentence has to be a voice over that sound, and what the PC itself played is heard too and must not hold
such words."""
from __future__ import annotations

import logging

import numpy as np

from . import again
from .aec import StreamResampler
from .scribe import QUIET_PEAK
from .whisper import looks_made_up

log = logging.getLogger("jarvis")
AFTER_S = 15.0        # his own log: 46 of 51 redone commands started this soon (10 s: 36)
QUIET_S = 0.7         # silence on top of the voice detector's own before a sentence is over
MAX_S = 8.0           # longer talk is no "undo"
PC_LAG_S = 2.0        # the room hears the PC this much later at most (a Bluetooth speaker, a TV on HDMI)
PC_PEAK = 1e-3        # quieter than this is no sound


class Sentences:
    """The window's mic blocks, cut into whole sentences."""

    def __init__(self, now: float, block_s: float):
        self.until, self.block_s = now + AFTER_S, block_s
        self.lead, self.most = int(1.0 / block_s) + 1, int(MAX_S / block_s)     # kept from before the voice starts
        self.blocks, self.spoke, self.long = [], None, False

    def over(self, now: float) -> bool:
        """No new sentence starts now; one already begun is still heard out."""
        return now > self.until and (self.spoke is None or self.long)

    def step(self, x: np.ndarray, speaking: bool, now: float, playing: bool):
        """Once a sentence ends: (audio, when the voice was last heard, did the PC play from a second before it to
        now, when the audio begins). Else None."""
        self.blocks.append((x, playing))
        if speaking:
            self.spoke = now
        if self.spoke is None:
            del self.blocks[:-self.lead]
            return None
        if len(self.blocks) > self.most:
            self.long = True                 # its end must not pass for a sentence of its own
            del self.blocks[:-self.lead]
        if now - self.spoke < QUIET_S:
            return None
        got = None if self.long else (np.concatenate([b for b, _ in self.blocks]), self.spoke,
                                      any(p for _, p in self.blocks), now - len(self.blocks) * self.block_s)
        self.blocks, self.spoke, self.long = [], None, False
        return got


def pc_played(loop, began: float, now: float, playing: bool) -> list | None:
    """What the PC itself played around a sentence, at 16 kHz, one array for each output with sound. [] : it was silent.
    None: that can't be told (no loopback, or it missed or lags behind what the speakers show)."""
    if loop is None or not loop.ok:
        return None
    got = loop.sound(began - PC_LAG_S)
    loud = [(last, StreamResampler(rate)(x)) for last, rate, x in got if np.abs(x).max() > PC_PEAK]
    if playing and not any(last > now - 2.0 for last, _ in loud):
        return None
    return [x for _, x in loud]


def _loud(audio: np.ndarray) -> np.ndarray:
    return (audio * min(20.0, 0.9 / float(np.max(np.abs(audio))))).astype(np.float32)


def _local(lis, app, audio: np.ndarray) -> str:
    """The words, heard on this PC: Whisper's; the backup (loaded for it) only without Whisper."""
    wh = getattr(app, "whisper", None)
    if wh is not None and getattr(wh, "ready", False):
        try:
            text = wh.transcribe(audio)
            return "" if looks_made_up(text) else text
        except Exception as e:
            log.debug("after a command: whisper didn't answer (%s)", e)
    with lis._final_lock:
        return lis._hear_final(audio)


def hear(lis, app, audio: np.ndarray, rate: int, pc=()) -> tuple[str, str] | None:
    """(the command, its second hearing) if this sentence is an undo or a try again, else None. Heard on this PC;
    ElevenLabs is asked only for the words that came with a "try again". pc: what the PC played meanwhile."""
    if float(np.max(np.abs(audio))) < QUIET_PEAK:
        return None
    audio = _loud(audio)
    got, alt = again.alone(_local(lis, app, audio)), ""
    if got is None:
        return None
    if any(again.within(_local(lis, app, _loud(sound))) for sound in pc):
        log.info("after a command: the PC's own sound said that")
        return None
    with lis._voice_lock:                    # passes at once while the voice check is off (a design rule)
        score = lis.voice.score_cmd(audio)
    if not lis.voice.accept(score, 0.0, score, len(audio) / rate)[0]:
        return None
    sc = getattr(app, "scribe", None)
    if again.said(got) and sc is not None and not getattr(app, "dry_run", False):    # names come with it
        try:
            cloud = sc.transcribe(audio, sc.keyterms(getattr(app, "memory", None))).strip()
        except Exception as e:
            log.info("after a command: ElevenLabs didn't answer (%s)", e)
            cloud = ""
        if cloud:
            got, alt = again.alone(cloud), got
    return None if got is None else (got, alt)
