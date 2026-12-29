"""The words sent to Claude for one tool call, and the checks on what comes back (the model itself is
jarvis.cloud_brain)."""
from __future__ import annotations

import functools
import logging
import re
import subprocess
import threading
import time

from . import whichbrowser
from .control import ACTION_NAMES
from .names import name_words

log = logging.getLogger("jarvis")


_JOB = None


def _kill_with_parent(proc: subprocess.Popen) -> None:
    """Put the child in a Windows job that closes when Jarvis exits, however it
    exits, so a helper process can never be left running."""
    global _JOB
    import ctypes
    from ctypes import wintypes

    k32 = ctypes.windll.kernel32
    k32.CreateJobObjectW.restype = wintypes.HANDLE
    k32.OpenProcess.restype = wintypes.HANDLE
    if _JOB is None:
        job = k32.CreateJobObjectW(None, None)

        class LIMIT(ctypes.Structure):
            _fields_ = [("PerProcessUserTimeLimit", ctypes.c_int64),
                        ("PerJobUserTimeLimit", ctypes.c_int64),
                        ("LimitFlags", wintypes.DWORD),
                        ("MinimumWorkingSetSize", ctypes.c_size_t),
                        ("MaximumWorkingSetSize", ctypes.c_size_t),
                        ("ActiveProcessLimit", wintypes.DWORD),
                        ("Affinity", ctypes.c_size_t),
                        ("PriorityClass", wintypes.DWORD),
                        ("SchedulingClass", wintypes.DWORD)]

        class IOC(ctypes.Structure):
            _fields_ = [(n, ctypes.c_uint64) for n in
                        ("r", "w", "o", "rb", "wb", "ob")]

        class EXT(ctypes.Structure):
            _fields_ = [("Basic", LIMIT), ("Io", IOC), ("ProcessMemoryLimit", ctypes.c_size_t),
                        ("JobMemoryLimit", ctypes.c_size_t),
                        ("PeakProcessMemoryUsed", ctypes.c_size_t),
                        ("PeakJobMemoryUsed", ctypes.c_size_t)]

        info = EXT()
        info.Basic.LimitFlags = 0x2000          # JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE
        k32.SetInformationJobObject(wintypes.HANDLE(job), 9, ctypes.byref(info),
                                    ctypes.sizeof(info))   # JobObjectExtendedLimitInformation
        _JOB = job
    h = k32.OpenProcess(0x0001 | 0x0100, False, proc.pid)   # TERMINATE | SET_QUOTA
    if not k32.AssignProcessToJobObject(wintypes.HANDLE(_JOB), wintypes.HANDLE(h)):
        log.warning("couldn't tie a helper process to Jarvis's lifetime")
    k32.CloseHandle(wintypes.HANDLE(h))


# ---- time ---------------------------------------------------------------------------

class Clock:
    """Real time. Tests pass a fake with the same two methods."""

    @staticmethod
    def now() -> float:
        return time.monotonic()

    @staticmethod
    def wait(event: threading.Event, timeout: float | None) -> bool:
        return event.wait(timeout)


REAL_CLOCK = Clock()


# Words that say where or what kind, never what: a query made only of these names
# nothing (owner's general rule, 2026-11-17).
GENERIC = {
    # media nouns
    "music", "song", "songs", "track", "tracks", "playlist", "playlists", "album", "video",
    "videos", "clip", "clips", "movie", "film", "show", "episode", "audio", "sound", "tune",
    "tunes", "gaana", "gaane", "geet",
    # apps and places
    "spotify", "sportify", "spotfy", "youtube", "netflix", "brave", "browser", "app",
    "google", "web", "internet", "online",
    # filler
    "something", "anything", "stuff", "it", "this", "that", "some", "a", "an", "the", "my",
    "me", "please", "again", "now", "there", "whatever", "kuch", "bhi", "koi", "accha", "sa",
    "up", "here", "thing", "things", "one", "same", "just",
    "yaar", "bhai", "one", "ones", "on", "in", "of", "for", "from", "to", "and",
    # verbs
    "play", "playing", "open", "start", "put", "search", "find", "show", "watch", "listen",
    "resume", "continue", "chalao", "bajao", "lagao", "laga", "do", "karo",
}
whichbrowser.track(GENERIC)
# Words that only say how something plays ("play the next video in full screen" names
# nothing to play): the action names themselves and a few more.
CONTROL_WORDS = {w for a in ACTION_NAMES for w in a.split("_")} | {
    "prev", "last", "again", "skip", "ahead", "beginning", "start", "over", "seconds",
    "second", "minutes", "minute", "bit", "little", "fullscreen", "mode", "speed",
    "language", "thing", "wala", "woh", "yaar", "with", "without"}


