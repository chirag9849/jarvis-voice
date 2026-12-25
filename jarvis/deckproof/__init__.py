"""Check the numbers in a PowerPoint deck against the Excel files behind it (2026-12-25, from his
deck-proof prototype). Plain rules on the PC: no model, no network. The files are only read.

jarvis.filecheck runs this as `python -m jarvis.deckproof` with a Python that has openpyxl and
python-pptx (Jarvis's own has neither)."""
from __future__ import annotations


def proof(deck_path, book_paths):
    """(deck.Deck, check.Result)."""
    from . import book, check, deck
    b = book.load(book_paths)
    d = deck.read(deck_path, {c.key for c in b.cells if c.key})
    return d, check.run(d, b)
