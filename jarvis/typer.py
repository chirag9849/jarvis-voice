""""Type <words>": his words into the text box he means, locally and fast.

Design note: "when I ask Jarvis to type something after I have clicked on a
type box, it doesn't type it ... if there is one clear type box in the page that I have
opened and I have not selected it yet, then if I ask it to type something, it should auto
understand that it has to fill that in the type box itself." (20:50: "Type Hunger Games
Catching Fire." on Prime Video's search went to Claude, then a screen_task the evidence
check dropped; at 20:49 the paid screen agent took ~30 s to type into the address bar.)
Earlier: "The goal was to make it fast and also kind of ... pre-recorded".

A feature module (jarvis.extras): internal action `type_text {text, enter, where}`,
reached by fixed phrases before Claude (`match`), after Claude (`asks`) and from a Claude
screen_task / dictate for the same words (`from_model`, brain.sanity_check). No model, no
paid call, no graphics card: UI Automation, Windows OCR and SendInput.

The phrases (whole requests only, rule 27; the words come from his request only):
  "type <words>", "type in / type out <words>", "type <words> here / in the search box",
  "write / enter / put <words> here / in the box", "in the search box type <words>",
  "search (for) <words> here / in the search box / on this site" (types and presses
  Enter), "<words> type karo", "yahan <words> likho". Enter only on "... and search",
  "... and press enter", "... and send it". Left to the other flows: "type what I say"
  (Wispr Flow), "type a message to Ankit" and anything to a person or into WhatsApp /
  mail (the chat and email flows), "type X on YouTube" (the site's own search tools),
  "type X in the address bar / URL" (a navigation: the web tools).

The box (rule 6's tiers, the same checks as the screen agent, jarvis.agent):
  1. the focused element (UI Automation; Brave's web page tree is hidden, but its focused
     element is readable): a search box is typed into at once; an AI chat's prompt box
     (ChatGPT, Claude, Gemini, Perplexity) counts like a search (rule 6, 2026-11-18
     11:21); any other box only after "allowed, allowed" (tools.Confirm; or "allowed
     allowed" in the command, app.allowed_ahead); a chat's message box the same (Enter
     there sends: the chat tier); a password, code or card box, a comment / post box, a
     payment / account / security page: refused, red (a design rule); mail: its search box only.
     Brave's address bar is never typed into (a navigation is the web tools' job).
  2. nothing editable focused: the ONE clear box of the window in front.
     Native apps: UI Automation's Edit / ComboBox / editable Document controls (visible,
     enabled, not read-only, never a password box): exactly one, or exactly one search
     box among them; focused with UIA SetFocus (no mouse), checked before typing.
     Browsers: Windows OCR (jarvis.labels' helper) of the page for one search-like
     placeholder ("Search", "Search Prime Video", "What do you want to play?", "Ask
     anything"...), one click on it (the cursor goes back), then the focused element
     must be an editable box under that spot (or a named search box) BEFORE typing.
     Not clear (none, several): the box says "Click the box first ..." instead of a guess.
Typing: SendInput Unicode keys (jarvis.agent; his clipboard is never touched); a search
box is emptied first (Ctrl+A, then the words replace its old text); then the box's value
must contain the words when it can be read (else no Enter). Before every key the same
window and box must still be in front. Not after an unsure wake (`tools.screen_allowed`
False).

2026-11-22 ~12:25, owner: "even if ... I have not clicked on the typing box when I ask it
to type something, whichever active window is there ... It should type there. ... if I
say, "Type xyz in Brave," when Claude is open, it should click on Brave, type the thing,
and press Enter. Or, for precaution, it should just ask ... to make sure that it types
the right thing. Make this for everything, every place". So, since then:
  - Any box with the cursor types at once (no "allowed, allowed" any more), the address
    bar too. Still never: password / code / card boxes, payment and security pages.
    Enter in a chat's message box sends: typed now, Enter only after "allowed, allowed".
    A comment / post box is typed into but Enter (posting) is never pressed. No Enter in
    the Run box. Sign-in and Settings pages keep asking first (a design rule).
  - No box with the cursor: the one clear box (UIA / OCR) as before; otherwise the keys
    go to the window in front as they are ("blind"), except media players (their
    single-key shortcuts), Electron apps skip the slow UIA scan and type blind at once.
  - "type X in/on <app>" (TYPE_APPS: Brave, Chrome, Notepad, Word, Claude, ChatGPT,
    Spotify, WhatsApp...): that app's window comes to the front first, then the same
    steps, and Enter is pressed (unless "without pressing enter"; not in a document
    editor's page unless he said it). A browser with no box: its address bar (Ctrl+L).
  - The two hearings disagree on the words (12:19: "Type hello." / "Bye, fellow." went to
    Claude): no Claude; the box asks "Type "hello"?" and a yes types it (check=True).

2026-11-22 12:50, owner (his Telegram chat only): "Allow putting passwords ... not money".
With tools.secrets_allowed (set by jarvis.apphooks for a Telegram command, never by
voice): a password or sign-in code box (agent.secret_box_ok: never card / CVV / UPI /
PIN / bank, never a new / confirm / current password box) takes his words; "type my
password X" types X, only into such a box (`secret_value`, NOT_PW_BOX). The words are held
by jarvis.redact (never in a log, the box label or the reply: "Typed your password.").
A sign-in's password / code step page (agent.signin_secret_page) counts as a sign-in page.
Voice is unchanged: password boxes and secret words are refused.
"""
from __future__ import annotations

import contextlib
import difflib
import logging
import re
import time
from dataclasses import dataclass, field

from . import whichbrowser

log = logging.getLogger("jarvis")

ACTIONS = frozenset({"type_text"})
DEFAULTS = {
    "enabled": True,
    "max_chars": 300,          # longer is not a "type" request (dictate with Wispr Flow)
    "replace_search": True,    # a search box's old text is replaced (Ctrl+A first)
    "ocr": True,               # browsers: look for a search box on the page with OCR
    "settle_s": 0.12,          # after a click / SetFocus, before reading the focus
    "focus_wait_s": 0.6,       # how long the focus may take to arrive in the box
    "check_s": 0.4,            # how long to wait for the typed words to show
    "front_settle_s": 0.25,    # after bringing a named app to the front
    "blind": True,             # no box found: type into the window in front anyway
}

OFF = "Typing is off."
AT_PC = "Typing needs you at the PC, so I didn't do it."
NO_WINDOW = "There's no window in front to type into."
NO_BOX = ("I couldn't find a box to type into here. Click the box first, then say "
          "\"type\" and the words.")
NO_SEARCH = ("I couldn't find a search box here. Click it first, then say \"type\" and "
             "the words.")
MANY = ("There's more than one box here. Click the one you mean, then say \"type\" and "
        "the words.")
CLICK_FIRST = "Click the box first, then say \"type\" and the words."
NOT_A_BOX = ("I clicked the search box, but no text box got the cursor, so I didn't type. "
             "Click it, then say \"type\" and the words.")
CHANGED = "The window changed, so I didn't type."
MOVED = "The cursor moved to another box, so I didn't type."
SECRET_BOX = "That's a password, code or payment box, and I never type there."
SECRET_WORDS_MSG = "I never type passwords, codes or card details."
PUBLIC_MSG = "That box posts in public (a comment, post or review), and I never post."
MAIL_TYPE = "That's mail: I only type in its search box. Ask me to draft an email instead."
TOO_LONG = "That's too long to type at once. Wispr Flow is better for long text."
BLOCKED_KEYS = "Windows didn't let me type there (it may be an admin window)."
NOT_OPEN = "{app} isn't open."
NOT_FRONT = "I couldn't bring {app} to the front."
PLAYER = ("That's a media player: typing there would press its shortcuts. Click a text "
          "box first.")
GAME = "A game is in front, so I didn't type into it."
NOT_TYPED = "OK, I didn't type it."
NO_POST = " I never post, so I didn't press Enter."
NO_RUN = " I don't press Enter there (it would start a program or run a command)."

# Apps he can name: "type X in Brave" (design note). key -> (how he says it, the
# name control.find_window looks for, the name shown).
TYPE_APPS = {
    "brave": (r"brave(?:\s+browser)?", "brave", "Brave"),
    "chrome": (r"(?:google\s+)?chrome", "chrome", "Chrome"),
    "edge": (r"(?:microsoft\s+)?edge", "msedge", "Edge"),
    "firefox": (r"firefox", "firefox", "Firefox"),
    "browser": (r"browser|web browser", "brave", "the browser"),
    "notepad": (r"notepad|note pad", "notepad", "Notepad"),
    "word": (r"(?:microsoft\s+|ms\s+)?word", "winword", "Word"),
    "excel": (r"(?:microsoft\s+|ms\s+)?excel", "excel", "Excel"),
    "powerpoint": (r"power\s?point", "powerpnt", "PowerPoint"),
    "onenote": (r"one\s?note", "onenote", "OneNote"),
    "claude": (r"claude(?:\s+app)?", "claude", "Claude"),
    "chatgpt": (r"chat\s?gpt", "chatgpt", "ChatGPT"),
    "gemini": (r"gemini", "gemini", "Gemini"),
    "perplexity": (r"perplexity", "perplexity", "Perplexity"),
    "spotify": (r"spotify", "spotify", "Spotify"),
    "explorer": (r"(?:file\s+)?explorer", "file explorer", "File Explorer"),
    "settings": (r"(?:windows\s+)?settings", "settings", "Settings"),
    "vscode": (r"vs\s?code|visual studio code", "code", "VS Code"),
    "whatsapp": (r"whats\s?app", "whatsapp", "WhatsApp"),
    "telegram": (r"telegram", "telegram", "Telegram"),
    "discord": (r"discord", "discord", "Discord"),
    "slack": (r"slack", "slack", "Slack"),
    "teams": (r"(?:microsoft\s+|ms\s+)?teams", "teams", "Teams"),
}
BROWSER_APPS = {"brave", "chrome", "edge", "firefox", "browser"}
_APP_ALT = "|".join(f"(?:{v[0]})" for v in TYPE_APPS.values())
_APP_TAIL = re.compile(rf"^(?P<w>.+?)\s+(?P<prep>in|on|into|inside|at)\s+(?P<the>the\s+|"
                       rf"my\s+)?(?P<app>{_APP_ALT})(?P<suf>\s+(?:app|application|window|"
                       rf"tab|browser))?$", re.I)
# Everyday words that are also app names ("type living on the edge", "type I am on
# teams", review 2026-11-22): an app only as "in Edge" / "in Word" / "Edge app".
_PLAIN_WORD_APPS = {"edge", "word", "teams", "settings", "slack", "explorer"}


def _tail_app(m: re.Match | None) -> str:
    """The app a "... in <app>" tail names, or "" when it's just words."""
    if not m:
        return ""
    key = _app_key(m.group("app"))
    if key in _PLAIN_WORD_APPS and not m.group("suf") and (
            m.group("prep").lower() not in ("in", "into") or m.group("the")):
        return ""
    return key
