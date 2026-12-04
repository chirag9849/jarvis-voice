"""Improving the local Whisper on the owner's own confirmed clips: the pure logic.

Design note: "once a command is confirmed ... train the model on it, the
local one. Slowly, the local model keeps getting better"; "The 30 to 40 phrases are not
for retraining but for improving it slowly"; "why not just add to the training with
these 40 for now, and then we'll build more later?"

The trainer is scripts/whisper_improve.py, run in its own venv on the SSD
(%USERPROFILE%\\Jarvis\\train\\venv, torch + transformers + peft). This module has
everything that doesn't need torch, so the Jarvis venv can test it
(tests/test_whisper_improve.py): reading the clips, the fixed splits, words wrong,
the keep / reject decision, the report, the one-line result for the phrase learner.

Splits. Every clip gets one of:
  train       trained on
  dev         not trained on; only picks when to stop training (early stop)
  heldout     never trained on; "words wrong on clips it didn't train on" is measured here
  regression  ordinary speech (his everyday sentences, Windows TTS): never trained on;
              tuning must not make it worse
The split comes from a hash of the clip's words (not its id), so it never changes as
data grows, and the same sentence can't be trained on in one batch and tested in
another (his lines come back in later batches, and the enroll commands exist on two mics).

Nothing here writes into data/. Results go under %USERPROFILE%\\Jarvis\\models\\whisper_tuned.
"""
from __future__ import annotations

import ast
import hashlib
import json
import os
import re
import time
from pathlib import Path

TRAIN_ROOT = Path.home() / "Jarvis" / "train"
OUT_ROOT = Path.home() / "Jarvis" / "models" / "whisper_tuned"
TTS_DIR = TRAIN_ROOT / "regression_tts"

HELDOUT_SHARE = 0.2
DEV_SHARE = 0.1
SPLIT_SALT = "jarvis-whisper-1"      # changing it reshuffles every split: never change it
REGRESSION_SOURCES = ("owner_talk", "tts")
MIN_HELDOUT_CLIPS = 5
RESERVED_PORTS = (8765, 8766, 8767, 8775)  # Relay, Jarvis's two whisper-servers + llama-server (8775)
EVAL_PORTS = tuple(range(8790, 8800))

# Ordinary sentences for the regression set, read by the two Windows voices
# (jarvis.testaudio.VOICES). Everyday English, nothing like a command.
TTS_SENTENCES = (
    "The train to the airport leaves every twenty minutes.",
    "She bought fresh bread and a dozen eggs at the market.",
    "Could you send me the notes from yesterday's meeting?",
    "The weather should clear up by the end of the week.",
    "My brother is learning to play the guitar.",
    "We watched the sunset from the roof of the old hotel.",
    "Please remember to water the plants while I'm away.",
    "The library closes early on public holidays.",
    "He fixed the bicycle chain with an old pair of pliers.",
    "Our team finished the project two days ahead of schedule.",
    "The coffee here is strong, but the cake is even better.",
    "I think the meeting room on the third floor is free.",
    "They moved to a quiet town near the coast last spring.",
    "The doctor said to drink more water and get some rest.",
    "Turn left at the bakery and the school is on your right.",
    "It took us almost an hour to find a parking spot.",
)

_NUM = {w: str(i) for i, w in enumerate(
    "zero one two three four five six seven eight nine ten eleven twelve thirteen fourteen "
    "fifteen sixteen seventeen eighteen nineteen".split())}
_TENS = {w: str(10 * i) for i, w in enumerate(
    "twenty thirty forty fifty sixty seventy eighty ninety".split(), 2)}


# ---- words wrong --------------------------------------------------------------------------

def words(text: str) -> list[str]:
    """The words compared: lower case, letters / digits / apostrophes (as
    scripts/eval_whisper.py, tonight's comparisons), plus spelled numbers as digits so
    "thirty seconds" and "30 seconds" count the same for every model."""
    raw = re.findall(r"[a-z0-9']+", str(text).lower().replace("lo-fi", "lofi"))
    out: list[str] = []
    i = 0
    while i < len(raw):
        w = raw[i]
        if w in _TENS:
            n = int(_TENS[w])
            if i + 1 < len(raw) and raw[i + 1] in _NUM and 0 < int(_NUM[raw[i + 1]]) < 10:
                n += int(_NUM[raw[i + 1]])
                i += 1
            out.append(str(n))
        elif w in _NUM:
            out.append(_NUM[w])
        else:
            out.append(w)
        i += 1
    return out


