"""A named song from one of his own lists (design note: "it cannot play specific
songs from my liked songs ... Hardcode it somehow", and the same for his own playlists).

Before this, "play Echo from my liked songs" became a search of all of Spotify for "Echo".
Here the words are read by fixed patterns (no model), and the action `playlist_song` types
the song into that list's own "Search in playlist" box (`spotify.play_from_list`). This
module only reads words and compares names; it never touches Spotify.

Two ways in: `decide` before Claude (`app._habit_lane`; the request must start with the
verb), and `request` after Claude (`brain._sanity`), which turns Claude's search of all of
Spotify into the list's own search."""
from __future__ import annotations

import difflib
import json
import logging
import re
from pathlib import Path

from .names import name_words
from .sites import plain

log = logging.getLogger(__name__)

LIKED = "Liked Songs"
# Lists Spotify itself makes (name -> other ways to say it). A list known here by name
# needs no word "playlist"; any other name does ("play Echo from my gym playlist").
SPOTIFY_LISTS: dict[str, tuple[str, ...]] = {
    "Your All-Time Top Songs": ("all time top", "all time top songs"),
    "My Shazam Tracks": ("shazam",),
}
# Your own playlists (name -> other ways you say it), kept out of the code, in files next
# to the package folder, read in this order:
#   playlists.owner.json  the author's own lists (in his private repo only, never public)
#   playlists.local.json  yours, git-ignored: see playlists.local.example.json
_ROOT = Path(__file__).resolve().parent.parent
LIST_FILES = ("playlists.owner.json", "playlists.local.json")


def load_lists(root: Path = _ROOT, files: tuple[str, ...] = LIST_FILES) -> dict:
    """The lists known by name: the files' lists (first file first, a later file's
    spellings win) with Spotify's own lists after them. A missing or damaged file is
    skipped."""
    found: dict[str, tuple[str, ...]] = {}
    for name in files:
        try:
            data = json.loads((root / name).read_text(encoding="utf-8-sig"))  # BOM ok
            items = list(data.items())
        except (OSError, ValueError, AttributeError):
            continue
        for title, others in items:
            if isinstance(title, str) and title.strip() and isinstance(others, (list, tuple)):
                found[title] = tuple(str(o) for o in others)
    out = dict(found)
    for title, others in SPOTIFY_LISTS.items():
        out.setdefault(title, others)
    return out


LISTS: dict[str, tuple[str, ...]] = load_lists()
NEAR_LIST = 0.8          # how alike a heard playlist name must sound
NEAR_SONG = 0.75         # how alike the second hearing's song must be

VOCAB = Path(__file__).resolve().parent.parent / "data" / "vocab.json"
_VOCAB_KEYS = ("spotify_recent", "spotify_top", "spotify_artists")

_SEEDHE_MAUT = re.compile(r"\b(?:sidh?e|siddhe|sida|seedha)\s+maut\b", re.I)

_VERB = r"(?:play|put on|start|listen to|open|search for|search|find)"
_VERB_RX = re.compile(rf"\b{_VERB}\s+")
# The space after is only looked at: in "Hold On from" both words must be found.
_PREP = re.compile(r"\s(?:from|in|on|off|out of)(?=\s)")
_FROM_FIRST = re.compile(rf"^(?:from|in) (?:my |the )?(?P<list>.+?) (?:play|put on|start) "
                         rf"(?P<song>.+)$")
_HINGLISH = re.compile(r"^(?:meri |mere |my )?(?P<list>.+?) (?:se|mein|me|mai) (?P<song>.+?) "
                       r"(?:chala ?(?:do|de|dijiye|o)?|bajao|baja do|lagao|laga do|"
                       r"play karo|play kar do|play kardo)$")
