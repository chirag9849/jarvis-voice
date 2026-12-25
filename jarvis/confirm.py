"""Was a command right? Each command Jarvis ran gets a label, "confirmed", "wrong" or
"unknown", with the evidence for it.

Why (design note): "once a command is confirmed, figure out how you will
confirm that the command I told versus the command you did is correct ... train the
model on it, the local one ... slowly shift these ones to the local model". Confirmed
commands become examples the local side can copy (jarvis.learnlocal) and training data.

Strict on purpose. A wrong "confirmed" poisons what is learnt (the wake learner once
learnt TV lines as "Hey Jarvis" because "an action ran"; JARVIS_RULES Mistakes), so a
command is confirmed only with positive evidence; "unknown" is the normal answer.

  wrong      anything that contradicts it: "terminate", a second "Hey Jarvis" replacing
             it, a correction ("no, I meant ...") or a retry (the same words again, or the
             same kind of action with a different target) within RETRY_S, or an undo
             (he paused what just started, toggled full screen back, moved the window
             again).
  confirmed  none of that, the action reported no problem, the window has passed, it
             was a request in his words (not an answer to a question, not talk), the wake
             was sure (never after an unsure wake), and at least MIN_STRENGTH of:
             - the two hearings say the same words,
             - the local model chose the same action as Claude,
             - the action's own check passed (the media session plays / paused, the tab
               was found, Spotify's result matches what he asked for).
  unknown    everything else (a failed action, answers, unsure wakes, too little).

Reads only what is passed in (rows of data/command_log.jsonl, lines of data/jarvis.log,
rows of data/voice_log/index.jsonl); writes nothing. jarvis.learnlocal builds the store.
"""
from __future__ import annotations

import ast
import json
import re
from dataclasses import dataclass, field
from datetime import datetime

from . import soundalike

RETRY_S = 30.0          # a command this soon after, on the same thing, contradicts it
UNDO_PLAY_S = 15.0      # he paused what Jarvis had just started
UNDO_PAUSE_S = 8.0      # he started again what Jarvis had just paused
UNSURE_STOCK = 0.10     # jarvis.listener.UNSURE_STOCK: a personal-model-only wake
MIN_STRENGTH = 2        # agreement signals a confirmed command needs (of 3)

# The action that ends up playing something new (a wrongly started one gets paused).
STARTS = {"spotify_play", "spotify_resume", "youtube_play", "video", "pick_video",
          "netflix_open", "next_episode", "open_place", "playlist_song"}
# Playing a named thing: a different name soon after is a retry.
NAMED_PLAY = {"spotify_play", "playlist_song", "youtube_play", "video", "pick_video", "youtube_open",
              "youtube_search", "netflix_open", "open_place", "web_search", "open_app"}
# The argument that names what was asked for.
NAME_ARG = {"spotify_play": "query", "youtube_play": "query", "video": "query",
            "youtube_search": "query", "youtube_open": "query", "pick_video": "query",
            "web_search": "query", "netflix_open": "title", "open_place": "query",
            "open_app": "name", "whatsapp_open": "contact", "playlist_song": "song"}

_CORRECTION = re.compile(r"^(?:no|nope|nahi|not that|not this|the other one|wrong|i meant|i said|undo|"
                         r"cancel|go back|stop that)\b|\b(?:i meant|not that one|wrong one|"
                         r"instead|change the search to|that's not what|that is not what|"
                         r"galat|mat karo|yeh? (?:wal[aei] )?nahi|(?:that|this) is (?:the )?wrong|"
                         r"do not do (?:that|this|it)|did not (?:ask|say|mean))\b")
# ... said to Jarvis for sure, so it counts also when Claude did nothing with it (25 Dec 2026:
# "not that one" was ignored, and what it was about stayed learnt). Not "no, I am not coming".
_CORR_WORDS = frozenset("no nope nahi not that this it is wrong one the other galat mat karo ye yeh "
                        "wala wali wale hai do did i ask for say mean what cancel undo go back stop jarvis".split())
