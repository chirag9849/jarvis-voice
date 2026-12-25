"""Work that starts before the final transcript (design note: "using the already-
streaming partials for early preparation and starting the model sooner ... Commit early only
for clearly reversible actions").

A command runs in a row: 0.5 s of silence, ~0.33 s for Scribe's final text, then ~1.9 s for
Claude. An `Early` belongs to one listen whose way (jarvis.realtime) has one of these parts
(with "commit" alone only Whisper hears early; the lanes and Claude wait for the final words).
When he has been quiet for ~0.25 s it works on what was heard so far, on its own thread:

1. prepare: Whisper hears the audio now (the same pass _finish would run; reused there, so
   the graphics card does no extra work for a command said in one go), and the local lanes
   read it. Nothing is sent or done.
2. ask_early: words no local lane takes are asked of Claude now. The answer is kept,
   nothing runs.
3. act_early: with two hearings that agree, a whole request that can't sensibly go on is
   done at once when it sets a state and has a known way back: pause the one thing that
   plays (its own media session, never a toggle key), the PC's volume (never far up), and
   minimise / bring to the front a named app that has a window. Not here, on purpose: play /
   resume ("play the video" is how "play the video about X" begins), next / previous (going
   back doesn't restore the place), mute and full screen of a player (toggle keys: pressed
   twice they do the opposite).

The final words decide. Only if BOTH final hearings are the words that were used is the early
work kept. Any difference: the action is undone, the answer thrown away, and the command goes
the normal way from the start.

Safety: nothing here ever carries out Claude's answer; that happens in
app._decide_and_act after the final text, behind every check as before. No early work for an
unsure wake, an answer to a question ("allowed, allowed" included), a voice that would still
have to pass the voice check, a dry run, or while another command runs. Hindi letters always
wait for the final text.

Cost: a thrown-away answer is one Haiku call. `asks_per_command` and `waste_rs_month`
([realtime]) cap it; the month's count is in data/early_waste.json (numbers only).
"""
from __future__ import annotations

import json
import logging
import math
import re
import threading
import time

import numpy as np

log = logging.getLogger("jarvis")

PARTIAL_WAIT_S = 0.35      # how long Scribe's live text may take to settle after Whisper
PARTIAL_STILL_S = 0.12
GIVE_UP_S = 4.0            # a prepared answer older than this: ask again the normal way
SETTLE_S = 2.5             # longest wait for an early pause still being sent


def words(text: str | None) -> str:
    """For comparing hearings: the words only, no case or punctuation."""
    t = str(text or "").lower().replace("’", "'").replace("%", " percent ")
    return " ".join(re.sub(r"[^\w' ]", " ", t).split())


def same_words(text: str | None, alt: str | None, a_text: str | None,
               a_alt: str | None) -> bool:
    """Do two pairs of hearings say the same words? A second hearing equal to the first
    counts as none (that is how the brain reads it too)."""
    t, at = words(text), words(a_text)
    if not t or t != at:
        return False
    b, ab = words(alt), words(a_alt)
    return (b if b != t else "") == (ab if ab != at else "")


def _num(v) -> float:
    """A figure from a file: NaN, infinity or anything odd counts as 0."""
    try:
        v = float(v)
    except (TypeError, ValueError):
        return 0.0
    return v if math.isfinite(v) and v >= 0 else 0.0


# ---- the cap on thrown-away answers ------------------------------------------------------

class Waste:
    """This month's prepared answers: made, used, and what the unused ones cost."""

    _lock = threading.Lock()

    def __init__(self, path=None, clock=time.localtime):
        if path is None:
            from .config import DATA_DIR
            path = DATA_DIR / "early_waste.json"
        self.path, self.clock = path, clock

    def _read(self) -> dict:
        month = time.strftime("%Y-%m", self.clock())
        try:
            d = json.loads(self.path.read_text("utf-8"))
            if isinstance(d, dict) and d.get("month") == month:
                d["made"], d["used"] = int(_num(d.get("made", 0))), int(_num(d.get("used", 0)))
                d["wasted_usd"] = _num(d.get("wasted_usd", 0.0))
                return d
        except (OSError, ValueError):
            pass
        return {"month": month, "made": 0, "used": 0, "wasted_usd": 0.0}

    def read(self) -> dict:
        with self._lock:
            return self._read()

    def left(self, cap_rs: float) -> bool:
        from . import spend
        return self.read()["wasted_usd"] * spend.USD_TO_INR < float(cap_rs)

    def note(self, used: bool, usd: float) -> None:
        with self._lock:
            d = self._read()
            d["made"] += 1
            if used:
                d["used"] += 1
            else:
                d["wasted_usd"] = round(d["wasted_usd"] + max(0.0, usd), 7)
            try:
                self.path.parent.mkdir(parents=True, exist_ok=True)
                tmp = self.path.with_suffix(".tmp")
                tmp.write_text(json.dumps(d), "utf-8")
                tmp.replace(self.path)
            except OSError:
                log.debug("early: couldn't write %s", self.path, exc_info=True)


