"""The faster ways through a command (design note), each with its own switch, and the
one switch over them all. Off by default; the app's settings (config.DEFAULTS) have "commit" alone
ready for mode "on". With all of them off a command is heard as before; only the
waits before an action (jarvis.pace, 2026-12-25) are the same whichever way is taken.

[realtime] mode: "off" = nobody takes the faster way, whatever the switches say; "on" =
every command does; "mix" = a coin for each command, so a slow network evening hits both
ways alike and scripts/speed_report.py can compare them (jarvis.timing records the way).

The way is chosen once, when a listen begins, and stays with that command to its end.
"""
from __future__ import annotations

import random

PARTS = {
    "commit": "A: the final hearings (Scribe's text, Whisper) start during the last silence; "
              "whose voice it is and what is open are read beside them",
    "prepare": "B: free local lanes and Claude's connection get ready while he speaks",
    "ask_early": "C: Claude is asked at his first short pause; used only if the words held",
    "smart_end": "E: a shorter wait after a complete request, a longer one after half of one",
    "act_early": "F: pause, volume and the like run before he has finished speaking",
    "agent": "G: screen tasks: steady screen instead of a fixed wait, no click on a stale one",
}
DEFAULTS = {
    "mode": "off",
    **{p: False for p in PARTS},
    "closed_silence": 0.3,        # E: silence that ends a finished player command (s)
    "asks_per_command": 2,        # C: early Claude questions in one command, at most
    "waste_rs_month": 30.0,       # C: rupees a month on answers nobody used, then no more
}


class Way:
    """What one command uses. `name`: "before" (as always) or "after"."""

    def __init__(self, parts=()):
        self.parts = frozenset(parts)
        self.name = "after" if self.parts else "before"

    def uses(self, part: str) -> bool:
        return part in self.parts


BEFORE = Way()
_cfg: dict = dict(DEFAULTS)
_force: str | None = None
_current: Way = BEFORE


def configure(cfg: dict | None) -> None:
    global _cfg, _current
    _cfg = {**DEFAULTS, **(cfg or {})}
    _current = BEFORE


def setting(name: str):
    return _cfg.get(name, DEFAULTS.get(name))


def force(name: str | None) -> None:
    """The replay's and the tests' own coin: "before", "after" or None (by the mode)."""
    global _force
    _force = name


def choose(coin=random.random) -> Way:
    """The way for the command that begins now."""
    parts = [p for p in PARTS if _cfg.get(p) is True]
    pick = _force or {"on": "after", "mix": "after" if coin() < 0.5 else "before"}.get(
        str(_cfg.get("mode")), "before")
    return Way(parts) if parts and pick == "after" else BEFORE


def run(way: Way | None) -> None:
    """The command being carried out now took this way."""
    global _current
    _current = way or BEFORE


def uses(part: str) -> bool:
    return _current.uses(part)
