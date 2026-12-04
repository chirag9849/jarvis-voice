"""Jarvis reads sub-agent 04, Equity Intelligence (design note, relayed by the
Sub-Agents session). Read-only, decision support, never advice: nothing here says buy
or sell, and prices are the last close.

Three questions, answered in the box (rule 7, no spoken reply):
- "How are my stocks?" / "portfolio update" / "how's the market": per market, the
  benchmark's move and the biggest mover up and down (two lines).
- "Brief me on India / the US": that market's brief headline, up to 2 stock lines and
  when it was written; no market named: both headlines.
- "Any news on Nvidia?" / "what's happening with ITC": last price, today's move and up
  to 2 news items, each marked whether it moves the stock (`material`).

Source: GET http://127.0.0.1:8784/api/state (3 s), else its last save `data/state.json`
in the agent's folder ("may be out of date" past 15 min), else EQUITY_DOWN.

Rides on the Guardian link's switch (jarvis.guardian.enable at startup; tests enable it
with temp files and a fake `get`): off, nothing is read.
"""
from __future__ import annotations

import difflib
import json
import logging
import re
from datetime import datetime
from pathlib import Path

from . import guardian as _g

log = logging.getLogger("jarvis.equity")

EQ_URL = "http://127.0.0.1:8784/api/state"
EQ_FILE = _g.SUBAGENTS / "Equity Intelligence skill" / "data" / "state.json"
EQ_TIMEOUT_S = 3.0
EQ_OLD_S = 15 * 60
EQUITY_DOWN = "The equity agent isn't running."
OFF = "The sub-agent link is off."
KINDS = ("overview", "brief", "news")
_LABEL = {"overview": "how your stocks did", "brief": "market brief", "news": "stock news"}
_MARKETS = ("india", "us")
_SIGN = {"INR": "₹", "USD": "$"}


# ---- reading ---------------------------------------------------------------------------

def fetch_state(now: datetime) -> tuple[dict | None, str]:
    """(state, note): the service, else its saved file (with a note when older than
    15 min), else (None, EQUITY_DOWN)."""
    url = _g._cfg.get("equity_url", EQ_URL)
    try:
        if _g._get is not None:
            r = _g._get(url, params=None, timeout=EQ_TIMEOUT_S)
        else:
            import requests
            with requests.Session() as s:
                s.trust_env = False
                r = s.get(url, timeout=EQ_TIMEOUT_S)
        if getattr(r, "status_code", 200) < 300:
            st = r.json()
            if isinstance(st, dict) and "markets" in st:
                return st, ""
    except Exception as e:
        log.info("equity: no answer (%s); reading its saved state", e)
    try:
        st = json.loads(Path(_g._cfg.get("equity_file", EQ_FILE)).read_text(encoding="utf-8"))
        if not isinstance(st, dict) or "markets" not in st:
            return None, EQUITY_DOWN
    except Exception:
        return None, EQUITY_DOWN
    note = ""
    try:
        made = _at(st.get("generated_at"))
        if ((now if now.tzinfo else now.astimezone()) - made).total_seconds() > EQ_OLD_S:
            note = f"The equity agent isn't answering; this may be out of date (saved {made:%H:%M})."
    except Exception:
        note = "The equity agent isn't answering; this may be out of date."
    return st, note


def _saved() -> dict | None:
    """The saved file only, for the phrase rule's name check (no network)."""
    if not _g._on:
        return None
    try:
        return json.loads(Path(_g._cfg.get("equity_file", EQ_FILE)).read_text(encoding="utf-8"))
    except Exception:
        return None


def _at(iso) -> datetime:
    d = datetime.fromisoformat(str(iso))
    return d if d.tzinfo else d.astimezone()


# ---- wording ---------------------------------------------------------------------------

def _fix(s) -> str:
    """News titles sometimes arrive double-encoded ("â‚¹300" for "₹300")."""
    s = str(s or "").strip()
    if "â" in s or "Ã" in s:
        try:
            return s.encode("cp1252").decode("utf-8")
        except Exception:
            pass
    return s


