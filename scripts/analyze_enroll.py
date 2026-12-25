"""Checks the owner's voice-setup recordings: mic level, wake-word scores and how well
each speech model transcribes the known phrases, with and without volume boost.

    .venv\\Scripts\\python scripts\\analyze_enroll.py
"""
from __future__ import annotations

import sys
from pathlib import Path

import numpy as np
import sherpa_onnx

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
sys.stdout.reconfigure(encoding="utf-8", errors="replace")
from jarvis.config import final_dirs, load_config  # noqa: E402
from jarvis.enroll import COMMANDS, WAKE_TIPS  # noqa: E402
from jarvis.testaudio import read_wav  # noqa: E402

cfg = load_config()
E = ROOT / "data" / "enroll"
S = cfg["stt"]
sd_, fd = ROOT / S["streaming_dir"], final_dirs(S)[0]
online = sherpa_onnx.OnlineRecognizer.from_transducer(
    tokens=str(sd_ / "tokens.txt"), encoder=str(sd_ / "encoder.int8.onnx"),
    decoder=str(sd_ / "decoder.int8.onnx"), joiner=str(sd_ / "joiner.int8.onnx"),
    num_threads=4, model_type="nemo_transducer")
final = sherpa_onnx.OfflineRecognizer.from_transducer(
    encoder=str(fd / "encoder.int8.onnx"), decoder=str(fd / "decoder.int8.onnx"),
    joiner=str(fd / "joiner.int8.onnx"), tokens=str(fd / "tokens.txt"),
    model_type="nemo_transducer", num_threads=4)
from livekit.wakeword import WakeWordModel  # noqa: E402
ww = WakeWordModel(models=[ROOT / cfg["wake"]["model"]])


def stream_text(a: np.ndarray) -> str:
    st = online.create_stream()
    for i in range(0, len(a), 1280):
        st.accept_waveform(16000, a[i:i + 1280])
        while online.is_ready(st):
            online.decode_stream(st)
    st.accept_waveform(16000, np.zeros(8000, np.float32))
    st.input_finished()
    while online.is_ready(st):
        online.decode_stream(st)
    return online.get_result(st).strip()


def final_text(a: np.ndarray) -> str:
    st = final.create_stream()
    st.accept_waveform(16000, a)
    final.decode_stream(st)
    return st.result.text.strip()


def boost(a: np.ndarray) -> np.ndarray:
    return a * min(30.0, 0.9 / max(1e-6, float(np.abs(a).max())))


def wake_score(a: np.ndarray) -> float:
    ww.reset()
    pad = np.zeros(16000, np.float32)
    x = np.concatenate([pad, a, pad])
    return max(ww.predict(x[i:i + 1280]).get("hey_jarvis", 0) for i in range(0, len(x), 1280))


print("=== mic level ===")
for f in sorted(E.glob("*.wav"))[:3] + sorted(E.glob("cmd_*.wav"))[:3]:
    a = read_wav(f)
    print(f"  {f.name}: peak {np.abs(a).max():.3f}  rms {np.sqrt(np.mean(a * a)):.4f}  {len(a) / 16000:.1f}s")

print("\n=== wake word: as recorded vs volume boosted ===")
for f in sorted(E.glob("wake_*.wav")):
    a = read_wav(f)
    print(f"  {f.name} ({WAKE_TIPS[int(f.stem[-2:]) - 1]:>26}): raw {wake_score(a):.3f}  boosted {wake_score(boost(a)):.3f}  peak {np.abs(a).max():.3f}")

print("\n=== commands: what each model heard ===")
for f in sorted(E.glob("cmd_*.wav")):
    a = read_wav(f)
    said = COMMANDS[int(f.stem[-2:]) - len(WAKE_TIPS) - 1]
    print(f"  said:            {said}")
    print(f"    live, raw:     {stream_text(a)}")
    print(f"    live, boosted: {stream_text(boost(a))}")
    print(f"    final, raw:    {final_text(a)}")
    print(f"    final, boost:  {final_text(boost(a))}")
