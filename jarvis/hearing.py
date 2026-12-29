"""Which hearing Jarvis uses: the cloud (ElevenLabs Scribe, the main one) or only this PC.

Design note: "I would like to have an option to switch to that so that it runs on
my local Handy too, to pick up words with the same context as the one that I'm currently
using (so that I can run it for free and maybe slightly faster because it's on my local
desktop) ... so I can switch that thing as I wish and when I want to."

Handy (his dictation app) has no way for another program to send it audio, so Jarvis
can't borrow its model. "Local" uses Jarvis's own models on this PC instead: Whisper
large-v3 (GPU) as the main hearing, its Hindi pass, Parakeet (CPU) as the fallback, and
the same name dictionary (jarvis.vocab: candidates, the second Whisper pass with his
names) and command context as always. Free. It is exactly the path Jarvis already uses
when ElevenLabs is paused for credit, without the credit notice. During a GPU game
Whisper stops (a design rule); since 2026-11-27 (owner: "when the game is running, Telegram
voice notes and everything basically runs on the 11 labs model ... so that it doesn't
use my GPU only when the game is running. But rest every time ... my local model")
local hearing then uses ElevenLabs until the game ends (`[hearing] cloud_while_gaming`,
default true; false = Parakeet alone during games, the old way).

- mode() -> "cloud" | "local" (his choice); local_only() -> the hearing in effect now
  (False while a game runs with cloud_while_gaming); set_mode(mode) (data/hearing.json).
- Feature module: action `hearing {op: local|cloud|status}` by fixed phrases ("use
  local hearing", "switch hearing to Handy", "use ElevenLabs hearing again", "which
  hearing am I on"). `scribe.Scribe.available()` and whisper's Hindi upkeep read it.
Off until enable() (the app); tests change it in memory only.
"""
from __future__ import annotations

import json
import logging
import re
import threading

from .config import DATA_DIR
from .commands import normalize_or_empty as _norm

log = logging.getLogger("jarvis")

ACTIONS = frozenset({"hearing"})
FILE = DATA_DIR / "hearing.json"
DEFAULTS = {"enabled": True, "cloud_while_gaming": True}
MODES = ("cloud", "local")

_lock = threading.Lock()
_on = False
_mode = "cloud"
_cloud_gaming = True          # [hearing] cloud_while_gaming
_said: dict = {}              # the last hearing in effect, for one log line per change


def enable(cfg: dict | None = None) -> None:
    """The app's startup: read the saved mode; changes are saved from now on."""
    global _on, _mode, _cloud_gaming
    _on = bool((cfg or {}).get("enabled", True))
    v = (cfg or {}).get("cloud_while_gaming", True)
    _cloud_gaming = (v.strip().lower() not in ("false", "no", "off", "0")
                     if isinstance(v, str) else bool(v))
    try:
        got = json.loads(FILE.read_text(encoding="utf-8")).get("mode")
        if got in MODES:
            _mode = got
    except FileNotFoundError:
        pass
    except Exception:
        log.info("hearing: couldn't read %s; cloud hearing", FILE.name)
    log.info("hearing: %s", _mode)


def disable() -> None:
    global _on
    _on = False


def enabled() -> bool:
    return _on


def mode() -> str:
    return _mode


def _gaming():
    """The GPU game running now, or None (jarvis.games, cached; guarded). Tests patch it."""
    try:
        from . import games
        return games.gpu_game() if games.is_gaming() else None
    except Exception:
        return None


def local_only() -> bool:
    """True when this PC's own models hear him right now: local mode, and no GPU game
    running (then ElevenLabs hears him so the graphics card stays free; owner
    2026-11-27). Read by scribe.Scribe.available, whisper's Hindi upkeep, tg_voice."""
    if _mode != "local":
        return False
    game = _gaming() if _cloud_gaming else None
    now = "cloud (game)" if game else "local"
    if _said.get("now") != now:
        _said["now"] = now
        if game:
            log.info("hearing: a game is running (%s), so ElevenLabs hears you until it "
                     "ends", game)
        elif "now" in _said and _said.get("seen"):
            log.info("hearing: the game ended, back to hearing on this PC")
        _said["seen"] = True
    return game is None


def set_mode(new: str, save: bool | None = None) -> bool:
    """Switch; True if it changed. Saved to data/hearing.json only while enabled."""
    global _mode
    if new not in MODES:
        raise ValueError(new)
    with _lock:
        changed = new != _mode
        _mode = new
        if (save if save is not None else _on):
            try:
                FILE.parent.mkdir(parents=True, exist_ok=True)
                tmp = FILE.with_suffix(".tmp")
                tmp.write_text(json.dumps({"mode": new}), encoding="utf-8")
                tmp.replace(FILE)
            except OSError:
                log.info("hearing: couldn't save the mode")
    if changed:
        log.info("hearing: switched to %s", new)
    return changed


# ---- the words ---------------------------------------------------------------------

