"""Moving decisions from Claude to the local side, one kind of command at a time, only
where his own confirmed commands show the local side gets it right.

Design note: "Once it's established as a correct command for something
certain, you can build that and train the model on it, the local one. Slowly, the
local model keeps getting better ... slowly shift these ones to the local model ...
reduce our dependency on the online model". Rule 19 already wanted the common commands
hard-coded from the log after a few days of real use.

What this module does (it reads data/ and writes only data/confirmed.jsonl and
data/local_routing.json, and only when the app calls refresh(); tests use temp folders):

1. The store. Every command in data/command_log.jsonl gets a label from
   jarvis.confirm (confirmed / wrong / unknown, with the evidence). Confirmed and wrong
   ones go to data/confirmed.jsonl with every hearing (data/voice_log), the audio id, a
   short context, what Claude and the local model each said, and what ran.
2. Memorized commands (step a, no training): the same words confirmed MEMORIZE_AFTER
   times, never contradicted, never with two different actions, in the same situation
   (what plays, what's in front) run straight from the store: no model at all.
3. Local first (step b): per kind of action ("media.pause", "app_control.full_screen"),
   how often the local model said what Claude said. Since 2026-11-18 02:00 the local
   model isn't loaded for every command, so its answers come from replaying logged
   commands through it in a batch (replay(), scripts/replay_local.py), plus the live
   answers in the older log. A kind qualifies for the local model only after
   MIN_COMMANDS commands at MIN_AGREEMENT or better, and goes back when a command it
   decided is marked wrong. Hearing: how often Whisper's words were Scribe's, per kind,
   to stop waiting for the cloud hearing where it never helps.
4. Never: screen tasks, chats, either safety tier, answers and questions, several
   steps, settings; never after an unsure wake (maybe talk) or for an answer to
   Jarvis's question. A memorized action isn't used again for the same words within
   confirm.RETRY_S (a retry goes to Claude; the next refresh labels the first one).

Wired into the app 2026-11-18 (owner 10:25: "do 2,4"): jarvis.app keeps a LocalLane,
refreshes it in the background ~35 s after a command (when Jarvis is idle), asks
lookup() before Claude (command log source "memorized"), answers "how much is local
now" with plan(), and runs jarvis.idlereplay through the backup brain's loader.
5. Training sets (step c) for later fine-tunes: a Whisper manifest (audio + the words,
   only where two hearings agree) and chat examples for the local Qwen (its own prompt
   + the confirmed tool call). See export_whisper / export_qwen.
6. progress_text(): "how much is local now", for a fixed phrase or the script
   scripts/local_progress.py.
"""
from __future__ import annotations

import hashlib
import json
import logging
import os
import re
import threading
import time
from collections import Counter, defaultdict
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path

from . import confirm, soundalike, titlemask, whichbrowser

log = logging.getLogger("jarvis")

DEFAULTS = {
    "enabled": True,          # build the store and the counts (no effect on what runs)
    # Act from the store without a model. The owner OK'd it 2026-11-18 10:25 ("do 2,4"):
    # the app turns it on through config [learn] memorized = true; off here, so scripts
    # and tests only use it when they say so.
    "memorized": False,
    "local_first": False,     # let the local model decide qualified kinds alone
    "memorize_after": 3,      # confirmed this many times ...
    "memorize_max_wrong": 0.0,   # ... and marked wrong at most this share of that (0: never)
    "min_commands": 30,       # local first: commands of that kind with both answers
    "min_agreement": 0.97,    # ... where the local model said what Claude said
    "hearing_min_commands": 30,
    "hearing_min_agreement": 0.95,
    "demote_after_wrong": 1,  # this many local-decided commands marked wrong: back to Claude
    "days": 7,                # the progress line looks back this far
    "refresh_s": 300,
    "replay_min_new": 20,     # new confirmed commands before a replay batch is worth it
    "model": "",              # count replays of this local model file only ("" = any)
    # Replay automatically when he's away (design note: "Automatically when
    # idle"; jarvis.idlereplay): all of these, re-checked while it runs.
    "auto_replay": True,
    "replay_away_s": 600,     # no keyboard / mouse for this long
    "replay_min_new_day": 5,  # ... or this many new confirmed commands after a day
    "replay_day_s": 86400,
    "replay_margin_mb": 1024, # graphics memory left free beyond the model's own
    "replay_check_s": 5.0,    # how often it looks for an idle moment
    "replay_watch_s": 0.5,    # how often it re-checks while the model is loaded
    "replay_max": 300,        # commands per idle period at most
}

