"""Is the paid wake check (ElevenLabs Scribe on an unsure wake's clip) worth its price?
Measured on his own data (owner rule 2: paid only if clearly better and cheap).

  stats   free: real wakes (data/voice_log/index.jsonl), false-wake checks (data/jarvis.log*),
          the gates in jarvis/wakecheck.py and variants, cost before / after.
  rehear  free, GPU: local Whisper (its own whisper-server on 8797, large-v3, the same
          request as Jarvis) for clips without a cached hearing. Refuses during a game
          (a design rule). Stops the server at the end.
  paid    ElevenLabs Scribe batch on trimmed / no-keyterm versions of the clips. Hard cap
          (--cap, default $0.15 for the whole eval, ledger lines with purpose "wake check
          eval" counted). Every answer is saved as it comes (a rerun never repeats a paid
          call that has an answer). --dry shows what it would send and what it costs.

Hearings cache: data/eval/wake_check_cache.json. Results: data/eval/wake_check_<time>.json.

  .venv\\Scripts\\python scripts\\eval_wake_check.py stats [--until "2026-11-20 13:00"]
  .venv\\Scripts\\python scripts\\eval_wake_check.py rehear [--limit 2]
  .venv\\Scripts\\python scripts\\eval_wake_check.py paid --variant tail1.1_nokt [--limit 2] [--dry]
"""
from __future__ import annotations

import argparse
import ast
import json
import re
import subprocess
import sys
import time
import wave
from datetime import datetime, timedelta
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from jarvis import wakecheck  # noqa: E402
from jarvis.listener import wake_heard_ok  # noqa: E402

DATA = ROOT / "data"
VL = DATA / "voice_log"
LOGS = [DATA / "jarvis.log.2", DATA / "jarvis.log.1", DATA / "jarvis.log"]
OUT = DATA / "eval"
CACHE = OUT / "wake_check_cache.json"
LEDGER = DATA / "spend.jsonl"
PURPOSE = "wake check eval"
PORT = 8797
RATE = 16000
USD_TO_INR = 88.0
PAID_CAP = 0.15

# Variants for the paid test: (seconds kept from the END of the clip or None = all, keyterm)
VARIANTS = {
    "full_kt": (None, True),          # as Jarvis does it today (baseline for this run)
    "full_nokt": (None, False),
    "tail1.1_kt": (1.1, True),
    "tail1.1_nokt": (1.1, False),
    "tail0.9_nokt": (0.9, False),
    "tail1.3_kt": (1.3, True),
    "full_kt_rep2": (None, True),     # the baseline again: how much Scribe itself varies
}


# ---- files -------------------------------------------------------------------------------

def read_wav(p: Path) -> np.ndarray:
    with wave.open(str(p), "rb") as w:
        sr, n = w.getframerate(), w.getnframes()
        a = np.frombuffer(w.readframes(n), np.int16).astype(np.float32) / 32768
    if sr != RATE:
        idx = np.linspace(0, len(a) - 1, int(len(a) * RATE / sr))
        a = np.interp(idx, np.arange(len(a)), a).astype(np.float32)
    return a


