"""His name dictionary, like Wispr Flow's (design note / 04:05: "Wispr Flow
has this dictionary thing where you upload a lot of names and it can pick from that ...
both in the local model and Eleven Labs").

`data/vocab.json` (written by `scripts/refresh_vocab.py`): his YouTube subscriptions
and Spotify songs / artists, plus the names he has said to Jarvis (`memory.names`).
Every command's hearing picks from the WHOLE list, never a short list fixed at the wake:
- ElevenLabs Scribe v3 Live: the whole list goes as its `keyterm_library` in the first
  audio message of every session (`library()`; up to 10,000 terms of 50 characters; the
  model "consults the library only when it hears a likely match").
- Every hearing (ElevenLabs, local Whisper, Parakeet, the Hindi line in Roman letters):
  `matches()` finds the runs of words that sound like an entry (`jarvis.soundalike`);
  the brain gets the closest few as "names from his dictionary that sound like the
  words heard" (`prompt_line`), and the after-checks may snap to them.
- Local Whisper: a second pass with only those few names as its prompt
  (`whisper_prompt`, used only when it measured better; see `[stt.vocab]`).

Thresholds were measured on his phrase batch 1 (40 lines) and his 48 ordinary
sentences (`scripts/eval_vocab.py`): ordinary talk must never gain a name.
Pure Python; the file is re-read when it changes. Tests point `PATH` at a temp file.
"""
from __future__ import annotations

import json
import logging
import re
import threading
from pathlib import Path
from typing import Iterable, NamedTuple

from . import soundalike

log = logging.getLogger("jarvis")

ROOT = Path(__file__).resolve().parent.parent
PATH = ROOT / "data" / "vocab.json"

LIBRARY_MAX = 10_000          # ElevenLabs' keyterm library limits (docs, 2026-11-18)
LIBRARY_CHARS = 50
LIBRARY_BYTES = 2_000_000

# A run of heard words must score at least this against an entry (soundalike.score) to
# count. Measured 2026-11-18 on batch 1 + his ordinary sentences (eval_vocab.py).
MATCH = 0.78
MIN_CODE = 4                  # sound codes shorter than this match too much ordinary talk
SHORT_MATCH = 0.86            # ...unless the name has 5+ letters and this close ("Kesar"
SHORT_LETTERS = 5             # for Kesariya, code K-S-R); shorter ones only when exact
FEWER_WORDS = 0.88            # fewer words heard than the name has, not spelled like it

# Apps Jarvis works with whose names get misheard ("Whisper Flow", "11 labs").
APP_NAMES = ["Wispr Flow", "ElevenLabs", "ChatGPT", "WhatsApp", "Spotify", "YouTube",
             "Netflix", "Gmail", "Behance", "Second Brain"]
# His apps that only go to ElevenLabs' keyterm library, never into the sound-alike
# matching: as dictionary names they would rewrite English words (2026-11-21 check:
# "clad", "Claudia" -> Claude, "telegrams", "Telegraph" -> Telegram). "cloud" for Claude
# is a learnt hint instead (heard_as).
LIBRARY_APPS = ["Claude", "Telegram"]

_NUM = ["zero", "one", "two", "three", "four", "five", "six", "seven", "eight", "nine",
        "ten", "eleven", "twelve", "thirteen", "fourteen", "fifteen", "sixteen",
        "seventeen", "eighteen", "nineteen", "twenty"]


def numbers_as_words(text: str) -> str:
    """0-20 written as words, so "11 labs" can be ElevenLabs."""
    return re.sub(r"\b(\d{1,2})\b", lambda m: _NUM[int(m.group(1))]
                  if int(m.group(1)) <= 20 else m.group(1), text or "")

