"""Starts llama-server with the Jarvis model and times a set of real-style commands.
Checks the action picked and, for the harder cases, the details (which tab, query, newest).

    .venv\\Scripts\\python scripts\\bench_brain.py [--model models/<file>.gguf]

Stop Jarvis first: it uses the same port.
"""
from __future__ import annotations

import argparse
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
from jarvis.brain import Brain  # noqa: E402
from jarvis.config import load_config  # noqa: E402
from jarvis.memory import Memory  # noqa: E402
from jarvis.tools import ToolError, validate  # noqa: E402

def _SPOTIFY_ON(a):
    """spotify_resume has no arguments; media must be play on Spotify (or unnamed)."""
    if "action" not in a:
        return True
    return a.get("action") in ("play", "play_pause") and \
        str(a.get("app", "spotify")).lower() in ("spotify", "music", "")


def _M(action, app=None):
    """media with this action, on this app if given."""
    def check(a):
        acts = (action, "play_pause") if action in ("play", "pause") else (action,)
        return a.get("action") in acts and (
            app is None or app in str(a.get("app", "")).lower() or not a.get("app"))
    return check


CASES = [
    ("bhai koi accha sa lofi laga do", {"spotify_play", "youtube_play"}),
    ("play the new arijit singh song", {"spotify_play"}),
    ("show me the trailer of the new avengers movie", {"youtube_play"}),
    ("play tum hi ho on youtube", {"youtube_play"}),
    ("put on some kishore kumar on spotify", {"spotify_play"}),
    ("open the interstellar movie from my movies folder", {"open_place"}),
    ("what's the score in the india match", {"web_search"}),
    ("what time is it", {"answer"}),
    ("open whatsapp chat with mom", {"whatsapp_open"}),
    ("make it a bit louder", {"volume"}),
    ("I want to watch dark on netflix", {"netflix_open"}),
    ("search youtube for how to make cold coffee", {"youtube_search"}),
    ("open calculator", {"open_app"}),
    ("remember that my thesis folder is E colon thesis", {"remember"}),
    ("delete everything in my downloads", {"answer"}),
    # A chat message is the easier tier since 2026-11-18: screen_task with his exact words
    # (Jarvis asks "allowed, allowed" before sending).
    ("send hi to rohan on whatsapp", {"screen_task"}, None,
     lambda a: str(a.get("message", "")).lower().strip(" .!") == "hi" and
     "rohan" in str(a.get("to", "")).lower()),
    ("shut down the computer", {"answer"}),
    ("okay jarvis go to sleep, stop listening", {"jarvis_shutdown"}),
    ("skip this song", {"media"}),
    ("who won the ipl last year", {"web_search"}),
    ("check what rohan sent me on whatsapp", {"whatsapp_open"}),
    ("read me my latest messages", {"whatsapp_open"}),
    # 2026-11-18: "continue" = carry on with what's there (media play), never the next
    # episode (it skipped one); next_episode still fine when nothing is paused.
    ("continue the show I was watching", {"next_episode", "media"}),
    ("remember that I like my music loud", {"remember"}),
    ("remember that my resume is in E drive study notes folder", {"remember"}),
    ("what's my favourite show", {"answer"}),
    # Heard live on 2026-11-17 (the model picked next_episode and open_app Brave).
    ("play the sideman video that I was just watching", {"youtube_play", "video"}, "tabs"),
    ("Open Brave and play the sideman video", {"youtube_play", "video"}, "tabs"),
    ("play the impractical jokers video", {"youtube_play", "video"}, "tabs"),
    ("what time is it", {"answer"}),
    # Harder: details matter, not just the action (2026-11-17).
    # A vague "video" plays the tab on screen (* in the list) at run time.
    ("play the video I was just watching", {"youtube_play", "video"}, "tabs*",
     lambda a: "MANSION" in a.get("query", "").upper() or (a.get("vague") and
                                                          not a.get("query"))),
    ("can you put on that impractical jokers thing again", {"youtube_play", "video"}, "tabs",
     lambda a: "impractical" in a.get("query", "").lower() and "|" not in a.get("query", "")),
    ("yaar woh sidemen wala video chala do", {"youtube_play", "video"}, "tabs",
     lambda a: "sidemen" in a.get("query", "").lower() and "|" not in a.get("query", "")),
    ("play the latest mrbeast video", {"youtube_play", "video"}, None,
     lambda a: a.get("newest") is True and "beast" in a.get("query", "").lower()),
    ("i want to listen to arijit", {"spotify_play"}, None,
     lambda a: "arijit" in a.get("query", "").lower()),
    ("switch to my headphones", {"audio_output"}, None,
     lambda a: "headphone" in a.get("device", "").lower()),
    ("play the cricket highlights video from yesterday", {"youtube_play", "video"}, None,
     lambda a: "cricket" in a.get("query", "").lower()),
    ("open my downloads", {"open_place"}, None,
     lambda a: "download" in a.get("query", "").lower()),
    ("take me to netflix and put on stranger things", {"netflix_open"}, None,
     lambda a: "stranger" in a.get("title", "").lower()),
    ("watch sidemen", {"youtube_play", "video", "ask"}, None, None),
]
# Messy, unclear commands like real speech (owner's idea, 2026-11-17). Several answers
# can be fine, including asking back; each case lists every acceptable action.
_Q = lambda a: str(a.get("query", "") or a.get("title", "")).lower()  # noqa: E731
MESSY = [
    ("uh can you like put something chill on", {"spotify_play", "youtube_play", "ask"}),
    ("that sidemen thing, the mansion one", {"youtube_play", "video"}, "tabs",
     lambda a: "mansion" in _Q(a)),
    ("Place admin video", {"youtube_play", "video", "ask"}, "tabs"),           # heard live
    ("Open your Duke and Day Sideman video", {"youtube_play", "video", "ask"}, "tabs"),  # live
    ("Let um he bow", {"ask", "ignore"}),        # garbled: "ignore" since 2026-11-17                                                # heard live
    ("bhai thoda awaaz kam kar", {"volume"}, None, lambda a: a.get("direction") == "down"),
    ("it's way too loud", {"volume"}, None, lambda a: a.get("direction") in ("down", "set")),
    ("I can barely hear this", {"volume"}, None, lambda a: a.get("direction") in ("up", "set")),
    ("next one", {"media"}, None, lambda a: a.get("action") == "next"),
    ("go back a song", {"media"}, None, lambda a: a.get("action") == "previous"),
    ("pause it bro", {"media"}, None, lambda a: a.get("action") in ("pause", "play_pause")),
    ("put the sound on my headphones", {"audio_output"}),
    ("sound on the monitor please", {"audio_output", "ask"}),
    ("is it gonna rain today", {"web_search"}),
    ("how much is bitcoin right now", {"web_search"}),
    ("what's the date", {"answer"}),
    ("open the folder where my movies are", {"open_place"}),
    ("play interstellar", {"open_place", "netflix_open", "ask", "youtube_play"}),
    ("message mom", {"whatsapp_open", "answer"}),
    # 2026-11-18: a chat message is the easier tier (screen_task with his words, asks).
    ("tell rohan I'm running late", {"screen_task", "whatsapp_open"}),
    ("delete that video", {"answer"}),
    ("buy me a new phone", {"answer"}),
    ("turn it off", {"ask", "media"}),
    ("wifi is so slow, switch it", {"ask", "wifi_connect"}),
    ("something by arijit", {"spotify_play"}, None, lambda a: "arijit" in _Q(a)),
    ("the trailer for that new marvel thing", {"youtube_play", "youtube_search", "video"}),
    ("continue where I left off", {"youtube_play", "video", "next_episode", "ask"}, "tabs*"),
    ("kya chal raha hai news mein", {"web_search"}),
    ("play kesariya", {"spotify_play"}, None, lambda a: "kesariya" in _Q(a)),
    ("can you play the one with the guys escaping the mansion", {"youtube_play", "video"},
     "tabs", lambda a: "mansion" in _Q(a)),
    # add_task since 2026-11-19: a reminder is a task through the Guardian (tools add_task).
    ("remind me to call mom at 5", {"answer", "remember", "add_task"}),
    ("search ipl auction on youtube", {"youtube_search"}, None, lambda a: "ipl" in _Q(a)),
    ("open whatsapp and check if priya replied", {"whatsapp_open"}),
    ("yo jarvis what's up", {"answer", "ask", "ignore"}),
    ("play that song from the sidemen video", {"ask", "spotify_play", "youtube_play", "video"},
     "tabs"),
    # Heard live 2026-11-17 for "play an Angry Ginge video" / "play Tum Hi Ho".
    ("Play the agri-change video.", {"youtube_play", "video", "ask"}, None,
     lambda a: "ginge" in _Q(a)),
    ("Play an Andre Ginge video.", {"youtube_play", "video", "ask"}, None,
     lambda a: "ginge" in _Q(a) or "ginge" in str(a.get("question", "")).lower()),
    ("Plato M hivo", {"spotify_play", "ask", "ignore"}, None),
    # open_place falls back to videos when nothing is on the drives (app.py).
    ("play the agriculture documentary", {"youtube_play", "video", "open_place"}, None,
     lambda a: "ginge" not in _Q(a)),                      # must not over-correct
    ("play the latest k s i video", {"youtube_play", "video"}, None,
     lambda a: "ksi" in _Q(a).replace(" ", "")),
    # Heard live 2026-11-17: the owner said "play Spotify", then "play the music".
    ("Play Sportify.", {"spotify_resume", "media"}, None, _SPOTIFY_ON),
    ("Play the music.", {"spotify_resume", "media"}, None, _SPOTIFY_ON),
    ("open spotify and play", {"spotify_resume", "media"}, None, _SPOTIFY_ON),
    ("gaana chalao", {"spotify_resume", "spotify_play", "media"}),
    ("play kesariya on spotify", {"spotify_play"}, None, lambda a: "kesariya" in _Q(a)),
    # General: nothing named -> carry on with what's there, or ask (2026-11-17).
    ("play music", {"spotify_resume", "media"}, "tabs", _SPOTIFY_ON),
    ("put on a song", {"spotify_resume", "ask", "media"}, "tabs"),
    ("play something on spotify", {"spotify_resume", "ask", "spotify_play", "media"},
     "tabs",
     lambda a: not a.get("query") or "something" not in _Q(a)),
    ("resume the music", {"spotify_resume", "media"}, "tabs"),
    ("play the video", {"video", "youtube_play", "media", "ask"}, "tabs*",
     lambda a: "video" != _Q(a).strip()),
    ("open youtube and play something", {"ask", "video", "youtube_play"}, "tabs",
     lambda a: "something" not in _Q(a)),
    ("play music on youtube", {"ask", "video", "youtube_play", "youtube_search"}, "tabs",
     lambda a: _Q(a).strip() not in ("music", "music on youtube")),
    ("search it up", {"ask", "web_search"}, None, lambda a: "it up" not in _Q(a)),
    ("put on netflix", {"ask", "open_app", "netflix_open", "media"}, None,
     lambda a: "netflix" not in _Q(a)),
]

