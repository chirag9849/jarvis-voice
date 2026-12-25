"""The waiting list on disk (one SQLite file). It survives a restart of Jarvis or the PC.

download -> waiting -> working -> done | failed; the answer is sent once ("told").
Jarvis writes the first two steps and reads the result; the worker does the rest.
"""
from __future__ import annotations

import json
import sqlite3
import time
from contextlib import closing
from dataclasses import asdict
from pathlib import Path

from .classify import Item

MAX_TRIES = 3
RETRY_S = (60, 600)             # wait after the first and the second failed try
STUCK_S = 660                   # the worker is stopped after 600 s, so this one died


class Inbox:
    def __init__(self, path, clock=time.time):
        self.path, self.clock = Path(path), clock
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with self._db() as db:
            db.execute("CREATE TABLE IF NOT EXISTS items(id INTEGER PRIMARY KEY, msg TEXT UNIQUE, "
                       "chat INTEGER, item TEXT, data BLOB, state TEXT, tries INTEGER DEFAULT 0, "
                       "due REAL, say TEXT DEFAULT '', told INTEGER DEFAULT 0)")

    def _db(self):
        db = sqlite3.connect(self.path, timeout=15, isolation_level=None)
        db.execute("PRAGMA secure_delete=ON")       # filed or refused words don't stay in the file
        return closing(db)

    def add(self, chat: int, message_id: int, items: list[Item]) -> int:
        """How many were new: Telegram may hand over the same message twice."""
        new = 0
        with self._db() as db:
            for n, it in enumerate(items):
                state = "download" if it.kind == "file" else "waiting"
                new += db.execute("INSERT OR IGNORE INTO items(msg, chat, item, state, due) "
                                  "VALUES (?,?,?,?,?)", (f"{chat}:{message_id}:{n}", chat,
                                  json.dumps(asdict(it)), state, self.clock())).rowcount
        return new

    def _next(self, states: tuple[str, ...], then: str):
        """Take the oldest one that is due, so that nobody else takes it too."""
        now, marks = self.clock(), ",".join("?" * len(states))
        with self._db() as db:
            db.execute("BEGIN IMMEDIATE")
            row = db.execute(f"SELECT id, item, data, tries FROM items WHERE state IN ({marks}) AND "
                             "due<=? ORDER BY id LIMIT 1", (*states, now)).fetchone()
            if row:
                db.execute("UPDATE items SET state=?, tries=tries+1, due=? WHERE id=?",
                           (then, now + STUCK_S, row[0]))
            db.execute("COMMIT")
        return (row[0], Item(**json.loads(row[1])), row[2], row[3] + 1) if row else None

    def next_download(self):
        return self._next(("download",), "download")

    def downloaded(self, id: int, data: bytes) -> None:
        self._set(id, state="waiting", data=data, tries=0, due=self.clock())

    def take(self):
        """(id, item, data, try number) or None. One that a dead worker held comes back."""
        while got := self._next(("waiting", "working"), "working"):
            if got[3] <= MAX_TRIES:
                return got
            self.finish(got[0], "I couldn't save that one: it failed three times.", ok=False)
        return None

    def again(self, id: int, tries: int, state: str, why: str) -> None:
        """A failed try: later once more, or give up and say so."""
        if tries >= MAX_TRIES:
            self.finish(id, f"I couldn't save that one: {why}.", ok=False)
        else:
            self._set(id, state=state, due=self.clock() + RETRY_S[tries - 1])

    def finish(self, id: int, say: str, ok: bool = True) -> None:
        self._set(id, state="done" if ok else "failed", say=say, data=None)

    def fail_waiting(self, say: str) -> None:
        """Nothing can file them (the worker doesn't start): say so instead of waiting for ever."""
        with self._db() as db:
            db.execute("UPDATE items SET state='failed', say=?, data=NULL WHERE state='waiting'", (say,))

    def work_waiting(self) -> bool:
        with self._db() as db:
            return db.execute("SELECT 1 FROM items WHERE state IN ('waiting','working') AND due<=? "
                              "LIMIT 1", (self.clock(),)).fetchone() is not None

    def untold(self) -> list[tuple[int, int, str]]:
        with self._db() as db:
            return db.execute("SELECT id, chat, say FROM items WHERE state IN ('done','failed') AND "
                              "told=0 ORDER BY id").fetchall()

    def told(self, id: int) -> None:
        """Answered. The words are dropped; the row stays, so the same message isn't filed twice."""
        self._set(id, told=1, item="{}", say="")

    def _set(self, id: int, **values) -> None:
        cols = ", ".join(f"{k}=?" for k in values)
        with self._db() as db:
            db.execute(f"UPDATE items SET {cols} WHERE id=?", (*values.values(), id))
