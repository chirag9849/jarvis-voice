"""Speaker verification: is this the owner's voice?

Uses a WeSpeaker CAM++ model through sherpa-onnx (CPU, no PyTorch). Enrollment
stores one embedding per recorded clip in data/voiceprint.npz:
  wake  clips of the owner saying "Hey Jarvis"
  cmd   clips of the owner saying ordinary commands

A clip's score is its cosine similarity to the average enrolled embedding of
the same kind. The wake clip is short (about 1 s), so on its own it only
filters out clear strangers; the final decision fuses it with the longer
command clip, weighted by duration.
"""
from __future__ import annotations

import logging
from pathlib import Path

import numpy as np
import sherpa_onnx

from .config import DATA_DIR, ROOT

log = logging.getLogger("jarvis")
RATE = 16000
VOICEPRINT = DATA_DIR / "voiceprint.npz"


def _unit(v: np.ndarray) -> np.ndarray:
    n = np.linalg.norm(v)
    return v / n if n > 0 else v


class VoiceID:
    def __init__(self, cfg: dict):
        self.cfg = cfg
        model = Path(cfg["model"])
        if not model.is_absolute():
            model = ROOT / model
        self.extractor = sherpa_onnx.SpeakerEmbeddingExtractor(
            sherpa_onnx.SpeakerEmbeddingExtractorConfig(model=str(model), num_threads=2,
                                                        provider="cpu"))
        self.wake_ref: np.ndarray | None = None
        self.cmd_ref: np.ndarray | None = None
        self.threshold = float(cfg["threshold"])
        self.wake_floor = float(cfg["wake_floor"])
        self.wake_threshold: float | None = None   # set by enrollment if the default misses
        self.load()

    # ---- enrollment ---------------------------------------------------------

    @property
    def enrolled(self) -> bool:
        return self.wake_ref is not None and self.cmd_ref is not None

    def load(self) -> None:
        """Thresholds measured at enrollment win over config.toml, unless the
        config sets voice.threshold_override."""
        try:
            self._read_print()
        except Exception:
            # A damaged file ended every start ("Couldn't load the speech models"). With the
            # voice check on it still does: never open to everyone instead (2026-12-25).
            if self.cfg.get("enabled", True):
                raise
            self.wake_ref = self.cmd_ref = None
            log.warning("voice id: %s is damaged; not used", VOICEPRINT, exc_info=True)
        if "threshold_override" in self.cfg:
            self.threshold = float(self.cfg["threshold_override"])
        log.info("voice id: enrolled=%s threshold=%.3f wake_floor=%.3f",
                 self.enrolled, self.threshold, self.wake_floor)

    def _read_print(self) -> None:
        if VOICEPRINT.exists():
            with np.load(VOICEPRINT) as d:      # closed after reading (no file lock)
                self.wake_ref = _unit(d["wake"].mean(axis=0))
                self.cmd_ref = _unit(d["cmd"].mean(axis=0))
                if "threshold" in d and "threshold_override" not in self.cfg:
                    self.threshold = float(d["threshold"])
                    self.wake_floor = float(d["wake_floor"])
                if "wake_threshold" in d:
                    self.wake_threshold = float(d["wake_threshold"])

    @staticmethod
    def save(wake: list[np.ndarray], cmd: list[np.ndarray], threshold: float,
             wake_floor: float) -> None:
        DATA_DIR.mkdir(exist_ok=True)
        np.savez(VOICEPRINT, wake=np.stack(wake), cmd=np.stack(cmd),
                 threshold=np.float32(threshold), wake_floor=np.float32(wake_floor))

    # ---- scoring --------------------------------------------------------------

    def embed(self, samples: np.ndarray) -> np.ndarray:
        stream = self.extractor.create_stream()
        stream.accept_waveform(sample_rate=RATE, waveform=samples.astype(np.float32))
        stream.input_finished()
        return _unit(np.asarray(self.extractor.compute(stream), dtype=np.float32))

    def score_wake(self, samples: np.ndarray) -> float:
        if self.wake_ref is None:
            return 1.0
        return float(np.dot(self.embed(samples), self.wake_ref))

    def score_cmd(self, samples: np.ndarray) -> float:
        if self.cmd_ref is None:
            return 1.0
        return float(np.dot(self.embed(samples), self.cmd_ref))

    def wake_is_plausible(self, wake_score: float, pc_playing: bool = False,
                          by_personal: bool = False) -> bool:
        """Cheap early filter: drop clear strangers before showing the box. While the
        PC is playing sound, voices from videos and songs are the usual strangers, so
        the bar is higher (owner 0.63-0.84 vs YouTube voices 0.55-0.57 on 2026-11-17)."""
        if not self.enrolled:
            return True
        if pc_playing:
            if by_personal and not self.cfg["enabled"]:
                # The detector trained on the owner's own "Hey Jarvis" caught it, which
                # already says it's him (2026-11-17: his wake over a video scored 0.57
                # here and was dropped). Voice check off (a design rule), so nothing else applies.
                return True
            # Applies even with the owner-voice check turned off (a design rule): while a video
            # plays, its voices are the strangers, and "Hey Jarvis" now pauses straight away.
            return wake_score >= float(self.cfg.get("floor_while_playing", 0.6))
        if not self.cfg["enabled"]:
            return True
        return wake_score >= self.wake_floor

    # "Hey Jarvis" is the same phrase every time, which makes its score far more
    # telling than the free-form command's, so it gets most of the weight.
    WAKE_WEIGHT = 0.65

    @classmethod
    def fuse(cls, wake_score: float, wake_s: float, cmd_score: float, cmd_s: float) -> float:
        # Very short commands give noisy embeddings; lean on the wake word for those.
        w = cls.WAKE_WEIGHT if cmd_s >= 1.5 else 0.85
        return w * wake_score + (1 - w) * cmd_score

    def accept(self, wake_score: float, wake_s: float, cmd_score: float,
               cmd_s: float) -> tuple[bool, float]:
        if not self.enrolled or not self.cfg["enabled"]:
            return True, 1.0
        fused = self.fuse(wake_score, wake_s, cmd_score, cmd_s)
        # A strong match on "Hey Jarvis" is enough on its own: short commands in other
        # words drag the fused score down (2026-11-17: the owner's "play Tum Hi Ho" had
        # wake 0.84 but command 0.11, fused 0.58, and was dropped).
        strong = wake_score >= float(self.cfg.get("strong_wake", 0.75))
        return fused >= self.threshold or strong, fused

    def probably_owner(self, wake_score: float) -> bool:
        """Rejected, but close enough that it was likely the owner: worth saying so."""
        return wake_score >= float(self.cfg.get("floor_while_playing", 0.6))