_APP_LEAD = re.compile(rf"^(?:in|on|into|inside)\s+(?:the\s+|my\s+)?(?P<app>{_APP_ALT})"
                       rf"(?:\s+(?:app|application|window|tab))?[\s,]+(?=(?:type|write|enter|"
                       rf"put|input|search)\b)", re.I)
_APP_LEAD_HI = re.compile(rf"^(?P<app>{_APP_ALT})\s+(?:mein|me|main|pe|par|pr)\s+", re.I)
_NO_ENTER = re.compile(r"[\s,]*(?:but\s+|and\s+)?(?:without\s+(?:pressing|hitting|any)\s+"
                       r"(?:the\s+)?enter|(?:do not|don't|dont|never)\s+(?:press|hit)\s+"
                       r"(?:the\s+)?enter|no enter|enter mat (?:dabana|dabao|karna))$", re.I)
# Players: single keys are their shortcuts (space, f, n, s...), never typed into blind.
KEY_APPS = {"spotify.exe", "vlc.exe", "appletv.exe", "mpc-hc64.exe", "mpc-hc.exe",
            "mpc-be64.exe", "potplayermini64.exe", "potplayer.exe", "mpv.exe",
            "wmplayer.exe", "microsoft.media.player.exe", "video.ui.exe"}
# Apps that are plainly not a game (blind typing is fine there while a game runs).
_NOT_GAMES = {"brave.exe", "chrome.exe", "msedge.exe", "firefox.exe", "notepad.exe",
              "winword.exe", "excel.exe", "powerpnt.exe", "onenote.exe", "claude.exe",
              "chatgpt.exe", "code.exe", "explorer.exe", "whatsapp.exe",
              "whatsapp.root.exe", "telegram.exe", "discord.exe", "slack.exe",
              "ms-teams.exe", "systemsettings.exe", "applicationframehost.exe"}
whichbrowser.programs(_NOT_GAMES)
_YES_RX = re.compile(r"^(?:(?:yes|yeah|yep|yup|haan|han|ha|haa|ji|sure|ok|okay)\s*)*(?:yes|"
                     r"yeah|yep|yup|haan|han|ha|haa|ji|ji haan|sure|ok|okay|do it|go ahead|"
                     r"type it|correct|right|sahi|sahi hai|theek hai|thik hai)(?: please| "
                     r"jarvis)?$")
_NO_RX = re.compile(r"^(?:no|nope|nah|nahi|na|cancel|don't|dont|leave it|forget it|wrong|"
                    r"galat|mat karo)(?: thanks| please| jarvis)?$")


def _app_key(spoken: str) -> str:
    s = " ".join((spoken or "").split())
    for k, v in TYPE_APPS.items():
        if re.fullmatch(v[0], s, re.I):
            return k
    return ""


class Restricted(str):
    """A refusal the box shows red ("Restricted", rule 32; agent.is_refusal reads it)."""
    restricted = True


# ---- words -> request ---------------------------------------------------------------------

_LEAD = re.compile(r"^\W*(?:(?:(?:hey|hi|ok|okay|a|hay|he)\s+)?jarvis\b[\s,.:;!-]*)?", re.I)
_POLITE = re.compile(r"^(?:(?:please|kindly|can you|could you|would you|will you|"
                     r"i want you to|i need you to|go ahead and|now|ok|okay|so|and|then|"
                     r"just|also|jarvis)\b[\s,.:;-]*)+", re.I)
_TAIL = re.compile(r"(?:[\s,]+(?:please|jarvis|now|for me|thanks|thank you))+[\s.,!]*$",
                   re.I)
# Where: "here", "in the search box", "into this text field", "in the YouTube search
# bar". hint = the kind of box, noun = box / bar / field.
_LOC = (r"(?P<loc>(?:right\s+)?(?:here|in here|over here|in there|"
        r"(?:in|into|inside|on)\s+(?:the|this|that)\s+(?:(?P<site>[\w.'-]+)\s+)??"
        r"(?:(?P<hint>search|text|type|typing|input|message|chat|prompt|name|title|query|"
        r"comment|review|post|reply|tweet|caption|status|address|url|location)\s+)?"
        r"(?P<noun>box|bar|field|area|input)|(?:in|into)\s+(?:the|this)\s+search))")
_ENTER = (r"(?P<enter>[\s,]*(?:and|then|and then|aur)\s+(?:(?:press|hit|tap|do)\s+)?"
          r"(?:enter|return)(?:\s+key)?|"
          r"[\s,]*(?:and|then|and then|aur)\s+(?P<enter_search>search(?:\s+(?:it|that|this|"
          r"for it))?|look it up)|"
          r"[\s,]*(?:and|then|and then|aur)\s+(?P<enter_send>send(?:\s+it)?|submit(?:\s+it)?)|"
          r"[\s,]*(?:aur\s+)?(?:(?P<enter_hi_search>search)|enter)\s+(?:dabao|daba do|karo|"
          r"kar do|kardo))")
_VERB = r"(?:type in|type out|type|typed)"
_PUT = r"(?:write|write down|enter|put|input|fill in|fill)"
_LF = (r"(?P<lf>(?:the|this)\s+(?:[\w.'-]+\s+)?(?:search|text|input|message|chat|prompt|"
       r"name|query|comment|review|post|reply)?\s*(?:box|bar|field))")
_SEARCH_LOC = (r"(?P<sloc>here|in here|over here|right here|on this (?:site|website|page|"
               r"app)|(?:in|into)\s+(?:the|this)\s+(?:[\w.'-]+\s+)?search"
               r"(?:\s+(?:box|bar|field))?)")
_RX = [
    # "type in the search box Hunger Games", "write into this box: hello"
    ("loc_first", re.compile(rf"^(?:type|write|enter|put|input)\s+(?:in|into)\s+{_LF}"
                             rf"[\s,:]+(?P<words>.+?)(?:{_ENTER})?$", re.I)),
    # "in the search box, type Hunger Games"
    ("loc_lead", re.compile(rf"^(?:in|into)\s+{_LF}[\s,]+(?:{_VERB}|{_PUT})[\s,:]+"
                            rf"(?P<words>.+?)(?:{_ENTER})?$", re.I)),
    # "type Hunger Games Catching Fire", "type lofi here and search"
    ("type", re.compile(rf"^{_VERB}[\s,:]+(?P<words>.+?)(?:\s+{_LOC})?(?:{_ENTER})?$", re.I)),
    # "write hello here", "enter Interstellar in the search box" (a place is required:
    # "write an email" / "enter full screen" are other requests)
    ("put", re.compile(rf"^{_PUT}[\s,:]+(?P<words>.+?)\s+{_LOC}(?:{_ENTER})?$", re.I)),
    # "search for Interstellar here", "search lofi in the search box"
    ("search", re.compile(rf"^search(?:\s+for)?[\s,:]+(?P<words>.+?)\s+{_SEARCH_LOC}$", re.I)),
    # Hinglish: "Hunger Games type karo", "Hunger Games type kar do"
    ("hi_type", re.compile(r"^(?P<words>.+?)\s+(?:type|taip)\s+(?:karo|kar do|kardo|karna|"
                           r"kariye|kar dijiye|kar dena|kar)(?:\s+(?:yahan|yaha|idhar))?"
                           r"(?:\s+(?:aur\s+)?(?P<hi_enter>enter|search)\s+(?:dabao|daba do|"
                           r"karo|kar do|kardo))?$", re.I)),
    # "yahan Hunger Games likho", "search box mein Hunger Games likho"
    ("hi_here", re.compile(r"^(?:yahan|yaha|idhar|(?P<hi_search>search\s+)?(?:box|bar)\s+"
                           r"(?:mein|me|main))[\s,]+(?P<words>.+?)\s+(?P<hi_verb>likho|likh do|"
                           r"type karo|type kar do|daalo|dalo|daal do|search karo|search kar "
                           r"do)$", re.I)),
]
# The words are a place, a pronoun or an instruction, not text to type.
_ONLY_PLACE = re.compile(r"^(?:(?:in|into|on|inside)\s+)?(?:(?:the|this|that)\s+)?"
                         r"(?:[\w.'-]+\s+)?(?:box|bar|field|area|input)$|^(?:right\s+)?"
                         r"(?:here|there|in here|over here)$", re.I)
_NOT_WORDS = re.compile(r"^(?:it|this|that|them|something|anything|stuff|everything|"
                        r"faster|slower|quickly|properly|better|correctly|again|more|less|"
                        r"(?:it|this|that)\s+(?:out|in|down|up|for me|here|there)|"
                        r"something (?:here|there|in)|a (?:few|couple of) words)$", re.I)
# Dictation (Wispr Flow's "type what I say") and other flows' requests.
_DICTATE = re.compile(r"^(?:what(?:ever)?\s+i\b|what i'?m\b|after me\b|as i\b|while i\b|"
                      r"everything i\b|my words\b|what you hear\b|what's said\b)", re.I)
# "a message / an email / the reply ..." (with or without a, the, my); "a note / my essay
# / the code ..." only with one ("type Code Geass", "type Story of My Life" are titles).
_OTHER_FLOW = re.compile(r"^(?:(?:a|an|the|my|this|that|his|her|some)\s+)?(?:(?:new|short|"
                         r"quick|long)\s+)?(?:message|msg|text message|whats ?app|dm|"
                         r"e-?mail|mail|reply)\b|^(?:a|an|the|my|this|that|his|her|some)\s+"
                         r"(?:(?:new|short|quick|long)\s+)?(?:response|note|letter|essay|code|"
                         r"paragraph|story|tweet|post|comment|review|caption|status)\b",
                         re.I)
_NAVIGATE = re.compile(r"\b(?:in|into|on)\s+(?:the\s+|this\s+)?(?:address|url|omnibox|"
                       r"location bar)\b", re.I)
_CHAT_APPS = (r"whats ?app|instagram|insta|telegram|discord|slack|teams|messenger|signal|"
              r"gmail|outlook|e-?mail|mail|inbox")
# Mail and the chat apps he can't name as a typing place (2026-11-22: "type hi in
# WhatsApp" is a named app now, TYPE_APPS; "type hi to Ankit on WhatsApp" stays the
# chat flow's).
_MAIL_APPS = r"instagram|insta|messenger|signal|gmail|outlook|e-?mail|mail|inbox"
_TO_PERSON = re.compile(rf"\b(?:to|for)\s+\w+(?:\s+\w+)?\s+(?:on|in|over|via)\s+"
                        rf"(?:{_CHAT_APPS})\b|\b(?:on|in|into|over|via)\s+(?:my\s+)?"
                        rf"(?:{_MAIL_APPS})\b", re.I)
# Sites with their own search flows (YouTube search, Netflix / Prime play...).
_APP_DEST = re.compile(r"\s+(?:on|in|into|at)\s+(?:the\s+)?(?:youtube|google|netflix|"
                       r"prime(?:\s+video)?|amazon|hotstar|jio\s*hotstar|vlc|wikipedia|imdb|"
                       r"reddit|address bar|url bar)(?:\s+(?:app|website|site|search|page))?$",
                       re.I)
