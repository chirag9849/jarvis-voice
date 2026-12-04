"""Improve the local Whisper a little on the owner's own confirmed clips, then check it
through whisper.cpp exactly as Jarvis runs it, and keep it only if it is better.

Design note: "once a command is confirmed ... train the model on it, the
local one"; "not for retraining but for improving it slowly"; "why not just add to the
training with these 40 for now"; Jarvis stays on and gets the graphics card back when it
needs it; nothing uses the card while he plays a game.

Runs in the training venv (never Jarvis's .venv):
    %USERPROFILE%\\Jarvis\\train\\venv\\Scripts\\python.exe scripts\\whisper_improve.py --batch <folder>
        the phrase learner calls this after a batch (data/phrase_train/<folder>); it trains
        on EVERYTHING confirmed so far, the batch only names the result
    ... --dry-run            the clips and splits only
    ... --base tiny --out-root %USERPROFILE%\\Jarvis\\train\\pipeline_test   pipeline test

What one run does (each step logged in <run>/log.txt):
 1. clips: the 32 labelled clips (data/enroll, data/backup_nvidia_broadcast,
    data/wake_train), the phrase recorder's takes (data/phrase_train), confirmed commands
    from the voice log (scripts/export_training.py in Jarvis's venv, written into the run
    folder), Windows TTS sentences; fixed splits (jarvis.whisper_tune). Reads data/ only.
 2. a GPU worker process: Whisper's encoder hears each training clip once (its output is
    saved), then a small LoRA adapter on the decoder learns his words (encoder frozen,
    fp16, batch 1, early stop on the dev clips). It pauses (checkpoint saved, process
    ended, so ALL its graphics memory is freed) when Jarvis asks for the card
    (jarvis.gpu_lend), a game runs (jarvis.games) or memory runs short; it resumes after.
 3. merge the adapter into the base (CPU), whisper.cpp's convert script -> ggml f16,
    whisper-quantize -> q5_0 (the format Jarvis loads)
 4. whisper-server (Jarvis's own build) on a free port (never 8765-8767 or 8775): the current
    model (Jarvis's own file for large-v3 / turbo; for tiny the stock base converted
    here), the last kept candidate and the new one hear the held-out and ordinary-speech
    clips. Base: large-v3 by default (owner 02:46), --base turbo | tiny
 5. keep only if fewer words wrong on the held-out clips and no more on ordinary speech;
    report.json, summary.txt, the adapter and the model in
    %USERPROFILE%\\Jarvis\\models\\whisper_tuned\\<YYYYMMDD-HHMM>\\. Jarvis's model is never
    switched here.
"""
from __future__ import annotations

import argparse
import ctypes
import io
import json
import logging
import os
import shutil
import socket
import subprocess
import sys
import threading
import time
import urllib.request
import uuid
import wave
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from jarvis import gpu_lend  # noqa: E402
from jarvis import whisper_tune as wt  # noqa: E402

try:                                  # another helper's module (owner 02:10); optional
    from jarvis import games as _games  # noqa: E402
except Exception:                     # pragma: no cover - not there yet / broken
    _games = None

SSD = Path.home() / "Jarvis"
HF = SSD / "models" / "hf"
# Design note: Jarvis's English hearing is large-v3 again, and the training
# happens on it ("if we start with such a shitty model, then we'll never get to the good
# percentage numbers"). Turbo and tiny stay selectable.
BASES = {"large-v3": HF / "whisper-large-v3", "turbo": HF / "whisper-large-v3-turbo",
         "tiny": HF / "whisper-tiny"}
CURRENT_MODEL = {"large-v3": ROOT / "models" / "ggml-large-v3-q5_0.bin",
                 "turbo": SSD / "models" / "ggml-large-v3-turbo-q5_0.bin"}
WHISPER_BIN = SSD / "runtime" / "whisper-cuda12" / "Release"
CONVERT = wt.TRAIN_ROOT / "tools" / "whispercpp-b5454" / "convert-h5-to-ggml.py"
OPENAI_ASSETS = wt.TRAIN_ROOT / "tools" / "openai-whisper"
JARVIS_PY = ROOT / ".venv" / "Scripts" / "python.exe"
# Graphics memory a GPU phase needs (MB), plus MARGIN_MB left free for Jarvis's own
# whisper-server. Tiny measured 2026-11-18: 329 MB (CUDA context ~230 + torch 96).
# Estimated (params from the safetensors headers): the encoder pass is 1.27 GB of fp16
# weights + ~0.2 GB work + context ~0.23 = ~1.7 GB for both large-v3 and turbo (same
# encoder). Decoder training: large-v3 has 32 decoder layers (907M params, 1.81 GB fp16)
# + LoRA / Adam ~0.15 GB + checkpointed activations ~0.3 GB + context = ~2.5 GB; turbo
# (4 layers) ~0.8 GB. Test server: large-v3 q5_0 ~1.5-2.0 GB, turbo ~1.0 GB. Check
# report.json "gpu_used_delta" after the first real run and adjust.
NEED_MB = {"tiny": 600, "turbo": 2200, "large-v3": 2800}
EVAL_NEED_MB = {"tiny": 400, "turbo": 1400, "large-v3": 2000}
MARGIN_MB = 1024
PAUSED = 75                         # the worker's exit code after saving a checkpoint
WORKER_ENV: dict | None = None      # the environment with the card visible (worker, server)

BELOW_NORMAL = 0x00004000
NO_WINDOW = 0x08000000
log = logging.getLogger("whisper_improve")


# ---- small helpers ---------------------------------------------------------------------------

def low_priority() -> None:
    try:
        ctypes.windll.kernel32.SetPriorityClass(ctypes.windll.kernel32.GetCurrentProcess(),
                                                BELOW_NORMAL)
    except Exception:
        pass


