"""Control mode: may words of a page he had read go out at once (design note)? Pure rules.

After a public page his own order is enough for the plain things ("search for that", "uska naam
search karo", "open the second one", "play it"). control_brain asks for everything else, and
after a private page always.

Known limit: words of a public page that were turned round or coded into something he did ask
for are not noticed. After a private page every word in an address that he didn't say asks.
"""
from __future__ import annotations

import re
import unicodedata
from urllib.parse import parse_qsl, urlsplit

from .hinglish import romanize

# App and site names as they are written in Hindi script. romanize alone gives "eksel", "vard".
_APPS_HI = {hi: en for en, names in {
    "excel": "एक्सेल ऐक्सेल", "word": "वर्ड", "notepad": "नोटपैड नोटपेड",
    "paint": "पेंट पेण्ट", "chrome": "क्रोम", "brave": "ब्रेव", "edge": "एज ऐज",
    "browser": "ब्राउजर", "powerpoint": "पावरपॉइंट पावरपोइंट पॉवरपॉइंट", "outlook": "आउटलुक",
    "explorer": "एक्सप्लोरर", "calculator": "कैलकुलेटर कैलकूलेटर केलकुलेटर", "teams": "टीम्स",
    "whatsapp": "व्हाट्सएप व्हाट्सऐप वॉट्सऐप वॉट्सएप वाट्सएप वाट्सऐप व्हॉट्सएप व्हॉट्सऐप",
    "youtube": "यूट्यूब युट्यूब", "gmail": "जीमेल", "google": "गूगल", "spotify": "स्पॉटिफाई स्पोटिफाई स्पॉटीफाई",
    "netflix": "नेटफ्लिक्स", "telegram": "टेलीग्राम टेलिग्राम", "facebook": "फेसबुक", "instagram": "इंस्टाग्राम",
    "discord": "डिस्कॉर्ड डिस्कोर्ड", "steam": "स्टीम", "vlc": "वीएलसी", "zoom": "जूम", "photos": "फोटोज", "settings": "सेटिंग्स",
    "amazon": "अमेजन अमेजॉन", "flipkart": "फ्लिपकार्ट", "linkedin": "लिंक्डइन", "hotstar": "हॉटस्टार",
    "calendar": "कैलेंडर", "drive": "ड्राइव"}.items() for hi in names.split()}
# The English words of his orders that decide something, as ElevenLabs writes them in Hindi script (without the
# dots under a letter): stop, leave, allow, no, save. "अलाउड" is "allowed", not "alaud".
_ENGLISH_HI = {hi: en for en, names in {
    "stop": "स्टॉप स्टाप स्टोप", "terminate": "टर्मिनेट टर्मीनेट टरमिनेट", "cancel": "कैंसल कैंसिल कैन्सल कैन्सिल केंसल",
    "wait": "वेट वैट", "leave": "लीव", "it": "इट", "exit": "एग्जिट एक्जिट एक्सिट ऐग्जिट", "quit": "क्विट",
    "control": "कंट्रोल कन्ट्रोल कंट्रॉल कण्ट्रोल", "mode": "मोड", "off": "ऑफ ऑफ़ आफ", "on": "ऑन", "close": "क्लोज क्लोज़", "normal": "नॉर्मल नार्मल",
    "allowed": "अलाउड अलाउड् अलाउडेड अलौड ऐलाउड", "allow": "अलाउ अलाव ऐलाउ", "yes": "यस येस", "no": "नो", "not": "नॉट नाट",
    "don't": "डोंट डोन्ट डोंट्", "do": "डू", "save": "सेव सेव्", "saving": "सेविंग", "without": "विदाउट विदआउट", "send": "सेंड सेन्ड", "message": "मैसेज मेसेज",
    "delete": "डिलीट डीलीट डिलिट", "undo": "अंडू अनडू", "continue": "कंटिन्यू कन्टिन्यू कंटीन्यू", "jarvis": "जार्विस जारविस", "hey": "हे",
    "tab": "टैब", "tabs": "टैब्स", "window": "विंडो विन्डो", "windows": "विंडोज", "video": "वीडियो विडियो", "song": "सॉन्ग सॉंग",
    "music": "म्यूजिक म्युजिक", "volume": "वॉल्यूम वाल्यूम वोल्यूम", "timer": "टाइमर", "alarm": "अलार्म", "reminder": "रिमाइंडर",
    "file": "फाइल फ़ाइल", "folder": "फोल्डर", "screen": "स्क्रीन", "download": "डाउनलोड", "wifi": "वाईफाई वाइफाइ वाईफाइ",
    "bluetooth": "ब्लूटूथ ब्लुटूथ", "meeting": "मीटिंग", "call": "कॉल", "page": "पेज", "playlist": "प्लेलिस्ट", "button": "बटन",
    "light": "लाइट", "game": "गेम", "mail": "मेल", "email": "ईमेल", "app": "ऐप एप"}.items()
    for hi in unicodedata.normalize("NFD", names).replace(chr(0x093c), "").split()}


