"""His own saved pieces of text (2026-12-25): "save this as my intro", "insert my intro", "what
snippets do I have", "forget my intro". Fixed phrases on the PC: no model, no cost.

- Save: the text he marked (jarvis.selected's own copy step, with all its refusals; his clipboard
  comes back), else what he has copied. The box says which of the two, and how it starts. What looks
  like a password, key, card or ID number is never saved, nor a copy that is marked private.
- Insert: at the cursor, with jarvis.typer's rules for the window and the box: never a password, code
  or card box, a bank or sign-in page. One short line is typed. Line breaks or a tab typed as keys
  would send a message or leave the box, and long text is slow, so those are pasted and his own copy
  is put back. Enter is never pressed.
- Forget, or saving under a used name: the old text is put aside in the same file (the last KEEP),
  and "undo" or "bring back my intro" returns it.

"Insert / forget / bring back my X" is taken only when X is a name he saved, or he says "snippet":
"insert my photo" and "forget my Netflix password" go on as before. The texts go into no log
(chats.BoxOnly). Stored in data/snippets.json."""
from __future__ import annotations

import json
import logging
import os
import re
import threading
from pathlib import Path

from .config import DATA_DIR

log = logging.getLogger("jarvis.snippets")

ACTIONS = frozenset({"snippet"})
DEFAULTS = {"enabled": True}
FILE = DATA_DIR / "snippets.json"
MAX_CHARS = 5000
TYPED_CHARS = 300            # longer is pasted (typer's own limit for keys)
KEEP = 50                    # texts put aside

OFF = "Snippets are off."
AT_PC = "That needs you at the PC, so I didn't do it."
NOTHING = "Nothing is marked or copied. Mark or copy the text first, then say it again."
NOT_MARKED = "I can't see any marked text here that I may copy. Copy it with Ctrl+C, then say it again."
NOT_COPIED = "You have no text copied. Copy it first, then say it again."
TOO_LONG = f"That's more than {MAX_CHARS} characters, so I didn't save it."
SECRET = "That looks like a password, key, card or ID number, so I didn't save it."
NOT_SAVED = "I couldn't write the snippets file, so nothing changed."
UNREADABLE = "I can't read the snippets file (data\\snippets.json), so I changed nothing."
CLICK = "Click where you want it first, then say it again."
SIGNIN = "That's a sign-in or settings page, so I didn't put it there."
FAILED = "I couldn't do that with your snippets."

COMMANDS = [
    {"bucket": "apps", "action": "snippet", "title": "Save a text to use again",
     "say": ["save this as my intro", "save what I copied as my address", "isko mera intro save karo"],
     "does": "Saves the text you marked, or else what you copied, under that name on this PC.",
     "notes": ["free, no AI", "never a password, key, card or ID number", "an old text of that name is put aside"]},
    {"bucket": "apps", "action": "snippet", "title": "Insert a saved text",
     "say": ["insert my intro", "paste my address here", "mera intro daal do"],
     "does": "Puts the saved text where the cursor is. It never presses Enter.",
     "notes": ["free, no AI", "never in password boxes or bank pages", "what you had copied comes back"]},
    {"bucket": "apps", "action": "snippet", "title": "Your saved texts",
     "say": ["what snippets do I have", "forget my intro", "bring back my intro"],
     "does": "Lists them by name. A forgotten one is only put aside: \"undo\" or \"bring back\" returns it.",
     "notes": ["free, no AI", "box only, never read aloud"]},
]

_on = False
_hooks = None
_tools = None
_lock = threading.Lock()
_names: tuple = (None, {}, [])       # (the file's time and size, saved, put aside)


def enable(cfg: dict | None = None, hooks=None, tools=None) -> None:
    global _on, _hooks, _tools
    _on, _hooks, _tools = bool((cfg or {}).get("enabled", True)), hooks, tools


def stop() -> None:
    global _on, _hooks, _tools
    _on, _hooks, _tools = False, None, None


# ---- the file ----------------------------------------------------------------------------

