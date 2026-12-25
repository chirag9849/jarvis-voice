"""Hard-coded commands: matched by pattern, no AI involved, effectively instant.

Anything that doesn't match here goes to the local model, which picks from the
same tool list in tools.py.
"""
from __future__ import annotations

import functools
import re
from typing import Callable

Match = tuple[str, dict]

# "Hey Jarvis" is sometimes heard as "A Jarvis" or "He Jarvis"; those short words
# are only stripped when "jarvis" follows them.
_LEAD = re.compile(r"^(?:(?:(?:hey|hi|ok|okay|a|hay|he|hei)\s+)?jarvis\b\s*|(?:hey|hi|ok|okay)\s+)?"
                   r"(?:please\s+|can you\s+|could you\s+)*")
_TAIL = re.compile(r"\s+(?:please|now|for me)$")
_SAYS_JARVIS = r"(?:\s+jarvis)?"


# One command asks this ~130 times for its two hearings (25 Dec 2026: 1.5 ms of the decision).
@functools.lru_cache(1024)
def normalize(text: str) -> str:
    t = text.replace("﻿", "").lower().strip()
    t = re.sub(r"[“”\"!?,.;:]+", " ", t)
    t = re.sub(r"\s+", " ", t).strip()
    t = _LEAD.sub("", t)
    for _ in range(2):
        t = _TAIL.sub("", t)
    return t.strip()


_ITEM = r"(?:\s+(?:the\s+)?(?:song|track|video|one|music))?"

# The Claude credit phrases (see RULES). Whisper writes Claude as "cloud" or "claud".
_CLAUDE = r"(?:claude|cloud|claud|clawed|anthropic)(?: api| ai)?"
# "87", "$87 50" (87.50 after normalize), "63 dollars 40 cents", "42 point 5".
_AMOUNT = (r"\$?\d{1,4}(?:(?: point| dot)? \d{1,2})?(?: dollars?| usd| bucks)?"
           r"(?:(?: and)? \d{1,2} cents?)?")
_AMOUNT_RX = re.compile(r"\$?(\d{1,4})(?:(?: point| dot)? (\d{1,2})(?!\d))?"
                        r"(?: dollars?| usd| bucks)?(?:(?: and)? (\d{1,2}) cents?)?")
_TOPPED = (r"(?:i |i've |i have |we )?(?:just )?(?:topped up|top up|recharged|refilled|"
           r"reloaded|filled up|loaded|funded|added (?:money|credit|credits|funds) (?:to|in|on))")
_HI_TAIL = r"(?:hai|he|bacha|bachi|bache|hain|baki|baaki|left|reh|rah|gaya|gayi|abhi|hua|hui)"


def _usd(text: str) -> str:
    """The amount said, as dollars and cents: "63 dollars 40 cents" -> "63.40"."""
    m = _AMOUNT_RX.search(text)
    whole, frac, cents = m.groups()
    c = int(frac) * (10 if len(frac) == 1 else 1) if frac else int(cents) if cents else 0
    return f"{int(whole)}.{min(c, 99):02d}"


# Paid APIs by name (2026-11-18, jarvis.spend). Whisper writes ElevenLabs as "eleven
# labs" or "11 labs"; Scribe is its speech model.
_ELEVEN = r"(?:eleven ?labs?|11 ?labs?|elevenlab|scribe)"
_OPENAI = r"(?:open ?ai|openai)"
_API = rf"(?:the )?(?:{_CLAUDE}|{_ELEVEN}|{_OPENAI})(?: api| apis| credit| credits| account)?"
_ALL_APIS = r"(?:all|both|all the|all of the|the|my|every) (?:apis|paid apis|cloud apis|services)"
# The names without the everyday words Whisper also writes for them ("cloud", "scribe"):
# "the cloud is back" or "use the cloud again" from a TV must not resume Claude (review
# 2026-11-18, rule 27). With "resume" in front, "cloud" still counts.
_API_FIRM = (r"(?:the )?(?:claude|anthropic|eleven ?labs?|11 ?labs?|elevenlab|open ?ai|"
             r"openai)(?: api| apis| credit| credits| account)?")

# "Resume Claude" (he topped up): the paused API is used again. Amounts ("I topped up
# Claude with 20 dollars") go to the credit rules above, which also turn Claude back on.
# Not "switch to / go back to / open / turn on Claude": those can mean the Claude app.
_RESUME = (rf"(?:(?:please )?(?:resume|unpause|un pause|re-?enable|reenable|reactivate)"
           rf"(?: using)? (?P<a1>{_API}|{_ALL_APIS})(?: again| now| back)?"
           rf"|(?:continue|carry on|go on|keep going) (?:with|using|on) (?P<a2>{_API_FIRM})"
           rf"(?: again| now)?"
           rf"|(?:turn|switch|put|bring) (?P<a3>{_API_FIRM}|{_ALL_APIS}) back(?: on)?"
           rf"(?: again| now)?"
           rf"|(?:turn|switch) back on (?P<a4>{_API_FIRM})"
           rf"|(?:start )?us(?:e|ing) (?P<a5>{_API_FIRM}) again"
           rf"|(?P<a6>{_API_FIRM}) (?:is|has been|got|was|'s|s|has got) (?:topped up|"
           rf"recharged|refilled|reloaded|filled up|funded|paid|paid for|back|back on)"
           rf"(?: now| again)?"
           rf"|{_TOPPED}(?: my| the)? (?P<a7>{_API_FIRM})(?: again| now)?"
           # Hinglish: "Claude wapas chalu karo", "ElevenLabs phir se on kar do".
           rf"|(?P<a8>{_API_FIRM}) (?:ko )?(?:wapas |vapas |phir se |fir se |dobara )?(?:chalu|"
           rf"shuru|on|start|resume) (?:karo|kar do|kardo|kr do|karde|kar de)(?: na)?)")


