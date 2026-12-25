""""When this ends, close popcorn" (2026-12-25, new ability 4: projector or speaker on by
voice 44 times, off once). One shot, one at a time, held in memory only, so a restart of
Jarvis forgets it. No model, no cost.

While one waits, the shared media sessions (jarvis.media) are read every `poll_s`; nothing
runs otherwise. The end is: the same player moves on to another title, or to the next item
under the same title (its position falls back to the start after being near the end, as on
Netflix); or the player closes; or it has stopped (or sits paused at its very end) and
nothing has played for `quiet_s`. A pause anywhere else never counts. If the sessions
can't be read, nothing happens.

Then a box says WARNING for `warn_s`; another box over it, and it warns again. A held alert
that stays up for `alert_s` can't keep it on all night (2026-12-25): the countdown then runs
under it, with "terminate" heard, and the box says it once it is free. "Terminate",
a key press, a click or "cancel that" keeps everything on; else the existing off scene runs
(jarvis.phoneir, with its speaker check). Never the PC.

VLC tells Windows nothing, so its window's title is read (jarvis.vlc, 2026-12-25). Its end is:
nothing loaded for `quiet_s`, closed, or a next file while VLC's own list says this one was
finished. Any other title, or no window to read, proves nothing: the box says so (UNSURE) and
everything stays on.
"""
from __future__ import annotations

import logging
import re
import threading
import time

from . import vlc

log = logging.getLogger("jarvis.whenends")

ACTIONS = frozenset({"ends_off"})

DEFAULTS = {
    "enabled": True,
    "poll_s": 5.0,
    "warn_s": 20.0,        # the "Switching off" box
    "alert_s": 60.0,       # another held box may keep the warning waiting this long
    "quiet_s": 60.0,       # stopped at its end, with nothing else playing, for this long
    "gone_s": 10.0,        # the player missing this long = closed (shorter is a reload)
    "change_s": 10.0,      # another title this long = moved on (shorter is a blip or an ad)
    "near_end_s": 180.0,   # "next episode" is only believed this close to the end (credits)
    "max_hours": 6.0,      # forgotten after this, so it never fires a day later
    "new_s": 30.0,         # this soon after he set it, the next item is the one he meant
}                          # ("play the next episode and close popcorn when it ends")
END_SLACK_S = 5.0          # paused this close to the end = it ended
BACK_S = 300.0             # switched off and on again by hand within this: it waits again
GAP_S = 60.0               # no look for this long (the PC slept): start the waits again
NEXT_GAP_S = 30.0          # no timeline: a pause this short before a new title is the
                           # player's "up next" gap, not his pause

WARNING = "Switching off. Say terminate to keep it on."
KEPT = "Kept on. Nothing was switched off."
CANT = ("I can only switch the projector and speaker off when this ends, so I did nothing. "
        "Say \"when this ends, close popcorn\".")
OURS = "whenends"          # the owner of the warning box (Jarvis.held_by)
UNREADABLE = "I can't read what's playing, so I left everything on."
UNSURE = ("I can't tell any more whether what VLC played has ended, so I left everything on. "
          "Nothing is waiting now.")
FORGOT = "Nothing ended for hours, so I stopped waiting. Nothing will be switched off."
STARTED = ("You started something else, so nothing will be switched off. Say it again if it should "
           "be when that ends.")

OFF_WHAT = {"popcorn": "projector and speaker off", "projector": "projector off",
            "speaker": "speaker off"}

COMMANDS = [
    {"bucket": "phone", "action": "ends_off",
     "say": ["when this ends, close popcorn", "turn everything off when this episode finishes",
             "close cinema after this movie"],
     "does": "Waits for what's playing to end, warns for 20 seconds, then switches the "
             "projector and / or speaker off through your phone. Never the PC.",
     "notes": ["'terminate', a key or a click during the warning keeps it on",
               "a pause never counts", "one at a time; forgotten if Jarvis restarts",
               "in VLC too, but not with repeat on: then it never ends"]},
    {"bucket": "phone", "action": "ends_off",
     "say": ["cancel the switch off", "is the switch off set"],
     "does": "Drops the waiting switch off, or says whether one is waiting."},
]

_cfg: dict = dict(DEFAULTS)
_on = False
_hooks = None
_lock = threading.RLock()
_watch = None              # the one Watch, or None
_by_hand = None            # (the Watch he ended by switching it all off himself, when)
_talk_start = None         # (when, step): control mode started that: it keeps no _last_cmd
_kept = False              # kept on by voice or input: the thread says so
_thread: threading.Thread | None = None
_wake = threading.Event()
_stopping = threading.Event()


def enable(cfg: dict | None = None, hooks=None) -> None:
    global _cfg, _on, _hooks, _watch, _kept
    _cfg = dict(DEFAULTS, **(cfg or {}))
    _on = bool(_cfg.get("enabled", True))
    _hooks = hooks
    _watch, _kept = None, False


def disable() -> None:
    global _cfg, _on, _hooks, _watch, _kept, _by_hand
    stop()
    _cfg, _on, _hooks, _watch, _kept, _by_hand = dict(DEFAULTS), False, None, None, False, None


