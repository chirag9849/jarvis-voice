# Nova

Nova is one installer and one window for three apps that run on your own Windows PC:

- **Jarvis**: a voice assistant. Say "Hey Jarvis" to play music, open pages, move windows and set timers.
- **Second Brain**: a notes assistant that sits beside your work and remembers what you read.
- **The agents**: small helpers that watch your mail, tasks and stocks and report to your own website.

You tick the apps you want. The installer sets each one up in its own Python environment (a separate folder of
Python packages, so the apps never clash). The window shows what is running and lets you start, stop and update each
app.

<!-- repository only -->
You do not need Nova to use Jarvis alone. The README at the top of this repository explains how to run Jarvis
from its own folder.

## Get it

Nova installs from a pack: a folder named `SuitePack` with a `suite` folder and one folder per app inside it. A
copy of this repository is not a pack, so the installer finds nothing to install in it and says so.

- **Public download:** not published yet. When it is, it will be `SuitePack-windows.zip` on the Releases page of
  this repository. Until then, make a pack yourself (below), or run Jarvis on its own with the README at the top of
  this repository.
- **From a friend with a PIN:** the download page they sent you. See "If a friend sent you a PIN" below.

### Make a pack from this repository (Jarvis only)

In PowerShell, from the folder that holds your copy of this repository (named `jarvis-voice` here):

    mkdir SuitePack
    Copy-Item -Recurse jarvis-voice SuitePack\jarvis
    Copy-Item -Recurse jarvis-voice\suite SuitePack\suite
    '{"version": "00000000.000000", "label": "0.0", "platform": "windows", "mode": "open"}' | Set-Content SuitePack\pack_version.json
    cd SuitePack
    py -m suite parts

The last line should list `jarvis`. Then run `suite\Install-Nova.cmd` from the `SuitePack` folder and tick Jarvis.
Second Brain and the agents come from their own repositories; put each in its own folder next to `jarvis` (any name;
the installer reads the `suite.json` in each). This way of installing has been checked on Linux only (the folder
check above), not yet run end to end on Windows.

<!-- end -->
## What you need

- Windows 11 and an internet connection.
- Python 3.12, 3.13 or 3.14 (64-bit) from python.org. The installer looks for it and offers to install Python 3.12 if it finds
  none, for you only and without an administrator: with Windows' own installer (winget), or, when a PC has none or it fails,
  with Python's installer from python.org, which runs only when the Python Software Foundation signed it. Python from
  the Microsoft Store is not used: Windows hides the files it makes from other programs.
- Your own Claude API key (console.anthropic.com, paid by use). One key covers every app. Second Brain and
  Equity Intelligence cannot run without it, and Jarvis then only does simple orders; the Orchestrator and the Outlook and Tasks Guardian work without it and
  do more with it. All other keys are optional: you can set them up later.
- Disk space and time. Jarvis alone downloads about 1 GB of speech and wake word models plus its Python packages,
  and the first install takes a while, most of it downloads. The optional backup brain adds about 3 GB. Each app's own README (in the `jarvis`, `second-brain` and `agents` folders of
  the pack) lists what it needs.

## Install

1. Right-click the zip you downloaded and choose **Extract All**.
2. Open the new folder, then the `SuitePack` folder inside it, then the `suite` folder. Double-click
   `Install-Nova.cmd` (Windows may show it as `Install-Nova`). If Windows warns, choose **Run**, or **More info**,
   then **Run anyway**.
3. One window, called Nova, opens. If Python is missing, it first offers to install it.
4. **Choose your apps.** Each app has its picture, one line about it and a tick. An app that needs another one ticks
   that one too and says so.
5. **Your keys.** What an app cannot run without is on top, under **Needed**. The Claude key is asked once and saved for
   every app that uses it. Everything else is folded under **Optional**: you can set it up later (open Nova, then
   **Change keys**). Each row says what it is for and has a **Get one** link and a **Test** button. A friend copy asks
   for its PIN on this page. **Install** stays off until everything under Needed is filled and tested.
6. **Installing.** One row per app with its steps in plain words. Windows asks once for permission when an app starts
   at sign-in (the window says so on the page before). If one app fails, the others carry on, and that app has a
   **Retry** button.
