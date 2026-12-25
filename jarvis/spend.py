"""What Jarvis's paid APIs cost, and a pause for an API that ran out of credit.

Design note: "for all these APIs, I get a notification when it ends. It will
stop using it and use the other free model, my local model. It gives me a notification
that XYZ API has finished, and then I can go and refill it and ask it to continue ...
give me a tracker so I can ... ask it to track and tell me how much we have spent so far
in the last whatever number of days or last whatever number of commands on each API."

- The ledger: every paid call is one JSON line in data/spend.jsonl (time, api, model,
  units, cost in USD at the prices below, purpose, the command it belonged to). Over
  20 MB it becomes spend.jsonl.1 (like the other logs); reports read both.
- Prices: ONE table below (PRICES_CHECKED says when and where each was read).
- Out of credit: `pause(api)` marks the API "paused: out of credit" in
  data/spend_state.json (kept across restarts). While paused Jarvis doesn't call it and
  uses the free local path (Claude brain -> the local Qwen model; the eyes and screen
  tasks say they need Claude; Scribe -> Whisper as the main hearing). The Jarvis box says
  so after the next command and stays up ~12 s, then again at most every REMIND_S while
  it stays paused (design note: in the box, NOT a Windows notification: he
  has those turned off for good). "Resume Claude" / "turn ElevenLabs back on"
  (commands.py) clears it; if
  the next call fails for credit again, it pauses again. Timeouts, 429 and 5xx are not
  out of credit.
- Off until the app turns it on (`enable()`, at a real start): tests and scripts that
  fake Claude or ElevenLabs never write data/, and a pause in one test can't leak into
  another. Reading (`report`) works on the files at any time.
"""
from __future__ import annotations

import json
import math
import logging
import re
import threading
import time
from pathlib import Path

from .config import DATA_DIR

log = logging.getLogger("jarvis")

LEDGER = DATA_DIR / "spend.jsonl"
STATE = DATA_DIR / "spend_state.json"
COMMAND_LOG = DATA_DIR / "command_log.jsonl"
MAX_BYTES = 20 * 1024 * 1024
USD_TO_INR = 88.0            # approximate; [spend] usd_to_inr in config.toml changes it
DEFAULT_DAYS = 7

# ---- prices ---------------------------------------------------------------------------

PRICES_CHECKED = "2026-11-18"
# Claude, dollars per million tokens. Source: Anthropic's reference in the claude-api
# skill (shared/models.md and shared/model-migration.md), read 2026-11-18.
# - Haiku 5.5: $0.10 / $0.50 when the prompt (input + cache read + cache write) is 100K
#   tokens or fewer, $0.50 / $2.50 above; cache reads 0.1x the input rate, 5-minute
#   cache writes 1.25x, 1-hour writes 2x.
# - Sonnet 5.6 and 5.5: $2 / $10, cache reads $0.10, 5-minute cache writes $2.50,
#   1-hour $4.
# - Opus 5.6 and 5.5 (not used by Jarvis; here so a switch is priced right): $4 / $20,
#   cache reads $0.20, 5-minute writes $5, 1-hour $8.
# The 5.6 rows were read 2026-12-21; the 5.5 rows stay for older ledger lines.
CLAUDE_PRICES: dict[str, dict] = {
    "claude-haiku-5-5": {
        "in": 0.10, "out": 0.50, "cache_read": 0.01, "cache_write": 0.125,
        "cache_write_1h": 0.20,
        "long": {"in": 0.50, "out": 2.50, "cache_read": 0.05, "cache_write": 0.625,
                 "cache_write_1h": 1.00}},
    "claude-sonnet-5-6": {"in": 2.00, "out": 10.00, "cache_read": 0.10, "cache_write": 2.50,
                          "cache_write_1h": 4.00},
    "claude-sonnet-5-5": {"in": 2.00, "out": 10.00, "cache_read": 0.10, "cache_write": 2.50,
                          "cache_write_1h": 4.00},
    "claude-opus-5-6": {"in": 4.00, "out": 20.00, "cache_read": 0.20, "cache_write": 5.00,
                        "cache_write_1h": 8.00},
    "claude-opus-5-5": {"in": 4.00, "out": 20.00, "cache_read": 0.20, "cache_write": 5.00,
                        "cache_write_1h": 8.00},
}
LONG_PROMPT = 100_000        # Haiku 5.5's second rate card starts above this
# ElevenLabs Scribe (batch speech to text), dollars per hour of audio. Source:
# elevenlabs.io/pricing/api, read 2026-11-18: Scribe v3 and v2 $0.20 an hour on every
# plan, keyterm prompting +$0.05 an hour (the API reference says "+20%", i.e. $0.04;
# the pricing page's higher figure is used). More than 100 keyterms: at least 20 s
# billed per request (API reference; Jarvis sends at most 50). The free plan includes
# 4 h 30 min of batch transcription a month (the pricing page's first row; billed in
# dollars, "per audio minute").
# Realtime (Scribe v3 Live / v2 Realtime, the main hearing since 2026-11-18 ~01:45), same
# page: $0.22 an hour, keyterms +$0.08 an hour ($0.30 an hour with keyterms); the free
# plan's credit covers 2 h 30 min of realtime a month (or the 4 h 30 min of batch: one
# pool, so the report counts each against its own figure).
SCRIBE_PRICES = {"scribe_v3": 0.20, "scribe_v2": 0.20,
                 "scribe_v3_live": 0.22, "scribe_v2_realtime": 0.22}
