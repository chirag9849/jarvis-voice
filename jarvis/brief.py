""""Brief me" and "what can I say here?" (owner item 4, 2026-11-20).

"Brief me" / "morning brief" / "give me my brief" / "what's my day look like": a fixed
template, NO model, only when he asks (no unasked boxes). In order, each source with its
own short time limit; a source that fails or is late is left out and never holds up the
rest:
- his agents: the orchestrator's live `spoken_summary` (guardian.fetch_overview);
- next meeting / focus block and top tasks (the Guardian's state, read-only);
- the market headline, one line (equity.answer_overview);
- loose ends: a video Jarvis paused in the last 30 min that is still paused (media), a
  confirmation he never gave in the last hours (data/command_log.jsonl, "not confirmed");
- unread COUNTS only from Brave tab titles ("(3) WhatsApp"), never message text (a design rule);
- Claude spend today and this month and the credit left, in rupees (a design rule);
- the weather from Open-Meteo (no key), only once he told Jarvis his city ("my city is
  Pune", saved in data/brief.json, never guessed).
"Brief me on India" is the equity agent's (equity.BRIEF): not matched here.

"What can I say here?": 3 to 5 commands for the app in front, the rules he taught that
mention it (memory "rules"), and "Say 'tell me all commands' for everything."

Off until `enable()` (app._startup). Tests pass a fake `get` and patch the seams
(`_front_app`, `_tab_titles`, `_paused_videos`, ...) and the file constants.
"""
from __future__ import annotations

import json
import logging
import re
import threading
import time
from datetime import datetime, timedelta
from pathlib import Path
from typing import Callable

from . import whichbrowser
from .config import DATA_DIR

log = logging.getLogger("jarvis.brief")

ACTIONS = frozenset({"brief", "what_can_i_say", "clock"})

FILE = DATA_DIR / "brief.json"                 # {"city", "lat", "lon", "country", "set_at"}
MEMORY_FILE = DATA_DIR / "memory.json"         # read-only: facts ("my city is ...") and rules
COMMAND_LOG = DATA_DIR / "command_log.jsonl"   # read-only: confirmations he never gave

DEFAULTS = {
    "enabled": True,
    "source_timeout_s": 4.0,        # each source gets this long (all run side by side)
    "weather": True,
    "loose_ends_h": 6,              # a confirmation not given within this many hours
    "paused_within_min": 30,        # a video paused this recently is a loose end
    "unread_counts": True,
}

GEO_URL = "https://geocoding-api.open-meteo.com/v1/search"
WEATHER_URL = "https://api.open-meteo.com/v1/forecast"
NO_CITY = "Tell me your city for the weather: say 'my city is ...'."
OFF = "The brief is off."
ALL_COMMANDS = "Say 'tell me all commands' for everything."

_cfg: dict = dict(DEFAULTS)
_on = False
_get: Callable | None = None
_lock = threading.Lock()


def enable(cfg: dict | None = None, get: Callable | None = None) -> None:
    """Turn the brief on (app._startup). get: a requests.get stand-in (tests)."""
    global _cfg, _on, _get
    _cfg = dict(DEFAULTS, **(cfg or {}))
    _on = bool(_cfg.get("enabled", True))
    _get = get


def disable() -> None:
    global _cfg, _on, _get
    _cfg, _on, _get = dict(DEFAULTS), False, None


def enabled() -> bool:
    return _on


# ---- the words -----------------------------------------------------------------------------

