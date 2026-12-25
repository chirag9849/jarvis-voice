"""The habit lane: his most common commands decided from his own history, with no model
(design note: "use those [commands from the last few days, Telegram and Jarvis] ...
so that it becomes better at ... finding what the common things I do are, and then
making an in-command automation for it ... run locally with very limited graphics card
usage and zero cost for the most common ones"). Rule 19 wanted the common commands
hard-coded from the log after a few days of real use; this learns them instead.

Pure Python on the CPU: a dictionary lookup and a few regexes, tens of microseconds, no
network, no graphics card (a design rule). The app asks it after the feature lane and
jarvis.fastlane, before Claude, for spoken commands and for his Telegram chat:

    habits.enable(cfg)                     # app._startup ([habits] in config.toml)
    habits.start(busy=...)                 # builds data/habits.json now, then keeps it fresh
    hit = habits.decide(text, alt, state)  # (tool, args) or None: Claude decides

The table (build(), also scripts/build_habits.py): data/command_log.jsonl (spoken, both
hearings), the Telegram lines in data/jarvis.log* ("telegram 'Next' -> media {...}") and
data/confirmed.jsonl (labels). A use is CLEAN only when it ran (done, no problem
reported), nothing undid it within confirm.RETRY_S (terminate, a second "Hey Jarvis", a
correction, a retry, an undo: jarvis.confirm's own rules, the same ones the learning loop
uses), it wasn't an answer to Jarvis's question, and confirmed.jsonl doesn't call it
wrong. WRONG uses count against it.

What it may decide (precision first):
- ALLOWED tools only, with arguments his words name (grounded). Never a screen task, a
  chat, email, dictated text, a setting other than his box's theme, either safety tier
  (rule 6, also checked on his words), several steps, an answer, or a target taken from
  the situation ("pause the video" = whatever plays: jarvis.fastlane's job, with the live
  snapshot). A hand-edited data/habits.json can't add anything: entries are checked again
  when loaded.
- A phrase: the same words (normalized) carried out cleanly min_uses times with ONE
  action, never cleanly with another, wrong at most max_wrong_share of the time, and the
  latest use not undone (an undo sends it back to Claude until a clean use).
- A family of a phrase: an equal verb ("resume / continue / watch" = "play", "launch" =
  "open", "shift / transfer" = "move") and without "the / my / a / an".
- Templates for the classes he uses (a design rule), grounded in his data: "move <an app whose
  window he has moved> to the <Nth> monitor", "switch the speaker to <device he has used>",
  "play <a song he has played on Spotify min_uses times>", "<habit> on the <Nth>
  monitor" for open_app / youtube_play / netflix_open, and (2026-11-22) "open <an app he
  has opened cleanly OPEN_MIN times, in any words>". An app may be named by its usual
  mishearing ("cloud" = Claude, _GROUNDS).
- (2026-11-22) A hearing that sounds like a habit word by word ("open whisper flow" =
  "open wispr flow", same first word, as many words): that habit, when its own history
  doesn't stand against it. A proven phrase (proven_uses clean, never another action) isn't
  held back by one undo; two in a row still send it to Claude. Second Brain's fixed panel
  buttons (review my day, pause / resume, tour, presenter...) when its own forms
  (secondbrain.intent) read the same button; never clear, search or note.
- Both hearings must say it (a design rule): the same words or the same habit, or the same verb
  with the rest misheard ("Open Spotify." / "Open S45."), or close hearings
  (extras.close_hearings); never when the second hearing is another request or several
  words longer. Never one word ("Netflix.", "Spotify.": a TV line says those too). The
  brain's own request checks pass too (asks_jarvis, has_evidence). Never for an answer to
  Jarvis's question, after an unsure wake, or while a feature module waits for an answer.
- A pause / next / previous of an app needs that app playing in the fast lane's snapshot.
"""
from __future__ import annotations

import ast
import ctypes
import json
import logging
import os
import re
import threading
import time
from collections import Counter
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path

from . import confirm, soundalike, titlemask, whichbrowser
from .config import DATA_DIR
from .fastlane import collapse

log = logging.getLogger("jarvis")

DEFAULTS = {
    "enabled": True,
    # Clean uses a phrase needs. 2: the same words carried out twice with the same action,
    # never undone and never a different action, is Claude agreeing with itself on his
    # exact words (it is right ~96% of the time alone, bench 140/146); a wrong one later
    # sends the phrase back to Claude (last use wrong) until a clean one.
    "min_uses": 2,
    # Wrong uses of the winning action, of its clean + wrong: at most one in three. The
    # labels are strict on purpose (a "pause" 13 s after "play Netflix", a second "Hey
    # Jarvis" during a dictation all count as wrong), so 0 would hold back habits Claude
    # gets right; the latest use being wrong always holds a phrase back.
    "max_wrong_share": 0.34,
    # A phrase is "proven" when it was carried out cleanly this often and Claude never
    # did anything else with these words: then one undo doesn't send it back to Claude
    # (two undos in a row still do). 2026-11-22: "Play Netflix" (18 clean, 3 undone,
    # never another action) went back to Claude after he stopped it once. 0 = off.
    "proven_uses": 6,
    # A hearing whose words sound like a habit's, word by word, with the same first word
    # ("open whisper flow" = "open wispr flow"). Its own history still counts against it.
    "soundalike": True,
    "templates": True,        # the class templates (window move, speaker, songs, monitor, open)
    "days": 30,               # history read (older commands don't count)
    "max_monitor": 3,         # his screens (control.monitors: 1, 2, 3)
    "rebuild_s": 600.0,       # rebuilt at most this often while new commands come in
    "check_s": 60.0,          # how often the builder looks for new commands
    "start_delay_s": 5.0,     # the first build, after Jarvis's start-up
    "reload_check_s": 5.0,    # decide() looks for a newer data/habits.json this often
}
VERSION = 2                  # 2: entries keep "recent" statuses; "opens" (2026-11-22)
FILE = DATA_DIR / "habits.json"
clock = time.time            # the build's "now" (tests patch it)

# ---- what it may decide ----------------------------------------------------------------

ALLOWED = frozenset({"media", "app_control", "open_app", "spotify_resume", "spotify_play",
                     "youtube_play", "netflix_open", "window", "volume", "theme",
                     "audio_output", "start_second_brain", "stop_second_brain", "dictate",
                     "second_brain_control"})
NO_ARGS = frozenset({"spotify_resume", "start_second_brain", "stop_second_brain",
                     "dictate"})
MEDIA_ACTIONS = frozenset({"play", "pause", "next", "previous"})
WINDOW_ACTIONS = frozenset({"move", "maximize", "minimize", "restore", "front"})
MONITOR_TOOLS = frozenset({"open_app", "youtube_play", "netflix_open"})
THEMES = frozenset({"glass", "sui", "next"})
# The arguments each tool may carry (anything else: not a habit).
ARGS = {"media": {"action", "app"}, "app_control": {"app", "action", "seconds"},
        "open_app": {"name", "monitor"}, "spotify_play": {"query", "kind", "count"},
        "youtube_play": {"query", "newest", "monitor"}, "netflix_open": {"title", "monitor"},
        "window": {"action", "app", "monitor"}, "volume": {"direction", "level", "app"},
        "theme": {"name"}, "audio_output": {"device"},
        "second_brain_control": {"action", "text"}}
# Second Brain's panel buttons the lane may press (2026-11-22): the ones whose words are
# the same every time. Never clear (removes his cards), search or note (his own words).
SB_ACTIONS = frozenset({"pause", "resume", "review", "tour", "presenter", "show_me",
                        "open_note", "bring_back"})
SB_TEXTS = frozenset({"", "day", "week", "on", "off"})
# The open template (2026-11-22): an app opened cleanly at least this often (any words).
OPEN_MIN = 2
SOUND_NEAR = 0.85            # soundalike.score for "the same word, misheard"
# Words that name an app outright (jarvis.learnlocal's, plus Claude's usual mishearing).
_GROUNDS = {"youtube": {"youtube"}, "netflix": {"netflix"}, "brave": {"brave", "browser"},
            "spotify": {"spotify", "music", "song", "songs"},
            "video player": {"vlc", "player"}, "vlc": {"vlc", "player"},
            "claude": {"claude", "cloud", "claud", "clawed"}}
