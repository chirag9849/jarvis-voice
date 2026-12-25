"""Scores every speech and wake-word candidate on the owner's own voice-setup recordings.

    .venv\\Scripts\\python scripts\\eval_candidates.py
"""
from __future__ import annotations

import io
import re
import subprocess
import sys
import time
import wave
from pathlib import Path

import numpy as np
import requests
import sherpa_onnx

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
sys.stdout.reconfigure(encoding="utf-8", errors="replace")
from jarvis.config import final_dirs, load_config  # noqa: E402
from jarvis.enroll import COMMANDS, WAKE_TIPS  # noqa: E402
from jarvis.testaudio import read_wav  # noqa: E402

cfg = load_config()
M = ROOT / "models"
E = ROOT / "data" / "enroll"
VOCAB = "Jarvis, Spotify, YouTube, WhatsApp, Netflix, Brave."
RATE = 16000

wake_clips = [(f.name, read_wav(f)) for f in sorted(E.glob("wake_*.wav"))]
cmd_clips = [(COMMANDS[int(f.stem[-2:]) - len(WAKE_TIPS) - 1], read_wav(f))
             for f in sorted(E.glob("cmd_*.wav"))]
negatives = [a for _, a in cmd_clips]
for d in M.glob("*/test_wavs"):
    for f in sorted(d.glob("*.wav")):
        a = read_wav(f)
        if len(a) > RATE and not f.name.startswith("8k"):
            negatives.append(a[: 6 * RATE])


def words(t: str) -> list[str]:
    t = t.lower().replace("wi-fi", "wifi")
    return re.findall(r"[a-z0-9']+", t)


def wer(ref: str, hyp: str) -> tuple[int, int]:
    r, h = words(ref), words(hyp)
    d = list(range(len(h) + 1))
    for i in range(1, len(r) + 1):
        prev, d[0] = d[0], i
        for j in range(1, len(h) + 1):
            cur = min(d[j] + 1, d[j - 1] + 1, prev + (r[i - 1] != h[j - 1]))
            prev, d[j] = d[j], cur
    return d[len(h)], len(r)


def boost(a: np.ndarray) -> np.ndarray:
    return a * min(30.0, 0.9 / max(1e-6, float(np.abs(a).max())))


