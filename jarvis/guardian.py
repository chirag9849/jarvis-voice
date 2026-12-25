"""Jarvis reads sub-agent 01, the Outlook & Tasks Guardian (design note: link the
sub-agents to Jarvis where it helps). Read-only: nothing here changes a task, a block or
a mail.

"Hey Jarvis, what's next?" / "what's on my plate today?" / "what did the Guardian do
today?" -> a short answer in the box (no spoken reply, rule 7).

Where the answers come from (both on this PC):
- the Guardian's dashboard JSON, GET http://127.0.0.1:8781/api/state (its local service);
  when that doesn't answer, its last save, `data/state.json` in the Guardian's folder;
- the shared ledger, `_shared/ledger/events.jsonl` (one JSON line per thing an agent did),
  only the Guardian's own lines for that day, only real ones (`origin` "live": the
  prototype history the Sub-Agents project filled in for its day dial is never told to
  him as something that happened). When the file can't be read, the Guardian's
  /api/ledger (which has no origin field).

Off until `enable()` (app._startup, real starts only), so tests never read his real
Guardian. Tests call enable() with temp files and a fake `get`.

The phrases: commands.py (always on, like the spend tracker) and `asks()` for the
brain's after-check (other wordings Claude routed elsewhere).
"""
from __future__ import annotations

import json
import logging
import re
from datetime import date, datetime, timedelta
from pathlib import Path
from typing import Callable

log = logging.getLogger("jarvis.guardian")

SUBAGENTS = Path(__file__).resolve().parent.parent.parent / "Sub-Agents"   # next to this folder
DEFAULTS = {
    "enabled": True,
    "url": "http://127.0.0.1:8781",
    "state_file": str(SUBAGENTS / "Outlook and Tasks Guardian skill" / "data" / "state.json"),
    "ledger_file": str(SUBAGENTS / "_shared" / "ledger" / "events.jsonl"),
    "timeout_s": 1.5,
    # The Guardian calls a task stale when it is more than this many days overdue (its own
    # [hours] stale_days): not booked by it, listed to reschedule or close.
    "stale_days": 7,
    # A saved state older than this is "its last save at HH:MM" (it polls every 2 min).
    "old_after_s": 15 * 60,
    # Adding a task by voice writes to his Google Tasks: rule 6's easier tier, so it asks
    # "allowed, allowed" first (Claude's default 2026-11-19; false = straight away).
    "confirm_add": True,
}

KINDS = ("next", "today", "log")
LABELS = {"next": "what's next", "today": "on your plate today", "log": "what it did today"}

OFF = "The Guardian link is off."
NOT_FOUND = ("I can't reach the Guardian: its service isn't answering and it has no saved "
             "state. It starts at logon (Task Scheduler: \"Sub-Agent 01 - Outlook and "
             "Tasks Guardian\").")

_cfg: dict = dict(DEFAULTS)
_on = False
_get: Callable | None = None          # tests: a fake requests.get
_post: Callable | None = None         # tests: a fake requests.post


def enable(cfg: dict | None = None, get: Callable | None = None,
           post: Callable | None = None) -> None:
    """Turn the link on (app._startup). cfg: overrides of DEFAULTS ([guardian] in
    config.toml); get / post: requests stand-ins (tests)."""
    global _cfg, _on, _get, _post
    _cfg = dict(DEFAULTS, **(cfg or {}))
    _on = bool(_cfg.get("enabled", True))
    _get, _post = get, post


def disable() -> None:
    global _cfg, _on, _get, _post
    _cfg, _on, _get, _post = dict(DEFAULTS), False, None, None


def confirm_add() -> bool:
    """Ask "allowed, allowed" before adding a task (rule 6; `[guardian] confirm_add`)."""
    return bool(_cfg.get("confirm_add", True))


def enabled() -> bool:
    return _on


# ---- reading ---------------------------------------------------------------------------

def _http_json(path: str, params: dict | None = None):
    url = _cfg["url"].rstrip("/") + path
    timeout = float(_cfg.get("timeout_s", 1.5))
    if _get is not None:
        r = _get(url, params=params, timeout=timeout)
    else:
        import requests
        with requests.Session() as s:
            s.trust_env = False                  # localhost: never through a proxy
            r = s.get(url, params=params, timeout=timeout)
    if getattr(r, "status_code", 200) >= 300:
        raise OSError(f"HTTP {r.status_code}")
    return r.json()


def fetch_state(now: datetime) -> tuple[dict | None, str]:
    """(state, note). note "" = live from the service; else what the answer is based on
    (its last save) or why there is nothing."""
    try:
        s = _http_json("/api/state")
        if isinstance(s, dict) and "tasks" in s:
            return s, ""
    except Exception as e:                          # not running, timeout, bad JSON
        log.info("guardian: the service didn't answer (%s); reading its last save", e)
    p = Path(_cfg["state_file"])
    try:
        s = json.loads(p.read_text(encoding="utf-8"))
    except Exception as e:
        log.info("guardian: no saved state either (%s)", e)
        return None, NOT_FOUND
    note = ""
    try:
        made = datetime.fromisoformat(s.get("generated_at", ""))
        made = made if made.tzinfo else made.astimezone()
        age = ((now if now.tzinfo else now.astimezone()) - made).total_seconds()
        if age > float(_cfg["old_after_s"]):
            when = f"{made:%H:%M}" if made.date() == now.date() else f"{made:%a %H:%M}"
            note = f"The Guardian isn't answering; this is from its last save at {when}."
    except Exception:
        note = "The Guardian isn't answering; this is from its last save."
    return s, note


