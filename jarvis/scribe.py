"""ElevenLabs Scribe v3 in the cloud: the main hearing for commands (design note
~01:00: "make the switch to ElevenLabs Scribe V3").

Why: on his 32 recordings with known text scribe_v3 got 18% of the words wrong (11% with
keyterms) against 30% for Whisper large-v3 on the GPU, at ~0.7 s against ~0.2 s, and it
got "Kesariya" with no help. It runs next to Whisper on every command
(jarvis.listener._finish); its text is the main hearing when it answers within
`stt.cloud_wait` s after the local hearing is ready, and Whisper's English text is then
the second hearing the brain sees. Late, failed, off or no key: Whisper as before.

- Key: ELEVENLABS_API_KEY from the environment or his Windows user settings
  (HKCU\\Environment, set with setx). It only goes into the xi-api-key header: never
  logged, printed, put in an error message or a repr.
- Keyterms (names to listen for): only names from his real use (memory.names) plus the
  fixed app names in `stt.cloud_app_terms`, never a list of test answers. Names lists
  can make a model write a name that wasn't said ("Kesariya lofi music on Spotify" for
  "Play some lofi music on Spotify", 2026-11-18 test), so `choose` also demotes a
  hearing whose listed name no local hearing has anything like.
- ElevenLabs keeps request logs by default (zero retention is for enterprise plans).
- One requests.Session kept warm (a small GET without the key or audio every
  `stt.cloud_keepalive` s), so a command doesn't pay a new TLS handshake.
- Never in typed / dry runs or tests (the app only makes it in a real voice run), and the
  listener sends nothing while another app records from the mic.
- Seconds sent are counted per day for the log line (the free tier is counted in hours),
  and every answered request is a line in the spend ledger (jarvis.spend: seconds,
  keyterms, cost at the pricing page's rate, the command's voice log id).
- Out of credit (design note): a 402, a "quota_exceeded" / insufficient
  credits answer pauses ElevenLabs (jarvis.spend, kept across restarts): Whisper is the
  main hearing, he's told once, and "resume ElevenLabs" turns it back on. A timeout,
  429 or 5xx is not out of credit (those only count as strikes, below).

Realtime (`stt.cloud_mode = "realtime"`, the default since 2026-11-18 ~01:45; owner: "1.5
seconds is too much"): Scribe v3 Live over a websocket (LiveCall). The listener opens it at
the wake (it connects on its own thread while he says the command, ~0.4 s), sends the
audio from the start of speech in 80 ms blocks as the mic gives them, and commits at the
end of speech; the text comes ~0.33 s later (his 34 clips: median 330 ms, worst 457 ms;
batch: 0.7 s in the test, 1.4 s live). Same words wrong on his Lenovo mic (8% with
keyterms vs 6% batch); worse on the old NVIDIA Broadcast clips. $0.22 an hour + $0.08 for
keyterms; keyterms at most 50, 20 characters each. One socket per command (a kept-open
one was no faster, carried words over from the last command, and the server drops an idle
socket after ~15 s). `cloud_mode = "batch"` is the old POST after he stops.
"""
from __future__ import annotations

import base64
import difflib
import json
import logging
import os
import queue
import re
import threading
import time
from types import SimpleNamespace
from typing import Iterable, NamedTuple
from urllib.parse import urlencode, urlsplit

import numpy as np
import requests

from . import spend
from .island import ownlook

log = logging.getLogger("jarvis")

RATE = 16000
ENV = "ELEVENLABS_API_KEY"
URL = "https://api.elevenlabs.io/v1/speech-to-text"   # the India host refused his key
APP_TERMS = ["Jarvis", "Spotify", "YouTube", "Netflix", "WhatsApp", "Brave", "VLC",
             "ChatGPT", "Gmail", "Wispr Flow"]
STRIKES = 3              # late / failed answers in a row before it rests
OUTAGE_REST_S = 10.0     # the rest when no connection could be made at all
_TERM_OK = re.compile(r"^[\w\s'&.\-]+$")
# Realtime (Scribe v3 Live). Docs, read 2026-11-18: wss .../v1/speech-to-text/realtime,
# xi-api-key header (server side), input_audio_chunk {audio_base_64, commit, sample_rate},
# committed_transcript after a commit; keyterms at most 50, 20 characters each.
LIVE_URL = "wss://api.elevenlabs.io/v1/speech-to-text/realtime"
LIVE_MODEL = "scribe_v3_live"
LIVE_MAX_TERMS, LIVE_TERM_CHARS = 50, 20
LIVE_MSG_BYTES = RATE    # a backlog (slow open) goes out in messages of 0.5 s at most
LIVE_LIFETIME = 90.0     # s: a session never outlives this, whatever happens
QUIET_PEAK = 0.01        # a command this quiet is dropped (listener): nothing leaves for it
# Realtime error messages that never mean "out of credit" (only quota_exceeded, or an
# "error" whose text says so, does).
_LIVE_NOT_CREDIT = {"rate_limited", "queue_overflow", "resource_exhausted", "commit_throttled",
                    "session_time_limit_exceeded", "chunk_size_exceeded", "transcriber_error",
                    "input_error", "invalid_request", "auth_error", "unaccepted_terms",
                    "insufficient_audio_activity"}
_COMMIT, _CLOSE, _TIMEOUT = object(), object(), object()


class ScribeError(Exception):
    """A failed call. The message never contains the key. offline: it never reached them."""

    def __init__(self, text: str, offline: bool = False):
        super().__init__(text)
        self.offline = offline


def user_env_key(name: str = ENV) -> str:
    """The key from his Windows user settings (setx), for a Jarvis started before it was
    set (as cloud_brain does for the Anthropic key)."""
    try:
        import winreg
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, "Environment") as k:
            return str(winreg.QueryValueEx(k, name)[0] or "").strip()
    except OSError:
        return ""


def find_key() -> str:
    return (os.environ.get(ENV) or "").strip() or user_env_key()


def pcm16(audio: np.ndarray) -> bytes:
    """16 kHz mono float -> raw 16-bit little-endian PCM (file_format pcm_s16le_16)."""
    a = np.clip(np.asarray(audio, np.float32), -1.0, 1.0)
    return (a * 32767).astype("<i2").tobytes()


