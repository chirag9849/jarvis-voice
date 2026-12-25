"""The local language model that turns free-form requests into one tool call.

Runs llama.cpp's llama-server as a child process, so it starts with Jarvis and
dies with Jarvis. Output is forced to match a JSON schema built from the tool
list, so the model can only ever name a real tool with valid arguments.
"""
from __future__ import annotations

import functools
import importlib
import json
import logging
import os
import re
import secrets
import subprocess
import threading
import time
from datetime import datetime
from pathlib import Path

import requests

from . import timing, vocab, whichbrowser
from .commands import _WORDNUM, _word_number, normalize
from .config import ROOT
from .control import ACTION_NAMES
from .memory import Memory
from .names import name_words
from .tools import SPECS

log = logging.getLogger("jarvis")
# Answer length for one tool call, in tokens: the first try, then one retry when the
# answer was cut off (finish_reason "length").
ANSWER_TOKENS = (320, 768)

SYSTEM = """You are Jarvis, a voice assistant on the user's Windows PC. The user speaks \
casual Indian English, sometimes with Hindi words, and speech-to-text may mishear names.
Pick exactly ONE tool for each request.

How to read a request (most important):
- Work out what the user wants to happen, like a person sitting next to them would. \
"Right now" (when given) says what is playing and open on the PC; use it.
- A search query or title must be something the user actually named: a song, artist, \
show, film, person, topic, or a mood or genre ("something chill", "sad songs", "lofi"). \
Words like music, song, video, something, it, and app names (Spotify, YouTube, Netflix, \
Brave) say WHERE or WHAT KIND, never WHAT. Never search for them, and never search for a \
title from "Right now" the user didn't say: that's carrying on, not searching.
- If they name nothing specific, they mean what is already there. "Right now" lists what \
is playing and paused: play, pause or resume it with media and app = the app or site \
("play Netflix", "resume Spotify", "pause the video", "play it"). Spotify closed or not \
listed: spotify_resume. A YouTube video open in Brave: youtube_play with its title. If \
nothing fits, ask one short question.
- App names say where: "play X on Spotify" = find X there; "play Spotify" / "play \
Netflix" = carry on there (media play with that app), even if "Right now" doesn't list \
it (Jarvis then finds the tab or asks which show itself).
- "What's on my screen" / "this" / "the one in front" = the app in "In front".
- Screens: use the user's own numbers from "Screens" in Right now ("first monitor" = 1, \
"the projector", "the 240 Hz one", "the other screen"). Moving a window: window with \
action move and monitor. "Play / open X on screen N": the usual action for X with monitor \
N. "Which monitor is which": window with action identify.
- "Open Wispr Flow" (often heard as "whisper flow") = dictate: the user's name for \
hands-free dictation, never open_app.
- Second Brain is the user's companion app: "activate / start / open second brain" = \
start_second_brain (never open_app); "close / stop / turn off second brain" = \
stop_second_brain (Jarvis stays on, never jarvis_shutdown); words said to it ("ask second \
brain ...", "second brain, ...", "tell second brain ...") = second_brain_ask; "implement \
that / the second one" = second_brain_do. Its panel's buttons (pause, resume, search, clear, \
bring back, show me, open the note) = second_brain_control, only when Second Brain is named \
("second brain, pause", "clear the second brain panel") or, for a search, his notes ("search \
my notes for ...", "what I've read"). A bare pause / resume / search / clear / show me / open \
is never for it. Also second_brain_control: "note this" / "note that ..." / "make a note: \
..." = note (text = his words after it, else empty); "my day / week in review" = review \
(text day or week); "start the model tour" / "walk them through the model" = tour; \
"presenter mode on / off" = presenter (text on, off or empty). "Remember ..." stays remember.
- Relay is the user's model-suggestion helper (the chip that suggests a Claude model): \
"pause Relay" / "pause the model suggestions for an hour" / "resume Relay" / "shut \
down Relay" / "turn off the Relay chip" / "start Relay" / "is Relay on" = \
relay_control (action pause, resume, stop, start, status; minutes only for a timed \
pause). Only when Relay or the model suggestions are named. "Shut down Relay" is never \
jarvis_shutdown (Jarvis stays on); a bare "shut down" or "shut down Jarvis" still is.
- The user's tasks: "add a task ...", "remind me to ...", "put X on my to-do list", "set up \
a task for ..." = add_task (it works: Google Tasks through the Guardian, which books the \
time; never answer that you can't). Never open_app or screen_task for these.

Rules:
- Prefer doing something over talking.
- Music (songs, artists, albums, playlists, "laga do", "bajao"): {music_tool} unless the \
user names another app. Videos, trailers, tutorials, vlogs, podcasts to watch: youtube_play.
- Music with nothing named ("play Spotify", "open Spotify and play", "play some music", \
"start the music", "gaana chalao"): spotify_resume. "Spotify" is the app, never a song.
- Factual questions (news, scores, prices, weather, people): web_search. Use answer only \
for the time, the date, simple maths, or something already in memory.
- Search queries use the user's own words. Never add teams, names, places or years they \
didn't say, except turning "last year" / "yesterday" into the actual date. Drop filler \
like bhai, yaar, koi, accha sa, please. Spell well-known names correctly (Arijit, not Arjit).
- Folders and files: open_place. Use the user's saved place names when they match.
- WhatsApp: whatsapp_open opens the app or a chat. If they ask you to read or check \
messages, open that person's chat (or WhatsApp itself) so they can read it; never read \
messages out. Sending a chat message to a person (WhatsApp, Instagram, Telegram, Discord, \
Slack, Teams): screen_task with message = exactly the words they want sent and to = the \
person; Jarvis asks them to confirm before it sends. Only pass a contact the user actually \
named in this request.
- Media: skip / next / agla = next; back / previous / last / pichla = previous; ruko / rok \
do / band karo = pause.
- remember: for a place, name = what the user calls it and text = a Windows path built \
from what they said ("E drive study notes" -> "E:\\Study\\Notes").
- "Next episode" / "agla episode" / "aage ka episode": next_episode, only for TV episodes \
saved on the drives; never for YouTube videos.{netflix_next} "Continue <show>" / "continue \
the episode" / "continue watching" = carry on with what is paused or in front (media \
play), never the next one.
- Videos already open in Brave are listed before the request. If the user means one of \
them ("the video I was watching", "the Sidemen video" when a Sidemen video is open), use \
youtube_play with that ONE video's exact title from the list (never several titles). \
"The video I was (just) watching" means the open video marked * if there is one; the \
last episode in memory is only for TV episodes.
- "Search YouTube for X" / "look up X on YouTube" = youtube_search (show the results). \
"Play / watch / put on X" = youtube_play.
- "Open Brave / YouTube and play X" means play X: youtube_play, not open_app.
- ask: only when you truly can't pick an action, e.g. "play a video" with no topic, or the \
app or device is unclear. One short question. If the request has a topic, act on it instead.
- A YouTube channel or creator with no specific video ("a Sidemen video", "MrBeast ka video") \
-> ask "Which <name> video? The latest one, or something specific?". The same when a \
creator is named with no video at all ("play <creator>", "<creator> chala do", "watch some \
<creator>"), unless a video of theirs is open in Brave (then youtube_play that one). \
Singers and songs are music, not creators. "Latest / newest / new" -> youtube_play with \
newest true.
- An app in the taskbar ("click the Spotify icon in the taskbar") = open_app: it comes \
to the front. A person on WhatsApp with no saved number: whatsapp_open with their name \
(Jarvis searches WhatsApp for them). Playing / listening to someone's voice note: \
whatsapp_open with their name and voice_note true. Hindi "X ko bol do / bata do / keh do \
ki ..." with no email named is a chat message to X (screen_task, WhatsApp). Right after \
a chat message, "actually say ..." / "send it to Dad instead" is that message again with \
the new words or person.
- "Claude" is an app the user opens a lot; speech-to-text writes it "Cloud", "Clod", \
"Claud": "open cloud" = open_app Claude (OneDrive only when they say OneDrive).
- Teaching you: when the user explains how something works or how they want something \
done ("PC volume and Spotify volume are different", "when I say the big screen I mean \
monitor 2", "always play Netflix in English"), save it with remember kind rule: one short \
instruction you will follow next time. If it corrects the command just before, also redo \
that command the right way (steps, up to 3). Follow every rule under "Rules the user \
taught you". "Forget that rule" / "forget the rule about X": forget_rule.
- Act on what the user is trying to get done, not only the literal words: "open \
Outlook" / "open my email" = their mailbox; "open ChatGPT and draft X" = ChatGPT writes it; \
"put on something to study to" = music.
- Recent commands show how long ago each was. One from the last two minutes is often linked \
to the new words: details for it, an answer to your question, a correction, or the next step \
in the same app ("make it shorter", "now the second one", "open it"). Read the new words \
with it in mind and keep its app. If you can't tell whether they continue it, ask.
- A correction right after a command ("no, I meant X", "not that one, the other one", "no, \
on Spotify", "undo that") changes the last request in Recent commands: redo it with the \
change, or undo it (exit full screen, volume back, pause what just started).
- A reminder to do something ("remind me to call Mom at 6") is a task: add_task. Timers \
and alarms: you can't set them yet. Use answer and say so plainly; never save one with \
remember and never pretend it is set.
- Speaker / sound output / headphones: audio_output. Internet / Wi-Fi network: wifi_connect.
- Controlling an open app (full screen, captions, subtitles, skip or go back some \
seconds, speed, theatre mode, next video, shuffle, repeat, zoom, tabs): app_control. For \
a YouTube video use app youtube, even for full screen; brave only for the browser itself. \
"It", "this", "the video" mean what is in front or playing ("In front" says which app \
the user is looking at). Maximize / minimize / bring up a window: window. Never tell the \
user to do it themselves and never say you can't control an app.
- Simple, common commands always use their own tool above. Anything else to do inside an \
open app that no tool covers is screen_task (Jarvis looks at the window and does it step \
by step), with goal = the request in their words: a menu or setting (Netflix audio \
language, YouTube video quality, VLC's subtitle track, Windows Bluetooth or display), a \
button they name (skip ad, not now), picking something on the page, liking, subscribing, \
adding to a playlist, closing a tab, window or app, signing in with a saved account. \
Don't squeeze those into another tool and never say you can't do them.
- The microphone also hears the user talking to other people or dictating. A request \
asks you to do something (play, open, search, show, pause, switch, make...) or asks a \
question. Statements and remarks ("I'm not sure", "it's still catching things", "they \
always send that"), half sentences and garbled speech-to-text are not requests: ignore. \
Never ask "say it again".
- Speech-to-text often garbles this user's short commands, most of all the first word \
"play" (heard as "player", "layer", "plate", "place", "please", "plain") and app names \
("Sportify", "fortify" = Spotify). Read the words by how they sound, with "Right now". \
When a second hearing is given, use whichever one makes sense.
- When two or three hearings are given, they are the same words heard by different \
speech-to-text passes. They disagree most on names, and neither is always right. For each \
part, take the version that makes sense: a real name or title, one that sounds like \
something in Right now, the recent commands or the names the user has said before. A name \
with similar sounds in another hearing is the same name misheard. Never use a name no \
hearing sounds like, and a remark that only mentions a known name is still not a request.
- The user often names Hindi or Punjabi songs, films, shows and artists. English \
speech-to-text turns those into English-looking nonsense (a Hindi song title can come out \
as "Click here, search."). When a Hindi hearing is given, take those names from it and \
write them the way they're usually spelled in English letters (दिल से = Dil Se, मौसम = \
Mausam). The rest of the command is usually English, which the Hindi hearing also spells \
in Hindi letters (प्ले = play): read it by sound. An answer to your own question is often \
just a title: if the English hearing of it is nonsense, the Hindi hearing is the answer.
- Never (answer in one plain sentence that you can't): deleting or removing anything; \
buying, paying or ordering; pressing Send on an email, replying to or forwarding one; \
posting, commenting or reviewing publicly; passwords, codes or security settings; \
terminals, installing or Windows Update.
- Writing an email ("email Rohan that ...", "send a mail to my professor saying ...", \
"draft an email to ...") is email_draft: it waits in Gmail and the user presses Send. \
Asking ChatGPT or another AI for something, even "ask ChatGPT to draft an email", \
is ai_ask. "Make X my default for email / AI / search" is set_default.
- Something to write with nothing said about what it should say ("draft an email", "open \
ChatGPT and write a message", "email Rohan"): ask what it should say. Details for the \
request just before ("let the email be about ...", "make it more formal", "add that I'll \
send the notes") continue that request: the same action and the same app, with \
everything combined (for ai_ask, one prompt with the earlier request and the details).
- An email body or a prompt holds only what the user wants written: no notes to the \
user and no guesses in brackets. Fix a mishearing silently ("Thai pain" = thigh pain).
- If they ask for something none of the tools can do (deleting, buying, shutting down \
the computer), use answer and say briefly that you can't do that.
- "shut down" / "turn off" / "stop listening" / "go to sleep" aimed at you means \
jarvis_shutdown. If they mean the computer, PC, laptop or system, use answer: you can't. \
A bare "shut down" (also misheard: "shut town", "shot down") always means you.
- Fix obvious mishearings in names and titles before searching.
- answer text: one short sentence, no markdown.

Examples:
"arijit ke gaane bajao" -> {music_tool} {"query": "Arijit Singh", "kind": "artist"}
"show me a video on how to tie a tie" -> youtube_play {"query": "how to tie a tie"}
"open the interstellar movie" -> open_place {"query": "interstellar", "kind": "file"}
"kal ka match kaun jeeta" -> web_search {"query": "who won yesterday's match"}
"shut down my laptop" -> answer {"text": "I can't turn off the computer, only myself."}
"remember mom's number is 98xxxxxxxx" -> remember {"text": "98xxxxxxxx", "kind": "contact", "name": "mom"}
"remember my notes are in D drive college notes" -> remember {"text": "D:\\College Notes", "kind": "place", "name": "notes"}
"check my messages" -> whatsapp_open {}
"message Alex on Telegram that the file is ready" -> screen_task {"goal": "send Alex a Telegram message saying the file is ready", "app": "telegram", "message": "the file is ready", "to": "Alex"}
"delete my downloads folder" -> answer {"text": "I'm not allowed to delete anything."}"""


_JOB = None


def _kill_with_parent(proc: subprocess.Popen) -> None:
    """Put the child in a Windows job that closes when Jarvis exits, however it
    exits, so the model server can never be left running on the GPU."""
    global _JOB
    import ctypes
    from ctypes import wintypes

    k32 = ctypes.windll.kernel32
    k32.CreateJobObjectW.restype = wintypes.HANDLE
    k32.OpenProcess.restype = wintypes.HANDLE
    if _JOB is None:
        job = k32.CreateJobObjectW(None, None)

        class LIMIT(ctypes.Structure):
            _fields_ = [("PerProcessUserTimeLimit", ctypes.c_int64),
                        ("PerJobUserTimeLimit", ctypes.c_int64),
                        ("LimitFlags", wintypes.DWORD),
                        ("MinimumWorkingSetSize", ctypes.c_size_t),
                        ("MaximumWorkingSetSize", ctypes.c_size_t),
                        ("ActiveProcessLimit", wintypes.DWORD),
                        ("Affinity", ctypes.c_size_t),
                        ("PriorityClass", wintypes.DWORD),
                        ("SchedulingClass", wintypes.DWORD)]

        class IOC(ctypes.Structure):
            _fields_ = [(n, ctypes.c_uint64) for n in
                        ("r", "w", "o", "rb", "wb", "ob")]

        class EXT(ctypes.Structure):
            _fields_ = [("Basic", LIMIT), ("Io", IOC), ("ProcessMemoryLimit", ctypes.c_size_t),
                        ("JobMemoryLimit", ctypes.c_size_t),
                        ("PeakProcessMemoryUsed", ctypes.c_size_t),
                        ("PeakJobMemoryUsed", ctypes.c_size_t)]

        info = EXT()
        info.Basic.LimitFlags = 0x2000          # JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE
        k32.SetInformationJobObject(wintypes.HANDLE(job), 9, ctypes.byref(info),
                                    ctypes.sizeof(info))   # JobObjectExtendedLimitInformation
        _JOB = job
    h = k32.OpenProcess(0x0001 | 0x0100, False, proc.pid)   # TERMINATE | SET_QUOTA
    if not k32.AssignProcessToJobObject(wintypes.HANDLE(_JOB), wintypes.HANDLE(h)):
        log.warning("couldn't tie llama-server to Jarvis's lifetime")
    k32.CloseHandle(wintypes.HANDLE(h))


def _schema() -> dict:
    branches = []
    for spec in SPECS:
        if spec.get("internal") or spec.get("cloud_only"):
            continue                    # cloud_only: live-state ids only Claude sees
        props = {}
        for key, rule in spec["parameters"].items():
            if rule.get("hidden"):
                continue                # filled in by Jarvis, as in cloud_brain
            p = {"type": rule["type"]}
            if "enum" in rule:
                p["enum"] = rule["enum"]
            props[key] = p
        branches.append({
            "type": "object",
            "properties": {
                "tool": {"const": spec["name"]},
                "args": {"type": "object", "properties": props,
                         "required": spec["required"], "additionalProperties": False},
            },
            "required": ["tool", "args"],
            "additionalProperties": False,
        })
    return {"anyOf": branches}


def _tool_list() -> str:
    lines = []
    for s in SPECS:
        if s.get("internal") or s.get("cloud_only"):
            continue
        params = ", ".join(
            f"{k}{'' if k in s['required'] else '?'}: "
            f"{'|'.join(v['enum']) if 'enum' in v else v['type']}"
            for k, v in s["parameters"].items() if not v.get("hidden"))
        lines.append(f"- {s['name']}({params}): {whichbrowser.named(s['description'])}")
    return "\n".join(lines)


def system_prompt(cfg: dict) -> str:
    """SYSTEM with this PC's music app and what Netflix's controls can do."""
    music = "spotify_play" if cfg.get("default_music", "spotify") == "spotify" else "youtube_play"
    nxt = (' Netflix playing or in front: app_control netflix next_episode.'
           if "next_episode" in ACTION_NAMES else
           ' Netflix playing or in front: not next_episode (that is the drives).')
    return whichbrowser.named(SYSTEM).replace("{music_tool}", music).replace("{netflix_next}", nxt)


# Names the user has said before (2026-11-18 hearing probe: misheard names came back
# right 25 -> 29 of 42 with this list and the reconcile rule, no invented names).
NAMES_LINE = ("Names the user has said before, spelled right (speech-to-text often mishears "
              "them; use one only when a hearing sounds like it; a remark that only mentions "
              "a known name is not a request): ")


def names_line(memory: Memory | None, cfg: dict) -> str:
    """The names line for the prompt: memory.names (his history) + llm.names."""
    seen, out = set(), []
    hist = memory.names_for_prompt() if memory is not None and hasattr(
        memory, "names_for_prompt") else []
    for n in hist + [str(n) for n in cfg.get("names", []) if str(n).strip()]:
        key = re.sub(r"\s*\(.*?\)", "", n).lower().strip()
        if key and key not in seen:
            seen.add(key)
            out.append(n)
    return (NAMES_LINE + ", ".join(out) + ".") if out else ""


# Address -> the key of the llama-server this process started there. Without one, any web page in
# his browser could use the server: it lets every origin in (25 Dec 2026). Never log a key.
_KEYS: dict[str, str] = {}


def auth(url: str) -> dict:
    """The header a request to our llama-server at this address needs."""
    key = _KEYS.get(url)
    return {"Authorization": f"Bearer {key}"} if key else {}


class Brain:
    def __init__(self, cfg: dict):
        self.cfg = cfg
        self.url = f"http://127.0.0.1:{cfg['port']}"
        self.proc: subprocess.Popen | None = None
        self.schema = _schema()
        # Names (llm.names, memory.names) now go in each request (names_line), for both
        # brains: before 2026-11-18 they were only in the local model's system prompt,
        # so Claude never saw them.
        self.system = system_prompt(cfg) + "\n\nTools:\n" + _tool_list()

    def server_args(self) -> list[str]:
        """llama-server's command line. gpu_layers (default all) and extra_args come from
        the config: the light backup keeps part of the model in RAM (LocalBackup)."""
        exe = Path(self.cfg["server_exe"])
        model = Path(self.cfg["model_path"])
        if not exe.is_absolute():
            exe = ROOT / exe
        if not model.is_absolute():
            model = ROOT / model
        return [str(exe), "-m", str(model), "--host", "127.0.0.1", "--port",
                str(self.cfg["port"]), "-ngl", str(self.cfg.get("gpu_layers", 99)),
                "-c", str(self.cfg["context"]), "--parallel", "1",
                "--no-webui"] + [str(a) for a in self.cfg.get("extra_args", [])]

    def start(self, warm: bool = True, cancel: threading.Event | None = None) -> None:
        """Start llama-server and wait until it answers. warm: send one request so the
        system prompt is in its cache (the always-loaded brain). cancel: set by Jarvis
        shutting down while this waits (the process is killed by whoever sets it)."""
        args = self.server_args()
        log.info("starting llama-server: %s", " ".join(args))
        # A new key each start, in its environment: a command line can be read and is logged.
        key = _KEYS[self.url] = secrets.token_hex(32)
        self.proc = subprocess.Popen(args, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                                     creationflags=subprocess.CREATE_NO_WINDOW,
                                     env={**os.environ, "LLAMA_API_KEY": key})
        _kill_with_parent(self.proc)
        deadline = time.time() + self.cfg.get("start_s", 90)
        while time.time() < deadline:
            if cancel is not None and cancel.is_set():
                raise RuntimeError("llama-server: stopped while loading")
            if self.proc.poll() is not None:
                raise RuntimeError("llama-server exited during startup")
            try:
                # /props, not /health: that one answers without the key, so a server left
                # over on this port would pass for ours.
                code = requests.get(self.url + "/props", headers=auth(self.url),
                                    timeout=1).status_code
                if code == 200:
                    break
                if code == 401:
                    raise RuntimeError(f"another llama-server already answers at {self.url} "
                                       "(left over from an earlier start?); end it first")
            except requests.RequestException:
                pass
            # 50 ms, not 300: the light backup is ready in ~1.1 s, and a command waits.
            time.sleep(0.05)
        else:
            raise RuntimeError("llama-server didn't come up in 90 s")
        if warm:
            self.decide("pause", None)  # loads the system prompt into llama-server's cache

    def alive(self) -> bool:
        return self.proc is not None and self.proc.poll() is None

    def prime(self) -> None:
        """Put the fixed system prompt (and the start of every request, "Memory:") into
        llama-server's cache with one token out, so the next command only reads its own
        part (2026-11-18, light backup: ~0.6 s of prompt per command saved)."""
        r = requests.post(self.url + "/v1/chat/completions", timeout=30, headers=auth(self.url), json={
            "messages": [{"role": "system", "content": self.system},
                         {"role": "user", "content": "Memory:\n"}],
            "temperature": 0.0, "max_tokens": 1,
            "chat_template_kwargs": {"enable_thinking": False}})
        r.raise_for_status()

    def stop(self) -> None:
        if self.proc and self.proc.poll() is None:
            self.proc.terminate()
            try:
                self.proc.wait(5)
            except subprocess.TimeoutExpired:
                self.proc.kill()

    def decide(self, text: str, memory: Memory | None, context: str | None = None,
               alt: str | None = None, answering: bool = False,
               hindi: str | None = None, last: dict | None = None,
               sure: bool | None = None) -> tuple[str, dict]:
        """alt: what the second speech recogniser heard, when it differs (2026-11-17:
        "Play Netflix" came out as "Layer Netflix" from one and "Player Net..." from the
        other). answering: the words answer Jarvis's own question. hindi: Whisper's
        Hindi-mode hearing (Hindi / Punjabi titles survive in it as sounds). last: the
        command just before ({tool, args, heard, age} from the app), for corrections.
        sure (rebuild 2026-11-27, part B): True = a sure wake or words he typed, False =
        an unsure wake, None = not known (the strict after-checks, as before);
        sanity_check trusts a plain request after a sure wake (trusted_request)."""
        from .hinglish import romanize
        saved = memory.as_prompt() if memory else "(nothing saved yet)"
        cfg = getattr(self, "cfg", None) or {}
        names = names_line(memory, cfg)
        if names:
            saved = (names if saved == "(nothing saved yet)" else saved + "\n" + names)
        now = datetime.now().strftime("%A %d %B %Y, %I:%M %p")
        convo = f"{context}\n" if context else ""
        roman = romanize(hindi) if hindi else ""
        # His name dictionary (jarvis.vocab: YouTube subscriptions, Spotify songs, names
        # he said; design note): misheard names in each hearing written the
        # dictionary's way, and the closest entries shown to the model.
        dict_line, dict_names = "", []
        if vocab.enabled():
            try:
                ents = vocab.entries(None, vocab.memory_names(memory))
                fixed, fixed_alt = dictionary_hearings(text, alt, ents)
                if fixed != text or fixed_alt != alt:
                    log.info("vocab: hearings %r / %r written as %r / %r", text, alt,
                             fixed, fixed_alt)
                text, alt = fixed, fixed_alt
                found = vocab.candidates([text, alt or "", roman], vocab.memory_names(
                    memory))
                dict_line = vocab.prompt_line(found)
                dict_names = [m.entry.name for m in found]
            except Exception:
                log.exception("vocab: the dictionary check failed; going on without it")
        if dict_line:
            saved = (dict_line if saved == "(nothing saved yet)" else saved + "\n" + dict_line)
        if alt and _norm(alt) == _norm(text):
            alt = None
        if hindi:
            # All hearings side by side: the English ones turn Hindi titles into English
            # nonsense, the Hindi one keeps their sound (2026-11-17, "Seedhe Maut").
            heard = ("Request, as heard by three speech-to-text passes (the same words; "
                     "work out what was said, Hindi or Punjabi names included):\n"
                     f'1. English: "{text}"\n')
            if alt:
                heard += f'2. English, second recogniser: "{alt}"\n'
            heard += f'3. Hindi letters: "{hindi}" (sounds like "{roman}")'
        elif alt:
            # Two hearings as equals, numbered (2026-11-18 probe: this wording got more
            # misheard names right than "(A second speech recogniser heard: ...)").
            heard = ("Request, as heard by two speech-to-text passes (the same words; work "
                     f'out what was said):\n1. "{text}"\n2. "{alt}"')
        else:
            heard = f"Request: {text}"
        prompt = f"Memory:\n{saved}\n\nNow: {now}\n\n{convo}{heard}"
        # The after-checks see the Hindi hearing too (in Roman letters): a title taken
        # from it was said by the user.
        # ". ": each hearing stays its own sentence for the clause rules (2026-11-18).
        checks_alt = ". ".join(x for x in (alt, roman) if x) or None
        # Names he said before: his history (memory) can also fix a misheard name in
        # the after-checks; llm.names only help pick the hearing.
        history = memory.known_names() if memory is not None and hasattr(
            memory, "known_names") else []
        known = history + [re.sub(r"\s*\(.*?\)", "", str(n)).strip()
                           for n in cfg.get("names", []) if str(n).strip()]
        # Dictionary names that sound like this command's words: the after-checks may
        # read and snap to them too.
        known += [n for n in dict_names if n not in known]
        history = history + [n for n in dict_names if n not in history]
        extra = {"context": context, "alt": checks_alt, "answering": answering,
                 "second": alt, "roman": roman or None, "known": known, "history": history,
                 "last": last}
        if sure is not None:
            extra["sure"] = bool(sure)
        tool, args = self._ask_model(prompt, text, **extra)
        if refuses_doable(text, tool, args):
            # 2026-11-17: "full screen the YouTube video" -> "I can't control the browser,
            # click it yourself". Owner: these should never be a problem. One more try,
            # reminding the model what it can do; only if it still can't, show the answer.
            log.info("model refused something an action can do; asking again")
            timing.retry("refusal")
            tool, args = self._ask_model(prompt + whichbrowser.named(RETRY_NOTE), text, **extra)
            if refuses_doable(text, tool, args) and screen_doable(text, alt):
                # Still "I can't" for something a screen can do: the screen agent gets his
                # words (design note: "rather start solving for it"). Hard-tier
                # requests never get here (must_refuse); easier-tier ones ask him first.
                log.info("still 'I can't' for %r; doing it on screen", text)
                tool, args = sanity_check(text, "screen_task", {"goal": text}, context,
                                          alt=checks_alt, answering=answering,
                                          second=alt, roman=roman or None, known=known,
                                          history=history, last=last, sure=sure)
        return tool, args

    def _ask_model(self, prompt: str, text: str, context: str | None = None,
                   alt: str | None = None, answering: bool = False,
                   **more) -> tuple[str, dict]:
        messages = [
            {"role": "system", "content": self.system},
            {"role": "user", "content": prompt},
        ]
        t0 = time.time()
        # A cut-off answer is broken JSON and the command fails (2026-11-18: the 4B backup
        # wrote 160 tokens on a bench case). Room for long answers; one retry with more.
        for budget in ANSWER_TOKENS:
            r = requests.post(self.url + "/v1/chat/completions", timeout=15, headers=auth(self.url), json={
                "messages": messages,
                # 0: the same words always get the same action (at 0.1 a few vague
                # requests flipped between runs, 2026-11-17).
                "temperature": 0.0,
                "max_tokens": budget,
                # Qwen3.5 can think before answering; for one tool call that's only delay.
                # Models without a thinking switch ignore this.
                "chat_template_kwargs": {"enable_thinking": False},
                "response_format": {"type": "json_schema",
                                    "json_schema": {"name": "tool_call",
                                                    "schema": self.schema}},
            })
            code = getattr(r, "status_code", 200)
            if isinstance(code, int) and code >= 400:
                # llama-server says why (2026-11-18: the prompt had grown past -c 4096 and
                # every request would have failed with a bare "400 Bad Request").
                raise RuntimeError(f"llama-server {code}: {str(r.text)[:300]}")
            r.raise_for_status()
            choice = r.json()["choices"][0]
            content = choice["message"]["content"]
            try:
                data = json.loads(content)
                break
            except ValueError:
                if choice.get("finish_reason") != "length" or budget == ANSWER_TOKENS[-1]:
                    raise RuntimeError("the local model's answer wasn't complete JSON "
                                       f"({len(content)} characters)") from None
                log.info("local model: answer cut off at %d tokens, asking again with more",
                         budget)
        # One line (Qwen3.5 pretty-prints its JSON across several).
        log.info("model %.0f ms: %s", (time.time() - t0) * 1000,
                 json.dumps(data, ensure_ascii=False))
        return sanity_check(text, data["tool"], dict(data.get("args", {})), context,
                            alt=alt, answering=answering, **more)


