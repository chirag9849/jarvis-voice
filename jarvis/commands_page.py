"""'Hey Jarvis, tell me all commands' (design note): a local page in Brave
with every command, in buckets, filterable ("show me Spotify commands" opens it on the
music bucket).

- `match(text, alt)`: the fixed phrases -> ("commands_page", {"bucket": "" | id}).
- `plan(name, args)`: writes the page (data/commands.html, only when its content
  changed) and opens file:///.../commands.html#<bucket> in Brave.
- "show me the tour" opens the same page at #tour: ten steps for a newcomer (TOUR), the
  last one is the list itself. It opens by itself once, on a friend's PC (jarvis.firstrun),
  and from Nova's window (`python -m jarvis.commands_page`, suite.json).
- `render()` -> the HTML (one self-contained file, offline: no CDN, no web fonts);
  `write(path)` -> path. The entries come from `jarvis.catalog`.

Off until `enable()` (the app at startup): before that, plan's run writes nothing and
opens nothing. Tests pass `opener=` and patch FILE.
"""
from __future__ import annotations

import html
import json
import logging
import re
from pathlib import Path
from typing import Callable

from . import catalog, control_start, relayctl, secondbrain, titlemask, whichbrowser
from .config import DATA_DIR, DEFAULTS as SETTINGS, save_text

log = logging.getLogger("jarvis.commands_page")

ACTIONS = frozenset({"commands_page"})
FILE = DATA_DIR / "commands.html"
PAGE_TITLE = "Jarvis commands"
DEFAULTS = {"enabled": True}

_enabled = False
_opener: Callable[[str, str], object] | None = None
_cfg: dict = {}
_wake = SETTINGS["wake"]["model"]


def enable(cfg: dict | None = None, opener: Callable[[str, str], object] | None = None,
           browser: str | None = None, wake: str | None = None) -> None:
    """cfg: the [commands_page] section. opener(url, title): opens a page (tests fake
    it); default: browser.open_page with the [general] browser passed as `browser`.
    wake: the [wake] model, whose name is the wake phrase."""
    global _enabled, _opener, _cfg, _wake
    _wake = wake or _wake
    _cfg = dict(DEFAULTS, **(cfg or {}))
    _enabled = bool(_cfg.get("enabled", True))
    if opener is not None:
        _opener = opener
    else:
        def _open(url: str, title: str):
            from .browser import open_page
            return open_page(browser or "", url, title)
        _opener = _open


def disable() -> None:
    global _enabled, _opener
    _enabled, _opener = False, None


def enabled() -> bool:
    return _enabled


# ---- the phrases ---------------------------------------------------------------------

_LIST = r"(?:commands|command list|list of commands|commands list|voice commands)"
_SHOW = r"(?:tell|show|give|list|read|open|bring up|pull up)(?: me| us)?"
_ALL_FORMS = [
    rf"{_SHOW}(?: all| every)?(?: of)?(?: the| your| my| jarvis's| jarvis)? {_LIST}",
    rf"(?:all|every)(?: of)?(?: the| your| my)? {_LIST}",
    rf"(?:what|which) {_LIST} (?:do you have|are there|can i (?:say|use)|do you know)",
    r"what (?:all |else )?can you do(?: for me)?",
    r"what are (?:all )?the things (?:you can do|i can say)",
    r"(?:open|show)(?: me)? the (?:commands|help) page",
    r"list (?:all )?(?:of )?your commands",
    r"help",
    r"(?:saare|sare|sab|saari) (?:commands|command) (?:dikhao|batao|dikha do|bata do)",
    r"(?:commands|command) (?:dikhao|batao|dikha do|bata do)",
    r"(?:tum |aap )?kya kya kar sakte ho",
    _LIST,
]
_TOUR_RX = re.compile(r"^(?:(?:show|give|open|start|take)(?: me| us)? )?(?:(?:the|a|your|jarvis|jarvis's) )*"
                      r"(?:tour|tutorial)(?: again)?$|^how (?:do|can) i use (?:you|jarvis)$")
_W = r"(?P<w>[a-z0-9][a-z0-9 '\-]{0,40}?)"
_BUCKET_FORMS = [
    rf"{_SHOW}(?: all| every)?(?: of)?(?: the| my| your)? {_W}(?: related| based)? {_LIST}",
    rf"(?:all |the )?{_W}(?: related| based)? {_LIST}",
    rf"{_SHOW}(?: all| every)?(?: of)?(?: the| your)? {_LIST} (?:for|about|on|in|with) "
    rf"(?:the |my )?{_W}",
    rf"(?:{_LIST}|commands) (?:for|about|on) (?:the |my )?{_W}",
    rf"what can i say (?:for|on|in|to|about|with) (?:the |my )?{_W}",
    rf"what (?:all |else )?can you do (?:with|on|in|for) (?:the |my )?{_W}",
    rf"{_W} (?:ke|ka|wale|waale) (?:commands|command) (?:dikhao|batao|dikha do|bata do)",
]
_ALL_RX = [re.compile(rf"^(?:{p})$") for p in _ALL_FORMS]
_BUCKET_RX = [re.compile(rf"^(?:{p})$") for p in _BUCKET_FORMS]
_ALL_WORDS = {"all", "every", "the", "your", "my", "jarvis", "jarvis's", "voice", "all the",
              "all your", "all my", "all of the", "all of your", "every one of the"}


# The class, not single phrases (rule 22; 2026-11-21 11:57: "What are some cool commands
# I can run?" fell past the forms above and Claude answered with four examples in the box
# instead of the page). Words that talk about Jarvis's commands (plural "commands", a
# command list, what he can say / ask / run, what Jarvis can do) AND ask for them (a
# question, or tell / show / give / suggest...). "command prompt" (singular) never counts.
# "what can I say" alone is left out (an exclamation as often as a question), and so is
# "what can I say here": the brief module's few commands for the app in front.
_NOUN = re.compile(
    r"\b(?:commands|command list|list of commands)\b"
    r"|\b(?:things|stuff|ideas) (?:i|we) (?:can|could|should) (?:say|ask|try|run|use)\b"
    r"|\bwhat (?:else |all |more |other )(?:\w+ ){0,2}(?:can|could|should) (?:i|we) "
    r"(?:say|ask|try|run)(?: (?:you|to you|jarvis))?$"
    r"|\bwhat (?:\w+ ){0,2}(?:can|could|should) (?:i|we) (?:say|ask|try|run) "
    r"(?:you|to you|jarvis)$"
    r"|\bwhat (?:\w+ ){0,2}(?:can|could) (?:you|jarvis) do"
    r"(?: (?:for me|now|right now|exactly|in general|besides that|"
    r"apart from that|other than that|today|anyway))?$")
_ASKING = re.compile(
    r"^(?:what|which|any|some|give|tell|show|list|suggest|recommend|teach|name|share|"
    r"got|do you|are there|is there|how many|can you|could you|please|i want|"
    r"i'd like|i would like|let me|so what|ok what|okay what|and what|hey what|more)\b"
    r"|\b(?:can|could|should) (?:i|we) (?:say|ask|try|run|use)\b"
    r"|\b(?:some|any|a few|more|cool|fun|useful|new|other|best|good) commands\b")
_SLOT = re.compile(r"\b(?:for|on|in|with|about|to control|to use) (?:the |my )?"
                   r"(?P<w>[a-z0-9][a-z0-9 '\-]{0,30}?)(?: app)?$")


# Words that can sit before "commands" without naming a section ("some cool commands").
_PLAIN = {"some", "any", "cool", "fun", "useful", "new", "other", "best", "good", "all",
          "the", "your", "my", "jarvis", "jarvis's", "voice", "more", "basic", "main", "top",
          "popular", "few", "a", "interesting", "handy", "simple", "available", "different",
          "latest", "newest", "advanced", "great", "nice", "awesome", "easy", "important", "common",
          "are", "me", "us", "of", "give", "show", "tell", "list", "what", "which", "these",
          "possible", "quick", "special", "secret", "hidden", "extra", "random", "real",
          "actual", "main", "favourite", "favorite", "useful", "smart", "funny", "your"}