# "I meant ..." / "No, I said ..." about what Jarvis did, not talk with someone in the room
# ("I meant your brother"). Unsure is no: a false correction un-learns a good command.
_MEANT = re.compile(r"(?:no )?i meant (?!(?:to|that|it|what|you|your|yours|he|him|his|she|her|they|"
                    r"them|their|we|us|our|me|i)\b|every|my (?:brother|sister|mother|father|mom|mum|"
                    r"dad|wife|husband|friend|boss|cousin|uncle|aunt|son|daughter)"
                    r"(?:\b|s$|s (?:are|were|have)\b))\w")
_SAID_PLACE = re.compile(r"no i said (?:on |in )?(?P<place>.+)")
_WRONG_THING = re.compile(r"(?:no )?(?:(?:that|this) is )?(?:the )?wrong (?:song|track|video|movie|show|"
                          r"episode|album|artist|playlist|channel|app|tab|window|screen|monitor)")
_PROBLEM = re.compile(r"couldn't|could not|didn't|did not|isn't|is not playing|not found|"
                      r"press play|can't|cannot|nothing (?:is )?(?:playing|paused|to pause)|"
                      r"no result|failed|already playing|wasn't|not open", re.I)
_CONTRACT = [(r"\bcan't\b", "can not"), (r"\bwon't\b", "will not"), (r"n't\b", " not"),
             (r"\bi'm\b", "i am"), (r"'re\b", " are"), (r"'ve\b", " have"), (r"'ll\b", " will"),
             (r"'d\b", " would"), (r"\b(it|that|what|there|here|who|he|she)'s\b", r"\1 is")]
_FILLER = {"uh", "um", "uhh", "umm", "hmm", "er", "erm", "ah"}
_LEAD = re.compile(r"^(?:(?:hey|hi|ok|okay|a|hay|he)\s+)?jarvis\b\s*")


# ---- words -------------------------------------------------------------------------------

def request_key(text: str) -> str:
    """The words of a request with everything that doesn't change it taken out: case,
    punctuation, contractions, "uh", a leading "Hey Jarvis", spaces ("ThinkSchool" =
    "Think School"). Two hearings with the same key said the same thing."""
    t = (text or "").lower().replace("’", "'").replace("‘", "'")
    for rx, rep in _CONTRACT:
        t = re.sub(rx, rep, t)
    t = re.sub(r"[^a-z0-9' ]+", " ", t).replace("'", "")
    t = _LEAD.sub("", " ".join(t.split()))
    return "".join(w for w in t.split() if w not in _FILLER)


def _content(text: str) -> set[str]:
    return {w for w in soundalike.words(text) if len(w) >= 3} - {
        "the", "and", "for", "you", "this", "that", "with", "please", "jarvis", "hey"}


def similar_words(a: str, b: str) -> bool:
    """Two requests saying much the same (a retry): the same key, most content words
    shared, or alike in sound."""
    ka, kb = request_key(a), request_key(b)
    if not ka or not kb:
        return False
    if ka == kb:
        return True
    ca, cb = _content(a), _content(b)
    if ca and cb and len(ca & cb) / len(ca | cb) >= 0.6:
        return True
    return soundalike.score(a, b) >= 0.8


# ---- actions -----------------------------------------------------------------------------

def _app(v) -> str:
    v = str(v or "").lower().strip()
    return {"video": "youtube", "the video": "youtube", "vlc": "video player",
            "player": "video player", "music": "spotify", "song": "spotify"}.get(v, v)


def category(tool: str, args: dict | None) -> str:
    """The kind of action, for agreement counts and routing: "media.pause",
    "app_control.full_screen", "spotify_play"..."""
    args = args or {}
    if tool == "media":
        return f"media.{args.get('action', '')}"
    if tool in ("app_control", "window"):
        return f"{tool}.{args.get('action', '')}"
    if tool == "volume":
        return f"volume.{args.get('direction', '')}"
    return tool or "?"


