#!/usr/bin/env python3
"""Read-only hygiene report on the notes files (token diet, 2026-12-14). Changes nothing.

  python3 tools/notes_hygiene.py [--json] [--root DIR] [--today YYYY-MM-DD] [--top N]

Files: every path in .claude/notes_files.txt (globs allowed, relative to the repo) plus the CLAUDE.md of
/home/user/{jarvis,relay,sub-agents,second-brain,claude-chat-search} (--claude-md PATH adds more).
Reports, per file: size against a budget (CLAUDE.md 6 KB, rule books 60 KB live, PROGRESS 30 KB,
OPEN_ITEMS open items only 40 KB, other notes 40 KB, archives none); duplicate paragraphs across and inside
files (normalised text; near copies by 5-word shingles, Jaccard >= 0.8); entries that only record history
(dated "on X it did Y"); stale blocks (CLOSED / DONE / ANSWERED blocks, and old status sections, older than
7 days); and a proposed move list. A shrink of a notes file goes through the archive move
(tools/rulebook_archive.py family) or the owner's guard words: this tool never moves anything.
"""
import argparse
import datetime
import glob
import hashlib
import json
import os
import re
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
KB = 1024
CLAUDE_MD_REPOS = ["jarvis", "relay", "sub-agents", "second-brain", "claude-chat-search"]
STALE_DAYS = 7
MIN_WORDS = 25          # a paragraph shorter than this is never a duplicate candidate
SHINGLE = 5
NEAR = 0.8
MONTHS = {m: i for i, m in enumerate(
    ["jan", "feb", "mar", "apr", "may", "jun", "jul", "aug", "sep", "oct", "nov", "dec"], 1)}
CLOSED_WORDS = ("DONE", "CLOSED", "ANSWERED")
STATUS_WORDS = ("NOTED", "BUILDING", "BUILT", "MERGED", "ON PC", "NEEDS HIM", "PARKED", "OPEN") + CLOSED_WORDS
STATUS_RX = re.compile(r"\b(" + "|".join(re.escape(w) for w in STATUS_WORDS) + r")\b")
DATE_RX = re.compile(r"\b(20\d\d-\d\d-\d\d)\b|\b(\d{1,2}) (Jan|Feb|Mar|Apr|May|Jun|Jul|Aug|Sep|Oct|Nov|Dec)[a-z]*\b"
                     r"|\b(Jan|Feb|Mar|Apr|May|Jun|Jul|Aug|Sep|Oct|Nov|Dec)[a-z]* (\d{1,2})\b")
PAST_RX = re.compile(r"\b(built|fixed|merged|done|ran|tested|pushed|added|changed|moved|wrote|found|made|"
                     r"switched|installed|removed|renamed|replaced|started|finished|checked|created|"
                     r"deleted|published|released|measured|dropped|kept|turned|set|said|asked|"
                     r"wired|saved|raised|lowered|reverted|logged|traced|updated|tried|failed)\b", re.I)
RULE_RX = re.compile(r"\b(never|always|must|only|don't|do not|should|rule \d+)\b", re.I)


def kb(n):
    return "%.1f KB" % (n / KB)


def list_files(root, claude_md_extra=(), repos_dir=None):
    repos_dir = repos_dir or os.path.dirname(os.path.abspath(ROOT))
    """[(path, rel label)] without duplicates."""
    seen, out = set(), []

    def add(p, label):
        rp = os.path.realpath(p)
        if rp not in seen and os.path.isfile(p):
            seen.add(rp)
            out.append((p, label))

    nf = os.path.join(root, ".claude", "notes_files.txt")
    if os.path.isfile(nf):
        for line in open(nf, encoding="utf-8"):
            line = line.strip()
            if not line or line.startswith("#"):
                continue
            for p in sorted(glob.glob(os.path.join(root, line.lstrip("/")))):
                add(p, os.path.relpath(p, root))
    for name in CLAUDE_MD_REPOS:
        add(os.path.join(repos_dir, name, "CLAUDE.md"), "%s/CLAUDE.md" % name)
    for p in claude_md_extra:
        add(p, p)
    return out


