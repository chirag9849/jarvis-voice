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

from . import agent, control_mail as mails
from .hinglish import romanize

EDIT = {"EditControl", "ComboBoxControl"}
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
_MONEY_PART = frozenset("""checkout buy payment payments pay billing wallet purchase spc upi
premium subscribe-premium paid_memberships membership memberships withdraw deposit
transfer fund-transfer addfunds add-funds trade""".split())
_MONEY_TITLE = re.compile(r"\b(?:check ?out|payment|billing|place (?:your )?order|net ?banking|"
                          r"fund transfer|upi)\b", re.I)
_MONEY_EXE = re.compile(r"bank|paytm|phonepe|gpay|zerodha|kite|groww|upstox|metatrader|terminal64|"
                        r"binance|coinbase|paypal|wallet|exodus|ledger|electrum|tws", re.I)
_STORES = re.compile(
    r"(?:^|\.)(?:amazon|flipkart|myntra|ajio|meesho|nykaa\w*|tatacliq|snapdeal|jiomart|bigbasket|"
    r"blinkit|zepto\w*|swiggy|zomato|ebay|etsy|walmart|aliexpress|temu|shein|bookmyshow|makemytrip|"
    r"goibibo|cleartrip|irctc|booking|airbnb|agoda|uber|olacabs|rapido|steampowered|epicgames|"
    r"udemy|pepperfry|croma|reliancedigital|ikea)\.[a-z]{2,4}(?:\.[a-z]{2})?$|"
    r"^(?:play|store|shop)\.google\.com$|(?:^|\.)store\.(?:apple|microsoft)\.com$", re.I)
_STORE_PART = frozenset("cart viewcart basket bag".split())
_CHATS = re.compile(
    r"^messages\.google\.com$|^messages\.android\.com$|(?:^|\.)(?:arattai\.in|"
    r"web\.whatsapp\.com|web\.skype\.com|element\.io|viber\.com|line\.me|wechat\.com|signal\.org|"
    r"mattermost\.com|zulipchat\.com|rocket\.chat|webex\.com)$|^(?:web|chat|messages?|messenger)\."
    r"(?!openai|gpt|deepseek|mistral|qwen)", re.I)
_MAILS = re.compile(r"^(?:mail|webmail|email|outlook|roundcube|owa)\.|(?:^|\.)(?:tutanota\.com|"
                    r"tuta\.com|fastmail\.com|hey\.com)$", re.I)
# A box for a message on a page nobody knows as a chat.
MESSAGE_BOX = re.compile(r"^\W*(?:(?:type|write|enter|send|new|text|rcs|your|a|an|to)\W+)*"
                         r"(?:messages?|sms|reply)\b", re.I)


def page_of(page: str, host: str) -> str:
    """agent.classify's kind of page, with the chat and mail sites that its list leaves out."""
    if page != "ok" or not host:
        return page
    return "chat" if _CHATS.search(host) else "look" if _MAILS.search(host) else page


def care_of(exe: str, host: str, parts, title: str, page: str) -> str:
    """"money" (a bank, broker, payment or checkout), "account" (another page that Jarvis never
    touches by itself), "store", or "". parts: the parts of the page's path."""
    if host:
        if agent.money_host(host) or any(agent._on(host, d) for d in _MONEY_SITES) or \
                _MONEY_PART & {x.lower() for x in parts}:
            return "money"
        if _STORES.search(host) or _STORE_PART & {x.lower() for x in parts}:
            return "store"
    elif _MONEY_EXE.search(exe or "") or page == "blocked" and _MONEY_TITLE.search(title or ""):
        return "money"
    return "account" if page == "blocked" else ""


@dataclass(frozen=True)
class Risk:
    kind: str                      # "B" or "C"
    what: str                      # send, post, call, pay, delete, cancel, security, access ...
    money: bool = False
    for_good: bool = False
    why: str = ""                  # the words on the page that say so, when the name doesn't


# These are often free: money only where the page shows a price or a payment.
_MAYBE_FREE = re.compile(
    r"^\W*(?:finish|complete|finali[sz]e|confirm|submit|make|request|secure|book|schedule|"
    r"(?:continue|proceed)(?: to| with)?)\b.{0,30}\b(?:appointments?|enroll?ment|demo|"
    r"consultation|visit|viewing|test drive|call(?: ?back)?|meeting|interview|slot)"
    r"(?: (?:now|online|for .{1,30}))?\W*$", re.I)
_PAY_STEP = re.compile(
    r"(?<!no )(?<!without )(?<!no online )\bpayment\b(?! (?:is )?(?:not|isn))|"
    r"\bpay (?:now|with|online|using)\b|\bcard (?:number|ending)\b|\bcvv\b|\bupi\b|"
    r"\bcheck ?out\b|\bamount (?:due|payable)\b", re.I)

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


# What a word of agent.HARD, or one of the lists below, is about. The first that fits counts.
# The Hindi ones are Hinglish as people write it and as clean() spells Devanagari.
_DO = r"(?: (?:kar\w*|kijiye|do|den|dijiye|abhi|now|it|this))*"
# A booking that this button finishes, whatever verb it has: it may charge his card at once.
_BOOKS = (r"(?:finish|complete|finali[sz]e|confirm|submit|place|make|secure|hold|guarantee|"
          r"(?:continue|proceed)(?: to| with)?|(?:i'?ll|request to|go ahead and))"
          r" (?:(?:and|&) )?(?:\w+ ){0,2}?(?:bookings?|book|reservations?|reserve|stay|seats?|"
          r"rooms?|ride|cab|trip|rental|order|purchase|check-?out|tickets?)"
          r"(?: (?:now|for .{1,30}))?\W*$")
_HINDI = [(k, re.compile(rf"\b(?:{p})\b", re.I)) for k, p in (
    ("pay", r"(?:pais[ae]|money|rupa?ye|rupay) (?:bhej|de|transf|add|dal|nikal)\w*|bhuga?ta?n|"
            r"kh?arid(?:o|en|e|na|iye|ein|lo|do)|(?:ordar|buk|richarj|pement|transa?far)|"
            r"nivesh|bech(?:o|en|na|iye|ein|do)|(?:order|book|recharge|payment|pay) kar\w*|"
            r"abhi khar\w+|(?:booking|buking|reservation|aarakshan|arakshan) "
            r"(?:pur[aei]|poor[aei]|pakk[aei]|confirm|kanpharm) kar\w*"),
    ("delete", r"hata(?:o|en|ye|yen|yein|iye|ein|na|do)|mita(?:o|en|ye|yen|yein|iye|ein|na|do)|"
               r"dilit|(?:delete|remove|clear|saaf) kar\w*|nikal do"),
    ("cancel", r"radd|kai?nsal|cancel kar\w*|sadasyata chho\w+"),
    ("send", r"bhej(?:o|en|e|na|iye|ie|ein|do|den|dijiye)?|send kar\w*|send"),
    ("post", r"sheyar|sajha|prakashit|tippani|ripo?rt|(?:post|share|publish|comment) kar\w*"),
    ("call", r"kol|(?:call|phone|fon) (?:kar|laga)\w*"),
    ("run", r"instol|(?:install|run|chalu) kar\w*"),
    ("access", r"anumati|ijazat|(?:allow|permission) (?:kar|de)\w*"),
    ("terms", r"sahamat|sehmat|sv?w?ikar|manzoor|manjoor"),
    ("security", r"pasavard"),
    ("other", r"pushti|(?:confirm|submit) kar\w*|jama(?: kar\w*)?|sabamit|lagu kar\w*|"
              r"blok|block kar\w*"),
)]
# A book to read, not a booking: "Book list", "Book club notes". What one books (a table, a cab, tickets) is never in here.
A_BOOK = r"book (?:review|shop|store|club|shelf|list|report|summary|note|cover|chapter|title|author|fair|value|recommendation)s?\b" \
         r"(?!\W+(?:now|online|today|tickets?|seats?|slots?|visits?|appointments?)\b)"
_WHAT = [(k, re.compile(p, re.I)) for k, p in (
    ("cancel", r"^\W*(?:cancel|unsubscribe|end)\b(?!\W*and\b)"),
    ("other", r"^\W*submit (?:\w+ )?tickets?\W*$"),      # to a help desk
    ("pay", rf"^\W*{_BOOKS}"),
    ("pay", r"\b(?:buy|purchase|pay|payment|check ?out|order|premium|upgrade|trial|donate|transfer|"
            rf"upi|add money|recharge|withdraw|rent|renew|(?!{A_BOOK})book|reserve|membership|subscribe|"
            r"re-?order|pre-?order|auto ?pay|add (?:funds|cash|balance)|donation|"
            r"become a|complete (?:\w+ )?(?:booking|reservation)|(?:swipe|slide) to|"
            r"request (?:\w+ )?(?:uber\w*|ola\w*|ride|cab|taxi|auto|trip|pick ?up|driver)|"
            r"send (?:money|₹|rs\b|\$|€|£)|(?:sell|invest|bid|bet|redeem|top ?up|pledge)\b|"
            r"place (?:a |an |your |the )?(?:bid|bet|order|trade))"),
    ("delete", r"\b(?:delete|remove|trash|erase|discard|clear|bin|unsend|format|factory|wipe|"
               r"overwrite|destroy|purge|terminate|truncate|shred|drop|force)\b|"
               r"\breplace\b.*\b(?:files?|folders?|existing|destination)\b"),
    ("cancel", r"\b(?:cancel|unsubscribe|end)\b"),
    ("unsaved", r"without saving|don['\u2019]?t save|do not save|(?:close|leave|exit|quit) anyway|"
                r"leave (?:site|page)"),
    ("call", r"\bcall|\bdial\b|\bjoin\b|\bgo live\b"),
    ("send", r"\bsend\b|\binvite\b"),
    ("post", r"\b(?:re)?post\b|publish|comment|review|\brate\b|tweet|share|story|forward|reply|"
             r"\breport\b"),
    ("security", r"password|passcode|security|privacy|2-step|two-step|verification|recover|"
                 r"deactivate|account"),
    ("run", r"\binstall|uninstall|\brun\b|open anyway"),
    ("power", r"restart|reboot|shut ?down|reset|sign out of all"),
    ("access", r"\brevoke\b|\ballow\b|grant|authori[sz]e|give access|\bpublic\b|anyone with"),
    ("terms", r"accept|agree|consent"),
)]
# More that waits, besides agent's list: only as the first words of a button, or a whole name.
_MORE = re.compile(
    rf"^\W*(?:{_BOOKS}|"
    r"re-?order\b|pre-?order\b|(?:set ?up |turn on |enable )?auto ?pay\b|recharge\b|"
    r"add (?:funds|money|cash|balance)\b|top ?up\b|become an? (?:\w+ )?(?:member|patron|backer|"
    r"subscriber|supporter)|complete (?:\w+ )?(?:booking|order|purchase|payment|reservation)|"
    r"(?:swipe|slide) to (?:pay|order|book|buy|confirm|accept)|"
    r"request (?:an? |your |the )?(?:uber\w*|ola\w*|ride|cab|taxi|auto|trip|pick ?up|driver)|"
    r"clear (?:the |this |all )?(?:chats?|conversations?|messages?|everything|all)\b|overwrite|"
    r"replace\b.*\b(?:files?|folders?|existing|destination)\b|destroy|purge|terminate|truncate|"
    r"shred|drop (?:the )?(?:table|database|schema|column|index|collection)|"
    r"force[- ](?:push|delete|stop|quit|remove|merge)|revoke|"
    rf"(?!{A_BOOK})book(?: now| (?:\w+ ){{0,3}}tickets?| appointment| (?:a |this |my )?\w+)?\W*$|book now|reserve|"
    r"order(?: now| again)?\W*$|subscribe|unsubscribe|start subscription|schedule send|invite|"
    r"grant|"
    r"authori[sz]e|allow\b|(?:i )?(?:have )?(?:read (?:and )?)?"
    r"(?:accept|agree|consent)\b|run\b(?! ?time)|open anyway|end task|"
    r"restart|reboot|shut ?down|"
    r"turn off (?:pc|computer|this)|format\b(?! (?:text|cells?|painter))|wipe|"
    r"reset\b(?! (?:filters?|zoom|view|search|layout|selection))|submit|apply now|easy apply|"
    r"join (?:now|meeting|call)|(?:audio|voice|video)(?: call)?\W*$|call\b(?! (?:log|history))|"
    r"dial\b|cancel (?:\w+ ){0,3}(?:order|booking|subscription|plan|membership|ticket|trip|"
    r"transfer|payment)|sign out (?:of )?(?:all|everywhere)|give access|"
    r"add (?:as )?(?:collaborator|member|editor|admin))", re.I)
