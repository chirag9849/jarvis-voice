"""Window and tab titles without codes, passwords, card and account numbers.

A title is words from outside: "482913 is your code - Gmail", a chat's last message. Wherever one
leaves the PC (to Claude) or is written down (the log, data/), it goes through `shown()` first.
Matching his words to a window stays on the real title, on the PC.

- `shown(title, app="", url="")`: one title. In mail, chats, SMS, notifications and sign-in pages
  any lone short number, or mix of capitals and digits, is hidden unless its shape or the words
  beside it say what it is; elsewhere only what is called a code, a password, a card or an account.
  A title with nothing to hide comes back unchanged, to the letter. Cut it after this, never before.
- `line(text)`: a line of Jarvis's own that may hold a title ("Closed the ... tab").
- `said(value)`: his own words, or a whole row of the command log, without the codes, PINs,
  passwords, card and account numbers he said; `secret(text, name)`: is there one in it;
  `hid(row)`: was one taken out; `Lines`: the same for the lines of jarvis.log.
- `Hide`, `mask()`: the rule itself, for any text. It is control mode's own (jarvis.control_see on
  the branch claude/control-brain, commit ee30c49), word for word, so that there is one rule in one
  place: control_see is to import these two from here. Change the rule here, not in a copy.

Standard library only, and nothing from Jarvis, so every module can import it.
"""
from __future__ import annotations

import copy
import logging
import re
import time
from functools import lru_cache

from . import whichbrowser

log = logging.getLogger("jarvis.titlemask")

GONE = "(title hidden)"                    # in place of a title that could not be looked through

# ---- which titles are words of a message ---------------------------------------------------------

_APPS = re.compile(
    r"outlook|^olk\.|hxmail|mailspring|mailclient|thunderbird|whatsapp|telegram|signal|discord|slack|teams|"
    r"messenger|instagram|^(?:phoneexperiencehost|yourphone|viber|skype|wechat|weixin|line|arattai|element|"
    r"beeper|zoho cliq|cliq|franz|ferdium|rambox|caprine|unigram|zoom|shellexperiencehost)\.", re.I)
# Programs whose windows are pages or other apps: there the title says what it is.
_HOSTS = re.compile(r"^(?:brave|chrome|msedge|firefox|opera|vivaldi|librewolf|waterfox|applicationframehost)(?:\.exe)?$", re.I)
_TITLES = re.compile(
    r"\b(?:g?mail|e-?mails?|inbox|outlook|whatsapp|messenger|slack|discord|teams|telegram|instagram|signal|skype|"
    r"messages?|messaging|sms|chats?|direct|dms?|notifications?|sign(?:ing)?[- ]?in|log(?:ging)?[- ]?in|"
    r"verif(?:y|ying|ication)|authenticat\w+|two[- ](?:step|factor)|2fa|otp)\b", re.I)
# An address (its host and the start of its path), or a site's key in jarvis.sites.
_SITES = re.compile(
    r"(?:^|[/.])(?:g?mail|outlook|whatsapp|telegram|discord|slack|teams|messenger|messages?|messaging|inbox|signal|"
    r"proton|fastmail|chats?|direct|dms?|instagram_dm|accounts?|log-?in|sign-?in|auth|sso|otp|2fa|verify)(?:[./?#]|$)", re.I)
_NOTICE = re.compile(r"^(?:new )?notifications?\b", re.I)     # Windows' own, whichever program shows it
_VIDEO = re.compile(r"\s-\sYouTube(?:\s+[-\u2013\u2014]\s.*)?$|^Netflix\b")
_VIDEO_SITES = re.compile(r"^(?:youtube|netflix|prime|hotstar|jiocinema|appletv)$|"
                          r"^https?://(?:www\.|m\.)?(?:youtube|netflix|primevideo|hotstar)\.com(?:[/?#]|$)", re.I)


def _message(title: str, app: str, url: str) -> bool:
    if _APPS.search(app) or _NOTICE.match(title):
        return True
    if app and not _HOSTS.match(app) and app.lower() != whichbrowser.exe():
        return False                       # "Letter to the teams 2027.docx - Word"
    if url:
        if _VIDEO_SITES.match(url):
            return False
        at = re.sub(r"^[a-z][a-z0-9+.-]*://", "", re.split(r"[?#]", url)[0], flags=re.I)
        if _SITES.search("/".join(at.split("/")[:3])):
            return True
    return not _VIDEO.search(title) and bool(_TITLES.search(title))


@lru_cache(maxsize=4000)
def _safe(text: str, inbox: bool) -> str:
    out = mask(text, inbox=inbox)
    plain = text if text.isascii() else _ODD_AT.sub(lambda m: m.group().translate(_ODD), text)
    return text if out == plain else out.replace(UNKNOWN, "[number hidden]")


def shown(title: str | None, app: str = "", url: str = "") -> str:
    """The title as it may leave the PC or be written down. app: its program ("brave.exe");
    url: the page's address or its key in jarvis.sites. GONE when the check itself fails."""
    if not title:
        return ""
    try:
        title = str(title)
        return _safe(title, _message(title, str(app or ""), str(url or "")))
    except Exception as e:                 # never its words: they may be the secret
        log.warning("titlemask: a title could not be looked through (%s)", type(e).__name__)
        return GONE


def line(text: str | None) -> str:
    """The same of one of Jarvis's own lines, which may name a tab or window."""
    return shown(text, "jarvis")


# ---- secrets taken out of a text ----------------------------------------------------------------
# A number or word is a secret by the secret word near it: on either side, in the next line, or in
# the same column of a table. What stands beside an amount, a date, a phone or an order number
# word is not (_KEEP).

_HI = {"otp": "\u0913\\.? ?\u091f\u0940\\.? ?\u092a\u0940", "code": "\u0915\u094b\u0921",
       "pin": "\u092a\u093f\u0928", "is": "\u0939\u0948",
       "password": "\u092a\u093e\u0938\u0935\u0930\u094d\u0921|\u092a\u093e\u0938\u0915\u094b\u0921",
       "account": "\u0916\u093e\u0924\u093e|\u0916\u093e\u0924\u0947|\u0905\u0915\u093e\u0909\u0902\u091f",
       "cvv": "\u0938\u0940\u0935\u0940\u0935\u0940", "your": "\u0906\u092a\u0915\u093e|\u092e\u0947\u0930\u093e",
       "card": "\u0915\u093e\u0930\u094d\u0921"}
_BACKUP = (r"\b(?:backup|recovery|scratch|emergency|rescue) (?:codes?|keys?)\b|"
           r"\b(?:2fa|two[- ]factor) (?:recovery|backup)\b|"
           r"\u092c\u0948\u0915\u0905\u092a \u0915\u094b\u0921")
_CUE = (r"\botp\b|\bone[- ]time (?:password|passcode|code|pin)\b|\b(?:verification|security|log ?in|"
        r"sign[- ]?in|access|confirmation|authentication|authenticator|activation|reset|unlock|"
        r"pairing) (?:code|pin)\b|\bpasscode\b|"
        r"\b(?:2fa|two[- ]factor|two[- ]step|authenticator)\b|\b(?:m|t)[- ]?pin\b|\b(?:upi|atm|card|login|sim|debit|credit) "
        r"pin\b|\bcvv2?\b|\bcvc2?\b|"
        rf"{_HI['otp']}|{_HI['cvv']}|{_BACKUP}")
_OTHER_CODE = (r"(?:pin|zip|post(?:al)?|promo|coupon|discount|voucher|gift|error|ifsc|swift|branch|"
               r"area|country|product|item|qr|dress|source|status|referral)")
_NOT_SECRET = re.compile(rf"\b{_OTHER_CODE}[ -]?code|{_HI['pin']} ?{_HI['code']}", re.I)
_CUE_RX = re.compile(_CUE, re.I)
# Only on a private page: "your code", "don't share it with anyone".
_WEAK_RX = re.compile(
    r"\b(?:your|this|aapka|apna|mera) (?:\w+ ){0,2}code\b|\bcode (?:is|hai)\b|\bcode:|"
    r"\bshare (?:it|this) with (?:any|no)|\bkisi ?ko na\b|"
    r"\b(?:use|enter)(?= \d{4,8} (?:to|for|as)\b)|" + _HI["code"] +
    "|\u0915\u093f\u0938\u0940 \u0915\u094b \u0928", re.I)
_PIN_RX = re.compile(rf"\bpin\b|{_HI['pin']}(?![\u0900-\u097f])", re.I)
_ADDRESSY = re.compile(r"\b(?:road|rd|street|st|nagar|colony|sector|floor|near|dist|district|city|address|"
                       r"village|post|society|apartments?|lane|marg|india|pune|mumbai|delhi|bengaluru|"
                       r"bangalore|chennai|kolkata|hyderabad|ahmedabad|jaipur|\w+(?:pur|abad|garh))\b", re.I)
_GAP = r"[\s\"'(\[*|]*"
_LINK = (rf"{_GAP}(?:\([^)\n]{{0,30}}\){_GAP}|(?:is|was|are|hai|no\.?|number|{_HI['is']})(?!\w){_GAP}|"
         rf"[:=\u2013-]{_GAP}){{0,4}}")
_CODE = (r"(?:[A-Z]{1,2}-)?(?:\d{4}[ -]\d{4}|\d{3}[ -]\d{3,4}|\d{4,8}|\d\d \d\d \d\d|"
         r"\d(?: \d){3,7})(?!\d)")
_TOKEN = rf"(?-i:{_CODE}|(?=[A-Z0-9-]{{0,9}}\d)[A-Z0-9][A-Z0-9-]{{3,9}}\b)"
_CODE_AT = re.compile(rf"(?:{_CUE}){_LINK}(?P<x>{_TOKEN})(?!,\d|\.\d)", re.I)
_CODE_WEAK = re.compile(rf"(?:^|\n|[^\w\s]\s*|\b(?!{_OTHER_CODE}\b)\w+ )code{_LINK}(?P<x>{_TOKEN})"
                        r"(?!,\d|\.\d)", re.I)
# "Your Google code is 482913", "aapka code 4821 hai": said like this it is a one-time code
# anywhere, also in a log line or a window whose app isn't known.
_CODE_YOURS = re.compile(rf"\b(?:your|aapka|apna) (?:(?!{_OTHER_CODE}\b)\w+ ){{0,2}}code\s*(?:[:=]|is\b|hai\b)?\s*"
                         r"(?P<x>\d{3}[ -]\d{3}|\d{4,8})(?!\d|,\d|\.\d)", re.I)
# A code of letters only: "your verification code is KXQWPL".
_CODE_WORD = re.compile(rf"(?:{_CUE})\s*(?:[:=]|is\b|hai\b|{_HI['is']})\s*(?P<x>(?-i:[A-Z]{{4,10}}|"
                        r"[a-z]{5,10}))(?![\w'])", re.I)
_CODE_LAST = re.compile(r"(?:\bcode|\botp|passcode)(?: is)?\s*[:=]?\s*$", re.I)
_CAPS_ALONE = re.compile(r"^\W*(?P<x>[A-Z]{5,10}|(?=[A-Z0-9]*\d)[A-Z0-9]{5,10})\W*$")
# "482913 is your Instagram login", "482913 aapka code hai"
_CODE_THEN = re.compile(
    rf"(?<![\d/:.,\u20b9$-])(?P<x>{_CODE})\W{{1,3}}(?:is|as|hai|=|{_HI['is']}|(?=aapka|mera|{_HI['your']}))\W*"
    rf"(?:your|my|the|our|aapka|mera|{_HI['your']})\s+(?:[\w'.]+\s+){{0,4}}?"
    rf"(?:log ?in|sign[- ]?in|code|otp|pin|passcode|password|{_HI['code']}|{_HI['otp']}|{_HI['pin']})(?!\w)", re.I)
_CVV = rf"(?:\bcv[vc]2?(?![^\W\d_])|\bsecurity code\b|\bcard verification(?: value| code| number)?\b|{_HI['cvv']})"
_THREE = r"(?:\d{3,4}|\d(?: \d){2,3})(?!\d|[.,/:-]\d)"
_CVV_AT = re.compile(rf"{_CVV}(?: ?#)?{_LINK}(?:(?:on|at) the back{_LINK})?(?P<x>{_THREE})", re.I)
# "482 is the CVV". The last four of a card, just hidden or cut by its bank, are none.
_CVV_THEN = re.compile(rf"(?<![\d/:.,\u20b9$-])(?<!ending )(?<![x*\u2022] )(?<![x*\u2022])(?P<x>{_THREE})\W{{1,4}}(?:(?:is|hai|=)\s+)?"
                       rf"(?:(?:my|the|your|mera)\s+)?{_CVV}(?!{_LINK}\[code)", re.I)
# Behind a hidden card: "/12/29/482", "|12|2029|482", "CID 4821", "CSC 482".
_CVV_CARD = re.compile(r"\[card number ending \d{4}\](?:\W{1,3}(?:0?[1-9]|1[0-2]) ?[/|-] ?(?:20)?\d\d\W{1,3}|"
                       r"[^\n\[]{0,60}?\b(?:cid|csc|cvn2?|cvd|cve)(?![^\W\d_])\W{0,5}(?:(?:is|no|number)\b\W{0,4})?)"
                       r"(?P<x>\d{3,4})(?!\d|[.,/:-]\d)", re.I)
_CVV_LATE = re.compile(rf"(?:\bcard\b|\bending \d{{4}}\]|{_HI['card']})[\s\S]{{0,60}}?(?<![\d/])\d\d ?/ ?(?:20)?\d\d[^\w/.-]{{1,5}}"
                       r"(?P<x>\d{3,4})(?!\d|[.,/:-]\d)", re.I)
_PIN_AT = re.compile(rf"(?:pin(?:\s*[:=\u2013-]\s*|\s+(?:is|hai)\s+)|{_HI['pin']}\s*(?:{_HI['is']})?[\s:=-]*)"
                     r"(?P<x>\d{4,6})(?!\d)|\bpin (?P<y>\d{4,6}) hai\b", re.I)
