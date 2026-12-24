"""'Hey Jarvis, tell me all commands' (design note): a local page in Brave
with every command, in buckets, filterable ("show me Spotify commands" opens it on the
music bucket).

- `match(text, alt)`: the fixed phrases -> ("commands_page", {"bucket": "" | id}).
- `plan(name, args)`: writes the page (data/commands.html, only when its content
  changed) and opens file:///.../commands.html#<bucket> in Brave.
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

from . import catalog, titlemask, whichbrowser
from .config import DATA_DIR

log = logging.getLogger("jarvis.commands_page")

ACTIONS = frozenset({"commands_page"})
FILE = DATA_DIR / "commands.html"
PAGE_TITLE = "Jarvis commands"
DEFAULTS = {"enabled": True}

_enabled = False
_opener: Callable[[str, str], object] | None = None
_cfg: dict = {}


def enable(cfg: dict | None = None, opener: Callable[[str, str], object] | None = None,
           browser: str | None = None) -> None:
    """cfg: the [commands_page] section. opener(url, title): opens a page (tests fake
    it); default: browser.open_page with the [general] browser passed as `browser`."""
    global _enabled, _opener, _cfg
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
]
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
          "latest", "advanced", "great", "nice", "awesome", "easy", "important", "common",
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
    return f"{PAGE_TITLE} \u00b7 {catalog.short_title(bucket)}" if bucket else \
        f"{PAGE_TITLE} \u00b7 All"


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
    return f"Opened the {catalog.short_title(bucket)} commands."


def plan(name: str, args: dict | None = None):
    if name not in ACTIONS:
        return None
    from .tools import Plan, ToolError
    bucket = str((args or {}).get("bucket") or "").strip().lower()
    if bucket and bucket not in catalog.BUCKET_IDS:
        raise ToolError(f"There's no {bucket} section on the commands page.")
    label = "Commands" + (f"  \u00b7  {catalog.short_title(bucket)}" if bucket else "")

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
             "saare commands dikhao"],
     "does": "Opens this page in Brave, on one section when you name it.",
     "notes": ["Hindi works"]},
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
.wrap{max-width:1100px;margin:0 auto;padding:28px 16px 64px}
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
@media (max-width:560px){h1{font-size:21px}.list,.areas,.start,.cool{grid-template-columns:1fr}
.wrap{padding:18px 16px 48px}}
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
document.title=base+' \\u00b7 '+(w.b?names[w.b]:w.g?names[w.g]:'All');}
function go(h){cur=h||'';try{history.replaceState(null,'',h?'#'+h:location.pathname);}catch(e){}
apply();var t=document.querySelector('.tools');
if(h&&t)window.scrollTo(0,t.offsetTop);else if(!h)window.scrollTo(0,0);}
chips.concat(subs).forEach(function(c){c.addEventListener('click',function(ev){
ev.preventDefault();go(c.getAttribute('data-g')!==null?c.getAttribute('data-g'):
c.getAttribute('data-b'));});});
[].slice.call(document.querySelectorAll('a.area')).forEach(function(a){
a.addEventListener('click',function(ev){ev.preventDefault();go(a.getAttribute('data-go'));});});
q.addEventListener('input',apply);
window.addEventListener('hashchange',function(){cur=null;apply();});
apply();
if(location.hash){var t=document.querySelector('.tools');if(t)window.scrollTo(0,t.offsetTop);}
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
    ("plan", "Tasks, timers and your agents", "Timers, reminders, routines, the Guardian, "
     "stocks and Second Brain.", ("timers", "agents")),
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

# Starters and clever ones that only work with an optional link (a phone IR setup, the
# author's own agents). The page shows them only when that link is on, so a new user's
# first ten all work; FILL_STARTERS take their places.
NEEDS = {"open popcorn": "phoneir", "what's next": "guardian",
         "what did my agents do today": "guardian"}
# First the ones that work on any PC (one screen, no Spotify); the screen move last.
FILL_STARTERS: list[tuple[str, str]] = [
    ("what time is it", "The PC's clock, with no AI call."),
    ("remind me in 20 minutes to check the oven", "A reminder in the box."),
    ("volume 30", "Sets the PC's volume."),
    ("move Brave to my second monitor", "Moves the window to that screen."),
]


def _link_on(phrase: str) -> bool:
    name = NEEDS.get(phrase)
    if not name:
        return True
    try:
        import importlib
        return bool(importlib.import_module(f"{__package__}.{name}").enabled())
    except Exception:
        return False


def starters() -> list[tuple[str, str]]:
    """STARTERS whose link is on, topped up from FILL_STARTERS to the same count."""
    shown = [s for s in STARTERS if _link_on(s[0])]
    fill = [f for f in FILL_STARTERS if f[0] not in {p for p, _w in shown}]
    return [(whichbrowser.text(p), whichbrowser.text(w))
            for p, w in shown + fill[:len(STARTERS) - len(shown)]]


def cool_ones() -> list[tuple[str, str, str]]:
    return [tuple(whichbrowser.text(x) for x in c) for c in COOL if _link_on(c[1])]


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
    ("'Allowed, allowed' is your OK.", "Messages and account actions wait for it. Deleting, "
                                       "money and passwords are never done by voice."),
]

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
    all_e = catalog.entries(modules=modules)
    by: dict[str, list[dict]] = {b: [] for b in catalog.BUCKET_IDS}
    for e in all_e:
        by[e["bucket"]].append(e)
    grouped = {g: [b for b in bs if b in by] for g, _t, _d, bs in GROUPS}
    # A bucket no group names (a new one) still gets shown, in the last group.
    loose = [b for b in catalog.BUCKET_IDS if not any(b in bs for bs in grouped.values())]
    grouped[GROUPS[-1][0]] = grouped[GROUPS[-1][0]] + loose
    n = len(all_e)
    starts = "".join(f'<div class="st"><div class="q">{_esc(p)}</div>'
                     f'<div class="w">{_esc(w)}</div></div>' for p, w in starters())
    cool = "".join(f'<div class="cl"><b>{_esc(t)}</b><div class="q">{_esc(p)}</div>'
                   f'<div class="w">{_esc(w)}</div></div>' for t, p, w in cool_ones())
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
        samples = "".join(f'<span class="q">{_esc(whichbrowser.text(x))}</span>' for x in SAMPLES.get(g, ()))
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
                '<p class="empty">Nothing here yet. These commands are being built.</p>'
            sections.append(f'<section id="{_esc(b)}"><h2>{_esc(title)}</h2>'
                            f'<p class="blurb">{_esc(blurb)}</p>{body}</section>')
    legend = "".join(f"<dt>{_esc(k)}</dt><dd>{_esc(v)}</dd>" for k, v in catalog.LEGEND)
    group_map = json.dumps({g: grouped[g] for g, *_ in GROUPS})
    page = f"""<!doctype html>
<html lang="en"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>{_esc(PAGE_TITLE)}</title>
<style>{_CSS}</style></head>
<body data-title="{_esc(PAGE_TITLE)}" data-groups="{_esc(group_map)}"><div class="wrap">
<header><div class="brand"><div class="blocks"><i></i><i></i><i></i><i></i><i></i><i></i></div>
<h1>Jarvis commands</h1></div>
<p class="lead">{_esc(LEAD)}</p>
<p class="sub">Start with the ten below, then see <a class="jump" href="#cool"
onclick="document.getElementById('cool').scrollIntoView();return false">the clever ones</a>.
Everything else is grouped by what you want to do; search finds any command by its
words.</p>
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
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".tmp")
    tmp.write_text(text if text is not None else render(), encoding="utf-8")
    tmp.replace(path)
    return path


def summary() -> str:
    """Counts per bucket, for logs and checks."""
    counts: dict[str, int] = {}
    for e in catalog.entries():
        counts[e["bucket"]] = counts.get(e["bucket"], 0) + 1
    return json.dumps(counts)
