"""Nothing here asks: words that carry no request are dropped before Claude is called.

SHADOW ONLY BY DEFAULT since 2026-12-04 ([askgate] enabled = false, shadow = true): it logs what it
would drop and drops nothing.

Why. In his command log (17 Nov to 2 Dec 2026) one command in five ends as "ignored", and
almost all of those are decided by Claude: a paid call and about 1.9 s with the box up
(and his video turned down) to learn that "Yeah.", "Okay." or a line from a show was not
a request. Worse, a few times Claude did act on such words ("Make" started a video, a
show's goodbye line pressed play at 4 am): the failure rule 27 calls the worst.

What. A request to Jarvis has at least one of: a command word (open, play, shift, set,
turn...; Hindi chalao, bajao, kholo...), a question opener, a wish ("I want"), a thing
Jarvis knows by name (an app, a site, one of his scenes, a word he taught), a number, or
it answers Jarvis's own question. `nothing_asks(text, alt)` is True only when NEITHER
hearing has ANY of them, the words are few (`max_words`), no Hindi-script hearing came
with it, and no question is waiting. Then the app logs "ignored" at once, with no model.

It only ever removes a model call. It never picks an action, so it cannot make Jarvis do
something; the cost of a wrong "nothing asks" is that he says it again (the same as an
"ignored" from Claude today). When unsure, Claude decides as before.

Measured on his log (scripts/eval_askgate.py): see the report.
"""
from __future__ import annotations

import logging
import re
import time

log = logging.getLogger("jarvis.askgate")

DEFAULTS = {
    "enabled": False,        # drop "nothing asks" words before the model
    "shadow": False,         # only log what it would have dropped (command log "askgate")
    "max_words": 8,          # longer talk goes to Claude as before
}

# Command words beyond brain._REQUEST_VERBS and habits' verbs: anything a request to
# Jarvis can start with or hinge on. Kept wide on purpose: a word here only means
# "let Claude look", never "act".
_EXTRA_VERBS = {
    "type", "write", "send", "message", "text", "call", "email", "mail", "draft", "remind",
    "remember", "forget", "save", "note", "scroll", "press", "hit", "click", "tap", "select",
    "pick", "choose", "use", "run", "shut", "terminate", "cancel", "undo", "summarize",
    "summarise", "brief", "tell", "say", "read", "check", "add", "remove", "delete",
    "connect", "disconnect", "lock", "screenshot", "copy", "paste", "enable", "disable",
    "activate", "deactivate", "transfer", "move", "shift", "drag", "snap", "identify",
    "volume", "louder", "quieter", "brightness", "timer", "alarm", "reminder", "fullscreen",
    "maximize", "minimize", "restore", "refresh", "reload", "back", "exit", "quit", "kill",
    "allowed", "aloud", "allow", "label", "labels", "numbers", "like", "subscribe", "follow",
    "download", "install", "update", "sign", "log", "join", "leave", "translate", "define",
    "explain", "compare", "calculate", "convert", "spend", "spent", "cost", "credit",
    "commands", "command", "help", "dictate", "listen", "hearing", "theme", "profile",
    "review", "tour", "presenter", "usual", "again", "same", "another",
    "tab", "tabs", "window", "windows", "monitor", "screen", "display", "speaker",
    "speakers", "headphones", "wifi", "internet", "bluetooth", "song", "songs", "music",
    "video", "videos", "movie", "episode", "season", "playlist", "album", "track",
}
# Things Jarvis knows by name. A hearing naming one may be a clipped request ("... Netflix").
_TARGETS = {
    "jarvis", "netflix", "spotify", "youtube", "brave", "browser", "claude", "chatgpt",
    "whatsapp", "telegram", "gmail", "outlook", "vlc", "prime", "hotstar", "notion",
    "discord", "chrome", "edge", "settings", "explorer", "notepad", "popcorn", "cinema",
    "jukebox", "projector", "relay", "brain", "handy", "wispr", "guardian", "stocks",
    "tasks", "calendar", "reddit", "google", "amazon", "linkedin", "instagram", "steam",
    "powershell", "terminal", "calculator", "downloads", "desktop", "documents",
}
_QUESTION = re.compile(r"\b(?:what|what's|whats|who|who's|when|where|where's|why|how|"
                       r"how's|which|whose|kya|kaun|kab|kahan|kaise|kitna|kitne|kitni)\b")
_WISH = re.compile(r"\b(?:i|me|mujhe|main)\s+(?:really\s+)?(?:want|wanna|would like|need|"
                   r"feel like)\b|\bi'd (?:like|love)\b|\b(?:can|could|would|will) you\b|"
                   r"\bchahiye\b|\bplease\b")
_NOT_LATIN = re.compile(r"[ऀ-ॿ؀-ۿ਀-੿]")   # Hindi / Urdu / Punjabi
_VERBS: set | None = None
_NAMES: set = set()


