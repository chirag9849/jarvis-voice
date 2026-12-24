"""Jarvis from his phone over Telegram (owner item 13, 2026-11-20).

A Telegram bot he makes himself (@BotFather) talks to Jarvis. Jarvis asks Telegram for
new messages (long polling, getUpdates ~25 s, on its own daemon thread): no open ports,
no webhook, nothing listening on this PC.

- Token: ONLY the Windows user variable JARVIS_TELEGRAM_TOKEN (environment, else
  HKCU\\Environment, like ANTHROPIC_API_KEY in cloud_brain). It is never logged, printed
  or shown; it only goes into the request path on Telegram's own HTTPS connection
  (http.client, so no requests / urllib3 debug log ever sees the address), and any error
  text is masked before it goes anywhere. No token: the link stays off.
- Only his chat: "pair my Telegram" shows a 6-digit code in the box for 5 minutes; the
  first private chat that sends exactly that code is his (chat id in data/telegram.json).
  Every other chat is ignored with no reply. 5 wrong codes cancel the pairing.
- His typed commands go to hooks.run_command(text, source="telegram"), which enforces
  the phone rules (apphooks). A voice note's words go the same way with heard=True: its
  "allowed, allowed" never counts as his OK (rule 81: typed only). Full access (`full_access`, default True, owner
  2026-11-22): every command voice can run, the easier tier without asking, deleting
  after his typed "allowed, allowed" (asked in the chat, 2 minutes); since 12:50 his
  password / sign-in code into its own box and sending email too (replies and the
  forwarded box text pass jarvis.redact.mask); still never money, changing / showing
  passwords, security settings, public posts, system changes. With
  full_access = false: the 2026-11-20 rules (no tier at all, a typed "allowed, allowed"
  never counts, so texts with "allowed" twice are dropped here). This module filters
  first: texts over 300 characters, or past 10 a minute are dropped. Messages older
  than 2 minutes (sent while Jarvis was off) are skipped.
- Away mode (routines.is_away(), guarded import): `forward(text)` sends Jarvis's box
  messages to his chat, never ones that look like a password or code.
- `stop()` ends both threads within ~1 s (the poll's socket is shut). Network errors
  wait 5 s, 30 s, then 60 s, with one log line when it fails and one when it's back.
Off until `enable()`; `start(hooks)` starts the threads only when a token is set.

2026-11-27 (owner: "show me some options based on whatever I last asked ... so that I
can just tap on them"; "speak to my Telegram bot"): every reply carries tap buttons
(`jarvis.tg_buttons`: choices for a question, else follow-ups for what just ran, from
`AppHooks.last_remote`); a tap (callback_query, his chat only, a button made in the last
30 min) runs its words like typed ones. /menu = remote buttons, /start = his usual
commands as a keyboard, /help. A voice note or audio file (`jarvis.tg_voice`: getFile +
`Api.download`, then ElevenLabs Scribe or local Whisper) is shown back ("Heard: ...")
and run like typed words; forwarded ones never run.
"""
from __future__ import annotations

import collections
import http.client
import json
import logging
import os
import queue
import re
import secrets
import socket
import threading
import time

from .config import DATA_DIR

log = logging.getLogger("jarvis.telegram")

ACTIONS = frozenset({"telegram"})
OPS = ("pair", "status", "unpair")
FILE = DATA_DIR / "telegram.json"
TOKEN_VAR = "JARVIS_TELEGRAM_TOKEN"
DEFAULTS = {
    "poll_timeout_s": 25,
    "max_len": 300,
    "rate_per_min": 10,
    "pair_s": 300,
    "max_age_s": 120,        # skip commands older than this (sent while Jarvis was off)
    "forward_per_min": 20,
    # Design note: "allow Telegram bot for full access". True: every command voice
    # can run, the easier tier with no "allowed, allowed", deleting after a typed
    # "allowed, allowed" (jarvis.apphooks). False: the 2026-11-20 phone rules.
    "full_access": False,
    # Design note: "give Telegram fully unrestricted access, like even passwords ... If
    # I'm typing something on Telegram, it just means I'm doing it." True (with full access):
    # what he types there runs with no refusal by kind and no "allowed, allowed"
    # (jarvis.apphooks). Voice notes and tap buttons keep the rules above.
    "unrestricted": False,
}
BACKOFF_S = (5, 30, 60)
FORWARDED = ("forward_origin", "forward_from", "forward_from_chat", "forward_sender_name",
             "forward_date", "forward_signature", "via_bot", "is_automatic_forward")
NOT_TYPED = "I only run what you type here, not forwarded messages."
NO_TOKEN = ("Telegram needs a bot token first. Steps are in docs/PHONE_SETUP.md.")
_TOKEN_RX = re.compile(r"^\d{5,12}:[A-Za-z0-9_-]{30,60}$")


