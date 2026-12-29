# Changelog

## v0.1.9 (2026-12-29): a much smaller brain that checks its own work

- A much smaller brain: Jarvis looks at the screen, acts, looks again, and says "done" only when it sees the result.
- One "allowed" is enough when it asks before a step. Likes, follows and saves need none. After it, Jarvis can also press Submit on an ordinary form, Archive and "I agree". It still never pays, deletes, emails or posts.
- Control mode: the box shrinks to a small moving logo until you give an order or it has a question.
- Gone: the backup brain on your PC, the nightly review, and the shortcuts Jarvis used to learn from your past commands. When Claude can't be reached, Jarvis says so and does nothing. Pause, volume, timers and the other instant commands still work.
- Because Claude now reads the screen to act, an order that is not an instant command sends the text of the window in front to Claude.
- On a page: "play the second one" or "play episode 13" picks what is there, on Netflix, Prime Video, Hotstar, YouTube and Spotify. Adverts are not counted.
- A misheard app or folder name settles on what is on your PC. Half an order is asked about, not guessed. Orders said before an outage are not done after it.
- Telegram: one keyboard under each reply, built from what you really use, with Pause and Next after a song or video and timer buttons after a timer.
- The box has one look now.
- A first-time tour with pictures shows what Jarvis can do, step by step, and lists every command. "Show me the tour" opens it any time.
- First start: one card shows how to begin, and trouble with the microphone, key, credit or internet is said in plain words.
- Nova: setup is one file, `Nova-Setup.exe`, with clearer steps. Jarvis can start without a Claude key. A Windows notification tells you when a newer version is here. Updating removes the old backup brain's download (about 3 GB).
- Safety: Jarvis asks before a risky press on a page. Page watch and summaries stay away from private addresses.

## v0.1.8 (2026-12-25): more that Jarvis does by itself, and many fixes