def same_action(t1: str, a1: dict | None, t2: str, a2: dict | None) -> bool:
    """The same action with the same target (what decides the outcome), allowing for
    spelling ("Think School" = "ThinkSchool") and unset-vs-empty app names."""
    a1, a2 = a1 or {}, a2 or {}
    if t1 != t2:
        return False
    if t1 == "media":
        if a1.get("action") != a2.get("action"):
            return False
        p1, p2 = _app(a1.get("app")), _app(a2.get("app"))
        # "Pause" with no app pauses what plays: the same as naming the one that plays
        # (the local model leaves the app out, Claude names it; 2026-11-17 log).
        return p1 == p2 or (a1.get("action") == "pause" and not (p1 and p2))
    if t1 == "app_control":
        return (_app(a1.get("app")) == _app(a2.get("app")) and a1.get("action") == a2.get("action")
                and (a1.get("seconds") or None) == (a2.get("seconds") or None)
                and str(a1.get("keys") or "").lower() == str(a2.get("keys") or "").lower())
    if t1 == "window":
        return (a1.get("action") == a2.get("action") and a1.get("monitor") == a2.get("monitor")
                and str(a1.get("app") or "").lower() == str(a2.get("app") or "").lower())
    if t1 == "volume":
        return a1.get("direction") == a2.get("direction") and a1.get("level") == a2.get("level")
    if t1 in ("ignore", "spotify_resume", "dictate", "jarvis_shutdown", "next_episode",
              "start_second_brain", "stop_second_brain"):
        return True
    if t1 in ("answer", "ask"):
        return False                     # free text: never "the same" for learning
    if t1 == "steps":
        s1, s2 = a1.get("steps") or [], a2.get("steps") or []
        return len(s1) == len(s2) and all(
            same_action(x.get("tool", ""), x.get("args"), y.get("tool", ""), y.get("args"))
            for x, y in zip(s1, s2))
    key = NAME_ARG.get(t1)
    if key:
        if t1 == "pick_video" and a1.get("n") != a2.get("n"):
            return False
        return soundalike.same_spelling(str(a1.get(key, "")), str(a2.get(key, "")))
    return json.dumps(a1, sort_keys=True) == json.dumps(a2, sort_keys=True)


# ---- what data/jarvis.log says about each command ----------------------------------------

_LINE = re.compile(r"^(\d{4}-\d\d-\d\d \d\d:\d\d:\d\d),(\d{3}) \w+ (.*)$")
_HEARD = re.compile(r"^heard (.+) -> (\w+) (.*) \(([\w-]+)\)$")
_RAW = re.compile(r"^(model|claude) \d+ ms: (\{.*\})\s*$")
# A replay session's own answers ("model NNN ms: ...", jarvis.idlereplay) belong to no
# command: its start line ends the search for one (2026-11-18 wiring).
_BOUNDARY = re.compile(r"^(?:final |wake |wake word caught|no command after|starting llama|"
                       r"startup:|local replay:)")
_OK = [re.compile(p) for p in (
    r"^browser: switched to the open (?:video|tab)", r"^browser: played the paused video",
    r"^browser: pressed play; Brave sound after: (?!0\b)", r"^control: (?:full_screen|left full|"
    r"exit_full_screen|theatre|moved |\w+ in \w+)", r"^spotify: (?:pressed play|already playing)",
    r"^eyes: .*ok=True", r"^paused ", r"^YouTube: opening ",
    # After-action checks written by the app once wired (media_check below).
    r"^check: ok\b")]
_BAD = [re.compile(p) for p in (
    r"^spotify: no playable result", r"spotify play failed", r"^eyes: .*ok=False",
    r"couldn't", r"failed", r"didn't start", r"^not running ", r"^stopped by", r"^check: no\b")]
# Check lines that name what they found: it must be what he asked for (22:11:32 "Open
# Think School on YouTube" only "switched to the open tab for 'YouTube'").
_TARGET = re.compile(r"^(?:browser: switched to the open (?:video|tab) for |browser: switched "
                     r"to the open video |YouTube: opening \S+ for )(['\"].*['\"])")
_SPOTIFY = re.compile(r"^spotify: played top result (.+) for (.+)$")