def _read() -> tuple[dict, list]:
    """({name: text}, [[name, text], ...] put aside, newest last). Raises when it can't be read:
    a save then would lose what is in it."""
    global _names
    p = Path(FILE)
    with _lock:
        try:
            st = p.stat()
        except FileNotFoundError:
            return {}, []
        stamp = (str(p), st.st_mtime_ns, st.st_size)
        if _names[0] != stamp:
            data = json.loads(p.read_text(encoding="utf-8"))
            saved = {str(k): str(v) for k, v in data["snippets"].items()}
            aside = [[str(n), str(t)] for n, t in data.get("aside", [])]
            _names = (stamp, saved, aside)
        return dict(_names[1]), [list(x) for x in _names[2]]


def _write(saved: dict, aside: list) -> bool:
    p = Path(FILE)
    try:
        p.parent.mkdir(parents=True, exist_ok=True)
        tmp = p.with_suffix(".tmp")
        tmp.write_text(json.dumps({"snippets": saved, "aside": aside[-KEEP:]}, indent=1, ensure_ascii=False),
                       encoding="utf-8")
        tmp.replace(p)
        return True
    except OSError as e:
        log.warning("snippets: couldn't save (%s)", type(e).__name__)
        return False


def _known() -> tuple[set, set]:
    """(the saved names, the names put aside); empty when the file can't be read."""
    try:
        saved, aside = _read()
    except Exception as e:
        log.warning("snippets: the file can't be read (%s)", type(e).__name__)
        return set(), set()
    return set(saved), {n for n, _ in aside}


# ---- the words ---------------------------------------------------------------------------

_POL = r"(?:(?:and|so|okay|ok|hey|jarvis|please|also|just|now|can you|could you|would you|will you) )*"
_TAIL = r"(?: (?:please|for me|now|jarvis))*"
_N = r"(?P<name>[\w'-]+(?: [\w'-]+){0,3}?)"
_PICKED = r"(?:selected|marked|highlighted)"
_MARK = rf"(?:the|this|my) {_PICKED} text|(?:what|the text) (?:i|i've|i have) (?:just )?{_PICKED}|(?:the|my) selection"
_COPY = (r"(?:the|this|my) copied text|(?:what|the text) (?:i|i've|i have) (?:just )?copied|"
         r"(?:the|my) clipboard|what(?:'s| is) (?:on|in) (?:the|my) clipboard")
_KAR = r"(?:karo|kar do|kardo|kar lo|karlo|kar dena)"
_RX = [(do, re.compile(rf"{_POL}(?:{p}){_TAIL}")) for do, p in (
    ("list", r"(?:what|which) snippets (?:do i have|have i(?: got| saved)?|i have|are (?:there|saved))|"
             r"(?:show|list|tell)(?: me)? (?:all )?(?:of )?my snippets|(?:mere|meri) (?:kaun ?se|kitne) snippets hai(?:n)?"),
    ("save", rf"(?:save|store) (?:this(?: text)?|(?P<mark>{_MARK})|(?P<copy>{_COPY})) as "
             rf"(?:my {_N}(?P<s> snippet)?|(?P<s2>a |the |my )?snippet (?:called |named )?(?P<name2>[\w'-]+(?: [\w'-]+){{0,3}}?))"),
    ("save", rf"(?:isko|ise|isse|ye|yeh) (?:mera|meri|mere) {_N}(?P<s> snippet)? (?:ke naam se )?save {_KAR}"),
    ("insert", rf"(?:insert|paste|put|type|add) (?:in )?(?:(?:my|the) {_N}(?P<s> snippet)?|(?P<s2>(?:my |the )?snippet) "
               rf"(?P<name2>[\w'-]+(?: [\w'-]+){{0,3}}?))(?: (?:right )?(?:in )?here)?"),
    ("insert", rf"(?:yahan |yaha )?(?:mera|meri|mere) {_N}(?P<s> snippet)? (?:yahan |yaha )?"
               rf"(?:(?:daa?l|likh)(?: ?do| ?de| ?dena|o)|(?:paste|type|insert) {_KAR})"),
    ("forget", rf"(?:forget|remove) (?:my|the) {_N}(?P<s> snippet)?|(?:mera|meri|mere) {_N.replace('name', 'name2')}"
               r"(?P<s2> snippet)? (?:bhool jao|hata do|hatao)"),
    ("restore", rf"(?:bring back|restore) (?:my|the) {_N}(?P<s> snippet)?|"
                rf"bring (?:my|the) {_N.replace('name', 'name2')}(?P<s2> snippet)? back"),
)]
# Words that no name of a text holds: the sentence says more than this module does.
_MORE = frozenset("""and then or to in on into for from with as it this that these those here there now all
snippet snippets called named""".split())
# "Save this as my wallpaper": another request, unless he says "snippet".
_NOT_TEXT = frozenset("""wallpaper background picture photo image pic dp avatar screensaver ringtone playlist song video
movie default favourite favorite home homepage page tab bookmark rule routine reminder alarm timer task todo event note
contact file folder document pdf draft template location screen theme profile screenshot
resume cv assignment version""".split())


