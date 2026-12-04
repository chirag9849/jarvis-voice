""""Join my next meeting" (owner item 9, join only, 2026-11-20).

"Join my next meeting" / "join the meeting" / "open my next meeting link" / "join my 3
o'clock": Jarvis opens the meeting's join link (Google Meet, Zoom, Teams) in Brave and
stops there: he clicks "Join now". Nothing on the meeting page is ever pressed.

Source: the Guardian (sub-agent 01), read-only, through jarvis.guardian.fetch_state
(GET 127.0.0.1:8781/api/state, else its saved state):
- `next_meeting` {title, start, end, join_url} when the Guardian gives it (asked for in
  the 2026-11-20 report; not there yet);
- else today's meetings in `day.events` (kind "meeting"), with a link from any field the
  event carries: join_url / joinUrl / hangoutLink / conferenceData / onlineMeeting /
  location / description / bodyPreview / body. Today the Guardian keeps none of them,
  so Jarvis says "The Guardian doesn't give me the meeting link yet."
Only https links on meet.google.com, zoom.us (and its subdomains), teams.microsoft.com
and teams.live.com are opened.

Rides on the Guardian link's switch (guardian.enable at startup).
"""
from __future__ import annotations

import logging
import re
from datetime import datetime, timedelta
from urllib.parse import urlparse

log = logging.getLogger("jarvis.meeting")

ACTIONS = frozenset({"join_meeting"})
DEFAULTS = {
    "enabled": True,
    "browser": r"C:\Program Files\BraveSoftware\Brave-Browser\Application\brave.exe",
    "within_min": 60,          # a meeting starting within this long is "the next one"
    "started_within_min": 45,  # one that started up to this long ago still counts
}

NO_LINK = "The Guardian doesn't give me the meeting link yet."
NO_GUARDIAN = "I can't reach the Guardian, so I can't see your meetings."
OFF = "The Guardian link is off, so I can't see your meetings."

_cfg: dict = dict(DEFAULTS)
_on = False


def enable(cfg: dict | None = None) -> None:
    global _cfg, _on
    _cfg = dict(DEFAULTS, **(cfg or {}))
    _on = bool(_cfg.get("enabled", True))


def disable() -> None:
    global _cfg, _on
    _cfg, _on = dict(DEFAULTS), False


def enabled() -> bool:
    return _on


# ---- the words -------------------------------------------------------------------------------

_POL = r"(?:(?:can you|could you|please|just|jarvis|okay|ok|go) )*"
_KIND = r"(?:(?:google )?meet|zoom|teams|microsoft teams|online)"
_AT = (r"(?P<h>\d{1,2})(?: (?P<m>\d{2}))?(?: ?(?P<ap>am|pm|a m|p m|o'clock|oclock|o clock|"
       r"baje))?")
_FORMS = [
    rf"{_POL}join (?:my|the)(?: next| upcoming)?(?: {_KIND})? (?:meeting|call|meet)(?: now| for me)?",
    rf"{_POL}join (?:my|the) next one",
    rf"{_POL}open (?:my|the)(?: next| upcoming)?(?: {_KIND})? meeting(?: link| url)?(?: for me)?",
    rf"{_POL}open (?:the |my )?(?:{_KIND} )?link (?:for|to) (?:my|the)(?: next)? meeting",
    rf"{_POL}take me to (?:my|the)(?: next)? meeting",
    rf"{_POL}join (?:my|the) {_AT}(?: (?:meeting|call))?",
    rf"(?:meeting|meet|call) join (?:karo|kar do|karna hai)",
]
_RX = [re.compile(rf"^(?:{p})$") for p in _FORMS]


def _match_one(t: str) -> tuple[str, dict] | None:
    for rx in _RX:
        m = rx.match(t)
        if not m:
            continue
        g = m.groupdict()
        if g.get("h"):
            h = int(g["h"])
            mins = int(g.get("m") or 0)
            if not (1 <= h <= 23 and 0 <= mins <= 59):
                return None
            ap = (g.get("ap") or "").replace(" ", "")
            args = {"at": f"{h}:{mins:02d}"}
            if ap in ("am", "pm"):
                args["ampm"] = ap
            return "join_meeting", args
        return "join_meeting", {}
    return None


