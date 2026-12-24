"""Friend mode: one-PC activation, and the hourly signed check that works as the kill switch.

On only where activation_public.json and invite.json sit in the suite folder. Activating sends two things, once:
the 8-character PIN (XXXX-XXXX) and a SHA-256 hash of this PC's ID. The answer is a signed token (kind "suite-activation"). After
that, about once an hour, /check sends the invite id from the token, the same hash and a random number. The signed
answer (kind "suite-check") says active, cancelled or unknown.

The parts run while the newest signed proof (an "active" answer, or the token itself at the start) is no older than
3 days. "cancelled" blocks at once and stays until a new PIN. Anything else neither renews nor blocks. Blocked means
the parts are switched off; nothing is deleted.

Same rules as Relay's PC side (activation.py); only the kinds, the file names and the World layer differ.
"""
from __future__ import annotations

import contextlib
import json
import os
import re
import secrets
import time
from datetime import datetime, timezone

from . import signing
from .layout import TRIES as FILE_TRIES, TRY_WAIT_S, Layout, plain
from .world import NetworkError, World, pc_hash

RECEIPT_NAME = "activation.json"
LOCK_NAME = "activation.lock"
KIND_ACTIVATION = "suite-activation"
KIND_CHECK = "suite-check"
LEASE_DAYS = 3
LEASE_S = LEASE_DAYS * 24 * 3600
CHECK_EVERY_S = 3600
CHECK_RETRY_S = 600
LAPSED_RETRY_S = 60
FUTURE_SLACK_S = 24 * 3600
SEEN_STEP_S = 600
CHECK_TIMEOUT_S = 10
SHORT_TIMEOUT_S = 5
ACTIVATE_TIMEOUT_S = 30
MAX_REPLY = 64 * 1024
TRIES = 3
# The PIN's shape, as in the invite service's pin.js: 8 characters from 31 that cannot be mistaken for each other
# (no 0/O, no 1/I/L), shown XXXX-XXXX, typed in any case, with or without the hyphen or spaces.
PIN_ALPHABET = "23456789ABCDEFGHJKMNPQRSTUVWXYZ"
PIN_LENGTH = 8
PIN_RE = re.compile(f"[{PIN_ALPHABET}]{{{PIN_LENGTH}}}")
PIN_SEPARATORS = re.compile("[\\s\\-\u2010-\u2015\u2212\u200b-\u200d\u2060\ufeff]")
PIN_LOOK_ALIKE = re.compile("[01IOL]")


def normalize_pin(text) -> str | None:
    """The 8 characters in capitals, or None when the text is not a PIN."""
    if not isinstance(text, str) or len(text) > 64:
        return None
    pin = PIN_SEPARATORS.sub("", text).upper()
    return pin if PIN_RE.fullmatch(pin) else None


def pin_help(text) -> str:
    """What to say about a typed line that is not a PIN."""
    bare = PIN_SEPARATORS.sub("", text if isinstance(text, str) else "").upper()
    if PIN_LOOK_ALIKE.search(bare):
        return "A PIN never uses 0, O, 1, I or L. Check those characters against your PIN. Nothing was sent."
    return "A PIN is 8 letters and digits, like ABCD-2345. Nothing was sent."


# A certificate that cannot be checked is not "no internet": the network itself stands in the way
INSPECTED = ("This network gets in the way of secure connections (some college, office and public Wi-Fi does), so "
             "Nova stopped there. Use another network, such as a phone hotspot, and try again.")


class FileBusy(OSError):
    """The activation file is there but Windows would not let it be read or replaced (another program holds it).
    Never the same as "not activated": a busy file must not switch the parts off."""


class ActivationError(Exception):
    """The message is plain words for the person. retry: typing the PIN again may help."""

    def __init__(self, message: str, retry: bool = False):
        super().__init__(message)
        self.retry = retry


def _epoch(text) -> float | None:
    try:
        when = datetime.fromisoformat(text)
    except (TypeError, ValueError):
        return None
    return (when if when.tzinfo else when.replace(tzinfo=timezone.utc)).timestamp()


def _is_time(value) -> bool:
    return isinstance(value, (int, float)) and not isinstance(value, bool)


