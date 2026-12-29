"""When has he finished talking? (design note: "run it quite real time".)

Part "smart_end" of jarvis.realtime, off by default. Every command waits the same 0.5 s of silence ([stt] min_silence), plus 0.7 s
after a word like "on" or "the". Now the words decide too:

- a whole player command that can't sensibly go on ("pause the video", "volume 40",
  "next song") ends after `closed_silence` s (0.3) of silence;
- words that clearly aren't finished ("play Kesariya aur", "set a timer for 20") wait
  longer, English and Hinglish;
- anything else, names included, keeps today's 0.5 s exactly.

The short end needs its own voice detector with a short silence. The long one (the
listener's own) stays as it is: once a detector says "quiet" it needs 0.2 s of new speech
to say "speaking" again, so shortening the only one would cut commands with a small gap.

Pure rules plus a thin wrapper round the detector; nothing here acts.
"""
from __future__ import annotations

import functools
import re
import time

FAST_SILENCE_S = 0.25          # the short detector's own silence
LONG_EXTRA_S = 0.7             # added to min_silence after an unfinished word (as before)
NUMBER_EXTRA_S = 0.3

# Hinglish joining words, and English ones the listener's DANGLING list lacks. A trailing
# "no" / "wait" / "actually" is him changing his mind: the correction is still coming.
MORE = {"aur", "ko", "ka", "ki", "ke", "par", "pe", "se", "mein", "wala", "wali", "wale",
        "then", "into", "onto", "about", "but", "not", "don't", "dont", "no", "wait",
        "actually", "nahi", "nahin", "um", "uh", "umm", "called", "named", "his", "her"}
# An order that is only its verb: the thing it is about is still to come ("Shift ...", "Now make ...").
_VERBS = {"make", "shift", "move", "change", "switch", "launch", "bring"}
_NUM = (r"(?:\d+|one|two|three|four|five|six|seven|eight|nine|ten|eleven|twelve|fifteen|"
        r"twenty|thirty|forty|fifty|sixty|seventy|eighty|ninety|hundred)")
# A number still waiting for its unit: "timer for 20 (minutes)", "remind me at 7 (30)".
_OPEN_NUMBER = re.compile(rf"\b(?:timer|alarm|remind|reminder|skip|forward|rewind|back|"
                          rf"for|at|in|by)\b.*\b{_NUM}$")
_CLOSED = {"pause", "volume", "next", "previous", "next_episode", "mute", "full_screen",
           "exit_full_screen", "play"}
# "Play" alone is nearly always the start of "play X" (his log: 125 of 154 cases).
_BARE = {"play", "continue", "resume", "stop", "skip", "forward", "back", "next",
         "previous", "chalao", "full screen", "fullscreen"}


def _words(text: str | None) -> str:
    return re.sub(r"[^\w' ]", " ", str(text or "").lower()).strip()


def command(text: str | None):
    """The whole basic player request (jarvis.fastlane's own rule, rule 27: anchored
    patterns only), when it is one that can't sensibly go on. Else None."""
    from . import fastlane
    t = " ".join(_words(text).split())
    if not t or t in _BARE:
        return None
    req = fastlane.parse(text)
    return req if req is not None and req.lane in _CLOSED else None


# He may be changing his mind, or saying what not to do.
_UNSURE = re.compile(r"\b(?:no|not|don'?t|dont|never|wait|actually|instead|sorry|i mean|"
                     r"nahi|nahin|mat|ruk\w*|rehne|unless|if|when|after|before)\b")


def unsure_words(text: str | None) -> bool:
    return bool(_UNSURE.search(_words(str(text or "").replace("\u2019", "'"))))


# Words that hold a request back, by kind: don't, should I, not yet (2026-12-25, rule 27:
# "Open calculator." / "Don't open calculator." opened it).
_TALK_NOT = re.compile(        # "so I don't click there", "I don't know": talk, not an order
    r"\bso (?:i|we|you|they) (?:don'?t|do not)(?! (?:want|need|have to))\b|\b(?:i|we|you|they) "
    r"(?:don'?t|do not) (?:even |really )?(?:know|care|remember|understand|believe)\b")
_HOLDS = [re.compile(p) for p in (
    r"\b(?:don'?t|do not)\b|"
    r"\b(?:not(?<!do not)|never|cannot|(?!don't)\w+n't|(?:can|won|did|does|should|would|must)nt|"
    r"nahi|nahin|mat|rehne|na (?:kar\w*|chala\w*|khol\w*))\b|"
    r"\b(?:no|wait|ruko|ruk jao)$",
    r"\b(?:should|shall|do|did) (?:i|we)\b|\bkya (?:main|mai|mein|hum)\b")]
_LATER = re.compile(
    r"\b(?:later|tomorrow|tonight|afterwards|when|once|after|before|until|till|unless|if|"
    r"while|as soon as|at the end of|from now|baad|khatam|khatm|jab|jaise hi)\b")
# "In ten minutes", "at 11", "das minute mein". Not a skip ("forward in ten seconds"), a
# timer, or a level ("volume at 10").
_DELAY = re.compile(
    r"\b(?:in|after) (?:half an?|an?|a few|a couple of|(?:twenty|thirty|forty|fifty) \w+|\w+)"
    r"(?: more)? (?:seconds?|secs?|minutes?|mins?|hours?|hrs?)\b|\bin a (?:bit|while|moment)\b|"
    r"\b\w+ (?:seconds?|minutes?|mins?|ghante?) (?:mein|me|main)\b|"
    r"\bat (?:1[0-2]|[1-9]|one|two|three|four|five|six|seven|eight|nine|ten|eleven|twelve|"
    r"noon|midnight)(?: \d\d)?(?: (?:am|pm|a m|p m|o'clock))?$")
