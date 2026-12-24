"""Control mode's hands: who gets the mail that is about to be sent?

Every mail site shows them in its own way: the text of a box (Outlook), a small button or label for
each person beside an empty box (Gmail, Outlook on the web, Yahoo), one line "Neha, 1 more" once the
cursor has left. So the open mail is read as Windows names it, from top to bottom, and everything
between a "To", "Cc" or "Bcc" and the next box is somebody. Better a name too many in the question
than one too few. Pure: nodes in, names out.
"""
from __future__ import annotations

import re
import unicodedata
from dataclasses import dataclass, field

from . import control_fetch as fetch

BOXES = ("EditControl", "ComboBoxControl")
LABEL = re.compile(r"^\W*(?:to|cc|bcc|recipients?|to recipients)\b", re.I)
SUBJECT = re.compile(r"^\W*(?:add a )?subject\b", re.I)
_FIELD = re.compile(r"^\W*(?:add |show )?(?:(to|cc|bcc)(?: recipients?| field| line)?|recipients?)"
                    r"(?:\W*(?:select contacts|required|\(?ctrl.*|\u202a?\(.*))?\W*$", re.I)
_LIST = re.compile(r"^\W*(to|cc|bcc|recipients?)\s*:\s*(\S.*)$", re.I | re.S)     # all in one text
REPLY = re.compile(r"^\W*type of response\b", re.I)      # Gmail's reply: the people follow it
_FROM = re.compile(r"^\W*(?:from|reply-?to|sender)\b", re.I)
_MORE = re.compile(r"^\W*(?:\+\s?(\d+)(?: more| others?)?|(?:and |plus )?(\d+) (?:more|others?)"
                   r"(?: people| recipients?)?)\W*$", re.I)
_COUNT = re.compile(r"^\W*(\d+) (?:people|recipients?|contacts)\W*$", re.I)
# What stands there and is nobody, whole: any other word may be a name or a list ("Open office").
_NOBODY = re.compile(
    r"^\W*(?:|\w|search(?: field)?|suggestions?|suggested(?: contacts| recipients)?|contacts|"
    r"address book|(?:select|choose|add|search|browse|open)(?: from)?(?: your)? (?:contacts?|"
    r"people|recipients?|address book|a contact)|(?:show|hide|see) (?:more|less|all|details|cc.*)|"
    r"remove|delete|clear|expand|collapse|close|edit|type of response|check names|reply|"
    r"reply all|forward|new (?:message|mail|email)|compose(?: mail| new message)?|drafts?|"
    r"draft saved.*|saved|saving|save (?:&|and) close|minimi[sz]e|maximi[sz]e|restore|"
    r"full.?screen.*|exit full.?screen.*|"
    r"pop.?out.*|more options|options|menu|discard(?: draft)?|send|send later|more send options|"
    r"attach files?|priority|encrypt|importance|and|show bcc)\W*$", re.I)
_PUTS_IN = re.compile(r"^\W*(?:(?:add|enter|type|search)\b.*\b(?:recipients?|names?|people|"
                      r"e?mails?|address\w*)|search field)\b", re.I)
_TAIL = re.compile(r"\s*[,.;:(-]*\s*(?:press (?:delete|backspace|enter|del)\b.*|"
                   r"(?:to )?remove(?: this)?(?: recipient| chip)?)\W*$", re.I)
# What may stand inside somebody's label besides the name: initials, a sign.
_SIGN = re.compile(r"^\W*(?:[A-Z]{1,3}|(?i:available|away|busy|offline|online|unknown|external|"
                   r"internal|presence.*|do not disturb|out of office|(?:profile |contact )?(?:"
                   r"picture|photo|image|card).*|remove .*))\W*$")
_ONE = ("ButtonControl", "ListItemControl", "DataItemControl", "CustomControl", "HyperlinkControl")
# A person of his own in the list: a small label that is no part of the window's furniture.
_CHIP = ("ListItemControl", "DataItemControl", "CustomControl")
_AT = re.compile(r"[^\s<>()\[\],;\"']+@[^\s<>()\[\],;\"']+")


@dataclass
class Receivers:
    who: list = field(default_factory=list)    # [the field ("to", "cc", "bcc"), the name as shown]
    folded: int = 0                            # how many more there are, not named by the window
    unread: int = 0                            # labels among them that name nobody
    chips: list = field(default_factory=list)  # of who: read beside the boxes, not in them
    subject: str = ""
    guess: bool = False                        # maybe not everybody: check the "To" line

    def lines(self) -> list[str]:
        return [n + ("" if f == "to" else f" ({f.capitalize()})") for f, n in self.who]


