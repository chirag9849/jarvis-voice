# The Suite

The Suite is one installer and one window for three apps that run on your own Windows PC:

- **Jarvis**: a voice assistant. Say "Hey Jarvis" to play music, open pages, move windows and set timers.
- **Second Brain**: a notes assistant that sits beside your work and remembers what you read.
- **The agents**: small helpers that watch your mail, tasks and stocks and report to your own website.

You tick the apps you want. The installer sets each one up in its own Python environment (a separate folder of
Python packages, so the apps never clash). The window shows what is running and lets you start, stop and update each
app.

You do not need the Suite to use Jarvis alone. The README at the top of this repository explains how to run Jarvis
from its own folder.

## Get it

The Suite installs from a pack: a folder named `SuitePack` with a `suite` folder and one folder per app inside it. A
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

The last line should list `jarvis`. Then run `suite\Install-Suite.cmd` from the `SuitePack` folder and tick Jarvis.
Second Brain and the agents come from their own repositories; put each in its own folder next to `jarvis` (any name;
the installer reads the `suite.json` in each). This way of installing has been checked on Linux only (the folder
check above), not yet run end to end on Windows.

## What you need

- Windows 11 and an internet connection.
- Python 3.12 or newer from python.org. The installer looks for it and offers to install Python 3.12 if it finds
  none. Python from the Microsoft Store is not used: Windows hides the files it makes from other programs.
- Your own API keys. Most apps think with Claude and need an Anthropic key (console.anthropic.com). Other keys are
  optional. The installer says which key each app wants and what it is for. You pay for your own keys.
- Disk space and time. Jarvis alone downloads 5 to 8 GB of speech and language models, and the first install takes
  about an hour, most of it downloads. Each app's own README (in the `jarvis`, `second-brain` and `agents` folders of
  the pack) lists what it needs.

## Install

1. Right-click `SuitePack-windows.zip` and choose **Extract All**.
2. Open the new folder, then the `SuitePack` folder inside it, then the `suite` folder. Double-click
   `Install-Suite.cmd`. If Windows says it protected your PC, choose **More info**, then **Run anyway**.
3. Windows asks once whether the installer may make changes. Choose **Yes**. The installer needs this to make the
   tasks that start the apps when you sign in.
4. Tick the apps you want and press **Install**.
5. Paste each key when asked and press Enter. Nothing shows while you paste: that is normal. Press Enter without a key
   to skip an optional one. A skipped key can be added later in the window.
6. Wait for the last line. The first run downloads Python packages and models.
7. Open **Suite** from your desktop or Start menu.

The apps are installed in `%LOCALAPPDATA%\Suite` (on most PCs, `C:\Users\<you>\AppData\Local\Suite`). Keys are saved
as user settings on your PC (user environment variables). They are never shown, never written into a file by the
installer and never sent anywhere except to the service they belong to.

## The window

- **Your apps.** Each app shows running, stopped or needs attention. Start and Stop are buttons.
- **Setup checks.** Anything not finished shows NOT YET with a Fix button. A missing key is added here too.
- **Update.** Looks for a newer version and shows it next to the button.
- **My agent website.** Puts your own copy of the agents site on your own Cloudflare account. Your browser opens so
  you can sign in. You choose a name and a password. Nothing goes to anyone else's account. Shown only when the agents
  are installed.
- **Add an agent.** Makes a new agent from the template and shows it in the window. Shown only when the agents are
  installed.

## Updates

- **Public download:** download the newest `SuitePack-windows.zip`, extract it and run `Install-Suite.cmd` again.
  Tick the same apps: an app you untick is stopped and no longer starts at sign-in (its files stay). Your keys,
  settings and data are kept, and keys that are already saved are not asked again. An app whose `suite.json` names
  its public GitHub repository can also update from that repository's newest release with **Update** in the window.
- **From a friend:** press **Update** in the window. The newest pack comes from the invite service and is checked
  against a signature before anything is installed. No new PIN is needed.

## Remove it

1. Open PowerShell with **Run as administrator** and go to the install folder:
   `cd $env:LOCALAPPDATA\Suite` (in an administrator window under another account, use the full path from above).
2. Run `py -m suite remove` (or `python -m suite remove`). It stops the apps and deletes only the tasks and the two
   `Suite` shortcuts (desktop and Start menu) the Suite made. It then lists what is left.
3. Delete the `Suite` folder. This also deletes the apps' own data, such as Jarvis's memory and logs.
4. Your keys stay as user settings, because other programs may use them. The remove command names them and shows the
   one line that deletes a key.

## Try it without changing anything

A trial install sets everything up in its own folder and starts nothing. Use it on a PC that already runs some of
these apps, or to see what the installer does. Open a normal (not elevated) command prompt in the `suite` folder of
the unzipped pack and run:

    Install-Suite-Trial.cmd -Select jarvis,second-brain

- That launcher can only make a trial: it adds `-Trial -NoKeys -SkipSetup` itself and refuses an elevated window.
- Files go to `%LOCALAPPDATA%\SuiteTrial` (or the folder after `-Target`), never to the `Suite` folder.
- Its tasks are called `Suite Trial - <app>` and are made switched off, so they never run by themselves.
- No key is asked for or saved, no PIN is used, and no app is started, stopped or looked at while it runs.
- The apps' own Python packages and setup steps (for Jarvis, the model downloads) are left out.
- The shortcuts are called `Suite Trial`.
- In the trial window, Update, My agent website and Add an agent are hidden, and the commands refuse in a trial.
- `py -m suite remove` in that folder deletes exactly the tasks and shortcuts the trial made. Then delete the folder.

A normal install (`Install-Suite.cmd`) stops before it copies anything when a chosen app already runs on this PC or
has a sign-in task this install did not make (another copy of the same app, such as Jarvis's own "Jarvis at sign-in"
task). It says so in one line and points to the trial launcher. It also never overwrites a task it did not make.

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
- `at_sign_in` makes a Task Scheduler task that starts the app when you sign in.
- An app whose `platforms` does not include this PC is shown but cannot be ticked.
- `source` lets the app update from its repository's releases. It may also be the repository's address,
  `"https://github.com/owner/repo"`.

`suite/contract.py` checks every field and says plainly what is wrong.

You can run everything from a console too, in the install folder:

    python -m suite parts
    python -m suite plan
    python -m suite status
    python -m suite checks
    python -m suite add-agent my-agent "My agent"      (runs the agents' own tool, suitekit, when it is installed)
    python -m suite site --plan                         (lists the agents' own website steps and runs none)
    python -m suite remove

## If a friend sent you a PIN

Your download has two extra files in the `suite` folder. They switch on friend mode.

- The installer asks for your 8-character PIN once (like `ABCD-2345`; small letters and the hyphen are fine). The PIN ties the Suite to this one PC.
- Once an hour, and two minutes after you sign in, the Suite checks that your access is still allowed. It sends only
  your invite id, a scrambled ID of this PC and a random number.
- The person who invited you can switch your access off. The apps then stop, do not start at sign-in, and the window
  says why.
- If the Suite cannot check for 3 days, for example with no internet, it switches off until it can. It starts the apps
  again by itself once a check gets through.
- Updates come from the same service and are checked against a signature before anything is installed.

Without those two files there is no PIN, no hourly check and no switch-off.
