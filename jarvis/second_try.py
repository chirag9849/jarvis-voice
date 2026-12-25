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
import re
import time

from . import credit, soundalike, spend, titlemask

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
    """The same action again, whatever its capitals and spaces."""
    def norm(args: dict) -> str:
        return " ".join(json.dumps(args, sort_keys=True).lower().replace('" ', '"').replace(' "', '"').split())
    return a[0] == b[0] and norm(a[1]) == norm(b[1])


_PLACES = {"spotify": r"spotify", "netflix": r"netflix", "youtube": r"you ?tube", "prime": r"prime(?: video)?",
           "hotstar": r"hotstar", "whatsapp": r"whats ?app", "apple tv": r"apple ?tv",
           "apple music": r"apple ?music", "soundcloud": r"sound ?cloud", "vlc": r"vlc|video player"}
_TOOL_PLACE = {"spotify": "spotify", "netflix": "netflix", "youtube": "youtube", "video": "youtube",
               "appletv": "apple tv", "whatsapp": "whatsapp"}
# "I can't hear anything, play lofi" forbids nothing (review 25 Dec 2026).
_CANT_HEAR = re.compile(r"\b(?:(?:cant|cannot|can not|didnt|did not) (?:even |really )?"
                        r"(?:hear|see|find|remember|understand)|i (?:dont|do not) hear)\b")
_COMMON = {"app", "the", "sound", "audio", "speaker", "speakers", "headphones", "google", "microsoft", "window"}


def _places(text: str) -> set[str]:
    return {p for p, rx in _PLACES.items() if re.search(rf"\b(?:{rx})\b", text.lower())}


def _text(args: dict, keys=None) -> str:
    return " ".join(str(v) for k, v in (args or {}).items()
                    if (keys is None or k in keys) and isinstance(v, (str, int)) and not isinstance(v, bool))


def _where(tool: str, args: dict) -> set[str]:
    """The places an action is in."""
    return _places(_text(args, ("app", "site", "name", "goal"))) | \
        {p for t, p in _TOOL_PLACE.items() if tool.split("_")[0] == t}


def _way(tool: str, args: dict) -> set[str]:
    """The words of what an action does ("pause", "up"; "open" of open_app)."""
    return set(soundalike.words(_text(args, ("direction", "action", "state")))) | set(tool.split("_"))


def says_not_to(text: str, alt: str | None, args: dict) -> bool:
    """ "Don't ..." / "... mat karo" in either hearing, unless the word is in the name itself."""
    return any(soundalike.says_not(_CANT_HEAR.sub(" ", " ".join(soundalike.words(h))))
               for h in (text, alt or "")) and not soundalike.says_not(_text(args))


def strays(text: str, alt: str | None, first: tuple[str, dict], second: tuple[str, dict],
           others=()) -> str | None:
    """Why the second way isn't what he asked for, else None (25 Dec 2026: another app, person,
    number or direction than his words'). A name for a search may be spelled anew. others: the
    request's other steps; a place, number or direction of theirs that the first way didn't
    have is not asked of this one ("pause Netflix and play Fred again")."""
    from .selflearn import _roles, grounded
    said, (tool, args) = f"{text} {alt or ''}", second
    def theirs(of) -> set[str]:
        return {x for o in others for x in of(*o)} - of(*first)
    # A first way with no place of its own ("open Netflix and play" as a media key) is
    # about the other steps' place, also when `text` is only its own part (jarvis.split).
    named = _places(said) - theirs(_where) if _where(*first) else _places(said) | theirs(_where)
    used = _where(tool, args)
    if named and used and not named & used:
        return "another place than he named"
    # Only where he said both ways: one "up" is never the other step's alone.
    both = [p for p in soundalike._OPPOSITE if len(p & set(soundalike.words(said))) > 1]
    not_mine = {w for w in theirs(_way) if any(w in p for p in both)}
    if soundalike.differs(" ".join(w for w in soundalike.words(said)
                                   if w not in not_mine and not soundalike.says_not(w)),
                          _text(args, ("direction", "action", "state")), count=False):
        return "the opposite"
    not_mine = theirs(lambda _t, a: soundalike.numbers(_text(a)))
    nums, his = soundalike.numbers(_text(args)), soundalike.numbers(said) - not_mine
    roles = {role: {str(n) for n in ns} - not_mine for role, ns in _roles(said).items()}

    def times(n: str, t: str) -> int:
        return sum(n in soundalike.numbers(w) for w in soundalike.words(t))
    others_said = _text({k: v for k, v in args.items() if k != "count"})
    if all(times(n, h) <= times(n, others_said) + sum(n in ns for ns in roles.values())
           for n in his for h in (text, alt or "")):
        # "Blink 182": he said no count, so the usual 10 is fine (not "5 songs by Maroon 5").
        nums = soundalike.numbers(others_said)
    if his and nums - his - soundalike.numbers(_text(first[1])):
        return "another number"
    # Not the season: a show's own folder is a fair way to "Hannibal season one" (his log).
    if any(role != "season" and ns and not ns & nums for role, ns in roles.items()):
        return "it leaves out the episode or screen he named"
    if first[1].get("contact") and tool.startswith("whatsapp") and not args.get("contact"):
        return "it leaves out the person"
    for k in ("app", "name", "contact", "to", "device"):
        v = args.get(k)
        if not isinstance(v, str) or not v.strip() or v == first[1].get(k) or \
                grounded(tool, {"name": v}, [h for h in (text, alt) if h]):
            continue
        if k in ("contact", "to") or not (set(soundalike.words(v)) - _COMMON) & set(soundalike.words(said)):
            return "a name he didn't say"
    return None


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
           alt: str | None = None, others=()) -> tuple[str, dict] | None:
    """others: the request's other steps, [(name, args)]: done by themselves, never twice.
    The one different action (name, args), or None when there is nothing to try: no
    Claude, no credit, nothing different suggested, a refusal or a shutdown. The answer
    goes through the same after-checks as any command."""
    if getattr(brain, "client", None) is None or not getattr(brain, "claude_ok", False):
        return None
    if spend.paused("anthropic"):
        return None
    if says_not_to(text, alt, args):
        return None                  # he said not to: no other way to do it either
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
    if any(_same(out, x) for x in [(tool, args), *others]):
        log.info("second try: the same action again; not repeating it")
        return None
    why = strays(text, alt, (tool, args), out, others) if out[0] != "ask" else None
    if why:
        log.info("second try: %s, not done", why)
        return None
    return out
