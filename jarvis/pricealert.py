"""Stock price alerts (2026-12-25): "tell me if Nvidia drops below 130", "tell me when ITC goes above
310", "tell me if HDFC Bank falls 5 percent", "what price alerts do I have", "stop the Nvidia alert".
Free: no model. It only tells him; it never buys, sells or suggests to.

The only prices are the Equity agent's (jarvis.equity: its /api/state, else its saved state), which it
refreshes about every 15 minutes; so only the stocks and indexes it follows. An old or missing price
never fires an alert, and he is told when his alerts can't be checked. A percent move is measured
from the price at the time he set it. An alert fires once and ends, or ends after KEEP_DAYS days.

The list is data/pricealerts.json, so it lives over a restart. No thread runs while there is nothing
to check or tell. The note stays up until he is back, as jarvis.pagewatch's does."""
from __future__ import annotations

import difflib
import json
import logging
import math
import re
import threading
import time
from datetime import datetime, timezone
from pathlib import Path

from . import equity as E
from . import guardian as _g
from .askpage import Answer
from .config import DATA_DIR
from .control_said import numbers, tokens

log = logging.getLogger("jarvis.pricealert")

ACTIONS = frozenset({"price_alert"})
DEFAULTS = {"enabled": True}

FILE = DATA_DIR / "pricealerts.json"
LOOK_S = 60.0
MAX_ALERTS = 20
KEEP_DAYS = 90
OLD_S = 45 * 60.0            # the agent refreshes about every 15 minutes: three rounds missed
CLOSE_OLD_S = 5 * 86400.0    # a closing price over a long weekend is still the price
BLIND_S = 3600.0             # could not check for this long: he is told, once
IDLE_S = 30.0
OURS = "pricealert"          # the owner of the held box (Jarvis.held_by)

NOT_RUNNING = "the equity agent isn't running"
FULL = f"You already have {MAX_ALERTS} price alerts. Stop one first."
NONE = "You have no price alerts."

COMMANDS = [
    {"bucket": "agents", "action": "price_alert", "title": "Tell me when a stock reaches a price",
     "say": ["tell me if Nvidia drops below 130", "tell me when ITC goes above 310",
             "tell me if HDFC Bank falls 5 percent", "what price alerts do I have", "stop the Nvidia alert",
             "stop all price alerts"],
     "does": "Watches the Equity agent's price and says in the box when your level is reached. Once only.",
     "notes": ["free, no AI", "only stocks the Equity agent follows",
               f"up to {MAX_ALERTS} alerts, for {KEEP_DAYS} days each", "never buys, sells or advises"]},
]

_on = False
_hooks = None
_lock = threading.RLock()
_stop = threading.Event()
_thread: threading.Thread | None = None
_alerts: list[dict] = []     # sym, market, name, cur, way, level, pct, base, base_at, added, blind_since, told
_notes: list[dict] = []      # {box, plain, at}: news he has not been back for; at = when it was put up
clock = time.time            # tests


# ---- the stock and its price -------------------------------------------------------------

def _pick(q: str, rows: list) -> tuple[list, bool]:
    """(the rows of (symbol, name, anything) that q may mean, sure). Exact, then the first words of a
    name, then a speech slip. A slip in one of several words is not sure: "bajaj finserv" is not
    Bajaj Finance."""
    tight = q.replace(" ", "")
    keys = [(E._clean(sym), E._clean(name), (sym, name, x)) for sym, name, x in rows]
    for hits in ([r for s, n, r in keys if tight in (s.replace(" ", ""), n.replace(" ", ""))],
                 [r for _, n, r in keys if q and n.startswith(q + " ")]):
        if hits:
            return hits, True
    scored = []
    for s, n, r in keys:
        best = max(difflib.SequenceMatcher(None, tight, k.replace(" ", "")).ratio()
                   for k in (s, n, n.split(" ")[0]) if k) if s or n else 0.0
        if best >= 0.8 and len(tight) >= 4:
            scored.append((best, r))
    top = max((b for b, _ in scored), default=0.0)
    return [r for b, r in scored if b >= top - 0.04], " " not in q


