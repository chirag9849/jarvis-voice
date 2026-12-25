"""When each part of a command happened, and whether it worked (design note: "measure
last word to first action end to end on my PC ... Verify outcomes and don't count failed tasks
as done"). It only watches: no decision anywhere reads it.

One record per voice command in data/timing.jsonl: milliseconds after "Hey Jarvis" on one
clock (time.monotonic), the route's name, the tool's name and an outcome code. Never his
words, a title, an app, a page, a tool's arguments or audio. The file stays on this PC;
scripts/speed_report.py turns it into tables.

The marks (ms after `wake`; a missing one didn't happen or can't be known):
  box           the box is first drawn          box_action   it first shows the action
  speech        the voice detector hears him
  last_word     the end of the last voiced sound, worked out from the kept audio afterwards
  speech_end    the same as the voice detector saw it (quiet, minus its min_silence)
  end           silence declared: Jarvis decides he has finished
  commit        Scribe was asked for its final text before that (jarvis.realtime "commit")
  partial / scribe_partial         first live text, local / Scribe
  words_local / words_scribe       first live text with the final words that never changed after
  choice_local / choice_scribe     first live text for which the local lanes already choose
                                   what they choose for the final words
  local         Whisper's text is ready         scribe       Scribe's final text arrived
  heard         the text is settled, the wake and voice checks included
  lanes / lanes_done   the local lanes start / none of them took it
  asked / token / tool / answered   Claude: request sent, first token, first complete tool
                call, answer complete (token and tool need [timing] first_token). Control mode
                has asked and tool only; asked lies before heard when it was asked ahead
  decided       the action is chosen (any lane)
  usable        that action passed the plan's validation and every check: it may run
  dispatch      the action's code starts
  effect        FIRST ACTION: the first thing really sent to Windows or an app
  done          the action returned             closed       the box may go
  stop          "terminate" or a second "Hey Jarvis" during it
  accepted / started   control mode only (its rows have `control` 1; `wake` is then the start
                of his words when he said no "Hey Jarvis"): the words were taken as a
                command / its turn came. Between the two it waited for the one before it.
  end_all       the command is over
`result`: yes (the outcome was seen), no (it failed), unchecked (it returned, nobody looked:
never a success), stopped, replaced, ignored, answered, asked.
Also: context_wait (ms waited for the open tabs), asks (Claude calls), retries (every extra
model call by reason), misread_local / misread_scribe (live texts for which the local lanes
chose something else than for the final words), steps (the screen agent, one row per model
call, same clock).
"""
from __future__ import annotations

import contextlib
import json
import logging
import re
import threading
import time
from pathlib import Path

log = logging.getLogger("jarvis")

VERSION = 2
DEFAULTS = {
    "enabled": True,
    "first_token": True,     # stream Claude's answer so the first token has a time
}
ENDS = ("done", "failed", "ignored", "answered", "asked", "not confirmed", "stopped",
        "shut down", "error", "no model", "unclear", "gave up", "paused")

_on = False
_cfg: dict = dict(DEFAULTS)
_path: Path | None = None
_sink = None                       # the replay takes its records itself
_guard: str | None = None          # the replay: nothing may be sent, and why
_write_lock = threading.Lock()
_mine = threading.local()
_latest: "Times | None" = None     # the listen that began last: the box's marks
_current: "Times | None" = None    # the command being carried out


def enable(cfg: dict | None = None, path=None, sink=None) -> None:
    """Real starts only (app._startup); tests give their own path. sink(row): instead of
    the file (scripts/replay_speed.py)."""
    global _on, _cfg, _path, _sink
    _sink = sink
    _cfg = dict(DEFAULTS, **(cfg or {}))
    if path is None:
        from .config import DATA_DIR
        path = DATA_DIR / "timing.jsonl"
    _path, _on = Path(path), bool(_cfg["enabled"])


def disable() -> None:
    global _on, _latest, _current, _sink, _guard
    _on, _latest, _current, _sink, _guard = False, None, None, None, None


def enabled() -> bool:
    return _on


