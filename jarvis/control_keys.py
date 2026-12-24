"""Control mode: may this key be pressed at once in this program?

A short list is harmless everywhere (arrows, page keys, copy, find, zoom, Escape). Any other key
goes at once only where its effect is known: in this program or on this site, or when his own words
order that effect ("bookmark this" for Ctrl+D) or name the key itself. What moves things to a bin,
archives or overwrites asks and says so; the rest asks because nobody knows what it does there. The
same key is harmless in one program and deletes in the next: Ctrl+D bookmarks, duplicates a slide,
fills cells over, or puts files in the Recycle Bin.

Pure: no Windows. Enter, Space on a button and closing keys have their own rules (control_hands)."""
from __future__ import annotations

import re
from dataclasses import dataclass

from . import agent
from .control_kinds import clean, terminal

_MOVES = agent.NAV_KEYS
_SIGNS = dict(zip("!@#$%^&*()", "1234567890"))
_SIGNS |= {"<": ",", ">": ".", "?": "/", ":": ";", "~": "`", "_": "-", "{": "[", "}": "]"}
_TYPED = {f"shift+{plain}": sign for sign, plain in _SIGNS.items()}


def combo(mods, k: str) -> str:
    """One spelling for a key: "shift+3" is "#", the way the page gets it."""
    if list(mods) == ["shift"] and k in _SIGNS:
        return k
    c = "+".join([*sorted(mods), k])
    return _TYPED.get(c, c)


def _set(text: str) -> frozenset:
    return frozenset(text.split())


# Move, mark, copy, look for: in no program do they change anything.
_EVERYWHERE = frozenset(
    {*_MOVES, *(f"{m}+{k}" for m in ("shift", "ctrl", "ctrl+shift") for k in _MOVES)}) - {
        "ctrl+escape", "ctrl+shift+escape"} | _set(
    "ctrl+a ctrl+c ctrl+insert ctrl+f f3 shift+f3 f6 alt+left alt+right")
_ZOOM = _set("ctrl++ ctrl+- ctrl+= ctrl+0 ctrl+shift+= ctrl+shift++")
# Every program that has them means the same by them.
_USUAL = _ZOOM | _set("ctrl+s ctrl+z ctrl+p ctrl+o")
_IN_A_BOX = _set("ctrl+x ctrl+v ctrl+shift+v shift+insert ctrl+z ctrl+y ctrl+shift+z ctrl+b ctrl+i "
                 "ctrl+u ctrl+backspace ctrl+delete delete backspace shift+delete ctrl+k")
_OFFICE = _USUAL | _IN_A_BOX | _set("ctrl+n ctrl+g ctrl+h f12 f7 alt+up alt+down ctrl+f1")
_RELOADS = _set("f5 ctrl+f5 shift+f5 ctrl+r ctrl+shift+r")
_BROWSER = _USUAL | _RELOADS | _set(
    "ctrl+y ctrl+t ctrl+n ctrl+l ctrl+g ctrl+h ctrl+j ctrl+u ctrl+1 ctrl+2 ctrl+3 ctrl+4 ctrl+5 "
    "ctrl+6 ctrl+7 ctrl+8 ctrl+9 ctrl+shift+t ctrl+shift+b ctrl+shift+o ctrl+shift+g f11 / ? "
    "alt+up alt+down alt+home")