def keyterms(memory, cfg: dict) -> list[str]:
    """App names, then the names he used (memory.names, newest first): deduplicated,
    under 50 characters, at most 5 words each (ElevenLabs' limits), at most
    `cloud_max_keyterms`."""
    if not cfg.get("cloud_keyterms", True):
        return []
    names = [str(n) for n in cfg.get("cloud_app_terms", APP_TERMS)]
    if memory is not None and hasattr(memory, "known_names"):
        try:
            names += [str(n) for n in reversed(memory.known_names())]
        except Exception:
            log.debug("couldn't read the names for the cloud hearing", exc_info=True)
    out, seen = [], set()
    for n in names:
        n = " ".join(n.split()).strip(" .,'\"")
        if not (2 <= len(n) < 50) or len(n.split()) > 5 or not any(c.isalpha() for c in n) \
                or not _TERM_OK.match(n) or n.lower() in seen:
            continue
        seen.add(n.lower())
        out.append(n)
    return out[:max(0, int(cfg.get("cloud_max_keyterms", 50)))]


def live_keyterms(terms: Iterable[str]) -> list[str]:
    """The realtime API's limits: at most 50 keyterms of at most 20 characters."""
    return [t for t in terms if len(t) <= LIVE_TERM_CHARS][:LIVE_MAX_TERMS]


def ws_connect(url: str, headers: dict, timeout: float):
    """The real websocket (websockets 17's threading client): the handshake happens
    here (legacy=True: a connection, not a reconnecting iterator); it is a context
    manager that closes it. No compression (base64 audio doesn't shrink and it costs
    time), no pings (a session lasts seconds), the system proxy if any."""
    from websockets.sync.client import connect
    return connect(url, additional_headers=headers, compression=None, open_timeout=timeout,
                   ping_interval=None, close_timeout=1, legacy=True)


UNUSUAL = "detected_unusual_activity"
# Explicit credit words: a general error pauses ElevenLabs only with one of these (review
# 2026-11-18: "quota" alone can be a concurrency quota). ElevenLabs' own quota message:
# "This request exceeds your quota of 10000. You have 0 credits remaining".
_CREDIT_TEXT = re.compile(
    r"insufficient (?:credits?|funds|balance)|out of credits?|"
    r"credits? (?:exhausted|ran out|depleted)|\b0 credits remaining|"
    r"exceeds your (?:credit |character )?quota of \d|payment (?:required|failed)|"
    r"free tier usage disabled|subscription (?:required|expired|inactive|is past due)",
    re.I)


def live_billing(kind: str, message: str) -> str | None:
    """Why a realtime error message means "out of credit", else None. quota_exceeded
    always does; rate limits, overflows, bad input, a bad key and unusual activity never
    do; any other error only when its text has explicit credit words."""
    if kind == "quota_exceeded":
        return f"quota_exceeded ({message[:120]})" if message else "quota_exceeded"
    if kind in _LIVE_NOT_CREDIT or kind == UNUSUAL or UNUSUAL in (message or ""):
        return None
    m = _CREDIT_TEXT.search(message or "")
    return f"{kind}: {message[:120]}" if m else None


def _unusual(body) -> bool:
    """ElevenLabs flagged the account ("detected_unusual_activity"): not out of credit."""
    try:
        return UNUSUAL in json.dumps(body)
    except (TypeError, ValueError):
        return UNUSUAL in str(body)


def _body(r):
    """The answer's JSON, else its text."""
    try:
        return r.json()
    except ValueError:
        return r.text or ""


def _where(e: BaseException, url: str) -> str:
    """", WinError 10013, api.elevenlabs.io": the Windows code behind a refused connection
    and the host, for the log (25 Dec 2026). Never the exception's own text."""
    code, seen = "", 0
    while e is not None and seen < 10:
        n = getattr(e, "winerror", None)
        if isinstance(n, int):
            code = f", WinError {n}"
            break
        e, seen = e.__cause__ or e.__context__, seen + 1
    return f"{code}, {urlsplit(url).hostname}"


def _detail(r) -> str:
    try:
        j = r.json()
    except ValueError:
        return (r.text or "")[:200]
    d = j.get("detail", j) if isinstance(j, dict) else j
    if isinstance(d, dict):
        d = d.get("message") or d.get("status") or d
    return str(d)[:200]


class Call:
    """One transcription on its own thread, started next to Whisper's passes."""

    def __init__(self, scribe: "Scribe", audio: np.ndarray, terms: Iterable[str],
                 command: str | None = None):
        self.text = ""
        self.error: Exception | None = None
        self.ms: float | None = None
        self.seconds = len(audio) / RATE
        self._done = threading.Event()
        self._t0 = time.monotonic()
        threading.Thread(target=self._run, args=(scribe, audio, list(terms), command),
                         daemon=True, name="scribe").start()

    def _run(self, scribe: "Scribe", audio: np.ndarray, terms: list[str],
             command: str | None = None) -> None:
        try:
            self.text = scribe.transcribe(audio, terms, command=command)
        except ScribeError as e:
            self.error = e
        except Exception as e:                          # a bug: still no key in it
            self.error = ScribeError(scribe.redact(f"{type(e).__name__}: {e}"))
        finally:
            self.ms = (time.monotonic() - self._t0) * 1000
            self._done.set()

    @property
    def done(self) -> bool:
        return self._done.is_set()

    def wait(self, timeout: float) -> bool:
        """True if it finished (answer or error) within timeout seconds."""
        return self._done.wait(max(0.0, float(timeout)))