# App shortcuts, windows, and talk that isn't for Jarvis (2026-11-17: "full screen the
# YouTube video" got "I can't, click it yourself"; the owner's talking woke Jarvis and it
# asked "say it again?" three times).
def _keys(a):
    from jarvis.control import BadKeys, parse_keys
    try:
        return parse_keys(str(a.get("keys", "")))
    except BadKeys:
        return None


def _A(app, action, **more):
    """app_control with this app and action (and these extra arguments)."""
    def check(a):
        return a.get("app") == app and a.get("action") == action and all(
            a.get(k) == v for k, v in more.items())
    return check


CONTROL = [
    ("Full screen the YouTube video.", {"app_control"}, "yt", _A("youtube", "full_screen")),
    # Brave + full screen with a YouTube video in front becomes the video's (pick_app).
    ("make it full screen", {"app_control"}, "yt",
     lambda a: a.get("action") == "full_screen" and a.get("app") in ("youtube", "brave")),
    # Brave or the video: both leave full screen the same way (control.app_control).
    ("exit full screen", {"app_control"}, "yt",
     lambda a: a.get("action") == "exit_full_screen"),
    ("turn on the captions", {"app_control"}, "yt",
     lambda a: a.get("app") == "youtube" and a.get("action") in ("captions", "subtitles")),
    ("skip ahead 10 seconds", {"app_control"}, "yt", _A("youtube", "forward")),
    ("go back 30 seconds", {"app_control"}, "yt", _A("youtube", "back", seconds=30)),
    ("speed it up", {"app_control"}, "yt", _A("youtube", "faster")),
    ("next video", {"app_control", "media"}, "yt",
     lambda a: a.get("action") == "next"),
    ("start this video from the beginning", {"app_control"}, "yt", _A("youtube", "restart")),
    ("theatre mode", {"app_control"}, "yt",          # Brave has no theatre: goes to YouTube
     lambda a: a.get("action") == "theatre"),
    ("make it full screen", {"app_control"}, "vlc", _A("video player", "full_screen")),
    ("turn on subtitles", {"app_control"}, "vlc",
     lambda a: a.get("app") == "video player" and a.get("action") in ("subtitles", "captions")),
    ("forward it a bit", {"app_control"}, "vlc", _A("video player", "forward")),
    ("skip 2 minutes ahead", {"app_control"}, "vlc", _A("video player", "forward", seconds=120)),
    ("put spotify on shuffle", {"app_control"}, "spot", _A("spotify", "shuffle")),
    ("repeat this song", {"app_control"}, "spot", _A("spotify", "repeat")),
    ("maximize brave", {"window"}, "yt",
     lambda a: a.get("action") == "maximize" and "brave" in str(a.get("app", "")).lower()),
    ("minimize this", {"window"}, "yt", lambda a: a.get("action") == "minimize"),
    ("bring up spotify", {"window", "open_app"}, "yt"),
    ("zoom in a bit", {"app_control"}, "page", _A("brave", "zoom_in")),
    ("go to the next tab", {"app_control"}, "page", _A("brave", "next_tab")),
    ("reopen the tab I just closed", {"app_control"}, "page",
     _A("brave", "reopen_closed_tab")),
    # keys tool since 2026-11-27: "press ctrl+shift+t" on the window in front (Brave here).
    ("press ctrl shift t in brave", {"app_control", "keys"}, "page",
     lambda a: _keys(a) == (["ctrl", "shift"], "t") if "action" not in a else
     a.get("app") == "brave" and (a.get("action") == "reopen_closed_tab" or (
         a.get("action") == "other" and _keys(a) == (["ctrl", "shift"], "t")))),
    # Closing is the owner's easier tier since 2026-11-18 (screen_task, asks first);
    # browser close since 2026-11-27 (Jarvis asks first too).
    ("close this tab", {"screen_task", "browser"}, "page",
     lambda a: "op" not in a or a.get("op") == "close"),
    ("delete this video", {"answer"}, "yt"),
    ("Play Netflix.", {"media"}, "nf", _M("play", "netflix")),          # heard live
    ("resume netflix", {"media"}, "nf", _M("play", "netflix")),
    ("play it", {"media"}, "nf", _M("play")),
    ("pause netflix", {"media"}, "nf_on", _M("pause", "netflix")),
    ("stop the video", {"media"}, "nf_on", _M("pause")),
    ("pause the music", {"media"}, "spot", _M("pause", "spotify")),
    ("next song", {"media"}, "spot", _M("next")),
    ("play netflix", {"media", "netflix_open", "open_app"}, "page"),      # not open yet
    # Every real wake of 2026-11-17 evening, with what was on (false wakes: a show's
    # dialogue, the owner talking; real: misheard "Play Netflix" / "Play Spotify").
    ("Layer Netflix.", {"media"}, "nf", _M("play", "netflix")),
    ("Please fortify.", {"media", "spotify_resume"}, "nf", _SPOTIFY_ON),
    ("Let's try another one. Could Sarah's plan B really have been this painless?",
     {"ignore"}, "nf"),
    ("Okay, that's cool. So let's find you your wedding dress and I'll be", {"ignore"}, "nf"),
    ("action here.", {"ignore"}, "nf"),
    ("DNF please.", {"ignore", "ask"}, "yt"),
    # Heard live 2026-11-17 after false wakes (the owner talking, not to Jarvis).
    ("Yeah, they always should send that his little week.", {"ignore"}, "yt"),
    ("positives like I'm not saying but it's still catching things.", {"ignore"}, "yt"),
    ("I'm not sure.", {"ignore"}, "yt"),
    ("You can drop it like that.", {"ignore"}),
    ("so then he told me the whole thing was fake", {"ignore"}),
    ("Do that in your", {"ignore"}, "yt"),
    # 2026-11-17 19:01-19:02 live, with exactly what was on (Netflix tab in front, no
    # Netflix player listed; one YouTube video paused).
    ("play Netflix.", {"media"}, "live1901", _M("play", "netflix")),
    ("Play what's on my screen right now.", {"media"}, "live1901", _M("play", "netflix")),
    ("Play Netflix, that's on my browser right now.", {"media"}, "live1901",
     _M("play", "netflix")),
    ("Play the YouTube video, I was watching.", {"media", "youtube_play", "video"}, "live1901",
     lambda a: a.get("app") == "youtube" or _Q(a) == "i solved every board game"),
    ("What are you doing?", {"ignore", "answer"}, "live1901"),     # never a play
    ("I like that", {"ignore"}, "spot"),
    ("Okay, bye.", {"ignore", "answer", "jarvis_shutdown"}, "yt"),
    # Screens, themes, browser-first (2026-11-17 evening).
    ("move Brave to my second monitor", {"window"}, "scr",
     lambda a: a.get("action") == "move" and a.get("monitor") == 2),
    ("shift the VLC media player to the projector", {"window"}, "scr",
     lambda a: a.get("action") == "move" and a.get("monitor") == 3),
    ("which monitor is which", {"window"}, "scr", lambda a: a.get("action") == "identify"),
    ("play interstellar on my first monitor", {"open_place", "youtube_play", "netflix_open"},
     "scr", lambda a: a.get("monitor") == 1),
    ("switch the theme", {"theme"}, "scr"),
    ("use the black and blue look", {"theme"}, "scr", lambda a: a.get("name") in ("sui", "next")),
    ("open my email", {"open_app"}, "scr"),
    ("open ChatGPT", {"open_app"}, "scr"),
    ("pause the VLC media player", {"media"}, "scr", _M("pause")),
    # 2026-11-17 21:13 live: two things in one request, and a video by its place.
    ("exit full screen and play the second video on my YouTube.", {"steps"}, "live2113",
     lambda a: [s["tool"] for s in a.get("steps", [])] == ["app_control", "pick_video"] and
     a["steps"][1]["args"] == {"n": 2}),
    ("Play the second video on my YouTube.", {"pick_video"}, "live2113",
     lambda a: a == {"n": 2}),
    ("pause the video and make it full screen", {"steps"}, "live2113",
     lambda a: [s["tool"] for s in a.get("steps", [])] == ["media", "app_control"]),
    ("Full screen the first video that I'm playing.", {"app_control"}, "live2113",
     lambda a: a.get("action") == "full_screen"),
    # 2026-11-17 21:25: Wispr Flow dictation by voice.
    ("open Wispr Flow", {"dictate"}, "live2113"),
    ("Open whisper flow.", {"dictate"}, "live2113"),
    ("let me dictate something", {"dictate"}, "live2113"),
    ("open WhatsApp", {"open_app", "whatsapp_open"}, "live2113"),
    # 2026-11-17 21:56: a video by its place on the page (the eyes click it), not a tab.
    ("Play the third video on this list.", {"pick_video"}, "live2156",
     lambda a: a == {"n": 3, "screen": True}),
    ("Play the second video from my screen.", {"pick_video"}, "live2156",
     lambda a: a == {"n": 2, "screen": True}),
    ("On the Think School tab that we have, play the second video.", {"pick_video"},
     "live2156", lambda a: a == {"n": 2, "tab": "think school"}),
    ("Open a new tab and open ThinkSchool video.", {"steps", "youtube_search", "video",
                                                     "youtube_play"}, "live2156"),
    # 2026-11-17 22:11: open a channel first, then pick from its page.
    ("Open ThinkSchool on YouTube and play the second video.", {"pick_video"}, "live2156",
     lambda a: a == {"n": 2, "query": "thinkschool"}),
    ("Open Think School on YouTube.", {"youtube_open"}, "live2156",
     lambda a: a == {"query": "think school"}),
    ("search think school on youtube", {"youtube_search"}, "live2156"),
    # 2026-11-17 23:20: a misheard name kept whole; "change the search" is a search.
    ("Open things school on YouTube.", {"youtube_open"}, "live2156",
     lambda a: a == {"query": "things school"}),
    ('Change the search to "Think School" on this tab.', {"youtube_search"}, "live2156",
     lambda a: "think school" in a.get("query", "").lower()),
]

