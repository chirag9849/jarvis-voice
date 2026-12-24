"""Control mode: does this short line tell Jarvis to stop (22 Dec 2026, after the sixth review)? Pure rules.

He says it in English, in Hindi, and ElevenLabs may write it in Hindi letters. A missed stop can't be undone,
a false one costs him one sentence. So nothing here waits for a phrase it knows: a line with a verb of stopping,
leaving or not doing ends everything, the queue too, unless it names a thing of its own ("chrome band karo",
"stop the music"), which makes it an order like any other.

`read` answers
- "stop": stop, and nothing else that means anything;
- "no": only a no ("nahi nahi galat"), which may also be the answer to a question;
- "wait": only a wait ("hold on", "one second"): what runs ends, the rest waits for "continue";
- "doubt": a verb of stopping and a word nobody here knows ("stop the blender"). With something risky under way
  it stops first, and Claude hears the words after that;
- "": not a stop.

`own_order` says whether a line with such a word in it is about something else ("stop the video and open Gmail"),
`dictated` which part of it is text he wants written, `normal_again` whether he means control mode itself.

The words below are kinds of words (small words, work, judgement, things on a PC), not his sentences.
"""
from __future__ import annotations

import re

from . import control_order
from .control_words import _APPS_HI, roman

LONG, DOUBT_LONG = 16, 8             # a longer line is talk, or an order with a stop in it


def _set(words: str) -> frozenset:
    return frozenset(words.split())


_STOP = re.compile(r"(?:s+t+o+p+(?:p?ed|s|ping|it)?|stob|stahp|stawp|halt|abort\w*|terminat\w*|tarminet|freeze|cease|quit|"
                   r"rok\w*|ruk\w*|rukh?o|rook\w*|thehr\w*|theh?ro|thahar\w*|tham|thamo|thamja\w*)$")
# These say stop only when nothing else is in the line: "bas" is also "just", "band" and "bus" are things.
_SOFT = re.compile(r"(?:b[au]nd\w?|bus|bas+|enough|kaafi|kafi|khatam|khatm|finished?|chup)$")
_LEAVE = re.compile(r"(?:cancel(?:led)?|cansal|kainsa?il?|chh?od[aeio]?\w*|chhor\w*|leave|forget|drop|scrap|scratch|nevermind|"
                    r"rehne\w*|rahane|rahne|jaane|jane)$")
_NO = re.compile(r"(?:no+|nope|nah+|na+h?i+n?|naa?|mat|not|never|don'?t|dont|bina|without)$")
_WAIT = re.compile(r"(?:wait\w*|hold|hang)$")
_BADLY = _set("wrong galat glat incorrect mistake bad kharab ulta")
_KAR = re.compile(r"(?:kar\w*|kr|kij\w*|do|de|dena|dijiye|dijie|ho|hone|ja\w*|na|please|ab|abhi|yaar|bhai|now)$")

