"""What Jarvis's paid APIs cost: the same list the box shows for "how much have we
spent", printed (for the owner or Claude Code). Reads data/spend.jsonl (and .1); writes
nothing, calls nothing.

    .venv\\Scripts\\python scripts\\spend_report.py                 # last 7 days
    .venv\\Scripts\\python scripts\\spend_report.py --days 3
    .venv\\Scripts\\python scripts\\spend_report.py --commands 50   # your last 50 commands
    .venv\\Scripts\\python scripts\\spend_report.py --today | --week | --month | --all
    .venv\\Scripts\\python scripts\\spend_report.py --api claude --detail
"""
from __future__ import annotations

import argparse
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from jarvis import spend  # noqa: E402
from jarvis.config import load_config  # noqa: E402

APIS = {"claude": "anthropic", "anthropic": "anthropic", "elevenlabs": "elevenlabs",
        "eleven": "elevenlabs", "scribe": "elevenlabs", "openai": "openai"}


def main(argv: list[str] | None = None) -> int:
    try:
        sys.stdout.reconfigure(encoding="utf-8")
    except Exception:
        pass
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    g = ap.add_mutually_exclusive_group()
    g.add_argument("--days", type=int)
    g.add_argument("--hours", type=int)
    g.add_argument("--commands", type=int, help="your last N commands (data/command_log)")
    for p in ("today", "yesterday", "week", "month", "all"):
        g.add_argument(f"--{p}", action="store_true")
    ap.add_argument("--api", choices=sorted(APIS))
    ap.add_argument("--detail", action="store_true",
                    help="also by model and purpose, and the price table")
    ap.add_argument("--ledger", type=Path, help="another ledger file (default data/)")
    a = ap.parse_args(argv)

    scope: dict = {}
    for k in ("days", "hours", "commands"):
        if getattr(a, k):
            scope[k] = getattr(a, k)
    for p in ("today", "yesterday", "week", "month", "all"):
        if getattr(a, p):
            scope["period"] = p
    api = APIS.get(a.api) if a.api else None
    try:
        rate = float((load_config().get("spend") or {}).get("usd_to_inr", spend.USD_TO_INR))
    except Exception:
        rate = spend.USD_TO_INR

    print(spend.report(scope, api, ledger=a.ledger, rate=rate))
    print(f"(Rs at a fixed {rate:g} per dollar, approximate.)")
    if a.detail:
        s = spend.summarize(scope, api, ledger=a.ledger)
        print()
        print(f"From {time.strftime('%Y-%m-%d %H:%M', time.localtime(s['start']))} "
              f"to {time.strftime('%Y-%m-%d %H:%M', time.localtime(s['end']))}:")
        for name, t in sorted(s["apis"].items()):
            print(f"  {spend.NAMES.get(name, name)}: {spend.usd(t['usd'])}, {t['calls']} call"
                  f"{'s' if t['calls'] != 1 else ''}")
            for m, v in sorted(t["models"].items(), key=lambda kv: -kv[1]):
                print(f"    model {m}: {spend.usd(v)}")
            for p, v in sorted(t["purposes"].items(), key=lambda kv: -kv[1]):
                print(f"    for {p}: {spend.usd(v)}")
            units = ", ".join(f"{k} {v:,.1f}" if isinstance(v, float) else f"{k} {v:,}"
                              for k, v in sorted(t["units"].items()))
            print(f"    units: {units}")
        print()
        print(f"Prices (checked {spend.PRICES_CHECKED}), dollars per million tokens:")
        for m, p in spend.CLAUDE_PRICES.items():
            line = (f"  {m}: in {p['in']}, out {p['out']}, cache read {p['cache_read']}, "
                    f"cache write {p['cache_write']} (1 h {p['cache_write_1h']})")
            if "long" in p:
                line += (f"; prompts over {spend.LONG_PROMPT:,} tokens: in {p['long']['in']}, "
                         f"out {p['long']['out']}")
            print(line)
        print("ElevenLabs, dollars per hour of audio: " + ", ".join(
            f"{m} {v}" for m, v in spend.SCRIBE_PRICES.items())
            + f", keyterms +{spend.SCRIBE_KEYTERMS_PER_H}; free tier "
              f"{spend.SCRIBE_FREE_MIN} min a month")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
