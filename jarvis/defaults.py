"""The owner's default apps (2026-11-18 11:25: "Let's say it, by default, chooses Gmail, but
then I ask it to set the new default to Outlook. That should be a feature that gets set for
the general things that I do").

Kinds Jarvis can do in more than one app: email (a draft left ready, tools.email_draft),
ai (a prompt sent to an AI chat, tools.ai_ask) and search (tools.web_search). The `set_default`
action changes one by voice ("make Outlook my default for email"); a named app in a request
("email Rohan on Outlook") is used for that one command only.

Kept in data/settings.json under "defaults" (next to the overlay's theme), only after the
app calls enable(); until then (tests, dry runs) changes stay in this process. Tests that
enable it point FILE at a temp file.
"""
from __future__ import annotations

import json
import logging
import re
import threading

from .config import DATA_DIR

log = logging.getLogger("jarvis")
FILE = DATA_DIR / "settings.json"

# kind -> {key: shown name}; the first is the fallback (search: config's search_engine).
KINDS: dict[str, dict[str, str]] = {
    "email": {"gmail": "Gmail", "outlook": "Outlook"},
    "ai": {"chatgpt": "ChatGPT", "claude": "Claude", "perplexity": "Perplexity"},
    "search": {"google": "Google", "bing": "Bing", "duckduckgo": "DuckDuckGo",
               "brave": "Brave Search"},
}
KIND_NAMES = {"email": "email", "ai": "AI chat", "search": "web search"}
# What he may call them (the hearings' spellings too), squashed: lower case, letters and
# digits only.
_ALIASES = {
    "gmail": "gmail", "googlemail": "gmail", "gmale": "gmail", "gemail": "gmail",
    "outlook": "outlook", "outlookmail": "outlook", "hotmail": "outlook",
    "microsoftoutlook": "outlook", "outlok": "outlook",
    "chatgpt": "chatgpt", "gpt": "chatgpt", "openai": "chatgpt", "chatgbt": "chatgpt",
    "chatgtp": "chatgpt",
    "claude": "claude", "claudeai": "claude", "cloud": "claude", "clod": "claude",
    "perplexity": "perplexity", "perplexityai": "perplexity",
    "google": "google", "googlesearch": "google",
    "bing": "bing", "microsoftbing": "bing",
    "duckduckgo": "duckduckgo", "ddg": "duckduckgo", "duckduck": "duckduckgo",
    "brave": "brave", "bravesearch": "brave",
}

_lock = threading.Lock()
_enabled = False
_memory: dict[str, str] = {}          # changes while not enabled (tests, dry runs)


def enable() -> None:
    """The app's startup: read and save data/settings.json from now on."""
    global _enabled
    _enabled = True


def _squash(name: str) -> str:
    return re.sub(r"[^a-z0-9]", "", (name or "").lower())


def resolve(kind: str, name: str | None) -> str | None:
    """The app key for a name he said, if it's one this kind can use ("Outlook mail" ->
    "outlook"); None otherwise."""
    if kind not in KINDS or not name:
        return None
    key = _ALIASES.get(_squash(name))
    if key is None:
        for word in re.findall(r"[a-z0-9]+", name.lower()):
            key = _ALIASES.get(word)
            if key in KINDS[kind]:
                break
    return key if key in KINDS[kind] else None


def _read() -> dict:
    try:
        data = json.loads(FILE.read_text(encoding="utf-8"))
    except FileNotFoundError:
        return {}
    except Exception:
        return {}
    return data if isinstance(data, dict) else {}


def get(kind: str, cfg: dict | None = None) -> str:
    """His default app for this kind."""
    saved = None
    if _enabled:
        d = _read().get("defaults")
        saved = d.get(kind) if isinstance(d, dict) else None
    else:
        saved = _memory.get(kind)
    if saved in KINDS.get(kind, {}):
        return saved
    if kind == "search":
        engine = ((cfg or {}).get("general") or {}).get("search_engine", "google")
        if engine in KINDS["search"]:
            return engine
    return next(iter(KINDS[kind]))


def name(kind: str, key: str) -> str:
    return KINDS.get(kind, {}).get(key, key)


def choices(kind: str) -> str:
    """'Gmail or Outlook'."""
    names = list(KINDS[kind].values())
    return names[0] if len(names) == 1 else ", ".join(names[:-1]) + " or " + names[-1]


def set_default(kind: str, app: str) -> str:
    """Make app the default for kind; returns its key. ValueError (a sentence for the box)
    when Jarvis can't use that app for it."""
    if kind not in KINDS:
        raise ValueError("I can set the default for email, AI chat or web search.")
    key = resolve(kind, app)
    if key is None:
        raise ValueError(f"For {KIND_NAMES[kind]} I can use {choices(kind)}.")
    with _lock:
        if not _enabled:
            _memory[kind] = key
            return key
        data = {}
        if FILE.exists():
            try:
                data = json.loads(FILE.read_text(encoding="utf-8"))
            except Exception:
                data = None
            if not isinstance(data, dict):
                log.warning("settings: %s isn't readable; starting it again", FILE.name)
                try:
                    FILE.replace(FILE.with_name(FILE.name + ".bad"))
                except OSError:
                    pass
                data = {}
        d = data.get("defaults")
        d = dict(d) if isinstance(d, dict) else {}
        d[kind] = key
        data["defaults"] = d
        FILE.parent.mkdir(parents=True, exist_ok=True)
        FILE.write_text(json.dumps(data), encoding="utf-8")
    log.info("default for %s is now %s", kind, key)
    return key


def summary(cfg: dict | None = None) -> str:
    """'email: Gmail; AI chat: ChatGPT; web search: Google' for the model."""
    return "; ".join(f"{KIND_NAMES[k]}: {name(k, get(k, cfg))}" for k in KINDS)