class KillOnClose:
    """A Windows job object: children put in it die with this process."""

    def __init__(self):
        self.h = None
        try:
            k = ctypes.WinDLL("kernel32", use_last_error=True)
            k.CreateJobObjectW.restype = ctypes.c_void_p
            k.CreateJobObjectW.argtypes = [ctypes.c_void_p, ctypes.c_wchar_p]
            k.SetInformationJobObject.argtypes = [ctypes.c_void_p, ctypes.c_int,
                                                  ctypes.c_void_p, ctypes.c_uint32]
            k.AssignProcessToJobObject.argtypes = [ctypes.c_void_p, ctypes.c_void_p]
            k.OpenProcess.restype = ctypes.c_void_p
            k.OpenProcess.argtypes = [ctypes.c_uint32, ctypes.c_int, ctypes.c_uint32]
            k.CloseHandle.argtypes = [ctypes.c_void_p]

            class Basic(ctypes.Structure):
                _fields_ = [("a", ctypes.c_int64), ("b", ctypes.c_int64),
                            ("LimitFlags", ctypes.c_uint32), ("c", ctypes.c_size_t),
                            ("d", ctypes.c_size_t), ("e", ctypes.c_uint32),
                            ("f", ctypes.c_size_t), ("g", ctypes.c_uint32),
                            ("h", ctypes.c_uint32)]

            class IoC(ctypes.Structure):
                _fields_ = [(n, ctypes.c_uint64) for n in "abcdef"]

            class Ext(ctypes.Structure):
                _fields_ = [("Basic", Basic), ("Io", IoC), ("p", ctypes.c_size_t),
                            ("j", ctypes.c_size_t), ("pp", ctypes.c_size_t),
                            ("jj", ctypes.c_size_t)]

            h = k.CreateJobObjectW(None, None)
            info = Ext()
            info.Basic.LimitFlags = 0x2000                      # KILL_ON_JOB_CLOSE
            if h and k.SetInformationJobObject(h, 9, ctypes.byref(info), ctypes.sizeof(info)):
                self.h, self.k = h, k
        except Exception:
            self.h = None

    def add(self, proc: subprocess.Popen) -> None:
        if not self.h:
            return
        hp = self.k.OpenProcess(0x0101, False, proc.pid)      # SET_QUOTA | TERMINATE
        if hp:
            self.k.AssignProcessToJobObject(self.h, hp)
            self.k.CloseHandle(hp)


JOB = None


def popen(args, **kw) -> subprocess.Popen:
    global JOB
    if JOB is None:
        JOB = KillOnClose()
    p = subprocess.Popen([str(a) for a in args], creationflags=BELOW_NORMAL | NO_WINDOW, **kw)
    JOB.add(p)
    return p


def gpu_free_mb() -> int | None:
    try:
        out = subprocess.run(["nvidia-smi", "--query-gpu=memory.total,memory.used,memory.free",
                              "--format=csv,noheader,nounits"], capture_output=True,
                             text=True, timeout=10, creationflags=NO_WINDOW).stdout
        g = wt.parse_nvidia_smi(out)
        return g[0]["free"] if g else None
    except (OSError, subprocess.SubprocessError):
        return None


def gpu_used_mb() -> int | None:
    try:
        out = subprocess.run(["nvidia-smi", "--query-gpu=memory.total,memory.used,memory.free",
                              "--format=csv,noheader,nounits"], capture_output=True,
                             text=True, timeout=10, creationflags=NO_WINDOW).stdout
        g = wt.parse_nvidia_smi(out)
        return g[0]["used"] if g else None
    except (OSError, subprocess.SubprocessError):
        return None


def game_check():
    if _games is None:
        return None
    fn = getattr(_games, "gpu_game", None) or getattr(_games, "is_gaming", None)
    return fn


def read_audio(path: str):
    import numpy as np
    import soundfile as sf
    a, sr = sf.read(path, dtype="float32", always_2d=True)
    a = a[:, 0]
    if sr != 16000:                                       # FFT resample (rare: all 16 kHz)
        n = int(round(len(a) * 16000 / sr))
        a = np.fft.irfft(np.fft.rfft(a), n) * (n / len(a)) if len(a) else a
        a = a.astype(np.float32)
    return a


