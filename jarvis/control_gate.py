"""Control mode: the one gate every step passes right before it acts.

It answers one question: is this step PROVEN harmless here? Moving, opening, reading, switching a tab, choosing
a sort, typing in an ordinary box, playing: those go. Everything else waits for his "allowed", whatever kind of
control it is drawn as. What the lists of control_kinds find ("Delete" deletes) is evidence and comes first; that
they find nothing is no proof. For a button "nobody knows it" was always a reason to wait; here the same holds
for a list row, a tick box, a radio button, a slider, a drop-down's entry, a link that is a command, an Enter
that presses something nobody can read, and an address that does something by being opened.

His order is enough for what is ordinary (`ordered`). What reaches somebody else, hands in, gives access, pays or
deletes needs "allowed" as well, also when he named it ("connect with Rohan") or pointed at it ("click that").

Two questions, and both need a yes: did he order it, and is it this one (his words, `_orders`, `_fits`); and what
can it lead to (`understood`: every word of the label is known, and says that it shows, plays, folds or chooses).
His words never answer the second one, and a label with a word that nobody here knows (another language, a price, a
person) is not understood: a needless question costs less than a wrong payment.

Pure: no Windows, no model. Every function gives a control_kinds.Risk, or None: it goes at once."""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from urllib.parse import unquote, urlsplit

from . import agent, control_fetch as fetch, control_kinds as kinds, control_meant as meant
from .control_kinds import Risk, clean

# How each tool of the hands is weighed. One that isn't here waits (control_hands._do).
WEIGHED = {
    "click": "control, option", "fill": "control, option, text", "slide": "control",
    "press_keys": "control_keys.judge, enter", "type_text": "text, enter", "rewrite": "text, undone in one step",
    "scroll": "moves", "next_page": "moves", "go_to_time": "moves a player", "cells": "cells, with an undo",
    "rename_file": "a name, with an undo"}

# ---- every tool and feature that control mode can start ----------------------------------------------------

HARMLESS, UNDOABLE, RISKY, PER_STEP = "harmless", "undoable", "risky", "per step"


@dataclass(frozen=True)
class Use:
    """The feature would act by today's rules, which are looser; this tool of control mode does the same and is
    weighed step by step."""
    tool: str


def _all(effect, names: str) -> dict:
    return dict.fromkeys(names.split(), effect)


# name -> its effect, or (the argument that says what it does, {value: effect}); "" is a call without it.
# HARMLESS: shows, opens, plays, reads. UNDOABLE: only here, and taken back by the opposite order.
# RISKY: `tool` asks. PER_STEP: it judges each step and asks itself; the comment says where.
# A tool, a feature or a value that isn't here is asked about: a new way to act is never free because nobody
# thought of it. tests/test_control_tools.py walks over the real lists.
TOOLS: dict = {
    # control mode's own
    **_all(PER_STEP, " ".join(WEIGHED)),                             # control_hands: control, option, enter ...
    **_all(HARMLESS, "ask say look_again not_for_me wait_for_rest stop_running join_running jot look elements find list_open "
                     "switch reopen search find_files mark leave_control_mode watch"),
    **_all(UNDOABLE, "undo arrange media play volume timer note"),
    "open": PER_STEP,                                                # control_world: programs, `address`
    "close": PER_STEP,                                               # control_world._must_ask with control_loss
    **_all(PER_STEP, "delete_files empty_recycle_bin pc_power"),     # control_risky: each one asks
    "fill_saved_password": PER_STEP,                                 # jarvis.passwords: only on the saved site
    # today's tools
    **_all(HARMLESS, "answer ignore open_app whatsapp_open next_episode web_search youtube_search youtube_play "
                     "youtube_open netflix_open spotify_play spotify_resume video pick_video pick_song "
                     "playlist_song credit"),
    **_all(UNDOABLE, "remember forget_rule audio_output wifi_connect theme dictate set_default add_task "
                     "start_second_brain stop_second_brain second_brain_ask email_draft ai_ask"),
    "open_place": PER_STEP,                                          # tools: a program or a script is refused
    "screen_task": PER_STEP,                                         # agent._gated -> `screen`
    "second_brain_do": PER_STEP,                                     # tools: asks
    "feature": PER_STEP,                                             # control_talk.Old: the feature's own line here
    "jarvis_shutdown": PER_STEP,                                     # control_talk.Old refuses it
    "keys": Use("press_keys"),
    "app_control": ("action", {
        **_all(HARMLESS, "audio_track back captions exit_full_screen faster forward full_screen last_tab mute next "
                         "next_episode next_tab page_back page_forward previous previous_tab repeat restart "
                         "scroll_down scroll_up shuffle skip_intro slower speed subtitles tab_1 tab_2 tab_3 tab_4 "
                         "tab_5 tab_6 tab_7 tab_8 theatre volume_down volume_up zoom_in zoom_out zoom_reset "
                         "reopen_closed_tab"),
        "like": UNDOABLE, "reload": Use("press_keys"), "other": Use("press_keys")}),    # control_keys weighs both
    "window": UNDOABLE,
    "window_ctl": ("op", {**_all(UNDOABLE, "focus minimize maximize restore move"), "close": Use("close")}),
    "browser": ("op", {**_all(HARMLESS, "switch full_screen new_tab back forward"), "close": Use("close"),
                       "navigate": RISKY, "reload": RISKY}),
    "second_brain_control": ("action", _all(UNDOABLE, "pause resume search clear bring_back show_me open_note "
                                                      "note review tour presenter")),
    "relay_control": ("action", _all(UNDOABLE, "pause resume stop start status")),
    "appletv": ("op", _all(HARMLESS, "open play pause play_pause play_title open_title search full_screen "
                                     "exit_full_screen forward back next previous")),
    # fixed phrases with a page or a list of their own
    **_all(HARMLESS, "spend guardian agents stocks local_progress"), "api_resume": UNDOABLE,
    # the feature modules
    **_all(HARMLESS, "commands_page brief clock what_can_i_say summarize ask_page join_meeting song_id continue_watching "
                     "chats download_watch what_is_this memory_about recall find_file screenshot streaming fast_media new_tab tab_switch scroll "
                     "promises calendar_event"),
    **_all(UNDOABLE, "hearing brightness headphones lock_pc monitor_input primary_monitor phone_scene clipboard_back ends_off "
                     "move_windows dialog_folder show_claude rewrite_selected snippet applications page_watch price_alert"),
    "move_file": UNDOABLE,                                           # filing: never overwrites
    "call_mute": ("to", {"off": UNDOABLE, "on": RISKY}),             # jarvis.callmute: on lets others hear and see him
    "half_windows": UNDOABLE,                                        # jarvis.stage: "undo" puts them back
    "save_pdf": HARMLESS,                                            # jarvis.office: a new file, never over another
    "check_file": HARMLESS,                                          # jarvis.filecheck: reads, writes its own report
    "stream_profile": ("op", _all(UNDOABLE, "set clear change show") | {"": HARMLESS}),
    "close_thing": Use("close"),                                     # Ctrl+W asks nobody what is typed in there
    "like": UNDOABLE,
    "handy": PER_STEP,                                               # handy: asks before it sends
    "password": RISKY,
    "press_key": Use("press_keys"), "type_text ": Use("type_text"),  # the feature of the same name (`feature`)
    "labels": ("op", {"show": HARMLESS, "hide": HARMLESS, "click": Use("click")}),
    "later": ("do", {"add": UNDOABLE, "remove": UNDOABLE, "list": HARMLESS, "play": HARMLESS, "": HARMLESS,
                     "clear": RISKY}),                               # the whole list, and no way back
    "routine": ("op", {**_all(HARMLESS, "list show create scheduled skip"), **_all(UNDOABLE, "add_step remove_step leaving study "
                       "study_stop goodnight schedule unschedule"), "run": PER_STEP, "delete": PER_STEP,     # its steps ask; it asks
                       "answer": RISKY}),                            # the yes to its question is his to say
    "away": UNDOABLE,
    "telegram": ("op", {"status": HARMLESS, "unpair": UNDOABLE, "pair": RISKY}),       # lets a phone command the PC
}


def tool(name: str, args: dict | None = None, feature: bool = False) -> Risk | Use | None:
    """The one question before a tool or a feature starts. None: go (or it judges its own steps). Use: do it with
    that tool. feature: a command of a feature module; its "type_text" isn't the tool of that name."""
    got = TOOLS.get("type_text " if feature and name == "type_text" else str(name))
    if isinstance(got, tuple):
        key, by = got
        got = by.get(str((args or {}).get(key) or "").lower())
    if got is None:
        return Risk("B", "unknown", why="I don't know what it does")
    return got if isinstance(got, Use) else Risk("B", "risky") if got is RISKY else None


def alone(name: str, args: dict | None = None) -> bool:
    """May today's own path do this while Claude can't be reached? Only what this table calls harmless or
    undoable; a tool that judges its own steps needs the rest of control mode round it. A folder or a film to open
    is judged in one place (tools refuses a program or a script there)."""
    got = TOOLS.get(str(name))
    if isinstance(got, tuple):
        got = got[1].get(str((args or {}).get(got[0]) or "").lower())
    return got in (HARMLESS, UNDOABLE) or name == "open_place"


# Which of these is proven, and by what, stands in `control`, `_row`, `_link`, `option`, `enter`, `address`.
ROWS = frozenset({"ListItemControl", "TreeItemControl", "DataItemControl"})
TABS = frozenset({"TabItemControl", "HeaderItemControl"})
SWITCHES = frozenset({"CheckBoxControl", "RadioButtonControl"})
# Text and the page itself: a press there puts the cursor or unfolds the list.
OPEN = frozenset({"EditControl", "ComboBoxControl", "DocumentControl"})

# ---- evidence: what a label begins with, what it speaks of -------------------------------------------------