# After "for / with / on ...": words that mean Jarvis in general, not a section.
_GENERAL = {"you", "jarvis", "me", "it", "this", "that", "here", "now", "general", "today",
            "beginners", "a beginner", "starters", "starting", "a start"}


def _bucket_in(t: str) -> str | None:
    """The section his words name: "spotify commands", "... on netflix" -> its id; ""
    = the whole page; None = words that name something the page has no section for
    ("banana commands", "Spotify and YouTube commands": the model decides)."""
    words = t.split()
    if "commands" in words:
        i = words.index("commands")
        j = i
        while j > 0 and words[j - 1] not in _PLAIN:
            j -= 1                               # the run of naming words before it
        if j < i:
            return catalog.bucket_for(" ".join(words[j:i]))
    m = _SLOT.search(t)
    if m:
        w = m.group("w").strip()
        if w in _GENERAL:
            return ""
        return catalog.bucket_for(w)
    return ""


def _loose(t: str) -> tuple[str, dict] | None:
    if _NOUN.search(t) and _ASKING.search(t):
        bucket = _bucket_in(t)
        if bucket is not None:
            return "commands_page", {"bucket": bucket}
    return None


def _match_one(text: str) -> tuple[str, dict] | None:
    from .commands import normalize
    t = normalize(text)
    if not t:
        return None
    if re.search(r"\b(?:here|in this app|on this app|for this app|in this window|"
                 r"on this page|on this screen|in this)$", t):
        # "What commands work here": the few commands for the app in front (the brief
        # module's what_can_i_say), not the whole page (2026-11-24 audit).
        return None
    if _TOUR_RX.match(t):
        return "commands_page", {"bucket": "tour"}
    for rx in _ALL_RX:
        if rx.match(t):
            return "commands_page", {"bucket": ""}
    for rx in _BUCKET_RX:
        m = rx.match(t)
        if not m:
            continue
        w = m.group("w").strip()
        if w in _ALL_WORDS:
            return "commands_page", {"bucket": ""}
        b = catalog.bucket_for(w)
        if b:
            return "commands_page", {"bucket": b}
    return _loose(t)


def asks(text: str) -> tuple[str, dict] | None:
    """After Claude answered, asked back, searched or ignored (jarvis.extras.asks): words
    that ask what he can say get the page, not a few examples in the box."""
    return _match_one(text or "")


def match(text: str, alt: str | None = None) -> tuple[str, dict] | None:
    """("commands_page", {"bucket": ""|id}) for a clear request for the page, else None.
    A second hearing that exists and isn't a request for the page too: None (the model
    decides)."""
    got = _match_one(text)
    if got is None:
        return None
    if alt and alt.strip() and _match_one(alt) is None:
        return None
    return got


# ---- the action ----------------------------------------------------------------------

def page_title(bucket: str = "") -> str:
    """The page's title for that filter: the tab is reused only when it shows the same
    filter (browser.find_tab matches the title)."""
    return f"{PAGE_TITLE} \u00b7 {_name(bucket) or 'All'}"


def _name(bucket: str) -> str:
    return "Tour" if bucket == "tour" else catalog.short_title(bucket)


def url_for(path: Path, bucket: str = "") -> str:
    """file:///<Jarvis folder>/data/commands.html#music"""
    return Path(path).resolve().as_uri() + (f"#{bucket}" if bucket else "")


def ensure(path: Path | None = None) -> Path:
    """Write the page when it is missing or the catalog changed; return its path."""
    path = Path(path or FILE)
    text = render()
    try:
        if path.exists() and path.read_text(encoding="utf-8") == text:
            return path
    except OSError:
        pass
    return write(path, text)


def box_line(bucket: str = "") -> str:
    if not bucket:
        return "Opened the commands page."
    if bucket == "tour":
        return "Opened the tour."
    return f"Opened the {catalog.short_title(bucket)} commands."


def plan(name: str, args: dict | None = None):
    if name not in ACTIONS:
        return None
    from .tools import Plan, ToolError
    bucket = str((args or {}).get("bucket") or "").strip().lower()
    if bucket and bucket not in (*catalog.BUCKET_IDS, "tour"):
        raise ToolError(f"There's no {bucket} section on the commands page.")
    label = "Commands" + (f"  \u00b7  {_name(bucket)}" if bucket else "")

    def run() -> str:
        if not _enabled or _opener is None:
            return "The commands page is off."
        path = ensure(FILE)
        _opener(url_for(path, bucket), page_title(bucket))
        return box_line(bucket)
    return Plan(label, run)


COMMANDS = [
    {"bucket": "jarvis", "action": "commands_page",
     "title": "This page",
     "say": ["tell me all commands", "what can you do", "help",
             "what are some cool commands I can run", "what else can I ask you",
             "show me Spotify commands", "show me the AI agent commands",
             "saare commands dikhao", "commands"],
     "does": "Opens this page in Brave, on one section when you name it.",
     "notes": ["Hindi works"]},
    {"bucket": "jarvis", "action": "commands_page", "title": "The tour",
     "say": ["show me the tour", "open the tutorial", "how do I use Jarvis"],
     "does": "Ten short steps that show what you can say and do."},
]


# ---- the page ------------------------------------------------------------------------

def _esc(s) -> str:
    return html.escape(str(s or ""), quote=True)


