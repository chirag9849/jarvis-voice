"""Times Claude's decision with and without [speed] keepalive_s, on the PC. PAID: it
says the cost first, asks before any call, and stops itself at Rs 1.

    .venv\\Scripts\\python scripts\\bench_decide_speed.py             # says the cost, asks
    .venv\\Scripts\\python scripts\\bench_decide_speed.py --pairs 2   # fewer calls

What it measures: keep-alive ONLY. --pairs times, two calls 8 s apart (past the SDK's
own 5 s keep-alive), first with the default client, then with keepalive_s = 60. The
second call of each pair is the one timed. With keep-alive it should be ~0.35 s faster.
(The sprint's other two ideas, early decide and the thinking router, are not in this
branch, so this script cannot run them.)

Cost: 2 start-up calls plus 4 x pairs calls of "pause the video" to Claude Haiku, at
jarvis.spend's prices. Worst case counted: the first call writes the 1-hour prompt
cache, every call thinks up to 1,000 tokens. 3 pairs = 14 calls, at most about Rs 0.9,
usually about Rs 0.3. Before each call it checks what was spent plus that call's worst
case against --max-rupees (1.0, and it never goes higher). Jarvis does not need to be
stopped (no local server). The spend counts in his Claude credit estimate like any call.
"""
from __future__ import annotations

import argparse
import statistics
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

CAP_RS = 1.0              # hard cap: --max-rupees can only lower it
PROMPT_TOKENS = 8000      # system prompt + tools + request, generous (~4,900 measured)
THINK_TOKENS = 1000       # output with thinking, generous


def worst_call_usd(price: dict, writes_cache: bool) -> float:
    m = 1e-6
    head = PROMPT_TOKENS * (price.get("cache_write_1h", price["cache_write"]) if writes_cache
                            else price["cache_read"])
    return (head + 200 * price["in"] + THINK_TOKENS * price["out"]) * m


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--pairs", type=int, default=3)
    ap.add_argument("--max-rupees", type=float, default=CAP_RS)
    ap.add_argument("--yes", action="store_true", help="don't ask before the paid calls")
    cli = ap.parse_args()
    cap = min(cli.max_rupees, CAP_RS)

    from jarvis import spend
    from jarvis.config import load_config
    cfg = load_config()
    model = cfg["llm"].get("claude_model", "claude-haiku-5-5")
    _, price = spend.claude_price(model)
    rate = spend.USD_TO_INR
    calls = 2 + 4 * cli.pairs
    worst = (worst_call_usd(price, True) + (calls - 1) * worst_call_usd(price, False)) * rate
    print(f"Keep-alive bench: {calls} paid calls to {model}, at most about Rs {worst:.2f} "
          f"(usually about Rs {worst / 3:.2f}); hard cap Rs {cap:.2f}.")
    if worst > cap:
        print("Over the cap: use fewer --pairs.")
        return 2
    if not cli.yes and input("Go ahead and pay for these calls? [y/N] ").strip().lower() != "y":
        print("Nothing sent.")
        return 1

    from jarvis.cloud_brain import ClaudeBrain
    from jarvis.memory import Memory
    llm = dict(cfg["llm"], backend="claude", claude_backup_local=False, backup="off",
               claude_timeout=20.0, live_state=False)
    mem_path = ROOT / "data" / "_bench_speed_memory.json"
    mem = Memory(mem_path)
    brains = []
    cheap = worst_call_usd(price, False) * rate

    def spent_rs():
        return sum(b.cost_usd() for b in brains) * rate

    def check():
        if spent_rs() + cheap > cap:
            raise SystemExit(f"stopped at the cap: Rs {spent_rs():.2f} spent")

    try:
        print("\nsecond call, 8 s after the first:")
        for name, speed in (("default", None), ("keepalive", {"keepalive_s": 60})):
            b = ClaudeBrain(dict(llm), speed=speed)
            brains.append(b)
            b.start()                     # one start-up call
            second = []
            for _ in range(cli.pairs):
                check()
                b.decide("pause the video", mem)
                time.sleep(8)
                check()
                t = time.perf_counter()
                b.decide("pause the video", mem)
                second.append((time.perf_counter() - t) * 1000)
            print(f"  {name:9} median {statistics.median(second):5.0f} ms, "
                  f"slowest {max(second):5.0f} ms")
    finally:
        for b in brains:
            b.stop()
        mem_path.unlink(missing_ok=True)
        print(f"\nspent about Rs {spent_rs():.2f} "
              f"({sum(b.usage['calls'] for b in brains)} calls)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
