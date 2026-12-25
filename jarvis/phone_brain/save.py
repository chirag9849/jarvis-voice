"""File one shared item as a Second Brain note, through Second Brain's own Vault, so the
file format, the topics and the search index are the ones it already uses.

Text from a page, a file or a message is only ever stored and summarised. Nothing here can
start a program, run a command or send anything.
"""
from __future__ import annotations

import hashlib
import json
import os
import re
import sqlite3
import sys
from contextlib import closing
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Callable
from urllib.parse import urlsplit

from . import links
from .classify import Item

FILES = "Phone files"           # the PDF or photo itself, inside the vault folder
LEDGER = ".phone.json"          # what was saved before: fingerprint -> note id
MIN_WORDS = 40                  # shorter than this is its own summary
MAX_CHARS = 100_000             # about 40 pages of text in one note
LOCK_S = 30.0                   # how long to wait while the app writes its index


class Again(Exception):
    """Failed for a reason that may pass (no network): try later."""


@dataclass
class Saved:
    status: str                 # "saved" | "duplicate" | "refused"
    say: str                    # the answer for his phone
    title: str = ""
    path: Path | None = None


@dataclass
class Tools:
    """What needs Second Brain's Python packages or a paid call. The worker fills it in."""
    read_pdf: Callable[[bytes], str]                # "" when the PDF holds no text
    read_picture: Callable[[bytes], str]            # the words in the picture
    summarise: Callable[[str, str], dict | str | None] = lambda title, text: None  # a str: why not
    fetch: Callable = links.fetch
    read_article: Callable | None = None            # default: Second Brain's reader
    gate: object = None                             # default: Second Brain's block list
    topics: list[str] = field(default_factory=list)


def _second_brain():
    """Second Brain's own modules, from the folder Jarvis names (SECOND_BRAIN_HOME)."""
    home = os.environ["SECOND_BRAIN_HOME"]
    if home not in sys.path:
        sys.path.insert(0, home)
    from secondbrain import privacy, reader, store
    return store, reader, privacy


def file_type(data: bytes) -> str:
    """By the bytes, never by the name: "pdf", "jpg", "png", "webp", "txt" or ""."""
    if data.startswith(b"%PDF-"):
        return "pdf"
    if data.startswith(b"\xff\xd8\xff"):
        return "jpg"
    if data.startswith(b"\x89PNG\r\n\x1a\n"):
        return "png"
    if data[:4] == b"RIFF" and data[8:12] == b"WEBP":
        return "webp"
    try:
        text = data.decode("utf-8-sig")
    except UnicodeDecodeError:
        return ""
    return "txt" if text.strip() and not re.search(r"[\x00-\x08\x0e-\x1f]", text) else ""


def _first_line(text: str) -> str:
    line = next((" ".join(x.split()) for x in text.splitlines() if re.search(r"\w", x)), "")
    return line if len(line) <= 80 else line[:80].rsplit(" ", 1)[0] + "..."


def _name_words(name: str) -> str:
    return " ".join(re.split(r"[\s_]+", re.sub(r"(?i)\.(pdf|jpe?g|png|webp|txt|md)$", "", name))).strip()


