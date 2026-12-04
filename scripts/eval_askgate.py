"""Replay the command log through jarvis.askgate and count what it would have dropped
before the model. Free: no model, no network, nothing written.

    python scripts/eval_askgate.py [--log data/command_log.jsonl] [--since 2026-11-24]
                                   [--show] [--max-words 8]

Only spoken commands that no local lane decided are looked at (the gate sits right
before Claude). Each one the gate would drop is scored by what really happened:

  ignored anyway   Claude ignored it too and he did not say it again: a paid call and
                   about 2 s of box saved, nothing lost.
  ignored, said again  Claude ignored it too, then he repeated it: nothing lost (he had
                   to repeat anyway), the call saved.
  acted on nothing Claude ACTED on these words although nothing in them asks (a design rule):
                   the gate would have stopped it. Look at these with --show.
  lost             Claude did something he kept and the words really were a request:
                   with the gate he would have had to say it again. Must stay near 0.
  question / answer  Claude asked back or answered: counted apart.

--show prints the words (his own data: run it on his PC, never paste the output).
"""
from __future__ import annotations

import argparse
import sys
from collections import Counter
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
if sys.platform != "win32":
    import unittest  # noqa: F401  (off Windows, jarvis/__init__ then fakes the Windows pieces)


def run(rows: list[dict], since: str = "", cfg: dict | None = None) -> dict:
    from jarvis import askgate, habits

    rows = sorted([r for r in rows if isinstance(r, dict) and r.get("t")],
                  key=lambda r: habits._ts(r["t"]))
    ts = [habits._ts(r["t"]) for r in rows]
    voice = [i for i, r in enumerate(rows)
             if r.get("heard") and r.get("source") not in ("wake", "owner")]
    out, shown, ms = Counter(), [], []
    for n, i in enumerate(voice):
        r = rows[i]
        if r.get("source") not in ("model", None) or (since and r["t"] < since):
            continue
        out["commands no local lane decided"] += 1
        if r.get("brain") == "claude":
            out["... of them decided by Claude"] += 1
        drop, why = askgate.check(r.get("heard"), r.get("heard_2"), r.get("heard_hi"),
                                  pending=bool(r.get("answering")), cfg=cfg)
        if not drop:
            continue
        out["dropped by the gate"] += 1
        if r.get("brain") == "claude":
            out["... Claude calls saved"] += 1
            if isinstance(r.get("model_ms"), (int, float)):
                ms.append(r["model_ms"])
        nxt = voice[n + 1] if n + 1 < len(voice) else None
        again = nxt is not None and ts[nxt] - ts[i] <= 60 and not rows[nxt].get("answering")
        tool, outcome = r.get("tool"), str(r.get("outcome") or "")
        if tool in ("ignore", None):
            kind = "ignored, said again" if again else "ignored anyway"
        elif tool in ("ask", "answer"):
            kind = "question / answer"
        else:
            kind = "acted (look: nothing asks, or lost)"
        out[kind] += 1
        shown.append((kind, r["t"], r.get("heard"), r.get("heard_2"), tool, outcome[:50]))
    out["seconds of model wait saved"] = round(sum(ms) / 1000)
    return {"counts": dict(out), "shown": shown}


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--log", default=str(ROOT / "data" / "command_log.jsonl"))
    ap.add_argument("--since", default="")
    ap.add_argument("--show", action="store_true")
    ap.add_argument("--max-words", type=int, default=None)
    a = ap.parse_args()
    from jarvis import habits
    cfg = {"max_words": a.max_words} if a.max_words else None
    res = run(habits.read_jsonl(Path(a.log)), a.since, cfg)
    for k, v in sorted(res["counts"].items()):
        print(f"{v:5d}  {k}")
    if a.show:
        for row in res["shown"]:
            if not row[0].startswith("ignored") or a.show:
                print(*row, sep=" | ")


if __name__ == "__main__":
    main()