def _which_api(text: str) -> str:
    if re.search(_ALL_APIS, text):
        return "all"
    if re.search(rf"\b{_ELEVEN}", text):
        return "elevenlabs"
    if re.search(rf"\b{_OPENAI}\b", text):
        return "openai"
    return "anthropic"


# The tracker: "how much have we spent (in the last 3 days / on the last 50 commands /
# on Claude this week)", "spending today", "kitna kharcha hua". Every phrase is about
# spending with nothing else named, or names one of the APIs: "how much did I spend on
# Amazon" doesn't match (the model gets it).
_UNITS = r"(?:one|two|three|four|five|six|seven|eight|nine)"
_TEENS = (r"(?:ten|eleven|twelve|thirteen|fourteen|fifteen|sixteen|seventeen|eighteen|"
          r"nineteen)")
_TENS = r"(?:twenty|thirty|forty|fifty|sixty|seventy|eighty|ninety)"
_WORDNUM = (rf"(?:(?:a |one |two |three |four |five )?hundred(?: and)?(?: {_TENS}(?:[ -]"
            rf"{_UNITS})?| {_TEENS}| {_UNITS})?|{_TENS}(?:[ -]{_UNITS})?|{_TEENS}|{_UNITS})")
_N = rf"(?:\d{{1,4}}|{_WORDNUM}|a couple of|couple of|a few|few)"
_SPAN = r"(?:days?|din|hours?|hrs?|weeks?|months?|commands?|requests?|calls?|queries)"
_SPEND_PIECE = (rf"(?:(?:(?:in|over|for|during|from|of|across|on|within) )?(?:(?:the|my) )?"
               rf"(?:last|past|previous|pichhle|pichle)(?: {_N})? {_SPAN}(?: mein| me)?"
               rf"|(?:for |in |during )?(?:today|yesterday|this week|this month|so far|"
               rf"till now|until now|up to now|to date|in total|total|overall|altogether|"
               rf"all time|in all|ever|aaj|kal|is hafte|is mahine|ab tak|abhi tak|"
               # 2026-11-24 23:00 "How much have we spent till date?" went to a web
               # search: every everyday "so far" wording.
               rf"till date|until date|to this date|till this date|till today|until today|"
               rf"up till now|up until now|uptil now|upto now|up to today|as of now|as of "
               rf"today|yet|this year|in all time|lifetime|since (?:the )?(?:start|"
               rf"beginning)|since we started|since day one|since you started|"
               # normalize() drops a last "now": "up till now" -> "up till"
               rf"up till|up until|uptil|upto|as of|till|until)"
               rf"|(?:on|for|with|by|from|of|in|through)(?: the| my)? (?:{_API}|apis?|"
               rf"paid apis?|jarvis|you)"
               rf"|(?:on|for|per|by)(?: each| every)? (?:api|apis|service)"
               rf"|{_API} (?:pe|par|mein|me|ka|ki|ke)"
               rf"|(?:in )?(?:dollars|rupees|rs|inr)"
               rf"|(?:us|me))")