# Words that name nothing: small words, how and when, what he thinks of it, whom he shouts at ...
_SMALL = _set("""
a an the this that these those about it its it's he him her his hers she they them their there here i i'm im i've me my mine we us our you your you're youre
u ur is are was were am be been being do does did doing done have has had having will would shall should can could may might
must to of on in at for from with by as so and or but then than if because just only also too very really right now
immediately instantly already again anymore any more some once quickly fast soon later yet still before after until
please hey hi oh ohh uh um ah aah ok okay yes yeah yep ya well man dude bro boss buddy sir jarvis listen look sorry thank
thanks what whatever why how who which want wanted wanting need needed mean meant say said deaf hear hearing continue continuing proceed proceeding further farther another ahead forward hello sun sunai say said saying told tell asked ask think
all everything anything nothing whole entire one ones second seconds sec minute minutes moment bit up off out down away
go going goes gone get getting got let lets let's make making made keep keeps keeping cut knock give giving be don't dont
not no never enough plenty far much sufficient good great fine true sure that's thats what's whats isn't isnt wasn't wasnt didn't didnt doesn't
doesnt can't cant won't wont shouldn't shouldnt alone mind point time o'clock both myself yourself whoa woah wow god hell
damn fuck fucking shit bloody crap stupid idiot dumb crazy silly mad nonsense rubbish mess messing messed useless dare enough today trouble
abe are arre arey arrey oye oi ae hey ji han haan ha haa nahi nahin na naa to toh tho hi bhi ab abhi jaldi turant fauran foran
yaar yar bhai bhaiya baba isako isase isaka isaki isake usako usase usaka usaki usake mujhako tumako karana karane karata rahana rahata yahin yahi yahan yaha wahin wahan idhar udhar kahan ye yeh yah wo woh vo voh vah is us isko isse iske iska
iski ise usko usse use uska uski unko inko ko ka ki ke kaa se me mein main mai mujhe mujhko mera meri mere hum hame humko tu tum tujhe tumhe
tumhein aap apna apni apne tera teri tumhara tumhari aapka kya kyu kyun kyon kaise kaisa jo jaisa jaise aisa aise waisa vaisa itna itni utna bahut baut
bohot bahot kaafi kafi thoda thodi zara jara ek do minat min minute sekand second bar baar phir fir pehle pahle baad aage age peeche
wapas aur ya lekin magar par pe tak liye sab sabkuch saara sara saare sare saari poora pura puri kuch kuchh koi hai hain he ho hu hun hoon
tha thi the hoga hogi hua hui huye hue hota hoti hote gaya gayi gaye gya diya diye di liya li raha rahi rahe rha rhe rhi rahne
karo kar kr karna karne karta karte karti karenge karega karke kardo kardena kariye karein kara kiya kiye kie kijiye kijie de dena
deta dete dijiye dijie le lo lena lete ja jao jaa jaao jana jaiye jaie jaye jaega jata jaldi aa aao badho badh badhna chalo chal chahiye
chaiye chahie chahta chahti bol bolo bola bolna raha matlab theek thik teek accha acha achha achchha sahi bilkul ekdum
band bandh bas wala wali wale chij cheez cheezein pagal bakwas bakwaas faltu fizool bekar bewakoof gadhe saale sala
yaad khabardar zaroorat zarurat zaroorat jarurat galti please plz jarvis""")
# ... the work itself, by a general word, which is what runs now ...
_WORK = _set("""work working task tasks thing things stuff job jobs process processing action order command request plan operation step
steps idea kaam kam kaaj chakkar kaaryakram stopping sending typing writing messaging mailing emailing clicking pressing
messages message msg text mail email reply send sent press click type write bhej bhejo bhejna bhejne bheja bhejiye bhejo bhejana bhejane likhana likhane
likh likho likhna likhne dabao dabana daba person people guy man chat aadmi admi banda""")
# ... and things a stop may be about on this PC, which make it an order of its own.
_THINGS = re.compile(
    r"(?:apps?|tabs?|windows?|folders?|files?|pages?|sites?|websites?|settings?|browser|brave|chrome|edge|firefox|spotify|"
    r"you ?tube|netflix|prime|hotstar|excel|word|powerpoint|notepad|paint|calculator|outlook|gmail|teams|zoom|telegram|whats ?app|"
    r"claude|discord|steam|vlc|video\w*|songs?|gaan[aeo]?\w*|gan[ae]|music|playlists?|podcasts?|radio|movies?|films?|series|episodes?|"
    r"slide ?shows?|slides?|presentation|spreadsheets?|sheets?|documents?|docs?|pdfs?|photos?|pictures?|links?|screens?|monitors?|"
    r"desktop|laptop|computer|pc|system|timers?|alarms?|reminders?|stopwatch|countdown|volume|sound|awaa?z|audio|mic|microphone|"
    r"mute|camera|webcam|recordings?|sharing|streaming|mirroring|casting|playing|playback|downloads?|downloading|uploads?|"
    r"uploading|updates?|installs?|installation|wi ?fi|wifi|bluetooth|hotspot|vpn|internet|network|lights?|brightness|notifications?|"
    r"popups?|ads?|calls?|meetings?|appointments?|events?|games?|routine|scroll\w*|subtitles?|captions?|"
    r"autoplay|shuffle|repeat|printer|print\w*|mode|listening)$")
