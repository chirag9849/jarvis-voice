"""Downloads the free models and the llama.cpp server Jarvis needs.

    .venv\\Scripts\\python scripts\\setup_models.py [--yes] [--ask] [--remove-backup] [--candidates]

Safe to re-run: finished files are skipped and half-finished downloads resume.
A plain run (and --yes) fetches the core set only: the speech and wake word models (about 1 GB).
--remove-backup deletes what the backup brain (Qwen3-4B and llama.cpp, gone since 2026-12-29) downloaded and
nothing else; the Friend Suite runs it at install and update. It does nothing where models/ is a link: those
files are kept somewhere else by hand.
A plain run (or --ask) lists what is still missing with its download size and asks before starting
(only when run in a terminal); --yes never asks. --candidates fetches the speech
models that were tried and not kept.
"""
from __future__ import annotations

import concurrent.futures as cf
import hashlib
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

# (url, where it ends up, how to unpack)
ITEMS = [
    # v3 since 2026-12-25 (v2 before; an installed v2 folder stays as the fallback).
    (f"{SHERPA}/asr-models/sherpa-onnx-nemo-parakeet-tdt-0.6b-v3-int8.tar.bz2", MODELS, "tar"),
    (f"{SHERPA}/asr-models/"
     "sherpa-onnx-nemotron-speech-streaming-en-0.6b-160ms-int8-2026-04-25.tar.bz2", MODELS, "tar"),
    (f"{SHERPA}/speaker-recongition-models/"
     + urllib.parse.quote("wespeaker_en_voxceleb_CAM++_LM.onnx"), MODELS, "file"),
    (f"{SHERPA}/asr-models/silero_vad.onnx", MODELS, "file"),
    ("https://github.com/livekit/livekit-wakeword/releases/download/v2.1.2/hey_jarvis.onnx",
     MODELS, "file"),
]

# Checked before unpacking (the release page's own digest, 2026-12-25; the file was
# uploaded again that day with the encoder's weights in a file of their own).
SHA256 = {
    "sherpa-onnx-nemo-parakeet-tdt-0.6b-v3-int8.tar.bz2":
        "45894326b0394a80b928be7f80dad937e94275acd0ebbd8de356c95f4d539f9d",
}

# v3 as plain files at one fixed commit of the same maintainer's Hugging Face copy (2026-12-25): the
# release page can upload an archive again under the same name, a commit cannot change. Fetched first;
# the archive is the second source. tokens.txt is last, so a half folder never counts as the model.
FIXED = {
    "sherpa-onnx-nemo-parakeet-tdt-0.6b-v3-int8.tar.bz2": (
        "https://huggingface.co/csukuangfj/sherpa-onnx-nemo-parakeet-tdt-0.6b-v3-int8/"
        "resolve/1b9656b62082e659d631466eedad15e7fa75b2e0/",
        672_485_027,                        # bytes in all, for the size question
        dict(reversed(line.split()) for line in """
            75746d7d8c3c386eb12e4a853f97bc821c577f2635aba078777ed3466c5dfd2f  encoder.int8.onnx
            0222a86147299d4dee90edf95b6d13827edb42ad8b7c9cf0b2582f030937c0b5  decoder.int8.onnx
            cbd02f3696e9944970111fb439d9c3fd365a80374565f13f2b9c7007d253fc98  joiner.int8.onnx
            41d5e71b3591642eff088151efd7acd4e750124cc0054c8ba9fa3245187a4804  bpe.vocab
            36d3c4845b9808a1656a2a2e92d884590e2db94389e6fe559643291ae0cd3710  test_wavs/de.wav
            148b936b43ce7c546a866e64da059f0458aee2d65e617f16e9d94f06e8d99ed6  test_wavs/en.wav
            49fd2cfa4b62db7068143c582b35de9d31ec2733495ece3611105131d21de06c  test_wavs/es.wav
            b59be4349b92d344fb903677165eaf4694025d1ab119c608726ecbcb3164b528  test_wavs/fr.wav
            d58544679ea4bc6ac563d1f545eb7d474bd6cfa467f0a6e2c1dc1c7d37e3c35d  tokens.txt
        """.strip().splitlines())),
}

# What the backup brain downloaded until 2026-12-29 (about 3 GB), for remove_backup.
BACKUP_MODEL = "Qwen3-4B-Instruct-2507-Q4_K_M.gguf"
BACKUP_ZIPS = [f"llama-{LLAMA_TAG}-bin-win-cuda-13.5-x64.zip", "cudart-llama-bin-win-cuda-13.5-x64.zip"]
# The names those two zips unpack into runtime/llama; anything else in that folder is not ours.
LLAMA_FILES = ["llama*.exe", "llama*.dll", "ggml*.exe", "ggml*.dll", "mtmd*.dll", "libomp.dll", "cudart64_13.dll",
               "cublas64_13.dll", "cublasLt64_13.dll", "LICENSE-*"]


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