7. **All set.** Leave **Start ... now** ticked and press **Open Nova**: the apps start, and the dashboard shows
   them running or says why one does not. Then do the **To do** steps. Jarvis and the agents that start at sign-in also
   start the next time you sign in; Second Brain starts when you press Start. Next time, open **Nova** from your
   desktop or Start menu.

**Over an earlier or unfinished install:** download the newest zip, extract it to a new folder and run its
`Install-Nova.cmd`. Do not delete anything first. Saved keys and your data are kept (leave a saved key's box
empty). A friend copy asks for the PIN only if it is not activated on this PC, or could not check for 3 days.

The apps are installed in `%LOCALAPPDATA%\Suite` (on most PCs, `C:\Users\<you>\AppData\Local\Suite`). Keys are saved
as user settings on your PC (user environment variables). They are never shown, never written into a file by the
installer and never sent anywhere except to the service they belong to (the Test button asks that service once).

The console installer still works for scripts and updates: `Install-Nova.cmd -Select jarvis,second-brain` (any
argument keeps the console).

## The window

- **Your apps.** One card per app with its picture: Running, Stopped, Needs attention or Not installed, and why.
  Start, Stop, Open (when the app has a page) and Remove are buttons. It looks again every few seconds.
- **To do.** Shown first, numbered, because it is what to do right after the install. For Jarvis: step 1, **Set up
  your voice** (read a few lines aloud, about five minutes), then step 2, **Train your Hey Jarvis** (you say "Hey
  Jarvis" 50 times and 12 ordinary sentences; it trains on your own PC in about ten minutes, with no account and no
  graphics card). Do the voice step first: the wake word training uses the voice recordings too. **Do it** runs the
  step (the app is closed while it runs and started again); it shows as done afterwards.
- **Add-ons (options).** An app can offer a part you may leave out. Jarvis offers the **Backup brain**: a local model
  that answers only when Claude cannot (no internet, out of credit). It needs an NVIDIA graphics card and about 3 GB.
  On the choose page it is one unticked tick under Jarvis, shown only on a PC with an NVIDIA card. On the dashboard
  Jarvis's card has an **Add** or **Remove** button for it (Remove asks first; the app is closed for a moment and
  started again). Without it Jarvis runs with `[llm] backup = "off"` and never looks for the model. An update never
  adds or removes it. From a console: `py -m suite option jarvis backup_brain add` (or `remove`; `--plan` shows what
  it would do; `--json` for scripts).
- **Control mode** (under Jarvis, off until you turn it on; optional, can be set up later): say "Hey Jarvis, open control
  mode" and keep telling Jarvis what to do while it clicks, types and opens things; "exit control mode" ends it. The first
  time a card says what it does and costs with your Claude key. It is one unticked tick on the choose page, and **Turn on** /
  **Turn off** on Jarvis's card. Saying the words twice turns it on too, and the card shows it. From a console:
  `py -m suite option jarvis control_mode add` (or `remove`). The To do step **Your voice for payments** belongs to it:
  it shows only while control mode is on, and comes after **Set up your voice**.
- **Add apps** and **Change keys** open the install pages again.
- **Setup checks.** Anything not finished shows NOT YET with a Fix button.
- **Update.** Looks for a newer version and shows it next to the button.
- **My agent website.** Puts your own copy of the agents site on your own Cloudflare account. Your browser opens so
  you can sign in. You choose a name and a password. Nothing goes to anyone else's account. Shown only when the agents
  are installed.
- **Add an agent.** Makes a new agent from the template and shows it in the window. Shown only when the agents are
  installed.

## If an install stops

The window says what happened, at which step, a code (NOVA-10 to NOVA-36) and what to do next, with three buttons:
**Try again** (goes on where it stopped), **Copy the details** and **Open the log**. The log is one file,
`%TEMP%\Nova\install-log.txt`. Keys, PINs, your account name and your PC's name are taken out before a line is
written. A step that takes long shows its minutes, so a slow download does not look stopped. When Windows asks for
permission and you see no question, look for a flashing shield on the taskbar. When it stopped half way (NOVA-15 and
NOVA-16) the window first says only that nothing is lost and to try again; from the second time on it also says what
to look at, and shows **Copy the details**.

