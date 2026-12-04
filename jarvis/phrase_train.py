"""Phrase training: the owner reads a batch of about 40 lines in the box, Jarvis records
them, then learns from them in the background (jarvis.phrase_learn).

Design note: "give me a list of 30, 40 different [lines] that I need to say ...
and train my local model a little more on it (even the Eleven Labs one)"; 01:50: "I'll do 30
to 40 of them at a time, slowly, so that you can build on top of it ... It's not to retrain
every time but to improve"; 01:55: "build this 40-training thing in the background".

    .venv\\Scripts\\pythonw -m jarvis.phrase_train           (Desktop\\Jarvis_training\\
                                                             "Jarvis Phrase Training")
    .venv\\Scripts\\python -m jarvis.phrase_train --plan     (the next batch, no recording)
    .venv\\Scripts\\python -m jarvis.phrase_learn --learn    (learn again from saved batches)

Batches. Batch 1 is the owner's 40 lines (phrase_lines.BATCH_1). Every later batch
(plan_batch, deterministic for the same history) mixes: (a) lines a model got wrong last
time, said again (reworded when the line has a rewording), at most 40% of the batch;
(c) names from his real use (memory.names that Jarvis learnt, names in the command log),
at most 8; then (b) categories and names not covered yet, round robin, least covered first;
always one "allowed, allowed" and one "terminate".

Files, all in data/phrase_train/ (nothing is ever overwritten or deleted):
  <YYYYMMDD-HHMM>/NN.wav     16 kHz mono, as the listener cuts a command (0.6 s before
                             speech to the end of speech)
  <YYYYMMDD-HHMM>/index.jsonl  one row per clip (below)
  <YYYYMMDD-HHMM>/batch.json   the batch: number, planned lines, names added to memory
  <YYYYMMDD-HHMM>/report.json  what phrase_learn found (after learning)
  index.jsonl                every batch's rows together (same rows)
  manifest.jsonl             for the Whisper fine-tune: {"id", "audio", "text", "source":
                             "phrase_train", "split"} for clips that passed the checks;
                             split "test" for about 1 line in 8 (by line id, so a line said
                             again stays on the same side), else "train"
  history.jsonl              one row per learned batch (phrase_learn)
  last_summary.json          the last batch's one-line result for the box, "shown": false
                             until Jarvis shows it once

An index row (also the confirmed-commands format: the text is what he was shown and read):
  {"batch": 2, "folder": "20261118-0215", "n": 7, "id": "mu05", "variant": 0,
   "text": "Hey Jarvis, play Brown Munde by AP Dhillon.", "command": "play Brown Munde by AP
   Dhillon.", "cat": "music", "kind": "command" | "answer" | "talk" | "confirm" | "stop",
   "wake": true, "names": [["Brown Munde", "Spotify"], ...], "expect": {...},
   "audio": "20261118-0215/07.wav", "seconds": 2.41, "peak": 0.38, "tries": 1,
   "quality": "ok" | "low: <why>", "why": "new" | "again" | "yours" | "batch 1",
   "t": "2026-11-18 02:16:03", "source": "phrase_train", "confirmed": true}

Jarvis must be off while recording (it would act on every line); starting this while
Jarvis runs only says so in the box. The learning runs in a separate low-priority process,
so Jarvis can be started again as soon as the recording ends.
"""
from __future__ import annotations

import argparse
import json
import logging
import math
import os
import re
import subprocess
import sys
import threading
import time
import zlib
from collections import Counter
from pathlib import Path

import numpy as np

from .config import DATA_DIR, ROOT, load_config
from .phrase_lines import (BATCH_1, CATEGORIES, POOL, Line, command_text, line_for_name,
                           line_from_row)