_CSS = """
:root{--bg:#04050a;--panel:#0b0f1a;--panel2:#0f1524;--line:#1c2740;--text:#eef2fa;
--dim:#9aa6bd;--faint:#6b7894;--blue:#1e6cff;--blue2:#5a96ff;--navy:#08164a;--chip:#121a2e;
--tag:#16213a;--say:#cfe0ff;--warm:#ffd2c4;
--mono:Consolas,"Cascadia Mono","Courier New",monospace;
--sans:"Segoe UI",system-ui,-apple-system,Roboto,Arial,sans-serif}
*{box-sizing:border-box}
html,body{margin:0;background:var(--bg);color:var(--text);font:15px/1.5 var(--sans)}
body{background-image:radial-gradient(rgba(140,160,200,.08) 1px,transparent 1.2px);
background-size:18px 18px;min-height:100vh}
.wrap{padding:28px clamp(16px,3vw,56px) 64px}
header{display:flex;flex-direction:column;gap:8px;margin-bottom:20px}
.brand{display:flex;align-items:center;gap:12px}
.blocks{display:flex;gap:3px}
.blocks i{display:block;width:10px;height:22px;background:var(--blue)}
.blocks i:nth-child(1){background:var(--navy)}.blocks i:nth-child(2){background:#0c2c8c}
.blocks i:nth-child(3){background:#1452d8}.blocks i:nth-child(5){background:var(--blue2)}
.blocks i:nth-child(6){background:#cfe0ff}
h1{font:600 26px/1.2 var(--sans);margin:0}
.lead{color:var(--text);margin:0;font-size:16px;max-width:760px}
.sub{color:var(--dim);margin:0;font-size:14px;max-width:760px}
.count{font:12px var(--mono);color:var(--blue2);text-transform:uppercase;letter-spacing:1.5px}
h2.k{font:600 13px var(--mono);color:var(--blue2);text-transform:uppercase;letter-spacing:1.5px;
margin:28px 0 10px}
.q{font:14px/1.45 var(--mono);color:var(--say)}
.q::before{content:"\\201C"}.q::after{content:"\\201D"}
.start{display:grid;grid-template-columns:repeat(auto-fill,minmax(250px,1fr));gap:8px}
.st{background:var(--panel);border:1px solid var(--line);border-radius:6px;padding:10px 12px}
.st .w{color:var(--dim);font-size:13px;margin-top:2px}
.cool{display:grid;grid-template-columns:repeat(auto-fill,minmax(300px,1fr));gap:8px}
.cl{background:linear-gradient(180deg,#101a33,var(--panel));border:1px solid #23386b;
border-left:3px solid var(--blue2);border-radius:6px;padding:10px 12px}
.cl b{display:block;font-weight:600;font-size:14.5px;margin-bottom:3px}
.cl .w{color:var(--dim);font-size:13px;margin-top:3px}
.jump{font-size:14px;color:var(--blue2)}
.mine{display:flex;flex-wrap:wrap;gap:8px}
.mine span{background:var(--panel);border:1px solid var(--line);border-radius:999px;
padding:5px 12px}
.mine b{font:11px var(--mono);color:var(--faint);font-weight:400;margin-left:8px}
.know{display:grid;grid-template-columns:repeat(auto-fill,minmax(250px,1fr));gap:8px}
.know div{border-left:3px solid var(--warm);background:var(--panel);padding:9px 12px;
border-radius:0 6px 6px 0;font-size:14px;color:var(--dim)}
.know b{color:var(--text);font-weight:600}
.areas{display:grid;grid-template-columns:repeat(auto-fill,minmax(310px,1fr));gap:10px}
.area{display:block;text-decoration:none;color:inherit;background:linear-gradient(180deg,
var(--panel2),var(--panel));border:1px solid var(--line);border-top:3px solid var(--blue);
border-radius:6px;padding:13px 14px}
.area:hover{border-color:var(--blue2)}
.area h3{margin:0;font:600 16px var(--sans);display:flex;justify-content:space-between;gap:8px}
.area h3 span{font:12px var(--mono);color:var(--faint);font-weight:400}
.area p{margin:3px 0 8px;color:var(--dim);font-size:13.5px}
.area .q{display:block;font-size:13px}
.area .parts{margin-top:8px;font:11.5px var(--mono);color:var(--blue2)}
.tools{position:sticky;top:0;z-index:5;background:rgba(4,5,10,.95);padding:12px 0 10px;
border-bottom:1px solid var(--line);margin:30px 0 8px}
#q{width:100%;padding:11px 14px;border:1px solid var(--line);background:var(--panel);
color:var(--text);font:15px var(--sans);outline:none;border-radius:6px}
#q:focus{border-color:var(--blue)}
.chips{display:flex;flex-wrap:wrap;gap:6px;margin-top:10px}
.chip{font:12px var(--sans);color:var(--dim);background:var(--chip);border:1px solid
var(--line);padding:6px 11px;cursor:pointer;border-radius:999px;text-decoration:none}
.chip:hover{color:var(--text);border-color:var(--blue2)}
.chip.on{background:var(--blue);border-color:var(--blue);color:#fff}
.chip .n{opacity:.65;margin-left:6px}
.sub-chips{display:flex;flex-wrap:wrap;gap:6px;margin-top:8px}
.sub-chips .chip{font-size:11.5px;padding:4px 10px}
section{margin-top:24px}
section h2{font:600 18px var(--sans);margin:0 0 2px}
.blurb{color:var(--dim);margin:0 0 10px;font-size:14px}
.list{display:grid;grid-template-columns:repeat(auto-fill,minmax(340px,1fr));gap:8px}
.card{background:var(--panel);border:1px solid var(--line);border-radius:6px;padding:10px 12px}
.card h3{margin:0 0 3px;font:600 14.5px var(--sans);display:flex;gap:8px;align-items:baseline;
flex-wrap:wrap}
.card .does{margin:4px 0 0;color:var(--dim);font-size:13.5px}
.mark{font:10.5px var(--mono);border:1px solid var(--line);border-radius:3px;padding:1px 6px;
color:var(--dim);font-weight:400}
.mark.ok{color:var(--warm);border-color:#5a2b22}
details{margin-top:6px}
summary{cursor:pointer;color:var(--blue2);font-size:12.5px;list-style:none}
summary::-webkit-details-marker{display:none}
summary::before{content:"+ "}details[open] summary::before{content:"\\2212 "}
.say{list-style:none;margin:6px 0 4px;padding:0}
.say li{padding:1px 0}
.tags{display:flex;flex-wrap:wrap;gap:5px;margin-top:6px}
.tag{font:11px var(--mono);color:var(--dim);background:var(--tag);border:1px solid
var(--line);padding:2px 7px;border-radius:3px}
.tag.ok{color:var(--warm);border-color:#5a2b22}
.tag.fx{color:#bcd3ff;border-color:#1f3f86}
.empty{color:var(--dim);font-style:italic;font-size:14px;margin:0}
.legend{margin-top:34px;border-top:1px solid var(--line);padding-top:14px;color:var(--dim);
font-size:13.5px}
.legend dt{font:12px var(--mono);color:var(--text);margin-top:6px}
.legend dd{margin:0 0 4px 0}
.none{display:none;color:var(--dim);margin-top:24px}
.filtered #intro{display:none}
[hidden]{display:none!important}
button{font:600 16px var(--sans);color:var(--text);background:var(--chip);border:1px solid var(--line);
border-radius:8px;padding:11px 20px;cursor:pointer}
button:hover{border-color:var(--blue2)}button:disabled{opacity:.35;cursor:default}
button.go{background:var(--blue);border-color:var(--blue);color:#fff}
a:focus-visible,button:focus-visible,summary:focus-visible{outline:3px solid var(--say);outline-offset:2px}
#take{align-self:flex-start;margin-top:4px}
#tour,#bar{display:none}
.touring #bar{display:flex}.touring #tour{display:block}
.touring .wrap{display:none}
.touring.listing .wrap{display:block;padding-top:0;padding-bottom:120px}
.touring header,.touring #intro{display:none}
#tour{padding:clamp(24px,5vh,72px) clamp(16px,5vw,96px) 130px}
.touring.listing #tour{padding:28px clamp(16px,3vw,56px) 0}
.touring:not(.listing) .step:not([hidden]){display:grid;gap:clamp(18px,3vh,32px) clamp(28px,4vw,80px);align-content:center;min-height:calc(100vh - 220px)}
@media (min-width:900px){.touring:not(.listing) .step{grid-template-columns:minmax(0,1fr) minmax(0,1fr)}
.art{grid-column:2;grid-row:1/3;align-self:center}}
.art{display:block;width:100%;height:auto;background:var(--panel2);border:1px solid var(--line);border-radius:10px}
.a-card{fill:var(--panel)}.a-pill{fill:var(--bg)}.a-card,.a-pill,.a-box{stroke:#2a3a60}.a-box{fill:var(--panel)}
.a-mid{fill:#1c2740}.a-txt{fill:var(--dim)}.a-blue,.a-on{fill:var(--blue)}.a-red{fill:#ff4848}.a-knob{fill:#fff}
.a-ring,.a-go,.a-line,.a-edge,.a-check,.a-tick,.a-track,.a-arc{fill:none;stroke:var(--blue);stroke-width:2;stroke-linecap:round;stroke-linejoin:round}
.a-go{stroke-width:3}.a-line{stroke:var(--dim);stroke-width:1.5}.a-edge{stroke:#2a3a60;stroke-width:1.5}.a-check{stroke:#3ad07a}
.a-tick{stroke:#fff}.a-track,.a-arc{stroke-width:10;stroke-linecap:butt}.a-track{stroke:#1c2740}.a-arc{stroke:#ff7050}
.a-cur{fill:#fff;stroke:#040509}
.art text{font:11px var(--sans);fill:var(--text)}.art .s{font-size:9px;fill:var(--dim)}
.art .n{font-size:10px;text-anchor:middle;fill:#fff}.art .c{text-anchor:middle}.art .m{font-size:17px;text-anchor:middle}
.step .count{font-size:clamp(14px,.9vw,18px)}
.step h2{font:600 clamp(32px,3.6vw,68px)/1.08 var(--sans);margin:10px 0 16px;letter-spacing:-.01em;outline:none}
.step .lead{font-size:clamp(18px,1.5vw,28px);line-height:1.45;max-width:none}
.try{display:grid;grid-template-columns:repeat(auto-fit,minmax(min(100%,330px),1fr));gap:14px}
.try div{background:linear-gradient(180deg,#101a33,var(--panel));border:1px solid #23386b;border-radius:10px;
padding:clamp(14px,1.3vw,26px)}
.try .q{font-size:clamp(18px,1.5vw,29px);display:block}
.try p{margin:8px 0 0;color:var(--dim);font-size:clamp(16px,1.2vw,23px)}
.points{list-style:none;margin:14px 0 0;padding:0;display:grid;gap:14px;
grid-template-columns:repeat(auto-fit,minmax(min(100%,330px),1fr))}
.points li{border-top:3px solid var(--blue);background:var(--panel);border-radius:0 0 8px 8px;
padding:14px 18px;font-size:clamp(16px,1.15vw,21px);line-height:1.5}
.first .try .q{font-size:clamp(24px,2.3vw,44px);line-height:1.25}
#bar{position:fixed;left:0;right:0;bottom:0;z-index:9;align-items:center;gap:12px;background:#04050a;
border-top:1px solid var(--line);padding:14px clamp(16px,5vw,96px)}
#dots{display:flex;flex:1;justify-content:center}
#dots button{background:none;border:0;padding:10px 7px;line-height:0}
#dots i{display:block;width:11px;height:11px;border-radius:50%;background:var(--faint)}
#dots .on i{background:var(--blue2);box-shadow:0 0 0 4px #1f3f86}
@media (max-width:560px){h1{font-size:21px}.list,.areas,.start,.cool{grid-template-columns:1fr}
.wrap{padding:18px 16px 48px}
#bar{flex-wrap:wrap;gap:4px 10px;padding:8px 16px 12px}#dots{order:-1;flex:1 0 100%}
#bar button.nav{flex:1;padding:12px 8px}}
"""