# "HDFC debit pin 4821" as a whole short line, as in a note to himself.
_PIN_LINE = re.compile(r"^\W*(?:[\w'.&-]+ ){0,5}pin (?P<x>\d{4}|\d{6})\W*$", re.I | re.M)
# "Use code 482913 to sign in", "Enter 482913 to verify it's you": said so on any page.
_CODE_TO = re.compile(r"\b(?:use|enter|type)(?: (?:the|this|your))?(?: [\w-]+)?(?: (?:code|otp|pin))? "
                      r"(?P<x>\d{3}[ -]\d{3}|\d{4,8}) (?:to|for|as) (?:[\w'-]+ ){0,3}?"
                      r"(?:sign(?:ing)?[- ]?in|log(?:ging)?[- ]?in|login|verif\w+|confirm\w*|authenticat\w+|unlock\w*|"
                      r"reset\w*|two[- ]step)\b", re.I)
_SPELT = re.compile(r"\b(?P<x>(?:(?:double |triple )?(?:zero|oh|one|two|three|four|five|six|seven|eight|nine)"
                    r"[ ,-]*){4,12})(?!\w)", re.I)
_MONTH = r"(?:jan|feb|mar|apr|may|jun|jul|aug|sep|oct|nov|dec)[a-z]*"
_MONEY = r"(?:rs\.?|inr|usd|eur|\u20b9|\$|\u20ac|\u00a3|\u0930\u0941\.?)"
_AMOUNT = (r"(?:amount|total|sub ?total|balance|bal|price|mrp|cost|fee|fare|bill|due|emi|limit|qty|quantity|"
           r"paid|spent|debited|credited|received|refund|salary|rent|kul|\u0930\u093e\u0936\u093f|"
           r"\u092c\u0948\u0932\u0947\u0902\u0938|\u0915\u0941\u0932)")
_D, _M = r"(?:0?[1-9]|[12]\d|3[01])", r"(?:0?[1-9]|1[0-2])"
_DAY = rf"(?<!\d)(?:{_D}[-/.]{_M}|{_M}[-/.]{_D})[-/.](?:\d{{4}}|\d\d)(?![-/.]?\d)"      # 48-29-13 is none
# Numbers in a message with a code that are not the code.
_KEEP = (rf"{_MONEY}\s*\d[\d,]*(?:\.\d+)?|\d[\d,]*(?:\.\d+)?\s?(?:rs\b|rupees|/-|\u0930\u0941\u092a)|"
         rf"\d{{1,3}}(?:,\d{{2,3}})+(?:\.\d+)?(?!\d)|{_DAY}|(?<![\d.])\d+\.\d+(?!\.?\d)|"
         r"\d{4}-\d\d-\d\d|\d{1,2}:\d\d|"
         rf"\d{{1,2}}(?:st|nd|rd|th)?[ -]{_MONTH}[ ,-]*(?:\d{{4}}|\d\d(?!\d))?|{_MONTH} \d{{1,2}},? \d{{4}}|"
         r"(?:\+?91[ -]?)?[6-9]\d{4}[ -]?\d{5}(?!\d)|1[89]\d\d[ -]?\d{3,4}[ -]?\d{3,4}(?!\d)|"
         r"(?:\bend(?:ing|s)?(?: in| with)?|x+|\*+|\u2022+)[ -]?\d{3,6}|"
         r"\b(?:below|above|under|over|up ?to|(?:less|more) than|at (?:least|most)|minimum|maximum)\W*\d+(?!\d)|"
         rf"(?<!\w){_AMOUNT}(?!\w)\W*(?:(?:is|of|due|for|to|no\.?|hai)\b\W*)?\d+(?!\d)|"
         r"\b(?:ref|utr|rrn|txn|order|booking|pnr|invoice|flat|room|gate|flight|train)\b"
         r"\W*(?:no\.?|number|id)?\W*\d+|(?:19|20)\d\d(?![\d ]*\d|[-.]\d)|\d{9,}")
_NUMBERS = re.compile(rf"(?P<keep>{_KEEP})|(?P<x>(?<![\d/:.,]){_CODE})", re.I)
# Codes whose message never says "code" ("Enter 48-29-13 to sign in", "719305 bhej diya, kisi ko
# batana mat"): any short group of digits, or of capitals and digits, near words about signing in,
# verifying, confirming, entering, expiring or not telling anyone. Not when the words beside it
# say what it counts or names (_NAMED, _COUNTED). Private pages only.
_SHORT = (r"(?<![\w/.,\u20b9$\u20ac\u00a3+#@])(?<![\W\d]-)(?<!\d:)(?:\d{4,8}|\d{2,4}(?:[ .-]\d{2,4}){1,3}|\d(?:[ .-]\d){3,7}|"
          r"(?-i:(?!X{2})(?=[A-Z0-9-]{0,14}\d)(?=[A-Z0-9-]{0,14}[A-Z])"
          r"(?:[A-Z0-9]{4,10}|[A-Z0-9]{2,5}(?:-[A-Z0-9]{2,5}){1,3})))(?![\w/%]|[.,:-]\d)")
_SIGN = re.compile(     # says it clearly: anywhere in the line, or in a line beside it
    r"\blog(?:ging|s)?[- ]?(?:in|on|into)\b|\bsign(?:ing|s)?[- ]?in\b|\bverif(?:y|ies|ying|ication)\b|"
    r"\bauthenticat\w*|\bauthori[sz](?:e|es|ing|ation)\b|\b(?:2fa|mfa|two[- ](?:factor|step))\b|\bunlock\w*|"
    r"\b(?:link|join|pair|activate|recover|access) (?:to )?(?:your|this|the|an?|my) (?:\w+ )?(?:account|device|phone|"
    r"laptop|computer|tv|number|sim)\b|\bpassword\b|\bone[- ]time\b|\bek baar ka\b|\be-?sign\b|"
    r"\bconfirm(?:s|ing)? (?:it'?s|that it|your|this|the) (?:you|is you|\w+)\b|"
    r"\b(?:did not|didn'?t|never|not) (?:\w+ )?(?:request\w*|ask(?:s|ing)?\b|try\w*|make this)|"
    r"\b(?:not|wasn'?t|isn'?t) (?:you|me)\b|\btell (?:no ?one|nobody)\b|\bread (?:it |this )?out\b|\bgets? you in(?:to)?\b|"
    r"\b(?:compare|match(?:es)?)\b|\bboth (?:screens|devices|phones)\b|\b(?:enter|type|use|paste) (?:it|this|that|these|them)\b|"
    r"\b(?:finish|complete|continue) (?:creating|setting|signing|joining|registering|your (?:\w+ )?(?:registration|signup|account|setup))\w*|"
    r"\b(?:this|new) device\b|\b(?:texted|messaged|sms'?ed)\b|\b[4-8][ -]?digits?\b|\b(?:identity|security) check\b|"
    r"\b(?:driver|rider|agent|delivery (?:boy|partner)|partner) ko\b|"
    r"\b(?:do not|don'?t|never|not to|without|nobody|no one|not be) (?:\w+ ){0,2}?(?:shar|tell|giv|send|forward|reveal|"
    r"disclos|show|reply|read out)\w*|\bkeep (?:\S+ ){1,3}?(?:to yourself|secret|private|safe)\b|"
    r"\b(?:shar(?:e|ing)|show|give|tell|read) (?:\S+ ){1,3}?(?:with|to) (?:the |your |our )?(?:driver|rider|delivery|agent|partner|executive|courier)|"
    r"\b(?:share|bata\w*|dena|bhejna|forward|dikha\w*) (?:\w+ )?(?:mat|na|nahi)\b|"
    r"\b(?:mat|na) (?:share|bata\w*|dena|bhej\w*|dikha\w*)|\bkisi ?(?:ko|se|ke) (?:\w+ ){0,2}(?:na|mat|nahi)\b|"
    r"\u0932\u0949\u0917 ?-?(?:\u0907|\u093f)\u0928|\u0938\u093e\u0907\u0928 ?-?\u0907\u0928|\u0938\u0924\u094d\u092f\u093e\u092a|"
    r"\u0935\u0947\u0930\u093f\u092b|\u092a\u094d\u0930\u092e\u093e\u0923\u0940\u0915|\u092a\u093e\u0938\u0935\u0930\u094d\u0921|"
    r"(?:\u0938\u093e\u091d\u093e|\u0936\u0947\u092f\u0930) (?:\u0928|\u092e\u0924)|(?:\u0928|\u0928\u093e|\u092e\u0924) \u092c\u0924\u093e|"
    r"\u0915\u093f\u0938\u0940 (?:\u0915\u094b|\u0915\u0947|\u0938\u0947) (?:\S+ ){0,3}(?:\u0928|\u092e\u0924)", re.I)
_DO = re.compile(       # says it only in the same sentence
    r"\b(?:enter|entering|type|typing|key in|punch in|input|dial|submit|insert)\b|\bconfirm(?:s|ing)?\b|"
    r"\bapprov(?:e|es|ing|al)\b|\bvalidat\w*|\bregister\w*|\bexpir(?:e|es|ing|y)\b|\bvalid (?:for|till|until|only)\b|"
    r"\bruns? out\b|\b(?:within|for|in|next) (?:the next )?\d{1,2} ?(?:min|sec|hour)\w*|"
    r"\b(?:daal|dal)(?:o|ein|en|iye|na|e|kar)\b|\bdarj\b|\bdaba\w*|\blikh(?:o|ein|iye)\b|\bbata(?:o|iye|ye\w*|ein|na|do)\b|"
    r"\u0921\u093e\u0932|\u0926\u0930\u094d\u091c|\u0926\u092c\u093e|\u092c\u0924\u093e(?:\u090f\u0902|\u0907\u090f|\u0913)|\u092e\u093e\u0928\u094d\u092f|"
    r"\u0938\u092e\u093e\u092a\u094d\u0924|\u090f\u0915\u094d\u0938\u092a\u093e\u092f\u0930|\u092a\u0941\u0937\u094d\u091f\u093f|"
    r"\u0915\u0928\u094d\u092b\u0930\u094d\u092e \u0915\u0930", re.I)
_THING = (r"(?:order|booking|reservation|ticket|invoice|bill|receipt|voucher|coupon|cheque|challan|awb|pnr|ref\w*|case|"
          r"complaint|room|flat|office|gate|floor|house|plot|shop|unit|block|tower|wing|building|section|rule|"
          r"article|act|form|page|chapter|para|clause|model|version|build|policy|seat|berth|coach|platform|bus|train|"
          r"flight|route|highway|car|revenue|sales|sale|sold|bought|buy|sell|profit|income|turnover|margin|count|number of|"
          r"score|points?|rank|roll|lot|batch|sku|item|size|weight|budget|tax|gst|interest|deposit|payment|withdrawal|"
          r"ebitda|pat|nav|eps|cmp|ltp|cost|fees|charges|premium|hall|ay|fy|stipend|bonus|discount|cashback|credit|fine|penalty|target|cab|taxi|log|sab|hiss[ae]|kiraya|kharch\w*|paise|"
          r"year|class|grade|nifty|sensex|index|pin ?code|zip|extension|ext|"
          r"\u0911\u0930\u094d\u0921\u0930|\u092c\u0941\u0915\u093f\u0902\u0917|\u092c\u093f\u0932|\u091f\u093f\u0915\u091f|\u0930\u0942\u092e|"
          r"\u0939\u093f\u0938\u094d\u0938\u093e|\u0915\u093f\u0930\u093e\u092f\u093e|\u0915\u0941\u0932)")
_NAMED = re.compile(    # just before it: what it is the number of, or a price's "from ... to"
    rf"(?<!\w)(?i:{_THING}|{_AMOUNT})(?: (?:no\.?|number|num|id|of|is|was|for|ka|ki|hai|\u0939\u0948))?\W{{1,3}}$|"
    r"\b(?:got|sent|paid|gave|earned|owe[sd]?|lent|spent|won|charged|since) (?:the |me |you |him |her |us )?$|"
    r"\b(?:from|at|over|about|around|nearly|almost|another|than|of|by|up|down|worth|rs|inr)\s$|"
    r"\b(?:rose|fell|grew|went|dropped|jumped|climbed|slipped|\d+) to\s$|\b\d?[A-Z]\d? ?-?$|\b[A-Z]{2}[ -]?\d{1,2} ?[A-Z]{1,3} ?$")
_COUNTED = re.compile(  # just after it: what it counts
    r"^\s?(?:(?:more|new|other|different|unique|total|free|active)\s)?(?!(?:is|was|has|as|this|expires|lets|opens|works|unlocks|"
    r"confirms|verifies|logs|signs|lasts|ends|runs|gets|does|gives|completes|proves|us|activates|links|authori[sz]es|"
    r"approves|validates|yours|always|serves|allows)\b)(?:[a-z]{2,}s\b|people|lakh|crore|thousand|million|billion|km\b|kg\b|"
    r"gm\b|ml\b|mb\b|gb\b|sq\b|ft\b|percent|per\b|an?\s(?:month|year|day|week|piece)|each\b|rupa?ye|log\b|logon|baje|din\b|"
    r"staff|women|men\b|children|units?|ka (?:bill|kharcha|rent|emi)|hua\b|kharch|pe\b|"
    r"bhej (?:du|de)n?g\w*|(?:i|we|you|he|she|they) (?:sent|paid|gave|owe[sd]?|lent|spent)\b|"
    r"(?:\w+ )(?:points|miles|coins|seats|people|users|followers|photos|shares|votes|views|items|boxes|orders|customers|rupees)\b|"
    r"\u0932\u093e\u0916|\u0915\u0930\u094b\u0921\u093c|\u0939\u091c\u093e\u0930|\u0932\u094b\u0917|\u0930\u0941\u092a|\u092c\u091c\u0947|\u0926\u093f\u0928)", re.I)
_NEAR = re.compile(rf"(?P<keep>{_KEEP}|(?<!\d)20\d\d-\d\d(?![\d-])|"
                   rf"\b(?:call|helpline|toll[- ]?free)\b\W*(?:(?:us|on|at|no\.?|number)\b\W*)*\d[\d -]{{3,}})|(?P<x>{_SHORT})", re.I)
