"""Daily use counts for the person who sent the invite: how much each installed app was used, per day. Numbers only.

Friend mode only, never in a trial or an open copy. Sent by the hourly check ("python -m suite check"), after the
signed check said this PC is active, to the same invite service, as a separate request ("usage"): the kill switch
never waits on it, and a failed send changes nothing. Off with "python -m suite usage off" (data/install.json
"usage_share": false); "python -m suite usage status" prints exactly what would be sent.

What one row holds: the part ("jarvis", "second-brain" or "agents"), the day (YYYY-MM-DD, this PC's own date) and
whole numbers. Never a command's words, a card's text, a title, a file name, a window or a path. The counts are
read, read-only, from each app's own files:

  jarvis        data/command_log.jsonl (and its rotated .1 copy): commands (a row that is not Jarvis's own pause on
                a wake), done (outcome "done ..." or "answered ..."), failed ("failed ..." or "error ..."), ignored
  second-brain  data/journal.jsonl: looks, cards shown, saved (articles filed, not "read before"), used (a card he
                implemented or copied, minus undone)
  agents        _shared/ledger/events.jsonl next to the agent folders: events (not health or restart lines), pings,
                acks

An app with no such file sends nothing. Relay is a separate download with its own daily counts, so it is not here.
"""
from __future__ import annotations

import datetime as dt
import hashlib
import json
from pathlib import Path

from . import signing
from .friend import _epoch
from .layout import read_json, write_json

DAYS = 14                      # today and the 13 days before it
FLAG = "usage_share"           # data/install.json: False = off; missing = on (friend copies, see the notice)
SENT_FILE = "usage_sent.json"  # what was sent last (a hash of the rows and the time): an unchanged hour sends nothing
RESEND_S = 24 * 3600           # an unchanged set is sent again after a day, in case the service lost it
TIMEOUT_S = 10
MAX_READ = 16 << 20            # bytes read from the end of one file, at most
MAX_COUNT = 100_000
MAX_REPLY = 4096

JARVIS, SECOND_BRAIN, AGENTS = "jarvis", "second-brain", "agents"
FIELDS = {
    JARVIS: ("commands", "done", "failed", "ignored"),
    SECOND_BRAIN: ("looks", "cards", "saved", "used"),
    AGENTS: ("events", "pings", "acks"),
}
LEDGER = Path("_shared") / "ledger" / "events.jsonl"
NOT_COUNTED = ("health", "restart")     # the agents' own upkeep lines, not use


# ---- reading the apps' files, newest first
def _lines_backwards(path: Path, budget: int):
    """The file's lines from the last to the first, at most budget bytes read. Yields (line, more_left)."""
    try:
        f = open(path, "rb")
    except OSError:
        return
    with f:
        try:
            pos = f.seek(0, 2)
        except OSError:
            return
        stop = max(0, pos - budget)
        rest = b""
        while pos > stop:
            step = min(64 * 1024, pos - stop)
            pos -= step
            f.seek(pos)
            chunk = f.read(step) + rest
            lines = chunk.split(b"\n")
            rest = lines.pop(0)          # may be cut: kept for the next, earlier chunk
            for raw in reversed(lines):
                if raw.strip():
                    yield raw, True
        if rest.strip() and stop == 0:   # the first line of the file, whole
            yield rest, False


def _rows(path: Path, first_day: str, budget: int = MAX_READ):
    """JSON objects from a log that grows at the end, newest first, until a line older than first_day.
    Returns (objects, reached_the_start): reached_the_start means the older, rotated copy may hold more."""
    out, reached = [], True
    for raw, _ in _lines_backwards(path, budget):
        try:
            row = json.loads(raw)
        except ValueError:
            continue
        if not isinstance(row, dict):
            continue
        day = _day_of(row)
        if day is None:
            continue
        if day < first_day:
            reached = False
            break
        out.append((day, row))
    return out, reached


def _day_of(row: dict) -> str | None:
    """The row's date, YYYY-MM-DD: "t" ("2026-12-13 09:15:02", Jarvis and Second Brain) or "ts" (the ledger, ISO)."""
    for key in ("t", "ts"):
        value = row.get(key)
        if isinstance(value, str) and len(value) >= 10:
            day = value[:10]
            try:
                dt.date.fromisoformat(day)
            except ValueError:
                return None
            return day
    return None