# Never decided without Claude (rule 6 tiers, free text, several actions, settings).
# "theme" is a setting; "confirmed" / "local_progress" are the app's own markers and fixed
# phrases, not actions to learn (wired 2026-11-18).
NEVER_LOCAL = {"screen_task", "whatsapp_open", "steps", "answer", "ask", "remember",
               "dictate", "audio_output", "wifi_connect", "credit", "spend", "api_resume",
               "jarvis_shutdown", "web_search", "theme", "confirmed", "local_progress",
               "guardian", "agents", "stocks",  # fixed phrases (jarvis.guardian, 2026-11-19)
               "add_task",            # free text + a write to his account (a design rule)
               # Second Brain (2026-11-19): his free text, its implement (a design rule), and
               # start / stop next to jarvis_shutdown: always Claude's call.
               "start_second_brain", "stop_second_brain", "second_brain_ask",
               "second_brain_do", "second_brain_control",
               "relay_control",                 # Relay (2026-11-28): fixed phrases, never learnt
               "move_windows",                  # jarvis.stage (2026-12-25): the same
               "half_windows",                  # and its two halves of a screen (2026-12-25)
               "save_pdf",                      # jarvis.office (2026-12-25): the Office window in front
               "check_file",                    # jarvis.filecheck (2026-12-25): the same
               "dialog_folder",                 # a Save / Open window's folder (2026-12-25): needs that window
               "move_file",                     # jarvis.filing (2026-12-25): it moves his files
               # a picture of his screen, his selected text: their fixed phrases only (2026-12-25)
               "show_claude", "what_is_this", "rewrite_selected",
               "ask_page",                      # jarvis.askpage (2026-12-25): his question, costs money
               "snippet", "download_watch",     # 2026-12-25: fixed phrases
               "call_mute",                     # jarvis.callmute: a misheard one would open his mic
               "page_watch",                    # jarvis.pagewatch (2026-12-25): the page in front
               "price_alert"}                   # jarvis.pricealert: a misheard level would be wrong
# App controls that are the easier tier (light account actions, brain.ACCOUNT_ACTIONS:
# only after "allowed, allowed") or a raw shortcut: never memorized.
_ACCOUNT = {"like", "unlike", "dislike", "subscribe", "unsubscribe", "follow", "unfollow",
            "save", "watch_later", "add_to_playlist"}
# Their arguments come from the situation (what plays, what's in front, open tabs), so
# a memorized one needs the same situation.
SITUATED = {"media", "app_control", "window", "video", "youtube_play", "pick_video",
            "next_episode", "spotify_resume"}
_POINTS = {"it", "that", "this", "same", "again", "other", "another", "one", "last", "previous"}
_SIG_KINDS = (("netflix", "netflix"), ("youtube", "youtube"), ("spotify", "spotify"),
              ("video player", "video player"), ("vlc", "video player"), ("brave", "brave"))


# ---- the situation ------------------------------------------------------------------------

def _kind(item: str) -> str:
    low = item.lower()
    for word, kind in _SIG_KINDS:
        if word in low:
            return kind
    if not whichbrowser.is_brave() and re.search(rf"\b{re.escape(whichbrowser.name().lower())}\b", low):
        return "brave"
    return "other" if low.strip() else ""


def _section(context: str, label: str) -> list[str]:
    m = re.search(label + r": (.*?)(?:\. (?:Paused|Playing|Spotify is|In front|YouTube videos|"
                  r"No YouTube|Screens)|\.?$)", context or "")
    if not m:
        return []
    return [x.strip() for x in m.group(1).split(";") if x.strip()]


def situation(context: str | None) -> dict:
    """What plays, what's paused and what's in front, from the brain's "Right now" line."""
    ctx = context or ""
    front = ""
    m = re.search(r"In front: ([^,.]*)", ctx)
    if m:
        f = m.group(1)
        front = "youtube" if "YouTube" in f else ("video player" if "video player" in f
                                                  else _kind(f))
        if front == "brave" and re.search(
                rf"In front: {re.escape(whichbrowser.name())}, [^.]*Netflix", ctx):
            front = "netflix"
    return {"front": front,
            "playing": sorted({_kind(x) for x in _section(ctx, "Playing")} - {""}),
            "paused": sorted({_kind(x) for x in _section(ctx, "Paused")} - {""})}


def signature(context: str | None) -> str:
    s = situation(context)
    return f"front={s['front']}|playing={','.join(s['playing'])}|paused={','.join(s['paused'])}"


def action_signature(tool: str, args: dict | None, context: str | None) -> str:
    """Only the part of the situation this action depends on: what plays for a pause,
    what's paused (and plays) for a play, the window in front for app controls."""
    s = situation(context)
    action = (args or {}).get("action")
    if tool == "media" and action in ("pause", "next", "previous", "mute"):
        return f"playing={','.join(s['playing'])}"
    if tool == "media":
        return f"playing={','.join(s['playing'])}|paused={','.join(s['paused'])}"
    if tool in ("app_control", "window", "youtube_play", "video"):
        return f"front={s['front']}"
    return signature(context)


def summary(context: str | None) -> str:
    """A short context for the store: "front youtube; playing youtube; paused spotify"."""
    s = situation(context)
    parts = [f"front {s['front']}" if s["front"] else ""]
    if s["playing"]:
        parts.append("playing " + ", ".join(s["playing"]))
    if s["paused"]:
        parts.append("paused " + ", ".join(s["paused"]))
    return "; ".join(p for p in parts if p)


# ---- reading the logs ----------------------------------------------------------------------

def _read_jsonl(path: Path) -> list[dict]:
    rows = []
    for p in (path.with_name(path.name + ".1"), path):     # the rotated one first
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
        except FileNotFoundError:
            continue
        except OSError:
            log.debug("couldn't read %s", p, exc_info=True)
    return rows


def _read_lines(path: Path) -> list[str]:
    out = []
    for p in (path.with_name(path.name + ".1"), path):
        try:
            with open(p, encoding="utf-8", errors="replace") as f:
                out.extend(f.readlines())
        except OSError:
            continue
    return out