def split(text: str) -> list[str]:
    """The people in one text: "a@x, "Rao, Neha" <n@x>; Arun"."""
    t = " ".join(str(text or "").split())
    if ";" in t:
        parts = t.split(";")
    else:                                        # a comma inside quotes parts nobody
        parts = re.split(r",(?=(?:[^\"]*\"[^\"]*\")*[^\"]*$)", t)
    return [p.strip() for p in parts if re.search(r"\w", p)]


def _addresses(*texts) -> list[str]:
    found = (re.sub(r"^mailto:", "", a.strip(".:"), flags=re.I) for t in texts
             for a in _AT.findall(unicodedata.normalize("NFKC", str(t or ""))))
    return list(dict.fromkeys(a for a in found if a))


def _new(got: Receivers, found: list[str]) -> list[str]:
    had = " ".join(n for _, n in got.who).lower()
    return [a for a in found if a.lower() not in had]


def _furniture(name: str) -> bool:
    """A word that the window itself has there ("Contacts", "Cc", "2 more"). Anybody can call
    himself that: with an address beside it, it is somebody."""
    name = _TAIL.sub("", name).strip()
    return any(p.match(name) for p in (_NOBODY, _FIELD, REPLY, _FROM, SUBJECT, _MORE, _COUNT))


def _somebody(got: Receivers, where: str, name: str, found: list[str]) -> None:
    label = _TAIL.sub("", name).strip()
    more = [a for a in found if a.lower() not in label.lower()]
    got.who.append([where, f"{label} <{', '.join(more)}>" if label and more else
                    label or ", ".join(more)])
    got.chips.append(got.who[-1])


def _add(got: Receivers, where: str, text: str, one: bool = False) -> str:
    """Take in what this text names; returns the last name taken, "" for none. one: a label of its
    own, so "Rao, Neha" is one person."""
    last = ""
    text = re.sub(r"\s+(?:and|&)\s+(?=\d+ (?:more|others?)\b)|\s(?=\+\s?\d+\b)", ", ", text)
    parts = split(text)
    if one and ";" not in text and len(_AT.findall(text)) < 2 and not any(map(_MORE.match, parts)):
        parts = [text]
    for p in parts:
        p = _TAIL.sub("", p).strip()
        m = _MORE.match(p) or (None if got.who else _COUNT.match(p))
        if m:
            got.folded += int(next(x for x in m.groups() if x))
        elif not _NOBODY.match(p) and not _FIELD.match(p):
            got.who.append([where, p])
            last = p
    return last


