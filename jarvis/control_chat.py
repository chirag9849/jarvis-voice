"""Control mode opens a WhatsApp chat by its name, in one step (owner, 23 Dec 2026: one chat took 42 Claude calls).

The screen agent can't do it there: it works from pictures, and no picture of a private page goes out
(control_see.no_picture), so it stopped before its first step. Here the page's own controls are read, as See and
Hands read them, and everything that is pressed or typed goes through Hands, with its checks (his mouse and keyboard
win, "terminate" between any two parts, the control read again right before).

Chats.open, in this order: open already; a row of the list that shows; WhatsApp's own search box; the check by the
message box or the header that this chat is open. The search text goes again. Only the search box is typed in, never
the message box, and nothing is ever sent.

Its one rule: never guess between people. `rank` says how well a name fits; one best goes at once, several are given
back to choose from, and one that only sounds like it is asked about. The names that were read stay on the PC, except
those that fit; the log gets counts.
"""
from __future__ import annotations

import logging
import re
import unicodedata
from dataclasses import dataclass, field
from difflib import SequenceMatcher

from . import agent, control_aim, control_see, control_words
from .control_hands import _ROWS, BUSY, EDIT, El, Him, Job, Live, Place, Stopped
from .control_parts import Said

log = logging.getLogger("jarvis")

READY_S = 8.0          # WhatsApp opens and its list can be read
FOUND_S = 3.0          # the results of a search
STILL_S = 0.4          # ... unchanged for this long: they are all there
NONE_S = 0.9           # ... and nothing in them fits
OPENS_S = 2.0          # a pressed row shows its chat
POLL_S = 0.1
SEARCHES = 3           # different words tried in the search box, at most
AWAY = "Another window came to the front, so I stopped."
SHOWN = 5              # names given back to choose from

# ---- does this name fit? -------------------------------------------------------------------------

_LITTLE = frozenset("a an and the my of for in on to with group chat chats conversation gc whatsapp ka ki ke ko aur".split())
WHOLE, PART, SHORT, NEARLY, WEAK = 5, 4, 3, 2, 1     # rank: 6 is the name to the letter
# How he speaks of somebody, seldom in the name of the chat (25 Dec 2026: "Sharma ji" found none). The first few fit anybody;
# the others say a little more of who it is, so then he is asked. An uncle or a brother is somebody else.
_JI = frozenset("ji jee saab sahab sahib".split())
_ADDRESS = _JI | frozenset("sir maam madam mam mr mrs ms miss mister dr prof".split())
_ONE_WORD = {"doctor": "dr", "professor": "prof"}


def words(name) -> list[str]:
    """Its words in small letters; letters said one by one ("A F R", "A.F.R.") are one word."""
    t = unicodedata.normalize("NFKC", control_words.roman(name)).lower()
    out, letters = [], ""
    for w in [*re.findall(r"[^\W_]+", re.sub(r"['\u2019]s\b|(?<=\bma)['\u2019](?=am\b)", "", t)), ""]:
        if len(w) == 1 and w.isalpha():
            letters += w
            continue
        if letters:
            out.append(letters)
            letters = ""
        if w:
            out.append(_ONE_WORD.get(w, w))
    return out


def _telling(ws: list[str]) -> list[str]:
    return [w for w in ws if w not in _LITTLE] or ws


def _same(a: str, b: str) -> bool:
    a, b = sorted((a, b), key=len)
    return a == b or len(a) >= 4 and b in (a + "s", a + "es")


def _shorter(a: str, b: str) -> bool:
    """One is the beginning of the other, and clearly a short form of it ("acc" for "accounting")."""
    a, b = sorted((a, b), key=len)
    return len(a) >= 3 and a.isalpha() and b.startswith(a) and len(b) - len(a) >= 3


def _near(a: str, b: str) -> bool:
    if not (a.isalpha() and b.isalpha()) or min(len(a), len(b)) < 3:
        return False
    return a.startswith(b) or b.startswith(a) or min(len(a), len(b)) >= 4 and SequenceMatcher(None, a, b).ratio() >= 0.8


def _spells(short: str, run: list[str]) -> bool:
    """Is it made of these words, in order: each gives its first letter, or stands in it whole ("afr": Accounting and
    FR)? A little word may be left out."""
    if not run:
        return not short
    x, rest = run[0], run[1:]
    return bool(short) and (short[0] == x[0] and _spells(short[1:], rest) or
                            len(x) > 1 and short.startswith(x) and _spells(short[len(x):], rest)) or \
        x in _LITTLE and _spells(short, rest)


