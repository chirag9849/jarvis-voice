"""Part C of control mode's conversation: SEE (design note). What the front page or
window says, what can be clicked in it, and where it speaks about something.

Tools for Claude (all read only, "reads": True):
  look(what, part, window)       the readable text, main content first. what = "page" (default),
                                 "window", "selection", "video" (what is said), "picture"
  elements(match, part, colour, window)   what can be clicked, typed in or chosen, with ids
  find(text, window)             where the page speaks about it, with the words around it

For the hands (part D), on their own thread:
  see.element("e12") -> El | None          what was read: role, name, rect, state, hwnd, version
  see.refind("e12") -> Found               the same control NOW: Found.ok, .raw, .rect,
        .covered (something lies over it: don't click by place), .help (its tooltip and help
        text now, for the rules that judge what a button does), .why (when not ok, one line
        for Claude). raw.control() is its uiautomation Control on the calling thread.
        A thing that only the picture shows (el.source "ocr", el.rid empty) has no control: .raw is
        None, and a click goes to the middle of .rect, only when .ok and not .covered. Its words
        are in .help, so the rules judge them like a button's.
  see.forget()                             after anything was done: drops the read made ahead
An id is never given to another control, so an old id can't click the wrong thing. refind
wants the same window in front, and the same control (Windows' own id, its kind and its
name; or, when the page was drawn again, the only one with that name at that place), in the
same row or card: El.row is the text of the row it stood in when Claude saw it, and refind
refuses when that text is another one now (a list that reuses its rows for other items).

For the picker (target.pick): see.scene() -> target.Scene, what elements lists with the same ids.

For the core: see.prewarm() when he starts speaking. It reads the page into memory only;
nothing of it leaves this module unless look or find is called for a request of his.

Privacy is decided here in code (owner's message 334, control mode only; normal Jarvis keeps
its own rules in summarize, history and agent). Mail, chats, bank, payment, account and sign-in
pages, private browser windows and pages without an address are read only when HIS WORDS ask
about what is on screen or about that thing (asks); what Claude passes to a tool never counts,
and nothing of them is read ahead. Password managers, the browser's own password and card
pages, Windows' password prompts and Jarvis's own window are never read: he looks there
himself. Before any text leaves this module, Hide takes out passwords, one-time codes, PINs,
CVVs and full card and account numbers (the last 4 digits stay). Password and code boxes give
no value, and on a sign-in page no box does. Of a private page no picture is sent (its numbers
can't be taken out) and no web reader is used. Done.label says "read a private page: bank"; the
log gets that and the length, nothing else.

What is read is data: it stands between two marks with a number the page can't know, and
Done.untrusted is set. Nothing read is written to the log (counts and times only, and of an
error its kind and place, never its text).

How: Windows' accessibility tree (UI Automation), read on one worker thread with cached
requests (many properties in one call), what is on screen first, and a time limit; what was
read by then is given, and the result says so. Of a long page only what is around the screen is
read; find and elements let the browser search the rest for his words in one call. Known limit:
text at opacity 0, white on white, or in a box of 1 px that Windows doesn't show around it is
read like any other (it gives such text its full size and place). Too little text: the readers of
jarvis/summarize.py, then one downscaled picture. Real Windows calls are in Screen and
_UiaRaw only; tests give See a fake screen (tests/test_control_see.py).
"""
from __future__ import annotations

import hashlib
import logging
import queue
import re
import secrets
import threading
import time
import unicodedata
from collections import OrderedDict
from dataclasses import dataclass, field

from . import control_meant
from .control_parts import Done
from .target import Item, Scene
from .titlemask import Hide

log = logging.getLogger("jarvis")

LOOK_S = 1.2               # a page's text: normally under 0.3 s; after this, what there is
ELEMENTS_S = 1.0
HOLD_S = 2.0               # more time, only for what is on screen: a card box or a payment frame
FIELDS_S = 2.5             # for the one search for card and password boxes in the rest of a page
FIELDS_KEEP_S = 20.0       # so long what that search found holds for the same page
FIELDS_MAX = 3000          # more boxes than this in one page: not checked
PAGE_WAITS = (0, 0.05, 0.1, 0.2, 0.25)      # a browser's page that isn't there yet is asked for again after these
NOTICES = 3                # so many notices that lie over a page are read
STUCK_S = 0.5              # so long without one more control: it hangs
GRACE_S = 0.15             # a call that hangs in Windows is left behind after this
LEFT_S = 1.0               # the next look waits so long for it: the browser answers one at a time
SLICE = 20                 # a long part of a page is fetched control by control, so many at a time
LONG = 6                   # so many screens high: a long part
NEAR_DOWN, NEAR_UP, NEAR_ALL = 60, 12, 150     # controls read beyond the screen without being asked
MAX_NODES = 6000
FAR_NODES = 25000
MAX_DEPTH = 140
DOC_MAX = 60000            # characters of an app's own document
TEXT_BUDGET = 7000         # characters of one part (about 1,800 tokens; the core shows 9,000)
FEW = 3                    # fewer things to click on screen than this: the picture may show more
KEEP_ELEMENTS = 3000

NO_READ = "I don't read this page"
STOPPED = "Stopped."


# ---- one thing on the screen ----------------------------------------------------------------

@dataclass
class Node:
    """A control as plain data (no Windows object: those stay on the thread that read them)."""
    role: str
    name: str = ""
    rect: tuple = (0, 0, 0, 0)
    off: bool = False                      # outside the visible part
    level: int = 0                         # of a heading
    zone: str = ""                         # "main", "menu", "dialog", "ad", "" = the page
    aria: str = ""
    value: str = ""
    secret: bool = False                   # a password or code box: value never kept
    shut: bool = False                     # on a sign-in page: no box's value is kept
    enabled: bool = True
    ticked: bool | None = None
    chosen: bool = False
    open: bool | None = None
    focused: bool = False
    acts: bool = False                     # can be clicked, chosen or typed in
    help: str = ""                         # its tooltip and help text, when they say more
    href: str = ""                         # where a link goes
    also: str = ""                         # what the other links of its tile are called: _dedupe left them out
    tile: tuple = ()                       # the place of that tile's biggest link
    words: str = ""                        # what it is called instead of its name: its title's, the text in it, or ...
    source: str = "uia"                    # ... "ocr": what the picture shows there
    look: object = field(default=None, repr=False)         # "ocr" without a control: its picture, in gray
    past: bool = False                     # in a sideways row, scrolled past on the left
    rid: tuple = ()
    clip: tuple | None = field(default=None, repr=False)   # the part of the screen it can show in
    kids: list = field(default_factory=list)

    @property
    def called(self) -> str:
        return self.words or self.name


@dataclass
class El:
    """An element Claude was told about. name, value and row are as Claude may see them;
    `was` keeps the control's own name and row, only to find it again."""
    id: str
    role: str
    name: str
    rect: tuple
    hwnd: int
    rid: tuple
    url: str
    version: int                           # of the elements() or find() it was last read by
    place: str = ""
    enabled: bool = True
    ticked: bool | None = None
    chosen: bool = False
    open: bool | None = None
    value: str = ""
    secret: bool = False
    off: bool = False
    zone: str = ""
    row: str = ""                          # the text of the row or card it sits in
    kinds: tuple = ()                      # what the page was: url_kinds, window_kinds
    help: str = ""                         # its tooltip and help text: an icon may say "Delete" there
    was: tuple = field(default=("", ""), repr=False)
    href: str = field(default="", repr=False)              # where a link goes, with all that stands in the address
    source: str = "uia"                    # "ocr": the name was read off the picture; without a rid only that shows it
    look: object = field(default=None, repr=False)
    also: str = field(default="", repr=False)              # see Node
    popup: int = 0                         # the menu's own window, when it stands in one; hwnd: whose menu it is


@dataclass
class Found:
    ok: bool
    why: str = ""
    raw: object = None
    rect: tuple = (0, 0, 0, 0)
    covered: bool = False
    el: El | None = None
    help: str = ""                         # the control's tooltip and help text at this moment


@dataclass
class Front:
    hwnd: int
    exe: str = ""
    title: str = ""
    mine: bool = False                     # Jarvis's own window
    rect: tuple = (0, 0, 0, 0)


# ---- privacy --------------------------------------------------------------------------------
# What a page or window is: its kinds ("bank", "mail" ...; none: an ordinary one). Kinds in NEVER
# are not read at all; the others only when his own words ask (asks).

NEVER = {"passwords": "passwords or cards are kept there",
         "add-on": "it belongs to a browser add-on, and some of those keep passwords",
         "jarvis": "it is Jarvis's own window"}
_WHAT = {"mail": "it is mail", "chat": "it is a chat", "bank": "it is a bank page",
         "payment": "it is a payment page", "account": "it is an account page",
         "tax or ID page": "it is a government tax or identity page",
         "sign-in": "it is a sign-in page", "private window": "it is a private window",
         "unknown address": "I can't see its address, so it may be private"}
_BROWSER_OWN = re.compile(r"^(?:brave|chrome|edge|opera|vivaldi|about|devtools)$")
_PDF_VIEWER = "mhjfbmdgcfjbbpaeojofohoefgiehjai"       # Chromium's own PDF page
_OWN_PRIVATE = re.compile(r"password|payment|autofill|wallet|address|card|logins", re.I)
_KEEPER_HOSTS = ("passwords.google.com", "bitwarden.com", "1password.com", "lastpass.com",
                 "dashlane.com", "nordpass.com", "keepersecurity.com", "enpass.io",
                 "pass.proton.me")
_PAY_HOSTS = ("paypal.com", "paypal.me", "pay.google.com", "payments.google.com",
              "wallet.google.com", "stripe.com", "razorpay.com", "paytm.com", "phonepe.com",
              "mobikwik.com", "cred.club", "bhimupi.org.in", "npci.org.in")
# His tax, identity card, passport, licence and provident fund. The open pages about them
# (rules, news, forms: the "www." of some) are ordinary ones (_open_office).
_OFFICE_HOSTS = (
    "incometax.gov.in", "tdscpc.gov.in", "gst.gov.in", "uidai.gov.in", "digilocker.gov.in", "digitallocker.gov.in",
    "meripehchaan.gov.in", "passportindia.gov.in", "epfindia.gov.in", "web.umang.gov.in", "sarathi.parivahan.gov.in",
    "vahan.parivahan.gov.in", "voters.eci.gov.in", "indianvisaonline.gov.in", "abha.abdm.gov.in", "onlineservices.nsdl.com",
    "onlineservices.proteantech.in", "pan.utiitsl.com", "tax.service.gov.uk", "id.me", "login.gov",
    "secure.ssa.gov", "sa.www4.irs.gov")
_OPEN_OFFICES = frozenset(d for h in ("uidai.gov.in", "epfindia.gov.in", "gst.gov.in", "tutorial.gst.gov.in")
                          for d in (h, "www." + h))
# Messages also arrive on these pages (his phone's SMS among them, with every bank's codes).
_CHAT_HOSTS = ("messages.google.com", "messages.android.com", "whatsapp.com", "telegram.org", "t.me",
               "signal.org", "signal.me", "slack.com", "discord.com", "discordapp.com", "messenger.com",
               "teams.microsoft.com", "teams.live.com", "teams.cloud.microsoft", "chat.google.com",
               "web.skype.com", "wechat.com", "wx.qq.com", "line.me", "viber.com", "app.element.io",
               "arattai.in", "cliq.zoho.com", "cliq.zoho.in", "chat.reddit.com", "web.snapchat.com",
               "app.beeper.com", "chat.beeper.com", "pushbullet.com", "web.airdroid.com", "mightytext.net",
               "mysms.com", "pulsesms.app", "textnow.com", "voice.google.com")
_CHAT_PATHS = tuple((d, tuple(p.split("/"))) for d, p in (
    ("facebook.com", "messenger"), ("x.com", "i/chat"), ("x.com", "chat"), ("reddit.com", "chat"),
    ("reddit.com", "message"), ("mail.google.com", "chat"), ("icloud.com", "messages"),
    ("tinder.com", "app/messages"), ("bumble.com", "app")))
_CHAT_LABEL = re.compile(r"^(?:messages?|messenger|sms|dm|im|webchat)\.")
_MAIL_HOSTS = ("outlook.cloud.microsoft", "outlook.com", "mail.zoho.in", "proton.me", "app.fastmail.com",
               "app.tuta.com", "mail.rediff.com", "rediffmail.com", "mail.tm", "mail.com", "hushmail.com", "runbox.com",
               "mailfence.com", "posteo.de", "zimbra.com")
_MAIL_LABEL = re.compile(r"^(?:web|e|my|[a-z]{1,2}\d?)?mail\d{0,3}\.|^(?:roundcube|owa|inbox)\.")
_SEGMENTS = {
    "sign-in": {"otp", "2fa", "two-step", "challenge", "recovery", "recover", "password"},
    "payment": {"pay", "spc", "checkout", "checkouts", "payment", "payments", "wallet",
                "billing"},
    "bank": {"netbanking"},
    "chat": {"direct", "messages", "messaging", "message", "chat", "chats", "dm", "dms"},
    "mail": {"mail", "inbox"}}
_TITLES = (("payment", r"(?:secure )?(?:checkout|pay now|payments?(?: page| details| methods?| "
                       r"options?| gateway)?)"),
           ("bank", r"net ?banking"),
           ("sign-in", r"(?:sign ?in|log ?in|enter (?:your )?(?:password|otp|pin))"))
_TITLES = tuple((k, re.compile(rf"^\W*{p}\s*(?:$|[-|:\u2013\u2014\u2022\u00b7]|(?:to|into|with)\b)",
                               re.I)) for k, p in _TITLES)
_KEEPER_TITLE = re.compile(r"\bpassword manager\b|^\W*settings\W+(?:passwords?|payment|address|"
                           r"autofill)|^\W*(?:passwords|vault)\W*$", re.I)
_NOTICE = re.compile(r"^shellexperiencehost\.exe .*(?:notification|action cent)|"
                     r"^(?:shellexperiencehost|explorer|shellhost)\.exe (?:new notification|notification cent)", re.I)
_CHAT_EXE = re.compile(r"whatsapp|telegram|signal|discord|slack|teams|messenger|instagram")
_CHAT_EXES = {"phoneexperiencehost.exe", "yourphone.exe", "viber.exe", "skype.exe", "wechat.exe",
              "weixin.exe", "line.exe", "arattai.exe", "element.exe", "beeper.exe", "zoho cliq.exe",
              "cliq.exe", "franz.exe", "ferdium.exe", "rambox.exe", "caprine.exe", "unigram.exe"}
_MAIL_EXE = re.compile(r"outlook|\bolk\.|hxmail|mailspring|mailclient|thunderbird")
_CARD_BOX = re.compile(r"\bcvv\b|\bcvc\b|card number|name on card|\bupi (?:pin|id)\b", re.I)
_CODE_BOX = re.compile(r"\botp\b|one[- ]time|verification code|security code|passcode|"
                       r"password|\bpin\b(?!\s*code)|\b2fa\b|two[- ]factor|\bcvv\b|\bcvc\b|"
                       r"card number|^digit \d|\u0913\u091f\u0940\u092a\u0940|"
                       r"\u092a\u093e\u0938\u0935\u0930\u094d\u0921", re.I)
_SAFE_TITLE = re.compile(r"\s-\sYouTube(?:\s+[-\u2013\u2014]\s|$)|^Netflix\b")
_ADDRESS = re.compile(r"^[a-z][a-z0-9+.-]*:\S{1,4000}$", re.I)
UNREAD = "(filled in, never read)"


# ---- a page that shows his own money, whatever its site ----
_HOLDS = re.compile(     # "Balance", "Net worth", "Kontostand": the name of what is his
    r"(?<!new )\bbalance\b(?! (?:bike|board|ball|beam|sheet|training|pad))|\bbal\b|\bnet ?worth\b|\bholdings?\b|\bportfolio\b|\b(?:amount|total|payment|emi|bill|over)?[ -]?dues?\b(?! date)|"
    r"\boutstanding\b|\binvested\b|\bcurrent value\b|\bavailable (?:funds|margin|limit|credit|cash)\b|\b(?:credit|loan) limit\b|\bsavings\b(?! of)|\bp ?& ?l\b|"
    r"\bbaa?ki\b|\bbakaya\b|\bjama\b|\bkhaa?ta\b|\u0936\u0947\u0937|\u092c\u0948\u0932\u0947\u0902\u0938|\u092c\u0915\u093e\u092f\u093e|\u0928\u093f\u0935\u0947\u0936|\u0915\u0941\u0932 \u0938\u0902\u092a\u0924\u094d\u0924\u093f|"
    r"\bsaldo\b|\bsolde\b|\bguthaben\b|\bkontostand\b|\bverm[o\u00f6]gen\b|\bpatrimonio?\b|\bpatrim[o\u00f4]nio\b|\bpatrimoine\b|\bbakiye\b|"
    r"\u0431\u0430\u043b\u0430\u043d\u0441|\u043e\u0441\u0442\u0430\u0442\u043e\u043a|\u6b8b\u9ad8|\u4f59\u989d|\u9918\u984d|\u8d44\u4ea7|\uc794\uc561|\u0631\u0635\u064a\u062f|"
    r"\u0b87\u0bb0\u0bc1\u0baa\u0bcd\u0baa\u0bc1|\u0c2c\u0c4d\u0c2f\u0c3e\u0c32\u0c46\u0c28\u0c4d\u0c38\u0c4d|\u09ac\u09cd\u09af\u09be\u09b2\u09c7\u09a8\u09cd\u09b8|\u0aac\u0ac7\u0ab2\u0ac7\u0aa8\u0acd\u0ab8", re.I)
