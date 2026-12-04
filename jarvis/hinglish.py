"""Hindi script -> the everyday Roman spelling ("केसरिया" -> "kesariya", "सीधे मौत" ->
"sidhe maut").

Why (design note: "Can we do something about Hindi words (romanised)? ... Seedhe
Maut, it couldn't figure out"): the English speech-to-text turns Hindi / Punjabi titles
into English-looking nonsense ("Play Kesariya by Arijit Singh" -> "Click here, search.").
Whisper in Hindi mode keeps the sounds ("लेके सर्या बारे जीट सेंग"). The AI reads that
hearing; this spelling of it lets Jarvis's own checks (does the search name something
the user said?) see the words too. It's a simple sound-for-sound mapping, Hinglish
style (ी -> i, ा -> a), dropping the silent "a" at the end of words.
"""
from __future__ import annotations

import re

VOWELS = {"अ": "a", "आ": "a", "इ": "i", "ई": "i", "उ": "u", "ऊ": "u", "ऋ": "ri", "ए": "e",
          "ऐ": "ai", "ओ": "o", "औ": "au", "ऑ": "o", "ॲ": "e"}
SIGNS = {"ा": "a", "ि": "i", "ी": "i", "ु": "u", "ू": "u", "ृ": "ri", "े": "e", "ै": "ai",
         "ो": "o", "ौ": "au", "ॉ": "o", "ॅ": "e"}
CONSONANTS = {"क": "k", "ख": "kh", "ग": "g", "घ": "gh", "ङ": "n", "च": "ch", "छ": "chh",
              "ज": "j", "झ": "jh", "ञ": "n", "ट": "t", "ठ": "th", "ड": "d", "ढ": "dh",
              "ण": "n", "त": "t", "थ": "th", "द": "d", "ध": "dh", "न": "n", "प": "p",
              "फ": "ph", "ब": "b", "भ": "bh", "म": "m", "य": "y", "र": "r", "ल": "l",
              "व": "v", "श": "sh", "ष": "sh", "स": "s", "ह": "h", "ळ": "l",
              "क़": "q", "ख़": "kh", "ग़": "g", "ज़": "z", "ड़": "d", "ढ़": "rh", "फ़": "f"}
NUKTA = "़"
NASAL = {"ं": "n", "ँ": "n", "ः": "h"}
VIRAMA = "्"
DIGITS = {chr(0x0966 + i): str(i) for i in range(10)}
DEVANAGARI = re.compile(r"[ऀ-ॿ]")


def has_hindi(text: str) -> bool:
    return bool(DEVANAGARI.search(text or ""))


def _word(w: str) -> str:
    out: list[str] = []
    i, n = 0, len(w)
    while i < n:
        ch = w[i]
        if i + 1 < n and w[i + 1] == NUKTA and ch + NUKTA in CONSONANTS:
            ch, i = ch + NUKTA, i + 1
        if ch in CONSONANTS:
            out.append(CONSONANTS[ch])
            nxt = w[i + 1] if i + 1 < n else ""
            if nxt in SIGNS:
                out.append(SIGNS[nxt])
                i += 1
            elif nxt == VIRAMA:
                i += 1
            else:
                out.append("a")                       # the inherent vowel
        elif ch in VOWELS:
            out.append(VOWELS[ch])
        elif ch in NASAL:
            out.append(NASAL[ch])
        elif ch in DIGITS:
            out.append(DIGITS[ch])
        elif ch == NUKTA or ch == VIRAMA:
            pass
        else:
            out.append(ch)
        i += 1
    s = "".join(out)
    # Hindi drops the inherent "a" at the end of a word: "maut", not "mauta". Keep it
    # after a consonant cluster's last sound only when the word is that one syllable.
    if len(s) > 2 and s.endswith("a") and w and w[-1] in CONSONANTS:
        s = s[:-1]
    return s


def romanize(text: str) -> str:
    """Devanagari words to Roman letters; anything else is left as it is."""
    return re.sub(r"[ऀ-ॿ]+", lambda m: _word(m.group(0)), text or "")