SCRIBE_KEYTERMS_PER_H = 0.05
SCRIBE_LIVE_KEYTERMS_PER_H = 0.08
SCRIBE_LIVE_MODELS = {"scribe_v3_live", "scribe_v2_realtime"}
SCRIBE_FREE_MIN = 270
SCRIBE_LIVE_FREE_MIN = 150

NAMES = {"anthropic": "Claude", "elevenlabs": "ElevenLabs", "openai": "OpenAI"}
INSTEAD = {"anthropic": "I'm using the local model now",
           "elevenlabs": "I'm hearing you with Whisper (local) now",
           "openai": "I'm using the local path now"}
SAY = {"anthropic": "resume Claude", "elevenlabs": "resume ElevenLabs",
       "openai": "resume OpenAI"}

_lock = threading.Lock()
_enabled = False
_rate = USD_TO_INR
credit_ends = ""             # the last day of the Claude credit (config [spend]; said by jarvis.credit)
_notify = None               # (api, title, text) -> None; an optional hook (tests). No
                             # Windows notification: he has those off (design note)
REMIND_S = 3 * 3600          # still paused: the box says it again after this long
_state: dict = {}
_state_mtime: float | None = None
_command: str | None = None  # the command being handled (voice log id or log time)
_warned_models: set = set()


# ---- on / off ---------------------------------------------------------------------------

def enable(cfg: dict | None = None, ledger: Path | None = None, state: Path | None = None,
           command_log: Path | None = None, notify=None) -> None:
    """The app, at a real start (and tests, with temp files): record, pause, notify.
    cfg: config.toml's [spend] section (usd_to_inr, credit_ends)."""
    global _enabled, _rate, _notify, LEDGER, STATE, COMMAND_LOG, _state_mtime, credit_ends
    cfg = cfg or {}
    credit_ends = str(cfg.get("credit_ends") or "")
    with _lock:
        if ledger is not None:
            LEDGER = Path(ledger)
        if state is not None:
            STATE = Path(state)
        if command_log is not None:
            COMMAND_LOG = Path(command_log)
        try:
            _rate = float(cfg.get("usd_to_inr", USD_TO_INR))
        except (TypeError, ValueError):
            _rate = USD_TO_INR
        _notify = notify
        _state_mtime = None
        _enabled = True
        _load_state()
        stopped = [NAMES.get(a, a) for a, s in _state.items() if s.get("paused")]
    if stopped:
        log.warning("spend: %s paused (out of credit) until he says resume",
                    " and ".join(stopped))


def disable() -> None:
    """Back to off (tests)."""
    global _enabled, _notify, _command
    with _lock:
        _enabled, _notify, _command = False, None, None
        _state.clear()


def enabled() -> bool:
    return _enabled


def set_command(cid: str | None) -> None:
    """The command being handled (its voice log id, else its command log time): every
    paid call until end_command() belongs to it."""
    global _command
    _command = str(cid) if cid else None


def end_command() -> None:
    global _command
    _command = None


def current_command() -> str | None:
    """The command being handled now, for work that may outlive it (a screen task's
    Claude call answering after a "terminate" is still booked to its own command)."""
    return _command


