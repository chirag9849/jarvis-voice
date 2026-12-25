"""The one card of the very first start (owner, 25 Dec 2026: a person installs it "who doesnt
understand what this is"): it says Jarvis is ready and what to say. Shown by the listener once the
microphone delivers, once per install. A Jarvis that has ever been given an order is past it.

Tests: `tests/test_firstrun.py`.
"""
from __future__ import annotations

import logging
from pathlib import Path

from . import config

log = logging.getLogger("jarvis")

# "What time is it" is answered on this PC: free, and it works without a key or internet.
CARD = ("Jarvis is ready. Say: \"Hey Jarvis, what time is it?\"\n"
        "No answer? Say it slower, closer to the microphone.")


def _marker() -> Path:
    return config.DATA_DIR / "first_start_done"


def is_first(cfg: dict) -> bool:
    """No order in the command log yet and the card never shown."""
    path = Path((cfg.get("commands") or {}).get("log", "data/command_log.jsonl"))
    path = path if path.is_absolute() else config.DATA_DIR.parent / path
    return not (_marker().exists() or path.exists())


def shown() -> None:
    try:
        _marker().write_text("", encoding="utf-8")
    except OSError:
        log.warning("couldn't note that the first-start card was shown", exc_info=True)
