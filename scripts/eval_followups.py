"""python scripts/eval_followups.py [--log data/command_log.jsonl] [--confirmed
data/confirmed.jsonl] [--since 2026-11-25] [--json out.json] [--show CLASS]

How follow-ups and requests with several parts fare in his own command history (sprint
2026-12-03, rules 60 and 61: "follow-up questions ... almost never work", "it almost
always doesn't do the second part").

Every command in the log is put in ONE class:
  answer      an answer to a question Jarvis asked (the row's `answering`, or a reply
              that came right after a question but was not taken as its answer)
  followup    leans on the command before it ("pause it", "the next one", "bring them
              back", "shift that to ...", "no, the other one", "same on Spotify")
  multi       a request with two or more parts ("open X and play Y")
  retry       says the command just before again (it failed, was misheard or undone)
  standalone  everything else
and gets a result: ok, fail (with a reason), ignored (talk, a false wake: only counted
for standalone), or asked (a question back: the answer row decides).

A command FAILED when its outcome says so (failed, "couldn't", "didn't start", "not
confirmed", "gave up asking", stopped by "terminate"), when confirmed.jsonl marks it
wrong (undone), when it was ignored though it belongs to a class that is never talk
(answer, followup, multi, retry), or when he said it again within RETRY_S (a retry).

Reasons for a failure, first that fits:
  stopped      he said "terminate" or a second "Hey Jarvis"
  misheard     the two hearings disagree (content words), or the retry changed words
  pending_lost the reply came after a question but no question was waiting (expired,
               cleared, or a second wake replaced it)
  answer_unused the answer reached Claude with the question but was ignored
  asked_again  the answer led to another question / "gave up asking"
  not_request  a follow-up / part ignored as not a request
  wrong_target a follow-up decided on another app / thing than the command before
  part_dropped several parts heard, one action decided
  step_failed  several steps decided, one failed
  refused      Jarvis said it can't / won't
  not_done     the action ran and said it didn't work
  undone       confirmed.jsonl marks it wrong
  retried      ok by its outcome, but he said it again at once
Heuristics, not truth: `--show CLASS` prints the rows of a class with their reason
(on HIS screen only; never paste them anywhere).

The same functions are used by tests/test_eval_followups.py (made-up rows) and by
scripts/replay_followups.py (the before / after replay)."""
from __future__ import annotations

import argparse
import collections
import datetime as _dt
import json
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

RETRY_S = 60.0        # the same words again this soon: a retry
FOLLOW_S = 120.0      # a follow-up leans on a command at most this old
NEAR_S = 30.0         # "this tab / this one" counts as a follow-up only this soon
ANSWER_GAP_S = 60.0   # a reply this soon after a question is an answer

CLASSES = ("answer", "followup", "multi", "retry", "standalone")

_STOP = {"the", "a", "an", "my", "to", "on", "in", "of", "for", "and", "is", "it", "this",
         "that", "please", "uh", "um", "me", "i", "hey", "jarvis", "can", "you", "now",
         "with", "at", "from", "be", "so", "just", "okay", "ok"}


def words(text: str | None) -> list[str]:
    return re.findall(r"[a-z0-9']+", (text or "").lower().replace("’", "'"))


def content(text: str | None) -> set[str]:
    return {w for w in words(text) if w not in _STOP}


def alike(a: str | None, b: str | None) -> float:
    """Jaccard of content words (1.0 = the same words)."""
    x, y = content(a), content(b)
    if not x and not y:
        return 1.0 if words(a) == words(b) else 0.0
    if not x or not y:
        return 0.0
    return len(x & y) / len(x | y)


def when(row: dict) -> _dt.datetime | None:
    try:
        return _dt.datetime.strptime(row.get("t", ""), "%Y-%m-%d %H:%M:%S")
    except Exception:
        return None


def synthetic(row: dict) -> bool:
    """Rows that are events, not something he said ("(Hey Jarvis while ...)", "(no
    answer)")."""
    h = (row.get("heard") or "").strip()
    return not h or h.startswith("(")


