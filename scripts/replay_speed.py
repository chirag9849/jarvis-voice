"""His saved voice clips once more through the real pipeline, at speaking speed, with every
action left out: how long from his last word to the moment the action would have been sent,
and is it the same action as then?

    .venv\\Scripts\\python scripts\\replay_speed.py                  # the plan and its cost only
    .venv\\Scripts\\python scripts\\replay_speed.py --run            # the paid run (Jarvis must be off)
    .venv\\Scripts\\python scripts\\replay_speed.py --run --paths before,after --n 20
    .venv\\Scripts\\python scripts\\speed_report.py --file data\\replay.jsonl

Real: the local recognisers, Whisper, ElevenLabs, the local lanes, Claude, all checks.
Left out: the wake word (each clip starts as if it had just been heard), the box, the
turned-down sound, every action (a dry run; and a second net makes each place that would send
a key, a click, a launch or a volume stop with an error). Nothing is learnt or logged: not
the command log, not the voice log, not his habits. Like any command it reads which windows
and tabs are open and sends that line to Claude.

It costs a little: it stops by itself before MAX_USD, checked before every clip and counted
from what the calls really used. Saved clips end where Jarvis stopped listening then, so a
longer wait (part E) can't show what he said after that.
"""
from __future__ import annotations

import argparse
import json
import random
import sys
import time
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "scripts"))

RATE, BLOCK = 16000, 1280
MAX_USD = 0.30
CLAUDE_USD = 0.0018              # one decision and up to two early ones, cache read; the first also writes it
CACHE_USD = 0.012
AFTER_S = 4.0                    # quiet fed after a clip while Jarvis still listens
OVER_S = 25.0                    # a command not over by then is left behind
SKIP = {"jarvis_shutdown", "confirmed", "dictate", "routine", "steps"}
LOCAL = {"rule", "fast", "habit", "quick", "learned"}


def read_jsonl(path: Path) -> list[dict]:
    out = []
    if path.exists():
        for line in path.read_text("utf-8").splitlines():
            try:
                out.append(json.loads(line))
            except ValueError:
                pass
    return [r for r in out if isinstance(r, dict)]


# ---- which clips ---------------------------------------------------------------------------

def pick(commands: list[dict], folder: Path, n: int, seed: int = 294) -> list[dict]:
    """About a third each: what a local lane took, what Claude decided, what was ignored.
    Not: answers to a question (they need it), chat messages, confirmations, dictation."""
    kinds: dict[str, list[dict]] = {"local": [], "claude": [], "ignored": []}
    for r in commands:
        cid, tool = str(r.get("audio") or ""), str(r.get("tool") or "")
        if not cid or r.get("answering") or tool in SKIP or r.get("replaced") or \
                "message" in (r.get("args") or {}):
            continue
        out = str(r.get("outcome") or "")
        kind = "ignored" if out.startswith("ignored") else \
            None if not out.startswith(("done", "answered")) else \
            "local" if r.get("source") in LOCAL else \
            "claude" if r.get("source") == "model" else None
        path = folder / cid[:8] / f"{cid}.wav"
        if kind and path.is_file():
            kinds[kind].append({"id": cid, "path": path, "kind": kind, "tool": tool,
                                "args": r.get("args") or {}})
    rng, out = random.Random(seed), []
    for rows in kinds.values():
        rng.shuffle(rows)
    while len(out) < n and any(kinds.values()):
        for k in ("local", "claude", "ignored"):
            if kinds[k] and len(out) < n:
                out.append(kinds[k].pop())
    return out


def load(path: Path) -> np.ndarray:
    import wave
    with wave.open(str(path), "rb") as w:
        if w.getframerate() != RATE or w.getnchannels() != 1 or w.getsampwidth() != 2:
            raise ValueError("not a 16 kHz mono clip")
        return np.frombuffer(w.readframes(w.getnframes()), np.int16).astype(np.float32) / 32768


def usd(seconds: float) -> float:
    """What one clip may cost on one path."""
    from jarvis import spend
    return spend.scribe_cost(seconds + 1.5, "scribe_v3_live", keyterms=1) + CLAUDE_USD


def order(clips: list[dict], paths: list[str], seed: int = 294) -> list[tuple[dict, str]]:
    """Every clip on every path, right after each other, which one first by a coin."""
    rng, out = random.Random(seed), []
    for c in clips:
        both = list(paths)
        rng.shuffle(both)
        out += [(c, p) for p in both]
    return out


# ---- one clip ------------------------------------------------------------------------------

class Ears:
    """The app as the listener sees it: a real run, so ElevenLabs is used (a dry run keeps
    all audio on the PC). The app itself stays in its dry run."""

    dry_run = False
    stub = True                      # jarvis.early notes when it would act, and doesn't

    def __init__(self, app):
        self._app = app

    def __getattr__(self, name):
        return getattr(self._app, name)


class NoBox:
    """In place of the box: takes every call, shows nothing."""

    class _Done:
        def wait(self, *a):
            return True

    def __getattr__(self, name):
        return lambda *a, **k: self._Done()