def _run_of(short: str, ws: list[str], free: set[int]) -> set[int]:
    """The places of the words in a row that this short form is made of; at least two telling ones."""
    if not (2 <= len(short) <= 8 and short.isalpha()):
        return set()
    at = [i for i in range(len(ws)) if i in free]
    for a in at:
        for b in at:
            run = range(a, b + 1)
            mine = {i for i in run if i in free}
            if len(mine) >= 2 and all(i in free or ws[i] in _LITTLE for i in run) and _spells(short, [ws[i] for i in run]):
                return mine
    return set()


def rank(said: str, title: str) -> tuple[int, bool]:
    """(how well what he called it fits this chat's name, by an abbreviation?); 0: not at all. Each telling word of his
    must be in the name: the same word, a short form, the first letters of several, or one that sounds like it."""
    if _flat(said) == _flat(title) and _flat(said):
        return 6, False
    his, its = words(said), words(title)
    h = [i for i, w in enumerate(his) if w in _telling(his)]
    t = [i for i, w in enumerate(its) if w in _telling(its)]
    if not h or not t:
        return 0, False
    left, free, strong, initials, weak, near = set(h), set(t), 0, False, 0, 0
    title = _ADDRESS - _JI                           # "Doctor" fits every doctor: by that alone nobody is found

    def take(test) -> int:
        n = 0
        for i in sorted(left):
            j = next((j for j in sorted(free) if test(his[i], its[j])), None)
            if j is not None:
                left.discard(i)
                free.discard(j)
                n += 1
        return n
    strong += take(_same)
    for i in sorted(left):
        run = _run_of(his[i], its, free)
        if run:
            left.discard(i)
            free -= run
            strong, initials = strong + 1, True
    for j in sorted(free):                           # the name is the short form, he said it in full
        run = _run_of(its[j], his, left)
        if run:
            free.discard(j)
            left -= run
            strong, initials = strong + 1, True
    weak = take(_shorter)
    near = take(_near)
    if left:                                         # he said something that isn't in this name
        hit = [i for i in h if i not in left]        # a "ji" stands after the name: "Sahib Singh" is somebody's own name
        address = {his[i] for i in left}
        if not (strong and address <= _ADDRESS and any(his[i] not in _ADDRESS for i in hit) and
                all(i > max(hit) for i in left if his[i] in _JI)):
            return 0, False
        return (PART if address <= _JI and not (weak or near or initials) else WEAK), False
    if free and {his[i] for i in h} <= title:
        return WEAK, False
    if weak or near:
        clear = strong >= 1 and not near or strong >= 2 and weak + near == 1
        return (NEARLY if clear else WEAK), initials
    if initials:
        return (SHORT if not free else NEARLY), True
    return (WHOLE if not free else PART), False


def _no_ji(called: str) -> str:
    """The name without the "ji" after it: WhatsApp's own search finds nothing with it."""
    ws = called.split()
    while len(ws) > 1 and ws[-1].lower().strip(".,") in _JI:
        ws = ws[:-1]
    return " ".join(ws)


def _flat(name) -> str:
    return " ".join(str(name or "").split()).casefold()


def _another(his: str, name: set) -> bool:
    """Does a word of this name stand in his order beside another name ("Sahib Singh" for Karan Singh's row)?"""
    ws = re.findall(r"[^\W_]+", control_words.roman(his))
    for i, w in enumerate(ws):
        if w.lower() in name and any(0 < j < len(ws) and ws[j][0].isupper() and ws[j].lower() not in name | _LITTLE | (_ADDRESS if j > i else _ADDRESS - _JI) and
                                     len(ws[j]) > 1
                                     for j in (i - 1, i + 1)):
            return True
    return False


# ---- whom does he mean, and whose chat is open? --------------------------------------------------

# Nobody by name: "tell him", "ask everyone", "tell my friend", a program.
_NOBODY = frozenset("""me you him her them us it this that these those here there everyone everybody all both one ones someone somebody anyone
who whom what when where why how if whether about to for in on at with and or that i im ive we he she they is are hi hello hey ok okay yes no
the a an my our his your their first second third last next same other others new message messages msg text texts reply chat chats group person people
isko usko inko unko ise use inhe unhe sabko sab mujhe hume ye yeh wo woh isse usse kisi kisko jarvis claude chatgpt gemini whatsapp telegram
instagram insta slack discord teams messenger friend friends boss colleague guy girl wife husband team class now please just also back up tab window app
enter send it myself yourself himself herself using normal text page web site desktop wale wali wala mein ka ki ke ko se par pe bhej bhejo likh likho karo kar""".split())
# "message", "text" and the like are things too ("wahi message dobara bhej"): a name in small letters counts only where an order begins.
_BEGINS = re.compile(r"(?:^|[.,;:!?]|\b(?:and|then|also|please|just|aur|phir|to|you|jarvis|tab|app|window|chat))\s*$", re.I)
# He says who it is to him, and the chat may have any name: only one that is called so tells.
_KIN = [frozenset(x.split()) for x in ("mom mum mummy mumma mama maa ma mother ammi amma", "dad daddy papa father pappa abbu baba",
                                       "bhai bhaiya bro brother", "didi sister sis behen behan", "uncle chacha mama", "aunty auntie chachi masi bua")]