class Access:
    """Reads and writes this PC's activation record. In open mode (policy None) every question is answered "off"."""

    def __init__(self, layout: Layout, world: World, policy: dict | None):
        self.layout = layout
        self.world = world
        self.policy = policy
        self.data = layout.data

    # ---- the record on disk
    @contextlib.contextmanager
    def _lock(self):
        self.data.mkdir(parents=True, exist_ok=True)
        path = self.data / LOCK_NAME
        for attempt in range(300):
            try:
                handle = os.open(path, os.O_CREAT | os.O_EXCL | os.O_WRONLY)
                break
            except FileExistsError:
                with contextlib.suppress(OSError):
                    if time.time() - path.stat().st_mtime > 30:        # a crashed writer left it
                        path.unlink()
                time.sleep(0.01)
        else:
            raise OSError("The activation file is busy.")
        os.close(handle)
        try:
            yield
        finally:
            with contextlib.suppress(OSError):
                path.unlink()

    def _read(self) -> dict | None:
        """The record, or None when there is none (or it is damaged). A file Windows holds for a moment (the window's
        poll, an antivirus, the hourly check) is tried again for about two seconds, then raises FileBusy: a short
        failed read must never look like "not activated"."""
        path = self.data / RECEIPT_NAME
        for _ in range(FILE_TRIES):
            try:
                record = json.loads(path.read_text(encoding="utf-8"))
                break
            except PermissionError:
                time.sleep(TRY_WAIT_S)
            except (OSError, ValueError):
                return None
        else:
            raise FileBusy(f"{path} is held by another program")
        return record if isinstance(record, dict) else None

    def _write(self, record: dict) -> None:
        """Whole file or nothing; the move is tried again while Windows holds the file for a reader."""
        temp = self.data / (RECEIPT_NAME + ".tmp")
        temp.write_text(json.dumps(record), encoding="utf-8")
        for attempt in range(FILE_TRIES):
            try:
                os.replace(temp, self.data / RECEIPT_NAME)
                return
            except PermissionError:
                if attempt == FILE_TRIES - 1:
                    with contextlib.suppress(OSError):
                        temp.unlink()
                    raise
                time.sleep(TRY_WAIT_S)

    def _change(self, edit) -> bool:
        """Read, edit and save under the lock, so that no writer undoes another one (a cancel above all)."""
        with self._lock():
            record = self._read()
            if record is None or not edit(record):
                return False
            self._write(record)
            return True

    # ---- the signed messages
    def _pc(self) -> str:
        return pc_hash(self.world)

    def token_body(self, message, pc: str) -> dict | None:
        body = signing.signed_body(self.policy, message)
        if (body is None or body.get("kind") != KIND_ACTIVATION or body.get("v") != 1 or body.get("pc") != pc
                or not isinstance(body.get("invite"), str) or _epoch(body.get("at")) is None):
            return None
        return body

    def check_body(self, message, token: dict) -> dict | None:
        body = signing.signed_body(self.policy, message)
        if (body is None or body.get("v") != 1 or body.get("kind") != KIND_CHECK or body.get("pc") != token["pc"]
                or body.get("invite") != token["invite"]):
            return None
        return body

    # ---- is Nova allowed to run?
    def _evaluate(self, record: dict, pc: str, now: float) -> str:
        token = self.token_body(record, pc)
        if token is None:
            return "not_activated"
        if "cancelled" in record:
            return "cancelled"
        proofs = [_epoch(token["at"])]
        reply = self.check_body(record.get("proof"), token)
        if reply and reply.get("state") == "active":
            proofs.append(_epoch(reply.get("at")))
        usable = [at for at in proofs if at is not None and at <= now + FUTURE_SLACK_S]
        if not usable or now - max(usable) > LEASE_S:
            return "lapsed"
        seen = record.get("seen")
        if _is_time(seen) and now < seen - FUTURE_SLACK_S:      # the clock was turned back
            return "lapsed"
        return "ok"

    def _remember_time(self, record: dict, now: float) -> None:
        seen = record.get("seen")
        if _is_time(seen) and now <= seen + SEEN_STEP_S:
            return

        def edit(current):
            if _is_time(current.get("seen")) and now <= current["seen"]:
                return False
            current["seen"] = now
            return True

        with contextlib.suppress(OSError):
            self._change(edit)

    def _look(self) -> tuple[str, dict | None]:
        """(state, record). Never touches the network. Anything unexpected means not activated (fail closed)."""
        if self.policy is None:
            return "off", None
        try:
            record = self._read()
            if record is None:
                return "not_activated", None
            now = self.world.now()
            state = self._evaluate(record, self._pc(), now)
        except FileBusy:
            return "busy", None
        except Exception:
            return "not_activated", None
        if state in ("ok", "lapsed"):
            self._remember_time(record, now)
        return state, record

    def status(self) -> str:
        """off (open mode: no check at all), ok, not_activated, cancelled, lapsed, or busy (the file could not be
        read just now: nothing may start, and nothing running is stopped for it)."""
        return self._look()[0]

    def message_for(self, state: str) -> str:
        if state == "cancelled":
            return ("Access for this PC has been cancelled, so Nova is switched off. Nothing of yours was "
                    "deleted. If you are given a new PIN, open Nova and activate it again.")
        if state == "lapsed":
            return (f"Nova could not confirm your access for {LEASE_DAYS} days, so it is switched off for now. "
                    "Connect to the internet: it checks again by itself. If this stays, check this PC's date and "
                    "time.")
        if state == "busy":
            return ("Nova could not read its activation file just now (another program holds it). Nothing was "
                    "switched off. Try again in a moment.")
        return "Nova is not activated on this PC. Open Nova and type your PIN (8 characters, like ABCD-2345)."

    def block_message(self) -> str | None:
        """None when the parts may run, otherwise why not."""
        state = self.status()
        return None if state in ("off", "ok") else self.message_for(state)

    # ---- the network
    def _post(self, name: str, body: dict, timeout: float):
        return self.world.http("POST", signing.route(self.policy, name), json.dumps(body).encode("utf-8"),
                               {"Content-Type": "application/json", "User-Agent": "Suite-Activate/1"},
                               timeout=timeout, max_bytes=MAX_REPLY)

    def activate(self, pin: str) -> None:
        """Send the PIN once, check the signed answer and save it in place of any older record (a cancelled one
        included). Nothing is written unless the answer checks out."""
        if self.policy is None:
            raise ActivationError("This copy of Nova needs no activation.")
        typed = pin
        pin = normalize_pin(typed)
        if pin is None:
            raise ActivationError(pin_help(typed), retry=True)
        try:
            pc = self._pc()
        except (OSError, ImportError):
            raise ActivationError("This PC gave no ID, so Nova cannot be activated.") from None
        try:
            body = {"pin": pin, "pc": pc}
            platform = self.world.platform()
            if platform in ("windows", "mac"):      # rule 90: the service keeps it, so updates are for this kind of PC
                body["platform"] = platform
            reply = self._post("activate", body, ACTIVATE_TIMEOUT_S)
        except NetworkError as err:
            raise ActivationError(INSPECTED if err.cert_failed else "Could not reach the activation service. Check "
                                  "your internet connection and try again.") from None
        if reply.status != 200:
            try:
                words = plain(json.loads(reply.body).get("error"))
            except (ValueError, AttributeError):
                words = ""
            raise ActivationError(words or "The activation service is not ready. Try again later, or tell the "
                                           "person who invited you.", retry=reply.status == 403)
        try:
            answer = json.loads(reply.body)
        except ValueError:
            answer = None
        if self.token_body(answer, pc) is None:
            raise ActivationError("The activation service sent an answer that does not check out, so nothing was "
                                  "saved. Tell the person who invited you.")
        now = self.world.now()
        try:
            with self._lock():
                self._write({"payload": answer["payload"], "sig": answer["sig"], "seen": now, "ok_at": now,
                             "tried_at": now})
        except OSError as err:
            raise ActivationError(f"The activation could not be saved in {self.data}: {err.strerror or 'access was refused'}. Close "
                                  "other Nova windows and try again.") from None

    def run_check(self, timeout: float = CHECK_TIMEOUT_S) -> bool:
        """Ask the service once. Only a signed answer to this very question changes anything: "active" renews and
        "cancelled" blocks. Returns True when an answer came and counted. Never raises."""
        if self.policy is None:
            return False
        try:
            record = self._read()
            if record is None or "cancelled" in record:
                return False
            token = self.token_body(record, self._pc())
            if token is None:
                return False
            nonce = secrets.token_hex(16)
            reply = self._post("check", {"invite": token["invite"], "pc": token["pc"], "nonce": nonce}, timeout)
            if reply.status != 200:
                return False
            answer = json.loads(reply.body)
            body = self.check_body(answer, token)
            if body is None or body.get("nonce") != nonce:
                return False
            kept = {"payload": answer["payload"], "sig": answer["sig"]}
            asked = []

            def edit(current):
                if current.get("payload") != record["payload"] or "cancelled" in current:
                    return False                            # activated again meanwhile, or already cancelled
                now = self.world.now()
                at = _epoch(body.get("at"))
                if body.get("state") == "cancelled":        # the random number proves it is fresh, whatever its date
                    current["cancelled"] = kept
                elif body.get("state") == "active" and at is not None and at <= now + FUTURE_SLACK_S:
                    current.update(proof=kept, ok_at=now, seen=now)
                else:
                    return False
                asked.append(True)
                return True

            self._change(edit)
            return bool(asked)
        except Exception:        # no network, a damaged answer, a busy file: neither renew nor block
            return False

    def refresh_if_lapsed(self) -> None:
        if self.status() == "lapsed":
            self.run_check(SHORT_TIMEOUT_S)

    # ---- what the last check said about newer packs
    def offered_pack(self) -> dict:
        """The newest pack ({"version", maybe "label"}) named by the last signed check answer for this PC, or {}."""
        if self.policy is None:
            return {}
        try:
            record = self._read()
            if record is None or "cancelled" in record:
                return {}
            token = self.token_body(record, self._pc())
            reply = self.check_body(record.get("proof"), token) if token else None
            pack = reply.get("pack") if reply and reply.get("state") == "active" else None
            return pack if isinstance(pack, dict) else {}
        except Exception:
            return {}

    def token(self) -> dict | None:
        """This PC's activation token (invite, pc, at), or None."""
        if self.policy is None:
            return None
        try:
            return self.token_body(self._read(), self._pc())
        except Exception:
            return None


