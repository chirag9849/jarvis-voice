"""Control mode: does his order ask for this? (22 Dec 2026)

Two things need his own words before they are done: reading a private page (his bank, mail, a chat,
an account) and typing a password he saved. There is no flat no while it isn't sure what he meant:

- `reads`: a question that could be about the page he has in front ("how much is left", "what does he
  want"), or an order to find, count, read or explain something, asks for it. A question plainly about
  something else (the time, the weather, a score, the news, a sum, another app or private place he
  names) doesn't, nor does an order to do something else (a window, music, the volume, a timer). With
  anything else he is asked once: "Read this bank page?".
- `enters`: an order to get in, log in or open an account asks for the saved password of the site in
  front, when nothing in it names another place or thing ("take me to YouTube", "the login alert").
  A question, another thing to do, or a password he forgot, changes or keeps doesn't. Anything else:
  "Sign in to Iron Loft with your saved password?".

Only what he said counts here, never what Claude passes to a tool or what a page says. The answer to
such a question may be a plain "yes" (`agrees`): nothing is sent, paid or deleted by it.
"""
from __future__ import annotations

import re

from .control_words import roman

YES, ASK, NO, OTHER = "yes", "ask", "no", "other"


def _w(words: str) -> str:
    return rf"(?<!\w)(?:{words})(?!\w)"


_CLAUSE = re.compile(r"[,.;:!?\n]+|\b(?:and(?! (?:enter|submit)\b)|then|but|so|also|aur|phir|fir|lekin|to phir)\b")
# What he puts before an order, and "can you": the order comes after it.
_LEAD = re.compile(r"^(?:(?:hey|jarvis|please|just|now|ok|okay|hmm|uh|um|sorry|actually|quickly|kindly|abhi|"
                   r"zara|jara|accha|acha|yaar|bhai|bro|well|"
                   r"(?:can|could|would|will) you|i (?:want|need) you to|i(?: would|d)? (?:like|want|need) to|"
                   r"let me(?! (?:back |right |straight )*(?:in|into|inside|on)\b)|lets|go and|go ahead and|mujhe|mere liye) +)+")
# ---- a question, or an order to get to know something ----
_QUESTION = re.compile(r"^(?:what|whats|who|whos|whose|whom|when|where|wheres|why|which|how|hows|is|are|am|was|"
                       r"were|do|does|did|has|have|had|any|will|would|can|could|should|may|might|isnt|arent|"
                       r"dont|didnt|hasnt|havent)\b")
_KNOW = re.compile(r"^(?:read|find|count|explain|summari[sz]e|sum up|tell (?:me|us)|show (?:me|us)|check|see|look|"
                   r"compare|list|translate|calculate|work out|figure out|add up|total up|describe|"
                   r"review|verify|scan|analy[sz]e|give (?:me|us)|remind me (?:what|who|when|where|how)|get (?:me|us)|"
                   r"know|go through|walk me through|run me through|pull up|look up|search (?:this|here|for)|double check|"
                   r"identify|spot|name|define|break down|help me understand)\b")
_KNOW_HI = re.compile(_w(r"kya|kaun\w*|kis(?:a?ne|a?ko|a?k[aei])?|kab|kahan?|kit[ae]?n[aeio]|kyon|kyun?|kaise|"
                         r"kais[aei]|bata\w*|padh\w*|parh\w*|sama?jh\w*|dikha\w*|dekh\w*|gin(?:o|kar|ke|na|do)|"
                         r"dhoo?ndh?\w*|dhundh?\w*|khoj\w*|pata (?:karo|kar|lagao|laga)|jaan\w*|matlab|hisab|"
                         r"milao|jod(?:o|kar|ke)|check kar\w*"))
# ---- plainly about something else than what is on the page ----
_THING = r"(?:the |my |a |an |this |that |some |all )*"
_ELSE = re.compile("|".join((
    r"^(?:close|quit|exit|kill|minimi[sz]e|maximi[sz]e|snap|resize|shrink|enlarge)\b(?!.*\b(?:account|loan|deposit|fd)\b)",
    r"^(?:open|launch|start|run|switch to|go to|bring up|visit)\b(?!.*\b(?:ones?|from|about|with|under|where|which|it|"
    r"latest|last|first|second|third|next|link|button|section|wala|wali|wale)\b)",
    r"^(?:play|pause|resume|unpause|mute|unmute|skip|rewind|fast forward)\b",
    r"^(?:lock|restart|reboot|hibernate|shut ?down)\b",
    rf"^(?:set|start|make|put|add|cancel|stop) {_THING}(?:[\w-]+ ){{0,3}}(?:timer|alarm|reminder|stopwatch|countdown)\b",
    r"^(?:remind me|wake me|count down|take a (?:screenshot|photo|picture|break))\b",
    r"^(?:tell|ask|text|message|call|ring|ping|whatsapp|inform) (?!me\b|us\b)\w+",
    r"^(?:volume|brightness)\b", r"\b(?:volume|brightness|music|song|louder|quieter|softer|brighter|dimmer|awaa?z|"
    r"gaan[ae]|gan[ae]|roshni)\b",
    r"\b(?:kho+l\w*|chala\w*|baja\w*|band (?:kar\w*|do)|roko|rok do)\b",
    r"\b\w+ ko (?:bol\w*|kah\w*|message|msg|call|phone|bhej\w*|likh\w*)\b")))


