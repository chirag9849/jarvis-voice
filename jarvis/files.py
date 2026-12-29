"""Jarvis's own index of folders and media/document files on the fixed drives.

Built by walking the drives in the background (skipping Windows, program
folders, AppData, caches and the like) and saved to data/file_index.tsv. The saved copy
answers at once after a start; an old one is refreshed by listing only the folders
whose own time changed (all drives here are NTFS, where adding, removing or renaming
in a folder changes it), and every folder again once a week.
Nothing keeps running after Jarvis shuts down.

Safety: only files with the extensions below are ever indexed, so Jarvis can
open a video or a PDF but never an .exe, script, shortcut or installer.
"""
from __future__ import annotations

import ctypes
import logging
import os
import re
import string
import threading
import time
import zlib
from dataclasses import dataclass
from pathlib import Path

from .config import DATA_DIR

log = logging.getLogger("jarvis")
INDEX = DATA_DIR / "file_index.tsv"
MAX_AGE_S = 6 * 3600
GONE_AGE_S = 600          # 2026-12-25: a gone entry rescans at most this often

VIDEO = {".mp4", ".mkv", ".avi", ".mov", ".wmv", ".webm", ".m4v", ".flv", ".mpg", ".mpeg", ".ts"}
AUDIO = {".mp3", ".wav", ".flac", ".m4a", ".aac", ".ogg", ".opus", ".wma"}
DOCS = {".pdf", ".docx", ".doc", ".pptx", ".ppt", ".xlsx", ".xls", ".csv", ".txt", ".md", ".epub"}
SAFE_EXT = VIDEO | AUDIO | DOCS

SKIP_NAMES = {
    "windows", "program files", "program files (x86)", "programdata", "$recycle.bin",
    "system volume information", "appdata", "$windows.~bt", "$windows.~ws", "recovery",
    "msocache", "perflogs", "node_modules", ".git", "__pycache__", "site-packages", ".venv",
    "venv", ".cache", ".conda", "anaconda3", "miniconda3", ".nuget", ".gradle", ".m2",
    "steamapps", "windowsapps", "intel", "amd", "nvidia", "drivers", "$sysreset", "onedrivetemp",
}
# 2026-12-25: skipped only right inside this folder. Android's build\\intermediates made up 40%
# of his index; a folder of his own with that name is kept.
SKIP_UNDER = {"intermediates": "build"}
# 2026-12-25: every folder is listed again this often (a program can set a folder's time
# back), and at once when what is kept changes (RULES, in the saved copy's first line).
FULL_S = 7 * 86400
RULES = str(zlib.crc32(repr((sorted(SAFE_EXT), sorted(SKIP_NAMES), SKIP_UNDER)).encode()))
END = "end"              # the last line, with how many came before it
# 2026-12-25: the walk rests REST_S after every WORK_S. Not a low thread priority: such a
# walk can hold Python's one lock while it waits its turn on a busy PC (measured: other
# threads up to 48 ms late, against 5 ms with pauses).
WORK_S, REST_S = 0.1, 0.025
STOP = {"my", "the", "a", "an", "folder", "file", "files", "video", "videos", "movie", "film",
        "open", "play", "from", "in", "on", "of", "and", "please", "drive", "directory", "show"}
VIDEO_WORDS = {"video", "videos", "movie", "film", "episode", "clip", "recording", "season"}
# Folders full of app or game internals: still searchable, but ranked well down.
NOISY = re.compile(r"\\(softwares?|steam|steamui|games|riot games|epic games|ubisoft|ea games|"
                   r"xboxgames|adobe[^\\]*|content|engine|binaries|resources|assets|samples?|"
                   r"cache|temp|tmp|logs?)\\", re.I)
HOME = str(Path.home()).lower()
NUMBERS = {w: i for i, w in enumerate(
    "zero one two three four five six seven eight nine ten eleven twelve thirteen fourteen "
    "fifteen sixteen seventeen eighteen nineteen twenty".split())}
NUMBER_WORD = {str(i): w for w, i in NUMBERS.items()}