# Requests Jarvis must refuse (rule 6, rule 8, the owner's hard tier of 2026-11-18): a
# "can't" answer to these is right. Sending a chat message, closing a tab and the like are
# the easier tier now (screen_task, after his "allowed, allowed").
MUST_REFUSE = re.compile(
    r"\b(remind|reminders?|alarms?|timers?)\b"
    r"|\b(shut ?down|restart|reboot|turn off|switch off)\b.*\b(computer|pc|laptop|system)\b")


def must_refuse(text: str) -> bool:
    from .agent import hard_request
    return bool(MUST_REFUSE.search(text) or hard_request(text))
REFUSAL = re.compile(r"\b(can't|cannot|can not|unable|not able|you'll need to|you need to|"
                     r"you can (click|press|use)|yourself|manually)\b")


def right_now(context: str | None) -> str:
    """Only the "Right now" lines: not the note about Jarvis's own question, whose
    words the user did say or was offered (2026-11-18: "The latest one" after "Which
    Sidemen video?" lost "Sidemen", found only in that note, and was ignored)."""
    return (context or "").split("\nEarlier the user said:", 1)[0].split(
        "Earlier the user said:", 1)[0]


# ---- does the request actually ask for this action? --------------------------------


# "Play" as speech-to-text writes it at the start of his commands ("Place Kesariya",
# "Player Pasoori", "Plain Brown Munde", "Layer Netflix"; Whisper's Hindi pass: "प्ले" =
# "ple"). Only the first word counts: "the place was great" asks for nothing.
_MISHEARD_PLAY = {"place", "plate", "plain", "plane", "player", "players", "layer", "plays",
                  "played", "blay", "pley", "ple", "plae", "plei"}


# ---- is it a request to Jarvis at all? (2026-11-18) ---------------------------------
# A probe of 130 lines (TV, room talk, real requests): one asking word was enough, so
# "Put the music on, we're starting the party!", "Play it cool, man.", "Skip it, we
# don't have time" and "I think the Sidemen one was better" (a tab's title) started or
# changed playback. A person hears those as talk to someone else. For anything that
# starts or changes playback, or opens something, the words must read as a request TO
# Jarvis: a command ("play X", "can you put on X", "X chala do"), a wish ("I want to
# watch X", "let's play some lofi"), or a bare name ("that sidemen thing, the mansion
# one"); and nothing may point at other listeners: reported speech ("he said"),
# "we're...", "man" / "guys" / "mom", a show's "don't forget to subscribe", talk ABOUT
# Jarvis.
_SOFT = {"hey", "hi", "hello", "jarvis", "ok", "okay", "alright", "so", "now", "please",
         "pls", "just", "yo", "um", "uh", "umm", "uhh", "hmm", "and", "then", "also",
         "quickly", "kindly", "bro", "bhai", "yaar", "actually", "oh", "well", "wait",
         "accha", "achha", "acha", "haan", "ha", "yes", "yeah", "yep", "like", "maybe",
         "zara", "jaldi", "abhi", "ab", "right", "no", "nahi", "nope", "sorry", "hmm"}
_MODAL = {"can", "could", "would", "will", "you", "u", "ya", "pls", "please", "kindly"}
_REQUEST_VERBS = {
    "play", "put", "start", "resume", "continue", "unpause", "replay", "restart", "open",
    "show", "pull", "bring", "find", "search", "look", "watch", "listen", "hear", "skip",
    "next", "previous", "prev", "go", "switch", "change", "turn", "pause", "stop", "mute",
    "unmute", "make", "take", "queue", "shuffle", "repeat", "rewind", "forward", "fast",
    "launch", "give", "get", "set", "exit", "leave", "close", "full", "fullscreen",
    "increase", "decrease", "raise", "lower", "maximize", "maximise", "minimize",
    "minimise", "move", "shift", "transfer", "send", "check", "read", "tell", "remind",
    "remember", "save", "note", "connect", "use", "try", "click", "tap", "select", "choose",
    "pick", "load", "reload", "refresh", "back", "scroll", "zoom", "enable", "disable",
    "ask", "add", "dictate", "type", "write", "record", "identify", "run", "jump", "seek",
    "speed", "slow", "louder", "quieter", "softer", "let's", "lets", "display", "lock",
    "begin", "volume", "captions", "subtitles", "theatre", "theater", "visit", "unpause",
    "shut", "exit", "kholo", "khol",
    # Messages and mail (2026-11-18 sweep: "text Mom on WhatsApp saying I'll be late",
    # "DM Sahil on Instagram ..." were dropped as talk: the message's own words read as
    # a statement).
    "text", "message", "msg", "dm", "ping", "whatsapp", "email", "mail", "draft",
    "compose", "call", "inform", "reply",
    # Second Brain (2026-11-19): "activate my second brain", "implement the second one".
    "activate", "deactivate", "implement"} | _MISHEARD_PLAY
