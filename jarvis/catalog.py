"""Every command Jarvis knows, in one place (design note: "add a hey jarvis,
tell me all commands which opens a local html showing the list of all commands properly
segregated by buckets ... be very thorough but also very clean, also give an option to
just show me say spotify related commands, or ai agents related commands").

This module is the single source of truth for the "tell me all commands" page
(`jarvis.commands_page` renders it). It holds:
- BUCKETS: the page's sections, in order;
- BASE: entries for every action tools.py, commands.py, the Guardian / Equity /
  Orchestrator links and Second Brain already have;
- FEATURE_MODULES: the newer feature modules (one constant, also used by the app's
  router). Each exports `ACTIONS` and `COMMANDS`; their entries are merged here at run
  time. A module that is missing or broken is skipped.

An entry: {"bucket", "action", "title", "say": [example phrases], "does": one plain line,
"notes": [small tags]}. "title" is optional (feature modules don't give one).
tests/test_catalog.py checks that every tool and internal action has an entry: a new
action without one fails it.

No em dash anywhere (rule: the owner bans it), plain short words.
"""
from __future__ import annotations

import importlib
import logging
import re

from . import whichbrowser

log = logging.getLogger("jarvis.catalog")

# ---- buckets ---------------------------------------------------------------------------

BUCKETS: list[tuple[str, str, str]] = [
    ("music", "Music (Spotify)", "Songs, artists, playlists and Spotify's own controls."),
    ("videos", "Videos (YouTube, Netflix, Prime Video, JioHotstar, Apple TV, VLC)",
     "Find, play and control videos in Brave, the Apple TV app and the video player."),
    ("web", "Web and browser", "Searches, websites, AI chats and Brave's tabs."),
    ("apps", "Apps, windows and screens",
     "Open apps, move windows between screens, and things done on screen."),
    ("pc", "PC controls (sound, Wi-Fi, brightness, Bluetooth, lock, clipboard, screenshots, "
           "files)", "The PC itself: sound, output device, internet, screens, files."),
    ("chats", "Chats and dictation (WhatsApp, Wispr Flow)",
     "Open chats, send a message after your OK, dictate with Wispr Flow."),
    ("email", "Email (drafts only)", "Emails are written for you. You always press Send."),
    ("agents", "AI agents (Outlook and Tasks Guardian, Equity Intelligence, Orchestrator, "
               "Second Brain)", "The agents you built, asked and steered by voice."),
    ("timers", "Timers and routines", "Timers, reminders on this PC and your routines."),
    ("reading", "Summaries and reading", "Summaries of pages, videos and documents."),
    ("memory", "Memory and history", "What Jarvis remembers, and what you did before."),
    ("phone", "Phone", "Jarvis from your phone (Telegram), and phone scenes like popcorn."),
    ("meetings", "Meetings", "Join and handle meetings."),
    ("safety", "Safety and control",
     "Stopping Jarvis, giving your OK, and what is never done by voice."),
    ("jarvis", "Jarvis itself", "Costs, credit, looks, defaults and help."),
]
BUCKET_IDS = tuple(b[0] for b in BUCKETS)
_ORDER = {b: i for i, b in enumerate(BUCKET_IDS)}

# ---- the newer feature modules ---------------------------------------------------------

# module -> the actions it owns. The router in app.py walks these modules (match / plan);
# the catalog merges their COMMANDS. One constant for both, so a new module is added once.
FEATURE_MODULES: dict[str, frozenset] = {
    "jarvis.timers": frozenset({"timer"}),
    "jarvis.routines": frozenset({"routine", "away"}),
    "jarvis.summarize": frozenset({"summarize"}),
    "jarvis.askpage": frozenset({"ask_page"}),
    "jarvis.calevent": frozenset({"calendar_event"}),
    "jarvis.applications": frozenset({"applications"}),
    "jarvis.callmute": frozenset({"call_mute"}),
    "jarvis.pagewatch": frozenset({"page_watch"}),
    "jarvis.pricealert": frozenset({"price_alert"}),
    "jarvis.brief": frozenset({"brief", "what_can_i_say"}),
    "jarvis.fastlane": frozenset({"fast_media"}),
    "jarvis.labels": frozenset({"labels"}),
    "jarvis.typer": frozenset({"type_text"}),
    "jarvis.passwords": frozenset({"password"}),
    "jarvis.meeting": frozenset({"join_meeting"}),
    "jarvis.mediaextra": frozenset({"song_id", "later", "like", "continue_watching"}),
    "jarvis.history": frozenset({"recall", "memory_about"}),
    "jarvis.pccontrol": frozenset({"brightness", "monitor_input", "headphones", "lock_pc",
                                   "clipboard_back", "screenshot", "find_file"}),
    "jarvis.phoneir": frozenset({"phone_scene"}),
    "jarvis.stage": frozenset({"move_windows",
                               "half_windows"}),
    "jarvis.whenends": frozenset({"ends_off"}),
    "jarvis.telegram_link": frozenset({"telegram"}),
    "jarvis.commands_page": frozenset({"commands_page"}),
    "jarvis.streaming_flow": frozenset({"streaming"}),
    "jarvis.profiles": frozenset({"stream_profile"}),
    "jarvis.appletv": frozenset({"appletv"}),
    "jarvis.scroll": frozenset({"scroll"}),
    "jarvis.wincontrol": frozenset({"tab_switch", "close_thing", "press_key"}),
    "jarvis.hearing": frozenset({"hearing"}),
    "jarvis.handy": frozenset({"handy"}),
    "jarvis.chats": frozenset({"chats"}),
    "jarvis.usefolder": frozenset({"dialog_folder"}),
    "jarvis.filing": frozenset({"move_file"}),
    "jarvis.office": frozenset({"save_pdf"}),
    "jarvis.filecheck": frozenset({"check_file"}),
    "jarvis.showclaude": frozenset({"show_claude", "what_is_this"}),
    "jarvis.selected": frozenset({"rewrite_selected"}),
    "jarvis.snippets": frozenset({"snippet"}),
    "jarvis.promises": frozenset({"promises"}),
    "jarvis.downloads_watch": frozenset({"download_watch"}),
}