_POL = r"(?:(?:can you|could you|will you|please|just|jarvis|okay|ok) )*"
_BRIEF_FORMS = [
    rf"{_POL}brief me(?: (?:for|on) (?:today|the day|my day|this morning))?(?: please)?",
    rf"{_POL}(?:give me|show me|read me|tell me|what's|whats|what is) (?:my|the|a|today's|todays)"
    rf" (?:morning |daily |day |evening )?(?:brief|briefing|rundown|run down)(?: for today| today)?",
    rf"{_POL}(?:my |the |a )?(?:morning|daily|day|evening) (?:brief|briefing|rundown)"
    rf"(?: please)?",
    rf"{_POL}(?:what's|whats|what is|what does) my day (?:look|looks|looking) like(?: today)?",
    rf"{_POL}how(?:'s| is| does) my day (?:look|looks|looking)(?: today)?",
    rf"{_POL}(?:catch me up|fill me in)(?: on (?:today|my day|everything))?",
    rf"{_POL}(?:is there )?anything i should know(?: today| about today| now)?",
    r"(?:aaj ka|mera) (?:brief|briefing|din kaisa hai)(?: do| batao| de do| dikhao)?",
]
_CITY = re.compile(
    rf"^{_POL}(?:my (?:city|home city|town) is|i live in|"
    rf"(?:set|change|update) my (?:city|location|town) to|my location is)"
    rf" (?P<c>[a-z][a-z .'-]{{1,40}}?)(?: (?:now|from now on|for the weather))?$")
_HELP_FORMS = [
    # A suffix is needed: a bare "what can I say" is ordinary talk (a design rule).
    rf"{_POL}what can i (?:say|do|ask(?: you)?|tell you)(?: here| in this app| with this app|"
    rf" in this| on this (?:app|page|screen)| to you here)",
    rf"{_POL}what (?:else )?can i say to (?:you|jarvis)",
    rf"{_POL}what (?:commands|things) (?:work|can i (?:say|use)|are there)(?: here| in this app|"
    rf" for this app| for this)?",
    rf"{_POL}(?:help|help me) with this(?: app| page| window)?",
    rf"{_POL}what can you do (?:here|in this app|with this app|on this page|in this window)",
    r"(?:yahan|yaha|isme|is app mein) (?:kya|kya kya) (?:bol|kar) sakta (?:hoon|hu|hun)",
]
_RX_BRIEF = [re.compile(rf"^(?:{p})$") for p in _BRIEF_FORMS]
_RX_HELP = [re.compile(rf"^(?:{p})$") for p in _HELP_FORMS]
_NOT_CITY = {"a", "the", "my", "this", "that", "it", "here", "there", "love", "trouble",
             "a meeting", "a call", "the middle", "bed", "office", "the office", "college"}


# "What time is it" (design note: his repeated commands local; he asked it 8 times and
# Claude answered each time). The PC clock, no model.
_CLOCK_FORMS = [
    # Review 2026-11-22: "what is time" (a definition) and a bare "the time" don't ask.
    rf"{_POL}what(?: is|'s|s)? the time(?: now| right now)?",
    rf"{_POL}what time is it(?: now| right now)?",
    rf"{_POL}tell me the time(?: please)?",
    rf"{_POL}what(?: is|'s|s)? (?:the |today's |todays )date(?: today)?",
    rf"{_POL}what date is it(?: today)?",
    rf"{_POL}what(?: is|'s|s)? today's date",
    rf"{_POL}what day is (?:it|today)(?: today)?",
    r"(?:abhi )?(?:time kya (?:hua|hai|ho gaya)|kitne baje (?:hain|hai|hue)|kya time hai)"
    r"(?: abhi)?",
    r"aaj (?:kya )?(?:date|tareekh|tarikh) (?:kya )?hai",
]
_RX_CLOCK = [re.compile(rf"^(?:{p})$") for p in _CLOCK_FORMS]


def clock(now=None) -> str:
    """The time and date from the PC clock: "12:41 pm, Sunday 22 November"."""
    import datetime as _dt
    n = now or _dt.datetime.now()
    hour = n.hour % 12 or 12
    return f"{hour}:{n.minute:02d} {'am' if n.hour < 12 else 'pm'}, {n:%A} {n.day} {n:%B}"


def _match_one(t: str) -> tuple[str, dict] | None:
    for rx in _RX_CLOCK:
        if rx.match(t):
            return "clock", {}
    m = _CITY.match(t)
    if m:
        c = m.group("c").strip(" .'-")
        if c and c not in _NOT_CITY and len(c.split()) <= 3 and not \
                re.search(r"\b(?:a|an|the|my|middle|meeting|call|game|trouble)\b", c):
            return "brief", {"set_city": c.title()}
        return None
    for rx in _RX_HELP:
        if rx.match(t):
            return "what_can_i_say", {}
    for rx in _RX_BRIEF:
        if rx.match(t):
            return "brief", {}
    return None


