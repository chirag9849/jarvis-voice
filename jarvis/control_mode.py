"""Control mode's rules: one long session in which he keeps giving commands while Jarvis
works (design note: "keep giving it commands while it carries them out ... without
having to reactivate it for every request"). jarvis.control_live connects it to the
listener and the app, only with [control_mode] enabled = true.

Rules only: no sound, no network, no Windows, no clock of its own, no action. Two loops use
it and never wait for each other:

- LISTEN hands every finished piece of speech to Session.hear() and acts on what it returns
  (a list of `Do`).
- WORK takes one task at a time from Session.next(), asks before_step() before every step
  and says finish(). A task has a generation number (`gen`); a changed or stopped task gets
  a new one or none, so an old run finds out at its next step and never acts again.

What his words mean (label): start / end the mode, shut down, stop the task, clear all,
pause, continue, a correction, an addition, an answer, a new request, half a request (wait
for the rest), or nothing for Jarvis. Whether words ask for something is decided outside
(`judge`), with today's own checks; this module never loosens them.

"Hey Jarvis" inside the mode only says "the next words are mine". It never cancels a task,
clears the queue or restarts the session (his message of 2026-12-22). Outside the mode his
rule 29 stays as it is.
"""
from __future__ import annotations

import collections
import re
import threading
import time
from dataclasses import dataclass, field, replace

from . import control_job, control_meant, control_order, control_stop, control_words

DEFAULTS = {
    "enabled": False,
    # One conversation with Claude for the whole session (jarvis.control_talk): it remembers,
    # answers in the box and asks. false: every request on its own, as before.
    "conversation": True,
    "answer_model": "",        # a stronger model for what it reads on screen; "" = Haiku
    "switches": "",            # how Claude is asked, "" = control_brain.SWITCHES; "check=off", or "old" for all of them off
    "brain": "claude",         # or local_first / local: a model on this PC (jarvis.control_local)
    "asks": "careful",         # "few": only the riskiest steps wait for "allowed" (jarvis.control_tier)
    # Over PC sound: 0 = one "Hey Jarvis" per command. Above 0, one opens a run of commands
    # that ends after this long without a request (8 was the plan; nothing has shown yet
    # that a video's speech stays out of a run).
    "run_s": 0.0,
    # Another app has the microphone (a call, or a tab that kept it). "free": his words count as in a quiet room
    # (owner, 24 Dec 2026: "it should work even when I'm on calls"); what the PC plays, so also who he talks to, still
    # needs "Hey Jarvis". "wake": every order needs it, as before.
    "calls": "free",
    "hold_s": 6.0,             # half a request waits this long for its other half
    # He is given more time (owner, 23 Dec 2026: "It can start acting on it in the background, but it should also keep
    # listening"). pause_s: an order is over only after this much more silence; Claude is asked in the first short
    # pause all the same. more_s: what he adds this soon after is part of the order while nothing of it was done, and
    # its first step waits while he speaks. 0 = off, as before.
    "pause_s": 0.0,
    "more_s": 0.0,
    "after_s": 1.5,            # what can't be taken back is done no earlier than this after his last word
    "bare_s": 1.2,             # "play" alone: this long, then it is taken as it is
    "answer_s": 30.0,          # a question of Jarvis's waits this long
    "correct_s": 30.0,         # "no, the other one" may mean a task finished this long ago
    "max_waiting": 10,         # requests waiting at once
    "cloud_usd_hour": 0.30,    # ElevenLabs per hour of speech (0.22 + 0.08 key terms)
    "session_usd": 0.15,       # then this session hears locally
    "day_usd": 0.30,
    # The two limits above are for the hearing only. Claude has none (owner, 23 Dec 2026: "no limits"): he is told
    # each time control mode has spent this many rupees more this month. 0 = never.
    "remind_rs": 50.0,
    "limit_rs": 0.0,           # ... for whoever wants one: over it this month Claude isn't asked. 0 = none, as he wants it
    "cached_tabs": False,      # try Brave's tab strip in one cached call, used only when equal and faster (tab_cached)
    "utterance_s": 30.0,       # sound kept for one piece of speech, at most
    "socket_s": 600.0,         # a cloud connection is renewed at this age (at a silence)
    "socket_max_s": 840.0,     # ... and even in the middle of a sentence at this one
    "retry_s": 20.0,           # after a network error: local hearing for this long, doubling
}


@dataclass(frozen=True)
class Heard:
    """One piece of speech, as heard."""
    text: str
    at: float                  # when he began to say it
    end: float                 # when he stopped
    alt: str = ""              # the second hearing
    uid: int = 0               # which utterance: live and final text of one share it
    final: bool = True
    wake: bool = False         # it began with "Hey Jarvis", or follows one said on its own
    pc_sound: bool = False     # the PC played sound, or nobody can say the voice is his room's
    own: bool = True           # today's own-sound, echo and voice checks passed
    elsewhere: str = ""        # "call", "dictating", "game": only "Hey Jarvis" counts
    info: object = None        # the caller's own notes; they go along to the task
    hindi: str = ""            # what the Hindi hearing made of it, in Hindi letters

    def hearings(self) -> list[str]:
        """Every hearing of these words. A stop or a way out counts in any of them."""
        return [t for t in dict.fromkeys((self.text, self.alt, self.hindi)) if plain(t)]


@dataclass(frozen=True)
class Request:
    """judge()'s answer: the words ask for something."""
    key: object                # the same for two hearings of the same request
    quick: bool = False        # small, reversible, a clear end state: volume, pause
    window: str = ""           # the app or window it needs ("" = none, "?" = not known)
    closed: bool = False       # can't sensibly go on, so it may start on live text


SORT_S = 3.0                   # a new order: so long a running job waits to hear whether it belongs to it (Task.sorted)


@dataclass
class Task:
    id: int
    words: str
    key: object = None
    window: str = ""
    quick: bool = False
    state: str = "queued"      # queued, waiting ("continue" first), running, paused, over
    gen: int = 0
    about: str = ""            # a correction / addition: the request it belongs to
    done: list = field(default_factory=list)       # steps that ran, in words
    undo: list = field(default_factory=list)       # their known reverses (newest last)
    look: bool = False         # look at the screen afresh before the next step
    ended: float = 0.0
    alt: str = ""              # the second hearing of these words
    uid: int = 0               # the utterance it came from
    wake: bool = False         # "Hey Jarvis" was said for it
    answer: bool = False       # his reply to Jarvis's question, not a request
    no_lane: bool = False      # no lane of the PC could do it beside the one that runs: Claude
    fixes: bool = False        # it changed the request that ran, which was cut short for it
    info: object = None        # Heard.info
    heard: Heard | None = None # the words as they were heard, while the rest of them may still come
    job: object = None         # control_job.Job, once it is under way: a long one can stand still (Session.jobs)
    sorted: bool = False       # it is known whether it can be done beside what runs, or belongs to it
    stopped: bool = False      # the order that ran was ended for it (drop_current)
    born: float = field(default_factory=time.monotonic)
    holds: list = field(default_factory=list)    # orders that stand still until Claude knows which one these words are about
    stepped: float = 0.0       # when its last step began


@dataclass(frozen=True)
class Do:
    """Something for the caller. what: "run" (a task may be waiting: WORK calls next()),
    "beside" (run this quick task now), "cancel" (gen stops now), "undo" (functions, newest
    first, before anything else runs), "answer" (text, to the waiting question: its task is
    the next one), "no_answer" (the question waited long enough), "box" (show text), "hide",
    "stopped" (everything ended: say so at once), "sound_low", "sound_back", "on", "off",
    "shut_down"."""
    what: str
    text: str = ""
    task: Task | None = None
    gen: int = 0
    undo: tuple = ()


# ---- what the words mean -------------------------------------------------------------------

_LEAD = r"(?:(?:hey |hi |ok |okay )?jarvis )?(?:please |now |ok |okay |and )?"
# "Control mode" as the recognisers write it (his trial, 22 Dec 2026: "Open control", "Open
# control mutes."). Opening and leaving must work the first time.
_MODE = (r"(?:remote )?controls? (?:modes?|mods?|moods?|modem|more|mute[sd]?|moat|mote|moved?|"
         r"mold|mole|road|note|mord)")
# What the recogniser made of "mode": node, model, moon, load. Never a real thing's name.
_ODD = (r"(?:remote )?control(?:s|led|ler)? (?!menu|map|room|mouse|music|light|level|list|link|"
        r"note|name|new|next)[mnl]\w{2,4}\b")
_OUT = (r"(?:exits? out of|exits?|exist|exiting|excite|close|end|stop|leave|leaving|quit|kill|shut down|"
        r"shut off|turn off|turn of|switch off|get out of|come out of|disable|terminate|deactivate|cancel)")
