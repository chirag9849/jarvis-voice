"""Loads config.toml and merges it over the defaults below."""
from __future__ import annotations

import copy
import tomllib
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
DATA_DIR = ROOT / "data"

DEFAULTS: dict = {
    "general": {
        "browser": r"C:\Program Files\BraveSoftware\Brave-Browser\Application\brave.exe",
        "search_engine": "google",
        # His Outlook on the web: "work" = a work / college account (outlook.office.com),
        # "personal" = outlook.com / hotmail (outlook.live.com). 2026-11-18 11:40: the
        # site's front page showed a sign-in; both open the mailbox itself now.
        "outlook_account": "work",
        "country_code": "1",
        "stop_word": "terminate",   # said during a command: cancel it (design note)
        # A click or key press of his while a command is in progress stops it, like the
        # stop word (design note; jarvis.inputwatch).
        "stop_on_input": True,
        # A YouTube video Jarvis starts goes full screen, like Netflix (design note).
        # Off when a hand-made (test) config lacks it. video_full_screen = false turns
        # off full screen for everything (Netflix, YouTube, players).
        "youtube_full_screen": True,
        # Started by Windows at sign-in (design note, jarvis.autostart): wait this
        # long, then for his mic and the network (each up to its limit), then start.
        "startup_delay_s": 0.0,       # 2026-11-24: was 10 s; mic / network checks remain
        "startup_mic_wait_s": 90.0,
        "startup_net_wait_s": 45.0,
    },
    "commands": {
        # "model": the AI model decides every command (only the safety rules are fixed);
        # "rules": hard-coded phrases first. Owner chose "model" for now (2026-11-17).
        "mode": "model",
        # A plain "pause" with one thing playing skips the model (design note, speed).
        # Off unless set here: hand-made test configs must never read his real media.
        "fast_pause": True,
        "log": "data/command_log.jsonl",   # every command, to hard-code later from real use
    },
    "overlay": {
        "position": "bottom",
        "screen": "active",      # active (screen you're using) | mouse | primary
        "width": 760,
        "font_size": 20,
        "hold_ms": 900,
        "opacity": 1.0,
        "margin": 28,
        # In screen shares and recordings: "calls" (while a call has the mic: Meet,
        # Zoom), "always" or "never" (design note). Outside those the box keeps
        # live glass, which needs it out of captures.
        "in_screen_shares": "calls",
        # A small "..." pill on every other screen while the box is up (rule 83, owner
        # 2026-11-28). Off unless set: test configs never draw on his real screens.
        "other_screens": True,
    },
    "audio": {
        "device": "NVIDIA Broadcast",   # part of the mic's name; falls back to the default mic
        # Take what the PC plays out of the mic (jarvis.aec, WebRTC AEC3), owner
        # 2026-11-17: "while_playing" (only while an output device has sound), "always",
        # or "off".
        "echo_cancel": "while_playing",
        # Which canceller (2026-11-18, owner: "Hey Jarvis" over LOUD music): "kalman" =
        # the reference lined up first (jarvis.aec.DelayFinder), a Kalman filter and a
        # suppressor only where the leftover echo outweighs his voice; "aec3" = the
        # 2026-11-17 WebRTC AEC3, whose suppressor muted his voice with the music
        # (scripts/eval_aec.py).
        "echo_engine": "kalman",
        # Watch the mic itself (jarvis.micwatch, design note): say in the box when it
        # delivers too little audio (a USB webcam fault dropped a third of it), and switch
        # back to "device" when it returns after Jarvis fell back to the default mic.
        "mic_watch": True,
    },
    "wake": {
        "model": "models/hey_jarvis.onnx",
        "threshold": 0.5,
        # "Hey Jarvis" over a video turns it down to this much of its volume while he
        # speaks (jarvis.duck). 0.15 kept after the 2026-11-17 test: gentler cost words.
        "duck_to": 0.15,
        # While media plays, a wake skips the wake check only when it is strong over the
        # sound: stock >= play_sure_stock with his model at its trigger, or stock >=
        # play_sure_stock_alone (jarvis.listener.PLAY_SURE_STOCK, 2026-12-13).
        "play_sure_stock": 0.7,
        "play_sure_stock_alone": 0.85,
    },
    "stt": {
        "streaming_dir": "models/sherpa-onnx-nemotron-speech-streaming-en-0.6b-160ms-int8-2026-04-25",
        # v3 (2026-12-25): more of his commands fully right than v2 at the same speed and
        # memory. final_fallback is used by itself when v3 is not there or does not load.
        "final_dir": "models/sherpa-onnx-nemo-parakeet-tdt-0.6b-v3-int8",
        "final_fallback": "models/sherpa-onnx-nemo-parakeet-tdt-0.6b-v2-int8",
        # His names as hotwords for it (jarvis.vocab.hotwords); needs sherpa-onnx 2.0.4.
        "final_hotwords": True,
        "threads": 4,
        "no_speech_timeout": 5.0,   # seconds to wait for a command after the wake word
        "answer_timeout": 15.0,     # seconds to wait for the answer to Jarvis's question
        "min_silence": 0.5,         # silence that ends a command
        "max_command": 15.0,
        # Keep every command's audio and what was heard (jarvis.voicelog, data/voice_log,
        # at most keep_audio_mb, oldest days dropped). Design note.
        "keep_audio": True,
        "keep_audio_mb": 2000,
        # Cloud hearing (jarvis.scribe; design note: "make the switch to
        # ElevenLabs Scribe V3"): on his 32 clips scribe_v3 18% words wrong (11% with
        # keyterms) vs 30% for Whisper large-v3, ~0.7 s vs ~0.2 s. Runs next to Whisper;
        # its text is the main hearing when it answers within cloud_wait s after the local
        # hearing is ready, else Whisper's. "off" turns it off. Key: ELEVENLABS_API_KEY.
        "cloud": "elevenlabs",
        # "realtime" (2026-11-18 ~01:45; owner: "1.5 seconds is too much"): Scribe v3 Live
        # over a websocket opened at the wake, fed while he talks, committed when he
        # stops: text ~0.33 s after he stops (his clips: median 330 ms, worst 457 ms) vs
        # 0.7-1.4 s for "batch" (one POST after he stops, cloud_model / cloud_url).
        "cloud_mode": "realtime",
        "cloud_live_model": "scribe_v3_live",
        "cloud_live_url": "wss://api.elevenlabs.io/v1/speech-to-text/realtime",
        "cloud_live_wait": 0.8,     # realtime: s to wait for it after the local hearing
        "cloud_live_open_timeout": 3.0,   # s for the socket to open and the session start
        "cloud_live_idle": 10.0,    # s an unused socket stays open before speech starts
        "cloud_model": "scribe_v3",
        "cloud_url": "https://api.elevenlabs.io/v1/speech-to-text",
        "cloud_language": "",       # "" = detect (2026-11-18: "en" dropped Hindi words)
        "cloud_wait": 1.5,          # batch: s to wait for it after the local hearing
        "cloud_timeout": 5.0,       # s for one request
        "cloud_keepalive": 40,      # batch: s between keep-warm GETs (0 = none)
        "cloud_rest": 120,          # s without it after 3 late / failed answers in a row
        # Keyterms: only names from his real use (memory names) plus these app names,
        # never test answers (a names list can make a model write a name not said).
        "cloud_keyterms": True,
        "cloud_app_terms": ["Jarvis", "Spotify", "YouTube", "Netflix", "WhatsApp", "Brave",
                            "VLC", "ChatGPT", "Claude", "Gmail", "Wispr Flow"],
        "cloud_max_keyterms": 50,
        # His whole name dictionary (jarvis.vocab, data/vocab.json + memory names) as
        # Scribe v3 Live's keyterm_library in every session (design note).
        "cloud_library": True,
        # The name dictionary for every hearing (jarvis.vocab, scripts/refresh_vocab.py):
        # misheard names written the dictionary's way and shown to the brain; local
        # Whisper hears a clip again with the closest few names as its prompt.
        "vocab": {
            "enabled": True,
            "whisper_second_pass": True,
            "second_pass_timeout": 1.0,
        },
        # Main speech-to-text for commands: Whisper turbo on the GPU (2026-11-17: 26% word
        # errors on the owner's commands vs 52% for Parakeet). Parakeet becomes the second
        # hearing, and the fallback when this is off or not running.
        # Since 2026-11-17 23:35 the full large-v3 (not turbo): on his 32 recordings with
        # known text 30% words wrong and 17 exactly right vs 35% / 12 for turbo, ~166 ms vs
        # ~79 ms a pass. Turbo: "models/ggml-large-v3-turbo-q5_0.bin".
        "whisper": {
            "enabled": True,
            "exe": "runtime/whisper-cuda12/Release/whisper-server.exe",
            # Design note: "Large-v3, Hindi on demand". "two": large-v3
            # (large_model) for English on `port`, always loaded; turbo (hindi_model) for
            # Hindi on `hindi_port`, with hindi_on_demand loaded only when the Hindi line
            # can matter (Scribe failed / late, ElevenLabs paused for credit) and unloaded
            # hindi_idle_s after its last use (false = always loaded, the 23:35 setup).
            # "one" (02:00-02:46): one turbo server (`model`) for both passes.
            "setup": "two",
            "hindi_on_demand": True,
            "hindi_idle_s": 2.5,
            "model": "models/ggml-large-v3-turbo-q5_0.bin",
            "large_model": "models/ggml-large-v3-q5_0.bin",
            "port": 8766,
            "timeout": 3.0,
            "hindi_model": "models/ggml-large-v3-turbo-q5_0.bin",
            "hindi_port": 8767,
            "hindi_timeout": 1.5,
        },
    },
    "voice": {
        "model": "models/wespeaker_en_voxceleb_CAM++_LM.onnx",
        "enabled": True,
        "wake_floor": 0.25,   # below this on the wake word alone: ignore silently
        "threshold": 0.45,    # fused wake+command score needed to act (tuned after enrollment)
        "strong_wake": 0.75,  # a "Hey Jarvis" this close to the owner is enough on its own
        "floor_while_playing": 0.6,   # wake-word voice match needed while the PC plays sound
    },
    "cleanup": {
        "enabled": False,     # opt-in: it deletes old files from the Windows Temp folder
        "every_days": 4,      # how often, counted only while Jarvis is on
        "min_age_days": 4,    # only files nothing has touched for this long
    },
    # Claude's answer sooner (jarvis.speed, 2026-12-02). Off: switch on only after its
    # PC test (scripts/bench_decide_speed.py).
    "speed": {
        "keepalive_s": 0.0,
    },
    # When each part of a command happened (jarvis.timing, 2026-12-21): numbers only, in
    # data/timing.jsonl. first_token streams Claude's answer to time its first token (the
    # answer is still used only when complete).
    "timing": {
        "enabled": True,
        "first_token": True,
    },
    # Control mode (jarvis.control_live, 2026-12-22), off. true: "Hey Jarvis, open control
    # mode" starts a session in which he keeps giving commands while Jarvis works; "exit
    # control mode" ends it. The other settings and their defaults: control_mode.DEFAULTS
    # (session_usd 0.15, day_usd 0.30, run_s 0 = one "Hey Jarvis" per command over PC sound).
    "control_mode": {
        "enabled": False,
        "offer": True,              # true: a card first says what it is and costs (jarvis.control_start)
        "conversation": True,        # one conversation with Claude (jarvis.control_talk)
        "answer_model": "",          # another model for what it reads on screen; "" = Haiku
        "switches": "",              # how Claude is asked (control_brain.SWITCHES); "" = as chosen there
    },
    # The faster ways through a command (jarvis.realtime, 2026-12-22), all off. mode "on"
    # takes only "commit" (0.24 s sooner). Off since 2026-12-25: on 1 of 230 of his clips
    # Whisper lost the last word with the shorter silence after it. mode: off |
    # on | mix (a coin per command, to compare both in one evening). What each does and
    # its limits: jarvis/realtime.py.
    "realtime": {
        "mode": "off", "commit": True,
        "prepare": False, "ask_early": False,
        "smart_end": False, "act_early": False, "agent": False,
        "closed_silence": 0.3, "asks_per_command": 2, "waste_rs_month": 30.0,
    },
    "llm": {
        "enabled": True,
        "default_music": "spotify",     # spotify | youtube, for "play <song>" with no app named
        # Names the speech model mishears, for the AI model to correct. Off: it didn't
        # help in testing (2026-11-17, see config.toml).
        "names": [],
        "server_exe": "runtime/llama/llama-server.exe",
        "model_path": "models/Qwen3-4B-Instruct-2507-Q4_K_M.gguf",
        # 8775, not 8765 (Relay v4, 2026-11-28): the Relay server holds 8765, so the
        # backup brain could never start there. (The idle replay's own server: 8777.)
        "port": 8775,
        # 8192, not 4096: the prompt grew to ~4,900 tokens (2026-11-18: the system prompt
        # alone is 4,202), past 4096, so every local request would have failed.
        "context": 8192,
        # How long Claude keeps the brain's fixed prompt (design note, "start the
        # savings thing"): "1h" (default; his commands are often 5-60 min apart, and the
        # 5-minute copy kept expiring: 58 of 340 calls paid to store it again) or "5m".
        "claude_cache_ttl": "1h",
        # Claude's backup (backend = "claude"; design note: "only
        # when it's required", gone within 3 s, at most ~2-2.5 GB of graphics memory,
        # ~1.5 s a command, never while a game runs): "on_demand" loads it when Claude
        # fails, is slow or is out of credit (kept ready while Claude is out of credit or
        # down); "always" keeps it loaded and asks it every command; "off" = none.
        "backup": "on_demand",
        # Second route to Claude when a network blocks api.anthropic.com (college Wi-Fi):
        # a Cloudflare AI Gateway base URL, "" = none (nothing changes). Tried only when
        # the direct call fails to connect; then kept for claude_fallback_stick_s.
        "claude_fallback_url": "",
        "claude_fallback_stick_s": 1800,
        "claude_connect_timeout_s": 3.0,   # direct connect limit, used only with a URL set
        "backup_idle_s": 2.5,          # unload this long after its last use
        "backup_warm_after_s": 4.0,    # Claude silent this long: load it (owner 03:40: 4 s)
        "second_try_after_s": 3.0,     # no first token by then: the same request once more (0 = off)
        # The light model, 20 of its 36 layers on the GPU: measured 2026-11-18 ~2.06 GB
        # of graphics memory, ready in ~1.1 s, ~1.0-1.35 s a command once primed (22
        # layers: 2.2 GB, ~0.1 s faster; all of it doesn't fit in 2.5 GB).
        "backup_model": "models/Qwen3-4B-Instruct-2507-Q4_K_M.gguf",
        "backup_gpu_layers": 20,
        # 12288, not 8192 (2026-12-13): on 13 Dec the prompt reached 8,273-8,305 tokens
        # and llama-server refused it four times, so both brains failed. ~4,096 more
        # tokens of q8_0 cache is about 0.3 GB, ~0.18 GB of it on the GPU (20 of 36 layers).
        "backup_context": 12288,
        "backup_kv_type": "q8_0",
        # No warm-up run (the prime does it), no automatic fitting (-0.15 s), no mmap.
        "backup_args": ["--no-warmup", "-fit", "off", "-lm", "none"],
    },
    # The screen agent (jarvis.agent; design note: "do haiku and sonnet if
    # stuck ... anything that's not on this list ... start solving for it"): Claude Haiku
    # works the task on screen step by step; if it gives up, stalls or runs out of steps
    # or time, Claude Sonnet gets ONE retry, told what was tried.
    "agent": {
        "enabled": True,
        "haiku_model": "claude-haiku-5-5",
        "sonnet_model": "claude-sonnet-5-6",
        "sonnet_retry": True,
        "haiku_steps": 12,         # model turns per try
        "sonnet_steps": 12,
        "haiku_seconds": 60,       # time limit per try
        "sonnet_seconds": 60,
        "haiku_effort": "low",
        "sonnet_effort": "medium",
        # "adaptive" (thinks when unsure) or "disabled" (Haiku only: Sonnet 5.6 can't
        # turn thinking off, so there it means adaptive at effort "low").
        "haiku_thinking": "adaptive",
        "sonnet_thinking": "adaptive",
        "call_timeout": 25,        # seconds for one model call (less if the try ends sooner)
        "screenshot_px": 1280,     # long edge of the screenshots sent
        "settle_s": 0.7,           # wait after acting, then the checking screenshot
        "stall_turns": 3,          # acting turns in a row that change nothing = stuck
        "max_refusals": 4,         # refused actions per try before it counts as stuck
        "max_type_chars": 60,      # longest text it may type into a search box
        # Longest message / text for a box that isn't a search box (easier tier: only
        # after the owner's "allowed, allowed", design note).
        "max_message_chars": 300,
        "confirm_listen_s": 20,    # how long Jarvis listens for "allowed, allowed"
        # A screen task from his Telegram chat (full access) may move to another app
        # (design note: "it's fine if it switches apps through the Telegram thing"):
        # only an app the task names or one already open it needs, never a bank, payment,
        # password or system app, at most this many switches a task. Voice: never.
        "remote_switch_apps": True,
        "remote_max_switches": 3,
    },
    # Games (jarvis.games; design note: "if I'm playing ... Counter-Strike 2 or
    # Fortnite or FIFA ... make sure it doesn't use the backup model which takes my
    # graphics card ... it has to be a hard rule"). While a GPU-heavy game runs, the
    # backup brain, local Whisper and the Whisper trainer stay off the graphics card.
    # The built-in lists (known games, never-a-game apps) are in jarvis/games.py.
    "games": {
        "extra": [],          # more game .exe names, e.g. ["MyGame.exe"]
        "never": [],          # .exe names that are never a game (added to the built-in list)
        "folders": [],        # more game library folders (one folder per game below them)
        "interval": 2.0,      # seconds between checks (one check ~3 ms of CPU)
        "hold": 10.0,         # a game still counts this long after it's gone
        "gpu_check": True,    # the app in front keeping the 3D engine busy counts too
        "gpu_level": 30.0,    # % of the 3D engine ...
        "gpu_checks": 3,      # ... for this many checks in a row
    },
    # Spotify from a cold start (jarvis.spotify; design note: "very laggy when it
    # opens the first time ... detects when the screen is on, and then it searches and
    # plays"). Jarvis waits (UI Automation, read-only, no GPU) until Spotify's own UI is
    # drawn before searching. Applied by spotify.startup() at Jarvis's start.
    "spotify": {
        "ready_timeout": 25.0,     # s for a starting Spotify to draw (8 s more if it's up)
        "search_wait_cold": 25.0,  # s for the search's result right after a start
        # Start Spotify minimized in the background when Jarvis starts, so the first play
        # is warm (Claude's option 2026-11-21, off until the owner wants it).
        "prewarm": False,
        "prewarm_delay_s": 20.0,   # after Jarvis's start
        # After a start from scratch Spotify stays blank until its window moves (owner
        # 2026-11-24): move it 1 px and back, look, nudge harder if still blank.
        "unblank": True,
    },
    # Learning from confirmed commands (jarvis.confirm / learnlocal / idlereplay / pace;
    # design note: "train the model on it, the local one ... reduce our
    # dependency on the online model"; 10:25: "do 2,4"). Every command is labelled
    # confirmed / wrong / unknown in data/confirmed.jsonl ~35 s after it ran.
    "learn": {
        "enabled": True,
        # Words confirmed `memorize_after` times in the same situation, never marked
        # wrong (memorize_max_wrong 0.0), run from the store with no model (owner's OK
        # 10:25). Never: screen tasks, chats, either safety tier, answers, several
        # steps, settings, unsure wakes, answers to Jarvis's questions.
        "memorized": True,
        "memorize_after": 3,
        "memorize_max_wrong": 0.0,
        # The local model decides a kind of command alone only after min_commands of
        # that kind at min_agreement with Claude, and only while it's loaded anyway.
        # Off: no kind qualifies yet (2026-11-18: best "play" 9 of 10, "pause" 8 of 9).
        "local_first": False,
        "min_commands": 30,
        "min_agreement": 0.97,
        # Replay confirmed commands through the backup brain when he's away (owner
        # 02:12: "Automatically when idle"): no keyboard / mouse for replay_away_s, no
        # game, Jarvis idle, graphics memory for the model + replay_margin_mb, and
        # replay_min_new new confirmed commands (or replay_min_new_day after a day).
        "auto_replay": True,
        "replay_away_s": 600,
        "replay_min_new": 20,
        "replay_min_new_day": 5,
        "replay_margin_mb": 1024,
        # The smart wait before an action (jarvis.pace, his 02:12 default): none for
        # what one word undoes (pause, full screen, volume), 0.3 s to start something,
        # the full overlay.hold_ms for the rest and after an unsure wake.
        "smart_wait": True,
    },
    # The habit lane (design note: "finding what the common things I do are ...
    # zero cost for the most common ones"; jarvis.habits): his own history decides his
    # most common commands with no model, after the feature lane and the fast lane,
    # before Claude, for spoken and Telegram commands. data/habits.json is rebuilt from
    # the logs at start-up and as new commands come in (a low-priority thread).
    # min_uses: clean uses (ran, not undone) a phrase needs, with one action only.
    # The last day of the paid Claude credit, "YYYY-MM-DD"; the box says it once a day in its last week ("" = nothing).
    "spend": {"credit_ends": ""},
    # The quick lane (jarvis.quicklane, design note "make it even faster ... without
    # losing any quality"): full screen Brave, move an app to a screen, open a known app,
    # search X, play my liked songs, decided with no model when both hearings agree.
    "quick": {"enabled": True},
    # His habits as context for Claude and "play my usual" (jarvis.patterns, owner
    # 2026-11-24), learnt from data/command_log.jsonl into data/patterns.json / .md.
    "patterns": {"enabled": True},
    # Fixes learnt from his retries (jarvis.selflearn, design note): a command that
    # failed, then a retry within window_s that worked for the same thing, saves "these
    # words -> that action" in data/learned_fixes.json; the next time those words decide
    # it at once (after habits, before the quick lane). The nightly review
    # (scripts/nightly_review.py, 04:30) adds more from the day's log.
    "learned": {"enabled": True, "window_s": 90.0, "min_words": 2, "soundalike": True},
    # From the ambition round (2026-12-03). "shadow = true" only writes what it would
    # have done into the command log ("near" / "askgate") and changes nothing.
    # [nearcmd] (jarvis.nearcmd): two mishearings repaired by sound to a phrase he
    # usually says, then decided by the local lanes; also answers to option questions.
    # ON since 2026-12-04 (owner: "do the repair by sound thing"); enabled = false
    # turns it off. Its table is rebuilt on a background thread, never in a command.
    "nearcmd": {"enabled": True, "shadow": False, "answers": True},
    # [askgate] (jarvis.askgate): words with no command word, question, wish, name or
    # number in any hearing are ignored before the model is called. In SHADOW since
    # 2026-12-04 (owner: "lets test this for a week"): it only logs what it would have
    # dropped; scripts/askgate_week.py reads the week. shadow = false stops the logging.
    "askgate": {"enabled": False, "shadow": True, "max_words": 8},
    "habits": {
        "enabled": True,
        "min_uses": 2,
        "max_wrong_share": 0.34,
        "templates": True,
        "days": 30,
    },
    # Several parts in one request (design note, jarvis.split): "pause Spotify
    # and what's the weather in Tokyo". Parts a local lane knows run with no model; only
    # the other parts go to Claude, which thinks while the local ones run.
    "split": {
        "enabled": True,
    },
    # Answers to Jarvis's own questions read WITH the request they answer (sprint
    # 2026-12-03, rule 61, jarvis.followup): "Set Spotify audio to-" / "What volume?" /
    # "40%" is decided as "Set Spotify audio to 40%"; "Do you want me to total what you
    # spent?" / "Yes" as "total what I spent"; a pick from a listed choice as that choice.
    # ON since 2026-12-04 (owner: "just implement it directly"). A reply close to one of
    # the listed choices ("NBX YL" for "NBX-YL") is matched for free (jarvis.replypick),
    # else the AI model picks from the list (ai_pick; about $0.00003 a call on Haiku).
    # enabled = false: nothing of this runs; ai_pick = false: the free match only.
    "followup": {"enabled": True, "ai_pick": True},
    # Second Brain (design note: "whenever I say that activate my second brain to
    # Jarvis, it will open ..."): a separate app (its own folder and venv) that Jarvis
    # starts, stops and feeds what it hears (jarvis.secondbrain). enabled false: the four
    # voice commands say it's off and nothing is fed.
    "second_brain": {
        "enabled": False,
        "dir": str(ROOT.parent / "Second Brain"),   # next to this folder
        # Paths inside dir (the app's own venv, its heard file).
        "pythonw": r".venv\Scripts\pythonw.exe",
        "module": "secondbrain",
        "heard_file": r"data\heard.jsonl",
        # "Second brain, implement that" waits for "allowed, allowed" (rule 6: a value
        # typed into a field is the easier tier). Claude's default 2026-11-19; owner to
        # confirm. false: it goes straight to Second Brain.
        "confirm_do": True,
    },
}


