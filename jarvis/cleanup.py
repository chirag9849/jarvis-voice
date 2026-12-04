"""Clears old files out of the Windows user Temp folder every few days.

Runs only while Jarvis is on: once at startup and then once a day, and only
does anything if `every_days` have passed since the last run.

Rules, deliberately strict because deletion here is permanent (no Recycle Bin):
  - only this user's Temp folder (...\\AppData\\Local\\Temp), checked before starting
  - only files nothing has created or modified for `min_age_days`
  - never follows symlinks, junctions or any other reparse point
  - skips Claude Code's working folder ("claude")
  - files in use can't be deleted on Windows; they're counted and left alone
  - empty folders are removed only if they're old too

    python -m jarvis.cleanup --preview     # show what would go, delete nothing
"""
from __future__ import annotations

import argparse
import json
import logging
import os
import stat
import tempfile
import time
from collections import Counter
from dataclasses import asdict, dataclass, field
from pathlib import Path

from .config import DATA_DIR

log = logging.getLogger("jarvis")
STATE = DATA_DIR / "cleanup.json"
SKIP_TOP = {"claude"}
REPARSE = 0x400   # FILE_ATTRIBUTE_REPARSE_POINT


@dataclass
class Result:
    files: int = 0
    bytes: int = 0
    skipped: int = 0
    dirs: int = 0
    seconds: float = 0.0
    by_folder: Counter = field(default_factory=Counter)

    def summary(self) -> str:
        return (f"{self.files} files, {human(self.bytes)} freed, {self.dirs} empty folders removed, "
                f"{self.skipped} in use and skipped, {self.seconds:.1f} s")


def human(n: float) -> str:
    for unit in ("bytes", "KB", "MB", "GB"):
        if n < 1024 or unit == "GB":
            return f"{n:.0f} {unit}" if unit in ("bytes", "KB") else f"{n:.1f} {unit}"
        n /= 1024
    return f"{n:.1f} GB"


def temp_root() -> Path:
    """This user's Temp folder, or an error if it isn't where it should be."""
    root = Path(tempfile.gettempdir()).resolve()
    home = Path(os.environ.get("USERPROFILE", "")).resolve()
    expected = (home / "AppData" / "Local" / "Temp").resolve()
    if root != expected:
        raise RuntimeError(f"Temp folder is {root}, expected {expected}; not cleaning")
    return root


def clean(root: Path, min_age_days: float, dry_run: bool = False,
          now: float | None = None) -> Result:
    cutoff = (now or time.time()) - min_age_days * 86400
    res = Result()
    t0 = time.monotonic()

    def old(st: os.stat_result) -> bool:
        # creation time catches files unpacked with old modified dates
        return max(st.st_mtime, st.st_ctime) < cutoff

    def walk(folder: str, top: str) -> None:
        try:
            entries = list(os.scandir(folder))
        except OSError:
            return
        for e in entries:
            try:
                st = e.stat(follow_symlinks=False)
            except OSError:
                continue
            if e.is_symlink() or e.is_junction() or st.st_file_attributes & REPARSE:
                continue                                  # never follow or delete links
            bucket = top or e.name
            if stat.S_ISDIR(st.st_mode):
                if not top and e.name.lower() in SKIP_TOP:
                    continue
                walk(e.path, bucket)
                if old(st):
                    try:
                        if not dry_run:
                            os.rmdir(e.path)              # only succeeds if empty
                        elif any(True for _ in os.scandir(e.path)):
                            continue
                        res.dirs += 1
                    except OSError:
                        pass
            elif stat.S_ISREG(st.st_mode) and old(st):
                try:
                    if not dry_run:
                        os.remove(e.path)
                    res.files += 1
                    res.bytes += st.st_size
                    res.by_folder[bucket] += st.st_size
                except OSError:
                    res.skipped += 1                      # in use, read-only, or no access

    walk(str(root), "")
    res.seconds = time.monotonic() - t0
    return res


def _load_state() -> dict:
    try:
        return json.loads(STATE.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def maybe_clean(cfg: dict) -> Result | None:
    """Clean if it's due. Returns None when nothing ran."""
    if not cfg.get("enabled", False):
        return None
    state = _load_state()
    if time.time() - state.get("last_run", 0) < float(cfg["every_days"]) * 86400:
        return None
    res = clean(temp_root(), float(cfg["min_age_days"]))
    d = asdict(res)
    d.pop("by_folder")
    STATE.write_text(json.dumps({"last_run": time.time(),
                                 "last_run_at": time.strftime("%Y-%m-%d %H:%M"),
                                 "last_result": d}, indent=2), encoding="utf-8")
    log.info("temp cleanup: %s", res.summary())
    return res


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--preview", action="store_true", help="list what would be deleted")
    args = ap.parse_args()
    from .config import load_config
    cfg = load_config()["cleanup"]
    if not args.preview:
        raise SystemExit("Use --preview. Real cleanups run automatically while Jarvis is on.")
    root = temp_root()
    res = clean(root, float(cfg["min_age_days"]), dry_run=True)
    print(f"Temp folder: {root}")
    print(f"Would delete: {res.summary()}")
    print("Biggest items:")
    for name, size in res.by_folder.most_common(10):
        print(f"  {human(size):>9}  {name}")
    st = _load_state()
    print("Last real cleanup:", st.get("last_run_at", "never"))


if __name__ == "__main__":
    main()
