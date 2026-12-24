"""A second try when an action didn't reach the goal (design note: "when I told
it to play Fred again top 10 songs ... it just searched ..., nothing came up, and then it
stopped. What it should do when it thinks that it hasn't come to the right conclusion ...
give it one more attempt with a different approach ... The second attempt can be after a
little bit of thinking. If it's thinking, it can just say 'thinking...'").

The failure signal is explicit: an action returns `tools.Failed` (a str subclass, so
anything that doesn't know it still shows it as a message). `app._second_try` then shows
"Thinking...", asks `decide` for ONE different approach, and runs it through the same
checks as any command (`brain.sanity_check` via `combine_steps`, `Tools.plan` validation,
the screen agent's safety tiers and confirmations). At most one retry per request.

Model: Claude Sonnet 5.6 with adaptive thinking at medium effort, not Haiku. A failure is
rare (a few a day at most), so the price difference is cents ($2 / $10 per million
tokens against Haiku's $0.10 / $0.50, about $0.02 a retry with the ~5k-token prompt that
isn't cached for this model), while the retry is exactly where reasoning pays: knowing
that the artist is "Fred again..", that a channel has another spelling, that a phrase
should be split. Costs go through `credit.charge(..., purpose="second try")` like every
other Claude call. If Sonnet can't be called, the brain's own model is used once.
"""
from __future__ import annotations

import json
import logging
import time

from . import credit, spend, titlemask

log = logging.getLogger("jarvis")

MODEL = "claude-sonnet-5-6"
EFFORT = "medium"
TIMEOUT_S = 25.0              # a retry may think for a while; the box says "Thinking..."
MAX_TOKENS = 3000              # thinking counts in it: room to think and still answer
THINKING = "Thinking..."

PROMPT = """The user said: "{text}"

Jarvis ran {tool} {args}, and it did not reach the goal.
What was tried and how it failed:
{tried}
What the box said: {said}

Choose ONE different approach that could work and call the tool for it (a single tool
call). It must not be the same tool with the same arguments. Ideas, only where they fit:
- A search that used the user's whole sentence as the query: search just the core name
  (the artist, the show, the channel, the song) instead.
- An artist's best-known songs ("top 10 songs"): spotify_play with kind top_songs, query
  = the artist's name only, count = how many he asked for (default 10).
- A name spelled differently on the service (Spotify's "Fred again..", "Arijit Singh").
- The same goal in the other place Jarvis can do it, only if the user did not name one.
Stay inside what the user asked: nothing deleted, bought, sent or posted, no passwords.
If nothing different is likely to work, call no tool and say in one short sentence why."""


def describe(failed) -> str:
    """The "what was tried" lines of a Failed, for the prompt."""
    lines = [f"- {titlemask.line(str(t))}" for t in getattr(failed, "tried", []) or []]
    return "\n".join(lines) or "- the action ran and reported the failure below"


def build_prompt(text: str, tool: str, args: dict, failed) -> str:
    return PROMPT.format(text=text, tool=tool, args=json.dumps(args, ensure_ascii=False),
                         tried=describe(failed), said=titlemask.line(str(failed)))


def _same(a: tuple[str, dict], b: tuple[str, dict]) -> bool:
    return a[0] == b[0] and json.dumps(a[1], sort_keys=True) == json.dumps(b[1], sort_keys=True)


def ask_claude(brain, prompt: str, model: str = MODEL) -> list[dict]:
    """Claude's tool calls for the retry prompt ([] if it called none)."""
    req = dict(model=model, max_tokens=MAX_TOKENS, system=brain.system, tools=brain.tools,
               thinking={"type": "adaptive"}, output_config={"effort": EFFORT},
               messages=[{"role": "user", "content": prompt}], timeout=TIMEOUT_S)
    t0 = time.time()
    resp = brain.client.messages.create(tool_choice={"type": "auto"}, **req)
    credit.charge(resp.usage, model=model, purpose="second try")
    stop = getattr(resp, "stop_reason", None)
    # Only a finished tool turn: a refusal or a cut-off answer can hold half a call.
    calls = [b for b in resp.content if getattr(b, "type", "") == "tool_use"] \
        if stop == "tool_use" else []
    log.info("second try (%s) %.0f ms: %s", model, (time.time() - t0) * 1000,
             [c.name for c in calls] or f"no tool ({stop})")
    return [{"tool": c.name, "args": dict(c.input or {})} for c in calls]


def decide(brain, text: str, tool: str, args: dict, failed, context: str | None = None,
           alt: str | None = None) -> tuple[str, dict] | None:
    """The one different action (name, args), or None when there is nothing to try: no
    Claude, no credit, nothing different suggested, a refusal or a shutdown. The answer
    goes through the same after-checks as any command."""
    if getattr(brain, "client", None) is None or not getattr(brain, "claude_ok", False):
        return None
    if spend.paused("anthropic"):
        return None
    prompt = build_prompt(text, tool, args, failed)
    try:
        try:
            calls = ask_claude(brain, prompt, MODEL)
        except Exception as e:
            if credit.out_of_credit(e):
                raise
            own = getattr(brain, "model", None)
            if not own or own == MODEL:
                raise
            log.warning("second try: %s failed (%s: %s); using %s once", MODEL,
                        e.__class__.__name__, str(e)[:160], own)
            calls = ask_claude(brain, prompt, own)
    except Exception as e:
        if credit.out_of_credit(e):
            credit.mark_empty()
        log.warning("second try: Claude gave no new approach (%s: %s)", e.__class__.__name__,
                    str(e)[:200])
        return None
    if not calls:
        return None
    if calls[0]["tool"] in ("jarvis_shutdown", "ignore", "answer"):
        return None                  # a retry never turns Jarvis off or just talks
    from .cloud_brain import combine_steps
    out = combine_steps(text, calls[:1], context, alt, False)
    if out[0] == "steps":
        out = (out[1]["steps"][0]["tool"], out[1]["steps"][0]["args"])
    if out[0] in ("ignore", "answer", "jarvis_shutdown"):
        return None
    if out[0] == "ask" and calls[0]["tool"] != "ask":
        return None                  # the checks' own question isn't Claude's idea
    if _same(out, (tool, args)):
        log.info("second try: the same action again; not repeating it")
        return None
    return out
