"""Voice setup: records the owner and sets the voice-ID and wake-word thresholds.

    .venv\\Scripts\\python -m jarvis.enroll

The box shows each phrase to say. Takes about two minutes. Recordings are kept
in data/enroll/ (local only) so the voiceprint can be rebuilt later.

How the threshold is picked: the owner's clips are scored leave-one-out, and
"other people" are approximated by the built-in Windows voices plus a few
LibriSpeech clips that ship with the speech models. Because Jarvis can't do
anything risky, the threshold leans toward accepting the owner.
"""
from __future__ import annotations

import argparse
import json
import logging
import os
import threading
import time
from collections import deque

import numpy as np
import sherpa_onnx
from livekit.wakeword import WakeWordModel

from . import micwatch
from .config import DATA_DIR, ROOT, final_dirs, load_config
from .listener import BLOCK, RATE, WAKE_CLIP_S, _path, find_input_device, light_onnx, open_mic
from .overlay import Overlay
from .testaudio import VOICES, read_wav, tts, write_wav
from .voiceid import VOICEPRINT, VoiceID, _unit

log = logging.getLogger("jarvis")

MAX_RUN_S = 15 * 60         # setup takes ~2-3 min; after this the process ends itself
WAKE_TIPS = ["normally", "normally", "a little quieter", "a little louder", "normally",
             "a bit quicker", "from where you usually sit", "normally", "a bit slower",
             "normally", "a little quieter", "normally"]
COMMANDS = [
    "Play some lofi music on Spotify",
    "Open my downloads folder",
    "Search YouTube for cricket highlights",
    "What's the weather like today",
    "Open WhatsApp",
    "Turn the volume down a bit",
    "Watch the next episode on Netflix",
    "Play Kesariya by Arijit Singh",
    "Open the Interstellar movie",
    "Remember that my movies are on the F drive",
]


class Recorder:
    def __init__(self, cfg: dict, stream=None):
        self.cfg = cfg
        self.wake = WakeWordModel(models=[_path(cfg["wake"]["model"])], sess_options=light_onnx())
        self.wake_name = self.wake.model_names[0]
        vcfg = sherpa_onnx.VadModelConfig()
        vcfg.silero_vad.model = _path("models/silero_vad.onnx")
        vcfg.silero_vad.min_silence_duration = float(cfg["stt"]["min_silence"])
        vcfg.silero_vad.min_speech_duration = 0.2
        vcfg.sample_rate = RATE
        self.vad = sherpa_onnx.VoiceActivityDetector(vcfg, buffer_size_in_seconds=30)
        if stream is None:
            stream = open_mic(*find_input_device(cfg["audio"]["device"]))
        self.stream = stream
        self.on_level = lambda v: None

    def _read(self) -> np.ndarray:
        data, _ = self.stream.read(BLOCK)
        x = data[:, 0].copy()
        self.on_level(float(np.sqrt(np.mean(x * x))) * 12)
        return x

    def flush(self) -> None:
        avail = getattr(self.stream, "read_available", 0)
        while avail >= BLOCK:
            self.stream.read(BLOCK)
            avail = self.stream.read_available

    def take_wake(self, timeout: float = 7.0) -> tuple[np.ndarray | None, float]:
        """The clip the live listener would have scored, at the wake model's peak."""
        ring: deque[np.ndarray] = deque(maxlen=int(WAKE_CLIP_S * RATE / BLOCK) + 1)
        self.wake.reset()
        self.vad.reset()
        best, best_clip, spoke = 0.0, None, False
        t0 = time.monotonic()
        while time.monotonic() - t0 < timeout:
            x = self._read()
            ring.append(x)
            s = self.wake.predict(x).get(self.wake_name, 0.0)
            if s > best:
                best, best_clip = s, np.concatenate(ring)
            self.vad.accept_waveform(x)
            if self.vad.is_speech_detected():
                spoke = True
            elif spoke:                                   # phrase finished
                break
        while not self.vad.empty():
            self.vad.pop()
        if not spoke:
            return None, best
        if best < 0.05:                                   # wake model never reacted
            best_clip = np.concatenate(ring)
        return best_clip, best

    def take_command(self, timeout: float = 9.0) -> np.ndarray | None:
        """Same cut as the live listener: from 0.6 s before speech to end of speech."""
        self.vad.reset()
        audio: list[np.ndarray] = []
        start = None
        t0 = time.monotonic()
        while time.monotonic() - t0 < timeout:
            x = self._read()
            audio.append(x)
            self.vad.accept_waveform(x)
            if self.vad.is_speech_detected():
                if start is None:
                    start = max(0, len(audio) * BLOCK - int(0.6 * RATE))
            elif start is not None:
                break
        while not self.vad.empty():
            self.vad.pop()
        if start is None:
            return None
        return np.concatenate(audio)[start:]