def _text(row: dict, key: str) -> str:
    value = row.get(key)
    return value.strip().lower() if isinstance(value, str) else ""


def jarvis_counts(folder: Path, first_day: str) -> dict:
    log = folder / "data" / "command_log.jsonl"
    rows, reached = _rows(log, first_day)
    if reached and log.with_name(log.name + ".1").exists():
        older, _ = _rows(log.with_name(log.name + ".1"), first_day)
        rows += older
    days: dict = {}
    for day, row in rows:
        if _text(row, "source") == "wake":        # Jarvis's own pause and resume on a wake, not a command
            continue
        c = days.setdefault(day, dict.fromkeys(FIELDS[JARVIS], 0))
        c["commands"] += 1
        outcome = _text(row, "outcome")
        if outcome.startswith(("done", "answered")):
            c["done"] += 1
        elif outcome.startswith(("failed", "error")):
            c["failed"] += 1
        elif outcome.startswith("ignored"):
            c["ignored"] += 1
    return days


def second_brain_counts(folder: Path, first_day: str) -> dict:
    rows, _ = _rows(folder / "data" / "journal.jsonl", first_day)
    days: dict = {}
    for day, row in rows:
        kind = _text(row, "type")
        c = days.setdefault(day, dict.fromkeys(FIELDS[SECOND_BRAIN], 0))
        if kind == "look":
            c["looks"] += 1
        elif kind == "card":
            c["cards"] += 1
        elif kind == "saved" and not row.get("reread"):
            c["saved"] += 1
        elif kind == "action" and _text(row, "verdict") in ("implemented", "copied"):
            c["used"] += 1
        elif kind == "action" and _text(row, "verdict") == "undone":
            c["used"] -= 1
    for c in days.values():
        c["used"] = max(0, c["used"])
    return days


def agents_counts(ledger: Path, first_day: str) -> dict:
    rows, _ = _rows(ledger, first_day)
    days: dict = {}
    for day, row in rows:
        kind = _text(row, "kind")
        if kind in NOT_COUNTED:
            continue
        c = days.setdefault(day, dict.fromkeys(FIELDS[AGENTS], 0))
        c["events"] += 1
        if kind == "ping":
            c["pings"] += 1
        elif kind == "ack":
            c["acks"] += 1
    return days


# ---- what is sent
def today(now: float) -> dt.date:
    return dt.datetime.fromtimestamp(now).date()


def window(now: float, since: float | None = None) -> tuple[str, str]:
    """(first day, last day) of the counts: the last DAYS days, never a day before the activation."""
    last = today(now)
    first = last - dt.timedelta(days=DAYS - 1)
    if since is not None:
        first = max(first, today(since))
    return first.isoformat(), last.isoformat()


def ledger_for(parts) -> Path | None:
    """The agents' shared ledger: _shared/ledger/events.jsonl in the folder that holds the agent parts."""
    for p in parts:
        path = Path(p.folder).parent / LEDGER
        if p.id not in (JARVIS, SECOND_BRAIN) and path.is_file():
            return path
    return None


def collect(ctx, since: float | None = None) -> list:
    """The rows to send: one per part and day that has any count, oldest day first. Numbers only."""
    first, last = window(ctx.world.now(), since)
    parts = ctx.selected()
    found: dict = {}
    for p in parts:
        if p.id == JARVIS:
            found[JARVIS] = jarvis_counts(Path(p.folder), first)
        elif p.id == SECOND_BRAIN:
            found[SECOND_BRAIN] = second_brain_counts(Path(p.folder), first)
    ledger = ledger_for(parts)
    if ledger is not None:
        found[AGENTS] = agents_counts(ledger, first)
    rows = []
    for part in (JARVIS, SECOND_BRAIN, AGENTS):
        for day, counts in sorted(found.get(part, {}).items()):
            if not first <= day <= last:
                continue
            clean = {k: min(MAX_COUNT, max(0, int(counts[k]))) for k in FIELDS[part]}
            if any(clean.values()):
                rows.append({"part": part, "date": day, **clean})
    return rows


def switched_on(ctx) -> bool:
    return ctx.state.read().get(FLAG) is not False


