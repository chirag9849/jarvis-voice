"""The closest thing he usually says: a misheard command repaired by sound, no model.

ON BY DEFAULT since 2026-12-04 ([nearcmd] enabled = true; false turns it off).

Why. His command log (975 commands, 17 Nov to 2 Dec 2026) shows the misses are mostly
hearing, not deciding: both speech-to-text engines write different words for the same
request in more than half of his commands, and requests he has already used cleanly
twice or more ("open second brain", "shift Claude to third monitor", "open popcorn")
still go to Claude (about 1.9 s) or are ignored and said again, because one hearing wrote
"second rain", "my clot" or "Poppin' popcorn". The lanes that need no model (fixed
phrases, fast lane, habits, quick lane) all ask for the words to be right.

What. Two noisy hearings of one sentence are evidence about what was said. The things he
says are a small set: every phrase he has used cleanly twice or more (from
data/command_log.jsonl). `repair(text, alt)` finds the known phrase both hearings sound
like, word by word, and gives that phrase back. It never picks an action: the caller
hands the repaired words to the same local lanes as before, so every lane's own checks
(something must be playing for "pause", the safety tiers, the screen count) still run.

The same matcher reads his answer to a question that lists options ("Which speaker: A,
B, C?"): `pick_option` gives the option his answer sounds like, or the one he counted
("the second one").

What it will not do (rule 27: never act on words that don't ask):
- words that decide the meaning must be heard exactly in at least one hearing, and no
  hearing may carry a different one: numbers and screen ordinals, up / down, on / off,
  next / previous, play / pause / stop, open / close, start / stop, mute / unmute...
  ("to" / "too" count as "two" only where the known phrase has "two");
- every other word must sound like the known word in the best hearing (`word_best`) and
  not be something else entirely in the other (`word_floor`);
- one hearing alone repairs only small words and a number heard as its sound-alike;
- a one-word command needs one hearing exact and the other alike;
- two known phrases that both fit and mean different actions: no repair;
- nothing from the safety tiers, nothing after an unsure wake (the caller's job, as for
  the habit lane), never more than `max_words` words.

Measured on his log, in time order (scripts/eval_nearcmd.py): see the report.

Mechanism from: Amazon Alexa, "Contextual ASR Error Handling with LLMs Augmentation for
Goal-Oriented Conversational AI" (arXiv 2501.06129): rank the hearings against the small
set of things that can be said now, by sound; Apple, "Phonetically-Augmented
Discriminative Rescoring for Voice Search Error Correction" (arXiv 2506.06117).
"""
from __future__ import annotations

import logging
import re
import threading
import time
from collections import Counter
from dataclasses import dataclass, field

from . import soundalike

log = logging.getLogger("jarvis.nearcmd")

DEFAULTS = {
    "enabled": False,        # the lane repairs and the local lanes act on it
    "shadow": False,         # only log what it would have repaired (command log "near")
    "answers": True,         # with enabled: also read answers to option questions
    "min_uses": 2,           # uses before a phrase is "something he says" by itself
    "min_action_uses": 3,    # ... or one use, when its action was asked this often
    "accept": 0.80,          # mean of the two hearings' scores
    "each": 0.60,            # each hearing's own score
    "single": 0.90,          # one hearing only (no second hearing)
    "word_best": 0.75,       # a misheard word: the better hearing must sound this alike
    "word_floor": 0.25,      # ... and the worse one at least this
    "one_word": 0.50,        # a one-word command: the hearing that isn't exact
    "margin": 0.08,          # a different action this close: ambiguous, no repair
    "max_words": 9,
    "days": 45.0,
}

# ---- words -----------------------------------------------------------------------------

_NUM = {"zero": "0", "one": "1", "two": "2", "three": "3", "four": "4", "five": "5",
        "six": "6", "seven": "7", "eight": "8", "nine": "9", "ten": "10",
        "first": "#1", "1st": "#1", "second": "#2", "2nd": "#2", "third": "#3",
        "3rd": "#3", "fourth": "#4", "4th": "#4", "fifth": "#5", "5th": "#5"}
# Heard instead of a number; counted as that number only against a known number word.
_SOUNDS_LIKE_NUM = {"to": "2", "too": "2", "tu": "2", "for": "4", "fore": "4", "won": "1",
                    "ate": "8", "tree": "3", "free": "3", "sex": "6", "tin": "10"}