def match(text: str, alt: str | None = None) -> tuple[str, dict] | None:
    from .commands import normalize
    t = normalize(text or "")
    if not t:
        return None
    got = _match_one(t)
    if got and alt and alt.strip() and _match_one(normalize(alt)) is None and \
            not re.search(r"\bmeet|\bjoin|\bcall\b", normalize(alt)):
        return None
    return got


def asks(text: str) -> tuple[str, dict] | None:
    return match(text)


# ---- links ---------------------------------------------------------------------------------

_URL = re.compile(r"https://[^\s<>\"'()\[\]{}|\\^`]+", re.I)


def link_ok(url: str) -> bool:
    """https on meet.google.com, zoom.us / *.zoom.us, teams.microsoft.com, teams.live.com."""
    try:
        u = urlparse(url)
    except ValueError:
        return False
    host = (u.hostname or "").lower()
    if u.scheme != "https" or u.username or u.password or u.port not in (None, 443):
        return False
    if host == "meet.google.com":
        return bool(re.match(r"^/[a-z]{3}-[a-z]{4}-[a-z]{3}\b|^/lookup/", u.path or "", re.I))
    if host == "zoom.us" or host.endswith(".zoom.us"):
        return bool(re.match(r"^/(?:j|w|my|s)/", u.path or "", re.I))
    if host in ("teams.microsoft.com", "teams.live.com"):
        return bool(re.match(r"^/(?:l/meetup-join|meet|v2|_#/l/meetup-join|dl/launcher)", u.path or "",
                             re.I)) or "meetup-join" in url.lower()
    return False


def _clean(url: str) -> str:
    return url.rstrip(".,;:!?>*_")


def links_in(text: str) -> list[str]:
    out = []
    for m in _URL.finditer(str(text or "")):
        u = _clean(m.group(0))
        if link_ok(u) and u not in out:
            out.append(u)
    return out


def join_link(event: dict) -> str | None:
    """The join link from any field an event may carry, or None."""
    if not isinstance(event, dict):
        return None
    direct = [event.get("join_url"), event.get("joinUrl"), event.get("hangoutLink"),
              event.get("onlineMeetingUrl"), event.get("meeting_url")]
    om = event.get("onlineMeeting") or event.get("online_meeting")
    if isinstance(om, dict):
        direct.append(om.get("joinUrl") or om.get("join_url"))
    cd = event.get("conferenceData") or event.get("conference")
    if isinstance(cd, dict):
        eps = cd.get("entryPoints") or []
        direct += [e.get("uri") for e in eps if isinstance(e, dict) and
                   e.get("entryPointType", "video") == "video"]
    for u in direct:
        if isinstance(u, str) and link_ok(_clean(u.strip())):
            return _clean(u.strip())
    loc = event.get("location")
    if isinstance(loc, dict):
        loc = loc.get("displayName") or loc.get("uri") or ""
    body = event.get("body")
    if isinstance(body, dict):
        body = body.get("content") or ""
    for field in (loc, event.get("description"), event.get("bodyPreview"), body,
                  event.get("notes")):
        hits = links_in(field) if isinstance(field, str) else []
        if hits:
            return hits[0]
    return None


# ---- which meeting -------------------------------------------------------------------------

def _hm(d: datetime) -> str:
    return f"{d.hour % 12 or 12}:{d.minute:02d} {'am' if d.hour < 12 else 'pm'}"


def _at(iso) -> datetime | None:
    try:
        d = datetime.fromisoformat(str(iso))
        return d if d.tzinfo else d.astimezone()
    except (TypeError, ValueError):
        return None


def meetings(state: dict, now: datetime) -> list[dict]:
    """Today's meetings not over yet: {"title", "start", "end", "event"}, by start."""
    out = []
    nm = state.get("next_meeting")
    if isinstance(nm, dict) and _at(nm.get("start")):
        s, e = _at(nm.get("start")), _at(nm.get("end")) or _at(nm.get("start")) + timedelta(hours=1)
        out.append({"title": nm.get("title") or "your meeting", "start": s, "end": e, "event": nm})
    for ev in ((state.get("day") or {}).get("events") or []):
        if not isinstance(ev, dict) or ev.get("kind") != "meeting":
            continue
        s, e = _at(ev.get("start")), _at(ev.get("end"))
        if not s or not e:
            continue
        dup = next((m for m in out if m["start"] == s and m["title"] == (ev.get("title") or "")), None)
        if dup:
            if not join_link(dup["event"]):
                dup["event"] = dict(ev, **{k: v for k, v in dup["event"].items() if v})
            continue
        out.append({"title": ev.get("title") or "a meeting", "start": s, "end": e, "event": ev})
    out = [m for m in out if m["end"] > now]
    out.sort(key=lambda m: m["start"])
    return out