_NOT = re.compile(r"\b(?:don't|dont|do not|never|stop|not to)\b")
# Where one request ends and the next begins ("... and then move Spotify").
_NEXT = re.compile(r"\s+(?:and then|then|and also|and)\s+(?=(?:open|play|pause|move|shift|"
                   r"close|turn|search|type|send|bring|put|full ?screen|exit|set|mute|make|"
                   r"increase|lower|raise)\b)")
_ABBREVIATION = r"(?<!\bmr)(?<!\bmrs)(?<!\bdr)(?<!\bst)(?<!\bft)(?<!\bvs)(?<!\bjr)"
_SENTENCE = re.compile(_ABBREVIATION + r"[.!?]+(?=\s|$)", re.I)
# Beside the request itself, these may be said too.
_HARMLESS = re.compile(r"^(?:(?:open|launch|start) (?:the )?spotify|thank you|thanks|"
                       r"please|jarvis|hey jarvis)?$")
_SPOTIFY = re.compile(r"\s*\b(?:on|in|from) spotify\b")

# Not the name of a song: the whole list, a place in it, or what is playing.
_NO_NAME = re.compile(r"(?:(?:the|a|an|this|that|some|any|my|one|all|another|random|next|"
                      r"previous|last|latest|new|first)\s*|(?:songs?|music|tracks?|gaana|gana|"
                      r"something|anything|everything|shuffle|it|more)\s*)*")
# A film, a video or a question: not a song, unless he says "liked songs" or "playlist".
_OTHER_THING = re.compile(r"\b(?:netflix|youtube|prime|hotstar|apple tv|video|videos|"
                          r"trailer|movie|film|lyrics|meaning|news|recipe|translation|"
                          r"dubbed|episode|season|how|what|why|who)\b")
_NEEDS_SONGS = ("light", "lite", "lights", "live", "line", "lied", "lyked", "life",
                "lifes", "like")


def spell(text: str) -> str:
    """"Seedhe Maut", however speech-to-text or Claude spells it (design note)."""
    return _SEEDHE_MAUT.sub("Seedhe Maut", text or "")


def key(name: str) -> str:
    """How a name sounds, for comparing spellings: "Meetha Paani" = "mita pani"."""
    k = " ".join(name_words(plain(name).replace("'", "").replace("’", "")))
    k = k.replace("ee", "i").replace("aa", "a").replace("oo", "u")
    k = re.sub(r"(?<=[bcdfgjklmnpqrstvwxz])h", "", k)
    k = re.sub(r"([a-z])\1+", r"\1", k)
    return k.replace(" ", "")


def _alike(a: str, b: str) -> float:
    return difflib.SequenceMatcher(None, a, b).ratio() if a and b else 0.0


def _liked(part: str) -> bool:
    from .quicklane import LIKED_WORDS
    if re.fullmatch(r"favou?rites?(?: songs?| tracks?| music)?(?: playlist| list)?", part):
        return True
    m = re.fullmatch(rf"(?P<word>{LIKED_WORDS})(?P<rest>(?: (?:songs?|tracks?|music))?"
                     rf"(?: playlist| list)?)", part)
    # "light / live / line songs" is how his mic gives "liked songs"; "light" alone isn't.
    return bool(m) and (bool(m.group("rest")) or m.group("word") not in _NEEDS_SONGS)


def resolve(part: str) -> tuple[str, bool] | None:
    """(the list's name, did he say "playlist") for the words naming a list, else None."""
    part = re.sub(r"^(?:my|the) ", "", part.strip())
    said_playlist = bool(re.search(r"\b(?:playlist|play list)\b", part))
    if _liked(part):
        return LIKED, True
    core = re.sub(r" (?:playlist|play list|list)$", "", part)
    short = re.sub(r" (?:songs?|list|tracks)$", "", core)
    for words in dict.fromkeys((core, short)):
        k = key(words)
        if not k:
            continue
        best, score_ = None, 0.0
        for name, others in LISTS.items():
            for known in (name,) + others:
                kk = key(known)
                s = 1.0 if kk == k else (_alike(k, kk) if kk[:1] == k[:1] else 0.0)
                if s > score_:
                    best, score_ = name, s
        if score_ >= NEAR_LIST:
            return best, said_playlist
    if said_playlist and short and len(short.split()) <= 5 and \
            not _NO_NAME.fullmatch(short):
        return short, True
    return None