_STEM = {"opened": "open", "opens": "open", "opening": "open", "played": "play",
         "plays": "play", "playing": "play", "paused": "pause", "pausing": "pause",
         "closed": "close", "closes": "close", "closing": "close", "started": "start",
         "starts": "start", "starting": "start", "stopped": "stop", "stops": "stop",
         "shifted": "shift", "moved": "move", "switched": "switch", "turned": "turn",
         "muted": "mute", "unmuted": "unmute", "resumed": "resume", "skipped": "skip"}
# Words that decide the meaning. Inside one set the words are different requests.
_CLASSES = [
    {"up", "down"}, {"on", "off"}, {"next", "previous", "back", "last", "forward"},
    {"play", "pause", "stop", "resume", "continue", "skip"},
    {"open", "close", "start", "shut", "exit", "quit", "launch", "end", "kill"},
    {"mute", "unmute"}, {"maximize", "minimize", "restore", "maximise", "minimise"},
    {"increase", "decrease", "raise", "lower", "louder", "quieter", "higher"},
    {"left", "right", "middle", "center", "centre"}, {"enable", "disable"},
    {"show", "hide"}, {"connect", "disconnect"}, {"lock", "unlock"},
    {"in", "out"},
]
_NEGATION = {"not", "dont", "never", "no", "mat", "nahi", "nahin", "without", "stop", "cancel", "except"}
_FILLER = {"my", "the", "a", "an", "please", "just", "can", "you", "could", "now", "uh",
           "um", "okay", "ok", "hey", "jarvis", "this", "that", "up", "me", "for", "and"}
_CLASS_OF: dict[str, int] = {}
for _i, _set in enumerate(_CLASSES):
    for _w in _set:
        _CLASS_OF.setdefault(_w, _i)
_NUMBER_CLASS = -1


def _is_number(w: str) -> bool:
    return bool(w) and (w.isdigit() or (w[0] == "#" and w[1:].isdigit()))


def _class(w: str) -> int | None:
    if _is_number(w):
        return _NUMBER_CLASS
    return _CLASS_OF.get(w)


def tokens(text: str | None) -> list[str]:
    """His words, the way the habit lane reads them (case, punctuation, "Hey Jarvis",
    "please" and repeats out), numbers and ordinals in one spelling, "opened" = "open"."""
    from . import habits
    out = []
    for w in habits.phrase(text).split():
        w = _STEM.get(w, w)
        out.append(_NUM.get(w, w))
    return out


def _exact(heard: str, known: str) -> bool:
    """The same word, or a sound-alike standing where the known phrase has that very
    number ("to" for "two")."""
    if heard == known:
        return True
    if _class(known) == _NUMBER_CLASS:
        got = _SOUNDS_LIKE_NUM.get(heard)
        return got is not None and got == known.lstrip("#")
    return False


def _word_sim(heard: str, known: str) -> float:
    """0..1: could `heard` be `known` misheard? Exact = 1. A different meaning word, or a
    different number, is never a mishearing ("pause" is not a misheard "play")."""
    if _exact(heard, known):
        return 1.0
    kc, hc = _class(known), _class(heard)
    if kc == _NUMBER_CLASS or hc == _NUMBER_CLASS:
        return 0.0
    if hc is not None:
        return 0.0
    if heard.isdigit() or known.isdigit():
        return 0.0
    return soundalike.score(heard, known)


@dataclass
class _Fit:
    score: float = 0.0
    pairs: list = field(default_factory=list)      # (known index, heard word | None, sim)
    extra: list = field(default_factory=list)      # heard words matched to nothing


