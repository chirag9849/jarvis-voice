"""Remember where I was (owner item 11, 2026-11-20): what was in front and what played,
so "open the video I was watching last night", "reopen the PDF from this morning",
"what was I reading yesterday afternoon" and "go back to the page I had open before
lunch" work. And "what do you remember about X" lists exactly what memory.json holds.

No screenshots, no local model (a design rule). A poller every `interval_s` (2 s) reads the
window in front (GetForegroundWindow + its title + its program: ~0.03 ms), Brave's
address only when Brave's title changed (UI Automation, ~28 ms), a player's or reader's
file from its command line only when its title changed, and Windows' media sessions
through the helper Jarvis already runs (`media.shared()`, ~2-3 ms). It writes a line to
`data/history.jsonl` only when something changed (the same title twice is one line).

Never stored (`private()`): WhatsApp and other chats, mail (Gmail, Outlook, ...),
banking / payment / trading pages, password managers, private / incognito windows, the
lock screen and sign-in prompts, and Jarvis's own windows. Lines older than `keep_days`
(30) are dropped at most once a day; the file is capped at `max_mb` (20 MB, the oldest
quarter goes). Off until `enable()`; the poller runs only between `start()` and
`stop()` ("shut down" stops it, rule 8).

Asking: `match()` reads the request (time words, kind words, keywords), `find()` ranks
what was seen in that time, and when several fit about as well Claude Haiku picks among
the top 5 by title (`pick()`, purpose "history pick", charged to the credit / spend
ledger). "What was I reading" answers in the box; "open / reopen" opens it again (a page
in Brave reusing its tab, a file through Jarvis's own open path).
"""
from __future__ import annotations

import ctypes
import json
import logging
import math
import os
import re
import threading
import time
from datetime import datetime, timedelta
from pathlib import Path
from urllib.parse import quote, unquote, unquote_plus

from jarvis.config import DATA_DIR

from . import livestate, timing, titlemask, whichbrowser

log = logging.getLogger("jarvis")

FILE = DATA_DIR / "history.jsonl"
ACTIONS = frozenset({"recall", "memory_about"})
DEFAULTS = {
    "enabled": True,
    "interval_s": 2.0,          # how often the poller looks (it writes only on a change)
    "keep_days": 30,
    "max_mb": 20,
    "pick": True,               # Claude Haiku picks when several fit about as well
    "pick_model": "claude-haiku-5-5",
    "pick_timeout_s": 8.0,
}

NOTHING = "I don't remember anything like that."
OFF = "History is off."

_cfg: dict = dict(DEFAULTS)
_on = False
_ex: dict = {}              # stand-ins from enable() (tests): front, url, media, path, ...
_memory = None
_tools = None
_hooks = None
_rec: "Recorder | None" = None
_thread: threading.Thread | None = None
_stop = threading.Event()
_file_lock = threading.Lock()


def enable(cfg: dict | None = None, memory=None, tools=None, hooks=None, **fakes) -> None:
    """Turn it on (app._startup). cfg: [history] overrides. memory: jarvis.memory.Memory
    (for "what do you remember about X"). tools: the app's Tools (its Brave path and its
    file opening). fakes (tests): front(), url(hwnd), media(), path(pid, title), clock(),
    client (an Anthropic client), charge(usage, model, purpose), paused(api),
    open_url(url, title), open_file(path)."""
    global _cfg, _on, _ex, _memory, _tools, _hooks
    _cfg = dict(DEFAULTS, **(cfg or {}))
    _on = bool(_cfg.get("enabled", True))
    _ex = dict(fakes)
    _memory, _tools, _hooks = memory, tools, hooks


def disable() -> None:
    global _cfg, _on, _ex, _memory, _tools, _hooks
    stop()
    _cfg, _on, _ex, _memory, _tools, _hooks = dict(DEFAULTS), False, {}, None, None, None


def enabled() -> bool:
    return _on


def _clock() -> float:
    return (_ex.get("clock") or time.time)()


# ---- what is never stored ----------------------------------------------------------------

PRIVATE_EXES = {
    "whatsapp.exe", "whatsapp.root.exe", "whatsappdesktop.exe", "telegram.exe",
    "signal.exe", "discord.exe", "slack.exe", "teams.exe", "ms-teams.exe",
    "outlook.exe", "olk.exe", "hxoutlook.exe", "hxmail.exe", "thunderbird.exe",
    "mailspring.exe", "1password.exe", "bitwarden.exe", "keepass.exe", "keepassxc.exe",
    "dashlane.exe", "lastpass.exe", "enpass.exe", "nordpass.exe", "proton pass.exe",
    "lockapp.exe", "logonui.exe", "credentialuibroker.exe", "consent.exe",
    "python.exe", "pythonw.exe",           # Jarvis itself (and its training windows)
}
# Words in a title or an address that mean "don't keep this". Over-skipping is fine.
_PRIVATE_RX = re.compile(
    r"whats ?app|telegram|signal messenger|messenger\.com|instagram\.com/direct|"
    r"\b(?:direct messages?|inbox)\b|"
    r"gmail|mail\.google|outlook|hotmail|live\.com/mail|yahoo mail|mail\.yahoo|proton ?mail|"
    r"\bmail\b|zoho mail|"
    r"\bbank(?:ing)?\b|netbanking|net banking|onlinesbi|\bsbi\b|hdfc|icici|axis ?bank|kotak|"
    r"\byes ?bank\b|\bidfc\b|\bpnb\b|paypal|razorpay|paytm|phonepe|\bgpay\b|pay\.google|"
    r"google pay|\bupi\b|billing|\bcheckout\b|\bpayments?\b|credit card|debit card|"
    r"zerodha|kite\.|groww|upstox|angel ?one|coinbase|binance|wazirx|coindcx|"
    r"password|passwords\.google|1password|bitwarden|lastpass|dashlane|keepass|"
    r"\bsign ?in\b|\blog ?in\b|accounts\.google|\b2fa\b|\botp\b|"
    r"\bprivate\b|incognito|inprivate|\btor\b|"
    r"\bjarvis\b", re.I)


# Keys, tokens, codes, sessions and signatures in an address are never saved (2026-12-25).
_SECRET_NAME = re.compile(
    r"^(?:.*[_.-])?(?:key|sig|sid|jwt|otp|pwd|auth|hmac|ticket|sess|session|signature|credentials?|"
    r"authorization|passw(?:or)?d|passcode)$|(?:token|secret|api_?key|access_?key|auth_?key|session_?id|sessid)$|"
    r"^(?:(?:auth|oauth|oob|otp|verif\w+|security|login|reset|invite)[_-]?)?code$", re.I)
