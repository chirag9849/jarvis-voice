"""Wake word training: the owner says "Hey Jarvis" 50 times and 12 ordinary sentences,
then Jarvis trains its own "Hey Jarvis" detector on them (jarvis.wakeword) and picks
its trigger level so it adds no false wakes over the stock model.

    .venv\\Scripts\\pythonw -m jarvis.wake_train            (desktop: "Jarvis Wake Training")
    .venv\\Scripts\\python -m jarvis.wake_train --retrain   (no recording: retrain from the
                                                           clips already saved)

Recordings stay on this PC in data/wake_train/. Jarvis must be off while recording
(it would hear "Hey Jarvis" fifty times).
"""
from __future__ import annotations

import argparse
import json
import logging
import os
import threading
import time
from pathlib import Path

import numpy as np

from . import micwatch
from .config import DATA_DIR, ROOT, load_config
from .overlay import Overlay
from .testaudio import read_wav, write_wav

log = logging.getLogger("jarvis")
OUT = DATA_DIR / "wake_train"
RETRAIN_MUTEX = "Local\\JarvisWakeRetrain"
TAKES = 50
MAX_RUN_S = 25 * 60
TIPS = ["normally", "a bit quieter", "a bit louder", "quickly", "slowly",
        "from where you usually sit", "casually, like mid-conversation", "normally",
        "looking away from the screen", "a little tired"]
# Ordinary speech, some of it close to "Hey Jarvis", so the detector learns what not
# to wake on.
SENTENCES = [
    "Hey, what's going on",
    "Harvest season starts next week",
    "Play something good on YouTube",
    "Hey guys, welcome back to the channel",
    "Did you see what Travis did yesterday",
    "There's a jar of pickles in the fridge",
    "The service at that place was really slow",
    "Hey, can you pass me that",
    "Abhi time nahi hai, baad mein karte hain",
    "The Davis Cup final is on tonight",
    "Open the window, it's too hot in here",
    "Hey, are you coming tonight or not",
]


def _speech_ok(clip: np.ndarray | None, lo: float, hi: float) -> bool:
    if clip is None or float(np.abs(clip).max()) < 0.01:
        return False
    return lo * 16000 <= len(clip) <= hi * 16000


def _stock_scorer(cfg: dict):
    """The stock LiveKit model, scored live-style over a recording, and its level."""
    from livekit.wakeword import WakeWordModel

    from .listener import light_onnx
    lk = WakeWordModel(models=[ROOT / cfg["wake"]["model"]], sess_options=light_onnx())
    name = lk.model_names[0]

    def stock(audio: np.ndarray) -> np.ndarray:
        lk.reset()
        return np.array([lk.predict(audio[i:i + 1280]).get(name, 0.0)
                         for i in range(0, len(audio) - 1279, 1280)])

    level = float(cfg["wake"]["threshold"])
    vp = DATA_DIR / "voiceprint.npz"
    if vp.exists():
        with np.load(vp) as d:                  # closed after reading (no file lock)
            if "wake_threshold" in d:
                level = float(d["wake_threshold"])
    return stock, level


def training_data() -> tuple[list, list, list, list]:
    """(positives, owner's ordinary talk, other speech for training, other speech for
    testing) from everything on disk: this tool's recordings, voice setup's, and the
    speech models' sample clips."""
    pos = [read_wav(f) for f in sorted(OUT.glob("pos_*.wav"))]
    pos += [read_wav(f) for f in sorted((DATA_DIR / "enroll").glob("wake_*.wav"))]
    pos += [read_wav(f) for f in sorted((DATA_DIR / "backup_nvidia_broadcast" / "enroll")
                                        .glob("wake_*.wav"))]
    talk = [read_wav(f) for f in sorted(OUT.glob("neg_*.wav"))]
    talk += [read_wav(f) for f in sorted((DATA_DIR / "enroll").glob("cmd_*.wav"))]
    talk += [read_wav(f) for f in sorted((DATA_DIR / "backup_nvidia_broadcast" / "enroll")
                                         .glob("cmd_*.wav"))]
    others = [read_wav(f) for d in sorted((ROOT / "models").glob("*/test_wavs"))
              for f in sorted(d.glob("*.wav")) if not f.name.startswith("8k")]
    return pos, talk, others[::2], others[1::2]