_NO_DELAY = re.compile(
    r"\b(?:skip|forward|rewind|jump|seek|go|back|ahead|timer|alarm|stopwatch|countdown|"
    r"remind\w*|volume|sound|brightness|speed|zoom|level)\b")
_CONTENT = re.compile(r"(?:type|write|dictate|play|watch|search|find|google|for)$")


def _plain(text: str | None) -> list[str]:
    return _words(re.sub("[\u2018\u2019\u02bc\u00b4`]", "'", str(text or ""))).split()


def delayed(text: str | None) -> bool:
    """Does he ask for it at a time ("in ten minutes")?"""
    from .timers import _spoken_clock
    t = _spoken_clock(" ".join(_plain(text))).replace(":", " ")     # "at nine thirty" as "at 9 30"
    return bool(_DELAY.search(t)) and not _NO_DELAY.search(t)


def waits(text: str | None) -> bool:
    """Words that put it off: "later", "when this ends", "in ten minutes"."""
    return bool(_LATER.search(" ".join(_plain(text)))) or delayed(text)


@functools.lru_cache(64)         # every lane asks it of the same two hearings
def one_sided(text: str | None, alt: str | None, later: bool = True) -> bool:
    """Does only one of the two hearings hold the request back? Then neither may be acted
    on by itself: Claude reads both, or nothing happens. later=False: "later" words
    don't count."""
    a, b = _plain(text), _plain(alt)
    if not a or not b:
        return False
    for x, y in ((a, b), (b, a)):      # a name: "Type Don Carter" / "Tight don't Carter"
        for i, w in enumerate(x[1:], 1):
            if w == "don" and _CONTENT.match(x[i - 1]) and y[i:i + 1] in (["don't"], ["dont"]):
                y[i] = "don"
    a, b = (_TALK_NOT.sub(" ", " ".join(h)) for h in (a, b))
    return any(bool(rx.search(a)) != bool(rx.search(b)) for rx in _HOLDS) or \
        later and waits(a) != waits(b)


def same_command(text: str | None, alt: str | None):
    """The basic request both hearings make, each the same as the other, else None."""
    a, b = command(text), command(alt)
    from . import fastlane
    return a if a is not None and b is not None and fastlane._same(a, b) and \
        fastlane._same(b, a) else None


def closed(text: str | None, other: str | None = None) -> bool:
    """A finished command. other: the cloud's live text, when it has some. It mostly
    gets the last words late: the start of the same words is no objection, anything else
    means the usual wait."""
    from . import fastlane
    req = command(text)
    if req is None:
        return False
    if _words(text).startswith(_words(other)):
        return True
    oth = command(other)
    return oth is not None and fastlane._same(req, oth)


def fuller(live: str | None, cloud: str | None) -> str:
    """The live hearing with more of his words: this PC's own often lacks the last one when he stops. Not
    for "Play." or a question ("what is it set to?"): those are whole, and never wait for it."""
    from .split import QUESTION
    c = _words(cloud).split()
    more = len(c) > len(_words(live).split()) and c[-1] != "play" and c[0] not in QUESTION and \
        not cloud.rstrip().endswith("?")
    return cloud if more else live or ""


def extra(text: str | None, dangling=(), smart: bool = True) -> float:
    """Seconds to wait on top of [stt] min_silence after these words."""
    w = _words(text).split()
    if not w:
        return 0.0
    if w[-1] in dangling or len(w) <= 2 and w[-1] in _VERBS or w[-2:] == ["a", "new"] or (smart and len(w) > 1 and w[-1] in MORE):
        return LONG_EXTRA_S
    if smart and _OPEN_NUMBER.search(" ".join(w)):
        return NUMBER_EXTRA_S
    return 0.0


class Quiet:
    """The short voice detector: how long he has been quiet, or None while he talks."""

    def __init__(self, vad, silence_s: float = FAST_SILENCE_S, clock=time.monotonic):
        self.vad, self.silence_s, self.clock = vad, silence_s, clock
        self._since: float | None = None

    def reset(self) -> None:
        self._since = None
        self.vad.reset()

    def feed(self, x) -> float | None:
        self.vad.accept_waveform(x)
        speaking = self.vad.is_speech_detected()
        while not self.vad.empty():
            self.vad.pop()
        now = self.clock()
        if speaking:
            self._since = None
            return None
        if self._since is None:
            self._since = now - self.silence_s    # it only says so after its own silence
        return now - self._since


def make_quiet(model_path: str, rate: int) -> Quiet:
    """The short detector. The listener loads it for the first command that may use it
    (jarvis.realtime), so with the faster ways off nothing more runs than before."""
    import sherpa_onnx
    v = sherpa_onnx.VadModelConfig()
    v.silero_vad.model = model_path
    v.silero_vad.min_silence_duration = FAST_SILENCE_S
    v.silero_vad.min_speech_duration = 0.2
    v.silero_vad.threshold = 0.5
    v.sample_rate = rate
    return Quiet(sherpa_onnx.VoiceActivityDetector(v, buffer_size_in_seconds=30))