def roman(text) -> str:
    """His words in our letters, with an app or site and the English of his orders by its own name: "सारे एक्सेल बंद करो" is "sare excel
    band karo"."""
    def word(m):
        plain = unicodedata.normalize("NFD", m[0]).replace(chr(0x093c), "")      # without the dots
        return _APPS_HI.get(plain) or _ENGLISH_HI.get(plain, m[0])
    return romanize(re.sub("[\u0900-\u0963\u0970-\u097f]+", word, str(text or "")))


# What each kind of order may use. The verbs are stems of the act itself, in English and Hindi;
# an order that none of them fits is asked about, never guessed.
_ACTS = (
    (r"search\w*|find|google|khoj\w*|dhoo?nd\w*|dhu+nd\w*", "search web_search youtube_search open browser type_text"),
    (r"look(?= (?:\w+ ){0,2}up)", "search web_search youtube_search open browser type_text"),
    (r"open|visit|launch|khol\w*|(?:go|take)(?= (?:\w+ )?to)",
     "open open_place browser netflix_open youtube_play play"),
    (r"play|watch|listen|start|chala\w*|baja\w*|laga\w*|suna\w*",
     "play youtube_play spotify_play netflix_open youtube_search open browser"),
    (r"translate|anuvaad|anuvad|tarjuma", "search web_search open browser type_text"),
)
_ACTS = tuple((re.compile(rf"(?<!\w)(?:{p})(?!\w)"), frozenset(t.split())) for p, t in _ACTS)
PLAIN = frozenset().union(*(t for _, t in _ACTS))
_CLAUSE = re.compile(r"[,.;:!?\n]+|\b(?:and|but|then|just|aur|phir|lekin)\b")
# Before a verb these make it a thing ("what did the search say", "is it open") ...
_THING = re.compile(r"\b(?:the|a|an|this|that|these|those|my|your|his|her|its|is|are|was|were)(?: it)? $")
# ... and these in the same clause take it back ("don't open it", "mat kholo", "search mat karo").
_NOT = re.compile(r"\b(?:don|dont|not|never|didn|didnt|did|without|mat|nahi|nahin)\b")


_MORE = re.compile(
    r"\b(?:on|in|to|at) (?:youtube|google|wikipedia|spotify)\b|\b(?:youtube|google|wikipedia|spotify) (?:pe|par|per|mein|me|it|that|this)\b|"
    r"\b(?:show|open|find|get|see|give|dikha\w*|dekh\w*|chahiye|kholo?)\b.{0,30}\b(?:videos?|photos?|pictures?|pics?|images?|trailer|songs?|"
    r"hotels?|options?|reviews?|tickets?|flights?|trains?|restaurants?)\b|"
    r"\b(?:videos?|photos?|pictures?|images?|trailer|songs?|hotels?|tickets?|reviews?)\b.{0,20}\b(?:dikha\w*|dekh\w*|chahiye|kholo?)\b|"
    r"\b(?:more|details) (?:about|on|of) |\btell me more\b|\baur (?:bata\w*|jaan\w*|kuch\w*)\b|"
    r"\bwhen (?:is|are|does|do)\b.{0,20}\bnext\b")