FINAL_FILES = ("encoder.int8.onnx", "decoder.int8.onnx", "joiner.int8.onnx", "tokens.txt")


def _has_weights(d: Path) -> bool:
    """The archive uploaded again on 2026-12-25 keeps the encoder's weights in a file of their own,
    named inside the encoder. Without that file the folder is a half copy."""
    if (d / "encoder.int8.weights").is_file():
        return True
    encoder = d / "encoder.int8.onnx"      # in one piece it is about 650 MB, too big to need reading
    return encoder.stat().st_size > 100_000_000 or b"encoder.int8.weights" not in encoder.read_bytes()


def final_dirs(stt: dict) -> list[Path]:
    """The Parakeet folders that are complete, best first ([stt] final_dir, final_fallback).
    sherpa-onnx ends the whole process on a missing file or a cut-off tokens.txt (its last
    line is the blank token), so ask here first (2026-12-25)."""
    def complete(d: Path) -> bool:
        return all((d / f).is_file() for f in FINAL_FILES) and _has_weights(d) and \
            (d / "tokens.txt").read_bytes().rstrip().rpartition(b"\n")[2].startswith(b"<blk> ")
    dirs = dict.fromkeys(ROOT / stt[k] for k in ("final_dir", "final_fallback") if stt.get(k))
    return [d for d in dirs if complete(d)]