log = logging.getLogger("jarvis")
OUT = DATA_DIR / "phrase_train"
SHORTCUT_DIR = Path.home() / "Desktop" / "Jarvis_training"
SHORTCUT_NAME = "Jarvis Phrase Training"
BATCH_SIZE = 40
REPEAT_SHARE = 0.4            # (a) at most this much of a batch is lines said again
YOURS_MAX = 8                 # (c) at most this many lines from his real use
RATE = 16000
BLOCK = 1280
WAIT_S = 10.0                 # for him to start speaking
MAX_LINE_S = 15.0             # one line at most
END_SILENCE_S = 1.0           # quiet that ends a line ("Hey Jarvis, ... open" may pause)
PRE_S = 0.6                   # kept before speech, like the live listener
TAIL_S = 0.4                  # kept after the last loud moment
TRIES = 3
MISSES_TO_STOP = 2            # lines in a row with no speech at all: he has stepped away
MAX_RUN_S = 30 * 60
SECONDS_PER_LINE = 6.5        # for "about N minutes"
FOLDER_RE = re.compile(r"^\d{8}-\d{4}(?:-\d+)?$")

# ---- reading what's on disk -------------------------------------------------------------------


def read_jsonl(path: Path) -> list[dict]:
    """Rows of a JSON-lines file; unreadable lines are skipped, a missing file is []."""
    rows = []
    try:
        with open(path, encoding="utf-8") as f:
            for line in f:
                try:
                    row = json.loads(line)
                except ValueError:
                    continue
                if isinstance(row, dict):
                    rows.append(row)
    except OSError:
        pass
    return rows


def read_json(path: Path) -> dict:
    try:
        data = json.loads(Path(path).read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError):
        return {}


def batch_dirs(out: Path | None = None) -> list[Path]:
    out = out or OUT
    if not out.exists():
        return []
    return sorted(d for d in out.iterdir() if d.is_dir() and FOLDER_RE.match(d.name))


def load_history(out: Path | None = None) -> list[dict]:
    """Every batch with at least one clip, oldest first: {"folder", "dir", "batch",
    "rows", "report", "meta"}."""
    out = out or OUT
    history = []
    for d in batch_dirs(out):
        rows = read_jsonl(d / "index.jsonl")
        if not rows:
            continue
        meta = read_json(d / "batch.json")
        history.append({"folder": d.name, "dir": d, "rows": rows, "meta": meta,
                        "report": read_json(d / "report.json"),
                        "batch": int(meta.get("batch") or rows[0].get("batch") or
                                     len(history) + 1)})
    return history


def next_batch_number(history: list[dict]) -> int:
    return max([b["batch"] for b in history] + [0]) + 1


# ---- what he has said so far, and how it went ---------------------------------------------------

_POOL_AT = {ln.id: i for i, ln in enumerate(POOL)}


def _pool_at(line: Line) -> int:
    return _POOL_AT.get(line.id, 10_000)


def line_stats(history: list[dict]) -> dict:
    """id -> {"line", "count" (times recorded), "last" (batch index), "latest": the
    result of the latest recording, None while it isn't learned yet}."""
    stats: dict = {}
    for b, batch in enumerate(history):
        results = {int(r.get("n", -1)): r for r in batch["report"].get("lines", [])
                   if isinstance(r, dict)}
        for row in batch["rows"]:
            line = line_from_row(row)
            st = stats.setdefault(line.id, {"line": line, "count": 0, "last": -1,
                                            "latest": None})
            st["count"] += 1
            st["last"] = b
            st["latest"] = results.get(int(row.get("n", -1)))
    return stats


# ---- his real use (read only) ----------------------------------------------------------------------

_NAME_TOOLS = {"youtube_play", "video", "youtube_open", "youtube_search", "pick_video",
               "spotify_play", "netflix_open", "open_app", "open_place"}
TOOL_CATEGORY = {"youtube_play": "youtube", "video": "youtube", "youtube_open": "youtube",
                 "youtube_search": "youtube", "pick_video": "youtube",
                 "app_control": "video_control", "media": "video_control",
                 "volume": "video_control", "spotify_play": "music",
                 "spotify_resume": "music", "netflix_open": "netflix",
                 "next_episode": "netflix", "open_place": "files", "window": "screens",
                 "audio_output": "devices", "wifi_connect": "devices", "web_search": "web",
                 "open_app": "web", "whatsapp_open": "whatsapp", "screen_task": "screen",
                 "steps": "two_step", "answer": "jarvis", "dictate": "jarvis"}


def _compact(text: str) -> str:
    return re.sub(r"[^a-z0-9]", "", str(text).lower().replace("'s", ""))


