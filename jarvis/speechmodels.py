"""Loads the two big speech models (the live one and Parakeet) for jarvis.listener.

On its own so a start can begin with it (app.main, 2026-12-25): they take longest (4 s) and
don't hold Python up, but inside listener.py they waited up to 2 s for all its imports."""
from __future__ import annotations

import logging
import re
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import sherpa_onnx

from .config import ROOT, final_dirs

log = logging.getLogger("jarvis")
HOTWORDS_SHERPA = (2, 0, 4)       # older ones: beam search drops words, "<unk>" names pass


def _path(p: str) -> str:
    q = Path(p)
    return str(q if q.is_absolute() else ROOT / q)


def _sherpa_version() -> tuple:
    return tuple(int(x) for x in re.findall(r"\d+", sherpa_onnx.__version__)[:3])


def start_models(stt: dict) -> tuple:
    """Both load beside everything else from here (5.8 s one after the other, 3.4 s together,
    2026-12-25). (what loads them, streaming, final, when), for Listener(models=...)."""
    part = SpeechModels()
    part.stt = stt
    t0 = time.monotonic()
    pool = ThreadPoolExecutor(2, thread_name_prefix="stt-load")
    online, final = pool.submit(part._load_online), pool.submit(part._load_final)
    pool.shutdown(wait=False)
    return part, online, final, t0


class SpeechModels:
    """The loaders; jarvis.listener.Listener is one."""
    _pieces: set | None = None       # the model's word pieces; None = no hotwords

    def _load_online(self):
        d = _path(self.stt["streaming_dir"])
        return sherpa_onnx.OnlineRecognizer.from_transducer(
            tokens=f"{d}/tokens.txt", encoder=f"{d}/encoder.int8.onnx",
            decoder=f"{d}/decoder.int8.onnx", joiner=f"{d}/joiner.int8.onnx",
            num_threads=int(self.stt["threads"]), model_type="nemo_transducer")

    def _load_final(self):
        """Parakeet v3 with his names as hotwords; without them on an older sherpa-onnx;
        v2 when v3 is missing or does not load (2026-12-25). One model in memory at a time."""
        tries = []
        wanted = Path(_path(self.stt["final_dir"]))
        for d in final_dirs(self.stt):
            if d != wanted and not tries:
                log.warning("speech-to-text: %s is not there or not complete", wanted.name)
            if self.stt.get("final_hotwords") and (d / "bpe.vocab").is_file() \
                    and _sherpa_version() >= HOTWORDS_SHERPA:
                tries.append((d, True))
            tries.append((d, False))
        error: Exception = FileNotFoundError("no complete Parakeet model folder")
        for d, hot in tries:
            try:
                final = self._open_final(d, hot)
            except Exception as e:
                error = e
                log.warning("speech-to-text: %s%s didn't load (%s); trying the next one",
                            d.name, " with hotwords" if hot else "", e)
                continue
            log.info("speech-to-text: %s, hotwords %s", d.name, "on" if hot else "off")
            return final
        raise error

    def _open_final(self, d: Path, hot: bool):
        # The settings file switches off onnxruntime's memory pattern: 266 MB less, the
        # same words and speed (2026-12-25). A missing file would end the whole process.
        cfg = _path("jarvis/parakeet_ort.cfg")
        beam = {"decoding_method": "modified_beam_search", "modeling_unit": "bpe",
                "bpe_vocab": f"{d}/bpe.vocab"} if hot else {}
        final = sherpa_onnx.OfflineRecognizer.from_transducer(
            encoder=f"{d}/encoder.int8.onnx", decoder=f"{d}/decoder.int8.onnx",
            joiner=f"{d}/joiner.int8.onnx", tokens=f"{d}/tokens.txt",
            model_type="nemo_transducer", num_threads=int(self.stt["threads"]),
            provider=f"cpu:{cfg}" if Path(cfg).exists() else "cpu", **beam)
        self._pieces = None
        if hot:
            with open(f"{d}/tokens.txt", encoding="utf-8") as f:
                self._pieces = {line.rsplit(" ", 1)[0] for line in f}
        return final