# Ordinary words: a run made only of these is talk, not a name, unless it IS the name.
COMMON = set("""
a an the and or but if of on in at to for from by with without into onto over under up
down out off about after before again all any some no not now then there here this that
these those it its it's is are was were be been being am do does did done have has had
i me my mine you your yours he him his she her they them their we us our what which who
whom whose why how when where can could will would shall should may might must let lets
let's go goes going gone get gets got make makes made play plays playing open opens
show shows search find look see watch put turn set switch change move start stop pause
skip next last first second third new latest old video videos song songs music movie
movies episode channel tab one two three four five six seven eight nine ten please hey
jarvis okay ok yes yeah no nah just only also very really much more most less many few
like love time day today tonight morning night week year good bad big small little
right left back full screen speed captions sound volume wifi speaker headphones
monitor brave youtube spotify netflix whatsapp chat mom message home well so too way
thing things something anything nothing everything say said tell told know think thought
want need try use work works working call called name game games live man men people
guy guys world life best top way real long short same other another own still even
ever never always sometimes maybe probably actually kind sort lot bit little while
because since until than as such through between during each every both either neither
i'm im gonna wanna gotta place placed plays played turned turn on off it's that's
what's there's here's don't can't won't okay sir mam bro dude
""".split())


# Command and filler words that don't start a name when the name doesn't have them
# ("play Modern" is not PolyMatter, "please I'm Don" not PlayStation). Not every
# ordinary word: a misheard name can start with one ("things school" = Think School).
START_WORDS = set("""a an the and or of on in at to for from by with is are was were be
am it its it's this that i i'm im me my you your he she we they please play plays
played playing place placed open search find show watch put turn turned set switch
change move start stop pause skip go gonna wanna let lets let's hey ok okay so now
just also can could will would should do does did""".split())

# Words that never end a name (the misheard last word of a name can be an ordinary word:
# "angry change" is Angry Ginge; "Final is" is not THE FINALS).
END_WORDS = set("""a an the and or of on in at to for from by with is are was were be am
it its it's this that i me my you your he she we they them him her us our please now
video videos song songs""".split())


class Entry(NamedTuple):
    name: str          # the dictionary's spelling ("CarryMinati")
    kind: str          # "YouTube channel", "song by Arijit Singh", "artist", "name"
    spoken: str        # how it is said, for matching ("Carry Minati")


class Match(NamedTuple):
    heard: str         # the words heard ("carry win RTA")
    entry: Entry
    score: float


_lock = threading.Lock()
_cache: dict = {"key": None, "data": {}}

# Off until the app turns it on (app._startup -> enable()), like jarvis.spend: tests
# that don't enable it see no dictionary, so they never depend on his data/ folder.
_enabled = False


def enable(on: bool = True) -> None:
    global _enabled
    _enabled = bool(on)


def enabled() -> bool:
    return _enabled


def load(path: Path | None = None) -> dict:
    """data/vocab.json (cached until the file changes); {} if missing or unreadable."""
    p = Path(path or PATH)
    try:
        st = p.stat()
    except OSError:
        return {}
    key = (str(p), st.st_mtime_ns, st.st_size)
    with _lock:
        if _cache["key"] == key:
            return _cache["data"]
    try:
        data = json.loads(p.read_text(encoding="utf-8"))
        if not isinstance(data, dict):
            data = {}
    except (OSError, ValueError):
        log.warning("vocab: couldn't read %s; no dictionary", p.name)
        data = {}
    with _lock:
        _cache["key"], _cache["data"] = key, data
    return data


_SUFFIX = re.compile(r"\s*(?:\((?:from|feat|ft|with)\b.*?\)|\[.*?\]|\s-\s.*$)", re.I)
_CAMEL = re.compile(r"(?<=[a-z])(?=[A-Z])")


def spoken(name: str) -> str:
    """How a listed name is said: "CarryMinati" -> "Carry Minati", "dima_aimbots" ->
    "dima aimbots", "Tum Hi Ho (From \\"Aashiqui 2\\")" -> "Tum Hi Ho", "KSI+" -> "KSI"."""
    s = _SUFFIX.sub("", str(name or "")).strip() or str(name or "")
    s = _CAMEL.sub(" ", s)
    s = re.sub(r"\bDr\b\.?", "Doctor", s)
    s = re.sub(r"[_+\-./|•:]+", " ", s)
    s = re.sub(r"[^\w\s'&]", " ", s, flags=re.ASCII)
    return " ".join(s.split())


def _clean(name: str) -> str:
    return " ".join(str(name or "").split()).strip(" .,'\"")


