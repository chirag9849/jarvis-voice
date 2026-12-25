"""Whisper (GPU server) vs the current recognisers on the owner's recordings with known
text. Start the server first (see jarvis/whisper.py for the command, without --request-path);
Jarvis's own server answers only Jarvis.

    .venv\\Scripts\\python scripts\\eval_whisper.py [--port 8766]
"""
from __future__ import annotations

import argparse
import io
import re
import sys
import time
import wave
from pathlib import Path

import numpy as np
import requests

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.stdout.reconfigure(encoding="utf-8", errors="replace")
from jarvis.config import DATA_DIR, final_dirs, load_config  # noqa: E402
from jarvis.enroll import COMMANDS  # noqa: E402
from jarvis.testaudio import read_wav  # noqa: E402
from jarvis.wake_train import SENTENCES  # noqa: E402

VOCAB = ("Jarvis, Netflix, Spotify, YouTube, WhatsApp, Brave, VLC, Arijit Singh, Kesariya, "
         "Sidemen, KSI, lofi, Hinglish.")


def words(t: str) -> list[str]:
    return re.findall(r"[a-z0-9']+", t.lower().replace("lo-fi", "lofi"))


def wer(ref: str, hyp: str) -> float:
    r, h = words(ref), words(hyp)
    d = np.arange(len(h) + 1)
    for i, rw in enumerate(r, 1):
        prev, d[0] = d[0], i
        for j, hw in enumerate(h, 1):
            cur = min(d[j] + 1, d[j - 1] + 1, prev + (rw != hw))
            prev, d[j] = d[j], cur
    return d[len(h)] / max(1, len(r))


def wav_bytes(a: np.ndarray) -> bytes:
    buf = io.BytesIO()
    with wave.open(buf, "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(16000)
        w.writeframes((np.clip(a, -1, 1) * 32767).astype(np.int16).tobytes())
    return buf.getvalue()


def whisper(url: str, a: np.ndarray, prompt: str | None) -> tuple[str, float]:
    data = {"response_format": "json", "temperature": "0.0"}
    if prompt:
        data["prompt"] = prompt
    t = time.monotonic()
    r = requests.post(url, files={"file": ("a.wav", wav_bytes(a), "audio/wav")}, data=data,
                      timeout=30)
    if r.status_code == 404:
        raise SystemExit(f"{url} is Jarvis's own whisper-server, which answers only Jarvis. "
                         "Start one by hand on another port and pass --port.")
    r.raise_for_status()
    return r.json().get("text", "").strip(), time.monotonic() - t


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--port", type=int, default=8766)
    args = ap.parse_args()
    url = f"http://127.0.0.1:{args.port}/inference"
    import sherpa_onnx

    cfg = load_config()
    fd = final_dirs(cfg["stt"])[0]
    final = sherpa_onnx.OfflineRecognizer.from_transducer(
        encoder=f"{fd}/encoder.int8.onnx", decoder=f"{fd}/decoder.int8.onnx",
        joiner=f"{fd}/joiner.int8.onnx", tokens=f"{fd}/tokens.txt",
        model_type="nemo_transducer", num_threads=4)

    def parakeet(a):
        peak = float(np.max(np.abs(a))) or 1.0
        s = final.create_stream()
        s.accept_waveform(16000, (a * min(20.0, 0.9 / peak)).astype(np.float32))
        final.decode_stream(s)
        return s.result.text.strip()

    sets = {
        "Lenovo mic, commands": [(DATA_DIR / "enroll" / f"cmd_{13 + i}.wav", c)
                                 for i, c in enumerate(COMMANDS)],
        "Lenovo mic, sentences": [(DATA_DIR / "wake_train" / f"neg_{i + 1:02d}.wav", t)
                                  for i, t in enumerate(SENTENCES)],
        "NVIDIA mic, commands": [(DATA_DIR / "backup_nvidia_broadcast" / "enroll"
                                  / f"cmd_{13 + i}.wav", c) for i, c in enumerate(COMMANDS)],
    }
    whisper(url, np.zeros(16000, np.float32), None)            # warm up
    totals = {}
    for name, items in sets.items():
        print(f"\n## {name}")
        for f, ref in items:
            if not f.exists():
                continue
            a = read_wav(f)
            hyps = {"parakeet": (parakeet(a), 0.0)}
            hyps["whisper"] = whisper(url, a, None)
            hyps["whisper+names"] = whisper(url, a, VOCAB)
            print(f"{ref!r}")
            for k, (h, dt) in hyps.items():
                e = wer(ref, h)
                t = totals.setdefault((name, k), [0.0, 0, 0, 0.0])
                t[0] += e
                t[1] += e == 0
                t[2] += 1
                t[3] += dt
                print(f"   {k:14} {e:4.2f} {dt * 1000:5.0f} ms  {h!r}")
    print("\n## Summary (mean word errors, perfect, ms per clip)")
    for (name, k), (e, ok, n, dt) in totals.items():
        print(f"  {name:24} {k:14} {e / n:5.2f}   {ok:2}/{n}   {dt / n * 1000:5.0f} ms")


if __name__ == "__main__":
    main()