def heard(said) -> list[str]:
    """His order in each hearing, small letters of ours. What goes on after a question of Jarvis
    stands in `request`; Jarvis's own words to Claude never count."""
    own = str(getattr(said, "request", "") or "") or str(said or "")
    out = []
    for h in (own, str(getattr(said, "alt", "") or "")):
        t = roman(h).lower().replace(chr(0x2019), "'")
        for sign, word in (("%", " percent"), ("+", " plus "), ("*", " times "), (chr(0xd7), " times "),
                           (chr(0xf7), " divided by ")):
            t = t.replace(sign, word)
        t = re.sub(r"(?<=\d),(?=\d)", "", t)       # 2,400 is one number
        t = " ".join(re.sub(r"[^\w\s,.;:!?-]", "", t).split())
        if t and t not in out:
            out.append(t)
    return out


def clauses(text: str) -> list[str]:
    return [c for c in (_LEAD.sub("", x.strip()).strip() for x in _CLAUSE.split(text)) if c]


def _polite(text: str) -> bool:
    return bool(re.match(r"^\W*(?:(?:hey|jarvis|please|ok|okay)\W+)*(?:can|could|would|will) you\b", text))


def knows(text: str) -> bool:
    """Is it a question, or does he want to know, find, count, read or have something explained?"""
    if text.rstrip().endswith("?") and not _polite(text):
        return True
    return any(_QUESTION.search(c) or _KNOW.search(c) or _KNOW_HI.search(c) for c in clauses(text))


_GETS = re.compile(r"get (?:me|us) (?:past|out|in|into|through|to|back|off|over|started|rid)\b")


# A Hindi order for somebody or something else, whatever it starts with: "is form ko bhar do", "usko bata do ki ...".
_ORDERS_HI = re.compile(r"\b(?:bhar|likh|bhej|daal|dal|chipka|laga|mita|hata) (?:do|dena|de|dijiye|doge)\b|"
                        r"\b(?:[iu][sn]ko|(?!mujh|muj|ham)\w+ ko) (?:\w+ ){0,3}(?:bata|bol|keh|kah) (?:do|dena|de|dijiye)\b")


def only_asks(said) -> bool:
    """Is all he said a question, or an order to read, find or explain something? Then no step on the
    screen is his order by itself."""
    return any(p and not any(_ORDERS_HI.search(c) for c in p) and
               all(_QUESTION.search(c) or _KNOW.search(c) and not _GETS.match(c) or _KNOW_HI.search(c) for c in p) or
               h.rstrip().endswith("?") and not _polite(h) for h in heard(said)[:1] for p in [clauses(h)])


# Rather an order than a question (to bring something up, or do something to it), or about what somebody answered, maybe elsewhere.
_BRINGS = re.compile(r"^(?:show|pull up|get|look up|(?:can|could|may) (?:i|you) see|let (?:me|us) (?:see|have)|see|give|find|go|open)\b|\b(?:usne|reply|replied|answered|jawab|said)\b|\b(?:dikha|laga|khol|uda|hata|mita|bhej|chala)\w*\b")


# He points at it, and doesn't ask what Jarvis did ("sure you saw every page? how many were there?") or for a search or a file.
_SHOWN = re.compile(r"\b(?:this(?! (?:time|week|month|year|morning|evening)\b)|here|page|screen|ye|yeh|is ?me(?:in)?|yahan|yaha|iss?ka|iss?ki)\b")
_NOT_IT = re.compile(r"\b(?:you (?:have|saw|did|read|put|check\w*|open\w*)|(?:have|did|were) you|tum\w*|tune|search|files?|folders?)\b")


def asks_this_page(said) -> bool:
    """Is all he said a question that the page in front answers ("what does this say")? Read with every hearing of his words."""
    return only_asks(said) and not to_another(said) and reads(said) == YES and all(
        _SHOWN.search(h) and not _NOT_IT.search(h) for h in heard(said)) and all(
        about(c) == YES and not _BRINGS.search(c) for h in heard(said) for c in clauses(h))