def wants_more(text: str) -> bool:
    """Does he want more of what he just read about than the page has ("show me a video of it", "when is the
    next one")?"""
    t = " ".join(str(text or "").lower().split())
    return _MORE.search(t) is not None and not re.search(r"\b(?:don't|dont|do not|not|never|mat|nahi)\b", t)


def orders(words: str, tool: str) -> bool:
    """Do his words order a step that `tool` is a plain way to do?"""
    for clause in _CLAUSE.split(roman(words).lower()):
        c = " ".join(re.findall(r"\w+", clause))
        if _NOT.search(c):
            continue
        for p, tools in _ACTS:
            if tool in tools and any(not _THING.search(c[:m.start()]) or c[m.end():].startswith(" for ")
                                     for m in p.finditer(c)):
                return True
    return False


# He wants to see on a map where something is, or how to get there. Not the map that is in the text itself.
_MAP = re.compile(r"\b(?:on|in|into|at|through|via|with|open|using|check|use)(?: (?:the|a|my|google|apple))* maps?\b|\bgoogle maps?\b|"
                  r"\bmaps? (?:pe|par|per|mein|men|me|main|khol\w*|dikh\w*|la?ga\w*|se)\b|"
                  r"\bmap (?:it|that|this|them)\b|\b(?:directions|navigate|navigation|rasta|raasta|raste)\b|"
                  r"\broutes? (?:to|there|for|bata\w*|dikh\w*|nika\w*)\b")
# ... or he asks for the way or the distance to a place that was just talked about.
_SPOT = (r"(?:there|(?:to |at )?(?:that|this|the|those) (?:\w+ )?(?:one|place|spot|shop|store|stall|cafe|restaurant|hotel|clinic|hospital|"
         r"school|college|museum|market|temple|park|station|office|address|venue|dhaba))")
_WAY = re.compile(
    rf"\b(?:how|way|metro|bus|train|cab|auto|road|walk)\b.*\b(?:get|reach|go|come|travel|walk|drive)(?: to)? {_SPOT}(?: from\b.*| by\b.*|$)|"
    rf"\btake me {_SPOT}$|\bhow (?:far|long)\b.*(?:\bfrom here\b|{_SPOT}$)|"
    rf"\b(?:where|whereabouts)(?:s| is| are)? {_SPOT}$|\bwhere (?:this|that|it) is$|"
    r"\b(?:wah?an?|waha|udhar|us|uss|is|ye|yeh|wo|woh|tak)\b.*\bkaise (?:ja\w*|pah?u?n?ch\w*|poh?u?nch\w*|a[au]\w*)\b|"
    r"\bkitn[aie] d(?:oo|u)r\b|\b(?:ye|yeh|wo|woh|jagah|dukaa?n)\b.*\b(?:kaha?n?|kidhar)(?: (?:pe|par|pad\w*))+(?: hai)?$")
_MAP_ITSELF = re.compile(r"\b(?:legend|treasure|site map|sitemap|road ?map|mind ?map)\b|^(?:what|whats|who|why|read|explain|"
                         r"summari[sz]e|translate)\b(?!.*\b(?:way|far|long|directions|route)\b)")
_TO_MAPS = re.compile(r"(?:https?://)?(?:maps\.google\.(?:com|co\.in)|(?:www\.)?google\.(?:com|co\.in)/maps)(?:[/?].*)?", re.I)


def maps(words: str) -> bool:
    """Does he order a map of the place, or the way there?"""
    for clause in _CLAUSE.split(roman(words).lower().replace("'", "")):
        c = " ".join(re.findall(r"\w+", clause))
        if (_MAP.search(c) or _WAY.search(c)) and not _NOT.search(c) and not _MAP_ITSELF.search(c):
            return True
    return False


