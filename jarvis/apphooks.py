"""What the feature modules (jarvis.extras) may ask of the running app (2026-11-20).

One object, built by app._startup and handed to every module's enable / start:
- show(text, status, error, color, hold_s): a message in the island box, from any
  thread (a timer that ended): waits for a command in progress to finish first.
- show_until_input(text, status, color): shown and held until his own key press or
  click (jarvis.inputwatch tells his input from software input).
- run_command(text, source): a command's words through the normal pipeline. Inside a
  running action (a routine's steps) it runs nested, with every check and tier;
  source "telegram" comes from his paired Telegram chat. Full access (design note,
  `[telegram_link] full_access`, default True): every command voice can run (screen
  agent, labels, like, dictate, shutting Jarvis down too), the easier tier with no
  "allowed, allowed" (each Confirm resumed at once), deleting after one question in
  the chat answered with a typed "allowed, allowed" within 2 minutes (or "allowed
  allowed" in the command itself). Since 2026-11-22 12:50 (owner: "Allow putting
  passwords and sending emails, not money"): his password / sign-in code typed into its
  own box (tools.secrets_allowed) and sending email (tools.email_allowed: a draft's Send,
  replies, forwards), with the password held out of every log, box and reply
  (jarvis.redact). Never money (payments, cards, CVV, UPI, PINs, bank details),
  changing / showing / saving a password, security settings, public posts, chat admin
  or system changes. full_access = false: the 2026-11-20 rules (`_remote_limited`).
- decide(text): (name, args, label) without running anything (a routine's test run).
- is_gaming(), busy().
"""
from __future__ import annotations

import logging
import re
import threading
import time

from .redact import TOO_SHORT_MSG

log = logging.getLogger("jarvis.hooks")

# From the phone (Telegram). Changed 2026-11-20 18:14 (owner: "it didn't even open
# Spotify from my phone. It should be able to do that. and other such commands too"):
# every ordinary command works, like a spoken one (each plan's own checks apply). Still
# never: either safety tier (a Confirm is refused, a typed "allowed, allowed" never
# counts, hard-tier plans refuse themselves), and the few things that need him at the
# PC: the on-screen agent and numbered clicks (he can't watch or "terminate" them),
# dictation (the mic), shutting Jarvis down (only his PC or sign-in starts it again).
PHONE_BLOCKED = {"screen_task", "labels", "like", "dictate", "jarvis_shutdown"}
PHONE_NO = ("That one needs you at the PC (on-screen clicks, dictation or shutting me "
            "down), so I didn't do it.")
PHONE_TIER = "That needs \"allowed, allowed\" at the PC, so I didn't do it."
# Full access (design note): PHONE_BLOCKED and PHONE_TIER apply only with
# `[telegram_link] full_access = false`. With it on, nothing is blocked by name, the
# easier tier runs without asking, and these stay:
PHONE_NEVER = ("I can't do that. Money (payments, cards, UPI, bank details), changing or "
               "showing passwords, security settings, public posts, blocking or calls, and "
               "system changes are never done, from the phone or the PC.")
DELETE_WAIT_S = 120.0                  # his "allowed, allowed" for a delete, at most this late
DELETE_LATE = "Too late, so I didn't delete anything. Send the delete again."
DELETE_NO = "Not confirmed, so I didn't delete anything."
SHUTDOWN_DELAY_S = 2.0                 # the reply goes first
# The tools flags a Telegram command sets for its own run (and puts back after).
REMOTE_FLAGS = ("screen_allowed", "remote", "secrets_allowed", "email_allowed",
                "delete_allowed", "heard", "typed")
DELETE_MOVED = ("The window in front changed since you asked, so I didn't delete anything. "
                "Send the delete again.")
# Safety defaults 2026-12-04 (orchestrator's choice, the owner was told): an all-letter
# password stays refused, and the reply no longer tells him to resend it in a form that
# is refused again; a card-length number is refused with its reason; a voice note never
# types a password (a typed message still does).
# Changed 2026-12-04 (owner: "Yes" to accepting a letters-only password when he types
# exactly "type my password X"): the reply names that one form, which now works.
ASK_PW_FORM = ("I did nothing, because I couldn't find a password in that. A password made "
               "only of letters works only when typed exactly as: type my password X")
CARD_NO = ("I did nothing, because that holds a number as long as a card number, and "
           "those are never typed or sent from Telegram.")
VOICE_PW = ("A voice note never types a password or code, so I did nothing. Type the "
            "command in the chat instead.")
# A secret too short to mask (jarvis.redact.MIN_LEN) is refused, never typed unmasked
# (join 2026-12-04, check finding M2).
PW_SHORT = TOO_SHORT_MSG
NO_SECRET_OUT = "I never put a password or code in a message, email or search."
# The PC itself from Telegram (design note: "Yes, after allowed allowed"): shut down
# or restart only after his typed "allowed, allowed" (in the command, or a reply within
# DELETE_WAIT_S); cancelling needs no OK. Voice still refuses (commands.RULES).
# A Telegram voice note is heard, not typed (safety apply 2026-12-04, rule 81): its
# "allowed, allowed" is never the OK for the PC's power, a delete or a waiting question.
# The note may still ask; Jarvis then asks for the typed OK.
VOICE_OK = "A voice note doesn't count as \"allowed, allowed\". Type it to go ahead."
POWER_DELAY_S = 20
_PC = r"(?:the |my |this )?(?:computer|pc|laptop|system|machine|windows)"
_POLITE = r"(?:(?:please|jarvis|hey jarvis|can you|could you)[ ,]+)*"
_POWER = re.compile(
    _POLITE + r"(?:(?P<a>shut\s?down|turn off|switch off|power off|restart|reboot) " + _PC +
    r"|(?:turn|switch|power) " + _PC + r" (?P<b>off))(?: now| please| for me)*")
_POWER_CANCEL = re.compile(
    _POLITE + r"(?:cancel|abort|stop|don'?t) (?:the |my )?(?:pc |computer )?"
    r"(?:shut\s?down|restart|reboot)(?: " + _PC + r")?(?: please)*")


_POWER_WORD = {"shutdown": "shut down", "restart": "restart"}


def pc_power(text: str) -> str | None:
    """"shutdown" / "restart" / "cancel" when the whole message asks that of the PC,
    else None ("how do I restart my pc" is not a request)."""
    t = re.sub(r"[.!?]+$", "", " ".join(str(text or "").lower().split())).strip()
    if _POWER_CANCEL.fullmatch(t):
        return "cancel"
    m = _POWER.fullmatch(t)
    if not m:
        return None
    verb = m.group("a") or ""
    return "restart" if verb in ("restart", "reboot") else "shutdown"