def why_not(ctx) -> str | None:
    """None when counts may be sent from this copy, else the reason in plain words."""
    if ctx.mode != "friend":
        return "This copy of Nova has no invite, so it sends no use counts."
    if ctx.trial:
        return "A trial install sends no use counts."
    if not switched_on(ctx):
        return "Sending daily use counts is switched off."
    return None


def _digest(rows: list) -> str:
    return hashlib.sha256(json.dumps(rows, sort_keys=True, separators=(",", ":")).encode("utf-8")).hexdigest()


def send(ctx) -> str:
    """Send the counts once, if allowed and changed. Returns what happened, one word: off, nothing, same, sent, failed.
    Never raises: the hourly check must go on whatever happens here."""
    try:
        if why_not(ctx) is not None:
            return "off"
        token = ctx.access.token()
        if token is None:
            return "off"
        rows = collect(ctx, _epoch(token.get("at")))
        if not rows:
            return "nothing"
        now = ctx.world.now()
        digest = _digest(rows)
        sent_path = ctx.layout.data / SENT_FILE
        sent = read_json(sent_path)
        if (isinstance(sent, dict) and sent.get("digest") == digest and isinstance(sent.get("at"), (int, float))
                and 0 <= now - sent["at"] < RESEND_S):
            return "same"
        body = {"invite": token["invite"], "pc": token["pc"], "days": rows}
        reply = ctx.world.http("POST", signing.route(ctx.access.policy, "usage"),
                               json.dumps(body, separators=(",", ":")).encode("utf-8"),
                               {"Content-Type": "application/json", "User-Agent": "Suite-Usage/1"},
                               timeout=TIMEOUT_S, max_bytes=MAX_REPLY)
        if reply.status != 200:
            return "failed"
        write_json(sent_path, {"digest": digest, "at": now, "rows": len(rows)})
        return "sent"
    except Exception:          # no network, a busy file, an old service: the next hour tries again
        return "failed"


def set_switch(ctx, on: bool) -> None:
    ctx.state.set_flag(FLAG, bool(on))


PLAIN = {
    JARVIS: ("Jarvis", {"commands": "commands", "done": "done", "failed": "failed", "ignored": "ignored"}),
    SECOND_BRAIN: ("Second Brain", {"looks": "looks at a page", "cards": "cards shown", "saved": "pages saved",
                                    "used": "cards used"}),
    AGENTS: ("Your other apps", {"events": "things noted", "pings": "messages to you", "acks": "answered by you"}),
}


def plain_words(ctx) -> str:
    """The same numbers for the Nova window: one line per day, newest first."""
    if ctx.mode != "friend" or ctx.trial:
        return why_not(ctx)
    token = ctx.access.token()
    days: dict = {}
    for r in collect(ctx, _epoch(token.get("at")) if token else None):
        name, words = PLAIN[r["part"]]
        days.setdefault(r["date"], []).append(name + ": " + ", ".join(f"{r[k]} {words[k]}" for k in FIELDS[r["part"]]))
    if why_not(ctx) is None:
        head = "These numbers go to the person who invited you:"
    else:
        head = why_not(ctx) + " Nothing below is sent:"
    if not days:
        return head.rstrip(":") + ".\n\nNothing counted in the last 14 days."
    return head + "\n\n" + "\n".join(
        f"{dt.date.fromisoformat(d).strftime('%d %b')}   {';  '.join(days[d])}" for d in sorted(days, reverse=True))


def status_lines(ctx) -> list:
    """Plain lines for "python -m suite usage status": the switch and every number that would be sent."""
    lines = []
    reason = why_not(ctx)
    lines.append(reason or "Sending daily use counts is on. These numbers go to the person who invited you, about "
                           "once an hour when they change:")
    if reason is not None and ctx.mode == "friend" and not ctx.trial:
        lines.append("Turn it on again with: python -m suite usage on")
    if reason is None or (ctx.mode == "friend" and not ctx.trial):
        token = ctx.access.token()
        rows = collect(ctx, _epoch(token.get("at")) if token else None)
        if not rows:
            lines.append("Nothing counted in the last 14 days.")
        for r in rows:
            nums = ", ".join(f"{k} {r[k]}" for k in FIELDS[r["part"]])
            lines.append(f"{r['date']}  {r['part']}: {nums}")
        if reason is None:
            lines.append("Turn it off with: python -m suite usage off")
    return lines