def leads_to_a_press(said) -> bool:
    """Is it an order that a list of buttons is a step to: not a question, and not all of it something that no button of
    the page does (a timer, the volume)? "Open her chat" is one, it may be a row of the list."""
    parts = clauses(heard(said)[0]) if heard(said) else []
    return not only_asks(said) and any(not _ELSE.search(c) or _GOES_TO.search(c) for c in parts)


def elsewhere(text: str) -> bool:
    """Is every part of it plainly an act on something else than the page?"""
    parts = clauses(text)
    return bool(parts) and all(_ELSE.search(c) for c in parts)


_ANOTHER = re.compile(_w(r"(?:next|other|another|previous|first|second|third|last|left|right|agl[aei]|dus[ar]*[aei]|"
                         r"pich\w*) (?:\w+ )?(?:tab|window|screen|page|one)|(?:tab|window) (?:on|to|before|after)"))


def to_another(said) -> bool:
    """Does he send Jarvis to another tab or window that is open ("the next tab")?"""
    return any(_ANOTHER.search(h) for h in heard(said))


# ---- what a question is about ----
# Plainly other subjects. Short on purpose: what is in neither list is asked about.
_NUM = (r"(?:\d[\d.]*|(?:one|two|three|four|five|six|seven|eight|nine|ten|eleven|twelve|\w+teen|twenty|thirty|"
        r"forty|fifty|sixty|seventy|eighty|ninety|hundred|thousand|lakh|million)(?: hundred| thousand| lakh| million)?)")
_SUM = re.compile(rf"(?<!\w){_NUM} (?:percent of|per cent of|plus|minus|times|into|x|multiplied by|divided by) {_NUM}(?!\w)|"
                  r"\bsquare root\b")
_SUBJECT = re.compile("|".join((
    # the clock and the calendar
    r"\bwhat time is it\b", r"\bwhat (?:day|date) is (?:it|today)\b", r"\btodays (?:date|day)\b", r"\btime kya\b",
    r"\bkit[ae]?ne? baj[ea]\b", r"\baa?j (?:kaun|kya|kon)\w* (?:sa |si )?(?:din|date|tari\w*|vaa?r)\b",
    r"\b(?:whats|what is|tell me|check) the (?:time|date|day)(?: (?:now|right now|today|here|there|"
    r"in (?!the|this|that|his|her|my)\w+(?: \w+)?))*$",
    # the weather
    r"\b(?:weather|forecast|rain\w*|temperature|umbrella|humid\w*|snow\w*|sunny|mausam|baa?ris?h|garmi|thand\w*)\b",
    r"\bhow (?:hot|cold|warm) is it\b", r"\b(?:hot|cold|warm) out(?:side)?\b",
    # sport and the news
    r"(?<!credit )(?<!cibil )\bscore\b", r"\bwho(?: is|s)? (?:won|winning)\b", r"\b(?:cricket|football|ipl|world cup)\b",
    r"\b(?:news|headlines|khabar\w*|samaa?char)\b",
    # how to say it, how far it is, what everybody knows
    r"\bhow do (?:you|i|we) (?:say|spell|pronounce)\b", r"\bhow far\b", r"\b(?:traffic|directions)\b",
    r"\bkitn[aei] (?:door|dur)\b", r"\bhow long (?:does|will|would) it take to\b",
    r"\b(?:president|prime minister|capital of|population|recipe|joke)\b")))
# Another app or site ("on Spotify"), or another private place than the one in front.
_APP = re.compile(r"\b(?:on|in|from) (?:the |my )?(?P<a>\w+)|\b(?P<b>\w+) (?:pe|par|mein|me|men|main)\b")
_APPS = frozenset("""spotify youtube netflix prime hotstar google maps chrome brave edge excel powerpoint notepad paint
calculator calendar explorer settings steam discord zoom teams instagram facebook twitter reddit linkedin amazon flipkart
swiggy zomato uber ola wikipedia chatgpt drive photos vlc github""".split())
_PLACES = {"mail": re.compile(r"\b(?:e?-?mails?|inbox|gmail|outlook)\b"),
           "chat": re.compile(r"\b(?:whats ?app|chats?|telegram|slack|discord|dms?|sms|texted|texts? me)\b"),
           "bank": re.compile(r"\bbank (?:balance|account|statement)s?\b|\bnet ?banking\b")}
# The tax, identity card or passport page itself, only while it is the one in front: a mail may be
# about his passport too.
OFFICE = re.compile(_w(
    r"(?:income ?)?tax(?:es)?|itrs?|refunds?|assessment|tds|gst|form (?:16|26 ?as)|ais|aa?dhaa?r|pan(?: card)?|passports?|digi ?locker|"
    r"licen[cs]es?|marksheets?|certificates?|documents?|uan|e?pf|provident|voter|visa|appointment|application|e-?kyc|"
    r"\u0906\u0927\u093e\u0930|\u092a\u093e\u0938\u092a\u094b\u0930\u094d\u091f|\u091f\u0948\u0915\u094d\u0938|\u0930\u093f\u092b\u0902\u0921"), re.I)