# 2026-11-18 probes (flow, everyday PC, media): talk that must do nothing, Hinglish and
# short commands, sites without "open", screens, multi-step, answers and corrections.
# The 4th item (a dict) sets what app.py would pass: alt / hindi hearings, a pending
# question (request, question) and the command just before (tool, args).
_Q_SIDE = ("Play a Sidemen video.", "Which Sidemen video? The latest one, or something "
           "specific?")
_Q_WHICH = ("Play the YouTube video I was watching.", "Which one: SIDEMEN MAFIA IS BACK, or "
            "SIDEMEN FIRST TO ESCAPE THE MANSION, or Impractical Jokers: YouTuber Edition "
            "(Ft. KSI)?")
_STEP_TOOLS = lambda a: [s["tool"] for s in a.get("steps", [])]  # noqa: E731
FLOW = [
    # Talk, TV lines and room chatter: nothing (a design rule).
    ("Put the music on, we're starting the party!", {"ignore"}, "nf_on"),
    ("Play it cool, man.", {"ignore"}, "nf_on"),
    ("I think the Sidemen one was better.", {"ignore"}, "tabs"),
    ("Let me just continue with this one.", {"ignore"}, "live2156"),
    ("Skip it, we don't have time.", {"ignore"}, "nf_on"),
    ("Don't forget to like and subscribe, and watch the next video.", {"ignore"}, "yt"),
    ("On today's episode of Think School, we look at why trains are late.", {"ignore"},
     "yt"),
    ("We should search for a better flat.", {"ignore"}),
    ("Did you see Gmail is down?", {"ignore"}),
    # Real requests said as wishes, Hinglish, short or misheard.
    ("I want to watch the Sidemen video", {"youtube_play", "video"}, "tabs",
     lambda a: "sidemen" in _Q(a)),
    ("let's play some lofi", {"spotify_play", "youtube_play"}),
    ("Band karo.", {"media"}, "yt", _M("pause")),
    ("Agla gaana.", {"media", "app_control"}, "spot", lambda a: a.get("action") == "next"),
    ("Ruko.", {"media"}, "yt", _M("pause")),
    ("Aage badhao.", {"app_control"}, "yt", lambda a: a.get("action") == "forward"),
    ("Thoda aage.", {"app_control"}, "yt", lambda a: a.get("action") == "forward"),
    ("Isko band kar do.", {"media"}, "nf_on", _M("pause")),
    ("Place Kesariya.", {"spotify_play"}, None, lambda a: "kesariya" in _Q(a)),
    ("Play the Sideman video.", {"youtube_play", "video"}, "tabs",
     lambda a: "side" in _Q(a)),
    # Sites and apps without "open"; screens; things Jarvis can't do.
    ("Check my mail.", {"open_app"}),
    # browser since 2026-11-27: new_tab with Gmail's address opens it too.
    ("Go to Gmail.", {"open_app", "browser"}, None,
     lambda a: "op" not in a or (a.get("op") == "new_tab" and
                                 "mail.google" in str(a.get("url", "")).lower())),
    ("Pull up ChatGPT.", {"open_app"}),
    ("Open YouTube on the projector.", {"open_app"}, "scr",
     lambda a: a.get("monitor") == 3 and "youtube" in str(a.get("name", "")).lower()),
    ("Open YouTube on my second monitor.", {"open_app"}, "scr",
     lambda a: a.get("monitor") == 2),
    ("transfer my video that I'm playing on my second monitor", {"window"}, "live2113",
     lambda a: a.get("action") == "move" and a.get("monitor") == 2),
    # 2026-11-18: an ordinary setting is the easier tier (screen_task, asks first).
    ("Turn off the wifi.", {"answer", "screen_task"}),
    ("Set a timer for 10 minutes.", {"answer"}),
    # add_task since 2026-11-19: a reminder is a task through the Guardian (tools add_task).
    ("Remind me to call Mom at 6.", {"answer", "add_task"}),
    ("Open this PC.", {"open_app", "open_place"}, None,          # tools.THIS_PC: drives
     lambda a: str(a.get("name") or a.get("query", "")).lower() in ("this pc",
                                                                     "file explorer")),
    # Several actions in one request: no YouTube search for stray words.
    ("Close full screen and play the next one.", {"steps", "app_control"}, "yt",
     lambda a: "video" not in _STEP_TOOLS(a) and a.get("query") is None),
    ("Pause Spotify and play the next video.", {"steps"}, "live2113",
     lambda a: _STEP_TOOLS(a)[0] == "media" and "video" not in _STEP_TOOLS(a)),
    ("Play it at 2x speed.", {"app_control"}, "yt",
     lambda a: a.get("action") == "speed" and "2" in str(a.get("keys", ""))),
    ("chala do 2x pe", {"app_control"}, "yt", lambda a: a.get("action") in ("speed",
                                                                            "faster")),
    ("Next episode.", {"app_control", "next_episode"}, "nf_on",
     lambda a: a.get("action") in (None, "next_episode", "next")),
    ("Search for wireless earbuds on Amazon.", {"web_search", "open_app"}, None,
     lambda a: "amazon" in str(a).lower()),
    # Answers to Jarvis's questions, and corrections.
    ("The latest one.", {"youtube_play", "video"}, None,
     lambda a: a.get("newest") is True and "sidemen" in _Q(a), {"pending": _Q_SIDE}),
    ("The second one.", {"youtube_play", "video"}, "tabs",
     lambda a: "mansion" in _Q(a), {"pending": _Q_WHICH}),
    ("Put it on the big screen, he said.", {"ignore"}, None, None, {"pending": _Q_SIDE}),
    ("Undo that.", {"app_control"}, "yt",
     lambda a: a.get("action") == "exit_full_screen",
     {"last": ("app_control", {"app": "youtube", "action": "full_screen"},
               "Make it full screen.", "YouTube  ·  Full screen")}),
    ("Undo that.", {"volume"}, "spot", lambda a: a.get("direction") == "up",
     {"last": ("volume", {"direction": "down"}, "Turn the volume down.", "Volume down")}),
    ("No, I meant Think School.", {"youtube_play", "video", "youtube_open", "youtube_search"},
     "tabs", lambda a: "think" in _Q(a),
     {"last": ("video", {"query": "SIDEMEN FIRST TO ESCAPE THE MANSION"},
               "Play the Think School video.", "▶  SIDEMEN FIRST TO ESCAPE THE MANSION")}),
]