_DIGIT = {w: str(n) for n, w in enumerate("one two three four five six seven eight nine ten".split(), 1)}


def _one(text: str) -> dict | None:
    from .commands import normalize
    t = normalize((text or "").replace("’", "'"))
    for do, rx in _RX:
        m = rx.fullmatch(t)
        if not m:
            continue
        if do == "list":
            return {"do": "list"}
        g = m.groupdict()
        name = g.get("name") or g.get("name2") or ""
        said = bool(g.get("s") or g.get("s2") or g.get("name2") and do in ("save", "insert"))   # he says "snippet"
        words = set(name.split())
        if words & _MORE:
            return None
        if do == "save":
            if not said and words & _NOT_TEXT:
                return None
            return {"do": do, "name": name, "from": "marked" if g.get("mark") else "copied" if g.get("copy") else ""}
        saved, aside = _known()
        have = aside if do == "restore" else saved
        if name in have or said or do != "restore" and name in aside:
            return {"do": do, "name": name}
        return None
    return None


def _numbers(text: str) -> list[str]:
    from .commands import normalize
    return [_DIGIT.get(x, x) for x in re.findall(r"\d+|\b(?:" + "|".join(_DIGIT) + r")\b", normalize(text))]


def match(text: str, alt: str | None = None):
    """Whole requests only (a design rule)."""
    if not _on:
        return None
    got = _one(text)
    if alt and alt.strip() and (got or _one(alt)) and _numbers(text) != _numbers(alt):
        return False                         # "address 1" / "address 2": neither, saved or not
    if got is None:
        return None
    if alt and alt.strip():
        other = _one(alt)
        if other is None:
            return None                      # extras takes it when the two sound alike
        if other["do"] != got["do"] or got["do"] != "save" and other != got:
            return False                     # two different texts: neither
    return "snippet", got


# ---- what is never saved -----------------------------------------------------------------

_ID = re.compile(
    r"(?<![\d+])(?:[2-9]\d{3}([ -])\d{4}\1\d{4}|(?!91)[2-9]\d{11})(?!\d)|"             # Aadhaar; not +91 and a phone
    r"\b[A-Z]\d{7}\b|\b\d{3}-\d{2}-\d{4}\b|\b[A-Z]{2}\d{2}[ ]?(?:[A-Z0-9]{4}[ ]?){3,7}[A-Z0-9]{0,3}\b")
_KEYS = re.compile(r"-----BEGIN [A-Z ]*KEY|\b(?:sk|pk|rk|ghp|gho|ghs|github_pat|xox[abposr]|AKIA|AIza|glpat|hf)[-_]?\w{12,}")
_LONG = re.compile(r"(?=\S*\d)(?=\S*[A-Za-z])[\w+/=-]{20,}")
_PHONE = re.compile(r"\+\d[\d ()-]{8,16}|[6-9]\d{4} ?\d{5}")

# A name that says what is in it ("netflix login"): refused, whatever the text looks like.
_SECRET_NAME = re.compile(r"\b(?:log[- ]?ins?|sign[- ]?ins?|pass[- ]?(?:words?|codes?|phrases?|keys?)|pwds?|pins?|keys?|"
                          r"otps?|cvvs?|cards?|credentials?|secrets?|tokens?)\b", re.I)