_BESIDE = re.compile(r"^(?:[^|\d:]{1,40}[|:])?\W*(?P<x>" + _SHORT + r")\W*(?:\d{1,2}:\d\d\W*(?:[ap]\.?m\.?)?)?\W*$", re.I)
# The hands' own lines (Type "acct 5512 9981" into "Search"): he has to see what he says yes to, so
# their "type" and "press" are no sign of a code. What stands inside the quotes speaks for itself.
_OURS = re.compile(r'^(?:Type|Typed|Press|Pressed|Clicked|Send|Set|Put|Choose|Open|Fill|Filled)\b[^"\n]*"')
_STOP = re.compile(r"[.!?\u0964](?:\s|$)")
# In mail, chats, SMS and notifications, where codes arrive, it is the other way round: a short
# number is hidden unless its shape or the words beside it say what it is. No list of words can
# know every way a code is sent; the words for an amount, a room or an order are few.
UNKNOWN = "[number hidden, look on the screen]"
_NOUNS = (r"(?:people|persons?|users|followers|members|guests|students|employees|customers|visitors|patients|voters|"
          r"seats|rooms|units?|pieces|pcs|boxes|bags|items|orders|tickets|photos|videos|files|pages|words|messages|mails|"
          r"emails|points|miles|coins|shares|stocks|votes|views|likes|comments|steps|calories|kcal|cal|"
          r"metres?|meters?|km|kms|kg|kgs|g|gm|gms|grams?|mg|ml|l|litres?|cm|mm|m|ft|feet|inch(?:es)?|sq ?(?:ft|m|yards?)|"
          r"acres?|hours?|hrs?|minutes|mins?|seconds|secs?|days?|weeks?|months?|years?|yrs?|kb|mb|gb|tb|mbps|kwh|kw|mah|w|v|rpm|"
          r"lakhs?|crores?|cr|k|thousand|million|billion|mn|bn|percent|bps|log|logon|baar|din|ghante|saal|"
          r"\u0932\u094b\u0917|\u0932\u094b\u0917\u094b\u0902|\u0932\u093e\u0916|\u0915\u0930\u094b\u0921\u093c|\u0939\u091c\u093c?\u093e\u0930|\u0926\u093f\u0928|"
          r"\u0918\u0902\u091f\u0947|\u0938\u093e\u0932|\u092c\u093e\u0930|\u0915\u093f\u0932\u094b)")
_LABEL = re.compile(    # just before it, in its line, its table's heading or the line above
    r"(?<![\w-])(?:order|booking|reservation|ticket|invoice|bill|receipt|cheque|challan|awb|pnr|utr|rrn|ref|reference|txn|"
    r"transaction|complaint|case|room|flat|office|gate|floor|house|plot|shop|unit|block|tower|wing|building|section|"
    r"article|page|chapter|para|clause|model|version|policy|seat|berth|coach|platform|bus|train|flight|route|highway|"
    r"bogie|hall|street|road|pin ?code|zip|a/?c|acct|account|po|"
    r"amount|total|sub ?total|balance|bal|price|mrp|cost|fees?|fare|charges|premium|due|emi|limit|qty|quantity|paid|spent|"
    r"debited|credited|refund|salary|rent|budget|revenue|sales|profit|income|turnover|ebitda|pat|nav|eps|cmp|ltp|nifty|"
    r"sensex|tax|gst|interest|deposit|payment|bonus|discount|cashback|score|weight|size|count|number of|"
    r"inbox|drafts|spam|unread|starred|promotions|updates|photos|videos|views|likes|followers|members|"
    r"kul|kiraya|kharcha|hissa|"
    r"\u0911\u0930\u094d\u0921\u0930|\u092c\u0941\u0915\u093f\u0902\u0917|\u092c\u093f\u0932|\u091f\u093f\u0915\u091f|\u091f\u094d\u0930\u0947\u0928|\u0930\u0942\u092e|"
    r"\u092b\u094d\u0932\u0948\u091f|\u0915\u092e\u0930\u093e|\u0915\u093f\u0930\u093e\u092f\u093e|\u0915\u0941\u0932|\u0930\u093e\u0936\u093f|\u092c\u0948\u0932\u0947\u0902\u0938)"
    r"(?:[ .]{0,2}(?:no|number|num|id|of|is|was|hai|\u0928\u0902\u092c\u0930|\u0939\u0948)\b){0,3}\W{0,4}$", re.I)
_PLANE = re.compile(r"\b(?:flight|boarding|departs?|departure|lands?|landing|arriv\w+|terminal|airport)\b", re.I)
_HINDI_MONTH = ("(?:\u091c\u0928\u0935\u0930\u0940|\u092b\u0930\u0935\u0930\u0940|\u092e\u093e\u0930\u094d\u091a|"
                "\u0905\u092a\u094d\u0930\u0948\u0932|\u092e\u0908|\u091c\u0942\u0928|\u091c\u0941\u0932\u093e\u0908|"
                "\u0905\u0917\u0938\u094d\u0924|\u0938\u093f\u0924\u0902\u092c\u0930|\u0905\u0915\u094d\u091f\u0942\u092c\u0930|"
                "\u0928\u0935\u0902\u092c\u0930|\u0926\u093f\u0938\u0902\u092c\u0930)")
_MORE_THAN = re.compile(r"\b(?:above|below|under|over|up ?to|(?:more|less) than|at (?:least|most))\s$", re.I)
_YEAR_PLACE = re.compile(
    r"(?:(?<!key )(?<!log )(?<!sign )(?<!put )(?<!type )\bin|\b(?:of|since|from|until|till|by|before|after|during|year|class|"
    rf"batch|fy|ay|budget|season|diwali|cup|elections?|edition|summer|winter|q[1-4]|{_MONTH})|{_HINDI_MONTH}|\d{{4}})[\s,'\u2013-]{{1,3}}$", re.I)
_YEAR_AFTER = re.compile(r"\W{1,2}(?:mein|me|tak|\u092e\u0947\u0902|\u0924\u0915|batch|budget|edition|elections?|season|reunion)(?!\w)", re.I)
_COUNT_AFTER = re.compile(rf"\s?(?:(?:more|new|other|unread|total|free|reward|bonus|square|cubic)\s)?(?:{_NOUNS}(?!\w)|(?:credited|debited|only|each|per|an?\s"
                          r"(?:month|year|day|week|piece))\b)", re.I)
_PLURAL_AFTER = re.compile(
    r"\s(?!(?:is|was|has|as|this|us|yours|always|please|pls|plus|bas|\w*(?:ires|ens|orks|ocks|irms|ifies|ogs|igns|asts|nds|uns|"
    r"ets|oes|ives|etes|oves|ates|inks|ori[sz]es|ows|elps|omes|eans|arts|ays|eeds|akes|asks|aps|arrives))\b)[a-z]{3,}s\b", re.I)
_LONE_KEEP = (rf"{_MONEY}\s*\d[\d,]*(?:\.\d+)?|\d[\d,]*(?:\.\d+)?\s?(?:rs\b|rupees?\b|rupa?ye|inr\b|usd\b|eur\b|dollars?\b|/-|"
              r"\u20b9|\u0930\u0941\u092a)|"
              rf"\d{{1,3}}(?:,\d{{2,3}})+(?:\.\d+)?(?!\d)|{_DAY}|(?<![\d.])\d+\.\d+(?!\.?\d)|\d[\d.,]*\s?%|"
              r"\d{4}-\d\d-\d\d|\d{1,2}:\d\d|(?<!\d)20\d\d-\d\d(?![\d-])|"
              rf"\d{{1,2}}(?:st|nd|rd|th)?[ -]{_MONTH}[ ,-]*(?:\d{{4}}|\d\d(?!\d))?|{_MONTH} \d{{1,2}},? \d{{4}}|"
              r"\b(?:h[12]|q[1-4])? ?(?:fy|ay)[ -]?\d\d(?:\d\d)?(?:-\d\d)?\b|"
              r"(?:\+?91[ -]?)?(?<!\d)[6-9]\d{4}[ -]?\d{5}(?!\d)|\+\d{1,3}(?:[ -]?\d{2,6}){2,4}|"
              r"1[89]\d\d[ -]?\d{3,4}[ -]?\d{3,4}(?!\d)|"
              r"\b(?:call|helpline|toll[- ]?free)\b\W*(?:(?:us|on|at|no\.?|number)\b\W*)*\d[\d -]{3,}|"
              r"(?:\bend(?:ing|s)?(?: in| with)?|x+|\*+|\u2022+)[ -]?\d{3,6}|"
              r"\b\d+ ?[-\u2013] ?\d+ of \d+|\d{9,}|\b[A-Z]{2}[ -]?\d{1,2}[ -]?[A-Z]{1,3}[ -]?\d{4}\b")
_LONE = re.compile(rf"(?P<keep>{_LONE_KEEP})|(?P<x>{_SHORT})(?!\.(?:pdf|jpe?g|png|docx?|xlsx?|pptx?|csv|zip|mp[34]|txt|com|in)\b)", re.I)
_ALONE = re.compile(r"^(?:[^|\d]{1,40}\|)?\W*(?P<x>" + _CODE + r")\W*"
                    r"(?:\d{1,2}:\d\d\W*(?:[ap]\.?m\.?)?)?\W*$", re.I)
_CVV_ALONE = re.compile(rf"^\W*(?P<x>{_THREE})\W*$")
_LABEL_AMOUNT = re.compile(rf"(?<!\w)(?:{_AMOUNT}|order|invoice|ref\w*|date|year|time|room|flat)(?!\w)|{_MONEY}\W*$",
                           re.I)
# Backup codes, one or more on each line: "1. 1234 5678", "abcde-12345", "a1b2c3d4 e5f6g7h8".
_GROUP = r"(?=[a-z0-9]*\d)[a-z0-9]{4,12}|[a-z0-9]{4,8}(?:-[a-z0-9]{4,8})+|\d{4}[ -]\d{4}"
_BACKUP_RX = re.compile(_BACKUP, re.I)
_BACKUP_LINE = re.compile(rf"^\W*(?:\d{{1,2}}[.)]\s*)?(?P<x>(?:{_GROUP})(?:\W+(?:\d{{1,2}}[.)]\s*)?(?:{_GROUP}))*)"
                          r"\W*$", re.I)
_BACKUP_IN = re.compile(r"(?P<x>\b(?:(?=[a-z0-9]*[a-z])(?=[a-z0-9]*\d)[a-z0-9]{4,12}|"
                        r"(?=[a-z0-9-]*\d)[a-z0-9]{4,8}(?:-[a-z0-9]{4,8})+|\d{8})\b)", re.I)
# A wallet's words.
_PHRASE = re.compile(r"\b(?:recovery|seed|secret|backup|mnemonic|wallet)[ -]?(?:recovery )?(?:phrase|words?)\b|"
                     r"\bmnemonic\b|\bseed\b", re.I)
_PROSE = {"the", "and", "are", "was", "were", "for", "but", "not", "his", "her", "has", "had", "our", "your",
          "them", "with", "from", "which", "would", "could", "should", "been", "than", "please", "never",
          "share", "anyone", "write", "down", "keep", "these", "those", "who", "how", "does", "did", "its"}
_WORDS_LINE = re.compile(r"^\W*(?P<x>[a-z]{3,8}(?: [a-z]{3,8}){11,23})\W*$")
# Passwords.
_PW = rf"(?:\b(?:pass ?word|passwd|pwd|pw|passcode|pass|passphrase|pass ?phrase)\b|{_HI['password']})"
_NEXT_LABEL = r"\s+(?:user(?:name)?|log ?in|e-?mail|url|site|pin|otp|account|name|phone|ssid)\s*[:=]"
_PASS_SAID = re.compile(rf"{_PW}(?:\s*\([^)\n]{{0,30}}\))?\s*[:=|]\s*(?P<x>[^\s|][^\n|]{{0,60}}?)"
                        rf"(?=\s*(?:$|[\n|]|[.;,!](?:\s|$))|{_NEXT_LABEL}|\s{{2,}}|(?<=[^\n|]{{60}}))", re.I)
_PASS_IS = re.compile(rf"{_PW} (?:is|hai|{_HI['is']}) (?P<x>[^\s\[]\S*)", re.I)
_PASS_DIGIT = re.compile(rf"{_PW}(?:'s)?\s+(?:(?:is|hai|{_HI['is']}|[>\u2192\u2013-]+)\s+)?"
                         r"(?P<x>(?=\S*\d)(?=\S*[^\W\d])\S{4,})", re.I)
_PASS_FOR = re.compile(rf"{_PW}(?: \w+){{1,5}}(?: is| hai| to|\s*[:=]) ?"
                       r"(?P<x>(?!\d{1,2}:\d\d)(?=\S*\d)(?=\S*[^\W\d])\S{4,})", re.I)
_PASS_NUMBER = re.compile(rf"{_PW} (?P<x>\d{{6,}})(?![\w,]|[.]\d)", re.I)      # private pages only
# "username asha password rosewood"
_PASS_USER = re.compile(rf"\b(?:user ?(?:name|id)?|id|log ?in)\W+\S+\W+{_PW}\W+(?P<x>[^\s|]{{4,}})", re.I)
_PASS_THEN = re.compile(r"(?<!\S)(?P<x>[^\s\[(|]{4,}) (?:is|hai|=)\s+(?:(?:the|my|our|your|a|mera|aapka)\s+)"
                        rf"(?:[\w'-]+\s+){{0,2}}?{_PW}|(?<!\S)(?P<y>(?=\S*\d)(?=\S*[^\W\d])[^\s\[(|]{{6,}}) "
                        rf"(?:{_PW}) (?:hai|{_HI['is']})", re.I)
_PASS_END = re.compile(rf"(?<!forgot )(?<!forgotten ){_PW}[^\w\n]*$", re.I)
_PASS_ALONE = re.compile(r"^\W{0,3}(?P<x>(?=\S*\d)(?=\S*[^\W\d])\S{6,}|(?-i:[a-z]{4}(?: [a-z]{4}){3}))"
                         r"(?:\s+\d{1,2}:\d\d.{0,3})?$")
_PASS_ANSWER = re.compile(r"^\W{0,3}(?P<x>[^\s|]{5,})(?:\s+\d{1,2}:\d\d.{0,3})?$")
# Named by nothing, but beside a user name or an address: "HDFC login ravi / Rosewood@99" (2026-12-25). Only what is
# built like one: 8 to 32 letters, small, capital, a digit and a sign, and nothing of a link, a path or a version.
_PASS_PAIR = re.compile(
    r"(?:\b(?:log ?in|sign ?in|user ?(?:name|id)?|creds?|credentials)\b\W{1,3}(?:(?!(?:to|for|with|on|at|in|and|the|page|issue|help|your|error|guide|manual|agent|interface|form|group|story)\b)"
    r"[\w.+-]{1,40})|(?<![\w.+-])[\w.+-]{1,64}@[\w-]{1,63}(?:\.[\w-]{1,63}){1,4})\s{0,3}(?:[/|,:\u2013-]|\s)\s{0,3}"
    r"(?P<x>(?-i:(?=\S*[a-z])(?=\S*[A-Z])(?=\S*\d)(?=\S*[@#$!%^&*?])[\w@#$!%^&*?+=.~-]{8,32}))(?=$|[\s,;|)])", re.I)
