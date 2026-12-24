"""Control mode: which of his orders need the stronger model from the start (owner, 23 Dec 2026: "do a mixed model of
Haiku and Sonnet"). Its one rule: plain English goes to Haiku, everything that Haiku was measured to misread goes to
Sonnet. In the paid run of 23 Dec 13 of the 14 turns that only Sonnet got right were Hindi or mixed Hindi, the last
one was a single word. This decides who is asked, never what may be done: the gate is the same for both.

What comes later in the same order (Haiku says it is unsure, a step failed, the look back finds something missing)
is `control_brain`'s: it goes on with Sonnet. Switches: route=on with up=sonnet."""
from __future__ import annotations

import re

_LETTERS = re.compile("[\u0900-\u097f\u0600-\u06ff]")
# The small words that no Hindi sentence does without, as they are written in our letters. A closed class of the
# language, none of them an English word: it tells the language of a line, not its meaning.
_SMALL = frozenset("""
hai hain tha thi hoon hun hu ho hona hoga hogi hua hui hue raha rahi rahe
ka ki ke ko se mein mai pe tak bhi hi toh na nahi nahin nai mat
yeh ye woh wo voh isko usko isse usse iska iski uska uski inko unko jo koi kuch sab saare sare saara
kya kyu kyun kyon kab kahan kaise kaisa kaisi kaun kaunsa konsa kitna kitne kitni
aur ya lekin magar phir fir abhi ab yahan wahan idhar udhar
wala wali wale waala waali waale
kar karo karna karke kardo kare karu karun karde karta karti diya dena dedo dikha dikhao dikhado laga lagao lagado
chala chalao chalu khol kholo kholdo bandh bandho band bajao baja hata hatao hatado bhej bhejo bhejdo likh likho
batao bata bolo suno sunao dekho dekh rakho rakh jao aao chalo
haan han haanji ji acha accha theek thik arre arey yaar bhai mujhe mera meri mere tera apna apni apne
gaya gaye gayi doosra doosri dusra dusri pehla pehli pahla teesra teesri agla agli pichla pichli wapas vapas ulta seedha
thoda thodi zyada jyada kam bas zara jara
""".split())
_DOUBTFUL = frozenset({"hi", "ho", "na", "se", "ya", "ye", "mai", "pe", "ab", "band", "kar", "wo", "hu", "han", "kam", "bas", "bata", "ji", "ki", "ka", "ke", "ko"})


def hindi(text) -> bool:
    """Is this line Hindi, or mixed with it? One small word that can't be English is enough, or two that might be, in a
    line without an English article."""
    t = str(text or "")
    if _LETTERS.search(t):
        return True
    words = re.findall(r"[a-z]+", t.lower())
    hits = [w for w in words if w in _SMALL]
    return any(w not in _DOUBTFUL for w in hits) or len(set(hits)) >= 2 and not {"the", "a", "an"} & set(words)


def strong(text, alt="", corrects: bool = False) -> str:
    """Why these words go to the stronger model at once; "" when Haiku gets them."""
    if hindi(text) or hindi(alt):
        return "hindi"
    if corrects:
        return "corrects"
    return "short" if len(re.findall(r"\w+", str(text or ""))) < 3 else ""
