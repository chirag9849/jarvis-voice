"""Where things live, and which mode this copy runs in."""
from __future__ import annotations

import contextlib
import json
import os
import re
import tempfile
import time
from pathlib import Path

PUBLIC_KEY_FILE = "activation_public.json"
INVITE_FILE = "invite.json"
PACK_ROOT = "SuitePack"                 # the one folder inside a pack zip
VERSION_FILE = "pack_version.json"
VERSION_RE = re.compile(r"\d{8}\.\d{6}")     # a build stamp, day then time: a later one sorts later
LABEL_RE = re.compile(r"\d{1,3}\.\d{1,3}")   # the version people see ("1.2")


class ModeError(Exception):
    """The mode files are not usable. The message is plain words."""


class Layout:
    """Folders of one install. root is the install folder (or, in a test, any folder)."""

    def __init__(self, root, suite_dir=None):
        self.root = Path(root)
        self.suite_dir = Path(suite_dir) if suite_dir else self.root / "suite"
        self.data = self.root / "data"
        self.venvs = self.root / "venvs"

    def venv(self, part_id: str) -> Path:
        return self.venvs / part_id

    def venv_python(self, part_id: str, platform: str, windowless: bool = False) -> Path:
        if platform == "windows":
            return self.venv(part_id) / "Scripts" / ("pythonw.exe" if windowless else "python.exe")
        return self.venv(part_id) / "bin" / "python"


def mode(suite_dir) -> str:
    """"friend" when both PIN files are there, "open" when neither is. Anything else is an error (fail closed)."""
    suite_dir = Path(suite_dir)
    a = (suite_dir / PUBLIC_KEY_FILE).exists()
    b = (suite_dir / INVITE_FILE).exists()
    if a and b:
        return "friend"
    if not a and not b:
        return "open"
    missing = INVITE_FILE if a else PUBLIC_KEY_FILE
    raise ModeError(f"This copy of the Suite is damaged: {missing} is missing. Ask whoever gave it to you for a "
                    "fresh download.")


TRIES = 40               # Windows refuses a file for a moment while another process replaces or reads it
TRY_WAIT_S = 0.05


def read_json(path, limit: int = 256 * 1024):
    """A JSON file as Python data, or None when it is missing, too big or not JSON. A file that Windows holds for a
    moment (another Suite command is replacing it) is tried again, so a reader never mistakes it for a missing one."""
    p = Path(path)
    for _ in range(TRIES):
        try:
            if p.stat().st_size > limit:
                return None
            return json.loads(p.read_text(encoding="utf-8-sig"))
        except PermissionError:
            time.sleep(TRY_WAIT_S)
        except (OSError, ValueError):
            return None
    return None


def write_json(path, data) -> None:
    """Whole file or nothing: written under a temporary name of its own (two Suite commands at once, such as Fix
    while the window reads, must not share one), then moved into place. The move is tried again while Windows holds
    the file for another reader."""
    p = Path(path)
    p.parent.mkdir(parents=True, exist_ok=True)
    handle, tmp = tempfile.mkstemp(dir=p.parent, prefix=p.name + ".", suffix=".tmp")
    try:
        with os.fdopen(handle, "w", encoding="utf-8", newline="\n") as f:
            f.write(json.dumps(data, indent=2, ensure_ascii=False) + "\n")
        for attempt in range(TRIES):
            try:
                os.replace(tmp, p)
                break
            except PermissionError:
                if attempt == TRIES - 1:
                    raise
                time.sleep(TRY_WAIT_S)
    except BaseException:
        with contextlib.suppress(OSError):
            os.unlink(tmp)
        raise


def plain(text, limit: int = 300) -> str:
    """Words from outside, made safe to print: printable characters only, one line."""
    if not isinstance(text, str):
        return ""
    return " ".join("".join(c if c.isprintable() else " " for c in text).split())[:limit]