def feed(lis, ears, audio: np.ndarray, over, clock=time.monotonic, sleep=time.sleep) -> bool:
    """The clip in 80 ms blocks at speaking speed, then quiet until the command is over.
    False: it never ended."""
    level = float(np.percentile(np.sqrt(np.mean(
        audio[:len(audio) // 320 * 320].reshape(-1, 320) ** 2, axis=1)), 10)) \
        if len(audio) >= 320 else 0.0
    rng = np.random.default_rng(1)

    def quiet() -> np.ndarray:
        return rng.normal(0, min(max(level, 1e-4), 0.01), BLOCK).astype(np.float32)
    lis._follow_request = None
    lis._unsure, lis._wake_clip = False, None
    lis._wake_meta = {"stock": 1.0, "personal": 1.0, "voice": 1.0, "strong": True,
                      "unsure": False}
    lis._app = ears
    whole = audio[:len(audio) // BLOCK * BLOCK].reshape(-1, BLOCK)
    lis._begin(1.0, 1.0, quiet=True)             # quiet: no box to wait for
    t0, k = clock(), 0
    limit = len(whole) * BLOCK / RATE + AFTER_S + OVER_S
    while clock() - t0 < limit:
        lis._step(whole[k] if k < len(whole) else quiet(), ears)
        k += 1
        if lis.state != "listening" and over():
            return True
        wait = t0 + k * BLOCK / RATE - clock()
        if wait > 0:
            sleep(wait)
    return False


def judge(clip: dict, tool: str | None, args: dict, acted: bool) -> str:
    """Against what Jarvis did then with the same clip (it is not always right either)."""
    from jarvis.habits import _action_id
    if clip["kind"] == "ignored":
        return "false act" if acted else "right"
    if not acted and tool != "answer":
        return "missed"
    if clip["tool"] in ("answer", "ask", "web_search"):       # free words: only the kind
        return "right" if tool == clip["tool"] else "wrong"
    return "right" if tool and _action_id(tool, args) == _action_id(
        clip["tool"], clip["args"]) else "wrong"


class Runner:
    def __init__(self, app, lis, max_usd: float = MAX_USD, say=print):
        from jarvis import spend, timing
        self.app, self.lis, self.ears = app, lis, Ears(app)
        self.max_usd, self.say, self.spent = max_usd, say, 0.0
        self.entry: dict | None = None
        self.row: dict | None = None
        # The dry run never calls an action; nothing is kept either.
        app.dry_run = True
        app.overlay = lis.overlay = NoBox()
        for name in ("_learn_after", "_learn", "_learn_note", "_phrase_note", "_credit_note",
                     "shutdown", "_feed_second_brain", "_linger"):
            setattr(app, name, lambda *a, **k: None)
        app.memory.note = lambda *a, **k: None
        app._log_command = lambda entry: setattr(self, "entry", dict(entry))
        lis.voicelog = lis.learner = None
        timing.forbid("The replay sends nothing to Windows.")
        timing.enable({}, sink=lambda row: setattr(self, "row", row))
        real = spend.record

        def record(api, model, units, cost, *a, **k):
            self.spent += float(cost or 0.0)
            return real(api, model, units, cost, *a, **k)
        spend.record = record

    def over(self) -> bool:
        t = getattr(self.lis, "_finisher", None)
        return (t is None or not t.is_alive()) and not self.app._busy.locked()

    def one(self, clip: dict, path: str) -> dict:
        from jarvis import realtime
        self.entry = self.row = None
        self.app._pending = self.app.follow_up = None
        realtime.force(path)
        ended = feed(self.lis, self.ears, load(clip["path"]), self.over)
        entry, row = self.entry or {}, dict(self.row or {"ms": {}, "end": "none"})
        ms = row["ms"]
        if "dispatch" in ms:
            ms.setdefault("effect", ms["dispatch"])      # the moment it would have been sent
        acted = "dispatch" in ms
        row.update(source="replay", path=path, pair=clip["id"], was=clip["kind"],
                   result="unchecked" if acted else row.get("result", "ignored"),
                   judge=judge(clip, entry.get("tool"), entry.get("args") or {}, acted))
        if not ended:
            row["end"] = "never ended"
        return row

    def run(self, jobs: list[tuple[dict, str]], write) -> list[dict]:
        rows, dearest = [], 0.0
        for k, (clip, path) in enumerate(jobs, 1):
            need = usd(clip["path"].stat().st_size / (2 * RATE)) + (CACHE_USD if k == 1 else 0)
            if self.spent + max(need, dearest) > self.max_usd:
                self.say(f"Stopped at {k - 1} of {len(jobs)}: the next one could pass "
                         f"${self.max_usd:.2f}.")
                break
            was = self.spent
            row = self.one(clip, path)
            dearest = max(dearest, self.spent - was)
            write(row)
            rows.append(row)
            m = row["ms"]
            ms = m["effect"] - m["last_word"] if "effect" in m and "last_word" in m else None
            self.say(f"{k:>3} of {len(jobs)}  {clip['kind']:8}{path:8}{row['judge']:10}"
                     f"{'' if ms is None else f'{ms} ms':>10}   ${self.spent:.3f} so far")
        return rows


def build():
    """The real brain, ears and lanes, without the box, the mic, or any background part."""
    from jarvis import app as app_mod
    from jarvis import defaults, extras, fastlane, games, realtime, spend, vocab
    from jarvis.apphooks import AppHooks
    from jarvis.cloud_brain import make_brain
    from jarvis.config import load_config
    from jarvis.listener import Listener
    from jarvis.scribe import make_scribe
    from jarvis.voiceid import VoiceID
    if app_mod._is_running(app_mod.JARVIS_MUTEX):
        raise SystemExit("Jarvis is running. Say \"Hey Jarvis, shut down\" first, then run "
                         "this again: both need Whisper and the speech models.")
    cfg = load_config()
    games.configure(cfg)
    if games.gpu_game():
        raise SystemExit("A game is running. Try again after it.")
    spend.enable(cfg.get("spend"))
    vocab.enable(bool(cfg["stt"].get("vocab", {}).get("enabled", True)))
    defaults.enable()
    app = app_mod.Jarvis(cfg, dry_run=True)
    brain = make_brain(cfg["llm"], speed=cfg.get("speed"))
    brain.cancel = app._cancel
    brain.start()
    app.brain = brain
    if cfg["stt"].get("whisper", {}).get("enabled", True):
        from jarvis.whisper import Whisper
        w = Whisper(cfg["stt"]["whisper"])
        try:
            w.start()
            app.whisper = w
        except Exception as e:
            print(f"Whisper didn't start ({type(e).__name__}): the local hearing is Parakeet.")
            w.stop()
    app.scribe = make_scribe(cfg["stt"])
    lis = Listener(cfg, app.overlay, VoiceID(cfg["voice"]))
    app.listener = lis
    lis._running = True
    app._start_learning()
    app._start_habits()
    app.hooks, app.extras_on = AppHooks(app), True
    extras.enable_all(cfg, app.hooks, start=False)
    if not fastlane.enabled():
        fastlane.enable(cfg.get("fastlane"), app.tools)
    realtime.configure(cfg.get("realtime"))
    return app, lis


def main(argv=None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--run", action="store_true", help="the paid run")
    ap.add_argument("--n", type=int, default=20, help="clips")
    ap.add_argument("--paths", default="before", help="before | before,after")
    ap.add_argument("--parts", default="", help="parts to try as 'after', e.g. prepare,"
                    "smart_end (else those switched on in config.toml)")
    ap.add_argument("--max-usd", type=float, default=MAX_USD)
    cli = ap.parse_args(argv)
    from jarvis import realtime, voicelog
    from jarvis.config import DATA_DIR, load_config
    paths = [p for p in cli.paths.split(",") if p in ("before", "after")]
    parts = [p for p in cli.parts.split(",") if p]
    if set(parts) - set(realtime.PARTS):
        print("Parts:", ", ".join(realtime.PARTS))
        return 2
    cap = min(cli.max_usd, MAX_USD)
    clips = pick(read_jsonl(DATA_DIR / "command_log.jsonl"), voicelog.FOLDER, cli.n)
    jobs = order(clips, paths)
    sec = sum(c["path"].stat().st_size / (2 * RATE) for c, _ in jobs)
    print(f"{len(clips)} clips on {' and '.join(paths)}: {len(jobs)} runs, {sec / 60:.1f} "
          f"minutes of audio, about {(sec + 6 * len(jobs)) / 60:.0f} minutes in all.")
    print(f"About ${sum(usd(c['path'].stat().st_size / (2 * RATE)) for c, _ in jobs) + CACHE_USD:.2f}"
          f" at most; it stops by itself before ${cap:.2f}. No action is carried out.")
    if not cli.run:
        print("Nothing was sent. Add --run to do it.")
        return 0
    if not jobs:
        print("No saved clips fit.")
        return 1
    app, lis = build()
    chosen = {p: True for p in parts}
    if chosen:
        realtime.configure({**dict(load_config().get("realtime") or {}),
                            **{p: False for p in realtime.PARTS}, **chosen})
    out = DATA_DIR / "replay.jsonl"

    def write(row: dict) -> None:
        with out.open("a", encoding="utf-8") as f:
            f.write(json.dumps(row, separators=(",", ":")) + "\n")
    runner = Runner(app, lis, cap)
    try:
        rows = runner.run(jobs, write)
    except KeyboardInterrupt:
        rows = []
        print("Stopped.")
    finally:
        realtime.force(None)
        lis._running = False
        lis._close_live("the replay is over")
        for part in (app.whisper, app.brain):
            try:
                if part is not None:
                    part.stop()
            except Exception:
                pass
    import speed_report
    print(speed_report.report(rows))
    print(f"Cost: ${runner.spent:.3f}. Records: {out}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