def _shown(said: str) -> str:
    """The stock's own name ("ITC", not "Itc"), else his words."""
    hits, _ = _pick(said, _followed(E._saved()))
    return hits[0][1] if len(hits) == 1 else said.title()


def _followed(st: dict | None) -> list:
    """(symbol, name, (market key, market, stock)) of all the agent follows."""
    if not st:
        return []
    return [(str(s["symbol"]), str(s.get("name") or s["symbol"]), (k, m, s))
            for k, m in E._markets(st)
            for s in [*E._items(m.get("stocks")), E._dict(m.get("benchmark"))] if s.get("symbol")]


def _when(at: datetime) -> str:
    return f"{at.astimezone():%H:%M, %d %b}"


def _quote(st: dict | None, market: str, sym: str) -> tuple[tuple | None, str]:
    """((price, its time, "last close"/"live"/"delayed"), "") or (None, why not)."""
    if st is None:
        return None, NOT_RUNNING
    row = next((x for _, _, x in _followed(st) if x[0] == market and x[2]["symbol"] == sym), None)
    if row is None:
        return None, "the equity agent no longer follows it"
    s = row[2]
    now = clock()
    try:
        made = E._at(st.get("generated_at"))
    except (ValueError, TypeError, OverflowError):
        return None, "the equity agent's prices carry no time"
    if now - made.timestamp() > OLD_S:
        return None, f"the equity agent's prices are old (from {_when(made)})"
    nb = E._dict(s.get("now"))
    price, fresh = nb.get("price"), nb.get("freshness")
    try:
        at = E._at(nb.get("at"))
    except (ValueError, TypeError, OverflowError):
        at = None
    if at is None or fresh not in ("live", "delayed", "last close") or isinstance(price, bool) \
            or not isinstance(price, (int, float)) or not math.isfinite(price) or price <= 0:
        return None, "the equity agent has no price for it just now"
    # While the market is open the quote itself must be recent, not only the agent's round.
    old = now - at.timestamp() > CLOSE_OLD_S if fresh == "last close" else (made - at).total_seconds() > OLD_S
    if old:
        return None, f"the equity agent's price for it is old (from {_when(at)})"
    return (float(price), at, fresh), ""


def _splits(market: str, sym: str) -> list | None:
    """The stock's splits, [(day, factor)]. /api/state leaves them out (the agent's core.py drops
    them from what it serves), so they are read from its saved file. None: it can't be read."""
    row = next((x[2] for _, _, x in _followed(E._saved()) if x[0] == market and x[2]["symbol"] == sym), None)
    if row is None:
        return None
    got = row.get("splits")
    return got if isinstance(got, list) else []


def _read() -> tuple[dict | None, str]:
    """(the agent's state, why there is none)."""
    if not _g._on:
        return None, "the sub-agent link is off"
    st, _ = E.fetch_state(datetime.fromtimestamp(clock()).astimezone())
    return st, "" if st else NOT_RUNNING


# ---- the list ----------------------------------------------------------------------------

def _load() -> None:
    try:
        data = json.loads(Path(FILE).read_text(encoding="utf-8"))
        alerts = [a for a in data["alerts"] if isinstance(a, dict) and
                  {"sym", "market", "name", "cur", "way", "level", "pct", "base", "base_at", "added"} <= set(a)]
        # After a restart its box is gone: what he was not back for is put up again.
        notes = [dict(n, at=None) for n in data.get("notes", [])
                 if isinstance(n, dict) and {"box", "plain"} <= set(n)]
    except FileNotFoundError:
        return
    except Exception as e:
        log.warning("pricealert: couldn't read its list (%s)", type(e).__name__)
        return
    with _lock:
        _alerts[:], _notes[:] = alerts, notes


def _save() -> None:
    with _lock:
        if not _on:                  # shut down empties the list in memory, never the file
            return
        data = json.dumps({"alerts": _alerts, "notes": _notes}, ensure_ascii=False)
        try:
            p = Path(FILE)
            p.parent.mkdir(parents=True, exist_ok=True)
            tmp = p.with_suffix(".tmp")
            tmp.write_text(data, encoding="utf-8")
            tmp.replace(p)
        except OSError as e:
            log.warning("pricealert: couldn't save its list (%s)", type(e).__name__)