_SPEND_TAIL = rf"(?: {_SPEND_PIECE})*"
_SPEND_WORD = r"(?:spent|spend|spending|used|burned|burnt|paid|blown|cost)"
# A bare "spending", "the costs", "expenses" or "how much used" (a TV line after a false
# wake) is not the tracker (review 2026-11-18, rule 27): the noun needs "my" / "our" /
# Jarvis / an API, a "report"-like word or a time span; "how much" needs who spent.
_SPEND_NOUN = r"(?:spending|spend|spends|costs|expenses)"
_SPEND_KIND = r"(?: report| summary| breakdown| tracker| list)"
_TRACK = (rf"(?:(?:tell me|show me|let me know|check|track|tell me again) )?(?:"
          rf"how much(?: money(?: have| did| has| do| does| is| are)?(?: we| i| you| jarvis"
          rf"| {_API})?|(?: have| did| has| do| does| is| are)?(?: we| i| you| jarvis"
          rf"| {_API}))(?: have| has| had)?(?: been)? {_SPEND_WORD}(?:ing)?"
          rf"|(?:show|tell|give|get)(?: me)?(?: my| the| our)? (?:api |paid api |jarvis )?"
          rf"(?:spending|spend|spends|costs|expenses|usage costs?)(?: report| so far| summary"
          rf"| breakdown| list| tracker)?"
          rf"|(?:my |our |the |api |jarvis |jarvis's |jarvis' )?(?:api |total |overall )?"
          rf"{_SPEND_NOUN}{_SPEND_KIND}"
          rf"|(?:my |our |the |api |jarvis |jarvis's |jarvis' )?(?:api |total |overall )?"
          rf"{_SPEND_NOUN}(?= {_SPEND_PIECE})"
          rf"|(?:my |our |api |jarvis |jarvis's |jarvis' )(?:api |total |overall )?"
          rf"{_SPEND_NOUN}"
          rf"|what(?:'s| is| has| have| did| does)?(?: the)? (?:jarvis|{_API}|apis|the apis|"
          rf"my apis|the paid apis)(?: been)? cost(?:ing|s)?"
          rf"|how much (?:on|for) {_API}"
          rf"|what(?:'s| is| have| did| has)? (?:we|i)(?: have)? (?:spent|spend)"
          rf"|(?:{_API} (?:pe|par|ka|ki|ke|mein|me|main) )?(?:(?:aaj|kal|is hafte|is mahine|"
          rf"ab tak|abhi tak|pichhle {_N} din(?: mein| me)?|pichle {_N} din(?: mein| me)?) )*"
          rf"(?:kitna|kitne|kitni) (?:kharcha|kharch|kharche|paisa|paise|rupaye|rupees)"
          rf"(?: (?:hua|hui|hue|huye|lage|laga|lagi|gaya|gaye|ho gaya|ho gaye|hai|he|hain|abhi"
          rf"|ab tak|tak|kiya|kiye))*"
          rf"){_SPEND_TAIL}")


# "How much is local now" (design note, the confirm-and-train-local loop):
# how much Jarvis decides on this PC without Claude (jarvis.learnlocal.progress_text).
# Every phrase names local / locally / offline / the local model, or "without Claude":
# "how much is a local train ticket" or "the local time" doesn't match.
_LOCAL = r"(?:local|locally|offline|on (?:the|this|my) pc)"
_LOCAL_TAIL = r"(?: model| brain| side| models)?"
_LOCAL_PROGRESS = (
    rf"(?:(?:tell me|show me|check|let me know) )?how much(?: of (?:it|this|that|jarvis|you|"
    rf"the commands?|my commands?|the work|the decisions?))?(?: is| are| has| does| do| runs?|"
    rf"gets?| got| can)?(?: been| be)?(?: running| run| decided| done| handled| moved| "
    rf"shifted| going| answered| working| happening)?(?: to| on| by| in)?(?: the)? "
    rf"{_LOCAL}{_LOCAL_TAIL}(?: (?:so far|already|yet))?"
    rf"|how much (?:is|are|runs?|gets? done|is done|is decided|is handled|works?|can (?:you|"
    rf"jarvis) do) without (?:claude|cloud|the cloud|claude api|the internet)"
    rf"|(?:show |tell |give |check )?(?:me )?(?:the |my )?(?:local|offline)(?: model| brain| "
    rf"learning)? (?:progress|status|report|stats|statistics)"
    rf"|how (?:local|offline) (?:are we|is it|is jarvis|are you)"
    rf"|how(?:'s|’s| is| s) the local (?:model|brain|learning) (?:doing|going|coming along)"
    rf"|(?:kitna|kitni|kitne) (?:kaam )?(?:local|offline)(?: model)?(?: pe| par| mein| me)?"
    rf"(?: (?:hai|he|hua|ho gaya|chal raha hai|chalta hai|hota hai))*")