def _align(heard: list[str], known: list[str]) -> _Fit:
    """The cheapest word-by-word match of a hearing to a known phrase."""
    n, m = len(heard), len(known)
    if not n or not m:
        return _Fit()
    ins = [0.35 if w in _FILLER and _class(w) is None else 1.0 for w in heard]
    dele = [0.35 if w in _FILLER and _class(w) is None else 1.0 for w in known]
    INF = 1e9
    cost = [[INF] * (m + 1) for _ in range(n + 1)]
    back = [[None] * (m + 1) for _ in range(n + 1)]
    cost[0][0] = 0.0
    for i in range(n + 1):
        for j in range(m + 1):
            c = cost[i][j]
            if c >= INF:
                continue
            if i < n and c + ins[i] < cost[i + 1][j]:
                cost[i + 1][j], back[i + 1][j] = c + ins[i], "i"
            if j < m and c + dele[j] < cost[i][j + 1]:
                cost[i][j + 1], back[i][j + 1] = c + dele[j], "d"
            if i < n and j < m:
                s = 1.0 - _word_sim(heard[i], known[j])
                if c + s < cost[i + 1][j + 1]:
                    cost[i + 1][j + 1], back[i + 1][j + 1] = c + s, "m"
    fit = _Fit(score=max(0.0, 1.0 - cost[n][m] / max(n, m)))
    i, j = n, m
    while i or j:
        step = back[i][j]
        if step == "m":
            i, j = i - 1, j - 1
            fit.pairs.append((j, heard[i], _word_sim(heard[i], known[j])))
        elif step == "i":
            i -= 1
            fit.extra.append(heard[i])
        else:
            j -= 1
            fit.pairs.append((j, None, 0.0))
    fit.pairs.reverse()
    return fit


# ---- what he says ----------------------------------------------------------------------

@dataclass
class Known:
    words: tuple
    say: str                    # the words as the lanes should get them
    uses: int = 0
    actions: Counter = field(default_factory=Counter)
    asks: bool | None = None    # do the words themselves ask for the action (a design rule)

    @property
    def action(self) -> str:
        return self.actions.most_common(1)[0][0] if self.actions else ""


class Store:
    """The phrases he says: every phrase used `min_uses` times or more, and every phrase
    used once whose ACTION he has asked for `min_action_uses` times or more in any words
    ("activate my second brain" once, Second Brain started ten times), as long as the
    phrase's own words ask for that action (brain.has_evidence, rule 27: "Yeah." that
    once started a video by accident is never something to repair towards)."""

    def __init__(self, cfg: dict | None = None):
        self.cfg = dict(DEFAULTS, **(cfg or {}))
        self._all: dict[tuple, Known] = {}
        self._by_action: Counter = Counter()
        self._known: dict[tuple, Known] | None = None
        self.built = 0.0

    def add(self, say: str, action: str = "", tool: str | None = None,
            args: dict | None = None) -> None:
        """One use of these words: they led to `action` and he kept it."""
        ws = tuple(tokens(say))
        if not ws or len(ws) > int(self.cfg["max_words"]):
            return
        k = self._all.get(ws)
        if k is None:
            from . import habits
            k = self._all[ws] = Known(ws, habits.phrase(say))
        k.uses += 1
        if action:
            k.actions[action] += 1
            self._by_action[action] += 1
        if tool and k.asks is None:
            k.asks = _asks_for(tool, args or {}, say)
        self._known = None

    def drop(self, say: str) -> None:
        """These words led to something he undid: not something to repair towards."""
        ws = tuple(tokens(say))
        k = self._all.pop(ws, None)
        if k is not None:
            for act, n in k.actions.items():
                self._by_action[act] -= n
        self._known = None

    @staticmethod
    def _consistent(k: Known) -> bool:
        if not k.actions:
            return True
        top = k.actions.most_common(1)[0][1]
        return top >= 0.8 * sum(k.actions.values())

    @property
    def known(self) -> dict[tuple, Known]:
        if self._known is None:
            need = int(self.cfg["min_uses"])
            need_act = int(self.cfg["min_action_uses"])
            out = {}
            for ws, k in self._all.items():
                if not self._consistent(k):
                    continue
                if k.uses >= need or (need_act > 0 and k.asks and k.action and
                                      self._by_action[k.action] >= need_act):
                    out[ws] = k
            self._known = out
        return self._known

    def __len__(self) -> int:
        return len(self.known)


def _asks_for(tool: str, args: dict, say: str) -> bool:
    """Do these words, on their own, ask Jarvis for this action? (brain's own checks;
    a tool the brain has no word list for never counts: can't tell = no.)"""
    try:
        from . import brain
        if brain._EVIDENCE_WORDS.get(tool) is None:
            return False
        return bool(brain.asks_jarvis(say)) and not brain.talks_to_others(say) and \
            bool(brain.has_evidence(tool, say, None, args))
    except Exception:
        log.debug("nearcmd: couldn't check the request words", exc_info=True)
        return False