# ---- prices -----------------------------------------------------------------------------

def _get(obj, name: str) -> int:
    v = obj.get(name, 0) if isinstance(obj, dict) else getattr(obj, name, 0)
    try:
        return int(v or 0)
    except (TypeError, ValueError):
        return 0


def claude_units(usage) -> dict:
    """Tokens from one Messages API `usage`: in (not cached), out, cache_read,
    cache_write (5-minute) and cache_write_1h when the API splits writes by lifetime."""
    u = {"in": _get(usage, "input_tokens"), "out": _get(usage, "output_tokens"),
         "cache_read": _get(usage, "cache_read_input_tokens"),
         "cache_write": _get(usage, "cache_creation_input_tokens")}
    cc = usage.get("cache_creation") if isinstance(usage, dict) else \
        getattr(usage, "cache_creation", None)
    if cc is not None:
        h1 = min(_get(cc, "ephemeral_1h_input_tokens"), u["cache_write"])
        if h1:
            u["cache_write"] -= h1
            u["cache_write_1h"] = h1
    return u


def claude_price(model: str | None) -> tuple[str, dict]:
    """(model priced as, its prices). Unknown ids go by family (haiku / opus / else
    Sonnet), with a warning once."""
    m = str(model or "claude-haiku-5-5").strip().lower()
    if m in CLAUDE_PRICES:
        return m, CLAUDE_PRICES[m]
    for k in CLAUDE_PRICES:
        if m.startswith(k):                      # a dated id: claude-haiku-5-5-2026...
            return k, CLAUDE_PRICES[k]
    k = ("claude-haiku-5-5" if "haiku" in m else "claude-opus-5-6" if "opus" in m
         else "claude-sonnet-5-6")
    if m not in _warned_models:
        _warned_models.add(m)
        log.warning("spend: no price for %r; counting it at %s's prices", model, k)
    return k, CLAUDE_PRICES[k]


def claude_cost(units: dict, model: str | None) -> float:
    """Dollars for one Claude response's tokens (claude_units) on `model`."""
    _, p = claude_price(model)
    prompt = units.get("in", 0) + units.get("cache_read", 0) + units.get("cache_write", 0) \
        + units.get("cache_write_1h", 0)
    if "long" in p and prompt > LONG_PROMPT:
        p = p["long"]
    return sum(units.get(k, 0) * p[k] for k in
               ("in", "out", "cache_read", "cache_write", "cache_write_1h")) / 1e6


def scribe_cost(seconds: float, model: str = "scribe_v3", keyterms: int = 0) -> float:
    """Dollars for one Scribe request (batch) or realtime session of `seconds` of audio."""
    live = str(model) in SCRIBE_LIVE_MODELS
    per_h = SCRIBE_PRICES.get(str(model), SCRIBE_PRICES["scribe_v3"])
    if keyterms:
        per_h += SCRIBE_LIVE_KEYTERMS_PER_H if live else SCRIBE_KEYTERMS_PER_H
        if keyterms > 100 and not live:
            seconds = max(seconds, 20.0)
    return max(0.0, float(seconds)) * per_h / 3600.0


# ---- the ledger -------------------------------------------------------------------------

def record(api: str, model: str, units: dict, usd: float, purpose: str,
           command: str | None = None, now: float | None = None) -> dict | None:
    """One paid call into data/spend.jsonl. No-op while off; never raises (it runs
    inside every paid call)."""
    if not _enabled:
        return None
    try:
        now = time.time() if now is None else now
        line = {"t": time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(now)),
                "ts": round(now, 3), "api": api, "model": model, "purpose": purpose,
                "command": command if command is not None else _command,
                "units": units, "usd": round(float(usd), 8)}
        with _lock:
            from .voicelog import rotate_if_big
            rotate_if_big(LEDGER, MAX_BYTES)
            LEDGER.parent.mkdir(parents=True, exist_ok=True)
            with open(LEDGER, "a", encoding="utf-8") as f:
                f.write(json.dumps(line, ensure_ascii=False) + "\n")
        return line
    except Exception:
        log.warning("spend: couldn't record a %s call", api, exc_info=True)
        return None


