"""Control mode: was it his voice that said "allowed"? (design note: "Only my voice")

`his_voice(audio, seconds)` answers "yes", "unsure" or "no" for one short clip. It is asked
only when he allows a payment or a permanent delete, and only "yes" lets that step run. It
uses the voice ID Jarvis already has (jarvis.voiceid: the CAM++ model on the processor, his
voiceprint from voice setup). The general voice check (a design rule) stays off and is not used.

One word is never enough. Measured 2026-12-22 with this model:
- His own short commands scored -0.01 to 0.31 against his voiceprint (2026-11-17), and
  strangers' 0.7 s clips reach 0.35. No bar parts them, so a clip with less than
  MIN_SPEECH_S of real speech is "unsure" without being scored. He says the longer line
  shown in the box ("allowed, pay five hundred to Ramesh").
- Against his voiceprint, 78 public speakers (14,273 clips of 0.5 to 4 s) never passed 0.35.
  But they were recorded elsewhere. Among 38 Indian speakers recorded alike and scored
  against each other (11,000 tries of 2.5 s), 5.6 in 1,000 passed 0.60 and 1.4 in 1,000
  passed 0.65. Someone in his own room is that harder case, so the bar is 0.65.
- His ten setup lines, each scored against the other nine, pass 0.65 in 4 of 10. So he will
  often be asked to repeat until voice setup is done again with longer lines. Never lower the
  bar to make him pass (his message 335). scripts/control_voice_check.py measures it on his PC.

He can record a short setup of his own for this check (jarvis.control_voice_setup, 2026-12-22):
eight "allowed, ..." lines in data/control_voice.npz. With that file a clip is matched with
those lines instead of the ten from voice setup, at the same bar; without it, or when it is
damaged, nothing changes. The normal voiceprint must be there either way and is only read.

It can't tell a recording or a copy of his voice from him. The loopback check covers sound
from this PC's own speakers only, and a clip where he talks and someone else says "allowed"
is judged as a whole.

Call it from a worker thread, never the microphone's: it takes at most WAIT_S (control_allow.whose
does, so that "terminate" ends the wait and the box says "Checking your voice"). It has its own
copy of the model, so it never holds the listener's lock, and the "terminate" ear runs on.
Call `warm()` when control mode opens (loading takes 1 to 2 s; until then: "unsure").
The clip stays in memory. The log gets the answer and the score, nothing else.
"""
from __future__ import annotations

import logging
import math
import threading
from pathlib import Path

import numpy as np

from .config import DATA_DIR

log = logging.getLogger("jarvis")

RATE = 16000
YES_AT = 0.65         # see above; never lower it to make a clip pass
NO_UNDER = 0.30       # his setup lines never scored under 0.42
MIN_SPEECH_S = 1.2    # real speech, pauses not counted (a word is 0.2 to 0.7, the line about 1.5)
MAX_CLIP_S = 8.0      # longer holds other talk too
WAIT_S = 2.0          # 0.1 to 0.3 s as a rule; on a busy PC a 3 s clip took up to 2 (measured 22 Dec 2026)
LEAD_S, TAIL_S = 0.6, 0.5     # kept around the speech, as voice setup cut its clips
FRAME = RATE // 50            # 20 ms
LINES_FILE = DATA_DIR / "control_voice.npz"     # voice numbers only, no sound; never pushed
MIN_LINES = 6
SAME_PRINT = 0.9999           # the same voiceprint read again; a new setup gives another
QUIET = 0.001                 # a frame under this is silence, however quiet the rest

_state = threading.Lock()     # guards the two below, held for an instant only
_voice = None
_loading: threading.Thread | None = None
_scoring = threading.Lock()   # one clip at a time (sherpa-onnx isn't thread-safe)


def _base():
    """The voice ID with its own model, or None when the model file isn't there (the
    library can end the whole program over a missing file)."""
    from .config import ROOT, load_config
    cfg = load_config()["voice"]
    model = Path(cfg["model"])
    if not (model if model.is_absolute() else ROOT / model).is_file():
        return None
    from .voiceid import VoiceID
    return VoiceID(cfg)


def missing() -> bool:
    """Is there no voice saved on this PC, so that no clip can ever be his? (The model file alone knows nobody.)"""
    from . import voiceid
    return not voiceid.VOICEPRINT.exists()