def _level(a: dict) -> str:
    """"below $130.00" / "a 5% fall to ₹1,520.00"."""
    money = E._price(a["level"], a["cur"])
    if a["pct"]:
        return f"a {a['pct']:g}% {'fall' if a['way'] == 'below' else 'rise'} to {money}"
    return f"{a['way']} {money}"


def _reached(a: dict, price: float) -> bool:
    if a["pct"]:                               # "falls 5 percent": 5 percent is enough
        return price <= a["level"] if a["way"] == "below" else price >= a["level"]
    return price < a["level"] if a["way"] == "below" else price > a["level"]


# ---- the orders --------------------------------------------------------------------------

def set_alert(said: str, way: str, value: float | None, pct: float | None) -> str:
    st, why = _read()
    if st is None:
        return f"I haven't set a price alert: {why}."
    hits, sure = _pick(said, _followed(st))
    if not hits:
        return (f"The equity agent doesn't follow {said.title()}, so I haven't set an alert. "
                "You can add it on the Equity page.")
    if len(hits) > 1:
        return f"Which one do you mean: {' or '.join(h[1] for h in hits)}? Say it again with the full name."
    sym, name, (market, mk, _) = hits[0]
    if not sure:
        return f"Did you mean {name}? I haven't set an alert: say it again with that name."
    quote, why = _quote(st, market, sym)
    if quote is None:
        return f"I haven't set an alert on {name}: {why}."
    price, at, fresh = quote
    cur = str(mk.get("currency") or "")
    level = round(price * (1 - pct / 100 if way == "below" else 1 + pct / 100), 2) if pct else value
    a = {"sym": sym, "market": market, "name": name, "cur": cur, "way": way, "level": level, "pct": pct,
         "base": price, "base_at": at.isoformat(), "added": clock(), "blind_since": None, "told": False}
    now_at = f"{E._price(price, cur)} ({_when(at)}, {fresh})"
    if _reached(a, price):
        return f"{name} is already {way} {E._price(level, cur)}: {now_at}. I haven't set an alert."
    with _lock:
        same = [x for x in _alerts if (x["sym"], x["way"], x["level"]) == (sym, way, level)]
        if len(_alerts) - len(same) >= MAX_ALERTS:
            return FULL
        for x in same:
            _alerts.remove(x)
        _alerts.append(a)
    _save()
    _start()
    log.info("pricealert: %d alerts", len(_alerts))
    goal = f"{'falls' if way == 'below' else 'rises'} {pct:g}%, to {E._price(level, cur)}" if pct else \
        f"goes {way} {E._price(level, cur)}"
    return Answer(f"I'll tell you when {name} {goal}.\nNow {now_at}.\n"
                  f"Once only; the alert ends by itself after {KEEP_DAYS} days.", "I've set that price alert.")


def listing() -> str:
    with _lock:
        alerts = list(_alerts)
    if not alerts:
        return NONE
    st, why = _read()
    lines = [f"{len(alerts)} price alert{'s' if len(alerts) > 1 else ''}:"]
    for i, a in enumerate(alerts, 1):
        quote, cant = _quote(st, a["market"], a["sym"]) if st else (None, why)
        now = f"now {E._price(quote[0], a['cur'])} ({_when(quote[1])})" if quote else f"can't check: {cant}"
        days = min(KEEP_DAYS, max(1, math.ceil((a["added"] + KEEP_DAYS * 86400 - clock()) / 86400)))
        lines.append(f"{i}. {a['name']}, {_level(a)}; {now}; {days} day{'s' if days > 1 else ''} left")
    return Answer("\n".join(lines), f"{len(alerts)} price alerts.")


def _mine(said: str) -> list[dict]:
    """His alerts the name may mean."""
    with _lock:
        hits, _ = _pick(said, [(a["sym"], a["name"], a) for a in _alerts])
    return [h[2] for h in hits]