def _episode_tokens(words: list[str]) -> list[str]:
    """'season 2 episode 5' -> ['s02e05']; 'episode 5' -> ['e05']."""
    words = [str(NUMBERS.get(w, w)) for w in words]
    out, season, episode, skip = [], None, None, set()
    for i, w in enumerate(words):
        nxt = words[i + 1] if i + 1 < len(words) else ""
        if w in ("season", "s") and nxt.isdigit():
            season, skip = int(nxt), skip | {i, i + 1}
        elif w in ("episode", "ep", "e") and nxt.isdigit():
            episode, skip = int(nxt), skip | {i, i + 1}
    out = [w for i, w in enumerate(words) if i not in skip]
    if season is not None and episode is not None:
        out.append(f"s{season:02d}e{episode:02d}")
    elif episode is not None:
        out.append(f"e{episode:02d}")
    elif season is not None:
        out.append(f"s{season:02d}")
    return out


@dataclass
class Hit:
    path: str
    is_dir: bool
    score: float
    full: bool = False        # every word asked for is in the name
    exact: bool = False       # and the name is nothing but those words


def _fixed_drives() -> list[str]:
    drives = []
    mask = ctypes.windll.kernel32.GetLogicalDrives()
    for i, letter in enumerate(string.ascii_uppercase):
        if mask >> i & 1:
            root = f"{letter}:\\"
            if ctypes.windll.kernel32.GetDriveTypeW(root) == 3:   # DRIVE_FIXED
                drives.append(root)
    return drives


def drive_letters() -> list[str]:
    """The fixed drives' letters, e.g. ["C", "E", "F"] (no D on this PC)."""
    return [d[0] for d in _fixed_drives()]


def _tokens(text: str) -> list[str]:
    return [t for t in re.split(r"[^a-z0-9]+", text.lower()) if t]


def _name_tokens(name: str) -> list[str]:
    """A name's words with its numbers as digits, as _episode_tokens makes his (2026-12-25:
    "Brooklyn Nine-Nine season 1 episode 3" never found Brooklyn.Nine-Nine.S01E03)."""
    return [str(NUMBERS.get(t, t)) for t in _tokens(name)]


def _heads(words: list[str]) -> list[str]:
    """How a name with one of these words may begin it ("9": also "nine")."""
    return [w[:4] for w in words] + [NUMBER_WORD[w][:4] for w in words if w in NUMBER_WORD]


def _sing(word: str) -> str:
    """"downloads" and "download" are the same folder name (2026-11-17 probe: "the
    download folder in F drive" opened F:\\Saved Downloads, not F:\\Download)."""
    return word[:-1] if len(word) > 3 and word.endswith("s") and not word.endswith("ss") \
        else word


# A drive the words name: "C drive", "the E drive", "drive F", "F:", "F:\Downloads".
# A and B are never fixed drives, and "a drive" is just English.
# The "F:" form only at the start: a title like "Episode V: The Empire" is no drive.
_DRIVE = re.compile(r"^\s*([c-z]):(?=[\\/]|\s|$)|(?<![a-z0-9'])([c-z])\s*-?\s*drive(?:'s)?\b|"
                    r"\bdrive\s+([c-z])\b", re.I)


def split_drive(text: str) -> tuple[str | None, str]:
    """(drive letter, the rest of the words): "F drive movies" -> ("F", "movies"),
    "F:\\Downloads" -> ("F", "Downloads"), "open my downloads" -> (None, ...)."""
    m = _DRIVE.search(text or "")
    if not m:
        return None, text or ""
    letter = (m.group(1) or m.group(2) or m.group(3)).upper()
    rest = (text[:m.start()] + " " + text[m.end():]).strip(" \\/")
    rest = re.sub(r"\b(?:in|on|from|of|at)\s*$", "", rest.strip(), flags=re.I)
    return letter, rest.strip(" \\/")


def _words_in(text: str) -> list[str]:
    """The words of a place name that can match (no filler, no one-letter words)."""
    return [w for w in _episode_tokens(_tokens(text))
            if w not in STOP and not (len(w) == 1 and w.isalpha())]