def stop() -> None:
    """Jarvis is shutting down (a design rule): forgotten, and the thread ends."""
    global _watch, _thread
    _watch = None
    _stopping.set()
    _wake.set()
    t, _thread = _thread, None
    if t is not None and t.is_alive() and t is not threading.current_thread():
        t.join(1.0)
    _listen(None)


def armed() -> bool:
    return _watch is not None


# ---- the words ---------------------------------------------------------------------------

_POL = r"(?:(?:and|so|okay|ok|hey|jarvis|please|also|just|can you|could you|would you|will you) )*"
_TAIL = r"(?: (?:please|for me|automatically|then|jarvis|okay|ok))*"
# Not "series" / "season": an episode's end would be taken for theirs.
_THING = r"(?:episode|movie|film|video|show|song|track|match|one)"
_THIS = r"(?:this|that|the|my|this current|the current|current)"
_IS_OVER = (r"(?:(?:will )?end|ends|ended|finish|finishes|finished|has ended|has finished|"
            r"(?:is|gets|has) (?:all |finally |completely |totally )?"
            r"(?:over|finished|done|complete|completed))")
_HI_THING = r"(?:jab )?(?:(?:ye|yeh|is|ise) )?(?:(?:episode|movie|film|video|picture|gaana|show) )?"
_WHEN = (
    rf"(?:(?:when|once|after|as soon as) (?:(?:{_THIS} )?{_THING}|this|that|it) {_IS_OVER}"
    rf"|after (?:{_THIS} {_THING}|this)"
    rf"|at the end of {_THIS} {_THING}"
    rf"|{_HI_THING}(?:khatam|khatm) (?:hone (?:ke baad|pe|par)|ho (?:jaye|jae|jaaye)(?: (?:to|toh|tab))?))"
)
_OFF_V = r"(?:close|turn off|switch off|stop|shut off|power off)"
_ALL = r"(?:everything|it all|all of it|both(?: of them)?)"
_DEVICE = (r"(?:popcorn|cinema|jukebox|(?:both )?(?:the )?projector and (?:the )?speakers?|"
           r"(?:both )?(?:the )?speakers? and (?:the )?projector|"
           r"(?:the )?projector|(?:the )?speakers?)")
_OFF = (
    rf"(?:{_OFF_V} (?P<dev>{_DEVICE})"
    rf"|(?:turn|switch|power) (?P<dev2>{_DEVICE}) off"
    rf"|(?P<dev3>{_DEVICE}) off"
    rf"|(?:turn|switch|shut|power) {_ALL} off"
    rf"|(?:turn off|switch off|shut off|power off) {_ALL}"
    rf"|everything off"
    rf"|(?:(?P<dev4>{_DEVICE})|sab|sab kuch) band (?:kar|karo|kar do|kardo|kar dena|karna|kar dijiye))"
)
_JOIN = r"(?:and|then|also|plus|aur)"
_ONE_OFF = re.compile(rf"(?:{_JOIN} )*{_POL}{_OFF}(?: (?=(?:{_JOIN}) )|{_TAIL}$)")
_AFTER_THIS = rf"after (?:{_THIS} {_THING}|this)"       # "the episode after this one"
# The clause leads, closes, or is followed by another part; group "when".
_CLAUSE = [re.compile(p) for w in (
    _WHEN, rf"(?:when|once|after|as soon as|until|till) (?:\w+ ){{1,4}}{_IS_OVER}") for p in (
    rf"^{_POL}(?P<when>{w})(?: (?P<b>.+))?$", rf"^(?P<a>.+?) (?P<when>{w}){_TAIL}$",
    rf"^(?P<a>.+?) (?P<when>{w}) (?P<b>{_JOIN} .+)$")]
_NAMES_ONE = re.compile(rf"\b(?:{_DEVICE}|{_ALL}|sab)\b")
# Talk starts with who or what; and request words jarvis.split leaves to Claude.
_TALK = frozenset("""i i'll i'm i've we we'll we're you you'll he he'll she she'll it it'll
    it's they they'll there this that the my our his her their everyone nobody""".split())
_VERBS = frozenset("shift shut power reduce drag swap snap arrange restart dim sleep".split())
_STARTS = frozenset("play watch start open resume continue next skip put".split())

# "Close popcorn in ten minutes", "when the credits roll, close popcorn": a wait that isn't
# ours. Not talk ("after dinner we close popcorn") and not a sequence ("after that").
_OFF_ORDER = re.compile(r"(?<!\bi )(?<!\bwe )(?<!\byou )(?<!\bthey )(?<!\bi'll )(?<!\bto )"
                        r"(?<!\busually )(?<!\balways )\b" + _OFF + r"\b")
_NOT_ASKED = r"(?! (?:is|are|was|were|do|does|did|will|can|i (?:say|said|tell|ask)))"
_WAIT_FIRST = re.compile(rf"^{_POL}(?:(?:when|once|as soon as|jab|jaise hi){_NOT_ASKED}|"
                         rf"after(?! that\b))\b")
_WAIT_NEXT = re.compile(rf"^(?:(?:when|once|as soon as){_NOT_ASKED}|after(?! that\b)|later|"
                        rf"tomorrow|tonight|afterwards)\b")

