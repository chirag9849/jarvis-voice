"""Watch a public web page (2026-12-25): "tell me when this page changes", "watch this page",
"tell me when the shortlist is up on this page", "watch this page for the word shortlist",
"what pages are you watching", "stop watching this page", "stop watching all pages". Free: no model.

"This page" is the address of the tab in front (as jarvis.summarize finds it). It is fetched with a
plain request of the PC's own: never his cookies, sign-in or netrc. Before every request, and again
after every redirect: http(s) only, never chats, mail, bank, payment or account pages, never an
address on this PC or his network, never nseindia.com, and only what the site's robots.txt allows.
The request goes to the very address that was checked (the name is not looked up a second time).
A page that needs a sign-in, is built by script or refuses is said so at once and not watched.

What is compared is the readable text, line by line, without clocks, "3 min ago", countdowns and
visit counters. A line never seen before is news (with a word: a new line that has the word, and
that watch then ends). Seen lines are remembered, so a turning banner is told once at most.

The list is data/pagewatch.json, so it lives over a restart. At most MAX_PAGES pages, about every
15 minutes, for KEEP_DAYS days; MAX_FAILS failed checks in a row (further apart each time) end a
watch, and he is told. No thread runs while nothing is watched."""
from __future__ import annotations

import hashlib
import json
import logging
import random
import re
import socket
import threading
import time
import zlib
from datetime import date, timedelta
from pathlib import Path
from urllib.parse import urljoin, urlsplit

from . import summarize as S
from . import titlemask
from .askpage import Answer
from .config import DATA_DIR
from .phone_brain import links

log = logging.getLogger("jarvis.pagewatch")

ACTIONS = frozenset({"page_watch"})
DEFAULTS = {"enabled": True}

FILE = DATA_DIR / "pagewatch.json"
EVERY_S = 15 * 60.0
OFFSET_S = 120.0             # so that pages added together are not asked together
LOOK_S = 20.0                # how often the thread looks for a page that is due
MAX_PAGES = 8
KEEP_DAYS = 14
MAX_FAILS = 8                # with the growing gaps: about 6 hours
MAX_BYTES = 2_000_000
TIMEOUT_S = 10.0
TOTAL_S = 20.0               # a page that trickles in is given up
MAX_HOPS = 5
ROBOTS_S = 24 * 3600.0
MIN_WORDS = 20               # fewer readable words than this: there is nothing to compare
SEEN_MOST = 4000             # line marks kept for one page
IDLE_S = 30.0                # nothing pressed this long: the note stays up until he is back
OURS = "pagewatch"           # the owner of the held box (Jarvis.held_by)

PRIVATE = "I don't watch chats, mail, bank, payment or account pages."
LOCAL = "I only watch public web pages, not addresses on this PC or your network."
NSE = "I don't watch nseindia.com: its terms forbid automated collection."
SIGN_IN = "I can't watch this page: it needs your sign-in, and I never use it."
NO_TEXT = ("I can't watch this page: a plain fetch gets almost no text (it is probably built by "
           "script, or needs a sign-in).")
ROBOTS = "I can't watch this page: the site's robots.txt asks programs not to read it."
NO_ROBOTS = "I couldn't check the site's robots.txt just now, so I'm not watching it. Try again later."
UNREACHED = "I couldn't reach this page, so I'm not watching it."
TOO_BIG = "I can't watch this page: it is too big."
NOT_PAGE = "I can only watch web pages, not PDFs or other files."
NOTHING = "Bring the web page you mean to the front and ask again."
NONE = "I'm not watching any page."
FULL = (f"I already watch {MAX_PAGES} pages. Stop one on its page, or say \"stop watching all pages\".")

COMMANDS = [
    {"bucket": "reading", "action": "page_watch", "title": "Tell me when a web page changes",
     "say": ["tell me when this page changes", "watch this page",
             "tell me when the shortlist is up on this page", "watch this page for the word shortlist",
             "what pages are you watching", "stop watching this page", "stop watching all pages"],
     "does": "Looks at the public page in front about every 15 minutes and says in the box what is "
             "new, or that your word is now there.",
     "notes": ["free, no AI", f"up to {MAX_PAGES} pages, for {KEEP_DAYS} days each",
               "never your sign-in, so not pages behind a login",
               "never chats, mail, bank or account pages, or nseindia.com"]},
]

_on = False
_hooks = None
_lock = threading.RLock()
_stop = threading.Event()
_thread: threading.Thread | None = None
_pages: list[dict] = []      # url, final, title, word, added, next, fails, last (marks), seen (marks)
_notes: list[dict] = []      # {box, plain, at}: news he has not been back for; at = when it was put up
_robots: dict = {}           # "https://host": (read at, rules)
clock = time.time            # tests
_get = None                  # tests: a fake _request
_resolve = socket.getaddrinfo