def record_claude(usage, model: str | None, purpose: str = "claude",
                  command: str | None = None) -> float:
    """A Claude response's cost (returned even while off) and its ledger line."""
    units = claude_units(usage)
    priced, _ = claude_price(model)
    usd = claude_cost(units, model)
    record("anthropic", str(model or priced), units, usd, purpose, command)
    return usd


def read_ledger(path: Path | None = None) -> list[dict]:
    """Every line of the ledger (the rotated .1 first), bad lines skipped."""
    path = Path(path) if path is not None else LEDGER
    out = []
    for p in (path.with_name(path.name + ".1"), path):
        try:
            with open(p, encoding="utf-8") as f:
                for raw in f:
                    try:
                        d = json.loads(raw)
                    except ValueError:
                        continue
                    if isinstance(d, dict) and isinstance(d.get("ts"), (int, float)) \
                            and isinstance(d.get("usd"), (int, float)) \
                            and math.isfinite(d["usd"]):
                        if "units" in d and not isinstance(d["units"], dict):
                            d["units"] = {}     # a damaged line still counts its dollars
                        out.append(d)
        except FileNotFoundError:
            continue
        except OSError:
            log.debug("spend: couldn't read %s", p, exc_info=True)
    return out


# ---- paused APIs ------------------------------------------------------------------------

def _load_state() -> None:
    """data/spend_state.json into memory, again only when the file changed. A bad file
    is "nothing paused" (and it's said in the log)."""
    global _state_mtime
    try:
        mtime = STATE.stat().st_mtime
    except OSError:
        if _state_mtime is not None:
            _state.clear()
        _state_mtime = None
        return
    if mtime == _state_mtime:
        return
    _state_mtime = mtime
    try:
        d = json.loads(STATE.read_text(encoding="utf-8"))
        if not isinstance(d, dict):
            raise ValueError("not a dict")
        clean = {k: v for k, v in d.items() if isinstance(v, dict)}
    except Exception as e:
        log.warning("spend: %s couldn't be read (%s); nothing counts as paused", STATE.name,
                    e)
        clean = {}
    _state.clear()
    _state.update(clean)


def _save_state() -> None:
    global _state_mtime
    try:
        STATE.parent.mkdir(parents=True, exist_ok=True)
        tmp = STATE.with_name(STATE.name + ".tmp")
        tmp.write_text(json.dumps(_state, indent=1), encoding="utf-8")
        tmp.replace(STATE)
        _state_mtime = STATE.stat().st_mtime
    except Exception:
        log.warning("spend: couldn't save %s", STATE.name, exc_info=True)


def paused(api: str) -> bool:
    """Is this API paused (out of credit)? Always False while off."""
    if not _enabled:
        return False
    with _lock:
        _load_state()
        return bool(_state.get(api, {}).get("paused"))


def pause_info(api: str) -> dict:
    with _lock:
        if _enabled:
            _load_state()
        return dict(_state.get(api, {}))


def resumed_at(api: str) -> float:
    """When he last said "resume <api>" (0 = never): users reset their own backoff."""
    if not _enabled:
        return 0.0
    with _lock:
        _load_state()
        return float(_state.get(api, {}).get("resumed_ts", 0.0) or 0.0)


def notice(api: str, reason: str = "") -> str:
    """The box line for a pause."""
    name = NAMES.get(api, api)
    what = (f"{name}'s spend limit was reached" if "spend limit" in str(reason)
            else f"{name} credit ran out")
    return (f"{what}. {INSTEAD.get(api, 'I am using the local path now')}. "
            f"Top it up, then say '{SAY.get(api, 'resume ' + name)}'.")


def pause(api: str, reason: str = "out of credit", now: float | None = None) -> bool:
    """Mark `api` out of credit: no more calls until resume(). The first time (not
    while already paused): a warning in the log (and the hook, if one was given); the
    box line waits for take_notices(). True if it was newly paused."""
    if not _enabled:
        return False
    now = time.time() if now is None else now
    with _lock:
        _load_state()
        s = _state.get(api, {})
        if s.get("paused"):
            return False
        _state[api] = {"paused": True, "reason": str(reason)[:200],
                       "since": time.strftime("%Y-%m-%d %H:%M", time.localtime(now)),
                       "since_ts": now, "box_shown": False, "box_at": 0.0,
                       "resumed_ts": s.get("resumed_ts", 0.0)}
        _save_state()
        notify = _notify
    name = NAMES.get(api, api)
    log.warning("spend: %s paused: %s. Using the free local path until he says %r",
                name, reason, SAY.get(api, "resume"))
    if notify is not None:
        try:
            notify(api, f"Jarvis: {name} paused", notice(api, reason))
        except Exception:
            log.warning("spend: the notification failed", exc_info=True)
    return True


