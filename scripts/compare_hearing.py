"""ElevenLabs Scribe v3 Live, the same with its mixed-language setting, and OpenAI's
gpt-live-transcribe, on the owner's own recordings with known text (owner, message 299,
2026-12-22: "you may run the comparison on my saved voice clips as proposed").

    .venv\\Scripts\\python scripts\\compare_hearing.py            the plan and its cost, nothing sent
    .venv\\Scripts\\python scripts\\compare_hearing.py --run      the paid run

Only clips he read from a script are used (phrase training, voice setup, the wake
sentences): their text is known, so words wrong can be counted. The voice log of real
commands is never opened. Keys come from the user variables ELEVENLABS_API_KEY and
OPENAI_API_KEY only; nothing here creates, asks for or prints a key. Jarvis's settings
are not touched. MAX_USD is a hard stop, checked before every clip is sent.

Every arm gets the same audio at speaking pace in 80 ms blocks, the same word list, and
an explicit "that was the end" 0.25 s after the last loud moment. Times are from the end
of the voice (last loud moment) and from the commit to the final text.
Results: data/hearing_compare/<time>.json (stays on this PC).
"""
from __future__ import annotations

import argparse
import base64
import json
import os
import random
import re
import statistics
import sys
import threading
import time
from pathlib import Path
from urllib.parse import urlencode

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from jarvis import phrase_learn, phrase_train, scribe, spend  # noqa: E402
from jarvis.config import DATA_DIR  # noqa: E402
from jarvis.testaudio import read_wav  # noqa: E402

RATE = 16000
BLOCK = RATE * 80 // 1000
TAIL = RATE // 4
MAX_USD = 0.10                  # he was told "a few cents": past this, stop and ask him
EL_PER_H = 0.30                 # with a word list (his plan's rate: 0.22 + 0.08)
OPENAI_PER_MIN = 0.017          # model page, read 2026-12-22
OPENAI_URL = "wss://api.openai.com/v1/realtime?intent=transcription"
ARMS = ("eleven", "eleven_multi", "openai")
NAMES = {"eleven": "ElevenLabs, as Jarvis uses it", "eleven_multi": "ElevenLabs, mixed languages on",
         "openai": "OpenAI gpt-live-transcribe"}
SKIP_CATS = {"whatsapp", "confirm"}    # chat lines can hold a person's name: left out


# ---- the clips ---------------------------------------------------------------------------

def _literal(path: Path, name: str) -> list[str]:
    """A list from a source file, without importing it (it would open audio libraries)."""
    import ast
    for node in ast.parse(path.read_text(encoding="utf-8")).body:
        if isinstance(node, ast.Assign) and getattr(node.targets[0], "id", "") == name:
            return list(ast.literal_eval(node.value))
    return []


def find_clips(data: Path = DATA_DIR) -> list[dict]:
    out = []
    folder = data / "phrase_train"
    for r in phrase_train.read_jsonl(folder / "index.jsonl"):
        if r.get("quality") != "ok" or r.get("cat") in SKIP_CATS or not r.get("text"):
            continue
        names = [n[0] for n in r.get("names") or []]
        out.append({"id": f"phrase {r.get('id')} {r.get('audio')}", "text": r["text"], "cat": r.get("cat", ""),
                    "names": names, "path": folder / str(r.get("audio", ""))})
    for i, t in enumerate(_literal(ROOT / "jarvis" / "enroll.py", "COMMANDS")):
        out.append({"id": f"setup {i + 1}", "text": t, "cat": "setup", "names": [],
                    "path": data / "enroll" / f"cmd_{13 + i}.wav"})
    for i, t in enumerate(_literal(ROOT / "jarvis" / "wake_train.py", "SENTENCES")):
        out.append({"id": f"sentence {i + 1}", "text": t, "cat": "sentence", "names": [],
                    "path": data / "wake_train" / f"neg_{i + 1:02d}.wav"})
    return [c for c in out if c["path"].is_file()]


def load(clip: dict) -> dict | None:
    a = np.asarray(read_wav(clip["path"]), np.float32)
    _, end = phrase_train.speech_span(a)
    if not end:
        return None
    a = np.concatenate([a, np.zeros(TAIL, np.float32)])[:end + TAIL]
    return {**clip, "audio": a, "speech_end": end / RATE, "seconds": len(a) / RATE}


def usd(arm: str, seconds: float) -> float:
    return seconds / 60 * OPENAI_PER_MIN if arm == "openai" else seconds / 3600 * EL_PER_H


