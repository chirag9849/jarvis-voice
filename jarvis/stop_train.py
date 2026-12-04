"""Training for the stop word: the owner says "terminate" 30 times and six look-alike
sentences, then Jarvis trains his own "terminate" detector (jarvis.stopword).

    .venv\\Scripts\\pythonw -m jarvis.stop_train          (desktop: "Jarvis Terminate Training")
    .venv\\Scripts\\python -m jarvis.stop_train --retrain (no recording: retrain from the
                                                         clips already saved)

About 2 minutes. Recordings stay on this PC in data/stop_train/. Jarvis must be off while
recording (same rule as wake training).
"""
from __future__ import annotations

import argparse
import json
import logging
import os
import threading
import time

from .config import load_config
from .overlay import Overlay
from .stopword import OUT
from .testaudio import write_wav
from .wake_train import _speech_ok

log = logging.getLogger("jarvis")
TAKES = 30
MAX_RUN_S = 15 * 60
TIPS = ["normally", "sharply, like you mean it", "a bit quieter", "a bit louder",
        "quickly", "from where you usually sit", "over your shoulder, looking away",
        "a little annoyed", "normally", "calmly"]
# Close to "terminate" but not it: the detector must stay quiet on these.
SENTENCES = [
    "Let me determine what to watch",
    "Open the terminal window",
    "We should nominate someone else",
    "Sorry, I'm a bit late today",
    "The seeds germinate in spring",
    "Turn it up to the maximum",
]


def run(ov: Overlay, cfg: dict) -> None:
    status = "Jarvis terminate training"
    total = TAKES + len(SENTENCES)
    try:
        ov.message("Starting terminate training…", status=status)
        from .enroll import Recorder
        rec = Recorder(cfg)
        rec.on_level = ov.level
        OUT.mkdir(parents=True, exist_ok=True)
        ov.message(f"You'll say \"terminate\" {TAKES} times, then {len(SENTENCES)} ordinary "
                   "sentences. About 2 minutes. Say it the way you'd stop Jarvis.",
                   status=status)
        time.sleep(6)
        for i in range(1, TAKES + 1):
            tip = TIPS[(i - 1) % len(TIPS)]
            for attempt in range(3):
                note = tip if attempt == 0 else "Didn't catch that. Once more, " + tip
                ov.prompt("Say  “terminate”", f"Terminate training  {i} / {total}", note)
                time.sleep(0.25)
                rec.flush()
                clip = rec.take_command(timeout=6)
                if _speech_ok(clip, 0.4, 2.5):
                    write_wav(OUT / f"pos_{i:02d}.wav", clip)
                    break
            ov.prompt("Say  “terminate”", f"Terminate training  {i} / {total}", "✓")
            time.sleep(0.2)
        for j, sentence in enumerate(SENTENCES, 1):
            n = TAKES + j
            for attempt in range(2):
                ov.prompt(f"Say  “{sentence}”", f"Terminate training  {n} / {total}",
                          "an ordinary sentence" if attempt == 0 else "Once more, please")
                time.sleep(0.25)
                rec.flush()
                clip = rec.take_command(timeout=9)
                if _speech_ok(clip, 0.8, 8):
                    write_wav(OUT / f"neg_{j:02d}.wav", clip)
                    break
            ov.prompt(f"Say  “{sentence}”", f"Terminate training  {n} / {total}", "✓")
            time.sleep(0.2)
        ov.thinking("Training your \"terminate\"… about a minute. You can step away.")
        from .stopword import train_and_report
        r = train_and_report(report=lambda s: ov.thinking(s))
        ov.message(f"Done. On recordings it hadn't heard it caught {r['caught']} of "
                   f"{r['held_out']} \"terminate\"s, with no false stops on your other talk. "
                   "It gets better as you use it. Start Jarvis to use it.", status=status)
        time.sleep(12)
    except Exception:
        log.exception("terminate training failed")
        ov.message("Terminate training failed. Details are in data/jarvis.log.",
                   status=status, error=True)
        time.sleep(6)
    finally:
        ov.hide().wait(1)
        ov.close()


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--retrain", action="store_true",
                    help="retrain from the saved recordings, no recording")
    args = ap.parse_args()
    from .app import JARVIS_MUTEX, SETUP_MUTEX, _claim, _is_running, _notice, _setup_logging
    _setup_logging()
    cfg = load_config()
    if args.retrain:
        from .stopword import train_and_report
        print(json.dumps(train_and_report(report=print), indent=2))
        return
    if _is_running(JARVIS_MUTEX):
        _notice(cfg, "Jarvis is running. Say \"Hey Jarvis, shut down\" first, then start "
                     "terminate training again.")
        return
    if not _claim(SETUP_MUTEX):
        _notice(cfg, "Voice setup or a training is already running. If you can't see its "
                     "box, it closes by itself within 25 minutes.")
        return
    guard = threading.Timer(MAX_RUN_S, lambda: os._exit(1))
    guard.daemon = True
    guard.start()
    ov = Overlay(cfg["overlay"])
    threading.Thread(target=run, args=(ov, cfg), daemon=True, name="stop-training").start()
    ov.run()
    os._exit(0)


if __name__ == "__main__":
    main()