def _merge(base: dict, over: dict) -> dict:
    out = dict(base)
    for key, value in over.items():
        if isinstance(value, dict) and isinstance(out.get(key), dict):
            out[key] = _merge(out[key], value)
        else:
            out[key] = value
    return out


# The file load_config() read last (None: neither file, the defaults alone). app.main says
# so in the box when it was config.example.toml, so a missing config.toml is never silent.
LOADED_FROM: Path | None = None
# Use config.example.toml when config.toml is missing. Off in the author's own install: a
# missing config.toml there runs on DEFAULTS, as it always has (owner's rule: the public
# work never changes his install). The public copy turns it on (.publicreplace).
EXAMPLE_FALLBACK = True


def load_config(path: Path | None = None) -> dict:
    """config.toml over DEFAULTS. With no config.toml yet (the README's copy step was
    skipped) and EXAMPLE_FALLBACK on (the public copy), config.example.toml is used instead: the defaults above are the author's
    own setup (local brain, his mic, Second Brain on), not what the README describes
    (2026-12-02: a first run with no config.toml got the local brain and no AI)."""
    global LOADED_FROM
    if path is None:
        path = ROOT / "config.toml"
        if EXAMPLE_FALLBACK and not path.exists() and (ROOT / "config.example.toml").exists():
            path = ROOT / "config.example.toml"
    cfg = copy.deepcopy(DEFAULTS)       # callers change their copy (--no-model)
    LOADED_FROM = None
    if path.exists():
        with path.open("rb") as f:
            cfg = _merge(copy.deepcopy(DEFAULTS), tomllib.load(f))
        LOADED_FROM = path
    DATA_DIR.mkdir(exist_ok=True)
    return cfg