class Cant(Exception):
    """Not this page, in words for the box. `final`: trying again would not help."""

    def __init__(self, why: str, final: bool = False):
        super().__init__(why)
        self.final = final


# ---- the address -------------------------------------------------------------------------

def _public(host: str, port: int) -> list[str]:
    """The host's addresses, when every one is on the internet."""
    name = host.strip("[]").rstrip(".").lower()
    if name == "localhost" or name.endswith((".localhost", ".local", ".internal", ".lan", ".home.arpa")) \
            or "." not in name and ":" not in name:
        raise Cant(LOCAL, True)
    try:
        found = _resolve(name, port, 0, socket.SOCK_STREAM)
    except (OSError, UnicodeError):
        raise Cant(UNREACHED) from None
    ips = [str(entry[4][0]) for entry in found]
    if not all(links.is_public(ip) for ip in ips):
        raise Cant(LOCAL, True)
    if not ips:
        raise Cant(UNREACHED)
    return ips


def _check(url: str) -> tuple:
    """May this address be asked? Read the way requests reads it. Returns where to ask:
    (scheme, host, port, checked addresses, path)."""
    from urllib3.util import parse_url

    from .agent import classify
    try:
        u = parse_url(url)
    except ValueError:
        raise Cant(NOTHING, True) from None
    host = (u.host or "").rstrip(".").lower()
    if u.scheme not in ("http", "https") or not host or u.auth or "\\" in url:
        raise Cant(NOTHING, True)
    if host == "nseindia.com" or host.endswith(".nseindia.com"):
        raise Cant(NSE, True)
    kind = classify("", "", url)[0]
    if S.private_page(url) or kind != "ok":
        raise Cant(SIGN_IN if kind == "signin" or re.search(r"(?i)/(?:log[io]n|sign-?in|auth)\b", u.path or "")
                   else PRIVATE, True)
    port = u.port or (443 if u.scheme == "https" else 80)
    return u.scheme, host.strip("[]"), port, _public(host, port), u.request_uri


def _request(url: str, to: tuple, headers: dict):
    """One GET to an address _check passed, on the PC's own connection: no proxy, cookie or netrc."""
    from requests.certs import where         # the certificates requests trusts
    scheme, host, port, ips, path = to
    for ip in ips:
        try:
            conn = links.connect(scheme, host, ip, port, TIMEOUT_S, where())
            break
        except OSError:                      # IPv6 with no route, say: the next checked one
            if ip == ips[-1]:
                raise
    try:
        conn.request("GET", path, headers={**headers, "Connection": "close"})
        r = conn.getresponse()
    except BaseException:
        conn.close()
        raise
    if conn.sock:                            # the server keeps the line open: r.close() hangs up
        conn.sock.close()
    return r


def _open(url: str, to: tuple):
    """One request, no redirect followed. (status, headers, body)."""
    end = time.monotonic() + TOTAL_S
    try:
        r = (_get or _request)(url, to=to, headers={"User-Agent": S._UA, "Accept-Language": "en-IN,en;q=0.9",
                                                    "Accept-Encoding": "gzip"})
        try:
            body, status = bytearray(), int(r.status)
            if status < 300:
                packed = str((r.headers or {}).get("Content-Encoding") or "").lower()
                unzip = zlib.decompressobj(47) if packed in ("gzip", "x-gzip", "deflate") else None
                # read1: what has arrived, not a full block, so a trickle meets the time limit.
                while part := r.read1(65536):
                    body += unzip.decompress(part, MAX_BYTES + 1 - len(body)) if unzip else part
                    if len(body) > MAX_BYTES:
                        raise Cant(TOO_BIG, True)
                    if time.monotonic() > end:
                        raise Cant(UNREACHED)
                if getattr(r, "length", None):          # cut off before the length it gave
                    raise Cant(UNREACHED)
            return status, r.headers or {}, bytes(body)
        finally:
            r.close()
    except Cant:
        raise
    except Exception as e:
        log.info("pagewatch: a request failed (%s)", type(e).__name__)
        raise Cant(UNREACHED) from None


def _follow(url: str, rules: bool = True):
    """(final address, status, headers, body), each hop checked."""
    for _ in range(MAX_HOPS + 1):
        to = _check(url)
        if rules and not _allowed(url):
            raise Cant(ROBOTS, True)
        status, headers, body = _open(url, to)
        where = headers.get("Location") or headers.get("location")
        if status not in (301, 302, 303, 307, 308) or not where:
            return url, status, headers, body
        url = urljoin(url, where)
    raise Cant(UNREACHED)


