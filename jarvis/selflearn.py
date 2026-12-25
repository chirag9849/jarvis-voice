"""Learning from his retries: a command that failed, followed soon by one that worked for
the same thing, teaches Jarvis "these words -> that action" (design note: "instead
of it running in some API for a task it doesn't know, and then updating it in its rules
automatically so that the next time it doesn't mess that up"; the author's private notes
part C).

    selflearn.enable(cfg)              # app._start_habits ([learned] in config.toml)
    selflearn.observe(entry)           # app._log_command, after every command is logged
    hit = selflearn.decide(text, alt)  # app._habit_lane: (tool, args) or None
    selflearn.report()                 # text for data/learn_report.md

Telegram commands never reach the command log (apphooks only writes "telegram 'X' ->
tool {...}" to jarvis.log), so enable() also adds a logging handler that turns those
records into rows for observe(), and "telegram: the command failed" into a failure of
the last one. No other module needs a hook.

What counts (precision first, the same spirit as jarvis.habits):
- FAILED: outcome failed / not confirmed / nothing to... / stopped (terminate, a second
  "Hey Jarvis"), a "done" that reported a problem (confirm._PROBLEM), or ignore / ask /
  answer for words that read as a request to Jarvis (brain.asks_jarvis, not
  talks_to_others). Also a command that ran and was then undone or retried by
  jarvis.confirm's own rules (_undoes, _retry): it is marked failed after the fact.
- WORKED: outcome "done" with no problem, not an answer to Jarvis's question, not a
  Confirm ("allowed, allowed"), not decided by this lane, and nothing undoes or retries
  it within confirm.RETRY_S (the fix waits that long before it is saved).
- SAME INTENT (all of): the verbs don't differ ("pause the video" / "play the video"
  sound alike but are opposites; checked after a correction's "no, I said" is taken
  off); not two requests in the failed words (confirm.asks_twice) unless the success
  was several steps; the words are a re-hearing (confirm.similar_words, and no longer
  word of the first left out: "open krillion in a brave tab" / "open new tab in brave"
  is not), or the second says at least 3/4 of the first's content words (not filler,
  generic verbs or nouns like video / tab / screen); the failed words name every target
  of the action that worked (app, title, query, contact; numbers always), unless the
  two are a re-hearing ("OpenClod." / "OpenCloud."); and, when not a re-hearing,
  brain.has_evidence says the failed words ask for that kind of action.
- Within WINDOW_S (90 s), with nothing that worked on something else in between. The
  action that worked must differ from what the failed command decided (else the action
  failed, not the decision).
- Never: an unsure wake (either side), the safety tiers (rule 6: habits.safe_words on
  both words and on the action's text), NEVER tools (typed text, email, tasks, rules,
  Wi-Fi, shutdown, answers...), a screen task with a message, closing things, raw keys
  that control.validate_keys refuses, one-word phrases.
- Numbers: "set pc vol to 65" (ignored) then "set pc volume to 67" (worked) saves a
  template "set pc vol to #" -> volume set <the number said>, never 65 -> 67.

The store, data/learned_fixes.json (written only after enable(); tests pass a temp
path): {"version", "fixes": {key: fix}, "dropped": {key: why}}. key = the words
normalised (habits.phrase, spaces gone, a number as "#" for templates). A fix the lane
used and he then undid or corrected is dropped, and the same words -> same action is
never learnt again (another action can be). The nightly review (scripts/nightly_review.py)
adds fixes with source "nightly" through add_fix().
"""
from __future__ import annotations

import json
import logging
import os
import re
import threading
import time
from collections import deque
from datetime import datetime
from pathlib import Path

from . import confirm, soundalike, titlemask
from .config import DATA_DIR

log = logging.getLogger("jarvis")

DEFAULTS = {
    "enabled": True,
    "window_s": 90.0,          # a retry this soon after a failure can teach a fix
    "min_words": 2,            # never a one-word phrase ("Netflix.": a TV line says it)
    "max_fixes": 400,          # the oldest (last used) go past this
    "soundalike": True,        # one misheard word still finds a fix
    "reload_check_s": 5.0,     # decide() looks for a newer file this often (the nightly review)
}
VERSION = 1
FILE = DATA_DIR / "learned_fixes.json"
REPORT = DATA_DIR / "learn_report.md"
NOTE = DATA_DIR / "learn_note.json"
SETTLE_S = confirm.RETRY_S     # a success must stand this long before it teaches
SOUND_NEAR = 0.85              # habits.SOUND_NEAR: the same word, misheard
MAX_DROPPED = 200
clock = time.time              # tests patch it

# Never learnt, whatever the words: free text, the safety tiers, things that change
# settings or need his "allowed, allowed".
NEVER = frozenset({
    "type_text", "email_draft", "add_task", "remember", "forget_rule", "set_default",
    "credit", "ai_ask", "answer", "ask", "ignore", "jarvis_shutdown", "wifi_connect",
    "second_brain_ask", "second_brain_do", "confirmed", "routine", "away", "labels",
    "like", "clipboard_back", "close_thing", "telegram", "stream_profile",
    "press_keys",                       # control mode's own (25 Dec 2026): no tool outside it
    "move_windows",                     # 2026-12-25: fixed phrases (jarvis.stage)
    "move_file",                        # 2026-12-25: fixed phrases (jarvis.filing)
    "half_windows",                     # 2026-12-25: the same
    "save_pdf",                         # 2026-12-25: fixed phrases (jarvis.office)
    "check_file",                       # 2026-12-25: fixed phrases (jarvis.filecheck)
    "snippet", "download_watch",        # 2026-12-25: fixed phrases
    "page_watch",                       # 2026-12-25: fixed phrases (jarvis.pagewatch)
    "price_alert",                      # 2026-12-25: fixed phrases (jarvis.pricealert)
    "ask_page",                         # 2026-12-25: fixed phrases (jarvis.askpage), costs money
    "what_is_this", "rewrite_selected",         # 2026-12-25: they cost money and change his text
    "call_mute"})                               # jarvis.callmute: a misheard one would open his mic