_GENERIC = {"music", "song", "songs", "spotify", "netflix", "youtube", "video", "videos",
            "something", "anything", "it", "this", "that", "the", "a", "liked songs"}
_QUERY_SKIP = {"by", "the", "a", "an", "on", "of", "song", "track", "album", "playlist",
               "feat", "ft", "spotify", "youtube", "video", "play", "and", "from", "in"}


def _app_control_actions() -> set:
    """App controls that are plain keys of a player or Brave: never "other" (raw keys),
    "speed" (needs keys) or a light account action (rule 6's easier tier)."""
    try:
        from .control import ACTION_NAMES
        names = set(ACTION_NAMES)
    except Exception:
        names = {"full_screen", "exit_full_screen", "forward", "back", "next", "previous",
                 "captions", "subtitles", "theatre", "mute"}
    try:
        from .brain import ACCOUNT_ACTIONS
        account = set(ACCOUNT_ACTIONS)
    except Exception:
        account = set()
    account |= {"like", "unlike", "dislike", "subscribe", "unsubscribe", "follow",
                "unfollow", "save", "watch_later", "add_to_playlist"}
    return names - {"other", "speed"} - account


_SAFE_CONTROLS: set | None = None


def safe_controls() -> set:
    global _SAFE_CONTROLS
    if _SAFE_CONTROLS is None:
        _SAFE_CONTROLS = _app_control_actions()
    return _SAFE_CONTROLS


def safe_words(text: str | None) -> bool:
    """His words ask for nothing in either safety tier (a design rule): not the hard tier
    (agent.hard_request, brain.must_refuse) and not the easier one (agent.easy_request:
    close, sign in, consent, account actions, settings). Can't tell: no."""
    if not text:
        return True
    try:
        from .agent import easy_request, hard_request
        from .brain import must_refuse
        return not (hard_request(text) or easy_request(text) or must_refuse(text))
    except Exception:
        log.debug("habits: couldn't check the safety tiers", exc_info=True)
        return False


def valid(tool: str, args: dict | None) -> bool:
    """The action is one the habit lane may give (the allowlist and its arguments)."""
    if tool not in ALLOWED or not isinstance(args, dict):
        return False
    if tool in NO_ARGS:
        return not args
    if set(args) - ARGS.get(tool, set()):
        return False
    if tool == "second_brain_control":
        return args.get("action") in SB_ACTIONS and \
            str(args.get("text") or "").strip().lower() in SB_TEXTS
    for k, v in args.items():
        if v is None or (isinstance(v, str) and not v.strip()):
            return False
        if isinstance(v, str) and len(v) > 120:
            return False
    if tool == "media":
        return args.get("action") in MEDIA_ACTIONS and bool(args.get("app"))
    if tool == "app_control":
        return bool(args.get("app")) and args.get("action") in safe_controls()
    if tool == "open_app":
        try:
            from .tools import APP_BLOCKLIST
            if APP_BLOCKLIST.search(str(args.get("name", ""))):
                return False
        except Exception:
            return False
        return bool(args.get("name"))
    if tool == "window":
        if args.get("action") not in WINDOW_ACTIONS or not args.get("app"):
            return False
        return args.get("action") != "move" or isinstance(args.get("monitor"), int)
    if tool == "volume":
        if args.get("direction") not in ("up", "down", "set"):
            return False
        return args.get("direction") != "set" or isinstance(args.get("level"), int)
    if tool == "theme":
        return args.get("name") in THEMES
    if tool in ("spotify_play", "youtube_play", "netflix_open"):
        key = "title" if tool == "netflix_open" else "query"
        q = str(args.get(key) or "").strip().lower()
        return bool(q) and q not in _GENERIC
    if tool == "audio_output":
        return bool(args.get("device"))
    return False


# ---- words -------------------------------------------------------------------------------

_LEAD = re.compile(r"^(?:(?:(?:hey|hi|ok|okay|a|hay|he|hei)\s+)?jarvis\s+|(?:hey|hi|ok|okay)\s+)?"
                   r"(?:(?:please|kindly|can you|could you|would you|will you)\s+)*")
_TAIL = re.compile(r"(?:\s+(?:please|now|for me|jarvis|thanks|thank you))+$")
_FILLER = {"uh", "um", "uhh", "umm", "uhm", "hmm", "er", "erm", "ah", "mm"}


def phrase(text: str | None) -> str:
    """His words with what doesn't change the request taken out: case, punctuation,
    contractions, "uh", a leading "Hey Jarvis", "please", a repeat ("Open Spotify. Open
    Spotify." -> "open spotify")."""
    t = (text or "").lower().replace("\u2019", "'").replace("\u2018", "'")
    for rx, rep in confirm._CONTRACT:
        t = re.sub(rx, rep, t)
    t = re.sub(r"[^a-z0-9 ]+", " ", t.replace("'", ""))
    t = " ".join(w for w in t.split() if w not in _FILLER)
    t = _TAIL.sub("", _LEAD.sub("", t)).strip()
    t = " ".join(w for w in t.split() if w != "please")
    return collapse(t)


def squash(p: str) -> str:
    """The key: no spaces ("OpenCloud" = "open cloud", "ThinkSchool" = "Think School")."""
    return "".join((p or "").split())


_FAMILY_VERB = {"resume": "play", "continue": "play", "unpause": "play", "watch": "play",
                "launch": "open", "shift": "move", "transfer": "move"}
_ARTICLES = {"the", "my", "a", "an"}


def family(p: str) -> str:
    """The phrase with an equal verb and no articles: "resume netflix" / "watch netflix"
    -> "playnetflix", "launch my spotify app" -> "openspotify". "stop" and "pause" stay
    apart ("stop second brain" closes it, "pause second brain" pauses it)."""
    return "".join(family_words(p))


def family_words(p: str) -> list[str]:
    """family()'s words, still apart: ["play", "netflix"]."""
    ws = (p or "").split()
    if not ws:
        return []
    ws = [_FAMILY_VERB.get(ws[0], ws[0])] + [w for w in ws[1:] if w not in _ARTICLES]
    if ws[0] == "open" and len(ws) > 2 and ws[-1] in ("app", "application"):
        ws = ws[:-1]
    return ws


_VERB_GROUP = {"play": "play", "resume": "play", "continue": "play", "unpause": "play",
               "watch": "play", "pause": "pause", "stop": "stop", "open": "open",
               "launch": "open", "start": "start", "activate": "start", "close": "close",
               "quit": "close", "exit": "close", "deactivate": "close", "next": "next",
               "skip": "next", "previous": "previous", "mute": "mute", "unmute": "mute",
               "move": "move", "shift": "move", "transfer": "move", "switch": "switch",
               "change": "switch", "set": "set", "turn": "turn", "search": "search",
               "show": "show", "find": "find", "full": "full", "increase": "up",
               "decrease": "down", "lower": "down", "raise": "up"}
_NOT_VERBS = {"player", "players", "playlist", "playlists", "playback", "playing",
              "opener", "openers", "starter", "starters", "stopwatch", "setting",
              "settings", "setup", "shows", "showing", "fully", "switches", "changes"}


def verb(p: str) -> str | None:
    """The kind of request the first word makes, also when the recogniser glued it to the
    next word ("OpenSportify", "Playfoodscreen", "opens partify")."""
    ws = (p or "").split()
    if not ws:
        return None
    w = ws[0]
    if w in _VERB_GROUP:
        return _VERB_GROUP[w]
    if w in _NOT_VERBS:
        return None
    for v, g in _VERB_GROUP.items():
        if len(v) >= 4 and w.startswith(v) and (len(w) - len(v) >= 3 or w == v + "s"):
            return g
    return None


_ORD = {"first": 1, "1st": 1, "one": 1, "1": 1, "second": 2, "2nd": 2, "two": 2, "2": 2,
        "third": 3, "3rd": 3, "three": 3, "3": 3, "fourth": 4, "4th": 4, "four": 4, "4": 4}