def word_errors(ref: str, hyp: str) -> int:
    """Substitutions + insertions + deletions between the two word lists."""
    r, h = words(ref), words(hyp)
    d = list(range(len(h) + 1))
    for i, rw in enumerate(r, 1):
        prev, d[0] = d[0], i
        for j, hw in enumerate(h, 1):
            cur = min(d[j] + 1, d[j - 1] + 1, prev + (rw != hw))
            prev, d[j] = d[j], cur
    return d[len(h)]


def score(pairs) -> dict:
    """pairs: (reference, heard). errors / ref_words is the headline number ("words
    wrong"); mean_clip_wer is how tonight's comparisons averaged (per clip)."""
    n = ref_words = errors = exact = 0
    per_clip = 0.0
    for ref, hyp in pairs:
        e, rw = word_errors(ref, hyp), max(1, len(words(ref)))
        n += 1
        ref_words += rw
        errors += e
        exact += e == 0
        per_clip += e / rw
    return {"clips": n, "ref_words": ref_words, "errors": errors,
            "wer": errors / ref_words if ref_words else 0.0,
            "mean_clip_wer": per_clip / n if n else 0.0, "exact": exact}


# ---- labels --------------------------------------------------------------------------------

def label_text(text: str) -> str:
    """The training target in Whisper's own style (leading space, capital first letter,
    final full stop), so the model learns his words, not a new punctuation habit."""
    t = " ".join(str(text).split())
    if not t:
        return ""
    if t[0].islower():
        t = t[0].upper() + t[1:]
    if t[-1].isalnum():
        t += "."
    return " " + t


# ---- splits --------------------------------------------------------------------------------

def group_key(row: dict, key: str = "text") -> str:
    if key == "id":
        return f"{row.get('source', '')}:{row.get('id', '')}"
    return " ".join(words(row.get("text", "")))


def unit(s: str) -> float:
    """A stable number in [0, 1) for a string."""
    h = hashlib.sha1(f"{SPLIT_SALT}:{s}".encode("utf-8")).hexdigest()[:12]
    return int(h, 16) / float(16 ** 12)


def clip_key(row: dict) -> str:
    """A short file-safe name for a clip (its cached encoder output)."""
    return hashlib.sha1(f"{row.get('source', '')}:{row.get('id', '')}".encode("utf-8")
                        ).hexdigest()[:16]


def assign_split(row: dict, key: str = "text", heldout: float = HELDOUT_SHARE,
                 dev: float = DEV_SHARE) -> str:
    if row.get("source") in REGRESSION_SOURCES:
        return "regression"
    u = unit(group_key(row, key))
    if u < heldout:
        return "heldout"
    if u < heldout + dev:
        return "dev"
    return "train"


# ---- reading the clips ---------------------------------------------------------------------

def _literal_list(py_file: Path, name: str) -> list[str]:
    """A list assigned at the top of a Jarvis module, read without importing it (those
    modules import the mic and speech models)."""
    tree = ast.parse(Path(py_file).read_text(encoding="utf-8"))
    for node in tree.body:
        if isinstance(node, ast.Assign) and any(
                isinstance(t, ast.Name) and t.id == name for t in node.targets):
            return list(ast.literal_eval(node.value))
    raise KeyError(f"{name} not in {py_file}")