def unset(said: str = "", every: bool = False) -> str:
    with _lock:
        hits = list(_alerts) if every or not said else _mine(said)
        if not _alerts:
            return NONE
        if not hits:
            return f"You have no price alert on {_shown(said)}."
        names = list(dict.fromkeys(a["name"] for a in hits))
        if not every and (len(names) > 1 or not said and len(hits) > 1):
            return (f"Which one: {', '.join(names)}? Say \"stop the {names[0]} alert\" "
                    "or \"stop all price alerts\".")
        for a in hits:
            _alerts.remove(a)
    _save()
    if len(hits) == 1:
        return f"OK, I stopped the alert: {hits[0]['name']}, {_level(hits[0])}."
    return f"OK, I stopped {len(hits)} price alerts" + ("." if every else f" on {names[0]}.")


# ---- the checks --------------------------------------------------------------------------

def _end(a: dict, box: str) -> None:
    """The alert is over, and he is told."""
    with _lock:
        if any(x is a for x in _alerts):
            _alerts.remove(a)
            _notes.append({"box": box, "plain": f"A price alert on {a['name']} has news."})


def _check(a: dict, st: dict | None, why: str) -> str:
    """One alert against the state. Returns why he must now be told it can't be checked, or ""."""
    now = clock()
    if now - a["added"] >= KEEP_DAYS * 86400:
        _end(a, f"Your price alert on {a['name']} ({_level(a)}) ended: the {KEEP_DAYS} days are over.")
        return ""
    quote, cant = _quote(st, a["market"], a["sym"]) if st else (None, why)
    base_at = E._at(a["base_at"])
    # Never a price older than the one he set it on.
    fires = quote is not None and quote[1] >= base_at and _reached(a, quote[0])
    splits = _splits(a["market"], a["sym"]) if fires else []      # the file is read only now
    if splits is None:
        quote, cant = None, "the equity agent's saved file can't be read, so a share split can't be ruled out"
    if quote is None:
        a["blind_since"] = a.get("blind_since") or now
        if a.get("told") or now - a["blind_since"] < BLIND_S:
            return ""
        a["told"] = True
        return cant
    a["blind_since"], a["told"] = None, False
    price, at, fresh = quote
    # A split is dated on the exchange's calendar: base_at's UTC day is that day, its IST day is
    # already the next one for a US close.
    set_on = base_at.astimezone(timezone.utc).date().isoformat()
    if any(isinstance(x, list) and x and str(x[0]) > set_on for x in splits):
        _end(a, f"I stopped the price alert on {a['name']} ({_level(a)}): its shares were split since you "
                "set it, so that level no longer fits. Set it again if you want it.")
    elif fires:
        did = "fell" if a["way"] == "below" else "rose"
        head = f"{a['name']} {did} {a['pct']:g}% from {E._price(a['base'], a['cur'])}." if a["pct"] else \
            f"{a['name']} is {a['way']} {E._price(a['level'], a['cur'])}."
        level = f"Your level: {E._price(a['level'], a['cur'])}. " if a["pct"] else ""
        _end(a, f"{head}\nPrice {E._price(price, a['cur'])} at {_when(at)} ({fresh}).\n{level}The alert is done.")
    return ""


def tick() -> bool:
    """Checks every alert, shows what may show now. False: nothing is left to do."""
    with _lock:
        alerts = list(_alerts)
    if alerts:
        st, why = _read()
        blind: dict[str, list] = {}
        before = json.dumps(alerts)
        for a in alerts:
            if cant := _check(a, st, why):
                blind.setdefault(cant, []).append(a["name"])
        with _lock:
            for cant, names in blind.items():
                names = ", ".join(dict.fromkeys(names))
                _notes.append({"box": f"I can't check your price alerts on {names}: {cant}.\nThey are still set.",
                               "plain": "I can't check some of your price alerts."})
            changed = json.dumps(_alerts) != before
        if changed:
            _save()
    _tell()
    with _lock:
        return bool(_alerts or _notes)


def _away() -> bool:
    try:
        return bool(_hooks.app.is_away())
    except Exception:
        return False


