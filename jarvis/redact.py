"""Secrets out of every log, file and box (design note: passwords may be typed from
his Telegram chat, so they must never be stored or shown).

hold(*secrets, keep=True) registers words that must not appear anywhere: from then on
every log record (any logger: a LogRecord factory, so data/jarvis.log, assertLogs and
the habit builder's reading of it all see dots; tracebacks too), mask(text) and
scrub(obj) (the command log row, the Telegram reply, the island) replace them with DOTS.
keep=False holds them only until release() (words typed from Telegram while it isn't yet
known whether the box is a password box). Nothing here is ever written to disk.

Matching (review 2026-11-22): whole tokens only (never inside another word), any case,
also as Python repr / JSON escape them (a backslash doubled, quotes escaped) and cut to
the lengths logs cut text to. Hunt 2 (2026-12-03): also URL-encoded, and forms of 8+
characters also inside other words ("user_<secret>").

Run-scoped holds (join 2026-12-04, check finding M2): a secret that reads as an ordinary
word (`wordlike`: letters only, like the letters-only Telegram password "sunshine" or
"spotify") is never kept for good. Inside `run()` (one Telegram command: jarvis.apphooks
opens it, jarvis.telegram_link keeps it open until the reply is built) it is held for
that run only, so every log line, box and reply of that run shows dots, and afterwards
the ordinary word works again ("open spotify" is not refused and no later reply shows
which word the password was). Password-like secrets (a digit, a symbol, a capital
inside) and whole sentences stay held for good, as before. Outside a run a word-like
secret is kept for good too (nothing would end the hold). A secret shorter than MIN_LEN
can't be masked: `too_short` lets the callers refuse it instead of typing it.
"""
from __future__ import annotations

import json
import logging
import re
import threading
import urllib.parse
from contextlib import contextmanager

DOTS = "••••••"
MIN_LEN = 3            # shorter words would mask half the log
TOO_SHORT_MSG = (f"I did nothing, because a password or code shorter than {MIN_LEN} "
                 "characters can't be kept out of my logs, so I never type one.")
CUTS = (30, 40, 50, 60, 80)      # lengths some log lines cut text to ([:40] ...)
MIN_CUT = 12           # a cut shorter than this isn't masked on its own
GLUED_LEN = 8          # a form this long is masked inside other words too (hunt 2)

_lock = threading.Lock()
_kept: set[str] = set()
_temp: dict[str, int] = {}
_scoped: set[str] = set()        # word-like secrets, held until the open run() ends
_depth = 0                       # open run() scopes (nested: apphooks inside telegram_link)
_rx: re.Pattern | None = None
_installed = False


def _forms(s: str) -> set[str]:
    out = {s, repr(s)[1:-1], json.dumps(s, ensure_ascii=False)[1:-1],
           json.dumps(s)[1:-1], urllib.parse.quote(s, safe=""), urllib.parse.quote(s),
           urllib.parse.quote_plus(s)}         # also as it sits in an address (hunt 2)
    for n in CUTS:
        if MIN_CUT <= n < len(s):
            out |= {s[:n], repr(s[:n])[1:-1]}
    return {f for f in out if len(f) >= MIN_LEN}


def _rebuild() -> None:
    """The one pattern for every held word (call with _lock held)."""
    global _rx
    forms = set()
    for s in set(_kept) | set(_temp) | set(_scoped):
        forms |= _forms(s)
    if not forms:
        _rx = None
        return
    def alts(fs):
        return "|".join(re.escape(f) for f in sorted(fs, key=len, reverse=True))
    # Long forms are masked even glued to other letters ("user_<secret>"); short ones only
    # as whole tokens, or they would mask half the log.
    long_ = {f for f in forms if len(f) >= GLUED_LEN}
    short = forms - long_
    parts = ([f"(?:{alts(long_)})"] if long_ else []) + \
        ([rf"(?<!\w)(?:{alts(short)})(?!\w)"] if short else [])
    _rx = re.compile("|".join(parts), re.I)


def active() -> bool:
    return _rx is not None


def _norm(s) -> str:
    return " ".join(str(s or "").split())


