"""Prime Video and JioHotstar in Brave by their known states, like jarvis.netflix_flow
(design note: "Just like how you have kind of automated Netflix ... Similarly,
you can also fix things like Prime Video, Hotstar ... Rest should run on the browser
itself"; earlier: "The goal was to make it fast and also kind of, you know,
pre-recorded sort of").

Brave gives UI Automation no page content (the author's private notes, Mistakes), so what Jarvis can
read cheaply is the tab's address, its title and Windows' media list; a page button can
only be reached by Windows' own OCR (CPU, free, the helper jarvis.labels uses) and a
click at the spot it read, or by the eyes (paid, slow) as the last try.

The states, from the address (page(site, url)):
  Prime Video (primevideo.com, amazon.*/gp/video/):
    browse   /storefront, /, a collection or genre page
    search   /search/...?phrase=<words>
    details  /detail/<id> or /dp/<id> (amzn1.dv.gti... or an ASIN); seen 2026-11-21 20:51:
             primevideo.com/dp/amzn1.dv.gti.2f5a750f-...?ref_=atv_cf_strg_wb, title
             "Prime Video: HUNGER GAMES, THE: CATCHING FIRE"
    watch    a details address with autoplay=1 (Prime's player opens over that page)
    never    sign-in (/ap/), account, settings, profiles, payment, subscriptions...
  JioHotstar (hotstar.com, jiohotstar.com):
    browse   /in/home, /in/movies, /in/tv...
    search   /in/explore?search_query=<words> (or /search)
    details  /in/movies/<slug>/<id>, /in/shows/<slug>/<id>
    watch    the same addresses ending in /watch
    never    login, profiles, subscribe, paywall, plans, payment, account, settings...

What each request does (all checked; "terminate" stops every wait and every click):
  "play Prime Video" / "resume Hotstar" (resume): a player Windows lists: paused ->
     browser.play_session (its tab, Windows' play, its space key, then the eyes);
     playing -> said so. No player listed: the site's tab is shown and read:
     watch -> a moment for a player that starts by itself, then the player's centre is
     clicked (after an OCR look: never on a profile, sign-in, plan or payment screen;
     "Continue watching" when it asks), checked by the media list or Brave's sound;
     details -> OCR finds the page's own play button (Resume / Continue watching first,
     then Play / Watch Now, then Start over; never Trailer, Watchlist, Rent, Buy,
     Subscribe, a trial or a channel) and clicks it, checked; Prime's autoplay address
     or Hotstar's /watch next; the eyes last. Browse / search -> "Which show?" (his
     answer plays that title). No tab -> the site's home opens and asks the same.
  "play X on Prime Video" (play): a title learned before opens straight to its player
     (Prime: details?autoplay=1, Hotstar films: /watch) or its page; else the site's
     search for X opens (in the site's open tab, else a new one: browser.open_page
     reuse, 2026-11-27), OCR reads the results for the best title match and
     clicks it, its details page is noted (title -> link, data/streaming_links.json) and
     its play button pressed as above; no match -> the eyes look (paid, then learned).
  "open X on Hotstar" (open): the same, but it stops on the title's page.
  "search Prime Video for X" / "type X on Hotstar" (search): the site's search results
     for X in the site's tab (a new one when none is open); nothing plays. A bare
     "type X" is jarvis.typer's (the page's own search box).
Jarvis's own tools add full screen after a start (tools._then_full_screen ->
browser.player_full_screen).
"Who's watching?" (by address or OCR, 2026-11-22) goes to jarvis.profiles: his saved
profile is clicked (checked) and the request goes on or runs again, else he is asked which
one (build_plan wraps every plan with profiles.wrap).

Everything that touches the world goes through a Desktop (the real one below); tests pass
a fake one. It is also a feature module (jarvis.extras): ACTIONS {"streaming"}, match /
asks (fixed phrases, both sites), plan, COMMANDS, DEFAULTS, enable. Not a Claude tool.
"""
from __future__ import annotations

import ctypes
import difflib
import json
import logging
import re
import threading
import time
import urllib.parse
from ctypes import wintypes
from dataclasses import dataclass, field
from pathlib import Path

from . import whichbrowser
from .netflix_flow import another_title

log = logging.getLogger("jarvis")
user32 = ctypes.windll.user32

POLL_S = 0.15            # how often the media list is read while waiting
CONFIRM_S = 0.3          # still playing this much later
SWITCH_WAIT_S = 0.5      # a background tab just shown: a moment for a player to appear
ASLEEP_WAIT_S = 4.0      # a tab Brave put to sleep reloads when shown
CHECK_S = 2.0            # after a click on the player's centre
START_S = 6.0            # after a click on a title page's Play: the player loads first
AUTOPLAY_WAIT_S = 5.0    # a player address Jarvis opened usually starts by itself
PAGE_WAIT_S = 6.0        # a page Jarvis opened: Brave in front showing the site
LOAD_S = 6.0             # a page's words (results, buttons) have this long to show up
LOOK_EVERY_S = 0.5       # OCR again this often while a page loads
NAV_WAIT_S = 5.0         # after a click on a result: the address turns to its page
URL_EVERY_S = 0.6        # while waiting, the address is read this often
CLICKS = 2               # clicks before the eyes look
STOPPED = "I stopped."   # the stop word or his own click: never None (no full screen)
SOUND = 0.003            # Brave louder than this counts as playing (after a click)
MARK_LINGER_S = 2.5      # Brave's "Audio playing" tab mark stays ~2 s after a pause


@dataclass(frozen=True)
class Site:
    key: str             # "prime" | "hotstar" (control.py / browser.py names)
    name: str            # how the box names it
    home: str
    session: str         # jarvis.media's Session.site word / tools._then_full_screen's


SITES = {
    "prime": Site("prime", "Prime Video", "https://www.primevideo.com", "prime video"),
    "hotstar": Site("hotstar", "JioHotstar", "https://www.hotstar.com", "hotstar"),
}


@dataclass(frozen=True)
class Page:
    kind: str            # watch | details | search | browse | never | other | none
    id: str = ""         # the title's id (watch, details)
    url: str = ""
    site: str = ""


# ---- addresses ------------------------------------------------------------------------

_PRIME = re.compile(r"^(?:https?://)?(?:www\.)?primevideo\.com(?P<rest>[/?#].*)?$", re.I)
_AMAZON = re.compile(r"^(?:https?://)?(?:www\.)?(?P<host>amazon\.(?:in|com|co\.uk|de|ca|com\.au|"
                     r"co\.jp|fr|it|es))/(?:[^?#]*/)?gp/video(?P<rest>[/?#].*)?$", re.I)
_HOTSTAR = re.compile(r"^(?:https?://)?(?:www\.)?(?P<host>(?:jio)?hotstar\.com)"
                      r"(?P<rest>[/?#].*)?$", re.I)
# Prime's never pages (browser._PRIME_NEVER plus the profile picker), checked on the path
# without its /ref=... tracking parts and without the title's id.
_PRIME_NEVER = re.compile(r"account|settings|signin|sign-in|/ap/|logout|signout|subscri|"
                          r"payment|purchase|/buy|cart|checkout|order|wallet|/pin|parental|"
                          r"manage|billing|password|signup|join|redeem|gift|offer|profile",
                          re.I)
_HOTSTAR_NEVER = re.compile(r"subscri|paywall|payment|plans?\b|account|settings|login|logout|"
                            r"signin|sign-in|parental|manage|billing|upgrade|checkout|redeem|"
                            r"offer|profile|onboarding|password|/pin\b", re.I)
_PRIME_ID = re.compile(r"/(?:detail|dp)/(?P<id>[A-Za-z0-9][A-Za-z0-9.\-]{5,})", re.I)
_HOTSTAR_TITLE = re.compile(r"^/(?:[a-z]{2}/)?(?:[a-z]{2}/)?(?P<kind>movies|shows|tv)/"
                            r"[^/?#]+/(?P<id>\d{4,})(?:/|$)", re.I)
_EPISODE = re.compile(r"(?i)\b(?:season|episode|ep)\b|\bs\d{1,2}\s*e\d{1,3}\b")


def _split(rest: str | None) -> tuple[str, str]:
    """(path, query) of what follows the host."""
    head = (rest or "/").partition("#")[0]
    path, _, query = head.partition("?")
    return path or "/", query


def _hotstar_probe(path: str) -> str:
    """The path with a title's words taken out ("the-accountant", "the-offer"), so only
    the site's own parts are checked for never-words."""
    parts = path.split("/")
    for i, part in enumerate(parts):
        if part.lower() in ("movies", "shows", "tv", "sports", "channels"):
            return "/".join(parts[:i + 1] + [p if p.isdigit() or p.lower() == "watch"
                                             else "x" for p in parts[i + 1:]])
    return path