def wav_bytes(a: np.ndarray) -> bytes:
    buf = io.BytesIO()
    with wave.open(buf, "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(RATE)
        w.writeframes((np.clip(a, -1, 1) * 32767).astype(np.int16).tobytes())
    return buf.getvalue()


# ---------------------------------------------------------------- speech models
def parakeet():
    fd = final_dirs(cfg["stt"])[0]
    rec = sherpa_onnx.OfflineRecognizer.from_transducer(
        encoder=str(fd / "encoder.int8.onnx"), decoder=str(fd / "decoder.int8.onnx"),
        joiner=str(fd / "joiner.int8.onnx"), tokens=str(fd / "tokens.txt"),
        model_type="nemo_transducer", num_threads=4)

    def run(a):
        st = rec.create_stream()
        st.accept_waveform(RATE, boost(a))
        rec.decode_stream(st)
        return st.result.text
    return run


def qwen(hotwords: str = ""):
    q = next(M.glob("sherpa-onnx-qwen3-asr-*"))
    rec = sherpa_onnx.OfflineRecognizer.from_qwen3_asr(
        conv_frontend=str(q / "conv_frontend.onnx"), encoder=str(q / "encoder.int8.onnx"),
        decoder=str(q / "decoder.int8.onnx"), tokenizer=str(q / "tokenizer"),
        num_threads=8, hotwords=hotwords)

    def run(a):
        st = rec.create_stream()
        st.accept_waveform(RATE, boost(a))
        rec.decode_stream(st)
        return st.result.text
    return run


class WhisperServer:
    def __init__(self):
        exe = next((ROOT / "runtime" / "whisper").rglob("whisper-server.exe"))
        self.proc = subprocess.Popen(
            [str(exe), "-m", str(M / "ggml-large-v3-turbo-q5_0.bin"), "--host", "127.0.0.1",
             "--port", "8766", "-l", "en", "-t", "4"],
            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
            creationflags=subprocess.CREATE_NO_WINDOW)
        for _ in range(120):
            try:
                if requests.get("http://127.0.0.1:8766/", timeout=1).status_code == 404:
                    self.stop()
                    raise SystemExit("Jarvis's own whisper-server holds port 8766: "
                                     "shut Jarvis down first")
                break
            except requests.RequestException:
                time.sleep(0.5)

    def run(self, a, prompt=VOCAB):
        r = requests.post("http://127.0.0.1:8766/inference", timeout=30,
                          files={"file": ("a.wav", wav_bytes(boost(a)), "audio/wav")},
                          data={"temperature": "0.0", "response_format": "json",
                                "prompt": prompt, "language": "en"})
        return r.json().get("text", "")

    def stop(self):
        self.proc.kill()


def score_asr(name, fn):
    fn(cmd_clips[0][1])                     # warm-up
    errs = total = 0
    t = time.time()
    rows = []
    for ref, a in cmd_clips:
        hyp = fn(a).strip()
        e, n = wer(ref, hyp)
        errs, total = errs + e, total + n
        rows.append((ref, hyp, e))
    dt = (time.time() - t) / len(cmd_clips)
    exact = sum(1 for _, _, e in rows if e == 0)
    print(f"\n### {name}: word error rate {errs / total:.0%}, {exact}/{len(rows)} perfect, "
          f"{dt * 1000:.0f} ms per command")
    for ref, hyp, e in rows:
        print(f"   {'OK ' if e == 0 else f'{e} x'} {ref!r:45} -> {hyp!r}")


# ---------------------------------------------------------------- wake words
def livekit_scores():
    from livekit.wakeword import WakeWordModel
    ww = WakeWordModel(models=[M / "hey_jarvis.onnx"])

    def best(a):
        ww.reset()
        x = np.concatenate([np.zeros(RATE, np.float32), a, np.zeros(RATE, np.float32)])
        return max(ww.predict(x[i:i + 1280]).get("hey_jarvis", 0) for i in range(0, len(x), 1280))
    return best


def oww_scores():
    from openwakeword.model import Model
    m = Model(wakeword_models=["hey_jarvis"], inference_framework="onnx")

    def best(a):
        m.reset()
        x = np.concatenate([np.zeros(RATE, np.float32), a, np.zeros(RATE, np.float32)])
        pcm = (np.clip(x, -1, 1) * 32767).astype(np.int16)
        s = 0.0
        for i in range(0, len(pcm) - 1280, 1280):
            s = max(s, max(m.predict(pcm[i:i + 1280]).values()))
        return s
    return best


def kws_detector(threshold: float, boost_score: float):
    k = next(M.glob("sherpa-onnx-kws-zipformer-gigaspeech-*"))
    import sentencepiece as spm
    sp = spm.SentencePieceProcessor(model_file=str(k / "bpe.model"))
    toks = [sp.encode(t, out_type=str) for t in ("HEY JARVIS", "JARVIS")]
    kw = k / "jarvis_keywords.txt"
    kw.write_text("\n".join(f"{' '.join(t)} :{boost_score} #{threshold}" for t in toks) + "\n",
                  encoding="utf-8")
    spotter = sherpa_onnx.KeywordSpotter(
        tokens=str(k / "tokens.txt"),
        encoder=str(k / "encoder-epoch-12-avg-2-chunk-16-left-64.int8.onnx"),
        decoder=str(k / "decoder-epoch-12-avg-2-chunk-16-left-64.int8.onnx"),
        joiner=str(k / "joiner-epoch-12-avg-2-chunk-16-left-64.int8.onnx"),
        keywords_file=str(kw), num_threads=2, keywords_threshold=threshold,
        keywords_score=boost_score)

    def hit(a):
        st = spotter.create_stream()
        x = np.concatenate([np.zeros(RATE // 2, np.float32), a, np.zeros(RATE, np.float32)])
        st.accept_waveform(RATE, x)
        found = False
        while spotter.is_ready(st):
            spotter.decode_stream(st)
            if spotter.get_result(st):
                found = True
                spotter.reset_stream(st)
        return 1.0 if found else 0.0
    return hit


def jarvis_in(text: str) -> bool:
    import difflib
    return any(difflib.SequenceMatcher(None, w, "jarvis").ratio() >= 0.66 for w in words(text))


def report_wake(name, fn, thresholds):
    pos = [fn(a) for _, a in wake_clips]
    neg = [fn(a) for a in negatives]
    print(f"\n### wake: {name}")
    print("   scores on your 12 takes:", " ".join(f"{s:.2f}" for s in pos))
    for t in thresholds:
        caught = sum(s >= t for s in pos)
        false = sum(s >= t for s in neg)
        print(f"   at {t:.2f}: caught {caught}/12, false alarms {false}/{len(neg)}")


if __name__ == "__main__" and "--kws" in sys.argv:
    for th in (0.25, 0.15, 0.08, 0.04):
        report_wake(f"sherpa KWS (threshold {th})", kws_detector(th, 2.0), [0.5])
    raise SystemExit

if __name__ == "__main__":
    print(f"{len(wake_clips)} wake takes, {len(cmd_clips)} commands, {len(negatives)} negative clips")
    score_asr("Parakeet TDT 0.6B (current, CPU)", parakeet())
    score_asr("Qwen3-ASR 0.6B (CPU)", qwen())
    score_asr("Qwen3-ASR 0.6B + app-name hotwords (CPU)", qwen(VOCAB))
    ws = WhisperServer()
    try:
        score_asr("Whisper large-v3-turbo q5 + app-name prompt (GPU)", ws.run)
        score_asr("Whisper large-v3-turbo q5, no prompt (GPU)", lambda a: ws.run(a, ""))
        report_wake("LiveKit hey_jarvis (current)", livekit_scores(), [0.5, 0.3, 0.1, 0.05])
        report_wake("openWakeWord hey_jarvis_v0.1", oww_scores(), [0.5, 0.3, 0.1, 0.05])
        for th in (0.25, 0.15, 0.08):
            report_wake(f"sherpa KWS (threshold {th})", kws_detector(th, 2.0), [0.5])
        report_wake("Whisper hears 'Jarvis' in the clip", lambda a: float(jarvis_in(ws.run(a))), [0.5])
    finally:
        ws.stop()