_PLAYER = _set("space f m")
_PROGRAMS = {
    "winword.exe": _OFFICE | _set("ctrl+e ctrl+l ctrl+r ctrl+j ctrl+t ctrl+m ctrl+d ctrl+1 ctrl+2 "
                                  "ctrl+5 f5 ctrl+shift+n ctrl+shift+l ctrl+shift+c ctrl+shift+> "
                                  "ctrl+shift+<"),
    "excel.exe": _OFFICE - _ZOOM - {"delete", "backspace", "ctrl+delete", "shift+delete"} |
    _set("f2 f4 f5 f9 ctrl+l ctrl+t ctrl+1 ctrl+5 alt+= ctrl+shift+l ctrl+` shift+f11"),
    "powerpnt.exe": _OFFICE | _set("f5 shift+f5 ctrl+m ctrl+d ctrl+e ctrl+l ctrl+r ctrl+j ctrl+t "
                                   "b w space"),
    "onenote.exe": _OFFICE | _set("f11 ctrl+m ctrl+t ctrl+1 ctrl+2 ctrl+e"),
    "explorer.exe": _ZOOM | _set("f2 f4 f5 f11 alt+up alt+down alt+enter alt+p ctrl+n ctrl+shift+n "
                                 "ctrl+t ctrl+l ctrl+e ctrl+x ctrl+v backspace ctrl+shift+e"),
    "notepad.exe": _USUAL | _IN_A_BOX | _set("ctrl+y ctrl+n ctrl+g ctrl+h ctrl+t ctrl+shift+n f11"),
    "wordpad.exe": _USUAL | _IN_A_BOX | _set("ctrl+n ctrl+h ctrl+e ctrl+l ctrl+r ctrl+j"),
    "mspaint.exe": _USUAL | _set("ctrl+y ctrl+n ctrl+e ctrl+w ctrl+r ctrl+g f11"),
    **dict.fromkeys(("code.exe", "cursor.exe"), _USUAL | _IN_A_BOX - {"ctrl+k"} | _set(
        "ctrl+y ctrl+n ctrl+g ctrl+h ctrl+b ctrl+j ctrl+e ctrl+/ ctrl+` ctrl+, ctrl+d ctrl+l "
        "ctrl+shift+p ctrl+shift+f ctrl+shift+e ctrl+shift+o ctrl+shift+m f1 f2 f12 f11")),
    **dict.fromkeys(("acrobat.exe", "acrord32.exe", "foxitpdfreader.exe", "sumatrapdf.exe"),
                    _USUAL | _set("ctrl+1 ctrl+2 ctrl+3 ctrl+l ctrl+h ctrl+g ctrl+shift+n f4 "
                                  "f5 f8 f11 space")),
    "vlc.exe": _PLAYER | _USUAL | _set("s n p l r t v b a c g h j k e z [ ] - + = "
                                       "ctrl+l ctrl+h ctrl+t f11"),
    "spotify.exe": _ZOOM | _set("space ctrl+s ctrl+r ctrl+l ctrl+k ctrl+z ctrl+n"),
    "photos.exe": _ZOOM | _set("space f5 f11 ctrl+p"),
    **dict.fromkeys(("wmplayer.exe", "microsoft.media.player.exe", "mpc-hc.exe", "mpc-hc64.exe",
                     "mpc-be64.exe", "potplayermini64.exe", "potplayermini.exe"),
                    _PLAYER | _set("ctrl+p f11 ctrl+o")),
}
_VIDEO = re.compile(r"(?:^|\.)(?:youtube|netflix|primevideo|(?:jio)?hotstar|jiocinema|disneyplus|"
                    r"sonyliv|zee5|twitch|vimeo|dailymotion|coursera|udemy|ted|spotify|mxplayer|"
                    r"crunchyroll)\.[a-z]{2,4}$|^tv\.apple\.com$|"
                    r"^(?:www\.)?amazon\.(?:com|in)$", re.I)
_VIDEO_KEYS = _PLAYER | _set("k j l c")
_FEEDS = re.compile(r"(?:^|\.)(?:x|twitter|reddit|github|feedly)\.com$", re.I)
# Programs in a page, which take the browser's keys for their own.
_APP_PAGES = re.compile(r"(?:^|\.)(?:docs\.google\.com|office\.com|officeapps\.live\.com|"
                        r"figma\.com|canva\.com|airtable\.com|photopea\.com|miro\.com|"
                        r"sharepoint\.com|notion\.(?:so|com|site))$", re.I)
_APP_KEYS = _USUAL | _set("ctrl+y ctrl+t ctrl+n ctrl+h f5 f11 ctrl+shift+t / ?")