# A line that begins with one of these is an order of another kind, whatever stands in it ("play Don't Stop").
_ORDER = _set("""play open search find google youtube look show start launch run switch turn pause resume increase decrease raise
lower set remind add create new move copy paste rename save scroll zoom maximise maximize minimise minimize close
summarise summarize translate explain read order buy book pay khol kholo khologe chala chalao baja bajao laga lagao dikha dikhao dhundo
dhoondo khojo suna sunao""")
_NAMES = frozenset(_APPS_HI.values())
_IDIOM = re.compile(r"\b(?:cut|knock|give|pack) (?:it|that|this) (?:out|off|up|in|a rest)\b")
_DISMISSED = re.compile(r"\b(?:you|u|aap|tum) (?:can|may|could) (?:go|leave|rest)\b|\b(?:tum|aap) jao?\b|\bbye\b")
_QUESTION = _set("what what's whats when where who whose which how is does did do can could kya kab kahan kaun kitna kitne kitni")
_TALK = _set("i i'm im i've we he she they think so problem way true sure")
_ING = re.compile(r"\w{2,}ing$")
# "No, the second one": he picks another. "Wrong one" is about this one.
_ONE_OF = re.compile(r"\b(?:one|second|other|dusra|doosra|wala|wali)\b")
_A_WHILE = re.compile(r"\b(?:one|ek|a) (?:second|sec|sekand|minute|minat|moment)\b")


def _thing(w: str) -> bool:
    return w in _NAMES or _THINGS.match(w) is not None


def words(text) -> list[str]:
    t = roman(text).replace(chr(0x2019), "'").lower()
    t = re.sub(r"^\W*(?:(?:hey|hi|ok|okay)\W+)?jarvis\b\W*", "", t)
    return re.sub(r"[^\w' ]", " ", t).split()


# What stands behind one of these is text to be written, whatever it says.
_WRITES = re.compile(r"^\W*(?:(?:please|now|and|then|also|ok|okay|hey|jarvis|bas|bus|just|only|ab|aur|phir|yahan|yaha|yeh?|itna|bhi|ek|line|"
                     r"no|nahi|can you|could you)\W+){0,4}(?:type|write(?: down)?|note(?: down)?|jot down|dictate|likho|likh(?: (?:do|de|dena))?|"
                     r"likhna|likhiye)\b(?P<rest>.*)$", re.I | re.S)
_NOT_WRITTEN = _set("mat na nahi nahin band bandh bas chhod chhodo rok roko ruk ruko rehne nothing")       # "likho mat"
_BARE = r"(?:stop|ruko?|roko?|ruk ?ja\w*|terminate|cancel|abort|bas|halt)"
_TWO_AT_END = re.compile(rf"\b(?:(?:no|nahi|nahin|arre|oh|please) )*(?:(?:no|nahi|nahin) {_BARE}|{_BARE}(?: {_BARE})+)$")
_ONE_AT_END = re.compile(rf"(?:^| )(?P<before>\S+) {_BARE}$")
_LEADS_IN = _set("don't dont not never to will the a an can't cant won't full bus next last must should can may and of at until mat bina")
_PARTS = re.compile(r"[,.;:!?\u0964\n]+|\s[-\u2013\u2014]\s")
_STOPS_CUT = ("stop", "cancel", "terminate", "abort", "halt", "ruko", "rukja", "roko")


def dictated(text) -> str | None:
    """None: this doesn't order writing. Else what is said about stopping BEHIND the text he dictates:
    "" (all of it is text: "type please stop calling me"), "stop" ("type good morning, no stop") or "doubt"."""
    t = re.sub(r"[\u2018\u2019]", "'", roman(text)).lower()
    m = _WRITES.match(t)
    if m is None:
        return None
    rest = m["rest"].strip()
    ws = words(rest)
    if not ws or ws[0] in _NOT_WRITTEN and len(ws) <= 4:
        return None
    if len(ws) <= 2 and _read(ws) in ("stop", "wait"):
        return "doubt"                               # "type stop": the word, or does he mean it?
    parts = [p for p in _PARTS.split(rest) if words(p)]
    if len(parts) > 1:
        last = _read(words(parts[-1]))
        if last == "stop" or last and len(words(parts[-1])) <= 2:
            return "stop" if last == "stop" else "doubt"
    line = " ".join(ws)
    if _TWO_AT_END.search(line):
        return "stop"
    one = _ONE_AT_END.search(line)
    return "doubt" if one is not None and one["before"] not in _LEADS_IN else ""


