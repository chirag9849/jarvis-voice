"""What Jarvis remembers.

Long-term memory is one JSON file (data/memory.json) you can open and edit:
  facts     free-text things you told it ("my movies are on the F drive")
  contacts  name -> WhatsApp number
  places    name -> folder or file path ("thesis folder" -> E:\\...\\Thesis)
  shows     Netflix title -> direct URL, learned as you watch

  recent    the last 10 commands and what Jarvis did, kept across restarts so
            follow-ups like "open that again" make sense
  last_video  the last video opened from the drives, for "play the next episode"
  last_video_at  when, to compare with VLC's own recent list
  last_show  the Netflix show that last played, for a plain "play Netflix"
"""
from __future__ import annotations

import difflib
import json
import re
import logging
import shutil
import threading
import time
from collections import deque
from pathlib import Path

from . import titlemask
from .config import DATA_DIR

log = logging.getLogger("jarvis")
# Words in "forget the rule about X" that aren't X.
_FORGET_FILLER = {"forget", "the", "that", "this", "rule", "rules", "about", "a", "an", "my", "last", "one", "new", "newest", "latest", "please", "jarvis", "hey", "remove", "drop", "undo", "it", "you", "taught", "i", "told", "learned"}
# Words nearly every rule has: they never say which one he means.
_FORGET_SMALL = set("for when where which what if in on at to of is are be was and or say "
                    "said open play use with from always never not do don't".split())
# His taught rules as last loaded / changed (Memory._publish_rules).
TAUGHT: list[str] = []
EMPTY = {"facts": [], "rules": [], "contacts": {}, "places": {}, "shows": {}, "devices": {}, "recent": [],
         "last_video": "", "last_video_at": 0.0, "last_show": {}, "names": []}
MAX_NAMES = 40
SHOW_DAYS = 14           # "play Netflix" carries on a show this recent (2026-12-25)


def _norm(name: str) -> str:
    return " ".join(name.lower().replace("'s", "").split())


def _fuzzy(name: str, table: dict) -> str | None:
    if not table:
        return None
    key = _norm(name)
    norm = {_norm(k): k for k in table}
    if key in norm:
        return table[norm[key]]
    for k, original in norm.items():
        if key and (key in k or k in key):
            return table[original]
    hit = difflib.get_close_matches(key, list(norm), n=1, cutoff=0.75)
    return table[norm[hit[0]]] if hit else None


def _person(name: str) -> list[str]:
    """The words of a person's name as said: "my mom's" -> ["mom"]."""
    words = re.findall(r"[^\W_]+", re.sub(r"['’]s\b", "", str(name or "").lower()))
    while words and words[0] in ("to", "my", "the"):
        words = words[1:]
    return words


def _saved_person(name: str, table: dict) -> str | None:
    """The one saved name that is surely this person, or None. Messages are typed and sent
    into this chat, so letters in common never count (2026-12-22: with only "Riya" saved,
    "Priya" opened Riya's chat). The whole name, or words that only one saved name has."""
    said = _person(name)
    if not said:
        return None
    same = [k for k in table if _person(k) == said]
    if not same:
        same = [k for k in table if set(said) <= set(_person(k))]
    return same[0] if len(same) == 1 else None


# Words that don't change what a taught rule is about: small words, and the value it sets
# ("volume 30" -> "volume 40", "second screen" -> "first screen" is the same rule, new value).
_RULE_SMALL = set("a an the to of and please always just jarvis i me my you your it is be "
                  "should want that this do does don t not never first second third other "
                  "main left right percent".split())


def _rule_about(rule: str) -> set[str]:
    return {w for w in re.findall(r"[^\W_]+", rule.lower())
            if w not in _RULE_SMALL and not w.isdigit()}


NOT_KEPT = "I don't keep codes, passwords or card numbers, so I didn't save that"


def keeps_out(text: str, name: str = "") -> bool:
    """A code or a password, while control mode is on. Without it he asks for exactly that to be
    kept, and it is, as ever."""
    from . import passwords
    return passwords.CONTROL_ON and titlemask.secret(text, name)


