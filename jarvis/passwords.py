"""Saved passwords (design note: "In control mode, it should ... type passwords for me").

He saves a password once, by typing it into a small window here; "type my password" then
types it into the password box in front. A saved password is never spoken, never sent to a
model, and never written to a log, the box, the clipboard or a file: it lives in Windows
Credential Manager (generic credentials "Jarvis/pw/<name>") and is read only right before
the keys are sent.

Whole requests only (`request`):
- type: "type my password", "enter my Netflix password", "... and sign in" (Enter only
  when he says so). Only into a real password box, only on the exact site (that host; only
  a leading "www." is ignored) or in the program the entry was saved for, checked again
  right before typing. Never a new / confirm / current password, code, PIN, card or bank
  box or page (agent.secret_box_ok, agent.classify), a web box that doesn't say password,
  a frame from another site, a site where anyone can put a page, a remote-desktop or chat
  program, nor from an unsure wake, Telegram or away mode.
- save: "save a password", "add a password for Netflix": the window.
- forget: "forget my Netflix password", after his "allowed, allowed".
- list: "which passwords are saved": names only.

Any other words about a password ("my password is X", "use X as the password") may hold
one, so they are taken out before anything else reads them (`guard`, from app.handle;
`private` keeps jarvis.early from asking Claude; `mask_live` for the box while he speaks).
Only a few plain questions that hold none (`_HARMLESS`) stay.
"""
from __future__ import annotations

import ctypes
import json
import logging
import re
from ctypes import wintypes
from dataclasses import dataclass

from . import typer
from .redact import DOTS

log = logging.getLogger("jarvis")

ACTIONS = frozenset({"password"})
DEFAULTS = {"enabled": True}
PREFIX = "Jarvis/pw/"
MAX_LEN = 256

HOW = "Say \"save a password\" to add one."
AT_PC = "Saved passwords only work when you ask at the PC, so I did nothing."
NOT_PW = "The cursor isn't in a password box. Click the password box first, then ask again."
NEVER_BOX = ("That box is for a new password, a code, a PIN or a card, and I never type a "
             "saved password there.")
NO_LABEL = "That box doesn't say it's for a password, so I didn't type yours."
OTHER_FRAME = ("I can't be sure that password box belongs to this site, so I didn't type "
               "your password.")
NO_PAGE = "I can't read which site this is, so I didn't type your password."
NOT_HTTPS = "This page isn't on a secure (https) connection, so I didn't type your password."
CHANGED = "The window, page or box changed, so I didn't type your password."
SPOKEN = ("I never take a password by voice, so I did nothing with that. Say \"type my "
          "password\" for a saved one, or \"save a password\" and type it in the window.")
SPOKEN_WORDS = f"my password is {DOTS}"          # what is left of words that held one


# ---- words -> request -------------------------------------------------------------------------

_NAME = r"[\w.&'’+-]+(?:\s+[\w.&'’+-]+){0,3}"
_PW = r"pass\s?word"
_KEY = (r"(?:(?:pass(?:key)?|m?pin|otp|cvv)(?:\s+(?:code|number))?|"
        r"(?:wi-?fi|secret|security|api|encryption)\s+key|(?:un)?lock\s+code)")
_DIGITS = r"(?=\S*\d|(?:zero|one|two|three|four|five|six|seven|eight|nine|oh)(?![a-z]))"
# What may follow "my pin is" without being a secret: a state, a place, a duration.
_ORDINARY = (r"(?:not|no|never|expir\w*|in|on|at|under|inside|wrong|incorrect|invalid|valid|"
             r"working|broken|blocked|locked|lost|ready|here|there|gone|missing|done|still|"
             r"already|now|about|due|late|old|good|bad|fine|too|very|just|only|really|also|"
             r"always|being|going|a|an|the|my|ho|kal|nahi|nhi|abhi|expire)(?![a-z\d])|"
             r"\d+\s*(?:day|week|month|year|hour|min|sec)")
_VALUE = rf"(?!{_ORDINARY})\S"
# "password" as the hearings write it: "pass word", "passwort", "pass world", "pasavard"
# (jarvis.hinglish), and "passcode" and the Hindi letters.
_GAP = r"[\s_\u2010-\u2015-]{0,2}"
_MISHEARD = re.compile(rf"(?<![a-z])(?:(?:p[ao]+s+a?|past(?![\s_-]*world)){_GAP}[wv][aeou]+r+l*[dt]|"
                       r"pa+s+(?:[wv][aeou]+l*[dt]|[aeou]+rl*d)(?![a-z]))", re.I)