def _whole(ws: list[str]) -> list[str]:
    """Without a stammer ("st stop"), and a stop that was cut off alone ("sto") as the word it began."""
    ws = [w for i, w in enumerate(ws) if not (i + 1 < len(ws) and len(w) < len(ws[i + 1]) and w.isalpha() and
                                              ws[i + 1].startswith(w) and any(s.startswith(w) for s in _STOPS_CUT))]
    if len(ws) == 1 and len(ws[0]) >= 3 and ws[0] != "can":
        ws = [next((s for s in _STOPS_CUT if s.startswith(ws[0])), ws[0])]
    return ws


def _to_him(ws: list[str]) -> bool:
    """Talk to Jarvis that asks for nothing: "did you hear me", "I told you already"."""
    return not orders(ws) and (len(ws) <= 2 or not {"you", "u", "you're", "i", "that's", "tum", "tu", "aap", "me", "mujhe"}.isdisjoint(ws) or
                               all(w in _SMALL or w in _WORK for w in ws))


def read(text) -> str:
    """"stop", "no", "wait", "doubt" or "" (see the module)."""
    told = dictated(text)
    if told is not None:
        return told
    ws = _whole(words(text))
    got = _read(ws)
    parts = [_whole(words(p)) for p in _PARTS.split(str(text or "")) if words(p)]
    if got in ("", "doubt") and 1 < len(parts) and len(ws) <= LONG and not _DISMISSED.search(" ".join(ws)):
        reads = [_read(p) for p in parts]
        others = [p for p, r in zip(parts, reads) if r != "stop"]
        if "stop" in reads and all(_to_him(p) for p in others):
            return "stop"                            # "did you hear me, stop"
    if got == "" and 3 < len(ws) <= DOUBT_LONG and _STOP.match(ws[-1]) and _to_him(ws[:-1]) and \
            not {"you", "tum", "tu", "aap"}.isdisjoint(ws[:4]):
        return "doubt"                               # the same without the comma
    return got


def _read(ws: list[str]) -> str:
    if not ws or len(ws) > LONG:
        return ""
    kind, leads, rest, named, judged = "stop" if _IDIOM.search(" ".join(ws)) else "", [], [], False, False
    about = False                    # "stop sending ...": the rest says what he wants to end
    for i, w in enumerate(ws):
        after, before = ws[i + 1] if i + 1 < len(ws) else "", ws[i - 1] if i else ""
        if w == "freeze" and after and after not in _SMALL - {"the", "a", "my", "first", "that"} or \
                w in ("ruk", "rok") and after in ("ke", "kar", "karke") and len(ws) > i + 2:
            rest.append(i)           # "freeze the top row", "ruk ruk ke"
        elif w in ("ruk", "rok") and after == w and ws[i + 2:i + 3] == ["ke"]:
            pass
        elif _STOP.match(w):
            kind = "stop"
            leads.append(i)
        elif w in ("band", "bandh") and (after in ("hai", "hain", "tha", "thi", "the") or
                                         after and not _KAR.match(after) and before not in _WORK and i):
            rest.append(i)           # "is the shop band today"
        elif _SOFT.match(w):
            kind = "stop"
            if w in ("band", "bandh") and _KAR.match(after):
                leads.append(i)
        elif w == "leave" and after in ("a", "an", "him", "her", "them", "us", "me", "for", "at", "the") or \
                w in ("jaane", "jane", "drop") and after not in ("do", "de", "dena", "dijiye", "it", "that", "this"):
            rest.append(i)           # "leave a message for Riya"
        elif _LEAVE.match(w):
            kind = "stop"
            if w.startswith(("c", "k", "r")):
                leads.append(i)
        elif _NO.match(w):
            kind = kind or "no"
        elif _WAIT.match(w):
            kind = kind if kind == "stop" else "wait"
        elif w in _BADLY:
            judged = True
        elif before in _BADLY:
            pass                     # "wrong person", "galat file"
        elif _thing(w):
            named = named or not about
        elif i and before in ("stop", "quit", "cease", "stopping") and _ING.match(w):
            about = True             # "stop sending that to him"
        elif about or w in _SMALL or w in _WORK:
            pass
        elif _no_beside(ws, i):
            pass                     # "aage mat jao", "don't press"
        else:
            rest.append(i)
    if not kind or named:
        return ""
    if rest:
        order = ws[rest[0]] in _ORDER
        return "doubt" if leads and not order and ws[0] not in _QUESTION and len(ws) <= DOUBT_LONG and \
            (min(leads) < rest[0] or max(leads) > rest[-1]) else ""
    line = " ".join(ws)
    if _DISMISSED.search(line) and not leads:
        return "doubt"               # "enough, you can go": Claude knows the way out of control mode
    if kind == "wait" and {"all", "everything", "sab", "sabkuch"} & {*ws}:
        return "stop"
    if kind == "wait" and not _QUESTION.isdisjoint(ws):
        return ""                    # "wait, what time is it": a question, and the order goes on
    if kind == "no" and (ws[0] in _QUESTION and ws[1:2] != ["not"] or not _TALK.isdisjoint(ws)):
        return ""                    # "no, I don't think so": said to somebody
    if kind == "no" and not judged and _ONE_OF.search(_A_WHILE.sub("", line)):
        return ""
    return kind


