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


# ---- what a site is called -------------------------------------------------------------------