def _ts(t: str) -> float:
    try:
        return datetime.strptime(t, "%Y-%m-%d %H:%M:%S").timestamp()
    except (TypeError, ValueError):
        return 0.0


@dataclass
class Item:
    """One labelled command, as kept in the store."""
    id: str
    t: str
    label: str
    strength: int
    evidence: list[str]
    heard: str
    heard_2: str
    heard_hi: str
    hearings: dict
    audio: str | None
    context: str
    sig: str
    tool: str
    args: dict
    category: str
    key: str
    local: dict | None
    claude: dict | None
    decided_by: str
    unsure: bool | None
    answering: bool
    raw_context: str | None = None

    def row(self) -> dict:
        d = dict(self.__dict__)
        d.pop("raw_context", None)
        return d


def build_items(rows: list[dict], log_lines: list[str], voice_rows: list[dict],
                now: float | None = None, min_strength: int = confirm.MIN_STRENGTH,
                voice_dir: Path | None = None) -> list[Item]:
    """Label every decided command and gather what the store keeps about it."""
    rows = sorted(rows, key=lambda r: _ts(r.get("t")))    # stable: same-second order kept
    facts = confirm.attach(rows, confirm.parse_log(log_lines))
    voice = {v.get("id"): v for v in voice_rows if v.get("id")}
    labels = confirm.label_all(rows, facts, voice, now, min_strength)
    items = []
    for row, f, lab in zip(rows, facts, labels):
        if row.get("source") == "wake" or not row.get("tool"):
            continue
        v = voice.get(row.get("audio")) if row.get("audio") else None
        hearings = {}
        if v:
            for k in ("scribe", "whisper", "whisper_hi", "parakeet", "streaming"):
                if v.get(k):
                    hearings[k] = v[k]
        local = row.get("local") if isinstance(row.get("local"), dict) else \
            (f.local[0] if f and f.local else None)
        claude = row.get("claude") if isinstance(row.get("claude"), dict) else \
            (f.claude[0] if f and f.claude else None)
        audio = None
        if row.get("audio"):
            cid = str(row["audio"])
            audio = str((voice_dir / cid[:8] / f"{cid}.wav")) if voice_dir else \
                f"voice_log/{cid[:8]}/{cid}.wav"
        tool, args = row.get("tool"), row.get("args") or {}
        by = str(row.get("brain") or row.get("source") or "")
        items.append(Item(
            id=str(row.get("audio") or row.get("t")), t=str(row.get("t")), label=lab.label,
            strength=lab.strength, evidence=lab.evidence, heard=str(row.get("heard", "")),
            heard_2=str(row.get("heard_2") or ""), heard_hi=str(row.get("heard_hi") or ""),
            hearings=hearings, audio=audio, context=summary(row.get("context")),
            sig=signature(row.get("context")), tool=tool, args=args,
            category=confirm.category(tool, args), key=confirm.request_key(row.get("heard", "")),
            local=local, claude=claude, decided_by=by, unsure=confirm._unsure(row),
            answering=bool(row.get("answering")), raw_context=row.get("context")))
    return items


# ---- step a: memorized commands -----------------------------------------------------------

def _account_actions() -> set:
    try:
        from .brain import ACCOUNT_ACTIONS
        return set(ACCOUNT_ACTIONS) | _ACCOUNT
    except Exception:
        return set(_ACCOUNT)


def _safe(tool: str, text: str, args: dict | None = None) -> bool:
    """May this be decided without Claude at all? Never: NEVER_LOCAL, either safety tier
    by his words (the hard tier: brain.must_refuse; the easier tier: agent.easy_request,
    e.g. "close this tab", "turn off the wifi", "like this video"), a light account
    action or a raw shortcut as an app control. Can't tell (an import fails): no."""
    if tool in NEVER_LOCAL:
        return False
    if tool == "app_control" and str((args or {}).get("action", "")) in (
            _account_actions() | {"other"}):
        return False
    try:
        from .agent import easy_request
        from .brain import must_refuse
        return not must_refuse(text) and not easy_request(text)
    except Exception:
        log.debug("couldn't check the safety tiers", exc_info=True)
        return False


# Words that name an app outright ("video" doesn't: it could be YouTube or Netflix).
_GROUNDS = {"youtube": {"youtube"}, "netflix": {"netflix"}, "brave": {"brave", "browser"},
            "spotify": {"spotify", "music", "song", "songs"}, "video player": {"vlc", "player"}}


def situated(tool: str, args: dict, heard: str) -> bool:
    """Does the action depend on the situation, not only on his words? "Play Netflix"
    names its app; "pause the video" means whichever video plays."""
    if tool in ("pick_video", "next_episode"):
        return True                      # the page / the last video decide
    said = set(soundalike.words(heard))
    if tool not in SITUATED:
        # "Play that again" / "open the other one": what it meant then, not always (25 Dec 2026).
        named = set(soundalike.words(" ".join(str((args or {}).get(k) or "") for k in
                                              ("query", "title", "name", "device", "contact"))))
        return bool(named and not named & said and _POINTS & said)
    for key in ("app", "query", "title", "name"):
        v = str((args or {}).get(key) or "").lower().strip()
        if not v:
            continue
        if key == "app":
            if not ((_GROUNDS.get(v, {v}) | whichbrowser.grounds(v)) & said):
                return True
            continue
        if not set(soundalike.words(v)) <= said:
            return True                  # e.g. an open tab's title
    if tool == "media" and not (args or {}).get("app"):
        return True                      # "pause": whatever plays
    if tool in ("app_control", "window") and not (args or {}).get("app"):
        return True
    return False