def choose(clips: list[dict], arms, max_usd: float, seed: int = 299) -> list[dict]:
    """A spread over the kinds of line (round robin), Hinglish and names first, until the
    plan's cost would reach max_usd."""
    groups: dict[str, list] = {}
    for c in clips:
        groups.setdefault(c["cat"], []).append(c)
    rnd = random.Random(seed)
    for g in groups.values():
        rnd.shuffle(g)
    order = sorted(groups, key=lambda k: (k not in ("hinglish", "music", "youtube"), k))
    out, cost = [], 0.0
    while any(groups.values()):
        for k in order:
            if groups[k]:
                c = groups[k].pop()
                more = sum(usd(a, c["seconds"]) for a in arms)
                if cost + more <= max_usd:
                    out.append(c)
                    cost += more
    return out


def word_list(clips: list[dict]) -> list[str]:
    """The same list for every arm: the app names, then names in the chosen lines."""
    names = scribe.keyterms(phrase_learn.NamesView([n for c in clips for n in c["names"]]), {})
    return [n for n in scribe.live_keyterms(names) if not re.search(r"[<>\r\n]", n)]


# ---- one clip through one arm --------------------------------------------------------------

class Failed(Exception):
    pass


def _eleven(arm: str, terms: list[str], key: str) -> dict:
    q = [("model_id", scribe.LIVE_MODEL), ("audio_format", "pcm_16000"), ("commit_strategy", "manual")]
    if arm == "eleven_multi":
        q.append(("multilang_mode", "true"))
    q += [("keyterms", t) for t in terms]
    committed: list[str] = []

    def chunk(pcm: bytes, commit: bool = False) -> list[dict]:
        return [{"message_type": "input_audio_chunk", "audio_base_64": base64.b64encode(pcm).decode(),
                 "commit": commit, "sample_rate": RATE}]

    def read(m: dict, sent: bool):
        k = str(m.get("message_type", ""))
        if k == "session_started":
            return "ready", ""
        if k == "partial_transcript":
            return "partial", " ".join([*committed, str(m.get("text", ""))]).strip()
        if k == "committed_transcript":
            committed.append(str(m.get("text", "")).strip())
            return ("final" if sent else "partial"), " ".join(committed).strip()
        if k == "insufficient_audio_activity":
            return "final", ""
        if k.endswith("error") or k in scribe._LIVE_NOT_CREDIT or k in ("quota_exceeded", scribe.UNUSUAL):
            raise Failed(f"{k}: {m.get('error') or m.get('message') or ''}")
        return "", ""

    return {"url": f"{scribe.LIVE_URL}?{urlencode(q)}", "headers": {"xi-api-key": key}, "start": [],
            "hello": "", "chunk": chunk, "commit": chunk(b"", True), "read": read}


def _openai(terms: list[str], key: str) -> dict:
    start = [{"type": "session.update", "session": {"type": "transcription", "audio": {"input": {
        "format": {"type": "audio/pcm", "rate": 24000},
        "transcription": {"model": "gpt-live-transcribe", "keywords": terms, "languages": ["en", "hi"],
                          "delay": "low"},
        "turn_detection": None}}}}]
    text: dict[str, str] = {}

    def chunk(pcm: bytes) -> list[dict]:
        return [{"type": "input_audio_buffer.append", "audio": base64.b64encode(pcm).decode()}]

    def read(m: dict, sent: bool):
        k = str(m.get("type", ""))
        if k == "session.created":
            return "hello", ""
        if k == "session.updated":
            return "ready", ""
        if k == "conversation.item.input_audio_transcription.delta":
            i = str(m.get("item_id"))
            text[i] = text.get(i, "") + str(m.get("delta", ""))
            return "partial", " ".join(text.values()).strip()
        if k == "conversation.item.input_audio_transcription.completed":
            return "final", str(m.get("transcript", "")).strip()
        if k == "error" or k.endswith(".failed"):
            e = m.get("error") or {}
            raise Failed(f"{e.get('code') or e.get('type') or k}: {e.get('message', '')}")
        return "", ""

    return {"url": OPENAI_URL, "headers": {"Authorization": f"Bearer {key}"}, "start": start, "hello": "hello",
            "chunk": chunk, "commit": [{"type": "input_audio_buffer.commit"}], "read": read}


def pcm_blocks(arm: str, a: np.ndarray) -> list[bytes]:
    if arm == "openai":
        from scipy.signal import resample_poly
        up = np.asarray(resample_poly(a, 3, 2), np.float32)
        step = BLOCK * 3 // 2
        return [scribe.pcm16(up[i:i + step]) for i in range(0, len(up), step)]
    return [scribe.pcm16(a[i:i + BLOCK]) for i in range(0, len(a), BLOCK)]


