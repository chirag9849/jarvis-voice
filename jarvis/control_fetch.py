"""Control mode's downloads: the rules, without Windows (owner's yes 2026-12-22, message 328).

At once: documents, pictures and spreadsheets, when HE asks for it in the words of this turn,
or of the turn it directly goes on from. Everything else waits for his "allowed" (message 334):
programs, installers, archives, macro files, one more than he asked for, or a download that a
page, a title or an earlier task asks for. One request is one item; "all of them" is at most
ALL. The normal path and jarvis/agent.py's own list are not changed by this: only
jarvis/control_hands.py uses it.

- asked(said): how many downloads his words ask for (0 = none).
- named(name, role): is this a Download / Save as / Export control?
- wrong_type(...): what other kind of file it is, from its address or name, before the click.
- warned(): the browser's own "this file may be dangerous".
- Watch: what arrived in the Downloads folder since the click, and whether it is complete.
"""
from __future__ import annotations

import os
import re
from dataclasses import dataclass, field
from urllib.parse import parse_qsl, quote, unquote, urlsplit

ALL = 25                   # "all of them": never more than this in one request
STILL_S = 0.2              # a new file is complete once its size held this long

OK = frozenset("pdf doc docx xls xlsx csv ppt pptx txt rtf odt ods jpg jpeg png webp gif heic "
               "svg".split())
PROGRAMS = frozenset("exe msi msix msixbundle appx appxbundle appinstaller bat cmd ps1 psm1 vbs "
                     "vbe js jse wsf wsh scr com lnk url reg hta jar cpl msc pif application "
                     "appref-ms dll sys crx xpi vsix apk xapk ipa dmg pkg deb rpm appimage sh "
                     "run command py pyw chm inf gadget xll settingcontent-ms".split())
ARCHIVES = frozenset("zip rar 7z tar gz tgz bz2 xz zst cab iso img vhd vhdx z arj lzh ace "
                     "001".split())
MACROS = frozenset("docm dotm xlsm xltm xlam xlsb pptm potm ppam ppsm sldm".split())
OTHER = frozenset("mp3 mp4 m4a m4v mkv mov avi wav flac ogg webm wmv saved json xml sql db "
                  "ttf otf woff psd ai epub mobi html htm mht mhtml".split())
# What a web page's own address may end with: that says nothing about the file behind it.
_PAGES = frozenset("html htm mht mhtml com xml json db ai run sh py url".split())
_PARTIAL = re.compile(r"(?:\.(?:crdownload|part|partial|opdownload|download|tmp)|~)$", re.I)

_SAVES = r"save (?:as(?! draft)|image|picture|photo|pdf|file|document|a copy|" \
         r"to (?:my |this )?(?:device|computer|pc|disk|downloads))"
_WORD = re.compile(rf"\b(?:download|export|{_SAVES})\b", re.I)
_START = re.compile(rf"^\W*(?:(?:click|tap|press)(?: here)? to )?(?:download|export|{_SAVES})\b",
                    re.I)
_BUTTONS = {"ButtonControl", "SplitButtonControl", "MenuItemControl"}
_NEVER = {"CheckBoxControl", "RadioButtonControl", "ComboBoxControl", "EditControl",
          "SliderControl", "DocumentControl", "TabItemControl"}


def named(name: str, role: str, address: str = "") -> bool:
    """A control that fetches a file, by its name. The title of a page about downloading (a
    long link, not to a file) is not one."""
    n = " ".join(str(name or "").split())
    if role in _NEVER or not _WORD.search(n):
        return False
    if len(n.split()) <= 4 or role in _BUTTONS and _START.match(n):
        return True
    return bool(_START.match(n)) and bool(_ends(address) & (OK | PROGRAMS | ARCHIVES | MACROS))


def plain(name: str, dialog: bool = False) -> str:
    """The name without its download word, for every other rule: "Download and install" is
    still an install, "Buy and download" still a purchase."""
    n = _WORD.sub("Fetch", str(name or ""))
    return re.sub(r"^\W*save\W*$", "Fetch", n, flags=re.I) if dialog else n


# ---- his words -----------------------------------------------------------------------------