def read_ledger(day: str) -> list[dict]:
    """The Guardian's own real ledger lines for `day` (YYYY-MM-DD), oldest first."""
    p = Path(_cfg["ledger_file"])
    out: list[dict] = []
    try:
        with p.open(encoding="utf-8") as f:
            for line in f:
                line = line.strip()
                if not line:
                    continue
                try:
                    e = json.loads(line)
                except ValueError:
                    continue
                if e.get("agent") == "guardian" and str(e.get("ts", ""))[:10] == day \
                        and e.get("origin", "live") != "backfill":
                    out.append(e)
    except OSError as e:
        log.info("guardian: ledger file unreadable (%s); asking the service", e)
        try:
            body = _http_json("/api/ledger", {"day": day})
            out = [e for e in body.get("events", []) if e.get("agent") == "guardian"]
        except Exception as e2:
            log.info("guardian: no ledger from the service either (%s)", e2)
    out.sort(key=lambda e: str(e.get("ts", "")))
    return out


# ---- the answers -----------------------------------------------------------------------

def short_title(title: str, most: int = 60) -> str:
    """A task title that fits a box line, never with an ellipsis (a design rule): a long one
    is cut at its first natural break (":", " - ", "(") or to its first eight words."""
    t = re.sub(r"\s+", " ", str(title or "")).strip()
    if len(t) <= most:
        return t
    for sep in (":", " - ", " – ", "("):
        head = t.split(sep, 1)[0].strip()
        if 3 <= len(head) <= most:
            return head
    words = t.split()
    while len(" ".join(words)) > most and len(words) > 3:
        words = words[:-1]
    return " ".join(words[:8])


def _is_task(t: dict) -> bool:
    """Real open tasks only: not done, and a title with letters (his list has "-----")."""
    return t.get("status") != "done" and bool(re.search(r"[^\W\d_]", t.get("title") or ""))


def _due(t: dict) -> date | None:
    try:
        return date.fromisoformat(str(t.get("due") or "")[:10])
    except ValueError:
        return None


def _slot(t: dict) -> tuple[datetime, datetime] | None:
    s = t.get("slot") or {}
    try:
        return datetime.fromisoformat(s["start"]), datetime.fromisoformat(s["end"])
    except (KeyError, TypeError, ValueError):
        return None


def _when_due(d: date, today: date) -> str:
    days = (d - today).days
    if days == 0:
        return "due today"
    if days == 1:
        return "due tomorrow"
    if days == -1:
        return "overdue since yesterday"
    if days < 0:
        return f"overdue since {d.day} {d:%b}"
    if days < 7:
        return f"due {d:%a}"
    return f"due {d.day} {d:%b}"


class Board:
    """The open tasks sorted the way he'd work through them."""

    def __init__(self, state: dict, now: datetime):
        self.state, self.now = state, now
        self.today = now.date()
        stale_days = int(_cfg.get("stale_days", 7))
        tasks = state.get("tasks")
        # Only task records count: a state of another shape (a newer or half-written
        # Guardian file) answers with what it has instead of failing (hunt 2026-12-03).
        self.open = [t for t in (tasks if isinstance(tasks, list) else [])
                     if isinstance(t, dict) and _is_task(t)]
        self.stale, self.live = [], []
        for t in self.open:
            d = _due(t)
            if d is not None and (self.today - d).days > stale_days:
                self.stale.append(t)
            else:
                self.live.append(t)
        self.live.sort(key=self._rank)
        self.overdue = [t for t in self.live if (_due(t) or self.today) < self.today]
        self.due_today = [t for t in self.live if _due(t) == self.today]
        self.blocks = sorted(((*_slot(t), t) for t in self.open if _slot(t)),
                             key=lambda x: x[0])

    def _rank(self, t: dict):
        d = _due(t)
        if d is None:
            bucket, key = 4, ""
        else:
            days = (d - self.today).days
            bucket = 0 if days < 0 else 1 if days == 0 else 2 if days <= 2 else 3
            key = d.isoformat()
        return (bucket, t.get("priority") or "P2", key)

    def why(self, t: dict, priority: bool = True) -> str:
        d = _due(t)
        bits = [t.get("priority") or "P2"] if priority else []
        if d is not None:
            bits.append(_when_due(d, self.today))
        return f"{short_title(t.get('title'))} ({', '.join(bits)})" if bits else \
            short_title(t.get("title"))

    def current_block(self):
        for s, e, t in self.blocks:
            if s <= self.now < e:
                return s, e, t
        return None

    def next_block(self):
        for s, e, t in self.blocks:
            if s > self.now:
                return s, e, t
        return None

    def planning_note(self) -> str:
        """Why nothing is booked, in his words (Outlook not linked yet)."""
        errs = (self.state.get("agent") or {}).get("errors") or {}
        if "calendar" in errs or "outlook" in errs:
            return "No focus blocks booked: planning waits for Outlook."
        return "No focus blocks booked."


def _hm(d: datetime) -> str:
    return f"{d:%H:%M}"


