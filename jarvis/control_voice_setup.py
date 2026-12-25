"""Voice setup for control mode: eight "allowed, ..." lines he reads from the box, so that
allowing a payment or a permanent delete rarely needs a repeat (jarvis.control_voice).

    .venv\\Scripts\\pythonw -m jarvis.control_voice_setup             (Desktop\\Jarvis_training\\
                                                    "Jarvis Control Voice Setup")
    .venv\\Scripts\\python -m jarvis.control_voice_setup --shortcut   (makes that shortcut)

About two minutes, with Jarvis off. Made-up names and amounts, half in Hinglish. A line that
is too quiet, too short or in another voice is asked again. The recorder and the checks of a
take are those of voice setup and phrase training (what he says is not checked).

- Only voice numbers are kept (data/control_voice.npz): no sound, no words. Git ignores it and
  it is on no list of files that are pushed.
- The normal voiceprint is only read, never changed. It is what proves the reader is him: a
  line under LIKE_HIM is another voice, and the eight together must reach SAME_AT or nothing is
  saved. (Public speakers, 2026-12-22: among 38 recorded alike, 0.4% of the sessions of
  someone else got that far; the speaker's own never fell under 0.90. His own ten setup lines,
  split in halves, match each other at 0.78 in the middle and 0.60 at the low end, so an
  unlucky session can be refused.)
- Two more lines, short like the real ones, are held back and scored as in real use. They are
  never recorded again to make them pass, and the bar (control_voice.YES_AT) never moves.
"""
from __future__ import annotations

import argparse
import logging
import os
import subprocess
import threading
import time
from pathlib import Path

import numpy as np

from . import control_voice as cv
from . import micwatch
from .config import ROOT, load_config
from .phrase_train import MISSES_TO_STOP, SHORTCUT_DIR, check_take, make_recorder, take_line

log = logging.getLogger("jarvis")

LINES = (
    "Allowed, pay five hundred rupees to Ramesh for the groceries",
    "Allowed, Ramesh ko paanch sau rupaye bhej do, groceries ke liye",
    "Allowed, delete the folder old invoices for good, all twelve files",
    "Allowed, purani photos wala folder hamesha ke liye delete kar do",
    "Allowed, transfer two thousand three hundred rupees to Sunita",
    "Allowed, Sunita ko do hazaar teen sau rupaye transfer kar do",
    "Allowed, buy the two tickets for Friday evening, nine hundred rupees",
    "Allowed, bijli ka bill bhar do, barah sau chalis rupaye",
)
HELD_BACK = (
    "Allowed, pay seven hundred rupees to Karan",
    "Allowed, Karan ko saat sau rupaye bhej do",
)
LIKE_HIM = 0.40       # one line against the voiceprint (his setup lines: 0.42 and up)
SAME_AT = 0.65        # the eight together against the voiceprint
TRIES = 3
MAX_LINE_S = 7.5      # control_voice takes 8 s at most
MAX_RUN_S = 15 * 60
STATUS = "Jarvis control voice setup"
SHORTCUT_NAME = "Jarvis Control Voice Setup"


def saved_voice():
    """The voice model with the normal voiceprint (never with this setup's own file)."""
    return cv._base()


def _unit(v: np.ndarray) -> np.ndarray:
    return v / max(float(np.linalg.norm(v)), 1e-9)


def _ask(ov, rec, text: str, where: str, judge, sleep, clock):
    """One line, up to TRIES takes. judge(clip) -> (result or None, what to tell him).
    (result or None, was anything heard)."""
    note, heard = None, False
    for attempt in range(TRIES):
        ov.prompt(f"Say  “{text}”", where, note)
        sleep(0.25)
        rec.flush()
        clip, info = take_line(rec, max_s=MAX_LINE_S, clock=clock)
        heard = heard or clip is not None
        ok, why = check_take(clip, text, info)
        got = None
        if ok:
            got, why = judge(clip)
        if got is not None:
            ov.prompt(f"Say  “{text}”", where, "✓")
            sleep(0.3)
            return got, True
        note = why + " Say it again."
    return None, heard


def _voice_of(voice, clip) -> tuple[np.ndarray | None, float]:
    """The voice numbers of a clip, cut as control_voice cuts it, and its seconds of speech."""
    clip = cv._clip(clip)
    if clip is None:
        return None, 0.0
    clip, speech = cv.speech_in(clip)
    if speech < cv.MIN_SPEECH_S:
        return None, speech
    v = _unit(np.asarray(voice.embed(clip), np.float32))
    return (v if np.isfinite(v).all() else None), speech


def save(lines: list[np.ndarray], model: str, voice: np.ndarray) -> None:
    """voice: the voiceprint they were checked against (own_lines). Written beside the old file first, so a crash never leaves half a file."""
    cv.LINES_FILE.parent.mkdir(exist_ok=True)
    tmp = cv.LINES_FILE.with_name("control_voice.new.npz")
    try:
        np.savez(tmp, lines=np.stack(lines), model=model, voice=np.asarray(voice, np.float32))
        os.replace(tmp, cv.LINES_FILE)
    finally:
        tmp.unlink(missing_ok=True)


