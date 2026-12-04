"""python scripts/replay_followups.py [--log data/command_log.jsonl] [--out FILE]

Replays every command in his log through the real decision path
(`Jarvis._decide_and_act`) twice, `[followup] enabled` false and true, stopped right
before anything runs (the scripts/audit_commands.py pattern). Never acts, never calls a
model, never writes data/:

* Claude is an ORACLE: asked with the words he really said, it returns what Claude
  decided that day (the log); asked with any other words (a merged answer), it returns
  ("CLAUDE", {"said": words}): the merged words are shown, never guessed at.
* The question each answer answered is rebuilt from the log (request, question,
  answers.slot_for), as `_ask_back` stored it.
* Learned data (habits, learned fixes, memory) is NOT loaded: both runs use the same
  plain lanes, so any difference comes from jarvis.followup alone.

Prints: every command whose decision differs between the two runs, with its class from
scripts/eval_followups.py, and the count per class. Standalone commands must show none.
Output lines may hold his words: keep them on his screen (or a scratch folder)."""
from __future__ import annotations

import argparse
import collections
import json
import logging
import sys
import tempfile
import threading
import time
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "scripts"))
if sys.platform != "win32":
    from tests import _linux_shim
    _linux_shim.install()

import eval_followups as ev  # noqa: E402

SCRATCH = Path(tempfile.mkdtemp(prefix="jarvis_replay_"))
logging.basicConfig(filename=str(SCRATCH / "replay.log"), level=logging.INFO)


class Decided(Exception):
    pass


def build(cfg):
    from jarvis import app as japp
    j = japp.Jarvis.__new__(japp.Jarvis)
    j.cfg = cfg
    j.dry_run = True
    j.memory = mock.MagicMock()
    j.memory.as_prompt.return_value = ""
    j.tools = mock.MagicMock()
    j.overlay = mock.MagicMock()
    j.brain = mock.MagicMock()
    j.listener = None
    j.whisper = None
    j._busy = threading.Lock()
    j._stopping = False
    j.credit_check = False
    j._pending = None
    j.extras_on = False          # feature modules need his data / PC: left out of both runs
    j._held_box = False
    j.follow_up = None
    j._cancel = threading.Event()
    j._ctx = None
    j._last_cmd = None
    j.ducker = None
    j._duck = None
    j.lane = None
    return j


def run_one(j, text, alt, pending, logged):
    entry = {"heard": text, "answering": pending["question"] if pending else None}
    meta = {"alt": alt, "strong": True}
    asked = []

    def oracle(t, meta_, pending_, context, entry_, t0):
        asked.append(t)
        if t == text:
            tool = logged.get("tool")
            if tool in (None, "ask"):
                return ("ask", logged.get("args") or {}) if tool == "ask" else ("ignore", {})
            return (tool, logged.get("args") or {})
        return ("CLAUDE", {"said": t})

    def feed(t, name, args, m):
        if name == "ignore":
            return False
        raise Decided((name, args))

    def ask_back(t, q, *a, **k):
        raise Decided(("ask", {"question": q}))

    def flash(*a, **k):
        pass

    with mock.patch.object(j, "_ask_brain", oracle), \
            mock.patch.object(j, "_feed_second_brain", feed), \
            mock.patch.object(j, "_stopped", lambda *a, **k: (_ for _ in ()).throw(
                Decided(("STOP", {})))), \
            mock.patch.object(j, "_flash", flash), \
            mock.patch.object(j, "_ask_back", ask_back), \
            mock.patch.object(j, "_run_decided", lambda *a, **k: None), \
            mock.patch.object(j, "_run_plan", lambda *a, **k: None), \
            mock.patch.object(j, "_ask_confirm", lambda *a, **k: None), \
            mock.patch.object(j, "_linger", lambda *a, **k: None, create=True), \
            mock.patch.object(j, "prefetch_context", lambda *a, **k: "", create=True), \
            mock.patch.object(j, "_context_now", lambda *a, **k: ""), \
            mock.patch("time.sleep", lambda s: None):
        try:
            j._decide_and_act(text, 0.0, pending, entry, meta)
            got = ("NONE", {"outcome": entry.get("outcome")})
        except Decided as d:
            got = d.args[0]
        except Exception as e:  # noqa: BLE001
            got = ("ERROR", {"error": repr(e)[:200]})
    return {"tool": got[0], "args": got[1], "followup": entry.get("followup"),
            "outcome": entry.get("outcome")}