def entries(data: dict | None = None, names: Iterable[str] = ()) -> list[Entry]:
    """Every dictionary entry: his own names first (memory.names), then YouTube
    channels, Spotify artists and songs. One per spoken form."""
    d = load() if data is None else data
    names = tuple(str(n) for n in names)
    ck = (id(d), names)
    if data is None:                     # the file's data: cached until it changes
        with _lock:
            hit = _entry_cache.get(ck)
        if hit is not None and hit[0] is d:
            return hit[1]
    out: list[Entry] = []
    seen: set[str] = set()

    def add(name: str, kind: str) -> None:
        name = _clean(name)
        sp = spoken(name)
        key = "".join(soundalike.words(sp))
        if not name or not key or key in seen or not any(c.isalpha() for c in sp):
            return
        seen.add(key)
        out.append(Entry(name, kind, sp))

    for n in names:
        add(re.sub(r"\s*\(.*?\)\s*$", "", str(n)), "name")
    for n in APP_NAMES:
        add(n, "app")
    for c in d.get("youtube_channels", []) or []:
        add(c.get("name", "") if isinstance(c, dict) else str(c), "YouTube channel")
    for a in d.get("spotify_artists", []) or []:
        add(str(a), "artist")
    for t in (d.get("spotify_top", []) or []) + (d.get("spotify_recent", []) or []):
        if isinstance(t, dict):
            by = ", ".join(t.get("artists", [])[:2])
            title = str(t.get("title", ""))
            # 'Kesariya (From "Brahmastra")' is said, searched and shown as "Kesariya".
            add(_SUFFIX.sub("", title).strip() or title, f"song by {by}" if by else "song")
    if data is None:
        with _lock:
            if len(_entry_cache) > 32:
                _entry_cache.clear()
            _entry_cache[ck] = (d, out)
    return out


_entry_cache: dict = {}


def library(names: Iterable[str] = (), extra: Iterable[str] = (),
            data: dict | None = None) -> list[str]:
    """The whole list as ElevenLabs' keyterm library: the listed spellings (and the
    spoken form when it differs, "Carry Minati"), at most 50 characters each, within its
    10,000 terms and 2 MB."""
    out: list[str] = []
    seen: set[str] = set()
    size = 0

    def add(t: str) -> bool:
        nonlocal size
        t = _clean(t)
        if not t or len(t) > LIBRARY_CHARS or not any(c.isalpha() for c in t):
            return True
        k = t.lower()
        if k in seen:
            return True
        b = len(t.encode("utf-8")) + 4
        if len(out) >= LIBRARY_MAX or size + b > LIBRARY_BYTES:
            return False
        seen.add(k)
        out.append(t)
        size += b
        return True

    for t in extra:
        add(str(t))
    # Names he was misheard saying before (heard_as) and his apps the speech models
    # don't know: Scribe should know them too.
    for t in LIBRARY_APPS:
        add(t)
    for e in learned(data):
        if e.get("kind") != "command he gave":
            add(str(e["name"]))
    for e in entries(data, names):
        if not add(e.name):
            break
        if e.spoken.lower() != e.name.lower() and not add(e.spoken):
            break
    return out


def _common_only(words: list[str]) -> bool:
    return all(w in COMMON or w.isdigit() for w in words)


# ---- glued words and the mishearings learnt from his logs (2026-11-21) -----------------
# Speech-to-text glues "open" / "my" to a name it doesn't know: "OpenSportify",
# "OpenClod", "OpenCloud", "OpenSmart", "myTelegram" (his logs, 18-20 Nov). Split back,
# the name can be found ("Open Sportify" -> Spotify). Only a capital right after the
# word marks the glue ("OpenAI" and "opened" stay), and a glued name in his dictionary
# ("PlayStation") stays as it is.
_GLUED = re.compile(r"\b(open|Open|OPEN|my|My)([A-Z][a-z]{2,}[A-Za-z]*)\b")


def split_glued(text: str, ents: list[Entry] | None = None) -> str:
    """"OpenSportify" -> "Open Sportify", "myTelegram" -> "my Telegram"."""
    if not text or not _GLUED.search(text):
        return text
    names = {"".join(soundalike.words(e.name)) for e in (ents or [])}

    def cut(m: re.Match) -> str:
        whole = m.group(0)
        if whole.lower() in names:
            return whole
        return f"{m.group(1)} {m.group(2)}"
    return _GLUED.sub(cut, text)


