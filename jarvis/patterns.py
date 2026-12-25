"""What he usually does, learnt from his own command log (design note: "can we
build some sort of context or memory so it understand from the type of stuff i do, what
i would typically want, some sort of memory for continous commands? save it on my pc
somewhere").

From data/command_log.jsonl (commands that were carried out, never typed text, never
Jarvis's own questions), built locally in a few ms, no model:

- screens    where he puts each app ("Spotify on screen 3", 5 of 6 times)
- after      what he does next, within 3 min of an action ("after projector + speaker
             on: play Netflix", 3 of 4 times)
- by time    what he does at this time of day (morning / afternoon / evening / night)
- favourites what he plays most per app (Spotify: Liked Songs ...; Netflix: ...)

Saved on his PC: data/patterns.json (for Jarvis) and data/patterns.md (to read).
Used two ways: a short "What he usually does" block in Claude's context with every
command (a hint; his words always win), so "play something", "put it on my usual
screen", "the next thing" make sense; and "play my usual" decided locally (the play he
does most at this time of day, at least USUAL_MIN times).
"""
from __future__ import annotations

import json
import logging
import re
import threading
import time
from collections import Counter, defaultdict
from datetime import datetime
from pathlib import Path

from . import titlemask, whichbrowser

log = logging.getLogger(__name__)

ROOT = Path(__file__).resolve().parent.parent
LOG = ROOT / "data" / "command_log.jsonl"
FILE = ROOT / "data" / "patterns.json"
REPORT = ROOT / "data" / "patterns.md"

AFTER_S = 180            # "what he does next": within this many seconds
MIN_COUNT = 2            # a pattern needs at least this many times
MIN_SHARE = 0.5          # ... and this share of the cases
USUAL_MIN = 3            # "play my usual": that play at least this often at this time
REBUILD_S = 600          # rebuilt at most this often when new commands came in
MAX_LINES = 8            # Claude's block stays short

# Not habits: talk, Jarvis's own questions, confirmations, private text.
_SKIP = {"ignore", "answer", "ask", "confirmed", "answer_to_module", "answer_cancel",
         "type_text", "remember", "forget_rule", "dictate", "screen_task", "add_task",
         "set_default", "spend", "credit", "theme", "jarvis_shutdown", "steps",
         "commands_page", "what_can_i_say", "brief", "recall", "memory_about"}

_ON = False
_lock = threading.Lock()
_data: dict = {}
_built_at = 0.0
_sig = None


def enable(on: bool = True) -> None:
    """Jarvis's start (app._startup) turns it on; tests use build() / summary_lines()."""
    global _ON
    _ON = bool(on)
    if _ON:
        threading.Thread(target=refresh, kwargs={"force": True}, daemon=True,
                         name="patterns").start()


def enabled() -> bool:
    return _ON


# ---- labels ---------------------------------------------------------------------------

_APP_NAMES = {"netflix": "Netflix", "spotify": "Spotify", "youtube": "YouTube",
              "prime": "Prime Video", "prime video": "Prime Video", "hotstar": "JioHotstar",
              "vlc": "VLC", "video player": "VLC", "brave": "Brave"}
_SCENES = {"popcorn": "projector + speaker", "projector": "projector", "speaker": "speaker"}


def _app(name: str) -> str:
    n = str(name or "").strip()
    if whichbrowser.key(n) == "brave":
        return whichbrowser.name()
    return _APP_NAMES.get(n.lower(), n[:1].upper() + n[1:] if n else "")