_TELL_TO = re.compile(r"\b(?:tell|message|msg|text|ask|ping|inform|whatsapp|dm|(?:reply|write|respond|get back|talk|say \w+)(?: back)? to|"
                      r"send (?:(?:a |an |the |this |that |my )?(?:message|msg|text|reply|note|it|this|that|hi|hello) )?to|"
                      r"(?:chat|conversation) (?:with|of))\s+", re.I)
# Here a name is only what is written like one, and no word of the message.
_SEND_TO = re.compile(r"\b(?:send|forward|share)\s+(?:(?:\S+\s+){1,5}?to\s+)?(?=(?-i:[A-Z]))", re.I)
_OPENS = re.compile(r"\bopen\s+(?:the\s+|my\s+)?(?=(?-i:[A-Z])[^,.;]*?(?:\bchat\b|\band (?:then )?(?:write|type|tell|say|send|message|text)\b))", re.I)
_BEFORE = re.compile(r"((?:[^\W_]+\s+){0,2}[^\W_]+)(?:['\u2019]s chat\b|\s+(?:k[aie] chat|wal[aie] chat|ko\s+(?:bol|bata|likh|bhej|message|msg|"
                     r"reply|pu+ch|poo?ch|text|send|whatsapp|keh|kah))\w*)", re.I)
_WORD = re.compile(r"[^\W_]+(?:['\u2019][^\W_]+)*")
_ROW_END = re.compile(r"\s(?=\d{1,2}[:.]\d\d\b|(?:yesterday|today)\b)", re.I)       # after the name of a row: its time, its last message


def _names_at(text: str) -> list[str]:
    """The name or names that this begins with: "Priya and Karan I'm late", "the mess group that ..."."""
    out, got = [], []
    ws = [(m[0], text[:m.start()].rstrip()[-1:] in tuple(".,;:!?") and m.start() > 0) for m in _WORD.finditer(text)][:9]
    for i, (w, gap) in enumerate(ws):
        low = re.sub(r"['\u2019]s$", "", w.lower())
        if not got and low in ("the", "my", "to") and i < 2:
            continue
        if got and low in ("and", "aur") and i + 1 < len(ws) and ws[i + 1][0][:1].isupper() and ws[i + 1][0].lower() not in _NOBODY:
            out, got = [*out, " ".join(got)], []
            continue
        if low in _NOBODY or "'" in low or "\u2019" in low or got and (gap or not w[:1].isupper() and low not in _ADDRESS) or len(got) == 3:
            break
        got.append(re.sub(r"['\u2019]s$", "", w))
    return [*out, " ".join(got)] if got else out


def people(hearing: str, text: str = "") -> list[str]:
    """Whom he names to be written to in this hearing of his order. text: the message itself, whose words name nobody."""
    his = " ".join(control_words.roman(str(hearing or "")).split())
    mine = " ".join(control_words.roman(str(text or "")).split())
    ws = _WORD.findall(mine)                         # Claude writes it with a full stop or a comma that he didn't say
    at = re.search(r"(?<!\w)" + r"\W+".join(map(re.escape, ws)) + r"(?!\w)", his, re.I) if len(mine) > 2 and ws else None
    if at:
        his = his[:at.start()] + " . " + his[at.end():]
    out = [n for m in _TELL_TO.finditer(his) for n in _names_at(his[m.end():]) if n[:1].isupper() or _BEGINS.search(his[:m.start()])]
    out += [n for r in (_SEND_TO, _OPENS) for m in r.finditer(his) for n in _names_at(his[m.end():]) if not set(words(n)) <= set(words(mine))]
    for m in _BEFORE.finditer(his):
        ws = m[1].split()
        while ws and (ws[0].lower() in _NOBODY or not ws[0][:1].isupper() and len(ws) > 1 and ws[-1].lower() not in _ADDRESS or
                      ws[0].lower() in ("open", "kholo", "go", "aur", "phir", "then")):
            ws = ws[1:]
        if ws and ws[-1].lower() not in _NOBODY and (ws[0][:1].isupper() or _kin(" ".join(ws)) or ws[-1].lower() in _ADDRESS or
                                                     len(ws) == len(m[1].split()) == 1 and _BEGINS.search(his[:m.start()])):
            out.append(" ".join(ws))
    return list(dict.fromkeys(out))