_ORDW = "(?:" + "|".join(sorted(_ORD, key=len, reverse=True)) + ")"
_SCREEN = r"(?:monitor|screen|display)"
_ON_SCREEN = (rf"(?:on|to|onto|into|in) (?:my |the )?(?:(?P<n1>{_ORDW}) {_SCREEN}|"
              rf"{_SCREEN} (?:number |no )?(?P<n2>{_ORDW}))")
_MONITOR_TAIL = re.compile(rf"^(?P<base>.+?) {_ON_SCREEN}$")
_WINDOW_MOVE = re.compile(
    rf"^(?:move|shift|transfer|send|take|switch|put|bring|throw) (?:my |the |this )?"
    rf"(?P<app>[a-z0-9 ]+?)(?: window| browser| app| player)? {_ON_SCREEN}$")
_SPEAKER = re.compile(
    r"^(?:switch|change|set|move|put|turn|shift) (?:the |my )?(?:speakers?|audio|sound|"
    r"output|audio output|sound output|playback|audio device|output device|sound device)"
    r"(?: device)? (?:to|on|onto) (?:the |my )?(?P<dev>[a-z0-9 ]+)$")
_SONG = re.compile(r"^(?:open spotify and )?(?:play|put on) (?P<q>[a-z0-9 ]+?)"
                   r"(?: on (?:my )?spotify| song| on spotify)?$")
# "open <an app he has opened>" (2026-11-22): open / launch, "up", the app's own word.
_OPEN = re.compile(r"^(?:open|launch)(?: up)? (?:my |the |this )?(?P<app>[a-z0-9 ]+?)"
                   r"(?: app| application)?$")


_OPEN_NOT_NAMES = {"music", "song", "songs", "musicapp", "songapp", "player", "browser",
                   "video", "videos", "videoplayer"}


def _app_in(words: str, store: dict) -> str | None:
    """The app these words name among `store` (squashed name -> his spelling): the
    name itself ("brave browser" -> Brave too), or one word that names it outright
    (_GROUNDS: "cloud" -> Claude, "song" -> Spotify)."""
    k = squash(words)
    if not k:
        return None
    if k in store:
        return store[k]
    for tail in ("browser", "window", "app", "player"):
        if k.endswith(tail) and k[:-len(tail)] in store:
            return store[k[:-len(tail)]]
    ws = words.split()
    if len(ws) != 1:
        return None
    hits = {v for v in store.values() if ws[0] in _GROUNDS.get(v.lower().strip(), ())
            or ws[0] in whichbrowser.grounds(v.lower().strip())}
    return hits.pop() if len(hits) == 1 else None


def _monitor(m: re.Match) -> int | None:
    return _ORD.get(m.group("n1") or m.group("n2") or "")


def _words(texts) -> list[str]:
    out: list[str] = []
    for t in texts:
        out += soundalike.words(t or "")
    return out


def _named_in(value: str, said: list[str], key: str = "") -> bool:
    """Is this name / query in his words? Every word of it (spelling or sound), the whole
    of it with the spaces gone ("ThinkSchool"), or a word that names the app outright."""
    vw = [w for w in soundalike.words(value) if w not in _QUERY_SKIP] or \
        soundalike.words(value)
    if not vw:
        return False
    have = set(said)
    low = value.lower().strip()
    if key in ("app", "name") and (_GROUNDS.get(low, set()) | whichbrowser.grounds(low)) & have:
        return True
    if "".join(vw) in "".join(said):
        return True
    for w in vw:
        if w in have:
            continue
        if not any(soundalike.score(w, h) >= 0.85 for h in have):
            return False
    return True


def _numbers(said: list[str]) -> set[int]:
    out = {_ORD[w] for w in said if w in _ORD}
    for w in said:
        if w.isdigit():
            out.add(int(w))
    try:
        from .commands import _word_number
        for i in range(len(said)):
            for j in range(i + 1, min(len(said), i + 3) + 1):
                n = _word_number(" ".join(said[i:j]))
                if n is not None and " ".join(said[i:j]) not in ("a", "and"):
                    out.add(n)
    except Exception:
        pass
    return out


# The players the words can name (jarvis.fastlane's names) and the app each media / volume
# / app_control argument means.
_PLAYER_OF = {"netflix": "netflix", "youtube": "youtube", "spotify": "spotify", "vlc": "vlc",
              "video player": "vlc", "player": "vlc", "media player": "vlc", "prime": "prime",
              "prime video": "prime", "hotstar": "hotstar", "brave": "brave"}


def _player_named(hearings) -> set[str]:
    """The players his words name ("Spotify volume to 80" names Spotify)."""
    from .fastlane import _named
    out = set()
    for h in hearings:
        app, _kind = _named(phrase(h))
        if app:
            out.add(app)
    return out


def grounded(tool: str, args: dict, hearings) -> bool:
    """His words name every target in the arguments (not the situation: "pause the video"
    -> YouTube came from what played, "play the video I was watching" -> its title), and
    the arguments name the player his words name ("Spotify volume to 80" -> the PC's
    volume was wrong, 2026-11-18 12:05)."""
    said = _words(hearings)
    if not said:
        return False
    if tool in ("media", "volume", "app_control"):
        named = _player_named([h for h in hearings if h])
        app = _PLAYER_OF.get(str(args.get("app") or "").lower().strip())
        if named and (app is None or app not in named) and app != "brave":
            return False
    if tool == "media":
        return bool(args.get("app")) and _named_in(str(args["app"]), said, "app")
    if tool in ("app_control", "window"):
        if not args.get("app") or not _named_in(str(args["app"]), said, "app"):
            return False
        if tool == "window" and args.get("action") == "move":
            return args.get("monitor") in _numbers(said)
        return True
    if tool == "open_app":
        if not _named_in(str(args.get("name", "")), said, "name"):
            return False
        return "monitor" not in args or args["monitor"] in _numbers(said)
    if tool == "volume":
        if args.get("app") and not _named_in(str(args["app"]), said, "app"):
            return False
        return args.get("direction") != "set" or args.get("level") in _numbers(said)
    if tool == "theme":
        return args.get("name") == "next" or args.get("name") in said
    if tool == "audio_output":
        return _named_in(str(args.get("device", "")), said)
    if tool in ("spotify_play", "youtube_play", "netflix_open"):
        key = "title" if tool == "netflix_open" else "query"
        if not _named_in(str(args.get(key, "")), said):
            return False
        if args.get("newest") and not ({"latest", "newest", "new", "recent"} & set(said)):
            return False
        return "monitor" not in args or args["monitor"] in _numbers(said)
    if tool == "second_brain_control":
        return _sb_asks(args, hearings)
    return tool in NO_ARGS


def _sb_asks(args: dict, hearings) -> bool:
    """Second Brain's own full-sentence forms (secondbrain.intent) read this button, with
    the same text, from at least one hearing ("review my day" -> review, day)."""
    try:
        from .secondbrain import intent
    except Exception:
        return False
    want = (str(args.get("action")), str(args.get("text") or "").strip().lower())
    for h in hearings:
        if not h:
            continue
        try:
            got = intent(h)
        except Exception:
            continue
        if got and got[0] == "second_brain_control" and isinstance(got[1], dict) and \
                (str(got[1].get("action")),
                 str(got[1].get("text") or "").strip().lower()) == want:
            return True
    return False


def _action_id(tool: str, args: dict) -> str:
    """The same action whatever the spelling Claude used ("Spotify" / "spotify")."""
    norm = {k: (v.lower().strip() if isinstance(v, str) else v) for k, v in args.items()}
    if tool == "media" and norm.get("app") in ("vlc", "player", "media player"):
        norm["app"] = "video player"
    return tool + " " + json.dumps(norm, sort_keys=True)


# ---- the history -------------------------------------------------------------------------

_TG = re.compile(r"^(\d{4}-\d\d-\d\d \d\d:\d\d:\d\d),\d+ INFO telegram (.+?) -> (\w+) "
                 r"(\{.*\})\s*$")
_LINE_T = re.compile(r"^(\d{4}-\d\d-\d\d \d\d:\d\d:\d\d),\d+ ")


def _ts(t: str | None) -> float:
    try:
        return datetime.strptime(str(t), "%Y-%m-%d %H:%M:%S").timestamp()
    except (TypeError, ValueError):
        return 0.0