def kind_of(label):
    base = os.path.basename(label)
    if base.endswith("_ARCHIVE.md"):
        return "archive"
    if base == "CLAUDE.md":
        return "claude"
    if base.endswith("RULES.md"):
        return "rules"
    if base == "PROGRESS.md":
        return "progress"
    if base == "OPEN_ITEMS.md":
        return "open_items"
    return "other"


BUDGETS = {"claude": 6 * KB, "rules": 60 * KB, "progress": 30 * KB, "open_items": 40 * KB, "other": 40 * KB,
           "archive": None}


def read(path):
    with open(path, "rb") as f:
        return f.read().decode("utf-8", "replace").replace("\r\n", "\n")


def norm(s):
    s = re.sub(r"[`*_#>\[\]()\"'|]", "", s.lower())
    s = re.sub(r"[^\w\s]", " ", s)
    return " ".join(s.split())


def entries(text):
    """Split into entries: a bullet / numbered item with its indented lines, a heading, or a paragraph.
    Returns [(start_line, end_line_exclusive, text)]."""
    lines = text.split("\n")
    out, i = [], 0
    start_rx = re.compile(r"^(- |\* |\d+\. |#{1,6} )")
    while i < len(lines):
        if not lines[i].strip():
            i += 1
            continue
        j = i + 1
        if start_rx.match(lines[i]) and not lines[i].startswith("#"):
            while j < len(lines) and lines[j].strip() and (lines[j].startswith(" ") or lines[j].startswith("\t")):
                j += 1
        elif lines[i].startswith("#"):
            pass
        else:
            while j < len(lines) and lines[j].strip() and not start_rx.match(lines[j]):
                j += 1
        out.append((i, j, "\n".join(lines[i:j])))
        i = j
    return out


def parse_date(s, default_year):
    for m in DATE_RX.finditer(s):
        try:
            if m.group(1):
                return datetime.date.fromisoformat(m.group(1))
            if m.group(2):
                return datetime.date(default_year, MONTHS[m.group(3).lower()[:3]], int(m.group(2)))
            if m.group(4):
                return datetime.date(default_year, MONTHS[m.group(4).lower()[:3]], int(m.group(5)))
        except ValueError:
            continue
    return None


def blocks(text):
    """'### ' blocks (and '## ' sections as their own blocks): [(heading, start, end, level)]."""
    lines = text.split("\n")
    heads = [(i, len(re.match(r"#+", l).group(0)), l) for i, l in enumerate(lines) if re.match(r"^#{2,3} ", l)]
    out = []
    for k, (i, lvl, l) in enumerate(heads):
        j = len(lines)
        for i2, lvl2, _ in heads[k + 1:]:
            if lvl2 <= lvl:
                j = i2
                break
        out.append((l, i, j, lvl))
    return out, lines


def item_closed(line):
    body = re.sub(r"^\s*-\s*\*\*[^*]+\*\*\s*", "", line)
    m = STATUS_RX.search(body)
    return bool(m) and m.group(1) in CLOSED_WORDS


def stale_blocks(label, kind, text, today):
    """Closed blocks (open items) and old status sections (progress) older than STALE_DAYS."""
    res = []
    if kind not in ("open_items", "progress"):
        return res
    bl, lines = blocks(text)
    for head, s, e, lvl in bl:
        body = lines[s:e]
        size = len("\n".join(body).encode()) + 1
        date = parse_date(head, today.year)
        if date is None or (today - date).days <= STALE_DAYS:
            continue
        if kind == "progress":
            if lvl == 2 and head.startswith("## Orchestrator status"):
                res.append({"file": label, "heading": head[:80], "date": date.isoformat(), "bytes": size,
                            "why": "old status section"})
        elif lvl == 3:
            items = [l for l in body if re.match(r"^\s*-\s*\*\*\d", l)]
            if items and all(item_closed(l) for l in items):
                res.append({"file": label, "heading": head[:80], "date": date.isoformat(), "bytes": size,
                            "why": "all %d items closed" % len(items)})
    return res


def open_items_closed_bytes(text):
    """Bytes of item lines of OPEN_ITEMS that are closed (in any section), for the 'open items only' budget."""
    n = 0
    for _, _, t in entries(text):
        first = t.split("\n")[0]
        if re.match(r"^- \*\*\d", first) and item_closed(first):
            n += len(t.encode()) + 1
    return n