# The same for real buttons only: as a link or a list row they are a page or a title.
_BUTTON = re.compile(
    r"^\W*(?:sell\b(?! (?:on|with|in)\b)|invest\b(?! in us)|bid|bet|redeem|"
    r"top ?up|pledge|claim|approve|exercise|square off|"
    r"place (?:a |an |your |the )?(?:bid|bet|order|trade)|e-?sign|sign (?:and|&|the|document)|"
    r"(?:make|set) (?:\w+ )?public|go public)\b|\bsubmit\b|\banyone with (?:the|this) link\b|"
    r"\bmake (?:it |this )?public\b", re.I)
_FILTER = re.compile(r"\b(?:cart|bag|basket|balance|total|cashback|wallet|"
                     r"under|below|above|over|up ?to|off|less|more|from .* to|min|max|save|"
                     r"filter|range|any)\b|\d\s*(?:-|\u2013|to)\s*\D?\d", re.I)
_UNSAVED = dict(_WHAT)["unsaved"]
# A button that only says yes, and the text right beside it that says to what: a question, or a line
# that begins with the deed ("Pay Rs 450", "This will remove ...").
_YES = re.compile(r"\W*(?:(?:yes|ok|okay|continue|proceed|done|finish|complete|go(?: ahead)?|next|"
                  r"confirm|submit|start|got it|i understand|accept|allow|agree|i (?:accept|agree))"
                  r"(?:,? (?:and |& )?(?:continue|close|proceed))?)\W*", re.I)
_TO_WHAT = re.compile(
    r"^\W*(?:(?:please|you (?:will|are about to|are going to)|this (?:will|deletes|removes)|"
    r"confirm(?: to)?|click .{1,20}to|place|complete|your)\W+){0,2}(?:pay|place|buy|purchase|order|"
    r"transfer|send|delete|remove|erase|clear|wipe|publish|post|share|invite|install|uninstall|"
    r"cancel|book|subscribe|renew|upgrade|donate|withdraw|sell|deactivate|reset)\b(?!ed)|"
    r"\?\W*$|\bwill be (?:\w+ )?(?:\w+ed|sent|paid|sold)\b|\bsign (?:me |you )?out\b", re.I)
_CAPTCHA = re.compile(r"captcha|not a robot|(?:i am|you are|you're) (?:a )?human", re.I)
_COOKIES = re.compile(r"\bcookies?\b", re.I)
# Buttons that say nothing themselves: what they do is written beside them.
_NEUTRAL = re.compile(r"^\W*(?:yes|ok|okay|continue|proceed|next|done|finish|complete|go|"
                      r"i understand|got it|no|confirm|submit|start|turn on|enable)\b", re.I)
_COMMITS = re.compile(r"^\W*(?:yes|ok|okay|continue|proceed|done|finish|complete|go ahead|"
                      r"confirm|submit)\b", re.I)
_AROUND_BAD = re.compile(
    r"permanently|\bfor good\b|can(?:'|\u2019)?(?:no)?t be undone|"
    r"\b(?:delete|erase|uninstall|discard|wipe)\b.{0,60}\?|wants? (?:to )?access|"
    r"access to your|\blicen[cs]e agreement\b|you (?:agree|accept|consent) to|"
    r"unsaved changes|save (?:your |the |my )?changes|"
    r"(?:want to|sure).{0,30}\b(?:send|buy|pay|remove|cancel|install|restart|leave|post)\b", re.I)
_TERMS = re.compile(r"agreement|agree|accept|consent", re.I)
_PAYING = re.compile(r"\b(?:total|payable|to pay|you pay|amount due|order summary|"
                     r"card ending|pay with|paying|(?:will|to) be (?:charged|billed|debited)|"
                     r"(?:are|gets?|get) (?:charged|billed|debited))\b|"
                     r"^\W*pay (?:(?:rs|inr|usd|aed)\b|[\u20b9$\u20ac\u00a3])\W*\d", re.I)
# Looking around on a page about money or an account: only with these first words, and with no
# word of doing something after them.
_LOOKS = re.compile(
    r"^\W*(?:(?:view|show|see|read|details?|statements?|history|transactions?|passbook|balances?|"
    r"accounts?|overview|summary|dashboard|home|previous|next page|filter|sort|search|find|help|"
    r"faqs?|expand|collapse|recent|activity|holdings?|positions?|portfolio|watch ?lists?|charts?|"
    r"orders?|invoices?|receipts?|bills?|profile|notifications?|all|today|this month|last month|"
    r"learn more|know more|dekh\w*|khoj\w*|vapas|wapas|pichh?a?la)\b|"
    r"(?:back|go back|close|hide|dismiss|more|menu|refresh|reload|not now|skip|maybe later|"
    r"page \d+|band kar\w*)\W*$)", re.I)
_ACTS = re.compile(
    r"\b(?:pay|buy|sell|purchase|transfer|send|withdraw|redeem|invest|approve|authori\w+|confirm|"
    r"delete|remove|erase|unsubscribe|subscribe|submit|accept|agree|allow|grant|share|post|"
    r"publish|report|block|call|join|renew|upgrade|(?:de)?activate|disable|install|uninstall|run|"
    r"sign|order now|place|invite|password|public)\b", re.I)
_CHANGES = re.compile(r"\b(?:add|change|edit|update|open|set|start|stop|link|settle|exit|convert|"
                      r"claim|apply|repay|lock|freeze|modify|cancel|close|enable|move|switch|make|"
                      r"new|request|raise|register)\b", re.I)
# Known harmless on a chat, mail or account page, by the first words.
_HARMLESS = re.compile(
    r"^\W*(?:open|search|find|filter|sort|view|show|see|read|hide|expand|collapse|preview|zoom|"
    r"scroll|refresh|reload|full ?screen|exit full ?screen|play|pause|mute|unmute|volume|captions?|"
    r"subtitles?|speed|skip|minimi[sz]e|maximi[sz]e|restore|back|go back|go to|jump to|next|"
    r"previous|newer|older|first|last|page|more|menu|main menu|"
    r"navigation|options?|settings|help|home|inbox|"
    r"sent|drafts?|spam|starred|important|snoozed|archive|unarchive|all mail|categories|labels?|"
    r"folders?|favou?rites?|chats?|calls|status|"
    r"updates|channels?|communities|contacts?|people|groups?|"
    r"notifications?|activity|calendar|teams|files|profile|media|info|details?|compose|"
    r"new (?:mail|message|email|chat|conversation|tab|window)|reply|reply all|reply to all|"
    r"select|deselect|clear selection|mark|star|unstar|pin|unpin|like|unlike|follow|unfollow|"
    r"snooze|move|move to|copy|cut|paste|undo|redo|print|save|save draft|emojis?|gifs?|attach\w*|"
    r"insert|formatt?ing|bold|italic|underline|strike\w*|font|text colou?r|align\w*|bullet\w*|"
    r"number\w*|indent|outdent|quote|format|edit|toggle|switch to|sign in|log ?in|sign out|"
    r"log ?out|add to (?:cart|bag|basket|wish ?list|favou?rites|calendar|playlist|library|queue)|"
    r"wish ?list|cart|basket|bag|size|colou?r|qty|quantity|increase|decrease|"
    r"minus|plus|react\w*|load (?:more|earlier|older|previous|newer)|"
    r"(?:apply|remove) (?:coupons?|offers?|filters?)|"
    r"check (?:delivery|availability|pin ?code)|image|photo|picture|"
    r"slide|video|thumbnail|description|specifications?|offers?|"
    r"ratings?|deliver to|change (?:address|location|language|view)|language|translate|"
    r"dekh\w*|khoj\w*|khol\w*|vapas|wapas|agal[ai]|pichh?a?l[ai]|aage|peeche|"
    r"(?:close|cancel|dismiss|done|got it|not now|no thanks|no|later|maybe later|band kar\w*|"
    r"close (?:the )?(?:(?:navigation|main|side|search|chat|filter) )?(?:menu|panel|chat|"
    r"dialog|popup|window|tab|search|preview|sidebar|details|this)|\d{1,3})"
    r"\W*$)(?:\b|\W*$)", re.I)
# On a store's pages: what a button does there that isn't looking, choosing or the cart.
_STORE_ACTS = re.compile(
    r"\b(?:order(?! (?:history|details|by))|buy|pay|check ?out|place|subscribe|confirm|delete|"
    r"account|(?:change|edit|update|add|new|save|use|deliver to) (?:\w+ ){0,3}address|"
    r"save (?:and|&) continue)\b", re.I)
_BARE = re.compile(r"^\W*(?:open|close|cancel|go back|back)(?: (?:the )?(?:menu|panel|dialog|"
                   r"window|search|details|preview|sidebar))?\W*$", re.I)
_KEEPS = re.compile(r"\b(?:save|toggle|select|mark|sign|log)\b", re.I)
_MOVES_ON = re.compile(r"^https?://[^\s?#]+", re.I)
_LINK_ACTS = re.compile(r"unsub|delete|remove|confirm|approve|accept|verify|activate|pay|buy|"
                        r"checkout|logout|signout|cancel|action=|token=|vote|rsvp|optin|opt-in|"
                        r"optout|opt-out", re.I)
_FOR_GOOD = re.compile(r"permanent|for good|forever|\bempty\b|delete all|for everyone|factory|"
                       r"account|clear|erase|wipe|format|unsend", re.I)
_DRAFTS = re.compile(r"^\W*(?:reply|reply all|reply to all|forward|compose|new (?:mail|message|"
                     r"email))\W*$", re.I)
_MAIL_DELETES = re.compile(r"\b(?:delete|bin|trash)\b", re.I)


def what_of(text: str) -> str:
    return next((k for k, p in _WHAT if p.search(text or "")), None) or \
        next((k for k, p in _HINDI if p.search(text or "")), "other")


def _hindi(n: str, role: str) -> str:
    """The kind of a Hindi label, "": none. A list row or a link counts only when it says
    nothing else (it may be a song or an article)."""
    for k, p in _HINDI:
        m = p.search(n)
        if m and (role in agent.COMMAND_TYPES and (m.start() <= 1 or len(n.split()) <= 4) or
                  re.fullmatch(rf"\W*{p.pattern}{_DO}\W*", n, re.I)):
            return k
    return ""


def _price(n: str, role: str) -> bool:
    """A button that is only a price ("\u20b9499", "Rent for \u20b999"), not a filter."""
    return role in ("ButtonControl", "MenuItemControl", "SplitButtonControl") and \
        len(n.split()) <= 4 and len(amounts([n])) == 1 and not _FILTER.search(n)


def _own(name: str, role: str, page: str, host: str) -> tuple[str, str] | None:
    """(what, the words) when this name alone says that the step waits."""
    n = clean(name)
    if not n:
        return None
    if page in ("look", "chat") and _DRAFTS.match(n):
        return None                                  # opens a draft: sending it waits
    if role in EDIT or role == "TabItemControl" and re.fullmatch(r"\W*(?:reviews?|insert)\W*", n, re.I):
        return None                                  # only the cursor goes there; a tab of the ribbon opens
    if re.fullmatch(r"\W*(?:clear|reset|remove)(?: all)?(?: the| my)? filters?\W*", n, re.I):
        return None                                  # the list shows everything again
    w, hindi = agent.risky_label(n, role), _hindi(n, role)
    if w:
        return "pay" if "pay" in (what_of(n), hindi) else what_of(w), n
    if hindi:
        return hindi, n
    if _price(n, role):
        return "pay", n
    if role in agent.COMMAND_TYPES and len(n.split()) <= 7 and _BUTTON.search(n):
        return what_of(n), n
    short = role in agent.COMMAND_TYPES or len(n.split()) <= 3
    if short and not _CONSENT.fullmatch(n.replace("-", " ")) and (
            _MORE.match(n) or _UNSAVED.search(n)):
        plain = re.fullmatch(r"\W*(?:un)?subscribed?(?: to .{1,60})?\W*", n, re.I)
        if plain and agent._on(host or "", "youtube.com") and not re.search(
                r"premium|member|music|plan|\btv\b|\d", n, re.I):
            return None                              # a channel: like a follow
        return what_of(n), n
    if agent.EXEC_RE.search(n):
        return "run", n
    return None


