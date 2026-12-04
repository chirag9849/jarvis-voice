"""List the public models Jarvis uses and download one by name (by hand only).

    python tools/fetch_models.py               table of public models, sizes, status
    python tools/fetch_models.py --get <name>  download that one model into models/

The table is taken from scripts/setup_models.py. Only public files are here. Windows
programs (the llama.cpp server in runtime/) are not listed: they are for the PC.
Files that already exist are skipped. Nothing here runs from the cloud setup hook.
"""
import bz2
import sys
import tarfile
import urllib.parse
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
MODELS_DIR = ROOT / "models"
SHERPA = "https://github.com/k2-fsa/sherpa-onnx/releases/download"

# name, size in MB (approximate), how to unpack, source URL
MODELS = {
    "qwen3-4b-instruct": (2382, "file", "https://huggingface.co/unsloth/Qwen3-4B-Instruct-2507-GGUF/"
                          "resolve/main/Qwen3-4B-Instruct-2507-Q4_K_M.gguf"),
    "parakeet-tdt-0.6b-v2": (460, "tar", f"{SHERPA}/asr-models/sherpa-onnx-nemo-parakeet-tdt-0.6b-v2-int8.tar.bz2"),
    "nemotron-streaming-0.6b": (442, "tar", f"{SHERPA}/asr-models/"
                                "sherpa-onnx-nemotron-speech-streaming-en-0.6b-160ms-int8-2026-04-25.tar.bz2"),
    "wespeaker-campp": (28, "file", f"{SHERPA}/speaker-recongition-models/wespeaker_en_voxceleb_CAM%2B%2B_LM.onnx"),
    "silero-vad": (1, "file", f"{SHERPA}/asr-models/silero_vad.onnx"),
}

# Never fetched: they are the owner's own or hold his data. They stay on the PC.
PERSONAL = ("hey_jarvis.onnx", "voiceprint", "data", "memory", "enroll", "wake")
PERSONAL_NOTE = ("Personal files (wake model, voiceprint, data/, memory) stay on the PC "
                 "and are never fetched.")


def file_name(url: str) -> str:
    return urllib.parse.unquote(url.rsplit("/", 1)[1])


def is_personal(name: str) -> bool:
    low = name.lower()
    return any(p in low for p in PERSONAL)


def present(name: str, models_dir: Path) -> bool:
    _, kind, url = MODELS[name]
    fname = file_name(url)
    if kind == "file":
        return (Path(models_dir) / fname).exists()
    return (Path(models_dir) / f".done-{fname}").exists()   # same marker as scripts/setup_models.py


def urllib_download(url: str, dest: Path) -> None:
    part = Path(str(dest) + ".part")
    req = urllib.request.Request(url, headers={"User-Agent": "jarvis-fetch"})
    with urllib.request.urlopen(req, timeout=60) as r, part.open("wb") as f:
        while True:
            chunk = r.read(1 << 20)
            if not chunk:
                break
            f.write(chunk)
    part.replace(dest)


def unpack(archive: Path, models_dir: Path) -> None:
    with tarfile.open(archive, "r:bz2") as t:
        t.extractall(models_dir, filter="data")   # refuses paths outside models_dir


def get(name: str, models_dir: Path, downloader, out) -> int:
    if is_personal(name):
        out(f"Refusing '{name}'. {PERSONAL_NOTE}")
        return 2
    if name not in MODELS:
        out(f"Unknown model '{name}'. Names: {', '.join(MODELS)}")
        return 2
    size, kind, url = MODELS[name]
    if present(name, models_dir):
        out(f"Skip {name}: already there.")
        return 0
    models_dir = Path(models_dir)
    models_dir.mkdir(parents=True, exist_ok=True)
    out(f"Downloading {name}, about {size} MB, from {url}")
    dest = models_dir / file_name(url)
    try:
        downloader(url, dest)
        if kind == "tar":
            unpack(dest, models_dir)
            dest.unlink()
            (models_dir / f".done-{file_name(url)}").touch()
    except Exception as exc:
        out(f"Download failed ({type(exc).__name__}): {exc}")
        return 1
    out(f"Done: {name}")
    return 0


def table(models_dir: Path, out) -> None:
    out(f"{'name':26} {'size MB':>8}  {'status':8} source")
    for name, (size, _kind, url) in MODELS.items():
        out(f"{name:26} {size:>8}  {'present' if present(name, models_dir) else 'missing':8} {url}")
    out(PERSONAL_NOTE)


def run(argv=None, models_dir=MODELS_DIR, downloader=urllib_download, out=print) -> int:
    argv = sys.argv[1:] if argv is None else argv
    if "--get" in argv:
        i = argv.index("--get")
        if i + 1 >= len(argv):
            out("Usage: --get <name>")
            return 2
        return get(argv[i + 1], models_dir, downloader, out)
    table(models_dir, out)
    return 0


if __name__ == "__main__":
    sys.exit(run())