def wav_bytes(a) -> bytes:
    """Exactly what Jarvis sends whisper-server (jarvis/whisper.py _wav)."""
    import numpy as np
    buf = io.BytesIO()
    with wave.open(buf, "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(16000)
        w.writeframes((np.clip(a, -1, 1) * 32767).astype(np.int16).tobytes())
    return buf.getvalue()


def setup_logging(run: Path | None, root: Path, quiet: bool = False) -> None:
    logging.getLogger().handlers.clear()
    fmt = logging.Formatter("%(asctime)s %(levelname)s %(message)s", "%H:%M:%S")
    hs = []
    root.mkdir(parents=True, exist_ok=True)
    hs.append(logging.FileHandler(root / "improve.log", encoding="utf-8"))
    if run is not None:
        hs.append(logging.FileHandler(run / "log.txt", encoding="utf-8"))
    if not quiet and sys.stdout is not None:
        try:
            sys.stdout.reconfigure(encoding="utf-8", errors="replace")
        except Exception:
            pass
        hs.append(logging.StreamHandler(sys.stdout))
    for h in hs:
        h.setFormatter(fmt)
        logging.getLogger().addHandler(h)
    logging.getLogger().setLevel(logging.INFO)


# ---- 1. the clips --------------------------------------------------------------------------

def ensure_tts(folder: Path = wt.TTS_DIR) -> None:
    """Windows TTS reading TTS_SENTENCES in both built-in voices, made once."""
    if (folder / "index.jsonl").exists():
        return
    from jarvis.testaudio import VOICES, tts, write_wav
    folder.mkdir(parents=True, exist_ok=True)
    rows = []
    for v, voice in enumerate(VOICES):
        short = voice.split()[1].lower()
        for i, text in enumerate(wt.TTS_SENTENCES):
            a = tts(text, voice)
            p = folder / f"{short}_{i + 1:02d}.wav"
            write_wav(p, a)
            rows.append({"id": f"tts/{short}_{i + 1:02d}", "audio": p.name, "text": text,
                         "source": "tts"})
    wt.write_manifest(folder / "index.jsonl", rows)
    log.info("made %d TTS regression clips in %s", len(rows), folder)


def export_confirmed(run: Path, data: Path) -> list[dict]:
    """Confirmed voice-log commands, via scripts/export_training.py in Jarvis's venv,
    written into this run's folder (never data/)."""
    out = run / "export"
    if not JARVIS_PY.exists():
        return []
    try:
        r = subprocess.run([str(JARVIS_PY), str(ROOT / "scripts" / "export_training.py"),
                            "--data", str(data), "--out", str(out), "--no-system"],
                           cwd=str(ROOT), capture_output=True, text=True, timeout=600,
                           creationflags=BELOW_NORMAL | NO_WINDOW,
                           env=dict(os.environ, PYTHONIOENCODING="utf-8"))
        if r.returncode != 0:
            log.warning("export_training failed (%s): %s", r.returncode, r.stderr[-500:])
            return []
    except (OSError, subprocess.SubprocessError) as e:
        log.warning("export_training didn't run: %s", e)
        return []
    rows = wt.manifest_rows(out / "whisper_manifest.jsonl", "voice_log")
    return [r for r in rows if r["source"] == "voice_log"]   # phrases: read directly below


def collect(args, run: Path) -> tuple[list[dict], list[dict]]:
    data = Path(args.data)
    rows = wt.labelled_clips(data, ROOT / "jarvis")
    rows += wt.phrase_clips(Path(args.phrase_dir))
    if not args.no_export:
        rows += export_confirmed(run, data)
    for m in args.manifest or []:
        rows += wt.manifest_rows(Path(m))
    ensure_tts()
    rows += wt.tts_clips()
    kept, skipped = wt.build_manifest(rows, key=args.split_key)
    if args.limit:
        seen: dict = {}
        lim = []
        for r in kept:
            seen[r["split"]] = seen.get(r["split"], 0) + 1
            if seen[r["split"]] <= args.limit:
                lim.append(r)
        kept = lim
    wt.write_manifest(run / "manifest.jsonl", kept)
    wt.write_manifest(run / "skipped.jsonl", skipped)
    return kept, skipped


# ---- 2. the GPU worker -----------------------------------------------------------------------

def worker(run: Path) -> int:
    """Encoder outputs for the train / dev clips, then LoRA training on the decoder.
    Resumable: exits PAUSED after saving everything when it must get off the card."""
    low_priority()
    setup_logging(run, Path(json.loads((run / "job.json").read_text())["out_root"]), quiet=True)
    job = json.loads((run / "job.json").read_text(encoding="utf-8"))
    import random

    import numpy as np
    import torch
    from transformers import WhisperFeatureExtractor, WhisperForConditionalGeneration, \
        WhisperTokenizer

    build = run / "build"
    (build / "enc").mkdir(parents=True, exist_ok=True)
    dev = torch.device("cuda" if job["device"] == "cuda" else "cpu")
    rec = job["recipe"]
    pause = gpu_lend.Pauser(gpu_lend.yield_requested, game_check(),
                            gpu_free_mb if dev.type == "cuda" else None, min_free_mb=300)

    def stop_now(where: str) -> str | None:
        why = pause.reason() if dev.type == "cuda" else None
        if why:
            (build / "paused.json").write_text(json.dumps(
                {"why": why, "where": where, "t": time.time()}), encoding="utf-8")
            log.info("worker: pausing (%s) during %s", why, where)
        return why

    if stop_now("start"):
        return PAUSED
    torch.manual_seed(rec["seed"])
    rows = [json.loads(x) for x in (run / "manifest.jsonl").read_text(encoding="utf-8").splitlines()]
    train = [r for r in rows if r["split"] == "train"]
    devset = [r for r in rows if r["split"] == "dev"]
    fe = WhisperFeatureExtractor.from_pretrained(job["base_dir"])
    tok = WhisperTokenizer.from_pretrained(job["base_dir"])
    tok.set_prefix_tokens(language="english", task="transcribe", predict_timestamps=False)
    dtype = torch.float16 if dev.type == "cuda" else torch.float32
    model = WhisperForConditionalGeneration.from_pretrained(job["base_dir"], dtype=dtype)
    model.config.use_cache = False
    n_layers = len(model.model.encoder.layers)
    top = int(rec.get("encoder_top_layers", 0))
    stats = json.loads((build / "stats.json").read_text()) if (build / "stats.json").exists() \
        else {"encode_s": 0.0, "train_s": 0.0, "peak_alloc_mb": 0, "peak_reserved_mb": 0,
              "starts": 0}
    stats["starts"] += 1

    def enc_path(r):
        return build / "enc" / (wt.clip_key(r) + ".pt")

    # -- phase A: the encoder hears each clip once
    todo = [r for r in train + devset if not enc_path(r).exists()]
    if todo:
        t0 = time.monotonic()
        enc = model.model.encoder.to(dev).eval()
        for i, r in enumerate(todo):
            if i % 4 == 0 and stop_now("encoding"):
                stats["encode_s"] += time.monotonic() - t0
                (build / "stats.json").write_text(json.dumps(stats))
                return PAUSED
            feats = fe(read_audio(r["audio"]), sampling_rate=16000,
                       return_tensors="pt").input_features.to(dev, dtype)
            with torch.no_grad():
                out = enc(feats, output_hidden_states=bool(top))
                h = out.hidden_states[n_layers - top] if top else out.last_hidden_state
            tmp = enc_path(r).with_suffix(".tmp")
            torch.save(h[0].to("cpu", torch.float16).clone(), tmp)
            os.replace(tmp, enc_path(r))
        if dev.type == "cuda":
            stats["peak_alloc_mb"] = max(stats["peak_alloc_mb"],
                                         torch.cuda.max_memory_allocated() // 2**20)
            stats["peak_reserved_mb"] = max(stats["peak_reserved_mb"],
                                            torch.cuda.max_memory_reserved() // 2**20)
            stats["encode_peak_mb"] = torch.cuda.max_memory_reserved() // 2**20
        model.model.encoder.to("cpu")
        del enc
        if dev.type == "cuda":
            torch.cuda.empty_cache()
            torch.cuda.reset_peak_memory_stats()
        stats["encode_s"] += time.monotonic() - t0
        (build / "stats.json").write_text(json.dumps(stats))
        log.info("worker: encoder outputs for %d clips", len(todo))

    # -- phase B: LoRA on the decoder (and the top encoder layers if asked)
    from peft import LoraConfig, get_peft_model
    t0 = time.monotonic()
    pat = r"model\.decoder\.layers\.\d+\.(self_attn\.(q|k|v|out)_proj|encoder_attn\.(q|k|v|out)_proj|fc1|fc2)"
    if top:
        ids = "|".join(str(i) for i in range(n_layers - top, n_layers))
        pat = f"({pat})|model\\.encoder\\.layers\\.({ids})\\.(self_attn\\.(q|k|v|out)_proj|fc1|fc2)"
    model.gradient_checkpointing_enable(gradient_checkpointing_kwargs={"use_reentrant": False})
    pm = get_peft_model(model, LoraConfig(r=rec["lora_r"], lora_alpha=rec["lora_alpha"],
                                          lora_dropout=rec["lora_dropout"],
                                          target_modules=pat, bias="none"))
    model.model.decoder.to(dev)
    tops = list(model.model.encoder.layers[n_layers - top:]) if top else []
    for m in tops:
        m.to(dev)
    if top:
        model.model.encoder.layer_norm.to(dev)
    params = [p for p in pm.parameters() if p.requires_grad]
    names = [n for n, p in pm.named_parameters() if p.requires_grad]
    opt = torch.optim.AdamW(params, lr=rec["lr"], weight_decay=rec["weight_decay"])
    scaler = torch.amp.GradScaler("cuda", enabled=dev.type == "cuda")
    prefix = len(tok.prefix_tokens)

    def batch(r):
        h = torch.load(enc_path(r), weights_only=True).to(dev, dtype).unsqueeze(0)
        ids = torch.tensor([tok(wt.label_text(r["text"])).input_ids], device=dev)
        labels = ids[:, 1:].clone()
        labels[:, :prefix - 1] = -100
        return h, ids[:, :-1], labels

    def loss_of(r):
        h, dec_in, labels = batch(r)
        with torch.autocast(dev.type, dtype=torch.float16, enabled=dev.type == "cuda"):
            for m in tops:
                o = m(h, None, layer_head_mask=None) if "layer_head_mask" in \
                    m.forward.__code__.co_varnames else m(h, None)
                h = o[0] if isinstance(o, tuple) else o
            if top:
                h = model.model.encoder.layer_norm(h)
            out = model.model.decoder(input_ids=dec_in, encoder_hidden_states=h, use_cache=False)
            logits = model.proj_out(out.last_hidden_state)
        return torch.nn.functional.cross_entropy(logits.float().reshape(-1, logits.shape[-1]),
                                                 labels.reshape(-1), ignore_index=-100)

    def dev_loss() -> float | None:
        if not devset:
            return None
        pm.eval()
        with torch.no_grad():
            v = float(np.mean([loss_of(r).item() for r in devset]))
        pm.train()
        return v

    def lora_state():
        return {n: p.detach().to("cpu", torch.float32).clone() for n, p in zip(names, params)}

    def load_lora(state):
        with torch.no_grad():
            for n, p in zip(names, params):
                p.copy_(state[n].to(p.device, p.dtype))

    ck_path = build / "ckpt.pt"
    if ck_path.exists():
        ck = torch.load(ck_path, weights_only=False)
        load_lora(ck["lora"])
        opt.load_state_dict(ck["opt"])
        scaler.load_state_dict(ck["scaler"])
        st = ck["state"]
        random.setstate(ck["py_rng"])
        log.info("worker: resumed at epoch %d, clip %d", st["epoch"], st["pos"])
    else:
        st = {"epoch": 1, "pos": 0, "step": 0, "best": None, "best_epoch": 0, "bad": 0,
              "losses": [], "dev0": None}
        st["dev0"] = st["best"] = dev_loss()
        ck = {"best_state": lora_state()}
        log.info("worker: dev loss before training %s", st["dev0"])
    best_state = ck.get("best_state") or lora_state()

    t_last = [t0]

    def save_ck():
        tmp = ck_path.with_suffix(".tmp")
        torch.save({"lora": lora_state(), "opt": opt.state_dict(),
                    "scaler": scaler.state_dict(), "state": st, "best_state": best_state,
                    "py_rng": random.getstate()}, tmp)
        os.replace(tmp, ck_path)
        now = time.monotonic()
        stats["train_s"] += now - t_last[0]
        t_last[0] = now
        if dev.type == "cuda":
            stats["peak_alloc_mb"] = max(stats["peak_alloc_mb"],
                                         torch.cuda.max_memory_allocated() // 2**20)
            stats["peak_reserved_mb"] = max(stats["peak_reserved_mb"],
                                            torch.cuda.max_memory_reserved() // 2**20)
            stats["train_peak_mb"] = max(stats.get("train_peak_mb", 0),
                                         torch.cuda.max_memory_reserved() // 2**20)
        (build / "stats.json").write_text(json.dumps(stats))

    pm.train()
    accum, warm = rec["accum"], max(1, rec["warmup_steps"])
    while st["epoch"] <= rec["max_epochs"]:
        order = list(range(len(train)))
        random.Random(rec["seed"] * 1000 + st["epoch"]).shuffle(order)
        ep_loss = []
        while st["pos"] < len(order):
            if stop_now(f"epoch {st['epoch']}"):
                save_ck()
                return PAUSED
            for g in opt.param_groups:
                g["lr"] = rec["lr"] * min(1.0, (st["step"] + 1) / warm)
            group = order[st["pos"]:st["pos"] + accum]
            for i in group:
                loss = loss_of(train[i]) / len(group)
                scaler.scale(loss).backward()
                ep_loss.append(loss.item() * len(group))
            scaler.step(opt)
            scaler.update()
            opt.zero_grad(set_to_none=True)
            st["pos"] += len(group)
            st["step"] += 1
        d = dev_loss()
        st["losses"].append({"epoch": st["epoch"], "train": float(np.mean(ep_loss)) if ep_loss
                             else None, "dev": d})
        log.info("worker: epoch %d train loss %.4f dev loss %s", st["epoch"],
                 st["losses"][-1]["train"] or 0, d)
        if d is not None:
            if st["best"] is None or d < st["best"] - 1e-4:
                st["best"], st["best_epoch"], st["bad"] = d, st["epoch"], 0
                best_state = lora_state()
            else:
                st["bad"] += 1
        else:
            st["best_epoch"], best_state = st["epoch"], lora_state()
        st["epoch"] += 1
        st["pos"] = 0
        save_ck()
        if rec["patience"] and st["bad"] >= rec["patience"]:
            log.info("worker: early stop (dev loss rose %d epochs running)", st["bad"])
            break
    load_lora(best_state)
    adapter = run / "adapter"
    pm.save_pretrained(str(adapter))
    (build / "train_done.json").write_text(json.dumps(dict(st, stats=stats), default=str),
                                           encoding="utf-8")
    log.info("worker: done, best epoch %d (dev loss %s, before %s)", st["best_epoch"],
             st["best"], st["dev0"])
    return 0


# ---- 3. merge, convert, quantize -----------------------------------------------------------------

TOKENIZER_FILES = ("added_tokens.json", "merges.txt", "normalizer.json", "preprocessor_config.json",
                   "special_tokens_map.json", "tokenizer.json", "tokenizer_config.json",
                   "vocab.json")


def merge(base_dir: Path, adapter: Path, out: Path) -> None:
    import torch
    from peft import PeftModel
    from transformers import WhisperForConditionalGeneration
    # fp16 like the checkpoint and the saved result: peft works out each LoRA change in
    # fp32 on the CPU before adding it, and RAM stays ~3 GB for large-v3 (fp32: ~6 GB).
    m = WhisperForConditionalGeneration.from_pretrained(str(base_dir), dtype=torch.float16)
    m = PeftModel.from_pretrained(m, str(adapter)).merge_and_unload()
    out.mkdir(parents=True, exist_ok=True)
    m.save_pretrained(str(out))
    for f in TOKENIZER_FILES:
        if (base_dir / f).exists():
            shutil.copy2(base_dir / f, out / f)


def convert(hf_dir: Path, out_bin: Path, work: Path) -> None:
    """whisper.cpp's convert-h5-to-ggml.py (f16), then whisper-quantize q5_0. On the CPU
    only (CUDA hidden), so it never touches the card."""
    work.mkdir(parents=True, exist_ok=True)
    env = dict(os.environ, CUDA_VISIBLE_DEVICES="-1", PYTHONIOENCODING="utf-8")
    with open(work / "convert.log", "w", encoding="utf-8") as f:
        r = subprocess.run([sys.executable, "-I", str(CONVERT), str(hf_dir), str(OPENAI_ASSETS),
                            str(work)], stdout=f, stderr=subprocess.STDOUT, env=env,
                           cwd=str(work), creationflags=BELOW_NORMAL | NO_WINDOW)
    f16 = work / "ggml-model.bin"
    if r.returncode != 0 or not f16.exists():
        raise RuntimeError(f"convert failed ({r.returncode}), see {work / 'convert.log'}")
    with open(work / "quantize.log", "w", encoding="utf-8") as f:
        r = subprocess.run([str(WHISPER_BIN / "whisper-quantize.exe"), str(f16), str(out_bin),
                            "q5_0"], stdout=f, stderr=subprocess.STDOUT, env=env,
                           creationflags=BELOW_NORMAL | NO_WINDOW)
    if r.returncode != 0 or not out_bin.exists():
        raise RuntimeError(f"quantize failed ({r.returncode}), see {work / 'quantize.log'}")


def stock_converted(base: str, base_dir: Path, out_root: Path) -> Path:
    """The base model as downloaded, through the same convert + quantize (cached)."""
    d = out_root / "_base" / base
    out = d / "ggml-model-q5_0.bin"
    if not out.exists():
        log.info("converting the stock %s for comparison", base)
        convert(base_dir, out, d / "build")
        try:
            (d / "build" / "ggml-model.bin").unlink()
        except OSError:
            pass
    return out


# ---- 4. whisper-server ---------------------------------------------------------------------------

def _port_free(p: int) -> bool:
    with socket.socket() as s:
        try:
            s.bind(("127.0.0.1", p))
            return True
        except OSError:
            return False


def _post(url: str, audio_wav: bytes, timeout: float = 60.0) -> str:
    """multipart POST /inference like Jarvis (temperature 0, json)."""
    bound = uuid.uuid4().hex
    parts = []
    for k, v in (("response_format", "json"), ("temperature", "0.0")):
        parts.append(f"--{bound}\r\nContent-Disposition: form-data; name=\"{k}\"\r\n\r\n{v}\r\n"
                     .encode())
    parts.append(f"--{bound}\r\nContent-Disposition: form-data; name=\"file\"; "
                 f"filename=\"a.wav\"\r\nContent-Type: audio/wav\r\n\r\n".encode() + audio_wav
                 + b"\r\n")
    body = b"".join(parts) + f"--{bound}--\r\n".encode()
    req = urllib.request.Request(url + "/inference", data=body, method="POST", headers={
        "Content-Type": f"multipart/form-data; boundary={bound}"})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return str(json.loads(r.read().decode("utf-8")).get("text", "")).strip()


class Server:
    def __init__(self, model: Path, log_path: Path, cpu: bool = False):
        self.model, self.log_path, self.cpu = model, log_path, cpu
        self.proc = None
        self.url = None

    def start(self, wait_s: float = 120.0) -> None:
        port = wt.pick_port(_port_free)
        if port is None:
            raise RuntimeError("no free port for the test server (8790-8799)")
        args = [WHISPER_BIN / "whisper-server.exe", "-m", self.model, "--host", "127.0.0.1",
                "--port", port, "-l", "en", "-nt", "-t", "4"] + (["-ng"] if self.cpu else [])
        self.logf = open(self.log_path, "a", encoding="utf-8", errors="replace")
        self.proc = popen(args, stdout=self.logf, stderr=subprocess.STDOUT,
                          env=WORKER_ENV if not self.cpu else None)
        self.url = f"http://127.0.0.1:{port}"
        silence = wav_bytes(__import__("numpy").zeros(8000, "float32"))
        deadline = time.monotonic() + wait_s
        while time.monotonic() < deadline:
            if self.proc.poll() is not None:
                raise RuntimeError(f"whisper-server stopped ({self.proc.returncode}); "
                                   f"see {self.log_path}")
            try:
                _post(self.url, silence, 10)
                return
            except OSError:
                time.sleep(0.3)
        raise RuntimeError("whisper-server didn't come up")

    def stop(self) -> None:
        if self.proc and self.proc.poll() is None:
            self.proc.terminate()
            try:
                self.proc.wait(10)
            except subprocess.TimeoutExpired:
                self.proc.kill()
        self.proc = None
        try:
            self.logf.close()
        except Exception:
            pass


class Gpu:
    """The parent's view of the card: Jarvis's requests, games, free memory."""

    def __init__(self, session, args, base: str):
        self.session, self.args, self.base = session, args, base
        self.pauser = gpu_lend.Pauser(session.should_yield, game_check(), gpu_free_mb,
                                      min_free_mb=300)
        self.pauses: list[dict] = []

    def wait_clear(self, need_mb: int) -> str | None:
        if self.args.cpu:
            return None
        t = time.monotonic()
        why = gpu_lend.wait_until_clear(lambda: self.pauser.blocking(need_mb + MARGIN_MB),
                                        self.args.max_wait_h * 3600, poll_s=5.0,
                                        on_wait=lambda w: log.info("waiting: %s", w))
        waited = time.monotonic() - t
        if waited > 1:
            self.pauses.append({"waited_s": round(waited, 1), "why": why or "cleared"})
        return why


def transcribe_all(gpu: Gpu, model: Path, rows: list[dict], run: Path, name: str) -> dict:
    """{id: heard} through whisper-server; steps aside (server stopped) when needed."""
    heard: dict = {}
    srv = Server(model, run / f"server_{name}.log", cpu=gpu.args.cpu)
    need = EVAL_NEED_MB.get(gpu.base, 1400)
    i = 0
    try:
        while i < len(rows):
            if srv.proc is None:
                why = gpu.wait_clear(need)
                if why:
                    raise RuntimeError(f"couldn't use the graphics card: {why}")
                gpu.session.gpu_taken()
                srv.start()
            why = None if gpu.args.cpu else gpu.pauser.reason()
            if why:
                log.info("eval %s: stepping aside (%s)", name, why)
                srv.stop()
                gpu.session.gpu_released()
                continue
            r = rows[i]
            heard[r["id"] + "|" + r["source"]] = _post(srv.url, wav_bytes(read_audio(r["audio"])))
            i += 1
    finally:
        srv.stop()
        gpu.session.gpu_released()
    return heard


def scores_for(rows: list[dict], heard: dict) -> dict:
    out = {}
    for split in ("train", "dev", "heldout", "regression"):
        sub = [r for r in rows if r["split"] == split]
        if sub:
            out[split] = wt.score([(r["text"], heard.get(r["id"] + "|" + r["source"], ""))
                                   for r in sub])
    return out


# ---- the run -------------------------------------------------------------------------------------

def run_worker(gpu: Gpu, run: Path) -> tuple[bool, str | None, dict]:
    """The worker process until it finishes (resuming after each pause)."""
    need = NEED_MB.get(gpu.base, 2600)
    mem = {"before_used_mb": None, "peak_used_mb": None}
    while True:
        why = gpu.wait_clear(need)
        if why:
            return False, why, mem
        gpu.session.gpu_taken()
        used0 = gpu_used_mb()
        if mem["before_used_mb"] is None:
            mem["before_used_mb"] = used0
        peak = [used0 or 0]
        with open(run / "worker_stderr.log", "a", encoding="utf-8") as err:
            p = popen([sys.executable, Path(__file__).resolve(), "--worker", run],
                      stdout=subprocess.DEVNULL, stderr=err, env=WORKER_ENV)
            while p.poll() is None:
                u = gpu_used_mb()
                if u:
                    peak[0] = max(peak[0], u)
                time.sleep(1.0)
        gpu.session.gpu_released()
        if used0 is not None:
            mem["peak_used_mb"] = max(mem["peak_used_mb"] or 0, peak[0] - used0)
        if p.returncode == 0:
            return True, None, mem
        if p.returncode == PAUSED:
            try:
                info = json.loads((run / "build" / "paused.json").read_text(encoding="utf-8"))
                gpu.pauses.append({"why": info.get("why"), "where": info.get("where")})
            except (OSError, ValueError):
                pass
            continue
        raise RuntimeError(f"training worker failed ({p.returncode}); see "
                           f"{run / 'worker_stderr.log'}")


def finish(out_root: Path, args, line: str, report: dict | None, run: Path | None) -> None:
    wt.write_result(out_root, args.batch or "manual", line,
                    {"run": str(run) if run else None,
                     "keep": bool(report and report.get("decision", {}).get("keep"))})
    log.info("RESULT: %s", line)
    if sys.stdout is not None:           # the phrase learner reads the LAST line as-is
        print(line, flush=True)


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--batch", help="the phrase batch folder that triggered this run")
    ap.add_argument("--base", default="large-v3",
                    help="large-v3 (default) | turbo | tiny | <HF folder>")
    ap.add_argument("--baseline", help="ggml model to beat (default: Jarvis's own file for "
                    "large-v3 / turbo, the stock base converted here otherwise)")
    ap.add_argument("--out-root", default=str(wt.OUT_ROOT))
    ap.add_argument("--data", default=str(ROOT / "data"))
    ap.add_argument("--phrase-dir", default=None)
    ap.add_argument("--manifest", action="append", help="extra manifest JSONL (repeatable)")
    ap.add_argument("--no-export", action="store_true", help="skip the voice-log export")
    ap.add_argument("--split-key", default="text", choices=("text", "id"))
    ap.add_argument("--limit", type=int, default=0, help="smoke test: N clips per split")
    ap.add_argument("--max-epochs", type=int)
    ap.add_argument("--lr", type=float)
    ap.add_argument("--encoder-top", type=int, default=0)
    ap.add_argument("--cpu", action="store_true", help="train and test on the CPU")
    ap.add_argument("--max-wait-h", type=float, default=12.0,
                    help="how long to wait for the card (game, Jarvis) before giving up")
    ap.add_argument("--keep-build", action="store_true", help="keep the merged / f16 files")
    ap.add_argument("--keep-rejected", action="store_true",
                    help="keep a rejected candidate's model and adapter (default: deleted)")
    ap.add_argument("--dry-run", action="store_true")
    ap.add_argument("--stop-after", choices=("train", "merge", "convert"), help="smoke tests")
    ap.add_argument("--extra-model", action="append", help="name=path: also score this ggml")
    ap.add_argument("--worker", help=argparse.SUPPRESS)
    args = ap.parse_args(argv)
    if args.worker:
        return worker(Path(args.worker))

    low_priority()
    # This process never uses the card (merge and convert run on the CPU); only the
    # worker and whisper-server do, and both step aside on request.
    global WORKER_ENV
    WORKER_ENV = dict(os.environ)
    os.environ["CUDA_VISIBLE_DEVICES"] = "-1"
    args.phrase_dir = args.phrase_dir or str(Path(args.data) / "phrase_train")
    out_root = Path(args.out_root)
    base = args.base if args.base in BASES else Path(args.base).name
    base_dir = BASES.get(args.base, Path(args.base))
    run = wt.run_dir(out_root)
    setup_logging(run, out_root)
    log.info("run %s: base %s, batch %s", run.name, base, args.batch)
    t_all = time.monotonic()
    timings: dict = {}

    t = time.monotonic()
    rows, skipped = collect(args, run)
    timings["collect_s"] = round(time.monotonic() - t, 1)
    cnt = wt.counts(rows)
    log.info("clips: %s; left out %d", json.dumps(cnt), len(skipped))
    n_train = sum(cnt.get("train", {}).values())
    n_dev = sum(cnt.get("dev", {}).values())
    rec = wt.recipe(n_train, n_dev, base)
    if args.max_epochs:
        rec["max_epochs"] = args.max_epochs
    if args.lr:
        rec["lr"] = args.lr
    rec["encoder_top_layers"] = args.encoder_top
    report = {"run": str(run), "base": base, "base_dir": str(base_dir), "batch": args.batch,
              "counts": cnt, "left_out": len(skipped), "recipe": rec, "pauses": []}
    if args.dry_run or not n_train:
        line = wt.result_line(None, "dry run" if args.dry_run else "no clips to train on yet")
        report["line"] = line
        wt.atomic_write(run / "report.json", json.dumps(report, indent=1, ensure_ascii=False))
        finish(out_root, args, line, report, run)
        return 0
    import peft
    import torch
    import transformers
    report["versions"] = {"torch": torch.__version__, "transformers": transformers.__version__,
                          "peft": peft.__version__, "python": sys.version.split()[0]}
    (run / "job.json").write_text(json.dumps({
        "base_dir": str(base_dir), "recipe": rec, "out_root": str(out_root),
        "device": "cpu" if args.cpu else "cuda"}, indent=1), encoding="utf-8")
    try:
        with gpu_lend.TrainerSession() as session:
            gpu = Gpu(session, args, base)
            report["pauses"] = gpu.pauses
            t = time.monotonic()
            done, why, mem = run_worker(gpu, run)
            timings["train_wall_s"] = round(time.monotonic() - t, 1)
            stats = {}
            if (run / "build" / "train_done.json").exists():
                stats = json.loads((run / "build" / "train_done.json").read_text(encoding="utf-8"))
            report["training"] = dict(stats, gpu_used_delta=mem)
            if not done:
                line = wt.result_line(None, why)
                report["line"] = line
                wt.atomic_write(run / "report.json", json.dumps(report, indent=1, default=str))
                finish(out_root, args, line, report, run)
                return 2
            if args.stop_after == "train":
                return 0
            if stats.get("dev0") is not None and stats.get("best_epoch") == 0:
                line = ("Whisper: not better (training didn't lower the errors on its check "
                        "clips), kept the current one")
                report["line"] = line
                wt.atomic_write(run / "report.json", json.dumps(report, indent=1, default=str))
                wt.append_history(out_root, {"run": run.name, "base": base, "keep": False,
                                             "model": None, "line": line, "batch": args.batch,
                                             "t": time.strftime("%Y-%m-%d %H:%M:%S")})
                finish(out_root, args, line, report, run)
                return 0
            t = time.monotonic()
            merged = run / "build" / "merged"
            merge(base_dir, run / "adapter", merged)
            timings["merge_s"] = round(time.monotonic() - t, 1)
            if args.stop_after == "merge":
                return 0
            t = time.monotonic()
            model = run / "ggml-model-q5_0.bin"
            convert(merged, model, run / "build")
            timings["convert_quantize_s"] = round(time.monotonic() - t, 1)
            if args.stop_after == "convert":
                return 0
            # large-v3 and turbo: the stock base converted here was checked tensor for
            # tensor against Jarvis's own files (2026-11-18), so it isn't scored again.
            current = CURRENT_MODEL.get(base)
            if args.baseline:
                baseline = Path(args.baseline)
            elif current is not None and current.exists():
                baseline = current
            else:
                baseline = stock_converted(base, base_dir, out_root)
            prev = wt.last_kept(out_root, base)
            models = {"current": baseline}
            if prev:
                models["last_kept"] = Path(prev["model"])
            for spec in args.extra_model or []:
                name, _, path = spec.partition("=")
                models[name] = Path(path)
            models["candidate"] = model
            evalrows = [r for r in rows]
            scores, timings["eval_s"] = {}, {}
            for name, path in models.items():
                t = time.monotonic()
                heard = transcribe_all(gpu, path, evalrows, run, name)
                timings["eval_s"][name] = round(time.monotonic() - t, 1)
                scores[name] = scores_for(evalrows, heard)
                wt.write_manifest(run / f"heard_{name}.jsonl", [
                    {"id": r["id"], "source": r["source"], "split": r["split"], "text": r["text"],
                     "heard": heard.get(r["id"] + "|" + r["source"], "")} for r in evalrows])
                log.info("%s: %s", name, json.dumps({k: round(v["wer"], 3)
                                                     for k, v in scores[name].items()}))
    except gpu_lend.AlreadyTraining as e:
        line = wt.result_line(None, str(e))
        finish(out_root, args, line, None, run)
        return 2
    decision = wt.decide(scores["current"], scores["candidate"],
                         scores.get("last_kept") if prev else None)
    line = wt.result_line(decision)
    if not args.keep_build:
        for f in (run / "build" / "merged", run / "build" / "ggml-model.bin",
                  run / "build" / "enc", run / "build" / "ckpt.pt"):
            if f.is_dir():
                shutil.rmtree(f, ignore_errors=True)
            elif f.exists():
                f.unlink()
    # Design note: rejected candidates don't keep their model (~0.6 GB each on
    # turbo, ~1.1 GB on large-v3); the report, scores and logs stay.
    pruned = False
    if not decision["keep"] and not args.keep_rejected:
        for f in (model, run / "adapter"):
            if f.is_dir():
                shutil.rmtree(f, ignore_errors=True)
            elif f.exists():
                f.unlink()
        pruned = True
    timings["total_s"] = round(time.monotonic() - t_all, 1)
    report.update({"models": {k: str(v) for k, v in models.items()}, "scores": scores,
                   "decision": decision, "line": line, "timings": timings,
                   "model": "" if pruned else str(model),
                   "adapter": "" if pruned else str(run / "adapter"), "pruned": pruned,
                   "disk_mb": round(sum(f.stat().st_size for f in run.rglob("*") if f.is_file())
                                    / 2**20, 1)})
    wt.atomic_write(run / "report.json", json.dumps(report, indent=1, ensure_ascii=False,
                                                    default=str))
    wt.atomic_write(run / "summary.txt", wt.summary_text(report))
    wt.append_history(out_root, {"run": run.name, "base": base, "keep": decision["keep"],
                                 "model": "" if pruned else str(model), "line": line,
                                 "batch": args.batch,
                                 "t": time.strftime("%Y-%m-%d %H:%M:%S")})
    finish(out_root, args, line, report, run)
    return 0


def _cli() -> int:
    """main(), and a result line for the phrase learner even when it fails."""
    try:
        return main()
    except SystemExit:
        raise
    except BaseException as e:
        log.exception("whisper_improve failed")
        if "--worker" not in sys.argv:
            try:
                a = argparse.ArgumentParser(add_help=False)
                a.add_argument("--batch")
                a.add_argument("--out-root", default=str(wt.OUT_ROOT))
                known, _ = a.parse_known_args()
                line = wt.result_line(None, f"it failed: {type(e).__name__}: {e}"[:200])
                wt.write_result(Path(known.out_root), known.batch or "manual", line,
                                {"keep": False})
                if sys.stdout is not None:
                    print(line, flush=True)
            except Exception:
                pass
        return 1


if __name__ == "__main__":
    sys.exit(_cli())