# The Guardian (sub-agent 01, design note: link the sub-agents to Jarvis): "what's
# next", "what's on my plate today", "what did the Guardian do today" -> its answer in
# the box (jarvis.guardian, read-only). Only questions about his own list: "what's next
# on Netflix", "the next episode", "my Spotify list" stay with the model.
_WHATS = r"(?:what's|what’s|whats|what is|what are|what're)"
_GUARDIAN_WHO = r"(?:the |my )?guardian(?:'s|’s|s)?"
_GUARDIAN = (
    rf"{_WHATS}(?: up)? next(?: for me| for today| today| on my (?:list|plate|agenda|"
    rf"schedule|to-?do list))?"
    rf"|{_WHATS} (?:my|the) next (?:task|block|thing|job|item|focus block|to-?do)"
    rf"(?: for today| today| on my list)?"
    rf"|what (?:should|do) i (?:do|work on|pick up|start)(?: next| now)?(?: today)?"
    rf"|(?:ab|abhi|aage) kya (?:karna hai|karu|karun)"
    rf"|{_WHATS} on my (?:plate|agenda|to-?do list|task list|list)(?: today| for today| "
    rf"right now| this (?:morning|afternoon|evening|week))?"
    rf"|{_WHATS} my (?:plan|agenda|to-?dos|tasks)(?: for today| today)?"
    rf"|{_WHATS} (?:due|pending|overdue)(?: today| for today| for me| this week)?"
    rf"|what do i have (?:to do |on |going on |due |planned )?(?:today|for today|this "
    rf"(?:morning|afternoon|evening))"
    rf"|(?:what|how many) tasks? (?:do i have|are (?:left|pending|due|overdue|open))"
    rf"(?: today| for today)?"
    rf"|aaj (?:kya kya|kya) karna hai|aaj ka plan(?: kya hai| batao)?"
    rf"|(?:what|what all) (?:did|has|have) {_GUARDIAN_WHO} (?:do|done|handle|handled|"
    rf"been doing|been up to|sent|send)(?: today| so far| so far today)?"
    rf"|{_WHATS} {_GUARDIAN_WHO} (?:done|doing|been doing|been up to|up to)(?: today| so far)?"
    rf"|(?:(?:show|tell|give)(?: me)? )?{_GUARDIAN_WHO} (?:log|activity|report|status|"
    rf"summary|update)(?: for today| today)?"
    rf"|how(?:'s|’s|s| is) {_GUARDIAN_WHO}(?: doing)?(?: today)?"
    rf"|(?:ask|check) {_GUARDIAN_WHO}"
    # The orchestrator, sub-agent 00 (2026-11-19, Sub-Agents\Orchestrator\JARVIS_LINK.md):
    # all the agents at once. Same always-on rule (still 9), read-only.
    rf"|what (?:did|have|has) (?:all )?(?:my |the )?(?:sub-?)?agents (?:do|done|been doing|"
    rf"been up to)(?: today| so far)?"
    rf"|what (?:did|has) (?:the )?(?:placement|academic|orchestrator)(?: agent)? (?:do|done)"
    rf"(?: today| so far)?"
    rf"|how(?:'s|’s|s| is| are) (?:all )?(?:my |the )?(?:sub-?)?agents(?: doing)?(?: today)?"
    rf"|(?:(?:give me |show me |tell me )?(?:the |an |my )?)?(?:sub-?)?agents? summary"
    rf"|(?:is there )?anything (?:that )?i need to (?:do|look at|handle)(?: today| now)?"
    rf"|what needs (?:me|my attention)(?: today| now)?"
    rf"|(?:what's|whats|what is|is anything|anything) waiting (?:on|for) me"
    rf"|is everything (?:running|working|up|on|okay|ok)"
    rf"|are (?:all )?(?:my |the )?(?:sub-?)?agents (?:running|working|up|on|online)"
    rf"|is the orchestrator (?:running|working|up|on)")

_AGENT_WORDS = re.compile(r"\bagents?\b|\bplacement\b|\bacademic\b|\borchestrator\b|"
                          r"\bneed to (?:do|look|handle)\b|\bneeds (?:me|my)\b|\bwaiting\b|"
                          r"\beverything\b")


def _guardian(text: str) -> Match:
    if _AGENT_WORDS.search(text):
        from .guardian import agents_kind
        return "agents", agents_kind(text)
    from .guardian import kind_of
    return "guardian", {"ask": kind_of(text)}


from .equity import BRIEF as _EQ_BRIEF, NEWS as _EQ_NEWS, OVERVIEW as _EQ_OVERVIEW

_STOCKS = rf"{_EQ_OVERVIEW}|{_EQ_BRIEF}|{_EQ_NEWS}"


def _stocks(text: str) -> Match | None:
    from .equity import kind_of
    k = kind_of(text)
    return ("stocks", k) if k else None


def _relay(text: str) -> Match | None:
    from .relayctl import parse
    return parse(text)


# Relay, the owner's model-suggestion helper (jarvis.relayctl, Relay v4, 2026-11-28): the
# words must name it; relayctl.parse decides whether they ask for pause / resume / stop /
# start / status, else the rule declines and later rules (and the model) look.
_RELAY = (r".*\b(?:relay|re[ -]lay|rely|railay|model suggest\w*|suggestions? chip|"
          r"desk helper)\b.*")


def _word_number(s: str) -> int | None:
    """"fifty" -> 50, "twenty five" -> 25, "a hundred" -> 100, "a couple of" -> 2."""
    s = s.strip().replace("-", " ")
    if s.isdigit():
        return int(s)
    if "couple" in s:
        return 2
    if "few" in s:
        return 3
    small = {w: i for i, w in enumerate(("zero one two three four five six seven eight nine "
                                         "ten eleven twelve thirteen fourteen fifteen sixteen "
                                         "seventeen eighteen nineteen").split())}
    tens = {w: 10 * i for i, w in enumerate("_ _ twenty thirty forty fifty sixty seventy "
                                            "eighty ninety".split()) if i >= 2}
    total, cur = 0, 0
    for w in s.split():
        if w in ("a", "and"):
            if w == "a":
                cur = max(cur, 1)
            continue
        if w in small:
            cur += small[w]
        elif w in tens:
            cur += tens[w]
        elif w == "hundred":
            cur = max(cur, 1) * 100
        else:
            return None
    total += cur
    return total or None