def hear(arm: str, clip: dict, terms: list[str], key: str, connect=scribe.ws_connect, timeout: float = 15.0,
         clock=time.monotonic, sleep=time.sleep, on_audio=lambda: None) -> dict:
    p = _openai(terms, key) if arm == "openai" else _eleven(arm, terms, key)
    marks: list[tuple[float, str]] = []
    st = {"sent": False, "final": None, "error": None, "commit": None}
    hello, ready, done = threading.Event(), threading.Event(), threading.Event()

    def receive(ws):
        try:
            for raw in ws:
                kind, text = p["read"](json.loads(raw), st["sent"])
                now = clock()
                if kind == "hello":
                    hello.set()
                elif kind == "ready":
                    ready.set()
                elif kind in ("partial", "final"):
                    marks.append((now, text))
                    if kind == "final":
                        st["final"] = (now, text)
                        return
            st["error"] = "connection closed before the final text"
        except Failed as e:
            st["error"] = str(e)
        except Exception as e:                      # its text could hold the address: kind only
            st["error"] = type(e).__name__
        finally:
            hello.set(), ready.set(), done.set()

    try:
        ws = connect(p["url"], p["headers"], 10.0)
    except Exception as e:
        code = getattr(getattr(e, "response", None), "status_code", "")
        raise Failed(f"could not connect ({type(e).__name__} {code})".strip()) from None
    with ws:
        threading.Thread(target=receive, args=(ws,), daemon=True).start()
        if p["hello"] and not hello.wait(10):
            raise Failed("no greeting from the server")
        for m in p["start"]:
            ws.send(json.dumps(m))
        if not ready.wait(10):
            raise Failed("the session did not start")
        if st["error"]:
            raise Failed(st["error"])
        on_audio()                                  # money may be spent from here on
        t0 = clock()
        blocks = pcm_blocks(arm, clip["audio"])
        for i, b in enumerate(blocks):
            wait = t0 + min((i + 1) * BLOCK / RATE, clip["seconds"]) - clock()
            if wait > 0:                            # a block exists only once it was spoken
                sleep(wait)
            if done.is_set():
                break
            for m in p["chunk"](b):
                ws.send(json.dumps(m))
        if not done.is_set():
            st["sent"], st["commit"] = True, clock()
            for m in p["commit"] if isinstance(p["commit"], list) else [p["commit"]]:
                ws.send(json.dumps(m))
        if not done.wait(timeout):
            raise Failed("no final text in time")
    if st["error"] or st["final"] is None:
        raise Failed(st["error"] or "no final text")
    at, text = st["final"]
    voice_end = t0 + clip["speech_end"]
    want = phrase_learn.norm_words(text)
    stable = at                                     # when the words first matched the final and stayed so
    for t, s in reversed(marks):
        if phrase_learn.norm_words(s) != want:
            break
        stable = t
    return {"text": text, "commit_ms": round((at - st["commit"]) * 1000),
            "voice_ms": round((at - voice_end) * 1000), "stable_ms": round((stable - voice_end) * 1000)}


# ---- the run -------------------------------------------------------------------------------

def score(clip: dict, text: str) -> dict:
    wrong, words = phrase_learn.word_errors(clip["text"], text)
    return {"wrong": wrong, "words": words, "exact": wrong == 0,
            "names": len(clip["names"]),
            "names_missed": len(phrase_learn.names_missed([(n, "") for n in clip["names"]], text))}


def run(clips, arms, keys, terms, max_usd=MAX_USD, hearer=hear, bill=None, say=print) -> dict:
    spent, rows, bad = 0.0, [], dict.fromkeys(arms, 0)
    stopped = ""
    for i, c in enumerate(clips):
        live = [a for a in arms if bad[a] < 3]
        need = sum(usd(a, c["seconds"]) for a in live)
        if not live or spent + need > max_usd + 1e-9:
            stopped = "money limit" if live else "every service failed three times in a row"
            break
        turn = i % len(live)
        row = {"id": c["id"], "cat": c["cat"], "said": c["text"], "seconds": round(c["seconds"], 2), "arms": {}}
        for a in live[turn:] + live[:turn]:         # no service is always first
            started = []
            try:
                r = hearer(a, c, terms, keys[a], on_audio=lambda: started.append(1))
                row["arms"][a] = {**r, **score(c, r["text"])}
                bad[a] = 0
            except Exception as e:
                msg = str(e) if isinstance(e, Failed) else type(e).__name__
                for k in keys.values():
                    msg = msg.replace(k, "***") if k else msg
                row["arms"][a] = {"error": msg[:200]}
                bad[a] += 1
            if started:
                spent += usd(a, c["seconds"])
                (bill or (lambda *x: None))(a, c["seconds"], usd(a, c["seconds"]), len(terms))
        rows.append(row)
        say(f"{i + 1}/{len(clips)}  ${spent:.3f}")
    return {"rows": rows, "usd": round(spent, 4), "stopped": stopped}


