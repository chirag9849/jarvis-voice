"""Downloads the free models and the llama.cpp server Jarvis needs.

    .venv\\Scripts\\python scripts\\setup_models.py [--yes] [--ask] [--candidates]

Safe to re-run: finished files are skipped and half-finished downloads resume.
A plain run (or --ask) lists what is still missing with its download size and asks before starting
(only when run in a terminal); --yes never asks. --candidates fetches the speech
models that were tried and not kept.
"""
from __future__ import annotations

import concurrent.futures as cf
import shutil
import sys
import tarfile
import time
import urllib.parse
import zipfile
from pathlib import Path

import requests

ROOT = Path(__file__).resolve().parent.parent
MODELS = ROOT / "models"
RUNTIME = ROOT / "runtime"
CACHE = ROOT / "downloads"
SHERPA = "https://github.com/k2-fsa/sherpa-onnx/releases/download"
LLAMA_TAG = "b12465"
LLAMA = f"https://github.com/ggml-org/llama.cpp/releases/download/{LLAMA_TAG}"

# (url, where it ends up, how to unpack)
ITEMS = [
    ("https://huggingface.co/unsloth/Qwen3-4B-Instruct-2507-GGUF/resolve/main/"
     "Qwen3-4B-Instruct-2507-Q4_K_M.gguf", MODELS, "file"),
    (f"{SHERPA}/asr-models/sherpa-onnx-nemo-parakeet-tdt-0.6b-v2-int8.tar.bz2", MODELS, "tar"),
    (f"{SHERPA}/asr-models/"
     "sherpa-onnx-nemotron-speech-streaming-en-0.6b-160ms-int8-2026-04-25.tar.bz2", MODELS, "tar"),
    (f"{SHERPA}/speaker-recongition-models/"
     + urllib.parse.quote("wespeaker_en_voxceleb_CAM++_LM.onnx"), MODELS, "file"),
    (f"{SHERPA}/asr-models/silero_vad.onnx", MODELS, "file"),
    ("https://github.com/livekit/livekit-wakeword/releases/download/v2.1.2/hey_jarvis.onnx",
     MODELS, "file"),
    (f"{LLAMA}/llama-{LLAMA_TAG}-bin-win-cuda-13.5-x64.zip", RUNTIME / "llama", "zip"),
    (f"{LLAMA}/cudart-llama-bin-win-cuda-13.5-x64.zip", RUNTIME / "llama", "zip"),
]


# Candidates tested against the owner's own recordings (approved 2026-11-17).
# Only the winners stay installed.
CANDIDATES = [
    ("https://github.com/ggml-org/whisper.cpp/releases/download/b5454/"
     "whisper-bin-win-cuda-11.8.0-x64.zip", RUNTIME / "whisper", "zip"),
    ("https://huggingface.co/ggerganov/whisper.cpp/resolve/main/ggml-large-v3-turbo-q5_0.bin",
     MODELS, "file"),
    (f"{SHERPA}/asr-models/sherpa-onnx-qwen3-asr-0.6B-int8-2026-03-25.tar.bz2", MODELS, "tar"),
    (f"https://github.com/k2-fsa/sherpa-onnx/releases/download/kws-models/"
     "sherpa-onnx-kws-zipformer-gigaspeech-3.3M-2024-01-01.tar.bz2", MODELS, "tar"),
]


def _name(url: str) -> str:
    return urllib.parse.unquote(url.rsplit("/", 1)[1])


def _done_marker(dest: Path, name: str) -> Path:
    return dest / f".done-{name}"