**Open Nova** then shows the apps you chose, how far each one got, and **Go on with the install**.
Your choices and saved keys are kept, also after the window was closed: open **Nova** from the desktop, or run
`Install-Nova.cmd` again (the same apps are ticked).

<!-- open pack only -->
## For app makers: options in suite.json

    "options": [{"id": "backup_brain", "label": "Backup brain", "about": "one plain line", "size_mb": 3000,
                 "default": false, "show_if": "nvidia",
                 "add": [["python", "scripts/setup_models.py", "--backup"]],
                 "remove": [["python", "scripts/setup_models.py", "--remove-backup"]]}]

`add` and `remove` are lists of commands run in the app's folder ("python" is its own environment). `show_if`
("nvidia") hides the tick on a PC without that card (read through the World: one hidden PowerShell call, then
`nvidia-smi`). The choice is saved in `data/install.json` (`parts.<id>.options`). The window knows nothing about
Jarvis: it draws whatever the options say.

<!-- end -->
## Updates

<!-- open pack only -->
- **Public download:** download the newest `SuitePack-windows.zip`, extract it and run `Install-Nova.cmd` again.
  Tick the same apps: an app you untick is stopped and no longer starts at sign-in (its files stay). Your keys,
  settings and data are kept, and keys that are already saved are not asked again. An app whose `suite.json` names
  its public GitHub repository can also update from that repository's newest release with **Update** in the window.
<!-- end -->
- **From a friend:** press **Update** in the window. The newest pack comes from the invite service and is checked
  against a signature before anything is installed. No new PIN is needed.

## Remove it

- **One app:** press **Remove** on its card. The window lists what goes first: the app is stopped, its sign-in task,
  shortcut, Python environment and folder are deleted, and its keys only when no other installed app uses them.
- **Everything:** Windows Settings, **Apps**, **Nova**, **Uninstall** (or **Remove Nova** at the bottom
  of the window). It asks once, then removes the apps, tasks, shortcuts, the keys Nova saved (a key you had
  before Nova stays) and the `Suite` folder with its data.
- Removing a sign-in task needs Windows' permission once. Nothing else does.
- From a console: `py -m suite remove <app>` or `py -m suite remove-all` in the install folder.

<!-- open pack only -->
## Try it without changing anything

A trial install sets everything up in its own folder and starts nothing. Use it on a PC that already runs some of
these apps, or to see what the installer does. Open a normal (not elevated) command prompt in the `suite` folder of
the unzipped pack and run:

    Install-Nova-Trial.cmd -Select jarvis,second-brain

- That launcher can only make a trial: it adds `-Trial -NoKeys -SkipSetup` itself and refuses an elevated window.
- Files go to `%LOCALAPPDATA%\SuiteTrial` (or the folder after `-Target`), never to the `Suite` folder.
- Its tasks are called `Suite Trial - <app>` and are made switched off, so they never run by themselves.
- No use counts are ever sent from it.
- No key is asked for or saved, no PIN is used, and no app is started, stopped or looked at while it runs.
- The apps' own Python packages and setup steps (for Jarvis, the model downloads) are left out.
- The shortcuts are called `Nova Trial`.
- In the trial window, Update, My agent website and Add an agent are hidden, and the commands refuse in a trial.
- `py -m suite remove` in that folder deletes exactly the tasks and shortcuts the trial made. Then delete the folder.

<!-- end -->
## If you already have one of these apps

A normal install (`Install-Nova.cmd`) stops before it copies anything when a chosen app already runs on this PC or
has a sign-in task this install did not make (another copy of the same app, such as Jarvis's own "Jarvis at sign-in"
task). It says so in one line and what to do next. It also never overwrites a task it did not make.

<!-- open pack only -->
## For people who build apps

Every app is a folder with a `suite.json`. The installer and window read only that file. A small example:

    {"id": "my-agent", "title": "My agent", "about": "One plain line about it.",
     "python": "3.12", "requirements": "requirements.txt",
     "setup": [["python", "tools/fetch_models.py"]],
     "start": ["pythonw", "agent.py"],
     "stop": {"kind": "port", "value": "8799/stop"},
     "running": {"kind": "port", "value": "8799"},
     "keys": [{"env": "ANTHROPIC_API_KEY", "need": "required", "why": "It thinks with Claude."}],
     "at_sign_in": true, "default_on": true, "needs": [], "platforms": ["windows"],
     "source": {"github": "owner/repo"}}