def answer_next(state: dict, now: datetime) -> str:
    b = Board(state, now)
    lines = []
    cur = b.current_block()
    if cur:
        lines.append(f"Now: {short_title(cur[2]['title'])}, until {_hm(cur[1])}.")
    nb = b.next_block()
    if nb:
        day = "" if nb[0].date() == b.today else \
            ("tomorrow " if (nb[0].date() - b.today).days == 1 else f"{nb[0]:%a} ")
        lines.append(f"Next block: {short_title(nb[2]['title'])}, {day}{_hm(nb[0])}–{_hm(nb[1])}.")
    picks = [t for t in b.live if not (cur and t is cur[2]) and not (nb and t is nb[2])]
    if picks:
        lines.append(("Then: " if lines else "Up next: ") + b.why(picks[0]) + ".")
        if len(picks) > 1 and not lines[0].startswith("Now"):
            lines.append("After that: " + b.why(picks[1]) + ".")
    elif not lines:
        lines.append("Nothing open on your list." if not b.stale else
                     "Nothing current on your list.")
    if not cur and not nb:
        lines.append(b.planning_note())
    if b.stale:
        lines.append(f"{len(b.stale)} stale item{'s' if len(b.stale) != 1 else ''} "
                     "to reschedule or close.")
    return "\n".join(lines)


def answer_today(state: dict, now: datetime) -> str:
    b = Board(state, now)
    lines = []
    head = [f"{len(b.due_today)} due today" if b.due_today else "nothing due today"]
    if b.overdue:
        head.append(f"{len(b.overdue)} overdue")
    soon = [t for t in b.live if (d := _due(t)) and (d - b.today).days == 1]
    if soon:
        head.append(f"{len(soon)} due tomorrow")
    lines.append(f"{now:%a %d %b}: " + ", ".join(head) + ".")
    p1 = [t for t in b.live if (t.get("priority") or "P2") == "P1"][:3]
    if p1:
        lines.append("Top P1s: " + " · ".join(b.why(t, priority=False) for t in p1) + ".")
    elif b.live:
        lines.append("First up: " + b.why(b.live[0]) + ".")
    today_blocks = [(s, e, t) for s, e, t in b.blocks if s.date() == b.today]
    if today_blocks:
        nxt = next(((s, e, t) for s, e, t in today_blocks if e > now), None)
        line = f"{len(today_blocks)} block{'s' if len(today_blocks) != 1 else ''} booked today"
        if nxt:
            line += f", next {short_title(nxt[2]['title'])} at {_hm(nxt[0])}"
        lines.append(line + ".")
    else:
        lines.append(b.planning_note())
    k = state.get("kpis") or {}
    important = [m for m in state.get("mail") or [] if m.get("important")]
    if important:
        m = important[0]
        lines.append(f"Mail that needs you: {len(important)} (latest: {m.get('from', '')}, "
                     f"\"{short_title(m.get('subject'), 50)}\").")
    elif k.get("mail_scanned"):
        lines.append(f"Mail: {k['mail_scanned']} scanned, nothing that needs you.")
    tail = f"{len(b.open)} open"
    if b.stale:
        tail += f" · {len(b.stale)} stale (to reschedule or close)"
    lines.append(tail + ".")
    return "\n".join(lines)


_EV_LABEL = {"ping": "Pinged you", "mail": "Mail", "task": "New task", "merge": "Merged",
             "block": "Booked", "replan": "Moved", "done": "Done", "digest": "Digest",
             "alert": "Alert"}
_HANDLED = {"mail", "task", "merge", "block", "replan", "done"}


def answer_log(state: dict | None, events: list[dict], now: datetime) -> str:
    pings = [e for e in events if e.get("channels")]
    handled = [e for e in events if e.get("kind") in _HANDLED]
    agent = (state or {}).get("agent") or {}
    status = agent.get("status") or ""
    lines = []
    if not events:
        lines.append("Nothing logged by the Guardian yet today.")
    else:
        lines.append(f"The Guardian today: {len(pings)} ping{'s' if len(pings) != 1 else ''}, "
                     f"{len(handled)} thing{'s' if len(handled) != 1 else ''} handled.")
        for e in events[-3:][::-1]:
            what = _EV_LABEL.get(e.get("kind"), str(e.get("kind") or "").title())
            line = f"{str(e.get('ts', ''))[11:16]} {what}: {short_title(e.get('title'), 50)}"
            detail = re.sub(r"\s+", " ", str(e.get("detail") or "")).strip()
            if detail and len(detail) <= 50:
                line += f" ({detail})"
            lines.append(line)
    if state:
        b = Board(state, now)
        watch = f"Watching {len(b.open)} open tasks"
        last = agent.get("last_sync") or ""
        if len(last) >= 16:
            watch += f", last check {last[11:16]}"
        if status:
            watch += f" · {status}"
        lines.append(watch + ".")
    return "\n".join(lines)


def answer(kind: str, now: datetime | None = None) -> str:
    """The box text for one of KINDS."""
    if not _on:
        return OFF
    now = now or datetime.now().astimezone()
    kind = kind if kind in KINDS else "today"
    state, note = fetch_state(now)
    if kind == "log":
        text = answer_log(state, read_ledger(now.date().isoformat()), now)
    elif state is None:
        return note
    else:
        text = answer_next(state, now) if kind == "next" else answer_today(state, now)
    return f"{text}\n{note}" if note and state is not None else text


def plan(name: str, args: dict | None = None):
    """A tools.Plan for the "guardian" / "agents" / "stocks" actions; None for every other action."""
    if name == "agents":
        return agents_plan(args)
    if name == "stocks":
        from .equity import plan as stocks_plan
        return stocks_plan(args)
    if name != "guardian":
        return None
    from .tools import Plan
    kind = str((args or {}).get("ask") or "today")
    kind = kind if kind in KINDS else "today"
    return Plan(f"Guardian  ·  {LABELS[kind]}", lambda: answer(kind))