# In a store "Get", "Update" and "Add to Brave" put a program on the PC, like "Install".
_APP_STORES = re.compile(r"^(?:apps\.microsoft\.com|play\.google\.com|chromewebstore\.google\.com|"
                     r"addons\.(?:mozilla\.org|opera\.com)|microsoftedge\.microsoft\.com|"
                     r"apps\.apple\.com|store\.(?:steampowered|epicgames)\.com|"
                     r"marketplace\.visualstudio\.com)$", re.I)
_STORE_EXES = {"winstore.app.exe", "steam.exe", "epicgameslauncher.exe"}
_GETS = re.compile(
    r"\W*(?:(?:get|install|update|download|reinstall|add|try|upgrade)"
    r"(?: (?:it|now|all|app|apps?|game|again|free|for free|for windows|(?:in|from) (?:the )?"
    r"(?:microsoft )?store(?: app)?|to (?:brave|chrome|edge|firefox|opera|desktop|library)|"
    r"extension|this|the|on (?:this|more) devices?))*|free(?: trial)?|"
    r"(?:play|open) (?:now )?(?:in|on) (?:steam|store app))\W*", re.I)


def installs(name: str, exe: str, host: str, title: str) -> bool:
    """Does this button of an app store put a program on the PC?"""
    store = _APP_STORES.search(host) if host else exe in _STORE_EXES or \
        exe in agent.APP_HOSTS and re.match(r"\W*microsoft store\b", title or "", re.I)
    return bool(store) and _GETS.fullmatch(clean(name)) is not None


def wipes(name: str) -> bool:
    return _FOR_GOOD.search(clean(name)) is not None


def risky(name: str, role: str = "ButtonControl", page: str = "ok", host: str = "") -> str:
    """What this label alone says that waits ("send", "pay" ...), "" for none."""
    got = _own(name, role, page, host)
    return got[0] if got else ""


def presses(role: str) -> bool:
    """A control that Enter or Space presses when the cursor is on it."""
    return role in agent.COMMAND_TYPES | agent.NAV_TYPES | {
        "RadioButtonControl", "ImageControl", "CustomControl", "GroupControl", "DataItemControl"}


# A button that surely takes nothing in a box along.
_STAYS = re.compile(
    r"^\W*(?:(?:open|close|cancel|hide|show|expand|collapse|zoom|scroll|refresh|reload|play|pause|"
    r"(?:un)?mute|volume|captions?|subtitles?|full ?screen|minimi[sz]e|maximi[sz]e|restore|back|"
    r"go back|previous|more|menu|main menu|navigation|options?|settings|help|home|clear|reset|"
    r"voice|mic\w*|filters?|sort|select|bold|italic|underline|emojis?|attach\w*|copy|undo|redo|"
    r"plus|minus|like|dislike|add to (?:cart|bag|basket|wish ?list))\b|search by (?:voice|image))",
    re.I)


def takes(name: str, role: str) -> bool:
    """Could pressing this send what stands in a box beside it (Search, Go, Next, Submit, an
    arrow without a name)? A tab, a menu, a link or a box to tick doesn't."""
    name = clean(name)
    return role in ("ButtonControl", "SplitButtonControl", "CustomControl", "ImageControl") and \
        (not _STAYS.match(name) or bool(re.search(
            r"\b(?:send|submit|search|go|ask|post)\W*$|(?:\band|&|,)\W+(?:send|submit|post|share|"
            r"publish|save|continue|apply)\b", name, re.I)))


# ---- is the whole label known? ------------------------------------------------------------------
# A label is harmless only when every word of it is known to be ("Cast your vote" begins like the
# player's "Cast"). The lists above say how such a label begins; these, what may follow.

# To look, to move about, to play: nothing is changed, whatever part of the page it is about.
_LOOKING = frozenset("""open view show hide see read expand collapse unfold preview zoom scroll
refresh reload search find filter filters sort go back jump load more next previous newer older
first last play pause resume watch listen continue rewind forward skip mute unmute toggle enable
disable turn minimise minimize maximise maximize restore exit full fullscreen close cancel dismiss
done later home menu page learn know all reading watching listening""".split())
_PARTS = frozenset("""page pages section sections menu menus navigation nav sidebar side bar panel
panels tab tabs window windows view views screen fullscreen full mode modes theme dark light list
lists grid gallery table tables column columns row rows map maps satellite terrain traffic layers
street chart charts graph image images photo photos picture pictures thumbnail thumbnails video
videos clip clips audio sound sounds music song songs track tracks album albums artist playlist
playlists queue episode episodes season seasons show shows movie movies trailer trailers intro
recap credits ad ads captions caption subtitles subtitle cc transcript lyrics volume speed playback
quality player autoplay miniplayer mini theater theatre shuffle repeat stream channel channels
comment comments reply replies reaction reactions like likes follower followers post posts story
stories article articles news headline headlines blog review reviews rating ratings question
questions answer answers faq faqs description details detail info information about specification
specifications spec specs features feature summary overview history activity notification
notifications inbox sent draft drafts spam starred important snoozed archive archived unread read
mail mails email emails message messages conversation conversations thread chat chats contact
contacts people person group groups community communities team teams file files folder folders
document documents attachment attachments pdf link links item items product products result results
option options setting settings filter filters category categories label labels tag tags search
searches box field button icon header footer content contents text body title titles paragraph line
lines slide slides sheet sheets cell cells note notes presenter outline ruler toolbar ribbon
gridlines guide guides help tips tour tutorial dashboard home homepage start top bottom left right
up down end beginning middle next previous older newer latest recent popular trending recommended
related similar other others additional extra shown hidden all more less fewer every each single
whole half short long small large big bigger smaller new old current original first second third
last today yesterday week weeks month months year years day days hour hours minute minutes seconds
min mins sec secs calendar agenda date dates time timeline schedule profile profiles cart basket
bag orders order wishlist favourites favorites saved downloads library collection collections
location locations place places direction directions nearby address route routes language languages
translation english hindi size sizes colour color colours colors price prices offer offers discount
discounts delivery availability store stores shop seller sellers statement statements transaction
transactions balance balances account accounts passbook holdings portfolio watchlist invoice
invoices receipt receipts bill bills report reports low high newest oldest lowest highest relevance
relevant rated popularity name type version versions voice mic camera code password hint zoom
actual fit width height percent open closed part parts chapter chapters exercise exercises word
words count reel reels shorts feed explore discover browse topic topics subject subjects course
courses lesson lessons class classes pin main quick earlier added modified edited trimmed quoted
liked""".split())
_JOINS = frozenset("""a an the this that these those of in on at for from with by as and or & my
your our its it is are me you t here there please out into only just page over""".split())
# What changes something, or is also an ordinary verb or noun: only with these words after it.
_THINGS = """image picture photo page screen view selection left right up down row rows column
columns table chart shape text cell cells link video slide object horizontally vertically clockwise
anticlockwise counterclockwise degrees box file files new line lines""".split()
_WITH = {k: frozenset(v.split() if isinstance(v, str) else v) for ks, v in {
    "stop": "video music song audio playback playing it this the loading reading "
            "speaking slideshow timer animation",
    "cast": "screen tab video to tv device",
    "record": "", "queue": "", "text": "box colour color size style styles effects wrap direction "
    "alignment align bigger smaller tool", "file": "menu tab name explorer size list details",
    "list": "view menu style box", "table": "view of contents menu tools styles",
    "rotate crop flip": _THINGS, "pen pencil brush brushes eraser fill shape shapes": [
        *_THINGS, "tool", "size", "colour", "color", "tools"],
    "insert": [*_THINGS, *"""comment note equation header footer symbol emoji tab menu function
               below above before after break number""".split()],
    "move": "to left right up down forward backward inbox archive folder",
    "copy": "link text url address image code this it to clipboard formatting format page path "
            "selection message all",
    "cut paste": "text here link formatting values special as plain image it selection match style",
    "select": "all none text size colour color row rows column columns file files image page a "
              "the option date language location cell",
    "deselect": "all text",
    "clear": "filter filters search selection formatting entry text query",
    "mark": "as read unread important not starred done all complete unimportant",
    "archive unarchive": "conversation conversations message chat mail email this thread",
    "star unstar pin unpin": "message conversation chat mail this tab to top starred not",
    "snooze": "message conversation until later tomorrow",
    "print": "page preview all this document",
    "save": "draft for later as image picture page link it this file to watch copy post video "
            "document changes",
    "attach": "file files photo photos image images document a from",
    "like unlike dislike react": "this it video post photo comment message to story along with",
    "follow unfollow": "", "reply": "all to message in thread comment", "forward": "seconds",
    "compose": "new mail message email", "new": "mail message email chat conversation tab window "
    "folder document note file line sheet slide search", "format formatting": "painter cells text "
    "menu options", "edit": "menu undo mode text", "undo redo": "typing last",
    "bold italic underline strikethrough font align": "text colour color size left right center "
    "centre name style bigger smaller", "quote": "text", "translate": "page to english hindi this "
    "message post", "change": "language location view theme colour color size quality speed layout "
    "font background zoom", "switch": "to view theme dark light mode tab language camera account",
    "add": "to cart bag basket wishlist wish list favourites favorites library queue playlist "
           "calendar emoji",
    "increase decrease": "quantity qty volume size font text zoom indent speed brightness by one "
    "item", "apply remove": "filter filters", "check": "availability delivery pin pincode code "
    "spelling", "deliver": "to", "log sign": "in out off", "download": "", "quantity qty size": [],
    "minus plus": [], "voice": "search message typing input",
    "dismiss": "notification popup banner message this tip ad",
    "design layout references properties tools": "tab menu",
    "directions": "to", "compare": "",
    # A noun on a page, and just as well something to do ("Contact seller", "Book a table").
    "contact book report order rate label group post track place offer price comment message mail "
    "email question tag bill schedule stream guide address name review":
        "s info details detail list history settings options menu page tab tabs section summary "
        "id number all more full in larger bigger image images photo photos cart basket bag "
        "profile site mode source original translation comments replies reviews results transcript",
}.items() for k in ks.split()}
_HINDI_KNOWN = re.compile(r"(?:dekh|khoj|khol|padh|chala|chalu|rok|ruk|band|aur|aage|peeche|agal|"
                          r"pichh?a?l|vapas|wapas|vivaran|jank?a?kari|kar|den|do|jaen|jayen|sabhi|"
                          r"adhik|kam|chhip|men|mein|pej|vidiyo|chitr|tippani|samiksha|menu|menyu|"
                          r"photo|photu|baad|abhi|nahin?|rahne|thik|theek|hai)\w*")
_KEYS_IN = re.compile(r"[(\[]\s*(?:\W?\w\W?|f\d+|esc|space|enter|\d[\d,. ]*[km]?|"
                      r"(?:ctrl|alt|shift|cmd|win)\b[^)\]]{0,14}|on|off|selected|new|"
                      r"opens? in (?:a )?new (?:tab|window))\s*[)\]]", re.I)
_DOC = re.compile(r"\S+\.(?:pdf|docx?|xlsx?|pptx?|txt|csv|jpe?g|png|mp[34])\b", re.I)
_TELLS = re.compile(
    r"\W*(?:no |\d[\d,.]*\s?(?:k|m|lakh|thousand)?\+? )(?:other |new |more |unread )?"
    r"(?:reactions?|likes?|dislikes?|comments?|replies|reply|reposts?|retweets?|views?|"
    r"followers?|following|results?|reviews?|ratings?|photos?|videos?|answers?|notifications?|"
    r"messages?|items?|people|others?)(?: yet| so far)?\W*", re.I)
_SOUND = re.compile(
    r"\W*(?:toggle|turn (?:on|off)|switch (?:on|off))?\W*(?:the )?(?:audio|sound|mute|volume|"
    r"captions|subtitles)(?: is)?(?: (?:on|off|muted))?\W*", re.I)
# Only these go "to" somewhere; "Show my number to ..." tells somebody.
_GOES = frozenset("zoom go back jump scroll skip return listen next continue".split())