_OFFICE = re.compile(r"v?\d+\.\d|(?:office|microsoft|m)@?365|.*@[\w-]+\.[a-z]{2,}$", re.I)
# Ordinary words of that build: a document's number in groups ("Invoice#2026-12") and a named program with its version
# ("Python3.13!"). Only these names, spelled so: "Order#2026" or "Rosewood3.13!" could be a password and stays hidden.
_NO_PASSWORD = re.compile(
    r"(?:Invoice|Order|Ticket|Receipt|Booking|Shipment|Request|Quote|Claim)#\d{2,}(?:-\d{1,6}){1,3}[.!?]?|"
    r"(?:Python|PyTorch|OpenSSL|OAuth|OpenID|NodeJS|Node\.js|Java|JavaScript|TypeScript|Django|Laravel|Angular|React|Android|Ubuntu|Debian|"
    r"Windows|MacOS|macOS|iOS|Chrome|Firefox|MySQL|PostgreSQL|MongoDB|Kubernetes)-?\d{1,3}(?:\.\d{1,3}){1,3}[.!?]{1,3}")
_NOT_READ = ("(its value", "(empty", "(filled in", "[hidden", "[code", "[card", "[number", "[key")
_PLAIN = set("""wrong incorrect not too weak strong required expired about changed changing reset being the your
    a an invalid correct safe case case-sensitive now still never going set stored saved protected due old same
    different in on for at least needed missing short kya to sent hidden private secret known used very also no
    what this that here there it where which who must should minimum min max valid only active ready off
    enabled disabled yes please forgot show hide login log sign submit continue next cancel change update
    manager updated empty blank optional ok okay entered given below above mine and or matched matches verified
    confirmed role status action actions name username email settings field policy box same autofill
    successful successfully accepted rejected good fine easy hard long unique new nothing something
    kaise kahan galat sahi bhool""".split())
# After "password:" these begin a password as well as anything ("correct horse battery").
_MAY_START = {"correct", "safe", "strong", "good", "fine", "easy", "long", "new", "old", "secret", "private",
              "open", "active", "nothing", "something"}
# Keys and tokens. The first ones have a mark of their own (the list of Second Brain's secrets check,
# with the kinds it had once missed, and some more).
_KEYS = re.compile(
    r"\bsk-ant-[\w-]{10,}|\bsk-(?:proj|svcacct|admin|None)-[\w-]{20,}|\bsk-or-v1-[A-Za-z0-9]{20,}|"
    r"\bsk-[A-Za-z0-9]{20,}|\bA(?:KIA|SIA)[0-9A-Z]{16}\b|\bgh[pousr]_[A-Za-z0-9]{20,}|\bgithub_pat_\w{20,}|"
    r"\bAIza[\w-]{30,}|\bGOCSPX-[\w-]{16,}|\bya29\.[\w-]{20,}|\b[srp]k_(?:live|test)_[0-9A-Za-z]{10,}|"
    r"\bwhsec_\w{16,}|\brzp_(?:live|test)_\w{8,}|\bxox[abeprs]-[\w-]{10,}|\bxapp-[\w-]{10,}|\bhf_[A-Za-z0-9]{20,}|"
    r"\bgsk_[A-Za-z0-9]{20,}|\bsk_[0-9a-f]{32,}\b|\bnvapi-[\w-]{20,}|\bcsk-[A-Za-z0-9]{20,}|\bxai-\w{20,}|"
    r"\bpplx-\w{20,}|\br8_\w{20,}|\bcf(?:ut|at|k)_[A-Za-z0-9]{20,}|\bglpat-[\w-]{16,}|\bnpm_\w{20,}|"
    r"\bpypi-[\w-]{20,}|\bSG\.[\w-]{16,}\.[\w-]{16,}|\bdop_v1_\w{20,}|\bshp(?:at|ca|pa|ss)_\w{20,}|"
    r"\b\d{8,10}:AA[\w-]{30,}|\beyJ[\w-]{5,}\.eyJ[\w-]{5,}(?:\.[\w-]*)?|\botpauth://\S+|"
    r"(?<=://)[^\s/:@]{1,60}:[^\s/@]{3,80}(?=@)")
_KEY_BLOCK = re.compile(r"-----BEGIN [A-Z ]{0,30}PRIVATE KEY(?: BLOCK)?-----.{0,6000}?"
                        r"(?:-----END [A-Z ]{0,30}PRIVATE KEY(?: BLOCK)?-----|\Z)|"
                        r"-----BEGIN [A-Z ]{0,30}PRIVATE KEY(?: BLOCK)?-----.{0,6000}", re.I | re.S)
_KEY_AT = re.compile(
    r"(?:\b(?:api|secret|access|private|setup|client|auth|consumer|encryption|licen[cs]e|master)[ _-]?"
    r"(?:access[ _-]?)?(?:key|secret|token)|_(?:key|token|secret)|\b(?:token|bearer|secret))\b"
    r"[\"']?[^\S\n]*(?:is\b|[:=|])?\s{0,3}[\"']?"
    r"(?P<x>(?=[^\s\"']*\d)[A-Za-z0-9_./+=-]{12,}|(?-i:[A-Za-z2-7]{4}(?: [A-Za-z2-7]{4}){3,}))", re.I)
_KEY_BARE = re.compile(r"(?<![\w/.-])(?=[\w-]*\d)(?=[\w-]*[a-z])(?=[\w-]*[A-Z])[\w-]{32,}(?![\w/-])|"
                       r"(?<![\w/.-])(?=[0-9a-f]*[a-f])(?=[0-9a-f]*\d)[0-9a-f]{32,}(?![\w-])")
# Cards and accounts.
# Whatever stands before or after a number ("no.4111...", "card4111...", "...1111exp"), its digits
# decide. Only the middle of a number ("3.1415", "1,234,567") is no beginning.
_SPACE = r"(?:[ ._/-]| [._/\u2013\u2014-] | ?[\u2013\u2014\n|] ?|  )"
_RUN = re.compile(rf"(?<!\d)\d+(?:(?:{_SPACE}|[^\w\n]{{1,3}})\d+)*")
_USUAL = re.compile(rf"\d+(?:{_SPACE}\d+)*")
_FIRST, _LAST = r"(?<!\d)(?<!\d[.,])", r"(?!\d|\.\d{1,2}(?!\d)|,\d{2,3}(?!\d))"
_GLUED = re.compile(r"\w$|\d[.,]$|[\u20b9$]$")
_ISSUED = re.compile(r"4\d{12}(?:\d{3}){0,2}|(?:5[1-8]|6[0-9]|2[2-7]|35)\d{14}|3[47]\d{13}|3[068]\d{12}")
# One sign, the same between all groups: "4111, 1111, 1111, 1111", also with a dot in the middle or
# a colon. Money and sums have others.
_BETWEEN = re.compile(r" ?[^\w\s\u20b9$\u20ac\u00a3%+=<>*/&|\"'()\[\]{}] ?")
_GRID = ((4, 4, 4, 4), (4, 6, 5))
_PRICED = re.compile(rf"(?:{_MONEY}|\bprices?\b)\W*$", re.I)
_CARD_WORD = re.compile(rf"\bcards?\b|\bvisa\b|\bmaster ?card\b|\brupay\b|\bamex\b|\bdebit\b|{_HI['card']}", re.I)
_LONG = r"(?:\d{9,18}|\d{3,6}(?:[ ._/-]\d{2,7}){2,4}|\d{4}(?: ?[\n|] ?\d{4}){2,3}(?: ?[\n|] ?\d{1,4})?)"
_END = r"(?![^\W\d_])"                     # "acct501...", "acct_501..." too
_ACCOUNT_NAME = (
    rf"(?:\b(?:a/?c|acc(?:oun)?ts?(?:number|no|num)?|acct|khat[ae]|loan|folio|demat|iban|card){_END}|"
    rf"\b(?:customer|client|cust\.?|user|bo|cif|crn) ?(?:id|no\.?|number){_END}|\baadhaa?r{_END}|"
    rf"{_HI['account']})")
_ACCOUNT = re.compile(
    rf"{_ACCOUNT_NAME}(?P<gap>[^\d\n]{{0,30}}?|\W{{0,6}}(?:no\.?|number)?\W{{0,6}}\n\W{{0,6}})"
    rf"{_FIRST}(?P<x>{_LONG}){_LAST}|"
    r"\b(?:a/?c|account|customer) ?(?:no\.?|number|num|id)?\W{0,8}(?P<y>\d{6,8})(?!\d|[.,/-]\d)", re.I)
_ACCOUNT_TOO = re.compile(rf"\[(?:card )?number ending \d{{4}}\]\W{{0,3}}(?:(?:to|and|or|aur|se|from)\b\W{{0,3}})?(?P<x>\d{{9,18}}){_LAST}")
_OTHER_NO = re.compile(r"mobile|phone|\bcall|sms|helpline|\bref|utr|order|txn|transaction|" + _MONEY, re.I)
_DATE = re.compile(r"^(?:19|20)\d\d[-./_]\d\d[-./_]\d\d")
_STAMP = re.compile(r"^(?:19|20)\d\d(?:0[1-9]|1[0-2])(?:0[1-9]|[12]\d|3[01])\d*$")      # IMG20261222101530
_BARE = re.compile(rf"{_FIRST}(?<![\u20b9$+])(?:\d{{11,19}}|\d{{4}}(?:[ -]\d{{4}}){{2,3}}(?:[ -]\d{{1,3}})?){_LAST}")
_REF = re.compile(r"\b(?:order|ref(?:erence)?|utr|rrn|txn|transaction|booking|pnr|tracking|awb|invoice|"
                  r"consignment|ticket|shipment|docket|i?sbn|imei|ean|upc|barcode|gstin|meeting)\W*(?:(?:no|number|id|is)\b\W*)*$", re.I)
_PHONE = re.compile(r"^(?:0|91)?[6-9]\d{9}$")
_CUT = re.compile(rf"{_FIRST}\d{{5,}}(?=\.\.\.)")
# A table's column by its heading.
# Decided by the words in it: "User ID / Password", "Card PIN no.", "Net banking password (new)".
_HEAD_PASS = re.compile(rf"\b(?:pass ?words?|passwd|pswd|pwds?|pw|pass ?codes?|pass ?phrases?|credentials?|(?:api|secret|private|access) keys?|"
                        rf"security answers?|(?:recovery|seed) (?:phrase|words))\b|{_HI['password']}", re.I)
_HEAD_SHORT = re.compile(r"\bpass\b", re.I)      # "Wifi pass", not "Pass %" or "Bus pass"
_HEAD_CODE = re.compile(rf"{_CUE}|\b(?:[mt][- ]?)?pins?\b|\botps\b|(?<![\u0900-\u097f]){_HI['pin']}(?![\u0900-\u097f])|{_CVV}", re.I)
_HEAD_ACCOUNT = re.compile(rf"{_ACCOUNT_NAME}|\bacc\b|{_HI['card']} (?:\u0928\u0902|\u0938\u0902)|(?<!\w)\u0906\u0927\u093e\u0930 (?:\u0928\u0902|\u0938\u0902|\u0915\u093e\u0930\u094d\u0921)", re.I)
# What stands below these is about it, not the secret itself.
_HEAD_ABOUT = re.compile(
    r"\b(?:names?|managers?|holders?|owners?|types?|kinds?|status|dates?|day|time|expir\w*|valid\w*|chang\w*|reset\w*|updat\w*|"
    r"forg[eo]t\w*|policy|strength|length|enabled|needed|required|sent|received|opened|closed|opening|closing|balances?|amounts?|limits?|emi|"
    r"tenure|interest|rates?|branch|network|payments?|repayments?|bills?|due|fees?|charges|statements?|executives?|departments?|"
    r"naam|tareekh|tarikh|rash?i|prakaa?r)\b|(?<![\u0900-\u097f])(?:\u0928\u093e\u092e|\u0924\u093e\u0930\u0940\u0916|\u0924\u093f\u0925\u093f|"
    r"\u092a\u094d\u0930\u0915\u093e\u0930|\u0930\u093e\u0936\u093f|\u0936\u0947\u0937|\u0927\u093e\u0930\u0915|\u092c\u0926\u0932\w*)(?![\u0900-\u097f])", re.I)
_HEAD_NO_PASS = re.compile(r"%|\b(?:fail\w*|marks?|percent\w*|boarding|bus|train|metro|gate|entry|visitors?|season|event|day|by|or|rate|grade|year)\b", re.I)
_HEAD_POSTAL = re.compile(rf"\bpin ?codes?\b|\b(?:city|area|state|district|address|postal|delivery|town|village)\b.*\bpin\b|"
                          rf"\bpin\b.*\b(?:city|area|state|district|address|town|village)\b|{_HI['pin']} ?{_HI['code']}", re.I)
_HEAD_NO = re.compile(r"[@$^*=<>]|\w[!&]\w|\d{3,}|\b(?:i|was|were|is|are|please|the|to|and then|call|ask|send|buy)\b", re.I)
_CELL = re.compile(r"^([A-Z]{1,3})\d{1,7}: ")      # a spreadsheet's cell as control_see writes it: "C4: 4821"
_PLAIN_CELL = re.compile(r"\W*(?:\d{1,2}|\d{1,3}(?:,\d{2,3})+(?:\.\d+)?|\d+\.\d+|\d{1,4}[-/. ]\w{1,9}[-/. ]\d{2,4}|\d[\d.,]* ?%)\W*")


def head_kind(text: str) -> str:
    """What stands below this heading of a column: "pass", "code", "account", or "" for nothing secret."""
    t = re.sub(r"\b(?:19|20)\d\d\b", " ", " ".join(text.replace("_", " ").split()))      # "Password 2026"
    bare = " ".join(re.sub(r"[(\[][^)\]]*[)\]]?", " ", t).split())
    for t in (bare, t):                          # what stands in brackets only counts when nothing else says it
        t = re.sub(r"(?<=[^\W\d_])(?=\d+\b)", " ", t) if not re.search(r"cv[vc]2", t, re.I) else t      # "PIN1"
        if not t or len(t) > 50 or len(t.split()) > 8 or _HEAD_NO.search(t) or _HEAD_ABOUT.search(t):
            continue
        if _HEAD_PASS.search(t) or _HEAD_SHORT.search(t) and not _HEAD_NO_PASS.search(t):
            return "pass"
        if _HEAD_CODE.search(_HEAD_POSTAL.sub(" ", t)):
            return "code"
        if _HEAD_ACCOUNT.search(t):
            return "account"
    return ""