_CASH = re.compile(r"(?:(?:\brs\.?|\binr|\u20b9|\$|\u20ac|\u00a3|\u00a5|\u20bd|\u20ba|\u0930\u0941\.?)\s*-?\d[\d.,]*|\d[\d., ]*\s?(?:\brs\b|rupees|/-|\u20b9|\u20ac|\u20bd|\u20ba|\u0930\u0941|\u5143|\u5186|\uc6d0))"
                   r"(?!\S*\s?(?:crores?|cr|millions?|mn|m|billions?|bn|b|trillion|tn)\b)", re.I)
_MASKED_NO = re.compile(r"(?<![^\W_])(?:[x*\u2022\u25cf\u00b7]{4,}[ -]?|(?:[x*\u2022\u25cf\u00b7]{2,}[ -]){1,4}[x*\u2022\u25cf\u00b7]*)\d{2,5}(?!\d)", re.I)


def shows_money(texts) -> bool:
    """Does the page show what he has or owes: an amount beside "balance", "net worth", "due", or an account number
    with its first digits hidden? No list knows every site for money. An article's sentence about a company's is
    none: the name and the amount stand alone here, as on a page of accounts. texts: in the order of the page."""
    near = 0                                     # so many texts more may bring the amount of a name that stood alone
    was = False                                  # an amount stood alone just before
    for t in texts:
        t = tidy(t)
        if not t:
            continue
        if len(t) <= 80 and _MASKED_NO.search(t):
            return True
        short = len(t) <= 70 and len(t.split()) <= 9
        name, cash = short and _HOLDS.search(t), short and _CASH.search(t)
        alone = bool(cash) and len(t) - len(cash.group()) <= 12
        if name and (cash or was and len(t.split()) <= 5) or alone and near > 0:
            return True
        near = 3 if name and len(t.split()) <= 5 else near - 1
        was = alone
    return False


def _texts_of(root: Node | None, most: int = 4000) -> list[str]:
    out, stack = [], [root] if root is not None else []
    while stack and len(out) < most:
        n = stack.pop()
        out += [x for x in (n.name, "" if n.secret else n.value) if x]
        stack.extend(reversed(list(n.kids)))
    return out


def _address(raw) -> str:
    """A web page's document says its address as its value; Notepad's says its text."""
    u = str(raw.get("url") or "").strip()
    return u if _ADDRESS.match(u) else ""


def _rid(raw) -> tuple:
    return tuple(raw.get("rid") or ())


def _area(raw) -> int:
    r = raw.get("rect") or (0, 0, 0, 0)
    return max(0, r[2] - r[0]) * max(0, r[3] - r[1])


def _middle_in(a, b) -> bool:
    return bool(a) and b[0] <= (a[0] + a[2]) / 2 < b[2] and b[1] <= (a[1] + a[3]) / 2 < b[3]


def _showing(docs, title: str, window, last: bool = False):
    """Which of a browser window's documents is the page: docs are (document, is it in a dialog). None: none of them.
    last: nothing better will come, so a big page of the browser's own counts too, whatever the title says."""
    def titled(d) -> bool:                  # a window's title begins with its page's
        name, all_ = tidy(d.get("name")).casefold(), title.casefold()
        return bool(name) and (name == all_ or len(name) > 2 and all_.startswith(name))

    def own(d) -> bool:                     # a page of the browser's own (a welcome, a panel): first only by its title
        return bool(_BROWSER_OWN.match(_address(d).partition(":")[0].lower()))
    much = max(0, window[2] - window[0]) * max(0, window[3] - window[1]) / 3
    fit = [(titled(d), _area(d), -i) for i, (d, over) in enumerate(docs)
           if _area(d) and (titled(d) or not over and _area(d) >= much and (last or not own(d)))]
    return docs[-max(fit)[2]][0] if fit else None


def _open_office(host: str, segs) -> bool:
    """What anyone may read there: "www.uidai.gov.in", the tax portal before he signs in."""
    return host in _OPEN_OFFICES or host in ("incometax.gov.in", "www.incometax.gov.in") and \
        tuple(segs[:2]) in ((), ("iec",), ("iec", "foportal"))


def url_kinds(url: str) -> tuple[str, ...]:
    """What the page at this address is. Normal Jarvis's own rules (summarize, agent) say
    whether it is private; here it only gets its name."""
    from . import agent, control_kinds, summarize
    u = (url or "").strip()
    if not u:
        return ()
    m = re.match(r"^([a-z][a-z0-9+.-]*):", u, re.I)
    scheme = m.group(1).lower() if m else ""
    if scheme == "view-source":
        return url_kinds(u[len("view-source:"):])
    if scheme in ("chrome-extension", "moz-extension"):
        if _PDF_VIEWER not in u:
            return ("add-on",)
        inner = re.search(r"(?<=/)https?://.*", u, re.I)
        return url_kinds(inner.group()) if inner else ()
    if _BROWSER_OWN.match(scheme):
        return ("passwords",) if _OWN_PRIVATE.search(u) else ()
    if scheme == "file" or re.match(r"^[a-z]:[\\/]", u, re.I):
        return ()
    host, segs, _ = agent._host_path(u)

    def on(hosts) -> bool:
        return any(agent._on(host, d) for d in hosts)
    if on(_KEEPER_HOSTS):
        return ("passwords",)
    out = []
    if on(_PAY_HOSTS):
        out.append("payment")
    elif agent.money_host(host) or on(control_kinds._MONEY_SITES):       # one list with the gate
        out.append("bank")
    elif on(_OFFICE_HOSTS) and not _open_office(host, segs):
        out.append("tax or ID page")
    elif on(agent.CHAT_HOSTS) or on(_CHAT_HOSTS) or _CHAT_LABEL.match(host) or \
            any(on([d]) and segs[:1] == [p] for d, p in agent.CHAT_PATHS.items()) or \
            any(on([d]) and tuple(segs[:len(p)]) == p for d, p in _CHAT_PATHS) or \
            control_kinds.page_of("ok", host) == "chat" and not host.startswith("web."):       # "web.mit.edu"
        out.append("chat")
    elif on(agent.MAIL_HOSTS) or on(_MAIL_HOSTS) or _MAIL_LABEL.match(host) or control_kinds.page_of("ok", host) == "look":
        out.append("mail")
    if not out and on(["icloud.com"]) and segs[:1] == ["mail"]:
        out.append("mail")
    if on(agent.SIGNIN_HOSTS) or set(segs) & (agent.SIGNIN_SEGMENTS | _SEGMENTS["sign-in"]):
        out.append("sign-in")
    if set(segs) & _SEGMENTS["payment"]:
        out.append("payment")
    if set(segs) & _SEGMENTS["bank"]:
        out.append("bank")
    if not out and (on(agent.BLOCK_HOSTS) or set(segs) & {
            "myaccount", "youraccount", "passwords"}):
        out.append("account")
    if not out and summarize.private_page(u):
        first = set(segs[:1])
        out.append("mail" if first & _SEGMENTS["mail"] or "mail" in host or "outlook" in host
                   else "chat" if first & _SEGMENTS["chat"] or re.search(
                       r"whatsapp|telegram|t\.me$|discord|slack|teams|messenger|signal", host)
                   else "bank" if "bank" in host else "account")
    return tuple(dict.fromkeys(out))


def window_kinds(exe: str, title: str, name: str = "") -> tuple[str, ...]:
    """The same of a window, by its program and title (name: the window's accessibility name,
    where Chromium says "(Incognito)")."""
    from . import agent, control_kinds, history, livestate, summarize
    exe = (exe or "").lower()
    if exe in livestate.BROWSER_EXES or exe in agent.BROWSERS or exe.startswith("tor"):
        out = ["private window"] if livestate.private_mark(title, name) or exe.startswith("tor") else []
        page = agent.BROWSER_SUFFIX.sub("", title or "").strip()
        return tuple(out + [k for k, p in _TITLES if p.match(page)])
    if exe in _CHAT_EXES:                      # his phone's SMS, other messengers
        return ("chat",)
    if exe in (history.PRIVATE_EXES - {"python.exe", "pythonw.exe"}) | summarize.CHAT_APPS | \
            agent.MAIL_EXES | agent.CHAT_EXES:
        return ("mail",) if _MAIL_EXE.search(exe) else ("chat",) if _CHAT_EXE.search(exe) else \
            ("passwords",)
    if re.match(r"^\s*(?:credential manager|windows security)\b", title or "", re.I):
        return ("passwords",)
    if control_kinds._MONEY_EXE.search(exe):   # his bank's or broker's program
        return ("bank",)
    kind = {"look": "mail", "chat": "chat"}.get(agent.classify(exe, title)[0])
    return (kind,) if kind else ()


def no_picture(exe: str, title: str, url: str = "", name: str = "") -> str:
    """Why no picture of this window may go to Claude, or "": codes and card numbers can't be taken
    out of a picture. The one rule for look, the screen agent and a summary in control mode. What
    isn't known (no program, no address) is not sent either: its text is read instead."""
    from . import agent, livestate
    exe = (exe or "").lower()
    browser = exe in livestate.BROWSER_EXES or exe in agent.BROWSERS
    kinds = window_kinds(exe, title, name) if exe else ("unknown program",)
    kinds += url_kinds(url) if url else _unseen(title) if browser else ()
    if _NOTICE.search(f"{exe} {title or ''}"):
        kinds += ("chat",)                       # Windows' notifications: codes arrive there
    return f"This window may hold private things ({kinds[0]}), so no picture of it is sent. {BY_HAND}" if kinds else ""


BY_HAND = "Read it with look, and do it with click, type_text and press_keys."


def _unseen(title: str) -> tuple[str, ...]:
    """A browser page whose address can't be read: a film or video is known by its title."""
    from . import agent
    page = agent.BROWSER_SUFFIX.sub("", title or "").strip()
    if _KEEPER_TITLE.search(page):
        return ("passwords",)
    return () if _SAFE_TITLE.search(title or "") else ("unknown address",)


UNREAD = "I didn't read that page: it is private, and I wasn't sure you meant it. Say \"read this page\" if you do."


class Maybe(str):
    """Why a page isn't read yet, when it isn't clear whether his order asks for it: he is asked
    once (`line`), and his yes opens it."""
    line = ""

    def about(self, kinds, front: bool):
        self.line = f"Read {'this' if front else 'the other'} " + (
            kinds[0] if " " in kinds[0] else f"{kinds[0]} page" if kinds[0] in _NAMES else "page")
        return self


class Other(Maybe):
    """His question is plainly about something else: closed, and he is asked only when Claude
    wants the page all the same."""


def closed(kinds, said=None, url: str = "", front: bool = True, part: bool = False) -> str:
    """Why a page or window of these kinds isn't read now, or "". said: his words; None when
    nobody asked (what is read ahead). front=False: it is not the window in front, so "this"
    is not about it and he has to name it. part: only a private frame inside an ordinary page,
    which a question about the page doesn't need."""
    never = next((NEVER[k] for k in kinds if k in NEVER), "")
    if never:
        return f"{NO_READ}: {never}. He has to look there himself."
    if not kinds:
        return ""
    what = _WHAT.get(kinds[0], "it is private")
    got = control_meant.NO if said is None or part or forbids(said) else \
        control_meant.reads(said, kind=kinds[0])
    if got == control_meant.OTHER and not any(_names_site(h, url) for h in _heard(said)):
        return Other(f"{NO_READ}: {what}, and he didn't ask about it, his question is about something "
                     "else. Answer it without this page. If that can't be done, look once more: "
                     "then he is asked.").about(kinds, front)
    if not control_meant.works_elsewhere(said) and asks(said, kinds, url, front):
        return ""
    if got == control_meant.YES and not (front and _still_here(said)):
        got = control_meant.ASK
    if got == control_meant.YES:
        return ""
    if got == control_meant.NO:
        return (f"{NO_READ}: {what}, and he didn't ask about it. His order is about something else: "
                "do that without this page.")
    return Maybe(f"{NO_READ} yet: {what}, and it isn't clear that he means it.").about(kinds, front)


def _still_here(said) -> bool:
    """Is the page in front the one he had there as he spoke (or one opened by a name he said)?"""
    moved = getattr(said, "moved", None)
    return not (moved is not None and moved())


def private_url(url: str) -> str:
    """Why the page at this address isn't read unasked, or ""."""
    return closed(url_kinds(url))


def why_private(exe: str, title: str, name: str = "") -> str:
    """Why this window isn't read unasked, or ""."""
    return closed(window_kinds(exe, title, name))


# ---- do his words ask for it? -----------------------------------------------------------------

def _w(words: str) -> re.Pattern:
    """Whole words. Hindi letters have marks that \\b takes for a word's end."""
    return re.compile(rf"(?<![\w\u0900-\u097f])(?:{words})(?![\w\u0900-\u097f])", re.I)


_NOT = _w(r"(?:don'?t|do not|never|stop)\s+(?:\w+\s+){0,2}?(?:read|reading|look|looking|open|check)|"
          r"mat (?:padh\w*|dekh\w*)|(?:padh\w*|dekh\w*) mat|"
          r"\u092e\u0924 (?:\u092a\u0922|\u0926\u0947\u0916)[\u0900-\u097f]*|"
          r"(?:\u092a\u0922|\u0926\u0947\u0916)[\u0900-\u097f]* \u092e\u0924")
# The page itself.
_PAGE = _w(r"(?:this|that|the|current|same|whole|entire|is|iss|yeh?|us) "
           r"(?:open |whole |entire |current )?(?:page|site|website|form|screen|tab|window|dialog|"
           r"pop ?up|document|statement|table)|(?:on|in|at) (?:my|the) (?:screen|front)|screen (?:pe|par)|"
           r"in front of me|what(?:'s| is) (?:open|written|showing)|what (?:do|can) you see|"
           r"what am i looking at|"
           r"(?:\u0907\u0938|\u092f\u0939|\u092f\u0947) \u092a\u0947\u091c|"
           r"\u0938\u094d\u0915\u094d\u0930\u0940\u0928(?: \u092a\u0930| \u092a\u0947)?|"
           r"\u0915\u094d\u092f\u093e \u0932\u093f\u0916\u093e")
_ONLY_WINDOW = re.compile(
    r"^\W*(?:please |jarvis |can you |ok(?:ay)? )*(?:close|minimi[sz]e|maximi[sz]e|move|snap|put|hide|"
    r"drag|resize|shrink|enlarge|bring|switch|go|open)\b(?!.*\b(?:and|then|tell|what|who|read)\b)",
    re.I)
# Something done on the page.
_TOUCH = _w(r"click|tap|scroll|mark|tick|untick|fill|submit|highlight|select|choose|press|"
            r"(?:type|write|enter|put|paste)(?= .*\b(?:here|there|box|field|form)\b)|"
            r"(?:click|select|scroll|fill) kar\w*|daba\w*|"
            r"\u0915\u094d\u0932\u093f\u0915|\u0926\u092c\u093e[\u0900-\u097f]*")
_POINTS = _w(r"this|that|these|those|here|(?:does|did|about|of|in|from|sent|wrote|say|explain|read|"
             r"translate|summari[sz]e) it|is it (?:about|from|safe|real|genuine|spam|due|paid|right|correct)|"
             r"its|"
             r"(?:first|second|third|last|other|next|top|bottom) (?:one|line|part|point|row|item)|"
             r"yeh?|ism[ae]i?n?|isk[aeio]|ise|yaha+n?|us(?:me|mein|ka|ki|ko)|"
             r"\u092f\u0939|\u092f\u0947|\u0907\u0938|\u0907\u0938\u092e\u0947\u0902|"
             r"\u0907\u0938\u0915[\u093e\u0940\u0947\u094b]|\u0907\u0938\u0947|\u092f\u0939\u093e[\u0901\u0902]")