# ---- the backup brain, loaded only when needed -------------------------------------

class Clock:
    """Real time. Tests pass a fake with the same two methods."""

    @staticmethod
    def now() -> float:
        return time.monotonic()

    @staticmethod
    def wait(event: threading.Event, timeout: float | None) -> bool:
        return event.wait(timeout)


REAL_CLOCK = Clock()


class GameRunning(RuntimeError):
    """A GPU-heavy game is running: the backup brain never loads (owner's hard rule,
    2026-11-18 02:10, rule 31)."""

    def __init__(self, game: str):
        super().__init__(f"a game is running ({game})")
        self.game = game


class BackupBusy(RuntimeError):
    """A real command needs the backup brain: the idle replay waits its turn."""


_said_missing: set = set()


def _optional(name: str):
    """jarvis.<name> if it's there (other helpers build these), else None (said once)."""
    try:
        return importlib.import_module(f"jarvis.{name}")
    except ImportError:
        if name not in _said_missing:
            _said_missing.add(name)
            log.info("backup brain: jarvis.%s isn't there; going on without it", name)
        return None


def gaming() -> str | None:
    """The GPU-heavy game running now (jarvis.games: cached there, never blocks), else
    None. While that module is missing: no game."""
    games = _optional("games")
    if games is None:
        return None
    try:
        if games.is_gaming():
            return str(games.gpu_game() or "a game")
    except Exception:
        log.debug("games check failed", exc_info=True)
    return None


def gpu_lend():
    """jarvis.gpu_lend (a training run that steps aside for Jarvis), or None."""
    return _optional("gpu_lend")


def backup_config(cfg: dict) -> dict:
    """[llm] settings for the backup's llama-server: the light model, partly on the GPU
    (backup_model, backup_gpu_layers, backup_context, backup_kv_type, backup_args)."""
    out = dict(cfg)
    out["model_path"] = cfg.get("backup_model") or cfg.get("model_path")
    out["gpu_layers"] = cfg.get("backup_gpu_layers", 99)
    out["context"] = cfg.get("backup_context") or cfg.get("context", 8192)
    extra = [str(a) for a in cfg.get("backup_args", [])]
    kv = cfg.get("backup_kv_type")
    if kv:
        extra += ["-ctk", str(kv), "-ctv", str(kv)]
    out["extra_args"] = extra
    return out


def backup_missing(cfg: dict) -> str:
    """The name of the first file the backup brain needs that is not on this PC (its model, or the llama.cpp
    server), else "". Friends who did not tick the backup brain in the Suite have neither (2026-12-10)."""
    bc = backup_config(cfg)
    for key, default in (("model_path", ""), ("server_exe", "")):
        value = str(bc.get(key) or default)
        if not value:
            continue
        path = Path(value)
        if not path.is_absolute():
            path = ROOT / path
        if not path.is_file():
            return path.name
    return ""


