"""Loads every speech model and times it on the bundled test clips.

    .venv\\Scripts\\python scripts\\bench_speech.py
"""
from __future__ import annotations

import sys
import time
import wave
from pathlib import Path

import numpy as np
import sherpa_onnx

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
from jarvis.config import final_dirs, load_config  # noqa: E402

cfg = load_config()
S = cfg["stt"]
STREAM_DIR = ROOT / S["streaming_dir"]
FINAL_DIR = final_dirs(S)[0]


def read_wav(path: Path) -> tuple[np.ndarray, int]:
    with wave.open(str(path)) as w:
        rate, n, ch = w.getframerate(), w.getnframes(), w.getnchannels()
        data = np.frombuffer(w.readframes(n), dtype=np.int16).astype(np.float32) / 32768
    return (data.reshape(-1, ch)[:, 0] if ch > 1 else data), rate


def ms(t: float) -> str:
    return f"{t * 1000:.0f} ms"


clip, rate = read_wav(STREAM_DIR / "test_wavs" / "0.wav")
print(f"test clip: {len(clip) / rate:.2f} s at {rate} Hz")

# ---- final pass: Parakeet TDT -------------------------------------------------
t = time.time()
final = sherpa_onnx.OfflineRecognizer.from_transducer(
    encoder=str(FINAL_DIR / "encoder.int8.onnx"), decoder=str(FINAL_DIR / "decoder.int8.onnx"),
    joiner=str(FINAL_DIR / "joiner.int8.onnx"), tokens=str(FINAL_DIR / "tokens.txt"),
    model_type="nemo_transducer", num_threads=S["threads"])
print(f"\nParakeet loaded in {ms(time.time() - t)}")
for label, audio in [("full clip", clip), ("first 3 s", clip[: 3 * rate])]:
    for _ in range(2):  # second run is the warm number
        st = final.create_stream()
        t = time.time()
        st.accept_waveform(rate, audio)
        final.decode_stream(st)
        dt = time.time() - t
    print(f"  {label} ({len(audio) / rate:.1f} s): {ms(dt)} -> {st.result.text!r}")

# ---- live partials: Nemotron streaming -------------------------------------
for model_type in ("nemo_transducer", ""):
    try:
        t = time.time()
        online = sherpa_onnx.OnlineRecognizer.from_transducer(
            tokens=str(STREAM_DIR / "tokens.txt"), encoder=str(STREAM_DIR / "encoder.int8.onnx"),
            decoder=str(STREAM_DIR / "decoder.int8.onnx"), joiner=str(STREAM_DIR / "joiner.int8.onnx"),
            num_threads=S["threads"], model_type=model_type)
        print(f"\nNemotron loaded (model_type={model_type!r}) in {ms(time.time() - t)}")
        break
    except Exception as e:
        print(f"\nNemotron model_type={model_type!r} failed: {e}")
else:
    raise SystemExit("no working model_type for the streaming model")

st = online.create_stream()
block = int(0.08 * rate)
worst, total, shown = 0.0, 0.0, []
for i in range(0, len(clip), block):
    t = time.time()
    st.accept_waveform(rate, clip[i:i + block])
    while online.is_ready(st):
        online.decode_stream(st)
    dt = time.time() - t
    worst, total = max(worst, dt), total + dt
    text = online.get_result(st)
    if text and (not shown or text != shown[-1]):
        shown.append(text)
st.input_finished()
while online.is_ready(st):
    online.decode_stream(st)
print(f"  per 80 ms block: avg {ms(total / (len(clip) / block))}, worst {ms(worst)}")
print(f"  partial updates: {len(shown)}; first three: {shown[:3]}")
print(f"  final streaming text: {online.get_result(st)!r}")

# ---- VAD -------------------------------------------------------------------
vcfg = sherpa_onnx.VadModelConfig()
vcfg.silero_vad.model = str(ROOT / "models" / "silero_vad.onnx")
vcfg.silero_vad.min_silence_duration = S["min_silence"]
vcfg.sample_rate = 16000
vad = sherpa_onnx.VoiceActivityDetector(vcfg, buffer_size_in_seconds=30)
padded = np.concatenate([np.zeros(rate, np.float32), clip, np.zeros(rate, np.float32)])
t = time.time()
for i in range(0, len(padded), 512):
    vad.accept_waveform(padded[i:i + 512])
vad.flush()
segs = []
while not vad.empty():
    segs.append((vad.front.start / rate, len(vad.front.samples) / rate))
    vad.pop()
print(f"\nVAD over {len(padded) / rate:.1f} s: {ms(time.time() - t)}; segments (start, length): "
      f"{[(round(a, 2), round(b, 2)) for a, b in segs]}")

# ---- voice ID ----------------------------------------------------------------
from jarvis.voiceid import VoiceID  # noqa: E402

vid = VoiceID(cfg["voice"])
for label, audio in [("1 s", clip[:rate]), ("4 s", clip[: 4 * rate])]:
    vid.embed(audio)
    t = time.time()
    e = vid.embed(audio)
    print(f"voice embedding ({label}): {ms(time.time() - t)}, dim {e.shape[0]}")
a, b = vid.embed(clip[: 3 * rate]), vid.embed(clip[3 * rate: 6 * rate])
other, _ = read_wav(STREAM_DIR / "test_wavs" / "1.wav")
c = vid.embed(other[: 3 * rate])
print(f"  same speaker, different 3 s parts: {np.dot(a, b):.3f}; different speaker: {np.dot(a, c):.3f}")

# ---- wake word ---------------------------------------------------------------
from livekit.wakeword import WakeWordModel  # noqa: E402

ww = WakeWordModel(models=[ROOT / cfg["wake"]["model"]])
t = time.time()
scores = [ww.predict(clip[i:i + 1280])["hey_jarvis"] for i in range(0, len(clip), 1280)]
print(f"\nwake word: {ms((time.time() - t) / len(scores))} per 80 ms frame; "
      f"max score on non-wake speech: {max(scores):.3f}")