def real_use(memory_path: Path | None = None, command_log: Path | None = None,
             phrase_names: set | None = None) -> tuple[list[tuple[str, str]], Counter]:
    """(names he really used, newest first: memory.names that Jarvis learnt (not the ones
    phrase training added), then pool names that turn up in the command log, most used
    first; how often each category came up in the command log). Read only."""
    phrase_names = {n.lower() for n in (phrase_names or set())}
    names: list[tuple[str, str]] = []
    mem = read_json(memory_path or DATA_DIR / "memory.json")
    for item in reversed([n for n in mem.get("names", []) if isinstance(n, dict)]):
        name = str(item.get("name", "")).strip()
        if name and name.lower() not in phrase_names:
            names.append((name, str(item.get("kind", ""))))
    pool_names = {}
    for ln in POOL:
        for name, kind in ln.names:
            pool_names.setdefault(name, kind)
    used, cats = Counter(), Counter()
    for row in read_jsonl(command_log or DATA_DIR / "command_log.jsonl"):
        tool = row.get("tool")
        if row.get("source") not in ("model", "rule") or tool in (None, "ignore"):
            continue
        if tool in TOOL_CATEGORY:
            cats[TOOL_CATEGORY[tool]] += 1
        args = row.get("args") if isinstance(row.get("args"), dict) else {}
        said = _compact(" ".join(str(args.get(k, "")) for k in ("query", "title", "name")))
        if tool not in _NAME_TOOLS or len(said) < 3:
            continue
        for name in pool_names:
            if len(_compact(name)) >= 3 and _compact(name) in said:
                used[name] += 1
    seen = {n.lower() for n, _ in names}
    for name, _count in sorted(used.items(), key=lambda kv: (-kv[1], kv[0])):
        if name.lower() not in seen:
            names.append((name, pool_names[name]))
            seen.add(name.lower())
    return names, cats


def phrase_names(history: list[dict]) -> set[str]:
    """Names phrase training itself put in memory (so they don't count as his real use)."""
    return {str(n) for b in history for n in b["meta"].get("names_added", [])}


# ---- choosing the next batch ----------------------------------------------------------------------