# Words that ask for a place or a way in any sentence. They only bear out what Claude says he asked (`where` of
# search): what he means is Claude's to tell, but a page can't have Claude say it after "what does it say".
_WHERE = re.compile(r"\b(?:where\w*|kaha+n?|kidhar|kis taraf|how|kaise|there|wah?a+n?|udhar|way|r[a]+sta|route|directions?|reach|pah?u?n?ch\w*|"
                    r"far|near\w*|close|d[ou]+r|distance|area|address|location|located|place|jagah|take me|le cha?l\w*|navigate)\b")


def asks_place(words: str) -> bool:
    low = roman(words).lower()
    return bool(_WHERE.search(low)) and not _NOT.search(low) and not _MAP_ITSELF.search(low)


def to_maps(place) -> bool:
    """Is this Google Maps, as the name of a site to search or as an address?"""
    p = " ".join(str(place or "").lower().split())
    return p in ("maps", "map", "google maps", "google map") or bool(_TO_MAPS.fullmatch(p))


# What else his words may order: the small steps on this PC, by the thing or the act they name.
_DOES = tuple((re.compile(rf"(?<!\w)(?:{p})(?!\w)"), frozenset(t.split())) for p, t in (
    (r"timers?|alarms?|remind\w*|reminders?|stopwatch|yaad (?:dila|kar)\w*|\w+ (?:min|mins|minutes?|hours?|ghant\w+) (?:ka|ke)", "timer"),
    (r"volume|awaa?z|loud\w*|quiet\w*|soft\w*|mute|unmute|sound", "volume"),
    (r"play|pause|resume|unpause|skip|music|songs?|gaa?n[ae]|chala\w*|baja\w*|rok\w*", "media play go_to_time"),
    (r"notes?|note down|write down|jot\w*|likh (?:le|lo|ke rakh)\w*|yaad rakh\w*|remember", "note remember mark"),
    (r"(?:to|on) the (?:left|right|other)|side ?by ?side|half|full ?screen|minimi[sz]\w*|maximi[sz]\w*|move|shift|resize|"
     r"hata\w*|(?:next|other|second|first|dusr\w+) screen", "arrange slide"),
    (r"scroll\w*|next page|agl[aei] page|(?:go|jump|skip) (?:to|ahead|back)", "next_page go_to_time scroll"),
    (r"find|where|dhoo?nd\w*|files?|folders?", "find_files list_open"),
    (r"undo|put (?:it|that) back|take (?:it|that) back|wapas kar\w*", "undo reopen"),
    (r"reopen|bring (?:\w+ )?back|wapas khol\w*", "reopen"),
    (r"rename|naam (?:badal|rakh)\w*|call it", "rename_file"),
    (r"e?-?mails?|reply|draft|compose|jawab", "email_draft"),
    (r"tasks?|to ?do", "add_task"),
    (r"cells?|formulas?|sheet|row|column", "cells")))


def does(words: str, tool: str) -> bool:
    """The same as orders, for the small steps that stay on this PC."""
    for clause in _CLAUSE.split(roman(words).lower().replace("'", "")):
        c = " ".join(re.findall(r"\w+", clause))
        if not _NOT.search(c) and any(tool in tools and p.search(c) for p, tools in _DOES):
            return True
    return orders(words, tool)


_LINK = re.compile(r"(?:https?://)?(?:[\w-]+\.)+[a-z]{2,}(?::\d+)?(?:[/?#][^\s\"'<>]*)?", re.I)


def _same(address: str) -> str:
    a = re.sub(r"^https?://", "", str(address or "").strip(), flags=re.I).rstrip("/.,;:!)]")
    host, cut, rest = re.match(r"([^/?#]*)([/?#]?)(.*)", a, re.S).groups()
    return re.sub(r"^www\.", "", host.lower()) + cut + rest


def links(text: str) -> set[str]:
    """The addresses that stand in the text of a page."""
    return {_same(m) for m in _LINK.findall(str(text or ""))}


