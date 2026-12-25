"""Control mode, connected: jarvis.control_mode's rules on the live listener and app (design note: "leave Jarvis continuously on ... and keep giving it commands while it carries
them out"). Off by default: only with [control_mode] enabled = true AND after he says "Hey
Jarvis, open control mode" does a ControlLive exist, with its three threads. "Exit control
mode" and "shut down" end it.

Who does what (none of them waits for another):

- The mic thread (Listener._step) calls step() per block while the listener is idle: the
  same wake check as always (Listener._idle_step), then the open utterance. A wake calls
  woke() instead of Listener._begin: it only opens an utterance that is surely his.
- control-ear turns finished utterances into words, in order, with today's own code
  (Listener._finish on a stand-in listener and app, _View and _Ears), then Session.hear().
- control-work carries out one task at a time with today's own app.handle().
- control-tick: time limits, whether a call or a game is on, and Escape held down.

Without "Hey Jarvis" words count only while the PC is quiet and there is no game or dictation;
in a call they count too, unless [control_mode] calls = "wake". The sound of such an utterance stays on the PC until the free recogniser
here reads a request in it (Session.wants), then all of it goes to ElevenLabs. Over PC sound
every command needs its own "Hey Jarvis" ([control_mode] run_s = 0).

Getting out always works: "exit control mode" is taken from the live text, over PC sound and
in a call too, and so is Escape held for HOLD_ESC_S.

Several things at once (design note: "it's not processing at the same time"): Claude is
asked in his first short pause (_Ahead), also for a request that waits behind a task. One
that turns out to need no window (BESIDE_TOOLS) is done beside the task.

What was heard and was not a command is kept nowhere: no voice log, no command log row, and
while the mode is on jarvis.log has [hidden] in place of every text (_Hide).

Not connected: Session's early start on live text, and undoing a corrected action (no
action hands over a safe way back yet; a correction goes on from what is on screen).
"""
from __future__ import annotations

import contextlib
import ctypes
import json
import logging
import queue
import re
import threading
import time
import traceback
from collections import deque
from dataclasses import replace

import numpy as np

from . import commands, control_allow as allow, control_floor, control_meant, control_mode as cm, control_stop, control_tier, control_words, early, passwords, progress, realtime, timing, turn
from .agent import ALLOWISH
from .control_parts import Done, Step, last_act
from .hinglish import has_hindi
from .listener import BLOCK, DANGLING, RATE, Listener, after_wake

log = logging.getLogger("jarvis")

ONSET_S = 0.6                # speech may have begun this long before it was noticed
LOOK_BACK = int(ONSET_S * RATE / BLOCK) + 1  # blocks kept from before speech was noticed
SOUND_BLOCKS = 5             # this much PC sound during his words: they need "Hey Jarvis"
ALLOW_MAX_S = 5.0            # an "allowed" is no longer than this
LOOK_MAX_S = 12.0            # longer talk without a request in it isn't heard a second time
STOP_LINE_S = 4.0            # words this short may be a "stop" that only ElevenLabs understands
WAKE_WORDS_S = 1.3           # "Hey Jarvis" at the end of an utterance it cuts in two
NOTE_S = 2.0                 # a note stays up this long
STOP_AGAIN_S = 2.5           # the trained ear and the words both hear one "terminate"
EAR_MAX = 8                  # utterances waiting to be heard
RECENT_S = 120.0             # so soon after a request the cloud connection opens as he starts
WARM_S = 30.0                # Claude's connection is checked again after this long
HOLD_ESC_S = 0.7             # Escape held this long ends the mode (never in a game)
BARE_EXIT_S = 0.7                            # wait this long for more after a bare "exit"
EARLY_A_MINUTE, EARLY_ASKS = 20, 300          # early asks: their own silent allowance
NOWAKE_RS_MONTH = 60.0       # Claude calls without "Hey Jarvis" (used or not): no early starts past this
NOWAKE_CALL_RS = 0.04        # one such call that has no price of its own (Haiku: Rs 0.03 to 0.04)
ASKS_A_MINUTE, ASKS = 20, 400                # Claude without "Hey Jarvis" (about US$0.18)
# Without "Hey Jarvis" and long after his last order, a line that isn't surely room talk goes to Claude too. After
# so many of them in a row that weren't for it, the room has to be quiet this long (s) before the next one: a TV or a
# phone call that goes on is asked about a few times and then left alone.
ROOM_WAITS, ROOM_OVER_S = (0, 0, 10, 20, 40, 80, 120), 600.0
REMEMBER = 8                 # requests of this session that Claude is told about

# Verbs that ask a PC for something. Without "Hey Jarvis" the others of split.VERBS ("look",
# "give", "tell", "go") are mostly said to people.
CLEAR = frozenset("""play pause resume unpause open launch start close search google find show
turn switch mute unmute skip next previous lock increase decrease lower raise maximize
maximise minimize minimise restore fullscreen full summarize summarise connect add remind
cancel type write dictate set scroll refresh reload zoom shuffle repeat rewind forward replay
message text send email draft put move change check read remember note press click
shift select enable disable tap collapse expand snap print wake save download install
upload schedule book order share rename delete quit translate duplicate""".split())
_BUT_DONT = re.compile(rf"\b(?:don'?t|do not|never)\s+(?:{'|'.join(sorted(CLEAR))})\b")
_GO = re.compile(r"^go (?:back|forward|full|to (?!(?:bed|sleep|hell|work|school|college|class|the "
                 r"(?:gym|shop|store|market|bathroom|toilet|doctor))\b)\w)")
# His real requests that begin with a word mostly said to people (his log, 22 Dec 2026):
# "make my third monitor my primary monitor", "bring Brave to screen 2", "stop Second Brain".
_OURS = re.compile(
    r"^(?:(?:make|bring|take|send|throw|set|use|give|third|second|first)\b.*\b(?:monitor|screen|"
    r"display)s?\b.*|make (?:it|this|that|the \w+(?: \w+)?) (?:full ?screen|bigger|smaller|larger|"
    r"louder|quieter|brighter|darker|dimmer)|bring (?:up|back) \w.*|scroll|"
    r"bring \w+(?: \w+)? to the (?:front|foreground)|"
    r"stop (?!(?:it|that|this|being|the car|your|her|him|them|me|us|\w+ing)\b)\w+(?: \w+){0,3}|"
    r"remove (?:the |all )?\w+(?: \w+)? from (?:the |my )?(?:screen|list|queue|playlist)|"
    r"(?:undo|redo|copy|paste)(?: (?:it|that|this|all))?|reopen \w.*|(?:new|next|previous) tab|"
    r"(?:dark|light) (?:mode|theme)(?: on| off)?|(?:night light|wi ?fi|bluetooth) (?:on|off)|"
    r"(?:sign|log)(?: me)? in(?: to (?:my )?\w+(?: account)?)?|"
    r"(?:un|dis)?like (?:this|the) (?:video|song|track|post|reel)|"
    r"use (?:local|eleven ?labs|11 ?labs) hearing|wh(?:at|ich) (?:are .*)?commands?\b.*)$")
# Questions that are plainly for a PC; others need "Hey Jarvis".
_ASKS = re.compile(r"\b(?:weather|temperature|what time|the time|what day|the date|battery|"
                   r"playing|timers?|unread|score|screenshot)\b")

# Said to people in the room, not to a PC (review, 22 Dec 2026: "turn off the fan", "put the
# plates on the table", "send me the file by evening", "khana laga do" each reached Claude).
# Never when he names something on the PC, or says a title, a search or words to write.
_HOUSE = re.compile(
    r"\b(?:doors?|gate|fridge|freezer|oven|microwave|stove|cooker|kettle|geyser|taps?|fans?|"
    r"plates?|dish(?:es)?|cups?|glass(?:es)?|spoons?|bottles?|food|dinner|lunch|breakfast|tea|"
    r"coffee|water|milk|laundry|clothes|shirts?|shoes|bags?|keys|wallet|umbrella|curtains?|bed|"
    r"sofa|chairs?|bathroom|kitchen|balcony|garbage|trash can|dustbin|the car|on the table|"
    r"darwa[jz]a|khidki|pankha|khana|khaana|paani|pani|chai|doodh|roti|bartan|kapde|gaadi|"
    r"chabi|nal|kachra|bistar)\b|"
    r"^(?:can you |could you |please )*(?:send|give|bring|get|show) (?:me|him|her|them|us)\b.*"
    r"\b(?:by|before|in the|when you) (?:evening|tonight|tomorrow|morning|night|noon|\w+day|"
    r"come|reach|get|go)\b", re.I)
_ON_PC = re.compile(
    r"\b(?:app|tabs?|windows?|folders?|files?|page|site|website|settings|browser|brave|chrome|"
    r"spotify|you ?tube|netflix|excel|word|video|songs?|playlist|screen|monitor|desktop|"
    r"telegram|whats ?app|gmail|outlook|claude|timer|reminder|task)\b", re.I)
# Something on the PC or in media: a household word beside it is a name, not a room request.
_MEDIA = re.compile(
    r"\b(?:spreadsheets?|sheets?|folders?|documents?|docs?|pdfs?|powerpoint|presentations?|"
    r"weather|forecast|gaanas?|ganas?|gaane|songs?|music|videos?|movies?|films?|series|"
    r"episodes?|podcasts?|radio|playlists?|apps?|sites?|websites?|links?|netflix|spotify|"
    r"you ?tube|chrome|brave|excel|word|outlook|gmail|whats ?app|telegram|drive)\b", re.I)
_OWN_WORDS = re.compile(r"\b(?:play|put on|search|google|look up|find|type|write|dictate|"
                        r"remind|note|add|draft)\b", re.I)


def _to_people(words: str) -> bool:
    m = _HOUSE.search(words)
    return bool(m) and not _OWN_WORDS.search(words) and not _ASKS.search(words) and \
        not _MEDIA.search(words) and \
        (m.group(0).lower().startswith(("send", "give", "bring", "get", "show", "can", "could",
                                        "please")) or not _ON_PC.search(words))


def sure_room(words: str) -> bool:
    """Is this surely said between people, or nothing at all? Only what needs no Claude to tell: a person addressed,
    "she said", a thing of the house and no more. Whatever is not certain is left to Claude (not_for_me)."""
    from . import brain, control_doubt, control_talk
    w = cm.plain(cm.after_name(words)).split()
    return len(w) < 2 or all(x in control_talk._FILL for x in w) or brain.talks_to_others(words) or \
        control_talk._PEOPLE.match(" ".join(w)) is not None or \
        _to_people(words) and not re.search(r"\w[,;.]\s+\w", words) and not control_doubt.like_close(words)
    #                               "silence it, someone's at the door"; "clothes calculator" is "close calculator"


# Whole requests that end in a word which mostly means more is coming: "turn wifi on".
_ENDS_SO = re.compile(r"\b(?:turn|switch|put) (?!on$|in$).+ on$|\b(?:sign|log)(?: me)? in$|^zoom in$", re.I)

# Actions that don't depend on the window in front, or look at the screen themselves: after
# he used the PC they go on; the others are decided again.
FRESH = frozenset("""web_search youtube_search youtube_play netflix_open spotify_play
spotify_resume open_app open_place whatsapp_open next_episode volume remember answer ask
audio_output wifi_connect theme screen_task ignore jarvis_shutdown add_task set_default
youtube_open timer routine credit spend""".split())
BESIDE = {"volume": None, "media": {"pause", "play", "mute", "unmute"}}
# Asked ahead: done beside a running task, as they touch no window.
BESIDE_TOOLS = frozenset("answer volume add_task timer spend credit".split())


def judge(text: str) -> cm.Request | None:
    """Do these words, on their own, clearly ask this PC for something? Used where there was
    no "Hey Jarvis", and to tell the small quick requests from the rest. Stricter than what
    runs after a wake word; Claude's own check (brain.has_evidence) still follows."""
    from . import brain, fastlane, split
    words = re.sub(r"^\W*(?:yeah|yes|yep|no|haan)\b\W+(?=\w)", "", cm.after_name(text), flags=re.I)
    t = cm.plain(words)
    if not t or cm._DONT.search(t) or _BUT_DONT.search(t) or brain.talks_to_others(words) or \
            _to_people(words):
        return None
    req = fastlane.parse(words)
    if req is not None and req.lane in ("volume", "mute", "pause", "play"):
        return cm.Request(("fast", req.lane, req.app, req.kind, req.value, req.direction),
                          quick=True, closed=turn.closed(words))
    from . import extras
    rule = extras.match(words)                   # "take a screenshot"
    if rule is not None:
        return cm.Request(("ask", rule[0]), window="?")
    choice = timing.lane_choice(words)
    if choice and "jarvis_shutdown" in choice:
        return None                              # only the whole words "shut down" (meaning)
    pw = passwords.request(words)
    if pw is not None:                           # "type my Netflix password": never Claude's
        return cm.Request(("password", pw["op"], pw["name"]), window="?")
    lead = split._LEAD.sub("", t).split()
    if choice or _GO.match(" ".join(lead)) or len(lead) <= 14 and _OURS.match(" ".join(lead)):
        return cm.Request(("ask", lead[0] if lead else t), window="?")
    if split._HINDI_END.search(words):
        return cm.Request(("ask", t.split()[-1]), window="?")
    if not lead or not (split.reads_as_request(words) or lead[0] in CLEAR and len(lead) > 1):
        return None
    if lead[0] in CLEAR or _ASKS.search(t) or \
            split._HINDI_ASK.search(words) and _ASKS.search(t):
        return cm.Request(("ask", lead[0]), window="?")
    return None