def read_jsonl(path: Path) -> list[dict]:
    rows = []
    for p in (path.with_name(path.name + ".1"), path):      # the rotated one first
        try:
            with open(p, encoding="utf-8") as f:
                for line in f:
                    line = line.strip()
                    if not line:
                        continue
                    try:
                        row = json.loads(line)
                    except ValueError:
                        continue
                    if isinstance(row, dict) and not titlemask.hid(row):
                        rows.append(row)
        except OSError:
            continue
    return rows


def read_log_lines(data_dir: Path) -> list[str]:
    out: list[str] = []
    for name in ("jarvis.log.2", "jarvis.log.1", "jarvis.log"):
        try:
            with open(Path(data_dir) / name, encoding="utf-8", errors="replace") as f:
                out.extend(f.readlines())
        except OSError:
            continue
    return out


def telegram_rows(lines) -> list[dict]:
    """His Telegram commands from data/jarvis.log* (apphooks: "telegram 'Next' -> media
    {'action': 'next'}"). The log keeps no outcome: "done" unless a failure line follows
    before the next command; things the phone may not run are left out."""
    from .apphooks import PHONE_BLOCKED
    out: list[dict] = []
    for i, raw in enumerate(lines):
        m = _TG.match(raw.rstrip("\n"))
        if not m:
            continue
        try:
            text, args = ast.literal_eval(m.group(2)), ast.literal_eval(m.group(4))
        except (ValueError, SyntaxError, TypeError, MemoryError, RecursionError):
            continue                    # a line that nests deeply is skipped too (hunt 2026-12-03)
        if not isinstance(text, str) or not isinstance(args, dict) or titlemask.hid([text, args]):
            continue
        name = m.group(3)
        if name in PHONE_BLOCKED:
            continue
        outcome = "done"
        t0 = _ts(m.group(1))
        for later in lines[i + 1:i + 40]:
            lt = _LINE_T.match(later)
            if lt and _ts(lt.group(1)) - t0 > 20:
                break
            if " INFO telegram '" in later or ' INFO telegram "' in later:
                break
            if "telegram: the command failed" in later or "Traceback" in later:
                outcome = "failed"
                break
        out.append({"t": m.group(1), "heard": text, "tool": name, "args": args,
                    "source": "telegram", "outcome": outcome})
    return out


def read_labels(path: Path) -> dict[str, str]:
    """confirmed.jsonl: id -> "confirmed" / "wrong"."""
    return {str(r.get("id")): str(r.get("label")) for r in read_jsonl(path)
            if r.get("id") and r.get("label") in ("confirmed", "wrong")}


@dataclass
class Use:
    """One command that ran, judged."""
    t: float
    when: str
    tool: str
    args: dict
    status: str                      # "clean" | "wrong" | "unclear"
    say: str                         # his words, normalized
    keys: list[tuple[str, str]] = field(default_factory=list)       # (key, words)
    families: list[tuple[str, str]] = field(default_factory=list)
    channel: str = "voice"           # "voice" | "telegram"


def _skip_reason(row: dict) -> str | None:
    tool = row.get("tool")
    if not tool or not row.get("heard") or row.get("source") in ("wake", "owner"):
        return "not a command"
    if tool not in ALLOWED:
        return "not an allowed action"
    if row.get("answering"):
        return "an answer to Jarvis's question"
    if row.get("second_try") or row.get("fallback"):
        return "a second try"
    args = row.get("args") if isinstance(row.get("args"), dict) else {}
    if not valid(tool, args):
        return "arguments not allowed"
    hearings = [row.get("heard"), row.get("heard_2")]
    if not grounded(tool, args, hearings):
        return "target from the situation"
    if not all(safe_words(h) for h in hearings if h):
        return "safety-tier words"
    return None


def _status(row: dict, nxt: list[dict], facts, labels: dict, now: float) -> str:
    """clean / wrong / unclear, with jarvis.confirm's rules. The wake is taken as sure and
    no agreement signals are needed: whether it was him is the listener's question; here
    only "did these words lead to this action, and did he keep it" counts."""
    lid = labels.get(str(row.get("audio") or row.get("t")))
    if lid == "wrong":
        return "wrong"
    sure = dict(row, wake={"stock": 1.0, "personal": 1.0, "voice": 1.0})
    lab = confirm.label(sure, nxt, facts, None, now, min_strength=0)
    if lab.label == "wrong":
        return "wrong"
    if lab.label == "confirmed" or lid == "confirmed":
        return "clean"
    return "unclear"


def judge(rows: list[dict], tg: list[dict] = (), log_lines=(), labels: dict | None = None,
          now: float | None = None, days: float = 30.0) -> tuple[list[Use], Counter]:
    """Every allowed command in the history, judged, with its keys. Returns (uses, why
    the others were left out)."""
    now = clock() if now is None else now
    labels = labels or {}
    cutoff = now - days * 86400
    voice = sorted([r for r in rows if isinstance(r, dict)], key=lambda r: _ts(r.get("t")))
    facts_v = [None] * len(voice)
    if log_lines:
        try:
            facts_v = confirm.attach(voice, confirm.parse_log(log_lines))
        except Exception:
            log.debug("habits: couldn't read the log facts", exc_info=True)
    facts = {id(r): f for r, f in zip(voice, facts_v)}
    allr = sorted(voice + [dict(r) for r in tg], key=lambda r: _ts(r.get("t")))
    uses: list[Use] = []
    skipped: Counter = Counter()
    for i, row in enumerate(allr):
        t = _ts(row.get("t"))
        if t < cutoff:
            skipped["older than the window"] += 1
            continue
        why = _skip_reason(row)
        if why:
            skipped[why] += 1
            if why == "not an allowed action":
                skipped["tool " + str(row.get("tool"))] += 1
            continue
        args = dict(row["args"])
        status = _status(row, allr[i + 1:i + 30], facts.get(id(row)), labels, now)
        pa = phrase(row["heard"])
        if not pa:
            skipped["no words"] += 1
            continue
        keys, fams = [(squash(pa), pa)], [(family(pa), pa)]
        alt = row.get("heard_2")
        if alt:
            # The second hearing's words too, when they are a hearing of the same request.
            pb = phrase(alt)
            if pb and squash(pb) != squash(pa) and _close(row["heard"], alt) and \
                    verb(pa) == verb(pb):
                keys.append((squash(pb), pb))
                if family(pb) != family(pa):
                    fams.append((family(pb), pb))
        uses.append(Use(t, str(row.get("t")), row["tool"], args, status, pa, keys, fams,
                        "telegram" if row.get("source") == "telegram" else "voice"))
    return uses, skipped


def _close(a: str, b: str) -> bool:
    try:
        from .extras import close_hearings
        return close_hearings(a, b)
    except Exception:
        return False


def _entry(store: dict, key: str, u: Use, say: str | None = None) -> None:
    say = say or u.say
    e = store.setdefault(key, {"say": say, "actions": {}, "last": None, "last_t": "",
                               "recent": []})
    a = e["actions"].setdefault(_action_id(u.tool, u.args),
                                {"tool": u.tool, "args": u.args, "clean": 0, "wrong": 0,
                                 "unclear": 0, "telegram": 0})
    a[u.status] += 1
    if u.channel == "telegram":
        a["telegram"] += 1
    if u.status == "clean":
        a["args"] = u.args                 # the latest clean spelling
    if u.when >= e["last_t"]:
        e["last"], e["last_t"] = u.status, u.when
        e["recent"] = (e["recent"] + [u.status])[-3:]      # the last three, oldest first
        if u.status == "clean":
            e["say"] = say