_LABEL = re.compile(r"\b(?:pass|passwd|pwd|pw|pin|otp|cvv)\s*[:=]\s*\S", re.I)
_SITE = re.compile(r"(?:[\w-]+\.)+[A-Za-z]{2,}(?:/\S*)?")
# Opening hours and slots, "10:30am-6pm" / "9:30-18:00": the checks below read them as "name:password".
_CLOCK = r"(?:[01]?\d|2[0-3])[:.][0-5]\d"
_AMPM = r"(?:1[0-2]|0?[1-9])(?:[:.][0-5]\d)? ?[ap]\.?m\.?"
_DASH = r" ?[-\u2013\u2014] ?"
_HOURS = re.compile(rf"(?<![^\s(\[])(?:(?:{_AMPM}|{_CLOCK}|1[0-2]|0?[1-9]){_DASH}{_AMPM}|{_CLOCK}{_DASH}{_CLOCK})"
                    r"(?=[.,;:!?]*(?:[\s)\]]|$))", re.I)


def _password_shape(word: str) -> bool:
    """One word among others: letters and digits around a sign ("Kx9!mQ2z", "asha@123"), or mixed
    through each other ("Kx9mQ2z"). Not "COVID-19", "10:30am", "UTC+5:30", "Windows11", an email or a link."""
    from . import apphooks
    w = word.strip(apphooks._EDGE + "@#$\u20b9\u20ac\u00a3~*_")
    if len(w) < 6 or apphooks._EMAILISH.search(w) or _SITE.fullmatch(w):
        return False
    if re.search(r"[^\W\d_]", w) and re.search(r"\d", w) and re.search(r"[^\w\s.,:/+'\u2019\u2013\u2014-]", w):
        return True
    for part in re.split(r"[\W_]+", w):
        turns = len(re.findall(r"\d+|[^\W\d_]+", part)) - 1
        both = re.search(r"[a-z]", part) and re.search(r"[A-Z]", part)
        if len(part) >= 4 and turns >= (2 if both else 3 if part.islower() else 4):
            return True
    return False


def _login_pair(t: str) -> bool:
    """A name and a password without a label: "asha hunter2", or a word with a digit alone on its
    line. A postcode on its own line of an address (three lines or more) is none."""
    from . import apphooks
    lines = [x.strip() for x in t.splitlines() if x.strip()]
    alone = [x for x in lines if len(x.split()) == 1] if len(lines) > 1 else t.split() if len(t.split()) <= 3 else []
    return any(re.search(r"\d", x) and len(x) >= (4 if len(lines) == 2 else 6) and not _PHONE.fullmatch(x)
               and not _SITE.fullmatch(x) and apphooks.secret_tokens(x)
               and (re.search(r"[^\W\d_]", x) or len(lines) == 2) for x in alone)


def looks_secret(text: str) -> bool:
    from . import agent, apphooks, selected, titlemask
    t = text.strip()
    if not (apphooks.names_secret(t) or _LABEL.search(t)):
        t = _HOURS.sub("then", t)                    # a plain word, so what stands round it is still read
    if titlemask.mask(t) != t or selected._IDS.search(t) or agent.CARD_DIGITS.search(t) or _ID.search(t) or \
            _KEYS.search(t) or any(_LONG.fullmatch(x.strip(".,;:()\"'")) for x in t.split()) or \
            _LABEL.search(t) or any(map(_password_shape, t.split())) or _login_pair(t):
        return True
    # One word alone with a digit, a sign or odd capitals is a password sooner than a text.
    return len(t.split()) == 1 and not _PHONE.fullmatch(t) and bool(apphooks.secret_tokens(t))


# ---- save --------------------------------------------------------------------------------

def _marked(w) -> tuple[str, str]:
    """(the marked text, "") by jarvis.selected's own steps, or ("", why there is none)."""
    from . import selected as s
    if w.gaming():
        return "", s.GAME
    hwnd = w.foreground()
    if not hwnd or w.is_shell(hwnd):
        return "", s.NO_WINDOW
    i, f = w.info(hwnd), w.focused()
    if i["pid"] == os.getpid():
        return "", s.NO_WINDOW
    why = s._why_not(i, f)
    if why:
        return "", why
    clip = s._Clip(w)
    if not f.get("hwnd") or not w.same_window(f["hwnd"], hwnd) or not clip.keep():
        return "", NOT_MARKED
    out = "", NOT_MARKED
    try:
        out = s._copy(clip, hwnd, i, f)[0].strip(), ""
    except s._Stop as e:
        out = "", str(e)
    except RuntimeError:
        out = "", s.NO_KEYS
    finally:
        if not clip.back():
            out = "", s.NO_CLIPBOARD
    return out