# The arguments that name what was asked for (they must be in the failed words).
TARGET_KEYS = ("app", "name", "query", "title", "contact", "device", "site", "tab")
# Words that don't carry the request's subject.
_STOP = {"the", "and", "for", "you", "your", "this", "that", "with", "please", "jarvis",
         "hey", "can", "could", "would", "will", "want", "need", "now", "just", "some",
         "play", "open", "pause", "put", "show", "start", "stop", "make", "set", "turn",
         "get", "let", "lets", "what", "there", "here", "its", "into", "onto", "from",
         "about", "again", "yes", "yeah", "okay", "hello", "said", "meant", "not", "one",
         "are", "was", "have", "has", "all", "then", "also", "but", "kar", "karo", "do"}
# Nouns too common to show two requests are about the same thing ("play the YouTube video
# I was watching" / "make the video fullscreen").
_GENERIC = {"video", "videos", "song", "songs", "music", "tab", "tabs", "screen", "screens",
            "monitor", "app", "apps", "thing", "things", "window", "page", "something",
            "stuff", "button", "first", "second", "third", "last", "next", "new"}
_CORR_LEAD = re.compile(r"^(?:no|nope|nahi|not that(?: one)?|wrong(?: one)?|i meant|i said)\b"
                        r"(?:\s+(?:no|i said|i meant|it is|its|it was|i want|please)\b)*\s*")

_lock = threading.RLock()
_ON = False
_WRITE = True
_CFG: dict = dict(DEFAULTS)
_PATH: Path = FILE
_STORE: "Store | None" = None
_MTIME: float | None = None
_NEXT_LOOK = 0.0
_RECENT: deque = deque()       # recent rows (dicts with "_ts", "_status")
_WATCH: list[dict] = []        # successes waiting out SETTLE_S: candidates and lane hits
_LAST_HIT: dict = {}           # the lane's last hit (for Telegram rows)
LAST: dict = {}                # the last decide() (the command log's "learned")


# ---- words -------------------------------------------------------------------------------

def phrase(text: str | None) -> str:
    from .habits import phrase as _p
    return _p(text)


def squash(p: str) -> str:
    return "".join((p or "").split())


def masked(p: str) -> str:
    return " ".join("#" if w.isdigit() else w for w in (p or "").split())


def _digits(p: str) -> list[str]:
    return [w for w in (p or "").split() if w.isdigit()]


def _verb(p: str) -> str | None:
    from .habits import verb
    return verb(p)


def word_count(p: str) -> int:
    """Words, with a verb the recogniser glued to the next word counted apart
    ("openclod" = "open clod": 2)."""
    ws = (p or "").split()
    if len(ws) == 1 and _verb(p) and len(ws[0]) > 6:
        return 2
    return len(ws)


def _content(text: str) -> set[str]:
    return {w for w in soundalike.words(text) if len(w) >= 3 and w not in _STOP
            and w not in _GENERIC and not w.isdigit()}


def _overlap(a: str, b: str) -> float:
    """How much of the failed words' subject (a's content words) the second command's
    words say too (the same word, or alike in sound): 1.0 = all of it. "Open krillion in
    a brave tab" / "Open new tab in brave" is 0.5 (krillion is lost)."""
    ca, cb = _content(a), _content(b)
    if not ca or not cb:
        return 0.0
    shared = sum(1 for w in ca if w in cb or any(
        len(w) >= 4 and len(v) >= 4 and soundalike.score(w, v) >= SOUND_NEAR for v in cb))
    return shared / len(ca)


def _strip_correction(text: str) -> str:
    return _CORR_LEAD.sub("", confirm.request_key_spaced(text)).strip()


def is_correction(text: str) -> bool:
    return bool(confirm._CORRECTION.search(confirm.request_key_spaced(text or "")))


def _hearings(row: dict) -> list[str]:
    out = [str(row.get("heard") or "")]
    if row.get("heard_2"):
        out.append(str(row["heard_2"]))
    return [h for h in out if h.strip()]


def _ts(row: dict) -> float:
    if isinstance(row.get("_ts"), (int, float)):
        return float(row["_ts"])
    try:
        return datetime.strptime(str(row.get("t")), "%Y-%m-%d %H:%M:%S").timestamp()
    except (TypeError, ValueError):
        return clock()


def _stamp(t: float) -> str:
    return time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(t))


def _aid(tool: str, args: dict) -> str:
    return tool + " " + json.dumps(args or {}, sort_keys=True, ensure_ascii=False)


# ---- what may be learnt ------------------------------------------------------------------

def safe_words(text: str | None) -> bool:
    from .habits import safe_words as _s
    return _s(text)


def _asks(text: str) -> bool:
    try:
        from .brain import asks_jarvis, talks_to_others
        return asks_jarvis(text) and not talks_to_others(text)
    except Exception:
        return False