# Actions that are not commands he says: the model's "not for me" and its question back.
# They have no card (tests/test_catalog.py excludes exactly these).
PLUMBING = frozenset({
    "ignore",   # the words were not a request: Jarvis does nothing
    "ask",      # Jarvis asks back when a request is vague (shown as a note on the cards)
})

# ---- note tags (kept short and the same everywhere) ------------------------------------

FIXED = "fixed phrase"                 # commands.py's always-on rules: no AI needed
ALLOWED = "needs 'allowed, allowed'"
ALLOWED_SOME = "some need 'allowed, allowed'"
HINDI = "Hindi works"
SB_RUNS = "only when Second Brain runs"
SB_SAY = "say 'second brain'"
DRAFT = "drafts only, you press Send"
BOX = "box only, never read aloud"
READ_ONLY = "read-only"
NEVER_SENDS = "never sends anything"
ASKS = "asks back when vague"
SCREEN_N = "add 'on screen 2' for another screen"
FULL = "goes full screen"
ON_SCREEN = "done on screen, step by step"
TERMINATE = "'terminate' stops it"
REMEMBERED = "remembered"
NO_ADVICE = "never buy or sell advice"

LEGEND: list[tuple[str, str]] = [
    (FIXED, "Instant, no AI needed. Works during games and when Claude is out of credit."),
    (ALLOWED, "Jarvis shows what it will do and waits. Say 'allowed, allowed' (or put it in "
              "the command itself)."),
    (HINDI, "Hinglish works too."),
    (ON_SCREEN, "Jarvis looks at the window and clicks for you. 'Terminate' or your own "
                "click stops it."),
]

# ---- the entries -----------------------------------------------------------------------


def _e(bucket: str, action: str, title: str, say: list[str], does: str,
       notes: list[str] | None = None) -> dict:
    return {"bucket": bucket, "action": action, "title": title, "say": list(say),
            "does": does, "notes": list(notes or [])}


