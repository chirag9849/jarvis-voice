"""The Jarvis side: the only part telegram_link.py talks to. Standard library only."""
from __future__ import annotations

import dataclasses
import logging
import os
import secrets
import subprocess
import time
from pathlib import Path
from typing import Callable

from .classify import _SAVE, Decision, Item, classify
from .inbox import Inbox

log = logging.getLogger("jarvis.telegram")
ASK_TTL_S = 1800                # a question's buttons work for 30 minutes, once
PREFIX = "p2b:"
WORKER_MAX_S = 600              # loading its packages from a cold disk took 3 minutes once
FORWARDED = ("forward_origin", "forward_from", "forward_from_chat", "forward_sender_name",
             "forward_date", "forward_signature", "via_bot", "is_automatic_forward")
NOT_FILEABLE = "Second Brain only takes PDFs, photos and plain text files."
DIDNT_START = "I couldn't save that one: Second Brain's saving didn't start."
LATE_ASK = "That reached me too late to run. Save it?"


def _wants_save(msg: dict) -> bool:
    """A photo or document captioned "save"."""
    return bool(_SAVE.match(str(msg.get("caption") or "").strip()))


class PhoneToBrain:
    def __init__(self, inbox: Inbox, *, reply: Callable, download: Callable[[str], bytes],
                 start_worker: Callable, clock=time.monotonic):
        """reply(chat, text, markup) queues an answer; download(file_id) gives the bytes;
        start_worker() starts the worker process and returns it (poll(), kill())."""
        self.inbox, self.reply, self.download = inbox, reply, download
        self.start_worker, self.clock = start_worker, clock
        # Kept in memory only: a question may hold words that aren't meant for the disk.
        self._asked: dict[str, tuple[float, int, int, Decision, str]] = {}
        self._worker, self._since = None, 0.0
        self._fails, self._not_before = 0, 0.0

    def take(self, msg: dict, late: bool = False) -> bool:
        """`msg` is from his own chat. True: dealt with here, never run it. False: not for
        Second Brain, carry on as before (an order, a file for Downloads\\Phone, a video...).
        `late`: its age says it may no longer be run. Sharing still counts, an order doesn't."""
        forwarded = any(msg.get(k) for k in FORWARDED)
        d = classify(msg)
        chat, mid = msg["chat"]["id"], int(msg.get("message_id") or 0)
        if (msg.get("photo") or msg.get("document")) and not forwarded \
                and not (late and d.kind == "save" and _wants_save(msg)):
            return False                                    # Downloads\Phone, as before
        if d.kind == "save":
            self._add(chat, mid, d.items)
            return True
        text = str(msg.get("text") or "").strip()
        if d.kind == "ask" and text and not forwarded and (d.items or d.why == "other kind of address"):
            if late and d.items:
                d = dataclasses.replace(d, can_run=False, say=LATE_ASK)
            self.reply(chat, d.say, self._buttons(chat, mid, d, text, "Save it"))
            return True
        return False

    def after_file(self, msg: dict) -> tuple[str, dict | None]:
        """A photo or document just saved in Downloads\\Phone: (a line for that reply, its button).
        Captioned "save" it is filed too; else one tap does it."""
        wanted = _wants_save(msg)
        d = classify(msg)
        if d.kind != "save":
            return (NOT_FILEABLE if wanted else ""), None
        chat, mid = msg["chat"]["id"], int(msg.get("message_id") or 0)
        if wanted:
            self._add(chat, mid, d.items)
            return "Saving it to Second Brain too.", None
        return "", self._buttons(chat, mid, d, "", "Save to Second Brain")

    def _add(self, chat: int, mid: int, items: list[Item]) -> None:
        for it in items:
            if it.kind == "file" and _SAVE.match(it.text):
                it.text = _SAVE.sub("", it.text, count=1).lstrip(" \t:,-\r\n")
        self.inbox.add(chat, mid, items)

    def _buttons(self, chat: int, mid: int, d: Decision, text: str, save: str) -> dict | None:
        now = self.clock()
        self._asked = {k: v for k, v in list(self._asked.items()) if now - v[0] < ASK_TTL_S}
        row, key = [], secrets.token_hex(6)
        if d.items:
            row.append({"text": save, "callback_data": f"{PREFIX}save:{key}"})
        if d.can_run:
            row.append({"text": "It's an order", "callback_data": f"{PREFIX}run:{key}"})
        if not row:
            return None
        self._asked[key] = (now, chat, mid, d, text)
        if text:
            row.append({"text": "Neither", "callback_data": f"{PREFIX}no:{key}"})
        return {"inline_keyboard": [row]}

    def on_tap(self, chat: int, data: str) -> tuple[str, str]:
        """(short answer for the tap, words to run as a tapped order or "")."""
        what, _, key = data[len(PREFIX):].partition(":")
        at, asked_chat, mid, d, text = self._asked.pop(key, (0.0, None, 0, None, ""))
        if d is None or asked_chat != chat or self.clock() - at >= ASK_TTL_S:
            return "That question has expired. Send it again.", ""
        if what == "save" and d.items:
            self._add(chat, mid, d.items)
            return "Saving it.", ""
        if what == "run" and d.can_run:
            return "", text
        return "Left alone.", ""

    def tick(self) -> None:
        """Every second or two, on its own thread (a big file takes a while to download)."""
        if got := self.inbox.next_download():
            id, item, _, tries = got
            try:
                self.inbox.downloaded(id, self.download(item.file_id))
            except Exception as e:
                self.inbox.again(id, tries, "download", "the file didn't arrive from Telegram")
                log.info("telegram: a file for Second Brain didn't download (%s)", type(e).__name__)
        if self._worker is not None:
            code = self._worker.poll()
            if code is None:
                if self.clock() - self._since > WORKER_MAX_S:
                    self._worker.kill()                 # a file that hangs its reader
            else:
                self._worker = None
                self._ended(code == 0)
        if self._worker is None and self.clock() >= self._not_before and self.inbox.work_waiting():
            try:
                self._worker, self._since = self.start_worker(), self.clock()
            except OSError:
                self._ended(False)
        for id, chat, say in self.inbox.untold():
            self.inbox.told(id)                 # first: an answer is never sent twice
            self.reply(chat, say, None)

    def _ended(self, well: bool) -> None:
        """A worker that fails is not started again at once, and not for ever."""
        if well:
            self._fails = 0
            return
        self._fails += 1
        self._not_before = self.clock() + 60 * self._fails
        log.info("telegram: the Second Brain worker failed (%d)", self._fails)
        if self._fails >= 3:
            self.inbox.fail_waiting(DIDNT_START)
            self._fails = 0