# ---- the orchestrator, sub-agent 00 (design note, relayed by the Sub-Agents session:
# link Jarvis to it; spec `Sub-Agents\Orchestrator\JARVIS_LINK.md`, fields CONTRACTS.md
# §5). Read-only GET 127.0.0.1:8780/api/overview. Only the live fields: `spoken_summary`,
# `live_today`, `needs_you`, `online` / `status`; never `today` / `totals` / `last_ping`
# (they include the dial's filled-in history). Box only (a design rule), never spoken.

ORCH_URL = "http://127.0.0.1:8780/api/overview"
ORCH_FILE = SUBAGENTS / "Orchestrator" / "data" / "state.json"
ORCH_TIMEOUT_S = 3.0
ORCH_OLD_S = 10 * 60
ORCH_DOWN = "The orchestrator isn't running."
AGENT_KINDS = ("summary", "needs", "running")
_AGENT_LABEL = {"summary": "what your agents did today", "needs": "what needs you",
                "running": "is everything running"}


def fetch_overview(now: datetime) -> tuple[dict | None, str]:
    """(overview, note): the service, else its saved copy ("may be out of date" when older
    than 10 min), else (None, ORCH_DOWN)."""
    url = _cfg.get("orchestrator_url", ORCH_URL)
    try:
        if _get is not None:
            r = _get(url, params=None, timeout=ORCH_TIMEOUT_S)
        else:
            import requests
            with requests.Session() as s:
                s.trust_env = False
                r = s.get(url, timeout=ORCH_TIMEOUT_S)
        if getattr(r, "status_code", 200) < 300:
            o = r.json()
            if isinstance(o, dict) and "agents" in o:
                return o, ""
    except Exception as e:
        log.info("orchestrator: no answer (%s); reading its saved state", e)
    try:
        o = json.loads(Path(_cfg.get("orchestrator_file", ORCH_FILE)).read_text(encoding="utf-8"))
    except Exception:
        return None, ORCH_DOWN
    note = ""
    try:
        made = datetime.fromisoformat(o.get("generated_at", ""))
        made = made if made.tzinfo else made.astimezone()
        if ((now if now.tzinfo else now.astimezone()) - made).total_seconds() > ORCH_OLD_S:
            note = f"The orchestrator isn't answering; this may be out of date (saved {made:%H:%M})."
    except Exception:
        note = "The orchestrator isn't answering; this may be out of date."
    return o, note


def _agent_named(o: dict, name: str) -> dict | None:
    name = (name or "").strip().lower()
    for a in o.get("agents") or []:
        if name and name in (str(a.get("id", "")).lower(), str(a.get("short", "")).lower()):
            return a
    return None


def answer_agents(kind: str, o: dict, agent: str = "") -> str:
    if kind == "summary":
        a = _agent_named(o, agent) if agent else None
        if a:
            lt = a.get("live_today") or {}
            return (f"{a.get('short') or a.get('id')}: {lt.get('pings', 0)} pings, "
                    f"{lt.get('handled', 0)} handled today. Status: {a.get('status') or '?'}.")
        return str(o.get("spoken_summary") or "No summary from the orchestrator yet.")
    if kind == "needs":
        items = list(o.get("needs_you") or [])
        if not items:
            return "Nothing needs you right now."
        items.sort(key=lambda x: 0 if x.get("level") == "warn" else 1)  # stable: keeps order
        n = len(items)
        head = f"{n} thing{'s' if n != 1 else ''} need{'s' if n == 1 else ''} you:"
        return "\n".join([head] + [f"{short_title(x.get('title'))}, {x.get('when') or ''}".rstrip(", ")
                                   for x in items[:3]])
    orch = o.get("orchestrator") or {}
    agents = o.get("agents") or []
    down = [a.get("short") or a.get("id") for a in agents if not a.get("online")]
    run, of = orch.get("running", len(agents) - len(down)), orch.get("of", len(agents))
    if not down:
        return f"Everything is running: all {of} agents are on."
    return (f"{run} of {of} agents running. " +
            " ".join(f"{d} is paused." for d in down))


def agents_plan(args: dict | None):
    from .tools import Plan
    args = args or {}
    kind = str(args.get("ask") or "summary")
    kind = kind if kind in AGENT_KINDS else "summary"
    agent = str(args.get("agent") or "")

    def run() -> str:
        if not _on:
            return OFF
        now = datetime.now().astimezone()
        o, note = fetch_overview(now)
        if o is None:
            return note
        text = answer_agents(kind, o, agent)
        return f"{text}\n{note}" if note else text
    return Plan(f"Agents  ·  {_AGENT_LABEL[kind]}", run)


def agents_kind(text: str) -> dict:
    """{"ask": summary|needs|running, "agent": name} for words known to ask the
    orchestrator (commands.py)."""
    low = (text or "").lower()
    if re.search(r"\b(?:running|online|up|working|status|paused)\b", low) and not \
            re.search(r"\bdid\b|\bdone\b|\bdoing\b", low):
        return {"ask": "running"}
    if re.search(r"\bneed|\bwaiting\b", low):
        return {"ask": "needs"}
    m = re.search(r"\b(placement|academic|guardian|orchestrator)\b", low)
    return {"ask": "summary", **({"agent": m.group(1)} if m else {})}