BASE: list[dict] = [
    # ---- music --------------------------------------------------------------------
    _e("music", "spotify_play", "Play a song, artist or playlist",
       ["play Kesariya", "play Arijit Singh on Spotify", "arijit ke gaane bajao",
        "play my liked songs", "play Fred again's top 10 songs", "play some lofi for studying"],
       "Plays it on Spotify: a song, an artist, an album, a playlist or a mood.",
       [HINDI]),
    _e("music", "spotify_resume", "Carry on with Spotify",
       ["play Spotify", "open Spotify and play", "start the music"],
       "Opens Spotify and plays from where it left off."),
    _e("music", "playlist_song", "A song from your Liked Songs or a playlist",
       ["play Echo from my liked songs", "play Kesariya from my Hindi playlist",
        "play Namastute from my Road Trip playlist", "Hindi playlist se Kesariya chala do"],
       "Searches inside that list only and plays the song. It never searches all of "
       "Spotify. Say \"playlist\" for a list Jarvis doesn't know by name.", [HINDI]),
    _e("music", "pick_song", "A song by its place in the list",
       ["play the third song on this list", "play the fifth song", "play song number 2"],
       "Plays that row of the song list showing in Spotify."),
    _e("music", "media", "Pause, skip and go back",
       ["pause Spotify", "resume Spotify", "next song", "previous song", "skip this track"],
       "Pauses, plays or skips exactly in Spotify."),
    _e("music", "app_control", "Shuffle and repeat",
       ["put Spotify on shuffle", "repeat this song", "turn off shuffle"],
       "Uses Spotify's own controls."),
    _e("music", "volume", "Spotify's own volume",
       ["turn Spotify to 30", "Spotify volume down", "turn the music up"],
       "Moves Spotify's own volume slider, not the PC's."),

    # ---- videos -------------------------------------------------------------------
    _e("videos", "youtube_play", "Play a YouTube video",
       ["play lofi on YouTube", "show me the Avengers trailer",
        "play the newest MKBHD video", "play Interstellar trailer on screen 1"],
       "Finds the best match on YouTube and plays it in Brave.",
       [FULL, SCREEN_N, HINDI]),
    _e("videos", "video", "A video you already had open",
       ["play the Sidemen video I was watching", "continue the cooking video",
        "play a video"],
       "Plays a matching video already open in Brave first, else finds it on YouTube.",
       [ASKS]),
    _e("videos", "youtube_search", "Search YouTube",
       ["search YouTube for cold coffee recipe", "find Dhruv Rathee videos on YouTube",
        "change the search to vegan recipes"],
       "Shows YouTube's results in Brave, nothing plays."),
    _e("videos", "youtube_open", "Open a YouTube channel",
       ["open Think School on YouTube", "open MrBeast on YouTube"],
       "Opens that channel's videos page (your subscriptions first), else the search."),
    _e("videos", "pick_video", "A video by its place",
       ["play the third video on this list",
        "open Think School on YouTube and play the second video",
        "play the second YouTube tab"],
       "Counts the videos on the list in front (or your open tabs) and plays that one."),
    _e("videos", "netflix_open", "Watch on Netflix",
       ["watch Dark on Netflix", "play Stranger Things on Netflix",
        "put on Money Heist on Netflix"],
       "Finds the show on Netflix in Brave and starts it.",
       [FULL, ASKS]),
    _e("videos", "next_episode", "Next episode",
       ["play the next episode", "next episode", "aage ka episode chalao"],
       "Netflix's next episode, or the next file after the one VLC (or Jarvis) last played.",
       [HINDI]),
    _e("videos", "media", "Play and pause videos",
       ["pause the video", "play Netflix", "resume YouTube", "pause VLC",
        "play what's on my screen"],
       "Plays or pauses exactly that app and brings the video up on screen."),
    _e("videos", "app_control", "Video controls",
       ["make it full screen", "turn on captions", "skip 30 seconds", "go back 10 seconds",
        "speed it up", "skip intro", "theatre mode", "next video"],
       "Uses the player's own keys in YouTube, Netflix or VLC."),
    _e("videos", "open_place", "A video file from your drives",
       ["open Modern Family season 2 episode 5", "play Interstellar from my drives"],
       "Finds the file on your drives and plays it in VLC.",
       [FULL]),
    _e("videos", "screen_task", "Settings inside the player",
       ["skip the ad", "change Netflix's audio to Hindi", "set YouTube quality to 1080p",
        "turn on English subtitles in VLC"],
       "Opens the player's menu and picks it for you.",
       [ON_SCREEN, TERMINATE]),

    # ---- web ----------------------------------------------------------------------
    _e("web", "web_search", "Search the web",
       ["search best biryani near me", "who won the IPL last year",
        "search Amazon for a laptop stand", "search Flipkart for running shoes",
        "look up the Behance page for Pentagram"],
       "Google (or your default search), or that site's own search, in Brave.",
       ["shows results only, never buys"]),
    _e("web", "open_app", "Open a website",
       ["open ChatGPT", "open Behance", "open my tasks", "open YouTube", "open Amazon"],
       "Opens it in Brave, or switches to its tab when it is already open.",
       [SCREEN_N]),
    _e("web", "ai_ask", "Ask an AI chat",
       ["ask ChatGPT to draft an email to my professor that I missed the quiz",
        "ask Claude what a DCF is", "ask Perplexity for the best laptops under 80k"],
       "Opens the AI chat in Brave with your question already sent."),
    _e("web", "app_control", "Brave's tabs and pages",
       ["next tab", "go to the second tab", "reopen the tab I closed", "zoom in",
        "reload the page", "go back a page"],
       "Uses Brave's own keys."),
    _e("web", "browser", "Any open Brave tab, by what it shows",
       ["go to the tab with the cricket score", "reload the YouTube tab",
        "close the ChatGPT tab", "open reddit.com in this tab",
        "open the Think School tab full screen", "open a new tab with Google Maps"],
       "Claude sees every open Brave tab and picks the one you mean: shows it, reloads it, "
       "makes it full screen, sends it to a page, or closes it after your OK.",
       ["closing needs 'allowed, allowed'"]),
    _e("web", "screen_task", "Likes, subscribes and closing tabs",
       ["like this video", "subscribe to this channel", "add this to Watch Later",
        "close this tab"],
       "Clicks it on the page after your OK.",
       [ALLOWED, ON_SCREEN]),

    # ---- apps, windows and screens ------------------------------------------------
    _e("apps", "open_app", "Open an app",
       ["open calculator", "open File Explorer", "open VLC", "open Claude",
        "open Spotify on screen 3"],
       "Opens any installed app, or brings it up when it is already running.",
       [SCREEN_N]),
    _e("apps", "window", "Move and size windows",
       ["maximize Brave", "minimize this", "bring up Spotify",
        "move Brave to my second monitor", "put VLC on the projector"],
       "Moves the window, keeping it maximized or full screen."),
    _e("apps", "window_ctl", "Any open window, by what it shows",
       ["bring up the Excel window with my budget", "minimize the Notepad window",
        "move the VLC window to screen 3", "close the Word window"],
       "Claude sees every open window and picks the one you mean: brings it up, sizes it, "
       "moves it to a screen, or closes it after your OK. Never Jarvis, File Explorer or "
       "a game.",
       ["closing needs 'allowed, allowed'", SCREEN_N]),
    _e("apps", "keys", "Press any key or shortcut",
       ["press ctrl shift t", "hit page down three times", "press escape"],
       "Presses it on the window in front, up to 10 times. Enter, Delete, Backspace, the "
       "Windows key and keys that close, save or paste are never pressed.",
       ["never while a game runs"]),
    _e("apps", "window", "Which screen is which",
       ["which monitor is which", "show me the screen numbers"],
       "Shows each screen's number for a few seconds."),
    _e("apps", "screen_task", "Anything else on screen",
       ["click Not now", "open the episodes list on Netflix",
        "sign in with my Google account", "close this window"],
       "Jarvis looks at the window and does it with the mouse, step by step.",
       [ON_SCREEN, ALLOWED_SOME, TERMINATE]),

    # ---- PC controls --------------------------------------------------------------
    _e("pc", "volume", "PC volume",
       ["volume up", "turn it down", "volume 30", "set the volume to 50",
        "change it back"],
       "Changes the PC's volume, or the app you name."),
    _e("pc", "media", "Mute",
       ["mute", "unmute"], "Mutes or unmutes the PC."),
    _e("pc", "audio_output", "Speakers or headphones",
       ["switch speaker to headphones", "change the sound to the iFi",
        "switch to speakers"],
       "Changes the sound output device."),
    _e("pc", "wifi_connect", "Wi-Fi",
       ["connect to Meera wifi", "switch my internet to Priya Nair"],
       "Joins that saved Wi-Fi network (a fresh scan first)."),
    _e("pc", "open_place", "Folders and files",
       ["open my downloads folder", "open my resume", "open the Valuation folder",
        "open my saved downloads folder"],
       "Opens a folder or file you saved a name for, or finds it on your drives."),
    _e("pc", "screen_task", "Windows settings",
       ["turn on night light", "open Bluetooth settings and turn it on"],
       "Changes an ordinary Windows setting on screen after your OK. Security settings "
       "are never changed.",
       [ALLOWED, ON_SCREEN]),

    # ---- chats and dictation ------------------------------------------------------
    _e("chats", "whatsapp_open", "Open WhatsApp or a chat",
       ["open WhatsApp", "open chat with Mom", "read my messages from Mom",
        "check my messages", "did Rohan text me", "play Mom's voice note"],
       "Opens WhatsApp Web or that person's chat for you to read.",
       [BOX, NEVER_SENDS]),
    _e("chats", "screen_task", "Send a chat message",
       ["send hi to Priya on WhatsApp", "message Rohan on Telegram that I'm late",
        "send I'm on my way to Mom, allowed allowed"],
       "Types exactly your words to that person and sends after your OK. WhatsApp, "
       "Instagram, Telegram, Discord, Slack, Teams.",
       [ALLOWED, ON_SCREEN]),
    _e("chats", "dictate", "Dictate with Wispr Flow",
       ["open Wispr Flow", "let me dictate", "type what I say", "start Wispr"],
       "Starts Wispr Flow hands-free, stops when you go quiet, copies the text. In a chat "
       "box it asks before pressing Enter once.",
       [ALLOWED]),

    # ---- email --------------------------------------------------------------------
    _e("email", "email_draft", "Write an email",
       ["email Rohan that I'm running late",
        "send a mail to my professor saying I'll miss class",
        "draft an email to the placement team asking for the schedule"],
       "Writes it in a compose window in your default mail (Gmail or Outlook).",
       [DRAFT]),
    _e("email", "open_app", "Open your mail",
       ["open my email", "open Gmail", "open Outlook"],
       "Opens your default mailbox in Brave."),
    _e("email", "ai_ask", "Ask an AI to write it",
       ["ask ChatGPT to draft an email to my landlord about the deposit"],
       "Opens the AI chat with the request sent; you copy what you like.",
       [DRAFT]),

    # ---- AI agents: the Guardian (sub-agent 01) -----------------------------------
    _e("agents", "guardian", "Guardian: what's next",
       ["what's next", "what should I do next", "what's my next task",
        "ab kya karna hai"],
       "The next block or task on your list, from the Outlook and Tasks Guardian.",
       [FIXED, READ_ONLY, BOX, HINDI]),
    _e("agents", "guardian", "Guardian: today's plate",
       ["what's on my plate today", "what's due today", "how many tasks are pending",
        "aaj kya karna hai"],
       "Today's tasks and blocks, overdue first.",
       [FIXED, READ_ONLY, BOX, HINDI]),
    _e("agents", "guardian", "Guardian: what it did",
       ["what did the Guardian do today", "Guardian status", "how's the Guardian doing"],
       "What the Guardian handled today: mail, tasks, pings.",
       [FIXED, READ_ONLY, BOX]),
    _e("agents", "add_task", "Add a task",
       ["add a task to call Vikram on Friday at 5",
        "remind me to submit the L2 form tomorrow",
        "put the bill split on my to-do list"],
       "Adds it to Google Tasks through the Guardian, which also books time for it.",
       [ALLOWED]),
    # ---- the Orchestrator (sub-agent 00) ------------------------------------------
    _e("agents", "agents", "All agents: today",
       ["what did my agents do today", "agent summary", "how are my agents doing",
        "what did the placement agent do today"],
       "One summary of every agent today, from the Orchestrator.",
       [FIXED, READ_ONLY, BOX]),
    _e("agents", "agents", "What needs you",
       ["anything I need to do", "what needs me", "what's waiting on me"],
       "The things waiting on you, most urgent first.",
       [FIXED, READ_ONLY, BOX]),
    _e("agents", "agents", "Are they running",
       ["is everything running", "are my agents running", "is the orchestrator running"],
       "Which agents are on and which are paused.",
       [FIXED, READ_ONLY, BOX]),
    # ---- Equity Intelligence (sub-agent 04) ---------------------------------------
    _e("agents", "stocks", "Equity: how your stocks did",
       ["how are my stocks", "how's the market today", "portfolio update"],
       "Each market's move and its biggest movers, at the last close.",
       [FIXED, READ_ONLY, BOX, NO_ADVICE]),
    _e("agents", "stocks", "Equity: market brief",
       ["brief me on India", "US market brief", "what's the market brief"],
       "That market's brief headline and its top stock lines.",
       [FIXED, READ_ONLY, BOX, NO_ADVICE]),
    _e("agents", "stocks", "Equity: news on a stock",
       ["any news on Nvidia", "what's happening with ITC", "how's Reliance doing"],
       "Last price, today's move and the news that matters, for names on your watch list.",
       [FIXED, READ_ONLY, BOX, NO_ADVICE]),
    # ---- Second Brain -------------------------------------------------------------
    _e("agents", "start_second_brain", "Second Brain: start",
       ["activate my second brain", "start second brain", "turn on second brain"],
       "Starts Second Brain, the side panel that watches your screen and suggests."),
    _e("agents", "stop_second_brain", "Second Brain: close",
       ["close second brain", "turn off second brain", "deactivate second brain"],
       "Closes Second Brain only. Jarvis stays on."),
    _e("agents", "second_brain_ask", "Second Brain: ask or tell",
       ["ask second brain what's wrong with this model",
        "second brain, how should I phrase this email",
        "tell second brain the WACC is 10.5 percent"],
       "Your words go to Second Brain; it answers in its own panel.",
       [SB_RUNS, SB_SAY]),
    _e("agents", "second_brain_do", "Second Brain: implement",
       ["second brain implement that", "implement the second one",
        "implement that suggestion"],
       "Second Brain carries out the suggestion card with the Implement button.",
       [SB_RUNS, ALLOWED]),
    _e("agents", "second_brain_control", "Second Brain: note this",
       ["note this", "note that the WACC is 10.5 percent", "second brain, note this",
        "make a note: call the auditor about the lease"],
       "Saves your words with what is on screen as a note.",
       ["unnamed only when Second Brain runs"]),
    _e("agents", "second_brain_control", "Second Brain: day or week in review",
       ["my day in review", "show me my week in review", "recap my day"],
       "Second Brain's review of your day or week, in its panel.",
       [SB_RUNS]),
    _e("agents", "second_brain_control", "Second Brain: model tour",
       ["start the model tour", "walk them through the model"],
       "Second Brain walks the room through the open model.",
       [SB_RUNS]),
    _e("agents", "second_brain_control", "Second Brain: presenter mode",
       ["presenter mode on", "turn off presenter mode"],
       "Turns Second Brain's presenter mode on or off.",
       [SB_RUNS]),
    _e("agents", "second_brain_control", "Second Brain: pause or resume watching",
       ["second brain, pause", "pause second brain for a bit", "second brain, resume",
        "second brain, start watching again"],
       "Stops or restarts Second Brain watching the screen.",
       [SB_RUNS, SB_SAY]),
    _e("agents", "second_brain_control", "Second Brain: search your notes",
       ["search my notes for WACC", "what have I read about DCF",
        "second brain, search for lease accounting"],
       "Searches the notes of articles you read; matches show in its panel.",
       [SB_RUNS]),
    _e("agents", "second_brain_control", "Second Brain: clear or bring back cards",
       ["second brain, clear the cards", "clear second brain", "second brain, bring them back",
        "undo second brain"],
       "Clears every card from the panel, or undoes the last clear.",
       [SB_RUNS, SB_SAY]),
    _e("agents", "second_brain_control", "Second Brain: show me or open the note",
       ["second brain, show me", "second brain, where is it", "second brain, open the note"],
       "Points at the newest suggestion on your screen, or opens the note behind it.",
       [SB_RUNS, SB_SAY]),
    # ---- Relay (the model-suggestion helper) ----------------------------------------
    _e("agents", "relay_control", "Relay: pause or resume",
       ["pause Relay", "pause the model suggestions for an hour", "pause Relay for 20 minutes",
        "resume Relay"],
       "Pauses Relay's model suggestions (for a set time, or until you resume) or turns "
       "them back on.",
       [FIXED]),
    _e("agents", "relay_control", "Relay: shut down or start",
       ["shut down Relay", "turn off the Relay chip", "start Relay"],
       "Shut down pauses Relay and closes its desk helper; start brings both back. The Relay "
       "server itself stays up, and Jarvis stays on.",
       [FIXED]),
    _e("agents", "relay_control", "Relay: is it on",
       ["is Relay on", "Relay status", "is Relay paused"],
       "Tells you if Relay is on, paused or off.",
       [FIXED, READ_ONLY, BOX]),

    # ---- memory -------------------------------------------------------------------
    _e("memory", "remember", "Remember something",
       ["remember that Mom's number is 9876543210",
        "remember my headphones are the Sound Slick",
        "remember that my valuation folder is on the E drive"],
       "Saves a fact, a contact, a place, a show or a device name for later.",
       [REMEMBERED]),
    _e("memory", "remember", "Teach a rule",
       ["from now on, play Spotify at 30 percent",
        "when I say the projector, I mean screen 3"],
       "Saves how you want something done; Jarvis follows it every time.",
       [REMEMBERED]),
    _e("memory", "forget_rule", "Forget a rule",
       ["forget that rule", "forget the rule about Spotify volume"],
       "Removes a rule you taught (the newest one, or the one you name)."),

    # ---- safety and control -------------------------------------------------------
    _e("safety", "terminate", "Stop what Jarvis is doing",
       ["terminate"],
       "Stops the command in progress at once. Your own click or key press does too.",
       ["any time"]),
    _e("safety", "allowed", "Give your OK",
       ["allowed, allowed", "send hi to Mom on WhatsApp, allowed allowed"],
       "The OK for the easier tier: chat messages, signing in with a saved account, "
       "ordinary settings, likes and follows, closing tabs, typing your words in a box. "
       "Say it as a reply within 20 seconds, or inside the command itself. One OK, one "
       "action.",
       ["anything else cancels"]),
    _e("safety", "blocked", "Never done by voice",
       ["delete this file", "buy this", "send the email", "change my password"],
       "Always refused, shown in red: deleting, money and orders, sending or posting email "
       "and public posts, passwords and security, system changes and turning off the PC.",
       ["hard tier"]),
    _e("safety", "jarvis_shutdown", "Turn Jarvis off",
       ["shut down", "stop listening", "turn yourself off", "bye Jarvis"],
       "Turns Jarvis fully off. Nothing restarts it until you start it or sign in again. "
       "It never turns off the PC.",
       [FIXED]),
    _e("safety", "wake_over_media", "Over a video or song",
       ["Hey Jarvis, pause", "Hey Jarvis, make it full screen", "Hey Jarvis, play Spotify"],
       "'Hey Jarvis' turns the playing sound down and listens. Saying nothing pauses it; "
       "anything that isn't a request brings the sound back."),
    _e("safety", "start_over", "Start over",
       ["Hey Jarvis (again, mid command)"],
       "A second 'Hey Jarvis' drops what was being heard and listens fresh."),

    # ---- Jarvis itself ------------------------------------------------------------
    _e("jarvis", "answer", "Quick questions",
       ["what time is it", "what's 15 percent of 2400", "how do you say thank you in Punjabi"],
       "A short answer in the box.",
       [BOX]),
    _e("jarvis", "steps", "Several things at once",
       ["open YouTube and play lofi, then set the volume to 30",
        "pause Spotify and open my email"],
       "Up to three actions from one request, one after the other."),
    _e("jarvis", "spend", "What the APIs cost",
       ["how much have we spent", "spending today",
        "how much did we spend on Claude this week",
        "how much have we spent in the last 50 commands", "kitna kharcha hua"],
       "The money spent on Claude and ElevenLabs, in rupees.",
       [FIXED, HINDI]),
    _e("jarvis", "credit", "Your Claude credit",
       ["my Claude credit is 87 dollars", "I topped up Claude with 20 dollars",
        "how much Claude credit is left", "Claude credit kitna hai"],
       "Sets, adds to or tells the Claude credit Jarvis keeps track of.",
       [FIXED, HINDI]),
    _e("jarvis", "api_resume", "Resume a paused API",
       ["resume Claude", "Claude is topped up", "turn ElevenLabs back on"],
       "Uses an API again after you topped it up (Jarvis pauses one that runs out).",
       [FIXED]),
    _e("jarvis", "local_progress", "How much runs locally",
       ["how much is local now", "local progress", "how much runs without Claude"],
       "How many commands Jarvis decides on this PC without Claude.",
       [FIXED]),
    _e("jarvis", "theme", "The box's look",
       ["switch theme", "use the Sui theme", "use the glass theme"],
       "Glass (light) or Sui (black with blue blocks).",
       [REMEMBERED]),
    _e("jarvis", "set_default", "Default apps",
       ["make Outlook my default for email", "use Claude instead of ChatGPT from now on",
        "set my search engine to Bing"],
       "Changes which app Jarvis uses for email, AI chat or search.",
       [REMEMBERED]),
]