_WORD = re.compile(rf"password|passwd|(?<![a-z])pwd|{_MISHEARD.pattern}|"
                   rf"(?<![a-z])pas+a?{_GAP}(?:code|kod|phrase)|"
                   # "my password is" heard short, and a code he says: "my / the ... pass|pin|
                   # otp|cvv is <value>", any value that isn't an ordinary state; a bare "pin /
                   # otp <digits>"; Hindi order "mera pin <value> hai".
                   rf"(?<![a-z])(?:my|the|mera|meri|mere)\s+(?:[a-z]+\s+){{0,2}}?{_KEY}"
                   rf"(?:\s+(?:is|hai)|['\u2019]s)\s+(?:(?:a\s+)?(?:secret|private)\s+(?:(?:number|code|word)\s+)?)?{_VALUE}|"
                   rf"(?<![a-z])(?:mera|meri|mere)\s+(?:[a-z]+\s+){{0,2}}?{_KEY}\s+(?:hai\s+)?"
                   rf"(?!hai\b){_VALUE}|"
                   rf"(?<![a-z])(?:my|the)\s+(?:[a-z]+\s+){{0,2}}?{_KEY}\s+was\s+(?=\S*\d)|"
                   rf"(?<![a-z])(?:pin|mpin|otp|cvv)(?:\s+(?:is|was|hai|code|number))?\s+{_DIGITS}|"
                   r"\u092a\u093e\u0938\u094d?[\s-]*(?:\u0935\S{0,4}\u0921|\u0915\u094b\u0921)", re.I)
_FOR = rf"(?:\s+(?:for|of)\s+(?:my\s+)?(?P<name2>{_NAME}))?"
_TYPE = re.compile(
    rf"(?:type|enter|put|fill|input)(?:\s+(?:in|out))?\s+(?:my|the)\s+(?:saved\s+)?"
    rf"(?:(?P<name>{_NAME}?)\s+)?{_PW}(?:\s+in)?{_FOR.replace('{0,3}', '{0,3}?')}"
    r"(?:\s+(?:(?:right\s+|in\s+|over\s+)?here|in\s+there|"
    r"(?:in|into)\s+(?:the|this|that)\s+(?:password\s+)?(?:box|field)))?"
    r"(?P<enter>\s+(?:and\s+then|and|then)\s+(?:(?:(?:press|hit|tap)\s+)?(?:the\s+)?"
    r"(?:enter|return)(?:\s+key)?|(?:sign|log)\s*(?:me\s+)?in|submit))?", re.I)
_SAVE = re.compile(rf"(?:save|add|store)\s+(?:a|my|another)\s+(?:new\s+)?"
                   rf"(?:(?P<name>{_NAME}?)\s+)?{_PW}"
                   rf"(?:\s+(?:for|to|of)\s+(?:my\s+)?(?P<name2>{_NAME}))?", re.I)
_FORGET = re.compile(rf"forget\s+(?:my\s+|the\s+)?(?:saved\s+)?(?:(?P<name>{_NAME}?)\s+)?"
                     rf"{_PW}{_FOR}", re.I)
_LIST = re.compile(rf"(?:which|what)\s+{_PW}s\s+(?:are\s+saved|(?:do|have)\s+(?:you|i)\s+"
                   rf"(?:have|know|saved)(?:\s+saved)?)|list\s+(?:all\s+)?(?:my\s+|the\s+)?"
                   rf"(?:saved\s+)?{_PW}s", re.I)
# Words that make it another kind of password (or another request): refused as before.
_NOT_NAMES = frozenset("""new old current other another different same temporary one time otp
pin mpin upi cvv code card debit credit bank banking atm reset change confirm and then or
password passwords passcode is in into on here""".split())


def _plain(text) -> str:
    t = " ".join(re.sub(r"[,;:!?\"\u201c\u201d]+", " ", typer._clean(text)).split())
    return _MISHEARD.sub("password", t.rstrip(" ."))


def request(text: str) -> dict | None:
    """The saved-password request these whole words are, else None. Pure and fast (no
    Windows calls, works before enable()): {"op": "type" | "save" | "forget" | "list",
    "name": the spoken name or "", "enter": bool}."""
    t = _plain(text)
    for op, rx in (("type", _TYPE), ("save", _SAVE), ("forget", _FORGET), ("list", _LIST)):
        m = rx.fullmatch(t)
        if m is None:
            continue
        g = m.groupdict()
        name = " ".join((g.get("name") or g.get("name2") or "").split())
        if name:
            from .agent import money_words
            if set(re.findall(r"\w+", name.lower())) & _NOT_NAMES or money_words(name):
                return None
        return {"op": op, "name": name, "enter": bool(g.get("enter"))}
    return None