def allowed_action(tool: str, args: dict | None) -> str | None:
    """Why this action may never be a learnt fix, else None."""
    if not tool or not isinstance(args, dict):
        return "no action"
    if tool in NEVER:
        return f"{tool} is never learnt"
    try:
        size = len(json.dumps(args, ensure_ascii=False))
    except (TypeError, ValueError):
        return "arguments aren't plain data"
    if size > 600:
        return "arguments too long"
    if tool == "steps":
        steps = args.get("steps") or []
        if not 1 <= len(steps) <= 3:
            return "steps: one to three"
        for st in steps:
            if not isinstance(st, dict):
                return "steps: not {tool, args}"
            why = allowed_action(str(st.get("tool") or ""), st.get("args") or {})
            if why:
                return why
        return None
    if tool == "screen_task":
        if args.get("message") or args.get("to"):
            return "a screen task with a message"
        goal = str(args.get("goal") or "")
        try:
            from .agent import hard_request
            if hard_request(goal, screen=True):
                return "a hard-tier goal"
        except Exception:
            return "couldn't check the goal"
    if tool in ("browser", "window_ctl") and str(args.get("op") or "") == "close":
        return "closing needs his OK"
    if tool == "second_brain_control":
        from .habits import SB_ACTIONS
        if args.get("action") not in SB_ACTIONS:
            return "not one of Second Brain's safe buttons"
    if tool == "app_control":
        from .habits import safe_controls
        act = str(args.get("action") or "")
        if act in ("other", "speed"):
            try:
                from .control import validate_keys
                validate_keys(str(args.get("app") or ""), str(args.get("keys") or ""))
            except Exception:
                return "keys refused"
        elif act not in safe_controls():
            return "not a plain control"
    if tool == "open_app":
        try:
            from .tools import APP_BLOCKLIST
            if APP_BLOCKLIST.search(str(args.get("name", ""))):
                return "a blocked app"
        except Exception:
            return "couldn't check the app"
    texts = [str(v) for v in args.values() if isinstance(v, str)]
    if texts and not safe_words(" ".join(texts)):
        return "safety-tier words in the action"
    return None


def _targets(tool: str, args: dict) -> list[tuple[str, object]]:
    if tool == "steps":
        out = []
        for st in args.get("steps") or []:
            out += _targets(str(st.get("tool") or ""), st.get("args") or {})
        return out
    out: list[tuple[str, object]] = []
    for k, v in args.items():
        if k in TARGET_KEYS and isinstance(v, str) and v.strip() and v != "#":
            out.append((k, v))
        elif isinstance(v, int) and not isinstance(v, bool):
            out.append((k, v))
    return out


def grounded(tool: str, args: dict, hearings, slot: str | None = None,
             names: bool = True) -> bool:
    """His failed words name every target of the action: each name / query (habits'
    rules: every word, by spelling or sound) and every number (a template's slot is
    filled from his words, so it isn't checked). names False: only the numbers (the two
    commands were a re-hearing of each other, so a misheard name still counts)."""
    from .habits import _named_in, _numbers, _words
    said = _words(hearings)
    if not said:
        return False
    nums = _numbers(said)
    for k, v in _targets(tool, args):
        if k == slot:
            continue
        if isinstance(v, int):
            if v not in nums:
                return False
            continue
        if not names and nums and \
                any(int(d) not in nums for d in re.findall(r"\d+", str(v))):
            return False                   # "episode 2" is no mishearing of "S01E03"
        if not names or _named_in(str(v), said, k):
            continue
        best = max((soundalike.best_window(h, str(v))[1] for h in hearings if h), default=0.0)
        if best < 0.8:
            return False
    return True


_NUMS = {w: i for i, w in enumerate(
    "one two three four five six seven eight nine ten eleven twelve".split(), 1)}
_ORDS = {w: i for i, w in enumerate("first second third fourth fifth sixth".split(), 1)}
_ROLE = r"(season|episode|ep|monitor|screen)"
_ROLES = (re.compile(rf"\b{_ROLE}\W+(?:number |no )?(\d+|{'|'.join(_NUMS)})\b"),
          re.compile(rf"\b(\d+(?=st|nd|rd|th)|{'|'.join(_ORDS)})(?:st|nd|rd|th)?\W+{_ROLE}\b"),
          re.compile(r"\bs(\d{1,2})\s?e(\d{1,2})\b"))


def _roles(text: str) -> dict[str, set[int]]:
    """What each number in the words counts: "episode 1 season 3" -> {"episode": {1},
    "season": {3}}, "the third monitor" -> {"monitor": {3}}."""
    t, out = (text or "").lower(), {}
    after, before, code = (rx.findall(t) for rx in _ROLES)
    for role, n in after + [(r, n) for n, r in before] + \
            [x for s, e in code for x in (("season", s), ("episode", e))]:
        role = {"ep": "episode", "screen": "monitor"}.get(role, role)
        out.setdefault(role, set()).add(_NUMS.get(n) or _ORDS.get(n) or int(n))
    return out


def misfit(words: str, tool: str, args: dict, frm: str = "", slot: str | None = None) \
        -> str | None:
    """Why this action isn't what these words ask for, else None (2026-12-25: "open paint"
    had learnt to open Calculator and Paint, "episode 1 season 3" to play season 1 episode
    3). For a new fix and for each stored one when loaded. frm: the words that worked."""
    if tool == "steps" and len(args.get("steps") or []) > 1 and \
            not confirm.asks_twice(words) and \
            (confirm.asks_twice(frm) or not grounded(tool, args, [words], slot)):
        return "one request, several actions"
    if frm and soundalike.differs(words, _strip_correction(frm), count=not slot):
        return "the words that worked ask for something else"      # "don't open X" / "open X"
    said = _roles(words)
    for k, v in _targets(tool, args):
        does = {k: {v}} if isinstance(v, int) else _roles(v)
        if any(role in said and not ns <= said[role] for role, ns in does.items()):
            return "another season, episode or screen"
    if frm and not grounded(tool, args, [words], slot):
        # Words misheard: then at least the words that worked name what it opens.
        from .brain import unglue
        if not grounded(tool, args, [unglue(frm)], slot):
            return "neither command names what it opens"
    return None


def _unexplained(a: str, b: str) -> set[str]:
    """The failed words' longer content words (5+ letters) the second command's words
    don't say, by spelling or sound ("krillion" in "open krillion in a brave tab" /
    "open new tab in brave")."""
    cb = set(soundalike.words(b))
    glued = "".join(soundalike.words(b))
    return {w for w in _content(a) if len(w) >= 5 and w not in cb and w not in glued
            and not any(soundalike.score(w, v) >= 0.75 for v in cb if len(v) >= 3)}