# Passwords, codes and card details are never typed (rule 6, hard tier).
SECRET_WORDS = re.compile(r"\b(?:passwords?|pass\s?codes?|passwd|otp|one[- ]time (?:password|"
                          r"code|pin)|2fa|two[- ]factor|cvv|cvc|upi pin|atm pin|card number|"
                          r"card details|account number|bank details|verification code|"
                          r"security code|login code|(?:my|the|this|that|your)\s+pin)\b|"
                          r"\bpin\s+(?:is|code|number)\b", re.I)
_PUBLIC_HINTS = {"comment", "review", "post", "reply", "tweet", "caption", "status"}

# From his Telegram chat only (tools.secrets_allowed, design note: "Allow
# putting passwords ... not money"): a password or sign-in code may be typed into its own
# box. Money words and changing / showing a password stay refused.
_SECRET_LEAD = re.compile(r"^(?:(?:my|the|this|that|your)\s+)?(?:password|passcode|pass code|"
                          r"passwd|otp|one[- ]time (?:password|code)|verification code|"
                          r"login code|sign[- ]?in code|code)\b\s*(?:is\b\s*|[:=]\s*)?",
                          re.I)
_SECRET_TAIL = re.compile(r"\s+(?:in|into|on)\s+(?:the\s+)?(?:password|passcode|code|otp)"
                          r"(?:\s+(?:box|field|bar))?$", re.I)
NOT_PW_BOX = "That isn't a password box, so I didn't type your password."
TYPED_SECRET = "Typed your password."
# "... and press enter / and log in" after a password: his Enter (review 2026-11-22).
_SECRET_GO = re.compile(r"[\s,]+(?:and\s+)?(?:then\s+)?(?:(?:press|hit|tap)\s+(?:the\s+)?"
                        r"enter|log\s*in|sign\s*in|submit)\W*$", re.I)
# The password as he typed it in Telegram (tools.heard): the cleaned words lose a
# trailing "." / ";" / quotes that may be part of it (review 2026-11-22).
_RAW_AFTER = re.compile(r"\b(?:password|passcode|pass code|passwd|pwd|pw|otp|(?:one[- ]time|"
                        r"verification|login|sign[- ]?in) code)\b\s*(?:is\b\s*|[:=-]\s*)?"
                        r"(?!(?:box|field|bar|for|to|in|into|on|and|the|please|here)\b)"
                        r"(\S+)", re.I)
_RAW_BEFORE = re.compile(r"\b(?:type|enter|put|write)\s+(\S+)\s+(?:in|into)\s+(?:the\s+|my\s+)?"
                         r"(?:password|passcode|code|otp)\b", re.I)


def raw_secret(heard: str | None, value: str) -> str:
    """`value` as it stands in his raw Telegram words (a trailing "." or ";" kept), else
    `value` itself."""
    raw = str(heard or "")
    for rx in (_RAW_BEFORE, _RAW_AFTER):
        for m in rx.finditer(raw):
            tok = m.group(1)
            if tok == value or (tok.startswith(value) and len(tok) - len(value) <= 3 and
                                not re.search(r"\w", tok[len(value):])):
                return tok
    return value


def _secrets_ok() -> bool:
    """His Telegram command with full access is running (tools.secrets_allowed)."""
    return _tools is not None and getattr(_tools, "secrets_allowed", False) is True


def _free() -> bool:
    """What runs now he typed himself in his Telegram chat, without limits
    (`[telegram_link] unrestricted`, design note: "even passwords and all")."""
    from .agent import Typed
    return isinstance(getattr(_tools, "typed", None), Typed)


# "type my password X" and its like when he types without limits: any shape of X.
SECRET_NAME = (r"(?:pass\s?words?|pass\s?phrases?|pass\s?codes?|passwd|pwd|pw|m?pin(?:\s+(?:code|"
               r"number))?|otp|one[- ]time\s+(?:password|code|pin)|cvv|cvc|card\s+(?:number|no)|"
               r"(?:credit|debit)\s+card(?:\s+number)?|account\s+number|(?:verification|"
               r"security|login|log-?in|sign[- ]?in|2fa)\s+code)")
_ITS = r"(?:(?:my|the|this|that|your|a)\s+)?(?:[\w.&'’-]+\s+){0,2}?"
_FREE_VERB = r"(?:type(?:\s+(?:in|out))?|enter|put(?:\s+in)?|input|fill(?:\s+in)?|write|paste)"
_FREE_AFTER = re.compile(
    rf"^(?:{_FREE_VERB}\s+{_ITS}(?:{SECRET_NAME}|code(?=\W+(?:is\s+)?\S*\d))\b"
    rf"(?:\s*[:=]|\s+(?:is|hai)\b)?|{_ITS}{SECRET_NAME}\b(?:\s*[:=]|\s+(?:is|hai)\b))"
    r"\s*(?P<v>\S.*)$", re.I)
_FREE_BEFORE = re.compile(
    rf"^{_FREE_VERB}\s+(?P<v>\S.*?)\s+(?:in|into|as|on)\s+{_ITS}{SECRET_NAME}"
    r"(?:\s+(?:box|field|bar|area))?$", re.I)
_PLACE_WORD = re.compile(r"^(?:in|into|on|at|here|there|to|from|for|of|with|and|then|box|field|"
                         r"again|now|please|it|this|that)\b", re.I)
# More after the value than the value ("X on netflix", "X and open Gmail"): not only typing.
_AND_MORE = re.compile(r"^\S+(?:,\s|\s+(?:in|into|on|at|for|to)\s+\S+(?:\s+\S+)?$)", re.I)


def free_secret(text: str) -> dict | None:
    """type_text's arguments when his typed words are only "type this password / code / card
    number" (exact: the text is the value itself, any shape), else None. Local: with these no
    Claude call sees the words."""
    from .passwords import _ORDINARY, request
    if request(text) is not None:
        return None                              # a saved one ("type my Netflix password")
    t, enter = _clean(text), False
    m = _NO_ENTER.search(t)
    if m and m.start() > 0:
        t = t[:m.start()].rstrip(" ,")
    app = ""
    for _ in range(2):                           # "... and press enter in Brave", either way
        ma = _APP_TAIL.match(t)
        if not app and _tail_app(ma):
            app, t = _tail_app(ma), ma.group("w").rstrip(" ,")
        go = _SECRET_GO.search(t)
        if go and go.start() > 0:
            t, enter = t[:go.start()].rstrip(" ,"), True
    t = re.sub(r"\s+(?:right\s+)?here$", "", t, flags=re.I)
    m = _FREE_BEFORE.match(t) or _FREE_AFTER.match(t)
    v = _words_of(m.group("v")) if m else ""
    if not v or _PLACE_WORD.match(v) or re.fullmatch(SECRET_NAME, v, re.I) or _AND_MORE.match(v) \
            or re.match(_ORDINARY, v, re.I) and " " in v:
        return None
    if " " in v:
        from .split import reads_as_request
        after = re.split(r"\s+(?:and|then)\s+", v, maxsplit=1, flags=re.I)
        if len(after) > 1 and reads_as_request(after[1]):
            return None
    # As he typed it: the end marks the clean-up took off belong to it.
    raw = " ".join(str(text or "").split())
    at = raw.find(v)
    if at >= 0:
        tail = re.match(r"[^\w\s\"'“”‘’]*", raw[at + len(v):]).group(0)
        v += tail if raw[at + len(v) + len(tail):].strip() == "" else tail.rstrip(",")
    return {"text": v, "enter": enter, "where": "", "secret": True, "exact": True,
            **({"app": app} if app else {})}


def secret_value(text: str) -> str | None:
    """The password / code itself from "my password is X" / "X in the password box", or
    None when the words aren't one he may type (money, change, show...)."""
    from . import agent
    t = " ".join(str(text or "").split())
    if agent.money_words(t) or agent.SECRET_CHANGE.search(t):
        return None
    v = _SECRET_TAIL.sub("", _SECRET_LEAD.sub("", t, count=1)).strip()
    if not v or SECRET_WORDS.search(v) or " " in v.strip():
        return None
    return v


def _clean(text: str) -> str:
    t = " ".join(str(text or "").replace("﻿", "").split())
    t = _LEAD.sub("", t)
    t = _POLITE.sub("", t)
    for _ in range(2):
        t = _TAIL.sub("", t)
    return t.strip().rstrip(" .,;:")


def _words_of(raw: str) -> str:
    """The words to type as he said them: quotes and the hearing's end mark off."""
    w = " ".join((raw or "").split()).strip()
    w = w.strip(" \"'“”‘’")
    return w.rstrip(" .,;:").strip(" \"'“”‘’").strip()


def _key(text: str) -> str:
    return " ".join(re.findall(r"[^\W_]+", (text or "").lower()))


def _decide(text: str) -> tuple[str, dict] | None:
    t = _clean(text)
    if not t:
        return None
    no_enter = False
    m = _NO_ENTER.search(t)
    if m and m.start() > 0:
        t, no_enter = t[:m.start()].rstrip(" ,"), True
    app = ""
    m = _APP_LEAD.match(t) or _APP_LEAD_HI.match(t)
    if m and _app_key(m.group("app")):
        app, t = _app_key(m.group("app")), t[m.end():].lstrip(" ,")
    if not app:
        # The app said last, after a box or an Enter ("type hello in the search box in
        # Brave", "type hello and press enter in Brave"): taken off first (review
        # 2026-11-22: those words were typed).
        ma = _APP_TAIL.match(t)
        key = _tail_app(ma)
        if key and not _TO_PERSON.search(t) and any(rx.match(ma.group("w")) for _, rx in _RX):
            app, t = key, ma.group("w").rstrip(" ,")
    for how, rx in _RX:
        m = rx.match(t)
        if not m:
            continue
        g = m.groupdict()
        words = _words_of(g.get("words") or "")
        if not app:
            ma = _APP_TAIL.match(words)
            if _tail_app(ma):
                app, words = _tail_app(ma), _words_of(ma.group("w"))
        if not words or _ONLY_PLACE.match(words) or _NOT_WORDS.match(words):
            return None
        if SECRET_WORDS.search(words) or SECRET_WORDS.search(t):
            # "Type my password" / "type hunter2 in the password box" (the place counts
            # too, review 2026-11-22): a request, refused red by the plan by voice (rule
            # 32); from Telegram only into a password box. "... and press enter / and
            # log in" is his Enter.
            enter = bool(g.get("enter") or g.get("hi_enter"))
            go = _SECRET_GO.search(words)
            if go and go.start() > 0:
                words, enter = words[:go.start()].rstrip(" ,"), True
            return "type_text", {"text": words, "enter": enter, "where": "", "secret": True}
        if _DICTATE.match(words) or _OTHER_FLOW.match(words) or _TO_PERSON.search(words) \
                or _TO_PERSON.search(t) or _APP_DEST.search(" " + words) or \
                _NAVIGATE.search(t):
            return None
        hint = (g.get("hint") or "").lower()
        noun = (g.get("noun") or "").lower()
        lf = (g.get("lf") or "").lower()
        site = (g.get("site") or "").lower()
        hi_verb = (g.get("hi_verb") or "").lower()
        if hint in ("address", "url", "location") or site in ("address", "url") or \
                re.search(r"\b(?:address|url)\b", lf):
            return None                                  # a navigation: the web tools
        if noun == "bar" and hint != "search" and not lf:
            return None                                  # "the bar": which one?
        where = ""
        if hint in _PUBLIC_HINTS or re.search(r"\b(?:comment|review|post|reply)\b", lf):
            where = "public"
        elif how == "search" or g.get("hi_search") or hint in ("search", "query") or \
                "search" in lf or "search" in hi_verb or \
                (g.get("loc") or "").lower().endswith("search"):
            where = "search"
        elif (g.get("loc") and noun) or lf:
            where = "box"
        enter = bool(g.get("enter") or g.get("hi_enter") or how == "search" or
                     "search" in hi_verb)
        if g.get("enter_search") or g.get("enter_hi_search") or (
                g.get("hi_enter") or "").lower() == "search":
            where = where or "search"
        if len(words) > 1000:
            return None
        args = {"text": words, "enter": enter, "where": where}
        if app:
            # A named app: Enter unless he said not to (design note: "type the
            # thing, and press Enter"); auto_enter = he didn't say it himself.
            args["app"] = app
            if not enter and not no_enter:
                args["enter"], args["auto_enter"] = True, True
        if no_enter:
            args["enter"] = False
        return "type_text", args
    return None