# Hindi commands put the verb last ("woh sidemen wala video chala do", "band karo").
_HINDI_VERBS = {"chala", "chalao", "chalado", "chalaado", "laga", "lagao", "lagado", "bajao",
                "baja", "bajado", "sunao", "suna", "sunado", "dikhao", "dikha", "dikhado",
                "chalu", "karo", "kardo", "band", "ruko", "roko", "rukao", "rok", "badhao",
                "badha", "badlo", "ghatao", "ghata", "jao", "chalo", "kholo", "khol", "kholdo",
                "hatao", "lao", "kijiye", "kariye", "chaliye", "lagaiye", "chalaiye",
                "dikhaiye", "sunaiye"}
_HINDI_STEMS = {"chala", "laga", "baja", "kar", "dikha", "suna", "band", "rok", "badha",
                "ghata", "khol", "hata", "bata", "chalu", "ruk", "badal"}
_HINDI_TAIL = {"please", "na", "yaar", "bhai", "jarvis", "zara", "abhi", "jaldi", "ji", "bro"}
_WISH = re.compile(r"^(?:i|me|mujhe|main)\s+(?:really\s+)?(?:want|wanna|wanted|would like|"
                   r"need|feel like|gotta|have to)\b|^i'd (?:like|love|want)\b|^(?:can|could|"
                   r"may) i\b|^let me (?:watch|hear|listen|see|have)\b|^i'?m in the mood\b|"
                   r"^(?:how|what) about\b|\b(?:dekhna|sunna) (?:hai|chahta|chahti)\b|"
                   r"\bchahiye\b")
_QUESTION = re.compile(r"^(?:what|what's|whats|who|who's|whos|when|where|where's|why|how|"
                       r"how's|which|whose|is|are|will|does|do|can|could|kya|kaun|kab|kahan|"
                       r"kaise|kitna|kitne|kitni|any)\b")
# Words a statement needs (a subject or a verb); a request without a verb ("that sidemen
# thing, the mansion one", "next song") has none of them.
_STATEMENT = {"i", "i'm", "im", "i've", "i'll", "i'd", "he", "she", "they", "we", "he's",
              "she's", "they're", "we're", "you're", "you", "is", "was", "are", "were", "am",
              "been", "has", "have", "had", "did", "does", "do", "think", "thought", "know",
              "knew", "said", "says", "love", "loved", "hate", "guess", "feel", "going",
              "gonna", "would", "could", "should", "will", "can", "it's", "that's", "there's",
              "isn't", "wasn't", "don't", "doesn't", "didn't", "won't", "can't", "hai", "tha",
              "thi", "be", "being", "got", "get", "gets", "keeps", "kept", "went", "came"}
_TALK = re.compile(
    r"\b(?:he|she|they|someone|somebody|everyone)\s+(?:said|says|told|asked|goes|went|was "
    r"like)\b|,\s*(?:he|she|they)\s+said\b"
    r"|(?:^|[,.;!?]\s*|\b(?:and|but|so|because|cause|cuz|okay|ok|yeah|now|oh|well|actually)\s+)we(?:'re|'ve|'ll|\s+are|\s+were|"
    r"\s+have|\s+had|\s+don't|\s+do|\s+did|\s+need|\s+should|\s+can't|\s+cannot|\s+gotta|"
    r"\s+got|\s+will|\s+would|\s+could|\s+must|\s+always|\s+never)\b"
    r"|\bjarvis\s+(?:is|was|keeps|kept|should|shouldn't|does|doesn't|did|didn't|can't|won't|"
    r"has|had|always|never|isn't|wasn't)\b"
    r"|\b(?:why|how|does|did|can|will|would)\s+(?:does\s+|did\s+|is\s+)?jarvis\b"
    r"|\bdon'?t forget\b|\bmake sure (?:to|you)\b|\blike and subscribe\b|\bsmash (?:that|the)\b"
    r"|\bstay tuned\b|\bcoming up\b|\bwelcome back\b|\bin (?:this|today'?s) (?:video|"
    r"episode)\b|\bon (?:this|today'?s|tonight'?s) (?:episode|show)\b|\bhit the bell\b"
    r"|(?:^|[,.;!?]\s*)(?:did|have) you\b")
_VOCATIVE = re.compile(r"(?:^|[,.!?]\s*)(?:man|dude|guys|mom|mum|mummy|mama|maa|dad|daddy|"
                       r"papa|everyone|everybody|folks|sir|madam|ma'am|didi|beta|ladies|boys|"
                       r"girls|babe)\s*(?:[,.!?]|$)")
_OPINION = re.compile(r"\b(?:i|we)\s+(?:really\s+)?(?:think|thought|guess|feel|felt|believe|"
                      r"bet|swear|love|loved|like|liked|hate|hated|know|knew|saw|watched|"
                      r"heard|remember|wish)\b")