def too_short(secret) -> bool:
    """Too short to mask (under MIN_LEN): never type it, it would stand in the logs."""
    return len(_norm(secret)) < MIN_LEN


def wordlike(secret) -> bool:
    """Reads as an ordinary word: letters only, no capital inside lower-case letters
    ("sunshine", "Spotify", "NETFLIX"; never "Hunter2!", "tR0ub4dor", "SunShine", or
    several words). Such a secret is held for its own run only (see the module text)."""
    s = _norm(secret)
    if not s.isalpha():
        return False
    return not (any(c.islower() for c in s) and any(c.isupper() for c in s[1:]))


def hold(*secrets, keep: bool = True, run_only: bool = False) -> None:
    """Never show these words again (keep), or until release() (keep=False). Inside a
    run() a word-like secret is held until that run ends instead of for good; with
    run_only, any of these secrets is (ordinary words that only may be one, whatever
    their shape: join check findings N1, N2). Outside a run they are kept, as ever."""
    install()
    with _lock:
        for s in secrets:
            s = _norm(s)
            if len(s) < MIN_LEN:
                continue
            if keep and _depth > 0 and (run_only or wordlike(s)):
                if s not in _kept:
                    _scoped.add(s)
            elif keep:
                _kept.add(s)
                _temp.pop(s, None)
                _scoped.discard(s)
            elif s not in _kept:
                _temp[s] = _temp.get(s, 0) + 1
        _rebuild()


def begin_run() -> None:
    """One Telegram command starts (nested calls count)."""
    global _depth
    with _lock:
        _depth += 1


def end_run() -> None:
    """The command ended: its word-like secrets are no longer held (the outermost end
    only). Everything that showed them was built, masked, before this."""
    global _depth
    with _lock:
        _depth = max(0, _depth - 1)
        if _depth == 0 and _scoped:
            _scoped.clear()
            _rebuild()


@contextmanager
def run():
    """`with redact.run():` around one Telegram command, reply included."""
    begin_run()
    try:
        yield
    finally:
        end_run()


def in_run() -> bool:
    return _depth > 0


def release(*secrets) -> None:
    """End a keep=False hold (kept ones stay)."""
    with _lock:
        for s in secrets:
            s = _norm(s)
            n = _temp.get(s, 0) - 1
            if n > 0:
                _temp[s] = n
            else:
                _temp.pop(s, None)
        _rebuild()


def held(text: str) -> bool:
    """Is any held word in this text?"""
    rx = _rx
    return bool(rx is not None and isinstance(text, str) and rx.search(text))


def clear() -> None:
    """Tests only: forget everything held (and any open run)."""
    global _depth
    with _lock:
        _kept.clear()
        _temp.clear()
        _scoped.clear()
        _depth = 0
        _rebuild()


def mask(text):
    """The text with every held secret replaced by DOTS (non-strings as they are)."""
    rx = _rx
    if rx is None or not isinstance(text, str) or not text:
        return text
    return rx.sub(DOTS, text)


def scrub(obj):
    """A copy of a JSON-like object (dict / list / str) with held secrets masked."""
    if not active():
        return obj
    if isinstance(obj, str):
        return mask(obj)
    if isinstance(obj, dict):
        return {k: scrub(v) for k, v in obj.items()}
    if isinstance(obj, (list, tuple)):
        return type(obj)(scrub(v) for v in obj)
    return obj


def install() -> None:
    """Mask held secrets in every log record, whatever logger and handler (once): its
    message and its traceback."""
    global _installed
    with _lock:
        if _installed:
            return
        _installed = True
    old = logging.getLogRecordFactory()
    fmt = logging.Formatter()

    def factory(*args, **kwargs):
        rec = old(*args, **kwargs)
        if not active():
            return rec
        try:
            msg = rec.getMessage()
        except Exception:
            return rec
        m = mask(msg)
        if m != msg:
            rec.msg, rec.args = m, None
        try:
            if rec.exc_info and not rec.exc_text:
                rec.exc_text = mask(fmt.formatException(rec.exc_info))
            if rec.stack_info:
                rec.stack_info = mask(rec.stack_info)
        except Exception:
            pass
        return rec
    logging.setLogRecordFactory(factory)
