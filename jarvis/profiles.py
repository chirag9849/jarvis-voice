"""The "Who's watching?" profile picker on Netflix, Prime Video and JioHotstar.

Design note: "it always gets stuck on the 'Which profile to choose?' page.
It should instantly ask me which profile to choose, and I can say, 'Profile 1, 2, 3, 4,
5,' and it can choose quickly. Or a better way would be to just pre-record what profile I
am choosing, and if I ever want to change my default profile setting, I can just tell it
to Jarvis directly." (13:06: "play Mockingjay Part 1" opened Netflix's search, the page
asked who's watching and the eyes stopped with PROFILE.)

A saved default per site (data/profiles.json): the name as the page shows it, or its place from the left. The small
agent reads it (lab/look.py) when a page asks "Who's watching?"; with none saved it asks him. Fixed phrases, no model:
"set my Netflix profile to Arjun", "use profile 2 on Netflix", "change my default Netflix profile", "what's my Netflix
profile", the same for Prime Video and Hotstar. A Kids profile is never saved. Off until enable() (extras.enable_all).
"""
from __future__ import annotations

import json
import logging
import re
import threading
import time
from pathlib import Path

log = logging.getLogger("jarvis")

SITES = {"netflix": "Netflix", "prime": "Prime Video", "hotstar": "JioHotstar"}
MAX_PLACE = 8

# ---- the saved defaults ---------------------------------------------------------------

class Store:
    """site -> {"name": as the page shows it, "place": 1-5 or None, "set": when}."""

    def __init__(self, path: Path | None = None):
        self.path = path
        self.data: dict = {}
        self._lock = threading.Lock()

    def load(self) -> None:
        if self.path is None:
            return
        try:
            raw = json.loads(self.path.read_text(encoding="utf-8"))
            self.data = {k: dict(v) for k, v in raw.items()
                         if k in SITES and isinstance(v, dict)} if isinstance(raw, dict) else {}
        except FileNotFoundError:
            self.data = {}
        except Exception as e:
            log.warning("profiles: %s isn't readable (%s); starting empty", self.path,
                        e.__class__.__name__)
            self.data = {}

    def get(self, site: str) -> dict | None:
        d = self.data.get(site)
        if not isinstance(d, dict):
            return None
        name = str(d.get("name") or "").strip()
        place = d.get("place")
        place = place if _place_ok(place) else None
        if not name and place is None:
            return None
        return {"name": name, "place": place}

    def put(self, site: str, name: str = "", place: int | None = None) -> None:
        with self._lock:
            self.data[site] = {"name": " ".join(str(name or "").split()),
                               "place": place if isinstance(place, int) else None,
                               "set": time.strftime("%Y-%m-%d %H:%M")}
            self._save()
        log.info("profiles: %s default -> %r (place %s)", site, name, place)

    def clear(self, site: str) -> None:
        with self._lock:
            self.data.pop(site, None)
            self._save()
        log.info("profiles: %s default cleared", site)

    def _save(self) -> None:
        if self.path is None:
            return
        try:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            tmp = self.path.with_suffix(".tmp")
            tmp.write_text(json.dumps(self.data, indent=2, ensure_ascii=False),
                           encoding="utf-8")
            tmp.replace(self.path)
        except Exception:
            log.info("profiles: couldn't save %s", self.path, exc_info=True)


STORE = Store()                 # in memory only until enable() points it at data/


def _place_ok(place) -> bool:
    """1 to MAX_PLACE from the left, or -1 = the last one."""
    return isinstance(place, int) and not isinstance(place, bool) and \
        (place == -1 or 1 <= place <= MAX_PLACE)


def describe(site: str, d: dict | None) -> str:
    """"Arjun (profile 1)" / "Arjun" / "profile 2" / "the last profile"."""
    if not d:
        return ""
    name, place = d.get("name") or "", d.get("place")
    where = "the last profile" if place == -1 else f"profile {place}"
    if name and place:
        return f"{name} ({where})"
    return name or where


def _norm(text: str) -> str:
    t = str(text or "").lower().replace("’", "'").replace("‘", "'")
    t = re.sub(r"[^a-z0-9' +]+", " ", t)
    return " ".join(t.split())


_KIDS = re.compile(r"\b(?:kids?|children|child|junior|little ones)\b")


# ---- more ways to read a hard page (pure: tests feed made-up pictures) ---------------------

# ---- the real world -------------------------------------------------------------------

