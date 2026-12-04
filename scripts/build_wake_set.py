"""Wake-word training clips from the owner's real use, and a checked retrain.

Design note: "use those [my commands] to train the model with all my logs so
that it becomes better at detecting my voice". The voice log (jarvis.voicelog) keeps, per
command, the clip that woke Jarvis (<id>_wake.wav, the 1.68 s before the wake fired, as
the wake models heard it) and the command audio (<id>.wav). With the command log's
outcome they become:

  pos_live_<id>.wav   a real "Hey Jarvis": the command was carried out / answered / asked
                      back, his voice or the stock model was sure (or the wake check
                      heard "Jarvis", or two hearings agree on a clear command), not the
                      PC's own sound, not an action he undid at once
  neg_live_<id>.wav   a false wake: the wake check found no "Hey Jarvis", or the words
                      were ignored, weren't a command, and he didn't try again; never
                      when any hearing has a Jarvis-like word or a "Hey ..." start
  neg_talk_<id>.wav   the command audio itself (his voice, real room, never "Hey
                      Jarvis"): more of his own talk, the personal model's weak spot
                      (a design rule); back at the mic's level (the log's copy has a gain)

Left out: everything heard while the mic was broken (EXCLUDE, also written to
data/wake_train/exclude.json so every retrain drops those live windows too), follow-ups
(no wake), "nothing heard", anything with "Jarvis" in its words unless it is a positive.

    .venv\\Scripts\\python scripts\\build_wake_set.py --dry-run    counts and samples
    .venv\\Scripts\\python scripts\\build_wake_set.py --write      write the clips
    .venv\\Scripts\\python scripts\\build_wake_set.py --compare    candidate vs live model
                                                                  on held-out hours
    .venv\\Scripts\\python scripts\\build_wake_set.py --apply      train on everything and
                                                                  replace the live model,
                                                                  only after a --compare win

2026-11-21 result (all three folds): no clear gain. With the clips, held-out real wakes
266 vs 264 of 279, false wakes 6 vs 5, and calibrate's own held-out live windows 33 vs
23 false wakes (it spends its false-wake budget on more recall); with the command audio
as talk too, calibrate picked 0.999 and lost real wakes. So the live model stayed and
the clips are parked in data/backup_wake/live_set/. Careful: --write copies them back
into data/wake_train, where Jarvis's own retrains read every pos_* / neg_* file; run
--park again unless a --compare / --apply follows.

--compare trains a candidate on everything except one third of the hours (and the live
windows heard within 2 minutes of them), then scores it and the live model on those
hours with the listener's rule: real wakes caught, false wakes kept out. --apply backs
up data/wake_personal.npz and report.json to data/backup_wake/<time>/ first. CPU only,
low priority, a few threads; refuses while a game runs (a design rule) or another retrain runs.
"""
from __future__ import annotations

import os

for _v in ("OMP_NUM_THREADS", "OPENBLAS_NUM_THREADS", "MKL_NUM_THREADS"):
    os.environ.setdefault(_v, "4")      # never all 16 cores while he uses the PC

import argparse
import ctypes
import difflib
import json
import re
import shutil
import sys
import time
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

DATA = ROOT / "data"
VOICE_DIR = DATA / "voice_log"
COMMAND_LOG = DATA / "command_log.jsonl"
CONFIRMED = DATA / "confirmed.jsonl"
OUT = DATA / "wake_train"
BACKUP_DIR = DATA / "backup_wake"
MANIFEST = "live_set.json"
PREFIXES = ("pos_live_", "neg_live_", "neg_talk_")
RATE = 16000

# The webcam mic sent only 63% of its samples (USB fault): every clip is garbled. Until
# 18:01 Jarvis was on the fallback mic, then restarted on the replugged webcam.
EXCLUDE = [{"from": "2026-11-20 16:37:00", "to": "2026-11-20 18:01:00",
            "why": "webcam mic sent only 63% of its audio (USB fault), clips garbled"}]

# A Jarvis-like word in any hearing: the clip may hold his "Hey Jarvis" (Whisper hears
# "Hey Travis", "Hey Chavis", "Hey Tavis"; Scribe in Hindi letters).
JARVISH = re.compile(r"(?i)\b(?:jarv\w*|jervis|jarbis|jarves|travis|tavis|chavis|davis|"
                     r"jervais|service)\b|जार|जर्व|जारव")