def receivers(nodes) -> Receivers:
    """nodes: (depth, role, name, value, tooltip) of the open mail, from top to bottom."""
    nodes, got = list(nodes), Receivers()
    where, inside = "", None                     # inside: (depth, index) of the person read last
    last, sender = "", False                     # the field before a "From" or "Subject" label
    shut = None                                  # the mail's own text: an old "To:" may be in it
    for i, (depth, role, name, value, tip) in enumerate(nodes):
        if shut is not None and depth > shut:
            continue
        shut = None
        name, value = " ".join((name or "").split()), str(value or "").strip()
        if inside and depth > inside[0]:         # a part of somebody: a picture, an address, an x
            one = got.who[inside[1]]
            at, has = _addresses(name, tip), one[1].lower()
            new = [a for a in at if a.lower() not in has]
            if new and "@" not in has:
                one[1] += f" <{', '.join(new)}>"
            elif new:                            # somebody else: it was a list of people
                _somebody(got, one[0], name, new)
            elif not at and name.lower() not in has and has not in name.lower() and \
                    not _SIGN.match(name):
                n = len(got.who)
                if not _add(got, one[0], name, True) and role in _CHIP:
                    got.unread += 1
                got.chips += got.who[n:]
            continue
        inside = None
        kids = i + 1 < len(nodes) and nodes[i + 1][0] > depth
        if role == "DocumentControl" and i:
            where, last, shut = "", "", depth
            continue
        if role in BOXES:
            if LABEL.match(name):
                where = field_of(name)
            elif not where or name and not _PUTS_IN.match(name):
                where = last = ""                # the subject, the text, whom it is from
                shut = depth
                if SUBJECT.match(name):
                    got.subject = got.subject or value
                continue
            for n in _under(nodes, i):           # its people are named one by one below
                value = value.replace(n[2].strip(), ";", 1) if n[2] and n[2].strip() else value
            _add(got, where, value)
            continue
        last, at = where or last, _addresses(name, tip)
        box = kids and role in ("GroupControl", "ListControl", "PaneControl", "ToolBarControl",
                                "WindowControl")
        if box and at:                           # what those in it don't say themselves
            inner = " ".join(f"{n[2]} {n[4]}" for n in _under(nodes, i)).lower()
            at = [a for a in at if a.lower() not in inner]
        if last and at and (not where or box or not name or _furniture(name) or
                            re.match(r"\W*remove ", name, re.I)):
            new, skip = _new(got, at), sender and role not in _CHIP
            sender = sender and not skip
            if new and not skip:                 # whatever he calls himself
                _somebody(got, last, "" if box else name, new)
                inside = None if box else (depth, len(got.who) - 1)
                m = _MORE.match(name)
                if m:
                    got.folded += max(0, int(next(x for x in m.groups() if x)) - len(new))
                continue
        if last and not at and role in (*_CHIP, "ButtonControl") and not _MORE.match(name) and (
                role in _CHIP and not kids and not name or name and _furniture(name) and
                not _COUNT.match(name) and (role in _CHIP or _TAIL.search(name) and
                                            _TAIL.sub("", name).strip())):
            got.unread += 1                      # a label among them that names nobody
            continue
        if not name:
            continue
        m = _LIST.match(name)
        if _FIELD.match(name) or REPLY.match(name):
            where = field_of(name)
        elif _FROM.match(name) or SUBJECT.match(name):
            where, sender = "", bool(_FROM.match(name))
        elif m and not kids:
            where = field_of(name)
            n = len(got.who)
            _add(got, where, m[2])
            new = _new(got, at)
            if new and len(got.who) == n + 1:
                got.who[n][1] += f" <{', '.join(new)}>"
            elif new:
                _somebody(got, where, "", new)
        elif where and re.match(r"\W*remove ", name, re.I) and any(
                n.lower() in name.lower() for _, n in got.who):
            continue                             # the x of somebody who is there already
        elif where and not (kids and role in ("GroupControl", "ListControl", "PaneControl",
                                              "ToolBarControl", "WindowControl")):
            n = len(got.who)
            one = _add(got, where, name, role in _ONE)
            got.chips += got.who[n:]
            if len(got.who) == n + 1:
                more = [a for a in at if a.lower() not in one.lower()]
                if more:
                    got.who[n][1] = f"{one} <{', '.join(more)}>"
                inside = (depth, n)
    if not got.who and not got.folded and not got.unread:
        # folded to one line without a label before it
        _above_the_subject(nodes, got)
        got.guess = bool(got.who)
    return got


def unfolds(name: str) -> bool:
    """A press on it only shows who gets the mail: "2 more", "To", "Add Cc", "Neha, 1 more"."""
    parts = split(re.sub(r"\s+and\s+(?=\d)", ", ", name))
    return bool(_FIELD.match(name) or parts and _MORE.match(parts[-1]))


# ---- the files that go with it ------------------------------------------------------------------

_KINDS = "|".join(sorted(
    (fetch.OK | fetch.PROGRAMS | fetch.ARCHIVES | fetch.MACROS | fetch.OTHER |
     set("eml msg ics vcf one pages numbers key md log".split())) -
    set("com ai run command application".split()), key=len, reverse=True))
_FILE = re.compile(rf"([^\\/:*?\"<>|\n]*[^\\/:*?\"<>|\n\s]\.(?:{_KINDS}))(?![\w.@])", re.I)
_SIZE = r"\(?\d[\d.,]*\s?(?:bytes|[kmg]i?b?)\)?"
_ATTACHED = re.compile(r"^\W*(?:(?:remove|delete|open|preview|download|view|uploading|uploaded) )?"
                       r"(?:file )?attach(?:ment|ed)(?: file)?\b[\s:,-]*(.*)$", re.I)
_ATTACHES = re.compile(r"^\W*(?:attach|add|insert|include|upload|drop|drag|drive|link)\b", re.I)
_NO_FILE = re.compile(r"(?:options?|menu|area|list|pane|toolbar|\d+ of)\b", re.I)
_COUNTS = re.compile(r"^\W*(?:[1-9]\d*|has) attachments?\b", re.I)
_LEADS = re.compile(r"^\W*(?:(?:remove|delete|open|preview|download|view|uploading|uploaded|file|"
                    r"attachment|attached)\b[\s:,-]*)+", re.I)