class _Filing:
    def __init__(self, vault_folder, tools: Tools):
        self.root, self.tools = Path(vault_folder), tools
        self.store, self.reader, self.privacy = _second_brain()
        self.gate = tools.gate or self.privacy.Privacy()
        self.vault = self.store.Vault(self.root, tools.topics)
        try:
            self.seen = json.loads((self.root / LEDGER).read_text(encoding="utf-8"))
        except (OSError, ValueError):
            self.seen = {}

    def known(self, *keys: str):
        """The note an earlier share of the same thing made, if he hasn't deleted it."""
        for k in keys:
            note = self.vault.get(self.seen[k]) if k in self.seen else None
            if note:
                return note
        return None

    def secret(self, *texts: str) -> str:
        for t in texts:
            v = self.gate.check_text(t)
            if not v.allowed:
                return v.reason
        return ""

    def write(self, keys: list[str], *, title: str, text: str, caption: str = "", url: str = "",
              source: str, summarise: bool = True, extra: str = "") -> Saved:
        filed = {}
        if summarise and len(text.split()) >= MIN_WORDS:
            got = self.tools.summarise(title, text)
            if isinstance(got, dict) and got:
                filed = got
            else:
                why = got if isinstance(got, str) and got else "Second Brain couldn't write one just now"
                extra = extra or f"No summary: {why}."
        title = " ".join(str(filed.get("title") or title).split()) or "From my phone"
        if len(text) > MAX_CHARS:
            text = text[:MAX_CHARS] + "\n\n(Cut here: the rest is too long for one note.)"
        body = "\n\n".join(x for x in (f"Sent with it: {caption}" if caption else "", text) if x)
        if not url:
            title = self.free_title(title)
        note = self.vault.save_article(
            title=title, text=body, url=url or None, summary=filed.get("summary") or "",
            key_points=filed.get("key_points"), topic=filed.get("topic") or self.store.UNSORTED,
            entities=filed.get("entities"), source=source)
        self.seen.update({k: note.id for k in keys})
        tmp = self.root / (LEDGER + ".tmp")
        tmp.write_text(json.dumps(self.seen), encoding="utf-8")
        os.replace(tmp, self.root / LEDGER)
        return Saved("saved", f"Saved: {note.title}" + (f"\n{extra}" if extra else ""),
                     note.title, note.path)

    def free_title(self, title: str) -> str:
        """Without an address the vault tells notes apart by title only: two photos called
        "Menu" would be merged into one note."""
        base, n = title, 1

        def taken(t: str) -> bool:
            # The old id is the same for every long title with this start, so compare the title too.
            old = self.vault.get(self.store._old_title_id(t))
            return bool(self.vault.get(self.store._note_id(None, t)) or
                        (old and old.title.casefold() == t.casefold()))
        while taken(title):
            n += 1
            title = f"{base} ({n})"
        return title


def _wait_for_index(vault_folder) -> None:
    """Second Brain may be writing. Its Vault takes a locked index for a broken one and tries to
    delete it, so wait here for the write lock first; still held: raise, and it is tried later."""
    index = Path(vault_folder) / ".index.db"
    if index.is_file():
        with closing(sqlite3.connect(index, timeout=LOCK_S, isolation_level=None)) as db:
            db.execute("BEGIN IMMEDIATE")
            db.execute("ROLLBACK")


def _key(kind: str, data: bytes | str) -> str:
    data = data.encode("utf-8", "replace") if isinstance(data, str) else data
    return f"{kind}:{hashlib.sha256(data).hexdigest()}"


def _already(note) -> Saved:
    return Saved("duplicate", f"Already in your notes: {note.title}", note.title, note.path)


def _refuse(why: str) -> Saved:
    return Saved("refused", f"Not saved: {why}.")


def save(item: Item, vault_folder, *, tools: Tools, data: bytes | None = None,
         last_try: bool = False) -> Saved:
    """`data` is the downloaded file for a file item. Raises Again when the network failed;
    with last_try a link is then kept on its own instead of being lost."""
    _wait_for_index(vault_folder)
    f = _Filing(vault_folder, tools)
    try:
        why = f.secret(item.text, item.url)
        if why:
            return _refuse(f"it looks like it holds a {why}")
        if item.kind == "link":
            return _save_link(f, item, last_try)
        if item.kind == "file":
            return _save_file(f, item, data or b"")
        return _save_text(f, item.text)
    finally:
        f.vault.close()


def _save_text(f: _Filing, text: str, title: str = "", caption: str = "") -> Saved:
    key = _key("text", " ".join(text.split()))
    if note := f.known(key):
        return _already(note)
    return f.write([key], title=title or _first_line(text), text=text, caption=caption, source="phone")