def _is_value(cell: str) -> bool:
    """Below a secret heading: may this be the secret itself ("password1"), and not the heading once more?"""
    return bool(re.search(r"[\d@#$!%^&*_=]", cell))

# Every sign of a code, password or account has one of these in it: a quick first look.
_CODE_WORDS = ("otp", "code", "pin", "2fa", "factor", "two-step", "two step", "cvv", "cvc", "cv2", "pass", "[card",
               "pwd", "pw", "backup", "recovery", "card ver", "\u0913", "\u0915\u094b\u0921", "\u092a\u093f\u0928",
               "\u092a\u093e\u0938", "\u0938\u0940\u0935\u0940", "\u092c\u0948\u0915\u0905\u092a")
_ACCOUNT_WORDS = ("a/c", "ac ", "ac:", "ac-", "ac.", "acc", "khat", "loan", "folio", "demat", "iban", "card",
                  "client", "cust", "user", "bo id", "bo no", "cif", "crn", "aadha", "\u0916\u093e\u0924",
                  "\u0905\u0915\u093e")
_ODD = {0xAD: None, 0x200B: None, 0x2060: None, 0xFEFF: None, 0x200C: None, 0x200D: None, 0xA0: " ", 0x2007: " ", 0x2009: " ", 0x202F: " ", 0x2010: "-", 0x2011: "-",
        0x2012: "-", **{c: chr(c - 0xFEE0) for c in range(0xFF01, 0xFF5F)}}
_ODD_AT = re.compile(r"[\d\uff21-\uff5a][\u00ad\u200b\u2060\ufeff\u200c\u200d\u00a0\u2007\u2009\u202f\u2010-\u2012\uff01-\uff5e]+")


def _plain(digits: str) -> str:
    """The digits of any script as ours."""
    return digits if digits.isascii() else "".join(str(int(d)) for d in digits)


def _luhn(digits: str) -> bool:
    total = 0
    for i, d in enumerate(reversed(digits)):
        n = int(d) * (1 + i % 2)
        total += n - 9 if n > 9 else n
    return total % 10 == 0


# A PAN, a passport's number after its name, a driving licence's. Private pages, and his own words.
_ID_CARD = re.compile(r"(?<![A-Z\d])(?P<x>[A-Z]{5}\d{4}[A-Z])(?![A-Z\d])|"
                      r"(?i:passport)[^\n]{0,24}?(?<![A-Z\d])(?P<y>[A-Z] ?\d{7})(?![A-Z\d])|"
                      r"(?<![A-Z\d])(?P<z>[A-Z]{2}[ -]?\d{2}[ -]?\d{4} ?\d{7})(?!\d)")


# ---- in any language, on any page ---------------------------------------------------------------
# A page may be in a language that none of the lists above knows (22 Dec 2026). Numbers with a check of
# their own (IBAN, Aadhaar, a PAN's shape) and a word mixed with digits after ":" or "=" need no words at
# all. For codes there are the stems most languages write "code", "verify" and "password" with; in letters
# that are neither ours nor Hindi, a sentence that ends in a bare number is enough.
_A = r"[^\W\d_]"
_WORLD_NOT = re.compile(
    rf"(?:{_OTHER_CODE}|country|dress|source|status|colou?r|morse|postal|bar|qr|unit|zipp?) ?-?code\w*|\b(?:bar|qr-?|uni|post|rabatt|gutschein|promo|quell|farb|op|en|de)codes?\b|"
    r"code (?:postal|barres|promo|source|couleur)|c[o\u00f3]digo (?:postal|de barras|promocional|fuente|fonte)|codice (?:postale|sconto|fiscale|a barre)|"
    r"palabras? clave|\u043f\u043e\u0447\u0442\u043e\u0432\w* \u043a\u043e\u0434|\u043f\u0440\u043e\u043c\u043e\u043a\u043e\u0434\w*|\u90ae\u7f16|\u90f5\u4fbf\u756a\u53f7|\u092a\u093f\u0928 ?\u0915\u094b\u0921", re.I)
_WORLD_PASS = (
    r"(?:kennwort|passwort|losungswort)\w*|\bmots? de passe\b|\bcontrase[n\u00f1]a\b|\bclave\b|\bsenha\b|\bparola\b|\bhas[l\u0142]o\b|"
    r"\b[s\u015f]ifre\w*|\bwachtwoord\b|\bl[o\u00f6]senord\w*|\badgangskode\b|\bpassord\w*|\b(?:kata )?sandi\b|\bm[a\u1ead]t kh[a\u1ea9]u\b|"
    r"\u043f\u0430\u0440\u043e\u043b\w*|\u5bc6\u7801|\u5bc6\u78bc|\u53e3\u4ee4|\u30d1\u30b9\u30ef\u30fc\u30c9|\u6697\u8a3c|\ube44\ubc00\ubc88\ud638|\uc554\ud638|"
    r"\u0643\u0644\u0645\u0629 (?:\u0627\u0644)?(?:\u0645\u0631\u0648\u0631|\u0633\u0631)|\u05e1\u05d9\u05e1\u05de\u05d4|\u0e23\u0e2b\u0e31\u0e2a\u0e1c\u0e48\u0e32\u0e19|"
    r"\u0b95\u0b9f\u0bb5\u0bc1|\u09aa\u09be\u09b8\u0993\u09af\u09bc\u09be\u09b0\u09cd\u09a1")
_WORLD_CUE = re.compile(
    rf"{_WORLD_PASS}|(?<={_A}{{4}})(?:codes?|kod[en]?|kode|koodi)\b|\bcode (?:de|d['\u2019]|est|is|ist|lautet|van|voor)\b|\bk[o\u00f3]d(?:u|unuz|en|em|y|e)?\b|\bc[o\u00f3]digo\b|"
    r"\bcodice\b|\bcodul\b|\bverifica(?:[c\u00e7]|r|z|t(?!ions?\b|ed\b))\w*|\bverifika\w*|\bv\u00e9rifi\w*|\bweryfik\w*|\bdo[g\u011f]rula\w*|\bov[e\u011b][r\u0159]\w*|\bbest[a\u00e4]tigungs\w*|\beinmal(?:code|pin|tan)\w*|"
    r"\bm[a\u00e3] (?:x[a\u00e1]c|otp|pin)\b|\u043a\u043e\u0434(?!\u0435\u043a|\u0438\u0440)|\u043f\u043e\u0434\u0442\u0432\u0435\u0440\u0436\w*|\u03ba\u03c9\u03b4\u03b9\u03ba|"
    r"\u9a8c\u8bc1|\u9a57\u8b49|\u6821\u9a8c|\u52a8\u6001\u7801|\u8a8d\u8a3c|\u78ba\u8a8d\u30b3\u30fc\u30c9|\u30b3\u30fc\u30c9|\uc778\uc99d|\ucf54\ub4dc|"
    r"\u0631\u0645\u0632|\u0627\u0644\u062a\u062d\u0642\u0642|\u0643\u0648\u062f|\u05e7\u05d5\u05d3|\u0e23\u0e2b\u0e31\u0e2a|\u0938\u0924\u094d\u092f\u093e\u092a\u0928|\u0915\u094b\u0921|"
    r"\u0b95\u0bc1\u0bb1\u0bbf\u0baf\u0bc0|\u0c15\u0c4b\u0c21|\u0995\u09cb\u09a1|\u0a95\u0acb\u0aa1|\u0c95\u0ccb\u0ca1|\u0d15\u0d4b\u0d21|\u0a15\u0a4b\u0a21", re.I)
_WORLD_MONEY = r"\d[\d., ]*\s?(?:[\u20ac\u00a3\u20bd\u20ba\u0e3f\u20b9$]|\u5143|\u5186|\uc6d0|z\u0142|kr\b|TL\b|\u0440\u0443\u0431)"
_BARE_NO = r"(?<![\d/:.,\u20b9$\u20ac\u00a3#+-])(?<![\d][ -])(?:\d{4,8}|\d{3}[ -]\d{3,4}|\d{4}[ -]\d{4}|\d\d[ -]\d\d[ -]\d\d)(?![ -]?\d|[.,:/]\d|\s?%|\s?x\s?\d)"
_WORLD_NUM = re.compile(rf"(?P<keep>{_WORLD_MONEY}|{_KEEP}|\d+\s?[xX\u00d7]\s?\d+)|(?P<x>{_BARE_NO})", re.I)
_MAY_BE_CODE = re.compile(r"\d{4}|\d{3}[ -]\d{3}|\d\d[ -]\d\d[ -]\d\d")
_WORLD_END = re.compile(rf"(?P<x>{_BARE_NO})(?=\W*$|[.!\u3002]\s|\s?(?:\u3067\u3059|\uc785\ub2c8\ub2e4))")
_WORLD_ALONE = re.compile(r"^\W*(?P<x>\d{4,8}|\d{3}[ -]\d{3,4}|\d{4}[ -]\d{4})\W*$")
_THREE_THREE = re.compile(r"^\s*(?P<x>\d{3}[ -]\d{3})\s*$", re.M)
_G_CODE = re.compile(r"(?<![\w-])(?P<x>[A-Z]-\d{5,8})(?![\w-])")
_OTHER_LETTERS = re.compile("[\u0370-\u08ff\u0980-\u1cff\u3040-\u30ff\u3400-\u9fff\uac00-\ud7af]")      # neither ours nor Hindi
_MIXED = r"(?=\S*[^\W\d_])(?=\S*[\d@#$!%^&*])[^\s|,;:\"'<>()\[\]\uff1a\u3002]{6,40}"
_MIXED_AT = re.compile(r"[^\W\d_][\d@#$!%^&*]|[\d@#$!%^&*][^\W\d_]")
_WORLD_PASS_AT = re.compile(rf"(?:{_WORLD_PASS})(?:\s*[:=\uff1a\uff1d]\s*|\s+(?:{_A}{{1,10}}\s+){{0,2}})(?P<x>{_MIXED})", re.I)
_AFTER_SIGN = re.compile(rf"[:=\uff1a\uff1d]\s*(?P<x>{_MIXED})(?=[\s|,;.\u3002)\]\"']|$)")
_LABEL_PLAIN = re.compile(     # what stands there is a name of a thing or a person, not a secret
    r"\b(?:model\w*|mod[e\u00e8]le|modell|version|ver|release|build|sku|part|product|item|serial|series|processor|cpu|gpu|chip\w*|phone|device|console|"
    r"battery|memory|storage|ram|resolution|display|size|speed|order|booking|ref\w*|invoice|ticket|pnr|file\w*|name|commit|hash|branch|by|author|"
    r"user ?(?:name|id)?|handle|channel|instagram|twitter|telegram|url|link|site|e-?mail|coupon|promo\w*|discount|voucher|offer|flight|train|colou?r|hashtag|tag)\W*(?:no\.?|number|code|id)?\W*$|"
    r"(?:^|[\s|])[A-Z]{1,3}\d{1,7}$|(?:https?|file|mailto)$", re.I)
_THING_SHAPE = re.compile(     # 5000mAh, 1920x1080, v2.4.1, i7-13700K, 22Dec2026, 10am, a@b.com, #tag2026, an address
    r"\d[\d.,/-]*[^\W\d_]{1,8}\.?|\d+x\d+\S*|v\d[\w.]*|[a-z]\d{1,2}-\w+|\d{1,2}(?:st|nd|rd|th)?-?[a-z]{3,9}-?\d{2,4}|[^@\s]+@[\w-]+(?:\.[\w-]+)+|[#@]\w+|"
    r"\S*(?://|\.\w{2,4}/|\?)\S*|\S+\.(?:pdf|jpe?g|png|docx?|xlsx?|pptx?|csv|zip|mp[34]|txt|com|in|org|net|exe|py|js|html?)", re.I)
_IBAN = re.compile(r"(?<![A-Za-z\d])(?P<x>[A-Z]{2}\d\d(?: ?[A-Z\d]{4}){2,7}(?: ?[A-Z\d]{1,4})?)(?![A-Za-z\d])")
_PAN = re.compile(r"(?<![A-Za-z\d])(?P<x>[A-Z]{3}[ABCFGHJLPT][A-Z]\d{4}[A-Z])(?![A-Za-z\d])")
_FOURS = re.compile(r"(?<![\d.,-])(?<!\d )(?P<x>[2-9]\d{3}([ -])\d{4}\2\d{4})(?![ -]?\d)")
_WORLD_ACCOUNT = re.compile(
    r"(?:konto\w*|\bcuenta\b|\bcompte\b|\bconta\b|\bconto\b|\brekening\w*|\bhesa[bp]\w*|\u0441\u0447[\u0435\u0451]\u0442\w*|\u8d26\u53f7|\u8cec\u865f|\u5e33\u865f|\u53e3\u5ea7|\uacc4\uc88c|"
    r"\u062d\u0633\u0627\u0628|\u0b95\u0ba3\u0b95\u0bcd\u0b95\u0bc1|\u0996\u09be\u09a4\u09be|\u0916\u093e\u0924)[^\d\n]{0,24}(?P<x>\d(?:[ -]?\d){7,21})(?![ -]?\d|[.,]\d)", re.I)
# Every one of the patterns above has one of these in it when it is written in plain letters: a quick first look.
_PASS_STEMS = ("nwort", "swort", "de passe", "contrase", "clave", "senha", "parola", "haslo", "sifre", "wachtwoord", "losenord", "adgangskode",
               "passord", "sandi", "mat khau")
_CUE_STEMS = (*_PASS_STEMS, "code", "kod", "codi", "codu", "koodi", "verific", "verifik", "weryfik", "dogrula", "over", "tigungs", "einmal", "ma xac", "ma otp", "ma pin")
_ACCOUNT_STEMS = ("konto", "cuenta", "compte", "conta", "conto", "rekening", "hesa")
_VD = ((0, 1, 2, 3, 4, 5, 6, 7, 8, 9),
       (1, 2, 3, 4, 0, 6, 7, 8, 9, 5),
       (2, 3, 4, 0, 1, 7, 8, 9, 5, 6),
       (3, 4, 0, 1, 2, 8, 9, 5, 6, 7),
       (4, 0, 1, 2, 3, 9, 5, 6, 7, 8),
       (5, 9, 8, 7, 6, 0, 4, 3, 2, 1),
       (6, 5, 9, 8, 7, 1, 0, 4, 3, 2),
       (7, 6, 5, 9, 8, 2, 1, 0, 4, 3),
       (8, 7, 6, 5, 9, 3, 2, 1, 0, 4),
       (9, 8, 7, 6, 5, 4, 3, 2, 1, 0))