# ---- adding a task by voice (design note: "I tried asking Jarvis to set up a task,
# but it didn't do that ... It should be able to now that I have linked everything") ----
#
# Claude picks the add_task action with the title and his own words for when ("tomorrow",
# "Friday 5 pm", "in 2 hours"); Jarvis turns those into a date / time itself (IST, below,
# no model), and the Guardian (POST /api/task/new, local only) puts it in Google Tasks
# and its register and books a block. The Guardian writes the ledger line; Jarvis never
# does. Rule 6: writing to his account is the easier tier, so it asks "allowed, allowed"
# first unless `[guardian] confirm_add = false` (Claude's default 2026-11-19, his call).

ADD_TIMEOUT_S = 12.0          # Google Tasks + planning can take a few seconds
NO_GUARDIAN = ("I couldn't reach the Guardian, so the task wasn't added. Its service "
               "starts at logon (Task Scheduler: \"Sub-Agent 01 - Outlook and Tasks "
               "Guardian\").")

_WEEKDAYS = ["monday", "tuesday", "wednesday", "thursday", "friday", "saturday", "sunday"]
_WD_SHORT = {d[:3]: i for i, d in enumerate(_WEEKDAYS)} | {"tues": 1, "thur": 3, "thurs": 3}
_MONTHS = ["january", "february", "march", "april", "may", "june", "july", "august",
           "september", "october", "november", "december"]
_MON = {m[:3]: i + 1 for i, m in enumerate(_MONTHS)} | {"sept": 9}
_NUM = {"a": 1, "an": 1, "one": 1, "two": 2, "three": 3, "four": 4, "five": 5, "six": 6,
        "seven": 7, "eight": 8, "nine": 9, "ten": 10, "eleven": 11, "twelve": 12,
        "fifteen": 15, "twenty": 20, "thirty": 30, "forty": 40, "forty five": 45,
        "couple of": 2, "a couple of": 2, "few": 3, "a few": 3}
_PARTS = {"morning": (9, 0), "afternoon": (14, 0), "evening": (18, 0), "night": (21, 0),
          "tonight": (21, 0), "noon": (12, 0), "midday": (12, 0), "lunch": (13, 0),
          "midnight": (23, 59), "subah": (9, 0), "shaam": (18, 0), "raat": (21, 0)}


def _num(s: str) -> float | None:
    s = s.strip()
    if re.fullmatch(r"\d+(?:\.\d+)?", s):
        return float(s)
    if s in ("half an", "half a", "half"):
        return 0.5
    return float(_NUM[s]) if s in _NUM else None


