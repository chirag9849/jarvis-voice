"""The 2026-11-20 feature modules, routed in one place (design note: timers,
"summarize this", "brief me", click by numbers, routines, join my next meeting, media
extras, history, PC controls, phone, Telegram, "tell me all commands").

Every feature module follows one contract (listed below):
`ACTIONS`, `match(text, alt)`, optional `asks(text)`, `plan(name, args)`, `COMMANDS`,
`DEFAULTS`, `enable(cfg, ...)`, optional `start(hooks)` / `stop()`.

None of them is a model-visible tool (Claude's strict list is at its cap of 20): they
are internal actions reached by fixed phrases (`match`, before Claude) or, after Claude
answered "I can't" / asked / searched for the same words, by `asks`. The app calls
`enable_all` once at startup (never in tests) and `stop_all` at shut down (a design rule).
Until then everything here is off: `match` returns None and nothing runs.
"""
from __future__ import annotations

import importlib
import logging
import threading

log = logging.getLogger("jarvis.extras")

# The order matters: the first module whose match() says yes wins. Saved routine names
# The commands page before brief / help words; timers before routines (routines
# registers timers.on_end when it is enabled).
MODULES = ("commands_page", "profiles", "scroll", "wincontrol", "hearing", "handy", "timers",
           "routines",
           "brief", "summarize", "meeting", "passwords", "typer", "labels", "mediaextra", "history",
           "pccontrol", "phoneir", "telegram_link", "appletv", "streaming_flow", "fastlane")
# jarvis.hearing / jarvis.handy (2026-11-27): "use local hearing" / "use ElevenLabs
# hearing" switch Jarvis's hearing; "open Handy" = Handy dictation like Wispr Flow.
# jarvis.scroll (2026-11-27): "scroll", "scroll down a bit", "page down": the window in
# front; whole-request phrases only, before typer / labels / fastlane.
# jarvis.passwords (2026-12-22): "type my password", before typer, which refuses it.
# jarvis.profiles (2026-11-22): "set my Netflix profile to X" and the like; only phrases
# with "profile" and a site in them, before the streaming / Netflix lanes.
# jarvis.appletv (2026-11-21): Apple TV in its own app, before the browser players' lanes.
# streaming_flow (2026-11-21): "play / open / search X on Prime Video / Hotstar", "play
# Prime Video"; only phrases that name the site, so nothing before it takes them.
# jarvis.phone (KDE Connect) was removed 2026-11-21 (owner: "I don't need the KDE Connect
# features"). Telegram is the phone link now.

_lock = threading.Lock()
_loaded: dict[str, object] = {}
_failed: set[str] = set()
_on = False


def _load(name: str):
    """The module, or None when it's missing or broken (logged once)."""
    with _lock:
        if name in _loaded:
            return _loaded[name]
        if name in _failed:
            return None
        try:
            mod = importlib.import_module(f"jarvis.{name}")
        except Exception:
            log.exception("feature module %s didn't load", name)
            _failed.add(name)
            return None
        _loaded[name] = mod
        return mod


def modules(names=None) -> list:
    names = MODULES if names is None else names
    return [m for m in (_load(n) for n in names) if m is not None]


def actions() -> set[str]:
    """Every internal action the feature modules handle."""
    out: set[str] = set()
    for m in modules():
        out |= set(getattr(m, "ACTIONS", ()) or ())
    return out


def owner_of(name: str):
    for m in modules():
        if name in (getattr(m, "ACTIONS", ()) or ()):
            return m
    return None


def section(cfg: dict | None, name: str) -> dict:
    """A module's settings: its own DEFAULTS, with config.toml's [<name>] over them."""
    mod = _load(name)
    out = dict(getattr(mod, "DEFAULTS", {}) or {}) if mod is not None else {}
    out.update(dict((cfg or {}).get(name) or {}))
    return out


def enabled() -> bool:
    return _on


def _call(mod, fn: str, *args, **kw):
    f = getattr(mod, fn, None)
    if f is None:
        return None
    return f(*args, **kw)