_ON = False
DEFAULTS = {"auto_pick": True}      # false: never click the saved one (the old message)
_CFG: dict = dict(DEFAULTS)


# ---- his answer to "Which profile?" ---------------------------------------------------

_NUM = {}
for _n, _ws in {1: "1 one first 1st ek pehla pahla pehli pahli pehle",
                2: "2 two second 2nd do doosra dusra doosri dusri doosre dusre",
                3: "3 three third 3rd teen tisra teesra tisri teesri teesre",
                4: "4 four fourth 4th char chaar chautha chauthi chauthe",
                5: "5 five fifth 5th paanch panch paanchva panchva paanchvi panchvi",
                6: "6 six sixth 6th chhe chheh", 7: "7 seven seventh 7th saat",
                8: "8 eight eighth 8th aath"}.items():
    for _w in _ws.split():
        _NUM[_w] = _n
_LAST = {"last", "aakhri", "akhri", "aakhiri"}
# "to" / "too": "two" misheard, only when no profile name is that close ("Tom").
_NUM_LOOSE = {"to": 2, "too": 2}
# Words that never name a profile ("use another profile", "set it to me"): Claude decides.
_WHO_STOP = {"another", "different", "right", "main", "same", "own", "your", "me", "mine",
             "it", "new", "other", "this", "that", "his", "her", "their", "our", "myself",
             "default", "usual", "correct", "wrong", "any", "some", "which", "what"}
# "one" is no filler: "One." / "profile one" is place 1; "the second one" drops it below.
_FILLER = {"profile", "profiles", "number", "no", "the", "wala", "wali", "vala",
           "vali", "wale", "option", "please", "jarvis", "my", "a", "pick", "choose",
           "select", "use", "click", "open", "go", "with", "it's", "its", "it", "is",
           "that", "on", "for", "in", "pe", "par", "karo", "kar", "lo", "chuno", "le",
           "hai", "that's", "thats", "ok", "okay", "uh", "um", "yes", "yeah", "just",
           "and", "of", "them", "me", "from", "left", "top", "row", "ka", "ki", "ke"}
_CANCEL = re.compile(r"^(?:never ?mind|cancel|nothing|no|nope|leave it|forget it|none|"
                     r"nahi|kuch nahi|rehne do|stop|terminate)$")
_COMMAND = re.compile(r"^(?:pause|stop|close|exit|quit|turn|set|switch|mute|unmute|volume|"
                      r"next|previous|skip|go back|minimize|maximize|full ?screen|shut|"
                      r"launch|search|what|who|when|where|why|how|play|resume|type|send)\b")
_NEXT_TIME = re.compile(r"\b(?:next time|ask me|later|baad mein|no default)\b")


def _site_words_rx() -> str:
    return "|".join(_SITE_WORDS.values())


def parse_choice(text: str):
    """("place", n) (-1 = the last), ("name", words as said), "" for never mind, or None
    when the words aren't an answer (they then run as a new command)."""
    from .commands import normalize
    t = normalize(text or "")
    if not t:
        return None
    if _CANCEL.match(t):
        return ""
    has_profile = bool(re.search(r"\bprofile\b", t))
    if _COMMAND.match(t) and not has_profile:
        return None
    t = re.sub(rf"\b(?:{_site_words_rx()})\b", " ", t)
    t = re.sub(r"\b(?:kar do|kar dijiye|kardo|wala profile|wali profile)\b", " ", t)
    t = re.sub(r"'s\b", "", t)
    tokens = re.findall(r"[a-z0-9']+", t)
    words = _strip_one([w for w in tokens if w not in _FILLER])
    if not words:
        return None
    if len(words) == 1 and words[0] in _NUM:
        if words[0] == "do" and set(tokens) & {"it", "this", "that"}:
            return None                                  # "do it": not Hindi "two"
        return "place", _NUM[words[0]]
    if len(words) == 1 and words[0] in _LAST:
        return "place", -1
    if len(words) > 3:
        return None
    said = " ".join(words)
    loose = _NUM_LOOSE.get(said)
    if loose:
        return "place", loose
    if set(words) & _WHO_STOP:
        return None
    return "name", _as_said(text, said)


def _strip_one(words: list[str]) -> list[str]:
    """"the second one" -> second; a lone "one" stays (place 1)."""
    return words[:-1] if len(words) > 1 and words[-1] == "one" else words