_THING = r"(?: (?:it|that|this|the task|this task|that task|the current (?:one|task)))?"
_RX = {k: re.compile(rf"^{_LEAD}(?:{v})(?: please| now| for now| jarvis| okay| ok| thanks|"
                     r" thank you)*$") for k, v in {
    "end": rf"(?:i said )?{_OUT} (?:the |this |from )?(?:{_MODE}|{_ODD}|controls?|"
           rf"mode)|(?:turn|switch) (?:the )?(?:{_MODE}|{_ODD}) off|exit exit|quit|"
           rf"and {_MODE}|{_MODE} (?:ko |se )?(?:(?:off|of)(?: [kc]ar(?:r?o+w?|r?ow| do)?)?|(?:exit|end|close|stop|kill|band|bandh)(?: [kc]ar(?:r?o+w?|r?ow| do)?)?|bahar nikl(?:o|na|do))|"
           rf"(?:band|bandh|off|exit|close) [kc]ar(?:r?o+w?|r?ow| do)? {_MODE}|exit [kc]ar(?:r?o+w?|r?ow| do)?|exit|exit (?:it|now)|stop listening(?: to me)?",
    "start": rf"(?:(?:can|could|will) you |yeah |yes |i said )*(?:open|opens|opened|opening|"
             rf"start|starting|turn on|enter|switch on|begin|go into|go to|switch to|activate|"
             rf"enable) (?:the |a |up )?(?:{_MODE}|{_ODD}|control)(?: (?:open|start) {_MODE})?|"
             rf"(?:open|opening|start) controls|"
             rf"(?:remote )?control mode(?: on| chalu [kc]ar(?:r?o+w?|r?ow| do)?)?|{_MODE} (?:on|chalu [kc]ar(?:r?o+w?|r?ow| do)?)",
    "shut_down": r"shut ?down|shut yourself down",
    "clear": r"(?:cancel|stop|clear|drop|forget) (?:everything|all(?: of (?:it|them|that))?|"
             r"the (?:queue|list)|sab(?: kuch)?)|sab (?:cancel|band|bandh) [kc]ar(?:r?o+w?|r?ow| do)",
    "stop": rf"terminate|stop{_THING}|stop stop|cancel{_THING}|wait|no wait|leave it|"
            r"never ?mind|forget it|rehne do|ruko|ruk jao|bas",
    "pause": r"pause (?:the task|this task|that task|the current (?:one|task))|hold on|"
             r"wait a (?:second|sec|minute|moment|bit)|one (?:second|sec|minute|moment)|ek minute",
    "resume": r"continue|carry on|go on|go ahead|keep going|resume(?: (?:it|the task|that))?|"
              r"(?:continue|carry on) with (?:it|that|the task|the rest)|aage badho|jaari rakho",
}.items()}
_FILLER = r"(?:(?:la|hey|hi|ok|okay|jarvis|please|now|and|um|uh|so) )*"
_DO = r"(?:[kc]ar(?:r?o+w?|r?ow| do)?|kijiye|dena|do)"
_PHRASE = (rf"(?:{_OUT}|go out of) (?:the |this |from |out of )?(?:{_MODE}|control node|control model|mode)|"
           rf"(?:exits?|exist|exiting|quit) controls?|"
           rf"(?:turn|switch) (?:the )?{_MODE} (?:off|ko band {_DO}?)|{_MODE} (?:turn )?off|"
           rf"{_MODE} (?:ko |se )?(?:band|bandh|off|of|exit|close|stop|kill|khatam|hatao|hata|chhod\w*|"
           rf"chod\w*|bahar \w+|nikl\w+)(?: {_DO})?|(?:band|bandh|off|exit|close) {_DO} {_MODE}|"
           rf"(?:i'm|i am|im) (?:done|finished) with (?:the )?{_MODE}")
# The sentence ENDS with a full exit phrase (words before it don't block: "yes, arre yaar, it's
# not working, exit control mode"); the guard words below mean it was only mentioned, asked
# about, reported, quoted or typed: a question, "when / if", a reminder, "he said", "type ...".
_LEAVES = re.compile(rf"(?P<lead>.*?)\b(?:{_PHRASE})"
                     r"(?: please| now| right now| immediately| jarvis| okay| ok| thanks| thank you|"
                     r" yaar| bhai| that'?s all| thats all)*$")
_MENTION = re.compile(
    r"^(?:did|does|do|should|will|would|is|are|was|were|has|have|why|what|when|where|who|which|"
    r"how|if|the|a|an)\b|\b(?:when|if|how|what|why|did|does|remind|reminds|reminder|type|write|say|says|"
    r"said|saying|tell|told|ask|asked|search|google|message|send|play|read|note|wanted|wants|"
    r"he|she|they|him|her|them|his|their|mummy|papa|mom|dad|can i|could i|may i|tried|trying|"
    r"about|called|named|titled)\b|"
    r"(?:\b(?:don'?t|never|not|no|mat|nahi|nahin)|n't)(?: (?:you|ever|to|dare|please|just|even))*$")
_DEVANAGARI = re.compile(r"\u0915\u0902\u091f\u094d\u0930\u094b\u0932\s*\u092e\u094b\u0921\s*"
                         r"(?:\u092c\u0902\u0926|\u092c\u0928\u094d\u0926|\u0911\u092b|\u0916\u0924\u094d\u092e)"
                         r"(?:\s*(?:\u0915\u0930\u094b|\u0915\u0930 \u0926\u094b))?\W*$")
# These end everything, the queue too; "wait", "leave it" only what runs.
_ALL_STOP = re.compile(r"\b(?:terminate|stop)\b")
# Stops that mean he doesn't want it at all ("wait" and "stop" may be taken up again).
_GIVES_UP = re.compile(r"\b(?:cancel|leave|never ?mind|forget|rehne)\b")
# "The second one", "that one", "again": they mean what was just done.
_POINTS = re.compile(rf"^{_LEAD}(?:(?:the |that |this )?(?:first|second|third|fourth|fifth|last|"
                     r"other|next|previous|same|top|bottom|left|right|middle)(?: (?:one|result|"
                     r"video|link|tab|window|folder|file|song|thing|option))|(?:that|this) one|"
                     r"(?:do |once )?(?:it |that |the same )?again|(?:do )?the same(?: thing)?|"
                     r"one more|(?:the )?(?:doosra|dusra|pehla|agla|wahi)(?: wala)?)"
                     r"(?: please| now)*$")
_CORRECT = re.compile(
    rf"^{_LEAD}(?:(?:no|nahi|nahin|nope|arre nahi)(?: no)*|not (?:that|this|it)(?: one)?|"
    r"sorry|actually|i meant?|i said|wrong(?: one)?|instead)\b[ ,]*(?P<rest>.*)$")
_ADD = re.compile(rf"^{_LEAD}(?:and |then |and then |aur )?(?:also|then|after that|"
                  r"once (?:that's|thats|it's|its) done|when (?:you're|youre|that's) done|"
                  r"uske baad|phir|aur)\b[ ,]*(?P<rest>.+)$")
_DONT = re.compile(rf"^{_LEAD}(?:don'?t|do not|never|mat)\b(?P<a>.*)$|\bmat (?:karo|kar|kijiye)"
                   r"\b|\bmat \w+o$")
_TALK = set("i i'm i'll i've we we're you you're he he's she she's they they're it's its "
            "that's there what why who how maybe yeah yes problem thanks thank way".split())
_PLAYS = re.compile(r"\b(?:play|put on|watch|resume|start|shuffle|laga\w*|baja\w*|chala\w*)\b")
_SMALL = set("the a an it that this one to on in of for me my please don't dont do not never "
             "mat karo kar kijiye anything something now".split())


def plain(text: str | None) -> str:
    """Small letters of ours, no signs. Hindi letters too: "रुको" is "ruko"."""
    t = control_words.roman(text).replace("\u2019", "'").lower()
    return " ".join(re.sub(r"[^\w' ]", " ", t).split())


def after_name(text: str | None) -> str:
    """The words without a "Hey Jarvis" in front."""
    return re.sub(r"^\W*(?:(?:hey|hi|ok|okay)\W+)?jarvis\b\W*", "", str(text or ""),
                  flags=re.I).strip()


def meaning(text: str | None) -> tuple[str, str]:
    """(label, the words that matter): start, end, shut_down, clear, stop, pause, resume,
    correct, add, dont, or "" for anything else. Whole phrases only, so "stop the music"
    and "continue watching Dark" are requests like any other."""
    t = plain(text)
    for label, rx in _RX.items():
        if rx.match(t):
            return label, t
    if _DONT.search(t):
        return "dont", t
    m = _CORRECT.match(t)
    if m:
        return "correct", _tail(text, m.group("rest"))
    m = _ADD.match(t)
    if m:
        return "add", _tail(text, m.group("rest"))
    return "", after_name(text)


def request_in(text: str | None) -> str:
    """The request as the queue will have it: "no, open the second folder" without the no."""
    label, words = meaning(text)
    return words if label in ("correct", "add") and plain(words) else str(text or "")


def _exit_lead_words(text: str | None) -> str | None:
    """The words before a full exit phrase that ends the sentence, or None when there is
    none or the lead says it was only mentioned (see _MENTION)."""
    m = _LEAVES.match(plain(text))
    if m is None:
        return None
    lead = m.group("lead").strip()
    return None if _MENTION.search(lead) else lead


def exit_lead(text: str | None, judge=None) -> str:
    """The words before the exit that are a command of their own ("open notepad exit control
    mode"), or "". Only with `judge`."""
    lead = _exit_lead_words(text)
    if not lead or re.fullmatch(_FILLER, lead + " "):
        return ""
    return lead if judge is not None and judge(lead) is not None else ""


_JOINS = re.compile(r"(?:^| )(?:and|aur|then|phir)$")


def order_first(text: str | None, judge=None) -> str:
    """The order that stands before the exit ("close paint and exit control mode"), or "": it is done, then the mode
    ends. A stop, a false start ("close this exit control mode") and "terminate" are none: out at once."""
    lead = _exit_lead_words(text)
    if not lead or "terminat" in plain(text):
        return ""
    order = lead
    while _JOINS.search(order):
        order = _JOINS.sub("", order)
    if not order or control_stop.read(order) or not (control_stop.orders(control_stop.words(order)) or judge is not None and judge(order) is not None):
        return ""
    from .control_floor import things
    return order if order != lead or things(order) else ""


def leaves(text: str | None, judge=None) -> bool:
    """The sentence ENDS with a full exit phrase ("exit / close / band karo ... control
    mode"): out at once, also over PC sound, in a call or a game. Words before it do not hold
    it back ("yes, arre yaar, it's not working, exit control mode"); a sentence that only
    mentions it (a question, "when / if / did / how", a reminder, a quote, "type ...", "he
    said ...") stays in. `judge` is only used by exit_lead."""
    if _DEVANAGARI.search(str(text or "")):
        return True
    return _exit_lead_words(text) is not None


# ---- a loose way out, in a finished sentence ----
# The mode by its name, also misheard. What may stand right behind it: nothing, a word for out, a little word.
# A noun there makes it something else ("the control mode video").
_NAMED = rf"(?:{_MODE}|(?:remote )?[ck]ontrol(?:s|led|ler|ling)? modes?)"
_BEHIND = (r"off|of|out|over|band\w*|bandh\w*|khatam|kh?atm|bas|done|finished|close|end|stop|exit|quit|kill|bye|"
           r"ko|se|ka|ki|kaa|ab|abhi|to|toh|bhi|hi|yaar|bhai|now|please|can|could|will|should|must|has|needs?|today|tonight|"
           r"for|any ?(?:more|longer)|altogether|completely|then|okay|ok|thanks?|thank|jarvis|hata\w*|chh?od\w*|chh?or\w*|"
           r"rehne\w*|bahar|nik\w*|and|is|it|switch|turn|shut|get|leave|no|right|will you|wapas|baa?hut|kaafi|kafi|enough|"
           r"nahi|nahin|mat|na|thing|stuff|zaroo?rat")