def action_id(tool: str | None, args: dict | None) -> str:
    """One name per action, for "do two phrases mean the same thing"."""
    import json
    a = {k: (v.strip().lower() if isinstance(v, str) else v)
         for k, v in (args or {}).items()
         if k not in ("snap", "window_id", "check", "where", "enter", "tab_id")}
    return f"{tool} {json.dumps(a, sort_keys=True)}"


_NEVER_TOOLS = frozenset({"ignore", "ask", "answer", "confirmed", "steps", "type_text",
                          "screen_task", "jarvis_shutdown", "remember", "forget_rule",
                          "email_draft", "add_task", "dictate", "handy", "telegram",
                          "answer_to_module", "answer_cancel", "web_search", "ai_ask",
                          "summarize", "ask_page", "check_file", "labels", "close_thing", "press_key", "press_keys", "browser",
                          "keys", "window_ctl", "whatsapp_open", "like", "lock_pc",
                          "primary_monitor", "wifi_connect", "set_default", "credit",
                          "second_brain_ask", "second_brain_do", "relay_control", "page_watch", "price_alert"})


def build(rows: list[dict], cfg: dict | None = None, now: float | None = None) -> Store:
    """The store from command-log rows. A use counts when the action was done and
    jarvis.confirm's rules (the habit lane's judge) don't call it wrong: not stopped, not
    said again or undone straight after. Words that led to a wrong action are dropped."""
    from . import habits
    st = Store(cfg)
    now = habits.clock() if now is None else now
    cutoff = now - float(st.cfg["days"]) * 86400
    rows = sorted([r for r in rows if isinstance(r, dict) and r.get("t")],
                  key=lambda r: habits._ts(r.get("t")))
    for i, row in enumerate(rows):
        tool = row.get("tool")
        if not tool or tool in _NEVER_TOOLS or not row.get("heard"):
            continue
        if row.get("source") in ("wake", "owner", "near") or row.get("answering"):
            continue
        if habits._ts(row.get("t")) < cutoff:
            continue
        if not str(row.get("outcome", "")).startswith("done"):
            continue
        hearings = [row.get("heard"), row.get("heard_2")]
        if not all(habits.safe_words(h) for h in hearings if h):
            continue
        try:
            status = habits._status(row, rows[i + 1:i + 30], None, {}, now)
        except Exception:
            log.debug("nearcmd: couldn't judge a row", exc_info=True)
            continue
        if status == "wrong":
            st.drop(row["heard"])
            continue
        act = action_id(tool, row.get("args") if isinstance(row.get("args"), dict) else {})
        st.add(row["heard"], act, tool, row.get("args") if isinstance(row.get("args"), dict)
               else {})
    st.built = now
    return st


# ---- the repair ------------------------------------------------------------------------

@dataclass
class Repair:
    say: str                    # the known phrase, for the lanes
    score: float
    action: str                 # what those words did before (for the log and the replay)
    uses: int
    why: str = ""


def _meaning_ok(known: tuple, fits: list[_Fit]) -> bool:
    """Every meaning word of the known phrase heard exactly in at least one hearing, and
    no hearing with a meaning word the known phrase doesn't have."""
    for j, w in enumerate(known):
        if _class(w) is None:
            continue
        if not any(p[0] == j and p[1] and _exact(p[1], w) for f in fits for p in f.pairs):
            return False
    has = Counter(w for w in known if _class(w) is not None)
    negs = set(known) & _NEGATION
    for f in fits:
        heard_words = [p[1] for p in f.pairs if p[1]] + list(f.extra)
        seen = Counter()
        for h in heard_words:
            if h in _NEGATION and h not in negs:
                return False
            if _class(h) is None:
                continue
            seen[h] += 1
            if seen[h] > has.get(h, 0):
                # A meaning word too many. A sound-alike standing where the known phrase
                # has that number ("to" for "two") is not one: it isn't in a class.
                return False
        for j, h, s in f.pairs:
            # A word heard as a number-sound in a number's place must be THAT number.
            if h and _class(known[j]) == _NUMBER_CLASS and s < 0.999 and \
                    (h in _SOUNDS_LIKE_NUM or _is_number(h)):
                return False
    return True


