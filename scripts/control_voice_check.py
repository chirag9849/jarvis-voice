"""How well does the voice match for "allowed" (jarvis/control_voice.py) work on this PC?

    .venv\\Scripts\\python scripts\\control_voice_check.py [--limit 200]

Free and local, processor only. It reads clips already saved here, plays and records
nothing, writes nothing, and prints counts only (no words, names or file names).

Clips known to be his: the "terminate" takes (one word) and the phrase training lines (long).
Clips that are nearly all his, but nobody checked who spoke: the voice log's commands. Other
people: the few sample clips that come with the speech models. They were not recorded with
his microphone, so this can't show how someone in his own room would score.
"""
from __future__ import annotations

import argparse
import json
import random
import re
import sys
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from jarvis import control_voice as cv  # noqa: E402

BARS = (0.30, 0.40, 0.50, 0.55, 0.60, 0.65, 0.70)


def log_clips(folder: Path) -> tuple[list[Path], list[Path]]:
    """The voice log's commands that were acted on: (only the word "allowed", four words
    or more)."""
    one, many = [], []
    try:
        lines = (folder / "index.jsonl").read_text(encoding="utf-8").splitlines()
    except OSError:
        return one, many
    for line in lines:
        try:
            row = json.loads(line)
            cid, said = str(row["id"]), re.findall(r"\w+", str(row.get("heard") or "").lower())
        except (ValueError, KeyError, TypeError, AttributeError):
            continue
        if row.get("dropped") or not said:
            continue
        f = folder / cid[:8] / f"{cid}.wav"
        if set(said) == {"allowed"}:
            one.append(f)
        elif len(said) >= 4:
            many.append(f)
    return one, many


def groups(data: Path, models: Path) -> dict[str, list[Path]]:
    one, many = log_clips(data / "voice_log")
    return {
        'his, one word ("terminate")': sorted((data / "stop_train").glob("pos_*.wav")),
        "his, long lines (phrase training)": sorted((data / "phrase_train").glob("*/*.wav")),
        'voice log, only "allowed"': one,
        "voice log, four words or more": many,
        "other people, sample clips": [f for f in sorted(models.glob("*/test_wavs/*.wav"))
                                       if not f.name.startswith("8k")],
    }


def count(files: list[Path], voice, read, limit: int) -> dict:
    """Every clip is scored, short ones too, to show what one word would do."""
    out = {"clips": 0, "unread": 0, "enough speech": 0, "yes": 0, "unsure": 0, "no": 0,
           "bars": dict.fromkeys(BARS, 0)}
    if len(files) > limit:
        files = random.Random(0).sample(files, limit)
    for f in files:
        try:
            clip = cv._clip(read(f)[:int(cv.MAX_CLIP_S * cv.RATE)])
            clip, speech = cv.speech_in(clip)
            if not speech:
                raise ValueError
            score = float(voice.score_cmd(clip))
        except Exception:
            out["unread"] += 1
            continue
        out["clips"] += 1
        enough = speech >= cv.MIN_SPEECH_S
        out["enough speech"] += enough
        out[cv.answer(score if enough else None)] += 1
        for b in BARS:
            out["bars"][b] += score >= b
    return out


def setup_lines(cmd: np.ndarray) -> list[float]:
    """Each voice setup line against the others (the voiceprint holds them all)."""
    unit = lambda v: v / np.linalg.norm(v)  # noqa: E731
    return [float(unit(cmd[i]) @ unit(np.delete(cmd, i, axis=0).mean(axis=0)))
            for i in range(len(cmd))]


def main() -> None:
    ap = argparse.ArgumentParser(description="Counts how often the voice match says yes.")
    ap.add_argument("--limit", type=int, default=200, help="most clips per group")
    limit = max(1, ap.parse_args().limit)
    voice = cv._load()
    if voice is None or not voice.enrolled:
        raise SystemExit("No voice model or no voiceprint here: every answer is \"unsure\".")
    from jarvis.config import DATA_DIR
    from jarvis.testaudio import read_wav
    from jarvis.voiceid import VOICEPRINT
    with np.load(VOICEPRINT) as d:
        own = {"voice setup lines": setup_lines(d["cmd"])}
    if cv.own_lines(voice) is not None:
        with np.load(cv.LINES_FILE) as d:
            own["control voice setup lines"] = setup_lines(d["lines"])
    print(f"matched with the {list(own)[-1]}")
    bars = "  ".join(f"{b:.2f}" for b in BARS)
    print(f"yes from {cv.YES_AT}, no under {cv.NO_UNDER}, at least {cv.MIN_SPEECH_S} s of speech")
    print(f"clips that reach each score:  {bars}")
    for name, scores in own.items():
        print(f"{name} ({len(scores)}):  "
              + "  ".join(f"{sum(s >= b for s in scores):4d}" for b in BARS))
    for name, files in groups(DATA_DIR, ROOT / "models").items():
        r = count(files, voice, read_wav, limit)
        print(f"{name}: {r['clips']} clips, {r['unread']} unreadable, {r['enough speech']} long "
              f"enough; yes {r['yes']}, unsure {r['unsure']}, no {r['no']}")
        print("    reach:  " + "  ".join(f"{r['bars'][b]:4d}" for b in BARS))


if __name__ == "__main__":
    main()