# What a key does there that he may not mean, and the words that order just that.
_FILLS = r"\b(?:fill|copy (?:it |this )?(?:down|right|across)|same (?:as|for) (?:above|all))\b"
_DOES = (
    (r"explorer\.exe", "ctrl+z ctrl+y", "undoes or repeats the last thing done to a file",
     r"\b(?:undo|redo|take .*back|wapas|put .*back)\b"),
    (r"excel\.exe|docs\.google\.com", "ctrl+d ctrl+r", "fills the selected cells with the ones "
     "beside them, over what is there", _FILLS),
    (r"excel\.exe", "ctrl+-", "deletes the selected cells", ""),
    (r"excel\.exe", "ctrl++ ctrl+= ctrl+shift+= ctrl+shift++", "puts new cells in",
     r"\b(?:insert|add|new)\b"),
    (r"excel\.exe", "ctrl+0 ctrl+9", "hides the selected columns or rows", r"\bhide\b"),
    (r"excel\.exe", "delete backspace ctrl+delete", "empties the selected cells",
     r"\b(?:empty|clear|blank|remove|delete|erase|hata\w*|khali)\b"),
    (r"excel\.exe", "f11", "makes a new sheet with a chart", r"\bchart\b"),
    (r"excel\.exe", "ctrl+e", "fills the column by its own guess", r"\bflash\b|\bfill\b"),
    (r"notepad\.exe", "f5", "writes the date and time", r"\b(?:date|time)\b"),
    (r"notepad\.exe", "ctrl+e", "searches the web for what is marked", r"\bsearch\b"),
    (r"(?:code|cursor)\.exe", "f5 ctrl+f5", "runs the program", ""),
    (r"(?:code|cursor)\.exe", "ctrl+shift+k", "deletes the line",
     r"\b(?:delete|remove)\b.*\bline\b"),
    (r"(?:.*\.)?trello\.com", "c", "archives the card", r"\barchive\b"),
    (r"(?:.*\.)?(?:x|twitter)\.com", "l", "likes the post", r"\b(?:like|unlike|heart)\b"),
    (r"(?:.*\.)?(?:x|twitter)\.com", "t", "reposts it", ""),
    (r"(?:.*\.)?(?:x|twitter)\.com", "x b u", "blocks or mutes somebody", ""),
    (r"(?:.*\.)?reddit\.com", "a z", "votes on the post", r"\b(?:up|down) ?vote\b"),
    (r"(?:.*\.)?reddit\.com", "s", "saves the post", r"\bsave\b"),
)
_DOES = tuple((re.compile(at, re.I), _set(ks), what, words and re.compile(words, re.I))
              for at, ks, what, words in _DOES)
# What most programs mean by it: enough when he orders just that.
_MEANS = {k: re.compile(p, re.I) for k, p in {
    "ctrl+b": r"\bbold\b", "ctrl+i": r"\bitalic", "ctrl+u": r"\bunderline", "ctrl+y": r"\bredo\b",
    "ctrl+shift+z": r"\bredo\b", "ctrl+n": r"\bnew\b", "ctrl+t": r"\bnew tab\b",
    "ctrl+d": r"\b(?:book ?mark|favou?rites?)\b|\bsave (?:this|the) (?:page|site)\b",
    "ctrl+shift+n": r"\b(?:incognito|private|new window)\b",
    "f12": r"\b(?:dev(?:eloper)? ?tools|inspect|save as)\b", "f11": r"\bfull ?screen\b",
    "ctrl+shift+i": r"\b(?:dev(?:eloper)? ?tools|inspect)\b"}.items()}
_ONLY_IN_A_BROWSER = {"ctrl+d", "ctrl+t", "ctrl+shift+n", "ctrl+shift+i"}