class LiveCall:
    """One command streamed to Scribe v3 Live. Opened at the wake (Scribe.open_live),
    fed from the start of speech, committed at its end; the committed text comes ~0.33 s
    later. The same face as Call for the listener's _finish: text, error, ms (from the
    end of speech), done, wait(), seconds (sent).

    Threads: the listener thread only calls feed() / finish() / cancel(), which only
    queue (never the network, never waiting). One sender thread connects, sends and
    closes; one receiver thread per socket reads. Results under a lock. Blocks that come
    before the socket is open wait in the queue and go out when it opens. Before any
    audio, an unused socket is closed after `cloud_live_idle` s (the server drops one
    after ~15 s with nothing sent) and opened again when the audio starts."""

    live = True

    def __init__(self, scribe: "Scribe", memory=None):
        self.text = ""
        self.error: Exception | None = None
        self.ms: float | None = None           # end of speech -> committed text
        self.partial = ""                      # its latest interim text (logs only)
        self.partials: list[tuple[float, str]] = []   # when each came (jarvis.timing)
        self.terms: list[str] = []
        # His whole name dictionary (jarvis.vocab), sent as Scribe v3 Live's
        # keyterm_library in the first audio message of each socket (design note
        # 04:05: a dictionary like Wispr Flow's, not names preloaded at the wake).
        self.library: list[str] = []
        self._lib_pending = False
        self.command: str | None = None        # the voice log id, for the spend ledger
        self.cancelled = False                 # a second wake / terminate / dropped listen
        self.skipped = ""                      # never opened (paused, resting): no answer
        self.connect_ms: float | None = None
        self._sc = scribe
        self._q: queue.Queue = queue.Queue()
        self._lock = threading.Lock()
        self._done = threading.Event()
        self._closed = False                   # close() / cancel(): nothing more goes out
        self._finishing = False                # finish() was called
        self._commit_sent = False
        self._t0 = time.monotonic()
        self._t_end: float | None = None       # the end of speech
        self.lead_ms = 0                       # asked so long before the listener's end of speech
        self._texts: list[str] = []
        self._sent = 0                         # bytes of audio sent
        self._thread = threading.Thread(target=self._run, args=(memory,), daemon=True,
                                        name="scribe-live")
        self._thread.start()

    def __repr__(self) -> str:
        return (f"LiveCall({'done' if self.done else 'open'}, sent {self.seconds:.1f} s"
                f"{', cancelled' if self.cancelled else ''})")

    # ---- the listener's side (never blocks) -----------------------------------

    def feed(self, audio: np.ndarray) -> None:
        """Audio from the start of speech, in order (16 kHz mono float)."""
        if self._closed or self._finishing or self._done.is_set():
            return
        self._q.put(pcm16(audio))

    def finish(self) -> None:
        """The end of speech: commit; the answer is the text."""
        if self._closed or self._finishing or self._done.is_set():
            return
        self._finishing = True
        self._t_end = time.monotonic()
        self._q.put(_COMMIT)

    def cancel(self, why: str) -> None:
        """Drop it at once (a second "Hey Jarvis", terminate, a dropped listen): the
        socket closes, nothing more is sent, waiters return, a late answer is ignored."""
        with self._lock:
            first = not self._closed
            self._closed = True
            if not self._done.is_set():
                self.cancelled = True
                self.error = ScribeError(f"cancelled ({why})")
                self._done.set()
        if first:
            log.debug("cloud hearing: live session closed (%s)", why)
            self._q.put(_CLOSE)

    def close(self) -> None:
        """The listener has what it needs, or stopped waiting: close the socket."""
        with self._lock:
            first = not self._closed
            self._closed = True
        if first:
            self._q.put(_CLOSE)

    @property
    def done(self) -> bool:
        return self._done.is_set()

    @property
    def asked_at(self) -> float | None:
        """time.monotonic() of finish(): `ms` counts from here."""
        return self._t_end

    @property
    def seconds(self) -> float:
        return self._sent / 2 / RATE

    def wait(self, timeout: float) -> bool:
        """True if it finished (answer or error) within timeout seconds."""
        return self._done.wait(max(0.0, float(timeout)))

    # ---- the sender thread ----------------------------------------------------

    def _run(self, memory) -> None:
        sc = self._sc
        try:
            if not sc.available():
                self.skipped = "paused or resting"
                self._done.set()
                return
            try:
                self.terms = [] if sc._no_terms else live_keyterms(sc.keyterms(memory))
            except Exception:
                log.debug("cloud hearing: no keyterms", exc_info=True)
                self.terms = []
            try:
                self.library = [] if sc._no_library else sc.library(memory)
            except Exception:
                log.debug("cloud hearing: no keyterm library", exc_info=True)
                self.library = []
            items: list = []
            while not self._closed:
                left = self._socket(items)
                if left is None:
                    break
                # Closed unused (nothing said yet): open again with the first audio.
                item = self._next(None)
                if item is _TIMEOUT or item is _CLOSE:
                    break
                items = [item]
        except Exception as e:                         # a bug: still no key in it
            self._fail(ScribeError(sc.redact(f"{type(e).__name__}: {e}")))
        finally:
            with self._lock:
                self._closed = True
            self._bill()

    def _next(self, timeout: float | None):
        """The next queued item, or _TIMEOUT after `timeout` s or at the lifetime's end."""
        left = self._t0 + LIVE_LIFETIME - time.monotonic()
        wait = left if timeout is None else min(timeout, left)
        if wait <= 0:
            return _TIMEOUT
        try:
            return self._q.get(timeout=wait)
        except queue.Empty:
            return _TIMEOUT

    def _drain(self) -> list:
        out = []
        while True:
            try:
                out.append(self._q.get_nowait())
            except queue.Empty:
                return out

    def _socket(self, items: list) -> list | None:
        """One websocket: connect, send what comes until the listener closes it. Returns
        None when this call is over, or [] when it was closed before any audio (idle)."""
        sc = self._sc
        # This socket's own flags (an old socket's receiver may still be ending).
        sock = SimpleNamespace(started=threading.Event(), closing=False)
        t0 = time.monotonic()
        try:
            cm = sc._connect(sc.live_url_for(self.terms), {"xi-api-key": sc._key},
                             sc.open_timeout)
            ws = cm.__enter__()
        except Exception as e:
            self._fail(sc.handshake_error(e, bool(self.terms)))
            return None
        self.connect_ms = (time.monotonic() - t0) * 1000
        self._lib_pending = bool(self.library)     # a new session: the library again
        log.debug("cloud hearing: live socket open in %.0f ms", self.connect_ms)
        try:
            threading.Thread(target=self._receive, args=(ws, sock), daemon=True,
                             name="scribe-live-rx").start()
            if not sock.started.wait(sc.open_timeout):
                self._fail(ScribeError(f"no session start in {sc.open_timeout:g} s"))
                return None
            if self._done.is_set():
                return None                  # an error message, or cancelled meanwhile
            while True:
                if not items:
                    nothing_yet = not self._sent and not self._commit_sent
                    item = self._next(sc.live_idle if nothing_yet else None)
                    if item is _TIMEOUT:
                        if nothing_yet and not self._closed:
                            log.debug("cloud hearing: no speech yet; live socket closed "
                                      "until there is")
                            return []
                        return None
                    items = [item] + self._drain()
                buf: list[bytes] = []
                for it in items:
                    if it is _CLOSE:
                        return None
                    if it is _COMMIT:
                        self._send(ws, buf, commit=True)
                        buf = []
                        continue
                    if buf and sum(map(len, buf)) + len(it) > LIVE_MSG_BYTES:
                        self._send(ws, buf)
                        buf = []
                    buf.append(it)
                if buf:
                    self._send(ws, buf)
                items = []
        except Exception as e:
            if not self._closed:
                self._fail(ScribeError(f"connection lost while sending ({type(e).__name__})"))
            return None
        finally:
            sock.closing = True
            try:
                cm.__exit__(None, None, None)
            except Exception:
                log.debug("cloud hearing: closing the live socket failed", exc_info=True)

    def _send(self, ws, parts: list[bytes], commit: bool = False) -> None:
        if self._closed:
            return
        b = b"".join(parts)
        if commit:
            self._commit_sent = True             # before sending: the answer may be quick
        msg = {"message_type": "input_audio_chunk",
               "audio_base_64": base64.b64encode(b).decode("ascii"),
               "commit": bool(commit), "sample_rate": RATE}
        if self._lib_pending:
            # Only accepted in the first chunk of a session (ElevenLabs docs).
            msg["keyterm_library"] = list(self.library)
            self._lib_pending = False
        ws.send(json.dumps(msg))
        if b:
            with self._lock:
                self._sent += len(b)
            self._sc._count(len(b) / 2 / RATE)

    # ---- the receiver thread --------------------------------------------------

    def _receive(self, ws, sock) -> None:
        why = ""
        try:
            for raw in ws:
                try:
                    m = json.loads(raw)
                except (TypeError, ValueError):
                    continue
                if not isinstance(m, dict):
                    continue
                kind = str(m.get("message_type", ""))
                if kind == "session_started":
                    sock.started.set()
                elif kind == "partial_transcript":
                    self.partial = str(m.get("text", "")).strip()
                    if self.partial and len(self.partials) < 200:
                        self.partials.append((time.monotonic(), self.partial))
                elif kind == "committed_transcript":
                    self._committed(str(m.get("text", "")).strip())
                elif kind == "insufficient_audio_activity":
                    self._committed("")          # no speech in it: an empty answer
                elif kind == "warning":
                    log.debug("cloud hearing: live warning %s",
                              self._sc.redact(str(m.get("warning", "")))[:200])
                elif kind == "error" or kind.endswith("_error") or kind in _LIVE_NOT_CREDIT \
                        or kind in ("quota_exceeded", UNUSUAL):
                    self._server_error(kind, str(m.get("error") or m.get("message") or ""))
        except Exception as e:
            why = type(e).__name__
        finally:
            sock.started.set()                   # a sender waiting for the start goes on
            if not sock.closing and not self._closed and not self._done.is_set() \
                    and (self._sent or self._finishing):
                code = getattr(ws, "close_code", None)
                self._fail(ScribeError(f"connection closed ({why or code or 'by the server'})"))

    def _committed(self, text: str) -> None:
        with self._lock:
            self._texts.append(text)
            if not self._commit_sent or self._done.is_set() or self._closed:
                return
            self.text = " ".join(t for t in self._texts if t).strip()
            self.ms = (time.monotonic() - (self._t_end or self._t0)) * 1000
            self._done.set()

    def _server_error(self, kind: str, message: str) -> None:
        sc = self._sc
        message = sc.redact(message)[:200]
        if kind == UNUSUAL or UNUSUAL in message:
            # Not a credit problem: Whisper for this command, no pause, but say so.
            log.warning("cloud hearing: ElevenLabs flagged unusual activity (%s); Whisper "
                        "for this command", message or kind)
            self._fail(ScribeError(f"{UNUSUAL}: {message}" if message else UNUSUAL))
            return
        billing = live_billing(kind, message)
        if billing:
            # Out of credit / quota: Whisper until he says "resume ElevenLabs".
            spend.pause("elevenlabs", sc.redact(billing))
            self._fail(ScribeError(f"out of credit ({kind}): {message}"))
            return
        if kind in ("invalid_request", "input_error") and self.library \
                and "library" in message.lower() and not sc._no_library:
            sc._no_library = True
            log.warning("cloud hearing: ElevenLabs refused the name dictionary (%s); "
                        "sending none from now on", message)
        elif kind in ("invalid_request", "input_error") and self.terms \
                and "keyterm" in message.lower() and not sc._no_terms:
            sc._no_terms = True
            log.warning("cloud hearing: ElevenLabs refused our keyterms (%s); sending none "
                        "from now on", message)
        self._fail(ScribeError(f"{kind}: {message}" if message else kind))

    def _fail(self, error: Exception) -> None:
        with self._lock:
            if self._done.is_set():
                return
            self.error = error
            if self._t_end is not None:
                self.ms = (time.monotonic() - self._t_end) * 1000
            self._done.set()

    def _bill(self) -> None:
        """The audio sent is billed whatever became of it: one ledger line."""
        seconds = self.seconds
        if seconds <= 0:
            return
        sc = self._sc
        try:
            spend.record("elevenlabs", sc.live_model,
                         {"seconds": round(seconds, 2), "keyterms": len(self.terms)},
                         spend.scribe_cost(seconds, sc.live_model, len(self.terms)),
                         "hearing", self.command)
        except Exception:
            log.debug("cloud hearing: couldn't record the live session", exc_info=True)


