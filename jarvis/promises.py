"""Promise Tracker: "check promises for <company>" reads that company's earnings-call transcripts and
opens a report of which promises management kept. Plain rules on the PC (jarvis.promise_rules): no
model, no network, no cost.

He puts the transcripts (.txt / .md) and actuals.csv into data/promises/<company>/ by hand; the
report is written there as report.html. Company names go to the box only (chats.BoxOnly): as text a
result has no name, so none reaches a log or Telegram."""
from __future__ import annotations

import logging
import re
from datetime import date
from pathlib import Path

from . import promise_rules as pt
from .chats import BoxOnly
from .commands import normalize
from .config import DATA_DIR
from .snippets import _POL, _TAIL

log = logging.getLogger("jarvis.promises")

ACTIONS = frozenset({"promises"})
DEFAULTS = {"enabled": True}
DIR = DATA_DIR / "promises"

OFF = "The promise tracker is off."
AT_PC = "That needs you at the PC, so I didn't do it."
NONE_YET = "Put transcripts in data\\promises\\<company> first."
FAILED = "I couldn't make that report."

COMMANDS = [
    {"bucket": "apps", "action": "promises", "title": "Check what a company promised",
     "say": ["check promises for Kesarwood", "did Kesarwood keep its promises", "promise report for Kesarwood",
             "Kesarwood ke promises check karo"],
     "does": "Reads that company's call transcripts in data\\promises and opens a report of which promises "
             "were kept.",
     "notes": ["free, no AI", "box only, never read aloud"]},
    {"bucket": "apps", "action": "promises", "title": "Companies you can check",
     "say": ["which companies can you check promises for", "check promises"],
     "does": "Lists the companies that have a folder in data\\promises.",
     "notes": ["free, no AI", "box only, never read aloud"]},
]

_on = False
_tools = None
_browser = None


def enable(cfg: dict | None = None, tools=None, browser=None) -> None:
    global _on, _tools, _browser
    _on, _tools, _browser = bool((cfg or {}).get("enabled", True)), tools, browser


def stop() -> None:
    global _on, _tools, _browser
    _on, _tools, _browser = False, None, None


def _companies() -> dict[str, Path]:
    """His company folders by the name as it is heard."""
    try:
        return {normalize(p.name): p for p in DIR.iterdir() if p.is_dir()}
    except OSError:
        return {}


_RX = [(do, re.compile(rf"{_POL}(?:{p}){_TAIL}")) for do, p in (
    ("list", r"which companies can you check promises for|check promises"),
    ("check", r"check (?:the )?promises (?:for|of) (?P<name>.+?)"),
    ("check", r"promise (?:tracker|report) (?:for|of) (?P<name>.+?)"),
    ("check", r"did (?P<name>.+?) (?:keep|meet) (?:its|their) promises"),
    ("check", r"(?P<name>.+?) ke promises check karo"),
)]


def _one(text: str) -> dict | None:
    t = normalize(text or "")
    for do, rx in _RX:
        m = rx.fullmatch(t)
        if m:
            return {"do": do, **m.groupdict()}
    return None


def match(text: str, alt: str | None = None):
    """Whole requests only (a design rule). A check needs a folder of that name."""
    if not _on:
        return None
    got = _one(text)
    if got is None:
        return None
    if alt and alt.strip():
        other = _one(alt)
        if other is None:
            return None                      # extras takes it when the two sound alike
        if other != got:
            return False                     # two different companies: neither
    if got["do"] == "check":
        folder = _companies().get(got["name"])
        if folder is None:
            return None
        got["name"] = folder.name
    return "promises", got


def _report(name: str):
    folder = _companies().get(normalize(name))        # from the list, never a path made of spoken words
    if folder is None:
        return BoxOnly(f"I have no folder for {name}. " + NONE_YET, "I have no folder for that company.")
    files = sorted(p for p in folder.iterdir() if p.is_file())
    if not any(p.suffix.lower() in (".txt", ".md") for p in files):
        return _no_text(folder.name, files)
    today = date.today()
    result = pt.run(folder, today)
    out = folder / "report.html"
    out.write_text(pt.page(*result, today), encoding="utf-8")
    from .browser import open_page
    open_page(str(_browser or ""), out.as_uri())
    c, judged = pt.score(result[0])
    unsure = c["can't tell"]
    box = (f"{folder.name}: {c['met']} of {judged} due promises met, {c['partly']} partly, {c['missed']} missed. "
           f"{c['not due yet']} not due, {unsure} can't tell. Report opened.")
    if judged < pt.MIN_DUE:
        box += " Small sample."
    if result[3]:
        box += " Check the results file, see the report."
    return BoxOnly(box, "Promise report made.")


def _no_text(name: str, files: list[Path]):
    """PDF or Word files are never converted here: the box says which command does it."""
    where = f"data\\promises\\{name}"
    docs = sorted((p for p in files if p.suffix.lower() in (".pdf", ".docx", ".doc")),
                  key=lambda p: p.suffix.lower() == ".doc")
    if not docs:
        return BoxOnly(f"No transcripts in that folder yet. Put them in {where}.", "No transcripts in that folder yet.")
    f = docs[0]
    if f.suffix.lower() == ".doc":
        how = f"Open each in Word and save it as .docx first, then run: markitdown \"{f.stem}.docx\" -o \"{f.stem}.md\""
    else:
        how = f"Turn each into text with: markitdown \"{f.name}\" -o \"{f.stem}.md\""
    return BoxOnly(f"Only PDF or Word files in {where}. {how} (run it in that folder). Then ask me again.",
                   "Only PDF or Word files in that folder. Turn them into text with markitdown.")


def _list():
    names = sorted((p.name for p in _companies().values()), key=str.lower)
    if not names:
        return NONE_YET
    return BoxOnly(f"You have: {', '.join(names)}.", f"You have {len(names)} company folders.")


def plan(name: str, args: dict | None = None):
    if name not in ACTIONS:
        return None
    from .tools import Plan, ToolError
    if not _on:
        raise ToolError(OFF)
    a = dict(args or {})

    def work():
        if getattr(_tools, "screen_allowed", True) is False:
            return AT_PC
        try:
            return _list() if a.get("do") == "list" else _report(str(a.get("name") or ""))
        except Exception as e:               # never its words: they may hold a name or a quote
            log.warning("promises: failed (%s)", type(e).__name__)
            return FAILED
    return Plan("Promises  ·  report", work)