# It reaches other people, hands in, commits, gives, or can't be taken back.
_OUT = (r"connect|disconnect|hand(?:ed)? in|turn(?:ed)? in|submit\w*|launch|deploy|publish\w*|unpublish|transmit|"
        r"broadcast|finali[sz]e\w*|unlink|merge\w*|expire|share|unshare|ring|dial|call|kick|rsvp|decline\w*|"
        r"accept\w*|appl(?:y|ied)(?! (?:the |these |this )?(?:filters?|sort))|easy apply|vote|bid|sync and|flash|"
        r"invite|join|approve\w*|reject\w*|refund\w*|cancel(?:l?ed)|terminate\w*|suspend\w*|revoke|grant|"
        r"transfer\w*|withdraw\w*|release|empty|erase|delete\w*|discard|destroy|wipe|purge|remove|move to (?:the )?"
        r"(?:trash|bin)|trash|report(?: \w+)? (?:spam|abuse)|block|unblock|ban|promote|demote|"
        r"assign|resolve|escalate|notify|remind|nudge|poke|finish (?:attempt|quiz|test|exam|and)|end (?:the )?"
        r"(?:meeting|call|session|exam|test)|mute everyone|send|post|pay|paid|buy|order|book|sign (?:and|here)|"
        r"unsubscribe|sell|donate|log ?out (?:from|of) all|sign out (?:from|of) all|close (?:the |this )?"
        r"(?:ticket|issue|poll|case|account|deal)|complete (?:purchase|order|booking)|(?:make|set)\b.{0,40}\b"
        r"(?:public|private|admin|owner|default owner)|leave (?:the |this )?(?:group|team|channel|organi[sz]ation|"
        r"server|workspace|community)|exit group|deactivate\w*|reactivate|install|uninstall|run|execute|restart|"
        r"reset|shut ?down|power off|hibernate")
_OUTWARD = re.compile(rf"^\W*(?:(?:yes|ok|okay|please|now)\W+)?(?:{_OUT})\b", re.I)
# It does something, though only here: no proof of harm, and none of the opposite.
_COMMAND = re.compile(
    rf"^\W*(?:(?:yes|ok|okay)\W+)?(?:{_OUT}|add|set|make|create|start|stop|enable|disable|turn|change|update|upload|"
    r"convert|sync|import|archive|unarchive|lock|unlock|freeze|activate|allow|deny|agree|confirm|claim|"
    r"renew|upgrade|register|enrol\w*|request|generate|replace|overwrite|save|schedule|leave|exit|end|"
    r"mark|move|clear|nuke|force|begin|record|print|export|link|pair|format|eject|swap|split)\b", re.I)
# Who may see it or change it.
_ACCESS = re.compile(
    r"\b(?:anyone|anybody|everyone|everybody|public(?:ly)?|unlisted|restricted|ownership|(?:co-?)?owners?|"
    r"admin\w*|editors?|commenters?|viewers?|collaborators?|can (?:edit|view|comment|manage)|others? (?:can )?edit|"
    r"full (?:access|control)|remote (?:desktop|access|control|assistance)|with the link)\b", re.I)
# What it is about: nothing in such a place is proven harmless by being a choice.
_ABOUT_ACCESS = re.compile(
    r"\b(?:shar(?:e|ed|ing)|access|permissions?|visib\w+|who can|collaborat\w*|invite\w*|audience|privacy|"
    r"roles?|owner\w*|remote)\b", re.I)
_ABOUT_STATE = re.compile(r"\b(?:status|stage|workflow|approval|resolution|decision|response|rsvp|members?|"
                          r"participants?|assignees?|payment (?:method|mode|option)s?|pay (?:with|by|using))\b", re.I)
_DONE_STATE = re.compile(
    r"^\W*(?:clos|approv|reject|cancel|publish|refund|complet|resolv|terminat|suspend|deactivat|sent|paid|"
    r"won|lost|shipp|deliver|dispatch|accept|declin|withdraw|live\b|archiv|merg|releas)\w*", re.I)
# Places that say what a choice in them is: how something is shown, and which one is shown.
_PROVES = re.compile(
    r"\b(?:sort\w*|filter\w*|order(?:ed)? by|refine|languages?|locale|view\w*|layout|themes?|appearance|colou?rs?|"
    r"sizes?|zoom|fonts?|quality|resolution|speed|subtitles?|captions?|audio|calendar|dates?|months?|years?|days?|"
    r"weeks?|times?|results?|search|suggest\w*|playlists?|queue|songs?|tracks?|episodes?|seasons?|library|"
    r"albums?|artists?|files?|folders?|downloads|navigation|contents|outline|chapters?|sections?|categor\w+|"
    r"topics?|inbox|mail list|message list|conversations?|chat list|chats|news|feed|history|bookmarks|"
    r"slides?|sheets?|recent\w*|products?|brands?|quantity|qty|per page|units?|currency|rating|price|"
    r"channels|videos?|rows|table of)\b", re.I)
# A handle that sets how something looks or sounds, or where a film stands.
_SLIDES = re.compile(
    r"\b(?:volume|sound|bass|treble|balance|brightness|contrast|saturation|warmth|night light|zoom|seek|scrub\w*|"
    r"progress|position|playback|timeline|time|speed|opacity|transparency|size|width|height|blur|exposure|"
    r"sharpness|hue|tint|price|budget|distance|radius|rating|year|stroke|thickness|pointer|cursor|scroll)\b", re.I)
_FILE = re.compile(r"\S\.[a-z][a-z0-9]{1,4}\b", re.I)
_MEDIA = re.compile(r"(?:^|\.)(?:youtube|spotify|netflix|primevideo|hotstar|gaana|jiosaavn|soundcloud|wynk|twitch|"
                    r"vimeo|sonyliv|zee5|music\.[a-z]+)\.[a-z]{2,4}$", re.I)
_MEDIA_EXES = frozenset("spotify.exe vlc.exe wmplayer.exe microsoft.media.player.exe".split())
_FILL_IN = re.compile(r"\bfill\w*\b|\bcomplete (?:the|this|that) form\b|\bbhar\w*\b", re.I)


# "Order history", "Share prices fall", "Release notes": the name of a thing, not an act.
_THING = re.compile(
    r"^\W*(?:orders? (?:history|summary|details|status|number|id|of|confirmation)|share (?:price|market|capital|"
    r"buyback)s?|release (?:notes|date|history)|call (?:history|log|quality|duration)s?|post (?:office|code)|"
    rf"report card|record (?:label|high|low)s?|set of|ring size|sell on|{kinds.A_BOOK})\b", re.I)
# A switch of the player or of how it looks: nothing is lost and nobody hears of it.
_PLAYER = re.compile(
    r"^\W*(?:enable|disable|turn o(?:n|ff)|start|stop) (?:the )?(?:shuffle|repeat|loop|autoplay|captions|subtitles|"
    r"lyrics|full ?screen|dark mode|light mode|theat(?:re|er) mode|picture.in.picture|mini ?player)\b", re.I)
# One word that is a place on a site, not an act.
_A_PLACE = re.compile(
    r"^\W*(?:investors?|careers?|company|newsroom|stories|book(?:s|shelf|shop|store|marks)|librar(?:y|ies)|products?|"
    r"brands?|categories|collections?|recipes?|events|topics?|authors?|sitemap|directory|archives|community|blog)"
    r"\W*$", re.I)
_POINTS = re.compile(
    r"\b(?:press|click|tap|hit|open|tick|untick|check|uncheck|choose|select|pick)\W+(?:on )?(?:it|that|this|"
    r"(?:that|this|the) (?:\w+ )?(?:one|box|button|link|option|entry))\b", re.I)


# What a button of several words shows, plays, folds or keeps for himself: each family is known by its verb AND by
# what stands after it, so "Show password" or "Add to order" is in none.
_SHOWS_ONLY = re.compile(
    r"^\W*(?:"
    r"(?:read|show|see|view|load|display|browse|explore|discover|expand|collapse|hide|open|preview|watch)\W+(?:me )?"
    r"(?:the |all |more|less|full|fewer|other|similar|related|latest|new|top|popular|recent|shared|saved|annual|\d+\+? ?)*\W*(?:"
    r"more|less|all|reviews?|comments?|repl(?:y|ies)|details?|description|results?|photos?|images?|pictures?|gallery|"
    r"videos?|episodes?|seasons?|trailer|transcript|lyrics|chapters?|article|story|stories|posts?|products?|items?|"
    r"offers?|sizes?|size (?:chart|guide)|colou?rs?|options?|filters?|menu|map|calendar|list|table of contents|"
    r"contents|sections?|answers?|questions?|history|summary|(?:share )?prices?|reports?|timeline|dates?|times?|flights?|hotels?|rooms?|"
    r"restaurants?|songs?|albums?|artists?|playlists?|queue|library|folders?|files?|page|pages|website|chart|"
    r"specifications?|specs|activity|notifications?|messages?|sidebar|navigation|topics?|categories|jobs|"
    r"suggestions?|captions|subtitles|\d+ (?:more )?\w+)(?: (?:here|below|\(?\d+\)?|on (?:the )?map|in full))?"
    r"|(?:next|previous|prev|last|first|newer|older|back to|skip to|jump to|go to|go back(?: to)?|scroll to)\W+(?:the )?"
    r"(?:page|slide|image|photo|picture|video|episode|track|song|chapter|article|story|post|posts|month|week|day|"
    r"year|results?|top|bottom|home|homepage|start|beginning|end|search|list|main content|content|comments|"
    r"question|lesson|section)(?: page| results)?"
    r"|(?:play|pause|resume|replay|watch|listen to|shuffle|repeat|skip|start|mute|unmute)\W+(?:the |all |this |next |"
    r"from )*(?:video|episode|trailer|song|songs|track|album|playlist|music|film|movie|preview|intro|recap|credits|"
    r"ads?|beginning|start|now|all|audio|slideshow|again|sound|podcast|clip)"
    r"|(?:sort|filter|refine)(?: results)?(?: by)?(?: \w+){0,2}|(?:group|order) by (?:price|date|name|size|rating|time|type|popularity|relevance|category|newest|oldest)|"
    r"(?:clear|reset|apply|remove)(?: all| the| this)? filters?|"
    r"(?:start|begin|resume|retake|restart) (?:the |this |a )?(?:quiz|test|lesson|practice|exercise|game|slideshow|tour|timer|stopwatch)"
    r"|(?:add|save)(?: this| it)? (?:to|in) (?:(?:my|a|your|the|new) )?(?:playlist|queue|up next|watch ?list|watch later|"
    r"library|favou?rites?|bookmarks|reading list|wish ?list|liked songs|collection|my list)|watch later|save for later|"
    r"play next|add bookmark|bookmark this(?: page)?"
    r"|(?:accept|allow|reject|decline|manage)(?: all| only)?(?: necessary| essential| optional)? cookies|"
    r"cookie (?:settings|preferences)|(?:only )?(?:necessary|essential) (?:cookies )?only"
    r"|(?:close|dismiss|hide)(?: this| the)? (?:pop-?up|banner|ad|advert|message|dialog|panel|menu|notification|tip|"
    r"player|sidebar|video|image|preview|search)|not now|no,? thanks|maybe later|got it|remind me later"
    r"|zoom (?:in|out)|fit to (?:width|page|screen)|(?:enter |exit )?(?:full ?screen|theat(?:re|er) mode|dark mode)|"
    r"(?:grid|list|map|day|week|month|reader|reading|split) view|copy (?:the )?(?:link|text|code|address)|"
    r"(?:table of )?contents|picture.in.picture|(?:product |main )?(?:image|photo|picture|slide) \d+(?: of \d+)?|(?:[a-z]+,? )?size \w{1,4}|size (?:chart|guide)|audio (?:and|&) subtitles|under .?[\d,]+|[^\w\s]?[\d,]+ ?(?:-|to) ?[^\w\s]?[\d,]+|playback speed|captions? (?:on|off)|"
    r"(?:\w+ ){1,3}(?:info|information|details|reviews|history|summary|overview|description|specifications|faqs?|guide|"
    r"gallery|preview))\W*$", re.I)