def _spend_args(text: str) -> dict:
    """What the tracker was asked for: {"commands": n} | {"hours": n} | {"days": n} |
    {"period": today|yesterday|week|month|all}, plus "api" when one is named. {} = the
    last 7 days (jarvis.spend.DEFAULT_DAYS)."""
    out: dict = {}
    api = _which_api(text) if re.search(rf"\b(?:{_CLAUDE}|{_ELEVEN}|{_OPENAI})", text) \
        else None
    if api and api != "all":
        out["api"] = api
    m = re.search(rf"\b(?:last|past|previous|pichhle|pichle)(?: (?P<n>{_N}))? "
                  rf"(?P<u>{_SPAN})", text)
    if m:
        n = _word_number(m["n"]) if m["n"] else 1
        n = max(1, min(n or 1, 10000))
        u = m["u"]
        if u.startswith(("command", "request", "call", "quer")):
            out["commands"] = n
        elif u.startswith(("hour", "hr")):
            out["hours"] = n
        elif u.startswith("week"):
            out["days"] = 7 * n
        elif u.startswith("month"):
            out["days"] = 30 * n
        else:
            out["days"] = n
        return out
    if re.search(r"\b(?:till|until|up to|upto|uptil|as of) today\b", text):
        out["period"] = "all"            # "till today" is everything so far, not today
        return out
    for words, period in ((r"today|aaj", "today"), (r"yesterday|kal", "yesterday"),
                          (r"this week|is hafte", "week"), (r"this month|is mahine", "month"),
                          (r"so far|till now|until now|up to now|to date|in total|total|"
                           r"overall|altogether|all time|in all|ever|ab tak|abhi tak|"
                           r"till date|until date|to this date|till this date|till today|"
                           r"until today|up till now|up until now|uptil now|upto now|"
                           r"up to today|as of now|as of today|yet|this year|lifetime|"
                           r"since (?:the )?(?:start|beginning)|since we started|"
                           r"since day one|since you started|up till$|up until$|uptil$|upto$|"
                           r"as of$|till$|until$", "all")):
        if re.search(rf"\b(?:{words})\b", text):
            out["period"] = period
            break
    return out