class Scribe:
    def __init__(self, cfg: dict, key: str | None = None, session=None,
                 clock=time.monotonic, today=lambda: time.strftime("%Y-%m-%d"),
                 connect=None):
        self.cfg = cfg
        self.model = str(cfg.get("cloud_model", "scribe_v3"))
        self.url = str(cfg.get("cloud_url", URL))
        self.language = str(cfg.get("cloud_language", "") or "")
        self.timeout = float(cfg.get("cloud_timeout", 5.0))
        # "realtime": streamed while he talks (LiveCall); "batch": one POST after.
        self.mode = "batch" if str(cfg.get("cloud_mode", "realtime") or "").strip().lower() \
            == "batch" else "realtime"
        self.live = self.mode == "realtime"
        self.live_model = str(cfg.get("cloud_live_model", LIVE_MODEL))
        self.live_url = str(cfg.get("cloud_live_url", LIVE_URL))
        self.open_timeout = float(cfg.get("cloud_live_open_timeout", 3.0))
        self.live_idle = float(cfg.get("cloud_live_idle", 10.0))
        # How long the listener waits for it once the local hearing is ready.
        self.wait_s = float(cfg.get("cloud_live_wait", 0.8)) if self.live \
            else float(cfg.get("cloud_wait", 1.5))
        self._connect = connect if connect is not None else ws_connect
        self._key = (key if key is not None else find_key()).strip()
        self.session = session if session is not None else requests.Session()
        self._clock, self._today = clock, today
        self._lock = threading.Lock()
        self._day, self._sent = "", 0.0
        self._strikes, self._rest_until = 0, 0.0
        self._no_terms = False                 # ElevenLabs refused our keyterms once
        self._no_library = False               # ... or the keyterm library
        self._resume_seen = 0.0                # the last "resume ElevenLabs" acted on
        self._stop = threading.Event()

    def __repr__(self) -> str:
        return (f"Scribe({self.live_model if self.live else self.model}, "
                f"key {'set' if self._key else 'missing'})")

    @property
    def has_key(self) -> bool:
        return bool(self._key)

    def redact(self, text: str) -> str:
        text = str(text)
        return text.replace(self._key, "<key>") if self._key else text

    def available(self) -> bool:
        """A key, not paused for credit (jarvis.spend), and not resting after several
        late / failed answers in a row. "Resume ElevenLabs" also ends the rest."""
        if not self._key or spend.paused("elevenlabs"):
            return False
        from . import hearing
        if hearing.local_only():
            return False                 # he chose local hearing (jarvis.hearing)
        back = spend.resumed_at("elevenlabs")
        if back > self._resume_seen:
            with self._lock:
                self._resume_seen = back
                self._strikes, self._rest_until = 0, 0.0
        return self._clock() >= self._rest_until

    def keyterms(self, memory) -> list[str]:
        return keyterms(memory, self.cfg)

    def library(self, memory) -> list[str]:
        """His whole name dictionary for Scribe v3 Live's keyterm_library (jarvis.vocab:
        YouTube subscriptions, Spotify songs and artists, the names he said, app names;
        at most 10,000 terms of 50 characters). `cloud_library = false` turns it off."""
        from . import vocab
        if not self.cfg.get("cloud_library", True) or self._no_library or \
                not vocab.enabled():
            return []
        return vocab.library(vocab.memory_names(memory),
                             extra=[str(t) for t in self.cfg.get("cloud_app_terms",
                                                                 APP_TERMS)])

    def names_only(self, terms: Iterable[str]) -> list[str]:
        """The keyterms that came from his memory, not the fixed app names: the ones
        `choose` checks (a wrong title starts the wrong song; "WhatsApp" heard by Scribe
        alone, e.g. Whisper's "Moveman once again", is usually right)."""
        app = {str(t).lower() for t in self.cfg.get("cloud_app_terms", APP_TERMS)}
        return [t for t in terms if t.lower() not in app]

    # ---- realtime -------------------------------------------------------------------

    def open_live(self, memory=None) -> LiveCall:
        """A realtime session for one command (the listener, at the wake). Returns at
        once: it connects on its own thread; keyterms from `memory` are read there."""
        return LiveCall(self, memory)

    def live_url_for(self, terms: Iterable[str] = ()) -> str:
        """The realtime URL. The key never goes in it (the xi-api-key header carries it)."""
        q = [("model_id", self.live_model), ("audio_format", "pcm_16000"),
             ("commit_strategy", "manual")]
        if self.language:
            q.append(("language_code", self.language))
        q += [("keyterms", t) for t in terms]
        return f"{self.live_url}?{urlencode(q)}"

    def handshake_error(self, e: Exception, had_terms: bool = False) -> ScribeError:
        """A failed websocket open as a ScribeError (never with the key). An answer that
        says out of credit (402, quota) pauses ElevenLabs as the batch call does."""
        resp = getattr(e, "response", None)
        status = getattr(resp, "status_code", None)
        if status is None:
            return ScribeError(f"couldn't connect ({type(e).__name__}){_where(e, self.live_url)}", offline=True)
        raw = getattr(resp, "body", b"") or b""
        try:
            body = json.loads(raw.decode("utf-8", "replace") if isinstance(raw, bytes) else raw)
        except (TypeError, ValueError):
            body = raw.decode("utf-8", "replace") if isinstance(raw, bytes) else str(raw)
        detail = self.redact(str(body.get("detail", body) if isinstance(body, dict)
                                 else body))[:200]
        if _unusual(body):
            log.warning("cloud hearing: ElevenLabs flagged unusual activity (HTTP %s); "
                        "Whisper for this command", status)
            return ScribeError(f"{UNUSUAL} (HTTP {status}): {detail}")
        billing = spend.elevenlabs_billing(status, body)
        if billing:
            spend.pause("elevenlabs", self.redact(billing))
            return ScribeError(f"out of credit (HTTP {status}): {detail}")
        if status in (400, 422) and had_terms and not self._no_terms:
            self._no_terms = True
            log.warning("cloud hearing: ElevenLabs refused a live session with keyterms "
                        "(%s); sending none from now on", detail)
        return ScribeError(f"couldn't connect (HTTP {status}): {detail}")

    # ---- the call ---------------------------------------------------------------

    def begin(self, audio: np.ndarray, terms: Iterable[str] = (),
              command: str | None = None) -> Call:
        """command: the voice log id of this command, for the spend ledger."""
        return Call(self, audio, terms, command)

    def transcribe(self, audio: np.ndarray, keyterms: Iterable[str] = (),
                   command: str | None = None, language: str | None = None) -> str:
        """Scribe's text for 16 kHz mono float audio. language: this call only (None =
        the setting). Raises ScribeError."""
        if not self._key:
            raise ScribeError(f"no {ENV}")
        if spend.paused("elevenlabs"):
            raise ScribeError("paused: out of credit")
        audio = np.asarray(audio, np.float32)
        terms = [] if self._no_terms else list(keyterms or ())
        fields = [("model_id", self.model), ("file_format", "pcm_s16le_16"),
                  ("tag_audio_events", "false")]
        lang = self.language if language is None else language
        if lang:
            fields.append(("language_code", lang))
        fields += [("keyterms", t) for t in terms]
        body = pcm16(audio)
        self._count(len(audio) / RATE)
        t0 = self._clock()
        r = None
        for attempt in (0, 1):
            try:
                r = self.session.post(
                    self.url, headers={"xi-api-key": self._key}, data=fields,
                    files={"file": ("audio.pcm", body, "application/octet-stream")},
                    timeout=self.timeout)
                break
            except requests.Timeout:
                raise ScribeError(f"no answer in {self.timeout:.0f} s") from None
            except requests.ConnectionError as e:
                # A kept-alive connection the server had just closed: once more, new one.
                if attempt == 0 and self._clock() - t0 < 1.0:
                    continue
                raise ScribeError(f"network error ({type(e).__name__})"
                                  f"{_where(e, self.url)}", offline=True) from None
            except requests.RequestException as e:
                raise ScribeError(f"request failed ({type(e).__name__})") from None
        if r.status_code != 200:
            detail = self.redact(_detail(r))
            billing = spend.elevenlabs_billing(r.status_code, _body(r))
            if billing:
                # Out of credit / quota: no more calls until he says "resume ElevenLabs".
                spend.pause("elevenlabs", self.redact(billing))
                raise ScribeError(f"out of credit (HTTP {r.status_code}): {detail}")
            if r.status_code in (400, 422) and terms and not self._no_terms:
                self._no_terms = True
                log.warning("cloud hearing: ElevenLabs refused a request with keyterms "
                            "(%s); sending none from now on", detail)
            raise ScribeError(f"HTTP {r.status_code}: {detail}")
        try:
            text = str(r.json().get("text", "")).strip()
        except (ValueError, AttributeError):
            raise ScribeError("the answer wasn't JSON") from None
        seconds = len(audio) / RATE
        spend.record("elevenlabs", self.model,
                     {"seconds": round(seconds, 2), "keyterms": len(terms)},
                     spend.scribe_cost(seconds, self.model, len(terms)), "hearing", command)
        return text

    def transcribe_file(self, data: bytes, filename: str, content_type: str, seconds: float,
                        keyterms: Iterable[str] = (), command: str | None = None,
                        purpose: str = "hearing", timeout: float | None = None,
                        language: str | None = None) -> tuple[str, str | None]:
        """One-shot Scribe of an encoded audio file as it is (Telegram's OGG/Opus voice
        notes, mp3, m4a, wav: ElevenLabs reads them directly, no file_format field).
        seconds: its length, for the ledger (the file has no PCM length here). Returns
        (text, language_code or None). Raises ScribeError; one try, no retry (the caller
        has a deadline). Same credit pause / keyterm handling as `transcribe`."""
        if not self._key:
            raise ScribeError(f"no {ENV}")
        if spend.paused("elevenlabs"):
            raise ScribeError("paused: out of credit")
        terms = [] if self._no_terms else list(keyterms or ())
        fields = [("model_id", self.model), ("tag_audio_events", "false")]
        lang = self.language if language is None else language
        if lang:
            fields.append(("language_code", lang))
        fields += [("keyterms", t) for t in terms]
        self._count(float(seconds))
        try:
            r = self.session.post(
                self.url, headers={"xi-api-key": self._key}, data=fields,
                files={"file": (filename, data, content_type)},
                timeout=float(timeout if timeout is not None else self.timeout))
        except requests.Timeout:
            raise ScribeError("no answer in time") from None
        except requests.ConnectionError as e:
            raise ScribeError(f"network error ({type(e).__name__})"
                              f"{_where(e, self.url)}") from None
        except requests.RequestException as e:
            raise ScribeError(f"request failed ({type(e).__name__})") from None
        if r.status_code != 200:
            detail = self.redact(_detail(r))
            billing = spend.elevenlabs_billing(r.status_code, _body(r))
            if billing:
                spend.pause("elevenlabs", self.redact(billing))
                raise ScribeError(f"out of credit (HTTP {r.status_code}): {detail}")
            if r.status_code in (400, 422) and terms and not self._no_terms:
                self._no_terms = True
                log.warning("cloud hearing: ElevenLabs refused a request with keyterms "
                            "(%s); sending none from now on", detail)
            raise ScribeError(f"HTTP {r.status_code}: {detail}")
        try:
            body = r.json()
            text = str(body.get("text", "")).strip()
            code = body.get("language_code")
        except (ValueError, AttributeError):
            raise ScribeError("the answer wasn't JSON") from None
        spend.record("elevenlabs", self.model,
                     {"seconds": round(float(seconds), 2), "keyterms": len(terms)},
                     spend.scribe_cost(float(seconds), self.model, len(terms)), purpose,
                     command)
        return text, (str(code) if code else None)

    # ---- bookkeeping ------------------------------------------------------------

    def _count(self, seconds: float) -> None:
        with self._lock:
            day = self._today()
            if day != self._day:
                self._day, self._sent = day, 0.0
            self._sent += seconds

    def sent_today(self) -> float:
        """Seconds of audio sent today (this run; the log line shows it)."""
        with self._lock:
            return self._sent if self._day == self._today() else 0.0

    def outcome(self, ok: bool, error: Exception | None = None) -> None:
        """The listener says whether the answer came in time. STRIKES late / failed in a
        row: rest `cloud_rest` s (each command would wait cloud_wait for nothing), then
        try again. error: why it failed; no connection at all rests only OUTAGE_REST_S,
        as those come back within half a minute (Cloudflare WARP, 26 Dec 2026)."""
        with self._lock:
            if ok:
                if self._strikes >= STRIKES:
                    log.info("cloud hearing: answering in time again")
                self._strikes = 0
                return
            self._strikes += 1
            if self._strikes >= STRIKES:
                rest = float(self.cfg.get("cloud_rest", 120))
                if getattr(error, "offline", False):
                    rest = min(rest, OUTAGE_REST_S)
                self._rest_until = self._clock() + rest
                (log.warning if self._strikes == STRIKES else log.debug)(
                    "cloud hearing: %d late or failed answers in a row; Whisper alone for "
                    "%.0f s", self._strikes, rest)

    # ---- warm connection --------------------------------------------------------

    def warm(self) -> float | None:
        """Opens (or keeps) the connection with a GET to the host's root: no key, no
        audio, nothing billed. Milliseconds, or None if it failed."""
        p = urlsplit(self.url)
        t0 = time.monotonic()
        try:
            r = self.session.get(f"{p.scheme}://{p.netloc}/", timeout=5,
                                 allow_redirects=False)
            _ = r.content                       # read: the connection goes back to the pool
        except Exception as e:
            log.debug("cloud hearing: warm-up failed (%s)", type(e).__name__)
            return None
        return (time.monotonic() - t0) * 1000

    def start(self) -> None:
        """Batch only: keeps the HTTPS connection warm. Realtime opens a new websocket
        for each command at the wake, so there's nothing to keep warm."""
        if self.live:
            return
        threading.Thread(target=self._keep_warm, daemon=True, name="scribe-warm").start()

    def _keep_warm(self) -> None:
        ms = self.warm()
        if ms is not None:
            log.info("cloud hearing: connection open in %.0f ms", ms)
        every = float(self.cfg.get("cloud_keepalive", 40))
        while every > 0 and not self._stop.wait(every):
            self.warm()

    def stop(self) -> None:
        self._stop.set()
        try:
            self.session.close()
        except Exception:
            pass