def _in_the_way() -> bool:
    """A command in progress, or (while he is here) a game, a full-screen window or a call."""
    from .chats import _full_screen
    pcs = getattr(getattr(getattr(_hooks, "app", None), "listener", None), "pc_sound", None)
    checks = [getattr(_hooks, "busy", None)]
    if not _away():
        checks += [getattr(_hooks, "is_gaming", None), getattr(pcs, "call_app", None),
                   getattr(pcs, "mic_taken", None), _full_screen]
    for check in checks:
        try:
            if check is not None and check():
                return True
        except Exception as e:
            log.debug("pricealert: a check failed (%s)", type(e).__name__)
    return False


def _idle() -> float:
    try:
        from .idlereplay import idle_input_seconds
        return idle_input_seconds()
    except Exception:
        return 0.0


def _held_by():
    try:
        return _hooks.app.held_by()
    except Exception:
        return None


def _tell() -> None:
    """Puts up the news that waits. While he is away it stays in the list until a key or the mouse
    after it was put up says he is back (as jarvis.pagewatch does)."""
    if _hooks is None:
        return
    held, idle, now = _held_by(), _idle(), clock()
    with _lock:
        # Our box still up means no key or click closed it.
        seen = [n for n in _notes if held != OURS and n.get("at") and idle < now - n["at"] - 1]
        for n in seen:
            _notes.remove(n)
        notes = list(_notes)
    if seen:
        _save()
    new = [n for n in notes if not n.get("at")]
    # Nothing new and our box still up: leave it. Never over another's held box (a timer's alert).
    if not notes or not new and held == OURS or held not in (None, OURS) or _in_the_way():
        return
    box = "\n".join(n["box"] for n in notes)
    log.info("pricealert: %d notes shown", len(notes))
    if idle < IDLE_S and not _away():            # his next key would close a held box at once
        _hooks.show(box, status="Price alert", hold_s=15.0)
        with _lock:
            _notes[:] = [n for n in _notes if not any(n is x for x in notes)]
    else:
        plain = " ".join(n["plain"] for n in new or notes)
        _hooks.show_until_input(Answer(box, plain), status="Price alert", owner=OURS)
        if _held_by() == OURS:                   # else it was not put up: tried again
            with _lock:
                for n in notes:
                    n["at"] = now
    _save()


def _loop(stop: threading.Event) -> None:
    while not stop.wait(LOOK_S):
        try:
            if not tick():
                with _lock:
                    if not _alerts and not _notes:       # none was added meanwhile
                        stop.set()
        except Exception as e:
            log.warning("pricealert: a check failed (%s)", type(e).__name__)


def _start() -> None:
    global _thread, _stop
    with _lock:
        if _hooks is None or not (_alerts or _notes) or \
                _thread is not None and _thread.is_alive() and not _stop.is_set():
            return
        _stop = threading.Event()
        _thread = threading.Thread(target=_loop, args=(_stop,), daemon=True, name="jarvis-pricealert")
        _thread.start()


# ---- the words ---------------------------------------------------------------------------

_POL = r"(?:(?:can you|could you|will you|please|jarvis|okay|ok|hey|just|and|now) )*"
_END = r"(?: (?:please|for me|jarvis))*"
_TELL = (r"(?:(?:tell|notify|alert|inform|ping) me|let me know|"
         r"(?:set|add|create) (?:up )?(?:a |an )?(?:price |stock )?alert)")
_IF = r"(?:if|when|once|as soon as|whenever|for when)"
_BELOW = (r"(?:(?:falls?|drops?|goes|comes|slips?|slides?|dips?|sinks?|gets?|trades?|crosses|breaks?|is)"
          r"(?: down)? (?:below|under|beneath)|"
          r"(?:falls?|drops?|goes down|comes down|slips?|slides?|dips?|sinks?) to)")
_ABOVE = (r"(?:(?:rises?|goes|gets?|climbs?|jumps?|shoots?|trades?|crosses|breaks?|is)(?: up)? "
          r"(?:above|over|past|beyond)|(?:rises?|goes up|climbs?|jumps?) to|cross(?:es)?)")
