"""An answer to Jarvis's own question, read WITH the request it answers (sprint
2026-12-03, rule 61: "follow-up questions ... almost never work").

answers.py fills only "Which show / song?" questions. In his log the other answers
Claude ignored were short replies to questions Claude itself asked:
  "Set Spotify audio to-"            / "What volume should I set Spotify to?" / "40%."
  "Switch my default emailing to..." / "Which app should be your default ..." / "Outlook."
  "Change my speakers to ... WXM4"   / "Which speaker: A, B, WH-1000XM4 ..."  / "WHXM 1004"
  "How much did it cost me ...?"     / "Do you want me to total what you spent ...?" / "Yes."
Each time he then said the whole request again, and that worked. So `merge` writes the
whole request for him, and the app decides it as a fresh request: every lane and every
check (safety rules, rule 27's evidence, hard tier) runs on the merged words, exactly as
if he had said them. Three narrow shapes only, else None and nothing changes:

  yes       a yes to "Do you want me to X? / Should I X? / Shall I X?" -> X (you -> I)
  option    the question lists choices ("Which speaker: A, B, or C?", 'I heard "A" or
            "B"') and the reply is clearly one of them -> the request with that choice
  slot      the request was cut off ("... to-", "... to...", "set X to") and the reply
            is short and not a new command -> the request finished with the reply

"yes" and "slot" are read before any lane; "option" only once Claude ignored the reply
(its picks from a list mostly worked). Off unless `[followup] enabled` (app.Jarvis._followup_on). No model, no I/O."""
from __future__ import annotations

import difflib
import re

# A reply that is a new command, not an answer: leave it to the normal lanes.
_COMMAND = re.compile(
    r"^(?:hey jarvis[, ]*)?(?:play|pause|stop|open|close|search|google|move|shift|put|"
    r"turn|set|switch|change|show|start|launch|go|type|send|make|bring|take|read|click|"
    r"press|skip|resume|mute|unmute|exit|full ?screen|remind|add|tell|what|how|why|who|"
    r"when|where|can|could|would|will|is|are|do|does|did)\b", re.I)
_YES = re.compile(r"^(?:yes|yeah|yep|yup|ya|haan|han|ha|sure|ok|okay|do it|go ahead|"
                  r"please|of course|definitely|correct|right)\b", re.I)
_NO = re.compile(r"\b(?:no|nope|not|don'?t|never|nahi|mat)\b", re.I)
_PROPOSAL = re.compile(r"^(?:do you want me to|would you like me to|want me to|should i|"
                       r"shall i|can i|may i)\s+(.+?)\s*\?", re.I)
# The request was cut off: it ends on a word that needs something after it.
_DANGLING = re.compile(r"(?:\b(?:to|on|in|at|for|into|onto|as|with|by|the|my)\s*"
                       r"(?:-|\.\.\.|…|,)?|-|\.\.\.|…)\s*$", re.I)
_SWAP = {"you": "I", "your": "my", "yours": "mine", "yourself": "myself",
         "you're": "I'm", "you've": "I've", "you'd": "I'd"}
MAX_WORDS = 6          # an option answer is short
SLOT_WORDS = 3         # a slot answer is a value: "40%", "Outlook", "the second one"
# Words the option names share ("WH-1000XM4 headphones"): matched without them too.
_GENERIC = {"headphones", "headphone", "speakers", "speaker", "input", "output", "the",
            "app", "video", "monitor", "screen", "show"}
# A sentence, not a value: someone talking (a TV line in the answer window).
_TALK = re.compile(r"\b(?:i|i'm|you|he|she|we|they|it's|that's|there's|was|were|is|are|"
                   r"said|says|think|know|what|why)\b", re.I)
OPTION_MIN = 0.5       # how alike the reply must be to the option it picks
OPTION_MARGIN = 0.12   # ... and how much more alike than the next option


def _plain(s: str | None) -> str:
    return re.sub(r"[^a-z0-9 ]+", "", (s or "").lower().replace("-", " ")).strip()


def _value(s: str | None) -> str:
    """"40%", "40 percent", "forty percent." -> the same words for comparing hearings."""
    t = _plain(re.sub(r"\bper ?cent\b|%", " ", (s or "").lower()))
    return " ".join(t.split())


def _words(s: str | None) -> list[str]:
    return _plain(s).split()


def _swap(s: str) -> str:
    return re.sub(r"\b(?:you're|you've|you'd|yourself|yours|your|you)\b",
                  lambda m: _SWAP[m.group(0).lower()], s, flags=re.I)


def _strip_answer(text: str) -> str:
    t = re.sub(r"^(?:uh|um|er|hmm|so|like|hey jarvis)[,.\s]+", "", text.strip(), flags=re.I)
    return t.strip(" .,!?;:-")


def proposal(question: str | None) -> str | None:
    """What a yes / no question offers to do: "Do you want me to total what you spent
    over the last two days? I don't ..." -> "total what I spent over the last two
    days"."""
    first = re.split(r"(?<=\?)\s", (question or "").strip(), maxsplit=1)[0]
    m = _PROPOSAL.match(first)
    if not m:
        return None
    did = m.group(1).strip()
    # "... the last two days, or just today?" is a choice, not a yes / no question.
    if re.search(r",?\s+or\s+", did):
        return None
    return _swap(did)