def make_scribe(cfg: dict) -> Scribe | None:
    """For start-up (app._startup, real voice runs only): a started Scribe when
    `stt.cloud` is "elevenlabs" and a key exists, else None. Logs which. Never raises."""
    try:
        which = str(cfg.get("cloud", "elevenlabs") or "off").strip().lower()
        if which in ("off", "none", "false", "no", ""):
            log.info("cloud hearing: off (stt.cloud = %r)", cfg.get("cloud"))
            return None
        if which != "elevenlabs":
            log.warning("cloud hearing: off (unknown stt.cloud %r)", cfg.get("cloud"))
            return None
        sc = Scribe(cfg)
        if not sc.has_key:
            log.info("cloud hearing: off (no %s in the environment or user settings)", ENV)
            return None
        sc.start()
        log.info("cloud hearing: ElevenLabs %s, %s (Whisper's text when it's %.1f s later "
                 "than the local hearing)", sc.live_model if sc.live else sc.model,
                 "realtime: streamed while he talks" if sc.live else "batch", sc.wait_s)
        if spend.paused("elevenlabs"):
            log.warning("cloud hearing: paused (out of credit since %s): Whisper hears "
                        "until he says 'resume ElevenLabs'",
                        spend.pause_info("elevenlabs").get("since", "?"))
        return sc
    except Exception:
        log.exception("cloud hearing: off (couldn't set it up)")
        return None