_AWAY = re.compile(
    r"\b(?:off|out|exit\w*|quit\w*|leav\w+|clos\w+|end|ends|ending|stop\w*|done|finish\w*|over|enough|no more|"
    r"(?:don'?t|do not|no longer) (?:need|want|require)|wrap\w*|rid|disable\w*|kill\w*|shut\w*|terminat\w+|"
    r"deactivat\w+|cancel\w*|bye|goodbye|that'?s (?:it|all)|thats (?:it|all)|bandh?\w*|kh?ata?m|nik[ka]*l\w*|bahar|baahar|"
    r"bas|hata\w*|chh?od\w*|chh?or\w*|rehne d\w+|(?:nahi|nahin) (?:chahiye|chaiye)|zaroo?rat (?:nahi|nahin))\b")
# He wants it to stay, or it is talk about the mode: asked, told, quoted, for later, or a thing of that name.
_STAYS = re.compile(
    r"\b(?:stay\w*|keep\w*|remain\w*|chalu|rakh\w*|later|baad|tomorrow|kal|yesterday|kaise|kaisa|kyu\w*|kyo\w*|kab|kya|"
    r"matlab|(?<!how )about|called|named|titled|jab|agar|unless|until|while|after|before|(?:was|went|got|did|does|do i|happens?)|"
    r"video|tutorial|window|tab|page|article|guide|button|word|setting\w*|(?:in|at|within) (?:\d+|one|two|three|four|five|"
    r"six|seven|eight|nine|ten|half|an?)\b(?! (?:sec|second)))\b|"
    r"\b(?:don'?t|do not|never|not|mat|na|nahi|nahin) (?:\w+ ){0,2}?(?:exit|quit|leav|clos|end|stop|turn|switch|shut|kill|"
    r"disable|band|khatam|nik|hata|chh?od|cancel|get)\w*|"
    r"\b(?:band|bandh|off|khatam|hata|chhod|chod|exit|close|end|stop)\w* (?:\w+ )?(?:(?:mat|nahi|nahin)\b|na (?:kar|ho|nik|kij))")
_IN_IT = re.compile(rf"\b(?:in|inside|during|within|while in|into|enter|open\w*|start\w*) (?:the |this )?{_NAMED}|"
                    rf"{_NAMED} (?:mein|me|men|main|pe|par|on|chalu|shuru)\b")
_ASKING = re.compile(r"^(?:and |but |so |ok |okay |hey |jarvis |arre )*(?:how(?! about)|what|when|where|who|which|why(?! don'?t)|"
                      r"is|are|was|were|does|did|has|have|do|should|may|can i|could i|may i|will it|would it)\b")
# "Enough controlling", "stop controlling my PC": the mode by what it does.
_CONTROLS = re.compile(r"\b(?:enough|stop|quit|done|finished|no more|end)(?: with| of)?(?: the| this| all this)? [ck]ontroll?ing"
                       r"(?: (?:the|my|this|mera|meri) (?:pc|computer|laptop|machine|system)| (?:it|now|please|today|"
                       r"for (?:today|now)|ab|yaar|bhai|thanks))*$|"
                       r"\b[ck]ontroll?ing (?:band|bandh|khatam|bas|over|off|done)\b")
_NORMAL = re.compile(r"\bnormal (?:wal[aei] )?(?:mode|jarvis)\b(?! (?:view|size|video|window))")
_BACK_TO = re.compile(r"\b(?:back|return\w*|switch|go|wapas|vapas|waapas|aa ?ja\w*|ho ?ja\w*|chal\w*|jao?|laut\w*|kar\w*|"
                      r"le ?aa?o?|resume|be)\b")
_ELSE_IN = re.compile(r"\b(?:excel|word|powerpoint|photoshop|camera|brave|chrome|browser|game|phone|vim|vlc|spotify|"
                      r"video|screen|view|window|picture|brightness|sheet|page|dark|light|night|headphones?)\b")
_IT_TOO = re.compile(r"\b(?:it|this|isko|isse|ise|usse|usko|yeh?)\b")


def leaves_loosely(text: str | None, judge=None) -> bool:
    """A finished sentence that says out in words of his own: the mode by its name and a word for out, off, done
    or enough with it ("bas ab control mode se nikal"). Not a question about it, what somebody said, a no or a
    later, and nothing that has the name only in it ("the control mode video"). What this doesn't see goes to
    Claude, who can leave as well."""
    raw = [plain(x) for x in re.split(r"[,.;:!?\n]+", str(text or "").replace("\u2019", "'"))]
    parts = [re.sub(r"^(?:and|but|so|then|aur|phir) ", "", p) for p in raw if p]
    for i, c in enumerate(parts):
        named = list(re.finditer(rf"\b{_NAMED}\b", c))
        how = bool(named) or bool(_CONTROLS.search(c)) or \
            bool(_NORMAL.search(c) and _BACK_TO.search(c) and not _ELSE_IN.search(c))
        if not how:
            continue
        before = " ".join(parts[:i])
        if _ASKING.search(c) or _STAYS.search(c) or _TOLD.search(before) or _TOLD.search(
                c[:named[0].start()] if named else c) or judge is not None and any(
                judge(p) is not None for p in parts[:i] if not re.fullmatch(_FILLER, p + " ")):
            continue
        if not named:
            return True
        if _IN_IT.search(c) or re.match(rf"(?! ?$| (?:{_BEHIND})\b)", c[named[-1].end():]):
            continue
        near = parts[i - 1:i] if i else []      # "I'm finished here, take me out ..." is in one part anyway
        after = [p for p in parts[i + 1:i + 2] if len(p.split()) <= 3 or _IT_TOO.search(p)]
        if _AWAY.search(c) or any(_AWAY.search(p) and not _STAYS.search(p) and not _ASKING.search(p)
                                  for p in (after or near if c.split()[-1:] == ["mode"] else after)):
            return True
    return False


_TOLD = re.compile(r"\b(?:if|when|remind\w*|type|typed|write|writes|wrote|say|says|said|saying|tell|told|ask|asked|"
                   r"search\w*|google|message|msg|text|send|play|read|note|open|find|show|minimi[sz]e|he|she|they|him|her|"
                   r"them|his|their|mummy|papa|mom|dad|bol\w*|kah[aeno]\w*|likh\w*|bata\w*|pooch\w*|puch\w*)\b"
                   r"(?<!i said)(?<!i say)")


def goes_out(text: str | None, judge=None) -> bool:
    """Does this finished sentence leave control mode?"""
    return leaves(text, judge) or leaves_loosely(text, judge)


def opens(text: str | None, alt: str | None) -> bool:
    """After "Hey Jarvis": is it "open control mode" in either hearing?"""
    if meaning(text)[0] == "start":
        return True
    return meaning(alt)[0] == "start" and re.search(rf"\b{_MODE}\b", plain(alt)) is not None \
        and re.search(r"\b(?:panel|cent(?:er|re))\b", plain(text)) is None


def in_full(text: str | None) -> bool:
    """"Open control mode", not just "open control"."""
    return meaning(text)[0] == "start" and re.search(rf"\b{_MODE}\b", plain(text)) is not None


def _tail(text: str | None, rest: str) -> str:
    """The last words of `text` as he said them (capitals, commas), as many as `rest`."""
    n = len(rest.split())
    words = str(text or "").split()
    return " ".join(words[-n:]) if n else ""


def _shares(a: str, b: str) -> bool:
    """Do two requests share a word that means something ("don't play it" / "play Dark")?"""
    return bool((set(plain(a).split()) - _SMALL) & (set(plain(b).split()) - _SMALL))


# ---- he takes the running order back -----------------------------------------------------------

# A no about what is being done. A plain "no" or "nahi" in front of new words is a correction (_CORRECT).
_BACK = frozenset("""not never mat nahi nahin nai stop cancel wait hold hang leave leaving later rehne rehnede chhod chhodo
chod chodo forget skip drop abort undo instead terminate ruk ruko rukja rukna bas""".split())
_BACK_PHRASE = re.compile(r"\bchang\w+ (?:my|the) mind\b|\b(?:scratch|scrap) (?:that|it)\b|\b(?:on )?second thoughts?\b|"
                          r"\b(?:wrong|galat|glat) (?:person|one|number|chat|guy|man|window|page|tab|file|name|aadmi)\b|"
                          r"\bby mistake\b|\bgalti se\b|\bi (?:did|do|have|had) not (?:mean|want|say|said|ask|asked)\b")
# "I don't think so", "she can't come": somebody else is told about it. "That's not right" is about the order.
_SOMEBODY = frozenset("i we you they he she there who what why how which".split())
_HELPS = frozenset("do does did will would can could should is are am was were have has had to just really".split())
# "Don't forget the milk", "don't let me ...": asks for something.
_ASKS_IT = re.compile(r"\b(?:do not|never|mat) (?:forget|let|worry)\b")
# "Wait, what's the time?": a question in between, and the order goes on.
_WAITS = frozenset("wait hold hang ruk ruko rukja rukna on a second minute sec moment".split())
_QUESTION = re.compile(r"^(?:what|when|who|whose|where|why|how|which|is|are|was|were|did|does|kya|kab|kaun|kahan|kitn\w*)$")
_SEND = re.compile(control_order._SENDS)
# "Mail Rohan the work is not done", "Riya ko bolo mat aana": an order for a message, whose no is in its text.
_TELLS = re.compile(rf"^(?:(?:please|now|and|then|also|ok|okay|hey|jarvis|aur|phir) )*(?:{control_order._SENDS}) (?!it\b|that\b|this\b)\w|"
                    r"\bko (?:\w+ )?(?:bol|bhej|likh|bata|kah|keh)\w*")


def full_stop(text: str | None) -> str:
    """"stop", "no" or "wait" when a short line says nothing else ("stop right now", "kaam band karo", "no no no"),
    or "" (jarvis.control_stop). While something runs the first two end all of it, the queue too: his 334."""
    kind = control_stop.read(text)
    return "" if kind == "doubt" else kind


