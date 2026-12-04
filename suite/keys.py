"""API keys: which ones the chosen parts want, and saving one as a user environment variable.

A key value is never printed, logged or put on a command line. The installer sends it on standard input.
"""
from __future__ import annotations

from .world import World

MAX_KEY = 600


class KeyProblem(Exception):
    """A key that cannot be saved, in plain words."""


def key_rows(parts: list, world: World) -> list:
    """One row per key name across the parts: env, need ("required" if any part requires it), why, parts, saved."""
    rows: dict = {}
    for p in parts:
        for k in p.keys:
            row = rows.setdefault(k["env"], {"env": k["env"], "need": "optional", "why": [], "parts": [], "saved": False})
            if k["need"] == "required":
                row["need"] = "required"
            if k["why"] not in row["why"]:
                row["why"].append(k["why"])
            row["parts"].append(p.id)
    for row in rows.values():
        row["why"] = " ".join(row["why"])
        row["saved"] = bool(world.get_user_env(row["env"]))
    return list(rows.values())


def save_key(world: World, parts: list, env: str, value: str, trial: bool = False) -> None:
    """Save one key as a user environment variable. Only names that some part asks for are accepted. A trial install
    saves none: the names (ANTHROPIC_API_KEY...) are user-wide, and a PC with a real install already uses them."""
    if trial:
        raise KeyProblem("A trial install saves no keys, so nothing was saved.")
    allowed = {k["env"] for p in parts for k in p.keys}
    if env not in allowed:
        raise KeyProblem(f"No part asks for a key called {env}.")
    value = (value or "").strip()
    if not value:
        raise KeyProblem("Nothing was typed, so nothing was saved.")
    if len(value) > MAX_KEY or any(ord(c) < 32 or ord(c) == 127 for c in value):
        raise KeyProblem("That does not look like a key (it is too long or has a line break). Nothing was saved.")
    try:
        world.set_user_env(env, value)
    except OSError as err:
        raise KeyProblem(str(err) or "Windows did not let the key be saved.") from None
