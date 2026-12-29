"""Control mode: which kind of step a click, a key or some text is (owner's message 334).

A   at once: ordinary, or easy to take back. of() gives None for it.
B   waits for his "allowed": hard to take back, or it reaches other people, money or safety.
C   only he can do it (a CAPTCHA here; password and code boxes are told by their box).

Pure: no Windows, no clicks. Words on the page can make a step B, never A. On a chat, mail,
account or money page (care_of) a button is A only when its words are known to be harmless, or when
it is a link that only opens another page; on a money page all but looking is money. Labels are
read as clean() makes them: look-alike letters, symbols and Hindi in either script. On a store's
pages only words of buying, an account or an address wait. Normal Jarvis doesn't use this file; its
own rules stay in jarvis/agent.py and jarvis/labels.py.
"""
from __future__ import annotations

import re
from dataclasses import dataclass

from . import agent
from .hinglish import romanize

_TERMINAL = re.compile(
    r"^(?:cmd|powershell(?:_ise)?|pwsh|conhost|openconsole|wt|bash|zsh|sh|wsl|ubuntu\w*|debian|"
    r"kali|mintty|git-(?:bash|cmd)|putty\w*|kitty\w*|plink|ssh|telnet|alacritty|hyper|tabby|warp|"
    r"rio|contour|extraterm|mobaxterm\w*|securecrt|xshell\w*|terminus|termius|fluent.*|cmder|"
    r"ghostty|.*(?:term|terminal|conemu\w*|console|shell)(?:[-_ ]?gui)?(?:32|64)?)\.exe$", re.I)


def terminal(exe: str) -> bool:
    """A window where Enter runs what stands there."""
    return _TERMINAL.match(exe or "") is not None


# ---- what a page is about ----------------------------------------------------------------------

_MONEY_SITES = (
    *(h for h in agent.BLOCK_HOSTS if re.search(r"pay|stripe", h)), "indmoney.com", "dhan.co",
    "fyers.in", "etmoney.com", "kuvera.in", "icicidirect.com", "hdfcsec.com", "sharekhan.com",
    "motilaloswal.com", "paytmmoney.com", "smallcase.com", "nseindia.com", "bseindia.com",
    "camsonline.com", "kfintech.com", "mfcentral.com", "robinhood.com", "etrade.com", "schwab.com",
    "fidelity.com", "vanguard.com", "interactivebrokers.com", "ibkr.com", "chase.com",
    "citi.com", "hsbc.com", "hsbc.co.in", "sc.com", "americanexpress.com", "kraken.com",
    "coinswitch.co", "venmo.com", "cash.app", "billdesk.com", "payu.in", "cashfree.com",
    "ccavenue.com", "juspay.in", "freecharge.in", "sbicard.com", "bajajfinserv.in", "licindia.in")
_MONEY_EXE = re.compile(r"bank|paytm|phonepe|gpay|zerodha|kite|groww|upstox|metatrader|terminal64|"
                        r"binance|coinbase|paypal|wallet|exodus|ledger|electrum|tws", re.I)
_CHATS = re.compile(
    r"^messages\.google\.com$|^messages\.android\.com$|(?:^|\.)(?:arattai\.in|"
    r"web\.whatsapp\.com|web\.skype\.com|element\.io|viber\.com|line\.me|wechat\.com|signal\.org|"
    r"mattermost\.com|zulipchat\.com|rocket\.chat|webex\.com)$|^(?:web|chat|messages?|messenger)\."
    r"(?!openai|gpt|deepseek|mistral|qwen)", re.I)
_MAILS = re.compile(r"^(?:mail|webmail|email|outlook|roundcube|owa)\.|(?:^|\.)(?:tutanota\.com|"
                    r"tuta\.com|fastmail\.com|hey\.com)$", re.I)


def page_of(page: str, host: str) -> str:
    """agent.classify's kind of page, with the chat and mail sites that its list leaves out."""
    if page != "ok" or not host:
        return page
    return "chat" if _CHATS.search(host) else "look" if _MAILS.search(host) else page


@dataclass(frozen=True)
class Risk:
    kind: str                      # "B" or "C"
    what: str                      # send, post, call, pay, delete, cancel, security, access ...
    money: bool = False
    for_good: bool = False
    why: str = ""                  # the words on the page that say so, when the name doesn't


# What stands on a button without words, by its symbol.
_SYMBOLS = {" send ": "\u27a4\u27a2\u27a3\u2708\U0001f4e4\U0001f4e8\U0001f6e9",
            " delete ": "\U0001f5d1\U0001f6ae", " pay ": "\U0001f4b3\U0001f4b8\U0001f4b0",
            " call ": "\U0001f4de\U0001f4f1\u260e\u2706", " video call ": "\U0001f4f9",
            " close ": "\u00d7\u2715\u2716\u2717\u2573\u274c\U0001f5d9",
            " menu ": "\u22ee\u22ef\u2630\u2261\u2026\u2699",
            " back ": "\u2039\u00ab\u2190\u25c0\u276e", " next ": "\u203a\u00bb\u2192\u276f",
            " search ": "\U0001f50d\U0001f50e", " play ": "\u25b6\u25b7"}
_SIGN = {ord(c): w for w, cs in _SYMBOLS.items() for c in cs}


def clean(text: str) -> str:
    """A label as the rules read it: look-alike and hidden letters, symbols and Devanagari as
    plain Roman letters."""
    t = str(text or "").replace("\u2026", "...").translate(_SIGN)
    t = {"+": "plus", "\uff0b": "plus", "-": "minus", "\u2212": "minus"}.get(t.strip(), t)
    return " ".join(romanize(agent._plain(t)).split())


_DRAFTS = re.compile(r"^\W*(?:reply|reply all|reply to all|forward|compose|new (?:mail|message|"
                     r"email))\W*$", re.I)


# ---- is the whole label known? ------------------------------------------------------------------
# A label is harmless only when every word of it is known to be ("Cast your vote" begins like the
# player's "Cast"). The lists above say how such a label begins; these, what may follow.


# ---- a button nobody knows waits ---------------------------------------------------------------
# A press goes at once when his order asks for it (`ordered`), or when it is known here to do
# nothing that matters (`_known`). A list of bad words always misses one, so what neither knows
# waits (the coordinator's rule after the second safety review, 22 Dec 2026).


# ---- a shop's filters, tick boxes, and things to press that are no buttons ----------------------


# ---- what the box tells him, read from the live page -------------------------------------------

_CUR = r"(?:\u20b9|rs\.?|inr|us\$|\$|\u20ac|\u00a3|usd|eur|gbp|aed)"
_AMOUNT = re.compile(rf"(?<![\w]){_CUR}\s?\d[\d,]*(?:\.\d{{1,2}})?(?:\s?/-)?|"
                     r"\b\d[\d,]*(?:\.\d{1,2})?\s?(?:/-|[\u20b9\u20ac\u00a3]|(?:rupees|"
                     r"rupa(?:y|iy)e|rs|inr|usd|eur|euros?|gbp|pounds|aed|dollars|"
                     r"\u0930\u0941\u092a\u092f\u0947|\u0930\u0941\u092a\u090f|"
                     r"\u0930\u0941\.?)(?!\w))",
                     re.I)


def amounts(texts) -> list[str]:
    return list(dict.fromkeys(" ".join(m[0].split()) for t in texts
                              for m in _AMOUNT.finditer(str(t or ""))))


# ---- Excel ---------------------------------------------------------------------------------