# ---- which hearing is the main one ---------------------------------------------

class Choice(NamedTuple):
    text: str          # main hearing
    alt: str           # second hearing for the brain
    hindi: str         # Hindi-letters hearing
    won: str           # "scribe", "whisper", "parakeet", "streaming" or "none"
    why: str           # why Scribe's text wasn't the main one ("" when it was)


def _words(text: str) -> list[str]:
    from .hinglish import romanize
    return re.findall(r"[a-z0-9]+", romanize(text or "").lower())


def _supported(term: list[str], words: list[str], min_ratio: float) -> bool:
    k = "".join(term)
    if k in "".join(words):
        return True
    n = len(term)
    for size in sorted({max(1, n - 1), n, n + 1}):
        for i in range(max(1, len(words) - size + 1)):
            if difflib.SequenceMatcher(None, k, "".join(words[i:i + size])).ratio() \
                    >= min_ratio:
                return True
    return False


def unheard_terms(cloud: str, terms: Iterable[str], others: Iterable[str],
                  min_ratio: float = 0.5) -> list[str]:
    """Listed names in Scribe's text that no other hearing has anything like ("Kesariya"
    where Whisper heard "Play some lo-fi music"): the list, not the voice, may have put
    them there. No other hearing at all: nothing to compare, nothing returned."""
    other = [w for w in (_words(o) for o in others if o and o.strip()) if w]
    if not other:
        return []
    said = " " + " ".join(_words(cloud)) + " "
    out = []
    for term in terms:
        tw = _words(term)
        if tw and f" {' '.join(tw)} " in said and \
                not any(_supported(tw, o, min_ratio) for o in other):
            out.append(term)
    return out