_JS = """
(function(){
var q=document.getElementById('q'),
chips=[].slice.call(document.querySelectorAll('.chip[data-g]')),
subs=[].slice.call(document.querySelectorAll('.chip[data-b]')),
secs=[].slice.call(document.querySelectorAll('section')),none=document.getElementById('none'),
ids=secs.map(function(s){return s.id;}),base=document.body.getAttribute('data-title'),
groups=JSON.parse(document.body.getAttribute('data-groups')),names={};
chips.forEach(function(c){names[c.getAttribute('data-g')]=c.getAttribute('data-name');});
subs.forEach(function(c){names[c.getAttribute('data-b')]=c.getAttribute('data-name');});
var cur=null;
function want(){var h=cur!==null?cur:decodeURIComponent((location.hash||'').slice(1)).toLowerCase();
if(ids.indexOf(h)>=0)return {b:h,g:groupOf(h)};
if(groups[h])return {b:'',g:h};return {b:'',g:''};}
function groupOf(b){for(var g in groups){if(groups[g].indexOf(b)>=0)return g;}return '';}
function apply(){
var w=want(),words=q.value.toLowerCase().split(/\\s+/).filter(Boolean),shown=0;
chips.forEach(function(c){c.classList.toggle('on',c.getAttribute('data-g')===w.g);});
subs.forEach(function(c){var b=c.getAttribute('data-b');
c.hidden=!w.g||groups[w.g].indexOf(b)<0;c.classList.toggle('on',b===w.b);});
document.body.classList.toggle('filtered',!!(w.g||words.length));
secs.forEach(function(s){
var inB=w.b?s.id===w.b:(!w.g||groups[w.g].indexOf(s.id)>=0),n=0;
[].slice.call(s.querySelectorAll('.card')).forEach(function(c){
var t=c.getAttribute('data-text'),ok=inB&&words.every(function(x){return t.indexOf(x)>=0;});
c.hidden=!ok;if(ok)n++;
var d=c.querySelector('details');
if(d){if(words.length){d.open=ok&&!words.every(function(x){
return c.getAttribute('data-top').indexOf(x)>=0;});}else{d.open=false;}}});
var e=s.querySelector('.empty');
s.hidden=!inB||(words.length>0&&n===0);
if(e)e.hidden=words.length>0;
shown+=n;});
none.style.display=(words.length&&!shown)?'block':'none';
document.title=base+' \\u00b7 '+(step?'Tour':w.b?names[w.b]:w.g?names[w.g]:'All');}
var steps=[].slice.call(document.querySelectorAll('.step')),dots=[].slice.call(document.querySelectorAll('#dots button')),
back=document.getElementById('back'),next=document.getElementById('next'),skip=document.getElementById('skip'),step=0;
function show(n){step=n;var last=n===steps.length;
document.body.classList.toggle('touring',n>0);document.body.classList.toggle('listing',last);
steps.forEach(function(s,i){s.hidden=i!==n-1;});
dots.forEach(function(d,i){d.classList.toggle('on',i===n-1);if(i===n-1)d.setAttribute('aria-current','step');
else d.removeAttribute('aria-current');});
back.disabled=n===1;skip.hidden=last;next.textContent=last?'Finish':'Next';}
function to(n){cur='';q.value='';try{history.replaceState(null,'',n?'#tour-'+n:location.pathname);}catch(e){}
show(n);apply();window.scrollTo(0,0);if(n)steps[n-1].querySelector('h2').focus({preventScroll:true});}
function fromHash(){var m=/^#tour(?:-(\\d+))?$/.exec(location.hash);
show(m?Math.min(Math.max(+(m[1]||1),1),steps.length):0);}
back.addEventListener('click',function(){if(step>1)to(step-1);});
next.addEventListener('click',function(){to(step<steps.length?step+1:0);});
skip.addEventListener('click',function(){to(0);});
document.getElementById('take').addEventListener('click',function(){to(1);});
dots.forEach(function(d,i){d.addEventListener('click',function(){to(i+1);});});
document.addEventListener('keydown',function(e){if(!step||e.target===q||e.altKey||e.ctrlKey||e.metaKey)return;
if(e.key==='ArrowRight'&&step<steps.length)to(step+1);else if(e.key==='ArrowLeft'&&step>1)to(step-1);
else if(e.key==='Escape')to(0);});
function go(h){cur=h||'';try{history.replaceState(null,'',h?'#'+h:location.pathname);}catch(e){}
apply();var t=document.querySelector('.tools');
if(h&&t)window.scrollTo(0,t.offsetTop);else if(!h)window.scrollTo(0,0);}
chips.concat(subs).forEach(function(c){c.addEventListener('click',function(ev){
ev.preventDefault();go(c.getAttribute('data-g')!==null?c.getAttribute('data-g'):
c.getAttribute('data-b'));});});
[].slice.call(document.querySelectorAll('a.area')).forEach(function(a){
a.addEventListener('click',function(ev){ev.preventDefault();go(a.getAttribute('data-go'));});});
q.addEventListener('input',apply);
window.addEventListener('hashchange',function(){cur=null;fromHash();apply();});
fromHash();apply();
if(location.hash&&!step){var t=document.querySelector('.tools');if(t)window.scrollTo(0,t.offsetTop);}
})();
"""

