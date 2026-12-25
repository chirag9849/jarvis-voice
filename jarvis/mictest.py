"""Mic test: records every microphone at once while the owner says five phrases,
then scores each mic on the wake word and on two speech models.

    .venv\\Scripts\\python -m jarvis.mictest

Recordings and the report go to data/mictest/ (local only).
"""
from __future__ import annotations

import json
import logging
import os
import re
import threading
import time

import numpy as np
import sherpa_onnx
import sounddevice as sd

from .config import DATA_DIR, ROOT, final_dirs, load_config
from .listener import open_mic
from .overlay import Overlay
from .testaudio import write_wav

log = logging.getLogger("jarvis")
RATE = 16000
SECONDS = 5.5
PHRASES = [
    "Hey Jarvis, play Kesariya by Arijit Singh",
    "Hey Jarvis, search YouTube for cricket highlights",
    "Hey Jarvis, open WhatsApp",
    "Hey Jarvis, turn the volume down a bit",
    "Hey Jarvis, watch the next episode on Netflix",
]
OUT = DATA_DIR / "mictest"
MAX_RUN_S = 5 * 60          # the test takes ~1.5 min; after this the process ends itself


def input_mics() -> list[tuple[int, str]]:
    wasapi = next(i for i, a in enumerate(sd.query_hostapis()) if a["name"] == "Windows WASAPI")
    return [(i, d["name"]) for i, d in enumerate(sd.query_devices())
            if d["max_input_channels"] > 0 and d["hostapi"] == wasapi]


class MultiRecorder:
    def __init__(self, mics: list[tuple[int, str]]):
        self.buf: dict[str, list[np.ndarray]] = {name: [] for _, name in mics}
        self.streams = []
        for idx, name in mics:
            try:
                self.streams.append(open_mic(idx, callback=self._cb(name)))
            except Exception:
                log.exception("mic test: couldn't open %s", name)
                self.buf.pop(name)

    def _cb(self, name):
        def cb(indata, frames, t, status):
            self.buf[name].append(indata[:, 0].copy())
        return cb

    def mark(self) -> dict[str, int]:
        return {n: len(b) for n, b in self.buf.items()}

    def since(self, mark: dict[str, int]) -> dict[str, np.ndarray]:
        return {n: np.concatenate(b[mark[n]:]) if len(b) > mark[n] else np.zeros(1, np.float32)
                for n, b in self.buf.items()}

    def level(self, name: str) -> float:
        b = self.buf.get(name)
        return float(np.sqrt(np.mean(b[-1] ** 2))) * 12 if b else 0.0

    def close(self) -> None:
        for s in self.streams:
            s.close()
        self.streams = []


def _words(t: str) -> list[str]:
    return re.findall(r"[a-z0-9']+", t.lower())


def _after_jarvis(text: str) -> str:
    """Drop the wake phrase from a transcript ("Hey Jarvis, open..." -> "open...")."""
    import difflib
    w = text.split()
    for i, word in enumerate(w[:4]):
        if difflib.SequenceMatcher(None, re.sub(r"\W", "", word.lower()), "jarvis").ratio() >= 0.6:
            return " ".join(w[i + 1:])
    return text


def _wer(ref: str, hyp: str) -> tuple[int, int]:
    r, h = _words(ref), _words(hyp)
    d = list(range(len(h) + 1))
    for i in range(1, len(r) + 1):
        prev, d[0] = d[0], i
        for j in range(1, len(h) + 1):
            cur = min(d[j] + 1, d[j - 1] + 1, prev + (r[i - 1] != h[j - 1]))
            prev, d[j] = d[j], cur
    return d[len(h)], len(r)


def _boost(a: np.ndarray) -> np.ndarray:
    return a * min(30.0, 0.9 / max(1e-6, float(np.abs(a).max())))


def score(cfg: dict, takes: dict[str, list[np.ndarray]]) -> dict:
    from livekit.wakeword import WakeWordModel
    ww = WakeWordModel(models=[ROOT / cfg["wake"]["model"]])
    fd = final_dirs(cfg["stt"])[0]
    parakeet = sherpa_onnx.OfflineRecognizer.from_transducer(
        encoder=str(fd / "encoder.int8.onnx"), decoder=str(fd / "decoder.int8.onnx"),
        joiner=str(fd / "joiner.int8.onnx"), tokens=str(fd / "tokens.txt"),
        model_type="nemo_transducer", num_threads=4)
    models = {"Parakeet": parakeet}
    qdir = next(ROOT.glob("models/sherpa-onnx-qwen3-asr-*"), None)
    if qdir:
        models["Qwen3-ASR"] = sherpa_onnx.OfflineRecognizer.from_qwen3_asr(
            conv_frontend=str(qdir / "conv_frontend.onnx"), encoder=str(qdir / "encoder.int8.onnx"),
            decoder=str(qdir / "decoder.int8.onnx"), tokenizer=str(qdir / "tokenizer"),
            num_threads=8, hotwords="Jarvis, Spotify, YouTube, WhatsApp, Netflix, Brave.")

    report = {}
    for mic, clips in takes.items():
        r = {"wake": [], "models": {m: {"errors": 0, "words": 0, "perfect": 0, "heard": []}
                                    for m in models}}
        for phrase, a in zip(PHRASES, clips):
            ww.reset()
            r["wake"].append(round(max((ww.predict(a[i:i + 1280]).get("hey_jarvis", 0)
                                        for i in range(0, len(a), 1280)), default=0.0), 3))
            ref = phrase.split(", ", 1)[1]
            for name, rec in models.items():
                st = rec.create_stream()
                st.accept_waveform(RATE, _boost(a))
                rec.decode_stream(st)
                heard = _after_jarvis(st.result.text.strip())
                e, n = _wer(ref, heard)
                m = r["models"][name]
                m["errors"] += e
                m["words"] += n
                m["perfect"] += e == 0
                m["heard"].append(heard)
        report[mic] = r
    return report