def match(text: str, alt: str | None = None) -> tuple[str, dict] | None:
    from .commands import normalize
    t = normalize(text or "")
    if not t:
        return None
    got = _match_one(t)
    if got and got[1].get("set_city") and re.search(r"[A-Z]", text) and \
            got[1]["set_city"].lower() in text:
        return None            # "My city is flooded." names no city: a name has a capital (2026-12-25)
    if got and got[0] == "clock" and alt and alt.strip() and             _match_one(normalize(alt)) != got:
        return None            # the second hearing must ask it too (a design rule)
    if got and got[0] == "brief" and got[1].get("set_city") and alt and alt.strip():
        a = _match_one(normalize(alt))
        if a is None or not a[1].get("set_city"):
            return None        # saving a city: both hearings must say a city
    return got


def asks(text: str) -> tuple[str, dict] | None:
    return match(text)


# ---- small file helpers ---------------------------------------------------------------------

def _load() -> dict:
    try:
        d = json.loads(FILE.read_text(encoding="utf-8"))
        return d if isinstance(d, dict) else {}
    except Exception:
        return {}


def _save(d: dict) -> None:
    FILE.parent.mkdir(parents=True, exist_ok=True)
    tmp = FILE.with_name(FILE.name + ".tmp")
    tmp.write_text(json.dumps(d, ensure_ascii=False, indent=1), encoding="utf-8")
    tmp.replace(FILE)


def _memory() -> dict:
    try:
        d = json.loads(MEMORY_FILE.read_text(encoding="utf-8-sig"))
        return d if isinstance(d, dict) else {}
    except Exception:
        return {}


def _http(url: str, params: dict | None = None):
    timeout = float(_cfg.get("source_timeout_s", 4.0))
    if _get is not None:
        r = _get(url, params=params, timeout=timeout)
    else:
        import requests
        r = requests.get(url, params=params, timeout=timeout)
    if getattr(r, "status_code", 200) >= 300:
        raise OSError(f"HTTP {r.status_code}")
    return r.json()


# ---- weather ----------------------------------------------------------------------------------

def city() -> dict | None:
    """{"city", "lat"?, "lon"?} he told Jarvis: data/brief.json, else a memory fact
    ("my city is Pune"). Never guessed."""
    d = _load()
    if d.get("city"):
        return d
    for f in reversed(_memory().get("facts") or []):
        m = re.search(r"\b(?:my (?:home )?city is|i live in)\s+([A-Za-z][A-Za-z .'-]{1,40})",
                      str(f), re.I)
        if m:
            return {"city": m.group(1).strip(" .").title()}
    return None


def geocode(name: str) -> dict | None:
    j = _http(GEO_URL, {"name": name, "count": 1, "language": "en", "format": "json"})
    hits = (j or {}).get("results") or []
    if not hits:
        return None
    h = hits[0]
    return {"city": h.get("name") or name, "lat": float(h["latitude"]),
            "lon": float(h["longitude"]), "country": h.get("country") or ""}


def set_city(name: str) -> str:
    """Save his city (looked up once so later briefs send only its coordinates)."""
    name = " ".join(str(name or "").split()).strip(" .")
    if not name:
        return NO_CITY
    try:
        hit = geocode(name)
    except Exception as e:
        log.info("brief: geocoding failed (%s); saving the name only", e)
        hit = {"city": name.title()}
    if hit is None:
        return f"I couldn't find a place called {name}. Say 'my city is ...' with a bigger city nearby."
    hit["set_at"] = time.strftime("%Y-%m-%d %H:%M")
    with _lock:
        d = _load()
        d.update(hit)
        if "lat" not in hit:
            d.pop("lat", None)
            d.pop("lon", None)
        _save(d)
    where = hit["city"] + (f", {hit['country']}" if hit.get("country") else "")
    if "lat" not in hit:                     # saved unchecked: don't promise its weather
        return (f"Saved: your city is {where}. I couldn't look it up just now, so I'll try "
                "again at your next brief.")
    return f"Saved: your city is {where}. Your brief will have its weather."


