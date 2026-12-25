# Jarvis

Version 0.1.8 (see `CHANGELOG.md`). **Windows 11 only**: it does not run on macOS or Linux.

Jarvis is a voice assistant for a Windows 11 PC. You say "Hey Jarvis", a small box at the
bottom of the screen shows what it heard, and then it does the job: play a song, open a
page, move a window to another screen, set a timer, summarise a tab. It is written in
Python and is meant for someone who owns a Windows 11 PC and is comfortable with Python,
a command line and API keys. It was built for one person's PC and setup and is shared
as-is, so expect to adjust things.

![The Jarvis box hearing "play kesariya on spotify", working on it, then done](docs/demo.gif)

![The box in five states: listening, working, done, asking a question, and refusing a blocked request](docs/screenshot.png)

(Made-up backgrounds, drawn by the app's own box code with `scripts/readme_images.py`. The
box is click-through and never takes focus.)

## What it can do

Say "Hey Jarvis, tell me all commands" to open a page that lists every command. Examples:

- **Music and video:** Spotify, YouTube, Netflix, Prime Video, JioHotstar, Apple TV.
  "play Kesariya", "play Echo from my liked songs", "play the third video on this list",
  "pause Spotify", "next song".
- **Browser and windows:** browser tabs, apps, keys, search. "search best biryani near me",
  "close the ChatGPT tab", "go to the tab with the cricket score", "open calculator".
- **Screens:** screens are numbered left to right, or by refresh rate if you list them in
  `[screens] by_refresh`. "move Brave to my second monitor", "play Interstellar trailer on
  screen 1", "which monitor is which".
- **Timers, routines and reminders:** "set a 25 minute timer", "remind me in 20 minutes to
  check the oven", and routines you save.
- **Phone control via Telegram:** type or tap the same commands in a Telegram bot, or send
  a voice note. See `docs/PHONE_SETUP.md`.
- **Summaries:** "summarize this" reads the browser tab in front: a page, a YouTube video,
  a PDF or a Reddit thread. Long summaries open as a local page.
- **Learning from use:** it keeps a history of what worked, so common commands run with no
  AI call. An optional nightly review can add small fixes. Wake-word training can learn
  your voice.
- Also: volume, files, Wi-Fi, brightness, clipboard, screenshots, email drafts (never
  sent), and a screen agent that clicks through apps for jobs with no fixed action.

Commands are in English. Hindi and Hinglish names work ("arijit ke gaane bajao").

## Words used in this README

- **Wake word**: the phrase that makes Jarvis listen ("Hey Jarvis"). openWakeWord is the
  free local model that spots it.
- **Scribe**: ElevenLabs' paid speech-to-text service, the best hearing when you have a key.
- **Parakeet**: a free local speech-to-text model (via sherpa-onnx), always available.
- **Whisper**: OpenAI's speech model run locally by whisper.cpp; optional, not downloaded
  by `setup_models.py`. Get a Windows build with `whisper-server.exe` from
  https://github.com/ggml-org/whisper.cpp/releases and a model such as
  `ggml-large-v3-q5_0.bin` from https://huggingface.co/ggerganov/whisper.cpp, then set
  `[stt.whisper]` in `config.toml`.
- **Backup brain**: a small local model (Qwen3-4B via llama.cpp) used when Claude is slow,
  down or out of credit. llama.cpp is a free program that runs such models on your PC.
- **Lanes**: checks that run before any AI call. Fixed phrases, your own habits and simple
  shapes like "open Spotify" are decided on your PC, with no AI call and no cost.
- **UI Automation**: the Windows feature that lets a program read and press buttons in
  other apps. Jarvis uses it for Spotify, the browser and the Apple TV app.

## How it works

```
mic -> wake word ("Hey Jarvis")
    -> speech to text: ElevenLabs Scribe (main, optional), local Whisper and Parakeet (backups)
    -> fixed rules and local lanes (habits, quick lane, timers...): no AI call if one fits
    -> Claude (Haiku) picks an action          [backup brain: a small local Qwen model]
    -> safety check (the two tiers below, "did he really ask for this?")
    -> action (Spotify, the browser, windows, ...)
    -> the box shows progress and the result
```

The wake word is a stock openWakeWord model, plus an optional one trained on your own voice.
"Hey Jarvis" over a playing video turns the sound down while it listens. Saying "terminate"
stops a command that is running.

## Safety and privacy

Two safety tiers decide what a command may do:

- **Always blocked:** deleting, money, sending email or posting in public, passwords and
  security, and system changes. Email is only drafted: you press Send yourself.