@dataclass
class LogFacts:
    """What the log says about one decided command."""
    t: float
    heard: str
    tool: str
    source: str
    local: list[dict] = field(default_factory=list)     # the local model's own answer(s)
    claude: list[dict] = field(default_factory=list)    # Claude's own answer(s)
    ok: list[str] = field(default_factory=list)         # lines saying the action worked
    bad: list[str] = field(default_factory=list)        # lines saying it didn't


def _ts(s: str, ms: str = "0") -> float:
    return datetime.strptime(s, "%Y-%m-%d %H:%M:%S").timestamp() + int(ms) / 1000


def _literal(s: str):
    try:
        return ast.literal_eval(s)
    except Exception:
        return None


def parse_log(lines) -> list[LogFacts]:
    """Each "heard ... -> action" line of data/jarvis.log with the two models' own answers
    before it (and Claude's after it, when the local answer was used) and the lines after
    it that say whether the action worked."""
    parsed = []
    for raw in lines:
        m = _LINE.match(raw.rstrip("\n"))
        if m:
            parsed.append((_ts(m.group(1), m.group(2)), m.group(3)))
    out: list[LogFacts] = []
    for i, (t, msg) in enumerate(parsed):
        h = _HEARD.match(msg)
        if not h:
            continue
        heard = _literal(h.group(1))
        if not isinstance(heard, str):
            continue
        facts = LogFacts(t=t, heard=heard, tool=h.group(2), source=h.group(4))
        for j in range(i - 1, max(-1, i - 40), -1):          # the answers before it
            tj, mj = parsed[j]
            if t - tj > 20 or _BOUNDARY.match(mj) or _HEARD.match(mj):
                break
            r = _RAW.match(mj)
            if r:
                data = _literal_json(r.group(2))
                if data:
                    (facts.local if r.group(1) == "model" else facts.claude).insert(0, data)
        for j in range(i + 1, min(len(parsed), i + 40)):     # what happened after
            tj, mj = parsed[j]
            if tj - t > 30 or _BOUNDARY.match(mj) or _HEARD.match(mj):
                break
            r = _RAW.match(mj)
            if r:                                               # a late answer
                data = _literal_json(r.group(2))
                if data:
                    (facts.local if r.group(1) == "model" else facts.claude).append(data)
                continue
            sp = _SPOTIFY.match(mj)
            if sp:
                got, asked = _literal(sp.group(1)) or "", _literal(sp.group(2)) or ""
                if _matches_result(asked, got):
                    facts.ok.append(mj)
                else:
                    facts.bad.append(mj)
                continue
            if any(p.search(mj) for p in _BAD):
                facts.bad.append(mj)
            elif any(p.search(mj) for p in _OK):
                facts.ok.append(mj)
        out.append(facts)
    return out


def _literal_json(s: str):
    try:
        data = json.loads(s)
    except ValueError:
        return None
    return data if isinstance(data, dict) and "tool" in data else None


def _matches_result(asked: str, got: str) -> bool:
    """Spotify played something with the words he asked for (2026-11-17 22:03: "You by
    Don Tolliver" played "Every Night (feat. Don Toliver)": the artist, not the song)."""
    skip = {"by", "the", "a", "an", "on", "of", "song", "track", "album", "playlist", "feat",
            "spotify", "youtube", "video", "play"}
    want = {w for w in soundalike.words(asked) if w not in skip}   # "You" is a title
    have = set(soundalike.words(got))
    if not want:
        return False
    hit = sum(1 for w in want if w in have or any(soundalike.score(w, h) >= 0.85 for h in have))
    return hit == len(want)


def attach(rows: list[dict], facts: list[LogFacts]) -> list[LogFacts | None]:
    """The log facts of each command-log row: the same words, decided within 10 s after
    the row's time (the row is stamped when the command starts)."""
    out: list[LogFacts | None] = []
    used = set()
    for row in rows:
        best = None
        try:
            t = _ts(row["t"])
        except (KeyError, ValueError):
            out.append(None)
            continue
        for k, f in enumerate(facts):
            if k in used or f.heard != row.get("heard"):
                continue
            if -1.5 <= f.t - t <= 10:
                best = k
                break
        if best is not None:
            used.add(best)
            out.append(facts[best])
        else:
            out.append(None)
    return out