# A wake clip heard as "Hey ..." / "Hi ..." may be his "Hey Jarvis" misheard.
GREETING = re.compile(r"(?i)(?:^|[;:.!?,]\s*)(?:hey|hi|hello|hay|hai|he)\b")
# Words that could make the hearing a request: such an "ignored" clip is never trusted
# as a false wake (Claude ignores some real requests too: "Close the tab", "Type ...").
REQUEST = re.compile(
    r"(?i)\b(?:open|play|pause|close|press|type|search|show|read|track|activate|like|"
    r"bring|pick|set|turn|stop|resume|skip|next|previous|find|launch|start|check|tell|"
    r"give|remind|add|move|shift|switch|text|message|send|call|mute|unmute|volume|full|"
    r"screen|netflix|spotify|youtube|brave|whatsapp|claude|cloud|telegram|wispr|whisper|"
    r"google|terminate|terminator|shut|go|watch|listen|put|change|copy|paste|delete|"
    r"save|summari[sz]e|translate|what|how|when|where|who|why|which|can|could|please|"
    r"chalao|chala|lagao|band|bandh|kholo|dikhao|bajao|gaana|gana|song|video|tab|"
    r"monitor|speaker|headphones|wifi|timer|remind|second|brain|pair|link|ring|phone)\b")
ACTION_OUTCOMES = ("done", "answered", "asked", "shut down", "not confirmed", "failed")
# Evidence (data/confirmed.jsonl) that what ran wasn't wanted at all: maybe a false wake.
UNWANTED = re.compile(r"paused what it had just started|started again what it had just "
                      r"paused|both models ignored")
TALK_EVIDENCE = re.compile(r"talk, both models ignored it")
HEARINGS = ("scribe", "whisper", "parakeet", "streaming", "heard", "whisper_hi")


# ---- reading the logs -------------------------------------------------------------------

def read_jsonl(path: Path) -> list[dict]:
    out = []
    try:
        with open(path, encoding="utf-8") as f:
            for line in f:
                line = line.strip()
                if not line:
                    continue
                try:
                    row = json.loads(line)
                except ValueError:
                    continue
                if isinstance(row, dict):
                    out.append(row)
    except OSError:
        pass
    return out


def id_time(cid: str) -> float:
    """Epoch seconds of a voice-log id ("20261121-125905-002", PC clock)."""
    return time.mktime(time.strptime(cid[:15], "%Y%m%d-%H%M%S"))


def periods(spec: list[dict] | None = None) -> list[tuple[float, float]]:
    out = []
    for p in (EXCLUDE if spec is None else spec):
        a = time.mktime(time.strptime(p["from"], "%Y-%m-%d %H:%M:%S"))
        b = time.mktime(time.strptime(p["to"], "%Y-%m-%d %H:%M:%S"))
        out.append((a, b))
    return out


def excluded(cid: str, spans: list[tuple[float, float]]) -> bool:
    t = id_time(cid)
    return any(a <= t < b for a, b in spans)


def _norm(t: str) -> str:
    return " ".join(re.findall(r"[a-z0-9]+", (t or "").lower()))


def texts(row: dict) -> list[str]:
    return [str(row.get(k) or "") for k in HEARINGS if row.get(k)]


def wake_heard(row: dict) -> str:
    return str((row.get("wake") or {}).get("wake_heard") or "")


def says_jarvis(row: dict) -> bool:
    return any(JARVISH.search(t) for t in texts(row) + [wake_heard(row)])


def hearings_agree(row: dict, at_least: float = 0.75) -> bool:
    """Two speech models heard the same clear words."""
    hs = [_norm(row.get(k)) for k in ("scribe", "whisper", "parakeet")]
    hs = [h for h in hs if len(h) >= 4]
    for i in range(len(hs)):
        for j in range(i + 1, len(hs)):
            if difflib.SequenceMatcher(None, hs[i], hs[j]).ratio() >= at_least:
                return True
    return False


# ---- the labels ---------------------------------------------------------------------------