# These have a bin: what goes there can be put back.
_BINS = re.compile(r"(?:^|\.)(?:drive\.google\.com|photos\.google\.com|keep\.google\.com|"
                   r"calendar\.google\.com|onedrive\.live\.com|sharepoint\.com|"
                   r"dropbox\.com|icloud\.com|box\.com|notion\.(?:so|com)|"
                   r"mail\.google\.com|outlook\.(?:live|office|office365)\.com|"
                   r"mail\.yahoo\.com|mail\.proton\.me|mail\.zoho\.com)$", re.I)
_BIN_EXES = {"explorer.exe", "photos.exe", *agent.MAIL_EXES}
_IN_THE_BIN = re.compile(r"^\W*(?:\(\d+\)\W*)?(?:trash|(?:recycle )?bin|deleted(?: items| files)?|"
                         r"recently deleted)\b(?!\W*\w+\.\w)", re.I)


# The keys that put it there: Delete everywhere, the others in these alone.
_TO_BIN = {"delete": None, "shift+delete": None, "#": re.compile(r"google\.com$", re.I),
           "ctrl+d": re.compile(r"outlook|^olk|^explorer\.exe$", re.I)}


def has_bin(exe: str, host: str, title: str = "") -> bool:
    """Does what is deleted here go to a bin, to be put back from? Not in the bin itself."""
    return (_BINS.search(host) is not None if host else exe in _BIN_EXES) and \
        not in_the_bin(title)


def in_the_bin(title: str) -> bool:
    return _IN_THE_BIN.search(title or "") is not None


# ---- did he name the key himself? ----------------------------------------------------------------

_SAYS = {"ctrl": r"(?:ctrl|control|ctl)", "shift": "shift", "alt": "(?:alt|option)",
         "escape": "esc(?:ape)?", "delete": "del(?:ete)?", "pageup": "page ?up",
         "pagedown": "page ?down", "+": r"(?:\+|plus)", "-": r"(?:-|minus|dash|hyphen)",
         "=": r"(?:=|equals?(?: sign)?)", "/": r"(?:/|(?:forward )?slash)",
         "?": r"(?:\?|question mark)",
         "#": r"(?:#|hash(?:tag)?|pound(?: sign)?)", "*": r"(?:\*|star|asterisk)",
         ",": r"(?:,|comma)", ".": r"(?:\.|dot|period|full stop)", "`": r"(?:`|back ?tick)",
         "space": r"space(?: ?bar)?"}
_PRESS = r"(?:press|hit|tap|push|use|type|key|button|shortcut|dab\w+)"


def named(mods, k: str, his: str) -> bool:
    """Did he say this very key: "press control D", "hit F5", "F dabao"?"""
    one = _SAYS.get(k) or re.sub(r"(?<=f)(?=\d)", " ?", re.escape(k))
    whole = r"[\s+-]*(?:(?:and|plus|key)\s+)?".join([*(_SAYS.get(m, m) for m in mods), one])
    his = " ".join(str(his or "").split())
    # "press a button" names no key A.
    end = r"(?![\w'])" if mods or not k.isalpha() or len(k) > 1 else \
        r"[\"']?\s*(?:$|[,.;!?]|(?:key|and|then|on|in|to|for|once|twice|again|now|please|\d)\b)"
    if mods and re.search(rf"(?<!\w){whole}{end}", his, re.I):
        return True
    return not mods and re.search(
        rf"(?<!\w){_PRESS}\s+(?:on\s+|the\s+|key\s+|letter\s+|button\s+){{0,3}}[\"']?{whole}{end}|"
        rf"(?<!\w){whole}[\"']?\s+(?:key|button|dab\w+)\b", his, re.I) is not None


# ---- the rule ------------------------------------------------------------------------------------

@dataclass(frozen=True)
class Key:
    """This key waits for his "allowed". what: "delete", "reload" or "key"; does: its effect, in
    words that follow "it"; "" when nobody knows."""
    what: str
    does: str = ""
    for_good: bool = False