def ordinary(address: str) -> bool:
    """A search page Jarvis knows, with nothing in it but the search."""
    from .tools import SEARCH_URLS, SITE_SEARCH
    a = str(address or "").strip()
    try:
        u = urlsplit(a if "://" in a else "https://" + a)
        host, port = (u.hostname or "").removeprefix("www."), u.port
    except ValueError:
        return False
    if u.scheme.lower() != "https" or port not in (None, 443) or "@" in u.netloc:
        return False
    if host == "translate.google.com":
        return u.path in ("", "/") and not u.fragment
    for form in (*SEARCH_URLS.values(), *SITE_SEARCH.values()):
        f = urlsplit(form)
        if host != (f.hostname or "").removeprefix("www."):
            continue
        keys = {k for k, _ in parse_qsl(f.query)}
        if keys and u.path.rstrip("/") == f.path.rstrip("/") and not u.fragment and \
                {k for k, _ in parse_qsl(u.query, keep_blank_values=True)} == keys:
            return True
        if not keys and re.fullmatch(re.escape(form).replace(r"\{\}", r"[^/?#]+"),
                                     "https://" + a.split("://")[-1], re.I):
            return True
    return False


def _well_known(host: str) -> bool:
    """A site that Jarvis itself knows, by its whole address (jarvis.sites and the search pages)."""
    from .sites import SITES
    from .tools import SITE_SEARCH
    return host in {(urlsplit(u).hostname or "").removeprefix("www.") for u in SITE_SEARCH.values()} or \
        any(re.fullmatch(s.url, host) for s in SITES)


def his_site(address: str, his: list[str], page: set[str], seen: set[str]) -> bool:
    """The front page of a site that he named himself: its name is exactly what he said ("indigo", "hdfc bank"), or
    Jarvis knows the site and he named it. "hdfcbankpin" after "hdfc bank" is somebody else's: he is asked, and
    sees the address. his: his words, one string for each hearing. No page wrote it, and nothing hangs on it."""
    m = re.fullmatch(r"(?:https?://)?(?:www\.)?([a-z]+)((?:\.(?:co|com|org|net|ac|edu|gov))?\.[a-z]{2,4})/?", str(address or "").strip().lower())
    if m is None or m[1] in page or any(re.split(r"[/?#:]", s)[0] == m[1] + m[2] for s in seen):
        return False
    said = [re.findall(r"\w+", roman(h).lower()) for h in his]
    if len(m[1]) >= 4 and any("".join(ws[i:j]) == m[1] for ws in said for i in range(len(ws)) for j in range(i + 1, min(i + 5, len(ws) + 1))):
        return True
    return _well_known(m[1] + m[2]) and any(len(w) >= 4 and w in m[1] for ws in said for w in ws)


def near_site(address: str, his: list[str], page: set[str]) -> bool:
    """The front page of a site whose name is his word with at most three letters around it ("indigo": goindigo.in): three
    letters tell nobody anything, so a plain yes to the address is enough."""
    m = re.fullmatch(r"(?:https?://)?(?:www\.)?([a-z]+)((?:\.(?:co|com|org|net|ac|edu|gov))?\.[a-z]{2,4})/?", str(address or "").strip().lower())
    return m is not None and m[1] not in page and any(
        len(w) >= 4 and w in m[1] and len(m[1]) - len(w) <= 3 for h in his for w in re.findall(r"\w+", roman(h).lower()))


def known(address: str, seen: set[str]) -> bool:
    return _same(address) in seen or ordinary(address)


# ---- a no, and what turns a sentence round -----------------------------------------------------

_SHORT = (("won't|wont", "will not"), ("can't|cant|cannot", "can not"), ("shan't", "shall not"),
          ("ain't|aint", "is not"), ("(do|does|did|is|are|was|were|has|have|had|would|could|should|must|need|might)n'?t", r"\1 not"),
          ("i'm", "i am"), ("(it|he|she|that|what|who|where|there|here|how|when)'s", r"\1 is"), ("let's", "let us"),
          ("(\\w+)'re", r"\1 are"), ("(\\w+)'ll", r"\1 will"), ("(\\w+)'ve", r"\1 have"), ("(\\w+)'d", r"\1 would"))