def memorize(items: list[Item], after: int, max_wrong_share: float = 0.0) -> dict:
    """key -> {situation (or "*"): {"tool", "args", "count"}} for words confirmed `after`
    times with one action, where that action in that situation was marked wrong for those
    words no more than max_wrong_share of the times (0: never contradicted)."""
    def sit_of(i: Item) -> str:
        if not situated(i.tool, i.args, i.heard):
            return "*"
        return action_signature(i.tool, i.args, i.raw_context)

    groups: dict = defaultdict(list)
    for i in items:
        if i.label != "confirmed" or not i.key or i.answering or i.unsure:
            continue
        if not _safe(i.tool, i.heard, i.args):
            continue
        groups[(i.key, sit_of(i))].append(i)
    out: dict = {}
    for (key, sit), group in groups.items():
        if len(group) < after:
            continue
        first = group[0]
        if not all(confirm.same_action(first.tool, first.args, g.tool, g.args) for g in group):
            continue                     # the same words did different things: not learnt
        wrong = sum(1 for i in items if i.label == "wrong" and i.key == key
                    and (sit == "*" or sit_of(i) == sit)
                    and confirm.same_action(first.tool, first.args, i.tool, i.args))
        if wrong > max_wrong_share * len(group):
            continue
        out.setdefault(key, {})[sit] = {"tool": first.tool, "args": first.args,
                                        "count": len(group), "wrong": wrong,
                                        "last": group[-1].t}
    return out


# ---- step b: agreement counts and routing --------------------------------------------------

RECENT_LOCAL = 20      # demotion looks at this many of the latest local-first commands


def brain_stats(items: list[Item]) -> dict:
    """Per kind of action the LOCAL model chose (live or replayed): n = its answers on
    commands not marked wrong; agree = Claude chose the same (what ran, where Claude's
    own answer isn't logged); confirmed = of those, confirmed commands. local_wrong: how
    many of the last RECENT_LOCAL commands of that kind decided locally were marked
    wrong."""
    st: dict = defaultdict(lambda: {"n": 0, "agree": 0, "confirmed": 0, "local_wrong": 0})
    recent: dict = defaultdict(list)
    for i in sorted(items, key=lambda x: _ts(x.t)):
        if i.decided_by == "local-first":
            recent[i.category].append(i.label == "wrong")
    for cat, marks in recent.items():
        st[cat]["local_wrong"] = sum(marks[-RECENT_LOCAL:])
    for i in items:
        if not i.local or i.label == "wrong":
            continue
        ref = reference(i)
        if not ref:
            continue
        cat = confirm.category(i.local.get("tool", ""), i.local.get("args"))
        s = st[cat]
        s["n"] += 1
        if confirm.same_action(i.local.get("tool", ""), i.local.get("args"),
                               ref.get("tool", ""), ref.get("args")):
            s["agree"] += 1
            if i.label == "confirmed":
                s["confirmed"] += 1
    return {k: dict(v) for k, v in st.items()}


def hearing_stats(items: list[Item]) -> dict:
    """Per kind of action: how often Whisper's words were Scribe's."""
    st: dict = defaultdict(lambda: {"n": 0, "agree": 0})
    for i in items:
        sc, wh = i.hearings.get("scribe"), i.hearings.get("whisper")
        if not sc or not wh or i.label == "wrong":
            continue
        s = st[i.category]
        s["n"] += 1
        s["agree"] += confirm.request_key(sc) == confirm.request_key(wh)
    return {k: dict(v) for k, v in st.items()}


def routing(bstats: dict, hstats: dict, cfg: dict) -> dict:
    """Which kinds the local model may decide alone, and where the cloud hearing isn't
    waited for. Conservative: enough commands, high agreement, nothing it decided marked
    wrong."""
    local_kinds, hear_kinds = [], []
    for cat, s in sorted(bstats.items()):
        tool = cat.split(".")[0]
        if tool in NEVER_LOCAL or tool == "ignore":
            continue
        if s["n"] >= cfg["min_commands"] and s["agree"] / s["n"] >= cfg["min_agreement"] \
                and s.get("local_wrong", 0) < cfg["demote_after_wrong"]:
            local_kinds.append(cat)
    for cat, s in sorted(hstats.items()):
        if s["n"] >= cfg["hearing_min_commands"] and \
                s["agree"] / s["n"] >= cfg["hearing_min_agreement"]:
            hear_kinds.append(cat)
    return {"local_first": local_kinds, "skip_cloud_wait": hear_kinds}


# ---- replaying commands through the local model (design note) -----------------
# The local brain no longer answers every command alongside Claude: it loads only when
# Claude fails or is paused. Its agreement is measured by replaying logged commands
# through it in one batch at a quiet time (scripts/replay_local.py loads it, replays,
# unloads), kept in data/local_replay.jsonl per model file.

REPLAY_FILE = "local_replay.jsonl"


def replay_candidates(items: list[Item], done: set | None = None) -> list[Item]:
    """Commands worth replaying: decided ones not marked wrong (a wrong one has no right
    answer to compare with), not free text or several steps, not replayed yet."""
    done = done or set()
    return [i for i in items if i.label != "wrong" and i.id not in done
            and i.tool not in ("answer", "ask", "steps") and i.heard]