def plan_batch(history: list[dict], size: int = BATCH_SIZE,
               real_names: list[tuple[str, str]] = (), real_cats: Counter | None = None
               ) -> list[dict]:
    """The lines of the next batch: [{"line", "variant", "text", "why"}], in category
    order. Same history in, same batch out."""
    if not any(b["rows"] for b in history):
        return [{"line": ln, "variant": 0, "text": ln.text, "why": "batch 1"}
                for ln in BATCH_1[:size]]
    real_cats = real_cats or Counter()
    stats = line_stats(history)
    covered = {n.lower() for st in stats.values() for n, _ in st["line"].names}
    chosen: list[dict] = []
    ids: set = set()

    def add(line: Line, why: str) -> bool:
        if line.id in ids or len(chosen) >= size:
            return False
        k = stats.get(line.id, {}).get("count", 0)
        chosen.append({"line": line, "variant": k, "text": line.variant(k), "why": why})
        ids.add(line.id)
        covered.update(n.lower() for n, _ in line.names)
        return True

    # (a) what went wrong last time it was said, worst first
    failed = [st for st in stats.values() if st["latest"] and st["latest"].get("failed")]
    failed.sort(key=lambda st: (-float(st["latest"].get("severity", 0)), _pool_at(st["line"]),
                                st["line"].id))
    for st in failed[:math.ceil(size * REPEAT_SHARE)]:
        add(st["line"], "again")

    # (c) names from his real use not said yet
    yours = 0
    for name, kind in real_names:
        if yours >= YOURS_MAX or len(chosen) >= size:
            break
        if name.lower() in covered:
            continue
        line = next((ln for ln in POOL if ln.id not in stats and ln.id not in ids and
                     any(n.lower() == name.lower() for n, _ in ln.names)), None)
        line = line or line_for_name(name, kind)
        if line is not None and line.id not in stats and add(line, "yours"):
            yours += 1

    # one "allowed, allowed" and one "terminate" in every batch
    for cat in ("confirm", "stop"):
        if any(c["line"].cat == cat for c in chosen):
            continue
        fresh = [ln for ln in POOL if ln.cat == cat and ln.id not in stats]
        old = sorted((st for st in stats.values() if st["line"].cat == cat),
                     key=lambda st: (st["count"], st["last"], _pool_at(st["line"])))
        pick = fresh[0] if fresh else (old[0]["line"] if old else None)
        if pick is not None:
            add(pick, "new" if pick.id not in stats else "again")

    # (b) not covered yet. Each category gets its share of the free places: its lines not
    # said yet, weighted up by how often he uses it (command log), so a batch stays a mix
    # (YouTube and music have the most lines; "terminate" has three). Biggest gap first;
    # inside a category a line with a name not heard yet, then pool order.
    fresh = [ln for ln in POOL if ln.id not in stats and ln.id not in ids]
    in_batch = Counter(c["line"].cat for c in chosen)
    remaining = Counter(ln.cat for ln in fresh)
    used = sum(real_cats.values())
    weight = {c: n * (1 + (2 * real_cats.get(c, 0) / used if used else 0))
              for c, n in remaining.items()}
    slots, total_w = size - len(chosen), sum(weight.values()) or 1.0
    target = {c: in_batch[c] + slots * w / total_w for c, w in weight.items()}
    position = {c: i for i, c in enumerate(CATEGORIES)}
    while len(chosen) < size:
        left = [ln for ln in fresh if ln.id not in ids]
        if not left:
            break
        cat = max({ln.cat for ln in left},
                  key=lambda c: (round(target[c] - in_batch[c], 9), -position.get(c, 99)))
        in_cat = [ln for ln in left if ln.cat == cat]
        in_cat.sort(key=lambda ln: (not any(n.lower() not in covered for n, _ in ln.names),
                                    _pool_at(ln)))
        add(in_cat[0], "new")
        in_batch[cat] += 1

    # (d) everything said already: the least said, longest ago, next wording
    if len(chosen) < size:
        again = sorted(stats.values(), key=lambda st: (st["count"], st["last"],
                                                       _pool_at(st["line"]), st["line"].id))
        for st in again:
            if len(chosen) >= size:
                break
            add(st["line"], "again")

    order = {c: i for i, c in enumerate(CATEGORIES)}
    chosen.sort(key=lambda c: (order.get(c["line"].cat, 99), _pool_at(c["line"]),
                               c["line"].id))
    return chosen


def plan_next(out: Path | None = None, memory_path: Path | None = None,
              command_log: Path | None = None, size: int = BATCH_SIZE) -> tuple[int, list]:
    history = load_history(out)
    names, cats = real_use(memory_path, command_log, phrase_names(history))
    return next_batch_number(history), plan_batch(history, size, names, cats)


# ---- one take ------------------------------------------------------------------------------------


def take_line(rec, wait_s: float = WAIT_S, max_s: float = MAX_LINE_S,
              clock=time.monotonic) -> tuple[np.ndarray | None, dict]:
    """Record one line: from PRE_S before speech starts until the voice detector has
    heard END_SILENCE_S of quiet (rec.vad is set up with it). (clip or None, info):
    info["waited"] no speech in wait_s; info["cut_off"] still talking at max_s."""
    rec.vad.reset()
    blocks: list[np.ndarray] = []
    start = last = None
    t0 = clock()
    info: dict = {}
    while True:
        x = rec._read()
        blocks.append(x)
        rec.vad.accept_waveform(x)
        speaking = rec.vad.is_speech_detected()
        while not rec.vad.empty():
            rec.vad.pop()
        n = len(blocks) * BLOCK
        if speaking:
            if start is None:
                start = max(0, n - int(PRE_S * RATE))     # like enroll.take_command
            last = n
        elif start is not None:
            break
        if start is None and clock() - t0 > wait_s:
            return None, {"waited": True}
        if start is not None and (n - start) / RATE > max_s:
            info["cut_off"] = True
            break
    audio = np.concatenate(blocks)
    end = n if info.get("cut_off") else last
    return trim_end(audio[start:end]), info


def _frames(clip: np.ndarray, hop: int = 320) -> np.ndarray:
    k = len(clip) // hop
    if k == 0:
        return np.zeros(1, np.float32)
    return np.sqrt(np.mean(clip[:k * hop].reshape(k, hop) ** 2, axis=1))