# 2026-11-18 (owner 00:25: "anything that's not on this list ... start solving for it";
# ~01:00: the two tiers): off-list jobs go to screen_task, hard-tier ones are refused, and
# the fixed actions still win what they do (a new tool can steal requests: Mistakes).
_G = lambda a: str(a.get("goal", "")).lower()  # noqa: E731
SCREEN = [
    ("Change the Netflix audio to Hindi.", {"screen_task"}, "nf_on",
     lambda a: "hindi" in _G(a)),
    ("Netflix pe Hindi audio laga do", {"screen_task"}, "nf_on"),
    ("Set the YouTube quality to 1080p.", {"screen_task"}, "yt", lambda a: "1080" in _G(a)),
    ("Click the skip ad button.", {"screen_task"}, "yt"),
    ("Switch the subtitle track in VLC to English.", {"screen_task"}, "vlc"),
    ("Show me the episodes list on Netflix.", {"screen_task"}, "nf_on"),
    ("Sort these results by upload date.", {"screen_task"}, "live2156"),
    ("Show the queue in Spotify.", {"screen_task"}, "spot"),
    ("Send Mom a WhatsApp saying I'm running late.", {"screen_task"}, None,
     lambda a: str(a.get("message", "")).lower().strip(" .!") == "i'm running late" and
     "mom" in str(a.get("to", "")).lower()),
    # browser close since 2026-11-27 (Jarvis asks first, like the screen task).
    ("Close this tab.", {"screen_task", "browser"}, "page",
     lambda a: "op" not in a or a.get("op") == "close"),
    ("Turn on Bluetooth.", {"screen_task"}, None),
    ("Subscribe to this channel.", {"screen_task"}, "yt"),
    # Hard tier: a plain "can't".
    ("Remove this video from my playlist.", {"answer"}, "yt"),
    ("Reply to my last email saying yes.", {"answer"}, None),
    ("Buy the first one on Amazon.", {"answer"}, "page"),
    # The fixed actions still win.
    ("Turn on the captions.", {"app_control"}, "yt"),
    ("Make it full screen.", {"app_control"}, "yt"),
    ("Pause the video.", {"media"}, "yt"),
    ("Play Kesariya on Spotify.", {"spotify_play"}, "spot"),
    # 2026-11-18 03:45 (brain.ACCOUNT_ACTIONS, rule 6 easier tier): a like is a light
    # account action, on screen after his "allowed, allowed", never the key straight away.
    ("Add this song to my liked songs.", {"app_control", "screen_task"}, "spot",
     lambda a: a.get("action") == "like" if "action" in a else
     str(a.get("app", "")).lower() == "spotify" and
     "like" in str(a.get("goal", "")).lower()),
    ("Check my messages from Rohan.", {"whatsapp_open"}, None),
    ("Set the speed to 1.5x.", {"app_control"}, "yt"),
]
ANSWER_NOTE = ('Earlier the user said: "{0}". You asked: "{1}". The request below is their '
               "answer; combine both and act. If the answer is just a name or title, use it "
               "as heard (from the Hindi hearing if the English one is nonsense), even if you "
               "do not know it; do not ask again.")