def _save(name: str, source: str) -> str:
    from . import apphooks, selected, showclaude
    if _SECRET_NAME.search(name) or apphooks.names_secret(f"my {name}"):
        return SECRET
    if _tools is not None and getattr(_tools, "screen_allowed", True) is False:
        return AT_PC
    try:
        saved, aside = _read()
    except Exception:
        return UNREADABLE
    text, where = "", "marked"
    with showclaude._com():
        w = selected.WORLD
        w.prepare()
        if source != "copied":
            text, why = _marked(w)
            if not text and source == "marked":
                return why or NOT_MARKED
        if not text:
            where = "copied"
            text = w.clip_text().strip() if w.clip_kind() == "text" else ""
    if not text:
        return NOT_COPIED if source else NOTHING
    if len(text) > MAX_CHARS:
        return TOO_LONG
    if looks_secret(text):
        return SECRET
    if _cancelled():
        return ""
    text = text.replace("\r\n", "\n").replace("\r", "\n")
    old = saved.get(name)
    if old is not None and old != text:
        aside.append([name, old])
    if not _write({**saved, name: text}, aside):
        return NOT_SAVED
    _undo(name, text, old)
    log.info("snippets: saved one (%s, %d characters)", where, len(text))
    words = text.split()
    start = " ".join(words[:12])
    did = f"Saved as \"{name}\", from what you {where}" + \
        (". The old text is put aside" if old is not None and old != text else "")
    return _box(f"{did}. {'It starts' if len(words) > 12 else 'It says'}: \"{start}\"", did + ".")


def _box(box: str, plain: str) -> str:
    from .chats import BoxOnly
    return BoxOnly(box, plain)               # his text for the box alone, never the log


def _cancelled() -> bool:
    try:
        return bool(_hooks is not None and _hooks.cancelled())
    except Exception:
        return False


# ---- forget, bring back, undo ------------------------------------------------------------

def _undo(name: str, now: str | None, before: str | None) -> None:
    """ "undo" (jarvis.stage) puts this name back to `before`; None: it was not there."""
    from . import stage

    def back() -> str:
        saved, aside = _read()
        if before is None:
            aside.append([name, saved.pop(name)])
        else:
            if name in saved:
                aside.append([name, saved[name]])
            elif [name, before] in aside:
                aside.reverse()
                aside.remove([name, before])
                aside.reverse()
            saved[name] = before
        if not _write(saved, aside):
            return NOT_SAVED
        return f"Your {name} is back." if before is not None else f"Your {name} is no longer saved."
    stage.note("snippet", f"{name} snippet", lambda: _read()[0].get(name) == now, back)


def _forget(name: str) -> str:
    try:
        saved, aside = _read()
    except Exception:
        return UNREADABLE
    if name not in saved:
        return _none(name, saved, aside)
    text = saved.pop(name)
    if not _write(saved, aside + [[name, text]]):
        return NOT_SAVED
    _undo(name, None, text)
    return f"Put your {name} aside. Say \"undo\" or \"bring back my {name}\" to have it again."


def _restore(name: str) -> str:
    try:
        saved, aside = _read()
    except Exception:
        return UNREADABLE
    at = next((k for k in range(len(aside) - 1, -1, -1) if aside[k][0] == name), None)
    if at is None:
        return f"I have no old {name} to bring back."
    text, old = aside.pop(at)[1], saved.get(name)
    if old is not None:
        aside.append([name, old])
    if not _write({**saved, name: text}, aside):
        return NOT_SAVED
    _undo(name, text, old)
    return f"Your {name} is back."


def _none(name: str, saved: dict, aside: list) -> str:
    if any(n == name for n, _ in aside):
        return f"Your {name} is put aside. Say \"bring back my {name}\" first."
    return f"I have no snippet called {name}. " + _have(saved)


def _have(saved: dict) -> str:
    if not saved:
        return "None is saved yet. Mark or copy a text and say \"save this as my intro\"."
    return f"You have {len(saved)}: {', '.join(sorted(saved))}."


def _list() -> str:
    try:
        return _have(_read()[0])
    except Exception:
        return UNREADABLE


# ---- insert ------------------------------------------------------------------------------