class ApiError(Exception):
    def __init__(self, msg: str, code: int | None = None):
        super().__init__(msg)
        self.code = code


PAIR_TRIES_ALL = 20      # wrong pairing codes from all chats together before the code is cancelled


# ---- the token ---------------------------------------------------------------------------


def _user_env(name: str) -> str:
    try:
        import winreg
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, "Environment") as k:
            return str(winreg.QueryValueEx(k, name)[0] or "")
    except Exception:
        return ""


def read_token() -> str:
    """The bot token, or "" when unset or not shaped like a Telegram token."""
    t = (os.environ.get(TOKEN_VAR) or _user_env(TOKEN_VAR) or "").strip()
    return t if _TOKEN_RX.match(t) else ""


def mask(text: str, token: str | None) -> str:
    """Error text with the token (and anything token-shaped) taken out."""
    s = str(text or "")
    if token:
        s = s.replace(token, "<token>")
        s = s.replace(token.split(":", 1)[-1], "<token>")
    return re.sub(r"\d{5,12}:[A-Za-z0-9_-]{20,}", "<token>", s)


# ---- the real transport (http.client: no logging, our own socket) ------------------------

class Api:
    """One kept-open HTTPS connection to Telegram (2026-11-27, owner: taps were slower
    than typing). A fresh connection from this PC took ~0.65-0.75 s to open before the
    request (TCP + TLS to api.telegram.org), the request itself ~0.2 s; every call used
    to open its own. Now a connection is kept while it is used at least every KEEP_S and
    reused; a kept one that the server has closed is retried once on a fresh one (only
    when no answer came, so nothing is sent twice). Each Api belongs to one thread
    (poll, send, side); `warm()` may be called from another and skips while busy."""
    HOST = "api.telegram.org"
    KEEP_S = 110.0         # Telegram kept idle ones open 130 s+ (measured 2026-11-27)
    _STALE = (http.client.RemoteDisconnected, http.client.CannotSendRequest,
              http.client.BadStatusLine, ConnectionResetError, ConnectionAbortedError,
              BrokenPipeError)

    def __init__(self, token: str):
        self.__token = token
        self._conn = None                 # the connection a call is using (abort())
        self._lock = threading.Lock()
        self._use = threading.Lock()      # one exchange at a time on this Api
        self._keep = None                 # the kept-open connection
        self._keep_at = 0.0
        self._aborted = False

    def _drop(self) -> None:
        c, self._keep = self._keep, None
        if c is not None:
            try:
                c.close()
            except Exception:
                pass

    def _take(self, timeout: float):
        """(connection, reused): the kept one while fresh, else a new one."""
        c = self._keep
        if c is not None and time.monotonic() - self._keep_at < self.KEEP_S:
            c.timeout = timeout
            if c.sock is not None:
                try:
                    c.sock.settimeout(timeout)
                except Exception:
                    pass
            return c, True
        self._drop()
        return http.client.HTTPSConnection(self.HOST, timeout=timeout), False

    def _exchange(self, verb: str, path: str, body: bytes | None, headers: dict,
                  timeout: float, limit: int | None = None) -> tuple[int, bytes]:
        with self._use:
            for attempt in (0, 1):
                conn, reused = self._take(timeout)
                self._keep = None
                with self._lock:
                    self._conn = conn
                try:
                    conn.request(verb, path, body=body, headers=headers)
                    r = conn.getresponse()
                    data = r.read() if limit is None else r.read(limit + 1)
                    status, closing = r.status, r.will_close or (limit is not None
                                                                 and not r.isclosed())
                except self._STALE as e:
                    _close(conn)
                    if reused and attempt == 0 and not self._aborted:
                        continue                  # the server closed the kept one
                    raise ApiError(mask(f"{type(e).__name__}: {e}", self.__token)) from None
                except Exception as e:
                    _close(conn)
                    raise ApiError(mask(f"{type(e).__name__}: {e}", self.__token)) from None
                finally:
                    with self._lock:
                        self._conn = None
                if closing or self._aborted:
                    _close(conn)
                else:
                    self._keep, self._keep_at = conn, time.monotonic()
                return status, data
        raise ApiError("no connection")       # not reached

    def call(self, method: str, params: dict, timeout: float) -> object:
        body = json.dumps(params).encode("utf-8")
        status, data = self._exchange("POST", f"/bot{self.__token}/{method}", body,
                                      {"Content-Type": "application/json"}, timeout)
        try:
            j = json.loads(data.decode("utf-8"))
        except Exception:
            raise ApiError(f"HTTP {status}", code=status) from None
        if not j.get("ok"):
            raise ApiError(mask(f"Telegram said {j.get('error_code')}: "
                                f"{j.get('description', '')}", self.__token),
                           code=j.get("error_code"))
        return j.get("result")

    def download(self, file_path: str, timeout: float = 15.0, limit: int = 4_000_000) -> bytes:
        """A file from getFile's file_path (voice notes, 2026-11-27). The token stays in
        the request path only; errors are masked like call()'s."""
        if not re.fullmatch(r"[A-Za-z0-9_./-]{1,200}", file_path or "") or ".." in file_path:
            raise ApiError("bad file path")
        status, data = self._exchange("GET", f"/file/bot{self.__token}/{file_path}", None,
                                      {}, timeout, limit=limit)
        if status != 200:
            raise ApiError(f"HTTP {status}", code=status)
        if len(data) > limit:
            raise ApiError("file too big")
        return data

    def warm(self, timeout: float = 10.0) -> None:
        """Open the connection ahead (TCP + TLS) so the next call skips that. Skips when
        a call is under way or a fresh one is already open; never raises."""
        if self._aborted or not self._use.acquire(blocking=False):
            return
        try:
            if self._keep is not None and time.monotonic() - self._keep_at < self.KEEP_S:
                return
            self._drop()
            c = http.client.HTTPSConnection(self.HOST, timeout=timeout)
            c.connect()
            self._keep, self._keep_at = c, time.monotonic()
        except Exception:
            pass
        finally:
            self._use.release()

    def abort(self) -> None:
        """Unblock a waiting long poll at once (stop())."""
        self._aborted = True
        with self._lock:
            c = self._conn
        sock = getattr(c, "sock", None) if c else None
        if sock is not None:
            try:
                sock.shutdown(socket.SHUT_RDWR)
            except Exception:
                pass
        k = self._keep
        if k is not None:
            _close(k)