def _pct(v: list[float], q: float) -> float:
    v = sorted(v)
    return v[min(len(v) - 1, max(0, int(np.ceil(q * len(v))) - 1))]


def summary(rows: list[dict], arms) -> list[str]:
    """Only clips that every arm answered are compared; failures are counted beside them."""
    full = [r for r in rows if all("text" in r["arms"].get(a, {}) for a in arms)]
    out = [f"clips every service answered: {len(full)} of {len(rows)}"]
    sets = [("all", full), ("hinglish", [r for r in full if r["cat"] == "hinglish"]),
            ("lines with names", [r for r in full if r["arms"][arms[0]]["names"]])]
    for label, part in sets:
        if not part:
            continue
        out.append(f"\n{label} ({len(part)} clips)")
        for a in arms:
            x = [r["arms"][a] for r in part]
            words, names = sum(r["words"] for r in x), sum(r["names"] for r in x)
            line = f"  {NAMES[a]:32} words wrong {100 * sum(r['wrong'] for r in x) / max(1, words):5.1f}%  " \
                   f"exact {sum(r['exact'] for r in x)}/{len(x)}"
            if names:
                line += f"  names missed {sum(r['names_missed'] for r in x)}/{names}"
            for k, nm in (("commit_ms", "after commit"), ("voice_ms", "after voice"), ("stable_ms", "words right from")):
                v = [r[k] for r in x]
                line += f"  {nm} {statistics.median(v):.0f} / {_pct(v, .9):.0f} ms"
            out.append(line)
    for a in arms:
        errs = [r["arms"][a]["error"] for r in rows if "error" in r["arms"].get(a, {})]
        if errs:
            out.append(f"{NAMES[a]}: {len(errs)} failed; first: {errs[0]}")
    return out


def find_key(name: str) -> str:
    got = (os.environ.get(name) or "").strip()
    return got or (scribe.user_env_key(name) if sys.platform == "win32" else "")


def main(argv=None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--run", action="store_true", help="send the clips (paid)")
    ap.add_argument("--max-usd", type=float, default=MAX_USD)
    args = ap.parse_args(argv)
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    limit = min(args.max_usd, MAX_USD)
    keys = {"eleven": find_key("ELEVENLABS_API_KEY"), "openai": find_key("OPENAI_API_KEY")}
    keys["eleven_multi"] = keys["eleven"]
    for n in ("eleven", "openai"):
        print(f"{n} key set: {'yes' if keys[n] else 'NO'}")
    arms = [a for a in ARMS if keys[a]]
    found = [c for c in map(load, find_clips()) if c]
    # The plan covers all three services, so a run without one still uses the same clips.
    clips = choose(found, ARMS, limit)
    secs = sum(c["seconds"] for c in clips)
    print(f"clips with known text: {len(found)}; chosen: {len(clips)} ({secs / 60:.1f} min); "
          f"cost for {', '.join(arms) or 'nothing'}: about ${sum(usd(a, secs) for a in arms):.3f}, limit ${limit:.2f}")
    if not args.run or not arms or not clips:
        return 0
    terms = word_list(clips)

    def bill(arm, seconds, cost, n):
        spend.record("openai" if arm == "openai" else "elevenlabs",
                     "gpt-live-transcribe" if arm == "openai" else scribe.LIVE_MODEL,
                     {"seconds": round(seconds, 2), "keyterms": n}, cost, "hearing comparison")

    res = run(clips, arms, keys, terms, limit, bill=bill)
    folder = DATA_DIR / "hearing_compare"
    folder.mkdir(parents=True, exist_ok=True)
    f = folder / f"{time.strftime('%Y%m%d-%H%M%S')}.json"
    f.write_text(json.dumps({"arms": arms, "terms": len(terms), **res}, ensure_ascii=False, indent=1), encoding="utf-8")
    print("\n".join(summary(res["rows"], arms)))
    print(f"\nspent about ${res['usd']:.3f}" + (f"; stopped early: {res['stopped']}" if res["stopped"] else ""))
    print(f"saved: {f.name}")
    print("\nlines a service got wrong (read from a script, not private):")
    for r in res["rows"]:
        for a in arms:
            x = r["arms"].get(a, {})
            if x.get("wrong"):
                print(f"  [{r['cat']}] {r['said']!r}  {a}: {x['text']!r}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