_LOOKING = _set(
    "ctrl+a ctrl+c ctrl+f ctrl+z ctrl+0 ctrl++ ctrl+= ctrl+- ctrl+tab ctrl+home ctrl+end "
    "ctrl+left ctrl+right alt+left alt+right alt+up alt+down ctrl+insert f2 f3 f6 f11 f5 "
    "shift+f5 ctrl+pageup ctrl+pagedown ctrl+shift+tab") | _MOVES | {
        f"shift+{k}" for k in _MOVES}
_BY_PAGE = {"look": _LOOKING, "chat": _LOOKING | _set(
    "ctrl+y ctrl+b ctrl+i ctrl+k ctrl+shift+z ctrl+shift+left ctrl+shift+right "
    "ctrl+shift+home ctrl+shift+end ctrl+shift+t")}


def judge(mods, k: str, page: str, exe: str, host: str, title: str, box: bool, his=(),
          care: str = "", deals: bool = False) -> Key | None:
    """None: it goes at once. his: what he said, in all its hearings; care, deals: as Place has
    them."""
    c, at = combo(mods, k), host or exe
    said = [clean(s) for s in his if s]
    if terminal(exe):
        return None if k in _MOVES and not mods or c == "ctrl+c" else Key("key")
    if c in _RELOADS and (care == "money" or deals):
        return Key("reload")
    if _known(c, page, exe, host, box, title) or c in _EVERYWHERE and page not in (
            *_BY_PAGE, "blocked"):
        return None
    if not box and c in _TO_BIN and (page == "look" or has_bin(exe, host)) and (
            _TO_BIN[c] is None or _TO_BIN[c].search(at)):
        good = in_the_bin(title) or c == "shift+delete"
        return Key("delete", "deletes for good what is selected" if good else
                   "moves what is selected to the bin", good)
    for where, ks, does, words in _DOES:
        if c in ks and where.fullmatch(at):
            return None if words and page == "ok" and any(map(words.search, said)) else \
                Key("delete" if does.startswith("deletes") else "key", does)
    if page == "ok" and k not in ("delete", "backspace"):
        means = _MEANS.get(c)
        fits = means is not None and any(map(means.search, said)) and not (
            c in _ONLY_IN_A_BROWSER and exe not in agent.BROWSERS) and not (
            c == "ctrl+d" and _APP_PAGES.search(host))
        if fits or care not in ("money", "account") and not deals and c not in _PASTES and any(
                named(mods, k, s) for s in (*his, *said)):
            return None
    if k in ("delete", "backspace"):
        return Key("key", "may delete what is selected")
    return Key("key")


_PASTES = _set("ctrl+v ctrl+shift+v shift+insert ctrl+x")


# Its cells and its two-part shortcuts are no plain text box.
_OWN_BOX = {"excel.exe", "code.exe", "cursor.exe"}


def _known(c: str, page: str, exe: str, host: str, box: bool, title: str) -> bool:
    """Is it known to do nothing that matters in this program, on this page?"""
    if page in _BY_PAGE or page == "blocked":
        return c in _BY_PAGE.get(page, _LOOKING) or box and c in _IN_A_BOX - {"ctrl+k", "ctrl+u"} \
            or exe in agent.BROWSERS and c in _set("ctrl+t ctrl+shift+t ctrl+n ctrl+l")
    if box and c in _IN_A_BOX and exe not in _OWN_BOX:
        return True
    if exe in _PROGRAMS and not host:
        return c in _PROGRAMS[exe]
    if re.match(r"calc", exe) or exe in agent.APP_HOSTS and re.match(r"calculator", title, re.I):
        return len(c) == 1 or c in _USUAL | {"backspace", "delete", "f9"}
    if exe not in agent.BROWSERS and not host:
        return c in _USUAL
    if _APP_PAGES.search(host):
        return c in _APP_KEYS
    return c in _BROWSER or not box and bool(
        _VIDEO.search(host) and (c in _VIDEO_KEYS or c.isdigit() or c in _set(", .") or
                                 "youtube" in host and c in _set("< > i t shift+n shift+p s r")) or
        _FEEDS.search(host) and c in _set("j k ."))
