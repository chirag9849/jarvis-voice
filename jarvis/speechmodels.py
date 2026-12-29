"""The local speech models, none of them in memory while the cloud does the hearing (29 Dec 2026).

Parakeet (~700 MB) is the backup: loaded when the cloud hearing fails and Whisper has no words, let go again some
minutes later. The streaming model (~740 MB) is loaded only while control mode is on, whose words come from it.
"terminate" is heard by a small keyword spotter (jarvis.stopword.SpokenStop). Loading both took 1,440 MB."""
from __future__ import annotations

import logging
import re
import threading
import time
from pathlib import Path

import sherpa_onnx

from .config import ROOT, final_dirs

log = logging.getLogger("jarvis")
HOTWORDS_SHERPA = (2, 0, 4)       # older ones: beam search drops words, "<unk>" names pass
BACKUP_KEEP_S = 300.0             # an outage goes on for a while: no load for every command in it
STREAM_KEEP_S = 60.0              # after control mode ends


class OnDemand:
    """A model that is loaded at its first use and let go `keep_s` after its last one. It has the model's own methods,
    so whoever uses it does not care. A use while it loads waits for it: the sound is the caller's, nothing is lost."""

    def __init__(self, name: str, load, keep_s: float):
        self._name, self._load, self.keep_s = name, load, keep_s
        self._model, self._used, self._held = None, 0.0, False
        self._lock = threading.Lock()

    @property
    def loaded(self) -> bool:
        return self._model is not None

    def get(self):
        with self._lock:
            self._used = time.monotonic()
            if self._model is None:
                self._model = self._load()
                log.info("%s loaded in %.1f s", self._name, time.monotonic() - self._used)
                self._used = time.monotonic()
                self._later(self.keep_s)
            return self._model

    def __getattr__(self, name: str):
        return getattr(self.get(), name)

    def warm(self) -> None:
        """Load it on its own thread, ahead of its use."""
        if self._model is None and not self._lock.locked():
            def run() -> None:
                try:
                    self.get()
                except Exception:
                    log.exception("%s didn't load", self._name)
            threading.Thread(target=run, daemon=True, name="model-load").start()

    def hold(self, on: bool) -> None:
        """on: keep it (and load it now) until hold(False)."""
        self._held, self._used = on, time.monotonic()
        if on:
            self.warm()

    def _later(self, wait: float) -> None:
        timer = threading.Timer(wait, self._let_go)
        timer.daemon = True
        timer.start()

    def _let_go(self) -> None:
        with self._lock:
            left = self.keep_s if self._held else self._used + self.keep_s - time.monotonic()
            if left > 0:
                self._later(left)
            else:
                self._model = None
                log.info("%s let go", self._name)


def _path(p: str) -> str:
    q = Path(p)
    return str(q if q.is_absolute() else ROOT / q)


def _sherpa_version() -> tuple:
    return tuple(int(x) for x in re.findall(r"\d+", sherpa_onnx.__version__)[:3])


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