def says_yes(text: str | None, alt: str | None = None) -> bool:
    for t in [text] + ([alt] if alt else []):
        t = (t or "").strip()
        if not _YES.match(t) or _NO.search(t) or len(_words(t)) > 4:
            return False
    return True


def options(question: str | None) -> list[str]:
    """The choices a question lists: 'Which speaker: A, B, or C?', 'Which one: A, or
    B?', 'I heard "A" or "B"'. [] when it lists none (or one)."""
    q = (question or "").strip()
    if re.search(r"\bI heard\b|\bdid you (?:say|mean)\b", q, re.I):
        return []          # Jarvis echoing its own mishearings, not real choices
    quoted = re.findall(r"\"([^\"]{2,60})\"", q)
    if len(quoted) >= 2 and re.search(r"\bor\b", q):
        return quoted
    m = re.search(r"\b(?:which|what)\b[^:?]{0,40}:\s*(.+?)\??\s*$", q, re.I | re.S)
    if not m:
        return []
    body = re.split(r"\?\s", m.group(1))[0]
    parts = [p.strip(" .?\"'") for p in re.split(r",\s*(?:or\s+)?|\s+or\s+", body)]
    parts = [p for p in parts if p and len(p) <= 60]
    return parts if len(parts) >= 2 else []


def pick_option(text: str | None, opts: list[str]) -> str | None:
    said = _plain(_strip_answer(text or ""))
    if not said or not opts:
        return None
    nospace = said.replace(" ", "")
    scored = []
    for o in opts:
        p = _plain(o)
        core = " ".join(w for w in p.split() if w not in _GENERIC) or p
        r = max(difflib.SequenceMatcher(None, said, p).ratio(),
                difflib.SequenceMatcher(None, nospace, p.replace(" ", "")).ratio(),
                difflib.SequenceMatcher(None, nospace, core.replace(" ", "")).ratio())
        # "Blue" for "Blue Harbor": the reply is how the option starts.
        if p.startswith(said) and len(said) >= 3:
            r = max(r, 0.8)
        scored.append((r, o))
    scored.sort(reverse=True)
    best = scored[0]
    second = scored[1][0] if len(scored) > 1 else 0.0
    if best[0] >= OPTION_MIN and best[0] - second >= OPTION_MARGIN:
        return best[1]
    return None


def _cut(request: str) -> str:
    return re.sub(r"\s*(?:-|\.\.\.|…|,|\.)+\s*$", "", request.strip())


EARLY = ("yes", "slot")    # before any lane: the reply only makes sense with the request
LATE = ("option",)        # only after Claude ignored the reply (it often gets it right)


def merge(request: str | None, question: str | None, text: str | None,
          alt: str | None = None, kinds: tuple = EARLY + LATE) -> dict | None:
    """{"text": merged words, "alt": merged second hearing or None, "kind": yes | option
    | slot} or None (leave the answer to the normal path). `kinds` limits the shapes."""
    got = _merge(request, question, text, alt)
    return got if got and got["kind"] in kinds else None


def _merge(request, question, text, alt) -> dict | None:
    request = (request or "").strip()
    question = (question or "").strip()
    text = (text or "").strip()
    if not request or not question or not text:
        return None
    # yes to a proposal
    did = proposal(question)
    if did:
        if says_yes(text, alt):
            return {"text": did, "alt": None, "kind": "yes"}
        return None
    answer = _strip_answer(text)
    n = len(_words(answer))
    if n == 0 or n > MAX_WORDS or _COMMAND.match(answer) or _NO.search(answer):
        return None
    alt_answer = _strip_answer(alt) if alt else None
    opts = options(question)
    if opts:
        got = pick_option(answer, opts)
        if got is None:
            return None
        if alt_answer and pick_option(alt_answer, opts) not in (None, got):
            return None                           # the hearings pick different choices
        base = _cut(request)
        m = re.search(r"^(.*\b(?:to|on|in|into|for))\b", base, re.I)
        merged = f"{m.group(1)} {got}" if m else f"{base}: {got}"
        return {"text": merged, "alt": None, "kind": "option"}
    if not _DANGLING.search(request) or n > SLOT_WORDS or _TALK.search(answer):
        return None
    if alt_answer is not None and _value(alt_answer) != _value(answer):
        return None                               # the hearings disagree on the value
    return {"text": f"{_cut(request)} {answer}", "alt": None, "kind": "slot"}


def fill_choice(request: str | None, choice: str | None) -> str | None:
    """The request said again with the choice he picked from the question's list
    (jarvis.replypick): "connect to the wifi" + "NBX-YL" -> "connect to the wifi NBX-YL";
    a request cut off on "to / on / the..." gets the choice after it. Every word of the
    request is kept (its place, app and verb), so it is decided like a new request."""
    base = _cut(str(request or ""))
    got = str(choice or "").strip()
    if not base or not got:
        return None
    if _DANGLING.search(base) or re.search(
            r"\b(?:wi-?fi|network|headphones?|speakers?|device|output|input|profile|"
            r"screen|monitor|one)$", base, re.I):
        return f"{base} {got}"
    return f"{base}: {got}"