def resume(api: str, by: str = "voice", now: float | None = None) -> bool:
    """Clear the pause (he topped up). True if it was paused. The next call tries the
    API again; if it fails for credit again, it pauses again."""
    if not _enabled:
        return False
    now = time.time() if now is None else now
    with _lock:
        _load_state()
        was = bool(_state.get(api, {}).get("paused"))
        if was or by == "voice":
            _state[api] = {"paused": False, "resumed_ts": now,
                           "resumed": time.strftime("%Y-%m-%d %H:%M", time.localtime(now))}
            _save_state()
    if was:
        log.info("spend: %s resumed (%s)", NAMES.get(api, api), by)
    return was


def take_notices(now: float | None = None) -> list[str]:
    """Box lines for paused APIs: once when it pauses, then again at most every REMIND_S
    while it stays paused (the box is the only place he sees it). [] while off."""
    if not _enabled:
        return []
    now = time.time() if now is None else now
    out = []
    with _lock:
        _load_state()
        changed = False
        for api, s in _state.items():
            if not s.get("paused"):
                continue
            if s.get("box_shown") and now - float(s.get("box_at", 0.0) or 0.0) < REMIND_S:
                continue
            s["box_shown"], s["box_at"] = True, now
            changed = True
            out.append(notice(api, s.get("reason", "")))
        if changed:
            _save_state()
    return out


# ---- out-of-credit answers --------------------------------------------------------------

_TRANSIENT = {408, 429, 500, 502, 503, 504, 529}
_EL_CODES = {"quota_exceeded", "insufficient_credits", "insufficient_quota",
             "payment_required", "subscription_required", "credits_exhausted",
             "detected_unusual_activity"}
_EL_TEXT = re.compile(r"\bquota\b|insufficient (?:credits?|funds|balance|quota)|"
                      r"payment (?:required|failed|method)|\bbilling\b|"
                      r"subscription (?:required|expired|inactive|is past due)|"
                      r"out of credits?|credits? (?:exhausted|ran out|depleted)|"
                      r"free tier usage disabled", re.I)


def elevenlabs_billing(status: int, body) -> str | None:
    """Why an ElevenLabs answer means "out of credit" (402 payment_required /
    insufficient_credits; 401 quota_exceeded, the older shape; a free tier turned off),
    else None. Timeouts, 429 (rate / concurrency) and 5xx are never it, nor a bad key.
    body: the parsed JSON (or the text)."""
    try:
        status = int(status)
    except (TypeError, ValueError):
        status = 0
    if status in _TRANSIENT or 200 <= status < 300:
        return None
    detail = body.get("detail", body) if isinstance(body, dict) else body
    code, msg = "", ""
    if isinstance(detail, dict):
        code = str(detail.get("code") or detail.get("status") or "").lower()
        msg = str(detail.get("message") or "")
        if detail.get("type") == "payment_required":
            code = code or "payment_required"
    elif detail is not None:
        msg = str(detail)
    if code in ("invalid_api_key", "missing_api_key", "rate_limit_exceeded",
                "concurrent_limit_exceeded", "system_busy"):
        return None
    if status == 402:
        return f"payment required ({code or msg[:80] or 'HTTP 402'})"
    if code in _EL_CODES:
        return code + (f" ({msg[:120]})" if msg else "")
    if _EL_TEXT.search(msg):
        return msg[:160]
    return None


def anthropic_billing(error) -> str | None:
    """Why a Claude error means "out of credit" (402 billing_error; "Your credit balance
    is too low"; the console's monthly spend limit reached), else None. 429, 5xx, 529
    and timeouts never are."""
    status = getattr(error, "status_code", None)
    if status is None:
        status = getattr(getattr(error, "response", None), "status_code", None)
    try:
        status = int(status) if status is not None else None
    except (TypeError, ValueError):
        status = None
    if status in _TRANSIENT:
        return None
    kind = str(getattr(error, "type", "") or "")
    body = getattr(error, "body", None)
    if isinstance(body, dict):
        err = body.get("error", body)
        if isinstance(err, dict):
            kind = kind or str(err.get("type") or "")
    text = str(error).lower()
    if status == 402 or kind == "billing_error" or "billing_error" in text:
        return "billing problem (HTTP 402)"
    if "credit balance" in text and ("too low" in text or "insufficient" in text):
        return "credit balance too low"
    if "specified api usage limits" in text or ("usage limit" in text
                                                and "regain access" in text):
        return "the console's spend limit was reached"
    return None