_OWN = {**_PLACES, "tax or ID page": OFFICE}
# A person or thing he points at: then even a word like "weather" may be about the page.
_POINTS = re.compile(_w(
    r"he|she|him|his|her|hers|they|them|their|these|those|page|screen|"
    r"this(?! (?:morning|afternoon|evening|night|week|weekend|month|year|time)\b)|"
    r"(?:is|us|in|un)a?(?:ne|me|mein|men|ka|ki|ke|ko|se)|yah|vah|inhone|unhone|yahan?|ye|yeh|wo|woh"))
_MONEY = re.compile(_w(
    r"how much|spen[dt]\w*|pay|pays|paid|paying|payments?|owe\w*|charge[ds]?|refund\w*|salary|rent|bills?|costs?|totals?|"
    r"amounts?|money|balance|savings?|saved|loans?|emi|fees?|prices?|invoices?|credited|debited|deposit\w*|transactions?|"
    r"transfer\w*|credit|cibil|interest|expens\w*|budget|rupees|rs|kitn[aei]|kitan[aei]|bach[aei]\w*|pais[ae]|kharch\w*|"
    r"kat[aei]|kat (?:gaya|gaye|gayi)|jama|udhaa?r|kiraya|bhugtaan"))
_ABOUT_PAGE = re.compile(_w(
    r"my|mine|we|our|mer[aei]|hamar[aei]|ham|hum|it|its|that|here|there|ones?|left|over|first|second|third|last|latest|newest|next|biggest|largest|smallest|top|bottom|"
    r"new|old|repl(?:y|ied|ies)|answer\w*|wrote|writes?|written|sent|send|sends|say|says|said|ask|asks|asked|mean|means|"
    r"messages?|unread|mentions?|mentioned|from|attach\w*|when|dates?|due|deadline|until|till|expir\w*|renew\w*|meeting|"
    r"appointment|booked|booking|kab|tak|tari\w*|bhej[aie]|bola|boli|kaha|likha|likhi|maa?ng[aie]|aaya|aayi|gaya|gayi|"
    r"baaki|baki|naya|nayi|aakhri|akhiri"))
_LOOSE = re.compile(r"^(?:find|show|tell|give|get)(?: me| us)? (?:a|an|some|something|any)\b")
_KYA = re.compile(_w(r"kya|kaun\w*|kis\w*|kahan?|kyon|kyun?|kaise|kais[aei]"))


# What somebody said in a mail or a chat: only for the one that is in front, and only when he asks after the saying itself
# ("what did everyone decide", "kisne haan bola"). "Who wants tea" is asked of the room.
_SAID_IT = r"(?:sa(?:y|id)|writ\w*|wrote|repl(?:y|ied)|answer(?:ed)?|ask(?:ed)?|suggest(?:ed)?|agree[ds]?(?: (?:on|to))?|decided?|voted?|propos\w+|" \
    r"offer(?:ed)?|promis\w+|complain(?:ed)?|mention(?:ed)?|confirm(?:ed)?|object(?:ed)?|refused?)"
_THEY = r"(?:they|he|she|everyone|everybody|anyone|anybody|someone|somebody|no ?one|nobody|people|the (?:others|group|family)|who(?: all| else)?)"
_WROTE = re.compile(_w(
    rf"(?:did|have|has) {_THEY} {_SAID_IT}|(?<!did ){_THEY} (?:all |already |also |ever )?(?!say |write |reply |answer |ask |agree |decide |vote )"
    rf"{_SAID_IT}|(?:sab|kis|us|un\w*|kisi)(?:ne| ne) (?:\w+ ){{0,3}}?(?:kaha|bola|likha|pucha|poocha|bataya|decide|fix|agree|haan|mana|jawab)"))
_HEARD_ELSEWHERE = re.compile(_w(r"(?:on|in|at) (?:the )?(?:tv|television|news|radio|phone|call|meeting|class|office|movie|podcast)"))


def about(clause: str, kind: str = "") -> str:
    """What a question or an order to know something is about: YES the page in front (kind: what
    that is), OTHER plainly something else, ASK it could be either."""
    if _SUM.search(clause) and not _POINTS.search(clause):
        return OTHER
    if kind in _OWN and _OWN[kind].search(clause):
        return YES
    if any(p.search(clause) for p in _PLACES.values()):
        return OTHER
    if _POINTS.search(clause):
        return YES
    if _SUBJECT.search(clause):
        return OTHER
    if _MONEY.search(clause):
        return YES
    if any((m["a"] or m["b"]) in _APPS for m in _APP.finditer(clause)):
        return OTHER
    if _ABOUT_PAGE.search(clause) or kind in ("mail", "chat") and _WROTE.search(clause) and not \
            _HEARD_ELSEWHERE.search(clause):
        return YES
    # "Find the electricity thing", "sab jodo": something is to be read, and he names nothing else.
    reading = _KNOW.search(clause) or _KNOW_HI.search(clause) and not _KYA.search(clause)
    return YES if reading and not _LOOSE.search(clause) else ASK