def _verbs() -> set:
    """Every command word: the brain's request verbs (English and Hindi), the habit
    lane's verbs and the extra ones above."""
    global _VERBS
    if _VERBS is None:
        v = set(_EXTRA_VERBS)
        try:
            from . import brain
            v |= set(brain._REQUEST_VERBS) | set(brain._HINDI_VERBS) | set(brain._HINDI_STEMS)
        except Exception:
            log.debug("askgate: the brain's verb lists didn't load", exc_info=True)
        try:
            from . import habits
            v |= set(habits._VERB_GROUP)
        except Exception:
            log.debug("askgate: the habit verbs didn't load", exc_info=True)
        _VERBS = v
    return _VERBS


def learn_names(names) -> None:
    """Extra names a request may hinge on (his apps, devices, playlists, taught words)."""
    for n in names or ():
        for w in re.findall(r"[a-z0-9]+", str(n).lower()):
            if len(w) >= 3:
                _NAMES.add(w)


def _signal(heard: str | None) -> str:
    """Why this hearing might be a request ("" = nothing in it asks)."""
    if not heard or not str(heard).strip():
        return ""
    raw = str(heard)
    if _NOT_LATIN.search(raw):
        return "other script"
    low = raw.lower().replace("’", "'")
    words = re.findall(r"[a-z0-9']+", low)
    if not words:
        return ""
    verbs = _verbs()
    for w in words:
        base = w.replace("'", "")
        if base in verbs or base in _TARGETS or base in _NAMES:
            return f"word {base!r}"
        if base.isdigit():
            return "a number"
        # A verb glued to its object or in another form ("opens", "playing", "OpenSpotify").
        for v in ("open", "play", "paus", "shift", "switch", "search", "start", "clos",
                  "scroll", "volum", "screen", "mut", "skip", "resum"):
            if len(base) > len(v) and base.startswith(v):
                return f"word like {v!r}"
    if _QUESTION.search(low):
        return "a question"
    if _WISH.search(low):
        return "a wish"
    try:
        from . import brain
        if brain.taught_says(raw) or brain.learned_says(raw):
            return "words he taught"
    except Exception:
        return "can't tell"
    return ""


def check(text: str | None, alt: str | None = None, hindi: str | None = None, *,
          pending: bool = False, cfg: dict | None = None) -> tuple[bool, str]:
    """(nothing asks, why). True only when it is safe to skip the model."""
    cfg = dict(DEFAULTS, **(cfg or {}))
    if pending:
        return False, "an answer to Jarvis's question"
    hears = [h for h in (text, alt) if h and str(h).strip()]
    if not hears:
        return False, "no words"
    if hindi and str(hindi).strip():
        # Whisper's Hindi pass writes the same sounds in Hindi letters: read as Roman
        # letters it is one more hearing (a Hindi command keeps its verb: "gaana chalao").
        try:
            from . import hinglish
            hears.append(hinglish.romanize(str(hindi)))
        except Exception:
            return False, "a Hindi hearing I can't read"
    n = max(len(re.findall(r"[A-Za-z0-9']+", str(h))) for h in hears)
    if n > int(cfg["max_words"]):
        return False, "too long to judge"
    for h in hears:
        why = _signal(h)
        if why:
            return False, why
    # A hard-tier request ("pay the electricity bill", "format the C drive") is never
    # ignored here: the normal path refuses it in red, so he knows it won't be done.
    try:
        from . import agent
        for h in hears:
            kind = agent.hard_request(str(h))
            if kind:
                return False, f"a hard-tier request ({kind})"
    except Exception:
        log.debug("askgate: the hard-tier check failed", exc_info=True)
        return False, "can't tell"
    return True,"no command word, question, wish, name or number in either hearing"


# ---- the live gate ---------------------------------------------------------------------------

_ON = False
_SHADOW = False
_CFG: dict = dict(DEFAULTS)
LAST: dict = {}


def enable(cfg: dict | None = None) -> None:
    global _ON, _SHADOW, _CFG
    _CFG = dict(DEFAULTS, **(cfg or {}))
    _ON = bool(_CFG.get("enabled"))
    _SHADOW = bool(_CFG.get("shadow")) and not _ON


def disable() -> None:
    global _ON, _SHADOW
    _ON = _SHADOW = False


def enabled() -> bool:
    return _ON


def shadowing() -> bool:
    return _SHADOW


def nothing_asks(text: str | None, alt: str | None = None, hindi: str | None = None, *,
                 pending: bool = False) -> bool:
    """True = skip the model and ignore these words. Fills LAST for the command log
    ({drop, why, ms, shadow}). In shadow mode it always returns False."""
    t0 = time.perf_counter()
    LAST.clear()
    if not (_ON or _SHADOW):
        LAST.update(drop=False, why="off")
        return False
    try:
        drop, why = check(text, alt, hindi, pending=pending, cfg=_CFG)
    except Exception:
        log.exception("askgate: the check failed on %r", text)
        drop, why = False, "error"
    LAST.update(drop=drop, why=why, ms=round((time.perf_counter() - t0) * 1000, 3))
    if drop and _SHADOW:
        LAST["shadow"] = True
        log.info("askgate (shadow): %r / %r would be ignored with no model", text, alt)
        return False
    if drop:
        log.info("askgate: %r / %r: %s -> ignored, no model", text, alt, why)
    return drop