# ---- merging -------------------------------------------------------------------------

_DASHES = re.compile("[\\u2014\\u2013]")    # em and en dash: never on the page


def _clean_text(s) -> str:
    s = whichbrowser.text(_DASHES.sub(", ", str(s or "")))      # "the browser" for a friend
    return " ".join(s.split()).replace(" ,", ",")


def clean(entry: dict) -> dict | None:
    """A valid entry with plain text, or None (unknown bucket, no phrase, no 'does')."""
    if not isinstance(entry, dict):
        return None
    bucket = str(entry.get("bucket") or "").strip().lower()
    action = str(entry.get("action") or "").strip()
    say = entry.get("say")
    if isinstance(say, str):
        say = [say]
    say = [_clean_text(p) for p in (say or []) if _clean_text(p)]
    notes = entry.get("notes")
    if isinstance(notes, str):
        notes = [notes]
    notes = [_clean_text(n) for n in (notes or []) if _clean_text(n)]
    does = _clean_text(entry.get("does"))
    if bucket not in _ORDER or not action or not say or not does:
        return None
    out = {"bucket": bucket, "action": action, "title": _clean_text(entry.get("title")),
           "say": list(dict.fromkeys(say)), "does": does,
           "notes": list(dict.fromkeys(notes))}
    return out