class NoWake:
    """This month's Claude calls made without "Hey Jarvis", used or not, in US dollars (the
    price of each call as the spend ledger prices it). Kept in data/nowake_month.json (numbers
    only) while the app's spend ledger is on; in memory only otherwise (tests)."""

    _lock = threading.Lock()

    def __init__(self, path=None, clock=time.localtime, keep: bool | None = None):
        self.path, self.clock, self._keep = path, clock, keep
        self._d: dict | None = None

    def _file(self):
        if self.path is not None:
            return self.path
        from . import spend
        if self._keep is None and not spend.enabled():
            return None
        from .config import DATA_DIR
        return DATA_DIR / "nowake_month.json"

    def _read(self) -> dict:
        month = time.strftime("%Y-%m", self.clock())
        if self._d is not None and self._d.get("month") == month:
            return self._d
        d = {"month": month, "usd": 0.0}
        f = self._file()
        try:
            got = json.loads(f.read_text("utf-8")) if f is not None else None
            if isinstance(got, dict) and got.get("month") == month:
                d["usd"] = _num(got.get("usd", 0.0))
        except (OSError, ValueError, TypeError):
            pass
        self._d = d
        return d

    def usd(self) -> float:
        with self._lock:
            return self._read()["usd"]

    def left(self, cap_rs: float) -> bool:
        from . import spend
        return self.usd() * spend.USD_TO_INR < float(cap_rs)

    def add(self, usd: float) -> None:
        with self._lock:
            d = self._read()
            d["usd"] = round(d["usd"] + max(0.0, float(usd or 0.0)), 7)
            f = self._file()
            if f is None:
                return
            try:
                f.parent.mkdir(parents=True, exist_ok=True)
                tmp = f.with_suffix(".tmp")
                tmp.write_text(json.dumps(d), "utf-8")
                tmp.replace(f)
            except OSError:
                log.debug("early: couldn't write %s", f, exc_info=True)


class Prep:
    """One early Claude call."""

    def __init__(self, text: str, alt: str | None):
        self.text, self.alt = text, alt
        self.at = time.monotonic()
        self.done = threading.Event()
        self.out = None
        self.usd = 0.0
        self.times = None                  # its own jarvis.timing marks
        self.taken = self.counted = False


def _voice_ok(listener) -> bool:
    """The voice check would pass whatever the command sounds like: it is off, nobody is
    enrolled, or "Hey Jarvis" alone was a strong match (voiceid.accept)."""
    v = getattr(listener, "voice", None)
    cfg = getattr(v, "cfg", None)
    if not isinstance(cfg, dict) or not hasattr(v, "enrolled"):
        return False
    if not v.enrolled or not cfg.get("enabled"):
        return True
    return float(getattr(listener, "_wake_voice", 0.0)) >= float(cfg.get("strong_wake", 0.75))


_SECRET_VERBS = re.compile(r"^(?:remember|save|type|write|use|enter|set|put)\b", re.I)
_SECRET_WORDS = re.compile(r"\b(?:password|passwords|pin|otp|passcode)\b", re.I)
_OBJECT_WORDS = re.compile(r"\b(?:as|that|in|into|to|on|for|about|my|note|file|document|email|"
                           r"message|list)\b", re.I)


def _unfinished_secret(text: str) -> bool:
    """"Remember X" with nothing after it yet may become "... as my password": the words
    are not asked ahead until the sentence says what X is for (or it is about a secret)."""
    t = " ".join(str(text or "").split())
    if not _SECRET_VERBS.match(t):
        return False
    return bool(_SECRET_WORDS.search(t)) or _OBJECT_WORDS.search(t) is None