def history_entries(label, kind, text, today):
    strict = loose = 0
    sb = lb = 0
    prompt_log = 0
    in_log = False
    lines_seen = text.split("\n")
    log_from = None
    for i, l in enumerate(lines_seen):
        if re.match(r"^## Prompt log", l):
            log_from = i
    for s, e, t in entries(text):
        if t.startswith("#"):
            continue
        size = len(t.encode()) + 1
        in_log = log_from is not None and s > log_from
        if in_log:
            prompt_log += size
            continue
        if not (DATE_RX.search(t) and PAST_RX.search(t)):
            continue
        loose += 1
        lb += size
        if not RULE_RX.search(t):
            strict += 1
            sb += size
    return {"history_only": strict, "history_only_bytes": sb, "dated_past_tense": loose,
            "dated_past_tense_bytes": lb, "prompt_log_bytes": prompt_log}


def shingles(words):
    return {hash(" ".join(words[i:i + SHINGLE])) for i in range(max(1, len(words) - SHINGLE + 1))}


def find_duplicates(files):
    """files: [(label, text)]. Returns (groups, extra_bytes). A group: exact or near copies of one paragraph."""
    uniq = {}   # normalised text -> {"words", "size", "where": [(label, line)]}
    for label, text in files:
        for s, e, t in entries(text):
            if t.startswith("#"):
                continue
            n = norm(t)
            w = n.split()
            if len(w) < MIN_WORDS:
                continue
            h = hashlib.sha1(n.encode()).hexdigest()
            u = uniq.setdefault(h, {"norm": n, "words": w, "size": len(t.encode()) + 1, "where": []})
            u["where"].append((label, s + 1))
    keys = list(uniq)
    parent = {k: k for k in keys}

    def find(x):
        while parent[x] != x:
            parent[x] = parent[parent[x]]
            x = parent[x]
        return x

    sh = {k: shingles(uniq[k]["words"]) for k in keys}
    buckets = {}
    for k in keys:
        for v in sorted(sh[k])[:4]:
            buckets.setdefault(v, []).append(k)
    seen = set()
    for b in buckets.values():
        if len(b) < 2 or len(b) > 60:
            continue
        for i in range(len(b)):
            for j in range(i + 1, len(b)):
                a, c = b[i], b[j]
                if (a, c) in seen:
                    continue
                seen.add((a, c))
                inter = len(sh[a] & sh[c])
                if inter / float(len(sh[a] | sh[c])) >= NEAR:
                    parent[find(a)] = find(c)
    groups = {}
    for k in keys:
        groups.setdefault(find(k), []).append(k)
    out, extra = [], 0
    for ks in groups.values():
        where = [w for k in ks for w in uniq[k]["where"]]
        if len(where) < 2:
            continue
        sizes = sorted((uniq[k]["size"] for k in ks for _ in uniq[k]["where"]), reverse=True)
        e = sum(sizes[1:])
        extra += e
        rep = uniq[ks[0]]
        out.append({"copies": len(where), "extra_bytes": e, "exact": len(ks) == 1,
                    "files": sorted({w[0] for w in where}), "where": ["%s:%d" % w for w in where][:8],
                    "starts": " ".join(rep["words"][:14])})
    out.sort(key=lambda g: -g["extra_bytes"])
    return out, extra


def prompt_log_old(text, today):
    """(entries, bytes) of prompt-log entries older than STALE_DAYS, never the newest (what the archive tool moves)."""
    lines = text.split("\n")
    st = [i for i, l in enumerate(lines) if re.match(r"^## Prompt log", l)]
    if not st:
        return 0, 0
    ents = []
    i = st[0] + 1
    while i < len(lines):
        m = re.match(r"^- (\d{4}-\d{2}-\d{2})\b", lines[i])
        if m:
            j = i + 1
            while j < len(lines) and (lines[j].startswith(" ") or not lines[j].strip()) and not lines[j].startswith("## "):
                j += 1
            ents.append((datetime.date.fromisoformat(m.group(1)), "\n".join(lines[i:j]).rstrip()))
            i = j
        else:
            i += 1
    old = [e for e in ents[:-1] if (today - e[0]).days > STALE_DAYS]
    return len(old), sum(len(t.encode()) + 1 for _, t in old)


