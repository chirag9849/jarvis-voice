# Optional setup: Telegram, projector / speaker, file search

All of this is optional. Jarvis does nothing with these until you finish the steps.
Each part works alone.

## 1. Telegram (send Jarvis commands from your phone)

1. In Telegram, open **@BotFather** and send `/newbot`. Pick a name and a user name.
2. BotFather replies with a token (two parts joined by a colon, like `123456789:AAH4kq7`, only longer). Copy it. Keep it
   private: anyone with it controls the bot.
3. On the PC, open PowerShell and run this line, with your token in place of `<token>`:

   ```
   [Environment]::SetEnvironmentVariable("JARVIS_TELEGRAM_TOKEN", "<token>", "User")
   ```

4. Restart Jarvis ("Hey Jarvis, shut down", then start it again).
5. Say "Hey Jarvis, pair my Telegram". The box shows a 6-digit code.
6. Within 5 minutes, open your new bot in Telegram, press Start and send that code.
   The box says "Telegram is paired."

From then on, only your chat is answered. You can type anything you'd say to Jarvis
("play Spotify", "open YouTube and play lofi", "set a timer", "brief me", "lock the PC").
How much the phone may do is set by `[telegram_link] full_access` in `config.toml`:

- `false` (the default, also when `config.toml` has no `[telegram_link]` section): ordinary commands only. No screen agent, no
  dictation, nothing that needs "allowed, allowed", no deleting, no email, no PC shutdown.
- `true` (set it yourself, only if you need it): the phone can
  run almost everything the PC can, including the screen agent. It may also send email
  (a draft's Send, replies and forwards), type your password or sign-in code into its own
  box (the text is kept out of logs, the box and the reply), and delete after it asks and
  you type "allowed, allowed" within 2 minutes. A shutdown or restart of the PC is asked
  first the same way.

`[telegram_link] unrestricted = true` (off by default, needs `full_access = true`) takes the
limits off for what you **type** in the chat: no refusal and no "allowed, allowed" for anything
your words ask for, passwords, payments, posts, calls, deletes and a PC shutdown too. Voice
notes and tap buttons keep the rules here.

Never from the phone, either way (unless `unrestricted` is on): money (payments, cards, UPI, bank details), changing or
showing a password, security settings, public posts, chat admin and calls, system
changes, account deletion and uninstalling. Anyone signed in to your Telegram account can
use the phone link, so keep that account locked down.

"Hey Jarvis, unpair Telegram" ends it.

## 2. Projector and speaker ("Hey Jarvis, open popcorn")

This needs an Android phone with an IR blaster and an app on it that listens to Sinric Pro
and fires the blaster when a device called Projector, Speaker or Cinema is turned on. The
author's own app for this is not part of this repository, so you have to supply one
(any app or setup that reacts to Sinric Pro devices will do). Jarvis turns the devices on
through Sinric Pro, so it works with the phone locked. Keep the phone in the room with its
IR end pointing at the projector and speaker.

1. Open https://portal.sinric.pro and sign in with the account your IR app uses.
2. Go to **Credentials**, then **New API Key** (https://portal.sinric.pro/credential/new/apikey).
   Give it a name like "Jarvis" and copy the key. Keep it private: it can switch your
   devices.
3. On the PC, open PowerShell (a normal one, not "as administrator") and run this, with
   your key in place of `<key>`:

   ```
   [Environment]::SetEnvironmentVariable("JARVIS_SINRIC_API_KEY", "<key>", "User")
   ```

4. Turn the link on: in `config.toml`, set `enabled = true` under `[phoneir]`
   (`config.example.toml` has it off). Then restart Jarvis ("Hey Jarvis, shut down", then
   start it again).
5. Say "Hey Jarvis, open popcorn". Later key changes need no restart: Jarvis reads the key
   each time.

Jarvis finds your devices by their names in Sinric Pro: "Cinema" (or "Popcorn") for
both, "Projector", "Speaker". If yours are named differently, put their IDs (shown in
the Sinric Pro portal under Devices) in `config.toml`:

```
[phoneir.devices]
popcorn = "<Cinema device id>"
projector = "<Projector device id>"
speaker = "<Speaker device id>"
```

What you can say: "open popcorn" / "close popcorn", "turn on (off) the projector and
speaker", "projector on" / "projector off", "turn on (off) the speaker", "open jukebox".
Works from Telegram too. Sinric Pro only confirms it got the request. If the speaker is a
Bluetooth output of this PC, set `speaker_device` (part of its Windows name) and keep
`speaker_check = true`: Jarvis then watches Windows' output list and, for a power code that
toggles, presses again (up to `speaker_retoggles`, 2) only when Windows knows the speaker and
saw it stay off for the whole wait, never sooner than `speaker_boot_s` after the last press.
A speaker on a cable (line-in, HDMI) has no such signal: set `speaker_check = false`.

## 3. Everything (find files by name)

1. Install **Everything** from https://www.voidtools.com (the free installer). Let it
   run in the background (it starts with Windows by default).
2. On the same page, download the **command-line interface** (`ES-x.x.x.x.zip`) and put
   `es.exe` in `C:\Program Files\Everything\` next to `Everything.exe`.
3. Say "Hey Jarvis, where is my resume pdf". Then "open the first one" opens a result.