def run(ov: Overlay, cfg: dict) -> None:
    # Everything, including opening the mics, sits inside the try: on 2026-11-17 both
    # mics failed to start, the code crashed before the box appeared, and the process
    # stayed alive and invisible, so every later launch said "already open".
    rec = None
    try:
        ov.message("Starting the mic test…", status="Jarvis mic test")
        OUT.mkdir(parents=True, exist_ok=True)
        rec = MultiRecorder(input_mics())
        names = list(rec.buf)
        if not names:
            ov.message("Couldn't open any microphone. Close apps that might be using it "
                       "(a call, a recorder), then try again.", status="Jarvis mic test",
                       error=True)
            time.sleep(8)
            return
        main_mic = next((n for n in names if cfg["audio"]["device"].lower() in n.lower()),
                        names[0])
        takes: dict[str, list[np.ndarray]] = {n: [] for n in names}
        ov.message(f"Mic test. Say each phrase when it appears. Recording {len(names)} mics at once.",
                   status="Jarvis mic test")
        time.sleep(4)
        for i, phrase in enumerate(PHRASES, 1):
            ov.prompt(f"Say  “{phrase}”", f"Mic test  {i} / {len(PHRASES)}", "Recording…")
            mark = rec.mark()
            t0 = time.monotonic()
            while time.monotonic() - t0 < SECONDS:
                ov.level(rec.level(main_mic))
                time.sleep(0.05)
            for n, a in rec.since(mark).items():
                takes[n].append(a)
                safe = re.sub(r"[^\w]+", "_", n)[:40]
                write_wav(OUT / f"{safe}_{i}.wav", a)
            ov.prompt(f"Say  “{phrase}”", f"Mic test  {i} / {len(PHRASES)}", "✓")
            time.sleep(0.5)
        rec.close()
        ov.thinking("Comparing the mics…")
        report = score(cfg, takes)
        (OUT / "report.json").write_text(json.dumps(report, indent=2, ensure_ascii=False),
                                         encoding="utf-8")
        lines = []
        for mic, r in report.items():
            best = max(r["models"].items(), key=lambda kv: kv[1]["perfect"])
            wake = sum(s >= 0.3 for s in r["wake"])
            short = re.sub(r"\s*\(.*", "", mic)[:28]
            lines.append(f"{short}: understood {best[1]['perfect']}/5 ({best[0]}), "
                         f"wake word {wake}/5")
        log.info("mic test: %s", " | ".join(lines))
        ov.message("\n".join(lines) + "\nSaved. Tell Claude the test is done.",
                   status="Jarvis mic test")
        time.sleep(12)
    except Exception:
        log.exception("mic test failed")
        ov.message("Mic test failed. Details are in data/jarvis.log.", status="Jarvis mic test",
                   error=True)
        time.sleep(6)
    finally:
        if rec is not None:
            rec.close()
        ov.hide().wait(1)
        ov.close()


def main() -> None:
    from .app import JARVIS_MUTEX, SETUP_MUTEX, _claim, _is_running, _notice, _setup_logging
    _setup_logging()
    cfg = load_config()
    if _is_running(JARVIS_MUTEX):
        _notice(cfg, "Jarvis is running. Say \"Hey Jarvis, shut down\" first, then run the mic test.")
        return
    if not _claim(SETUP_MUTEX):
        _notice(cfg, "The mic test or voice setup is already running. If you can't see its "
                     "box, it closes by itself within 5 minutes.")
        return
    # Safety net: whatever happens, never sit in the background holding the lock.
    guard = threading.Timer(MAX_RUN_S, lambda: os._exit(1))
    guard.daemon = True
    guard.start()
    ov = Overlay(cfg["overlay"])
    threading.Thread(target=run, args=(ov, cfg), daemon=True, name="mictest").start()
    ov.run()
    os._exit(0)


if __name__ == "__main__":
    main()