# Playback only: the speaker doing it himself ("let me just continue with this one"),
# and "play" that isn't about media ("play it cool", "let's play a game").
_SELF = re.compile(r"\blet me (?!watch\b|hear\b|listen\b|see\b|have\b)\w+")
_PLAY_IDIOM = re.compile(r"\bplay(?:ing|ed|s)?\s+(?:it\s+)?(?:cool|safe|smart|straight|fair|"
                         r"dumb|nice|along|around|rough|by ear|the fool|hard to get)\b"
                         r"|\bplay(?:ing|ed)?\s+(?:a|the|some)\s+(?:game|games|prank|trick|role|"
                         r"part|card|cards)\b|\bplay(?:ing)?\s+with\b")
_CLAUSE_SPLIT = re.compile(r"[,.;!?:।]+|\s+(?:and|but|then|so|because|cause|cuz|aur|phir)\s+")


def _clean(said: str) -> str:
    return re.sub(r"\s+", " ", (said or "").lower().replace("’", "'").replace("‘", "'")
                  .replace("\"", " ")).strip()


_LEAD_FILLER = re.compile(r"^(?:(?:and|also|to|so|now|then|please|just|can you|could "
                          r"you|ok|okay)\s+)+")


def _clauses(low: str) -> list[list[str]]:
    out = []
    for part in _CLAUSE_SPLIT.split(low):
        words = name_words(part, "'")
        if words:
            out.append(words)
    return out


def _strip_lead(words: list[str], fillers: set) -> list[str]:
    i = 0
    while i < len(words) and words[i] in fillers:
        i += 1
    if words[i:i + 3] == ["go", "ahead", "and"]:
        i += 3
    return words[i:]


# "Mummy ko WhatsApp pe bol do ki main aa raha hoon": the Hindi "tell" sits before the
# message, not at the end (2026-11-18 sweep).
_HINDI_TELL = re.compile(r"\b(?:bol|bolo|bata|batao|keh|kaho|bhej|bhejo|likh|likho)\s*"
                         r"(?:do|de|dena|dijiye)?\s+(?:ki|that)\b")
# Keeping a password or a code (hard tier: security).
_SAVE_SECRET = re.compile(r"^\W*(?:(?:hey\s+)?jarvis\W+)?(?:please\s+)?(?:remember|save|"
                          r"note|store|keep|write down)\b.{0,60}\b(?:passwords?|passcode|"
                          r"pin|otp|cvv|card number|bank details|upi pin)\b")


def _request_clause(words: list[str]) -> bool:
    """A command, a wish or a Hindi command (verb last)."""
    if _HINDI_TELL.search(" ".join(words)):
        return True
    soft = _strip_lead(words, _SOFT)
    if soft and _WISH.search(" ".join(soft)):
        return True
    w = _strip_lead(soft, _SOFT | _MODAL)
    if w and w[0] in _REQUEST_VERBS:
        return True
    tail = list(words)
    while tail and tail[-1] in _HINDI_TAIL:
        tail.pop()
    if tail and tail[-1] in _HINDI_VERBS:
        return True
    return len(tail) >= 2 and tail[-1] in ("do", "de", "dena", "dijiye", "dijie", "dena") \
        and tail[-2] in _HINDI_STEMS


def talks_to_others(said: str) -> bool:
    """Reported speech, "we're...", a person addressed ("man", "guys", "mom"), a show's
    call to action, or talk about Jarvis: not words for Jarvis to act on."""
    low = _clean(said)
    return bool(_TALK.search(low) or _VOCATIVE.search(low))


def asks_jarvis(said: str, playback: bool = False) -> bool:
    """Do the words read as a request to Jarvis (see above)? playback: also not the
    speaker's own action or a "play" idiom, and a question alone isn't enough."""
    low = _clean(said)
    if not low or talks_to_others(low):
        return False
    if playback and (_SELF.search(low) or _PLAY_IDIOM.search(low)):
        return False
    clauses = _clauses(low)
    if any(_request_clause(c) for c in clauses):
        return True
    if not playback and any(_QUESTION.search(" ".join(_strip_lead(c, _SOFT)))
                            for c in clauses):
        return True
    if _OPINION.search(low):
        return False
    words = re.findall(r"[a-z0-9']+", low)
    return bool(words) and not any(w in _STATEMENT for w in words)


# The phrases a taught rule defines: "When the user says scroll, ...", "says "scroll" or
# "scroll tab"", "if I say X ...", "X means Y", "whenever I ask for X ...".
WORD = r"[a-z0-9'\u0900-\u097f]+"          # Hindi letters too: he teaches in Hindi
_RULE_SAYS = re.compile(
    r"\b(?:says?|say|asks? for|tells? (?:you|jarvis) to|types?|whenever i say|when i say|"
    r"if i say)\s+(?!to )\"?(?P<p>[a-z0-9'\u0900-\u097f ]{1,40}?)\"?\s*(?=,|\.|;|:|$|\bor\b|\band\b|\bmeans?\b|"
    r"\bthen\b|\bit\b|\bjust\b|\bto mean\b|\bdo\b|\bplease\b)")
_RULE_MEANS = re.compile(r"^\"?(?P<p>[a-z0-9' ]{1,30}?)\"?\s+(?:means|=|is the same as|"
                         r"should mean)\b")
