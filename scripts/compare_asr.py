"""Compares the streaming model's final text with Parakeet's (with and without
hotwords) on synthetic commands from both Windows voices.

    .venv\\Scripts\\python scripts\\compare_asr.py
"""
from __future__ import annotations

import sys
import tempfile
import time
from pathlib import Path

import numpy as np
import sherpa_onnx

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "scripts"))
from sim_listener import tts  # noqa: E402

from jarvis.config import final_dirs, load_config  # noqa: E402

PHRASES = [
    "play lofi hip hop on youtube",
    "play kesariya by arijit singh on spotify",
    "watch stranger things on netflix",
    "search youtube for cold coffee recipe",
    "open whatsapp chat with mom",
    "set volume to thirty",
    "open my thesis folder",
    "what's the weather in mumbai",
    "play tum hi ho",
    "next song",
]
HOTWORDS = ["LOFI", "ARIJIT SINGH", "KESARIYA", "SPOTIFY", "NETFLIX", "WHATSAPP", "YOUTUBE",
            "TUM HI HO", "JARVIS", "MUMBAI"]

cfg = load_config()["stt"]
sd_, fd = ROOT / cfg["streaming_dir"], final_dirs(cfg)[0]
online = sherpa_onnx.OnlineRecognizer.from_transducer(
    tokens=str(sd_ / "tokens.txt"), encoder=str(sd_ / "encoder.int8.onnx"),
    decoder=str(sd_ / "decoder.int8.onnx"), joiner=str(sd_ / "joiner.int8.onnx"),
    num_threads=4, model_type="nemo_transducer")


def parakeet(**kw):
    return sherpa_onnx.OfflineRecognizer.from_transducer(
        encoder=str(fd / "encoder.int8.onnx"), decoder=str(fd / "decoder.int8.onnx"),
        joiner=str(fd / "joiner.int8.onnx"), tokens=str(fd / "tokens.txt"),
        model_type="nemo_transducer", num_threads=4, **kw)


final_plain = parakeet()
hot_file = Path(tempfile.gettempdir()) / "jarvis_hotwords.txt"
hot_file.write_text("\n".join(HOTWORDS) + "\n", encoding="utf-8")
final_hot = None
if len(sys.argv) > 1:   # e.g. compare_asr.py bpe:<path to bpe.vocab>
    unit, _, vocab = sys.argv[1].partition(":")
    kw = {"decoding_method": "modified_beam_search", "hotwords_file": str(hot_file),
          "hotwords_score": 2.0, "modeling_unit": unit}
    if vocab:
        kw["bpe_vocab"] = vocab
    print("loading hotwords with", {k: v for k, v in kw.items() if k != "hotwords_file"}, flush=True)
    final_hot = parakeet(**kw)


def run_online(audio):
    st = online.create_stream()
    for i in range(0, len(audio), 1280):
        st.accept_waveform(16000, audio[i:i + 1280])
        while online.is_ready(st):
            online.decode_stream(st)
    st.accept_waveform(16000, np.zeros(16000, np.float32))
    st.input_finished()
    while online.is_ready(st):
        online.decode_stream(st)
    return online.get_result(st).strip()


def run_offline(rec, audio):
    st = rec.create_stream()
    st.accept_waveform(16000, audio)
    rec.decode_stream(st)
    return st.result.text.strip()


for voice in ("Microsoft David Desktop", "Microsoft Zira Desktop"):
    print(f"\n=== {voice} ===")
    for p in PHRASES:
        a = tts(p, voice)
        a = a * (0.9 / max(1e-6, float(np.abs(a).max())))
        t = time.time()
        plain = run_offline(final_plain, a)
        t_plain = (time.time() - t) * 1000
        hot = run_offline(final_hot, a) if final_hot else "-"
        print(f"said:      {p}\n  stream:  {run_online(a)}\n  parakeet:{plain}  ({t_plain:.0f} ms)"
              f"\n  +hotword:{hot}")