def _names_more(known: tuple, fits: list[_Fit], cfg: dict) -> bool:
    """A word of his stands where the known phrase only has a small one, in every hearing
    ("play netflix gmail is on ..." / "play netflix that is on ...", 25 Dec 2026)."""
    for j, w in enumerate(known):
        if w in _FILLER and all(any(p[0] == j and p[1] and p[1] not in _FILLER and
                                    p[2] < float(cfg["word_best"]) for p in f.pairs) for f in fits):
            return True
    return False


def _words_ok(known: tuple, fits: list[_Fit], cfg: dict) -> bool:
    """Every other word of the known phrase: the better hearing sounds like it, the worse
    one isn't something else entirely."""
    for j, w in enumerate(known):
        if _class(w) is not None:
            continue
        sims = [next((p[2] for p in f.pairs if p[0] == j), 0.0) for f in fits]
        if w in _FILLER:
            continue
        if max(sims) < float(cfg["word_best"]):
            return False
        if len(sims) > 1 and min(sims) < float(cfg["word_floor"]):
            return False
    for f in fits:
        if any(x not in _FILLER for x in f.extra):
            return False                 # a word of his that the known phrase doesn't have
    return True


def _score_one(known: Known, hears: list[list[str]], cfg: dict) -> tuple[float, str]:
    fits = [_align(h, list(known.words)) for h in hears]
    content = [w for w in known.words if w not in _FILLER]
    if len(content) <= 1:
        # A one-word command ("pause"): one hearing exact, the other alike in sound.
        s = sum(f.score for f in fits) / len(fits)
        if len(fits) < 2 or not any(f.score >= 0.999 for f in fits) or \
                min(f.score for f in fits) < float(cfg["one_word"]):
            return s, "a one-word command needs one exact hearing and one alike"
        if not _meaning_ok(known.words, fits):
            return s, "a word that decides the meaning differs"
        if any(x not in _FILLER for f in fits for x in f.extra):
            return s, "more words than the command has"
        return s, ""
    if len(fits) == 1:
        # One hearing has nothing to back it: only small words may differ, and a number
        # heard as its sound-alike ("to" for "two").
        s = fits[0].score
        if s < float(cfg["single"]) or fits[0].extra and \
                any(x not in _FILLER for x in fits[0].extra):
            return s, "one hearing, not close enough"
        for j, w in enumerate(known.words):
            if w in _FILLER and _class(w) is None:
                continue
            if not any(p[0] == j and p[1] and _exact(p[1], w) for p in fits[0].pairs):
                return s, "one hearing, not close enough"
        return (s, "") if _meaning_ok(known.words, fits) else \
            (s, "a word that decides the meaning differs")
    else:
        s = sum(f.score for f in fits) / len(fits)
        if min(f.score for f in fits) < float(cfg["each"]) or s < float(cfg["accept"]):
            return s, "not close enough"
    if not _meaning_ok(known.words, fits):
        return s, "a word that decides the meaning differs"
    if not _words_ok(known.words, fits, cfg):
        return s, "a word doesn't sound like it"
    return s, ""


def repair_with(st: Store | None, text: str | None, alt: str | None = None) \
        -> tuple[Repair | None, str]:
    """(the repair, "") or (None, why not)."""
    if st is None or not st.known:
        return None, "nothing known yet"
    cfg = st.cfg
    h1 = tokens(text)
    h2 = tokens(alt) if alt and str(alt).strip() else []
    if not h1:
        return None, "no words"
    hears = [h1] + ([h2] if h2 else [])
    if all(tuple(h) in st.known for h in hears):
        same = {st.known[tuple(h)].action for h in hears}
        if len(same) == 1:
            return None, "already what he says"
    if max(len(h) for h in hears) > int(cfg["max_words"]) + 2:
        return None, "too long"
    from . import habits
    if not habits.safe_words(text) or (alt and not habits.safe_words(alt)):
        return None, "safety-tier words"
    joined = list(dict.fromkeys(" ".join(h) for h in hears))
    scored = []
    for k in st.known.values():
        if abs(len(k.words) - len(h1)) > 3:
            continue
        ks = " ".join(k.words)
        if max(soundalike.score(j, ks, 0.55) for j in joined) < 0.55:
            continue                      # cheap look before the word-by-word match
        s, why = _score_one(k, hears, cfg)
        scored.append((s, why, k))
    good = sorted([x for x in scored if not x[1]], key=lambda x: -x[0])
    if not good:
        return None, "nothing he says sounds like this"
    best_s, _, best = good[0]
    for s, why, k in scored:
        # Another phrase that fits about as well and means something else: ambiguous.
        # Phrases that failed only on closeness don't count; ones that fit but for a
        # meaning word ("third" for "second") do: his words may be that other request.
        if k is best or k.action == best.action:
            continue
        if s >= best_s - float(cfg["margin"]) and why != "not close enough" \
                and why != "one hearing, not close enough":
            return None, "two things he says fit"
    if not habits.safe_words(best.say):
        return None, "safety-tier words"
    if _names_more(best.words, [_align(h, list(best.words)) for h in hears], cfg):
        return None, "a word doesn't sound like it"
    if any(soundalike.differs(h, best.say) for h in (text, alt) if h):
        return None, "a word that decides the meaning differs"
    return Repair(best.say, round(best_s, 3), best.action, best.uses), ""