def feature_commands(modules: dict | None = None) -> list[dict]:
    """The COMMANDS of every feature module that imports; missing or broken ones are
    skipped (logged)."""
    out: list[dict] = []
    for name in (modules if modules is not None else FEATURE_MODULES):
        try:
            mod = importlib.import_module(name)
        except Exception as e:            # not built yet, or broken: no cards for it
            log.debug("catalog: %s not loaded (%s)", name, e)
            continue
        try:
            out.extend(list(getattr(mod, "COMMANDS", None) or []))
        except Exception:
            log.warning("catalog: %s COMMANDS unreadable", name, exc_info=True)
    return out


def feature_actions(modules: dict | None = None) -> set[str]:
    """The ACTIONS of every feature module that imports."""
    acts: set[str] = set()
    for name in (modules if modules is not None else FEATURE_MODULES):
        try:
            mod = importlib.import_module(name)
            acts |= set(getattr(mod, "ACTIONS", None) or ())
        except Exception:
            continue
    return acts


def _key(e: dict) -> tuple:
    return e["bucket"], e["action"], tuple(p.lower() for p in e["say"])


def entries(bucket: str | None = None, modules: dict | None = None) -> list[dict]:
    """Every entry (merged, cleaned, no duplicates), in bucket order, each bucket in the
    order written here, the feature modules' after. bucket: only that bucket."""
    seen: set = set()
    merged: list[dict] = []
    for raw in BASE + feature_commands(modules):
        e = clean(raw)
        if e is None:
            log.info("catalog: skipped a bad entry: %r", raw)
            continue
        k = _key(e)
        if k in seen:
            continue
        seen.add(k)
        merged.append(e)
    merged = [e for e in merged if bucket in (None, "") or e["bucket"] == bucket]
    order = {id(e): i for i, e in enumerate(merged)}
    merged.sort(key=lambda e: (_ORDER[e["bucket"]], order[id(e)]))
    return merged