_SAYS_SO = re.compile(r"\b(?:attach(?:ed|ments?|ing)?|enclosed|pfa|find .{0,20}attached)\b", re.I)


# Any other ending, or none: then where it stands says that it is a file.
_ENDS = re.compile(r"[^@/\\<>]*[^@/\\<>\s.]\.([a-z][a-z0-9]{0,11}|[0-9][a-z0-9]{1,3})", re.I)
_PLACES = re.compile(r"(?:com|org|net|in|co|io|ai|app|dev|edu|gov|uk|us|eu|me|info|biz|m)$", re.I)
_SIZED = re.compile(rf"^(.*?[^\W\d_].*?)\W*{_SIZE}\W*$", re.I)
_ONLY_SIZE = re.compile(rf"^\W*{_SIZE}\W*$", re.I)
_USED = re.compile(r"\b(?:of|used|free|left|limit|max\w*|up to|storage)\b", re.I)
_TAKES_OFF = re.compile(r"^\W*(?:remove|delete|cancel|discard)\b\W*(?:(?:the |this )?(?:attach\w*|"
                        r"files?|upload)\b)?\W*(.*?)\W*$", re.I)
_THE_FILES = re.compile(r"^\W*(?:\d+ )?(?:(?:file |mail |message )?attachments?|attached files?|"
                        r"files? attached)(?: (?:list|well|area|pane|bar|section))?\W*(?:\d+)?\W*$",
                        re.I)
# What stands beside a file and is none: what can be done with it, how far it is.
_NO_FILES_NAME = re.compile(
    r"^\W*(?:(?:(?:remove|delete|download|preview|open|view|show|hide|see|expand|collapse|close|"
    r"cancel|save|convert|upload\w*|more|scan\w*|add|attach|print|copy|move|share|edit|select|"
    r"rename|less|all|as|to|the|a|this|and|attachments?|attached|files?|options?|actions?|menu|"
    r"onedrive|google|drive|link|copy|list|done|complete\w*|in|new|window|tab|send|discard|"
    r"draft|saved|saving|encrypt|high|low|importance|normal|image|icon|pdf|word|excel|"
    r"document|picture|photo|formatt?ing|font|styles?|text|size|colou?r|insert|hyperlink|"
    r"signature|sensitivity|bold|italic|underline|emojis?|toolbar)\b\W*)+|[\W\d]*|"
    r"\d+\W*(?:%|percent\w*).*|\d+ .{0,30}attach\w*.*)\W*$",
    re.I)
_KEPT_THERE = re.compile(r"^https?://(?:(?:drive|docs)\.google\.com|1drv\.ms|onedrive\.live\.com|"
                         r"[\w.-]+\.sharepoint\.com|(?:www\.)?dropbox\.com|we\.tl|"
                         r"(?:www\.)?wetransfer\.com|www\.icloud\.com|app\.box\.com)/", re.I)
_TILES = ("ListItemControl", "DataItemControl", "TreeItemControl")


def _by_place(nodes: list, i: int, text: str, files_here: bool, late: bool) -> str:
    """The name of the file that this item is, by where it stands: in the list of attachments,
    with a size, with its own "Remove", or with an ending that nobody else has; "" for none."""
    depth, role = nodes[i][:2]
    name = _LEADS.sub("", text).strip()
    sized = _SIZED.match(name)
    if sized and not _USED.search(name):
        return sized[1].strip(" .,:;(-")
    if _NO_FILES_NAME.match(text) or _furniture(text):
        return ""
    kids = [n for n in _under(nodes, i)][:12]
    after = []                                       # what follows it on its own level
    for n in nodes[i + 1 + len(list(_under(nodes, i))):][:3]:
        if n[0] != depth:
            break
        after.append(n)
    plain = lambda n: " ".join(str(n[2] or n[4] or "").split())
    if any(_ONLY_SIZE.match(plain(n)) for n in [*kids, *after[:1]]):
        return name
    if files_here and role not in BOXES and name:
        return name
    if late:
        for n in [*kids, *after[:1]]:
            m = _TAKES_OFF.match(plain(n))
            if m and n[1] in ("ButtonControl", "CustomControl", "ImageControl") and (
                    role != "ButtonControl" or m[1]) and (
                    not m[1] or m[1].lower().startswith(name.lower()[:20]) or
                    name.lower().startswith(m[1].lower()[:20])):
                return name
    end = _ENDS.fullmatch(name)
    if end and len(name.split()) <= 12 and not _PLACES.match(end[1]) and not re.match(
            r"[A-Z][a-z]+$", end[1]):
        return name
    return ""