# ---- what the words look like -------------------------------------------------------

# Leans on what came before. Strong: a pronoun as the thing acted on, "again", "back",
# "the other one", a correction, "same", "louder"; an ordinal with no list named.
_FOLLOW_STRONG = re.compile(
    r"\b(?:play|pause|stop|move|shift|bring|put|send|close|open|make|turn|set|do|change|"
    r"switch|take|full ?screen|resume|start|restart|skip|show|hide|mute|unmute|maximi[sz]e|"
    r"minimi[sz]e|like|save|undo|repeat|replay|read|click|select|pick|use)\s+(?:it|that|"
    r"them|those|these|her|him)\b"
    r"|\b(?:again|instead|as well|same (?:one|thing|on|in|for)|the same|"
    r"the other one|another one|other (?:one|screen|monitor|tab|video|song)|next one|"
    r"previous one|last one|this one|that one|(?:first|second|third|fourth|fifth|1st|2nd|"
    r"3rd|4th|5th|last) (?:one|link|result|thread|video|song|episode|item|tab)\b(?! (?:on|of|in|from) "
    r"(?:my|the) (?:liked|youtube|spotify|netflix|playlist|downloads|files)))"
    r"|\b(?:louder|quieter|softer|a bit (?:more|less|louder|quieter)|more volume|less volume|"
    r"turn it (?:up|down)|bring (?:it|them|that) back|change it back|put it back|go back)\b"
    r"|^(?:no|nope|not that|wrong|i meant|i mean|nahi)\b"
    r"|^(?:to|on|in|at|from|with)\s+(?:the\s+)?(?:season|episode|monitor|screen|spotify|"
    r"netflix|youtube|brave|third|second|first|\d)")
# Weak: points at what is on screen now ("this tab", "this page"), only right after.
_FOLLOW_WEAK = re.compile(r"\b(?:this|that|these)\s+(?:tab|page|list|video|song|window|"
                          r"chat|link|thread|search|result|one|screen)\b|\bon this\b|"
                          r"\bin this\b")

_JOINED = re.compile(
    r"\b(?:and then|and also|and after that|then|after that|aur phir|uske baad)\b|"
    r"\band\s+(?:play|open|search|move|shift|put|full ?screen|pause|set|switch|close|"
    r"go|start|send|type|turn|show|make|bring|exit|change|search|launch|select|save|"
    r"click|press|draft|ask|text)\b|[.!?]\s+(?:play|open|search|move|shift|pause|set|"
    r"switch|close|start|type|turn|full ?screen|exit|search)\b", re.I)

_FAIL_OUT = re.compile(
    r"^(?:failed|not confirmed|gave up|stopped|no model)|couldn't|could not|didn'?t (?:start|"
    r"pause|play|work|find)|isn'?t playing|isn'?t on\b|i stopped|^done: stopped|"
    r"press play there|not found|asking who's watching|can'?t find|nothing to pause|"
    r"i won'?t|wasn'?t (?:there|open)")
_REFUSED = re.compile(r"\b(?:i can'?t|i cannot|i'm not allowed|i won'?t|not allowed|"
                      r"isn't something i can|i'm unable|i don't have)\b")


def _parts(text: str) -> int:
    try:
        from jarvis import split
        got = split.find(text)
        if got and len(got) >= 2:
            return len(got)
    except Exception:
        pass
    return 2 if _JOINED.search(text or "") and len(words(text)) >= 5 else 1


def is_followup(text: str, gap: float) -> str | None:
    if gap > FOLLOW_S:
        return None
    low = " ".join(words(text))
    if _FOLLOW_STRONG.search(low):
        return "strong"
    if gap <= NEAR_S and _FOLLOW_WEAK.search(low):
        return "weak"
    return None


def outcome(row: dict) -> str:
    return str(row.get("outcome") or "")