_SPLIT = re.compile(r"[.;:!?\n]+|,|\b(?:and|then|but|aur|phir)\b", re.I)
_LEAD = re.compile(r"^\W*(?:(?:(?:can|could|will|would) you|i (?:want|need|would like)"
                   r"(?: you)? to|i'?d like(?: you)? to|let'?s|go ahead|please|kindly|just|also|"
                   r"now|yes|yeah|ok|okay|sure|no|actually|only|instead|first|hey|jarvis|so)\b"
                   r"\W*)+", re.I)
_TALK = re.compile(r"\b(?:is|was|are|has|had|did|does|speed|folder|page|history|list|manager|size|"
                   r"time|bar|kar (?:rah|diya|liya|chuk)\w*|started|finished|failed|stopped|"
                   r"works?|ho|hua|hui|raha|rahi|gaya)\b", re.I)
_NOT_FILE = re.compile(r"\b(?:later|playlist|favou?rites?|bookmarks?|wish ?list|cart|liked|library|"
                       r"changes|settings|progress|time|money|tabs?|notes?|reminder|password|"
                       r"contact|number)\b", re.I)
_PRESS = re.compile(r"^(?:click|press|hit|tap|use|choose|select)\s+(?:on\s+)?(?:the\s+|that\s+)?"
                    r"(?:\w+\s+){0,2}(?:download|export|save as)\b", re.I)
_HINDI = re.compile(r"\b(?:download|save|export)\s+(?:kar(?:o|do|na|de|den|dena|dijiye|ke)?|"
                    r"kijiye)\b(?!\s+(?:rah|di|li|chuk))|(?:डाउनलोड|सेव|एक्सपोर्ट)\s*कर(?!\s*रह)",
                    re.I)
_NO = re.compile(r"\b(?:don'?t|do not|never|not|no need to|without|instead of|rather than|stop|"
                 r"cancel|avoid)\s+(?:\w+\s+){0,2}?(?:download|sav|export)|"
                 r"\b(?:download|save|export)\s+(?:mat|nahi|na)\b|(?:डाउनलोड|सेव)\s*(?:मत|नहीं)",
                 re.I)
_DROP = re.compile(r"^\W*(?:never ?mind|forget (?:it|that|about)|leave it|cancel(?: it| that)?$|"
                   r"stop(?: it)?$|rehne do|chhodo)", re.I)
_OTHERS = re.compile(r"\b(?:told|tells?|asked|asks|he said|she said|they said|says?|saying|"
                     r"written|reads)\b", re.I)
_MINE = re.compile(r"\bi(?:'ve| have)? (?:said|told you|asked you)\b|\bas i say\b", re.I)
_EVERY = re.compile(r"(?<!with )(?<!of )(?<!for )\ball (?:of )?(?:them|these|those|the|my|\w+s)\b|"
                    r"\b(?:them|these|those|it) all\b|\bevery(?:thing)?\b|\beach\b|"
                    r"\b(?:download|save|export) all\b|\b(?:sab|saare|saari)\b|सब", re.I)
_ALONE = re.compile(r"^\W*(?:yes |yeah |ok |no )?\W*(?:all|every|everything|sab|saare)\b", re.I)
_OTHER_ASK = re.compile(r"^\W*(?:(?:no|just|please|can you|could you)\W+)*(?:explain|tell|what|why|"
                        r"how|who|when|summari[sz]e|read|describe)\b", re.I)


def _clause(c: str) -> int:
    """How many downloads one part of a sentence asks for."""
    c = _LEAD.sub("", c).strip()
    m = re.match(r"(download|export|save)\b(.*)", c, re.I | re.S)
    hit = bool(_PRESS.match(c) or _HINDI.search(c) or
               re.match(r"(?:get|have|i (?:want|need))\b.*\bdownloaded\b", c, re.I))
    if m and not hit:
        rest = " ".join(m[2].split()[:2])
        hit = not _TALK.match(rest) and not (m[1].lower() == "save" and
                                             (_NOT_FILE.search(m[2]) or not m[2].strip()))
    if not hit:
        return 0
    return ALL if _EVERY.search(c) else 2 if re.search(r"\b(?:both|dono)\b", c, re.I) else 1


