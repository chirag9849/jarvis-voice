"""The HTML report: one self-contained page, wide on a desktop, stacked cards on a phone."""
from __future__ import annotations

from html import escape
from pathlib import Path

from .check import CHECK, KINDS, LEVEL, LIKELY, SURE

CSS = """
:root{--bg:#f4f5f2;--card:#fff;--ink:#1c2321;--soft:#5b6661;--line:#dde1dc;--red:#b3261e;--amber:#8a5a00;--blue:#2a5b8c;--ok:#23694a;--mark:#ffe6a3}
@media(prefers-color-scheme:dark){:root{--bg:#141816;--card:#1d2320;--ink:#e8ece9;--soft:#a0aba5;--line:#323a36;--red:#ff9a90;--amber:#f0bd62;--blue:#93c0ee;--ok:#83d0a8;--mark:#6b5310}}
*{box-sizing:border-box}body{margin:0;background:var(--bg);color:var(--ink);font:16px/1.5 "Segoe UI",system-ui,sans-serif}
main{padding:28px 40px 60px}h1{font-size:28px;line-height:1.2;margin:0 0 4px}h2{font-size:19px;margin:34px 0 4px}
p{margin:0}.soft{color:var(--soft)}.files{overflow-wrap:anywhere}
.tally{display:flex;flex-wrap:wrap;gap:8px 36px;margin:20px 0 0;padding:16px 0;border-block:1px solid var(--line)}
.tally b{font-size:26px;margin-right:8px;font-variant-numeric:tabular-nums}
.s3 b,.s3 .sure{color:var(--red)}.s2 b,.s2 .sure{color:var(--amber)}.s1 b,.s1 .sure{color:var(--blue)}.ok b{color:var(--ok)}
.head,.row{display:grid;grid-template-columns:90px minmax(0,2.2fr) minmax(0,2.6fr) minmax(0,1.5fr) minmax(0,1.1fr) 120px;gap:0 24px}
.head{color:var(--soft);font-size:14px;padding:10px 18px 6px}
.row{background:var(--card);border:1px solid var(--line);border-bottom-width:0;padding:14px 18px}
.rows .row:first-child{border-radius:8px 8px 0 0}.rows .row:last-child{border-radius:0 0 8px 8px;border-bottom-width:1px}
.rows .row:only-child{border-radius:8px}.row>div{overflow-wrap:anywhere}.row small{display:block;color:var(--soft);font-size:14px}
mark{background:var(--mark);color:inherit;padding:1px 4px;border-radius:3px;font-weight:600}.kind,.sure,.num{font-weight:600}
.num{font-variant-numeric:tabular-nums}.lab{display:none}
details{margin-top:34px}summary{cursor:pointer;font-size:19px;font-weight:600;padding:6px 0}summary:focus-visible{outline:2px solid var(--blue)}
.quiet .row,.quiet .head{grid-template-columns:90px minmax(0,1fr) minmax(0,1fr)}
ul{margin:8px 0 0;padding-left:20px}.none{margin-top:26px;padding:18px;background:var(--card);border:1px solid var(--line);border-radius:8px}
@media(max-width:900px){main{padding:20px 16px 40px}h1{font-size:23px}.head{display:none}.tally{gap:6px 22px}.tally b{font-size:21px}
.rows{margin-top:10px}.row,.quiet .row{grid-template-columns:minmax(0,1fr);gap:8px;padding:14px}.lab{display:inline;color:var(--soft);font-size:14px;margin-right:6px}.row small{display:block}}
"""
INTRO = {SURE: "The item, period and unit are clear on both sides, and the numbers differ.",
         LIKELY: "One thing had to be assumed. The reason is given with each.",
         CHECK: "Small rounding gaps and looser matches. Some of these will be fine."}


def _text(f) -> str:
    t, (a, b) = f.item.text, f.item.span
    lo, hi = max(0, a - 160), min(len(t), b + 160)
    return (("…" if lo else "") + escape(t[lo:a]) + "<mark>" + escape(t[a:b]) + "</mark>" + escape(t[b:hi])
            + ("…" if hi < len(t) else ""))


def _row(f) -> str:
    also = "".join(f"<small>{escape(x)}</small>" for x in f.also)
    source = f'<span class="num">{escape(f.expected)}</span>' + (
        f"<small>{escape(f.place)}</small><small>{escape(f.file)}</small>" if f.place else "<small>Worked out from the slide</small>")
    return (f'<div class="row s{f.level}"><div>Slide {f.item.slide}<small>{f.item.where}</small></div>'
            f'<div>{_text(f)}</div><div><span class="kind">{KINDS[f.kind]}</span><small>{escape(f.why)}</small>{also}</div>'
            f'<div><span class="lab">Compared with</span>{source}</div>'
            f'<div class="num"><span class="lab">Difference</span>{escape(f.diff)}</div>'
            f'<div class="sure"><span class="lab">How sure</span>{LEVEL[f.level]}</div></div>')


def html(deck_path, books, deck, res) -> str:
    real = [f for f in res.findings if f.kind != "nosource"]
    quiet = [f for f in res.findings if f.kind == "nosource"]
    n = {k: sum(f.level == k for f in real) for k in (SURE, LIKELY, CHECK)}
    parts = []
    for k in (SURE, LIKELY, CHECK):
        if n[k]:
            parts.append(f'<h2>{LEVEL[k]} ({n[k]})</h2><p class="soft">{INTRO[k]}</p><div class="head"><div>Where</div><div>On the slide</div>'
                         '<div>What is wrong</div><div>Compared with</div><div>Difference</div><div>How sure</div></div><div class="rows">'
                         + "".join(_row(f) for f in real if f.level == k) + "</div>")
    if not real:
        parts.append('<p class="none">Every number that could be compared agrees.</p>')
    if quiet:
        parts.append(f'<details class="quiet"><summary>No source found ({len(quiet)})</summary><p class="soft">These numbers are not in the '
                     'workbooks under a matching label. They may be right: they just cannot be checked.</p><div class="head"><div>Where</div>'
                     '<div>On the slide</div><div>Note</div></div><div class="rows">' + "".join(
                         f'<div class="row"><div>Slide {f.item.slide}<small>{f.item.where}</small></div><div>{_text(f)}</div>'
                         f'<div class="soft">{escape(f.why)}' + "".join(f"<small>{escape(x)}</small>" for x in f.also) + "</div></div>"
                         for f in quiet) + "</div></details>")
    if res.warnings:
        parts.append("<h2>Not checked</h2><ul>" + "".join(f"<li>{escape(w)}</li>" for w in res.warnings) + "</ul>")
    name = escape(Path(deck_path).name)
    return (f'<!DOCTYPE html><html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">'
            f'<meta http-equiv="Content-Security-Policy" content="default-src \'none\'; style-src \'unsafe-inline\'">'
            f'<title>Deck Proof: {name}</title><style>{CSS}</style></head><body><main><h1>{name}</h1>'
            f'<p class="soft files">Checked against {escape(", ".join(Path(b).name for b in books))}. {res.total} figures on {deck.slides} slides.</p>'
            f'<div class="tally"><span class="s3"><b>{n[SURE]}</b>sure</span><span class="s2"><b>{n[LIKELY]}</b>likely</span>'
            f'<span class="s1"><b>{n[CHECK]}</b>worth a look</span><span class="ok"><b>{res.matched}</b>agree</span>'
            f'<span><b>{len(quiet)}</b>no source</span></div>{"".join(parts)}</main></body></html>')