def _save_file(f: _Filing, item: Item, data: bytes, url: str = "") -> Saved:
    if len(data) > links.MAX_BYTES:
        return _refuse("the file is over 20 MB")
    kind = file_type(data)
    ext = item.name.rsplit(".", 1)[-1].lower().replace("jpeg", "jpg") if "." in item.name else ""
    if not kind or (kind == "txt" and ext not in ("txt", "md")):
        return _refuse("I can only file PDFs, photos (JPG, PNG, WebP) and plain text files, and "
                       "what is inside this one is something else")
    named = _name_words(item.name) if item.name != "photo.jpg" else ""
    if kind == "txt":
        text = data.decode("utf-8-sig")
        if why := f.secret(text):
            return _refuse(f"it looks like it holds a {why}")
        return _save_text(f, text, named, item.text)

    key = _key("file", data)
    if note := f.known(key):
        return _already(note)
    try:
        text = (f.tools.read_pdf if kind == "pdf" else f.tools.read_picture)(data).strip()
    except Exception as e:                          # damaged, locked, or made to break a reader
        return _refuse(f"the file couldn't be read ({type(e).__name__})")
    if why := f.secret(text):                       # the whole file, as Second Brain does
        return _refuse(f"it looks like it holds a {why}")
    title = (named or _first_line(item.text) or
             (_first_line(text) if len(text.split()) >= 3 else "") or
             f"{'PDF' if kind == 'pdf' else 'Photo'} {datetime.now():%d %b %Y %H:%M}")
    # The original is kept under our own name with the ending its bytes call for.
    kept = f.root / FILES / f"{f.store.slugify(title)[:40] or kind}-{key[5:17]}.{kind}"
    kept.parent.mkdir(exist_ok=True)
    kept.write_bytes(data)
    body = "\n\n".join(x for x in (f"File: {FILES}/{kept.name}", text or "(No words found in it.)") if x)
    return f.write([key], title=title, text=body, caption=item.text, url=url, source="phone",
                   summarise=bool(text), extra="" if text else "I found no words in it, so there "
                                                              "is no summary.")


def _save_link(f: _Filing, item: Item, last_try: bool) -> Saved:
    # Second Brain's own two tests (never loosened here): a sign-in page, and a link that signs
    # in or does something when opened (its address is itself the secret).
    login = getattr(f.reader, "_is_login_page", lambda url: False)
    acts = getattr(f.reader, "_is_action_link", lambda parts: False)
    try:
        if login(item.url):
            return _refuse("that is a sign-in page")
        if acts(urlsplit(item.url)):
            return _refuse("that link signs in or does something when opened")
    except ValueError:
        return _refuse("the address is badly formed")
    key = _key("link", f.store.canonical_url(item.url) or item.url)
    if note := f.known(key) or f.vault.find_by_url(item.url):
        return _already(note)
    refused = []

    def allow(url: str) -> bool:
        if not f.gate.check("", "", url).allowed:         # a bank, a payment or sign-in page
            refused.append(url)
            return False
        if url != item.url and login(url):
            return False                                # sent to a sign-in: keep the link only
        return f.reader.looks_fetchable(url)            # not log out, unsubscribe, web mail...

    try:
        links.check(item.url)
        page = f.tools.fetch(item.url, allow=allow)
    except links.NotOpened as e:
        if refused:
            return _refuse("that is a bank, payment or sign-in page")
        return _link_only(f, item, key, str(e))
    except links.Blocked as e:
        return _refuse(str(e))
    except links.Unreachable as e:
        if not last_try:
            raise Again(str(e)) from None
        return _link_only(f, item, key, str(e))
    if page.body.startswith(b"%PDF-"):
        name = page.url.split("?")[0].rstrip("/").rsplit("/", 1)[-1]
        got = _save_file(f, Item("file", item.text, name=name), page.body, url=page.url)
        if got.status == "saved":
            f.seen[key] = f.seen[_key("file", page.body)]
        return got
    read = f.tools.read_article or f.reader.fetch_article
    art = read(page.url, fetcher=lambda url, timeout: (page.status, page.ctype, page.body))
    if why := f.secret(art.text):
        return _refuse(f"the page looks like it holds a {why}")
    seen = f.gate.check("", art.title or "", page.url)  # "Sign in", "Net Banking", "Checkout"...
    if not seen.allowed:
        return _refuse(f"Second Brain's privacy check stopped that page ({seen.reason})")
    if not art.ok:
        return _link_only(f, item, key, f"the page couldn't be read: {art.why}", art)
    if note := f.vault.find_by_url(page.url):           # a short link to something he has
        return _already(note)
    return f.write([key], title=art.title or _first_line(item.text) or page.url, text=art.text,
                   caption=item.text, url=page.url, source="fetched")


def _link_only(f: _Filing, item: Item, key: str, why: str, art=None) -> Saved:
    """Kept as a bookmark. source "screen" on purpose: when he opens the page on the PC,
    Second Brain adds what he reads to this same note and writes the summary then."""
    clean = f.store.canonical_url(item.url) or item.url  # without sign-in and tracking parts
    title = (art and art.title) or _first_line(item.text) or clean.split("://", 1)[-1][:80]
    return f.write([key], title=title, text=(art and art.text) or f"Link: {clean}",
                   caption=item.text, url=item.url, source="screen", summarise=False, extra=f"Only the link: {why}.")