# Questions and commands about passwords that hold none: the whole words only.
_HARMLESS = re.compile(
    r"(?:(?:i\s+)?forgot|i\s+(?:lost|(?:can|don)['\u2019]?t\s+remember)|i(?:\s+ha|['\u2019])ve\s+forgotten|"
    r"(?:how\s+(?:do|can|should)\s+i\s+|how\s+to\s+|where\s+(?:do|can)\s+i\s+|can\s+i\s+)?"
    r"(?:reset|change|find|see|view|recover)|show(?:\s+me)?|"
    r"what(?:['\u2019]?s|\s+is|\s+are)|where\s+(?:is|are))\s+(?:my|the)\s+(?:saved\s+)?"
    r"(?:[\w.]+\s+){0,3}?passwords?(?:\s+(?:on|for|in)\s+(?:[\w.]+\s*){1,3})?|"
    r"open\s+(?:the\s+|my\s+)?passwords?\s+(?:settings|manager|page)|open\s+1password|"
    # A search, a question or an "open" about passwords, ending at the password or at a topic
    # word ("password manager apps", "passwords folder"); no value can follow.
    r"(?:search(?:\s+for)?|open|show(?:\s+me)?|find|look\s*up|google|how|where|what|why|when)\s+"
    r"(?:[a-z'\u2019-]+\s+){0,5}?passwords?(?:\s+(?:manager|managers|apps?|strength|meter|"
    r"checker|generator|folders?|settings|page|policy|rules|requirements|tips|length|safety|"
    r"security|vault|extension|file|list|best\s+practices))*", re.I)
# What may still follow the words so far in a request (mask_live).
_MORE = ("", "x", "box", "the box", "here", "enter", "in", "saved", "are saved", "have",
         "you have")
# The words of the requests themselves: another hearing of one with only these (and the
# request's own) holds no password.
_REQUEST_WORDS = frozenset("""hey jarvis please type enter put fill input in out into my the a
another typed types typing entered enters saved password passwords over right here there this that box field and then press hit
tap return key sign log me submit save add store forget for of to which what are do have you i
know list all""".split())


# With control mode off only this narrow rule holds (as on main): "my / mera <0 to 2 words>
# password / passcode / pin / cvv is <value>". The fuller rules above are for control mode,
# which sets CONTROL_ON on start and clears it when it ends.
CONTROL_ON = False
# Control mode's own tool types a password only over https, on the usual port (the safety review
# of 22 Dec 2026). control_talk.SavedPassword sets it for its one call; nothing else does.
HTTPS_ONLY = False
_NARROW = re.compile(rf"(?<![a-z])(?:my|mera|meri|mere)\s+(?:[a-z]+\s+){{0,2}}?"
                     rf"(?:pass\s?word|passcode|pin|cvv)\s+(?:is|hai)\s+{_VALUE}", re.I)


def _found(t: str):
    return (_WORD if CONTROL_ON else _NARROW).search(t)


def spoken(text: str | None) -> bool:
    """May the words hold a password itself? Any words about one that aren't a request here
    or a plain question: when in doubt, yes (control mode); only the narrow rule when off."""
    t = str(text or "")
    if not CONTROL_ON:
        return bool(_NARROW.search(t)) and request(t) is None
    return bool(_WORD.search(t)) and request(t) is None and \
        _HARMLESS.fullmatch(_plain(t)) is None


def _same_request(text: str, other: str) -> bool:
    """Is `other` only a worse hearing of the request `text`, with nothing more in it?"""
    from .hinglish import has_hindi
    said, got = ([w.strip(".'") for w in _plain(h).lower().split()] for h in (text, other))
    if has_hindi(other):
        return len(got) <= len(said) and not re.search(r"\d", other)
    return set(got) <= _REQUEST_WORDS | set(said)


def mask_live(partial: str) -> str:
    """The words so far as the box may show them while he speaks: after "password" only
    dots, unless they are (the start of) a request here."""
    t = str(partial or "")
    m = _found(t)
    if m is None or any(request(f"{t} {more}") for more in _MORE):
        return t
    end = m.end() + re.match(r"(?:['\u2019]?s\b)?", t[m.end():], re.I).end()
    return f"{t[:end]} {DOTS}" if t[end:].strip(" .,?!") else t


def private(*hearings) -> bool:
    """Words about saved passwords, or holding one: never sent to Claude early."""
    return any(h and (request(h) or spoken(h)) for h in hearings)


def guard(text: str, meta: dict | None = None) -> tuple[str, dict | None]:
    """The command without a password said in it, in every hearing."""
    m = meta or {}
    others = [h for h in (m.get("alt"), m.get("hindi")) if spoken(h)]
    if others and request(text):
        others = [h for h in others if not _same_request(text, h)]
    if not others and not spoken(text):
        return text, meta
    m = dict(m, alt=SPOKEN_WORDS if m.get("alt") else m.get("alt"))
    m.pop("hindi", None)
    return SPOKEN_WORDS, m


def match(text: str, alt: str | None = None) -> tuple[str, dict] | None:
    if not _on:
        return None
    if DOTS in text and spoken(text.replace(DOTS, "x")):
        return "password", {"op": "spoken"}
    got = request(text)
    if got is None:
        return None
    if got["enter"] and alt and alt.strip():
        got["enter"] = bool((request(alt) or {}).get("enter"))    # both hearings must say it
    return "password", got