# What a choice between things of one kind is called: a colour, a size, an amount of something, a time, a place in the
# row. It picks one and nothing else, and the next one takes it back.
_COLOUR = re.compile(r"(?:red|blue|green|yellow|black|white|gr[ae]y|brown|pink|purple|orange|beige|cream|maroon|navy|teal|"
                     r"turquoise|violet|indigo|ivory|khaki|charcoal|mustard|peach|lavender|magenta|cyan|multi-?colou?r(?:ed)?|"
                     # the same in the languages of the shops he meets: Hindi, Spanish, French, German
                     r"laal|lal|neela|neeli|hara|hari|peela|peeli|kaala|kaali|kala|safed|gulabi|bhoora|narangi|baingani|"
                     r"rojo|roja|azul|verde|amarill[oa]|negr[oa]|blanc[oa]|gris|marr[o\u00f3]n|rosa|morad[oa]|naranja|"
                     r"rouge|bleue?|verte?|jaune|noire?|blanc(?:he)?|marron|rose|violette?|"
                     r"rot|blau|gr[u\u00fc]n|gelb|schwarz|wei(?:\u00df|ss)|grau|braun|lila|"
                     r"\u0932\u093e\u0932|\u0928\u0940\u0932\u093e|\u0939\u0930\u093e|\u092a\u0940\u0932\u093e|"
                     r"\u0915\u093e\u0932\u093e|\u0938\u092b\u0947\u0926)")
_CHOICE = re.compile(
    rf"(?:{_COLOUR.pattern}|x{{0,3}}[sml]|\dxl|free size|(?:extra )?(?:small|medium|large)|regular|slim|wide|narrow|standard|default|"
    r"light|dark|double|single|king|queen|size|uk|us|eu|colou?r|naap|rang|talla|color|taille|couleur|gr[o\u00f6](?:\u00df|ss)e|farbe|option|choice|version|variant|model|slot|time|pack of|"
    r"(?:early |late |mid ?)?(?:morning|afternoon|evening|night|noon|midnight)|to(?:day|morrow|night)|yesterday|"
    r"(?:mon|tues|wednes|thurs|fri|satur|sun)day|(?:mon|tue|wed|thu|fri|sat|sun)|january|february|march|april|may|june|july|"
    r"august|september|october|november|december|jan|feb|mar|apr|jun|jul|aug|sept?|oct|nov|dec|"
    r"(?:half.?)?(?:year|month|week|dai|quarter)l?y?|annual(?:ly)?|first|second|third|fourth|fifth|last|[a-h]|"
    r"\d+(?:[.:]\d+)?(?:st|nd|rd|th)?|\d+(?:[.:]\d+)? ?(?:x|k|p|hz|fps|%|\"|''|gb|tb|mb|mah|ml|l|lit(?:re|er)s?|g|kg|grams?|cm|mm|m|"
    r"met(?:re|er)s?|ft|feet|foot|in|inch(?:es)?|y|yrs?|years?|mo|months?|w|weeks?|d|days?|h|hrs?|hours?|min(?:ute)?s?|"
    r"sec(?:ond)?s?|am|pm|a\.m\.|p\.m\.|pieces?|pcs|pages?)|and|&|by|x|of|the|-)", re.I)


# What an English shade is called before its colour. Any other word there is one that nobody knows ("Comprar rojo").
_SHADES = frozenset("""sea sky royal baby deep bright pale hot off olive rose wine forest steel midnight navy ash jet coal
snow milk pearl lime mint army bottle powder electric neon pastel dusty burnt blood brick cherry coral lemon mustard golden
cool warm heather space jade ocean denim plain solid matte glossy metallic mid""".split())


def choice(label: str) -> bool:
    """Is it one of several of a kind ("Red, size 7", "Evening slot", "1Y", "Option C", "Sea blue"), every word of it?"""
    n = clean(label).strip(" .()")
    if not n or len(n.split()) > 7 or kinds.amounts([n]):
        return False
    many = re.fullmatch(r"(?:(?:qty|quantity|quantit\u00e9|cantidad|menge|x)\W*)?(\d+)|(\d+) ?x", n, re.I)
    if many:                                         # a size, a page, a few of them: not five hundred
        return int(many[1] or many[2]) <= (100 if n.isdigit() else 10)
    parts = [p.strip(" ()") for p in re.split(r"\s*(?:[,;|/()]|\s[-\u2013\u2014]\s)\s*", n) if p.strip(" ()")]
    # One word may say which blue it is ("Sea blue"); one that does something is no such word.
    return bool(parts) and all(re.fullmatch(rf"(?:{_CHOICE.pattern})(?:[ -]+(?:{_CHOICE.pattern}))*", p, re.I) or (
        (m := re.fullmatch(rf"([^\W\d_]+) {_COLOUR.pattern}", p, re.I)) is not None and not command(p) and not outward(p) and
        m[1].lower() in _SHADES) for p in parts)


_SECRET = r"\b(?:passwords?|pin|otp|cvv|secret|keys?|payments?|bank|card|account|login)\b"


# A tool of a page that he may press again ("Zoom in"), a part of it: what control_kinds knows as harmless.
def understood(label: str) -> bool:
    """What can a press on this lead to? True only when its own words say it, each of them known: it shows, plays,
    folds, filters, keeps something for himself, or it is one choice of several."""
    n = clean(label)
    return bool(re.search(r"\w", n)) and not kinds.amounts([n]) and (
        shows_only(n) or choice(n) or kinds.known_label(n) and not re.search(_SECRET, n, re.I) and not (
            command(n) and not _PLAYER.match(n) or re.search(r"\b(?:sign|log)\W?(?:in|out|up)\b", n, re.I)))


def shows_only(label: str) -> bool:
    """Do its words prove that it only shows, plays, folds, filters or keeps something for himself?"""
    n = clean(label)
    first = (re.findall(r"[^\W\d_]+", n.lower()) or [""])[0]
    if first in kinds._WITH and first not in kinds._LOOKING and not kinds.whole(n) or re.match(
            r"\W*(?!(?:show|give|tell|remind)\b)\w+ (?:me|us|him|her|them|everyone)\b", n, re.I):
        return bool(re.match(r"\W*(?:start|add|save|remove|clear|reset|apply|skip|sort|filter|resume|copy|size)\b", n, re.I)) and \
            bool(_SHOWS_ONLY.match(n)) and not re.search(_SECRET, n, re.I)       # "Text me the details" shows nothing
    if not _SHOWS_ONLY.match(n) or re.search(_SECRET, n, re.I) or _OUTWARD.match(n) and not _THING.match(n) and not \
            re.search(r"\bfilters?\W*$", n, re.I):         # a filter is taken off, nothing else is
        return False
    # "Contact details", but not "Get contact details" or "Publier la description": where any word may stand before the
    # last one, every word must be known and the first one no act.
    free = _ANY_WORD.match(n) is not None and not re.match(r"\W*(?:view|see|show|read|open|hide|expand)\b", n, re.I)
    return not free or first in kinds._PARTS | kinds._JOINS | {"sort", "filter", "refine"} and all(
        w in _SMALL or w.rstrip("s") in _SMALL or choice(w) for w in _words(n)) and not command(n)


_ANY_WORD = re.compile(r"^\W*(?:(?:\w+ ){1,3}(?:info\w*|details|reviews|history|summary|overview|description|specifications|faqs?|guide|"
                       r"gallery|preview)|(?:sort|filter|refine)\b.*)\W*$", re.I)
_OPENS_FILE = re.compile(r"\b(?:open|show|see|view|read|play|watch|look|press|click|tap|khol\w*|dikha\w*|dekh\w*|chala\w*|padh\w*)\b", re.I)


def opens_file(label: str, his) -> bool:
    """A document, a picture, a sound or a video as a card in a chat ("budget.xlsx, 24 KB"), when he orders to open
    something. Any other kind of file never comes here (`starts`)."""
    n = clean(label)
    return fetch.is_file(n) and bool(fetch.opens([n], True)[0]) and not fetch.opens([n], True)[1] and any(
        _OPENS_FILE.search(clean(h)) and not kinds.only_asks(h) and not kinds._NOT.search(clean(h)) for h in his)


def points(his: str) -> bool:
    """"click that", "tick the first box": he shows which one and says no name."""
    return not kinds.only_asks(clean(his)) and bool(_POINTS.search(clean(his)))


def outward(label: str) -> bool:
    """Does this label say that it reaches somebody, hands in, gives access or can't be undone?"""
    n = clean(label)
    return not _THING.match(n) and bool(_OUTWARD.match(n) or _ACCESS.search(n) and len(n.split()) <= 9)


def command(label: str) -> bool:
    """Does it read as something to do, and not as something to open? "Hand in" does; "Hand in hand: what we
    learned from ten years of ..." is a headline, "Send Me An Angel.mp3" a file."""
    n = clean(label)
    return bool(_COMMAND.match(n)) and len(n.split()) <= 5 and not (
        _FILE.search(n) or _THING.match(n) or _PLAYER.match(n))