# The page in two levels (design note: "impossible for me to properly understand
# what the type of commands I have is, and for someone new to accommodate so much"):
# first a short overview (what to try first, his own most-used phrases, three things
# to know, seven areas), then every command, one compact row each, its other phrasings
# one click away. Nothing is dropped: every entry and phrase is still on the page and
# in the search.
GROUPS: list[tuple[str, str, str, tuple[str, ...]]] = [
    ("watch", "Music and videos", "Spotify, YouTube, Netflix, Prime Video, Hotstar, Apple "
     "TV and your own video files.", ("music", "videos")),
    ("web", "Web, apps and windows", "Search, open sites and apps, move windows between "
     "screens, click and type for you.", ("web", "apps")),
    ("pc", "Your PC", "Volume, sound output, brightness, Wi-Fi, headphones, screenshots, "
     "files and the projector.", ("pc", "phone")),
    ("talk", "Messages, email and meetings", "WhatsApp and dictation, email drafts and "
     "joining meetings.", ("chats", "email", "meetings")),
    ("plan", "Tasks, timers and your agents", "Timers, reminders and routines, "
     "and your agents when they are set up.", ("timers", "agents")),
    ("know", "Memory and reading", "Summaries, what you were doing before, and what Jarvis "
     "remembers.", ("reading", "memory")),
    ("jarvis", "Jarvis itself", "Stopping it, giving your OK, costs, looks and help.",
     ("safety", "jarvis")),
]

# What to try first: one phrase each, all on the page (tests check every one is).
# The exceptional ones (design note: "a section ... for all the cool commands
# ... not the general play Netflix, play Spotify or set a timer, but ... all the
# exceptional things it can do"). (what it is, a phrase on the page, why it's special).
# Every phrase is a catalog phrase that passed the 2026-11-24 audit (tests check).
COOL: list[tuple[str, str, str]] = [
    ("It looks at the screen and clicks", "play the third video on this list",
     "Counts the videos on the page in front and plays that one."),
    ("Two steps in one go", "open Think School on YouTube and play the second video",
     "Finds the channel, opens its videos and plays the second."),
    ("Change settings inside a player", "change Netflix's audio to Hindi",
     "Opens Netflix's audio menu on screen and picks Hindi for you."),
    ("Click anything by number", "show numbers",
     "Puts a number on every button and link; then say \"click 7\"."),
    ("Is it worth your time?", "is this worth watching",
     "Reads the video's captions and tells you whether it's worth it."),
    ("Compare two open tabs", "compare the Think School tab with the Sidemen tab",
     "Reads both tabs and compares them for you."),
    ("Ask in Hindi", "ye video kis baare mein hai",
     "Summaries and most commands work in Hinglish."),
    ("It remembers what you were doing", "what was that article about Tesla",
     "Finds the page from your own recent history."),
    ("Back to last night", "open the video I was watching last night",
     "Opens it again from your history."),
    ("Your own one-word routines", "when I say movie time, pause Spotify, open Netflix and "
     "set Netflix volume to 40", "Tries the steps once, saves them, then one phrase runs all."),
    ("Leaving the desk", "I'm leaving",
     "Pauses everything, shows your next event and stops listening until you're back."),
    ("Rules it keeps for good", "from now on, play Spotify at 30 percent",
     "Remembers how you like things and does it every time."),
    ("Monitors, not just windows", "switch screen 1 to HDMI",
     "Changes a monitor's input; \"dim the middle screen\" works too."),
    ("Clipboard history", "put back what I copied before",
     "Puts what you copied before the last thing back, ready to paste."),
    ("Top songs of any artist", "play Fred again's top 10 songs",
     "Plays their top 10 on Spotify."),
    ("Let another AI write it", "ask ChatGPT to draft an email to my professor that I "
     "missed the quiz", "Opens ChatGPT in Brave with your request already sent."),
    ("Your agents in one line", "what did my agents do today",
     "One summary of what all your agents did today."),
    ("Jarvis from your phone", "pair my Telegram",
     "Then type any command in your Telegram chat, from anywhere."),
]

STARTERS: list[tuple[str, str]] = [
    ("play my liked songs", "Spotify plays your Liked Songs."),
    ("play Stranger Things on Netflix", "Finds it and starts it full screen."),
    ("pause", "Pauses whatever is playing."),
    ("open Spotify on screen 3", "Opens it on that screen."),
    ("search best biryani near me", "A web search in Brave."),
    ("set a 25 minute timer", "A timer in the box."),
    ("open popcorn", "Projector and speaker on, through your phone."),
    ("what song is this", "Names the song playing."),
    ("summarize this", "A summary of the page or video in front."),
    ("what's next", "Your next task from the Guardian."),
]

# Commands that only work with an optional link (a phone IR setup, the author's own
# agents). The page shows them only when that link is on, so all a new user reads works;
# FILL_STARTERS take the places of the starters among them.
NEEDS = {"guardian": {"guardian", "agents", "stocks", "price_alert", "add_task", "join_meeting"},
         "secondbrain": set(secondbrain.TOOLS), "phoneir": {"phone_scene", "ends_off"},
         "telegram_link": {"telegram"}}
# First the ones that work on any PC (one screen, no Spotify); the screen move last.
FILL_STARTERS: list[tuple[str, str]] = [
    ("what time is it", "The PC's clock, with no AI call."),
    ("remind me in 20 minutes to check the oven", "A reminder in the box."),
    ("volume 30", "Sets the PC's volume."),
    ("move Brave to my second monitor", "Moves the window to that screen."),
]


def _link_on(action: str) -> bool:
    if action == relayctl.TOOL:
        return Path(relayctl.HELPER_PS1).exists()
    name = next((link for link, acts in NEEDS.items() if action in acts), "")
    if not name:
        return True
    try:
        import importlib
        return bool(importlib.import_module(f"{__package__}.{name}").enabled())
    except Exception:
        return False


def _entries(modules: dict | None = None) -> list[dict]:
    """The catalog's, without what this PC has no link for."""
    return [e for e in catalog.entries(modules=modules) if _link_on(e["action"])]


def _on_page(said: str, says: set[str]) -> bool:
    return whichbrowser.text(said) in says


def starters(says: set[str]) -> list[tuple[str, str]]:
    """STARTERS that are on the page (says: its phrases), topped up from FILL_STARTERS to the same count."""
    shown = [s for s in STARTERS if _on_page(s[0], says)]
    fill = [f for f in FILL_STARTERS if f[0] not in {p for p, _w in shown}]
    return [(whichbrowser.text(p), whichbrowser.text(w))
            for p, w in shown + fill[:len(STARTERS) - len(shown)]]


def cool_ones(says: set[str]) -> list[tuple[str, str, str]]:
    return [tuple(whichbrowser.text(x) for x in c) for c in COOL if _on_page(c[1], says)]


# Three examples on each area's tile (all on the page; tests check).
SAMPLES: dict[str, tuple[str, ...]] = {
    "watch": ("play Kesariya", "play Stranger Things on Netflix", "skip 30 seconds"),
    "web": ("search best biryani near me", "open ChatGPT", "move Brave to my second monitor"),
    "pc": ("volume 30", "screen 1 brightness 70", "take a screenshot"),
    "talk": ("open WhatsApp", "send hi to Priya on WhatsApp", "join my next meeting"),
    "plan": ("set a 25 minute timer", "remind me at 6 to call mom", "how are my stocks"),
    "know": ("summarize this", "what was I reading yesterday afternoon",
             "what do you remember about Mom"),
    "jarvis": ("terminate", "how much have we spent", "what can I say here"),
}

KNOW: list[tuple[str, str]] = [
    ("Talk normally.", "The phrases here are examples, not exact words. Say it your way, "
                       "Hinglish too."),
    ("'Terminate' stops it.", "So does any click or key press while Jarvis is working."),
    ("'Allowed, allowed' is your OK.", "Messages and signing in wait for it. Deleting, "
                                       "money and passwords stay yours."),
]