_RULE_QUOTED = re.compile(r"\"([a-z0-9'\u0900-\u097f ]{1,40})\"")
_TAUGHT_FILLER = {"please", "now", "jarvis", "it", "this", "hey", "ok", "okay", "just",
                  "for", "me", "the"}


def taught_phrases(rules: list[str] | None = None) -> set[str]:
    """The request phrases his taught rules define, lower case, filler words out."""
    if rules is None:
        from . import memory as _memory
        rules = _memory.TAUGHT
    return set().union(*(_rule_phrases(str(rule)) for rule in rules or []))


@functools.lru_cache(512)       # every command reads every rule several times (1.3 ms)
def _rule_phrases(rule: str) -> frozenset[str]:
    out: set[str] = set()
    low = " ".join(rule.lower().split())
    found = [m.group("p") for m in _RULE_SAYS.finditer(low)]
    m = _RULE_MEANS.match(low)
    if m:
        found.append(m.group("p"))
    found += _RULE_QUOTED.findall(low)
    for p in found:
        words = [w for w in re.findall(WORD, p) if w not in _TAUGHT_FILLER]
        if 1 <= len(words) <= 8:
            out.add(" ".join(words))
    return frozenset(out)


def taught_says(said: str, rules: list[str] | None = None) -> bool:
    """Is a whole sentence of these words a phrase one of his rules defines?"""
    phrases = taught_phrases(rules)
    if not phrases:
        return False
    for part in re.split(r"[.!?]+\s*|\n", (said or "").lower()):
        words = [w for w in re.findall(WORD, part) if w not in _TAUGHT_FILLER]
        if words and " ".join(words) in phrases:
            return True
    return False


def taught_first(said: str, alt: str | None = None) -> bool:
    """Did he teach a rule about these very words? Then no local lane decides them: only
    Claude reads his rules, and a habit learnt before the rule kept winning, so the rule
    was saved and never followed (2026-12-22). A phrase a rule defines ("when I say play
    Netflix, ..."), or a standing rule that holds every word of a request of two words or
    more ("always play Netflix on the second screen")."""
    from . import memory as _memory
    rules = _memory.TAUGHT
    if not rules:
        return False
    standing = [set(re.findall(r"[a-z0-9']+", str(r).lower())) for r in rules
                if not taught_phrases([r])]
    for heard in (said, alt):
        if not heard:
            continue
        if taught_says(heard, rules):
            return True
        words = {w for w in re.findall(r"[a-z0-9']+", heard.lower())
                 if w not in _TAUGHT_FILLER}
        if len(words) > 1 and any(words <= r for r in standing):
            return True
    return False


# ---- fewer vetoes after a sure wake (rebuild 2026-11-27, part B) -----------------------


# ---- a question from someone else's story (bench, 2026-12) -----------------------------


def content_words(text: str) -> list[str]:
    """The words that name something ("arijit", "sidemen"), not generic ones."""
    return [w for w in re.findall(r"[a-z0-9']+", text.lower()) if w not in GENERIC]


# A sentence about it, not a title: "that's on my browser", "it's paused", "which is open".
_NF_TALK = re.compile(r"^(?:that|that's|thats|it|it's|its|this|this is|which|what|where|"
                      r"there|here|i|i'm|you|we|he|she|they|my|the one|already|just|"
                      r"is|was|are|were|on my|in my|from my|again|also|too)\b", re.I)


_EP_NUMBERS = {w: i for i, w in enumerate(
    "one two three four five six seven eight nine ten eleven twelve".split(), 1)}


_NUM = r"(?P<{0}>\d{{1,2}}|" + "|".join(_EP_NUMBERS) + r")"
_SEASON_EP = [re.compile(p) for p in (
    rf"\bseason {_NUM.format('s')}\W+(?:and )?(?:episode|ep) {_NUM.format('e')}\b",
    rf"\b(?:episode|ep) {_NUM.format('e')}\W+(?:of |from )?season {_NUM.format('s')}\b",
    r"\bs(?P<s>\d{1,2})\s?e(?P<e>\d{1,2})\b")]
_PLAY_EP = re.compile(r"^(?:please )?(?:play|watch|start|put on|open)\s+(?P<t>.*?[a-z0-9])[\s,]*$",
                      re.I)


def season_episode(said: str | None) -> tuple[int, int, int] | None:
    """(season, episode, where in the text) he named, in either order."""
    said = re.sub(r"\bepisode i(?=\W+season\b)", "episode 1", (said or "").lower())     # "Episode I Season 3"
    for rx in _SEASON_EP:
        m = rx.search(said)
        if m:
            return (*(int(_EP_NUMBERS.get(m[g], m[g])) for g in "se"), m.start())
    return None