def buckets() -> list[tuple[str, str, str]]:
    """[(id, title, blurb)] in page order."""
    return [(b, whichbrowser.text(t), whichbrowser.text(d)) for b, t, d in BUCKETS]


def title_of(bucket: str) -> str:
    return next((t for b, t, _ in BUCKETS if b == bucket), "")


def short_title(bucket: str) -> str:
    """ "Music (Spotify)" -> "Music": for the box and the chips."""
    return re.sub(r"\s*\(.*\)$", "", title_of(bucket)).strip()


def all_actions(modules: dict | None = None) -> set[str]:
    """Every action the catalog has a card for."""
    return {e["action"] for e in entries(modules=modules)}


# ---- words -> bucket ("show me Spotify commands") ------------------------------------

# His words for each bucket ("show me Spotify commands"). Whole phrases only.
BUCKET_WORDS = {
    # music
    "spotify": "music", "music": "music", "song": "music", "songs": "music",
    "gaana": "music", "gaane": "music", "playlist": "music", "playlists": "music",
    "artist": "music", "artists": "music", "liked songs": "music",
    # videos
    "youtube": "videos", "netflix": "videos", "prime": "videos", "prime video": "videos",
    "amazon prime": "videos", "hotstar": "videos", "jiohotstar": "videos",
    "jio hotstar": "videos", "vlc": "videos", "video": "videos", "videos": "videos",
    "apple tv": "videos", "apple tv plus": "videos",
    "video player": "videos", "movie": "videos", "movies": "videos", "film": "videos",
    "films": "videos", "episode": "videos", "episodes": "videos", "player": "videos",
    # web
    "web": "web", "browser": "web", "brave": "web", "search": "web", "google": "web",
    "website": "web", "websites": "web", "tabs": "web", "tab": "web", "chatgpt": "web",
    "ai chat": "web",
    # apps
    "apps": "apps", "app": "apps", "window": "apps", "windows": "apps", "screens": "apps",
    "screen": "apps", "monitor": "apps", "monitors": "apps", "projector": "apps",
    # pc
    "pc": "pc", "computer": "pc", "sound": "pc", "audio": "pc", "volume": "pc",
    "wifi": "pc", "wi-fi": "pc", "wi fi": "pc", "internet": "pc", "brightness": "pc",
    "bluetooth": "pc", "lock": "pc", "clipboard": "pc", "screenshot": "pc",
    "screenshots": "pc", "file": "pc", "files": "pc", "folder": "pc", "folders": "pc",
    "speaker": "pc", "speakers": "pc", "headphones": "pc", "system": "pc",
    "pc control": "pc", "pc controls": "pc",
    # chats
    "chat": "chats", "chats": "chats", "whatsapp": "chats", "message": "chats",
    "messages": "chats", "messaging": "chats", "texts": "chats", "dictation": "chats",
    "dictate": "chats", "wispr": "chats", "wispr flow": "chats", "whisper flow": "chats",
    "telegram": "chats",
    # email
    "email": "email", "emails": "email", "e-mail": "email", "mail": "email",
    "mails": "email", "gmail": "email",
    # agents
    "agent": "agents", "agents": "agents", "ai agent": "agents", "ai agents": "agents",
    "sub-agent": "agents", "sub-agents": "agents", "sub agent": "agents",
    "sub agents": "agents", "subagents": "agents", "guardian": "agents",
    "outlook": "agents", "tasks": "agents", "task": "agents", "to-do": "agents",
    "todo": "agents", "equity": "agents", "stocks": "agents", "stock": "agents",
    "market": "agents", "portfolio": "agents", "second brain": "agents",
    "orchestrator": "agents", "placement": "agents",
    # timers
    "timer": "timers", "timers": "timers", "routine": "timers", "routines": "timers",
    "alarm": "timers", "alarms": "timers", "reminder": "timers", "reminders": "timers",
    # reading
    "summary": "reading", "summaries": "reading", "summarize": "reading",
    "summarise": "reading", "reading": "reading", "article": "reading",
    "articles": "reading", "pdf": "reading",
    # memory
    "memory": "memory", "remember": "memory", "history": "memory",
    # phone
    "phone": "phone", "mobile": "phone", "call": "phone", "calls": "phone",
    # meetings
    "meeting": "meetings", "meetings": "meetings", "meet": "meetings",
    "google meet": "meetings", "zoom": "meetings", "calendar": "meetings",
    # safety
    "safety": "safety", "control": "safety", "stop": "safety", "terminate": "safety",
    "shut down": "safety", "shutdown": "safety", "security": "safety",
    # jarvis
    "jarvis itself": "jarvis", "spend": "jarvis", "spending": "jarvis", "cost": "jarvis",
    "costs": "jarvis", "credit": "jarvis", "theme": "jarvis", "themes": "jarvis",
    "default": "jarvis", "defaults": "jarvis",
}
for _b in BUCKET_IDS:
    BUCKET_WORDS.setdefault(_b, _b)
# "Jarvis commands" means all of them, not the "Jarvis itself" bucket.
BUCKET_WORDS.pop("jarvis", None)
_FILLER = re.compile(r"\b(?:the|my|your|all|of|related|based|wale|waale|ke|ka|ki|and|"
                     r"stuff|things|bucket|section|category|ones)\b")


def bucket_for(words: str) -> str | None:
    """The bucket his words name ("Spotify" -> music, "AI agents" -> agents), else
    None. Only the whole phrase (filler like "the", "my", "related" aside) counts:
    "Spotify and YouTube" is not one bucket."""
    w = " ".join(re.sub(r"[^\w\s'-]", " ", str(words or "").lower()).split())
    w = re.sub(r"'s\b", "", w)
    if not w:
        return None
    if w in BUCKET_WORDS:
        return BUCKET_WORDS[w]
    rest = " ".join(_FILLER.sub(" ", w).split())
    if rest in BUCKET_WORDS:
        return BUCKET_WORDS[rest]
    # Bucket by title: "pc controls", "chats and dictation".
    for b in BUCKET_IDS:
        if rest and rest == short_title(b).lower():
            return b
    return None