- `id`, `title`, `about`, `start`, `running` and `platforms` are required. The rest is optional.
- `python` and `pythonw` at the start of a command mean the app's own Python environment.
- `setup` steps run once each. A step is known by its words, so a step a later version adds runs on the next update.
- `stop` is an `event` (a Windows named event), a `port` (a POST to `127.0.0.1`) or a `command`. `running` is a
  `mutex` (a Windows named mutex), a `port` or a `process` name.
- `keys` become user environment variables. `need` is `required` or `optional`.
- `without_keys`: one sentence on what the app can still do without its required keys. Nova then starts it without them
  and shows the sentence on its card; the key still shows as NOT YET. Without this field the app is not started.
- `at_sign_in` makes a Task Scheduler task that starts the app when you sign in.
- An app whose `platforms` does not include this PC is shown but cannot be ticked.
- `source` lets the app update from its repository's releases. It may also be the repository's address,
  `"https://github.com/owner/repo"`.
- `icon`: a `.ico` file in the app's folder. Without one, the window draws a letter tile.
- `page`: the app's own page, `http://127.0.0.1:<port>/...`; the window's **Open** button opens it.
- A key may also have `name` (plain words), `get_url` (an `https://` page where you get one) and `test`
  (`anthropic`, `elevenlabs` or `telegram`: the window's Test button asks that service once).
- A key may have `"shared": "claude"`: the one Claude key all apps use. The person types it once, and Nova saves it under
  each app's own `env`; `name`, `get_url` and `test` are then filled in. A key named `ANTHROPIC_API_KEY` is shared
  without saying so. An app that already has a different key of its own keeps it.
- `inputs`: details that are not keys, saved as user settings the same way:
  `{"env": "MY_FOLDER", "label": "Your folder", "kind": "folder", "need": "optional", "why": "...", "default": ""}`.
  `kind` is `file`, `folder`, `text` or `choice` (with `choices`). With `"find": "browser"` (a `file`) the app finds the
  browser by itself, and Nova asks only when this PC has no browser built on Chromium.
- `after_install`: steps for the To do list,
  `{"id": "voice", "label": "Set up your voice", "run": ["python", "-m", "x"], "done": "data/file", "stop_first": true}`.
  `done` is a file that exists once the step is finished; `stop_first` stops the app while the step runs;
  `"option": "control_mode"` (the id of one of the part's own options) shows the step only while that option is on.

`suite/contract.py` checks every field and says plainly what is wrong.

You can run everything from a console too, in the install folder:

    python -m suite parts
    python -m suite plan
    python -m suite status
    python -m suite checks
    python -m suite add-agent my-agent "My agent"      (runs the agents' own tool, suitekit, when it is installed)
    python -m suite site --plan                         (lists the agents' own website steps and runs none)
    python -m suite remove

<!-- end -->
## If a friend sent you a PIN

Your download has two extra files in the `suite` folder. They switch on friend mode.

- The installer asks for your 8-character PIN once (like `ABCD-2345`; small letters and the hyphen are fine). The PIN ties Nova to this one PC.
- Once an hour, and two minutes after you sign in, Nova checks that your access is still allowed. It sends only
  your invite id, a scrambled ID of this PC and a random number.
- The person who invited you can switch your access off. The apps then stop, do not start at sign-in, and the window
  says why.
- If Nova cannot check for 3 days, for example with no internet, it switches off until it can. It starts the apps
  again by itself once a check gets through.
- Updates come from the same service and are checked against a signature before anything is installed.
- After a check that gets through, Nova also sends daily use counts for the last 14 days, so the person who
  invited you can see which apps get used. Numbers only, per app and day: Jarvis commands (done, failed, ignored),
  Second Brain looks, cards, saved notes and used suggestions, and the agents' events, pings and acks. Never what you
  said or typed, no titles, no file names, nothing from before your PIN. Relay is not counted here (it has its own
  setting). The same counts are sent at most once a day unless they change.
  `python -m suite usage` shows exactly what would be sent; `python -m suite usage off` stops it (`on` starts it again).
  In the Nova window: **Show the counts** and **Turn off** / **Turn on**, below Setup checks.

Without those two files there is no PIN, no hourly check, no use counts and no switch-off.