_FALLS = r"(?:falls?|drops?|goes down|comes down|slips?|slides?|dips?|sinks?|loses)"
_RISES = r"(?:rises?|goes up|gains?|climbs?|jumps?|shoots up)"
_BY = r"(?: by)?(?: more than| at least)?"
_PCT = r"(?:percent|per cent)"
_MOVE = (rf"(?:(?P<below>{_BELOW}) (?P<b>.+?)|(?P<above>{_ABOVE}) (?P<a>.+?)|"
         rf"{_FALLS}{_BY} (?P<fall>.+?) {_PCT}|{_RISES}{_BY} (?P<rise>.+?) {_PCT})")
_SET = [re.compile(rf"{_POL}{f}{_END}") for f in
        (rf"{_TELL} {_IF} (?P<s>.+?) {_MOVE}", rf"{_IF} (?P<s>.+?) {_MOVE} {_TELL}")]
_STOP_VERB = r"(?:stop|cancel|delete|remove|end|turn off|switch off|clear)"
_KIND = r"(?P<kind>(?:(?:price|stock|share) )+)"
_UNSET = [re.compile(rf"{_POL}{_STOP_VERB} {f}{_END}") for f in (
    rf"(?P<all>all (?:of )?)?(?:(?:the|my|that|this|these) )?{_KIND}?alert(?P<pl>s)?(?: (?:on|for) (?P<s>.+?))?",
    rf"(?:(?:the|my|that) )?(?P<s>.+?) {_KIND}?alert(?P<pl>s)?",
)]
_ALERTS = r"(?:(?:price|stock|share) )+alerts"
_LIST = re.compile(
    rf"{_POL}(?:(?:what|which|how many) {_ALERTS}(?: (?:do i have|have i (?:got|set)|are (?:there|set|on|"
    rf"active|running)|did i set))?(?: (?:now|set|right now))?|(?:what are|show|list|show me|tell me|read me) "
    rf"(?:(?:all )?(?:the|my) )?{_ALERTS}|do i have (?:any )?{_ALERTS}){_END}")
# Things that have a level too, and are no stock: those words go where they go now.
_NOT_STOCK = frozenset("""it this that these those they he she i you we there everything anything something
battery charge volume sound brightness temperature temp weather degrees disk drive storage space memory ram
cpu gpu speed ping internet wifi network signal credit credits balance spend spending cost bill usage limit
session timer time clock count score weight download upload file folder screen""".split())


_UNITS = "one two three four five six seven eight nine".split()


def _text(said: str) -> str:
    """commands.normalize, but "3,400" and "2.5" stay numbers."""
    from .commands import normalize
    t = (said or "").replace("\u2019", "'")
    t = re.sub(r"(?<=\d),(?=\d)", "", t)
    t = re.sub(r"(?<=\d)\.(?=\d)", "\u00b7", t).replace("%", " percent ")
    return normalize(t).replace("\u00b7", ".")


def _number(said: str, price: bool = False) -> float | None:
    """The whole of it as one number ("one hundred thirty", "rs 3400"), else None. A price may also
    be said short: "one thirty" is 130, "three oh five" is 305."""
    s = re.sub(r"^(?:\$|\u20b9|rs|inr|usd|rupees) ?", "", said.strip())
    s = re.sub(r"(?: (?:a|per) share)?$", "", s)
    s = re.sub(r" (?:dollars?|bucks|rupees?|rs|inr|usd)$", "", s)
    ts = tokens(re.sub(r"^a (?=hundred|thousand)", "", s))
    got = numbers(ts).get(0) if ts else None
    if not got:
        return None
    end, value = max(got)
    if end == len(ts):
        return value if value > 0 else None
    if price and ts[0] in _UNITS:
        rest = ts[1:]
        oh = rest[0] in ("oh", "o")
        got = numbers(rest[oh:]).get(0)
        if got:
            end, last = max(got)
            if end == len(rest[oh:]) and (1 <= last < 10 if oh else 10 <= last < 100):
                return (_UNITS.index(ts[0]) + 1) * 100 + last
    return None