def _source(text: str, hearings: dict) -> str:
    if not text:
        return "none"
    for k in ("whisper", "parakeet", "streaming"):
        if text == hearings.get(k):
            return k
    return "streaming"


def choose(cloud: str, local: tuple[str, str], hearings: dict,
           terms: Iterable[str] = ()) -> Choice:
    """Main and second hearing once Scribe has answered in time (cloud) or not ("").

    local: (main, second) from Listener._pick_hearing (Whisper, else Parakeet, else the
    streaming hearing). hearings: {"whisper", "parakeet", "streaming", "hindi"}.
    - No usable answer (late, failed, empty, a stock "Thank you."): local, unchanged.
    - Hindi letters: it goes where Whisper's Hindi pass goes (the brain's "Hindi
      letters" line, romanised for the after-checks); the main text only in Roman
      letters, when there is no English hearing at all.
    - A listed name no local hearing supports: local stays main, Scribe second.
    - Else Scribe is main and the best local hearing (Whisper) second."""
    from .hinglish import has_hindi
    from .whisper import looks_made_up
    text, alt = local
    hindi = hearings.get("hindi", "") or ""
    name = _source(text, hearings)
    cloud = (cloud or "").strip()
    if not cloud:
        return Choice(text, alt, hindi, name, "no answer from scribe")
    if has_hindi(cloud):
        if not text.strip():
            # No English hearing at all: its Roman letters are the words (2026-11-18:
            # automatic language writes Hinglish in Hindi letters).
            from .hinglish import romanize
            return Choice(romanize(cloud).strip(), alt, cloud, "scribe",
                          "scribe wrote Hindi letters, no English hearing")
        said = f" {' '.join(_words(cloud))} "
        in_it = [f" {' '.join(_words(t))} " in said for t in (text, alt)]
        if len(_words(alt)) >= 4 and in_it == [False, True] and \
                f" {' '.join(_words(alt))} " not in f" {' '.join(_words(text))} ":
            # Hindi letters after a whole English order: the hearing that has the order to the word.
            text, alt, name = alt, text, _source(alt, hearings)
        return Choice(text, alt, cloud, name, "scribe wrote Hindi letters: Hindi hearing")
    if looks_made_up(cloud):
        return Choice(text, alt, hindi, name, "scribe heard no words")
    others = [hearings.get(k, "") for k in ("whisper", "parakeet", "streaming", "hindi")]
    unheard = unheard_terms(cloud, terms, others)
    if unheard:
        if not text:
            return Choice(cloud, alt, hindi, "scribe", "")
        return Choice(text, cloud, hindi, name,
                      f"scribe's {unheard[0]!r} is in no other hearing")
    return Choice(cloud, text or alt, hindi, "scribe", "")