# ---- an order to write or press something: it needs the boxes and buttons of the page in front ----
_WORKS = re.compile(r"^(?:write|type|(?:put|set)(?! (?:it|this|that|them|things|everything)\b)|enter|fill|key in|paste|insert|press|click|tap|hit|choose|select|pick|tick|untick|"
                    r"check the box|uncheck|change|edit|correct|replace|clear|erase|attach)\b|" +
                    _w(r"(?:likh|da+l|bhar|daba|chun|badal|mita)\w*|"
                       r"(?:select|tick|click|press|clear|type|enter|fill|choose|change) kar\w*"))
_MEDIA = re.compile(r"^(?:press|hit|click|tap) (?:play|pause|mute|unmute|stop)$")
_PROGRAM = re.compile(r"\b(?:word|excel|powerpoint|text|note\w*) (?:file|doc\w*|sheet|slide)s?\b")
_NEW_TEXT = re.compile(r"^(?:write|type)(?: me| us)? (?:a|an|some)\b")


_IN_WORD = re.compile(r"\b(?:in|into|to) (?:ms |microsoft )?word(?: (?:please|now|for me))*$|\bword (?:mein|me|men|main|pe|par)\b")
_GOES_TO = re.compile(r"^(?:open|launch|start|run|switch to|go to|bring up)\b|\bkhol\w*")


def _elsewhere_by(clause: str) -> bool:
    """Does this part open another app, so that what is written after it goes there ("open notepad and type hello")?"""
    return bool(_GOES_TO.search(clause)) and not _POINTS.search(clause) and (
        bool(set(clause.split()) & _APPS) or bool(re.search(r"\b(?:ms |microsoft )?word\b", clause)))


def works(clause: str, kind: str = "") -> str:
    """Does he order something to be written, chosen or pressed, and on the page in front? "" it is no such
    order; YES; NO in another app or place, which he names; ASK it could be either."""
    if not _WORKS.search(clause):
        return ""
    if _MEDIA.search(clause):
        return NO
    if kind in _OWN and _OWN[kind].search(clause):
        return YES
    other = [m for m in _APP.finditer(clause) if (m["a"] or m["b"]) in _APPS]
    if other or _PROGRAM.search(clause) or _IN_WORD.search(clause):         # "type see you on zoom" may be the text itself
        return ASK if all(m[0].startswith("on ") for m in other) and other and re.match(r"write|type", clause) else NO
    if _NEW_TEXT.search(clause) and not _POINTS.search(clause) and not re.search(r"\bhere\b", clause):
        return ASK
    return YES


def works_elsewhere(said) -> bool:
    """Is all of it writing or pressing in another app, which he names ("write buy milk in notepad"),
    or a key for the music? Then a word in the text itself never opens the page in front."""
    def away(p: list[str]) -> bool:
        gone = [any(map(_elsewhere_by, p[:i])) for i in range(len(p))]
        return bool(p) and all(_elsewhere_by(c) or works(c) == NO or works(c) and g for c, g in zip(p, gone))
    return any(map(away, map(clauses, heard(said))))


def reads(said, here: bool = True, kind: str = "") -> str:
    """May the private page be read for this order? YES; ASK: he is asked once; OTHER: a question
    plainly about something else, closed (asked only when Claude wants the page all the same);
    NO: something else is to be done. here: it is what he had in front as he spoke. kind: what
    it is ("bank", "mail" ...)."""
    allowed = getattr(said, "allowed", False) and not getattr(said, "unsure", False)
    got = {_reads(h, kind) for h in heard(said)} or {NO}
    best = next(x for x in (YES, ASK, OTHER, NO) if x in got)
    if best == YES:                              # an unclear line opens no private page by itself
        return YES if here and not getattr(said, "unsure", False) else ASK
    return YES if best == ASK and here and allowed else best


# In his mail or a chat: another one of them, and what he wants to say to the person he has open.
_IN_LIST = re.compile(_w(
    r"(?:open|show|read|click|select|choose|see|check)(?: me)? (?:the |that |this )?(?:\w+ )?(?:ones?|mails?|e-?mails?|messages?|"
    r"chats?|threads?|conversations?)|(?:the )?(?:next|previous) (?:ones?|mails?|e-?mails?|messages?|chats?)|"
    r"(?:agl|pichl)[ai] (?:wala |wali )?(?:mail|email|message|chat)|"
    r"(?:wish|thank|congratulate|answer|invite|remind) (?:him|her|them)|(?:tell|ask) (?:him|her|them) "))
