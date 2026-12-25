"""How much Claude API credit is left, estimated, and the warning when it runs low.

Design note: "give me a text warning when only $2 or $3 remains in my Claude
API so that I can refill it ... it sees that a very small amount of Claude is left, and it
can just tell me so I can refill it."

Anthropic's API has no endpoint for the prepaid balance (the Admin API only has cost
reports, hours late). So Jarvis keeps its own count: the owner says the balance once, as
shown at platform.claude.com > Billing ("Hey Jarvis, my Claude credit is 87 dollars", the
`credit` action), and every Claude call Jarvis makes (brain, eyes, the bench script: same
key, same money) is taken off at that model's prices (jarvis.spend's table: Sonnet as
Sonnet, Haiku as Haiku) from the tokens the API reports. Spending from anywhere else with
the same key isn't seen, so it's an estimate; saying the balance again resets it.
When Claude refuses for lack of credit (2026-11-18), Claude is paused (jarvis.spend):
the local model answers, one box line and one silent notification say so, and "resume
Claude" (or saying the new balance) turns it back on.
"""
from __future__ import annotations

import datetime
import json
import logging
import threading
import time

from . import spend
from .config import DATA_DIR

log = logging.getLogger("jarvis")
FILE = DATA_DIR / "claude_credit.json"
WARN_AT = 3.0               # dollars: warn at or below this
WARN_EVERY_S = 3 * 3600     # not on every command: again after 3 h, or below the next dollar
DEFAULT_MODEL = "claude-haiku-5-5"
# Prices: spend.CLAUDE_PRICES, the one table (review 2026-11-18).
REFILL = "platform.claude.com > Billing"
_lock = threading.Lock()
# The numbers in the file. A wrong one (hand-edited, half-written, a future format) must
# never raise: charge() runs inside every Claude call, and an exception there threw the
# answer away for the local one's and kept Claude off all session (stress test
# 2026-11-18). A bad balance or spend = balance unknown; a bad note time = no note yet.
_NUMBERS = ("balance", "spent", "warned_at", "warned_step", "empty_at", "empty_warned", "ends_said")
_warned_bad = False


def _num(v) -> bool:
    return isinstance(v, (int, float)) and not isinstance(v, bool) and v == v \
        and abs(v) != float("inf")


def _load() -> dict:
    global _warned_bad
    try:
        d = json.loads(FILE.read_text(encoding="utf-8"))
    except Exception:
        return {}
    if not isinstance(d, dict):
        d = {"_bad": True}
    bad = [k for k in _NUMBERS if k in d and not _num(d[k])]
    if bad or d.get("_bad"):
        if not _warned_bad:
            _warned_bad = True
            log.warning("credit: %s has wrong values (%s); treating the balance as unknown "
                        "until it's said again", FILE.name, ", ".join(bad) or "not a dict")
        if {"balance", "spent"} & set(bad) or d.get("_bad"):
            return {}
        for k in bad:
            d.pop(k, None)
    return d


def _save(d: dict) -> None:
    try:
        FILE.write_text(json.dumps(d), encoding="utf-8")
    except Exception:
        log.debug("couldn't save the credit count", exc_info=True)


def cost(usage, model: str | None = None) -> float:
    """Dollars for one API response's `usage` on `model` (default Haiku 5.5)."""
    return spend.claude_cost(spend.claude_units(usage), model or DEFAULT_MODEL)


def charge(usage, model: str | None = None, purpose: str = "claude",
           command: str | None = None) -> None:
    """One Claude call: a line in the spend ledger (jarvis.spend) and off the credit
    count (no-op until a balance was set). model: the id that answered, so Sonnet is
    priced as Sonnet; purpose: brain / eyes / screen task. Never raises: it runs inside
    every Claude call (see _NUMBERS)."""
    try:
        c = spend.record_claude(usage, model or DEFAULT_MODEL, purpose, command)
        with _lock:
            d = _load()
            if "balance" not in d:
                return
            d["spent"] = d.get("spent", 0.0) + c
            _save(d)
    except Exception:
        log.warning("credit: couldn't count a Claude call", exc_info=True)