_PLAIN_KEY = re.compile(r"^(?:sort|order|group|filter)[_.-]?key$", re.I)
# What he searched for, or which video, file, page or place: needed to open it again. Only a
# known kind of key (_KEY_SHAPE) is hidden in these.
_PLAIN_NAME = re.compile(
    r"^(?:.*id|v|list|p|q|k|s|wd|.*query|.*search|.*keywords?|_nkw|terms?|text|title|name|slug|sourcedoc|"
    r"file(?:name)?|path|folder|rootfolder|asin|sku|place|origin|destination|[sd]addr|data|pb)$", re.I)
_UUID = re.compile(r"[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}", re.I)
_KEY_SHAPE = re.compile(
    r"\b(?:sk-[\w-]{16,}|[spr]k_(?:live|test)_\w{10,}|gh[pousr]_\w{20,}|github_pat_\w{20,}|AKIA[0-9A-Z]{16}|"
    r"AIza[\w-]{30,}|xox[abprs]-[\w-]{10,}|eyJ[\w-]{8,}\.[\w-]{8,}(?:\.[\w-]*)?)")
_MIXED = re.compile(r"(?<=[A-Za-z])(?=\d)|(?<=\d)(?=[A-Za-z])")
HIDDEN = "hidden"


def _random(raw: str) -> bool:
    """A value that looks made by a machine: long, letters and digits mixed. Not words
    ("rtx4070ti+vs+rx7800xt", "top-10-films"), not an address or a path."""
    val = unquote_plus(raw)
    if _UUID.search(val):
        return True
    if len(val) < 20 or re.search(r"\s|://|^/", val) or len(_MIXED.findall(val)) < 3:
        return False
    return bool(re.search(r"[A-Za-z0-9]{16}", val) or re.search(r"[a-z]", val) and re.search(r"[A-Z]", val))


def safe_url(url: str) -> str:
    """The address with its secrets hidden, by the parameter's name or the value's shape; the
    rest stays as it was, so an ordinary page still opens again."""
    def value(m: re.Match) -> str:
        name, val = unquote(m[1]), unquote(m[2])
        if not val:
            return m[0]
        if _SECRET_NAME.search(name) and not _PLAIN_KEY.match(name):
            return f"{m[1]}={HIDDEN}"
        if re.search(r"[?&#][^=]+=", val):                  # an address inside this one
            inner = safe_url(val)
            return m[0] if inner == val else f"{m[1]}={quote(inner, safe='')}"
        return m[0] if _PLAIN_NAME.match(name) or not _random(m[2]) else f"{m[1]}={HIDDEN}"
    return _KEY_SHAPE.sub(HIDDEN, re.sub(r"(?<=[?&;#])([^=&;#?]+)=([^&;#]*)", value, url))


def private(app: str = "", title: str = "", url: str = "") -> bool:
    """True: nothing about this window or session is written."""
    if (app or "").lower() in PRIVATE_EXES:
        return True
    return bool(_PRIVATE_RX.search(f"{title or ''} {url or ''}"))


# ---- reading the PC (each a stand-in in tests) -------------------------------------------

BROWSER_EXES = {"brave.exe", "chrome.exe", "msedge.exe", "firefox.exe", "opera.exe"}
whichbrowser.programs(BROWSER_EXES)
FILE_APPS = {"vlc.exe", "acrord32.exe", "acrobat.exe", "sumatrapdf.exe", "foxitpdfreader.exe",
             "foxitreader.exe", "potplayermini64.exe", "potplayer.exe", "mpc-hc64.exe",
             "mpc-be64.exe", "winword.exe", "excel.exe", "powerpnt.exe", "notepad.exe",
             "wmplayer.exe", "mpv.exe", "pdfxedit.exe"}
_SKIP_TITLES = {"", "program manager", "task switching", "start", "search",
                "notification centre", "notification center", "quick settings",
                "action center", "new notification", "task view"}
_exe_cache: dict[int, str] = {}


def _real_front() -> dict | None:
    user32 = ctypes.windll.user32
    hwnd = user32.GetForegroundWindow()
    if not hwnd:
        return None
    buf = ctypes.create_unicode_buffer(512)
    user32.GetWindowTextW(hwnd, buf, 512)
    pid = ctypes.c_ulong()
    user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
    exe = _exe_cache.get(pid.value)
    if exe is None:
        try:
            import psutil
            exe = psutil.Process(pid.value).name().lower()
        except Exception:
            exe = ""
        if len(_exe_cache) > 300:
            _exe_cache.clear()
        _exe_cache[pid.value] = exe
    return {"hwnd": int(hwnd), "pid": int(pid.value), "exe": exe, "title": buf.value}


def _real_name(hwnd: int) -> str:
    return livestate.WORLD.name_of(hwnd)


def _real_url(hwnd: int) -> str:
    try:
        import uiautomation as auto
        from .browser import active_url
        return active_url(auto.ControlFromHandle(hwnd), wait=0)
    except Exception:
        log.debug("history: couldn't read the address", exc_info=True)
        return ""


def _real_media() -> list:
    from .media import shared
    return shared().sessions()


def _real_path(pid: int, title: str) -> str:
    """The file a player / reader has open, from its command line, when the title names
    it ("Movie.mkv - VLC media player"). "" when it can't tell."""
    try:
        import psutil
        args = psutil.Process(pid).cmdline()[1:]
    except Exception:
        return ""
    low = (title or "").lower()
    for a in reversed(args):
        p = Path(a.strip('"'))
        if p.suffix and p.stem.lower()[:25] in low and p.is_file():
            return str(p)
    return ""


def _src(name: str):
    return _ex.get(name) or globals()["_real_" + name]


# ---- the poller ----------------------------------------------------------------------------

def clean_title(title: str, app: str = "") -> str:
    """'(2) SIDEMEN MAFIA IS BACK - YouTube - Brave' -> 'SIDEMEN MAFIA IS BACK - YouTube';
    'Movie.mkv - VLC media player' -> 'Movie.mkv'."""
    t = re.sub(r"\s+-\s+Memory usage\s+-\s+[\d.,]+\s*[KMG]B\b.*$", "", whichbrowser.bare(title))
    t = re.sub(r"\s+-\s+(?:Part of group [^-]+\s+-\s+)?"
               r"(?:Brave|Google Chrome|Microsoft​? Edge|Mozilla Firefox|Opera)$", "", t)
    t = re.sub(r"\s+-\s+(?:VLC media player|Adobe Acrobat.*|SumatraPDF|Foxit.*|"
               r"Media Player|Notepad)$", "", t, flags=re.I)
    t = re.sub(r"^\(\d+\)\s*", "", t)
    return " ".join(t.split())