# ---- the label ---------------------------------------------------------------------------

@dataclass
class Label:
    label: str                          # "confirmed" | "wrong" | "unknown"
    evidence: list[str]
    strength: int = 0                   # agreement signals that held (of 3)
    signals: dict = field(default_factory=dict)


def _parts(row: dict) -> list[dict]:
    """A row, or each step of a several-step row as a row of its own."""
    if row.get("tool") != "steps":
        return [row]
    steps = (row.get("args") or {}).get("steps") or []
    return [dict(row, tool=s.get("tool"), args=s.get("args") or {}) for s in steps] or [row]


_PLAYISH = NAMED_PLAY | STARTS


def _same_kind(r: dict, n: dict) -> bool:
    """n is about the same kind of thing as r (he came back to it within the window)."""
    rt, nt = r.get("tool"), n.get("tool")
    if not rt or not nt or rt in ("ignore", "answer", "ask") or nt in ("ignore", "answer", "ask"):
        return False
    if category(rt, r.get("args")) == category(nt, n.get("args")):
        return True
    play_r = rt in _PLAYISH or (rt == "media" and (r.get("args") or {}).get("action") == "play")
    play_n = nt in _PLAYISH or (nt == "media" and (n.get("args") or {}).get("action") == "play")
    return play_r and play_n


def _target_ok(tool: str, args: dict, line: str) -> bool:
    """A check line that names what it found found what he asked for."""
    m = _TARGET.match(line)
    key = NAME_ARG.get(tool)
    if not m or not key or not str(args.get(key) or "").strip():
        return True
    found = _literal(m.group(1)) or ""
    return _matches_result(str(args.get(key)), str(found))


def check_result(facts: LogFacts | None, tool: str, args: dict) -> tuple[bool, bool]:
    """(something says it worked, something says it didn't)."""
    if facts is None:
        return False, False
    ok = [x for x in facts.ok if _target_ok(tool, args, x)]
    bad = list(facts.bad) + [x for x in facts.ok if not _target_ok(tool, args, x)]
    return bool(ok), bool(bad)


def media_check(tool: str, args: dict, sessions) -> bool | None:
    """After a play / pause: does Windows' media list show it happened? sessions: what
    jarvis.media lists now (objects with .playing, .status and .matches(app)). None when
    it can't tell (another action, VLC, nothing listed). The app logs it as "check: ok
    ..." / "check: no ..." ~1 s after a media play / pause (jarvis.app._check_media,
    2026-11-18): the label then trusts it."""
    if tool != "media" or args.get("action") not in ("pause", "play"):
        return None
    want = str(args.get("app") or "")
    mine = [s for s in sessions or [] if s.matches(want)]
    if not mine:
        return None
    if args["action"] == "pause":
        return not any(s.playing for s in mine)
    return any(s.playing for s in mine)


def _is_command(row: dict) -> bool:
    """Something he said that Jarvis handled (not the pause a bare "Hey Jarvis" did)."""
    return row.get("source") != "wake" and bool(row.get("heard"))


def _unsure(row: dict) -> bool | None:
    w = row.get("wake")
    if not isinstance(w, dict) or "stock" not in w:
        return None                     # not recorded (typed, or before 2026-11-17 19:40)
    return float(w.get("stock") or 0.0) < UNSURE_STOCK