def page(site: str, url: str | None) -> Page:
    """Which state an address shows on that site ("prime" / "hotstar"). "never": a page
    nothing may click on (sign-in, profiles, account, plans, payment)."""
    u = (url or "").strip()
    if not u:
        return Page("none", site=site)
    if site == "prime":
        m = _PRIME.match(u) or _AMAZON.match(u)
        if not m:
            return Page("other", url=u, site=site)
        path, query = _split(m.group("rest"))
        clean = re.sub(r"/ref=[^/]*", "", path)
        probe = _PRIME_ID.sub("/detail/", clean)
        if _PRIME_NEVER.search(probe):
            return Page("never", url=u, site=site)
        idm = _PRIME_ID.search(clean)
        if idm:
            auto = re.search(r"(?:^|&)autoplay=1(?:&|$)", query)
            return Page("watch" if auto else "details", idm.group("id"), u, site)
        if re.match(r"^/(?:region/[a-z]{2}/)?(?:-/[a-z]{2}(?:_[a-z]{2})?/)?search\b", clean,
                    re.I) or re.search(r"(?:^|&)phrase=", query):
            return Page("search", url=u, site=site)
        return Page("browse", url=u, site=site)
    if site == "hotstar":
        m = _HOTSTAR.match(u)
        if not m:
            return Page("other", url=u, site=site)
        path, query = _split(m.group("rest"))
        if _HOTSTAR_NEVER.search(_hotstar_probe(path)):
            return Page("never", url=u, site=site)
        tm = _HOTSTAR_TITLE.match(path)
        if re.search(r"/watch/?$", path):
            ids = re.findall(r"/(\d{4,})(?=/)", path + "/")
            return Page("watch", ids[-1] if ids else "", u, site)
        if tm:
            return Page("details", tm.group("id"), u, site)
        if re.match(r"^/(?:[a-z]{2}/)?(?:explore|search)\b", path, re.I) or \
                re.search(r"(?:^|&)(?:search_query|q)=", query):
            return Page("search", url=u, site=site)
        return Page("browse", url=u, site=site)
    return Page("other", url=u, site=site)


def site_of(url: str | None) -> str | None:
    """"prime" / "hotstar" for an address of either site, else None."""
    for s in SITES:
        if page(s, url).kind not in ("other", "none"):
            return s
    return None


def search_url(site: str, query: str) -> str:
    q = urllib.parse.quote_plus(" ".join(str(query or "").split()))
    if site == "prime":
        return f"https://www.primevideo.com/search/ref=atv_nb_sr?phrase={q}&ie=UTF8"
    return f"https://www.hotstar.com/in/explore?search_query={q}"


def details_url(p: Page) -> str:
    """The title's page, without tracking parts or the player: what is remembered."""
    u = (p.url or "").strip()
    if not u:
        return ""
    if not re.match(r"^https?://", u, re.I):
        u = "https://" + (u if u.lower().startswith("www.") else "www." + u)
    base = u.partition("?")[0].partition("#")[0]
    if p.site == "prime":
        base = re.sub(r"/ref=[^/]*", "", base)
    else:
        base = re.sub(r"/watch/?$", "", base)
    return base.rstrip("/")


def watch_url(p: Page) -> str | None:
    """The address that opens the title's player straight away, or None: Prime's
    details?autoplay=1 (its own Play button goes there), a Hotstar film's /watch. A
    Hotstar show has no such address (its page's button picks the episode)."""
    base = details_url(p)
    if not base:
        return None
    if p.site == "prime":
        return base + "?autoplay=1"
    if p.site == "hotstar" and re.search(r"/movies/", base, re.I):
        return base + "/watch"
    return None


def blocked_message(site: str, url: str) -> str:
    """What the box says on a page Jarvis never clicks on."""
    name = SITES[site].name
    path = (url or "").partition("?")[0].lower()
    if "profile" in path or "onboarding" in path:
        return f"{name} is asking who's watching. Pick your profile, then ask me again."
    if re.search(r"login|signin|sign-in|/ap/|signup", path):
        return f"{name} wants you to sign in first. Do that there, then ask me again."
    return (f"{name} is on one of its account, plan or payment pages, which I don't touch. "
            "Start it there.")


def tab_asleep(tab) -> bool:
    from .netflix_flow import tab_asleep as asleep
    return asleep(tab)


def wait_after_switch(tab) -> float:
    return ASLEEP_WAIT_S if tab_asleep(tab) else SWITCH_WAIT_S


# ---- what OCR read ----------------------------------------------------------------------

def _norm_line(text: str) -> str:
    t = str(text or "").lower().replace("’", "'").replace("‘", "'")
    t = re.sub(r"[^a-z0-9'()&:,.\-+$₹ ]+", " ", t)
    return " ".join(t.split())


_GATE = re.compile(r"who\W{0,2}s?\s*watching|manage\s*profiles?|add\s*(?:a\s*|new\s*)?profile|"
                   r"edit\s*profiles?|(?:choose|select|switch)\s*(?:a\s*|your\s*)?profiles?")
_SIGNIN = re.compile(r"\bsign\s?in\b|\blog\s?in\b|enter (?:your )?(?:mobile|phone|email)|"
                     r"\botp\b|one.time password|\bpassword\b|verify (?:your )?(?:number|mobile|"
                     r"account|age)|parental (?:pin|control)|enter (?:your |the )?pin\b")
_ACCOUNT = re.compile(r"(?:choose|select|pick) (?:a |your )?plan|upgrade (?:your )?(?:plan|"
                      r"subscription|membership)|(?:subscription|membership|plan) (?:has )?"
                      r"(?:expired|ended)|renew (?:your )?(?:plan|subscription|membership)|"
                      r"complete (?:your )?payment|payment (?:failed|method|details|pending|"
                      r"declined)|\bpay now\b|update (?:your )?payment|too many (?:devices|"
                      r"screens|streams|videos|people)|streaming too many|device limit|"
                      r"maximum (?:number of )?(?:devices|screens|streams)")
# A button's words: the play action, then only an episode, a time left or "now". Windows
# OCR reads "S1 E3" as "Sl E3" (made-up page, 2026-11-21): l, i, o and | count as digits
# there. Anything else after the action (Trailer, a price, a sentence) is not a button.
_HEADS = [
    (3, ("resume watching", "resume playing", "resume", "continue watching",
         "continue playing", "keep watching")),
    (2, ("play now", "play latest episode", "play first episode", "play episode",
         "play live", "play", "watch now", "watch free", "watch for free",
         "watch latest episode", "watch first episode", "watch latest", "watch episode",
         "watch live", "start watching", "watch")),
    (1, ("start over", "play from the beginning", "play from beginning",
         "play from the start", "play from start", "watch from the beginning",
         "watch from beginning", "restart", "play again", "watch again")),
]
_D = r"[\dlio|]"
_TAIL_WORD = re.compile(rf"^(?:s{_D}{{1,2}}(?:e{_D}{{1,3}})?|e{_D}{{1,3}}|ep|episode|season|"
                        rf"{_D}{{1,3}}|\d{{1,3}}(?:h|hr|hrs|m|min|mins)|h|hr|hrs|hour|hours|"
                        rf"m|min|mins|minutes?|left|remaining|now)$")


def _tail_ok(rest: str) -> bool:
    words = [w.strip("()[],.:;-") for w in rest.split()]
    words = [w for w in words if w]
    return len(words) <= 6 and all(_TAIL_WORD.match(w) for w in words)
_MONEY = re.compile(r"\brent\b|\bbuy\b|subscri|\btrial\b|\bjoin\b|upgrade|\bplans?\b|"
                    r"\bprice\b|\bpay\b|\bpaid\b|₹|\$|\brs\.? ?\d|\binr\b|with prime|"
                    r"with a free|\bchannel\b|purchase|\boffer\b|premium|\bsuper\b")
_MONEY_BTN = re.compile(r"^(?:rent|buy|subscribe (?:to|&|and) (?:watch|\w+)|watch with|"
                        r"start (?:your )?(?:\w+[- ]day )?free trial|join prime|upgrade to|"
                        r"get (?:prime|premium|super)|try (?:it )?free)\b")
_NOT_TITLE = re.compile(r"\b(?:results?|search(?:ed|ing)?|showing|did you mean|suggestions?|"
                        r"related searches)\b")
_STOP_WORDS = {"the", "a", "an", "of", "and", "part"}
_ROMAN = {"ii": "2", "iii": "3", "iv": "4", "v": "5", "vi": "6", "vii": "7", "viii": "8"}


@dataclass
class Verdict:
    kind: str                          # gate | signin | account | money | button |
    point: tuple | None = None         # title | centre | none | error | stopped
    text: str = ""
    message: str = ""


REFUSALS = ("gate", "signin", "account", "money")


def _box(words) -> tuple[int, int, int, int] | None:
    ws = [w for w in words or [] if isinstance(w, (list, tuple)) and len(w) >= 5]
    if not ws:
        return None
    return (min(w[1] for w in ws), min(w[2] for w in ws),
            max(w[1] + w[3] for w in ws), max(w[2] + w[4] for w in ws))


def _lines(lines) -> list[dict]:
    return [ln for ln in lines or [] if isinstance(ln, dict)]