def attached(nodes) -> tuple[list[str], bool]:
    """(the files that go with this mail, is there a sign of one that names none?). What an item
    is, its place in the open mail says, not only its ending. A file named in the mail's own text
    is no attachment, but a link there to one on a drive is."""
    nodes = list(nodes)
    out, sign, shut, here, taken = [], False, None, None, None
    people = False                                   # between "To" and the subject: they are names
    late = False                                     # after the subject, or the text of an answer
    whole = bool(nodes) and nodes[0][1] in ("DocumentControl", "WindowControl")

    def add(name: str) -> None:
        if name and name.lower() not in [x.lower() for x in out]:
            out.append(name)
    for i, (depth, role, name, value, tip) in enumerate(nodes):
        if shut is not None and depth > shut:
            if role == "HyperlinkControl" and str(name or "").strip() and \
                    _KEPT_THERE.match(str(value or "")):
                add(" ".join(name.split()))
            continue
        shut = depth if role in BOXES or role == "DocumentControl" and i else None
        if here is not None and depth <= here:
            here = None
        if taken is not None and depth <= taken:
            taken = None
        if shut is not None:
            people = role in BOXES and LABEL.match(name or "") is not None
            late = late or not people and (not whole or SUBJECT.match(name or "") is not None)
            continue
        if is_to(role, name or "") or _LIST.match(name or ""):
            people = True
        elif SUBJECT.match(name or ""):
            people, late = False, True
        if _THE_FILES.match(name or "") and any(True for _ in _under(nodes, i)):
            here = depth
        for text in (name, tip):
            t = " ".join(str(text or "").split())
            if not t or len(t) > 200 or _ATTACHES.match(t) and (
                    role == "ButtonControl" or not _SIZED.match(t) and not _ENDS.fullmatch(t)):
                continue
            m, says = _FILE.search(t), _ATTACHED.match(t)
            rest = re.split(rf"\s*{_SIZE}(?!\w)|\.? press\b", says[1] if says else "",
                            flags=re.I)[0].strip(" .:,")
            if m:
                add(_LEADS.sub("", m[1]).strip())
            elif rest and not _NO_FILE.match(rest) and not _NO_FILES_NAME.match(rest):
                add(rest)
            elif taken is None and text is name and not people:
                got = _by_place(nodes, i, t, here is not None and depth > here, late)
                add(got)
                if got:
                    taken = depth                    # what is in it tells of this file
                elif late and not whole and role in _TILES and not _NO_FILES_NAME.match(t) and \
                        not _furniture(t):
                    sign = True                      # something hangs on this mail
                sign = sign or _COUNTS.match(t) is not None
            else:
                sign = sign or _COUNTS.match(t) is not None
    return out, sign and not out


def says_attached(*texts) -> bool:
    return any(_SAYS_SO.search(str(t or "")) for t in texts)


def is_to(role: str, name: str) -> bool:
    """Does an open mail say here whom it goes to?"""
    return bool(LABEL.match(name) if role in BOXES else _FIELD.match(name) or REPLY.match(name))


def field_of(name: str) -> str:
    m = re.search(r"\b(bcc|cc)\b", name, re.I)
    return m[1].lower() if m else "to"


def _under(nodes: list, i: int):
    for n in nodes[i + 1:]:
        if n[0] <= nodes[i][0]:
            return
        yield n


def _above_the_subject(nodes: list, got: Receivers) -> None:
    end = next((i for i, n in enumerate(nodes) if n[1] in BOXES and SUBJECT.match(n[2] or "")), 0)
    found: list = []
    for _, role, name, _, tip in reversed(nodes[:end]):
        at = [] if role in BOXES else _addresses(name, tip)
        if at:
            more = [a for a in at if a.lower() not in (name or "").lower()]
            found.append(" ".join((name or "").replace(",", " ").split()) +
                         (f" <{', '.join(more)}>" if more else ""))
            continue
        if role not in ("TextControl", "HyperlinkControl", "ListItemControl", "CustomControl",
                        "GroupControl"):
            if role in ("ButtonControl", *BOXES) and not _FIELD.match(name or ""):
                break
            continue
        name = " ".join((name or "").split())
        if not name:
            continue
        if _FROM.match(name) or _NOBODY.match(name) and not _MORE.match(name):
            break
        found.append(name)
    for name in reversed(found):
        _add(got, "to", name)
    got.chips = list(got.who)