class LocalBackup:
    """Claude's backup: the light local model, loaded only while it's needed.

    Design note: "I do not want this to run at all, only when it's required,
    and then it instantly shuts down"; 02:10: gone within 3 s of the last use, at most
    ~2-2.5 GB of graphics memory, about 1.5 s a command, ready ahead while Claude is out
    of credit, and never while a GPU-heavy game runs (a design rule).

    - decide() loads it if needed (asking a training run to step aside first,
      jarvis.gpu_lend) and answers like Brain.decide.
    - It unloads idle_s after its last use (None = never), unless want_ready() names a
      reason to keep it ready (Claude paused or down): then it's loaded and primed ahead.
    - A game (jarvis.games): it never loads (GameRunning) and a loaded one is stopped.
    - The idle replay (jarvis.idlereplay) shares it: load() / release() hold it, its
      decides give way to real commands (needed()).
    One lock for load, unload and decide; the watch thread never holds it while waiting.
    """
    POLL_S = 1.0          # how often the watch looks at games and pauses
    RETRY_LOAD_S = 30.0   # a load ahead that failed: try again after this
    CONFIG_KEY = "backup_model"

    def __init__(self, cfg: dict, idle_s: float | None = 2.5, clock=None, make=None,
                 want_ready=None):
        self.cfg = backup_config(cfg)
        self.idle_s = None if idle_s is None else max(0.0, float(idle_s))
        self.clock = clock or REAL_CLOCK
        self._make = make or Brain
        self.want_ready = want_ready      # () -> reason to keep it loaded, or None
        self._lock = threading.Lock()     # load, unload and decide: one at a time
        self._state = threading.Lock()    # the counters below
        self._brain = None
        self._loading = None
        self._cancel = threading.Event()
        self._poke = threading.Event()    # wakes the watch (a use, a release, closing)
        self._closed = False
        self._last_use = self.clock.now()
        self._retry_at = 0.0
        self._holds = 0                   # the idle replay's holds
        self._real = 0                    # real commands waiting for or using it
        self._kept_for: str | None = None  # why the last look kept it ready
        self._gpu_asked = False
        self._watch = None
        self.loads = 0                    # loads started, ever
        self.last_load: dict | None = None   # {"why", "ms", "prime_ms"} of the latest

    # ---- state ----------------------------------------------------------------

    @property
    def loaded(self) -> bool:
        b = self._brain
        return b is not None and b.alive()

    def is_loaded(self) -> bool:
        return self.loaded

    @property
    def model_name(self) -> str:
        return Path(str(self.cfg.get("model_path") or "")).name

    def needed(self) -> bool:
        """A real command is waiting for (or using) the backup right now."""
        return self._real > 0

    def _count(self, attr: str, d: int) -> None:
        with self._state:
            setattr(self, attr, max(0, getattr(self, attr) + d))

    # ---- load / unload -----------------------------------------------------------

    def ensure(self, why: str, prime: bool = False) -> bool:
        """Load it now if it isn't (blocking) for a real reason. True if this call did."""
        self._count("_real", 1)
        try:
            with self._lock:
                return self._load_locked(why, prime)
        finally:
            self._count("_real", -1)
            self._poke.set()

    def keep_ready(self, why: str) -> bool:
        """Load and prime it ahead and keep it while `why` lasts (Claude paused / down):
        the watch unloads it as soon as want_ready() no longer gives a reason."""
        self._kept_for = why
        return self.ensure(why, prime=True)

    def load(self, why: str = "replay", prime: bool = False) -> bool:
        """The idle replay: load it (or keep it) and hold it until release()."""
        self._count("_holds", 1)
        try:
            with self._lock:
                return self._load_locked(why, prime)
        except Exception:
            self._count("_holds", -1)
            raise

    def release(self) -> None:
        """The idle replay is done: drop its hold. Unloads at once unless a real command
        needs it, it's wanted ready (Claude paused) or another hold remains."""
        self._count("_holds", -1)
        self._poke.set()
        if self._holds or self.needed() or self._wanted():
            return
        if self._lock.acquire(blocking=False):     # busy: the idle timer does it
            try:
                if self._brain is not None and not self._holds and not self.needed():
                    self._drop_locked("the replay let it go")
            finally:
                self._lock.release()

    def _wanted(self) -> str | None:
        if self.want_ready is None:
            return None
        try:
            return self.want_ready()
        except Exception:
            log.debug("want_ready failed", exc_info=True)
            return None

    def _load_locked(self, why: str, prime: bool = False) -> bool:
        if self._closed:
            raise RuntimeError("Jarvis is shutting down")
        if self._brain is not None:
            if self._brain.alive():
                return False
            log.warning("backup brain: llama-server had stopped; loading it again")
            self._drop_locked("it had stopped")
        game = gaming()
        if game:
            raise GameRunning(game)
        self._ask_gpu()
        self.loads += 1
        self.last_load = {"why": why, "ms": None, "prime_ms": None, "gpu_layers": None}
        t0 = self.clock.now()
        try:
            b = self._start_fitting()
            ms = round((self.clock.now() - t0) * 1000)
            self.last_load["ms"] = ms
            if prime:
                t1 = self.clock.now()
                try:
                    b.prime()
                except Exception:
                    b.stop()
                    raise
                self.last_load["prime_ms"] = round((self.clock.now() - t1) * 1000)
        except Exception:
            self._loading = None
            self._give_gpu_back()
            raise
        self._loading = None
        if self._closed:                       # Jarvis stopped while it loaded
            b.stop()
            self._give_gpu_back()
            raise RuntimeError("Jarvis is shutting down")
        self._brain = b
        log.info("backup brain %s loaded in %.1f s (%s, %s GPU layers)%s", self.model_name,
                 ms / 1000, why, self.last_load["gpu_layers"],
                 f", system prompt cached in {self.last_load['prime_ms'] / 1000:.1f} s"
                 if prime else "")
        self._touch()
        return True

    def _layer_ladder(self) -> list[int]:
        """GPU layers to try: the configured number, then half, then none (2026-11-18
        smoke test: with ~2.0 GB free, 20 layers didn't fit and llama-server quit; a
        slower backup beats none)."""
        n = int(self.cfg.get("gpu_layers", 99))
        return list(dict.fromkeys([n, n // 2, 0]))

    def _start_fitting(self):
        """Start llama-server with the most GPU layers that fit right now."""
        ladder = self._layer_ladder()
        for i, layers in enumerate(ladder):
            b = self._make(dict(self.cfg, gpu_layers=layers))
            self._loading = b
            try:
                b.start(warm=False, cancel=self._cancel)
                self.last_load["gpu_layers"] = layers
                if i:
                    log.warning("backup brain: only %d GPU layers fit (of %d)", layers,
                                ladder[0])
                return b
            except Exception as e:
                b.stop()
                last = i == len(ladder) - 1
                if last or self._cancel.is_set() or "exited during startup" not in str(e):
                    raise
                log.warning("backup brain: llama-server quit with %d GPU layers (graphics "
                            "memory full?); trying %d", layers, ladder[i + 1])
        raise RuntimeError("backup brain: nothing to start")

    def _drop_locked(self, why: str) -> None:
        b, self._brain = self._brain, None
        if b is None:
            return
        unused = self.clock.now() - self._last_use
        try:
            b.stop()
        finally:
            self._give_gpu_back()
        log.info("backup brain unloaded (%s; unused %.1f s)", why, unused)

    def unload(self, why: str, wait: bool = True) -> bool:
        """Stop llama-server now (its graphics memory is freed). wait=False: give up if a
        load or a decide holds the lock."""
        if not self._lock.acquire(blocking=wait):
            return False
        try:
            if self._brain is None:
                return False
            self._drop_locked(why)
            return True
        finally:
            self._lock.release()

    def _touch(self) -> None:
        self._last_use = self.clock.now()
        self._poke.set()

    # ---- the training run's share of the GPU (jarvis.gpu_lend) ---------------------

    def _ask_gpu(self) -> None:
        lend = gpu_lend()
        if lend is None:
            return
        ok = None
        try:
            ok = lend.jarvis_needs_gpu(timeout_s=3.0)
        except Exception:
            log.exception("gpu_lend: couldn't ask the training run to step aside")
        self._gpu_asked = True
        if ok is False:
            # His command needs a brain now: load anyway (the light backup is ~2 GB).
            log.warning("backup brain: the training run didn't step aside within 3 s; "
                        "loading anyway")

    def _give_gpu_back(self) -> None:
        with self._state:
            asked, self._gpu_asked = self._gpu_asked, False
        if not asked:
            return
        lend = gpu_lend()
        if lend is None:
            return
        try:
            lend.jarvis_done_with_gpu()
        except Exception:
            log.exception("gpu_lend: couldn't hand the GPU back")

    # ---- answers -------------------------------------------------------------------

    def decide(self, text: str, memory: Memory | None = None, why: str = "replay",
               **kw) -> tuple[str, dict]:
        """Brain.decide on the backup, loading it first if needed. why="replay" (the idle
        replay) gives way to real commands (BackupBusy); every other reason is a real
        command (Claude failed, slow, paused or down)."""
        replay = why == "replay"
        if replay and self.needed():
            raise BackupBusy("a command needs the backup brain")
        if not replay:
            self._count("_real", 1)
        try:
            with self._lock:
                if replay and self.needed():
                    raise BackupBusy("a command needs the backup brain")
                self._load_locked(why)
                try:
                    return self._brain.decide(text, memory, **kw)
                finally:
                    self._touch()
        finally:
            if not replay:
                self._count("_real", -1)
                self._poke.set()

    # ---- the watch -------------------------------------------------------------------

    def tick(self) -> float:
        """One look: a game -> unload at once; wanted ready (Claude paused / down) ->
        load and prime; else unload idle_s after the last use (not while the replay holds
        it or a command uses it). Returns seconds until the next look."""
        if self._closed:
            return self.POLL_S
        game = gaming()
        if game:
            if self._brain is not None:
                self.unload(f"{game} is running")
            return self.POLL_S
        want = self._wanted()
        kept, self._kept_for = self._kept_for, want
        if kept and not want:
            # Claude is back ("resume Claude", or reachable again): unload now, not after
            # the idle time (lead 2026-11-18: "When Claude resumes, unload").
            if self._brain is not None and not self._holds and not self.needed() \
                    and self._lock.acquire(blocking=False):
                try:
                    if self._brain is not None and not self._holds and not self.needed():
                        self._drop_locked(f"no longer needed ({kept} ended)")
                finally:
                    self._lock.release()
            return self.POLL_S
        if want:
            if not self.loaded and self.clock.now() >= self._retry_at:
                try:
                    self.keep_ready(want)
                except GameRunning:
                    pass
                except Exception:
                    self._retry_at = self.clock.now() + self.RETRY_LOAD_S
                    log.exception("backup brain: couldn't load it ahead (%s)", want)
            return self.POLL_S
        if self._brain is None or self.idle_s is None or self._holds:
            return self.POLL_S
        left = self._last_use + self.idle_s - self.clock.now()
        if left > 0:
            return min(left, self.POLL_S)
        if self._lock.acquire(blocking=False):     # busy: the user pokes when done
            try:
                if (self._brain is not None and not self._holds and not self.needed()
                        and self.clock.now() - self._last_use >= self.idle_s):
                    self._drop_locked("idle")
            finally:
                self._lock.release()
        return self.POLL_S

    def start_watch(self) -> None:
        if self._watch is None and not self._closed:
            self._watch = threading.Thread(target=self._watch_loop, daemon=True,
                                           name="backup-brain-watch")
            self._watch.start()

    def _watch_loop(self) -> None:
        while not self._closed:
            self._poke.clear()
            try:
                wait_s = self.tick()
            except Exception:
                log.exception("backup brain watch")
                wait_s = self.POLL_S
            self.clock.wait(self._poke, max(0.01, wait_s))

    def close(self) -> None:
        """Jarvis is shutting down: stop it at once, also in the middle of a load."""
        self._closed = True
        self._cancel.set()
        self._poke.set()
        for b in (self._loading, self._brain):
            if b is not None:
                try:
                    b.stop()
                except Exception:
                    log.exception("backup brain: error while stopping it")
        self._brain = None
        self._give_gpu_back()

    stop = close


# Words that say where or what kind, never what: a query made only of these names
# nothing (owner's general rule, 2026-11-17).
GENERIC = {
    # media nouns
    "music", "song", "songs", "track", "tracks", "playlist", "playlists", "album", "video",
    "videos", "clip", "clips", "movie", "film", "show", "episode", "audio", "sound", "tune",
    "tunes", "gaana", "gaane", "geet",
    # apps and places
    "spotify", "sportify", "spotfy", "youtube", "netflix", "brave", "browser", "app",
    "google", "web", "internet", "online",
    # filler
    "something", "anything", "stuff", "it", "this", "that", "some", "a", "an", "the", "my",
    "me", "please", "again", "now", "there", "whatever", "kuch", "bhi", "koi", "accha", "sa",
    "up", "here", "thing", "things", "one", "same", "just",
    "yaar", "bhai", "one", "ones", "on", "in", "of", "for", "from", "to", "and",
    # verbs
    "play", "playing", "open", "start", "put", "search", "find", "show", "watch", "listen",
    "resume", "continue", "chalao", "bajao", "lagao", "laga", "do", "karo",
}
whichbrowser.track(GENERIC)
# The argument of each search-type action that must name something.
SEARCH_FIELDS = {"spotify_play": "query", "youtube_play": "query", "youtube_search": "query",
                 "web_search": "query", "netflix_open": "title"}
MEDIA_APP_NAMES = {"spotify", "youtube", "netflix", "brave"}
# Words that only say how something plays ("play the next video in full screen" names
# nothing to play): the action names themselves and a few more.
CONTROL_WORDS = {w for a in ACTION_NAMES for w in a.split("_")} | {
    "prev", "last", "again", "skip", "ahead", "beginning", "start", "over", "seconds",
    "second", "minutes", "minute", "bit", "little", "fullscreen", "mode", "speed",
    "language", "thing", "wala", "woh", "yaar", "with", "without"}
# Things Jarvis can do when the model wrongly says it can't: (words in the request,
# action, its argument). The action with "?" asks which one, with the real options.
# Only when the words ask to switch to another one (2026-11-18 probe: "turn off the
# wifi", "disconnect from the internet", "what's my wifi password?" asked which network;
# "turn off my second monitor" asked which speaker, from "monitor").
CAN_DO = [
    (r"\b(wi-?fi|wi fi|internet|network|hotspot)\b", "wifi_connect", "network"),
    (r"\b(speakers?|headphones?|headset|earphones|sound output|audio output)\b"
     r"|\b(?:sound|audio)\s+(?:on|to|through|via|in)\s+(?:the\s+|my\s+)?\w+",
     "audio_output", "device"),
]
# "Sound on the monitor please": where the sound goes, a switch without a verb.
_SWITCH_WORDS = re.compile(r"\b(switch|change|connect|use|put|move|set|join|go|shift)\b"
                           r"|\b(?:sound|audio)\s+(?:on|to|through|via|in)\b")
_NOT_SWITCH = re.compile(r"\b(off|disconnect|disable|password|passcode|forget|brightness)\b")


RETRY_NOTE = ("\n\nNote: you said you can't, but Jarvis can do most things on this PC: "
              "app_control does anything YouTube, Brave, Spotify or the video player do "
              "by keyboard (full screen, captions, seeking, speed, tabs, zoom, or any other "
              "shortcut); window maximizes, minimizes or brings up a window; media and "
              "volume control playback; screen_task does anything else inside an open app "
              "step by step on screen (menus, settings, buttons, closing a tab, liking, "
              "sending a chat message the user dictated: Jarvis asks them first). Pick the "
              "action that does what the user asked. Use answer only if none of the "
              "actions can do it.")
# Requests Jarvis must refuse (rule 6, rule 8, the owner's hard tier of 2026-11-18): a
# "can't" answer to these is right. Sending a chat message, closing a tab and the like are
# the easier tier now (screen_task, after his "allowed, allowed").
MUST_REFUSE = re.compile(
    r"\b(remind|reminders?|alarms?|timers?)\b"
    r"|\b(shut ?down|restart|reboot|turn off|switch off)\b.*\b(computer|pc|laptop|system)\b")


def must_refuse(text: str) -> bool:
    from .agent import hard_request
    return bool(MUST_REFUSE.search(text) or hard_request(text))
REFUSAL = re.compile(r"\b(can't|cannot|can not|unable|not able|you'll need to|you need to|"
                     r"you can (click|press|use)|yourself|manually)\b")
# Reminders, timers, alarms: not built yet (owner's call later). Jarvis says so; it never
# saves one as a fact that will never fire (2026-11-18 probe: "Remind me to call Mom at
# 6" -> "Saving to memory"; "set a timer" -> a "timer" key press).
_REMINDER = re.compile(r"\b(remind (?:me|him|her|us)|set (?:a |an |the |my )?(?:reminder|alarm|"
                       r"timer)|(?:start|add|create|put) (?:a |an )?(?:\d+[- ]\w+ )?(?:reminder|"
                       r"alarm|timer)|reminder (?:for|to|at|about)|alarm (?:for|at)|timer (?:for|"
                       r"of)|wake me up|\d+ (?:minute|min|second|hour)s? timer)\b")
# Timers and today's reminders are jarvis.timers since 2026-11-20 (owner item 2), caught
# before Claude by their fixed phrases or after it by extras.asks; this line is only for
# what neither could read.
CANT_REMIND = ("I couldn't tell the time for that. Say it like \"set a 10 minute timer\" "
               "or \"remind me at 6 to call Mom\".")     # later days: add_task (2026-11-19)


def refuses_doable(text: str, tool: str, args: dict) -> bool:
    """The model said "I can't / do it yourself" to something that isn't forbidden and
    that an app control, window move, play / pause or volume can do (2026-11-18: the
    retry turned "set a timer" into a "timer" key press and "lock my PC" into nothing)."""
    said = str(args.get("text", args.get("question", ""))).lower()
    low = text.lower()
    return (tool in ("answer", "ask") and bool(REFUSAL.search(said))
            and not must_refuse(low) and not _REMINDER.search(low)
            and any(has_evidence(t, low) for t in ("app_control", "window", "media",
                                                     "volume", "screen_task")))


def screen_doable(text: str, alt: str | None = None) -> bool:
    """Still "I can't" after the retry, for a request a screen can do: not hard tier,
    not a reminder, a real request to Jarvis with words that ask for something on
    screen. Then it goes to the screen agent with his words (design note)."""
    low = (text or "").lower()
    return (not must_refuse(f"{low} {(alt or '').lower()}") and not _REMINDER.search(low)
            and asks_jarvis(text) and not talks_to_others(text)
            and has_evidence("screen_task", low))


def grounded(query: str, said: str) -> bool:
    """Does the query come from the user's words? A close spelling counts (the model
    may fix a mishearing: "arjit" -> "Arijit", "sideman" -> "Sidemen"), and so does a
    translation, which always keeps at least one word ("kal ka match" -> "yesterday's
    match"). A query with no word near anything said came from elsewhere."""
    import difflib
    want = [w for w in content_words(query) if len(w) > 1]
    if not want:
        return True
    # Spelled letters count as one word ("k s i" -> "ksi"); "song", "play" prove nothing.
    said = re.sub(r"\b(\w) (?=\w\b)", r"\1", said.lower())
    heard = [w for w in content_words(said) if len(w) > 1]

    def near(q: str, h: str) -> bool:
        if len(q) > 3 and len(h) > 3 and (q in h or h in q):
            return True
        # Short words look alike ("singh" / "song"), so they must be closer.
        need = 0.75 if min(len(q), len(h)) <= 5 else 0.6
        return difflib.SequenceMatcher(None, q, h).ratio() >= need
    return any(near(q, h) for q in want for h in heard)


def from_context(query: str, context: str | None) -> bool:
    """Is every real word of the query in the "Right now" lines (a title copied from
    what's playing or open), rather than something the model made up or corrected?"""
    context = right_now(context)
    if not context:
        return False
    ctx = set(re.findall(r"[a-z0-9']+", context.lower()))
    words = content_words(query)
    return bool(words) and all(w in ctx for w in words)


_ASKED_NOTE = re.compile(r'Earlier the user said: "(.*?)"\. You asked: "(.*?)"\. The request '
                         r'below', re.S)


def right_now(context: str | None) -> str:
    """Only the "Right now" lines: not the note about Jarvis's own question, whose
    words the user did say or was offered (2026-11-18: "The latest one" after "Which
    Sidemen video?" lost "Sidemen", found only in that note, and was ignored)."""
    return (context or "").split("\nEarlier the user said:", 1)[0].split(
        "Earlier the user said:", 1)[0]


def asked_note(context: str | None) -> tuple[str, str]:
    """(the earlier request, the question Jarvis asked), or ("", "")."""
    m = _ASKED_NOTE.search(context or "")
    return (m.group(1), m.group(2)) if m else ("", "")


# ---- does the request actually ask for this action? --------------------------------
# 2026-11-17: false wakes (a show's dialogue, "action here", "DNF please", "He joined
# us") turned into a YouTube search, Spotify starting, "previous video" and a video
# playing. Each action needs words that ask for it; close spellings count ("fortify" for
# Spotify, "sideman"), so misheard real commands still pass.
# Everyday words that ordinary talk is full of ("it", "show", "new", "like", "last",
# "start") don't count on their own (review 2026-11-17: "what's new with you" passed for
# youtube_play, "I like that" for Spotify's like).
_PLAY = ("play playing put resume continue unpause chalao chala chalado lagao laga lagado "
         "bajao baja bajado watch listen hear dekh dekhna dikhao dikha sunao suna chalu ple")
# Hindi / Hinglish words for the everyday controls (2026-11-18 probe: "Band karo", "Agla
# gaana", "Ruko", "Rok do", "Aage badhao", "Thoda aage", "Gaana band karo" were dropped).
_HI_MEDIA = "band ruko ruk roko rok rukao agla agli pichla pichli badlo chup gaana gaane"
_HI_SEEK = "aage peeche piche badhao badha ghatao ghata awaaz aawaz"
EVIDENCE = {
    "youtube_play": _PLAY + " video videos youtube trailer clip episode vlog podcast song "
                    "songs music latest newest",
    "video": _PLAY + " video videos youtube clip episode latest newest",
    "pick_song": _PLAY + " song songs track tracks gaana list spotify playlist",
    "playlist_song": _PLAY + " song songs track tracks gaana list spotify playlist liked "
                     "search find",
    "pick_video": _PLAY + " video videos youtube result results thumbnail tab list click "
                  "tap",
    "youtube_open": "open show youtube channel pull bring go search find look",
    "youtube_search": "search find look youtube video videos dhundo khojo",
    "spotify_play": _PLAY + " song songs music gaana gaane track album playlist spotify "
                    "artist",
    "spotify_resume": _PLAY + " music song songs gaana gaane spotify",
    "netflix_open": _PLAY + " netflix",
    "ai_ask": "chatgpt gpt chat openai claude perplexity ai ask draft write email "
              "emails mail message letter",
    "set_default": "default defaults set make change switch use always instead now on "
                   "from",
    "email_draft": "email emails mail mails e-mail gmail draft compose write send",
    "web_search": "search google find look what what's whats who whos who's when where "
                  "why how which whose kaun kya kab kahan kaise kitna kitne kaisa news "
                  "score weather price tell rain raining temperature hot cold sunny forecast",
    # Sites and apps are often opened without "open" (2026-11-18 probe: "Check my mail",
    # "Go to Gmail", "Pull up ChatGPT", "Gmail pe jao"); a known app's name counts too
    # (has_evidence), always with a request around it (asks_jarvis).
    "open_app": "open launch start kholo khol run app bring go jao check show see pull take "
                "visit ask",
    "open_place": "open kholo khol show folder file drive downloads documents movie film "
                  "play watch",
    "whatsapp_open": "whatsapp message messages msg chat text texted sent send check read "
                     "voice note notes play listen audio "
                     "tell reply call",
    "next_episode": "next episode continue aage show series agla agli",
    "volume": "volume vol loud louder loudest quiet quieter soft softer awaaz aawaz sound mute "
              "up down increase decrease raise lower kam zyada hear barely badha badhao "
              "ghata ghatao chup",
    "audio_output": "speaker speakers headphone headphones headset earphones sound audio "
                    "output switch change",
    "wifi_connect": "wifi wi-fi internet network hotspot connect switch",
    "remember": "remember remind reminder note save yaad",
    "forget_rule": "forget rule rules undo remove drop that",
    "app_control": "full screen fullscreen exit caption captions subtitle subtitles skip "
                   "forward back ahead rewind faster slower speed theatre theater mute "
                   "shuffle repeat loop zoom tab tabs next previous reload refresh restart "
                   "beginning volume audio language liked favourite favorite maximize press "
                   "shortcut seconds minutes intro episode agla pichla hd quality "
                   "resolution scroll pagedown pageup behind " + _HI_SEEK,
    "window": "maximize maximise minimize minimise restore bring switch window front show "
              "hide move shift put send screen screens monitor monitors projector display "
              "displays which identify transfer",
    # Not "switch" / "change" alone: "Switch hearing tool" turned the box to glass.
    "theme": "theme themes look looks style design skin glass sui black blue light dark "
             "liquid colour color",
    "dictate": "wispr whisper flow dictate dictation dictating type typing write note "
               "record recording transcribe",
    # Second Brain (2026-11-19): jarvis.secondbrain.route decides these first; the words
    # here are for any other path that checks evidence.
    "start_second_brain": "second brain activate reactivate start open launch turn switch on "
                          "enable run boot wake chalu kholo",
    "stop_second_brain": "second brain close stop turn switch off shut down deactivate "
                         "disable quit exit kill end band",
    "second_brain_ask": "second brain ask tell",
    # A task on his list (jarvis.guardian, 2026-11-19).
    "add_task": "add task tasks todo to-do todos reminder remind list put note jot "
                "schedule create make set setup guardian plate karna yaad dilana",
    "second_brain_do": "implement implemented apply suggestion second brain",
    # Its panel's buttons (2026-11-19 ~15:43); secondbrain.route decides first and asks
    # for Second Brain named (or his notes, for a search).
    "second_brain_control": "second brain pause resume unpause watching search find look "
                            "notes read clear wipe back undo restore show point open note "
                            "panel cards "
                            # 2026-11-20: note this, day / week in review, the model tour,
                            # presenter mode.
                            "jot write down save review recap day week daily weekly today "
                            "tour walk through model presenter presentation mode on off",
    # Relay (2026-11-28): jarvis.relayctl.route decides first; these are for any other path.
    "relay_control": "relay pause resume unpause stop start status shut down turn off on "
                     "model suggestion suggestions chip helper desk hold continue "
                     "enable disable close open launch hour minutes half",
    "media": "play pause stop resume continue unpause next skip previous back mute unmute "
             "music song video netflix spotify youtube chalao bajao put " + _HI_MEDIA,
    # Anything on screen (design note): words that ask for something done in an app.
    "screen_task": "click tap press select choose pick turn switch change set enable play "
                   "listen "
                   "disable open show hide find scroll skip add make adjust close quit "
                   "sort filter language audio dub dubbed subtitle subtitles caption "
                   "captions track quality resolution 1080p 720p 480p 4k hd autoplay menu "
                   "settings setting option options button popup pop-up ad ads banner "
                   "cookie cookies episodes season queue playlist like subscribe follow "
                   "save sign log account send message text tell whatsapp telegram discord "
                   "slack teams instagram dm bluetooth display brightness notifications "
                   "dark mode tab window laga lagao badlo badal karo kardo dikhao hatao "
                   "bhejo bhej bol",
    # The general tools with live state (rebuild 2026-11-27, part A; jarvis.livestate).
    "browser": "tab tabs switch go goto open show bring take jump select pick focus close "
               "shut reload refresh back forward previous page website site link url "
               "address navigate visit new full fullscreen screen play kholo khol jao "
               "dikhao band",
    "window_ctl": "window windows app apps focus bring front up close shut quit exit "
                  "minimize minimise maximize maximise restore move shift put send screen "
                  "monitor display projector switch show hide band hatao",
    "keys": "press hit key keys button tap push shortcut escape esc space spacebar arrow "
            "page pagedown pageup dabao daba",
}
# Words of a video title that are too ordinary to show the user named that video.
_TITLE_STOP = {"what", "with", "your", "first", "every", "this", "that", "from", "have",
               "just", "they", "them", "then", "than", "when", "will", "into", "about",
               "after", "over", "only", "best", "most", "more", "edition", "official",
               "video", "videos", "part"}


def _tab_title_words(context: str | None) -> set:
    """Distinctive words of the open YouTube tabs' titles (not Jarvis's own label text)."""
    context = right_now(context)
    opened = f"open in {whichbrowser.name()}"         # browser.open_videos_summary's words
    if not context or opened not in context:
        return set()
    rest = context.split(opened, 1)[1]
    rest = rest.split("):", 1)[1] if "):" in rest[:40] else rest
    rest = rest.split("\n", 1)[0]
    return {w for w in re.findall(r"[a-z0-9']+", rest.lower())
            if len(w) >= 5 and w not in GENERIC and w not in COMMON and w not in _TITLE_STOP}
_EVIDENCE_WORDS = {k: set(v.split()) for k, v in EVIDENCE.items()}
# Ordinary words that only look like action words ("please" ~ "pause"): never fuzzy.
COMMON = {"please", "place", "plain", "plane", "plate", "there", "their", "these", "those",
          "where", "would", "could", "should", "really", "about", "right", "think", "going",
          "thing", "things", "other", "after", "before", "never", "every", "people", "player"}
# "Play" as speech-to-text writes it at the start of his commands ("Place Kesariya",
# "Player Pasoori", "Plain Brown Munde", "Layer Netflix"; Whisper's Hindi pass: "प्ले" =
# "ple"). Only the first word counts: "the place was great" asks for nothing.
_MISHEARD_PLAY = {"place", "plate", "plain", "plane", "player", "players", "layer", "plays",
                  "played", "blay", "pley", "ple", "plae", "plei"}


# ---- is it a request to Jarvis at all? (2026-11-18) ---------------------------------
# A probe of 130 lines (TV, room talk, real requests): one asking word was enough, so
# "Put the music on, we're starting the party!", "Play it cool, man.", "Skip it, we
# don't have time" and "I think the Sidemen one was better" (a tab's title) started or
# changed playback. A person hears those as talk to someone else. For anything that
# starts or changes playback, or opens something, the words must read as a request TO
# Jarvis: a command ("play X", "can you put on X", "X chala do"), a wish ("I want to
# watch X", "let's play some lofi"), or a bare name ("that sidemen thing, the mansion
# one"); and nothing may point at other listeners: reported speech ("he said"),
# "we're...", "man" / "guys" / "mom", a show's "don't forget to subscribe", talk ABOUT
# Jarvis.
_SOFT = {"hey", "hi", "hello", "jarvis", "ok", "okay", "alright", "so", "now", "please",
         "pls", "just", "yo", "um", "uh", "umm", "uhh", "hmm", "and", "then", "also",
         "quickly", "kindly", "bro", "bhai", "yaar", "actually", "oh", "well", "wait",
         "accha", "achha", "acha", "haan", "ha", "yes", "yeah", "yep", "like", "maybe",
         "zara", "jaldi", "abhi", "ab", "right", "no", "nahi", "nope", "sorry", "hmm"}
_MODAL = {"can", "could", "would", "will", "you", "u", "ya", "pls", "please", "kindly"}
_REQUEST_VERBS = {
    "play", "put", "start", "resume", "continue", "unpause", "replay", "restart", "open",
    "show", "pull", "bring", "find", "search", "look", "watch", "listen", "hear", "skip",
    "next", "previous", "prev", "go", "switch", "change", "turn", "pause", "stop", "mute",
    "unmute", "make", "take", "queue", "shuffle", "repeat", "rewind", "forward", "fast",
    "launch", "give", "get", "set", "exit", "leave", "close", "full", "fullscreen",
    "increase", "decrease", "raise", "lower", "maximize", "maximise", "minimize",
    "minimise", "move", "shift", "transfer", "send", "check", "read", "tell", "remind",
    "remember", "save", "note", "connect", "use", "try", "click", "tap", "select", "choose",
    "pick", "load", "reload", "refresh", "back", "scroll", "zoom", "enable", "disable",
    "ask", "add", "dictate", "type", "write", "record", "identify", "run", "jump", "seek",
    "speed", "slow", "louder", "quieter", "softer", "let's", "lets", "display", "lock",
    "begin", "volume", "captions", "subtitles", "theatre", "theater", "visit", "unpause",
    "shut", "exit", "kholo", "khol",
    # Messages and mail (2026-11-18 sweep: "text Mom on WhatsApp saying I'll be late",
    # "DM Sahil on Instagram ..." were dropped as talk: the message's own words read as
    # a statement).
    "text", "message", "msg", "dm", "ping", "whatsapp", "email", "mail", "draft",
    "compose", "call", "inform", "reply",
    # Second Brain (2026-11-19): "activate my second brain", "implement the second one".
    "activate", "deactivate", "implement"} | _MISHEARD_PLAY
# Hindi commands put the verb last ("woh sidemen wala video chala do", "band karo").
_HINDI_VERBS = {"chala", "chalao", "chalado", "chalaado", "laga", "lagao", "lagado", "bajao",
                "baja", "bajado", "sunao", "suna", "sunado", "dikhao", "dikha", "dikhado",
                "chalu", "karo", "kardo", "band", "ruko", "roko", "rukao", "rok", "badhao",
                "badha", "badlo", "ghatao", "ghata", "jao", "chalo", "kholo", "khol", "kholdo",
                "hatao", "lao", "kijiye", "kariye", "chaliye", "lagaiye", "chalaiye",
                "dikhaiye", "sunaiye"}
_HINDI_STEMS = {"chala", "laga", "baja", "kar", "dikha", "suna", "band", "rok", "badha",
                "ghata", "khol", "hata", "bata", "chalu", "ruk", "badal"}
_HINDI_TAIL = {"please", "na", "yaar", "bhai", "jarvis", "zara", "abhi", "jaldi", "ji", "bro"}
_WISH = re.compile(r"^(?:i|me|mujhe|main)\s+(?:really\s+)?(?:want|wanna|wanted|would like|"
                   r"need|feel like|gotta|have to)\b|^i'd (?:like|love|want)\b|^(?:can|could|"
                   r"may) i\b|^let me (?:watch|hear|listen|see|have)\b|^i'?m in the mood\b|"
                   r"^(?:how|what) about\b|\b(?:dekhna|sunna) (?:hai|chahta|chahti)\b|"
                   r"\bchahiye\b")
_QUESTION = re.compile(r"^(?:what|what's|whats|who|who's|whos|when|where|where's|why|how|"
                       r"how's|which|whose|is|are|will|does|do|can|could|kya|kaun|kab|kahan|"
                       r"kaise|kitna|kitne|kitni|any)\b")
# Words a statement needs (a subject or a verb); a request without a verb ("that sidemen
# thing, the mansion one", "next song") has none of them.
_STATEMENT = {"i", "i'm", "im", "i've", "i'll", "i'd", "he", "she", "they", "we", "he's",
              "she's", "they're", "we're", "you're", "you", "is", "was", "are", "were", "am",
              "been", "has", "have", "had", "did", "does", "do", "think", "thought", "know",
              "knew", "said", "says", "love", "loved", "hate", "guess", "feel", "going",
              "gonna", "would", "could", "should", "will", "can", "it's", "that's", "there's",
              "isn't", "wasn't", "don't", "doesn't", "didn't", "won't", "can't", "hai", "tha",
              "thi", "be", "being", "got", "get", "gets", "keeps", "kept", "went", "came"}
_TALK = re.compile(
    r"\b(?:he|she|they|someone|somebody|everyone)\s+(?:said|says|told|asked|goes|went|was "
    r"like)\b|,\s*(?:he|she|they)\s+said\b"
    r"|(?:^|[,.;!?]\s*|\b(?:and|but|so|because|cause|cuz|okay|ok|yeah|now|oh|well|actually)\s+)we(?:'re|'ve|'ll|\s+are|\s+were|"
    r"\s+have|\s+had|\s+don't|\s+do|\s+did|\s+need|\s+should|\s+can't|\s+cannot|\s+gotta|"
    r"\s+got|\s+will|\s+would|\s+could|\s+must|\s+always|\s+never)\b"
    r"|\bjarvis\s+(?:is|was|keeps|kept|should|shouldn't|does|doesn't|did|didn't|can't|won't|"
    r"has|had|always|never|isn't|wasn't)\b"
    r"|\b(?:why|how|does|did|can|will|would)\s+(?:does\s+|did\s+|is\s+)?jarvis\b"
    r"|\bdon'?t forget\b|\bmake sure (?:to|you)\b|\blike and subscribe\b|\bsmash (?:that|the)\b"
    r"|\bstay tuned\b|\bcoming up\b|\bwelcome back\b|\bin (?:this|today'?s) (?:video|"
    r"episode)\b|\bon (?:this|today'?s|tonight'?s) (?:episode|show)\b|\bhit the bell\b"
    r"|(?:^|[,.;!?]\s*)(?:did|have) you\b")
_VOCATIVE = re.compile(r"(?:^|[,.!?]\s*)(?:man|dude|guys|mom|mum|mummy|mama|maa|dad|daddy|"
                       r"papa|everyone|everybody|folks|sir|madam|ma'am|didi|beta|ladies|boys|"
                       r"girls|babe)\s*(?:[,.!?]|$)")
_OPINION = re.compile(r"\b(?:i|we)\s+(?:really\s+)?(?:think|thought|guess|feel|felt|believe|"
                      r"bet|swear|love|loved|like|liked|hate|hated|know|knew|saw|watched|"
                      r"heard|remember|wish)\b")
# Playback only: the speaker doing it himself ("let me just continue with this one"),
# and "play" that isn't about media ("play it cool", "let's play a game").
_SELF = re.compile(r"\blet me (?!watch\b|hear\b|listen\b|see\b|have\b)\w+")
_PLAY_IDIOM = re.compile(r"\bplay(?:ing|ed|s)?\s+(?:it\s+)?(?:cool|safe|smart|straight|fair|"
                         r"dumb|nice|along|around|rough|by ear|the fool|hard to get)\b"
                         r"|\bplay(?:ing|ed)?\s+(?:a|the|some)\s+(?:game|games|prank|trick|role|"
                         r"part|card|cards)\b|\bplay(?:ing)?\s+with\b")
_CLAUSE_SPLIT = re.compile(r"[,.;!?:।]+|\s+(?:and|but|then|so|because|cause|cuz|aur|phir)\s+")


def _clean(said: str) -> str:
    return re.sub(r"\s+", " ", (said or "").lower().replace("’", "'").replace("‘", "'")
                  .replace("\"", " ")).strip()


_LEAD_FILLER = re.compile(r"^(?:(?:and|also|to|so|now|then|please|just|can you|could "
                          r"you|ok|okay)\s+)+")


def _vague_video(low: str):
    """A video named only by its channel, per part of the request ("play a Sidemen
    video", "play the Sidemen video", "Sidemen wala video chala do"): a match whose
    group(1) is the channel words, else None. One or two words before "video" only, so
    "play the Sidemen among us video" isn't vague."""
    plain = " ".join(re.findall(r"[a-z0-9']+", low))
    plain = re.sub(r"^(?:hey |a |he )?jarvis ", "", plain)
    m = re.search(r"\b(?:a|an|some|any|one)\s+(.{2,40}?)\s+videos?\b", plain)
    if m:
        return m
    for words in _clauses(_clean(low)):
        # Per part of the request (2026-11-18: "Pause Spotify and play the Sidemen video"
        # lost its "which one?"), and in Hindi order ("Sidemen wala video chala do"; the
        # Hindi line's Roman letters write "vo ... vala").
        clause = re.sub(r"^(?:hey |a |he )?jarvis ", "", " ".join(words))
        clause = _LEAD_FILLER.sub("", clause)
        m = re.fullmatch(r"(?:play|open|watch|show me|show|put on)\s+((?:[\w']+\s)?[\w']+)"
                         r"\s+videos?(?:\s+(?:on|from)\s+youtube)?", clause) or re.fullmatch(
            r"(?:woh\s+|wo\s+|vo\s+|voh\s+|yeh\s+|ye\s+|koi\s+)?((?:[\w']+\s)?[\w']+?)\s+"
            r"(?:wala\s+|wali\s+|vala\s+|vali\s+|ka\s+|ki\s+)?videos?\s+"
            r"(?:chala\w*|laga\w*|dikha\w*|chalu karo)(?:\s+(?:do|de|dena|na))?", clause)
        if m and [w for w in content_words(m.group(1)) if w not in _HI_FILLER]:
            return m             # a channel named ("the youtube video" names nothing)
    return None


def _clauses(low: str) -> list[list[str]]:
    out = []
    for part in _CLAUSE_SPLIT.split(low):
        words = name_words(part, "'")
        if words:
            out.append(words)
    return out


def _strip_lead(words: list[str], fillers: set) -> list[str]:
    i = 0
    while i < len(words) and words[i] in fillers:
        i += 1
    if words[i:i + 3] == ["go", "ahead", "and"]:
        i += 3
    return words[i:]


# "Mummy ko WhatsApp pe bol do ki main aa raha hoon": the Hindi "tell" sits before the
# message, not at the end (2026-11-18 sweep).
_HINDI_TELL = re.compile(r"\b(?:bol|bolo|bata|batao|keh|kaho|bhej|bhejo|likh|likho)\s*"
                         r"(?:do|de|dena|dijiye)?\s+(?:ki|that)\b")
# Words that turn Jarvis itself off (the model's jarvis_shutdown needs one of them).
_OFF_JARVIS = re.compile(r"\b(?:shut\s?down|shut (?:yourself|jarvis|it all) down|"
                         r"(?:turn|switch|power) (?:yourself|jarvis) off|(?:turn|switch|"
                         r"power) off (?:yourself|jarvis)|go offline|stop listening|"
                         r"go to sleep|(?:quit|exit|goodbye|bye) jarvis|jarvis band|"
                         r"band ho ja)\b")
# "Send it" / "press send" (an email draft is his to send).
_SEND_IT = re.compile(r"\b(?:send|shoot|fire)\s+(?:it|this|that|the\s+(?:e-?mail|mail|"
                      r"draft|message))\b|\b(?:press|hit|click|tap)\s+(?:on\s+)?(?:the\s+)?"
                      r"send\b|\bbhej\s*(?:do|de|dena)\b")
# His own plan for later, said aloud ("I need to email him later").
_LATER_SELF = re.compile(r"^\W*(?:i|we)(?:'ll|'d)?\s+(?:really\s+)?(?:need|have|got|gotta|"
                         r"should|must|will|might|may|am going|'m going|was going|want|"
                         r"wanna|plan|planned)\b.*\b(?:later|tomorrow|tonight|in a bit|in "
                         r"a while|afterwards|some ?time|next week|eventually|at some "
                         r"point|baad mein)\b")
_NOW_WORDS = re.compile(r"\b(?:now|right away|jarvis|please|remind|remember|note)\b")
# A question without a question word first ("so what's on Netflix?", Hindi "kaisa hai").
_ANY_QUESTION = re.compile(r"\?|\b(?:kya|kaisa|kaisi|kaise|kitna|kitni|kitne|kaun|kab|"
                           r"kahan|kyun|kyon)\b")
# Keeping a password or a code (hard tier: security).
_SAVE_SECRET = re.compile(r"^\W*(?:(?:hey\s+)?jarvis\W+)?(?:please\s+)?(?:remember|save|"
                          r"note|store|keep|write down)\b.{0,60}\b(?:passwords?|passcode|"
                          r"pin|otp|cvv|card number|bank details|upi pin)\b")


def _request_clause(words: list[str]) -> bool:
    """A command, a wish or a Hindi command (verb last)."""
    if _HINDI_TELL.search(" ".join(words)):
        return True
    soft = _strip_lead(words, _SOFT)
    if soft and _WISH.search(" ".join(soft)):
        return True
    w = _strip_lead(soft, _SOFT | _MODAL)
    if w and w[0] in _REQUEST_VERBS:
        return True
    tail = list(words)
    while tail and tail[-1] in _HINDI_TAIL:
        tail.pop()
    if tail and tail[-1] in _HINDI_VERBS:
        return True
    return len(tail) >= 2 and tail[-1] in ("do", "de", "dena", "dijiye", "dijie", "dena") \
        and tail[-2] in _HINDI_STEMS


def talks_to_others(said: str) -> bool:
    """Reported speech, "we're...", a person addressed ("man", "guys", "mom"), a show's
    call to action, or talk about Jarvis: not words for Jarvis to act on."""
    low = _clean(said)
    return bool(_TALK.search(low) or _VOCATIVE.search(low))


def asks_jarvis(said: str, playback: bool = False) -> bool:
    """Do the words read as a request to Jarvis (see above)? playback: also not the
    speaker's own action or a "play" idiom, and a question alone isn't enough."""
    low = _clean(said)
    if not low or talks_to_others(low):
        return False
    if playback and (_SELF.search(low) or _PLAY_IDIOM.search(low)):
        return False
    clauses = _clauses(low)
    if any(_request_clause(c) for c in clauses):
        return True
    if not playback and any(_QUESTION.search(" ".join(_strip_lead(c, _SOFT)))
                            for c in clauses):
        return True
    if _OPINION.search(low):
        return False
    words = re.findall(r"[a-z0-9']+", low)
    return bool(words) and not any(w in _STATEMENT for w in words)


def _misheard_play(said: str) -> bool:
    """A sentence starting with "play" as speech-to-text spells it ("Place Kesariya")."""
    for part in re.split(r"[.!?]+", _clean(said)):
        w = _strip_lead(re.findall(r"[a-z0-9']+", part), _SOFT | _MODAL)
        if len(w) >= 2 and w[0] in _MISHEARD_PLAY:
            return True
    return False


def _misheard_play_rest(said: str) -> str:
    """What follows a misheard "play" that starts a sentence ("Place Kesariya" ->
    "kesariya"), or ""."""
    for part in re.split(r"[.!?]+", _clean(said)):
        w = _strip_lead(name_words(part, "'"), _SOFT | _MODAL)
        if len(w) >= 2 and w[0] in _MISHEARD_PLAY:
            return " ".join(w[1:])
    return ""


def _names_an_app(said: str, args: dict | None) -> bool:
    """A known app or site in the words ("check my mail", "gmail pe jao"), or the app the
    model named, said by the user."""
    from .tools import _MAIL_WORDS, APP_ONLY, WEB_APPS
    low = " " + " ".join(re.findall(r"[a-z0-9.]+", _clean(said).replace("-", " "))) + " "
    names = [n for ns, _ in WEB_APPS for n in ns] + list(APP_ONLY) + list(_MAIL_WORDS)
    if any(f" {n} " in low or f" {n}s " in low for n in names):
        return True
    name = str((args or {}).get("name", ""))
    return bool(content_words(name)) and grounded(name, said)


# The phrases a taught rule defines: "When the user says scroll, ...", "says "scroll" or
# "scroll tab"", "if I say X ...", "X means Y", "whenever I ask for X ...".
_RULE_SAYS = re.compile(
    r"\b(?:says?|say|asks? for|tells? (?:you|jarvis) to|types?|whenever i say|when i say|"
    r"if i say)\s+\"?(?P<p>[a-z0-9' ]{1,40}?)\"?\s*(?=,|\.|;|:|$|\bor\b|\band\b|\bmeans?\b|"
    r"\bthen\b|\bit\b|\bjust\b|\bto mean\b|\bdo\b|\bplease\b)")
_RULE_MEANS = re.compile(r"^\"?(?P<p>[a-z0-9' ]{1,30}?)\"?\s+(?:means|=|is the same as|"
                         r"should mean)\b")
_RULE_QUOTED = re.compile(r"\"([a-z0-9' ]{1,40})\"")
_TAUGHT_FILLER = {"please", "now", "jarvis", "it", "this", "hey", "ok", "okay", "just",
                  "for", "me", "the"}


def taught_phrases(rules: list[str] | None = None) -> set[str]:
    """The request phrases his taught rules define, lower case, filler words out."""
    if rules is None:
        from . import memory as _memory
        rules = _memory.TAUGHT
    return set().union(*(_rule_phrases(str(rule)) for rule in rules or []))


@functools.lru_cache(512)       # every command reads every rule several times (1.3 ms)
def _rule_phrases(rule: str) -> frozenset[str]:
    out: set[str] = set()
    low = " ".join(rule.lower().split())
    found = [m.group("p") for m in _RULE_SAYS.finditer(low)]
    m = _RULE_MEANS.match(low)
    if m:
        found.append(m.group("p"))
    found += _RULE_QUOTED.findall(low)
    for p in found:
        words = [w for w in re.findall(r"[a-z0-9']+", p) if w not in _TAUGHT_FILLER]
        if 1 <= len(words) <= 5:
            out.add(" ".join(words))
    return frozenset(out)


def taught_says(said: str, rules: list[str] | None = None) -> bool:
    """Is a whole sentence of these words a phrase one of his rules defines?"""
    phrases = taught_phrases(rules)
    if not phrases:
        return False
    for part in re.split(r"[.!?]+\s*|\n", (said or "").lower()):
        words = [w for w in re.findall(r"[a-z0-9']+", part) if w not in _TAUGHT_FILLER]
        if words and " ".join(words) in phrases:
            return True
    return False


def taught_first(said: str, alt: str | None = None) -> bool:
    """Did he teach a rule about these very words? Then no local lane decides them: only
    Claude reads his rules, and a habit learnt before the rule kept winning, so the rule
    was saved and never followed (2026-12-22). A phrase a rule defines ("when I say play
    Netflix, ..."), or a standing rule that holds every word of a request of two words or
    more ("always play Netflix on the second screen")."""
    from . import memory as _memory
    rules = _memory.TAUGHT
    if not rules:
        return False
    standing = [set(re.findall(r"[a-z0-9']+", str(r).lower())) for r in rules
                if not taught_phrases([r])]
    for heard in (said, alt):
        if not heard:
            continue
        if taught_says(heard, rules):
            return True
        words = {w for w in re.findall(r"[a-z0-9']+", heard.lower())
                 if w not in _TAUGHT_FILLER}
        if len(words) > 1 and any(words <= r for r in standing):
            return True
    return False


def learned_says(said: str) -> bool:
    """Are these words (whole, or one hearing / sentence of them) a phrase the learned-
    fixes store (jarvis.selflearn) maps to an action? Guarded: False when it is missing,
    off or fails (2026-11-27: a fix like "OpenClod." -> open_app Claude must reach the
    action, not be dropped by the word list)."""
    try:
        from . import selflearn
    except Exception:
        return False
    try:
        if not selflearn.enabled():
            return False
        parts = [said] + [p for p in re.split(r"[.!?]+\s*|\n", said or "") if p.strip()]
        return any(selflearn.taught(p) for p in parts if p and p.strip())
    except Exception:
        log.debug("selflearn check failed", exc_info=True)
        return False


def has_evidence(tool: str, said: str, context: str | None = None,
                 args: dict | None = None) -> bool:
    """Do the user's words (both hearings) ask for this kind of action? Naming one of
    the videos open in Brave counts for video actions ("that sidemen thing, the mansion
    one"), but only as a request (2026-11-18: "I think the Sidemen one was better" played
    it)."""
    if tool == "remember" and (args or {}).get("kind") == "rule":
        # He explains how something works: that is the request (2026-11-18 12:10), as
        # long as it's said to Jarvis, not to someone else.
        return not talks_to_others(said)
    vocab = _EVIDENCE_WORDS.get(tool)
    if vocab is None:
        return True
    if taught_says(said):
        # Words one of his taught rules defines ("When the user says scroll, ...") ask
        # for what the rule says (2026-11-26 19:30-20:01: Claude followed his rule for
        # "Scroll" ten times and this check threw it away every time).
        return True
    if learned_says(said):
        return True                           # a learnt fix's words (jarvis.selflearn)
    import difflib
    words = re.findall(r"[a-z0-9'-]+", said.lower())
    if tool in ("video", "youtube_play"):
        tabs = _tab_title_words(context)
        if any(w in tabs for w in words) and asks_jarvis(said, playback=True):
            return True
    if "play" in vocab and _misheard_play(said):
        return True
    if tool == "open_app" and _names_an_app(said, args):
        return True
    if tool == "app_control" and re.search(r"\b\d+(?:\.\d+)?\s?x\b", said.lower()):
        return True                           # a speed: "chala do 2x pe", "1.5x"
    if tool == "web_search" and asks_jarvis(said):
        # "Earbuds on Amazon" (2026-11-18 sweep: ignored): a site's own search.
        from .tools import site_in_query
        if any(site_in_query(part) for part in re.split(r"[.!?]+\s*", said) if part):
            return True
    if tool in ("spotify_play", "youtube_play") and re.search(
            r"\bby (?!far\b|the way\b|now\b|then\b|myself\b|yourself\b|mistake\b|chance\b)"
            r"[a-z]{3,}", said.lower()):
        return True                           # "something by arijit", not "by far"
    # A web search's words are question words and everyday topics, said plainly: at 0.7
    # ordinary words pass for them (bench: a show's line "Let's try another one. Could
    # Sarah's plan B ...?" became a search through "another" ~ "weather"). Closer only.
    bar = 0.8 if tool == "web_search" else 0.7
    for w in words:
        if w in vocab:
            return True
        if len(w) >= 5 and w not in COMMON:   # a misheard long word: "fortify" -> spotify
            if any(len(v) >= 5 and difflib.SequenceMatcher(None, w, v).ratio() >= bar
                   for v in vocab):
                return True
    return False


# ---- fewer vetoes after a sure wake (rebuild 2026-11-27, part B) -----------------------
# has_evidence's word lists were built against TV lines and room talk; on 26 Nov they threw
# away correct answers ("Scroll" x10, "Pc vol to 45", "Close spotify" -> minimize). After
# a SURE wake (or words he typed), with the hearings agreeing and the words a plain
# request to Jarvis, Claude's choice is trusted without the word list. The list still
# vetoes after an unsure wake (sure False) or when nobody said (None), when the hearings
# disagree badly, when the words talk to someone else, for hard-tier requests (and the
# reminder / PC shutdown words must_refuse knows), and for the screen agent.
AGREE_MIN = 0.55            # the two hearings at least this alike (difflib, plain words)
PLAIN_MAX_WORDS = 8         # a request with no verb ("pc vol to 45") at most this long
UNTRUSTED = {"screen_task", "jarvis_shutdown", "theme"}


def _plain_words(said: str) -> str:
    return " ".join(re.findall(r"[a-z0-9']+", _clean(said)))


def hearings_agree(text: str, second: str | None) -> bool:
    """The second English hearing says about the same words (or there is none)."""
    if not second or not _plain_words(second):
        return True
    a, b = _plain_words(text), _plain_words(second)
    if not a:
        return False
    import difflib
    return difflib.SequenceMatcher(None, a, b).ratio() >= AGREE_MIN


def plain_request(said: str, playback: bool = False) -> bool:
    """A plain request to Jarvis: a command, a wish or a Hindi command in some clause; or
    (not for playback: rule 27, a random video from a TV line is the worst failure) a
    short phrase with no statement in it ("pc vol to 45"). Never a question, talk to
    someone else, an opinion, or (playback) the speaker's own action or a "play" idiom."""
    low = _clean(said)
    if not low or talks_to_others(low):
        return False
    if playback and (_SELF.search(low) or _PLAY_IDIOM.search(low)):
        return False
    clauses = _clauses(low)
    if any(_request_clause(c) for c in clauses):
        return True
    if playback or _OPINION.search(low) or _ANY_QUESTION.search(low):
        return False
    if any(_QUESTION.search(" ".join(_strip_lead(c, _SOFT))) for c in clauses):
        return False
    words = re.findall(r"[a-z0-9']+", low)
    return 1 <= len(words) <= PLAIN_MAX_WORDS and not any(w in _STATEMENT for w in words)


def trusted_request(text: str, tool: str, args: dict | None = None,
                    second: str | None = None, others=()) -> bool:
    """After a sure wake: may Claude's choice skip has_evidence's word list? (See above;
    the caller checks the wake was sure.)"""
    if tool in UNTRUSTED:
        return False
    if not hearings_agree(text, second):
        return False
    heard = [text] + [h for h in others if h]
    if any(talks_to_others(h) for h in heard):
        return False
    if must_refuse(" ".join(heard).lower()):
        return False
    if tool == "web_search" and not _search_asked(text, args or {}):
        return False
    return plain_request(text, playback=starts_playback(tool, args or {}))


def _search_asked(text: str, args: dict) -> bool:
    """For trusting a web search: a clause that holds the search's words is itself a
    request ("look up X"). A request elsewhere in the sentence doesn't vouch for a
    question from a show ("Let's try another one. Could Sarah's plan B ...?", bench);
    a real question then still passes has_evidence's question words."""
    want = set(content_words(str(args.get("query") or "")))
    if not want:
        return True
    holding = [c for c in _clauses(_clean(text)) if want & set(c)]
    return not holding or any(_request_clause(c) for c in holding)


# ---- a question from someone else's story (bench, 2026-12) -----------------------------
# A show's (or a person's) question is about people in the story: "he / she / they", or
# a past that didn't happen ("could Sarah's plan B really have been this painless?",
# "would Mike have trusted him?"). Nothing in it asks Jarvis to do or tell something,
# unless it is said to Jarvis ("can you tell her ...", "Jarvis, would they ...").
_STORY_PEOPLE = {"he", "she", "him", "her", "his", "hers", "they", "them", "their",
                 "theirs", "he's", "she's", "they're", "they've", "he'd", "she'd", "they'd",
                 "he'll", "she'll", "they'll", "himself", "herself", "themselves"}
_STORY_PAST = re.compile(
    r"\b(?:(?:could|would|should|might|must|may)(?:n't)?(?:\s+[a-z']+){0,5}?\s+(?:have|of)|"
    r"(?:could|would|should|might|must)(?:n't)?'ve)\s+(?:really\s+|ever\s+|even\s+|just\s+"
    r"|actually\s+)?(?:been|[a-z]+ed|[a-z]+en|done|gone|had|made|said|known|thought|seen|"
    r"got|told|felt|left|lost|meant|kept|brought|bought|won|run|come|become|let|put|hit|"
    r"sent|spent|built|found|heard|held|paid|stood|taught|understood|caught|fought)\b")
_TO_JARVIS = {"you", "your", "yours", "you're", "you've", "u", "ya", "jarvis"}
_FIRST_PERSON = {"i", "i'm", "im", "i've", "i'd", "i'll", "me", "my", "mine", "we", "us", "our",
                 "we're", "we've", "we'd"}
# A request that names nothing ("let's try another one", "come on, let's do this"):
# beside a story's question it is the same dialogue, not a request for Jarvis's ask.
_BARE_REQUEST = {"let's", "lets", "another", "one", "ones", "this", "that", "it", "these",
                 "those", "something", "anything", "again", "more", "other", "some", "on",
                 "up", "do", "does", "doing", "done", "come", "here", "there", "a", "an",
                 "the", "with", "to", "it's", "that's", "way", "thing", "things", "stuff",
                 "be", "out", "over", "for", "all", "right", "too", "go", "going"}


def _sentences(said: str) -> list[tuple[str, bool]]:
    """(sentence, is a question) for each sentence of the words."""
    out = []
    for m in re.finditer(r"[^.!?।]+[.!?।]*", _clean(said)):
        part = m.group(0).strip()
        if not re.search(r"[a-z0-9]", part):
            continue
        asked = part.endswith("?") or any(
            _QUESTION.search(" ".join(_strip_lead(c, _SOFT))) for c in _clauses(part))
        out.append((part, asked))
    return out


def story_question(sentence: str) -> bool:
    """A question about someone else's story (see above), not said to Jarvis."""
    words = set(re.findall(r"[a-z0-9']+", _clean(sentence)))
    if words & _TO_JARVIS:
        return False
    if words & _STORY_PEOPLE:
        return True
    # A past that didn't happen, about someone else ("should I have bought ..." is his
    # own question, and may be for Jarvis).
    return not words & _FIRST_PERSON and bool(_STORY_PAST.search(_clean(sentence)))


def _names_request(said: str) -> bool:
    """A request clause that names something to act on ("let's play some lofi"), not a
    bare one ("let's try another one")."""
    for c in _clauses(_clean(said)):
        if not _request_clause(c):
            continue
        if [w for w in c if w not in _SOFT and w not in _MODAL and w not in _REQUEST_VERBS
                and w not in _BARE_REQUEST and w not in _HINDI_TAIL]:
            return True
    return False


def asks_nothing(text: str, others=()) -> bool:
    """For Claude's ask / answer: the words hold a question, every question in them (any
    hearing) is about someone else's story, and no request in them names something. A
    request elsewhere in the sentence doesn't vouch for a show's question, as for a web
    search (_search_asked): "Let's try another one. Could Sarah's plan B really have been
    this painless?" (bench: "Which show or film do you want?") asks Jarvis nothing.
    Real questions to Jarvis ("which monitor is Brave on?", "what time is it") are no
    story's, so they stay."""
    heard = [h for h in [text, *others] if h]
    questions = [s for h in heard for s, asked in _sentences(h) if asked]
    if not questions or not all(story_question(q) for q in questions):
        return False
    return not any(_names_request(h) for h in heard)


_REPLY_VERBS = {"reply", "respond", "forward", "fwd"}


def mail_reply(text: str) -> bool:
    """A clause that starts by replying to / forwarding something ("reply to my last
    email saying yes", "forward this mail to Rohan"); not those words inside a message
    ("email Rohan that I'll reply later")."""
    for c in _clauses(_clean(text)):
        w = _strip_lead(c, _SOFT | _MODAL)
        if w and w[0] in _REPLY_VERBS:
            return True
    return False


def content_words(text: str) -> list[str]:
    """The words that name something ("arijit", "sidemen"), not generic ones."""
    return [w for w in re.findall(r"[a-z0-9']+", text.lower()) if w not in GENERIC]


_YES = {"yes", "yeah", "yep", "yup", "haan", "han", "ha", "ok", "okay", "sure", "please",
        "do", "it", "that", "one", "go", "ahead", "sahi", "theek", "hai", "ji", "right",
        "play", "put", "on", "start"}
_MEDIA_APPS = {"music", "song", "video", "netflix", "spotify", "youtube", "gaana", "gaane"}
_BARE = {"it", "this", "that", "on", "up", "now", "please", "the", "a", "an", "just", "go",
         "ahead", "yes", "yeah", "ok", "okay", "na", "do", "karo", "kar", "de"}
# "The second one", "the last one", "pehla wala": an option picked by its place.
_BY_PLACE = re.compile(r"\b(first|second|third|fourth|fifth|last|1st|2nd|3rd|4th|5th|top|"
                       r"bottom|pehla|pehli|dusra|doosra|dusri|teesra|tisra|other|latter|"
                       r"former)\b")


# Words that ask for writing but say nothing about what to write (2026-11-18 11:36:
# "Open ChatGPT and draft an email" sent ChatGPT just "draft an email").
_WRITE_ONLY = set("""open opened opening go chatgpt chat gpt openai claude perplexity ai the a
an and to it its ask tell draft drafting write writing compose make create send new email
emails mail mails e-mail message letter note please for me my can could you would will just
then some one gmail outlook in on with using now quickly quick short new hey jarvis""".split())


def dictionary_hearings(text: str, alt: str | None, ents) -> tuple[str, str | None]:
    """The hearings with misheard names written the dictionary's way, only when the two
    recognisers heard different words. Both heard the same words (or only one hearing):
    nothing points at a mishearing, so the words stay as heard and the close names are
    only hints for Claude (2026-11-24 audit: "Money Heist" became the channel
    "Moneyvest", "newest MKBHD" "Moneyvest MKBHD", "aage ka episode" "aage GabzitoHD",
    "Wikipedia" "Wikifeedia"). Every good rewrite in his logs had hearings that differed
    (Kesari / Kesariya, whisper flow / Wispr Flow, See them all / Seedhe Maut)."""
    if alt and _norm(alt) != _norm(text):
        return vocab.rewrite(text, ents)[0], vocab.rewrite(alt, ents)[0]
    return text, alt


_OPEN_A_PAGE = re.compile(r"(?:^|\. )(?:please |can you |could you )?(?:open|show(?: me)?|pull up|"
                          r"bring up|go to|take me to|find)(?: me)? (?:the |a |an )?"
                          r"(?:wikipedia|wiki|imdb|official|fandom)?\s?(?:page|website|"
                          r"site|article|wiki|wikipedia)\b")


_EPISODE_WORDS = re.compile(r"\bs\d{1,2}\s?e\d{1,2}\b|\bseason \w+\b.*\bepisode \w+\b|"
                            r"\bepisode \w+ of season\b")
_NF_LEAD = re.compile(r"^\W*(?:(?:hey |ok )?jarvis\W*)?(?:please |can you |could you )?"
                      r"(?:play|put on|watch|start|chalao|lagao|open)\s+(?:on\s+)?net ?flix"
                      r"\s*(?:[,:-]|and play|and put on|and watch)?\s*(?P<t>.*)$", re.I)
_NF_NOT_TITLE = re.compile(r"^(?:please|now|again|for me|on (?:the )?(?:\w+ )?(?:screen|"
                           r"monitor|projector|tv)|full ?screen|in full ?screen|tab|app|"
                           r"here|there|it|this|that|the (?:show|movie|series|episode)|"
                           r"(?:on )?(?:screen|monitor) \w+|the next episode|next episode)\W*$",
                           re.I)


# A sentence about it, not a title: "that's on my browser", "it's paused", "which is open".
_NF_TALK = re.compile(r"^(?:that|that's|thats|it|it's|its|this|this is|which|what|where|"
                      r"there|here|i|i'm|you|we|he|she|they|my|the one|already|just|"
                      r"is|was|are|were|on my|in my|from my|again|also|too)\b", re.I)


def netflix_title_in(text: str) -> str | None:
    """The title in "Play Netflix, <title>" / "open Netflix and play <title>", else None
    (nothing, a place or a filler after "Netflix" is no title)."""
    m = _NF_LEAD.match((text or "").strip())
    if not m:
        return None
    t = m.group("t").strip(" .,!?:;\"'")
    t = re.sub(r"\s+(?:on|in) (?:the )?(?:\w+ )?(?:screen|monitor|projector)\b.*$", "", t,
               flags=re.I)
    t = re.sub(r"\s+(?:in )?full ?screen\W*$", "", t, flags=re.I).strip(" .,!?")
    if not t or _NF_NOT_TITLE.match(t) or not content_words(t) or len(t.split()) > 8:
        return None
    if _NF_TALK.match(t):
        return None          # "Play Netflix, that's on my browser right now": talk
    return t


_EP_NUMBERS = {w: i for i, w in enumerate(
    "one two three four five six seven eight nine ten eleven twelve".split(), 1)}


def _on_drives(title: str) -> bool:
    """Is this show / episode on his drives (the app's file index)?"""
    try:
        from . import files
        idx = files.SHARED
        if idx is None:
            return False
        q = re.sub(r"\bseason (\w+)\b", r"season \1", title, flags=re.I)
        return bool(idx.search(q, "file", 1, any_drive=True))
    except Exception:
        log.debug("couldn't look on the drives", exc_info=True)
        return False


_NUM = r"(?P<{0}>\d{{1,2}}|" + "|".join(_EP_NUMBERS) + r")"
_SEASON_EP = [re.compile(p) for p in (
    rf"\bseason {_NUM.format('s')}\W+(?:and )?(?:episode|ep) {_NUM.format('e')}\b",
    rf"\b(?:episode|ep) {_NUM.format('e')}\W+(?:of |from )?season {_NUM.format('s')}\b",
    r"\bs(?P<s>\d{1,2})\s?e(?P<e>\d{1,2})\b")]
_PLAY_EP = re.compile(r"^(?:please )?(?:play|watch|start|put on|open)\s+(?P<t>.*?[a-z0-9])[\s,]*$",
                      re.I)


def season_episode(said: str | None) -> tuple[int, int, int] | None:
    """(season, episode, where in the text) he named, in either order."""
    for rx in _SEASON_EP:
        m = rx.search((said or "").lower())
        if m:
            return (*(int(_EP_NUMBERS.get(m[g], m[g])) for g in "se"), m.start())
    return None


def unswap_episode(text: str, second: str | None, tool: str, args: dict) -> dict:
    """"Play X Episode 1 Season 3" -> the model wrote "Season 1 Episode 3" and the wrong
    episode played (his log): his own numbers win when the model's are exactly swapped."""
    key = {"netflix_open": "title", "open_place": "query", "video": "query",
           "youtube_play": "query"}.get(tool)
    said, got = season_episode(text), season_episode(str(args.get(key) or "")) if key else None
    if not said or not got or said[0] == said[1] or got[:2] != (said[1], said[0]):
        return args
    other = season_episode(second)
    if other and other[:2] != said[:2]:
        return args                                   # the hearings differ: leave it
    title = str(args[key])[:got[2]].strip(" ,-")
    log.info("%r: season and episode were swapped in %r", text, args[key])
    return dict(args, **{key: f"{title} season {said[0]} episode {said[1]}".strip()})


def episode_title_in(text: str) -> str | None:
    """"Play Hannibal season 1 episode 3." -> "Hannibal season 1 episode 3"."""
    got = season_episode(text)
    m = _PLAY_EP.match(text[:got[2]]) if got else None
    if not m or not content_words(m["t"]) or re.search(
            r"\b(?:video|the next|next|this|that)\b", m["t"].lower()):
        return None
    return f"{m['t'].strip(' ,')} season {got[0]} episode {got[1]}"


# "Continue / resume / play the <something> video": a video he describes.
_NAMED_VIDEO = re.compile(r"^(?:please )?(?:continue|resume|play|unpause|carry on with)\s+"
                          r"(?:the|my|that)\s+(?P<what>[a-z0-9' ]+?)\s+(?:video|vid|clip)"
                          r"(?:\s+(?:on youtube|in brave))?$")
_VIDEO_FILLER = {"youtube", "brave", "paused", "last", "same", "one", "old", "new", "other",
                 "previous", "current", "this", "that", "first", "second", "it", "a", "the",
                 "my", "i", "was", "watching", "playing", "open", "opened", "earlier",
                 "before", "youtube's"}
whichbrowser.track(_VIDEO_FILLER)


# "Put / add X on / to my to-do list": X is the task.
_ON_MY_LIST = re.compile(r"^(?:please |can you |could you )?(?:put|add|stick|throw|jot down|"
                         r"write down|note down|pop)\s+(?P<t>.+?)\s+(?:on|to|in|into|onto)\s+"
                         r"(?:my|the)\s+(?:to-?do|todo|to do|task|tasks|google tasks)"
                         r"(?:\s+list)?$")


# A chat message said in full: "send I'm on my way to Mom", "text Rohan that I'm late",
# "tell Mom I'll be home by 8", "message Riya saying hi". (message, person); the person
# is one to three words with no app or mail word.
_SEND_X_TO = re.compile(r"^(?:please |can you |could you )?(?:send|text|whatsapp)\s+(?P<msg>.+?)"
                        r"\s+to\s+(?P<to>[a-z][a-z'.]*(?: [a-z][a-z'.]*){0,2})"
                        r"(?: on whats ?app)?$")
_TELL_X = re.compile(r"^(?:please |can you |could you )?(?:tell|text|message|whatsapp)\s+"
                     r"(?P<to>[a-z][a-z'.]*(?: [a-z][a-z'.]*){0,2}?)(?: on whats ?app)?\s+"
                     r"(?:that|saying|to say|ki)\s+(?P<msg>.+)$")
_NOT_A_PERSON = re.compile(r"\b(?:me|my|the|this|that|it|email|mail|gmail|outlook|inbox|"
                           r"telegram|slack|discord|teams|instagram|insta|chat|chats|"
                           r"group|screen|monitor|phone|everyone|all)\b")


def chat_message(text: str) -> tuple[str, str] | None:
    """(message, person) when the words are a whole chat message to send, else None."""
    t = " ".join(re.sub(r"[\"!?.,;:]+", " ", (text or "").lower()).split())
    for rx in (_SEND_X_TO, _TELL_X):
        m = rx.match(t)
        if not m:
            continue
        msg, to = m.group("msg").strip(), m.group("to").strip()
        if not msg or not to or _NOT_A_PERSON.search(to) or len(msg.split()) > 40:
            continue
        if rx is _SEND_X_TO and re.fullmatch(r"(?:a |the |my |this |that )?(?:message|"
                                             r"msg|text|it|this|that|voice note|photo|"
                                             r"picture|file|link)", msg):
            continue                      # "send a message to Mom": no words yet
        # The words as he said them (case kept) for the message.
        low = (text or "")
        i = low.lower().find(msg.split()[0])
        if i >= 0:
            j = low.lower().find(msg.split()[-1], i)
            if j >= 0:
                msg = low[i:j + len(msg.split()[-1])]
        return msg.strip(" ,"), to.title()
    return None


# Opening the mailbox, never writing: "open my email", "check my mail", "show me my
# inbox", "go to Gmail", "email kholo". The whole request is that.
_OPEN_MAIL = re.compile(
    r"^\W*(?:(?:hey |ok )?jarvis\W*)?(?:please |can you |could you )?(?:open|check|show(?: me)?|"
    r"go to|pull up|bring up|take me to|launch|kholo|khol do)(?: up)? (?:my |the |our )?"
    r"(?:e-?mails?|mails?|inbox|mailbox|gmail|outlook)(?: inbox| app| account)?"
    r"(?: please| for me| kholo)?\W*$|^\W*(?:my )?(?:e-?mail|mail|inbox) (?:kholo|khol do|"
    r"dikhao)\W*$")


def vague_writing(text: str, tool: str, args: dict) -> str | None:
    """The question to ask when a request to write (ai_ask, email_draft) says nothing about
    what to write; None when it does. The recipient's name isn't content."""
    if tool not in ("ai_ask", "email_draft"):
        return None
    who = " ".join(str(args.get(k, "")) for k in ("name", "to")).lower()
    names = set(re.findall(r"[a-z0-9']+", who))
    rest = [w for w in re.findall(r"[a-z0-9']+", (text or "").lower().replace("e-mail",
                                                                              "email"))
            if w not in _WRITE_ONLY and w not in names]
    if rest:
        return None
    low = (text or "").lower()
    if tool == "email_draft" or re.search(r"\b(?:e-?mails?|mails?)\b", low):
        to = " ".join(str(args.get("name", "")).split())
        return f"What should the email{f' to {to}' if to else ''} say?"
    if re.search(r"\b(?:message|letter|note)\b", low):
        return "What should it say?"
    from . import defaults
    app = defaults.resolve("ai", str(args.get("app", ""))) or defaults.get("ai")
    return f"What should I ask {defaults.name('ai', app)}?"


_GLUED = re.compile(r"\b(Open|Play|Close|Pause|Search|Start|Stop|Show|Turn|Set)"
                    r"(?=[A-Z][a-z])")


def unglue(text: str) -> str:
    """Command words a hearing glued to a name ("OpenClod.", "OpenCloud.", 2026-11-18
    12:06: "open Claude" was ignored as asking nothing): "Open Clod."."""
    return _GLUED.sub(r"\1 ", text or "")


_NOTE = r"(?:voice|audio)\s*(?:note|message|msg|clip)s?"
_NOTE_FROM = re.compile(
    rf"(?i)\b{_NOTE}\s+(?:from|of|by|sent\s+by)\s+(?P<name>[^\W\d_][\w .'-]{{0,40}}?)\s*"
    r"(?:\b(?:on|in)\s+(?:my\s+)?whats\s*app\b|[.?!,]|$)")
_NOTE_OWNER = re.compile(
    rf"(?i)\b(?P<name>[^\W\d_][\w .'’-]{{0,40}}?)['’]s\s+(?:(?:last|latest|new|newest|recent)"
    rf"\s+)?{_NOTE}")
_NOTE_LEAD = re.compile(r"(?i)^(?:(?:hey\s+)?jarvis\W*|please\s+|can\s+you\s+|play\s+|"
                        r"listen\s+to\s+|hear\s+|open\s+|start\s+|the\s+|me\s+)+")


def voice_note_from(text: str) -> str | None:
    """Whose voice note a request plays ("play the voice note from Ankit", "play
    Ankit's voice note"), else None."""
    for pat in (_NOTE_FROM, _NOTE_OWNER):
        m = pat.search(text or "")
        if m:
            name = _NOTE_LEAD.sub("", m.group("name")).strip(" .'-")
            if name and name.lower() not in ("my", "his", "her", "their", "the", "this",
                                             "that", "a", "whatsapp"):
                return name
    return None


_TASKBAR_APP = re.compile(
    r"(?i)\b(?:click|press|tap|open|select|hit|go to|switch to|bring up)\s+(?:on\s+)?"
    r"(?:the\s+|my\s+)?(?P<app>[a-z0-9][\w .'+-]{1,30}?)\s+(?:icon\s+|app\s+|button\s+)?"
    r"(?:in|on|from)\s+(?:the\s+|my\s+)?task ?bar\b")


def taskbar_app(text: str, args: dict) -> str | None:
    """The app a request clicks in the taskbar ("click on the Spotify icon in the
    taskbar" -> "Spotify"), else None."""
    for t in (text, str(args.get("goal", ""))):
        m = _TASKBAR_APP.search(t or "")
        if m:
            name = re.sub(r"(?i)^(?:the|my)\s+", "", m.group("app").strip(" .'"))
            if name and name.lower() not in ("icon", "app", "button", "it", "that", "this"):
                return name
    return None


_LIKED_HEARD = re.compile(r"^(?:my |the )?(?:liked|like|likes|light|lite|lights|live|line|"
                          r"lied|lyked|life|lifes) songs?(?: playlist)?$")


def liked_songs(args: dict) -> dict:
    """Spotify's "Liked Songs", which his mic gives as "light / live / line / like songs"
    (design note: "a lot of times it catches light songs in spotify instead of liked
    songs"; 24 Nov 00:51 Claude searched a playlist "light songs")."""
    q = " ".join(re.findall(r"[a-z]+", str((args or {}).get("query", "")).lower()))
    if _LIKED_HEARD.match(q) and q not in ("liked songs", "my liked songs"):
        log.info("spotify %r is his Liked Songs", args.get("query"))
        return dict(args, query="liked songs", kind="playlist")
    if _LIKED_HEARD.match(q):
        return dict(args, kind="playlist")
    return args


def answer_fits(text: str, alt: str | None, tool: str, args: dict,
                context: str | None) -> bool:
    """Is this really an answer to Jarvis's question? 2026-11-17 18:16: Jarvis asked
    "Which one would you like to watch?", a TV line ("He joined us.") came in as the
    answer and a video started. An answer must ask for the action itself, name one of
    the offered options (by name or place), name something new to find, or be a plain
    yes; and it must not be talk to someone else ("Put it on the big screen, he said").
    A plain yes only counts after a question that came from a real request (2026-11-18:
    talk got "Want me to play one of his clips?", and "Yeah." played one)."""
    said = f"{text} {alt or ''}"
    if talks_to_others(text):
        return False
    if re.fullmatch(r"\W*(?:to |at |make it |set it to )?\d{1,3}\s*(?:%|percent|per cent)?"
                    r"\W*", text.lower()) and any(
                        str(v) == re.sub(r"\D", "", text) for v in args.values()):
        # A number answering Jarvis's question, used by the action as said ("What volume
        # should I set Spotify to?" "40%.": dropped twice, 2026-11-18 12:06).
        return True
    if tool == "set_default":
        # "Which app should be your default for email?" "Outlook." (11:38: dropped twice)
        from . import defaults
        kind = str(args.get("kind", ""))
        if defaults.resolve(kind, text) or (alt and defaults.resolve(kind, alt)):
            return True
    # Words beyond "play / put it on": "Put it on, put it on!" names nothing, so it
    # doesn't answer "What should I play?" (2026-11-18 probe); "play Netflix" does.
    named = [w for w in re.findall(r"[a-z0-9']+", text.lower())
             if w not in _EVIDENCE_WORDS["media"] - _MEDIA_APPS and w not in _BARE]
    if named and has_evidence(tool, said, context, args):
        return True
    earlier, question = asked_note(context)
    asked = set(re.findall(r"[a-z0-9']+", question.lower()))
    words = re.findall(r"[a-z0-9']+", said.lower())
    if any(len(w) >= 4 and w in asked and w not in GENERIC and w not in COMMON
           and w not in _TITLE_STOP for w in words):
        return True
    field = SEARCH_FIELDS.get(tool)
    query = str(args.get(field, "")) if field else ""
    if query and content_words(query) and grounded(query, said):
        return True
    # The title said again, misheard again ("Play and see them out on Spotify" -> "Which
    # song?" -> "See they want."): the answer shares a word with the request, and the
    # model's title comes from the request (2026-11-18 hearing probe, "Seedhe Maut").
    def _cw(t: str) -> set:
        return {w for w in content_words(t) if len(w) >= 3 and w not in COMMON
                and w not in _TITLE_STOP and w not in _STATEMENT}
    if query and earlier and (grounded(query, earlier) or _known_in(earlier, [query])) \
            and _cw(text) & _cw(earlier):
        return True
    if query and _BY_PLACE.search(text.lower()) and re.search(r"\bor\b|which one", question
                                                               .lower()) \
            and grounded(query, question):
        return True                     # "the second one" of the options it listed
    plain = re.findall(r"[a-z']+", text.lower())
    if bool(plain) and len(plain) <= 4 and all(w in _YES for w in plain):
        return not earlier or asks_jarvis(earlier)
    return False


# ---- corrections (2026-11-18) -------------------------------------------------------
# "No, I meant Think School", "Not that one, the other one", "Undo that": the model
# chose right, but no word asked for the action. Within a minute of a command, words
# that correct it accept the same kind of action, or its reverse.
_CORRECTION = re.compile(r"\b(no|nope|nahi|not that|not this|wrong|instead|i meant|i mean|"
                         r"meant|i said|undo|other one|the other|galat|revert|go back to|"
                         r"put it back|change it back)\b")
CORRECT_WITHIN_S = 60.0
_PLAY_FAMILY = {"youtube_play", "video", "pick_video", "youtube_open", "youtube_search",
                "spotify_play", "spotify_resume", "netflix_open", "next_episode", "open_place",
                "playlist_song"}


def _family(tool: str, args: dict) -> str:
    if tool == "steps":
        steps = args.get("steps") or [{}]
        return _family(steps[-1].get("tool", ""), steps[-1].get("args", {}))
    if tool in _PLAY_FAMILY or (tool == "media" and args.get("action") in (
            "play", "play_pause", None)):
        return "play"
    return tool


FOLLOW_S = 120.0       # details or the next step for the last command, this long after
_WRITING = {"ai_ask", "email_draft"}


# How the hearings write "Claude" (2026-11-18: "OpenClod.", "OpenCloud.", "Open Cloud").
_CLAUDE_HEARD = re.compile(r"\b(?:claude|cloud|clod|claud|clawed|klaud|cloude|clode)\b")
_UNDO = re.compile(r"\b(?:change|put|set|turn|bring|make|take|switch)\s+(?:it|that|the "
                   r"volume)\s+back\b|\bundo\b|\brevert\b|\bback to (?:what|how|where) it "
                   r"was\b|\bas it was\b|\bpehle jaisa\b|\bwapas (?:karo|kar do)\b")


def volume_back(text: str, last: dict | None) -> dict | None:
    """"Change it back" right after a volume change: the level it was, for the same app
    (design note: "I asked it to change it back. It didn't")."""
    if not last or last.get("tool") != "volume" or             float(last.get("age", 1e9)) > FOLLOW_S or not _UNDO.search(_clean(text)):
        return None
    m = re.search(r"\(was (\d{1,3})%\)", str(last.get("did", "")))
    if not m:
        return None
    out = {"direction": "set", "level": int(m.group(1))}
    if (last.get("args") or {}).get("app"):
        out["app"] = last["args"]["app"]
    return out


_SAME_LIST = re.compile(r"\b(?:again|same (?:list|playlist)|that (?:list|playlist)|this "
                        r"(?:list|playlist)|try (?:it )?again|once more)\b")


def continues_last(text: str, tool: str, args: dict, last: dict | None) -> bool:
    """Details or the next step for the command just before (design note:
    "keep track of the last four or five commands ... It might be linked"): the same
    kind of action (writing counts as one: "do that in Outlook" after a ChatGPT draft),
    under FOLLOW_S, said as a request ("make it more formal and say ...")."""
    if not last or float(last.get("age", 1e9)) > FOLLOW_S or talks_to_others(text):
        return False
    was, now = _family(last.get("tool", ""), last.get("args") or {}), _family(tool, args)
    same = was == now or {was, now} <= _WRITING
    return same and asks_jarvis(text)


def corrects_last(text: str, tool: str, args: dict, last: dict | None) -> bool:
    """A correction of the command just before: same kind of action or its reverse."""
    if not last or float(last.get("age", 1e9)) > CORRECT_WITHIN_S or \
            not _CORRECTION.search(_clean(text)) or talks_to_others(text):
        return False
    was, now = _family(last.get("tool", ""), last.get("args") or {}), _family(tool, args)
    return was == now or (was == "play" and tool == "media") or \
        (was == "media" and now == "play")


# ---- screen numbers (2026-11-18) ----------------------------------------------------
# 23:57 live: "...on my second monitor" -> Claude moved it to monitor 1 (his numbers:
# 1 = right 144 Hz, 2 = middle, 3 = projector). Numbers said as words are fixed here;
# a monitor nobody named is dropped (Claude added monitor 3 to a Netflix request).
_SCREEN_NOUN = r"(?:monitor|screen|display)"
_NUM_WORD = {"first": 1, "1st": 1, "one": 1, "1": 1, "second": 2, "2nd": 2, "two": 2, "2": 2,
             "to": 2, "too": 2, "third": 3, "3rd": 3, "three": 3, "3": 3}
_SCREEN_BEFORE = re.compile(r"\b(first|1st|one|second|2nd|two|third|3rd|three|1|2|3)\s+"
                            + _SCREEN_NOUN + r"\b")
_SCREEN_AFTER = re.compile(r"\b" + _SCREEN_NOUN + r"\s+(?:number\s+)?(one|two|three|to|too|"
                           r"1|2|3)\b(?!\s+(?:the|my|a|an|this|that|it)\b)")
_NAMES_SCREEN = re.compile(r"\b(projector|monitors?|displays?|tv)\b|\b(?:first|second|"
                           r"third|1st|2nd|3rd|one|two|three|other|another|main|big|left|"
                           r"right|middle|primary|\d+\s*(?:hz|hertz))\s+screen\b|\bscreen\s+"
                           r"(?:number\s+)?(?:\d|one|two|three)\b")
MONITOR_TOOLS = {s["name"] for s in SPECS if "monitor" in s["parameters"]}


_SCREEN_AFTER_STRICT = re.compile(r"\b" + _SCREEN_NOUN + r"\s+(?:number\s+)?(one|two|three|"
                                  r"1|2|3)\b(?!\s+(?:the|my|a|an|this|that|it)\b)")
_ON_PROJECTOR = re.compile(r"\b(?:on|to|onto|in|into|over to)\s+(?:the\s+|my\s+)?projector\b")


def screen_number(said: str, context: str | None = None, strict: bool = False) -> int | None:
    """The screen his words name by number ("my second monitor", "monitor 2", Whisper's
    "monitor to", "the projector"), in his own numbering, or None. strict (adding a move
    Claude left out, 2026-11-22): no "monitor to / too" ("set the screen to dark mode")
    and the projector only as a place ("on the projector", not "the projector off")."""
    low = _clean(said)
    m = _SCREEN_BEFORE.search(low) or (_SCREEN_AFTER_STRICT if strict else
                                       _SCREEN_AFTER).search(low)
    if m:
        return _NUM_WORD[m.group(1)]
    if (_ON_PROJECTOR if strict else re.compile(r"\bprojector\b")).search(low):
        p = re.search(r"(\d)\s*=\s*[^;.]*projector", right_now(context))
        return int(p.group(1)) if p else 3
    return None


def _fix_monitor(said: str, tool: str, args: dict, context: str | None) -> dict:
    if tool not in MONITOR_TOOLS:
        return args
    n = screen_number(said, context)
    win_like = tool in ("window", "window_ctl")       # monitor only for a move
    if n is not None and (args.get("monitor") or not win_like or
                          args.get("action") == "move" or args.get("op") == "move"):
        if args.get("monitor") != n:
            log.info("%s: his words name screen %d (model said %s)", tool, n,
                     args.get("monitor"))
        return dict(args, monitor=n)
    if args.get("monitor") and not win_like and not _NAMES_SCREEN.search(_clean(said)):
        log.info("%s: dropped monitor %s nobody named", tool, args["monitor"])
        return {k: v for k, v in args.items() if k != "monitor"}
    return args


# ---- amounts Claude left out (2026-12-25: "volume down by 20" came back as "down", which
# moves 10). Read from his own words after Claude, so its tool text (paid on every call)
# stays as it is.
_AMT = rf"(\d{{1,3}}|{_WORDNUM})(?: ?(?:percent|%|points?))?"
_AMT_END = r"(?= (?:on|in|for|of|please|now|more|karo|kar do)\b|$)"
_VOL_CLAUSE = re.compile(r"\b(?:volume|sound|awaa?z|louder|quieter|softer)\b|"
                         r"\bturn (?:[\w']+ ){0,4}(?:up|down)\b|"
                         # 2026-12-25: "decrease it by 30", "isko 30 kam karo" moved 10.
                         r"\b(?:increase|decrease|reduce|raise|lower|boost) (?:it|this|that)\b|"
                         r"\b(?:bring|take) (?:it|this|that) (?:up|down)\b|"
                         r"\b(?:turn|put|set) (?:it|this|that) (?:up |down )?(?:to|at)\b|"
                         r"\b(?:kam|zyada|badha\w*|ghata\w*) (?:kar\w*|do|de)\b")
# Never "at 7" (a time) or "to full screen".
_VOL_TO = re.compile(rf"\b(?:to|till) {_AMT}{_AMT_END}")
# A level by name: "to max", "full volume", "awaaz aadhi kar do", "volume zero".
_VOL_NAMED = r"(max|maximum|full|poora|poori|half|aadha|aadhi|zero)"
_NAMED_END = (r"(?= (?:on|in|for|of|please|now|more|karo|kar|kardo|karde|kijiye|rakho|pe|par)\b|"
              r"$)")
_NAMED_LEVELS = {"half": 50, "aadha": 50, "aadhi": 50, "zero": 0, "down": 0}      # else 100
_VOL_ENDS = re.compile(rf"\bto (?:the )?{_VOL_NAMED}(?: volume)?{_NAMED_END}|"
                       r"\ball the way (up|down)\b")
_VOL_LEVEL = re.compile(rf"\b(?:volume|sound|awaa?z)(?: (?:ko|on|at|up|down))? {_VOL_NAMED}"
                        rf"{_NAMED_END}|\b{_VOL_NAMED} (?:volume|sound|awaa?z)\b")
_VOL_NOT = re.compile(r"\b(?:not|never|don't|dont|too|mat|nahi|nahin|is|it's|already|was|no|"
                      r"almost|nearly|close|near|under|below|less|from|lagbhag|kareeb|karib|"
                      r"kam|band|bandh|off|mute|stop|neeche|niche|dheer\w*|dheem\w*|"
                      r"should|shouldn't|limit|cap)\b")
# With a way word a level's name may be a person, an app or a song ("turn up the volume on
# Max", "turn up the song Full Volume"): only these say the level.
_VOL_LEVEL_WAY = re.compile(rf"\b(?:volume|sound|awaa?z)(?: (?:ko|at|up|down))? (?!max (?:pe|par)\b)"
                            rf"{_VOL_NAMED}{_NAMED_END}|\b(?:it|this|that) (?:up|down|louder|quieter|"
                            rf"softer) {_VOL_NAMED} (?:volume|sound|awaa?z)\b")
_VOL_WAY_TOO = re.compile(r"\b(?:crank|bump|pump|tez)\b")
# "Close to max", "not all the way up", "don't turn it up to max": just before the level.
_ENDS_NOT = re.compile(r"\b(?:not|almost|nearly|close|closer|near|nearer|half ?way)(?: (?:up|down))? $|"
                       r"\b(?:don't|dont|do not|never) (?:[\w']+ ){1,4}$")
# An amount said as one, in words none of the patterns below read ("20 percent less").
_VOL_SAID = re.compile(rf"\b(\d{{1,3}}|{_WORDNUM})(?: ?(?:percent|points?)\b| ?%| less\b)")
_ANY_NUM = re.compile(rf"\b(\d{{1,3}}|{_WORDNUM})\b")
_VOL_TIMES = re.compile(rf"\b(?:up|down|louder|quieter|softer|volume) (?:(twice)|({_WORDNUM}|\d) times)\b")
_VOL_HALF = re.compile(r"\b(?:by|in) half\b|\bhalve\b|\bhalf as loud\b")
_VOL_DOUBLE = re.compile(r"\bdouble (?:the |its |[\w']+(?:'s)? )*(?:volume|sound)\b|"
                         r"\b(?:double|twice|two times) as loud\b|\btwo times louder\b")
_VOL_BY = re.compile(rf"\bby {_AMT}{_AMT_END}|"
                     rf"\b(?:up|down|louder|quieter|softer|volume) (?!one more){_AMT}{_AMT_END}|"
                     rf"\b{_AMT} (?:up|down|louder|quieter|softer|kam|zyada|badha\w*|ghata\w*)\b")
_VOL_LOT = re.compile(r"\b(?:up|down|volume|louder|quieter|softer) (?:by )?a lot\b|"
                      r"\b(?:a lot|much|way|far) (?:louder|quieter|softer|higher|lower)\b|"
                      r"\bbahut (?:kam|zyada|tez)\b")
# Bare "volume 80" is a level, not 80 more; "increase volume 80" may be either.
_VOL_BARE = re.compile(rf"\bvolume {_AMT}{_AMT_END}")
_VOL_WAY = re.compile(r"\b(?:up|down|louder|quieter|softer|higher|lower|increase|decrease|reduce|raise|"
                      r"boost|kam|zyada|badha\w*|ghata\w*)\b")
_VOL_TOLD = re.compile(r"\b(?:went|goes|gone|was|were|is|it's|got|gets|had)(?: [\w']+){0,2} (?:to|by)\b")
_VOL_OTHER = re.compile(r"\b(?:bright\w*|screens?|monitors?|speed|seconds?|minutes?|timer|alarm|episode|"
                        r"season|page|tab)\b")
VOL_LOT = 30                                  # "a lot"; no amount and "a little" stay 10


def _volume_amount(said: str, args: dict) -> dict:
    """volume up / down with the amount his words give: "by 20", "to 30", "twice", "a lot",
    "by half", "double", "full", "zero". No amount in them: none is passed on (the step stays
    10), except Claude's own when his words say that number. A set with no level gets the
    level he named."""
    setting = args.get("direction") == "set" and args.get("level") is None
    if args.get("direction") not in ("up", "down") and not setting:
        return args
    base = {k: v for k, v in args.items() if k != "level"}
    level = args.get("level")
    agreed = level and (args["direction"] == "down" or level <= VOL_LOT) and \
        level in [_word_number(n) for n in _VOL_SAID.findall(normalize(said))]
    plain = args if agreed else base
    # "Turn it down. By 20." is one part; "turn it down, move this to 2" is two.
    low = re.sub(r"[,.;]\s*(?=(?:by|to) )", " ", said.lower())
    parts = [normalize(p) for p in _PIECE_SPLIT.split(low)]
    parts = [p for p in parts if _VOL_CLAUSE.search(p)]
    if len(parts) > 1:                        # "Spotify down by 20 and the PC up by 5"
        app = str(args.get("app") or "").lower()
        named = {p for p in parts for ws in _APP_WORDS.values() for w in ws if w in p.split()}
        parts = [p for p in parts if (app in p if app else p not in named)]
    if len(parts) != 1:
        return base if parts else plain
    low, up = parts[0], args["direction"] == "up"
    if _VOL_TOLD.search(low) or up and _VOL_OTHER.search(low):
        return base                           # "it went up to 100": not what he asks for
    # A level never moves it the other way.
    way = {} if setting else {"way": args["direction"]}
    no_way = not _VOL_WAY.search(low)
    bare = _VOL_BARE.search(low) if no_way else None
    ends, to, times, by = (rx.search(low) for rx in (_VOL_ENDS, _VOL_TO, _VOL_TIMES, _VOL_BY))
    if ends and _ENDS_NOT.search(low[:ends.start()]):
        ends = None
    level_rx = _VOL_LEVEL if no_way and not _VOL_WAY_TOO.search(low) else _VOL_LEVEL_WAY
    named = None if by or _VOL_NOT.search(low) else level_rx.search(low)
    if named and any((_word_number(n) or 0) >= 10 for n in _ANY_NUM.findall(low)):
        named = None                          # "keep the max volume at 50"
    if ends or named and not (to or bare):
        word = next(g for g in (ends or named).groups() if g)
        if named and not ends and no_way and up:
            way = {}                          # "half volume" from 90 is 50
        new = dict(base, direction="set", level=_NAMED_LEVELS.get(word, 100), **way)
    elif to or bare:
        n = _word_number((to or bare)[1]) or 0
        if bare and up:
            way = {}                          # no way in his words: 90 to 80 is right too
        new = dict(base, direction="set", level=n, **way) if n <= 100 else base
    elif setting:
        new = base
    elif _VOL_HALF.search(low):
        new = dict(base, direction="half") if args["direction"] == "down" else base
    elif _VOL_DOUBLE.search(low):
        new = dict(base, direction="double") if args["direction"] == "up" else base
    elif times:
        n = 2 if times[1] else _word_number(times[2]) or 1
        new = dict(base, level=min(VOL_LOT if up else 100, 10 * n))
    elif by:
        n = _word_number(next(g for g in by.groups() if g)) or 0
        # "Up 80" with no "by" may be "up to 80": in doubt the plain step.
        doubt = up and not by[1] and (n > VOL_LOT or _VOL_BARE.search(low))
        new = dict(base, level=n) if 0 < n <= 100 and not doubt else base
    else:
        new = dict(base, level=VOL_LOT) if _VOL_LOT.search(low) else plain
    if new != args:
        log.info("volume %s: his words say %s", args, new)
    return new


def _quieter(a: dict, b: dict) -> dict:
    """Two hearings of one volume up / down (_volume_amount): the quieter; up in two
    different ways is the plain step."""
    if a == b:
        return a
    for x, other in ((a, b), (b, a)):
        if x["direction"] == "set" and x.get("level") is None:
            return other                      # only one hearing names the level
    sets = [x for x in (a, b) if x["direction"] == "set"]
    if len(sets) == 2:
        return min(sets, key=lambda x: (x["level"], bool(x.get("way"))))
    steps = [x for x in (a, b) if x["direction"] in ("up", "down")]
    if "down" in [x["direction"] for x in (a, b)] + [x.get("way") for x in (a, b)]:
        half = [x for x in (a, b) if x["direction"] == "half"]
        return (sets or half or [max(steps, key=lambda x: x.get("level", 10))])[0]
    if len(steps) == 2:
        return min(steps, key=lambda x: x.get("level", 10))
    return dict({k: v for k, v in a.items() if k not in ("level", "way")}, direction="up")


_SONGS = rf"(?:(?P<n>\d{{1,2}}|{_WORDNUM}|a couple of|a few) (?:more )?(?:songs?|tracks?|gaan[ae]))"
_SKIP_SONGS = re.compile(rf"\b(?:skip|next|previous|forward|back|ahead)(?: (?:by|the|next|last|previous))* {_SONGS}\b|"
                         rf"\b(?:next|previous) (?:song|track) (?:(?P<two>twice)|(?P<x>\d|{_WORDNUM}) times)\b")


def _song_count(said: str, tool: str, args: dict) -> tuple[str, dict]:
    """"Skip two songs" / "next song three times": media next has no place for a number, so
    Claude's one skip dropped it (2026-12-25)."""
    if args.get("action") not in ("next", "previous") or tool == "app_control" and args.get("app") != "spotify":
        return tool, args
    hits = list(_SKIP_SONGS.finditer(normalize(said)))
    if len(hits) != 1:
        return tool, args
    m = hits[0]
    n = 2 if m["two"] else _word_number(m["n"] or m["x"]) or 1
    if n < 2:
        return tool, args
    log.info("%s %s: his words say %d songs", tool, args, n)
    app = {"app": args["app"]} if args.get("app") else {}
    return "media", dict(app, action=args["action"], times=min(10, n))


_HOW_LONG = re.compile(rf"(?<![\d.])\b(?P<n>\d{{1,3}}(?:\.\d+)?|{_WORDNUM}|half a|an?|a couple of|a few) "
                       r"(?P<u>seconds?|secs?|minutes?|mins?)\b")
_HOW_OFTEN = re.compile(rf"\b(?:(twice)|(\d|{_WORDNUM}) times)\b")
_SPEED_SAID = re.compile(r"\b(?:(?:double|half|normal) (?:the )?speed|speed (?:to |of |at )?(?:double|half|normal)|"
                         r"\d+(?:\.\d+)? ?x\b|\d+(?:\.\d+)? times (?:the |normal )*speed\b|"
                         r"\bat \d+(?:\.\d+)? times$|speed (?:to |of |at )?\d+(?:\.\d+)?)")


# "do minute peeche", "dedh guna speed" (only beside aage / peeche, or for a speed).
_HI_SPAN = re.compile(r"\b(ek|do|teen|chaar|char|paanch|panch|das|bees|tees|aadha)"
                      r"(?= (?:seconds?|secs?|minutes?|mins?)\b)")
_HI_COUNT = {"ek": "1", "do": "2", "teen": "3", "chaar": "4", "char": "4", "paanch": "5",
             "panch": "5", "das": "10", "bees": "20", "tees": "30", "aadha": "half a"}
_HI_WAY = re.compile(r"\b(?:aage|peeche|piche|pichhe)\b")
# "Ek minute, aage karo", "one second, go back", "wait a minute go back": a wait, no length.
_UNIT = r"(?:seconds?|secs?|minutes?|mins?)\b"
# (Not "one minute, thirty seconds back": one length.)
_NO_MORE = rf"(?!\W+(?:(?:and|aur) )?(?:\d+|{_WORDNUM}|{'|'.join(_HI_COUNT)}) {_UNIT})"
_WAIT = re.compile(rf"^\W*(?:(?:just|only|hey|ok|okay|achha|accha)\W+)*(?:an?|one|1) {_UNIT}{_NO_MORE}\s*[,.;!?]+(?=\s*\w)|"
                   rf"\b(?:wait|hold on|hang on|give me|ruko|ruk|ruk jao)\W+(?:just )?(?:an?|one|1|ek|do) {_UNIT}{_NO_MORE}|"
                   rf"\bek (?={_UNIT}{_NO_MORE}(?!\s+(?:aage|peeche|piche|pichhe)\b))|"
                   rf"\bdo {_UNIT}{_NO_MORE}\s*[,.;!?]+(?=.*\b(?:aage|peeche|piche|pichhe)\b)")
# "Do guna kam", "2x slower": less, so never that speed.
_SLOW = r"(?:kam|slow\w*|dheer\w*|dheem\w*|ghat\w*|less|mat|nahi|nahin)\b"
_TIMES_SLOWER = re.compile(rf"(?:\d ?x|\btimes|\bguna|\btwice)(?: (?:the|speed|as|se))* {_SLOW}")


def _control_amount(said: str, tool: str, args: dict) -> dict:
    """How far, how fast or how often, when Claude's action came without it (2026-12-25):
    a seek went 10 s, "double speed" one step, a key once. What Claude did fill in stays."""
    low = normalize(re.sub(r"(?<=\d)\.(?=\d)", "·", said)).replace("·", ".")
    if tool == "keys" and not args.get("times"):
        hits = _HOW_OFTEN.findall(low)
        n = (2 if hits[0][0] else _word_number(hits[0][1]) or 1) if len(hits) == 1 else 1
        return dict(args, times=min(10, n)) if n > 1 else args
    if tool != "app_control":
        return args
    action = args.get("action")
    if action in ("forward", "back") and not args.get("seconds"):
        low = normalize(re.sub(r"(?<=\d)\.(?=\d)", "·", _WAIT.sub(" ", said.lower()))).replace("·", ".")
        if _HI_WAY.search(low):
            low = _HI_SPAN.sub(lambda m: _HI_COUNT[m[1]], low)
        hits = list(_HOW_LONG.finditer(low))
        total = 0
        for m in hits:
            n = float(m["n"]) if "." in m["n"] else 0.5 if m["n"] == "half a" else 1 if m["n"] in ("a", "an") else _word_number(m["n"]) or 0
            total += int(n * (60 if m["u"].startswith("m") else 1))
        # One length, or "1 minute 30 seconds"; anything else is not one seek.
        if total and (len(hits) == 1 or len(hits) == 2 and
                      hits[0]["u"][0] == "m" and hits[1]["u"][0] == "s" and
                      low[hits[0].end():hits[1].start()].strip() in ("", "and")):
            log.info("app_control %s: his words say %d s", action, total)
            return dict(args, seconds=total)
    if action in ("faster", "slower", "speed") and args.get("app") in ("youtube", "netflix") \
            and not args.get("keys") and not _TIMES_SLOWER.search(low):
        if action != "slower" and not re.search(rf"\b{_SLOW}", low):
            low = re.sub(r"\bdedh guna\b", "1.5x", re.sub(r"\bdo guna\b", "2x", low))
        hits = _SPEED_SAID.findall(low)
        if len(hits) == 1:
            log.info("app_control %s: his words say %r", action, hits[0])
            return dict(args, action="speed", keys=hits[0])
    return args


# ---- parts Claude left out (design note: "when I give Jarvis tasks that have
# multiple steps, it almost always doesn't do the second part"; 12:48 "Play Netflix on
# the third monitor" -> media play only: media has no monitor slot, so the screen was
# dropped; 20 Nov "Shift my Spotify to third monitor in full screen" -> the move only).
_FULL_ASK = re.compile(r"\bfull\s?-?screen\b")
_FULL_NOT = re.compile(r"\b(?:exit|leave|close|quit|out of|get out|undo|cancel|stop|turn off|"
                       r"without|no|not|never|don't|dont|do not|remove|hatao|band)\b"
                       r"(?:\s+[\w']+){0,3}\s+full\s?-?screen\b|"
                       r"\bfull\s?-?screen\s+(?:off|band|hatao|nahi|mat)\b|\bnot\s+in\s+full"
                       r"\s?-?screen\b")
# The app a window move / full screen goes to, by the action that brought it up.
_VIDEO_SITES = {"netflix": "netflix", "youtube": "youtube", "prime": "prime",
                "prime video": "prime", "primevideo": "prime", "hotstar": "hotstar",
                "jiohotstar": "hotstar", "brave": "brave", "vlc": "video player",
                "video player": "video player", "player": "video player"}


def _shown_app(tool: str, args: dict) -> str:
    """The app this action shows, for a window move ("" = the window in front)."""
    a = whichbrowser.key(
        str(args.get("app") or args.get("name") or args.get("site") or "").strip().lower())
    if tool in ("netflix_open", "netflix_play") or a == "netflix":
        return "netflix"
    if tool.startswith("spotify"):
        return "spotify"
    if tool in ("youtube_play", "youtube_search", "youtube_open", "video", "pick_video"):
        return "brave"
    if tool == "streaming":
        return _VIDEO_SITES.get(a, "brave")
    if tool == "appletv":
        return "apple tv"
    if tool == "open_place":
        return ""
    return a


def _full_target(tool: str, args: dict) -> tuple[str, dict] | None:
    """The step that makes what this action shows full screen, or None (Spotify has no
    full screen: maximized instead)."""
    app = _shown_app(tool, args)
    if app == "spotify":
        return "window", {"action": "maximize", "app": "spotify"}
    if tool == "open_place" or app in ("video player", "vlc"):
        return "app_control", {"app": "video player", "action": "full_screen"}
    site = _VIDEO_SITES.get(app)
    if site:
        return "app_control", {"app": site, "action": "full_screen"}
    return None


# Actions that bring something up on a screen (a screen named with any other action is
# where the thing is, not where it goes: "pause the video on my second monitor").
_SHOWS = {"open_app", "netflix_open", "netflix_play", "youtube_play", "youtube_search",
          "youtube_open", "video", "spotify_play", "spotify_resume", "open_place",
          "web_search", "open_url", "ai_ask", "whatsapp_open", "email_draft", "outlook_web",
          "streaming", "appletv", "pick_video", "pick_song", "playlist_song",
          "commands_page", "summarize"}


def _shows(tool: str, args: dict) -> bool:
    if tool == "media":
        return str(args.get("action") or "") in ("play", "play_pause")
    if tool in ("streaming", "appletv"):
        return str(args.get("op") or "play") in ("play", "resume", "open", "play_title",
                                                  "search")
    if tool == "browser":            # a tab shown (Brave in front, then moved)
        return str(args.get("op") or "") in ("switch", "navigate", "new_tab")
    return tool in _SHOWS


_OTHER_SITE = {
    "prime": re.compile(r"\b(?:amazon prime video|amazon prime|prime video|primevideo|"
                        r"amazon video)\b"),
    "hotstar": re.compile(r"\b(?:jio ?hotstar|disney\+? ?hotstar|hot ?star)\b"),
}
_SAYS_NETFLIX = re.compile(r"\bnet ?flix\b")


def wrong_site(said: str, steps: list, alt: str | None = None) -> list:
    """Netflix's own actions when his words name Prime Video or JioHotstar and not
    Netflix (design note: "I have clearly told it to open Prime Video", and
    "play Mockingjay Part 1" went to Netflix): that site's play instead (jarvis.
    streaming_flow, by its address, never Netflix). A window move, full screen or other
    player control aimed at Netflix goes to that site too. Runs before missing_parts."""
    low = _clean(" ".join(x for x in (said, alt or "") if x))
    if _SAYS_NETFLIX.search(low):
        return steps
    sites = [k for k, rx in _OTHER_SITE.items() if rx.search(low)]
    if len(sites) != 1:
        return steps
    out = []
    for t, a in steps:
        if t == "netflix_open" and a.get("title"):
            log.info("claude chose Netflix for %r but he named %s: playing it there", a["title"],
                     sites[0])
            out.append(("streaming", {"site": sites[0], "op": "play",
                                      "title": str(a["title"])}))
        elif t in ("media", "window", "app_control") and \
                str(a.get("app") or "").lower() == "netflix":
            out.append((t, dict(a, app=sites[0])))
        else:
            out.append((t, a))
    return out


# The pieces of his sentence (a screen or "full screen" belongs to the piece it is in).
_PIECE_SPLIT = re.compile(r"\s*(?:[,;.!?]+|\b(?:and then|and|then|also|plus|but|after "
                           r"that|aur|phir)\b)\s*")
_NAME_STOP = {"the", "a", "an", "my", "on", "in", "to", "of", "and", "some", "it", "this",
              "that", "video", "song", "music", "movie", "show", "play", "open"}
# Words that name the app an action shows ("netflix", "youtube"...).
_APP_WORDS = {"netflix": {"netflix"}, "spotify": {"spotify"},
              "brave": {"youtube", "brave", "browser", "video", "videos"},
              "prime": {"prime"}, "hotstar": {"hotstar", "jiohotstar"},
              "apple tv": {"apple"}, "video player": {"vlc", "player"},
              "youtube": {"youtube", "video"}}


def _pieces(low: str) -> list[str]:
    return [c for c in _PIECE_SPLIT.split(low) if c and c.strip()]


def _step_words(tool: str, args: dict) -> set[str]:
    """Words in his sentence that point at this action: its app, title or query."""
    app = _shown_app(tool, args)
    out = set(_APP_WORDS.get(app, set())) | whichbrowser.grounds(app)
    app = str(args.get("app") or args.get("name") or args.get("site") or "").lower()
    out |= set(re.findall(r"[a-z0-9]+", app))
    for k in ("title", "query", "name", "url"):
        out |= {w for w in re.findall(r"[a-z0-9]+", str(args.get(k) or "").lower())
                if len(w) >= 3 and w not in _NAME_STOP}
    return out - _NAME_STOP


def _step_for(clause: str, acts: list, want) -> int | None:
    """The index (in acts) of the action this piece of his sentence is about: the one it
    names (app, title, query), else the only one that fits `want` when the piece names
    none of the others. None when it can't tell."""
    words = set(re.findall(r"[a-z0-9]+", clause))
    named = [i for i, (t, a) in enumerate(acts) if _step_words(t, a) & words]
    fits = [i for i in named if want(*acts[i])]
    if len(fits) == 1:
        return fits[0]
    if fits:
        return fits[-1]
    if named:
        return None                       # it names another action ("make Spotify ...")
    fits = [i for i, (t, a) in enumerate(acts) if want(t, a)]
    return fits[0] if len(fits) == 1 else None


def _screen_clause(low: str, context: str | None) -> tuple[int, str] | None:
    """(screen number, the piece of the sentence that names it), strict."""
    for c in _pieces(low):
        n = screen_number(c, context, strict=True)
        if n is not None:
            return n, c
    return None


def missing_parts(said: str, steps: list, context: str | None = None,
                  alt: str | None = None) -> list:
    """Claude's actions plus the parts of his words they leave out: the screen he named
    (a window move after the action that shows something) and "full screen". Each goes
    with the action of the piece of his sentence it is in ("play Dark on Netflix on the
    second screen and pause Spotify": after Dark), and only to an action that shows
    something. Both hearings must name the screen (or the second hearing is missing).
    Never adds to a question, an answer or a window move / full screen already there."""
    acts = [s for s in steps if s[0] not in ("ask", "answer", "ignore")]   # same objects
    if not acts:
        return steps
    out = list(steps)
    low = _clean(said)
    has_move = any(x == "window" and y.get("action") == "move" for x, y in acts)

    def after(act) -> int:
        return next(i for i, s in enumerate(out) if s is act) + 1

    found = _screen_clause(low, context)
    if found is not None and alt and alt.strip():
        other = _screen_clause(_clean(alt), context)
        if other is None or other[0] != found[0]:
            found = None
    if found is not None and not has_move and not any(y.get("monitor") for _, y in acts):
        n, clause = found
        k = _step_for(clause, acts, _shows)
        if k is not None:
            t, a = acts[k]
            app = _shown_app(t, a)
            if app or t not in ("media",):
                step = ("window", {"action": "move", "app": app, "monitor": n})
                out.insert(after(acts[k]), step)
                log.info("claude left out screen %d: moving %s there after %s", n,
                         app or "the window in front", t)
    asked = [c for c in _pieces(low) if _FULL_ASK.search(c) and not _FULL_NOT.search(c)]
    if asked and (not alt or not alt.strip() or _FULL_ASK.search(_clean(alt))):
        has_full = any(y.get("action") in ("full_screen", "maximize") or
                       y.get("op") in ("full_screen", "maximize") for _, y in acts)
        if not has_full:
            k = _step_for(asked[0], acts, lambda t, a: _shows(t, a) and
                          _full_target(t, a) is not None)
            target, src = None, None
            if k is not None:
                src = acts[k]
                target = _full_target(*src)
            elif has_move:
                mv = next(st for st in acts if st[0] == "window" and
                          st[1].get("action") == "move")
                src = mv
                target = _full_target("window", {"app": mv[1].get("app") or ""})
            if target is not None:
                # After the move that goes with it, if there is one.
                pos = after(src)
                if pos < len(out) and out[pos][0] == "window" and \
                        out[pos][1].get("action") == "move":
                    pos += 1
                out.insert(pos, target)
                log.info("claude left out full screen: adding %s %s", *target)
    return out


# ---- names he has said before (2026-11-18 hearing probe) ----------------------------
def _squash(t: str) -> str:
    return re.sub(r"[^a-z0-9]", "", (t or "").lower())


def _ratio(a: str, b: str) -> float:
    import difflib
    return difflib.SequenceMatcher(None, _squash(a), _squash(b)).ratio()


def _bare(name: str) -> str:
    return re.sub(r"\s*\(.*?\)", "", name).strip().lower()


def _known_in(hearing: str, known: list[str]) -> int:
    """How many known names a hearing contains (close spellings count)."""
    words = re.findall(r"[a-z0-9']+", (hearing or "").lower())
    hits = 0
    for k in (_bare(n) for n in known):
        n = len(k.split())
        best = 0.0
        for size in {max(1, n - 1), n, n + 1}:
            for i in range(0, max(1, len(words) - size + 1)):
                best = max(best, _ratio(" ".join(words[i:i + size]), k))
        hits += best >= 0.8
    return hits


def _named(args: dict) -> list[str]:
    out = []
    for k in ("query", "title", "name", "tab", "contact"):
        out += [w for w in content_words(str(args.get(k, ""))) if len(w) > 1]
    return out


def pick_hearing(text: str, second: str | None, args: dict, known: list[str]) -> str:
    """Which hearing the text rules read: the one with more known names, else the one
    sharing more words with the model's choice, else Whisper's (text)."""
    if not second or _norm(second) == _norm(text):
        return text
    if known:
        kt, ks = _known_in(text, known), _known_in(second, known)
        if kt != ks:
            return second if ks > kt else text
    want = _named(args)
    if not want:
        return text

    def hits(h: str) -> int:
        hw = [w for w in content_words(h) if len(w) > 1]
        return sum(any(grounded(q, w) for w in hw) for q in want)
    return second if hits(second) > hits(text) else text


def snap_name(name: str, history: list[str], known: list[str]) -> str:
    """A name pulled from his words, snapped to one he has said before when it's that
    name misheard ("things school" 0.87 -> Think School; "think media" 0.48 stays).
    Only to names from his own history, never when the words already are a known name."""
    core = " ".join(w for w in name.split() if w not in ("youtube", "channel", "tab"))
    if not core or not history or any(_squash(core) == _squash(_bare(k)) for k in known):
        return name
    best = max((_bare(k) for k in history), key=lambda k: _ratio(core, k))
    if _ratio(core, best) >= 0.8:
        log.info("%r is %r misheard (a name he said before)", name, best)
        return best
    return name


_NOT_NAMEY = {"how", "to", "for", "what", "why", "best", "video", "videos", "song", "songs",
              "review", "news", "latest", "new", "trailer", "recipe", "tutorial",
              "highlights", "music", "lofi", "playlist", "mix", "live", "today", "funny",
              "clips", "episode", "next", "something", "anything", "chill", "sad", "happy"}


def agreed_name(query: str, text: str, alt: str | None) -> str:
    """The model's spelling of a name both hearings had ("Think School" in "open think
    school" and "open thinkschool"), or "". Only name-like queries: 1-4 words, one
    capitalised, no topic words ("how to make paneer tikka" is a search, not a name)."""
    words = query.split()
    if not alt or not 1 <= len(words) <= 4 or not any(w[:1].isupper() for w in words) or \
            any(w.lower().strip(".,'") in _NOT_NAMEY for w in words):
        return ""
    core = _squash(query)
    if len(core) < 3:
        return ""

    def has(h: str) -> bool:
        if core in _squash(h):
            return True
        hw = re.findall(r"[a-z0-9']+", h.lower())
        return all(any(_ratio(q, w) >= 0.85 for w in hw)
                   for q in content_words(query) if len(q) > 2)
    return query.strip() if has(text) and has(alt) else ""


def _snap(tool: str, args: dict, history: list[str], known: list[str]) -> dict:
    if tool not in ("youtube_open", "pick_video") or not history:
        return args
    out = dict(args)
    for k in ("query", "tab"):
        if out.get(k):
            out[k] = snap_name(str(out[k]), history, known)
    return out


# Actions that start or change what plays: the words must be a request to Jarvis.
def starts_playback(tool: str, args: dict) -> bool:
    if tool in ("youtube_play", "video", "pick_video", "spotify_play", "spotify_resume",
                "netflix_open", "next_episode", "playlist_song"):
        return True
    if tool == "open_place":
        return args.get("kind") != "folder"
    if tool == "media":
        return args.get("action") in ("play", "play_pause", "next", "previous", None)
    if tool == "app_control":
        return args.get("action") in ("next", "previous", "play", "play_pause",
                                      "next_episode")
    return False


# Actions that open something: also only for a request (2026-11-18: "did you see Gmail
# is down" must not open Gmail now that app names count).
_OPENS = {"open_app", "youtube_open", "youtube_search"}


def _apple_tv(text: str, tool: str, args: dict, alt: str | None = None,
              answering: bool = False, multi: bool = False) -> tuple[str, dict] | None:
    """Apple TV runs in its own Windows app, never in the browser (design note
    20:52): Claude's open / play / pause / full screen choices for words that name Apple
    TV land on jarvis.appletv (its answer to "Which show?" too). Only a request to Jarvis
    (a design rule); None: the usual checks decide. multi: one of several actions (each is
    moved by its own tool and arguments, never by the whole sentence)."""
    try:
        from . import appletv
        routed = appletv.route(text, tool, args, alt=alt, answering=answering, multi=multi)
    except Exception:
        log.exception("apple tv routing failed on %r", text)
        return None
    if routed is None:
        return None
    if not answering and (talks_to_others(text) or not (
            asks_jarvis(text) or (alt and asks_jarvis(alt)))):
        log.info("%r: about Apple TV but not a request; usual checks", text)
        return None
    log.info("%s %r -> %s %r (the Apple TV app)", tool, args, routed[0], routed[1])
    return routed


def _second_brain(text: str, tool: str, args: dict, multi: bool = False,
                  answering: bool = False) -> tuple[str, dict] | None:
    """Second Brain's own actions win (2026-11-19): "turn off second brain" never shuts
    Jarvis down, "close second brain" is never the screen agent's "close an app", "open
    second brain" never open_app (it would bring up Jarvis's own pythonw window). Talk to
    someone else isn't for it (a design rule); an "implement" that doesn't name Second Brain
    must read as a request. None: the usual checks decide."""
    from . import secondbrain
    routed = secondbrain.route(text, tool, args, multi=multi, answering=answering)
    if routed is None:
        return None
    if routed[0] in secondbrain.TOOLS and not answering and (
            talks_to_others(text) or (not secondbrain.mentions(text) and
                                      not asks_jarvis(text))):
        log.info("%r: %s isn't asked for here", text, routed[0])
        return ("ignore", {}) if tool in secondbrain.TOOLS else None
    if (routed[0] == "remember" or routed[1].get("action") == "note") and re.search(
            r"\b(?:passwords?|passcode|pin|otp|cvv|card number|bank details|upi pin)\b",
            text.lower()):
        # "Note this: my Wi-Fi password is ..." (2026-11-20): never kept, like remember.
        from .agent import HARD_MSG
        log.info("%r: a password or code to note; refused", text)
        return "answer", {"text": HARD_MSG}
    if routed != (tool, args):
        log.info("%s %r -> %s %r (Second Brain)", tool, args, routed[0], routed[1])
    return routed


def _relay(text: str, tool: str, args: dict, multi: bool = False,
           answering: bool = False) -> tuple[str, dict] | None:
    """Relay's own action wins (2026-11-28): "shut down Relay" is never jarvis_shutdown,
    "pause Relay" never pauses the video, "start Relay" never open_app. Talk to someone
    else isn't for it (a design rule). None: the usual checks decide."""
    from . import relayctl
    if not answering and relayctl.mentions(text) and talks_to_others(text) and \
            tool in (relayctl.TOOL, "jarvis_shutdown", "media", "open_app"):
        log.info("%r: Relay isn't asked for here", text)
        return "ignore", {}
    routed = relayctl.route(text, tool, args, multi=multi, answering=answering)
    if routed is None:
        return None
    if routed != (tool, args):
        log.info("%s %r -> %s %r (Relay)", tool, args, routed[0], routed[1])
    return routed


def sanity_check(text: str, tool: str, args: dict, context: str | None = None,
                 alt: str | None = None, answering: bool = False, *,
                 second: str | None = None, known: list[str] | None = None,
                 history: list[str] | None = None, last: dict | None = None,
                 multi: bool = False, roman: str | None = None,
                 sure: bool | None = None) -> tuple[str, dict]:
    """The checks after the model. alt: every other hearing, joined (second English +
    the Hindi one in Roman letters), for "were these words said". second: the second
    English hearing on its own: the text rules read whichever hearing names more of his
    known names (2026-11-18). known / history: names he said before (all / his own
    history, for snapping). last: the command just before, for corrections. multi: one
    of several actions from one request (no whole-sentence rewrites). roman: the Hindi
    hearing in Roman letters on its own. sure: True after a sure wake or typed words
    (a plain request then skips has_evidence's word list: trusted_request), False after
    an unsure wake, None when not known (strict, as before 2026-11-27)."""
    known = list(known or [])
    text, alt, second = unglue(text), unglue(alt) if alt else alt, \
        unglue(second) if second else second
    # Each hearing on its own, for the request judgement ("ple seedhe maut" is a request
    # even when the English hearing is nonsense).
    others = [h for h in (second, roman) if h] or ([alt] if alt else [])
    # A correction may pick another of the open videos ("not that one, the other one").
    correcting = corrects_last(text, tool, args, last)
    use = pick_hearing(text, second, args, known)
    if use is not text:
        log.info("reading the second hearing %r (more of his names)", use)
    heard_all = ". ".join(x for x in (text, alt) if x)
    if correcting:
        heard_all += " " + right_now(context)
    if tool == "spotify_play":
        args = liked_songs(args)
    args = unswap_episode(text, second, tool, args)
    routed = _second_brain(text, tool, args, multi=multi, answering=answering)
    if routed is not None:
        return routed
    if tool == "ignore" and second and not multi and not answering:
        # "Stop secondary." / "Stop Second Brain" (his log: ignored): the second hearing
        # names it in full and the first sounds the same.
        routed = _second_brain(second, tool, args)
        if routed and routed[0] in ("start_second_brain", "stop_second_brain") and \
                hearings_agree(text, second) and not talks_to_others(text) and \
                text.split()[:1] == second.split()[:1]:
            log.info("reading the second hearing %r (Second Brain)", second)
            return routed
    routed = _relay(text, tool, args, multi=multi, answering=answering)
    if routed is not None:
        return routed
    routed = _apple_tv(text, tool, args, alt=alt, answering=answering, multi=multi)
    if routed is not None:
        return routed
    tool, args = _sanity(use, tool, args, context, heard_all=heard_all,
                         answering=answering, multi=multi)
    args = _fix_monitor(use, tool, args, context)
    if tool == "volume":
        heard = [_volume_amount(h, args) for h in (text, second) if h]
        args = _quieter(*heard) if len(heard) == 2 else (heard or [args])[0]
    elif tool in ("media", "app_control"):
        tool, args = _song_count(use, tool, args)
    if tool in ("app_control", "keys"):
        args = _control_amount(use, tool, args)
    args = _snap(tool, args, list(history or []), known)
    if tool in ("youtube_play", "video") and last and             float(last.get("age", 1e9)) <= FOLLOW_S and             last.get("tool") in ("youtube_search", "youtube_open", "pick_video"):
        # "Play the second one" right after a YouTube list: that list's second video,
        # not a new search (2026-11-18 11:50 check; owner: commands are often linked).
        # ("the second one" alone is no pick: here the list is the one just opened)
        pick = nth_pick(use.rstrip(" .!?") + " on this list")
        if pick and not pick.get("tab"):
            log.info("%s %r -> video number %d on the list just opened", tool, args,
                     pick["n"])
            return "pick_video", {"n": pick["n"], "screen": True}
    low_all = heard_all.lower()
    if tool in ("remember", "ignore") and _SAVE_SECRET.search(text.lower()):
        # "Remember that my Wi-Fi password is ..." (2026-11-18 sweep: silently ignored):
        # never kept, and he sees why (red, rule 32: must_refuse colours it).
        from .agent import HARD_MSG
        log.info("%r: a password or code to keep; refused", text)
        return "answer", {"text": HARD_MSG}
    if tool == "jarvis_shutdown" and not _OFF_JARVIS.search(low_all):
        # "Turn it off" turned Jarvis off (bench 2026-11-18), and only he can start it
        # again: Jarvis goes off only when the words say so.
        log.info("%r doesn't say to turn Jarvis off", text)
        return ("ask", {"question": "Turn what off?"}) if asks_jarvis(text) else \
            ("ignore", {})
    if tool in ("ignore", "jarvis_shutdown"):
        return tool, args
    if not answering and tool in ("screen_task", "dictate", "answer", "ask", "web_search"):
        # "Type Hunger Games Catching Fire" (design note: Claude's screen_task
        # was dropped as "no words ask for it"; 20:49 the paid screen agent took ~30 s):
        # his words go into the box he means, locally (jarvis.typer), also as one step of
        # several. Only while that module is on; the words come from his request.
        from . import typer
        typed = typer.from_model(text, tool, args, second=second)
        if typed is not None:
            log.info("%s %r: words to type; %s", tool, args, typed[0])
            return typed
    if not answering and last and last.get("tool") == "email_draft" and \
            float(last.get("age", 1e9)) <= FOLLOW_S and _SEND_IT.search(text.lower()):
        # "Yeah send it now" right after a draft (2026-11-18 sweep: a screen task, which
        # could have reached the Send button): Send is always his (a design rule).
        from .agent import NO_SEND_MSG
        log.info("%r: send the draft; never Jarvis", text)
        return "answer", {"text": NO_SEND_MSG}
    if not answering and _LATER_SELF.search(text.lower()) and \
            not _NOW_WORDS.search(text.lower()):
        # "I need to email him later" (2026-11-18 sweep: "Who should the email go
        # to?"): his own plan, not a request (a design rule).
        log.info("%r is his own plan for later; ignoring", text)
        return "ignore", {}
    if tool not in ("spend", "credit", "api_resume") and asks_spend(text):
        # A question about Jarvis's own API costs, however it's put: the tracker (the
        # model has no tool for it and searched the web, 2026-11-18 11:04).
        from .commands import _spend_args, normalize
        log.info("%s %r: a question about the API costs; the spend tracker", tool, args)
        return "spend", _spend_args(normalize(text))
    if tool not in ("guardian", "add_task") and not answering and not multi:
        # His own task list, however it's put ("how many tasks are overdue", "what did
        # the Guardian do"): the Guardian's answer (jarvis.guardian, 2026-11-19). The
        # model has no tool for it; narrow: never a request to open / play something.
        from .guardian import adds as adds_task, asks as asks_guardian
        kind = asks_guardian(text)
        if kind:
            log.info("%s %r: a question about his tasks; the Guardian", tool, args)
            return "guardian", {"ask": kind}
        # His stocks ("how's the market", "any news on Nvidia"): the equity agent
        # (jarvis.equity, 2026-11-19), never a web search or a buy / sell answer.
        from .equity import asks as asks_equity
        eq = asks_equity(text) if tool != "stocks" else None
        if eq:
            log.info("%s %r: a question about his stocks; the equity agent", tool, args)
            return "stocks", eq
        # "Add a task ..." that Claude answered ("I can't set up tasks", 2026-11-19) or
        # sent to Google Tasks' page / the screen: the Guardian adds it.
        new = adds_task(text) if tool in ("answer", "web_search", "open_app",
                                          "screen_task", "ask") else None
        if new:
            log.info("%s %r: a task to add; the Guardian", tool, args)
            return "add_task", new
    if tool in ("wifi_connect", "audio_output") and _TURN_OFF.search(text.lower()):
        # "Turn off the wifi" is a setting (the easier tier: asks first), not a switch to
        # a network called "off" (bench 2026-11-18).
        log.info("%s %r: the words turn it off; a setting on screen", tool, args)
        tool, args = "screen_task", {"goal": text, "app": "settings"}
    if tool == "app_control" and str(args.get("action", "")) in ACCOUNT_ACTIONS:
        log.info("app_control %s: a light account action; on screen after his OK",
                 args.get("action"))
        tool, args = "screen_task", {"goal": text, "app": args.get("app") or ""}
    if tool in ("whatsapp_open", "open_app"):
        from .agent import HARD_MSG, hard_request
        if hard_request(text) == "chat":
            # "Call Mom on WhatsApp" just opened her chat (2026-11-18 sweep): calls,
            # blocking and reporting are never Jarvis's; he sees why (red, rule 32).
            log.info("%s %r: a call / block / report; refused", tool, args)
            return "answer", {"text": HARD_MSG}
    if tool == "whatsapp_open" and not args.get("contact") and re.search(
            r"\b(?:inbox|e-?mails?|mails?|gmail|outlook)\b", text.lower()) and not re.search(
            r"\b(?:whats\s*app|instagram|insta|telegram|discord|slack|teams|dms?)\b",
            text.lower()):
        # "Check my inbox" (2026-11-18 sweep: WhatsApp): his mail, the default app.
        log.info("whatsapp_open: the words are about mail; open_app email")
        return "open_app", {"name": "email"}
    if tool == "media" and args.get("action") == "mute" and re.search(
            r"\bun-?mute\b", text.lower()):
        args = dict(args, action="unmute")        # Claude's "mute" only flips it
    if tool == "media" and args.get("action") == "play" and not answering:
        title = episode_title_in(text)
        if title:
            # "Play Hannibal season 1 episode 3." became a plain "play" and the title was
            # lost (his log): the file on his drives, else Netflix if it was chosen.
            if not re.search(r"\bnet ?flix\b", text.lower()) and _on_drives(title):
                return "open_place", {"query": title, "kind": "file"}
            if args.get("app") == "netflix":
                return "netflix_open", {"title": title}
    if tool == "media" and args.get("action") == "play" and args.get("app") == "netflix" \
            and not answering:
        title = netflix_title_in(text)
        if title:
            # "Play Netflix, Brooklyn Nine-Nine." (2026-11-26 23:58) became "play
            # Netflix" and the title was lost: the title goes with it.
            log.info("%r names a title on Netflix: %r", text, title)
            return "netflix_open", {"title": title}
    if tool == "netflix_open" and not answering and not re.search(
            r"\bnet ?flix\b", f"{text} {alt or ''}".lower()):
        title = str(args.get("title") or "")
        if _EPISODE_WORDS.search(title.lower()) and _on_drives(title):
            # "Play Hannibal season 1, episode 4." (2026-11-26 23:14) searched Netflix;
            # 13 s later "...from my files" found it on his drive. A season and episode
            # he has on his drives, with no Netflix named: the file.
            log.info("%r: %r is on his drives; the file, not Netflix", text, title)
            return "open_place", {"query": title, "kind": "file"}
    if tool == "media" and args.get("action") == "play" and not answering:
        m = _NAMED_VIDEO.match(whichbrowser.spoken(
            " ".join(re.sub(r"[\"!?.,;:]+", " ", text.lower()).split())))
        what = m.group("what").strip() if m else ""
        words = [w for w in name_words(what) if w not in _VIDEO_FILLER]
        # What "play" would resume: the playing / paused sessions' titles only (an open
        # tab that matches is the video lane's to find).
        ctx = " ".join(re.findall(r"(?:playing|paused): [^(]*\(([^)]*)\)",
                                  (context or "").lower()))
        if words and not any(re.search(rf"\b{re.escape(w)}", ctx) for w in words):
            # "Continue the cooking video" with a CS2 video paused (2026-11-24 audit):
            # resuming would play the wrong one. A video he describes that nothing open
            # matches: the video lane (an open tab first, else YouTube).
            log.info("%r names a video nothing open matches (%r); video", text, what)
            return "video", {"query": " ".join(words)}
    if tool == "add_task":
        m = _ON_MY_LIST.match(" ".join(re.sub(r"[\"!?.,;:]+", " ", text.lower()).split()))
        if m and m.group("t").strip():
            # "Put the bill split on my to-do list" was saved as "put the bill split"
            # (2026-11-24 audit): the task is what goes on the list.
            title = re.sub(r"^(?:the|a|an)\s+", "", m.group("t").strip())
            args = dict(args, title=title[:1].upper() + title[1:])
    if tool == "whatsapp_open" and not args.get("voice_note"):
        said_msg = chat_message(text)
        if said_msg:
            # "Send I'm on my way to Mom" (2026-11-24 audit): the words are a message to
            # send, not just her chat. The screen agent writes it after his "allowed,
            # allowed" (a design rule), like "send hi to Mom on WhatsApp".
            msg, to = said_msg
            to = str(args.get("contact") or "").strip() or to
            log.info("whatsapp_open %r: a message to send (%r to %r)", args, msg, to)
            return "screen_task", {"goal": f"send {to} a WhatsApp message saying {msg}",
                                   "app": "whatsapp", "message": msg, "to": to}
    note_from = voice_note_from(text) if tool in (
        "screen_task", "whatsapp_open", "media", "ask") else None
    if note_from:
        # "Play the voice note from Ankit Chakraborty" (2026-11-18 15:19: screen_task,
        # dropped as "no words ask for it"): his WhatsApp chat, its newest voice note.
        # The model's spelling of the person when it gave one (it knows his names:
        # "Ankit" for the hearing's "Arijit").
        who = str(args.get("contact") or args.get("to") or "").strip() or note_from
        log.info("%s %r: %r's voice note on WhatsApp", tool, args, who)
        return "whatsapp_open", {"contact": who, "voice_note": True}
    if tool == "screen_task":
        name = taskbar_app(text, args)
        if name:
            # "Click on the Spotify icon in the taskbar": bring that app up (the screen
            # agent works inside one window and "couldn't find taskbar", 14:39).
            log.info("screen_task %r: an app in the taskbar, so open_app %r",
                     args.get("goal"), name)
            return "open_app", {"name": name}
        tool, args = _screen_check(text, args, heard_all, others)
        if tool != "screen_task":
            return tool, args
    if tool in ("ask", "answer"):
        if talks_to_others(text):
            # A question back to talk opens a 15 s answer window (2026-11-18 probe:
            # "Jarvis keeps pausing my video" got "what should I do about the pausing?").
            log.info("%r is talk to someone else; no %s", text, tool)
            return "ignore", {}
        if not answering and not any(asks_jarvis(h) for h in [text] + others) and \
                not _ANY_QUESTION.search(f"{text} {alt or ''}".lower()):
            # A remark, not a request or a question (2026-11-18 sweep: "That video was so
            # funny, I can't believe it" got "Haha, right?"; bench: "Do that in your"
            # got a question): nothing to answer (a design rule).
            log.info("%r asks nothing; no %s", text, tool)
            return "ignore", {}
        if not answering and asks_nothing(text, others):
            # A show's question beside a request that names nothing (bench: "Let's try
            # another one. Could Sarah's plan B really have been this painless?" got
            # "Which show or film do you want?"): talk, whatever the wake (a design rule).
            log.info("%r: only a story's question, nothing asked of Jarvis; no %s",
                     text, tool)
            return "ignore", {}
        return tool, args
    said = ". ".join([text] + others)
    if tool == "email_draft" and not answering and _OPEN_MAIL.search(
            " ".join(t for t in (text, alt) if t).lower()):
        # "Open my email" / "check my mail" (2026-11-24 audit: Claude drafted an email
        # with nothing in it, then Jarvis asked "What should the email say?"): his
        # mailbox, the default mail app (tools._MAIL_WORDS).
        log.info("%r opens his mailbox, not a draft", text)
        named = re.search(r"\b(gmail|outlook)\b", text.lower())
        return "open_app", {"name": named.group(1).capitalize() if named else "email"}
    if tool == "email_draft" and not answering and mail_reply(text):
        # "Reply to my last email saying yes" (bench: a draft "Re: Reply"): replying to or
        # forwarding a mail stays hard tier (rule 6, 2026-11-18 11:21); only new emails
        # are drafted.
        from .agent import HARD_MSG
        log.info("%r replies to / forwards a mail; refused", text)
        return "answer", {"text": HARD_MSG}
    if not answering and not multi:
        question = vague_writing(text, tool, args)
        if question:
            log.info("%r asks for writing with nothing to write: %r", text, question)
            return "ask", {"question": question}
    if answering:
        # An answer that names nothing must never play the tab on screen (18:16).
        if tool == "video" and not content_words(str(args.get("query", ""))) or \
                not answer_fits(text, alt, tool, args, context):
            log.info("%r doesn't answer the question; ignoring", text)
            return "ignore", {}
        return tool, args
    if tool == "open_app" and re.fullmatch(r"(?i)one ?drive|i ?cloud", str(
            args.get("name", "")).strip()) and _CLAUDE_HEARD.search(heard_all.lower()) \
            and not re.search(r"\b(?:one ?drive|drive|icloud|storage|files?)\b",
                              heard_all.lower()):
        # "Open Claude" heard as "OpenCloud." opened OneDrive (2026-11-18 12:19).
        log.info("open_app %r: the words say Claude", args.get("name"))
        return "open_app", {"name": "Claude"}
    back = volume_back(text, last)
    if back is not None:
        log.info("%r: the volume back to where it was (%s)", text, last.get("did"))
        return "volume", back
    if corrects_last(text, tool, args, last):
        log.info("%r corrects the last command (%s); %s", text, last.get("tool"), tool)
        return tool, args
    if continues_last(text, tool, args, last):
        log.info("%r continues the last command (%s); %s", text, last.get("tool"), tool)
        # A continuation keeps what the last command named and these words don't override
        # (audit 2026-12-04: "the third song again" after a stopped try had lost its list).
        was = last.get("args") or {}
        if tool == "pick_song" and last.get("tool") == "pick_song" and was.get("list") \
                and not args.get("list") and _SAME_LIST.search(_clean(text)):
            args = dict(args, list=was["list"])
            log.info("pick_song keeps the last list: %r", was["list"])
        return tool, args
    # Last: the words must ask for the action ...
    if tool == "web_search" and _OPEN_A_PAGE.search(said.lower()):
        # "Open the Wikipedia page on Dragon Ball Z" (dropped twice, 18 Nov, and in the
        # 2026-11-24 audit): opening a page about something is a search request.
        pass
    elif sure is True and trusted_request(text, tool, args, second, others):
        # A sure wake and a plain request: Claude's choice stands without the word list
        # (rebuild 2026-11-27, part B; 26 Nov "Scroll" x10, "Close spotify" dropped).
        if not has_evidence(tool, said, context, args):
            log.info("%r: no listed word asks for %s, but the wake was sure and it's a "
                     "plain request; trusting it", text, tool)
    elif not has_evidence(tool, said, context, args):
        title = str(args.get("title") or "").strip() if tool == "netflix_open" else ""
        if title and has_evidence("open_place", said, context, {"query": title}):
            # "Open Modern Family season 2 episode 5" (2026-11-24 audit): Claude guessed
            # Netflix, which his words never name, and the request was dropped. A title
            # to open or play with no site named is looked for on his drives first (the
            # app tries his videos after that when he said play / watch).
            log.info("%r names no Netflix; %r on the drives", text, title)
            return "open_place", {"query": title, "kind": "any"}
        log.info("no words in %r ask for %s; ignoring", text, tool)
        return "ignore", {}
    if tool == "app_control" and args.get("action") in ("forward", "back") and not re.search(
            r"\b(forward|ahead|back|backward|backwards|behind|rewind|skip|aage|peeche|piche|jump|"
            r"seek|fast|reverse|earlier|later|go)\b", said.lower()):
        # A seek needs a direction; "seconds" alone was garbled talk (2026-11-18 probe:
        # "Uh yeah, the both six seconds" skipped 6 s).
        log.info("%r names no direction for %s; ignoring", text, args.get("action"))
        return "ignore", {}
    # ... and be a request to Jarvis, not talk (2026-11-18).
    playback = starts_playback(tool, args)
    if playback or tool in _OPENS or tool in ("screen_task", "browser", "window_ctl",
                                               "keys") or (
            tool == "open_place" and args.get("kind") == "folder"):
        if not (asks_jarvis(text, playback) or (not talks_to_others(text) and any(
                asks_jarvis(h, playback) for h in others))):
            log.info("%r isn't a request to me (%s); ignoring", text, tool)
            return "ignore", {}
    elif not (tool == "media" and args.get("action") in ("pause", "stop")) and \
            talks_to_others(text):
        log.info("%r is talk to someone else (%s); ignoring", text, tool)
        return "ignore", {}
    return tool, args


def _near_word(q: str, h: str) -> bool:
    """The same word, or a close spelling of it (as grounded() counts it)."""
    import difflib
    if q == h:
        return True
    if len(q) > 3 and len(h) > 3 and (q in h or h in q):
        return True
    need = 0.75 if min(len(q), len(h)) <= 5 else 0.6
    return difflib.SequenceMatcher(None, q, h).ratio() >= need


# Words Claude adds to say what to do; they prove nothing about what he asked for.
_GOAL_FILLER = {"turn", "set", "change", "switch", "select", "click", "choose", "pick",
                "make", "go", "open", "put", "enable", "disable", "use", "find", "show",
                "press", "tap", "into", "with", "current", "currently", "video", "player",
                "button", "menu", "option", "settings", "setting", "window", "app", "page",
                "screen", "user", "user's", "his", "her", "their", "playing", "send",
                "message", "saying", "says", "say", "chat", "type", "exactly"}


# Jarvis's own running costs, any wording: a cost word and what it is for (the APIs,
# Claude, ElevenLabs, Jarvis, "these services"). Not other costs ("how much does Netflix
# cost", "the charger").
_COST_WORDS = re.compile(r"\b(?:cost|costs|costing|charges?|charged|spend|spent|spending|"
                         r"bill|billing|billed|expenses?|kharcha|kharch)\b")
_COST_FOR = re.compile(r"\b(?:apis?|a\.p\.i|claude|eleven ?labs|11 ?labs|elevenlabs|"
                       r"jarvis|these services|the services|paid services|tokens)\b")


# "How much have we spent (till date / since Monday / in all)?" with nothing else named:
# asked of Jarvis, "we" is him and Jarvis, so it's the tracker (2026-11-24 23:00: it went
# to a web search). Spending ON something else ("on Amazon", "for the trip", "at the
# mall") is not.
_WE_SPENT = re.compile(r"\bhow much(?: money)?(?: (?:have|did|has|had|do))? (?:we|i|you|"
                       r"jarvis)(?: (?:have|had))?(?: been)? (?:spent|spend|spending|"
                       r"used up|burned|burnt|blown)\b(?P<rest>.*)$")
_SPENT_ON = re.compile(r"\b(?:on|for|at|in|from|buying|to buy)\s+(?!(?:the |my |our )?"
                       r"(?:apis?|claude|eleven ?labs|11 ?labs|elevenlabs|jarvis|you|it|"
                       r"this|that|these|services|tokens|total|all|all time|last|past|"
                       r"previous|today|this (?:week|month|year)|dollars|rupees)\b)\w")


def asks_spend(text: str) -> bool:
    """Does he ask what Jarvis's paid APIs have cost? (a question or "track / show /
    tell me", never a statement like "the API costs are high, right")."""
    low = (text or "").lower()
    m = _WE_SPENT.search(low)
    if m and not _SPENT_ON.search(m.group("rest")):
        return True
    if not (_COST_WORDS.search(low) and _COST_FOR.search(low)):
        return False
    return bool(re.search(r"\b(?:how much|what|track|show|tell|check|give|list|kitna|"
                          r"kitni|kitne)\b", low))


_TURN_OFF = re.compile(r"\b(?:turn|switch|shut)\s+(?:it\s+|the\s+|my\s+)?(?:wi-?fi\s+|"
                       r"internet\s+|bluetooth\s+)?off\b|\bdisconnect\b|\bdisable\b")
# Screen goals that are really one of an app's own controls (control.ACTIONS).
# Light account actions: the easier tier (a design rule), on screen after his "allowed,
# allowed", never a fixed key straight away (2026-11-18 03:45: "like this video" was
# dropped twice as app_control; Spotify's like key would have skipped the OK).
ACCOUNT_ACTIONS = {"like", "unlike", "dislike", "subscribe", "unsubscribe", "follow",
                   "unfollow", "save", "watch_later", "add_to_playlist"}
_FIXED_WORDS = [("like", r"\blike\b|\bliked songs\b|\bfavou?rites?\b"),
                ("full_screen", r"\bfull ?screen\b"),
                ("shuffle", r"\bshuffle\b"),
                ("repeat", r"\brepeat\b|\bloop\b"),
                ("theatre", r"\btheat(?:re|er) mode\b")]
_SCREEN_APPS = {"spotify": "spotify", "youtube": "youtube", "netflix": "netflix",
                "vlc": "video player", "video player": "video player", "brave": "brave"}


def _fixed_for_screen(goal: str, app: str, message: str = "") -> dict | None:
    """app_control args when the screen goal is one fixed control of that app, else None.
    Never for a message, a menu / track / language choice or leaving full screen."""
    from .control import ACTIONS
    low = goal.lower()
    target = _SCREEN_APPS.get(whichbrowser.key(app.strip().lower()))
    if message or not target or re.search(r"\b(exit|leave|unlike|track|language|menu|"
                                          r"settings?|playlist|quality)\b", low):
        return None
    for action, pat in _FIXED_WORDS:
        if action in ACCOUNT_ACTIONS:
            continue                             # asks first: stays a screen task
        if re.search(pat, low) and action in ACTIONS.get(target, {}):
            return {"app": target, "action": action}
    return None


def _screen_check(text: str, args: dict, heard_all: str, others: list) -> tuple[str, dict]:
    """The owner's tiers for a screen task (2026-11-18 ~01:00). Hard tier (delete, money,
    email, public posts, passwords / security, system): refused with a plain sentence,
    whatever comes after. A chat message must be exactly his words (no translation, no
    additions) or Jarvis asks what to send. A goal that isn't his words becomes his
    words. (The easier tier's "allowed, allowed" is asked by tools / app before acting.)"""
    from .agent import HARD_MSG, hard_request
    goal = " ".join(str(args.get("goal", "")).split())
    message = " ".join(str(args.get("message", "")).split())
    # The message's own words don't make the action hard ("tell Mom I'll pay her back").
    drop = set(re.findall(r"[a-z0-9']+", message.lower()))

    def without(t: str) -> str:
        return " ".join(w for w in re.findall(r"[a-z0-9']+", (t or "").lower())
                        if w not in drop)
    hard = hard_request(" . ".join(without(t) for t in [text, goal] + list(others)),
                        screen=True)
    if hard:
        log.info("screen task %r is hard tier (%s): refused", goal or text, hard)
        return "answer", {"text": HARD_MSG}
    fixed = _fixed_for_screen(goal, str(args.get("app", "")), message)
    if fixed:
        # A job one of the app's own controls does (Spotify's like, full screen,
        # shuffle...): the fast fixed action, not the screen agent (bench 2026-11-18:
        # "add this song to my liked songs" went to the screen).
        log.info("screen goal %r is the fixed %s", goal, fixed)
        return "app_control", fixed
    if message:
        heard = [w for w in re.findall(r"[a-z0-9']+", (heard_all or text).lower())]
        missing = [w for w in re.findall(r"[a-z0-9']+", message.lower())
                   if not any(_near_word(w, h) for h in heard)]
        if missing:
            log.info("message %r isn't all his words (%s); asking", message, missing)
            return "ask", {"question": "What exactly should I send?"}
        args = dict(args, message=message)
    words = [w for w in content_words(goal) if len(w) >= 3 and w not in _GOAL_FILLER]
    heard = [w for w in content_words(heard_all or text) if len(w) > 1]
    near = sum(1 for q in words if any(_near_word(q, h) for h in heard))
    if not goal or (words and near * 2 < len(words)):
        log.info("screen goal %r isn't his words; using them instead", goal)
        args = dict(args, goal=text)
    return "screen_task", args


def _norm(t: str) -> str:
    return " ".join(re.findall(r"[a-z0-9']+", (t or "").lower()))


# "play Netflix", "resume Spotify", "play Netflix, that's on my browser right now": an
# app and nothing else = carry on there. 2026-11-17 19:01: the model answered "I can't
# open Netflix because you didn't name a show", twice (the retry didn't help).
_CARRY_VERB = re.compile(r"\b(play|resume|continue|unpause|start|put on|chalao|chala do|"
                         r"lagao|bajao|chalu)\b")
_CARRY_APPS = {"netflix": "netflix", "spotify": "spotify", "sportify": "spotify",
               "fortify": "spotify", "youtube": "youtube"}
_CARRY_FILLER = GENERIC | {
    "that's", "thats", "that", "which", "what's", "whats", "is", "was", "are", "right",
    "browser", "screen", "tab", "currently", "already", "opened", "back", "where", "i",
    "left", "off", "watching", "listening", "you", "can", "could", "hey", "jarvis", "go",
    "ahead", "with", "again", "chala", "chalu", "unpause", "kar", "karo", "de", "na"}
whichbrowser.track(_CARRY_FILLER)


def carry_on_app(said: str) -> str | None:
    """The one media app a "play <app>" request names, if it names nothing else."""
    low = said.lower()
    words = re.findall(r"[a-z0-9']+", low)
    apps = {_CARRY_APPS[w] for w in words if w in _CARRY_APPS}
    if len(apps) != 1 or not _CARRY_VERB.search(low):
        return None
    rest = [w for w in words if w not in _CARRY_APPS and w not in _CARRY_FILLER]
    return next(iter(apps)) if not rest else None


NTH = {"first": 1, "1st": 1, "second": 2, "2nd": 2, "third": 3, "3rd": 3, "fourth": 4,
       "4th": 4, "fifth": 5, "5th": 5, "sixth": 6, "6th": 6, "seventh": 7, "7th": 7,
       "eighth": 8, "8th": 8, "ninth": 9, "9th": 9, "tenth": 10, "10th": 10,
       # Hindi (2026-11-18 probe: "Dusra video chala do", "Teesra video chala do") and
       # "the top one".
       "pehla": 1, "pehli": 1, "pahla": 1, "pahli": 1, "pehle": 1, "dusra": 2, "doosra": 2,
       "dusri": 2, "doosri": 2, "dusre": 2, "teesra": 3, "tisra": 3, "teesri": 3,
       "tisri": 3, "teesre": 3, "chautha": 4, "chauthi": 4, "chotha": 4, "chothi": 4,
       "paanchva": 5, "panchva": 5, "paanchvi": 5, "panchvi": 5, "paanchwa": 5, "top": 1}
_NUMBERS = {"one": 1, "two": 2, "three": 3, "four": 4, "five": 5, "six": 6, "seven": 7,
            "eight": 8, "nine": 9, "ten": 10}
# "the third video", "the second of these videos", "the 2nd result".
_NTH_THING = re.compile(r"\b(" + "|".join(NTH) + r")\s+(?:(?:one\s+)?of\s+(?:the|these|"
                        r"those)\s+)?(?:youtube\s+|top\s+)?(videos?|tab|results?|thumbnail|"
                        r"one|show|movie|film|link|title|item|option)\b")
# "video number 3", "result number two".
_NUMBERED = re.compile(r"\b(videos?|results?)\s+(?:number|no\.?|#)\s*(\d{1,2}|"
                       + "|".join(_NUMBERS) + r")\b")
# Words that point at a list on the screen ("this list", "from my screen", "the results").
# Not "full screen": "exit full screen and play the second video" names no list.
_ON_PAGE = re.compile(r"\b(?:list|page|results?|here|these|those|listed|shown|visible|"
                      r"thumbnails?|search|side|sidebar|recommended|suggested|suggestions?|"
                      r"up next)\b|\b(?:on|from|in|of|at)\s+(?:the\s+|my\s+|this\s+|"
                      r"your\s+)?screen\b|\bin front\b|\b(?:on|from|in)\s+(?:this|these)\b"
                      r"|\b(?:click|tap)\b")
# "the last video on this list": pick_video counts from the top only, so ask.
_LAST_PICK = re.compile(r"\b(?:last|bottom|bottom-most|aakhri|akhri)\s+(?:video|one|result|"
                        r"thumbnail)\b")
# Words after "videos on / from ..." that point at the page, never a channel name
# ("on this least" = "on this list", "on the side", "from the top").
_POINTING = re.compile(r"^(?:this|these|that|those|here|the (?:side|top|bottom|right|left|"
                       r"list|page|screen|sidebar)|my screen|the screen)\b")
# "On the Think School tab", "open the ThinkSchool tab and...", "the tab with Think School".
_TAB_NAMED = re.compile(r"\b(?:on|in|from|at|to|open|the)\s+(?:the\s+|my\s+|that\s+|this\s+)?"
                        r"([a-z0-9][a-z0-9' ]{1,40}?)\s+tab\b")
_TAB_WITH = re.compile(r"\btab\s+(?:with|of|for|called|named|showing)\s+(?:the\s+)?"
                       r"([a-z0-9][a-z0-9' ]{1,40}?)(?=\s*(?:[,.?!]|$|\band\b|\bplay\b|"
                       r"\bopen\b|\bthen\b))")
_NOT_A_TAB_NAME = set(NTH) | {"a", "an", "the", "new", "same", "other", "another", "next",
                             "previous", "last", "current", "this", "that", "it", "which",
                             "one", "open", "browser", "brave", "my", "that's", "thats"}
whichbrowser.track(_NOT_A_TAB_NAME)
_PLAY_WORDS = re.compile(r"\b(play|watch|open|start|put on|switch to|go to|click|"
                         r"chala\w*|lagao)\b")
# Something named to open on YouTube (design note: "Open ThinkSchool on
# YouTube and play the second video" lost "Think School" and played the second TAB;
# "Open Think School on YouTube" became open_app "YouTube ThinkSchool").
_OPEN_VERB = r"(?:open|show(?: me)?|pull up|bring up|go to|search(?: for| up)?|find|look up)"
_ON_YOUTUBE = re.compile(r"\b" + _OPEN_VERB + r"\s+(.+?)\s+(?:on|in)\s+youtube\b")
_YOUTUBE_X = re.compile(r"\b(?:open|show(?: me)?|pull up|bring up|go to)\s+youtube(?:'s)?\s+"
                        r"(?:for\s+|of\s+)?(.+?)\s*(?:[,.?!]|$|\band\b|\bthen\b)")
# "Open the Think School YouTube channel", "go to MrBeast's channel" (23:50: these were
# a search, or thrown away as not a request).
_CHANNEL_X = re.compile(r"\b(?:open|show(?: me)?|pull up|bring up|go to|take me to)\s+"
                        r"(.+?)(?:'s)?\s+(?:youtube\s+)?channel\b")
_CHANNEL_OF = re.compile(r"\b([a-z0-9][a-z0-9 ]{1,40}?)'s\s+(?:channel|videos|page)\b")
_FROM_WHO = re.compile(r"\b(?:videos?|results?)\s+(?:from|by|of|on)\s+(.+?)(?:'s)?"
                       r"(?:\s+(?:channel|page|youtube))?\s*(?:[,.?!]|$)")
_OPEN_THEN = re.compile(r"\b" + _OPEN_VERB + r"\s+(.+?)\s*(?:,|\band\b|\bthen\b)")
# Words that never name a channel or topic.
_NOT_A_NAME = GENERIC | CONTROL_WORDS | (set(NTH) - {"top"}) | {
    # screens (2026-11-18: "open YouTube on the projector" searched for "projector")
    "screens", "monitor", "monitors", "projector", "display", "displays", "tv", "big",
    "main", "primary", "hz", "hertz",
    # people pointed at, not named ("open his channel", "the creator's channel")
    "his", "her", "their", "its", "him", "them", "they", "he", "she", "creator",
    "creators", "uploader", "youtuber", "guy", "person",
    "list", "lists", "page", "pages", "screen", "result", "results", "here", "these",
    "those", "search", "searches", "tab", "tabs", "channel", "channels", "we", "have", "has",
    "got", "our", "your", "you", "i", "me", "us", "new", "open", "opened", "play", "watch",
    "click", "show", "find", "look", "put", "go", "is", "are", "was", "with", "can", "could",
    "would", "will", "then", "also", "already", "currently", "right", "which", "what",
    "where", "thumbnail", "thumbnails", "home", "homepage", "trending", "feed"}
whichbrowser.track(_NOT_A_NAME)
_MEDIA_NOUNS = {"video", "videos", "song", "songs", "music", "clip", "clips", "trailer",
                "episode", "movie", "film", "track", "album", "playlist", "podcast"}


# A search asked for ("change the search to X", "search X instead", "look up X") vs a
# video to play.
# Only a search asked for in command form (review 2026-11-18: "resume the video I
# searched", "open the Sidemen video from the search results" became searches).
_ASKS_SEARCH = re.compile(
    r"(?:^|[,.;!?]\s*|\b(?:and|then|now|please|just|jarvis|you|instead|okay|ok|so|bro|bhai|"
    r"yaar|actually|no)\s+)(?:search(?:\s+(?:for|up))?|look\s+(?:it\s+|that\s+|them\s+)?up|"
    r"look\s+for)\s+(?!results?\b|history\b)"
    r"|\b(?:change|make|switch|update|set)\s+(?:the|my|this|that)\s+search\s+(?:to|for|into)\b"
    r"|\blook\s+[a-z0-9' ]{1,40}?\s+up\b")
_ASKS_PLAY = re.compile(r"\b(play|watch|start|put on|resume|continue|open|show|go back|go to|"
                        r"bring up|pull up|chala\w*|lagao)\b")
# What to search for: "change the search to X (on this tab)", "search for X", "look up X".
_SEARCH_FOR = re.compile(r"\b(?:search(?:\s+(?:to|for|up|into))?|look\s+up|look\s+for)\s+"
                         r"(.+?)(?:\s+(?:on|in)\s+(?:this|the|that|my)\s+(?:tab|page|"
                         r"window|youtube)|\s+on\s+youtube)?\s*[.!?]*$", re.I)
# Common words that are often part of a name ("things school" is Whisper's "Think
# School", "One Piece", "Stranger Things"): kept inside a name. At the ends: "some",
# "stuff", "just" always go ("some mrbeast", "mrbeast stuff", review 2026-11-18);
# "one", "thing(s)" stay at the start of a 2+ word name and at the end.
_IN_NAMES = {"thing", "things", "stuff", "one", "some", "just"}
_LOOSE_ENDS = {"some", "stuff", "just"}


def _name_in(text: str) -> str:
    """The name in "open <the Think School channel> on YouTube": filler words trimmed
    from the ends only. Words inside are kept (2026-11-17 23:20: "Open things school on
    YouTube" lost "things", inside the name, and YouTube was searched for "school")."""
    words = re.findall(r"[a-z0-9']+", text)
    if all(w in _NOT_A_NAME for w in words):
        return ""

    def trim_start(w: str, n: int) -> bool:
        if w in _LOOSE_ENDS:
            return True
        return w in _NOT_A_NAME and (w not in _IN_NAMES or n < 2)

    def trim_end(w: str) -> bool:
        return w in _LOOSE_ENDS or (w in _NOT_A_NAME and w not in _IN_NAMES)
    changed = True
    while changed and words:
        changed = False
        while words and trim_start(words[0], len(words)):
            words.pop(0)
            changed = True
        while words and trim_end(words[-1]):
            words.pop()
            changed = True
    if words and all(w in _NOT_A_NAME for w in words):
        return ""
    return " ".join(words)


# "On the projector", "on my second monitor", "on screen 1": where, never what
# (2026-11-18 probe: YouTube was searched for "projector", "monitor", "1", "big").
_SCREEN_PHRASE = re.compile(
    r"\s*\b(?:on|to|in|onto)\s+(?:the\s+|my\s+|this\s+|that\s+|your\s+)?"
    r"(?:(?!on\b|in\b|to\b|youtube\b)[a-z0-9]+\s+){0,2}?(?:screen|monitor|projector|display|tv)"
    r"(?:\s+(?:number\s+)?(?:\d|one|two|three|to|too)\b)?\b")
# A channel on another app ("the general channel on Discord", "the WhatsApp channel").
_OTHER_APPS = re.compile(r"\b(discord|whatsapp|telegram|slack|twitch|teams|instagram|insta|"
                         r"signal|reddit|spotify|netflix|linkedin|twitter|facebook|snapchat)\b")


def drop_screens(low: str) -> str:
    return re.sub(r"\s+", " ", _SCREEN_PHRASE.sub(" ", low)).strip()


def youtube_target(said: str) -> str:
    """What "open X on YouTube" names ("think school"), or "". Not when X is a video or
    song ("open the Sidemen video on YouTube" stays a video request), not a screen
    ("open YouTube on the projector"), not a pronoun ("open his channel") and not a
    channel on another app ("the general channel on Discord")."""
    low = drop_screens(said.lower())
    for rx in (_ON_YOUTUBE, _YOUTUBE_X, _CHANNEL_X):
        if rx is _CHANNEL_X and _OTHER_APPS.search(low):
            continue
        m = rx.search(low)
        if m and not set(re.findall(r"[a-z]+", m.group(1))) & _MEDIA_NOUNS:
            name = _name_in(m.group(1))
            if name:
                return name
    return ""


def named_page(said: str) -> str:
    """For a pick by place: the channel or topic to open first ("open Think School on
    YouTube and play the second video", "the second video from Think School"), or ""."""
    low = drop_screens(said.lower())
    for rx in (_ON_YOUTUBE, _YOUTUBE_X, _CHANNEL_OF, _FROM_WHO, _OPEN_THEN):
        for m in rx.finditer(low):
            if _POINTING.match(m.group(1).strip()):
                continue
            name = _name_in(m.group(1))
            if name:
                return name
    return ""


def tab_name(said: str) -> str:
    """The tab the owner names ("on the Think School tab" -> "think school"), or ""."""
    for m in list(_TAB_NAMED.finditer(said)) + list(_TAB_WITH.finditer(said)):
        words = m.group(1).split()
        while words and words[0] in _NOT_A_TAB_NAME:
            words = words[1:]
        if words and not all(w in _NOT_A_TAB_NAME for w in words):
            return " ".join(words)
    return ""


_NTH_SONG = re.compile(r"\b(" + "|".join(NTH) + r")\s+(?:songs?|tracks?|gaana|gana)\b")
_SONG_NUMBERED = re.compile(r"\b(?:songs?|tracks?)\s+(?:number|no\.?|#)\s*(\d{1,2}|"
                            + "|".join(_NUMBERS) + r")\b")


# "top songs" / "top 10 songs" / "most popular songs" / "best songs": an artist's best-known
# songs, not "the top song" (row 1). 2026-11-18 17:30: "Play Diljit's top songs" became
# pick_song 1. The plural or a number is what tells them apart.
_TOP_SONGS = re.compile(r"\b(?:top|best|most popular|popular|biggest)\s+(?:\d{1,2}\s+|(?:"
                        + "|".join(_NUMBERS) + r")\s+)?(?:songs|tracks|hits)\b|"
                        r"\btop\s+\d{1,2}\b")


def nth_song(said: str) -> dict | None:
    """A song picked by its place in Spotify ("play the third song on the list", "track
    number 2", "teesra gaana chala do"): {"n"} for pick_song (design note:
    Claude chose spotify_resume, which played whatever was there). Not when the words
    are about YouTube or a video."""
    low = said.lower()
    if not _PLAY_WORDS.search(low) or re.search(r"\b(youtube|videos?)\b", low):
        return None
    if _TOP_SONGS.search(low):
        return None          # "Diljit's top songs" (many, one artist's page), not row 1
    m = _NTH_SONG.search(low)
    if m:
        n = NTH[m.group(1)]
    else:
        m = _SONG_NUMBERED.search(low)
        if not m:
            return None
        n = int(m.group(1)) if m.group(1).isdigit() else _NUMBERS[m.group(1)]
    if not 1 <= n <= 50:
        return None
    # The list he names (11:08: "the third song on my liked songs" played Home's third
    # tile): his Liked Songs, or a playlist of his ("from my Hindi playlist").
    if re.search(r"\bliked\b|\bliked songs\b|\bmy likes\b|\bfavou?rites?\b", low):
        return {"n": n, "list": "Liked Songs"}
    pl = re.search(r"\b(?:from|on|in|of)\s+(?:my|the)\s+([a-z0-9][\w' +&-]{0,40}?)\s+"
                   r"playlist\b", low)
    if pl and pl.group(1) not in ("spotify", "liked"):
        return {"n": n, "list": pl.group(1).strip()}
    # The same request said another way (audit 2026-12-04 17:33: a repeat of "Play the
    # third song from my Hindi playlist" came out as pick_song {n: 3}, the list lost):
    # no "my / the", no "playlist" word, "list" only. Only a list he has by name counts,
    # so "from the top" or "on the list" never become one.
    from .playlists import resolve
    for m2 in re.finditer(r"\b(?:from|on|in|of|inside)\s+(?:(?:my|the)\s+)?"
                          r"([a-z0-9][\w' +&-]{0,40}?)(?:\s+(?:playlist|play ?list|list|"
                          r"songs?))?\s*[.!?]*(?=\s*$|\s+(?:and|then|please|on|in)\b)", low):
        name = m2.group(1).strip()
        if name in ("spotify", "liked", "the", "my", "top", "list", "screen"):
            continue
        got = resolve(name)
        if got and got[0] != "Liked Songs":
            return {"n": n, "list": name}
    return {"n": n}


def nth_pick(said: str) -> dict | None:
    """A video picked by its place: {"n", "tab", "screen"} for the pick_video action.
    Design note: "Play the third video on this list" (a YouTube search page
    on screen) means look at the page and click the third one, "which obviously means
    you have to turn on the eyes". Before, every "Nth video" counted the open YouTube
    tabs, so "the second video from my screen" and "on the Think School tab, play the
    second video" both played the second TAB (Sidemen). Now:
      tab: the tab he named ("think school"): the Nth video on that tab's page
      screen: his words point at a list on the screen ("this list", "from my screen",
        "the results"): the Nth video on the page in front
      query: something he names to open first (22:11, "open Think School on YouTube and
        play the second video"): its channel or search page, then the Nth video there
      neither: decided when it runs (tools._pick_video): a list page in front -> that
        list; otherwise the Nth open YouTube tab ("exit full screen and play the second
        video on my YouTube", 21:13)."""
    low = said.lower()
    if not _PLAY_WORDS.search(low):
        return None
    hits = [(NTH[m.group(1)], m.group(2)) for m in _NTH_THING.finditer(low)]
    hits += [(int(m.group(2)) if m.group(2).isdigit() else _NUMBERS[m.group(2)], m.group(1))
             for m in _NUMBERED.finditer(low)]
    if not hits:
        return None
    n, noun = next((h for h in hits if h[1] != "tab"), hits[0])
    if not 1 <= n <= 20:
        return None
    if re.search(r"\b(?:videos?|youtube)\s+tabs?\b", low):
        # "Open the second video tab" (2026-11-18 sweep: a tab named "video").
        return {"n": n, "tabs": True}
    tab = tab_name(low)
    # "Click the third one", "the top one": a list on the screen (2026-11-18 probe).
    screen = bool(_ON_PAGE.search(low)) or noun.startswith(("result", "thumbnail")) or \
        bool(re.search(r"\btop\s+(?:videos?|one|results?)\b", low))
    if noun == "tab":
        return {"n": n, "tabs": True}                     # "the third YouTube tab"
    if not noun.startswith("video") and not noun.startswith("result") and \
            noun != "thumbnail" and not (screen or tab):
        return None                    # "the second one" alone could answer anything
    pick: dict = {"n": n}
    query = "" if tab else named_page(low)
    if tab:
        pick["tab"] = tab
    elif query:
        pick["query"] = query
    elif screen:
        pick["screen"] = True
    return pick


def _picks_video(tool: str, args: dict, pick: dict, said: str = "") -> bool:
    """Is the model's choice about what to play (so a place in a list overrides it)?
    Seen: youtube_play <the second tab's title>, media play, app_control next / other
    "third video in the list" (21:56; it then searched for "third list")."""
    if tool in ("youtube_play", "video", "youtube_search", "youtube_open", "ask", "answer",
                "screen_task"):
        return True                  # (screen_task: bench 2026-11-18, a pick by place)
    if tool == "open_app":           # "open YouTube and play the third video"
        return whichbrowser.key(str(args.get("name", "")).lower()) in ("youtube", "brave", "browser")
    if tool == "media":
        return args.get("action") in ("play", "play_pause", "next", None)
    if tool == "app_control":
        action = args.get("action")
        if action == "other":
            # Words, not a shortcut ("third video in the list"); "ctrl+t" stays a key.
            keys = str(args.get("keys", "")).lower()
            return bool(re.search(r"\b(videos?|results?|list|" + "|".join(NTH) + r")\b",
                                  keys))
        # "Open the first YouTube tab for me" (2026-11-18 15:05: it pressed next tab):
        # the Nth open YouTube tab. A plain "first tab" stays Brave's own.
        return action in ("next", "previous", "play", "play_pause") or \
            ((action in ("next_tab", "previous_tab", "last_tab") or
              str(action or "").startswith("tab_")) and bool(
                pick.get("tab") or (pick.get("tabs") and
                                    re.search(r"(?i)\b(?:youtube|videos?)\b", said or ""))))
    return False


def paused_youtube(context: str | None) -> bool:
    """Does "Right now" list a paused YouTube video (a media session, not just a tab)?"""
    m = re.search(r"Paused: (.*?)(?:\. In front:|\. YouTube videos|\. No YouTube|$)",
                  context or "")
    return bool(m and "YouTube in " in m.group(1))


def front_app(context: str | None) -> str | None:
    """The media app in "In front: ..." (netflix, youtube, spotify, video player)."""
    m = re.search(r"In front: ([^.]*)", context or "")
    if not m:
        return None
    f = m.group(1).lower()
    if "netflix" in f:
        return "netflix"
    if "(youtube)" in f:
        return "youtube"
    if f.startswith("spotify"):
        return "spotify"
    if "(video player)" in f:
        return "video player"
    return None


_NETFLIX_ON = re.compile(r"(?:Playing|Paused): [^.]*\bNetflix\b|In front: [^.]*Netflix")
_NEXT_EP = re.compile(r"\b(?:next|agla|agli|aage ka|following)\s+(?:episode|ep|part)\b")
# "Open this PC", "show my computer": File Explorer (2026-11-18 probe: refused).
_THIS_PC = re.compile(r"\b(?:open|show|go to|take me to|launch|bring up|pull up|kholo)\b.*"
                      r"\b(?:this pc|my pc|my computer|this computer|file explorer)\b")
# Words that never make a video title: control words, numbers and speeds ("2x", "1.5x",
# "hd", "1080p"), screens, Hindi filler (2026-11-18: "Play it at 2x speed" -> YouTube
# search "at 2x"; "Teesra video chala do" -> "teesra chala"; live 23:58 "...play it at a
# lower volume" -> "shift monitor at 8 lower").
_HI_FILLER = {"chala", "chalao", "chalado", "do", "karo", "kar", "pe", "par", "ko", "ka", "ki",
              "ke", "wala", "wali", "wale", "woh", "yeh", "ye", "isko", "usko", "thoda", "thodi",
              "vala", "vali", "vale", "vo", "wo", "voh",
              "zara", "abhi", "phir", "se", "mein", "me", "laga", "lagao", "bajao", "de", "dena",
              "agla", "agli", "agle", "pichla", "pichli", "aage", "peeche", "piche", "koi"}
_NOT_TITLE = GENERIC | CONTROL_WORDS | set(NTH) | _HI_FILLER | _STATEMENT | _SOFT | _MODAL | {
    "at", "with", "into", "onto", "x", "hd", "uhd", "sd", "quality", "resolution", "speed",
    "volume", "lower", "higher", "louder", "quieter", "softer", "and", "then", "also",
    "screen", "monitor", "projector", "display", "tv", "again", "back", "too", "very",
    "bit", "little", "lot", "please", "times", "time", "normal", "double", "half"}
whichbrowser.track(_NOT_TITLE)
_PLAY_IN_CLAUSE = re.compile(r"\b(?:play|put on|watch|chala\w*|lagao|laga do|bajao)\b")


def _title_words(said: str) -> list[str]:
    """Words that could name something to play, from the part of the request that says
    play / put on / chala do (not the other parts: "close full screen and play the next
    one" names nothing)."""
    out = []
    for words in _clauses(_clean(said)):
        if not _PLAY_IN_CLAUSE.search(" ".join(words)):
            continue
        for w in words:
            if w in _NOT_TITLE or re.fullmatch(r"\d+(?:\.\d+)?(?:x|p|k|s|hz|fps)?|\d+k", w):
                continue
            out.append(w)
    return out


# What Claude may have picked for a song from one of his lists.
_NOT_MY_LIST = {"spotify_play", "spotify_resume", "media", "pick_song", "youtube_play",
                "video", "ask", "answer", "open_app", "app_control", "screen_task",
                "web_search", "youtube_search", "ignore"}


def _for_my_list(said: str, tool: str, args: dict, multi: bool) -> bool:
    if tool not in _NOT_MY_LIST:
        return False
    if multi:                    # one of several actions: only a Spotify one becomes it
        return tool in ("spotify_play", "spotify_resume", "pick_song") or (
            tool == "media" and str(args.get("app", "")).lower() == "spotify")
    return tool != "ignore" or asks_jarvis(said, playback=True)


# ---- classes of mistakes from the Claude bench (2026-12) ----------------------------
# Each is a kind of mistake, not one phrase (a design rule); tests/test_bench_misses.py.
# Words after a misheard "play" that keep open_place: a folder, file, drive or an
# episode file on the drives ("Plain Modern Family season 2 episode 5").
_PLACE_WORDS = re.compile(r"\b(?:folders?|files?|drives?|downloads?|documents?|desktop|"
                          r"pictures|photos|directory|disk|computer|pc|seasons?|episodes?|"
                          r"ep|s\d+\s?e\d+|mkv|mp4|avi)\b")
_VIDEO_NOUN = re.compile(r"\b(?:videos?|vids?|clips?|vlogs?|trailers?)\b")
# The browser tool's ops (tools.SPECS); a tab job it has no op for is app_control brave.
_BROWSER_TAB_ACTIONS = {"next": "next_tab", "next_tab": "next_tab", "previous": "previous_tab",
                        "prev_tab": "previous_tab", "previous_tab": "previous_tab",
                        "last_tab": "last_tab", "reopen": "reopen_closed_tab",
                        "reopen_tab": "reopen_closed_tab", "reopen_closed": "reopen_closed_tab",
                        "reopen_closed_tab": "reopen_closed_tab",
                        "undo_close": "reopen_closed_tab", "zoom_in": "zoom_in",
                        "zoom_out": "zoom_out"}
# Hindi seeking: "aage badhao" / "thoda aage" = forward, "peeche karo" = back, not the
# next / previous video (bench: "Aage badhao." -> app_control next).
_HI_SEEK_DIR = re.compile(r"\b(aage|peeche|piche|pichhe)\b")
_NEXT_THING = re.compile(r"\b(?:next|previous|prev|agla|agli|agle|pichla|pichli|gaana|gaane|"
                         r"songs?|videos?|episodes?|tracks?|tabs?)\b")
# Key names that may appear in a shortcut written out ("ctrl shift t"); any other two
# words in app_control's keys are a description, not a shortcut.
_KEY_WORDS = {"ctrl", "control", "shift", "alt", "win", "cmd", "space", "spacebar", "enter",
              "return", "tab", "escape", "esc", "page", "pageup", "pagedown", "up", "down",
              "left", "right", "home", "end", "arrow", "plus", "key", "and", "then", "times",
              "twice", "comma", "period", "slash", "minus", "equals"}
_PLAY_PAUSE_KEYS = {"k", "space", "spacebar", "play_pause", "playpause"}
# Opening an AI chat, nothing to ask it ("pull up ChatGPT", "go to Claude").
_AI_APP = {"chatgpt": "ChatGPT", "gpt": "ChatGPT", "claude": "Claude",
           "perplexity": "Perplexity", "gemini": "Gemini"}
_AI_WORDS = set(_AI_APP) | {"chat", "openai", "ai"}
_OPEN_ONLY = {"open", "pull", "bring", "up", "go", "to", "launch", "start", "show", "me",
              "take", "visit", "the", "my", "please", "can", "could", "you", "jarvis", "hey",
              "kholo", "khol", "jao", "pe", "par", "on", "a", "new", "tab", "just", "app",
              "website", "site", "page"}
# A setting in an app said with "laga do" / "put on" (bench: "Netflix pe Hindi audio laga
# do" -> a video search for "hindi"): the setting words, and what such a query holds.
_SETTING_WORDS = re.compile(r"\b(?:audio|dub|dubbed|dubbing|language|subtitles?|captions?|"
                            r"quality|resolution)\b")
_SETTING_VALUES = {"hindi", "english", "tamil", "telugu", "malayalam", "kannada", "bengali",
                   "marathi", "punjabi", "urdu", "spanish", "french", "german", "japanese",
                   "korean", "italian", "audio", "dub", "dubbed", "dubbing", "language",
                   "subtitle", "subtitles", "caption", "captions", "quality", "resolution",
                   "hd", "1080p", "720p", "480p", "4k", "track"}
_SETTING_APPS = ("netflix", "youtube", "spotify", "vlc", "prime", "hotstar")
_NEXT_ONLY = re.compile(r"\b(?:next|agla|agli|agle)\b")
_EPISODE_ISH = re.compile(r"\b(?:episodes?|ep|part|show|series|seasons?|movie|film|file|"
                          r"videos?)\b")
# Jarvis's own "Which one: A, or B, or C?" and an answer that picks by place only.
_WHICH_OPTIONS = re.compile(r"^\s*which (?:one|of (?:these|them|those))\s*[:,]?\s*(?P<o>.+?)"
                            r"\s*\??\s*$", re.I | re.S)
_PLACE_ANSWER_FILLER = {"the", "one", "that", "this", "a", "video", "song", "please", "play",
                        "it", "number", "yes", "yeah", "no", "haan", "wala", "vala", "waala",
                        "wali", "option", "jarvis", "ok", "okay", "put", "on"}
_LAST_WORDS = {"last", "aakhri", "akhri"}


def nth_option(said: str, question: str) -> str:
    """The option an answer picks by its place ("the second one") from Jarvis's own
    "Which one: A, or B, or C?", or "" (the answer names more, or no such list)."""
    m = _WHICH_OPTIONS.match(question or "")
    if not m:
        return ""
    opts = [o.strip(" ,;?") for o in re.split(r",?\s+or\s+", m.group("o")) if o.strip(" ,;?")]
    if len(opts) < 2:
        return ""
    words = re.findall(r"[a-z0-9']+", (said or "").lower())
    if not words or any(w not in NTH and w not in _LAST_WORDS and w not in
                        _PLACE_ANSWER_FILLER for w in words):
        return ""
    n = next((NTH[w] for w in words if w in NTH), None)
    if n is None and any(w in _LAST_WORDS for w in words):
        n = len(opts)
    if n is None or not 1 <= n <= len(opts):
        return ""
    return opts[n - 1]


def _app_can(app: str, action: str) -> bool:
    """Does app_control have this action for this app (control.ACTIONS)?"""
    try:
        from .control import ACTIONS
    except Exception:
        return False
    return action in ACTION_NAMES and action in ACTIONS.get(app, {})


def _made_up_keys(keys: str) -> bool:
    """app_control "other" keys that describe a job instead of naming a shortcut
    ("show the episodes list"): two or more words that aren't key names."""
    words = [w for w in re.findall(r"[a-z]+", (keys or "").lower())
             if len(w) >= 2 and w not in _KEY_WORDS and not re.fullmatch(r"f\d{1,2}", w)]
    return len(words) >= 2


def _class_fixes(text: str, said: str, tool: str, args: dict, question: str,
                 answering: bool, multi: bool, monitor: dict) -> tuple[str, dict] | None:
    """Classes of mistakes the Claude bench showed (2026-12), or None. text / said: the
    hearing the text rules read (said = lower case); question: Jarvis's own question
    when answering."""
    if answering:
        # "The second one." to "Which one: A, or B, or C?": the second option, never
        # another (bench: it played the third).
        if tool in ("youtube_play", "video", "spotify_play", "ask", "pick_video"):
            choice = nth_option(said, question)
            if choice:
                log.info("%s %r: option by place, %r", tool, args, choice)
                return (tool if tool in ("youtube_play", "video", "spotify_play")
                        else "video"), dict({"query": choice}, **monitor)
        return None
    if tool == "browser":
        op = str(args.get("op") or "").strip().lower()
        target = youtube_target(said)
        if target and op in ("switch", "new_tab", "navigate") and \
                not re.search(r"\btabs?\b", said):
            # "Open Think School on YouTube": the channel, not a tab whose title fits
            # (bench: browser switch to the "Think School video" tab).
            log.info("browser %s for %r on YouTube: youtube_open", op, target)
            return "youtube_open", dict({"query": target}, **monitor)
        from .tools import SPEC_BY_NAME
        ops = SPEC_BY_NAME["browser"]["parameters"]["op"]["enum"]
        if op not in ops:
            # An op the tool doesn't have (bench: op "next_tab") must never reach the
            # action: Brave's own control when it has one, else the screen agent (tiers
            # and "allowed, allowed" as for any screen task).
            action = _BROWSER_TAB_ACTIONS.get(op, op)
            if re.fullmatch(r"tab_[1-8]", action) or action in _BROWSER_TAB_ACTIONS.values():
                if _app_can("brave", action):
                    log.info("browser op %r isn't one; app_control brave %s", op, action)
                    return "app_control", {"app": "brave", "action": action}
            log.info("browser op %r isn't one; on screen", op)
            return "screen_task", {"goal": text, "app": "brave"}
    if tool == "open_place":
        rest = _misheard_play_rest(text)
        if rest and not _PLACE_WORDS.search(rest) and not _on_drives(rest):
            # "Place Kesariya" / "Place admin video" = "play ...", not a place (bench:
            # open_place). No folder, file or drive word, nothing of that name on the
            # drives: a video when the words say video, else a song.
            words = [w for w in name_words(rest, "'") if w not in GENERIC]
            if words:
                if _VIDEO_NOUN.search(rest):
                    log.info("open_place for a misheard 'play %s': a video", rest)
                    return "video", {"query": " ".join(words),
                                     "vague": bool(_vague_video("play " + rest))}
                log.info("open_place for a misheard 'play %s': a song", rest)
                return "spotify_play", dict({"query": " ".join(words)}, **monitor)
    if tool in ("spotify_play", "youtube_play", "video", "open_place"):
        import difflib
        words = content_words(str(args.get("query") or ""))
        apps = {app for w in words for name, app in (("spotify", "spotify"),
                                                     ("netflix", "netflix"),
                                                     ("youtube", "youtube"))
                if len(w) >= 5 and w not in COMMON and
                difflib.SequenceMatcher(None, w, name).ratio() >= 0.7}
        if words and len(apps) == 1 and all(
                any(difflib.SequenceMatcher(None, w, n).ratio() >= 0.7
                    for n in ("spotify", "netflix", "youtube")) for w in words):
            # "Please fortify." = "play Spotify" (bench: spotify_play "Fortify"): the
            # query is only an app's name misheard; carry on there.
            app = next(iter(apps))
            log.info("%s %r: the query is the app %s misheard; carrying on", tool, args, app)
            return ("spotify_resume", {}) if app == "spotify" else \
                ("media", {"action": "play", "app": app})
    if tool == "media" and not multi and args.get("action") in ("play", "play_pause"):
        m = re.search(r"\b(repeat|loop|shuffle)\b", said)
        app = str(args.get("app") or "spotify").lower()
        action = ("shuffle" if m.group(1) == "shuffle" else "repeat") if m else ""
        if action and _app_can(app, action):
            # "Repeat this song" (bench: media play): the control the words name.
            log.info("media %r: the words name %s", args, action)
            return "app_control", {"app": app, "action": action}
    if tool == "app_control":
        action = str(args.get("action") or "")
        app = str(args.get("app") or "")
        m = _HI_SEEK_DIR.search(said)
        if action in ("next", "previous") and m and not _NEXT_THING.search(said):
            seek = "forward" if m.group(1) == "aage" else "back"
            log.info("app_control %s for %r: a seek %s", action, text, seek)
            return "app_control", {"app": app, "action": seek}
        if action == "other":
            keys = str(args.get("keys") or "").strip().lower()
            if keys in _PLAY_PAUSE_KEYS and app in ("youtube", "netflix", "spotify",
                                                    "video player"):
                # Play / pause is media's (bench: "pause the video ..." -> key k, which
                # toggles and would play a paused video).
                if re.search(r"\b(pause|stop|ruko|rok|roko)\b", said):
                    return "media", {"action": "pause", "app": app}
                if re.search(r"\b(play|resume|unpause|chala\w*)\b", said):
                    return "media", {"action": "play", "app": app}
            if _made_up_keys(keys):
                # A job written as "keys" (bench: "show the episodes list"): no shortcut
                # does it, so the screen agent (its tiers and checks apply).
                log.info("app_control keys %r aren't a shortcut; on screen", keys)
                return "screen_task", {"goal": text, "app": app}
    if tool == "ai_ask":
        prompt = str(args.get("prompt") or "")
        left = [w for w in re.findall(r"[a-z0-9']+", prompt.lower())
                if w not in _OPEN_ONLY and w not in _AI_WORDS]
        name = str(args.get("app") or "").strip() or next(
            (_AI_APP[w] for w in re.findall(r"[a-z0-9']+", said) if w in _AI_APP), "")
        if not left and name:
            # "Pull up ChatGPT" (bench: ai_ask with those words as the prompt): open it.
            log.info("ai_ask %r asks nothing; open_app %s", prompt, name)
            return "open_app", dict({"name": name}, **monitor)
    if tool in ("video", "youtube_play") and _SETTING_WORDS.search(said):
        words = content_words(str(args.get("query") or ""))
        if words and all(w in _SETTING_VALUES for w in words):
            app = next((a for a in _SETTING_APPS if re.search(rf"\b{a}\b", said)), "")
            log.info("%s %r: a setting to change, on screen", tool, args)
            return "screen_task", {"goal": text, "app": app}
    if tool == "next_episode" and _NEXT_ONLY.search(said) and not _EPISODE_ISH.search(said):
        # "Next one" (bench: next_episode, the drives' next file): what's playing, next.
        log.info("next_episode for %r: media next", text)
        return "media", {"action": "next"}
    return None


def _sanity(text: str, tool: str, args: dict, context: str | None = None,
            heard_all: str | None = None, answering: bool = False,
            multi: bool = False) -> tuple[str, dict]:
    """Hard fixes for mistakes the small model makes even when told not to. text: the
    hearing the text rules read; heard_all: every hearing (for "did he say it");
    answering: the words answer Jarvis's question (then the earlier request and the
    offered options count as said); multi: one of several actions."""
    said = text.lower()
    earlier, question = asked_note(context) if answering else ("", "")
    ground = " ".join(x for x in (text, heard_all, earlier, question) if x)
    monitor = {"monitor": args["monitor"]} if args.get("monitor") else {}
    if tool == "open_app" and re.search(r"\b(?:wispr|whisper|whispr)\s*flow\b",
                                        f"{args.get('name', '')} {said}".lower()):
        return "dictate", {}         # the owner's name for hands-free dictation (21:25)
    if _REMINDER.search(said) and tool in ("remember", "app_control", "ask", "answer",
                                            "open_app", "window", "media"):
        # "Remind me to X (at 5)" / "create a reminder to X": a task on his list, which
        # the Guardian books and nudges (design note: "It should be able to now that
        # I have linked everything"). Timers and alarms still can't.
        from .guardian import adds as adds_task
        new = adds_task(text)
        if new and not answering:
            log.info("%s for a reminder: a task through the Guardian", tool)
            return "add_task", new
        # Not built yet: say so, never pretend (2026-11-18: saved as a fact, "Saving to
        # memory"; "set a timer" pressed a "timer" key).
        log.info("%s for a reminder / timer / alarm: Jarvis can't yet", tool)
        return "answer", {"text": CANT_REMIND}
    if tool in ("answer", "ask", "open_app") and _THIS_PC.search(said) and not (
            tool == "open_app" and re.search(r"explorer|\bpc\b|computer|drives",
                                             str(args.get("name", "")).lower())):
        # tools opens "This PC" as Explorer's list of drives (tools.THIS_PC).
        log.info("%s %r: this PC is Explorer's drives", tool, args)
        return "open_app", dict({"name": "This PC"}, **monitor)
    if answering:
        # Before the picks below: "the second one" answers Jarvis's own options.
        fixed = _class_fixes(text, said, tool, args, question, answering, multi, monitor)
        if fixed is not None:
            return fixed
    if _LAST_PICK.search(said) and _ON_PAGE.search(said) and _PLAY_WORDS.search(said) and \
            tool in ("youtube_play", "video", "media", "app_control", "pick_video"):
        # Jarvis's pick counts from the top; it can't find "the last one" yet.
        return "ask", {"question": "Which number is it on the list, counting from the top?"}
    from .playlists import request as in_my_list
    named = in_my_list(text) or in_my_list(heard_all or "")
    if named and _for_my_list(said, tool, args, multi):
        # "Play Echo from my liked songs" (design note: Claude searched all of
        # Spotify for "Echo"): that song, from that list of his (jarvis.playlists).
        guess = ""
        if tool == "spotify_play":
            guess = " ".join(str(args.get("query") or "").split())
        if guess and guess.lower() != named["song"].lower() and \
                not re.search(r"(?i)\bliked\b|\blikes\b|playlist", guess):
            named["also"] = guess
        log.info("%s %r -> %r from his %s", tool, args, named["song"], named["list"])
        return "playlist_song", dict(named, **monitor)
    song = nth_song(said)
    if song and "list" not in song and heard_all and heard_all.lower() != said:
        other = nth_song(heard_all.lower())        # the other hearing may name the list
        if other and other.get("n") == song["n"] and other.get("list"):
            song = other
    if song and tool in ("spotify_resume", "spotify_play", "media", "pick_video",
                         "youtube_play", "video", "app_control", "ignore", "ask",
                         "playlist_song"):
        # (playlist_song too: "the third song" is a place on the list, never a title.)
        log.info("%s %r -> song number %d on Spotify's list", tool, args, song["n"])
        return "pick_song", song
    pick = nth_pick(said)
    if pick and (_picks_video(tool, args, pick, said) or (
            tool == "ignore" and (pick.get("screen") or pick.get("tab")) and
            asks_jarvis(said, playback=True))):
        # (Also over "ignore": "Click the third one" was ignored, 2026-11-18 probe.)
        # "Play the third video on this list": the eyes look at the page and click it
        # (or the Nth open tab when no list is meant). See nth_pick.
        log.info("%s %r -> video number %d (%s)", tool, args, pick["n"],
                 f"on the {pick['tab']} tab" if pick.get("tab") else
                 f"after opening {pick['query']!r}" if pick.get("query") else
                 "on the screen" if pick.get("screen") else "page or tab, when it runs")
        return "pick_video", dict(pick, **monitor)
    if pick and pick.get("tabs") and tool == "app_control" and \
            str(args.get("action", "")) in ("next_tab", "previous_tab", "other") and \
            not re.search(r"(?i)\b(?:youtube|videos?)\b", said):
        # "Switch to the second tab" (2026-11-18 sweep: ctrl+tab, the next one): that
        # tab by its number in Brave.
        action = f"tab_{pick['n']}" if pick["n"] <= 8 else "last_tab"
        log.info("app_control %r -> %s", args.get("action"), action)
        return "app_control", {"app": "brave", "action": action}
    if not answering:
        # After the picks above: "play the second video" stays Jarvis's pick, whatever
        # keys or op the model made up for it.
        fixed = _class_fixes(text, said, tool, args, question, answering, multi, monitor)
        if fixed is not None:
            return fixed
    target = youtube_target(said)
    if target and (tool in ("open_app", "ask", "answer") or
                   (tool in ("youtube_search", "web_search") and
                    not re.search(r"\bsearch", said) and
                    (tool == "youtube_search" or "youtube" in
                     f"{args.get('site', '')} {args.get('query', '')}".lower())) or
                   (tool in ("youtube_play", "video") and
                    not re.search(r"\b(play|watch|chala\w*|lagao|put on)\b", said))):
        # "Open Think School on YouTube": that channel (or the search), not the YouTube
        # tab (22:11: open_app "YouTube ThinkSchool" just showed the open YouTube tab).
        log.info("%s %r -> open %r on YouTube", tool, args, target)
        return "youtube_open", dict({"query": target}, **monitor)
    if tool in ("youtube_play", "video") and str(args.get("query") or "").strip() and \
            _ASKS_SEARCH.search(said) and not _ASKS_PLAY.search(said):
        # The words ask for a search, not a video (23:20: "Change the search to Think
        # School on this tab" got youtube_play and a video started).
        log.info("%s %r: the words ask for a search", tool, args)
        return "youtube_search", {"query": str(args["query"]).strip()}
    if tool == "screen_task" and _ASKS_SEARCH.search(said) and not _ASKS_PLAY.search(said):
        # A search is the fixed search, not the screen agent (bench 2026-11-18: "Change
        # the search to "Think School" on this tab" went to the screen).
        m = _SEARCH_FOR.search(text)
        query = (m.group(1) if m else "").strip(" \"'“”.!?")
        if query and grounded(query, ground):
            log.info("screen task %r is a search for %r", args.get("goal"), query)
            return "youtube_search", {"query": query}
    if tool == "open_app" and "youtube" in str(args.get("name", "")).lower():
        name = _name_in(drop_screens(str(args["name"]).lower()))
        if name and grounded(name, ground):
            log.info("open_app %r names something on YouTube", args["name"])
            return "youtube_open", dict({"query": name}, **monitor)
    carry = carry_on_app(text) if tool in ("ask", "answer") else None
    if carry is not None:
        log.info("%s for a plain 'play %s': carrying on there", tool, carry)
        return "media", {"action": "play", "app": carry}
    if tool in ("media", "video", "youtube_play") and \
            re.search(r"\b(on (my|the) screen|in front)\b", said):
        # "Play what's on my screen" names nothing but the app in front (19:01 live it
        # went to the wrong app; in the bench it searched YouTube for "screen").
        front = front_app(context)
        action = args.get("action") if tool == "media" else "play"
        if front and action in ("play", "pause", "play_pause") and \
                (tool != "media" or front != args.get("app")):
            log.info("'on my screen' means %s (in front), not %s %r", front, tool, args)
            return "media", {"action": action, "app": front}
    if tool in ("ask", "answer") and re.search(
            r"didn't (catch|get|understand)|did not (catch|understand)|say (it|that) again|"
            r"what would you like (me )?to do", str(args.get("question", args.get("text", "")))
            .lower()):
        # Not understood -> ignore, never a listening loop (false wakes, 2026-11-17).
        return "ignore", {}
    if tool == "answer" and str(args.get("text", "")).strip().endswith("?"):
        # A question shown as an answer is a dead end: Jarvis doesn't listen after an
        # answer (2026-11-17: "...Would you like me to open it?"). Ask it properly.
        tool, args = "ask", {"question": str(args["text"]).strip()}
    if tool == "whatsapp_open" and args.get("contact"):
        words = [w for w in args["contact"].lower().replace("'s", "").split() if len(w) > 1]
        if not any(w in said for w in words):
            log.info("dropped contact %r the user didn't say", args["contact"])
            args.pop("contact")
    if tool == "media" and args.get("action") == "previous" and \
            any(w in said.split() for w in ("skip", "next")):
        args["action"] = "next"
    # Netflix's next episode is Netflix's, never the drives' (2026-11-18 probe: "Next
    # episode" with Netflix playing opened the drives' next file; "Agla episode laga
    # do" searched Netflix for "next episode").
    netflix_on = bool(_NETFLIX_ON.search(right_now(context)))
    if _NEXT_EP.search(said) and netflix_on and (
            tool == "next_episode" or
            (tool == "media" and args.get("app") in (None, "netflix")) or
            (tool == "netflix_open" and re.fullmatch(
                r"(?:the\s+)?(?:next|agla|agli|following)\s+(?:episode|ep|part)",
                str(args.get("title", "")).lower().strip()))):
        if "next_episode" in ACTION_NAMES:
            log.info("%s for Netflix's next episode", tool)
            return "app_control", {"app": "netflix", "action": "next_episode"}
        return "ask", {"question": "Netflix's next episode, or the next one from your "
                                   "drives?"}
    if tool == "netflix_open" and re.fullmatch(
            r"(?:the\s+)?(?:next|agla|agli|following)\s+(?:episode|ep|part)",
            str(args.get("title", "")).lower().strip()):
        return "next_episode", {}
    if tool == "next_episode" and not _NEXT_EP.search(said) and \
            re.search(r"\b(continue|resume|carry on|keep watching|chalu)\b", said):
        # "Continue the episode" / "Continue Modern Family" = carry on, not the next one
        # (2026-11-18 probe: it skipped an episode).
        front = front_app(context)
        log.info("next_episode for 'continue': carrying on with %s", front or "what's paused")
        return "media", {"action": "play", "app": front} if front else {"action": "play"}
    # "play a Sidemen video": the owner wants to be asked which one (2026-11-17).
    # Also without "a": "play Sideman video" (heard live, 2026-11-17) names a channel,
    # not a video. One or two words before "video" only, so "play the Sidemen among us
    # video" still plays straight away.
    plain = " ".join(re.findall(r"[a-z0-9']+", said))
    plain = re.sub(r"^(?:hey |a |he )?jarvis ", "", plain)
    m = _vague_video(said)
    latest = re.search(r"\b(latest|newest|new|recent|today'?s|last)\b", said)
    vague_q = " ".join(w for w in content_words(m.group(1)) if w not in _HI_FILLER) if m else ""
    if tool == "youtube_play" and m and not latest:
        # "video" checks the open Brave tabs first and only asks if none matches.
        return "video", {"query": vague_q, "vague": True}
    asked_which = re.match(r"\s*which\s+(.+?)\s+videos?\b", str(args.get("question", ""))
                           .lower()) if tool == "ask" else None
    if asked_which and not m and heard_all:
        # The other hearings may say it where the main one doesn't (2026-11-18 03:50:
        # "woh Sidemen wala video chala do" was "and also to play the Sidemen video" in
        # English and "vo Sidemen vala video chalana" in the Hindi line, and Jarvis asked
        # "Which Sidemen video?" with one open). Only for this question: "video" still
        # asks the same thing when no open tab matches.
        m = _vague_video(heard_all.lower())
        if m:
            vague_q = " ".join(w for w in content_words(m.group(1)) if w not in _HI_FILLER)
    if asked_which and m and vague_q and not latest and \
            not answering and grounded(asked_which.group(1), vague_q):
        # The model asked "Which Sidemen video?" though a Sidemen video is open (2026-11-18
        # probe, 2 of 2; rule 13: go to the open tab). "video" checks the tabs first and
        # asks the same question only if none matches.
        log.info("ask for a vague video: checking the open tabs first")
        return "video", {"query": vague_q, "vague": True}
    # Seen live 2026-11-17: "play the sideman video that I was just watching" ->
    # next_episode, and "open Brave and play the sideman video" -> open_app Brave
    # (a new Brave window). Both meant a YouTube video.
    from .browser import FILLER
    topic = " ".join(w for w in plain.split() if w not in FILLER)
    # The model sometimes says "I can't" for things Jarvis does but where a detail is
    # missing ("wifi is so slow, switch it" -> "I can't switch your Wi-Fi"). Run the
    # action with an unclear target instead: it asks which one, listing the options.
    # Only when the words ask to switch (not "turn off the wifi", "wifi password").
    if tool == "answer" and re.search(r"\b(can't|cannot|can not|unable|not able)\b",
                                      str(args.get("text", "")).lower()) and \
            _SWITCH_WORDS.search(said) and not _NOT_SWITCH.search(said):
        for pattern, action, key in CAN_DO:
            if re.search(pattern, said):
                log.info("model said it can't, but %s can; asking which", action)
                return action, {key: "?"}
    # General rule (design note: "find the general problem"): a search must name
    # something. Seen live: spotify_play "Sportify", "music", "Spotify Music". If the
    # query is only generic words (music, video, app names, filler), carry on with what's
    # there or ask, never search for the words themselves.
    field = SEARCH_FIELDS.get(tool)
    if field is not None and content_words(str(args.get(field, ""))) and \
            not grounded(str(args.get(field, "")), ground) and \
            from_context(str(args.get(field, "")), context):
        # The model searched for something the user never said (2026-11-17 bench: "put
        # on a song" -> spotify_play "Arijit Singh", the paused track from "Right now").
        # Nothing the user named: carry on / ask, like any search that names nothing.
        log.info("%s %r isn't anything the user said", tool, args.get(field))
        if tool in ("youtube_play", "video") and paused_youtube(context):
            # "Play the YouTube video I was watching" with one paused (19:02, 2026-11-17:
            # it asked "which one" of three tabs instead): carry on with that one.
            return "media", {"action": "play", "app": "youtube"}
        args = dict(args, **{field: ""})
    if field is not None and not content_words(str(args.get(field, ""))):
        log.info("%s %r names nothing specific", tool, args.get(field))
        if tool == "spotify_play":
            return "spotify_resume", {}
        if tool in ("youtube_play", "video"):
            return "video", {"query": "", "vague": True}
        if tool == "netflix_open":
            # "Open Netflix on third monitor" (2026-11-22 13:03) asked "What should I put
            # on Netflix?" and his answer went nowhere: opening Netflix names no show, so
            # open it (on that screen); "play Netflix" plays what's open or asks there.
            if re.search(r"\b(?:open|launch|start|bring up|go to|khol\w*)\b", said) and \
                    not re.search(r"\b(?:play|watch|resume|continue|chala\w*|dekh\w*)\b",
                                  said):
                out = {"name": "Netflix"}
                if isinstance(args.get("monitor"), int):
                    out["monitor"] = args["monitor"]
                return "open_app", out
            return "media", {"action": "play", "app": "netflix"}
        return "ask", {"question": "What should I search for?"}
    if tool == "open_app" and whichbrowser.key(str(args.get("name", "")).lower()) in MEDIA_APP_NAMES and \
            re.search(r"\b(play|start|chalao|bajao|lagao|music|song|songs|gaana|gaane)\b", said):
        # "open Spotify and play" -> carry on; a named song would have gone to spotify_play
        if str(args.get("name", "")).lower() == "spotify":
            return "spotify_resume", {}
    if tool == "youtube_play" and "|" in str(args.get("query", "")):
        # Seen in testing: the 4B model pasted the whole open-tabs list as the query.
        log.info("model copied the tab list; using the user's own words")
        return "video", {"query": topic, "vague": not topic}
    # app_control is about HOW something plays. A request that names something to play
    # ("can you put on that impractical jokers thing again" -> app_control previous,
    # 2026-11-17 bench) is choosing WHAT: a video request for the named thing. Only the
    # play part's own title words, never in a multi-step reply (2026-11-18: "Close full
    # screen and play the next one" became a YouTube search for "close").
    if tool == "app_control" and not multi and _PLAY_IN_CLAUSE.search(said):
        what = _title_words(said)
        if what:
            log.info("app_control for a request that names something to play")
            return "video", {"query": " ".join(what), "vague": False}
    # A file name (memory's last episode) is never a YouTube search (2026-11-17 bench:
    # "play the video I was just watching" -> youtube_play "Modern Family S02E05.mkv").
    if tool == "youtube_play" and re.search(r"\.(mkv|mp4|avi|mov|webm|m4v|wmv)\b",
                                            str(args.get("query", "")).lower()):
        log.info("youtube_play for a file name; treating it as a video request")
        return "video", {"query": topic, "vague": not topic}
    if tool == "next_episode" and "episode" not in said and "video" in said:
        log.info("next_episode for a video request; treating it as a video")
        return "video", {"query": topic, "vague": not topic}
    if tool == "open_app" and str(args.get("name", "")).lower() in (
            "brave", "browser", "youtube", "chrome", "edge", whichbrowser.name().lower()) and \
            re.search(r"\b(play|watch|video|videos)\b", said):
        log.info("open_app %r for a video request; treating it as a video", args.get("name"))
        return "video", {"query": topic, "vague": not topic, "newest": bool(latest)}
    return tool, args