# ---- the tracker ------------------------------------------------------------------------

def _midnight(now: float, days_back: int = 0) -> float:
    lt = time.localtime(now - days_back * 86400)
    return time.mktime((lt.tm_year, lt.tm_mon, lt.tm_mday, 0, 0, 0, 0, 0, -1))


def _commands_since(n: int, path: Path | None = None) -> float | None:
    """The time of his n-th last command (data/command_log.jsonl), None if none."""
    path = Path(path) if path is not None else COMMAND_LOG
    times: list[float] = []
    for p in (path.with_name(path.name + ".1"), path):
        try:
            with open(p, encoding="utf-8") as f:
                for raw in f:
                    try:
                        t = json.loads(raw).get("t")
                        times.append(time.mktime(time.strptime(t, "%Y-%m-%d %H:%M:%S")))
                    except Exception:
                        continue
        except OSError:
            continue
    if not times:
        return None
    times.sort()
    return times[-min(n, len(times))]


def window(scope: dict, now: float | None = None,
           command_log: Path | None = None) -> tuple[float, float, str]:
    """(start, end, words) for a tracker request: {"days": n} | {"hours": n} |
    {"commands": n} | {"period": today|yesterday|week|month|all}; {} = the last 7 days."""
    now = time.time() if now is None else now
    scope = scope or {}
    if scope.get("commands"):
        n = max(1, int(scope["commands"]))
        start = _commands_since(n, command_log)
        words = f"over your last {n} command{'s' if n != 1 else ''}"
        return (start if start is not None else now), now, words
    if scope.get("hours"):
        n = max(1, int(scope["hours"]))
        return now - n * 3600, now, f"in the last {n} hour{'s' if n != 1 else ''}"
    period = scope.get("period")
    if period == "today":
        return _midnight(now), now, "today"
    if period == "yesterday":
        return _midnight(now, 1), _midnight(now), "yesterday"
    if period == "week":
        lt = time.localtime(now)
        return _midnight(now, lt.tm_wday), now, "this week"
    if period == "month":
        lt = time.localtime(now)
        return _midnight(now, lt.tm_mday - 1), now, "this month"
    if period == "all":
        return 0.0, now, "so far"
    n = max(1, int(scope.get("days") or DEFAULT_DAYS))
    return now - n * 86400, now, f"in the last {n} day{'s' if n != 1 else ''}"


def summarize(scope: dict | None = None, api: str | None = None, now: float | None = None,
              ledger: Path | None = None, command_log: Path | None = None) -> dict:
    """Totals per API for the window: {"words", "start", "end", "first", "apis": {api:
    {"usd", "calls", "units": {...}, "models": {model: usd}, "purposes": {p: usd}}},
    "usd", "el_month_s" (batch seconds this month), "el_month_live_s" (realtime)}."""
    now = time.time() if now is None else now
    start, end, words = window(scope or {}, now, command_log)
    lines = read_ledger(ledger)
    apis: dict = {}
    month0 = window({"period": "month"}, now)[0]
    el_month = el_live = 0.0
    for d in lines:
        ts = d["ts"]
        if d.get("api") == "elevenlabs" and month0 <= ts <= now:
            secs = float((d.get("units") or {}).get("seconds", 0) or 0)
            if str(d.get("model")) in SCRIBE_LIVE_MODELS:
                el_live += secs
            else:
                el_month += secs
        if not (start <= ts < end or (ts == end == now)) or (api and d.get("api") != api):
            continue
        a = apis.setdefault(d.get("api", "?"), {"usd": 0.0, "calls": 0, "units": {},
                                                "models": {}, "purposes": {}})
        a["usd"] += d["usd"]
        a["calls"] += 1
        for k, v in (d.get("units") or {}).items():
            if isinstance(v, (int, float)) and not isinstance(v, bool):
                a["units"][k] = a["units"].get(k, 0) + v
        m = str(d.get("model", "?"))
        a["models"][m] = a["models"].get(m, 0.0) + d["usd"]
        p = str(d.get("purpose", "?"))
        a["purposes"][p] = a["purposes"].get(p, 0.0) + d["usd"]
    return {"words": words, "start": start, "end": end, "apis": apis,
            "first": min((d["ts"] for d in lines), default=None),
            "usd": sum(a["usd"] for a in apis.values()), "el_month_s": el_month,
            "el_month_live_s": el_live, "api": api}