def _kin(name: str) -> frozenset:
    ws = [w for w in words(name) if w not in _LITTLE | _ADDRESS]
    return next((k for k in _KIN if len(ws) == 1 and ws[0] in k), frozenset())


def _alike(name: str, title: str) -> bool:
    """The last word of the name is the same and the others begin alike: it was heard wrong ("Ada Mehta" for Asha Mehta). With another
    surname it is another person: Priya Shah and Priya Sharma."""
    a, b = ([w for w in words(x) if w not in _LITTLE | _ADDRESS] for x in (name, title))
    same = set(a) & set(b)
    return bool(same) and a[-1] in same and all(any(w[0] == o[0] and SequenceMatcher(None, w, o).ratio() >= 0.5 for o in b if o not in same) for w in a if w not in same)


def not_theirs(said, text: str, open_: list, rows=()) -> str:
    """The one he named, when none of these names of the open chat fits; "" when one does, by sound or by a part of it too, or when
    he named nobody. rows: the other chats, for "mom" and "my brother", who may be saved under any name; for a word in small letters,
    which may be no name at all ("message thanks"); and for a name that only sounds like the open one, when another row has it."""
    heard = [str(said or ""), str(getattr(said, "alt", "") or "")]
    named = [n for h in heard for n in people(h, text)] or people(getattr(said, "request", "") or "", text)
    rows = [_ROW_END.split(str(r or ""))[0] for r in rows]

    def there(n: str) -> int:
        return max((rank(_called(n), r)[0] for r in rows), default=0)
    for n in named:
        kin = _kin(n)
        fit = max((rank(_called(n), o)[0] or int(_alike(n, o)) for o in open_), default=0)
        if fit >= PART or fit and there(n) <= fit or any(kin & set(words(o)) for o in open_):
            return ""
    return next((n for n in named if (any(_kin(n) & set(words(r)) for r in rows) if _kin(n) else
                                      n != n.lower() or n.split()[-1] in _ADDRESS or there(n) >= PART)), "")


def same_name(a: str, b: str) -> bool:
    return bool(_flat(a)) and _flat(a) == _flat(b) or bool(words(a)) and words(a) == words(b)


def best(said: str, titles) -> tuple[int, bool, list[str]]:
    """(rank, by an abbreviation?, the names that have it) of the best fit."""
    got = [(*rank(said, t), t) for t in dict.fromkeys(titles)]
    top = max((n for n, _, _ in got), default=0)
    fit = [(short, t) for n, short, t in got if n == top and n]
    return top, any(s for s, _ in fit), [t for _, t in fit]


def _is_short(said: str) -> bool:
    """Is it written or spelled as an abbreviation ("AFR", "a f r")? "raj" is a name."""
    return bool(re.search(r"\b[A-Z]{2,}\b|\b[^\W\d_](?:[ .]+[^\W\d_]\b)+", said))


def _called(said: str) -> str:
    """The name to look for, without "the", "my", "'s chat" round it."""
    ws = re.sub(r"['\u2019]s(?=\s|$)", "", str(said or "")).split()
    while len(ws) > 1 and (ws[0].lower() in ("the", "my") or ws[0].lower() == "a" and len(ws[1]) > 1):
        ws = ws[1:]
    while len(ws) > 1 and ws[-1].lower().strip(".,?!") in ("chat", "chats", "conversation", "group", "gc"):
        ws = ws[:-1]
    out = " ".join(ws).strip(" .,?!\"")
    return re.sub(r"[ .]+", "", out) if re.fullmatch(r"[^\W\d_](?:[ .]+[^\W\d_])+", out) else out


def _in_hearing(heard) -> str:
    """The name in one hearing of his order ("open the AFR chat"), by the commands Jarvis has anyway."""
    from . import commands
    try:
        hit = commands.match(str(heard or ""))
    except Exception:
        return ""
    return str(hit[1].get("contact") or "") if hit and hit[0] == "whatsapp_open" else ""


# ---- what WhatsApp shows -------------------------------------------------------------------------