def enable_all(cfg: dict, hooks, start: bool = True) -> list[str]:
    """Called once by app._startup: each module's enable(settings[, hooks=]) then
    start(hooks). A module that fails is logged and left off; the rest go on. start
    False (a --dry-run): the modules decide, but none of their threads start (no
    Telegram polling next to a real Jarvis, no timer waker)."""
    global _on
    started = []
    for name in MODULES:
        mod = _load(name)
        if mod is None:
            continue
        settings = section(cfg, name)
        # Shared settings a module may read from its own section: the Brave path and
        # the Claude model (jarvis.summarize, jarvis.meeting).
        settings.setdefault("browser", ((cfg or {}).get("general") or {}).get("browser"))
        settings.setdefault("model", ((cfg or {}).get("llm") or {}).get(
            "claude_model", "claude-haiku-5-5"))
        if settings.get("enabled", True) is False:
            log.info("%s: off in config.toml", name)
            continue
        try:
            fn = getattr(mod, "enable", None)
            if fn is not None:
                # Only the keywords a module's enable() takes: hooks, and the Brave path
                # for modules that open pages (jarvis.commands_page).
                import inspect
                params = inspect.signature(fn).parameters
                app = getattr(hooks, "app", None)
                extra = {"hooks": hooks,
                         "browser": ((cfg or {}).get("general") or {}).get("browser"),
                         "memory": getattr(app, "memory", None),
                         "tools": getattr(app, "tools", None)}
                fn(settings, **{k: v for k, v in extra.items() if k in params})
            if start and hasattr(mod, "start"):
                mod.start(hooks)
            started.append(name)
        except Exception:
            log.exception("feature module %s didn't start", name)
    _on = True
    log.info("feature modules on: %s", ", ".join(started) or "none")
    return started


def stop_all() -> None:
    """Jarvis is shutting down (a design rule): every module's threads stop."""
    global _on
    _on = False
    for mod in list(_loaded.values()):
        try:
            _call(mod, "stop")
        except Exception:
            log.exception("stopping %s", getattr(mod, "__name__", mod))


def match(text: str, alt: str | None = None):
    """(name, args) from the first feature module whose fixed phrases match, else None."""
    if not _on or not text:
        return None
    for mod in modules():
        fn = getattr(mod, "match", None)
        if fn is None:
            continue
        try:
            got = fn(text, alt)
            if not got and alt and alt.strip() and close_hearings(text, alt):
                # The two hearings are nearly the same words and one of them is the
                # request: one misheard word ("Pair my Telegram." / "Bear my telegram.",
                # design note, three tries all went to Claude) is not a
                # different request. A TV line differs from his words much more.
                got = fn(text, None) or fn(alt.strip().lstrip("-*.,:; ").strip(), None)
                if got:
                    log.info("%s: %r / %r are close hearings of one request",
                             mod.__name__, text, alt)
        except Exception:
            log.exception("%s.match failed on %r", mod.__name__, text)
            continue
        if got:
            return got
    return None


CLOSE_HEARINGS = 0.72      # difflib ratio of the normalized hearings


def close_hearings(a: str, b: str) -> bool:
    """Two hearings of the same request with a word or two misheard ("pair my telegram" /
    "bear my telegram" 0.94, "payeer mytelegram" / "pair my telegram" 0.85), not two
    different sentences ("pause the video" / "how was the pretty account" 0.40)."""
    from difflib import SequenceMatcher
    from .commands import normalize
    x, y = normalize(a or ""), normalize(b or "")
    if not x or not y:
        return False
    return SequenceMatcher(None, x, y).ratio() >= CLOSE_HEARINGS


def asks(text: str):
    """The looser, still request-only checks, after Claude didn't do it."""
    if not _on or not text:
        return None
    for mod in modules():
        fn = getattr(mod, "asks", None)
        if fn is None:
            continue
        try:
            got = fn(text)
        except Exception:
            log.exception("%s.asks failed on %r", mod.__name__, text)
            continue
        if got:
            return got
    return None


def plan(name: str, args: dict | None):
    """The Plan for a feature action, None for every other action."""
    mod = owner_of(name)
    if mod is None:
        return None
    return mod.plan(name, dict(args or {}))


def answer_pending(text: str):
    """A feature module waiting for his answer (a routine's "save it?" or "delete it?",
    jarvis.routines.waiting / answer): (name, args) for his reply, else None."""
    if not _on or not text:
        return None
    for mod in modules():
        waiting = getattr(mod, "waiting", None)
        if waiting is None or not hasattr(mod, "answer"):
            continue
        try:
            if waiting():
                got = mod.answer(text)
                if got:
                    return got
        except Exception:
            log.exception("%s.answer failed on %r", mod.__name__, text)
    return None


def waiting() -> bool:
    """Does a feature module wait for his answer right now (a routine's "save it?")? The
    habit lane decides nothing then (jarvis.habits, 2026-11-21)."""
    if not _on:
        return False
    for mod in modules():
        fn = getattr(mod, "waiting", None)
        if fn is None or not hasattr(mod, "answer"):
            continue
        try:
            if fn():
                return True
        except Exception:
            log.exception("%s.waiting failed", mod.__name__)
    return False