# The tour (owner 29 Dec 2026: "the first time a person installs this ... a tutorial of everything they can do with this").
# (title, lead, [(a phrase on the page, what it does)], [points]). {wake} and {name}: from the [wake] model. Its last step is
# the list below it. Every phrase is one of the catalog's (tests check).
TOUR: list[tuple[str, str, list[tuple[str, str]], list[str]]] = [
    ("Say \u201c{wake}\u201d", "Then ask, in your own words. Try it now, out loud:",
     [("what time is it", "")],
     ["No answer? Say it slower, closer to the microphone."]),
    ("The box tells you everything", "One small box at the bottom of the screen. {name} never talks back.",
     [("terminate", "Stops {name} at once. So does a click or a key press of yours while it works.")],
     ["It heard you wrong? Say \u201c{wake}\u201d again: it drops that and listens fresh."]),
    ("Everyday orders", "Say what you want. These are examples, not exact words. Hinglish works too.",
     [("open calculator", ""), ("search best biryani near me", ""), ("play Stranger Things on Netflix", ""), ("pause", ""),
      ("volume 30", ""), ("next tab", ""), ("minimize this", ""), ("move Brave to my second monitor", "")], []),
    ("Point at what is on the screen", "{name} reads the window in front of you and clicks for you.",
     [("play the third video on this list", ""),
      ("click Not now", "Any button or link, by its words."), ("scroll down", ""),
      ("show numbers", "Puts a number on every button. Then say \u201cclick 7\u201d."),
      ("summarize this", "The page, video or PDF in front.")], []),
    ("Control mode: just keep talking", "For longer work: one order after another, without \u201c{wake}\u201d each time.",
     [("open control mode", "First a card says what it does and costs. Say it again to switch it on."),
      ("exit control mode", "Ends it. \u201cTerminate\u201d stops everything at once.")],
     ["While it is on, {name} may act on what anyone says near this PC.",
      "Long sessions use more of your Claude credit. \u201cSet the control mode limit to 300\u201d sets the most it may cost in a month."]),
    ("Timers, reminders, files and costs", "Small things you would reach for your phone for.",
     [("set a 25 minute timer", ""),
      ("remind me at 6 to call mom", "6 means 6 pm. Say morning for am."),
      ("open my downloads folder", ""), ("open the last download", ""),
      ("take a screenshot", "Saved in your Pictures."), ("how much have we spent", "")], []),
    ("Teach it your way", "Tell it once and it keeps to it.",
     [("from now on, play Spotify at 30 percent", ""),
      ("forget that rule", "Drops the last rule you taught."),
      ("undo that", "Puts the last change back: volume, sound output, a moved window."),
      ("try again", "")], []),
    ("What it asks, and what it never does", "When something can't be taken back, the box asks first and waits.",
     [("allowed, allowed", "Your yes. Say anything else and nothing happens.")],
     ["It asks before it sends a chat message, signs you in, agrees to something, or closes work you haven't saved.",
      "With \u201c{wake}\u201d it never deletes, pays, buys, posts in public, or changes a password or security setting.",
      "Emails are only written. You press Send.",
      "In control mode it can also send, post, book, pay and delete, but only after your \u201callowed\u201d. Paying and "
      "deleting for good also need your own saved voice."]),
    ("Your privacy, and what it costs", "", [],
     ["{name} listens for \u201c{wake}\u201d on this PC. Your order, and what is on the screen when the order needs it, go to "
      "Claude with your own key. With an ElevenLabs key, the sound of your order goes there to be written down.",
      control_start.COST]),
    ("Everything you can say", "Search it, or pick a group. Come back any time: say \u201cshow me the tour\u201d or \u201ccommands\u201d.",
     [], []),
]


# One line drawing per step (what it shows, for a screen reader; its shapes), in the style of the invite page's own
# (suite-pack/invite/site.js: same size, same class names; steps 5 and 6 are its drawings).
_BARS = ('<g class="a-blue"><rect x="0" y="7" width="3" height="6" rx="1"/><rect x="6" y="3" width="3" height="14" rx="1"/>'
         '<rect x="12" y="0" width="3" height="20" rx="1"/><rect x="18" y="4" width="3" height="12" rx="1"/></g>')
_CURSOR = '<path class="a-cur" d="M0 0l0 21 5.6-5.4 3.8 8.6 4.8-2.1-3.8-8.5 7.6-.8z"/>'


def _row(y: int, small: str, words: str) -> str:
    return (f'<rect class="a-pill" x="24" y="{y}" width="192" height="32" rx="5"/><g transform="translate(34 {y + 6})">{_BARS}</g>'
            f'<text class="s" x="66" y="{y + 12}">{small}</text><text x="66" y="{y + 25}">{words}</text>')


def _video(y: int, n: int) -> str:
    return (f'<rect class="a-mid" x="40" y="{y}" width="50" height="28" rx="3"/><path class="a-txt" d="M61 {y + 9}l9 5-9 5z"/>'
            f'<rect class="a-mid" x="100" y="{y + 6}" width="{104 - n * 8}" height="6" rx="2"/>'
            f'<rect class="a-mid" x="100" y="{y + 17}" width="{52 + n * 6}" height="5" rx="2"/>'
            f'<circle class="a-blue" cx="40" cy="{y + 5}" r="8"/><text class="n" x="40" y="{y + 8.6}">{n}</text>')


def _never(x: int, shape: str) -> str:
    return (f'<rect class="a-card" x="{x}" y="70" width="56" height="48" rx="4"/><path class="a-line" transform="translate({x + 16} 82)" d="{shape}"/>'
            f'<circle class="a-red" cx="{x + 54}" cy="72" r="8"/><path class="a-tick" d="M{x + 51} 69l6 6M{x + 57} 69l-6 6"/>')