def asked(said) -> int:
    """How many files he asks for himself, now: 0, 1, 2 ("both") or ALL. What the last part of
    his words says counts: "download it. No, don't download it" is 0."""
    words, request = str(said or ""), str(getattr(said, "request", "") or said or "")
    if request != words and _OTHER_ASK.match(words):
        request = words                              # his answer was another request
    n = 0
    for sentence in re.split(r"[.!?\n]+", re.sub(r"[\"\u201c][^\"\u201d]*[\"\u201d]", " ",
                                                request)):
        others = _OTHERS.search(_MINE.sub(" ", sentence))
        at = 0
        for part in _SPLIT.split(sentence):
            spot = sentence.find(part, at)
            at = spot + len(part)
            if _NO.search(part) or _DROP.match(part):
                n = 0
                continue
            if others and (others.start() < spot or re.search(
                    r"\b(?:it|he|she|they|page|button|site) (?:says?|said)\b", part, re.I)):
                continue                             # somebody else's words
            k = _clause(part)
            if k:
                n = max(n, k)
            elif n and _ALONE.match(part):
                n = ALL
    return n


# ---- what kind of file ---------------------------------------------------------------------

def _ends(address: str) -> set[str]:
    """The file endings an address names: its path's, and those of a file in its query."""
    a = str(address or "").strip()
    if not a or a.lower().startswith(("data:", "javascript:")):
        return set()
    try:
        u = urlsplit(a[5:] if a.lower().startswith("blob:") else a)
        names = [u.path] + [urlsplit(v).path if "://" in v else v
                            for _, v in parse_qsl(u.query)]
    except ValueError:
        return set()
    out = set()
    for i, n in enumerate(names):
        leaf = re.split(r"[\\/]", unquote(n).rstrip("\\/ ."))[-1]
        for piece in {leaf, *leaf.split(";")}:       # "setup.exe;v=1" is setup.exe
            m = re.search(r".\.([a-z0-9-]{1,17})$", piece.rstrip(" ."), re.I)
            if m and not (i and m[1].lower() == "com"):
                out.add(m[1].lower())
    return out


_BARE = re.compile(r"\b(zip|rar|7z|tar|tgz|exe|msi|msix|iso|apk|dmg|jar|docm|xlsm|xlsb|pptm|vbs|"
                   r"ps1|mp3|mp4|mkv|wav|json|xml|saved)\b", re.I)
_PROGRAM = re.compile(r"\b(?:installer|setup|apps?|software|extension|add-?on|plug-?in|drivers?|"
                      r"for (?:windows|mac(?:os)?|linux|android|ios|pc)|windows \d+|macos|"
                      r"(?:32|64)-?bit|x64|x86|arm64)\b", re.I)


# What opens at once: documents, pictures, sound and video, a date for his calendar. Everything else is asked about,
# known or not: a web page or an svg from a chat can run a script and look like a sign-in, an archive can hold anything.
SAFE = OK - {"svg"} | frozenset("""md log json bmp tif tiff heif srt mp3 m4a wav flac ogg opus aac amr
mp4 m4v mkv mov avi webm wmv 3gp epub ics""".split())
_LEAF = re.compile(r"(?:^|.)\.([a-z][a-z0-9-]{0,16}|7z|001)$", re.I)


def opens(texts, files: bool = True) -> tuple[str, str]:
    """(the file that these texts name, why opening it isn't harmless): what stands beside an "Open". The
    first file is the one; it has to be a document, and nothing else there may be a program. ("", "") when no
    file is named. An address, and the site it came from, are no file. files=False: an ordinary page, where
    "x.com" is a site and only a plain program counts."""
    first, runs = "", (PROGRAMS | ARCHIVES | MACROS) - SAFE
    for line in (x for t in texts for x in str(t or "").splitlines()):
        words = line.split()
        ends = [m[1].lower() for i, w in enumerate(words) if (m := _LEAF.search(
            w.lstrip("()[]{}<>,;:\"'|\u201c").rstrip("()[]{}<>,;:\"'|\u201d.")))
                and "://" not in w and (m[1].lower() in runs - _PAGES or not (
                    "@" in w or re.match(r"www\.", w, re.I) or i and words[i - 1].lower() in ("from", "by", "on", "at", "via")
                    or re.fullmatch(r"\W*[\d.,]+[a-z]{1,3}\W*", w, re.I)))]
        if not ends:
            continue
        name = " ".join(line.split())[:80]
        for e in ends:
            if e in runs - _PAGES or files and e not in SAFE and (not first or e in runs):
                return name, _why(e)
        if not right_name(line):
            return name, "its name hides what it is"
        first = first or (name if any(e in SAFE for e in ends) else "")
    return first, ""