def _power_cmd(what: str) -> bool:
    """Windows' own shutdown.exe with fixed arguments only (tests patch this)."""
    import subprocess
    args = {"shutdown": ["/s", "/t", str(POWER_DELAY_S), "/c", "Jarvis: shutting down"],
            "restart": ["/r", "/t", str(POWER_DELAY_S), "/c", "Jarvis: restarting"],
            "cancel": ["/a"]}[what]
    try:
        done = subprocess.run(["shutdown", *args], capture_output=True, timeout=10,
                              creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        return done.returncode == 0
    except Exception:
        log.warning("telegram: shutdown.exe failed", exc_info=True)
        return False

# Four or more digits, as heard in a voice note too ("4821", "4 8 2 1", "482-913").
_DIGITS = r"\d(?:[ -]?\d){3,}"
# "code 482913", "the code is 482913", "code: 4821" (second check of the join, 2026-12-04: a
# voice note "type the code 482913" was shown back). Never an ordinary code with a number:
# a zip / post / area / country / error / status / exit code.
_CODE_DIGITS = (r"(?<!zip )(?<!post )(?<!postal )(?<!area )(?<!country )(?<!error )"
                r"(?<!status )(?<!exit )(?<!promo )(?<!coupon )code(?:\s+is)?:?\s+" + _DIGITS)
# Words that name a password or code (review 2026-11-22: "pw" too). Join check finding
# N3: also "pass word", "passphrase", "pin 4821" and "the code is 482913" (four digits
# or more: "pin 3 to the taskbar" and "error code: 404" name no secret).
_NAMES_SECRET = re.compile(r"\b(?:pass\s?words?|pass\s?phrases?|pass\s?codes?|passwd|pwd|pw|"
                           r"otp|one[- ]time (?:password|code|pin)|2fa|verification code|"
                           r"security code|login code|sign[- ]?in code|(?:my|the|your|this) pin|"
                           r"pin (?:is|code|number)|pin:?\s+" + _DIGITS + "|" + _CODE_DIGITS + r")\b",
                           re.I)
_EDGE = "\"'“”‘’()[]{}<>.,;:!?-"
_EMAILISH = re.compile(r"^[^@\s]+@[^@\s]+\.[a-z]{2,}$|^(?:https?://|www\.)", re.I)


# The Telegram command in progress on this thread came from a voice note (_remote sets it).
_RUN = threading.local()


def names_secret(text: str) -> bool:
    """Do the words name a password or a sign-in code?"""
    return bool(_NAMES_SECRET.search(text or ""))


_CODE_WORD = re.compile(r"\b(?:pin|code|otp|passcode|password)s?\b", re.I)
_DIGIT_RUN = re.compile(r"(?<![\w-])" + _DIGITS + r"(?![\w-])")


def heard_code(text: str) -> list[str]:
    """The runs of four or more digits in words that also say pin / code / OTP anywhere
    ("type 482913, that's the code"), else []. A voice note like that is never repeated
    in the reply and its digits are held for its run (second check of the join,
    2026-12-04): they may be a PIN or code, even when the box turns out ordinary."""
    t = text or ""
    if not _CODE_WORD.search(t):
        return []
    return [m.group(0) for m in _DIGIT_RUN.finditer(t)]


# Letters-only passwords (design note, "Yes"): accepted only in this exact typed
# form, X = the one word right after "password", exactly as typed. Never from a voice
# note (_remote refuses those first). Any other wording keeps secret_tokens' rule.
_LETTERS_PW = re.compile(r"^\s*type\s+my\s+password\s+(?P<pw>[^\W\d_]+)\s*$", re.I)
# Words after "password" that are clearly not one ("type my password in the box").
PW_FILLER = frozenset("""in into on at here there for to the a an box field please now
    again and then it this that is with from of""".split())


def _letters_word(text: str) -> str | None:
    """The one all-letters word of exactly "type my password X" (not a filler), any length."""
    m = _LETTERS_PW.match(text or "")
    if not m or m.group("pw").lower() in PW_FILLER:
        return None
    return m.group("pw")


def short_password(text: str) -> bool:
    """"type my password ab": a letters-only password too short to mask (redact.MIN_LEN).
    Refused in one plain line, never typed (join 2026-12-04, check finding M2)."""
    from . import redact
    pw = _letters_word(text)
    return bool(pw) and redact.too_short(pw)


def letters_password(text: str) -> str | None:
    """X from exactly "type my password X" (X all letters, not a filler word, long enough
    to mask), else None. Only a word the typer itself reads as the password counts (join
    2026-12-04): "Password", "otp", "login" or "submit" after "password" are words about
    one, never one, so they are refused with the one form and nothing is held."""
    from . import redact
    pw = _letters_word(text)
    if not pw or redact.too_short(pw) or _NAMES_SECRET.fullmatch(pw):
        return None
    try:
        from . import typer
        got = typer._decide(text)
        if not (isinstance(got, tuple) and got[0] == "type_text" and got[1].get("secret")
                and not got[1].get("enter")
                and typer.secret_value(str(got[1].get("text") or "")) == pw):
            return None
    except Exception:
        log.debug("telegram: couldn't read the letters-only password", exc_info=True)
        return None
    return pw


def secret_tokens(text: str) -> list[str]:
    """Every password-like token of the words, as typed and without the end mark around
    it: a digit, a symbol inside, or mixed case after the first letter ("Hunter2!",
    "482913", "tR0ub4dor"), never a plain word ("now", "manager", "Gmail") or an email
    address / link (review 2026-11-22: hold these, never the next word)."""
    out: list[str] = []
    for raw in (text or "").split():
        core = raw.strip(_EDGE)
        if len(core) < 4 or _EMAILISH.search(core) or _NAMES_SECRET.fullmatch(core):
            continue
        if not (re.search(r"\d", core) or re.search(r"[^\w]", core) or
                (re.search(r"[a-z]", core) and re.search(r"[A-Z]", core[1:]))):
            continue
        for t in (raw, raw.rstrip(".,;:"), core):
            if len(t) >= 4 and t not in out:
                out.append(t)
    return out


_NAME_SHAPE = re.compile(r"[^\W\d_]+(?:[-'’][^\W\d_]+)*")
# Words that may stand between a name and the secret word ("my YouTube account password").
_BETWEEN = re.compile(r"(?:(?:account|accounts|login|log-?in|sign-?in|app|wi-?fi|wifi|"
                      r"router|network|email|mail|id)\s+){0,2}", re.I)


def names_before_secret(text: str) -> set[str]:
    """The words said right before the word that names the secret ("YouTube" in "type my
    YouTube password SunShine", "my YouTube account password ...", "YouTube's password"),
    as written (the password itself comes after that word). Second check of the join,
    2026-12-04: "YouTube" was held until a restart, so "open YouTube" was refused."""
    out: set[str] = set()
    words = (text or "").split()
    for i, raw in enumerate(words):
        rest = " ".join(words[i + 1:])
        rest = rest[_BETWEEN.match(rest).end():]
        if _NAMES_SECRET.match(rest):
            out.add(raw.strip(_EDGE))
    return out


def hold_tokens(text: str, toks: list[str]) -> None:
    """Hold secret_tokens' tokens (and the words) before anything logs them (inside the
    command's redact.run). Join check finding N2: when a token with a digit or a symbol
    is among them ("Hunter2!"), the ones made only of letters and hyphens ("YouTube",
    "Wi-Fi", "iCloud") are names around the password, held for this run only, so a later
    "open YouTube" is neither refused nor shown as dots. With no such token every one is
    held for good (any of them may be the password), except a name said right before the
    word that names the secret ("my YouTube password SunShine": names_before_secret),
    held for this run only (second check of the join, 2026-12-04)."""
    from . import redact
    names = [t for t in toks if _NAME_SHAPE.fullmatch(t.strip(_EDGE))]
    if len(names) == len(toks):
        before = names_before_secret(text)
        names = [t for t in names if t.strip(_EDGE) in before]
    redact.hold(text, *[t for t in toks if t not in names])
    if names:
        redact.hold(*names, run_only=True)


# What he types without limits (`[telegram_link] unrestricted`, design note): where a
# password, code or card number stands in his words, so that Claude sees SECRET1 instead.
KEEP_PW = ("I don't write a password or code in my notes, because they are plain text. Say "
           "\"save a password\" at the PC: that keeps it in Windows' own password store.")
# These hand their words to an AI model, so a password in them stays SECRET1.
_TO_A_MODEL = frozenset({"screen_task", "ai_ask", "remember", "second_brain_ask",
                         "second_brain_do"})
NO_PC_POWER = "I can't turn off the computer"            # commands.RULES' fixed answer
POWER_ALONE = "Send \"shut down the pc\" or \"restart the pc\" on its own, and I do it right away."
_LATER = re.compile(r"[\d,]|\b(?:and|then|if|when|after|once|in|at|later|tonight|tomorrow|until|before)\b", re.I)


def _value_at(rest: str) -> str | None:
    """The password at the start of `rest`: one password-like token, else the words up to the
    next part of the sentence."""
    from .passwords import _ORDINARY
    first = rest.split()[0].strip("\"'“”‘’(),;:").rstrip(".")
    if not first or first.lower() in PW_FILLER | {"something", "be", "not"} or \
            names_secret(first):
        return None
    digits = re.match(r"\d(?:[ -]?\d)+(?![\w])", rest)
    if digits:
        return digits.group(0)
    if re.search(r"\d|[^\w'’-]", first) or secret_tokens(first):
        return first
    if re.match(_ORDINARY, rest, re.I):
        return None
    return re.split(r"\s+(?:and|then|in|into|on|for|to|at|with)\b|[,;]\s|[.!?]*$", rest,
                    maxsplit=1, flags=re.I)[0].strip("\"'“”‘’ ") or None


def typed_secrets(text: str) -> list[str]:
    """The passwords, codes and card numbers in the words he typed, longest first."""
    from . import typer
    from .agent import CARD_DIGITS, MONEY_SECRET
    t, name = text or "", typer.SECRET_NAME
    only = typer.free_secret(t)
    if only:
        return [only["text"]]
    out = [m.group(0) for m in CARD_DIGITS.finditer(t)]
    its = r"(?:(?:my|the|this|that|a)\s+)?(?:[\w.&'’-]+\s+){0,3}?"
    for rx in (rf"\b{name}\b(?:\s+for\s+\S+)?(?:\s*[:=]\s*|\s+(?:is|hai)\s+)(?P<v>\S.*)",
               rf"\b(?:with|using|use|type|enter|put|input|paste)\s+{its}{name}\s+(?P<v>\S.*)",
               rf"\b(?:new|old|current)\s+{name}\s+(?P<v>\S.*)",
               rf"\b(?:change|set|update|reset|make)\b.*?\b{name}\b.*?\bto\s+(?P<v>\S.*)"):
        for m in re.finditer(rx, t, re.I):
            v = _value_at(m.group("v"))
            if v and (not rx.startswith(r"\b(?:new|") or re.search(r"\d|[^\w\s'-]", v)):
                out.append(v)              # "my old password file" holds none
    for m in re.finditer(rf"\b(?:type|enter|put|write|use)\s+(\S+)\s+(?:in|into|as)\s+{its}{name}\b",
                         t, re.I):
        if m.group(1).lower() not in PW_FILLER:
            out.append(m.group(1))
    out += re.findall(r"\b(?:cvv|cvc|otp|m?pin)\b\D{0,4}?(\d[\d -]{1,10}\d)(?!\w)", t, re.I)
    if names_secret(t) or MONEY_SECRET.search(t):
        out += [_DIGIT_RUN.search(m.group(0)).group(0) for m in re.finditer(_CODE_DIGITS, t, re.I)]
        # Any other password-like word ("log in with Hunter2!"), never a name, time or price.
        toks = [x.strip("\"'“”‘’(),;:").rstrip(".") for x in t.split() if secret_tokens(x)]
        out += [x for x in toks if not _NAME_SHAPE.fullmatch(x) and
                not re.fullmatch(r"\W*\d{1,2}(?:[:.]\d\d)?(?:am|pm|st|nd|rd|th|k|%|p)?\W*", x, re.I)]
    return sorted({v.strip() for v in out if v.strip()}, key=len, reverse=True)


class AppHooks:
    def __init__(self, app):
        self.app = app
        self._show_lock = threading.Lock()
        self.last_remote: dict | None = None     # the last Telegram command (tg_buttons)

    # ---- the box -------------------------------------------------------------------

    def _wait_free(self, limit: float = 120.0) -> bool:
        """Wait (on the caller's thread) until no command is in progress."""
        app = self.app
        end = time.monotonic() + limit
        while time.monotonic() < end:
            if getattr(app, "_stopping", False):
                return False
            if not self.busy():
                return True
            time.sleep(0.3)
        return False

    def show(self, text: str, status: str = "Jarvis", error: bool = False,
             color: str | None = None, hold_s: float | None = None) -> None:
        app = self.app
        if getattr(app, "_stopping", False) or not text:
            return
        # Masked now, while the caller's run still holds its words: the box may be free
        # only after that run ended (second check of the join, 2026-12-04).
        from .redact import mask
        text = mask(text)
        warn = bool(error or color in ("orange", "warning", "red"))
        if self._in_remote():
            # From inside his Telegram command (it holds _busy): shown now, no wait
            # (review 2026-11-22: it waited 125 s for itself).
            app._forward_away(text)
            app._flash(text, error=warn, status=status, hold=hold_s,
                       reading=len(text.split()) > 6, restricted=False,
                       full=len(text) > 160 or "\n" in text)
            return
        with self._show_lock:
            if not self._wait_free():
                log.info("box message dropped (Jarvis stayed busy): %r", text[:80])
                return
            if not app._busy.acquire(timeout=5.0):
                return
            try:
                app._forward_away(text)
                app._flash(text, error=warn, status=status, hold=hold_s,
                           reading=len(text.split()) > 6, restricted=False,
                           full=len(text) > 160 or "\n" in text)
            finally:
                app._busy.release()

    def show_until_input(self, text: str, status: str = "Jarvis",
                         color: str | None = None, owner=True) -> None:
        """Shown now and held until his key press or click; a new command's box replaces
        it (he is at the PC then anyway). A named owner's box never replaces another's
        held box (2026-12-25: a timer's alert was lost)."""
        app = self.app
        if getattr(app, "_stopping", False) or not text:
            return
        from .redact import mask
        text = mask(text)                # masked when queued, not when drawn
        warn = color in ("orange", "warning", "red")
        if self._in_remote():
            app._forward_away(text)
            app.overlay.message(text, status=status, error=warn,
                                full=len(text) > 160 or "\n" in text)
            return
        with self._show_lock:
            if not self._wait_free():
                log.info("held box dropped (Jarvis stayed busy): %r", text[:80])
                return
            if owner is not True and app.held_by() not in (None, owner):
                return
            app._forward_away(text)
            text = getattr(text, "box", text)            # jarvis.chats: names for the box only
            app.overlay.message(text, status=status, error=warn,
                                full=len(text) > 160 or "\n" in text)
            app.hold_until_input(owner)

    # ---- a routine at its set time (jarvis.routineclock) ------------------------------

    _ears = None

    def locked(self) -> bool:
        """Is the PC locked, or on its sign-in screen?"""
        from .pccontrol import is_locked
        return is_locked()

    def rekordbox_open(self) -> bool:
        import psutil
        return any((p.info["name"] or "").lower() == "rekordbox.exe" for p in psutil.process_iter(["name"]))

    def recording(self) -> bool:
        """A call, or a dictation: an app records from a microphone."""
        pcs = getattr(getattr(self.app, "listener", None), "pc_sound", None)
        return pcs is not None and bool(pcs.call_app() or pcs.mic_taken())

    def in_command(self) -> bool:
        talk = getattr(self.app, "control", None)        # control mode: a task of its own runs
        return self.busy() or (talk is not None and talk._something())

    def countdown_ears(self, callback) -> None:
        """While "Say stop to skip" is up, both stop ears take "stop" and "skip" too; None: off."""
        lis = getattr(self.app, "listener", None)
        if lis is None:
            return
        if callback is None:
            if self._ears is not None and lis.idle_stop is self._ears:
                lis.idle_stop = None
            lis.idle_stop_words, self._ears = (), None
        elif lis.idle_stop is None:              # the switch-off's warning keeps the ears it has
            def heard() -> None:
                callback()
                self.app._cut_event().set()      # its box goes at once
            self._ears, lis.idle_stop_words, lis.idle_stop = heard, ("stop", "skip"), heard

    def run_scheduled(self, label: str, fn) -> bool:
        """Run fn as a command of its own, on the caller's thread. False: Jarvis is busy."""
        from .tools import Plan
        app = self.app
        if getattr(app, "_stopping", False) or not app._busy.acquire(timeout=2.0):
            return False
        tools = app.tools
        saved = tools.screen_allowed, getattr(tools, "heard", None)
        self._remote_tid = threading.get_ident()        # its steps' own boxes show at once
        try:
            app._cancel.clear()
            app._handle_done = False                    # "terminate" stops it
            tools.screen_allowed, tools.heard = True, None
            result = app._run_plan(Plan(label, fn), label, hide=False)
            app._flash(str(result), status="Routine", reading=True, full=True)
        finally:
            with app._stop_lock:
                app._handle_done, app._stop_box = True, False
            tools.screen_allowed, tools.heard = saved
            self._remote_tid = None
            app._busy.release()
        return True

    # ---- commands -------------------------------------------------------------------

    def busy(self) -> bool:
        app = self.app
        running = app._busy.locked() and not getattr(app, "_handle_done", True)
        lis = getattr(app, "listener", None)
        return bool(running or (lis is not None and getattr(lis, "state", "idle") != "idle")
                    or getattr(app, "follow_up", None))

    @property
    def brain(self):
        """The running brain (its Claude client: jarvis.history's picker)."""
        return getattr(self.app, "brain", None)

    def cancelled(self) -> bool:
        """"terminate" or his click stopped the command in progress (a routine stops
        between steps)."""
        cancel = getattr(self.app, "_cancel", None)
        return bool(cancel is not None and cancel.is_set())

    def is_gaming(self) -> bool:
        try:
            from . import games
            return bool(games.is_gaming())
        except Exception:
            return False

    def decide(self, text: str) -> tuple:
        """(name, args, label) for a command's words; nothing runs. Raises ToolError
        with a message when it can't be decided."""
        from .tools import ToolError
        name, args = self.app._decide_words(text)
        if name in ("ignore",):
            raise ToolError(f"I couldn't tell what \"{text}\" should do.")
        if name == "steps":
            labels = []
            for step in args.get("steps", []):
                # Claude's steps are {"tool", "args"} dicts, as in app._run_decided: every
                # such routine step was refused with "0" when it was checked (2026-12-22).
                tool, sargs = ((step.get("tool"), dict(step.get("args") or {}))
                               if isinstance(step, dict) else step)
                plan = self.app._plan_for(tool, sargs)
                labels.append(plan.label or tool)
            return name, args, "  ·  then  ".join(labels)
        plan = self.app._plan_for(name, args)
        return name, args, plan.ask or plan.label or name

    def run_command(self, text: str, source: str = "routine", pre_allowed: bool = False,
                    heard: bool = False, tapped: bool = False):
        """heard: the words came from a Telegram voice note, not typed (a design rule). tapped: from
        a Telegram button."""
        if source == "telegram":
            return self._remote(text, heard=heard, tapped=tapped)
        return self.app._run_nested(text, source=source, pre_allowed=pre_allowed)

    def closing(self, confirm):
        """A closing step of a routine that he allowed as a whole. In control mode the loss rule is asked first
        (control_world.close_for): a Question when something of his would be lost, or stays open with unsaved work."""
        from .tools import Question
        talk = getattr(getattr(self.app, "control", None), "talk", None)
        close_for = getattr(getattr(talk, "world", None), "close_for", None)
        if close_for is None:
            return confirm.resume()
        done = close_for(confirm, getattr(self.app, "_cancel", None))
        if not done.ask:
            return done.text
        return Question(done.ask, go=confirm.resume if done.go else None, gone=lambda: talk.world.gone(confirm.closes))

    # ---- his Telegram chat, full access (design note) ------------------------------

    _pending_delete: dict | None = None
    _clock = staticmethod(time.monotonic)      # tests replace it

    @staticmethod
    def _full_access() -> bool:
        try:
            from . import telegram_link
            return telegram_link.full_access()
        except Exception:
            return False

    @staticmethod
    def _no_limits() -> bool:
        try:
            from . import telegram_link
            return telegram_link.unrestricted()
        except Exception:
            return False

    @staticmethod
    def _unrestricted() -> bool:
        """Is the command in progress one he TYPED in his chat with `[telegram_link]
        unrestricted` on (design note: "If I'm typing something on Telegram, it just
        means I'm doing it")? Then nothing is refused by kind or asked again; the screen
        agent may do the kinds his words ask for (agent.typed_kinds), and no others."""
        return bool(getattr(_RUN, "free", False))

    @staticmethod
    def _paired():
        try:
            from . import telegram_link
            return telegram_link.paired_chat()
        except Exception:
            return None

    _remote_tid: int | None = None             # the thread running a Telegram command

    def _in_remote(self) -> bool:
        """Called from inside the Telegram command in progress (it holds _busy)?"""
        return self._remote_tid is not None and self._remote_tid == threading.get_ident()

    @staticmethod
    def _front() -> tuple:
        """(window, page host) in front now (tools.Tools._front_now), else (0, "")."""
        try:
            from .tools import Tools
            return tuple(Tools._front_now())
        except Exception:
            return (0, "")

    @staticmethod
    def _without_spoken_ok(text: str) -> tuple[str, bool]:
        """A voice note's words without the "allowed, allowed" said with them, and whether
        one was said. ("", True): the note was only the OK."""
        from .agent import allowed_ahead, confirms
        said = False
        for _ in range(8):
            if confirms(text):
                return "", True
            rest = allowed_ahead(text)
            if not rest:
                return text, said
            text, said = rest, True
        return "", True                  # OK words all the way down: only an OK

    def _remote(self, text: str, heard: bool = False, tapped: bool = False):
        """A command typed in his Telegram chat (jarvis.telegram_link). Refused words are
        refused before anything is held or logged; a password in the words is held
        before anything runs (jarvis.redact); the reply never shows it. heard: a voice
        note, whose "allowed, allowed" is never his OK (rule 81: typed only).

        One redact.run() per command (join 2026-12-04, check finding M2): a secret that
        reads as an ordinary word (a letters-only password) is held for this run only.
        The reply is masked before the run ends, and what the tap buttons remember of the
        command is scrubbed, so nothing of this run shows it later."""
        from . import redact
        with redact.run():
            try:
                out = self._remote_run(text, heard, tapped)
                return redact.mask(out) if isinstance(out, str) else out
            finally:
                if isinstance(self.last_remote, dict):
                    self.last_remote = redact.scrub(self.last_remote)

    def _remote_run(self, text: str, heard: bool, tapped: bool = False):
        if not self._full_access():
            return self._remote_limited(text)
        text = " ".join(str(text or "").split())[:300]
        if not text:
            return "Send me a command."
        if heard and names_secret(text):
            # A heard password is never typed (2026-12-04): refused before it is logged
            # or decided. Its password-like words are held first, as a typed one's are
            # (join 2026-12-04, check finding M1: the reply's "Heard:" line sent the
            # password back; jarvis.telegram_link also never repeats such a note's words).
            toks = secret_tokens(text)
            if toks:
                hold_tokens(text, toks)
            log.info("telegram: a voice note named a password or code: refused")
            return VOICE_PW
        if heard and heard_code(text):
            # Digits said with "pin" / "code" somewhere (not as "code 4821"): typed if the
            # box is ordinary, but never shown back in this run's reply (second check of
            # the join, 2026-12-04; jarvis.telegram_link never repeats such a note).
            from . import redact
            redact.hold(*heard_code(text), run_only=True)
        _RUN.heard = bool(heard)
        from lab.gate import allowed
        _RUN.unsaid = bool(heard) and not allowed(text)     # a voice note with no "allowed" in it
        _RUN.free = not heard and not tapped and self._no_limits()
        try:
            return self._remote_heard(text, heard)
        finally:
            _RUN.heard = _RUN.free = False

    def _remote_heard(self, text: str, heard: bool):
        if heard:
            words, said_ok = self._without_spoken_ok(text)
            if said_ok:
                log.info("telegram: a voice note's \"allowed, allowed\" was not counted")
                if not words:
                    return VOICE_OK      # whatever waits keeps waiting for a typed OK
                if self._pending_delete is not None:
                    # Never an answer to the waiting question, which keeps waiting.
                    return VOICE_OK + " The question before still waits, so nothing was done."
                # The request runs as if no OK came with it: power and deletes ask.
                out = self._remote_typed(words)
                if self._pending_delete is not None:
                    out = VOICE_OK + "\n" + str(out or "")
                return out
        return self._remote_typed(text)

    def _remote_typed(self, text: str):
        """_remote's work on cleaned words, where an "allowed, allowed" in them is his
        typed OK (a voice note's comes here only with the OK taken out)."""
        from . import redact
        from .agent import allowed_ahead, confirms, remote_refusal
        power = None if confirms(text) else pc_power(allowed_ahead(text) or text)
        if power:
            had = self._pending_delete
            self._pending_delete = None
            note = (DELETE_NO + "\n") if had and had.get("kind") != "power" else ""
            return note + self._pc_power(power, self._unrestricted() or
                                         bool(allowed_ahead(text)))
        if not self._unrestricted() and not confirms(text) and remote_refusal(allowed_ahead(text) or text):
            had, self._pending_delete = self._pending_delete is not None, None
            log.info("telegram: refused before running")
            from .agent import card_number
            why = CARD_NO if card_number(allowed_ahead(text) or text) else PHONE_NEVER
            return (DELETE_NO + "\n" if had else "") + why
        temp, problem = self._hold_secrets(allowed_ahead(text) or text)
        if problem:
            self._pending_delete = None
            return problem
        try:
            out = self._remote_inner(text)
        finally:
            redact.release(*temp)
        if isinstance(out, str):
            if self._unrestricted():
                # Also a value too short for redact, and the stand-in Claude saw.
                out = re.sub(r"\bSECRET\d+\b", redact.DOTS, self._typed_words(text).hide(out))
            out = redact.mask(out)
        return out

    @staticmethod
    def _hold_typed(text: str) -> None:
        """What he types without limits: every secret in it is held before anything is logged
        (one too short or too word-like to mask only for this run), and nothing is refused."""
        from . import redact
        values = typed_secrets(text)
        if not values:
            return
        weak = [v for v in values if len(v) < 4 or " " in v or redact.wordlike(v)]
        redact.hold(text, run_only=len(weak) == len(values))
        redact.hold(*[v for v in values if v not in weak])
        redact.hold(*weak, run_only=True)

    @staticmethod
    def _hold_secrets(text: str) -> tuple[list[str], str | None]:
        """Before anything logs the words (review 2026-11-22): in words that name a
        password or code, every password-like token is held for good (jarvis.redact);
        none there -> refused, with how to send it. The words of a "type ..." are held
        for this command only (they may go into a password box, known only later).
        Returns (the temporary holds, a refusal or None)."""
        from . import redact
        temp: list[str] = []
        try:
            if AppHooks._unrestricted():
                AppHooks._hold_typed(text)
            elif names_secret(text):
                toks = secret_tokens(text)
                if not toks and short_password(text):
                    return [], PW_SHORT          # can't be masked: never typed
                if not toks and letters_password(text):
                    # Held for this run only (redact.run: a word-like secret), so the
                    # same word in a later ordinary command is neither refused nor
                    # shown as dots (check finding M2).
                    toks = [letters_password(text)]
                if not toks:
                    return [], ASK_PW_FORM
                hold_tokens(text, toks)
            from . import typer
            got = typer._decide(text)
            if got is not None and got[0] == "type_text":
                temp = [text, str(got[1].get("text") or "")]
                redact.hold(*temp, keep=False)
        except Exception:
            log.debug("telegram: couldn't look for secrets", exc_info=True)
        return temp, None

    def _remote_inner(self, text: str):
        from .agent import ALLOWISH, allowed_ahead, confirms
        waiting, self._pending_delete = self._pending_delete, None
        if waiting is not None and waiting.get("kind") == "power":
            late = self._clock() - waiting["at"] > DELETE_WAIT_S
            what = waiting["what"]
            if confirms(text):
                if late or waiting.get("chat") != self._paired():
                    return f"Too late, so I didn't {_POWER_WORD[what]} the PC. Send it again."
                return self._pc_power(what, True)
            log.info("telegram: PC %s not confirmed", what)
            no = f"Not confirmed, so I didn't {_POWER_WORD[what]} the PC."
            if ALLOWISH.search(text):
                return no
            return no + "\n" + str(self._remote_full(text, False) or "Done.")
        if waiting is not None:
            late = self._clock() - waiting["at"] > DELETE_WAIT_S
            if confirms(text):
                if late or waiting.get("chat") != self._paired():
                    return DELETE_LATE
                if waiting.get("front") != self._front():
                    # Bound to the window and page in front when he was asked (review
                    # 2026-11-22), like an "allowed, allowed" at the PC.
                    log.info("telegram: the window changed since the delete was asked")
                    return DELETE_MOVED
                log.info("telegram: delete OK'd: %r", waiting["text"])
                _RUN.free = False            # those words were asked about, maybe heard
                return self._run_delete(waiting["text"])
            log.info("telegram: delete not confirmed (%r): nothing deleted", text)
            if ALLOWISH.search(text):
                return DELETE_NO
            return DELETE_NO + "\n" + str(self._remote_full(text, False) or "Done.")
        rest = allowed_ahead(text)
        if rest:
            return self._remote_full(rest, True)
        if confirms(text):
            return "Nothing is waiting for \"allowed, allowed\"."
        return self._remote_full(text, False)

    def _remote_full(self, text: str, ok_ahead: bool):
        """One Telegram command with full access. ok_ahead: "allowed allowed" came in the
        command itself (his OK for a delete)."""
        from .agent import hard_kinds, remote_refusal, typed_kinds
        free = self._unrestricted()
        if free:
            from . import typer
            secret = typer.free_secret(text) if typer.enabled() else None
            if secret:
                # Only a password to type: decided here, so no Claude call sees it.
                return self._run_remote(text, decided=("type_text", secret))
        no = None if free else remote_refusal(text)
        if no:
            log.info("telegram: refused (%s)", no)
            return PHONE_NEVER
        kinds = hard_kinds(text)
        if free and "delete" in typed_kinds(text)[0]:
            return self._run_remote(text, delete_mode="ahead")
        if "delete" in kinds and not free:
            # A fixed action first ("delete the 10 minute timer", a routine, a list):
            # only a delete nothing else handles goes to the screen agent, after his OK
            # (review 2026-11-22).
            return self._run_remote(text, delete_mode="ahead" if ok_ahead else "ask")
        if "email" in kinds:
            # Reply to / forward an email (design note: "Allow ... sending
            # emails"): the screen agent in his mail, allowed to write and press Send.
            args = {"goal": text}
            mail = self._mail_app()
            if mail:
                args["app"] = mail
            return self._run_remote(text, decided=("screen_task", args))
        app = self.app
        try:
            from . import commands
            mode = (getattr(app, "cfg", None) or {}).get("commands", {}).get("mode", "model")
            fixed = commands.match(text, mode)
        except Exception:
            fixed = None
        if fixed and fixed[0] == "jarvis_shutdown":
            return self._remote_shutdown()
        return self._run_remote(text)

    def _mail_app(self) -> str:
        """His default mail app's window name ("gmail" / "outlook"), else ""."""
        try:
            from . import defaults
            key = defaults.get("email", getattr(self.app, "cfg", None) or {})
            return str(key or "")
        except Exception:
            return ""

    def _remote_shutdown(self) -> str:
        """"Shut down" from Telegram: Jarvis turns off a moment after the reply goes (the
        poll thread can't stop itself, so it runs on its own thread)."""
        app = self.app
        log.info("telegram: shutting Jarvis down")
        t = threading.Timer(SHUTDOWN_DELAY_S, app.shutdown)
        t.daemon = True
        t.start()
        return ("Turning off. I stay off until you start me at the PC or sign in again, "
                "so Telegram won't answer until then.")

    def _pc_power(self, what: str, ok: bool) -> str:
        """Shut down / restart the PC (ok: his "allowed, allowed" came), else ask; a
        cancel runs at once."""
        if what != "cancel" and not ok:
            self._pending_delete = {"kind": "power", "what": what, "at": self._clock(),
                                    "chat": self._paired()}
            return (f"{_POWER_WORD[what].capitalize()} the PC? Reply \"allowed, allowed\" "
                    "within 2 minutes to go ahead.")
        log.info("telegram: PC %s", what)
        if not _power_cmd(what):
            if what == "cancel":
                return "No shutdown or restart was waiting."
            return f"Windows didn't take the {what} command, so nothing happened."
        if what == "cancel":
            return "Cancelled. The PC stays on."
        doing = "Shutting down" if what == "shutdown" else "Restarting"
        return (f"{doing} the PC in {POWER_DELAY_S} seconds. Send \"cancel shutdown\" "
                "to stop it.")

    def _run_delete(self, text: str):
        """His OK'd delete: the screen agent on the window in front, allowed to click
        deleting controls for this one task (tools.delete_allowed)."""
        return self._run_remote(text, decided=("screen_task", {"goal": text}), delete=True)

    def _ask_delete(self, text: str) -> str:
        """The question in the chat; bound to the window and page in front now."""
        self._pending_delete = {"text": text, "at": self._clock(), "chat": self._paired(),
                                "front": self._front()}
        what = text[:1].upper() + text[1:].rstrip(" .?!")
        return f"{what}? Reply \"allowed, allowed\" within 2 minutes to go ahead."

    @staticmethod
    def _needs_screen(decided: tuple) -> bool:
        """No fixed action took it: the screen agent, an answer, a question or nothing."""
        name, args = decided
        if name == "steps":
            return any((s.get("tool") if isinstance(s, dict) else s[0]) == "screen_task"
                       for s in (args or {}).get("steps", []))
        return name in ("screen_task", "answer", "ask", "ignore", "web_search")

    @staticmethod
    def _unrefused(text: str, decided: tuple) -> tuple:
        """The brain refused what his Telegram chat may do (it applies voice's rules):
        entering a password, sending the draft or an email -> the screen agent with his
        words (its own checks and grants apply, tools._hard_ok)."""
        from .agent import HARD_MSG, NO_SEND_MSG, hard_kinds, remote_refusal, typed_kinds
        name, args = decided
        said = str((args or {}).get("text") or "") if name == "answer" else ""
        if said and AppHooks._unrestricted():
            from .brain import _SAVE_SECRET, REFUSAL
            if _SAVE_SECRET.search(text.lower()):
                return "answer", {"text": KEEP_PW}
            if said.startswith(NO_PC_POWER):
                return decided               # _pc_power_words, or how to say it
            if not said.startswith(NO_SEND_MSG[:30]) and typed_kinds(text)[0] and (
                    said.startswith(HARD_MSG[:32]) or REFUSAL.search(said.lower())):
                return "screen_task", {"goal": text}
        if said.startswith(NO_SEND_MSG[:30]):
            from .tools import Tools
            return "screen_task", {"goal": Tools.SEND_DRAFT_GOAL}
        if said.startswith(HARD_MSG[:32]) and hard_kinds(text) and not remote_refusal(text):
            return "screen_task", {"goal": text}
        return decided

    @staticmethod
    def _args_refusal(decided: tuple) -> str | None:
        """What the brain chose, checked like his words (review 2026-11-22): money in any
        argument (an email's body, a screen goal), and never a password or code in a
        message, an email or a search (only typed into its own box)."""
        from . import redact
        from .agent import remote_refusal
        if AppHooks._unrestricted():
            return None
        name, args = decided
        items = [(name, args or {})]
        if name == "steps":
            items = [((s.get("tool"), s.get("args") or {}) if isinstance(s, dict)
                      else (s[0], s[1] or {})) for s in (args or {}).get("steps", [])]
        for tool, a in items:
            if not isinstance(a, dict) or tool in ("answer", "ask", "ignore"):
                continue                     # Jarvis's own words, nothing done
            for key, v in a.items():
                if not isinstance(v, str) or not v.strip():
                    continue
                if remote_refusal(v):
                    return PHONE_NEVER
                typed_into_box = (tool == "type_text" and key == "text") or \
                    (tool == "screen_task" and key == "goal")
                if not typed_into_box and (names_secret(v) or redact.held(v)):
                    return NO_SECRET_OUT
        return None

    def _run_remote(self, text: str, decided: tuple | None = None, delete: bool = False,
                    delete_mode: str | None = None):
        app = self.app
        if not app._busy.acquire(timeout=20.0):
            return "I'm busy with a command at the PC. Try again in a moment."
        self._remote_tid = threading.get_ident()
        try:
            cancel = getattr(app, "_cancel", None)
            if cancel is not None and hasattr(cancel, "clear"):
                # A "terminate" or click from before must not stop this new command
                # (only voice's handle cleared it; review 2026-11-22).
                cancel.clear()
            from .telegram_link import stopped
            if stopped():                        # his "stop" came before this one began
                return "Stopped."
            typed = self._typed_words(text) if self._unrestricted() else None
            said = typed.words if typed else text     # what Claude may see of his words
            if decided is None:
                try:
                    decided = app._decide_words(said)
                except Exception as e:
                    if delete_mode == "ask":
                        return self._ask_delete(text)
                    if delete_mode == "ahead":
                        decided = ("screen_task", {"goal": said})
                    else:
                        return str(e) or "I couldn't work that out."
                decided = self._unrefused(said, decided)
                if typed and decided[0] == "answer" and str(
                        (decided[1] or {}).get("text") or "").startswith(NO_PC_POWER):
                    what = self._pc_power_words(said)
                    return self._pc_power(what, True) if what else POWER_ALONE
            if delete_mode and self._needs_screen(decided):
                if delete_mode == "ask":
                    return self._ask_delete(text)
                decided, delete = ("screen_task", {"goal": said}), True
            delete = delete or bool(typed and delete_mode)
            if typed:
                decided = self._with_secrets(decided, typed)
            no = self._args_refusal(decided)
            if no:
                log.info("telegram: the decided arguments are refused")
                return no
            name, args = decided
            from . import redact
            private = name == "type_text" or names_secret(text) or redact.held(text)
            if private:
                # Never "telegram 'X' -> ..." for words that may be a password (the habit
                # builder reads those lines; jarvis.redact masks them anyway).
                log.info("telegram command -> %s (words not logged)", name)
            else:
                log.info("telegram %r -> %s %s", text, name, args)
            # What this command did, for the Telegram tap buttons (jarvis.tg_buttons,
            # design note: "show me some options based on whatever I last asked").
            if typed and typed.secrets:
                text_shown, args_shown = said, {}      # no button may carry a password
            else:
                text_shown, args_shown = text, args
            self.last_remote = {"text": text_shown, "tool": name, "args": args_shown, "ok": False,
                                "at": time.time()}
            if name == "ignore":
                return "I didn't get that as a command."
            tools = getattr(app, "tools", None)
            saved = {}
            if tools is not None:
                # Full access (design note): on-screen work and the eyes, the easier
                # tier ahead, his password into its box, sending email; deleting only
                # after his "allowed, allowed". Put back after the command.
                saved = {k: getattr(tools, k, None) for k in REMOTE_FLAGS}
                tools.screen_allowed = True
                tools.remote = True
                # Never for a voice note: a heard password is never typed (2026-12-04).
                tools.secrets_allowed = not getattr(_RUN, "heard", False)
                tools.email_allowed = True
                tools.delete_allowed = bool(delete)
                tools.heard = text if name != "steps" else None
                tools.typed = typed
            # The small agent asks for what a voice note didn't allow; typed words stay allowed ahead (messages 367, 373).
            ahead = not (args.get("small") and getattr(_RUN, "unsaid", False))
            try:
                result = app._run_decided(name, args, text, source="telegram",
                                          pre_allowed=ahead)
                if typed and name not in ("screen_task", "steps", "answer") and \
                        self._refused_by_kind(result, said):
                    # A fixed action's own never-list ("click Delete"): on screen instead.
                    result = app._run_decided("screen_task", {"goal": said}, text,
                                              source="telegram", pre_allowed=True)
            except Exception as e:
                from .tools import ToolError
                if isinstance(e, ToolError):
                    # selflearn counts this as a failed Telegram command (2026-11-27:
                    # a ToolError reply used to look like a success to it).
                    log.info("telegram: the command failed (ToolError)")
                    return str(e)
                raise
            finally:
                if tools is not None:
                    for k, v in saved.items():
                        setattr(tools, k, v)
            self._hold_box_words(text, decided, result)
            if getattr(app, "small", None) is not None and not private:    # "undo that" is about this one too (jarvis.again)
                from .app import written
                app.memory.note(said, f"{name} {written(getattr(result, 'question', result)) or 'done'}")
            from .tools import Confirm, Failed, Question
            if isinstance(result, Failed):
                log.info("telegram: the command failed (Failed)")
            else:
                self.last_remote["ok"] = not isinstance(result, (Confirm, Question))
            if isinstance(result, Confirm) and not ahead and result.ahead:
                return f"{result.question} Send it again with allowed, allowed."
            if isinstance(result, Confirm):
                # Still asking after every OK one command gets, or it is the wrong chat.
                return f"I stopped here and didn't do it: {result.question}"
            if isinstance(result, Question):
                return result.text
            # `remote` (jarvis.askpage): the answer is for his chat, only the plain text for logs.
            return str(getattr(result, "remote", None) or result or "Done.")
        finally:
            self._remote_tid = None
            app._busy.release()

    @staticmethod
    def _typed_words(text: str):
        """agent.Typed for his words: each secret in them as SECRET1, SECRET2, ..."""
        from .agent import Typed
        secrets, words = {}, text
        for v in typed_secrets(text):
            mark = f"SECRET{len(secrets) + 1}"
            words, n = re.subn(rf"(?<!\w){re.escape(v)}(?!\w)", mark, words)
            if n:
                secrets[mark] = v
        return Typed(words, text, secrets)

    @staticmethod
    def _with_secrets(decided: tuple, typed) -> tuple:
        """The real secrets back in what runs here on the PC (an email's body, a text to type);
        what goes on to an AI model keeps SECRET1 (the screen agent puts it in at the keys)."""
        name, args = decided
        if name == "steps":
            steps = [(s.get("tool"), s.get("args") or {}) if isinstance(s, dict) else tuple(s)
                     for s in (args or {}).get("steps", [])]
            return name, dict(args, steps=[AppHooks._with_secrets(s, typed) for s in steps])
        return name, args if name in _TO_A_MODEL else typed.fill(args or {})

    @staticmethod
    def _pc_power_words(text: str) -> str | None:
        """"shutdown" / "restart" for words pc_power doesn't take whole ("shut down the pc right
        away"); never with another part, a time or a condition in them, nor a question."""
        from .agent import typed_kinds
        if _LATER.search(text) or "system" not in typed_kinds(text)[0] or re.search(
                    r"\b(?:not|don'?t|never|log ?off|sign out)\b", text, re.I):
            return None
        return "restart" if re.search(r"\b(?:restart|reboot)\b", text, re.I) else "shutdown"

    @staticmethod
    def _refused_by_kind(result, text: str) -> bool:
        from .agent import is_refusal, typed_kinds
        return isinstance(result, str) and is_refusal(result) and bool(typed_kinds(text)[0])

    @staticmethod
    def _hold_box_words(text: str, decided: tuple, result) -> None:
        """Words he sent to be typed turned out to be aimed at a password, code or
        payment box (the typer refused that box): they may be a password, so they are
        held like one before the reply is built. A voice note's "Heard:" line then shows
        dots (join 2026-12-04, check finding M1). Nothing was typed, so they are held for
        this run only, whatever their shape (a phrase too, join check finding N1); only
        their password-like tokens ("Zebra9!x") stay held for good."""
        try:
            from . import redact, typer
            if typer.SECRET_BOX not in str(result or ""):
                return
            name, args = decided
            steps = [(name, args or {})]
            if name == "steps":
                steps = [((s.get("tool"), s.get("args") or {}) if isinstance(s, dict)
                          else (s[0], s[1] or {})) for s in (args or {}).get("steps", [])]
            words = [str(a.get("text") or "") for t, a in steps
                     if t == "type_text" and isinstance(a, dict)]
            if words:
                redact.hold(text, *words, run_only=True)
                toks = [t for w in words for t in secret_tokens(w)
                        if not _NAME_SHAPE.fullmatch(t.strip(_EDGE))]
                if toks:
                    redact.hold(*toks)
        except Exception:
            log.debug("telegram: couldn't hold the typed words", exc_info=True)

    def _remote_limited(self, text: str):
        """The 2026-11-20 phone rules (`[telegram_link] full_access = false`)."""
        app = self.app
        text = " ".join(str(text or "").split())[:300]
        if not text:
            return "Send me a command."
        if len(re.findall(r"\ballow(?:ed)?\b", text.lower())) >= 2:
            # A typed "allowed, allowed" never counts (design note).
            return PHONE_TIER
        if not app._busy.acquire(timeout=20.0):
            return "I'm busy with a command at the PC. Try again in a moment."
        # A password in the words is held before anything logs them (jarvis.redact), as
        # with full access. Typing it stays refused here, so no "send it as" reply.
        temp, _ = self._hold_secrets(text)
        try:
            try:
                name, args = app._decide_words(text)
            except Exception as e:
                return str(e) or "I couldn't work that out."
            from . import redact
            if name == "type_text" or names_secret(text) or redact.held(text):
                log.info("telegram command -> %s (words not logged)", name)
            else:
                log.info("telegram %r -> %s %s", text, name, args)
            if name == "ignore":
                return "I didn't get that as a command."
            # Steps come as (name, args) pairs or Claude's {"tool", "args"} dicts.
            names = {name} | ({(s.get("tool") if isinstance(s, dict) else s[0])
                               for s in args.get("steps", [])} if name == "steps"
                              else set())
            if names & PHONE_BLOCKED:
                return PHONE_NO
            from .agent import hard_request, is_refusal
            if hard_request(text):
                return ("I can't do that. Deleting, money, email, posting, passwords and "
                        "system changes are never done, from the phone or the PC.")
            tools = getattr(app, "tools", None)
            was = getattr(tools, "screen_allowed", True)
            if tools is not None:
                # A fixed action that fails never falls back to on-screen clicking from
                # the phone (he can't watch it or say "terminate").
                tools.screen_allowed = False
            try:
                result = app._run_decided(name, args, text, source="telegram",
                                          pre_allowed=False)
            except Exception as e:
                from .tools import ToolError
                if isinstance(e, ToolError):
                    return str(e)
                raise
            finally:
                if tools is not None:
                    tools.screen_allowed = was
            from .tools import Confirm, Question
            if isinstance(result, Confirm):
                return PHONE_TIER
            if isinstance(result, Question):
                return result.text
            out = str(getattr(result, "remote", None) or result or "Done.")
            return out if not is_refusal(out) else out
        finally:
            from . import redact
            redact.release(*temp)
            app._busy.release()