def labelled_clips(data_dir: Path, code_dir: Path) -> list[dict]:
    """The 32 clips with known text from the 2026-11-17 speech comparisons
    (scripts/eval_whisper.py): voice setup's 10 commands on the Lenovo mic and on NVIDIA
    Broadcast (trained / held out), and wake training's 12 everyday sentences on the
    Lenovo mic (his ordinary speech: the regression set)."""
    data_dir, code_dir = Path(data_dir), Path(code_dir)
    commands = _literal_list(code_dir / "enroll.py", "COMMANDS")
    sentences = _literal_list(code_dir / "wake_train.py", "SENTENCES")
    rows = []
    for i, text in enumerate(commands):
        for source, folder in (("enroll_lenovo", data_dir / "enroll"),
                               ("enroll_nvidia", data_dir / "backup_nvidia_broadcast" / "enroll")):
            rows.append({"id": f"{source}/cmd_{13 + i}", "audio": str(folder / f"cmd_{13 + i}.wav"),
                         "text": text, "source": source})
    for i, text in enumerate(sentences):
        rows.append({"id": f"owner_talk/neg_{i + 1:02d}",
                     "audio": str(data_dir / "wake_train" / f"neg_{i + 1:02d}.wav"),
                     "text": text, "source": "owner_talk"})
    return rows


def _read_jsonl(path: Path) -> list[dict]:
    out = []
    try:
        with open(path, encoding="utf-8-sig") as f:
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


_TEXT_KEYS = ("text", "said", "phrase", "line", "words")
_AUDIO_KEYS = ("audio", "wav", "clip", "file", "path")
_BAD_STATUS = {"skipped", "skip", "redo", "bad", "failed", "discarded", "retake", "rejected",
               "unconfirmed", "wrong"}


def _first(row: dict, keys) -> str | None:
    for k in keys:
        v = row.get(k)
        if isinstance(v, str) and v.strip():
            return v.strip()
    return None


def confirmed(row: dict) -> bool:
    """False if the row says its words aren't confirmed (never train on those)."""
    for k in ("confirmed", "ok", "keep", "usable"):
        if row.get(k) is False:
            return False
    for k in ("skipped", "discarded", "retake", "bad"):
        if row.get(k) is True:
            return False
    status = str(row.get("status") or row.get("label") or "").strip().lower()
    return status not in _BAD_STATUS


def manifest_rows(path: Path, source: str | None = None) -> list[dict]:
    """Rows of a manifest JSONL ({"id", "audio", "text", "source", "split"}), e.g. the
    confirmed-commands export (scripts/export_training.py). Relative audio paths are
    taken from the file's folder. Rows that say they aren't confirmed are left out."""
    path = Path(path)
    out = []
    for row in _read_jsonl(path):
        text, audio = _first(row, _TEXT_KEYS), _first(row, _AUDIO_KEYS)
        if not text or not audio or not confirmed(row):
            continue
        a = Path(audio)
        if not a.is_absolute():
            a = path.parent / a
        cid = str(row.get("id") or a.stem)
        out.append({"id": cid, "audio": str(a), "text": " ".join(text.split()),
                    "source": str(row.get("source") or source or path.stem),
                    "given_split": row.get("split")})
    return out


def _phrase_ok(row: dict) -> bool:
    """A phrase take good enough to train on: confirmed, and the recorder's quality
    check passed ("ok"; "low: <why>" = cut off, too quiet, too short ...)."""
    q = str(row.get("quality", "ok")).strip().lower()
    return confirmed(row) and (q == "ok" or q == "")