class _FeedStream:
    """Plays a clip into the Recorder as fast as possible, with the same faint
    noise floor the simulated mic has, so clips are cut exactly as live audio is."""

    read_available = 0

    def __init__(self, audio: np.ndarray):
        rng = np.random.default_rng(0)
        pad = lambda s: rng.normal(0, 0.0005, int(s * RATE)).astype(np.float32)  # noqa: E731
        self.buf = np.concatenate([pad(0.6), audio + rng.normal(0, 0.0005, len(audio))
                                   .astype(np.float32), pad(1.5)])

    def read(self, n: int):
        chunk, self.buf = self.buf[:n], self.buf[n:]
        if len(chunk) < n:
            chunk = np.concatenate([chunk, np.zeros(n - len(chunk), np.float32)])
        return chunk.reshape(-1, 1), False


def _impostor_clips(cfg: dict, skip_voice: str | None = None) -> tuple[list[np.ndarray], list[np.ndarray]]:
    """Other voices, cut by the same Recorder logic as the owner's clips."""
    rec = Recorder(cfg, _FeedStream(np.zeros(1, np.float32)))
    wake, cmd = [], []

    def cut_wake(a: np.ndarray) -> None:
        rec.stream = _FeedStream(a)
        clip, _ = rec.take_wake(timeout=30)
        if clip is not None:
            wake.append(clip)

    def cut_cmd(a: np.ndarray) -> None:
        rec.stream = _FeedStream(a)
        clip = rec.take_command(timeout=30)
        if clip is not None:
            cmd.append(clip)

    for v in VOICES:
        if v == skip_voice:
            continue
        cut_wake(tts("Hey Jarvis", v) * 0.5)
        for c in COMMANDS[:5]:
            cut_cmd(tts(c, v) * 0.5)
    seen = set()
    for d in (cfg["stt"]["streaming_dir"], *final_dirs(cfg["stt"])[:1]):
        for f in sorted((ROOT / d / "test_wavs").glob("*.wav")):
            a = read_wav(f)
            key = (len(a), round(float(a[:1000].sum()), 4))
            if f.name.startswith("8k") or key in seen:
                continue
            seen.add(key)
            cut_cmd(a[: 5 * RATE])
            cut_wake(a[: int(1.2 * RATE)])
    return wake, cmd


def calibrate(vid: VoiceID, wake_clips, cmd_clips, imp_wake, imp_cmd) -> dict:
    W = np.stack([vid.embed(c) for c in wake_clips])
    C = np.stack([vid.embed(c) for c in cmd_clips])
    wake_s = WAKE_CLIP_S

    def loo(E: np.ndarray) -> np.ndarray:
        out = []
        for i in range(len(E)):
            ref = _unit(np.delete(E, i, axis=0).mean(axis=0))
            out.append(float(np.dot(E[i], ref)))
        return np.array(out)

    own_w, own_c = loo(W), loo(C)
    own_fused = np.array([VoiceID.fuse(own_w[i % len(own_w)], wake_s, own_c[i],
                                       len(cmd_clips[i]) / RATE) for i in range(len(own_c))])
    w_ref, c_ref = _unit(W.mean(axis=0)), _unit(C.mean(axis=0))
    imp_w = np.array([float(np.dot(vid.embed(c), w_ref)) for c in imp_wake])
    imp_c = np.array([float(np.dot(vid.embed(c), c_ref)) for c in imp_cmd])
    imp_fused = np.array([VoiceID.fuse(imp_w[i % len(imp_w)], wake_s, imp_c[i],
                                       len(imp_cmd[i]) / RATE) for i in range(len(imp_c))])

    lo_owner, hi_imp = float(own_fused.min()), float(imp_fused.max())
    p10_owner = float(np.percentile(own_fused, 10))
    if lo_owner > hi_imp:
        # Clean gap: sit nearer the other voices, so the owner is rarely refused.
        threshold = hi_imp + 0.35 * (lo_owner - hi_imp)
        overlap = False
    else:
        # Overlap: split the difference, but never refuse more than ~10% of the owner.
        threshold = min((p10_owner + hi_imp) / 2, p10_owner)
        overlap = True
    # Early filter on the wake word alone: generous, only drops clear strangers.
    wake_floor = min(float(own_w.min()) - 0.2, float(imp_w.max()) + 0.05, threshold - 0.1)
    return {
        "W": W, "C": C, "threshold": threshold, "wake_floor": wake_floor, "overlap": overlap,
        "owner_fused_min": lo_owner, "owner_fused_median": float(np.median(own_fused)),
        "impostor_fused_max": hi_imp, "owner_wake_min": float(own_w.min()),
        "impostor_wake_max": float(imp_w.max()),
    }