class Times:
    def __init__(self, follow: bool = False, again: bool = False, clock=time.monotonic):
        self.clock = clock
        self.at: dict[str, float] = {"wake": clock()}
        self.follow, self.again = follow, again
        self.path = "before"                     # or "after": which way this command took
        self.parts: list[str] = []               # and the parts of it (jarvis.realtime)
        self.facts: dict = {}
        self.retries: dict[str, int] = {}
        self.steps: list[dict] = []
        self.verdicts: list[bool | None] = []    # per action that returned: seen, or None
        self._seen: bool | None = None
        self._later: bool | None = None          # a check that ends after the command
        self._row: dict | None = None
        self._live: dict[str, list[tuple[float, str]]] = {"local": [], "scribe": []}
        self._audio = None                       # (samples, rate) until the record is made
        self._final = ""
        self.id: str | None = None

    def mark(self, name: str, last: bool = False, at: float | None = None) -> None:
        """last: keep the latest time (the end of several steps), else the first."""
        if last or name not in self.at:
            self.at[name] = self.clock() if at is None else at

    def add(self, name: str, n: float) -> None:
        self.facts[name] = self.facts.get(name, 0) + n

    def taken(self, other: "Times") -> None:
        """An answer asked for early (jarvis.early) is this command's: its marks count."""
        for k in ("asked", "token", "tool", "answered"):
            if k in other.at:
                self.mark(k, at=other.at[k])
        for k, n in other.retries.items():
            self.retries[k] = self.retries.get(k, 0) + n
        self.add("asks", other.facts.get("asks", 0))

    def step(self) -> dict:
        self.steps.append({})
        return self.steps[-1]

    # ---- what was heard, and when (texts stay in memory until the record is made) -----

    def live(self, text: str) -> None:
        """The local recogniser's live text changed."""
        self.mark("partial")
        self._live["local"].append((self.clock(), text))

    def hearing(self, final: str, audio=None, rate: int = 16000, call=None,
                cid: str | None = None) -> None:
        """The settled text, the command's audio (it ends at `end`) and Scribe's call."""
        self._final, self.id = final or "", cid
        self._audio = None if audio is None else (audio, rate)
        if call is not None:
            self._live["scribe"] = [x for x in list(getattr(call, "partials", None) or [])]
            ms = getattr(call, "ms", None)
            if ms is not None and "end" in self.at:
                # Counted from its commit, so right even for a late answer.
                asked = min(getattr(call, "asked_at", None) or self.at["end"], self.at["end"])
                if asked < self.at["end"]:
                    self.mark("commit", at=asked)
                self.mark("scribe", at=asked + ms / 1000)

    def work_out(self, choose=None) -> None:
        """After the command: the end of his last word, and the first right live text.
        choose(text) -> what the local lanes make of it, or None (it runs nothing)."""
        if self._audio is not None and "end" in self.at:
            audio, rate = self._audio
            t = last_voiced(audio, rate)
            if t is not None:
                self.mark("last_word", at=self.at["end"] - (len(audio) / rate - t))
        want_words = words(self._final)
        want = choose(self._final) if choose and self._final else None
        for engine, seen in self._live.items():
            if not seen:
                continue
            self.mark("partial" if engine == "local" else "scribe_partial", at=seen[0][0])
            right = None
            for t, text in seen:
                if words(text) != want_words:
                    right = None
                elif right is None:
                    right = t
            if right is not None and want_words:
                self.mark("words_" + engine, at=right)
            if choose is None:
                continue
            wrong, asked = 0, set()
            for t, text in seen[-60:]:
                w = words(text)
                if w in asked:
                    continue
                asked.add(w)
                got = choose(text)
                if got is None:
                    continue
                if got == want:
                    self.mark("choice_" + engine, at=t)
                else:
                    wrong += 1
            self.facts["misread_" + engine] = wrong
        self._audio, self._final = None, ""
        self._live = {"local": [], "scribe": []}

    # ---- how it went --------------------------------------------------------------

    def returned(self, result, failed: bool) -> None:
        """An action returned. A question back is no result yet."""
        seen, self._seen = self._seen, None
        if type(result).__name__ in ("Confirm", "Question"):
            return
        self.verdicts.append(False if failed else seen)

    def result(self, end: str) -> str:
        fixed = {"interrupted": "replaced", "stopped": "stopped", "ignored": "ignored",
                 "answered": "answered", "asked": "asked", "failed": "no", "error": "no",
                 "gave up": "no", "no model": "no"}.get(end)
        if fixed:
            return fixed
        if not self.verdicts:
            return "unchecked"
        if any(v is False for v in self.verdicts):
            return "no"
        return "yes" if all(self.verdicts) else "unchecked"

    def row(self, entry: dict) -> dict:
        t0 = self.at["wake"]

        def ms(t: float) -> int:
            return round((t - t0) * 1000)
        end = str(entry.get("outcome") or "")
        end = "interrupted" if entry.get("replaced") else \
            next((k for k in ENDS if end.startswith(k)), "other")
        source = str(entry.get("source") or entry.get("lane") or "none")
        if source == "model":
            source = "claude" if entry.get("brain") == "claude" else "backup"
        out = {"v": VERSION, "t": time.strftime("%Y-%m-%d %H:%M:%S"), "source": "live",
               "path": self.path, "lane": source,
               "tool": re.sub(r"[^a-z0-9_]", "", str(entry.get("tool") or ""))[:40] or None,
               "end": end, "result": self.result(end),
               "follow": self.follow, "again": self.again,
               "ms": {k: ms(v) for k, v in dict(self.at).items()}}
        if self.id:
            out["id"] = str(self.id)             # the voice log's id: a time and a number
        out.update({k: round(v) for k, v in self.facts.items()})
        if self.retries:
            out["retries"] = dict(self.retries)
        if self.parts:
            out["parts"] = sorted(self.parts)
        if self.steps:
            out["steps"] = [{k: ms(v) if k != "acts" else v for k, v in dict(s).items()}
                            for s in self.steps]
        return out