- Windows: "shift everything to the third monitor", one window by its name, "put Excel on the left and Brave on the right". "Undo that" / "put it back" takes back the last window, screen, sound or volume change.
- Calls: "mute me" and "turn my camera off" in Teams, Zoom or Google Meet. It reads the button first and presses only when needed.
- The page in front: ask a free question about it or about a PDF, "add this to my calendar" (it only fills in the form, you press Save), "log this application" for job applications, "watch this page" to hear when it changes.
- Text you selected: "make this shorter", "fix the grammar", "make this formal", "translate this to Hindi". "Insert my intro" types a text you saved.
- Files: "move my last download to the Invoices folder", "use the Downloads folder" in a Save or Open window, "tell me when the download finishes", "save this as a PDF" in Word, Excel or PowerPoint.
- Time: reminders that repeat ("every weekday", "har din") and routines that run at a set time ("run my work setup every weekday at 9"). One missed while the PC was off is not run late.
- Video: "when this ends, close popcorn". Plain "play Netflix" carries on your last show, and "next episode" goes on from what VLC played.
- Claude: "which chats are done" and "tell me when X is done" for Claude Code chats on this PC. "Show Claude this" puts a picture of the window into the Claude app; you press Enter.
- Price alerts: "tell me if Nvidia drops below 130". It reads the Equity agent's prices, so only what that agent follows, and it never buys or sells.
- "Check this deck", "check this model" and "check promises for <company>" (a report on what a company's management said and did). The first two need Microsoft's free MarkItDown tool on the PC, which Nova does not install.
- Telegram: status, screenshots when you ask, photos and documents saved to Downloads. Sharing into Second Brain works only with Second Brain switched on (`[second_brain] enabled = true`).
- Faster and lighter: less waiting before an action, about 1 GB less memory, quicker start. Plain requests still work when Claude is down.
- Hearing: a newer free model on your PC for new installs. An install you update keeps the old one.
- Chinese, Japanese, Korean, Indian and other scripts show properly in the box.
- Control mode: moves windows between screens, opens a new tab at once, and checks that the open chat is the person you named before a message is sent. What only a page, a message or a file asks for is left out.
- Safety: web pages can no longer use the model servers on your PC, the screen agent refuses more buttons that order or pay, and a crafted PDF can no longer use up the memory.
- Many fixes: a mic that went deaf without a word, a box that froze, a command that hung and blocked "shut down", timers and reminders that did something else than asked.

## v0.1.7 (2026-12-24): control mode, and a new setup for Nova

- Control mode (`[control_mode]`, off until you switch it on): say "Hey Jarvis, open control mode" and keep talking. Jarvis opens, clicks, types, reads pages and moves files, order after order, and you can add to an order or correct it while it runs. "Terminate" stops everything at once, "exit control mode" ends it.
- The first time a card says what it does, what goes to Claude and what it costs. The same words again switch it on. "Turn control mode off for good" switches it off. Without a Claude key it says so and where to add one.
- Cost: with your own Claude key, about $3 (275 rupees) a month at 20 orders a day, half of them in control mode (measured on 28 Dec 2026; long pages cost more). It tells you at every 50 rupees and stops using Claude at `limit_rs` (500 rupees) a month. "Set the control mode limit to 300" changes that, "no limit for control mode" removes it.
- It waits for "allowed" before it sends, posts, books, installs, deletes or pays (`asks = "careful"`). Paying and deleting for good also need your own saved voice; without one they are refused, with the way to save it. In a call every order needs "Hey Jarvis" (`calls = "wake"`).
- Passwords, codes and card numbers are blanked before anything goes to Claude, also in window and tab titles. Bank pages and other private pages are never sent as pictures.
- It hears for free with the English model on your PC. With an ElevenLabs key it hears names, accents and Hindi better, up to a set amount a session and a day.
- Any browser built on Chromium: Jarvis finds your Chrome, Edge, Brave, Vivaldi or Opera by itself (`[general] browser = ""`). When a browser shows a notice over the page, Jarvis reads the page and says that the notice is there; a page that comes late is asked for again for a short time.
- Nova: control mode is a switch on Jarvis's card (Turn on, Turn off). It shows the real state, also when you switched it by voice (`config_key` in `suite.json`). The To do step "Your voice for payments" shows only while control mode is on (`option` in an `after_install` step).
- Nova setup: the Claude key is asked once for all apps. What is needed stands on top, the rest is folded under "Optional, can be set up later". The browser is asked for only when the PC has none.
- Nova setup: every way an install can end now says what happened and what to do, with a code (NOVA-10 to NOVA-36), "Copy the details" and "Open the log". The log holds no key, PIN, account name or PC name. A long step shows its minutes.
- Nova setup: a closed or stopped install goes on where it stopped ("Go on with the install").
- Nova setup, fixed: "The install stopped" at the very end of an install that was in fact finished. The install's last line held an empty name, and Windows PowerShell 5.1 cannot read such a line, so the window never heard that all was done. An install with no extra ticked could also stop before it began, because Windows PowerShell 5.1 drops an empty argument. Both are mended, and a test now reads every line of the install as strictly as Windows does.
- Nova setup: plainer words on every page, and a line that explains what a key is.
- The backup brain is off on a new install (`[llm] backup = "off"`) and is an extra you may add.
- `[llm] claude_fallback_url`: an optional second route when a network blocks api.anthropic.com.
- `[timing]` (on): when each part of a command happened, numbers only, in `data/timing.jsonl`. `[realtime]`: faster ways through a command, all off.
- Fixes: reminders at the edges of a day, a week or a month get the right day; a player command misheard in a known way does the right thing; a screen task that did not get there is logged as failed; a cut-off answer of Claude never runs half.
- Known: an Excel formula that asks whether a cell is empty waits for "allowed" in control mode. It still works.

## v0.1.6 (2026-12-04): answers to Jarvis's own questions

- Follow-up answers (`[followup] enabled`, on): a short answer to a question Jarvis asked ("Which app should be your default for email?" / "Outlook.") is read together with the request it answers and decided like a fresh request, with every safety check. `enabled = false` turns it off.
- A reply close to one of the choices Jarvis listed, but not written the same way (spaces, hyphens, spelled-out letters, "the second one"), is matched to that choice for free. Two choices that both fit, or two hearings that name different ones, mean the question is asked again. Only when nothing fits clearly does the reply go to Claude Haiku with the question and the numbered choices (about $0.00003 a call); its answer counts only as one option number. `[followup] ai_pick = false` keeps the free match only. Wi-Fi keeps its own match.
- Repair by sound (`[nearcmd] enabled`, on): when both hearings of a short command sound like a phrase you have used cleanly twice or more, the phrase is decided by the free local lanes, never by a guess about what to do. Words that decide the meaning (numbers, on / off, play / pause...) must be heard exactly. `enabled = false` turns it off.
- The ask gate (`[askgate]`) stays off; with `shadow = true` it only notes in the command log what it would have ignored. `scripts/askgate_week.py` prints a week's verdict as numbers.
- Projector and speaker scenes (`[phoneir] speaker_check`, on): "popcorn" and "jukebox" check that the speaker really shows up as a Windows sound device (waits up to 20 s). A toggle code is never sent twice; a speaker name Windows does not know is said plainly.
- The speed test loads on a plain install (it used a library the Anthropic SDK no longer installs).
- Maintainer tool: `tools/publish_public.py` reports a public-repo lookup it could not make instead of treating it as "no repo", and scans release files inside archives by their contents.

## v0.1.5 (2026-12-03): tests pass on a freshly started machine

- Tests no longer depend on how long the machine has been running. Two tests failed on a machine started under two minutes ago, which is why the Linux run on GitHub was red. The app itself was not affected.
- `python -m unittest tests.<name>` finds the shared test helpers on Windows too.
- Voice setup closes the voiceprint file after reading it.
- The ask gate (a trial setting, off by default) never ignores a blocked request: it goes on to the normal refusal.

## v0.1.4 (2026-12-03): usable from a fresh clone

- First run: with no `config.toml` yet, Jarvis uses `config.example.toml` (the Claude brain, no private links), not the author's own defaults.
- Safer defaults in `config.example.toml`: `[telegram_link] full_access = false`, and the Temp-folder cleanup (`[cleanup]`) is off unless you turn it on.
- A start that fails says why in the box and in `data/jarvis.log` (a mistake in `config.toml`, a damaged data file). A cut-off `data/apps.json` no longer stops every later start.
- With no `ANTHROPIC_API_KEY` and no working backup brain, the box says the key is missing instead of "Something went wrong".
- `python -m jarvis` off Windows prints one clear line instead of a traceback.
- `--dry-run` decides with the feature modules (timers, the commands page, the clock, scroll, summaries) but starts none of their threads.
- The commands page's first ten commands all work on a new install.
- README: a moving demo and an even screenshot (`scripts/readme_images.py`), the glossary first, the venv Python in every step, a full list of what leaves the PC, the local history file, uninstall steps, and how to run the tests on Linux.
- Phone guide: the step that turns the projector and speaker link on, and what `full_access = true` allows.
- Playlist names are no longer in the code: yours go in `playlists.local.json` (see `playlists.local.example.json`).
- `requirements.txt` pins the versions the author runs (three Windows-only packages are still open) and installs on Linux too.
- Tests run on Linux in GitHub Actions: `tools/ci_linux.py` allows the Windows-only failures in `tests/linux_known_failures.txt`, runs a new failure once more on its own, and fails on any other. The run also scans for secrets.
- Made-up keys in the tests are built at run time, so secret scanners find nothing.
- `scripts/preview_island.py` runs on Linux and macOS.
- Release notes come from this file.
- Suite installer: runs every Suite command from the install folder (it stopped at the first one before), finds
  Python as the signed-in person before Windows asks for permission, also finds Python 3.14 through `py -3`, and
  skips Python from the Microsoft Store.
- Suite: a copy of this repository is not a Suite pack; the installer and `python -m suite parts` now say so and
  say how to make a pack, instead of showing an empty list. `suite/README.md` shows how to make a Jarvis-only pack
  from this repository; no pack download is published yet.
- Suite: Jarvis gets its `config.toml` from `config.example.toml` on install, so it thinks with Claude as the README
  says. Setup steps are tracked by their words, so a step a later version adds runs on update.
- Suite: apps start at sign-in at normal priority. A sign-in task is registered again only when it changed.
- Suite: `python -m suite remove` stops the apps and deletes the Suite's own sign-in tasks.
- Suite: an app unticked in a later install is stopped and no longer starts at sign-in.
- Safety: a chat message's own words no longer hide a delete or money word in a screen goal; "not allowed allowed"
  inside a command is not an OK; spoken screen goals get the same money check as typed ones; emptying the recycle bin
  and a factory reset count as hard; bank, broker and payment sites are blocked for the screen agent by their address
  (a trailing dot or `view-source:` no longer gets past it); hidden or look-alike characters no longer hide a word.
- "Play Terminator 2" plays the film: "terminator" inside a play, watch or search request is a title, not the stop word.
- Telegram: `full_access` is off when `config.toml` has no `[telegram_link]` section.
- A data file of the wrong shape (timers, routines, the Guardian's state, the spend ledger, a log line) no longer stops
  a feature; one broken character no longer stops memory saves.
- Suite: a release candidate is not newer than its release; a half-made venv is made again; key names that would
  redirect traffic (proxies, CA files, pip settings, base URLs) are refused; linked folders in a pack are skipped.
- Suite: "My agent website" hands over to the agents' own deploy tool.
- Suite: an update without a PIN finds each app in its release by the app's id, checks the release before copying,
  and says plainly when a file is in use. Without a repository to update from, the window says how to update by hand.
- Suite: two Suite commands at once no longer break `data/install.json`; output with characters outside the Windows
  code page no longer stops the window.
- Suite window: Start, Stop and Fix work from a folder whose name has an apostrophe; agent buttons show only when the
  agents are installed; the refresh every 8 seconds no longer stalls the window.
- Suite with a PIN: the hourly access check runs (its command was refused before), also two minutes after sign-in;
  sign-in goes through the access check, so a cancelled invite keeps the apps off.
- With no `config.toml`, the box says Jarvis is using `config.example.toml` (it was silent).
- `scripts/setup_models.py --help`; it lists what it will download, with sizes, and asks first when run in a
  terminal (`--yes` skips the question).
- README: says Windows 11 only and the version at the top, and what the Suite is.
- Tests and comments use made-up folder names.

## v0.1.3 (2026-12-02): friend Suite and a clean stop

- New `suite/` folder: the friend Suite installer and app, so Jarvis can be installed and managed alongside other parts, with an add-agent step, signed update packs and a Windows account setup. Docs in `suite/README.md`, tests in `tests/test_suite_*.py`.
- Jarvis can now be stopped cleanly from outside. It listens for a Windows named event, `Local\JarvisStop`; when something sets it, Jarvis shuts down the same way as the voice command "shut down" (volumes restored, helper servers stopped) instead of being killed.
- Tests added for the Suite and the stop event.

## v0.1.2 (2026-12-02): tests on Linux

- `tests/_linux_shim.py` stands in for the Windows-only parts, so the tests also run on Linux. `tests/LINUX_STATUS.md` lists the test files that still need Windows and why.
- Test fixtures use made-up names only.

## v0.1.0 (2026-12-02): first public version

- Voice control of a Windows 11 PC: "Hey Jarvis" wake word, speech to text (ElevenLabs Scribe, local Whisper and Parakeet), and a small on-screen box.
- Claude (Haiku) decides each command; fixed rules and habits answer common ones without an AI call; a local Qwen model is the backup brain.
- Actions for Spotify, YouTube, Netflix, Prime Video, JioHotstar, Apple TV, Brave tabs, windows and screens, volume, timers, routines, summaries and files.
- Two safety tiers: some things are always blocked, some need "allowed, allowed".
- Optional Telegram phone control (buttons and voice notes) and Sinric Pro IR scenes.
- Learning from use: habits, taught rules, optional nightly review, wake-word and phrase training.
- A screen agent for jobs with no fixed action.
- Setup guide in `docs/PHONE_SETUP.md`, tests in `tests/`, helper scripts in `scripts/`.
