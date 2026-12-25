"""Claude (Haiku) as the brain instead of the local model, for comparison and, if the
owner picks it, for daily use (rule 2: paid is OK if clearly better and about Rs 300-400 a
month at most; 2026-11-17 the owner offered his Claude API credit to try).

Same prompt rules, same after-checks (brain.sanity_check), same actions: only the call
changes. Each Jarvis action is a Claude tool (strict schemas) and Claude must pick
exactly one. The long, unchanging part (rules + tools) is cached, so a command costs
about $0.0001-0.0005 on Haiku 5.5 ($0.10 / $0.50 per million tokens in / out).

Key: the ANTHROPIC_API_KEY environment variable (set by the owner; never written into
the project). Needs the `anthropic` package. Settings: [llm] backend = "claude",
claude_model, claude_timeout.

The backup brain (design note: "only when it's required, and then
it instantly shuts down"): the light local model (jarvis.brain.LocalBackup) loads only
when Claude fails, is slow (no answer after backup_warm_after_s) or is out of credit, and
unloads backup_idle_s after its last use. While Claude is out of credit (or down) it's
kept loaded and ready. Never while a GPU-heavy game runs (a design rule): then a command that
needs it is refused with one plain line. [llm] backup = "on_demand" | "always" | "off".
"""
from __future__ import annotations

import json
import logging
import os
import re
import threading
import time

from . import credit, livestate, refused, spend, timing, whichbrowser
from . import speed as speedmod
from .brain import (REAL_CLOCK, Brain, GameRunning, LocalBackup, backup_missing, gaming,
                    has_evidence, missing_parts, sanity_check, system_prompt, wrong_site)
from .tools import SPECS

log = logging.getLogger("jarvis")

# Two or more things in one request (design note: "exit full screen and play
# the second video" only exited full screen): one tool call per part, run in order.
MAX_STEPS = 3
STEPS_NOTE = ("\n\nPick one tool. Only if the request asks for two or more separate "
              "actions (e.g. \"exit full screen and play the second video\"), call one "
              "tool for each, in the order asked (at most 3).")
DEFAULT_MODEL = "claude-haiku-5-5"

# The live state being read for the command this thread decides (jarvis.livestate; rebuild
# 2026-11-27, part A). Per thread: split's parts call Claude in parallel.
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


STRICT_MAX = 20     # the API's cap on strict tools (2026-11-17: 21 got a 400)


def claude_tools() -> list[dict]:
    """Jarvis's actions as Claude tools (the same allowlist the local model gets)."""
    out, strict_left = [], STRICT_MAX
    for spec in SPECS:
        if spec.get("internal"):
            continue
        props = {}
        for key, rule in spec["parameters"].items():
            if rule.get("hidden"):
                continue                # filled in by Jarvis ("snap"), never by Claude
            p = {"type": rule["type"]}
            if "enum" in rule:
                p["enum"] = list(rule["enum"])
            props[key] = p
        # Strict (schema-guaranteed) only where there are arguments to get right: the
        # API allows at most 20 strict tools (2026-11-17: 21 got a 400).
        strict = bool(props) and strict_left > 0       # later ones: checked by validate()
        strict_left -= strict
        out.append({"name": spec["name"], "description": whichbrowser.named(spec["description"]),
                    "strict": strict,
                    "input_schema": {"type": "object", "properties": props,
                                     "required": list(spec["required"]),
                                     "additionalProperties": False}})
    return out


LONG_TOKENS = 2000          # room for the second try when an answer didn't fit in 400
CUT_OFF = ("max_tokens", "schema_enforcement_failed", "model_context_window_exceeded")  # not a whole answer
DECLINED = "Claude declined that one."


class _Reserve:
    """One command's backup answer: asked at most once, by the head start (Claude slow)
    or by the command itself (Claude failed)."""

    def __init__(self):
        self.lock = threading.Lock()
        self.finished = threading.Event()   # Claude answered or failed
        self.claude_ok = False
        self.claimed = False
        self.done = threading.Event()       # the backup's answer (or error) is in
        self.result = None
        self.error: Exception | None = None

    def claude_finished(self, ok: bool) -> None:
        with self.lock:
            self.claude_ok = ok
            self.finished.set()

    def claim(self) -> bool:
        with self.lock:
            if self.claimed:
                return False
            self.claimed = True
            return True