def pick(ms: list[dict], now: datetime, at: str = "", ampm: str = "") -> dict | None:
    if at:
        h, mins = (int(x) for x in at.split(":"))
        if ampm == "am":
            want = [h % 12]
        elif ampm == "pm":
            want = [h % 12 + 12]
        elif h > 12:
            want = [h]
        else:
            want = [h, (h + 12) % 24]
        for m in ms:
            s = m["start"]
            for wh in want:
                target = s.replace(hour=wh, minute=mins)
                if abs((s - target).total_seconds()) <= 10 * 60:
                    return m
        return None
    within = timedelta(minutes=float(_cfg.get("within_min", 60)))
    started = timedelta(minutes=float(_cfg.get("started_within_min", 45)))
    near = [m for m in ms if now - started <= m["start"] <= now + within]
    if near:
        return min(near, key=lambda m: abs((m["start"] - now).total_seconds()))
    going = [m for m in ms if m["start"] <= now < m["end"]]
    return going[-1] if going else None


def _open(url: str) -> str:
    from .browser import open_page
    return open_page(str(_cfg.get("browser") or ""), url)


def _service(url: str) -> str:
    host = (urlparse(url).hostname or "").lower()
    return "Meet" if "meet.google" in host else "Zoom" if "zoom" in host else "Teams"


def join(at: str = "", ampm: str = "", now: datetime | None = None) -> str:
    from . import guardian
    if not _on or not guardian.enabled():
        return OFF
    now = now or datetime.now().astimezone()
    state, _note = guardian.fetch_state(now)
    if state is None:
        return NO_GUARDIAN
    ms = meetings(state, now)
    m = pick(ms, now, at, ampm)
    if m is None:
        if at:
            later = ", ".join(f"{guardian.short_title(x['title'], 40)} at {_hm(x['start'])}"
                              for x in ms[:3])
            return f"I don't see a meeting at {at} today." + (f" Today: {later}." if later else "")
        upcoming = [x for x in ms if x["start"] > now]
        if upcoming:
            n = upcoming[0]
            return (f"No meeting in the next hour. Your next one is "
                    f"{guardian.short_title(n['title'], 50)} at {_hm(n['start'])}.")
        return "No meeting in the next hour, and none later today."
    title = guardian.short_title(m["title"], 50)
    when = f"started at {_hm(m['start'])}" if m["start"] <= now else f"at {_hm(m['start'])}"
    url = join_link(m["event"])
    if not url:
        return f"Your meeting {title} is {when}. {NO_LINK}"
    how = _open(url)
    log.info("meeting: opened %s for %r (%s)", _service(url), m["title"], how)
    return f"Opened the {_service(url)} link for {title} ({when}). Click Join when you're ready."


def plan(name: str, args: dict | None = None):
    if name not in ACTIONS:
        return None
    from .tools import Plan, ToolError
    args = args or {}
    at = str(args.get("at") or "")
    if at and not re.fullmatch(r"\d{1,2}:\d{2}", at):
        raise ToolError("Say the meeting's time like 'join my 3 o'clock'.")
    ampm = str(args.get("ampm") or "")
    label = f"Meeting  ·  join the {at} one" if at else "Meeting  ·  join the next one"
    return Plan(label, lambda: join(at, ampm))


COMMANDS = [
    {"bucket": "meetings", "action": "join_meeting",
     "say": ["join my next meeting", "join the meeting", "open my next meeting link",
             "join my 3 o'clock", "meeting join karo"],
     "does": "Opens your next Meet, Zoom or Teams link in Brave; you click Join.",
     "notes": ["needs the meeting link from the Guardian", "never clicks Join for you",
               "Hindi works"]},
]
