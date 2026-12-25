"""Is this Telegram message something to keep, an order, or unclear?

The rule: forwarded, a file, only links, or "save" with something to save -> save.
One short typed line with no link in it -> order, also the "save ..." commands he says at the
PC ("save", "save this as a PDF"). Everything else -> ask. A "save" or "ask" message is never run. Pure: no network, no disk, no clock.
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field

MAX_BYTES = 20_000_000          # a Telegram bot can't download more than 20 MB anyway
MAX_ORDER = 300                 # the bot's own limit for a command
MAX_LINKS = 10

FORWARDED = ("forward_origin", "forward_from", "forward_from_chat", "forward_sender_name",
             "forward_date", "forward_signature", "is_automatic_forward")
# Things a message can hold that can't be filed.
OTHER = ("video", "video_note", "animation", "sticker", "contact", "location", "venue",
         "poll", "dice", "game", "story", "invoice", "paid_media", "checklist")
DOC_EXT = {"pdf", "jpg", "jpeg", "png", "webp", "txt", "md"}

_URL = re.compile(r"(?i)\b(?:https?://|www\.)[^\s<>\"'`“”‘’]+")
_SCHEME = re.compile(r"(?i)\b(?!https?://)[a-z][a-z0-9+.\-]*://")
_SAVE = re.compile(r"(?i)^save(?=$|[\s:,\-])")
# "save: words", "save this: words", or "save" and the words on the next line
_SAVE_THIS = re.compile(r"(?i)^save(?:[ \t]+(?:this|that))?[ \t]*(?::|\r?\n)")
# A command about something on the PC ("save it", "save this as my intro"): an order, as before.
_SAVE_ORDER = re.compile(r"(?i)^save[ ,]+(?:it|this|that|these|those|the|my|a|an|all|as|and|now|please|"
                         r"changes?|file|document|screenshot|everything|karo|kardo|kar)\b")
_HIDDEN = re.compile("[\u200b\u202a-\u202e\u2066-\u2069\ufeff]")
_ALLOWED = re.compile(r"(?i)\b(?:allowed|allow|aloud|allowing)\b")


@dataclass
class Item:
    kind: str                   # "link" | "text" | "file"
    text: str = ""              # the words (text), or what was sent along with a link or file
    url: str = ""
    file_id: str = ""
    name: str = ""


@dataclass
class Decision:
    kind: str                   # "save" | "order" | "ask"
    why: str
    items: list[Item] = field(default_factory=list)     # what "Save it" would keep
    can_run: bool = False       # ask only: may the question offer "It's an order"?
    say: str = ""               # ask only: the question, or why nothing can be done


def _ask(why: str, say: str, items=(), can_run: bool = False) -> Decision:
    return Decision("ask", why, list(items), can_run, say)


def links_in(text: str) -> list[str]:
    out = []
    for m in _URL.finditer(text or ""):
        u = m.group(0)
        while u and (u[-1] in ".,;:!?*_|" or (u[-1] in ")]}" and
                                               u.count(u[-1]) > u.count("([{"[")]}".index(u[-1])]))):
            u = u[:-1]
        u = u if "://" in u else "https://" + u
        if u not in out:
            out.append(u)
    return out


def _words_around(text: str) -> str:
    """The text without its links ("" when only punctuation is left)."""
    rest = _URL.sub(" ", text)
    return " ".join(rest.split()) if re.search(r"\w", rest) else ""


def _file(msg: dict) -> Decision | None:
    """A file is always something shared; its caption is kept as words and never run."""
    caption = str(msg.get("caption") or "").strip()
    if msg.get("photo"):
        fits = [p for p in msg["photo"] if (p.get("file_size") or 0) <= MAX_BYTES]
        if not fits:
            return _ask("photo too big", "That photo is over 20 MB, so I can't fetch it.")
        best = max(fits, key=lambda p: (p.get("width") or 0) * (p.get("height") or 0))
        return Decision("save", "a photo", [Item("file", caption, file_id=best["file_id"],
                                                 name="photo.jpg")])
    doc = msg.get("document")
    # A GIF comes as "animation" plus a copy under "document": it is not a document.
    if doc and not msg.get("animation"):
        name = str(doc.get("file_name") or "")
        ext = name.rsplit(".", 1)[-1].lower() if "." in name else ""
        if ext and ext not in DOC_EXT:
            return _ask("file type", "I can only file PDFs, photos (JPG, PNG, WebP) and plain "
                                     "text files. Nothing was saved or run.")
        if (doc.get("file_size") or 0) > MAX_BYTES:
            return _ask("file too big", "That file is over 20 MB, so I can't fetch it.")
        return Decision("save", "a file", [Item("file", caption, file_id=doc["file_id"], name=name)])
    if msg.get("audio"):
        return _ask("sound file", "I can't file sound. If it is an order, record it here with the "
                                  "mic or type it.")
    if any(msg.get(k) for k in OTHER):
        return _ask("not fileable", "I can only file links, PDFs, photos and text. "
                                    "Nothing was saved or run.")
    return None


def classify(msg: dict) -> Decision:
    """`msg` is Telegram's message, already known to come from his own chat."""
    if msg.get("via_bot") or msg.get("sender_chat") or (msg.get("from") or {}).get("is_bot"):
        return _ask("not from him", "That came from a bot or a channel, so I left it alone.")
    forwarded = any(msg.get(k) for k in FORWARDED)
    if msg.get("voice"):
        if forwarded:
            return _ask("forwarded voice note", "I can't file sound, and I never run a forwarded "
                                                "voice note.")
        return Decision("order", "his own voice note")
    got = _file(msg)
    if got:
        return got

    text = msg.get("text")
    text = text.strip() if isinstance(text, str) else ""
    if not text:
        return _ask("empty", "There was nothing in that message I can use.")
    links, rest = links_in(text), _words_around(text)
    if forwarded:
        if links and len(links) <= MAX_LINKS and len(rest) <= MAX_ORDER:
            return Decision("save", "forwarded, with a link", [Item("link", rest, u) for u in links])
        return Decision("save", "forwarded", [Item("text", text)])
    if len(links) > MAX_LINKS:
        return _ask("many links", f"That has {len(links)} links and I take {MAX_LINKS} at a time. "
                                  "Save it as text?", [Item("text", text)])
    if text.startswith("/"):
        return Decision("order", "a / command")
    if _SCHEME.search(text):
        return _ask("other kind of address", "I only keep http and https links. Nothing was saved "
                                             "or run.")
    hidden_link = any(e.get("type") == "text_link" for e in msg.get("entities") or [])
    if links and not rest and not hidden_link:
        return Decision("save", "only links", [Item("link", "", u) for u in links])

    if _SAVE.match(text):
        said = _SAVE_THIS.match(text)
        words = (text[said.end():] if said else _SAVE.sub("", text, count=1)).lstrip(" \t:,-\r\n")
        if links and len(rest) <= MAX_ORDER:
            note = re.sub(r"(?i)^save\b[\s:,\-]*", "", rest)
            return Decision("save", "save + link", [Item("link", note, u) for u in links])
        if words and (links or said):
            return Decision("save", "save + words", [Item("text", words)])
        one_line = len(text) <= MAX_ORDER and len(text.splitlines()) == 1
        if one_line and not links and (not words or _SAVE_ORDER.match(text)):
            return Decision("order", "a save command for the PC")
        return _ask("save, but what?", "Keep these words as a note, or is it an order for the PC?",
                    [Item("text", words)] if words else [], can_run=len(text) <= MAX_ORDER)

    # What is left was typed, or shared from another app: Telegram doesn't say which.
    items = [Item("link", rest, u) for u in links] if links and len(rest) <= MAX_ORDER \
        else [Item("text", text)]
    lines = [x for x in text.splitlines() if x.strip()]
    if len(text) > MAX_ORDER:
        return _ask("long text", "That is too long for an order. Save it as a note?", items)
    why = ("words and a link" if links else
           "a hidden link" if hidden_link else
           "more than one line" if len(lines) > 1 else
           "starts with a quote mark" if text[0] in "\"“„«'‘" else
           "hidden characters" if _HIDDEN.search(text) else "")
    if why:
        # "allowed, allowed" is his OK for deleting: never offered for a text that may be shared.
        can_run = why != "hidden characters" and len(_ALLOWED.findall(text)) < 2
        return _ask(why, "Is that something to save, or an order for the PC?", items, can_run)
    return Decision("order", "one short typed line")