def _as_said(text: str, words: str) -> str:
    """The name in his hearing's own letters ("Arjun"), not the lower case."""
    parts = re.findall(r"[a-z0-9]+", words)
    if not parts:
        return words
    m = re.search(r"\b" + r"\W+".join(re.escape(p) for p in parts) + r"\b", text or "", re.I)
    return m.group(0) if m else words.title()


# ---- his words (a feature module: jarvis.extras) ------------------------------------------

ACTIONS = frozenset({"stream_profile"})

_SITE_WORDS = {
    "netflix": r"(?:netflix|net flix|netflex)",
    "prime": r"(?:amazon prime video|amazon prime|prime video|primevideo|amazon video|prime)",
    "hotstar": r"(?:jio ?hotstar|disney plus hotstar|disney\+? ?hotstar|hot star|hotstar)",
}
_DEF = r"(?:(?:my|the) )?(?:default )?"
_RX_SRC = [
    ("set", rf"^(?:set|make|change|switch|update) {_DEF}<S> profile (?:to|as|into) (?P<who>.+)$"),
    ("set", rf"^{_DEF}<S> profile (?:is|should be|will be) (?P<who>.+)$"),
    ("set", r"^(?:always )?(?:use|pick|choose|select) (?P<who>.*?\bprofile\b.*?|"
            r"profile .+?) (?:on|for|in) <S>(?: from now on| by default| always)?$"),
    ("set", r"^(?:make|set) (?P<who>.+?) (?:as )?(?:my |the )?(?:default )?<S> profile$"),
    ("set", r"^(?:make|set) (?P<who>.+?) (?:as )?(?:my |the )?default profile (?:on|for|in) "
            r"<S>$"),
    ("set", r"^<S> (?:pe|par|mein|me) (?P<who>.*?\bprofile\b.*?) (?:use karo|lagao|rakho|"
            r"set karo|chuno)$"),
    ("change", rf"^(?:change|reset|switch|update|pick|choose) {_DEF}<S> profile(?: again)?$"),
    ("change", r"^(?:change|switch) (?:the |my )?(?:default )?profile (?:on|for|in) <S>$"),
    ("clear", rf"^(?:forget|clear|unset) {_DEF}<S> profile$"),
    ("show", rf"^(?:what|which)(?:'s| is) {_DEF}<S> profile$"),
    ("show", r"^which profile (?:do you|will you|are you going to) (?:use|pick|choose) "
             r"(?:on|for|in) <S>$"),
    ("show", r"^which <S> profile (?:do you|will you|are you going to) (?:use|pick|choose)$"),
]
_RX = [(op, site, re.compile(src.replace("<S>", w)))
       for op, src in _RX_SRC for site, w in _SITE_WORDS.items()]


def _who(text: str, raw: str):
    """(name, place) from the words naming the profile, else None."""
    raw = re.sub(r"\s+(?:from now on|by default|always)$", "", raw.strip())
    raw = re.sub(r"'s\b", "", raw)
    words = _strip_one([w for w in re.findall(r"[a-z0-9']+", raw)
                        if w not in {"profile", "number", "no", "the", "wala", "wali", "vala",
                                     "vali", "my", "a", "option"}])
    if not words or len(words) > 3 or set(words) & _WHO_STOP:
        return None             # "use another profile", "set it to me": Claude decides
    if len(words) == 1 and words[0] in _NUM:
        return "", _NUM[words[0]]
    if len(words) == 1 and words[0] in _LAST:
        return "", -1
    if len(words) == 1 and words[0] in _NUM_LOOSE:
        return "", _NUM_LOOSE[words[0]]
    return _as_said(text, " ".join(words)), None


def parse(text: str | None):
    """("stream_profile", {site, op, name, place}) for a whole request about the saved
    profile, else None."""
    from .commands import normalize
    t = normalize(text or "")
    if not t or "profile" not in t:
        return None
    # "Remember to always pick the third profile in Netflix" (2026-11-23 22:32) was saved
    # as a note only Claude reads, and Netflix kept asking (design note: "the thing I
    # ask it to save, it doesn't save"): the same words set the default.
    t = re.sub(r"^(?:(?:remember|note|keep in mind|yaad rakho|yaad rakhna)\s+(?:to\s+|that\s+)?|"
               r"from now on\s+|in future\s+)+", "", t).strip()
    t = re.sub(r"\s+(?:from now on|every time|each time|by default|always)$", "", t)
    if t.startswith("to "):
        t = t[3:]
    for op, site, rx in _RX:
        m = rx.match(t)
        if not m:
            continue
        args = {"site": site, "op": op, "name": "", "place": None}
        if op == "set":
            who = _who(text or "", m.group("who"))
            if who is None:
                continue
            args["name"], args["place"] = who
        return "stream_profile", args
    return None