CLOSE_WORDS = 0.75


def _checked(got: tuple[str, dict]) -> tuple[str, dict]:
    """Ask before typing (the hearings disagree): "Type "hello"?"."""
    return got[0], dict(got[1], check=True)


def _agree(got: tuple[str, dict], alt: str | None) -> tuple[str, dict] | None:
    """A second hearing should ask for the same typing (its words close to these, the same
    app). A misheard Enter is no Enter: both must say it. When it doesn't (2026-11-22
    12:19: "Type hello." / "Bye, fellow."), the box asks first instead of Claude."""
    if not alt or not alt.strip():
        return got
    other = _decide(alt)
    if other is None:
        return _checked(got)
    a, b = _key(got[1]["text"]), _key(other[1]["text"])
    if (a != b and difflib.SequenceMatcher(None, a, b).ratio() < CLOSE_WORDS) or \
            got[1].get("app", "") != other[1].get("app", ""):
        return _checked(got)
    args = dict(got[1], enter=bool(got[1]["enter"] and other[1]["enter"]))
    return got[0], args


def match(text: str, alt: str | None = None) -> tuple[str, dict] | None:
    """Fixed phrases, before Claude (whole requests only, rule 27). A second hearing that
    asks for other words (or nothing) makes it ask first (check). Only the second hearing
    asks to type: the same, asking first."""
    if not _on:
        return None
    got = _decide(text)
    if got is None:
        if alt and alt.strip():
            other = _decide(alt)
            if other is not None and not SECRET_WORDS.search(other[1]["text"]):
                return _checked(other)
        return None
    if alt and alt.strip() and _decide(alt) is None:
        try:
            from .extras import close_hearings
            if close_hearings(text, alt):
                return got            # one misheard word ("Tie Hunger Games"): the same
        except Exception:
            pass
    return _agree(got, alt)


def asks(text: str) -> tuple[str, dict] | None:
    """After Claude answered, asked back, searched or ignored the same words."""
    if not _on:
        return None
    return _decide(text)


MODEL_TOOLS = ("screen_task", "dictate", "answer", "ask", "web_search")
_TYPE_VERB = re.compile(r"\b(?:type|typing|typed|write|enter|input|fill|likho|likh)\b", re.I)
_GOAL_TYPE = re.compile(r"^\W*(?:type|enter|write|input|fill(?:\s+in)?|put)\b", re.I)
_QUOTED = re.compile(r"[\"“](?P<q>[^\"”]{1,300})[\"”]")
_QUOTED1 = re.compile(r"(?<![^\W_])['‘](?P<q>[^'’]{1,300}?)['’](?![^\W_])")
_GOAL_WORDS = re.compile(r"^\W*(?:type|enter|write|input|fill(?:\s+in)?|put)\s+(?P<q>.+?)"
                         r"\s+(?:into|in|on)\s+(?:the|this|a)\b", re.I)
_ENTER_ANY = re.compile(r"\b(?:press|hit|tap)\s+(?:the\s+)?enter\b|\band\s+(?:then\s+)?"
                        r"(?:search|enter|send it|submit)\b|\benter\s+(?:dabao|daba do)\b",
                        re.I)


def _span_in(text: str, words: str) -> str | None:
    """`words` as they stand in his own request (his case and spelling), or None."""
    toks = re.findall(r"[^\W_]+", words or "")
    if not toks:
        return None
    rx = re.compile(r"(?<![^\W_])" + r"[\W_]+".join(map(re.escape, toks)) + r"(?![^\W_])",
                    re.I)
    m = rx.search(text or "")
    return text[m.start():m.end()] if m else None


def from_model(text: str, tool: str, args: dict | None, second: str | None = None
               ) -> tuple[str, dict] | None:
    """brain.sanity_check: Claude sent "type X" to the screen agent (or Wispr Flow, an
    answer, a web search): his words go into the box here instead. The words always come
    from his request: the goal's quoted text must stand in his words ("open Prime Video
    and type Hunger Games" is a step of several). None when off or not a typing request."""
    if not _on or tool not in MODEL_TOOLS:
        return None
    got = _decide(text)
    if got is not None:
        return _agree(got, second) if second and _decide(second) is not None else got
    if tool not in ("screen_task", "dictate"):
        return None
    goal = " ".join(str((args or {}).get("goal") or "").split())
    if tool == "screen_task" and (not _GOAL_TYPE.match(goal) or (args or {}).get("message")):
        return None
    if not _TYPE_VERB.search(text or ""):
        return None
    m = _QUOTED.search(goal) or _QUOTED1.search(goal) or _GOAL_WORDS.match(goal)
    span = _span_in(text, m.group("q")) if m else None
    if not span:
        return None
    words = _words_of(span)
    if SECRET_WORDS.search(text):
        return "type_text", {"text": words, "enter": bool(_ENTER_ANY.search(text)),
                             "where": "", "secret": True}
    if not words or _NOT_WORDS.match(words) or _DICTATE.match(words) or \
            _OTHER_FLOW.match(words) or _TO_PERSON.search(text) or \
            _NAVIGATE.search(text) or _APP_DEST.search(" " + _clean(text)):
        return None
    where = "search" if re.search(r"\bsearch\s+(?:box|bar|field)\b", text, re.I) else ""
    return "type_text", {"text": words, "enter": bool(_ENTER_ANY.search(text)), "where": where}


# ---- the box --------------------------------------------------------------------------------

AI_HOSTS = ("chatgpt.com", "chat.openai.com", "claude.ai", "gemini.google.com",
            "perplexity.ai", "copilot.microsoft.com")
AI_EXES = {"chatgpt.exe", "claude.exe"}
# Media and search sites whose only free-text box near the top is their search box: an
# unnamed edit there (Prime Video's input reads as nothing) is that search box.
SEARCH_SITES = ("youtube.com", "netflix.com", "primevideo.com", "hotstar.com",
                "jiohotstar.com", "open.spotify.com", "google.com", "google.co.in",
                "bing.com", "duckduckgo.com", "search.brave.com", "imdb.com",
                "wikipedia.org")
TOP_SHARE = 0.3            # an unnamed box in the top 30% of the window
_ADDRESS = re.compile(r"^(?:address and search bar|address bar|search or enter (?:web )?"
                      r"address|search with \w+ or enter address|search or type (?:a )?"
                      r"(?:url|web address)$)$", re.I)
_PLACEHOLDER = re.compile(r"^(?:search\b.{0,40}|.{1,30}\bsearch|what do you want to "
                          r"(?:play|listen to|watch)\W?|titles, people, genres|"
                          r"ask (?:anything|me anything|chatgpt|gemini|perplexity|claude|"
                          r"copilot)\b.{0,20}|type (?:here )?to search.{0,10}|"
                          r"(?:movies|shows|tv shows|titles|songs|artists)(?:,\s*[\w ]+)*"
                          r",?\s+and more\W?)$", re.I)
_NOT_PLACEHOLDER = re.compile(r"search (?:results?|history|filters?|settings|engines?|"
                              r"tips|labs)|recent searches|trending|searched|searching|"
                              r"searches|clear|advanced search|no results", re.I)


def _host(url: str) -> str:
    from .agent import page_host
    return page_host(url) if url else ""


def _on_host(host: str, sites) -> bool:
    return any(host == s or host.endswith("." + s) for s in sites)


def editable(f: dict | None, exe: str = "") -> bool:
    """A text box (UI Automation) that takes typing: an Edit / ComboBox that isn't
    read-only; an editable document outside browsers (a browser page is a Document)."""
    from .agent import BROWSERS, EDIT_TYPES
    if not f:
        return False
    t = f.get("type")
    if t in EDIT_TYPES:
        return not (f.get("value_ok") and f.get("readonly") is True)
    if t == "DocumentControl" and exe not in BROWSERS:
        return bool(f.get("value_ok")) and f.get("readonly") is False
    return False


def is_address_bar(f: dict | None, exe: str) -> bool:
    from .agent import BROWSERS
    if not f or exe not in BROWSERS:
        return False
    return bool(re.search(r"omnibox", str(f.get("cls") or ""), re.I) or
                _ADDRESS.match(str(f.get("name") or "").strip()) or
                str(f.get("name") or "").strip() in whichbrowser.bars())


def _label(f: dict) -> str:
    return " ".join(str(f.get(k) or "") for k in ("name", "aid", "cls", "help"))


def _search_extra(f: dict) -> bool:
    """A search box by what Chromium and apps add: its kind ("search box") or its
    placeholder (help text), never a box whose labels say message / address / password."""
    from .agent import NOT_SEARCH, SEARCH_HINT
    if NOT_SEARCH.search(_label(f)):
        return False
    return "search" in str(f.get("ltype") or "").lower() or bool(
        SEARCH_HINT.search(str(f.get("help") or "")))


def _site_search(f: dict, url: str, win) -> bool:
    from .agent import NOT_SEARCH
    if not url or not _on_host(_host(url), SEARCH_SITES) or str(f.get("name") or "").strip():
        return False
    if NOT_SEARCH.search(_label(f)):
        return False
    r, w = f.get("rect"), win
    if not r or not w or w[3] <= w[1]:
        return False
    return r[1] < w[1] + TOP_SHARE * (w[3] - w[1])