def run(ov, cfg: dict, rec=None, voice=None, sleep=time.sleep, clock=time.monotonic) -> dict:
    """The session in the box. {"kept", "passed", "passed_before", "saved"}."""
    r = {"kept": 0, "passed": 0, "passed_before": 0, "saved": False}

    def end(text: str, error: bool = False) -> dict:
        ov.message(text, status=STATUS, error=error)
        sleep(12)
        return r
    try:
        ov.message("Starting control voice setup…", status=STATUS)
        voice = voice or saved_voice()
        if voice is None or not voice.enrolled:
            return end("Your normal voice isn't saved on this PC yet. Run Voice Setup first, "
                       "then this one.", error=True)
        if rec is None:
            rec = make_recorder(cfg)
            rec.on_level = ov.level
        total = len(LINES) + len(HELD_BACK)
        ov.message(f"You'll read {total} lines, about two minutes. Say each one the way you "
                   "would allow a payment. Nothing is paid or deleted.", status=STATUS)
        sleep(6)

        def judge(clip):
            v, speech = _voice_of(voice, clip)
            if v is None:
                return None, "That was too short." if speech < cv.MIN_SPEECH_S else \
                    "That didn't come through."
            if not float(v @ voice.cmd_ref) >= LIKE_HIM:
                return None, "That sounded like another voice."
            return v, ""

        kept, misses = [], 0
        for i, text in enumerate(LINES, 1):
            v, heard = _ask(ov, rec, text, f"Line {i} of {total}", judge, sleep, clock)
            if v is not None:
                kept.append(v)
            misses = 0 if heard else misses + 1
            if misses >= MISSES_TO_STOP:
                return end("No speech for a while, so I stopped. Nothing was saved.")
        r["kept"] = len(kept)
        if len(kept) < cv.MIN_LINES:
            return end(f"Only {len(kept)} of the {len(LINES)} lines were clear and sounded like "
                       "your saved voice. Nothing was saved. Try again closer to the mic.",
                       error=True)
        ref = _unit(np.mean(kept, axis=0))
        if not float(ref @ voice.cmd_ref) >= SAME_AT:
            return end("Together the lines didn't match your saved voice closely enough. "
                       "Nothing was saved. If it was you, run Voice Setup again, then this one.",
                       error=True)

        for i, text in enumerate(HELD_BACK, len(LINES) + 1):
            # Too little speech or a poor match is the result, not a reason to ask again.
            got, _ = _ask(ov, rec, text, f"Test line {i} of {total}",
                          lambda clip: ((_voice_of(voice, clip)[0],), ""), sleep, clock)
            v = got[0] if got else None
            if v is not None:
                r["passed"] += cv.answer(float(v @ ref)) == "yes"
                r["passed_before"] += cv.answer(float(v @ voice.cmd_ref)) == "yes"
        n = len(HELD_BACK)
        log.info("control voice setup: %d lines, test lines passed %d of %d (before: %d)",
                 len(kept), r["passed"], n, r["passed_before"])
        if r["passed"] < r["passed_before"]:
            return end(f"The new lines did worse than your saved voice ({r['passed']} of {n} test "
                       f"lines passed, {r['passed_before']} with the saved one). Nothing was "
                       "saved.")
        save(kept, Path(voice.cfg["model"]).name, voice.cmd_ref)
        r["saved"] = True
        if r["passed"] == n:
            return end("Done. Both test lines passed as your voice, so repeats should be rare. "
                       "You can start Jarvis now.")
        return end(f"Saved, but only {r['passed']} of the {n} test lines passed as your voice. "
                   "Jarvis will still ask you to repeat often. The bar stays where it is, to "
                   "keep others out. Try again closer to the mic, in a quiet room.")
    except Exception as e:
        log.exception("control voice setup failed")
        what = "Your lines are saved." if r["saved"] else "Nothing was saved."
        ov.message(f"{micwatch.setup_failed('Voice setup', e)} {what}",
                   status=STATUS, error=True)
        sleep(15)
        return r
    finally:
        ov.hide().wait(1)
        ov.close()


def make_shortcut() -> Path:
    """Desktop\\Jarvis_training\\Jarvis Control Voice Setup.lnk, as phrase_train makes its own."""
    SHORTCUT_DIR.mkdir(parents=True, exist_ok=True)
    lnk = SHORTCUT_DIR / f"{SHORTCUT_NAME}.lnk"
    q = lambda p: str(p).replace("'", "''")          # noqa: E731
    exe, ico = ROOT / ".venv" / "Scripts" / "pythonw.exe", ROOT / "assets" / "jarvis.ico"
    ps = (f"$s = (New-Object -ComObject WScript.Shell).CreateShortcut('{q(lnk)}'); "
          f"$s.TargetPath = '{q(exe)}'; "
          "$s.Arguments = '-m jarvis.control_voice_setup'; "
          f"$s.WorkingDirectory = '{q(ROOT)}'; "
          f"$s.IconLocation = '{q(ico)},0'; "
          "$s.Description = 'Read 10 lines so only your voice can allow payments and "
          "permanent deletes'; $s.Save()")
    subprocess.run(["powershell", "-NoProfile", "-Command", ps], check=True,
                   creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    return lnk


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--shortcut", action="store_true",
                    help="make the Jarvis_training shortcut and stop")
    if ap.parse_args().shortcut:
        print(make_shortcut())
        return
    from .app import JARVIS_MUTEX, SETUP_MUTEX, _claim, _is_running, _notice, _setup_logging
    _setup_logging()
    cfg = load_config()
    if _is_running(JARVIS_MUTEX):
        _notice(cfg, "Jarvis is running. Say \"Hey Jarvis, shut down\" first, then start "
                     "control voice setup again.")
        return
    if not _claim(SETUP_MUTEX):
        _notice(cfg, "Voice setup or a training is already running. If you can't see its "
                     "box, it closes by itself within 30 minutes.")
        return
    guard = threading.Timer(MAX_RUN_S, lambda: os._exit(1))
    guard.daemon = True
    guard.start()
    from .overlay import Overlay
    ov = Overlay(cfg["overlay"])
    threading.Thread(target=run, args=(ov, cfg), daemon=True,
                     name="control-voice-setup").start()
    ov.run()
    os._exit(0)


if __name__ == "__main__":
    main()