def _close(conn) -> None:
    try:
        conn.close()
    except Exception:
        pass


# ---- state -------------------------------------------------------------------------------

_cfg: dict = dict(DEFAULTS)
_on = False
_x: dict = {}
_st: dict = {}
_stop = threading.Event()
_threads: list[threading.Thread] = []
_outbox: "queue.Queue[tuple[int, str]]" = queue.Queue()
_side_q: "queue.Queue[tuple[str, dict]]" = queue.Queue()     # answers, typing, warm-ups
_rate: collections.deque = collections.deque()
_fwd_rate: collections.deque = collections.deque()


def enable(cfg: dict | None = None, **fakes) -> None:
    """fakes: token() -> str, api(token) -> Api-like (call, abort), clock(), now() (unix
    time), is_away(), code() -> "482913"."""
    global _cfg, _on
    _cfg = dict(DEFAULTS)
    _cfg.update(cfg or {})
    _x.clear()
    _x.update(fakes)
    _st.clear()
    _rate.clear()
    _fwd_rate.clear()
    _on = True


def enabled() -> bool:
    return _on


def full_access() -> bool:
    """`[telegram_link] full_access`; with no setting, DEFAULTS["full_access"]."""
    return _switched_on("full_access")


def unrestricted() -> bool:
    """`[telegram_link] unrestricted`, which only counts together with full access."""
    return full_access() and _switched_on("unrestricted")


def _switched_on(name: str) -> bool:
    v = _cfg.get(name, DEFAULTS[name])
    if isinstance(v, str):
        return v.strip().lower() not in ("false", "no", "off", "0", "")
    return bool(v)


def _get(name: str):
    f = _x.get(name)
    if f is not None:
        return f
    return {"token": read_token, "api": Api, "clock": time.monotonic, "now": time.time,
            "is_away": _is_away_real,
            "code": lambda: f"{secrets.randbelow(1_000_000):06d}"}[name]


def _is_away_real() -> bool:
    try:
        from . import routines
        return bool(routines.is_away())
    except Exception:
        return False


def _load() -> dict:
    try:
        d = json.loads(FILE.read_text(encoding="utf-8"))
        return d if isinstance(d, dict) else {}
    except Exception:
        return {}


def _save(d: dict) -> None:
    FILE.parent.mkdir(parents=True, exist_ok=True)
    tmp = FILE.with_suffix(".tmp")
    tmp.write_text(json.dumps(d, indent=1), encoding="utf-8")
    os.replace(tmp, FILE)


def paired_chat() -> int | None:
    c = _load().get("chat_id")
    return int(c) if isinstance(c, int) else None


def running() -> bool:
    return any(t.is_alive() for t in _threads)


# ---- start / stop ------------------------------------------------------------------------