def words(text: str | None) -> str:
    """The words as compared: no case, punctuation or leading "Hey Jarvis"."""
    t = " ".join(re.sub(r"[^\w\s]+", " ", (text or "").lower().replace("'", "")).split())
    return re.sub(r"^(?:(?:hey|hi|ok|okay)\s+)?jarvis\s*", "", t)


def last_voiced(audio, rate: int = 16000, times: float = 1.6, share: float = 0.15) \
        -> float | None:
    """Seconds into `audio` where the last voiced sound ends (three 20 ms frames in a row
    clearly above the background), or None when nothing stands out. Voiced: over `times`
    the background and `share` of the way from it to his loudest."""
    import numpy as np
    n = rate // 50
    k = len(audio) // n
    if k < 5:
        return None
    x = np.asarray(audio[:k * n], dtype=np.float32).reshape(k, n)
    level = np.sqrt(np.mean(x * x, axis=1))
    floor, peak = float(np.percentile(level, 10)), float(np.percentile(level, 95))
    if peak < 1e-4 or peak < 2 * floor:
        return None
    loud = level > max(times * floor, floor + share * (peak - floor))
    run = loud[2:] & loud[1:-1] & loud[:-2]
    hit = np.flatnonzero(run)
    return None if not len(hit) else float((hit[-1] + 3) * n / rate)


def lane_choice(text: str, mode: str = "model") -> str | None:
    """What the free local lanes make of these words, as a string to compare, or None. Only
    their tables: nothing runs, nothing is logged, no lane's own last decision changes."""
    from . import commands, fastlane, habits, quicklane, wincontrol
    got = commands.match(text, mode)
    if got is not None:
        return "rule " + habits._action_id(got[0], got[1])
    if fastlane.enabled():
        req = fastlane.parse(text)
        if req is not None:
            return f"fast {req.lane} {req.app} {req.kind} {req.value} {req.direction}"
    tab = habits.table() if habits.enabled() else None
    if tab is not None:
        hit = tab.lookup(habits.phrase(text))
        if hit is not None and habits.safe_words(text):
            return habits._action_id(hit.tool, hit.args)
    got = wincontrol.match(text) or quicklane._decide_one(text)
    return None if got is None else habits._action_id(got[0], got[1])


def begin(follow: bool = False, again: bool = False, way=None) -> Times | None:
    """A listen starts (the wake word, or Jarvis's question). way: jarvis.realtime.Way."""
    global _latest
    _latest = Times(follow, again) if _on else None
    if _latest is not None and way is not None:
        _latest.path, _latest.parts = way.name, list(way.parts)
    return _latest