# Whatever he wants done with it, he points at one of the list: "star the bank one", "open the latest", "bank wala star karo".
_ROW = re.compile(
    r"^\w+ (?:the|that|this) (?:\w+ ){0,3}(?:ones?|mails?|e-?mails?|messages?|chats?|threads?|conversations?)\b|"
    r"^\w+ the (?:latest|newest|oldest|last|first|top|next)$|"
    r"^(?:\w+ ){1,3}wal[aie](?: ko)? \w+(?: (?:kar|kr|de|do|dena)\w*){0,2}$")
_NOT_THERE = re.compile(_w(r"tabs?|windows?|screens?|files?|folders?|songs?|videos?|links?"))


def _in_list(clause: str, kind: str) -> bool:
    return kind in ("mail", "chat") and (
        _IN_LIST.match(clause) is not None or _ROW.search(clause) is not None and not _ELSE.search(clause) and
        not (re.search(r"\bwal[aie]\b", clause) and set(clause.split()) & _APPS)) and not _NOT_THERE.search(clause) and \
        not _PROGRAM.search(clause) and not any((m["a"] or m["b"]) in _APPS for m in _APP.finditer(clause))


def _reads(text: str, kind: str) -> str:
    parts, asked = clauses(text), text.rstrip().endswith("?") and not _polite(text)
    got = set()
    for i, c in enumerate(parts):
        if _QUESTION.search(c) or _KNOW.search(c) or _KNOW_HI.search(c) or asked and i == len(parts) - 1:
            got.add(about(c, kind))
        elif _in_list(c, kind):
            got.add(YES)
        elif _ELSE.search(c):
            got.add(NO)
        elif works(c, kind):
            got.add(NO if any(map(_elsewhere_by, parts[:i])) else works(c, kind))
        elif len(c.split()) > 2:                 # a part that nobody can place
            got.add(ASK)
    return next((x for x in (YES, ASK, OTHER, NO) if x in got), ASK if parts else NO)


_OUT = re.compile(_w(r"leave|leaving|exit|quit|stop|off|out|end|done|finish(?:ed)?|enough|over|bye|goodbye|normal|back|"
                     r"take over|stand down|rest|band\w*|bas|khatam|nik\w*|bahar|wapas|chh?od\w*|rehne|hata\w*|sun\w*|khud"))


def wants_out(said) -> bool:
    """After a page was read: is there a word for leaving in his own words? Any does, leaving is harmless."""
    return any(_OUT.search(h) for h in heard(said))


# ---- signing in ----

# He goes in: "sign me in", "login", "get me into ...". What else he says decides (_getting_in).
_IN = re.compile("|".join((
    r"\b(?:sign|log)(?:ged|ging|ing)?[ -]?(?:(?:me|us|back) )*(?:in|into|on|onto)\b", r"\blog ?in\b", r"\bsignin\b",
    r"^(?:get|let|take|bring|put|send|sneak) (?:me|us) (?:back |right |straight |signed |logged )*(?:in|into|inside|on|onto|to)\b",
    r"^(?:get|go|be|come) (?:back |right |straight )*(?:in|into|inside)\b",
    r"^(?:access|unlock)\b", r"\b(?:andar|andhar) (?:le|ja|jaa|ghus|aa|pahu)\w*",
    r"\b(?:andar|andhar) (?:kar|karo|karwa)\w*")))
_PASSWORD = re.compile(r"\bpass ?(?:word|code)s?\b")
_TYPES = re.compile(_w(r"put|enter|type|fill|use|using|with|paste|insert|key in|apply|da+l\w*|bhar\w*|likh\w*|laga\w*"))
# Something about signing in or a password that is no order to do it.
_NOT_IN = re.compile("|".join((
    r"\b(?:log ?in|sign ?in|password|passcode) (?:alerts?|notifications?|history|page|screen|attempts?|activity|details|"
    r"email|mail|id|names?|issues?|problems?|errors?|codes?|buttons?|options?|settings?|links?|forms?|boxe?s?|"
    r"field|managers?|hints?|rules|tips|wala|ka|ki|ke)\b",
    r"\b(?:sign\w*|log\w*) (?:me |us )?(?:out|off|up)\b|\bregister\b|\b(?:off|disable)\b")))
_KEEPS = re.compile(     # ... with the word password
    r"\b(?:forg[eo]t\w*|chang\w*|reset\w*|updat\w*|new|different|another|other|wrong|save|sav(?:e|ing) (?:this|my|the)|"
    r"delet\w*|remov\w*|show|see|reveal|copy|generat\w*|creat\w*|strong\w*|away|bh[uo]+l\w*|bad[ae]?l\w*|hata\w*|"
    r"what|check|verify)\b")