REPORT = OUT / "report.json"
# Times when the mic itself was broken, so nothing heard then is trusted for training
# (2026-11-20 16:37-18:01: the webcam mic sent only 63% of its samples; his "Hey Jarvis"
# came out as "Hey Douglas"). Written by scripts/build_wake_set.py:
# {"periods": [{"from": "2026-11-20 16:37:00", "to": "2026-11-20 18:01:00", "why": ...}]}
EXCLUDE_FILE = OUT / "exclude.json"


def bad_periods(path: Path | None = None) -> list[tuple[float, float]]:
    """(start, end) epoch seconds of the periods in exclude.json; [] if none."""
    try:
        data = json.loads(Path(path or EXCLUDE_FILE).read_text(encoding="utf-8"))
        out = []
        for p in data.get("periods", []):
            a = time.mktime(time.strptime(p["from"], "%Y-%m-%d %H:%M:%S"))
            b = time.mktime(time.strptime(p["to"], "%Y-%m-%d %H:%M:%S"))
            if b > a:
                out.append((a, b))
        return out
    except (OSError, ValueError, KeyError, TypeError, AttributeError):
        return []


def drop_bad_live(live: dict, periods: list[tuple[float, float]]) -> dict:
    """The live windows (jarvis.wakelearn) without those heard in a bad period."""
    if not periods:
        return live
    out = dict(live)
    for side in ("neg", "pos"):
        t = np.asarray(live[side + "_t"], np.float64)
        bad = np.zeros(len(t), bool)
        for a, b in periods:
            bad |= (t >= a) & (t < b)
        if bad.any():
            for k in ("", "_stock", "_s6", "_t"):
                out[side + k] = live[side + k][~bad]
            log.info("wake training: %d %s windows from a bad-mic period left out",
                     int(bad.sum()), side)
    return out


def _acceptable(new: dict, old: dict) -> tuple[bool, str]:
    """An automatic retrain replaces the model only if it isn't worse on held-out data."""
    if new["threshold"] >= 0.999 and new["caught"] == 0:
        return False, "no trigger level met the false-wake limits"
    if "false_wakes_talk" not in old:                  # old report from before this check
        return True, "first model with the talk check"
    ratio = lambda r: r["caught"] / max(1, r["held_out"])       # noqa: E731
    if ratio(new) < ratio(old) - 0.04:
        return False, f"catches fewer ({new['caught']}/{new['held_out']} vs "                       f"{old['caught']}/{old['held_out']})"
    # His wakes from real use too (2026-11-21: more talk clips made calibrate pick 0.999,
    # which still caught 267/323 recordings but only 65/159 real-use wakes, from 120).
    live = lambda r: r.get("live_caught", 0) / max(1, r.get("live_wakes", 0))   # noqa: E731
    if old.get("live_wakes") and new.get("live_wakes") and live(new) < live(old) - 0.08:
        return False, (f"catches fewer of his real-use wakes ({new['live_caught']}/"
                       f"{new['live_wakes']} vs {old['live_caught']}/{old['live_wakes']})")
    return True, "not worse on held-out recordings"


def train_and_report(cfg: dict, report=lambda s: None, auto: bool = False) -> dict:
    from . import wakeword
    from .wakelearn import load_live, note_attempt
    pos, talk, others_train, others_test = training_data()
    if len(pos) < 10:
        raise RuntimeError(f"only {len(pos)} recordings of 'Hey Jarvis'")
    live = drop_bad_live(load_live(), bad_periods())
    stock, level = _stock_scorer(cfg)
    t0 = time.monotonic()
    target = wakeword.MODEL_FILE.with_name("wake_personal_new.npz") if auto         else wakeword.MODEL_FILE
    result = wakeword.calibrate(pos, talk, others_train, others_test, stock, level,
                                live=live, report=report, save_to=target)
    result.update(recordings=len(pos), talk_recordings=len(talk),
                  seconds=round(time.monotonic() - t0), when=time.strftime("%Y-%m-%d %H:%M"),
                  automatic=auto)
    if auto:
        try:
            old = json.loads(REPORT.read_text(encoding="utf-8"))
        except Exception:
            old = {}
        ok, why = _acceptable(result, old)
        result["kept"], result["why"] = ok, why
        note_attempt(result=result)
        if not ok:
            target.unlink(missing_ok=True)
            log.info("wake retrain not used: %s", why)
            return result
        os.replace(target, wakeword.MODEL_FILE)
    OUT.mkdir(parents=True, exist_ok=True)
    REPORT.write_text(json.dumps(result, indent=2), encoding="utf-8")
    log.info("wake training: %s", result)
    return result