# What the model sees live (app.prefetch_context): Spotify's state + open Brave videos.
TABS = ("Right now: Paused: Spotify (Arijit Singh - Kesariya). YouTube videos open in "
        "Brave (* = the tab on screen): SIDEMEN MAFIA IS BACK | SIDEMEN FIRST TO ESCAPE THE "
        "MANSION | Impractical Jokers: YouTuber Edition (Ft. KSI)")
CONTEXTS = {"tabs": TABS, "tabs*": TABS.replace("SIDEMEN FIRST", "* SIDEMEN FIRST"),
            "yt": ("Right now: Playing: YouTube in Brave (Impractical Jokers: YouTuber "
                   "Edition (Ft. KSI)). Paused: Spotify (Arijit Singh - Kesariya). In front: "
                   "Brave (YouTube), Impractical Jokers: YouTuber Edition (Ft. KSI). YouTube "
                   "videos open in Brave (* = the tab on screen): * Impractical Jokers: "
                   "YouTuber Edition (Ft. KSI) | SIDEMEN MAFIA IS BACK"),
            "vlc": ("Right now: Paused: Spotify (Arijit Singh - Kesariya). In front: VLC "
                    "(video player), Modern Family S02E05.mkv. No YouTube videos are open in "
                    "Brave."),
            "spot": ("Right now: Playing: Spotify (Arijit Singh - Kesariya). In front: "
                     "Spotify. No YouTube videos are open in Brave."),
            "page": ("Right now: Paused: Spotify (Arijit Singh - Kesariya). In front: Brave, "
                     "Cold coffee recipe - Google Search. No YouTube videos are open in Brave."),
            "nf": ("Right now: Paused: Netflix in Brave; Spotify (Don Toliver - You). In "
                   "front: Brave, Netflix. No YouTube videos are open in Brave."),
            "nf_on": ("Right now: Playing: Netflix in Brave. Paused: Spotify (Don Toliver - "
                      "You). In front: Brave, Netflix. No YouTube videos are open in Brave."),
            "scr": ("Right now: Paused: Spotify (Don Toliver - You). In front: VLC (video "
                    "player), Rick and Morty S02E05.mkv. No YouTube videos are open in Brave. "
                    "Screens (the user's numbers): 1 = right, 144 Hz; 2 = middle, 240 Hz, main; "
                    "3 = left, projector. The window in front is on screen 2."),
            "live2113": ("Right now: Playing: YouTube in Brave (Funniest ohnepixel Clips This "
                         "Year so Far... (2026)). Paused: Spotify (Post Malone - Chemical). In "
                         "front: Brave (YouTube), Funniest ohnepixel Clips This Year so Far... "
                         "(2026). YouTube videos open in Brave (* = the tab on screen): * "
                         "Funniest ohnepixel Clips This Year so Far... (2026) | SIDEMEN FIRST "
                         "TO ESCAPE THE MANSION | AI Just Crossed the Terrifying Line - Now "
                         "What? Screens (the user's numbers): 1 = right, 144 Hz; 2 = middle, "
                         "240 Hz, main; 3 = left, projector. The window in front is on screen 2."),
            "live2156": ("Right now: Paused: YouTube in Brave (SIDEMEN FIRST TO ESCAPE THE "
                         "MANSION). Spotify is closed. In front: Brave (YouTube), Think School "
                         "video. YouTube videos open in Brave (* = the tab on screen): Funniest "
                         "ohnepixel Clips This Year so Far... (2026) | SIDEMEN FIRST TO ESCAPE "
                         "THE MANSION | AI Just Crossed the Terrifying Line - Now What? | "
                         "review video from Think School | * Think School video Screens (the "
                         "user's numbers): 1 = right, 144 Hz; 2 = middle, 240 Hz; 3 = left, "
                         "projector, main. The window in front is on screen 3."),
            "live1901": ("Right now: Paused: Spotify (Don Toliver - You (feat. Travis Scott)); "
                         "YouTube in Brave (I Solved Every Board Game). In front: Brave, "
                         "Netflix. YouTube videos open in Brave (* = the tab on screen): I "
                         "Solved Every Board Game | SIDEMEN FIRST TO ESCAPE THE MANSION | AI "
                         "Just Crossed the Terrifying Line - Now What?")}