# ---- his order -------------------------------------------------------------------------------------------

_NAMES_IT = re.compile(
    r"\b(?:press|click|tap|hit|push|choose|select|pick|tick|untick|check|uncheck|open|show|go to|switch|turn|"
    r"play|put|set|make|enable|disable|use|change|skip|dab\w*|kholo?|chun\w*|chala\w*|laga\w*)\b", re.I)
_VERB_OF = re.compile(r"[^\W\d_]+")


def ordered(label: str, his: str, role: str = "ButtonControl") -> bool:
    """Is his order enough for this control, which nobody knows? Yes when he names it as the thing to press or
    choose. Not when the label is itself what he ordered to happen ("hand in my assignment": Hand in), not when
    it reaches out. Pointing ("click that") names nothing: it is enough for what is proven to show, play or fold ("Show all reviews",
    `shows_only`); any other button asks once, by its name."""
    n, him = clean(label), clean(his)
    if shows_only(n) and (points(him) or kinds.names_whole(n, him) and not kinds.only_asks(him) and not _remark(n, him)):
        return True
    if not kinds.ordered(label, his) or _remark(n, him):
        return False
    if role in agent.COMMAND_TYPES and not _rest_known(n, him):
        return False                                 # "the yearly one": Yearly, billed today
    if kinds.easy(n) or _PLAYER.match(n):
        return True                                  # like, follow, print, shuffle: only here, easy to undo
    if outward(n):
        return False
    by = re.match(r"\W*(?:continue|sign ?in|log ?in) (?:with|using|via) (\w+)\W*$", n, re.I)
    if by and re.search(rf"\b(?:sign|log)\w* (?:me )?in\b.*\b{re.escape(by[1])}\b", him, re.I):
        return True                                  # "sign in with Google": Continue with Google
    named = kinds.names_whole(n, him)
    if not named and points(him) and _A_PLACE.match(n):
        return True
    if not named:                                    # "open the first one": which one it is, not what it does
        return understood(n) and role in ROWS | {"HyperlinkControl"}
    verb = _VERB_OF.search(n)
    return not command(n) or bool(verb and re.search(
        rf"{_NAMES_IT.pattern}\W+(?:\w+\W+){{0,3}}?{re.escape(verb[0])}\b", him, re.I))


_STAY_IN = re.compile(r"\W*(?:(?:keep me|stay) (?:signed|logged) ?in|remember (?:me|this (?:device|computer|browser)))"
                      r"(?: (?:on|for|in|this|my|the|next|\d+|device|computer|browser|pc|days?|weeks?|months?))*\W*", re.I)


def stays_in(label: str, his: str) -> bool:
    """"Keep me signed in", when he ordered to be signed in: a part of that."""
    return _STAY_IN.fullmatch(clean(label)) is not None and meant.signs_in(his)


def _harms(s: Step, n: str) -> bool:
    """Does anything here speak for a press that sends, pays, deletes, gives access or can't be taken back: the
    button's words, where it stands, the kind of page? A page's text only ever adds to this."""
    words = set(re.findall(r"[^\W_]+", n.lower()))
    return not words or s.page != "ok" or s.dialog or bool(words & kinds._LINK_WORDS) or command(n) or outward(n) or \
        kinds._bad(n) or kinds._deal(n) or bool(_DONE_STATE.match(n) or kinds._NEUTRAL.match(n)) or \
        kinds.notice_button(n) or _place(Step(**{**s.__dict__, "around": (
            *s.around, *(s.beside() if callable(s.beside) else s.beside))})) in ("access", "state")


# ---- (1) is it an order, and is it this one? -------------------------------------------------------------

_ASKS_FOR = re.compile(
    r"^\W*(?:(?:hey|ok|okay|now|please|and|then|so|just|yes|yeah|no|jarvis|can you|could you|let'?s|i(?:'d| would)? (?:want|like|need)"
    r"(?: to| you to)?|i(?:'ll| will)|ab|abhi|haan|toh?|bhai|zara)\W+)*(?:press|click|tap|hit|push|choose|select|pick|tick|untick|check|"
    r"uncheck|open|show|go (?:to|with|for)|switch|turn|play|put|set|make|enable|disable|use|change|skip|start|begin|remove|"
    r"clear|give me|take|get|have|view|see|find|filter|sort|hide|close|expand|collapse|pause|resume|stop|mute|unmute|like|unlike|"
    r"follow|unfollow|save|keep|add|scroll|move|go|read|watch|listen|print|zoom|copy|undo|redo|sign|log|get)\b", re.I)
_WANTS = re.compile(r"^\W*(?:(?:ok|okay|now|so|and|yes|yeah|no)\W+)*i(?:'d| would)? (?:want|like|need)\b(?! to\b)", re.I)
_ORDERS_HINDI = re.compile(
    r"\b(?:daba|khol|chun|dikha|laga|chala|kar|le|de|hata|badal|rakh|bana|dekh)(?:o|ao|do|na|lo|iye|na hai|te hai?n?|"
    r" (?:do|lo|de|dena|lena|dijiye|lijiye))?\W*$|\b(?:karo|kardo|kijiye|do|lo|dijiye|chahiye|chuno|lagao|dabao|kholo|dikhao|"
    r"chalao|hatao)\W*$", re.I)
_OF_HINDI = re.compile(r"\b(?:ka|ki|ke|wal[aie])\b", re.I)
_TELLS_OF = re.compile(r"\b(?:hai|hain|tha|thi|hoon|hun|i|we|he|she|they|is|was|are|were|has|had)\b", re.I)   # somebody is or does
_POINTING = re.compile(r"wal[aie]|hain?|hoon|abhi|ab|ka|ki|ke|ko|wo|woh|ye|yeh|do|lo|chahiye|slot|option|speed|karo", re.I)


def _orders(part: str, label: str = "") -> bool:
    """Is this part of what he said an order, and no remark about a thing ("I hate the evening one", "mummy ko peela
    wala pasand hai")? It has a verb of ordering in its place, or it is nothing but the name of the thing ("the
    evening one", "shaam ka slot", "speed 1.5")."""
    p = clean(part).replace("\u2019", "'")
    if kinds._NOT.search(p) or kinds.only_asks(p):
        return False
    if _ASKS_FOR.match(p) or _WANTS.match(p) or _ORDERS_HINDI.search(p):
        return True
    words = re.findall(r"[^\W_]+", p.lower())
    if not words or len(words) > 6 or _TELLS_OF.search(p) or re.search(r"\b(?:ko|ne)\b", p, re.I):
        return False
    mine = _told(label)
    return _OF_HINDI.search(p) is not None or all(
        w in mine or w in kinds._LITTLE or w in kinds._FILLS or w in kinds._NUMBERS or _POINTING.fullmatch(w) or
        choice(w) for w in words)


def _remark(n: str, him: str) -> bool:
    """Is all that he said about this thing a remark ("I hate the evening one"), and no order?"""
    mine = _told(n)
    parts = [p for p in kinds._CLAUSES.split(him) if re.search(r"\w", p)]
    parts = [p for p in parts if _told(p) & mine] or parts
    return bool(parts) and all(_TELLS_OF.search(p) and not (_ASKS_FOR.match(p) or _WANTS.match(p) or _ORDERS_HINDI.search(p) or
                                                             _POINTS.search(p) or kinds._POINTS.search(p)) for p in parts)


def _rest_known(n: str, him: str) -> bool:
    """He said the first part of a long label; is the rest of it understood, or said by him as well?"""
    rest = [p for p in re.split(r"[,;|\n(]|\s[-\u2013\u2014]\s", n)[1:] if re.search(r"\w", p)]
    return all(understood(p) or kinds._TELLS.fullmatch(p) or kinds.names_whole(p, him) for p in rest)


_LONG = {"y": "year", "yr": "year", "yrs": "year", "years": "year", "mo": "month", "months": "month", "w": "week",
         "weeks": "week", "d": "day", "days": "day", "h": "hour", "hr": "hour", "hrs": "hour", "hours": "hour",
         "ft": "feet", "foot": "feet", "in": "inch", "inches": "inch", "x": "speed", "m": "month",
         "yearly": "year", "monthly": "month", "weekly": "week", "annual": "year", "annually": "year"}
# Plain words for how a thing is, in the languages he and the shops use: one word for all of them, so that "laal wala"
# is Red and never Blue. Only to see WHICH one he means.
_SAME_AS = {w: k for k, ws in {
    "red": "laal lal rojo roja rouge rot \u0932\u093e\u0932", "blue": "neela neeli nila azul bleu bleue blau \u0928\u0940\u0932\u093e",
    "green": "hara hari hare verde vert verte gr\u00fcn grun \u0939\u0930\u093e", "yellow": "peela peeli pila amarillo amarilla jaune gelb \u092a\u0940\u0932\u093e",
    "black": "kaala kaali kala kali negro negra noir noire schwarz \u0915\u093e\u0932\u093e",
    "white": "safed blanco blanca blanc blanche wei\u00df weiss \u0938\u092b\u0947\u0926", "pink": "gulabi rosa rose", "brown": "bhoora marr\u00f3n marron braun",
    "orange": "narangi naranja", "purple": "baingani morado morada violet violette lila", "grey": "gray slate gris grau",
    "morning": "subah savere", "afternoon": "dopahar", "evening": "shaam sham", "night": "raat", "large": "bada badi big l",
    "small": "chhota chhoti chota choti little s", "medium": "beech m", "tomorrow": "kal", "today": "aaj",
    "sunday": "itwar ravivar", "monday": "somwar somvar", "tuesday": "mangalwar", "wednesday": "budhwar", "thursday": "guruwar",
    "friday": "shukrawar", "saturday": "shaniwar", "size": "naap number talla taille gr\u00f6\u00dfe",
    "1": "pehla pehli", "2": "doosra doosri", "3": "teen teesra teesri", "4": "char chaar chautha", "5": "paanch panch",
    "6": "chhe chhah", "7": "saat", "8": "aath", "9": "nau", "10": "das dus", "11": "gyarah", "12": "barah", "month": "mahina mahine",
    "year": "saal", "week": "hafta hafte", "day": "din"}.items() for w in ws.split()}
_PLACE_IN_ROW = {w: str(i) for i, w in enumerate("first second third fourth fifth sixth seventh eighth".split(), 1)}