- **Only after you say "allowed, allowed":** chat messages to a person, signing in without
  typing a password, ordinary settings, likes and follows, closing tabs, typing outside
  search boxes. Say it as a separate reply or inside the command.

One exception to the first tier: the optional Telegram phone link with `[telegram_link]
full_access = true`. Then a command typed in your own paired Telegram chat may also send
email, type a password into a sign-in box, and delete after a typed "allowed, allowed".
Money, public posts and system changes stay blocked. It is off unless you turn it on. See `docs/PHONE_SETUP.md`.

The second exception is **control mode** (below), which is off until you switch it on. There a
payment or a permanent delete is possible, only after you say the whole line shown in the box,
in your own saved voice. With no voice saved both are refused.

Replies show as text in the box. Jarvis does not speak and never reads messages aloud.

One housekeeping job deletes files, and it is off unless you turn it on. With `[cleanup]
enabled = true`, every few days Jarvis deletes files in your Windows Temp folder that
nothing has touched for 4 days (never links or files in use). Deleting is permanent:
there is no Recycle Bin. `.venv\Scripts\python -m jarvis.cleanup --preview` shows what
would go.

What leaves your PC:

- **Claude (Anthropic):** the words of each command, the titles of open windows and browser
  tabs and what is playing, and your memory notes. Summaries send the page text. The
  screen agent, and the "eyes" that find a play button or a video in a list, send
  screenshots of one window. "What was I watching last night" may send the titles of up
  to five past windows. The optional nightly review sends the day's failed commands.
- **ElevenLabs Scribe (optional):** the audio of each command, and of a "Hey Jarvis" the
  local check is unsure about.
- **Telegram and Sinric Pro (optional):** only if you set them up.
- **Stays local:** the wake word, the voice check, local Whisper and Parakeet, history,
  memory, habits and logs.

Your data lives in `data/` (git-ignored): memory, logs, voiceprint, learned habits, and the
audio of recent commands (`[stt] keep_audio`, up to 2 GB by default; set it to false to
stop keeping audio). `data/history.jsonl` keeps the title and program of the window in
front, the browser's address and what played, for 30 days, so "open the video I was watching"
works. It skips chats, mail, banking and payment pages, password managers and private
windows. Turn it off with `[history] enabled = false`. API keys are only read from
environment variables or your Windows user settings, and are never written to the
repository, logs or the box.

### Control mode (optional, off)

You keep talking and Jarvis works the PC: it opens, clicks, types, reads pages and moves files,
order after order, and you can add to an order or correct it while it runs.

- **Switch it on:** say "Hey Jarvis, open control mode". A card says what it does and costs. Say
  the same words again and it is on. In Nova it is also a switch on Jarvis's card (Turn on, Turn off).
  "Hey Jarvis, turn control mode off for good" switches it off again.
- **Stop it:** "terminate" stops everything at once. "Exit control mode", or holding Esc, ends it.
- **What it listens to:** while it is on you don't need "Hey Jarvis", so what is said near the PC may
  count as an order. In a call every order needs "Hey Jarvis" (`calls = "wake"`).
- **What waits for your "allowed":** sending, posting, booking, installing, deleting and changing
  settings (`[control_mode] asks = "careful"`; with `"few"` only what cannot be undone waits).
  Paying and deleting for good also need your own voice: run voice setup first. The extra
  `python -m jarvis.control_voice_setup` (ten lines) saves you most repeats.
- **What Claude gets:** your words, the names of open windows and tabs, and a page's text or
  picture when an order needs it. Passwords, codes and card numbers are blanked first. Bank and
  other private pages are never sent as pictures.
- **What it costs:** about $0.10 for 100 orders with your own Claude key (measured; long pages
  cost more). It tells you at every 50 rupees and stops asking Claude at `limit_rs` (500 rupees)
  a month. "Hey Jarvis, set the control mode limit to 300" changes it.
- **Hearing:** with an ElevenLabs key, at most $0.15 a session and $0.30 a day, then the free
  model on your PC. Without a key the free model does all of it: plain English orders work, names
  and accents come out worse, and Hindi is not understood.
- It works with the browser Jarvis uses on your PC (see `[general] browser`).

## Costs

These are estimates from the price tables in `jarvis/spend.py` and the author's own
measurements. They change when the providers change prices. Everything paid is optional
except the Claude key, unless you run fully local (below).

- **Claude Haiku 5.5:** about $0.0001 to $0.001 per command ($0.10 per million input tokens,
  $0.50 per million output tokens, cached input is cheaper). Sonnet 5.6 ($2 / $10) is used
  only for retries and the nightly review.
- **ElevenLabs Scribe v3 Live:** $0.22 per hour of audio sent, plus $0.08 an hour for name
  hints. A few seconds per command is a fraction of a cent. The free plan covers a few
  hours a month.