def download(url: str) -> Path:
    name = _name(url)
    CACHE.mkdir(exist_ok=True)
    final = CACHE / name
    part = CACHE / (name + ".part")
    if final.exists():
        return final
    have = part.stat().st_size if part.exists() else 0
    headers = {"User-Agent": "jarvis-setup"}
    if have:
        headers["Range"] = f"bytes={have}-"
    with requests.get(url, stream=True, headers=headers, timeout=60, allow_redirects=True) as r:
        if r.status_code == 416:            # already complete
            part.replace(final)
            return final
        r.raise_for_status()
        if have and r.status_code != 206:   # server ignored the range: start over
            have = 0
        total = have + int(r.headers.get("Content-Length", 0))
        mode = "ab" if have else "wb"
        got, next_report, t0 = have, 0.1, time.time()
        with part.open(mode) as f:
            for chunk in r.iter_content(1 << 20):
                f.write(chunk)
                got += len(chunk)
                if total and got / total >= next_report:
                    rate = (got - have) / max(0.1, time.time() - t0) / 1e6
                    print(f"  {name}: {got / total:.0%} ({rate:.1f} MB/s)", flush=True)
                    next_report += 0.1
    part.replace(final)
    return final


def install(url: str, dest: Path, kind: str) -> str:
    name = _name(url)
    dest.mkdir(parents=True, exist_ok=True)
    if _done_marker(dest, name).exists() or (kind == "file" and (dest / name).exists()):
        return f"skip  {name} (already there)"
    path = download(url)
    if kind == "file":
        shutil.move(str(path), dest / name)
    elif kind == "tar":
        with tarfile.open(path, "r:bz2") as t:
            t.extractall(dest, filter="data")   # refuses paths outside dest
        path.unlink()
        _done_marker(dest, name).touch()
    elif kind == "zip":
        with zipfile.ZipFile(path) as z:
            for member in z.namelist():
                target = (dest / member).resolve()
                if not str(target).startswith(str(dest.resolve())):
                    raise RuntimeError(f"unsafe path in {name}: {member}")
            z.extractall(dest)
        path.unlink()
        _done_marker(dest, name).touch()
    return f"ok    {name}"


# Ask before downloading (with sizes) when run in a terminal. Off in the author's copy
# (a plain run just downloads, as it always has); the public copy turns it on (.publicreplace).
ASK_FIRST = True

USAGE = __doc__


def _missing(items):
    return [it for it in items
            if not (_done_marker(it[1], _name(it[0])).exists()
                    or (it[2] == "file" and (it[1] / _name(it[0])).exists()))]


def _size(url: str) -> int | None:
    try:
        r = requests.head(url, allow_redirects=True, timeout=20,
                          headers={"User-Agent": "jarvis-setup"})
        n = int(r.headers.get("Content-Length", 0))
        return n or None
    except Exception:
        return None


def confirm(items, ask: bool, interactive: bool, read=input) -> bool:
    """True to go ahead. Asks only when asked to and a person is at a terminal."""
    if not ask or not interactive:
        return True
    todo = _missing(items)
    if not todo:
        return True
    total, unknown = 0, 0
    print("To download:")
    for url, _, _ in todo:
        n = _size(url)
        if n is None:
            unknown += 1
        else:
            total += n
        print(f"  {_name(url)}  {'size unknown' if n is None else f'{n / 1e9:.2f} GB'}")
    more = f" (+{unknown} of unknown size)" if unknown else ""
    print(f"About {total / 1e9:.1f} GB{more}. Unpacked, it takes about twice that.")
    answer = read("Download now? [y/N] ").strip().lower()
    return answer in ("y", "yes")


def main(argv=None) -> int:
    argv = sys.argv[1:] if argv is None else argv
    if "-h" in argv or "--help" in argv:
        print(USAGE.strip())
        return 0
    t0 = time.time()
    failed = 0
    items = CANDIDATES if "--candidates" in argv else ITEMS
    ask = (ASK_FIRST or "--ask" in argv) and "--yes" not in argv
    if not confirm(items, ask, sys.stdin is not None and sys.stdin.isatty()):
        print("Nothing downloaded.")
        return 1
    with cf.ThreadPoolExecutor(max_workers=4) as pool:
        jobs = {pool.submit(install, *item): _name(item[0]) for item in items}
        for job in cf.as_completed(jobs):
            try:
                print(job.result(), flush=True)
            except Exception as e:
                failed += 1
                print(f"FAIL  {jobs[job]}: {e}", flush=True)
    print(f"finished in {time.time() - t0:.0f} s, {failed} failed", flush=True)
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