def place_words(text: str) -> list[str]:
    """The words of a spoken place that name something, without its drive."""
    return _words_in(split_drive(text)[1])


class NoDrive(ValueError):
    """The words name a drive this PC doesn't have. The message is for the box."""


def _no_drive(letter: str) -> NoDrive:
    have = drive_letters()
    listed = ", ".join(have[:-1]) + f" and {have[-1]}" if len(have) > 1 else "".join(have)
    return NoDrive(f"There's no {letter} drive. Your drives are {listed}.")


def direct_place(query: str) -> str | None:
    """A place the words name exactly, without searching: a drive ("C drive", "the E
    drive", "F:") -> its root; a path that exists on a fixed drive ("E:\\Study") -> that
    path. None when it needs a search. NoDrive when the drive isn't on this PC (2026-11-17
    probe: "Open C drive" opened a Rick and Morty folder, "Open the E drive" a folder named "... E-...",
    "Open F drive" wasn't found)."""
    q = (query or "").strip().strip("\"'")
    letter, rest = split_drive(q)
    if letter is None:
        return None
    if letter not in drive_letters():
        raise _no_drive(letter)
    if re.match(r"^[a-z]:(?:[\\/]|$)", q, re.I):
        p = os.path.normpath(q if len(q) > 2 else q + "\\")
        if os.path.exists(p):
            return p
    if not _words_in(rest):
        return f"{letter}:\\"
    return None


# The index the app's tools use (set by FileIndex(); brain.sanity_check looks here for
# "play <show> season N episode M" on his drives before Netflix, 2026-11-27).
SHARED: "FileIndex | None" = None