ART: list[tuple[str, str]] = [
    ("Your screen. The small box at the bottom shows your words, then the answer.",
     '<rect class="a-card" x="14" y="6" width="212" height="120" rx="5"/><rect class="a-mid" x="26" y="16" width="92" height="52" rx="3"/>'
     '<rect class="a-mid" x="128" y="16" width="86" height="24" rx="3"/><rect class="a-mid" x="128" y="46" width="60" height="22" rx="3"/>'
     '<path class="a-edge" d="M14 118H226"/><rect class="a-pill" x="50" y="78" width="140" height="34" rx="5"/>'
     '<rect class="a-ring" x="50" y="78" width="140" height="34" rx="5"/>'
     f'<g transform="translate(60 85)">{_BARS}</g><text class="s" x="92" y="91">what time is it</text><text x="92" y="105">It\u2019s 10:42 am</text>'),
    ("The box three times: what it heard, what it is doing, how it ended.",
     _row(8, "Heard", "open calculator") + _row(50, "Doing", "Opening Calculator") + _row(92, "Done", "Opened Calculator.")
     + '<path class="a-check" d="M192 107l5 5 9-11"/>'),
    ("A browser with tabs, a search, a playing video and the volume.",
     '<rect class="a-card" x="18" y="10" width="204" height="112" rx="5"/><rect class="a-blue" x="26" y="16" width="46" height="10" rx="3"/>'
     '<rect class="a-mid" x="76" y="16" width="46" height="10" rx="3"/><rect class="a-mid" x="126" y="16" width="46" height="10" rx="3"/>'
     '<path class="a-edge" d="M18 31H222"/><rect class="a-pill" x="30" y="38" width="180" height="15" rx="7.5"/>'
     '<circle class="a-line" cx="40" cy="45" r="3.2"/><path class="a-line" d="M42.5 47.5l3 3"/><rect class="a-txt" x="52" y="43" width="74" height="5" rx="2"/>'
     '<rect class="a-mid" x="30" y="60" width="92" height="52" rx="3"/><path class="a-on" d="M68 74l20 12-20 12z"/>'
     '<path class="a-line" d="M134 82h5l6-5v18l-6-5h-5z"/><rect class="a-mid" x="152" y="84" width="58" height="4" rx="2"/>'
     '<rect class="a-blue" x="152" y="84" width="20" height="4" rx="2"/><circle class="a-knob" cx="172" cy="86" r="5"/>'),
    ("A list of videos with numbers. The third one is being clicked.",
     '<rect class="a-card" x="24" y="4" width="192" height="124" rx="5"/>' + _video(14, 1) + _video(52, 2) + _video(90, 3)
     + f'<rect class="a-ring" x="30" y="84" width="180" height="40" rx="4"/><g transform="translate(76 104)">{_CURSOR}</g>'),
    ("The box listens while a button in a window is clicked for you.",
     '<rect class="a-card" x="24" y="12" width="150" height="76" rx="4"/><path class="a-edge" d="M24 26H174"/>'
     '<rect class="a-mid" x="36" y="36" width="86" height="6" rx="2"/><rect class="a-mid" x="36" y="48" width="110" height="6" rx="2"/>'
     f'<rect class="a-blue" x="108" y="64" width="52" height="14" rx="3"/><g transform="translate(146 70)">{_CURSOR}</g>'
     f'<rect class="a-pill" x="62" y="100" width="116" height="26" rx="4"/><g transform="translate(72 103)">{_BARS}</g>'
     '<rect class="a-txt" x="102" y="110" width="64" height="5" rx="2"/>'),
    ("A timer running down beside a list with ticks.",
     '<circle class="a-track" cx="66" cy="66" r="42"/><circle class="a-arc" cx="66" cy="66" r="42" stroke-dasharray="176 264" transform="rotate(-90 66 66)"/>'
     '<text class="m" x="66" y="71">25:00</text>'
     + "".join(f'<rect class="a-box" x="130" y="{y}" width="15" height="15" rx="3"/><rect class="a-mid" x="154" y="{y + 4}" width="{w}" height="7" rx="2"/>'
               for y, w in ((30, 66), (58, 50), (86, 60)))
     + '<path class="a-check" d="M133.5 37.5l3 3 5.5-6M133.5 65.5l3 3 5.5-6"/>'),
    ("What you say becomes a rule that is kept, and can be undone.",
     f'<rect class="a-pill" x="12" y="50" width="76" height="32" rx="5"/><g transform="translate(22 56)">{_BARS}</g><rect class="a-txt" x="52" y="63" width="28" height="5" rx="2"/>'
     '<path class="a-go" d="M97 66H117M111 59l7 7-7 7"/><rect class="a-card" x="128" y="22" width="100" height="88" rx="5"/>'
     '<text class="s" x="138" y="38">Your rule</text><text x="138" y="55">Spotify 30%</text><rect class="a-mid" x="138" y="66" width="80" height="4" rx="2"/>'
     '<rect class="a-blue" x="138" y="66" width="24" height="4" rx="2"/><circle class="a-knob" cx="162" cy="68" r="5"/>'
     '<path class="a-line" d="M146 86h14a7 7 0 0 1 0 14h-10M150 81l-5 5 5 5"/><text class="s" x="174" y="96">undo</text>'),
    ("The box asks before it sends. Deleting, paying and passwords are crossed out.",
     f'<rect class="a-pill" x="20" y="10" width="200" height="42" rx="5"/><rect class="a-ring" x="20" y="10" width="200" height="42" rx="5"/><g transform="translate(32 21)">{_BARS}</g>'
     '<text x="64" y="28">Send \u201con my way\u201d to Mom?</text><text class="s" x="64" y="42">Say: allowed, allowed.</text>'
     + _never(20, "M2 5h20M8 5V1h8v4M5 5l1 19h12l1-19M10 10v9M14 10v9") + _never(92, "M0 3h24v18H0zM0 9h24M4 16h6")
     + _never(164, "M3 11h18v13H3zM7 11V6a5 5 0 0 1 10 0v5M12 16v3")),
    ("Your order goes from your PC to Claude, with your own key.",
     f'<rect class="a-card" x="14" y="26" width="88" height="58" rx="4"/><path class="a-edge" d="M58 84v12M40 97h36"/><g transform="translate(47 45)">{_BARS}</g>'
     '<text class="c" x="58" y="116">your PC</text><path class="a-go" d="M112 64H142M136 57l7 7-7 7"/>'
     '<circle class="a-line" cx="118" cy="44" r="5"/><path class="a-line" d="M123 44h15M134 44v5M138 44v4"/>'
     '<rect class="a-card" x="154" y="34" width="72" height="54" rx="4"/><text class="c" x="190" y="65">Claude</text>'
     '<text class="c s" x="127" y="32">your key</text>'),
]


def _tour_html() -> str:
    wake = Path(_wake).stem.replace("_", " ").title()

    def t(s: str) -> str:
        return _esc(whichbrowser.text(s.format(wake=wake, name=wake.split()[-1])))
    out = []
    for i, (title, lead, says, points) in enumerate(TOUR, 1):
        before = f"{wake}, " if i == 1 else ""
        cards = "".join(f'<div><span class="q">{t(before + p)}</span>{f"<p>{t(w)}</p>" if w else ""}</div>' for p, w in says)
        items = "".join(f"<li>{t(p)}</li>" for p in points)
        label, shapes = ART[i - 1] if i <= len(ART) else ("", "")          # the last step is the list itself
        out.append(f'<div class="step{" first" if i == 1 else ""}" hidden><div><div class="count">Step {i} of {len(TOUR)}</div>'
                   f'<h2 tabindex="-1">{t(title)}</h2>' + (f'<p class="lead">{t(lead)}</p>' if lead else "") + "</div>"
                   + (f'<svg class="art" viewBox="0 0 240 132" role="img" aria-label="{_esc(label)}">{shapes}</svg>' if shapes else "")
                   + (f'<div class="more"><div class="try">{cards}</div>' if cards else '<div class="more">')
                   + (f'<ul class="points">{items}</ul>' if items else "") + "</div></div>")
    dots = "".join(f'<button aria-label="{_esc(f"Step {i}: ")}{t(s[0])}"><i></i></button>' for i, s in enumerate(TOUR, 1))
    return (f'<div id="tour">{"".join(out)}</div><div id="bar"><button class="nav" id="skip">Skip the tour</button>'
            f'<div id="dots">{dots}</div><button class="nav" id="back">Back</button>'
            '<button class="nav go" id="next">Next</button></div>')

# His own most-used phrases (data/command_log.jsonl), only for actions that carry
# nothing private (no typed text, messages, emails, tasks or notes).
_MINE_TOOLS = {"media", "spotify_play", "spotify_resume", "netflix_open", "youtube_play",
               "open_app", "window", "volume", "app_control", "phone_scene", "streaming",
               "fast_media", "next_episode", "pick_video", "pick_song", "playlist_song",
               "song_id",
               "commands_page", "clock", "spend", "brief", "appletv", "youtube_search",
               "new_tab", "dictate", "theme", "brightness", "screenshot"}
MINE_MAX = 8


def _mine(path: Path | None = None) -> list[tuple[str, int]]:
    """His most-used phrasings, most used first. Empty until enable() (tests)."""
    if not _enabled:
        return []
    path = path or DATA_DIR / "command_log.jsonl"
    counts: dict[str, int] = {}
    shown: dict[str, str] = {}
    try:
        with open(path, encoding="utf-8") as f:
            for line in f:
                try:
                    r = json.loads(line)
                except ValueError:
                    continue
                tool = r.get("tool")
                if tool == "steps":
                    tool = None
                if tool not in _MINE_TOOLS or not str(r.get("outcome", "")).startswith(
                        "done"):
                    continue
                said = " ".join(str(r.get("heard") or "").split()).strip(" .,!?")
                if not said or len(said.split()) > 8 or titlemask.hid(said):
                    continue
                key = said.lower()
                counts[key] = counts.get(key, 0) + 1
                shown.setdefault(key, said[:1].upper() + said[1:])
    except OSError:
        return []
    top = sorted(counts.items(), key=lambda kv: -kv[1])
    return [(shown[k], n) for k, n in top if n >= 2][:MINE_MAX]


def _tag(note: str) -> str:
    cls = "tag"
    if "allowed" in note:
        cls += " ok"
    elif note == catalog.FIXED:
        cls += " fx"
    return f'<span class="{cls}">{_esc(note)}</span>'