def _song(words: str) -> str:
    """The song's own words out of "the song X", "songs by X", "a X song"."""
    s = words.strip()
    s = re.sub(r"^(?:the |a )?(?:song|track|gaana|gana)(?: called| named)? (?=\S)", "", s)
    s = re.sub(r"^(?:some |any )?(?:songs?|tracks?|music) (?:by|from|of) ", "", s)
    s = re.sub(r"^(?:some|any) (?=\S)", "", s)
    m = re.fullmatch(r"(?:a|an|one) (.+?) (?:song|track)", s)
    if m:
        s = m.group(1)
    return re.sub(r"(?<=\S) (?:songs?|tracks?|gaana|gana)$", "", s).strip()


def _check(song_words: str, list_words: str, piece: str) -> tuple[str, str] | None:
    """(song, list) when these two read as a named song and one of his lists."""
    from . import brain
    found = resolve(list_words)
    if found is None:
        return None
    name, sure = found
    song = _song(song_words)
    if not song or len(song.split()) > 12 or _NO_NAME.fullmatch(song):
        return None
    if brain.nth_song(piece) or brain._TOP_SONGS.search(piece) or \
            re.search(r"\badd\b.+\bto\b", piece):
        return None
    if not sure and _OTHER_THING.search(song):
        return None
    return song, name


def _in_piece(piece: str) -> tuple[str, str, bool] | None:
    """(song, list, the request starts here) in one piece of what he said."""
    m = _FROM_FIRST.match(piece)
    if m:
        got = _check(m.group("song"), m.group("list"), piece)
        if got:
            return got + (True,)
    m = _HINGLISH.match(piece)
    if m:
        got = _check(m.group("song"), m.group("list"), piece)
        if got:
            return got + (True,)
    for verb in _VERB_RX.finditer(piece):
        if _NOT.search(piece[:verb.start()]):
            return None
        rest = piece[verb.end():]
        for prep in reversed(list(_PREP.finditer(rest))):
            got = _check(rest[:prep.start()], rest[prep.end():], piece)
            if got:
                return got + (verb.start() == 0,)
    return None


def _pieces(text: str) -> list[str]:
    from . import brain
    from .commands import normalize
    out = []
    for sentence in _SENTENCE.split(text or ""):
        s = normalize(sentence)
        s = _SPOTIFY.sub("", brain.drop_screens(s)).strip()
        out.extend(p.strip() for p in _NEXT.split(s) if p.strip())
    return out


def _heard(text: str, low: str) -> str:
    """The song in the hearing's own letters (names keep their case)."""
    from .quicklane import _said
    return spell(re.sub(r"\.(?=\s|$)", "", _said(text, low)).strip(" .,!?;:\"'"))


def _find(text: str):
    """(the answer, the request starts with its verb, the other pieces) or None."""
    pieces = _pieces(text)
    for i, piece in enumerate(pieces):
        got = _in_piece(piece)
        if got:
            song, name, at_start = got
            args = {"song": _heard(text, song), "list": name}
            from .brain import screen_number
            screen = screen_number(text, strict=True)
            if screen:
                args["monitor"] = screen
            return args, at_start, pieces[:i] + pieces[i + 1:]
    return None


def request(text: str | None) -> dict | None:
    """{"song", "list"[, "monitor"]} when the words name a song in one of his lists."""
    got = _find(text or "")
    return got[0] if got else None