def phrase_clips(root: Path) -> list[dict]:
    """The phrase recorder's clips (jarvis.phrase_train, data/phrase_train/):
    manifest.jsonl (takes that passed its checks, absolute paths) first, then the
    shared index.jsonl and each batch's <folder>/index.jsonl ("audio" relative to the
    phrase root, "<folder>/NN.wav"), so a take whose manifest line failed to write is
    still found. Each recording once (by file). The text is the whole line he read,
    "Hey Jarvis, ..." included, as the clip has it. Source "phrase_train"."""
    root = Path(root)
    if not root.is_dir():
        return []
    files = [root / "manifest.jsonl", root / "index.jsonl"] + sorted(root.glob("*/index.jsonl"))
    seen_audio, out = set(), []
    for p in files:
        if not p.is_file():
            continue
        for raw in _read_jsonl(p):
            text, audio = _first(raw, _TEXT_KEYS), _first(raw, _AUDIO_KEYS)
            if not text or not audio or not _phrase_ok(raw):
                continue
            a = Path(audio)
            if not a.is_absolute():
                for cand in (root / a, p.parent / a, root / str(raw.get("folder", "")) / a.name):
                    if cand.exists():
                        a = cand
                        break
                else:
                    a = root / a
            key_a = os.path.normcase(os.path.abspath(str(a)))
            if key_a in seen_audio:
                continue
            seen_audio.add(key_a)
            if p.name == "manifest.jsonl" and raw.get("id"):
                cid = str(raw["id"])
            elif raw.get("folder") and raw.get("n") is not None:
                cid = f"phrase_{raw['folder']}_{int(raw['n']):02d}"
            else:
                cid = f"phrase_{a.parent.name}_{a.stem}"
            out.append({"id": cid, "audio": str(a), "text": " ".join(text.split()),
                        "source": "phrase_train", "given_split": raw.get("split")})
    return out


def tts_clips(folder: Path = TTS_DIR) -> list[dict]:
    """The Windows TTS regression clips (made once by the trainer: index.jsonl)."""
    return [dict(r, source="tts") for r in manifest_rows(Path(folder) / "index.jsonl", "tts")]


def build_manifest(rows: list[dict], key: str = "text") -> tuple[list[dict], list[dict]]:
    """Checked, de-duplicated rows with their split, and the rows left out (with why).
    A clip whose words match a regression sentence is never trained on (held out), so
    the regression set stays unseen."""
    kept, skipped = [], []
    seen_ids, seen_audio = set(), set()
    reg_keys = {group_key(r) for r in rows if r.get("source") in REGRESSION_SOURCES}
    for r in rows:
        text, audio = str(r.get("text") or "").strip(), str(r.get("audio") or "").strip()
        why = None
        if not words(text):
            why = "no words"
        elif not confirmed(r):
            why = "not confirmed"
        elif not audio or not os.path.isfile(audio):
            why = "audio missing"
        cid = f"{r.get('source', '')}:{r.get('id', '')}"
        akey = os.path.normcase(os.path.abspath(audio)) if audio else ""
        if why is None and cid in seen_ids:
            why = "duplicate id"
        if why is None and akey in seen_audio:
            why = "same audio twice"
        if why:
            skipped.append(dict(r, why=why))
            continue
        seen_ids.add(cid)
        seen_audio.add(akey)
        row = {"id": str(r.get("id")), "audio": audio, "text": " ".join(text.split()),
               "source": str(r.get("source") or "unknown"), "split": assign_split(r, key)}
        if r.get("given_split"):
            row["given_split"] = r["given_split"]
        if row["split"] in ("train", "dev") and group_key(row) in reg_keys:
            row["split"] = "heldout"
        kept.append(row)
    return kept, skipped


def counts(rows: list[dict]) -> dict:
    """{split: {source: n}}."""
    out: dict = {}
    for r in rows:
        out.setdefault(r["split"], {}).setdefault(r["source"], 0)
        out[r["split"]][r["source"]] += 1
    return out


def write_manifest(path: Path, rows: list[dict]) -> None:
    atomic_write(path, "".join(json.dumps(r, ensure_ascii=False) + "\n" for r in rows))


# ---- the training recipe -------------------------------------------------------------------