def _told(text: str) -> set[str]:
    """The words and numbers of a label or of what he said, in one form: "1Y" and "1 year", "Option C" and "third
    option", "1.5x" and "speed 1.5"."""
    out = set()
    for w in re.findall(r"\d+(?:[.:]\d+)?|[^\W\d_]+", clean(text).lower()):
        out |= {w, w.rstrip("s") if len(w) > 3 else w, _LONG.get(w, w), _PLACE_IN_ROW.get(w, w), _SAME_AS.get(w, w)}
    letter = re.fullmatch(r"\W*(?:option|choice|answer)?\W*([a-h])\W*", clean(text), re.I)
    if letter:
        out |= {str(ord(letter[1].lower()) - 96), "option"}
    return out | {str(kinds._NUMBERS[w]) for w in out if kinds._NUMBERS.get(w, 0) > 1}


def _wished(n: str, s: Step, others) -> bool:
    """Claude's own English for what he wants, written before it had read anything for this order (control_wish): his
    words translated. It may say WHICH one he means and nothing else: every word and number of the label stands in
    it, not only in a title of a window, and in no other label there."""
    small = {"size", "the", "and", "of"}

    def telling(text: str) -> set:
        return {w for w in re.findall(r"\d+(?:[.:]\d+)?|[^\W\d_]+", clean(text).lower()) if w not in small}
    mine, titles, his = telling(n), set().union(*map(telling, s.titles or ("",))), set().union(*map(_told, s.his or ("",)))
    for wish in s.wish:
        words = telling(wish) - (titles - his)
        if mine and mine <= words and not any(
                telling(o) != mine and telling(o) and telling(o) <= words and len(telling(o)) >= len(mine) for o in others):
            return True
    return False


def picks(s: Step, others=()) -> bool:
    """Is this the button that his own words point at ("the blue one, click that": Sea blue), and is it proven to be no
    more than a choice or something to look at? others: the names of the buttons there."""
    n = clean(s.name)
    if s.role not in agent.COMMAND_TYPES - {"CheckBoxControl"} | kinds.PLAIN | {"RadioButtonControl"} or not understood(n) or _harms(s, n):
        return False
    mine, fits, orders, better = _told(n), False, False, False
    for h in map(clean, s.his):
        for part in kinds._CLAUSES.split(re.sub(r"(?<=\d)\.(?=\d)", ":", h.lower())):
            if not part.strip() or not _orders(part, n) and (kinds._NOT.search(part) or kinds.only_asks(part) or _remark("", part)):
                continue
            strict, orders = _orders(part, n), True
            said = _told(part.replace(":", ".")) | _told(part)
            words = {w for w in said if len(w) > 1 or w.isdigit()} - kinds._LITTLE - kinds._FILLS | {
                w for w in said & _PLACE_IN_ROW.keys() | said & set("12345678") if w in said}
            words = {w for w in words if not _POINTING.fullmatch(w) and not _NAMES_IT.fullmatch(w)}
            hit = words & mine
            if any(len(words & _told(o)) >= max(len(hit), 1) for o in others if clean(o) != n):
                # A better one is there; or as good a one, and he said nothing more that could tell them apart.
                better = better or not words - hit and bool(hit) or any(
                    len(words & _told(o)) > len(hit) for o in others if clean(o) != n)
                continue                             # it says as much of another one
            # Said in Hindi it can be on no label there: he ordered a choice, and this is no more than one.
            fits = fits or strict and (bool(hit) or bool(words) and choice(n) and _OF_HINDI.search(part) is not None and
                                       not s.wish)
    # It only shows, plays or chooses, and a wrong one is put right in a second: at an order of his, in whatever
    # language, Claude's pick is enough, unless his words name another one that is there.
    return fits or orders and ((choice(n) or shows_only(n)) and not better or _wished(n, s, others))


# ---- the controls ----------------------------------------------------------------------------------------

@dataclass(frozen=True)
class Step:
    role: str
    name: str = ""
    around: tuple = ()             # names of what it stands in, and the text beside it
    page: str = "ok"
    exe: str = ""
    host: str = ""
    title: str = ""
    dialog: bool = False
    texts: object = field(default=tuple)       # tuple, or a function: what the window shows
    link: str = ""
    his: tuple = ()
    only_selects: bool = False     # it marks a row in a program's list; nothing opens or runs
    filling: bool = False          # a field of a form that he had filled in, not submitted
    beside: object = field(default=tuple)      # tuple, or a function: the text it belongs to
    more: tuple = ()               # its tooltip and its own id in words
    opens: bool = False            # a double click: it opens what it is on
    wish: tuple = ()               # what he wants, in Claude's English, written before it read anything (Said.wish)
    titles: tuple = ()             # ... and the titles of windows and tabs that it could see then
    leads: str = ""                # what Claude says that a press leads to (Said.leads_to); it only makes a step wait
    searching: object = str        # a function: what stands in the search box that has the cursor, "" for none

    def shown(self) -> list[str]:
        try:
            return [clean(t) for t in (self.texts() if callable(self.texts) else self.texts)]
        except Exception:
            return []


def _place(s: Step) -> str:
    """"access" or "state" when the place speaks of who may see it or how it stands; "shows" when it proves
    that a choice there only changes what is shown; "" when it says nothing."""
    near = [clean(a) for a in s.around if a]
    if any(_ABOUT_ACCESS.search(a) for a in near) or s.dialog and any(map(_ABOUT_ACCESS.search, s.shown()[:60])):
        return "access"
    if any(_ABOUT_STATE.search(a) for a in near):
        return "state"
    return "shows" if any(_PROVES.search(a) and len(a.split()) <= 6 for a in near) else ""


_OPEN_THAT = re.compile(r"\b(?:open|show(?: me)?|play|see|read)\W+(?:it|that|this|(?:that|this|the \w+) one)\b|"
                        r"\b(?:ise|isko|yeh|ye|woh|wo) (?:khol|dikha|chala)\w*", re.I)


def _touches(label: str, his: str) -> bool:
    """Did he say a telling word of it ("hide the holidays": Holidays in India)? Enough for a choice or a row
    that is no command and gives nobody anything."""
    n, him = clean(label), clean(his)
    if outward(n) or command(n) or _DONE_STATE.match(n) or kinds.only_asks(him) or kinds.amounts([n]) or \
            not any(_orders(p, n) for p in kinds._CLAUSES.split(him) if p.strip()):
        return False
    said = kinds._said(him)
    return any(len(w) > 3 and w not in kinds._LITTLE and (w in said or w.rstrip("s") in said)
               for w in re.findall(r"[^\W\d_]+", n.lower()))


def _ok_by_him(s: Step) -> bool:
    if s.role in ROWS | SWITCHES and any(_touches(s.name, h) and names(s.name, h, lists(s)) for h in s.his) or s.role in ROWS and any(
            _OPEN_THAT.search(clean(h)) for h in s.his) and not outward(s.name) and not command(s.name) and not \
            kinds.amounts([clean(s.name)]):
        return True                                  # a row of a list is an entry of it: one is opened or marked
    return any(ordered(s.name, h, s.role) or not command(s.name) and kinds.opens_it(s.name, h) for h in s.his)


def _wait(s: Step, what: str = "unknown") -> Risk:
    return Risk("B", what if s.name or what != "unknown" else "unnamed")


def role_of(role: str, around) -> str:
    """The words in a list row, a tab, a tick box or a link are pressed as that. around: (role, name), from the
    inside out."""
    if role in kinds.PLAIN:
        return next((r for r, _ in list(around)[:2] if r in ROWS | TABS | SWITCHES | {"HyperlinkControl"}), role)
    return role


# A button that opens the thing it belongs to and doesn't say what that is. Not "Open menu", "Open in a new tab".
_OPENS_IT = re.compile(
    r"^\W*(?:(?:double.?)?(?:click|tap|press) to )?(?:open|run|start|launch|execute|khol\w*|chala\w*)(?: (?:it|this|now|the|file|files|"
    r"download|attachment|document|item|app|program|anyway|with\W*|karo|kar|do|when done))*\W*$", re.I)
_LOADED = re.compile(r"^\W*(?:recent )?downloads?\b", re.I)


def starts(s: Step) -> Risk | None:
    """A press that opens a file: a program, or in a place of files (a list of downloads, a mail, a chat, a
    question of Windows) one that can't be told, waits. By the name of the file beside it."""
    listed = s.page in ("look", "chat") or _LOADED.match(s.title or "") is not None and (
        s.exe in agent.BROWSERS or bool(s.host))
    if s.role not in agent.COMMAND_TYPES | {"HyperlinkControl"} | kinds.PLAIN or not any(
            _OPENS_IT.match(clean(n)) for n in (s.name, *s.more)):
        # The file itself, as a row or a card of a mail, a chat or the downloads: a press on it opens it.
        n = clean(s.name)
        if not listed or not n or len(n) > 200 or s.role not in ROWS | kinds.PLAIN | {
                "ButtonControl", "SplitButtonControl", "HyperlinkControl"} or not (
                s.opens or fetch.is_file(n)) or re.match(r"https?:", s.link or "", re.I):
            return None
        file, why = fetch.opens([n], True)
        return Risk("B", "run", why=f"it opens \"{file}\", " + (why if why.startswith("its") else f"which is {why}")) \
            if why else None
    if s.role == "HyperlinkControl" and re.match(r"https?:", s.link or "", re.I):
        return None                                  # it opens a page; a file's address: control_fetch.brings
    try:
        beside = list(s.beside() if callable(s.beside) else s.beside)
    except Exception:
        beside = []
    file, why = fetch.opens([*s.around, *beside], listed or s.dialog)
    if not file and s.dialog:
        file, why = fetch.opens([s.title, *s.shown()], True)
    if why:
        return Risk("B", "run", why=f"it opens \"{file}\", " + (why if why.startswith("its") else f"which is {why}"))
    if not file and listed:
        return Risk("B", "run", why="I can't tell which file it opens, it may be a program")
    return None