_BAIT = re.compile(r"\s*[;:,|–—-]\s*[^;:|–—]*\b(?:buy|sell|hold)\b[^;:|–—]*\?[\s\-–—]*$", re.I)


def _title(t) -> str:
    """A news title for the box: "time to buy?" / "is it a sell now?" tails cut (decision
    support, not advice: Jarvis never says buy or sell), one full stop at the end."""
    t = _BAIT.sub("", _fix(t)).rstrip(" -–—;:,")
    return t if t.endswith((".", "!", "?")) else t + "."


def _pct(x) -> str:
    try:
        v = float(x)
    except (TypeError, ValueError):
        return "?"
    return f"{'+' if v > 0 else '−' if v < 0 else ''}{abs(v):.2f}%"


def _price(x, cur: str) -> str:
    try:
        v = float(x)
    except (TypeError, ValueError):
        return "?"
    return f"{_SIGN.get(cur, '')}{v:,.2f}" + ("" if cur in _SIGN else f" {cur}".rstrip())


def _name(s: dict) -> str:
    return str(s.get("name") or s.get("symbol") or "?")


def _markets(st: dict) -> list[tuple[str, dict]]:
    m = st.get("markets") if isinstance(st, dict) else None
    if not isinstance(m, dict):
        return []               # a state of the wrong shape reads as "no data" (hunt 2)
    return [(k, m[k]) for k in _MARKETS if isinstance(m.get(k), dict)] + \
        [(k, v) for k, v in m.items() if k not in _MARKETS and isinstance(v, dict)]


def _dict(x) -> dict:
    """A dict, or an empty one when the saved state holds something else."""
    return x if isinstance(x, dict) else {}


def _items(x) -> list[dict]:
    """The dicts in a list from the agent's state; anything else is skipped."""
    return [i for i in x if isinstance(i, dict)] if isinstance(x, list) else []


def answer_overview(st: dict) -> str:
    lines = []
    for _, m in _markets(st):
        b = _dict(m.get("benchmark"))
        line = f"{m.get('name', '?')}: {b.get('name', 'the index')} {_pct(b.get('chg_pct'))}."
        moved = [s for s in _items(m.get("stocks")) if isinstance(s.get("chg_pct"), (int, float))]
        up = max((s for s in moved if s["chg_pct"] > 0), key=lambda s: s["chg_pct"], default=None)
        dn = min((s for s in moved if s["chg_pct"] < 0), key=lambda s: s["chg_pct"], default=None)
        if up:
            line += f" Up most: {_name(up)} {_pct(up['chg_pct'])}."
        if dn:
            line += f" Down most: {_name(dn)} {_pct(dn['chg_pct'])}."
        if moved and not dn:
            line += " None of yours fell."
        if moved and not up:
            line += " None of yours rose."
        lines.append(line)
    if not lines:
        return "The equity agent has no market data yet."
    return "\n".join(lines + ["Last close prices."])


def _first_sentence(t: str, cap: int = 160) -> str:
    t = _fix(t)
    m = re.match(r"(.+?[.;])(?:\s|$)", t)
    t = m.group(1) if m and len(m.group(1)) >= 25 else t
    t = t if len(t) <= cap else t[:cap].rsplit(" ", 1)[0].rstrip(",;") + "…"
    return t[:-1] + "." if t.endswith(";") else t


def answer_brief(st: dict, market: str = "") -> str:
    mk = dict(_markets(st))
    if market in mk:
        m = mk[market]
        b = _dict(m.get("brief"))
        if not b.get("headline"):
            nxt = m.get("next_brief_at")
            when = f" The next one is due {_at(nxt):%a %H:%M}." if nxt else ""
            return f"No {m.get('name', market)} brief yet today.{when}"
        head = f"{m.get('name', market)} brief"
        try:
            head += f" ({_at(b['at']):%H:%M})"
        except Exception:
            pass
        out = [f"{head}: {_fix(b['headline'])}"]
        names = {s.get("symbol"): _name(s) for s in _items(m.get("stocks"))}
        for x in _items(b.get("micro"))[:2]:
            out.append(f"{names.get(x.get('symbol'), x.get('symbol', '?'))}: "
                       f"{_first_sentence(x.get('text', ''))}")
        return "\n".join(out)
    out = []
    for k, m in _markets(st):
        b = _dict(m.get("brief"))
        if b.get("headline"):
            when = ""
            try:
                when = f" ({_at(b['at']):%H:%M})"
            except Exception:
                pass
            out.append(f"{m.get('name', k)}{when}: {_fix(b['headline'])}")
        else:
            out.append(f"{m.get('name', k)}: no brief yet today.")
    return "\n".join(out) if out else "The equity agent has no briefs yet."