def aggregate(uses: list[Use]) -> dict:
    """The table data/habits.json holds (counts only; qualifying is Table's job, so the
    settings can change without a rebuild)."""
    phrases: dict = {}
    families: dict = {}
    songs: dict = {}
    apps: dict = {}
    devices: dict = {}
    opens: dict = {}
    for u in uses:
        for k, say in u.keys:
            _entry(phrases, k, u, say)
        for f, say in u.families:
            _entry(families, f, u, say)
        if u.tool == "spotify_play":
            _entry(songs, squash(phrase(str(u.args.get("query", "")))), u)
        if u.status != "clean":
            continue
        name = u.args.get("app") if u.tool == "window" else None
        if name:
            d = apps.setdefault(squash(phrase(str(name))), Counter())
            d[str(name)] += 1
        if u.tool == "audio_output":
            d = devices.setdefault(squash(phrase(str(u.args["device"]))), Counter())
            d[str(u.args["device"])] += 1
        if u.tool == "open_app" and u.args.get("name"):
            d = opens.setdefault(squash(phrase(str(u.args["name"]))), Counter())
            d[str(u.args["name"])] += 1

    def flat(store: dict) -> dict:
        return {k: dict(v, actions=list(v["actions"].values())) for k, v in store.items()}

    def names(store: dict) -> dict:
        return {k: {"value": c.most_common(1)[0][0], "clean": sum(c.values())}
                for k, c in store.items()}
    return {"phrases": flat(phrases), "families": flat(families), "songs": flat(songs),
            "apps": names(apps), "devices": names(devices), "opens": names(opens)}


def build(rows: list[dict], tg: list[dict] = (), log_lines=(), labels: dict | None = None,
          now: float | None = None, cfg: dict | None = None) -> dict:
    cfg = {**DEFAULTS, **(cfg or {})}
    now = clock() if now is None else now
    t0 = time.perf_counter()
    uses, skipped = judge(rows, tg, log_lines, labels, now, float(cfg.get("days", 30)))
    data = aggregate(uses)
    status = Counter(u.status for u in uses)
    data.update(version=VERSION, built=time.strftime("%Y-%m-%d %H:%M:%S",
                                                     time.localtime(now)),
                counts={"commands": len(rows), "telegram": len(tg),
                        "labels": len(labels or {}), "allowed_uses": len(uses),
                        **{f"uses_{k}": v for k, v in status.items()}},
                skipped=dict(skipped.most_common()),
                build_ms=round((time.perf_counter() - t0) * 1000, 1))
    return data


def build_from(data_dir: Path | None = None, now: float | None = None,
               cfg: dict | None = None) -> dict:
    data_dir = Path(data_dir or DATA_DIR)
    rows = read_jsonl(data_dir / "command_log.jsonl")
    lines = read_log_lines(data_dir)
    return build(rows, telegram_rows(lines), lines,
                 read_labels(data_dir / "confirmed.jsonl"), now, cfg)


def write(data: dict, path: Path) -> None:
    path = Path(path)
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_text(json.dumps(data, ensure_ascii=False, indent=1), encoding="utf-8")
    os.replace(tmp, path)


# ---- the table -------------------------------------------------------------------------

@dataclass(frozen=True)
class Hit:
    tool: str
    args: dict
    via: str                         # "phrase" / "family" / "song" / "window" / "speaker"
    key: str
    uses: int

    def pair(self) -> tuple[str, dict]:
        return self.tool, dict(self.args)


def _int(v) -> int:
    try:
        return max(0, int(v or 0))
    except (TypeError, ValueError):
        return 0


@dataclass
class _Entry:
    """One key's history: per action (id) its clean / wrong / unclear counts."""
    last: str | None
    acts: dict                       # action id -> [clean, wrong, unclear]
    pairs: dict                      # action id -> (tool, args)
    say: str = ""                    # his words (normalized, spaces kept)
    recent: tuple = ()               # the last three statuses, oldest first (version 2)


