"""How speech-to-text mishears the owner's own words, mined from his logs, for the name
dictionary (jarvis.vocab, data/vocab.json "heard_as").

Design note: use the logs of his real commands to make Jarvis better at
hearing him. On his mic the speech models keep mishearing the same names: Claude as
"cloud" / "clod" (once Claude then opened OneDrive), Spotify as "Sportify", Liked Songs
as "live songs" / "light songs", "Pair my Telegram" as "Where my Telegram" / "Play my
Telegram". Two kinds of evidence, both from what he did next, never from a guess:

  names    a command that ran (or the try right after one that didn't) names an app,
           song, show, contact... in its arguments; every hearing of it that has
           sound-alike words for that name instead of the name gives "heard -> name"
  retries  a command that was ignored / undone / wrong, then the same kind of command
           carried out under 30 s later: the first one's hearings, when they sound
           like the second one's words, give "heard phrase -> what he said"

Kept only when the heard words never showed up in his logs meaning something else
(no counter-evidence) and they are not plain filler. The brain then sees them as hints
("Claude (app; heard as "cloud")"); nothing is rewritten from them (vocab.rewrite only
splits glued words like "OpenSportify" and snaps dictionary names, as before). The
names also go into ElevenLabs' keyterm library.

    .venv\\Scripts\\python scripts\\mine_heard_as.py            report only
    .venv\\Scripts\\python scripts\\mine_heard_as.py --write    into data/vocab.json

Clips from 2026-11-20 16:37-18:01 (the mic sent 63% of its audio) are left out.
"""
from __future__ import annotations

import argparse
import json
import re
import sys
import time
from collections import Counter, defaultdict
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from jarvis import soundalike, vocab  # noqa: E402

DATA = ROOT / "data"
HEARINGS = ("scribe", "whisper", "parakeet", "streaming", "heard_2")
EXCLUDE = [("2026-11-20 16:37:00", "2026-11-20 18:01:00")]
RETRY_S = 30.0          # a try this soon after a failed one is a retry
# Argument keys that name something he meant (an app, a song, a show, a person...).
# Free-text searches are left out: their words are his choice, not a name.
NAME_ARGS = {"open_app": ("name",), "spotify_play": ("query",), "netflix_open": ("title",),
             "whatsapp_open": ("contact",), "window": ("app",), "volume": ("app",),
             "media": ("app",), "app_control": ("app",), "screen_task": ("app", "to"),
             "audio_output": ("device",), "wifi_connect": ("network",)}
# App arguments that are only a kind of app, not a name he said.
GENERIC_APPS = {"video player", "player", "browser", "settings", "file explorer", "pc",
                "system", "any", "other"}
APP_IDS = {"claude": "Claude", "spotify": "Spotify", "netflix": "Netflix", "brave": "Brave",
           "youtube": "YouTube", "whatsapp": "WhatsApp", "vlc": "VLC",
           "telegram": "Telegram", "wispr flow": "Wispr Flow", "chatgpt": "ChatGPT",
           "prime": "Prime Video", "hotstar": "JioHotstar", "outlook": "Outlook"}
KIND = {"open_app": "app", "window": "app", "volume": "app", "media": "app",
        "app_control": "app", "screen_task": "app", "spotify_play": "Spotify",
        "netflix_open": "Netflix show", "youtube_play": "YouTube", "youtube_open": "YouTube",
        "video": "video", "youtube_search": "YouTube", "whatsapp_open": "WhatsApp contact",
        "audio_output": "speaker", "wifi_connect": "Wi-Fi network"}
GOOD = ("done", "asked to confirm", "answered")
SOUND_MIN = 0.5        # a heard run must sound at least this much like what he meant
FILLER = set("uh um hmm ah oh okay ok yeah yes no the a an my to on in of and".split())


def _t(cid: str) -> float:
    return time.mktime(time.strptime(cid[:15], "%Y%m%d-%H%M%S"))


def _excluded(cid: str) -> bool:
    t = _t(cid)
    for a, b in EXCLUDE:
        if time.mktime(time.strptime(a, "%Y-%m-%d %H:%M:%S")) <= t < \
                time.mktime(time.strptime(b, "%Y-%m-%d %H:%M:%S")):
            return True
    return False


def read_jsonl(path: Path) -> list[dict]:
    out = []
    try:
        for line in path.read_text(encoding="utf-8").splitlines():
            try:
                r = json.loads(line)
            except ValueError:
                continue
            if isinstance(r, dict):
                out.append(r)
    except OSError:
        pass
    return out


def _calls(cmd: dict) -> list[tuple[str, dict]]:
    """(tool, args) of a command, the steps of a several-step one included."""
    tool, args = cmd.get("tool"), cmd.get("args") or {}
    if tool == "steps" and isinstance(args, dict):
        return [(s.get("tool"), s.get("args") or {}) for s in args.get("steps", [])
                if isinstance(s, dict)]
    return [(tool, args if isinstance(args, dict) else {})]