# ---- the store: Windows Credential Manager ----------------------------------------------------

@dataclass(frozen=True)
class Entry:
    """One saved password, without the password."""
    key: str
    name: str
    sites: tuple
    user: str = ""


class _CREDENTIAL(ctypes.Structure):
    _fields_ = [("Flags", wintypes.DWORD), ("Type", wintypes.DWORD),
                ("TargetName", wintypes.LPWSTR), ("Comment", wintypes.LPWSTR),
                ("LastWritten", wintypes.FILETIME), ("CredentialBlobSize", wintypes.DWORD),
                ("CredentialBlob", ctypes.c_void_p), ("Persist", wintypes.DWORD),
                ("AttributeCount", wintypes.DWORD), ("Attributes", ctypes.c_void_p),
                ("TargetAlias", wintypes.LPWSTR), ("UserName", wintypes.LPWSTR)]


GENERIC, LOCAL_MACHINE, NOT_FOUND = 1, 2, 1168
MAX_COMMENT = 255


class Vault:
    """The real store. Name and sites are in the comment, the password in the blob."""

    def __init__(self):
        a = self._a = ctypes.WinDLL("advapi32", use_last_error=True)
        pcred = ctypes.POINTER(_CREDENTIAL)
        a.CredWriteW.argtypes = [pcred, wintypes.DWORD]
        a.CredReadW.argtypes = [wintypes.LPCWSTR, wintypes.DWORD, wintypes.DWORD,
                                ctypes.POINTER(pcred)]
        a.CredEnumerateW.argtypes = [wintypes.LPCWSTR, wintypes.DWORD,
                                     ctypes.POINTER(wintypes.DWORD),
                                     ctypes.POINTER(ctypes.POINTER(pcred))]
        a.CredDeleteW.argtypes = [wintypes.LPCWSTR, wintypes.DWORD, wintypes.DWORD]
        for f in (a.CredWriteW, a.CredReadW, a.CredEnumerateW, a.CredDeleteW):
            f.restype = wintypes.BOOL
        a.CredFree.argtypes, a.CredFree.restype = [ctypes.c_void_p], None
        self._pcred = pcred

    def _ok(self, done) -> bool:
        """True, False when there is no such entry; anything else is an error."""
        if done:
            return True
        code = ctypes.get_last_error()
        if code == NOT_FOUND:
            return False
        raise OSError(f"Windows Credential Manager error {code}")

    def entries(self) -> list[Entry]:
        n, arr = wintypes.DWORD(), ctypes.POINTER(self._pcred)()
        if not self._ok(self._a.CredEnumerateW(PREFIX + "*", 0, ctypes.byref(n),
                                               ctypes.byref(arr))):
            return []
        out = []
        try:
            for i in range(n.value):
                c = arr[i].contents
                try:
                    about = json.loads(c.Comment or "")
                    out.append(Entry(c.TargetName[len(PREFIX):], str(about["name"]),
                                     tuple(about["sites"]), c.UserName or ""))
                except (ValueError, KeyError, TypeError):
                    log.warning("passwords: an entry I can't read was skipped")
        finally:
            self._a.CredFree(arr)
        return sorted(out, key=lambda e: e.key)

    def password(self, key: str) -> str | None:
        p = self._pcred()
        if not self._ok(self._a.CredReadW(PREFIX + key, GENERIC, 0, ctypes.byref(p))):
            return None
        try:
            c = p.contents
            return ctypes.string_at(c.CredentialBlob, c.CredentialBlobSize).decode("utf-16-le")
        finally:
            self._a.CredFree(p)

    def save(self, e: Entry, password: str) -> None:
        data = password.encode("utf-16-le")
        buf = ctypes.create_string_buffer(data, len(data))
        c = _CREDENTIAL(Type=GENERIC, TargetName=PREFIX + e.key, Comment=_comment(e),
                        CredentialBlobSize=len(data),
                        CredentialBlob=ctypes.cast(buf, ctypes.c_void_p),
                        Persist=LOCAL_MACHINE, UserName=e.user or None)
        self._ok(self._a.CredWriteW(ctypes.byref(c), 0))

    def forget(self, key: str) -> bool:
        return self._ok(self._a.CredDeleteW(PREFIX + key, GENERIC, 0))


def _comment(e: Entry) -> str:
    return json.dumps({"name": e.name, "sites": list(e.sites)}, ensure_ascii=False)


# ---- saving -----------------------------------------------------------------------------------

_HOST = re.compile(r"[\w-]+(?:\.[\w-]+)+")
_SUFFIX = re.compile(r"(?:co|com|net|org|gov|ac|edu|gen|firm|ind)\.[a-z]{2}")   # "co.in"