_SHORT = tuple((re.compile(rf"(?<!\w)(?:{a})(?!\w)"), b) for a, b in _SHORT)


def in_full(text) -> list[str]:
    """The words of it, small letters, with "can't" as "can not" and "I'll" as "I will"."""
    t = re.sub(r"(?<=[a-z])(?=[A-Z])", " ", roman(text)).lower().replace(chr(0x2019), "'").replace("_", " ")
    for a, b in _SHORT:
        t = a.sub(b, t)
    return re.findall(r"\w+", t)


# Not now, not this, not at all: in an answer to a question any of them is no yes.
NOES = frozenset("""no not nope nah never nahi nahin nai naa mat stop cancel wait hold ruk ruko rukja rukna ruki without terminate
leave leaving later rehne rehnede chhod chhodo chod chodo forget skip drop abort hang undo instead except unless nothing none
nobody neither nor hardly baad bas""".split())
_DULL = frozenset("""it that this them these those him her me you us i the a an to for of in on at with is am are was be do does did
will would please now just and ko ka ki ke ye yeh wo woh usko isko na hai""".split())


def refused(answer: str, line: str) -> bool:
    """Is there a no in his answer to the question `line`? One that he only reads out counts as none: the
    line has it too, and he says it with the words that stand around it there ("not coming", "don't save",
    "wait for me"), and not as a no to what the line itself would do ("do not send it")."""
    ws, whole = in_full(answer), in_full(line)
    parts = [p for p in [in_full(q) for q in re.findall(r'"([^"]*)"', line)] if p] or [whole]
    for i, w in enumerate(ws):
        if w not in NOES:
            continue
        verb = next((x for x in ws[i + 1:] if x not in _DULL and x not in NOES), "")
        if verb and verb == (whole or [""])[0]:
            return True                          # "do not send": Send is what it would do
        if not any(_read_out(ws, i, p) for p in parts):
            return True
    return False


def _read_out(ws: list[str], at: int, part: list[str]) -> bool:
    """Does the run of his words around this one stand in the line, with a word that says something in it,
    or as all of it, and does he not go on with words of his own ("cancel that")?"""
    for j, w in enumerate(part):
        if w != ws[at]:
            continue
        a = b = 0
        while a < min(at, j) and ws[at - a - 1] == part[j - a - 1]:
            a += 1
        while at + b + 1 < len(ws) and j + b + 1 < len(part) and ws[at + b + 1] == part[j + b + 1]:
            b += 1
        run = part[j - a:j + b + 1]
        if a + b and (len(run) == len(part) or any(x not in _DULL and x not in NOES for x in run)):
            return True
    return False


# ---- what a site is called -------------------------------------------------------------------

# Endings that every shop here has, so that nobody says them. Any other one belongs to the name.
_PLAIN_END = re.compile(r"\.(?:com|in|(?:co|net|org|gov|ac|nic|bank)\.in)$")
_TENANT = frozenset("sites docs forms script".split())       # pages that anybody can put there


def site_words(place: str) -> tuple[str, ...]:
    """What he has to say for this web address: the name that somebody owns. "in.bookmyshow.com" is
    bookmyshow, "myntra.evil.com" is evil, "myntra-pay.shop" is myntra pay shop. () when it is no address."""
    host = re.sub(r"^https?://|/.*$|:\d+$", "", str(place or "").strip().lower()).rstrip(".")
    if not re.fullmatch(r"[^\s.]+(?:\.[^\s.]+)+", host):
        return ()
    parts = host.split(".")
    end = _PLAIN_END.search(host)
    own = parts[:-end[0].count(".")][-1:] if end else parts[-2:]
    if len(parts) > 2 and parts[0] in _TENANT:
        own = parts[:1] + own
    return tuple(w for x in own for w in re.split(r"[-_]+", x) if w)
