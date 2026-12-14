"""Test a key before it is saved: one fixed, read-only request to the service the key is for.

The key goes only into that request's header (Telegram: into its address, which is how Telegram's API takes a bot
token). It is never printed, logged, kept or put on a command line, and the answer never repeats it. The service and
its address come from this file only (contract.KEY_TESTS); a suite.json can name a test, never an address.
"""
from __future__ import annotations

import json
import re

from .world import NetworkError, World

TIMEOUT_S = 12
TELEGRAM_RE = re.compile(r"\d{3,15}:[A-Za-z0-9_-]{20,80}")

# result words: ok, bad (the service said no), busy (the service is overloaded or rate-limited: the key is fine),
# offline (no answer at all), error (any other answer), no_test, empty, shape (it cannot be this kind of key)
WORDS = {
    "ok": "This key works.",
    "bad": "The service said this key is not valid. Check that you copied all of it.",
    "busy": "The service is busy right now, but it knows this key. It is fine to save it.",
    "offline": "The service could not be reached, so the key was not tested. You can save it and test it later.",
    "error": "The service gave an answer that could not be read, so the key was not tested. You can save it anyway.",
    "no_test": "There is no test for this one. It is saved as you typed it.",
    "empty": "Nothing was typed.",
    "shape": "This does not look like this kind of key. Check that you copied all of it.",
}
# a key the friend may save: everything except a clear no
USABLE = {"ok", "busy", "offline", "error", "no_test"}


def _ask(world: World, kind: str, key: str):
    if kind == "anthropic":
        return world.http("GET", "https://api.anthropic.com/v1/models?limit=1", None,
                          {"x-api-key": key, "anthropic-version": "2023-06-01", "User-Agent": "Suite-KeyTest/1"},
                          timeout=TIMEOUT_S, max_bytes=64 * 1024)
    if kind == "elevenlabs":
        return world.http("GET", "https://api.elevenlabs.io/v1/user", None,
                          {"xi-api-key": key, "User-Agent": "Suite-KeyTest/1"}, timeout=TIMEOUT_S,
                          max_bytes=64 * 1024)
    if kind == "telegram":
        return world.http("GET", f"https://api.telegram.org/bot{key}/getMe", None, {"User-Agent": "Suite-KeyTest/1"},
                          timeout=TIMEOUT_S, max_bytes=64 * 1024)
    raise ValueError(kind)


def _read(kind: str, reply) -> str:
    code = int(getattr(reply, "status", 0) or 0)
    if code in (401, 403):
        return "bad"
    if code == 404 and kind == "telegram":
        return "bad"                    # Telegram answers 404 for a token that is not a bot
    if code in (429, 529) or code >= 500:
        return "busy" if code in (429, 529) else "error"
    if 200 <= code < 300:
        if kind == "telegram":
            try:
                return "ok" if json.loads(reply.body or b"{}").get("ok") is True else "bad"
            except (ValueError, AttributeError):
                return "error"
        return "ok"
    return "error"


def check_key(world: World, kind: str, value: str) -> dict:
    """{"result", "usable", "words"}. kind is one of contract.KEY_TESTS, or "" when the key has no test."""
    key = (value or "").strip()
    if not key:
        result = "empty"
    elif not kind:
        result = "no_test"
    elif len(key) > 600 or any(ord(c) < 33 or ord(c) == 127 for c in key):
        result = "shape"
    elif kind == "telegram" and not TELEGRAM_RE.fullmatch(key):
        result = "shape"
    else:
        try:
            result = _read(kind, _ask(world, kind, key))
        except NetworkError:
            result = "offline"
        except ValueError:
            result = "no_test"
    return {"result": result, "usable": result in USABLE, "words": WORDS[result]}