class Recorder:
    """One look at a time (`step`); writes only what changed."""

    MEDIA_BACKOFF_S = 30.0

    def __init__(self):
        self.last_win: tuple | None = None
        self.last_media: dict[str, tuple] = {}
        self.day: str | None = None
        self.media_off_until = 0.0
        self.calls = 0
        self.spent_s = 0.0          # time inside step(), for the CPU report
        self.writes = 0

    def step(self) -> None:
        t0 = time.perf_counter()
        try:
            now = _clock()
            self._window(now)
            self._media(now)
            day = datetime.fromtimestamp(now).strftime("%Y-%m-%d")
            if day != self.day:
                self.day = day
                rotate(now)
        finally:
            self.calls += 1
            self.spent_s += time.perf_counter() - t0

    def _window(self, now: float) -> None:
        f = _src("front")()
        if not f:
            return
        exe, title = (f.get("exe") or "").lower(), f.get("title") or ""
        key = (exe, title)
        if key == self.last_win:
            return
        self.last_win = key
        if title.strip().lower() in _SKIP_TITLES or private(exe, title):
            return
        if exe in livestate.BROWSER_EXES:            # only when the window changed: about 2 ms
            name = _src("name")(f.get("hwnd"))
            if not name or livestate.private_mark(title, name):
                return                               # private, or nobody can tell
        url = _src("url")(f.get("hwnd")) if exe in BROWSER_EXES else ""
        if private(exe, title, url):
            return
        path = _src("path")(f.get("pid"), title) if exe in FILE_APPS else ""
        row = {"kind": "window", "app": exe, "title": titlemask.shown(clean_title(title, exe), exe, url)}
        if url:
            row["url"] = safe_url(url)
        if path:
            row["path"] = path
        _write(row, now)
        self.writes += 1

    def _media(self, now: float) -> None:
        if now < self.media_off_until:
            return
        try:
            sessions = _src("media")()
        except Exception as e:
            log.debug("history: media sessions failed (%s)", e)
            self.media_off_until = now + self.MEDIA_BACKOFF_S
            return
        seen = {}
        for s in sessions:
            app, title = str(getattr(s, "app", "")), str(getattr(s, "title", "") or "")
            artist, status = str(getattr(s, "artist", "") or ""), str(getattr(s, "status", ""))
            seen[app] = (title, artist, status)
            if self.last_media.get(app) == (title, artist, status):
                continue
            if not title or status not in ("Playing", "Paused") or \
                    private(app, f"{title} {artist}"):
                continue
            # A pause right after the same title played is still worth a line (it ends
            # the time it played); a title change always is.
            _write({"kind": "media", "app": app, "title": titlemask.line(title),
                    "artist": titlemask.line(artist),
                    "status": status}, now)
            self.writes += 1
        self.last_media = seen


def _write(row: dict, now: float) -> None:
    line = {"t": round(now, 1),
            "at": datetime.fromtimestamp(now).strftime("%Y-%m-%d %H:%M:%S"), **row}
    data = json.dumps(line, ensure_ascii=False) + "\n"
    with _file_lock:
        FILE.parent.mkdir(parents=True, exist_ok=True)
        with open(FILE, "a", encoding="utf-8") as fh:
            fh.write(data)
        try:
            big = FILE.stat().st_size > float(_cfg.get("max_mb", 20)) * 1024 * 1024
        except OSError:
            big = False
    if big:
        _trim()


def _rewrite(lines: list[str]) -> None:
    tmp = FILE.with_suffix(".jsonl.tmp")
    tmp.write_text("".join(lines), encoding="utf-8")
    os.replace(tmp, FILE)


def rotate(now: float | None = None) -> int:
    """Drop lines older than keep_days. Returns how many were dropped."""
    now = _clock() if now is None else now
    cut = now - float(_cfg.get("keep_days", 30)) * 86400
    with _file_lock:
        if not FILE.exists():
            return 0
        lines = FILE.read_text(encoding="utf-8", errors="replace").splitlines(True)
        keep = []
        for ln in lines:
            try:
                if float(json.loads(ln).get("t", 0)) >= cut:
                    keep.append(ln)
            except Exception:
                continue
        if len(keep) != len(lines):
            _rewrite(keep)
    return len(lines) - len(keep)