def resolve_when(words: str, now: datetime) -> tuple[str | None, str, bool]:
    """His words for when a task is due -> (due, label, understood).
    due: "YYYY-MM-DD" (a day only) or an ISO time with the offset ("2026-11-20T17:00:00
    +05:30"), None when nothing was said or understood. label: how the box says it ("Fri
    17:00", "tomorrow"). understood False: words were said but none read as a time.
    Dates are day/month (India). "At 5" with no am / pm = 5 pm (1-7 o'clock are his
    afternoon / evening; "morning" keeps am). A time with no day = today, or tomorrow
    when that time has passed. "Next Friday" = the coming Friday (a week later only when
    said on a Friday)."""
    low = re.sub(r"[^\w:/.\- ]+", " ", (words or "").lower())
    low = re.sub(r"\.(?=\s|$)", " ", low)                  # sentence dots, not "p.m"
    low = " " + re.sub(r"\s+", " ", low).strip() + " "
    if not low.strip():
        return None, "", True
    if not now.tzinfo:
        now = now.astimezone()
    today = now.date()
    day: date | None = None
    wd, target = None, -1
    at: tuple[int, int] | None = None
    exact: datetime | None = None
    missing = False                      # a date was said, but there is no such day

    # "in 2 hours", "in half an hour", "in 3 days", "after 20 minutes"
    m = re.search(r"\b(?:in|after) (\d+(?:\.\d+)?|half an|half a|a couple of|a few|couple of|"
                  r"few|an|a|one|two|three|four|five|six|seven|eight|nine|ten|eleven|twelve|"
                  r"fifteen|twenty|thirty|forty five|forty) (minutes?|mins?|hours?|hrs?|days?|"
                  r"weeks?)\b", low)
    from . import timers
    length = re.search(rf"\b(?:in|after) ({timers.DUR})\b", low)
    secs = timers.parse_duration(length[1]) if length else None
    if secs and secs >= 60:
        # In full: "in an hour and a half" was one hour (2026-12-25).
        exact = (now + timedelta(seconds=secs)).replace(second=0, microsecond=0)
    elif m and _num(m.group(1)) is not None:
        n, unit = _num(m.group(1)), m.group(2)
        if unit.startswith(("min", "hour", "hr")):
            exact = (now + timedelta(minutes=n if unit.startswith("min") else n * 60)
                     ).replace(second=0, microsecond=0)
        else:
            day = today + timedelta(days=int(n * (7 if unit.startswith("week") else 1)))

    if exact is None:
        # the day
        months = "|".join(_MONTHS + list(_MON))
        dm = re.search(rf"\b(\d{{1,2}})(?:st|nd|rd|th)?(?: of)? ({months})\b", low) or \
            re.search(rf"\b({months}) (\d{{1,2}})(?:st|nd|rd|th)?\b", low)
        iso = re.search(r"\b(\d{4})-(\d{1,2})-(\d{1,2})\b", low)
        num = re.search(r"\b(\d{1,2})[/-](\d{1,2})(?:[/-](\d{2,4}))?\b", low)
        wd = re.search(r"\b(next |this |coming )?(" + "|".join(_WEEKDAYS) +
                       r"|mon|tue|tues|wed|thu|thur|thurs|fri|sat|sun)\b", low)
        th = re.search(r"(?:^|\b(?:on|by|before|the)) (?:the )?(\d{1,2})(?:st|nd|rd|th)\b", low)
        if day is not None:
            pass
        elif re.search(r"\bday after tomorrow\b|\bparso\b", low):
            day = today + timedelta(days=2)
        elif re.search(r"\b(?:tomorrow|tmrw|tomorow|kal)\b", low):
            day = today + timedelta(days=1)
        elif re.search(r"\b(?:today|tonight|aaj|end of (?:the )?day|eod)\b", low):
            day = today
        elif iso:
            try:
                day = date(int(iso[1]), int(iso[2]), int(iso[3]))
            except ValueError:
                pass
        elif dm:
            a, b = dm.group(1), dm.group(2)
            dd, mname = (a, b) if a.isdigit() else (b, a)
            month = _MONTHS.index(mname) + 1 if mname in _MONTHS else _MON[mname]
            try:
                day = date(today.year, month, int(dd))
                if day < today:
                    day = date(today.year + 1, month, int(dd))
            except ValueError:
                day, missing = None, True
        elif num:
            try:
                y = int(num[3]) if num[3] else today.year
                y = y + 2000 if y < 100 else y
                day = date(y, int(num[2]), int(num[1]))
                if not num[3] and day < today:
                    day = date(y + 1, int(num[2]), int(num[1]))
            except ValueError:
                day, missing = None, True
        elif wd:
            target = _WEEKDAYS.index(wd.group(2)) if wd.group(2) in _WEEKDAYS else \
                _WD_SHORT[wd.group(2)]
            ahead = (target - today.weekday()) % 7
            if ahead == 0 and wd.group(1) == "next ":
                ahead = 7
            day = today + timedelta(days=ahead)
        elif re.search(r"\bnext week\b", low):
            day = today + timedelta(days=7 - today.weekday())
        elif re.search(r"\bend of (?:the |this )?week\b", low):
            day = today + timedelta(days=(6 - today.weekday()) % 7)
        elif re.search(r"\bweekend\b", low):
            day = today + timedelta(days=(5 - today.weekday()) % 7)
        elif th:
            # The next month that has it: "the 30th" said in February is 30 March (it used
            # to fall back to today, 2026-12-22).
            first = today.replace(day=1)
            for _ in range(3):
                try:
                    day = first.replace(day=int(th[1]))
                except ValueError:
                    day = None
                if day is not None and day >= today:
                    break
                day = None
                first = (first + timedelta(days=32)).replace(day=1)
            missing = day is None
        if missing:
            return None, "", False       # never today instead of a day that isn't there
        # the time
        tm = None
        for pat in (r"\b(?P<h>\d{1,2})(?:[:.](?P<m>\d{2}))? ?(?P<ap>a\.?m\.?|p\.?m\.?)(?![a-z])",
                    r"\b(?:at|by|around|before|till|until) (?P<h>\d{1,2})(?:[:.](?P<m>\d{2}))?"
                    r"(?: (?:o ?clock|baje))?(?![\d/\-a-z])",
                    r"\b(?P<h>\d{1,2}):(?P<m>\d{2})\b",
                    r"\b(?P<h>\d{1,2}) (?:baje|o ?clock)\b"):
            tm = re.search(pat, low)
            if tm:
                break
        if tm:
            h, mi = int(tm["h"]), int(tm.groupdict().get("m") or 0)
            ap = (tm.groupdict().get("ap") or "").replace(".", "")
            if ap == "pm" and h < 12:
                h += 12
            elif ap == "am" and h == 12:
                h = 0
            elif not ap and h < 12:
                evening = re.search(r"\b(?:evening|night|tonight|shaam|raat|afternoon)\b", low)
                morning = re.search(r"\b(?:morning|subah)\b", low)
                if evening or (not morning and 1 <= h <= 7):
                    h += 12
            if not ap and h in (12, 13, 14, 15, 16) and int(tm["h"]) <= 12 and \
                    re.search(r"\b(?:night|tonight|raat)\b", low):
                # "Tonight at 12" is midnight, "tonight at 1" an hour later: not the
                # afternoon that is over (2026-12-22). It belongs to the next date.
                h -= 12
                if day is not None and not (day == today and now.hour < 5):
                    day += timedelta(days=1)
            if 0 <= h <= 23 and 0 <= mi <= 59:
                at = (h, mi)
        else:
            for word, hm in _PARTS.items():
                if re.search(rf"\b{word}\b", low):
                    at = hm
                    break

    if exact is not None:
        when = exact
    elif at is not None:
        d = day or today
        when = datetime(d.year, d.month, d.day, at[0], at[1], tzinfo=now.tzinfo)
        if day is None and when <= now:
            when += timedelta(days=1)                      # "at 9" said at 10 pm: tomorrow
        elif when <= now and wd and d == today and today.weekday() == target and \
                not re.search(r"\b(?:today|tonight|aaj)\b", low):
            when += timedelta(days=7)    # "Friday at 5" said on Friday at 8 pm: the next one
    elif day is not None:
        return day.isoformat(), _day_label(day, today), True
    else:
        return None, "", False
    return when.isoformat(timespec="seconds"), \
        f"{_day_label(when.date(), today)} {when:%H:%M}", True


def _day_label(d: date, today: date) -> str:
    days = (d - today).days
    if days == 0:
        return "today"
    if days == 1:
        return "tomorrow"
    if 1 < days < 7:
        return f"{d:%a}"
    return f"{d:%a} {d.day} {d:%b}"