def takes_back(words: str, running: str, judge=None) -> bool:
    """Do these words take back the order that runs ("wait, don't send that", "leave it", "not Asha, Riya")?
    Whatever stands before it. A clause that asks for something else counts only with a no about the running
    order in it. In doubt it does: a stopped order costs him one sentence, a sent message can't be unsent."""
    now = set(control_words.in_full(running)) - _SMALL - _SOMEBODY - _HELPS - {"allow", "allowed"}
    fresh = False                                # an order of its own came first
    ws = control_words.in_full(words)
    first = next((i for i, w in enumerate(ws) if w not in _WAITS), len(ws))
    if first and first < len(ws) and _QUESTION.match(ws[first]) and not now & set(ws) and _BACK.isdisjoint(ws[first:]):
        return False
    for clause in re.split(r"[,.;:!?]+|\s[-\u2013\u2014]\s|\b(?:but|lekin)\b", str(words or "").replace("\u2019", "'")):
        ws = control_words.in_full(clause)
        if not ws or _ASKS_IT.search(" ".join(ws)):
            continue
        own = judge is not None and judge(clause) is not None or _TELLS.search(" ".join(ws)) is not None
        own = own and bool(set(ws) - _BACK - _SMALL - _HELPS)        # "bas karo" asks for nothing else
        if any(w in _BACK and _about(ws, i, now, running) for i, w in enumerate(ws)):
            return True
        if own and {"later", "instead"} & set(ws) and {"it", "that", "this", "usko"} & set(ws[1:3]):
            return True                          # "do it later", "send it to Riya instead"
        if not own and not fresh and (_BACK_PHRASE.search(" ".join(ws)) or any(
                w in _BACK and not (i == 0 and w in ("nahi", "nahin", "nai")) and not _talk_before(ws, i)
                for i, w in enumerate(ws))):
            return True
        fresh = fresh or own
    return False


def somebody_else(words: str, running: str, judge=None) -> bool:
    """"Sorry, Riya", "actually Riya ko" while a message to Asha is on its way: a name, and nothing else."""
    label, rest = meaning(words)
    ws = control_words.in_full(rest)
    return label == "correct" and 0 < len(ws) <= 3 and not set(ws) <= _SMALL and _TALK.isdisjoint(ws) and \
        (judge is None or judge(rest) is None) and \
        any(_SEND.fullmatch(w) for w in control_words.in_full(running))


def _talk_before(ws: list[str], i: int) -> bool:
    while i and ws[i - 1] in _HELPS:
        i -= 1
    return bool(i) and ws[i - 1] in _SOMEBODY


def _about(ws: list[str], i: int, now: set, running: str) -> bool:
    """Is the no at `i` one about the running order: its verb ("don't send", "mat bhejo") with nothing of its
    own after it, or a word of it ("not Asha", "Asha ko mat")?"""
    after = ws[i + 1:i + 5]
    if now & (set(after) | set(ws[max(0, i - 2):i])):
        return True
    after = [w for w in after if w not in ("want", "wanted", "wanna", "need", "mean", "meant")]
    verbs = [w for w in (*after[:2], *ws[max(0, i - 1):i]) if _SEND.fullmatch(w)]
    rest = [w for w in after if w not in _SMALL and w not in verbs and w not in _HELPS and
            w not in ("her", "him", "them", "usko", "yet", "de", "dena", "na", "hai", "to")]
    return bool(verbs) and not rest and any(_SEND.fullmatch(w) for w in control_words.in_full(running))


def asks_same(hearings, judge) -> Request | None:
    """The request, when every hearing that has words makes the same one."""
    got = [judge(t) for t in hearings if plain(t)]
    if not got or any(g is None or g.key != got[0].key for g in got):
        return None
    return got[0]


# ---- the session ---------------------------------------------------------------------------

# A line cut off in the middle: it ends in a joining word, so more is surely coming.
_CUT = re.compile(r"\b(?:on|the|a|an|to|and|of|for|in|my|with|from|some|by|or|is|at|then|"
                  r"but|about|into|onto)$")


def _long_cut(text: str | None) -> bool:
    """3+ words that stop on a joining word ("I want to go to"): never hidden."""
    t = plain(text)
    return len(t.split()) >= 3 and _CUT.search(t) is not None