def names_meant(cmd: dict) -> list[tuple[str, str]]:
    """(name, kind) the command's arguments name."""
    out = []
    for tool, args in _calls(cmd):
        for key in NAME_ARGS.get(tool, ()):
            v = str(args.get(key) or "").strip()
            if not v or len(v) > 40 or not re.search(r"[A-Za-z]", v):
                continue
            if v.lower() in GENERIC_APPS:
                continue
            kind = KIND.get(tool, "name")
            if key == "app":
                if v.lower() not in APP_IDS:
                    continue               # a chat or a window title, not an app name
                v = APP_IDS[v.lower()]
            elif key == "to":
                kind = "contact"
            v = re.sub(r"(?i)^(?:my|the)\s+", "", v).strip()
            if tool == "spotify_play":
                v = " ".join(w[:1].upper() + w[1:] for w in v.split()) \
                    if v.islower() else v
            if not v or len(soundalike.words(v)) > 4:
                continue
            out.append((v, kind))
    return out


def args_text(cmd: dict | None) -> str:
    """Every string argument of a command, as words (a goal names its app too)."""
    if not cmd:
        return ""
    parts = []
    for tool, args in _calls(cmd):
        parts += [str(v) for v in args.values() if isinstance(v, str)]
        parts.append(TOOL_APP.get(str(tool), ""))
    return " ".join(soundalike.words(" ".join(parts)))


# The app a tool always works in ("play X on Sportify" is still Spotify).
TOOL_APP = {"spotify_play": "Spotify", "spotify_resume": "Spotify", "pick_song": "Spotify",
            "netflix_open": "Netflix", "youtube_play": "YouTube", "youtube_open": "YouTube",
            "youtube_search": "YouTube", "pick_video": "YouTube", "whatsapp_open": "WhatsApp",
            "dictate": "Wispr Flow", "telegram": "Telegram"}


def hearings(row: dict) -> list[tuple[str, str]]:
    """(which, text) with glued command words split ("OpenSportify" -> "Open Sportify")."""
    return [(k, vocab.split_glued(str(row.get(k)))) for k in HEARINGS if row.get(k)]


CLOSE = 0.8           # a form this close to a name in his dictionary counts after one sighting
ONE_WORD = 0.65       # a single heard word must sound at least this much like the name
REDO_SOUND = 0.7      # "said it again with another name": the first hearing sounds like it


def keep_form(heard: str, name: str, seen: int, in_dictionary: bool = True) -> bool:
    """Precision first: a heard form is kept when it was seen twice or more (or once, as
    a near-spelling of a name in his dictionary), isn't one plain word, isn't only
    filler, and its words that aren't the name's sound like the name's missing words
    ("song by honey singh" is not "Insomniac Honey Singh" misheard)."""
    words = heard.split()
    if not words or all(w in FILLER for w in words):
        return False
    nw = soundalike.words(name)
    if len(words) == 1 and (words[0] in vocab.COMMON or len(words[0]) < 4 or
                            soundalike.score(heard, name) < ONE_WORD):
        return False
    if len(words) > len(nw) + 1:
        return False                    # a whole sentence, not the name misheard
    extra = [w for w in words if w not in nw]
    missing = [w for w in nw if w not in words]
    if not extra:
        return False                    # part of the name heard right ("breaking"): not misheard
    if not missing or soundalike.score(" ".join(extra), " ".join(missing)) < 0.5:
        return False
    return seen >= 2 or (in_dictionary and soundalike.score(heard, name) >= CLOSE)