def set_balance(usd: float) -> float:
    """The balance as the console shows it now; the count starts again from here."""
    with _lock:
        d = {"balance": round(float(usd), 2), "spent": 0.0,
             "set_at": time.strftime("%Y-%m-%d %H:%M")}
        _save(d)
    log.info("credit: balance set to $%.2f", usd)
    if d["balance"] > 0:
        # A new balance means he topped up: Claude is back on if it was paused.
        spend.resume("anthropic", by="balance said")
    return d["balance"]


def remaining() -> float | None:
    d = _load()
    if "balance" not in d:
        return None
    return d["balance"] - d.get("spent", 0.0)


_last_reason = "credit balance too low"


def out_of_credit(error: Exception) -> bool:
    """Is this Claude error out of credit: "your credit balance is too low", a 402
    billing_error, or the console's spend limit reached? Not a timeout, 429 or 5xx."""
    global _last_reason
    why = spend.anthropic_billing(error)
    if why:
        _last_reason = why
    return why is not None


def mark_empty(reason: str | None = None) -> None:
    """Claude refused for credit: noted here, and Claude paused (jarvis.spend: the local
    model answers, the eyes and screen tasks don't call it, he's told once)."""
    with _lock:
        d = _load()
        d["empty_at"] = time.time()
        _save(d)
    spend.pause("anthropic", reason or _last_reason)


def warning(now: float | None = None) -> str | None:
    """A line for the box when an API ran out or Claude credit is low (note())."""
    return note(now)[0]


def note(now: float | None = None) -> tuple[str | None, bool]:
    """(a line for the box, whether it says a paid API ran out). A paid API that ran out
    (jarvis.spend) comes first: said when it pauses, then every few hours while it stays
    paused. Else low Claude credit: at most every 3 h (sooner below the next whole
    dollar), else that it ends within 7 days: once a day. (None, False) otherwise. Records that it warned."""
    now = time.time() if now is None else now
    notes = spend.take_notices(now)
    if notes:
        return " ".join(notes), True
    return _low(now) or _ends(now), False


def _low(now: float) -> str | None:
    with _lock:
        d = _load()
        if "balance" not in d:
            return None
        left = d["balance"] - d.get("spent", 0.0)
        if left > WARN_AT:
            return None
        step = int(max(left, 0.0))                 # 2 = between $2 and $3
        if now - d.get("warned_at", 0) < WARN_EVERY_S and step >= d.get("warned_step", 99):
            return None
        d["warned_at"], d["warned_step"] = now, step
        _save(d)
    return f"About ${max(left, 0.0):.2f} of Claude credit left. Top up at {REFILL}."


def _ends(now: float) -> str | None:
    """The credit has a last day (config [spend] credit_ends): one line a day while under 7 days are left."""
    today = datetime.date.fromtimestamp(now)
    try:
        end = datetime.date.fromisoformat(spend.credit_ends)
    except ValueError:
        return None                                # none set, or not a date
    left = (end - today).days
    with _lock:
        d = _load()
        if not 0 <= left < 7 or d.get("ends_said") == today.toordinal():
            return None
        _save({**d, "ends_said": today.toordinal()})
    when = "today" if left == 0 else "tomorrow" if left == 1 else f"in {left} days, on {end.day} {end:%B}"
    return f"The Claude credit ends {when}. Top up at {REFILL}."


def clear_empty() -> None:
    """Claude answered again: credit is back."""
    with _lock:
        d = _load()
        if d.pop("empty_at", None) is not None:
            d.pop("empty_warned", None)
            _save(d)
    if spend.paused("anthropic"):
        spend.resume("anthropic", by="Claude answered")