class Session:
    """See the module. judge(text) -> Request | None: do these words, whole, ask Jarvis for
    something (today's lanes and evidence checks)? unfinished(text): do they stop half way
    (jarvis.turn.extra)? Every method may be called from any thread."""

    def __init__(self, judge, unfinished, cfg: dict | None = None):
        self.cfg = {**DEFAULTS, **(cfg or {})}
        self.judge, self.unfinished = judge, unfinished
        self.skips = None                        # control_talk.Talk.skips
        # The conversation is on (jarvis.control_talk): gate(text) -> bool, may these words be
        # for Jarvis? His words then go to it whole; what they correct or add to is its to know.
        self.gate = None
        self.room = lambda words: False      # are these words surely for somebody in the room?
        self.on = False
        self._lock = threading.RLock()
        self._ids = self._gens = 0
        self.ignored = 0                     # words that were not for Jarvis: a count only
        self._seen: collections.deque = collections.deque(maxlen=32)    # utterances used up
        self._clear()

    def _clear(self) -> None:
        self.current: Task | None = None
        self.waiting: list[Task] = []
        self.beside: dict[int, Task] = {}
        self.jobs: list[Task] = []           # long ones that stand still between two steps while others run (halt, next)
        self.last: Task | None = None        # the last finished one ("no, the other one")
        self._half: Heard | None = None
        self._told: Heard | None = None      # the half that Claude said is one (incomplete)
        self._stopped = ""                   # what he stopped and may still take up again
        self.leaving = False                 # he said out behind an order: the mode ends when that is over
        self._run_until: float | None = None
        self._question: tuple[str, float, float] | None = None       # text, since, for how long
        self._early: tuple[int, Task, float] | None = None

    def terminate(self) -> list[Do]:
        """His stop word, from wherever it is heard today (the trained ear too). Everything
        ends: what runs, what runs beside it, the queue and a question (message 334)."""
        with self._lock:
            return self._stop(all_of_it=True) if self.on else []

    def newest(self) -> int:
        """The number of the last request that was taken."""
        return self._ids

    def _under_way(self) -> list[Task]:
        return [t for t in (self.current, *self.beside.values(), *self.jobs) if t is not None]

    # ---- LISTEN ----

    def hear(self, h: Heard) -> list[Do]:
        with self._lock:
            if h.uid and h.uid in self._seen:
                return []                    # never twice for the same utterance
            if not h.final:
                return self._live(h)
            if h.uid:
                self._seen.append(h.uid)
            early, self._early = self._early, None
            if early is not None:
                kept = early[0] == h.uid and self._still(early[1], h)
                if kept:
                    return self._asked(h)
                out = self._undo_early(early[1])
            else:
                out = []
            return out + self._hear(h)

    def _hear(self, h: Heard) -> list[Do]:
        label, words = meaning(h.text)
        if not self.on:
            if label == "start" and h.wake:
                self._clear()
                self.on = True
                return [Do("on", "Control mode")]
            return []
        if any(goes_out(t, self.judge) for t in h.hearings()):
            if self.gate is not None and self._his_turn(h) and any(order_first(t, self.judge) for t in h.hearings()):
                out = self._talk(h, "", own=True)        # the order first, by the whole sentence
                if out is not None:
                    self.leaving = True      # control_live leaves once nothing runs or waits for him
                    return out
            return self.close()              # always, whoever's turn it is
        if not label and meaning(h.alt)[0] == "end" and self.judge(words) is None:
            label = "end"                    # only the second hearing got it
        if h.own and any("terminate" in plain(t) and control_stop.read(t) == "stop" for t in h.hearings()):
            return self.terminate()          # his hard stop: at once, whoever's turn it is
        if not self._his_turn(h):
            self.ignored += 1
            return []
        if label == "dont":
            self.leaving = False             # "don't exit"
        if self._wants_normal(h):
            return self.close()
        opened = self._open_run(h)
        back = self._goes_on(h, label)
        out = self._mean(h, label, words)
        if out is None:
            self.ignored += 1
            return opened + back
        return opened + (self._asked(h) if not opened else []) + back + out

    def _goes_on(self, h: Heard, label: str) -> list[Do]:
        """With the conversation no complete order waits for a rest that may never come: Claude has it at once.
        When the rest does come ("remind me at" ... "seven thirty") and nothing was done yet, the two are one
        order again, as if the first had been held. An order of its own never becomes part of another."""
        t = self._went_on(h, label)
        if t is None:
            return []
        out = []
        if t is self.current:
            self.current = None
            out.append(Do("cancel", gen=t.gen))
        else:
            self.waiting.remove(t)
        t.state, self._half = "over", replace(t.heard, text=t.words)
        return out

    def _went_on(self, h: Heard, label: str) -> Task | None:
        """The order these words are the rest of: he stopped half way, or he took a breath (more_s). None: they are
        their own, or something of it was done already (then Claude gets them as the next thing he says)."""
        words = after_name(h.text)
        if self.gate is None or self._half is not None or self._question is not None or h.wake or \
                label in ("end", "start", "shut_down", "clear", "stop", "pause", "resume") or \
                not plain(words) or self.judge(words) is not None or \
                any(control_stop.read(t) for t in h.hearings()):
            return None
        t = self.waiting[-1] if self.waiting else self.current
        if t is None or t.heard is None or t.answer or t.quick or t.done or t.state not in ("queued", "running"):
            return None
        gap = h.at - t.heard.end
        if gap <= self.cfg["more_s"] and label in ("", "add", "correct") and not self.room(words):
            return t
        return t if self.unfinished(t.words) and gap <= self.cfg["hold_s"] and self.gate(words) else None

    def adds_to(self, gen: int, h: Heard) -> bool:
        """Are these words the rest of the order `gen`, of which a step was done already ("the subscribe one I mean")?
        By _went_on's rules, said within more_s of the order or of its last step, and only while nothing of it is past
        taking back (Job.fixed). A long job gives way by itself (gives_way), and Claude hands words to it (join)."""
        with self._lock:
            t, words = self.current, after_name(h.text)
            if t is None or t.gen != gen or t.state != "running" or not t.done or t.answer or t.quick or t.heard is None or \
                    t.job is None or t.job.fixed or t.job.long() or self.gate is None or self._question is not None or \
                    h.wake or h.at - max(t.heard.end, t.stepped) > self.cfg["more_s"]:
                return False
            return meaning(h.text)[0] in ("", "add", "correct") and len(plain(words).split()) > 1 and self.judge(words) is None and \
                not self.room(words) and not control_meant.only_asks(words) and not any(control_stop.read(x) for x in h.hearings())

    def added(self, gen: int) -> Task | None:
        """What he said next, while the order `gen` runs, if it is the rest of that one."""
        with self._lock:
            t = self.waiting[0] if self.waiting else None
            return t if t is not None and t.state == "queued" and not (t.fixes or t.answer or t.quick) and t.heard is not None and \
                self.adds_to(gen, t.heard) else None

    def incomplete(self, gen: int) -> list[Do]:
        """Claude says that these words stop half way: they wait for the rest, which may be here already."""
        with self._lock:
            t = self._of(gen)
            if t is None or t.heard is None:
                return []
            rest = self.waiting[0] if self.waiting else None
            if rest is not None and rest.state == "queued" and rest.heard is not None and not rest.fixes and \
                    rest.heard.at - t.heard.end <= self.cfg["hold_s"]:
                rest.words, rest.alt = f"{t.words} {rest.words}", ""
                rest.key, rest.quick, rest.heard = ("words", plain(rest.words)), False, replace(rest.heard, at=t.heard.at)
                return []
            self._half = self._told = replace(t.heard, text=t.words)
            return [Do("box", f"{t.words} ...")]

    def _wants_normal(self, h: Heard) -> bool:
        """"Go back to normal", "ab sunna band karo": the mode by what it is, with no other thing in the line."""
        return control_stop.normal_again(after_name(h.text)) or any(
            control_stop.normal_again(after_name(t)) for t in h.hearings()) and self.judge(h.text) is None

    def _his_turn(self, h: Heard) -> bool:
        """Today's way of telling his commands from other sound: "Hey Jarvis", or a quiet
        PC. Over PC sound one "Hey Jarvis" opens a run of commands."""
        if h.wake:
            return True
        if h.elsewhere or not h.own:
            return False
        return not h.pc_sound or (self._run_until is not None and h.at <= self._run_until)

    def _open_run(self, h: Heard) -> list[Do]:
        if not (h.wake and h.pc_sound) or h.elsewhere or self._run_until is not None or \
                self.cfg["run_s"] <= 0:
            return []
        self._run_until = h.end + self.cfg["run_s"]
        return [Do("sound_low")]

    def _asked(self, h: Heard) -> list[Do]:
        """A request (not just any words) keeps the run of commands open."""
        if self._run_until is not None:
            self._run_until = max(self._run_until, h.end + self.cfg["run_s"])
        return []

    def _mean(self, h: Heard, label: str, words: str) -> list[Do] | None:
        """What to do about his words, or None: nothing in them for Jarvis."""
        if label == "end":
            return self.close()
        if label == "shut_down":
            return self.close() + [Do("shut_down")]
        if label == "start":
            return [Do("box", "Control mode is already on.")]
        if label == "clear":
            return self._drop_all()
        own = self.runs() and self._names_its_own(h)
        kinds = set() if own else self._stops(h)
        if self.skips is not None and self._question is not None and not self.runs() and all(map(self.skips, h.hearings())):
            label = ""                           # "leave it", to what a routine asked, is an answer (control_talk)
        if "stop" in kinds and self._question is None and control_stop.beside(after_name(h.text), self.judge):
            kinds = {"doubt"}                    # "stop bothering people and play jazz": the order beside it isn't lost
        elif "stop" in kinds or "no" in kinds and self._question is None:
            return self._stop(all_of_it=True)
        if label not in ("stop", "pause") and "wait" in kinds:
            label = "stop"                       # "wait wait": the queue is kept for "continue"
        if "doubt" in kinds and (control_stop.read(after_name(h.text)) == "stop" or self._taken_back(h) is None or not self._own_order(h)):
            # "Stop the blender" while a message goes out: stop first, then Claude hears what he said.
            words = after_name(h.text)
            one = self._one_of(h)
            return self._give_way(self._task(words, Request(key=("words", plain(words)), window="?"), h,
                                             after_name(h.alt), fixes=True), one is None, one)
        if own:
            return self._talk(h, "", own=True) if self.gate is not None else self._new(h, after_name(h.text))
        if label == "stop":
            self._half = None
            if self._busy():
                cur = self.current           # "wait", "stop": "carry on" comes back to it
                out = self._stop(all_of_it=_ALL_STOP.search(plain(h.text)) is not None)
                self._stopped = cur.words if cur is not None and self.gate is not None and \
                    not _GIVES_UP.search(words) else ""
                return out
            if self.gate is not None:
                return self._talk(h, "")
            return self._new(h, words) if self.judge(words) is not None else None
        if label == "pause":
            return self._pause("Paused. Say \"continue\".") if self.current else None
        if label == "resume":
            if self._held():
                stopped, self._stopped = self._stopped, ""
                if stopped:                  # first what he stopped, then the queue
                    w = after_name(h.text)
                    self.waiting.insert(0, self._task(w, Request(key=("words", plain(w)), window="?"),
                                                      h, about=stopped))
                return self._resume()
            if self.gate is not None:
                return self._talk(h, label)
            return self._new(h, words) if self.judge(words) is not None else None
        if self.gate is not None:
            return self._talk(h, label)
        if self._question is not None and h.at >= self._question[1] and \
                label not in ("add", "dont"):
            # His fresh words after the question. Whether they say yes is decided where it
            # is today (jarvis.confirm); screen text never comes this way.
            self._question = None
            t = self._task(after_name(h.text), Request(key=("answer",)), h, after_name(h.alt))
            t.answer = True
            self.waiting.insert(0, t)
            return [Do("answer", t.words, t), Do("run")]
        if label == "dont":
            return self._dont(h.text)
        if label == "correct":
            return self._correct(h, words)
        if label == "add" and (self.current or self.waiting):
            return self._new(h, words, add=True)
        about = self._points_at(h)
        if about is not None:
            t = self._task(words, Request(key=("points", plain(words)), window="?"), h,
                           after_name(h.alt), about=about.words)
            self.waiting.append(t)
            return [Do("box", f"Next: {words}")] if self.current else [Do("run")]
        return self._new(h, words)

    def _names_its_own(self, h: Heard) -> bool:
        """"Stop the video and open Gmail" while a message goes out: every hearing with a stop, a don't or a leave
        in it is about other things, so nothing that runs is stopped (control_stop.own_order)."""
        now = " . ".join(t.words for t in (*self._under_way(), *self.waiting))
        half = self._half is not None and h.at - self._half.end <= self.cfg["hold_s"]
        about = [t for t in map(after_name, h.hearings()) if control_stop.read(t) or meaning(t)[0] in ("dont", "stop", "pause", "correct") or
                 takes_back(t, now, self.judge) or control_stop.beside(t, self.judge)]
        return not half and bool(about) and self._question is None and all(control_stop.own_order(t, now, self.judge) for t in about)

    def _give_way(self, t: Task, hold: bool, off: Task | None = None) -> list[Do]:
        """What runs ends (off: only that one of them) and `t`, his words about it, comes first. hold: they are no
        order of their own, so what waits behind waits for his "continue": never a message that he may have meant."""
        out = []
        for old in [off] if off is not None else self._under_way():
            out.append(Do("cancel", "stop" if hold else "", gen=old.gen))
            self._over(old)
        self._question = self._half = None
        if hold:
            for w in (*self.waiting, *self.jobs):
                w.state = "waiting"
        self.waiting.insert(0, t)
        return out + [Do("run")]

    def held(self) -> str:
        """What waits for his "continue" while nothing runs, in a line for the box, or ""."""
        behind = [t.state for t in (*self.waiting, *self.jobs)]
        return "" if self.current is not None or "waiting" not in behind or "queued" in behind or "halted" in behind else self._left("").strip()

    def _own_order(self, h: Heard) -> bool:
        """"Stop, message Riya instead": a part of it asks for something else, and the queue goes on after it."""
        return any(self.judge(c) is not None and not control_stop.read(c)
                   for t in h.hearings() for c in re.split(r"[,.;:!?]+", t) if plain(c))

    def _stops(self, h: Heard) -> set[str]:
        """What his hearings say about stopping (control_stop), while something runs. A second hearing doesn't
        end an order for a thing that the first one names, unless something risky is under way."""
        if not self.runs():
            return set()
        risky = any(control_stop.risky(t.words) for t in (*self._under_way(), *self.waiting))
        first = control_stop.read(h.text)
        kinds = {first}
        if first or risky or self.judge(h.text) is None:
            kinds |= {control_stop.read(t) for t in h.hearings()}
        if risky and control_stop.beside(after_name(h.text), self.judge):
            kinds.add("doubt")                   # "stop the rewrite and open Spotify"
        half = self._half is not None and h.at - self._half.end <= self.cfg["hold_s"]
        return kinds - {""} - ({"doubt"} if half or not risky else set())

    # ---- the conversation: his words go on whole ----

    def _mine(self, h: Heard) -> bool:
        """May these words be for Jarvis? The one decision: for the live text, the local look
        and the final words alike."""
        return h.wake or any(self.gate(t) for t in map(after_name, h.hearings()) if plain(t))

    def _talk(self, h: Heard, label: str, own: bool = False) -> list[Do] | None:
        """own: a line with a stop in it that is about something else than what runs."""
        words, alt = after_name(h.text), after_name(h.alt)
        rest = meaning(h.text)[1]
        if label == "correct" and meaning(rest)[0] == "stop" and self._busy():
            return self._stop()                  # "actually, stop"
        off = None if own else self._taken_back(h)
        if off is not None:                      # before anything else: a sent message can't be unsent
            self._half = None
            return self._take_off(off, h)
        half, self._half = self._half, None
        if half is not None and h.at - half.end <= self.cfg["hold_s"]:
            words, alt = f"{after_name(half.text)} {words}", ""
            h = Heard(words, half.at, h.end, wake=h.wake or half.wake, pc_sound=h.pc_sound,
                      uid=h.uid, info=h.info)
            label, rest = meaning(words)
        if not plain(words):
            return [] if h.wake else None        # just "Hey Jarvis": his next words count
        if self._question is not None and h.at >= self._question[1]:
            self._question = None
            t = self._task(words, Request(key=("answer",)), h, alt)
            t.answer = True
            self.waiting.insert(0, t)
            return [Do("answer", t.words, t), Do("run")]
        if label != "resume" and self.unfinished(words) and len(plain(words).split()) <= 2:
            # "Open the", "play": no order yet. Anything longer goes to Claude at once, which says so when it
            # is only half of one (incomplete); "go on" is all of it.
            if not self._mine(h) and not _long_cut(words):
                return None
            self._half = Heard(words, h.at, h.end, wake=h.wake, pc_sound=h.pc_sound,
                               uid=h.uid, info=h.info)
            return [Do("box", f"{words} ...")]
        if not self._mine(h):
            return None
        req = self.judge(words)
        if req is None or not req.quick:
            req = Request(key=("words", plain(words)), window="?")
        old = self.current
        if label == "dont" and old is None:
            for t in self.waiting:
                if _shares(words, t.words):
                    self.waiting.remove(t)
                    return [Do("box", f"Dropped: {t.words}")]
        if old is not None and (label == "dont" or
                                label == "correct" and self._fixes(h, rest)):
            # He changed his mind: the running one ends, and this comes first.
            return self._give_way(self._task(words, req, h, alt, fixes=True), not self._own_order(h), old)
        return self._take(words, req, h, alt=alt)

    def _taken_back(self, h: Heard) -> Task | None:
        """The task that these words take back, or None (takes_back)."""
        tasks = [t for t in (self.current, *reversed(list(self.beside.values())), *reversed(self.jobs), *self.waiting) if t is not None]
        if not tasks or tasks[0] in self.waiting:
            return None                          # nothing runs yet
        judge = self.judge
        if self._half is not None and h.at - self._half.end <= self.cfg["hold_s"]:
            def judge(_):                        # the rest of "message Riya that": his words for her
                return True
        now = " ".join(t.words for t in tasks)
        for words in map(after_name, h.hearings()):
            if not plain(words) or not (takes_back(words, now, judge) or somebody_else(words, now, judge)):
                continue
            said = control_stop.about_it(words) - _SMALL
            return max(tasks, key=lambda t: len(said & set(plain(t.words).split())))     # the first of equals
        return None

    def _one_of(self, h: Heard) -> Task | None:
        """"Stop the hotels one" while several are under way, a long job among them: the one that he names and no
        other. The rest go on. None: all of them may be meant."""
        said = {w for x in map(after_name, h.hearings()) for w in control_stop.about_it(x)} - _SMALL
        live = self._under_way()
        hit = [t for t in live if said & set(plain(t.words).split())]
        return hit[0] if len(hit) == 1 and len(live) > 1 and any(t.job is not None and t.job.long() for t in live) else None

    def _take_off(self, off: Task, h: Heard) -> list[Do]:
        words, alt = after_name(h.text), after_name(h.alt)
        if off in self.waiting:
            self.waiting.remove(off)
            out = [Do("box", f"Dropped: {off.words}")]
            if not self._own_order(h):
                return out                       # else what he orders beside it isn't lost
            return out + self._take(words, Request(key=("words", plain(words)), window="?"), h, alt=alt)
        if not self._mine(h) and meaning(h.text)[0] != "correct":        # nothing else in it for Jarvis
            if off is self.current and not self.jobs:
                return self._stop()
            return [*self._end_beside(off), Do("box", f"Stopped: {off.words}"), Do("run")] if off.job is not None and off.gen not in self.beside \
                else self._end_beside(off)
        # The running one ends, and what he says about it comes first.
        t = self._task(words, Request(key=("words", plain(words)), window="?"), h, alt, fixes=True)
        if self._which(h, off):
            return self._hold_all(t)
        return self._give_way(t, not (self._own_order(h) or self._one_of(h) is off), off)

    def _which(self, h: Heard, off: Task) -> bool:
        """Several are under way, long jobs, and his words name none of them ("that trip is off"): it isn't known which."""
        said = {w for x in map(after_name, h.hearings()) for w in control_stop.about_it(x)} - _SMALL
        live = self._under_way()
        return len(live) > 1 and all(t.job is not None and t.job.long() and t.gen not in self.beside for t in live) and \
            not said & set(plain(off.words).split())

    def _hold_all(self, t: Task) -> list[Do]:
        """None of them does anything more until Claude has read his words and said which one ends (stop_running)."""
        if self.current is not None:
            self.current.state = "paused"        # it halts before its next step, see gives_way
        t.holds = [w for w in (*self._under_way(), *self.waiting)]
        for w in (*self.waiting, *self.jobs):
            w.state = "waiting"
        self._question = self._half = None
        self.waiting.insert(0, t)
        return [Do("run")]

    def let_on(self, t: Task) -> list[Do]:
        """It is known now: the others go on."""
        with self._lock:
            held, t.holds = t.holds, []
            for w in held:
                if w.state == "waiting":
                    w.state = "halted" if w in self.jobs else "queued"
                elif w.state == "paused" and w is self.current:
                    w.state = "running"
            return [Do("run")] if held else []

    def several(self) -> bool:
        """More than one long job is under way."""
        with self._lock:
            return sum(t.job is not None and t.job.long() for t in (*self.jobs, self.current) if t is not None) > 1

    def drop_current(self) -> list[Do]:
        """The conversation found that he doesn't want the running one any more: the next
        one starts."""
        with self._lock:
            t = self.current
            if t is None:
                return []
            self.current, t.state = None, "over"
            return [Do("cancel", gen=t.gen), Do("run")]

    # ---- long jobs ----

    def ready(self) -> Task | None:
        """The long job whose turn it is, of the oldest ALIVE that don't wait for something."""
        able = sorted((t for t in self.jobs if t.state == "halted" and not t.job.asleep), key=lambda t: t.id)
        able = able[:control_job.ALIVE - (self.current is not None)]
        return next((t for t in self.jobs if t in able), None)

    def gives_way(self, gen: int, now: float) -> bool:
        """Between two steps of the long job `gen`: does another order come first?"""
        with self._lock:
            t = self.current
            if not self.on or t is None or t.gen != gen or t.job is None or self._question is not None:
                return False
            if any(w.state == "queued" and (w.sorted or w.answer or w.fixes or now - w.born > SORT_S) for w in self.waiting):
                return True
            return t.state != "paused" and now - max(t.job.since, t.job.began) > control_job.SLICE_S and self.ready() is not None

    def halt(self, gen: int) -> bool:
        """The running job stands still between two steps. False: it was stopped meanwhile."""
        with self._lock:
            t = self.current
            if not self.on or t is None or t.gen != gen:
                return False
            t.state = "waiting" if t.state == "paused" else "halted"
            self.current = None
            self.jobs.append(t)
            return True

    def wake(self, gen: int, line: str) -> list[Do]:
        """What a job waited for has come."""
        with self._lock:
            for t in self.jobs:
                if t.gen == gen:
                    t.job.line = line or "Nothing happened."
                    return [Do("run")]
            return []

    def job(self, order=None, but: int = 0) -> Task | None:
        """The long job with this number in Claude's list of orders; none given: the one that runs, else the newest."""
        with self._lock:
            all_ = [t for t in (*self.jobs, self.current) if t is not None and t.job is not None and t.gen != but]
            return next((t for t in reversed(all_) if order is None or order == t.job.order), None)

    def join(self, t: Task, said, order=None) -> bool:
        """These words of his belong to a long job: it gets them at its next question."""
        with self._lock:
            to = self.job(order, t.gen)
            if to is None or not to.job.add(said, t):
                return False
            to.words = f"{to.words}. {t.words}"
            if t in self.waiting:
                self.waiting.remove(t)
                t.state = "over"
            return True

    def end_job(self, gen: int) -> list[Do]:
        """Only this one of them ends."""
        with self._lock:
            t = next((t for t in self.jobs if t.gen == gen), None)
            return self._end_beside(t) if t is not None else []

    def _points_at(self, h: Heard) -> Task | None:
        """"The second one": the request it is said about, or None."""
        if _POINTS.match(plain(h.text)) is None:
            return None
        if self.waiting or self.current:
            return (self.waiting or [self.current])[-1]
        last = self.last
        return last if last is not None and h.at - last.ended <= self.cfg["correct_s"] else None

    def wants(self, h: Heard) -> bool:
        """Would hear() do anything with these words? Changes nothing. The free check on a
        local hearing: only what passes is sent to the cloud."""
        with self._lock:
            if not self.on:
                return False
            if any(goes_out(t, self.judge) for t in h.hearings()):
                return True
            if not self._his_turn(h):
                return False
            if h.wake or self._wants_normal(h):
                return True
            label, words = meaning(h.text)
            if self._went_on(h, label) is not None:
                return True
            if label in ("end", "shut_down", "start", "clear"):
                return True
            if label == "stop" and self._busy() or label == "pause" and self.current or \
                    label == "resume" and self._held():
                return True
            if self._stops(h):
                return True
            if label == "pause" and self.gate is None:
                return False
            if self.gate is not None and self._taken_back(h) is not None:
                return True
            if self._question is not None and h.at >= self._question[1]:
                return bool(plain(h.text))
            if self.gate is not None and not (
                    self._half is not None and h.at - self._half.end <= self.cfg["hold_s"]):
                return self._mine(h)
            if self._half is not None and h.at - self._half.end <= self.cfg["hold_s"]:
                return bool(plain(h.text))
            if label == "dont":
                return any(t is not None and (_shares(h.text, t.words) or
                                              set(plain(h.text).split()) <= _SMALL)
                           for t in [*self._under_way(), *self.waiting])
            if label == "correct":
                return bool(self.current or self.last or self.waiting or plain(words)) and \
                    self._fixes(h, words)
            if not plain(words):
                return False
            if self._points_at(h) is not None:
                return True
            return self.judge(words) is not None or self.unfinished(words) and \
                (self._may_ask(words) or _long_cut(words))

    # ---- new requests ----

    def _new(self, h: Heard, words: str, add: bool = False) -> list[Do] | None:
        half, self._half = self._half, None
        alt = meaning(h.alt)[1] if add else after_name(h.alt)
        if half is not None and h.at - half.end <= self.cfg["hold_s"]:
            # The other half of "open the ...". On its own only if the two make no request.
            joined = f"{after_name(half.text)} {words}"
            both = Heard(joined, half.at, h.end, wake=h.wake or half.wake,
                         pc_sound=h.pc_sound, uid=h.uid, info=h.info)
            label, rest = meaning(joined)
            if label == "correct":
                return self._correct(both, rest)
            if self.unfinished(joined) or self._ask(h, joined, "", half.wake) is not None:
                words, alt, h = joined, "", both
        if not plain(words):
            return [] if h.wake else None        # just "Hey Jarvis": his next words count
        if self.unfinished(words):
            if not h.wake and self.judge(words) is None and not self._may_ask(words) and \
                    not _long_cut(words):
                return None                      # 1 to 2 cut-off words only; 3+ never vanish
            self._half = Heard(words, h.at, h.end, wake=h.wake, pc_sound=h.pc_sound,
                               uid=h.uid, info=h.info)
            return [Do("box", f"{words} ...")]
        req = self._ask(h, words, alt, h.wake)
        if req is None:
            return None
        return self._take(words, req, h, add, alt)

    def _ask(self, h: Heard, words: str, alt: str, wake: bool) -> Request | None:
        """The request. One hearing that makes it is enough (his 83 real commands, 22 Dec
        2026: asking both lost half of them); where they differ Claude reads both. With "Hey
        Jarvis", words nobody recognises go to Claude too. A "don't" in either is never one."""
        both = asks_same((words, alt), self.judge)
        if both is not None:
            return both
        if any(_DONT.search(plain(t)) for t in (words, alt)):
            return None
        if wake or any(self.judge(t) is not None for t in (words, alt) if plain(t)):
            return Request(key=("words", plain(words)), window="?")
        return None

    def _may_ask(self, words: str) -> bool:
        """Half a request with no wake word: does it at least start like one?"""
        return self.judge(words + " it") is not None or self.judge(words + " Spotify") is not None

    def _take(self, words: str, req: Request, h: Heard, add: bool = False,
              alt: str = "") -> list[Do]:
        cur = self.current
        after = isinstance(req.key, tuple) and req.key[1:2] in (("pause",), ("play",)) and \
            cur is not None and _PLAYS.search(plain(cur.words))      # not before it plays
        if req.quick and not add and not after and cur is not None and (
                not req.window or "?" not in (req.window, cur.window) and
                req.window != cur.window):
            t = self._task(words, req, h, alt)
            self._start(t)
            self.beside[t.gen] = t
            return [Do("beside", words, t, t.gen)]
        if len(self.waiting) >= self.cfg["max_waiting"]:
            return [Do("box", "Too many requests are waiting. Say it again later.")]
        t = self._task(words, req, h, alt)
        if add:
            t.about = (cur or self.waiting[-1]).words
            self.waiting.insert(0 if cur else len(self.waiting), t)
        else:
            self.waiting.append(t)
        if cur is not None and cur.state == "paused" and not (cur.job is not None and cur.job.long()):     # (that one halts by itself)
            # He goes on with something else: the paused one waits for "continue".
            gen = cur.gen
            self._park(cur)
            return [Do("cancel", gen=gen), Do("run")]
        return [Do("box", f"Next: {words}")] if cur is not None else [Do("run")]

    def _task(self, words: str, req: Request, h: Heard, alt: str = "", **kw) -> Task:
        self._ids += 1
        return Task(self._ids, words, req.key, req.window, req.quick, alt=alt, uid=h.uid,
                    wake=h.wake, info=h.info, heard=h, **kw)

    def _start(self, t: Task) -> None:
        self._gens += 1
        t.gen, t.state = self._gens, "running"

    # ---- corrections, stops, pauses ----

    def _correct(self, h: Heard, words: str) -> list[Do] | None:
        """"No, the other one": the running task changes; what it did is undone only when
        every step has a known way back, else it goes on from a fresh look."""
        if not self._fixes(h, words):
            return None
        old = self.current
        if old is None and self.last is not None and \
                h.at - self.last.ended <= self.cfg["correct_s"]:
            old = self.last
        if old is None:
            if self.waiting and plain(words):
                old = self.waiting.pop()
            else:
                return self._new(h, words) if plain(words) else None
        if not plain(words):                     # just "no": stop, and wait for the rest
            return self._stop() if old is self.current else None
        if self.unfinished(words):
            self._half = Heard(h.text, h.at, h.end, wake=h.wake, pc_sound=h.pc_sound,
                               uid=h.uid, info=h.info)
            return (self._pause("") if self.current else []) + [Do("box", f"{words} ...")]
        out = [Do("cancel", gen=old.gen)] if old is self.current else []
        undo = tuple(reversed(old.undo)) if old.undo and len(old.undo) == len(old.done) else ()
        if undo:
            out.append(Do("undo", undo=undo))
        new = self._task(words, self.judge(words) or Request(key=("fix", plain(words)),
                                                             window=old.window),
                         h, meaning(h.alt)[1], about=old.words, look=True)
        new.done = [] if undo else list(old.done)
        if old is self.current:
            self.current = None
        else:
            self.last = None
        old.state = "over"
        self.waiting.insert(0, new)
        return out + [Do("run")]

    def _fixes(self, h: Heard, words: str) -> bool:
        """Without "Hey Jarvis": are these words a correction, or talk to someone else ("no,
        I don't think so", "actually we should eat")? A request, or a few words that point
        at something, and never a sentence about people."""
        w = plain(words).split()
        weak = re.match(rf"{_LEAD}(?:sorry|actually|instead)\b", plain(after_name(h.text)))
        if h.wake or (w and self.judge(words) is not None):
            return True
        if not w:
            return not weak
        if w[0] in _TALK or len(w) > 5:
            return False
        return not weak or w[0] in ("the", "on", "in", "to", "not")

    def _dont(self, text: str) -> list[Do] | None:
        """"Don't play it": never a request to play. It ends the task it is about."""
        for t in self._under_way():
            if t is not None and (_shares(text, t.words) or
                                  set(plain(text).split()) <= _SMALL):
                return self._stop() if t is self.current else self._end_beside(t)
        for t in self.waiting:
            if _shares(text, t.words):
                self.waiting.remove(t)
                return [Do("box", f"Dropped: {t.words}")]
        return None

    def _over(self, t: Task) -> None:
        self.beside.pop(t.gen, None)
        if t is self.current:
            self.current = None
        if t in self.jobs:
            self.jobs.remove(t)
        t.state = "over"

    def _end_beside(self, t: Task) -> list[Do]:
        self._over(t)
        return [Do("cancel", gen=t.gen)]

    def runs(self) -> bool:
        """Is an order under way, or one of his waiting?"""
        return bool(self.current or self.beside or self.waiting or self.jobs)

    def _busy(self) -> bool:
        return bool(self.runs() or self._question)

    def _held(self) -> bool:
        return self.current is not None and self.current.state == "paused" or \
            any(t.state == "waiting" for t in (*self.waiting, *self.jobs))

    def _stop(self, all_of_it: bool = False) -> list[Do]:
        """The task ends (with anything beside it); the rest waits for "continue", or is gone
        too (all_of_it: "terminate", "stop")."""
        if all_of_it:
            out = [Do("cancel", "stop", gen=t.gen) for t in self._under_way()]
            for t in [*self._under_way(), *self.waiting]:
                t.state = "over"
            self.jobs.clear()
            self.current, self._question, self._half, self._early = None, None, None, None
            self._stopped = ""
            self.beside.clear()
            self.waiting.clear()
            return out + [Do("stopped", "Stopped.")]
        out = [Do("cancel", "stop", gen=t.gen) for t in
               [self.current, *self.beside.values()] if t is not None]
        if self.current is not None:
            self.current.state = "over"
        elif not self.beside and self._question is None and self.waiting and not self.jobs:
            self.waiting.pop(0)                  # nothing runs: the next one is meant
        self.current, self._question, self._half = None, None, None
        self.beside.clear()
        for t in (*self.waiting, *self.jobs):
            t.state = "waiting"
        return out + [Do("box", self._left("Stopped."))]

    def _left(self, first: str) -> str:
        left = [*self.waiting, *self.jobs]
        if not left:
            return first
        return (f"{first} Still waiting: {', '.join(t.words for t in left)}. "
                "Say \"continue\" or \"cancel everything\".")

    def _drop_all(self) -> list[Do]:
        self.waiting.clear()
        self._stopped = ""
        out = [d for t in list(self.jobs) for d in self._end_beside(t)]
        out += self._stop()[:-1]
        return out + [Do("box", "Everything is cancelled.")]

    def _pause(self, box: str) -> list[Do]:
        t = self.current
        if t is None:
            return []
        t.state, t.look = "paused", True
        return [Do("box", box)] if box else []

    def _park(self, t: Task) -> None:
        self.current = None
        t.state = "waiting"
        self.waiting.insert(0, t)                # its run ends; next() starts it again

    def _resume(self) -> list[Do]:
        if self.current is not None and self.current.state == "paused":
            self.current.state = "running"
        for t in self.waiting:
            t.state = "queued"
        for t in self.jobs:
            t.state = "halted"
        return [Do("run")]

    # ---- a simple request on live text ----

    def _live(self, h: Heard) -> list[Do]:
        """Text that may still change. Only a small, reversible request that is complete,
        with nothing else going on; the final words keep it or undo it."""
        from . import turn
        if not self.on or self._early is not None or self.current is not None or \
                self.waiting or self.jobs or self._half is not None or self._question is not None or \
                not h.uid or not h.alt or not self._his_turn(h) or meaning(h.text)[0] or \
                turn.unsure_words(h.text) or turn.unsure_words(h.alt):
            return []
        req = asks_same((after_name(h.text), after_name(h.alt)), self.judge)
        if req is None or not (req.quick and req.closed):
            return []
        t = self._task(after_name(h.text), req, h, after_name(h.alt))
        self._start(t)
        self.beside[t.gen] = t
        self._early = (h.uid, t, h.end)
        return [Do("beside", t.words, t, t.gen)]

    def _still(self, t: Task, h: Heard) -> bool:
        if meaning(h.text)[0]:
            return False
        req = asks_same((after_name(h.text), after_name(h.alt)), self.judge)
        return req is not None and req.key == t.key

    def _undo_early(self, t: Task) -> list[Do]:
        self.beside.pop(t.gen, None)
        t.state = "over"
        return [Do("cancel", gen=t.gen)] + (
            [Do("undo", undo=tuple(reversed(t.undo)))] if t.undo else [])

    # ---- WORK ----

    def next(self) -> Task | None:
        """The task to do now, once; None: nothing, or one is running."""
        with self._lock:
            if not self.on or self.current is not None or self._question is not None:
                return None                      # nothing new while a question waits
            for t in self.waiting:
                if t.state == "queued":
                    self.waiting.remove(t)
                    t.look = t.look or bool(t.done)
                    self._start(t)
                    self.current = t
                    return t
            t = self.ready()
            if t is not None:                    # the same run goes on (its gen stays)
                self.jobs.remove(t)
                self.current, t.state = t, "running"
            return t

    def _of(self, gen: int) -> Task | None:
        if self.current is not None and self.current.gen == gen:
            return self.current
        return self.beside.get(gen) or next((t for t in self.jobs if t.gen == gen), None)

    def answering(self) -> bool:
        """Is his answer on its way? The question is gone then, and yet not unanswered."""
        with self._lock:
            return any(t is not None and t.answer for t in (self.current, *self.waiting))

    def idle(self) -> bool:
        """Nothing runs, is about to, or waits for the rest of his words."""
        with self._lock:
            return self.current is None and not (self.beside or self.jobs) and self._half is None and self._question is None and \
                not any(t.state == "queued" for t in self.waiting)

    def asking(self) -> str:
        """The question that waits for his answer, or ""."""
        q = self._question
        return q[0] if q is not None else ""

    def alive(self, gen: int) -> bool:
        with self._lock:
            return self.on and self._of(gen) is not None

    def beside_now(self, t: Task) -> bool:
        """A waiting request that turned out to need no window (jarvis.control_live asked
        Claude ahead): it runs beside the task. False: it is no longer waiting."""
        with self._lock:
            if not self.on or t not in self.waiting or t.state != "queued":
                return False
            self.waiting.remove(t)
            self._start(t)
            self.beside[t.gen] = t
            return True

    def not_beside(self, gen: int) -> list[Do]:
        """A quick request that can't run beside the task after all: in the queue."""
        with self._lock:
            t = self.beside.pop(gen, None)
            if t is None:
                return []
            t.state, t.gen, t.quick = "queued", 0, False
            self.waiting.append(t)
            return [Do("box", f"Next: {t.words}")] if self.current else [Do("run")]

    def again(self, gen: int) -> None:
        """The running task starts over, first in the queue: nothing of it was done yet and
        what it was decided on (the window in front) may have changed."""
        with self._lock:
            t = self.current
            if t is not None and t.gen == gen:
                self.current, t.state, t.look = None, "queued", False
                self.waiting.insert(0, t)

    def before_step(self, gen: int) -> str:
        """"go", "look" (take a fresh picture, then ask again), "wait" (paused) or "stop"
        (this run is over: do nothing more)."""
        with self._lock:
            t = self._of(gen)
            if not self.on or t is None:
                return "stop"
            if t.state == "paused":
                return "wait"
            if t.look:
                t.look = False
                return "look"
            return "go"

    def did(self, gen: int, step: str, undo=None) -> list[Do]:
        """A step ran. undo: a function that puts it back exactly, when there is one."""
        with self._lock:
            t = self._of(gen)
            if t is None:
                # It was already under way when he changed his mind.
                return [Do("undo", undo=(undo,))] if undo is not None else []
            t.done.append(step)
            t.stepped = time.monotonic()
            if undo is not None:
                t.undo.append(undo)
            return []

    def finish(self, gen: int, at: float) -> list[Do]:
        with self._lock:
            t = self._of(gen)
            if t is None:
                return []
            t.state, t.ended = "over", at
            if t is self.current:
                self.current, self.last = None, t
            else:
                self._over(t)
            if t.job is not None:                # what he added too late for it is an order of its own
                late = [w for _, w in t.job.more() if w is not None]
                for w in late:
                    w.state, w.gen, w.job, w.sorted = "queued", 0, None, True
                self.waiting[:0] = late
            return [Do("run")] if any(w.state == "queued" for w in self.waiting) or self.ready() is not None else []

    def asked(self, question: str, at: float, for_s: float = 0.0) -> None:
        """Jarvis asked him something (a choice, "allowed"). for_s: it waits this long."""
        with self._lock:
            self._question = (question, at, for_s or self.cfg["answer_s"])

    def touched(self) -> list[Do]:
        """He used the mouse or keyboard: the task waits, the session goes on."""
        with self._lock:
            if self.current is None or self.current.state == "paused":
                return []
            return self._pause("You're using the PC, so I paused. Say \"continue\".")

    def tick(self, now: float) -> list[Do]:
        """Every so often, also when nothing is said."""
        with self._lock:
            if not self.on:
                return []
            out = []
            if self._question is not None and now - self._question[1] > self._question[2]:
                self._question = None
                out += [Do("no_answer"), Do("run")]
            half = self._half
            if half is not None and half is self._told:
                if now - half.end > self.cfg["hold_s"]:      # asked once already: it isn't sent again
                    self._half = self._told = None
                    out.append(Do("box", f"I only heard \"{after_name(half.text)}\". Say all of it again."))
            elif half is not None:
                # One word can be a whole request; "open the" never is.
                # A held line always ends: a line that ends in "me", "at 7" ("play Stay With
                # Me", "remind me at 7") runs after the pause (bare_s); a cut-off one ("open
                # the") waits hold_s, then is asked about with "Hey Jarvis" and else hidden.
                cut = _CUT.search(plain(half.text)) is not None
                req = self.judge(half.text)
                if req is None and self.gate is not None and self.gate(half.text):
                    req = Request(key=("words", plain(half.text)), window="?")
                if req is not None and now - half.end >= self.cfg["bare_s"] and \
                        (not cut or len(plain(half.text).split()) == 1):
                    self._half = None
                    out += self._take(half.text, req, half)
                elif now - half.end > self.cfg["hold_s"]:
                    self._half = None
                    # 3+ words are never hidden: they run, or go to Claude to be asked about
                    long = _long_cut(half.text)
                    req = self._ask(half, half.text, "", half.wake or long) \
                        if half.wake or not cut or long else None
                    if req is not None:
                        out += self._take(half.text, req, half)
                    else:
                        paused = self.current is not None and self.current.state == "paused"
                        out.append(Do("box", "Paused. Say \"continue\".") if paused
                                   else Do("hide"))
            if self._early is not None and now - self._early[2] > self.cfg["hold_s"]:
                early, self._early = self._early, None      # its final words never came
                out += self._undo_early(early[1])
            if self._run_until is not None and now > self._run_until:
                self._run_until = None
                out.append(Do("sound_back"))
            if self.last is not None and now - self.last.ended > self.cfg["correct_s"]:
                self.last = None
            return out

    def close(self) -> list[Do]:
        """The mode ends: the task stops, the queue goes, the sound comes back."""
        with self._lock:
            out = self._drop_all()[:-1]
            if self._run_until is not None:
                out.append(Do("sound_back"))
            self._clear()
            self.on = False
            return out + [Do("off", "Control mode is off.")]