def start(hooks) -> bool:
    """Start polling if the link is on and a token is set. True if it started."""
    if not _on or running():
        return running()
    token = _get("token")()
    if not token:
        _st["state"] = "no_token"
        return False
    _stop.clear()
    _st.update(state="starting", hooks=hooks, api=_get("api")(token), send_api=_get("api")(token),
               side_api=_get("api")(token), token=token, fails=0)
    for q in (_outbox, _side_q):
        while not q.empty():
            try:
                q.get_nowait()
            except queue.Empty:
                break
    _threads[:] = [threading.Thread(target=_poll_loop, name="telegram-poll", daemon=True),
                   threading.Thread(target=_send_loop, name="telegram-send", daemon=True),
                   threading.Thread(target=_side_loop, name="telegram-side", daemon=True)]
    for t in _threads:
        t.start()
    if "api" not in _x:
        _enable_extras()          # the real link only: tests pass a fake api
    return True


def _enable_extras() -> None:
    """Tap buttons and voice notes (design note), each guarded."""
    app = getattr(_st.get("hooks"), "app", None)
    for name in ("tg_buttons", "tg_voice"):
        try:
            mod = __import__(f"jarvis.{name}", fromlist=["enable"])
            cfg = dict(_cfg.get(name)) if isinstance(_cfg.get(name), dict) else {}
            if name == "tg_voice":
                # Jarvis's own hearing: the same Scribe (key, credit pause, keyterms),
                # the local Whisper (never started here; off while a game runs) and
                # his names.
                stt = (getattr(app, "cfg", None) or {}).get("stt")
                if stt is not None:
                    cfg["stt"] = stt
                mod.enable(cfg, scribe=getattr(app, "scribe", None),
                           whisper=getattr(app, "whisper", None),
                           memory=getattr(app, "memory", None))
            else:
                mod.enable(cfg)
                # The first keyboard reads his history (up to ~6000 rows): build it now
                # on its own thread, never on the poll thread when he sends /start.
                threading.Thread(target=mod.home_keyboard, name="tg-keyboard",
                                 daemon=True).start()
            log.info("telegram: %s on", name)
        except Exception as e:
            log.info("telegram: %s not on (%s)", name, type(e).__name__)


def stop(timeout: float = 1.0) -> None:
    _stop.set()
    for k in ("api", "send_api", "side_api"):
        a = _st.get(k)
        if a is not None:
            try:
                a.abort()
            except Exception:
                pass
    _outbox.put((0, ""))                     # wake the sender
    _side_q.put(("", {}))                    # and the side thread
    end = time.monotonic() + timeout
    for t in list(_threads):
        t.join(max(0.0, end - time.monotonic()))
    _threads[:] = [t for t in _threads if t.is_alive()]
    _st["state"] = "stopped"


def _wait(seconds: float) -> bool:
    """Sleep unless stopped; True if stopped."""
    return _stop.wait(seconds)


def _api_call(method: str, params: dict, timeout: float, which: str = "api"):
    return _st[which].call(method, params, timeout)


def _note_fail(e: Exception) -> float:
    n = _st.get("fails", 0)
    if n == 0:
        log.info("telegram: can't reach Telegram (%s); retrying", mask(str(e), _st.get("token")))
    _st["fails"] = n + 1
    _st["state"] = "offline"
    return BACKOFF_S[min(n, len(BACKOFF_S) - 1)]


def _note_ok() -> None:
    if _st.get("fails"):
        log.info("telegram: reachable again")
    _st["fails"] = 0
    _st["state"] = "online"


def _poll_loop() -> None:
    offset = None
    # Skip the backlog: commands sent while Jarvis was off are stale.
    while not _stop.is_set() and offset is None:
        try:
            got = _api_call("getUpdates", {"timeout": 0, "offset": -1}, 15) or []
            offset = (max(u.get("update_id", 0) for u in got) + 1) if got else 0
            _note_ok()
        except ApiError as e:
            if e.code == 401:
                _st["state"] = "bad_token"
                log.info("telegram: the bot token was refused; the link stays off")
                return
            if _wait(_note_fail(e)):
                return
    timeout = int(_cfg.get("poll_timeout_s", 25))
    _set_menu()
    while not _stop.is_set():
        try:
            got = _api_call("getUpdates", {"timeout": timeout, "offset": offset,
                                           "allowed_updates": ["message", "callback_query"]},
                            timeout + 10) or []
            _note_ok()
        except ApiError as e:
            if _stop.is_set():
                return
            if e.code == 401:
                _st["state"] = "bad_token"
                log.info("telegram: the bot token was refused; the link stays off")
                return
            if _wait(_note_fail(e)):
                return
            continue
        for u in got:
            offset = max(offset or 0, int(u.get("update_id", 0)) + 1)
            if _stop.is_set():
                return
            try:
                handle(u)
            except Exception as e:
                log.info("telegram: a message failed (%s)", type(e).__name__)