# How speech-to-text misheard his own words before, mined from his logs by
# scripts/mine_heard_as.py into data/vocab.json "heard_as" ("cloud" for Claude, "live
# songs" for Liked Songs, "where my telegram" for "Pair my Telegram"): each kept only
# when those words never meant anything else in his logs. They are hints for the brain
# (candidates -> prompt_line), never rewritten: "cloud" is ordinary English too.
LEARNED = "misheard like this on his mic before"
LEARNED_SCORE = 0.8


def learned(data: dict | None = None) -> list[dict]:
    d = load() if data is None else data
    h = d.get("heard_as") if isinstance(d, dict) else None
    ents = h.get("entries", []) if isinstance(h, dict) else []
    return [e for e in ents if isinstance(e, dict) and e.get("name") and
            isinstance(e.get("heard"), list)]


def _learned_music(kind: str) -> bool:
    k = (kind or "").lower()
    return k in ("spotify", "artist", "playlist") or k.startswith("song")


def heard_as(text: str, data: dict | None = None) -> list[Match]:
    """The learned mishearings in one hearing, as matches for the brain's line."""
    if not text:
        return []
    items = learned(data)
    if not items:
        return []
    said = " " + " ".join(soundalike.words(split_glued(numbers_as_words(text)))) + " "
    if not said.strip():
        return []
    music_talk = bool(MUSIC_CUE.search(text))
    out: list[Match] = []
    for e in items:
        kind = str(e.get("kind") or "name")
        if _learned_music(kind) and not music_talk:
            continue
        name = str(e["name"])
        if " " + " ".join(soundalike.words(name)) + " " in said:
            continue                       # already heard right in this hearing
        for h in e["heard"]:
            hw = " ".join(soundalike.words(str(h)))
            if hw and f" {hw} " in said:
                out.append(Match(hw, Entry(name, f"{kind}, {LEARNED}", name), LEARNED_SCORE))
                break
    return out


# His Spotify songs and artists (2026-11-18 10:45: 663 entries next to ~230) brought
# plain-English titles ("Like That", "Life Is Good", "Drive", "I KNOW ?") and near
# misses ("running around" ~ Kendrick Lamar's "reincarnated", 0.846) into ordinary talk:
# 10 of 24 talk lines and 6 of his 133 logged hearings gained one. So a song or an
# artist only counts when the same hearing talks about music (MUSIC_CUE: "play",
# "song", "Spotify", "gaana", "chala do"...), and a near miss needs MUSIC_MATCH. (Even
# a title said alone doesn't: "money trees", "I feel it coming" are talk too. The
# ElevenLabs library still has every song.)
MUSIC_MATCH = 0.86
MUSIC_CUE = re.compile(
    r"\b(?:play|plays|played|playing|place|put on|song|songs|music|track|tracks|album|"
    r"playlist|spotify|listen|listening|sing|singer|rapper|artist|remix|lyrics|liked|"
    r"shuffle|queue|gaana|gaane|gana|gane|geet|chala|chalao|chalado|laga|lagao|lagado|"
    r"baja|bajao|sunao|sunado)\b", re.I)


def is_music(e: Entry) -> bool:
    return e.kind == "artist" or e.kind.startswith("song")


def _lev_within(a: str, b: str, k: int) -> int:
    """Levenshtein distance of a and b when it is at most k, else k + 1; only the band
    |i - j| <= k is worked out and it stops as soon as a row is all over k (same answer
    as soundalike._lev up to k, a fraction of the work)."""
    if a == b:
        return 0
    la, lb = len(a), len(b)
    if k < 0 or abs(la - lb) > k:
        return k + 1
    if not la or not lb:
        return max(la, lb)
    big = k + 1
    prev = list(range(lb + 1))
    for i in range(1, la + 1):
        ca = a[i - 1]
        cur = [i] + [big] * lb
        for j in range(max(1, i - k), min(lb, i + k) + 1):
            v = prev[j - 1] + (ca != b[j - 1])
            if prev[j] + 1 < v:
                v = prev[j] + 1
            if cur[j - 1] + 1 < v:
                v = cur[j - 1] + 1
            cur[j] = v if v < big else big
        if min(cur) > k:
            return big
        prev = cur
    return prev[lb] if prev[lb] <= k else big


