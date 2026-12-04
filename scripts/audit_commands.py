"""python scripts/audit_commands.py [out.jsonl] [phrase ...]  (2026-11-24, owner: "go
through my list of commands and see what each of them is supposed to respond to and what
each of them is actually responding to").

Audit: every example phrase on the commands page through Jarvis's real voice decision
(rules, answers, feature modules, fast / habit / quick lanes, split, Claude), stopped
right before anything runs. Writes one JSON line per phrase. Never acts, never writes
data/ (memory writes and pattern files patched away)."""
import json
import logging
import sys
import threading
import time
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
import tempfile
SCRATCH = Path(tempfile.gettempdir()) / "jarvis_audit"
SCRATCH.mkdir(exist_ok=True)
OUT = SCRATCH / (sys.argv[1] if len(sys.argv) > 1 else "audit_out.jsonl")
ONLY = sys.argv[2:]          # optional phrases to run instead of the catalog

logging.basicConfig(filename=str(SCRATCH / "audit.log"), level=logging.INFO,
                    format="%(asctime)s %(name)s %(levelname)s %(message)s")

from jarvis import config as jcfg  # noqa: E402

cfg = jcfg.load() if hasattr(jcfg, "load") else jcfg.load_config()
cfg["llm"]["backup"] = "off"            # never start a second local model server

from jarvis import app as japp, catalog, extras, patterns, spend  # noqa: E402

patterns.FILE = SCRATCH / "patterns.json"
patterns.REPORT = SCRATCH / "patterns.md"
spend.enable(cfg.get("spend"))          # the audit's Claude calls go in the real ledger


class Decided(Exception):
    pass


def build():
    j = japp.Jarvis.__new__(japp.Jarvis)
    j.cfg = cfg
    j.dry_run = True
    from jarvis.memory import Memory
    from jarvis.tools import Tools
    j.memory = Memory()
    j.memory.note = lambda *a, **k: None
    j.memory.save = lambda *a, **k: True
    j.tools = Tools(cfg, j.memory)
    j.overlay = mock.MagicMock()
    j.brain = None
    j.listener = None
    j.whisper = None
    j._busy = threading.Lock()
    j._stopping = False
    j.credit_check = False
    j._pending = None
    j.extras_on = True
    j._held_box = False
    j.follow_up = None
    j._cancel = threading.Event()
    j._ctx = None
    j._last_cmd = None
    j.ducker = None
    j._duck = None
    from jarvis import guardian, vocab, defaults
    guardian.enable(cfg.get("guardian"))
    vocab.enable(True)
    defaults.enable()
    from jarvis import learnlocal
    j.lane = learnlocal.LocalLane(japp.DATA_DIR, dict(cfg.get("learn") or {}))
    from jarvis import quicklane, habits
    quicklane.enable(True)
    patterns.enable(True)
    habits.enable(dict(cfg.get("habits") or {}))
    habits.start(busy=lambda: False, write_file=False)
    # Feature modules: enable() as extras.enable_all does, but never start() (no
    # threads, no Telegram polling next to the real Jarvis).
    import inspect
    hooks = mock.MagicMock()
    hooks.app = j
    for name in extras.MODULES:
        if name == "telegram_link":
            continue
        mod = extras._load(name)
        if mod is None:
            continue
        settings = extras.section(cfg, name)
        settings.setdefault("browser", cfg["general"].get("browser"))
        settings.setdefault("model", cfg["llm"].get("claude_model", "claude-haiku-5-5"))
        fn = getattr(mod, "enable", None)
        if fn is None:
            continue
        params = inspect.signature(fn).parameters
        extra = {"hooks": hooks, "browser": cfg["general"].get("browser"),
                 "memory": j.memory, "tools": j.tools}
        try:
            fn(settings, **{k: v for k, v in extra.items() if k in params})
        except Exception:
            logging.exception("enable %s", name)
    extras._on = True
    from jarvis.cloud_brain import make_brain
    b = make_brain(cfg["llm"])
    b.start()
    j.brain = b
    return j


def record(entry, name, args, how):
    raise Decided((name, args, how))


def run_one(j, text):
    entry = {"heard": text}
    meta = {"alt": text, "strong": True}
    seen = {}

    def feed(t, name, args, m):
        raise Decided((name, args, "decided"))

    def stopped(t, e):
        raise Decided(("STOP", {}, "stop word"))

    def flash(msg, *a, **k):
        seen.setdefault("flash", []).append(str(msg)[:200])

    def ask_back(t, q, *a, **k):
        raise Decided(("ASK", {"question": q}, "ask"))

    with mock.patch.object(j, "_feed_second_brain", feed), \
            mock.patch.object(j, "_stopped", stopped), \
            mock.patch.object(j, "_flash", flash), \
            mock.patch.object(j, "_ask_back", ask_back), \
            mock.patch.object(j, "_run_decided", lambda *a, **k: None), \
            mock.patch.object(j, "_run_plan", lambda *a, **k: None), \
            mock.patch.object(j, "_ask_confirm", lambda *a, **k: None), \
            mock.patch.object(j, "_linger", lambda *a, **k: None, create=True):
        t0 = time.monotonic()
        try:
            j._decide_and_act(text, 0.0, None, entry, meta)
            got = ("NONE", {}, "returned")
        except Decided as d:
            got = d.args[0]
        except Exception as e:  # noqa: BLE001
            got = ("ERROR", {"error": repr(e)[:300]}, "error")
        ms = round((time.monotonic() - t0) * 1000)
    keep = {k: entry.get(k) for k in ("lane", "brain", "source", "model_said", "split",
                                       "outcome", "tool")
            if entry.get(k) is not None}
    return {"tool": got[0], "args": got[1], "how": got[2], "ms": ms, "entry": keep,
            "flash": seen.get("flash")}


def main():
    j = build()
    rows = []
    if ONLY:
        rows = [{"bucket": "-", "action": "-", "title": "-", "does": "-", "say": s}
                for s in ONLY]
    else:
        for e in catalog.entries():
            for s in e["say"]:
                rows.append({"bucket": e["bucket"], "action": e["action"],
                             "title": e.get("title", ""), "does": e["does"], "say": s})
    done = set()
    if OUT.exists() and not ONLY:
        for line in OUT.read_text(encoding="utf-8").splitlines():
            try:
                r = json.loads(line)
                done.add((r["action"], r["say"]))
            except Exception:
                pass
    with open(OUT, "a" if not ONLY else "w", encoding="utf-8") as f:
        for i, r in enumerate(rows):
            if (r["action"], r["say"]) in done:
                continue
            res = run_one(j, r["say"])
            r.update(res)
            f.write(json.dumps(r, ensure_ascii=False, default=str) + "\n")
            f.flush()
            print(f"{i + 1}/{len(rows)} {r['say']!r} -> {res['tool']} {res['args']}"[:220],
                  flush=True)


if __name__ == "__main__":
    main()
    import os
    os._exit(0)