class Table:
    """data/habits.json read with the settings: only what qualifies, checked again.

    lookup() tries, in order: the exact phrase, its family, then the templates. A key
    whose own history contradicts a candidate stops the search (Claude decides): its
    latest use was undone, Claude did something else with these words (a clean or an
    unclear use of another action), or the candidate itself was undone too often."""

    def __init__(self, data: dict | None, cfg: dict | None = None):
        cfg = {**DEFAULTS, **(cfg or {})}
        self.min_uses = max(1, int(cfg.get("min_uses", 2)))
        self.max_wrong = float(cfg.get("max_wrong_share", 0.34))
        self.templates = bool(cfg.get("templates", True))
        self.max_monitor = int(cfg.get("max_monitor", 3))
        self.proven_uses = _int(cfg.get("proven_uses", 6))
        self.soundalike = bool(cfg.get("soundalike", True))
        data = data if isinstance(data, dict) else {}
        self.built = str(data.get("built", ""))
        self.raw_phrases = self._entries(data.get("phrases"))
        self.raw_families = self._entries(data.get("families"))
        self.raw_songs = self._entries(data.get("songs"))
        self.phrases = self._qualify(self.raw_phrases)
        self.families = self._qualify(self.raw_families)
        self.songs = {k: v for k, v in self._qualify(self.raw_songs).items()
                      if v.tool == "spotify_play"}
        self.apps = self._names(data.get("apps"))
        self.devices = self._names(data.get("devices"))
        self.opens = self._names(data.get("opens"), max(OPEN_MIN, self.min_uses))
        # Qualifying phrases by (first word, number of words) for the sound-alike look.
        self._shapes: dict[tuple[str, int], list[tuple[str, list[str]]]] = {}
        for key in self.phrases:
            fw = family_words(self.raw_phrases[key].say)
            if len(fw) >= 2:
                self._shapes.setdefault((fw[0], len(fw)), []).append((key, fw))

    def __len__(self) -> int:
        return len(self.phrases) + len(self.families) + len(self.songs) + \
            (len(self.apps) + len(self.devices) + len(self.opens) if self.templates else 0)

    @staticmethod
    def _names(store, least: int = 1) -> dict[str, str]:
        out = {}
        for k, v in (store if isinstance(store, dict) else {}).items():
            if isinstance(v, dict) and v.get("value") and _int(v.get("clean")) >= least:
                out[str(k)] = str(v["value"])
        return out

    @staticmethod
    def _entries(store) -> dict[str, _Entry]:
        out: dict[str, _Entry] = {}
        for key, e in (store if isinstance(store, dict) else {}).items():
            if not isinstance(e, dict) or not isinstance(e.get("actions"), list):
                continue
            acts, pairs = {}, {}
            for a in e["actions"]:
                if not isinstance(a, dict) or not isinstance(a.get("args"), dict):
                    continue
                aid = _action_id(str(a.get("tool")), a["args"])
                acts[aid] = [_int(a.get("clean")), _int(a.get("wrong")),
                             _int(a.get("unclear"))]
                pairs[aid] = (str(a.get("tool")), dict(a["args"]))
            if acts:
                rec = e.get("recent")
                rec = tuple(str(x) for x in rec) if isinstance(rec, list) else ()
                out[str(key)] = _Entry(e.get("last"), acts, pairs, str(e.get("say") or ""),
                                       rec)
        return out

    def proven(self, e: _Entry | None, aid: str) -> bool:
        """Carried out cleanly proven_uses times, never any other action (clean, unclear
        or undone), undone at most max_wrong_share of the time, and not undone twice in a
        row at the end: one undo then is about that moment (he changed his mind, the
        site was slow), not about what the words mean."""
        if e is None or self.proven_uses <= 0 or set(e.acts) != {aid}:
            return False
        clean, wrong, _ = e.acts[aid]
        if clean < max(self.proven_uses, self.min_uses) or \
                wrong > self.max_wrong * (clean + wrong):
            return False
        return len(e.recent) >= 2 and e.recent[-1] == "wrong" and e.recent[-2] != "wrong"

    def blocks(self, e: _Entry | None, aid: str) -> bool:
        """Does this key's own history stand against the action `aid`?"""
        if e is None:
            return False
        if e.last == "wrong" and not self.proven(e, aid):
            return True                   # undone last time: Claude until a clean use
        for other, (clean, _wrong, unclear) in e.acts.items():
            if other != aid and clean + unclear > 0:
                return True               # Claude did something else with these words
        clean, wrong, _ = e.acts.get(aid, [0, 0, 0])
        return wrong > self.max_wrong * (clean + wrong)

    def _qualify(self, entries: dict[str, _Entry]) -> dict[str, Hit]:
        out: dict[str, Hit] = {}
        for key, e in entries.items():
            aid = max(e.acts, key=lambda a: (e.acts[a][0], -e.acts[a][1]))
            clean = e.acts[aid][0]
            if clean < self.min_uses or self.blocks(e, aid):
                continue
            tool, args = e.pairs[aid]
            if not valid(tool, args):
                continue                  # never anything off the allowlist
            out[key] = Hit(tool, args, "", key, clean)
        return out

    def _base(self, p: str) -> Hit | None:
        k, f = squash(p), family(p)
        h = self.phrases.get(k)
        if h is not None:
            return Hit(h.tool, h.args, "phrase", k, h.uses)
        ep, ef = self.raw_phrases.get(k), self.raw_families.get(f)
        h = self.families.get(f)
        if h is not None:
            if self.blocks(ep, _action_id(h.tool, h.args)):
                return None
            return Hit(h.tool, h.args, "family", f, h.uses)
        if self.templates:
            m = _SONG.match(p)
            if m:
                q = squash(m.group("q"))
                h = self.songs.get(q)
                if h is not None:
                    aid = _action_id(h.tool, h.args)
                    if self.blocks(ep, aid) or self.blocks(ef, aid):
                        return None
                    return Hit(h.tool, h.args, "song", q, h.uses)
        return None

    def _near(self, p: str, ep: _Entry | None, ef: _Entry | None) -> Hit | None:
        """A qualifying phrase whose words sound like these, word by word, with the same
        first word and as many words ("open whisper flow" -> "open wispr flow"). Only one
        action may come out; the action must be named by these words; these words' own
        history may not stand against it (undone last time, another action), and their
        undone share is counted together with the phrase's."""
        fw = family_words(p)
        if len(fw) < 2:
            return None
        found: dict[str, tuple[str, Hit]] = {}
        for key, sw in self._shapes.get((fw[0], len(fw)), ()):
            if all(a == b or (len(a) >= 3 and len(b) >= 3 and not soundalike.differs(a, b) and
                              soundalike.score(a, b) >= SOUND_NEAR)
                   for a, b in zip(fw[1:], sw[1:])):
                h = self.phrases[key]
                found.setdefault(_action_id(h.tool, h.args), (key, h))
        if len(found) != 1:
            return None
        (aid, (key, h)), = found.items()
        if h.tool not in NO_ARGS and not grounded(h.tool, h.args, [p]):
            return None
        target = self.raw_phrases[key].acts.get(aid, [0, 0, 0])
        for own in (ep, ef):
            if own is None:
                continue
            if own.last == "wrong":
                return None
            if any(o != aid and c + u > 0 for o, (c, _w, u) in own.acts.items()):
                return None
            c = own.acts.get(aid, [0, 0, 0])
            clean, wrong = c[0] + target[0], c[1] + target[1]
            if wrong > self.max_wrong * (clean + wrong):
                return None
        return Hit(h.tool, h.args, "soundalike", key, h.uses)

    def _open(self, p: str) -> Hit | None:
        """"open <an app he has opened cleanly OPEN_MIN times, in any words>"."""
        m = _OPEN.match(p)
        if not m:
            return None
        # "open music" / "open song" don't name an app (review 2026-11-22: they became
        # Spotify); the mishearings of a name ("cloud" -> Claude) still do.
        if squash(m.group("app")) in _OPEN_NOT_NAMES:
            return None
        name = _app_in(m.group("app"), self.opens)
        if not name:
            return None
        return Hit("open_app", {"name": name}, "open", squash(m.group("app")), 0)

    def _template(self, p: str) -> Hit | None:
        m = _MONITOR_TAIL.match(p)
        if m:
            n = _monitor(m)
            base = self._base(m.group("base")) or self._open(m.group("base"))
            if base is not None and base.tool in MONITOR_TOOLS and n and \
                    1 <= n <= self.max_monitor:
                return Hit(base.tool, dict(base.args, monitor=n), base.via + "+monitor",
                           base.key, base.uses)
        m = _WINDOW_MOVE.match(p)
        if m:
            n = _monitor(m)
            app = _app_in(m.group("app"), self.apps)
            if app and n and 1 <= n <= self.max_monitor:
                return Hit("window", {"action": "move", "app": app, "monitor": n}, "window",
                           squash(m.group("app")), 0)
        m = _SPEAKER.match(p)
        if m:
            dev = self.devices.get(squash(m.group("dev")))
            if dev:
                return Hit("audio_output", {"device": dev}, "speaker", squash(m.group("dev")),
                           0)
        return self._open(p)

    def lookup(self, p: str) -> Hit | None:
        """The habit for these normalized words, or None. Never for one word ("Netflix",
        "Spotify": a TV line or an ad says those too, rule 27); the fast lane has its own
        checks for "pause" / "next"."""
        if not p or len(p) > 80 or len(p.split()) < 2:
            return None
        k, f = squash(p), family(p)
        ep, ef = self.raw_phrases.get(k), self.raw_families.get(f)
        if k in self.phrases or f in self.families:
            hit = self._base(p)
            return hit if hit is not None and valid(hit.tool, hit.args) else None
        if ep is not None and ep.last == "wrong":
            return None
        hit = self._base(p)
        if hit is None and self.soundalike:
            hit = self._near(p, ep, ef)
        if hit is not None or not self.templates:
            return hit if hit is not None and valid(hit.tool, hit.args) else None
        hit = self._template(p)
        if hit is None or not valid(hit.tool, hit.args):
            return None
        aid = _action_id(hit.tool, hit.args)
        if self.blocks(ep, aid) or self.blocks(ef, aid):
            return None
        return hit


# ---- deciding ----------------------------------------------------------------------------

_CFG: dict = dict(DEFAULTS)
_ON = False
_TABLE: Table | None = None
_PATH: Path = FILE
_MTIME: float | None = None
_NEXT_LOOK = 0.0
_lock = threading.Lock()
# The last decision, for the command log: {"hit", "ms", "via", "key", "uses", "why"}.
LAST: dict = {}


def enable(cfg: dict | None = None, path: Path | None = None) -> None:
    """Turn the lane on (app._startup; tests pass a temp file). cfg: [habits]."""
    global _CFG, _ON, _PATH, _MTIME
    _CFG = {**DEFAULTS, **(cfg or {})}
    _PATH = Path(path) if path else FILE
    _MTIME = None
    _ON = bool(_CFG.get("enabled", True))
    if _ON:
        load()


def disable() -> None:
    global _ON
    _ON = False


def enabled() -> bool:
    return _ON


def table() -> Table | None:
    return _TABLE


def load() -> bool:
    """Read data/habits.json (a missing or broken file: an empty table)."""
    global _TABLE, _MTIME
    with _lock:
        try:
            st = os.stat(_PATH)
        except OSError:
            _TABLE, _MTIME = Table({}, _CFG), None
            return False
        try:
            data = json.loads(Path(_PATH).read_text(encoding="utf-8"))
        except (OSError, ValueError):
            log.warning("habits: %s is unreadable; no habits until the next build", _PATH)
            data = {}
        _TABLE, _MTIME = Table(data, _CFG), st.st_mtime
        return True


def _maybe_reload() -> None:
    global _NEXT_LOOK
    now = time.monotonic()
    if now < _NEXT_LOOK:
        return
    _NEXT_LOOK = now + float(_CFG.get("reload_check_s", 5.0))
    try:
        m = os.stat(_PATH).st_mtime
    except OSError:
        m = None
    if m != _MTIME:
        load()


def _other_request(hit: Hit, other: str) -> bool:
    """The other hearing makes a different player request ("Play Netflix." / "Pause
    Netflix.", "Play the next one")."""
    try:
        from .fastlane import parse
        req = parse(other)
    except Exception:
        return False
    if req is None:
        return False
    return hit.tool != "media" or req.lane != hit.args.get("action")


def _hears_same(known: str, hit: Hit, other_raw: str, other: str) -> bool:
    """Is `other` a hearing of the same request as `known` (whose habit is `hit`)? A
    hearing with several more words may ask for more ("Open Spotify and play X")."""
    if len(other.split()) > len(known.split()) + 2 or soundalike.differs(known, other):
        return False
    vk, vo = verb(known), verb(other)
    if vk and vo:
        return vk == vo and not _other_request(hit, other_raw)
    return _close(known, other) and not _other_request(hit, other_raw)