_WMO = {0: "clear", 1: "mostly clear", 2: "partly cloudy", 3: "cloudy", 45: "fog", 48: "fog",
        51: "light drizzle", 53: "drizzle", 55: "heavy drizzle", 56: "freezing drizzle",
        57: "freezing drizzle", 61: "light rain", 63: "rain", 65: "heavy rain",
        66: "freezing rain", 67: "freezing rain", 71: "light snow", 73: "snow",
        75: "heavy snow", 77: "snow grains", 80: "light showers", 81: "showers",
        82: "heavy showers", 85: "snow showers", 86: "snow showers", 95: "thunderstorm",
        96: "thunderstorm with hail", 99: "thunderstorm with hail"}


def weather_line() -> str:
    c = city()
    if not c:
        return NO_CITY
    if "lat" not in c:
        hit = geocode(c["city"])
        if hit is None:
            return f"I couldn't find {c['city']} for the weather. Say 'my city is ...' again."
        c = dict(c, **hit)
        try:
            with _lock:
                d = _load()
                d.update({k: c[k] for k in ("city", "lat", "lon", "country") if k in c})
                _save(d)
        except Exception:
            log.debug("brief: couldn't save the city's coordinates", exc_info=True)
    j = _http(WEATHER_URL, {"latitude": round(c["lat"], 3), "longitude": round(c["lon"], 3),
                            "current": "temperature_2m,weather_code",
                            "daily": "temperature_2m_max,temperature_2m_min,"
                                     "precipitation_probability_max",
                            "timezone": "auto", "forecast_days": 1})
    cur = j.get("current") or {}
    daily = j.get("daily") or {}

    def first(k):
        v = daily.get(k) or [None]
        return v[0]
    parts = []
    if cur.get("temperature_2m") is not None:
        parts.append(f"{round(cur['temperature_2m'])}°C now")
    if cur.get("weather_code") is not None:
        parts.append(_WMO.get(int(cur["weather_code"]), "mixed"))
    hi, lo = first("temperature_2m_max"), first("temperature_2m_min")
    if hi is not None and lo is not None:
        parts.append(f"{round(lo)} to {round(hi)}°C today")
    rain = first("precipitation_probability_max")
    if rain is not None:
        parts.append(f"{int(rain)}% chance of rain")
    if not parts:
        raise ValueError("no weather data")
    return f"Weather in {c['city']}: " + ", ".join(parts) + "."


# ---- the other sources -------------------------------------------------------------------------

def _hm(d: datetime) -> str:
    return f"{d.hour % 12 or 12}:{d.minute:02d} {'am' if d.hour < 12 else 'pm'}"


def agents_line(now: datetime) -> str | None:
    from . import guardian
    if not guardian.enabled():
        return None
    o, note = guardian.fetch_overview(now)
    if not o or not o.get("spoken_summary"):
        return None
    line = "Agents: " + str(o["spoken_summary"]).strip()
    return line + (" (may be out of date)" if note else "")


def day_lines(now: datetime) -> list[str]:
    """Next meeting or focus block, and the top 3 tasks (the Guardian, read-only)."""
    from . import guardian
    if not guardian.enabled():
        return []
    state, note = guardian.fetch_state(now)
    if state is None:
        return []
    lines = []
    meetings = []
    for e in ((state.get("day") or {}).get("events") or []):
        if e.get("kind") != "meeting":
            continue
        try:
            s, en = datetime.fromisoformat(e["start"]), datetime.fromisoformat(e["end"])
        except (KeyError, TypeError, ValueError):
            continue
        if en > now:
            meetings.append((s, en, e))
    meetings.sort(key=lambda x: x[0])
    if meetings:
        s, en, e = meetings[0]
        title = guardian.short_title(e.get("title") or "a meeting", 50)
        lines.append(f"Meeting now: {title}, until {_hm(en)}." if s <= now else
                     f"Next meeting: {title} at {_hm(s)}.")
    b = guardian.Board(state, now)
    nb = b.current_block() or b.next_block()
    if nb:
        s, en, t = nb
        title = guardian.short_title(t.get("title"), 50)
        if s <= now:
            lines.append(f"Focus now: {title}, until {_hm(en)}.")
        elif s.date() == now.date():
            lines.append(f"Next focus block: {title} at {_hm(s)}.")
    if b.live:
        lines.append("Top tasks: " + " · ".join(b.why(t) for t in b.live[:3]) + ".")
    elif not lines:
        lines.append("Nothing open on your task list.")
    if note:
        lines.append(note)
    return lines