def describe(call, on_time: bool, choice: Choice, whisper_ms: float | None,
             local_ms: float, scribe: Scribe, hedge: bool = False) -> str:
    """The log line's details: who won, why, both times, seconds sent today. A live
    call's time is from the end of speech, or from its earlier commit (lead_ms); a batch
    call's from its start."""
    if hedge:
        why = "local hearing enough: Whisper and Parakeet agree on fixed command words"
    elif call.error is not None:
        why = f"scribe failed: {scribe.redact(str(call.error))}"
    elif not on_time:
        why = f"scribe over {scribe.wait_s:g} s after the local hearing"
    else:
        why = choice.why

    def ms(v):
        return "-" if v is None else f"{v:.0f} ms"
    live = getattr(call, "live", False)
    lead = getattr(call, "lead_ms", 0)
    since = f" after it was asked, {lead} ms before the end" if lead else " after he stopped"
    took = (f"{ms(call.ms)}{since if live and call.ms is not None else ''}"
            if call.done else "still running")
    return (f"{choice.won}{f' ({why})' if why else ''}; scribe{' live' if live else ''} "
            f"{took}, whisper {ms(whisper_ms)}, local ready {local_ms:.0f} ms; sent "
            f"{call.seconds:.1f} s, today {scribe.sent_today():.0f} s")


# ---- when the local hearing is enough --------------------------------------------
# Lead, 2026-11-18 ~01:45 (the batch helper's hedge rule): no need to wait for Scribe when
# Whisper's English and Parakeet agree (case, punctuation and filler words aside) and
# every word is a fixed command word: such a command names nothing new. On his 32 clips it
# changed no result (11% words wrong, 24/32 exact, with keyterms); in his real log it
# applies to 26 of 71 commands (pause, play Netflix, full screen, shut down).
HEDGE_FILLER = {"uh", "um", "hmm", "uhh", "umm", "ah", "oh", "hey", "okay", "ok", "so",
                "yeah", "please", "jarvis"}
HEDGE_WORDS = {
    "pause", "stop", "resume", "volume", "louder", "quieter", "softer", "mute", "unmute",
    "next", "previous", "back", "forward", "rewind", "skip", "screen", "full", "exit",
    "monitor", "window", "move", "minimize", "maximize", "shut", "down", "terminate",
    "turn", "lower", "higher", "increase", "decrease", "up", "bit", "little", "lot",
    "first", "second", "third", "fourth", "fifth", "last", "1", "2", "3", "4", "5", "one",
    "two", "three", "four", "five", "tab", "new", "whatsapp", "gmail", "chatgpt", "vlc",
    "file", "explorer", "downloads", "documents", "folder", "what's", "what", "is", "time",
    "weather", "today", "like", "how", "are", "you", "can", "could", "would", "will",
    "i", "want", "to", "be", "go", "the", "a", "on", "list", "page", "subtitles", "intro",
    "episode", "latest", "channel", "speed", "faster", "slower", "x", "times", "netflix",
    "spotify", "youtube", "brave", "wispr", "flow", "dictate", "theme",
    *([ownlook.NAME] if ownlook else []), "dark",
    "light", "and", "then", "with", "at", "by", "all", "everything", "other", "main",
    "right", "left", "middle", "projector", "transfer", "shift", "send", "put", "bring",
    "front", "focus", "switch", "current", "that", "this", "it", "playing", "was", "i'm",
    "am", "do", "don't", "no", "yes", "not", "liked", "songs", "shuffle", "repeat", "loop",
    "random", "mix",
    # 2026-12-25: 63 more of his logged commands skip the wait, none heard worse
    "make", "primary", "control", "brain", "activate", "popcorn", "jukebox", "cinema",
    "settings"}
_closed_words: frozenset | None = None


def _closed() -> frozenset:
    global _closed_words
    if _closed_words is None:
        from .brain import CONTROL_WORDS, GENERIC
        _closed_words = frozenset(GENERIC) | frozenset(CONTROL_WORDS) | frozenset(HEDGE_WORDS)
    return _closed_words


def _hedge_words(text: str) -> list[str]:
    return [w for w in re.findall(r"[a-z0-9']+", (text or "").lower()) if w not in HEDGE_FILLER]


def local_is_enough(whisper: str, parakeet: str) -> bool:
    """Whisper's English and Parakeet heard the same words, and all of them are fixed
    command words ("pause the video", "full screen", "play Netflix"): use the local
    hearing at once, without waiting for Scribe. A name, a title, any other word, a
    disagreement, or Whisper's made-up "Thank you." -> wait for Scribe."""
    from .whisper import looks_made_up
    if not (whisper or "").strip() or looks_made_up(whisper):
        return False
    w = _hedge_words(whisper)
    return bool(w) and w == _hedge_words(parakeet) and all(x in _closed() for x in w)
