"""Words of a name in any script. An [a-z0-9] pattern cuts "晴天 by 周杰伦" down to "by" and
"Beyoncé" to "beyonc", and \\w splits Hindi and Tamil words at their vowel signs."""
from __future__ import annotations

import re
import unicodedata

_ASCII = re.compile(r"[a-z0-9]+")
_ASCII_QUOTE = re.compile(r"[a-z0-9']+")


def name_words(text: str, keep: str = "") -> list[str]:
    """Lower-case runs of letters, digits and vowel signs (and `keep`: "'")."""
    t = (text or "").lower()
    if t.isascii() and keep in ("", "'"):
        return (_ASCII_QUOTE if keep else _ASCII).findall(t)
    return "".join(c if c in keep or c in "\u200c\u200d" or unicodedata.category(c)[0] in "LNM"
                   else " " for c in t).split()