# ---- answers to a question with options ---------------------------------------------------

_Q_OPTIONS = re.compile(r":\s*(?P<opts>[^?]+)\?\s*$")
_ORDINAL = {"#1": 0, "1": 0, "#2": 1, "2": 1, "#3": 2, "3": 2, "#4": 3, "4": 3, "#5": 4,
            "5": 4}
# tokens() writes "one" as "1": "the second one" arrives as "the #2 1".
_COUNTED = re.compile(r"^(?:the |number |option )*(?P<n>#?\d)(?: 1| option)?$")
_LAST = re.compile(r"^(?:the )?last(?: 1| option)?$")


def options_in(question: str | None) -> list[str]:
    """The options a question lists: "Which speaker: A, B, C?" / "Which one: A, or B?"."""
    m = _Q_OPTIONS.search((question or "").strip())
    if not m:
        return []
    parts = re.split(r",\s*(?:or\s+)?|\s+or\s+", m.group("opts").strip())
    opts = [p.strip(" .\"'") for p in parts if p.strip(" .\"'")]
    return opts if 2 <= len(opts) <= 8 else []


def _option_score(answer: str, option: str) -> float:
    if not answer or not option:
        return 0.0
    whole = soundalike.score(answer, option)
    _, part = soundalike.best_window(option, answer)
    n_ans = len(soundalike.words(answer))
    # A part of the option's name counts ("the headphones" for "WH-1000XM4 headphones"),
    # a little less than the whole name.
    return max(whole, part * (0.95 if n_ans >= 2 else 0.85))


def pick_option(text: str | None, alt: str | None, options: list[str],
                cfg: dict | None = None) -> tuple[str | None, str]:
    """(the option he means, "") or (None, why not): counted ("the second one") or by
    sound, the two hearings agreeing or one of them clear and the other not against it."""
    cfg = dict(DEFAULTS, **(cfg or {}))
    if len(options) < 2:
        return None, "no options"
    hears = [h for h in (text, alt) if h and str(h).strip()]
    if not hears:
        return None, "no words"
    if any(soundalike.says_not(h) for h in hears):
        return None, "he says not that one"
    picks = []
    for h in hears:
        ws = " ".join(tokens(h))
        m = _COUNTED.match(ws)
        if m and m.group("n") in _ORDINAL and _ORDINAL[m.group("n")] < len(options):
            picks.append((_ORDINAL[m.group("n")], 1.0, 1.0))
            continue
        if _LAST.match(ws):
            picks.append((len(options) - 1, 1.0, 1.0))
            continue
        scores = sorted(((_option_score(str(h), o), i) for i, o in enumerate(options)),
                        reverse=True)
        picks.append((scores[0][1], scores[0][0], scores[0][0] - scores[1][0]))
    clear = [p for p in picks if p[1] >= 0.70 and p[2] >= 0.15]
    if not clear:
        return None, "no option sounds like this"
    idx = clear[0][0]
    if any(p[0] != idx for p in clear):
        return None, "the hearings name different options"
    for p in picks:
        if p[0] != idx and p[1] >= 0.55:
            return None, "the other hearing leans to another option"
    return options[idx], ""


# ---- the live lane -------------------------------------------------------------------------

_ON = False
_SHADOW = False
_CFG: dict = dict(DEFAULTS)
_STORE: Store | None = None
_SEEN = (0, 0.0)             # the log's size and time when the store was built
LAST: dict = {}
REBUILD_S = 300.0