def matches(text: str, ents: list[Entry], threshold: float = MATCH,
            min_code: int = MIN_CODE) -> list[Match]:
    """Runs of words in `text` that sound like a dictionary entry, best first, at most
    one per entry. Never: an entry with a short sound code (KSI, NDL: too many words
    share them), or a run made only of ordinary words unless it is spelled like the
    entry ("let's get out" is not "Let's Game It Out"); a song or an artist only when
    the text talks about music (MUSIC_CUE)."""
    if not text or not ents:
        return []
    key = (text, threshold, min_code, id(ents), len(ents))
    with _lock:
        hit = _match_cache.get(key)
    if hit is not None:
        return list(hit)
    text = numbers_as_words(text)
    tw = soundalike.words(text)
    if not tw:
        return []
    wins = _Windows(text)
    joined_tw = f" {' '.join(tw)} "
    music_talk = bool(MUSIC_CUE.search(text))
    found: list[Match] = []
    for e in ents:
        code, ew_list, ejoined = _entry_parts(e)
        music = is_music(e)
        if music and not music_talk:
            continue               # "I like that" is not Future's "Like That"
        short = len(code) < min_code
        if short and len(ejoined) < SHORT_LETTERS:
            # Very short names only when said exactly ("Fitz", "KSI").
            if ew_list and f" {' '.join(ew_list)} " in joined_tw and \
                    not _common_only(ew_list):
                found.append(Match(e.spoken, e, 1.0))
            continue
        need = max(threshold, SHORT_MATCH) if short else threshold
        if music:
            need = max(need, MUSIC_MATCH)
        heard, s = wins.best(code, ejoined, max(1, len(ew_list)), need)
        if s < need or not heard:
            continue
        hw = soundalike.words(heard)
        if "".join(hw) != ejoined:
            if len(hw) < len(ew_list) and s < FEWER_WORDS:
                continue           # "current" is not "Carry Minati"
            if music and MUSIC_CUE.search(heard):
                continue           # "play my liked songs" is not Lil Keed
            ew = set(ew_list)
            # Talk around a name: a run that starts on a command or filler word, or
            # ends on a small function word, the name doesn't have ("play Modern" is
            # not "PolyMatter", "Final is" not "THE FINALS"), or is only ordinary words.
            if _common_only(hw) or (hw[0] in START_WORDS and hw[0] not in ew) or \
                    (hw[-1] in END_WORDS and hw[-1] not in ew):
                continue
        found.append(Match(heard, e, round(s, 3)))
    found.sort(key=lambda m: -m.score)
    with _lock:
        if len(_match_cache) > 256:
            _match_cache.clear()
        _match_cache[key] = tuple(found)
    return found


_match_cache: dict = {}
_part_cache: dict = {}


def _entry_parts(e: Entry) -> tuple[str, list[str], str]:
    p = _part_cache.get(e.spoken)
    if p is None:
        ws = soundalike.words(e.spoken)
        p = (soundalike.code(e.spoken), ws, "".join(ws))
        if len(_part_cache) > 50_000:
            _part_cache.clear()
        _part_cache[e.spoken] = p
    return p


class _Windows:
    """The runs of words of one hearing, their sound codes worked out once, and the
    best-scoring run for an entry: soundalike.best_window's answer and score, with the
    runs that can't reach the threshold skipped before the slow spelling check."""

    def __init__(self, text: str):
        tw = (text or "").split()
        self.clean = [w for w in (re.sub(r"^[^\w']+|[^\w']+$", "", w) for w in tw) if w]
        self._c: dict = {}

    def _part(self, i: int, size: int):
        k = (i, size)
        v = self._c.get(k)
        if v is None:
            part = " ".join(self.clean[i:i + size])
            v = (part, soundalike.code(part), "".join(soundalike.words(part)))
            self._c[k] = v
        return v

    def best(self, ecode: str, ejoined: str, n: int, need: float,
             extra: int = 1) -> tuple[str, float]:
        import difflib
        best, best_s = "", 0.0
        L = len(self.clean)
        for size in range(max(1, n - extra), n + extra + 1):
            for i in range(0, max(0, L - size) + 1):
                part, pc, pj = self._part(i, size)
                if not part or not pc or not ecode:
                    continue
                m = max(len(pc), len(ecode))
                w = 0.45 if min(len(pc), len(ecode)) <= 3 else 0.65
                floor = max(need, best_s)
                # Even a perfect spelling can't lift a code this far off past the bar.
                if w * (1 - abs(len(pc) - len(ecode)) / m) + (1 - w) < floor:
                    continue
                # The most sound edits that can still reach the bar: only those are
                # worked out exactly (2026-11-18: 3.7x the entries with his songs).
                k = int(m * (1 - (floor - (1 - w)) / w) + 1e-9)
                d = _lev_within(pc, ecode, k)
                if d > k:
                    continue
                sound = 1.0 - d / m
                if w * sound + (1 - w) < floor:
                    continue
                spell = difflib.SequenceMatcher(None, pj, ejoined).ratio()
                s = w * sound + (1 - w) * spell
                if s > best_s:
                    best, best_s = part, s
        return best, best_s


