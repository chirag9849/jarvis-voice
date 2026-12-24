"""Downloads the free models and the llama.cpp server Jarvis needs.

    .venv\\Scripts\\python scripts\\setup_models.py [--yes] [--ask] [--backup] [--remove-backup] [--candidates]

Safe to re-run: finished files are skipped and half-finished downloads resume.
A plain run (and --yes) fetches the core set only: the speech and wake word models (about 1 GB).
--backup also fetches the backup brain (Qwen3-4B and the llama.cpp CUDA build, about 3 GB; it needs an
NVIDIA graphics card and only answers when Claude cannot). --remove-backup deletes those files and
nothing else (2026-12-10: the Friend Suite offers the backup brain as an option).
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
    (f"{SHERPA}/asr-models/sherpa-onnx-nemo-parakeet-tdt-0.6b-v2-int8.tar.bz2", MODELS, "tar"),
    (f"{SHERPA}/asr-models/"
     "sherpa-onnx-nemotron-speech-streaming-en-0.6b-160ms-int8-2026-04-25.tar.bz2", MODELS, "tar"),
    (f"{SHERPA}/speaker-recongition-models/"
     + urllib.parse.quote("wespeaker_en_voxceleb_CAM++_LM.onnx"), MODELS, "file"),
    (f"{SHERPA}/asr-models/silero_vad.onnx", MODELS, "file"),
    ("https://github.com/livekit/livekit-wakeword/releases/download/v2.1.2/hey_jarvis.onnx",
     MODELS, "file"),
]

# The backup brain (optional, 2026-12-10): the local model that answers only when Claude cannot, and the
# llama.cpp server that runs it. About 3 GB; the CUDA build needs an NVIDIA graphics card.
BACKUP = [
    ("https://huggingface.co/unsloth/Qwen3-4B-Instruct-2507-GGUF/resolve/main/"
     "Qwen3-4B-Instruct-2507-Q4_K_M.gguf", MODELS, "file"),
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


def remove_backup(say=print) -> int:
    """Delete the backup brain's files and nothing else: the model file, the llama.cpp folder and their cached
    downloads. 0 when they are all gone (also when they were never there)."""
    gone, left = 0, 0
    targets = []
    for url, dest, kind in BACKUP:
        name = _name(url)
        targets.append(dest / name if kind == "file" else dest)       # a zip's folder: runtime/llama
        targets += [CACHE / name, CACHE / (name + ".part")]
    for path in dict.fromkeys(targets):
        if not (path.exists() or path.is_symlink()):
            continue
        try:
            if path.is_dir() and not path.is_symlink():
                shutil.rmtree(path)
            else:
                path.unlink()
            gone += 1
            say(f"removed {path.name}")
        except OSError as e:
            left += 1
            say(f"FAIL  {path.name}: {e}")
    say(f"backup brain: {gone} removed, {left} could not be removed" if gone or left
        else "backup brain: nothing to remove")
    return 1 if left else 0


def _name(url: str) -> str:
    return urllib.parse.unquote(url.rsplit("/", 1)[1])


def _done_marker(dest: Path, name: str) -> Path:
    return dest / f".done-{name}"


TRIES, RETRY_WAIT_S = 4, 5      # a slow or dropping connection: go on from where it stopped, then give up


def download(url: str) -> Path:
    for left in range(TRIES - 1, -1, -1):
        try:
            return _download_once(url)
        except (requests.ConnectionError, requests.Timeout, requests.exceptions.ChunkedEncodingError):
            if not left:
                raise
            print(f"  {_name(url)}: the connection was cut, going on in {RETRY_WAIT_S} s", flush=True)
            time.sleep(RETRY_WAIT_S)
    raise AssertionError("not reached")


def _damaged(err: Exception) -> bool:
    """The archive itself cannot be read (not a full disk or a locked folder, which have an error number)."""
    return isinstance(err, (tarfile.TarError, zipfile.BadZipFile, EOFError)) or (
        isinstance(err, OSError) and err.errno is None)


def _download_once(url: str) -> Path:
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
    try:
        return _unpack(path, dest, kind, name)
    except Exception as err:
        if kind != "file" and _damaged(err):
            path.unlink(missing_ok=True)        # else every later try would read the same damaged file
            raise RuntimeError(f"the download was damaged and is fetched again on the next try ({err})") from err
        raise


def _unpack(path: Path, dest: Path, kind: str, name: str) -> str:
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
    if "--remove-backup" in argv:
        return remove_backup()
    items = CANDIDATES if "--candidates" in argv else ITEMS + (BACKUP if "--backup" in argv else [])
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