# ---- robots.txt --------------------------------------------------------------------------

def _rules(text: str) -> list[tuple[bool, str]]:
    """(allow, path pattern) of the groups for us: our own name's, else "*"'s (RFC 9309)."""
    groups: dict[str, list] = {}
    names, open_names = [], False
    for line in text.splitlines():
        key, sep, value = line.split("#")[0].partition(":")
        key, value = key.strip().lower(), value.strip()
        if not sep:
            continue
        if key == "user-agent":
            if not open_names:
                names, open_names = [], True
            names.append(value.lower())
            groups.setdefault(value.lower(), [])
        elif key in ("allow", "disallow"):
            open_names = False
            for n in names:
                if value:
                    groups[n].append((key == "allow", value))
    ours = [n for n in groups if n.startswith("jarvis")]
    return [r for n in (ours or ["*"]) for r in groups.get(n, [])]


def _robots_allows(rules: list, path: str) -> bool:
    """The longest matching rule wins, an allow over a disallow of the same length."""
    best = (0, True)
    for allow, pat in rules:
        end = pat.endswith("$")
        rx = ".*".join(re.escape(p) for p in pat.rstrip("$").split("*")) + ("$" if end else "")
        if re.match(rx, path) and (len(pat), allow) > best:
            best = (len(pat), allow)
    return best[1]


def _allowed(url: str) -> bool:
    u = urlsplit(url)
    origin, now = f"{u.scheme}://{u.netloc}".lower(), clock()
    got = _robots.get(origin)
    if got is None or now - got[0] >= ROBOTS_S:
        try:
            _, status, _, body = _follow(origin + "/robots.txt", rules=False)
        except Cant as e:
            if str(e) in (UNREACHED, TOO_BIG):
                raise Cant(NO_ROBOTS) from None
            raise
        if status == 200:
            rules = _rules(body.decode("utf-8", "replace"))
        elif status in (401, 403):
            rules = [(False, "/")]
        elif 400 <= status < 500:
            rules = []
        else:
            raise Cant(NO_ROBOTS)
        got = _robots[origin] = (now, rules)
    return _robots_allows(got[1], (u.path or "/") + (f"?{u.query}" if u.query else ""))


# ---- the text ----------------------------------------------------------------------------

_BLOCKS = ("address article aside blockquote br caption dd div dl dt fieldset figure footer h1 h2 h3 h4 h5 "
           "h6 header hr li main marquee nav ol p pre section table tbody thead tr ul").split()
_MONTH = (r"(?:jan(?:uary)?|feb(?:ruary)?|mar(?:ch)?|apr(?:il)?|may|june?|july?|aug(?:ust)?|sep(?:t(?:ember)?)?|"
          r"oct(?:ober)?|nov(?:ember)?|dec(?:ember)?)")
_DAY = r"(?:(?:mon|tues?|wed(?:nes)?|thu(?:rs)?|fri|satur|sat|sun)(?:day)?)"
_DATE = (rf"(?:{_DAY},? +)?(?:\d{{1,2}}(?:st|nd|rd|th)?[ \-/]{_MONTH}[ ,\-/]*\d{{0,4}}|"
         rf"{_MONTH}\.? +\d{{1,2}}(?:st|nd|rd|th)?(?:,? +\d{{4}})?|\d{{1,4}}[\-/.]\d{{1,2}}[\-/.]\d{{1,4}}|"
         rf"today|yesterday)")
_TIME = r"\d{1,2}:\d{2}(?::\d{2})?(?: ?[ap]\.?m\b\.?)?(?: ?(?:ist|gmt|utc)\b)?"
_UNIT = r"(?:seconds?|secs?|minutes?|mins?|hours?|hrs?|days?|weeks?|months?|years?)"
_COUNTED = r"(?:visitors?|visits?|hits|page ?views?|views?|applicants?|likes?|shares?|comments?|downloads)"
_TICKS = [re.compile(p, re.I) for p in (
    r"\b\d{1,2}:\d{2}:\d{2}(?: ?[ap]\.?m\b\.?)?",
    rf"(?:\b(?:\d+|a|an|one|few|several)\+? ?(?:{_UNIT}|[smhdw]\b)(?: (?:and )?\d+ ?{_UNIT})? ago\b|\bjust now\b)",
    rf"\b(?:\d+ ?{_UNIT},? )*\d+ ?{_UNIT} (?:left|remaining|to go)\b",
    rf"\b(?:last (?:updated?|modified|refreshed)|page generated|updated)(?: on| at)? ?[:\-]? ?(?:{_DATE})"
    rf"(?:,? (?:at )?{_TIME})?",
    rf"(?:\b\d[\d,.]*[km]?\+? (?:people )?(?:{_COUNTED}|viewing|watching|online)\b|"
    rf"\b(?:{_COUNTED}|users online|online users)(?: count| number| no\.?)? ?[:\-#]? ?\d[\d,.]*[km]?\+?)",
)]
_FILLER = re.compile(rf"(?i)\b(?:{_DAY}|{_MONTH}|[ap]\.?m|ist|gmt|utc|hrs|st|nd|rd|th|date|time|today|is|"
                     rf"{_UNIT})\b")