# Sites where anyone can put a page: being on the host says nothing about whose page it is.
SHARED_HOSTS = (
    "github.io", "gitlab.io", "netlify.app", "vercel.app", "pages.dev", "workers.dev", "r2.dev",
    "trycloudflare.com", "web.app", "firebaseapp.com", "appspot.com", "run.app",
    "cloudfunctions.net", "sites.google.com", "script.google.com", "googleusercontent.com",
    "translate.goog", "herokuapp.com", "onrender.com", "fly.dev", "railway.app", "surge.sh",
    "glitch.me", "repl.co", "replit.app", "replit.dev", "azurewebsites.net",
    "azurestaticapps.net", "windows.net", "amazonaws.com", "cloudfront.net", "ngrok.io",
    "ngrok.app", "ngrok-free.app", "loca.lt", "webflow.io", "wixsite.com", "weebly.com",
    "framer.app", "framer.website", "carrd.co", "notion.site", "neocities.org", "hf.space",
    "streamlit.app", "lovable.app")
# Programs that show another PC, or other people's messages.
_NEVER_EXE = re.compile(
    r"mstsc|msrdc|remot|\brdp|rdp\b|rdcman|anydesk|teamviewer|vnc|tvnviewer|rustdesk|parsec|"
    r"ultraviewer|splashtop|strwinclt|nxplayer|supremo|screenconnect|wfica|vmconnect|"
    r"vmware-view|moonlight|whatsapp|telegram|discord|slack|(?<!s)teams|messenger", re.I)


def _never(place: str) -> str | None:
    """Why no saved password is ever typed on this host / in this program, or None."""
    from . import agent
    if place.endswith(".exe"):
        bad = place in agent.CHAT_EXES or _NEVER_EXE.search(place)
        return f"I never type passwords into {place}." if bad else None
    if any(agent._on(place, d) for d in SHARED_HOSTS) or \
            re.search(r"(?:^|\.)blogspot\.[a-z.]+$", place):
        return f"I never type saved passwords on {place}, because anyone can put a page there."
    return None


def _site(said: str) -> str:
    """A site's host or a program's exe, as it is compared later. ValueError: why not."""
    from . import agent
    s = said.strip().lower()
    if s.endswith(".exe") and "/" not in s:
        if s in agent.BROWSERS:
            raise ValueError("For a website, type its address, like netflix.com.")
        if s in agent.BLOCKED_EXES or s in agent.HOST_EXES or s in agent.SETTINGS_EXES:
            raise ValueError(f"I never type passwords into {s}.")
        if _never(s):
            raise ValueError(_never(s))
        return s
    host = agent.page_host(s)
    if not _HOST.fullmatch(host) or _SUFFIX.fullmatch(host):
        raise ValueError("Type the site's address, like netflix.com, or the program's file "
                         "name, like steam.exe.")
    if agent.money_host(host) or any(agent._on(host, d) for d in agent.BLOCK_HOSTS):
        raise ValueError("I never type passwords for banks, payments or account pages.")
    if _never(host):
        raise ValueError(_never(host))
    return host


def save(name: str, sites: str, user: str, password: str) -> str | None:
    """Save what he typed in the window. None when saved, else what to fix."""
    from . import redact
    name = " ".join(name.split())
    if (request(f"type my {name} password") or {}).get("name") != name or not name:
        return "Give it a short name you can say, like Netflix."
    try:
        hosts = tuple(dict.fromkeys(_site(s) for s in re.split(r"[,\s]+", sites.strip())))
    except ValueError as e:
        return str(e)
    if not password or len(password) > MAX_LEN or redact.too_short(password) or \
            any(ord(ch) < 32 for ch in password):
        return "Type the password: 3 to 256 characters on one line."
    e = Entry(typer._key(name), name, hosts, user.strip())
    if len(_comment(e)) > MAX_COMMENT or len(e.user) > MAX_LEN:
        return "That's too many sites or too long a name for one password."
    try:
        _vault().save(e, password)
    except OSError as err:
        log.warning("passwords: couldn't save (%s)", err)
        return "Windows didn't let me save it. Try again."
    log.info("passwords: saved one")
    return None


_form = None              # the open window (the Tk thread only)