_TIME = re.compile(r"\d{1,2}[:.]\d\d(?:\s*[ap]\.?\s?m\.?)?|\d{1,4}[/.-]\d{1,2}[/.-]\d{1,4}|today|yesterday|just now|"
                   r"(?:mon|tues|wednes|thurs|fri|satur|sun)day", re.I)
_MESSAGES = re.compile(r"\s*messages\s*", re.I)
_TO = re.compile(r"\bto\s+(.+)$", re.I)


def is_whatsapp(p: Place) -> bool:
    if p.host:
        return agent._on(p.host, "whatsapp.com")
    if p.exe in agent.BROWSERS:                      # full screen hides the address
        return bool(re.match(r"\W*(?:\d+\W+)?whatsapp(?: web| business)?\s*(?:$|[-\u2013\u2014])", p.title, re.I))
    return p.exe.startswith("whatsapp")


def title_of(name: str, texts: list[str]) -> str:
    """What the chat of a row is called: the texts up to its time. A search paints the letters it found, so a name may
    come in pieces."""
    texts = [t for t in texts if t.strip()]
    if not texts:
        return control_aim.first_part(name)
    n = next((i for i, t in enumerate(texts) if _TIME.fullmatch(t.strip())), 0)
    if not n or n > 8:                               # no time in it: only what follows without a gap
        n, so_far = 1, texts[0]
        while n < len(texts) and so_far + texts[n] in name:
            so_far += texts[n]
            n += 1
    got = "".join(texts[:n])
    if got not in name and name:                     # with the spaces that the pieces lost
        at = re.search(r"\s*".join(re.escape(c) for c in re.sub(r"\s", "", got)), name)
        got = at[0] if at else got
    return " ".join(got.split())


@dataclass
class Row:
    refs: list                                       # a row and the cell in it are one chat
    name: str
    texts: list = field(default_factory=list)
    message: bool = False                            # stands under "Messages": a message that has the word, not a chat

    @property
    def title(self) -> str:
        return title_of(self.name, self.texts)


@dataclass
class View:
    p: Place
    search: tuple | None = None                      # (ref, Live)
    message: tuple | None = None
    rows: list = field(default_factory=list)

    @property
    def text(self) -> str:
        return (self.search[1].value or "").strip() if self.search else ""


def _mid(r) -> float:
    return (r[0] + r[2]) / 2