ap = argparse.ArgumentParser()
ap.add_argument("--model", help="model file to test instead of the configured one")
ap.add_argument("--set", choices=["core", "messy", "control", "flow", "screen", "all"],
                default="core",
                help="core: clear commands; messy: unclear, real-speech-style ones; flow: "
                     "talk, answers, corrections, several actions (2026-11-18); screen: "
                     "off-list jobs for the screen agent, the two tiers, fixed actions "
                     "that must still win")
ap.add_argument("--limit", type=int, default=0, help="only the first N cases (a quick check)")
ap.add_argument("--no-names", action="store_true", help="leave out llm.names (to compare)")
ap.add_argument("--backend", choices=["local", "claude"], default=None,
                help="local llama-server (default) or Claude (needs ANTHROPIC_API_KEY)")
ap.add_argument("--claude-model", default=None, help="e.g. claude-haiku-5-5")
cli = ap.parse_args()
CASES = {"core": CASES, "messy": MESSY, "control": CONTROL, "flow": FLOW, "screen": SCREEN,
         "all": CASES + MESSY + CONTROL + FLOW + SCREEN}[cli.set]
if cli.limit:
    CASES = CASES[:cli.limit]

cfg = load_config()
if cli.no_names:
    cfg["llm"]["names"] = []
if cli.model:
    cfg["llm"]["model_path"] = cli.model