RULES: list[tuple[str, Callable[[re.Match], Match]]] = [
    # The computer itself: never. Checked first so it can't fall into Jarvis shutdown.
    (r"(?:.* )?(?:shut\s?down|turn off|switch off|power off|restart|reboot|log ?off|sign out)"
     r" (?:the |my |this )?(?:computer|pc|laptop|system|machine|windows)(?: .*)?",
     lambda m: ("answer", {"text": "I can't turn off the computer, only myself."})),

    # Jarvis itself. This only ever stops Jarvis, never the PC. "Bye", "exit", "quit"
    # alone don't count (review 2026-11-17: "okay bye" on a call, or Whisper's made-up
    # "Bye." after a false wake, turned Jarvis off; "exit" can mean full screen).
    (r"(?:shut\s?down|shut yourself down|turn (?:yourself )?off|switch (?:yourself )?off|"
     r"power (?:yourself )?off|go offline|stop listening)" + _SAYS_JARVIS +
     r"|(?:quit|exit|goodbye|bye)\s+jarvis",
     lambda m: ("jarvis_shutdown", {})),

    # The owner's Claude credit (2026-11-17): "my Claude credit is 87 dollars" (Whisper
    # often writes Claude as "cloud"; "." is gone after normalize, so 87.50 is "87 50").
    # Widened 2026-11-18 (probe): "how much credit do I have left on Claude", "Claude
    # credit kitna hai", "I topped up Claude, it's 50 dollars now" (the model answered a
    # made-up "your balance is now 50 dollars"), "63 dollars 40 cents", "I recharged
    # Claude with 20 dollars" (that adds 20). Every phrase names Claude and credit,
    # balance, an account or a top-up, so other talk about money never matches.
    # The balance as the console shows it.
    (rf"(?:set |update |change )?(?:my |the )?{_CLAUDE}(?: account)? (?:credit|credits|"
     rf"balance)(?: balance)?(?: left| remaining)?(?: is| to| at| of| are| =)?(?: now| "
     rf"currently| just)?(?: at)? {_AMOUNT}(?: left| remaining)?"
     rf"|(?:i |we )?(?:have |have got |got |still have )?{_AMOUNT} (?:of |in )?(?:my )?"
     rf"{_CLAUDE} (?:credit|credits|balance)(?: left| remaining)?"
     rf"|{_TOPPED}(?: my| the)? {_CLAUDE}(?: credit| credits| account| balance)?"
     rf"(?: and| so)?(?: now)? (?:it's|it is|its|it’s|that's|thats|the balance is|"
     rf"balance is|my balance is|the credit is|credit is|it has|it's got|now it's|now)"
     rf"(?: now| at)? {_AMOUNT}"
     rf"|{_TOPPED}(?: my| the)? {_CLAUDE}(?: credit| credits| account| balance)? "
     rf"(?:up )?to {_AMOUNT}",
     lambda m: ("credit", {"set": _usd(m.group(0))})),
    # A top-up: that much more than before.
    (rf"{_TOPPED}(?: my| the)? {_CLAUDE}(?: credit| credits| account| balance)? "
     rf"(?:with|by|for) {_AMOUNT}"
     rf"|(?:i |i've |i have |we )?(?:just )?(?:added|put|loaded|deposited|topped up|"
     rf"recharged)(?: in| another)? {_AMOUNT}(?: of credit| of credits| more)? "
     rf"(?:to|in|into|on|onto)(?: my| the)? {_CLAUDE}(?: credit| credits| account| "
     rf"balance)?"
     rf"|(?:i |i've |i have |we )?(?:just )?(?:added|topped up|bought|loaded) {_AMOUNT} "
     rf"(?:of |more |worth of )?(?:my )?{_CLAUDE} (?:credit|credits)",
     lambda m: ("credit", {"add": _usd(m.group(0))})),
    # How much is left.
    (rf"(?:how much|what'?s|what is)(?: is)?(?: my| the)?(?: remaining)? {_CLAUDE}"
     rf"(?: account)? (?:credit|credits|balance)(?: is)?(?: left| remaining)?"
     rf"|(?:how much )?{_CLAUDE}(?: account)? (?:credit|credits|balance) (?:left|remaining)"
     rf"|how much (?:claude |cloud )?(?:credit|credits|money|balance|cash)(?: do| have)? "
     rf"(?:i|we) (?:have|got|have got)(?: left| remaining)? (?:on|in|for|with|at) "
     rf"(?:my |the )?{_CLAUDE}(?: account| credit| credits)?"
     rf"|how much (?:credit|credits|money|balance|cash)?(?: is)? (?:left|remaining)"
     rf"(?: is there)? (?:on|in|for|with|at) (?:my |the )?{_CLAUDE}(?: account| credit)?"
     rf"|(?:what's|whats|what is)(?: the| my)? (?:balance|credit) (?:on|of|in|for) "
     rf"(?:my |the )?{_CLAUDE}(?: account)?"
     rf"|(?:check|show|show me|tell me)(?: my| the)? {_CLAUDE}(?: account)? "
     rf"(?:credit|credits|balance)"
     # Hinglish: "Claude credit kitna hai", "Claude ka balance kitna bacha hai".
     rf"|{_CLAUDE}(?: ka| ki| ke| mein| me| mai| main| pe| par)?(?: account)?"
     rf"(?: me| mein)? (?:credit|credits|balance|paisa|paise)(?: abhi)? (?:kitna|kitni|"
     rf"kitne)(?: {_HI_TAIL})*"
     rf"|(?:kitna|kitni|kitne) {_CLAUDE}(?: ka| ki| ke)? (?:credit|credits|balance|paisa|"
     rf"paise)(?: {_HI_TAIL})*",
     lambda m: ("credit", {})),

    # A paid API that ran out of credit is paused (jarvis.spend); he tops it up and says
    # "resume Claude" / "Claude is topped up" / "continue with ElevenLabs" / "turn
    # ElevenLabs back on" (design note: "then I can go and refill it and ask
    # it to continue"). Always on, like the credit phrases.
    (_RESUME, lambda m: ("api_resume", {"api": _which_api(m.group(0))})),

    # The spend tracker (design note: "how much we have spent so far in the
    # last whatever number of days or last whatever number of commands on each API").
    (_TRACK, lambda m: ("spend", _spend_args(m.group(0)))),

    # "How much is local now" (design note): the share of commands decided on
    # this PC without Claude, and what's next to move (jarvis.learnlocal). Always on.
    (_LOCAL_PROGRESS, lambda m: ("local_progress", {})),

    # The Guardian's answer (jarvis.guardian, design note). Always on, read-only.
    (_GUARDIAN, lambda m: _guardian(m.group(0))),

    # Equity Intelligence, sub-agent 04 (jarvis.equity, design note): "how are my
    # stocks", "brief me on India", "any news on Nvidia". Always on, read-only. A news
    # question about a name not on its watch list falls through to the model.
    (_STOCKS, lambda m: _stocks(m.group(0))),

    # Relay (design note, rule 79): "pause Relay", "shut down Relay", "is Relay on".
    # Always on. Never Jarvis's own shutdown: it needs the name, and the shutdown rule
    # above only takes "shut down" / "shut down Jarvis".
    (_RELAY, lambda m: _relay(m.group(0))),

    # Playback
    (r"(?:pause|stop)(?:\s+(?:it|this|that))?" + _ITEM,
     lambda m: ("media", {"action": "pause"})),
    (r"(?:resume|unpause|continue|play)(?:\s+(?:it|this|that))?" + _ITEM,
     lambda m: ("media", {"action": "play"})),
    (r"(?:next|skip(?: this)?|play the next)" + _ITEM,
     lambda m: ("media", {"action": "next"})),
    (r"(?:previous|go back|play the previous|last)" + _ITEM,
     lambda m: ("media", {"action": "previous"})),
    (r"(?:mute|unmute)(?:\s+(?:it|the sound|the volume|the audio))?",
     lambda m: ("media", {"action": "unmute" if m.group(0).lower().startswith("un")
                          else "mute"})),

    # Volume
    (r"(?:volume up|louder|turn it up|increase (?:the )?volume|raise (?:the )?volume)",
     lambda m: ("volume", {"direction": "up"})),
    (r"(?:volume down|quieter|softer|turn it down|decrease (?:the )?volume|"
     r"lower (?:the )?volume|reduce (?:the )?volume)",
     lambda m: ("volume", {"direction": "down"})),
    (r"(?:set (?:the )?)?volume (?:to |at )?(\d{1,3})(?:\s*(?:percent|%))?",
     lambda m: ("volume", {"direction": "set", "level": int(m[1])})),

    # YouTube
    (r"(?:search|look up|find)(?: for)? (.+?) on youtube|search youtube for (.+)|youtube search (.+)",
     lambda m: ("youtube_search", {"query": m[1] or m[2] or m[3]})),
    (r"(?:play|open|put on|show me|watch) (.+?) on youtube",
     lambda m: ("youtube_play", {"query": m[1]})),

    # Spotify and Netflix
    (r"play (.+?) on spotify",
     lambda m: ("spotify_play", {"query": m[1], "kind": "track"})),
    (r"(?:play|open|put on|watch|start) (.+?) on netflix",
     lambda m: ("netflix_open", {"title": m[1]})),

    # WhatsApp (open only, never send, never read aloud). "Read/check my messages"
    # just opens the chat so the owner can read it.
    (r"(?:read|check|show)(?: me)?(?: my)?(?: new| latest| last)? (?:whatsapp )?"
     r"(?:messages?|texts?|chats?) (?:from|of|with|by) (.+?)(?: on whatsapp)?",
     lambda m: ("whatsapp_open", {"contact": m[1]})),
    (r"(?:read|check|show)(?: me)? (.+?)(?:'s)? (?:whatsapp )?(?:messages?|texts?)(?: on whatsapp)?",
     lambda m: ("whatsapp_open", {}) if m[1] in ("my", "my new", "my latest", "the", "new", "all")
     else ("whatsapp_open", {"contact": m[1]})),
    (r"(?:read|check)(?: my)? (?:whatsapp|messages|texts)(?: messages)?",
     lambda m: ("whatsapp_open", {})),
    (r"did (.+?) (?:message|text|reply|whatsapp)(?: me)?(?: back)?",
     lambda m: ("whatsapp_open", {"contact": m[1]})),
    (r"open (?:my )?(?:whatsapp )?chat (?:with|of) (.+)",
     lambda m: ("whatsapp_open", {"contact": m[1]})),
    (r"open (?:my )?(.+?)(?:'s)? (?:whatsapp )?chat",
     lambda m: ("whatsapp_open", {"contact": m[1]})),

    # Opening common apps by exact name
    (r"open (whatsapp|spotify|netflix|brave|youtube)",
     lambda m: ("whatsapp_open", {}) if m[1] == "whatsapp" else ("open_app", {"name": m[1]})),

    # Web search
    (r"(?:google|search for|search|look up) (.+?)(?: on (?:google|the internet|internet|the web|web))?",
     lambda m: ("web_search", {"query": m[1]})),

    # Too vague to act on: ask back (the owner asked for this, 2026-11-17)
    (r"(?:play|open|put on|show|start)(?: me)? (?:a|an|some|any|the)? ?(?:video|videos|clip)",
     lambda m: ("ask", {"question": "Which video? And from where: YouTube or your drives?"})),
    (r"(?:play|put on|start)(?: me)? (?:a|some|any)? ?(?:song|songs|music|gaana|gaane)",
     lambda m: ("ask", {"question": "What should I play? A song, an artist or a mood?"})),
    (r"(?:play|put on|watch|start)(?: me)? (?:a|an|some|any)? ?(?:movie|film|show|series|episode)",
     lambda m: ("ask", {"question": "Which one? From Netflix or your drives?"})),
    (r"play something|put something on",
     lambda m: ("ask", {"question": "What should I play, and where: Spotify, YouTube or Netflix?"})),

    # Speaker / sound output
    (r"(?:switch|change|set|move|put)(?: the| my)? (?:audio|sound|speaker|speakers|output|"
     r"audio output|sound output)(?: output| device)? (?:to|on|over to) (.+)",
     lambda m: ("audio_output", {"device": m[1]})),
    (r"(?:play|put)(?: the)? (?:sound|audio) (?:on|through|from|in) (?:the |my )?(.+)",
     lambda m: ("audio_output", {"device": m[1]})),
    (r"(?:switch|change) to (?:the |my )?(headphones|headset|speakers|speaker)",
     lambda m: ("audio_output", {"device": m[1]})),

    # Internet / Wi-Fi
    (r"(?:switch|change|connect|move)(?: my| the)? (?:internet|wifi|wi-fi|wi fi|network)"
     r"(?: connection)? (?:to|with|on|over to) (.+?)(?: wifi| wi-fi| network)?",
     lambda m: ("wifi_connect", {"network": m[1]})),
    (r"connect(?: me)? to (?:the )?(.+?) (?:wifi|wi-fi|wi fi|network|hotspot)",
     lambda m: ("wifi_connect", {"network": m[1]})),

    # Episodes from the drives
    (r"(?:play |open |start |put on )?(?:the )?next episode(?: please)?|aage ka episode(?: chalao| lagao)?",
     lambda m: ("next_episode", {})),

    # Memory: phone numbers here; everything else ("remember that ...") goes to the
    # model, which files it as a fact, place, contact or show.
    (r"remember(?: that)? (.+?)(?:'s)? (?:phone |whatsapp |mobile )?number is ([+\d][\d \-]{6,})",
     lambda m: ("remember", {"text": re.sub(r"[^\d+]", "", m[2]), "kind": "contact",
                             "name": m[1].removeprefix("my ").strip()})),
]
_COMPILED = [(re.compile(rf"^(?:{p})$"), f) for p, f in RULES]