def _linked(path: Path) -> bool:
    """A link or junction anywhere from ROOT down to path: what lies behind it is not this install's own."""
    return path.resolve() != ROOT.resolve() / path.relative_to(ROOT)


def remove_backup(say=print) -> int:
    """Delete what setup downloaded for the backup brain and nothing else: the model file, llama.cpp's own files and
    their cached downloads. 0 when they are all gone (also when they were never there)."""
    if _linked(MODELS) or _linked(RUNTIME):
        say("backup brain: models or runtime is a link to another folder, so nothing is removed")
        return 0
    llama = RUNTIME / "llama"
    targets = [MODELS / BACKUP_MODEL]
    targets += [CACHE / (name + end) for name in (BACKUP_MODEL, *BACKUP_ZIPS) for end in ("", ".part")]
    marks = [_done_marker(llama, name) for name in BACKUP_ZIPS]
    # only where setup itself unpacked (its marker, or the archive it never finished with)
    if any(p.exists() for p in [*marks, *(CACHE / name for name in BACKUP_ZIPS)]):
        targets += [p for pattern in LLAMA_FILES for p in llama.glob(pattern)]
    gone, left = 0, 0
    for path in [*dict.fromkeys(targets), *marks]:
        if path in marks and left:
            break                        # the markers stay, so the next try still knows the folder is ours
        if not path.is_file() or _linked(path):
            continue
        try:
            path.unlink()
            gone += 1
        except OSError as e:
            left += 1
            say(f"FAIL  {path.name}: {e}")
    if llama.is_dir() and not _linked(llama) and not any(llama.iterdir()):
        llama.rmdir()
    say(f"backup brain: {gone} files removed, {left} could not be removed" if gone or left
        else "backup brain: nothing to remove")
    return 1 if left else 0


def _name(url: str) -> str:
    return urllib.parse.unquote(url.rsplit("/", 1)[1])


def _done_marker(dest: Path, name: str) -> Path:
    return dest / f".done-{name}"


TRIES, RETRY_WAIT_S = 4, 5      # a slow or dropping connection: go on from where it stopped, then give up


def download(url: str, name: str = "") -> Path:
    name = name or _name(url)
    for left in range(TRIES - 1, -1, -1):
        try:
            return _download_once(url, name)
        except (requests.ConnectionError, requests.Timeout, requests.exceptions.ChunkedEncodingError):
            if not left:
                raise
            print(f"  {name}: the connection was cut, going on in {RETRY_WAIT_S} s", flush=True)
            time.sleep(RETRY_WAIT_S)
    raise AssertionError("not reached")


def _damaged(err: Exception) -> bool:
    """The archive itself cannot be read (not a full disk or a locked folder, which have an error number)."""
    return isinstance(err, (tarfile.TarError, zipfile.BadZipFile, EOFError)) or (
        isinstance(err, OSError) and err.errno is None)


def _download_once(url: str, name: str) -> Path:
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
    if name in FIXED:
        try:
            return _install_fixed(name, dest)
        except Exception as e:
            print(f"  {name}: the fixed copy failed ({e}), trying the release page", flush=True)
    path = download(url)
    if name in SHA256:
        _check(path, SHA256[name])
    try:
        return _unpack(path, dest, kind, name)
    except Exception as err:
        if kind != "file" and _damaged(err):
            path.unlink(missing_ok=True)        # else every later try would read the same damaged file
            raise RuntimeError(f"the download was damaged and is fetched again on the next try ({err})") from err
        raise


def _sha256(path: Path) -> str:
    with path.open("rb") as f:
        return hashlib.file_digest(f, "sha256").hexdigest()


def _check(path: Path, digest: str) -> None:
    if _sha256(path) != digest:
        path.unlink(missing_ok=True)
        raise RuntimeError("the download is not the expected file (SHA-256) and was deleted")


def _install_fixed(name: str, dest: Path) -> str:
    base, _, files = FIXED[name]
    folder = dest / name.removesuffix(".tar.bz2")
    for rel, digest in files.items():
        out = folder / rel
        if out.is_file() and _sha256(out) == digest:
            continue
        # in downloads/ under the folder's name too: other models have an encoder.int8.onnx
        path = download(base + rel, f"{folder.name}.{out.name}")
        _check(path, digest)
        out.parent.mkdir(parents=True, exist_ok=True)
        shutil.move(str(path), out)
    _done_marker(dest, name).touch()
    return f"ok    {name}"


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
        fixed = FIXED.get(_name(url))
        n = fixed[1] if fixed else _size(url)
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
    if failed:
        print(f"{failed} of {len(items)} downloads did not finish. Check the internet and the free disk space, then "
              "run this again: what is here already is kept.", flush=True)
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