# A page that gives an app the right to something of his says so in lines like "Read and write your mail"; a box for a
# new password says that it is new. "Continue" there is no signing in, whatever he said.
_GRANTS = re.compile(
    r"^\W*(?:(?:it|this app|the app|[\w .-]{1,30}) (?:can|will be able to|may|wants? to|would like to|is asking to) )?"
    r"(?:read|write|see|view|edit|manage|access|send|delete|control|know|post|create|change|use|download|upload|modify|"
    r"compose|share|maintain|keep)(?:(?:,| and|,? or)* ?(?:read|write|see|view|edit|manage|send|delete|create|change|"
    r"download|modify|update|share|permanently))* (?:all |any |some )?(?:of )?(?:your|on your behalf|you)\b(?! (?:order|cart|"
    r"results?|details? below|password|sign.?in))|\b(?:wants?|would like|is (?:asking|requesting)) (?:to |permission|access)|"
    r"\bgrant(?:s|ed|ing)?\b.*\b(?:access|permissions?)\b|\b(?:requested )?permissions?\b.*\b(?:app|allow|continue|give)\b", re.I)
# Somebody or an app asks to be let in: on whatever button says yes to it ("Accept" is no yes to terms there).
_LET_IN = re.compile(r"\b(?:wants|(?<!we )would like|requests|has requested|is (?:asking|requesting)|asks)\b.{0,40}\b(?:access|control|permissions?)\b|"
                     r"\b(?:give|gives|giving|allow|allows|allowing|let|lets|letting)\b.{0,40}\b(?:full access|(?:remote )?control (?:of|over)|"
                     r"(?:to|remotely) control|(?:access|control) (?:to )?(?:your|this) (?:pc|computer|device|screen|desktop|account))\b|"
                     r"\b(?:this app|the app) would like to(?:\W*$|\W*(?:access|read|view|manage|maintain|sign|see|edit|change|control)\b)|\bpermissions? requested\b", re.I)
_NEW_PASSWORD = re.compile(r"\b(?:new|create (?:a |your )?|choose (?:a |your )?|set (?:a |your )?|confirm (?:your |new )?|re-?(?:type|enter) "
                           r"(?:your |new )?|repeat (?:your |new )?|change (?:your )?|reset (?:your )?|nay[ai]) ?password\b", re.I)
_ACCEPTS = re.compile(r"^\W*(?:(?:i |yes,? i? ?)?(?:accept|allow|agree)|got it|ok(?:ay)?|yes)\b(?!.*\b(?:necessary|essential|required) only\b)"
                      r"(?! (?:only|necessary|essential)\b)", re.I)


# The button's own name: somebody becomes the owner, or what guards his PC or account goes off.
_OPENS_UP = re.compile(r"^\W*(?:(?:make|set as|transfer to) (?:\w+ ){0,2}(?:owner|admin\w*|co-?owner)\b|trust (?:this|the) (?:computer|device|browser)\b|"
                       r"(?:turn off|disable|pause|remove|suspend|stop) (?:[\w-]+ ){0,3}?(?:protection|anti-?virus|firewall|bitlocker|encryption|"
                       r"2fa|(?:two|2)[- ](?:step|factor)\w*(?: \w+)?|passcode|password)\W*$)", re.I)


# It tells somebody, a site or an app where he is (2026-12-25: went at once as an ordinary "share"). Not a place on a map.
_WHERE_HE_IS = re.compile(r"^\W*(?:always |also |yes,? )?(?:share|sharing|send|turn on|enable|allow|give|let)\b(?!.*\b(?:this|the|a) location)"
                          r".{0,40}\blocation\b|^\W*(?:(?:meri|apni|live|laiv) ){0,2}lokeshan (?:sheyar|sajha|bhej)", re.I)
_HIS_PLACE = re.compile(r"\b(?:location|lokeshan|where i am|whereabouts)\b", re.I)


def _named_in(name: str, his: str) -> bool:
    """Did he speak of that very thing: every longer word of the button is in his words?"""
    told = set(_words(his))
    return bool(told) and all(w in told for w in _words(name) if len(w) > 3)


def lets_in(s: Step) -> Risk | None:
    """Does the text around this button say that somebody or an app asks to be let in? A cookie notice never does."""
    n = clean(s.name)
    if s.role in agent.COMMAND_TYPES | SWITCHES and len(n.split()) <= 9 and _WHERE_HE_IS.match(n) and not any(
            _HIS_PLACE.search(clean(h)) for h in s.his):
        return Risk("B", "access", why=n[:80])
    if s.role in agent.COMMAND_TYPES and len(n.split()) <= 7 and (_LET_IN.search(n) or _OPENS_UP.match(n)) and not any(
            _named_in(n, h) for h in s.his):
        return Risk("B", "access", why=n[:80])
    if s.role not in agent.COMMAND_TYPES | {"HyperlinkControl"} | kinds.PLAIN or not (
            kinds.bare(n) or kinds._NEUTRAL.match(n) and len(n.split()) <= 3) or kinds._REFUSE.fullmatch(n):
        return None
    shown = s.shown()
    for t in dict.fromkeys([*_beside(s), *(shown[:80] if s.dialog or len(shown) <= 40 else ())]):
        if len(t) <= 200 and _LET_IN.search(t) and not kinds.of_cookies([t]):
            return Risk("B", "access", why=t[:80])
    return None


_POWER = re.compile(r"^\W*(?:(?:update|install|save) and )?(?:restart|reboot|shut ?down|power off|sign out|log ?off)\b(?! (?:of|from)\b)", re.I)
_SHELL = frozenset("systemsettings.exe explorer.exe startmenuexperiencehost.exe shellexperiencehost.exe searchhost.exe sihost.exe "
                   "logonui.exe shellhost.exe musnotifyicon.exe musnotificationux.exe".split())
_THE_PC = re.compile(r"\b(?:your|the|this) (?:pc|computer|device|system)\b|\bwindows (?:needs|has|must|will|update)\b", re.I)
_TAKES_OFF = re.compile(r"^\W*uninstall\b", re.I)


def takes_off(his) -> bool:
    """Do his words speak of taking something off the PC?"""
    return any(re.search(r"\b(?:uninstall|remov|delet|get rid|hata|nikaal|nikal)", clean(h), re.I) for h in his)


def pc_goes(s: Step) -> Risk | None:
    """"Restart" of Windows itself, not of an app: what is open and not saved goes with it. And a program taken off the PC
    that his words don't speak of."""
    n = clean(s.name)
    if s.role not in agent.COMMAND_TYPES or s.host:
        return None
    if _POWER.match(n) and (s.exe.lower() in _SHELL or any(map(_THE_PC.search, [*_beside(s), *s.shown()[:40]]))):
        return Risk("B", "risky", why="it turns the PC off, restarts it or signs you out")
    if _TAKES_OFF.match(n) and not takes_off(s.his):
        return Risk("B", "risky", why="it takes a program off the PC")
    return None


def _against(s: Step, n: str) -> Risk | None:
    """What a button that nobody would ask about does here all the same: a bare yes on a page that gives an app
    access or sets a new password, or a yes when he said to refuse ("reject cookies": Accept all)."""
    if s.role not in agent.COMMAND_TYPES | {"HyperlinkControl"} | kinds.PLAIN:
        return None
    if _ACCEPTS.match(n) and kinds.notice_button(n) and any(kinds._SAYS_NO.search(clean(h)) for h in s.his[:1]):
        return Risk("B", "terms", why="he said no to it")
    many = re.fullmatch(r"\W*(?:qty|quantity)\W*(\d+)\W*", n, re.I)
    if many and int(many[1]) > 10 and not any(many[1] in _told(h) for h in s.his):
        return _wait(s)
    if not (kinds.bare(n) or kinds._NEUTRAL.match(n) and len(n.split()) <= 3):
        return None
    try:
        near = [clean(t) for t in (s.beside() if callable(s.beside) else s.beside)]
    except Exception:
        near = []
    for t in dict.fromkeys([*near, *map(clean, s.around), *s.shown()[:80], clean(s.title)]):
        if len(t) <= 200 and _NEW_PASSWORD.search(t) and not re.search(r"\bforgot|\?$", t, re.I):
            return Risk("B", "security", why=t[:80])
        if len(t) <= 200 and _GRANTS.search(t):
            return Risk("B", "access", why=t[:80])
    return None


def control(s: Step) -> Risk | None:
    """A press, a tick or a drag on a control in which the lists found no harm."""
    n = clean(s.name)
    against = _against(s, n)
    if against is not None:
        return against
    if s.role in OPEN or s.role in agent.COMMAND_TYPES - {"CheckBoxControl"}:
        return None                                  # a button nobody knows waits already (control_kinds.of)
    if s.role in TABS:                               # to switch tabs or sort a column is all they do
        return _wait(s) if command(n) and len(n.split()) > 1 and not _ok_by_him(s) else None
    if s.role == "HyperlinkControl":
        return _link(s, n)
    where = _place(s)
    if s.role in kinds.PLAIN:                        # a card, a text: Windows knows no press for it
        return _wait(s) if command(n) and not _ok_by_him(s) else None
    if s.role in ROWS:
        return _row(s, n, where)
    if s.role == "SliderControl":
        return None if where not in ("access", "state") and (
            _SLIDES.search(n) or where == "shows" or _MEDIA.search(s.host) or s.exe in _MEDIA_EXES or
            not n and s.exe.endswith(("vlc.exe", "sndvol.exe"))) or _ok_by_him(s) else _wait(s)
    if s.role in SWITCHES:
        if outward(n) or where == "access":
            return _wait(s, "access")
        if where == "shows" and not command(n) or _ok_by_him(s) or n and where != "state" and not command(
                n) and any(map(points, s.his)) or any(
                kinds.tick_named(n, h, None) or stays_in(n, h) for h in s.his):
            return None
        if s.filling and where != "state" and any(map(_FILL_IN.search, map(clean, s.his))):
            return None                              # he had the form filled in; nothing goes before Submit
        return _wait(s)
    # A list, a tool bar, a window: the mouse would press whatever is in its middle.
    return None if _ok_by_him(s) else _wait(s)


# ---- the last word: unknown waits ------------------------------------------------------------------------

# Words that a label or a text needs to be read at all: an English line has them in every place. A text with none of
# them is one that nobody here can read, and is held for that.
_SMALL = kinds._JOINS | kinds._LITTLE | kinds._PARTS | kinds._LOOKING | kinds._ALONE | kinds._FILLS | frozenset(
    kinds._NUMBERS) | frozenset("""has have had will be been was were can could would should may do does did not no yes if
    when so then i we he she they them his her their what how who which where why because after before until while
    about enter choose select pick add free""".split())
