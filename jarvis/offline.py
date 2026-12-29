"""Claude can't decide (down, out of credit, or none yet): the plain requests the lanes on this
PC know still work (2026-12-25: "pause" during a game got "Claude isn't
answering"; 11-13 Dec: "Open cinema", "Pause Netflix" lost because the hearings differed,
which hands the choice to Claude). Scribe's words alone, whole sentences in fixed shapes
only, nothing guessed."""
from __future__ import annotations

import logging
import re

from . import commands, extras, fastlane, quicklane

log = logging.getLogger("jarvis")

# What may run with no AI: easy to undo and nothing to read or work out.
_SIMPLE = {"primary_monitor", "audio_output", "phone_scene", "open_app", "volume", "brightness", "timer",
           "tab_switch", "new_tab", "half_windows", "move_windows", "scroll", "spotify_resume"}


def _simple(name: str | None, args: dict, text: str) -> bool:
    action = str(args.get("action") or "")
    if name in ("media", "fast_media"):         # a lone "Next." may be talk
        return action in ("pause", "play") or len(text.split()) > 1
    if name == "app_control":
        return action not in ("other", "close_tab") or args.get("keys") == "ctrl+t"
    return name in _SIMPLE or name == "window" and action != "close" or \
        name == "open_place" and args.get("kind") == "folder"


def _lanes(text: str):
    yield extras.match(text, None)
    if fastlane.enabled():
        yield fastlane.decide(text, None, fastlane.snapshot())
    if quicklane.enabled():
        yield quicklane.decide(text, None)
    yield commands.match(text, "rules")


def _one(text: str) -> tuple | None:
    """The first lane's answer for these words, when it is a simple one."""
    try:
        name, args = next((h for h in _lanes(text) if h), (None, {}))
    except Exception:
        log.exception("the local lanes failed on %r", text)
        return None
    return (name, args) if _simple(name, args, text) else None


def _same(hit: tuple) -> tuple:
    """For comparing hearings: "SoundSlick 4" is "Sound Slick 4"."""
    return hit[0], {k: re.sub(r"[^a-z0-9]", "", str(v).lower()) for k, v in hit[1].items()}


def decide(text: str, alt: str | None = None) -> tuple | None:
    """(name, args) for `text`, else None. `alt` only vetoes: a second hearing that is
    itself a different simple request means the words are in doubt."""
    from .brain import taught_first
    from .turn import one_sided
    if taught_first(text, alt):
        return None                     # a rule he taught: only Claude reads those
    if one_sided(text, alt):
        return None                     # "Open calculator." / "Don't open calculator."
    got = _one(text)
    if got and alt and alt.strip():
        other = _one(alt)
        if other and _same(other) != _same(got):
            return None
    return got
