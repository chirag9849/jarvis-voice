"""python scripts/audit_report.py [out.jsonl] [mismatch|all]: what scripts/audit_commands.py found."""
import json
import sys
from collections import Counter, defaultdict
from pathlib import Path

import tempfile
S = Path(tempfile.gettempdir()) / "jarvis_audit"
rows = [json.loads(l) for l in (S / (sys.argv[1] if len(sys.argv) > 1 else "audit_out.jsonl"))
        .read_text(encoding="utf-8").splitlines() if l.strip()]
mode = sys.argv[2] if len(sys.argv) > 2 else "mismatch"


def tools_of(r):
    if r["tool"] == "steps":
        return [s.get("tool") for s in r["args"].get("steps", [])]
    return [r["tool"]]


ok = bad = 0
by_bucket = defaultdict(lambda: [0, 0])
for r in rows:
    got = tools_of(r)
    hit = r["action"] in got
    r["_hit"] = hit
    by_bucket[r["bucket"]][0 if hit else 1] += 1
    if hit:
        ok += 1
    else:
        bad += 1
print(f"{len(rows)} phrases: tool as listed {ok}, different {bad}")
for b, (o, x) in by_bucket.items():
    print(f"  {b:10s} same {o:3d}  different {x:3d}")
print()
for r in rows:
    if (mode == "mismatch" and not r["_hit"]) or mode == "all":
        lane = r["entry"].get("lane") or r["entry"].get("brain") or r["entry"].get("source")
        print(f"[{r['bucket']}/{r['action']}] {r['say']!r}\n    -> {r['tool']} "
              f"{json.dumps(r['args'], ensure_ascii=False)[:230]}  ({lane}, {r['ms']} ms)")