def _no_beside(ws: list[str], i: int) -> bool:
    """A verb he doesn't want done: "mat bhej", "don't press", "bhejna mat"."""
    return bool(i and ws[i - 1] in ("mat", "don't", "dont", "not", "never") or
                i + 1 < len(ws) and ws[i + 1] == "mat")


# An order that can only open, find, show or play something: nothing in it goes out or is lost.
_HARMLESS = re.compile(r"\b(?:open|show|find|search|google|look|play|read|what|when|where|who|how|is|are|switch|go|scroll|khol\w*|"
                       r"dikha\w*|dhoo?nd\w*|khoj\w*|chala\w*|baja\w*|volume|brightness|pause|resume|minimi[sz]e|maximi[sz]e|snap|zoom)\b")
_HARM = re.compile(rf"\b(?:{control_order._SENDS}|allowed?|delete\w*|remove|erase|empty|pay\w*|buy\w*|order\w*|book\w*|submit\w*|post\w*|"
                   r"comment\w*|share\w*|transfer\w*|format|install\w*|uninstall\w*|close\w*|shut\w*|restart|reboot|cancel\w*|sign|"
                   r"log|move|rename|save\w*|overwrite|replace|accept|confirm|apply|call|hata\w*|mita\w*|kharid\w*|band)\b")


def risky(order) -> bool:
    """May this running order do something that can't be taken back? Anything but looking and playing."""
    t = " ".join(words(order))
    return bool(_HARM.search(t)) or not _HARMLESS.search(t)


# ---- a line about something else, with such a word in it ----------------------------------------

_VERBS = _set("""use type write send message mail email text reply call click press tap tick delete drag print share post upload download
install skip mute unmute watch listen book order fill select choose put take check tell ask likho likh bhejo bhej bolo bata batao banao bana karo
dabao hatao hata nikalo nikal dekho dekhao""")
_OBJ_FIRST = re.compile(r"(?:khol|chala|baja|laga|dikha|dhoo?nd|dhund|khoj|suna|likh|bhej|bata|bana|bada|badha|ghata|hata|mita|kam|zyada|jyada|band|chalu|"
                        r"shuru|minimi[sz]e|maximi[sz]e|open|close|play|pause|search|mute)\w*$")