_NO = r"(?:(?:no|nope|nah|nahi|wait|actually) )*"
_NAME = r"(?:the )?(?:switch off|switching off|auto off|switch off timer)"
_CANCEL_NAMED = re.compile(
    rf"^{_POL}(?:(?:cancel|never ?mind|forget|drop|scrap|stop) {_NAME}(?: (?:{_WHEN}))?"
    rf"|don't (?:turn|switch) (?:it|{_ALL}) off {_WHEN}){_TAIL}$")
# Only while one waits: on their own these may be about something else. With what it switches
# off by name too (2026-12-25: "don't close popcorn when this ends" left it waiting).
_CANCEL_ALL = re.compile(
    rf"^{_NO}{_POL}(?:(?:keep|leave) (?:{_ALL}|(?P<dev>{_DEVICE})) on|"
    rf"don't (?:turn|switch|shut|power) (?:{_ALL}|(?P<dev2>{_DEVICE})) off|"
    rf"don't (?:{_OFF_V} (?P<dev3>{_DEVICE})|(?:turn|switch|shut|power) off {_ALL})|"
    rf"don't switch off)(?: (?:{_WHEN}))?{_TAIL}$")
# Also about whatever he did last ("cancel that" after a timer, 2026-12-25): only once it
# has ended, or right after a switch off command.
_CANCEL_THAT = re.compile(
    rf"^{_NO}{_POL}(?:cancel that|never ?mind that|(?:keep|leave) it on|"
    rf"don't (?:turn|switch) it off){_TAIL}$")
_UNDO = re.compile(rf"^{_POL}undo(?: that| it)?{_TAIL}$")      # right after setting it
# Plain words of no: only to the warning itself, while it is up (2026-12-25).
_BARE_NO = re.compile(
    rf"^{_NO}{_POL}(?:no|nope|nah|nahi|don't(?: do (?:it|that))?|cancel(?: it)?|never ?mind|wait|"
    rf"not yet|not now|hold on|stop(?: it| that)?|undo(?: that| it)?){_TAIL}$")
_STATUS = re.compile(
    rf"^{_POL}(?:is (?:the|a|my) switch off (?:still )?(?:set|on|waiting)|did you set the switch off|"
    rf"what are you waiting to switch off|are you (?:still )?going to (?:switch|turn) "
    rf"(?:it|{_ALL}) off(?: {_WHEN})?){_TAIL}$")
_ENDISH = re.compile(r"\b(?:ends?|finish\w*|over|done|after|khatam|khatm)\b")


def _norm(text: str) -> str:
    from .commands import normalize
    t = normalize((text or "").replace("’", "'"))
    return re.sub(r"\b(it|this|that|episode|movie|film|video|show|song|match)'s\b", r"\1 is", t)


def _scene(dev: str | None) -> str:
    d = dev or ""
    if not d or d == "popcorn" or ("projector" in d and "speaker" in d):
        return "popcorn"
    return "speaker" if ("speaker" in d or d == "jukebox") else "projector"


def _clause(t: str) -> tuple[str, str, bool, bool] | None:
    """(the "when it ends" words, the rest, does it lead, is it one of ours)."""
    for n, rx in enumerate(_CLAUSE):
        m = rx.match(t)
        if m:
            g = m.groupdict()
            rest = " ".join(x for x in (g.get("a"), g.get("b")) if x)
            return g["when"], rest, not g.get("a"), n < 3
    return None


def _offs(t: str) -> str | None:
    """The scene of words that only switch off ("turn off the projector and turn off the
    speaker"), else None."""
    scenes, at = set(), 0
    while at < len(t):
        m = _ONE_OFF.match(t, at)
        if not m:
            return None
        scenes.add(_scene(m["dev"] or m["dev2"] or m["dev3"] or m["dev4"]))
        at = m.end()
    return (scenes.pop() if len(scenes) == 1 else "popcorn") if scenes else None


def _set_args(t: str) -> dict | None:
    got = _clause(t)
    scene = _offs(got[1]) if got and got[3] else None
    if scene is None:
        return None
    thing = re.search(r"\b(episode|movie|film|video|show|song|track|match|gaana|picture)\b",
                      got[0])
    return {"op": "set", "scene": scene, "thing": thing.group(1) if thing else ""}


def holds(text: str | None) -> bool:
    """Does he ask for something once this ends? Then no part of it may run now
    (2026-12-25: "when this ends, turn off the projector and turn off the speaker" switched
    the speaker off at once). Not "play the next episode and close popcorn when it ends":
    its last part waits by itself."""
    from . import split
    t = _norm(text or "")
    got = _clause(t)
    if got is None or not got[3]:
        if _off_later(t):
            return not last_waits(text)
        if got is None:
            return False
    when, rest, leads, ours = got
    first = (split._tokens(rest) or [""])[0]
    if (split.is_question(rest) or first in _TALK) and split.find(text) is None:
        return False                     # "when this ends we turn everything off"
    if not (leads or split.reads_as_request(rest) or first in _VERBS or
            _NAMES_ONE.search(rest)):
        return False
    if not leads and (first in split.ABSORB or first in ("search", "google", "find")
                      or rest == "play"):
        return False                     # "type I'll call when this is over": its content
    if (not ours or re.fullmatch(_AFTER_THIS, when)) and not _NAMES_ONE.search(rest):
        return False
    return not last_waits(text)