def analyse(root, today, claude_md_extra=(), top=10, repos_dir=None):
    files = list_files(root, claude_md_extra, repos_dir)
    texts = [(label, read(p)) for p, label in files]
    rows, stale, proposals = [], [], []
    for (p, label), (_, text) in zip(files, texts):
        kind = kind_of(label)
        size = len(text.encode())
        budget = BUDGETS[kind]
        row = {"file": label, "kind": kind, "bytes": size, "budget": budget}
        if kind == "open_items":
            cb = open_items_closed_bytes(text)
            row["closed_item_bytes"] = cb
            row["live_bytes"] = size - cb
            live = row["live_bytes"]
        else:
            live = size
        row["over_budget_by"] = max(0, live - budget) if budget else 0
        row.update(history_entries(label, kind, text, today))
        sb = stale_blocks(label, kind, text, today)
        row["stale_blocks"] = len(sb)
        row["stale_bytes"] = sum(s["bytes"] for s in sb)
        stale += sb
        if kind == "rules":
            n, b = prompt_log_old(text, today)
            row["old_prompt_log_entries"], row["old_prompt_log_bytes"] = n, b
            if n:
                proposals.append({"file": label, "action": "run tools/rulebook_archive.py (prompt-log entries "
                                  "older than %d days go to %s)" % (STALE_DAYS, label.replace(".md", "_ARCHIVE.md")),
                                  "bytes": b, "needs": "the archive tool's own proof"})
        rows.append(row)
    dups, dup_bytes = find_duplicates(texts)
    by_file_dup = {}
    for g in dups:
        for f in g["files"]:
            by_file_dup[f] = by_file_dup.get(f, 0) + g["extra_bytes"]
    for r in rows:
        r["duplicate_bytes_involved"] = by_file_dup.get(r["file"], 0)
    for r in rows:
        if r["kind"] == "claude" and r["over_budget_by"]:
            proposals.append({"file": r["file"], "action": "shrink to an index of at most 6 KB; move area text "
                              "word for word to .claude/rules/<area>.md (paths: frontmatter), history to docs/",
                              "bytes": r["over_budget_by"], "needs": "owner's guard word for this file"})
        elif r["kind"] == "rules" and r["over_budget_by"]:
            proposals.append({"file": r["file"], "action": "split into an index of rule numbers plus full text by "
                              "topic read on demand; archive the prompt log weekly",
                              "bytes": r["over_budget_by"], "needs": "owner's guard word for this file"})
        elif r["kind"] == "progress" and r["stale_blocks"]:
            proposals.append({"file": r["file"], "action": "move %d old status sections to PROGRESS_ARCHIVE.md"
                              % r["stale_blocks"], "bytes": r["stale_bytes"], "needs": "an archive move or the "
                              "owner's guard word"})
        elif r["kind"] == "open_items" and r["stale_blocks"]:
            proposals.append({"file": r["file"], "action": "move %d closed blocks older than %d days to "
                              "OPEN_ITEMS_ARCHIVE.md" % (r["stale_blocks"], STALE_DAYS), "bytes": r["stale_bytes"],
                              "needs": "an archive move or the owner's guard word"})
        elif r["kind"] == "other" and r["over_budget_by"]:
            proposals.append({"file": r["file"], "action": "archive its oldest entries (over its 40 KB budget)",
                              "bytes": r["over_budget_by"], "needs": "an archive move or the owner's guard word"})
        if r["kind"] != "archive" and r["history_only_bytes"] and r["kind"] == "claude":
            proposals.append({"file": r["file"], "action": "move %d history-only entries to docs/ (read on demand)"
                              % r["history_only"], "bytes": r["history_only_bytes"],
                              "needs": "owner's guard word for this file"})
    if dups:
        proposals.append({"file": "(several)", "action": "keep each duplicated paragraph in one file and point "
                          "the others at it (%d groups; biggest below)" % len(dups), "bytes": dup_bytes,
                          "needs": "owner's guard words"})
    proposals.sort(key=lambda p: -p["bytes"])
    live_files = [r for r in rows if r["kind"] != "archive"]
    head = {
        "today": today.isoformat(),
        "files": len(rows),
        "total_bytes": sum(r["bytes"] for r in rows),
        "live_bytes": sum(r["bytes"] for r in live_files),
        "claude_md_bytes": sum(r["bytes"] for r in rows if r["kind"] == "claude"),
        "files_over_budget": sum(1 for r in live_files if r["over_budget_by"]),
        "duplicate_groups": len(dups),
        "duplicate_extra_bytes": dup_bytes,
        "history_only_entries": sum(r["history_only"] for r in rows),
        "history_only_bytes": sum(r["history_only_bytes"] for r in rows),
        "stale_blocks": len(stale),
        "stale_bytes": sum(s["bytes"] for s in stale),
        "proposed_moves": len(proposals),
        "proposed_bytes": sum(p["bytes"] for p in proposals),
    }
    return {"headline": head, "files": rows, "duplicates": dups[:top], "stale": stale[:top * 5],
            "proposals": proposals}