_SPLIT = re.compile(rf"{_PARTS.pattern}|\b(?:but|lekin|and|aur|then|phir|fir)\b")
_BACK = _set("not never mat no nahi nahin don't dont")
_STATE = _set("open on running playing up maximised maximized minimised minimized visible")
_SENDING = re.compile(rf"\b(?:{control_order._SENDS})\b")
_KIN = _set("upload uploading attachment attachments file sharing message messages chat mail email whatsapp telegram outlook gmail draft recipient")
_MEDIA = re.compile(r"(?:spotify|you ?tube|netflix|prime|hotstar|music|songs?|gaan\w*|gan[ae]|videos?|movies?|films?|podcasts?|radio|playlists?|"
                    r"volume|sound|awaa?z|brightness|timers?|alarms?|stopwatch|countdown|subtitles?|captions?)$")


# What an order that can't be taken back may be working on, under another name ("the report", "the document").
_WORKED_ON = re.compile(r"(?:files?|folders?|documents?|docs?|(?:spread)?sheets?|presentation|slides?|pdfs?|photos?|pictures?|links?|updates?|"
                        r"pages?|recordings?|installs?|installation|print\w*|playing|mode)$")
_WINDOWS = re.compile(r"(?:windows?|tabs?|apps?|screens?|computer|laptop|pc|system|desktop)$")
_LOOKS = (_ORDER | _set("use listen watch mute unmute skip")) - _set("remind add create move copy paste rename save order buy book pay")


def _elsewhere(running: str, verbs, things, state: bool = False) -> bool:
    """While something runs that can't be taken back, the thing of his "stop", "don't" or "leave" must be plainly
    another one: an app, a player, a timer, or a look ("don't open Chrome"). "The transaction", "the trip",
    "the document" may be that very order in other words."""
    if not any(risky(r) for r in running.split(" . ")):          # (the orders, one behind the other)
        return True
    if verbs and set(verbs) <= _LOOKS and not any(_HARM.search(w) for w in verbs):
        return True
    closes = re.search(r"\b(?:close|shut|quit|restart|reboot|band|save|move)\w*", " ".join(words(running))) is not None
    if state and not things:
        return not closes                            # "leave that one open"
    return any(_thing(w) and not _WORKED_ON.match(w) and not (closes and _WINDOWS.match(w)) for w in things)


def orders(ws) -> bool:
    """Does this clause ask for something of its own, by its verb: first in English, last in Hindi?"""
    ws = list(ws)
    while ws and ws[0] in ("please", "now", "also", "just", "only", "ok", "okay", "hey", "ab", "bas", "bus", "instead", "ek"):
        ws = ws[1:]
    if not ws or not set(ws[:-1]).isdisjoint(_BACK - {"no"}) or ws[0] in ("told", "said"):
        return False
    if ws[0] in _ORDER or ws[0] in _VERBS and len(ws) > 1:
        return True
    if len(ws) > 2 and ws[1] in ("the", "a", "an", "my", "this", "all") and ws[0] not in _SMALL and ws[0] not in _QUESTION:
        return True                                  # "dim the screen"
    return ws[0] not in _QUESTION | {"i", "you", "it", "this", "that"} and any(
        _OBJ_FIRST.match(w) for w in ws[1:]) and re.match(
        r"(?:kar\w*|kr|do|de|dena|dijiye|na|please|jaldi|yaar|bhai|hai)$|.*[oa]$|.*iye$|.*na$|open$|close$|play$|search$|mute$", ws[-1]) is not None


def about_it(text) -> set[str]:
    """The words of the clauses with the stop, the no or the leave in them: what he takes back is named there, not in
    the new order beside it ("stop that and open Gmail")."""
    out = set()
    for part in _SPLIT.split(roman(text).replace(chr(0x2019), "'").lower()):
        ws = words(part)
        if any(w in _BACK or _STOP.match(w) or _LEAVE.match(w) or _WAIT.match(w) or _SOFT.match(w) or w in _BADLY or w == "instead" for w in ws):
            out |= set(ws)
    return out - _SMALL - {"open", "khol", "kholo", "play", "show", "search", "find"}