def _read_npz(path) -> dict:
    """Every value of an .npz file, read into memory, with the file closed afterwards
    (an open NpzFile locks the file on Windows, so the voiceprint couldn't be rewritten)."""
    with np.load(path) as d:
        return {k: d[k] for k in d.files}


def recalibrate(cfg: dict, skip_voice: str | None = None) -> dict:
    """Rebuild the voiceprint and thresholds from data/enroll/*.wav."""
    d = DATA_DIR / "enroll"
    wake = [read_wav(f) for f in sorted(d.glob("wake_*.wav"))]
    cmd = [read_wav(f) for f in sorted(d.glob("cmd_*.wav"))]
    if len(wake) < 6 or len(cmd) < 5:
        raise SystemExit("Not enough recordings in data/enroll; run voice setup first.")
    vid = VoiceID(cfg["voice"])
    r = calibrate(vid, wake, cmd, *_impostor_clips(cfg, skip_voice))
    old = _read_npz(VOICEPRINT) if VOICEPRINT.exists() else {}
    VoiceID.save(list(r["W"]), list(r["C"]), r["threshold"], r["wake_floor"])
    if "wake_threshold" in old:
        np.savez(VOICEPRINT, **_read_npz(VOICEPRINT), wake_threshold=old["wake_threshold"])
    report = {k: round(v, 3) if isinstance(v, float) else v
              for k, v in r.items() if k not in ("W", "C")}
    rp = DATA_DIR / "voice_report.json"
    prev = json.loads(rp.read_text(encoding="utf-8")) if rp.exists() else {}
    prev.update(report)
    rp.write_text(json.dumps(prev, indent=2), encoding="utf-8")
    return report