def whole(name: str) -> bool:
    """Is every word of this label known to go with how it begins? "Stop video" is, "Stop
    Real-time protection" is not. It doesn't say that the label is harmless by itself."""
    n = _DOC.sub(" ", _KEYS_IN.sub(" ", name.replace("\u2019", "'")))
    if _TELLS.fullmatch(n) or _SOUND.fullmatch(n) or _BARE_TOOL.fullmatch(n):
        return True
    if _SHOWS_PRICE.search(n):
        return False
    ws = re.findall(r"[^\W\d_]+(?:'[a-z]+)?", n.lower())
    if not ws:
        return True                                  # only signs and numbers
    if len(ws) > 9:
        return False
    first, rest = ws[0], ws[1:]
    if all(_HINDI_KNOWN.fullmatch(w) for w in ws):
        return True
    if first in _WITH:
        return all(w in _WITH[first] or w in ("the", "a") for w in rest)
    if first in _LOOKING or first in _PARTS or first in _JOINS or first in _ALONE:
        return all(w in _PARTS or w in _JOINS or w in _LOOKING or w in _ALONE or
                   w == "to" and first in _GOES for w in rest)
    return False


_ALONE = frozenset("""got no not maybe later emoji emojis gif gifs indent outdent bullets bullet
numbering number attachments navigation colour color lyrics wishlist wish replay undo redo xs s m l
xl xxl accept allow reject decline thanks ok okay""".split())
_CONSENT = re.compile(r"\W*(?:accept|allow|reject|decline|agree)(?: (?:to|all|only|the|use|of|and|"
                      r"close|continue|these|our|non|essential|necessary|optional|additional|"
                      r"required|recommended|unnecessary|other|analytics|functional))*\W+cookies?"
                      r"(?: (?:and|&|close|continue|only|all))*\W*", re.I)


# A question of an FAQ, whatever it is about ("How do I cancel my order?"): it unfolds the answer.
# Not one that asks him to do something ("Are you sure?", "Want to upgrade?").
_FAQ = re.compile(
    r"\W*(?:q\W+|\d+\W+)?(?:(?:how|what|when|where|which|who|why)(?:'?s|'re)?\b(?!\W*\?)|"
    r"(?:can|do|does|did|is|are|will|am|has) (?:i|my|the|there|this|it|any|your|a|an)\b"
    r"(?!.*\b(?:sure|really|certain)\b)).{6,}\?\W*", re.I | re.S)
# How to get there, on a map: "Transit", "Driving 25 min".
_BY = re.compile(
    r"\W*(?:(?:best travel modes?|driving|car|public transport|transit|bus|train|metro|subway|"
    r"walk(?:ing)?|on foot|cycling|bicycling|bike|two-?wheeler|motorcycle|flights?|ride-?sharing)"
    r"\b[\W]*)+(?:(?:\d+|h|hr|hrs|hours?|m|min|mins|minutes?|km|mi)\b\W*)*", re.I)
_MAPS = re.compile(r"(?:^|\.)(?:maps?\.[\w.]+|google\.[a-z.]+|bing\.com|mapmyindia\.com|"
                   r"mappls\.com|openstreetmap\.org)$", re.I)
_TELLING = agent.COMMAND_TYPES | {"HyperlinkControl", "CustomControl", "GroupControl",
                                  "ListItemControl", "TreeItemControl", "TextControl"}
_TRANSLATES = re.compile(
    r"\W*(?:(?:see |show )?translat(?:e|ion)(?: (?:this|the|to|from|into|page|post|tweet|bio|"
    r"comment|message|text|it|english|hindi))*|"
    r"(?:see|show|view) (?:the )?original(?: (?:text|page|post))?)\W*", re.I)
# The buttons of a cookie notice that don't say "cookies" themselves; the second kind only refuses.
_REFUSES = (r"(?:reject|decline|refuse|deny)(?: (?:to |and )?(?:all|continue|close))*|"
            r"(?:use |accept |allow |only )*(?:strictly )?(?:necessary|essential|required|"
            r"functional)(?: only)?|continue without (?:accepting|agreeing|consent)|i decline|"
            r"(?:reject|decline) (?:optional|additional|non-? ?essential|recommended)|"
            r"x|close|dismiss")
_NOTICE = re.compile(
    rf"\W*(?:{_REFUSES}|(?:accept|allow|agree)(?: (?:to |and )?(?:all|continue|close))*|"
    r"i (?:accept|agree)|accept (?:optional|additional|non-? ?essential|recommended)|"
    r"(?:manage|cookie|more|customi[sz]e) ?(?:options|preferences|settings|choices)?|"
    r"save (?:my )?(?:preferences|choices|settings)|got it|ok|okay)\W*", re.I)
_REFUSE = re.compile(rf"\W*(?:{_REFUSES})\W*", re.I)
# A text about a site's cookies or its tracking, not about something to eat.
_SAYS_NO = re.compile(r"\b(?:reject|decline|refuse|deny|don'?t (?:accept|allow)|only (?:the )?(?:necessary|needed|essential)|"
                      r"(?:necessary|needed|essential) (?:ones |cookies )?only|no cookies|mana|mat|nahin?)\b", re.I)
_OF_COOKIES = re.compile(
    r"^\W*(?:cookies?|kuki\w*)\W*$|\b(?:uses?|using|usage of|use of|storing|storage of|accept|"
    r"allow|reject|decline|refuse|necessary|essential|functional|optional|third[- ]party|tracking|"
    r"analytics?|marketing|advertising|manage|about|with|via|via the|all|verwende\w*|nutze\w*|"
    r"utilis\w*|usa\w*|utiliz\w*|gebruik\w*)\W+(?:(?:our|the|these|this|own|and|or|of|all|some|"
    r"des|les|de|von|site|browser)\W+){0,3}(?:cookies?|kuki\w*)\b|"
    r"\bcookies?\W+(?:to|help|are|and (?:similar|other|related|tracking)|on (?:this|our|your|the)|"
    r"policy|settings|preferences?|notice|consent|banner|choices)\b|"
    r"\b(?:similar|tracking) technolog|\bpersonali[sz]ed (?:ads?|advertising|content)\b|"
    r"\b(?:store|access)\b.{0,30}\binformation on (?:a|your) device\b|"
    r"\b(?:your|value|respect your) privacy\b|\bprivacy (?:preferences?|choices|settings)\b", re.I)
# What he calls the notice: "accept the cookies", "close this cookie thing", "cookie wala hatao".
_HIS_NOTICE = re.compile(
    r"\b(?:accept|allow|agree|reject|decline|refuse|deny|close|dismiss|get rid|remove|hide|skip|"
    r"necessary|needed|essential|no|ok|okay|stop|manage)\b(?:\W+(?:to|of|all|the|this|these|that|"
    r"those|only|non|essential|optional|necessary|needed|their|its|any|on|with|annoying|stupid)"
    r"\b)*\W+cookies?\b(?!\W+(?:recipe|jar|dough|order|box of|pack|and (?:pay|order|buy|delete)))|"
    r"\bcookies?\b(?:\W+\w+){0,2}\W+(?:hata\w*|band|mana|reject|accept|close|nahin?|manzoor)\b",
    re.I)
# With one of these the text is about more than cookies: then the button waits like any other.
_NOT_THAT = re.compile(
    r"(?<!\w)(?:pay\w*|buy|purchas\w*|(?<!in )orders?|re-?order|check ?out|price|total|refund|"
    r"donat\w*|transfer\w*|invest\w*|loans?|subscri\w*|plans?|trial|premium|renew\w*|member\w*|"
    r"upgrade|delet\w*|eras\w*|remov\w*|wip(?:e|ing)|discard\w*|uninstall\w*|permanently|for good|"
    r"for ever|forever|undone|account (?:will|is|has)|(?:your|this|my|the) account|terms|"
    r"conditions|agreement|contract|licen[cs]\w*|eula|install\w*|download\w*|set-?up file|"
    r"wants? to|would like to|camera|microphone|notifications?|clipboard|"
    r"(?:your|precise) location to|passwords?|passcodes?|sign up|register|invit\w*|"
    r"publish\w*|send (?:this|it|them|the (?:mail|message))|post (?:this|it)|hata\w*|bhugtan|"
    r"mitaye\w*|bhej\w*)\b", re.I)
# "You can delete cookies in your browser" is still about cookies.
_MAY_DELETE = re.compile(
    r"\b(?:can|may|could|how to|able to|by|or|and)\b(?:\W+\w+){0,4}?\W+"
    r"(?:delet|remov|eras|clear)\w*"
    r"(?:\W+(?:or|and|block|disable|the|these|our|all|any|stored|of|such|them))*\W+cookies?\b"
    r"(?!\W+(?:and|&|,))", re.I)


def of_cookies(texts) -> bool | None:
    """Is this the text of a cookie notice? None: it says nothing of cookies; False: it speaks of
    paying, deleting, terms, a membership, a permission or a program too, or asks something else."""
    ts = [clean(t) for t in texts if str(t or "").strip()]
    about = any(_OF_COOKIES.search(t) for t in ts)
    for t in ts:
        rest = _MAY_DELETE.sub(" ", t)
        if _NOT_THAT.search(rest) or priced([t]) or not _OF_COOKIES.search(t) and \
                re.search(r"\?\W*$", t):
            return False
    return True if about else None


_SONG = re.compile(r"\b(?:play|chala\w*|bajao?|baja|suna\w*|listen)\b", re.I)
_MUSIC = re.compile(r"^(?:open\.spotify|music\.(?:youtube|apple|amazon))\.|"
                    r"(?:^|\.)(?:spotify|gaana|jiosaavn|soundcloud|wynk)\.[a-z]{2,3}$", re.I)
_NTH = re.compile(r"\b(?:first|second|third|fourth|fifth|sixth|seventh|eighth|ninth|tenth|"
                  r"last|next|top|\d+(?:st|nd|rd|th)|pehl[aie]|doosr[aie]|dusr[aie]|tees?r[aie]|"
                  r"chaut?h[aie]|aakhri|akhri)\b", re.I)


def notice_button(label: str) -> bool:
    return _NOTICE.fullmatch(clean(label).replace("-", " ")) is not None


def notice(label: str, his: str, near=(), page=lambda: [], strict: bool = False) -> bool:
    """A bare button of a cookie notice. near: the text that the button belongs to; it must be
    about cookies and nothing else. Only when that can't be read do his words ("close the cookie
    thing") count: for a refusal, or with a page that speaks of cookies and of nothing else.
    strict: a page about money. Asked after the risk check, never instead of it."""
    n = clean(label).replace("-", " ")
    if not _NOTICE.fullmatch(n) or only_asks(his) or _REFUSE.fullmatch(n) is None and _SAYS_NO.search(clean(his)):
        return False                                 # "reject cookies" never presses "Accept all"
    if any(re.search(r"[^\W\d_]", clean(t)) for t in near):
        return of_cookies(near) is True
    if strict or not _HIS_NOTICE.search(clean(his)):
        return False
    return _REFUSE.fullmatch(n) is not None or of_cookies(page()) is True


# To keep a song, a playlist or a video in his own library: as easy to undo as a like.
_KEEPS_IT = re.compile(
    r"\W*(?:(?:save|add)(?: (?:this|it|song|track|album|playlist|podcast|episode|video|show|"
    r"artist))* (?:to|in) (?:your |my |the )?(?:(?:music |video )?library|liked(?: songs| videos)?|"
    r"favou?rites|watch(?: ?later| ?list)|(?:my )?list|(?:a )?playlist|queue|collection)|"
    r"(?:save|add) (?:song|track|album|playlist|podcast|episode|video))\W*", re.I)
_KEEP_WORDS = re.compile(
    r"\b(?:follow|save|saved?|like|keep|add|library|favou?rites?|later|watch ?list|collection|"
    r"heart|queue|pasand|rakh\w*|jod\w*|sev|bacha\w*)\b", re.I)
_KEEP_NOT = re.compile(r"\b(?:un(?:follow|like|save)|remove|delete|don'?t|do not|never|mat|hata\w*|"
                       r"stop|instead|not)\b", re.I)


def keeps(label: str, his: str) -> bool:
    """"Save to Your Library", when he wants to follow, save or like this playlist or song."""
    him = clean(his).replace("\u2019", "'")
    return _KEEPS_IT.fullmatch(clean(label)) is not None and not only_asks(his) and \
        any(_KEEP_WORDS.search(p) and not _KEEP_NOT.search(p) for p in _CLAUSES.split(him))


def plays(label: str, his: str, host: str, exe: str = "") -> bool:
    """A song's title on a music site, when he asks to play one by its place or its name."""
    n, him = clean(label), clean(his)
    if not (_MUSIC.search(host or "") or not host and exe == "spotify.exe") or \
            not _SONG.search(him) or only_asks(his) or _bad(n) or _deal(n) or _ACTS.search(n) or \
            _ASKED_FOR.match(n) or _MORE.match(n) or _SHOWS_PRICE.search(n) or \
            re.match(r"\W*(?:add|create|make|get|go|new|start|sign|log|enable|clear)\b", n, re.I):
        return False
    return _NTH.search(him) is not None or opens_it(label, his)