def _trim() -> None:
    """Over max_mb: keep the newest three quarters of the lines."""
    with _file_lock:
        lines = FILE.read_text(encoding="utf-8", errors="replace").splitlines(True)
        _rewrite(lines[len(lines) // 4:])
    log.info("history: file over %s MB, oldest lines dropped", _cfg.get("max_mb"))


def start(hooks=None) -> bool:
    """Start the poller (daemon thread). False when off or already running."""
    global _rec, _thread, _hooks
    if not _on or (_thread is not None and _thread.is_alive()):
        return False
    if hooks is not None:
        _hooks = hooks
    _stop.clear()
    _rec = Recorder()
    interval = float(_cfg.get("interval_s", 2.0))

    def loop() -> None:
        while not _stop.is_set():
            try:
                _rec.step()
            except Exception:
                log.debug("history: a look failed", exc_info=True)
            _stop.wait(interval)
    _thread = threading.Thread(target=loop, daemon=True, name="history")
    _thread.start()
    return True


def stop() -> None:
    global _thread
    _stop.set()
    t, _thread = _thread, None
    if t is not None and t.is_alive() and t is not threading.current_thread():
        t.join(timeout=1.0)


def stats() -> dict:
    r = _rec
    if r is None:
        return {}
    return {"calls": r.calls, "writes": r.writes,
            "avg_ms": round(1000 * r.spent_s / max(1, r.calls), 2)}


# ---- reading it back ------------------------------------------------------------------------

def read_lines() -> list[dict]:
    with _file_lock:
        if not FILE.exists():
            return []
        raw = FILE.read_text(encoding="utf-8", errors="replace").splitlines()
    out = []
    for ln in raw:
        try:
            d = json.loads(ln)
        except Exception:
            continue
        if isinstance(d, dict) and "t" in d:
            out.append(d)
    out.sort(key=lambda d: d["t"])
    return out


_WATCH_RX = re.compile(
    r"(?:youtube\.com/watch|youtu\.be/|youtube\.com/shorts/|netflix\.com/(?:[a-z-]+/)?watch/|"
    r"primevideo\.com/.*(?:detail|watch)|amazon\.[a-z.]+/gp/video/|hotstar\.com/.*watch|"
    r"jiocinema\.com/|hotstar\.com/[a-z]{2}/(?:shows|movies)/)", re.I)
_SHOW_RX = re.compile(r"netflix\.com|primevideo|amazon\.[a-z.]+/gp/video|hotstar|jiocinema", re.I)
_VIDEO_EXT = (".mp4", ".mkv", ".avi", ".mov", ".wmv", ".webm", ".m4v", ".flv", ".mpg", ".ts")
_DOC_EXT = (".docx", ".doc", ".pptx", ".ppt", ".xlsx", ".xls", ".csv", ".txt", ".md", ".epub")
GENERIC = {"youtube", "new tab", "netflix", "google", "spotify", "brave", "home",
           "subscriptions", "history", "watch later", "prime video", "jiohotstar", "hotstar",
           "file explorer", "settings", "downloads", "search"}


def kind_of(row: dict) -> str:
    """video / pdf / doc / song / page / app for one history line."""
    url, title = row.get("url", "") or "", (row.get("title", "") or "").lower()
    path = (row.get("path", "") or "").lower()
    app = (row.get("app", "") or "").lower()
    if row.get("kind") == "media":
        if "spotify" in app or "music" in app:
            return "song"
        return "video"
    if url:
        if _WATCH_RX.search(url):
            return "video"
        if re.search(r"\.pdf\b", url, re.I) or title.endswith(".pdf"):
            return "pdf"
        return "page"
    if path.endswith(".pdf") or ".pdf" in title or app in ("acrord32.exe", "acrobat.exe",
                                                          "sumatrapdf.exe"):
        return "pdf"
    if path.endswith(_VIDEO_EXT) or any(e in title for e in _VIDEO_EXT) or app in (
            "vlc.exe", "potplayermini64.exe", "mpc-hc64.exe", "mpv.exe"):
        return "video"
    if path.endswith(_DOC_EXT) or app in ("winword.exe", "excel.exe", "powerpnt.exe"):
        return "doc"
    return "app"


def visits(rows: list[dict], now: float) -> list[dict]:
    """Each window line becomes a visit lasting until the next window line (at most 30
    min: Jarvis may have been off); each media line "Playing" lasts until that app's
    next line. {kind, title, url, path, app, start, end, dur, artist}."""
    out = []
    wins = [r for r in rows if r.get("kind") == "window"]
    for i, r in enumerate(wins):
        nxt = wins[i + 1]["t"] if i + 1 < len(wins) else now
        end = min(nxt, r["t"] + 1800, now)
        out.append({"kind": kind_of(r), "title": r.get("title", ""), "url": r.get("url", ""),
                    "path": r.get("path", ""), "app": r.get("app", ""), "artist": "",
                    "start": r["t"], "end": max(end, r["t"]), "src": "window"})
    by_app: dict[str, list] = {}
    for r in rows:
        if r.get("kind") == "media":
            by_app.setdefault(r.get("app", ""), []).append(r)
    for app, rs in by_app.items():
        for i, r in enumerate(rs):
            if r.get("status") != "Playing":
                continue
            nxt = rs[i + 1]["t"] if i + 1 < len(rs) else now
            out.append({"kind": kind_of(r), "title": r.get("title", ""), "url": "",
                        "path": "", "app": app, "artist": r.get("artist", ""),
                        "start": r["t"], "end": max(min(nxt, r["t"] + 4 * 3600, now), r["t"]),
                        "src": "media"})
    for v in out:
        v["dur"] = v["end"] - v["start"]
    return out


# ---- time words -----------------------------------------------------------------------------

_NUM = {"a": 1, "an": 1, "one": 1, "two": 2, "three": 3, "four": 4, "five": 5, "six": 6,
        "ten": 10, "twenty": 20, "thirty": 30, "few": 3, "a few": 3, "couple of": 2,
        "a couple of": 2, "couple": 2}
TIME = (r"(?:last night|kal raat|yesterday (?:morning|afternoon|evening|night)|"
        r"(?:the )?day before yesterday|yesterday|kal|this morning|aaj subah|subah|"
        r"this afternoon|this evening|tonight|earlier today|earlier|today|aaj|"
        r"before lunch|after lunch|just now|a (?:little )?while ago|recently|"
        r"last week|this week|"
        r"(?:\d+|an?|one|two|three|four|five|six|ten|twenty|thirty|a few|few|"
        r"(?:a )?couple of) (?:hours?|minutes?|mins?) ago)")
_TIME_RX = re.compile(rf"\b{TIME}\b")


def time_range(word: str, now: float) -> tuple[float, float] | None:
    """(start, end) in epoch seconds for a time phrase, local time. None: no limit."""
    w = (word or "").strip().lower()
    if not w:
        return None
    n = datetime.fromtimestamp(now)
    today = n.replace(hour=0, minute=0, second=0, microsecond=0)
    yday = today - timedelta(days=1)
    # "Tonight" or "today" said after midnight is still the day before (2026-12-25).
    day = yday if n.hour < 5 else today

    def at(day, h):
        return (day + timedelta(hours=h)).timestamp()
    if w in ("last night", "kal raat", "yesterday night"):
        return at(yday, 19), min(at(today, 3), now)
    if w == "yesterday morning":
        return at(yday, 5), at(yday, 12)
    if w == "yesterday afternoon":
        return at(yday, 12), at(yday, 17)
    if w == "yesterday evening":
        return at(yday, 17), at(today, 0)
    if w in ("yesterday", "kal"):
        return at(yday, 0), at(today, 3)
    if w.endswith("day before yesterday"):
        d = yday - timedelta(days=1)
        return at(d, 0), at(yday, 3)
    if w in ("this morning", "aaj subah", "subah"):
        return at(day, 5), min(at(day, 12), now)
    if w == "this afternoon":
        return at(day, 12), min(at(day, 17), now)
    if w in ("this evening", "tonight"):
        return at(day, 17), now
    if w in ("earlier today", "earlier", "today", "aaj"):
        return at(day, 0), now
    if w == "before lunch":
        return at(day, 5), min(at(day, 13), now)
    if w == "after lunch":
        return at(day, 13), min(at(day, 18), now)
    if w == "just now":
        return now - 15 * 60, now
    if w in ("a while ago", "a little while ago", "recently"):
        return now - 3 * 3600, now
    if w == "last week":
        return now - 14 * 86400, now - 6 * 86400
    if w == "this week":
        return now - 7 * 86400, now
    m = re.match(r"^(.+?) (hours?|minutes?|mins?) ago$", w)
    if m:
        k = m.group(1)
        num = int(k) if k.isdigit() else _NUM.get(k, 1)
        sec = num * (3600 if m.group(2).startswith("hour") else 60)
        slack = max(10 * 60, sec * 0.5)
        return now - sec - slack, min(now, now - sec + slack)
    return None


# ---- the request ------------------------------------------------------------------------------

_KINDS = {
    "video": {"video"}, "videos": {"video"}, "clip": {"video"}, "youtube": {"video"},
    "show": {"video"}, "episode": {"video"}, "series": {"video"}, "movie": {"video"},
    "film": {"video"}, "netflix": {"video"},
    "pdf": {"pdf"}, "document": {"pdf", "doc"}, "doc": {"pdf", "doc"},
    "file": {"pdf", "doc", "video"}, "paper": {"pdf", "doc", "page"},
    "book": {"pdf", "doc"}, "spreadsheet": {"doc"}, "sheet": {"doc"},
    "presentation": {"doc"}, "deck": {"doc"}, "slides": {"doc"},
    "article": {"page", "pdf"}, "blog": {"page"}, "post": {"page"},
    "page": {"page", "video", "pdf"}, "site": {"page", "video", "pdf"},
    "website": {"page", "video", "pdf"}, "link": {"page", "video", "pdf"},
    "tab": {"page", "video", "pdf"}, "webpage": {"page", "video", "pdf"},
    "song": {"song"}, "track": {"song"}, "music": {"song"}, "gaana": {"song"},
    "gana": {"song"},
}
_DOING = {"watching": {"video"}, "watched": {"video"}, "watch": {"video"},
          "dekh": {"video"}, "reading": {"page", "pdf", "doc"}, "read": {"page", "pdf", "doc"},
          "padh": {"page", "pdf", "doc"}, "listening": {"song", "video"},
          "listen": {"song", "video"}, "sun": {"song", "video"}}
_OBJ = "|".join(sorted(_KINDS, key=len, reverse=True)) + "|thing|stuff|one|that"
_STOP = {"the", "a", "an", "that", "this", "those", "my", "i", "was", "were", "had", "have",
         "been", "open", "opened", "on", "in", "at", "from", "of", "to", "about", "with",
         "called", "named", "by", "it", "me", "again", "back", "before", "earlier", "what",
         "which", "is", "watching", "reading", "looking", "listening", "viewing", "browsing",
         "watched", "read", "saw", "see", "looked", "visited", "for", "and", "or", "up",
         "thing", "stuff", "one", "some", "something", "just", "go", "take", "bring", "show",
         "reopen", "pull", "jo", "main", "mai", "maine", "tha", "thi", "raha", "rahi", "wo",
         "woh", "vo", "kya", "kholo", "khol", "do", "dobara", "phir", "se", "dekh", "padh",
         "sun", "kal", "raat", "aaj", "subah", "doing", "working", "did", "play", "resume",
         "put", "load", "get", "there", "ki", "ka", "ke", "wala", "wali", "vala", "vali"}
_PAST = re.compile(r"\b(?:i|we) (?:was|were|had|have been|ve been|'ve been|opened|watched|"
                   r"read|saw|looked at|visited|closed|left|listened to)\b|\bfrom (?:before|"
                   r"earlier)\b|\bearlier\b|\bbefore\b|"
                   r"\b(?:jo|jise|jisko) (?:main|mai|maine)\b|\bwas (?:open|on)\b")
_LATER = re.compile(r"\b(?:later|tomorrow|will|gonna|going to|next time|kal subah)\b")

_OPEN_VERB = (r"(?:re ?open|open(?: up)?(?: again)?|bring back|bring up|pull up|show me|"
              r"take me back to|go back to|get back to|put on|play|resume|load|"
              r"open back)")
_RX_OPEN = re.compile(rf"^{_OPEN_VERB} (?:me )?(?:the|that|my|those|this|wo|woh|vo)"
                      rf"(?P<rest> .+)$")
_RX_WHAT = re.compile(
    r"^(?:what|which)(?: (?P<obj>" + _OBJ + r"))? (?:was|were) i (?P<doing>reading|watching|"
    r"looking at|listening to|doing|working on|browsing|on|viewing|playing|checking)"
    r"(?P<rest>(?: .+)?)$")
_RX_WHAT_DID = re.compile(
    r"^what did i (?P<doing>watch|read|look at|listen to|open|have open|browse|see|"
    r"check)(?P<rest>(?: .+)?)$")
_RX_WHAT_THAT = re.compile(
    r"^what (?:was|were) (?:that|the|those) (?P<obj>" + _OBJ + r")(?P<rest> .+)$")
# Hinglish: "kal raat main kya dekh raha tha", "wo video kholo jo main kal dekh raha tha".
_RX_HI_WHAT = re.compile(
    r"^(?P<pre>.*?)\b(?:main |mai |maine )?kya (?P<doing>dekh|padh|sun) (?:raha|rahi) "
    r"(?:tha|thi)$")
_RX_HI_OPEN = re.compile(
    r"^(?:wo|woh|vo) (?P<rest>.+?) (?:kholo|khol do|dobara kholo|phir se kholo|chalao|"
    r"laga do|lagao)(?P<tail> jo .+)?$")


def _keywords(text: str) -> list[str]:
    t = _TIME_RX.sub(" ", text)
    words = re.findall(r"[a-z0-9]+", t)
    return [w for w in words if w not in _STOP and w not in _KINDS and w not in _DOING
            and len(w) > 1]


def _kinds_in(text: str) -> list[str]:
    return [w for w in re.findall(r"[a-z]+", text) if w in _KINDS]


def _args(mode: str, text: str, doing: str = "") -> dict:
    tm = _TIME_RX.search(text)
    kinds = _kinds_in(text)
    about = ""
    m = re.search(r"\b(?:about|on|called|named|with|by) (?P<x>.+)$", text)
    if m:
        about = _TIME_RX.sub(" ", m.group("x"))
    return {"mode": mode, "kind": kinds[0] if kinds else "",
            "doing": doing.split()[0] if doing else "",
            "when": tm.group(0) if tm else "", "keywords": " ".join(_keywords(text)),
            "about": " ".join(about.split())}


def match_recall(text: str) -> tuple[str, dict] | None:
    from jarvis.commands import normalize
    t = normalize(text)
    if not t or _LATER.search(t):
        return None
    m = _RX_HI_OPEN.match(t)
    if m and (m.group("tail") or _TIME_RX.search(t)):
        doing = next((w for w in ("dekh", "padh", "sun") if w in t), "")
        return "recall", dict(_args("open", m.group("rest") + (m.group("tail") or ""),
                                    doing), said=t)
    m = _RX_HI_WHAT.match(t)
    if m and not _TIME_RX.sub("", m.group("pre")).strip() and (
            _TIME_RX.search(m.group("pre")) or re.search(r"\b(?:main|mai|maine) kya\b", t)):
        return "recall", dict(_args("what", t, m.group("doing")), said=t)
    m = _RX_OPEN.match(t)
    if m:
        rest = m.group("rest").strip()
        if re.fullmatch(r"(?:the |my |that |a )?(?:last |recent |recently )?(?:closed )?tabs?"
                        r"(?: (?:that |which )?(?:i|we|you) (?:just )?(?:closed|shut))?"
                        r"(?: (?:just now|again|back|by mistake))?", rest):
            # "Reopen the tab I closed" is Brave's own reopen-closed-tab key (Claude's
            # app_control), not a search of his history (2026-11-24 audit).
            return None
        has_obj = bool(_kinds_in(rest)) or re.search(r"\b(?:thing|one)\b", rest)
        verb = t[:m.start("rest")]
        reopen = bool(re.match(r"^(?:re ?open|open again|open back|bring back|take me back"
                               r"|go back|get back)", verb))
        past = bool(_PAST.search(rest) or _TIME_RX.search(rest))
        if has_obj and (past or (reopen and _kinds_in(rest))):
            doing = next((w for w in ("watching", "reading", "listening") if w in rest), "")
            return "recall", dict(_args("open", rest, doing), said=t)
        return None
    for rx in (_RX_WHAT, _RX_WHAT_DID):
        m = rx.match(t)
        if m:
            rest = m.group("rest") or ""
            # "what was I doing" alone is too vague to be about the screen; it needs a
            # time or a topic.
            if m.group("doing") in ("doing", "on", "working on") and not (
                    _TIME_RX.search(rest) or re.search(r"\babout\b", rest)):
                return None
            return "recall", dict(_args("what", (m.groupdict().get("obj") or "") + rest,
                                        m.group("doing")), said=t)
    m = _RX_WHAT_THAT.match(t)
    if m:
        rest = m.group("rest")
        if re.search(r"\b(?:about|on|called|named|with|by|from|i)\b", rest) or \
                _TIME_RX.search(rest):
            return "recall", dict(_args("what", m.group("obj") + rest), said=t)
    return None


_X = r"(?P<x>.+)"
_RX_MEM = [re.compile(p) for p in (
    rf"^what (?:do|did) you (?:remember|recall|have saved|have stored|have on|keep) "
    rf"(?:about|of|on|regarding|for) {_X}$",
    rf"^what do you know about (?P<x>me|myself|my .+)$",
    rf"^(?:tell me|show me|list) (?:what|everything) you (?:remember|have saved|have stored|"
    rf"know) (?:about|of|on) {_X}$",
    rf"^what(?:'s| is| have you got) (?:in|saved in|stored in) your memory (?:about|on|for) {_X}$",
    rf"^what have you (?:saved|stored|remembered|got saved) (?:about|on|for) {_X}$",
    rf"^do you remember anything (?:about|on) {_X}$",
    rf"^(?:tumhe|tujhe|aapko|tumko) {_X} (?:ke|ki) (?:baare|bare) (?:mein|me|main) kya "
    rf"(?:yaad|pata) hai$",
    r"^what do you remember(?: about me)?$",
    r"^what(?:'s| is) in your memory$",
    r"^(?:show|tell) me (?:your memory|what you remember)$",
)]


def match_memory(text: str) -> tuple[str, dict] | None:
    from jarvis.commands import normalize
    t = normalize(text)
    for rx in _RX_MEM:
        m = rx.match(t)
        if m:
            x = (m.groupdict().get("x") or "").strip()
            return "memory_about", {"about": x}
    return None


def match(text: str, alt: str | None = None) -> tuple[str, dict] | None:
    """Fixed phrases for this module (read-only answers, or opening a page again)."""
    got = match_memory(text) or match_recall(text)
    if got and got[0] == "recall" and got[1]["mode"] == "open" and alt and alt.strip():
        other = match_memory(alt) or match_recall(alt)
        if other is None or other[0] != "recall":
            return None              # the other hearing heard something else
    return got


def asks(text: str) -> tuple[str, dict] | None:
    return match(text)


# ---- finding ----------------------------------------------------------------------------------

def _stem(w: str) -> str:
    return w[:-1] if len(w) > 4 and w.endswith("s") else w


def _overlap(keys: list[str], text: str) -> float:
    if not keys:
        return 0.0
    words = {_stem(w) for w in re.findall(r"[a-z0-9]+", text.lower())}
    import difflib
    hit = 0
    for k in keys:
        k = _stem(k)
        if k in words or (len(k) >= 4 and any(w.startswith(k) for w in words)) or \
                (len(k) >= 5 and difflib.get_close_matches(k, list(words), 1, 0.85)):
            hit += 1
    return hit / len(keys)


def find(args: dict, now: float | None = None, rows: list[dict] | None = None) -> list[dict]:
    """Candidates for a recall request, best first: [{..visit, score}], one per page /
    file / track (their time in the range added up)."""
    now = _clock() if now is None else now
    rows = read_lines() if rows is None else rows
    rng = time_range(args.get("when", ""), now)
    want: set = set()
    if args.get("kind"):
        want |= _KINDS.get(args["kind"], set())
    elif args.get("doing") in _DOING:
        want |= _DOING[args["doing"]]
    keys = (args.get("about") or args.get("keywords") or "").split()
    keys = [k for k in keys if k not in _STOP and k not in _KINDS]
    groups: dict[tuple, dict] = {}
    for v in visits(rows, now):
        if rng and not (v["start"] < rng[1] and v["end"] > rng[0]):
            continue
        if v["title"].strip().lower() in GENERIC or not v["title"].strip():
            continue
        if want and v["kind"] not in want:
            continue
        if not want and v["kind"] == "app":
            continue                      # File Explorer, settings...: never "the page"
        key = (v["url"] or v["path"] or f"{v['app']}|{v['title']}").lower()
        g = groups.get(key)
        start, end = (max(v["start"], rng[0]), min(v["end"], rng[1])) if rng else \
            (v["start"], v["end"])
        if g is None:
            groups[key] = g = dict(v, seen=0.0, first=v["start"], last=v["end"])
        g["seen"] += max(0.0, end - start)
        g["last"] = max(g["last"], v["end"])
        g["first"] = min(g["first"], v["start"])
        if v["src"] == "window" and g["src"] == "media":
            g.update(url=v["url"] or g["url"], path=v["path"] or g["path"])
    out = []
    lo = rng[0] if rng else now - float(_cfg.get("keep_days", 30)) * 86400
    hi = rng[1] if rng else now
    for g in groups.values():
        ov = _overlap(keys, f"{g['title']} {g['artist']} {g['url']} {Path(g['path']).stem}")
        if keys and ov == 0:
            continue
        dur = min(1.0, math.log1p(g["seen"] / 60) / math.log1p(30))
        rec = min(1.0, max(0.0, (g["last"] - lo) / max(1.0, hi - lo)))
        g["score"] = round(3 * ov + 0.8 * dur + 0.5 * rec + (0.3 if want else 0), 3)
        out.append(g)
    out.sort(key=lambda g: (g["score"], g["last"]), reverse=True)
    return out


def _when_label(t: float, now: float) -> str:
    d, n = datetime.fromtimestamp(t), datetime.fromtimestamp(now)
    if d.date() == n.date():
        day = "today"
    elif d.date() == (n - timedelta(days=1)).date():
        day = "yesterday"
    else:
        day = d.strftime("%a %d %b")
    return f"{day} at {d.strftime('%H:%M')}"


def _where(c: dict) -> str:
    url, app = c.get("url", ""), (c.get("app", "") or "").lower()
    if "youtube" in url or "youtu.be" in url:
        return "YouTube"
    if "netflix" in url:
        return "Netflix"
    if "primevideo" in url or "/gp/video" in url:
        return "Prime Video"
    if "hotstar" in url:
        return "JioHotstar"
    if "spotify" in app:
        return "Spotify"
    if app.endswith(".exe"):
        if app == whichbrowser.exe():
            return whichbrowser.name()
        return {"brave.exe": "Brave", "vlc.exe": "VLC"}.get(app, app[:-4])
    return app or "the PC"


def _picker_client():
    if "client" in _ex:
        return _ex["client"]
    c = getattr(getattr(_hooks, "brain", None), "client", None)
    if c is not None:
        return c
    try:
        import anthropic
        from .cloud_brain import _user_env_key
        key = os.environ.get("ANTHROPIC_API_KEY") or _user_env_key()
        if not key:
            return None
        return anthropic.Anthropic(api_key=key, timeout=float(_cfg["pick_timeout_s"]),
                                   max_retries=0)
    except Exception:
        return None


def _shown(c: dict) -> str:
    """A thing he had open, by name, without codes and passwords (lines of before may have one)."""
    if c.get("artist") or c.get("src") == "media":
        return titlemask.line(c["title"])
    return titlemask.shown(c["title"], c.get("app") or "", c.get("url") or "")


def _paused() -> bool:
    if "paused" in _ex:
        return bool(_ex["paused"]("anthropic"))
    try:
        from . import spend
        return spend.paused("anthropic")
    except Exception:
        return False


def _charge(usage, model: str) -> None:
    if "charge" in _ex:
        _ex["charge"](usage, model=model, purpose="history pick")
        return
    from . import credit
    credit.charge(usage, model=model, purpose="history pick")


def pick(text: str, cands: list[dict], now: float) -> int:
    """Index of the one he meant among the top few (Claude Haiku, titles only), or 0 when
    one clearly fits, Claude is off / paused, or its answer isn't a number."""
    if len(cands) < 2 or not _cfg.get("pick", True):
        return 0
    top = cands[:5]
    if top[1]["score"] < top[0]["score"] - 0.35:
        return 0
    if _paused():
        return 0
    client = _picker_client()
    if client is None:
        return 0
    lines = [f"{i}. {_shown(c)}" + (f" by {c['artist']}" if c.get("artist") else "") +
             f" ({_where(c)}, {_when_label(c['first'], now)})" for i, c in enumerate(top, 1)]
    prompt = (f'He asked his assistant: "{text}"\nThese are things he had open or playing:\n'
              + "\n".join(lines) + "\nWhich one did he mean? Answer with its number only.")
    model = _cfg.get("pick_model", DEFAULTS["pick_model"])
    # Thinking counts in max_tokens and Haiku 5.5 thinks by default: off for the 8-token
    # answer. Sonnet and Opus 5.6 can't turn it off, so they get room instead.
    think = ({"max_tokens": 8, "thinking": {"type": "disabled"}} if "haiku" in str(model)
             else {"max_tokens": 1000})
    try:
        resp = client.messages.create(model=model, output_config={"effort": "low"}, **think,
                                      messages=[{"role": "user", "content": prompt}],
                                      timeout=float(_cfg.get("pick_timeout_s", 8.0)))
    except Exception as e:
        log.info("history pick failed (%s)", e.__class__.__name__)
        return 0
    _charge(getattr(resp, "usage", None), model)
    said = "".join(getattr(b, "text", "") for b in getattr(resp, "content", []) or [])
    m = re.search(r"\d+", said)
    if not m:
        return 0
    n = int(m.group(0))
    return n - 1 if 1 <= n <= len(top) else 0


# ---- answering ---------------------------------------------------------------------------------

def describe(c: dict, now: float) -> str:
    what = _tab_title(c) + (f" by {c['artist']}" if c.get("artist") else "")
    return f"{what} ({_where(c)}, {_when_label(c.get('first', c['start']), now)})"


def _open_url(url: str, title: str = "") -> object:
    if "open_url" in _ex:
        return _ex["open_url"](url, title)
    full = url if re.match(r"^[a-z][a-z0-9+.-]*:", url, re.I) else "https://" + url
    if _tools is not None:
        return _tools._browse_how(full, title or None)
    from .browser import open_page
    from .config import DEFAULTS as CFG
    return open_page(whichbrowser.path() or CFG["general"]["browser"], full, title or None)


def _open_file(path: str) -> object:
    if "open_file" in _ex:
        return _ex["open_file"](path)
    from .files import safe_to_open
    if not (Path(path).exists() and safe_to_open(path)):
        return "That file isn't there any more."
    if _tools is not None:
        return _tools._open_file_plan(path).run()
    timing.effect()
    os.startfile(path)
    return None


def reopen(c: dict):
    """Open a history candidate again. Returns the opener's result (None = done)."""
    from jarvis import tools
    if c.get("url"):
        _open_url(c["url"], _tab_title(c))
        return None
    if c.get("path"):
        out = _open_file(c["path"])
        return out if isinstance(out, str) else None
    if c.get("kind") == "song":
        return tools.Failed(f"I can't reopen {c['title']} by itself. Say play it on Spotify.",
                            [f"history had only the Spotify title {c['title']!r}"])
    return tools.Failed(f"I know you had {c['title']} open, but not where it was.",
                        [f"history line without an address or file: {c['title']!r}"])


def _tab_title(c: dict) -> str:
    """The tab's own name, for reusing an open tab ("X - YouTube" -> "X")."""
    return re.split(r"\s+-\s+(?:YouTube|Netflix)\b", c.get("title", ""), maxsplit=1)[0]


def answer_recall(args: dict, text: str = ""):
    from jarvis import tools
    if not _on:
        return OFF
    now = _clock()
    cands = find(args, now)
    if not cands:
        when = f" {args['when']}" if args.get("when") else ""
        about = args.get("about") or args.get("keywords") or ""
        return tools.Failed(f"I don't remember anything like that{when}" +
                            (f" about {about}." if about else "."),
                            [f"history search {args!r}: no match"]) \
            if args.get("mode") == "open" else NOTHING
    i = pick(text or _say(args), cands, now)
    best = cands[i]
    if args.get("mode") == "open":
        out = reopen(best)
        return out if out is not None else f"Opened {describe(best, now)}."
    lead = {"watching": "You were watching", "reading": "You were reading",
            "listening": "You were listening to"}.get(_doing_word(args), "You had")
    more = [describe(c, now) for c in cands[:3] if c is not best]
    tail = (" Also: " + "; ".join(more) + ".") if more and i == 0 and \
        cands[1]["score"] >= best["score"] - 0.35 else ""
    return f"{lead} {describe(best, now)}.{tail}"


def _doing_word(args: dict) -> str:
    d = args.get("doing", "")
    return {"watch": "watching", "watched": "watching", "dekh": "watching",
            "read": "reading", "padh": "reading", "listen": "listening",
            "sun": "listening"}.get(d, d)


def _say(args: dict) -> str:
    return " ".join(x for x in (args.get("doing"), args.get("kind"), args.get("keywords"),
                                args.get("when")) if x)


# ---- "what do you remember about X" ------------------------------------------------------------

_ALL = {"", "me", "myself", "everything", "anything", "all", "you", "yourself"}


def _hit(words: set[str], phrase: str, text: str) -> bool:
    low = text.lower()
    if phrase and phrase in low:
        return True
    have = {_stem(w) for w in re.findall(r"[a-z0-9]+", low)}
    return bool(words and {_stem(w) for w in words} & have)


def remember_about(about: str, memory=None) -> str:
    """Exactly what memory holds about `about` (nothing invented)."""
    mem = memory if memory is not None else _memory
    if mem is None:
        return "My memory isn't loaded."
    d = mem.data
    x = " ".join((about or "").lower().split())
    x = re.sub(r"^(?:my|the|a|an|our)\s+", "", x)
    everything = x in _ALL
    words = {w for w in re.findall(r"[a-z0-9]+", x)
             if len(w) > 2 and w not in {"the", "and", "about", "my", "our"}}
    out = []

    def take(label: str, items: list[str]) -> None:
        if items:
            out.append(f"{label}: " + "; ".join(items) + ".")
    take("Facts", [f for f in d.get("facts", []) if everything or _hit(words, x, f)])
    take("Rules you taught me", [r for r in d.get("rules", [])
                                 if everything or _hit(words, x, r)])
    for key, label in (("contacts", "Contacts"), ("places", "Places"), ("shows", "Shows"),
                       ("devices", "Devices")):
        table = d.get(key, {}) or {}
        take(label, [f"{k} = {v}" for k, v in table.items()
                     if everything or _hit(words, x, f"{k} {v}")])
    names = [n.get("name", "") for n in d.get("names", []) if isinstance(n, dict)]
    take("Names you used", [n for n in names if n and (everything or _hit(words, x, n))])
    last = d.get("last_video") or ""
    if last and (everything or _hit(words, x, last)):
        out.append(f"Last video from the drives: {last}.")
    if not out:
        return f"I have nothing saved about {about}." if not everything else \
            "My memory is empty."
    return " ".join(out)


# ---- the plan ------------------------------------------------------------------------------------

def plan(name: str, args: dict | None):
    from jarvis import tools
    if name not in ACTIONS:
        return None
    args = dict(args or {})
    if name == "memory_about":
        about = str(args.get("about", "") or "")[:120]
        return tools.Plan(f"Memory  ·  {about or 'everything'}",
                          lambda: remember_about(about))
    mode = args.get("mode", "what")
    if mode not in ("open", "what"):
        raise tools.ToolError("I didn't get what to look for.")
    label = "History  ·  " + (_say(args) or "last seen")
    return tools.Plan(label, lambda: answer_recall(args, str(args.get("said", ""))))


def last_watched(now: float | None = None, when: str = "") -> dict | None:
    """The last video page or video file he watched (for "continue what I was watching"):
    YouTube / Netflix / Prime Video / JioHotstar watch pages, VLC files. None if none."""
    now = _clock() if now is None else now
    cands = [c for c in find({"kind": "video", "when": when}, now)
             if c.get("url") or c.get("path")]
    if not cands:
        return None
    return max(cands, key=lambda c: (c["seen"] >= 60, c["last"]))


COMMANDS = [
    {"bucket": "memory", "action": "recall",
     "say": ["open the video I was watching last night", "reopen the PDF from this morning",
             "what was I reading yesterday afternoon", "what was that article about Tesla",
             "go back to the page I had open before lunch"],
     "does": "Finds what you had open or playing (last 30 days) and opens it again or "
             "tells you what it was.",
     "notes": ["skips WhatsApp, mail, banking, passwords and private windows",
               "works during games", "Hindi works (kal raat main kya dekh raha tha)"]},
    {"bucket": "memory", "action": "memory_about",
     "say": ["what do you remember about Mom", "what do you remember about me",
             "what have you saved about my office", "tumhe Rohan ke baare mein kya yaad hai"],
     "does": "Lists exactly what my memory holds about it, nothing made up.",
     "notes": ["works during games", "Hindi works"]},
]
