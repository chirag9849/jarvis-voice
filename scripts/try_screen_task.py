"""Try Jarvis's screen agent by hand, outside Jarvis.

    .venv\\Scripts\\python scripts\\try_screen_task.py "turn on English subtitles" --window netflix
    .venv\\Scripts\\python scripts\\try_screen_task.py "<goal>" --window "<title part>" --act

PLAN ONLY by default: real screenshots of that one window and real Claude decisions, and
Jarvis's safety checks on every action, but nothing is clicked, pressed or typed (each
action comes back to Claude as "dry run, carry on"). --act carries them out: only for live
tries the owner has OK'd (a design rule), never on his chats or mail.

Costs real Claude credit (counted in data/claude_credit.json like Jarvis's own calls).
Plan-only runs use Haiku only and 4 turns unless --sonnet / --steps say otherwise.
Ctrl+C stops it like "terminate" does. Jarvis can keep running: nothing here is shared.
"""
from __future__ import annotations

import argparse
import logging
import os
import signal
import sys
import threading
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))


def _api_key() -> str:
    """ANTHROPIC_API_KEY from the environment, else the owner's Windows user settings."""
    key = os.environ.get("ANTHROPIC_API_KEY", "")
    if key:
        return key
    try:
        import winreg
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, "Environment") as k:
            return str(winreg.QueryValueEx(k, "ANTHROPIC_API_KEY")[0] or "")
    except OSError:
        return ""


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("goal", help="the task in plain words")
    ap.add_argument("--window", default=None,
                    help="app name or part of the window title (default: the window in front)")
    ap.add_argument("--act", action="store_true", help="really click / press / type")
    ap.add_argument("--steps", type=int, default=None,
                    help="model turns per try (default: 4 plan-only, the config with --act)")
    ap.add_argument("--sonnet", action="store_true", help="allow the Sonnet retry (plan-only)")
    ap.add_argument("--no-sonnet", action="store_true", help="never retry on Sonnet")
    ap.add_argument("--delay", type=float, default=0.0,
                    help="seconds to wait first (to bring the window up yourself)")
    args = ap.parse_args()

    try:
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    except Exception:
        pass
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(message)s",
                        stream=sys.stdout)

    from jarvis import agent
    from jarvis.config import load_config

    cfg = dict(load_config()["agent"])
    if args.steps:
        cfg["haiku_steps"] = cfg["sonnet_steps"] = args.steps
    elif not args.act:
        cfg["haiku_steps"] = cfg["sonnet_steps"] = 4
    cfg["sonnet_retry"] = not args.no_sonnet and (args.act or args.sonnet)

    key = _api_key()
    if not key:
        print("No ANTHROPIC_API_KEY in the environment or the Windows user settings.")
        return 2
    import anthropic
    client = anthropic.Anthropic(api_key=key, max_retries=1)

    stop = threading.Event()
    signal.signal(signal.SIGINT, lambda *_: stop.set())        # Ctrl+C = "terminate"
    if args.delay:
        stop.wait(args.delay)

    def show(status: str, text: str | None = None) -> None:
        print(f"  [{status}] {text or ''}", flush=True)

    print(("ACTING" if args.act else "PLAN ONLY (nothing is clicked, pressed or typed)")
          + f": {args.goal!r} in {args.window or 'the window in front'}", flush=True)
    t0 = time.monotonic()
    task = agent.ScreenTask(args.goal, window=args.window, progress=show, cancel=stop,
                            client=client, cfg=cfg, act=args.act)
    res = task.run()
    print(f"\nResult: {'done' if res.done else 'not done'}: {res.message}")
    if res.confirm:
        print(f"  (it stopped to ask the owner first: {res.confirm['question']} Jarvis would "
              "re-run it with that one OK after \"allowed, allowed\".)")
    for t in res.tries:
        print(f"  {t.tier} ({t.model}): {t.status} {t.reason or t.message!r}, "
              f"{t.steps} turn(s)")
        for h in t.history:
            print(f"    - {h}")
    u = task.usage
    print(f"  {time.monotonic() - t0:.1f} s, tokens in {u['in']} / cached {u['cached']} / "
          f"written {u['written']} / out {u['out']}, about ${res.cost:.4f}")
    return 0 if res.done else 1


if __name__ == "__main__":
    sys.exit(main())