def allowed_while_playing(text: str):
    """While the PC is playing sound, only "pause / stop (the video / music)" and
    "shut down" work; everything else is ignored, so voices in videos and songs can't
    trigger anything (owner's rule, 2026-11-17). Returns the match, or None."""
    t = normalize(text)
    m = match(text)
    if m and m[0] == "jarvis_shutdown":
        return m
    if re.match(r"(?:pause|stop)\b", t) and (
            m == ("media", {"action": "pause"}) or
            re.fullmatch(r"(?:pause|stop)\s+(?:youtube|spotify|netflix|brave)", t)):
        return "media", {"action": "pause"}
    return None


# The first two RULES (the PC itself: never; Jarvis: shut down) always apply. The rest
# only in "rules" mode: the owner wants every command decided by the AI model for now
# and logged, then hard-coded from real use (2026-11-17).
SAFETY_RULES = 11            # the two above, the three Claude credit phrases, "resume
#                              Claude / ElevenLabs", the spend tracker, "how much is
#                              local now" (2026-11-18), the Guardian and the equity
#                              agent (2026-11-19), Relay's pause / resume / stop
#                              (2026-11-28)

STOP_WORD = "terminate"


def says_stop(text: str, word: str = STOP_WORD) -> bool:
    """The owner's hard-stop word ("terminate", 2026-11-17) anywhere in the text, allowing
    for speech-to-text variants (terminated, terminating, terminator) but not words that
    merely start alike ("terminal")."""
    stem = word.lower().rstrip("e")          # "terminat"
    return any(w.startswith(stem) for w in re.findall(r"[a-z]+", text.lower()))


