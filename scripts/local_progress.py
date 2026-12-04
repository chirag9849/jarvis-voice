"""How much of Jarvis runs locally now, and what's next to move (jarvis.learnlocal).

Reads data/command_log.jsonl, data/jarvis.log and data/voice_log/index.jsonl. Writes
nothing unless --write (then data/confirmed.jsonl and data/local_routing.json, the same
files the app keeps).

  .venv\\Scripts\\python scripts\\local_progress.py            the progress line + tables
  .venv\\Scripts\\python scripts\\local_progress.py --labels   every command's label and why
  .venv\\Scripts\\python scripts\\local_progress.py --data D   another data folder (tests)
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from jarvis import learnlocal  # noqa: E402


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--data", default=str(ROOT / "data"))
    ap.add_argument("--labels", action="store_true", help="list every command's label")
    ap.add_argument("--write", action="store_true", help="write the store and routing files")
    ap.add_argument("--memorize-after", type=int, default=None)
    a = ap.parse_args(argv)
    try:
        sys.stdout.reconfigure(encoding="utf-8")
    except Exception:
        pass
    # The app's own [learn] settings (memorized answers on since 2026-11-18 10:25).
    try:
        from jarvis.config import load_config
        cfg = dict(load_config().get("learn") or {})
    except Exception:
        cfg = {}
    if a.memorize_after:
        cfg["memorize_after"] = a.memorize_after
    lane = learnlocal.LocalLane(Path(a.data), cfg)
    lane.refresh(write=a.write)
    print(lane.progress_text())
    print()
    print("Local model vs Claude, by what the local model chose (not marked wrong):")
    for cat, s in sorted(lane.bstats.items(), key=lambda x: -x[1]["n"]):
        if s["n"]:
            print(f"  {cat:30} {s['agree']:3} of {s['n']:3} agree"
                  f"  ({s['confirmed']} confirmed)")
    if lane.hstats:
        print("Whisper vs Scribe, same words:")
        for cat, s in sorted(lane.hstats.items(), key=lambda x: -x[1]["n"]):
            print(f"  {cat:30} {s['agree']:3} of {s['n']:3}")
    print("Routing now:", json.dumps(lane.route))
    print("Memorized:", json.dumps(lane.memo, ensure_ascii=False) if lane.memo else "none yet")
    if lane.fixes:
        print("Names he meant (for the hearing's keyterms):")
        for f in lane.fixes:
            print(f"  {f['name']} ({f['kind']}), heard as {', '.join(f['heard'])}")
    if a.labels:
        print()
        for i in lane.items:
            print(f"{i.t}  {i.label:9} {i.category:26} {i.heard[:60]!r}")
            print(f"    {'; '.join(i.evidence)[:200]}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