def match(text: str, alt: str | None = None):
    """Fixed phrases before Claude. A second hearing that says a different request
    (another site or op): Claude decides."""
    got = parse(text)
    if got is None:
        return None
    if alt and alt.strip():
        other = parse(alt)
        if other is not None:
            if (got[1]["site"], got[1]["op"]) != (other[1]["site"], other[1]["op"]):
                return None
        else:
            from .extras import close_hearings
            if not close_hearings(text, alt):
                return None
    return got


def asks(text: str):
    return parse(text)


def enable(settings: dict | None = None) -> None:
    """The app turns it on (jarvis.extras.enable_all): data/profiles.json."""
    global _ON, _CFG
    _CFG = {**DEFAULTS, **(settings or {})}
    from .config import DATA_DIR
    STORE.path = Path(DATA_DIR) / "profiles.json"
    STORE.load()
    _ON = True


def disable() -> None:
    global _ON
    _ON = False


def _set(site: str, name: str, place) -> str:
    if name and _KIDS.search(_norm(name)):
        return "I don't pick Kids profiles; pick that one yourself."
    STORE.put(site, name, place)
    who = describe(site, STORE.get(site))
    return f"OK. On {SITES[site]} I'll pick {who} when it asks who's watching."


def _change(site: str):
    from .tools import Question
    now = STORE.get(site)
    q = f"Which {SITES[site]} profile should I use? Say its name or number."
    if now:
        q = f"I use {describe(site, now)} on {SITES[site]} now. " + q

    def on_answer(text: str):
        from .commands import normalize
        if _NEXT_TIME.search(normalize(text or "")):
            STORE.clear(site)
            return f"OK. Next time {SITES[site]} asks who's watching, I'll ask you."
        choice = parse_choice(text)
        if choice is None:
            return None
        if choice == "":
            return ""
        kind, val = choice
        return _set(site, val if kind == "name" else "", val if kind == "place" else None)

    return Question(q, on_answer)


def plan(name: str, args: dict | None):
    if name not in ACTIONS:
        return None
    from . import tools as T
    args = dict(args or {})
    site = str(args.get("site") or "")
    op = str(args.get("op") or "show")
    if site not in SITES:
        raise T.ToolError("Which site: Netflix, Prime Video or JioHotstar?")
    label = f"{SITES[site]}  ·  profile"
    if not _ON:
        return T.Plan(label, lambda: "Profiles aren't set up yet. Try again in a moment.")
    if op == "set":
        place = args.get("place")
        place = place if _place_ok(place) else None
        nm = " ".join(str(args.get("name") or "").split())
        if not nm and place is None:
            return T.Plan(label, lambda: _change(site))
        return T.Plan(label, lambda: _set(site, nm, place))
    if op == "clear":
        def clear():
            STORE.clear(site)
            return f"OK. Next time {SITES[site]} asks who's watching, I'll ask you."
        return T.Plan(label, clear)
    if op == "change":
        return T.Plan(label, lambda: _change(site))

    def show():
        d = STORE.get(site)
        if not d:
            return (f"No {SITES[site]} profile is saved. I'll ask you the next time it asks "
                    "who's watching.")
        return f"On {SITES[site]} I pick {describe(site, d)} when it asks who's watching."
    return T.Plan(label, show)


COMMANDS = [
    {"bucket": "videos", "action": "stream_profile",
     "say": ["set my Netflix profile to Arjun", "use profile 2 on Netflix",
             "set my Prime Video profile to Arjun", "make Arjun my default Hotstar profile"],
     "does": "Saves the profile Jarvis picks when Netflix, Prime Video or JioHotstar asks "
             "who's watching. With none saved, Jarvis asks you once and remembers it.",
     "notes": ["fixed phrase", "remembered", "Hindi works"]},
    {"bucket": "videos", "action": "stream_profile",
     "say": ["change my default Netflix profile", "change my Prime Video profile",
             "forget my Hotstar profile"],
     "does": "Asks which profile to use from now on (say 'next time' to be asked when the "
             "site asks), or forgets the saved one.",
     "notes": ["fixed phrase"]},
    {"bucket": "videos", "action": "stream_profile",
     "say": ["what's my Netflix profile", "what's my Hotstar profile"],
     "does": "Says which profile Jarvis picks on that site.",
     "notes": ["fixed phrase", "box only, never read aloud"]},
]