class Chats:
    """Chats(hands).open(...) -> a line for the box, a tools.Failed, or a tools.Question."""

    def __init__(self, hands):
        self.h = hands

    # ---- reading ----

    def _front(self) -> Place | None:
        hwnd = int(self.h.desk.foreground() or 0)
        if not hwnd or self.h.desk.is_shell(hwnd):
            return None
        p = self.h._place(hwnd)
        return p if is_whatsapp(p) else None

    def _view(self) -> View | None:
        """The list, the search box and the message box as they are now; None: WhatsApp isn't in front."""
        p = self._front()
        if p is None:
            return None
        v, d, under = View(p), self.h.desk, False
        for ref, name, role in d.controls(p.hwnd, *EDIT, *_ROWS, "TextControl"):
            if role == "TextControl" and _MESSAGES.fullmatch(name) and v.text and (
                    not v.rows or any(_TIME.fullmatch(t.strip()) for t in v.rows[-1].texts)):
                under = True
            elif role in _ROWS:
                last = v.rows[-1] if v.rows else None
                if last is not None and not last.texts and name and name in last.name and self._inside(ref, last.refs[0]):
                    last.refs.append(ref)
                else:
                    v.rows.append(Row([ref], name, message=under))
            elif role in EDIT:
                self._box(v, ref, d.live(ref))
            elif v.rows:
                v.rows[-1].texts.append(name)
        return v

    def _inside(self, inner, outer) -> bool:
        a, b = self.h.desk.live(inner), self.h.desk.live(outer)
        return a is not None and b is not None and all(x >= y for x, y in zip(a.rect[:2], b.rect[:2])) and \
            all(x <= y for x, y in zip(a.rect[2:], b.rect[2:]))

    def _box(self, v: View, ref, now: Live | None) -> None:
        """Is it the search box over the list, on the left, or the message box, under the open chat?"""
        if now is None or now.password or not now.enabled:
            return
        kind = self.h._box(El("box", ref, v.p.hwnd, now.name, now.role), now, v.p)[0]
        l, _, r, _ = v.p.rect
        left = _mid(now.rect) - l < 0.5 * max(1, r - l)
        # WhatsApp Web's search box had no name at all for a while (agent.ScreenTask._chat_list_box).
        nameless = kind == "chat" and _mid(now.rect) - l < 0.35 * max(1, r - l) and not (now.name + now.aid + now.help).strip()
        if left and (kind == "search" or nameless):
            if v.search is None or now.rect[0] < v.search[1].rect[0]:
                v.search = (ref, now)
        elif kind == "chat" and not nameless and (v.message is None or now.rect[1] > v.message[1].rect[1]):
            v.message = (ref, now)

    def _edge(self, v: View) -> float:
        """Where the list ends and the open chat begins."""
        l, _, r, _ = v.p.rect
        return v.search[1].rect[2] if v.search else l + 0.4 * (r - l)

    def _in_list(self, v: View, row: Row) -> bool:
        """A row of the chat list, not a message of the open chat: a web page calls both a row."""
        now = self.h.desk.live(row.refs[0])
        if now is None or now.rect[2] <= now.rect[0]:
            return False
        if v.search:
            return now.rect[0] <= _mid(v.search[1].rect) <= now.rect[2] and not (
                v.message and now.rect[2] >= _mid(v.message[1].rect))
        return _mid(now.rect) < self._edge(v)

    def _fitting(self, v: View, called: str) -> tuple[int, bool, list[str]]:
        rows = [r for r in v.rows if not r.message and rank(called, r.title)[0] and self._in_list(v, r)]
        n, short, titles = best(called, [r.title for r in rows])
        self._twins = {t for t in titles if sum(r.title == t for r in rows) > 1}
        return n, short, titles

    def named(self, now: Live, his: str) -> list[str]:
        """This row of the chat list, which he named by any part of its name, then the other chats there that the same words fit.
        []: it is no chat of the list (one has a time beside its name), or he named none of it."""
        v = self._view()
        if v is None:
            return []
        rows = [r for r in v.rows if not r.message and any(_TIME.fullmatch(t.strip()) for t in r.texts) and self._in_list(v, r)]
        at = (_mid(now.rect), (now.rect[1] + now.rect[3]) / 2)
        mine = next((r.title for r in rows if (b := self.h.desk.live(r.refs[0]).rect) and b[0] <= at[0] <= b[2] and b[1] <= at[1] < b[3]), "")
        name, said = set(_telling(words(mine))), set(words(his))
        hit = name & said
        if not (name <= said and name or hit - _ADDRESS) or _another(his, name):
            return []
        others = [] if name <= said else [r.title for r in rows if r.title != mine and hit <= set(words(r.title))]
        return list(dict.fromkeys([mine, *others]))

    def _is_open(self, v: View, title: str) -> bool | None:
        """Is this chat open? None: nothing says whose it is."""
        said = _TO.search(v.message[1].name) if v.message else None
        if said:
            name = said[1].strip()
            return same_name(name, title) or same_name(re.sub(r"^group\s+", "", name, flags=re.I), title)
        return True if self._heads(v, title) else None

    def _heads(self, v: View, title: str) -> bool:
        """Does the name stand over the open chat?"""
        _, t, _, b = v.p.rect
        for ref, name, _ in self.h.desk.controls(v.p.hwnd, "TextControl", "ButtonControl", "GroupControl"):
            if same_name(name, title):
                now = self.h.desk.live(ref)
                if now is not None and now.rect[0] >= self._edge(v) and now.rect[1] < t + 0.3 * (b - t):
                    return True
        return False

    def over(self) -> str:
        """The name that stands over the open chat: the highest text to the right of the list. "": none can be read."""
        v = self._view()
        if v is None:
            return ""
        _, t, _, b = v.p.rect
        got = []
        for ref, name, _ in list(self.h.desk.controls(v.p.hwnd, "TextControl"))[:200]:      # each one costs a look at the window
            now = self.h.desk.live(ref) if name.strip() else None
            if now is not None and now.rect[0] >= self._edge(v) and now.rect[1] < t + 0.12 * (b - t):
                got.append((now.rect[1], now.rect[0], name.strip()))
        return min(got)[2] if got else ""

    def _open_name(self, v: View) -> str:
        said = _TO.search(v.message[1].name) if v.message else None
        return re.sub(r"^group\s+", "", said[1].strip(), flags=re.I) if said else ""

    # ---- acting, only through Hands ----

    def _wait(self, job: Job, until: float) -> bool:
        self.h.sleep(POLL_S)
        self.h._check_stop(job)
        return self.h.clock() < until

    def _ready(self, job: Job) -> View | None:
        """WhatsApp with a list that can be read, as soon as it is there."""
        until = self.h.clock() + READY_S
        while True:
            self.h._check_stop(job)
            v = self._view()
            if v is not None and v.search is not None and v.rows:
                return v
            if not self._wait(job, until):
                return v if v is not None and (v.search or v.rows) else None

    def _type(self, job: Job, v: View, text: str) -> bool:
        ref, now = v.search
        job.els["search"] = El("search", ref, v.p.hwnd, now.name, now.role)
        job.keys = self.h.desk.chromium(v.p.hwnd)    # a page sees real keys, a set value not always
        return self.h._t_type_text(job, {"id": "search", "text": text, "mode": "replace"}).ok

    def _clear(self, job: Job) -> bool:
        """The search text goes. The cursor goes back to where WhatsApp had put it."""
        v = self._view()
        if v is None or v.search is None:
            return False
        if v.search[1].value is not None and not v.text:
            return True
        was = v.message if v.message and self.h.desk.has_focus(v.message[0]) else None
        done = self._type(job, v, "")
        if done and was is not None:
            job.els["there"] = El("there", was[0], v.p.hwnd, was[1].name, was[1].role)
            self.h._t_click(job, {"id": "there"})    # on a text box: only the cursor
        return done

    def _results(self, job: Job, before: View, called: str) -> View:
        """The list once it shows what was searched: another one than before, and it stays so."""
        old, start = frozenset(r.title for r in before.rows), self.h.clock()
        last, since, v = None, start, before
        while self._wait(job, start + FOUND_S):
            v = self._view()
            if v is None:
                raise Stopped(AWAY)
            now, t = tuple(r.title for r in v.rows), self.h.clock()
            if now != last:
                last, since = now, t
            elif frozenset(now) != old and t - since >= (STILL_S if self._fitting(v, called)[0] >= NEARLY else NONE_S):
                break
        return v

    def _press(self, job: Job, title: str) -> bool | None:
        """Presses the row of this chat: by its own action, then with the mouse, and Enter only when neither opened
        it. True: its chat is open; None: nobody can tell."""
        opened: bool | None = False
        for how in ("press", "mouse", "enter"):
            for _ in range(2):                       # a new message came in: the row reads another way now, once more
                v = self._view()
                if v is None:
                    raise Stopped(AWAY)
                opened = self._is_open(v, title)
                rows = [r for r in v.rows if self._in_list(v, r)]
                mine = [r for r in rows if r.title == title]
                if opened or not mine:
                    return opened
                sent, job.sent = job.sent, False
                try:
                    if how != "enter":
                        ref, now = self._way(mine[0])
                        self.h._quiet.pop("chat", None)
                        job.els["chat"] = El("chat", ref, v.p.hwnd, now.name, now.role)
                        self.h._t_click(job, {"id": "chat", "how": how})
                    elif v.text and rows[0] is mine[0] and self.h.desk.has_focus(v.search[0]):
                        ref, now = v.search
                        self.h._t_press_keys(job, {"keys": "enter",
                                                   "_in": El("search", ref, v.p.hwnd, now.name, now.role)})
                except agent.Refused:
                    log.info("chats: a row wasn't pressed (%s)", how)
                pressed, job.sent = job.sent, sent or job.sent
                if pressed or how == "enter":
                    break
            until = self.h.clock() + OPENS_S
            while pressed:
                self.h._check_stop(job)
                v = self._view()
                opened = self._is_open(v, title) if v is not None else None
                if opened or not self._wait(job, until):
                    break
            if opened:
                return True
        return opened

    def _way(self, row: Row) -> tuple:
        """The part of the row that has an action of its own, else the row."""
        lives = [(ref, now) for ref in row.refs if (now := self.h.desk.live(ref)) is not None]
        if not lives:
            raise agent.Refused("The row is gone.")
        return next(((r, n) for r, n in lives if n.can & {"press", "default"}), lives[0])

    # ---- one order ----

    def open(self, name: str, show, *, heard=(), number=None, cancel=None):
        """name: as Claude or a command has it. show(): opens WhatsApp or brings it up. heard: his words, each hearing.
        number(): opens the chat by the number he saved for exactly this person."""
        from .tools import Failed
        h = self.h
        h._ready_thread()
        job = Job(Said(f"open the chat {name}"), cancel, raise_it=True, trust=True)  # opening a chat is harmless (control_gate)
        self._typed, self._twins, was = "", set(), (h.wrote, h.lifted)     # _typed: what stands in the search box
        h.wrote = h.lifted = None
        try:
            h._check_stop(job)
            called = _called(name)
            if self._front() is None:
                if number is not None:
                    return number()
                show()
            v = self._ready(job)
            if v is None:
                return number() if number is not None else Failed(
                    "WhatsApp's chat list can't be read yet. Is it signed in?", reason="not_ready")
            return self._go(job, v, called, heard, number)
        except Stopped as e:
            left = self._left()
            return Failed(left if job.stopped() else f"{str(e) or BUSY} {left}".strip(), reason="stopped")
        except (agent.Refused, Him) as e:
            return Failed(f"{e} {self._left()}".strip(), reason="refused")
        finally:
            h.wrote, h.lifted = was                  # what he typed before is still his last text

    def _left(self) -> str:
        return f"\"{self._typed}\" still stands in WhatsApp's search box." if self._typed else ""

    def _go(self, job: Job, v: View, called: str, heard, number):
        from .tools import Failed
        n, short, fit = self._fitting(v, called)
        there = self._open_name(v)
        if there and rank(called, there)[0] >= max(n, WHOLE):
            return f"The chat \"{_shown(there)}\" is open already."
        # A whole name goes at once, and an abbreviation too: WhatsApp's own search knows only words.
        one = len(fit) == 1 and fit[0] not in self._twins
        if number is not None and not (one and n >= WHOLE):
            return number()                          # his saved number is surer than a name like it
        if n < WHOLE and not (short and n >= NEARLY and _is_short(called) and one):
            n, fit = self._search(job, v, called, heard, n, fit)
        log.info("chats: %d row(s) in the list, %d fit", len(v.rows), len(fit))
        if not n or len(fit) > 1 or n == WEAK or fit[0] in self._twins:
            cleared = self._clear(job) if self._typed else True
            self._typed = "" if cleared else self._typed
            return self._unclear(called, n, fit)
        title = fit[0]
        now = self._view()
        if now is not None and self._is_open(now, title):
            done, line = True, f"The chat \"{_shown(title)}\" is open already."
        else:
            if self._typed and now is not None and not any(r.title == title for r in now.rows):
                self._clear(job)                     # it stood in the list, the search doesn't know it by these words
                self._typed = ""
                until = self.h.clock() + FOUND_S
                while not any(r.title == title for r in getattr(self._view(), "rows", ())) and self._wait(job, until):
                    pass
            done, line = self._press(job, title), f"Opened the chat \"{_shown(title)}\"."
        if self._typed:
            if self._clear(job):
                self._typed = ""
            else:
                line += f" {self._left()}"
        if done:
            return line
        return Failed(f"I pressed \"{_shown(title)}\" in WhatsApp's list, but I can't see that its chat is open.",
                      reason="not_seen")

    def _search(self, job: Job, v: View, called: str, heard, n: int, fit: list) -> tuple[int, list]:
        """The best fits among the rows seen so far and what WhatsApp's own search finds."""
        if v.search is None:
            return n, fit
        others = [_called(x) for x in map(_in_hearing, heard) if x]
        tries = [(_no_ji(called), called)]
        ws = [w for w in _telling(words(called)) if len(w) > 2]
        if len(ws) > 1:
            tries.append((max(ws, key=len), called))         # one word of it that was heard wrong finds nothing
        tries += [(o, o) for o in others if words(o) != words(called)]
        seen, top = list(fit), (n, fit)
        for i, (query, name) in enumerate(dict.fromkeys(tries)):
            if i >= SEARCHES:
                break
            before, self._typed = self._view() or v, query
            if not self._type(job, before, query):
                self.h._check_stop(job)
                self._typed = "" if self._clear(job) else self._typed
                raise agent.Refused("WhatsApp's search box didn't take the name.")
            got = self._results(job, before, name)
            found = self._fitting(got, name)
            seen = list(dict.fromkeys([*seen, *found[2]]))
            n, _, fit = best(name, seen)
            top = (n, fit) if n >= top[0] else top
            if n >= NEARLY:
                break
        return top

    def _unclear(self, called: str, n: int, fit: list):
        from .tools import Failed, Question
        if not fit:
            return Failed(f"I found no chat called \"{called}\" in WhatsApp.", reason="not_found")
        if len(fit) == 1 and n > WEAK:
            return Failed(f"Two chats are called \"{_shown(fit[0])}\". Ask him which of the two, then click that one.",
                          reason="twins")
        if len(fit) == 1:
            return Question(f"I found no \"{called}\". Is it \"{_shown(fit[0])}\"?")
        names = [f"\"{_shown(t)}\"" for t in fit[:SHOWN]]
        return Question(f"Which one: {', '.join(names[:-1])} or {names[-1]}?")


def _shown(title: str) -> str:
    return control_see.mask(title, True)