- **Local models:** free, but they use CPU, RAM and some graphics card memory.

Jarvis keeps its own ledger in `data/spend.jsonl`; say "how much have we spent" to see it.
It pauses a paid service and tells you if you run out of credit.

**Fully local mode:** set `[llm] backend = "local"` and `[stt] cloud = "off"`. The brain is
then a local Qwen model (it needs a model file in `models/`) and hearing is local Whisper
and Parakeet. It is free but less accurate and less tested. Summaries still need Claude.

## Requirements

- Windows 11, a microphone, Python 3.12, 3.13 or 3.14 (the author uses 3.14).
- An Anthropic API key in the environment variable `ANTHROPIC_API_KEY`.
- A browser built on Chromium: Chrome, Edge, Brave, Vivaldi or Opera (the web commands drive it; Jarvis finds
  yours by itself) and, for music, the Spotify desktop app.
- Optional keys: `ELEVENLABS_API_KEY` (better hearing), `JARVIS_TELEGRAM_TOKEN` (phone
  control), `JARVIS_SINRIC_API_KEY` (IR remote scenes).
- About 1 GB of disk for the speech and wake word models `setup_models.py` downloads.
- Optional: the local backup brain (answers only when Claude cannot). It needs an NVIDIA
  graphics card and about 3 GB more: run `setup_models.py --backup`, then set `[llm] backup
  = "on_demand"` in `config.toml`. `config.example.toml` has it `"off"`, and Jarvis turns it
  off by itself when its files are missing. `setup_models.py --remove-backup` deletes them.
- Setup takes roughly an hour, most of it downloads.

## Install and first run

```bat
python -m venv .venv
.venv\Scripts\pip install -r requirements.txt
copy config.example.toml config.toml
.venv\Scripts\python scripts\setup_models.py
```

1. Set your key once, in PowerShell:
   `[Environment]::SetEnvironmentVariable("ANTHROPIC_API_KEY", "<key>", "User")`.
   Then open a new terminal.