# "Open the second one, I mean ...": the rest is coming (not "what does this mean").
_GOES_ON = re.compile(r"\b(?:i mean|matlab|balki)$")

def doubts(text: str) -> bool:
    """Do these live words perhaps stop or correct what is running? Then its next step waits until they are read,
    also when that step could be undone. (One that can't waits for every sound of his: jarvis.control_floor.)"""
    if control_stop.read(text) or cm.meaning(text)[0] in ("correct", "stop"):
        return True
    end = " ".join(text.split()[-2:])            # "open it, no wait"
    return control_stop._WRITES.match(text) is None and control_stop.read(end) != ""


def unfinished(text: str) -> bool:
    return _more_s(text, smart=True) > 0


def _more_s(text: str, smart: bool = False) -> float:
    """How much longer to wait for the rest of these words."""
    if cm.plain(text) in ("exit", "quit"):
        return BARE_EXIT_S                   # "exit" ... "full screen": not "exit control mode"
    return 0.0 if _ENDS_SO.search(cm.plain(text)) else turn.extra(text, DANGLING, smart) or \
        (turn.LONG_EXTRA_S if _GOES_ON.search(cm.plain(text)) else 0.0)


# After these words a line can't be over yet.
_OPEN_END = re.compile(r"\b(?:the|a|an|my|and|or|with|some|aur|ya)$")


def _rest_s(text: str, talks: bool) -> float:
    """How long his silence may last before these live words are over. The conversation says itself when it got
    half an order (wait_for_rest), so only a line that can't end there gets more time."""
    if talks and len(cm.plain(text).split()) > 2 and not _OPEN_END.search(cm.plain(text)) and \
            not _GOES_ON.search(cm.plain(text)):
        return 0.0
    return _more_s(text)


def _esc_down() -> bool:
    return bool(ctypes.windll.user32.GetAsyncKeyState(0x1B) & 0x8000)


# ---- nothing he said in the room goes to jarvis.log -------------------------------------------

def _hidden(v):
    if isinstance(v, (bool, int, float, np.number)) or v is None:
        return v
    return "[hidden]"


class _Hide(logging.Filter):
    """On the log's handlers while control mode is on: every text in a line becomes
    [hidden] (numbers stay), and an error keeps its type and place, not its message."""

    def filter(self, record: logging.LogRecord) -> bool:
        if getattr(record, "control_hidden", False):
            return True
        record.control_hidden = True
        a = record.args
        if isinstance(a, dict):
            record.args = {k: _hidden(v) for k, v in a.items()}
        elif a:
            record.args = tuple(_hidden(v) for v in a)
            try:
                record.getMessage()
            except Exception:                    # a number format on a hidden text
                record.args = ()
        if record.exc_info and record.exc_info[0] is not None:
            kind, _, tb = record.exc_info
            record.exc_text = "".join(traceback.format_tb(tb)) + kind.__name__
            record.exc_info = None
        return True


# ---- one utterance ------------------------------------------------------------------------

# What follows is a title, a name or his own words: heard by every recogniser there is.
_NAMED = re.compile(r"\b(?:play|put on|watch|listen|search|google|look up|find|type|write|"
                    r"send|message|text|call|e?mail|remind|remember|note|add|password)\b", re.I)


TOO_LONG = "Too long, say it again."
FINAL_S = 1.0          # so long for the cloud's final text before nothing more is asked ahead
RECOMMITS = 3          # he went on so often after a breath: then its text is asked for at the end, as before


class _Ahead(early.Early):
    """Claude asked in his first short pause (jarvis.early), for one utterance of control
    mode. It does nothing itself; its monthly cap on unused answers holds here too."""
    WAY = realtime.Way({"prepare", "ask_early"})

    def __init__(self, app, wake: bool, times=None):
        super().__init__(app, self.WAY, times=times)
        self.wake = wake
        self.hearing = False             # Listener._finish ends its listen, not the request
        self.pc_sound = False            # the PC played something as he spoke
        self.waited = False              # it stood behind a task: the screen has changed
        self.talk = getattr(getattr(app, "control", None), "talk", None)
        self.flight = None               # the conversation's answer, asked ahead

    def _sure(self, text: str) -> bool:
        return self.wake or judge(text) is not None

    def enough(self, english, other):
        """Both local hearings say the same plain request: nothing more to wait for
        (measured 2026-12-22: the Hindi pass took 1.1 s of every command). A request that
        carries a name or his own words still gets every hearing."""
        return early.same_words(english, None, other, None) and not _NAMED.search(english) \
            and not unfinished(english) and (
                judge(english) is not None or
                self.talk is not None and self.app.control is not None and
                self.app.control.gate(english))

    def _hearings(self, job, english, partial, live):
        text, alt, guess = super()._hearings(job, english, partial, live)
        if self.talk is not None:                # it gets his words whole
            text, alt, guess = (cm.after_name(t) if t else t for t in (text, alt, guess))
        else:
            text, alt, guess = (cm.request_in(t) if t else t for t in (text, alt, guess))
        return text, alt, guess if live is not None else None

    def _allowed(self, text) -> bool:
        """An early ask counts against its own 20 a minute and 300 a session, after "Hey
        Jarvis" too; without it, also against the month's Rs 60. Refused: no early start,
        the command itself still runs."""
        c = self.app.control
        return c is None or c.may_ask_early(self.wake)

    def _booked(self, p) -> None:
        c = self.app.control
        if not self.wake and c is not None:
            c.month.add(p.usd)

    def _talks(self, text, alt) -> bool:
        """Do these words go to the conversation, as far as can be told now?"""
        from .agent import allowed_ahead
        t, c = self.talk, self.app.control
        stop = self.app.cfg.get("general", {}).get("stop_word", "terminate")
        return not (c is None or t.permit.waits or t.private(text, alt) or
                    commands.stop_in_request(text, stop) or allowed_ahead(text) or
                    cm.meaning(text)[0] in ("end", "shut_down", "stop", "clear", "pause") or
                    c.session.runs() and cm.full_stop(text) != "" or
                    cm.meaning(text)[0] == "resume" and c.session._held() or
                    not (self.wake or c.gate(text)) or t.fixed(text, alt) or
                    t.local(text, alt) is not None)

    def ask(self, text, alt=None):
        """The conversation's answer to these words: the one on its way, else a new one.
        None: not asked ahead."""
        t = self.talk
        with self._lock:
            f = self.flight
            if t.conv.fits(f, text):
                return f
            if self._dropped or not self._allowed(text):
                return None
            self.flight = t.conv.ahead(t.said(text, {"alt": alt, "no_wake": not self.wake,
                                                     "pc_sound": self.pc_sound}),
                                       t.now())
        if f is not None:
            f.drop()
        return self.flight

    def _prepare(self, job, text, alt) -> None:
        if self.talk is None:
            return super()._prepare(job, text, alt)
        if not (self._stale(job) or self._settled):
            self.ask(text, alt)

    def _lane(self, text, alt):
        from . import extras
        if self.talk is not None:
            return "brain" if self._talks(text, alt) else "local", None, None
        if self.app._extras_on() and extras.match(text, alt) is not None:
            return "local", None, None       # a fixed phrase: Claude won't be asked
        return super()._lane(text, alt)

    def take(self, text, meta, cancel=None):
        got = super().take(text, meta, cancel)
        if got is not None and self.waited and got[0] not in FRESH:
            return None                  # decided on what was in front then
        return got

    def final(self, live, partial: str) -> None:
        """The cloud's final text comes while he is still given time to go on: is it other than what Claude was asked
        in the short pause, Claude is asked again now and not after that time. The same when nothing had been heard in
        that pause (no live text yet, no Whisper: 2 of 6 orders lost 0.6 s, his PC, 25 Dec 2026)."""
        job = {"round": self._round}

        def go():
            if not live.wait(FINAL_S) or live.error is not None or self._stale(job) or self._closed:
                return
            text = after_wake(live.text or "")[0]
            if text and not self.talk.conv.fits(self.flight, cm.after_name(text)):
                alt = after_wake(partial)[0] or None
                self._decide(job, cm.after_name(text), cm.after_name(alt) if alt else None, None)
        if self.talk is not None:
            threading.Thread(target=go, daemon=True, name="control-final").start()

    def drop(self, why: str = "") -> None:
        if not self.hearing:
            super().drop(why)
            if self.flight is not None:
                self.flight.drop()               # what was asked and not used

    def beside(self, text: str, alt: str | None) -> tuple | None:
        """For a request that waits: its action, when that needs no window. May ask
        Claude, on this thread."""
        from . import extras
        if self.app._extras_on():
            hit = extras.match(text, alt)
            if hit is not None:
                return hit if hit[0] in BESIDE_TOOLS else None
        kind, hit, _ = self._lane(text, alt)
        if kind != "brain":
            return hit if hit is not None and hit[0] in BESIDE_TOOLS else None
        p = self._asked(text, alt)
        if p is None:
            self._prepare({"round": self._round}, text, alt)
            p = self._asked(text, alt)
        if p is None or not p.done.wait(early.GIVE_UP_S) or p.out is None or \
                p.out[0] not in BESIDE_TOOLS:
            return None
        p.taken = True
        self._count(p)
        return p.out

    def _asked(self, text, alt):
        return next((p for p in reversed(self._preps)
                     if early.same_words(text, alt, p.text, p.alt)), None)


class _Said:
    """One piece of speech while it is being said."""

    def __init__(self, uid: int, wake: bool, stream):
        self.uid, self.wake, self.stream = uid, wake, stream
        self.born = time.monotonic()
        self.at = self.end = self.born
        self.began: float | None = None          # no later than his first sound: an "allowed" counts only
        #                                          for a question that was in the box by then
        self.audio: list = []
        self.raw: list = []
        self.aec = False
        self.speech_at: int | None = None        # block where speech started
        self.quiet_since: float | None = None
        self.partial = ""
        self.sound = 0                           # blocks with PC sound
        self.pc_sound = False
        self.elsewhere = ""
        self.quiet = float("inf")                # so long nobody had spoken before it (s)
        self.let_in = False                      # nobody here can place it: Claude may tell (_maybe_his)
        self.room_voice = False                  # over PC sound: it came from the room
        self.stop_only = False                   # only his stop word is listened for
        self.allows = False                      # the live words were a plain "allowed, allowed" (control_tier)
        self.wanted = wake                       # may go to the cloud
        self.dead = False
        self.box = False                         # its words show in the box
        self.voice = self.wake_s = 0.0
        self.meta: dict = {}
        self.clip = self.check = None            # an unsure wake: its sound and its check
        self.pause_only = False
        self.live = None
        self.committed, self.recommits = False, 0    # its final text was asked for; how often he went on after that
        self.fed = False
        self.times = None
        self.ahead: _Ahead | None = None         # Claude, asked before he has finished
        self.leaves = False                      # an order and then the exit
        self.doubts = False                      # a "wait" or "no" in it: any next step waits until it is read
        self.meant: str | None = None            # what it is for a step that waits (jarvis.control_floor)
        self.front0: dict | None = None          # the front window when his speech started

    def spoken(self) -> np.ndarray:
        return np.concatenate(self.audio[self.speech_at or 0:]) if self.audio else \
            np.zeros(0, np.float32)


class _Quiet:
    """A box that shows nothing (what the hearing code shows belongs to one command)."""

    def __getattr__(self, name):
        def nothing(*a, **k):
            done = threading.Event()
            done.set()
            return done
        return nothing


class _Later:
    """The voice log for one utterance: saved only once it proved to be a command."""

    def __init__(self, real):
        self.real, self.kept = real, None

    def new_id(self):
        return self.real.new_id()

    def save(self, cid, audio, info, **k) -> None:
        if info.get("dropped") is None:
            self.kept = ((cid, audio, info), k)

    def keep(self) -> None:
        kept, self.kept = self.kept, None
        if kept is not None:
            try:
                self.real.save(*kept[0], **kept[1])
            except Exception:
                log.exception("voice log failed")


class _Metered:
    """Scribe with its seconds counted against control mode's own limits."""

    def __init__(self, scribe, meter: cm.Meter):
        self._scribe, self._meter = scribe, meter

    def __getattr__(self, name):
        return getattr(self._scribe, name)

    def begin(self, audio, *a, **k):
        self._meter.sent(len(audio) / RATE)
        return self._scribe.begin(audio, *a, **k)

    def transcribe(self, audio, *a, **k):
        self._meter.sent(len(audio) / RATE)
        return self._scribe.transcribe(audio, *a, **k)


class _Ears:
    """The app as Listener._finish sees it: the hearing engines are the real ones, and the
    words come back here instead of running."""
    follow_up = None

    def __init__(self, control: "ControlLive"):
        self._control, self.got, self.ended = control, None, None

    def __getattr__(self, name):
        return getattr(self._control.app, name)

    @property
    def scribe(self):
        c = self._control
        sc = getattr(c.app, "scribe", None)
        return _Metered(sc, c.meter) if sc is not None and c.may_send() else None

    @property
    def whisper(self):
        return getattr(self._control.app, "whisper", None)

    def handle(self, text, meta=None) -> None:
        self.got = (text, dict(meta or {}))

    def wake_ended(self, said_nothing: bool) -> None:
        self.ended = said_nothing

    def cancel_follow_up(self) -> None:
        pass

    def command_in_flight(self, gen) -> None:
        pass

    def command_dropped(self, gen) -> None:
        pass


class _Voice:
    """The listener as jarvis.early's voice check sees it."""

    def __init__(self, voice, wake_voice: float):
        self.voice, self._wake_voice = voice, wake_voice