def tool_family(tool: str | None, args: dict | None) -> str:
    """The thing a decision acts on, roughly: the app it names, else the tool."""
    args = args or {}
    if tool == "steps":
        steps = args.get("steps") or []
        return tool_family(steps[-1].get("tool"), steps[-1].get("args")) if steps else "steps"
    app = str(args.get("app") or args.get("site") or args.get("name") or "").lower()
    if tool in ("spotify_play", "spotify_resume", "pick_song", "playlist_song"):
        return "spotify"
    if tool in ("netflix_open",):
        return "netflix"
    if tool in ("youtube_play", "youtube_search", "youtube_open", "video", "pick_video"):
        return "youtube"
    if app:
        return app.split()[0]
    return str(tool or "")


# ---- the classifier ------------------------------------------------------------------

def load(path: Path) -> list[dict]:
    rows = []
    with open(path, encoding="utf-8") as f:
        for line in f:
            line = line.strip()
            if line:
                try:
                    rows.append(json.loads(line))
                except ValueError:
                    pass
    return rows


def undone_times(confirmed_rows: list[dict]) -> set[str]:
    return {str(r.get("t") or r.get("id")) for r in confirmed_rows if r.get("label") == "wrong"}


def classify(rows: list[dict], undone: set[str] | None = None) -> list[dict]:
    """One record per spoken command: {i, t, gap, cls, sub, result, reason, prev}."""
    undone = undone or set()
    real = [(i, r) for i, r in enumerate(rows) if not synthetic(r)]
    out: list[dict] = []
    for k, (i, r) in enumerate(real):
        t = when(r)
        prev_i, prev = real[k - 1] if k else (None, None)
        nxt = real[k + 1][1] if k + 1 < len(real) else None
        gap = (t - when(prev)).total_seconds() if prev is not None and t and when(prev) \
            else 1e9
        ngap = (when(nxt) - t).total_seconds() if nxt is not None and t and when(nxt) \
            else 1e9
        text = r.get("heard") or ""
        rec = {"i": i, "t": r.get("t"), "gap": gap, "prev": prev_i, "sub": "", "reason": ""}
        out_s = outcome(r)
        prev_asked = prev is not None and outcome(prev).startswith(("asked:", "asked to confirm"))
        if r.get("answering"):
            rec["cls"] = "answer"
            rec["sub"] = "confirm" if "allowed, allowed" in str(r["answering"]).lower() \
                else "question"
        elif prev_asked and gap <= ANSWER_GAP_S and _parts(text) < 2 and \
                alike(text, prev.get("heard")) < 0.5:
            rec["cls"], rec["sub"] = "answer", "lost"
        elif prev is not None and gap <= RETRY_S and alike(text, prev.get("heard")) >= 0.5 \
                and not prev_asked:
            rec["cls"] = "retry"
        elif _parts(text) >= 2:
            rec["cls"] = "multi"
        else:
            f = is_followup(text, gap)
            rec["cls"], rec["sub"] = ("followup", f) if f else ("standalone", "")
        # result
        retried = nxt is not None and ngap <= RETRY_S and not nxt.get("answering") and \
            alike(nxt.get("heard"), text) >= 0.5
        low = out_s.lower()
        if out_s.startswith("asked:") or out_s.startswith("asked to confirm"):
            res = "asked"
        elif out_s.startswith("ignored") or out_s == "":
            res = "ignored"
        elif _FAIL_OUT.search(low) or (out_s.startswith("answered") and _REFUSED.search(low)):
            res = "fail"
        elif str(r.get("t")) in undone:
            res = "fail"
            rec["reason"] = "undone"
        elif retried:
            res = "fail"
            rec["reason"] = "retried"
        else:
            res = "ok"
        if res == "ignored" and rec["cls"] != "standalone":
            res = "fail"
        if res == "asked" and rec["cls"] == "answer":
            res = "fail"                      # a question answered by another question
        rec["result"] = res
        if res == "fail" and not rec["reason"]:
            rec["reason"] = _reason(r, prev, rec, low)
        rec["tool"] = r.get("tool")
        rec["source"] = r.get("source")
        out.append(rec)
    return out