def _post_task(body: dict) -> dict:
    url = _cfg["url"].rstrip("/") + "/api/task/new"
    if _post is not None:
        r = _post(url, json=body, timeout=ADD_TIMEOUT_S)
    else:
        import requests
        with requests.Session() as s:
            s.trust_env = False
            r = s.post(url, json=body, timeout=ADD_TIMEOUT_S)
    try:
        data = r.json()
    except ValueError:
        data = {}
    if not isinstance(data, dict):
        data = {}
    if getattr(r, "status_code", 200) >= 500 or ("ok" not in data and
                                                 getattr(r, "status_code", 200) >= 300):
        raise OSError(f"HTTP {getattr(r, 'status_code', '?')}")
    return data


def _hm_of(iso: str) -> datetime | None:
    try:
        return datetime.fromisoformat(iso)
    except (TypeError, ValueError):
        return None


def added_text(reply: dict, now: datetime) -> str:
    """The box line for the Guardian's answer: "Added to Google Tasks: Call Vikram · due
    Fri 17:00 · booked Thu 16:30–17:00 in Google Calendar" (or "· no calendar block
    yet"), then what didn't happen (not in Google Tasks) and the Guardian's note."""
    title = short_title(reply.get("title") or "", 70)
    where = " to Google Tasks" if reply.get("google_task") is True else ""
    bits = [f"Added{where}: {title}"]
    due = reply.get("due")
    if due:
        dt = _hm_of(due) if "T" in str(due) else None
        if dt:
            bits.append(f"due {_day_label(dt.date(), now.date())} {dt:%H:%M}")
        else:
            try:
                bits.append(f"due {_day_label(date.fromisoformat(str(due)[:10]), now.date())}")
            except ValueError:
                pass
    slot = reply.get("slot") or {}
    s, e = _hm_of(slot.get("start")), _hm_of(slot.get("end"))
    if s and e:
        cal = {"google": " in Google Calendar", "outlook": " in Outlook"}.get(
            reply.get("calendar") or "", "")
        bits.append(f"booked {_day_label(s.date(), now.date())} {s:%H:%M}–{e:%H:%M}{cal}")
    else:
        bits.append("no calendar block yet")
    lines = [" · ".join(bits) + "."]
    if reply.get("google_task") is False:
        lines.append("It's in the Guardian's list, but not in Google Tasks yet.")
    note = re.sub(r"\s+", " ", str(reply.get("note") or "")).strip()
    if note:
        lines.append(note if note.endswith((".", "!", "?")) else note + ".")
    return "\n".join(lines)


def add_task(title: str, when: str = "", minutes: int | None = None,
             priority: str = "", notes: str = "", now: datetime | None = None) -> str:
    """Send one task to the Guardian; the box text back. Never pretends: no answer from
    the Guardian = says it wasn't added."""
    if not _on:
        return OFF
    now = now or datetime.now().astimezone()
    title = re.sub(r"\s+", " ", str(title or "")).strip().rstrip(".")
    if not title:
        return "What's the task?"
    due, label, understood = resolve_when(when, now)
    pr = str(priority or "").upper().strip()
    body = {"title": title, "due": due, "notes": (notes or "").strip() or None,
            "minutes": int(minutes) if minutes else None,
            "priority": pr if pr in ("P1", "P2", "P3") else None, "via": "jarvis"}
    try:
        reply = _post_task(body)
    except Exception as e:
        log.info("guardian: adding %r failed (%s)", title, e)
        return NO_GUARDIAN
    if not reply.get("ok"):
        err = str(reply.get("error") or "it said no")
        log.info("guardian: refused %r: %s", title, err)
        return f"The Guardian didn't add it: {err}."
    text = added_text(dict(reply, title=reply.get("title") or title,
                           due=reply.get("due", due)), now)
    if when and not understood:
        text += f"\nI couldn't read \"{when.strip()}\" as a time, so it has no due date."
    return text


def add_plan(title: str, when: str = "", minutes: int | None = None, priority: str = "",
             notes: str = "", confirm: bool = True, allowed: bool = True):
    """A tools.Plan for add_task. confirm: ask "allowed, allowed" first (rule 6, a write
    to his account). allowed: False after an unsure wake (maybe talk): nothing added."""
    from .tools import Confirm, Plan
    title_c = re.sub(r"\s+", " ", str(title or "")).strip().rstrip(".")
    title_c = title_c[:1].upper() + title_c[1:]          # Claude wrote "call Vikram"
    if not allowed:
        return Plan(f"Task  ·  {short_title(title_c)}", lambda: (
            "I wasn't sure I heard 'Hey Jarvis', so I didn't add a task. Say it again."))
    if not title_c:
        from .tools import Question
        return Plan("Task", lambda: Question("What's the task?"))

    def send() -> str:
        return add_task(title_c, when, minutes, priority, notes)
    if not confirm or not _on:
        return Plan(f"Task  ·  {short_title(title_c)}", send)
    due, label, _ = resolve_when(when, datetime.now().astimezone())
    q = f"Add \"{short_title(title_c, 70)}\" to your tasks" + (f", due {label}" if label else "") + "?"
    if re.search(r"\b(?:every|each|daily|weekly|monthly|har|roz(?:ana)?)\b", f"{title} {when}", re.I):
        q += " It's one task: it won't come back by itself."
    return Plan(f"Task  ·  {short_title(title_c)}", lambda: Confirm(q, send, kind="task"))