def box_kind(f: dict | None, exe: str = "", url: str = "", page: str = "ok",
             win=None) -> str:
    """What typing into this box is (a design rule): "secret" / "public" (never), "address"
    (Brave's bar: not ours), "search" / "ai" (free), "chat" / "other" (his OK first), ""
    (not a text box)."""
    from . import agent
    exe = (exe or "").lower()
    if not editable(f, exe):
        return ""
    label = _label(f)
    if f.get("password") or agent.SECRET_FIELD.search(label):
        return "secret"
    if is_address_bar(f, exe):
        return "address"
    search = agent.is_search_box(f, f.get("hwnd")) or _search_extra(f)
    if page == "chat":
        if search:
            return "search"
        return "public" if agent.PUBLIC_CHAT_FIELD.search(label) else "chat"
    if search:
        return "search"
    if agent.PUBLIC_FIELD.search(label):
        return "public"
    if exe in AI_EXES or _on_host(_host(url), AI_HOSTS):
        return "ai"
    if _site_search(f, url, win):
        return "search"
    return "other"


@dataclass
class Box:
    hwnd: int
    how: str                   # "focus" | "uia" | "ocr"
    kind: str
    focus: dict | None = None  # the focused element it is (focus / ocr), for re-checks
    elem: dict | None = None   # the UIA element (uia), focused later
    point: tuple | None = None # the OCR click point
    name: str = ""


@dataclass
class Ctx:
    hwnd: int
    exe: str
    title: str
    url: str
    page: str
    why: str
    rect: tuple
    host: str = ""
    t0: float = field(default_factory=time.perf_counter)


def _rect_of(f: dict | None):
    r = (f or {}).get("rect")
    return tuple(r) if r and len(r) == 4 else None


def _center(r) -> tuple[int, int]:
    return (r[0] + r[2]) // 2, (r[1] + r[3]) // 2


def _inside(pt, r, pad: int = 2) -> bool:
    return bool(r) and r[0] - pad <= pt[0] <= r[2] + pad and r[1] - pad <= pt[1] <= r[3] + pad


def same_box(a: dict | None, b: dict | None, tol: int = 16) -> bool:
    """The same text box as before (type, top window, name / id, about the same place)."""
    if not a or not b:
        return False
    if a.get("type") != b.get("type") or a.get("hwnd") != b.get("hwnd"):
        return False
    if _key(a.get("name")) != _key(b.get("name")) or (a.get("aid") or "") != (b.get("aid") or ""):
        return False
    ra, rb = _rect_of(a), _rect_of(b)
    if ra and rb:
        ca, cb = _center(ra), _center(rb)
        return abs(ca[0] - cb[0]) <= tol and abs(ca[1] - cb[1]) <= tol
    return True


def _same_place(w, ctx: Ctx) -> bool:
    """The same window in front, and in a browser the same site: another tab is the same
    window, and Enter there may order or post (2026-12-22)."""
    return w.same_window(int(w.foreground() or 0), ctx.hwnd) and \
        (not ctx.host or _host(w.url(ctx.hwnd)) == ctx.host)


def _place(ctx: Ctx) -> str:
    try:
        from .labels import place_name
        return place_name(ctx.exe, ctx.host, ctx.title)
    except Exception:
        return "this window"


def _focus_in(w, ctx: Ctx, f: dict | None) -> bool:
    """The focused element belongs to the window in front."""
    if not f:
        return False
    h = int(f.get("hwnd") or 0)
    return bool(h) and (h == ctx.hwnd or w.same_window(ctx.hwnd, h) or
                        w.same_window(h, ctx.hwnd))


def _wait_focus(w, ctx: Ctx, want) -> dict | None:
    """Poll the focus for up to focus_wait_s until want(f) says yes; the last read."""
    end = time.monotonic() + float(_cfg.get("focus_wait_s", 0.6))
    w.sleep(float(_cfg.get("settle_s", 0.12)))
    f = w.focused()
    while not want(f) and time.monotonic() < end:
        w.sleep(0.05)
        f = w.focused()
    return f


def _visible(b: dict, win) -> bool:
    r = _rect_of(b)
    if not r or b.get("offscreen") or b.get("enabled") is False or b.get("focusable") is False:
        return False
    vis = (max(r[0], win[0]), max(r[1], win[1]), min(r[2], win[2]), min(r[3], win[3]))
    return vis[2] - vis[0] >= 6 and vis[3] - vis[1] >= 6


def native_candidates(boxes: list[dict], ctx: Ctx) -> list[tuple[str, dict]]:
    """(kind, element) for every box of a native window that could take his words:
    visible, enabled, editable, never a password / code / public box or an address bar.
    A combo box with its own edit inside counts once (the edit)."""
    out = []
    for b in boxes or []:
        b = dict(b, hwnd=ctx.hwnd)
        if not _visible(b, ctx.rect):
            continue
        kind = box_kind(b, ctx.exe, ctx.url, ctx.page, ctx.rect)
        if kind in ("search", "ai", "chat", "other"):
            out.append((kind, b))
    edits = [b for _, b in out if b.get("type") == "EditControl"]
    keep = []
    for kind, b in out:
        if b.get("type") == "ComboBoxControl" and any(
                _inside(_center(_rect_of(e)), _rect_of(b), 0) for e in edits):
            continue
        keep.append((kind, b))
    return keep


def placeholders(targets: list, ctx: Ctx) -> list:
    """OCR lines that read like a search box's placeholder text, inside the window."""
    out = []
    for t in targets or []:
        name = " ".join(str(getattr(t, "name", "") or "").split())
        if not name or len(name.split()) > 6:
            continue
        if _PLACEHOLDER.match(name) and not _NOT_PLACEHOLDER.search(name) and \
                _inside(t.center, ctx.rect, 0):
            out.append(t)
    return out


# ---- the run ------------------------------------------------------------------------------------

def _cancelled() -> bool:
    try:
        return bool(_hooks is not None and _hooks.cancelled())
    except Exception:
        return False


def _context(w) -> Ctx | str:
    from . import agent
    hwnd = int(w.foreground() or 0)
    if not hwnd or w.is_shell(hwnd):
        return NO_WINDOW
    exe = (w.exe(hwnd) or "").lower()
    title = w.title(hwnd) or ""
    url = w.url(hwnd) if exe in agent.BROWSERS else ""
    page, why = agent.classify(exe, title, url)
    if page == "blocked" and _secrets_ok() and agent.signin_secret_page(url):
        page, why = "signin", ""          # a sign-in's password / code step (Telegram)
    if page == "blocked" and _free():
        page, why = "ok", ""              # he typed it himself (design note)
    return Ctx(hwnd, exe, title, url, page, why, tuple(w.rect(hwnd)), _host(url))


def _refusal(kind: str, ctx: Ctx, f: dict | None = None) -> str | None:
    """Since 2026-11-22 only secret boxes are refused here: a public box is typed into
    without Enter, mail boxes are typed into (a draft is fine, rule 6). From his Telegram
    chat a password / sign-in code box is fine (never a money or change-password box)."""
    if kind == "secret":
        from . import agent
        if _free() or (_secrets_ok() and agent.secret_box_ok(f)):
            return None
        return Restricted(SECRET_BOX)
    return None


def _from_focus(w, ctx: Ctx, where: str):
    """(Box or None, refusal or None) from the focused element."""
    f = w.focused()
    if not _focus_in(w, ctx, f):
        return None, None
    kind = box_kind(f, ctx.exe, ctx.url, ctx.page, ctx.rect)
    if not kind:
        return None, None
    no = _refusal(kind, ctx, f)
    if no:
        return None, no
    if where == "search" and kind not in ("search", "ai"):
        return None, None                 # he means a search box: look for one
    return Box(ctx.hwnd, "focus", kind, focus=f, name=str(f.get("name") or "")), None


def _electron(w, ctx: Ctx) -> bool:
    """A Chromium / Electron app window (Claude, VS Code, Discord...): its UIA tree can
    be huge (a long chat took seconds, 2026-11-22 12:20) and it sends typed keys to its
    own input, so it is typed into blind instead of scanned."""
    try:
        return str(w.cls(ctx.hwnd) or "").startswith("Chrome_WidgetWin")
    except Exception:
        return False


def _find_native(w, ctx: Ctx, where: str):
    if where != "search" and ctx.exe not in KEY_APPS and _electron(w, ctx):
        return None, NO_BOX
    cands = native_candidates(w.native_boxes(ctx.hwnd), ctx)
    search = [(k, b) for k, b in cands if k in ("search", "ai")]
    if where == "search":
        cands = search
    if len(cands) == 1:
        kind, b = cands[0]
    elif len(search) == 1:
        kind, b = search[0]               # one clearly marked search box among them
    elif not cands:
        return None, NO_SEARCH if where == "search" else NO_BOX
    else:
        return None, MANY
    return Box(ctx.hwnd, "uia", kind, elem=b, name=str(b.get("name") or "")), None


def _find_on_page(w, ctx: Ctx, where: str, look: bool = False):
    """A browser page: one search-like placeholder (Windows OCR), one click on it, then
    the focus must be an editable box there. look: stop before the click, (None, None) when
    there is a box to click."""
    if not _cfg.get("ocr", True) or ctx.page in ("chat", "look", "signin", "settings"):
        return None, CLICK_FIRST
    from . import progress
    progress.say("Finding the box")
    try:
        found = placeholders(w.page_targets(ctx.hwnd), ctx)
    except Exception as e:
        log.info("typer: couldn't read the page (%s)", e)
        return None, NO_SEARCH if where == "search" else NO_BOX
    if len(found) > 1:
        named = [t for t in found if len(t.name.split()) > 1]
        found = named if len(named) == 1 else found
    if not found:
        return None, NO_SEARCH if where == "search" else NO_BOX
    if len(found) > 1:
        return None, MANY
    t = found[0]
    try:
        from .labels import judge
        v = judge(t, ctx.page, ctx.why, [])
        if v.tier != "ok":
            return None, CLICK_FIRST
    except Exception:
        log.debug("typer: couldn't judge the click", exc_info=True)
        return None, CLICK_FIRST
    if not w.same_window(int(w.foreground() or 0), ctx.hwnd) or \
            tuple(w.rect(ctx.hwnd)) != ctx.rect:
        return None, CHANGED
    if look:
        return None, None
    x, y = t.center
    w.click(x, y)

    def landed(f):
        return _focus_in(w, ctx, f) and editable(f, ctx.exe) and not is_address_bar(f, ctx.exe)
    f = _wait_focus(w, ctx, landed)
    if not landed(f):
        return None, NOT_A_BOX
    kind = box_kind(f, ctx.exe, ctx.url, ctx.page, ctx.rect)
    no = _refusal(kind, ctx, f)
    if no:
        return None, no
    if kind not in ("search", "ai"):
        if kind in ("other",) and _inside((x, y), _rect_of(f)):
            kind = "search"               # the box under the search placeholder we read
        else:
            return None, NOT_A_BOX
    return Box(ctx.hwnd, "ocr", kind, focus=f, point=(x, y),
               name=str(f.get("name") or t.name)), None