def _off_later(t: str) -> bool:
    """Does he ask to switch off at a time or an event that can't be waited for?"""
    from . import split
    from .turn import delayed
    first = (split._tokens(t) or [""])[0]
    if first in split.ABSORB or first in ("search", "google", "find") or split._DATED.search(t):
        return False
    offs = list(_OFF_ORDER.finditer(t))
    return bool(offs) and (delayed(t) or bool(_WAIT_FIRST.match(t)) or any(
        _WAIT_NEXT.match(t[m.end():].strip()) for m in offs))


def last_waits(text: str | None) -> bool:
    """Starts something now, and switches off when that ends?"""
    from . import split
    parts = [_norm(p.words) for p in split.find(text) or []]
    return len(parts) > 1 and _set_args(parts[-1]) is not None and all(
        _clause(p) is None and (split.is_question(p) or
                                (split._tokens(p) or [""])[0] in _STARTS) for p in parts[:-1])


def _drops(t: str) -> bool:
    """Does he call the waiting switch off off?"""
    w = _watch
    if _CANCEL_NAMED.match(t):
        return True
    if w is None or not t:
        return False
    m = _CANCEL_ALL.match(t)
    if m:
        dev = m["dev"] or m["dev2"] or m["dev3"]        # "keep the speaker on", only the projector waits
        return not dev or "popcorn" in (w.scene, _scene(dev)) or w.scene == _scene(dev)
    return bool(_CANCEL_THAT.match(t)) and (w.phase != "watching" or WORLD.last_was_ours()) or \
        bool(_UNDO.match(t)) and w.phase == "watching" and WORLD.last_was_ours() or \
        bool(_BARE_NO.match(t)) and _up(w)


def _up(w) -> bool:
    """Is the warning on screen, or was it when he began to speak? (The listening box covers it.)"""
    return w.seen is not None and WORLD.now() - w.seen <= float(_cfg["warn_s"])


def match(text: str, alt: str | None = None) -> tuple[str, dict] | None:
    """Whole requests only (a design rule)."""
    if not _on:
        return None
    t = _norm(text)
    if not t:
        return None
    a = _norm(alt) if alt else ""
    # A "no" in either hearing wins (2026-12-25); with nothing waiting only the first is read.
    if _drops(t) or _watch is not None and _drops(a):
        return "ends_off", {"op": "cancel"}
    got = _set_args(t)
    if a:
        from .turn import one_sided
        if one_sided(t, a, later=False):
            return None                  # "don't close popcorn when this ends"
        if got is None and _offs(t):     # only the second hearing has "when this ends"
            other = _set_args(a)
            if other is not None and other["scene"] == _offs(t):
                return "ends_off", other
    if got:
        if a:
            other = _set_args(a)
            if other is not None and other["scene"] != got["scene"]:
                return None
            from .phoneir import _SCENE_WORDS
            if other is None and not (_ENDISH.search(a) or re.search(_SCENE_WORDS, a)
                                      or "everything" in a):
                return None          # the other hearing is about something else
        return "ends_off", got
    if _STATUS.match(t):
        return "ends_off", {"op": "status"}
    if holds(text) or holds(alt):
        return "ends_off", {"op": "cant"}
    return None


# ---- the outside world (tests replace WORLD) ------------------------------------------