class _View:
    """The listener as Listener._finish sees it for one utterance: its own state, the real
    listener's recognisers and locks."""

    def __init__(self, lis, u: _Said):
        self._lis = lis
        self._gen = u.uid
        self._wake_meta, self._wake_clip, self._wake_check = u.meta, u.clip, u.check
        self._follow, self._pause_only = False, u.pause_only
        self._wake_voice, self._wake_s = u.voice, u.wake_s
        self._live_flight, self._relisten_gen, self._follow_request = u.live, None, None
        self._hide_at, self._reset_due, self.state = 0.0, False, "busy"
        self.overlay, self.learner = _Quiet(), None
        self.voicelog = _Later(lis.voicelog) if lis.voicelog is not None else None
        self.said_wake = False

    def __getattr__(self, name):
        return getattr(self._lis, name)

    def _after_last_wake(self, text, alt, hindi):
        self.said_wake = after_wake(text)[1]
        return Listener._after_last_wake(text, alt, hindi)


class _Run:
    """One run of a task, as the app knows it (its generation, app._superseded)."""

    def __init__(self, task: cm.Task):
        self.task, self.gen, self.dropped, self.paused = task, task.gen, False, False
        self.line = ""                           # a step that can't be taken back, while it is done
        self.added_s = 0.0                       # so long its steps have waited for what he may add (_adding)
        self.stop = threading.Event()            # set with `dropped`, for one beside the task
        self.stop_at = 0.0                       # when his "terminate" or "stop" was recognised


class _Info:
    """What the hearing of a request leaves for carrying it out."""

    def __init__(self, meta: dict, voicelog: _Later | None, times):
        self.meta, self.voicelog, self.times = meta, voicelog, times


# ---- the mode -------------------------------------------------------------------------------