_VP = ((0, 1, 2, 3, 4, 5, 6, 7, 8, 9),
       (1, 5, 7, 6, 2, 8, 3, 0, 9, 4),
       (5, 8, 0, 3, 7, 9, 6, 1, 4, 2),
       (8, 9, 1, 6, 0, 4, 3, 5, 2, 7),
       (9, 4, 5, 3, 1, 2, 6, 8, 7, 0),
       (4, 2, 8, 6, 5, 7, 3, 9, 0, 1),
       (2, 7, 9, 3, 8, 0, 6, 4, 1, 5),
       (7, 0, 4, 6, 9, 1, 3, 2, 5, 8))


def _aadhaar(digits: str) -> bool:
    """Its last digit is a check of the others (Verhoeff)."""
    c = 0
    for i, d in enumerate(reversed(digits)):
        c = _VD[c][_VP[i % 8][int(d)]]
    return c == 0


def _stems(t: str, stems: tuple) -> bool:
    if not t.isascii():
        return True
    low = t.lower()
    return any(s in low for s in stems)


def _iban(raw: str) -> bool:
    s = raw.replace(" ", "")
    return 15 <= len(s) <= 34 and int("".join(str(int(c, 36)) for c in s[4:] + s[:4])) % 97 == 1


class Hide:
    """Takes one-time and backup codes, PINs, CVVs, passwords, recovery phrases, keys and full
    card and account numbers (their last 4 digits stay) out of texts. What it found once in a
    page is hidden everywhere in it. Amounts, names, dates, phone and order numbers stay, and so
    does the number of lines. private: a private page, where a long number without a name is
    taken for an account's, and "PIN 4821" or "your code" is enough."""

    def __init__(self, private: bool = False, inbox: bool = False, heads: dict | None = None):
        self.private = private or inbox
        self.inbox = inbox                  # mail, a chat, SMS, a notification: _lone
        self.heads = heads or {}            # a sheet's column -> head_kind of a heading that isn't in the text;
        #                                     "?": it couldn't be read
        self.hid = False                    # something was taken out of a text
        self.found: dict[str, str] = {}

    def _put(self, raw: str, to: str) -> str:
        lines = raw.count("\n")
        raw = raw.strip()
        if len(raw) >= 4 and raw.lower() not in _PLAIN:
            self.found[raw] = to
        return to + "\n" * lines

    def _swap(self, rx: re.Pattern, text: str, to, ok=None) -> str:
        """The named group x (or y) of each match replaced."""
        def one(m: re.Match) -> str:
            g = next(k for k in "xyz" if k in rx.groupindex and m.group(k) is not None)
            raw = m.group(g)
            if raw.startswith(_NOT_READ) or (ok is not None and not ok(m, raw)):
                return m.group()
            a, b = m.start(g) - m.start(), m.end(g) - m.start()
            return m.group()[:a] + self._put(raw, to(raw) if callable(to) else to) + m.group()[b:]
        return rx.sub(one, text)

    @staticmethod
    def _last4(what: str):
        return lambda raw: f"[{what} ending {re.sub(chr(92) + 'D', '', raw)[-4:]}]"

    @staticmethod
    def _last_of(what: str):
        return lambda raw: f"[{what} ending {re.sub(chr(92) + 'W', '', raw)[-4:]}]"

    def __call__(self, text: str) -> str:
        t = str(text or "")
        if not t:
            return t
        if not t.isascii():                 # full-width letters, odd spaces and joiners by a digit
            t = _ODD_AT.sub(lambda m: m.group().translate(_ODD), t)
        for raw, to in list(self.found.items()):        # (then self.hid is set already)
            if raw in t:
                edge = (r"(?<!\d)", r"(?!\d)") if len(raw) >= 9 and raw.isdigit() else (r"(?<!\w)", r"(?!\w|[.,]\d)")
                t = re.sub(edge[0] + re.escape(raw) + edge[1], lambda m, to=to: to, t)
        was = t
        t = self._hide(t)
        self.hid = self.hid or t != was
        return t

    def _hide(self, t: str) -> str:
        t = self._keys(t)
        t = self._columns(self._sheet(t))
        t = self._passwords(t)
        t = self._phrases(t)
        if any(c.isdigit() for c in t):
            t = self._cards(t)
            t = self._numbers(t)
        return self._world(self._codes(t))

    def _world(self, t: str) -> str:
        """What gives itself away in any language."""
        def loose(m: re.Match, raw: str) -> bool:
            raw = raw.rstrip(".!?")
            return (sum(map(str.isdigit, raw)) >= 3 and any(map(str.islower, raw)) or bool(re.search(r"\w[@#$!%^&*]\w", raw))) and \
                not (_THING_SHAPE.fullmatch(raw) or _LABEL_PLAIN.search(re.split(r"[\n|:=\uff1a\uff1d]", m.string[max(0, m.start() - 40):m.start()])[-1]))
        if _MIXED_AT.search(t):
            if _stems(t, _PASS_STEMS):
                t = self._swap(_WORLD_PASS_AT, t, "[hidden]", lambda m, raw: any(map(str.isdigit, raw)) and any(map(str.isalpha, raw)) and
                               not _THING_SHAPE.fullmatch(raw))
            t = self._swap(_AFTER_SIGN, t, "[hidden]", loose)
        if not any(map(str.isdigit, t)):
            return t
        t = self._swap(_IBAN, t, self._last_of("number"), lambda m, raw: _iban(raw))
        t = self._swap(_PAN, t, self._last_of("number"))
        t = self._swap(_FOURS, t, self._last4("number"), lambda m, raw: _aadhaar(re.sub(r"\D", "", raw)))
        if _stems(t, _ACCOUNT_STEMS):
            t = self._swap(_WORLD_ACCOUNT, t, self._last4("number"))
        t = self._swap(_G_CODE, t, "[code hidden]")
        t = self._swap(_THREE_THREE, t, "[code hidden]")
        lines = t.split("\n")
        maybe = {i for i, ln in enumerate(lines) if _MAY_BE_CODE.search(ln)}
        for i in sorted({j for i in maybe for j in (i - 1, i, i + 1) if 0 <= j < len(lines)}):
            ln = lines[i]
            if not _stems(ln, _CUE_STEMS):
                continue
            low = _WORLD_NOT.sub(lambda m: " " * len(m.group()), ln)
            at = [m.span() for m in _WORLD_CUE.finditer(low)]
            if at:
                lines[i] = _WORLD_NUM.sub(lambda m, at=at: m.group() if m["keep"] or _COUNTED.search(m.string[m.end():m.end() + 40]) or not any(
                    m.start() - b < 60 and a - m.end() < 60 for a, b in at) else self._put(m.group(), "[code hidden]"), ln)
                for j in (i - 1, i + 1):
                    if 0 <= j < len(lines):
                        lines[j] = self._swap(_WORLD_ALONE, lines[j], "[code hidden]", lambda m, raw: not re.fullmatch(r"(?:19|20)\d\d", raw))
            elif low == ln and not ln.isascii() and any(map(str.isdigit, ln)) and not re.search("[\u0900-\u097f]", ln):
                other = _OTHER_LETTERS.search(ln)

                def bare(m: re.Match, raw: str, other=other) -> bool:
                    before = m.string[:m.start()]
                    said = len(re.findall(_A + "+", before)) >= 2 or len(re.findall("[\u3040-\u30ff\u3400-\u9fff]", before)) >= 3
                    return said and not re.fullmatch(r"(?:19|20)\d\d", raw) and not re.search(_MONEY + r"\W*$", before, re.I) and (
                        bool(other) or len(re.sub(r"\D", "", raw)) == 6)      # an accent alone says less than other letters
                lines[i] = self._swap(_WORLD_END, ln, "[code hidden]", bare)
        return "\n".join(lines)

    def _keys(self, t: str) -> str:
        if "PRIVATE KEY" in t.upper():
            t = _KEY_BLOCK.sub(lambda m: "[key hidden]" + "\n" * m.group().count("\n"), t)
        t = _KEYS.sub(lambda m: self._put(m.group(), "[key hidden]"), t)
        if _LONG_KEY_AT.search(t):
            t = self._swap(_LONG_KEY, t, "[key hidden]")
        t = self._swap(_ONE_EACH, t, "[code hidden]")
        t = self._swap(_CODE_ALOUD, t, "[code hidden]")
        t = self._swap(_CODE_DOTS, t, "[code hidden]")
        t = self._swap(_KEY_AT, t, "[key hidden]")
        if self.private:
            t = _KEY_BARE.sub(lambda m: self._put(m.group(), "[key hidden]"), t)
        return t

    def _columns(self, t: str) -> str:
        """A table with "Password", "PIN" or "Account number" as a heading: what stands below."""
        if " | " not in t:
            return t
        lines = t.split("\n")
        for i, ln in enumerate(lines[:-1]):
            if " | " not in ln or len(ln) > 400:
                continue
            heads = ln.split(" | ")
            cols = {k: kind for k, h in enumerate(heads) if (kind := head_kind(h))}
            if not cols or any(re.search(r"\d{3,}", re.sub(r"\b(?:19|20)\d\d\b", "", h)) for h in heads):
                continue
            for j in range(i + 1, min(len(lines), i + 200)):
                cells = lines[j].split(" | ")
                if len(cells) != len(heads):
                    break
                for k, kind in cols.items():
                    cells[k] = self._below(cells[k], kind)
                lines[j] = " | ".join(cells)
        return "\n".join(lines)

    def _sheet(self, t: str) -> str:
        """The same in a spreadsheet, where each cell says its column and empty ones are left out."""
        if not (self.heads or ": " in t):
            return t
        lines, kinds = t.split("\n"), dict(self.heads)
        for i, ln in enumerate(lines):
            if not _CELL.match(ln):
                continue
            cells, col = ln.split(" | "), ""
            for k, c in enumerate(cells):
                m = _CELL.match(c)
                col, at = (m.group(1), m.end()) if m else (col, 0)      # not: a cell with " | " in its text
                kind = head_kind(c[at:])
                if kind and not (kinds.get(col, "?") != "?" and _is_value(c[at:])):
                    kinds[col] = kind
                elif col in kinds:
                    cells[k] = c[:at] + self._below(c[at:], kinds[col])
            lines[i] = " | ".join(cells)
        return "\n".join(lines)

    def _below(self, cell: str, kind: str) -> str:
        """A cell under such a heading. "?": one word or number that may be a secret isn't shown."""
        c = cell.strip()
        if not c or c.startswith(_NOT_READ) or c in "-\u2013\u2014":
            return cell
        digits = re.sub(r"\D", "", c)
        if kind == "?":
            return cell if " " in c or len(c) < 3 or _PLAIN_CELL.fullmatch(c) else "[not shown: its heading can't be read]"
        if kind == "pass":
            return self._put(c, "[hidden]")
        if kind == "code" and digits:
            return self._put(c, "[code hidden]")
        return self._put(c, self._last4("number")(c)) if kind == "account" and len(digits) >= 6 else cell

    @staticmethod
    def _secret_word(raw: str) -> bool:
        words = [re.sub(r"\W+$", "", w).lower() for w in raw.split()]
        return bool(words) and (words[0] not in _PLAIN or (
            len(words) > 2 and words[0] in _MAY_START and not _PROSE & set(words)))

    def _passwords(self, t: str) -> str:
        t = self._swap(_PASS_PAIR, t, "[hidden]", lambda m, raw: not (_OFFICE.match(raw) or _NO_PASSWORD.fullmatch(raw)))
        low = t.lower()
        if not any(w in low for w in ("pass", "pwd", "pw", "\u092a\u093e\u0938")):
            return t
        t = self._swap(_PASS_SAID, t, "[hidden]", lambda m, raw: self._secret_word(raw))
        t = self._swap(_PASS_DIGIT, t, "[hidden]")
        t = self._swap(_PASS_FOR, t, "[hidden]")
        if self.private:
            t = self._swap(_PASS_NUMBER, t, "[hidden]")
            t = self._swap(_PASS_USER, t, "[hidden]", lambda m, raw: self._secret_word(raw))
            t = self._swap(_PASS_IS, t, "[hidden]", lambda m, raw: self._secret_word(raw))
        t = self._swap(_PASS_THEN, t, "[hidden]", lambda m, raw: self._secret_word(raw) and (
            self.private or any(c.isdigit() for c in raw)))
        lines = t.split("\n")
        for i, ln in enumerate(lines[:-1]):
            if not _PASS_END.search(ln):
                continue
            asked = self.private and "?" in ln[-4:]
            for j in (i + 1, i + 2)[:1 + asked]:       # the answer may stand below a name
                if j < len(lines):
                    lines[j] = self._swap(_PASS_ALONE, lines[j], "[hidden]")
                    if asked and j == i + 1:
                        lines[j] = self._swap(_PASS_ANSWER, lines[j], "[hidden]", lambda m, raw:
                                              self._secret_word(raw) and raw == raw.lower())
        return "\n".join(lines)

    def _phrases(self, t: str) -> str:
        """The 12 or 24 words of a wallet: after their name, or a line of nothing else."""
        if self.private:
            lines = t.split("\n")
            for i, ln in enumerate(lines):
                lines[i] = self._swap(_WORDS_LINE, ln, "[hidden]", lambda m, raw: len(raw.split()) in
                                      (12, 15, 18, 21, 24) and not _PROSE & set(raw.split()))
            t = "\n".join(lines)
        at = 0
        while True:
            m = _PHRASE.search(t, at)
            if m is None:
                return t
            at, run, where = m.end(), [], None
            for w in re.finditer(r"\S+", t[m.end():m.end() + 900]):
                word = w.group().strip(".,;:|()[]\"'").lower()
                word = re.sub(r"^\d{1,2}[.):-]?", "", word)
                if not word:
                    continue
                if re.fullmatch(r"[a-z]{3,8}", word) and word not in _PROSE:
                    run.append(w)
                    continue
                if len(run) >= 8:
                    break
                run = []
            if len(run) >= 8:
                where = m.end() + run[0].start(), m.end() + run[-1].end()
                t = t[:where[0]] + "[hidden]" + "\n" * t[where[0]:where[1]].count("\n") + t[where[1]:]

    @staticmethod
    def _written_out(before: str, raw: str, groups: list, i: int, j: int) -> bool:
        """A card number that passed the check, with one sign between its groups or a space between
        its digits, and nothing of the kind before or after it: a longer row is a list."""
        def gap(k: int) -> str:              # what stands between the groups k and k + 1
            return raw[groups[k][2]:groups[k + 1][1]] if 0 <= k < len(groups) - 1 else ""
        sizes, sign = tuple(len(g[0]) for g in groups[i:j + 1]), gap(i)
        if any(gap(k) != sign for k in range(i, j)):
            return False
        if set(sizes) == {1}:
            return sign in (" ", "-", ".", "  ") and not any(
                gap(k) == sign and len(groups[g][0]) == 1 for k, g in ((i - 1, i - 1), (j, j + 1)))
        if sizes not in _GRID or not _BETWEEN.fullmatch(sign) or _PRICED.search((before + raw[:groups[i][1]])[-12:]):
            return False
        fours = [_plain(g[0]) for g in groups[i:j + 1]]
        if all(x[0] == y[0] and x < y for x, y in zip(fours, fours[1:])):
            return False                     # "4201, 4202, 4203, 4204": rooms, pages, channels
        row = [len(g[0]) for g in groups]
        a, b = i, j + 1
        while a and gap(a - 1) == sign and row[a - 1] == row[i]:
            a -= 1
        while b < len(row) and gap(b - 1) == sign and row[b] == row[j]:
            b += 1
        rows = ["".join(g[0] for g in groups[k:k + len(sizes)]) for k in range(a, b, len(sizes))]
        return (b - a) % len(sizes) == 0 and all(_luhn(x) and _ISSUED.fullmatch(_plain(x)) for x in rows)

    def _cards(self, t: str) -> str:
        """Card numbers: in one piece, in groups, or in groups that go on in the next line or
        cell. A year or a price beside it is no part of it."""
        def one(m: re.Match) -> str:
            raw = m.group()
            if len(raw) < 13:
                return raw
            groups = [(g.group(), g.start(), g.end()) for g in re.finditer(r"\d+", raw)]
            near = None
            out, last, i = [], 0, 0
            while i < len(groups):
                end = 0
                n = ""
                first = len(groups[i][0])
                for j in range(i, min(len(groups), i + 19)):
                    d = groups[j][0]
                    n += d
                    if len(n) > 19:
                        break
                    if len(n) < 13:
                        continue
                    piece = raw[groups[i][1]:groups[j][2]]
                    split = "\n" in piece or "|" in piece
                    a, b = m.start() + groups[i][1], m.start() + groups[j][2]
                    if (_GLUED.search(t[max(0, a - 2):a]) or re.match(r"\w|,\d", t[b:b + 2])) and not (
                            _ISSUED.fullmatch(_plain(n)) and _luhn(n)):
                        continue            # part of a name or a figure, unless it is a card's
                    fours = all(len(g[0]) == 4 for g in groups[i:j + 1])
                    if fours and all(re.match("19|20", g[0]) for g in groups[i:j + 1]):
                        continue            # years
                    if near is None:
                        near = bool(_CARD_WORD.search(t[max(0, m.start() - 80):m.start()]))
                    real = bool(_luhn(n) and _ISSUED.fullmatch(_plain(n)))
                    shape = first == 4 and all(len(g[0]) <= 7 for g in groups[i:j + 1]) or i == j
                    if not shape or not _USUAL.fullmatch(piece):
                        # "411111 1111111111", "4111, 1111, ...", "41 11 11 ..."
                        if not (real and (near or self.private and fours or
                                          self._written_out(t[:m.start()], raw, groups, i, j))) and not (
                                near and len(n) == 16 and all(len(g[0]) == 2 for g in groups[i:j + 1])):
                            continue
                    elif split or not _luhn(n):
                        if not (near and len(n) == 16 and fours) and not (
                                fours and self.private and _plain(n)[0] in "3456" and _luhn(n)):
                            continue
                    end = j + 1
                    break
                if end:
                    a, b = groups[i][1], groups[end - 1][2]
                    out += [raw[last:a], self._put(raw[a:b], self._last4("card number")(raw[a:b]))]
                    last, i = b, end
                else:
                    i += 1
            return "".join(out) + raw[last:]
        return _RUN.sub(one, t)

    def _numbers(self, t: str) -> str:
        def account(m, raw) -> bool:
            n = len(re.sub(r"\D", "", raw))
            return m.group("x") is None or (9 <= n <= 19 and not _DATE.match(raw) and
                                            not _OTHER_NO.search(m.group("gap")))
        low = t.lower()
        if self.private or any(w in low for w in _ACCOUNT_WORDS):
            t = self._swap(_ACCOUNT, t, self._last4("number"), account)
            t = self._swap(_ACCOUNT_TOO, t, self._last4("number"))
        if not self.private:
            return t
        t = self._swap(_ID_CARD, t, self._last_of("number"))

        def bare(m: re.Match) -> str:
            raw = m.group()
            if _PHONE.match(raw) or _REF.search(t[max(0, m.start() - 30):m.start()]) or \
                    _STAMP.match(raw) and re.search(r"[^\W\d]$", t[:m.start()][-1:]):
                return raw
            return self._put(raw, self._last4("number")(raw))
        t = _BARE.sub(bare, t)
        return _CUT.sub("", t)

    def _codes(self, t: str) -> str:
        t = self._swap(_CODE_TO, t, "[code hidden]", lambda m, raw: not raw.endswith("000"))
        low = t.lower()
        if not self.private and not any(w in low for w in _CODE_WORDS):
            return t
        t = self._swap(_CODE_WORD, t, "[code hidden]", lambda m, raw: self._secret_word(raw) and (
            self.private or raw.isupper()))
        if self.private:
            t = self._swap(_SPELT, t, "[code hidden]", lambda m, raw: bool(
                _CUE_RX.search(t[max(0, m.start() - 60):m.end() + 60]) or
                _PIN_RX.search(t[max(0, m.start() - 60):m.end() + 60])))
        for rx in (_CVV_AT, _CVV_THEN, _CVV_CARD, _CVV_LATE, _CODE_AT, _CODE_YOURS, _PIN_AT, _PIN_LINE, _CODE_THEN,
                   _CODE_WEAK)[:9 + self.private]:
            t = self._swap(rx, t, "[code hidden]", lambda m, raw: any(c.isdigit() for c in raw) and
                           not (rx in (_PIN_AT, _PIN_LINE) and self._address(m)))
        lines = t.split("\n")
        for i, ln in enumerate(lines):
            self._line(lines, i, ln)
        if self.private:
            self._near(lines)
        if self.inbox:
            self._lone(lines)
        return "\n".join(lines)

    def _lone(self, lines: list[str]) -> None:
        """Every short number that nothing explains. They are not remembered: "3200" may stand
        alone here and as an amount there."""
        heads: list[str] = []
        above = ""
        for i, ln in enumerate(lines):
            cells = ln.split(" | ") if " | " in ln else []
            if cells and not any(c.isdigit() for c in ln):
                heads = cells
            elif len(cells) != len(heads):
                heads = []
            if any(c.isdigit() for c in ln):
                lines[i] = _LONE.sub(lambda m, a=above, h=heads: m.group() if m.group("keep") or
                                     self._explained(m, a, h) else UNKNOWN, ln)
            if ln.strip():
                above = ln if len(ln) <= 40 else ""

    def _explained(self, m: re.Match, above: str, heads: list[str]) -> bool:
        raw, t = m.group(), m.string
        before, after = t[max(0, m.start() - 50):m.start()], t[m.end():m.end() + 40]
        around = t[max(0, m.start() - 120):m.end() + 120]
        digits = re.sub(r"\D", "", raw)
        if len(digits) > 8 or (len(digits) < 4 and raw.isdigit()):
            return True
        if _LABEL.search(before) or self._address(m):
            return True
        if m.start() < 50 and not re.search(r"\w", before) and _LABEL.search(above):
            return True                     # "Amount" and, below it, "45000"
        if heads and len(t) < 2000 and _LABEL.search(heads[t.count(" | ", 0, m.start())]):
            return True
        pair = re.fullmatch(r"(\d+)-(\d+)", raw)
        if pair:                            # "10-12", "1500-2000"
            a, b = pair.groups()
            return int(a) < int(b) and (len(b) <= 2 or a[-1] == b[-1] == "0")
        if _PLANE.search(around) and re.search(r"\b(?:[A-Z]{2}|\d[A-Z]|[A-Z]\d)[ -]?$", before) or \
                _PLANE.search(around) and re.fullmatch(r"(?:[A-Z]{2}|\d[A-Z]|[A-Z]\d)\d{3,4}", raw):
            return True
        if not raw.isdigit():
            return False
        if _MORE_THAN.search(before) or re.search(r"\bfrom \d+ to $", before, re.I) or (
                re.search(r"\bfrom $", before, re.I) and re.match(r" to \d", after)):
            return True                     # "orders above 1999", "from 1650 to 1580"
        if re.fullmatch(r"(?:1[5-9]|20)\d\d", raw) and (_YEAR_PLACE.search(before) or _YEAR_AFTER.match(after)):
            return True
        return raw[0] != "0" and bool(_COUNT_AFTER.match(after) or
                                      len(raw) <= 5 and _PLURAL_AFTER.match(after))

    def _near(self, lines: list[str]) -> None:
        """A short number near words about signing in, verifying, entering or not telling."""
        for i, ln in enumerate(lines):
            if not (_SIGN.search(ln) or _DO.search(ln)):
                continue
            sep = '"' if _OURS.match(ln) else " | "
            cells = lines[i].split(sep)
            for k, cell in enumerate(cells):            # in a table each cell speaks for itself
                sign = [m.span() for m in _SIGN.finditer(cell)]
                do = [m.span() for m in _DO.finditer(cell)]
                if (sign or do) and any(c.isdigit() for c in cell):
                    cells[k] = _NEAR.sub(lambda m, sign=sign, do=do: self._short(m, sign, do), cell)
            lines[i] = sep.join(cells)
            # On a line of its own beside a sentence; "Log in" or "Share" alone is a button.
            if len(ln) > 400 or len(ln.split()) < 3 or sep in ln:
                continue
            seen = 0
            for step in (1, -1):
                j, seen = i + step, 0
                while 0 <= j < len(lines) and seen < 2:
                    seen += bool(lines[j].strip())
                    if not (_LABEL_AMOUNT.search(lines[j]) or j and _LABEL_AMOUNT.search(lines[j - 1])):
                        lines[j] = self._swap(_BESIDE, lines[j], "[code hidden]", lambda m, raw:
                                              not re.fullmatch(_KEEP, raw, re.I) and not _NAMED.search(
                                                  m.string[:m.start("x")]))
                    j += step

    def _short(self, m: re.Match, sign: list, do: list) -> str:
        raw, a, b, t = m.group(), m.start(), m.end(), m.string
        dotted = re.fullmatch(r"\d{3}\.\d{3}", raw)          # 557.210 in "enter 557.210"
        if m.group("keep") and not dotted:
            return raw
        digits = sum(c.isdigit() for c in raw)
        if digits > 8 or (digits < 4 and raw.isdigit()) or re.fullmatch(r"\d+000", raw) or self._address(m):
            return raw                      # round thousands are an amount, not a code
        far = 40 if dotted else 130

        def same(x: int, y: int) -> bool:
            return not _STOP.search(t[min(b, y):max(a, x)])
        if not any(x - b < far and a - y < far for x, y in sign) and not any(
                x - b < min(far, 90) and a - y < min(far, 90) and same(x, y) for x, y in do):
            return raw
        after = t[b:b + 40]
        if re.fullmatch(r"1[5-9]\d\d", raw) and re.match(r" (?:mein|me|main|\u092e\u0947\u0902)\b", after):
            return raw                      # "1857 mein": a year
        if _NAMED.search(t[max(0, a - 40):a]) or _COUNTED.search(after) or re.match(
                rf"\W{{1,2}}(?:in|as|for|to) (?:the |your )?{_AMOUNT}\b", after, re.I) or (
                not raw[0].isdigit() and re.search(r"\bmodels?\b", t[max(0, a - 40):a], re.I)):
            return raw
        return self._put(raw, "[code hidden]")

    @staticmethod
    def _address(m: re.Match) -> bool:
        """ "Pune, PIN 411001": the post's number."""
        raw = m.group("x") or m.groupdict().get("y") or ""
        return len(raw) == 6 and raw[0] in "12345678" and bool(
            _ADDRESSY.search(m.string[max(0, m.string.rfind("\n", 0, m.start()), m.start() - 90):m.start()]))

    def _line(self, lines: list[str], i: int, ln: str) -> None:
        """Numbers near a secret word in line i, and alone in the lines around it."""
        low = _NOT_SECRET.sub(lambda m: " " * len(m.group()), ln)
        at = [(m.start(), m.end(), 130) for rx in (_CUE_RX, _WEAK_RX)[:1 + self.private]
              for m in rx.finditer(low)]
        if self.private:
            at += [(m.start(), m.end(), 40) for m in _PIN_RX.finditer(low)]
        if not at:
            return

        def one(m: re.Match) -> str:
            if m.group("keep") or not any(m.start() - b < w and a - m.end() < w for a, b, w in at) or \
                    self._address(m):
                return m.group()
            return self._put(m.group(), "[code hidden]")
        lines[i] = _NUMBERS.sub(one, ln)
        # "otp?" and, as its own message, "482913". The number under "Amount" is not the code.
        for j in range(max(0, i - 2), min(len(lines), i + 3)):
            if j == i or (j != i + 1 and j and _LABEL_AMOUNT.search(lines[j - 1])):
                continue
            lines[j] = self._swap(_ALONE, lines[j], "[code hidden]",
                                  lambda m, raw: not re.fullmatch(r"(?:19|20)\d\d", raw))
        if i + 1 < len(lines) and re.search(rf"{_CVV}\W*$", ln, re.I):
            lines[i + 1] = self._swap(_CVV_ALONE, lines[i + 1], "[code hidden]")
        if i + 1 < len(lines) and _CODE_LAST.search(low):
            lines[i + 1] = self._swap(_CAPS_ALONE, lines[i + 1], "[code hidden]")
        if _BACKUP_RX.search(ln):
            lines[i] = self._swap(_BACKUP_IN, lines[i], "[code hidden]")
            miss = 0
            for j in range(i + 1, min(len(lines), i + 40)):
                was, lines[j] = lines[j], self._swap(_BACKUP_LINE, lines[j], "[code hidden]")
                miss = 0 if lines[j] != was or "[code hidden]" in was else miss + 1
                if miss > 2:
                    break