def refusal(site: str, lines) -> Verdict | None:
    """A screen nothing may be clicked on (a design rule): "Who's watching?", a sign-in, a plan,
    payment or too-many-devices message. None when there is none."""
    name = SITES[site].name
    text = " ".join(_norm_line(ln.get("t", "")) for ln in _lines(lines))
    if _GATE.search(text):
        return Verdict("gate", message=f"{name} is asking who's watching. Pick your profile, "
                                       "then ask me again.")
    if _SIGNIN.search(text):
        return Verdict("signin", message=f"{name} wants you to sign in first. Do that there, "
                                         "then ask me again.")
    if _ACCOUNT.search(text):
        return Verdict("account", message=f"{name} is showing an account, plan or payment "
                                          "message, which I don't click through. Look at it "
                                          "there.")
    return None


def _button_rank(text: str) -> int:
    """3 resume / continue, 2 play / watch now, 1 start over, 0 not a play button. A line
    with a money word is never one (Rent, Buy, Subscribe to watch, Watch with a trial)."""
    t = _norm_line(text)
    if not t or _MONEY.search(t):
        return 0
    tries = [t]
    first, _, rest = t.partition(" ")
    if rest and (len(first) <= 2 or not re.search(r"[a-z0-9]", first)):
        tries.append(rest)                  # the play icon read as "D", ">" or "I>"
    best = 0
    for x in tries:
        x = x.strip(" ,:.-")
        for rank, heads in _HEADS:
            for h in heads:
                if x.startswith(h) and (len(x) == len(h) or not x[len(h)].isalnum()) and \
                        _tail_ok(x[len(h):]):
                    best = max(best, rank)
    return best


