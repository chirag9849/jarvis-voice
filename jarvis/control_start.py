"""Control mode on a PC where nobody has switched it on yet: the first card, the switch by voice, and the month's limit.

A friend's copy ships with control mode off and `[control_mode] offer = true`. "Hey Jarvis, open control mode" then opens
nothing: it shows one card in plain words (what it does, what goes to Claude, what it costs with their key, how to stop
it, what always waits for "allowed"). The same words said again within AGAIN_S are the yes. That writes `enabled = true`
and `offer = false` into config.toml, and the card never comes back by itself. One hearing alone can never switch it on.
The tick in Nova's dashboard writes `enabled = true` only, so the card still comes once, before the first session.
Where `offer` is false (the default in the code) nothing here changes what those words do.

By voice too, outside control mode or in it after "Hey Jarvis": "set the control mode limit to 300" (rupees a month for
Claude; "no limit" takes it away) and "turn control mode off for good".

Every figure on the card is read from the settings; COST is the one price of a month.
"""
from __future__ import annotations

import logging
import re
import shutil
import time
from pathlib import Path

from . import control_mode as cm

log = logging.getLogger("jarvis")

AGAIN_S = 600.0              # the card was shown: this long the same words mean yes
READ_S = 75.0                # the card stays this long; "Hey Jarvis" or "terminate" ends it sooner
# The one price, the same as on the invite page (PRICE in suite-pack/invite/site.js) and in suite.json.
# Measured on 320 test commands, 29 Dec 2026: Rs 0.05 to 0.06 of Claude each, Rs 0.08 to 0.11 with online hearing; 600 a month
COST = "About \u20b960 a month at 20 commands a day, control mode included, paid with your own keys. Long pages cost more."
START = {"limit_rs": 500.0, "calls": "wake"}    # for a config.toml from before these were in it, as in config.example.toml
MOST_RS = 100000             # a limit over this is a mishearing
KEY = ("Control mode needs your Claude key, and there is none on this PC. Open Nova, press Change keys and add it, then say "
       "\"Hey Jarvis, open control mode\" again.")
VOICE = ("Paying and deleting for good need your saved voice, and it isn't saved on this PC yet. Open Nova: in the "
         "To do list, press Do it beside \"Set up your voice\".")

_LIMIT = re.compile(r"^(?:(?:please|can you|could you) )*(?:set|make|change|put|raise|lower|increase|decrease|remove|take off|no)\b"
                    r"(?=.*\bcontrol mode(?:s| s)?\b)(?=.*\blimit\b)")
_NONE = re.compile(r"\b(?:no|remove|without|take off) (?:\w+ ){0,3}limit\b|\blimit (?:to |at )?(?:off|none|nothing)\b")
_OFF = re.compile(r"^(?:please )?(?:turn|switch) (?:off control mode|control mode off) (?:for good|completely|permanently|forever)$")


def comes_first(cfg: dict) -> bool:
    """Is the card shown before control mode opens?"""
    return bool((cfg.get("control_mode") or {}).get("offer"))


def order(text) -> tuple[str, float | None] | None:
    """("limit", rupees or dollars), ("limit", None) for one without a number, ("off", None), or None. A limit in dollars
    comes as rupees."""
    said = re.sub(r"[^\w,.$\u20b9 ]+", " ", str(text or "").lower())
    words = " ".join(re.sub(r"[,.]+(?=\s|$)", " ", said).split())
    if _OFF.match(words):
        return "off", None
    if not _LIMIT.match(words):
        return None
    if _NONE.search(words):
        return "limit", 0.0
    from . import control_number, spend
    got = control_number._said(re.sub(r"[$\u20b9]", " ", words))[0]
    if len(got) != 1:
        return "limit", None
    dollars = "$" in words or re.search(r"\b(?:dollars?|usd)\b", words)
    return "limit", got[0] * (spend._rate if dollars else 1)


def both(usd: float) -> str:
    """A price in rupees and dollars."""
    from . import spend
    rs = usd * spend._rate
    return f"\u20b9{rs:.0f} (${usd:.2f})"


def both_rs(rs: float) -> str:
    from . import spend
    return both(rs / spend._rate)