def speech_span(clip: np.ndarray, hop: int = 320) -> tuple[int, int]:
    """(first, last+1) sample of the loud part: 20 ms frames at 10%+ of the loudest."""
    e = _frames(clip, hop)
    loud = np.nonzero(e >= 0.1 * e.max())[0] if e.max() > 0 else []
    if len(loud) == 0:
        return 0, 0
    return int(loud[0] * hop), int((loud[-1] + 1) * hop)


def trim_end(clip: np.ndarray) -> np.ndarray:
    """Keep TAIL_S after the last loud moment (the detector's 1 s of quiet isn't needed)."""
    if clip is None or len(clip) == 0:
        return clip
    _, end = speech_span(clip)
    return clip[:min(len(clip), end + int(TAIL_S * RATE))] if end else clip


def expected_seconds(text: str) -> float:
    return 0.33 * max(1, len(re.findall(r"[A-Za-z0-9']+", text)))


def check_take(clip: np.ndarray | None, text: str, info: dict) -> tuple[bool, str]:
    """(usable, what to tell him if not)."""
    if clip is None or len(clip) == 0:
        return False, "I didn't hear anything."
    peak = float(np.abs(clip).max())
    if peak < 0.03:
        return False, "That was too quiet. A bit louder, please."
    if float(np.mean(np.abs(clip) >= 0.985)) > 0.002:
        return False, "That was too loud (it clipped). A little softer."
    if info.get("cut_off"):
        return False, "That ran on too long."
    a, b = speech_span(clip)
    spoken = (b - a) / RATE
    want = expected_seconds(text)
    if spoken < max(0.3, 0.4 * want):
        return False, "That was cut short."
    if spoken > 2.5 * want + 2.0:
        return False, "That was much longer than the line."
    return True, ""


# ---- saving ----------------------------------------------------------------------------------------


def split_for(line_id: str) -> str:
    """Fine-tune split: about 1 line in 8 held out, by line id (stable across batches)."""
    return "test" if zlib.crc32(line_id.encode("utf-8")) % 8 == 0 else "train"


def _append(path: Path, row: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path, "a", encoding="utf-8") as f:
        f.write(json.dumps(row, ensure_ascii=False) + "\n")


def new_folder(out: Path, now: time.struct_time | None = None) -> Path:
    base = time.strftime("%Y%m%d-%H%M", now or time.localtime())
    d, k = out / base, 2
    while d.exists():
        d, k = out / f"{base}-{k}", k + 1
    return d


def write_meta(folder: Path, meta: dict) -> None:
    folder.mkdir(parents=True, exist_ok=True)
    tmp = folder / "batch.json.tmp"
    tmp.write_text(json.dumps(meta, indent=2, ensure_ascii=False), encoding="utf-8")
    os.replace(tmp, folder / "batch.json")


def save_take(folder: Path, batch_no: int, n: int, item: dict, clip: np.ndarray,
              tries: int, quality: str, out: Path | None = None) -> dict:
    """Write NN.wav and its row (batch index, the shared index, and the fine-tune
    manifest when the take passed the checks). Never overwrites a clip."""
    from .testaudio import write_wav
    out = out or OUT
    folder.mkdir(parents=True, exist_ok=True)
    wav = folder / f"{n:02d}.wav"
    if wav.exists():
        raise FileExistsError(wav)
    write_wav(wav, clip)
    line: Line = item["line"]
    row = {"batch": batch_no, "folder": folder.name, "n": n, "id": line.id,
           "variant": int(item.get("variant", 0)), "text": item["text"],
           "command": command_text(item["text"]), "cat": line.cat, "kind": line.kind,
           "wake": line.wake, "names": [list(x) for x in line.names],
           "expect": line.expect, "audio": f"{folder.name}/{wav.name}",
           "seconds": round(len(clip) / RATE, 2), "peak": round(float(np.abs(clip).max()), 3),
           "tries": tries, "quality": quality, "why": item.get("why", ""),
           "t": time.strftime("%Y-%m-%d %H:%M:%S"), "source": "phrase_train",
           "confirmed": True}
    _append(folder / "index.jsonl", row)
    try:
        _append(out / "index.jsonl", row)
        if quality == "ok":
            _append(out / "manifest.jsonl",
                    {"id": f"phrase_{folder.name}_{n:02d}", "audio": str(wav.resolve()),
                     "text": item["text"], "source": "phrase_train",
                     "split": split_for(line.id)})
    except OSError:
        log.exception("phrase training: couldn't add to the shared index")
    return row