def market_line(now: datetime) -> str | None:
    from . import equity, guardian
    if not guardian.enabled():
        return None
    st, note = equity.fetch_state(now)
    if st is None:
        return None
    text = equity.answer_overview(st)
    first = text.split("\n")[0].strip()
    if not first or first.startswith("The equity agent has no"):
        return None
    return "Markets: " + first + (" (may be out of date)" if note else "")


def _paused_videos(within_s: float) -> list[tuple[float, str]]:
    """(seconds ago, label) of what Jarvis paused within `within_s` that is still paused."""
    from . import media
    at, which = media._paused_by_jarvis
    ago = time.monotonic() - at
    if not which or ago > within_s:
        return []
    out = []
    for s in media.shared().sessions():
        if (s.app, s.title) in which and s.status == "Paused":
            out.append((ago, s.label()))
    return out


def _unconfirmed(now: datetime, hours: float) -> list[tuple[str, str]]:
    """(HH:MM, question) of confirmations he never gave in the last `hours`, from the
    command log's "not confirmed" rows (none confirmed later with the same question)."""
    try:
        size = COMMAND_LOG.stat().st_size
        with open(COMMAND_LOG, "rb") as f:
            start = max(0, size - 400_000)
            f.seek(start)
            raw = f.read().decode("utf-8", errors="replace").split("\n")
            if start:
                raw = raw[1:]                    # a line cut in half
    except OSError:
        return []
    since = now.replace(tzinfo=None) - timedelta(hours=hours)
    missed: dict[str, str] = {}
    for line in raw:
        try:
            d = json.loads(line)
            t = datetime.strptime(d.get("t", ""), "%Y-%m-%d %H:%M:%S")
        except Exception:
            continue
        if t < since:
            continue
        q = d.get("answering") or d.get("confirm_asked") or ""
        q = re.sub(r"\s*Say 'allowed, allowed'\.?\s*$", "", str(q)).strip()
        if not q:
            continue
        if d.get("confirmed") is True:
            missed.pop(q, None)
        elif str(d.get("outcome", "")).startswith("not confirmed"):
            missed[q] = f"{t:%H:%M}"
    return [(hm, q) for q, hm in missed.items()][-2:]