def rebuild_pending(rows, i):
    """The question row i answered, as _ask_back stored it, or None."""
    from jarvis import answers
    r = rows[i]
    q = r.get("answering")
    if not isinstance(q, str) or "allowed, allowed" in q.lower():
        return None
    for k in range(i - 1, max(-1, i - 8), -1):
        p = rows[k]
        o = str(p.get("outcome") or "")
        if q[:30] in o or str((p.get("args") or {}).get("question", ""))[:30] == q[:30]:
            if "question kept" in o:
                continue                      # the request is further back
            req = p.get("heard") or ""
            pend = {"request": req, "question": q, "rounds": 1, "at": time.monotonic()}
            try:
                pend["fill"] = answers.slot_for(q, req)
            except Exception:
                pass
            if "question kept" in str(rows[i - 1].get("outcome") or ""):
                pend["kept"] = True
            return pend
    return None


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("--log", default=str(ROOT / "data" / "command_log.jsonl"))
    ap.add_argument("--confirmed", default=str(ROOT / "data" / "confirmed.jsonl"))
    ap.add_argument("--out", default=str(SCRATCH / "replay.jsonl"))
    ap.add_argument("--quiet", action="store_true", help="counts only, no words")
    a = ap.parse_args(argv)
    from jarvis import config as jcfg
    cfg = jcfg._merge(jcfg.DEFAULTS, {})
    cfg["llm"]["backup"] = "off"
    cfg["split"]["enabled"] = False      # split runs threads on Claude: same in both runs
    rows = ev.load(Path(a.log))
    conf = ev.load(Path(a.confirmed)) if Path(a.confirmed).exists() else []
    cls = {r["i"]: r for r in ev.classify(rows, ev.undone_times(conf))}
    j = build(cfg)
    diffs, per = [], collections.Counter()
    out = open(a.out, "w", encoding="utf-8")
    for i, r in enumerate(rows):
        if i not in cls:
            continue
        pend = rebuild_pending(rows, i)
        if isinstance(r.get("answering"), str) and pend is None:
            continue                          # a confirm reply: _answer_confirm, untouched
        res = {}
        for on in (False, True):
            j.cfg["followup"] = {"enabled": on}
            res[on] = run_one(j, r.get("heard") or "", r.get("heard_2"),
                              dict(pend) if pend else None, r)
        c = cls[i]["cls"]
        same = (res[False]["tool"], res[False]["args"]) == (res[True]["tool"],
                                                            res[True]["args"])
        per[(c, "same" if same else "changed")] += 1
        line = {"i": i, "cls": c, "result": cls[i]["result"], "off": res[False],
                "on": res[True]}
        out.write(json.dumps(line, default=str) + "\n")
        if not same:
            diffs.append(line)
    out.close()
    print(f"replayed {sum(per.values())} commands (log rows {len(rows)})")
    for c in ev.CLASSES:
        print(f"  {c:<11} same {per[(c, 'same')]:>4}  changed {per[(c, 'changed')]:>3}")
    print(f"{len(diffs)} decisions changed:")
    for d in diffs:
        if a.quiet:
            print(f"  row {d['i']} {d['cls']} {d['off']['tool']} -> {d['on']['tool']} "
                  f"({(d['on']['followup'] or {}).get('kind')})")
        else:
            print(f"  row {d['i']} {d['cls']} was {d['result']}: "
                  f"{rows[d['i']].get('heard')!r} | off {d['off']['tool']} "
                  f"{json.dumps(d['off']['args'])[:60]} | on {d['on']['tool']} "
                  f"{json.dumps(d['on']['args'])[:80]}")
    print(f"full lines: {a.out}")


if __name__ == "__main__":
    main()
    import os
    os._exit(0)