def label(tool: str, args: dict | None) -> str | None:
    """A short, stable name for an action ("play Liked Songs on Spotify"), or None for
    what isn't a habit."""
    a = args or {}
    if not tool or tool in _SKIP:
        return None
    if tool == "spotify_play":
        from .brain import liked_songs          # "light songs" is his Liked Songs
        from .playlists import spell
        q = spell(str(liked_songs(a).get("query") or "").strip())
        return f"play {q.title() if q.lower() == 'liked songs' else q} on Spotify" if q else None
    if tool == "spotify_resume":
        return "play Spotify"
    if tool == "netflix_open":
        t = str(a.get("title") or "").strip()
        return f"play {t} on Netflix" if t else "open Netflix"
    if tool == "streaming":
        site = _app(a.get("site"))
        t = str(a.get("title") or "").strip()
        return f"play {t} on {site}" if t and a.get("op") in ("play", "play_title") else \
            f"{a.get('op', 'play')} {site}"
    if tool == "media":
        act = str(a.get("action") or "")
        app = _app(a.get("app") or "")
        if act in ("play", "pause", "next", "previous"):
            return f"{act} {app}".strip()
        return None
    if tool == "open_app":
        return f"open {_app(a.get('name'))}" if a.get("name") else None
    if tool == "whatsapp_open":
        return "open WhatsApp"
    if tool == "phone_scene":
        return f"{_SCENES.get(a.get('scene'), a.get('scene'))} {str(a.get('state', 'On')).lower()}"
    if tool == "window" and a.get("action") == "move" and a.get("monitor"):
        return f"move {_app(a.get('app')) or 'the window'} to screen {a['monitor']}"
    if tool == "app_control" and a.get("action") in ("full_screen", "exit_full_screen"):
        return f"{a['action'].replace('_', ' ')} {_app(a.get('app'))}".strip()
    if tool == "volume":
        return "set the volume" if a.get("direction") == "set" else f"volume {a.get('direction')}"
    if tool in ("youtube_play", "video", "youtube_search", "youtube_open", "pick_video"):
        return "YouTube"
    if tool == "web_search":
        return "search the web"
    if tool == "open_place":
        return "play from the drives" if a.get("kind") != "folder" else "open a folder"
    return _OTHER.get(tool)


_OTHER = {"email_draft": "draft an email", "audio_output": "switch the sound output",
          "pick_song": "pick a song from the list", "next_episode": "next episode",
          "playlist_song": "a song from one of his Spotify lists",
          "whatsapp_send": "message on WhatsApp", "timer": "set a timer",
          "routine": "run a routine", "appletv": "Apple TV"}
# Reactions, not plans: never "what he does next" ("pause after play").
_REACTIVE = re.compile(r"^(?:pause|next|previous|set the volume|volume|exit full screen)\b")


def _target_app(tool: str, a: dict) -> str | None:
    """The app an action with a screen number puts there."""
    if tool == "window":
        return _app(a.get("app")) or None
    if tool == "open_app":
        return _app(a.get("name")) or None
    if tool in ("spotify_play", "spotify_resume"):
        return "Spotify"
    if tool == "netflix_open":
        return "Netflix"
    if tool == "media":
        return _app(a.get("app")) or None
    return None


def band(hour: int) -> str:
    return ("morning" if 5 <= hour < 12 else "afternoon" if hour < 17 else
            "evening" if hour < 22 else "night") if hour >= 5 else "night"


# ---- building -------------------------------------------------------------------------

def _rows(path: Path = LOG) -> list[dict]:
    out = []
    try:
        with open(path, encoding="utf-8") as f:
            for line in f:
                try:
                    r = json.loads(line)
                except ValueError:
                    continue
                if isinstance(r, dict) and not titlemask.hid(r):
                    out.append(r)
    except FileNotFoundError:
        pass
    return out


def _done(r: dict) -> bool:
    return str(r.get("outcome") or "").startswith("done") and r.get("source") != "wake"


def _regretted(r: dict, later: list[dict]) -> bool:
    """It ran but isn't what he wanted (25 Dec 2026: "play my usual" counted these too): it
    reported a problem, or his next command undid or corrected it (selflearn's rules)."""
    from . import confirm, selflearn
    if confirm._PROBLEM.search(str(r.get("outcome") or "")):
        return True
    for n in later:
        gap = selflearn._ts(n) - selflearn._ts(r)
        if gap >= confirm.RETRY_S:
            break
        if selflearn._contradicts(r, n, gap):
            return True
        if selflearn._command(n) and n.get("tool") != "ignore":
            break
    return False


def _steps(r: dict) -> list[tuple[str, dict]]:
    if r.get("tool") == "steps":
        return [(s.get("tool"), dict(s.get("args") or {})) for s in
                (r.get("args") or {}).get("steps") or [] if isinstance(s, dict)]
    return [(r.get("tool"), dict(r.get("args") or {}))]