def worker_starter(second_brain: Path, inbox_file: Path, vault: Path) -> Callable:
    """The real start_worker: a fixed command, no window, without Jarvis's own secrets
    (Second Brain reads its Claude key from the Windows settings itself)."""
    here = Path(__file__).resolve().parents[2]
    cmd = [str(second_brain / ".venv" / "Scripts" / "python.exe"), "-m", "jarvis.phone_brain.worker",
           str(inbox_file), str(vault)]

    def start():
        env = {k: v for k, v in os.environ.items()
               if not any(w in k.upper() for w in ("TOKEN", "KEY", "SECRET", "PASSWORD"))}
        env["SECOND_BRAIN_HOME"] = str(second_brain)
        return subprocess.Popen(cmd, cwd=here, env=env, stdin=subprocess.DEVNULL,
                                stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    return start


def build(cfg: dict | None, reply: Callable, download: Callable) -> PhoneToBrain | None:
    """`cfg` is Jarvis's [second_brain]. None when Second Brain isn't on this PC."""
    cfg = cfg or {}
    if not cfg.get("enabled", True) or not cfg.get("dir"):
        return None
    home = Path(str(cfg["dir"]))
    if not ((home / ".venv" / "Scripts" / "python.exe").is_file()
            and (home / "secondbrain" / "store.py").is_file()):
        return None
    from ..config import DATA_DIR
    inbox = Inbox(DATA_DIR / "phone_inbox.db")
    return PhoneToBrain(inbox, reply=reply, download=download,
                        start_worker=worker_starter(home, inbox.path, home / "vault"))