class Memory:
    def __init__(self, path: Path | None = None, recent: int = 10):
        """A memory.json that can't be used never stops Jarvis from starting (stress test
        2026-11-18: one typo in the hand-edited file, or a half-written one, and Jarvis
        died before the box existed, with nothing on screen). Not JSON / not an object:
        moved aside as memory.json.bad-<time>, memory starts empty. Parts of the wrong
        kind (a list where a list of commands should be...): those parts start empty, the
        rest is kept, and a copy of his file is kept the same way. `problem` says so, for
        the box at start-up."""
        self.path = path or DATA_DIR / "memory.json"
        # Re-entrant: note() saves while holding it. A wake ending (listener / its worker)
        # can note while an old command winds down on the finish thread (a design rule).
        self._lock = threading.RLock()
        self._save_failed = False
        self._read_only = False          # his file couldn't be read: never overwrite it
        self.problem: str | None = None
        self.data = json.loads(json.dumps(EMPTY))
        loaded = self._load()
        for key in EMPTY:
            if key in loaded:
                self.data[key] = loaded[key]
        self.recent: deque[dict] = deque(self.data["recent"], maxlen=recent)
        self._publish_rules()

    def _publish_rules(self) -> None:
        """His taught rules for the after-checks (brain.has_evidence: the words a rule
        defines are a request; 2026-11-26 "Scroll" was dropped ten times though he taught
        it four times). Only his real memory file, never a test's."""
        global TAUGHT
        if self.path == DATA_DIR / "memory.json":
            TAUGHT = list(self.data.get("rules") or [])

    def _load(self) -> dict:
        """The usable parts of the file ({} if none); sets `problem` when it had to."""
        try:
            raw = self.path.read_bytes()
        except FileNotFoundError:
            return {}
        except OSError:
            log.warning("memory: couldn't read %s; not saving over it this run", self.path,
                        exc_info=True)
            self._read_only = True
            self.problem = (f"I couldn't read {self.path.name}, so I won't remember new "
                            "things until a restart.")
            return {}
        try:
            loaded = json.loads(raw.decode("utf-8-sig"))     # Notepad may add a BOM
        except ValueError:                                   # incl. UnicodeDecodeError
            loaded = None
        if not isinstance(loaded, dict):
            self._set_aside(move=True, why="isn't readable")
            return {}
        good, bad = {}, []
        for key, empty in EMPTY.items():
            if key not in loaded:
                continue
            value = loaded[key]
            if key == "recent" and isinstance(value, list):
                kept = [r for r in value if isinstance(r, dict) and
                        all(isinstance(r.get(k), str) for k in ("t", "heard", "did"))]
                if len(kept) < len(value):
                    bad.append(key)
                value = kept
            if type(value) is not type(empty):
                bad.append(key)
                continue
            good[key] = value
        if bad:
            self._set_aside(move=False, why=f"had parts I couldn't use ({', '.join(bad)})")
        return good

    def _set_aside(self, move: bool, why: str) -> None:
        """Keep his file as memory.json.bad-<time> (moved, or copied when the good parts
        stay in use), log it, and leave a note for the box."""
        bad = self.path.with_name(f"{self.path.name}.bad-{time.strftime('%Y%m%d-%H%M%S')}")
        try:
            if move:
                self.path.replace(bad)
            else:
                shutil.copy2(self.path, bad)
        except OSError:
            log.warning("memory: couldn't keep a copy of %s; not saving over it this run",
                        self.path, exc_info=True)
            self._read_only = True
            self.problem = (f"{self.path.name} {why}, and I couldn't make a copy, so I won't "
                            "change it until a restart.")
            return
        log.warning("memory: %s %s; kept it as %s and started %s", self.path.name, why,
                    bad.name, "empty" if move else "without those parts")
        self.problem = (f"{self.path.name} {why}, so I started "
                        f"{'with an empty memory' if move else 'without those parts'}. "
                        f"Your old file is {bad.name}.")

    def save(self) -> bool:
        """Never raises (it runs in the middle of commands: between pausing a video and
        turning the sound back up, before a question is shown). A file that can't be
        written (locked, disk full) is logged once; memory stays in use."""
        with self._lock:
            if self._read_only:
                return False
            try:
                self.path.parent.mkdir(parents=True, exist_ok=True)
                tmp = self.path.with_suffix(".tmp")
                # "replace": a lone surrogate in one remembered text (a broken
                # character from a window title or a Telegram message) becomes "?"
                # instead of failing every later save (hunt 2026-12-03). Valid text is
                # written exactly as before.
                tmp.write_bytes(json.dumps(self.data, indent=2, ensure_ascii=False)
                                .encode("utf-8", "replace"))
                tmp.replace(self.path)
            except Exception:
                if not self._save_failed:
                    self._save_failed = True
                    log.warning("memory: couldn't save %s (kept in memory for now)",
                                self.path, exc_info=True)
                return False
            if self._save_failed:
                self._save_failed = False
                log.info("memory: saving works again")
            return True

    # ---- long-term -----------------------------------------------------

    def remember(self, kind: str, text: str, name: str | None = None) -> str:
        """Store something. Returns a short confirmation for the overlay. In control mode a code,
        a password or a card number is not stored, and the box says so (a folder's path is no secret)."""
        at = kind == "places" and re.search(r"[\\/]", text)
        if not at and keeps_out(text, name or ""):
            return NOT_KEPT
        if kind in ("contacts", "places", "shows", "devices") and name:
            self.data[kind][name.strip()] = text.strip()
            self.save()
            return f"Saved {name.strip()}"
        fact = text.strip().rstrip(".")
        if fact and fact not in self.data["facts"]:
            self.data["facts"].append(fact)
            self.save()
        return "Got it, I'll remember that"

    MAX_RULES = 40

    def learn_rule(self, text: str) -> str:
        """A rule he taught by voice (design note: "if I explain it directly to
        Jarvis, then it learns from that automatically"). A near copy of an older rule
        replaces it (newest wording wins); the oldest go past MAX_RULES. Returns it.
        Near copy = about the same things: spelling alone made "open Netflix on the second
        screen" erase the YouTube rule without a word (2026-12-22)."""
        rule = " ".join(str(text).split()).rstrip(".")
        if not rule or keeps_out(rule):
            return ""
        with self._lock:
            about = _rule_about(rule)
            rules = [r for r in self.data["rules"] if r.lower() != rule.lower()
                     and not (about and _rule_about(r) == about)]
            rules.append(rule)
            self.data["rules"] = rules[-self.MAX_RULES:]
            self.save()
            self._publish_rules()
        return rule

    def forget_rule(self, about: str = "") -> str | None:
        """Forget the taught rule that best matches `about` (its words), or the newest one
        when `about` names nothing ("forget that rule"). Returns it, or None: also when most
        of what he named isn't in any rule (one shared "when" or "say" used to be enough,
        and a rule he still wanted went; 2026-12-22)."""
        rules = self.data["rules"]
        if not rules:
            return None
        words = {w for w in re.findall(r"[a-z0-9']+", (about or "").lower())
                 if w not in _FORGET_FILLER and w not in _FORGET_SMALL}
        if words:
            def score(r):
                have = set(re.findall(r"[a-z0-9']+", r.lower()))
                return len(words & have)
            best = max(range(len(rules)), key=lambda i: (score(rules[i]), i))
            if score(rules[best]) * 2 < len(words):
                return None
        else:
            best = len(rules) - 1
        with self._lock:
            gone = rules.pop(best)
            self.save()
            self._publish_rules()
        return gone

    def contact(self, name: str) -> str | None:
        """The saved number of exactly this person (_saved_person), or None: WhatsApp's own
        search and the screen agent's name check then find them."""
        key = _saved_person(name, self.data["contacts"])
        return self.data["contacts"][key] if key is not None else None

    def contact_name(self, name: str) -> str | None:
        """The name that number is saved under ("Riya" -> "Riya Kapoor")."""
        return _saved_person(name, self.data["contacts"])

    def place(self, name: str) -> str | None:
        return _fuzzy(name, self.data["places"])

    def show(self, title: str) -> str | None:
        return _fuzzy(title, self.data["shows"])

    # ---- short-term ----------------------------------------------------

    def note(self, heard: str, did: str) -> None:
        """Never raises (see save), and safe from several threads at once."""
        try:
            with self._lock:
                self.recent.append({"t": time.strftime("%a %d %b %H:%M"),
                                    "at": round(time.time(), 1),
                                    **titlemask.said({"heard": str(heard), "did": str(did)})})
                self.data["recent"] = list(self.recent)
                self.save()
        except Exception:
            if not self._save_failed:
                self._save_failed = True
                log.warning("memory: couldn't note %r", heard, exc_info=True)

    def set_last_video(self, path: str) -> None:
        self.data["last_video"] = path
        self.data["last_video_at"] = time.time()
        self.save()

    def set_last_show(self, title: str) -> None:
        """The Netflix show that last played; "" = the one asked for didn't."""
        self.data["last_show"] = {"title": title, "at": round(time.time())} if title else {}
        self.save()

    def last_show(self) -> str:
        got = self.data.get("last_show") or {}
        fresh = time.time() - float(got.get("at") or 0) < SHOW_DAYS * 86400
        return str(got.get("title") or "") if fresh else ""

    # ---- names he has said (2026-11-18) ------------------------------------
    # Speech-to-text mishears names ("things school" for Think School); the brain is
    # shown the ones he really used, spelled right: the artist of a Spotify track that
    # played, YouTube channels Jarvis opened, names both hearings agreed on.

    def add_name(self, name: str, kind: str) -> bool:
        """Remember a name (newest last, at most MAX_NAMES). True if it was new."""
        name = " ".join(str(name or "").split()).strip(" .,'\"")
        if not (2 <= len(name) <= 60) or not any(c.isalpha() for c in name):
            return False
        names = [n for n in self.data.get("names", []) if isinstance(n, dict)]
        key = name.lower()
        if names and names[-1].get("name", "").lower() == key and \
                (not kind or names[-1].get("kind") == kind):
            return False                  # already the newest: no write
        old = [n for n in names if n.get("name", "").lower() == key]
        names = [n for n in names if n.get("name", "").lower() != key]
        names.append({"name": old[0]["name"] if old else name,
                      "kind": kind or (old[0].get("kind", "") if old else "")})
        self.data["names"] = names[-MAX_NAMES:]
        self.save()
        return not old

    def known_names(self) -> list[str]:
        """The names alone, oldest first."""
        return [n["name"] for n in self.data.get("names", []) if isinstance(n, dict)
                and n.get("name")]

    def names_for_prompt(self) -> list[str]:
        """'Think School (YouTube channel)', ... for the brain's prompt."""
        return [f"{n['name']} ({n['kind']})" if n.get("kind") else n["name"]
                for n in self.data.get("names", []) if isinstance(n, dict) and n.get("name")]

    # ---- for the language model ----------------------------------------

    def as_prompt(self) -> str:
        d = self.data
        lines = []
        if d["facts"]:
            lines.append("Things the user told you:")
            lines += [f"- {f}" for f in d["facts"]]
        if d.get("rules"):
            lines.append("Rules the user taught you (follow them every time; a later rule "
                         "wins over an earlier one):")
            lines += [f"- {r}" for r in d["rules"]]
        if d["contacts"]:
            lines.append("WhatsApp contacts: " + ", ".join(d["contacts"]))
        if d["places"]:
            lines.append("Named places: " + "; ".join(f"{k} = {v}" for k, v in d["places"].items()))
        if d["shows"]:
            lines.append("Netflix shows with saved links: " + ", ".join(d["shows"]))
        if d["devices"]:
            lines.append("Device nicknames: " + "; ".join(f"{k} = {v}" for k, v in d["devices"].items()))
        if d["last_video"]:
            lines.append("Last video opened from the drives: " + Path(d["last_video"]).name)
        from . import defaults
        if defaults._enabled:
            lines.append("Default apps: " + defaults.summary())
        try:
            # His habits from his own history (jarvis.patterns, design note: "some
            # sort of context or memory so it understand ... what i would typically want").
            from . import patterns
            usual = patterns.prompt_text()
            if usual:
                lines.append(usual)
        except Exception:
            pass
        if self.recent:
            # How long ago, so the brain can tell which ones the next command may continue
            # (design note: "keep track of the last four or five commands ...
            # It might be linked").
            lines.append("Recent commands (oldest first; the newest are often linked to "
                         "the next one):")
            now = time.time()
            for r in self.recent:
                ago = now - float(r.get("at") or 0)
                when = (f"{r['t']}, {int(ago)} s ago" if ago < 120 else
                        f"{r['t']}, {int(ago // 60)} min ago" if ago < 3600 else r["t"])
                lines.append(f"- [{when}] heard \"{r['heard']}\" -> {titlemask.line(r['did'])}")
        return "\n".join(lines) if lines else "(nothing saved yet)"