def enable(cfg: dict | None = None, rows: list[dict] | None = None) -> None:
    """Turn the lane on with these settings ([nearcmd] in config.toml). rows: the command
    log's rows (tests pass their own); without them the log file is read."""
    global _ON, _SHADOW, _CFG, _STORE, _SEEN
    _CFG = dict(DEFAULTS, **(cfg or {}))
    _ON = bool(_CFG.get("enabled"))
    _SHADOW = bool(_CFG.get("shadow")) and not _ON
    _STORE, _SEEN = None, (0, 0.0)
    if not (_ON or _SHADOW):
        return
    if rows is not None:
        _STORE = build(rows, _CFG)
        _SEEN = (-1, time.time())        # fixed rows: never re-read
    else:
        _refresh(force=True)


def disable() -> None:
    global _ON, _SHADOW, _STORE
    _ON = _SHADOW = False
    _STORE = None


def enabled() -> bool:
    return _ON


def shadowing() -> bool:
    return _SHADOW


def store() -> Store | None:
    return _STORE


def _refresh(force: bool = False) -> None:
    """Rebuild from the command log when it grew (at most every REBUILD_S). The build
    (~1 s on a 1,000-row log) runs on its own background thread, one at a time, and
    the old table stays in use meanwhile: a command never waits for it (2026-12-04)."""
    global _SEEN, _BUILDING
    if _SEEN[0] == -1:
        return
    try:
        from .config import DATA_DIR
        path = DATA_DIR / "command_log.jsonl"
        size = path.stat().st_size if path.exists() else 0
        if not force and (size == _SEEN[0] or time.time() - _SEEN[1] < REBUILD_S):
            return
        if _BUILDING is not None and _BUILDING.is_alive():
            return
        _SEEN = (size, time.time())
        cfg = _CFG
        _BUILDING = threading.Thread(target=_build_now, args=(path, cfg),
                                     name="nearcmd-build", daemon=True)
        _BUILDING.start()
    except Exception:
        log.exception("nearcmd: couldn't start reading the command log")


_BUILDING: threading.Thread | None = None


def _build_now(path, cfg: dict) -> None:
    global _STORE
    try:
        from . import habits
        t0 = time.perf_counter()
        st = build(habits.read_jsonl(path), cfg)
        if cfg is not _CFG or not (_ON or _SHADOW):
            return                           # turned off or re-enabled meanwhile
        _STORE = st
        log.info("nearcmd: %d phrases he says, built in %.0f ms", len(st),
                 (time.perf_counter() - t0) * 1000)
    except Exception:
        log.exception("nearcmd: couldn't read the command log")


def repair(text: str | None, alt: str | None = None) -> str | None:
    """The known phrase these hearings sound like, else None. Fills LAST for the command
    log: {hit, score, action, uses, why, ms, shadow}. In shadow mode it always returns
    None (LAST still says what it would have repaired)."""
    t0 = time.perf_counter()
    LAST.clear()
    LAST.update(hit=None, why="")
    if not (_ON or _SHADOW):
        LAST["why"] = "off"
        return None
    try:
        _refresh()
        got, why = repair_with(_STORE, text, alt)
    except Exception:
        log.exception("nearcmd: repair failed on %r", text)
        got, why = None, "error"
    LAST["ms"] = round((time.perf_counter() - t0) * 1000, 2)
    if got is None:
        LAST["why"] = why
        return None
    LAST.update(hit=got.say, score=got.score, action=got.action, uses=got.uses)
    if _SHADOW:
        LAST["shadow"] = True
        log.info("nearcmd (shadow): %r / %r would be read as %r (%.2f)", text, alt,
                 got.say, got.score)
        return None
    log.info("nearcmd: %r / %r read as %r (%.2f, used %d times)", text, alt, got.say,
             got.score, got.uses)
    return got.say


def answer(text: str | None, alt: str | None, question: str | None) -> str | None:
    """His answer to a question that lists options, as the option's own words; else None."""
    if not _ON or not _CFG.get("answers"):
        return None
    try:
        opts = options_in(question)
        got, why = pick_option(text, alt, opts, _CFG)
    except Exception:
        log.exception("nearcmd: reading the answer %r failed", text)
        return None
    if got:
        log.info("nearcmd: answer %r / %r to %r read as %r", text, alt, question, got)
    return got