def replay(items: list[Item], decide, model: str, done: set | None = None,
           limit: int | None = None, clock=time.time, should_stop=None) -> list[dict]:
    """Ask the local model about each command again. decide(item) -> (tool, args), e.g.
    the local Brain's decide with the logged hearings and context. Returns records for
    data/local_replay.jsonl: {"id", "model", "local", "ms", "t"} (or "error")."""
    out = []
    for i in replay_candidates(items, done)[:limit]:
        if should_stop is not None and should_stop():
            break
        t0 = clock()
        rec = {"id": i.id, "model": model, "t": time.strftime("%Y-%m-%d %H:%M:%S")}
        try:
            tool, args = decide(i)
            rec["local"] = {"tool": tool, "args": args}
        except Exception as e:             # one bad command doesn't stop the batch
            rec["error"] = f"{type(e).__name__}: {str(e)[:120]}"
        rec["ms"] = round((clock() - t0) * 1000)
        out.append(rec)
    return out


def load_replays(path: Path, model: str | None = None) -> dict:
    """{command id: the local model's answer} from data/local_replay.jsonl (the newest
    answer of `model` when given, else of any model)."""
    out = {}
    for r in _read_jsonl(Path(path)):
        if "local" not in r or (model and r.get("model") != model):
            continue
        out[str(r.get("id"))] = r["local"]
    return out


def last_replay_time(path: Path, model: str | None = None) -> float | None:
    """When `model` last replayed anything (data/local_replay.jsonl), None if never."""
    best = None
    for r in _read_jsonl(Path(path)):
        if model and r.get("model") != model:
            continue
        t = _ts(str(r.get("t") or ""))
        if t and (best is None or t > best):
            best = t
    return best


def reference(item: Item) -> dict | None:
    """What the local model's answer is compared with: Claude's own answer, else what
    ran when Claude (or a fixed rule, or the store) decided it."""
    if item.claude:
        return item.claude
    if item.decided_by in ("claude", "rule", "memorized"):
        return {"tool": item.tool, "args": item.args}
    return None


def agrees(item: Item, local: dict | None) -> bool | None:
    """Did the local model choose what Claude chose? None when there's nothing to compare."""
    ref = reference(item)
    if not ref or not local:
        return None
    return confirm.same_action(local.get("tool", ""), local.get("args"),
                               ref.get("tool", ""), ref.get("args"))


def replay_due(items: list[Item], replays: dict, min_new: int = 20) -> bool:
    """Enough new commands to make a replay batch worth loading the model for."""
    return len([i for i in replay_candidates(items, set(replays))
                if i.label == "confirmed"]) >= min_new


# ---- step c: training sets -----------------------------------------------------------------

def _split(cid: str, test_share: float = 0.1) -> str:
    """The same clip always lands in the same split (a stable hash of its id)."""
    h = int(hashlib.sha1(cid.encode("utf-8")).hexdigest()[:8], 16) / 0xFFFFFFFF
    return "test" if h < test_share else "train"


def true_words(item: Item) -> str | None:
    """The words he said, when two independent hearings agree (Scribe's spelling first);
    else None. A passed action check isn't enough: "Playfoodscreen." ran the right
    action with the wrong words."""
    cands = []
    for k in ("scribe", "whisper", "parakeet", "streaming"):
        if item.hearings.get(k):
            cands.append((k, item.hearings[k]))
    if not cands:
        cands = [("heard", item.heard)] + ([("heard_2", item.heard_2)] if item.heard_2 else [])
    keys = Counter(confirm.request_key(t) for _, t in cands if confirm.request_key(t))
    if not keys:
        return None
    best, n = keys.most_common(1)[0]
    if n < 2:
        return None
    for _, t in cands:
        if confirm.request_key(t) == best:
            return " ".join(t.split())
    return None


def export_whisper(items: list[Item], data_dir: Path) -> list[dict]:
    """Manifest lines {"id", "audio", "text", "source", "split"} for the Whisper
    fine-tune: confirmed commands with audio whose words two hearings agree on."""
    out = []
    for i in items:
        if i.label != "confirmed" or not i.audio or i.tool == "ignore":
            continue                     # talk can be a TV's or someone else's words
        words = true_words(i)
        if not words:
            continue
        audio = Path(i.audio)
        if not audio.is_absolute():
            audio = Path(data_dir) / audio
        out.append({"id": i.id, "audio": str(audio), "text": words, "source": "voice_log",
                    "split": _split(i.id)})
    return out