class World:
    def now(self) -> float:
        return time.monotonic()

    def sessions(self) -> list:
        from . import media
        return media.shared().sessions() + vlc.sessions()

    def recently_paused(self) -> set:
        from . import media
        return media.recently_paused()

    def ready(self) -> str | None:
        """Why the off scene could not run later, or None."""
        from . import phoneir
        if not phoneir.enabled() or not phoneir._read_var(phoneir.KEY_VAR):
            return phoneir.NOT_SET
        return None

    def busy(self) -> bool:
        return bool(_hooks is not None and _hooks.busy())

    def gaming(self) -> bool:
        return bool(_hooks is not None and _hooks.is_gaming())

    def warn(self, text: str) -> bool:
        """The warning box, held, with "terminate" heard. False: not shown."""
        if _hooks is None:
            return False
        if self.others():
            return False                 # a timer's alert is up: after it
        _hooks.show_until_input(text, status="Phone", color="orange", owner=OURS)
        if _hooks.app.held_by() != OURS:
            return False
        _listen(lambda: keep_on())
        return True

    def others(self) -> bool:
        """Is a held box of something else (a timer's alert) on screen?"""
        app = getattr(_hooks, "app", None)
        return app is not None and app.held_by() not in (None, OURS)

    def held(self) -> bool:
        """False once his key press or click took the box away (a design rule)."""
        return bool(getattr(getattr(_hooks, "app", None), "_held_box", False))

    def covered(self) -> bool:
        """Did another box replace the warning (a command's, a timer's alert)?"""
        app = getattr(_hooks, "app", None)
        return app is not None and self.held() and app.held_by() != OURS

    def unwarn(self) -> None:
        _listen(None)
        app = getattr(_hooks, "app", None)
        if app is None or app._held_box != OURS:
            return                       # not our box
        up = app.held_by() == OURS
        app._held_box = False
        if up and not self.busy():
            app.overlay.hide()

    def last_was_ours(self) -> bool:
        """Was his last command about the switch off?"""
        return self._last_tools()[-1:] == ["ends_off"]

    def just_started(self) -> bool:
        """Did the command that set it also start something ("play the next episode and
        close popcorn when it ends")?"""
        return any(self._starts(s) for s in self._last_steps())

    def started_since(self, at: float) -> tuple[float, bool] | None:
        """The last command after this moment that started something: (when, only a "play"
        that goes on with what was paused), or None."""
        last = getattr(getattr(_hooks, "app", None), "_last_cmd", None) or {}
        got = []
        if last.get("at", 0) > at and self.just_started():
            got.append((last["at"], all(self._resumes(s) for s in self._last_steps() if self._starts(s))))
        if _talk_start is not None and _talk_start[0] > at:
            got.append((_talk_start[0], self._resumes(_talk_start[1])))
        return max(got, default=None)

    @staticmethod
    def _resumes(step: dict) -> bool:
        tool, a = step.get("tool"), step.get("args") or {}
        return tool == "spotify_resume" or tool in ("media", "app_control", "fast_media") and \
            (a.get("action") or a.get("do")) in ("play", "play_pause") and not a.get("id")

    @staticmethod
    def _starts(step: dict) -> bool:
        """Netflix's next episode is an app_control, another site's a screen_task (2026-12-25)."""
        tool, a = step.get("tool"), step.get("args") or {}
        if tool in ("media", "app_control", "fast_media"):
            return a.get("action") in ("play", "play_pause", "next", "next_episode")
        return tool == "screen_task" or \
            tool in getattr(getattr(_hooks, "app", None), "STARTS_MEDIA", ())

    def _last_tools(self) -> list:
        return [s.get("tool") for s in self._last_steps()]

    def _last_steps(self) -> list:
        last = getattr(getattr(_hooks, "app", None), "_last_cmd", None) or {}
        if last.get("tool") != "steps":
            return [last]
        return (last.get("args") or {}).get("steps") or []

    def say(self, text: str, error: bool = False) -> None:
        if _hooks is None:
            return
        n = 0
        while self.others() and not _stopping.wait(0.5):    # a timer's alert goes first
            n += 1
            if n >= 120 and _watch is not None:             # a minute, when one still waits
                log.info("switch off: not shown, another box is held: %r", text)
                return
        _hooks.show(text, status="Phone", error=error)

    def off(self, scene: str) -> str:
        from . import phoneir
        cancel = getattr(getattr(_hooks, "app", None), "_cancel", None)
        if cancel is not None:
            cancel.clear()           # an old "terminate" must not skip the speaker check
        return phoneir.plan("phone_scene", {"scene": scene, "state": "Off"}).run()

    def wake(self) -> None:
        """Start the one watching thread, or poke it."""
        global _thread
        _wake.set()
        if _thread is None or not _thread.is_alive():
            _stopping.clear()
            _thread = threading.Thread(target=_loop, daemon=True, name="jarvis-whenends")
            _thread.start()


WORLD = World()


def _listen(callback) -> None:
    """The listener's stop ears while Jarvis is idle (Listener.idle_stop)."""
    lis = getattr(getattr(_hooks, "app", None), "listener", None)
    if lis is not None:
        lis.idle_stop = callback


def _loop() -> None:
    while True:
        _wake.clear()
        if _stopping.is_set():
            break
        try:
            delay = tick()
        except Exception:
            log.exception("watching for the end failed")
            delay = float(_cfg["poll_s"])
        _wake.wait(delay)            # None (nothing waits): until the next one is set


# ---- the one watch -----------------------------------------------------------------------

