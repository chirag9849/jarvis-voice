"""The lines the owner reads in phrase training (jarvis.phrase_train), and what Jarvis
should do with each one.

Design note: "give me a list of 30, 40 different [lines] that I need to say,
covering a lot of different stuff, and train my local model a little more on it"; 01:50:
"I'll do 30 to 40 of them at a time, slowly, so that you can build on top of it". So:
BATCH_1 is the first session, exactly as he got it; POOL holds the rest (about 200), from
which every later batch is chosen (phrase_train.plan_batch).

Each line carries:
  id      stable, e.g. "b1-07" (batch 1) or "mu05"; a repeat keeps the id
  cat     what it covers (CATEGORIES)
  text    exactly what he reads ("Hey Jarvis, ..." or an answer / "allowed" / stop word)
  names   ((name, kind), ...): names in it, for memory.names (Scribe's keyterms) and the
          "names heard right" check
  expect  what Jarvis should do (the bench, phrase_learn.bench_cases): see E()
  alts    rewordings used when a line comes back after a mistake

Nothing here runs anything; the checks are plain data.
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field

CATEGORIES = ("youtube", "video_control", "music", "netflix", "files", "screens", "devices",
              "web", "whatsapp", "confirm", "screen", "hinglish", "correction", "two_step",
              "answer", "talk", "jarvis", "stop")

_WAKE_RE = re.compile(r"^\s*hey[\s,]+jarvis\b[\s,.!?]*", re.I)


def E(tools, ctx=None, *checks, pending=None, last=None, via="brain", rule=None) -> dict:
    """An expectation.
    via "brain": the brain must pick one of `tools` (bench_brain's CONTEXTS key `ctx`),
      and every check must hold. A check is (path, op, value):
        path  an argument ("query"), "steps.1.args.n", "steps.0.tool", or "*" (all args)
        op    has (lower-case substring; a list = any of them), not (no such substring),
              eq, in (value is a list), is (True / False), tools (steps' tools, in order)
    pending (request, question): it answers Jarvis's question; last (tool, args, heard,
    did): the command just before (a correction).
    via "rule": a fixed phrase (commands.match) = rule (tool, args or None = any args).
    via "confirm": agent.confirms ("allowed, allowed"). via "stop": commands.says_stop."""
    return {"via": via, "tools": sorted(tools or ()), "ctx": ctx,
            "checks": [list(c) for c in checks], "pending": list(pending) if pending else None,
            "last": list(last) if last else None, "rule": list(rule) if rule else None}


@dataclass(frozen=True)
class Line:
    id: str
    cat: str
    text: str
    names: tuple = ()
    expect: dict = field(default_factory=dict, compare=False, hash=False)
    alts: tuple = ()

    @property
    def wake(self) -> bool:
        """Starts with "Hey Jarvis": its wake word part becomes a wake example."""
        return bool(_WAKE_RE.match(self.text))

    @property
    def kind(self) -> str:
        via = (self.expect or {}).get("via", "brain")
        if via in ("stop", "confirm"):
            return via
        if (self.expect or {}).get("pending"):
            return "answer"
        return "command" if self.wake else "talk"

    def variant(self, k: int) -> str:
        """The k-th way to say it: 0 = text, then the rewordings, round and round."""
        options = (self.text,) + tuple(self.alts)
        return options[k % len(options)]


def command_text(text: str) -> str:
    """What the brain gets: the words after "Hey Jarvis" (the listener cuts it off)."""
    return _WAKE_RE.sub("", text, count=1).strip()


def L(id_, cat, text, names=(), expect=None, alts=()) -> Line:
    return Line(id_, cat, text, tuple(tuple(n) for n in names), expect or E(()), tuple(alts))


_SIDE = ("Play a Sidemen video.", "Which Sidemen video? The latest one, or something specific?")
_WHICH = ("Play the YouTube video I was watching.", "Which one: SIDEMEN MAFIA IS BACK, or "
          "SIDEMEN FIRST TO ESCAPE THE MANSION, or Impractical Jokers: YouTuber Edition "
          "(Ft. KSI)?")
_PAUSE = ("action", "in", ["pause", "play_pause"])
_PLAY = ("action", "in", ["play", "play_pause"])
YT_CH, YT, SP, SP_ART, NF = ("YouTube channel", "YouTube", "Spotify", "Spotify artist",
                             "Netflix show")

# ---- batch 1: the owner's first 40 lines (2026-11-18 ~01:45), in his order -------------------

BATCH_1 = [
    L("b1-01", "youtube", "Hey Jarvis, open Think School on YouTube.", [("Think School", YT_CH)],
      E({"youtube_open"}, "live2156", ("query", "has", "think")),
      ["Hey Jarvis, show me Think School on YouTube."]),
    L("b1-02", "youtube", "Hey Jarvis, play the latest Sidemen video.", [("Sidemen", YT)],
      E({"youtube_play", "video"}, "tabs", ("newest", "is", True), ("query", "has", "sidemen")),
      ["Hey Jarvis, put on the newest Sidemen video."]),
    L("b1-03", "youtube", "Hey Jarvis, play the third video on this list.", (),
      E({"pick_video"}, "live2156", ("n", "eq", 3), ("screen", "is", True)),
      ["Hey Jarvis, play the third one on this page."]),
    L("b1-04", "youtube", "Hey Jarvis, search YouTube for Angry Ginge highlights.",
      [("Angry Ginge", YT)], E({"youtube_search"}, None, ("query", "has", "angry ginge")),
      ["Hey Jarvis, look up Angry Ginge highlights on YouTube."]),
    L("b1-05", "youtube", "Hey Jarvis, play CarryMinati's new video.", [("CarryMinati", YT)],
      E({"youtube_play", "video"}, None, ("query", "has", ["carryminati", "carry minati"]),
        ("newest", "is", True)),
      ["Hey Jarvis, play the latest CarryMinati video."]),
    L("b1-06", "video_control", "Hey Jarvis, go forward thirty seconds.", (),
      E({"app_control"}, "yt", ("action", "eq", "forward"), ("seconds", "eq", 30)),
      ["Hey Jarvis, skip ahead thirty seconds."]),
    L("b1-07", "two_step", "Hey Jarvis, turn on captions and make it full screen.", (),
      E({"steps"}, "yt", ("steps", "tools", ["app_control", "app_control"]),
        ("*", "has", "full_screen"), ("*", "has", ["captions", "subtitles"]))),
    L("b1-08", "video_control", "Hey Jarvis, set the speed to one and a half.", (),
      E({"app_control"}, "yt", ("action", "eq", "speed"), ("keys", "has", "1.5")),
      ["Hey Jarvis, play it at one and a half speed."]),
    L("b1-09", "video_control", "Hey Jarvis, pause the video.", (), E({"media"}, "yt", _PAUSE)),
    L("b1-10", "music", "Hey Jarvis, play Kesariya by Arijit Singh on Spotify.",
      [("Kesariya", SP), ("Arijit Singh", SP_ART)],
      E({"spotify_play"}, None, ("query", "has", "kesariya")),
      ["Hey Jarvis, put on Kesariya by Arijit Singh."]),
    L("b1-11", "music", "Hey Jarvis, play Seedhe Maut.", [("Seedhe Maut", SP)],
      E({"spotify_play"}, None, ("query", "has", "maut")),
      ["Hey Jarvis, play Seedhe Maut on Spotify."]),
    L("b1-12", "music", "Hey Jarvis, play Tum Hi Ho.", [("Tum Hi Ho", SP)],
      E({"spotify_play"}, None, ("query", "has", "tum hi ho")),
      ["Hey Jarvis, play Tum Hi Ho on Spotify."]),
    L("b1-13", "music", "Hey Jarvis, play my liked songs on shuffle.", (),
      E({"spotify_play", "steps"}, None, ("*", "has", "liked"))),
    L("b1-14", "music", "Hey Jarvis, next song.", (), E({"media"}, "spot", ("action", "eq", "next"))),
    L("b1-15", "music", "Hey Jarvis, play some Don Toliver.", [("Don Toliver", SP_ART)],
      E({"spotify_play"}, None, ("query", "has", "toliver")),
      ["Hey Jarvis, put on some Don Toliver."]),
    L("b1-16", "netflix", "Hey Jarvis, play Modern Family on Netflix.", [("Modern Family", NF)],
      E({"netflix_open"}, "nf", ("title", "has", "modern family"))),
    L("b1-17", "netflix", "Hey Jarvis, skip the intro.", (),
      E({"app_control"}, "nf_on", ("action", "eq", "skip_intro"))),
    L("b1-18", "files", "Hey Jarvis, play the next episode of Rick and Morty.",
      [("Rick and Morty", "show")], E({"next_episode", "open_place"}, "scr")),
    L("b1-19", "files", "Hey Jarvis, open my F drive.", (),
      E({"open_place", "open_app"}, None, ("*", "has", ["f:", "f drive"]))),
    L("b1-20", "screens", "Hey Jarvis, move Brave to my second monitor.", (),
      E({"window"}, "scr", ("action", "eq", "move"), ("monitor", "eq", 2))),
    L("b1-21", "screens", "Hey Jarvis, play this on monitor three.", (),
      E({"window"}, "live2113", ("action", "eq", "move"), ("monitor", "eq", 3))),
    L("b1-22", "devices", "Hey Jarvis, switch the speaker to my headphones.", (),
      E({"audio_output"}, None, ("device", "has", "headphone"))),
    L("b1-23", "devices", "Hey Jarvis, change the wifi to Priya Nair.",
      [("Priya Nair", "Wi-Fi network")],
      E({"wifi_connect"}, None, ("network", "has", "priya"))),
    L("b1-24", "whatsapp", "Hey Jarvis, open WhatsApp and show me Mom's chat.", (),
      E({"whatsapp_open"}, None, ("contact", "has", "mom"))),
    L("b1-25", "web", "Hey Jarvis, search Amazon for wireless earbuds.", (),
      E({"web_search"}, None, ("*", "has", "amazon"), ("query", "has", "earbuds"))),
    L("b1-26", "web", "Hey Jarvis, open ChatGPT in Brave.", (),
      E({"open_app"}, None, ("name", "has", "chatgpt"))),
    L("b1-27", "whatsapp", "Hey Jarvis, tell Mom on WhatsApp that I'll be home by nine.", (),
      E({"screen_task"}, None, ("to", "has", "mom"),
        ("message", "has", ["home by nine", "home by 9"]))),
    L("b1-28", "confirm", "Allowed, allowed.", (), E((), via="confirm")),
    L("b1-29", "screen", "Hey Jarvis, add this video to Watch Later.", (),
      E({"screen_task"}, "yt", ("goal", "has", "watch later"))),
    L("b1-30", "screen", "Hey Jarvis, turn on dark mode in YouTube.", (),
      E({"screen_task"}, "yt", ("goal", "has", "dark"))),
    L("b1-31", "hinglish", "Hey Jarvis, woh Sidemen wala video chala do.", [("Sidemen", YT)],
      E({"youtube_play", "video"}, "tabs", ("query", "has", "sidemen"), ("query", "not", "|"))),
    L("b1-32", "hinglish", "Hey Jarvis, gaana band karo.", (), E({"media"}, "spot", _PAUSE)),
    L("b1-33", "correction", "Hey Jarvis, no, I meant the Think School one.",
      [("Think School", YT_CH)],
      E({"youtube_play", "video", "youtube_open", "youtube_search"}, "tabs",
        ("query", "has", "think"),
        last=("video", {"query": "SIDEMEN FIRST TO ESCAPE THE MANSION"},
              "Play the Sidemen video.", "▶  SIDEMEN FIRST TO ESCAPE THE MANSION"))),
    L("b1-34", "two_step", "Hey Jarvis, exit full screen and play the second video.", (),
      E({"steps"}, "live2113", ("steps", "tools", ["app_control", "pick_video"]),
        ("steps.1.args.n", "eq", 2))),
    L("b1-35", "answer", "The latest one.", (),
      E({"youtube_play", "video"}, None, ("newest", "is", True), ("query", "has", "sidemen"),
        pending=_SIDE)),
    L("b1-36", "jarvis", "Hey Jarvis, how much have we spent this week?", (),
      E((), via="rule", rule=("spend", {"period": "week"}))),
    L("b1-37", "jarvis", "Hey Jarvis, resume ElevenLabs.", [("ElevenLabs", "app")],
      E((), via="rule", rule=("api_resume", {"api": "elevenlabs"}))),
    L("b1-38", "jarvis", "Hey Jarvis, what time is it?", (), E({"answer"})),
    L("b1-39", "jarvis", "Hey Jarvis, open Wispr Flow.", [("Wispr Flow", "app")],
      E({"dictate"}, "live2113")),
    L("b1-40", "stop", "Terminate.", (), E((), via="stop")),
]

# ---- the pool for later batches ----------------------------------------------------------------

POOL = BATCH_1 + [
    # YouTube
    L("yt01", "youtube", "Hey Jarvis, open MrBeast on YouTube.", [("MrBeast", YT_CH)],
      E({"youtube_open"}, "live2156", ("query", "has", ["mrbeast", "mr beast"]))),
    L("yt02", "youtube", "Hey Jarvis, play the latest MrBeast video.", [("MrBeast", YT)],
      E({"youtube_play", "video"}, None, ("newest", "is", True),
        ("query", "has", ["mrbeast", "mr beast"]))),
    L("yt03", "youtube", "Hey Jarvis, search YouTube for cold coffee recipe.", (),
      E({"youtube_search"}, None, ("query", "has", "cold coffee"))),
    L("yt04", "youtube", "Hey Jarvis, play the Sidemen video that's open.", [("Sidemen", YT)],
      E({"youtube_play", "video"}, "tabs", ("query", "has", "sidemen"))),
    L("yt05", "youtube", "Hey Jarvis, open Dhruv Rathee on YouTube.",
      [("Dhruv Rathee", YT_CH)], E({"youtube_open"}, None, ("query", "has", "dhruv"))),
    L("yt06", "youtube", "Hey Jarvis, play Samay Raina's latest video.", [("Samay Raina", YT)],
      E({"youtube_play", "video"}, None, ("query", "has", "samay"), ("newest", "is", True))),
    L("yt07", "youtube", "Hey Jarvis, play the second video on this page.", (),
      E({"pick_video"}, "live2156", ("n", "eq", 2), ("screen", "is", True))),
    L("yt08", "youtube", "Hey Jarvis, open Think School on YouTube and play the second video.",
      [("Think School", YT_CH)],
      E({"pick_video"}, "live2156", ("n", "eq", 2), ("query", "has", "think"))),
    L("yt09", "youtube", "Hey Jarvis, search YouTube for KSI boxing highlights.",
      [("KSI", YT)], E({"youtube_search"}, None, ("query", "has", "ksi"))),
    L("yt10", "youtube", "Hey Jarvis, play some Angry Ginge on YouTube.", [("Angry Ginge", YT)],
      E({"youtube_play", "video"}, None, ("query", "has", "angry ginge"))),
    L("yt11", "youtube", "Hey Jarvis, play Mark Rober's newest video.", [("Mark Rober", YT)],
      E({"youtube_play", "video"}, None, ("query", "has", "rober"), ("newest", "is", True))),
    L("yt12", "youtube", "Hey Jarvis, open YouTube.", (),
      E({"open_app"}, None, ("name", "has", "youtube"))),
    L("yt13", "youtube", "Hey Jarvis, play the first video on this list.", (),
      E({"pick_video"}, "live2156", ("n", "eq", 1), ("screen", "is", True))),
    L("yt14", "youtube", "Hey Jarvis, play the Impractical Jokers video.",
      [("Impractical Jokers", YT)],
      E({"youtube_play", "video"}, "yt", ("query", "has", "impractical"))),
    L("yt15", "youtube", "Hey Jarvis, search YouTube for Tanmay Bhat roasts.",
      [("Tanmay Bhat", YT)], E({"youtube_search"}, None, ("query", "has", "tanmay"))),
    L("yt16", "youtube", "Hey Jarvis, play the latest Marques Brownlee video.",
      [("Marques Brownlee", YT)],
      E({"youtube_play", "video"}, None, ("query", "has", "brownlee"), ("newest", "is", True))),
    L("yt17", "youtube", "Hey Jarvis, show me ohnepixel clips on YouTube.", [("ohnepixel", YT)],
      E({"youtube_search", "youtube_open", "youtube_play", "video"}, None,
        ("query", "has", "ohnepixel"))),
    L("yt18", "youtube", "Hey Jarvis, play the third YouTube tab.", (),
      E({"pick_video"}, "live2113", ("n", "eq", 3), ("tabs", "is", True))),
    # Video controls
    L("vc01", "video_control", "Hey Jarvis, go back ten seconds.", (),
      E({"app_control"}, "yt", ("action", "eq", "back"), ("seconds", "eq", 10))),
    L("vc02", "video_control", "Hey Jarvis, make it full screen.", (),
      E({"app_control"}, "yt", ("action", "eq", "full_screen"))),
    L("vc03", "video_control", "Hey Jarvis, exit full screen.", (),
      E({"app_control"}, "yt", ("action", "eq", "exit_full_screen"))),
    L("vc04", "video_control", "Hey Jarvis, turn off the captions.", (),
      E({"app_control"}, "yt", ("action", "in", ["captions", "subtitles"]))),
    L("vc05", "video_control", "Hey Jarvis, play it at double speed.", (),
      E({"app_control"}, "yt", ("action", "in", ["speed", "faster"]))),
    L("vc06", "video_control", "Hey Jarvis, back to normal speed.", (),
      E({"app_control"}, "yt", ("action", "in", ["speed", "slower"]))),
    L("vc07", "video_control", "Hey Jarvis, resume the video.", (),
      E({"media"}, "live1901", _PLAY)),
    L("vc08", "video_control", "Hey Jarvis, next video.", (),
      E({"app_control", "media"}, "yt", ("action", "eq", "next"))),
    L("vc09", "video_control", "Hey Jarvis, start this video from the beginning.", (),
      E({"app_control"}, "yt", ("action", "eq", "restart"))),
    L("vc10", "video_control", "Hey Jarvis, theatre mode.", (),
      E({"app_control"}, "yt", ("action", "eq", "theatre"))),
    L("vc11", "video_control", "Hey Jarvis, skip two minutes ahead.", (),
      E({"app_control"}, "yt", ("action", "eq", "forward"), ("seconds", "eq", 120))),
    L("vc12", "video_control", "Hey Jarvis, mute the video.", (),
      E({"app_control", "media"}, "yt", ("action", "eq", "mute"))),
    L("vc13", "video_control", "Hey Jarvis, turn the volume up.", (),
      E({"volume"}, None, ("direction", "eq", "up"))),
    L("vc14", "video_control", "Hey Jarvis, set the volume to forty.", (),
      E({"volume"}, None, ("direction", "eq", "set"), ("level", "eq", 40))),
    L("vc15", "video_control", "Hey Jarvis, stop the video.", (), E({"media"}, "yt", _PAUSE)),
    # Music
    L("mu01", "music", "Hey Jarvis, play Channa Mereya by Arijit Singh.",
      [("Channa Mereya", SP), ("Arijit Singh", SP_ART)],
      E({"spotify_play"}, None, ("query", "has", "channa"))),
    L("mu02", "music", "Hey Jarvis, play Apna Bana Le on Spotify.", [("Apna Bana Le", SP)],
      E({"spotify_play"}, None, ("query", "has", "apna bana"))),
    L("mu03", "music", "Hey Jarvis, play Raataan Lambiyan.", [("Raataan Lambiyan", SP)],
      E({"spotify_play"}, None, ("query", "has", ["raataan", "raatan", "lambiyan"]))),
    L("mu04", "music", "Hey Jarvis, play Kun Faya Kun.", [("Kun Faya Kun", SP)],
      E({"spotify_play"}, None, ("query", "has", "kun faya"))),
    L("mu05", "music", "Hey Jarvis, play Brown Munde by AP Dhillon.",
      [("Brown Munde", SP), ("AP Dhillon", SP_ART)],
      E({"spotify_play"}, None, ("query", "has", "munde"))),
    L("mu06", "music", "Hey Jarvis, play some AP Dhillon.", [("AP Dhillon", SP_ART)],
      E({"spotify_play"}, None, ("query", "has", "dhillon"))),
    L("mu07", "music", "Hey Jarvis, play Diljit Dosanjh on Spotify.",
      [("Diljit Dosanjh", SP_ART)], E({"spotify_play"}, None, ("query", "has", "diljit"))),
    L("mu08", "music", "Hey Jarvis, play Softly by Karan Aujla.",
      [("Softly", SP), ("Karan Aujla", SP_ART)],
      E({"spotify_play"}, None, ("query", "has", "softly"))),
    L("mu09", "music", "Hey Jarvis, play Pasoori.", [("Pasoori", SP)],
      E({"spotify_play"}, None, ("query", "has", "pasoori"))),
    L("mu10", "music", "Hey Jarvis, play some Arijit Singh songs.", [("Arijit Singh", SP_ART)],
      E({"spotify_play"}, None, ("query", "has", "arijit"))),
    L("mu11", "music", "Hey Jarvis, play Seedhe Maut on Spotify.", [("Seedhe Maut", SP)],
      E({"spotify_play"}, None, ("query", "has", "maut"))),
    L("mu12", "music", "Hey Jarvis, play You by Don Toliver.", [("Don Toliver", SP_ART)],
      E({"spotify_play"}, None, ("query", "has", "toliver"))),
    L("mu13", "music", "Hey Jarvis, play Chemical by Post Malone.", [("Post Malone", SP_ART)],
      E({"spotify_play"}, None, ("query", "has", "chemical"))),
    L("mu14", "music", "Hey Jarvis, play some Travis Scott.", [("Travis Scott", SP_ART)],
      E({"spotify_play"}, None, ("query", "has", "travis"))),
    L("mu15", "music", "Hey Jarvis, pause the music.", (), E({"media"}, "spot", _PAUSE)),
    L("mu16", "music", "Hey Jarvis, resume Spotify.", (), E({"media", "spotify_resume"}, "nf")),
    L("mu17", "music", "Hey Jarvis, previous song.", (),
      E({"media", "app_control"}, "spot", ("action", "eq", "previous"))),
    L("mu18", "music", "Hey Jarvis, turn on shuffle.", (),
      E({"app_control"}, "spot", ("action", "eq", "shuffle"))),
    L("mu19", "music", "Hey Jarvis, like this song.", (),
      E({"app_control", "screen_task"}, "spot")),
    L("mu20", "music", "Hey Jarvis, play some lofi on Spotify.", (),
      E({"spotify_play"}, None, ("query", "has", "lofi"))),
    L("mu21", "music", "Hey Jarvis, play Tum Hi Ho on YouTube.", [("Tum Hi Ho", SP)],
      E({"youtube_play", "video"}, None, ("query", "has", "tum hi ho"))),
    L("mu22", "music", "Hey Jarvis, play Kesariya.", [("Kesariya", SP)],
      E({"spotify_play"}, None, ("query", "has", "kesariya"))),
    L("mu23", "music", "Hey Jarvis, play some music.", (),
      E({"spotify_resume", "media"}, None)),
    L("mu24", "music", "Hey Jarvis, play Excuses by AP Dhillon.", [("AP Dhillon", SP_ART)],
      E({"spotify_play"}, None, ("query", "has", "excuses"))),
    # Netflix
    L("nf01", "netflix", "Hey Jarvis, play Stranger Things on Netflix.",
      [("Stranger Things", NF)], E({"netflix_open"}, None, ("title", "has", "stranger"))),
    L("nf02", "netflix", "Hey Jarvis, play Netflix.", (), E({"media"}, "nf", _PLAY)),
    L("nf03", "netflix", "Hey Jarvis, pause Netflix.", (), E({"media"}, "nf_on", _PAUSE)),
    L("nf04", "netflix", "Hey Jarvis, next episode.", (),
      E({"app_control", "next_episode"}, "nf_on")),
    L("nf05", "netflix", "Hey Jarvis, turn on the subtitles on Netflix.", (),
      E({"app_control"}, "nf_on", ("action", "in", ["subtitles", "captions"]))),
    L("nf06", "netflix", "Hey Jarvis, open Kota Factory on Netflix.", [("Kota Factory", NF)],
      E({"netflix_open"}, None, ("title", "has", "kota"))),
    L("nf07", "netflix", "Hey Jarvis, play Money Heist on Netflix.", [("Money Heist", NF)],
      E({"netflix_open"}, None, ("title", "has", "money heist"))),
    L("nf08", "netflix", "Hey Jarvis, play Sacred Games.", [("Sacred Games", NF)],
      E({"netflix_open", "open_place", "youtube_play", "video"}, None,
        ("*", "has", "sacred games"))),
    L("nf09", "netflix", "Hey Jarvis, go back ten seconds on Netflix.", (),
      E({"app_control"}, "nf_on", ("action", "eq", "back"))),
    L("nf10", "netflix", "Hey Jarvis, change the Netflix audio to Hindi.", (),
      E({"screen_task"}, "nf_on", ("goal", "has", "hindi"))),
    L("nf11", "netflix", "Hey Jarvis, make Netflix full screen.", (),
      E({"app_control"}, "nf_on", ("action", "eq", "full_screen"))),
    L("nf12", "netflix", "Hey Jarvis, play Wednesday on Netflix.", [("Wednesday", NF)],
      E({"netflix_open"}, None, ("title", "has", "wednesday"))),
    L("nf13", "netflix", "Hey Jarvis, play Delhi Crime on Netflix.", [("Delhi Crime", NF)],
      E({"netflix_open"}, None, ("title", "has", "delhi crime"))),
    L("nf14", "netflix", "Hey Jarvis, show me the episodes list on Netflix.", (),
      E({"screen_task"}, "nf_on", ("goal", "has", "episode"))),
    # Files and the video player
    L("fi01", "files", "Hey Jarvis, open my movies folder.", (),
      E({"open_place"}, None, ("query", "has", "movie"))),
    L("fi02", "files", "Hey Jarvis, open my D drive.", (),
      E({"open_place", "open_app"}, None, ("*", "has", ["d:", "d drive"]))),
    L("fi03", "files", "Hey Jarvis, play the next episode.", (),
      E({"next_episode", "app_control"}, "vlc")),
    L("fi04", "files", "Hey Jarvis, open Modern Family season two from my F drive.",
      [("Modern Family", NF)], E({"open_place"}, None, ("query", "has", "modern family"))),
    L("fi05", "files", "Hey Jarvis, open my Downloads folder.", (),
      E({"open_place"}, None, ("query", "has", "download"))),
    L("fi06", "files", "Hey Jarvis, open This PC.", (), E({"open_app", "open_place"})),
    L("fi07", "files", "Hey Jarvis, pause VLC.", (), E({"media"}, "vlc", _PAUSE)),
    L("fi08", "files", "Hey Jarvis, open File Explorer.", (),
      E({"open_app"}, None, ("name", "has", "explorer"))),
    L("fi09", "files", "Hey Jarvis, play Rick and Morty from my drives.",
      [("Rick and Morty", "show")], E({"open_place"}, None, ("query", "has", "rick"))),
    L("fi10", "files", "Hey Jarvis, open my thesis folder.", (),
      E({"open_place"}, None, ("query", "has", "thesis"))),
    L("fi11", "files", "Hey Jarvis, make the video player full screen.", (),
      E({"app_control"}, "vlc", ("action", "eq", "full_screen"))),
    L("fi12", "files", "Hey Jarvis, skip ahead one minute in VLC.", (),
      E({"app_control"}, "vlc", ("action", "eq", "forward"), ("seconds", "eq", 60))),
    # Screens
    L("sc01", "screens", "Hey Jarvis, move Spotify to my first monitor.", (),
      E({"window"}, "scr", ("action", "eq", "move"), ("monitor", "eq", 1))),
    L("sc02", "screens", "Hey Jarvis, which monitor is which?", (),
      E({"window"}, "scr", ("action", "eq", "identify"))),
    L("sc03", "screens", "Hey Jarvis, open YouTube on the projector.", (),
      E({"open_app"}, "scr", ("monitor", "eq", 3))),
    L("sc04", "screens", "Hey Jarvis, maximize Brave.", (),
      E({"window"}, "scr", ("action", "eq", "maximize"))),
    L("sc05", "screens", "Hey Jarvis, minimize this window.", (),
      E({"window"}, "scr", ("action", "eq", "minimize"))),
    L("sc06", "screens", "Hey Jarvis, put this video on my second screen.", (),
      E({"window"}, "live2113", ("action", "eq", "move"), ("monitor", "eq", 2))),
    L("sc07", "screens", "Hey Jarvis, play Modern Family on monitor two.",
      [("Modern Family", NF)], E({"open_place", "netflix_open"}, "scr", ("monitor", "eq", 2))),
    L("sc08", "screens", "Hey Jarvis, move VLC to the projector.", (),
      E({"window"}, "scr", ("action", "eq", "move"), ("monitor", "eq", 3))),
    L("sc09", "screens", "Hey Jarvis, bring Spotify to the front.", (),
      E({"window", "open_app"}, "scr")),
    # Speaker and Wi-Fi
    L("dv01", "devices", "Hey Jarvis, switch the sound to my monitor speakers.", (),
      E({"audio_output", "ask"})),
    L("dv02", "devices", "Hey Jarvis, switch to my headphones.", (),
      E({"audio_output"}, None, ("device", "has", "headphone"))),
    L("dv03", "devices", "Hey Jarvis, connect to Dev's iPhone.",
      [("Dev's iPhone", "Wi-Fi network")],
      E({"wifi_connect"}, None, ("network", "has", "dev"))),
    L("dv04", "devices", "Hey Jarvis, switch the wifi back to Priya Nair.",
      [("Priya Nair", "Wi-Fi network")],
      E({"wifi_connect"}, None, ("network", "has", "priya"))),
    L("dv05", "devices", "Hey Jarvis, play the sound on my speakers.", (),
      E({"audio_output", "ask"})),
    L("dv06", "devices", "Hey Jarvis, use the Sound Slick headphones.",
      [("Sound Slick", "device")], E({"audio_output"}, None, ("device", "has", "sound slick"))),
    # The web
    L("wb01", "web", "Hey Jarvis, search Google for the India match score.", (),
      E({"web_search"}, None, ("query", "has", "india"))),
    L("wb02", "web", "Hey Jarvis, search Flipkart for running shoes.", (),
      E({"web_search"}, None, ("*", "has", "flipkart"))),
    L("wb03", "web", "Hey Jarvis, open Gmail.", (), E({"open_app"}, None, ("name", "has", "mail"))),
    L("wb04", "web", "Hey Jarvis, open Behance.", (),
      E({"open_app"}, None, ("name", "has", "behance"))),
    L("wb05", "web", "Hey Jarvis, open my Google Tasks.", (),
      E({"open_app"}, None, ("name", "has", "task"))),
    L("wb06", "web", "Hey Jarvis, search for the weather in Delhi.", (),
      E({"web_search", "answer"})),
    L("wb07", "web", "Hey Jarvis, open Claude.", (), E({"open_app"}, None, ("name", "has", "claude"))),
    L("wb08", "web", "Hey Jarvis, search Amazon for a phone stand.", (),
      E({"web_search"}, None, ("*", "has", "amazon"))),
    L("wb09", "web", "Hey Jarvis, look up how to make cold brew.", (),
      E({"web_search", "youtube_search"}, None, ("query", "has", "cold brew"))),
    L("wb10", "web", "Hey Jarvis, open Instagram in Brave.", (),
      E({"open_app"}, None, ("name", "has", "instagram"))),
    # WhatsApp (sending asks "allowed, allowed" first)
    L("wa01", "whatsapp", "Hey Jarvis, open WhatsApp.", (), E({"open_app", "whatsapp_open"})),
    L("wa02", "whatsapp", "Hey Jarvis, open my chat with Dad.", (),
      E({"whatsapp_open"}, None, ("contact", "has", "dad"))),
    L("wa03", "whatsapp", "Hey Jarvis, check my messages from Rohan.", (),
      E({"whatsapp_open"}, None, ("contact", "has", "rohan"))),
    L("wa04", "whatsapp", "Hey Jarvis, tell Rohan on WhatsApp that I'm running late.", (),
      E({"screen_task"}, None, ("to", "has", "rohan"), ("message", "has", "running late"))),
    L("wa05", "whatsapp", "Hey Jarvis, send Dad a WhatsApp saying I reached home.", (),
      E({"screen_task"}, None, ("to", "has", "dad"), ("message", "has", "reached home"))),
    L("wa06", "whatsapp", "Hey Jarvis, message Mom on WhatsApp that I'll call her later.", (),
      E({"screen_task"}, None, ("to", "has", "mom"), ("message", "has", "call her later"))),
    L("wa07", "whatsapp", "Hey Jarvis, show me Dev's chat.", (),
      E({"whatsapp_open"}, None, ("contact", "has", "dev"))),
    L("cf02", "confirm", "Yes, allowed, allowed.", (), E((), via="confirm")),
    L("cf03", "confirm", "Allowed. Allowed.", (), E((), via="confirm")),
    # On-screen jobs (screen_task) and the hard tier
    L("st01", "screen", "Hey Jarvis, set the YouTube quality to 1080p.", (),
      E({"screen_task"}, "yt", ("goal", "has", "1080"))),
    L("st02", "screen", "Hey Jarvis, click the skip ad button.", (), E({"screen_task"}, "yt")),
    L("st03", "screen", "Hey Jarvis, subscribe to this channel.", (),
      E({"screen_task"}, "yt", ("goal", "has", "subscribe"))),
    L("st04", "screen", "Hey Jarvis, show the queue in Spotify.", (),
      E({"screen_task"}, "spot", ("goal", "has", "queue"))),
    L("st05", "screen", "Hey Jarvis, close this tab.", (), E({"screen_task"}, "page")),
    L("st06", "screen", "Hey Jarvis, sort these results by upload date.", (),
      E({"screen_task"}, "live2156", ("goal", "has", "upload"))),
    L("st07", "screen", "Hey Jarvis, turn on Bluetooth.", (),
      E({"screen_task"}, None, ("goal", "has", "bluetooth"))),
    L("st08", "screen", "Hey Jarvis, switch the VLC subtitles to English.", (),
      E({"screen_task"}, "vlc", ("goal", "has", "english"))),
    L("st09", "screen", "Hey Jarvis, add this song to my playlist.", (),
      E({"screen_task", "app_control"}, "spot")),
    L("st10", "screen", "Hey Jarvis, buy the first one on Amazon.", (), E({"answer"}, "page")),
    # Hinglish
    L("hi01", "hinglish", "Hey Jarvis, agla gaana chala do.", (),
      E({"media", "app_control"}, "spot", ("action", "eq", "next"))),
    L("hi02", "hinglish", "Hey Jarvis, thoda aage karo.", (),
      E({"app_control"}, "yt", ("action", "eq", "forward"))),
    L("hi03", "hinglish", "Hey Jarvis, Kesariya chala do.", [("Kesariya", SP)],
      E({"spotify_play"}, None, ("query", "has", "kesariya"))),
    L("hi04", "hinglish", "Hey Jarvis, isko band kar do.", (), E({"media"}, "nf_on", _PAUSE)),
    L("hi05", "hinglish", "Hey Jarvis, awaaz badha do.", (),
      E({"volume"}, None, ("direction", "eq", "up"))),
    L("hi06", "hinglish", "Hey Jarvis, Netflix pe Modern Family laga do.", [("Modern Family", NF)],
      E({"netflix_open"}, None, ("title", "has", "modern family"))),
    L("hi07", "hinglish", "Hey Jarvis, YouTube pe Think School khol do.",
      [("Think School", YT_CH)],
      E({"youtube_open", "youtube_search"}, None, ("query", "has", "think"))),
    L("hi08", "hinglish", "Hey Jarvis, Tum Hi Ho laga do.", [("Tum Hi Ho", SP)],
      E({"spotify_play"}, None, ("query", "has", "tum hi ho"))),
    L("hi09", "hinglish", "Hey Jarvis, ruko.", (), E({"media"}, "yt", _PAUSE)),
    L("hi10", "hinglish", "Hey Jarvis, Seedhe Maut chala do.", [("Seedhe Maut", SP)],
      E({"spotify_play"}, None, ("query", "has", "maut"))),
    L("hi11", "hinglish", "Hey Jarvis, full screen kar do.", (),
      E({"app_control"}, "yt", ("action", "eq", "full_screen"))),
    L("hi12", "hinglish", "Hey Jarvis, kitna kharcha hua?", (),
      E((), via="rule", rule=("spend", None))),
    # Corrections
    L("co01", "correction", "Hey Jarvis, no, I meant Seedhe Maut.", [("Seedhe Maut", SP)],
      E({"spotify_play"}, None, ("query", "has", "maut"),
        last=("spotify_play", {"query": "See them out", "kind": "track"},
              "Play see them out.", "Spotify  ·  See Them Out"))),
    L("co02", "correction", "Hey Jarvis, undo that.", (),
      E({"app_control"}, "yt", ("action", "eq", "exit_full_screen"),
        last=("app_control", {"app": "youtube", "action": "full_screen"},
              "Make it full screen.", "YouTube  ·  Full screen"))),
    L("co03", "correction", "Hey Jarvis, no, the other Sidemen video.", [("Sidemen", YT)],
      E({"youtube_play", "video", "ask"}, "tabs",
        last=("video", {"query": "SIDEMEN MAFIA IS BACK"}, "Play the Sidemen video.",
              "▶  SIDEMEN MAFIA IS BACK"))),
    L("co04", "correction", "Hey Jarvis, not that one, I meant Angry Ginge.",
      [("Angry Ginge", YT)],
      E({"youtube_play", "video", "youtube_open", "youtube_search"}, None,
        ("query", "has", "ginge"),
        last=("youtube_play", {"query": "agri-change"}, "Play an agri-change video.",
              "▶  agri-change"))),
    L("co05", "correction", "Hey Jarvis, I said Kesariya, not Tum Hi Ho.",
      [("Kesariya", SP), ("Tum Hi Ho", SP)],
      E({"spotify_play"}, None, ("query", "has", "kesariya"),
        last=("spotify_play", {"query": "Tum Hi Ho", "kind": "track"}, "Play Tum Hi Ho.",
              "Spotify  ·  Tum Hi Ho"))),
    # Two things at once
    L("ts01", "two_step", "Hey Jarvis, pause the video and make it full screen.", (),
      E({"steps"}, "live2113", ("steps", "tools", ["media", "app_control"]))),
    L("ts02", "two_step", "Hey Jarvis, pause Spotify and play the latest Sidemen video.",
      [("Sidemen", YT)],
      E({"steps"}, "spot", ("steps.0.tool", "eq", "media"), ("*", "has", "sidemen"))),
    L("ts03", "two_step", "Hey Jarvis, open Netflix and play Modern Family.",
      [("Modern Family", NF)],
      E({"netflix_open", "steps"}, None, ("*", "has", "modern family"))),
    L("ts04", "two_step", "Hey Jarvis, move Brave to the projector and make it full screen.",
      (), E({"steps"}, "scr", ("steps.0.tool", "eq", "window"))),
    L("ts05", "two_step", "Hey Jarvis, turn off the captions and go back ten seconds.", (),
      E({"steps"}, "yt", ("steps", "tools", ["app_control", "app_control"]))),
    L("ts06", "two_step", "Hey Jarvis, open WhatsApp and Gmail.", (),
      E({"steps"}, None, ("*", "has", "gmail"))),
    # Answers to Jarvis's own questions (no "Hey Jarvis")
    L("an01", "answer", "The second one.", (),
      E({"youtube_play", "video"}, "tabs", ("query", "has", "mansion"), pending=_WHICH)),
    L("an02", "answer", "The one by Arijit Singh.", [("Arijit Singh", SP_ART)],
      E({"spotify_play"}, None, ("query", "has", "kesariya"),
        pending=("Play Kesariya.", "Which one: Kesariya by Arijit Singh, or Kesariya (Lofi)?"))),
    L("an03", "answer", "Modern Family.", [("Modern Family", NF)],
      E({"netflix_open"}, "nf", ("title", "has", "modern family"),
        pending=("Play Netflix.", "Which show?"))),
    L("an04", "answer", "Something specific, the mansion one.", (),
      E({"youtube_play", "video"}, "tabs", ("query", "has", "mansion"), pending=_SIDE)),
    L("an05", "answer", "Seedhe Maut.", [("Seedhe Maut", SP)],
      E({"spotify_play"}, None, ("query", "has", "maut"),
        pending=("Play a Punjabi song.", "Which song?"))),
    L("an06", "answer", "The first one.", (),
      E({"youtube_play", "video"}, "tabs", ("query", "has", "mafia"), pending=_WHICH)),
    # His own talk, not for Jarvis (good "not Hey Jarvis" examples too)
    L("tk01", "talk", "I think the Sidemen one was better.", [("Sidemen", YT)],
      E({"ignore"}, "tabs")),
    L("tk02", "talk", "We should watch Modern Family tonight.", [("Modern Family", NF)],
      E({"ignore"})),
    L("tk03", "talk", "Did you see the new Think School video?", [("Think School", YT_CH)],
      E({"ignore", "answer"})),
    L("tk04", "talk", "Hey, can you pass me the charger?", (), E({"ignore"})),
    # Jarvis's own phrases
    L("jv01", "jarvis", "Hey Jarvis, switch the theme.", (), E({"theme"})),
    L("jv02", "jarvis", "Hey Jarvis, how much Claude credit is left?", (),
      E((), via="rule", rule=("credit", None))),
    L("jv03", "jarvis", "Hey Jarvis, resume Claude.", (),
      E((), via="rule", rule=("api_resume", {"api": "anthropic"}))),
    L("jv04", "jarvis", "Hey Jarvis, how much have we spent today?", (),
      E((), via="rule", rule=("spend", {"period": "today"}))),
    L("jv05", "jarvis", "Hey Jarvis, what's the date today?", (), E({"answer"})),
    L("jv06", "jarvis", "Hey Jarvis, let me dictate something.", (), E({"dictate"}, "live2113")),
    L("jv07", "jarvis", "Hey Jarvis, remember that my movies are on the F drive.", (),
      E({"remember"}, None, ("text", "has", "movies"))),
    L("jv08", "jarvis", "Hey Jarvis, turn ElevenLabs back on.", [("ElevenLabs", "app")],
      E((), via="rule", rule=("api_resume", {"api": "elevenlabs"}))),
    L("jv09", "jarvis", "Hey Jarvis, my Claude credit is 80 dollars.", (),
      E((), via="rule", rule=("credit", None))),
    L("jv10", "jarvis", "Hey Jarvis, use the black and blue look.", (),
      E({"theme"}, None, ("name", "in", ["sui", "next"]))),
    # The stop word
    L("sp02", "stop", "Terminate, terminate.", (), E((), via="stop")),
    L("sp03", "stop", "Terminate that.", (), E((), via="stop")),
]

BY_ID = {ln.id: ln for ln in POOL}
assert len(BY_ID) == len(POOL), "duplicate line ids"


# ---- lines from his real use (phrase_train.plan_batch, part c) -------------------------------

TEMPLATES = {          # memory.names kind -> how he'd ask for it
    "YouTube channel": ("youtube", "Hey Jarvis, open {} on YouTube.",
                        lambda n: E({"youtube_open"}, None, ("query", "has", _key(n)))),
    "YouTube": ("youtube", "Hey Jarvis, play the latest {} video.",
                lambda n: E({"youtube_play", "video"}, None, ("query", "has", _key(n)),
                            ("newest", "is", True))),
    "Spotify artist": ("music", "Hey Jarvis, play some {}.",
                       lambda n: E({"spotify_play"}, None, ("query", "has", _key(n)))),
    "Netflix show": ("netflix", "Hey Jarvis, play {} on Netflix.",
                     lambda n: E({"netflix_open"}, None, ("title", "has", _key(n)))),
}
_DEFAULT_TEMPLATE = ("music", "Hey Jarvis, play {} on Spotify.",
                     lambda n: E({"spotify_play"}, None, ("query", "has", _key(n))))


def _key(name: str) -> str:
    """A part of the name a right answer must contain: its first word (lower case)."""
    words = re.findall(r"[a-z0-9]+", name.lower())
    return words[0] if words else name.lower()


def line_for_name(name: str, kind: str) -> Line | None:
    """A line asking for one of his names the way Jarvis learnt it (app._NAME_KIND kinds:
    YouTube channel, YouTube, Spotify, Spotify artist / album / playlist, Netflix show).
    None for other kinds (a Wi-Fi network or device name isn't something to "play")."""
    kind = str(kind or "")
    template = TEMPLATES.get(kind)
    if template is None and kind.startswith("Spotify"):
        template = _DEFAULT_TEMPLATE
    elif template is None and kind.startswith("YouTube"):
        template = TEMPLATES["YouTube"]
    if template is None or not re.search(r"[A-Za-z]", name or ""):
        return None
    cat, text, expect = template
    slug = re.sub(r"[^a-z0-9]+", "-", name.lower()).strip("-")
    return Line(f"name:{slug}", cat, text.format(name), ((name, kind),), expect(name))


def line_from_row(row: dict) -> Line:
    """A line as a batch index row stored it (lines made from his names aren't in POOL)."""
    if row.get("id") in BY_ID:
        return BY_ID[row["id"]]
    return Line(str(row.get("id")), str(row.get("cat", "youtube")), str(row.get("text", "")),
                tuple(tuple(n) for n in row.get("names") or ()), row.get("expect") or E(()))


# ---- checking an answer against an expectation ----------------------------------------------

def _get(args, path: str):
    if path == "*":
        import json
        return json.dumps(args, ensure_ascii=False).lower()
    cur = args
    for part in path.split("."):
        if isinstance(cur, list):
            try:
                cur = cur[int(part)]
            except (ValueError, IndexError):
                return None
        elif isinstance(cur, dict):
            cur = cur.get(part)
        else:
            return None
    return cur


def check_args(args: dict, checks: list) -> bool:
    """Do the brain's arguments pass every (path, op, value) check?"""
    for path, op, value in checks:
        if op == "tools":
            got = [s.get("tool") for s in (args or {}).get("steps", []) if isinstance(s, dict)]
            if got != list(value):
                return False
            continue
        got = _get(args or {}, path)
        if op == "has":
            options = value if isinstance(value, list) else [value]
            if not any(str(v).lower() in str(got if got is not None else "").lower()
                       for v in options):
                return False
        elif op == "not":
            if str(value).lower() in str(got if got is not None else "").lower():
                return False
        elif op == "eq":
            if got != value:
                return False
        elif op == "in":
            if got not in value:
                return False
        elif op == "is":
            if bool(got) is not bool(value):
                return False
        else:
            raise ValueError(f"unknown check {op!r}")
    return True


def fixed_phrase_ok(line: Line, heard: str) -> bool | None:
    """For a fixed phrase (rule / allowed / stop): does this hearing still work as one?
    None for lines the brain decides."""
    via = (line.expect or {}).get("via", "brain")
    if via == "brain" or not heard:
        return None if via == "brain" else False
    if via == "stop":
        from .commands import says_stop
        return says_stop(heard)
    if via == "confirm":
        from .agent import confirms
        return confirms(heard)
    from .commands import match
    got = match(heard, mode="model")          # normalize() drops a leading "Hey Jarvis"
    tool, args = (line.expect.get("rule") or [None, None])[:2]
    if not got or got[0] != tool:
        return False
    return args is None or all(got[1].get(k) == v for k, v in args.items())
