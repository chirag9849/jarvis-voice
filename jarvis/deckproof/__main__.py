"""jarvis.filecheck's worker: python -m jarvis.deckproof report.html deck.pptx book.xlsx [more.xlsx]

Writes the report and prints one line of JSON: the counts, or {"failed": exception's class} (never
its words: they may quote the files)."""
from __future__ import annotations

import json
import sys
from pathlib import Path


def main(argv) -> int:
    out, deck_path, *books = argv
    try:
        from . import check, proof, report
        d, res = proof(deck_path, books)
        Path(out).write_text(report.html(deck_path, books, d, res), encoding="utf-8")
    except Exception as e:
        print(json.dumps({"failed": type(e).__name__}))
        return 1
    real = [f for f in res.findings if f.kind != "nosource"]
    counts = {k: sum(f.kind == k and f.level > check.CHECK for f in real)
              for k in ("mismatch", "sum", "change", "conflict")}
    print(json.dumps(dict(counts, look=sum(f.level == check.CHECK for f in real), matched=res.matched,
                          quiet=len(res.findings) - len(real),
                          unsaved_formulas=any("no saved result" in w for w in res.warnings))))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