# ---- money ---------------------------------------------------------------------------------

class Meter:
    """What the session's hearing costs: only spoken seconds sent to the cloud count."""

    def __init__(self, cfg: dict | None = None, today_usd=lambda: 0.0):
        self.cfg = {**DEFAULTS, **(cfg or {})}
        self.today_usd = today_usd           # spent today before this session (the ledger)
        self.seconds = 0.0

    @property
    def usd(self) -> float:
        return self.seconds / 3600.0 * self.cfg["cloud_usd_hour"]

    def may(self) -> bool:
        return self.usd < self.cfg["session_usd"] and \
            self.usd + self.today_usd() < self.cfg["day_usd"]

    def sent(self, seconds: float) -> None:
        self.seconds += seconds


class Hearing:
    """Sound to a cloud connection that is renewed without losing a word. Nothing is sent
    while nobody speaks. `connect()` -> an object with send(block), commit() -> text and
    close(); it or they may raise. Sound sent since the last commit is kept, so a connection
    that ends in the middle of a sentence starts again from the sentence's beginning; when
    there is no network the caller hears `audio()` locally."""

    def __init__(self, connect, meter: Meter, cfg: dict | None = None, rate: int = 16000):
        self.cfg = {**DEFAULTS, **(cfg or {})}
        self.connect, self.meter, self.rate = connect, meter, rate
        self._sock, self._born = None, 0.0
        self._kept: list = []
        self._sent = 0                       # how many of _kept this connection has
        self._off_until, self._backoff = 0.0, self.cfg["retry_s"]
        self.local = False                   # this utterance must be heard locally

    def _drop(self) -> None:
        sock, self._sock, self._sent = self._sock, None, 0
        if sock is not None:
            try:
                sock.close()
            except Exception:
                pass

    def _failed(self, now: float) -> None:
        self._drop()
        self.local = True
        self._off_until = now + self._backoff
        self._backoff = min(self._backoff * 2, 600.0)

    def speech(self, block, now: float, cloud: bool = True) -> None:
        """One block while someone speaks. cloud=False: keep it on the PC for now."""
        if len(self._kept) * len(block) / self.rate >= self.cfg["utterance_s"]:
            return                           # a TV talking for hours: nothing more is kept
        self._kept.append(block)
        if self.local or not cloud or now < self._off_until or not self.meter.may():
            return
        if self._sock is not None and now - self._born >= self.cfg["socket_max_s"]:
            self._drop()                     # before the server cuts it: all of it again
        try:
            if self._sock is None:
                self._sock, self._born = self.connect(), now
            while self._sent < len(self._kept):
                b = self._kept[self._sent]
                self._sock.send(b)
                self._sent += 1
                self.meter.sent(len(b) / self.rate)
        except Exception:
            self._failed(now)

    def end(self, now: float) -> str | None:
        """The utterance is over: its cloud text, or None (hear audio() locally)."""
        text = None
        if self._sock is not None and not self.local and self._sent == len(self._kept):
            try:
                text = self._sock.commit()
                self._backoff = self.cfg["retry_s"]
            except Exception:
                self._failed(now)
        return text

    def audio(self) -> list:
        return list(self._kept)

    def forget(self, now: float) -> None:
        """The utterance is dealt with. An old connection is closed here, in the silence."""
        self._kept, self._sent, self.local = [], 0, False
        if self._sock is not None and now - self._born >= self.cfg["socket_s"]:
            self._drop()

    def idle(self) -> None:
        """Nobody has spoken for a while: no connection stays open."""
        if not self._kept:
            self._drop()