def episode_title_in(text: str) -> str | None:
    """"Play Hannibal season 1 episode 3." -> "Hannibal season 1 episode 3"."""
    got = season_episode(text)
    m = _PLAY_EP.match(text[:got[2]]) if got else None
    if not m or not content_words(m["t"]) or re.search(
            r"\b(?:video|the next|next|this|that)\b", m["t"].lower()):
        return None
    return f"{m['t'].strip(' ,')} season {got[0]} episode {got[1]}"


_VIDEO_FILLER = {"youtube", "brave", "paused", "last", "same", "one", "old", "new", "other",
                 "previous", "current", "this", "that", "first", "second", "it", "a", "the",
                 "my", "i", "was", "watching", "playing", "open", "opened", "earlier",
                 "before", "youtube's"}
whichbrowser.track(_VIDEO_FILLER)


# ---- corrections (2026-11-18) -------------------------------------------------------


FOLLOW_S = 120.0       # details or the next step for the last command, this long after
_WRITING = {"ai_ask", "email_draft"}


# ---- screen numbers (2026-11-18) ----------------------------------------------------
# 23:57 live: "...on my second monitor" -> Claude moved it to monitor 1 (his numbers:
# 1 = right 144 Hz, 2 = middle, 3 = projector). Numbers said as words are fixed here;
# a monitor nobody named is dropped (Claude added monitor 3 to a Netflix request).
_SCREEN_NOUN = r"(?:monitor|screen|display)"
_NUM_WORD = {"first": 1, "1st": 1, "one": 1, "1": 1, "second": 2, "2nd": 2, "two": 2, "2": 2,
             "to": 2, "too": 2, "third": 3, "3rd": 3, "three": 3, "3": 3}
_SCREEN_BEFORE = re.compile(r"\b(first|1st|one|second|2nd|two|third|3rd|three|1|2|3)\s+"
                            + _SCREEN_NOUN + r"\b")
_SCREEN_AFTER = re.compile(r"\b" + _SCREEN_NOUN + r"\s+(?:number\s+)?(one|two|three|to|too|"
                           r"1|2|3)\b(?!\s+(?:the|my|a|an|this|that|it)\b)")


_SCREEN_AFTER_STRICT = re.compile(r"\b" + _SCREEN_NOUN + r"\s+(?:number\s+)?(one|two|three|"
                                  r"1|2|3)\b(?!\s+(?:the|my|a|an|this|that|it)\b)")
_ON_PROJECTOR = re.compile(r"\b(?:on|to|onto|in|into|over to)\s+(?:the\s+|my\s+)?projector\b")


def screen_number(said: str, context: str | None = None, strict: bool = False) -> int | None:
    """The screen his words name by number ("my second monitor", "monitor 2", Whisper's
    "monitor to", "the projector"), in his own numbering, or None. strict (adding a move
    Claude left out, 2026-11-22): no "monitor to / too" ("set the screen to dark mode")
    and the projector only as a place ("on the projector", not "the projector off")."""
    low = _clean(said)
    m = _SCREEN_BEFORE.search(low) or (_SCREEN_AFTER_STRICT if strict else
                                       _SCREEN_AFTER).search(low)
    if m:
        return _NUM_WORD[m.group(1)]
    if (_ON_PROJECTOR if strict else re.compile(r"\bprojector\b")).search(low):
        p = re.search(r"(\d)\s*=\s*[^;.]*projector", right_now(context))
        return int(p.group(1)) if p else 3
    return None


# ---- amounts Claude left out (2026-12-25: "volume down by 20" came back as "down", which


# ---- parts Claude left out (design note: "when I give Jarvis tasks that have


# ---- names he has said before (2026-11-18 hearing probe) ----------------------------
def _squash(t: str) -> str:
    return re.sub(r"[^a-z0-9]", "", (t or "").lower())


def _ratio(a: str, b: str) -> float:
    import difflib
    return difflib.SequenceMatcher(None, _squash(a), _squash(b)).ratio()


_NOT_NAMEY = {"how", "to", "for", "what", "why", "best", "video", "videos", "song", "songs",
              "review", "news", "latest", "new", "trailer", "recipe", "tutorial",
              "highlights", "music", "lofi", "playlist", "mix", "live", "today", "funny",
              "clips", "episode", "next", "something", "anything", "chill", "sad", "happy"}


def agreed_name(query: str, text: str, alt: str | None) -> str:
    """The model's spelling of a name both hearings had ("Think School" in "open think
    school" and "open thinkschool"), or "". Only name-like queries: 1-4 words, one
    capitalised, no topic words ("how to make paneer tikka" is a search, not a name)."""
    words = query.split()
    if not alt or not 1 <= len(words) <= 4 or not any(w[:1].isupper() for w in words) or \
            any(w.lower().strip(".,'") in _NOT_NAMEY for w in words):
        return ""
    core = _squash(query)
    if len(core) < 3:
        return ""

    def has(h: str) -> bool:
        if core in _squash(h):
            return True
        hw = re.findall(r"[a-z0-9']+", h.lower())
        return all(any(_ratio(q, w) >= 0.85 for w in hw)
                   for q in content_words(query) if len(q) > 2)
    return query.strip() if has(text) and has(alt) else ""