def qwen_prompt(item: Item) -> str:
    """The user message the local model saw (jarvis.brain.Brain.decide's layout). The
    memory part as it is now isn't known for old commands: left as "(nothing saved
    yet)"."""
    try:
        when = datetime.strptime(item.t, "%Y-%m-%d %H:%M:%S").strftime("%A %d %B %Y, %I:%M %p")
    except ValueError:
        when = item.t
    convo = f"{item.raw_context}\n" if item.raw_context else ""
    alt = item.heard_2 if item.heard_2 and confirm.request_key(item.heard_2) != \
        confirm.request_key(item.heard) else ""
    if item.heard_hi:
        try:
            from .hinglish import romanize
            roman = romanize(item.heard_hi)
        except Exception:
            roman = ""
        heard = ("Request, as heard by three speech-to-text passes (the same words; "
                 "work out what was said, Hindi or Punjabi names included):\n"
                 f'1. English: "{item.heard}"\n')
        if alt:
            heard += f'2. English, second recogniser: "{alt}"\n'
        heard += f'3. Hindi letters: "{item.heard_hi}" (sounds like "{roman}")'
    elif alt:
        heard = ("Request, as heard by two speech-to-text passes (the same words; work "
                 f'out what was said):\n1. "{item.heard}"\n2. "{alt}"')
    else:
        heard = f"Request: {item.heard}"
    return f"Memory:\n(nothing saved yet)\n\nNow: {when}\n\n{convo}{heard}"


def export_qwen(items: list[Item], system: str | None = None) -> list[dict]:
    """Chat examples for a later fine-tune of the local model: its prompt and the
    confirmed tool call as the answer (one action; several steps are left out)."""
    out = []
    for i in items:
        if i.label != "confirmed" or i.tool in ("steps", "answer", "ask"):
            continue
        msgs = ([{"role": "system", "content": system}] if system else []) + [
            {"role": "user", "content": qwen_prompt(i)},
            {"role": "assistant", "content": json.dumps({"tool": i.tool, "args": i.args},
                                                        ensure_ascii=False)}]
        out.append({"id": i.id, "category": i.category, "split": _split(i.id),
                    "messages": msgs})
    return out


def local_system_prompt(cfg: dict | None = None) -> str | None:
    """The local model's system prompt as jarvis.brain builds it now."""
    try:
        from .brain import _tool_list, system_prompt
        return system_prompt(cfg or {}) + "\n\nTools:\n" + _tool_list()
    except Exception:
        log.debug("couldn't build the local system prompt", exc_info=True)
        return None


def import_phrases(folder: Path) -> list[dict]:
    """Clips from the phrase recorder (data/phrase_train/): manifest lines in the same
    format ({"id", "audio", "text", "source": "phrase_train", "split"}), read from any
    *.jsonl in the folder. He read the words out, so the text is known."""
    out = []
    folder = Path(folder)
    if not folder.is_dir():
        return out
    for p in sorted(folder.glob("*.jsonl")):
        for row in _read_jsonl(p):
            text = row.get("text") or row.get("phrase")
            audio = row.get("audio") or row.get("wav")
            if not text or not audio:
                continue
            a = Path(audio)
            if not a.is_absolute():
                a = folder / a
            cid = str(row.get("id") or a.stem)
            out.append({"id": cid, "audio": str(a), "text": " ".join(str(text).split()),
                        "source": "phrase_train", "split": row.get("split") or _split(cid)})
    return out


# ---- names he means (from his corrections) ------------------------------------------------

_NAME_KIND = {"spotify_play": "Spotify", "youtube_open": "YouTube channel",
              "pick_video": "YouTube channel", "youtube_play": "YouTube", "video": "YouTube",
              "youtube_search": "YouTube", "netflix_open": "Netflix show"}
_SPOTIFY_MISS = re.compile(r"spotify: no playable result for (.+) \(last seen (.+)\)\s*$")
_GENERIC = {"video", "videos", "channel", "youtube", "spotify", "netflix", "song", "the",
            "music", "on", "my", "tab", "search", "second", "first", "third", "latest"}


def name_fixes(items: list[Item], log_lines: list[str] = ()) -> list[dict]:
    """Names he meant where the hearing got them wrong, from evidence: a command marked
    wrong whose retry named something that sounds like words in it ("things school" ->
    Think School, 2026-11-17 23:20), and Spotify's own top result when it sounds like
    the request ("see them" -> Seedhe Maut, 20:08). For memory.add_name, which feeds the
    cloud hearing's keyterms and the brain's names line."""
    fixes: dict = {}

    def add(name: str, heard: str, kind: str, why: str) -> None:
        name = " ".join(name.split()).strip(" .,'\"")
        if name.isupper():
            name = name.title()
        k = name.lower()
        if len(k) < 4 or k in _GENERIC:
            return
        f = fixes.setdefault(k, {"name": name, "kind": kind, "heard": [], "why": []})
        if heard and heard not in f["heard"]:
            f["heard"].append(heard)
        f["why"].append(why)

    by_t = sorted(items, key=lambda i: _ts(i.t))
    for a, b in zip(by_t, by_t[1:]):
        if a.label != "wrong" or _ts(b.t) - _ts(a.t) > confirm.RETRY_S:
            continue
        key = confirm.NAME_ARG.get(b.tool)
        if b.tool not in _NAME_KIND or not key:
            continue
        name = str(b.args.get(key) or "")
        name = " ".join(w for w in name.split() if w.lower() not in _GENERIC)
        if not name or len(name.split()) > 4:
            continue
        window, sc = soundalike.best_window(a.heard, name)
        if sc >= 0.7 and not soundalike.same_spelling(window, name):
            add(name, window, _NAME_KIND[b.tool], f"retry at {b.t[11:]}")
    for line in log_lines:
        m = _SPOTIFY_MISS.search(line)
        if not m:
            continue
        asked = (confirm._literal(m.group(1)) or "").strip()
        seen = (confirm._literal(m.group(2)) or "").strip()
        kind = "Spotify artist" if seen.endswith(" Artist") else "Spotify"
        seen = re.sub(r"\s+(?:Artist|Song|Album|Playlist|Podcast|Episode)\b.*$", "", seen)
        if not asked or not seen:
            continue
        window, sc = soundalike.best_window(seen, asked)
        if sc >= 0.65 and not soundalike.same_spelling(window, asked):
            add(window, asked, kind, f"Spotify's result at {line[11:19]}")
    return list(fixes.values())