def _context_ok(hit: Hit, state) -> bool:
    """A pause / next / previous of an app needs that app playing (VLC: its window, it
    isn't in Windows' list): else Claude decides ("next song" while only YouTube plays)."""
    if state is None or hit.tool != "media" or hit.args.get("action") == "play":
        return True
    if not getattr(state, "sessions_ok", True):
        return True
    want = _PLAYER_OF.get(str(hit.args.get("app") or "").lower().strip())
    if want == "vlc":
        return bool(getattr(state, "player_open", False))
    try:
        playing = state.playing()
    except Exception:
        return True
    # A video in a background tab may be "browser" (its site unknown): tools._media
    # finds the right one.
    ok = {want, "browser"} if want in ("netflix", "youtube", "prime", "hotstar") else {want}
    if any(getattr(s, "site", None) in ok for s in playing):
        return True
    # Windows' media list lags Netflix in Brave (2026-11-21 20:43: "pause Netflix" while it
    # played, none listed): its tab making sound counts (fastlane.State.site_playing).
    site_playing = getattr(state, "site_playing", None)
    try:
        return bool(site_playing and want and site_playing(want))
    except Exception:
        return False


def decide_with(tab: Table | None, text: str, alt: str | None = None,
                state=None) -> tuple[Hit | None, str]:
    """(hit, why not) from a table: the words, both hearings, the safety words, the
    situation."""
    if tab is None or not len(tab):
        return None, "no habits yet"
    pa = phrase(text)
    if not pa:
        return None, "no words"
    pb = phrase(alt) if alt and str(alt).strip() else ""
    ha = tab.lookup(pa)
    hb = tab.lookup(pb) if pb and squash(pb) != squash(pa) else None
    if ha is not None and hb is not None:
        if _action_id(ha.tool, ha.args) != _action_id(hb.tool, hb.args):
            return None, "the hearings ask for different things"
    elif ha is not None:
        if pb and squash(pb) != squash(pa) and not _hears_same(pa, ha, str(alt), pb):
            return None, "the second hearing says something else"
    elif hb is not None:
        # The second hearing is the habit, the first a mishearing of it ("Opens partify."
        # / "Open Spotify.").
        if not _hears_same(pb, hb, text, pa):
            return None, "the first hearing says something else"
        ha = hb
    else:
        return None, "no habit"
    if not safe_words(text) or (alt and not safe_words(alt)):
        return None, "safety-tier words"
    if ha.tool == "second_brain_control" and not _sb_asks(ha.args, [text, alt]):
        return None, "Second Brain's own forms don't read it"
    if not _asks(text, alt, ha):
        return None, "the words don't ask for it"
    if not _context_ok(ha, state):
        return None, "that app isn't playing"
    return ha, ""


def _asks(text: str, alt: str | None, hit: Hit) -> bool:
    """Rule 27 with the brain's own checks: the words read as a request to Jarvis, not to
    someone else, and they ask for this kind of action (brain.has_evidence, both
    hearings). Can't tell: no."""
    try:
        from .brain import asks_jarvis, has_evidence, talks_to_others
        said = " ".join(x for x in (text, alt or "") if x)
        return asks_jarvis(text) and not talks_to_others(text) and \
            has_evidence(hit.tool, said, None, hit.args)
    except Exception:
        log.debug("habits: couldn't check the request words", exc_info=True)
        return False


# Words whose habit he just undid or corrected -> when. The table is rebuilt from the log only
# every rebuild_s (10 min); until then these words go to Claude (25 Dec 2026).
_HELD: dict[str, float] = {}
_PREV: dict = {}


def saw(entry: dict) -> None:
    """app._log_command, and Telegram's lines through selflearn: does this command undo or
    correct the one before it? Telegram and the PC apart: "not that one" typed on his phone
    is not about what he last said at the PC."""
    from . import selflearn
    if not _ON or not entry.get("heard") and entry.get("source") != "wake":
        return
    where = "telegram" if entry.get("source") == "telegram" else "pc"
    t, prev = _ts(entry.get("t")), _PREV.get(where)
    if prev is not None:
        why = selflearn._contradicts(prev, entry, t - _ts(prev.get("t")))
        if why:
            for h in (prev.get("heard"), prev.get("heard_2")):
                k = squash(phrase(h)) if h else ""
                e = _TABLE.raw_phrases.get(k) if _TABLE else None
                acts = list(e.acts.values()) if e else []
                if k and not (len(acts) == 1 and _TABLE.proven_uses and e.last != "wrong" and
                              acts[0][0] >= _TABLE.proven_uses):      # as Table.proven: once is a mood
                    _HELD[k] = t
            log.info("habits: %r goes to Claude until the next build (%s)", prev.get("heard"), why)
    if selflearn.worked(entry):
        _PREV[where] = dict(entry)
    elif entry.get("source") != "wake" and (entry.get("tool") != "ignore" or
                                            confirm.corrects(entry.get("heard", ""))):
        _PREV.pop(where, None)


def decide(text: str, alt: str | None = None, state=None, *, answering: bool = False,
           unsure: bool = False, waiting: bool = False, source: str = "voice") \
        -> tuple[str, dict] | None:
    """(tool, args) for one of his habits, else None (the next lane decides). state:
    jarvis.fastlane's snapshot (None: unknown). Never for an answer to Jarvis's question,
    after an unsure wake or while a feature module waits for his answer."""
    t0 = time.perf_counter()
    hit, why = None, ""
    if not _ON:
        why = "off"
    elif not text or not str(text).strip():
        why = "no words"
    elif answering:
        why = "an answer to Jarvis's question"
    elif unsure:
        why = "an unsure wake"
    elif waiting:
        why = "a feature module waits for an answer"
    else:
        try:
            _maybe_reload()
            if any(h and squash(phrase(h)) in _HELD for h in (text, alt)):
                why = "he corrected it just now"
            else:
                hit, why = decide_with(_TABLE, text, alt, state)
        except Exception:
            log.exception("habits: deciding %r failed", text)
            hit, why = None, "error"
    ms = round((time.perf_counter() - t0) * 1000, 3)
    LAST.clear()
    LAST.update(hit=list(hit.pair()) if hit else None, ms=ms, why=why or None,
                via=hit.via if hit else None, key=hit.key if hit else None,
                uses=hit.uses if hit else None)
    if hit is not None:
        log.info("habits: %r -> %s %s (%s %s, %d uses, %s; %.3f ms)", text, hit.tool,
                 hit.args, hit.via, hit.key, hit.uses, source, ms)
    return hit.pair() if hit else None


# ---- keeping it fresh --------------------------------------------------------------------

_thread: threading.Thread | None = None
_stop = threading.Event()


def _lower_priority() -> None:
    """The builder's thread runs below everything else (THREAD_PRIORITY_LOWEST)."""
    try:
        k32 = ctypes.windll.kernel32
        k32.SetThreadPriority(k32.GetCurrentThread(), -2)
    except Exception:
        pass


_TG_SEEN = {"offset": 0, "count": 0}       # jarvis.log read so far, Telegram commands seen


def _telegram_lines(path: Path) -> int:
    """Telegram commands logged so far: only the new part of jarvis.log is read (it grows
    with every log line, so its size alone would rebuild every rebuild_s for nothing;
    2026-11-21 14:22-14:52, four rebuilds with no new command). A rotated log starts
    over."""
    try:
        size = os.stat(path).st_size
        if size < _TG_SEEN["offset"]:
            _TG_SEEN["offset"] = 0
        with open(path, "rb") as f:
            f.seek(_TG_SEEN["offset"])
            chunk = f.read()
        cut = chunk.rfind(b"\n") + 1          # whole lines only
        _TG_SEEN["count"] += chunk[:cut].count(b" INFO telegram '")
        _TG_SEEN["offset"] += cut
    except OSError:
        pass
    return _TG_SEEN["count"]


def _signature(data_dir: Path) -> tuple:
    """What feeds the build: the number of commands and labels (lines), not the files'
    times or sizes: the learning loop rewrites command_log.jsonl in place every few
    minutes (2026-11-21 14:56-20:26: 34 rebuilds with no new command)."""
    out = []
    for name in ("command_log.jsonl", "confirmed.jsonl"):
        try:
            with open(Path(data_dir) / name, "rb") as f:
                out.append((name, sum(chunk.count(b"\n") for chunk in
                                      iter(lambda: f.read(1 << 20), b""))))
        except OSError:
            out.append((name, None))
    out.append(("telegram", _telegram_lines(Path(data_dir) / "jarvis.log")))
    return tuple(out)