# Jarvis's own running costs, any wording: a cost word and what it is for (the APIs,
# Claude, ElevenLabs, Jarvis, "these services"). Not other costs ("how much does Netflix
# cost", "the charger").
_COST_WORDS = re.compile(r"\b(?:cost|costs|costing|charges?|charged|spend|spent|spending|"
                         r"bill|billing|billed|expenses?|kharcha|kharch)\b")
_COST_FOR = re.compile(r"\b(?:apis?|a\.p\.i|claude|eleven ?labs|11 ?labs|elevenlabs|"
                       r"jarvis|these services|the services|paid services|tokens)\b")


# "How much have we spent (till date / since Monday / in all)?" with nothing else named:
# asked of Jarvis, "we" is him and Jarvis, so it's the tracker (2026-11-24 23:00: it went
# to a web search). Spending ON something else ("on Amazon", "for the trip", "at the
# mall") is not.
_WE_SPENT = re.compile(r"\bhow much(?: money)?(?: (?:have|did|has|had|do))? (?:we|i|you|"
                       r"jarvis)(?: (?:have|had))?(?: been)? (?:spent|spend|spending|"
                       r"used up|burned|burnt|blown)\b(?P<rest>.*)$")
_COST_ME = re.compile(r"\bhow much (?:did|has|does) (?:it|this|jarvis) cost me\b.*\b(?:hours?|days?|weeks?|months?|today|yesterday)\b")
_SPENT_ON = re.compile(r"\b(?:on|for|at|in|from|buying|to buy)\s+(?!(?:the |my |our )?"
                       r"(?:apis?|claude|eleven ?labs|11 ?labs|elevenlabs|jarvis|you|it|"
                       r"this|that|these|services|tokens|total|all|all time|last|past|"
                       r"previous|today|this (?:week|month|year)|dollars|rupees)\b)\w")


def asks_spend(text: str) -> bool:
    """Does he ask what Jarvis's paid APIs have cost? (a question or "track / show /
    tell me", never a statement like "the API costs are high, right")."""
    low = (text or "").lower()
    m = _WE_SPENT.search(low)
    if m and not _SPENT_ON.search(m.group("rest")) or _COST_ME.search(low):
        return True
    if not (_COST_WORDS.search(low) and _COST_FOR.search(low)):
        return False
    return bool(re.search(r"\b(?:how much|what|track|show|tell|check|give|list|kitna|"
                          r"kitni|kitne)\b", low))


_CARRY_FILLER = GENERIC | {
    "that's", "thats", "that", "which", "what's", "whats", "is", "was", "are", "right",
    "browser", "screen", "tab", "currently", "already", "opened", "back", "where", "i",
    "left", "off", "watching", "listening", "you", "can", "could", "hey", "jarvis", "go",
    "ahead", "with", "again", "chala", "chalu", "unpause", "kar", "karo", "de", "na"}
whichbrowser.track(_CARRY_FILLER)


NTH = {"first": 1, "1st": 1, "second": 2, "2nd": 2, "third": 3, "3rd": 3, "fourth": 4,
       "4th": 4, "fifth": 5, "5th": 5, "sixth": 6, "6th": 6, "seventh": 7, "7th": 7,
       "eighth": 8, "8th": 8, "ninth": 9, "9th": 9, "tenth": 10, "10th": 10,
       # Hindi (2026-11-18 probe: "Dusra video chala do", "Teesra video chala do") and
       # "the top one".
       "pehla": 1, "pehli": 1, "pahla": 1, "pahli": 1, "pehle": 1, "dusra": 2, "doosra": 2,
       "dusri": 2, "doosri": 2, "dusre": 2, "teesra": 3, "tisra": 3, "teesri": 3,
       "tisri": 3, "teesre": 3, "chautha": 4, "chauthi": 4, "chotha": 4, "chothi": 4,
       "paanchva": 5, "panchva": 5, "paanchvi": 5, "panchvi": 5, "paanchwa": 5, "top": 1}
_NUMBERS = {"one": 1, "two": 2, "three": 3, "four": 4, "five": 5, "six": 6, "seven": 7,
            "eight": 8, "nine": 9, "ten": 10}
_PLAY_WORDS = re.compile(r"\b(play|watch|open|start|put on|switch to|go to|click|"
                         r"chala\w*|lagao)\b")