def _send_loop() -> None:
    while not _stop.is_set():
        try:
            chat, text = _outbox.get(timeout=2.0)
        except queue.Empty:
            continue
        if _stop.is_set() or not chat:
            continue
        markup = getattr(text, "markup", None)
        parts = _chunks(text)
        for i, part in enumerate(parts):
            params = {"chat_id": chat, "text": part, "disable_web_page_preview": True}
            if markup and i == len(parts) - 1:
                params["reply_markup"] = markup        # the tap buttons go on the last part
            try:
                _api_call("sendMessage", params, 10, "send_api")
            except ApiError as e:
                if _stop.is_set():
                    return
                log.info("telegram: a reply didn't go (%s)", mask(str(e), _st.get("token")))
                break


def _chunks(text: str, size: int = 4000) -> list[str]:
    text = text or ""
    return [text[i:i + size] for i in range(0, len(text), size)] or [""]


class Reply(str):
    """A reply with Telegram buttons (`reply_markup`); equal to its text."""
    markup: dict | None = None


def _reply(chat: int, text: str, markup: dict | None = None) -> None:
    if markup:
        text = Reply(text)
        text.markup = markup
    _outbox.put((chat, text))


def _set_menu() -> None:
    """The bot's "/" menu (start, menu, help). Best effort, once per start; only on the
    real transport (test fakes hand out updates for any method)."""
    if not isinstance(_st.get("api"), Api):
        return
    try:
        _api_call("setMyCommands", {"commands": [
            {"command": "menu", "description": "Remote control buttons"},
            {"command": "move", "description": "Move a window to a screen"},
            {"command": "start", "description": "Your usual commands as a keyboard"},
            {"command": "help", "description": "What you can send"}]}, 10)
    except Exception:
        pass


# ---- messages ----------------------------------------------------------------------------

_ALLOWED = re.compile(r"(?i)\b(?:allowed|allow|aloud|allowing)\b")


def _rate_ok(clock: float) -> bool:
    while _rate and clock - _rate[0] > 60:
        _rate.popleft()
    if len(_rate) >= int(_cfg.get("rate_per_min", 10)):
        return False
    _rate.append(clock)
    return True


def handle(update: dict) -> None:
    """One update from Telegram: a typed message, a voice note, or a tap on a button."""
    if update.get("callback_query"):
        _handle_tap(update["callback_query"])
        return
    msg = update.get("message") or {}
    chat = msg.get("chat") or {}
    cid = chat.get("id")
    text = msg.get("text")
    if not isinstance(cid, int):
        return
    text = text.strip() if isinstance(text, str) else None
    clock = _get("clock")()
    mine = paired_chat()
    code = _st.get("code")
    if code and clock - _st.get("code_at", -1e9) > float(_cfg.get("pair_s", 300)):
        _st.pop("code", None)
        code = None
    if code and cid != mine:
        if chat.get("type") != "private" or text is None:
            return
        per = _st.setdefault("chat_tries", {})
        if per.get(cid, 0) >= 5:
            return                       # this chat had its 5 tries for this code (hunt 2)
        if re.sub(r"\s", "", text) == code:
            _save({"chat_id": cid, "paired_at": int(_get("now")())})
            _st.pop("code", None)
            log.info("telegram: paired")
            _reply(cid, "Paired with Jarvis. Send a command, like \"pause the music\" or "
                        "\"what's next\", or a voice note. /menu shows remote buttons.")
            hooks = _st.get("hooks")
            if hooks is not None:
                try:
                    hooks.show("Telegram is paired.", status="Telegram")
                except Exception:
                    pass
        else:
            # Tries are counted per chat, so a stranger's wrong codes can't cancel his
            # pairing (hunt 2); many chats together still cancel it after PAIR_TRIES_ALL.
            per[cid] = per.get(cid, 0) + 1
            _st["tries"] = _st.get("tries", 0) + 1
            if per[cid] >= 5:
                log.info("telegram: a chat sent 5 wrong pairing codes; it is ignored for this code")
            if _st["tries"] >= PAIR_TRIES_ALL:
                _st.pop("code", None)
                log.info("telegram: pairing cancelled after %d wrong codes", PAIR_TRIES_ALL)
        return
    if mine is None or cid != mine:
        return                                           # not his chat: no reply at all
    _warm_send()
    sent = msg.get("date")
    if isinstance(sent, (int, float)) and _get("now")() - sent > float(_cfg.get("max_age_s", 120)):
        return
    if any(msg.get(k) for k in FORWARDED):
        # A forwarded message or one sent through a bot is someone else's words, never
        # a command (review 2026-11-22). Forwarded voice notes too.
        _reply(cid, NOT_TYPED)
        return
    if text is None:
        _handle_voice(cid, msg, clock)
        return
    if text.startswith("/"):
        _slash(cid, text)
        return
    if not text:
        return
    if " ".join(text.lower().split()) == "move a window":    # his keyboard's button (a design rule)
        _slash(cid, "/move")
        return
    _run_and_reply(cid, text, clock)