def wav_bytes(a: np.ndarray) -> bytes:
    import io
    b = io.BytesIO()
    with wave.open(b, "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(RATE)
        w.writeframes((np.clip(a, -1, 1) * 32767).astype("<i2").tobytes())
    return b.getvalue()


def load_cache() -> dict:
    try:
        return json.loads(CACHE.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {"whisper": {}, "scribe": {}}


def save_cache(c: dict) -> None:
    OUT.mkdir(parents=True, exist_ok=True)
    tmp = CACHE.with_suffix(".tmp")
    tmp.write_text(json.dumps(c, indent=1, ensure_ascii=False), encoding="utf-8")
    tmp.replace(CACHE)


def clip_path(rid: str) -> Path:
    return VL / rid[:8] / f"{rid}_wake.wav"


# ---- the data ----------------------------------------------------------------------------

def index_rows() -> list[dict]:
    return [json.loads(l) for l in (VL / "index.jsonl").read_text(encoding="utf-8").splitlines()
            if l.strip()]


def real_wakes(rows: list[dict], until: datetime | None) -> list[dict]:
    """Rows whose wake_heard is ONE hearing that says "Hey Jarvis" (the coordinator's
    definition; rows listing both hearings were not confirmed)."""
    out = []
    for r in rows:
        heard = str((r.get("wake") or {}).get("wake_heard") or "")
        if not heard.startswith(("scribe:", "whisper:")):
            continue
        if "; scribe:" in heard or "; whisper:" in heard:
            continue
        if until and datetime.strptime(r["t"], "%Y-%m-%d %H:%M:%S") > until:
            continue
        src, _, text = heard.partition(": ")
        if wake_heard_ok(src, text, loose=True):
            out.append(dict(r, confirmed_by=src, confirmed_text=text))
    return out


def dropped_with_audio(rows: list[dict], until: datetime | None) -> list[dict]:
    """False wakes whose clip was saved: listens dropped by the check itself."""
    out = []
    for r in rows:
        if not str(r.get("dropped") or "").startswith("the wake clip has no"):
            continue
        if until and datetime.strptime(r["t"], "%Y-%m-%d %H:%M:%S") > until:
            continue
        if clip_path(r["id"]).exists():
            out.append(r)
    return out


_TS = re.compile(r"^(\d{4}-\d\d-\d\d \d\d:\d\d:\d\d),(\d{3}) \w+ (.*)$")
_HEARD = re.compile(r"(whisper|scribe): ('(?:[^'\\]|\\.)*'|\"(?:[^\"\\]|\\.)*\")")
_PERS = re.compile(r"wake word caught by the personal model \(([\d.]+); stock ([\d.]+)")
_MUSIC = re.compile(r"maybe the wake word over the PC's sound \(his model ([\d.]+), stock ([\d.]+)")
_WAKE = re.compile(r"^wake ([\d.]+), voice (-?[\d.]+), PC sound check: (\w+) \(([\d.]+)x\)(, PC playing sound)?")
_FRAME = re.compile(r"PC sound check, frame by frame: (\w+) \((\d+) frames")
_FINAL = re.compile(r"^final '")


def parse_logs(until: datetime | None) -> list[dict]:
    """Every wake check in the logs with the signals logged just before it."""
    events, cur, last_final = [], None, None
    for path in LOGS:
        if not path.exists():
            continue
        with open(path, encoding="utf-8", errors="replace") as f:
            for line in f:
                m = _TS.match(line.rstrip("\n"))
                if not m:
                    continue
                t = datetime.strptime(m.group(1), "%Y-%m-%d %H:%M:%S") + \
                    timedelta(milliseconds=int(m.group(2)))
                if until and t > until:
                    break
                msg = m.group(3)
                if _FINAL.match(msg):
                    last_final = t
                    continue
                mp, mm = _PERS.search(msg), _MUSIC.search(msg)
                if mp or mm:
                    mx = mp or mm
                    cur = {"t": t, "personal": float(mx.group(1)), "music": bool(mm),
                           "last_final": last_final}
                    continue
                mw = _WAKE.match(msg)
                if mw:
                    if cur is None or "stock" in cur or (t - cur["t"]).total_seconds() > 1:
                        cur = {"t": t, "personal": None, "music": False,
                               "last_final": last_final}
                    cur.update(stock=float(mw.group(1)), voice=float(mw.group(2)),
                               echo=mw.group(3), excess=float(mw.group(4)),
                               playing=bool(mw.group(5)))
                    continue
                if cur is None:
                    continue
                mf = _FRAME.search(msg)
                if mf:
                    cur.update(frame=mf.group(1), frames=int(mf.group(2)))
                elif msg.startswith("loud PC sound"):
                    cur["loud"] = True
                elif msg.startswith("soft wake:"):
                    cur["soft"] = True
                elif msg.startswith("ignored: the wake clip has no") or \
                        msg.startswith("unsure wake confirmed: the wake clip says"):
                    if (t - cur["t"]).total_seconds() > 8:
                        continue
                    ev = dict(cur, t_out=t)
                    if msg.startswith("ignored"):
                        ev["outcome"] = "false"
                        for src, rep in _HEARD.findall(msg):
                            try:
                                ev[src] = ast.literal_eval(rep)
                            except (ValueError, SyntaxError):
                                ev[src] = rep[1:-1]
                    else:
                        ev["outcome"] = "confirmed"
                        q = msg.split("says ", 1)[1].strip()
                        try:
                            q = ast.literal_eval(q)
                        except (ValueError, SyntaxError):
                            q = q.strip("'\"")
                        ev["said"] = q
                    events.append(ev)
                    cur = None
    return events


def attach_signals(real: list[dict], events: list[dict]) -> int:
    """Each real wake gets the logged signals of its "unsure wake confirmed" line."""
    conf = [e for e in events if e["outcome"] == "confirmed"]
    n = 0
    for r in real:
        t = datetime.strptime(r["t"], "%Y-%m-%d %H:%M:%S")
        want = f"{r['confirmed_by']}: {r['confirmed_text']}"
        best = None
        for e in conf:
            dt = (t - e["t_out"]).total_seconds()
            if -2 <= dt <= 60 and e.get("said") == want:
                if best is None or e["t_out"] > best["t_out"]:
                    best = e
        if best is not None:
            r["sig"] = best
            n += 1
    return n


# ---- gates -------------------------------------------------------------------------------

def secs_since_final(sig: dict | None) -> float | None:
    if not sig or not sig.get("last_final"):
        return None
    return (sig["t"] - sig["last_final"]).total_seconds()


def gate_scores(name, gate, real, false_events):
    """gate(text, sig) -> True = Scribe is asked. Real wakes confirmed by Whisper are kept
    whatever the gate says; real wakes confirmed by Scribe are kept only when asked."""
    kept = 0
    lost = []
    for r in real:
        w = r.get("whisper_now")
        v = wakecheck.whisper_verdict(w or "", loose=bool((r.get("sig") or {}).get("soft")))
        if v == "yes" or gate(w, r.get("sig")):
            kept += 1
        else:
            lost.append(w)
    paid = sum(1 for e in false_events if gate(e.get("whisper"), e))
    return {"name": name, "real_kept": kept, "real": len(real), "lost": lost,
            "false_paid": paid, "false": len(false_events)}


def main_stats(a) -> int:
    until = datetime.strptime(a.until, "%Y-%m-%d %H:%M") if a.until else None
    rows = index_rows()
    real = real_wakes(rows, until)
    cache = load_cache()
    miss = []
    for r in real:
        w = cache["whisper"].get(r["id"])
        if w is None and r["confirmed_by"] == "whisper":
            w = r["confirmed_text"]
        r["whisper_now"] = w
        if w is None:
            miss.append(r["id"])
    events = parse_logs(until)
    joined = attach_signals(real, events)
    false_ev = [e for e in events if e["outcome"] == "false"]
    false_w = [e for e in false_ev if "whisper" in e]
    false_scribe_only = [e for e in false_ev if "whisper" not in e]
    by_scribe = [r for r in real if r["confirmed_by"] == "scribe"]
    print(f"real wakes: {len(real)} (confirmed by Scribe only: {len(by_scribe)}); "
          f"no Whisper hearing cached for {len(miss)}; log signals found for {joined}")
    print(f"false-wake checks in the logs: {len(false_ev)} ({len(false_w)} with a Whisper "
          f"hearing, {len(false_scribe_only)} Scribe only: Whisper off or failed)")
    res = {"until": a.until, "real": len(real), "real_by_scribe": len(by_scribe),
           "false_checks": len(false_ev), "false_with_whisper": len(false_w),
           "false_scribe_only": len(false_scribe_only), "gates": []}

    def g_now(t, s):                       # today: Scribe always
        return True

    def g_b(t, s):                         # rule (b), the module's policy
        return wakecheck.whisper_verdict(t or "", loose=bool((s or {}).get("soft"))) == "maybe"

    def g_a(t, s):                         # rule (a): (b) without the short-hearing clause
        return wakecheck.whisper_verdict(t or "", loose=bool((s or {}).get("soft")),
                                         max_words=0) == "maybe"

    def make(max_words, near):
        def g(t, s):
            return wakecheck.whisper_verdict(t or "", loose=bool((s or {}).get("soft")),
                                             max_words=max_words, near=near) == "maybe"
        return g

    gates = [("today: always", g_now), ("(a) jarvis-like word or hey or empty", g_a),
             ("(b) (a) or <= 4 words [module]", g_b)]
    for mw in (2, 3, 4, 5):
        for near in (2, 3):
            gates.append((f"near<={near} or <={mw} words", make(mw, near)))
    print("\nGates on Whisper's words (Scribe asked when True):")
    for name, g in gates:
        s = gate_scores(name, g, real, false_w)
        res["gates"].append({k: v for k, v in s.items() if k != "lost"} |
                            {"lost": s["lost"][:10]})
        print(f"  {name:38} real kept {s['real_kept']:3}/{s['real']}  false checks still "
              f"paid {s['false_paid']:4}/{s['false']} ({100 * s['false_paid'] / max(1, s['false']):.0f}%)"
              f"  lost: {s['lost'][:4]}")

    # Signals: how the real wakes and the false checks differ (for gate idea iii).
    def describe(group, label):
        sig = [r.get("sig") if "sig" in r or "t_out" not in r else r for r in group]
        sig = [s for s in sig if s]
        if not sig:
            return
        def frac(f):
            return sum(1 for s in sig if f(s)) / len(sig)
        def q(key):
            v = sorted(s[key] for s in sig if s.get(key) is not None)
            if not v:
                return "-"
            return f"{v[0]:.2f}/{v[len(v) // 4]:.2f}/{v[len(v) // 2]:.2f}/{v[-1]:.2f}"
        ss = sorted(x for x in (secs_since_final(s) for s in sig) if x is not None)
        print(f"  {label:12} n={len(sig):4} playing {frac(lambda s: s.get('playing')):.0%} "
              f"music-path {frac(lambda s: s.get('music')):.0%} soft {frac(lambda s: s.get('soft')):.0%} "
              f"loud {frac(lambda s: s.get('loud')):.0%} frame=voice {frac(lambda s: s.get('frame') == 'voice'):.0%} "
              f"echo=voice {frac(lambda s: s.get('echo') == 'voice'):.0%}")
        print(f"  {'':12} stock min/q1/med/max {q('stock')}  voice {q('voice')}  "
              f"personal {q('personal')}  s since last command med "
              f"{ss[len(ss) // 2] if ss else '-'}")
    print("\nSignals (min/q1/median/max):")
    describe(real, "real wakes")
    describe(false_w, "false checks")
    # The paid test: each Scribe variant on the real wakes and the false wakes with audio.
    false_audio = {r["id"]: r for r in dropped_with_audio(rows, until)}
    res["paid"] = {}
    if cache.get("scribe"):
        print("\nScribe variants (real: says Hey Jarvis / sent; policy: Whisper yes or "
              "Whisper maybe + this Scribe yes; false: wrongly says Hey Jarvis):")
    for var, got in sorted(cache.get("scribe", {}).items()):
        tail, kt = VARIANTS.get(var, (None, True))
        r_ok = r_n = pol = 0
        missed = []
        for r in real:
            g = got.get(r["id"])
            if not g or g.get("error"):
                continue
            r_n += 1
            ok = wake_heard_ok("scribe", g["text"] or "")
            r_ok += ok
            v = wakecheck.whisper_verdict(r["whisper_now"] or "",
                                          loose=bool((r.get("sig") or {}).get("soft")))
            if v == "yes" or (v == "maybe" and ok):
                pol += 1
            elif r["confirmed_by"] == "scribe":
                missed.append((r["id"], r["whisper_now"], g["text"]))
        f_n = sum(1 for i in false_audio if got.get(i) and not got[i].get("error"))
        f_yes = [(i, got[i]["text"]) for i in false_audio
                 if got.get(i) and not got[i].get("error")
                 and wake_heard_ok("scribe", got[i]["text"] or "")]
        secs = sum(g.get("seconds", 0) for g in got.values())
        n = max(1, len(got))
        res["paid"][var] = {"real_yes": r_ok, "real_sent": r_n, "policy_kept": pol,
                            "false_yes": len(f_yes), "false_sent": f_n,
                            "avg_seconds": round(secs / n, 3), "keyterm": kt,
                            "missed": missed, "false_yes_list": f_yes}
        print(f"  {var:13} real {r_ok:3}/{r_n}  policy kept {pol:3}/{len(real)}  false yes "
              f"{len(f_yes)}/{f_n}  avg {secs / n:.2f} s  keyterm {kt}")
        for m in missed[:6]:
            print(f"      missed {m}")
    if a.save:
        OUT.mkdir(parents=True, exist_ok=True)
        p = OUT / f"wake_check_{time.strftime('%Y%m%d-%H%M')}.json"
        p.write_text(json.dumps(res, indent=1, ensure_ascii=False, default=str), encoding="utf-8")
        print("saved", p)
    return 0


def eval_spent() -> float:
    """Dollars already spent by this eval (ledger lines with its purpose)."""
    total = 0.0
    try:
        with open(LEDGER, encoding="utf-8") as f:
            for line in f:
                if PURPOSE in line:
                    try:
                        d = json.loads(line)
                    except ValueError:
                        continue
                    if d.get("purpose") == PURPOSE:
                        total += float(d.get("usd") or 0)
    except OSError:
        pass
    return total


def cut(audio: np.ndarray, tail_s: float | None) -> np.ndarray:
    if tail_s is None:
        return audio
    return wakecheck.trim_for_scribe(audio, RATE, tail_s)


def paid_clips(until: datetime | None) -> list[tuple[str, str]]:
    """(id, kind) for the paid test: every real wake, then the false wakes with audio."""
    rows = index_rows()
    out = [(r["id"], "real") for r in real_wakes(rows, until)]
    out += [(r["id"], "false") for r in dropped_with_audio(rows, until)]
    return out


def main_paid(a) -> int:
    from jarvis import scribe as scribe_mod
    from jarvis import spend
    until = datetime.strptime(a.until, "%Y-%m-%d %H:%M") if a.until else None
    tail, kt = VARIANTS[a.variant]
    clips = paid_clips(until)
    cache = load_cache()
    done = cache["scribe"].setdefault(a.variant, {})
    todo = [(rid, k) for rid, k in clips if rid not in done]
    if a.limit:
        todo = todo[:a.limit]
    secs = sum(len(cut(read_wav(clip_path(rid)), tail)) / RATE for rid, _ in todo)
    cost = spend.scribe_cost(secs, "scribe_v3", 1 if kt else 0)
    spent = eval_spent()
    print(f"{a.variant}: {len(todo)} clips to send ({len(done)} already have an answer), "
          f"{secs:.1f} s, about ${cost:.4f}; this eval spent ${spent:.4f} of ${a.cap:.2f}")
    if a.dry or not todo:
        return 0
    if spent + cost > a.cap:
        print("refused: that would pass the cap")
        return 2
    spend.enable()
    orig = spend.record

    def record(api, model, units, usd, purpose, command=None, now=None):
        return orig(api, model, units, usd, PURPOSE, command, now)
    spend.record = record                       # the normal ledger, this eval's purpose
    sc = scribe_mod.Scribe({"cloud_mode": "batch", "cloud_model": "scribe_v3",
                            "cloud_timeout": 8.0})
    if not sc.has_key:
        print("no ElevenLabs key in the user environment")
        return 2
    for i, (rid, kind) in enumerate(todo, 1):
        audio = cut(read_wav(clip_path(rid)), tail)
        c1 = spend.scribe_cost(len(audio) / RATE, "scribe_v3", 1 if kt else 0)
        if eval_spent() + c1 > a.cap:
            print("stopped at the cap")
            break
        t0 = time.perf_counter()
        try:
            text = sc.transcribe(audio, ["Jarvis"] if kt else [], language="en")
            err = None
        except Exception as e:                  # ScribeError never carries the key
            text, err = None, f"{type(e).__name__}: {e}"[:160]
        ms = round((time.perf_counter() - t0) * 1000)
        done[rid] = {"kind": kind, "text": text, "error": err, "ms": ms,
                     "seconds": round(len(audio) / RATE, 2)}
        save_cache(cache)                       # every paid answer kept at once
        print(f"  {i:3}/{len(todo)} {kind:5} {rid} {ms:5} ms {text if err is None else err!r}")
        if err and "credit" in err:
            break
        time.sleep(0.1)
    print(f"this eval spent ${eval_spent():.4f} in all")
    return 0


class WhisperServer:
    """Its own whisper-server (same binary, model and request as Jarvis) on PORT."""

    def __init__(self):
        from jarvis.config import load_config
        wc = load_config()["stt"]["whisper"]
        exe, model = ROOT / wc["exe"], ROOT / wc["large_model"]
        self.url = f"http://127.0.0.1:{PORT}"
        self.proc = subprocess.Popen(
            [str(exe), "-m", str(model), "--host", "127.0.0.1", "--port", str(PORT),
             "-l", "en", "-nt", "-t", "4"], stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL, creationflags=subprocess.CREATE_NO_WINDOW)
        t0 = time.monotonic()
        while time.monotonic() - t0 < 90:
            try:
                self.hear(np.zeros(8000, np.float32))
                return
            except Exception:
                if self.proc.poll() is not None:
                    break
                time.sleep(0.5)
        self.stop()
        raise RuntimeError("whisper-server didn't start")

    def hear(self, a: np.ndarray) -> str:
        import requests
        r = requests.post(self.url + "/inference",
                          files={"file": ("a.wav", wav_bytes(a), "audio/wav")},
                          data={"response_format": "json", "temperature": "0.0"}, timeout=30)
        r.raise_for_status()
        return str(r.json().get("text", "")).strip()

    def stop(self):
        self.proc.terminate()
        try:
            self.proc.wait(5)
        except subprocess.TimeoutExpired:
            self.proc.kill()


def main_rehear(a) -> int:
    from jarvis import games
    g = games.gpu_game()
    if g:
        print(f"refused: {g} is running (rule 31: no GPU during a game)")
        return 2
    cache = load_cache()
    rows = index_rows()
    ids = [r["id"] for r in real_wakes(rows, None)] + \
        [r["id"] for r in dropped_with_audio(rows, None)]
    key = "whisper" if a.tail is None else f"whisper_tail{a.tail:g}"
    have = cache.setdefault(key, {})
    todo = [i for i in ids if i not in have]
    if a.limit:
        todo = todo[:a.limit]
    print(f"{len(todo)} clips to hear ({key})")
    if not todo:
        return 0
    srv = WhisperServer()
    try:
        for i, rid in enumerate(todo, 1):
            if games.gpu_game():
                print("a game started: stopping")
                break
            have[rid] = srv.hear(cut(read_wav(clip_path(rid)), a.tail))
            print(f"  {i}/{len(todo)} {rid} {have[rid]!r}")
            if i % 10 == 0:
                save_cache(cache)
    finally:
        srv.stop()
        save_cache(cache)
    return 0


def main(argv=None) -> int:
    ap = argparse.ArgumentParser()
    sub = ap.add_subparsers(dest="cmd", required=True)
    s = sub.add_parser("stats")
    s.add_argument("--until", default="")
    s.add_argument("--save", action="store_true")
    p = sub.add_parser("paid")
    p.add_argument("--variant", choices=sorted(VARIANTS), required=True)
    p.add_argument("--until", default="2026-11-20 13:00")
    p.add_argument("--limit", type=int, default=0)
    p.add_argument("--cap", type=float, default=PAID_CAP)
    p.add_argument("--dry", action="store_true")
    r = sub.add_parser("rehear")
    r.add_argument("--limit", type=int, default=0)
    r.add_argument("--tail", type=float, default=None)
    a = ap.parse_args(argv)
    sys.stdout.reconfigure(encoding="utf-8")
    if a.cmd == "stats":
        return main_stats(a)
    if a.cmd == "paid":
        return main_paid(a)
    if a.cmd == "rehear":
        return main_rehear(a)
    return 1


if __name__ == "__main__":
    raise SystemExit(main())