def mask(text: str, private: bool = False, inbox: bool = False) -> str:
    """One text without its secrets. inbox: words of a mail, a chat, an SMS or a notification.

    Known limit: a password that nothing names is seen only right after a login name or an address, and only with a
    small letter, a capital, a digit and a sign in it (_PASS_PAIR). "ravi rosewood99" stays."""
    return Hide(private, inbox)(text)


# ---- his own words, as they are written down ----------------------------------------------------
# "Remember, the gate code is 482913": the command log and the memory file keep his words without
# the code. Only what he calls a code, a PIN, a password, a card or an account number is taken
# out; every other number and word stays to the letter.

_IS = rf"(?:is|was|hai|{_HI['is']})(?!\w)|[:=]"
_ABOUT = r"(?: (?:for|of|to|on|at) (?:[\w'\u2019]+ ){0,4}?[\w'\u2019]+)?"
_DOOR = (r"(?:gate|door|lock|locker|unlock|alarm|safe|vault|entry|entrance|access|security|wi-?fi|society|building|"
         r"lift|garage|house|home|office|bag|suitcase|phone)")
_END = r"(?![\w\u0900-\u097f])"               # a vowel sign of Hindi letters is no \w
# A digit said as a word: English, Hindi in our letters, and both in Hindi letters.
_DIGITS = (r"zero|oh|one|two|three|four|five|six|seven|eight|nine|shu+nya?|shoonya|sifar|ek|do|teen|tin|chaa?r|paa?n?ch|"
           r"chh?(?:e|ah?|eh|ay)|saa?t|aa?th|nau|"
        "\u091c\u093c\u0940\u0930\u094b|\u092a\u093e\u0928\u094d\u091a|\u0936\u0942\u0928\u094d\u092f|"
        "\u0938\u093f\u0915\u094d\u0938|\u091c\u0940\u0930\u094b|\u0925\u094d\u0930\u0940|"
        "\u0928\u093e\u0907\u0928|\u092a\u093e\u0901\u091a|\u092a\u093e\u0902\u091a|\u092b\u093e\u0907\u0935|"
        "\u0938\u0947\u0935\u0928|\u091a\u093e\u0930|\u0924\u0940\u0928|\u092b\u094b\u0930|\u0938\u093e\u0924|"
        "\u0906\u0920|\u090f\u0915|\u090f\u091f|\u091b\u0903|\u091b\u0939|\u091b\u0947|\u091f\u0942|"
        "\u0926\u094b|\u0928\u094c|\u0935\u0928|\u091b")