def _focus_native(w, ctx: Ctx, box: Box) -> dict | str:
    """UIA SetFocus on the box (no mouse), then the focus must be that box."""
    b = box.elem or {}
    if not w.set_focus(b):
        return CLICK_FIRST

    def there(f):
        return _focus_in(w, ctx, f) and editable(f, ctx.exe) and (
            same_box(f, b) or _inside(_center(_rect_of(f)), _rect_of(b))
            if _rect_of(f) and _rect_of(b) else same_box(f, b))
    f = _wait_focus(w, ctx, there)
    return f if there(f) else CLICK_FIRST


def _value_has(value, text: str) -> bool:
    return _key(text) in _key(str(value or ""))


def _type(w, ctx: Ctx, f: dict, kind: str, text: str, enter: bool) -> str:
    """Type into the box that has the focus now (it must still be `f`), then check."""
    from .agent import page_host
    if _cancelled():
        return ""
    if not w.same_window(int(w.foreground() or 0), ctx.hwnd):
        return CHANGED
    now = w.focused()
    if not same_box(now, f):
        return MOVED
    if kind == "secret":
        return _type_secret(w, ctx, f, text, enter)
    words = text.rstrip(" .,;:")
    if kind in ("search", "ai"):
        words = words.rstrip(" ?!.") or words
    try:
        if kind in ("search", "address") and _cfg.get("replace_search", True):
            w.select_all()
        w.type_text(words)
    except RuntimeError as e:
        log.info("typer: Windows refused the keys (%s)", e)
        return BLOCKED_KEYS
    shown = None
    if (now or {}).get("value_ok", True):
        end = time.monotonic() + float(_cfg.get("check_s", 0.4))
        while True:
            w.sleep(0.05)
            v = (w.focused() or {}).get("value")
            if v is None:
                break                            # the box doesn't say what it holds
            shown = _value_has(v, words)
            if shown or time.monotonic() >= end:
                break
    ms = round((time.perf_counter() - ctx.t0) * 1000)
    log.info("typer: %d characters into a %s box (%s, %s) in %d ms, enter=%s, checked=%s",
             len(words), kind, ctx.exe, page_host(ctx.url) if ctx.url else "-", ms, enter,
             shown)
    if shown is False:
        return (f"I typed \"{words}\", but the box doesn't show it"
                + (", so I didn't press Enter." if enter else ". Check the box."))
    if enter:
        if _cancelled():
            return f"Typed \"{words}\"."
        if not w.same_window(int(w.foreground() or 0), ctx.hwnd) or \
                not same_box(w.focused(), f):
            return f"Typed \"{words}\", but the cursor left the box, so I didn't press Enter."
        w.enter()
        return f"Typed \"{words}\" and pressed Enter."
    return f"Typed \"{words}\"."


def _type_secret(w, ctx: Ctx, f: dict, text: str, enter: bool) -> str:
    """His password / sign-in code from Telegram into its box: exactly as given (no
    trimming), never in a log, the box or the reply (jarvis.redact)."""
    from . import redact
    if redact.too_short(text) and not _free():
        # Too short to mask (join 2026-12-04): refused, never typed unmasked. (Typed without
        # limits it goes in: no log line or reply of this function shows it.)
        return Restricted(redact.TOO_SHORT_MSG)
    redact.hold(text, run_only=_free() and (len(text) < 4 or " " in text))
    try:
        w.type_text(text)
    except RuntimeError as e:
        log.info("typer: Windows refused the keys (%s)", e)
        return BLOCKED_KEYS
    log.info("typer: a password into a password box (%s), enter=%s", ctx.exe, enter)
    if enter:
        if _cancelled():
            return TYPED_SECRET
        if not w.same_window(int(w.foreground() or 0), ctx.hwnd) or \
                not same_box(w.focused(), f):
            return "Typed your password, but the cursor left the box, so I didn't press Enter."
        w.enter()
        return "Typed your password and pressed Enter."
    return TYPED_SECRET


def _question(ctx: Ctx, box: Box, text: str, enter: bool):
    place = _place(ctx)
    if box.kind == "secret":
        from .redact import DOTS
        text = DOTS
    if box.kind == "chat":
        if enter:
            return f"Send \"{text}\" in {place}?", "chat"
        return f"Type \"{text}\" in {place}'s message box?", "type"
    name = " ".join(box.name.split())[:30]
    what = f"the \"{name}\" box" if name else "the box"
    kind = {"signin": "signin", "settings": "settings"}.get(ctx.page, "type")
    return (f"Type \"{text}\" into {what} in {place}" + (" and press Enter" if enter else "")
            + "?"), kind


def _after_ok(ctx: Ctx, box: Box, text: str, enter: bool) -> str:
    """After "allowed, allowed": the same window and page, the same box, then type."""
    from .agent import CHANGED_MSG
    w = _w()
    w.prepare()
    if not w.same_window(int(w.foreground() or 0), ctx.hwnd):
        return CHANGED_MSG
    if ctx.host and _host(w.url(ctx.hwnd)) != ctx.host:
        return CHANGED_MSG
    ctx.t0 = time.perf_counter()
    if box.how == "uia":
        again = [b for k, b in native_candidates(w.native_boxes(ctx.hwnd), ctx)
                 if same_box(b, dict(box.elem or {}, hwnd=ctx.hwnd))]
        if len(again) != 1:
            return CHANGED_MSG
        f = _focus_native(w, ctx, Box(ctx.hwnd, "uia", box.kind, elem=again[0]))
        if isinstance(f, str):
            return f
        return _type(w, ctx, f, box.kind, text, enter)
    if not same_box(w.focused(), box.focus):
        return MOVED
    return _type(w, ctx, box.focus, box.kind, text, enter)


# Where Enter runs a program or a command: Start / search, PowerToys Run, VS Code (its
# terminal), terminals (refused already, agent.BLOCKED_EXES). Review 2026-11-22.
_LAUNCH_EXES = {"searchhost.exe", "searchapp.exe", "startmenuexperiencehost.exe",
                "searchui.exe", "powertoys.powerlauncher.exe", "code.exe", "cursor.exe"}


def _run_box(ctx: Ctx) -> bool:
    """Windows' Run box and the places above: Enter there starts a program or runs a
    command (a system change: never)."""
    run_box = ctx.exe == "explorer.exe" and ctx.title.strip().lower() == "run"
    return run_box or ctx.exe in _LAUNCH_EXES


def _send_confirm(ctx: Ctx, text: str, focus: dict | None):
    """Enter in a chat's message box sends: only after "allowed, allowed" (a design rule)."""
    from .tools import Confirm

    def resume():
        with _com():
            w = _w()
            w.prepare()
            if not _same_place(w, ctx):
                return CHANGED
            if focus is not None and not same_box(w.focused(), focus):
                return MOVED
            w.enter()
            log.info("typer: sent after his OK (%s)", ctx.exe)
            return f"Sent \"{text}\"."
    return Confirm(f"Typed it. Send \"{text}\" in {_place(ctx)}?", resume, kind="chat")


def _go(w, ctx: Ctx, box: Box, text: str, enter: bool, auto_enter: bool):
    """Type into the box found, by its kind (rule 6 as the owner set it on 2026-11-22)."""
    if ctx.page in ("signin", "settings") and box.kind not in ("search", "ai", "address"):
        from .tools import Confirm
        question, kind = _question(ctx, box, text, enter)
        log.info("typer: a %s box (%s) on a %s page needs his OK", box.kind, box.how,
                 ctx.page)

        def resume():
            with _com():
                return _after_ok(ctx, box, text, enter)
        return Confirm(question, resume, kind=kind)
    if box.how == "uia":
        f = _focus_native(w, ctx, box)
        if isinstance(f, str):
            return f
        box.focus = f
    if auto_enter and (box.focus or {}).get("type") == "DocumentControl":
        enter = False                     # a document editor's page: Enter is a new line
    said_enter = enter and not auto_enter and _free()    # his own typed "press enter"
    if box.kind == "public" and not said_enter:
        out = _type(w, ctx, box.focus, box.kind, text, False)
        return out + NO_POST if enter and str(out).startswith("Typed") else out
    if box.kind == "chat":
        out = _type(w, ctx, box.focus, box.kind, text, False)
        if not enter or not str(out).startswith("Typed"):
            return out
        return _send_confirm(ctx, text, box.focus)
    if enter and _run_box(ctx) and not said_enter:
        return _type(w, ctx, box.focus, box.kind, text, False) + NO_RUN
    return _type(w, ctx, box.focus, box.kind, text, enter)


def _blind_refusal(w, ctx: Ctx) -> str | None:
    """Why the keys may not go to the window as they are, or None."""
    if not _cfg.get("blind", True):
        return CLICK_FIRST
    if ctx.exe in KEY_APPS:
        return PLAYER
    if ctx.page in ("signin", "settings"):
        return CLICK_FIRST
    if ctx.exe not in _NOT_GAMES:
        try:
            if w.gaming():
                return GAME
        except Exception:
            pass
    return None


def _type_blind(w, ctx: Ctx, text: str, enter: bool, said_enter: bool = False,
                secret: bool = False):
    """No box seen: the keys go to the window in front as they are (design note:
    "whichever active window is there ... it should type there"). Unchecked: the box
    can't be read."""
    if _cancelled():
        return ""
    if not w.same_window(int(w.foreground() or 0), ctx.hwnd):
        return CHANGED
    words = text if secret else text.rstrip(" .,;:")
    try:
        w.type_text(words)
    except RuntimeError as e:
        log.info("typer: Windows refused the keys (%s)", e)
        return BLOCKED_KEYS
    place = _place(ctx)
    log.info("typer: %d characters typed blind into %s in %d ms, enter=%s", len(words),
             ctx.exe, round((time.perf_counter() - ctx.t0) * 1000), enter)
    if secret:
        from .redact import DOTS
        words = DOTS                      # never in the reply or a question
    if not enter:
        return f"Typed \"{words}\" in {place}."
    if ctx.page == "chat":
        return _send_confirm(ctx, words, None)
    if _run_box(ctx) and not said_enter:
        return f"Typed \"{words}\"." + NO_RUN
    if _cancelled():
        return f"Typed \"{words}\" in {place}."
    if not w.same_window(int(w.foreground() or 0), ctx.hwnd):
        return f"Typed \"{words}\", but the window changed, so I didn't press Enter."
    w.enter()
    return f"Typed \"{words}\" in {place} and pressed Enter."