class Watch:
    def __init__(self, session, scene: str, noun: str, now: float):
        self.app, self.title = session.app, session.title
        self.status = session.status
        self.paused_at = now
        self.pos, self.length = session.pos, session.length
        self.scene, self.noun = scene, noun
        self.first = scene           # what he asked for; `scene` is what is left of it
        self.made = now
        self.live = False            # its length grows as it plays: never "paused at end"
        self.phase = "watching"      # -> "due" (ended) -> "counting" (the warning is up)
        self.trigger = ""
        self.deadline = 0.0
        self.over_at = now                   # when it ended
        self.held_up: float | None = None    # since when another held box keeps the warning away
        self.hidden = False                  # the countdown runs under that box
        self.seen: float | None = None       # when the warning was last on screen
        self.heard = now                     # his commands up to here have been looked at
        self.asked: float | None = None      # he started something then, and it isn't clear yet where
        self.resumed = False                 # ... with a plain "play": this app plays on = settled
        self.before = ""                     # the title before the one he started
        self.reset(now)

    def reset(self, now: float) -> None:
        self.seen_at = now
        self.gone_at = self.changed = self.ended_at = None

    def again(self, now: float) -> None:
        """It wasn't the end, or he started the next one: wait for that one's end."""
        self.phase, self.made, self.seen = "watching", now, None
        self.reset(now)

    def take(self, other, now: float) -> None:
        """What he started came up in the same app: its end counts from now on."""
        self.before, self.trigger = self.title, ""
        self.title, self.status, self.paused_at = other.title, other.status, now
        self.pos, self.length, self.live = other.pos, other.length, False
        self.changed = None
        log.info("switch off: what he started came up: waiting for its end")

    def _near_end(self) -> bool:
        return self.length > 0 and self.length - self.pos <= float(_cfg["near_end_s"])

    def _ended(self, s) -> bool:
        return s.status == "Stopped" or (
            s.status == "Paused" and not self.live and s.length > 0
            and s.length - s.pos <= END_SLACK_S)

    def look(self, sessions: list, now: float) -> str | None:
        """One reading of the sessions: the way it ended, "unsure", else None."""
        if now - self.seen_at > GAP_S:
            self.reset(now)
        self.seen_at = now
        same = [s for s in sessions if s.app == self.app]
        if not same:
            self.changed = self.ended_at = None
            if now - self.made < float(_cfg["new_s"]) and WORLD.just_started():
                return None              # what he started is still opening
            self.gone_at = now if self.gone_at is None else self.gone_at
            return "closed" if now - self.gone_at >= float(_cfg["gone_s"]) else None
        self.gone_at = None
        mine = [s for s in same if s.title == self.title]
        in_vlc = self.app == vlc.APP
        if in_vlc and not mine and all(s.status == "Stopped" for s in same):
            mine = same                  # VLC is open with nothing loaded
        if mine:
            s = max(mine, key=lambda x: x.playing)
            self.changed = None
            if s.length > 0:
                if self._near_end() and s.pos < self.pos - 30 and \
                        (s.pos < 90 or abs(s.length - self.length) > 2):
                    if now - self.made >= float(_cfg["new_s"]):
                        return "next"
                    log.info("switch off: the next one just started: waiting for its end")
                if s.length > self.length + 2 and s.pos > self.pos > 0:
                    self.live = True
                self.pos, self.length = s.pos, s.length
            if s.status == "Paused" and self.status != "Paused":
                self.paused_at = now
            self.status = s.status
            if not self._ended(s):
                self.ended_at = None
            elif self.ended_at is None or any(x.playing for x in sessions):
                self.ended_at = now
            elif now - self.ended_at >= float(_cfg["quiet_s"]):
                return "stopped"
            return None
        # The same app shows something else.
        self.ended_at = None
        other = max(same, key=lambda x: x.playing)
        if self.length > 0:
            paused_midway = self.status == "Paused" and self.length - self.pos > END_SLACK_S
        else:                        # where it was paused is unknown: how long decides
            paused_midway = self.status == "Paused" and \
                (self.changed[1] if self.changed else now) - self.paused_at > NEXT_GAP_S
        if paused_midway or not (other.title or in_vlc):
            self.changed = None      # he paused it and is looking at something else
            return None
        if other.title and (other.title == self.before or          # that was an advert
                            now - self.made < float(_cfg["new_s"]) and WORLD.just_started()):
            self.take(other, now)
            return None
        if self.changed is None or self.changed[0] != other.title:
            self.changed = (other.title, now)
        if now - self.changed[1] < float(_cfg["change_s" if other.title else "quiet_s"]):
            return None
        return "unsure" if in_vlc and not vlc.finished(self.title) else "changed"

    def came_back(self, sessions: list) -> bool:
        """At the end of the warning: was it not the end after all?"""
        mine = [s for s in sessions if s.app == self.app and s.title == self.title]
        if self.trigger == "stopped" and self.app != vlc.APP:
            return any(s.playing for s in mine)
        return self.trigger != "next" and bool(mine)


def keep_on() -> bool:
    """"Terminate", a key or a click once it has ended: nothing is switched off. Safe from
    any thread; the watching thread shows the box."""
    global _watch, _kept
    with _lock:
        if _watch is None or _watch.phase == "watching":
            return False
        _watch, _kept = None, True
    log.info("switch off: kept on")
    _listen(None)
    _wake.set()
    return True


def he_ran(tool: str, args: dict | None) -> None:
    """Control mode does this for him now (its tools say "do", the app's "action")."""
    global _talk_start
    a = args or {}
    if tool in ("play", "next_episode") or (a["do"] in ("play", "next") if "do" in a else
                                            WORLD._starts({"tool": tool, "args": a})):
        _talk_start = WORLD.now(), {"tool": tool, "args": a}


def warned() -> bool:
    """Is the warning up, or was it when he began to speak?"""
    w = _watch
    return w is not None and (w.phase == "counting" or _up(w))


def terminated() -> None:
    """He stopped a command with "terminate": a no to the warning, when that is up (or was as he
    began to speak). One he never saw stays (2026-12-25: a stop of something else dropped it)."""
    if warned():
        keep_on()