def begin(listener, app) -> "Early | None":
    """The early worker for a listen that just began, or None when it may not work."""
    way = getattr(listener, "_way", None)
    if way is None or not way.parts & {"commit", "prepare", "ask_early", "act_early"}:
        return None
    if listener._quiet is None or getattr(app, "dry_run", False):
        return None
    if listener._follow or listener._pause_only or listener._unsure:
        return None
    if getattr(app, "_pending", None) or not _voice_ok(listener):
        return None
    return Early(app, way, times=getattr(listener, "_times", None))


class Early:
    def __init__(self, app, way, waste: Waste | None = None, times=None):
        self.app, self.way, self.times = app, way, times
        self.waste = waste or Waste()
        self._lock = threading.RLock()     # the state below; held while a pause is sent
        self._round = 0                    # bumped each time he goes on talking
        self._worked = -1                  # the round already worked on
        self._closed = False               # the end of speech: no new work starts
        self._settled = False              # the final words were read: nothing may act now
        self._dropped = False              # the listen or command is over
        self._hear: dict | None = None     # {"round", "done", "out"}: Whisper's early pass
        self._acted: dict | None = None    # {"text", "alt", "hit", "label", "undo", "seen"}
        self._preps: list[Prep] = []
        self.ms: dict = {}                 # for the timing line

    # ---- the listener's side (never waits) ---------------------------------------------

    def talking(self) -> None:
        """He is speaking (again): what was heard so far isn't the whole command."""
        if self._worked == self._round:
            self._round += 1

    def quiet(self, audio_fn, partial: str, live) -> None:
        """He has been quiet for a moment: work on it, once per pause."""
        if self._closed or self._worked == self._round:
            return
        self._worked = self._round
        job = {"round": self._round, "done": threading.Event(), "out": None}
        audio = audio_fn()
        self._hear = job
        threading.Thread(target=self._work, args=(job, audio, partial, live), daemon=True,
                         name="early").start()

    def close(self) -> None:
        """The words are complete: no new early work from here on."""
        self._closed = True

    # ---- the worker --------------------------------------------------------------------

    def _stale(self, job: dict) -> bool:
        return job["round"] != self._round

    def _work(self, job: dict, audio, partial: str, live) -> None:
        try:
            t0 = time.monotonic()
            english = self._whisper(job, audio)
            job["done"].set()                # _finish may have it now
            if not self.way.parts & {"prepare", "ask_early", "act_early"}:
                return
            text, alt, guess = self._hearings(job, english, partial, live)
            if text and not self._stale(job):
                self.ms["heard"] = round((time.monotonic() - t0) * 1000)
                self._decide(job, text, alt, guess)
        except Exception:
            log.exception("early: failed; the command goes the normal way")
        finally:
            job["done"].set()

    def _whisper(self, job: dict, audio) -> str:
        wh = getattr(self.app, "whisper", None)
        if wh is None or not getattr(wh, "ready", False):
            return ""
        peak = float(np.max(np.abs(audio))) if len(audio) else 0.0
        from .scribe import QUIET_PEAK
        if peak < QUIET_PEAK:
            return ""
        out, t = {}, time.monotonic()
        try:
            from .listener import hear_english
            hear_english(wh, (audio * min(20.0, 0.9 / peak)).astype(np.float32), self.app, out)
        except Exception as e:
            log.info("early: whisper failed (%s)", type(e).__name__)
            return ""
        finally:
            out["ms"] = (time.monotonic() - t) * 1000
        job["out"] = out if out.get("text") is not None else None
        job["done"].set()
        return out.get("text", "") or ""

    def _hearings(self, job, english: str, partial: str, live) \
            -> tuple[str, str | None, str | None]:
        """(main, second, second as the final text will most likely have it). Scribe's live
        text and Whisper's, as after the final text. Scribe says nothing yet (a short
        command): Whisper's and the local recogniser's; the final pair is then expected to
        be Scribe's and Whisper's saying the same, so Claude gets one hearing. The same when
        Scribe is only late (measured on his PC, 22 Dec 2026: the last words mostly come with
        its final text): nobody waits for it once the two local hearings agree."""
        from .listener import after_wake
        from .whisper import looks_made_up
        if looks_made_up(english):
            english = ""
        cloud, behind = "", False
        near = after_wake(partial)[0] or ""
        if live is not None and not getattr(live, "skipped", ""):
            until, still = time.monotonic() + PARTIAL_WAIT_S, time.monotonic()
            cloud = str(getattr(live, "partial", "") or "")
            if not cloud:
                until = still               # nothing at all so far: don't wait for it
            while time.monotonic() < until and not self._stale(job):
                now = str((live.text if live.done else "") or live.partial or "")
                if now != cloud:
                    cloud, still = now, time.monotonic()
                behind = not words(cloud) or (words(english) != words(cloud) and
                                              words(english).startswith(words(cloud)))
                if behind and words(near) == words(after_wake(english)[0]):
                    break
                if not behind and time.monotonic() - still >= PARTIAL_STILL_S:
                    break
                time.sleep(0.01)
        if behind and words(cloud):
            # Late, not different: Whisper heard it all.
            text = after_wake(english)[0]
            return text, near if words(near) == words(text) else None, None
        text = after_wake(cloud or english)[0]
        if words(cloud):
            alt = after_wake(english)[0] or None
            return text, alt, alt
        alt = near or None
        return text, alt, (None if live is not None else alt)

    def _decide(self, job, text: str, alt: str | None, guess: str | None) -> None:
        from .hinglish import has_hindi
        if has_hindi(text) or has_hindi(alt or ""):
            return
        kind, hit, snap = self._lane(text, alt)
        log.info("early: %s (%d ms after he paused)", kind, self.ms.get("heard", 0))
        if kind == "act" and self.way.uses("act_early"):
            self._act(job, text, alt, hit, snap)
        elif kind == "brain" and self.way.uses("ask_early"):
            self._prepare(job, text, guess)

    def _lane(self, text: str, alt: str | None) -> tuple[str, tuple | None, object]:
        """What the final words would meet first: "act", "local" or "brain". The same
        checks as app._decide_and_act, in its order; none of them does anything."""
        from . import commands, extras, fastlane, split
        from .agent import allowed_ahead
        app = self.app
        from . import passwords
        if passwords.private(text, alt):
            return "local", None, None       # a saved password's request, or one said aloud
        if _unfinished_secret(text) or alt and _unfinished_secret(alt):
            return "local", None, None       # "remember X" ... "as my password": not yet
        stop = app.cfg.get("general", {}).get("stop_word", "terminate")
        mode = app.cfg.get("commands", {}).get("mode", "model")
        if commands.stop_in_request(text, stop) or commands.stop_in_request(alt or "", stop) \
                or allowed_ahead(text) or commands.match(text, mode) or \
                (alt and commands.match(alt, "model")):
            return "local", None, None
        if app._extras_on() and extras.waiting():
            return "local", None, None
        snap = None
        if app._extras_on() and fastlane.enabled():
            snap = fastlane.snapshot()
            hit = fastlane.decide(text, alt, snap)
            if hit is not None:
                return ("act" if self._can(text, alt, hit) else "local"), hit, snap
        hit = app._habit_lane(text, alt, snap)
        if hit is not None:
            return ("act" if self._can(text, alt, hit) else "local"), hit, snap
        if split.enabled(app.cfg) and split.find(text):
            return "local", None, None       # its parts are decided one by one
        return "brain", None, None

    @staticmethod
    def _can(text: str, alt: str | None, hit: tuple) -> bool:
        """A whole request of a kind that may run early, said the same by both hearings,
        with no change of mind in it."""
        from . import turn
        name, args = hit
        if not alt or turn.unsure_words(text) or turn.unsure_words(alt):
            return False
        if name == "window":
            return args.get("action") in ("minimize", "front") and \
                len(words(args.get("app"))) > 2 and not args.get("monitor")
        if turn.same_command(text, alt) is None:
            return False
        if name == "volume":
            return not args.get("app")
        return name in ("media", "fast_media") and args.get("action") == "pause"

    def _way_back(self, text: str, hit: tuple, snap) -> tuple | None:
        """(do, undo, label) for this action now, or None: it can't be put back exactly.
        do() returns what the outcome shows: True, False, or None (not looked)."""
        from . import fastlane, media, turn
        name, args = hit
        if name == "volume":
            from . import tools
            before = tools.system_volume()
            plan = self.app.tools.plan(name, args)
            if args.get("direction") not in ("set", "up", "down") or args.get("way"):
                return None                      # "half", "double", "down to 30": on the final words
            by = (args.get("level") or 10) / 100         # "down by 20" (2026-12-25)
            to = float(args.get("level") or 0) / 100 if args.get("direction") == "set" else \
                before + by * (args.get("direction") == "up")
            if to > max(before, 0.5) + 0.101:
                return None                      # much louder: only on the final words

            def turn_it():
                plan.run()
                want = to if args.get("direction") != "down" else max(0.0, before - by)
                return abs(tools.system_volume() - min(1.0, want)) < 0.02
            return turn_it, lambda: tools.system_volume(before), lambda: plan.label
        if name == "window":
            from . import control
            hwnd = control.find_window(str(args["app"]))
            if not hwnd:
                return None
            front, small = control.front_and_small(hwnd)
            action = args["action"]
            if action == "minimize" and small or action == "front" and front == hwnd:
                return None                      # nothing to do: the usual way says so
            plan = self.app.tools.plan(name, args)

            def move():
                plan.run()
                now, tiny = control.front_and_small(hwnd)
                return tiny if action == "minimize" else now == hwnd
            return move, lambda: control.put_back(hwnd, small, front), lambda: plan.label
        req = turn.command(text)
        if req is None or snap is None:
            return None
        mine = [i for i in snap.playing() if i.raw is not None and
                (req.app is None or i.site == req.app) and fastlane._kind_ok(i, req.kind)]
        if len(mine) != 1:
            return None
        ms, targets = media.shared(), [mine[0].raw]
        return (lambda: True if ms.pause(targets) == 1 else False,
                lambda: ms.resume(targets), lambda: f"Pause  ·  {targets[0].label()}")

    # ---- an action at once -------------------------------------------------------------

    def _act(self, job, text, alt, hit, snap) -> None:
        app = self.app
        got = self._way_back(text, hit, snap)
        if got is None:
            return
        do, undo, label = got
        with self._lock:
            # From here to the end nothing can change its mind half way: settle() waits.
            if self._stale(job) or self._settled or self._acted or \
                    app._busy.locked() or app._pending or app._cancel.is_set():
                return
            t0 = time.monotonic()
            if getattr(app, "stub", False):      # the replay: when, never what
                undo, seen = (lambda: None), None
            else:
                try:
                    seen = do()
                except Exception:
                    log.exception("early: the action failed; undone, the usual way decides")
                    seen = False
                if seen is False:
                    undo()
                    return
            self.ms["acted_at"], self.ms["act"] = t0, round((time.monotonic() - t0) * 1000)
            self._acted = {"text": text, "alt": alt, "hit": hit, "label": label(),
                           "undo": undo, "seen": seen}
        log.info("early: %s done before the final words", hit[0])
        if not getattr(app.listener, "_no_box", True):
            app.overlay.final(text, self._acted["label"] if self._acted else "")

    def settle(self, text: str | None, alt: str | None = None) -> tuple | None:
        """The final words. (hit, label) when they ask for what was already done; else
        None, with the early action undone first."""
        self._closed = self._settled = True
        if not self._lock.acquire(timeout=SETTLE_S):
            log.warning("early: the action is stuck; going on")
            return None
        try:
            acted, self._acted = self._acted, None
        finally:
            self._lock.release()
        if acted is None:
            return None
        if self._asks_the_same(acted, text, alt):
            if self.times is not None:
                self.times.mark("effect", at=self.ms["acted_at"])
                self.times.add("early_kept", 1)
                self.times._seen = acted["seen"]
            return acted["hit"], acted["label"]
        log.info("early: the final words differ; undoing it")
        if self.times is not None:
            self.times.add("early_undone", 1)
        try:
            acted["undo"]()
        except Exception:
            log.exception("early: couldn't undo")
        return None

    def _asks_the_same(self, acted: dict, text: str | None, alt: str | None) -> bool:
        from . import turn
        if not words(text):
            return False
        if acted["hit"][0] == "window":
            # Names: the very words, or the same habit read from the final hearings.
            return same_words(text, alt, acted["text"], acted["alt"]) or \
                self._can(text, alt, acted["hit"]) and \
                self.app._habit_lane(text, alt, None) == acted["hit"]
        got = turn.same_command(text, alt if words(alt) else text)
        return got is not None and got == turn.command(acted["text"])

    # ---- Claude's answer, prepared -----------------------------------------------------

    def _allowed(self, text: str) -> bool:
        return True

    def _booked(self, p: "Prep") -> None:
        """A prepared answer's cost is final (control mode books its month here)."""

    def _sure(self, text: str) -> bool:
        """begin() only works after a sure wake."""
        return True

    def _prepare(self, job, text: str, alt: str | None) -> None:
        from . import realtime, timing
        app, brain = self.app, getattr(self.app, "brain", None)
        ask = getattr(brain, "prepare", None)
        if ask is None or len(self._preps) >= int(realtime.setting("asks_per_command")):
            return
        if not self.waste.left(realtime.setting("waste_rs_month")):
            log.info("early: this month's cap on unused answers is reached")
            return
        from . import askgate
        if askgate.enabled() and app._nothing_asks(text, {"alt": alt}, None, {}):
            return
        box = app._ctx                       # what's open now, read since the wake
        if box is not None:
            box["done"].wait(1.0)
        with self._lock:
            if self._stale(job) or self._settled or self._preps and \
                    same_words(text, alt, self._preps[-1].text, self._preps[-1].alt):
                return
            if not self._allowed(text):
                return
            p = Prep(text, alt)
            self._preps.append(p)
        p.times = timing.Times()             # its own marks: his command has none yet
        try:
            notes = [box["text"] if box else None]
            if app.control is not None:
                notes.append(app.control.recent())
            with timing.bound(p.times):
                p.out, p.usd = ask(text, app.memory,
                                   context="\n".join(n for n in notes if n) or None,
                                   alt=alt, answering=False, hindi=None,
                                   last=app._last_for_brain(), sure=self._sure(text))
        except Exception as e:
            log.info("early: Claude didn't answer (%s); asked again the normal way",
                     type(e).__name__)
        finally:
            p.done.set()
            self._count(p)

    def _count(self, p: Prep) -> None:
        """Book it once: after it answered and its fate is known."""
        with self._lock:
            if p.counted or not p.done.is_set() or not (p.taken or self._dropped):
                return
            p.counted = True
        if p.out is not None or p.usd:
            # An answer that came to "ignore" did nothing for him: its cost is waste too.
            ignored = p.taken and p.out is not None and p.out[0] == "ignore"
            self.waste.note(p.taken and not ignored, p.usd)
            self._booked(p)
            if not p.taken and self.times is not None:
                self.times.add("thrown", 1)
                self.times.add("thrown_microusd", p.usd * 1e6)

    def take(self, text: str, meta: dict, cancel=None) -> tuple | None:
        """Claude's answer to exactly these final hearings, waited for if it is on its
        way; None: ask now. A "terminate" ends the wait."""
        if meta.get("hindi"):
            return None
        p = next((x for x in reversed(self._preps)
                  if same_words(text, meta.get("alt"), x.text, x.alt)), None)
        if p is None:
            return None
        while not p.done.wait(0.02):
            if time.monotonic() - p.at > GIVE_UP_S or (cancel is not None and cancel.is_set()):
                return None
        if p.out is None:
            return None
        p.taken = True
        self.ms["lead"] = round((time.monotonic() - p.at) * 1000)
        if self.times is not None and p.times is not None:
            self.times.taken(p.times)
        self._count(p)
        name, args = p.out
        return name, dict(args)

    def english(self, timeout: float) -> dict | None:
        """Whisper's early pass, when he said nothing after it (the audio is the same
        words): _finish uses it in place of a second one."""
        job = self._hear
        if job is None or self._stale(job):
            return None
        job["done"].wait(max(0.0, timeout))
        return dict(job["out"]) if job["out"] else None

    def enough(self, english: str, other: str) -> bool:
        """May the two local hearings settle the words, with no third one waited for?
        Only control mode says so (control_live._Ahead)."""
        return False

    # ---- the end -----------------------------------------------------------------------

    def drop(self, why: str = "") -> None:
        """The listen or command is over: an early action nobody confirmed is undone, an
        unused answer is counted. Safe to call twice. May wait for the media helper."""
        self._closed = self._dropped = True
        self.settle(None)
        for p in list(self._preps):
            self._count(p)

    def drop_soon(self, why: str = "") -> None:
        """drop() for the mic thread: never waits."""
        self._closed = self._settled = self._dropped = True
        threading.Thread(target=self.drop, args=(why,), daemon=True, name="early-drop").start()