def is_file(name: str) -> bool:
    """Is this the name of a file, with its size or without ("report.pdf", "get.py 2 KB")?"""
    return re.fullmatch(r"\W*[^/?]{1,120}?\.(?=\w*[a-z])[a-z0-9-]{1,17}\W*(?:[\s,\u00b7|-]*[\d.,]+ ?(?:[kmg]i?b|bytes|pages?)\W*)*(?:\w{2,12} (?:document|file|"
                        r"archive|installer)\W*)?", " ".join(str(name or "").split()), re.I) is not None


def kind_of(name: str) -> str:
    """What a file on the disk is, by its real, last ending, when it is no document, picture, video or song;
    else ""."""
    leaf = re.split(r"[\\/]", str(name or ""))[-1]
    if _PARTIAL.search(leaf):
        return "still downloading"
    m = re.search(r"\.([a-z0-9-]{1,17})[. ]*$", leaf, re.I)
    if not m:
        return "a file that doesn't say what it is"
    if ":" in leaf or not right_name(leaf) or leaf != leaf.rstrip(". "):
        return "a file whose name hides what it is"
    return "" if m[1].lower() in SAFE else _why(m[1])


def _why(end: str) -> str:
    e = end.lower()
    what = "a program or a script" if e in PROGRAMS else "an archive" if e in ARCHIVES else \
        "a file with macros" if e in MACROS else "another kind of file"
    return f"{what} (.{e})"


def wrong_type(name: str, address: str = "", around=()) -> str:
    """What else than a document or picture this is ("a program or a script (.exe)"), or ""
    (a right kind, or one that can't be told yet)."""
    ends = _ends(address)
    bad = PROGRAMS | ARCHIVES | MACROS | OTHER
    for e in sorted(ends & bad - _PAGES):
        return _why(e)
    for text in [name, *[a for a in around if len(a) <= 200]]:
        for e in re.findall(r"\w\.([a-z0-9]{1,12})\b", str(text or ""), re.I):
            if e.lower() in bad - _PAGES:
                return _why(e)
    m = _BARE.search(str(name or ""))
    if m:
        return _why(m[1])
    if _PROGRAM.search(str(name or "")) and not ends & OK:
        return "what looks like a program"
    return ""


# A page about a file, not the file: its code, its history, its article.
_ABOUT = re.compile(r"(?:^|\.)(?:github|gitlab|bitbucket|codeberg|gitea)\.(?:com|org)/.+/"
                    r"(?:blob|tree|blame|commits?|src)/|\.wikipedia\.org/wiki/", re.I)
_FILE_KEY = re.compile(r"file|name|download|attach|url|path|src|asset|disposition", re.I)


def brings(name: str, role: str, address: str = "") -> str:
    """What a press on this link or button brings, when its own address or name is that of a
    program, an archive or a file with macros, though it has no word of downloading; else ""."""
    bad = (PROGRAMS | ARCHIVES | MACROS) - _PAGES
    if role not in _BUTTONS | {"HyperlinkControl"}:
        return ""
    try:
        u = urlsplit(re.sub(r"^blob:", "", str(address or "").strip(), flags=re.I))
        keys = [v for k, v in parse_qsl(u.query) if _FILE_KEY.search(k)]
    except ValueError:
        return ""
    if u.scheme.lower() in ("http", "https", "ftp", "file"):
        if _ABOUT.search(f"{u.hostname or ''}{u.path}"):
            return ""
        path = re.sub(r"/(?:download|latest|file)?/?$", "", u.path, flags=re.I)
        for end in sorted(_ends("https://x" + path) & bad):
            return _why(end)
        for v in keys:
            for end in sorted(_ends("https://x/?f=" + quote(v, safe="")) & bad):
                return _why(end)
    m = re.fullmatch(r"\W*[^\s/?]+(?: [^\s/?]+){0,5}\.([a-z0-9]{1,12})\W*"
                     r"(?:\(?[\d.,]+ ?[kmg]i?b\)?)?",
                     " ".join(str(name or "").split()), re.I)
    return _why(m[1]) if m and m[1].lower() in bad and not re.search(
        r"\b(?:what|how|is|about|remove|fix|error|virus)\b", m[0], re.I) else ""