def usd(x: float) -> str:
    if x <= 0:
        return "$0"
    if x < 0.01:
        return f"${x:.4f}"
    if x < 1:
        return f"${x:.3f}"
    return f"${x:.2f}"


def inr(x: float, rate: float | None = None) -> str:
    r = x * (rate or _rate)
    if r <= 0:
        return "Rs 0"
    if r < 1:
        return f"Rs {r:.2f}"
    if r < 10:
        return f"Rs {r:.1f}"
    return f"Rs {r:,.0f}"


def _short_model(m: str) -> str:
    for fam in ("haiku", "sonnet", "opus"):
        if fam in m:
            return fam.capitalize()
    return m


def format_report(s: dict, credit_left: float | None = None,
                  paused_apis: dict | None = None, rate: float | None = None,
                  currency: str = "both") -> str:
    """The text: a total, then one short line per API. currency "inr": rupees only and
    shorter (the box, design note: "it shouldn't tell me in dollars. It should
    just tell me in rupees"); "both": dollars and rupees (scripts/spend_report.py)."""
    rate = rate or _rate
    if currency == "inr":
        return _format_inr(s, credit_left, paused_apis, rate)
    apis = s["apis"]
    want = [s["api"]] if s.get("api") else ["anthropic", "elevenlabs", "openai"]
    since = ""
    if s.get("first") is None:
        since = " (nothing counted yet)"     # no author date for other installs
    elif s["first"] > s["start"] + 60:
        since = f" (counting since {time.strftime('%d %b %H:%M', time.localtime(s['first']))})"
    head_api = f" on {NAMES.get(s['api'], s['api'])}" if s.get("api") else ""
    lines = [f"Spent{head_api} {s['words']}: {usd(s['usd'])}, about {inr(s['usd'], rate)}"
             f"{since}."]
    for a in want:
        if a not in apis and a == "openai":
            continue                              # not used yet: no line
        t = apis.get(a, {"usd": 0.0, "calls": 0, "units": {}, "models": {}})
        name = NAMES.get(a, a)
        line = f"{name}: {usd(t['usd'])} ({inr(t['usd'], rate)}), {t['calls']} call" \
               f"{'s' if t['calls'] != 1 else ''}"
        if a == "anthropic" and len(t.get("models", {})) > 1:
            parts = sorted(t["models"].items(), key=lambda kv: -kv[1])
            line += " (" + ", ".join(f"{_short_model(m)} {usd(v)}" for m, v in parts) + ")"
        if a == "elevenlabs":
            mins, month = t["units"].get("seconds", 0) / 60, s["el_month_s"] / 60
            live = s.get("el_month_live_s", 0.0) / 60
            if live:
                # One credit pool: realtime counts against 150 min, batch against 270.
                used = live / SCRIBE_LIVE_FREE_MIN + month / SCRIBE_FREE_MIN
                line += f", {mins:.1f} min of audio; free tier about {used:.0%} used this " \
                        f"month ({live:.1f} of {SCRIBE_LIVE_FREE_MIN} min realtime"
                line += f", {month:.1f} of {SCRIBE_FREE_MIN} min batch)" if month else ")"
            else:
                line += f", {mins:.1f} min of audio; free tier {month:.1f} of " \
                        f"{SCRIBE_FREE_MIN} min used this month"
        if paused_apis and paused_apis.get(a):
            line += f". PAUSED (out of credit since {paused_apis[a]}): say '{SAY[a]}'"
        lines.append(line + ".")
    if credit_left is not None and (not s.get("api") or s["api"] == "anthropic"):
        lines.append(f"Claude credit left: about {usd(max(credit_left, 0.0))} (my estimate).")
    return "\n".join(lines)


