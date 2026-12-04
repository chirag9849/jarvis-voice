"""The week's verdict on [askgate] in shadow mode (design note: "lets test this for
a week"). Free: reads data/command_log.jsonl and data/confirmed.jsonl, no model, no
network, nothing written. Prints numbers only (no words he said).

    python scripts/askgate_week.py [--days 7] [--since 2026-12-04] [--log ...]
                                   [--confirmed ...] [--json]

In shadow mode the gate only writes what it would have done into each command's
"askgate" field ({drop, why, ms, shadow}); Claude still decided every command. So for
each command the gate WOULD have dropped we know what Claude really did:

  ignored anyway        Claude ignored it too, and he did not say anything again within
                        60 s: a paid call and the wait saved, nothing lost.
  ignored, said again   Claude ignored it too, then he spoke again within 60 s: nothing
                        lost by the gate (he had to repeat anyway).
  acted, kept           Claude did something and it was not undone: with the gate on he
                        would have had to say it again. These are the LOST requests and
                        must stay near 0 (look at them with eval_askgate.py --show on his PC).
  acted, then undone    Claude did something that was undone (a "wrong" label) or he spoke
                        again within 60 s: the gate would have saved a wrong action.
  question / answer     Claude asked back or answered.

Verdict line: "turn it on" only when lost <= --max-lost (default 1) and at least one
call was saved; else "keep it in shadow" or "too little data" (under 20 looked at).
"""
from __future__ import annotations

import argparse
import json
import sys
import time
from collections import Counter
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
if sys.platform != "win32":
    import unittest  # noqa: F401  (off Windows, jarvis/__init__ then fakes the Windows pieces)

AGAIN_S = 60.0
MIN_LOOKED = 20


def _read(path: Path) -> list[dict]:
    from jarvis import habits
    return habits.read_jsonl(path) if path.exists() else []


def run(rows: list[dict], confirmed: list[dict] | None = None, since: float = 0.0,
        max_lost: int = 1) -> dict:
    """Counts for the rows from `since` (epoch seconds) on. Numbers only."""
    from jarvis import habits
    wrong = set()
    for c in confirmed or []:
        if isinstance(c, dict) and c.get("label") == "wrong":
            for k in ("t", "id", "audio"):
                if c.get(k):
                    wrong.add(str(c[k]))
    rows = sorted([r for r in rows if isinstance(r, dict) and r.get("t")],
                  key=lambda r: habits._ts(r["t"]))
    ts = [habits._ts(r["t"]) for r in rows]
    voice = [i for i, r in enumerate(rows)
             if r.get("heard") and r.get("source") not in ("wake", "owner")]
    out: Counter = Counter()
    saved_ms: list[float] = []
    gate_ms: list[float] = []
    for n, i in enumerate(voice):
        r = rows[i]
        g = r.get("askgate")
        if not isinstance(g, dict) or ts[i] < since:
            continue
        out["looked at"] += 1
        if isinstance(g.get("ms"), (int, float)):
            gate_ms.append(float(g["ms"]))
        if not g.get("drop"):
            continue
        out["would drop"] += 1
        if r.get("brain") == "claude" or r.get("source") == "model":
            out["Claude calls it would save"] += 1
            if isinstance(r.get("model_ms"), (int, float)):
                saved_ms.append(float(r["model_ms"]))
        nxt = voice[n + 1] if n + 1 < len(voice) else None
        again = nxt is not None and ts[nxt] - ts[i] <= AGAIN_S
        tool = r.get("tool")
        undone = any(str(r.get(k)) in wrong for k in ("t", "id", "audio") if r.get(k))
        if tool in ("ignore", None):
            kind = "ignored, said again" if again else "ignored anyway"
        elif tool in ("ask", "answer"):
            kind = "question / answer"
        elif undone or again:
            kind = "acted, then undone"
        else:
            kind = "acted, kept (LOST)"
        out[kind] += 1
    lost = out["acted, kept (LOST)"]
    looked = out["looked at"]
    if looked < MIN_LOOKED:
        verdict = "too little data: keep it in shadow"
    elif lost <= max_lost and out["Claude calls it would save"] > 0:
        verdict = "turn it on ([askgate] enabled = true)"
    else:
        verdict = "keep it in shadow (it would have lost requests)"
    return {"counts": {k: out[k] for k in (
                "looked at", "would drop", "Claude calls it would save", "ignored anyway",
                "ignored, said again", "acted, then undone", "acted, kept (LOST)",
                "question / answer")},
            "seconds of model wait it would save": round(sum(saved_ms) / 1000, 1),
            "gate's own time, ms (average)": round(sum(gate_ms) / len(gate_ms), 2)
            if gate_ms else 0.0,
            "verdict": verdict}


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--log", default=str(ROOT / "data" / "command_log.jsonl"))
    ap.add_argument("--confirmed", default=str(ROOT / "data" / "confirmed.jsonl"))
    ap.add_argument("--days", type=float, default=7.0)
    ap.add_argument("--since", default="", help="YYYY-MM-DD (PC clock); overrides --days")
    ap.add_argument("--max-lost", type=int, default=1)
    ap.add_argument("--json", action="store_true")
    a = ap.parse_args()
    if a.since:
        since = time.mktime(time.strptime(a.since, "%Y-%m-%d"))
    else:
        since = time.time() - a.days * 86400
    res = run(_read(Path(a.log)), _read(Path(a.confirmed)), since, a.max_lost)
    if a.json:
        print(json.dumps(res, indent=1))
        return
    for k, v in res["counts"].items():
        print(f"{v:6d}  {k}")
    print(f"{res['seconds of model wait it would save']:6}  seconds of model wait it would save")
    key = "gate's own time, ms (average)"
    print(f"{res[key]:6}  {key}")
    print("verdict:", res["verdict"])


if __name__ == "__main__":
    main()