def _harmless(name: str, role: str, link: str, care: str, page: str) -> bool:
    """Is this known to do nothing that matters, on a page where that counts?"""
    if _CONSENT.fullmatch(name.replace("-", " ")):
        return True
    acts = _ACTS.search(re.sub(r"^\W*sign (?:in|out)\b", "", name, flags=re.I))
    changes = _CHANGES.search(_BARE.sub("", name))
    if _LOOKS.match(name) and not acts and not changes and whole(name):
        return True
    if care == "money":
        return False
    if page == "look" and mails.unfolds(name) and not acts:
        return True
    # On an account's own page a "Save" or a switch may change how he gets in.
    if (_HARMLESS.match(name) and whole(name) or _TELLS.fullmatch(name) or
            _SOUND.fullmatch(name)) and not acts and not (
            page == "blocked" and (changes or _KEEPS.search(name))):
        return True
    return bool(name) and role == "HyperlinkControl" and \
        _MOVES_ON.match(link or "") is not None and not _LINK_ACTS.search(link) and \
        not _ACTS.search(name)


def never_named(label: str) -> bool:
    n = clean(label)
    return bool(_ACTS.search(n) or _NEUTRAL.match(n) or _COMMITS.match(n))


def he_named(label: str, his: str) -> bool:
    """Did he say this unknown label himself ("press blue runner")? Its words up to the first
    comma, number or line; never one that only says yes or that has a word of doing."""
    n = clean(label)
    if never_named(label):
        return False
    said = set(re.findall(r"[^\W_]+", clean(his).lower()))
    first = re.findall(r"[^\W_]+", re.split(r"[,;:|\n]|\s-\s|\s\d", n.lower())[0])
    return any(len(w) > 1 for w in first) and set(first) <= said


def _beside(name: str, page: str, near: list[str], dialog: bool) -> Risk | None:
    """What a "Continue" or "OK" does, by what stands beside it."""
    for t in near:
        for m in _AROUND_BAD.finditer(t):            # the first may be harmless, not the next
            low = m[0].lower()
            if page == "signin" and _TERMS.search(low):
                continue
            what = "unsaved" if "changes" in low else "access" if "access" in low else \
                what_of(m[0])
            if what == "other":
                what = "terms" if _TERMS.search(low) else "delete"
            if what == "unsaved" and re.match(r"\W*yes\b", name, re.I) and \
                    "discard" not in t.lower():
                continue                             # yes, save them
            return Risk("B", what, what == "pay", what == "delete", " ".join(t.split())[:120])
    if (_COMMITS.match(name) or dialog) and amounts(near) and any(map(_PAYING.search, near)):
        return Risk("B", "pay", True)
    if dialog:
        for t in near:
            m = agent.HARD.search(t)
            if m and what_of(m[0]) != "other":
                what = what_of(m[0])
                return Risk("B", what, what == "pay", what == "delete", " ".join(t.split())[:120])
    return None


def bare(name: str) -> bool:
    """Does this button only say yes ("OK", "Continue", "I agree", "Accept cookies")?"""
    n = clean(name)
    return bool(_YES.fullmatch(n) or _CONSENT.fullmatch(n.replace("-", " ")))


def _to_what(near) -> Risk | None:
    """What a bare yes, or a button that is only known by its own words, would do by the text
    right beside it, dialog or not."""
    for t in [s for n in near for s in re.split(r"(?<=[.!?])\s+", clean(n))]:
        if not _TO_WHAT.search(t) or of_cookies([t]) or _FAQ.fullmatch(t):
            continue
        m = agent.HARD.search(t) or agent.HARD.search(
            re.sub(r"\b(\w{3,}?)ed\b", r"\1e \1", t))       # "removed"
        what = what_of(m[0]) if m else "pay" if (amounts([t]) or " will be " in t) and _PAY_WORD.search(t) else "other"
        if re.search(r"\bsign (?:me |you )?out\b", t, re.I) and what == "other":
            what = "account"
        if what != "other":
            return Risk("B", what, what == "pay", what == "delete", t[:120])
    return None


_PAY_WORD = re.compile(r"\b(?:pay\w*|order|buy|purchase|total|charge\w*)\b", re.I)
_COSTS = re.compile(r"premium|\bplans?\b|trial|paid|pricing|billed|billing|per (?:month|year)|"
                    r"/ ?mo\b|monthly|yearly|annual|\bcard\b|\bupi\b|membership|\bpro\b", re.I)
_SHOWS_PRICE = re.compile(
    r"[\u20b9\u20ac\u00a3]|(?<!\w)\$ ?\d|\d ?/-|\b(?:rupees?|rupa(?:y|iy|i)?(?:e|a|on)|rupye|"
    r"rupaya|"
    r"dollars?|euros?|dirhams?)\b|\b(?:free|trial|mupht|muft|mupta|muphta)\b.{0,40}\b(?:then|after|"
    r"phir|baad|bad)\b|\b(?:rs|inr|usd|eur|gbp|aed)\b\.? ?\d|\d ?(?:rs|inr|usd|eur|gbp|"
    r"aed)\b", re.I)


def priced(texts) -> bool:
    """Is there a price among these, in any writing?"""
    return bool(amounts(texts)) or any(
        _SHOWS_PRICE.search(str(t or "")) or _SHOWS_PRICE.search(clean(t)) for t in texts)


def _free(name: str, texts: list) -> bool:
    """A plain "Subscribe" on a page that shows no price, plan or card: a newsletter, a channel."""
    if not texts or not re.fullmatch(r"\W*subscribe(?: to .{1,60})?\W*", name, re.I):
        return False
    return not priced(texts) and not _COSTS.search(" ".join([name, *texts]))


# ---- a button nobody knows waits ---------------------------------------------------------------
# A press goes at once when his order asks for it (`ordered`), or when it is known here to do
# nothing that matters (`_known`). A list of bad words always misses one, so what neither knows
# waits (the coordinator's rule after the second safety review, 22 Dec 2026).

# Words that never stand on a harmless button, wherever they are in it.
_DANGER = re.compile(
    r"\b(?:re-?order|pre-?order|order|book|booking|request|swipe|slide to|renew|top ?up|recharge|"
    r"auto ?pay|funds|money|cash|card|premium|paid|trial|member|membership|donate|tip|rent|reserve|"
    r"checkout|check out|proceed to|unlock|claim|enrol\w*|hire|bid|bet|stake|deposit|borrow|loan|"
    r"clear (?:all|chats?|history|data|everything|conversations?|messages?)|overwrite|replace|"
    r"destroy|purge|terminate|drop|truncate|wipe|format (?:disk|drive|usb)|reset|force|revoke|"
    r"discard|merge|deploy|rollback|roll back|revert|kick|ban|evict|release|execute|everyone|"
    r"everybody|anyone|open (?:an? |my |your |new )*(?:account|position|trade))\b", re.I)
# On a shop, a bank, or a page with a price, these words begin a deal.
_DEALS = re.compile(
    r"^\W*(?:(?:yes|ok|okay)\W+)?(?:confirm|request|orders?|book|swipe|slide|join|renew|top ?up|"
    r"reserve|complete|proceed|place|activate|get (?:it|now|started|plus|pro|gold|the)|claim|"
    r"become|"
    r"subscribe|upgrade|unlock|enrol\w*|hire|rent|bid|try|start (?:my|your|free|plan|now))\b",
    re.I)
_NO_DEAL = re.compile(r"^\W*(?:orders?|bookings?|requests?)\W*(?:$|(?:history|details?|status|list|"
                      r"summary|by|id)\b)|^\W*your orders", re.I)
# Only opens, unfolds or goes somewhere: the one press a plain question may take along.
_OPENS = re.compile(
    r"^\W*(?:open|view|show|see|read|expand|unfold|more|(?:load|learn|know|read|show|see) more|"
    r"continue (?:reading|watching|listening)|"
    r"details?|menu|main menu|navigation|options?|search|find|filter|sort|next|previous|back|"
    r"go (?:back|to|home)|jump to|older|newer|first|last|page|home|info|about|help|preview|zoom|"
    r"scroll|description|specifications?|ratings?|reviews?|history|notifications?|activity|"
    r"overview|summary|dashboard|statements?|transactions?|balances?|inbox|sent|drafts?|"
    r"calendar|contacts?|chats?|cart|basket|bag|your orders|profile|faqs?|photos?|images?|picture|"
    r"dekh\w*|khoj\w*|khol\w*|vapas|wapas|agal[ai]|pichh?a?l[ai]|aage|peeche|aur (?:dekh\w*|"
    r"padh\w*)|"
    r"padh\w*|vivaran|janakari|jankari|\d{1,3}\W*$)(?:\b|\W*$)", re.I)
# Easy to take back, but it changes something of his or reaches somebody: only when he asks.
_ASKED_FOR = re.compile(
    r"^\W*(?:like|unlike|dislike|follow|unfollow|sign (?:in|out)|log ?(?:in|out)|react\w*|print|"
    r"move|"
    r"archive|unarchive|toggle|save|star|unstar|mark|snooze|spam|watch later|favou?rite|"
    r"switch to|change)\b", re.I)
# More that is known: calculators, players, pictures, text, a shop's sizes and colours.
_BARE_TOOL = re.compile(
    r"\W*(?:zero|one|two|three|four|five|six|seven|eight|nine|ten|plus|minus|times|"
    r"multiply(?: by)?|"
    r"divide(?: by)?|equals?|percent|decimal(?: separator)?|square(?: root)?|clear(?: entry)?|"
    r"backspace|ok|okay|got it|i understand|continue|done|go|x{0,3}[sl]|m|\dx?l|"
    r"\d+(?:\.\d+)? ?(?:gb|tb|ml|l|g|kg|cm|mm|inch(?:es)?|uk|us|eu)?|"
    r"black|white|red|blue|green|yellow|grey|gray|pink|brown|orange|purple|navy|beige|silver|gold)"
    r"\W*", re.I)
_TOOLS = re.compile(
    r"^\W*(?:(?:(?:enable|disable|turn o(?:n|ff)) (?:shuffle|repeat|captions|subtitles)|"
    r"stop|shuffle|repeat|replay|rewind|forward \d+|theat(?:er|re)|mini ?player|"
    r"picture in picture|cast|lyrics|queue|captions|record|pencil|pen|brush\w*|eraser|fill|shapes?|"
    r"text|crop|rotate|flip|file|insert|tools|window|layout|design|references|"
    r"new (?:folder|document|note|file|line)|find|properties|today|day|week|month|year|agenda|"
    r"list|grid|tiles?|table|chart|map|satellite|directions?|compare|dark|light|theme|"
    r"dismiss|ok\b|skip|not now|no thanks|chalao|chala\w*|roko|ruko|rok\w*)\b)", re.I)
_LITTLE = frozenset("""a an the to of in on at for from with by my your this that it its is and or
now please all me i you button view show open mode menu page tab window new switch toggle turn
start video""".split())
_POINTS = re.compile(
    r"\b(?:press|click|tap|hit|push|choose|select|tick|untick)\w*\W+(?:on\W+)?(?:it|that|this|"
    r"these|"
    r"those|them|the (?:(?:first|second|third|last|next|top|bottom|left|right|big|small|same|other|"
    r"only|red|green|blue|white|black|yellow) )?(?:button|one|icon|option|link))\b|"
    r"\b(?:ise|isko|isse|yeh|ye|usko|use|us|is)\b(?: \w+)?(?: (?:pe|par|ko))? (?:click|press|"
    r"dab\w+)",
    re.I)
_GO_ON = re.compile(r"\b(?:(?:go|move|carry|press) on|go ahead|keep going|continue|proceed|next|onwards?|aage|agl[aei])\b", re.I)
_SAME = ({"sign", "log", "login", "signin", "logout", "signout"}, {"like", "heart", "pasand"},
         {"save", "export", "download", "store", "keep", "bacha", "bachao", "sev"}, {"stop", "pause", "roko", "band"},
         {"skip", "hatao"}, {"bin", "trash", "delete"}, {"mute", "silent", "quiet"},
         {"favourite", "favorite", "favourites", "star"}, {"photo", "picture", "image"})