def card(cfg: dict, cloud: bool, voice: bool) -> str:
    """The first card. cloud: his ElevenLabs key is there. voice: his voice is saved."""
    c = {**cm.DEFAULTS, **(cfg.get("control_mode") or {})}
    limit, step = float(c["limit_rs"]), float(c["remind_rs"])
    tells = " ".join(x for x in (f"I tell you at every {both_rs(step)}." if step > 0 else "",
                                 f"At {both_rs(limit)} in a month I stop using Claude until next month."
                                 if limit > 0 else "There is no limit.") if x)
    few = c["asks"] == "few"
    return "\n".join((
        "Control mode: you keep talking, I work this PC. I open, click, type, read and tidy up, and you can add or correct "
        "while I work.",
        "Claude gets your words, the names of open windows and tabs, and a page's text or picture when an order needs it. "
        "Passwords, codes and card numbers are blanked first.",
        f"{COST} {tells}",
        f"ElevenLabs hears you: at most {both(c['session_usd'])} a session and {both(c['day_usd'])} a day, then I hear on this PC."
        if cloud else
        "I hear you on this PC, free, in English. With a key from ElevenLabs, an online service, I hear names, "
        "accents and Hindi better.",
        "While it is on you don't need \"Hey Jarvis\": I may act on what anyone says near this PC. "
        "\"Terminate\" stops everything at once. \"Exit control mode\" ends it.",
        "I always wait for \"allowed\" before I " + (
            "pay, delete for good or turn the PC off." if few else "send, post, book, install, delete or pay."),
        "Paying and deleting for good also need your own voice." if voice else VOICE,
        "To switch it on, say \"Hey Jarvis, open control mode\" again."))


def write(changes: dict, path: Path | None = None) -> bool:
    """[control_mode] keys into config.toml; every other line stays. False: it couldn't be written."""
    from . import config
    try:
        from scripts.set_config import set_key
        path = path or config.ROOT / "config.toml"
        seen = config.LOADED_FROM
        if not path.exists() and seen is not None and seen.name == "config.example.toml":
            shutil.copyfile(seen, path)          # else the file with one key would switch every other setting back
        for key, value in changes.items():
            set_key(path, "control_mode", key, str(value).lower() if isinstance(value, bool)
                    else value if isinstance(value, str) else f"{value:g}")
        return True
    except Exception:
        log.exception("control mode: config.toml couldn't be changed")
        return False


def _keep(app, changes: dict) -> bool:
    app.cfg["control_mode"] = {**(app.cfg.get("control_mode") or {}), **changes}
    return bool(getattr(app, "dry_run", False)) or write(changes)


def first(app) -> str:
    """"Open control mode" where the card comes first. "": he said it twice, so it is on now. Else what the box says."""
    from . import control_brain, control_voice
    if not control_brain.claude(getattr(app, "brain", None)):
        return KEY
    mode = app.cfg.get("control_mode") or {}
    shown, now = getattr(app, "control_card_at", None), time.monotonic()
    if shown is None or now - shown > AGAIN_S:
        app.control_card_at = now
        app.cfg["control_mode"] = mode = {**START, **mode}
        log.info("control mode: the first card is shown")
        return card(app.cfg, getattr(app, "scribe", None) is not None, not control_voice.missing())
    app.control_card_at = None
    if not _keep(app, {"enabled": True, "offer": False, **{k: mode[k] for k in START if k in mode}}):
        log.warning("control mode is on for now; the next start asks again")
    return ""


def carry_out(app, what: tuple) -> str:
    """One of `order`'s. What the box says."""
    kind, value = what
    if kind == "off":
        kept = _keep(app, {"enabled": False, "offer": True})
        return "Control mode is switched off. Say \"Hey Jarvis, open control mode\" when you want it again." if kept else \
            "I couldn't change config.toml, so control mode is off only until Jarvis starts again."
    if value is None or not (value == 0 or 1 <= value <= MOST_RS):
        return "I didn't get the amount. Say it like this: \"Hey Jarvis, set the control mode limit to 300 rupees.\""
    value = float(round(value))
    kept, money = _keep(app, {"limit_rs": value}), app.__dict__.get("control_money")
    if money is not None:
        money.limit = value
    said = f"Control mode stops using Claude at {both_rs(value)} a month." if value else \
        "Control mode has no monthly limit for Claude now. Your Claude credit is the only limit."
    return said if kept else f"{said} I couldn't save it, so it holds until Jarvis starts again."