def candidates(hearings: Iterable[str], names: Iterable[str] = (), limit: int = 6,
               threshold: float = MATCH, data: dict | None = None) -> list[Match]:
    """The closest entries over all hearings (each entry once, its best match), for the
    brain and the Whisper prompt. A name that is already spelled right in a hearing
    still counts (the brain then knows what it is)."""
    ents = entries(data, names)
    best: dict[str, Match] = {}
    for h in hearings:
        for m in matches(h or "", ents, threshold):
            if m.entry.kind == "app" and m.score >= 1.0 and \
                    m.heard.lower() in (h or "").lower():
                continue           # "YouTube" said plainly: the brain knows its apps
            k = m.entry.name.lower()
            if k not in best or m.score > best[k].score:
                best[k] = m
        for m in heard_as(h or "", data):     # his mishearings learnt from his logs
            k = m.entry.name.lower()
            if k not in best:
                best[k] = m
    out = sorted(best.values(), key=lambda m: -m.score)
    # Several entries on the same heard words: keep the best few of them only.
    return out[:limit]


def prompt_line(found: list[Match]) -> str:
    """The brain's line: the dictionary entries that sound like what was heard."""
    if not found:
        return ""
    parts = [f'{m.entry.name} ({m.entry.kind}; heard as "{m.heard}")' for m in found]
    return ("Names from the user's own dictionary (his YouTube subscriptions, his "
            "Spotify songs and artists, names he said before) that sound like words "
            "heard; speech-to-text often mishears these, so use the dictionary's spelling "
            "when a hearing sounds like one, and ignore them when it doesn't: "
            + "; ".join(parts) + ".")


def rewrite(text: str, ents: list[Entry], threshold: float = MATCH) -> tuple[str, list[Match]]:
    """The hearing with each misheard name written the dictionary's way ("search
    YouTube for angry change highlights" -> "... Angry Ginge highlights"), and what was
    changed. Words a better match (or a name already spelled right) covers are left
    alone (2026-11-18: "play juice world" became "play juicy WRLD": Juice WRLD, then
    a channel "juicy" rewrote its first word)."""
    if not text:
        return text, []
    text = split_glued(text, ents)      # "OpenSportify" -> "Open Sportify"
    found = matches(text, ents, threshold)
    # Words that already are an entry (a name spelled his own way) stay as they are,
    # even when another entry sounds alike ("Seedhe Maut").
    exact = {"".join(soundalike.words(m.heard)) for m in found
             if soundalike.same_spelling(m.heard, m.entry.name)
             or soundalike.same_spelling(m.heard, m.entry.spoken)}
    plan: list[tuple[Match, str, bool]] = []          # (match, pattern, rewrite it?)
    for m in found:
        keep = (soundalike.same_spelling(m.heard, m.entry.name) or
                soundalike.same_spelling(m.heard, m.entry.spoken)) and \
            m.heard.lower() in text.lower()              # already the dictionary's way
        if "".join(soundalike.words(m.heard)) in exact and not keep and not (
                soundalike.same_spelling(m.heard, m.entry.name) or
                soundalike.same_spelling(m.heard, m.entry.spoken)):
            keep = True
        pat = r"(?<![\w'])" + r"[\s,.!?'\-]+".join(
            re.escape(w) for w in m.heard.split()) + r"(?![\w])"
        plan.append((m, pat, not keep))
    base = text
    if any(go and not re.search(p, text, re.I) and
           re.search(p, numbers_as_words(text), re.I) for _, p, go in plan):
        base = numbers_as_words(text)   # heard with a number word: "11 labs"
    taken: list[tuple[int, int, Match | None]] = []
    for m, pat, go in plan:             # best first; a span once taken stays
        hit = re.search(pat, base, re.I)
        if not hit:
            continue
        s, e = hit.span()
        if any(s < e2 and s2 < e for s2, e2, _ in taken):
            continue
        taken.append((s, e, m if go else None))
    out = base
    for s, e, m in sorted(taken, key=lambda x: -x[0]):
        if m is not None:
            out = out[:s] + m.entry.name + out[e:]
    done = [m for _, _, m in taken if m is not None]
    return (out if done else text), done