def label_wake(row: dict, cmd: dict | None, evidence: list[str], retried: bool) -> tuple[str | None, str]:
    """("pos" | "neg" | None, why) for the clip that woke Jarvis."""
    w = row.get("wake") or {}
    if not w or row.get("follow_up"):
        return None, "no wake (a follow-up)"
    dropped = row.get("dropped")
    heard_wake = wake_heard(row)
    jarvis = says_jarvis(row)
    ev = " | ".join(evidence)
    outcome = str((cmd or {}).get("outcome") or "")
    tool = (cmd or {}).get("tool")
    # A false wake: the wake check heard no "Hey Jarvis", or Claude ignored plain talk.
    if dropped == "the wake clip has no Hey Jarvis" or TALK_EVIDENCE.search(ev) or (
            outcome.startswith("ignored") and tool == "ignore"):
        if jarvis:
            return None, "false wake? but a hearing has a Jarvis-like word"
        if GREETING.search(heard_wake):
            return None, "false wake? but the wake clip was heard as a greeting"
        if any(REQUEST.search(t) for t in texts(row)):
            return None, "false wake? but the words could be a request"
        if dropped is None and (retried or row.get("after")):
            return None, "ignored, but next to another try"
        return "neg", ("the wake check found no Hey Jarvis" if dropped else
                       "talk, both models ignored it" if TALK_EVIDENCE.search(ev) else
                       "ignored plain talk, no retry")
    if dropped:
        return None, f"dropped: {dropped}"
    if not outcome.startswith(ACTION_OUTCOMES) or tool in (None, "ignore"):
        return None, f"outcome {outcome[:30]!r}"
    if UNWANTED.search(ev):
        return None, "what ran was undone at once (maybe a false wake)"
    if w.get("echo") == "echo":
        return None, "the PC's own sound explained the wake"
    sure = bool(w.get("strong")) or bool(JARVISH.search(heard_wake))
    if tool == "answer" and not sure:
        return None, "an answer to unsure words"
    if sure:
        return "pos", "carried out; " + ("strong wake" if w.get("strong") else
                                         "the wake check heard Jarvis")
    if w.get("echo") == "voice" and hearings_agree(row):
        return "pos", "carried out; a voice in the room and two hearings agree"
    return None, "carried out, but not sure it was him"


def label_talk(row: dict) -> tuple[bool, str]:
    """May the command audio count as his talk (never "Hey Jarvis")?"""
    if says_jarvis(row):
        return False, "a Jarvis-like word in it"
    d = str(row.get("dropped") or "")
    # "a second Hey Jarvis started over", "ended with Hey Jarvis: listening again": the
    # audio holds his "Hey Jarvis". ("the wake clip has no Hey Jarvis" is plain talk.)
    if d.startswith(("a second Hey Jarvis", "ended with Hey Jarvis")) or "nothing heard" in d:
        return False, f"dropped: {d}"
    if not any(_norm(t) for t in texts(row)):
        return False, "no words heard"
    return True, "his words, no Jarvis"


def plan(rows: list[dict], cmds: list[dict], confirmed: list[dict],
         spans: list[tuple[float, float]] | None = None) -> list[dict]:
    """One item per clip to write: {id, kind: pos|neg|talk, why, src, gain, t, playing}."""
    spans = periods() if spans is None else spans
    by_audio: dict[str, dict] = {}
    for c in cmds:
        if c.get("audio") and c["audio"] not in by_audio:
            by_audio[c["audio"]] = c
    ev: dict[str, list[str]] = {}
    for c in confirmed:
        if c.get("audio"):
            ev.setdefault(c["audio"], []).extend(str(e) for e in c.get("evidence") or [])
    retried = {r.get("after") for r in rows if r.get("after")}
    out = []
    for r in rows:
        cid = str(r.get("id") or "")
        if not re.match(r"^\d{8}-\d{6}", cid) or excluded(cid, spans):
            continue
        base = {"id": cid, "t": r.get("t"), "playing": bool(r.get("echo_cancelled"))}
        kind, why = label_wake(r, by_audio.get(cid), ev.get(cid, []), cid in retried)
        if kind:
            out.append({**base, "kind": kind, "why": why, "src": f"{cid[:8]}/{cid}_wake.wav",
                        "gain": 1.0})
        ok, why = label_talk(r)
        if ok:
            g = float(r.get("gain") or 1.0)
            out.append({**base, "kind": "talk", "why": why, "src": f"{cid[:8]}/{cid}.wav",
                        "gain": g if g > 0 else 1.0})
    return out


def file_name(item: dict) -> str:
    pre = {"pos": "pos_live_", "neg": "neg_live_", "talk": "neg_talk_"}[item["kind"]]
    return pre + item["id"] + ".wav"