_QUESTION = re.compile(
    r"^\W*(?:(?:hey|ok|okay|so|and|but|please|jarvis|hi|umm?|well|now)\W+)*(?:"
    r"what(?!\W+about)|what'?s|who\w*|when|where|which|why|how(?!\W+about)|"
    r"(?:is|are|was|were|am|does|did|has|isn'?t|doesn'?t)\b|"
    r"(?:do|have|had) (?:i|we|you|they|these|those|my|any)\b|any\b|"
    r"(?:(?:can|could|will|would) you )?(?:tell me|explain|describe|summari[sz]e|read|translate)\b|"
    r"kya|kaun|kab|kahan|kyu\w*|kitn\w*|kaisa|kaise|konsa|kaunsa)", re.I)
_ASKS_HINDI = re.compile(r"\b(?:kya|kaun|kab|kahan|kyu\w*|kitn\w*|kaisa|kaisi|kaunsa|konsa)\b.*"
                         r"\b(?:hai|hain|tha|the|hoga|likha|bata\w*)\W*$", re.I)
_CLAUSES = re.compile(r"[.;!?\n]+|,|\b(?:and|then|aur|phir)\b", re.I)


def _said(text: str) -> set[str]:
    ws = set(re.findall(r"[^\W_]+", clean(text).lower()))
    for group in _SAME:
        if ws & group:
            ws |= group
    ws |= {str(_NUMBERS[w]) for w in ws if _NUMBERS.get(w, 0) > 1}       # "seven feet": 7 feet; "the blue one" is no 1
    return ws | {w.rstrip("s") for w in ws if len(w) > 3}


def only_asks(his: str) -> bool:
    """Is all he said a question ("what is this", "yeh kya hai")? That orders no press."""
    his = re.sub(r"(?<=\d)[,.](?=\d)", "", clean(his).replace("\u2019", "'"))
    parts = [p for p in _CLAUSES.split(his) if re.search(r"\w", p)]
    return bool(parts) and all(_QUESTION.match(p) or _ASKS_HINDI.search(p) for p in parts)


def _bad(name: str) -> bool:
    return bool(_ACTS.search(re.sub(r"^\W*(?:sign|log) ?(?:in|out)\b", "", name, flags=re.I)) or
                _DANGER.search(name))


def _deal(name: str) -> bool:
    return bool(_DEALS.match(name)) and not _NO_DEAL.match(name)


_WHATEVER = frozenset(
    "play watch like unlike heart follow unfollow mute unmute skip shuffle".split())


def ordered(label: str, his: str) -> bool:
    """Does his order ask for this press: by the button's name, by its verb, or by pointing at
    it ("click that")? Never for one that pays, wipes, sends or lets somebody in."""
    n = clean(label)
    if _DANGER.search(n) or only_asks(his):
        return False
    said, him = _said(his), clean(his)
    n = re.sub(r"\s+is (?:on|off)\W*$", "", n, flags=re.I)      # "Autoplay is off"
    if _POINTS.search(him):
        return True                                  # what waits by its name was told before
    if re.fullmatch(r"\W*(?:un)?subscribed?\W*", n, re.I):   # where it is known to be free
        return bool({"subscribe", "unsubscribe"} & said)
    if _bad(n):
        return False
    if _NEUTRAL.match(n) and len(n.split()) <= 2 and _GO_ON.search(him):
        return not re.match(r"\W*(?:no|yes|confirm|submit)\b", n, re.I)
    if re.match(r"\W*continue (?:with|as)\b", n, re.I) and "login" in said:
        return True
    words = re.findall(r"[^\W_]+", re.split(r"[,;:|\n(]|\s-\s", n.lower())[0])
    hit = [w for w in words if w not in _LITTLE and (w in said or len(w) > 3 and
                                                     w.rstrip("s") in said)]
    if hit and all(w in hit or w in _LITTLE for w in words):
        return True
    if words[:2] in (["enable", "shuffle"], ["disable", "shuffle"]):
        words = words[1:]
    verb = words[0] if words else ""
    # His verb: it plays, likes or follows whatever it names; of the others the rest is known.
    return verb in hit and (verb in _WHATEVER or bool(
        _ASKED_FOR.match(n) or _HARMLESS.match(n) or _TOOLS.match(n) or
        _BARE_TOOL.fullmatch(n)) and (
            whole(n) or whole(" ".join([verb, *(w for w in words[1:] if w not in hit)]))))


def names_whole(label: str, his: str) -> bool:
    """Did he say every word of this label (up to its first comma or dash) that says something?"""
    said = _said(his)
    words = re.findall(r"[^\W_]+", re.split(r"[,;:|\n(]|\s-\s", clean(label).lower())[0])
    telling = [w for w in words if w not in _LITTLE] or words
    return bool(telling) and all(w in said or len(w) > 3 and w.rstrip("s") in said for w in telling)


def easy(name: str) -> bool:
    """Known, and easy to take back: playing, looking, a like, a print, a tool of a drawing."""
    if (re.findall(r"[^\W_]+", name.lower()) or [""])[0] in _WHATEVER and not _bad(name):
        return True                                  # "like this video along with 2,341 others"
    return not _bad(name) and (whole(name) or bool(_ASKED_FOR.match(name) and len(name.split()) <= 3)) and bool(
        _ASKED_FOR.match(name) or _HARMLESS.match(name) or _TOOLS.match(name) or _BARE_TOOL.fullmatch(name) or
        _OPENS.match(name) or _SOUND.fullmatch(name))


def known_label(name: str) -> bool:
    """A name that only opens, shows or plays something."""
    return not _bad(name) and whole(name) and bool(_OPENS.match(name) or _TOOLS.match(name) or _LOOKS.match(name) or
                                                   _HARMLESS.match(name) or _BARE_TOOL.fullmatch(name))


# ---- a shop's filters, tick boxes, and things to press that are no buttons ----------------------

# A page where a press may cost something: by its address, and by its title.
_DEAL_PATH = re.compile(
    r"(?:(?:my|your|change|choose|select|view|shopping)[-_]?)?(?:cart|basket|bag|checkout|plans?|"
    r"pricing|subscribe|subscriptions?|membership|billing|payments?|upgrade|renew)", re.I)
_DEAL_TITLE = re.compile(
    r"\b(?:check ?out|(?:shopping|your|my) (?:cart|bag|basket|plan|subscription)|cart|pricing|"
    r"(?:choose|change|pick|select) (?:a|your) plan)\b", re.I)
_SIFTS = re.compile(
    r"\b(?:only|just|filter\w*|sort\w*|show|under|below|above|over|between|within|less|more than|"
    r"up ?to|at (?:least|most)|stars?|rated|rating|cheap\w*|lowest|highest|newest|latest|sirf|"
    r"dikha\w*|se (?:kam|zyada|upar|niche))\b", re.I)
_SAYS_DEAL = re.compile(r"\b(?:cart|pay\w*|check ?out|(?:re-?|pre-?)?orders?|plans?|subscri\w*)\b",
                        re.I)
# What every shop has in its header, on each of its pages: that says nothing about this one.
_HEADER = re.compile(r"\W*(?:(?:view |my |your |shopping )*cart(?:\W*\d+)?(?: items?)?|"
                     r"\d+ items? in (?:your )?cart|(?:returns? (?:&|and) |my |your |track )?"
                     r"orders?|amazon pay)\W*", re.I)
_SLOGAN = re.compile(r"\W*order (?:food|groceries)\b.*\bonline\b.*", re.I)
_BEGINS = re.compile(r"^\W*(?:add|get|set|make|start|go|open|close|create|new list)\b", re.I)
_LESS_THAN = re.compile(r"\b(?:under|below|less|within|up ?to|at most|max\w*|kam|niche)\b", re.I)
_MORE_THAN = re.compile(r"\b(?:above|over|more|at least|min\w*|up(?! ?to)|zyada|upar|plus)\b", re.I)
_NOT = re.compile(r"\b(?:non|no|not|without|except|exclude\w*|don'?t|never|bina|mat|nahin?)\b",
                  re.I)
_BY_PRICE = tuple((re.compile(rf"^\W*(?:sort by )?(?:price|cost)\b.*\b{a}\b.*\b{b}\b", re.I),
                   re.compile(rf"\b(?:{w})", re.I))
                  for a, b, w in (("low", "high", "cheap|low|sast"),
                                  ("high", "low", "expensive|costl|high|mehn?g")))
_UNITS = frozenset("""rs inr rupees rupee usd dollars eur euros star stars rating ratings rated up
under below above over less more than within upto to at least most max min from between plus only
pure just items item first filter by results""".split())
_NUMBERS = {w: i for i, w in enumerate(
    "zero one two three four five six seven eight nine ten".split())}


def _numbers(text: str) -> set[float]:
    """The numbers in a text: 500, "1,000", "4.0", "2k", "five hundred"."""
    t = re.sub(r"(?<=\d),(?=\d)", "", text.lower())
    t = re.sub(r"\b(?:%s)\b" % "|".join(_NUMBERS), lambda m: str(_NUMBERS[m[0]]), t)
    return {float(n) * {"h": 100, "t": 1000, "k": 1000}.get(by[:1], 1) for n, by in re.findall(
        r"(\d+(?:\.\d+)?)\s?(hundred|thousand|k\b)?", t)}


# Putting something aside spends nothing, whatever it is called: "Add UrbanYak to bag".
_HOLDS = (r"(?:(?:shopping )?(?:cart|kart|basket|baske?t|bag|baig|trolley|trol[iy])|wish ?lists?|"
          r"visha?lists?|ichchha suchi|favou?rites|tha?il[aei]|thailee|toka?ri)")
_ASIDE = re.compile(
    rf"\W*(?:(?:add|put|move|place|save)\b(?P<a>.{{0,120}}?)\b(?:to|in|into)\W+"
    rf"(?:(?:my|your|the)\W+)?{_HOLDS}(?:\s?[:,|\u2013-]\s(?P<b>.{{1,120}}))?|"
    rf"{_HOLDS} (?:mein|men|me|main|par)\W+"
    rf"(?:daal|dal|jod|jor|rakh)\w*(?: \w{{1,5}})?)"
    r"\W*", re.I)
_NOT_ASIDE = re.compile(
    r"\b(?:pay\w*|buy\w*|purchase|check ?out|"
    r"orders?(?! (?:by|within|before)\b)|subscri\w*|plans?|trial|membership|renew|"
    r"auto ?pay|recharge|top ?up|donat\w*|1-click|one[- ]click|proceed|confirm|delete|remove|"
    r"send|and then)\b", re.I)


def aside(label: str) -> bool:
    """A button that only puts something in the cart, the bag, the basket or the wishlist."""
    n = re.sub(r"\(\W*\d+\W*\)\W*$", "", _AMOUNT.sub(" ", clean(label)))
    m = _ASIDE.fullmatch(n)
    return m is not None and not _NOT_ASIDE.search(f"{m['a'] or ''} {m['b'] or ''}")


def filters(label: str, his: str, near=(), where="", texts=lambda: []) -> bool:
    """Is this a shop's sort or filter button that he asked for: "Pure Veg" for "show only veg
    items", "Less than Rs. 500" for "under 500"? Its price is no purchase. Never where the label,
    what it is in, the page's title or its text speaks of a cart, paying, an order or a plan."""
    n, him = clean(label), clean(his)
    if not _SIFTS.search(him) or only_asks(his) or _BEGINS.match(n) or _deal(n) or _bad(n):
        return False
    n = re.sub(r"\(\s*\d[\d,]*\s*\)\W*$", "", n)      # how many there are
    said, have = _said(him), _numbers(n)
    if bool(_NOT.search(n)) != bool(_NOT.search(him)):
        return False                                 # "Non Veg" is not what "veg" asks for
    words = [w for w in re.findall(r"[^\W\d_]+", re.split(r"[:|\n]|\s-+\s", n.lower())[0])
             if w not in _UNITS and w not in _LITTLE]
    hit = [w for w in words if w in said or len(w) > 3 and w.rstrip("s") in said]
    if have:
        way = (_LESS_THAN, _MORE_THAN)
        if not have <= _numbers(him) or len(hit) < len(words) or any(
                a.search(n) and b.search(him) and not a.search(him) for a, b in (way, way[::-1])):
            return False
    elif not any(a.search(n) and b.search(him) for a, b in _BY_PRICE) and (
            not words or words[-1] not in hit or len(words) > 4):
        return False
    about = [n, *map(clean, near), *map(clean, re.split(r" [-|\u2013] ", where))]
    return not any(_SAYS_DEAL.search(t) and not _SLOGAN.fullmatch(t) for t in about) and \
        not any(_SAYS_DEAL.search(t) and not _HEADER.fullmatch(t) and not _SLOGAN.fullmatch(t)
                for t in map(clean, texts()))