# ---- which hearing names a thing that is really here (28 Dec 2026) ---------------------
# "Open brief." / "Open race." / "Open bra": three hearings, three words, and no app of that
# name; together they sound like Brave. An order that opens or moves something, and names
# nothing known, is compared with the real names. Only such orders, and only when what comes
# out is one this PC can do by itself (_can_do): never one that closes, sends or deletes.
_NAMES_ONE = re.compile(
    r"^(?P<verb>(?:(?:please|now|okay|ok|and|so|yes)\W+)*(?:open(?: up)?|launch|bring up|shift|move|"
    r"(?:go|switch)(?: back| over)? to)) (?P<the>the |my )?(?P<name>.+?)"
    r"(?P<rest>(?: (?:app|window))?(?: (?:in|on|to|into|onto) .+)?)[.!?]*$", re.I)
_SURE = 0.6                   # the mean of three different hearings: brief / race / bra ~ Brave 0.62
_AHEAD = 0.2                  # ... and so far before the next name
_ALIKE = 0.5                  # another hearing's name for the same sound: "your box" / "jukebox"


def _can_do(text: str) -> bool:
    """Does the PC do this by itself, and is it only opening or moving something?"""
    from . import extras, quicklane
    tool, args = quicklane.decide(quicklane._IN_BROWSER.sub("", quicklane._norm(text))) or extras.match(text) or ("", None)
    return tool == "open_app" or tool == "window" and (args or {}).get("action") in ("move", "front") or \
        tool == "phone_scene" and str((args or {}).get("state")).lower() == "on"


def settle(text: str, others: Iterable[str], names: Iterable[str]) -> str:
    """The order in `text`, with the real name (names: the apps on this PC) that his hearings point to.
    Unchanged when it is an order already, or when two names fit alike."""
    from . import extras, quicklane, turn
    whole = split_glued(text).strip()
    here = _NAMES_ONE.match(whole)
    orders = [m for m in (_NAMES_ONE.match(split_glued(t or "").strip()) for t in others) if m]
    if not orders or quicklane.decide(whole) or extras.match(whole) or _can_do(whole):
        return text
    for m in orders:                          # another hearing has it whole
        if here:
            like = soundalike.score(here["name"], m["name"]) >= _ALIKE and \
                not set(soundalike.words(m["name"])) <= set(soundalike.words(here["name"]))
        else:                                 # "OpenAI in ...", or an order in other letters: two hearings must say so
            like = len(orders) > 1 and (not soundalike.words(whole) or soundalike.score(whole, m.string) >= _ALIKE)
        if like and not turn.one_sided(text, m.string) and not soundalike.differs(text, m.string) and \
                not soundalike.same_spelling(text, m.string) and _can_do(m.string):
            return m.string
    said = [m["name"] for m in (here, *orders) if m]
    if here is None or len({soundalike.code(s) for s in said}) < 3:
        return text                           # two agree: that is what he said
    near = sorted(((sum(soundalike.score(s, n) for s in said) / len(said), n) for n in names), reverse=True)[:2]
    if not near or near[0][0] < _SURE or len(near) > 1 and near[0][0] - near[1][0] < _AHEAD:
        return text
    new = f"{here['verb']} {near[0][1]}{here['rest']}"
    return new if _can_do(new) else text


def misheard(found: list[Match]) -> list[Match]:
    """The matches whose heard words are not already the entry's spelling."""
    return [m for m in found if not soundalike.same_spelling(m.heard, m.entry.spoken)
            and not soundalike.same_spelling(m.heard, m.entry.name)]