def write_set(items: list[dict], voice_dir: Path, out_dir: Path,
              spec: list[dict] | None = None) -> dict:
    """Copies the clips (talk back at the mic's level), drops old ones no longer planned,
    writes the manifest and exclude.json. Returns counts."""
    from jarvis.testaudio import read_wav, write_wav
    out_dir.mkdir(parents=True, exist_ok=True)
    keep, written, missing = set(), 0, 0
    rows = []
    for it in items:
        src = voice_dir / it["src"]
        if not src.exists():
            missing += 1
            continue
        name = file_name(it)
        dst = out_dir / name
        keep.add(name)
        if not dst.exists():
            a = read_wav(src)
            if it["kind"] == "talk" and it.get("gain", 1.0) > 1.0:
                a = a / float(it["gain"])
            if len(a) < int(0.3 * RATE) or float(np.abs(a).max()) < 0.003:
                keep.discard(name)
                continue
            tmp = dst.with_suffix(".tmp")
            write_wav(tmp, a)
            os.replace(tmp, dst)
            written += 1
        rows.append({**it, "file": name})
    removed = 0
    for f in out_dir.glob("*.wav"):
        if f.name.startswith(PREFIXES) and f.name not in keep:
            f.unlink()
            removed += 1
    (out_dir / MANIFEST).write_text(json.dumps(
        {"built": time.strftime("%Y-%m-%d %H:%M:%S"), "exclude": EXCLUDE if spec is None else spec,
         "clips": rows}, ensure_ascii=False, indent=1), encoding="utf-8")
    (out_dir / "exclude.json").write_text(json.dumps(
        {"periods": EXCLUDE if spec is None else spec}, indent=1), encoding="utf-8")
    counts = {k: sum(1 for r in rows if r["kind"] == k) for k in ("pos", "neg", "talk")}
    return {**counts, "written": written, "removed": removed, "missing": missing}


def summary(items: list[dict]) -> str:
    from collections import Counter
    c = Counter((it["kind"], it["why"]) for it in items)
    return "\n".join(f"{n:4d}  {k:5s} {w}" for (k, w), n in sorted(c.items()))


# ---- held-out comparison ------------------------------------------------------------------