def press_enter(times: int = 1):
    """ "press Enter" on its own (design note: "if I am asking it to press Enter,
    it's not doing that even on Telegram"). The same rules as Enter after typing: a chat
    box (or a chat page) sends, so it asks first (Telegram's full access OKs it); a public
    box never; the Run box / launchers never; blocked pages never; sign-in and settings
    pages ask; anywhere else it presses."""
    times = max(1, min(int(times or 1), 10))
    with _com():
        w = _w()
        w.prepare()
        ctx = _context(w)
        if isinstance(ctx, str):
            return "There's no window in front to press Enter in."
        if ctx.page == "blocked":
            return Restricted(ctx.why or "I never press Enter there.")
        if _run_box(ctx) and not _free():
            return NO_RUN.strip()
        f = w.focused()
        kind = box_kind(f, ctx.exe, ctx.url, ctx.page, ctx.rect) if _focus_in(
            w, ctx, f) else ""
        if kind == "public" and not _free():
            return PUBLIC_MSG
        place = _place(ctx)

        def now():
            if not _same_place(w, ctx):
                return "The window changed, so I didn't press Enter."
            for i in range(times):
                if i:
                    w.sleep(0.05)
                w.enter()
            log.info("typer: pressed Enter x%d (%s, %s box)", times, ctx.exe, kind or "no")
            return "Pressed Enter" + (f" {times} times." if times > 1 else ".")

        ask = None
        if kind == "chat" or ctx.page == "chat":
            ask = (f"Press Enter in {place}? It sends the message.", "chat")
        elif ctx.page in ("signin", "settings"):
            ask = (f"Press Enter on this {ctx.page} page in {place}?", ctx.page)
        if ask is None:
            return now()
        from .tools import Confirm

        def resume():
            with _com():
                w.prepare()
                return now()
        return Confirm(ask[0], resume, kind=ask[1])


def _address_bar(w, ctx: Ctx, text: str, enter: bool):
    """A browser he named with no box on the page: its address bar (Ctrl+L), where Enter
    searches with his default engine."""
    if not w.same_window(int(w.foreground() or 0), ctx.hwnd):
        return CHANGED
    w.focus_address(ctx.hwnd)

    def there(f):
        return _focus_in(w, ctx, f) and is_address_bar(f, ctx.exe)
    f = _wait_focus(w, ctx, there)
    if not there(f):
        return NO_BOX
    return _type(w, ctx, f, "address", text, enter)


def _bring(w, app: str):
    """A named app's window in front: its hwnd, or what went wrong."""
    _, key, shown = TYPE_APPS[app]
    try:
        hwnd = int(w.find_app(key) or 0)
    except Exception:
        log.debug("typer: finding %s failed", app, exc_info=True)
        hwnd = 0
    if not hwnd:
        return NOT_OPEN.format(app=shown[:1].upper() + shown[1:])
    if not w.same_window(int(w.foreground() or 0), hwnd):
        if not w.bring_up(hwnd):
            return NOT_FRONT.format(app=shown)
        w.sleep(float(_cfg.get("front_settle_s", 0.25)))
    return hwnd


def _answer_word(text: str) -> str:
    t = re.sub(r"[^\w' ]+", " ", str(text or "").lower())
    t = re.sub(r"^(?:(?:hey|ok|okay)\s+)?jarvis\b", "", " ".join(t.split())).strip()
    return t


def _nowhere(where: str, app: str) -> str | None:
    """Looked for before asking (2026-12-25: he said yes and it then failed for lack of a
    box): why there is nowhere to type, or None. Reads only: nothing is brought to the
    front, clicked, focused or typed, so an app behind other windows is only checked to be
    open."""
    from .agent import BROWSERS
    with _com():
        w = _w()
        w.prepare()
        if app:
            _, key, shown = TYPE_APPS[app]
            hwnd = int(w.find_app(key) or 0)
            if not hwnd:
                return NOT_OPEN.format(app=shown[:1].upper() + shown[1:])
            if not w.same_window(int(w.foreground() or 0), hwnd):
                return None
        ctx = _context(w)
        if isinstance(ctx, str):
            return ctx
        if ctx.page == "blocked":
            return Restricted(ctx.why or SECRET_BOX)
        box, no = _from_focus(w, ctx, where)
        if box or no:
            return no
        if ctx.exe in BROWSERS:
            if app in BROWSER_APPS and where != "search":
                return None                             # its address bar
            return _find_on_page(w, ctx, where, look=True)[1]
        box, no = _find_native(w, ctx, where)
        if no in (NO_BOX, MANY) and where != "search":
            return _blind_refusal(w, ctx)               # typed blind, when that is allowed
        return no


def _ask_first(text: str, enter: bool, where: str, app: str, auto_enter: bool):
    """The hearings disagreed: "Type "hello"?" in the box; yes types, no doesn't, other
    words run as a new command (on_answer None)."""
    from .tools import Question
    shown = f" in {TYPE_APPS[app][2]}" if app else ""
    q = f"Type \"{text}\"{shown}" + (" and press Enter" if enter else "") + "?"

    def on_answer(answer: str):
        a = _answer_word(answer)
        if _YES_RX.match(a):
            return run(text, enter, where, app, False, auto_enter)
        if _NO_RX.match(a):
            return NOT_TYPED
        return None
    log.info("typer: the hearings disagree, asking first")
    return Question(q, on_answer)


def run(text: str, enter: bool = False, where: str = "", app: str = "",
        check: bool = False, auto_enter: bool = False, secret_hint: bool = False,
        exact: bool = False):
    """The plan's work: the app in front (if named), find the box, check the tier, type.
    secret_hint: the request named a password / code box ("type X in the password box").
    exact: the text is the password itself (free_secret), only as he typed it himself."""
    if not _on:
        return OFF
    if _tools is not None and getattr(_tools, "screen_allowed", True) is False:
        return AT_PC
    text = " ".join(str(text or "").split())
    if not text:
        return "What should I type?"
    secret = False
    if exact and _free():
        from . import redact
        redact.hold(text, run_only=len(text) < 4 or " " in text)
        secret, check = True, False
    elif (SECRET_WORDS.search(text) or secret_hint) and not _free():
        # From his Telegram chat: "type my password X" types X into a password box only,
        # exactly as he typed it there (tools.heard). By voice: never.
        value = secret_value(text) if _secrets_ok() else None
        if value is None:
            return Restricted(SECRET_WORDS_MSG)
        value = raw_secret(getattr(_tools, "heard", None), value)
        from . import redact
        if redact.too_short(value):
            # Too short to mask (join 2026-12-04): refused, never typed unmasked.
            return Restricted(redact.TOO_SHORT_MSG)
        redact.hold(text, value)
        text, secret, check = value, True, False
    if len(text) > int(_cfg.get("max_chars", 300)):
        return TOO_LONG
    app = app if app in TYPE_APPS else ""
    if check:
        no = _nowhere(where, app)
        return no if no else _ask_first(text, enter, where, app, auto_enter)
    with _com():
        w = _w()
        w.prepare()
        target = 0
        if app:
            got = _bring(w, app)
            if isinstance(got, str):
                return got
            target = got
        ctx = _context(w)
        if isinstance(ctx, str):
            return ctx
        if target and not (w.same_window(ctx.hwnd, target) or
                           w.same_window(target, ctx.hwnd)):
            return CHANGED
        if ctx.page == "blocked":
            return Restricted(ctx.why or SECRET_BOX)
        box, no = _from_focus(w, ctx, where)
        if no:
            return no
        from .agent import BROWSERS
        if secret and _free():
            # Into the box he put the cursor in, whatever it is; with none (or only the
            # address bar) the screen agent finds it, and never sees the password.
            if box is not None and box.kind != "address":
                box.kind = "secret"
            elif ctx.exe in BROWSERS:
                return _find_for_secret()
            else:
                box = None
        elif secret and (box is None or box.kind != "secret"):
            return NOT_PW_BOX             # a password only into its own box, never blind
        if box is None:
            if ctx.exe in BROWSERS:
                box, no = _find_on_page(w, ctx, where)
                if box is None:
                    if app in BROWSER_APPS and where != "search" and not isinstance(
                            no, Restricted):
                        return _address_bar(w, ctx, text, enter)
                    return no
            else:
                box, no = _find_native(w, ctx, where)
                if box is None:
                    if no in (NO_BOX, MANY) and where != "search":
                        why = _blind_refusal(w, ctx)
                        return why if why else _type_blind(
                            w, ctx, text, enter, enter and not auto_enter and _free(), secret)
                    return no
                if secret:
                    box.kind = "secret"
        return _go(w, ctx, box, text, enter, auto_enter)


def _find_for_secret():
    """No box has the cursor on the page: the screen agent looks for it with his words, where
    SECRET1 stands for the password (tools._run_screen)."""
    if not _tools._screen_ready():
        return CLICK_FIRST
    log.info("typer: no box has the cursor; the screen agent looks for it")
    return _tools._run_screen(_tools.typed.words, None)


# Punctuation said as words when he dictates ("Type, yes sir, question mark", 2026-11-23
# 21:02, typed the words "question mark"; found in the 2026-11-24 log sweep).
# Ending marks only at the very end; a comma / colon also inside. Never right after a word
# that needs a noun ("what is a question mark", "the period of time" stay words).
_END_MARKS = [(r"question mark", "?"), (r"exclamation (?:mark|point)", "!"),
              (r"full stop", "."), (r"period", ".")]
_MID_MARKS = [(r"comma", ","), (r"semi ?colon", ";"), (r"colon", ":")]
_NEEDS_NOUN = r"(?:a|an|the|this|that|is|of|my|your|word|called|say|says|said)"


def spoken_punctuation(text: str) -> str:
    """ "yes sir, question mark" -> "yes sir?"; "hi comma how are you" -> "hi, how are
    you"; "will do today full stop" -> "will do today."."""
    out = text.strip()
    for words, mark in _END_MARKS + _MID_MARKS:
        end_only = (words, mark) in _END_MARKS
        tail = r"[\s.,!?]*$" if end_only else r"(?=[\s,]*(?:\w|$))"
        # \w{1,40}, not \w+: one long unbroken token took seconds to scan (hunt
        # 2026-12-03, 6,000 characters 4 s); words that long don't occur, so the
        # result is the same.
        rx = re.compile(rf"(?P<before>\w{{1,40}})[\s,]+(?P<said>{words})\b{tail}", re.I)

        def put(m, mark=mark, end_only=end_only):
            if re.fullmatch(_NEEDS_NOUN, m.group("before"), re.I):
                return m.group(0)                       # "what is a question mark": words
            return m.group("before") + mark
        out = rx.sub(put, out)
    return out.strip()