_CLOCKLIKE = re.compile(rf"(?i){_TIME}|\b\d+ ?(?:secs?|seconds?|mins?|minutes?|hrs?|hours?|days?)\b")


def _todays() -> re.Pattern:
    """Today's and yesterday's date as a page's header writes them."""
    out = []
    for d in (date.fromtimestamp(clock()), date.fromtimestamp(clock()) - timedelta(days=1)):
        m = d.strftime("%b").lower() + r"[a-z]*"
        out += [rf"\b0?{d.day}(?:st|nd|rd|th)?[ \-/]{m}[ ,\-/]*(?:{d.year}|{d.year % 100})?\b",
                rf"\b{m}\.? 0?{d.day}(?:st|nd|rd|th)?(?:,? {d.year})?\b",
                rf"\b0?{d.day}[\-/.]0?{d.month}[\-/.](?:{d.year}|{d.year % 100})\b",
                rf"\b{d.year}-0?{d.month}-0?{d.day}\b"]
    return re.compile("|".join(out), re.I)


def steady(lines: list[str]) -> list[str]:
    """The lines without what only ticks."""
    today, out = _todays(), []
    for line in lines:
        line = " ".join(line.split())
        for rx in _TICKS:
            line = rx.sub("", line)
        # A line that is nothing but a clock, a countdown or today's date.
        if not re.search(r"[^\W\d_]", _FILLER.sub("", line)) and (_CLOCKLIKE.search(line) or today.search(line)):
            continue
        line = " ".join(line.split()).strip(" |\u00b7\u2022-:,")
        if len(line) >= 2 and re.search(r"\w", line):
            out.append(line)
    unit, label = re.compile(rf"(?i){_UNIT}"), re.compile(rf"(?i)(?:total )?(?:{_COUNTED})(?: count)?")
    keep = []
    for i, line in enumerate(out):       # a countdown or counter that stands in boxes of its own
        near = out[max(i - 1, 0):i] + out[i + 1:i + 2]
        if re.fullmatch(r"[\d,.]+", line) and (any(unit.fullmatch(n) for n in near)
                                               or i and label.fullmatch(out[i - 1])):
            continue
        keep.append(line)
    return keep


def readable(markup) -> tuple[str, list[str], bool]:
    """(title, lines, has a password box). Forms stay: many result pages are one big form."""
    from bs4 import BeautifulSoup
    soup = BeautifulSoup(markup, "html.parser")
    title = " ".join(soup.title.get_text().split()) if soup.title else ""
    password = soup.find("input", attrs={"type": re.compile("(?i)^password$")}) is not None
    for tag in soup(["title", "script", "style", "noscript", "svg", "template", "iframe", "select",
                     "button", "input"]):
        tag.decompose()
    for tag in soup.find_all(_BLOCKS):
        tag.insert_before("\n")
        tag.insert_after("\n")
    return title, steady((soup.body or soup).get_text(" ").split("\n")), password


def fetch(url: str) -> tuple[str, str, list[str]]:
    """(final address, title, lines) of a public page. Cant, in words for the box."""
    final, status, headers, body = _follow(url)
    if status in (401, 407):
        raise Cant(SIGN_IN)
    if status >= 300:
        raise Cant(f"I can't watch this page: the site refused or lost it (HTTP {status}).")
    kind = str(headers.get("Content-Type") or headers.get("content-type") or "").lower()
    if kind and not re.search(r"html|text/plain", kind):
        raise Cant(NOT_PAGE, True)
    charset = re.search(r"charset=\"?([\w\-]+)", kind)
    try:
        markup = body.decode(charset[1], "replace") if charset else body
    except LookupError:
        markup = body
    if "text/plain" in kind:
        text = body.decode("utf-8", "replace") if isinstance(markup, bytes) else markup
        title, lines, password = "", steady(text.split("\n")), False
    else:
        title, lines, password = readable(markup)
    words = sum(len(x.split()) for x in lines)
    if password and words < 150 or words < MIN_WORDS and re.search(r"(?i)\b(?:log ?in|sign ?in)\b",
                                                                    " ".join(lines)):
        raise Cant(SIGN_IN)
    if words < MIN_WORDS:
        raise Cant(NO_TEXT)
    return final, title, lines[:SEEN_MOST]