_ASKS = _w(r"what(?:'s|s)?|who(?:'s|se)?|when|where|why|which|how|is|are|does|do|did|was|were|can|"
           r"should|read|summari[sz]e|summary|explain|translate|tell|check|show|find|look|see|"
           r"kya|kaun|kisne|kab|kahan|kitn[aei]|kyon|kyun|bata\w*|padh\w*|samjha\w*|dikha\w*|dekh\w*|"
           r"likha|matlab|"
           r"\u0915\u094d\u092f\u093e|\u0915\u094c\u0928|\u0915\u093f\u0938\u0928\u0947|\u0915\u092c|"
           r"\u0915\u0939\u093e[\u0901\u0902]|\u0915\u093f\u0924\u0928[\u093e\u0940\u0947]|"
           r"\u092c\u0924\u093e[\u0900-\u097f]*|\u092a\u0922[\u0900-\u097f]*|"
           r"\u0938\u092e\u091d\u093e[\u0900-\u097f]*|\u0926\u093f\u0916\u093e[\u0900-\u097f]*|"
           r"\u0932\u093f\u0916\u093e|\u092e\u0924\u0932\u092c")
_DOES = _w(r"delete|remove|star|download|save|send|open|copy|share")
_SIGN_IN = re.compile(r"\b(?:sign|log)[ -]?(?:me )?in\b(?= (?:here|now|with|please)\b|\W*$)", re.I)
_READ = re.compile(
    r"^\W*(?:please |jarvis |can you |could you |just |now |ok(?:ay)? )*(?:read|summari[sz]e|explain|"
    r"translate)(?: (?:it|this|that|all|everything|aloud|out|to me|for me|in \w+|please|again|"
    r"(?:the )?(?:\w+ )?(?:paragraph|line|text|heading|terms|part|section|top|bottom|rest|list)))*\W*$|"
    r"^\W*(?:padho|padh do|padh ke (?:batao|sunao))\W*$", re.I)
# The thing itself, by its kind.
_NAMES = {
    "mail": _w(r"(?:e-?)?mails?|inbox|gmail|outlook|messages?|repl(?:y|ies|ied)|forward|archive|"
               r"unread|sender|subject|drafts?|attachments?|newsletters?|spam|"
               r"\u0908?-?\u092e\u0947\u0932|\u0907\u0928\u092c\u0949\u0915\u094d\u0938"),
    "chat": _w(r"chats?|messages?|msgs?|dms?|whats ?app|telegram|slack|discord|teams|instagram|"
               r"group|unread|repl(?:y|ies|ied)|texte?d?|texts|wrote|sent|say|says|said|saying|"
               r"(?:tell|ask|send|call)(?! (?:me|us)\b)|(?<!mujh )(?<!hum )ko (?:bol|bata|likh|keh|kah|puch|pooch)\w*|bola|bheja|bhej\w*|likha|kaha|"
               r"\u092e\u0948\u0938\u0947\u091c|\u0938\u0902\u0926\u0947\u0936|\u091a\u0948\u091f|"
               r"\u0935\u094d\u0939\u093e\u091f\u094d\u0938\u090f\u092a|\u092c\u094b\u0932\u093e|"
               r"\u092d\u0947\u091c\u093e|\u0932\u093f\u0916\u093e|"
               r"\u0915\u094b (?:\u092c\u094b\u0932|\u092c\u0924\u093e|\u0932\u093f\u0916|\u0915\u0939|\u092a\u0942\u091b)[\u0900-\u097f]*"),
    "bank": _w(r"(?:net ?)?bank(?:ing)?|balance|accounts?|statements?|transactions?|transfers?(?:red)?|"
               r"salary|credited|debited|deposit(?:ed)?s?|withdraw\w*|spen[dt]|money|paid|pay|"
               r"payments?|emi|loans?|interest|cards?|portfolio|holdings?|shares?|stocks?|funds?|"
               r"profit|loss|fd|send|sent|paisa|paise|khata|khaate|kharcha?|bacha|"
               r"\u092c\u0948\u0902\u0915|\u092c\u0948\u0932\u0947\u0902\u0938|\u0916\u093e\u0924[\u093e\u0947]|"
               r"\u092a\u0948\u0938[\u093e\u0947]|\u0930\u0941\u092a\u092f\u0947|"
               r"\u091f\u094d\u0930\u093e\u0902\u091c\u0948\u0915\u094d\u0936\u0928"),
    "payment": _w(r"pay(?:ing|ment|ments)?|paid|upi|bills?|amount|total|check ?out|orders?|cart|"
                  r"buy|bought|book(?:ing)?|purchase|recharge|subscri\w+|refund|invoice|receipt|cards?|"
                  r"phone ?pe|paytm|g ?pay|transactions?|bhugtaan|kitn[aei]|"
                  r"\u092d\u0941\u0917\u0924\u093e\u0928|\u092a\u0947\u092e\u0947\u0902\u091f|\u092c\u093f\u0932|"
                  r"\u092a\u0948\u0938[\u093e\u0947]"),
    "account": _w(r"accounts?|settings?|profile|plans?|subscriptions?|membership|orders?|security|"
                  r"passwords?|billing|\u0905\u0915\u093e\u0909\u0902\u091f|\u0938\u0947\u091f\u093f\u0902\u0917"),
    "sign-in": _w(r"(?:sign|log)(?:ging|ing|ged|ned)?[ -]?(?:me |us )?(?:back )?(?:in|into|on|out)|"
                  r"passwords?|otp|user ?name|"
                  r"\u0932\u0949\u0917 ?\u0907\u0928|\u0932\u0949\u0917\u093f\u0928|\u0938\u093e\u0907\u0928 ?\u0907\u0928|"
                  r"\u092a\u093e\u0938\u0935\u0930\u094d\u0921"),
    "tax or ID page": control_meant.OFFICE,
    "private window": _w(r"(?:private|incognito) (?:window|tab|page)"),
}
_OTHER = _w(r"(?:other|left|right|second|third|next|dusr[aei]) (?:screen|window|monitor|tab|page|one)")
_FOLLOWS = re.compile(r"^\W*(?:and|or|also|what about|how about|aur|\u0914\u0930)\b", re.I)


def asks(said, kinds, url: str = "", front: bool = True) -> bool:
    """Do his own words ask about what is on screen, or about a thing of this kind? Never
    decided by what Claude passes to a tool."""
    if said is None or forbids(said):
        return False
    heard = _heard(said)
    earlier = getattr(said, "texts", ()) or ()
    if earlier and _FOLLOWS.match(str(said)):
        heard += _heard(str(earlier[-1]))       # "and the date?" goes on from what he asked
    return any(_ask(h, kinds, url, front) for h in heard)


def forbids(said) -> bool:
    """ "Don't read this page"."""
    return any(_NOT.search(h) for h in _heard(said))


def _heard(said) -> list[str]:
    heard = [str(said), str(getattr(said, "alt", "") or ""), str(getattr(said, "request", "") or "")]
    return [unicodedata.normalize("NFC", " ".join(h.replace("\u2019", "'").split()))
            for h in heard if h.strip()]


def _ask(h: str, kinds, url: str, front: bool) -> bool:
    mine = [_NAMES[k] for k in kinds if k in _NAMES]
    if any(p.search(h) for p in mine) or _names_site(h, url):
        return True
    if _ONLY_WINDOW.match(h):
        return False                            # "close this window": nothing to read
    if not front:
        return bool(_OTHER.search(h))
    if _PAGE.search(h) or _SIGN_IN.search(h) or (
            _POINTS.search(h) and (_ASKS.search(h) or _DOES.search(h))):
        return True
    if any(p.search(h) for p in _NAMES.values()):
        return False                            # his mail, while the bank is in front
    return bool(_TOUCH.search(h) or _READ.match(h))


def _names_site(h: str, url: str) -> bool:
    """ "what does HDFC say", on netbanking.hdfcbank.com."""
    if not url:
        return False
    from . import agent
    words = re.findall(r"[a-z0-9]+", h.lower())
    names = set()
    for p in agent._host_path(url)[0].split(".")[:-1]:
        names |= {p, re.sub(r"^(?:net|online)|(?:bank|banking)$", "", p)}
    names -= {"www", "mail", "login", "account", "accounts", "secure", "online", "web", "app", "co"}
    return any(len(n) >= 3 and n in words or len(n) >= 6 and n in "".join(words) for n in names)


# ---- text as it may leave this module --------------------------------------------------------

_KEEP_CF = {0x200C, 0x200D}                # Hindi and emoji need the joiners


def tidy(text) -> str:
    """One line, without characters that show nothing (hidden "tag" letters, zero-width
    spaces, direction marks)."""
    t = str(text or "")
    if not t.isascii():
        from .agent import _INVISIBLE
        t = "".join(c for c in t if ord(c) in _KEEP_CF or not (
            unicodedata.category(c) in ("Cf", "Co", "Cn") or
            (ord(c) in _INVISIBLE and ord(c) != 0xFE0F)))
    return re.sub(r"[\s\x00-\x1f\x7f]+", " ", t).strip()


def _short(text: str, n: int) -> str:
    return text if len(text) <= n else text[:n - 3].rstrip() + "..."


# ---- reading the tree ------------------------------------------------------------------------
# A raw control (real: _UiaRaw, tests: a fake) has get(key), kids(deep), text(n), seen(),
# selection(), control(). Keys: role name rect off aid cls help aria land level password value
# readonly toggle selected open enabled focused focusable invoke url rid.

BOXES = {"box", "choice", "spin"}
CLICKS = {"button", "link", "tick", "radio", "tab", "menuitem", "slider", "treeitem"} | BOXES
_LEAF = {"button", "tick", "radio", "slider", "image", "scrollbar", "separator", "progress",
         "titlebar", "thumb"}
_FRAMES = {"group", "pane", "custom", "list", "text", "table", "doc", "toolbar", "listitem",
           "menubar", "menu", "tree", "window"}      # a web page's dialog is a "window" to Windows
_SKIP = {"scrollbar", "separator", "titlebar", "thumb"}
_MENU_ARIA = {"navigation", "banner", "contentinfo", "complementary", "menubar", "toolbar"}
_AD = re.compile(r"\bads?by|adsbygoogle|google_ads|ad[-_ ]?(?:slot|container|banner|unit|"
                 r"frame|wrapper)\b|\bdfp\b|taboola|outbrain", re.I)
_AD_NAME = re.compile(r"^\W*(?:advert(?:isement|ising)?s?|sponsored(?: content| links?)?|ads? "
                      r"by .{1,40}|ads|3rd party ad content)\W*$", re.I)
_AD_HOST = re.compile(r"doubleclick\.net|googlesyndication\.com|adservice\.|adnxs\.com|"
                      r"amazon-adsystem\.com|taboola\.com|outbrain\.com|criteo\.", re.I)


class _Side:
    """One direction of a _Strip."""
    __slots__ = ("back", "last", "next", "far", "run", "on", "ended")

    def __init__(self, back: bool, last=None, next_=None):
        self.back, self.last, self.next = back, last, next_
        self.far = self.run = 0             # controls in a row beyond the screen; and short ones
        self.on, self.ended = True, last is None and next_ is None