def _rehearing(fh: list[str], sh: list[str]) -> bool:
    """The two are a hearing of the same words (numbers aside): "OpenClod." /
    "OpenCloud.", "Set pc vol to 65" / "Set pc volume to 67". Not when the first says
    something the second leaves out (confirm.similar_words alone goes by sound)."""
    for a in fh:
        for b in sh:
            if confirm.similar_words(masked(phrase(a)), masked(phrase(b))) and \
                    not _unexplained(a, b):
                return True
    return False


def same_intent(failed: dict, worked: dict) -> str | None:
    """How the second command is the same request as the first ("retry", "rephrased",
    "correction", "telegram"), or None. Conservative: see the module notes."""
    fh, sh = _hearings(failed), _hearings(worked)
    if not fh or not sh:
        return None
    corr = is_correction(sh[0])
    said = [_strip_correction(h) for h in sh] if corr else sh
    if not any(said):
        return None
    # The verbs may not differ, also after "no, I said" ("change the search to X" is a
    # search, not the "open X" before it).
    vf, vs = _verb(phrase(fh[0])), _verb(phrase(said[0]))
    if vf and vs and vf != vs:
        return None
    tool, args = str(worked.get("tool") or ""), worked.get("args") or {}
    if tool != "steps" and any(confirm.asks_twice(h) for h in fh):
        return None                    # he asked for two things; this did one
    again = _rehearing(fh, said)
    near = max(_overlap(a, b) for a in fh for b in said) >= 0.75
    if not (again or near):
        return None
    slot = _slot(phrase(fh[0]), said, args)
    if not grounded(tool, args, fh, slot, names=not again):
        return None
    if all(misfit(h, tool, args, said[0], slot) for h in fh):
        return None
    if not again and not _evidence(tool, args, fh[0], fh[1] if len(fh) > 1 else None):
        return None                    # his failed words don't ask for this kind of action
    if corr:
        return "correction"
    if worked.get("source") == "telegram" and failed.get("source") != "telegram":
        return "telegram"
    return "retry" if again else "rephrased"


def _slot(fp: str, said: list[str], args: dict) -> str | None:
    """The argument a number in the failed words fills ("set pc vol to 65" -> level),
    when both say exactly one number and the action's number is the one said."""
    if len(_digits(fp)) != 1:
        return None
    snums = set()
    for h in said:
        ds = _digits(phrase(h))
        if len(ds) != 1:
            return None
        snums |= {int(d) for d in ds}
    cand = [k for k, v in args.items() if isinstance(v, int) and not isinstance(v, bool)
            and v in snums]
    return cand[0] if len(cand) == 1 else None


def unsure(row: dict) -> bool:
    return bool(confirm._unsure(row) or row.get("unsure_drop") or row.get("unsure"))


def failure(row: dict) -> str | None:
    """Why this command failed, else None (it worked, or isn't a command)."""
    if not row.get("heard") or row.get("source") in ("wake", "owner"):
        return None
    if row.get("_failed"):
        return str(row["_failed"])
    tool = str(row.get("tool") or "")
    out = str(row.get("outcome") or "")
    if out.startswith("stopped") or row.get("replaced"):
        return "stopped"
    if out.startswith(("failed", "not confirmed", "nothing", "unclear", "no model")):
        return out.split(":")[0][:40]
    if tool in ("ignore", "ask", "answer") or out.startswith(("ignored", "asked", "answered")):
        if any(_asks(h) for h in _hearings(row)):
            return {"ignore": "ignored", "ask": "asked back"}.get(tool, "answered, not done")
        return None
    if out.startswith("done") and confirm._PROBLEM.search(out):
        return "reported a problem"
    return None


def worked(row: dict) -> bool:
    out = str(row.get("outcome") or "")
    return bool(row.get("heard")) and bool(row.get("tool")) and out.startswith("done") \
        and not confirm._PROBLEM.search(out) and not row.get("_failed") \
        and not row.get("confirm_asked") and "confirmed" not in out \
        and row.get("source") not in ("wake", "owner") and row.get("tool") != "confirmed"


def _command(row: dict) -> bool:
    return row.get("source") != "wake" and bool(row.get("heard"))


def _contradicts(ok: dict, n: dict, gap: float) -> str | None:
    """Does n (gap s after ok) undo or retry ok? jarvis.confirm's rules."""
    if gap < 0 or gap > SETTLE_S:
        return None
    for rp in confirm._parts(ok):
        for np_ in confirm._parts(n):
            why = confirm._undoes(rp, np_, gap)
            if why:
                return why
    if not _command(n) or n.get("answering"):
        return None
    if n.get("tool") == "ignore" and not confirm.corrects(n.get("heard", "")) and \
            not confirm.similar_words(ok.get("heard", ""), n.get("heard", "")):
        return None
    for rp in confirm._parts(ok):
        for np_ in confirm._parts(n):
            try:
                why = confirm._retry(rp, np_)
            except Exception:
                why = None
            if why and why.startswith("he said it again"):
                # confirm.similar_words goes by sound: "Open X" / "Pause X" are alike.
                va, vb = _verb(phrase(rp.get("heard"))), _verb(phrase(np_.get("heard")))
                if va and vb and va != vb:
                    why = None
            if why:
                return why
    return None


# ---- the store ---------------------------------------------------------------------------