def dictionary_names(data_dir: Path | None = None) -> set[str]:
    """His names (vocab.json, memory names and contacts), as joined words."""
    d = Path(data_dir or DATA)
    out: set[str] = set()
    try:
        mem = json.loads((d / "memory.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        mem = {}
    names = [n.get("name", "") for n in mem.get("names", []) if isinstance(n, dict)]
    contacts = mem.get("contacts", {})
    names += list(contacts.keys()) if isinstance(contacts, dict) else []
    try:
        data = json.loads((d / "vocab.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        data = {}
    for e in vocab.entries(data, names):
        out.add("".join(soundalike.words(e.name)))
        out.add("".join(soundalike.words(e.spoken)))
    out.update("".join(soundalike.words(v)) for v in APP_IDS.values())
    return out


def _good(cmd: dict | None) -> bool:
    return bool(cmd) and str(cmd.get("outcome") or "").startswith(GOOD) and \
        cmd.get("tool") not in (None, "ignore")


def mine(rows: list[dict], cmds: list[dict], confirmed: list[dict],
         his_names: set[str] | None = None, meanings: dict | None = None) -> dict:
    """his_names: his dictionary as joined words (dictionary_names()); None = every name
    counts as his."""
    by_audio = {}
    for c in cmds:
        if c.get("audio") and c["audio"] not in by_audio:
            by_audio[c["audio"]] = c
    wrong = {c["audio"] for c in confirmed if c.get("audio") and c.get("label") == "wrong"}
    rows = [r for r in rows if re.match(r"^\d{8}-\d{6}", str(r.get("id") or ""))
            and not _excluded(r["id"])]
    # The command log's second hearing (what the brain was shown next to the first).
    rows = [{**r, "heard_2": (by_audio.get(r["id"]) or {}).get("heard_2") or ""}
            for r in rows]
    nxt = {r["after"]: r for r in rows if r.get("after")}
    # heard form -> the clips it was heard in (two hearings of one clip count once)
    pairs = defaultdict(lambda: {"kind": "", "heard": defaultdict(set), "ids": set(),
                                 "how": Counter()})
    meant_by_row: dict[str, set[str]] = defaultdict(set)

    def add(name: str, kind: str, heard: str, cid: str, how: str) -> None:
        hw, nw = soundalike.words(heard), set(soundalike.words(name))
        # "open sportify" is "sportify" heard for Spotify: command and filler words at
        # the ends are not part of the name (vocab's START_WORDS / END_WORDS).
        while len(hw) > 1 and hw[0] in vocab.START_WORDS and hw[0] not in nw:
            hw = hw[1:]
        while len(hw) > 1 and hw[-1] in vocab.END_WORDS and hw[-1] not in nw:
            hw = hw[:-1]
        h = " ".join(hw)
        if not h or soundalike.same_spelling(h, name) or all(w in FILLER for w in h.split()):
            return
        if set(soundalike.words(name)) <= set(h.split()):
            return                        # the name with a word added ("X by Y"): not misheard
        p = pairs[name]
        p["kind"] = p["kind"] or kind
        p["heard"][h].add(cid)
        p["ids"].add(cid)
        p["how"][how] += 1

    # Every name some command meant: when one hearing of a clip has it spelled right,
    # the same clip's other hearings show how it gets misheard (same audio, same words).
    known: dict[str, str] = {}
    for c in cmds:
        if _good(c) and c.get("audio") and c["audio"] not in wrong:
            for name, kind in names_meant(c):
                known.setdefault(name, kind)

    def spelled(name: str, text: str) -> bool:
        return f" {' '.join(soundalike.words(name))} " in f" {' '.join(soundalike.words(text))} "

    for r in rows:
        cid = r["id"]
        cmd = by_audio.get(cid)
        later = nxt.get(cid)
        later_cmd = by_audio.get(later["id"]) if later else None
        meant: list[tuple[str, str]] = []
        how = ""
        # He said it again at once with another name for the same kind of command
        # ("OpenCloud" opened OneDrive, 18 s later "Open Claude"): the first was misheard.
        redo = later_cmd is not None and cmd is not None and _good(later_cmd) and \
            later_cmd.get("tool") == cmd.get("tool") and \
            _t(later["id"]) - _t(cid) <= RETRY_S and any(
                soundalike.best_window(h, n)[1] >= REDO_SOUND
                for n in {n for n, _ in names_meant(later_cmd)} -
                {n for n, _ in names_meant(cmd)} for _, h in hearings(r))
        if redo:
            wrong.add(cid)
        else:
            meant_by_row[cid].add(args_text(cmd))
        if _good(cmd) and cid not in wrong:
            meant, how = names_meant(cmd), "carried out"
        elif later_cmd is not None and _good(later_cmd) and later["id"] not in wrong and \
                _t(later["id"]) - _t(cid) <= RETRY_S and (
                    cmd is None or cid in wrong or
                    str(cmd.get("outcome") or "").startswith(("ignored", "stopped", "failed"))
                    or cmd.get("tool") == later_cmd.get("tool")):
            meant, how = names_meant(later_cmd), "the retry"
            meant_by_row[cid].add(args_text(later_cmd))
        hs = hearings(r)
        have = {n for n, _ in meant}
        for name, kind in known.items():
            if name not in have and len(soundalike.code(name)) >= 3 and \
                    any(spelled(name, h) for _, h in hs):
                meant.append((name, kind))
                have.add(name)
                meant_by_row[cid].add(" ".join(soundalike.words(name)))
        for name, kind in meant:
            if not how:
                how = "another hearing"
            meant_by_row[cid].add(" ".join(soundalike.words(name)))
            for which, h in hearings(r):
                if soundalike.same_spelling(h, name):
                    continue
                if " ".join(soundalike.words(name)) in " ".join(soundalike.words(h)):
                    continue                      # the name is in this hearing as is
                win, sc = soundalike.best_window(h, name)
                if win and sc >= SOUND_MIN:
                    add(name, kind, win, cid, f"{how} ({which})")
    # Counter-evidence: the heard words in a hearing that meant something else.
    known_joined = {"".join(soundalike.words(n)) for n in known}
    out = []
    for name, p in pairs.items():
        key = " ".join(soundalike.words(name))
        keep = {}
        for h, clips in p["heard"].items():
            n = len(clips)
            counter = 0
            pat = re.compile(r"(?<![a-z0-9])" + re.escape(h) + r"(?![a-z0-9])")
            for r in rows:
                if r["id"] in p["ids"]:
                    continue
                if any(key in m for m in meant_by_row.get(r["id"], set())):
                    continue                      # it meant this name there too
                if any(pat.search(" ".join(soundalike.words(t))) for _, t in hearings(r)):
                    counter += 1
            if h.replace(" ", "") in known_joined:
                continue                          # itself a name he meant elsewhere
            mine_ = his_names is None or key.replace(" ", "") in his_names
            if counter or not keep_form(h, name, n, mine_):
                continue
            keep[h] = n
        if keep:
            out.append({"name": name, "kind": p["kind"],
                        "heard": sorted(keep, key=lambda h: (-keep[h], h)),
                        "count": sum(keep.values()), "seen": dict(keep),
                        "how": dict(p["how"])})
    out.sort(key=lambda e: (-e["count"], e["name"]))
    if meanings is not None:                 # what each clip meant (for check())
        meanings.update({k: set(v) for k, v in meant_by_row.items()})
    return {"updated": time.strftime("%Y-%m-%d %H:%M"), "from": "scripts/mine_heard_as.py",
            "entries": out}


def check(rows: list[dict], cmds: list[dict], confirmed: list[dict],
          his_names: set[str] | None = None) -> dict:
    """Day by day: learn from the days before, then count the next day's hints that
    named what he meant (right) and those that didn't (wrong). Plus every hearing of
    his logs with the full list (in-sample: must have no wrong hint)."""
    meant: dict = {}
    full = mine(rows, cmds, confirmed, his_names, meant)
    days = sorted({str(r.get("id", ""))[:8] for r in rows if r.get("id")})
    res = {"later_days": {"right": 0, "wrong": 0, "examples": []},
           "all": {"right": 0, "wrong": 0, "wrong_examples": []}}

    def score(data: dict, day_rows: list[dict], into: dict, ex_key: str) -> None:
        for r in day_rows:
            want = " | ".join(meant.get(r["id"], set()))
            for which, h in hearings(r):
                for m in vocab.heard_as(h, data):
                    key = " ".join(soundalike.words(m.entry.name))
                    ok = key and key in want
                    into["right" if ok else "wrong"] += 1
                    if (not ok or ex_key == "examples") and len(into[ex_key]) < 12:
                        into[ex_key].append(f"{r['id']} {which}: {h!r} -> {m.entry.name}"
                                            + ("" if ok else " (WRONG)"))
    for d in days[1:]:
        before = [r for r in rows if str(r.get("id", ""))[:8] < d]
        learnt = mine(before, cmds, confirmed, his_names)
        today = [r for r in rows if str(r.get("id", ""))[:8] == d and r["id"] in meant]
        score({"heard_as": learnt}, today, res["later_days"], "examples")
    score({"heard_as": full}, [r for r in rows if r.get("id") in meant], res["all"],
          "wrong_examples")
    return res


def main(argv=None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--write", action="store_true", help="save into data/vocab.json")
    ap.add_argument("--check", action="store_true",
                    help="day by day: hints that named what he meant, and wrong ones")
    a = ap.parse_args(argv)
    try:
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    except (AttributeError, ValueError):
        pass
    logs = (read_jsonl(DATA / "voice_log" / "index.jsonl"),
            read_jsonl(DATA / "command_log.jsonl"), read_jsonl(DATA / "confirmed.jsonl"))
    if a.check:
        print(json.dumps(check(*logs, dictionary_names()), indent=1, ensure_ascii=False))
        return 0
    res = mine(*logs, dictionary_names())
    for e in res["entries"]:
        print(f"{e['name']} ({e['kind']}): " + ", ".join(
            f"{h} x{n}" for h, n in e["seen"].items()))
    print(f"{len(res['entries'])} entries, {sum(e['count'] for e in res['entries'])} hearings")
    if a.write:
        path = vocab.PATH
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            data = {}
        data["heard_as"] = res
        tmp = path.with_name(path.name + ".tmp")
        tmp.write_text(json.dumps(data, ensure_ascii=False, indent=1), encoding="utf-8")
        tmp.replace(path)
        print(f"wrote heard_as into {path}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