def play_button(lines, region) -> tuple[tuple[int, int], str] | None:
    """The page's own play button (screen point, its words): Resume / Continue watching
    first, then Play / Watch Now, then Start over; the highest one of the best kind."""
    best = None
    for ln in _lines(lines):
        rank = _button_rank(ln.get("t", ""))
        box = _box(ln.get("w"))
        if not rank or box is None:
            continue
        key = (rank, -box[1], -box[0])
        if best is None or key > best[0]:
            point = (region[0] + (box[0] + box[2]) // 2, region[1] + (box[1] + box[3]) // 2)
            best = (key, point, str(ln.get("t", "")))
    return (best[1], best[2]) if best else None


def money_only(lines) -> bool:
    """The page offers its title only for money (Rent, Buy, Subscribe to watch, a trial)."""
    for ln in _lines(lines):
        t = _norm_line(ln.get("t", ""))
        first, _, rest = t.partition(" ")
        for x in (t, rest if rest and len(first) <= 2 else ""):
            if x and _MONEY_BTN.match(x):
                return True
        if _MONEY.search(t) and re.search(r"\b(?:play|watch|resume|stream)\b", t):
            return True
    return False


def _tokens(text: str) -> list[str]:
    t = str(text or "").lower().replace("’", "'").replace("&", " and ")
    t = re.sub(r"'s\b", "s", t).replace("'", "")
    out = []
    for w in re.findall(r"[a-z0-9]+", t):
        w = _ROMAN.get(w, w)
        if w not in _STOP_WORDS:
            out.append(w)
    return out


def _same_word(a: str, b: str) -> bool:
    if a == b:
        return True
    if len(a) >= 4 and len(b) >= 4:
        return difflib.SequenceMatcher(None, a, b).ratio() >= 0.8
    return False


def _segments(lines) -> list[tuple[list, tuple]]:
    """OCR lines cut where the gap between words is wide (two cards' titles side by side
    read as one line): [(words, box)]."""
    out = []
    for ln in _lines(lines):
        ws = sorted([w for w in ln.get("w") or [] if isinstance(w, (list, tuple)) and
                     len(w) >= 5], key=lambda w: w[1])
        if not ws:
            continue
        h = max(1, sum(w[4] for w in ws) / len(ws))
        cur = [ws[0]]
        for w in ws[1:]:
            prev = cur[-1]
            if w[1] - (prev[1] + prev[3]) > 2.0 * h:
                out.append((cur, _box(cur)))
                cur = [w]
            else:
                cur.append(w)
        out.append((cur, _box(cur)))
    return out


def _below(a: tuple, b: tuple) -> bool:
    """Segment box b sits right under a (a title on two lines of one card)."""
    h = max(1, a[3] - a[1])
    if not (0 <= b[1] - a[3] <= 1.6 * h):
        return False
    overlap = min(a[2], b[2]) - max(a[0], b[0])
    return overlap >= 0.3 * max(1, min(a[2] - a[0], b[2] - b[0]))


def title_spot(lines, region, title: str, skip_top: float = 0.08) \
        -> tuple[tuple[int, int], str, float] | None:
    """Where OCR read the asked title among the search results: (screen point, the
    words, score), else None. A title's words may sit on one line or two (artwork); the
    page's own "Results for ..." heading and anything in the top `skip_top` of the region
    (the search box with his words in it) don't count."""
    want = _tokens(title)
    if not want:
        return None
    segs = _segments(lines)
    top = region[1] + int(skip_top * (region[3] - region[1]))
    cands = []
    for i, (ws, box) in enumerate(segs):
        group, gbox = list(ws), box
        cands.append((group, gbox))
        for ws2, box2 in segs[i + 1:i + 6]:
            if _below(gbox, box2):
                group = group + list(ws2)
                gbox = (min(gbox[0], box2[0]), gbox[1], max(gbox[2], box2[2]), box2[3])
                cands.append((group, gbox))
    best = None
    for group, gbox in cands:
        text = " ".join(str(w[0]) for w in group)
        if _NOT_TITLE.search(text.lower()) or region[1] + gbox[1] < top:
            continue
        have = _tokens(text)
        if not have:
            continue
        hit_want = sum(1 for w in want if any(_same_word(w, h) for h in have))
        hit_have = sum(1 for h in have if any(_same_word(h, w) for w in want))
        cov, prec = hit_want / len(want), hit_have / len(have)
        # All of a short title's words, most of a long one's; and few other words: "Dark"
        # is never "The Dark Knight", "Hunger Games" never "... Catching Fire".
        need = 1.0 if len(want) <= 2 else 0.75
        exact = 1.0 if len(want) == 1 else 0.66 if len(want) == 2 else 0.5
        if cov < need or prec < exact:
            continue
        score = cov + 0.5 * prec
        key = (round(score, 3), -gbox[1], -gbox[0])
        if best is None or key > best[0]:
            point = (region[0] + (gbox[0] + gbox[2]) // 2, region[1] + (gbox[1] + gbox[3]) // 2)
            best = (key, point, text, score)
    return (best[1], best[2], best[3]) if best else None


def judge(site: str, lines, region, kind: str, title: str = "") -> Verdict:
    """What to do on what OCR read: a refusal, the play button (details), the title
    (search), "Continue watching" or the centre (watch), else "none"."""
    no = refusal(site, lines)
    if no is not None:
        return no
    if kind == "search":
        hit = title_spot(lines, region, title)
        return Verdict("title", hit[0], hit[1]) if hit else Verdict("none")
    hit = play_button(lines, region)
    if kind == "watch":
        # A player shows icons, not words: a "Continue watching" question or a title
        # page's own Play / Resume (the player didn't open over it) wins; else the
        # player's middle (what the eyes clicked on Netflix every time).
        if hit is not None and _button_rank(hit[1]) >= 2:
            return Verdict("button", hit[0], hit[1])
        cx, cy = (region[0] + region[2]) // 2, (region[1] + region[3]) // 2
        return Verdict("centre", (cx, cy))
    if hit is not None:
        return Verdict("button", hit[0], hit[1])
    if money_only(lines):
        name = SITES[site].name
        return Verdict("money", message=f"{name} offers this one only to rent, buy or "
                                        "subscribe. I don't do that; look at it there.")
    return Verdict("none")


# ---- the real world -------------------------------------------------------------------

def _session_site(s) -> str | None:
    """"prime" / "hotstar" for a browser media session of that site, else None, by
    jarvis.sites' strict shapes (Prime's own session is "Prime Video: <TITLE>" with no
    artist; a YouTube video named "... | Prime Video" carries its channel, so it isn't)."""
    if not getattr(s, "browser", False):
        return None
    from . import sites
    return sites.of_session(getattr(s, "title", ""), getattr(s, "artist", ""),
                            among=tuple(SITES))


def _title_site(title: str | None) -> str | None:
    """"prime" / "hotstar" for a Brave window or tab title of that site (jarvis.sites)."""
    from . import sites
    return sites.of_title(title, among=tuple(SITES))


class Desktop:
    """Brave, Windows' media list, OCR and the mouse, for real. Each method looks up the
    function it uses when called, so tests that patch browser.* / control.* reach here."""

    def clock(self) -> float:
        return time.monotonic()

    def sleep(self, s: float) -> None:
        time.sleep(s)

    def say(self, status: str, text: str) -> None:
        from . import progress
        progress.say(status, text)

    def warm(self) -> None:
        """The OCR helper started in the background (~0.9 s the first time)."""
        def go():
            try:
                from .netflix_flow import _ocr_helper
                helper = _ocr_helper()
                if getattr(helper, "_proc", None) is None:
                    import numpy as np
                    helper.recognize(np.zeros((16, 16), np.uint8))
            except Exception:
                log.debug("streaming: OCR warm-up failed", exc_info=True)
        threading.Thread(target=go, daemon=True, name="streaming-ocr-warm").start()

    def sessions(self, site: str):
        """That site's media sessions (a list), or None when the list can't be read."""
        try:
            from .media import shared
            return [s for s in shared().sessions() if _session_site(s) == site]
        except Exception:
            log.debug("streaming: couldn't read media sessions", exc_info=True)
            return None

    def brave_sound(self) -> float:
        from . import browser
        try:
            return browser._brave_sound(0.3)
        except Exception:
            return 0.0

    def site_sounding(self, site: str) -> bool:
        """A tab of the site carries Brave's "Audio playing" mark (~20-30 ms). Windows'
        media list often lists no Prime / Hotstar player, so this says it plays too."""
        from . import browser
        try:
            return bool(browser.site_sounding(site))
        except Exception:
            return False

    def other_brave_playing(self, site: str) -> bool:
        """Another Brave video plays: then Brave's sound isn't this site's."""
        try:
            from .media import shared
            return any(s.browser and s.playing and _session_site(s) != site
                       for s in shared().sessions())
        except Exception:
            return True

    def pause(self, sessions) -> None:
        from .media import shared
        shared().pause(list(sessions))

    def pause_tab(self, site: str) -> str | None:
        """The site's sounding tab paused by its own key, checked (browser.pause_site_tab:
        for a player Windows doesn't list)."""
        from . import browser
        try:
            return browser.pause_site_tab(site)
        except Exception as e:
            log.info("streaming: couldn't pause the %s tab (%s)", site, e)
            return str(e)

    def site_tab(self, site: str):
        """(window, tab) of the site's Brave tab (tab None when it's showing), or None."""
        from . import control
        try:
            return control._site_tab(site)
        except Exception:
            log.info("streaming: couldn't look for the %s tab", site, exc_info=True)
            return None

    def show_tab(self, site: str, found):
        """Show that tab in its window (not brought to the front yet) and read its
        address: (window, url), or None when it's gone."""
        from .browser import active_url
        win, tab = found
        if tab is None:
            return win, active_url(win)
        try:
            tab.GetSelectionItemPattern().Select()
        except Exception:
            log.debug("streaming: couldn't select the %s tab; looking again", site,
                      exc_info=True)
            again = self.site_tab(site)
            if again is None:
                return None
            win, tab = again
            if tab is None:
                return win, active_url(win)
            try:
                tab.GetSelectionItemPattern().Select()
            except Exception:
                return None
        end = time.monotonic() + 0.6           # the address bar follows a moment later
        while True:
            time.sleep(0.05)
            url = active_url(win, wait=0.2)
            if page(site, url).kind not in ("other", "none") or time.monotonic() >= end:
                return win, url

    def url(self, win) -> str:
        from . import browser
        try:
            u = browser.active_url(win, wait=0.3)
        except Exception:
            return ""
        return u if isinstance(u, str) else ""

    def title(self, hwnd) -> str:
        from .control import _title
        try:
            t = _title(hwnd)
        except Exception:
            return ""
        return t if isinstance(t, str) else ""

    def front(self) -> int:
        return user32.GetForegroundWindow()

    def is_brave(self, hwnd) -> bool:
        from .control import _exe
        try:
            return _exe(hwnd) == whichbrowser.exe()
        except Exception:
            return False

    def bring_up(self, win) -> bool:
        from . import browser
        return bool(browser._bring_up(win))

    def window(self, hwnd):
        import uiautomation as auto
        return auto.ControlFromHandle(hwnd)

    def site_window(self, site: str, wait_s: float) -> int | None:
        """The Brave window in front once its title is the site's (after opening a page)."""
        from .control import _exe
        end = time.monotonic() + wait_s
        while True:
            hwnd = user32.GetForegroundWindow()
            try:
                if _exe(hwnd) == whichbrowser.exe() and _title_site(self.title(hwnd)) == site:
                    return hwnd
            except Exception:
                pass
            if time.monotonic() >= end:
                return None
            time.sleep(0.2)

    def play_paused(self, s):
        """A paused player Windows lists: browser.play_session (its tab, Windows' play, its
        own key, the eyes; checked)."""
        from . import browser
        from .media import shared
        return browser.play_session(shared(), s)

    def region(self, site: str, win, kind: str):
        """The screen rectangle OCR reads: the player's middle ("watch"), else the page
        below the site's menu bar. None when the window is too small."""
        from . import eyes
        from .netflix_flow import _middle, _page_area
        try:
            hwnd = int(win.NativeWindowHandle)
        except Exception:
            return None
        eyes._per_monitor_dpi()               # physical pixels, like the clicks
        area = _page_area(win, eyes.window_rect(hwnd))
        if area is None:
            return None
        return _middle(area) if kind == "watch" else content(area, site)

    def ocr(self, region) -> list[dict]:
        """Windows' own OCR (CPU, free) of a screen rectangle: lines {"t", "w": [[word, x,
        y, w, h], ...]} in pixels of that rectangle. Raises if it can't."""
        from . import eyes
        from .netflix_flow import _ocr_helper
        from .netflix_flow import gray_of       # 32-bit sums (16 bits wrapped, 2026-11-27)
        return _ocr_helper().recognize(gray_of(eyes.capture(region)))

    def click(self, hwnd: int, x: int, y: int, what: str) -> bool:
        return _click_at(hwnd, x, y, what)

    def eyes_play(self, site: str, win, kind: str) -> str | None:
        """The last try: the eyes look at the page and click its play button."""
        from . import browser, eyes
        name = SITES[site].name
        if eyes.get() is None:
            return f"{name} didn't start. Press play there."
        if not browser._bring_up(win):
            return f"{name} didn't start, and I couldn't bring it up. Press play there."
        job = (DETAILS_PLAY_JOB if kind == "details" else browser.PLAYER_PLAY_JOB).format(
            name=name)
        worked, res = eyes.fallback(job, int(win.NativeWindowHandle),
                                    check=lambda: _wait_playing(site, self, 4.0) is True,
                                    page_ok=browser.PAGE_OK[site], what=name)
        if worked:
            return None
        if res is None:
            return f"{name} didn't start. Press play there."
        if res.said == "PROFILE":
            got = self.profile_gate(site, win)              # picked, or "Which one?"
            if got is not None:
                return got
            return f"{name} is asking who's watching. Pick your profile, then ask me again."
        if res.stopped:
            return f"I stopped ({res.stopped}). Press play on {name}."
        return f"{name} didn't start, even after I clicked. Press play there."

    def profile_gate(self, site: str, win):
        """The "Who's watching?" page (jarvis.profiles): the saved profile clicked, a
        question, a message, or None (off / no picker)."""
        from . import profiles
        return profiles.at_picker(site, win)

    def eyes_find(self, site: str, win, title: str, notes) -> str:
        """The eyes on the search page: "ok" | "not_found" | "profile" | "stopped" |
        "failed" | "off" (no eyes)."""
        from . import browser, eyes
        e = eyes.get()
        if e is None:
            return "off"
        if not browser._bring_up(win):
            return "failed"
        name = SITES[site].name
        self.say("Looking at the screen", f"{name}: finding {title}")
        res = e.run(FIND_JOB.format(name=name, title=title), int(win.NativeWindowHandle),
                    page_ok=notes)
        log.info("eyes: %s %r -> ok=%s said=%s stopped=%r steps=%d actions=%s cost=$%.4f",
                 name, title, res.ok, res.said, res.stopped, res.steps, res.actions,
                 e.cost_usd())
        if res.said == "NOT_FOUND":
            return "not_found"
        if res.said == "PROFILE":
            return "profile"
        if res.stopped:
            return "stopped"
        return "ok" if res.ok else "failed"


DETAILS_PLAY_JOB = (
    "This is {name} in the browser, on a film's or show's page. Start it: click its Play, "
    "Resume, Continue watching or Watch Now button. Never click Trailer, Watchlist, Rent, "
    "Buy, Subscribe, a free trial, a channel, a plan or an account button. If the page is "
    "still loading, wait 2 seconds and look again. Click nothing else, and never click "
    "the video once it plays (that pauses it).")
FIND_JOB = (
    "This is {name}'s search page in the browser. Start playing \"{title}\": click the "
    "best match among the results (its picture), then press its Play, Resume, Continue "
    "watching or Watch Now button so the video starts. Never click Trailer, Rent, Buy, "
    "Subscribe, a free trial, a channel, a plan or an account button. If \"{title}\" isn't "
    "in the results, answer NOT_FOUND. If the site asks who is watching, answer PROFILE.")


def content(area, site: str) -> tuple[int, int, int, int]:
    """The page below the site's menu bar (a tenth down), Hotstar without its left menu."""
    left, top, right, bottom = area
    w, h = right - left, bottom - top
    lm = w * 6 // 100 if site == "hotstar" else w // 40
    return left + lm, top + h // 10, right - w // 40, bottom - h // 30


def _click_at(hwnd: int, x: int, y: int, what: str = "the page") -> bool:
    cursor = wintypes.POINT()
    user32.GetCursorPos(ctypes.byref(cursor))
    try:
        if user32.GetForegroundWindow() != hwnd:
            return False
        user32.SetCursorPos(int(x), int(y))
        time.sleep(0.05)
        user32.mouse_event(0x0002, 0, 0, 0, 0)       # left down
        user32.mouse_event(0x0004, 0, 0, 0, 0)       # left up
        time.sleep(0.05)
        log.info("streaming: clicked %s at %d,%d", what, x, y)
        return True
    finally:
        user32.SetCursorPos(cursor.x, cursor.y)


DESKTOP = Desktop()


def _desk(d):
    return d if d is not None else DESKTOP


# ---- checks ---------------------------------------------------------------------------

def _stopped(cancel) -> bool:
    try:
        return cancel is not None and bool(cancel.is_set())
    except Exception:
        return False


def _playing_now(site: str, d, sound: bool = False) -> bool:
    """A player of the site plays: Windows' list says so, or a tab of the site carries
    Brave's "Audio playing" mark (the list often lists no Prime / Hotstar player; a click
    on a playing player pauses it), or (sound: after a click) Brave makes sound while no
    other Brave video plays (the list lags: the author's private notes, Mistakes)."""
    ss = d.sessions(site)
    if ss and any(s.playing for s in ss):
        return True
    if d.site_sounding(site):
        return True
    if ss is None:
        return d.brave_sound() > SOUND
    if sound and d.brave_sound() > SOUND:
        return not d.other_brave_playing(site)
    return False


def _profile(site: str, win, d):
    """The profile picker handed to jarvis.profiles: None (off, or no picker shows), a
    profiles.Picked, a PickerAsk or a message."""
    fn = getattr(d, "profile_gate", None)
    if fn is not None:
        return fn(site, win)
    from . import profiles
    return profiles.at_picker(site, win)


def _blocked(site: str, win, d, url: str) -> str:
    """A page never clicked on: the profile picker goes to jarvis.profiles first."""
    from .profiles import picker_url
    if win is not None and picker_url(site, url):
        got = _profile(site, win, d)
        if got is not None:
            return got
    return blocked_message(site, url)


def _gate_here(site: str, win, d, kind: str):
    """OCR saw "Who's watching?" on the page: (True, None) when his profile was picked
    and the page is back on `kind` (go on here), else (False, what to return: None = the
    old refusal)."""
    from .profiles import Picked
    got = _profile(site, win, d)
    if got is None:
        return False, None
    if isinstance(got, Picked) and page(site, d.url(win)).kind == kind:
        log.info("streaming: %s profile picked; back on the %s page", site, kind)
        return True, None
    return False, got


def _onto(site: str, win, d, got, ok) -> Page | None:
    """After the picker's own address: his profile was picked (profiles.Picked) and the
    tab went on to a page ok(page) wants -> that page (carry on in place; a run again
    would open a second tab and could play twice). Else None."""
    from .profiles import Picked
    if not isinstance(got, Picked):
        return None
    p = page(site, d.url(win))
    if ok(p):
        log.info("streaming: %s profile picked; the tab went on to the %s page", site, p.kind)
        return p
    return None


def _title_page(p: Page) -> bool:
    return p.kind in ("watch", "details")


def _wait_playing(site: str, d, wait_s: float, win=None, cancel=None) -> bool | str:
    """True once the site plays (still CONFIRM_S later) within wait_s, else False. With
    win: a page nothing may click on ends it with the box's message. STOPPED on a stop."""
    end = d.clock() + wait_s
    look_at = d.clock()
    while True:
        if _stopped(cancel):
            return STOPPED
        if _playing_now(site, d, sound=True):
            d.sleep(CONFIRM_S)
            if _playing_now(site, d, sound=True):
                return True
        if win is not None and d.clock() >= look_at:
            look_at = d.clock() + URL_EVERY_S
            p = page(site, d.url(win))
            if p.kind == "never":
                log.info("streaming: %s went to a page I never click on", site)
                got = _blocked(site, win, d, p.url)
                if _onto(site, win, d, got, _title_page) is None:
                    return got
                end = max(end, d.clock() + AUTOPLAY_WAIT_S)     # keep waiting here
        if d.clock() >= end:
            return False
        d.sleep(POLL_S)


def _wait_nav(site: str, win, d, wait_s: float, cancel=None) -> Page | str | None:
    """After a click on a result: the title's page (details / watch) once the address
    shows it, a message for a never page, STOPPED, or None."""
    end = d.clock() + wait_s
    while True:
        if _stopped(cancel):
            return STOPPED
        p = page(site, d.url(win))
        if p.kind in ("details", "watch"):
            return p
        if p.kind == "never":
            return _blocked(site, win, d, p.url)
        if d.clock() >= end:
            return None
        d.sleep(0.3)


def _look(site: str, win, d, kind: str, wait_s: float = 0.0, title: str = "",
          cancel=None) -> Verdict:
    """OCR the page (again every LOOK_EVERY_S while it loads, up to wait_s) until it
    says what to do: judge(...)'s verdict."""
    end = d.clock() + wait_s
    while True:
        if _stopped(cancel):
            return Verdict("stopped")
        region = d.region(site, win, kind)
        if region is None:
            return Verdict("error")
        try:
            lines = d.ocr(region)
        except Exception as e:
            log.info("streaming: couldn't read the page (%s)", e)
            return Verdict("error")
        v = judge(site, lines, region, kind, title)
        if v.kind != "none" or d.clock() >= end:
            return v
        d.sleep(LOOK_EVERY_S)


def _why_not_click(site: str, win, d, kind: str) -> tuple[str, str | None]:
    """("", None) when a click is allowed; else (why, a message for the box or None)."""
    hwnd = win.NativeWindowHandle
    if d.front() != hwnd:
        return "Brave isn't in front", None
    if not d.is_brave(hwnd):
        return "the window isn't Brave", None
    url = d.url(win)
    if url:
        p = page(site, url)
        if p.kind == "never":
            return "a page I never click on", _blocked(site, win, d, url)
        if p.kind != kind:
            return f"not the {kind} page ({p.kind})", None
    else:
        if kind != "watch" or _title_site(d.title(hwnd)) != site:
            return "the address can't be read", None       # full screen: players only
    return "", None


def click_to_play(site: str, win, d=None, kind: str = "watch", clicks: int = CLICKS,
                  cancel=None) -> bool | str:
    """On the site's player ("watch") or a title's page ("details") in front: look
    (OCR), then click its play button or the player's middle, checked. True when it
    plays, False when it didn't (the eyes are next), or a message (a screen never
    clicked on, a money-only title, STOPPED). Never clicks a player that plays (that
    would pause it); a sound on a title's page is its trailer, so not checked there."""
    d = _desk(d)
    name = SITES[site].name
    for n in range(clicks):
        if _stopped(cancel):
            return STOPPED
        if kind == "watch" and _playing_now(site, d):
            log.info("streaming: %s plays", name)
            return True
        why, msg = _why_not_click(site, win, d, kind)
        if why:
            if _onto(site, win, d, msg, lambda q: q.kind == kind) is not None:
                # The picker's own address, his profile picked, back on this page.
                if kind == "watch":
                    waited = _wait_playing(site, d, AUTOPLAY_WAIT_S, win, cancel)
                    if waited:
                        return waited
                continue
            log.info("streaming: not clicking %s (%s)", name, why)
            return msg if msg is not None else False
        v = _look(site, win, d, kind, LOAD_S if kind == "details" else 0.0,
                  cancel=cancel)
        if v.kind == "stopped":
            return STOPPED
        if v.kind == "gate":
            # "Who's watching?" (2026-11-22): his saved profile, or "Which profile?".
            here, got = _gate_here(site, win, d, kind)
            if got is not None:
                return got
            if here:
                if kind == "watch":
                    waited = _wait_playing(site, d, AUTOPLAY_WAIT_S, win, cancel)
                    if waited:
                        return waited
                v = _look(site, win, d, kind, LOAD_S if kind == "details" else 0.0,
                          cancel=cancel)
                if v.kind == "stopped":
                    return STOPPED
        if v.kind in REFUSALS:
            log.info("streaming: %s shows a %s screen; not clicking", name, v.kind)
            return v.message
        if v.point is None:
            log.info("streaming: no play button on %s's page (%s)", name, v.kind)
            return False
        hwnd = win.NativeWindowHandle
        if d.front() != hwnd:
            return False
        what = f"{name}'s {v.text!r}" if v.kind == "button" else f"{name}'s player"
        if not d.click(hwnd, v.point[0], v.point[1], what):
            log.info("streaming: the click on %s didn't happen", name)
            return False
        got = _wait_playing(site, d, (START_S if kind == "details" else CHECK_S) + 0.5 * n,
                            win, cancel)
        if got:
            if got is True:
                log.info("streaming: %s plays after the click", name)
            return got
        if kind == "details":
            now = page(site, d.url(win))
            if now.kind == "watch":
                kind = "watch"                     # the player opened but didn't start
            elif now.kind not in ("details", "none"):
                return False
    return False


# ---- the requests -----------------------------------------------------------------------

def _opened(site: str, d, want, cancel=None):
    """After Jarvis opened a page: (window, page) once Brave in front shows it (want(page)
    is true) or a page never clicked on; (window, None) when it didn't show within
    PAGE_WAIT_S, (None, None) when no Brave window with the site came up. Brave may
    already show another tab of the site in front, so its address decides, not its
    title (else the old tab's title would be read, and learned, as the new one)."""
    end = d.clock() + PAGE_WAIT_S
    hwnd = d.site_window(site, PAGE_WAIT_S)
    if hwnd is None:
        return None, None
    win = d.window(hwnd)
    while True:
        if _stopped(cancel):
            return win, None
        front = d.front()
        if front and front != hwnd and d.is_brave(front):
            hwnd, win = front, d.window(front)            # the tab opened in another window
        p = page(site, d.url(win))
        if p.kind == "never" or want(p):
            return win, p
        if d.clock() >= end:
            log.info("streaming: Brave shows %s, not the page just opened", p.url[:80])
            return win, None
        d.sleep(0.2)


def _start(site: str, win, p: Page, d, cancel, open_url=None) -> str | None:
    """On a title's page or its player in front: click to play, checked; then Prime's
    autoplay address / a Hotstar film's /watch (from a title's page); the eyes last.
    None when it plays, else a message."""
    got = click_to_play(site, win, d, p.kind, cancel=cancel)
    if got is True:
        return None
    if isinstance(got, str):
        return got
    if _stopped(cancel):
        return STOPPED
    if p.kind == "details" and open_url is not None:
        w = watch_url(p)
        if w:
            log.info("streaming: %s's button didn't start it; opening %s", site, w)
            open_url(w)
            pid = p.id
            nwin, now = _opened(site, d, lambda q: q.id == pid, cancel)
            if nwin is not None:
                win = nwin
                if now is not None and now.kind == "never":
                    got = _blocked(site, win, d, now.url)
                    if _onto(site, win, d, got, lambda q: q.id == pid) is None:
                        return got
                got = _wait_playing(site, d, AUTOPLAY_WAIT_S, win, cancel)
                if got is True:
                    return None
                if isinstance(got, str):
                    return got
                now = page(site, d.url(win))
                if now.kind in ("watch", "details"):
                    p = now
    if _stopped(cancel):
        return STOPPED
    log.info("streaming: %s didn't start; the eyes look", site)
    return d.eyes_play(site, win, p.kind)


def resume(site: str, open_url, d=None, cancel=None, on_answer=None):
    """"Play Prime Video" / "resume Hotstar". None when it plays, else a message or a
    Question ("Which show?") whose answer plays that title."""
    from .tools import Question
    d = _desk(d)
    name = SITES[site].name
    if _stopped(cancel):
        return STOPPED
    d.say("Working on it", f"{name}: starting it")
    ss = d.sessions(site) or []
    if any(s.playing for s in ss) or d.site_sounding(site):
        # Its tab's "Audio playing" mark counts too: Windows often lists no Prime /
        # Hotstar player, and a click on a playing one would pause it.
        return f"{name} is already playing."
    paused = next((s for s in ss if s.status == "Paused"), None)
    if paused is not None:
        log.info("streaming: %s has a paused player; playing it", name)
        return d.play_paused(paused)
    found = d.site_tab(site)
    if found is None:
        log.info("streaming: %s isn't open; opening it and asking which show", name)
        open_url(SITES[site].home)
        return Question("Which show or film?", on_answer)
    shown = d.show_tab(site, found)
    if shown is None:
        return f"{name} isn't open any more."
    win, url = shown
    p = page(site, url)
    if p.kind == "none":
        try:
            if _title_site(d.title(win.NativeWindowHandle)) == site:
                p = Page("watch", site=site)       # full screen hides the address
        except Exception:
            pass
    if p.kind == "never":
        d.bring_up(win)
        return _blocked(site, win, d, url)
    if p.kind not in ("watch", "details"):
        log.info("streaming: %s is open on %r, not a title; asking which", name, url[:60])
        d.bring_up(win)
        return Question("Which show or film?", on_answer)
    d.warm()
    front = d.bring_up(win)
    if p.kind == "watch":
        # The tab showing already: no wait; a background one: a moment, a slept one 4 s.
        end = d.clock() + (0.0 if found[1] is None else wait_after_switch(found[1]))
        while True:
            if _stopped(cancel):
                return STOPPED
            ss = d.sessions(site) or []
            if any(s.playing for s in ss) or d.site_sounding(site):
                log.info("streaming: %s started by itself", name)
                return None
            paused = next((s for s in ss if s.status == "Paused"), None)
            if paused is not None:
                return d.play_paused(paused)
            if d.clock() >= end:
                break
            d.sleep(POLL_S)
    if not front:
        return f"I couldn't bring {name} up. Press play there."
    return _start(site, win, p, d, cancel, open_url)


def play_title(site: str, title: str, open_url, d=None, cancel=None, links=None,
               then: str = "play"):
    """"Play X on Prime Video" (then="play") / "open X on Hotstar" (then="open": stops on
    the title's page). None when done, else a message or tools.Failed."""
    from .tools import Failed
    d = _desk(d)
    links = links if links is not None else LINKS
    name = SITES[site].name
    title = " ".join(str(title or "").split()).strip(" .,'\"")
    if _stopped(cancel):
        return STOPPED
    d.say("Working on it", f"{name}: {title}")
    d.warm()
    paused_at = None
    if then == "play":
        playing = [s for s in (d.sessions(site) or []) if s.playing]
        if playing:
            log.info("streaming: pausing the %s that plays before opening another", name)
            d.pause(playing)
            paused_at = d.clock()
        elif d.site_sounding(site):
            log.info("streaming: a %s tab sounds (no player listed); pausing it first", name)
            d.pause_tab(site)
            paused_at = d.clock()
    saved = links.get(site, title)
    if saved:
        sp = page(site, saved)
        url = (watch_url(sp) if then == "play" else None) or details_url(sp) or saved
        log.info("streaming: %r is learned; opening %s", title, url)
        open_url(url)
        win, now = _opened(site, d, lambda q: q.id == sp.id, cancel)
        if _stopped(cancel):
            return STOPPED
        if win is None or now is None:
            return f"I opened {title} on {name}, but couldn't see it come up."
        if now.kind == "never":
            got = _blocked(site, win, d, now.url)
            if _onto(site, win, d, got, lambda q: q.id == sp.id) is None:
                return got
        if then == "open":
            return None
        if paused_at is not None:
            # Brave's "Audio playing" mark stays ~2 s on the tab just paused: not the new one.
            while d.site_sounding(site) and d.clock() < paused_at + MARK_LINGER_S:
                d.sleep(0.25)
        if page(site, url).kind == "watch":
            got = _wait_playing(site, d, AUTOPLAY_WAIT_S, win, cancel)
            if got is True:
                log.info("streaming: %r started by itself", title)
                return None
            if isinstance(got, str):
                return got
        now = page(site, d.url(win))
        if now.kind == "never":
            got = _blocked(site, win, d, now.url)
            now = _onto(site, win, d, got, lambda q: q.id == sp.id)
            if now is None:
                return got
        if now.kind not in ("watch", "details"):
            now = Page(page(site, url).kind, sp.id, url, site)
        return _start(site, win, now, d, cancel, None)
    if _stopped(cancel):
        return STOPPED
    open_url(search_url(site, title))
    win, p = _opened(site, d, lambda q: q.kind == "search", cancel)
    if _stopped(cancel):
        return STOPPED
    if win is None or p is None:
        return f"I opened {name}'s search for {title}. Pick it there."
    if p.kind == "never":
        got = _blocked(site, win, d, p.url)
        if _onto(site, win, d, got, lambda q: q.kind == "search") is None:
            return got
    v = _look(site, win, d, "search", LOAD_S, title=title, cancel=cancel)
    if v.kind == "gate":
        # "Who's watching?" over the results (2026-11-22): his saved profile, or asked.
        here, got = _gate_here(site, win, d, "search")
        if got is not None:
            return got
        if here:
            v = _look(site, win, d, "search", LOAD_S, title=title, cancel=cancel)
    if v.kind == "stopped":
        return STOPPED
    if v.kind in REFUSALS:
        return v.message
    if v.kind == "title" and d.front() == win.NativeWindowHandle and \
            d.click(win.NativeWindowHandle, v.point[0], v.point[1], f"the result {v.text!r}"):
        nav = _wait_nav(site, win, d, NAV_WAIT_S, cancel)
        if isinstance(nav, str):
            return nav
        if nav is not None:
            if nav.kind == "details":
                links.put(site, title, details_url(nav))
            if then == "open":
                return None
            return _start(site, win, nav, d, cancel, open_url)
        log.info("streaming: the click on %r didn't open a title", v.text)
    elif v.kind != "title":
        log.info("streaming: OCR didn't find %r in %s's results (%s)", title, name, v.kind)
    if _stopped(cancel):
        return STOPPED
    if then == "open":
        return f"{name}'s search for {title} is open. Pick it there."
    return _eyes_find(site, win, title, d, cancel, links)


def _eyes_find(site, win, title, d, cancel, links):
    from .tools import Failed
    name = SITES[site].name
    notes = LinkNotes(site)
    said = d.eyes_find(site, win, title, notes)
    if said == "ok" and _wait_playing(site, d, 4.0, cancel=cancel) is True:
        if notes.details and not names_episode(title):
            links.put(site, title, notes.details[-1])
        return None
    if said == "off":
        return f"I couldn't spot {title} in {name}'s results. The search is open; pick it there."
    if said == "profile":
        got = _profile(site, win, d)                         # picked, or "Which one?"
        if got is not None:
            return got
        return f"{name} is asking who's watching. Pick your profile, then ask me again."
    if said == "stopped" or _stopped(cancel):
        return f"I stopped. {name}'s search for {title} is open."
    if said == "not_found":
        return Failed(f"I couldn't find {title} on {name}. The search is open.",
                      [f"opened {name}'s search for {title!r}; OCR and the eyes looked at "
                       "the results and none matched"])
    return Failed(f"I couldn't start {title}. {name}'s search for it is open.",
                  [f"opened {name}'s search for {title!r} and clicked, but it did not "
                   "start"], "not_started")


def search(site: str, query: str, open_url) -> None:
    """The site's search results for the words, in Brave; nothing plays."""
    open_url(search_url(site, query))
    return None


@dataclass
class LinkNotes:
    """page_ok for the eyes on a search page that also notes the title pages the
    address shows on the way, so a title played once opens straight away next time."""
    site: str
    read: object = None                          # read(hwnd) -> address (tests)
    ok: object = None                            # the real page_ok(hwnd) (tests)
    details: list = field(default_factory=list)

    def __call__(self, hwnd) -> bool:
        try:
            url = self.read(hwnd) if self.read is not None else DESKTOP.url(
                DESKTOP.window(hwnd))
            p = page(self.site, url)
            if p.kind == "details":
                u = details_url(p)
                if not self.details or self.details[-1] != u:
                    self.details.append(u)
        except Exception:
            log.debug("streaming: couldn't note the address", exc_info=True)
        if self.ok is not None:
            return self.ok(hwnd)
        from . import browser
        return browser.PAGE_OK[self.site](hwnd)


# ---- learned titles -----------------------------------------------------------------------

def _norm(text: str) -> str:
    return " ".join(re.sub(r"[^\w ]", " ", (text or "").lower().replace("'s", "")).split())


def names_episode(title: str) -> bool:
    return bool(_EPISODE.search(title or ""))


class Links:
    """Titles he played -> their page, per site (data/streaming_links.json once enabled;
    memory "shows" is Netflix's and goes to the brain as "Netflix shows"). An episode
    only by its exact name, a title also by a close one."""

    def __init__(self, path: Path | None = None):
        self.path = path
        self.data: dict = {}
        self.learn = True            # [streaming_flow] learn = false: nothing new is kept
        self._lock = threading.Lock()

    def load(self) -> None:
        if self.path is None:
            return
        try:
            raw = json.loads(self.path.read_text(encoding="utf-8"))
            if isinstance(raw, dict):
                self.data = {k: dict(v) for k, v in raw.items()
                             if k in SITES and isinstance(v, dict)}
        except FileNotFoundError:
            self.data = {}
        except Exception as e:
            log.warning("streaming: %s isn't readable (%s); starting empty", self.path,
                        e.__class__.__name__)
            self.data = {}

    def get(self, site: str, title: str) -> str | None:
        table = {_norm(k): v for k, v in (self.data.get(site) or {}).items()
                 if isinstance(v, str) and page(site, v).kind in ("details", "watch")}
        want = _norm(title)
        if not want or not table:
            return None
        if want in table:
            return table[want]
        if names_episode(title):
            return None
        best, score = None, 0.0
        for k, v in table.items():
            if not k or names_episode(k) or another_title(k, want):
                continue
            short, long_ = sorted((k, want), key=len)
            r = difflib.SequenceMatcher(None, k, want).ratio()
            if short in long_ and len(short) >= max(4, 0.6 * len(long_)):
                r = max(r, 0.9)
            if r > score:
                best, score = v, r
        return best if score >= 0.85 else None

    def put(self, site: str, title: str, url: str) -> None:
        """Never raises."""
        title = " ".join(str(title or "").split()).strip()
        if not self.learn or not title or not url or names_episode(title):
            return                  # one episode: the search found its show, not it
        try:
            with self._lock:
                self.data.setdefault(site, {})[title] = url
                if self.path is not None:
                    self.path.parent.mkdir(parents=True, exist_ok=True)
                    tmp = self.path.with_suffix(".tmp")
                    tmp.write_text(json.dumps(self.data, indent=2, ensure_ascii=False),
                                   encoding="utf-8")
                    tmp.replace(self.path)
            log.info("streaming: learned %s %r -> %s", site, title, url)
        except Exception:
            log.info("streaming: couldn't save the learned link", exc_info=True)


LINKS = Links()                 # in memory only until enable() points it at data/


# ---- his words (a feature module: jarvis.extras) ------------------------------------------

ACTIONS = frozenset({"streaming"})
DEFAULTS = {"learn": True}          # remember title -> page in data/streaming_links.json
_ON = False
_CFG: dict = dict(DEFAULTS)
_TOOLS = None

_SITE_WORDS = {
    "prime": r"(?:amazon prime video|amazon prime|prime video|primevideo|amazon video|prime)",
    "hotstar": r"(?:jio ?hotstar|disney plus hotstar|disney\+? ?hotstar|hot star|hotstar)",
}
_SITE_ANY = "(?:" + "|".join(_SITE_WORDS.values()) + ")"
_TAIL_APP = r"(?: app| website| site| tab)?"
_HI_DO = r"(?:chalao|chala do|chalaao|lagao|laga do|play karo|play kar do|dikhao|dikha do)"
_HI_AT = r"(?:pe|par|mein|me)"
_PLAY_V = r"(?:play|watch|stream|put on|start|start playing|begin|begin watching)"
_OPEN_V = r"(?:open|show|show me|pull up|bring up|go to)"
_FIND_V = r"(?:search|search for|find|look for|look up)"


def _site_rx(pattern: str) -> list[tuple[str, re.Pattern]]:
    return [(s, re.compile(pattern.replace("<SITE>", w))) for s, w in _SITE_WORDS.items()]


_RX: list[tuple[str, list]] = [
    ("play", _site_rx(rf"^{_PLAY_V} (?P<t>.+?) (?:on|in|from|using|via) (?:the )?<SITE>"
                      rf"{_TAIL_APP}$")),
    ("play", _site_rx(rf"^(?:on|in) (?:the )?<SITE>,? {_PLAY_V} (?P<t>.+)$")),
    ("play", _site_rx(rf"^<SITE> {_HI_AT} (?P<t>.+?) {_HI_DO}$")),
    ("play", _site_rx(rf"^(?P<t>.+?) <SITE> {_HI_AT} {_HI_DO}$")),
    ("open", _site_rx(rf"^{_OPEN_V} (?P<t>.+?) (?:on|in|from) (?:the )?<SITE>{_TAIL_APP}$")),
    ("search", _site_rx(rf"^{_FIND_V} (?P<t>.+?) (?:on|in) (?:the )?<SITE>{_TAIL_APP}$")),
    ("search", _site_rx(rf"^(?:search|look|find) (?:on |in )?(?:the )?<SITE> for (?P<t>.+)$")),
    ("search", _site_rx(rf"^<SITE> search(?: for)? (?P<t>.+)$")),
    ("search", _site_rx(rf"^(?:on|in) (?:the )?<SITE>,? {_FIND_V} (?P<t>.+)$")),
    # "Type X on Prime Video": jarvis.typer leaves a site-named one to the site's search.
    ("search", _site_rx(rf"^(?:type|type in) (?P<t>.+?) (?:on|in|into) (?:the )?<SITE>"
                        rf"(?: search| app| website| site| page)?$")),
    ("resume", _site_rx(rf"^(?:play|resume|continue|unpause|start|watch|carry on with)"
                        rf"(?: on| in)?(?: (?:the|my))? <SITE>(?: video| show| movie| film)?$")),
    ("resume", _site_rx(rf"^(?:continue|resume|keep) (?:watching|playing) (?:on |in )?"
                        rf"(?:the )?<SITE>$")),
    ("resume", _site_rx(rf"^<SITE> (?:play|resume|{_HI_DO}|start karo|resume karo)$")),
]
# A bare "type X" / "search X here" (2026-11-21 20:50: "Type Hunger Games Catching
# Fire." on Prime Video's page) is jarvis.typer's: it types into the page's search box.
# Titles that name nothing: the site's own player then (or "Which show?").
_VAGUE = re.compile(r"^(?:it|this|that|something|anything|a movie|a film|a show|a series|"
                    r"the movie|the film|the show|the series|the video|my show|my movie|"
                    r"my series|what i was watching|where i left off|whatever)$")
_NOT_A_TITLE = re.compile(r"^(?:(?:the )?(?:next|previous|last|agla|pichla) (?:episode|ep|"
                          r"one|video)|next|previous)$")
_LEAD_KIND = re.compile(r"^(?:the )?(?:movie|film|show|series|tv show|web series|serial)\s+")
_TAIL_KIND = re.compile(r"\s+(?:movie|film|show|series|web series|serial)$")


def _clean_title(t: str) -> str:
    t = " ".join(str(t or "").split()).strip(" .,'\"")
    t = _LEAD_KIND.sub("", t)
    if len(t.split()) > 1:
        t = _TAIL_KIND.sub("", t)
    return t.strip()


def _as_said(text: str, title: str) -> str:
    """The title in his hearing's own letters ("Hunger Games Catching Fire"), not the
    lower case the phrase rules read."""
    words = re.findall(r"[^\W_]+", title)
    if not words:
        return title
    m = re.search(r"\b" + r"\W+".join(re.escape(w) for w in words) + r"\b", text or "",
                  re.I)
    return m.group(0) if m else title


def parse(text: str | None) -> tuple[str, dict] | None:
    """("streaming", {site, op, title}) for a whole request about Prime Video or
    JioHotstar that names the site, else None."""
    from .commands import normalize
    t = normalize(text or "")
    if not t:
        return None
    for op, rxs in _RX:
        for site, rx in rxs:
            m = rx.match(t)
            if not m:
                continue
            title = _clean_title(m.groupdict().get("t") or "")
            if op == "resume":
                return "streaming", {"site": site, "op": "resume", "title": ""}
            if not title or re.fullmatch(_SITE_ANY, title) or _NOT_A_TITLE.match(title) or \
                    re.search(r"\b(?:new |another |a )?tabs?\b", title):
                return None             # "open X in a new tab": the fast lane's new_tab
            if _VAGUE.match(title):
                if op == "play":
                    return "streaming", {"site": site, "op": "resume", "title": ""}
                return None
            if len(title) > 80:
                return None
            return "streaming", {"site": site, "op": op, "title": _as_said(text, title)}
    return None


def match(text: str, alt: str | None = None):
    """Fixed phrases before Claude. When a second hearing says a different request
    (another site or another kind), Claude decides."""
    got = parse(text)
    if got is None:
        return None
    if alt and alt.strip():
        other = parse(alt)
        if other is not None:
            a, b = got[1], other[1]
            if (a["site"], a["op"]) != (b["site"], b["op"]):
                log.info("streaming: hearings differ (%r / %r); Claude decides", text, alt)
                return None
        else:
            from .extras import close_hearings
            if not close_hearings(text, alt):
                return None
    return got


def asks(text: str):
    """After Claude answered, asked or searched for the same words."""
    return parse(text)


def enable(settings: dict | None = None, memory=None, tools=None) -> None:
    """The app turns it on (jarvis.extras.enable_all): its Tools, learned links in
    data/streaming_links.json."""
    global _ON, _CFG, _TOOLS
    _CFG = {**DEFAULTS, **(settings or {})}
    if tools is not None:
        _TOOLS = tools
    from .config import DATA_DIR
    LINKS.path = Path(DATA_DIR) / "streaming_links.json"
    LINKS.learn = bool(_CFG.get("learn", True))
    LINKS.load()
    _ON = True


def disable() -> None:
    global _ON, _TOOLS
    _ON = False
    _TOOLS = None


def _answer_title(text: str, site: str) -> str | None:
    """His answer to "Which show or film?": the title, "" for "never mind", None when the
    words are a new command (they run as one)."""
    from .commands import normalize
    t = normalize(text or "")
    if not t:
        return None
    got = parse(text)
    if got is not None:
        a = got[1]
        return a["title"] if a["site"] == site and a["op"] in ("play", "open") else None
    if re.fullmatch(r"(?:never ?mind|cancel|nothing|no|nope|leave it|forget it|none|"
                    r"nahi|kuch nahi|rehne do)", t):
        return ""
    if re.match(r"^(?:pause|stop|close|exit|quit|turn|set|switch|mute|unmute|volume|next|"
                r"previous|skip|go back|minimize|maximize|full ?screen|shut|open|launch|"
                r"search|what|who|when|where|why|how)\b", t):
        return None
    t = re.sub(rf"^(?:{_PLAY_V}|play me) ", "", t)
    t = re.sub(rf" (?:on|in|from) (?:the )?{_SITE_ANY}$", "", t)
    t = _clean_title(t)
    if not t or _VAGUE.match(t) or len(t) > 80:
        return None
    return _as_said(text, t)


def _answerer(t, site: str):
    def on_answer(text: str):
        title = _answer_title(text, site)
        if title is None:
            return None
        if title == "":
            return ""
        out = _picker(site, _full(t, site, lambda: play_title(
            site, title, t._browse, cancel=getattr(t, "cancel", None))))()
        return "" if out is None else out
    return on_answer


def _full(t, site: str, run):
    """Full screen once it started (tools._then_full_screen; rule 53)."""
    wrap = getattr(t, "_then_full_screen", None)
    return wrap(run, site=SITES[site].session) if wrap is not None else run


def _picker(site: str, run):
    """"Who's watching?" on the way (jarvis.profiles, 2026-11-22): his saved profile is
    picked and the request runs again, or he is asked which one."""
    from . import profiles
    return profiles.wrap(site, run)


def build_plan(t, site: str, op: str, title: str = ""):
    """The Plan for a decided request (t: jarvis.tools.Tools). Nothing on screen changes
    until it runs."""
    from . import tools as T
    if site not in SITES:
        raise T.ToolError("Which site: Prime Video or JioHotstar?")
    name = SITES[site].name
    cancel = getattr(t, "cancel", None)
    open_url = t._browse
    title = " ".join(str(title or "").split())
    if op in ("play", "open", "search") and not title:
        op = "resume" if op == "play" else op
        if op != "resume":
            raise T.ToolError(f"What should I look for on {name}?")
    if op == "search":
        return T.Plan(f"{name}  ·  search {title}", lambda: search(site, title, open_url))
    if op == "open":
        return T.Plan(f"{name}  ·  {title}", _picker(site, lambda: play_title(
            site, title, open_url, cancel=getattr(t, "cancel", None), then="open")))
    if op == "play":
        return T.Plan(f"▶  {name}  ·  {title}", _picker(site, _full(t, site, lambda: play_title(
            site, title, open_url, cancel=getattr(t, "cancel", None)))))
    return T.Plan(f"▶  {name}", _picker(site, _full(t, site, lambda: resume(
        site, open_url, cancel=getattr(t, "cancel", None), on_answer=_answerer(t, site)))))


def resume_plan(t, site: str):
    """"Play Prime Video" decided by Claude or the habit lane as media play with nothing
    of it listed (tools._open_to_play)."""
    return build_plan(t, site, "resume")


def plan(name: str, args: dict | None):
    if name not in ACTIONS:
        return None
    from . import tools as T
    args = dict(args or {})
    site = str(args.get("site") or "")
    if _TOOLS is None:
        return T.Plan("", lambda: "Prime Video and JioHotstar aren't set up yet. Try again "
                                  "in a moment.")
    return build_plan(_TOOLS, site, str(args.get("op") or "play"), args.get("title") or "")


COMMANDS = [
    {"bucket": "videos", "action": "streaming",
     "say": ["play Hunger Games Catching Fire on Prime Video", "watch Panchayat on Prime",
             "play The Night Manager on Hotstar", "prime video pe Mirzapur chalao"],
     "does": "Finds the film or show on Prime Video or JioHotstar in Brave and starts it. "
             "A title played once opens straight to its player next time.",
     "notes": ["fixed phrase", "goes full screen", "'terminate' stops it"]},
    {"bucket": "videos", "action": "streaming",
     "say": ["play Prime Video", "resume Hotstar", "continue watching on Prime Video"],
     "does": "Carries on with Prime Video or JioHotstar: the paused player, the player "
             "page, or the title page's own Play button.",
     "notes": ["fixed phrase", "goes full screen", "asks back when vague"]},
    {"bucket": "videos", "action": "streaming",
     "say": ["search Prime Video for Reacher", "find Aspirants on Hotstar",
             "type Catching Fire on Prime Video"],
     "does": "Shows the site's search results in Brave. Nothing plays.",
     "notes": ["fixed phrase"]},
    {"bucket": "videos", "action": "streaming",
     "say": ["open Reacher on Prime Video", "open Aspirants on Hotstar"],
     "does": "Opens that title's page on the site without playing it.",
     "notes": ["fixed phrase"]},
]