_ONE = rf"(?:(?:{_DIGITS}){_END})"
_NUM = (rf"(?:(?:{_DIGITS}|ten|eleven|twelve|(?:thir|four|fif|six|seven|eigh|nine)teen|"
        rf"(?:twen|thir|for|fif|six|seven|eigh|nine)ty){_END})")


def _aloud(least: int) -> str:
    return rf"(?:(?:double |triple )?{_NUM}[ ,-]+){{{least - 1},11}}(?:double |triple )?{_NUM}"


_ALOUD, _ALOUD_4 = _aloud(3), _aloud(4)
_SAID = (r"(?P<x>\d(?:[ -]?\d){2,11}(?![\d%]|[.,:/]\d)|(?-i:(?=[A-Z]{0,9}\d)[A-Z0-9]{4,10})(?!\w)|"
         rf"{_ALOUD})")
_SAID_CODE = re.compile(
    rf"(?:^|\n|[^\w\s]\s*|\b(?!(?:{_OTHER_CODE}|exit|return|key|vk|scan|close|reason|response|result)\b)[\w'\u2019]+ | (?={_HI['code']}))(?:code|combination|(?<!{_HI['pin']} ){_HI['code']}){_ABOUT}\s*(?:{_IS}|(?<={_HI['code']}))\s*{_SAID}|"
    rf"\b(?:(?:{_DOOR}|my|mera|meri|apna) (?:code|combination)|(?:gate|door|lock|locker|alarm|safe|phone) pin) (?P<y>{_CODE}|{_ALOUD})|"
    # "Code four eight two nine", without an "is": only number words, and four of them.
    rf"(?:^|\n|[^\w\s]\s*|\b(?!(?:{_OTHER_CODE}|exit|return|key|vk|scan|close|reason|response|result)\b)[\w'\u2019]+ | (?={_HI['code']}))"
    rf"(?:code|combination|(?<!{_HI['pin']} ){_HI['code']})(?: (?:number|no\.?))? (?P<z>{_ALOUD_4})", re.I)
_SAID_PIN = re.compile(
    # Six digits after "pin" alone are a place's ("Pune, PIN 411001"); after "my pin is" they are his.
    rf"(?:{_CUE}|\bpin\b(?! ?code)|{_HI['pin']}(?! ?{_HI['code']})){_ABOUT}\s*(?!:)(?:{_IS})\s*{_SAID}|"
    rf"(?:\bpin(?: ?code{_ABOUT}\s*(?:{_IS}))?|{_CUE})\W{{0,3}}(?P<y>\d{{4}}(?! ?\d)|\d \d \d \d(?: \d)*(?!\d)|{_ALOUD})|"
    rf"(?:\bpin (?:number|no\.?)|{_HI['pin']}|\bpass ?(?:word|code)|{_HI['password']}) (?P<z>{_ALOUD})", re.I)
# "Four eight two nine is the gate code", "chaar paanch do ek mera pin hai".
_SAID_THEN = re.compile(
    rf"(?<!\w)(?P<x>{_ALOUD_4}),? (?:(?:is|was|hai|{_HI['is']}),? )?(?:my|mera|mere|meri|the|your|aapka|apna|our|hamara|{_HI['your']}) "
    rf"(?:(?!{_OTHER_CODE} ?code)[^\s,.]+ ){{0,3}}?(?:pin(?! ?code)|code|combination|otp|pass ?(?:word|code)|{_HI['pin']}|{_HI['code']}|"
    rf"{_HI['otp']}|{_HI['password']}){_END}", re.I)
# The tax number as he says it, in any letters: five letters, four digits, a letter.
_SAID_PAN = re.compile(
    rf"(?:\bpan|\u092a\u0948\u0928){_END}(?: ?card| \u0915\u093e\u0930\u094d\u0921)?(?: (?:number|no\.?|\u0928\u0902\u092c\u0930))?{_ABOUT}\s*(?:{_IS})?\s*"
    rf"(?P<x>(?:[a-z][ .-]*){{5}}(?:(?:\d|{_ONE})[ ,.-]*){{4}}[a-z]){_END}", re.I)
# "Recovery key: ABCD-EFGH-IJKL-MNOP": all of its groups, letters only too.
_LONG_KEY_AT = re.compile(r"\b(?:recovery|backup|secret|security|unlock|master|emergency|rescue) (?:key|code)s?\b|"
                          r"\b(?:product|licen[cs]e|activation|serial|windows|office) keys?\b", re.I)
_LONG_KEY = re.compile(rf"(?i:{_LONG_KEY_AT.pattern})[^\n]{{0,40}}?(?:\n\W*)?\b(?P<x>[A-Z0-9]{{4,8}}(?:[-\u2010-\u2014][A-Z0-9]{{4,8}}){{2,9}})(?![\w-])")
# One digit in each line, as a code stands in its six little boxes; and a code written in words.
_CODE_NAME = r"(?:otp|passcode|(?:verification|security|one[- ]time|login|sign-?in) (?:code|password|pin)|" + _HI["otp"] + ")"
_ONE_EACH = re.compile(rf"(?:{_CODE_NAME}|\b(?:code|pin))\W*\n\W*(?P<x>\d(?:[ \t]*\n[ \t]*\d){{3,7}})(?![ \t]*[\w.,:/])", re.I)
_CODE_ALOUD = re.compile(rf"(?<!\w){_CODE_NAME}\W{{0,3}}(?:(?:is|hai|{_HI['is']})\W{{0,3}})?(?P<x>(?:{_ONE}[ ,-]+){{3,9}}{_ONE})", re.I)
_CODE_DOTS = re.compile(r"(?<!\w)o\. ?t\. ?p\b\.?\W{0,3}(?:(?:is|hai|no|number)\b\W{0,3})?(?P<x>\d(?:[ -]?\d){3,7})(?![\w])", re.I)
# What may follow "the password is" without being one: how it is, or where.
_STATE = (r"(?:not|no|never|expir\w*|in|on|at|under|inside|with|wrong|incorrect|invalid|valid|correct|right|working|"
          r"broken|blocked|locked|lost|ready|here|there|gone|missing|done|still|already|now|about|due|late|old|new|good|"
          r"bad|fine|too|very|just|only|really|also|always|being|going|a|an|the|my|your|his|her|ho|kal|kya|nahi|nhi|abhi|"
          r"galat|sahi|needed|required|saved|set|asked|shown|showing|hidden|same|that|this|what|where|to|for|from|"
          r"weak|strong|long|short|stored|written|kept|changed|reset|mandatory|optional|empty|blank)(?![\w'])")
_SAID_PASS = re.compile(
    rf"(?:\bpass ?(?:word|code|phrase|key)|\bpwd\b|{_HI['password']}){_ABOUT}\s*(?:{_IS})\s*(?!{_STATE})"
    r"(?P<x>[^\s\[,;\u2022][^\s,;]*(?: (?!(?:and|or|but|then|so|please|hai|for|to|on|in|is)\b)[^\s,;]+){0,5})", re.I)
_SAID_CARD = re.compile(rf"\b(?P<x>(?:(?:double |triple )?{_ONE}[ ,-]+){{12,18}}(?:double |triple )?{_ONE})", re.I)
_LEAVE = {"t", "audio", "time", "id", "source", "mode", "tool", "by", "model"}


class _Said(Hide):
    """The secrets in all the texts of one command: said in one of them, hidden in each."""

    def look(self, text: str) -> str:
        t = _ODD_AT.sub(lambda m: m.group().translate(_ODD), text) if not text.isascii() else text
        first = t
        t = self._swap(_SAID_PASS, t, "[hidden]")
        t = self._swap(_SAID_CARD, t, "[number hidden]")
        t = self._swap(_SAID_CODE, t, "[code hidden]")
        t = self._swap(_SAID_PIN, t, "[code hidden]")
        t = self._swap(_SAID_THEN, t, "[code hidden]")
        t = self._swap(_SAID_PAN, t, "[number hidden]")
        t = self._swap(_ID_CARD, t, "[number hidden]")
        for raw, to in list(self.found.items()):     # "4829 1377" here, "48291377" there
            if len(d := re.sub(r"\D", "", raw)) >= 4 and re.fullmatch(r"[\d -]+", raw):
                t = re.sub(r"(?<![\w.,])" + r"[ -]?".join(d) + r"(?!\w|[.,]\d)", lambda m, to=to: to, t)
        t = self(t)
        return text if t == first else t


def _over(value, one, key: str = "", args: bool = False):
    if isinstance(value, str):
        return value if key in _LEAVE else one(value)
    if args and type(value) is int:          # {"code": 482913}; never a time or a count of the row
        return value if one(str(value)) == str(value) else one(str(value))
    if isinstance(value, dict):
        out = {k: _over(v, one, str(k), args or k == "args") for k, v in value.items()}
        name, text = value.get("name"), value.get("text")
        if isinstance(name, str) and isinstance(text, str) and out["text"] == text:
            named = f"{name} is {text}"      # {"name": "gate code", "text": "482913"}
            if name and one(named) != named and "/" not in text and "\\" not in text:
                out["text"] = "[hidden]"
        return out
    if isinstance(value, (list, tuple)):
        return type(value)(_over(v, one, key, args) for v in value)
    return value


def said(value):
    """His own words, or one row of the command log, as they may be written down. A row that can't
    be looked through is not written with its words."""
    try:
        hide = _Said()
        _over(value, hide.look)              # first all its secrets, then each of its texts
        return _over(value, hide.look)
    except Exception as e:                   # never its words: they may be the secret
        log.warning("titlemask: his words could not be looked through (%s)", type(e).__name__)
        return _over(value, lambda t: GONE)


_MARK = re.compile(r"\[(?:(?:code|number|key|title) )?hidden\]|\[(?:card )?number ending \w{4}\]")


def hid(row) -> bool:
    """Did said() take something out of these words, or of what a row of the command log says he
    said and asked for? Nothing is learned from half a line."""
    if isinstance(row, dict):
        row = [row.get(k) for k in ("heard", "heard_2", "heard_hi", "args")]
    return bool(_MARK.search(row if isinstance(row, str) else str(row)))


class Lines(logging.Formatter):
    """data/jarvis.log's lines without the secrets he said: what was said in one line stays hidden
    in the next ones ("typing 739204") for a while. Kept in memory only."""
    HOLD_S = 300.0

    def __init__(self, *a, **kw):
        super().__init__(*a, **kw)
        self._held: dict[str, tuple[str, float]] = {}

    def _look(self, value):
        now, hide = time.monotonic(), _Said()
        self._held = {k: v for k, v in self._held.items() if v[1] > now}
        hide.found = {k: v[0] for k, v in self._held.items()}
        _over(value, hide.look)
        out = _over(value, hide.look)
        self._held.update({k: (v, now + self.HOLD_S) for k, v in hide.found.items()})
        return out

    def format(self, record: logging.LogRecord) -> str:
        r = copy.copy(record)
        try:
            if r.args:                       # a dict of a name and a text is looked at as one
                r.args = self._look(r.args)
            r.msg, r.args = self._look(r.getMessage()), None
            if r.exc_info and not r.exc_text:
                r.exc_text = self.formatException(r.exc_info)
            if r.exc_text:                   # the error's own words, not the lines of code
                r.exc_text = "\n".join(x if x.startswith(" ") else self._look(x) for x in r.exc_text.split("\n"))
        except Exception as e:               # never its words: they may be the secret
            r.msg, r.args = f"(a line that could not be looked through: {type(e).__name__})", None
            r.exc_info = r.exc_text = None
        return super().format(r)


def secret(text: str, name: str = "") -> bool:
    """Is there a code, a password, or a card or account number in it?"""
    row = {"name": str(name or ""), "text": str(text or "")}
    return said(row) != row