# ---- finding a stock by what he said ---------------------------------------------------

def _clean(s: str) -> str:
    s = (s or "").lower().replace("&", " and ")
    s = re.sub(r"[^a-z0-9 ]+", " ", s)
    s = re.sub(r"\b(?:the|my|stock|stocks|share|shares|share price|price|ltd|limited|inc|"
               r"corp|corporation|platforms|today|lately|right|now)\b", " ", s)
    return re.sub(r"\s+", " ", s).strip()


def find_stock(st: dict | None, said: str) -> tuple[dict, dict] | None:
    """(market, stock) for the name or symbol he said, across both markets; else None."""
    if not st:
        return None
    q = _clean(said)
    if not q:
        return None
    q_tight = q.replace(" ", "")
    cands = []
    for _, m in _markets(st):
        for s in _items(m.get("stocks")):
            sym, nm = _clean(s.get("symbol", "")), _clean(s.get("name", ""))
            keys = {sym, nm, sym.replace(" ", ""), nm.replace(" ", "")}
            first = nm.split(" ")[0] if nm else ""
            if len(first) >= 4:
                keys.add(first)                        # "mahindra", "varun", "hdfc"
            cands.append((m, s, {k for k in keys if k}))
    for m, s, keys in cands:                           # exact
        if q in keys or q_tight in keys:
            return m, s
    for m, s, keys in cands:                           # "hdfc bank shares" / "nvidia corp"
        if any(len(k) >= 4 and (q.startswith(k + " ") or k.startswith(q + " ")) for k in keys):
            return m, s
    best, score = None, 0.0
    for m, s, keys in cands:                           # speech slips: "invidia", "netflicks"
        for k in keys:
            r = difflib.SequenceMatcher(None, q_tight, k.replace(" ", "")).ratio()
            if r > score:
                best, score = (m, s), r
    return best if score >= 0.8 and len(q_tight) >= 4 else None


def answer_news(st: dict, said: str) -> str:
    hit = find_stock(st, said)
    if not hit:
        return f"{said.strip().title() or 'That stock'} isn't on the equity agent's watch list."
    m, s = hit
    cur = m.get("currency", "")
    head = (f"{_name(s)} ({s.get('symbol')}): {_price(s.get('last'), cur)}, "
            f"{_pct(s.get('chg_pct'))} today (last close).")
    news = [n for n in _items(s.get("news")) if n.get("title")]
    if not news:
        return f"{head}\nNo news on {_name(s)} in the last few days."

    def key(n):
        try:
            t = _at(n.get("at")).timestamp()
        except Exception:
            t = 0
        return (0 if n.get("material") else 1, -t)
    out = [head]
    for n in sorted(news, key=key)[:2]:
        when = ""
        try:
            when = f"{_at(n['at']):%d %b}: "
        except Exception:
            pass
        title = _title(n["title"])
        if n.get("material"):
            why = _fix(n.get("why")).rstrip(".")
            out.append(f"• {when}{title} Moves the stock" + (f": {why}." if why else "."))
        else:
            out.append(f"• {when}{title} Doesn't move the stock.")
    return "\n".join(out)


# ---- the action and its words ------------------------------------------------------------

def answer(kind: str, market: str = "", stock: str = "", now: datetime | None = None) -> str:
    if not _g._on:
        return OFF
    now = now or datetime.now().astimezone()
    st, note = fetch_state(now)
    if st is None:
        return note
    if kind == "brief":
        text = answer_brief(st, market)
    elif kind == "news":
        text = answer_news(st, stock)
    else:
        text = answer_overview(st)
    return f"{text}\n{note}" if note else text