def _undoes(r: dict, n: dict, gap: float) -> str | None:
    """Does the next command n undo r?"""
    rt, ra, nt, na = r.get("tool"), r.get("args") or {}, n.get("tool"), n.get("args") or {}
    starts = rt in STARTS or (rt == "media" and ra.get("action") in ("play", "play_pause"))
    if starts and nt == "media" and na.get("action") == "pause" and gap <= UNDO_PLAY_S:
        return "he paused what it had just started"
    if starts and n.get("source") == "wake" and "paus" in str(n.get("outcome", "")) \
            and gap <= UNDO_PLAY_S:
        return "\"Hey Jarvis\" paused what it had just started"
    if rt == "media" and ra.get("action") == "pause" and nt == "media" and \
            na.get("action") in ("play", "play_pause") and gap <= UNDO_PAUSE_S:
        return "he started again what it had just paused"
    if rt == "app_control" and nt == "app_control" and gap <= UNDO_PLAY_S and \
            {ra.get("action"), na.get("action")} == {"full_screen", "exit_full_screen"}:
        return "he toggled full screen straight back"
    if rt == "window" and nt == "window" and ra.get("action") == "move" and \
            na.get("action") == "move" and gap <= RETRY_S:
        return "he moved the window again"
    if rt == "volume" and nt == "volume" and gap <= UNDO_PLAY_S and \
            {ra.get("direction"), na.get("direction")} == {"up", "down"}:
        return "he turned the volume straight back"
    if nt == "move_windows" and na.get("which") == "back" and gap <= RETRY_S:
        return "he said undo"           # jarvis.stage (2026-12-25): only about the action before it
    return None


def _retry(r: dict, n: dict) -> str | None:
    """Is the next command n a second go at r?"""
    if n.get("answering"):
        return None                     # an answer to Jarvis's question, not a retry
    said = str(n.get("heard", ""))
    # A correction on Telegram is about the last Telegram command, not one spoken at the PC.
    if (r.get("source") == "telegram") == (n.get("source") == "telegram") and \
            _CORRECTION.search(request_key_spaced(said)):
        return f"he corrected it: {said!r}"
    from .commands import says_stop
    if says_stop(said):
        return f"he said terminate: {said!r}"
    rt, nt = r.get("tool"), n.get("tool")
    if nt in ("ignore", None) and not similar_words(r.get("heard", ""), said):
        return None
    if similar_words(r.get("heard", ""), said):
        if nt == rt and rt in ("answer", "ask", "ignore"):
            return None                 # asked the same question again (a test)
        return f"he said it again: {said!r}"
    if rt in NAMED_PLAY and nt in NAMED_PLAY and \
            not same_action(rt, r.get("args"), nt, n.get("args")):
        return f"he asked for something else to play right after: {said!r}"
    if rt == "media" and nt == "media" and (r.get("args") or {}).get("action") == \
            (n.get("args") or {}).get("action") and \
            not same_action(rt, r.get("args"), nt, n.get("args")):
        return f"the same control again for another app: {said!r}"
    return None


def corrects(text: str) -> bool:
    """His words are only a correction ("no, the other one", "mat karo"). A lone "No." or "Go back."
    and "I said I love you" are talk in the room (review 2026-12-25)."""
    said = request_key_spaced(text or "")
    words = set(said.split())
    if _MEANT.match(said) and len(said.split()) <= 6 or _WRONG_THING.fullmatch(said):
        return True
    place = _SAID_PLACE.fullmatch(said)
    if place:
        from .second_try import _PLACES
        return any(re.fullmatch(rf"(?:{rx})(?: app)?", place["place"]) for rx in _PLACES.values())
    return bool(_CORRECTION.search(said)) and len(said.split()) <= 8 and words <= _CORR_WORDS and \
        len(words) > 1 and words != {"go", "back"}


def request_key_spaced(text: str) -> str:
    t = (text or "").lower().replace("’", "'")
    for rx, rep in _CONTRACT:
        t = re.sub(rx, rep, t)
    t = re.sub(r"[^a-z0-9' ]+", " ", t).replace("'", "")
    return _LEAD.sub("", " ".join(t.split()))


def _asks(text: str) -> bool:
    """His words read as a request to Jarvis (jarvis.brain's own test)."""
    try:
        from .brain import asks_jarvis, talks_to_others
        return asks_jarvis(text) and not talks_to_others(text)
    except Exception:
        return bool(re.match(r"^\W*(?:hey jarvis\W+)?(?:please\s+)?(?:play|pause|open|"
                             r"search|show|put|stop|resume|full|exit|move|shift|skip|turn)",
                             (text or "").lower()))