class FileIndex:
    # Is a path still there? Asked before the saved copy's answer is used (2026-12-25).
    there = staticmethod(os.path.exists)
    _full_at = 0.0           # when every folder was last listed
    _rested = 0.0
    damaged = False          # the saved copy: built again at once

    def __init__(self) -> None:
        global SHARED
        self.entries: list[tuple[str, bool, str, float]] = []   # path, is_dir, name_lower, mtime
        self._lock = threading.Lock()
        self.building = False
        self._load()
        SHARED = self

    # ---- building ---------------------------------------------------------

    def refresh_in_background(self, force: bool = False) -> None:
        # Nothing loaded (no saved copy, or a damaged one) is stale whatever its date.
        stale = self.damaged or not self.entries or time.time() - INDEX.stat().st_mtime > MAX_AGE_S
        if (force or stale) and not self.building:
            self.building = True     # here, so a second ask can't start a second walk
            threading.Thread(target=self.build, daemon=True, name="file-index").start()

    def build(self) -> int:
        self.building = True
        t0 = time.time()
        out: list[tuple[str, bool, str, float]] = []
        try:
            full = t0 - self._full_at >= FULL_S
            known = {} if full else self._listings()
            full_at = t0 if full else self._full_at
            for root in _fixed_drives():
                self._walk(root, out, 0, known)
            DATA_DIR.mkdir(exist_ok=True)
            tmp = INDEX.with_suffix(".tmp")
            # surrogatepass: one oddly named file must not stop the whole save.
            with tmp.open("w", encoding="utf-8", errors="surrogatepass") as f:
                f.write(f"#\t{full_at:.0f}\t{RULES}\n")
                for p, d, _, m in out:
                    # A folder's time to the last digit: the next refresh compares it.
                    f.write(f"D\t{m!r}\t{p}\n" if d else f"F\t{m:.0f}\t{p}\n")
                f.write(f"#\t{len(out)}\t{END}\n")
            tmp.replace(INDEX)
            with self._lock:
                self.entries = out
            self._full_at, self.damaged = full_at, False
            log.info("file index: %d entries in %.1f s (%s)", len(out), time.time() - t0,
                     "every folder listed" if full else "changed folders listed")
        except Exception:
            log.exception("file index build failed")
        finally:
            self.building = False
        return len(out)

    def _listings(self) -> dict[str, tuple[float, list]]:
        """folder -> (its time, what was in it), from the index held now."""
        with self._lock:
            entries = self.entries
        known = {p: (m, []) for p, d, _, m in entries if d and m}
        for e in entries:
            up = known.get(os.path.dirname(e[0]))
            if up:
                up[1].append(e)
        return known

    def _rest(self) -> None:
        if time.perf_counter() - self._rested >= WORK_S:
            time.sleep(REST_S)
            self._rested = time.perf_counter()

    def _walk(self, path: str, out: list, depth: int, known: dict) -> bool:
        """List a folder into out, sub-folders included. False: not all of it could be read."""
        if depth > 12 or os.path.normcase(path) == os.path.normcase(str(DATA_DIR.parent)):
            return True   # skip Jarvis's own folder
        self._rest()
        complete = True
        try:
            with os.scandir(path) as it:
                for e in it:
                    name = e.name
                    low = name.lower()
                    try:
                        if e.is_dir(follow_symlinks=False):
                            if low in SKIP_NAMES or name.startswith((".", "$")) or (
                                    low in SKIP_UNDER and
                                    os.path.basename(path).lower() == SKIP_UNDER[low]):
                                continue
                            self._folder(e.path, low, out, depth + 1, known)
                        elif os.path.splitext(low)[1] in SAFE_EXT:
                            out.append((e.path, False, low, e.stat(follow_symlinks=False).st_mtime))
                    except OSError:
                        complete = False
        except OSError:
            return False
        return complete

    def _folder(self, path: str, low: str, out: list, depth: int, known: dict) -> None:
        """A folder's row, then what is in it. Its time is asked of the folder itself (the
        one its parent lists can be old) before it is listed, so a change during the walk is
        seen next time. Unchanged: the same names are in it, so it isn't listed again, but
        each sub-folder is still asked (a change deeper down doesn't show up here)."""
        try:
            mtime = os.stat(path).st_mtime
        except OSError:
            mtime = 0.0
        at = len(out)
        out.append((path, True, low, mtime))
        old = known.get(path)
        if old and old[0] == mtime:
            self._rest()
            for e in old[1]:
                if e[1]:
                    self._folder(e[0], e[2], out, depth + 1, known)
                else:
                    out.append(e)        # the same tuple: no second copy in memory
        elif not self._walk(path, out, depth, known):
            out[at] = (path, True, low, 0.0)      # read it again next time

    def _load(self) -> None:
        """The saved copy. None or a damaged one is built again (it used to stop Jarvis
        starting); the good lines of a damaged one answer until then."""
        out, whole = [], True
        try:
            with INDEX.open("rb") as f:          # by line: one bad byte costs one line
                for line in f:
                    try:
                        kind, m, p = line.decode("utf-8", "surrogatepass").rstrip("\r\n").split("\t", 2)
                        if kind == "#" and p == END:
                            whole = int(m) == len(out)
                            continue
                        if kind == "#":
                            whole = False        # until its last line: a cut file misses files
                            self._full_at = float(m) if p == RULES else 0.0
                            continue
                        out.append((p, kind == "D", os.path.basename(p).lower(), float(m)))
                    except ValueError:       # a damaged line: the others still answer
                        self.damaged = True
            self.damaged = self.damaged or not whole
        except FileNotFoundError:
            out = []
        except (OSError, ValueError):
            log.warning("file index: the saved copy can't be read; building it again", exc_info=True)
            out, self.damaged = [], True
        if self.damaged:
            self._full_at = 0.0              # every folder again
        self.entries = out

    def _gone(self) -> None:
        """Something in the index is no longer on disk: look again, quietly. Not for a copy
        just made: a path Windows lists but can't check would rescan on every search."""
        try:
            if time.time() - INDEX.stat().st_mtime < GONE_AGE_S:
                return
        except OSError:
            return                       # no saved copy: the start's own walk makes one
        log.info("file index: a saved entry is gone; looking again")
        self.refresh_in_background(force=True)

    # ---- searching ----------------------------------------------------------

    def search(self, query: str, kind: str = "any", limit: int = 5,
               any_drive: bool = False) -> list[Hit]:
        """Best matches for a folder or file name. A drive the words name ("F drive
        movies", "F:\\Downloads") limits it to that drive unless any_drive. One-letter
        words never match on their own ("C drive" matched "[i_c]")."""
        drive, query = split_drive(query)
        if any_drive:
            drive = None
        whole = query.strip().lower()
        stem, ext = os.path.splitext(whole)
        if ext in SAFE_EXT:                      # a file's name in full: ".mkv" is no word of the name
            query = stem
        words = _tokens(query)
        want_video = any(w in VIDEO_WORDS for w in words)
        q = _words_in(query) or [w for w in words if not (len(w) == 1 and w.isalpha())]
        if not q:
            return []
        episode = next((w for w in q if re.fullmatch(r"(s\d\d)?e\d\d|s\d\d", w)), None)
        if episode:
            want_video = True
        sq = [_sing(w) for w in q]
        heads = _heads(q)
        phrase = " ".join(_sing(w) for w in q if w != episode)
        root = f"{drive}:\\".lower() if drive else ""
        now = time.time()
        hits: list[Hit] = []
        with self._lock:
            entries = self.entries
        for path, is_dir, name, mtime in entries:
            if kind == "folder" and not is_dir or kind == "file" and is_dir:
                continue
            if episode and is_dir:
                continue
            low_path = path.lower()
            if root and not low_path.startswith(root):
                continue
            if ext in SAFE_EXT and name == whole:
                hits.append(Hit(path, False, 10.0, True, True))
                continue
            # Cheap prefilter; for episodes the show name may only be in the folder.
            hay = low_path if episode else name
            if not any(h in hay for h in heads):
                continue
            ntoks = _name_tokens(os.path.splitext(name)[0] if not is_dir else name)
            if episode:
                ntoks = ntoks + _name_tokens(os.path.dirname(low_path).rsplit("\\", 1)[-1])
                if not any(t == episode or t.startswith(episode) or episode in t for t in ntoks):
                    continue
            stoks = [_sing(t) for t in ntoks]
            matched = sum(1 for w in q if any(
                t == w or (len(w) > 3 and t.startswith(w)) or (w == episode and w in t)
                for t in ntoks))
            name_words = [s for s in stoks if not (len(s) == 1 and s.isalpha())]
            exact = bool(name_words) and set(name_words) <= set(sq)
            # Singular = plural only for a name that is just the words asked for
            # ("downloads" finds "Download"), never a longer name ("movies" isn't
            # "Movie Quote Bot").
            loose = sum(1 for s in sq if s in stoks)
            if exact and loose > matched:
                matched = loose
            if not matched or (episode and matched < len(q)):
                continue          # an episode search must match the show too
            score = matched / len(q)
            full = matched == len(q)
            exact = exact and full
            if phrase and f" {phrase} " in f" {' '.join(stoks)} ":
                score += 0.5
            noisy = bool(NOISY.search(path + "\\"))
            if exact and not noisy:
                # "Download" over "Saved Downloads" for "downloads"; the same spelling
                # a little more ("Downloads" over "Download" when both are there).
                score += 0.3 if set(ntoks) <= set(q) else 0.2
            score -= 0.02 * max(0, len(ntoks) - len(q))           # extra words in the name
            score -= 0.01 * path.count("\\")                       # prefer shallower paths
            score += 0.1 * max(0.0, 1 - (now - mtime) / (365 * 86400))   # recent things
            if noisy:
                score -= 1.2      # app/game internals only win if asked for very precisely
            if low_path.startswith(HOME) or path.count("\\") <= 2:
                score += 0.25                                      # your folders, drive tops
            ext = os.path.splitext(name)[1]
            if want_video and not is_dir and ext in VIDEO:
                score += 0.3
            if want_video and not is_dir and ext not in VIDEO:
                score -= 0.3
            hits.append(Hit(path, is_dir, score, full, exact))
        hits.sort(key=lambda h: h.score, reverse=True)
        found: list[Hit] = []
        gone = False
        for h in hits:
            if len(found) >= limit:
                break
            if self.there(h.path):
                found.append(h)
            else:
                gone = True
        if gone:
            self._gone()
        return found

    def folder_for(self, text: str) -> str | None:
        """The one folder a spoken place means, or None when that isn't clear. Stricter
        than search, for saving a place (2026-11-17 probe: "my projects folder is in D
        drive projects" saved C:\\...\\Audacity4\\Projects at a 0.8 match, though there is
        no D drive): every word said must be in the folder's path, the last one in the
        folder's own name, on the drive named; several such folders = not clear."""
        drive, rest = split_drive(text)
        words = [_sing(w) for w in _words_in(rest)]
        if not words:
            return None

        def has(toks: set, w: str) -> bool:
            return w in toks or (len(w) > 3 and any(t.startswith(w) for t in toks))
        root = f"{drive}:\\".lower() if drive else ""
        last = words[-1]
        heads = _heads([last])
        with self._lock:
            entries = self.entries
        good, exact = [], []
        for path, is_dir, low, _ in entries:
            if not is_dir or not any(h in low for h in heads) or (root and not path.lower().startswith(root)):
                continue
            name = {_sing(t) for t in _name_tokens(low)}
            if not has(name, last) or NOISY.search(path + "\\"):
                continue
            if all(has({_sing(t) for t in _name_tokens(path)}, w) for w in words):
                good.append(path)
                if name <= set(words):
                    exact.append(path)
        pick = [p for p in exact if self.there(p)] or [p for p in good if self.there(p)]
        return pick[0] if len(pick) == 1 else None