class ControlLive:
    def __init__(self, app, listener: Listener):
        self.app, self.lis = app, listener
        self.cfg = {**cm.DEFAULTS, **(app.cfg.get("control_mode") or {})}
        control_tier.set_from(self.cfg)
        log.info("control mode: it asks %s", "only what can't be undone" if control_tier.few() else "carefully")
        self.session = cm.Session(judge, unfinished, self.cfg)
        self.meter = cm.Meter(self.cfg, self._spent_before())
        self.ended = False
        self.elsewhere = ""                      # "call" or "game" (control-tick)
        self._uid = 0
        self._u: _Said | None = None
        self._tail: deque = deque(maxlen=LOOK_BACK)
        self._heard_at = self._stepped = -1e9    # when the newest block was spoken; when it was dealt with
        self._next_is_his = False                # the last words ended with "Hey Jarvis"
        self._skip = False                       # the rest of these words, up to a silence
        self._long = False                       # he talks on and on: only "exit" counts
        self._reading = False                    # a result is up for him to read
        self._his: set[int] = set()              # utterances after "Hey Jarvis", not heard yet
        self._ear: queue.Queue = queue.Queue()
        self._hearing: _Said | None = None       # the one whose words are being found out
        self._go = threading.Event()             # a task may be waiting
        self._over = threading.Event()
        self._lock = threading.Lock()            # the runs and the app's stop event
        self._runs: dict[int, _Run] = {}
        self.running: _Run | None = None
        self._note_until = 0.0
        self._stopped_at = -1e9
        self._ctx_at = -1e9
        self._said_local = False                 # told him once that the limit is reached
        self._asked = False                      # the app waits for an answer
        self._asked_at = self._warm_at = -1e9    # his last request; Claude's connection
        self._quiet = None                       # the short pause detector (jarvis.turn)
        self._ahead: dict[int, _Ahead] = {}      # by utterance, until its task is over
        self._recent: deque = deque(maxlen=REMEMBER)     # what he asked for and what came of it
        self._threads: list[threading.Thread] = []
        self._asks: deque = deque()              # when Claude was asked without a wake word
        self._asks_all = 0
        self._early_asks: deque = deque()        # early asks, counted apart
        self._early_all = 0
        self.month = early.NoWake()              # Claude without a wake word, this month
        self._hide = _Hide()
        self._handlers: list = []
        self.floor = control_floor.Floor()       # his speech from its first sound until it is read
        self._hinted = False                     # "Say Hey Jarvis first" was shown
        self._live = threading.local()           # .on: these are live words, more may come; .said: whose words
        self._spoke_end = -1e9                   # when somebody last spoke
        self._room = 0                           # lines in a row that weren't for Jarvis after all
        self._unsure_run = False                 # what runs now may be talk in the room
        from .control_talk import Talk
        self.talk = Talk.make(app, self)         # the conversation, or None: today's path
        if self.talk is not None:
            self.session.gate, self.session.room = self.gate, sure_room
            self.talk.conv.door = self.door
            self.talk.conv.first = self.first_step
            self.talk.conv.queued = self.more_waits
            self._working, self.talk.working = self.talk.working, self._working_on

    def gate(self, text: str) -> bool:
        """May these words be for Jarvis (jarvis.control_talk.for_jarvis)? A line that nobody here can place
        goes to Claude too, once it is over: while he still talks it may be the start of a long one."""
        from .control_talk import for_jarvis
        return for_jarvis(text, self.running is not None and not self._unsure_run or self.talk.recent(), judge,
                          self.talk.names) or \
            not getattr(self._live, "on", False) and (self.talk.maybe(text) or self._maybe_his(text))

    def _maybe_his(self, text: str) -> bool:
        """Clear words in a quiet PC's room that no rule can place: Claude is asked, unless the room just talks on."""
        u = getattr(self._live, "said", None)
        if u is None or u.pc_sound or u.elsewhere or u.stop_only or self.app.is_away() or sure_room(text):
            return False
        if not u.let_in:
            n = 0 if u.quiet >= ROOM_OVER_S else self._room
            u.let_in = u.quiet >= ROOM_WAITS[min(n, len(ROOM_WAITS) - 1)]
        return u.let_in

    def _placed(self, words: str, entry: dict, before: float | None) -> None:
        """What came of these words. before: no rule was sure of them, and this is when he last ordered something.
        A remark of Claude's on words that ask nothing doesn't prove that they were for it, so it opens no two minutes
        in which everything counts."""
        came = str(entry.get("outcome") or "")
        if not came or came.startswith("ignored"):
            return
        if before is not None and came.startswith("answered") and not control_meant.only_asks(words):
            self.talk.last_at = before
        else:
            self._room = 0

    def _wants_live(self, u: "_Said", text: str) -> bool:
        self._live.on = True
        try:
            return self.session.wants(self._heard(u, text))
        finally:
            self._live.on = False

    def start(self) -> None:
        try:
            self._start()
        except BaseException:
            self.end(quiet=True)                 # never leave CONTROL_ON or the mode half on
            raise

    def _start(self) -> None:
        app, lis = self.app, self.lis
        self.session.hear(cm.Heard("open control mode", 0.0, 0.0, wake=True))
        self._handlers = list(log.handlers)
        for h in self._handlers:
            h.addFilter(self._hide)
        app.control = self
        passwords.CONTROL_ON = True              # the full password guard is for this mode
        progress.set_hold(self._hold)
        self._steady("Control mode is on")
        self._asked_at = time.monotonic()
        try:
            from .listener import _path
            self._quiet = turn.make_quiet(_path("models/silero_vad.onnx"), RATE)
        except Exception:
            log.exception("control mode: no short pause detector; Claude is asked later")
        self._hold_hindi(True)
        for name, fn in (("control-ear", self._ear_loop), ("control-work", self._work_loop),
                         ("control-tick", self._tick_loop)):
            t = threading.Thread(target=fn, daemon=True, name=name)
            self._threads.append(t)
            t.start()
        lis.control = self                       # from its next idle block on
        if self.talk is not None:
            self.talk.start()
        log.info("control mode on")

    def end(self, quiet: bool = False) -> None:
        """"Exit control mode", "shut down", or Jarvis is going off. Never waits."""
        with self._lock:
            if self.ended:
                return
            self.ended = True
            self._left_by_order = self.session.leaving
        try:                                     # first: a raise below can't leave these to run
            run = self.running
            if run is not None:
                self._cancel(run.gen)
            self.app._pending = None
            self.app.follow_up = None
        except Exception:
            log.exception("control mode: cancelling what was pending failed")
        try:
            self._do(self.session.close(), closing=True)
        except Exception:
            log.exception("control mode: closing the session failed; leaving anyway")
        finally:                                 # whatever fails: out, and listening again
            self.lis.control = self.app.control = None
            passwords.CONTROL_ON = False
            self.lis._reset_due = True
            self._over.set()
            self._go.set()
            self._ear.put(None)
            progress.set_hold(None)
        try:
            self._tidy(quiet)
        except Exception:
            log.exception("control mode: tidying up failed")
        log.info("control mode off: %d not for Jarvis, %.0f s sent to ElevenLabs",
                 self.session.ignored, self.meter.seconds)

        def last_words() -> None:                # the log hides texts until they are done
            for t in self._threads:
                t.join(60)
            for h in self._handlers:
                h.removeFilter(self._hide)
        threading.Thread(target=last_words, daemon=True, name="control-end").start()

    def _tidy(self, quiet: bool) -> None:
        if self.talk is not None:
            self.talk.clear_box()
            self.talk.end()
        self._steady(None)
        self._close(self._u)
        self._hold_hindi(False)
        for a in list(self._ahead.values()):
            a.drop_soon()
        if self._asked:
            self._asked = False
            self._later(self.app.cancel_follow_up)
        else:
            Listener._ended_later(self.app, said_nothing=False)     # sound back up
        if not quiet:
            did = getattr(self.talk, "last_line", "") if self._left_by_order else ""
            self.lis.overlay.message(
                f'Control mode ended before "{self._first}" was done.' if self._left_by_order and self._first and not did
                else f"{did} Control mode is off.".strip(), status="Jarvis")
            t = threading.Timer(NOTE_S, self.app._hide_if_idle)
            t.daemon = True
            t.start()

    def _hold_hindi(self, on: bool) -> None:
        """The Hindi hearing stays loaded: loading it for one request took 1.5 s."""
        wh = getattr(self.app, "whisper", None)
        if getattr(wh, "hindi_on_demand", False):
            wh.hold_hindi = on
            if on:
                wh.want_hindi("control mode is on")

    # ---- money ----

    @staticmethod
    def _spent_before():
        """Today's ElevenLabs spend when the session began; 0 once the day has changed."""
        from . import spend
        day, usd = time.strftime("%Y-%m-%d"), 0.0
        try:
            usd = float(spend.summarize({"period": "today"}, api="elevenlabs")["apis"]
                        .get("elevenlabs", {}).get("usd", 0.0))
        except Exception:
            log.debug("control mode: couldn't read today's spend", exc_info=True)
        return lambda: usd if time.strftime("%Y-%m-%d") == day else 0.0

    def may_send(self) -> bool:
        if getattr(self.app, "dry_run", False) or self.ended:
            return False
        if self.meter.may():
            return True
        if not self._said_local:
            self._said_local = True
            self._steady("Control mode is on (hearing on this PC)")
            self._note("Control mode's ElevenLabs limit is reached, so I hear on this PC now.")
        return False

    # ---- LISTEN: the mic thread ----

    def step(self, x: np.ndarray) -> None:
        """One mic block while the listener is idle. An error here must never look like a
        broken microphone (Listener._run turns Jarvis off for that): the mode ends."""
        try:
            self._step(x)
        except Exception:
            log.exception("control mode: an error on the mic thread; it ends")
            self.end()

    def _step(self, x: np.ndarray) -> None:
        """One block of the microphone. After a stall the blocks come late and all at once: `_heard_at` is
        when this one was spoken, not when it is read."""
        now, block = time.monotonic(), len(x) / RATE
        waited = now - self._stepped > block / 2           # nothing was left to read
        self._heard_at = now if waited else min(now, self._heard_at + block)
        try:
            self._block(x, now)
        finally:
            self._stepped = time.monotonic()

    def _block(self, x: np.ndarray, now: float) -> None:
        lis = self.lis
        raw = lis._raw_block
        self._tail.append((x, x if raw is None else raw, raw is not None))
        before = self._u
        lis._idle_step(x)                        # "Hey Jarvis" -> woke()
        if self.ended:
            return
        taken = lis.pc_sound.mic_taken() if hasattr(lis.pc_sound, "mic_taken") else None
        if taken or lis._watching:
            # He dictates to another app, or Jarvis's own dictation runs: not for Jarvis.
            self._drop(self._u)
            return
        if self._something():
            lis._check_stop(now)                 # his trained "terminate" -> stop_word()
        lis.vad.accept_waveform(x)
        speaking = bool(lis.vad.is_speech_detected())
        while not lis.vad.empty():
            lis.vad.pop()
        u = self._u
        if u is not None and u is not before and u.wake:
            return                               # this block ends "Hey Jarvis"
        if not speaking:
            self._skip = self._long = False
        playing = bool(lis.pc_sound.playing())
        if self._next_is_his and u is None:
            self._next_is_his = False
            u = self._open(wake=True)
            u.meta = {"strong": False, "unsure": False}
        if u is None and speaking and not self._skip:
            u = self._open_free(playing)
            if u is not None:
                for b in list(self._tail)[:-1]:
                    self._take(u, *b)
                    if self._quiet is not None:
                        self._quiet.feed(b[0])
                u.speech_at = 0
                u.began = self._heard_at - ONSET_S
                self._mark(u, "speech")
                try:                             # the front window as he begins (no wake word)
                    from . import wincontrol
                    u.front0 = wincontrol.front_start()
                except Exception:
                    u.front0 = None
        if u is not None:
            self._listen(u, x, speaking, playing, now)

    def _open(self, wake: bool) -> _Said:
        self._uid += 1
        u = self._u = _Said(self._uid, wake, self.lis.online.create_stream())
        u.elsewhere = self.elsewhere
        if self._quiet is not None:
            self._quiet.reset()
        if timing.enabled():
            u.times = timing.Times()             # `wake`: now, or the start of his words
            u.times.add("control", 1)
        if wake:
            self._his.add(u.uid)
            self.floor.begin(u.uid, u)           # "Hey Jarvis" itself: also over music and in a call
        return u

    def _takes_floor(self, u: _Said, now: float, speaking: bool) -> None:
        """From his first sound on. Over the PC's own sound only a voice that the room has more of than the PC
        explains: a song or a video holds nothing."""
        if not self.floor.has(u.uid) and speaking and (
                not (u.stop_only or u.pc_sound) or
                (self._from_room() if u.pc_sound or u.sound else u.elsewhere == "call")):
            self.floor.begin(u.uid, u)
        if speaking:
            self.floor.spoke(u.uid, now)
        elif u.quiet_since == now:               # noticed after a silence of this length: that was the end
            self.floor.over(u.uid, now - float(self.lis.stt.get("min_silence", 0.5)))

    def _settled(self, u: _Said) -> None:
        """What he said is read, or dropped: what waited for it goes on, is asked, or was stopped."""
        if getattr(u, "leaves", False):
            self.session.leaving = True          # however the finished words were heard
        if not self.floor.has(u.uid):
            return
        meant = u.meant
        if meant is None:
            # Never read as a whole. In a call and over sound only the live words are there, and only a stop in them counts.
            words = after_wake(u.partial)[0].strip()
            meant = "" if not words or u.stop_only and u.elsewhere and not doubts(words) else "?"
        self.floor.settle(u.uid, meant)

    def _order_first(self, u: _Said, text: str) -> bool:
        """An order stands before the exit, and it can be taken: not in a call or over sound without "Hey Jarvis"."""
        return self.talk is not None and not (u.stop_only or u.elsewhere) and (u.wake or not u.pc_sound) and \
            cm.order_first(text, judge) != ""

    def _leave_if_done(self) -> bool:
        """He said out behind an order: now, when that is over, nothing waits for his answer and he isn't speaking."""
        t = self.talk
        if not self.session.leaving or not self.session.idle() or self.running is not None or self.floor.open() or \
                t is not None and (t.permit.waits or t.conv.waits()):
            self._idle_seen = 0
            return False
        self._idle_seen += 1
        if self._idle_seen < 3:                  # the next one may be just starting
            return False
        self.end()
        return True

    _idle_seen, _left_by_order, _first = 0, False, ""

    def _open_free(self, playing: bool) -> _Said | None:
        """Speech without "Hey Jarvis". Over PC sound or in a call only "exit control mode"
        and, while a task runs, his stop word are listened for. Away mode ("I'm leaving"):
        the same, as it ignores "Hey Jarvis" too. In a game only while a task runs."""
        run = self.session._run_until is not None
        if self._long or (playing and not run and not self._may_allow()) or self.elsewhere or self.app.is_away():
            if self.running is None and self.elsewhere == "game":
                return None
            u = self._open(wake=False)
            u.stop_only = True
            return u
        u = self._open(wake=False)
        if self.talk is not None:
            self._later(self.talk.ready if self.talk.recent() else self.talk.read_names)
        if time.monotonic() - self._asked_at < RECENT_S:
            self._connect(u)                     # nothing is sent before it reads as a request
        return u

    def _may_allow(self) -> bool:
        """Does a step wait that a plain "allowed" is enough for? Then it is listened for, over the PC's sound too."""
        t = self.talk
        return control_tier.few() and t is not None and t.permit.waits and not allow.grave(t.permit.done.step if t.permit.done else None)

    def _allowed_it(self, u: _Said, *heard) -> bool:
        """He said "allowed" to the step that waits, and one hearing of this PC caught it: that is enough, and
        nobody else is asked. Over the PC's own sound it takes a voice in the room, or the word twice."""
        if not self._may_allow() or u.elsewhere or u.check is not None or self.app.is_away():
            return False
        n = control_tier.quick(*heard) or 2 * u.allows
        if not n or u.pc_sound and n < 2 and not (u.wake or u.room_voice):
            return False
        log.info("control mode: \"allowed\" was heard on this PC (PC sound %s)" % ("on" if u.pc_sound else "off"))
        info = _Info(dict(u.meta, alt="allowed", front0=u.front0, said_at=u.at if u.began is None else u.began,
                          room_voice=True, pc_sound=False), None, u.times)
        u.meant = ""
        self._do(self.session.hear(replace(self._heard(u, "allowed", "allowed", info), pc_sound=False)))
        return True

    def _take(self, u: _Said, x, raw, aec: bool) -> None:
        if not u.stop_only:
            u.audio.append(x)
            u.raw.append(raw)
            u.aec = u.aec or aec
        u.stream.accept_waveform(RATE, x)

    def woke(self, voice: float, wake_s: float, pause_only: bool, quiet: bool) -> None:
        """"Hey Jarvis" (Listener._begin): the next words are his. Nothing is cancelled,
        cleared or restarted."""
        lis, old = self.lis, self._u
        unsure = bool(lis._unsure)
        if lis.learner is not None:
            lis.learner.outcome(None)            # what follows says nothing about the wake
        if old is not None and unsure and not old.stop_only and \
                (old.wake or not lis.pc_sound.playing()):
            # His own words set the trained model off, or a room that is heard anyway.
            lis._on_wake_yes = None
            return
        if old is not None:
            self._cut(old)
        lis.vad.reset()
        u = self._open(wake=True)
        u.voice, u.wake_s, u.pause_only = voice, wake_s, pause_only
        u.meta, u.clip = dict(lis._wake_meta), lis._wake_clip
        lis._pause_only = pause_only
        lis._check_wake(_Ears(self))             # unsure: did the clip say "Hey Jarvis"?
        u.check, lis._wake_check = lis._wake_check, None
        u.wanted = u.check is None
        u.box = not (pause_only or quiet or u.check is not None)
        if u.box:
            lis.overlay.listening(None)
        self._read_context()                     # also during a task: the question sees the screen
        if not pause_only:
            self._connect(u)                     # _feed sends only once the wake is sure
        if u.wanted:
            self._warm()

    def _warm(self) -> None:
        """Claude's connection is ready before the question comes; free."""
        warm, now = getattr(self.app.brain, "warm", None), time.monotonic()
        if warm is not None and now - self._warm_at > WARM_S:
            self._warm_at = now
            warm()

    def _read_context(self) -> None:
        if self.talk is not None:
            return self._later(self.talk.ready)
        read = getattr(self.app, "prefetch_context", None)
        if read is not None:
            self._ctx_at = time.monotonic()
            read()

    def _cut(self, u: _Said) -> None:
        """"Hey Jarvis" came during `u`: the words before it are their own request, if they
        make one."""
        self._u = None
        words = re.split(r"\b(?:hey|hi|ok|okay)?\W*jarvis\b", u.partial, flags=re.I)[0].strip()
        n = int(WAKE_WORDS_S * RATE / BLOCK)
        said = self._heard(u, words)
        if u.stop_only or u.speech_at is None or not words or len(u.audio) <= n + 3 or \
                not (u.wake or self.session.wants(said)):
            u.meant = "?" if words else ""
            self._settled(u)
            self._close(u)                       # the sound stays down for his next words
            return
        u.audio, u.raw, u.partial = u.audio[:-n], u.raw[:-n], words
        if u.live is not None:                   # it has "Hey Jarvis" in it: hear this again
            u.live.cancel("cut by Hey Jarvis")
            u.live, u.fed, u.committed = None, False, False
        if u.ahead is not None:
            u.ahead.drop_soon()
            u.ahead = None
        self._hand_over(u, words)

    def _heard(self, u: _Said, text: str, alt: str = "", info=None) -> cm.Heard:
        self._live.said = u                      # the gate is asked about these words next, on this thread
        return cm.Heard(text, u.at, u.end, alt=alt, uid=u.uid, wake=u.wake,
                        pc_sound=u.pc_sound, elsewhere=u.elsewhere, info=info)

    def _listen(self, u: _Said, x, speaking: bool, playing: bool, now: float) -> None:
        lis = self.lis
        if u.check is not None and not self._checked(u, playing):
            return
        self._take(u, *self._tail[-1])
        u.sound = u.sound + 1 if playing else 0
        if playing and (u.wake or len(u.audio) <= LOOK_BACK + 1) or u.sound >= SOUND_BLOCKS:
            u.pc_sound = True
        u.elsewhere = u.elsewhere or self.elsewhere
        if speaking:
            if u.speech_at is None:
                u.speech_at = max(0, len(u.audio) - LOOK_BACK)
                u.at = max(u.born, now - ONSET_S)
                u.began = min(u.at, self._heard_at - ONSET_S)
                self._mark(u, "speech")
                try:                             # the front window as he begins (own thread)
                    from . import wincontrol
                    u.front0 = wincontrol.front_start()
                except Exception:
                    u.front0 = None
            u.quiet_since = None
        elif u.speech_at is not None and u.quiet_since is None:
            u.quiet_since = now
            u.room_voice = u.pc_sound and self._from_room()
            self._mark(u, "speech_end", last=True,
                       at=now - float(lis.stt.get("min_silence", 0.5)))
        self._takes_floor(u, now, speaking)
        while lis.online.is_ready(u.stream):
            lis.online.decode_stream(u.stream)
        text = lis.online.get_result(u.stream).strip()
        if text and text != u.partial:
            if not u.partial:
                u.quiet = u.at - self._spoke_end
            u.partial, u.end = text, now
            self._spoke_end = now
            if u.times is not None:
                u.times.live(text)
            u.leaves = cm.leaves(text, judge) and self._order_first(u, text)
            if u.leaves:                         # his finished words: the order, then out
                self._first, self.talk.last_line = cm.order_first(text, judge), ""
            elif cm.leaves(text, judge):
                dropped = cm.exit_lead(text, judge)
                self.end()                       # now, whatever plays or runs
                if dropped:                      # said just before the exit: say it wasn't done
                    self._note(f"Control mode ended before \"{dropped}\" was done.")
                return
            says = commands.says_stop if u.stop_only else commands.stop_in_request
            if says(text, lis.stop_word) and (self._something() or u.wake):
                self.stop_word()
                return
            if u.pc_sound and not u.stop_only and self._may_allow() and control_tier.ends_twice(text):
                u.allows, self._u = True, None       # a video talks on: there is no end of his words to wait for
                self._mark(u, "end")
                self._hand_over(u, text)
                return
            u.doubts = u.doubts or doubts(after_wake(text)[0])
            if not u.stop_only:
                self._partial(u, text)
        self._feed(u)
        self._pause(u, x)
        self._commits(u)
        if u.box:
            lis.overlay.level(float(np.sqrt(np.mean(x * x))) * 12)
        if u.speech_at is None:
            if now - u.born > float(lis.stt.get("no_speech_timeout", 5.0)):
                self._drop(u, said_nothing=u.check is None)
            return
        limit = min(float(lis.stt.get("max_command", 15.0)), self.cfg["utterance_s"])
        long = now - u.born > limit
        if u.quiet_since is not None and \
                now - u.quiet_since >= max(_rest_s(u.partial, self.talk is not None), self._pause_s(u)) or long:
            self._long = self._long or long      # "exit control mode" may still come
            if u.stop_only or long and not u.wanted:
                self._not_taken(u, u.partial, "it was too long" if not u.stop_only else
                                "no \"Hey Jarvis\" in " + ("a " + u.elsewhere if u.elsewhere else
                                                          "away mode or over sound"))
                self._hint(u, playing)
                if long and not u.stop_only and self._meant(u):
                    self._note(TOO_LONG)         # said, not dropped silently
                self._drop(u)
                self.session.ignored += not u.stop_only
                return
            self._ended(u)

    def _from_room(self) -> bool:
        """The PC plays sound: did the microphone hear more than that (jarvis.loopback)?
        Only a clear yes counts; it decides about "allowed"."""
        echo = getattr(self.lis, "echo", None)
        if echo is None:
            return False
        try:
            room = echo.room_check()
            return room is not None and room.get("verdict") == "voice"
        except Exception:
            log.debug("control mode: no loopback check", exc_info=True)
            return False

    def _again(self) -> str:
        return f"I didn't catch that. Say \"{control_tier.ask_word()}\"." if self._may_allow() else ""

    def _missed(self, u: _Said, words: str) -> None:
        """He spoke while a step waits, and nothing was made of it: the box says so at once, so he isn't left guessing."""
        if words and not u.pc_sound and not u.elsewhere and len(words.split()) <= 3 and self._may_allow():
            self._note(self._again())

    @staticmethod
    def _not_taken(u: _Said, words: str, why: str) -> None:
        """Every piece of speech that is dropped leaves its reason and its kind in the log,
        never its words. (Made up here whole: _Hide blanks a log line's arguments.)"""
        n = len(str(words or "").split())
        if n:
            log.info(f"control mode: not taken: {why} ({n} words, {max(0.0, u.end - u.at):.1f} s, "
                     f"PC sound {'on' if u.pc_sound or u.sound else 'off'})")

    def _hint(self, u: _Said, playing: bool) -> None:
        """What reads as a request was not taken because the PC plays sound: say so, once."""
        if self.talk is None or self._hinted or not (playing or u.pc_sound) or u.elsewhere or \
                self.app.is_away() or judge(u.partial) is None:
            return
        self._hinted = True
        self._note("Say \"Hey Jarvis\" first while sound is playing.")

    def _offer(self, u: _Said, words: str) -> None:
        """A short line after a long silence isn't sent, but he sees that it was heard. Said again within a
        minute it goes to Claude. Its words are kept nowhere."""
        if self.talk is None or u.pc_sound or u.elsewhere or u.stop_only or self.app.is_away() or \
                not self.talk.late(words):
            return
        self.talk.offered_at = time.monotonic()
        self._note(f"Heard: \"{passwords.mask_live(words)}\". Say it again if you meant me.")

    @staticmethod
    def _meant(u: _Said) -> bool:
        """Dropped words that were for Jarvis, or read like it: worth saying so."""
        return u.wanted or u.wake or judge(u.partial) is not None

    def _partial(self, u: _Said, text: str) -> None:
        shown = after_wake(text)[0]
        if not u.wanted and u.check is None and not u.pc_sound and self._wants_live(u, text):
            u.wanted = u.box = True              # the free check: it reads as a request
            self._read_context()                 # what an early question sees
            self._connect(u)
            self._warm()
        if u.box and shown:
            self.lis.overlay.partial(passwords.mask_live(shown))

    def _checked(self, u: _Said, playing: bool) -> bool:
        """An unsure wake: did its clip say "Hey Jarvis"? False: dropped."""
        done, box = u.check
        if not done.is_set():
            return True
        if box.get("ok"):
            u.meta.update(unsure=False, wake_heard="yes")
            u.check, u.wanted = None, True
            if not u.pause_only:
                u.box = True
                self.lis.overlay.listening(None)
                self._connect(u)
            return True
        if not any(k in box for k in ("whisper", "scribe")):
            u.check = None                       # no answer at all: stays unsure, as today
            return True
        u.check = None
        self._his.discard(u.uid)
        if playing or u.pc_sound or u.elsewhere:
            self._drop(u)
            return False
        u.wake, u.meta, u.clip = False, {}, None     # a quiet room: words like any other
        if u.partial:
            self._partial(u, u.partial)
        return True

    def _pause(self, u: _Said, x) -> None:
        """His first short pause: Claude is asked now, on another thread. If he goes on, or
        the final words differ, that answer is not used."""
        if self._quiet is None or u.stop_only:
            return
        quiet = self._quiet.feed(x)
        if u.speech_at is None or not u.wanted or u.check is not None or u.pause_only:
            return
        if u.ahead is None:
            u.ahead = self._new_ahead(u)
            if u.ahead is None:
                return
            if self.talk is not None and not u.wake:
                self._later(self.talk.ready)     # what is open, as Claude will be told
        if quiet is None:
            u.ahead.talking()
        else:
            u.ahead.quiet(u.spoken, u.partial, u.live if u.fed else None)

    def _new_ahead(self, u: _Said) -> "_Ahead | None":
        app, who = self.app, self.lis.voice if hasattr(self.lis, "voice") else None
        if getattr(app, "dry_run", False) or app._pending or not early._voice_ok(
                _Voice(who, u.voice)):
            return None
        a = _Ahead(app, u.wake, u.times)
        a.pc_sound = bool(u.pc_sound)
        return a

    # ---- the cloud ----

    def _connect(self, u: _Said) -> None:
        """Opens the realtime hearing for this utterance (its own thread connects)."""
        sc = getattr(self.app, "scribe", None)
        if u.live is not None or sc is None or not getattr(sc, "live", False) or \
                not self.may_send():
            return
        try:
            u.live = sc.open_live(getattr(self.app, "memory", None))
        except Exception:
            log.exception("control mode: couldn't open the live hearing")

    def _feed(self, u: _Said) -> None:
        """All of the utterance once it may go, then block by block. Only queues."""
        if u.live is None or u.speech_at is None or not u.wanted:
            return
        if u.committed:
            if u.quiet_since is not None:
                return                           # more silence: its text is on the way, or here
            # He goes on: heard anew in one piece, not in two halves (they would lose the words around the breath).
            u.live.cancel("he went on")
            u.live, u.fed, u.committed = None, False, False
            u.recommits += 1
            self._connect(u)
            if u.live is None:
                return
        from .scribe import QUIET_PEAK
        if u.fed:
            sound = u.audio[-1]
        else:
            sound = u.spoken()
            if float(np.max(np.abs(sound))) < QUIET_PEAK:
                return
            u.fed = True
        if not self.may_send():
            u.live.cancel("control mode's limit")    # half a sentence is no use: heard here
            u.live = None
            return
        u.live.feed(sound)
        self.meter.sent(len(sound) / RATE)

    def _commits(self, u: _Said) -> None:
        """The words of an order wait for a longer silence (pause_s): the cloud's final text is asked for at the start
        of that wait, not at its end (0.35 s of every order, his PC, 24 Dec 2026). Does he go on, _feed hears it anew."""
        if u.committed or u.recommits >= RECOMMITS or not u.fed or u.live is None or u.quiet_since is None or \
                u.stop_only or self._u is not u or self._pause_s(u) <= 0:
            return
        u.committed = True
        u.live.finish()
        if u.ahead is not None:
            u.ahead.final(u.live, u.partial)

    # ---- the end of an utterance ----

    def _mark(self, u: _Said, name: str, last: bool = False, at: float | None = None) -> None:
        if u.times is not None:
            u.times.mark(name, last, at)

    def _close(self, u: _Said | None) -> None:
        if u is None:
            return
        u.dead = True
        self._his.discard(u.uid)
        if u.live is not None:
            u.live.cancel("not a command")
        if u.ahead is not None:
            u.ahead.drop_soon()

    def _drop(self, u: _Said | None, said_nothing: bool = False) -> None:
        """Nothing in it for Jarvis. After "Hey Jarvis": the sound comes back up, or is
        paused when he said nothing at all (a design rule)."""
        if u is None:
            return
        self._settled(u)
        if self._u is u:
            self._u = None
        self._close(u)
        if u.wake:
            Listener._ended_later(self.app, said_nothing=said_nothing)
        if u.box:
            self._show_state()

    def _ended(self, u: _Said) -> None:
        self._u = None
        self._mark(u, "end")
        label = cm.meaning(u.partial)[0]
        # A bare "no" waits for the slower hearings: it may be the start of a correction. The next step is held.
        if (label in ("stop", "pause") and self.session._busy() or label == "end" or
                cm.full_stop(u.partial) == "stop" and self.session.runs()) and \
                not u.pc_sound:
            # "Wait", "ruko", "exit": now, not after the slower hearings.
            self._close(u)
            if not self._same_stop(u):
                self._do(self.session.hear(self._heard(u, u.partial)))
            self._settled(u)
            if u.wake:
                Listener._ended_later(self.app, said_nothing=False)
            return
        alt = u.partial
        try:
            u.stream.input_finished()
            while self.lis.online.is_ready(u.stream):
                self.lis.online.decode_stream(u.stream)
            alt = self.lis.online.get_result(u.stream).strip() or alt
        except Exception:
            log.debug("couldn't finish the streaming hearing", exc_info=True)
        self._hand_over(u, alt)

    def _hand_over(self, u: _Said, alt: str) -> None:
        if self._ear.qsize() >= EAR_MAX and not u.wake:
            self._settled(u)
            self._close(u)
            self._not_taken(u, u.partial, "too much was still waiting to be heard")
            self.session.ignored += 1
            if self._meant(u):
                self._note("I'm still catching up. Say that one again.")
            return
        if u.live is not None and u.fed:
            u.live.finish()
        u.stream = None
        if u.ahead is not None:
            u.ahead.close()
        self._ear.put((u, alt))

    # ---- LISTEN: the words (control-ear) ----

    def _ear_loop(self) -> None:
        while not self.ended:
            got = self._ear.get()
            if got is None:
                return
            u, alt = got
            self._hearing = u
            try:
                if not u.dead:
                    self._hear(u, alt)
            except Exception:
                log.exception("control mode: couldn't hear an utterance")
            finally:
                self._hearing = None
                self._settled(u)
                self._close(u)
                if u.wake and not self._starting(u.uid):
                    Listener._ended_later(self.app, said_nothing=False)

    def _something(self) -> bool:
        """Is there anything his stop word can end: a task, a queue, a question, words that
        are still being heard?"""
        return bool(self.running is not None or self.session._busy() or self._hearing or
                    self._ear.qsize())

    def _starting(self, uid: int = 0) -> bool:
        """A task starts now, `uid`'s runs already, or he is talking after another "Hey
        Jarvis": the sound stays down (the app brings it back)."""
        s = self.session
        cur = s.current
        return bool(self._his) or (cur is not None and cur.uid == uid) or (
            cur is None and not s.asking() and any(t.state == "queued" for t in s.waiting))

    def _local(self, sound: np.ndarray) -> str:
        """The free offline recogniser (Parakeet, on the processor)."""
        peak = float(np.max(np.abs(sound))) if len(sound) else 0.0
        if peak <= 0:
            return ""
        lis = self.lis
        with lis._final_lock:
            st = lis.final.create_stream()
            st.accept_waveform(RATE, (sound * min(20.0, 0.9 / peak)).astype(np.float32))
            lis.final.decode_stream(st)
        return st.result.text.strip()

    def _hear(self, u: _Said, alt: str) -> None:
        sound = u.spoken()
        if u.check is not None:                  # his words ended before the wake's check
            u.check[0].wait(1.3)
            if not self._checked(u, u.pc_sound):
                return
        here = None
        if self._may_allow():
            here = self._local(sound) if len(sound) / RATE <= ALLOW_MAX_S else ""
            if self._allowed_it(u, u.partial, alt, here):
                return
        if not u.wanted and not u.wake:
            # The live text showed no request. One free second look, then it is forgotten.
            words = here or (self._local(sound) if len(sound) / RATE <= LOOK_MAX_S else "")
            # While something runs, a few words nobody here can read may be a Hindi "stop": ElevenLabs is asked.
            stops = bool(words) and self.session.runs() and len(sound) / RATE <= STOP_LINE_S and not u.elsewhere
            if u.pc_sound or not words or not (stops or self.session.wants(self._heard(u, words))):
                self.session.ignored += 1
                u.meant = "?" if words or u.partial else ""      # a cough, a door: no recogniser has a word for it
                self._not_taken(u, words or u.partial, "said over PC sound" if u.pc_sound else
                                "neither local hearing reads as a request")
                self._hint(u, u.pc_sound)
                self._offer(u, words)
                self._missed(u, words)
                return
            # In the box only when it is plainly for Jarvis: talk in the room never flashes up there.
            u.wanted, u.box = True, self._wants_live(u, words)
        if not u.fed and not u.pause_only:
            self._connect(u)
            self._feed_all(u, sound)
        raw = np.concatenate(u.raw[u.speech_at or 0:]) if u.aec else None
        view, ears = _View(self.lis, u), _Ears(self)
        if u.ahead is None:
            # The live text was misheard ("clothes calculator"): no early worker ran. A closed
            # one still lets two agreeing local hearings of a full sentence act at once
            # (measured 950 ms against 1,030 to 1,395 ms waiting for Scribe); when they differ,
            # Scribe is still waited for (Listener._finish).
            u.ahead = self._new_ahead(u)
            if u.ahead is not None:
                u.ahead.close()
        if u.ahead is not None:
            u.ahead.hearing = True
        try:
            Listener._finish(view, sound, u.partial, ears, alt, raw, u.uid, marked=True,
                             live=u.live if u.fed else None, times=u.times, early=u.ahead)
        finally:
            if u.ahead is not None:
                u.ahead.hearing = False
        if self.ended or u.dead:
            return
        if view._relisten_gen is not None:
            if not u.pc_sound or u.wake:
                self._next_is_his = True         # "... Hey Jarvis": his next words count
            u.meant = ""
            return
        if ears.got is None:
            u.meant = "?" if u.partial or u.wake else ""
            self._not_taken(u, u.partial or "?", "the hearing had no words for Jarvis")
            if u.box or self._may_allow():
                self._note(self._again() or "I didn't catch that.")
            return
        text, meta = ears.got
        if view.said_wake and not u.pc_sound:
            u.wake = True
        hindi = str(meta.get("hindi") or "")
        if hindi and has_hindi(str(getattr(u.live, "text", "") or "")):
            # ElevenLabs understood him and wrote it in Hindi letters; what the English recogniser made of it
            # ("bun the caro") is no hearing at all. Every rule here reads our letters, Claude reads both.
            here, text, hindi = text, control_words.roman(hindi).strip(), ""
            # For an "allowed" both have to have heard something like it, as ever.
            meta = dict(meta, alt=here if ALLOWISH.search(text) else meta["hindi"])
        if any(cm.meaning(t)[0] == "stop" or cm.full_stop(t) == "stop" for t in (text, hindi) if t) and \
                self._same_stop(u):
            return                               # the trained ear heard this one already
        hearing2 = str(meta.get("alt") or "")
        from .split import _HINDI_END
        if _HINDI_END.search(text) and not _HINDI_END.search(hearing2):
            hearing2 = ""                        # an English recogniser on Hindi: no opinion
        info = _Info(dict(meta, alt=meta.get("alt"), front0=u.front0, said_at=u.at if u.began is None else u.began,
                          room_voice=u.room_voice, pc_sound=bool(u.pc_sound)),
                     view.voicelog, u.times)
        if ALLOWISH.search(f"{text} {hearing2}"):
            info.meta["clip"] = sound            # for the check of his voice; never saved
        s, ignored = self.session, self.session.ignored
        if u.ahead is not None:
            self._ahead[u.uid] = u.ahead
        do = s.hear(replace(self._heard(u, text, hearing2, info), hindi=hindi))
        taken = s.ignored == ignored
        if taken:
            self._asked_at = time.monotonic()
            if u.times is not None:
                u.times.mark("accepted")
        else:
            self._not_taken(u, text, "the final words don't read as a request")
            if u.box:
                self._note(f"Not taken: \"{passwords.mask_live(text)[:60]}\"")
        mine = next((t for t in list(s.waiting) if t.uid == u.uid and t.state == "queued"), None)
        behind = mine is not None and s.current is not None
        asks = behind and not mine.about and not mine.answer
        self._means(u, text, hearing2, mine, asks)
        if taken:
            u.ahead = None                       # it is the task's now (_sweep)
        else:
            self._ahead.pop(u.uid, None)
        if behind and self._ahead.get(u.uid) is not None:
            self._ahead[u.uid].waited = True
        if mine is not None:
            mine.sorted = not asks
        self._do(do)
        if asks:
            threading.Thread(target=self._sort_out, args=(mine, self._ahead.get(u.uid)),
                             daemon=True, name="control-ahead").start()
        if not do and u.box:
            self._show_state()

    def _sort_out(self, t: cm.Task, ahead: _Ahead | None) -> None:
        """He asked for this while another task runs: if it needs no window ("what day is
        it", "set a timer"), it is done now, beside it."""
        try:
            self._sorted_out(t, ahead)
        finally:
            self.floor.answer(t.uid, "?")        # nobody could tell (no answer changes that he was asked)
            t.sorted = True                      # a long job may give way to it now

    def _open_things(self) -> tuple[list, tuple]:
        """What is open, and the ids of what is in front. Not known: nothing, so he is asked."""
        try:
            s = self.talk.conv.world.snapshot()
            return control_floor.open_things(s), (s.front, s.looking_at())
        except Exception:
            log.exception("control mode: what is open isn't known")
            return [], ()

    def _runs_now(self, but: int) -> str:
        """The orders that run or wait, and the step that waits for the floor, in words."""
        s = self.session
        with s._lock:
            orders = [t.words for t in (*s._under_way(), *s.waiting) if t.uid != but]
        return " . ".join([*orders, *(r.line for r in list(self._runs.values()) if r.line)])

    def _means(self, u: _Said, text: str, alt: str, mine: cm.Task | None, asks: bool) -> None:
        """What his words are for a step that waits. asks: Claude is asked about them (_sort_out)."""
        quick = any(t.uid == u.uid for t in list(self.session.beside.values()))
        meant = control_floor.kind(cm.after_name(text), cm.after_name(alt), self._runs_now(u.uid), judge, quick)
        u.meant = meant or ("asked" if asks and not mine.quick else "?")

    def _sorted_out(self, t: cm.Task, ahead: _Ahead | None) -> None:
        if ahead is None:
            return
        if self.talk is not None:
            return self._sort_out_talk(t, ahead)
        try:
            hit = ahead.beside(t.words, t.alt or None)
        except Exception:
            log.exception("control mode: couldn't look ahead; it waits its turn")
            return
        if hit is not None and self.session.beside_now(t):
            self._beside(t, hit)

    def _sort_out_talk(self, t: cm.Task, ahead: "_Ahead") -> None:
        """The same with the conversation: Claude also knows what is running now, and may say
        that he doesn't want that any more."""
        if t.quick:
            return
        side = self.talk.side_hit(t.words, t.alt or None, " . ".join([self.talk._words, *self.ahead_of(t.words)]))
        if side is not None and not t.no_lane:   # nothing to ask Claude about
            self.floor.answer(t.uid, control_floor.kind(t.words, t.alt or "", self._runs_now(t.uid), judge, True))
            if self.session.beside_now(t):
                self._beside(t, side)
            return
        from .control_brain import QUIET
        flight = ahead.ask(t.words, t.alt or None)
        what = self.talk.beside(t.words, flight)
        if what != "stop":
            hit = self.talk.local(t.words, t.alt or None) if flight is None else None
            did = [hit] if hit is not None else [(c.name, c.args) for c in flight.got] if \
                flight is not None and flight.finished.is_set() and flight.error is None else []
            live = self._open_things()[0]
            self.floor.answer(t.uid, control_floor.kind(
                t.words, t.alt or "", self._runs_now(t.uid), judge, hit is not None, did, live),
                control_floor.about(t.words, did, live))
        if what == "stop":
            with self.session._lock:
                if t in self.session.waiting:
                    t.stopped = True             # "stop_running" in it is done already
                    self._do(self.session.drop_current())
                    self._do(self.session.let_on(t))
        elif what == "join":
            if not self.talk.only_maybe(t.words, t.alt) and self.join(t, self.talk.said(t.words, self._meta(t))):
                self._note(f"Added: {passwords.mask_live(t.words)}")
        elif what == "beside" and self.session.beside_now(t):
            self._beside_talk(t, flight)
        elif not what and flight is not None and flight.finished.is_set() and flight.error is None and \
                not {c.name for c in flight.got} <= QUIET:
            # Claude would do something for them, and they are the rest of the order that runs: it gets them at its next step.
            with self.session._lock:
                run = self.session.current
                if run is not None and self.session.added(run.gen) is t and self.join(t, self.talk.said(t.words, self._meta(t))):
                    self._note(f"Added: {passwords.mask_live(t.words)}")

    @staticmethod
    def _meta(t: cm.Task) -> dict:
        meta = dict(t.info.meta if t.info is not None else {}, alt=t.alt or None)
        return meta if t.wake else dict(meta, no_wake=True)

    def ahead_of(self, words: str) -> list[str]:
        """The orders that wait and were given before these words."""
        with self.session._lock:
            before = [t.words for t in self.session.waiting]
        return before[:before.index(words)] if words in before else before

    def _beside_talk(self, t: cm.Task, flight) -> None:
        app, run = self.app, _Run(t)
        with self._lock:
            self._runs[t.gen] = run
        entry = {"t": time.strftime("%Y-%m-%d %H:%M:%S"), "heard": t.words, "mode": "control"}
        meta = dict(self._meta(t), gen=run)
        times = t.info.times if t.info is not None else None
        try:
            if not t.wake:
                self.used_early()
            with timing.beside(times):           # never in the record of the order that runs
                timing.mark("started")
                self.talk.run_beside(t, run, entry, meta, flight)
            question, app.follow_up = app.follow_up, None
            if question:
                self.session.asked(question, time.monotonic(), self._asks_for())
                self._asked = True               # after it: else a tick in between takes it for unanswered
                self._show_state()
        finally:
            self._log_stop(run)
            self.side_done(run)
            with self._lock:
                self._runs.pop(run.gen, None)
            self._do(self.session.finish(t.gen, time.monotonic()))
            if not str(entry.get("outcome", "ignored")).startswith("ignored"):
                app._log_command(entry)
                timing.finish(times, entry)

    def _asks_for(self) -> float:
        """A step that waits for "allowed" waits a minute; any other question as ever."""
        return self.talk.permit.left() if self.talk is not None else 0.0

    def waits_for_rest(self, run: _Run) -> None:
        """Claude: his words stop half way."""
        if not run.dropped:
            self._do(self.session.incomplete(run.gen))

    def _sweep(self) -> None:
        """What was asked ahead for requests that are gone is counted and forgotten."""
        s = self.session
        with s._lock:
            here = {t.uid for t in [*s._under_way(), *s.waiting]}
            if s._half is not None:
                here.add(s._half.uid)
        for uid in [k for k in self._ahead if k not in here]:
            a = self._ahead.pop(uid, None)
            if a is not None and not a.hearing:
                a.drop_soon()

    def _feed_all(self, u: _Said, sound) -> None:
        from .scribe import QUIET_PEAK
        if u.live is None:
            return
        if not self.may_send() or not len(sound) or \
                float(np.max(np.abs(sound))) < QUIET_PEAK:
            u.live.cancel("nothing was sent")
            u.live = None
            return
        u.live.feed(sound)
        u.live.finish()
        u.fed = True
        self.meter.sent(len(sound) / RATE)

    # ---- what the session wants done ----

    def _do(self, todo: list, closing: bool = False) -> None:
        """Quick from any thread; what may take long goes to its own."""
        waited = ""
        if not self.session.asking() and self._asked and not self.session.answering() and not closing and \
                not any(d.what == "answer" for d in todo):
            self._asked = False                  # stopped, or nobody answered in time
            self._later(self.app.cancel_follow_up)
            left = self.talk.unasked() if self.talk is not None else ""
            if any(d.what == "stopped" for d in todo):
                left, waited = "", left
            if left and not any(d.what == "box" for d in todo):
                todo = [*(d for d in todo if d.what != "no_answer"), cm.Do("box", left)]
        for d in todo:
            if d.what == "run":
                self._go.set()
            elif d.what == "answer":
                self._asked = False
            elif d.what == "beside":
                threading.Thread(target=self._beside, args=(d.task,), daemon=True,
                                 name="control-beside").start()
            elif d.what == "cancel":
                self._cancel(d.gen, time.monotonic() if d.text == "stop" else 0.0)
            elif d.what == "stopped":
                self._say_stopped(waited)
            elif d.what == "undo":
                for fn in d.undo:
                    self._later(fn)
            elif d.what == "box":
                self._note(d.text)
            elif d.what in ("hide", "no_answer"):
                self._note_until = time.monotonic() + (NOTE_S if d.what == "no_answer" else 0.1)
            elif d.what == "sound_low":
                self._later(lambda: self.app.duck_for_wake(True))
            elif d.what == "sound_back":
                self._later(lambda: self.app.wake_ended(False))
            elif d.what == "off" and not closing:
                shut = any(o.what == "shut_down" for o in todo)
                self.end(quiet=shut)
                if shut:
                    # Exactly as "shut down" always went, through the app's own rule.
                    self._later(lambda: self.app.handle("shut down", {}))

    def _say_stopped(self, waited: str) -> None:
        """At once; what was done and what wasn't follows when the step that ran is over."""
        self._note_until = time.monotonic() + NOTE_S
        if self.talk is None:
            return self._note(" ".join(x for x in ("Stopped.", waited) if x))
        self.talk.stopped("", waited.removeprefix("Not done: "))

    @staticmethod
    def _later(fn) -> None:
        def run() -> None:
            try:
                fn()
            except Exception:
                log.exception("control mode: a step on the side failed")
        threading.Thread(target=run, daemon=True, name="control-side").start()

    def _cancel(self, gen: int, stop_at: float = 0.0) -> None:
        """That run ends at its next check; what it still shows goes nowhere. stop_at: when
        his stop word was recognised, if that is why."""
        with self._lock:
            run = self._runs.get(gen)
            if run is None or run.dropped:
                return
            run.dropped = True
            run.stop_at = stop_at
            run.stop.set()
            if run is self.running:
                self.app._cancel.set()
                self.app._cut_event().set()
            elif (job := getattr(getattr(run, "task", None), "job", None)) is not None and job.halted:
                self._later(lambda: self._let_go(run))
        timing.mark("stop")

    def stop_word(self) -> None:
        """"Terminate", from any of today's ears: everything ends, the mode goes on. What acts
        is cancelled first; the box and the tidying come after."""
        from . import routines, whenends
        whenends.terminated()                    # its warning says "Say terminate"
        routines.terminated()                    # a scheduled routine's 15 seconds
        at = time.monotonic()
        again = at - self._stopped_at < STOP_AGAIN_S and not self._something()
        self._stopped_at = at
        self._skip = True
        todo = [] if again else self.session.terminate()
        for d in todo:
            if d.what == "cancel":
                self._cancel(d.gen, at)
        self._forget_heard()
        self._drop(self._u)
        if again:
            return                               # one "terminate", heard twice
        self._do(todo)
        self._sweep()                            # what was asked of Claude ahead

    def _same_stop(self, u: _Said) -> bool:
        """Is it the word that stopped everything a moment ago, heard a second time? Not when he began to speak after
        that, or an order runs since: "terminate", a new order, "stop" within two seconds are two stops."""
        return u.at <= self._stopped_at and time.monotonic() - self._stopped_at < STOP_AGAIN_S and \
            not self.session.runs()

    def _forget_heard(self) -> None:
        """Words said before the stop whose text isn't there yet: they are dropped too."""
        with self._ear.mutex:
            for got in self._ear.queue:
                if got is not None:
                    got[0].dead = True
        u = self._hearing
        if u is not None:
            u.dead = True

    @staticmethod
    def _log_stop(run: _Run) -> None:
        """How fast his stop was: from the word to the last thing done to the PC, and to the end
        of the step that ran."""
        if not run.stop_at:
            return
        last, now = last_act() - run.stop_at, time.monotonic() - run.stop_at
        did = f"the last key or click came {last * 1000:.0f} ms after the word" if last > 0 else \
            "nothing was pressed or clicked after the word"
        log.info(f"control mode: stopped: {did}, the step was over after {now * 1000:.0f} ms")

    def touched(self) -> None:
        """He clicked or typed (jarvis.inputwatch): the task waits for "continue". A result
        that is up to read just goes."""
        if self._reading:
            self.app._cut_event().set()
            return
        if self.talk is not None and self.talk.by_him:
            return
        self._do(self.session.touched())

    def can_pause(self) -> bool:
        t = self.session.current
        pcs = self.lis.pc_sound
        if self.talk is not None and self.talk.by_him:
            return False                         # he types what only he can
        return self._run_here() is not None and t is not None and t.state == "running" and \
            not (hasattr(pcs, "mic_taken") and pcs.mic_taken())

    def _run_here(self) -> _Run | None:
        """The run the app carries out right now; None while another command (Telegram's)
        has the app and the task still waits for it."""
        run = self.running
        return run if run is not None and self.app._cmd_gen is run else None

    def hearing_him(self) -> bool:
        """After "Hey Jarvis", until his words are heard: what's turned down stays down."""
        return bool(self._his) or self.session._run_until is not None

    def let_read(self, cut: threading.Event, seconds: float) -> None:
        """A message is up for him to read (app._flash). With another request waiting, not
        for long."""
        t0, self._reading = time.monotonic(), True
        try:
            while not cut.wait(0.1):
                up = time.monotonic() - t0
                if up >= seconds or up >= NOTE_S and any(
                        t.state == "queued" for t in self.session.waiting):
                    return
        finally:
            self._reading = False

    # ---- the box ----

    def _steady(self, text: str | None) -> None:
        steady = getattr(self.lis.overlay, "steady", None)
        if steady is not None:
            steady(text)

    def note(self, text: str) -> None:
        self._note(text)

    def more_waits(self) -> bool:
        return bool(self.session.waiting or self.session.jobs)

    def may_ask(self) -> bool:
        """Without "Hey Jarvis", Claude is asked at most ASKS_A_MINUTE times a minute and
        ASKS a session: talk in the room that sounds like requests can't run up a bill."""
        now = time.monotonic()
        while self._asks and now - self._asks[0] > 60:
            self._asks.popleft()
        if len(self._asks) >= ASKS_A_MINUTE or self._asks_all >= ASKS:
            self._note("That's a lot of requests. Say \"Hey Jarvis\" first for the next one.")
            return False
        self._asks.append(now)
        self._asks_all += 1
        return True

    def may_ask_early(self, wake: bool = False) -> bool:
        """An early ask (a breath inside one command) has its own allowance, so it never
        uses up the one that blocks real commands; "Hey Jarvis" ones count too. Without a
        wake word the month's Rs 60 also holds. No message: it is just not asked ahead."""
        now = time.monotonic()
        while self._early_asks and now - self._early_asks[0] > 60:
            self._early_asks.popleft()
        if len(self._early_asks) >= EARLY_A_MINUTE or self._early_all >= EARLY_ASKS:
            return False
        if not wake and not self.month.left(NOWAKE_RS_MONTH) or self.talk is not None and self.talk.money.over():
            return False
        self._early_asks.append(now)
        self._early_all += 1
        return True

    def used_early(self) -> None:
        """Claude's early answer was used without "Hey Jarvis" (also "ignore"): it counts
        against the ASKS_A_MINUTE and ASKS like a call made then; never refused, it is paid."""
        now = time.monotonic()
        while self._asks and now - self._asks[0] > 60:
            self._asks.popleft()
        self._asks.append(now)
        self._asks_all += 1

    def called_without_wake(self) -> None:
        """Claude is asked now without "Hey Jarvis": its price joins the month's."""
        from . import spend
        self.month.add(NOWAKE_CALL_RS / spend.USD_TO_INR)

    def noting(self) -> bool:
        """A note (the request limit, ...) is still on its way through its display time."""
        return time.monotonic() < self._note_until

    def _note(self, text: str) -> None:
        box = self.lis.overlay
        if self.talk is not None and self.talk.answer_up and hasattr(box, "control"):
            box.control(None, text)              # under the answer, not over it
        else:
            box.message(text, status="Jarvis")
        self._note_until = time.monotonic() + NOTE_S + len(text.split()) / 4

    def done_box(self, said: str, text: str) -> None:
        """What was done, beside his words, for as long as it takes to read."""
        self.lis.overlay.final(passwords.mask_live(said), text)
        self._note_until = time.monotonic() + NOTE_S + len(text.split()) / 4

    def _show_state(self) -> None:
        """After a note or his words: what is going on now."""
        self._note_until = 0.0
        s, box = self.session, self.lis.overlay
        u, t = self._u, s.current
        if self.ended or u is not None and u.box:
            return
        if s.asking() and self.talk is not None and self.talk.permit.waits:
            self.talk.show_permit()
        elif self.talk is not None and self.talk.by_him:
            return
        elif s.asking() and self.talk is not None:
            self.talk.question(self._question(s.asking()))
        elif s.asking():
            box.message(self._question(s.asking()), status="Jarvis asks")
        elif t is not None and t.state == "paused":
            box.message("Paused. Say \"continue\".", status="Jarvis")
        elif t is not None and self.running is not None and self.talk is not None:
            self.talk.working(self.talk.far or "Working on it", t.words)
        elif t is not None and self.running is not None:
            box.working("Working on it", "\n".join(x for x in (t.words, self._next_up()) if x))
        elif s.held() and not self._starting():
            # What waited behind the order he stopped: nothing of it is lost, and nothing of it goes by itself.
            if self.talk is not None and self.talk.answer_up and hasattr(box, "control"):
                box.control(None, s.held())
            else:
                box.message(s.held(), status="Jarvis")
        elif not self._starting():
            if self.talk is not None and self.talk.answer_up and hasattr(box, "control"):
                box.control(None, "")
            box.hide()

    def _next_up(self) -> str:
        """The orders that wait for the one that runs, in his words, or ""."""
        words = [passwords.mask_live(t.words) for t in list(self.session.waiting) if t.state == "queued"]
        return f"Next: {', then '.join(words)}" if words else ""

    def _working_on(self, status: str, words: str) -> None:
        """Talk.working, and what is next stays in the box until it starts: the steps of the order that runs wrote
        over "Next: ...", so an order that waited looked unheard (25 Dec 2026)."""
        up = self._next_up()
        if up and self.talk.answer_up:           # one line, beside the answer
            status = f"{status or 'Working on it'}. {up}"
        elif up:
            words = f"{words}\n{up}"
        self._working(status, words)

    def _question(self, q: str) -> str:
        if self.lis.pc_sound.playing() or self.elsewhere:
            return f"{q}\n(Start with \"Hey Jarvis\".)"
        return q

    # ---- time (control-tick) ----

    def _tick_loop(self) -> None:
        looked, held = -1e9, None
        while not self._over.wait(0.1):
            try:
                now = time.monotonic()
                was = held
                held = (held or now) if self.elsewhere != "game" and _esc_down() else None
                if was is not None and held is None and self.talk is not None and \
                        not self.session.asking():
                    self.talk.clear_box()        # a short Esc: he has read it
                if held is not None and now - held >= HOLD_ESC_S:
                    self.end()
                    return
                if self._leave_if_done():
                    return
                if now - looked >= 1.0:
                    looked = now
                    was_there, self.elsewhere = self.elsewhere, self._where()
                    if self.elsewhere == "game" != was_there:
                        log.info("control mode: a game runs: only \"Hey Jarvis\" counts")
                        self._note("A game is running: start with \"Hey Jarvis\".")   # never deaf without a word
                    self._sweep()
                self._do(self.session.tick(now))
                if self._note_until and now >= self._note_until:
                    self._show_state()
                self._tell_money()
            except Exception:
                log.exception("control mode: the clock failed")

    def _where(self) -> str:
        call = getattr(self.lis.pc_sound, "call_app", None)
        if self.cfg["calls"] == "wake" and call is not None and call():
            return "call"
        from . import games
        return "game" if games._watching() and games.is_playing() else ""

    # ---- WORK ----

    def _tell_money(self) -> None:
        """Another Rs 50 went to Claude: said once nothing runs, waits or is being said, so it covers nothing."""
        money = getattr(self.talk, "money", None)
        if money is None or not money.due or self.ended or self._note_until or self._u is not None or \
                self.running is not None or self.session.runs() or self.session.asking():
            return
        self._note(money.tell())

    def _work_loop(self) -> None:
        while not self.ended:
            self._go.wait(0.5)
            self._go.clear()
            t = self.session.next()
            while t is not None and not self.ended:
                try:
                    self._work(t)
                except Exception:
                    log.exception("control mode: a task failed")
                    self._do(self.session.finish(t.gen, time.monotonic()))
                    with self._lock:
                        self._runs.pop(t.gen, None)
                self._queue_waits()
                t = self.session.next()

    def _pending(self, t: cm.Task) -> dict | None:
        """A correction or an addition that is no request on its own ("the second one") is
        read with the request it belongs to, like the answer to a question."""
        if not t.about or judge(t.words) is not None:
            return None
        return {"request": t.about, "question": "What did you mean instead?", "rounds": 1,
                "at": time.monotonic()}

    # ---- long jobs: they stand still between two steps while other orders are done (control_job) ----

    def gives_way(self, run: _Run) -> bool:
        """Does another order want the windows before the next step of this one?"""
        return run is self.running and self._run_here() is run and (
            self._side is not None or self.session.gives_way(run.gen, time.monotonic()))

    def side_waits(self, run: _Run) -> bool:
        """One beside the orders wants to go into a window now: it has the windows once nothing runs in them, and
        nothing starts there until it is over (side_done)."""
        with self._lock:
            self._side = self._side or run
            return self._side is not run or self.running is not None

    def side_done(self, run: _Run) -> None:
        with self._lock:
            if self._side is run:
                self._side = None

    _side: _Run | None = None

    def join(self, t: cm.Task, said, order=None) -> bool:
        return self.session.join(t, said, order)

    def stop_job(self, t: cm.Task, order=None) -> str:
        """Claude heard that he wants one long job stopped. "": none stands still, or it was stopped before."""
        s = self.session
        if order is None and (t.stopped or t.fixes and not t.holds or not s.jobs):
            return ""
        if order is None and len(s.jobs) > 1:
            return "Nothing is stopped: several long jobs are under way, so give the number of the one he means."
        job = s.job(order, t.gen)
        if job is None:
            return "" if t.stopped or not s.jobs else "Nothing is stopped: no long job has that number."
        self._do(s.end_job(job.gen))
        self._do(s.let_on(t))
        return f"It is stopped: {job.words}"

    def _let_go(self, run: _Run) -> None:
        """A job that stood still was stopped: what it had done is shown and written down."""
        t = run.task
        with self._lock:
            self._runs.pop(run.gen, None)
        out = self.talk.conv.let_go(t.job)
        if out is None:
            return
        entry = {"t": time.strftime("%Y-%m-%d %H:%M:%S"), "heard": t.words, "mode": "control"}
        self.talk._show(out, out.his, entry, run)
        self.app._log_command(entry)

    def _waits(self, run: _Run) -> None:
        """What a job waits for (Done.wait), in a thread of its own."""
        from .control_brain import _waited
        line = _waited(run.task.job.wait, run.stop)
        if not (run.dropped or self.ended):
            self._do(self.session.wake(run.gen, line))

    def _halts(self, run: _Run) -> bool:
        """The job that ran stands still: is it kept, to go on later?"""
        job = run.task.job
        if job is None or not job.halted:
            return False
        if not self.session.halt(run.gen):
            self._let_go(run)                    # stopped while it came to stand
            return False
        if job.wait is not None:
            self._note("I wait for that and go on by myself.")
            threading.Thread(target=self._waits, args=(run,), daemon=True, name="control-waits").start()
        self._go.set()
        return True

    def _work(self, t: cm.Task) -> None:
        app, info, goes_on = self.app, t.info, t.job is not None and t.job.halted
        run = goes_on and self._runs.get(t.gen) or _Run(t)
        if self.talk is None and t.done and not t.about and any(d != "screen_task" for d in t.done):
            # Some of it was done before he went on to something else: never twice.
            self._do(self.session.finish(t.gen, time.monotonic()))
            self._note(f"I had already started \"{t.words}\". Tell me what's left of it.")
            return
        while True:
            with self._lock:
                if self._side is None or self.ended:
                    self._runs[t.gen] = self.running = run
                    run.dropped = run.dropped or not self.session.alive(t.gen)
                    break
            self._over.wait(0.02)
        if goes_on:
            return self._goes_on(run)
        times, vlog, meta = None, None, {}
        if info is not None:
            meta = dict(info.meta)
            times, info.times = info.times, None     # a second run has no record of its own
            vlog = info.voicelog
            info.meta.pop("early", None)         # nor an answer asked ahead
        entries: list = []
        if self.talk is not None and t.about:
            meta["about"] = t.about
        if t.fixes:
            meta["fixes"] = True
        meta.update(gen=run, control=entries, alt=t.alt or meta.get("alt"), times=times)
        if not t.wake:
            meta.update(no_wake=True, strong=False, asks=judge(t.words) is not None)
            if self.talk is not None and not (t.answer or t.about or t.fixes) and self.talk.only_maybe(t.words, t.alt):
                meta["unsure"] = True            # Claude decides, and only what is harmless is done at once
        vague = self.talk is not None and not (t.wake or t.answer or t.about or t.fixes or self.talk.recent()) and             judge(t.words) is None
        before, self._unsure_run = self.talk.last_at if vague else None, vague
        self._room += not t.wake
        try:
            asked = app._pending or {}
            if t.answer and asked.get("confirm") and judge(t.words) is not None:
                app.cancel_follow_up()           # no yes: it isn't done, and this is new
            if not t.answer:
                app._pending = self._pending(t) if self.talk is None else None
            if t.wake and app._duck is None and self.lis.pc_sound.media_playing():
                app.duck_for_wake(True)          # it waited: "pause what plays" needs this
            if time.monotonic() - self._ctx_at > 3.0 or app._ctx is None:
                app._ctx = None
                self._read_context()             # what's on screen now, not back then
            self._ctx_at = -1e9
            timing.boxes_for(times)
            if times is not None:
                times.mark("started")
            from . import eyes
            # The rule for pictures and the screen agent's gate hold for all of it, today's path too.
            with eyes.guarded(self.talk.picture_no) if self.talk is not None else contextlib.nullcontext():
                app.handle(t.words, meta)
            entry = entries[-1] if entries else {}
            if t.job is not None and t.job.halted:
                self._room = 0                   # it was for Jarvis; the rest is said at its end
                return
            if self.talk is not None:
                self._placed(t.words, entry, before)
            self._keep(t.words, entry)
            if self.talk is not None and entry.get("source") != "talk" and \
                    entry.get("lane") != "talk":
                self._tell(t.words, entry)
            self._asks_him(run)
        finally:
            self._ran(run)
        if vlog is not None and (t.wake or "tool" in entry and
                                 not str(entry.get("outcome", "ignored")).startswith("ignored")):
            vlog.keep()

    def _goes_on(self, run: _Run) -> None:
        """A long job, from where it stood still."""
        t, entries = run.task, []
        meta = {**self._meta(t), "gen": run, "control": entries, "job": t.job, "times": None}
        try:
            if run.dropped:                      # stopped just as its turn came
                return
            self.app._pending = None
            self.app.handle(t.words, meta)
            if t.job.halted:
                return
            self._keep(t.words, entries[-1] if entries else {})
            self._asks_him(run)
        finally:
            self._ran(run)

    def _asks_him(self, run: _Run) -> None:
        question, self.app.follow_up = self.app.follow_up, None
        if question and not run.dropped:
            self.session.asked(question, time.monotonic(), self._asks_for())
            self._asked = True                   # after it: else a tick in between takes it for unanswered
            self._show_state()

    def _ran(self, run: _Run) -> None:
        """The order that ran is over, or stands still."""
        app = self.app
        self._log_stop(run)
        with self._lock:
            self.running = None
        app.road = None
        app._ctx = None                          # what was in front before this task is old now
        self._ctx_at = -1e9
        if not self._halts(run):
            with self._lock:
                self._runs.pop(run.gen, None)
            self._do(self.session.finish(run.gen, time.monotonic()))
        if app._duck is not None and not self.hearing_him():
            app.end_duck()

    def _tell(self, words: str, entry: dict) -> None:
        """Something today's path did: the conversation knows about it too."""
        out = str(entry.get("outcome") or "")
        if entry.get("tool") in (None, "ignore", "password") or out.startswith("ignored") or \
                self.talk.private(words):
            return
        self.talk.last_at = time.monotonic()
        self.talk.conv.record(words, f"{entry['tool']}: {out[:300]}")

    def _keep(self, words: str, entry: dict) -> None:
        """What was done, for his next requests ("that one", "again", "the other folder").
        In memory only, until the mode ends."""
        from . import passwords
        if entry.get("tool") in (None, "ignore", "password") or passwords.private(words):
            return
        if not str(entry.get("outcome") or "").startswith("ignored"):
            from . import wincontrol
            try:
                # "close it" may mean the window this opened; a failed open claims nothing
                wincontrol.note_done(entry["tool"], entry.get("args"),
                                     ok=str(entry.get("outcome") or "").startswith("done"))
            except Exception:
                log.debug("couldn't note the window in front", exc_info=True)
        args = json.dumps(entry.get("args") or {}, ensure_ascii=False, default=str)
        self._recent.append(f"- \"{words}\": {entry['tool']} {args[:160]}, "
                            f"{str(entry.get('outcome') or 'done')[:200]}")

    def recent(self) -> str:
        """For Claude, with every request of the session."""
        return "Earlier in this session, oldest first (only to understand words like \"that\" " \
               "or \"again\"; all of it is over, never do it again unasked):\n" + \
               "\n".join(self._recent) if self._recent else ""

    def _hold(self, parts: bool = False) -> bool | str:
        """jarvis.progress.hold, on whatever thread carries the task out: waits while it is
        paused. True: look at the screen again before acting. parts: "later" when another order is there meanwhile and
        this is a long job, which can stand still."""
        run, look, t0 = self._run_here(), False, time.monotonic()
        while run is not None and not (self.ended or run.dropped) and \
                time.monotonic() - t0 < control_floor.TALK_S and \
                any(run.line or u.doubts for u in self.floor.open(run.task.uid)):
            look = True                          # he speaks, or "wait", "no ...": his final words decide
            self._over.wait(0.02)
        while run is not None and not self.ended:
            verdict = self.session.before_step(run.gen)
            if verdict == "stop":
                self._cancel(run.gen)
                return look
            if verdict == "go":
                return look
            look = True
            if verdict == "wait":
                run.paused = True
                if parts and run.task.job is not None and run.task.job.long() and self.gives_way(run):
                    return "later"
                self._over.wait(0.05)
        return look

    def first_step(self, cancel) -> None:
        """Before the first thing an order does: he took a breath and goes on, so what he adds is read first. If it
        belongs to the order, the order is put anew with it (cm.Session._went_on) and this one is over."""
        more = float(self.cfg["more_s"])
        if more <= 0:
            return
        with self._lock:
            run = next((r for r in self._runs.values() if r.stop is cancel), None) or self.running
        if run is None or run.task.done or run.task.heard is None:
            return
        t0, end = time.monotonic(), run.task.heard.end
        while not (cancel.is_set() or run.dropped or self.ended) and time.monotonic() - t0 < control_floor.TALK_S and \
                any(u.speech_at is not None and u.at - end <= more for u in self.floor.open(run.task.uid)):
            time.sleep(control_floor.POLL_S)

    def _pause_s(self, u: _Said) -> float:
        """More silence than usual before his words are an order: a breath in the middle isn't the end of it. Not for
        a word to a step that waits, and not for the small things that are done and undone in a moment."""
        more = float(self.cfg["pause_s"])
        words = after_wake(u.partial)[0]
        if more <= 0 or self.talk is None or u.stop_only or self.talk.permit.waits or \
                self.session._question is not None or cm.meaning(words)[0]:
            return 0.0
        req = judge(words)
        return 0.0 if req is not None and req.quick else more

    def door(self, done, cancel, do):
        """Every step that waits for "allowed" passes here once it is allowed, right before it is done
        (control_brain._go). do(stop) does it. He said something since the order that isn't clearly another
        matter: it isn't done, and he is asked again with the same line."""
        with self._lock:
            run = next((r for r in self._runs.values() if r.stop is cancel), None) or self.running
        if run is None:
            return do(cancel)                    # another command's (Telegram): no speech belongs to it
        uid = run.task.uid
        run.line = str(done.ask or done.step.line)
        seen = []                                # looked at once, and only when he gave another order meanwhile

        def clash(it) -> bool:
            seen or seen.append(self._open_things())
            return control_floor.clash(it, done.step, *seen[0])
        self.floor.door(clash, uid)
        try:
            free = self.floor.wait(uid, lambda: cancel.is_set() or run.dropped or self.ended,
                                   float(self.cfg["after_s"]))
            if free == "gone":
                return Done(False, f"Not done: {run.line}")
            if free == "go":
                stop = control_floor.Stop(cancel, self.floor, uid)
                got = do(stop)
                if got.ok or got.unsure or got.ask or not stop.doubt():
                    return got
            log.info("control mode: he spoke before a step that waits: asked again")
            return replace(done, ok=False, need="ok", text="Not done: he said something else first. He is asked again.")
        finally:
            self.floor.door(None)
            run.line = ""

    def through_door(self, line: str, do) -> tuple[bool, object]:
        """The same door for a step that today's path was allowed (app._run_confirmed): (was it begun, its result)."""
        got: list = []

        def go(stop):
            got.append(do())
            return Done(True, "")
        self.door(Done(False, "", ask=line, step=Step("B", line)), self.app._cancel, go)
        return bool(got), got[0] if got else None

    def _queue_waits(self) -> None:
        """What stood behind the last request starts once what he is saying is read: it may be a stop."""
        t0 = time.monotonic()
        while not self.ended and time.monotonic() - t0 < control_floor.TALK_S:
            t = next((t for t in list(self.session.waiting) if t.state == "queued"), None)
            if t is None or not any(u.speech_at is not None or time.monotonic() - u.born < control_floor.AFTER_S
                                    for u in self.floor.open(t.uid)):
                return                           # ("Hey Jarvis" and then nothing keeps it only for a moment)
            self._over.wait(0.02)

    def _adding(self, run: _Run) -> bool:
        """Between two steps (25 Dec 2026): he adds to the order or puts it right, so the step waits. All the steps of
        an order together wait at most more_s for that: talk in the room goes on for longer. Did it wait?"""
        s, t0, last = self.session, time.monotonic(), float(self.cfg["more_s"]) - run.added_s
        while time.monotonic() - t0 < last and not (run.stop.is_set() or run.dropped or self.ended or run.task.job is None or run.task.job.adds):
            now, t = time.monotonic(), s.added(run.gen)
            if not (t is not None and not t.sorted and now - t.born < cm.SORT_S or any(
                    u.speech_at is not None and not u.stop_only and (said := after_wake(u.partial))[0] and s.adds_to(
                        run.gen, cm.Heard(said[0], u.at, now, wake=bool(said[1]))) for u in self.floor.open(run.task.uid))):
                break
            self._over.wait(0.02)
        took = time.monotonic() - t0
        run.added_s += took if took > 0.02 else 0.0
        return took > 0.02

    def hold_step(self, run: _Run, name: str) -> bool | str:
        """The conversation is about to do `name`: waits while he uses the PC. True: stopped,
        so don't; "later": another order first; "added": he said more to this one, which Claude reads first.
        (What it acts on is checked again by the part that does it.)"""
        here = run is self.running
        for _ in range(2):
            if here and self._hold(True) == "later" and not run.dropped:
                return "later"
            if not (here and run.task.done and self._adding(run)):
                break
        if run.dropped or here and self.app._cancel.is_set() or self.ended:
            return True
        run.paused = False
        if run.task.done and run.task.job is not None and run.task.job.adds:
            return "added"
        self.session.did(run.gen, name)
        return False

    def before_action(self, name: str) -> None:
        """The app is about to do `name` (jarvis.app._give_way)."""
        run = self._run_here()
        if run is None:
            return
        self._hold()
        if run.dropped or self.app._cancel.is_set():
            return
        t = run.task
        if run.paused and name not in FRESH:
            # Decided on what was in front before he used the PC.
            if t.done or t.answer or name == "confirmed":
                self._do(self.session.finish(run.gen, time.monotonic()))
                self._note("You used the PC, so I didn't go on. Tell me what to do now.")
            else:
                self.session.again(run.gen)
                self._go.set()
            self._cancel(run.gen)
            return
        run.paused = False
        self.session.did(run.gen, name)

    def _to_claude(self, t: cm.Task) -> None:
        """No lane of the PC could do it: it waits its turn, and Claude is asked at once whether it can be done
        beside what runs."""
        self._do(self.session.not_beside(t.gen))
        if self.talk is not None and self.session.runs() and t in list(self.session.waiting):
            ahead = self._ahead.get(t.uid) or _Ahead(self.app, t.wake)
            t.no_lane = True
            threading.Thread(target=self._sort_out, args=(t, ahead), daemon=True, name="control-ahead").start()

    def _beside(self, t: cm.Task, hit: tuple | None = None) -> None:
        """Volume, mute, pause or play while a longer task runs. hit: any other action that
        needs no window, already decided (_sort_out)."""
        app, info = self.app, t.info
        run = _Run(t)
        with self._lock:
            self._runs[t.gen] = run
        times = info.times if info is not None else None
        entry = {"t": time.strftime("%Y-%m-%d %H:%M:%S"), "heard": t.words, "mode": "control",
                 "source": "fast", "lane": "fast"}
        if hit is not None:
            entry.update(source="model", lane="ahead")
        try:
            from . import fastlane
            given = hit is not None
            if not given and fastlane.enabled():
                hit = fastlane.decide(t.words, t.alt or None, fastlane.snapshot())
            if not given and (hit is None or hit[0] not in BESIDE or
                              BESIDE[hit[0]] is not None and
                              hit[1].get("action") not in BESIDE[hit[0]]):
                self._to_claude(t)
                return
            if run.dropped or not self.session.alive(t.gen):
                return
            if given and hit[0] == "note":       # it has no plan of its own
                done = self.talk.world.run("note", hit[1], self.talk.said(t.words, {}), run.stop)
                if not done.ok:
                    self._to_claude(t)
                    return
                self._note(done.text)
                entry.update(tool="note", outcome="done")
                self._tell(t.words, entry)
                return
            with timing.beside(times):
                timing.mark("started")
                timing.mark("decided")
                plan = app._plan_for(*hit)
                timing.mark("dispatch")
                if self.talk is not None and (plan.ask or plan.shutdown):
                    self._to_claude(t)           # only what needs no question runs beside
                    return
                back = self.talk._volume_back(t.words) if self.talk is not None and hit[0] == "volume" and \
                    not hit[1].get("app") else None
                self._note(plan.label or t.words)
                result = None if app.dry_run else plan.run()
                failed = type(result).__name__ == "Failed"
                timing.returned(result, failed)
                timing.mark("done", last=True)
            if isinstance(result, str) and result:
                self._note(str(result))
            if back is not None and not failed:  # "undo that" is about this one now
                self.talk.conv.noted(self.talk.done_with(plan.label or "volume", back))
            entry.update(tool=hit[0], args=hit[1], outcome="failed" if failed else
                         f"answered: {result}" if hit[0] == "answer" else "done")
            self._keep(t.words, entry)
            if self.talk is not None:
                self._tell(t.words, dict(entry, tool=plan.label or hit[0]))
        except Exception:
            log.exception("control mode: a quick request failed")
            entry["outcome"] = "failed"
            self._note(f"That didn't work: {t.words}")
        finally:
            with self._lock:
                self._runs.pop(run.gen, None)
            if "outcome" in entry:
                self._do(self.session.finish(t.gen, time.monotonic()))
                app._log_command(entry)
                timing.finish(times, entry)
                if info is not None and info.voicelog is not None:
                    info.voicelog.keep()