# A voice note that names a password or code: its words are never sent back (which word
# is the password can't be known: "sunshine" reads like any word). Join 2026-12-04, check
# finding M1: the "Heard:" line sent a heard password back in clear text.
HEARD_SECRET = "Heard a voice note that names a password or code, so I won't repeat its words."


def heard_lead(heard: str) -> str:
    """The first line of a voice note's reply: what was heard, masked (jarvis.redact),
    and never the words at all when they name a password or code."""
    from .redact import mask
    try:
        from .apphooks import heard_code, names_secret
        secret = names_secret(heard) or bool(heard_code(heard))
    except Exception:
        secret = True                    # can't tell: say nothing of the words
    if secret:
        return HEARD_SECRET + "\n"
    return mask(f"Heard: \"{heard}\"\n")


def _run_and_reply(cid: int, text: str, clock: float, heard: str | None = None,
                   tapped: bool = False, rated: bool = False) -> None:
    """Run his words (typed, heard in a voice note, or a tapped button) and reply with the
    result and tap buttons for what fits next. One redact.run() around the command AND
    the building of its reply (join 2026-12-04): a letters-only password is held until
    the reply is built, masked, and not after."""
    from . import redact
    with redact.run():
        _run_and_reply_in_run(cid, text, clock, heard, tapped, rated)


def _run_and_reply_in_run(cid: int, text: str, clock: float, heard: str | None,
                          tapped: bool, rated: bool) -> None:
    from .redact import mask
    if heard is not None:
        lead = heard_lead(heard)
    else:
        lead = mask(f"{text}\n") if tapped else ""
    if len(_ALLOWED.findall(text)) >= 2 and not full_access():
        # With full access (2026-11-22) a typed "allowed, allowed" is his OK for a delete
        # (apphooks checks it); without it, it never counts.
        _reply(cid, lead + "\"Allowed, allowed\" only counts when you say it at the PC.")
        return
    if len(text) > int(_cfg.get("max_len", 300)):
        _reply(cid, lead + "That's too long. Keep commands under 300 characters.")
        return
    if not rated and not _rate_ok(clock):
        if not _st.get("slow_said") or clock - _st["slow_said"] > 60:
            _st["slow_said"] = clock
            _reply(cid, "Too many commands. Wait a minute.")
        return
    hooks = _st.get("hooks")
    t0 = time.perf_counter()
    try:
        # A voice note is heard, not typed: the hooks never count its "allowed, allowed"
        # as his OK (a design rule). Typed words and taps go as before.
        extra = {"heard": True} if heard is not None else {}
        if tapped and unrestricted():
            extra["tapped"] = True              # a button isn't typed: the usual rules
        out = hooks.run_command(text, source="telegram", **extra) if hooks is not None else None
    except Exception as e:
        log.info("telegram: the command failed (%s)", type(e).__name__)
        out = "That didn't work."
    out = str(out).strip() if out is not None else ""
    out = mask(out) or "Done."                  # never a password back (design note)
    if heard is not None:
        lead = heard_lead(heard)                # again: what the run held is masked now
    _reply(cid, mask(lead) + out, _buttons_for(text, out, hooks))
    log.info("telegram: %s ran in %.0f ms", "tap" if tapped else (
        "voice note" if heard is not None else "typed command"),
        1000 * (time.perf_counter() - t0))


# ---- tap buttons and voice notes (design note) --------------------------------------

def _buttons():
    """jarvis.tg_buttons when it is on, else None (guarded: the link works without it)."""
    try:
        from . import tg_buttons
        return tg_buttons if tg_buttons.enabled() else None
    except Exception:
        return None


def _voice():
    try:
        from . import tg_voice
        return tg_voice if tg_voice.enabled() else None
    except Exception:
        return None


def _buttons_for(text: str, out: str, hooks) -> dict | None:
    """Choices when the reply asks which one; else follow-ups for what just ran."""
    b = _buttons()
    if b is None:
        return None
    try:
        m = b.options(out)
        if m:
            return m
        last = getattr(hooks, "last_remote", None)
        if not isinstance(last, dict) or last.get("text") != text:
            last = None
        return b.after(text, out, last)
    except Exception as e:
        log.info("telegram: no buttons (%s)", type(e).__name__)
        return None


def _real_api() -> bool:
    return isinstance(_st.get("api"), Api)


def _poll_side(method: str, params: dict) -> None:
    """A small call (answerCallbackQuery, sendChatAction) handed to the side thread, so
    the command never waits for it (2026-11-27: a tap waited ~0.85 s for its answer
    before the command started). Test fakes hand out updates for any method, so tests
    only see it in _st["side"]."""
    if not _real_api():
        _st.setdefault("side", []).append((method, dict(params)))
        return
    _side_q.put((method, dict(params)))


def _warm_send() -> None:
    """A command from him is on its way: open the reply connection while it runs."""
    if _real_api():
        _side_q.put(("warm", {}))