def _mark(line: str) -> str:
    return hashlib.sha1(line.lower().encode("utf-8", "replace")).hexdigest()[:12]


def _has(word: str, line: str) -> bool:
    """"shortlist" is in "Shortlisted"; "results" in "Result"; a short word only as itself."""
    parts = [p[:-1] if len(p) > 4 and p.endswith("s") else p for p in word.split()]
    rx = r"\W+".join(re.escape(p) + (r"\w*" if len(p) > 3 else "") for p in parts)
    return re.search(rf"(?<!\w){rx}(?!\w)", line, re.I) is not None


# ---- the list ----------------------------------------------------------------------------

def _load() -> None:
    try:
        data = json.loads(Path(FILE).read_text(encoding="utf-8"))
        pages = [p for p in data["pages"] if isinstance(p, dict) and
                 {"url", "final", "title", "word", "added", "next", "fails", "last", "seen"} <= set(p)]
        # After a restart its box is gone: what he was not back for is put up again.
        notes = [dict(n, at=None) for n in data.get("notes", [])
                 if isinstance(n, dict) and {"box", "plain"} <= set(n)]
    except FileNotFoundError:
        return
    except Exception as e:
        log.warning("pagewatch: couldn't read its list (%s)", type(e).__name__)
        return
    with _lock:
        _pages[:], _notes[:] = pages, notes


def _save() -> None:
    with _lock:
        if not _on:                  # shut down empties the list in memory, never the file
            return
        data = json.dumps({"pages": _pages, "notes": _notes}, ensure_ascii=False)
        try:
            p = Path(FILE)
            p.parent.mkdir(parents=True, exist_ok=True)
            tmp = p.with_suffix(".tmp")
            tmp.write_text(data, encoding="utf-8")
            tmp.replace(p)
        except OSError as e:
            log.warning("pagewatch: couldn't save its list (%s)", type(e).__name__)


def _key(url: str) -> str:
    u = urlsplit(url)
    return f"{(u.hostname or '').removeprefix('www.')}{u.path.rstrip('/')}?{u.query}"


def _same(url: str) -> list[dict]:
    k = _key(url)
    return [p for p in _pages if k in (_key(p["url"]), _key(p["final"]))]


def _host(url: str) -> str:
    return (urlsplit(url).hostname or "").removeprefix("www.")


def _name(p: dict) -> str:
    title = titlemask.shown(p["title"], "", p["final"]) if p["title"] else ""
    if len(title) > 70:
        title = title[:70].rsplit(" ", 1)[0]
    return f"{title} ({_host(p['final'])})" if title else _host(p["final"])


# ---- the orders --------------------------------------------------------------------------

def _front() -> tuple[str, str]:
    """(address of the page in front, "") or ("", why there is none)."""
    try:
        front = S._front()
        if (front.get("exe") or "") in S.CHAT_APPS:
            return "", PRIVATE
        kind, got = S.target(front)
    except Exception as e:
        log.warning("pagewatch: couldn't see the page in front (%s)", type(e).__name__)
        return "", NOTHING
    if kind != "window":
        return "", NOT_PAGE if kind == "pdf" else NOTHING
    url = S._norm_url(got.get("url") or "")
    return (url, "") if re.match(r"(?i)https?://", url) else ("", NOTHING)


def watch(word: str = "") -> str:
    url, why = _front()
    if not url:
        return why
    with _lock:
        if len(_pages) >= MAX_PAGES and not _same(url):
            return FULL
    S._say("Checking the page")
    try:
        final, title, lines = fetch(url)
    except Cant as e:
        return str(e)
    now = clock()
    marks = [_mark(x) for x in lines]
    page = {"url": url, "final": final, "title": title[:200], "word": word, "added": now,
            "next": now + EVERY_S + random.uniform(0, OFFSET_S), "fails": 0, "last": marks, "seen": marks}
    with _lock:
        for old in _same(url) + _same(final):
            if old in _pages:
                _pages.remove(old)
        if len(_pages) >= MAX_PAGES:
            return FULL
        _pages.append(page)
    _save()
    _start()
    log.info("pagewatch: watching %d", len(_pages))
    if not word:
        then = "tell you when something on it changes"
    elif any(_has(word, x) for x in lines):
        then = f"tell you when a new line with \"{word}\" appears (the word is on it already)"
    else:
        then = f"tell you when \"{word}\" appears on it"
    return Answer(f"Watching {_name(page)}.\nI'll look about every 15 minutes for {KEEP_DAYS} days and {then}.",
                  "I'm watching that page.")