def deal_page(url: str, title: str) -> bool:
    """A cart, a checkout or a page of plans: there everything unknown waits."""
    path = re.sub(r"^\w+://[^/?#]*", "", url or "").split("?")[0]
    return bool(url) and (any(_DEAL_PATH.fullmatch(x) for x in re.split(r"[/#.;]+", path)) or
                          bool(_DEAL_TITLE.search(title or "")))


_CART_PATH = re.compile(r"(?:(?:my|your|view|shopping)[-_]?)?(?:cart|basket|bag)", re.I)
_CART_TITLE = re.compile(r"\b(?:(?:shopping|your|my) )?(?:cart|bag|basket)\b", re.I)
_TAKE_OUT = re.compile(r"\b(?:remove|delete|drop|hata\w*|nikal\w*|get rid|leave out|"
                       r"(?:take|get|throw)\b.*\b(?:out|off|away)|(?:do not|don'?t|no longer) "
                       r"(?:want|need)|nahin? chahiye)\b", re.I)
_NOT_OUT = re.compile(r"\b(?:don'?t|do not|not|never|mat|nahin?|without)\W+(?:\w+\W+){0,2}?"
                      r"(?:remov|delet|drop|tak|get|throw|hata|nikal)|\b(?:hata|nikal)\w* "
                      r"(?:mat|nahin?)\b", re.I)
_NO_ITEM = re.compile(r"\b(?:accounts?|profiles?|address(?:es)?|cards?|payments?|pay|upi|wallet|"
                      r"plans?|subscriptions?|membership|history|all|everything|every|saved|"
                      r"orders?|lists?|data|coupons?|gift|protection|insurance|warranty)\b", re.I)
_OF_OUT = frozenset("""remove delete drop take get throw rid want need don don't not longer no do
leave out off away hata hatao hatado hatana hatade nikal nikalo nikaldo nikaal do de dena dijiye
isko ise yeh ye usko use woh se ka ki ko mujhe nahi nahin chahiye cart kart basket bag baig mein
men any more some more anymore""".split())


def cart_page(url: str, title: str) -> bool:
    """The cart itself, not the checkout and no page of plans."""
    path = re.sub(r"^\w+://[^/?#]*", "", url or "").split("?")[0]
    return bool(url) and not re.search(r"check-?out|payment|\bpay\b", f"{path} {title}", re.I) \
        and (any(_CART_PATH.fullmatch(x) for x in re.split(r"[/#.;]+", path)) or
             bool(_CART_TITLE.search(title or "")))


_WIPES_MORE = re.compile(
    r"\b(?:delet|remov|eras|clear|wip)\w*\b.{0,60}\b(?:accounts?|profiles?|address(?:es)?|cards?|"
    r"payment methods?|plans?|subscriptions?|membership|history|everything|lists?|data|"
    r"all (?:the |your |my )?(?:items?|products?|orders?))\b|permanently|undone", re.I)


def takes_out(label: str, his: str, row: str = "", near=()) -> bool:
    """On the cart's own page: does this "Delete boAt Rockerz" or "Remove" take out what he said?
    It is put back with one press. Never an address, a card or everything at once, nor when what
    the button is in (near) speaks of that."""
    if any(_WIPES_MORE.search(clean(t)) for t in near):
        return False
    m = re.fullmatch(r"\W*(?:delete|remove|hata\w*|nikal\w*)\b(.*)", clean(label), re.I | re.S)
    if m is None or _NO_ITEM.search(m[1]) or only_asks(his):
        return False
    rest = re.sub(r"\b(?:item|this|it|from|the|my|your|cart|basket|bag)\b", " ", m[1], flags=re.I)
    named = rest if re.search(r"[^\W\d_]", rest) else clean(row)
    for part in re.split(r"[.;!?\n]+|,|\b(?:and|then|aur|phir)\b", clean(his).lower().replace(
            "\u2019", "'")):
        if not _TAKE_OUT.search(part) or _NOT_OUT.search(part):
            continue
        thing = {w for w in re.findall(r"[^\W_]+", part) if len(w) > 1} - _OF_OUT - _LITTLE - _FILLS
        if not thing or thing & _ORDINAL or not re.search(r"[^\W\d_]", named) or any(
                _has(named, {w}) for w in thing):
            return True
    return False


PLAIN = frozenset({"ImageControl", "GroupControl", "TextControl", "PaneControl",
                    "CustomControl"})
_ONLY_ON_THE_WAY = re.compile(r"ancestor|jump|select|focus|activate|^\W*(?:none)?\W*$", re.I)


def acting(role: str, can, does: str, around, deals: bool) -> str:
    """The role a control is judged by. A picture, a group or plain text that Windows says can be
    pressed, that stands in a button, or on a cart, checkout or plan page, is a button. does: its
    default action, in the app's words."""
    if role in PLAIN and (deals or "press" in can or not _ONLY_ON_THE_WAY.search(does or "") or
                           any(r in _PRESSED for r, _ in around)):
        return "ButtonControl"
    return role


_PRESSED = agent.COMMAND_TYPES - {"CheckBoxControl"}
_FILLS = frozenset("""box boxes tickbox checkbox button option thing one item for too also again
there here up out page picture image card tile result results product video story article news
headline photo post place show song about""".split())
_ORDINAL = frozenset("first second third fourth fifth last next top 1st 2nd 3rd 4th 5th".split())
_TICKS = re.compile(r"^\W*(?:(?:please|can you|could you|just)\W+)*(un ?tick|un ?check|deselect|"
                    r"remove|turn off|take off|take|disable|tick|check|select|choose|add|include|"
                    r"turn on|enable)\b", re.I)
_OPEN_IT = re.compile(r"^\W*(?:(?:please|can you|could you|just)\W+)*(?:open|show(?: me)?|see|"
                      r"view|play|watch|read|choose|select|go to|pick|press|click|tap|zoom)\b",
                      re.I)


def _objects(his: str, verb) -> list[tuple[str, set[str]]]:
    """(the verb, the words that say on what) of each part of his order that begins with one."""
    out = []
    for part in _CLAUSES.split(clean(his).replace("\u2019", "'").lower()):
        m = verb.match(part)
        if m and not _NOT.search(part):
            out.append((m[0], set(re.findall(r"[^\W_]+", part[m.end():])) - _LITTLE))
    return out


def _has(label: str, words: set[str]) -> bool:
    own = _said(label)
    return all(w in own or len(w) > 3 and w.rstrip("s") in own for w in words)


def tick_named(label: str, his: str, ticked: bool | None) -> bool:
    """Did he name this tick box ("tick the insurance", "untick save my card"), and want it the
    other way than it is? Pointing at it is not enough where it may cost something."""
    if _ACTS.search(clean(label)):
        return False
    for verb, words in _objects(his, _TICKS):
        off = bool(re.search(r"\b(?:un|de|remove|off|take|disable)", verb))
        words -= _FILLS | {"off", "on"}
        if words and _has(label, words) and (ticked is None or ticked == off):
            return True
    return False


def opens_it(label: str, his: str) -> bool:
    """A card, a picture or a story that he asked to open: by words it has, by its place ("the
    first one"), or any with a number that is no price (stars, hours, a picture's place).
    Never one that says it pays, wipes, sends or lets somebody in."""
    n = clean(label)
    if _DANGER.search(n) or _deal(n) or _ACTS.search(n):
        return False
    title = re.search(r"\d", _AMOUNT.sub("", n)) is not None
    return any(title or _has(n, words - _FILLS - _ORDINAL) and (words - _FILLS or words & _ORDINAL)
               for _, words in _objects(his, _OPEN_IT))


_LINK_WORDS = frozenset("""buy pay order reorder preorder renew subscribe unsubscribe join upgrade
donate tip rent reserve book checkout claim unlock enrol enroll deposit redeem invest sell bid bet
hire borrow recharge top complete proceed activate deactivate confirm approve accept agree
authorise authorize allow grant submit send transfer withdraw purchase clear overwrite destroy
purge terminate wipe reset delete remove erase discard empty revoke drop force kick ban evict
deploy merge release replace format cancel trash""".split())
_LINK_REST = frozenset("""today here free trial plan membership subscription premium pro plus gold
up out history chat chats account data everything file files disk table push request requests
invitation login changes booking order payment money funds cash bill bills card cart item items
user member bin spam photo photos message messages again yes""".split())


def _acts_by_name(name: str) -> bool:
    """A link that does something with money or wipes something ("Renew now", "Clear history"),
    not a headline that has such a word ("Rent control explained")."""
    ws = re.findall(r"[^\W\d_]+", name.lower())
    if _NO_DEAL.match(name):
        return False                                 # "Order history"
    if re.match(r"\W*(?:go|get) (?:pro|premium|plus|gold)\W*$", name, re.I):
        return True
    return 0 < len(ws) <= 5 and (ws[0] in _LINK_WORDS or ws[0] in _LITTLE | {"yes"}) and \
        bool(_LINK_WORDS & set(ws)) and all(
            w in _LINK_WORDS or w in _LINK_REST or w in _LITTLE for w in ws)


def _opens_a_page(name: str, link: str) -> bool:
    return not _LINK_ACTS.search(link or "") and \
        not re.match(r"\s*(?:javascript|data|vbscript):", link or "", re.I) and \
        not _acts_by_name(name) and not (len(name.split()) <= 2 and _ACTS.search(name))


def _known(name: str, role: str, link: str, page: str, asks: bool) -> bool:
    """Does this button surely do nothing that matters? asks: he only asked a question."""
    if role == "HyperlinkControl":
        return _opens_a_page(name, link)
    if _bad(name) and not _CONSENT.fullmatch(name.replace("-", " ")):
        return False
    if asks:
        return whole(name) and bool(_OPENS.match(name) or _TELLS.fullmatch(name)) or \
            page == "look" and mails.unfolds(name)
    return bool(_harmless(name, role, link, "", page) and not _ASKED_FOR.match(name) or
                _SOUND.fullmatch(name) or _BARE_TOOL.fullmatch(name) or
                whole(name) and (_OPENS.match(name) or _TOOLS.match(name)))


def of(name: str, role: str, around, page: str, exe: str = "", host: str = "",
       section: str | None = "", texts=lambda: [], dialog: bool = False,
       care: str = "", more=(), link: str = "", asks: bool | None = None,
       deals: bool = False, beside=()) -> Risk | None:
    """The kind of a press on this control. around: (role, name) of what it is in or on;
    texts(): what the window shows, read only when the name alone says nothing; care: what the
    page is about (care_of); more: its tooltip and its own id in words; link: its address;
    asks: he only asked a question (None: nobody knows, and an unknown button is no matter);
    deals: a cart, checkout or plan page (deal_page), where a tick box waits as well.
    beside: the text it belongs to, for a button that only says yes (`bare`).
    What is "unknown" may still go at once when his order asks for it (`ordered`)."""
    if role == "EditControl":
        return None                                  # only the cursor goes there
    if asks and re.match(r"calc", exe or "", re.I):
        asks = False                                 # "what is 45 times 12" is an order there
    mine = ["Add to cart" if aside(n) else clean(n) for n in (name, *more)]
    name = next((n for n in mine if re.search(r"[^\W_]", n)), "")
    # A tooltip or an id is judged as a button's: that is what it tells of.
    around = [(r, clean(n)) for r, n in around]
    names = [(role, mine[0]), *((role if role in agent.COMMAND_TYPES else "ButtonControl", n)
                                for n in mine[1:] if n), *around]
    r = _of(name, role, names, [n for _, n in around if n], page, exe, host, section, texts,
            dialog, care, link, asks, [clean(t) for t in beside])
    if r is None and deals and role == "CheckBoxControl":
        r = Risk("B", "unknown", True)
    if r is not None and r.kind == "B" and care == "money" and not r.money:
        return Risk(r.kind, r.what, True, r.for_good, r.why)
    return r