def build(rows: list[dict]) -> dict:
    screens: dict[str, Counter] = defaultdict(Counter)
    after: dict[str, Counter] = defaultdict(Counter)
    after_n: Counter = Counter()
    by_time: dict[str, Counter] = defaultdict(Counter)
    plays: dict[str, Counter] = defaultdict(Counter)
    play_args: dict[str, dict] = {}
    prev = None                  # (time, label) of the last action carried out
    for i, r in enumerate(rows):
        if not _done(r) or _regretted(r, rows[i + 1:i + 6]):
            continue
        try:
            t = datetime.strptime(r["t"], "%Y-%m-%d %H:%M:%S")
        except (KeyError, ValueError):
            continue
        labels = []
        for tool, a in _steps(r):
            lab = label(tool, a)
            if lab is None:
                continue
            labels.append(lab)
            if a.get("monitor"):
                app = _target_app(tool, a)
                if app:
                    screens[app][int(a["monitor"])] += 1
            by_time[band(t.hour)][lab] += 1
            if lab.startswith("play ") and tool in ("spotify_play", "netflix_open",
                                                     "streaming", "spotify_resume", "media"):
                app = _target_app(tool, a) or (_app(a.get("site")) if tool == "streaming"
                                               else "")
                if app:
                    plays[app][lab] += 1
                    play_args[lab] = {"tool": tool, "args": {k: v for k, v in a.items()
                                                             if k != "monitor"}}
        if not labels:
            continue
        if prev is not None and (t - prev[0]).total_seconds() <= AFTER_S \
                and labels[0] != prev[1]:
            after[prev[1]][labels[0]] += 1
        if prev is not None:
            after_n[prev[1]] += 1
        prev = (t, labels[-1])
    return {
        "built": time.strftime("%Y-%m-%d %H:%M"),
        "screens": {k: dict(v) for k, v in screens.items()},
        "after": {k: dict(v) for k, v in after.items()},
        "after_n": dict(after_n),
        "by_time": {k: dict(v) for k, v in by_time.items()},
        "plays": {k: dict(v) for k, v in plays.items()},
        "play_args": play_args,
    }


def refresh(force: bool = False, path: Path = LOG) -> dict:
    """Rebuild from the command log when it changed (at most every REBUILD_S), save
    data/patterns.json and data/patterns.md. Returns the table."""
    global _data, _built_at, _sig
    try:
        st = path.stat()
        sig = (st.st_size, st.st_mtime)
    except OSError:
        sig = None
    with _lock:
        fresh = time.monotonic() - _built_at < REBUILD_S
        if not force and (sig == _sig or fresh) and _data:
            return _data
    t0 = time.perf_counter()
    data = build(_rows(path))
    with _lock:
        _data, _built_at, _sig = data, time.monotonic(), sig
    try:
        FILE.write_text(json.dumps(data, indent=1, ensure_ascii=False), encoding="utf-8")
        REPORT.write_text(report(data), encoding="utf-8")
    except OSError:
        log.info("patterns: couldn't save %s", FILE, exc_info=True)
    log.info("patterns: built in %.0f ms (%d apps with a usual screen, %d follow-ups)",
             (time.perf_counter() - t0) * 1000, len(usual_screens(data)),
             sum(1 for _ in _follow_ups(data)))
    return data


def table() -> dict:
    return _data


# ---- reading it -----------------------------------------------------------------------

def _top(counter: dict) -> tuple[str | None, int, int]:
    if not counter:
        return None, 0, 0
    key, n = max(counter.items(), key=lambda kv: kv[1])
    return key, n, sum(counter.values())


def usual_screens(data: dict) -> dict[str, tuple[int, int, int]]:
    out = {}
    for app, c in (data.get("screens") or {}).items():
        key, n, total = _top(c)
        if key is not None and n >= MIN_COUNT and n / total >= MIN_SHARE:
            out[app] = (int(key), n, total)
    return out


def _follow_ups(data: dict):
    for first, c in (data.get("after") or {}).items():
        c = {k: v for k, v in c.items() if not _REACTIVE.match(k)}
        key, n, _ = _top(c)
        total = (data.get("after_n") or {}).get(first) or sum(c.values())
        if key and n >= MIN_COUNT and n / max(1, total) >= 0.4:
            yield first, key, n, total


def next_after(data: dict, last: str | None):
    for first, key, n, total in _follow_ups(data):
        if first == last:
            return key, n, total
    return None