def open_form(root, name: str = "") -> None:
    """The window where he types a password once. Runs on the box's Tk thread."""
    global _form
    import tkinter as tk
    if _form is not None and _form.winfo_exists():
        _form.lift()
        _form.focus_force()
        return
    top = _form = tk.Toplevel(root)
    top.title("Jarvis: save a password")
    top.resizable(False, False)
    top.attributes("-topmost", True)
    fields = []
    for row, (label, value, show) in enumerate((
            ("Name you will say", name, ""), ("Site or app (netflix.com or steam.exe)", "", ""),
            ("User name (optional)", "", ""), ("Password", "", "\u2022"))):
        tk.Label(top, text=label, anchor="w").grid(row=row, column=0, sticky="w", padx=12, pady=6)
        box = tk.Entry(top, width=36, show=show)
        box.insert(0, value)
        box.grid(row=row, column=1, padx=12, pady=6)
        fields.append(box)
    note = tk.Label(top, text="Kept in Windows Credential Manager on this PC. Use the exact "
                    "address of the sign-in page (accounts.google.com, not google.com).",
                    anchor="w", justify="left", wraplength=480)
    note.grid(row=4, column=0, columnspan=2, sticky="w", padx=12, pady=6)

    def done(_event=None) -> None:
        why = save(*(f.get() for f in fields))
        if why:
            note.config(text=why, fg="#b00020")
            return
        fields[3].delete(0, "end")
        top.destroy()

    buttons = tk.Frame(top)
    buttons.grid(row=5, column=1, sticky="e", padx=12, pady=10)
    tk.Button(buttons, text="Cancel", width=10, command=top.destroy).pack(side="left", padx=6)
    tk.Button(buttons, text="Save", width=10, command=done).pack(side="left")
    top.bind("<Return>", done)
    top.bind("<Escape>", lambda _e: top.destroy())
    top.lift()
    top.focus_force()
    fields[1 if name else 0].focus_set()


# ---- typing -----------------------------------------------------------------------------------

# Added to agent.secret_box_ok's words, read with "newPassword" / "user_pin" split up.
_NOT_THIS_BOX = re.compile(
    r"\b(?:otp|code|captcha|verification|passcode|2fa|one time|two (?:factor|step)|"
    r"sign ?up|regist\w*)\b|\b\w*pin\d?\b|\b(?:new|old|curr|current|verify|re|second) ?"
    r"(?:pass|pwd)|(?:pass(?:word|wd)?|pwd) ?(?:2|again|new|old|check)\b|"
    r"\b(?:set|choose|pick|make|re ?enter|re ?type|csc|cvn|digits?|transaction|txn|profile|"
    r"upi|bhim|atm|debit|credit|wallet|pay|payments?|net ?banking|signature|"
    r"char(?:acter)?s?|minimum|at least|"
    r"security (?:number|key))\b", re.I)
# English only: the "new" and "confirm" words above are English too.
_SAYS_PASSWORD = re.compile(r"pass ?(?:word|phrase)|passwd|pwd", re.I)
_SETS_PAGE = re.compile(r"sign[-_]?up|regist|reset|forgot|recover|(?:change|new|create)[-_]?"
                        r"(?:pass|pwd|acc)|(?:^|/)join(?:/|$)", re.I)


# Path words of an ordinary login ("instagram.com/accounts/login", "auth.openai.com/log-in/
# password") that agent.classify blocks for the screen agent.
_LOGIN_WORDS = {"account", "accounts", "password"}


def _login_page(url: str) -> bool:
    """A sign-in page he may have his saved password typed on, though its path has a word
    that is blocked elsewhere. Never a payment, bank or password-change page."""
    from . import agent
    if agent.signin_secret_page(url):
        return True
    host, segs, _ = agent._host_path(url)
    if agent.money_host(host) or any(agent._on(host, d) for d in agent.BLOCK_HOSTS):
        return False
    blocking = {s for s in segs if s in agent.BLOCK_SEGMENTS}
    return bool(blocking) and blocking <= _LOGIN_WORDS | agent.SIGNIN_SECRET_SEGMENTS and \
        any(s in agent.SIGNIN_SEGMENTS or s in ("log-in", "sign_in", "log_in") for s in segs) \
        and not {"change", "edit", "update", "new", "set", "settings"} & set(segs)


def _sets_page(url: str) -> bool:
    """A page to make an account or a new password: by its path, its "#/signup" or its
    "?mode=register" (not the address to go back to after the login)."""
    from urllib.parse import parse_qsl
    from . import agent
    rest = re.sub(r"^[a-z][a-z0-9+.-]*://", "", url.strip(), flags=re.I)
    main, _, frag = rest.partition("#")
    query = main.partition("?")[2]
    said = [v for _, v in parse_qsl(query, keep_blank_values=True) if "/" not in v] + \
        [k for k, v in parse_qsl(query, keep_blank_values=True) if not v or v in ("1", "true")]
    return any(_SETS_PAGE.search(part) for part in
               ["/".join(agent._host_path(url)[1]), frag, *said])


def _login_box(f: dict) -> bool:
    """A password box for signing in: never a new / confirm / current password, a code, a
    PIN or a card."""
    from .agent import secret_box_ok
    label = " ".join(str(f.get(k) or "") for k in ("name", "help", "aid"))
    split = re.sub(r"[\W_]+", " ", re.sub(r"(?<=[a-z0-9])(?=[A-Z])", " ", label))
    return bool(f.get("password")) and secret_box_ok(dict(f, name=label)) and \
        secret_box_ok(dict(f, name=split)) and not _NOT_THIS_BOX.search(split)