_JOIN = re.compile(r"\s*(?:,|\band then\b|\bthen\b|\band\b|\bafter that\b|\balso\b)\s*")
_VERB = re.compile(r"^(?:please\s+)?(?:play|pause|open|search|show|put|stop|resume|start|"
                   r"exit|leave|close|move|shift|transfer|skip|turn|make|go|switch|full|"
                   r"set|mute|increase|decrease|lower|raise|change|watch|find|look)\b")


def asks_twice(text: str) -> bool:
    """Two requests joined in one sentence ("exit full screen and play the second
    video")."""
    parts = [p for p in _JOIN.split(request_key_spaced(text)) if p]
    return sum(1 for p in parts if _VERB.match(p)) >= 2


def _talk(text: str) -> bool:
    """Plainly not a request: backchannel ("okay", "yeah", "thank you") or talk."""
    try:
        from .brain import asks_jarvis, talks_to_others
        if talks_to_others(text):
            return True
    except Exception:
        asks_jarvis = None
    ws = soundalike.words(text)
    back = {"okay", "ok", "yeah", "yes", "yep", "no", "nope", "hmm", "uh", "um", "hello",
            "hi", "hey", "thanks", "thank", "you", "see", "again", "all", "right", "now",
            "alright", "good", "nice", "cool", "i", "think", "that", "is", "so", "oh",
            "well", "wow", "what", "huh", "the", "it", "this", "a", "and", "but"}
    return bool(ws) and all(w in back or w.isdigit() for w in ws)