def whisper_prompt(found: list[Match], limit: int = 3) -> str:
    """A short prompt for Whisper's second pass: only the closest few names that look
    misheard ("" = no second pass). Not the learnt mishearings: better_second can't
    judge them, so a second pass for them would only cost time."""
    names = [m for m in misheard(found) if not m.entry.kind.endswith(LEARNED)]
    return ", ".join(m.entry.name for m in names[:limit])


def _vcfg(cfg: dict | None) -> dict:
    try:
        return dict((cfg or {}).get("stt", {}).get("vocab", {}) or {})
    except AttributeError:
        return {}


def memory_names(memory) -> list[str]:
    try:
        return list(memory.known_names()) if memory is not None and hasattr(
            memory, "known_names") else []
    except Exception:
        return []


# Parakeet v3's hotwords (2026-12-25): his apps and the names he has said, not the whole
# dictionary. Measured on 303 of his clips: 51, 401 and 921 names did equally well (the long
# list costs 16 ms a command), and 2.0 instead of 1.5 made up more names (4.0 made up 140).
HOTWORD_SCORE = 1.5
HOTWORD_CHARS, HOTWORD_WORDS = (3, 30), 4


def hotwords(names: Iterable[str], pieces: set[str]) -> tuple[str, int, int]:
    """(sherpa-onnx's hotword string, names in it, names left out). Every name is checked by
    itself: one the model cannot spell (a letter that is not among its `pieces`) makes
    sherpa-onnx drop the whole list without an error."""
    good: dict[str, str] = {}
    bad = 0
    for n in [*APP_NAMES, *LIBRARY_APPS, *names]:
        n = " ".join(re.sub(r"[/:|()\[\]]+", " ", str(n).replace("&", " and ")).split())
        if HOTWORD_CHARS[0] <= len(n) <= HOTWORD_CHARS[1] and len(n.split()) <= HOTWORD_WORDS \
                and n.isascii() and all(c in pieces for c in n.replace(" ", "")):
            good.setdefault(n.lower(), n)
        else:
            bad += 1
    return "/".join(f"{n} :{HOTWORD_SCORE}" for n in good.values()), len(good), bad


def better_second(first: str, again: str, prompt: str, ents: list[Entry]) -> bool:
    """Keep Whisper's prompted second hearing only when it is a hearing (not the
    prompt read back) and one of the prompted names now sounds closer in it than in the
    first ("and open whisper flow" -> "and openPrFlo" was worse: 2026-11-18 batch 1)."""
    if not again or soundalike.same_spelling(again, prompt):
        return False
    want = {n.strip().lower() for n in prompt.split(",") if n.strip()}

    def best(t: str) -> float:
        return max((m.score for m in matches(t, ents) if m.entry.name.lower() in want),
                   default=0.0)
    return best(again) > best(first)


def second_pass(wh, audio, text: str, memory=None, cfg: dict | None = None
                ) -> tuple[str, str]:
    """Local Whisper's second English pass: when the first hearing has words that sound
    like a dictionary name but aren't spelled like it, hear the clip again with only the
    closest few names as the prompt (measured 2026-11-18 on his 40 lines: 43.3% -> 41.4%
    words wrong; none of his ordinary sentences got one). Returns (text, prompt); prompt
    "" = no second pass (the first text back). Never raises."""
    try:
        if not _enabled or not text or not _vcfg(cfg).get("whisper_second_pass", True):
            return text, ""
        names = memory_names(memory)
        prompt = whisper_prompt(candidates([text], names))
        if not prompt:
            return text, ""
        again = str(wh.transcribe(audio, timeout=float(
            _vcfg(cfg).get("second_pass_timeout", 1.0)), prompt=prompt) or "").strip()
        from .whisper import looks_made_up
        if looks_made_up(again) or not better_second(text, again, prompt,
                                                     entries(None, names)):
            log.info("vocab: Whisper's second pass [%s] %r kept out", prompt, again)
            return text, ""
        log.info("vocab: Whisper heard %r, again with [%s]: %r", text, prompt, again)
        return again, prompt
    except Exception:
        log.debug("vocab: no second pass", exc_info=True)
        return text, ""