def plan(name: str, args: dict | None):
    from . import tools
    if name not in ACTIONS:
        return None
    args = dict(args or {})
    text = " ".join(str(args.get("text") or "").split())
    if text and not args.get("secret") and not _secrets_ok():
        text = spoken_punctuation(text)                 # never in a password
    if not text:
        raise tools.ToolError("What should I type?")
    enter = bool(args.get("enter"))
    where = str(args.get("where") or "")
    if where not in ("", "search", "box", "public"):
        where = ""
    app = str(args.get("app") or "")
    app = app if app in TYPE_APPS else ""
    check = bool(args.get("check"))
    auto_enter = bool(args.get("auto_enter"))
    secret_hint = bool(args.get("secret"))
    exact = bool(args.get("exact"))

    def work():
        try:
            return run(text, enter, where, app, check, auto_enter, secret_hint=secret_hint,
                       exact=exact)
        except Exception:
            log.exception("typer: typing %d characters failed", len(text))
            return "I couldn't type that."
    label = f"Type  ·  {text}"
    if _secrets_ok() or secret_hint:
        # His Telegram chat may type a password (or the words name a password box): the
        # box never shows the words (design note; whether the box is a password box
        # isn't known yet).
        from .redact import DOTS
        label = f"Type  ·  {DOTS}"
    if app:
        label += f"  ·  in {TYPE_APPS[app][2]}"
    if enter and not check:
        label += "  ·  Enter"
    return tools.Plan(label, work)


# ---- the Windows side -----------------------------------------------------------------------

_PROPS = {"type": 30003, "name": 30005, "rect": 30001, "offscreen": 30022, "enabled": 30010,
          "aid": 30011, "cls": 30012, "password": 30019, "readonly": 30046,
          "value_ok": 30043, "focusable": 30009}
_BOX_TYPES = {50004: "EditControl", 50003: "ComboBoxControl", 50030: "DocumentControl"}


def documents(c) -> list[tuple[str, str]]:
    """(automation id, address or "") of every document (page, frame) around an element,
    innermost first. [] when the walk up fails."""
    out = []
    try:
        for _ in range(400):
            if c is None:
                return out
            if c.ControlTypeName == "DocumentControl":
                out.append((c.AutomationId or "", str(c.GetPropertyValue(30045) or "")))
            c = c.GetParentControl()
    except Exception:
        log.debug("typer: couldn't read the page around the box", exc_info=True)
    return []


class World:
    """The real side: jarvis.agent.Desktop (window, exe, title, address, rect, clicks,
    keys, SendInput text), UI Automation for the focus and a window's boxes, and Windows
    OCR through jarvis.labels' helper. Tests use a fake with the same methods."""

    def __init__(self):
        from .agent import Desktop
        self.d = Desktop()
        self._ldesk = None

    def prepare(self) -> None:
        from . import eyes
        eyes._per_monitor_dpi()           # physical pixels on this thread (clicks, rects)

    def foreground(self) -> int:
        return self.d.foreground()

    def is_shell(self, hwnd: int) -> bool:
        return self.d.is_shell(hwnd)

    def same_window(self, fg: int, hwnd: int) -> bool:
        return self.d.same_window(fg, hwnd)

    def exe(self, hwnd: int) -> str:
        return self.d.exe(hwnd)

    def title(self, hwnd: int) -> str:
        return self.d.title(hwnd)

    def url(self, hwnd: int) -> str:
        return self.d.url(hwnd)

    def rect(self, hwnd: int):
        return tuple(self.d.rect(hwnd))

    def cls(self, hwnd: int) -> str:
        import ctypes
        buf = ctypes.create_unicode_buffer(128)
        ctypes.windll.user32.GetClassNameW(int(hwnd), buf, 128)
        return buf.value

    def find_app(self, name: str) -> int:
        """The app's top window (control.find_window: Windows' window list, a web app's
        Brave tab is shown first)."""
        from .control import find_window
        return int(find_window(name) or 0)

    def bring_up(self, hwnd: int) -> bool:
        from .winfocus import bring_up
        return bring_up(hwnd)

    def focus_address(self, hwnd: int) -> None:
        self.d.press(["ctrl"], "l")

    def gaming(self) -> bool:
        try:
            from . import games
            return games.is_playing()
        except Exception:
            return False

    def focused(self) -> dict | None:
        """agent.focused_info plus what tells a box apart: its kind ("search box"), its
        placeholder (help text), read-only, and its value (only to check the typing;
        never logged, never read from a password box)."""
        try:
            import uiautomation as auto
            c = auto.GetFocusedControl()
            if c is None:
                return None
            top = c.GetTopLevelControl()

            def prop(pid):
                try:
                    return c.GetPropertyValue(pid)
                except Exception:
                    return None
            try:
                r = c.BoundingRectangle
                rect = (int(r.left), int(r.top), int(r.right), int(r.bottom))
            except Exception:
                rect = None
            password = bool(prop(30019))
            value_ok = bool(prop(30043))
            value = prop(30045) if value_ok and not password else None
            ro = prop(30046)
            return {"type": c.ControlTypeName, "name": c.Name or "",
                    "aid": c.AutomationId or "", "cls": c.ClassName or "",
                    "password": password, "hwnd": int(top.NativeWindowHandle or 0) if top else 0,
                    "rect": rect, "ltype": str(prop(30004) or ""), "help": str(prop(30013) or ""),
                    "value_ok": value_ok, "readonly": ro if isinstance(ro, bool) else None,
                    "value": value if isinstance(value, str) else None,
                    "docs": documents(c) if password else []}
        except Exception:
            log.debug("typer: couldn't read the focused element", exc_info=True)
            return None

    def native_boxes(self, hwnd: int, limit: int = 300) -> list[dict]:
        """The window's Edit / ComboBox / Document controls, one cached UIA call. Each
        keeps its element ("ref", this thread only) for set_focus."""
        from uiautomation import uiautomation as uia_core
        ua = uia_core._AutomationClient.instance().IUIAutomation
        root = ua.ElementFromHandle(hwnd)
        cache = ua.CreateCacheRequest()
        for pid in _PROPS.values():
            cache.AddProperty(pid)
        cond = None
        for v in _BOX_TYPES:
            c = ua.CreatePropertyCondition(30003, v)
            cond = c if cond is None else ua.CreateOrCondition(cond, c)
        arr = root.FindAllBuildCache(4, cond, cache)             # TreeScope_Descendants
        out = []
        for i in range(min(arr.Length if arr else 0, limit)):
            try:
                e = arr.GetElement(i)
                r = e.CachedBoundingRectangle

                def cached(pid, e=e):
                    try:
                        return e.GetCachedPropertyValue(pid)
                    except Exception:
                        return None
                ro = cached(30046)
                foc = cached(30009)
                out.append({"type": _BOX_TYPES.get(e.CachedControlType, ""),
                            "name": e.CachedName or "", "aid": e.CachedAutomationId or "",
                            "cls": e.CachedClassName or "",
                            "rect": (int(r.left), int(r.top), int(r.right), int(r.bottom)),
                            "offscreen": bool(e.CachedIsOffscreen),
                            "enabled": bool(e.CachedIsEnabled),
                            "password": bool(e.CachedIsPassword),
                            "readonly": ro if isinstance(ro, bool) else None,
                            "value_ok": bool(cached(30043)),
                            "focusable": foc if isinstance(foc, bool) else None, "ref": e})
            except Exception:
                continue                                         # gone mid-scan
        return out

    def set_focus(self, box: dict) -> bool:
        ref = (box or {}).get("ref")
        if ref is None:
            return False
        try:
            ref.SetFocus()
            return True
        except Exception:
            log.debug("typer: SetFocus failed", exc_info=True)
            return False

    def _labels_desk(self):
        from . import labels
        inst = getattr(labels, "_inst", None)
        if inst is not None:
            d = inst.desk                     # one OCR helper for both (labels keeps it)
            if isinstance(d, labels.Desktop):
                return d
        if self._ldesk is None:
            self._ldesk = labels.Desktop()
        return self._ldesk

    def page_targets(self, hwnd: int) -> list:
        """OCR lines of the browser page (jarvis.labels), as labels.Target."""
        from . import labels
        desk = self._labels_desk()
        rect = self.rect(hwnd)
        try:
            _, content = desk.uia_elements(hwnd, 400)
        except Exception:
            content = None
        region = labels._inter(content, rect) if content else rect
        if region[2] - region[0] < 40 or region[3] - region[1] < 20:
            return []
        gray = desk.gray(region)
        return labels.ocr_targets(desk.ocr(gray), region, 1.0, gray)

    def click(self, x: int, y: int) -> None:
        try:
            old = self.d.cursor()
        except Exception:
            old = None
        try:
            self.d.click(x, y, 1)
        finally:
            if old is not None:
                try:
                    self.d.set_cursor(*old)
                except Exception:
                    pass

    def select_all(self) -> None:
        self.d.press(["ctrl"], "a")

    def type_text(self, text: str) -> None:
        self.d.type_text(text)

    def enter(self) -> None:
        self.d.press([], "enter")

    def sleep(self, s: float) -> None:
        time.sleep(s)

    def close(self) -> None:
        d, self._ldesk = self._ldesk, None
        if d is not None:
            try:
                d.ocr_helper.close()
            except Exception:
                pass


# ---- module contract -------------------------------------------------------------------------

_cfg: dict = dict(DEFAULTS)
_on = False
_world = None
_tools = None
_hooks = None


def _w():
    global _world
    if _world is None:
        _world = World()
    return _world


def _com():
    """UI Automation needs COM on the thread a plan runs on (the real side only)."""
    if isinstance(_world, World) or _world is None:
        try:
            import uiautomation as auto
            return auto.UIAutomationInitializerInThread()
        except Exception:
            return contextlib.nullcontext()
    return contextlib.nullcontext()


def enable(cfg: dict | None = None, hooks=None, tools=None, world=None) -> None:
    """On (app._startup through jarvis.extras). tools: the app's Tools (screen_allowed:
    False from his phone and after an unsure wake). world: tests' fake."""
    global _cfg, _on, _world, _tools, _hooks
    _cfg = dict(DEFAULTS, **(cfg or {}))
    _on = bool(_cfg.get("enabled", True))
    if world is not None:
        _world = world
    _tools = tools
    _hooks = hooks


def disable() -> None:
    global _cfg, _on, _world, _tools, _hooks
    w = _world
    _cfg, _on, _world, _tools, _hooks = dict(DEFAULTS), False, None, None, None
    if isinstance(w, World):
        w.close()


def enabled() -> bool:
    return _on


def start(hooks=None) -> None:
    global _hooks
    if hooks is not None:
        _hooks = hooks


def stop() -> None:
    """Jarvis is shutting down (a design rule): our own OCR helper (if any) closes."""
    w = _world
    if isinstance(w, World):
        w.close()


COMMANDS = [
    {"bucket": "apps", "action": "type_text",
     "say": ["type Hunger Games Catching Fire", "type lofi beats and search",
             "search for Interstellar here", "write hello in the search box",
             "Hunger Games type karo", "type hello in Notepad",
             "type lofi beats in Brave", "type hi in WhatsApp without pressing enter"],
     "does": "Types your words where the cursor is in the window in front (or its one "
             "clear box). Name an app and it comes to the front first and Enter is "
             "pressed.",
     "notes": ["any box: right away", "Enter only when you say 'and search' or 'press "
               "enter', or when you name the app",
               "sending in a chat needs 'allowed, allowed'", "never a password box",
               "asks first when it isn't sure it heard the words",
               "free and local", "Hindi works"]},
]