def label(row: dict, nxt: list[dict], facts: LogFacts | None = None,
          voice: dict | None = None, now: float | None = None,
          min_strength: int = MIN_STRENGTH) -> Label:
    """The label of one command-log row. nxt: the rows after it (in order); facts: its
    lines in jarvis.log; voice: its voice-log row (every hearing); now: the time now
    (a command still inside its window stays unknown)."""
    ev: list[str] = []
    tool, args = row.get("tool"), row.get("args") or {}
    outcome = str(row.get("outcome", ""))
    try:
        t = _ts(row["t"])
    except (KeyError, ValueError):
        return Label("unknown", ["no time"])
    if not tool or row.get("source") == "wake":
        return Label("unknown", ["not a decided command"])

    # Contradicted?
    if outcome.startswith("stopped") or row.get("replaced"):
        return Label("wrong", ["stopped: " + (row.get("replaced") or "terminate")])
    later = []
    for n in nxt:
        try:
            gap = _ts(n["t"]) - t
        except (KeyError, ValueError):
            continue
        if gap < 0:
            continue
        if gap > RETRY_S:
            break
        later.append((gap, n))
    came_back = None
    for gap, n in later:
        for rp in _parts(row):
            for np_ in _parts(n):
                why = _undoes(rp, np_, gap)
                if why:
                    return Label("wrong", [f"{why} ({gap:.0f} s later)"])
        if not _is_command(n):
            continue                    # a bare "Hey Jarvis" pause: only an undo counts
        if n.get("tool") == "ignore" and not corrects(n.get("heard", "")) and \
                not similar_words(row.get("heard", ""), n.get("heard", "")):
            continue                    # talk in between (a false wake)
        for rp in _parts(row):
            for np_ in _parts(n):
                why = _retry(rp, np_)
                if why:
                    return Label("wrong", [f"{why} ({gap:.0f} s later)"])
        if not n.get("answering") and any(_same_kind(rp, np_) for rp in _parts(row)
                                          for np_ in _parts(n)):
            came_back = f"he came back to the same kind of thing {gap:.0f} s later"
        break                           # only the first real command after it is judged
    ok_line, bad_line = check_result(facts, tool, args)
    if bad_line and not ok_line:
        return Label("unknown", ["the action reported a problem"])
    if came_back:
        return Label("unknown", [came_back])
    if outcome.startswith("failed") or (outcome.startswith("done:") and
                                        _PROBLEM.search(outcome)) or \
            outcome.startswith("not confirmed") or row.get("confirmed") is False:
        return Label("unknown", ["the action reported a problem: " + outcome[:80]])

    # Is the window over? (now None: an old log, read after the fact)
    if not later and now is not None and now - t < RETRY_S:
        return Label("unknown", ["still inside the retry window"])
    if later:
        ev.append(f"next command {later[0][0]:.0f} s later, not a retry")
    else:
        ev.append("nothing else for 30 s")

    if row.get("answering"):
        return Label("unknown", ev + ["an answer to Jarvis's question"])
    if tool in ("answer", "ask"):
        return Label("unknown", ev + ["a reply, not an action"])
    if tool != "steps" and asks_twice(str(row.get("heard", ""))):
        # 21:13 "exit full screen and play the second video" did only the first part.
        return Label("unknown", ev + ["he asked for two things, one was done"])

    # Agreement signals.
    heard, alt = str(row.get("heard", "")), str(row.get("heard_2") or "")
    sig: dict = {}
    hearings = [heard, alt]
    if voice:
        hearings += [str(voice.get(k) or "") for k in ("scribe", "whisper", "parakeet")]
    keys = [request_key(h) for h in hearings if request_key(h)]
    sig["hearings_agree"] = len(keys) >= 2 and keys.count(request_key(heard)) >= 2
    local = (row.get("local") if isinstance(row.get("local"), dict) else None) or \
        (facts.local[0] if facts and facts.local else None)
    claude = (row.get("claude") if isinstance(row.get("claude"), dict) else None) or \
        (facts.claude[0] if facts and facts.claude else None)
    if claude is None and local and row.get("brain") == "claude" and \
            row.get("source") == "model":
        # Claude's own line has rotated out of jarvis.log (a replayed local answer comes
        # days later): what ran was Claude's choice (learnlocal.reference does the same).
        claude = {"tool": tool, "args": args}
    if local and claude:
        sig["brains_agree"] = same_action(local.get("tool", ""), local.get("args"),
                                          claude.get("tool", ""), claude.get("args"))
    else:
        sig["brains_agree"] = False
    # Only a line that looked after the action counts. Not a plain "done": Windows takes
    # a play / pause request and Netflix may ignore it (20:07, 20:43 on 2026-11-17).
    sig["action_checked"] = ok_line and not bad_line and tool != "ignore"
    strength = sum(1 for v in sig.values() if v)
    for k, v in sig.items():
        ev.append(("yes: " if v else "no: ") + k.replace("_", " "))

    unsure = _unsure(row)
    if tool == "ignore":
        if _talk(heard) and (not alt or _talk(alt)) and sig["brains_agree"]:
            return Label("confirmed", ev + ["talk, both models ignored it"], strength, sig)
        return Label("unknown", ev + ["ignored, but not plainly talk"], strength, sig)
    if not (_asks(heard) or (alt and _asks(alt))):
        return Label("unknown", ev + ["the words don't read as a request"], strength, sig)
    if unsure is None:
        return Label("unknown", ev + ["no wake scores recorded"], strength, sig)
    if unsure:
        # Maybe talk or a TV line, however well everything agreed: the wake learner once
        # learnt TV lines as his because an action ran (JARVIS_RULES Mistakes).
        return Label("unknown", ev + ["unsure wake (maybe talk)"], strength, sig)
    if strength < min_strength:
        return Label("unknown", ev + [f"only {strength} agreement signal(s)"], strength, sig)
    return Label("confirmed", ev, strength, sig)


def label_all(rows: list[dict], facts: list[LogFacts | None] | None = None,
              voice: dict | None = None, now: float | None = None,
              min_strength: int = MIN_STRENGTH) -> list[Label]:
    """Labels for every row, in order. voice: voice-log rows by id."""
    facts = facts or [None] * len(rows)
    voice = voice or {}
    out = []
    for i, row in enumerate(rows):
        v = voice.get(row.get("audio")) if row.get("audio") else None
        out.append(label(row, rows[i + 1:i + 30], facts[i], v, now, min_strength))
    return out