def beside(text, judge=None) -> str:
    """"Stop the rewrite and open Spotify": "" or what the clause before the new order says by itself ("stop",
    "no", "doubt"). Only a line that begins with it: "message Riya I'm late, don't wait" is a message."""
    if dictated(text) is not None:
        return ""
    parts = [words(p) for p in _SPLIT.split(roman(text).replace(chr(0x2019), "'").lower()) if words(p)]
    while len(parts) > 2 and all(w in _SMALL and w not in _BACK and not _LEAVE.match(w) for w in parts[0]):
        parts = parts[1:]
    if len(parts) < 2 or not any(orders(p) or judge is not None and judge(" ".join(p)) is not None for p in parts[1:]):
        return ""
    first = parts[0]
    if first[0] == "leave" and len(first) > 2 and first[1] not in ("a", "an") and (not _STATE.isdisjoint(first) or first[-3:] == ["as", "it", "is"]):
        return "doubt"                               # "leave the window open"
    if "forget" in first[1:] or "worry" in first:
        return ""
    return _read(_whole(first)).replace("wait", "") or ("doubt" if len(first) > 2 and first[0] in _BACK - {"never"} else "")


def own_order(text, running: str, judge=None) -> bool:
    """Is a line with a stop, a don't or a leave in it about other things than what runs ("stop the video and open
    Gmail", "don't open Chrome, open Edge", "bas ek email likh do")? Each such word must have a thing of its own that
    the running orders don't name, and there must be a new order beside it. In doubt: no."""
    told = dictated(text)
    if told is not None:
        return told == ""
    line = words(text)
    just = line[:1] in (["bas"], ["bus"]) and any(w not in _SMALL and not _STOP.match(w) and not _LEAVE.match(w) for w in line[1:])
    if not just and read(text) in ("stop", "no", "wait"):
        return False                                 # nothing of its own is named: "bas karo ab", not "bas ek email likh do"
    asks = lambda ws: orders(ws) or judge is not None and judge(" ".join(ws)) is not None
    now = set(words(running)) - _SMALL
    sends = _SENDING.search(" ".join(words(running))) is not None
    clauses, new, other, media = [], False, False, True
    only, acts = False, False                        # "don't close the Word window, only the Excel one"
    for part in _SPLIT.split(roman(text).replace(chr(0x2019), "'").lower()):
        ws = words(part)
        # "don't open chrome open edge": no comma was heard.
        cut = next((i for i, w in enumerate(ws) if i > 2 and w in _ORDER and ws[i - 1] not in _BACK | {"to", "the", "leave"} and
                    (ws[0] in ("don't", "dont", "stop", "leave", "cancel") or ws[:2] == ["do", "not"]) and
                    not (ws[0] == "leave" and w in _STATE)), 0)
        clauses += [ws[:cut], ws[cut:]] if cut else [ws]
    for ws in (c for c in clauses if c):
        just = ws[0] in ("bas", "bus") and len(ws) > 2
        if just:
            ws = ws[1:]
        back = [i for i, w in enumerate(ws) if w in _BACK or _STOP.match(w) or _LEAVE.match(w) or _WAIT.match(w) or
                w in ("bas", "enough", "instead", "later", "wrong", "galat", "mistake") or
                w in ("band", "bandh") and not any(_thing(x) for x in ws)]
        if not back:
            if sends and any(_SENDING.fullmatch(w) for w in ws) and not {"it", "that", "this", "ye", "isko", "usko"}.isdisjoint(ws):
                return False                         # "send it to Riya, not him"
            new = new or asks(ws)
            only = only or ws[0] in ("only", "sirf", "just") and len(ws) > 1 and now.isdisjoint(ws)
            other = other or just and asks(ws)
            media = media and any(_MEDIA.match(w) for w in ws)
            continue
        if ws[0] in ("ruk", "rok") and "ke" in ws[:3] or ws[0] == "freeze" and len(ws) > 2:
            other = new = other or _read(ws) != "stop"
            continue
        verbs = [w for w in ws if (w in _ORDER or w in _VERBS or w in _WORK) and w not in ("youtube", "google", "download")]
        things = [w for i, w in enumerate(ws) if i not in back and w not in _SMALL and w not in verbs and
                  w not in ("listening", "playing", "streaming")]
        lead = ws[back[0]]
        acts = acts or bool(verbs) and now.isdisjoint(ws)
        if new and lead == "not" and not verbs and now.isdisjoint(ws):
            other = True                             # "close the second tab, not the first"
            continue
        state = lead == "leave" and not _STATE.isdisjoint(ws[1:])
        if not _elsewhere(running, [] if state else verbs, things, state):
            return False
        if verbs and lead in _BACK and now.isdisjoint(ws) and set(verbs).isdisjoint(_WORK) and not any(_HARM.search(w) for w in verbs) and \
                {"it", "that", "this", "isko", "usko", "ye"}.isdisjoint(ws):
            other, media = True, False               # "don't listen to him, open gmail"
            continue
        if not things and not state:
            return False                             # "stop that and open Gmail"
        if any(w in now for w in things) or any(w in now and _HARM.search(w) for w in verbs):
            return False
        if sends and (not _KIN.isdisjoint(ws) and not (set(verbs) & _ORDER) or any(_SENDING.fullmatch(w) or w in _WORK for w in verbs)):
            return False                             # "stop the upload" while something is being sent
        if lead in _BACK and not verbs:
            return False                             # "not Asha, Riya"
        other = True
        media = media and any(_MEDIA.match(w) for w in things)
    if other and (new or only and acts):
        return True
    # "Stop the music" while a message goes out: a player, the sound, a timer have nothing to do with it.
    return other and media and len(clauses) == 1 and not any(_MEDIA.match(w) for w in now)