def run(ov: Overlay, cfg: dict, stream, done: threading.Event) -> None:
    total = len(WAKE_TIPS) + len(COMMANDS)
    try:
        # The mic opens here, after the box is up, so a mic failure shows a message
        # instead of leaving an invisible process (see the mic test, 2026-11-17).
        ov.message("Starting voice setup…", status="Jarvis voice setup")
        rec = Recorder(cfg, stream)
        rec.on_level = ov.level
        enroll_dir = DATA_DIR / "enroll"
        enroll_dir.mkdir(parents=True, exist_ok=True)
        ov.message("Voice setup. Say each phrase when it appears, the way you'd normally "
                   "talk to Jarvis. About two minutes.", status="Jarvis voice setup")
        time.sleep(5)

        wake_clips, wake_scores = [], []
        for i, tip in enumerate(WAKE_TIPS, 1):
            for attempt in range(3):
                note = tip if attempt == 0 else "Didn't hear that. Once more, " + tip
                ov.prompt("Say  “Hey Jarvis”", f"Voice setup  {i} / {total}", note)
                time.sleep(0.3)
                rec.flush()
                clip, score = rec.take_wake()
                if clip is not None:
                    break
            if clip is None:
                continue
            wake_clips.append(clip)
            wake_scores.append(score)
            write_wav(enroll_dir / f"wake_{i:02d}.wav", clip)
            ov.prompt("Say  “Hey Jarvis”", f"Voice setup  {i} / {total}", "✓")
            time.sleep(0.35)

        cmd_clips = []
        for j, phrase in enumerate(COMMANDS, len(WAKE_TIPS) + 1):
            for attempt in range(3):
                note = None if attempt == 0 else "Didn't hear that. Once more."
                ov.prompt(f"Say  “{phrase}”", f"Voice setup  {j} / {total}", note)
                time.sleep(0.3)
                rec.flush()
                clip = rec.take_command()
                if clip is not None and len(clip) > 0.8 * RATE:
                    break
                clip = None
            if clip is None:
                continue
            cmd_clips.append(clip)
            write_wav(enroll_dir / f"cmd_{j:02d}.wav", clip)
            ov.prompt(f"Say  “{phrase}”", f"Voice setup  {j} / {total}", "✓")
            time.sleep(0.35)

        if len(wake_clips) < 6 or len(cmd_clips) < 5:
            ov.message("I couldn't hear you clearly enough. Sit closer to the microphone, in a quiet "
                       "room, and start this again.",
                       status="Jarvis voice setup", error=True)
            time.sleep(6)
            return

        ov.thinking("Saving your voice…")
        vid = VoiceID(cfg["voice"])
        imp_w, imp_c = _impostor_clips(cfg, getattr(rec.stream, "voice", None))
        r = calibrate(vid, wake_clips, cmd_clips, imp_w, imp_c)

        caught = sum(s >= cfg["wake"]["threshold"] for s in wake_scores)
        scores = np.array(wake_scores)
        wake_threshold = float(cfg["wake"]["threshold"])
        if caught < 0.8 * len(scores):
            # The stock threshold misses this voice too often. Lower it, but not
            # below 0.3; voice ID filters out other people anyway.
            wake_threshold = max(0.3, min(wake_threshold, float(np.percentile(scores, 20)) * 0.9))

        VoiceID.save(list(r["W"]), list(r["C"]), r["threshold"], r["wake_floor"])
        np.savez(VOICEPRINT, **_read_npz(VOICEPRINT), wake_threshold=np.float32(wake_threshold))
        report = {k: v for k, v in r.items() if k not in ("W", "C")}
        report.update({
            "wake_scores": [round(float(s), 3) for s in wake_scores],
            "wake_caught_at_default": int(caught), "wake_takes": len(wake_scores),
            "wake_threshold": wake_threshold, "commands": len(cmd_clips),
            "when": time.strftime("%Y-%m-%d %H:%M"),
        })
        (DATA_DIR / "voice_report.json").write_text(json.dumps(report, indent=2), encoding="utf-8")
        log.info("enrollment: %s", report)

        warn = " Another voice sounds close to yours, so someone else may get through." \
            if r["overlap"] else ""
        ov.message(f"Done. Your voice is saved. I heard your \"Hey Jarvis\" {caught} of "
                   f"{len(wake_scores)} times.{warn}",
                   status="Jarvis voice setup")
        time.sleep(6)
    except Exception as e:
        log.exception("voice setup failed")
        ov.message(micwatch.setup_failed("Voice setup", e),
                   status="Jarvis voice setup", error=True)
        time.sleep(15)
    finally:
        done.set()
        ov.hide().wait(1)
        ov.close()


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--simulate", metavar="VOICE",
                    help="test run: a Windows voice reads the phrases instead of the mic")
    ap.add_argument("--recalibrate", action="store_true",
                    help="rebuild thresholds from the saved recordings, no recording")
    ap.add_argument("--skip-voice", help=argparse.SUPPRESS)
    args = ap.parse_args()
    from .app import JARVIS_MUTEX, SETUP_MUTEX, _claim, _is_running, _notice, _setup_logging
    _setup_logging()
    cfg = load_config()
    if args.recalibrate:
        print(json.dumps(recalibrate(cfg, args.skip_voice), indent=2))
        return
    # Jarvis would hear "Hey Jarvis … open WhatsApp" during setup and act on it.
    if not args.simulate and _is_running(JARVIS_MUTEX):
        _notice(cfg, "Jarvis is running. Say \"Hey Jarvis, shut down\" first, then start "
                     "voice setup again.")
        return
    if not _claim(SETUP_MUTEX):
        _notice(cfg, "Voice setup or the mic test is already running. If you can't see its "
                     "box, it closes by itself within 15 minutes.")
        return
    # Safety net: never sit in the background holding the lock.
    guard = threading.Timer(MAX_RUN_S, lambda: os._exit(1))
    guard.daemon = True
    guard.start()
    ov = Overlay(cfg["overlay"])
    stream = _SimStream(args.simulate) if args.simulate else None
    done = threading.Event()
    threading.Thread(target=run, args=(ov, cfg, stream, done), daemon=True,
                     name="voice-setup").start()
    ov.run()
    os._exit(0)


class _SimStream:
    """Answers each prompt with synthetic speech, paced like a real mic."""

    def __init__(self, voice: str):
        self.voice = voice
        self.queue = deque(["Hey Jarvis"] * len(WAKE_TIPS) + COMMANDS)
        self.buf = np.zeros(0, np.float32)
        self.read_available = 0
        self.next_t = time.monotonic()
        self.idle = 0

    def read(self, n: int):
        self.next_t += n / RATE
        d = self.next_t - time.monotonic()
        if d > 0:
            time.sleep(d)
        if len(self.buf) < n:
            self.idle += 1
            if self.idle > 8 and self.queue:          # ~0.6 s after a prompt, "speak"
                self.idle = 0
                said = tts(self.queue.popleft(), self.voice) * 0.5
                self.buf = np.concatenate([self.buf, said, np.zeros(RATE, np.float32)])
        chunk = self.buf[:n]
        self.buf = self.buf[n:]
        if len(chunk) < n:
            chunk = np.concatenate([chunk, np.zeros(n - len(chunk), np.float32)])
        chunk = chunk + np.random.normal(0, 0.0005, n).astype(np.float32)
        return chunk.reshape(-1, 1), False


if __name__ == "__main__":
    main()
