"""Checks recordings for the things that wreck speech recognition: missing high
frequencies (narrowband / Bluetooth call mode), clipping, dropouts, heavy processing.

    .venv\\Scripts\\python scripts\\audio_health.py [wav files...]
"""
from __future__ import annotations

import sys
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
from jarvis.testaudio import read_wav, tts  # noqa: E402


def health(a: np.ndarray, rate: int = 16000) -> dict:
    spec = np.abs(np.fft.rfft(a * np.hanning(len(a)))) ** 2
    freqs = np.fft.rfftfreq(len(a), 1 / rate)
    total = spec[(freqs > 80)].sum() + 1e-12
    band = lambda lo, hi: spec[(freqs >= lo) & (freqs < hi)].sum() / total  # noqa: E731
    zero_runs = 0
    z = np.abs(a) < 1e-5
    run = 0
    for v in z:
        run = run + 1 if v else 0
        if run == 160:            # 10 ms of exact silence inside a clip = dropout / gating
            zero_runs += 1
    return {
        "peak": float(np.abs(a).max()),
        "clipped %": float(np.mean(np.abs(a) > 0.98) * 100),
        "energy 0-1k %": band(80, 1000) * 100,
        "1-3.4k %": band(1000, 3400) * 100,
        "3.4-5k %": band(3400, 5000) * 100,
        "5-8k %": band(5000, 8000) * 100,
        "10ms dead gaps": zero_runs,
    }


def show(label: str, a: np.ndarray) -> None:
    h = health(a)
    print(f"{label:28} " + "  ".join(f"{k} {v:5.1f}" if isinstance(v, float) else f"{k} {v}"
                                     for k, v in h.items()))


if __name__ == "__main__":
    files = [Path(p) for p in sys.argv[1:]] or sorted((ROOT / "data" / "enroll").glob("cmd_*.wav"))
    for f in files:
        show(f.name, read_wav(f))
    print("\nreference (clean synthetic speech):")
    show("Windows TTS voice", tts("Search YouTube for cricket highlights") * 0.5)
    for f in sorted((ROOT / "models").glob("*parakeet*/test_wavs/0.wav")):
        show("LibriSpeech studio clip", read_wav(f))