class Store:
    """data/learned_fixes.json in memory. Entries are checked again when loaded: a
    hand-edited file can't add an action the lane may never give, and one learnt wrongly
    before a check existed (misfit) is never used. Those stay in the file (skipped)."""

    def __init__(self, data: dict | None = None, cfg: dict | None = None):
        self.cfg = {**DEFAULTS, **(cfg or {})}
        data = data if isinstance(data, dict) else {}
        self.fixes: dict[str, dict] = {}
        self.skipped: dict[str, dict] = {}
        for k, f in (data.get("fixes") or {}).items():
            if not isinstance(f, dict) or not isinstance(f.get("args"), dict):
                continue
            tool = str(f.get("tool") or "")
            why = allowed_action(tool, f["args"]) or misfit(
                str(f.get("say") or ""), tool, f["args"], str(f.get("from") or ""),
                f.get("slot"))
            (self.skipped if why else self.fixes)[str(k)] = f
            if why:
                log.info("selflearn: a stored fix is not used, %r -> %s (%s)", f.get("say"),
                         tool, why)
        self.dropped: dict[str, dict] = {str(k): v for k, v in
                                         (data.get("dropped") or {}).items()
                                         if isinstance(v, dict)}

    def as_data(self) -> dict:
        return {"version": VERSION, "updated": _stamp(clock()),
                "fixes": {**self.skipped, **self.fixes},
                "dropped": self.dropped}

    def blocked(self, key: str, tool: str, args: dict) -> bool:
        d = self.dropped.get(key)
        return bool(d) and d.get("action") == _aid(tool, args)

    def add(self, key: str, say: str, tool: str, args: dict, how: str, frm: str,
            t: float, slot: str | None = None, source: str = "live") -> bool:
        if not key or self.blocked(key, tool, args):
            return False
        now = _stamp(t)
        old = self.fixes.get(key)
        if old and old.get("tool") == tool and old.get("args") == args:
            old["seen"] = int(old.get("seen", 1)) + 1
            old["last"] = now
            if how not in str(old.get("how", "")).split("+"):
                old["how"] = f"{old.get('how')}+{how}"
            return True
        self.fixes[key] = {"say": say, "tool": tool, "args": args, "slot": slot,
                           "how": how, "from": frm[:160], "source": source, "seen": 1,
                           "hits": 0, "kept": 0, "first": now, "last": now}
        if old:
            self.fixes[key]["replaced"] = _aid(old.get("tool", ""), old.get("args") or {})
        self._trim()
        return True

    def drop(self, key: str, why: str, t: float) -> dict | None:
        f = self.fixes.pop(key, None)
        if f is None:
            return None
        self.dropped[key] = {"say": f.get("say"), "action": _aid(f["tool"], f["args"]),
                             "why": why[:160], "t": _stamp(t)}
        if len(self.dropped) > MAX_DROPPED:
            for k in sorted(self.dropped, key=lambda k: self.dropped[k].get("t", ""))[
                    :len(self.dropped) - MAX_DROPPED]:
                self.dropped.pop(k, None)
        return f

    def _trim(self) -> None:
        cap = int(self.cfg.get("max_fixes", 400))
        if len(self.fixes) > cap:
            for k in sorted(self.fixes, key=lambda k: self.fixes[k].get("last", ""))[
                    :len(self.fixes) - cap]:
                self.fixes.pop(k, None)

    def lookup(self, p: str) -> tuple[str, dict, str, str] | None:
        """(tool, args, via, key) for these normalised words: exact, a number template,
        or one misheard word (same first word, as many words)."""
        if not p:
            return None
        key = squash(p)
        f = self.fixes.get(key)
        if f is not None and not f.get("slot"):
            return f["tool"], dict(f["args"]), "exact", key
        ds = _digits(p)
        if len(ds) == 1:
            mk = squash(masked(p))
            f = self.fixes.get(mk)
            if f is not None and f.get("slot"):
                return f["tool"], _fill(f, int(ds[0])), "template", mk
        if not self.cfg.get("soundalike", True):
            return None
        mp = masked(p).split() if len(ds) == 1 else p.split()
        if len(mp) < 2:
            return None
        found: dict[str, tuple[str, dict]] = {}
        for k, f in self.fixes.items():
            sw = str(f.get("say") or "").split()
            if f.get("slot"):
                sw = masked(" ".join(sw)).split()
            elif len(ds) == 1:
                continue
            if len(sw) != len(mp) or sw[0] != mp[0]:
                continue
            diff = [(a, b) for a, b in zip(mp[1:], sw[1:]) if a != b]
            if len(diff) != 1:
                continue
            a, b = diff[0]
            if soundalike.differs(a, b):
                continue
            if len(a) >= 3 and len(b) >= 3 and soundalike.score(a, b) >= SOUND_NEAR:
                found[_aid(f["tool"], f["args"])] = (k, f)
        if len(found) != 1:
            return None
        (k, f), = found.values()
        args = _fill(f, int(ds[0])) if f.get("slot") else dict(f["args"])
        return f["tool"], args, "soundalike", k


def _fill(f: dict, n: int) -> dict:
    args = dict(f["args"])
    args[str(f["slot"])] = n
    try:
        from .tools import SPEC_BY_NAME, validate
        if f["tool"] in SPEC_BY_NAME:
            args = validate(f["tool"], args)
    except Exception:
        pass
    return args


def load_store(path: Path | None = None, cfg: dict | None = None) -> Store:
    p = Path(path or _PATH)
    try:
        data = json.loads(p.read_text(encoding="utf-8"))
    except OSError:
        data = {}
    except ValueError:
        # Half-written (a power cut): the next save would write over it, and with it the
        # list of fixes he undid, which must never be learnt again. A copy is kept.
        data = {}
        bad = p.with_name(p.name + ".bad")
        try:
            bad.write_bytes(p.read_bytes())
        except OSError:
            log.debug("selflearn: couldn't keep a copy of %s", p, exc_info=True)
        log.warning("selflearn: %s can't be read, so the learnt fixes start empty; the old "
                    "file is kept as %s", p.name, bad.name)
    return Store(data, cfg)