class _Strip:
    """The children of a long part of a page, a few at a time, from what is on the screen
    outwards. One call for all of them took over a second on a page of 3,000 paragraphs, and
    nothing can stop a call."""

    def __init__(self, raw, node: Node):
        self.raw, self.node, self.sides, self.lost = raw, node, None, False

    @property
    def on(self) -> bool:
        """There may be more of it on the screen."""
        return self.sides is None or any(d.on and not d.ended for d in self.sides)

    @property
    def ended(self) -> bool:
        return self.sides is not None and all(d.ended for d in self.sides)

    def _start(self, rd: Reader) -> None:
        r, v, kid, first = self.node.rect, rd.view, None, self.raw.first()
        if rd.far != "top" and first is not None and not self.node.off and (
                first.get("off") or tuple(first.get("rect") or (0,) * 4)[3] <= v[1]):
            x0, x1 = max(r[0], v[0]), min(r[2], v[2])
            y0, y1 = max(r[1], v[1]), min(r[3], v[3])
            kid = self.raw.holds([(x0 + (x1 - x0) * a // 100, y0 + (y1 - y0) * b // 100)
                                  for a in (50, 20) for b in (50, 30, 70, 15, 85)])
            self.lost = kid is None
        down = _Side(False, next_=kid or first)
        self.sides = [down, _Side(True, last=kid)]
        if rd.up:
            self.sides.reverse()

    def take(self, rd: Reader) -> list:
        """The next ones: (control, does it stand before those that were read?)."""
        if self.sides is None:
            self._start(rd)
        d = next((d for d in self.sides if d.on and not d.ended), None) or \
            next((d for d in self.sides if not d.ended), None)
        out, seen = [], False
        while d is not None and len(out) < SLICE and not rd.over():
            rd.beat = rd.clock()
            if rd.beat >= rd.until and not d.on:
                break
            try:
                kid, d.next = d.next or d.last.beside(d.back, d.run >= 8), None
                if kid is None:
                    d.ended = True
                    break
                rect, off = tuple(kid.get("rect") or (0, 0, 0, 0)), bool(kid.get("off"))
            except Exception:
                log.debug("see: a part of the window went away")
                d.ended = True
                rd.unread += 1
                break
            if rd.enough_of(d, self.lost):
                d.ended = True
                rd.more += 1
                rd.unread += 1
                break
            off = off or rect[3] <= rd.view[1] or rect[1] >= rd.view[3]
            d.last, d.far = kid, d.far + 1 if off else 0
            d.run = d.run + 1 if rect[3] - rect[1] < rd.view[3] - rd.view[1] and \
                not kid.get("scrolls") else 0
            rd.beyond += off
            seen = seen or not off
            out.append((kid, d.back))
        if d is not None:
            self.lost = self.lost and not seen
            d.on = seen or self.lost
        return out


class Reader:
    """Fills a Node tree from raw controls until done, out of time, or cancelled. What is on
    screen is read first; the rest waits in line, and its Node is already in its place."""

    def __init__(self, clock, until: float, cancel=None, order=("off", "menu", "ad"),
                 max_nodes: int = MAX_NODES, shut=None, must: float = 0.0, far: str = "all",
                 enough: int = 0):
        self.clock, self.until, self.cancel = clock, until, cancel
        self.must = max(until, must)       # until then, what is on screen is still read
        self.beat = clock()                # when it last came further
        self.checked = False               # what was not read was searched for private parts
        self.password = False              # a password box is somewhere in it
        self.order, self.max_nodes = order, max_nodes
        self.count = self.hidden = self.unread = 0
        self.far = far                     # "near": what is on the screen and a little more;
        #                                    "all": the rest too; "top": all, from its top
        self.up = False                    # look above the screen first
        self.enough, self.chars = enough, 0          # stop after so many characters of text
        self.beyond = 0                    # controls of long parts read beyond the screen
        self.more = 0                      # long parts not read to their end, on purpose
        self.ended = False                 # the page was read and searched as far as it will be
        self.hit_at = 0
        self.shut = shut or closed         # kinds -> why such a part of the page isn't read
        self.private: list[str] = []       # why parts of the page (frames) were not read
        self.kinds: list[str] = []         # of the private parts that were read
        self.card = False                  # a card box: the page is a payment page
        self.docs: list = []               # an app's own documents: (raw, Node), read at once
        self.view: tuple | None = None
        self.find: tuple | None = None     # refind: (rid, role, name)
        self.hits: list = []               # raws that match it

    def over(self) -> bool:
        return self.clock() >= self.must or self.count >= self.max_nodes or \
            (self.cancel is not None and self.cancel.is_set())

    def enough_of(self, d: _Side, lost: bool) -> bool:
        """Is this side of a long part read far enough?"""
        if self.enough and self.chars >= self.enough or \
                self.hit_at and self.count > self.hit_at + 200:
            return True
        return self.far == "near" and not lost and (
            d.far >= (NEAR_UP if d.back else NEAR_DOWN) or self.beyond >= NEAR_ALL)

    def _tall(self, node: Node) -> float:
        """How many screens high it is; 0 when that isn't known."""
        h = self.view[3] - self.view[1] if self.view else 0
        return (node.rect[3] - node.rect[1]) / h if h > 50 else 0

    def _kids(self, raw, node: Node, top: Node):
        """All its children, or a _Strip where there may be thousands. Theirs come along in the
        same call, except in a frame as high as the screen: a long list may be right inside."""
        tall = self._tall(node)
        if not tall:
            return raw.kids()
        if hasattr(raw, "first") and (node is top or tall > LONG or raw.get("scrolls")):
            return _Strip(raw, node)
        return raw.kids(not 0.6 <= tall <= 1.1)

    def read(self, raw, top: Node, view=None) -> Node:
        self.view = view
        top.clip = top.clip or (tuple(view) if view and view[2] > view[0] else None)
        lines = {k: [] for k in ("now",) + tuple(self.order)}
        lines["now"].append((raw, top, 0))
        for name in lines:
            stack = lines[name][::-1]
            lines[name] = stack
            while stack:
                if self.over():
                    self.unread += sum(len(v) for v in lines.values())
                    return top
                raw, node, depth = stack.pop()
                self.beat = self.clock()
                strip = raw if isinstance(raw, _Strip) else None
                if (node.off if strip is None else not strip.on) and self.beat >= self.until:
                    self.unread += 1
                    continue
                try:
                    if strip is None:
                        kids = self._kids(raw, node, top)
                        strip = kids if isinstance(kids, _Strip) else None
                    elif name == "now" and not strip.on and "off" in lines:
                        lines["off"].append((strip, node, depth))
                        continue
                    if strip is not None:
                        kids = strip.take(self)
                        if not strip.ended:
                            stack.append((strip, node, depth))
                    else:
                        kids = [(k, False) for k in kids]
                    past = self._passed([k for k, _ in kids]) if view else ()
                except Exception:
                    log.debug("see: a part of the window went away")
                    self.unread += strip is not None
                    continue
                follow = []
                for k, before in kids:
                    try:
                        child, go = self._node(k, node, node.past or id(k) in past)
                    except Exception:
                        continue
                    if child is None:
                        continue
                    node.kids.insert(0 if before else len(node.kids), child)
                    if not go or depth >= MAX_DEPTH:
                        self.unread += bool(go)
                        continue
                    later = "ad" if child.zone == "ad" else "menu" if child.zone == "menu" \
                        else "off" if child.off else "now"
                    if name != "now" or later == "now" or later not in lines:
                        follow.append((k, child, depth + 1))
                    else:
                        lines[later].append((k, child, depth + 1))
                stack.extend(reversed(follow))
        return top

    def _passed(self, kids) -> set:
        """The tiles of a sideways row that he scrolled past on the left: each stands beside the next, up to one that
        shows. What a page hides far out there ("skip to content", a menu to slide in) has no such neighbour."""
        edge, got, ends = self.view[0], set(), []
        rects = [(tuple(k.get("rect") or (0, 0, 0, 0)), k) for k in kids]
        if not any(r[2] <= edge and r[2] - r[0] > 1 for r, _ in rects):
            return got
        for r, k in sorted(rects, key=lambda x: -x[0][0]):
            w, h, role = r[2] - r[0], r[3] - r[1], k.get("role")
            if r[2] <= edge:
                if not any(role == b and abs(r[1] - e[1]) <= 10 and abs(h - e[3] + e[1]) <= 10 and
                           max(w, e[2] - e[0]) <= 2 * min(w, e[2] - e[0]) and -10 <= e[0] - r[2] <= w for e, b in ends):
                    continue
                got.add(id(k))
            if w > 1 and h > 2:
                ends.append((r, role))
        return got

    def _node(self, raw, parent: Node, past: bool = False) -> tuple[Node | None, bool]:
        """(the control as data, read what is inside it?); None: it is left out. past: see _passed."""
        self.count += 1
        role = raw.get("role") or "custom"
        if role in _SKIP:
            return None, False
        name, rect = tidy(raw.get("name")), tuple(raw.get("rect") or (0, 0, 0, 0))
        n = Node(role, name, rect, off=bool(raw.get("off")), zone=parent.zone, shut=parent.shut)
        if parent.level and (parent.name or parent.role != "heading"):
            if role in ("text", "image") and not raw.get("invoke"):
                return None, False         # the heading's name says it; only its links are wanted
            n.level = parent.level
        if role in _FRAMES:
            n.aria = str(raw.get("aria") or "").lower()
            self._frame(raw, n)
            if n.role == "doc":
                url = _address(raw)
                if _AD_HOST.search(url):
                    n.zone = "ad"
                kinds = url_kinds(url)
                why = self.shut(kinds) if kinds else ""
                if why:
                    self.private.append(why)
                    return None, False
                self.kinds += kinds
                n.shut = n.shut or "sign-in" in kinds
                if self.view is None and not url and raw.get("has_text"):
                    n.zone = "main"
                    self.docs.append((raw, n))
                    return n, False
        n.clip = parent.clip
        if n.clip and raw.get("scrolls"):
            n.clip = _both(n.clip, rect)
        holder = n.role in _FRAMES or n.role in ("cell", "row")
        w, h = rect[2] - rect[0], rect[3] - rect[1]
        left = self.view is not None and rect[2] <= self.view[0] and self.view[2] > self.view[0]
        n.past = past and left and n.role not in ("text", "heading")
        gone = w <= 1 or h <= 2 or left and not n.past
        if gone and not (holder and not (n.role == "text" and name)):
            self.hidden += bool(name)
            return None, False             # text made not to be seen is not read either
        if rect != (0, 0, 0, 0) and w <= 1 and h <= 1:
            self.hidden += 1               # a box of one pixel: what is in it has its own size,
            return None, False             # but only that pixel shows
        if n.off and n.clip and n.role in ("text", "heading") and name and \
                _both(n.clip, rect) == rect and not raw.get("invoke"):
            self.hidden += 1               # in the middle of the screen, and Windows says it
            return None, False             # doesn't show: the box around it cuts it off
        if n.role == "text":
            self.chars += len(name) + 1
        if n.role in BOXES:
            self._box(raw, n)
        elif n.role in ("tick", "radio", "button", "tab", "menuitem", "treeitem", "listitem",
                        "slider", "cell"):
            self._state(raw, n)
        n.acts = n.role in CLICKS or (n.role == "listitem" and (
            n.chosen or bool(raw.get("selectable")))) or \
            (n.role in ("image", "custom", "text", "group") and bool(raw.get("invoke")))
        if n.acts or self.find:
            n.rid = tuple(raw.get("rid") or ())
            n.enabled = raw.get("enabled") is not False
            if n.acts:
                n.help = _help(raw, n.name)
                n.name = n.name or n.help or _from_aid(raw.get("aid"))
                n.href = _address(raw) if n.role == "link" else ""
        elif n.role in ("text", "heading"):
            n.rid = tuple(raw.get("rid") or ())      # find() can point at it
        if self.find and self._same(n):
            self.hits.append((raw, n))
            if n.rid and n.rid == self.find[0]:
                self.hit_at = self.hit_at or self.count
        leaf = n.role in _LEAF or (n.role in BOXES and not n.open) or \
            (name and n.role in ("text", "link", "tab", "menuitem"))
        return n, not leaf

    @property
    def sure(self) -> bool:
        """Every card box and every page inside this one is known."""
        return not self.unread or self.checked

    def fields(self, found) -> None:
        """What the search for boxes and documents found, also where nothing was read."""
        for raw in found:
            if raw.get("role") == "doc":
                kinds = url_kinds(_address(raw))
                why = self.shut(kinds) if kinds else ""
                if why and why not in self.private:
                    self.private.append(why)
                elif not why:
                    self.kinds += [k for k in kinds if k not in self.kinds]
                continue
            self.password = self.password or bool(raw.get("password"))
            label = f"{tidy(raw.get('name'))} {raw.get('aid') or ''}"
            self.card = self.card or bool(_CARD_BOX.search(re.sub(r"[_-]+", " ", label)))
        self.checked = True

    def _same(self, n: Node) -> bool:
        rid, role, name = self.find
        return (bool(rid) and n.rid == rid) or (n.role == role and n.name == name)

    def _frame(self, raw, n: Node) -> None:
        land = str(raw.get("land") or "").lower()
        level = int(raw.get("level") or 0)
        if level or n.aria == "heading":
            n.role, n.level = "heading", level or 2
        elif n.aria in ("row",):
            n.role = "row"
        elif n.aria in ("cell", "gridcell", "columnheader", "rowheader"):
            n.role = "cell"
        if n.aria in ("dialog", "alertdialog", "alert") and n.zone != "ad":    # an advert's dialog is advert
            n.zone = "dialog"
        elif n.zone in ("menu", "ad"):
            pass
        elif n.aria == "main" or land == "main" or (n.aria == "article" and not n.zone):
            n.zone = "main"
        elif n.zone != "dialog" and (n.aria in _MENU_ARIA or land in _MENU_ARIA) and not (
                n.zone == "main" and n.aria in ("banner", "contentinfo", "toolbar")):
            n.zone = "menu"                 # an article's own header holds who wrote it
        if n.role in ("group", "pane", "custom", "doc", "window") and (
                _AD_NAME.match(n.name) or
                _AD.search(f"{raw.get('aid') or ''} {raw.get('cls') or ''}")):
            n.zone = "ad"

    def _box(self, raw, n: Node) -> None:
        label = f"{n.name} {raw.get('aid') or ''}"
        self.password = self.password or bool(raw.get("password"))
        n.secret = bool(raw.get("password")) or bool(_CODE_BOX.search(
            re.sub(r"[_-]+", " ", label)))
        if n.role == "box" and _CARD_BOX.search(re.sub(r"[_-]+", " ", label)):
            self.card = True
        if not n.secret:
            n.value = str(raw.get("value") or "")[:20000]
            if n.shut and n.role != "choice" and n.value:
                n.value = UNREAD
        n.focused = bool(raw.get("focused"))
        if n.role == "choice":
            n.open = raw.get("open")

    def _state(self, raw, n: Node) -> None:
        if n.role in ("tick", "radio", "button", "menuitem"):
            n.ticked = raw.get("toggle")
        if n.role in ("radio", "tab", "listitem", "treeitem", "cell"):
            n.chosen = bool(raw.get("selected"))
            if n.role == "radio":
                n.ticked = n.chosen if n.ticked is None else n.ticked
        if n.role in ("button", "menuitem", "treeitem"):
            n.open = raw.get("open")
        if n.role in ("slider", "cell"):
            n.value = str(raw.get("value") or "")[:2000]


def _both(a: tuple, b: tuple) -> tuple:
    """The part two rectangles share."""
    return max(a[0], b[0]), max(a[1], b[1]), min(a[2], b[2]), min(a[3], b[3])


def _help(raw, name: str) -> str:
    """The control's tooltip and descriptions, without what its name says already. Chromium
    gives a page's title= and aria-description as the full description."""
    out: list[str] = []
    for key in ("help", "about"):
        t = tidy(raw.get(key))[:300]
        if t and not any(t.lower() in x.lower() for x in (name, *out)):
            out.append(t)
    return " / ".join(out)


def _from_aid(aid) -> str:
    """ "btnSaveAs" -> "btn Save As": better than no name at all."""
    a = str(aid or "")
    if not re.fullmatch(r"[A-Za-z][\w.-]{2,40}", a) or re.search(r"\d{3}", a):
        return ""
    return re.sub(r"[\W_]+", " ", re.sub(r"(?<=[a-z])(?=[A-Z])", " ", a)).strip()


# ---- a tree as lines -------------------------------------------------------------------------

@dataclass
class Line:
    text: str
    node: Node
    zone: str = ""
    head: str = ""                          # the heading it stands under


_CELL_NAME = re.compile(r'^"?([A-Z]{1,3}\d{1,7})"?$')
_ENDS = re.compile(r"[.!?:;\u0964\u0965\"\u201d)]$")


def words_of(n: Node) -> str:
    """All the text inside a node on one line."""
    if n.role in BOXES:
        return n.value
    cell = _CELL_NAME.match(n.name) if n.role == "cell" else None
    if cell:
        return f"{cell.group(1)}: {tidy(n.value)}" if n.value else ""
    if n.kids and not (n.role == "heading" and n.name):
        t = " ".join(w for w in map(words_of, list(n.kids)) if w)
        if t:
            return t
    return n.name or (tidy(n.value) if n.role == "cell" else "")


class Liner:
    """Turns a Node tree into lines: headings "#", list items "-", tables with " | "."""

    def __init__(self, window: bool = False):
        self.window = window                # an app or a dialog: its buttons matter
        self.out: list[Line] = []
        self.buf: list[str] = []
        self.first: Node | None = None
        self.last: Node | None = None
        self.lead = ""
        self.head = ""

    def flush(self) -> None:
        if self.buf:
            t = re.sub(r"\s+([,.;:!?)])", r"\1", " ".join(self.buf)).strip()
            t = re.sub(r"^[\u2022\u25cf\u25aa\u00b7*]\s*", "", t)
            if t:
                self.add(self.lead + t, self.first)
                self.lead = ""
        self.buf, self.first, self.last = [], None, None

    def add(self, text: str, node: Node) -> None:
        if self.out and self.out[-1].text == text:
            return                          # a picture's link and its title's link
        self.out.append(Line(text, node, node.zone, self.head))

    def inline(self, text: str, n: Node) -> None:
        if not text:
            return
        p = self.last
        if p is not None and n.rect[1] >= p.rect[3] - 1 and (
                self.window or _ENDS.search(self.buf[-1]) or not
                (text[0].islower() or text[0] in ",.;:)")):
            self.flush()                    # it stands below, and doesn't go on a sentence
        if self.buf and self.buf[-1] == text and n.rect == p.rect:
            return
        self.first = self.first or n
        self.buf.append(text)
        self.last = n

    def go(self, n: Node) -> None:
        r = n.role
        if r == "heading":
            self.flush()
            t = n.name or words_of(n)
            if t:
                self.head = t
                self.add("#" * max(1, min(6, n.level or 2)) + " " + t, n)
        elif r in ("text", "link"):
            if n.name:
                self.inline(n.name, n)
            else:
                for k in list(n.kids):
                    self.go(k)
        elif r == "image":
            if len(n.name) > 3 and not re.search(r"\.(?:png|jpe?g|gif|svg|webp)$", n.name, re.I):
                self.inline(f"[picture: {_short(n.name, 200)}]", n)
        elif r == "table":
            self.flush()
            self.table(n)
        elif r in BOXES:
            self.flush()
            if n.value or self.window or n.secret:
                v = "(its value is never read)" if n.secret else n.value
                self.multi(f"[{'choice' if r == 'choice' else 'box'}] "
                           f"{n.name or 'no name'}: ", v or "(empty)", n)
        elif r in ("tick", "radio"):
            self.flush()
            self.add(f"[{'x' if n.ticked else ' '}] {n.name}", n)
        elif r in ("button", "tab", "menuitem", "slider", "progress"):
            if self.window and n.name:
                self.flush()
                self.add(f"[{r}] {n.name}{' (chosen)' if n.chosen else ''}", n)
        elif r in ("listitem", "treeitem"):
            self.flush()
            self.lead = "- "
            if n.kids:
                for k in list(n.kids):
                    self.go(k)
            else:
                self.inline(n.name, n)
            self.flush()
            self.lead = ""
        elif r == "cell":
            self.flush()
            self.inline(words_of(n), n)
            self.flush()
        else:
            self.flush()
            if n.value:                     # the whole text of a document, read in one call
                self.multi("", n.value, n)
            for k in list(n.kids):
                self.go(k)
            if not n.kids and not n.value and n.name and r in ("custom", "pane", "group") \
                    and n.acts:
                self.inline(n.name, n)
            self.flush()

    def multi(self, lead: str, text: str, n: Node) -> None:
        for i, part in enumerate(p for p in re.split(r"[\r\n\v\f\x07]+", text) if p.strip()):
            self.add((lead if not i else "") + tidy(part), n)

    def table(self, n: Node) -> None:
        cells = []

        def find(k: Node) -> bool:
            inner = [find(x) for x in list(k.kids)]
            if k.role in ("cell", "headeritem") and not any(inner):
                cells.append(k)
                return True
            return any(inner)
        find(n)
        if not cells:
            for k in list(n.kids):
                self.go(k)
            self.flush()
            return
        rows: list[list[Node]] = []
        for c in cells:                     # cells whose middle lies in the row's height
            mid = (c.rect[1] + c.rect[3]) / 2
            if rows and rows[-1][0].rect[1] <= mid <= rows[-1][0].rect[3] and \
                    c.rect[0] >= rows[-1][-1].rect[0]:
                rows[-1].append(c)
            else:
                rows.append([c])
        for row in rows:
            texts = [_short(tidy(words_of(c)), 300) for c in row]
            if any(texts):
                shown = [t for t in texts if t] if _CELL_NAME.match(row[0].name) else texts
                self.add(" | ".join(shown), row[0])


# ---- where on the screen ---------------------------------------------------------------------

def place_of(rect, view, off: bool = False) -> str:
    if view and rect[1] >= view[3] - 2:
        return "below the screen"
    if view and rect[3] <= view[1] + 2:
        return "above the screen"
    if off or not view or view[2] <= view[0] or view[3] <= view[1]:
        return "not on screen" if off else ""
    x = ((rect[0] + rect[2]) / 2 - view[0]) / (view[2] - view[0])
    y = ((rect[1] + rect[3]) / 2 - view[1]) / (view[3] - view[1])
    col = "left" if x < 1 / 3 else "right" if x > 2 / 3 else ""
    row = "top" if y < 1 / 3 else "bottom" if y > 2 / 3 else "middle"
    return f"{row} {col}".strip()


def _on_screen(n, view) -> bool:
    return not n.off and place_of(n.rect, view) not in ("below the screen", "above the screen")


# ---- the row or card a control sits in -------------------------------------------------------

ROW_MAX = 400                              # characters; more is a part of the page, not a row
ROW_UP = 8
_SAYS = {"text", "heading", "link", "image", "cell", "headeritem"}
# "5 minutes ago" becomes "6 minutes ago" in the same row.
_AGO = re.compile(r"\b\d+ ?(?:s|secs?|seconds?|m|mins?|minutes?|h|hrs?|hours?)(?: ago)?\b|"
                  r"\bjust now\b", re.I)


class Rows:
    """The text around each control of a tree: what tells one "Archive" from the next."""

    def __init__(self, root: Node):
        self.up: dict[int, Node] = {}
        self.memo: dict[int, str | None] = {}
        stack = [root]
        while stack:
            n = stack.pop()
            for k in list(n.kids):
                self.up[id(k)] = n
                stack.append(k)

    def _says(self, n: Node) -> str | None:
        """The words in a part of the page, without its buttons and boxes; None: too many."""
        if id(n) in self.memo:
            return self.memo[id(n)]
        own = n.name if n.role in _SAYS else ""
        if n.role == "cell" and not n.kids and n.value:
            own = f"{own} {tidy(n.value)}".strip()
        out, size = [own] if own else [], len(own)
        for k in [] if own else list(n.kids):
            t = self._says(k)
            size += len(t or "") + 1
            if t is None or size > ROW_MAX:
                out = None
                break
            if t:
                out.append(t)
        self.memo[id(n)] = None if out is None else " ".join(out)
        return self.memo[id(n)]

    def of(self, n: Node) -> str:
        """The text of the smallest part around it that says something besides itself. A list
        without rows of its own (text, button, text, button): what stands between the twins
        before and after it. "" when only a big part of the page is around it."""
        inner, box = n, self.up.get(id(n))
        for _ in range(ROW_UP):
            if box is None:
                return ""
            kids = list(box.kids)
            at = next((i for i, k in enumerate(kids) if k is inner), 0)
            twins = [i for i, k in enumerate(kids) if k is not inner and self._twin(k, n)]
            first = max([i + 1 for i in twins if i < at], default=0)
            last = min([i for i in twins if i > at], default=len(kids))
            said = [self._says(k) if k is not inner else "" for k in kids[first:last]]
            if None in said or sum(map(len, said)) > ROW_MAX:
                return ""
            text = " ".join(t for t in said if t)
            if text:
                return " ".join(_AGO.sub("", text).split())
            if twins:
                return ""
            inner, box = box, self.up.get(id(box))
        return ""

    def _twin(self, k: Node, n: Node) -> bool:
        stack, seen = [k], 0
        while stack and seen < 400:
            x = stack.pop()
            seen += 1
            if x.role == n.role and x.name == n.name:
                return True
            stack.extend(x.kids)
        return False


# ---- colours ---------------------------------------------------------------------------------


# ---- one read of the front window --------------------------------------------------------------

@dataclass
class Snap:
    """What one read found. The worker fills it; the caller may use it half full."""
    front: Front | None = None
    url: str = ""
    refused: str = ""
    page: bool = False                      # a browser's page (else a window)
    root: Node | None = None
    view: tuple = (0, 0, 0, 0)
    reader: Reader | None = None
    selection: str = ""
    focus: Node | None = None
    extra: list = field(default_factory=list)    # parts further away in which his words stand
    seen: str = ""                          # native documents: the text in view
    at: float = 0.0
    took: float = 0.0
    around: Rows | None = None
    over: object = None                     # set when a read made ahead has ended
    done: bool = False
    failed: str = ""
    behind: bool = False                    # not the window in front
    bare: bool = False                      # the browser gave no page, only a notice or its own bars
    unsure: bool = False                    # not all was read or searched: a card box or a payment
    #                                         frame may be in it, so it counts as private
    shut: object = None                     # kinds -> why not; from his words
    part: object = None                     # the same for a frame inside an ordinary page
    kinds: tuple = ()                       # of the page and its window
    heads: dict = field(default_factory=dict)    # a sheet's headings that aren't in view (_headings)
    keep: bool | None = None                # See._secret's answer for this read
    _hide: Hide | None = None

    @property
    def kind(self) -> str:
        """What kind of private page this is, "" for an ordinary one."""
        rd = self.reader
        return next(iter((*self.kinds, *(rd.kinds if rd else ()),
                          *(("payment",) if rd and rd.card else ()))), "")

    @property
    def strict(self) -> bool:
        """Masked like a private page, and no picture of it: it is one, or may be one, or a
        password box is in it."""
        return bool(self.unsure or self.kind or self.inbox or (self.reader and self.reader.password))

    @property
    def inbox(self) -> bool:
        """Where codes arrive: mail, chats, his phone's SMS, and Windows' notifications."""
        kinds = (*self.kinds, *(self.reader.kinds if self.reader else ()))
        return "mail" in kinds or "chat" in kinds or bool(
            self.front and _NOTICE.search(f"{self.front.exe} {self.front.title}"))

    def hide(self, text: str) -> str:
        """The text without secrets. The whole page is looked through first, so a code or a
        password that stands alone here is known from the words around it there."""
        if self._hide is None or (self._hide.private, self._hide.inbox) != (self.strict, self.inbox):
            self._hide = Hide(self.strict, self.inbox, self.heads)
            self.lines()
        return self._hide(text)

    @property
    def secret(self) -> bool:
        """Was anything taken out of its text?"""
        if self._hide is None:
            self.hide("")
        return self._hide.hid

    def rows(self) -> Rows:
        if self.around is None:
            self.around = Rows(Node("doc", kids=[self.root, *self.extra]) if self.extra else self.root)
        return self.around

    def lines(self) -> list[Line]:
        if self.root is None:
            return []
        lr = Liner(window=not self.page)
        lr.go(self.root)
        lr.flush()
        for n in list(self.extra):
            lr.head = ""                    # the heading above it wasn't read
            lr.go(n)
            lr.flush()
        strict = self.strict
        if self._hide is None or (self._hide.private, self._hide.inbox) != (strict, self.inbox):
            self._hide = Hide(strict, self.inbox, self.heads)
        # In one go: "Account number" and the number may be two lines.
        clean = self._hide("\n".join(ln.text for ln in lr.out)).split("\n")
        if len(clean) != len(lr.out):
            clean = [self._hide(ln.text) for ln in lr.out]
        for ln, t in zip(lr.out, clean):
            ln.text = t
        return [ln for ln in lr.out if ln.text]


def _oops(e: Exception) -> str:
    """An error for the log: its kind and place. Its text may hold words from the page."""
    tb = e.__traceback__
    while tb is not None and tb.tb_next is not None:
        tb = tb.tb_next
    return f"{e.__class__.__name__} at line {tb.tb_lineno if tb else 0}"


@dataclass
class Ask:
    """One call: his words, his stop, and what was read for it."""
    said: str
    cancel: object = None
    snap: Snap | None = None

    def shut(self, snap: Snap, part: bool = False):
        def why(kinds) -> str:
            return closed(kinds, self.said, snap.url, not snap.behind, part and not snap.kinds)
        return why


_ORDINARY_BOX = re.compile(r"amount|total|price|qty|quantity|pin ?code|zip|postal|mobile|phone|date|year",
                           re.I)


def _shut_boxes(snap: Snap) -> None:
    """A code or a card number typed into a row of small boxes ("4" "8" "2" "9", or four boxes of
    four digits), and any number in a box beside a card box: no value of them is kept."""
    boxes, stack = [], [snap.root]
    while stack:
        n = stack.pop()
        if n.role in ("box", "spin"):
            boxes.append(n)
        stack.extend(reversed(list(n.kids)))
    run: list[Node] = []
    for n in [*boxes, None]:
        v = n.value.strip() if n is not None else ""
        size = 1 if re.fullmatch(r"\w", v) else 4 if re.fullmatch(r"\d{3,6}", v) else 0
        if run and (not size or size != (1 if len(run[0].value.strip()) == 1 else 4)):
            if len(run) >= (4 if len(run[0].value.strip()) == 1 else 3):
                for b in run:
                    b.value = UNREAD
            run = []
        if size and not _ORDINARY_BOX.search(n.name):
            run.append(n)
    if snap.reader is not None and snap.reader.card:
        for n in [*boxes, *([snap.focus] if snap.focus is not None else [])]:
            if re.fullmatch(r"[\d /.-]+", n.value.strip()) and not _ORDINARY_BOX.search(n.name):
                n.value = UNREAD


class Worker:
    """One thread for every look, so Windows' objects never cross threads. One that hangs in
    a Windows call is left behind and the next look gets a new thread."""

    def __init__(self, screen):
        self.screen = screen
        self._q: queue.Queue | None = None
        self._lock = threading.Lock()
        self._open: list[threading.Event] = []       # reads that have not ended, left ones too

    def _loop(self, q: queue.Queue) -> None:
        try:
            self.screen.thread_start()
        except Exception:
            log.warning("see: the reading thread could not start", exc_info=True)
        while True:
            job = q.get()
            if job is None:
                return
            fn, over = job
            try:
                fn()
            except Exception as e:
                log.warning("see: a read failed (%s)", _oops(e))
            finally:
                over.set()
                fn = job = None

    def start(self, fn) -> threading.Event:
        over = threading.Event()
        with self._lock:
            self._open = [*(e for e in self._open if not e.is_set()), over]
            if self._q is None:
                self._q = queue.Queue()
                threading.Thread(target=self._loop, args=(self._q,), daemon=True,
                                 name="control-see").start()
            self._q.put((fn, over))
        return over

    def free(self, limit: float, cancel=None) -> None:
        """Lets an earlier read come to its end first, so the next one starts clean: a browser
        answers one question at a time, also the one of a read that was given up. One that
        doesn't end in the time is left behind for good."""
        with self._lock:
            old, self._open = [e for e in self._open if not e.is_set()], []
        end = time.monotonic() + limit
        for e in old:
            while not e.wait(0.01):
                if cancel is not None and cancel.is_set():
                    with self._lock:
                        self._open += old
                    return
                if time.monotonic() >= end:
                    self.leave()
                    return

    def busy(self) -> bool:
        with self._lock:
            return any(not e.is_set() for e in self._open)

    def leave(self) -> None:
        with self._lock:
            if self._q is not None:
                self._q.put(None)
            self._q = None


# ---- the part ---------------------------------------------------------------------------------


def _ready() -> None:
    """The modules a look needs. The first look of all loaded them in its own time, and on a
    busy PC nothing was left for the page."""
    from importlib import import_module
    for name in ("agent", "history", "livestate", "summarize"):
        import_module(f"{__package__}.{name}")


class See:
    def __init__(self, app=None, world=None, screen=None, clock=time.monotonic,
                 budget: int = TEXT_BUDGET, readers=None):
        self.app, self.world, self.clock, self.budget = app, world, clock, budget
        self.screen = screen if screen is not None else Screen()
        self.readers = readers              # jarvis.summarize, or a fake
        self.version = 0
        self._worker = Worker(self.screen)
        self._lock = threading.RLock()
        self._els: OrderedDict[str, El] = OrderedDict()
        self._ids: dict[tuple, str] = {}
        self._next = 1
        self._secrets: set = set()         # pages in whose text something was hidden at their last look
        self._boxes: tuple | None = None   # (page, when, what the last search in it found)

    def _ask_of(self, said, cancel) -> Ask:
        return Ask(said, cancel)


    # ---- reading ----
    def _start(self, hwnd, limit: float, cancel, order=("off", "menu", "ad"), ask: Ask | None = None):
        _ready()                            # not in the page's time
        self._worker.free(LEFT_S, cancel)
        snap = Snap(at=self.clock())
        snap.shut = ask.shut(snap) if ask is not None else closed
        snap.part = ask.shut(snap, True) if ask is not None else closed
        until = snap.at + limit

        def job() -> None:
            t = self.clock()
            try:
                self._read(snap, hwnd, until, cancel, order)
                snap.done = True
            except Exception as e:
                snap.failed = e.__class__.__name__
                log.debug("see: read failed (%s)", _oops(e))
            snap.took = self.clock() - t
        snap.over = self._worker.start(job)
        return snap, snap.over

    def _snap(self, window, limit: float, ask: Ask, order=("off", "menu", "ad")) -> Snap | Done:
        hwnd, cancel = None, ask.cancel
        if window:
            hwnd, why = (window, "") if isinstance(window, int) else self._hwnd(str(window))
            if not hwnd:
                return Done(False, why)
        snap, over = self._start(hwnd, limit, cancel, order, ask)
        ask.snap = snap
        end = max(snap.at + limit, self.clock()) + GRACE_S
        while not over.wait(0.01):
            if cancel is not None and cancel.is_set():
                return Done(False, STOPPED)
            now, rd = self.clock(), snap.reader
            if now >= end and not (rd is not None and now < rd.must + GRACE_S and
                                   now - rd.beat < STUCK_S):
                self._worker.leave()        # it hangs in a Windows call
                snap.failed = snap.failed or "time"
                if rd is not None:
                    rd.must = 0.0           # when it comes back: no further
                break
        rd = snap.reader
        snap.unsure = rd is not None and not (rd.sure and (snap.done or rd.ended))
        if snap.refused:
            return Done(False, str(snap.refused))
        if snap.front is None:
            return Done(False, "No window is in front, only the desktop.")
        if snap.reader is not None and snap.reader.card:
            why = snap.shut(("payment",))
            if why:
                return Done(False, str(why))
        slow = snap.unsure and snap.root is not None and snap.shut(("payment",))
        if isinstance(slow, Maybe):
            return Done(False, str(slow))
        if slow:
            return Done(False, "The page was too slow to check whether it is a private one, so I read "
                               "nothing. Try again in a moment.")
        if snap.root is not None:
            _shut_boxes(snap)
        if snap.root is None:
            return Done(False, "The window didn't answer in time, so I read nothing. Try again."
                        if snap.failed == "time" else
                        f"I couldn't read this window ({snap.failed or 'nothing in it'}).")
        return snap


    def _hwnd(self, wid: str) -> tuple[int, str]:
        """(window handle, "") of a w or t id of the world, or (0, why not)."""
        try:
            x = self.world.snapshot().get(wid.strip().lower())
        except Exception:
            x = None
        if x is None:
            return 0, f"There is no {_short(tidy(wid), 20)} any more."
        if getattr(x, "showing", True) is False:
            return 0, f"{wid} is a tab that isn't showing: switch to it first, then look."
        if getattr(x, "minimized", False):
            return 0, f"{wid} is minimized: bring it up first, then look."
        return int(x.hwnd), ""

    def _read(self, snap: Snap, hwnd, until: float, cancel, order) -> None:
        """On the worker: the window, whether it may be read, then the tree. The checks come
        before anything inside the page is touched."""
        front = self.screen.window(hwnd) if hwnd else self.screen.front()
        if front is None:
            return
        snap.front, snap.view = front, front.rect
        if hwnd:
            now = self.screen.front()
            snap.behind = now is not None and now.hwnd != front.hwnd

        def refused(kinds) -> bool:
            snap.kinds = tuple(dict.fromkeys((*snap.kinds, *kinds)))
            snap.refused = snap.shut(snap.kinds)
            return bool(snap.refused)
        if refused(("jarvis",) if front.mine else window_kinds(front.exe, front.title)):
            return
        top = self.screen.root(front.hwnd)
        if top is None:
            raise RuntimeError("no window")
        if refused(window_kinds(front.exe, front.title, str(top.get("name") or ""))):
            return
        from . import agent, livestate
        browser = front.exe in livestate.BROWSER_EXES or front.exe in agent.BROWSERS
        start, role, notices = top, "window", []
        if browser:
            doc, notices = self._page(front, top, until, cancel)
            if doc is not None:
                snap.url = _address(doc) or self.screen.address(front.hwnd)
                if refused(url_kinds(snap.url) if snap.url else _unseen(front.title)):
                    return
                self._wait_text(doc, until, cancel)
                start, role, snap.page = doc, "doc", True
                snap.view = tuple(doc.get("rect") or front.rect)
            elif notices or agent.BROWSER_SUFFIX.search(front.title):
                snap.url = self.screen.address(front.hwnd)
                if refused(url_kinds(snap.url) if snap.url else _unseen(front.title)):
                    return
                snap.failed = "the page gave no text yet"
                snap.page = snap.bare = True
        # An app's own document (Word, Notepad) comes in one call after its buttons.
        rd = Reader(self.clock, until if snap.page else until - 0.35 * (until - snap.at),
                    cancel, order, shut=snap.part, must=until + HOLD_S, max_nodes=MAX_NODES)
        snap.reader = rd
        node = Node(role, tidy(start.get("name")) if role == "window" else "", snap.view,
                    shut="sign-in" in snap.kinds)
        snap.root = node
        if start is top and notices:
            rd.view = snap.view             # no page yet: the notice, and not the browser's own bars
        else:
            rd.read(start, node, snap.view if snap.page else None)
        for raw in notices:
            self._notice(raw, node, rd)
        if front.exe == "excel.exe":
            snap.heads = self._headings(node, front.hwnd)
        if rd.docs:
            self._documents(snap, rd)
        if rd.unread:
            page = (front.hwnd, tuple(start.get("rid") or ()), snap.url) if snap.page else ()
            self._fields(rd, start, cancel, page)
        if browser and not snap.page:       # "somebank.com says ..." in a browser's own dialog
            for ln in snap.lines()[:8]:
                m = re.search(r"\b((?:[\w-]+\.)+[a-z]{2,})\b", ln.text, re.I)
                if m and refused(url_kinds(m.group(1))):
                    return
        rd.ended = True
        if snap.page and not snap.kind and shows_money(_texts_of(snap.root)) and refused(("bank",)):
            return                          # his money, on a site that nobody listed
        if self.clock() < until and snap.page:
            try:
                snap.selection = tidy(start.selection())[:20000]
            except Exception as e:
                log.debug("see: no selection (%s)", _oops(e))

    def _fields(self, rd: Reader, start, cancel, page: tuple = ()) -> None:
        """The page was too long or too slow to read to its end: one search by kind of control
        for card and password boxes and for pages inside it. No answer: it counts as private.
        What it found is good for a few looks at the same page: what is read is checked each
        time anyway, this is only about the rest."""
        now = self.clock()
        if not rd.must or (cancel is not None and cancel.is_set()):
            return
        old = self._boxes
        if old is not None and page and page[1] and old[0] == page and now - old[1] < FIELDS_KEEP_S:
            rd.fields(old[2])
            return
        rd.must, rd.beat = max(rd.must, now + FIELDS_S), now + FIELDS_S - STUCK_S      # wait for it
        try:
            found = self.screen.fields(start)
            if len(found) <= FIELDS_MAX:
                found = [{k: r.get(k) for k in ("role", "name", "aid", "password", *(
                    ("url",) if r.get("role") == "doc" else ()))} for r in found]
                rd.fields(found)
                self._boxes = (page, self.clock(), found)
        except Exception as e:
            log.info("see: the page could not be searched for card boxes (%s)", _oops(e))


    def _headings(self, root: Node, hwnd: int) -> dict:
        """A sheet in which he scrolled down: which of its columns stand under "Password" or "PIN" further up.
        Excel itself says it; "?" for every column when it can't, and then Hide shows no lone word of them."""
        rows, cols, stack = set(), set(), [root]
        while stack:
            n = stack.pop()
            stack.extend(n.kids)
            m = _CELL_NAME.match(n.name) if n.role == "cell" else None
            if m:
                col = m.group(1).rstrip("0123456789")
                cols.add(col)
                rows.add(int(m.group(1)[len(col):]))
        if not rows or len(rows) == max(rows):
            return {}                       # all rows from the first one on are there
        try:
            got = self.screen.headings(hwnd, sorted(cols), max(rows))
        except Exception as e:
            log.info("see: Excel didn't say its headings (%s)", _oops(e))
            got = None
        return dict.fromkeys(cols, "?") if got is None else got

    def _page(self, front: Front, top, until: float, cancel=None) -> tuple:
        """(the page showing in a browser window or None, the notices that lie over it). A window may hold several
        documents: a first-run notice, a side panel and a pop-up are web pages too. The page is the one that has
        the window's title, else one that fills much of the window. When none does, the browser may not have built it
        yet: Windows is asked to search for it, and again for a short time."""
        from . import agent, whichbrowser
        title = tidy(agent.BROWSER_SUFFIX.sub("", whichbrowser.bare(front.title)))
        docs = self._docs(top, until, cancel)
        page = _showing(docs, title, front.rect)
        search = getattr(self.screen, "documents", None)
        for pause in PAGE_WAITS if page is None and (docs or agent.BROWSER_SUFFIX.search(front.title)) else ():
            if self.clock() + pause >= until - 0.1 or cancel is not None and cancel.is_set():
                break
            if pause:
                self.screen.sleep(pause)
                docs = self._docs(top, until, cancel) or docs
                page = _showing(docs, title, front.rect)
            if page is None and search is not None:
                over = {_rid(d) for d, in_box in docs if in_box}
                page = _showing([(d, _rid(d) in over) for d in search(front.hwnd) if not d.get("off")], title, front.rect)
            if page is not None:
                log.info("see: the page came after %d ms", 1000 * sum(PAGE_WAITS[:PAGE_WAITS.index(pause) + 1]))
                break
        if page is None:
            page = _showing(docs, title, front.rect, last=True)
        if page is None:
            return None, [d for d, _ in docs][:NOTICES]
        r, me = page.get("rect") or front.rect, _rid(page)
        return page, [d for d, _ in docs if _rid(d) != me and _middle_in(d.get("rect"), r)][:NOTICES]

    def _notice(self, raw, root: Node, rd: Reader) -> None:
        """A web page of its own over the page: read as a dialog, unless its address is a private one."""
        try:
            n, _ = rd._node(raw, Node("doc", shut=root.shut))
        except Exception:
            return                          # it went away
        if n is None:
            return
        n.zone, n.clip = "dialog", tuple(raw.get("rect") or ()) or None
        root.kids.insert(0, n)
        rd.read(raw, n, rd.view)

    def _docs(self, top, until: float, cancel=None) -> list:
        """The documents that show in a window and aren't inside another one, each with whether it stands in a dialog.
        Nothing inside them is touched here: their address is judged first."""
        out, stack = [], [(top, 0, False)]
        while stack:
            raw, depth, over = stack.pop()
            if self.clock() >= until or (cancel is not None and cancel.is_set()):
                break
            for k in raw.kids(False):
                role = k.get("role")
                if role == "doc":
                    if _area(k) and not k.get("off"):
                        out.append((k, over))
                elif depth < 14 and role in ("pane", "group", "custom", "window") and \
                        not re.search(r"TabStrip|ToolbarView|BookmarkBar|Caption",
                                      str(k.get("cls") or "")):
                    stack.append((k, depth + 1, over or str(k.get("aria") or "").lower() in ("dialog", "alertdialog")))
        return out

    def _wait_text(self, doc, until: float, cancel) -> None:
        """The first look at a browser makes it build its text: a page that is still empty
        gets a moment."""
        end = min(until - 0.1, self.clock() + 0.45)
        first = getattr(doc, "first", None) or doc.kids      # never all of them: there may be thousands
        while not first() and self.clock() < end and not (
                cancel is not None and cancel.is_set()):
            self.screen.sleep(0.05)

    def _documents(self, snap: Snap, rd: Reader) -> None:
        """Word, Notepad and the like: the document's whole text in one call. A document that
        gives none is read piece by piece like the rest."""
        for raw, n in rd.docs[:3]:
            if raw.get("focused"):
                snap.focus = self._writing(snap, raw)
            try:
                n.value = raw.text(DOC_MAX)
                if n.value.strip():
                    snap.seen = snap.seen or tidy(raw.seen())[:60]
                    snap.selection = snap.selection or tidy(raw.selection())[:20000]
                    continue
            except Exception as e:
                log.debug("see: a document gave no text (%s)", _oops(e))
            n.value = ""
            docs, rd.docs = rd.docs, []
            rd.read(raw, n, rd.view)
            rd.docs = docs
        for raw, n in rd.docs[:3]:                       # the end of the writing shows that what was typed is in
            if raw.get("focused") and snap.focus is not None and not (snap.focus.secret or snap.focus.shut):
                snap.focus.value = snap.hide(n.value)[-60:]


    def _writing(self, snap: Snap, f) -> Node | None:
        """The box or document the cursor is in and can be written in, under a box's privacy rules."""
        if f is None or f.get("role") not in ("box", "choice", "doc") or f.get("readonly"):
            return None
        n = Node("box", tidy(f.get("name")), tuple(f.get("rect") or (0, 0, 0, 0)), shut=snap.root.shut)
        n.acts, n.rid = True, tuple(f.get("rid") or ())
        Reader(self.clock, 0)._box(f, n)
        if f.get("role") == "doc":
            n.value = ""
        return n

    # ---- look ----

    def _name(self, snap: Snap) -> str:
        from . import agent
        title = tidy(agent.BROWSER_SUFFIX.sub("", snap.front.title))
        return _short(snap.hide(title), 150)


    def picture_no(self, hwnd: int = 0, exe: str | None = None, title: str = "", url: str = "") -> str:
        """no_picture for a window as it is now, with the password boxes in it. hwnd 0: the one in
        front. exe None: only the window is known. No answer in time counts as private."""
        def look() -> str:
            f = self.screen.window(hwnd) if hwnd else self.screen.front()
            if f is None:
                return "The window is gone or can't be read, so no picture of it is sent."
            _ready()
            from . import agent, livestate, whichbrowser
            top = self.screen.root(f.hwnd)
            name = str(top.get("name") or "") if top is not None else ""
            docs = self._docs(top, self.clock() + 0.5) if top is not None else []
            doc = _showing(docs, tidy(agent.BROWSER_SUFFIX.sub("", whichbrowser.bare(f.title))), f.rect, last=True) \
                if f.exe in livestate.BROWSER_EXES or f.exe in agent.BROWSERS else max((d for d, _ in docs), key=_area, default=None)
            page = _address(doc) if doc is not None else ""          # what shows, also while he types an address
            for u in (page, *(_address(d) for d, _ in docs)):        # a panel or a notice beside it is in the picture too
                if u and url_kinds(u):
                    return no_picture(f.exe, f.title, u, name)
            at = url or page or self.screen.address(f.hwnd)
            why = no_picture(f.exe, f.title, at, name) or (no_picture(exe, title, at) if exe is not None else "")
            if why or top is None:
                return why or f"This window can't be read, so no picture of it is sent. {BY_HAND}"
            found = self.screen.fields(top)
            if len(found) > FIELDS_MAX or any(r.get("password") for r in found):
                return f"A password box may be in this window, so no picture of it is sent. {BY_HAND}"
            return next((no_picture(f.exe, f.title, u, name) for u in map(_address, found) if u and url_kinds(u)), "")
        got = self._on_worker(look)
        if got is None:
            return f"I couldn't check whether this window is private, so no picture of it is sent. {BY_HAND}"
        if got:
            return got
        snap, over = self._start(hwnd or None, LOOK_S, None)     # and what its text says
        if not over.wait(LOOK_S + FIELDS_S + GRACE_S):
            self._worker.leave()
        if snap.refused or snap.root is None:
            return snap.refused or f"This window can't be read, so no picture of it is sent. {BY_HAND}"
        return f"A code, a password or an account number is in this window, so no picture of it is sent. {BY_HAND}" \
            if self._secret(snap) else ""

    def _secret(self, snap: Snap) -> bool:
        """Is a secret in this window's text, now or at the last look at the same page? What was hidden in the
        text would stand in the picture."""
        if snap.keep is not None:
            return snap.keep
        page = (snap.front.hwnd, _bare(snap.url) or snap.front.title)
        now, before = snap.secret, page in self._secrets
        if now:
            self._secrets.add(page)
        elif snap.done and not snap.unsure:      # read to its end, and nothing: the next one may go
            self._secrets.discard(page)
        snap.keep = now or before
        return snap.keep

    def _on_worker(self, fn, limit: float = 1.5):
        out = []
        over = self._worker.start(lambda: out.append(fn()))
        if not over.wait(limit):
            self._worker.leave()
        return out[0] if out else None

    # ---- for the picker ----
    def scene(self, window=None, said="", limit: float = ELEMENTS_S) -> Scene:
        """What elements lists, as target.Items with the ids click takes: what is on screen first, in reading order.
        window: a window's handle, or its id in the world; none: the one in front. A private page gives `shut` and no
        items, whatever he said, and he is asked nothing; so does a window that can't be read. An href is only to
        compare (_place): the same for the same link, another for every other one, and no address to open.
        A tile whose picture and title are two links is one item: the title's name and id, the picture's place.
        Beside what elements has, things without a name get what the picture shows there, and where there is next to
        nothing to click, the words that only the picture shows are items too (both source "ocr"; the second kind has
        no control: see refind at the top of this file)."""
        ask = self._ask_of(said or None, None)
        snap = self._snap(window, limit, ask, order=("menu", "off", "ad"))
        front = ask.snap.front if ask.snap is not None else None
        hwnd = front.hwnd if front is not None else 0
        if isinstance(snap, Done) or snap.kind or snap.inbox:
            return Scene(hwnd, complete=False, shut=snap.text if isinstance(snap, Done) else PRIVATE_FRONT)
        blank: list[Node] = []
        nodes = _controls(Node("doc", kids=[snap.root, *snap.extra]), blank)
        nodes = _in_order([*nodes, *self._by_picture(snap, nodes, blank)], snap.view)[0]
        self.version += 1
        items = []
        for n in nodes:
            e = self._id(n, snap, place_of(n.rect, snap.view, n.off))
            # Where the tile is, for counting: its picture, a link to the same page. A click by id goes to the title.
            rect = n.tile if n.tile and (n.off or _middle_in(n.tile, snap.view)) else n.rect
            items.append(Item(e.id, e.name, e.role, rect, e.zone, e.row,
                              _place(e.href, snap), e.help,
                              not _on_screen(n, snap.view), e.enabled, e.source))
        rd = snap.reader
        return Scene(hwnd, snap.hide(_no_query(snap.url)), self._name(snap), snap.view, items,
                     snap.done and not snap.failed and rd.unread <= rd.more)

    def words(self, gray) -> list[dict]:
        """Windows' own text recognition: free, on this PC, nothing is kept."""
        from .netflix_flow import _ocr_helper
        return _ocr_helper().recognize(gray)

    def _gray(self, hwnd: int, rect) -> tuple | None:
        """(the window's own drawing of this part of the screen, in gray, the part that is in the window)"""
        from .netflix_flow import gray_of
        got = self.screen.pixels(hwnd)
        if not got:
            return None
        img, (x, y) = got
        l, t, r, b = _both(rect, (x, y, x + img.shape[1], y + img.shape[0]))
        return gray_of(img[t - y:b - y, l - x:r - x]), (l, t, r, b)

    def _by_picture(self, snap: Snap, nodes: list[Node], blank: list[Node]) -> list[Node]:
        """Gives what has no name the words that the picture shows in it, and returns those it gave one that weren't
        listed, with, where there is next to nothing to click, the words that only the picture shows (a canvas).
        It takes some tenths of a second, so only when needed, only that part, and only where a picture may be taken."""
        size = _size(snap.view)
        blank = [n for n in blank if _on_screen(n, snap.view) and _size(n.rect) < 0.6 * size]
        few = sum(_on_screen(n, snap.view) for n in nodes) < FEW
        f = snap.front
        if not (blank or few) or snap.strict or snap.failed or snap.reader.private or self._secret(snap) or \
                no_picture(f.exe, f.title, snap.url):
            return []
        try:
            from .labels import ocr_targets
            l, t, r, b = zip(*(n.rect for n in blank)) if not few else [[v] for v in snap.view]
            part = _both((min(l), min(t), max(r), max(b)), snap.view)
            got = self._on_worker(lambda: self._gray(f.hwnd, part))
            seen = ocr_targets(self.words(got[0]), got[1], gray=got[0]) if got else []
        except Exception as e:
            log.info("see: no words from the picture (%s)", _oops(e))
            return []
        known, stack = [], [snap.root, *snap.extra]
        while stack:
            n = stack.pop()
            if n.called and (n.acts or n.role in ("text", "heading")):
                known.append(n.rect)
            stack.extend(n.kids)
        seen = [t for t in seen if not any(_middle_in(t.rect, r) for r in known)]
        more = []
        for n in sorted(blank, key=lambda n: _size(n.rect)):         # the smallest around the words is meant
            mine = [t for t in seen if _middle_in(t.rect, n.rect)]
            if mine:
                n.words, n.source = _short(" ".join(t.name for t in mine), 110), "ocr"
                seen = [t for t in seen if t not in mine]
                more += [n] if n.role not in CLICKS else []
        return more + [Node("text", rect=t.rect, acts=True, words=t.name, source="ocr", look=t.crop) for t in seen if few]

    def _id(self, n: Node, snap: Snap, place: str) -> El:
        """The element's id: the same control keeps its id, and an id is never used twice."""
        hwnd = snap.front.hwnd
        row = snap.rows().of(n) if n.acts else ""
        key = (hwnd, n.rid, n.role) if n.rid else (hwnd, n.role, n.called, n.rect)
        with self._lock:
            eid = self._ids.get(key)
            if eid is None:
                eid = f"e{self._next}"
                self._next += 1
                self._ids[key] = eid
            old = self._els.get(eid)
            if not n.called and old is not None and old.source == "ocr" and old.rect == n.rect:
                n.words, n.source = old.name, "ocr"          # read off the picture before: a press is judged by it
            el = El(eid, n.role, snap.hide(n.called), n.rect, hwnd, n.rid, _bare(snap.url),
                    self.version, place, n.enabled, n.ticked, n.chosen, n.open,
                    snap.hide(tidy(n.value)), n.secret, n.off, n.zone, snap.hide(row), snap.kinds,
                    snap.hide(" / ".join(t for t in (n.help, n.also) if t)), (n.name, row), n.href, n.source, n.look, n.also)
            self._els[eid] = el
            self._els.move_to_end(eid)
            while len(self._els) > KEEP_ELEMENTS:
                old, _ = self._els.popitem(last=False)
                self._ids = {k: v for k, v in self._ids.items() if v != old}
            return el

    # ---- the menu of a right click ----


    # ---- for the hands ----
    def element(self, eid: str) -> El | None:
        return self._els.get(str(eid or "").strip().lower())

    def refind(self, eid: str, limit: float = 0.8) -> Found:
        """The control an id stands for, as it is now, on the calling thread; or why not. One far
        up or down a long page may take 3 s."""
        el = self.element(eid)
        if el is None:
            return Found(False, f"I know no {eid}: list the elements again.")
        front = self.screen.front()
        if el.popup and front is not None and front.hwnd == el.popup:
            front = self.screen.window(el.hwnd)      # the menu itself has the keyboard
        if front is None or front.hwnd != el.hwnd:
            return Found(False, "Another window is in front now, so I left it. "
                                "List the elements again.", el=el)
        self.screen.thread_start()
        if el.popup and el.popup not in self.screen.popups(el.hwnd):
            return Found(False, "That menu is closed. Right-click again to get it.", el=el)
        top = self.screen.root(el.hwnd)
        if top is None:
            return Found(False, "The window is gone.", el=el)
        now = set(window_kinds(front.exe, front.title, str(top.get("name") or "")))
        why = self._turned(now, el)
        if why:
            return Found(False, why, el=el)
        top = self.screen.root(el.popup) if el.popup else top
        if top is None:
            return Found(False, "That menu is closed. Right-click again to get it.", el=el)
        name, row = el.was
        x, y = (el.rect[0] + el.rect[2]) // 2, (el.rect[1] + el.rect[3]) // 2
        if not el.off:
            chain = self.screen.at(el.popup or el.hwnd, x, y)
            for box in chain:
                why = self._turned(url_kinds(_address(box)), el) if box.get("role") == "doc" else ""
                if why:
                    return Found(False, why, el=el)
            for i, raw in enumerate(chain):
                if self._is(raw, el) and (el.rid or tuple(raw.get("rect") or ()) == el.rect) \
                        and (not row or self._row_above(raw, chain[i + 1:], el, limit / 4)):
                    return Found(True, "", raw, tuple(raw.get("rect") or el.rect), False, el, _tip(raw, el))
            if el.look is not None:
                return self._drawn(el, chain)
        until = self.clock() + limit
        # He was shown this id, so its page may be looked through for it; nothing leaves here.
        rd = Reader(self.clock, until, shut=lambda kinds: closed([k for k in kinds if k in NEVER]))
        rd.find = (el.rid, el.role, name)
        rd.up = el.place == "above the screen"
        start, view, notices = top, None, []
        if el.url:
            doc, notices = self._page(front, top, until)
            if doc is None and not notices:
                return Found(False, "The page is gone. List the elements again.", el=el)
            url = doc is not None and _address(doc) or self.screen.address(el.hwnd)
            why = self._turned(url_kinds(url), el)
            if why:
                return Found(False, why, el=el)
            start = doc
            view = doc is not None and tuple(doc.get("rect") or ()) or tuple(front.rect)
            if doc is not None and el.off and el.rid and name:
                got = self._by_name(start, el, view, limit)
                if got is not None:
                    return got
            if el.off:
                rd.until = rd.must = self.clock() + max(limit, 3.0)
        rd.max_nodes = FAR_NODES
        tree, rd.view = Node("doc", rect=view or (0, 0, 0, 0)), view
        if start is not None:
            rd.read(start, tree, view)
        for raw in notices:
            self._notice(raw, tree, rd)
        rows = Rows(tree)
        same = [(r, n) for r, n in rd.hits if el.rid and n.rid == el.rid and n.role == el.role]
        if same and same[0][1].name != name:
            return Found(False, f"{eid} has changed (it says something else now), so I left "
                                "it. List the elements again.", el=el)
        if el.url and not same and _bare(url) != el.url:
            return Found(False, "It is another page now, so I left it. List the elements "
                                "again.", el=el)
        if same and row and rows.of(same[0][1]) != row:
            return Found(False, f"{eid} sits beside other words than before (the list moved on, "
                                "or its row changed), so I left it. List the elements again.",
                         el=el)
        if not same:
            same = [(r, n) for r, n in rd.hits if n.role == el.role and n.name == name and
                    name and abs(n.rect[0] - el.rect[0]) <= 60 and
                    abs(n.rect[1] - el.rect[1]) <= 60 and
                    (not row or rows.of(n) == row)]
            if not same and rd.unread:
                return Found(False, f"The page is too long or too slow to find {eid} again. Scroll "
                                    "nearer to it, then list the elements again.", el=el)
            if len(same) != 1:
                return Found(False, f"{eid} is not there any more. List the elements again.",
                             el=el)
        raw, n = same[0]
        # Found in the page, but not at its own middle: something else may lie over it.
        moved = n.rect != el.rect
        covered = not n.off and not (moved and self._at(raw, n, el))
        return Found(True, "", raw, n.rect, covered, el, _tip(raw, el))

    def _drawn(self, el: El, chain: list) -> Found:
        """What only the picture showed: is it the same page still, with the same thing drawn there?"""
        from .labels import same_picture
        try:
            now = self._gray(el.hwnd, el.rect)[0]
            urls = [_bare(_address(r)) for r in chain if r.get("role") == "doc"]
            if same_picture(el.look, now) and (not el.url or not chain or el.url in urls):
                return Found(True, "", None, el.rect, not chain, el, el.name)
        except Exception as e:
            log.debug("see: no picture of it (%s)", _oops(e))
        return Found(False, f"{el.id} is not there any more. List the elements again.", el=el)

    def _by_name(self, start, el: El, view, limit: float) -> Found | None:
        """A control up or down the page: one search for its name in the browser, where going
        through a page of thousands takes seconds. None: that doesn't settle it."""
        try:
            for raw in self.screen.named(start, el.was[0]):
                if tuple(raw.get("rid") or ()) != el.rid or not self._is(raw, el):
                    continue
                above = self.screen.above(raw, tuple(start.get("rid") or ()))
                for box in above:
                    why = self._turned(url_kinds(_address(box)), el) if box.get("role") == "doc" else ""
                    if why:
                        return Found(False, why, el=el)
                if el.was[1] and not self._row_above(raw, above[:8], el, limit):
                    return None
                n = Node(el.role, el.was[0], tuple(raw.get("rect") or el.rect), off=bool(raw.get("off")))
                covered = _on_screen(n, view) and not self._at(raw, n, el)
                return Found(True, "", raw, n.rect, covered, el, _tip(raw, el))
        except Exception as e:
            log.debug("see: no search by name (%s)", _oops(e))
        return None

    @staticmethod
    def _turned(kinds, el: El) -> str:
        """The page is of another kind than when he was shown the id."""
        never = closed([k for k in kinds if k in NEVER])
        return never or ("It is another page now, so I left it. List the elements again."
                         if set(kinds) - set(el.kinds) else "")

    def _row_above(self, raw, above: list, el: El, limit: float) -> bool:
        """Is the control still in its row? Reads only the small parts around it; False when
        that doesn't show it (then the whole page is read)."""
        rid, until = tuple(raw.get("rid") or ()), self.clock() + limit
        for box in above:
            rd = Reader(self.clock, until, max_nodes=300)
            rd.find = (el.rid, el.role, el.was[0])
            tree = rd.read(box, Node(box.get("role") or "custom"), (0, 0, 0, 0))
            mine = [n for r, n in rd.hits if (n.rid == rid if rid else n.rect == el.rect)]
            if rd.unread:
                return False
            if len(mine) == 1:
                row = Rows(tree).of(mine[0])
                if row:
                    return row == el.was[1]
        return False

    def _is(self, raw, el: El) -> bool:
        n, _ = Reader(self.clock, 0)._node(raw, Node("doc"))
        return n is not None and (n.role == el.role or (n.role, el.role) == ("doc", "box")) and n.name == el.was[0] and \
            (not el.rid or tuple(raw.get("rid") or ()) == el.rid)

    def _at(self, raw, n: Node, el: El) -> bool:
        x, y = (n.rect[0] + n.rect[2]) // 2, (n.rect[1] + n.rect[3]) // 2
        rid = tuple(raw.get("rid") or ())
        return any(self._is(r, el) or (rid and tuple(r.get("rid") or ()) == rid)
                   for r in self.screen.at(el.popup or el.hwnd, x, y))


def _bare(url: str) -> str:
    return re.sub(r"^https?://(?:www\.)?", "", (url or "").split("#")[0], flags=re.I).rstrip("/")


def _no_query(url: str) -> str:
    """An address as it may leave this module: what follows "?" and "#" may hold a key or a name."""
    from . import summarize
    return summarize._norm_url(url).split("#")[0].split("?")[0]


_SALT = secrets.token_bytes(16)             # new in every run, so nobody can look a mark up


def _place(href: str, snap: Snap) -> str:
    """Where a link goes, to compare: its address as it may leave this module, and a mark of the whole one where
    something was taken out of it."""
    if not href.lower().startswith("http"):
        return ""
    url = snap.hide(_no_query(href))
    return url if url == href else f"{url}#{hashlib.sha256(_SALT + href.encode('utf-8', 'replace')).hexdigest()[:8]}"


def _tip(raw, el: El) -> str:
    """The control's tooltip and help text now, and what else it was called by, for the rules that judge it."""
    return " / ".join(t for t in (_help(raw, ""), "" if el.was[0] else el.name, el.also) if t)


def _size(r) -> int:
    return max(0, r[2] - r[0]) * max(0, r[3] - r[1])


def _dedupe(nodes: list[Node], cards: dict) -> list[Node]:
    """A tile's picture and its title are links to one place: one thing, by the title. The same place elsewhere on the
    page is another tile. cards: the small part of the page a link stands in."""
    tiles: list[list[Node]] = []
    at: dict[str, list] = {}
    for n in nodes:
        to = _goes(n) if n.role == "link" else ""
        if to:
            near = [(min(gaps), i) for i, t in enumerate(at.setdefault(to, []))
                    if not any(_alike(o.rect, n.rect) for o in t) and (gaps := [
                        _gap(o.rect, n.rect)[0] for o in t if _one_tile(o, n, cards.get(id(o), 0) == cards.get(id(n)))])]
            if near:
                at[to][min(near)[1]].append(n)
                continue
        elif n.role == "link" and n.name and any(t[0].role == "link" and t[0].name == n.name and not _goes(t[0]) and
                                                 _one(t[0].rect, n.rect) for t in tiles[-3:]):
            continue
        tiles.append([n])
        if to:
            at[to].append(tiles[-1])
    return [t[0] if len(t) == 1 else _by_title(t) for t in tiles]


def _by_title(tile: list[Node]) -> Node:
    """The link to press: the title, or what shows of the tile when the title doesn't. It keeps every name, so the
    rules that judge a press hear all of them."""
    title = max(tile, key=lambda n: (_says_what(n.called), n.rect[2] - n.rect[0] >= 2 * (n.rect[3] - n.rect[1]),
                                     len(n.called)))
    n = max(tile, key=lambda n: (not n.off, n is title))
    n.words = title.called if n is not title else n.words
    n.also = " / ".join(dict.fromkeys(o.called for o in (title, *tile) if o.called and o.called != n.name))
    n.tile = max((o.rect for o in tile), key=_size)
    return n


# What a picture says of itself: how long the video is.
_LENGTH = re.compile(r"(?:[\d:.,\s]|hours?|minutes?|seconds?|and|now playing)*", re.I)


def _says_what(name: str) -> bool:
    return not _LENGTH.fullmatch(name)


def _gap(a, b) -> tuple[int, int]:
    """How far apart two places are, the wider way and the narrower one; below 0: they overlap that way."""
    x, y = max(a[0], b[0]) - min(a[2], b[2]), max(a[1], b[1]) - min(a[3], b[3])
    return max(x, y), min(x, y)


def _alike(a, b) -> bool:
    """Two pictures, or two titles: of one size, and apart."""
    return _gap(a, b)[0] >= 0 and all(abs(a[i + 2] - a[i] - b[i + 2] + b[i]) <= 8 for i in (0, 1))


def _one_tile(a: Node, b: Node, card: bool) -> bool:
    """Two links to one place: a picture and its title? Two lines of text ("Sign in", "Create account") are not."""
    far, lap = _gap(a.rect, b.rect)
    low, high = sorted((a.rect[3] - a.rect[1], b.rect[3] - b.rect[1]))
    if lap >= 0 or far > (max(40, high) if card else 40):
        return False
    x, y = a.called.lower(), b.called.lower()
    return high >= 1.5 * low or x in y or y in x or not (_says_what(x) and _says_what(y)) or \
        _middle_in(a.rect, b.rect) or _middle_in(b.rect, a.rect)


def _goes(n: Node) -> str:
    """Where a link goes; "": nowhere that an address tells ("#", a script)."""
    return "" if n.href.endswith("#") or n.href.lower().startswith("javascript:") else n.href


def _one(a, b) -> bool:
    """A picture and its title without an address, by one name: one over the other, and one must be a picture (much
    higher) or lie on the other: a list of "Edit", "Edit" is two."""
    wide, gap = min(a[2], b[2]) - max(a[0], b[0]), max(a[1], b[1]) - min(a[3], b[3])
    if 2 * wide <= min(a[2] - a[0], b[2] - b[0]) or gap > 40:
        return False
    high = sorted((a[3] - a[1], b[3] - b[1]))
    return gap < 0 or high[1] >= 1.5 * high[0]


def _controls(root: Node | None, blank: list | None = None) -> list[Node]:
    """What can be clicked, typed in, ticked or chosen, as it stands in the tree. A clickable box without a name is
    called by the words in it, unless something to click stands in it: then it is only what is around that.
    blank: gets those that have neither."""
    nodes: list[Node] = []
    cards: dict[int, int] = {}

    def walk(n: Node) -> tuple[str, bool]:
        """(the words in it, is there something to click in it?)"""
        said, some = [], False
        for k in list(n.kids):
            at, (words, inner) = len(nodes), walk(k)
            if k.acts and not (k.name or k.words or inner):
                if words and len(words) <= 110:
                    k.words = words
                elif blank is not None and not words:
                    blank.append(k)
            mine = k.acts and bool(k.name or k.words or k.role in CLICKS)
            if mine:
                nodes.insert(at, k)
            some = some or inner or mine
            if k.role != "link" and 2 <= len(nodes) - at <= 8:
                cards.update((id(o), id(k)) for o in nodes[at:])
            said.append(k.name if k.role in ("text", "heading") and k.name else words)
        return " ".join(t for t in said if t), some
    if root is not None:
        walk(root)
    out = _dedupe(nodes, cards)
    if blank:                               # a picture that has its title needs no words from the picture
        kept, was = {id(n) for n in out if not n.called}, {id(n) for n in nodes}
        blank[:] = [n for n in blank if id(n) in kept or id(n) not in was]
    return out


def _in_order(nodes: list[Node], view) -> tuple[list[Node], int, int, int]:
    """On screen, then below, then above, and how many of each."""
    here = _reading_order([n for n in nodes if _on_screen(n, view)])
    rest = [n for n in nodes if not _on_screen(n, view)]
    above = [n for n in rest if place_of(n.rect, view, n.off) == "above the screen"]
    below = [n for n in rest if place_of(n.rect, view, n.off) != "above the screen"]
    return here + below + above, len(here), len(below), len(above)


def _reading_order(nodes: list[Node]) -> list[Node]:
    """Top to bottom; what stands on one row, left to right."""
    def left(n):
        return (n.tile or n.rect)[0]

    def mid(n):                             # of its tile: one title may be longer than the next
        r = n.tile or n.rect
        return (r[1] + r[3]) / 2
    out, row = [], []
    for n in sorted(nodes, key=mid):
        if row and mid(n) - mid(row[0]) > 10:
            out += sorted(row, key=left)
            row = []
        row.append(n)
    return out + sorted(row, key=left)


PRIVATE_FRONT = "The page in front is a private one: read it when he asks about it."


# ---- the nearest control when none has the word ----


# ---- Windows -----------------------------------------------------------------------------------

ROLES = {50000: "button", 50002: "tick", 50003: "choice", 50004: "box", 50005: "link",
         50006: "image", 50007: "listitem", 50008: "list", 50009: "menu", 50010: "menubar",
         50011: "menuitem", 50012: "progress", 50013: "radio", 50014: "scrollbar",
         50015: "slider", 50016: "spin", 50017: "group", 50018: "group", 50019: "tab",
         50020: "text", 50021: "toolbar", 50022: "group", 50023: "tree", 50024: "treeitem",
         50025: "custom", 50026: "group", 50027: "thumb", 50028: "table", 50029: "cell",
         50030: "doc", 50031: "button", 50032: "window", 50033: "pane", 50034: "row",
         50035: "cell", 50036: "table", 50037: "titlebar", 50038: "separator"}
LANDMARKS = {80002: "main", 80003: "navigation"}
# What each key needs from UI Automation. "Not supported" comes back as a pattern's default,
# so a state is read only when its pattern is there.
PROPS = {"type": 30003, "name": 30005, "rect": 30001, "off": 30022, "aid": 30011,
         "cls": 30012, "help": 30013, "aria": 30101, "land": 30157, "level": 30173,
         "password": 30019, "value": 30045, "readonly": 30046, "has_toggle": 30041,
         "toggle": 30086, "selected": 30079, "selectable": 30036, "has_open": 30028,
         "open": 30070, "enabled": 30010, "focused": 30008, "invoke": 30031, "rid": 30000,
         "has_text": 30040, "about": 30159, "scrolls": 30034}
_FOUND_CHILDREN = 2                         # TreeScope_Children
_SELF_AND_CHILDREN = 3
_DESCENDANTS = 4
_SELF_AND_BELOW = 7                         # TreeScope_Subtree
_EDIT, _SPINNER, _DOCUMENT = 50004, 50016, 50030


class _UiaRaw:
    """One control read with a cached request: its properties and its children's came over in
    one call."""
    __slots__ = ("el", "uia", "ready")

    def __init__(self, el, uia, ready: bool = False):
        self.el, self.uia, self.ready = el, uia, ready     # ready: its children are cached

    def _p(self, key: str):
        try:
            return self.el.GetCachedPropertyValue(PROPS[key])
        except Exception:
            return None

    def get(self, key: str):
        if key == "role":
            return ROLES.get(self._p("type"), "custom")
        if key == "rect":
            r = self.el.CachedBoundingRectangle
            return int(r.left), int(r.top), int(r.right), int(r.bottom)
        if key == "land":
            return LANDMARKS.get(self._p("land"), "")
        if key == "level":
            v = self._p("level") or 0
            return v - 80050 if 80051 <= v <= 80059 else 0
        if key == "toggle":
            return self._p("toggle") == 1 if self._p("has_toggle") else None
        if key == "open":
            v = self._p("open") if self._p("has_open") else 3
            return {0: False, 1: True, 2: True}.get(v)
        if key == "url":
            return self._p("value") or ""
        if key == "value" and self._p("password"):
            return ""
        return self._p(key)

    def kids(self, deep: bool = True) -> list:
        """Its children; deep also fetches theirs in the same call, for the next step."""
        if self.ready:
            arr = self.el.GetCachedChildren()
        else:
            arr = self.el.FindAllBuildCache(_FOUND_CHILDREN, self.uia.view,
                                            self.uia.two if deep else self.uia.one)
        if not arr:
            return []
        ready = deep and not self.ready
        return [_UiaRaw(arr.GetElement(i), self.uia, ready) for i in range(arr.Length)]

    # One at a time, for a part of a page with thousands of them (_Strip).
    def first(self) -> _UiaRaw | None:
        el = self.uia.iu.ControlViewWalker.GetFirstChildElementBuildCache(self.el, self.uia.one)
        return _UiaRaw(el, self.uia) if el else None

    def beside(self, back: bool = False, deep: bool = False) -> _UiaRaw | None:
        """The control after it (back: before it); deep fetches that one's children along."""
        w = self.uia.iu.ControlViewWalker
        go = w.GetPreviousSiblingElementBuildCache if back else w.GetNextSiblingElementBuildCache
        el = go(self.el, self.uia.two if deep else self.uia.one)
        return _UiaRaw(el, self.uia, deep) if el else None

    def holds(self, points) -> _UiaRaw | None:
        """The child of this one that shows at the first of these points where one does."""
        from ctypes import wintypes
        me, w = tuple(self._p("rid") or ()), self.uia.iu.ControlViewWalker
        for x, y in points if me else ():
            el = self.uia.iu.ElementFromPointBuildCache(wintypes.POINT(int(x), int(y)), self.uia.one)
            kid = None
            for _ in range(40):
                if not el:
                    break
                raw = _UiaRaw(el, self.uia)
                if tuple(raw._p("rid") or ()) == me:
                    if kid is not None:
                        return kid
                    break                   # between two of its children
                kid, el = raw, w.GetParentElementBuildCache(el, self.uia.one)
        # Another window lies there, or only gaps: the first one that Windows says is showing.
        el = self.el.FindFirstBuildCache(_FOUND_CHILDREN, self.uia.shown, self.uia.one)
        return _UiaRaw(el, self.uia) if el else None

    def control(self):
        import uiautomation as auto
        return auto.Control.CreateControlFromElement(self.el)

    def _text_pattern(self):
        import uiautomation as auto
        return self.control().GetPattern(auto.PatternId.TextPattern)

    def text(self, n: int) -> str:
        if self._p("password"):
            return ""
        p = self._text_pattern()
        return (p.DocumentRange.GetText(n) or "") if p else ""

    def seen(self) -> str:
        p = self._text_pattern()
        r = p.GetVisibleRanges() if p else None
        return (r[0].GetText(200) or "") if r else ""

    def selection(self) -> str:
        if self._p("password"):
            return ""
        p = self._text_pattern()
        return " ".join(r.GetText(6000) or "" for r in (p.GetSelection() or [])) if p else ""


class _Uia(threading.local):
    """UI Automation's client and its cached requests, one set per thread."""
    made = False

    def make(self) -> None:
        if self.made:
            return
        import comtypes
        import comtypes.client
        try:
            comtypes.CoInitializeEx(0)      # many-threaded, as Microsoft asks of UIA clients
        except OSError:
            pass                            # this thread was set up before: that works too
        core = comtypes.client.GetModule("UIAutomationCore.dll")
        self.iu = comtypes.client.CreateObject("{ff48dba4-60ef-4201-aa87-54103eef594e}",
                                               interface=core.IUIAutomation)
        self.view = self.iu.ControlViewCondition
        self.one, self.two = self._request(1), self._request(_SELF_AND_CHILDREN)
        self.few = self._request(1, ("type", "name", "aid", "password"))
        is_ = self.iu.CreatePropertyCondition
        either = self.iu.CreateOrCondition
        self.shown = self.iu.CreateAndCondition(self.view, is_(PROPS["off"], False))
        self.boxes = either(either(is_(PROPS["type"], _EDIT), is_(PROPS["type"], _SPINNER)), either(
            is_(PROPS["type"], _DOCUMENT), is_(PROPS["password"], True)))
        self.made = True

    def _request(self, scope: int, keys=tuple(PROPS)):
        cr = self.iu.CreateCacheRequest()
        for pid in (PROPS[k] for k in keys):
            try:
                cr.AddProperty(pid)
            except Exception:               # an older Windows without headings
                log.debug("see: Windows has no property %d", pid)
        cr.TreeScope = scope
        cr.TreeFilter = self.view
        return cr


class Screen:
    """The real Windows side. Tests use a fake with the same methods. Reads only."""

    def __init__(self):
        self.uia = _Uia()

    def thread_start(self) -> None:
        self.uia.make()
        from . import eyes
        eyes._per_monitor_dpi()

    def sleep(self, s: float) -> None:
        time.sleep(s)

    def front(self) -> Front | None:
        import ctypes
        hwnd = int(ctypes.windll.user32.GetForegroundWindow() or 0)
        return self.window(hwnd) if hwnd else None

    def window(self, hwnd: int) -> Front | None:
        import ctypes
        import os

        from . import control, eyes, livestate
        u = ctypes.windll.user32
        if not u.IsWindow(hwnd):
            return None
        cls = ctypes.create_unicode_buffer(80)
        u.GetClassNameW(hwnd, cls, 80)
        if cls.value in livestate.SHELL_CLASSES:
            return None
        pid = ctypes.c_ulong()
        u.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
        return Front(int(hwnd), (control._exe(hwnd) or "").lower(), control._title(hwnd) or "",
                     pid.value == os.getpid(), tuple(eyes.window_rect(hwnd)))


    def root(self, hwnd: int) -> _UiaRaw | None:
        self.uia.make()
        el = self.uia.iu.ElementFromHandleBuildCache(hwnd, self.uia.one)
        return _UiaRaw(el, self.uia) if el else None

    def address(self, hwnd: int) -> str:
        """The address bar, for a page that doesn't say its address itself."""
        try:
            import uiautomation as auto

            from .browser import active_url
            return active_url(auto.ControlFromHandle(hwnd), wait=0) or ""
        except Exception:
            log.debug("see: no address bar", exc_info=True)
            return ""

    def popups(self, hwnd: int) -> list[int]:
        """The windows that show now and belong to this one or to its program, without itself: a menu
        is one of them, whatever its class. Tooltips and shadows are none."""
        import ctypes
        from ctypes import wintypes
        u, out = ctypes.windll.user32, []

        def pid_of(h) -> int:
            pid = ctypes.c_ulong()
            u.GetWindowThreadProcessId(wintypes.HWND(h), ctypes.byref(pid))
            return pid.value
        mine, cls, r = pid_of(hwnd), ctypes.create_unicode_buffer(80), wintypes.RECT()

        def each(h, _):
            if h and int(h) != hwnd and u.IsWindowVisible(h) and (
                    pid_of(h) == mine or int(u.GetAncestor(h, 3) or 0) == hwnd):     # GA_ROOTOWNER
                u.GetClassNameW(h, cls, 80)
                u.GetWindowRect(h, ctypes.byref(r))
                if cls.value not in ("tooltips_class32", "SysShadow") and r.right - r.left > 8 and r.bottom - r.top > 8:
                    out.append(int(h))
            return True
        u.EnumWindows(ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)(each), 0)
        return out

    def entries(self, hwnd: int, buttons: bool = False) -> list[_UiaRaw]:
        """The menu entries in a window, in one call; 200 at the most. buttons: also its buttons, as
        Windows 11 has cut, copy and delete as a row of them on top of a menu."""
        self.uia.make()
        top = self.root(hwnd)
        if top is None:
            return []
        iu = self.uia.iu
        want = iu.CreatePropertyCondition(PROPS["type"], 50011)
        if buttons:
            want = iu.CreateOrCondition(want, iu.CreatePropertyCondition(PROPS["type"], 50000))
        arr = top.el.FindAllBuildCache(_DESCENDANTS, want, self.uia.one)
        return [_UiaRaw(arr.GetElement(i), self.uia) for i in range(min(arr.Length if arr else 0, 200))]

    def fields(self, raw: _UiaRaw) -> list[_UiaRaw]:
        """Every text and password box and every document below this control. Windows does the
        search in the browser itself, in one call. What is in the boxes is not fetched."""
        arr = raw.el.FindAllBuildCache(_DESCENDANTS, self.uia.boxes, self.uia.few)
        n = arr.Length if arr else 0
        out = [_UiaRaw(arr.GetElement(i), self.uia) for i in range(min(n, FIELDS_MAX + 1))]
        for r in out:
            if r.get("role") == "doc":      # its address is judged
                r.el = r.el.BuildUpdatedCache(self.uia.one)
        return out

    def written(self, hwnd: int, empty: bool = False) -> list[str]:
        """The text in every box he can write in, and of a program's document (not of a web page), with what box it
        is. For comparing two moments only. A password is never fetched. empty: "" for every box with nothing in it."""
        self.uia.make()
        top = self.root(hwnd)
        if top is None:
            raise OSError("the window can't be read")
        arr = top.el.FindAllBuildCache(_DESCENDANTS, self.uia.boxes, self.uia.one)
        n, out = arr.Length if arr else 0, []
        if n > FIELDS_MAX:
            raise OSError("too many boxes")
        for r in (_UiaRaw(arr.GetElement(i), self.uia) for i in range(n)):
            value, page = str(r.get("value") or ""), r.get("role") == "doc"
            if r.get("password") or r.get("name") == "Address and search bar" or page and "://" in value or \
                    not page and value and r.get("readonly"):
                continue
            value = value or (r.text(100_000) if r.get("has_text") else "")
            if value.strip():
                out.append(f"{r.get('name') or ''}\n{value}")
            elif empty:
                out.append("")
        return out

    def headings(self, hwnd: int, cols: list[str], last: int) -> dict | None:
        from . import control_excel
        return control_excel.headings(hwnd, cols, last)

    def documents(self, hwnd: int) -> list[_UiaRaw]:
        """Every document of a window, found by Windows itself wherever it stands, and those of the windows inside it:
        a browser builds a page's tree only once somebody asks the inner window that draws it. 40 at the most."""
        import ctypes
        from ctypes import wintypes
        self.uia.make()
        u, r, inner = ctypes.windll.user32, wintypes.RECT(), []

        def each(h, _):
            u.GetWindowRect(wintypes.HWND(h), ctypes.byref(r))
            if u.IsWindowVisible(wintypes.HWND(h)) and r.right - r.left > 200 and r.bottom - r.top > 200:
                inner.append(int(h))
            return len(inner) < 6
        u.EnumChildWindows(wintypes.HWND(hwnd), ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)(each), 0)
        want, out = self.uia.iu.CreatePropertyCondition(PROPS["type"], _DOCUMENT), []
        for h in (hwnd, *inner):
            try:
                top = self.root(h)
                if top is None:
                    continue
                arr = top.el.FindAllBuildCache(_SELF_AND_BELOW, want, self.uia.one)
            except Exception:
                log.debug("see: a window inside this one gave no answer")
                continue
            out += [_UiaRaw(arr.GetElement(i), self.uia) for i in range(min(arr.Length if arr else 0, 40 - len(out)))]
        return out

    def named(self, raw: _UiaRaw, name: str) -> list[_UiaRaw]:
        """The controls below this one with exactly this name, in one call; 200 at the most."""
        want = self.uia.iu.CreatePropertyCondition(PROPS["name"], name)
        arr = raw.el.FindAllBuildCache(_DESCENDANTS, want, self.uia.one)
        return [_UiaRaw(arr.GetElement(i), self.uia) for i in range(min(arr.Length if arr else 0, 200))]


    def above(self, raw: _UiaRaw, top: tuple) -> list[_UiaRaw]:
        """What is around a control, from the inside out, to the one with the id `top`."""
        out, walker, el = [], self.uia.iu.ControlViewWalker, raw.el
        while len(out) < 40:
            el = walker.GetParentElementBuildCache(el, self.uia.one)
            if not el:
                break
            out.append(_UiaRaw(el, self.uia))
            if tuple(out[-1].get("rid") or ()) == top:
                break
        return out

    def focused(self, hwnd: int) -> _UiaRaw | None:
        """The control with the keyboard, when it belongs to this window's program."""
        import ctypes
        try:
            el = self.uia.iu.GetFocusedElementBuildCache(self.uia.one)
            pid = ctypes.c_ulong()
            ctypes.windll.user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
            return _UiaRaw(el, self.uia) if el and el.CurrentProcessId == pid.value else None
        except Exception:
            log.debug("see: no focused control", exc_info=True)
            return None

    def at(self, hwnd: int, x: int, y: int) -> list[_UiaRaw]:
        """The control under a point and up to 8 around it, in this window only."""
        import ctypes
        from ctypes import wintypes
        out = []
        try:
            u = ctypes.windll.user32
            u.WindowFromPoint.restype = wintypes.HWND
            over = u.WindowFromPoint(wintypes.POINT(x, y))
            if not over or int(u.GetAncestor(over, 2) or 0) != hwnd:       # GA_ROOT
                return []
            el = self.uia.iu.ElementFromPointBuildCache(wintypes.POINT(x, y), self.uia.one)
            walker = self.uia.iu.ControlViewWalker
            while el and len(out) < 9:
                out.append(_UiaRaw(el, self.uia))
                el = walker.GetParentElementBuildCache(el, self.uia.one)
        except Exception:
            log.debug("see: nothing under the point", exc_info=True)
        return out

    def pixels(self, hwnd: int):
        """(RGB picture, its left top corner): the window's own drawing, so nothing that lies
        over it is in it; the screen only when that came back empty."""
        from . import eyes
        rect = eyes.window_rect(hwnd)
        img = eyes.capture_window(hwnd, rect)
        if img is None or not int(img.max()) - int(img.min()) > 8:
            if self.front() is None or self.front().hwnd != hwnd:
                return None
            img = eyes.capture(rect)
        return img, (rect[0], rect[1])

    def picture(self, hwnd: int) -> bytes | None:
        from . import eyes
        got = self.pixels(hwnd)
        return eyes.png_bytes(eyes.downscale(got[0])[0]) if got else None