def render(rep, top=10):
    h = rep["headline"]
    o = ["Notes hygiene, %s (read only, nothing changed)" % h["today"],
         "%d files, %s live (%s CLAUDE.md), %d over budget; %d duplicate groups (%s extra), %d history-only "
         "entries (%s), %d stale blocks (%s)" % (
             h["files"], kb(h["live_bytes"]), kb(h["claude_md_bytes"]), h["files_over_budget"],
             h["duplicate_groups"], kb(h["duplicate_extra_bytes"]), h["history_only_entries"],
             kb(h["history_only_bytes"]), h["stale_blocks"], kb(h["stale_bytes"])), "",
         "%-44s %10s %9s %8s  %s" % ("file", "bytes", "budget", "over", "notes")]
    for r in sorted(rep["files"], key=lambda r: -r["bytes"]):
        bud = kb(r["budget"]) if r["budget"] else "none"
        note = []
        if r.get("closed_item_bytes"):
            note.append("closed items %s, live %s" % (kb(r["closed_item_bytes"]), kb(r["live_bytes"])))
        if r["history_only"]:
            note.append("%d history-only (%s)" % (r["history_only"], kb(r["history_only_bytes"])))
        if r["stale_blocks"]:
            note.append("%d stale blocks (%s)" % (r["stale_blocks"], kb(r["stale_bytes"])))
        if r.get("old_prompt_log_entries"):
            note.append("%d old log entries (%s)" % (r["old_prompt_log_entries"], kb(r["old_prompt_log_bytes"])))
        if r["duplicate_bytes_involved"]:
            note.append("dup %s" % kb(r["duplicate_bytes_involved"]))
        o.append("%-44s %10d %9s %8s  %s" % (r["file"][:44], r["bytes"], bud,
                                             kb(r["over_budget_by"]) if r["over_budget_by"] else "-",
                                             "; ".join(note)))
    o += ["", "Duplicates (biggest %d):" % top]
    for g in rep["duplicates"][:top]:
        o.append("  %d copies, %s extra, %s: \"%s...\" in %s" % (
            g["copies"], kb(g["extra_bytes"]), "exact" if g["exact"] else "near", g["starts"],
            ", ".join(g["files"])))
    o += ["", "Stale blocks (%d shown):" % min(len(rep["stale"]), 10)]
    for s in rep["stale"][:10]:
        o.append("  %s %s (%s, %s): %s" % (s["file"], s["date"], kb(s["bytes"]), s["why"], s["heading"]))
    o += ["", "Proposed moves, biggest first (none applied):"]
    for p in rep["proposals"]:
        o.append("  %-30s %9s  %s  [needs: %s]" % (p["file"][:30], kb(p["bytes"]), p["action"], p["needs"]))
    return "\n".join(o)


def main(argv=None, out=print):
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--json", action="store_true")
    ap.add_argument("--root", default=ROOT)
    ap.add_argument("--today", default=None)
    ap.add_argument("--top", type=int, default=10)
    ap.add_argument("--claude-md", action="append", default=[])
    ap.add_argument("--repos-dir", default=None, help="folder holding the repos (default: the parent of this repo)")
    a = ap.parse_args(argv)
    today = datetime.date.fromisoformat(a.today) if a.today else datetime.date.today()
    rep = analyse(a.root, today, a.claude_md, a.top, a.repos_dir)
    out(json.dumps(rep, indent=1) if a.json else render(rep, a.top))
    return 0


if __name__ == "__main__":
    sys.exit(main())
