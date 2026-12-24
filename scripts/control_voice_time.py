"""How long the voice check of control mode takes on this PC (jarvis/control_voice.py).

    .venv\\Scripts\\python scripts\\control_voice_time.py

Prints three numbers, in milliseconds: the middle one, the 95th of 100, and the slowest of 40
goes at a made-up 4 s sound. Free and local; it reads no voice file, records and writes nothing.
"""
from __future__ import annotations

import sys
import time
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))


def report(embed, times: int = 40) -> None:
    sound = np.random.default_rng(0).normal(0, 0.05, 4 * 16000).astype(np.float32)
    took = []
    for _ in range(times):
        since = time.perf_counter()
        embed(sound)
        took.append((time.perf_counter() - since) * 1000)
    print(*(round(float(x)) for x in (np.median(took), np.percentile(took, 95), max(took))))


def model() -> Path | None:
    """The voice model of this folder, or of the Jarvis folder this copy lies in."""
    from jarvis.config import DEFAULTS
    name = DEFAULTS["voice"]["model"]
    return next((d / name for d in (ROOT, *ROOT.parents) if (d / name).is_file()), None)


def main() -> None:
    file = Path(sys.argv[1]) if len(sys.argv) > 1 else model()
    if file is None or not file.is_file():
        raise SystemExit("The voice model isn't here. Give its path: control_voice_time.py <file>")
    from jarvis.config import DEFAULTS
    from jarvis.voiceid import VoiceID
    report(VoiceID({**DEFAULTS["voice"], "model": str(file)}).embed)


if __name__ == "__main__":
    main()