def fold_of(cid: str, folds: int = 3) -> int:
    """Clips go to folds by the hour they were heard (a session's retries stay together)."""
    hour = int(id_time(cid) // 3600)
    return (hour * 7919) % folds


def _game() -> str | None:
    try:
        from jarvis import games
        return games.gpu_game()
    except Exception:
        return None


def _low_priority() -> None:
    try:
        import psutil
        psutil.Process().nice(psutil.BELOW_NORMAL_PRIORITY_CLASS)
    except Exception:
        pass


def _claim_retrain() -> bool:
    from jarvis.wake_train import RETRAIN_MUTEX
    ctypes.windll.kernel32.CreateMutexW(None, False, RETRAIN_MUTEX)
    return ctypes.windll.kernel32.GetLastError() != 183


def score_clip(audio: np.ndarray, model, stock) -> tuple[np.ndarray, np.ndarray]:
    """Live-style personal and stock scores over a clip (with a little lead-in and
    1 s after, like wakeword.calibrate)."""
    from jarvis import wakeword as ww
    s = np.concatenate([audio[:3200], audio, np.zeros(RATE, np.float32)])
    return ww.scan(s, model), stock(s)


def fires(p, s, T, gate, play_gate, level, playing) -> bool:
    from jarvis import wakeword as ww
    if playing:
        return bool(ww.fires(p, s, T, play_gate, level, ww.LOOKBACK).any())
    return bool(ww.fires(p, s, T, gate, level).any())


def evaluate(model_path: Path, clips: list[tuple[dict, np.ndarray]], stock, level) -> dict:
    """The listener's rule with this model on held-out clips."""
    from jarvis import wakeword as ww
    m = ww.PersonalWake(model_path)
    res = {"pos": 0, "pos_n": 0, "pos_personal": 0, "neg": 0, "neg_n": 0, "talk": 0,
           "talk_n": 0, "talk_min": 0.0, "missed": [], "false": []}
    for it, a in clips:
        p, s = score_clip(a, m, stock)
        f = fires(p, s, m.threshold, m.gate, m.play_gate, level, it.get("playing"))
        k = it["kind"]
        res[k + "_n"] += 1
        if k == "pos":
            res["pos"] += int(f)
            res["pos_personal"] += int(bool((p >= m.threshold).any()))
            if not f:
                res["missed"].append(it["id"])
        else:
            if k == "talk":
                res["talk_min"] += len(a) / RATE / 60
                # a long stream: separate wakes, like the listener's 2 s debounce
                gate = m.play_gate if it.get("playing") else m.gate
                look = ww.LOOKBACK if it.get("playing") else 1
                n = ww.triggers(ww.fires(p, s, m.threshold, gate, level, look))
                res["talk"] += n
                if n:
                    res["false"].append(it["id"] + " (talk)")
            else:
                res["neg"] += int(f)
                if f:
                    res["false"].append(it["id"])
    res["talk_min"] = round(res["talk_min"], 1)
    res.update(threshold=m.threshold, gate=m.gate, play_gate=m.play_gate)
    return res


def _load_clips(items: list[dict], out_dir: Path) -> list[tuple[dict, np.ndarray]]:
    from jarvis.testaudio import read_wav
    out = []
    for it in items:
        f = out_dir / it["file"]
        if not f.exists():
            f = BACKUP_DIR / "live_set" / it["file"]       # parked: still a test clip
        if f.exists():
            out.append((it, read_wav(f)))
    return out


KINDS = {"pos": "pos_live_", "neg": "neg_live_", "talk": "neg_talk_"}


def training_data(test_ids: set[str], out_dir: Path, real: bool = True,
                  kinds: tuple[str, ...] = ("pos", "neg", "talk")):
    """wake_train.training_data() without the held-out real-use clips (real=False:
    without any real-use clip, the recipe before this script; kinds: which real-use
    clips to use)."""
    from jarvis import wake_train
    from jarvis.testaudio import read_wav
    pos, talk, others_train, others_test = wake_train.training_data()
    if not test_ids and real and set(kinds) == set(KINDS):
        return pos, talk, others_train, others_test
    allowed = tuple(KINDS[k] for k in kinds) if real else ()

    def keep(name: str) -> bool:
        if not name.startswith(PREFIXES):
            return True
        return name.startswith(allowed) and not _held(name, test_ids) if allowed else False
    # training_data() reads files sorted by name; rebuild the lists without test clips.
    pos = [read_wav(f) for f in sorted(out_dir.glob("pos_*.wav")) if keep(f.name)]
    pos += [read_wav(f) for f in sorted((DATA / "enroll").glob("wake_*.wav"))]
    pos += [read_wav(f) for f in sorted((DATA / "backup_nvidia_broadcast" / "enroll")
                                        .glob("wake_*.wav"))]
    talk = [read_wav(f) for f in sorted(out_dir.glob("neg_*.wav")) if keep(f.name)]
    talk += [read_wav(f) for f in sorted((DATA / "enroll").glob("cmd_*.wav"))]
    talk += [read_wav(f) for f in sorted((DATA / "backup_nvidia_broadcast" / "enroll")
                                         .glob("cmd_*.wav"))]
    return pos, talk, others_train, others_test


def _held(name: str, test_ids: set[str]) -> bool:
    for pre in PREFIXES:
        if name.startswith(pre):
            return name[len(pre):-4] in test_ids
    return False


def live_without(live: dict, times: list[float], margin: float = 120.0) -> dict:
    """Live windows (jarvis.wakelearn) heard more than `margin` s from every time given."""
    if not times:
        return live
    ts = np.sort(np.asarray(times, np.float64))
    out = dict(live)
    for side in ("neg", "pos"):
        t = np.asarray(live[side + "_t"], np.float64)
        i = np.searchsorted(ts, t)
        near = np.zeros(len(t), bool)
        for j in (i - 1, i):
            ok = (j >= 0) & (j < len(ts))
            jj = np.clip(j, 0, len(ts) - 1)
            near |= ok & (np.abs(ts[jj] - t) <= margin)
        for k in ("", "_stock", "_s6", "_t"):
            out[side + k] = live[side + k][~near]
    return out


def train(save_to: Path, test_ids: set[str], test_times: list[float], report=print,
          real: bool = True, kinds: tuple[str, ...] = ("pos", "neg", "talk")) -> dict:
    from jarvis import wake_train, wakeword
    from jarvis.config import load_config
    from jarvis.wakelearn import load_live
    cfg = load_config()
    pos, talk, others_train, others_test = training_data(test_ids, OUT, real, kinds)
    live = wake_train.drop_bad_live(load_live(), wake_train.bad_periods())
    live = live_without(live, test_times)
    stock, level = wake_train._stock_scorer(cfg)
    report(f"training on {len(pos)} wake clips, {len(talk)} talk clips "
           f"({sum(map(len, talk)) / RATE / 60:.1f} min), {len(live['pos'])} live wake "
           f"windows, {len(live['neg'])} live talk windows")
    t0 = time.monotonic()
    result = wakeword.calibrate(pos, talk, others_train, others_test, stock, level,
                                live=live, report=report, save_to=save_to)
    result.update(recordings=len(pos), talk_recordings=len(talk),
                  seconds=round(time.monotonic() - t0), when=time.strftime("%Y-%m-%d %H:%M"),
                  automatic=False)
    return result


def better(old: dict, new: dict, margin: int = 1) -> tuple[bool, str]:
    """The candidate must catch at least as many held-out real wakes and let in no more
    false wakes (false-wake clips and his talk together), and be better on one of them
    by at least `margin` (scoring the same clip twice can differ by one: the stock
    model's state)."""
    caught_o, caught_n = old["pos"], new["pos"]
    false_o, false_n = old["neg"] + old["talk"], new["neg"] + new["talk"]
    if caught_n < caught_o:
        return False, f"catches fewer real wakes ({caught_n} vs {caught_o})"
    if false_n > false_o:
        return False, f"more false wakes ({false_n} vs {false_o})"
    if caught_n - caught_o < margin and false_o - false_n < margin:
        return False, (f"no clear gain on the held-out hours (real wakes {caught_o} -> "
                       f"{caught_n}, false wakes {false_o} -> {false_n})")
    return True, (f"real wakes {caught_o} -> {caught_n} of {new['pos_n']}, false wakes "
                  f"{false_o} -> {false_n}")


def compared(manifest: dict, folder: Path | None = None,
             kinds: tuple[str, ...] = ("pos", "neg", "talk")) -> tuple[bool, str, list[str]]:
    """The --compare runs made on this set (after it was built) with these kinds of
    clips, one per held-out fold (the newest per fold), added up: is the recipe with his
    clips better?"""
    built = time.strftime("%Y%m%d-%H%M%S", time.strptime(manifest["built"],
                                                          "%Y-%m-%d %H:%M:%S"))
    per_fold: dict = {}
    for f in sorted((folder or BACKUP_DIR).glob("compare_*.json")):
        try:
            rep = json.loads(f.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        if str(rep.get("when", "")) < built or "with_real" not in rep:
            continue
        if sorted(rep.get("kinds") or KINDS) != sorted(kinds):
            continue
        per_fold[rep.get("held_out_fold")] = (f.name, rep)
    if not per_fold:
        return False, "no --compare run on this set", []
    keys = ("pos", "pos_n", "neg", "talk")
    was = {k: sum(r["without_real"][k] for _, r in per_fold.values()) for k in keys}
    new = {k: sum(r["with_real"][k] for _, r in per_fold.values()) for k in keys}
    used = [n for n, _ in per_fold.values()]
    # calibrate's own held-out count on his real-use talk windows (~68 h of listening):
    # a bigger sample of false wakes than the clips (a design rule).
    fl = [(r.get("calibrate_without", {}).get("false_wakes_live"),
           r.get("calibrate_with", {}).get("false_wakes_live")) for _, r in per_fold.values()]
    if all(a is not None and b is not None for a, b in fl):
        fw, fn = sum(a for a, _ in fl), sum(b for _, b in fl)
        if fn > fw:
            return False, (f"more false wakes on his held-out real-use talk windows "
                           f"({fn} vs {fw})"), used
    ok, why = better(was, new, margin=2)
    return ok, why, used


def main(argv=None) -> int:
    ap = argparse.ArgumentParser()
    g = ap.add_mutually_exclusive_group(required=True)
    g.add_argument("--dry-run", action="store_true")
    g.add_argument("--write", action="store_true")
    g.add_argument("--compare", action="store_true")
    g.add_argument("--apply", action="store_true")
    g.add_argument("--park", action="store_true",
                   help="move the real-use clips out of data/wake_train (no recipe won)")
    ap.add_argument("--samples", type=int, default=0, help="--dry-run: show N per kind")
    ap.add_argument("--kinds", default="pos,neg,talk",
                    help="--compare / --apply: which real-use clips to train on")
    ap.add_argument("--fold", type=int, choices=(0, 1, 2),
                    help="--compare: hold out this fold (default: the one with the most "
                         "false wakes)")
    a = ap.parse_args(argv)
    try:
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    except (AttributeError, ValueError):
        pass
    rows = read_jsonl(VOICE_DIR / "index.jsonl")
    if a.dry_run or a.write:
        items = plan(rows, read_jsonl(COMMAND_LOG), read_jsonl(CONFIRMED))
        print(summary(items))
        if a.samples:
            by = {}
            for it in items:
                by.setdefault(it["kind"], []).append(it)
            idx = {r["id"]: r for r in rows}
            for k, its in by.items():
                print(f"\n--- {k} ({len(its)})")
                for it in its[:a.samples]:
                    r = idx[it["id"]]
                    print(f"  {it['id']} {it['why']}: {r.get('heard')!r} / wake "
                          f"{(r.get('wake') or {}).get('wake_heard')!r}")
        if a.write:
            print(json.dumps(write_set(items, VOICE_DIR, OUT)))
        return 0

    if _game():
        print(f"a game is running ({_game()}): not now (a design rule)")
        return 2
    if not _claim_retrain():
        print("a wake retrain is already running")
        return 2
    _low_priority()
    from jarvis import wakeword
    from jarvis.config import load_config
    from jarvis.wake_train import REPORT, _stock_scorer
    manifest = json.loads((OUT / MANIFEST).read_text(encoding="utf-8"))
    items = manifest["clips"]
    BACKUP_DIR.mkdir(parents=True, exist_ok=True)
    stamp = time.strftime("%Y%m%d-%H%M%S")
    kinds = tuple(k.strip() for k in a.kinds.split(",") if k.strip())
    if not kinds or any(k not in KINDS for k in kinds):
        print(f"--kinds: some of {', '.join(KINDS)}")
        return 2
    if a.compare:
        # Held out: the fold with the most false wakes (the scarcest clips), or --fold.
        k = a.fold if a.fold is not None else max(range(3), key=lambda f: (
            sum(1 for it in items if it["kind"] == "neg" and fold_of(it["id"]) == f), -f))
        # Parked clips (not trained on) still count as held-out test clips.
        test = [it for it in items + manifest.get("parked", []) if fold_of(it["id"]) == k]
        test_ids = {it["id"] for it in test}
        test_times = sorted({id_time(i) for i in test_ids})
        print(f"held out: {sum(it['kind'] == 'pos' for it in test)} real wakes, "
              f"{sum(it['kind'] == 'neg' for it in test)} false wakes, "
              f"{sum(it['kind'] == 'talk' for it in test)} talk clips")
        # The same recipe twice on the same hours: without his real-use clips (how the
        # live model was made) and with them. The live model itself is shown too, but it
        # learnt these very moments from its live windows, so it isn't a fair yardstick.
        base = BACKUP_DIR / f"baseline_{stamp}.npz"
        cand = BACKUP_DIR / f"candidate_{stamp}.npz"
        r_base = None
        for f in sorted(BACKUP_DIR.glob("compare_*.json"), reverse=True):
            rep = json.loads(f.read_text(encoding="utf-8"))
            old_base = BACKUP_DIR / f"baseline_{rep.get('when')}.npz"
            if rep.get("held_out_fold") == k and rep.get("set_built") == manifest["built"] \
                    and old_base.exists():
                base, r_base = old_base, rep["calibrate_without"]   # same fold, same set
                print(f"reusing {old_base.name} (the recipe without his clips)")
                break
        if r_base is None:
            if _game():
                print("a game started: stopping (a design rule)")
                return 2
            r_base = train(base, test_ids, test_times, real=False)
            print(json.dumps(r_base))
        if _game():
            print("a game started: stopping (a design rule)")
            return 2
        result = train(cand, test_ids, test_times, real=True, kinds=kinds)
        print(json.dumps(result))
        stock, level = _stock_scorer(load_config())
        clips = _load_clips(test, OUT)
        old = evaluate(wakeword.MODEL_FILE, clips, stock, level)
        was = evaluate(base, clips, stock, level)
        new = evaluate(cand, clips, stock, level)
        ok, why = better(was, new)
        rep = {"when": stamp, "held_out_fold": k, "set_built": manifest["built"],
               "kinds": list(kinds), "live_model": old, "without_real": was,
               "with_real": new, "calibrate_without": r_base, "calibrate_with": result,
               "better": ok, "why": why, "candidate_file": cand.name,
               "baseline_file": base.name}
        (BACKUP_DIR / f"compare_{stamp}.json").write_text(json.dumps(rep, indent=1),
                                                          encoding="utf-8")
        for name, r in (("live model", old), ("without", was), ("with real", new)):
            print(f"{name:10s} T={r['threshold']:.3f} gate={r['gate']:.3f}/{r['play_gate']:.3f}"
                  f" | real wakes {r['pos']}/{r['pos_n']} (personal alone "
                  f"{r['pos_personal']}) | false wakes {r['neg']}/{r['neg_n']} | false on "
                  f"talk {r['talk']} ({r['talk_min']} min)")
        print(("BETTER: " if ok else "NOT BETTER: ") + why)
        return 0 if ok else 1

    # --apply: only when the --compare runs on this set (one per held-out fold, added up)
    # found the recipe with his real-use clips better than the one without.
    if a.park:
        n = park(items, tuple(KINDS), OUT, BACKUP_DIR / "live_set")
        print(f"moved {n} real-use clips to {BACKUP_DIR / 'live_set'}: retrains don't use them")
        return 0
    ok, why, used = compared(manifest, kinds=kinds)
    if not ok:
        print(f"the --compare runs don't show the new recipe better ({why}): nothing replaced")
        return 1
    print(f"compare runs {used}: {why}")
    final = BACKUP_DIR / f"final_{stamp}.npz"
    result = train(final, set(), [], kinds=kinds)
    print(json.dumps(result))
    if result["threshold"] >= 0.999 and result["caught"] == 0:
        print("no trigger level met the false-wake limits: nothing replaced")
        return 1
    stock, level = _stock_scorer(load_config())
    clips = _load_clips(items + manifest.get("parked", []), OUT)
    old = evaluate(wakeword.MODEL_FILE, clips, stock, level)
    new = evaluate(final, clips, stock, level)
    print(f"all real-use clips (the final saw them): live {old['pos']}/{old['pos_n']} caught, "
          f"{old['neg'] + old['talk']} false; final {new['pos']}/{new['pos_n']}, "
          f"{new['neg'] + new['talk']} false")
    if new["pos"] < old["pos"] or new["neg"] + new["talk"] > old["neg"] + old["talk"]:
        print("the final model is worse on the clips it was trained on: nothing replaced")
        return 1
    keep = BACKUP_DIR / stamp
    keep.mkdir(parents=True, exist_ok=True)
    shutil.copy2(wakeword.MODEL_FILE, keep / "wake_personal.npz")
    if REPORT.exists():
        shutil.copy2(REPORT, keep / "report.json")
    tmp = wakeword.MODEL_FILE.with_name("wake_personal_new.npz")
    shutil.copy2(final, tmp)
    os.replace(tmp, wakeword.MODEL_FILE)
    result.update(kept=True, why="real-use clips, held-out hours: " + why,
                  source="scripts/build_wake_set.py", compare_runs=used)
    REPORT.write_text(json.dumps(result, indent=2), encoding="utf-8")
    (keep / "applied.json").write_text(json.dumps(
        {"result": result, "all_clips_live": old, "all_clips_final": new}, indent=1),
        encoding="utf-8")
    # Jarvis's own retrains read every pos_* / neg_* file: kinds this recipe left out go.
    left_out = tuple(k for k in KINDS if k not in kinds)
    if left_out:
        park(items, left_out, OUT, BACKUP_DIR / "live_set")
    print(f"replaced data/wake_personal.npz (old one in {keep})")
    return 0


def park(items: list[dict], kinds: tuple[str, ...], out_dir: Path, to: Path) -> int:
    """Moves these kinds of real-use clips out of data/wake_train (so no retrain uses
    them) into `to`, and keeps the manifest in step. Returns how many moved."""
    to.mkdir(parents=True, exist_ok=True)
    moved, kept = 0, []
    for it in items:
        f = out_dir / it.get("file", file_name(it))
        if it["kind"] in kinds:
            if f.exists():
                os.replace(f, to / f.name)
                moved += 1
        else:
            kept.append(it)
    man_path = out_dir / MANIFEST
    try:
        man = json.loads(man_path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        man = {}
    parked = man.get("parked", []) + [it for it in items if it["kind"] in kinds]
    man.update(clips=kept, parked=parked)
    man_path.write_text(json.dumps(man, ensure_ascii=False, indent=1), encoding="utf-8")
    return moved


if __name__ == "__main__":
    sys.exit(main())