# ---- the lane the app uses -----------------------------------------------------------------

def _atomic_write(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + ".tmp")
    with open(tmp, "w", encoding="utf-8") as f:
        f.write(text)
    for wait in (0.1, 0.3, 1.0, 2.0, 0):         # Windows refuses while another part (habits, at the start) reads the old one
        try:
            return os.replace(tmp, path)
        except PermissionError:
            if not wait:
                raise
            time.sleep(wait)


class LocalLane:
    """What the app asks before Claude (memorized commands, local first) and the
    progress line. refresh() rebuilds everything from the logs."""

    def __init__(self, data_dir: Path, cfg: dict | None = None, clock=time.time):
        self.data_dir = Path(data_dir)
        self.cfg = dict(DEFAULTS, **(cfg or {}))
        self.clock = clock
        self._lock = threading.Lock()
        self.items: list[Item] = []
        self.memo: dict = {}
        self.bstats: dict = {}
        self.hstats: dict = {}
        self.route: dict = {"local_first": [], "skip_cloud_wait": []}
        self.fixes: list[dict] = []
        self.replays: dict = {}
        self.refreshed_at = 0.0
        self._refresh_lock = threading.Lock()   # one refresh at a time (app + idle replay)
        self._used: dict = {}                   # words -> when a memorized action last ran

    def replay_due(self) -> bool:
        """Enough new confirmed commands for a replay batch (scripts/replay_local.py)."""
        with self._lock:
            return replay_due(self.items, self.replays, int(self.cfg["replay_min_new"]))

    # Reading and writing --------------------------------------------------------------
    def refresh(self, write: bool = True) -> None:
        """Re-read data/command_log.jsonl, data/jarvis.log and data/voice_log/index.jsonl;
        label, count and route; write data/confirmed.jsonl and data/local_routing.json.
        One at a time (the app's learning thread and the idle replay both call it)."""
        with self._refresh_lock:
            self._refresh(write)

    def _refresh(self, write: bool) -> None:
        d = self.data_dir
        rows = _read_jsonl(d / "command_log.jsonl")
        lines = _read_lines(d / "jarvis.log")
        voice = _read_jsonl(d / "voice_log" / "index.jsonl")
        # The local model's replayed answers (jarvis.idlereplay, scripts/replay_local.py)
        # stand in for the live ones it no longer gives (design note: loaded
        # only when needed): for the counts, and for the labels' "the local model chose
        # what Claude chose" signal, as its live answers did before.
        replays = load_replays(d / REPLAY_FILE, self.cfg.get("model") or None)
        if replays:
            for row in rows:
                rid = str(row.get("audio") or row.get("t"))
                if rid in replays and not isinstance(row.get("local"), dict):
                    row["local"] = replays[rid]
        items = build_items(rows, lines, voice, now=self.clock(),
                            voice_dir=d / "voice_log")
        for i in items:
            if i.id in replays:
                i.local = replays[i.id]
        self.replays = replays
        memo = memorize(items, int(self.cfg["memorize_after"]),
                        float(self.cfg["memorize_max_wrong"]))
        bst, hst = brain_stats(items), hearing_stats(items)
        route = routing(bst, hst, self.cfg)
        fixes = name_fixes(items, lines)
        with self._lock:
            self.items, self.memo, self.bstats, self.hstats = items, memo, bst, hst
            self.route, self.fixes, self.refreshed_at = route, fixes, self.clock()
        if write:
            kept = [i.row() for i in items if i.label in ("confirmed", "wrong")]
            _atomic_write(d / "confirmed.jsonl",
                          "".join(json.dumps(r, ensure_ascii=False) + "\n" for r in kept))
            _atomic_write(d / "local_routing.json", json.dumps({
                "updated": time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(self.clock())),
                "settings": self.cfg, "routing": route, "brain_agreement": bst,
                "hearing_agreement": hst, "memorized": memo, "name_fixes": fixes,
                "labels": dict(Counter(i.label for i in items))}, ensure_ascii=False, indent=1))

    # Step a ----------------------------------------------------------------------------
    def lookup(self, text: str, alt: str | None = None, context: str | None = None,
               unsure: bool = False, answering: bool = False) -> tuple[str, dict] | None:
        """A memorized action for these words in this situation, or None. Both hearings
        must say the same words (when there are two)."""
        if not self.cfg.get("memorized") or unsure or answering:
            return None
        key = confirm.request_key(text)
        if not key or (alt and confirm.request_key(alt) and confirm.request_key(alt) != key):
            return None
        with self._lock:
            known = self.memo.get(key)
            last = self._used.get(key)
        if not known:
            return None
        if last is not None and self.clock() - last < confirm.RETRY_S:
            # The same words again this soon: maybe the memorized action was wrong (a
            # retry). Claude decides this one; the next refresh labels the first.
            return None
        hit, by_words = known.get("*"), True
        if hit is None:
            by_words = False
            for sit, cand in known.items():
                if action_signature(cand["tool"], cand["args"], context) == sit:
                    hit = cand
                    break
        if not hit or not _safe(hit["tool"], text, hit["args"]):
            return None
        q = str(hit["args"].get("query") or "")
        if not by_words and hit["tool"] in ("youtube_play", "video") and q and \
                q not in (context or ""):
            return None                  # the tab it played isn't open any more
        with self._lock:
            self._used[key] = self.clock()
        return hit["tool"], json.loads(json.dumps(hit["args"]))

    # Step b ----------------------------------------------------------------------------
    def accept_local(self, decision: tuple[str, dict] | None, text: str = "",
                     unsure: bool = False, answering: bool = False) -> bool:
        """May the local model's answer run without waiting for Claude? Only useful while
        a local model is loaded anyway (Claude down or paused, or one day a small
        fine-tuned model that stays loaded); since 2026-11-18 02:00 the backup isn't
        loaded for every command, so this stays off by default."""
        if not decision or not self.cfg.get("local_first") or unsure or answering:
            return False
        tool, args = decision
        if not _safe(tool, text, args):
            return False
        with self._lock:
            return confirm.category(tool, args) in self.route.get("local_first", [])

    def skip_cloud_wait(self, decision: tuple[str, dict] | None) -> bool:
        """The local hearing is enough for this kind (it always matched Scribe's)."""
        if not decision:
            return False
        with self._lock:
            return confirm.category(*decision) in self.route.get("skip_cloud_wait", [])

    # Step d: progress -------------------------------------------------------------------
    def progress_text(self) -> str:
        """One short paragraph for the box: how much is local now, and what's next."""
        with self._lock:
            items, bst, hst, route, memo = (list(self.items), dict(self.bstats),
                                            dict(self.hstats), dict(self.route),
                                            dict(self.memo))
        since = self.clock() - float(self.cfg["days"]) * 86400
        # Commands since Claude became the brain (rows from before have no "brain").
        recent = [i for i in items if _ts(i.t) >= since and i.decided_by
                  in ("claude", "local", "memorized", "local-first")]
        n = len(recent)
        mine = sum(1 for i in recent if i.decided_by in ("memorized", "local-first"))
        fell = sum(1 for i in recent if i.decided_by == "local")
        lines = []
        if n:
            lines.append(f"Last {int(self.cfg['days'])} days: {mine} of {n} commands "
                         f"({100 * mine // n}%) were decided on this PC without Claude"
                         + (f"; the local model also stood in {fell} times when Claude "
                            f"was slow or down." if fell else "."))
        else:
            lines.append("No commands in the last week yet.")
        both = sum(s["n"] for s in bst.values())
        agree = sum(s["agree"] for s in bst.values())
        if both:
            lines.append(f"The local model chose what Claude chose {agree} of {both} times "
                         f"({100 * agree // both}%).")
        ready = route.get("local_first") or []
        if ready:
            lines.append("Ready for the local model: " + ", ".join(_say(c) for c in ready)
                         + ".")
        else:
            near = sorted(((s["agree"], c, s) for c, s in bst.items()
                           if c.split(".")[0] not in NEVER_LOCAL | {"ignore"} and s["n"]),
                          reverse=True)[:2]
            if near:
                lines.append("Closest to moving: " + "; ".join(
                    f"{_say(c)} {s['agree']} of {s['n']} agree (needs "
                    f"{int(self.cfg['min_commands'])} at "
                    f"{int(round(self.cfg['min_agreement'] * 100))}%)"
                    for _, c, s in near) + ".")
        conf = sum(1 for i in items if i.label == "confirmed")
        wrong = sum(1 for i in items if i.label == "wrong")
        lines.append(f"Confirmed commands: {conf}; marked wrong: {wrong}; memorized: "
                     f"{sum(len(v) for v in memo.values())}"
                     + ("." if self.cfg.get("memorized") else " (memorized answers are off)."))
        hn = sum(s["n"] for s in hst.values())
        if hn:
            ha = sum(s["agree"] for s in hst.values())
            lines.append(f"Whisper heard the same words as Scribe {ha} of {hn} times.")
        return " ".join(lines)


_SAY = {"media.pause": "pause", "media.play": "play / resume", "media.next": "next",
        "media.previous": "previous", "app_control.full_screen": "full screen",
        "app_control.exit_full_screen": "exit full screen", "app_control.theatre": "theatre",
        "spotify_resume": "play Spotify", "spotify_play": "play a song",
        "youtube_play": "play a YouTube video", "window.move": "move a window"}


def _say(cat: str) -> str:
    return _SAY.get(cat, cat.replace("_", " ").replace(".", ": "))


NOT_RUNNING = "The local learning isn't running right now, so I can't tell yet."


def plan(name: str, args: dict, lane: LocalLane | None, write: bool = True):
    """The "how much is local now" phrase (commands.py, always on) as a tools.Plan; None
    for every other action. No lane (learning off or not started): says so. Never
    refreshed yet (just started): one refresh first, inside the action."""
    if name != "local_progress":
        return None
    from .tools import Plan
    if lane is None:
        return Plan("Local progress", lambda: NOT_RUNNING)

    def run() -> str:
        if not lane.refreshed_at:
            lane.refresh(write=write)
        return lane.progress_text()
    return Plan("Local progress", run)