def summary_lines(data: dict | None = None, last: str | None = None,
                  now: datetime | None = None) -> list[str]:
    """The block for Claude: short, only what repeats."""
    data = data if data is not None else _data
    if not data:
        return []
    now = now or datetime.now()
    lines = []
    sc = usual_screens(data)
    if sc:
        lines.append("- Usual screens: " + "; ".join(
            f"{app} on screen {s} ({n} of {t})" for app, (s, n, t) in
            sorted(sc.items(), key=lambda kv: -kv[1][1])[:5]))
    nxt = next_after(data, last)
    if nxt:
        lines.append(f"- After \"{last}\" he usually does next: {nxt[0]} ({nxt[1]} of "
                     f"{nxt[2]} times)")
    b = band(now.hour)
    tb = Counter((data.get("by_time") or {}).get(b) or {})
    common = [f"{k} ({n}x)" for k, n in tb.most_common(4) if n >= MIN_COUNT]
    if common:
        lines.append(f"- Usual at this time of day ({b}): " + ", ".join(common))
    favs = []
    for app, c in sorted((data.get("plays") or {}).items(),
                         key=lambda kv: -sum(kv[1].values()))[:3]:
        top = [k.removeprefix("play ").removesuffix(f" on {app}") for k, n in
               Counter(c).most_common(6) if n >= MIN_COUNT and k != f"play {app}"][:3]
        if top:
            favs.append(f"{app}: {', '.join(top)}")
    if favs:
        lines.append("- Most played: " + "; ".join(favs))
    if not lines:
        return []
    head = ("What he usually does (learnt from his own history; a hint for vague or "
            "follow-up requests, his words always win):")
    return [head] + lines[:MAX_LINES]


LAST: dict = {"label": None, "at": 0.0}
LAST_FOR_S = 600         # "what he does next" only shortly after the last action


def saw(entry: dict) -> None:
    """app._log_command: the action just carried out, for "what he usually does next"."""
    lab = last_label(entry)
    if lab:
        LAST.update(label=lab, at=time.monotonic())


def prompt_text(last: str | None = None) -> str:
    if not _ON:
        return ""
    try:
        refresh()
        if last is None and LAST["label"] and time.monotonic() - LAST["at"] < LAST_FOR_S:
            last = LAST["label"]
        return "\n".join(summary_lines(_data, last))
    except Exception:
        log.exception("patterns: couldn't make the summary")
        return ""


_USUAL = re.compile(r"^(?:(?:hey |ok )?jarvis\W*)?(?:please )?(?:play|put on|start)(?: me)? "
                    r"(?:my |the )?usual(?: (?:stuff|thing|music|songs|show|one|playlist))?"
                    r"(?: please)?\W*$", re.I)


def usual(text: str, now: datetime | None = None, data: dict | None = None):
    """"Play my usual": the play he does most at this time of day (at least USUAL_MIN
    times), as (tool, args); None when there's no clear one (Claude decides)."""
    if not _USUAL.match((text or "").strip()):
        return None
    data = data if data is not None else _data
    if not data:
        return None
    now = now or datetime.now()
    tb = Counter((data.get("by_time") or {}).get(band(now.hour)) or {})
    plays = [(k, n) for k, n in tb.most_common() if k.startswith("play ") and
             k in (data.get("play_args") or {})]
    if not plays or plays[0][1] < USUAL_MIN or (len(plays) > 1 and plays[1][1] == plays[0][1]):
        return None
    pa = data["play_args"][plays[0][0]]
    return pa["tool"], dict(pa["args"])


def report(data: dict) -> str:
    """data/patterns.md: what Jarvis has learnt about him, to read."""
    out = ["# What Jarvis has learnt about your habits", "",
           f"Built {data.get('built', '')} from data/command_log.jsonl (commands that ran). "
           "Jarvis uses this as a hint; what you say always wins. Delete this file and "
           "data/patterns.json to start over (they are rebuilt from the log).", ""]
    sc = usual_screens(data)
    out.append("## Usual screens")
    out += [f"- {app}: screen {s} ({n} of {t} times)" for app, (s, n, t) in sc.items()] or \
        ["- none yet"]
    out += ["", "## What you usually do next"]
    ups = list(_follow_ups(data))
    out += [f"- after \"{a}\": {b} ({n} of {t})" for a, b, n, t in ups] or ["- none yet"]
    out += ["", "## By time of day"]
    for b in ("morning", "afternoon", "evening", "night"):
        c = Counter((data.get("by_time") or {}).get(b) or {})
        top = [f"{k} ({n}x)" for k, n in c.most_common(6) if n >= MIN_COUNT]
        out.append(f"- {b}: " + (", ".join(top) if top else "nothing regular yet"))
    out += ["", "## Most played"]
    for app, c in (data.get("plays") or {}).items():
        top = [f"{k} ({n}x)" for k, n in Counter(c).most_common(5)]
        out.append(f"- {app}: " + ", ".join(top))
    return "\n".join(out) + "\n"


def last_label(entry: dict) -> str | None:
    """The label of a command row just carried out (app._log_command keeps it)."""
    if not _done(entry):
        return None
    labs = [label(t, a) for t, a in _steps(entry)]
    labs = [x for x in labs if x]
    return labs[-1] if labs else None