NOTICE = (
    "Once activated, Nova checks with the invite server about once an hour.",
    "It sends only your invite id, a scrambled ID of this PC and a random number.",
    "The person who invited you can switch your access off.",
    f"If Nova cannot check for {LEASE_DAYS} days (for example with no internet), it switches off until it can.",
    "With the check it sends daily use counts for the apps you installed: numbers only, such as commands per day.",
    "Never what you said or typed, no titles, no file names. See or stop them: python -m suite usage (or usage off).",
)


def interactive_activate(access: Access, ask, say) -> int:
    """The PIN dialogue for a console. ask(prompt) returns the typed line or None. 0 when the PC is activated."""
    if access.policy is None:
        say("This copy of Nova needs no activation.")
        return 0
    for line in NOTICE:
        say(line)
    state = access.status()
    if state in ("ok", "lapsed"):
        access.run_check(SHORT_TIMEOUT_S)
        state = access.status()
    if state == "busy":
        say(access.message_for(state))
        return 1
    if state == "ok":
        say("Nova is already activated on this PC. No PIN needed.")
        return 0
    if state == "cancelled":
        say("Access for this PC was cancelled. If you were given a new PIN, type it now.")
    elif state == "lapsed":
        say("Nova could not confirm your access. Check your internet connection and this PC's date and time.")
    say("Use your PIN, 8 characters like ABCD-2345 (a new install: the same PIN you downloaded Nova with).")
    for left in range(TRIES - 1, -1, -1):
        pin = ask("Type your PIN (small letters and the hyphen are fine), then press Enter:")
        if pin is None:
            say("No PIN was typed.")
            return 1
        try:
            access.activate(pin.strip())
        except ActivationError as err:
            say(str(err))
            if not err.retry or not left:
                return 1
            continue
        say("Nova is now activated on this PC.")
        if access.status() != "ok":
            say("But this PC's date and time look wrong. Set them right and Nova will confirm itself.")
        return 0
    return 1