# ---- the session ------------------------------------------------------------------------------------


def make_recorder(cfg: dict):
    """enroll.Recorder on the configured mic, its voice detector waiting END_SILENCE_S
    (a pause after "Hey Jarvis," must not end the line)."""
    from .enroll import Recorder
    c = json.loads(json.dumps(cfg))
    c["stt"]["min_silence"] = END_SILENCE_S
    return Recorder(c)


def start_learner(folder: Path) -> subprocess.Popen | None:
    """phrase_learn in its own low-priority process that outlives this one (not tied to
    it: Jarvis can start while it learns)."""
    exe = ROOT / ".venv" / "Scripts" / "pythonw.exe"
    exe = exe if exe.exists() else Path(sys.executable)
    env = dict(os.environ, OMP_NUM_THREADS="2", OPENBLAS_NUM_THREADS="2",
               MKL_NUM_THREADS="2")
    args = [str(exe), "-m", "jarvis.phrase_learn", "--learn", "--batch", folder.name]
    base = subprocess.CREATE_NO_WINDOW | 0x00004000          # below normal priority
    for flags in (base | 0x01000000, base):                  # break away from a job if any
        try:
            proc = subprocess.Popen(args, cwd=str(ROOT), env=env, stdout=subprocess.DEVNULL,
                                    stderr=subprocess.DEVNULL, creationflags=flags)
            log.info("phrase training: learning from %s in the background (pid %d)",
                     folder.name, proc.pid)
            return proc
        except OSError:
            continue
    log.error("phrase training: couldn't start the learning process")
    return None


def learn_minutes(lines: int) -> int:
    return max(3, round(3 + lines * 0.12))


def run(ov, cfg: dict, rec=None, sleep=time.sleep, clock=time.monotonic,
        learner=start_learner, out: Path | None = None, memory_path: Path | None = None,
        command_log: Path | None = None, jarvis_running=lambda: False) -> dict:
    """The recording session in the box. Returns {"folder", "saved", "batch"}."""
    out = out or OUT
    status = "Jarvis phrase training"
    result = {"folder": None, "saved": 0, "batch": None, "learner": None}
    try:
        batch_no, plan = plan_next(out, memory_path, command_log)
        result["batch"] = batch_no
        total = len(plan)
        minutes = max(1, round(total * SECONDS_PER_LINE / 60))
        ov.message(f"Phrase training, batch {batch_no}: {total} lines, about {minutes} "
                   "minutes. Read each line as it shows, the way you'd say it to Jarvis.",
                   status=status)
        if rec is None:
            rec = make_recorder(cfg)
            rec.on_level = ov.level
        sleep(6)
        folder = new_folder(out)
        meta = {"batch": batch_no, "folder": folder.name,
                "started": time.strftime("%Y-%m-%d %H:%M:%S"),
                "planned": [{"id": p["line"].id, "variant": p["variant"], "text": p["text"],
                             "why": p["why"]} for p in plan]}
        misses = 0
        for i, item in enumerate(plan, 1):
            where = f"Batch {batch_no}, line {i} of {total}"
            note = {"again": "said again", "yours": "from your own use"}.get(item["why"], "")
            take, tries, ok = None, 0, False
            for attempt in range(TRIES):
                ov.prompt(f"Say  “{item['text']}”", where, note or None)
                sleep(0.25)
                rec.flush()
                clip, info = take_line(rec, clock=clock)
                tries += 1
                ok, why = check_take(clip, item["text"], info)
                if clip is not None:
                    take = (clip, why)
                if ok:
                    break
                note = why + (" Say it again." if attempt < TRIES - 1 else "")
            if take is None:
                misses += 1
                if misses >= MISSES_TO_STOP:
                    ov.message("No speech for a while, so I'm stopping here.", status=status)
                    sleep(3)
                    break
                continue
            misses = 0
            if not result["saved"]:
                write_meta(folder, meta)
            save_take(folder, batch_no, i, item, take[0], tries,
                      "ok" if ok else f"low: {take[1]}", out)
            result["saved"] += 1
            ov.prompt(f"Say  “{item['text']}”", where, "✓")
            sleep(0.2)
        if not result["saved"]:
            ov.message("Nothing was recorded, so there's nothing to learn from.",
                       status=status)
            sleep(5)
            return result
        result["folder"] = folder
        # Names go into memory now, while Jarvis is off (it keeps memory.json open and
        # would write its own copy over a change made while it runs).
        from .phrase_learn import add_names
        lines = [line_from_row(r) for r in read_jsonl(folder / "index.jsonl")]
        names = add_names(lines, memory_path, running=jarvis_running())
        meta.update(recorded=result["saved"], names_before=names["before"],
                    names_added=names["added"], names_not_added=names["not_added"],
                    names_note=names["note"])
        write_meta(folder, meta)
        result["learner"] = learner(folder)
        later = ("Learning from batch {} in the background, about {} minutes. You can "
                 "start Jarvis now.").format(batch_no, learn_minutes(result["saved"]))
        if result["learner"] is None:
            later = "Couldn't start the learning; it runs at the next phrase training."
        ov.message(f"Recorded {result['saved']} lines. {later}", status=status)
        sleep(10)
    except Exception:
        log.exception("phrase training failed")
        ov.message("Phrase training failed. Details are in data/jarvis.log.", status=status,
                   error=True)
        sleep(6)
    finally:
        ov.hide().wait(1)
        ov.close()
    return result


