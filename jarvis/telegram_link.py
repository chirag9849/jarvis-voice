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
  than 2 minutes are skipped; he is told when one was sent while Jarvis was running (no
  network, PC asleep, 2026-12-25). Photos and files get a one-line "can't use those".
- Away mode (routines.is_away(), guarded import): `forward(text)` sends Jarvis's box
  messages to his chat, never ones that look like a password or code.
- `stop()` ends both threads within ~1 s (the poll's socket is shut). Network errors
  wait 5 s, 30 s, then 60 s, with one log line when it fails and one when it's back. A
  reply that can't go is tried again for about 10 minutes (2026-12-25).
Off until `enable()`; `start(hooks)` starts the threads only when a token is set.

2026-11-27 (owner: "show me some options based on whatever I last asked ... so that I
can just tap on them"; "speak to my Telegram bot"): every reply carries tap buttons
(`jarvis.tg_buttons`: choices for a question, else follow-ups for what just ran, from
`AppHooks.last_remote`); a tap (callback_query, his chat only, a button made in the last
30 min) runs its words like typed ones. /menu = remote buttons, /start = his usual
commands as a keyboard, /help. A voice note or audio file (`jarvis.tg_voice`: getFile +
`Api.download`, then ElevenLabs Scribe or local Whisper) is shown back ("Heard: ...")
and run like typed words; forwarded ones never run.

2026-12-25, from his paired private chat only: his commands run on their own thread (_Lane "run"),
so "stop" / "ruko" / "terminate" act at once while a slow one runs. "status", "send me a screenshot"
(taken in memory, never written to a file; refused while a password manager or the lock screen shows)
and a photo or document he sends (saved in Downloads\\Phone, never opened) use a second one ("quick").

2026-12-25: what he shares (only links, "save: ...", a forwarded message, a photo or file captioned
"save") is filed in Second Brain (`jarvis.phone_brain`, its own thread and process) and never run;
words with a link are asked about with buttons. `second_brain = false`, or no Second Brain: off.
"""
from __future__ import annotations

import collections
import dataclasses
import http.client
import io
import json
import logging
import os
import queue
import re
import secrets
import socket
import threading
import time
import types
import unicodedata
from pathlib import Path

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
    # 2026-12-25: a shared link, PDF, photo or text is filed in Second Brain (jarvis.phone_brain).
    # Nothing without the Second Brain app on this PC.
    "second_brain": True,
}
BACKOFF_S = (5, 30, 60)
SEND_RETRY_S = (2, 5, 15) + (30,) * 19      # a reply that can't go: about 10 minutes of tries
LATE = ("Anything you sent more than 2 minutes ago reached me too late, so I didn't run it. "
        "Send again what you still want.")
CLOCK_S = 60                # dated further ahead than this: the PC's clock is behind
CLOCK = ("The PC's clock is behind, so I can't tell how old your message is, and I didn't run it. "
         "Set the clock right, then send it again.")
NO_FILES = "I can only take photos and documents from here. Send the video as a file (up to 20 MB)."
FILE_MAX = 20_000_000       # what a bot may fetch
FORWARDED = ("forward_origin", "forward_from", "forward_from_chat", "forward_sender_name",
             "forward_date", "forward_signature", "via_bot", "is_automatic_forward")
NOT_TYPED = "I only run what you type here, not forwarded messages."
NO_TOKEN = ("Telegram needs a bot token first. Steps are in docs/PHONE_SETUP.md.")
_TOKEN_RX = re.compile(r"^\d{5,12}:[A-Za-z0-9_-]{30,60}$")


class ApiError(Exception):
    def __init__(self, msg: str, code: int | None = None, sent: bool = False):
        super().__init__(msg)
        self.code = code
        self.sent = sent          # the request went out, only its answer is missing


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
                sent = False
                try:
                    conn.request(verb, path, body=body, headers=headers)
                    sent = True
                    r = conn.getresponse()
                    data = r.read() if limit is None else r.read(limit + 1)
                    status, closing = r.status, r.will_close or (limit is not None
                                                                 and not r.isclosed())
                except self._STALE as e:
                    _close(conn)
                    if reused and attempt == 0 and not self._aborted:
                        continue                  # the server closed the kept one
                    raise ApiError(mask(f"{type(e).__name__}: {e}", self.__token),
                                   sent=sent) from None
                except Exception as e:
                    _close(conn)
                    raise ApiError(mask(f"{type(e).__name__}: {e}", self.__token),
                                   sent=sent) from None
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
        return self._post(method, body, "application/json", timeout)

    def send_photo(self, chat: int, jpeg: bytes, caption: str = "", timeout: float = 60.0) -> object:
        """A picture from memory (multipart, no file)."""
        edge = secrets.token_hex(16)
        body = b"".join(
            f'--{edge}\r\nContent-Disposition: form-data; name="{k}"\r\n\r\n{v}\r\n'.encode("utf-8")
            for k, v in (("chat_id", chat), ("caption", caption)))
        body += (f'--{edge}\r\nContent-Disposition: form-data; name="photo"; filename="screen.jpg"\r\n'
                 "Content-Type: image/jpeg\r\n\r\n").encode("ascii") + jpeg + f"\r\n--{edge}--\r\n".encode("ascii")
        return self._post("sendPhoto", body, f"multipart/form-data; boundary={edge}", timeout)

    def _post(self, method: str, body: bytes, kind: str, timeout: float) -> object:
        status, data = self._exchange("POST", f"/bot{self.__token}/{method}", body,
                                      {"Content-Type": kind}, timeout)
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
            "is_away": _is_away_real, "windows": _windows_real, "locked": _locked_real,
            "monitors": _monitors_real, "capture": _capture_real, "playing": _playing_real,
            "timers": _timers_real, "battery": _battery_real, "disks": _disks_real,
            "log_file": lambda: DATA_DIR / "jarvis.log", "downloads": _downloads_real,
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
               side_api=_get("api")(token), token=token, fails=0,
               lanes={"run": _Lane("run"), "quick": _Lane("quick")})
    for k in ("run_api", "quick_api", "brain_api", "brain"):
        _st.pop(k, None)
    for q in (_outbox, _side_q):
        while not q.empty():
            try:
                q.get_nowait()
            except queue.Empty:
                break
    _threads[:] = [threading.Thread(target=_poll_loop, name="telegram-poll", daemon=True),
                   threading.Thread(target=_send_loop, name="telegram-send", daemon=True),
                   threading.Thread(target=_side_loop, name="telegram-side", daemon=True),
                   *(lane.thread for lane in _st["lanes"].values())]
    brain = _make_brain(hooks)           # before the threads: the first poll may hold shares
    if brain is not None:
        _st["brain"] = brain
        _threads.append(threading.Thread(target=_brain_loop, name="telegram-brain", daemon=True))
    for t in _threads:
        t.start()
    if "api" not in _x:
        _enable_extras()          # the real link only: tests pass a fake api
    return True


# ---- saving to Second Brain (2026-12-25) ---------------------------------------------------

def _make_brain(hooks):
    """jarvis.phone_brain's Jarvis side, or None: switched off, or no Second Brain here."""
    if not _switched_on("second_brain"):
        return None
    build = _x.get("brain")
    if build is None and "api" in _x:
        return None                      # tests (a fake api) never get the real one
    try:
        if build is None:
            from .phone_brain.bot import build
        cfg = (getattr(getattr(hooks, "app", None), "cfg", None) or {}).get("second_brain")
        brain = build(cfg, _brain_reply, _brain_download)
    except Exception as e:
        log.info("telegram: saving to Second Brain not on (%s)", type(e).__name__)
        return None
    if brain is not None:
        log.info("telegram: saving to Second Brain on")
    return brain


def _brain_reply(cid: int, text: str, markup: dict | None = None) -> None:
    if cid == paired_chat():             # unpaired since it was shared: no answer
        _reply(cid, text, markup)


def _brain_download(file_id: str) -> bytes:
    return _fetch(file_id, FILE_MAX)


def _brain_loop() -> None:
    _here.lane = types.SimpleNamespace(name="brain")          # its own connection (_lane_api)
    while not _stop.wait(2.0):
        try:
            _st["brain"].tick()
        except Exception as e:
            log.info("telegram: saving to Second Brain failed (%s)", type(e).__name__)


def _share(cid: int, msg: dict, late: bool) -> bool:
    """Something he shared to keep, or a question about it. True: dealt with, never run."""
    brain = _st.get("brain")
    if brain is None or (msg.get("chat") or {}).get("type") != "private":
        return False
    try:
        return brain.take(msg, late=late)
    except Exception as e:               # not kept: say so, and never run it instead
        log.info("telegram: a share wasn't queued (%s)", type(e).__name__)
        _brain_reply(cid, "I couldn't save that one.")
        return True


def _shares_waiting() -> int:
    """At start: what he shared while Jarvis was off is still saved. No order in that backlog
    ever runs, and a tap in it does nothing, as before. Returns the offset to go on from."""
    offset = 0
    for _ in range(20):                  # 100 updates a call; Telegram keeps a day's worth
        got = _api_call("getUpdates", {"timeout": 0, "offset": offset,
                                       "allowed_updates": ["message", "callback_query"]}, 15) or []
        if not got:
            break
        for u in got:
            offset = max(offset, int(u.get("update_id", 0)) + 1)
            msg = u.get("message") or {}
            cid = (msg.get("chat") or {}).get("id")
            if isinstance(cid, int) and cid == paired_chat():
                try:
                    _share(cid, msg, late=True)
                except Exception as e:
                    log.info("telegram: a message failed (%s)", type(e).__name__)
    return offset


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
    for k in ("api", "send_api", "side_api", "run_api", "quick_api", "brain_api"):
        a = _st.get(k)
        if a is not None:
            try:
                a.abort()
            except Exception:
                pass
    _outbox.put((0, ""))                     # wake the sender
    _side_q.put(("", {}))                    # and the side thread
    for lane in (_st.get("lanes") or {}).values():
        lane.drop()
    end = time.monotonic() + timeout
    for t in list(_threads):
        if t is not threading.current_thread():      # a command of his that turns Jarvis off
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
    since = _get("now")()
    _st.update(since=since, floor=0)
    # Skip the backlog: commands sent while Jarvis was off are stale.
    while not _stop.is_set() and offset is None:
        try:
            if _st.get("brain") is not None:
                offset = _shares_waiting()
            else:
                got = _api_call("getUpdates", {"timeout": 0, "offset": -1}, 15) or []
                offset = (max(u.get("update_id", 0) for u in got) + 1) if got else 0
            _note_ok()
        except ApiError as e:
            if e.code in (401, 404):          # 404: Telegram knows no bot by this token
                _st["state"] = "bad_token"
                log.info("telegram: the bot token was refused; the link stays off")
                return
            if _wait(_note_fail(e)):
                return
            # No network at start: skipping "the backlog" later would also throw away what
            # he sends meanwhile. Take everything and drop by date instead: only what was
            # sent before this start (it may have run before a restart).
            offset, _st["floor"] = 0, int(since)
    timeout = int(_cfg.get("poll_timeout_s", 25))
    _set_menu()
    seen: collections.deque = collections.deque(maxlen=200)      # update ids already handled
    # When it last heard from Telegram (0 after a start with no network: waiting taps are old).
    listened = 0 if _st["floor"] else _get("now")()
    while not _stop.is_set():
        # After a gap, ask only for what is waiting: a tap made now then comes with the next, fresh ask.
        gap = _get("now")() - listened > float(_cfg.get("max_age_s", 120))
        try:
            got = _api_call("getUpdates", {"timeout": 0 if gap else timeout, "offset": offset,
                                           "allowed_updates": ["message", "callback_query"]},
                            timeout + 10) or []
            _note_ok()
        except ApiError as e:
            if _stop.is_set():
                return
            if e.code in (401, 404):
                _st["state"] = "bad_token"
                log.info("telegram: the bot token was refused; the link stays off")
                return
            if _wait(_note_fail(e)):
                return
            continue
        # A tap carries no time of its own: after a gap (the PC slept, no network) it may be hours old,
        # so it is held to the messages' rule (max_age_s). 2026-12-25.
        _st["late_taps"] = _get("now")() - listened > float(_cfg.get("max_age_s", 120))
        for u in got:
            uid = int(u.get("update_id", 0))
            if uid in seen:
                offset = max(offset or 0, uid + 1)
                continue                  # the same update again never runs twice
            seen.append(uid)
            offset = uid + 1              # may be lower: Telegram renumbers after a quiet week
            if _stop.is_set():
                return
            try:
                handle(u)
            except Exception as e:
                log.info("telegram: a message failed (%s)", type(e).__name__)
        listened = _get("now")()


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
            if not _send(params):
                break


def _send(params: dict) -> bool:
    """One sendMessage. No network, "slow down" (429) or Telegram's own fault (5xx): wait and
    try again, so the answer to a command that did run isn't lost and sent twice by him. Not when
    it went out and only Telegram's answer is missing: it most likely arrived (2026-12-25: one
    reply came 22 times). Then True, so the parts after it still go."""
    for n, wait in enumerate((*SEND_RETRY_S, None)):
        try:
            _api_call("sendMessage", params, 10, "send_api")
            return True
        except ApiError as e:
            if _stop.is_set():
                return False
            if e.sent:
                log.info("telegram: no answer to a reply that went out; not sent again (%s)",
                         mask(str(e), _st.get("token")))
                return True
            again = wait is not None and (e.code is None or e.code == 429 or e.code >= 500)
            if n == 0 or not again:
                log.info("telegram: a reply didn't go%s (%s)", " yet" if again else "",
                         mask(str(e), _st.get("token")))
            if not again or _wait(wait):
                return False
    return False


def _chunks(text: str, size: int = 4000) -> list[str]:
    """Parts Telegram takes: it counts an emoji as two (UTF-16), so 4000 characters with many of them were
    refused and the reply was lost (2026-12-25). Cut after a line or a word where there is one."""
    parts, rest = [], text or ""
    while len(rest.encode("utf-16-le", "surrogatepass")) // 2 > size:
        head = rest[:size]
        while (over := len(head.encode("utf-16-le", "surrogatepass")) // 2 - size) > 0:
            head = head[:-((over + 1) // 2)]
        cut = max(head.rfind("\n"), 0) or max(head.rfind(" "), 0)
        head = head[:cut + 1] if cut > size // 8 else head
        parts.append(head)
        rest = rest[len(head):]
    return parts + [rest] if rest or not parts else parts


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


# ---- his commands on their own threads (2026-12-25) ----------------------------------------
# The poll thread ran each command itself, so a "stop" was only read when the slow one was over.

_here = threading.local()                    # .job, .lane: what this thread runs now


class _Lane:
    """One thread that does its jobs in order; what waits can be dropped."""

    def __init__(self, name: str):
        self.name, self.now = name, None
        self.jobs: collections.deque = collections.deque()
        self.cv = threading.Condition(threading.RLock())
        self.thread = threading.Thread(target=self._loop, name=f"telegram-{name}", daemon=True)

    def put(self, job: dict) -> None:
        with self.cv:
            self.jobs.append(job)
            self.cv.notify()

    def drop(self) -> int:
        with self.cv:
            n = len(self.jobs)
            self.jobs.clear()
            self.cv.notify()
            return n

    def _loop(self) -> None:
        _here.lane = self
        while not _stop.is_set():
            with self.cv:
                if not self.jobs:
                    self.cv.wait(2.0)
                    continue
                job = self.now = self.jobs.popleft()
                job["began"] = _get("clock")()
            _do(job)
            with self.cv:
                self.now = None
                if job["stop"]:
                    _stop_over()


def _go(lane: str, cid: int, fn, sent: float | None = None, keep: bool = False) -> None:
    """Run fn on that lane; here and now when the link's threads don't run (tests). keep: also
    when it waited longer than max_age_s."""
    now = _get("now")()
    job = {"cid": cid, "fn": fn, "at": now if sent is None else min(sent, now), "keep": keep, "stop": False}
    on = (_st.get("lanes") or {}).get(lane)
    if on is not None and on.thread.is_alive():
        on.put(job)
    else:
        _do(job)


def _do(job: dict) -> None:
    _here.job = job
    try:
        if job["cid"] != paired_chat():
            return                               # unpaired while it waited
        if not job["keep"] and _get("now")() - job["at"] > float(_cfg.get("max_age_s", 120)):
            _say_once(job["cid"], "late_said", LATE)
            return
        job["fn"]()
    except Exception as e:
        log.info("telegram: a message failed (%s)", type(e).__name__)
    finally:
        _here.job = None


def stopped() -> bool:
    """Did he send "stop" for the command this thread runs? jarvis.apphooks asks after it cleared
    the app's stop flag, so a stop sent just before the start still counts."""
    return bool((getattr(_here, "job", None) or {}).get("stop"))


def _app():
    return getattr(_st.get("hooks"), "app", None)


def _stop_over() -> None:
    """The stopped command is over: its stop must not end the next one (phone rules of
    `full_access = false` never clear the flag themselves)."""
    app = _app()
    busy, cancel = getattr(app, "_busy", None), getattr(app, "_cancel", None)
    if busy is not None and cancel is not None and not busy.locked():
        cancel.clear()


def _pc_busy() -> bool:
    """Is a command from the PC (voice) in progress?"""
    app = _app()
    control = getattr(app, "control", None)
    try:
        if control is not None:
            return bool(control._something())
        busy = getattr(app, "_busy", None)
        return bool(getattr(app, "_flight", None) or (
            busy is not None and busy.locked() and not getattr(app, "_handle_done", True)))
    except Exception:
        return False


_HEY = r"(?:(?:hey |ok )?jarvis )?(?:please )?"
_STOP_RX = re.compile(_HEY + r"(stop|ruko|ruk jao|terminate|रुको)(?: (?:now|jarvis|please))?")
_STATUS_RX = re.compile(_HEY + r"status(?: please)?")
_NUM = {"one": "1", "two": "2", "three": "3", "four": "4", "first": "1", "second": "2", "third": "3"}
_SHOT_RX = re.compile(
    _HEY + r"(?:(?:can|could) you )?(?:send|share)(?: me)?(?: an?| the| my)? (?:screen ?shots?)"
    r"(?: (?:of|from))?(?: (?:(?P<all>(?:all|all of|all the|both|my)(?: my| the)? screens?|everything)|"
    r"(?:the |my )?(?:screen|monitor) (?P<n>\d|one|two|three|four)|"
    r"(?:the |my )?(?P<nth>first|second|third|left|right|middle|main) (?:screen|monitor)))?(?: please)?")


def _direct(cid: int, text: str, clock: float, sent: float | None) -> bool:
    """His typed "stop", "status" and "send me a screenshot". True when it was one of them."""
    words = " ".join(re.sub(r"[.,!?।]+", " ", text.lower().lstrip("/")).split())
    m = _STOP_RX.fullmatch(words)
    if m:
        return _stop_now(cid, plain=m[1] == "stop" and not text.startswith("/"))
    if _STATUS_RX.fullmatch(words):
        if _rate_said(cid, clock):
            _go("quick", cid, lambda: _reply(cid, status_text()), sent)
        return True
    m = _SHOT_RX.fullmatch(words)
    if m or words == "screenshot" and text.startswith("/"):
        n = (m["n"] or m["nth"]) if m else None
        if _rate_said(cid, clock):
            _go("quick", cid, lambda: _shot(cid, _NUM.get(n, n) or "all"), sent)
        return True
    return False


def _stop_now(cid: int, plain: bool) -> bool:
    """On the poll thread: end what runs, forget what waits. With nothing to end a plain "stop"
    stays the ordinary command (it pauses what plays): False."""
    hooks, app = _st.get("hooks"), _app()
    lane = (_st.get("lanes") or {}).get("run")
    waited = lane.drop() if lane is not None else 0
    asked = getattr(hooks, "_pending_delete", None) is not None
    if asked:
        hooks._pending_delete = None
    with lane.cv if lane is not None else threading.Lock():
        run = lane.now if lane is not None else None
        busy = run is not None or _pc_busy()
        if run is not None:
            run["stop"] = True                   # before the flag: see stopped()
        if busy and app is not None:
            try:
                app.request_stop()
            except Exception as e:
                log.info("telegram: the stop failed (%s)", type(e).__name__)
            if run is not None and getattr(app, "_cancel", None) is not None:
                app._cancel.set()                # control mode's stop word is for its own tasks
    if not (waited or asked or busy):
        if plain:
            return False
        _reply(cid, "Nothing is running.")
        return True
    log.info("telegram: stopped by him")
    said = ["Stopping what's running." if busy else "Stopped."]
    if waited:
        said.append(f"{waited} waiting command{'s' if waited > 1 else ''} won't run.")
    if asked:
        said.append("What I asked you about won't be done.")
    _reply(cid, " ".join(said))
    return True


# ---- "status" ----------------------------------------------------------------------------

def _playing_real() -> list[str]:
    from .history import private
    from .media import shared
    out = []
    for s in shared().sessions():
        if s.playing:
            if private(title=f"{s.title} {s.artist}"):
                s = dataclasses.replace(s, title="", artist="")
            out.append(s.label())
    return out


def _timers_real() -> list[str]:
    """Kind and time only: a timer's name or a reminder's text may be private."""
    from . import timers
    out = []
    for t in timers.active():
        if t.get("kind") == "reminder" or t.get("repeat"):
            out.append(f"reminder at {timers.clock_text(t['end'])}")
        else:
            left = max(0.0, t["end"] - timers._clock())
            out.append(f"timer, {timers.dur_text(left, exact=left < 3600)} left")
    return out


def _battery_real() -> str:
    import psutil
    b = psutil.sensors_battery()
    return f"{b.percent:.0f}%{', charging' if b.power_plugged else ''}" if b else ""


def _disks_real() -> list[str]:
    import psutil
    return [f"{p.device[:2]} {psutil.disk_usage(p.mountpoint).free / 1e9:.0f} GB"
            for p in psutil.disk_partitions() if "fixed" in p.opts]


def _last_error() -> str:
    """When the last ERROR line was written (the time only, never its words)."""
    path = Path(_get("log_file")())
    for f in (path, path.with_name(path.name + ".1"), path.with_name(path.name + ".2")):
        try:
            hits = re.findall(r"(?m)^(\d{4}-\d\d-\d\d \d\d:\d\d):\d\d,\d+ (?:ERROR|CRITICAL) ",
                              f.read_text(encoding="utf-8", errors="replace"))
        except FileNotFoundError:
            continue
        if hits:
            return time.strftime("%d %b %H:%M", time.strptime(hits[-1], "%Y-%m-%d %H:%M"))
    return "none in the log"


def status_text() -> str:
    from .redact import mask

    def part(fn) -> str:
        try:
            got = fn()
            return "; ".join(got) if isinstance(got, list) else str(got or "")
        except Exception as e:
            log.info("telegram: status: a part failed (%s)", type(e).__name__)
            return "can't tell"
    lane = (_st.get("lanes") or {}).get("run")
    run = lane.now if lane is not None else None
    if run is not None:
        first = f"Busy with a command from your phone ({max(0, _get('clock')() - run['began']):.0f} s)."
        if lane.jobs:
            first += f" {len(lane.jobs)} waiting."
    else:
        first = "Busy with a command at the PC." if _pc_busy() else "Running, nothing in progress."
    battery = part(_get("battery"))
    return mask("\n".join([
        first, f"Playing: {part(_get('playing')) or 'nothing'}", f"Timers: {part(_get('timers')) or 'none'}",
        f"Last error: {part(_last_error)}", *([f"Battery: {battery}"] if battery else []),
        f"Free disk: {part(_get('disks')) or 'unknown'}"]))


# ---- "send me a screenshot" ----------------------------------------------------------------

_KEEPER_EXES = {"1password.exe", "bitwarden.exe", "keepass.exe", "keepassxc.exe", "dashlane.exe",
                "lastpass.exe", "enpass.exe", "nordpass.exe", "proton pass.exe", "protonpass.exe",
                "roboform.exe", "keeperpasswordmanager.exe", "icloudpasswords.exe", "pwsafe.exe",
                "credentialuibroker.exe"}
_KEEPER_RX = re.compile(
    r"password manager|password safe|save a password|1password|bitwarden|vaultwarden|lastpass|dashlane|"
    r"keepass|nordpass|enpass|roboform|proton ?pass\b|icloud passwords|credential manager|passwords\.google|"
    r"\bkeeper (?:security|password|vault)|^passwords?(?: - |$)|settings - passwords?\b", re.I)


def _windows_real() -> list[tuple[str, str]]:
    """(exe, title) of every window that shows: not minimised, not on another desktop."""
    import ctypes
    from ctypes import wintypes

    import psutil
    u, dwm = ctypes.WinDLL("user32"), ctypes.WinDLL("dwmapi")       # our own handles: no shared argtypes
    out: list = []

    @ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)
    def each(hwnd, _):
        h, cloaked = wintypes.HWND(hwnd), wintypes.DWORD()
        dwm.DwmGetWindowAttribute(h, 14, ctypes.byref(cloaked), 4)
        if u.IsWindowVisible(h) and not u.IsIconic(h) and not cloaked.value:
            buf, pid = ctypes.create_unicode_buffer(512), wintypes.DWORD()
            u.GetWindowTextW(h, buf, 512)
            u.GetWindowThreadProcessId(h, ctypes.byref(pid))
            try:
                exe = psutil.Process(pid.value).name().lower()
            except Exception:
                exe = ""
            out.append((exe, buf.value))
        return True
    if not u.EnumWindows(each, 0):
        raise OSError("EnumWindows failed")
    return out


def _locked_real() -> bool:
    from .control_watch import WinEvents
    return WinEvents()._locked()


def _monitors_real() -> list[dict]:
    from . import control, eyes
    eyes._per_monitor_dpi()
    return control.monitors()


def _capture_real(rect):
    from . import eyes
    eyes._per_monitor_dpi()
    return eyes.capture(rect)


def _shot_no() -> str:
    """Why no picture of the screens may go now; "" when it may. Can't tell: it may not."""
    try:
        if _get("locked")():
            return "The PC is locked, so I took no screenshot."
        if any(exe in _KEEPER_EXES or _KEEPER_RX.search(title) for exe, title in _get("windows")()):
            return "A password manager is on the screen, so I sent no screenshot. Close it, then ask again."
    except Exception as e:
        log.info("telegram: can't tell what is on screen (%s)", type(e).__name__)
        return "I can't tell whether something private is on the screen, so I sent no screenshot."
    return ""


def _jpeg(img) -> bytes:
    from PIL import Image
    for quality in (88, 60):
        buf = io.BytesIO()
        Image.fromarray(img).save(buf, "JPEG", quality=quality)
        if buf.tell() < 9_500_000:               # Telegram takes photos up to 10 MB
            break
    return buf.getvalue()


def _shot(cid: int, which: str) -> None:
    """One photo per screen, in memory only, to his chat only."""
    no = _shot_no()
    if no:
        _reply(cid, no)
        return
    from .pccontrol import resolve_screens
    try:
        picked = resolve_screens(which, _get("monitors")())
        if isinstance(picked, str):
            _reply(cid, picked)
            return
        shots = [(f"Screen {m.get('number')}", _jpeg(_get("capture")(tuple(m["rect"])))) for m in picked]
    except Exception as e:
        log.info("telegram: no screenshot (%s)", type(e).__name__)
        _reply(cid, "I couldn't take the screenshot.")
        return
    no = _shot_no()                              # one may have opened meanwhile
    if no:
        _reply(cid, no)
        return
    for name, jpeg in shots:
        if cid != paired_chat() or _stop.is_set() and _st.get("lanes"):
            return
        try:
            _st[_lane_api()].send_photo(cid, jpeg, name)
        except ApiError as e:
            log.info("telegram: a screenshot didn't go (%s)", mask(str(e), _st.get("token")))
            _reply(cid, f"{name}: Telegram didn't confirm the picture. If it isn't here, ask again.")
            return
    log.info("telegram: %d screenshot(s) sent", len(shots))


# ---- a photo or document he sends ----------------------------------------------------------

_DEVICE = re.compile(r"(?i)(?:con|prn|aux|nul|conin\$|conout\$|(?:com|lpt)[0-9¹²³])(?:\.|$)")


def _downloads_real() -> Path:
    """Windows' own Downloads folder, also when he moved it."""
    try:
        import winreg
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, "Software\\Microsoft\\Windows\\"
                            "CurrentVersion\\Explorer\\User Shell Folders") as k:
            at = os.path.expandvars(winreg.QueryValueEx(k, "{374DE290-123F-4565-9164-39C4925E467B}")[0])
        if os.path.isdir(at):
            return Path(at)
    except Exception:
        pass
    return Path.home() / "Downloads"


def safe_name(name: str) -> str:
    """A plain file name: no path, no characters Windows refuses, none that hide the real ending."""
    name = re.split(r"[\\/]", str(name or ""))[-1]
    name = "".join(c for c in name if unicodedata.category(c) not in ("Cc", "Cf", "Cs", "Co", "Zl", "Zp"))
    name = re.sub(r'[<>:"|?*]', "_", name).strip(" .")
    stem, ext = os.path.splitext(name)
    ext = ext[:20]
    name = (stem[:100].rstrip(" .") + ext).strip(" .") or "file"
    return "_" + name if _DEVICE.match(name) else name


def _write_new(folder: Path, name: str, data: bytes) -> str:
    """Written under a name nothing has yet ("a (2).pdf"); the name it got."""
    folder.mkdir(parents=True, exist_ok=True)
    stem, ext = os.path.splitext(name)
    for i in range(1, 1000):
        path = folder / (name if i == 1 else f"{stem} ({i}){ext}")
        if os.path.lexists(path):
            continue
        try:
            f = open(path, "xb")
        except FileExistsError:
            continue
        try:
            with f:
                f.write(data)
        except Exception:
            path.unlink(missing_ok=True)         # half a file (the disk is full)
            raise
        return path.name
    raise OSError("no free name")


def _take_file(cid: int, msg: dict) -> None:
    """Saved in Downloads\\Phone, never opened. Its caption is not a command ("save" files it
    in Second Brain too)."""
    doc = msg.get("document")
    if doc:
        name = safe_name(doc.get("file_name") or "file")
    else:
        doc = msg["photo"][-1]                   # Telegram's sizes, the largest last
        name = time.strftime("Photo %Y-%m-%d %H-%M-%S.jpg", time.localtime(_get("now")()))
    big = "That file is over 20 MB, so I can't take it."
    if (doc.get("file_size") or 0) > FILE_MAX:
        _reply(cid, big)
        return
    try:
        data = _fetch(doc["file_id"], FILE_MAX)
        got = _write_new(Path(_get("downloads")()) / "Phone", name, data)
    except Exception as e:
        log.info("telegram: a file wasn't saved (%s)", mask(str(e), _st.get("token"))
                 if isinstance(e, ApiError) else type(e).__name__)
        _reply(cid, big if "too big" in str(e) else "I couldn't save that file. Send it again.")
        return
    log.info("telegram: a file from him was saved")
    note, markup = "", None
    brain = _st.get("brain")
    if brain is not None:
        try:
            note, markup = brain.after_file(msg)
        except Exception as e:
            log.info("telegram: a file wasn't queued for Second Brain (%s)", type(e).__name__)
            note = "I couldn't queue it for Second Brain."
    if not note and msg.get("caption"):
        note = "I don't run captions: send a command as its own message."
    _reply(cid, f"Saved in Downloads\\Phone: {got}" + (f"\n{note}" if note else ""), markup)


# ---- messages ----------------------------------------------------------------------------

_ALLOWED = re.compile(r"(?i)\b(?:allowed|allow|aloud|allowing)\b")


def _rate_ok(clock: float) -> bool:
    while _rate and clock - _rate[0] > 60:
        _rate.popleft()
    if len(_rate) >= int(_cfg.get("rate_per_min", 10)):
        return False
    _rate.append(clock)
    return True


def _rate_said(cid: int, clock: float) -> bool:
    """_rate_ok; when it isn't, he is told, at most once a minute."""
    ok = _rate_ok(clock)
    if not ok and (not _st.get("slow_said") or clock - _st["slow_said"] > 60):
        _st["slow_said"] = clock
        _reply(cid, "Too many commands. Wait a minute.")
    return ok


def _say_once(cid: int, key: str, text: str) -> None:
    """A notice at most once a minute."""
    clock = _get("clock")()
    if clock - _st.get(key, -1e9) > 60:
        _st[key] = clock
        _reply(cid, text)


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
    # Keeping something runs nothing, so it counts however old it is (and before the age rules
    # below, which still decide every order).
    late = isinstance(sent, (int, float)) and (
        sent < _st.get("floor", 0) or sent - _get("now")() > CLOCK_S
        or _get("now")() - sent > float(_cfg.get("max_age_s", 120)))
    if _share(cid, msg, late):
        return
    if isinstance(sent, (int, float)):
        if sent < _st.get("floor", 0):
            return
        if sent - _get("now")() > CLOCK_S:
            # 2026-12-25: with the clock 3 h behind, an hour-old "shut down the pc" looked new.
            _say_once(cid, "clock_said", CLOCK)
            return
        if _get("now")() - sent > float(_cfg.get("max_age_s", 120)):
            if sent >= _st.get("since", float("inf")):    # sent while Jarvis was running
                _say_once(cid, "late_said", LATE)
            return
    if any(msg.get(k) for k in FORWARDED):
        # A forwarded message or one sent through a bot is someone else's words, never
        # a command (review 2026-11-22). Forwarded voice notes too.
        _reply(cid, NOT_TYPED)
        return
    sent = sent if isinstance(sent, (int, float)) else None
    private = chat.get("type") == "private"
    if text is None:
        if private and (msg.get("photo") or msg.get("document")):
            _go("quick", cid, lambda: _take_file(cid, msg), sent, keep=True)
            return
        if any(msg.get(k) for k in ("photo", "document", "video")):
            _say_once(cid, "files_said", NO_FILES)       # once for a whole album
            return
        _go("run", cid, lambda: _handle_voice(cid, msg, clock), sent)
        return
    if private and _direct(cid, text, clock, sent):
        return
    if text.startswith("/"):
        _slash(cid, text)
        return
    if not text:
        return
    if " ".join(text.lower().split()) == "move a window":    # his keyboard's button (a design rule)
        _slash(cid, "/move")
        return
    _go("run", cid, lambda: _run_and_reply(cid, text, clock), sent)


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
    if stopped():
        return                                   # "stop" came while his voice note was being heard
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
    if not rated and not _rate_said(cid, clock):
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
    late = bool(_st.get("late_taps"))
    data = str(cq.get("data") or "")
    if data.startswith("p2b:"):                          # a question about saving
        brain = _st.get("brain")
        said, order = (("That tap reached me too late. Send it again.", "") if late else
                       ("Saving to Second Brain is off. Nothing was done.", "") if brain is None
                       else brain.on_tap(cid, data))
        _poll_side("answerCallbackQuery", {"callback_query_id": cq.get("id"),
                                           **({"text": said} if said else {})})
        if order:                                        # tapped: the usual limits, never unrestricted
            clock = _get("clock")()
            _go("run", cid, lambda: _run_and_reply(cid, order, clock, tapped=True))
        return
    b = _buttons()
    text = b.resolve(data) if b is not None and not late else None
    answer = {"callback_query_id": cq.get("id")}
    if late:
        answer["text"] = "That tap reached me too late. Tap it again."
    elif not text:
        answer["text"] = "That button has expired. Send the command again."
    _poll_side("answerCallbackQuery", answer)
    if text and text.startswith("/"):
        _slash(cid, text)                                    # "Move a window" -> /move
    elif text:
        clock = _get("clock")()
        _go("run", cid, lambda: _run_and_reply(cid, text, clock, tapped=True))


def _lane_api() -> str:
    """Which Api this thread may use: the poll thread's own is held by the long poll."""
    lane = getattr(_here, "lane", None)
    if lane is None:
        return "api"
    key = f"{lane.name}_api"
    if key not in _st:
        _st[key] = _get("api")(_st["token"])
    return key


def _fetch(file_id: str, limit: int | None = None) -> bytes:
    """getFile, then the download (the token stays inside Api)."""
    which = _lane_api()
    info = _api_call("getFile", {"file_id": file_id}, 10, which) or {}
    path = info.get("file_path") if isinstance(info, dict) else None
    if not path:
        raise ApiError("no file path")
    api = _st[which]
    return api.download(path) if limit is None else api.download(path, 60.0, limit)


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
    if not _rate_said(cid, clock):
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
        "/start: your usual commands as a keyboard. \"stop\" ends what runs, \"status\" says how "
        "Jarvis is doing, \"send me a screenshot\" (or \"of screen 2\") sends the screens. A photo "
        "or document you send is saved in Downloads\\Phone.")
SHARE_HELP = (" Share a link to file it in Second Brain; \"save: ...\" keeps words, the caption "
              "\"save\" files a photo or document, and a forwarded message is kept, never run.")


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
        _reply(cid, HELP + (SHARE_HELP if _st.get("brain") is not None else ""))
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
    if looks_secret(text) or _outbox.qsize() >= 20:      # replies are stuck: don't pile up
        return False
    chat = paired_chat()
    if chat is None:
        return False
    clock = _get("clock")()
    while _fwd_rate and clock - _fwd_rate[0] > 60:
        _fwd_rate.popleft()
    # The same text again within a minute is the same box; later it is news ("Timer is done").
    last, at = _st.get("last_fwd") or ("", 0.0)
    if len(_fwd_rate) >= int(_cfg.get("forward_per_min", 20)) or (last == text and clock - at < 60):
        return False
    _fwd_rate.append(clock)
    _st["last_fwd"] = text, clock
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
             "buttons, /start for your usual commands as a keyboard. Share a link, PDF, photo "
             "or text to the bot and it is filed in Second Brain with a summary (only with "
             "the Second Brain app on this PC).",
     "notes": ["needs a bot token (docs/PHONE_SETUP.md)", "only your paired chat is answered",
               "deleting: reply 'allowed, allowed' within 2 minutes",
               "your password into its box and sending email work; the password is never "
               "logged or shown",
               "never money, changing passwords, security settings or public posts"]},
]