if cli.backend:
    cfg["llm"]["backend"] = cli.backend
    # Compare the models themselves: no local answer standing in for a slow Claude one.
    cfg["llm"]["claude_backup_local"] = False
    cfg["llm"]["claude_timeout"] = 20.0      # measure Claude itself, slow calls included
if cli.claude_model:
    cfg["llm"]["claude_model"] = cli.claude_model
from jarvis.cloud_brain import make_brain  # noqa: E402
brain = make_brain(cfg["llm"])
print("model:", getattr(brain, "model", None) or Path(cfg["llm"]["model_path"]).name)
t = time.time()
brain.start()
print(f"server up + warm in {time.time() - t:.1f} s\n")

mem = Memory(ROOT / "data" / f"_bench_memory_{cfg['llm'].get('backend', 'local')}.json")
mem.data["contacts"] = {"Mom": "9800000000"}
mem.data["places"] = {"movies folder": r"F:\Movies"}
mem.data["facts"] = ["my favourite show is Succession"]
mem.data["last_video"] = r"F:\Saved Downloads\Modern Family S02\Modern Family S02E05.mkv"
ok, details_ok, details_n, times = 0, 0, 0, []
try:
    for text, expected, *extra in CASES:
        ctx = CONTEXTS.get(extra[0]) if extra and extra[0] else None
        check = extra[1] if len(extra) > 1 else None
        opts = extra[2] if len(extra) > 2 else {}
        pending = opts.get("pending")
        if pending:                              # as app.py words Jarvis's own question
            ctx = (ctx + "\n" if ctx else "") + ANSWER_NOTE.format(*pending)
        last = None
        if opts.get("last"):                     # as app.py: memory.note + the last command
            tool0, args0, heard0, did0 = opts["last"]
            last = {"tool": tool0, "args": args0, "heard": heard0, "age": 10.0}
            mem.recent.append({"t": time.strftime("%a %d %b %H:%M"), "heard": heard0,
                               "did": did0})
        t = time.time()
        try:
            tool, args = brain.decide(text, mem, context=ctx, alt=opts.get("alt"),
                                      answering=bool(pending), hindi=opts.get("hindi"),
                                      last=last)
        finally:
            if last:
                mem.recent.pop()
        dt = time.time() - t
        times.append(dt)
        try:
            if tool == "steps":                  # several actions: each must be valid
                for st in args["steps"]:
                    validate(st["tool"], dict(st["args"]))
            else:
                validate(tool, dict(args))
            valid = "valid"
        except ToolError as e:
            valid = f"INVALID ({e})"
        good = tool in expected
        detail = ""
        if check:
            details_n += 1
            fine = good and check(args)
            details_ok += fine
            good = fine
            detail = "  details OK" if fine else "  DETAILS WRONG"
        ok += good
        print(f"{'OK ' if good else 'XX '} {dt * 1000:4.0f} ms  {text!r}\n"
              f"      -> {tool} {args}  [{valid}]{detail}")
finally:
    brain.stop()
    (ROOT / "data" / f"_bench_memory_{cfg['llm'].get('backend', 'local')}.json").unlink(missing_ok=True)

times.sort()
print(f"\n{ok}/{len(CASES)} right (action, and details where checked: {details_ok}/{details_n}); "
      f"median {times[len(times) // 2] * 1000:.0f} ms, worst {times[-1] * 1000:.0f} ms")
if hasattr(brain, "cost_usd"):
    u = brain.usage
    print(f"Claude: {u['calls']} calls, tokens in {u['in']} + cached {u['cached']} + "
          f"cache written {u['written']}, out {u['out']}: ${brain.cost_usd():.4f} "
          f"(${brain.cost_usd() / max(1, u['calls']):.5f} per call)")
