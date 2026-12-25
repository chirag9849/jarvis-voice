"""Empties the waiting list, then ends. Started by Jarvis with Second Brain's own Python:

    <Second Brain>\\.venv\\Scripts\\python.exe -m jarvis.phone_brain.worker <inbox.db> <vault folder>

A separate process on purpose: pages and files from outside are opened here, never inside
Jarvis. It isn't given the bot token and has no way to give Jarvis an order.
"""
from __future__ import annotations

import io
import logging
import sys
import tempfile
import time
from pathlib import Path

from .inbox import MAX_TRIES, Inbox
from .save import MAX_CHARS, Again, Tools, _second_brain, save

log = logging.getLogger("phone_to_brain")
LOCK_WAIT_S = 200
MAX_PIXELS = 50_000_000
MAX_S = 120


def read_pdf(data: bytes) -> str:
    _, reader, _ = _second_brain()
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as d:
        p = Path(d) / "item.pdf"
        p.write_bytes(data)
        got = reader.read_file(p, max_chars=MAX_CHARS + 1)
    if not got.ok and got.why != "empty":
        raise ValueError(got.why)
    return got.text


def read_picture(data: bytes) -> str:
    from PIL import Image, ImageOps
    _second_brain()
    from secondbrain import ocr
    img = Image.open(io.BytesIO(data), formats=("JPEG", "PNG", "WEBP"))
    if img.width * img.height > MAX_PIXELS:         # read from the header, before unpacking it
        raise ValueError("too many pixels")
    got = ocr.read(ImageOps.exif_transpose(img).convert("RGB"), timeout=20.0)
    return got.text if got else ""


def summariser(client=None, ledger=None):
    """Second Brain's own summary step: its wording, model, key, spend log and daily limit.
    Gives the summary, or words saying why there is none."""
    _second_brain()
    from secondbrain import brain, config, privacy, reader, spend
    cfg = config.load()
    key = config.api_key(cfg.api.key_env)
    if client is None and not key:
        return lambda title, text: "Second Brain has no Claude key"
    if client is None:
        import anthropic
        client = anthropic.Anthropic(api_key=key, max_retries=1)
    ledger = ledger or spend.Ledger(config.DATA / "spend.jsonl", usd_to_inr=float(cfg.spend.usd_to_inr),
                          daily_cap_inr=config.daily_cap(cfg),
                          cap_for_day=lambda day: config.daily_cap(cfg, day))
    # Never started as a thread: only its summary function is used.
    b = brain.Brain(cfg, client=client, vault=None, ledger=ledger, privacy=privacy.Privacy(),
                    reader=reader, emit_card=lambda card: None)

    def summarise(title: str, text: str) -> dict | str | None:
        if ledger.over_cap():
            return "Second Brain's daily limit is reached"
        try:
            return b._summarise(title, text)
        except Exception as e:                      # a refused key, no credit, no network
            log.warning("no summary (%s)", type(e).__name__)
            return "Claude couldn't be reached"
    return summarise


def run(inbox: Inbox, vault_folder, tools: Tools) -> int:
    """File what is due, for two minutes at most: Jarvis stops a worker after ten and starts
    a new one when more is waiting. Returns how many were taken."""
    n, start = 0, time.monotonic()
    while time.monotonic() - start < MAX_S and (got := inbox.take()):
        id, item, data, tries = got
        n += 1
        try:
            r = save(item, vault_folder, tools=tools, data=data, last_try=tries >= MAX_TRIES)
            inbox.finish(id, r.say, ok=r.status != "refused")
        except Again as e:
            inbox.again(id, tries, "waiting", str(e))
        except Exception as e:
            log.error("an item failed (%s)", type(e).__name__)   # never its words or address
            inbox.again(id, tries, "waiting", f"something went wrong ({type(e).__name__})")
    return n


def only_one(path: Path, wait: float = LOCK_WAIT_S):
    """One worker at a time (an old one may still run after Jarvis restarted): the open lock
    file, or None."""
    f = open(path, "a+b")
    try:
        import msvcrt
    except ImportError:
        return f
    end = time.monotonic() + wait
    while True:
        try:
            f.seek(0)
            msvcrt.locking(f.fileno(), msvcrt.LK_NBLCK, 1)
            return f
        except OSError:
            if time.monotonic() >= end:
                f.close()
                return None
            time.sleep(1.0)


def main() -> None:
    inbox, vault = Inbox(sys.argv[1]), Path(sys.argv[2])
    handler = logging.FileHandler(inbox.path.with_suffix(".log"), encoding="utf-8", delay=True)
    handler.setFormatter(logging.Formatter("%(asctime)s %(levelname)s %(message)s"))
    log.addHandler(handler)
    log.propagate = False
    lock = only_one(inbox.path.with_suffix(".lock"))
    if lock is None:
        return
    _second_brain()
    from secondbrain import config, privacy
    cfg = config.load()
    p = cfg.privacy
    gate = privacy.Privacy(extra_apps=p.extra_apps, extra_sites=p.extra_sites,
                           extra_titles=p.extra_titles, allow_apps=p.allow_apps,
                           allow_sites=p.allow_sites)
    run(inbox, vault, Tools(read_pdf, read_picture, summariser(), gate=gate,
                            topics=list(cfg.vault.topics)))
    lock.close()


if __name__ == "__main__":
    main()