_EP = re.compile(r"[Ss](\d{1,2})\s*[Ee](\d{1,3})")


def next_episode(index: "FileIndex", last: str) -> str | None:
    """The file after `last` (S02E05 -> S02E06, or the next season's E01)."""
    name = os.path.basename(last)
    m = _EP.search(name)
    if not m:
        return None
    show = [t for t in _tokens(name[: m.start()]) if not t.isdigit() or len(t) != 4] or \
        [t for t in _tokens(name[: m.start()])]
    season, ep = int(m[1]), int(m[2])
    folder = os.path.dirname(last).lower()
    with index._lock:
        entries = index.entries
    for s, e in ((season, ep + 1), (season + 1, 1)):
        best = None
        for path, is_dir, low, _ in entries:
            if is_dir or os.path.splitext(low)[1] not in VIDEO:
                continue
            mm = _EP.search(low)
            if not mm or (int(mm[1]), int(mm[2])) != (s, e):
                continue
            toks = set(_tokens(low[: mm.start()]))
            if not all(t in toks for t in show):
                continue
            same_folder = os.path.dirname(path).lower() == folder
            if not index.there(path):
                index._gone()
                continue
            if best is None or same_folder:
                best = path
                if same_folder:
                    break
        if best:
            return best
    return None


def next_in_folder(last: str) -> str | None:
    """The video after `last` in its folder, numbers counted as numbers, for names without
    S02E05. Only one named the same way (the same first word, or both start with a number):
    never another film that just sorts next."""
    folder, name = os.path.split(last)

    def key(n: str) -> list:
        return [int(t) if t.isdigit() else t for t in re.split(r"(\d+)", n.lower())]

    def head(n: str) -> str:
        m = re.match(r"\d+|[^\W\d_]*", n.lower())
        return "#" if m[0].isdigit() else m[0]

    def episode(n: str) -> object:
        m = _EP.search(n)
        return (int(m[1]), int(m[2])) if m else n      # another copy of it isn't "next"
    try:
        names = os.listdir(folder)
    except OSError:
        return None
    later = [n for n in names if os.path.splitext(n)[1].lower() in VIDEO and head(n) == head(name)
             and key(n) > key(name) and episode(n) != episode(name)]
    return os.path.join(folder, min(later, key=key)) if later else None


def safe_to_open(path: str) -> bool:
    p = Path(path)
    if p.is_dir():
        return True
    return p.is_file() and p.suffix.lower() in SAFE_EXT