def _of(name, role, names, near, page, exe, host, section, texts, dialog, care, link,
        asks, beside=()) -> Risk | None:
    shows: list = []

    def costs() -> bool:
        """A shop, or any page that shows a price: then an unknown button may well pay."""
        shows[:] = shows or [priced([*near, *map(str, texts())])]
        return bool(care) and care != "account" or shows[0]
    if any(_CAPTCHA.search(n or "") for _, n in names):
        return Risk("C", "captcha")
    # These unfold an answer or change the language: the words in them are what they are about.
    # Only those words are left out of the check; all that is around them goes through it.
    tells = [n for _, n in names if n and not dialog and role in _TELLING and
             (_FAQ.fullmatch(n) or _TRANSLATES.fullmatch(n))]
    mild = bool(name) and name in tells
    if role in agent.COMMAND_TYPES | {"HyperlinkControl"} and _MAYBE_FREE.match(name) and (
            costs() or any(_PAY_STEP.search(clean(t)) for t in [*near, *map(str, texts())])):
        return Risk("B", "pay", True)
    for r, n in names:
        got = None if n in tells else _own(n, r, page, host)
        if got:
            what, w = got
            more = _beside(w, page, near + [str(t) for t in texts()], dialog) \
                if what == "other" else None
            if more:
                return more                          # "Confirm": what, stands beside it
            good = what == "delete" and (bool(_FOR_GOOD.search(w)) or page != "look" and
                                         exe != "explorer.exe" and
                                         not re.match(r"\W*(?:remove|move|send)\b", w, re.I))
            free = what == "pay" and not care and _free(w, [str(t) for t in texts()])
            pays = what == "pay" and not free
            if pays and _MAYBE_FREE.match(w):
                what, pays = "other", False          # no price here: seen above
            if not pays and not free and what in ("other", "pay") and _deal(w) and costs():
                what, pays = "pay", True             # "Confirm UberGo", under a fare
            return Risk("B", what, pays, good)
    if role in EDIT:
        return None
    button = role in agent.COMMAND_TYPES | {"HyperlinkControl"}
    consent = _CONSENT.fullmatch(name.replace("-", " ")) is not None
    if button and _NEUTRAL.match(name) and not consent:
        got = _beside(name, page, near + [str(t) for t in texts()], dialog)
        if got:
            return got
    if mild or consent or button and _YES.fullmatch(name):       # by the text right beside it
        its = [n for n in dict.fromkeys([*near, *beside]) if n not in tells]
        got = _beside(name, page, its, dialog) or _to_what(its)
        if got:
            return got
        if (consent or any(map(_OF_COOKIES.search, its))) and not mild and \
                of_cookies([*its, name]) is False:       # cookies, and something else
            return Risk("B", "terms", costs(), why=" ".join(its)[:120])
    if (button or role == "CustomControl") and page not in ("look", "chat") and not mild and \
            _deal(name) and costs():
        return Risk("B", "pay", True)
    if care == "store" and button and not mild and _STORE_ACTS.search(name) and \
            not _LOOKS.match(name):
        return Risk("B", what_of(name), what_of(name) == "pay")
    if care == "money" or page == "blocked" and care != "store":
        if role in ("TabItemControl", "HeaderItemControl", "RadioButtonControl") or \
                name and (_harmless(name, role, link, care, page) or
                         mild and _FAQ.fullmatch(name)):
            return None
        return Risk("B", "account" if host or care == "money" else "security")
    if page == "settings" and role not in agent.NAV_TYPES and (
            section is None or agent.SECURE_SECTION.search(section) or
            any(agent.SECURE_SECTION.search(n or "") for _, n in names)):
        return Risk("B", "security")
    if not name and role in agent.COMMAND_TYPES and page == "settings":
        return Risk("B", "unnamed")                  # nobody can tell what it does
    if page in ("look", "chat") and button and role != "CheckBoxControl":
        plain = role == "HyperlinkControl" and _opens_a_page(name, link)
        if role == "HyperlinkControl" and _acts_by_name(name):
            return Risk("B", "unknown")
        if not plain and not mild and not (name and _harmless(name, role, link, care, page)):
            return Risk("B", "unknown" if name else "unnamed")
    if asks is None or page in ("look", "chat") and not asks or role in (
            "TabItemControl", "ListItemControl", "TreeItemControl", "DataItemControl",
            "HeaderItemControl"):
        return None
    if mild or _BY.fullmatch(name) and (_MAPS.search(host or "") or not costs()):
        return None                                  # a way to get there, on a map
    if asks and role in ("CheckBoxControl", "RadioButtonControl", "SliderControl") or \
            (button or role == "CustomControl") and role != "CheckBoxControl" and not (
                name and _known(name, role, link, page, asks) or
                not name and role == "HyperlinkControl"):
        return Risk("B", "unknown", role != "HyperlinkControl" and costs())
    return None


# ---- what the box tells him, read from the live page -------------------------------------------

_CUR = r"(?:\u20b9|rs\.?|inr|us\$|\$|\u20ac|\u00a3|usd|eur|gbp|aed)"
_AMOUNT = re.compile(rf"(?<![\w]){_CUR}\s?\d[\d,]*(?:\.\d{{1,2}})?(?:\s?/-)?|"
                     r"\b\d[\d,]*(?:\.\d{1,2})?\s?(?:/-|[\u20b9\u20ac\u00a3]|(?:rupees|"
                     r"rupa(?:y|iy)e|rs|inr|usd|eur|euros?|gbp|pounds|aed|dollars|"
                     r"\u0930\u0941\u092a\u092f\u0947|\u0930\u0941\u092a\u090f|"
                     r"\u0930\u0941\.?)(?!\w))",
                     re.I)
_TOTAL = re.compile(r"\b(?:total|payable|to pay|you pay|amount|pay now|pay|transfer)\b", re.I)
_LESS = re.compile(r"\b(?:sub-?total|sav(?:e|ed|ings)|discount|was|mrp|balance|limit|"
                   r"cashback)\b", re.I)
_PAYEE = re.compile(r"^\W*(?:(?:pay(?:ing|ment)?|transfer(?:ring)?|sen[dt](?:ing)?|money)\s+to\b|"
                    r"to\s*:|to$|(?:payee|beneficiary|merchant|seller|sold by|recipient|biller)"
                    r"(?: name)?\b)\s*:?\s*(.*)$", re.I)


def amounts(texts) -> list[str]:
    return list(dict.fromkeys(" ".join(m[0].split()) for t in texts
                              for m in _AMOUNT.finditer(str(t or ""))))


def amount(name: str, texts) -> str:
    """How much, as the page shows it: on the button, else in its total; several: all of them."""
    lines = [str(t) for t in texts]
    for part in ([name], [f"{t} {lines[i + 1] if i + 1 < len(lines) and not amounts([t]) else ''}"
                          for i, t in enumerate(lines) if _TOTAL.search(t) and
                          not _LESS.search(t)], lines):
        got = amounts(part)
        if got:
            return " or ".join(got[:4]) + (" or more" if len(got) > 4 else "")
    return ""


def payee(texts) -> str:
    lines = [" ".join(str(t).split()) for t in texts]
    for i, t in enumerate(lines):
        m = _PAYEE.match(t)
        if m and len(t) <= 90:
            who = m[1] or (lines[i + 1] if i + 1 < len(lines) else "")
            if who and not amounts([who]) and re.search(r"[^\W\d_]", who):
                return who[:60]
    return ""


# ---- Excel ---------------------------------------------------------------------------------

# Excel's own functions that only calculate. Any other name (COPILOT, TRANSLATE, one of an
# add-in, the next new one) may send what is in the sheet somewhere: it waits.
_LOCAL = frozenset("""ABS ACCRINT ACCRINTM ACOS ACOSH ADDRESS AGGREGATE AMORLINC AND ARABIC
AREAS ASIN ASINH ATAN ATAN2 ATANH AVEDEV AVERAGE AVERAGEA AVERAGEIF AVERAGEIFS BASE BIN2DEC
BIN2HEX BYCOL BYROW CEILING CEILING.MATH CHAR CHOOSE CHOOSECOLS CHOOSEROWS CLEAN CODE COLUMN
COLUMNS COMBIN COMBINA CONCAT CONCATENATE CONFIDENCE.NORM CONFIDENCE.T CONVERT CORREL COS COSH
COUNT COUNTA COUNTBLANK COUNTIF COUNTIFS COUPDAYBS COUPDAYS COUPNCD COUPNUM COUPPCD COVARIANCE.P
COVARIANCE.S CUMIPMT CUMPRINC DATE DATEDIF DATEVALUE DAVERAGE DAY DAYS DAYS360 DB DCOUNT DCOUNTA
DDB DEC2BIN DEC2HEX DEGREES DEVSQ DGET DISC DMAX DMIN DOLLAR DOLLARDE DOLLARFR DROP DSUM DURATION
EDATE EFFECT EOMONTH ERROR.TYPE EVEN EXACT EXP EXPAND EXPON.DIST F.DIST F.INV F.TEST FACT FALSE
FILTER FIND FIXED FLOOR FLOOR.MATH FORECAST FORECAST.ETS FORECAST.LINEAR FORMULATEXT FREQUENCY FV
FVSCHEDULE GCD GEOMEAN GETPIVOTDATA GROUPBY GROWTH HARMEAN HEX2DEC HLOOKUP HOUR HSTACK IF IFERROR
IFNA IFS INDEX INT INTERCEPT INTRATE IPMT IRR ISERR ISERROR ISEVEN ISFORMULA ISLOGICAL
ISNA ISNONTEXT ISNUMBER ISO.CEILING ISODD ISOWEEKNUM ISPMT ISREF ISTEXT KURT LAMBDA LARGE LCM LEFT
LEN LET LINEST LN LOG LOG10 LOGEST LOOKUP LOWER MAKEARRAY MAP MATCH MAX MAXA MAXIFS MDETERM
MDURATION MEDIAN MID MIN MINA MINIFS MINUTE MINVERSE MIRR MMULT MOD MODE MODE.MULT MODE.SNGL MONTH
MROUND MUNIT N NA NETWORKDAYS NETWORKDAYS.INTL NOMINAL NORM.DIST NORM.INV NORM.S.DIST NORM.S.INV
NORMDIST NORMINV NORMSDIST NORMSINV NOT NOW NPER NPV NUMBERVALUE ODD OFFSET OR PDURATION PEARSON
PERCENTILE PERCENTILE.EXC PERCENTILE.INC PERCENTOF PERCENTRANK PERCENTRANK.EXC PERCENTRANK.INC
PERMUT PHI PI PIVOTBY PMT POISSON.DIST POWER PPMT PRICE PRICEDISC PRICEMAT PRODUCT PROPER PV
QUARTILE QUARTILE.EXC QUARTILE.INC QUOTIENT RADIANS RAND RANDARRAY RANDBETWEEN RANK RANK.AVG
RANK.EQ RATE RECEIVED REDUCE REGEXEXTRACT REGEXREPLACE REGEXTEST REPLACE REPT RIGHT ROMAN ROUND
ROUNDDOWN ROUNDUP ROW ROWS RRI RSQ SCAN SEARCH SECOND SEQUENCE SHEET SHEETS SIGN SIN SINH SKEW SLN
SLOPE SMALL SORT SORTBY SQRT STANDARDIZE STDEV STDEV.P STDEV.S STDEVA STDEVP STEYX SUBSTITUTE
SUBTOTAL SUM SUMIF SUMIFS SUMPRODUCT SUMSQ SUMX2MY2 SUMX2PY2 SUMXMY2 SWITCH SYD T T.DIST T.INV
T.INV.2T T.TEST TAKE TAN TANH TBILLEQ TBILLPRICE TBILLYIELD TEXT TEXTAFTER TEXTBEFORE TEXTJOIN
TEXTSPLIT TIME TIMEVALUE TOCOL TODAY TOROW TRANSPOSE TREND TRIM TRIMMEAN TRIMRANGE TRUE TRUNC TYPE
UNICHAR UNICODE UNIQUE UPPER VALUE VALUETOTEXT VAR VAR.P VAR.S VARA VARP VDB VLOOKUP VSTACK
WEEKDAY WEEKNUM WORKDAY WORKDAY.INTL WRAPCOLS WRAPROWS XIRR XLOOKUP XMATCH XNPV XOR YEAR YEARFRAC
YIELD YIELDDISC YIELDMAT Z.TEST""".split())


def unknown_function(formula: str) -> bool:
    bare = re.sub(r"\"[^\"]*\"|'[^']*'!", " ", formula)
    return any(re.sub(r"^_xlfn\.(?:_xlws\.)?", "", f, flags=re.I).upper() not in _LOCAL
               for f in re.findall(r"([A-Za-z_@][\w.]*)\s*\(", bare))