def loose_ends(now: datetime) -> list[str]:
    lines = []
    try:
        for ago, label in _paused_videos(float(_cfg.get("paused_within_min", 30)) * 60):
            mins = max(1, int(ago // 60))
            lines.append(f"Paused {mins} min ago: {label}.")
    except Exception:
        log.debug("brief: no media sessions", exc_info=True)
    for hm, q in _unconfirmed(now, float(_cfg.get("loose_ends_h", 6))):
        lines.append(f"Not confirmed at {hm}: {q} Ask again if you still want it.")
    return lines


def _tab_titles() -> list[str]:
    """Every Brave tab's title (UI Automation, read-only)."""
    import uiautomation as auto

    from .winfocus import app_windows
    out = []
    for win in app_windows(whichbrowser.exe()):
        try:
            for ctrl, _ in auto.WalkControl(win, maxDepth=14):
                if ctrl.ControlTypeName == "TabItemControl":
                    out.append(ctrl.Name or "")
        except Exception:
            log.debug("brief: tab scan failed", exc_info=True)
    return out


_COUNT_APPS = ("WhatsApp", "Instagram", "Telegram", "Discord", "Slack", "LinkedIn",
               "Messenger", "Facebook")


def unread_counts(titles: list[str]) -> str | None:
    """'Unread: WhatsApp 3, Gmail 12.' from tab titles: numbers and app names only, never
    who or what (a design rule)."""
    counts: dict[str, int] = {}
    for t in titles:
        t = t or ""
        m = re.match(r"^\((\d{1,4})\)\s*(" + "|".join(_COUNT_APPS) + r")\b", t, re.I)
        if m:
            name = next(a for a in _COUNT_APPS if a.lower() == m.group(2).lower())
            counts[name] = max(counts.get(name, 0), int(m.group(1)))
            continue
        m = re.search(r"\bInbox \((\d{1,5})\)", t)
        if m and "gmail" in t.lower():
            counts["Gmail"] = counts.get("Gmail", 0) + int(m.group(1))
    if not counts:
        return None
    return "Unread: " + ", ".join(f"{k} {v}" for k, v in counts.items()) + "."


def money_line() -> str | None:
    """Claude spend today and this month, and the credit left, in rupees (a design rule)."""
    from . import credit, spend
    today = spend.summarize({"period": "today"})
    month = spend.summarize({"period": "month"})
    parts = [f"{spend.inr(today['usd'])} today", f"{spend.inr(month['usd'])} this month"]
    line = "Spent on APIs: " + ", ".join(parts) + "."
    left = credit.remaining()
    if left is not None:
        line += f" Claude credit left: about {spend.inr(left)}."
    if spend.paused("anthropic"):
        line += " Claude is paused for credit."
    return line


# ---- the brief ---------------------------------------------------------------------------------

def _run_sources(sources: list[tuple[str, Callable]], timeout: float) -> dict[str, object]:
    """Run each source on its own thread; whatever is back by the deadline counts."""
    results: dict[str, object] = {}

    def wrap(name: str, fn: Callable) -> None:
        try:
            results[name] = fn()
        except Exception as e:
            log.info("brief: %s skipped (%s: %s)", name, e.__class__.__name__, str(e)[:120])

    threads = []
    for name, fn in sources:
        th = threading.Thread(target=wrap, args=(name, fn), daemon=True, name=f"brief-{name}")
        th.start()
        threads.append(th)
    end = time.monotonic() + timeout
    for th in threads:
        th.join(max(0.0, end - time.monotonic()))
    late = [th.name for th in threads if th.is_alive()]
    if late:
        log.info("brief: late and skipped: %s", ", ".join(late))
    return dict(results)


_SOURCE_NAMES = {"agents": "your agents", "day": "your day", "market": "the markets",
                 "loose": "loose ends", "money": "what you spent", "unread": "unread counts",
                 "weather": "the weather"}


def brief(now: datetime | None = None) -> str:
    if not _on:
        return OFF
    now = now or datetime.now().astimezone()
    timeout = float(_cfg.get("source_timeout_s", 4.0))
    sources: list[tuple[str, Callable]] = [
        ("agents", lambda: agents_line(now)),
        ("day", lambda: day_lines(now)),
        ("market", lambda: market_line(now)),
        ("loose", lambda: loose_ends(now)),
        ("money", money_line),
    ]
    if _cfg.get("unread_counts", True):
        sources.append(("unread", lambda: unread_counts(_tab_titles())))
    if _cfg.get("weather", True):
        sources.append(("weather", weather_line))
    got = _run_sources(sources, timeout)
    lines = [f"Your brief, {now:%a %d %b}, {_hm(now)}."]
    for name in ("day", "agents", "market", "loose", "unread", "money", "weather"):
        v = got.get(name)
        if not v:
            continue
        lines += v if isinstance(v, list) else [str(v)]
    if len(lines) == 1:
        lines.append("I couldn't reach any of your sources just now.")
    else:                                    # failed or late: said, not just left out
        missed = [_SOURCE_NAMES[n] for n, _ in sources if n not in got]
        if missed:
            lines.append(f"I couldn't check: {', '.join(missed)}.")
    return "\n".join(lines)


# ---- what can I say here ---------------------------------------------------------------------

# App id -> (catalog bucket, own examples, names his taught rules may use).
APP_HELP: dict[str, tuple[str, list[str], tuple[str, ...]]] = {
    "spotify": ("music", ["play Arijit Singh on Spotify", "pause the music", "next song",
                          "play the third song", "turn Spotify down to 30"], ("spotify", "music", "song")),
    "youtube": ("videos", ["pause the video", "skip 10 seconds", "play the second video",
                           "what's this video about", "is this worth watching"], ("youtube", "video")),
    "netflix": ("videos", ["pause Netflix", "skip intro", "next episode", "turn on subtitles",
                           "play Stranger Things on Netflix"], ("netflix",)),
    "prime": ("videos", ["pause the video", "skip 10 seconds", "full screen",
                         "open Prime Video"], ("prime", "amazon")),
    "hotstar": ("videos", ["pause the video", "skip 10 seconds", "full screen",
                           "open JioHotstar"], ("hotstar", "jiohotstar")),
    "whatsapp": ("chats", ["open my chat with Mom", "send hi to Mom on WhatsApp (asks 'allowed, "
                           "allowed')", "open Wispr Flow", "check my messages from Rohan"],
                 ("whatsapp", "chat", "message")),
    "gmail": ("email", ["email Rohan that I'm running late (left as a draft for you to send)",
                        "open my email", "open Wispr Flow"], ("gmail", "email", "mail")),
    "outlook": ("email", ["email Rohan that I'm running late (left as a draft for you to send)",
                          "open my email", "open Wispr Flow"], ("outlook", "email", "mail")),
    "brave": ("web", ["summarize this", "search for cheap flights to Goa", "open YouTube",
                      "compare these two tabs", "close this tab (asks 'allowed, allowed')"],
              ("brave", "browser", "tab")),
    "vlc": ("videos", ["pause", "skip 30 seconds", "full screen", "play the next episode",
                       "turn VLC up to 80"], ("vlc", "player")),
    "explorer": ("apps", ["open my downloads folder", "open the F drive",
                          "play the next episode", "maximize this window"],
                 ("explorer", "folder", "file")),
    "other": ("pc", ["maximize this window", "minimize this", "move this to screen 1",
                     "open Spotify", "what's next"], ()),
}
_NAMES = {"spotify": "Spotify", "youtube": "YouTube", "netflix": "Netflix",
          "prime": "Prime Video", "hotstar": "JioHotstar", "whatsapp": "WhatsApp",
          "gmail": "Gmail", "outlook": "Outlook", "brave": "Brave", "vlc": "VLC",
          "explorer": "File Explorer", "other": "this window"}


def _front_app() -> tuple[str, str]:
    """(app id, window title) of the window in front."""
    import ctypes

    from .control import _exe, _title
    hwnd = ctypes.windll.user32.GetForegroundWindow()
    exe = (_exe(hwnd) or "").lower()
    title = _title(hwnd) or ""
    url = ""
    if exe == whichbrowser.exe():
        try:
            from .browser import active_url
            from .winfocus import app_windows
            win = next((w for w in app_windows(whichbrowser.exe()) if w.NativeWindowHandle == hwnd), None)
            url = active_url(win, wait=0.2) if win is not None else ""
        except Exception:
            url = ""
    return app_of(exe, title, url), title


def app_of(exe: str, title: str, url: str = "") -> str:
    exe, low, u = (exe or "").lower(), (title or "").lower(), (url or "").lower()
    if exe == "spotify.exe":
        return "spotify"
    if exe in ("vlc.exe", "mpc-hc64.exe", "mpc-hc.exe", "mpc-be64.exe", "potplayermini64.exe",
               "potplayer64.exe", "wmplayer.exe"):
        return "vlc"
    if exe == "explorer.exe":
        return "explorer"
    if exe in ("whatsapp.exe", "whatsapp.root.exe"):
        return "whatsapp"
    if exe in ("outlook.exe", "olk.exe"):
        return "outlook"
    if exe in ("brave.exe", "chrome.exe", "msedge.exe", "firefox.exe", whichbrowser.exe()):
        for key, words in (("youtube", ("youtube.com", "youtu.be", "- youtube")),
                           ("netflix", ("netflix.com", "netflix")),
                           ("prime", ("primevideo.com", "prime video")),
                           ("hotstar", ("hotstar.com", "hotstar")),
                           ("whatsapp", ("web.whatsapp.com", "whatsapp")),
                           ("gmail", ("mail.google.com", "gmail")),
                           ("outlook", ("outlook.live.com", "outlook.office", "- outlook"))):
            if any(w in u or w in low for w in words):
                return key
        return "brave"
    return "other"


def _catalog_examples(bucket: str, app: str) -> list[str]:
    """Example phrases from jarvis.catalog (another helper's module), if it exists."""
    try:
        from . import catalog            # noqa: guarded: may not exist yet
    except Exception:
        return []
    try:
        entries = catalog.entries(bucket=bucket)
    except Exception:
        log.debug("brief: catalog unreadable", exc_info=True)
        return []
    name = _NAMES.get(app, "").lower()
    out = []
    for e in entries or []:
        says = [str(s) for s in (e.get("say") if isinstance(e, dict) else None) or []]
        if not says:
            continue
        hit = next((s for s in says if name and name.split()[0] in s.lower()), None)
        out.append(hit or says[0])
    # Ones naming the app first.
    out.sort(key=lambda s: 0 if name and name.split()[0] in s.lower() else 1)
    return out


def taught_rules(app: str) -> list[str]:
    words = APP_HELP.get(app, ("", [], ()))[2]
    if not words:
        return []
    out = []
    for r in _memory().get("rules") or []:
        low = str(r).lower()
        if any(re.search(rf"\b{re.escape(w)}", low) for w in words):
            out.append(str(r))
    return out[-3:]


def what_can_i_say() -> str:
    try:
        app, title = _front_app()
    except Exception:
        log.debug("brief: front window unreadable", exc_info=True)
        app, title = "other", ""
    bucket, own, _ = APP_HELP.get(app, APP_HELP["other"])
    examples: list[str] = []
    for s in _catalog_examples(bucket, app) + own:
        if s.lower() not in {e.lower() for e in examples}:
            examples.append(s)
        if len(examples) >= 5:
            break
    head = whichbrowser.text(f"In {_NAMES.get(app, 'this window')} you can say:") if app != "other" else \
        "Here you can say:"
    lines = [head] + [f"- {e}" for e in examples[:5]]
    rules = taught_rules(app)
    if rules:
        lines.append("Your rules for it:")
        lines += [f"- {r}" for r in rules]
    lines.append(ALL_COMMANDS)
    return "\n".join(lines)


# ---- plans ------------------------------------------------------------------------------------

def plan(name: str, args: dict | None = None):
    if name not in ACTIONS:
        return None
    from .tools import Plan
    args = args or {}
    if name == "what_can_i_say":
        return Plan("Help  ·  what you can say here", what_can_i_say)
    if name == "clock":
        return Plan("Time", lambda: clock() if _on else OFF)
    if args.get("set_city"):
        c = str(args["set_city"])
        return Plan(f"Brief  ·  your city: {c}", lambda: set_city(c) if _on else OFF)
    return Plan("Brief  ·  your day", brief)


COMMANDS = [
    {"bucket": "agents", "action": "brief",
     "say": ["brief me", "give me my brief", "morning brief", "what's my day look like",
             "catch me up"],
     "does": "Your day in one box: next meeting and tasks, your agents, markets, loose ends, "
             "unread counts, API spend in rupees and the weather.",
     "notes": ["only when you ask", "no AI model, free", "works during games",
               "unread messages are counts only"]},
    {"bucket": "agents", "action": "brief",
     "say": ["my city is Pune", "set my city to Mumbai", "I live in Delhi"],
     "does": "Saves your city so the brief can show its weather.",
     "notes": ["the weather comes from Open-Meteo, free"]},
    {"bucket": "jarvis", "action": "clock",
     "say": ["what time is it", "what's the date today", "what day is it", "kitne baje hain"],
     "does": "Shows the time and date from your PC's clock.",
     "notes": ["no AI model, free", "works during games"]},
    {"bucket": "jarvis", "action": "what_can_i_say",
     "say": ["what can I say here", "what can I do here", "what commands work here",
             "help with this app"],
     "does": "Lists 3 to 5 commands for the app in front, plus the rules you taught for it.",
     "notes": ["works during games"]},
]