GAME_PAUSED = ("Claude is out of credit, and a game is running, so I won't use the backup "
               "brain. Top up, then say 'resume Claude'.")
GAME_DOWN = "Claude isn't answering, and a game is running, so I won't use the backup brain."
NOT_SURE = ("Claude isn't answering and I'm not sure what you meant, so I did nothing. Say it "
            "again with the name.")
# No key at all and no local backup that starts (2026-12-02: a first run without the key
# showed only "Something went wrong" for every command that needs the AI).
NO_KEY = ("There's no Claude key yet, so I can't work that out. Add your key (in Nova: Change "
          "keys), then start Jarvis again.")
NO_KEY_START = ("There's no Claude key yet, so only simple orders work. Add your key (in Nova: "
                "Change keys), then start Jarvis again.")
# What a refusal means for someone with no backup brain, and the one next step (25 Dec 2026: a
# wrong key, no credit and no internet all read "Claude and the backup brain both failed").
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


class ClaudeBrain(Brain):
    """Brain with the model call sent to Claude. decide() (refusal retry etc.) is shared."""

    def __init__(self, cfg: dict, client=None, clock=None, make_local=None,
                 speed: dict | None = None):
        super().__init__(cfg)
        # [speed] (jarvis.speed, 2026-12-02): keep-alive, off by default.
        self.speed = speedmod.settings({"speed": speed})
        self.cancel = None      # the app's stop event: no fresh try once it is set
        self._make_local = make_local        # tests: a fake llama-server
        self.model = cfg.get("claude_model", DEFAULT_MODEL)
        # The tools travel as real tools, so the prompt doesn't list them again.
        self.system = system_prompt(cfg)
        self.tools = claude_tools()
        # The longest Claude's call may take (median 0.96 s). Longer than the point where
        # the backup is warmed (backup_warm_after_s): on 2026-12-04 the call was cut the same
        # second the backup began to load, so an answer due at 4.5 s was thrown away.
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
        # The local model as the backup: a LocalBackup (loaded only when needed), or any
        # object with decide() (tests).
        self.backup = None
        mode = str(cfg.get("backup", "on_demand")).strip().lower()
        if mode not in ("on_demand", "always", "off"):
            log.warning("[llm] backup = %r isn't on_demand / always / off; using on_demand",
                        mode)
            mode = "on_demand"
        if not cfg.get("claude_backup_local", True):
            mode = "off"
        self.backup_mode = mode
        # Claude hasn't answered after this: get the backup's answer ready in case Claude
        # ends up too slow. "always": at once. 4 s (design note, was 2 s:
        # Claude with thinking took 2.1-3.3 s on 3 of 4 commands, and the backup loaded
        # ~2 GB each time).
        self.warm_after = 0.0 if mode == "always" else float(
            cfg.get("backup_warm_after_s", 4.0))
        self.on_loading = None       # (why) -> None: a command waits for the backup to load
        self.last_backup: dict | None = None   # this command's backup facts (command log)
        self.claude_ok = client is not None  # set by start()
        self.last_source = "claude"          # which model gave the last answer
        self.on_ready = None                 # called with this brain once Claude works
        self.force = True            # tool_choice "any"; dropped if the model refuses it
        # A little thinking got Hindi titles right more often and wasn't slower
        # (2026-11-17: 8/12 vs 6/12, median 0.99 s vs 1.46 s).
        self.thinking = {"type": cfg.get("claude_thinking", "adaptive")}
        self.effort = cfg.get("claude_effort", "low")
        # The fixed prompt (tools + system) stays in Claude's cache this long: "1h" or
        # "5m" (2026-11-20: commands 5-60 min apart kept re-storing the 5-minute copy).
        ttl = str(cfg.get("claude_cache_ttl", "1h")).strip().lower()
        self.cache_ttl = ttl if ttl in ("1h", "5m") else "1h"
        self.usage = {"calls": 0, "in": 0, "cached": 0, "written": 0, "out": 0}
        self._last_try = self.clock.now()    # the last Claude start / retry
        self._claude_starting = False
        self.start_error: Exception | None = None   # why the last start / retry failed
        # The open Brave tabs and windows, with ids, in each request (jarvis.livestate).
        # Only for the real client: tests that pass a fake one never read real windows
        # (they switch it on with a fake livestate world).
        self.live_state = bool(cfg.get("live_state", True)) and client is None

    @property
    def backup_loader(self) -> LocalBackup | None:
        """The on-demand backup (the idle replay shares it), or None."""
        return self.backup if isinstance(self.backup, LocalBackup) else None

    START_WAIT_S = 12.0         # at start: how long to wait for Claude before loading the backup

    def start(self) -> None:
        """Check Claude works. The backup brain loads now only if it's needed now
        (Claude unreachable, out of credit, or backup = "always"); otherwise nothing local
        runs until a command needs it (design note). Doesn't raise: a command that
        can't get a brain says so."""
        if self.backup_mode != "off" and self.backup is None and self._make_local is None:
            gone = backup_missing(self.cfg)
            if gone:
                # Not installed (a friend who left the backup brain out): the same as backup = "off", said once.
                log.info("backup brain: %s isn't on this PC, so the backup is off (see the Suite, Add the backup "
                         "brain)", gone)
                self.backup_mode = "off"
        if self.backup_mode != "off" and self.backup is None:
            idle = None if self.backup_mode == "always" else float(
                self.cfg.get("backup_idle_s", 2.5))
            self.backup = LocalBackup(self.cfg, idle_s=idle, clock=self.clock,
                                      make=self._make_local, want_ready=self._want_ready)
        # Claude gets ready on its own thread: loading the anthropic package from the
        # E: hard drive took ~10 s on the first start (2026-11-17 19:56).
        claude_thread = threading.Thread(target=self._start_claude, daemon=True,
                                         name="claude-start")
        claude_thread.start()
        claude_thread.join(self.START_WAIT_S)
        backup = self.backup_loader
        if backup is not None:
            why = self._want_ready()
            if why:
                try:
                    backup.keep_ready(why)
                except GameRunning as g:
                    log.info("backup brain not loaded at start: %s", g)
                except Exception:
                    log.exception("the backup brain didn't load (%s)", why)
            backup.start_watch()
        if not self.claude_ok and not (self.backup is not None and
                                       getattr(self.backup, "loaded", True)):
            log.warning("neither Claude nor the backup brain is ready; commands will try "
                        "again")

    WARM_TIMEOUT_S = 30.0       # the first call after a change of actions can take ~8 s
    DOWN_RETRY_S = 3.0          # Claude down: tries that orders ask for are at least this far apart
    WATCH_RETRY_S = 30.0        # ...and tries the backup's watch asks for, once a second, this far

    def _want_ready(self) -> str | None:
        """Why the backup should stay loaded and ready right now, or None (on demand)."""
        if self.backup_mode == "always":
            return "always"
        if spend.paused("anthropic"):
            return "paused"
        if not self.claude_ok:
            self._retry_claude(self.WATCH_RETRY_S)
            return "claude down"
        return None

    def _retry_claude(self, gap: float | None = None) -> None:
        """Claude down: try it again in the background, at most every `gap` (DOWN_RETRY_S).
        Each order asks for this, and with a backup brain so does its watch (_want_ready)."""
        if self._claude_starting or self.clock.now() - self._last_try <= (gap or self.DOWN_RETRY_S):
            return
        self._last_try = self.clock.now()
        self._claude_starting = True         # before the thread runs: _wait_claude looks at it
        threading.Thread(target=self._start_claude, daemon=True, name="claude-retry").start()

    FIRST_WAIT_S, RETRY_WAIT_S = 20.0, 4.0

    def _wait_claude(self) -> bool:
        """No backup brain: an order given while Claude still gets ready (a slow PC's first
        start) or is tried again (the internet is back) waits for it, not lost. No call more."""
        until = time.monotonic() + (self.FIRST_WAIT_S if self.start_error is None
                                    else self.RETRY_WAIT_S)
        while self._claude_starting and time.monotonic() < until and \
                not (self.cancel is not None and self.cancel.is_set()):
            time.sleep(0.05)
        return self.claude_ok

    def start_trouble(self) -> str | None:
        """For the box after a start: why orders that need Claude won't work. None when they
        will, or when the backup brain answers them."""
        if self.claude_ok or self.backup is not None:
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
                # No SDK retries: a slow or failed call goes to the local model instead.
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
            # Checks the key and fills the prompt cache. Slow the first time after the
            # action list changes (Anthropic prepares the strict schemas): a long limit,
            # so one slow start doesn't leave Claude off all session (2026-11-17).
            self._call_timeout = self.WARM_TIMEOUT_S
            try:
                if not spend.paused("anthropic"):   # out of credit: no call (jarvis.spend)
                    Brain.decide(self, "pause", None)
            finally:
                self._call_timeout = None
            self.claude_ok = True
            self.no_key = False
            self.start_error = None
            log.info("claude brain ready (%s, %.1f s)", self.model, time.time() - t)
            if getattr(self, "live_state", False):
                livestate.warm()             # on this side thread: the start doesn't wait
            if self.on_ready is not None:
                self.on_ready(self)
        except Exception as e:
            self.claude_ok = False
            self.no_key = isinstance(e, NoKey)
            self.start_error = e
            if credit.out_of_credit(e):
                credit.mark_empty()
                self._credit_empty = True
            log.exception("Claude isn't reachable; using the local model only")
        finally:
            self._claude_starting = False

    def stop(self) -> None:
        """Jarvis is shutting down: the backup's llama-server goes at once."""
        b = self.backup
        if b is None:
            return
        close = getattr(b, "close", None) or getattr(b, "stop", None)
        if close is not None:
            close()

    QUICK_RETRY_LIMIT_S = 3.0   # time limit of the one quick retry's call (_ask_claude)
    LOCAL_WAIT_S = 30.0         # Claude failed: longest wait for the backup's answer

    def decide(self, text: str, memory, context: str | None = None,
               alt: str | None = None, answering: bool = False,
               hindi: str | None = None, last: dict | None = None,
               sure: bool | None = None) -> tuple[str, dict]:
        """Claude's choice. The backup answers when Claude fails or is out of credit, and
        gets ready if Claude is slow (backup_warm_after_s), so a network problem never
        stalls a command; when Claude answers in time the backup isn't asked. sure: see
        Brain.decide (the after-checks trust a plain request after a sure wake)."""
        kw = dict(context=context, alt=alt, answering=answering, hindi=hindi, last=last)
        if sure is not None:
            kw["sure"] = bool(sure)
        note = {"loads": getattr(self.backup_loader, "loads", 0)}
        try:
            out = self._decide(text, memory, kw, note)
            return self._named(out, text, kw, note) if self.last_source == "local" else out
        finally:
            _STATE.pending = None
            self.last_backup = self._backup_facts(note)

    def prepare(self, text: str, memory, **kw) -> tuple[tuple[str, dict], float]:
        """Claude's choice for words that may still change (jarvis.early), and what it
        cost: decide() without the backup brain, which must never load for a guess.
        Raises when Claude can't answer; the caller then asks the normal way."""
        if not self.claude_ok or spend.paused("anthropic"):
            raise RuntimeError("Claude isn't ready")
        _STATE.usd = 0.0
        self._begin_state()
        try:
            return Brain.decide(self, text, memory, **kw), _STATE.usd
        finally:
            _STATE.pending = _STATE.usd = None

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

    LOOK_BUDGET_S = 0.4         # read ahead: nobody waits yet, so slow tabs get in too
    LOOK_MAX_AGE_S = 1.5        # older than this: read again
    looked = None               # (time.monotonic(), Pending) for the next question only

    def look(self):
        """Start reading what's open before the question is known (app.prefetch_state)."""
        if not getattr(self, "live_state", False):
            return None
        try:
            return time.monotonic(), livestate.begin(budget_s=self.LOOK_BUDGET_S)
        except Exception:
            log.debug("couldn't start the live state read", exc_info=True)
            return None

    def _begin_state(self) -> None:
        """Start reading what's open (jarvis.livestate) for this command, on its own
        thread, while the prompt is built; _ask_model waits for it (<= its budget)."""
        _STATE.pending = None
        looked, self.looked = self.looked, None
        if not getattr(self, "live_state", False):
            return
        if looked is not None and time.monotonic() - looked[0] <= self.LOOK_MAX_AGE_S:
            _STATE.pending = looked[1]
            return
        try:
            _STATE.pending = livestate.begin()
        except Exception:
            log.debug("couldn't start the live state read", exc_info=True)

    def _state_block(self) -> tuple[livestate.Snapshot | None, str]:
        """(the snapshot shown to Claude for this command, its text) or (None, "")."""
        pending = getattr(_STATE, "pending", None)
        if pending is None:
            return None, ""
        try:
            snap = pending.get()
            if snap is None:
                return None, ""
            snap.keep()                  # its ids resolve for this command's actions
            return snap, snap.text()
        except Exception:
            log.debug("couldn't use the live state", exc_info=True)
            return None, ""

    def _ask_claude(self, text: str, memory, kw: dict) -> tuple[str, dict]:
        """Claude's choice. No connection or no answer in time, and no backup brain to ask (a
        game runs, rule 31, or there is none): one quick retry (18 Dec 2026: "Pause." was
        lost to one timeout during a game). The app then tries its local lanes
        (jarvis.offline) and else says so in the box."""
        _STATE.hedged = False
        try:
            return Brain.decide(self, text, memory, **kw)
        except Exception as e:
            import anthropic
            stop = getattr(self, "cancel", None)
            if not isinstance(e, getattr(anthropic, "APIConnectionError", ())) or \
                    (stop is not None and stop.is_set()) or _STATE.hedged or \
                    not (self.backup is None or self._game()):
                raise
            log.info("claude: %s and no backup brain to ask; one quick retry",
                     type(e).__name__)
            timing.retry("connection")
        _STATE.limit = min(self.QUICK_RETRY_LIMIT_S, self.timeout)
        try:
            return Brain.decide(self, text, memory, **kw)
        finally:
            _STATE.limit = None

    def _decide(self, text: str, memory, kw: dict, note: dict) -> tuple[str, dict]:
        b = self.backup
        if b is not None and spend.paused("anthropic"):
            # Out of credit (jarvis.spend): the free local model until "resume Claude".
            return self._local("paused", text, memory, kw, note)
        if not self.claude_ok:
            # Before the backup check (2026-12-25): with no backup nothing else ever tried
            # Claude again, so a start without internet left it off until a restart.
            self._retry_claude()
            if b is not None:
                return self._local("claude down", text, memory, kw, note)
            if not self._wait_claude():
                if getattr(self, "no_key", False):
                    self.last_source = "none"
                    return "answer", {"text": NO_KEY}
                raise RuntimeError("Claude isn't ready and there's no local model") \
                    from self.start_error
        reserve = _Reserve()
        if b is not None and not self._game():
            threading.Thread(target=self._head_start, args=(reserve, text, memory, kw),
                             daemon=True, name="backup-head-start").start()
        self._begin_state()
        try:
            out = self._ask_claude(text, memory, kw)
        except Exception as e:
            stop = getattr(self, "cancel", None)
            if stop is not None and stop.is_set():      # "terminate": nothing more is asked
                reserve.claude_finished(ok=True)
                self.last_source = "claude"
                return "ignore", {}
            reserve.claude_finished(ok=False)
            if credit.out_of_credit(e):
                log.warning("claude: out of credit")
                credit.mark_empty()
                self._credit_empty = True
            if b is None:
                raise
            # With the traceback the first time each kind happens, so a bug in Jarvis's
            # own code (a TypeError...) isn't hidden behind the local answer (stress test
            # 2026-11-18); a timeout every few minutes stays one line.
            kinds = self.__dict__.setdefault("_failed_kinds", set())
            kind = e.__class__.__name__
            log.warning("claude failed (%s: %s); using the local model's answer", kind,
                        str(e)[:200], exc_info=kind not in kinds)
            kinds.add(kind)
            why = "paused" if spend.paused("anthropic") else "error"
            if reserve.claim():              # the head start hadn't begun: ask it now
                return self._local(why, text, memory, kw, note)
            until = time.monotonic() + self.LOCAL_WAIT_S
            while not reserve.done.wait(0.05) and time.monotonic() < until:
                if stop is not None and stop.is_set():
                    return "ignore", {}
            if reserve.result is not None:
                self.last_source = "local"
                return reserve.result
            if isinstance(reserve.error, GameRunning):
                note["game"] = reserve.error.game
                return self._game_answer(why, reserve.error.game)
            if reserve.error is not None:
                raise reserve.error
            raise
        reserve.claude_finished(ok=True)
        self.last_source = "claude"
        if getattr(self, "_credit_empty", False):
            credit.clear_empty()          # topped up: Claude answers again
            self._credit_empty = False
        return out

    def _named(self, out: tuple[str, dict], text: str, kw: dict, note: dict) \
            -> tuple[str, dict]:
        """The backup's action only when his words name what it acts on (2026-12-25: "shift
        everything to third monitor" moved Brave; in his log this check stops 8 of its 28
        decisions, all 8 wrong). Not for Claude: there it would stop mostly right ones. A
        plain player control ("that's it, pause") needs no app name: it's the one playing."""
        from . import habits, selflearn
        tool, args = out
        if tool in ("answer", "ask", "ignore"):
            return out
        said = [h for h in (text, kw.get("alt"), kw.get("hindi")) if h]
        if kw.get("answering"):
            said.append(kw.get("context") or "")     # "the second one": the question names it
        if selflearn.grounded(tool, args, said):
            return out
        if tool in ("media", "app_control") and not habits._player_named(said) and \
                has_evidence(tool, " ".join(said), None, args):
            return out
        log.info("backup brain: %r names nothing for %s %s: not done", text, tool, args)
        note["unsure"] = [tool, args]
        self.last_source = "none"
        return "answer", {"text": NOT_SURE}

    def _game(self) -> str | None:
        """The game that rules out the backup brain (a design rule), for the real backup only."""
        return gaming() if self.backup_loader is not None else None

    def _head_start(self, reserve: _Reserve, text: str, memory, kw: dict) -> None:
        """Claude hasn't answered after backup_warm_after_s: get the backup's answer
        ready (loading it if needed) in case Claude ends up too slow or fails. If Claude
        answers first the backup isn't asked; a load already started finishes and the
        backup unloads on its own timer."""
        if self.warm_after > 0 and self.clock.wait(reserve.finished, self.warm_after):
            return
        b = self.backup
        loader = self.backup_loader
        why = "slow" if self.warm_after > 0 else "always"
        with reserve.lock:
            # Under the reserve's lock: Claude's answer can't reach the box before the
            # "Loading backup brain" line does (it would cover the answer).
            if reserve.finished.is_set() or reserve.claimed or self._game():
                return
            reserve.claimed = True
            if loader is not None and not loader.loaded:
                log.info("claude: no answer after %.1f s; loading the backup brain",
                         self.warm_after)
                self._show_loading(why)
        try:
            if loader is not None:
                loader.ensure(why)
                if reserve.claude_ok:
                    return                    # Claude answered while it loaded: not asked
                reserve.result = loader.decide(text, memory, why=why, **kw)
            else:
                reserve.result = b.decide(text, memory, **kw)
        except Exception as e:
            reserve.error = e
            if not isinstance(e, GameRunning):
                # Never silent (2026-11-18: a backup that failed every request in its
                # thread went unnoticed).
                log.warning("backup brain failed while Claude was slow: %s", e,
                            exc_info=True)
        finally:
            reserve.done.set()

    def _local(self, why: str, text: str, memory, kw: dict, note: dict) -> tuple[str, dict]:
        """The backup's answer for this command (loading it first if needed)."""
        loader = self.backup_loader
        if loader is None:
            out = self.backup.decide(text, memory, **kw)
            self.last_source = "local"
            return out
        game = gaming()
        if game:
            note["game"] = game
            return self._game_answer(why, game)
        if not loader.loaded:
            self._show_loading(why)
        try:
            out = loader.decide(text, memory, why=why, **kw)
        except GameRunning as g:
            note["game"] = g.game
            return self._game_answer(why, g.game)
        except Exception:
            if not getattr(self, "no_key", False):
                raise
            log.exception("the backup brain didn't answer, and there's no Claude key")
            self.last_source = "none"
            return "answer", {"text": NO_KEY}
        self.last_source = "local"
        return out

    def _show_loading(self, why: str) -> None:
        """The box says the backup brain is loading (design note: "make sure it
        has some sort of feedback")."""
        log.info("backup brain: a command waits for it to load (%s)", why)
        if self.on_loading is not None:
            try:
                self.on_loading(why)
            except Exception:
                log.debug("couldn't show the backup loading", exc_info=True)

    def _game_answer(self, why: str, game: str) -> tuple[str, dict]:
        """Rule 31 (design note, a hard rule): no backup brain while a game
        runs. The command doesn't run; one plain line says why."""
        self.last_source = "none"
        log.info("backup brain needed (%s) but %s is running: not using it", why, game)
        return "answer", {"text": GAME_PAUSED if why == "paused" else GAME_DOWN}

    def _backup_facts(self, note: dict) -> dict | None:
        """For the command log: did this command load the backup, why, how long it took."""
        loader = self.backup_loader
        if loader is None:
            return None
        out = {"backup_loaded": False, "backup_load_ms": None}
        last = loader.last_load
        if loader.loads > note.get("loads", 0) and last:
            out.update(backup_loaded=True, backup_load_ms=last.get("ms"),
                       backup_why=last.get("why"))
        if note.get("game"):
            out["backup_skipped"] = f"game: {note['game']}"
        if note.get("unsure"):
            out["backup_unsure"] = note["unsure"]
        return out

    def cost_usd(self) -> float:
        """What the calls so far cost, at jarvis.spend's prices for this model (brain
        prompts stay far under the long-prompt rate)."""
        _, p = spend.claude_price(self.model)
        u = self.usage
        write = p.get("cache_write_1h", p["cache_write"]) \
            if getattr(self, "cache_ttl", "5m") == "1h" else p["cache_write"]
        return (u["in"] * p["in"] + u["cached"] * p["cache_read"]
                + u["written"] * write + u["out"] * p["out"]) / 1e6

    def _cache_control(self) -> dict:
        """The marker on the fixed prompt: Claude's default 5 minutes, or 1 hour."""
        ttl = getattr(self, "cache_ttl", "1h")
        return {"type": "ephemeral"} if ttl == "5m" else {"type": "ephemeral", "ttl": "1h"}

    def _timeout(self, total: float):
        """The call's time limit. With a fallback route set, a short connect limit too,
        so a firewall that drops packets fails in ~3 s, not the whole limit."""
        if not self.fallback_url:
            return total
        import anthropic
        return anthropic.Timeout(total, connect=min(self.connect_timeout, total))

    def _create(self, **req):
        """One messages.create. Direct to Claude; when a fallback route is set and the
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

    def _count(self, u) -> None:
        """One call's tokens: this session's totals, the credit count, the spend ledger."""
        self._last_usage = u
        self.usage["calls"] += 1
        self.usage["in"] += u.input_tokens or 0
        self.usage["cached"] += getattr(u, "cache_read_input_tokens", 0) or 0
        self.usage["written"] += getattr(u, "cache_creation_input_tokens", 0) or 0
        self.usage["out"] += u.output_tokens or 0
        credit.charge(u, model=self.model, purpose="brain")
        if getattr(_STATE, "usd", None) is not None:      # an early question (prepare)
            _STATE.usd += spend.claude_cost(spend.claude_units(u), self.model)

    def _ask_model(self, prompt: str, text: str, context: str | None = None,
                   alt: str | None = None, answering: bool = False,
                   **more) -> tuple[str, dict]:
        import anthropic
        t0 = time.time()
        # What's open, with ids (per request, after the cached system prompt and tools,
        # so the cache keeps working).
        snap, state = self._state_block()
        if state:
            prompt = f"{prompt}\n\n{state}"
        req = dict(
            model=self.model, max_tokens=400,
            system=[{"type": "text", "text": self.system,
                     "cache_control": self._cache_control()}],
            tools=self.tools,
            thinking=self.thinking,
            output_config={"effort": self.effort},
            messages=[{"role": "user", "content": prompt + STEPS_NOTE}])
        try:
            short = getattr(self, "_call_timeout", None) or getattr(_STATE, "limit", None)
            if short:
                req["timeout"] = short
            resp = self._create(
                tool_choice={"type": "any"} if self.force else {"type": "auto"}, **req)
        except anthropic.BadRequestError as e:
            if not self.force or "tool_choice" not in str(e):
                raise
            log.info("claude: forced tool choice not supported; using auto")
            self.force = False
            resp = self._create(tool_choice={"type": "auto"}, **req)
        self._count(resp.usage)
        stop = getattr(resp, "stop_reason", None)
        if stop == "max_tokens":
            # A long email or question didn't fit: the half-written call never runs (it
            # drafted an email cut mid-sentence). Once more with room (2026-12-21).
            log.info("claude: the answer was cut off at %d tokens; once more with %d",
                     req["max_tokens"], LONG_TOKENS)
            req["max_tokens"] = LONG_TOKENS
            resp = self._create(
                tool_choice={"type": "any"} if self.force else {"type": "auto"}, **req)
            self._count(resp.usage)
            stop = getattr(resp, "stop_reason", None)
        if stop in CUT_OFF:
            raise RuntimeError(f"Claude's answer ended early ({stop})")
        calls = [b for b in resp.content if b.type == "tool_use"]
        if stop == "refusal":
            log.info("claude: declined %r", text[:80])
            return "answer", {"text": DECLINED}
        if not calls:
            said = " ".join(b.text for b in resp.content if b.type == "text").strip()
            log.info("claude %.0f ms: no tool (%s): %r", (time.time() - t0) * 1000,
                     resp.stop_reason, said[:120])
            data = {"tool": "answer", "args": {"text": said}} if said else \
                {"tool": "ignore", "args": {}}
            calls_data = [data]
        else:
            calls_data = [{"tool": c.name, "args": dict(c.input or {})} for c in calls]
        for data in calls_data:
            log.info("claude %.0f ms: %s", (time.time() - t0) * 1000,
                     json.dumps(data, ensure_ascii=False))
            if snap is not None and data["tool"] in livestate.ID_TOOLS:
                # The ids Claude chose resolve against the snapshot it was shown, only.
                data["args"] = dict(data.get("args") or {}, snap=snap.id)
        return combine_steps(text, calls_data, context, alt, answering, **more)


def _one_request(text: str, second: str | None) -> bool:
    """Neither hearing joins two requests ("and", "then", "also", "phir", "aur")."""
    joined = f"{text} {second or ''}".lower()
    return not re.search(r"\b(and|then|also|phir|aur|plus|after that)\b|,", joined)


def combine_steps(text: str, calls_data: list[dict], context: str | None, alt: str | None,
                  answering: bool, **more) -> tuple[str, dict]:
    """Claude's tool calls -> one action or ("steps", ...). Every part gets the same
    after-checks as a single action (multi: no whole-sentence rewrites, 2026-11-18:
    "Close full screen and play the next one" became one YouTube search for "close").
    The same tool twice with no "and" / "then" in either hearing is one request heard
    twice: the first only (it once played two videos, one per hearing). A question
    comes last, after the actions before it (owner's 21:20 default); a 4th action is
    said, not dropped silently."""
    if len(calls_data) > 1 and _one_request(text, more.get("second")):
        seen, kept = set(), []
        for d in calls_data:
            if d["tool"] not in seen:
                seen.add(d["tool"])
                kept.append(d)
        if len(kept) < len(calls_data):
            log.info("claude: same action per hearing, keeping the first")
        calls_data = kept
    extra_note = None
    if len(calls_data) > MAX_STEPS:
        log.info("claude: %d actions, doing the first %d", len(calls_data), MAX_STEPS)
        extra_note = {"tool": "answer", "args": {"text": f"I did the first {MAX_STEPS}. "
                                                         "Ask me for the rest again."}}
        calls_data = calls_data[:MAX_STEPS]
    multi = len(calls_data) > 1
    steps = []
    for data in calls_data:
        step = sanity_check(text, data["tool"], dict(data.get("args", {})), context,
                            alt=alt, answering=answering, multi=multi, **more)
        if step[0] != "ignore" and step not in steps:
            steps.append(step)
    if any(t == "jarvis_shutdown" for t, _ in steps):
        return "jarvis_shutdown", {}
    # The screen / full screen his words name that Claude's actions left out (owner
    # 2026-11-22: "it almost always doesn't do the second part").
    # The site first, so a move / full screen added after it goes to the right app.
    steps = wrong_site(text, steps, more.get("second"))
    steps = missing_parts(text, steps, context, more.get("second"))
    acts = [s for s in steps if s[0] not in ("ask", "answer")]
    asks = [s for s in steps if s[0] == "ask"]
    answers = [s for s in steps if s[0] == "answer"]
    if not acts:
        return asks[0] if asks else answers[0] if answers else ("ignore", {})
    if extra_note is not None and not asks:
        answers.append((extra_note["tool"], extra_note["args"]))
    ordered = acts + answers + asks[:1]          # the question last: it waits for him
    if len(ordered) == 1:
        return ordered[0]
    return "steps", {"steps": [{"tool": t, "args": a} for t, a in ordered]}


def make_brain(cfg: dict, speed: dict | None = None) -> Brain:
    """The configured brain: "local" (llama-server, default) or "claude"."""
    if cfg.get("backend", "local") == "claude":
        return ClaudeBrain(cfg, speed=speed)
    return Brain(cfg)