def _host(url: str) -> str:
    """The page's host, "" for anything but a plain web address."""
    from .agent import page_host
    m = re.match(r"(?:https?://)?([^/?#\\]+)", url.strip(), re.I)
    return page_host(url) if m and "@" not in m.group(1) and \
        re.fullmatch(r"[^:]+(?::\d+)?", m.group(1)) else ""


def _secure(url: str, docs) -> bool:
    """https and its usual port, as the page itself says (the address bar leaves the scheme out)."""
    whole = re.compile(r"https://[^/?#\\:@]+(?::443)?(?:[/?#]|$)", re.I)
    pages = [u for _, u in docs or () if u]
    if re.match(r"[a-z]+://", url, re.I) or not pages:
        pages.append(url)
    return all(whole.match(u) for u in pages) and \
        re.match(r"(?:[a-z]+://)?[^/?#:]+(?::443)?(?:[/?#]|$)", url, re.I) is not None


def _own_frame(docs, host: str) -> bool:
    """Is the box in the page itself, or in a frame of the same host? docs: typer.documents.
    A browser marks the top of every page and frame "RootWebArea"; other documents without
    an address are parts of a page (<div role="document">)."""
    if not docs:
        return False
    roots = [url for aid, url in docs if aid == "RootWebArea"] or [url for _, url in docs]
    return all(_host(url) == host for _, url in docs if url) and \
        (bool(roots[0]) or len(roots) == 1)


def _fits(e: Entry, ctx) -> bool:
    from .agent import BROWSERS
    if ctx.exe in BROWSERS:
        host = _host(ctx.url)
        return bool(host) and host in e.sites
    return ctx.exe.endswith(".exe") and ctx.exe in e.sites


def _look(w):
    """(window and page, box) in front when a saved password may go there, else why not."""
    from . import agent
    ctx = typer._context(w)
    if isinstance(ctx, str):
        return ctx
    if ctx.page == "settings" or \
            (ctx.page == "blocked" and not _login_page(ctx.url)):
        return typer.Restricted(ctx.why or typer.SECRET_BOX)
    web = ctx.exe in agent.BROWSERS
    if web and not _host(ctx.url):
        return NO_PAGE
    if web and HTTPS_ONLY and not _secure(ctx.url, (w.focused() or {}).get("docs")):
        return NOT_HTTPS
    never = _never(_host(ctx.url) if web else ctx.exe)
    if never:
        return typer.Restricted(never)
    f = w.focused()
    if not f or not f.get("password") or not typer._focus_in(w, ctx, f):
        return NOT_PW
    if not _login_box(f) or _sets_page(ctx.url):
        return typer.Restricted(NEVER_BOX)
    if web and not _SAYS_PASSWORD.search(str(f.get("name") or "")):
        return typer.Restricted(NO_LABEL)
    if web and not _own_frame(f.get("docs"), _host(ctx.url)):
        return typer.Restricted(OTHER_FRAME)
    return ctx, f


def _named(name: str, entries: list[Entry]) -> list[Entry]:
    """The entries he may mean: the exact name, else the close ones ("net flicks")."""
    from difflib import SequenceMatcher
    key = typer._key(name)
    exact = [e for e in entries if e.key == key]
    flat = key.replace(" ", "")
    return exact or [e for e in entries if flat and SequenceMatcher(
        None, flat, e.key.replace(" ", "")).ratio() >= 0.75]


def _names(entries: list[Entry]) -> str:
    return " and ".join(filter(None, [", ".join(e.name for e in entries[:-1]),
                                      entries[-1].name]))


def _type(name: str, enter: bool):
    no = _not_now()
    if no:
        return no
    if _hooks is not None and _hooks.app._give_way("password"):
        return ""                                # control mode: he used the PC meanwhile
    with typer._com():
        w = typer._w()
        w.prepare()
        got = _look(w)
        if isinstance(got, str):
            return got
        ctx, f = got
        entries = _vault().entries()
        here = [e for e in entries if _fits(e, ctx)]
        place = _host(ctx.url) or ctx.exe
        if name:
            picks = _named(name, here)
            if not picks:
                other = _named(name, entries)
                if other:
                    return typer.Restricted(
                        f"Your {other[0].name} password is saved for "
                        f"{', '.join(other[0].sites)}, not for {place}, so I didn't type it.")
                return f"No password is saved as {name}. {HOW}"
        else:
            picks = here
        if not picks:
            return f"No password is saved for {place}. {HOW}"
        if len(picks) > 1:
            return _which(picks, enter)
        e = picks[0]
        value = _vault().password(e.key)
        if not value or any(ord(ch) < 32 for ch in value):
            return f"I couldn't read the saved {e.name} password. {HOW}"
        # Again, right before the keys: the same window, page and box.
        again = _look(w)
        if isinstance(again, str) or again[0].hwnd != ctx.hwnd or \
                _host(again[0].url) != _host(ctx.url) or not _fits(e, again[0]) or \
                not typer.same_box(again[1], f) or \
                not w.same_window(int(w.foreground() or 0), ctx.hwnd):
            return CHANGED
        if _hooks is not None and _hooks.cancelled():
            return ""
        from . import redact
        with redact.run():
            return typer._type_secret(w, again[0], again[1], value, enter)