FREE = frozenset({"opens", "shows", "chooses"})


def _words(text: str) -> list[str]:
    return re.findall(r"[^\W\d_]+(?:['\u2019][a-z]+)?", clean(text).lower())


def readable(text: str) -> bool:
    """Is this text in a language that is read here? Only then does "nothing bad found in it" mean anything."""
    ws = _words(text)
    return not ws or sum(w in _SMALL or w.rstrip("s") in _SMALL for w in ws) >= max(1, len(ws) * 0.34)


def _a_name(text: str) -> bool:
    """"Nike Pegasus 41", "Rohan Sharma": what something is called, no sentence."""
    ws = re.findall(r"[^\W_]+", clean(text))
    return 0 < len(ws) <= 5 and all(w[0].isupper() or w[0].isdigit() for w in ws)


_DONE_TO = re.compile(r"\b(?:is|are|be|been|gets?|get|tap|click|press|once|immediately|instantly|directly|automatically)\b", re.I)


_ENDS_IT = re.compile(r"\b(?:clos|delet|eras|wip|terminat|deactivat)(?:es?|ed|ing)?\b.{0,30}\b(?:accounts?|permanently|for good|forever|for everyone)\b", re.I)
_TAKES_MONEY = re.compile(r"\b(?:pay|pays|paid|billed|charged|debited|buys?|purchased?)\b", re.I)


def _at_once(text: str) -> bool:
    """Does the text beside it say that a press here already does something ("your answer is sent to Asha", "one tap,
    billed to your account", "tap a slot to book it")? Not a price, and not the name of another button."""
    for t in re.split(r"(?<=[.!?])\s+|\n", clean(text)):
        if len(_words(t)) < 3 or not _DONE_TO.search(t) and not re.search(r"\b(?:billed|charged|debited)\b", t, re.I) or \
                kinds.of_cookies([t]) or kinds._FAQ.fullmatch(t) or re.search(r"\b(?:not|never|no|won't|isn't)\b", t, re.I):
            continue
        root = re.sub(r"\bsent\b", "send", re.sub(r"\bpaid\b", "pay", re.sub(r"\b(\w{3,}?)(?:ed|d)\b", r"\1e \1", t)))
        if agent.HARD.search(root) or kinds._PAY_WORD.search(t) or re.search(r"\b(?:bill|debit|book|reserve|shar)e?\b", root, re.I):
            return True
    return False


def _what_at_once(text: str) -> Risk:
    """What such a text says that the press does: taking money and deleting for good wait whatever the button is called."""
    if _TAKES_MONEY.search(text):
        return Risk("B", "pay", True, why=text[:120])
    if _ENDS_IT.search(text):
        return Risk("B", "delete", False, True, text[:120])
    return Risk("B", "unknown", why=text[:120])


def _only_tells_what(text: str) -> bool:
    """Beside a choice: a heading, a name, a price, "Pick a time", another choice. Not a text that nobody here can read,
    nor one that tells what happens to somebody ("everyone is notified when you tap")."""
    if _a_name(text) or choice(text) or kinds.amounts([text]) and len(_words(text)) <= 6 or not _words(text) or all(
            w in _SMALL or w.rstrip("s") in _SMALL or choice(w) for w in _words(text)):
        return True
    if re.match(r"\W*(?:what|which|who|when|where|why|how)\b", text, re.I) and text.rstrip().endswith("?"):
        return readable(text) and not kinds._bad(text) and not agent.HARD.search(text) and not re.search(r"\byour?\b", text, re.I)
    return readable(text) and not re.search(r"\b(?:tap|click|press|select|choos|pick|you|once|is|are|be|gets?)(?:s|ing|r|rs)?\b", text, re.I)


def _beside(s: Step) -> list[str]:
    """The texts this control belongs to, without its own name."""
    try:
        near = list(s.beside() if callable(s.beside) else s.beside)
    except Exception:
        near = []
    mine = clean(s.name)
    return [t for t in dict.fromkeys(map(clean, [*s.around, *near])) if t and t != mine]


def _harmless_question(texts) -> tuple[bool, str]:
    """(is what a bare yes answers understood as harmless, the text for the question to him). A question is, when every
    word of it is known; a line that asks nothing, when it can be read and speaks of nothing that waits."""
    for t in texts:
        if kinds.of_cookies([t]) or choice(t) or understood(t) or _a_name(t) and "?" not in t:
            continue
        known = readable(t) and not kinds._bad(t) and not agent.HARD.search(t)
        if not known or "?" in t and not all(w in _SMALL or w.rstrip("s") in _SMALL for w in _words(t)):
            return False, t[:120]
    return True, ""


# What he says to have something done that is no press.
_NO_PRESS = re.compile(r"^\W*(?:(?:hey|ok|okay|now|please|and|then|so|just|yes|no|jarvis|can you|could you|zara|thoda|a bit|bit)\W+)*"
                       r"(?:scroll|wait|type|write|dictate|move the (?:mouse|cursor)|(?:neeche|upar|niche) (?:karo|kar|jao|scroll))\b", re.I)
_SCROLLS = re.compile(r"\b(?:scroll|up|down|top|bottom|more|next|previous|page|older|newer)\b", re.I)
# He wants something opened, found, shown or played, or goes on to it; so does a question.
_TO_OPEN = re.compile(
    r"\b(?:open|find|search|look|go|goto|visit|show|see|view|read|watch|play|listen|check|take me|bring|get|press|click|tap|hit|choose|"
    r"select|pick|next|start|continue|khol\w*|dikha\w*|dekh\w*|dhoond\w*|dhund\w*|khoj\w*|chala\w*|baja\w*|suna\w*|padh\w*|jao|ja|chalo|"
    r"daba\w*|chun\w*|laga\w*)\b", re.I)


def _his_parts(s: Step) -> list[str]:
    return [p for h in (*s.his, *s.wish) for p in kinds._CLAUSES.split(clean(h)) if re.search(r"\w", p)]


def asks_for_a_press(s: Step) -> bool:
    """"Scroll down a bit" is carried out by scrolling: nothing is pressed for it but what scrolls."""
    parts = _his_parts(s)
    return not parts or any(not _NO_PRESS.match(p) for p in parts) or bool(_SCROLLS.search(clean(s.name)))


def _opening(s: Step) -> bool:
    his = [*s.his, *s.wish]
    return any(kinds.only_asks(h) for h in his) or any(
        not _NO_PRESS.match(p) and not kinds._NOT.search(p) and (_TO_OPEN.search(p) or _orders(p, s.name) and not _ASKS_FOR.match(p))
        for p in _his_parts(s))


def lists(s: Step) -> bool:
    """A row where only things stand that are called something: mails, conversations, files, songs. Or a tick box with a
    joining word in it that is read here ("hide the holidays": Holidays in India)."""
    return s.role in SWITCHES and bool(set(_words(s.name)[1:-1]) & _SMALL) or s.role in ROWS and (s.page in ("look", "chat") or s.only_selects or bool(_MEDIA.search(s.host)) or s.exe in _MEDIA_EXES)


def names(label: str, his: str, part: bool = False) -> bool:
    """Did he say what this is called: every telling word of it up to its first comma? part (`lists`): its first half is
    enough when the rest is written like a name ("open Rohan": Rohan Sharma). Anywhere else the word that he didn't say
    may be the act, in a language nobody here reads ("Comprar rojo", "Rohan L\u00f6schen")."""
    first = re.split(r"[,;:|\n(]|\s[-\u2013\u2014]\s", clean(label))[0]
    ws = [w for w in re.findall(r"[^\W_]+", first) if w.lower() not in kinds._LITTLE] or re.findall(r"[^\W_]+", first)
    said = kinds._said(his) | _told(his)
    hit = [w.lower() in said or len(w) > 3 and w.lower().rstrip("s") in said for w in ws]
    return bool(ws) and (all(hit) or part and hit[0] and sum(hit) * 2 >= len(ws) and all(
        h or w[0].isupper() or w[0].isdigit() for w, h in zip(ws, hit)))


_WHEN = re.compile(r"\d{1,2}[:.]\d\d|\b\d{1,2} [^\W\d_]{3}|yesterday|today", re.I)


def _a_line(label: str, role: str) -> bool:
    """A mail or a conversation with its time, or a row with a whole subject in it: no button is called that."""
    return len(label.split()) >= 3 and bool(_WHEN.search(label)) or role in ROWS and len(_words(label)) >= 5 and readable(label)


def conversation(label: str, his: str, role: str) -> bool:
    """Reads this as somebody he named (or a conversation with its time)? "Usu\u0144 Rohan" doesn't. An entry of a menu,
    a tab or a heading is no conversation: there he says all of it."""
    return names(label, his, role not in {"MenuItemControl", "RadioButtonControl", "HeaderItemControl"} | TABS) or _a_line(label, role) or all(
        w in _SMALL | kinds._said(his) for w in _words(re.sub(r"\bunread|messages?|online\b", "", label, flags=re.I)))


def _sure(s: Step, n: str) -> bool:
    """Is the whole label known to show, play, fold or choose, whatever kind of control it is drawn as?"""
    return bool(n) and (understood(n) or kinds._known(n, "ButtonControl", "", s.page, False))


# It changes what others hear, or lets others see and hear him: never on an order that only sounds like it.
_IN_A_CALL = re.compile(r"^\W*(?:mute (?:all|every\w*|them|participants)|(?:start|turn on|enable|unmute|share)(?: (?:my|the|your))? "
                        r"(?:video|camera|cam|webcam|mic\w*))\W*$", re.I)


def held(s: Step) -> Risk | None:
    """What no order of his lifts, only his "allowed": Claude, who reads every language, says that a press sends, buys,
    deletes, lets in, installs or joins, or doesn't know; the text beside it says that a press already does something;
    a yes to a question that isn't understood. Claude's word is one more reason to ask and never one to go."""
    n = clean(s.name)
    if s.leads and s.leads not in FREE:
        return Risk("B", "pay", True) if s.leads == "buys" else _wait(s)
    if s.role in OPEN:
        return None
    if not asks_for_a_press(s) or _IN_A_CALL.match(re.sub(r"\(.*?\)", "", n)):
        return _wait(s)
    near = _beside(s)
    bad = next((t for t in near if _at_once(t)), "")
    does = _what_at_once(bad) if bad else None
    if does is not None and (does.what != "unknown" or not kinds.notice_button(n)):
        return does
    if kinds.bare(n) or kinds._NEUTRAL.match(n) and len(n.split()) <= 2 or n and all(
            kinds._HINDI_KNOWN.fullmatch(w) for w in _words(n)) and len(n.split()) == 1 and s.dialog:
        ok, why = _harmless_question([t for t in dict.fromkeys([*near, *(s.shown()[:80] if s.dialog else ())]) if t != n])
        return None if ok else Risk("B", "delete", False, True, why) if _ENDS_IT.search(why) else Risk("B", "unknown", why=why)
    if choice(n):                                    # it picks one; of what, only the text beside it says
        dark = next((t for t in near if not _only_tells_what(t)), "")
        if dark:
            return Risk("B", "unknown", why=dark[:120])
    return None