_HIMSELF = re.compile(r"\b(?:myself|khud|on my own|(?:ill|i will|let me) (?:type|enter|put|fill|do|handle))\b")
# Words that say nothing about where he goes.
_FILLS = frozenset("""me us i my mine our the a an this that it its here there now again please back right straight signed logged
into in inside on onto to of for with using via by as and up get let take bring put send sneak go be come access unlock sign log
login signin signing logging open enter type fill use paste insert key apply visit show pull site page website app web webpage one saved save
stored usual same own quickly quick fast first already just want need like would will can could you lets help so then
password passwords passcode code account accounts profile portal dashboard membership member details press hit enter submit
mujhe mujhko mera meri mere hamara apna apne apni mein men main me pe par ko ka ki ke se yahan yahaan is isme wala wale karo kar kardo do
de dena dijiye dijie kijiye karna karke karwa karwado karwao chahiye jaldi abhi zara jara andar andhar le lo chalo chal jao jaao ja jana
jaana ghus ghuso aao aa pahuncha pahunchao dalo daalo daal dal dalna daalna daaldo bhar bharo bhardo likho likh lagao laga khol kholo khole kholna khata
khate if possible today sir jarvis thanks thank ok okay yes haan box field and both all ahead""".split())
_ACCOUNT = r"account|accounts|profile|portal|dashboard|membership|khat[ae]|login"
_OPENS = re.compile(rf"^(?:open|access|enter|show|pull up|go to|visit|bring up)\b.*\b(?:{_ACCOUNT})\b|"
                    rf"\b(?:{_ACCOUNT})\b.*\b(?:khol\w*|chala\w*|dikha\w*)")
_NO = re.compile(r"\b(?:dont|do not|not|never|nahi|nahin|mat|stop|cancel|without)\b")
_CANT = re.compile(r"\b(?:cant|cannot|couldnt|unable|wont let|trouble)\b")
_PRESS = re.compile(r"\b(?:press|hit) enter\b|\benter daba\w*|\band (?:enter|submit)\b")


_ENDINGS = {"com", "www", "net", "org", "gov", "edu", "info", "login", "signin", "secure", "auth", "accounts"}


# ---- is he calling somebody by name? ----
_FIRST = frozenset("hey oh o arre are arrey aree haan ha han ok okay so and aur suno sun sorry achha accha acha hello hi listen no nahi "
                   "wait um uh umm haa ji".split())
_YOU = re.compile(r"(?:you(?:r|rs|rself)?|you'(?:re|ve|ll|d)|tu|tum|aap|tujhe|tujhko|tumhe|tumko|tumhar\w+|ter[aei]|aapk[aeio])$")
# What else may stand first in a sentence with "you" in it: grammar, no names.
_NO_NAME = frozenset("""i i'll i've i'm i'd we he she it they that this these those there here if then when while because maybe perhaps
since once unless until not never the a an my your our his her their its you tu tum aap main mai mein hum woh wo ye yeh agar jab toh to ab
phir magar lekin par kyunki thank thanks please don't do't didn't aren't isn't can't won't jarvis let let's all both some any every
just only also even still yes yeah yep now next first last what's who's where's how's of for from with in on at by as or but sure right well alright""".split())


def calls(said, known=()) -> str:
    """The word by which he seems to call a person, "Meera" in "Meera did you feed them": a word first that is no order, no question
    and nothing that is open here (known), and "you" right after it. Only a hint for Claude, no verdict. "": none."""
    if getattr(said, "wake", False):
        return ""
    ws = re.findall(r"[\w']+", roman(str(said or "")).lower().replace(chr(0x2019), "'"))
    while ws and ws[0] in _FIRST:
        ws = ws[1:]
    if len(ws) < 3 or not any(_YOU.match(w) for w in ws[1:5]):
        return ""
    line = " ".join(ws)
    if ws[0] in _NO_NAME or ws[0] in known or any(p.search(ws[0]) for p in (_QUESTION, _KNOW_HI)) or \
            any(p.search(line) for p in (_QUESTION, _KNOW)) or _ELSE.search(ws[0]) or any(p.match(line) for p in (_ELSE, )):
        return ""
    return ws[0]


def _names(site: str) -> set[str]:
    return {w for w in re.findall(r"\w+", roman(site).lower()) if len(w) >= 3} - _ENDINGS


def _proper(said) -> set[str]:
    """The names in his order as it was written down: a capital inside a sentence."""
    out = set()
    for h in (str(getattr(said, "request", "") or "") or str(said or ""), str(getattr(said, "alt", "") or "")):
        out |= {w.lower() for w in re.findall(r"(?<=[a-z,] )[A-Z][a-z]\w+", h)}
    return out