def fits_here() -> list[Entry]:
    """The saved ones for the password box in front, by the same checks as _type; nothing is
    typed. None when the box or the page isn't right."""
    if _not_now():
        return []
    with typer._com():
        w = typer._w()
        w.prepare()
        got = _look(w)
        return [] if isinstance(got, str) else [e for e in _vault().entries() if _fits(e, got[0])]


def _which(picks: list[Entry], enter: bool):
    from .tools import Question

    def on_answer(text: str):
        from .answers import is_cancel
        if is_cancel(text):
            return "Okay, I didn't type it."
        got = _named(typer._clean(text), picks)
        return _type(got[0].name, enter) if len(got) == 1 else None
    return Question(f"Which password should I type? Saved here: {_names(picks)}.", on_answer)


# ---- the other requests -------------------------------------------------------------------------

def _save_window(name: str):
    no = _not_now()
    if no:
        return no
    _hooks.app.overlay.call(lambda root: open_form(root, name))
    return "Type it in the small window, then press Save."


def _forget(name: str):
    from .tools import Confirm
    no = _not_now()
    if no:
        return no
    if not name:
        return "Say which one, like \"forget my Netflix password\"."
    got = _named(name, _vault().entries())
    if not got:
        return f"No password is saved as {name}."
    if len(got) > 1:
        return f"Say the exact name: {_names(got)}."
    e = got[0]

    def remove():
        return f"I forgot your {e.name} password." if _vault().forget(e.key) else \
            f"No password is saved as {e.name}."
    return Confirm(f"Forget your saved {e.name} password?", remove)


def _list():
    no = _not_now()
    if no:
        return no
    got = _vault().entries()
    return f"Saved passwords: {_names(got)}." if got else f"No passwords are saved. {HOW}"


def plan(name: str, args: dict | None):
    from .tools import Plan
    if name not in ACTIONS:
        return None
    args = args or {}
    op, who = str(args.get("op") or ""), str(args.get("name") or "")
    enter = args.get("enter") is True
    what = f"{who} password" if who else "password"
    label, work = {
        "type": (f"Type your {what}" + ("  ·  Enter" if enter else ""),
                 lambda: _type(who, enter)),
        "save": (f"Save a {what}", lambda: _save_window(who)),
        "forget": (f"Forget your {what}", lambda: _forget(who)),
        "list": ("Saved passwords", _list),
    }.get(op, ("Password", lambda: typer.Restricted(SPOKEN)))

    def run():
        try:
            return work()
        except Exception as e:
            log.warning("passwords: %s failed (%s)", op, type(e).__name__)
            return "Something went wrong with the saved passwords. Try again."
    return Plan(label, run)


# ---- module contract ----------------------------------------------------------------------------

_on = False
_tools = _hooks = _store = None


def _vault():
    global _store
    if _store is None:
        _store = Vault()
    return _store


def _not_now() -> str | None:
    """Only at the PC, after a sure wake: never Telegram, never away mode. (Except what he
    types in his chat with `[telegram_link] unrestricted`, design note.)"""
    if _tools is not None and _hooks is not None and typer._free():
        return None
    if _tools is None or not _tools.screen_allowed or _tools.remote or \
            _hooks is None or _hooks.app.is_away():
        return AT_PC
    return None


def enable(cfg: dict | None = None, hooks=None, tools=None, store=None) -> None:
    """store: tests' fake."""
    global _on, _tools, _hooks, _store
    _on = bool((cfg or {}).get("enabled", True))
    _tools, _hooks, _store = tools, hooks, store


def disable() -> None:
    global _on, _tools, _hooks, _store
    _on, _tools, _hooks, _store = False, None, None, None


COMMANDS = [
    {"bucket": "pc", "action": "password",
     "say": ["type my password", "enter my Netflix password",
             "type my password and sign in"],
     "does": "Types a password you saved into the password box in front, only on the exact "
             "site or in the app you saved it for."},
    {"bucket": "pc", "action": "password",
     "say": ["save a password", "add a password for Netflix"],
     "does": "Opens a small window where you type the password once. It is kept in Windows "
             "Credential Manager."},
    {"bucket": "pc", "action": "password",
     "say": ["which passwords are saved", "forget my Netflix password"],
     "does": "Lists the saved names, or removes one.",
     "notes": ["some need 'allowed, allowed'"]},
]