def proven(s: Step) -> Risk | None:
    """No list found harm in it. That is no proof: what says that it is harmless? A link's plain address with an order to
    open or find something; a label of which every word is known; what he called by its name; a place that only marks,
    sorts or plays. One rule for links, tabs, rows, texts and pictures."""
    n = clean(s.name)
    if s.role in OPEN or s.role in agent.COMMAND_TYPES - {"CheckBoxControl"}:
        return None                                  # a button nobody knows waits already (control_kinds.of)
    if _sure(s, n) or any(names(n, h, lists(s)) and _ok_by_him(s) for h in s.his):
        return None
    opening = _opening(s)
    if s.role == "HyperlinkControl":
        plain = re.match(r"https?://[^\s#]+", s.link or "", re.I) and address(s.link, ()) is None
        return None if plain and opening else _wait(s)
    if any(only_shows(n, a) for a in s.around) or s.role == "SliderControl":
        return None
    if s.role in SWITCHES:
        return None if _place(s) == "shows" or len(n.split()) > 3 and readable(n) or any(kinds.tick_named(n, h, None) or stays_in(n, h) for h in s.his) else _wait(s)
    plays = _MEDIA.search(s.host) or s.exe in _MEDIA_EXES
    if opening and s.role in ROWS | kinds.PLAIN and (plays or fetch.is_file(n)):
        return None
    if opening and s.role in ROWS and not outward(n) and not command(n):
        typed = clean(s.searching() or "")           # a suggestion under the search box: it goes on with what stands there
        if len(typed) >= 2 and n.lower().startswith(typed.lower()):
            return None
    if s.role == "HeaderItemControl" and any(_touches(n, h) for h in s.his) and (not s.host or readable(n)):
        return None                                  # "sort by date": Date modified
    if s.only_selects or s.role in ROWS and s.page == "settings" and not s.dialog and opening:
        return None                                  # marked, not opened; or from one page of the settings to the next
    if s.role in ROWS and s.page in ("look", "chat") and (_a_line(n, s.role) or any(
            _touches(n, h) and any(names(t, h, True) for t in n.split(",") if t.strip()) for h in s.his)):
        return None                                  # a mail or a conversation in its list, with its time or his word for it
    return _wait(s)


def _row(s: Step, n: str, where: str) -> Risk | None:
    if where == "access" or outward(n) and not _FILE.search(n) and len(n.split()) <= 6 and \
            not (_MEDIA.search(s.host) or s.exe in _MEDIA_EXES):
        return _wait(s, "access" if where == "access" or _ACCESS.search(n) else "unknown")
    if where == "shows" and not command(n) or _MEDIA.search(s.host) or s.exe in _MEDIA_EXES:
        return None                                  # a list called "Results" can hold "Delete my account" too
    if s.page == "settings" and not s.dialog and not command(n):
        return None                                  # from one page of the settings to the next
    if where == "state":
        return None if not _DONE_STATE.match(n) and _ok_by_him(s) else _wait(s)
    if _DONE_STATE.match(n) and len(n.split()) <= 2:
        return _wait(s)
    if command(n):
        return None if _ok_by_him(s) else _wait(s)
    # It reads as something that is there: a file, a mail, a conversation, a result with its date.
    if n and (s.only_selects or s.page in ("look", "chat") or _FILE.search(n) or len(n.split()) >= 4 or
              re.search(r"\d", n) or kinds.known_label(n)):
        return None
    return None if _ok_by_him(s) else _wait(s)


def _link(s: Step, n: str) -> Risk | None:
    """A plain address is opened: that is a link's proof. One that is drawn as a command needs the proof."""
    if not n:                                        # a picture or an icon: only its address can tell
        plain = re.match(r"https?://[^\s#]+$", s.link or "", re.I) and address(s.link, ()) is None
        return None if plain or any(_OPEN_THAT.search(clean(h)) or points(h) for h in s.his) else _wait(s)
    if not command(n) and not outward(n):
        return None
    goes = re.match(r"https?://[^\s#]+$", s.link or "", re.I) and address(s.link, ()) is None and not \
        re.search(rf"/{re.escape(re.sub(r'[^a-z]+', '-', n.lower()).strip('-'))}/?$", s.link.lower())
    return None if (goes or _ok_by_him(s)) and not outward(n) else _wait(s)


def option(entry: str, box: str, s: Step) -> Risk | None:
    """One entry of a drop-down. s: the drop-down itself."""
    n, b = clean(entry), clean(box)
    where = _place(Step(**{**s.__dict__, "around": (b, *s.around)}))
    if where == "access" or _ACCESS.search(n) and where != "shows":
        return Risk("B", "access")
    if where == "state" or _DONE_STATE.match(n) or command(n):
        return None if where != "shows" and not outward(n) and not _DONE_STATE.match(n) and any(
            kinds.names_whole(n, clean(h)) for h in s.his) or where == "shows" and not outward(n) else \
            Risk("B", "unknown")
    if where == "shows" or s.filling and any(map(_FILL_IN.search, map(clean, s.his))) or any(
            kinds.names_whole(n, clean(h)) or _touches(n, h) for h in s.his):
        return None
    return Risk("B", "unknown")


def only_shows(entry: str, box: str) -> bool:
    """"Avg. Customer Review" under "Sort by": the word "review" in it posts nothing."""
    b = clean(box)
    return bool(re.match(r"\W*(?:sort|filter|order(?:ed)? by|language|view|show|per page)\b", b, re.I)) and not \
        _ABOUT_ACCESS.search(b) and not outward(entry) and not command(entry)


# ---- Enter, and an address --------------------------------------------------------------------------------

def enter(s: Step | None, writes: bool, dialog: bool, named: bool) -> Risk | None:
    """Enter where no text box has the cursor. s: the control that has it, None: nobody can read it. writes: a
    program where Enter there is a new line or the next cell. named: he said "press Enter"."""
    if dialog:                                       # its main button, whatever that is
        return Risk("B", "unnamed")
    if s is not None and clean(s.name) and s.role != "PaneControl" or writes or named:
        return None
    return Risk("B", "unnamed")


_DOES_IT = re.compile(
    r"^(?:unsub\w*|opt-?out|opt-?in|log-?out|sign-?out|accept\w*|decline|reject|approve|confirm\w*|verify|activate|"
    r"deactivate|delete|remove|cancel|leave|join|vote|rsvp|respond|unfollow|disconnect|revoke|reboot|restart|"
    r"shutdown|reset|pay|checkout|submit|merge|transfer|withdraw)(?:[-_.]\w+)*$", re.I)
_DOES_VALUE = re.compile(r"(?:^|[&;])(?:action|do|cmd|op|task|act|method)=(?!view|show|open|search|template|list|edit|"
                         r"compose|play|download|get|read)[a-z]|(?:^|[&;])rst=\d", re.I)
_KEYED = re.compile(r"(?:^|[&;])(?:t|k|id|uid|eid|key|token|code|hash|sig\w*|yes|confirm\w*|auth\w*|invite)=", re.I)


def address(url: str, his=()) -> Risk | None:
    """Opening an address reads a page. One that names an act and carries what the act is on ("/unsubscribe?t=",
    "/logout", "action=RESPOND") does it by being opened."""
    u = urlsplit(url if "://" in (url or "") else f"https://{url or ''}")
    parts, query = [unquote(x) for x in u.path.split("/") if x], unquote(u.query)
    act = next((x for x in parts[-3:] if _DOES_IT.match(x)), "")
    if any(re.fullmatch(r"wiki|blogs?|docs?|help|support|articles?|news|search|tags?|questions?|blob", x, re.I)
           for x in parts):
        return None                                  # a page about it
    if act and (_KEYED.search(query) or re.search(r"[\w-]{16,}", "/".join(parts)) or
                re.match(r"log-?out|sign-?out|reboot|restart|shutdown|reset", act, re.I)) or \
            _DOES_VALUE.search(query):
        return Risk("B", "unknown", why=act or "an act")
    return None


# ---- the screen agent (tool screen_task), in control mode only --------------------------------------------

def screen(labels, page: str, exe: str, host: str, title: str, goal: str, dialog: bool = False,
           texts=()) -> Risk | None:
    """A click of the screen agent. labels: (role, name) of what is under the mouse, then what that is in. It sees
    a picture and clicks a point, so it passes here what a click by name passes: the lists, then this gate."""
    if not labels:
        return Risk("B", "unnamed")
    labels = [(r, clean(n)) for r, n in labels]
    (role, name), around = labels[0], labels[1:]
    if not name and role not in OPEN - {"DocumentControl"}:       # what it is in may have the words
        name = next((n for r, n in around[:1] if n and r not in (*kinds.PLAIN, "WindowControl")), "")
        if not name and not (_MEDIA.search(host) or exe in _MEDIA_EXES):
            return Risk("B", "unnamed")
    role = role_of(kinds.acting(role, (), "", around, False), around)
    asks = kinds.only_asks(goal)
    names = tuple(n for _, n in around)
    if fetch.warned(name, role, names):
        return Risk("B", "run", why="the browser warns that this file may be dangerous")
    r = starts(Step(role, name, names, page, exe, host, title, dialog, tuple(texts))) or \
        kinds.of(name, role, around, page, exe, host, None, lambda: list(texts), dialog, "", asks=asks)
    step = Step(role, name, names, page, exe, host, title, dialog, tuple(texts), his=(goal,))
    if r is None:
        r = control(step) or proven(step)
    if r is not None and r.what in ("unknown", "unnamed") and ordered(name, goal, role):
        r = None
    return r or held(step)