def plan(args: dict | None):
    from .tools import Plan
    args = args or {}
    kind = str(args.get("ask") or "overview")
    kind = kind if kind in KINDS else "overview"
    market, stock = str(args.get("market") or ""), str(args.get("stock") or "")
    return Plan(f"Equity  ·  {_LABEL[kind]}", lambda: answer(kind, market, stock))


_US = r"(?:the )?(?:us|u s|usa|america|american|wall street|s and p|s&p|nasdaq)"
_IN = r"(?:india|indian|nifty|sensex|dalal street)"


def market_of(text: str) -> str:
    low = " " + (text or "").lower() + " "
    if re.search(rf"\b{_IN}\b", low):
        return "india"
    if re.search(rf"\b{_US}\b", low):
        return "us"
    return ""


# The phrases (commands.py's _STOCKS; the same words for brain's after-check). A news
# question only counts when the name is on the watch list (else the model handles it:
# "what's happening with the weather").
_MINE = r"(?:my |the )?(?:stocks?|shares|portfolio|holdings|watch ?list|equities)"
OVERVIEW = (
    rf"how(?:'s|’s| s| is| are| did| have| were) (?:{_MINE}|(?:the )?markets?(?: today)?)"
    rf"(?: (?:doing|done|do|looking|going|been))?(?: today| so far)?"
    rf"|(?:give me |show me |tell me )?(?:a |an |my |the )?(?:portfolio|stocks?|market|stock "
    rf"market) (?:update|summary|check|status)(?: for today| today)?"
    rf"|(?:what did|what have) {_MINE} (?:do|done)(?: today)?"
    rf"|what(?:'s|’s| s| is) the market (?:doing|like)(?: today)?")
BRIEF = (
    rf"(?:brief me|give me (?:the |a )?brief(?:ing)?|(?:give me |read me )?the brief(?:ing)?)"
    rf"(?: on| for| about)? (?:the )?(?P<m>{_IN}|{_US})(?: market| markets| stocks)?(?: today)?"
    rf"|(?:what(?:'s|’s| s| is) |(?:give|show|read|tell) me )?(?:the |today's |todays )?(?P<m2>{_IN}|{_US})"
    rf"(?: market| stock market| stocks)? brief(?:ing)?(?: today)?"
    rf"|(?:what(?:'s|’s| s| is) )?(?:the |today's |todays )?(?:market|stock|equity) "
    rf"brief(?:ing|s)?(?: today)?"
    rf"|brief me on the markets?")
NEWS = (
    rf"(?:is there )?(?:any|anything) (?:new |news )?(?:news )?(?:on|about|for|with) "
    rf"(?P<s>.+?)"
    rf"|what(?:'s|’s| s| is) (?:the )?(?:latest )?(?:news|happening|going on|up) "
    rf"(?:on|with|about|at|for) (?P<s2>.+?)"
    rf"|how(?:'s|’s| s| is) (?P<s3>.+?) (?:stock |shares? )?doing(?: today)?"
    rf"|(?P<s4>.+?) (?:stock |share )?news")

_RX = {k: re.compile(rf"^(?:{p})$") for k, p in
       (("overview", OVERVIEW), ("brief", BRIEF), ("news", NEWS))}


def kind_of(text: str) -> dict | None:
    """{"ask": ..., "market"/"stock": ...} for words that ask the equity agent, else None.
    text: commands.normalize'd."""
    t = (text or "").strip()
    if _RX["brief"].match(t):
        return {"ask": "brief", "market": market_of(t)}
    if _RX["overview"].match(t):
        return {"ask": "overview"}
    m = _RX["news"].match(t)
    if m:
        said = next(g for g in (m.group("s"), m.group("s2"), m.group("s3"), m.group("s4")) if g)
        hit = find_stock(_saved(), said)
        if hit:
            return {"ask": "news", "stock": str(hit[1].get("symbol") or said)}
    return None


def asks(text: str) -> dict | None:
    """The brain's after-check: same as kind_of on normalized text."""
    from .commands import normalize
    return kind_of(normalize(text))