2. Edit `config.toml` (see Configuration). `scripts\setup_models.py` downloads the speech
   models into `models\` (add `--backup` for the backup brain and the llama.cpp server in
   `runtime\`). Re-run it any time: finished files are skipped.
3. Try it with no microphone and nothing opening:
   `.venv\Scripts\python -m jarvis --type --dry-run`. Type commands and watch the box.
4. Run it for real: `.venv\Scripts\python -m jarvis`, then say "Hey Jarvis, play some
   lofi". "Hey Jarvis, shut down" turns it off.
5. Optional voice setup: `.venv\Scripts\python -m jarvis.enroll` records your voice for the
   owner-voice check, and `.venv\Scripts\python -m jarvis.wake_train` records and trains a
   "Hey Jarvis" detector for your voice. Both show their steps in the box and refuse to run
   while Jarvis is running. After enrolling, set `[voice] enabled = true` to answer only to
   your voice.
6. Optional autostart: `.venv\Scripts\python -m jarvis.autostart task-on` starts Jarvis at
   Windows sign-in. `task-off` removes it and `status` shows it.

### If nothing happens

- Check `data\jarvis.log`: every start and every command is logged there.
- Pick your microphone: put its name (or part of it) in `[audio] device` in `config.toml`.
- Check the key: `ANTHROPIC_API_KEY` must be set for your user, and the terminal opened
  after setting it. Without it, and with no local backup brain, the box says the key is
  missing.
- No `config.toml` yet: Jarvis uses `config.example.toml` as it is until you copy it.
- Not on Windows, it stops at once with one line that says so. A Python without tkinter
  stops at start with an import error: use the python.org installer for Windows, which
  includes tkinter.
- A mistake in `config.toml` (a missing quote, say) shows in the box and in
  `data\jarvis.log`, and Jarvis does not start until it is fixed.

### Uninstall

1. Say "Hey Jarvis, shut down".
2. If you turned on autostart, remove it:
   `.venv\Scripts\python -m jarvis.autostart task-off`, then
   `.venv\Scripts\python -m jarvis.autostart off`.
3. If you installed the nightly review, remove it:
   `.venv\Scripts\python scripts\install_nightly.py --remove`.
4. Remove the keys from your user settings, in PowerShell, one line per key you set:
   `[Environment]::SetEnvironmentVariable("ANTHROPIC_API_KEY", $null, "User")`.
   The others are `ELEVENLABS_API_KEY`, `JARVIS_TELEGRAM_TOKEN` and `JARVIS_SINRIC_API_KEY`.
5. Delete the Jarvis folder. `data\` holds your memory, logs, voiceprint and command
   audio; `models\` and `runtime\` hold the downloads.

Jarvis puts back app volumes it turned down at its next start. If it was stopped in the
middle of a turned-down video and you uninstall it, raise that app in the Windows volume
mixer.

<!-- repository only -->
### The Suite (optional)

`suite/` is an installer and a small window that set up Jarvis, and optionally the
author's Second Brain and agents apps, each in its own Python environment, with sign-in
tasks and keys saved as user settings. It installs from a pack folder, not from this
repository as it is: no pack download is published yet. `suite/README.md` says how to
make a Jarvis-only pack from this repository. The manual steps above are the tested way.

<!-- end -->
## Configuration

`config.example.toml` is commented. Look at these first:

- `[general]`: `browser` (path to your browser; empty: found by itself), `search_engine`, `country_code`, `stop_word`.
- `[audio]`: `device`, a part of your microphone's name.
- `[llm]`: `backend` (`"claude"` or `"local"`) and `claude_model`.
- `[screens]`: `by_refresh`, your screens listed by refresh rate in Hz. Screen 1 is the
  first number in the list. Left empty, screens are numbered left to right.
- `[voice]`: `enabled`, the owner-voice check, after voice setup.
- `[control_mode]`: `enabled`, `asks`, `limit_rs` (what it may spend on Claude in a month).
- `[overlay]`: where the box appears and how big.
- `[commands]`: `mode = "model"` lets Claude decide every command; `"rules"` tries fixed
  phrases first.

Anything left out uses the defaults in `jarvis/config.py`. `playlists.local.json` (optional,
see `playlists.local.example.json`) holds your Spotify playlist names and how you say them.

## Optional integrations

All off unless you set them up. Jarvis works without them.

- **Telegram bot:** phone control. Needs `JARVIS_TELEGRAM_TOKEN`. See `docs/PHONE_SETUP.md`.
- **Sinric Pro IR scenes:** projector and speaker on or off ("open popcorn"). Needs
  `JARVIS_SINRIC_API_KEY` and a phone with an IR blaster. See `docs/PHONE_SETUP.md`.
- **Second Brain:** the author's separate notes app. Its voice commands do nothing without
  it (`[second_brain] enabled`).
- **Relay:** the author's model-suggestion helper. "Pause Relay" and similar need it; its desk helper is started from `relay-public\relay` next to this folder.
- **Guardian and Equity Intelligence:** the author's own sub-agents for Outlook and tasks
  and for stock news. "What's next" and "how are my stocks" need them running.
- **Everything (voidtools):** for "where is my resume pdf". See `docs/PHONE_SETUP.md`.

## Limits

- Windows 11 only. It uses Windows window, audio and UI Automation features.
- English plus Hindi names. Other languages are not supported.
- Built and tried on one setup: Brave, the Spotify desktop app, three screens, one voice. Other
  setups will hit rough edges, and parts depend on how Spotify, Netflix and other sites
  look today.
- Local speech models stop while a GPU game runs, so hearing then relies on the cloud
  service or a smaller local model.
- It can click and type on your screen. The safety tiers help, but read them first.
- No support. Use it at your own risk.
<!-- repository only -->
- Setup is by hand (above); the optional Suite installer (`suite/`) is new and not yet
  published as a download.
<!-- end -->

<!-- repository only -->
## Tests and layout

```bat
.venv\Scripts\python -m unittest discover -s tests
```

Run the tests on Windows. Some only check logic, but many touch Windows features. They use
fakes and never touch real windows, media or volume.

On Linux (macOS is untested), in a virtual environment, run
`pip install -r requirements-cloud.txt`, then `python tools/ci_linux.py`. It runs the same
tests with stand-ins for the Windows parts and fails only on a failure that is not listed
in `tests/linux_known_failures.txt`; `tests/LINUX_STATUS.md` says why each listed one needs
Windows. The public repository runs the same check on GitHub Actions for every push. The
tests run without the sound library PortAudio (`libportaudio2`). To see the box without
Windows, run `python scripts/readme_images.py --out previews`: it draws the pictures above
into `previews/`.

- `jarvis/`: the code (listener, brain, tools, safety rules, feature modules)
- `scripts/`: setup, benchmarks, simulators and training helpers
- `tests/`: the unit tests
- `docs/`: the phone setup guide and the README pictures
- `assets/`: the icon
- `tools/`: maintenance scripts
- `suite/`, `suite.json`: an optional installer that sets up Jarvis together with the
  author's other apps (see `suite/README.md`)
- `requirements-cloud.txt`: pinned packages for running the tests on Linux

<!-- end -->
## License

MIT. See `LICENSE`.