def _his_start(w: Watch, sessions: list, how: str | None, now: float) -> str | None:
    """He started something since: what `look` saw is no end of its own. "wait", "drop" (it isn't
    in this app, or he may be watching it elsewhere: left on, and said) or `how` as it is."""
    here = [s for s in sessions if s.app == w.app]
    if how in ("changed", "unsure"):
        other = max(here, key=lambda x: x.playing)
        if other.title:
            w.take(other, now)
            return "wait"
    elif how == "next":
        w.again(now)
        w.trigger = ""
        return "wait"
    late = now - w.asked >= float(_cfg["new_s"])
    plays = any(s.playing for s in here)
    if how is not None or w.trigger and late and not plays:
        return "drop" if late else "wait"
    if plays and (w.resumed or now - w.asked >= 2 * float(_cfg["new_s"])):
        w.asked, w.trigger = None, ""        # this app plays on: its end counts again
    return None


def tick() -> float | None:
    """One step of the watch. Seconds until the next, None when nothing waits."""
    global _watch, _kept
    with _lock:
        w, kept, _kept = _watch, _kept, False
    if kept:
        WORLD.unwarn()
        WORLD.say(KEPT)
    if w is None:
        return None
    now = WORLD.now()
    poll = float(_cfg["poll_s"])
    if w.phase != "counting" and now - w.made > float(_cfg["max_hours"]) * 3600:
        log.info("switch off: nothing ended in %s hours; forgotten", _cfg["max_hours"])
        with _lock:
            if _watch is not w:
                return 0.0
            _watch = None
        WORLD.say(FORGOT, error=True)
        return None
    started = WORLD.started_since(w.heard)
    if started is not None:
        w.asked, w.resumed = started
        w.heard = w.asked
        if w.phase != "watching":
            log.info("switch off: he started something: waiting for its end")
            WORLD.unwarn()
            w.again(now)
            return poll
    if w.phase == "counting" and w.hidden:
        if not WORLD.others():       # the box is free: the warning itself, all 20 s
            w.phase, w.hidden = "due", False
            return 0.0
    elif w.phase == "counting":
        if WORLD.covered():          # he can't see it any more: warn again, all 20 s
            WORLD.unwarn()
            w.phase = "due"
            return 0.5
        if not WORLD.held():
            keep_on()
            return 0.0
        w.seen = now
    if w.phase == "counting":
        if now < w.deadline:
            return min(0.5, w.deadline - now)
        if WORLD.busy():             # he is saying something: hear it first
            return 0.5
        _fire(w)
        return 0.0 if _watch is not None else None
    if w.phase == "due":
        if WORLD.gaming():
            return poll
        if WORLD.busy():
            return 1.0
        from . import routines
        routines.drop_question()         # "okay" to the warning is no yes to "delete it?"
        shown = WORLD.warn(WARNING)
        if shown or not WORLD.others():
            w.held_up = None
        elif w.held_up is None:
            w.held_up = now
        if not shown and (w.held_up is None or now - w.held_up < float(_cfg["alert_s"])):
            return 1.0
        with _lock:
            if _watch is not w:
                WORLD.unwarn()
                return 0.0
            w.phase, w.hidden = "counting", not shown
            if shown:
                w.seen = WORLD.now()
            else:
                log.info("switch off: counting down under another held box")
                _listen(lambda: keep_on())
            w.deadline = WORLD.now() + float(_cfg["warn_s"])
        return 0.5
    try:
        sessions = WORLD.sessions()
    except Exception as e:
        log.debug("switch off: couldn't read what's playing (%s)", e)
        w.reset(now)
        return poll
    how = w.look(sessions, now)
    if w.asked is not None:
        how = _his_start(w, sessions, how, now)
    if how is None or how == "wait":
        return poll
    if how == "drop":
        log.info("switch off: he started something elsewhere; left on")
        with _lock:
            if _watch is not w:
                return 0.0
            _watch = None
        WORLD.say(STARTED, error=True)
        return None
    if how == "unsure":
        log.info("switch off: can't tell if it ended (%s); left on", w.app)
        with _lock:
            if _watch is not w:          # another one was set in this very moment
                return 0.0
            _watch = None
        WORLD.say(UNSURE, error=True)
        return None
    log.info("switch off: it ended (%s, %s)", how, w.app)
    w.trigger, w.phase, w.over_at = how, "due", now
    return 0.0


def _fire(w: Watch) -> None:
    global _watch
    try:
        sessions = WORLD.sessions()
    except Exception as e:
        log.info("switch off: couldn't read what's playing (%s); left on", e)
        sessions = None
    if sessions is None or w.came_back(sessions):
        WORLD.unwarn()
        w.again(WORLD.now())
        if sessions is None:
            WORLD.say(UNREADABLE, error=True)
        return
    with _lock:
        if _watch is not w:          # kept on in this very moment
            return
        _watch = None
    WORLD.unwarn()
    log.info("switch off: %s off", w.scene)
    try:
        WORLD.say(WORLD.off(w.scene))
    except Exception as e:
        WORLD.say(str(e) or "The switch off didn't work.", error=True)


# ---- the three things he can ask ---------------------------------------------------------

_MUSIC = ("song", "track", "gaana")
_VIDEO = ("episode", "movie", "film", "video", "show", "match", "picture")


def _music(s) -> bool:
    return "spotify" in s.app.lower() or "music" in s.app.lower()


