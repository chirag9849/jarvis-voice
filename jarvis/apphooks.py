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

log = logging.getLogger("jarvis.hooks")

# From the phone (Telegram). Changed 2026-11-20 18:14 (owner: "it didn't even open
# Spotify from my phone. It should be able to do that. and other such commands too"):
# every ordinary command works, like a spoken one (each plan's own checks apply). Still
# never: either safety tier (a Confirm is refused, a typed "allowed, allowed" never
# counts, hard-tier plans refuse themselves), and the few things that need him at the
# PC: the on-screen agent and numbered clicks (he can't watch or "terminate" them),
# dictation (the mic), shutting Jarvis down (only his PC or sign-in starts it again).
PHONE_BLOCKED = {"screen_task", "labels", "like", "dictate", "jarvis_shutdown"}
PHONE_ACTIONS: set = set()        # kept for old callers; the block list decides now
PHONE_APP_CONTROL: set = set()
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
                "delete_allowed", "heard")
DELETE_MOVED = ("The window in front changed since you asked, so I didn't delete anything. "
                "Send the delete again.")
ASK_PW_FORM = ("I couldn't tell which word is the password, so I did nothing. Send it as: "
               "type my password X")
NO_SECRET_OUT = "I never put a password or code in a message, email or search."
# The PC itself from Telegram (design note: "Yes, after allowed allowed"): shut down
# or restart only after his typed "allowed, allowed" (in the command, or a reply within
# DELETE_WAIT_S); cancelling needs no OK. Voice still refuses (commands.RULES).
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

# Words that name a password or code (review 2026-11-22: "pw" too).
_NAMES_SECRET = re.compile(r"\b(?:passwords?|pass\s?codes?|passwd|pwd|pw|otp|one[- ]time "
                           r"(?:password|code|pin)|2fa|verification code|security code|"
                           r"login code|sign[- ]?in code|(?:my|the|your|this) pin|"
                           r"pin (?:is|code|number))\b", re.I)
_EDGE = "\"'“”‘’()[]{}<>.,;:!?-"
_EMAILISH = re.compile(r"^[^@\s]+@[^@\s]+\.[a-z]{2,}$|^(?:https?://|www\.)", re.I)


def names_secret(text: str) -> bool:
    """Do the words name a password or a sign-in code?"""
    return bool(_NAMES_SECRET.search(text or ""))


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
                         color: str | None = None) -> None:
        """Shown now and held until his key press or click; a new command's box replaces
        it (he is at the PC then anyway)."""
        app = self.app
        if getattr(app, "_stopping", False) or not text:
            return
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
            app._forward_away(text)
            app.overlay.message(text, status=status, error=warn,
                                full=len(text) > 160 or "\n" in text)
            app.hold_until_input()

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
                plan = self.app._plan_for(step[0], step[1])
                labels.append(plan.label or step[0])
            return name, args, "  ·  then  ".join(labels)
        plan = self.app._plan_for(name, args)
        return name, args, plan.ask or plan.label or name

    def run_command(self, text: str, source: str = "routine", pre_allowed: bool = False):
        if source == "telegram":
            return self._remote(text)
        return self.app._run_nested(text, source=source, pre_allowed=pre_allowed)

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

    def _remote(self, text: str):
        """A command typed in his Telegram chat (jarvis.telegram_link). Refused words are
        refused before anything is held or logged; a password in the words is held
        before anything runs (jarvis.redact); the reply never shows it."""
        if not self._full_access():
            return self._remote_limited(text)
        from . import redact
        from .agent import allowed_ahead, confirms, remote_refusal
        text = " ".join(str(text or "").split())[:300]
        if not text:
            return "Send me a command."
        power = None if confirms(text) else pc_power(allowed_ahead(text) or text)
        if power:
            had = self._pending_delete
            self._pending_delete = None
            note = (DELETE_NO + "\n") if had and had.get("kind") != "power" else ""
            return note + self._pc_power(power, bool(allowed_ahead(text)))
        if not confirms(text) and remote_refusal(allowed_ahead(text) or text):
            had, self._pending_delete = self._pending_delete is not None, None
            log.info("telegram: refused before running")
            return (DELETE_NO + "\n" if had else "") + PHONE_NEVER
        temp, problem = self._hold_secrets(allowed_ahead(text) or text)
        if problem:
            self._pending_delete = None
            return problem
        try:
            out = self._remote_inner(text)
        finally:
            redact.release(*temp)
        if isinstance(out, str):
            out = redact.mask(out)
        return out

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
            if names_secret(text):
                toks = secret_tokens(text)
                if not toks:
                    return [], ASK_PW_FORM
                redact.hold(text, *toks)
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
        from .agent import hard_kinds, remote_refusal
        no = remote_refusal(text)
        if no:
            log.info("telegram: refused (%s)", no)
            return PHONE_NEVER
        kinds = hard_kinds(text)
        if "delete" in kinds:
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
        from .agent import HARD_MSG, NO_SEND_MSG, hard_kinds, remote_refusal
        name, args = decided
        said = str((args or {}).get("text") or "") if name == "answer" else ""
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
            if decided is None:
                try:
                    decided = app._decide_words(text)
                except Exception as e:
                    if delete_mode == "ask":
                        return self._ask_delete(text)
                    if delete_mode == "ahead":
                        decided = ("screen_task", {"goal": text})
                    else:
                        return str(e) or "I couldn't work that out."
                decided = self._unrefused(text, decided)
            if delete_mode and self._needs_screen(decided):
                if delete_mode == "ask":
                    return self._ask_delete(text)
                decided, delete = ("screen_task", {"goal": text}), True
            no = self._args_refusal(decided)
            if no:
                log.info("telegram: the decided arguments are refused")
                return no
            name, args = decided
            from . import redact
            if name == "type_text" or redact.held(text):
                # Never "telegram 'X' -> ..." for words that may be a password (the habit
                # builder reads those lines; jarvis.redact masks them anyway).
                log.info("telegram command -> %s (words not logged)", name)
            else:
                log.info("telegram %r -> %s %s", text, name, args)
            # What this command did, for the Telegram tap buttons (jarvis.tg_buttons,
            # design note: "show me some options based on whatever I last asked").
            self.last_remote = {"text": text, "tool": name, "args": args, "ok": False,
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
                tools.secrets_allowed = True
                tools.email_allowed = True
                tools.delete_allowed = bool(delete)
                tools.heard = text if name != "steps" else None
            try:
                result = app._run_decided(name, args, text, source="telegram",
                                          pre_allowed=True)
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
            from .tools import Confirm, Failed, Question
            if isinstance(result, Failed):
                log.info("telegram: the command failed (Failed)")
            else:
                self.last_remote["ok"] = not isinstance(result, (Confirm, Question))
            if isinstance(result, Confirm):
                # Still asking after every OK one command gets (PRE_ALLOWED_MAX).
                return ("That needed more OKs than one command gets, so I stopped before: "
                        f"{result.question}")
            if isinstance(result, Question):
                return result.text
            return str(result or "Done.")
        finally:
            self._remote_tid = None
            app._busy.release()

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
        try:
            try:
                name, args = app._decide_words(text)
            except Exception as e:
                return str(e) or "I couldn't work that out."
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
            out = str(result or "Done.")
            return out if not is_refusal(out) else out
        finally:
            app._busy.release()