def rebuild(data_dir: Path | None = None, path: Path | None = None,
            write_file: bool = True) -> dict:
    """Build the table from the logs, write it, load it (a dry run: only load it)."""
    global _TABLE
    began = int(clock())                 # the log's times are whole seconds
    data = build_from(data_dir or DATA_DIR, cfg=_CFG)
    if write_file:
        write(data, Path(path) if path else _PATH)
        if _ON:
            load()
    else:
        _TABLE = Table(data, _CFG)
    for k in [k for k, t in list(_HELD.items()) if t < began]:
        _HELD.pop(k, None)               # this build has read that correction
    tab = Table(data, _CFG)
    log.info("habits: built from %d commands and %d Telegram lines in %.0f ms: %d phrases, "
             "%d families, %d songs qualify", data["counts"]["commands"],
             data["counts"]["telegram"], data.get("build_ms", 0), len(tab.phrases),
             len(tab.families), len(tab.songs))
    return data


def start(busy=None, data_dir: Path | None = None, write_file: bool = True) -> None:
    """Build now (after start_delay_s), then again when new commands came in, at most
    every rebuild_s, never while a command is in progress (busy()). Its own low-priority
    daemon thread; stop() ends it."""
    global _thread
    if _thread is not None and _thread.is_alive():
        return
    _stop.clear()
    data_dir = Path(data_dir or DATA_DIR)

    def loop() -> None:
        _lower_priority()
        if _stop.wait(float(_CFG.get("start_delay_s", 5.0))):
            return
        last_sig, last_build = None, 0.0
        while not _stop.is_set():
            sig = _signature(data_dir)
            due = last_sig is None or (sig != last_sig and time.monotonic() - last_build >=
                                       float(_CFG.get("rebuild_s", 600.0)))
            if due and not (busy is not None and _safe_call(busy)):
                try:
                    rebuild(data_dir, write_file=write_file)
                except Exception:
                    log.exception("habits: the build failed")
                last_sig, last_build = sig, time.monotonic()
            if _stop.wait(float(_CFG.get("check_s", 60.0))):
                return

    _thread = threading.Thread(target=loop, daemon=True, name="habits")
    _thread.start()


def _safe_call(fn) -> bool:
    try:
        return bool(fn())
    except Exception:
        return False


def stop() -> None:
    global _thread
    _stop.set()
    t = _thread
    _thread = None
    if t is not None and t.is_alive() and t is not threading.current_thread():
        t.join(timeout=2.0)


# ---- the offline replay (scripts/build_habits.py --replay) -------------------------------

_SITE_WORDS = (("netflix", "netflix"), ("youtube", "youtube"), ("spotify", "spotify"),
               ("prime video", "prime"), ("hotstar", "hotstar"), ("vlc", "vlc"),
               ("video player", "vlc"))
_FRONT_EXE = (("brave", "brave.exe"), ("vlc", "vlc.exe"), ("video player", "vlc.exe"),
              ("spotify", "spotify.exe"), ("claude", "claude.exe"),
              ("file explorer", "explorer.exe"))


def state_from_context(ctx: str | None):
    """An approximate jarvis.fastlane.State from a logged "Right now" line (replays only:
    what played, what was paused, the app in front)."""
    if not ctx:
        return None
    from .fastlane import Item, State

    def section(label: str) -> list[str]:
        m = re.search(label + r": (.*?)(?:\. (?:Paused|Playing|Spotify is|In front|YouTube "
                      r"videos|No YouTube|Screens)|\.?$)", ctx)
        return [x.strip() for x in m.group(1).split(";")] if m else []

    def site(item: str) -> str:
        low = item.lower()
        for w, s in _SITE_WORDS:
            if low.startswith(w) or f"{w} in brave" in low:
                return s
        return "browser" if "brave" in low else "other"

    items = [Item(x.split(" ")[0], "Playing", x, site(x)) for x in section("Playing")]
    items += [Item(x.split(" ")[0], "Paused", x, site(x)) for x in section("Paused")]
    exe, title = "", ""
    m = re.search(r"In front: ([^.]*)", ctx)
    if m:
        front = m.group(1)
        low = front.lower()
        exe = next((e for w, e in _FRONT_EXE if low.startswith(w)), "other.exe")
        title = front.split(", ", 1)[1] if ", " in front else front
        if exe == "brave.exe" and "(youtube)" in low:
            title += " - YouTube"
    player = exe == "vlc.exe" or "vlc media player" in ctx.lower()
    return State(tuple(items), exe, title, "", player, True, 0.0)


def replay(rows: list[dict], tg: list[dict] = (), log_lines=(), labels: dict | None = None,
           cfg: dict | None = None, prequential: bool = True) -> dict:
    """Every command of the history through the lane, as the app would ask it: only
    commands the earlier lanes left to the model (not fixed phrases, not the fast lane,
    not a bare "Hey Jarvis"), never for an answer. prequential: each command with the
    table built only from commands whose retry window was over by then (what Jarvis would
    have known); else the table from everything (in sample). A disagreement is a habit
    that isn't what was carried out (jarvis.confirm.same_action)."""
    cfg = {**DEFAULTS, **(cfg or {})}
    end = max([_ts(r.get("t")) for r in list(rows) + list(tg)] or [clock()]) + 3600
    uses, _ = judge(rows, tg, log_lines, labels, end, 3650.0)
    uses.sort(key=lambda u: u.t)
    full = Table(aggregate(uses), cfg)
    status_of = {(u.when, u.say, u.channel): u.status for u in uses}
    allr = sorted([dict(r, _ch="voice") for r in rows] + [dict(r, _ch="telegram") for r in tg],
                  key=lambda r: _ts(r.get("t")))
    out = {"rows": 0, "asked": 0, "decided": 0, "agree": 0, "disagree": 0,
           "by_status": Counter(), "by_via": Counter(), "by_tool": Counter(),
           "disagreements": [], "decided_rows": [], "skipped": Counter()}
    for row in allr:
        out["rows"] += 1
        tool = row.get("tool")
        if not tool or not row.get("heard") or row.get("source") in ("wake", "owner"):
            out["skipped"]["not a command"] += 1
            continue
        if row.get("source") in ("rule", "fast"):
            out["skipped"]["decided by an earlier lane"] += 1
            continue
        if row.get("answering"):
            out["skipped"]["an answer to a question"] += 1
            continue
        out["asked"] += 1
        t = _ts(row.get("t"))
        if prequential:
            known = [u for u in uses if u.t + confirm.RETRY_S <= t]
            tab = Table(aggregate(known), cfg)
        else:
            tab = full
        alt = row.get("heard_2") if row["_ch"] == "voice" else None
        hit, _why = decide_with(tab, row["heard"], alt, state_from_context(row.get("context")))
        if hit is None:
            continue
        out["decided"] += 1
        out["by_via"][hit.via] += 1
        out["by_tool"][hit.tool] += 1
        st = status_of.get((str(row.get("t")), phrase(row["heard"]), row["_ch"]), "excluded")
        out["by_status"][st] += 1
        actual = (str(tool), row.get("args") if isinstance(row.get("args"), dict) else {})
        same = confirm.same_action(hit.tool, hit.args, *actual)
        item = {"t": row.get("t"), "heard": row["heard"], "heard_2": alt, "channel": row["_ch"],
                "habit": [hit.tool, hit.args], "via": hit.via, "actual": list(actual),
                "actual_status": st, "outcome": str(row.get("outcome", ""))[:60]}
        out["decided_rows"].append(item)
        if same:
            out["agree"] += 1
        else:
            out["disagree"] += 1
            out["disagreements"].append(item)
    out["by_status"] = dict(out["by_status"])
    out["by_via"] = dict(out["by_via"])
    out["by_tool"] = dict(out["by_tool"])
    out["skipped"] = dict(out["skipped"])
    out["qualifying"] = {"phrases": len(full.phrases), "families": len(full.families),
                         "songs": len(full.songs), "apps": sorted(full.apps.values()),
                         "devices": sorted(full.devices.values()),
                         "opens": sorted(full.opens.values())}
    return out