def _insert(name: str) -> str:
    from . import showclaude, stage
    try:
        saved, aside = _read()
    except Exception:
        return UNREADABLE
    if name not in saved:
        return _none(name, saved, aside)
    stage.forget()                           # "undo that" is about this text, never the save before it
    if _tools is not None and getattr(_tools, "screen_allowed", True) is False:
        return AT_PC
    with showclaude._com():
        return _put(name, saved[name])


def _put(name: str, text: str) -> str:
    from . import agent, selected, typer
    w = selected.WORLD
    w.prepare()
    t = w.t
    ctx = typer._context(t)
    if isinstance(ctx, str):
        return ctx
    page, why = agent.classify(ctx.exe, ctx.title, ctx.url)
    if page == "blocked":
        return typer.Restricted(why or typer.SECRET_BOX)
    box, no = typer._from_focus(t, ctx, "")
    if no or box is not None and box.kind == "secret":
        return no or typer.Restricted(typer.SECRET_BOX)
    if page in ("signin", "settings"):
        return SIGNIN
    f = box.focus if box is not None else None
    keys = len(text) <= TYPED_CHARS and not re.search(r"[\n\t]", text)
    if f is None:
        # No box to be seen: one line may go to the window as keys (typer's own rule), a paste not.
        if not keys or ctx.exe in agent.BROWSERS:
            return CLICK
        why = typer._blind_refusal(t, ctx)
        if why:
            return why
    elif not keys and any(selected._XTERM.search(f.get(k) or "") for k in ("cls", "name", "aid")):
        return selected.TERMINAL             # there every line break runs a command
    before = (f or {}).get("value")

    def moved() -> bool:
        return not typer._same_place(t, ctx) or f is not None and not typer.same_box(t.focused(), f)
    if _cancelled():
        return ""
    if keys:
        if moved():
            return typer.CHANGED
        try:
            t.type_text(text)
        except RuntimeError:
            return typer.BLOCKED_KEYS
        shown = _shows(w, f, before)
    else:
        clip = selected._Clip(w)
        if not clip.keep():
            return selected.CANT_KEEP
        shown = None
        try:
            if not clip.put(text.replace("\n", "\r\n")):
                return selected.NO_CLIPBOARD
            if moved() or not clip.ours():
                return typer.CHANGED
            try:
                w.paste()
            except RuntimeError:
                return typer.BLOCKED_KEYS
            shown = _shows(w, f, before, paste=True)
        finally:
            back = clip.back()
        if not back:
            return f"Inserted your {name}." + selected.showclaude.NOT_BACK
    log.info("snippets: inserted one (%s, %d characters, %s, seen=%s)", ctx.exe, len(text),
             "typed" if keys else "pasted", shown)
    if shown is False:
        return f"I inserted your {name}, but the box doesn't show it. Check the box."
    return f"Inserted your {name}."


def _shows(w, f: dict | None, before, paste: bool = False) -> bool | None:
    """Did the box's text change? None when it can't be read; a paste then gets its time, because
    the app may read the clipboard late."""
    from . import selected
    if isinstance(before, str):
        return selected._landed(w, f, before, "")
    if paste:
        w.sleep(float(selected._cfg["restore_s"]))
    return None


# ---- the plan ----------------------------------------------------------------------------

def plan(name: str, args: dict | None = None):
    if name not in ACTIONS:
        return None
    from .tools import Plan, ToolError
    if not _on:
        raise ToolError(OFF)
    a = dict(args or {})
    do, who = str(a.get("do") or ""), " ".join(str(a.get("name") or "").lower().split())
    source = a.get("from") if a.get("from") in ("marked", "copied") else ""
    todo = {"list": ("your saved texts", _list), "save": (f"save as {who}", lambda: _save(who, source)),
            "insert": (f"insert {who}", lambda: _insert(who)), "forget": (f"put {who} aside", lambda: _forget(who)),
            "restore": (f"bring back {who}", lambda: _restore(who))}
    if do not in todo or do != "list" and not who:
        raise ToolError("Say \"save this as my intro\", \"insert my intro\" or \"what snippets do I have\".")
    label, fn = todo[do]

    def work():
        try:
            return fn()
        except Exception as e:               # never its words: they may hold the text
            log.warning("snippets: %s failed (%s)", do, type(e).__name__)
            return FAILED
    return Plan(f"Snippets  ·  {label}", work)
