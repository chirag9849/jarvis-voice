"""API keys: which ones the chosen parts want, and saving one as a user environment variable. A key several parts share
(contract.SHARED_KEYS: the Claude key) is asked for once and saved under each part's own name for it.

A key value is never printed, logged or put on a command line. The installer sends it on standard input.
"""
from __future__ import annotations

from .contract import SHARED_KEYS
from .world import World

MAX_KEY = 600


class KeyProblem(Exception):
    """A key that cannot be saved, in plain words."""


def _known_envs(shared: str, parts: list) -> list:
    """Every name this shared key goes by: the shared key's own first, then each part's."""
    names = [SHARED_KEYS[shared]["env"]] + [k["env"] for p in parts for k in p.keys if k.get("shared") == shared]
    return list(dict.fromkeys(names))


def shared_value(world: World, shared: str, parts: list) -> str:
    """The key the parts share: the value saved under the shared key's own name, else the first one a part has saved
    under its own. "" when there is none. parts: every part of this copy, not only the chosen ones."""
    for env in _known_envs(shared, parts):
        value = world.get_user_env(env)
        if value:
            return value
    return ""


def shared_twins(world: World, env: str, parts: list, known: list) -> list:
    """The names a value typed for env goes to: env, and every name in parts that shares its key and has no value yet or
    the same value as the shared one. A name that holds a different key of its own is left alone, and a value typed for
    such a name goes to that name only."""
    shared = next((k["shared"] for p in known for k in p.keys if k["env"] == env and k.get("shared")), "")
    if not shared:
        return [env]
    value = shared_value(world, shared, known)
    if world.get_user_env(env) not in (None, "", value):
        return [env]
    names = [k["env"] for p in parts for k in p.keys if k.get("shared") == shared]
    return list(dict.fromkeys([env] + [n for n in names if (world.get_user_env(n) or value) == value]))


def fill_shared(world: World, parts: list, known: list) -> list:
    """Give each of these parts the shared key that is already saved, where its own name for it is still empty (an app
    added later is not asked for the same key again). Nothing that has a value is changed. The names filled."""
    done = []
    for p in parts:
        for k in p.keys:
            if not k.get("shared") or world.get_user_env(k["env"]):
                continue
            value = shared_value(world, k["shared"], known)
            if value:
                world.set_user_env(k["env"], value)
                done.append(k["env"])
    return done


def key_rows(parts: list, world: World, known: list | None = None) -> list:
    """One row per key to ask for, the needed ones first: env (the name the answer goes back under), envs (every name it
    is saved under), need ("required" if any part requires it), name, why, get_url, test, parts (ids), titles, saved.
    Parts that share a key share its row; a part that already has a different key of its own keeps it, in its own row."""
    known = known or parts
    rows: dict = {}
    for p in parts:
        for k in p.keys:
            env, shared, own = k["env"], k.get("shared", ""), False
            group = env
            if shared:
                have = world.get_user_env(env)
                own = bool(have) and have != shared_value(world, shared, known)
                group = env if own else f"shared:{shared}"
            row = rows.setdefault(group, {"env": env, "envs": [], "need": "optional", "name": "", "why": [], "get_url": "",
                                          "test": "", "parts": [], "titles": [], "saved": False, "own": own,
                                          "shared": "" if own else shared})
            if env not in row["envs"]:
                row["envs"].append(env)
            if k["need"] == "required":
                row["need"] = "required"
            if k["why"] not in row["why"]:
                row["why"].append(k["why"])
            for name in ("name", "get_url", "test"):
                row[name] = row[name] or k.get(name, "")
            row["parts"].append(p.id)
            row["titles"].append(p.title)
            if shared and not own:
                home = SHARED_KEYS[shared]["env"]
                row["env"] = home if home in row["envs"] else row["envs"][0]
                row["saved"] = bool(shared_value(world, shared, known))
            else:
                row["saved"] = bool(world.get_user_env(env))
    for row in rows.values():
        row["why"] = SHARED_KEYS[row["shared"]]["why"] if row["shared"] and len(row["parts"]) > 1 else " ".join(row["why"])
        row["name"] = row["name"] or row["env"]
        if row["own"]:
            row["name"] += f" for {' and '.join(row['titles'])}"
    return sorted(rows.values(), key=lambda r: r["need"] != "required")


def save_key(world: World, parts: list, env: str, value: str, trial: bool = False, share_with: list = ()) -> list:
    """Save one key as a user environment variable, and under the names the parts in share_with have for the same shared
    key. The names saved. Only names that some part asks for are accepted. A trial install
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
    names = shared_twins(world, env, list(share_with), parts)
    try:
        for name in names:
            world.set_user_env(name, value)
    except OSError as err:
        raise KeyProblem(str(err) or "Windows did not let the key be saved.") from None
    return names