def _pick(sessions: list, thing: str):
    """(the session "this" means, "") or (None, why not)."""
    live = [s for s in sessions if s.status in ("Playing", "Paused", "Quiet")]
    if thing in _MUSIC:
        live = [s for s in live if _music(s)]
    elif thing in _VIDEO:
        live = [s for s in live if not _music(s)]
    paused = WORLD.recently_paused()
    ours = [s for s in live if (s.app, s.title) in paused]
    if ours:                                # a silent VLC may be playing: still a rival
        ours += [s for s in live if s.status == "Quiet"]
    best = [s for s in live if s.playing] or ours or live
    if thing not in _MUSIC + _VIDEO:        # "this": a video before music
        best = [s for s in best if not _music(s)] or best
    if not best:
        return None, "I can't see anything playing, so nothing is set."
    if len(best) > 1:
        return None, ("Two things could be \"this\", so nothing is set. Play only the one you "
                      "mean and say it again.")
    return best[0], ""


def _set(scene: str, thing: str) -> str:
    global _watch, _kept, _by_hand
    why = WORLD.ready()
    if why:
        return why
    try:
        sessions = WORLD.sessions()
    except Exception:
        return "I can't read what's playing right now, so nothing is set."
    s, why = _pick(sessions, thing)
    if s is None:
        return why
    from . import sites
    bare = sites.whole_name(s.title)          # "Netflix": the title never changes
    if not s.title or (bare and s.length <= 0):
        return (f"{s.title or 'That player'} doesn't tell Windows when an episode ends, so "
                "nothing is set.")
    noun = "" if thing in ("", "one", "picture", "gaana") else thing
    new = Watch(s, scene, noun, WORLD.now())
    # "Next episode", then this before the new title is up: `s` may still be the old one (2026-12-25).
    started = WORLD.started_since(new.made - 2 * float(_cfg["new_s"]))
    if started is not None:
        new.asked, new.resumed = started
    with _lock:
        old, _watch, _kept = _watch, new, False
        _by_hand = None
    if old is not None and old.phase == "counting":
        WORLD.unwarn()
    WORLD.wake()
    head = "Replaced the earlier one. " if old is not None else ""
    when = f"When this {noun or 'one'} ends" if s.length > 0 else \
        "When VLC stops, closes or starts another file" if s.app == vlc.APP else \
        "When the title changes or it's closed"
    return f"{head}{when}: {OFF_WHAT[scene]}. Say \"cancel that\" to drop it."


def _cancel() -> str:
    global _watch, _by_hand
    with _lock:
        had, _watch, _by_hand = _watch, None, None
    if had is None:
        return "No switch off was waiting."
    if had.phase == "counting":
        WORLD.unwarn()
    WORLD.wake()
    return "Dropped. I won't switch anything off."


def switched_off(scene: str) -> str:
    """He switched this off himself (jarvis.phoneir): not a second time when it ends (2026-12-25:
    nothing can tell whether the projector is on already). A line for the box, or ""."""
    global _by_hand
    w = _watch
    if w is None:
        return ""
    if scene in ("popcorn", w.scene):
        _cancel()
        if w.phase == "watching":
            w.scene, _by_hand = "", (w, WORLD.now())
        return " The switch off that was waiting is dropped."
    if w.scene == "popcorn":
        w.scene = "speaker" if scene == "projector" else "projector"
    return ""


def switched_on(scene: str) -> str:
    """... and on again: its end counts for it too, as he asked. A dropped one only comes back
    soon and while what it waited for is still there: it may be another evening's film."""
    global _watch, _by_hand
    w, back = _watch, False
    if w is None and _by_hand is not None:
        (w, at), back = _by_hand, True
        try:
            there = any(s.app == w.app and s.title == w.title for s in WORLD.sessions())
        except Exception:
            there = False
        if WORLD.now() - at > BACK_S or not there:
            w = _by_hand = None
    if w is None or scene != "popcorn" and w.first not in ("popcorn", scene):
        return ""
    if scene == "popcorn" or w.scene in ("", scene):
        w.scene = w.first if scene == "popcorn" else scene
    else:
        w.scene = "popcorn"
    if not back:
        return ""
    with _lock:
        if _watch is not None:           # another one was set in this very moment
            return ""
        _watch, _by_hand = w, None
    w.reset(WORLD.now())
    WORLD.wake()
    return f" Set again: {OFF_WHAT[w.scene]} when this {w.noun or 'one'} ends."


def _status() -> str:
    w = _watch
    if w is None:
        return "No switch off is waiting. One set before a restart is forgotten."
    return f"Yes: {OFF_WHAT[w.scene]} when this {w.noun or 'one'} ends."


def plan(name: str, args: dict | None = None):
    if name not in ACTIONS:
        return None
    from .tools import Plan, ToolError
    a = dict(args or {})
    op = str(a.get("op") or "")
    if not _on:
        raise ToolError("The switch off isn't on.")
    if op == "set":
        scene = str(a.get("scene") or "popcorn")
        if scene not in OFF_WHAT:
            raise ToolError("I don't know that phone scene.")
        return Plan("Phone  ·  off when this ends",
                    lambda: _set(scene, str(a.get("thing") or "")))
    if op == "cant":
        return Plan("Phone  ·  off when this ends", lambda: CANT)
    if op == "cancel":
        return Plan("Phone  ·  drop the switch off", _cancel)
    return Plan("Phone  ·  switch off", _status)