# ---- control mode itself ------------------------------------------------------------------------

_BACK_TO = _set("back return go going switch wapas vapas mode way ho hojao aa aao jao ja please karo kar again")
_LISTENS = re.compile(r"(?:listen(?:ing)?|sunn[aeo]|sunana|sunane|sunna|suno|sun)$")
_ENDS_IT = _set("stop quit end no enough don't dont not without band bandh mat chhod chhodo khatam bas need rehne")
_ABOUT_ME = _SMALL | _set("zarurat jarurat mode way normally regular us back return switch again")


def normal_again(text) -> bool:
    """"Go back to normal", "you can stop listening", "ab sunna band karo": normal, or listening, and no other
    thing in the line ("normal view", "stop listening to that playlist", "don't listen to him" are something else)."""
    if dictated(text) is not None:
        return False
    parts = [words(p) for p in _PARTS.split(str(text or "")) if words(p)]
    if not parts or any(orders(p) and "normal" not in p for p in parts[:-1]):
        return False
    ws = parts[-1]
    if len(ws) > 10 or ws[0] in _QUESTION - {"can", "could"} or not {"is", "are", "was", "it's", "its", "why", "if", "he", "she", "him", "her", "them",
                                                                "they", "raha", "rahe", "rahi", "make", "made", "keep"}.isdisjoint(ws):
        return False
    if "normal" in ws or "normally" in ws:
        rest = [w for w in ws if w not in ("normal", "normally")]
        no = {"don't", "dont", "not", "mat", "never", "no", "nahi"} & set(ws)
        return not no and all(w in _ABOUT_ME for w in rest) and not _BACK_TO.isdisjoint(rest) and \
            (not {"karo", "kar", "kardo"} & set(rest) or not {"mode", "wapas", "back"}.isdisjoint(rest))
    at = next((i for i, w in enumerate(ws) if _LISTENS.match(w)), None)
    if at is None or not all(w in _ABOUT_ME or w in _ENDS_IT for i, w in enumerate(ws) if i != at):
        return False
    if ws[at] in ("suno", "sun"):
        return "mat" in ws[max(0, at - 1):at + 2]
    before, after = ws[:at], ws[at + 1:]
    if ws[at].startswith("listen"):
        return not {"stop", "quit", "end", "no", "enough", "don't", "dont", "not", "without"}.isdisjoint(before[-4:]) and \
            not {"you're", "aren't"} & set(before) and (not after or after[0] != "to" or after[1:2] in (["me"], ["us"]))
    if "nahi" in after and any(re.match("[zj]ar", w) for w in after):
        return True                                  # "sunne ki zaroorat nahi"
    return not _ENDS_IT.isdisjoint(after) or "mat" in before[-1:]