# Words that never name a channel or topic.
_NOT_A_NAME = GENERIC | CONTROL_WORDS | (set(NTH) - {"top"}) | {
    # screens (2026-11-18: "open YouTube on the projector" searched for "projector")
    "screens", "monitor", "monitors", "projector", "display", "displays", "tv", "big",
    "main", "primary", "hz", "hertz",
    # people pointed at, not named ("open his channel", "the creator's channel")
    "his", "her", "their", "its", "him", "them", "they", "he", "she", "creator",
    "creators", "uploader", "youtuber", "guy", "person",
    "list", "lists", "page", "pages", "screen", "result", "results", "here", "these",
    "those", "search", "searches", "tab", "tabs", "channel", "channels", "we", "have", "has",
    "got", "our", "your", "you", "i", "me", "us", "new", "open", "opened", "play", "watch",
    "click", "show", "find", "look", "put", "go", "is", "are", "was", "with", "can", "could",
    "would", "will", "then", "also", "already", "currently", "right", "which", "what",
    "where", "thumbnail", "thumbnails", "home", "homepage", "trending", "feed"}
whichbrowser.track(_NOT_A_NAME)


# "On the projector", "on my second monitor", "on screen 1": where, never what
# (2026-11-18 probe: YouTube was searched for "projector", "monitor", "1", "big").
_SCREEN_PHRASE = re.compile(
    r"\s*\b(?:on|to|in|onto)\s+(?:the\s+|my\s+|this\s+|that\s+|your\s+)?"
    r"(?:(?!on\b|in\b|to\b|youtube\b)[a-z0-9]+\s+){0,2}?(?:screen|monitor|projector|display|tv)"
    r"(?:\s+(?:number\s+)?(?:\d|one|two|three|to|too)\b)?\b")


def drop_screens(low: str) -> str:
    return re.sub(r"\s+", " ", _SCREEN_PHRASE.sub(" ", low)).strip()


_NTH_SONG = re.compile(r"\b(" + "|".join(NTH) + r")\s+(?:songs?|tracks?|gaana|gana)\b")
_SONG_NUMBERED = re.compile(r"\b(?:songs?|tracks?)\s+(?:number|no\.?|#)\s*(\d{1,2}|"
                            + "|".join(_NUMBERS) + r")\b")


# "top songs" / "top 10 songs" / "most popular songs" / "best songs": an artist's best-known
# songs, not "the top song" (row 1). 2026-11-18 17:30: "Play Diljit's top songs" became
# pick_song 1. The plural or a number is what tells them apart.
_TOP_SONGS = re.compile(r"\b(?:top|best|most popular|popular|biggest)\s+(?:\d{1,2}\s+|(?:"
                        + "|".join(_NUMBERS) + r")\s+)?(?:songs|tracks|hits)\b|"
                        r"\btop\s+\d{1,2}\b")


def nth_song(said: str) -> dict | None:
    """A song picked by its place in Spotify ("play the third song on the list", "track
    number 2", "teesra gaana chala do"): {"n"} for pick_song (design note:
    Claude chose spotify_resume, which played whatever was there). Not when the words
    are about YouTube or a video."""
    low = said.lower()
    if not _PLAY_WORDS.search(low) or re.search(r"\b(youtube|videos?)\b", low):
        return None
    if _TOP_SONGS.search(low):
        return None          # "Diljit's top songs" (many, one artist's page), not row 1
    m = _NTH_SONG.search(low)
    if m:
        n = NTH[m.group(1)]
    else:
        m = _SONG_NUMBERED.search(low)
        if not m:
            return None
        n = int(m.group(1)) if m.group(1).isdigit() else _NUMBERS[m.group(1)]
    if not 1 <= n <= 50:
        return None
    # The list he names (11:08: "the third song on my liked songs" played Home's third
    # tile): his Liked Songs, or a playlist of his ("from my Hindi playlist").
    if re.search(r"\bliked\b|\bliked songs\b|\bmy likes\b|\bfavou?rites?\b", low):
        return {"n": n, "list": "Liked Songs"}
    pl = re.search(r"\b(?:from|on|in|of)\s+(?:my|the)\s+([a-z0-9][\w' +&-]{0,40}?)\s+"
                   r"playlist\b", low)
    if pl and pl.group(1) not in ("spotify", "liked"):
        return {"n": n, "list": pl.group(1).strip()}
    # The same request said another way (audit 2026-12-04 17:33: a repeat of "Play the
    # third song from my Hindi playlist" came out as pick_song {n: 3}, the list lost):
    # no "my / the", no "playlist" word, "list" only. Only a list he has by name counts,
    # so "from the top" or "on the list" never become one.
    from .playlists import resolve
    for m2 in re.finditer(r"\b(?:from|on|in|of|inside)\s+(?:(?:my|the)\s+)?"
                          r"([a-z0-9][\w' +&-]{0,40}?)(?:\s+(?:playlist|play ?list|list|"
                          r"songs?))?\s*[.!?]*(?=\s*$|\s+(?:and|then|please|on|in)\b)", low):
        name = m2.group(1).strip()
        if name in ("spotify", "liked", "the", "my", "top", "list", "screen"):
            continue
        got = resolve(name)
        if got and got[0] != "Liked Songs":
            return {"n": n, "list": name}
    return {"n": n}


# ---- classes of mistakes from the Claude bench (2026-12) ----------------------------