def run(times: Times | None) -> None:
    """The command being carried out from now on (None: one that wasn't spoken)."""
    global _current
    _current = times


def current() -> Times | None:
    """This thread's own record (bound), else the running command's."""
    return getattr(_mine, "times", None) or _running()


def _running() -> Times | None:
    """The command this thread carries out: the running one, or (control mode) a small one
    done beside it on its own thread."""
    return getattr(_mine, "beside", None) or _current


@contextlib.contextmanager
def beside(times: Times | None):
    """This thread carries out its own command while another one runs (control mode)."""
    _mine.beside = times if times is not None else Times()
    try:
        yield
    finally:
        _mine.beside = None


def boxes_for(times: Times | None) -> None:
    """The box's marks belong to this command from now on (control mode: a queued one
    starts long after its words)."""
    global _latest
    _latest = times


@contextlib.contextmanager
def bound(times: Times):
    """On this thread, model calls belong to `times`, not to the running command."""
    _mine.times = times
    try:
        yield
    finally:
        _mine.times = None


def mark(name: str, last: bool = False) -> None:
    t = _running()
    if t is not None:
        t.mark(name, last)


def effect() -> None:
    """Called right before something is really sent to Windows or an app. The first one of
    a command that is being carried out is its first action."""
    if _guard:
        raise RuntimeError(_guard)
    t = _running()
    if t is not None and "effect" not in t.at and "dispatch" in t.at:
        t.mark("effect")


def forbid(why: str) -> None:
    """The replay's second net (its actions are never called in the first place): from now
    on every stamped place raises instead of sending anything."""
    global _guard
    _guard = why


def saw(ok: bool | None) -> None:
    """The running action looked at what it did: it is so (True), it isn't (False)."""
    t = _running()
    if t is not None:
        t._seen = None if ok is None else bool(ok)


def returned(result, failed: bool) -> None:
    t = _running()
    if t is not None:
        t.returned(result, failed)


def retry(why: str) -> None:
    """One more model call for this command, and the reason."""
    t = current()
    if t is not None:
        t.retries[why] = t.retries.get(why, 0) + 1
        if why == "second_try" and t.verdicts:
            t.verdicts.pop()                     # the second go decides


def over(times: Times | None) -> None:
    if times is not None:
        times.mark("end_all")


def later():
    """A check that ends after the command: call the returned function once with True,
    False or None; the record waits for it."""
    t = _running()
    if t is None:
        return lambda ok: None
    t._later = True

    def seen(ok: bool | None) -> None:
        with _write_lock:
            if not t._later:
                return
            t._later = False
            if ok is not None and t.verdicts:
                t.verdicts[-1] = bool(ok)
            row = t._row
            if row is None:
                return                           # the command isn't over: finish() writes
            row["result"] = t.result(row["end"])
        _write(row)
    return seen


def shown(mode: str) -> None:
    """The box was drawn (its own thread)."""
    t = _latest
    if t is not None:
        t.mark("box")
        if mode == "done":
            t.mark("box_action")


def finish(times: Times | None, entry: dict) -> None:
    """The command is over: write its record. Never raises."""
    global _current, _latest
    if times is None:
        return
    try:
        times.mark("end_all")
        if _current is times:
            _current = None
        if _latest is times:
            _latest = None
        if not _on or _path is None:
            return
        times.work_out()                         # unless it was done already
        row = times.row(entry)
        from .guided import label
        row.update(label(_path.parent) if _sink is None else {})
        with _write_lock:
            times._row = row
            if times._later:
                return                           # its check writes it
        _write(row)
    except Exception:
        log.debug("timing: couldn't write the record", exc_info=True)


def _write(row: dict) -> None:
    try:
        if _sink is not None:
            _sink(row)
            return
        line = json.dumps(row, separators=(",", ":"))
        with _write_lock:
            from .voicelog import rotate_if_big
            rotate_if_big(_path)      # 2026-12-25: over ~20 MB kept as .1, like the command log
            _path.parent.mkdir(parents=True, exist_ok=True)
            with _path.open("a", encoding="utf-8") as f:
                f.write(line + "\n")
    except Exception:
        log.debug("timing: couldn't write the record", exc_info=True)