def recipe(n_train: int, n_dev: int, base: str) -> dict:
    """Small data: low rank, small steps, early stop on the dev clips. The encoder is
    frozen; LoRA goes on the decoder (it turns sounds into words and names)."""
    small = any(s in base.lower() for s in ("tiny", "base", "small"))
    return {
        "lora_r": 8, "lora_alpha": 16, "lora_dropout": 0.1,
        "targets": "decoder: self and cross attention q/k/v/out, fc1, fc2",
        "lr": 5e-4 if small else 1e-4,
        "accum": 4, "micro_batch": 1, "weight_decay": 0.01, "warmup_steps": 2,
        "max_epochs": 10 if n_dev else 3, "patience": 2 if n_dev else 0,
        "seed": 0, "encoder_top_layers": 0,
        "steps_per_epoch": max(1, -(-n_train // 4)),
    }


# ---- keep or not ---------------------------------------------------------------------------

def decide(base: dict, cand: dict, previous: dict | None = None,
           min_heldout: int = MIN_HELDOUT_CLIPS, regression_slack: int = 0) -> dict:
    """base / cand / previous: {"heldout": score(), "regression": score()} through
    whisper.cpp. Kept only if words wrong on the held-out clips drop below the current
    model (and below the last kept candidate, re-scored on today's clips), and the
    regression set gets no more words wrong than the current model (+ slack)."""
    why: list[str] = []
    bh, ch = base["heldout"], cand["heldout"]
    br, cr = base.get("regression") or score([]), cand.get("regression") or score([])
    keep = True
    if ch["clips"] < min_heldout:
        keep = False
        why.append(f"only {ch['clips']} held-out clips (needs {min_heldout})")
    if ch["errors"] >= bh["errors"]:
        keep = False
        why.append(f"held-out words wrong {bh['errors']} -> {ch['errors']}: not fewer")
    if previous is not None and ch["errors"] >= previous["heldout"]["errors"]:
        keep = False
        why.append(f"not better than the last kept candidate "
                   f"({previous['heldout']['errors']} -> {ch['errors']})")
    if cr["errors"] > br["errors"] + regression_slack:
        keep = False
        why.append(f"ordinary speech words wrong {br['errors']} -> {cr['errors']}: worse")
    if keep:
        why.append(f"held-out words wrong {bh['errors']} -> {ch['errors']}, ordinary speech "
                   f"{br['errors']} -> {cr['errors']}")
    return {"keep": keep, "why": why,
            "heldout": {"before": bh["wer"], "after": ch["wer"],
                        "errors_before": bh["errors"], "errors_after": ch["errors"],
                        "clips": ch["clips"]},
            "regression": {"before": br["wer"], "after": cr["wer"],
                           "errors_before": br["errors"], "errors_after": cr["errors"],
                           "clips": cr["clips"]}}


def _pct(a: float, b: float | None = None) -> tuple[str, str] | str:
    def one(x: float, digits: int) -> str:
        return f"{x * 100:.{digits}f}%"
    if b is None:
        return one(a, 0)
    digits = 0 if round(a * 100) != round(b * 100) or a == b else 1
    return one(a, digits), one(b, digits)


def result_line(decision: dict | None, not_run: str | None = None) -> str:
    """The one line for the phrase learner's summary."""
    if not_run:
        return f"Whisper: not trained this time ({not_run}), kept the current one"
    h, r = decision["heldout"], decision["regression"]
    before, after = _pct(h["before"], h["after"])
    head = f"Whisper: {before} -> {after} words wrong on clips it didn't train on"
    if decision["keep"]:
        return head + ", kept"
    if h["clips"] < MIN_HELDOUT_CLIPS and h["errors_after"] < h["errors_before"]:
        return head + f" (only {h['clips']} such clips, too few to judge), kept the current one"
    if h["errors_after"] < h["errors_before"] and r["errors_after"] > r["errors_before"]:
        rb, ra = _pct(r["before"], r["after"])
        return head + f", but ordinary speech got worse ({rb} -> {ra}), kept the current one"
    return head + ", not better, kept the current one"


# ---- report, history, result files ---------------------------------------------------------

def atomic_write(path: Path, text: str) -> None:
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + ".tmp")
    with open(tmp, "w", encoding="utf-8") as f:
        f.write(text)
    os.replace(tmp, path)


def run_dir(root: Path, now: float | None = None) -> Path:
    """root/<YYYYMMDD-HHMM>, with -2, -3 ... if that minute is taken. Never reused."""
    root = Path(root)
    name = time.strftime("%Y%m%d-%H%M", time.localtime(now if now is not None else time.time()))
    p, k = root / name, 2
    while p.exists():
        p, k = root / f"{name}-{k}", k + 1
    p.mkdir(parents=True)
    return p


def append_history(root: Path, entry: dict) -> None:
    Path(root).mkdir(parents=True, exist_ok=True)
    with open(Path(root) / "history.jsonl", "a", encoding="utf-8") as f:
        f.write(json.dumps(entry, ensure_ascii=False) + "\n")


def history(root: Path) -> list[dict]:
    return _read_jsonl(Path(root) / "history.jsonl")


def last_kept(root: Path, base: str) -> dict | None:
    """The newest kept candidate for this base model whose model file still exists."""
    for e in reversed(history(root)):
        if e.get("keep") and e.get("base") == base and e.get("model") and \
                os.path.isfile(e["model"]):
            return e
    return None


def batch_name(folder: str | Path | None) -> str:
    if not folder:
        return "manual"
    name = Path(str(folder).rstrip("\\/")).name or "manual"
    return re.sub(r"[^A-Za-z0-9._-]+", "_", name)[:60] or "manual"


def write_result(root: Path, batch: str, line: str, extra: dict | None = None) -> Path:
    """results/<batch>.json and latest_result.json: what the phrase learner reads."""
    body = dict(extra or {}, batch=batch, line=line,
                finished=time.strftime("%Y-%m-%d %H:%M:%S"))
    text = json.dumps(body, ensure_ascii=False, indent=1)
    p = Path(root) / "results" / f"{batch_name(batch)}.json"
    atomic_write(p, text)
    atomic_write(Path(root) / "latest_result.json", text)
    return p


def read_result(batch: str | Path | None = None, root: Path = OUT_ROOT) -> dict | None:
    """For the phrase learner (Jarvis venv): the trainer's result for that batch folder
    (or the latest), or None while it's still running / never ran."""
    p = Path(root) / ("latest_result.json" if batch is None
                      else f"results/{batch_name(batch)}.json")
    try:
        return json.loads(p.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None


def summary_text(report: dict) -> str:
    """Plain English for the owner (no jargon he has to look up)."""
    lines = [report.get("line", "")]
    d = report.get("decision")
    c = report.get("counts", {})
    n = {k: sum(v.values()) for k, v in c.items()}
    lines.append(f"Clips: {n.get('train', 0)} trained on, {n.get('dev', 0)} used to decide "
                 f"when to stop, {n.get('heldout', 0)} held out for the test, "
                 f"{n.get('regression', 0)} of ordinary speech checked so it doesn't get worse.")
    for name, sc in (report.get("scores") or {}).items():
        h, r = sc.get("heldout"), sc.get("regression")
        part = []
        if h:
            part.append(f"held out {h['wer'] * 100:.1f}% words wrong ({h['errors']} of "
                        f"{h['ref_words']}, {h['exact']}/{h['clips']} exactly right)")
        if r:
            part.append(f"ordinary speech {r['wer'] * 100:.1f}% ({r['errors']} of "
                        f"{r['ref_words']})")
        lines.append(f"  {name}: " + "; ".join(part))
    if d:
        lines.append(("Kept as a candidate. " if d["keep"] else "Not kept. ") +
                     "; ".join(d["why"]) + ".")
    if report.get("model"):
        lines.append(f"Model: {report['model']}")
    lines.append("Jarvis's own model is not changed by this; switching is a separate choice.")
    return "\n".join(x for x in lines if x) + "\n"


# ---- graphics card and ports ---------------------------------------------------------------

def parse_nvidia_smi(text: str) -> list[dict]:
    """`nvidia-smi --query-gpu=memory.total,memory.used,memory.free
    --format=csv,noheader,nounits` -> [{"total", "used", "free"}] in MB."""
    out = []
    for line in str(text).splitlines():
        parts = [p.strip() for p in line.split(",")]
        if len(parts) != 3:
            continue
        try:
            total, used, free = (int(float(p)) for p in parts)
        except ValueError:
            continue
        out.append({"total": total, "used": used, "free": free})
    return out


def pick_port(is_free, candidates=EVAL_PORTS) -> int | None:
    """The first free port for the test server, never Jarvis's own."""
    for p in candidates:
        if p in RESERVED_PORTS:
            continue
        if is_free(p):
            return p
    return None