def _subject(said: str) -> str:
    s = re.sub(r"'s\b", "", said)
    s = re.sub(r"^(?:the )?(?:(?:share |stock )?price|stock|shares) (?:of|for) ", "", s)
    return E._clean(s)


def _stock_like(q: str) -> bool:
    words = q.split()
    return bool(words) and len(words) <= 4 and not set(words) & _NOT_STOCK


def _one(said: str) -> dict | None:
    t = _text(said)
    if not t or len(t.split()) > 22:
        return None
    if _LIST.fullmatch(t):
        return {"do": "list"}
    for rx in _UNSET:
        if m := rx.fullmatch(t):
            name = _subject(m["s"] or "")
            every = bool(m.groupdict().get("all")) or not name and bool(m["pl"])
            if m["kind"] or name and (_mine(name) or _pick(name, _followed(E._saved()))[0]):
                return {"do": "stop", "stock": name, "all": every and not name}
    for rx in _SET:
        m = rx.fullmatch(t)
        if not m:
            continue
        name = _subject(m["s"])
        if not _stock_like(name) and not _pick(name, _followed(E._saved()))[0]:
            return None
        way = "below" if m["below"] or m["fall"] else "above"
        pct = _number(m["fall"] or m["rise"]) if m["fall"] or m["rise"] else None
        value = None if m["fall"] or m["rise"] else _number(m["b"] or m["a"], price=True)
        if not (value or pct) or way == "below" and pct and pct >= 100:
            return None
        return {"do": "set", "stock": name, "way": way, "value": value, "pct": pct}
    return None


def match(text: str, alt: str | None = None):
    """Whole requests only (a design rule)."""
    if not _on:
        return None
    got = _one(text)
    if got is None:
        return None
    if alt and alt.strip():
        if got["do"] == "set" and re.search(r"(?i)\b(?:don['\u2019]?t|do not|never)\b", alt):
            return None
        other = _one(alt)
        if other is None:
            sign = r"(?i)\balerts?\b|below|above|under|over|cross|percent|%"
            return ("price_alert", got) if re.search(sign, alt) else None
        # The two hearings ask for different things ("130" and "113"): neither is taken.
        if any(other.get(k) != got.get(k) for k in ("do", "way", "value", "pct", "all")):
            return False
        if got.get("stock") != other.get("stock"):
            known = _followed(E._saved())
            one, two = (_pick(x.get("stock") or "", known)[0] for x in (got, other))
            if one and two and one[0][0] != two[0][0]:
                return False
    return "price_alert", got


def asks(text: str):
    return match(text)


def plan(name: str, args: dict | None = None):
    if name not in ACTIONS:
        return None
    from .tools import Plan, ToolError
    a = dict(args or {})
    do, stock = a.get("do"), " ".join(str(a.get("stock") or "").split())[:60]
    way, value, pct = a.get("way"), a.get("value"), a.get("pct")
    if do == "set" and stock and way in ("below", "above") and (value or pct):
        said = f"{pct:g}%" if pct else f"{way} {value:g}"
        return Plan(f"Price alert  \u00b7  {_shown(stock)} {said}", lambda: set_alert(stock, way, value, pct))
    if do == "list":
        return Plan("Price alert  \u00b7  the list", listing)
    if do == "stop":
        return Plan("Price alert  \u00b7  stop", lambda: unset(stock, bool(a.get("all"))))
    raise ToolError("Say \"tell me if Nvidia drops below 130\".")


# ---- on and off --------------------------------------------------------------------------

def enable(cfg: dict | None = None, hooks=None) -> None:
    global _on, _hooks
    _on, _hooks = bool((cfg or {}).get("enabled", True)), hooks
    if _on:
        _load()


def start(hooks=None) -> None:
    """After a restart: the hour before "I can't check" counts anew."""
    with _lock:
        for a in _alerts:
            a["blind_since"] = None
    _start()


def stop() -> None:
    """Shut down (a design rule): the checks end; the list stays in its file."""
    global _on, _hooks
    _on, _hooks = False, None
    _stop.set()
    with _lock:
        _alerts.clear()
        _notes.clear()