def _side_loop() -> None:
    while not _stop.is_set():
        try:
            method, params = _side_q.get(timeout=2.0)
        except queue.Empty:
            continue
        if _stop.is_set() or not method:
            continue
        if method == "warm":
            a = _st.get("send_api")
            if a is not None and hasattr(a, "warm"):
                a.warm()
            continue
        try:
            _api_call(method, params, 10, "side_api")
        except Exception as e:
            if _stop.is_set():
                return
            log.info("telegram: %s didn't go (%s)", method, mask(str(e), _st.get("token")))


def _handle_tap(cq: dict) -> None:
    """A tap on one of the bot's inline buttons: only from his own chat, and only a
    button Jarvis made in the last 30 minutes (tg_buttons.resolve)."""
    msg = cq.get("message") or {}
    cid = (msg.get("chat") or {}).get("id")
    uid = (cq.get("from") or {}).get("id")
    mine = paired_chat()
    if mine is None or cid != mine or uid != mine:
        return                                           # not him: no answer at all
    _warm_send()
    b = _buttons()
    text = b.resolve(str(cq.get("data") or "")) if b is not None else None
    answer = {"callback_query_id": cq.get("id")}
    if not text:
        answer["text"] = "That button has expired. Send the command again."
    _poll_side("answerCallbackQuery", answer)
    if text and text.startswith("/"):
        _slash(cid, text)                                    # "Move a window" -> /move
    elif text:
        _run_and_reply(cid, text, _get("clock")(), tapped=True)


def _fetch(file_id: str) -> bytes:
    """getFile, then the download (the token stays inside Api)."""
    info = _api_call("getFile", {"file_id": file_id}, 10) or {}
    path = info.get("file_path") if isinstance(info, dict) else None
    if not path:
        raise ApiError("no file path")
    api = _st.get("api")
    return api.download(path)


def _handle_voice(cid: int, msg: dict, clock: float) -> None:
    """A voice note (or an audio file): heard, shown back, then run like typed words."""
    v = _voice()
    if v is None:
        if msg.get("voice") or msg.get("audio"):
            _reply(cid, "Voice notes aren't on. Type the command instead.")
        return
    got = v.accept(msg)
    if not got:
        return                                           # a sticker, photo...: nothing
    if isinstance(got, str):
        _reply(cid, got)
        return
    if not _rate_ok(clock):
        if not _st.get("slow_said") or clock - _st["slow_said"] > 60:
            _st["slow_said"] = clock
            _reply(cid, "Too many commands. Wait a minute.")
        return
    _poll_side("sendChatAction", {"chat_id": cid, "action": "typing"})
    file_id, mime = got
    try:
        heard = v.hear(file_id, mime, _fetch)
    except Exception as e:
        log.info("telegram: a voice note failed (%s)", type(e).__name__)
        heard = "I couldn't hear that one. Try again or type it."
    if isinstance(heard, str):
        _reply(cid, heard)
        return
    words = (getattr(heard, "text", "") or "").strip()
    if not words:
        _reply(cid, "I couldn't hear anything in that.")
        return
    log.info("telegram: voice note heard via %s in %s ms", getattr(heard, "via", "?"),
             getattr(heard, "ms", "?"))
    _run_and_reply(cid, words, clock, heard=words, rated=True)


HELP = ("Send a command as you'd say it (\"pause the music\", \"play Brooklyn Nine-Nine\"), "
        "or hold the mic and send a voice note. After each reply, tap a button to run what "
        "fits next. /menu: remote control buttons. /move: move a window to another screen. "
        "/start: your usual commands as a keyboard.")


def _slash(cid: int, text: str) -> None:
    word = text.split()[0].split("@")[0].lower()
    b = _buttons()
    if word in ("/menu", "/remote") and b is not None:
        _reply(cid, "Remote. Tap a button.", b.remote())
    elif word == "/move" and b is not None:
        said, kb = b.move_panel()
        _reply(cid, said, kb)
    elif word in ("/start", "/keyboard") and b is not None:
        home = b.home_keyboard()
        if home:
            _reply(cid, "Your usual commands are on the keyboard below the chat. Tap one to "
                        "run it, type a command, or send a voice note.", home)
        else:
            _reply(cid, "Not enough history yet for your own keyboard. /menu has remote "
                        "buttons.")
    elif word == "/help":
        _reply(cid, HELP)
    else:
        _reply(cid, "Send a command in words, like \"pause the music\" or \"what's next\".")