def decide(text: str, alt: str | None = None):
    """("playlist_song", args) with no model, else None. The whole request must be this
    (it starts with the verb; nothing else is asked) and a second hearing must agree."""
    from .brain import talks_to_others
    got = _find(text or "")
    if got is None or talks_to_others(text):
        return None
    args, at_start, others = got
    if not at_start or any(not _HARMLESS.match(p) for p in others):
        return None
    if alt and alt.strip():
        other = request(alt)
        if other is None or other["list"] != args["list"] or \
                _alike(key(other["song"]), key(args["song"])) < NEAR_SONG:
            return None
    return "playlist_song", args


# ---- Comparing a song with a row of the list -------------------------------------------

def _plain_title(title: str) -> str:
    """"Kesariya (From "Brahmastra")" and "Echo - Remix" without what is added on."""
    return re.sub(r"\s*[(\[].*?[)\]]|\s+-\s+.*$", "", title or "").strip()


# Another recording of a song, when it stands in what is added on to its title.
_VERSION = re.compile(r"\b(?:karaoke|instrumental|cover|tribute|live|remix|sped[ -]?up|slowed|"
                      r"reverb|nightcore|lo-?fi|8d|acoustic|mashup|made famous|"
                      r"originally performed|in the style of)\b")


def other_version(asked: str, title: str) -> bool:
    """Is the title a live / karaoke / sped up ... version he didn't ask for? Only by what
    is added on ("Echo - Live", "Echo (Karaoke Version)"), never by the name ("Live Forever")."""
    added = " ".join(re.findall(r"[(\[].*?[)\]]|\s-\s.*$", plain(title)))
    said = plain(asked)
    return any(v not in said for v in _VERSION.findall(added))


def _words(text: str) -> list[str]:
    return [key(w) for w in re.findall(r"(?:[\w']|[\u0900-\u0dff])+", text or "") if key(w)]


def score(song: str, title: str, artists: str = "") -> int:
    """How well a row fits the song he named; 0 = not at all."""
    s, t = key(song), key(title)
    if not s or not t:
        return 0
    if s == t:
        return 100
    if s == key(_plain_title(title)):
        # Under the plain song, also with the +10 for its artist (100 is played at once).
        return 85 if other_version(song, title) else 95
    best = 0
    want, have = _words(song), _words(title)
    if want and have[:len(want)] == want or t.startswith(s) and len(s) >= 5:
        best = 80
    elif t.find(s) >= 0 and len(s) >= 4:
        best = 70
    near = max(_alike(s, t), _alike(s, key(_plain_title(title))))
    if near >= 0.8:
        best = max(best, 60 + int((near - 0.8) * 50))
    if len(s) >= 4 and s in key(artists):
        best = max(best, 50)
    everything = key(f"{title} {artists}")
    if want and all(w in everything for w in want):
        best = max(best, 45)
    if " by " in song.lower():
        name, by = re.split(r"(?i)\s+by\s+(?!.*\s+by\s+)", song, maxsplit=1)
        if key(by) and key(by) in key(artists):
            first = score(name, title, artists)
            if first:
                best = max(best, first + 10)
    return best


def alike(song: str, title: str) -> float:
    return max(_alike(key(song), key(title)), _alike(key(song), key(_plain_title(title))))


def known_names() -> list[str]:
    """His song and artist names from the name dictionary (data/vocab.json)."""
    try:
        data = json.loads(VOCAB.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return []
    out: list[str] = []
    for k in _VOCAB_KEYS:
        for item in data.get(k) or []:
            name = item.get("name") if isinstance(item, dict) else item
            if isinstance(name, str) and name.strip():
                out.append(name.strip())
    return list(dict.fromkeys(out))


def correct(song: str, known: list[str]) -> str:
    """The name of his that the song sounds like ("Kesaria" -> "Kesariya"), or ""."""
    want = key(song)
    best, near = "", 0.8
    for name in known:
        s = _alike(want, key(name))
        if s >= near and name.lower() != song.lower():
            best, near = name, s
    return best