def _card(e: dict) -> str:
    title = e.get("title") or e["action"].replace("_", " ").capitalize()
    text = " ".join([title, e["does"], e["action"], *e["say"], *e["notes"]]).lower()
    first, more = (e["say"][0] if e["say"] else ""), e["say"][1:]
    top = " ".join([title, e["does"], first]).lower()
    mark = ""
    if any("allowed" in n for n in e["notes"]):
        mark = '<span class="mark ok">needs your OK</span>'
    rest = "".join(f'<li class="q">{_esc(p)}</li>' for p in more)
    tags = "".join(_tag(n) for n in e["notes"])
    inner = ((f'<ul class="say">{rest}</ul>' if rest else "")
             + (f'<div class="tags">{tags}</div>' if tags else ""))
    label = (f"{len(more)} more way{'s' if len(more) != 1 else ''} to say it"
             if more else "details")
    extra = f"<details><summary>{label}</summary>{inner}</details>" if inner else ""
    return (f'<article class="card" data-text="{_esc(text)}" data-top="{_esc(top)}">'
            f"<h3>{_esc(title)}{mark}</h3>"
            + (f'<div class="q">{_esc(first)}</div>' if first else "")
            + f'<p class="does">{_esc(e["does"])}</p>{extra}</article>')


def render(modules: dict | None = None) -> str:
    """The whole page. modules: feature modules to merge (default catalog's)."""
    all_e = _entries(modules)
    says = {p for e in all_e for p in e["say"]}
    by: dict[str, list[dict]] = {b: [] for b in catalog.BUCKET_IDS}
    for e in all_e:
        by[e["bucket"]].append(e)
    grouped = {g: [b for b in bs if b in by] for g, _t, _d, bs in GROUPS}
    # A bucket no group names (a new one) still gets shown, in the last group.
    loose = [b for b in catalog.BUCKET_IDS if not any(b in bs for bs in grouped.values())]
    grouped[GROUPS[-1][0]] = grouped[GROUPS[-1][0]] + loose
    n = len(all_e)
    starts = "".join(f'<div class="st"><div class="q">{_esc(p)}</div>'
                     f'<div class="w">{_esc(w)}</div></div>' for p, w in starters(says))
    cool = "".join(f'<div class="cl"><b>{_esc(t)}</b><div class="q">{_esc(p)}</div>'
                   f'<div class="w">{_esc(w)}</div></div>' for t, p, w in cool_ones(says))
    mine = _mine()
    mine_html = ("<h2 class=\"k\">What you say most</h2><div class=\"mine\">"
                 + "".join(f'<span class="q">{_esc(p)}</span>' for p, _c in mine)
                 + "</div>") if mine else ""
    know = "".join(f"<div><b>{_esc(a)}</b> {_esc(b)}</div>" for a, b in KNOW)
    areas, chips = [], ['<a class="chip on" href="#" data-g="" data-name="All">All'
                        f'<span class="n">{n}</span></a>']
    subs = []
    for g, title, desc, _bs in GROUPS:
        bs = grouped[g]
        entries = [e for b in bs for e in by[b]]
        samples = "".join(f'<span class="q">{_esc(whichbrowser.text(x))}</span>' for x in SAMPLES.get(g, ())
                          if _on_page(x, says))
        parts = " · ".join(catalog.short_title(b) for b in bs)
        areas.append(f'<a class="area" href="#{_esc(g)}" data-go="{_esc(g)}"><h3>'
                     f'{_esc(title)}<span>{len(entries)}</span></h3><p>{_esc(desc)}</p>'
                     f'{samples}<div class="parts">{_esc(parts)}</div></a>')
        chips.append(f'<a class="chip" href="#{_esc(g)}" data-g="{_esc(g)}" '
                     f'data-name="{_esc(title)}">{_esc(title)}'
                     f'<span class="n">{len(entries)}</span></a>')
        for b in bs:
            name = catalog.short_title(b)
            subs.append(f'<a class="chip" href="#{_esc(b)}" data-b="{_esc(b)}" '
                        f'data-name="{_esc(name)}" hidden>{_esc(name)}'
                        f'<span class="n">{len(by[b])}</span></a>')
    sections = []
    for g, _t, _d, _bs in GROUPS:
        for b in grouped[g]:
            title = catalog.title_of(b)
            blurb = next((bl for bb, _tt, bl in catalog.buckets() if bb == b), "")
            cards = "".join(_card(e) for e in by[b])
            body = f'<div class="list">{cards}</div>' if cards else \
                '<p class="empty">Nothing here yet: this needs an extra that is not set up on this PC.</p>'
            sections.append(f'<section id="{_esc(b)}"><h2>{_esc(title)}</h2>'
                            f'<p class="blurb">{_esc(blurb)}</p>{body}</section>')
    legend = "".join(f"<dt>{_esc(k)}</dt><dd>{_esc(v)}</dd>" for k, v in catalog.LEGEND)
    group_map = json.dumps({g: grouped[g] for g, *_ in GROUPS})
    page = f"""<!doctype html>
<html lang="en"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>{_esc(PAGE_TITLE)}</title>
<style>{_CSS}</style></head>
<body data-title="{_esc(PAGE_TITLE)}" data-groups="{_esc(group_map)}">{_tour_html()}<div class="wrap">
<header><div class="brand"><div class="blocks"><i></i><i></i><i></i><i></i><i></i><i></i></div>
<h1>Jarvis commands</h1></div>
<p class="lead">{_esc(LEAD)}</p>
<p class="sub">Start with the ten below, then see <a class="jump" href="#cool"
onclick="document.getElementById('cool').scrollIntoView();return false">the clever ones</a>.
Everything else is grouped by what you want to do; search finds any command by its
words.</p>
<button class="go" id="take">Take the tour</button>
<p class="count">{n} commands in {len(GROUPS)} areas</p></header>
<div id="intro">
<h2 class="k">Try these first</h2><div class="start">{starts}</div>
<h2 class="k" id="cool">Things you might not know it can do</h2>
<div class="cool">{cool}</div>
{mine_html}
<h2 class="k">Good to know</h2><div class="know">{know}</div>
<h2 class="k">What Jarvis can do</h2><div class="areas">{''.join(areas)}</div>
</div>
<div class="tools"><input id="q" type="search" placeholder="Search: spotify, screen, timer, \
whatsapp, volume..." aria-label="Search the commands" autocomplete="off">
<nav class="chips">{''.join(chips)}</nav><nav class="sub-chips">{''.join(subs)}</nav></div>
<main>{''.join(sections)}<p class="none" id="none">No command matches that. Say it anyway:
Jarvis understands more than this list.</p></main>
<dl class="legend"><dt>Labels</dt><dd>What the small labels mean.</dd>{legend}
<dt>During a game</dt><dd>Everything still works through Claude; only the local backup
brain stays off.</dd></dl>
</div><script>{_JS}</script></body></html>
"""
    return page


LEAD = "Say 'Hey Jarvis', then ask in your own words. The phrases here are examples."


def write(path: Path | None = None, text: str | None = None) -> Path:
    """Write the page (text: already rendered) and return its path."""
    path = Path(path or FILE)
    save_text(path, text if text is not None else render())
    return path


def summary() -> str:
    """Counts per bucket, for logs and checks."""
    counts: dict[str, int] = {}
    for e in catalog.entries():
        counts[e["bucket"]] = counts.get(e["bucket"], 0) + 1
    return json.dumps(counts)


def main() -> None:
    """Nova's window: "Take the tour". shortcut: the optional links are off in this process, so their commands are missing
    until the page is next opened by voice; ask the running Jarvis to open it if friends start using those links."""
    from .config import load_config
    cfg = load_config()
    whichbrowser.setup(cfg)
    enable(cfg.get("commands_page"), browser=cfg["general"]["browser"], wake=cfg["wake"]["model"])
    print(plan("commands_page", {"bucket": "tour"}).run())


if __name__ == "__main__":
    main()