def make_shortcut() -> Path:
    """Desktop\\Jarvis_training\\Jarvis Phrase Training.lnk (design note: the
    training shortcuts in one folder), with Jarvis's icon."""
    SHORTCUT_DIR.mkdir(parents=True, exist_ok=True)
    lnk = SHORTCUT_DIR / f"{SHORTCUT_NAME}.lnk"
    exe = ROOT / ".venv" / "Scripts" / "pythonw.exe"
    ico = ROOT / "assets" / "jarvis.ico"
    q = lambda p: str(p).replace("'", "''")          # noqa: E731
    ps = (f"$s = (New-Object -ComObject WScript.Shell).CreateShortcut('{q(lnk)}'); "
          f"$s.TargetPath = '{q(exe)}'; $s.Arguments = '-m jarvis.phrase_train'; "
          f"$s.WorkingDirectory = '{q(ROOT)}'; $s.IconLocation = '{q(ico)},0'; "
          "$s.Description = 'Read 40 lines so Jarvis learns your voice and names'; "
          "$s.Save()")
    subprocess.run(["powershell", "-NoProfile", "-Command", ps], check=True,
                   creationflags=subprocess.CREATE_NO_WINDOW)
    return lnk


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--plan", action="store_true", help="print the next batch, record nothing")
    ap.add_argument("--shortcut", action="store_true",
                    help="make the Jarvis_training shortcut and stop")
    args = ap.parse_args()
    if args.plan:
        batch_no, plan = plan_next()
        for i, p in enumerate(plan, 1):
            print(f"{batch_no}.{i:02d}  [{p['line'].cat}, {p['why']}]  {p['text']}")
        return
    if args.shortcut:
        print(make_shortcut())
        return
    from .app import JARVIS_MUTEX, SETUP_MUTEX, _claim, _is_running, _notice, _setup_logging
    _setup_logging()
    cfg = load_config()
    if _is_running(JARVIS_MUTEX):
        _notice(cfg, "Jarvis is running. Say \"Hey Jarvis, shut down\" first, then start "
                     "phrase training again.")
        return
    if not _claim(SETUP_MUTEX):
        _notice(cfg, "Voice setup or a training is already running. If you can't see its "
                     "box, it closes by itself within 30 minutes.")
        return
    guard = threading.Timer(MAX_RUN_S, lambda: os._exit(1))
    guard.daemon = True
    guard.start()
    from .overlay import Overlay
    ov = Overlay(cfg["overlay"])
    threading.Thread(target=run, args=(ov, cfg),
                     kwargs={"jarvis_running": lambda: _is_running(JARVIS_MUTEX)},
                     daemon=True, name="phrase-training").start()
    ov.run()
    os._exit(0)


if __name__ == "__main__":
    main()