def _format_inr(s: dict, credit_left: float | None, paused_apis: dict | None,
                rate: float) -> str:
    apis = s["apis"]
    want = [s["api"]] if s.get("api") else ["anthropic", "elevenlabs", "openai"]
    since = ""
    if s.get("first") is None:
        since = " (nothing counted yet)"
    elif s["first"] > s["start"] + 60:
        since = f" (counting since {time.strftime('%d %b %H:%M', time.localtime(s['first']))})"
    head_api = f" on {NAMES.get(s['api'], s['api'])}" if s.get("api") else ""
    lines = [f"Spent{head_api} {s['words']}: about {inr(s['usd'], rate)}{since}."]
    for a in want:
        if a not in apis and a == "openai":
            continue
        t = apis.get(a, {"usd": 0.0, "calls": 0, "units": {}, "models": {}})
        line = f"{NAMES.get(a, a)}: {inr(t['usd'], rate)}, {t['calls']} call" \
               f"{'s' if t['calls'] != 1 else ''}"
        if a == "elevenlabs":
            mins = t["units"].get("seconds", 0) / 60
            live, month = s.get("el_month_live_s", 0.0) / 60, s["el_month_s"] / 60
            used = live / SCRIBE_LIVE_FREE_MIN + month / SCRIBE_FREE_MIN
            line += f", {mins:.1f} min of audio (free tier {used:.0%} used this month)"
        if paused_apis and paused_apis.get(a):
            line += f". PAUSED: say '{SAY[a]}'"
        lines.append(line + ".")
    if credit_left is not None and (not s.get("api") or s["api"] == "anthropic"):
        lines.append(f"Claude credit left: about {inr(max(credit_left, 0.0), rate)}.")
    return "\n".join(lines)


def report(scope: dict | None = None, api: str | None = None, now: float | None = None,
           ledger: Path | None = None, command_log: Path | None = None,
           rate: float | None = None, currency: str = "both") -> str:
    """The tracker's answer for the box (and scripts/spend_report.py)."""
    s = summarize(scope, api, now, ledger, command_log)
    left = None
    try:
        from . import credit
        left = credit.remaining()
    except Exception:
        log.debug("spend: no credit estimate", exc_info=True)
    stopped = {}
    for a in NAMES:
        info = pause_info(a) if _enabled else _read_state_file().get(a, {})
        if info.get("paused"):
            stopped[a] = info.get("since", "?")
    return format_report(s, left, stopped, rate, currency)


def _read_state_file() -> dict:
    try:
        d = json.loads(STATE.read_text(encoding="utf-8"))
        return {k: v for k, v in d.items() if isinstance(v, dict)} if isinstance(d, dict) \
            else {}
    except Exception:
        return {}


# ---- fixed phrases (commands.py) -> plans ---------------------------------------------

FIXED = {"spend", "api_resume"}


def plan(name: str, args: dict | None = None):
    """A Plan for the fixed phrases commands.py routes here ("spend": the tracker,
    "api_resume": "resume Claude" ...); None for every other action (tools.py's)."""
    if name not in FIXED:
        return None
    from .tools import Plan
    args = dict(args or {})
    if name == "spend":
        api = args.pop("api", None)
        api = api if api in NAMES else None
        scope = {k: v for k, v in args.items() if k in ("days", "hours", "commands", "period")}
        words = window(scope)[2]
        label = re.sub(r"^(?:in|over) ", "", words)
        return Plan(f"Spending  ·  {label}" + (f"  ·  {NAMES[api]}" if api else ""),
                    lambda: report(scope, api, currency="inr"))
    which = args.get("api", "anthropic")
    apis = list(NAMES) if which == "all" else [which if which in NAMES else "anthropic"]

    def run() -> str:
        back, on = [], []
        for a in apis:
            if a == "openai" and which == "all":
                continue
            (back if resume(a) else on).append(NAMES[a])
        said = []
        if back:
            said.append(f"{' and '.join(back)} {'is' if len(back) == 1 else 'are'} back on. "
                        "If the credit is still out, I'll pause it again and tell you.")
        if on:
            said.append(f"{' and '.join(on)} wasn't paused, so nothing changed.")
        return " ".join(said)
    label = "Resume  ·  " + ", ".join(NAMES[a] for a in apis if not (a == "openai"
                                                                  and which == "all"))
    return Plan(label, run)