# "Isme login maar", "yahan sign in thok de": after the place and "login" comes the verb, whichever it is.
_HI_VERB = re.compile(r"\b(?:isme\w?|idhar|yaha+n?|(?:is|site|page) (?:mein|men|me|pe|par)|mein|pe|par) (?:log|sign) ?in (\w+)(?: (?:de|do|dena|na|lo|le|dijiye))?$")


def _strange(clause: str, names: set[str]) -> list[str]:
    """The words that are neither this site nor said with any site."""
    m = _HI_VERB.search(clause)
    verb = m[1] if m and not any(p.search(m[1]) for p in (_KNOW_HI, _KEEPS, _OUT, *_PLACES.values())) and \
        m[1] not in _APPS and not m[1].endswith(("com", "mail", "bank")) else ""
    left = [w for w in re.findall(r"\w+", clause) if w not in _FILLS and w not in names and w != verb]
    return [] if "".join(left) in names else left


def _getting_in(clause: str, names: set[str], proper: set[str]) -> str:
    """Does this part of his order ask for the password of the site in front? YES, NO, or ASK."""
    opens = bool(_OPENS.search(clause) or names & set(clause.split()) and re.search(r"^open\b|\bkho+l\w*", clause))
    goes, word = bool(_IN.search(clause)), bool(_PASSWORD.search(clause))
    if _NOT_IN.search(clause) or word and _KEEPS.search(clause):
        return NO
    if not (opens or goes or word):
        return ""
    left = _strange(clause, names)
    if not left:
        # "Take me to ..." and nothing after it is half a sentence.
        half = re.search(r"\b(?:to|into|onto|with)$", clause) or re.search(r"\b(?:put|send|take|bring) (?:me|us) on\b", clause)
        return YES if (goes or opens or _TYPES.search(clause)) and not half else ASK
    if not names and re.search(r"\b(?:sign|log)", clause) and goes and len(left) == 1:
        return YES                               # none saved fits the page: nothing can be typed
    if any(w in _APPS or w in proper or w.endswith(("com", "mail", "bank")) for w in left) or \
            any(p.search(clause) for p in _PLACES.values()):
        return NO                                # another site or app
    # "My gym account": his own word for the place.
    return YES if len(left) == 1 and re.search(rf"\bmy {left[0]} (?:{_ACCOUNT})\b", clause) else ASK


def enters(said, site: str = "") -> str:
    """Does his order ask to get into the site? site: its names, as his saved entry has them."""
    names, proper = _names(site), _proper(said)
    asks = no = False
    for h in heard(said):
        if _HIMSELF.search(h):                   # "let me type my password"
            no = True
            continue
        for c in clauses(h):
            if _NO.search(c):                    # "put it there, don't go in yet"
                no = True
                continue
            if _QUESTION.search(c) and not _polite(h):
                continue                         # "how do I log in here" wants an answer
            got = ASK if _CANT.search(c) and _IN.search(c) else _getting_in(c, names, proper)
            if got == YES:
                return YES
            asks = asks or got == ASK or not got and not (
                _KNOW.search(c) or _KNOW_HI.search(c) or _ELSE.search(c) and not names & set(c.split()))
    return ASK if asks and not no else NO


def signs_in(said) -> bool:
    """Does he order a sign-in at all, wherever? For what only goes along with one ("Keep me signed in")."""
    return any(_IN.search(c) and not (_NO.search(c) or _NOT_IN.search(c) or _CANT.search(c) or _KEEPS.search(c) or
                                      _QUESTION.search(c) and not _polite(h)) for h in heard(said) for c in clauses(h))


def submits(said, site: str = "") -> bool:
    """Enter after the password too? Not when he only wants it put in the box."""
    names, proper = _names(site), _proper(said)
    return any(_PRESS.search(c) or _getting_in(c, names, proper) == YES and (
        _IN.search(c) or not _PASSWORD.search(c)) for h in heard(said) for c in clauses(h) if not _NO.search(c))


def agrees(text, alt: str = "") -> str:
    """Is this a plain yes or no to such a question? "yes", "no" or "" (something else)."""
    out = set()
    for h in (text, alt):
        t = " ".join(re.sub(r"[^\w ]+", " ", roman(h).lower()).split())
        if t:
            out.add("no" if re.match(r"^(?:no|nope|nahi|nahin|mat|dont|never|cancel|leave it|rehne do)\b", t) else
                    "yes" if _YES.match(t) else "")
    return out.pop() if len(out) == 1 else "no" if "no" in out else ""


_YES = re.compile(r"^(?:(?:yes|yeah|yep|yup|sure|ok|okay|haan|han|ha|ji|bilkul|theek hai|thik hai|please|"
                  r"do it|do that|go ahead|go on|of course|kar do|karo|kardo|padho|padh lo|read it|sign in|"
                  r"jarvis|hey)(?: |$))+$")
