"""The line to Claude: the client, a second route, a second request when the first stalls, an end to
the wait at the stop word, and what a failure means in plain words. What is asked is jarvis.small's.

Key: the ANTHROPIC_API_KEY environment variable (set by the owner; never written into
the project). Needs the `anthropic` package. Settings: [llm] claude_model, claude_timeout.

When Claude can't be reached there is no local model to take over (design note): the box says why
(trouble) and nothing is done; the lanes on this PC keep working.
"""
from __future__ import annotations

import json
import logging
import os
import threading
import time

from . import credit, refused, spend, timing
from . import speed as speedmod
from .brain import REAL_CLOCK

log = logging.getLogger("jarvis")

DEFAULT_MODEL = "claude-haiku-5-5"

# limit: the time limit of this thread's own request (jarvis.small). hedged: a second one was sent.
_STATE = threading.local()


def _user_env_key() -> str:
    """ANTHROPIC_API_KEY from the owner's Windows user settings (set with setx), for
    when this process started before it was set."""
    try:
        import winreg
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, "Environment") as k:
            return str(winreg.QueryValueEx(k, "ANTHROPIC_API_KEY")[0] or "")
    except OSError:
        return ""


CUT_OFF = ("max_tokens", "schema_enforcement_failed", "model_context_window_exceeded")  # not a whole answer
NO_KEY_START = ("There's no Claude key yet, so only simple orders work. Add your key (in Nova: "
                "Change keys), then start Jarvis again.")
# What a refusal means, and the one next step (25 Dec 2026: a
# wrong key, no credit and no internet all read the same line).
TROUBLE = {
    "key": "Claude didn't accept your key. Put it in again (in Nova: Change keys), then start "
           "Jarvis again.",
    "credit": "Your Claude account has no credit left. Add some at platform.claude.com, under "
              "Billing.",
    "limit": "Your Claude account reached its spend limit. Raise it at platform.claude.com, "
             "under Limits.",
    "busy": "Claude got too many requests. Wait a minute, then try again.",
    "network": "This network blocks Claude. Try another Wi-Fi or your phone's hotspot.",
}
OFFLINE = "I can't reach Claude. Check your internet connection."


def trouble(err: BaseException | None) -> str | None:
    """Why Claude can't answer, in plain words; None when it is nothing he can put right."""
    while err is not None:
        why = TROUBLE.get(refused.reason(err))
        if why:
            return why
        if any(c.__name__ == "APIConnectionError" for c in type(err).__mro__):
            return OFFLINE
        err = err.__cause__
    return None


class NoKey(RuntimeError):
    """No ANTHROPIC_API_KEY in the environment or the Windows user settings."""


LEFT_S = 2.0                # a stopped call's stream may still end by itself this long (its tokens are then exact)


class _Request:
    """One request to Claude, on its own thread (ClaudeBrain._ask_on)."""

    def __init__(self):
        self.lock = threading.Lock()
        self.done = threading.Event()
        self.resp = self.err = self.stream = None
        self.left: float | None = None   # dropped: its stream may still take this long; None = wanted
        self.begun = False               # its answer has begun
        self.charged = False             # the ledger has its tokens


def _billed(err: BaseException, stream) -> bool:
    """A request that ended without token counts: did Claude still get it, so it is billed? Yes
    when its answer had opened or it timed out waiting; no for a refused or failed connection
    or an error status."""
    if stream is not None:
        return True
    import anthropic
    import httpx2
    return isinstance(err, getattr(anthropic, "APITimeoutError", ())) and \
        not isinstance(err.__cause__, httpx2.ConnectTimeout)


