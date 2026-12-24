"""Lets a slow action say what it's doing in the island while it runs.

Design note: "While it runs, it has to keep showing me that it's thinking about
it or working on it. Otherwise, I don't know when it has stopped thinking about it, and I
have to do it manually." The app connects this to the overlay while an action runs
(`app._run_plan`); anywhere else (tests, scripts) it does nothing.
"""
from __future__ import annotations

import logging
import threading

log = logging.getLogger("jarvis")
_lock = threading.Lock()
_sink = None
_hold = None


def set_sink(fn) -> None:
    """fn(status, text) shows it; None stops showing."""
    global _sink
    with _lock:
        _sink = fn


def set_hold(fn) -> None:
    """Control mode (jarvis.control_live): fn() waits while the running task is paused
    because he uses the PC, and returns True when the screen must be looked at afresh."""
    global _hold
    _hold = fn


def hold() -> bool:
    """Right before looking or acting. Outside control mode: False, at once."""
    fn = _hold
    return bool(fn()) if fn is not None else False


def say(status: str, text: str | None = None) -> None:
    """Show `status` (and `text`) in the island if an action is running."""
    with _lock:
        fn = _sink
    if fn is None:
        return
    try:
        from .redact import mask           # never a password typed from Telegram
        fn(mask(status), mask(text))
    except Exception:
        log.debug("couldn't show progress", exc_info=True)