def save_store(store: Store, path: Path | None = None) -> bool:
    """Atomic write (a temp file, then replace). Another writer's fixes (the nightly
    review while Jarvis runs) are merged in first."""
    p = Path(path or _PATH)
    try:
        try:
            disk = json.loads(p.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            disk = None
        if isinstance(disk, dict) and p == _PATH and _MTIME is not None and \
                os.stat(p).st_mtime != _MTIME:
            other = Store(disk, store.cfg)
            for k, f in other.fixes.items():
                if k not in store.fixes and k not in store.dropped:
                    store.fixes[k] = f
            store.skipped = {**other.skipped, **store.skipped}
        p.parent.mkdir(parents=True, exist_ok=True)
        tmp = p.with_name(p.name + ".tmp")
        tmp.write_text(json.dumps(store.as_data(), indent=1, ensure_ascii=False),
                       encoding="utf-8")
        os.replace(tmp, p)
        return True
    except Exception:
        log.warning("selflearn: couldn't write %s", p, exc_info=True)
        return False


def add_fix(store: Store, words: str, tool: str, args: dict, how: str, frm: str = "",
            t: float | None = None, source: str = "live") -> str | None:
    """One fix for these words (both lanes and the nightly review). Returns why not,
    else None. A number in the words that the action uses becomes a template."""
    t = clock() if t is None else t
    p = phrase(words)
    if word_count(p) < int(store.cfg.get("min_words", 2)):
        return "fewer words than min_words"
    why = allowed_action(tool, args)
    if why:
        return why
    if not safe_words(words) or (frm and not safe_words(frm)):
        return "safety-tier words"
    slot = None
    ds = _digits(p)
    if len(ds) == 1:
        cand = [k for k, v in args.items() if isinstance(v, int) and not isinstance(v, bool)]
        said = [frm] if frm else []
        slot = _slot(p, said, args) if said else (cand[0] if len(cand) == 1 and
                                                   args[cand[0]] == int(ds[0]) else None)
    why = misfit(words, tool, args, frm, slot)
    if why:
        return why
    args = dict(args)
    if slot:
        args[slot] = "#"
        key, say = squash(masked(p)), masked(p)
    else:
        key, say = squash(p), p
    if not store.add(key, say, tool, args, how, frm, t, slot, source):
        return "dropped before for these words"
    return None


# ---- on / off ----------------------------------------------------------------------------

class _TelegramRows(logging.Handler):
    """apphooks' "telegram 'X' -> tool {...}" records become rows for observe()."""

    def emit(self, record: logging.LogRecord) -> None:
        try:
            msg = record.msg
            if msg == "telegram %r -> %s %s" and isinstance(record.args, tuple) and \
                    len(record.args) == 3:
                text, name, args = record.args
                if not isinstance(text, str) or not isinstance(args, dict):
                    return
                try:
                    from .redact import held
                    if held(text):
                        return
                except Exception:
                    return
                row = {"t": _stamp(record.created), "_ts": record.created, "heard": text,
                       "tool": name, "args": dict(args), "source": "telegram",
                       "outcome": "ignored" if name == "ignore" else "done"}
                hit = dict(_LAST_HIT)
                if hit and hit.get("text") == text and hit.get("tool") == name and \
                        record.created - float(hit.get("t", 0)) < 10:
                    row["learned"] = {"hit": [name, args], "key": hit.get("key")}
                observe(row)
                from . import habits
                habits.saw(row)          # a correction here stops a habit used here at once
            elif isinstance(msg, str) and msg.startswith("telegram: the command failed"):
                with _lock:
                    for r in reversed(_RECENT):
                        if r.get("source") == "telegram":
                            _mark_failed(r, "the command failed", record.created)
                            break
        except Exception:
            pass


_HANDLER: _TelegramRows | None = None


def enable(cfg: dict | None = None, path: Path | None = None, write: bool = True,
           telegram: bool = True) -> None:
    """On with [learned] enabled (app._start_habits). write False (a dry run): the lane
    decides but nothing is saved."""
    global _ON, _CFG, _PATH, _WRITE, _HANDLER, _NEXT_LOOK
    _CFG = {**DEFAULTS, **(cfg or {})}
    _NEXT_LOOK = 0.0
    _PATH = Path(path) if path else FILE
    _WRITE = bool(write)
    _ON = bool(_CFG.get("enabled", True))
    with _lock:
        _RECENT.clear()
        _WATCH.clear()
    if _ON:
        load()
        if telegram and _HANDLER is None:
            _HANDLER = _TelegramRows(logging.INFO)
            for name in ("jarvis.hooks", "jarvis.telegram"):
                logging.getLogger(name).addHandler(_HANDLER)


def disable() -> None:
    global _ON, _STORE, _HANDLER, _MTIME
    _ON = False
    if _HANDLER is not None:
        for name in ("jarvis.hooks", "jarvis.telegram"):
            logging.getLogger(name).removeHandler(_HANDLER)
        _HANDLER = None
    with _lock:
        _STORE, _MTIME = None, None
        _RECENT.clear()
        _WATCH.clear()
        _LAST_HIT.clear()


def enabled() -> bool:
    return _ON


def store() -> Store | None:
    return _STORE


def load() -> bool:
    global _STORE, _MTIME
    with _lock:
        try:
            _MTIME = os.stat(_PATH).st_mtime
        except OSError:
            _MTIME = None
        _STORE = load_store(_PATH, _CFG)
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


def _save() -> None:
    global _MTIME
    if not _WRITE or _STORE is None:
        return
    if save_store(_STORE, _PATH):
        try:
            _MTIME = os.stat(_PATH).st_mtime
        except OSError:
            pass


# ---- watching his commands ---------------------------------------------------------------

def _mark_failed(row: dict, why: str, t: float) -> None:
    row["_failed"] = why
    row["_status"] = "failed"
    for w in list(_WATCH):
        if w["row"] is row:
            _WATCH.remove(w)
            if w["kind"] == "learned":
                _drop(w["key"], f"failed: {why}", t)


def _drop(key: str | None, why: str, t: float) -> None:
    if not key or _STORE is None:
        return
    f = _STORE.drop(key, why, t)
    if f is not None:
        log.info("selflearn: dropped %r -> %s %s (%s)", f.get("say"), f.get("tool"),
                 f.get("args"), why)
        _save()


def _settle(now: float) -> None:
    """Successes that stood SETTLE_S: candidates become fixes, lane hits count as kept."""
    changed = False
    for w in list(_WATCH):
        if now - w["t"] < SETTLE_S:
            continue
        _WATCH.remove(w)
        if w["kind"] == "learned":
            f = _STORE.fixes.get(w["key"]) if _STORE else None
            if f is not None:
                f["kept"] = int(f.get("kept", 0)) + 1
                changed = True
            continue
        for c in w["fixes"]:
            if _STORE is None:
                break
            why = add_fix(_STORE, c["words"], c["tool"], c["args"], c["how"], c["frm"],
                          w["t"])
            if why is None:
                changed = True
                log.info("selflearn: learnt %r -> %s %s (%s, from %r)", c["words"],
                         c["tool"], c["args"], c["how"], c["frm"])
            else:
                log.debug("selflearn: not learnt %r (%s)", c["words"], why)
    if changed:
        _save()


def _status(row: dict) -> str:
    if not _command(row) or row.get("answering"):
        return "neutral"
    if unsure(row):
        return "neutral"
    if failure(row):
        return "failed"
    if worked(row):
        return "ok"
    return "neutral"


def _learned_key(row: dict) -> str | None:
    lr = row.get("learned")
    if isinstance(lr, dict) and lr.get("hit"):
        return lr.get("key")
    return None


def _candidates(row: dict, t: float) -> list[dict]:
    """The failed commands before this success that asked for the same thing."""
    window = float(_CFG.get("window_s", 90.0))
    out: list[dict] = []
    tool, args = str(row.get("tool") or ""), dict(row.get("args") or {})
    if tool == "steps":
        # Steps may be logged as [name, args] pairs (jarvis.split) or {tool, args}.
        args = {"steps": [s if isinstance(s, dict) else {"tool": s[0], "args": s[1]}
                          for s in args.get("steps") or []
                          if isinstance(s, dict) or (isinstance(s, (list, tuple))
                                                     and len(s) == 2)]}
    if allowed_action(tool, args) or not all(safe_words(h) for h in _hearings(row)):
        return out
    for prev in reversed(_RECENT):
        gap = t - prev["_ts"]
        if gap > window:
            break
        st = prev.get("_status")
        if st == "ok":
            break                      # something else worked in between
        if st != "failed" or prev.get("_used") or unsure(prev):
            continue
        if prev.get("tool") == tool and confirm.same_action(
                tool, prev.get("args"), tool, args):
            continue                   # the same decision: the action failed, not it
        how = same_intent(prev, dict(row, args=args))
        if not how:
            continue
        prev["_used"] = True
        words = [prev["heard"]]
        alt = prev.get("heard_2")
        if alt and phrase(alt) != phrase(prev["heard"]) and \
                (_verb(phrase(alt)) == _verb(phrase(prev["heard"]))) and \
                confirm.similar_words(alt, prev["heard"]):
            words.append(alt)
        for w in words:
            out.append({"words": w, "tool": tool, "args": args, "how": how,
                        "frm": str(row.get("heard") or "")})
    return out


def observe(entry: dict) -> None:
    """One logged command (voice from app._log_command, Telegram from the log handler).
    Never raises."""
    if not _ON or not isinstance(entry, dict) or titlemask.hid(titlemask.said(entry)):
        return
    try:
        _observe(dict(entry))
    except Exception:
        log.debug("selflearn: observe failed", exc_info=True)


def _observe(row: dict) -> None:
    with _lock:
        t = _ts(row)
        row["_ts"] = t
        _settle(t)
        # Does this undo / retry a success being watched?
        for w in list(_WATCH):
            why = _contradicts(w["row"], row, t - w["t"])
            if why:
                _WATCH.remove(w)
                if w["kind"] == "learned":
                    _drop(w["key"], why, t)
                else:
                    w["row"]["_status"] = "failed"
                    w["row"]["_failed"] = why
        # ... or the command before it, if it looked fine (it becomes a failure). Only
        # the first command before counts (confirm.label judges the same way).
        for prev in reversed(_RECENT):
            if t - prev["_ts"] > SETTLE_S:
                break
            if prev.get("_status") == "neutral":
                continue
            if prev.get("_status") == "ok":
                why = _contradicts(prev, row, t - prev["_ts"])
                if why:
                    prev["_status"], prev["_failed"] = "failed", why
            break
        status = _status(row)
        row["_status"] = status
        key = _learned_key(row)
        if key:
            if status == "failed":
                _drop(key, f"the learnt action failed: {failure(row)}", t)
            elif status == "ok":
                _WATCH.append({"kind": "learned", "row": row, "t": t, "key": key})
                f = _STORE.fixes.get(key) if _STORE else None
                if f is not None:
                    f["hits"] = int(f.get("hits", 0)) + 1
                    f["last"] = _stamp(t)
        elif status == "ok":
            fixes = _candidates(row, t)
            if fixes:
                _WATCH.append({"kind": "candidate", "row": row, "t": t, "fixes": fixes})
        _RECENT.append(row)
        horizon = max(float(_CFG.get("window_s", 90.0)), SETTLE_S) + 10
        while _RECENT and t - _RECENT[0]["_ts"] > horizon:
            _RECENT.popleft()


def flush(now: float | None = None) -> None:
    """Settle what has waited long enough (tests, the report)."""
    if not _ON:
        return
    with _lock:
        _settle(clock() if now is None else now)


# ---- the lane ----------------------------------------------------------------------------

def _hears_same(a: str, b: str) -> bool:
    if len(b.split()) > len(a.split()) + 2 or soundalike.differs(a, b):
        return False
    va, vb = _verb(a), _verb(b)
    if va and vb and va != vb:
        return False
    if va and vb:
        return True
    from .habits import _close
    return _close(a, b) or confirm.similar_words(a, b)


def _evidence(tool: str, args: dict, text: str, alt: str | None) -> bool:
    """Rule 27 with the brain's own checks (habits._asks): a request to Jarvis, and
    has_evidence for the action (each step)."""
    try:
        from .brain import asks_jarvis, has_evidence, talks_to_others
        said = " ".join(x for x in (text, alt or "") if x)
        if not (asks_jarvis(text) or (alt and asks_jarvis(alt))) or talks_to_others(text):
            return False
        steps = args.get("steps") if tool == "steps" else [{"tool": tool, "args": args}]
        return all(has_evidence(str(s.get("tool")), said, None, s.get("args") or {})
                   for s in steps or [])
    except Exception:
        log.debug("selflearn: couldn't check the request words", exc_info=True)
        return False


def decide_with(st: Store | None, text: str, alt: str | None = None) \
        -> tuple[tuple[str, dict, str, str] | None, str]:
    if st is None or not st.fixes:
        return None, "no fixes yet"
    pa = phrase(text)
    if not pa:
        return None, "no words"
    pb = phrase(alt) if alt and str(alt).strip() else ""
    min_w = int(st.cfg.get("min_words", 2))
    ha = st.lookup(pa) if word_count(pa) >= min_w else None
    hb = st.lookup(pb) if pb and squash(pb) != squash(pa) and word_count(pb) >= min_w \
        else None
    if ha and hb:
        if _aid(ha[0], ha[1]) != _aid(hb[0], hb[1]):
            return None, "the hearings ask for different things"
    elif ha:
        if pb and squash(pb) != squash(pa) and not _hears_same(pa, pb):
            return None, "the second hearing says something else"
    elif hb:
        if not _hears_same(pb, pa):
            return None, "the first hearing says something else"
        ha = hb
    else:
        return None, "no fix"
    if not safe_words(text) or (alt and not safe_words(alt)):
        return None, "safety-tier words"
    if allowed_action(ha[0], ha[1]):
        return None, "not an action the lane gives"
    if not _evidence(ha[0], ha[1], text, alt):
        return None, "the words don't ask for it"
    return ha, ""


def decide(text: str, alt: str | None = None, *, answering: bool = False,
           unsure: bool = False, waiting: bool = False, source: str = "voice") \
        -> tuple[str, dict] | None:
    """(tool, args) of a learnt fix for these words, else None. Never for an answer to
    Jarvis's question, after an unsure wake or while a feature module waits."""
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
            with _lock:
                _maybe_reload()
                _settle(clock())
                hit, why = decide_with(_STORE, text, alt)
        except Exception:
            log.exception("selflearn: deciding %r failed", text)
            hit, why = None, "error"
    ms = round((time.perf_counter() - t0) * 1000, 3)
    LAST.clear()
    LAST.update(hit=[hit[0], hit[1]] if hit else None, key=hit[3] if hit else None,
                via=hit[2] if hit else None, why=why or None, ms=ms)
    _LAST_HIT.clear()
    if hit is not None:
        _LAST_HIT.update(t=clock(), text=text, tool=hit[0], key=hit[3])
        log.info("selflearn: %r -> %s %s (%s %s, %s; %.3f ms)", text, hit[0], hit[1],
                 hit[2], hit[3], source, ms)
        return hit[0], hit[1]
    return None


def taught(text: str, alt: str | None = None) -> bool:
    """Are these words a learnt fix's words? (For brain.has_evidence, rule 71, if it
    wants to let them through.)"""
    if not _ON or _STORE is None:
        return False
    try:
        return any(_STORE.lookup(phrase(h)) for h in (text, alt) if h)
    except Exception:
        return False


# ---- the report and the morning note -----------------------------------------------------

def report(st: Store | None = None) -> str:
    """data/learn_report.md: every fix, newest first, and what was dropped."""
    st = st or _STORE or load_store(_PATH, _CFG)
    lines = [f"# What Jarvis learnt from his retries", "",
             f"Updated {_stamp(clock())}. {len(st.fixes)} fixes, {len(st.dropped)} dropped.",
             "", "A fix: these words (normalised) now do this action at once, with no "
             "model. Learnt when a command failed and a retry within 90 s worked, or by "
             "the nightly review. One he undoes is dropped.", ""]
    if st.fixes:
        lines += ["## Fixes", "", "| Words | Action | How | Seen | Used | Kept | Last |",
                  "|---|---|---|---|---|---|---|"]
        for k, f in sorted(st.fixes.items(), key=lambda kv: kv[1].get("last", ""),
                           reverse=True):
            act = f"{f.get('tool')} {json.dumps(f.get('args') or {}, ensure_ascii=False)}"
            how = f"{f.get('how')} ({f.get('source', 'live')})"
            lines.append(f"| {_cell(f.get('say'))} | {_cell(act)} | {_cell(how)} | "
                         f"{f.get('seen', 1)} | {f.get('hits', 0)} | {f.get('kept', 0)} | "
                         f"{f.get('last', '')} |")
        lines.append("")
    if st.dropped:
        lines += ["## Dropped", "", "| Words | Action | Why | When |", "|---|---|---|---|"]
        for k, d in sorted(st.dropped.items(), key=lambda kv: kv[1].get("t", ""),
                           reverse=True)[:50]:
            lines.append(f"| {_cell(d.get('say'))} | {_cell(d.get('action'))} | "
                         f"{_cell(d.get('why'))} | {d.get('t', '')} |")
        lines.append("")
    return "\n".join(lines)


def _cell(v) -> str:
    return str(v or "").replace("|", "/").replace("\n", " ")[:140]


def write_note(text: str, path: Path | None = None) -> None:
    p = Path(path or NOTE)
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(json.dumps({"text": text, "t": _stamp(clock())}), encoding="utf-8")


def take_note(path: Path | None = None) -> str | None:
    """The nightly review's one-line note, once (the file is removed)."""
    p = Path(path or NOTE)
    try:
        data = json.loads(p.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    try:
        p.unlink()
    except OSError:
        return None
    text = str((data or {}).get("text") or "").strip() if isinstance(data, dict) else ""
    return text or None
