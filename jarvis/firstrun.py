"""The one card of the very first start (owner, 25 Dec 2026: a person installs it "who doesnt
understand what this is"): it says Jarvis is ready and what to say. Shown by the listener once the
microphone delivers, once per install; on a friend's PC the tour (jarvis.commands_page) opens with it. A Jarvis that has ever been given an order is past it.

Tests: `tests/test_firstrun.py`.
"""
from __future__ import annotations

import logging
import threading
import time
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
        return                                  # it would open at every start
    if config.EXAMPLE_FALLBACK:                 # the public copy: a friend's install, never the author's own
        threading.Thread(target=_tour, daemon=True).start()      # not on the listener's thread: a browser takes its time


def _tour() -> None:
    try:
        from . import commands_page
        for _ in range(60):                     # the feature modules come up a few seconds after the microphone
            if commands_page.enabled():
                break
            time.sleep(1)
        commands_page.plan("commands_page", {"bucket": "tour"}).run()
    except Exception:
        log.warning("couldn't open the tour", exc_info=True)