def forward(text: str) -> bool:
    """Send one of Jarvis's box messages to his chat while away mode is on. True if
    queued. Never a secret-looking text, never while not paired or stopped."""
    from .pccontrol import looks_secret
    if not _on or not running() or not text or not text.strip():
        return False
    try:
        if not _get("is_away")():
            return False
    except Exception:
        return False
    if looks_secret(text):
        return False
    chat = paired_chat()
    if chat is None:
        return False
    clock = _get("clock")()
    while _fwd_rate and clock - _fwd_rate[0] > 60:
        _fwd_rate.popleft()
    if len(_fwd_rate) >= int(_cfg.get("forward_per_min", 20)) or _st.get("last_fwd") == text:
        return False
    _fwd_rate.append(clock)
    _st["last_fwd"] = text
    from .redact import mask
    _reply(chat, mask(text.strip()))
    return True


# ---- the action --------------------------------------------------------------------------

def pair() -> str:
    if not _on:
        return "Telegram is off."
    if not _get("token")():
        return NO_TOKEN
    if _st.get("state") == "bad_token":
        return "Telegram refused the bot token. Check JARVIS_TELEGRAM_TOKEN, then restart Jarvis."
    if not running():
        hooks = _st.get("hooks") or _x.get("hooks")
        if hooks is None or not start(hooks):
            return "Telegram isn't running. Restart Jarvis after setting the token."
    code = _get("code")()
    _st.update(code=code, code_at=_get("clock")(), tries=0, chat_tries={})
    mins = int(float(_cfg.get("pair_s", 300)) // 60)
    return f"Telegram pairing code: {code}. Send it to your bot within {mins} minutes."


def status() -> str:
    if not _on:
        return "Telegram is off."
    if not _get("token")():
        return NO_TOKEN
    state = _st.get("state")
    if state == "bad_token":
        return "Telegram refused the bot token. Check JARVIS_TELEGRAM_TOKEN, then restart Jarvis."
    if not running():
        return "Telegram isn't running. Restart Jarvis after setting the token."
    if state == "offline":
        return "Telegram can't be reached right now. I keep trying."
    if paired_chat() is None:
        return "Telegram is on but not paired. Say \"pair my Telegram\"."
    return "Telegram is paired and listening."


def unpair() -> str:
    if not _on:
        return "Telegram is off."
    _st.pop("code", None)
    if paired_chat() is None:
        return "Telegram isn't paired."
    _save({})
    return "Telegram is unpaired. Messages from it are ignored now."


_TG = r"(?:my |the )?(?:telegram|tele gram|telegram bot)"
_RX = [(re.compile(rf"^(?:{p})$"), op) for p, op in (
    (rf"(?:pair|link|connect|set up|setup) {_TG}(?: (?:with|to) (?:jarvis|you|this pc))?", "pair"),
    (rf"{_TG} (?:pair|link|connect) (?:karo|kar do|kardo)", "pair"),
    (rf"(?:is )?{_TG} (?:paired|connected|linked|working|on)", "status"),
    (rf"{_TG} status", "status"),
    (rf"(?:what's|what is|check) (?:the )?{_TG} status", "status"),
    (rf"(?:unpair|unlink|disconnect) {_TG}(?: from (?:jarvis|you|this pc))?", "unpair"),
)]


def _one(text: str):
    from .commands import normalize
    t = re.sub(r"\s+", " ", normalize(text or "")).strip()
    for rx, op in _RX:
        if rx.match(t):
            return "telegram", {"op": op}
    return None


def match(text: str, alt: str | None = None):
    got = _one(text)
    if got is None:
        return None
    if alt and alt.strip() and got[1]["op"] != "status":
        if _one(alt) != got:
            return None
    return got


def asks(text: str):
    return _one(text)


def plan(name: str, args: dict | None = None):
    if name not in ACTIONS:
        return None
    from . import tools
    op = (args or {}).get("op")
    if op not in OPS:
        raise tools.ToolError("Say pair, status or unpair for Telegram.")
    fn = {"pair": pair, "status": status, "unpair": unpair}[op]
    label = {"pair": "✈  Pair Telegram", "status": "✈  Telegram", "unpair": "✈  Unpair Telegram"}[op]
    return tools.Plan(label, fn)


COMMANDS = [
    {"bucket": "phone", "action": "telegram",
     "say": ["pair my Telegram", "link my Telegram", "is Telegram connected", "Telegram status",
             "unpair Telegram"],
     "does": "Lets you type Jarvis commands in your own Telegram chat: anything you'd say, "
             "with no 'allowed, allowed' needed (messages, sign-in, settings, likes, "
             "closing tabs, on-screen tasks); deleting asks once there first. In away "
             "mode the box's messages go there too. Send a voice note instead of typing, "
             "tap the buttons under each reply to run what fits next, /menu for remote "
             "buttons, /start for your usual commands as a keyboard.",
     "notes": ["needs a bot token (docs/PHONE_SETUP.md)", "only your paired chat is answered",
               "deleting: reply 'allowed, allowed' within 2 minutes",
               "your password into its box and sending email work; the password is never "
               "logged or shown",
               "never money, changing passwords, security settings or public posts"]},
]