_POL = r"(?:(?:can you|could you|please|jarvis|okay|ok|hey|now) )*"
_HEAR = r"(?:hearing|listening|voice(?: pickup| recognition| model)?|speech(?: to text)?|stt|ears?)"
_LOCAL = (r"(?:local|offline|free|on (?:this|my) (?:pc|computer|desktop)|handy|"
          r"handy's model|my own|the pc's)")
_CLOUD = r"(?:cloud|online|eleven ?labs|11 ?labs|scribe|the normal one|normal|default)"
_TO = r"(?: (?:to|on|onto|with|for|back to))?"
_FORMS = [
    (rf"(?:use|switch to|change to|go|turn on|move to|put)(?: the)?(?: my)? {_LOCAL}"
     rf"(?: {_HEAR})?(?: only)?", "local"),
    (rf"(?:switch|change|set|move|put)(?: (?:the|my|your))? {_HEAR}{_TO} {_LOCAL}", "local"),
    (rf"{_HEAR} (?:on )?{_LOCAL}(?: only)?", "local"),
    (rf"(?:turn off|stop using|switch off|pause|no more) (?:the )?{_CLOUD}"
     rf"(?: {_HEAR})?", "local"),
    (rf"(?:use|switch to|change to|go|turn on|move to|put)(?: the)? {_CLOUD} {_HEAR}"
     rf"(?: again| back)?", "cloud"),
    (rf"(?:switch|change|set|move|put)(?: (?:the|my|your))? {_HEAR}{_TO} {_CLOUD}"
     rf"(?: again)?", "cloud"),
    (rf"{_HEAR} (?:on )?{_CLOUD}(?: again)?", "cloud"),
    (rf"(?:use|turn on|switch to) {_CLOUD} (?:again|back on)", "cloud"),
    (rf"(?:which|what) {_HEAR} (?:am i on|are you on|are you using|is on)", "status"),
    (rf"(?:are you on|am i on|is it) {_LOCAL} {_HEAR}", "status"),
]
_RX = [(re.compile(rf"^{_POL}(?:{p})(?: please| now)?$"), op) for p, op in _FORMS]


def _one(t: str) -> tuple[str, dict] | None:
    for rx, op in _RX:
        if rx.match(t):
            return "hearing", {"op": op}
    from .soundalike import score
    for say, op in (("use local hearing", "local"), ("use elevenlabs hearing", "cloud")):
        if score(t, say) >= 0.95:            # "use local earring"
            return "hearing", {"op": op}
    return None


def match(text: str, alt: str | None = None) -> tuple[str, dict] | None:
    if not _on:
        return None
    got = _one(_norm(text))
    if got and alt and alt.strip() and _one(_norm(alt)) != got:
        return None                       # a switch: both hearings must ask for it
    return got


def asks(text: str) -> tuple[str, dict] | None:
    return match(text)


LOCAL_NOTE = ("Hearing on this PC now: free, with your names dictionary. While a game "
              "runs, ElevenLabs hears you instead. Say 'use ElevenLabs hearing' to go "
              "back.")
CLOUD_NOTE = "Back on ElevenLabs hearing (the cloud one)."


def status_line() -> str:
    if _mode == "local":
        game = _gaming() if _cloud_gaming else None
        if game:
            return (f"Local hearing, but {game} is running, so ElevenLabs hears you until "
                    "it ends (the graphics card stays free). Say 'use ElevenLabs hearing' "
                    "to stay on the cloud.")
        if not _cloud_gaming:
            return ("I'm hearing you on this PC (local, free). During a game it's Parakeet "
                    "only. Say 'use ElevenLabs hearing' to switch back.")
        return ("I'm hearing you on this PC (local, free). While a game runs I use "
                "ElevenLabs instead. Say 'use ElevenLabs hearing' to switch back.")
    return "I'm hearing you with ElevenLabs (cloud). Say 'use local hearing' for free."


def plan(name: str, args: dict | None = None):
    from .tools import Plan
    op = (args or {}).get("op", "status")

    def run() -> str:
        if op == "status":
            return status_line()
        changed = set_mode(op)
        if op == "local":
            return LOCAL_NOTE if changed else "Already on local hearing."
        return CLOUD_NOTE if changed else "Already on ElevenLabs hearing."

    label = {"local": "Hearing  ·  this PC", "cloud": "Hearing  ·  ElevenLabs",
             "status": "Hearing"}.get(op, "Hearing")
    return Plan(label, run)


COMMANDS = [
    {"bucket": "jarvis", "action": "hearing", "title": "Switch Jarvis's hearing",
     "say": ["use local hearing", "switch hearing to Handy", "use ElevenLabs hearing again",
             "which hearing am I on"],
     "does": "Local = Jarvis's own models on this PC (free, your names dictionary kept); "
             "cloud = ElevenLabs, the default. Stays as you left it after a restart.",
     "notes": ["free on local", "while a game runs, local switches to ElevenLabs by "
               "itself (graphics card free) and back after"]},
]