def own_lines(voice) -> np.ndarray | None:
    """The average voice of his "allowed" lines, or None: no file, damaged, made with another
    model, or read before he did voice setup again (they were checked against the voiceprint he
    had then)."""
    try:
        with np.load(LINES_FILE, allow_pickle=False) as d:
            lines, model = np.array(d["lines"], np.float32), str(d["model"])
            made_with = np.array(d["voice"], np.float32) if "voice" in d else None
        size = np.linalg.norm(lines, axis=1)
        if model != Path(voice.cfg["model"]).name or len(lines) < MIN_LINES or \
                lines.shape[1:] != voice.cmd_ref.shape or not np.isfinite(lines).all() or \
                size.min() < 1e-6:
            return None
        if made_with is None:       # a file from before 22 Dec 2026: only its age can tell
            from . import voiceid
            if voiceid.VOICEPRINT.exists() and \
                    LINES_FILE.stat().st_mtime < voiceid.VOICEPRINT.stat().st_mtime:
                return None
        elif not float(made_with @ voice.cmd_ref) >= SAME_PRINT * np.linalg.norm(made_with) * \
                np.linalg.norm(voice.cmd_ref):
            return None
        mean = (lines / size[:, None]).mean(axis=0)
        return mean / np.linalg.norm(mean)
    except Exception:
        return None


def _load():
    """The voice ID this check uses. It is our own copy, so nobody else sees his lines."""
    voice = _base()
    if voice is not None and voice.enrolled:
        ref = own_lines(voice)
        if ref is not None:
            voice.cmd_ref = ref
    return voice


def _load_step() -> None:
    global _voice, _loading
    got = None
    try:
        got = _load()
    except Exception:       # no voice ID = "unsure"
        pass
    with _state:
        if _loading is threading.current_thread():      # not forgotten meanwhile
            _voice, _loading = got, None


def warm(wait: bool = False) -> None:
    """Load the model in the background, once."""
    global _loading
    with _state:
        if _voice is not None:
            return
        th = _loading
        if th is None:
            th = _loading = threading.Thread(target=_load_step, daemon=True,
                                             name="control-voice-load")
            th.start()
    if wait:
        th.join()


def forget() -> None:
    """Drop the loaded model and voiceprint (control mode closed, or voice setup redone)."""
    global _voice, _loading
    with _state:
        _voice = _loading = None


def _clip(audio) -> np.ndarray | None:
    """Our own mono copy at -1..1, or None when it isn't sound."""
    if not isinstance(audio, np.ndarray) or audio.ndim != 1 or not len(audio) \
            or len(audio) > MAX_CLIP_S * RATE:
        return None
    if audio.dtype.kind == "i":
        out = audio.astype(np.float32) / float(np.iinfo(audio.dtype).max)
    elif audio.dtype.kind == "f":
        out = np.array(audio, np.float32)
    else:
        return None
    return out if np.isfinite(out).all() else None


def speech_in(clip: np.ndarray) -> tuple[np.ndarray, float]:
    """The clip cut close around its speech, and the seconds of real speech in it (frames
    within 20 dB of the loud ones). Undercounts quiet sounds, which is the safe side."""
    n = len(clip) // FRAME
    if n == 0:
        return clip[:0], 0.0
    loud = np.sqrt((clip[:n * FRAME].reshape(n, FRAME) ** 2).mean(axis=1))
    on = np.flatnonzero(loud >= max(QUIET, 0.1 * float(np.percentile(loud, 95))))
    if not len(on):
        return clip[:0], 0.0
    a = max(0, on[0] * FRAME - int(LEAD_S * RATE))
    b = (on[-1] + 1) * FRAME + int(TAIL_S * RATE)
    return clip[a:b], len(on) * FRAME / RATE


def _score(audio, seconds) -> float | None:
    """The match with his voiceprint, or None whenever there is no honest number."""
    try:
        seconds = float(seconds)
    except (TypeError, ValueError):
        return None
    clip = _clip(audio)
    if clip is None or not seconds >= MIN_SPEECH_S:      # also catches nan
        return None
    clip, speech = speech_in(clip)
    if speech < MIN_SPEECH_S:
        return None
    with _state:
        voice = _voice
    if voice is None:
        warm()
        return None
    if not voice.enrolled:              # VoiceID scores 1.0 without a voiceprint
        return None
    if not _scoring.acquire(blocking=False):
        return None
    box: list = []

    def work() -> None:
        try:
            box.append(voice.score_cmd(clip))
        except Exception:
            pass
        finally:
            _scoring.release()
    try:
        th = threading.Thread(target=work, daemon=True, name="control-voice")
        th.start()
    except BaseException:
        _scoring.release()
        raise
    th.join(WAIT_S)
    got = box[0] if box else None
    if isinstance(got, bool) or not isinstance(got, (int, float, np.floating)):
        return None
    got = float(got)
    return got if math.isfinite(got) and -1.001 <= got <= 1.001 else None


def answer(score: float | None) -> str:
    if score is None:
        return "unsure"
    return "yes" if score >= YES_AT else "no" if score < NO_UNDER else "unsure"


def his_voice(audio, seconds) -> str:
    """Does this clip (16 kHz mono, `seconds` long as the caller measured it) match his
    voiceprint? "yes" | "unsure" | "no". Anything missing or odd is "unsure"."""
    try:
        score = _score(audio, seconds)
    except Exception:
        score = None
    out = answer(score)
    log.info("allowed, his voice: %s (%s)", out,
             "no score" if score is None else f"score {score:.2f}")
    return out