def run(ov: Overlay, cfg: dict) -> None:
    status = "Jarvis wake training"
    total = TAKES + len(SENTENCES)
    try:
        ov.message("Starting wake word training…", status=status)
        from .enroll import Recorder
        rec = Recorder(cfg)
        rec.on_level = ov.level
        OUT.mkdir(parents=True, exist_ok=True)
        ov.message(f"You'll say \"Hey Jarvis\" {TAKES} times, then {len(SENTENCES)} ordinary "
                   "sentences. About 4 minutes. Say it the way you'd call Jarvis.",
                   status=status)
        time.sleep(6)

        for i in range(1, TAKES + 1):
            tip = TIPS[(i - 1) % len(TIPS)]
            for attempt in range(3):
                note = tip if attempt == 0 else "Didn't catch that. Once more, " + tip
                ov.prompt("Say  “Hey Jarvis”", f"Wake training  {i} / {total}", note)
                time.sleep(0.25)
                rec.flush()
                clip = rec.take_command(timeout=6)
                if _speech_ok(clip, 0.7, 3.5):
                    write_wav(OUT / f"pos_{i:02d}.wav", clip)
                    done = "✓"
                    break
            else:
                done = "I didn't hear that one. Going on."
            ov.prompt("Say  “Hey Jarvis”", f"Wake training  {i} / {total}", done)
            time.sleep(0.2)

        for j, sentence in enumerate(SENTENCES, 1):
            n = TAKES + j
            for attempt in range(2):
                ov.prompt(f"Say  “{sentence}”", f"Wake training  {n} / {total}",
                          "an ordinary sentence" if attempt == 0 else "Once more, please")
                time.sleep(0.25)
                rec.flush()
                clip = rec.take_command(timeout=9)
                if _speech_ok(clip, 0.8, 8):
                    write_wav(OUT / f"neg_{j:02d}.wav", clip)
                    done = "✓"
                    break
            else:
                done = "I didn't hear that one. Going on."
            ov.prompt(f"Say  “{sentence}”", f"Wake training  {n} / {total}", done)
            time.sleep(0.2)

        ov.thinking("Training your \"Hey Jarvis\"… about 3 minutes. You can step away.")
        r = train_and_report(cfg, report=lambda s: ov.thinking(s))
        ov.message(f"Done. In the test I heard your \"Hey Jarvis\" {r['caught']} of "
                   f"{r['held_out']} times (before the training: {r['stock_caught']}). Start "
                   "Jarvis to use it.", status=status)
        time.sleep(12)
    except Exception as e:
        log.exception("wake training failed")
        ov.message(micwatch.setup_failed("The training", e), status=status,
                   error=True)
        time.sleep(15)
    finally:
        ov.hide().wait(1)
        ov.close()


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--retrain", action="store_true",
                    help="retrain from the saved recordings, no recording")
    ap.add_argument("--auto", action="store_true",
                    help="(started by Jarvis) keep the new model only if it isn't worse")
    args = ap.parse_args()
    from .app import JARVIS_MUTEX, SETUP_MUTEX, _claim, _is_running, _notice, _setup_logging
    _setup_logging()
    cfg = load_config()
    if args.retrain:
        if not _claim(RETRAIN_MUTEX):
            log.info("a wake retrain is already running")
            return
        guard = threading.Timer(MAX_RUN_S, lambda: os._exit(1))
        guard.daemon = True
        guard.start()
        try:
            print(json.dumps(train_and_report(cfg, report=print, auto=args.auto), indent=2))
        except Exception:
            log.exception("wake retrain failed")
        return
    if _is_running(JARVIS_MUTEX):
        _notice(cfg, "Jarvis is running. Say \"Hey Jarvis, shut down\" first, then start "
                     "wake training again.")
        return
    if not _claim(SETUP_MUTEX):
        _notice(cfg, "Voice setup or wake training is already running. If you can't see "
                     "its box, it closes by itself within 25 minutes.")
        return
    guard = threading.Timer(MAX_RUN_S, lambda: os._exit(1))
    guard.daemon = True
    guard.start()
    ov = Overlay(cfg["overlay"])
    threading.Thread(target=run, args=(ov, cfg), daemon=True, name="wake-training").start()
    ov.run()
    os._exit(0)


if __name__ == "__main__":
    main()