def _reason(r: dict, prev: dict | None, rec: dict, low: str) -> str:
    cls = rec["cls"]
    if low.startswith("stopped") or r.get("replaced"):
        return "stopped"
    h2 = r.get("heard_2")
    if h2 and alike(r.get("heard"), h2) < 0.34 and len(content(r.get("heard"))) >= 1:
        return "misheard"
    if cls == "answer":
        if rec["sub"] == "lost":
            return "pending_lost"
        if low.startswith("not confirmed"):
            return "not_confirmed"
        if low.startswith("ignored"):
            return "answer_unused"
        if low.startswith(("asked", "gave up")):
            return "asked_again"
    if low.startswith(("answered",)) and _REFUSED.search(low):
        return "refused"
    if cls == "multi":
        if r.get("tool") != "steps" and not r.get("split"):
            return "part_dropped"
        return "step_failed"
    if low.startswith("ignored"):
        return "not_request"
    if cls == "followup" and prev is not None and r.get("tool") and prev.get("tool") and \
            tool_family(r.get("tool"), r.get("args")) != tool_family(prev.get("tool"),
                                                                      prev.get("args")):
        return "wrong_target"
    if low.startswith("failed") or _FAIL_OUT.search(low):
        return "not_done"
    return "other"


def table(recs: list[dict]) -> str:
    lines = []
    head = f"{'class':<11}{'n':>5}{'ok':>5}{'fail':>6}{'asked':>6}{'ign.':>6}{'ok %':>7}  " \
           "failure reasons"
    lines.append(head)
    for cls in CLASSES:
        rs = [r for r in recs if r["cls"] == cls]
        c = collections.Counter(r["result"] for r in rs)
        reasons = collections.Counter(r["reason"] for r in rs if r["result"] == "fail")
        judged = c["ok"] + c["fail"]
        pct = f"{100 * c['ok'] / judged:.0f}%" if judged else "-"
        rtxt = ", ".join(f"{k} {v}" for k, v in reasons.most_common())
        lines.append(f"{cls:<11}{len(rs):>5}{c['ok']:>5}{c['fail']:>6}{c['asked']:>6}"
                     f"{c['ignored']:>6}{pct:>7}  {rtxt}")
    subs = collections.Counter((r["cls"], r["sub"]) for r in recs if r["sub"])
    lines.append("sub-kinds: " + ", ".join(f"{a}/{b} {n}" for (a, b), n in sorted(subs.items())))
    return "\n".join(lines)


def main(argv=None) -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--log", default=str(ROOT / "data" / "command_log.jsonl"))
    ap.add_argument("--confirmed", default=str(ROOT / "data" / "confirmed.jsonl"))
    ap.add_argument("--since", default="")
    ap.add_argument("--json", default="")
    ap.add_argument("--show", default="")
    a = ap.parse_args(argv)
    rows = load(Path(a.log))
    conf = load(Path(a.confirmed)) if Path(a.confirmed).exists() else []
    recs = classify(rows, undone_times(conf))
    if a.since:
        recs = [r for r in recs if str(r["t"]) >= a.since]
    print(f"{len(recs)} commands" + (f" since {a.since}" if a.since else ""))
    print(table(recs))
    if a.json:
        Path(a.json).write_text(json.dumps(recs), encoding="utf-8")
    if a.show:
        for r in recs:
            if r["cls"] == a.show:
                row = rows[r["i"]]
                print(f"{r['i']:4d} +{min(r['gap'], 999):>4.0f} {r['result']:<5}{r['reason']:<14}"
                      f"{row.get('heard', '')[:70]!r} -> {row.get('tool')} "
                      f"{json.dumps(row.get('args'))[:60]} | {outcome(row)[:50]}")


if __name__ == "__main__":
    main()
