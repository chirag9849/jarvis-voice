"""Prime Video and JioHotstar by name alone ("play Prime Video", "resume Hotstar"): the paused player Windows lists plays at
once (tools._media), else the small agent goes on from the site. Titles are the small agent's from the start (small.PICKS_BY_NAME)."""
from __future__ import annotations

import re

ACTIONS = frozenset({"streaming"})
APPS = {"prime": "prime video", "hotstar": "hotstar", "netflix": "netflix"}
_TOOLS = None
_SITE = (r"(?P<site>(?:amazon )?prime ?video|amazon prime|prime|(?:jio ?|disney(?: ?plus|\+)? ?)?hot ?star)")
_RESUME = re.compile(rf"^(?:(?:play|resume|unpause|continue(?: watching)?(?: on)?) (?:the )?{_SITE}|{_SITE.replace('?P<site>', '?P<site2>')} (?:chalao|chala do|play karo|resume karo))$")


def match(text: str, alt: str | None = None):
    from .commands import normalize
    m = _RESUME.match(normalize(text or ""))
    return m and ("streaming", {"site": "hotstar" if "star" in (m["site"] or m["site2"]) else "prime", "op": "resume", "title": ""})


def enable(cfg: dict | None = None, tools=None) -> None:
    global _TOOLS
    _TOOLS = tools


def plan(name: str, args: dict | None):
    if name not in ACTIONS or _TOOLS is None:
        return None
    from .tools import Failed, Plan
    args = args or {}
    app, title = APPS.get(args.get("site"), "prime video"), args.get("title")
    if not title:
        return _TOOLS.plan("media", {"action": "play", "app": app})
    said = f"{title} on {app.title()} isn't looked up yet."
    return Plan(f"{app.title()}  \u00b7  {title}", lambda: Failed(said))


COMMANDS = [
    {"bucket": "videos", "action": "streaming",
     "say": ["play Hunger Games Catching Fire on Prime Video", "play The Night Manager on Hotstar",
             "play Prime Video", "resume Hotstar", "search Prime Video for Reacher"],
     "does": "Finds the film or show on Prime Video or JioHotstar in Brave and starts it, or carries on with what is paused.",
     "notes": ["goes full screen", "'terminate' stops it"]},
]