# ---- Claude's first token --------------------------------------------------------------

def ask(client, req: dict, on) -> object:
    """client.messages.create(**req), telling `on(name)` "asked", "token", "tool", "answered".
    With [timing] first_token the same request is streamed and its complete message
    returned, so the caller sees no difference; nothing acts on a part of it. The limit in
    req["timeout"] stays the limit for the whole answer, as without streaming.
    on.opened(stream), if `on` has it, gets the stream when it opens (hang_up ends it from
    another thread). An answer that ends halfway is charged here for what came of it, since
    no message is returned that the caller could charge: with on.charge(usage) if `on` has it,
    else to the ledger, named on.purpose."""
    on("asked")
    if not (_on and _cfg.get("first_token")) or not hasattr(client.messages, "stream"):
        resp = client.messages.create(**req)
        on("answered")
        return resp
    import anthropic
    import httpx2                          # what anthropic 2.9 runs on (jarvis.speed)
    limit = req.get("timeout")
    limit = getattr(limit, "read", limit)
    from . import spend
    t0, command, s = time.monotonic(), spend.current_command(), None
    whole = False
    try:
        with client.messages.stream(**req) as s:
            if hasattr(on, "opened"):
                on.opened(s)
            for ev in s:
                if getattr(ev, "type", "") in ("content_block_start", "content_block_delta"):
                    on("token")
                elif getattr(ev, "type", "") == "content_block_stop" and \
                        getattr(getattr(ev, "content_block", None), "type", "") == "tool_use":
                    on("tool")
                elif getattr(ev, "type", "") == "message_stop":
                    whole = True
                if isinstance(limit, (int, float)) and time.monotonic() - t0 > limit:
                    raise anthropic.APITimeoutError(request=s.response.request)
            if not whole:
                # The answer stopped halfway without an error (2026-12-25): half a tool call
                # ran with the arguments it had, and no answer at all was an AssertionError.
                raise anthropic.APIConnectionError(request=s.response.request)
            resp = s.get_final_message()
    # A line that broke during the answer is the same error as without streaming, so the
    # fresh try and the fallback route apply (2026-12-25).
    except Exception as e:
        _charge_half(s, req, on, command)
        if isinstance(e, httpx2.TimeoutException):
            raise anthropic.APITimeoutError(request=None) from e
        if isinstance(e, httpx2.TransportError):
            raise anthropic.APIConnectionError(request=None) from e
        raise
    on("answered")
    return resp


def _charge_half(s, req: dict, on, command: str | None) -> None:
    """The tokens of an answer that ended halfway (2026-12-25), as the stream counted them so far:
    all of the question; of the answer only what Claude had reported, which it does at the end."""
    from . import credit, spend
    try:
        usage = s.current_message_snapshot.usage
    except Exception:                            # not opened, or nothing had come: nothing to pay
        return
    if hasattr(on, "charge"):
        try:
            on.charge(usage)
        except Exception:
            log.debug("timing: couldn't count half an answer", exc_info=True)
    elif spend.enabled():                        # no ledger: a test, or switched off
        credit.charge(usage, model=req.get("model"), purpose=getattr(on, "purpose", "half answer"), command=command)


def hang_up(s) -> None:
    """End a stream that another thread is reading: that thread's read fails at once, and the
    connection is closed. Never raises."""
    try:
        import socket
        net = s.response.extensions.get("network_stream")
        sock = net.get_extra_info("socket") if net is not None else None
        if sock is not None:
            sock.shutdown(socket.SHUT_RDWR)      # wakes the reader; a close alone may not
    except Exception:
        log.debug("timing: couldn't shut a stream's line", exc_info=True)
    try:
        s.close()
    except Exception:
        log.debug("timing: couldn't close a stream", exc_info=True)


def brain_marks():
    """`on` for the brain's call: the running command's marks, kept from now (an answer
    that comes after its command ended never lands in the next one's record)."""
    t = current()

    def on(name: str) -> None:
        if t is not None:
            if name == "asked":
                t.add("asks", 1)
            t.mark(name, last=name == "answered")
    return on