class ClaudeBrain:
    def __init__(self, cfg: dict, client=None, clock=None,
                 speed: dict | None = None):
        self.cfg = cfg
        # [speed] (jarvis.speed, 2026-12-02): keep-alive, off by default.
        self.speed = speedmod.settings({"speed": speed})
        self.cancel = None      # the app's stop event: no fresh try once it is set
        self.model = cfg.get("claude_model", DEFAULT_MODEL)
        # The longest Claude's call may take (median 0.96 s).
        self.timeout = float(cfg.get("claude_timeout", 8.0))
        # No first token after this: the same request once more, the first whole answer wins
        # (2026-12-25: one stalled request took 15.6 s, the next one 1.6 s). 0 = off.
        self.second_try_after = float(cfg.get("second_try_after_s", 3.0))
        self._last_usage = None      # for the estimate of a closed request with no counts
        self.client = client
        # Second route to the same Claude API (2026-12-13: the college Wi-Fi blocks
        # api.anthropic.com): a Cloudflare AI Gateway URL. Dormant while the URL is "".
        self.fallback_url = str(cfg.get("claude_fallback_url", "") or "").strip()
        self.fallback_stick_s = float(cfg.get("claude_fallback_stick_s", 1800))
        self.connect_timeout = float(cfg.get("claude_connect_timeout_s", 3.0))
        self.fallback_client = None        # built in _start_claude (tests inject one)
        self._fallback_until = 0.0         # time.monotonic() deadline of the chosen route
        self.last_route = "direct"         # which route answered the last call
        self.clock = clock or REAL_CLOCK
        self.claude_ok = client is not None  # set by start()
        self.on_ready = None                 # called with this brain once Claude works
        self._last_try = self.clock.now()    # the last Claude start / retry
        self._claude_starting = False
        self.start_error: Exception | None = None   # why the last start / retry failed
    START_WAIT_S = 12.0         # at start: how long to wait for Claude before going on

    def start(self) -> None:
        """Check Claude works. Doesn't raise: a command that can't reach it says so."""
        # Claude gets ready on its own thread: loading the anthropic package from the
        # E: hard drive took ~10 s on the first start (2026-11-17 19:56).
        claude_thread = threading.Thread(target=self._start_claude, daemon=True,
                                         name="claude-start")
        claude_thread.start()
        claude_thread.join(self.START_WAIT_S)
        if not self.claude_ok:
            log.warning("Claude isn't ready; commands will try again")

    WARM_TIMEOUT_S = 30.0       # a slow start doesn't leave Claude off all session (2026-11-17)
    DOWN_RETRY_S = 3.0          # Claude down: tries that orders ask for are at least this far apart

    def _retry_claude(self) -> None:
        """Claude down: try it again in the background, at most every DOWN_RETRY_S."""
        if self._claude_starting or self.clock.now() - self._last_try <= self.DOWN_RETRY_S:
            return
        self._last_try = self.clock.now()
        self._claude_starting = True         # before the thread runs: _wait_claude looks at it
        threading.Thread(target=self._start_claude, daemon=True, name="claude-retry").start()

    FIRST_WAIT_S, RETRY_WAIT_S = 20.0, 4.0

    def _wait_claude(self) -> bool:
        """An order given while Claude still gets ready (a slow PC's first
        start) or is tried again (the internet is back) waits for it, not lost. No call more."""
        until = time.monotonic() + (self.FIRST_WAIT_S if self.start_error is None
                                    else self.RETRY_WAIT_S)
        while self._claude_starting and time.monotonic() < until and \
                not (self.cancel is not None and self.cancel.is_set()):
            time.sleep(0.05)
        return self.claude_ok

    def start_trouble(self) -> str | None:
        """For the box after a start: why orders that need Claude won't work, else None."""
        if self.claude_ok:
            return None
        return NO_KEY_START if getattr(self, "no_key", False) else trouble(self.start_error)

    def _start_claude(self) -> None:
        self._last_try = self.clock.now()
        self._claude_starting = True
        try:
            t = time.time()
            if self.client is None:
                import anthropic
                key = os.environ.get("ANTHROPIC_API_KEY") or _user_env_key()
                if not key:
                    raise NoKey("no ANTHROPIC_API_KEY set")
                # No SDK retries: jarvis.small decides what is tried again.
                more = {}
                hc = speedmod.http_client(self.speed["keepalive_s"])   # [speed], off = None
                if hc is not None:
                    more["http_client"] = hc
                self.client = anthropic.Anthropic(api_key=key,
                                                  timeout=self._timeout(self.timeout),
                                                  max_retries=0, **more)
                if self.fallback_url and self.fallback_client is None:
                    more2 = {}
                    hc2 = speedmod.http_client(self.speed["keepalive_s"])
                    if hc2 is not None:
                        more2["http_client"] = hc2
                    self.fallback_client = anthropic.Anthropic(
                        api_key=key, base_url=self.fallback_url,
                        timeout=self._timeout(self.timeout), max_retries=0, **more2)
            self._call_timeout = self.WARM_TIMEOUT_S
            try:
                if not spend.paused("anthropic"):   # out of credit: no call (jarvis.spend)
                    self._check()
            finally:
                self._call_timeout = None
            self.claude_ok = True
            self.no_key = False
            self.start_error = None
            log.info("claude brain ready (%s, %.1f s)", self.model, time.time() - t)
            if self.on_ready is not None:
                self.on_ready(self)
        except Exception as e:
            self.claude_ok = False
            self.no_key = isinstance(e, NoKey)
            self.start_error = e
            log.exception("Claude isn't reachable")
        finally:
            self._claude_starting = False

    def _check(self) -> None:
        """Do the key and the credit work? One token back."""
        resp = self._create(model=self.model, max_tokens=1, messages=[{"role": "user", "content": "Hi"}],
                            timeout=self.WARM_TIMEOUT_S)
        self._last_usage = resp.usage
        credit.charge(resp.usage, model=self.model, purpose="brain")

    def warm(self) -> None:
        """Open the connection the next question will use, with one free request (the
        model's details), on its own thread (jarvis.realtime "prepare"). Never raises."""
        if not self.claude_ok or spend.paused("anthropic"):
            return
        client = self.fallback_client if self.fallback_client is not None and \
            time.monotonic() < self._fallback_until else self.client

        def go() -> None:
            try:
                client.models.retrieve(self.model, timeout=3.0)
            except Exception as e:
                log.debug("claude: warming the connection failed (%s)", type(e).__name__)
        threading.Thread(target=go, daemon=True, name="claude-warm").start()

    def _timeout(self, total: float):
        """The call's time limit. With a fallback route set, a short connect limit too,
        so a firewall that drops packets fails in ~3 s, not the whole limit."""
        if not self.fallback_url:
            return total
        import anthropic
        return anthropic.Timeout(total, connect=min(self.connect_timeout, total))

    _credit_empty = False

    def _create(self, **req):
        """One messages.create, and what it says about the credit."""
        try:
            resp = self._route(req)
        except Exception as e:
            if credit.out_of_credit(e):
                log.warning("claude: out of credit")
                credit.mark_empty()
                self._credit_empty = True
            raise
        if self._credit_empty:
            credit.clear_empty()          # topped up: Claude answers again
            self._credit_empty = False
        return resp

    def _route(self, req: dict):
        """messages.create on the route that works. Direct to Claude; when a fallback route is set and the
        direct one fails to connect (never an HTTP status error, never once the command
        was stopped), once through the fallback, which is then kept for
        claude_fallback_stick_s. Both fail: the fallback's error is raised."""
        if self.fallback_client is None:
            return self._create_on(self.client, req)
        if isinstance(req.get("timeout"), (int, float)):
            req["timeout"] = self._timeout(float(req["timeout"]))
        if time.monotonic() < self._fallback_until:
            resp = self._create_on(self.fallback_client, req)
            self.last_route = "fallback"
            return resp
        try:
            resp = self._create_on(self.client, req)
            self.last_route = "direct"
            return resp
        except Exception as e:
            import anthropic
            conn = getattr(anthropic, "APIConnectionError", ())
            stop = getattr(self, "cancel", None)
            if not isinstance(e, conn) or (stop is not None and stop.is_set()) \
                    or getattr(_STATE, "hedged", False):     # two requests are the most
                raise
            log.warning("claude: direct route failed (%s); trying the fallback route",
                        type(e).__name__)
        resp = self._create_on(self.fallback_client, req)
        self._fallback_until = time.monotonic() + self.fallback_stick_s
        self.last_route = "fallback"
        return resp

    def _create_on(self, client, req):
        """messages.create on one client. With [speed] keepalive_s on, a kept connection
        the server had already closed fails at once: then one fresh try (never after a
        timeout, never twice, never once the command was stopped)."""
        sp = getattr(self, "speed", None) or {}
        if not sp.get("keepalive_s"):
            return self._ask_on(client, req)
        import anthropic
        t = time.monotonic()
        try:
            return self._ask_on(client, req)
        except Exception as e:
            timeout = getattr(anthropic, "APITimeoutError", ())
            closed = getattr(anthropic, "APIConnectionError", ())
            stop = getattr(self, "cancel", None)
            if isinstance(e, timeout) or not isinstance(e, closed) \
                    or time.monotonic() - t > 1.0 or (stop is not None and stop.is_set()):
                raise
            log.info("claude: the kept connection was closed; one fresh try")
            timing.retry("connection")
            return self._ask_on(client, req)

    def _ask_on(self, client, req):
        """timing.ask on a side thread (as jarvis.agent does), so "terminate" ends the wait
        at once and so does a call its own limit can't end (2026-12-25): a stream that only
        sends keep-alive pings (48 s measured), or a name lookup that hangs with the
        internet. An answer nobody waits for any more is still counted.

        No first token after second_try_after_s: the same request once more, never a third.
        The first whole answer is returned, only that one, and the other is closed (one with no
        answer open yet: as soon as it opens, or at its own limit)."""
        limit = getattr(self, "_call_timeout", None) or getattr(_STATE, "limit", None) \
            or self.timeout
        stop = getattr(self, "cancel", None)
        if getattr(self, "_call_timeout", None) or (stop is not None and stop.is_set()):
            stop = None                  # the start-up check, or an old stop: not for this one
        after = getattr(self, "second_try_after", 0.0)
        if getattr(self, "_call_timeout", None) or getattr(_STATE, "limit", None):
            after = 0.0      # the start-up check is slow by nature; the quick retry is a second try
        elif after and getattr(self, "fallback_client", None) is not None and client is self.client:
            # A blocked network shows itself first: the fallback route is for that.
            after = max(after, self.connect_timeout + 0.5)
        _STATE.hedged = False
        marks, cmd = timing.brain_marks(), spend._command
        t0 = time.perf_counter()
        last, wake, twice = [t0], threading.Event(), threading.Event()
        asks: list[_Request] = []
        finished: list[_Request] = []    # in the order they ended

        def charge(usage, purpose: str = "brain") -> None:
            credit.charge(usage, model=self.model, purpose=purpose, command=cmd)

        def end(r: _Request, wait: float) -> None:
            if not r.done.wait(wait):    # else its thread and connection stay as long as the pings
                timing.hang_up(r.stream)

        def close(r: _Request, wait: float) -> None:
            threading.Thread(target=end, args=(r, wait), daemon=True).start()

        def drop(r: _Request, wait: float) -> None:
            """Nobody waits for this one any more; it is still paid for."""
            with r.lock:
                r.left = wait
                resp, stream = r.resp, r.stream
            if resp is not None:
                charge(resp.usage)
            elif stream is not None and not r.done.is_set():
                close(r, wait)

        def estimate() -> None:
            """A closed request with no token counts, marked: the other's (the same question),
            else the last answer's, else about 4 characters a token."""
            if not spend.enabled():
                return
            u = next((r.resp.usage for r in list(asks) if r.resp is not None), None) \
                or getattr(self, "_last_usage", None)
            if u is None:
                usage = {"input_tokens": len(json.dumps(req, default=str)) // 4}
            else:
                usage = {k: getattr(u, k, 0) for k in
                         ("input_tokens", "cache_read_input_tokens",
                          "cache_creation_input_tokens", "cache_creation")}
            charge(usage, "brain (estimate)")

        def send() -> None:
            r = _Request()
            asks.append(r)

            def on(name: str) -> None:
                if name != "asked":      # a second request never restarts the limit
                    last[0] = time.perf_counter()
                    r.begun = True
                if r.left is None:
                    marks(name)

            def opened(stream) -> None:
                with r.lock:
                    r.stream = stream
                    left = r.left
                if left is not None:     # nobody waits any more, but it is paid for: a moment to say its tokens
                    close(r, left)

            def half(usage) -> None:     # an answer that ended halfway (timing._charge_half)
                r.charged = True
                if spend.enabled():
                    charge(usage)
            on.opened, on.purpose, on.charge = opened, "brain", half

            def work() -> None:
                try:
                    resp = timing.ask(client, req, on)
                    with r.lock:
                        r.resp = resp
                        left = r.left
                    if left is not None:
                        charge(resp.usage)
                except BaseException as e:            # noqa: BLE001 - handed to the caller
                    r.err = e
                    if twice.is_set() and not r.charged and _billed(e, r.stream):
                        estimate()
                finally:
                    r.done.set()
                    finished.append(r)
                    wake.set()
            threading.Thread(target=work, daemon=True, name="claude-call").start()

        send()
        win, stopped = None, False
        try:
            while True:
                wake.wait(0.02)
                wake.clear()
                ended = list(finished)
                whole = [r for r in ended if r.resp is not None]
                win = next((r for r in whole
                            if getattr(r.resp, "stop_reason", None) not in CUT_OFF), None)
                if win is not None:
                    return win.resp
                stopped = stop is not None and stop.is_set()
                over = len(ended) == len(asks) or stopped \
                    or time.perf_counter() - last[0] > limit + 1.0      # its own limit first
                if not over and len(asks) > 1 and asks[0] in ended and not asks[1].begun:
                    # The first one's own limit ended it and the second shows nothing: the
                    # longest wait stays that of one request.
                    import anthropic
                    over = isinstance(asks[0].err, getattr(anthropic, "APITimeoutError", ()))
                if over:
                    if whole:                    # only a cut-off answer: the caller asks again
                        win = whole[0]
                        return win.resp
                    if asks[0].err is not None:
                        raise asks[0].err
                    import anthropic
                    raise anthropic.APITimeoutError(request=None)
                if after and len(asks) == 1 and not asks[0].begun \
                        and time.perf_counter() - t0 >= after:
                    log.info("claude: nothing after %.1f s; asking a second time", after)
                    _STATE.hedged = True
                    twice.set()
                    timing.retry("slow")
                    send()
        finally:
            for r in asks:
                if r is not win:
                    drop(r, LEFT_S if stopped else 0.0)


def make_brain(cfg: dict, speed: dict | None = None) -> ClaudeBrain:
    return ClaudeBrain(cfg, speed=speed)