# ---- which words ask for it ------------------------------------------------------------

def kind_of(text: str) -> str:
    """next / today / log for words already known to ask the Guardian."""
    low = (text or "").lower()
    if "guardian" in low and re.search(r"\b(?:did|done|doing|been|handled?|log|activity|"
                                       r"report|sent|send|up to|summary|update|status)\b",
                                       low):
        return "log"
    if re.search(r"\bnext\b|\bshould i\b|\b(?:ab|abhi|aage) kya\b", low):
        return "next"
    return "today"


_NOT_OURS = re.compile(r"\b(?:open|launch|play|watch|video|song|music|episode|track|netflix|"
                       r"youtube|spotify|search|google|email|mail|whatsapp|weather|movie|"
                       r"show|series|game|news)\b")
_ASKING = re.compile(r"\b(?:what|what's|whats|which|how many|how much|anything|do i have|"
                     r"is there|are there|tell me|kya|kitne|kitna)\b")
_MY_WORK = re.compile(r"\b(?:on my (?:list|to-?do list|task list)|my (?:tasks?|to-?dos?|"
                      r"to-?do list|task list|plate|deadlines?|"
                      r"focus blocks?|next (?:block|task))|on my plate|(?:tasks?|to-?dos?|"
                      r"deadlines?) (?:are |is |kitne |kitna |abhi )?(?:due|pending|overdue|"
                      r"left|open|baaki)|"
                      r"(?:due|overdue|pending) (?:tasks?|today))\b")


_LEAD = r"^(?:(?:hey |ok |okay )?jarvis[,.]? )?(?:please |can you |could you |will you |go |just )*"
_ADD_FORMS = [
    re.compile(_LEAD + r"(?:add|create|make|set up|setup|put in|put|note down|jot down)"
               r"(?: me)?(?: a| an| one| the)? (?:new |quick )?(?:task|to-?do|reminder)"
               r"(?: for me)?(?:,| to| for| called| saying| that says| that|:)* (?P<rest>.+)$",
               re.I),
    re.compile(_LEAD + r"remind me (?:to |about |that )?(?P<rest>.+)$", re.I),
    re.compile(_LEAD + r"(?:add|put|note|jot down|write) (?P<rest>.+?) (?:to|on|in|into) "
               r"(?:my |the )?(?:tasks?|task list|to-?do list|to-?dos|to do list|"
               r"google tasks)(?P<tail>.*)$", re.I),
]
_WHEN_START = re.compile(
    r"\b(?:today|tonight|tomorrow|tmrw|day after tomorrow|next week|this weekend|weekend|"
    r"end of (?:the )?(?:day|week)|eod|(?:on |by |before |this |next |coming )?(?:monday|"
    r"tuesday|wednesday|thursday|friday|saturday|sunday)|(?:on |by |before )(?:the )?\d|"
    r"(?:on |by |before )(?:" + "|".join(_MONTHS + list(_MON)) + r") \d|"
    r"by |before |at \d|around \d|in (?:\d|a |an |half|one|two|three|a couple|a few)|"
    r"in (?:four|five|six|seven|eight|nine|ten|eleven|twelve|fifteen|twenty|thirty|forty)"
    r"(?: five)? (?:minutes?|hours?|days?|weeks?)|"
    r"\d{1,2}(?:st|nd|rd|th)\b|\d{1,2}(?::\d\d)? ?(?:am|pm|a\.m|p\.m)|kal\b|parso\b|"
    r"this (?:morning|afternoon|evening))", re.I)


def adds(text: str) -> dict | None:
    """add_task args ({"title", "when"}) when the words clearly ask to add a task, else
    None. For the brain's after-check only (Claude normally picks add_task itself)."""
    t = re.sub(r"\s+", " ", (text or "").strip()).rstrip(".!?")
    for rx in _ADD_FORMS:
        m = rx.match(t)
        if not m:
            continue
        rest = m.group("rest").strip(" ,.")
        tail = (m.groupdict().get("tail") or "").strip(" ,.")
        w = _WHEN_START.search(rest)
        title, when = (rest[:w.start()], rest[w.start():]) if w and w.start() > 0 else (rest, "")
        when = " ".join(x for x in (when, tail) if x).strip(" ,.")
        title = re.sub(r"^(?:to|that|about|i need to|i have to|i've got to)\s+", "", title.strip(" ,."),
                       flags=re.I)
        if len(re.findall(r"[^\W\d_]{2,}", title)) == 0:
            return None
        return {"title": title[:1].upper() + title[1:], "when": when}
    return None


_ADDING = re.compile(r"\b(?:add|create|remind me|put|note down|jot|set up a task|make a "
                     r"task|new task)\b", re.I)


def asks(text: str) -> str | None:
    """The kind when the words ask the Guardian (for the brain's after-check), else None.
    Narrow on purpose: it overrides Claude's choice, so a request that opens or plays
    something, adds a task, or talks about another app, is never taken."""
    low = (text or "").lower()
    if _ADDING.search(low):
        return None
    if "guardian" in low:
        if re.search(r"\b(?:what|how|tell|give|check|status|report|did|anything|any|log|"
                     r"update|summary|kya)\b", low) and not re.search(r"\b(?:open|launch|"
                                                                     r"start|restart|stop|close)\b", low):
            return kind_of(low)
        return None
    if _ASKING.search(low) and _MY_WORK.search(low) and not _NOT_OURS.search(low):
        return kind_of(low)
    return None