_TITLE_VERB = re.compile(r"^\W*(?:(?:hey\s+)?jarvis\W+)?(?:please\s+)?(?:play|watch|stream|"
                         r"put on|open|search(?:\s+for)?|find|look up|show me|queue)\b", re.I)


def stop_in_request(text: str, word: str = STOP_WORD) -> bool:
    """says_stop for a new request (not one already running): a title said after a play /
    open / search word ("play Terminator 2 on Netflix") is not the stop word (hunt
    2026-12-03: the film never played). The stop word itself ("terminate", "terminated"),
    or a stop-like word with no such verb in front, still stops."""
    if not says_stop(text, word):
        return False
    if not _TITLE_VERB.match(text or ""):
        return True
    stem = word.lower().rstrip("e")
    stopish = [w for w in re.findall(r"[a-z]+", (text or "").lower()) if w.startswith(stem)]
    return any(w not in (stem + "or", stem + "ors") for w in stopish)


# The fast lane (design note, "do 2": speed; rule 19 planned hard-coding the
# common commands from the log): a plain "pause" / "stop" ("it", "the video" ...) skips
# the model. In his log the model chose exactly this for 11 of 11 such commands, and it
# took ~1.8 s each. The app also checks that one thing plays (with two, which one is the
# model's call) and that both hearings say it.
_FAST_PAUSE = re.compile(r"^(?:pause|stop)(?:\s+(?:it|this|that))?" + _ITEM + r"$")


def fast_match(text: str, alt: str | None = None) -> Match | None:
    """("media", {"action": "pause"}) for a plain pause, said by every hearing; else None."""
    if not _FAST_PAUSE.match(normalize(text)):
        return None
    if alt and alt.strip() and not _FAST_PAUSE.match(normalize(alt)):
        return None
    return "media", {"action": "pause"}


def match(text: str, mode: str = "rules") -> Match | None:
    """mode "rules": every hard-coded rule; "model": only the safety rules."""
    t = normalize(text)
    if not t:
        return None
    compiled = _COMPILED[:SAFETY_RULES] if mode == "model" else _COMPILED
    for rx, build in compiled:
        m = rx.match(t)
        if m:
            got = build(m)
            if got is not None:     # a builder may decline (jarvis.equity: not a watched name)
                return got
    return None