def listing() -> str:
    now = clock()
    with _lock:
        pages = list(_pages)
    if not pages:
        return NONE
    lines = [f"Watching {len(pages)} page{'s' if len(pages) > 1 else ''}:"]
    for i, p in enumerate(pages, 1):
        days = max(1, int((p["added"] + KEEP_DAYS * 86400 - now) // 86400) + 1)
        days = min(days, KEEP_DAYS)
        word = f", for \"{p['word']}\"" if p["word"] else ""
        lines.append(f"{i}. {_name(p)}{word}, {days} day{'s' if days > 1 else ''} left")
    return Answer("\n".join(lines), f"Watching {len(pages)} pages.")


def unwatch(every: bool = False) -> str:
    with _lock:
        n = len(_pages)
    if not n:
        return NONE
    if every:
        with _lock:
            _pages.clear()
        _save()
        return "OK, I stopped watching " + ("that page." if n == 1 else f"all {n} pages.")
    url, why = _front()
    if not url:
        return f"{why} Or say \"stop watching all pages\"."
    with _lock:
        hits = _same(url)
        for p in hits:
            _pages.remove(p)
    if not hits:
        return "I'm not watching this page. Ask \"what pages are you watching\" to see the list."
    _save()
    return "OK, I stopped watching this page."


# ---- the checks --------------------------------------------------------------------------

def _short(line: str, word: str) -> str:
    """One box line of what is new: with a word, the sentence that has it."""
    if len(line) > 160:
        parts = re.split(r"(?<=[.!?]) +", line)
        line = next((p for p in parts if word and _has(word, p)), parts[0])
    if len(line) > 160:
        at = line.lower().find(word.lower()[:4]) if word else 0
        start = line.rfind(" ", 0, max(at - 60, 0)) + 1
        line = line[start:start + 150].rsplit(" ", 1)[0] + " (and more)"
    return titlemask.mask(line)


def _end(p: dict, box: str) -> None:
    """The watch is over, and he is told."""
    with _lock:
        if any(x is p for x in _pages):
            _pages.remove(p)
            _notes.append({"box": box, "plain": f"A page watch on {_host(p['final'])} ended."})


def _check_page(p: dict) -> None:
    name = _name(p)
    if clock() - p["added"] >= KEEP_DAYS * 86400:
        _end(p, f"I stopped watching {name}: the {KEEP_DAYS} days are over. Say \"watch this page\" on it "
                "to go on.")
        return
    try:
        final, _, lines = fetch(p["url"])
    except Cant as e:
        why = str(e).removeprefix("I can't watch this page: ")
        with _lock:
            p["fails"] += 1
            p["next"] = clock() + EVERY_S * min(p["fails"], 4) + random.uniform(0, OFFSET_S)
        if e.final or p["fails"] >= MAX_FAILS:
            _end(p, f"I stopped watching {name}. {why[:1].upper()}{why[1:]}")
        return
    marks = [_mark(x) for x in lines]
    seen, now_set = set(p["seen"]), set(marks)
    fresh = [x for x in lines if _mark(x) not in seen]
    news = ""
    if p["word"]:
        hit = next((x for x in fresh if _has(p["word"], x)), None)
        if hit:
            news = (f"\"{p['word']}\" is now on {name}.\n{_short(hit, p['word'])}\n"
                    "I've stopped watching it.")
    elif fresh:
        best = next((x for x in fresh if len(x.split()) >= 3), fresh[0])
        news = f"Page changed: {name}\nNew: {_short(best, '')}"
    elif set(p["last"]) - now_set and not now_set - set(p["last"]):
        news = f"Page changed: {name}\nSomething was taken off it."
    with _lock:
        if not any(x is p for x in _pages):
            return                               # "stop watching" came first
        p["final"], p["fails"], p["last"] = final, 0, marks
        p["seen"] = list(dict.fromkeys(marks + p["seen"]))[:2 * SEEN_MOST]
        p["next"] = clock() + EVERY_S + random.uniform(0, OFFSET_S)
        if news:
            _notes.append({"box": news, "plain": f"A page you watch on {_host(final)} has news."})
            if p["word"]:
                _pages.remove(p)


def tick(stop: threading.Event | None = None) -> bool:
    """Asks the pages that are due, shows what may show now. False: nothing is left to do."""
    now = clock()
    with _lock:
        due = [p for p in _pages if p["next"] <= now]
    for p in due:
        if stop is not None and stop.is_set():
            break
        _check_page(p)
    if due:
        _save()
    _tell()
    with _lock:
        return bool(_pages or _notes)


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
            log.debug("pagewatch: a check failed (%s)", type(e).__name__)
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
    """Puts up the news that waits. While he is away it stays in the list, so that later news is shown
    with it, until a key or the mouse after it was put up says he is back."""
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
    log.info("pagewatch: %d notes shown", len(notes))
    if idle < IDLE_S and not _away():            # his next key would close a held box at once
        _hooks.show(box, status="Page watch", hold_s=15.0)
        with _lock:
            _notes[:] = [n for n in _notes if not any(n is x for x in notes)]
    else:
        plain = " ".join(n["plain"] for n in new or notes)
        _hooks.show_until_input(Answer(box, plain), status="Page watch", owner=OURS)
        if _held_by() == OURS:                   # else it was not put up: tried again
            with _lock:
                for n in notes:
                    n["at"] = now
    _save()


def _loop(stop: threading.Event) -> None:
    while not stop.wait(LOOK_S):
        try:
            if not tick(stop):
                with _lock:
                    if not _pages and not _notes:        # none was added meanwhile
                        stop.set()
        except Exception as e:                   # never its words: they may hold page text
            log.warning("pagewatch: a check failed (%s)", type(e).__name__)


def _start() -> None:
    global _thread, _stop
    with _lock:
        if _hooks is None or not (_pages or _notes) or \
                _thread is not None and _thread.is_alive() and not _stop.is_set():
            return
        _stop = threading.Event()
        _thread = threading.Thread(target=_loop, args=(_stop,), daemon=True, name="jarvis-pagewatch")
        _thread.start()


# ---- the words ---------------------------------------------------------------------------

_POL = r"(?:(?:can you|could you|will you|please|jarvis|okay|ok|hey|just|and|now) )*"
_END = r"(?: (?:please|for me|jarvis))*"
_PAGE = r"(?:this|that|the current) (?:web ?page|page)"
_TELL = r"(?:tell|notify|alert|inform|ping|let) me(?: know)?"
_WHEN = r"(?:when|once|as soon as|whenever)"
_NEWS = r"(?:a change|any change|an update|any update|anything new|something new)"
_CHANGES = (r"(?:changes|changed|has changed|gets changed|is changed|updates|is updated|gets updated|has been "
            r"updated|has an update|has (?:anything|something) new)")
_KEEP = r"(?:watch|monitor|keep (?:an eye on|a watch on|watching|checking))"
_CHANGE_FORMS = (
    rf"{_TELL} if {_PAGE} (?:changes|updates|is updated|gets updated|gets changed)",
    rf"{_TELL} {_WHEN} {_PAGE} {_CHANGES}",
    rf"{_WHEN} {_PAGE} {_CHANGES} {_TELL}",
    rf"{_TELL} {_WHEN} (?:anything|something) (?:changes|is new) on {_PAGE}",
    rf"{_TELL} {_WHEN} there(?:'s| is) {_NEWS} (?:on|to) {_PAGE}",
    rf"{_TELL} (?:about|of) (?:any )?(?:changes|updates) (?:on|to) {_PAGE}",
    rf"{_KEEP} {_PAGE}(?: for me)?(?: for (?:any )?(?:changes?|updates?|anything new|a while))?"
    rf"(?: and {_TELL}(?: {_WHEN} it changes)?)?",
)
_WORD_FORMS = (
    rf"{_KEEP} {_PAGE} for (?P<w>.+?)(?: and {_TELL})?",
    rf"{_TELL} {_WHEN} (?P<w>.+?) (?:appears?|shows? up|comes? (?:up|out)|goes (?:up|live)|"
    rf"(?:is|are|gets?|has been|have been)(?: now)? (?:up|out|live|announced|published|released|posted|"
    rf"uploaded|declared|available)) on {_PAGE}",
    rf"{_TELL} {_WHEN} {_PAGE} (?:says|mentions|lists|shows|has (?=(?:the )?(?:word|words|phrase) )) ?(?P<w>.+)",
)
_UNWATCH = (rf"(?:stop (?:watching|monitoring|checking|keeping an eye on)|unwatch) "
            rf"(?:(?P<all>(?:all (?:of )?)?(?:(?:the|my|these|those) )?(?:watched )?(?:web )?pages|"
            rf"every (?:web )?page)|{_PAGE})(?: (?:any ?more|now))?")
_LIST = (r"(?:(?:what|which|how many) (?:web )?pages (?:are you|do you) (?:watching|keeping an eye on|watch|"
         r"monitoring)(?: (?:now|right now))?|(?:show|list|show me|tell me) (?:(?:the|my) )?(?:watched (?:web )?pages|"
         r"(?:web )?pages (?:you're|you are) watching))")


def _rx(*forms: str) -> list[re.Pattern]:
    return [re.compile(rf"{_POL}(?:{f}){_END}") for f in forms]


_CHANGE, _WORD, _STOPS, _LISTS = _rx(*_CHANGE_FORMS), _rx(*_WORD_FORMS), _rx(_UNWATCH), _rx(_LIST)
# Said where the word goes, but no word: the page changing at all.
_ANY = frozenset(("changes", "change", "updates", "update", "any changes", "any change", "any updates",
                  "anything", "something", "anything new", "something new", "new things", "me", "a while",
                  "a bit", "there is a change", "there's a change"))
_NOT_A_WORD = frozenset("""and or then but if when while me you it this that i we he she they page webpage my
load loads loaded loading open opened close closed done finished ends play pause send up on in for""".split())


def _word(said: str) -> str | None:
    """The word he wants, "" for any change, None when it isn't a word to look for."""
    w = said.strip(" '\"")
    if w in _ANY or re.fullmatch(r"(?:any )?(?:new )?(?:changes?|updates?)(?: on it)?", w):
        return ""
    w = re.sub(r"^(?:(?:the|a|an|any) )?(?:(?:word|words|phrase|text) )?(?:(?:the|a|an|new) )?", "", w)
    w = w.strip(" '\"")
    parts = w.split()
    if not parts or len(parts) > 4 or len(w) < 2 or set(parts) & _NOT_A_WORD - {"closed", "open"} or \
            re.search(r"\b(?:minutes?|hours?|seconds?|days?)$", w):
        return None
    return w


def _one(text: str) -> dict | None:
    from .commands import normalize
    t = normalize((text or "").replace("\u2019", "'"))
    if not t or len(t.split()) > 18:
        return None
    for rx in _STOPS:
        if m := rx.fullmatch(t):
            return {"do": "stop_all" if m["all"] else "stop"}
    if any(rx.fullmatch(t) for rx in _LISTS):
        return {"do": "list"}
    if any(rx.fullmatch(t) for rx in _CHANGE):
        return {"do": "watch", "word": ""}
    for rx in _WORD:
        if m := rx.fullmatch(t):
            word = _word(m["w"])
            return None if word is None else {"do": "watch", "word": word}
    return None


def match(text: str, alt: str | None = None):
    """Whole requests only (a design rule)."""
    if not _on:
        return None
    got = _one(text)
    if got is None:
        return None
    if alt and alt.strip():
        if got["do"] == "watch" and re.search(r"(?i)\b(?:don['\u2019]?t|do not|never)\b", alt):
            return None
        other = _one(alt)
        if other is None:
            return ("page_watch", got) if re.search(r"\bpages?\b", alt.lower()) else None
        if other["do"] != got["do"]:
            return False
    return "page_watch", got


def asks(text: str):
    return match(text)


def plan(name: str, args: dict | None = None):
    if name not in ACTIONS:
        return None
    from .tools import Plan, ToolError
    a = dict(args or {})
    do, word = a.get("do"), " ".join(str(a.get("word") or "").split())[:60]
    if do == "watch":
        return Plan("Page watch  \u00b7  " + (f"for \"{word}\"" if word else "watch this page"),
                    lambda: watch(word))
    if do == "list":
        return Plan("Page watch  \u00b7  the list", listing)
    if do in ("stop", "stop_all"):
        return Plan("Page watch  \u00b7  stop", lambda: unwatch(do == "stop_all"))
    raise ToolError("Say \"watch this page\".")


# ---- on and off --------------------------------------------------------------------------

def enable(cfg: dict | None = None, hooks=None) -> None:
    global _on, _hooks
    _on, _hooks = bool((cfg or {}).get("enabled", True)), hooks
    if _on:
        _load()


def start(hooks=None) -> None:
    """After a restart: what was watched is watched on, a little after the start."""
    now = clock()
    with _lock:
        for p in _pages:
            if p["next"] <= now:
                p["next"] = now + random.uniform(60, 60 + OFFSET_S)
    _start()


def stop() -> None:
    """Shut down (a design rule): the checks end; the list stays in its file."""
    global _on, _hooks
    _on, _hooks = False, None
    _stop.set()
    with _lock:
        _pages.clear()
        _notes.clear()
    _robots.clear()