def right_name(name: str) -> bool:
    """No sign in it that turns the letters round ("gpj.exe" shown as "exe.jpg")."""
    return not re.search(r"[\u202a-\u202e\u2066-\u2069]", name)


def right_file(name: str) -> bool:
    """Is a file that arrived a document or a picture? By its real, last ending."""
    return os.path.splitext(name)[1].lower().lstrip(".") in OK and right_name(name)


# ---- the browser's own warning -----------------------------------------------------------------

_KEEP = re.compile(r"^\W*(?:keep(?: (?:it|file|this file|anyway|download|(?:dangerous|suspicious|"
                   r"insecure|unverified) (?:file|download)))?|(?:keep|run|open|download) anyway|"
                   r"download (?:dangerous|suspicious|insecure|unverified) file|"
                   r"allow (?:multiple )?downloads?)\W*$", re.I)
_DANGER = re.compile(r"(?:may|might|could) (?:be dangerous|harm your)|(?:dangerous|suspicious|"
                     r"insecure|unverified) (?:file|download)|n[o']t commonly downloaded|"
                     r"can'?t be downloaded securely|download multiple files", re.I)


def warned(name: str, role: str, around=()) -> bool:
    return role in _BUTTONS and (bool(_KEEP.match(name or "")) or
                                 any(_DANGER.search(a or "") for a in [name, *around]))


# ---- what arrived --------------------------------------------------------------------------------

@dataclass
class Watch:
    """The Downloads folder since the first click of a request. Listings are {name: (size,
    key)}; the key stays the same when a file gets another name (the browser's .crdownload
    becomes the real file), so a download of his that ends meanwhile isn't taken for ours."""
    before: dict
    now: dict = field(default_factory=dict)
    told: set = field(default_factory=set)       # keys of files he was told about
    since: dict = field(default_factory=dict)

    def add(self, files: dict, t: float) -> None:
        his = {k for n, (_, k) in self.before.items() if k and _PARTIAL.search(n)}
        self.now = {n: v for n, v in files.items() if n not in self.before and v[1] not in his}
        self.since = {(n, v[0]): self.since.get((n, v[0]), t) for n, v in self.now.items()}
        self.t = t

    @property
    def files(self) -> list[str]:
        """New, complete files he wasn't told about."""
        return [n for n, (size, k) in self.now.items() if size > 0 and k not in self.told and
                not _PARTIAL.search(n) and self.t - self.since[(n, size)] >= STILL_S - 1e-6]

    @property
    def coming(self) -> list[str]:
        """What is still on its way, by the name it will have where that is known."""
        return [_PARTIAL.sub("", n) for n, (size, k) in self.now.items() if k not in self.told and
                (_PARTIAL.search(n) or size > 0 and n not in self.files)]

    @property
    def count(self) -> int:
        return len(self.told | {k for n, (size, k) in self.now.items()
                                if size > 0 or _PARTIAL.search(n)})

    def tell(self, names) -> None:
        self.told |= {self.now[n][1] for n in names if n in self.now}


@dataclass
class Request:
    """One request of his to download: how many, and what came of it so far."""
    said: object
    limit: int
    watch: Watch
    clicks: int = 0
    any: bool = False                            # he allowed another kind of file too
    waits: bool = False                          # a click is done, no file yet: a menu perhaps

    def same(self, said) -> bool:
        """These words, or his answer to a question about them."""
        root = str(getattr(self.said, "request", "") or self.said)
        more = str(getattr(said, "request", "") or said)
        return said is self.said or more != str(said) and more.startswith(root)
