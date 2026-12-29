"""The command line: `python -m suite <command>`. The PowerShell installer and window call these commands.

Every command prints plain words, or JSON with --json. Exit code 0 means it worked, 1 means it did not (the words say
why), 2 means Nova itself is damaged. main() takes a World, stdin and stdout so tests can run it with fakes.
"""
from __future__ import annotations

import argparse
import contextlib
import getpass
import io
import json
import sys
import traceback
from pathlib import Path

from . import addagent, friend, guard, keys, keytest, manage, notice, site, status, updates, usage
from .context import make_ctx
from .contract import ContractError, no_parts_hint
from .layout import Layout, ModeError, install_lock, install_working
from .plan import PlanError, apply_plan, build_plan, why_it_failed
from .state import State
from .world import RealWorld, check_account

STOPPED_FLAG = "stopped_by_check"       # install.json: the parts the hourly check switched off, started again once
                                        # access reads fine


def _parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog="python -m suite", description="Nova: Jarvis, Second Brain and your agents.")
    p.add_argument("--root", help="the install folder (default: the folder above suite/)")
    p.add_argument("--user", default="", help="the signed-in person, DOMAIN\\name, when the installer runs elevated "
                   "under another account (the sign-in tasks are made for this person)")
    p.add_argument("--sid", default="", help="that person's Windows SID (their keys are saved under it)")
    p.add_argument("--answer-file", default="", help="write what the command prints to this file instead, one line "
                   "at a time (the window reads it; used when Windows runs the command with permission)")
    sub = p.add_subparsers(dest="cmd", required=True)

    def add(name, **kw):
        s = sub.add_parser(name, **kw.pop("kw", {}))
        for flag in kw.get("flags", ()):
            s.add_argument(flag, action="store_true")
        return s

    s = add("parts", flags=("--json",))
    s.add_argument("--icons", default="", help="also write each part's picture into this folder (for the window)")
    s = add("plan", flags=("--json",))
    s.add_argument("--select", nargs="*", help="part ids (default: the ones that are on by default)")
    s = add("apply", flags=("--force", "--trial", "--skip-setup"))
    s.add_argument("--select", nargs="*")
    s = add("preflight", flags=("--trial",), kw={"help": "before the installer copies or changes anything: may this "
                                                        "install go ahead in this folder on this PC?"})
    s.add_argument("--select", nargs="*")
    s.add_argument("--into", default="", help="the install folder, when --root is the unzipped pack (the installer "
                   "asks before it copies anything)")
    add("status", flags=("--json", "--quick"))
    add("checks", flags=("--json",))
    s = add("fix")
    s.add_argument("check_id")
    s = add("start")
    s.add_argument("part")
    s = add("stop")
    s.add_argument("part")
    s = add("start-apps", flags=("--json",), kw={"help": "start these installed apps and say for each one whether it runs"})
    s.add_argument("--parts", default="", help="part ids, comma separated")
    add("activate", flags=("--json",), kw={"help": "with --json: the PIN is one line on standard input, the answer "
                                                    "is JSON (the window)"})
    add("check", flags=("--quiet",))
    add("notice", kw={"help": "show a Windows notification when a newer version is here (start and open run this)"})
    s = add("usage", flags=("--json",), kw={"help": "the daily use counts sent to the person who invited you: "
                                                    "status (what would be sent), on or off"})
    s.add_argument("way", nargs="?", default="status", choices=("status", "on", "off"))
    s = add("update", flags=("--json", "--status", "--again", "--offline"))
    s.add_argument("--part", help="open mode: update only this part")
    s = add("add-agent")
    s.add_argument("agent_id")
    s.add_argument("title")
    s.add_argument("--about", default="", help="one plain line about the agent")
    s.add_argument("--when", default="", help="when it runs, in words (default: every 30 min)")
    add("site", flags=("--plan",))
    s = add("remove", flags=("--plan", "--json"),
            kw={"help": "no part: stop the apps and delete Nova's own sign-in tasks (files and keys stay). "
                        "A part: remove that one app (its task, shortcut, environment, folder and keys only it used)"})
    s.add_argument("part", nargs="?", default="")
    add("remove-all", flags=("--plan", "--json"), kw={"help": "remove the whole of Nova (Windows Settings, Apps)"})
    s = add("needs", flags=("--json",), kw={"help": "the window's page 2: the keys, details and PIN these apps need"})
    s.add_argument("--parts", default="", help="part ids, comma separated (default: the ones on by default)")
    s.add_argument("--into", default="", help="the install folder, when --root is the unzipped pack: its PIN state")
    s = add("test-key", flags=("--json",), kw={"help": "test a key; its value is one line on standard input"})
    s.add_argument("env")
    add("save-keys", flags=("--json",), kw={"help": "save keys and details: one JSON line on standard input"})
    s = add("install", flags=("--progress-json", "--skip-setup"),
            kw={"help": "install these apps (adding to the ones installed), one JSON line per step"})
    s.add_argument("--parts", default="")
    # nargs "?": Windows PowerShell 5.1 leaves an empty argument out, and "--options" with nothing after it ended the
    # whole install before its first line (a friend's PC, 22 Dec 2026)
    s.add_argument("--options", nargs="?", const="", default="", help="the add-ons ticked, as part.option ids, comma separated "
                   "(none = none: an update never adds or removes one)")
    s.add_argument("--desktop", default="", help="also make the shortcuts: the Desktop folder")
    s.add_argument("--programs", default="", help="also make the shortcuts: the Start menu Programs folder")
    add("dashboard", flags=("--json", "--quick"))
    s = add("option", flags=("--plan", "--json"), kw={"help": "add or remove an app's optional add-on (control "
                                                           "mode): python -m suite option jarvis control_mode add"})
    s.add_argument("part")
    s.add_argument("option")
    s.add_argument("way", choices=("add", "remove"))
    s = add("todo", kw={"help": "run one To do item of an app (it may ask questions in its own window)"})
    s.add_argument("part")
    s.add_argument("item")
    s = add("open", kw={"help": "start an app if it is not running, then open its page"})
    s.add_argument("part")
    s = add("icons", flags=("--json",))
    s.add_argument("--out", default="", help="the folder (default: data/icons)")
    s = add("shortcuts", flags=("--json",))
    s.add_argument("--desktop", required=True)
    s.add_argument("--programs", required=True)
    add("register-uninstall", flags=("--json",))
    s = add("keys", flags=("--json",))
    s.add_argument("--parts", default="", help="only the keys these parts want (ids with commas between them)")
    s = add("set-key")
    s.add_argument("env")
    s.add_argument("--parts", default="", help="also save it for these parts when they share this key")
    s = add("note-shortcut", kw={"help": "record a shortcut the installer made, so remove deletes it"})
    s.add_argument("path")
    return p


class _Io:
    """Typed answers come from standard input (a person at a console, or the installer piping a value)."""

    def __init__(self, stdin):
        self.stdin = stdin

    def line(self) -> str:
        """The next line, without the mark (a UTF-8 byte order mark) that Windows' own programs put in front of the first
        one on a PC set to "UTF-8 worldwide": a key or a PIN with it was never right, and JSON could not be read."""
        line = self.stdin.readline()
        try:
            raw = line.encode(getattr(self.stdin, "encoding", None) or "utf-8")
            if raw.startswith(b"\xef\xbb\xbf"):          # read in the PC's own code page: three odd letters
                line = raw[3:].decode(getattr(self.stdin, "encoding", None) or "utf-8")
        except (UnicodeError, LookupError):
            pass
        return line.lstrip("\ufeff")

    def ask(self, prompt: str):
        print(prompt, flush=True)
        line = self.line()
        return line.rstrip("\r\n") if line else None

    def secret(self, prompt: str):
        if self.stdin is sys.stdin and sys.stdin.isatty():
            try:
                return getpass.getpass(prompt + " ")
            except (EOFError, KeyboardInterrupt):
                return None
        return self.ask(prompt)


def _never_crash_on_print() -> None:
    """A character this console or pipe cannot show is written as an escape instead of stopping the command. On
    Windows a pipe to PowerShell uses the ANSI code page, and -E keeps PYTHONIOENCODING and PYTHONUTF8 out."""
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(errors="backslashreplace")
        except (AttributeError, ValueError):
            pass


class _BadCommand(Exception):
    """The command line could not be read (argparse's own last line says what)."""


def _answer_path(argv) -> str:
    """The --answer-file on this command line, found before the command line is read: a command line that cannot be read
    must say so in that file too."""
    for i, arg in enumerate(argv):
        if arg == "--answer-file" and i + 1 < len(argv):
            return argv[i + 1]
        if arg.startswith("--answer-file="):
            return arg.split("=", 1)[1]
    return ""


def _parse(argv, answering):
    if not answering:
        return _parser().parse_args(argv)
    said = io.StringIO()
    try:
        with contextlib.redirect_stderr(said):
            return _parser().parse_args(argv)
    except SystemExit:
        text = said.getvalue().strip()
        print(text, file=sys.stderr)
        raise _BadCommand(text.splitlines()[-1] if text else "") from None


def main(argv=None, world=None, stdin=None, root=None, suite_dir=None) -> int:
    _never_crash_on_print()
    argv = list(sys.argv[1:] if argv is None else argv)
    path = _answer_path(argv)
    if path:
        return _to_file(path, lambda: _main(argv, world, stdin, root, suite_dir, True), "install" in argv)
    return _main(argv, world, stdin, root, suite_dir, False)


def _main(argv, world, stdin, root, suite_dir, answering) -> int:
    args = _parse(argv, answering)
    if world is None:
        try:
            world = RealWorld(*check_account(args.user, args.sid))
        except ValueError as err:
            print(str(err))
            return 2
    typed = _Io(stdin or sys.stdin)
    base = args.root or root or str(Path(__file__).resolve().parent.parent)
    return _main_ctx(args, base, world, typed, suite_dir)


class _Lines:
    """The answer file, remembering the last whole line written to it."""

    def __init__(self, out):
        self.out, self.rest, self.last = out, "", ""

    def write(self, text):
        *lines, self.rest = (self.rest + text).split("\n")
        for line in lines:
            if line.strip():
                self.last = line.strip()
        return self.out.write(text)

    def flush(self):
        self.out.flush()


def _is_done(line: str) -> bool:
    try:
        got = json.loads(line)
    except ValueError:
        return False
    return isinstance(got, dict) and got.get("event") == "done"


def _done(words: str, code: str) -> str:
    return status.as_json({"event": "done", "ok": False, "results": {}, "code": code, "words": words})


def _why(told: str) -> str:
    why = why_it_failed(told)
    return f". {why}" if why else ""


def _to_file(path: str, run, installing=False) -> int:
    """Run with everything printed going to this file, line by line, so the window can read it while it runs. Added to
    what is there: RunStep.ps1 writes its first line before Python starts. An install always ends with a "done" line."""
    try:
        out = open(path, "a", encoding="utf-8", errors="backslashreplace", buffering=1, newline="\n")
    except OSError as err:
        print(f"The answer file could not be written: {err}")
        return 2
    lines = _Lines(out)
    with out, contextlib.redirect_stdout(lines):
        try:
            code = run()
        except _BadCommand as err:
            print(_done(f"Nova could not read its own command: {err}", manage.BAD_COMMAND))
            return 2
        except (Exception, SystemExit, KeyboardInterrupt) as err:   # always an end line, never a silent file
            traceback.print_exc()           # to standard error: RunStep.ps1 puts its last lines in the log
            told = f"{type(err).__name__}: {err}"
            with contextlib.suppress(OSError):          # a full disk: RunStep.ps1 then writes the end line
                print(_done(f"Nova stopped: {told}" + _why(told), manage.CRASHED))
            return 2
        if installing and not _is_done(lines.last):     # plain words (a damaged copy, a part that is not there)
            print(_done(lines.last or "Nova stopped without saying why.", manage.DAMAGED if code == 2 else manage.REFUSED))
        return code


def _main_ctx(args, base, world, io, suite_dir) -> int:
    try:
        ctx = make_ctx(base, world, suite_dir)
        return _run(args, ctx, world, io)
    except (ModeError, ContractError) as err:
        print(str(err))
        return 2
    except PlanError as err:            # a part name that is not there, or parts that need each other in a circle
        print(str(err))
        return 1


def _usage(args, ctx, say) -> int:
    """python -m suite usage [status|on|off]: the switch for the daily use counts, and every number that is sent."""
    if args.way in ("on", "off"):
        if ctx.mode != "friend":
            say("This copy of Nova has no invite, so it sends no use counts.")
            return 0
        usage.set_switch(ctx, args.way == "on")
    lines = usage.status_lines(ctx)
    if args.json:
        print(status.as_json({"on": usage.why_not(ctx) is None, "lines": lines, "words": usage.plain_words(ctx)}))
    else:
        for line in lines:
            say(line)
    return 0


def _pick(ctx, wanted):
    """The part ids to work on: the ones named, else every part that is on by default."""
    if wanted:
        return list(wanted)
    return [p.id for p in ctx.parts if p.default_on]


# Commands a trial refuses: they reach past the trial folder (a release copied over it, a website deployed, a new
# agent with its own task) or use up a PIN (check 2026-12-04, M2).
TRIAL_REFUSES = ("activate", "update", "site", "add-agent", "install")
TRIAL_REFUSAL = ("This is a trial install: Activate, Update, My agent website and Add an agent are switched off in a "
                 "trial. Install Nova normally (not as a trial) to use them.")


def _run(args, ctx, world, io) -> int:
    cmd = args.cmd
    say = print
    if ctx.trial and cmd in TRIAL_REFUSES and not (cmd == "update" and args.status) \
            and not (cmd == "install" and ctx.rehearsal):
        words = manage.DAMAGED_RECORD.format(path=ctx.state.path) if ctx.state.damaged() else TRIAL_REFUSAL
        if cmd == "install" or getattr(args, "json", False):
            print(status.as_json({"event": "done", "ok": False, "results": {}, "words": words,
                                  "code": manage.REFUSED}
                                 if cmd == "install" else {"ok": False, "words": words}))
        else:
            say(words)
        return 1
    if cmd in WINDOW_COMMANDS and not (cmd == "remove" and not args.part):
        return _window_command(args, ctx, world, io)
    if cmd == "preflight":
        return _preflight(args, ctx, say)
    if cmd == "parts":
        rows = manage.part_rows(ctx, args.icons or None)
        hint = "" if rows else no_parts_hint(ctx.layout.root)
        if args.json:
            print(status.as_json({"mode": ctx.mode, "platform": ctx.platform, "parts": rows,
                                  "problems": [{"folder": str(f), "why": w} for f, w in ctx.problems],
                                  "hint": hint}))
        else:
            if hint:
                print(hint)
            for r in rows:
                print(f"{r['id']}: {r['title']} - {r['about']}" + ("" if r["runs_here"] else " (not for this PC)"))
            for f, w in ctx.problems:
                print(f"Skipped {f}: {w}")
        return 0

    if cmd in ("plan", "apply"):
        plat = world.platform() if cmd == "apply" else ctx.platform
        trial = ctx.trial
        if cmd == "apply" and args.trial and not trial:
            if ctx.state.read().get("selected"):
                say("This folder already has a normal install, so it cannot become a trial. Use a new, empty folder "
                    "for a trial.")
                return 1
            trial = True
        skip = cmd == "apply" and args.skip_setup
        plan = build_plan(ctx.parts, ctx.layout, plat, _pick(ctx, args.select), friend=ctx.mode == "friend",
                          user=world.account(), python_exe=world.python_exe(), trial=trial, skip_setup=skip)
        if not ctx.parts and not getattr(args, "json", False):
            say(no_parts_hint(ctx.layout.root))
            return 1
        if cmd == "plan":
            if args.json:
                print(status.as_json(plan.as_dict()))
            else:
                for s in plan.steps:
                    print(f"{s.id}: {s.title}")
                for _, why in plan.skipped:
                    print(why)
                for n in plan.notes:
                    print(n)
            return 0
        if not trial:
            why = guard.other_install(ctx, plan.selected)
            if why:
                say(why)
                return 1
        # a trial needs no PIN: it never starts anything, so it uses none up (check 2026-12-04, MINOR 9)
        if ctx.mode == "friend" and not trial and ctx.access.status() != "ok":
            say(ctx.access.block_message() or "Nova is not activated on this PC.")
            return 1
        for _, why in plan.skipped:
            say(why)
        if not plan.selected:
            say("Nothing was set up: none of the chosen parts runs on this PC.")
            return 1
        for n in plan.notes:
            say(n)
        if trial:
            ctx.state.set_flag("trial", True)      # sticky: written first, so a cut-short trial stays a trial
        if ctx.mode == "friend":
            ctx.state.set_flag("mode", "friend")    # make_ctx refuses this folder if its PIN files go missing later
        if not trial:
            manage.fill_shared_keys(ctx, [p for p in ctx.parts if p.id in plan.selected])
        with install_lock(ctx.layout.data) as free:
            if not free:
                say(manage.WORKING)
                return 1
            results = apply_plan(world, plan, ctx.layout, ctx.parts, say, force=args.force)
        ctx.state.record_install(plat, plan.selected, world.python_exe(), world.now())
        status.drop_left_out(ctx, plan.selected, say)
        bad = {k: v for k, v in results.items() if v != "ok"}
        say("Everything is set up." if not bad else f"{len(bad)} part(s) need attention. Open Nova and use Fix.")
        return 0 if not bad else 1

    if cmd in ("status", "checks"):
        data = status.statuses(ctx, quick=args.quick) if cmd == "status" else status.checks(ctx)
        if args.json:
            print(status.as_json(data))
        elif cmd == "status":
            for r in data["parts"]:
                print(f"{r['title']}: {r['status']}")
            if data["message"]:
                print(data["message"])
        else:
            for r in data:
                print(f"{r['status']:9} {r['label']}" + (f" - {r['note']}" if r["note"] else ""))
        return 0

    if cmd == "fix":
        ok = status.fix(ctx, args.check_id, io.ask, io.secret, say)
        return 0 if ok else 1

    if cmd in ("start", "stop"):
        part = ctx.part(args.part)
        if part is None:
            say(f"There is no part called {args.part}.")
            return 1
        if cmd == "start" and ctx.mode == "friend":
            # a PC that was offline for days asks once (a few seconds at most) before it refuses: the sign-in task
            # starts parts through here, and the check task starts them later if this was too early for the network
            ctx.access.refresh_if_lapsed()
        ok, words = (status.start_part if cmd == "start" else status.stop_part)(ctx, part)
        say(words)
        if cmd == "start":
            notice.later(ctx)
        return 0 if ok else 1

    if cmd == "notice":
        notice.run(ctx)
        return 0

    if cmd == "activate" and args.json:
        return _activate_json(ctx, io)
    if cmd == "activate":
        code = friend.interactive_activate(ctx.access, io.ask, say)
        if code == 0 and ctx.mode == "friend":
            ctx.state.set_flag("mode", "friend")
        return code

    if cmd == "check":
        if ctx.mode != "friend":
            if not args.quiet:
                say("This copy of Nova does not use PIN checks.")
            return 0
        before = ctx.access.status()
        ok = ctx.access.run_check()
        state = ctx.access.status()
        quiet = (lambda *_: None) if args.quiet else say
        stopped = ctx.state.read().get(STOPPED_FLAG)
        stopped = [i for i in stopped if isinstance(i, str)] if isinstance(stopped, list) else []
        if state == "busy":
            pass        # the file could not be read just now: neither stop nor start anything, the next check decides
        elif state != "ok":
            now_stopped = status.stop_all(ctx, quiet)
            if now_stopped:
                ctx.state.set_flag(STOPPED_FLAG, sorted(set(stopped) | set(now_stopped)))
        elif before == "lapsed" or stopped:
            # access is back: the sign-in task may have been refused meanwhile, and an earlier check may have
            # switched parts off, so start those again
            status.start_sign_in_parts(ctx, quiet, also=stopped)
            if stopped:
                ctx.state.set_flag(STOPPED_FLAG, [])
        if ok and state == "ok" and not ctx.trial:     # only after a signed "active" answer came back this hour
            usage.send(ctx)        # numbers only, separate from the check: a failure here never stops or starts a part
        if not args.quiet:
            say("Access confirmed." if state == "ok" else ctx.access.message_for(state))
        return 0 if ok or state == "ok" else 1

    if cmd == "usage":
        return _usage(args, ctx, say)

    if cmd == "update":
        return _update(args, ctx, world, say)

    if cmd == "add-agent":
        try:
            addagent.add_agent(ctx.layout, args.agent_id, args.title, say, world=world, about=args.about,
                               when=args.when)
        except addagent.AddAgentError as err:
            say(str(err))
            return 1
        # The window, stop, start, remove and the kill switch all go by install.json's "selected": a new agent that
        # is not in it never shows and is never stopped (hunt 2026-12-02).
        addagent.select(ctx.state, args.agent_id)
        return 0

    if cmd == "site":
        try:
            if args.plan:
                print(site.plan(ctx.layout, world).rstrip())
            else:
                site.run(ctx.layout, world, say)
        except site.SiteError as err:
            say(str(err))
            return 1
        return 0

    if cmd == "remove" and not args.part:
        if args.plan or args.json:
            print(status.as_json({"ok": False, "words": "Name the app to remove, or use remove-all."}))
            return 1
        return status.remove(ctx, say)

    if cmd == "keys":
        chosen = [p for p in ctx.parts if p.id in args.parts.split(",")] if args.parts else ctx.parts
        rows = keys.key_rows(chosen, world, ctx.parts)
        if args.json:
            print(status.as_json(rows))
        else:
            for r in rows:
                print(f"{r['env']} ({r['need']}, {'saved' if r['saved'] else 'not saved'}): {r['why']}")
        return 0

    if cmd == "set-key":
        value = io.line().rstrip("\r\n")
        try:
            wanted = [p for p in ctx.parts if p.id in args.parts.split(",")] if args.parts else ctx.selected()
            keys.save_key(world, ctx.parts, args.env, value, trial=ctx.trial, share_with=wanted)
        except keys.KeyProblem as err:
            say(str(err))
            return 1
        say(f"{args.env} is saved.")
        return 0

    if cmd == "note-shortcut":
        why = status.note_shortcut(ctx, args.path)
        if why:
            say(why)
            return 1
        return 0
    return 1


WINDOW_COMMANDS = ("needs", "test-key", "save-keys", "install", "start-apps", "dashboard", "todo", "open", "icons", "shortcuts",
                   "register-uninstall", "remove", "remove-all", "option")


def _ids(text: str, ctx) -> list:
    got = [i.strip() for i in (text or "").split(",") if i.strip()]
    return got or [p.id for p in ctx.parts if p.default_on]


def _activate_json(ctx, io) -> int:
    """The window's PIN: one line on standard input. Never asks twice: the window asks again itself."""
    out = {"ok": False, "status": "off", "words": "", "retry": False}
    if ctx.access.policy is None:
        out.update(ok=True, words="This copy of Nova needs no activation.")
        print(status.as_json(out))
        return 0
    state = ctx.access.status()
    if state in ("ok", "lapsed"):
        ctx.access.run_check(friend.SHORT_TIMEOUT_S)
        state = ctx.access.status()
    if state == "ok":
        out.update(ok=True, status=state, words="Nova is already activated on this PC.")
        print(status.as_json(out))
        return 0
    if state == "busy":
        out.update(status=state, words=ctx.access.message_for(state), retry=True)
        print(status.as_json(out))
        return 1
    line = io.line().strip()
    if not line:
        out.update(status=state, words="Type your PIN first.", retry=True)
        print(status.as_json(out))
        return 1
    try:
        ctx.access.activate(line)
    except friend.ActivationError as err:
        out.update(status=ctx.access.status(), words=str(err), retry=err.retry)
        print(status.as_json(out))
        return 1
    ctx.state.set_flag("mode", "friend")
    state = ctx.access.status()
    out.update(ok=True, status=state, words="Nova is now activated on this PC." if state == "ok" else
               "Activated. This PC's date and time look wrong: set them right and Nova will confirm itself.")
    print(status.as_json(out))
    return 0


def _window_command(args, ctx, world, io) -> int:
    cmd = args.cmd
    say = print
    js = status.as_json
    if cmd == "needs":
        access = friend.Access(Layout(args.into), world, ctx.access.policy) if args.into else None
        state = State(Layout(args.into)) if args.into else ctx.state
        print(js(manage.needs(ctx, _ids(args.parts, ctx), access=access, rehearsal=state.rehearsal())))
        return 0
    if cmd == "test-key":
        row = next((k for p in ctx.parts for k in p.keys if k["env"] == args.env), None)
        if row is None:
            print(js({"env": args.env, "result": "error", "usable": False, "words": "No app asks for this key."}))
            return 1
        kind = next((k.get("test", "") for p in ctx.parts for k in p.keys if k["env"] == args.env and k.get("test")),
                    "")
        got = keytest.check_key(world, kind, io.line().rstrip("\r\n"))
        print(js({"env": args.env, **got}))
        return 0 if got["usable"] else 1
    if cmd == "save-keys":
        line = io.line()
        try:
            payload = json.loads(line) if line.strip() else None
        except ValueError:
            payload = None
        got = manage.save_entries(ctx, payload)
        # words that belong to no box: never under an empty name, which Windows PowerShell 5.1 cannot read from JSON
        got["words"] = got["problems"].pop("", "")
        print(js(got))
        return 0 if got["ok"] else 1
    if cmd == "install":
        emit = (lambda event: print(js(event), flush=True)) if args.progress_json else \
            (lambda event: _say_event(event, say))
        return manage.install(ctx, _ids(args.parts, ctx), emit, skip_setup=args.skip_setup, desktop=args.desktop,
                              programs=args.programs,
                              options=[o.strip() for o in args.options.split(",") if o.strip()])
    if cmd == "start-apps":
        got = manage.start_apps(ctx, [i.strip() for i in args.parts.split(",") if i.strip()])
        print(js(got) if args.json else got["words"])
        return 0 if got["ok"] else 1
    if cmd == "dashboard":
        data = manage.dashboard(ctx, quick=args.quick)
        if args.json:
            print(js(data))
        else:
            for c in data["cards"]:
                print(f"{c['title']}: {c['status']}. {c['why']}")
            for c in data["cards"]:
                for o in c.get("options", []):
                    on, off = ("on", "off") if o["switch"] else ("added", "not added")
                    print(f"  {c['title']}: {o['label']}: " + (on if o["installed"] else off))
            for t in data["todo"]:
                print(f"To do ({t['part_title']}): {t['label']}" + (" (done)" if t["done"] else ""))
        return 0
    if cmd == "option":
        try:
            if args.plan:
                got = {"ok": True, **manage.option_plan(ctx, args.part, args.option, args.way)}
            else:
                lines = []
                got = manage.option_change(ctx, args.part, args.option, args.way, lines.append)
                got["log"] = lines
        except manage.Refused as err:
            got = {"ok": False, "words": str(err)}
        if args.json:
            print(js(got))
        else:
            for line in got.get("log", []):
                say(line)
            say(got["words"])
        return 0 if got["ok"] else 1
    if cmd == "todo":
        return manage.run_todo(ctx, args.part, args.item, say)
    if cmd == "open":
        code = manage.open_part(ctx, args.part, say)
        notice.later(ctx)
        return code
    if cmd == "icons":
        made = manage.icons.write_icons(ctx.parts, Path(args.out)) if args.out else manage.make_icons(ctx)
        print(js(made) if args.json else f"{len(made)} icons made.")
        return 0 if made else 1
    if cmd == "shortcuts":
        manage.make_icons(ctx)
        got = manage.shortcuts(ctx, args.desktop, args.programs)
        print(js(got) if args.json else (got["why"] or f"{len(got['made'])} shortcuts made."))
        return 0 if got["ok"] else 1
    if cmd == "register-uninstall":
        got = manage.register_uninstall(ctx)
        print(js(got) if args.json else (got["why"] or "Nova is in Windows Settings, Apps."))
        return 0 if got["ok"] else 1
    if cmd in ("remove", "remove-all") and not args.plan and install_working(ctx.layout.data):
        got = {"ok": False, "words": manage.WORKING}
        print(js(got) if args.json else got["words"])
        return 1
    if cmd in ("remove", "remove-all"):
        try:
            if args.plan:
                got = manage.remove_plan(ctx, args.part) if cmd == "remove" else manage.remove_all_plan(ctx)
                got = {"ok": True, **got}
            else:
                lines = []
                got = (manage.remove_part(ctx, args.part, lines.append) if cmd == "remove" else
                       manage.remove_all(ctx, lines.append))
                got["log"] = lines
        except manage.Refused as err:
            got = {"ok": False, "words": str(err)}
        if args.json:
            print(js(got))
        else:
            for line in got.get("log", []):
                say(line)
            say(got.get("words") or json.dumps(got, ensure_ascii=True))
        return 0 if got["ok"] else 1
    return 1


def _say_event(event, say) -> None:
    if event.get("event") == "plan":
        say("Installing: " + ", ".join(p["title"] for p in event["parts"]))
    elif event.get("event") == "step" and event["state"] in ("done", "failed"):
        say(f"  {event['id']}: {event['state']}" + (f" ({event['why']})" if event.get("why") else ""))
    elif event.get("event") == "done":
        say(event["words"])


def _preflight(args, ctx, say) -> int:
    """The installer asks this before it copies anything into the folder (check 2026-12-04, M1 and MINOR 8). 0 = go
    ahead; 1 = one plain line saying why not, and nothing was changed."""
    state = State(Layout(args.into)) if args.into else ctx.state
    recorded = state.read()
    unreadable = state.damaged()
    if args.trial:
        if unreadable or (recorded.get("selected") and recorded.get("trial") is not True):
            say("This folder already has a normal install, so it cannot become a trial. Use a new, empty folder "
                "for a trial.")
            return 1
        return 0
    if unreadable:
        say(manage.DAMAGED_RECORD.format(path=state.path))
        return 1
    if recorded.get("trial") is True and not state.rehearsal():
        say("This folder holds a trial install. Run Install-Nova-Trial.cmd again, or use a new, empty folder for a "
            "normal install.")
        return 1
    try:
        plan = build_plan(ctx.parts, ctx.layout, ctx.world.platform(), _pick(ctx, args.select))
        ids = plan.selected
    except PlanError:
        ids = _pick(ctx, args.select)
    why = manage.not_now(ctx, args.into or None) or guard.other_install(ctx, ids, state=state)
    if why:
        say(why)
        return 1
    return 0


def _install_over(ctx, say, installer=updates.run_installer):
    """The update's install step: the apps that run are closed first and started again afterwards. Without this an app
    kept running its old code until the next sign-in, with its files and packages replaced under it."""
    def run(world, pack, target):
        running = [p for p in ctx.selected() if status.is_running(ctx, p)]
        stopped = []
        for part in running:
            ok, words = status.stop_part(ctx, part)
            say(words)
            if ok:
                stopped.append(part.id)
        try:
            return installer(world, pack, target)
        finally:
            fresh = ctx
            with contextlib.suppress(ModeError, ContractError, OSError):
                fresh = make_ctx(ctx.layout.root, world, ctx.layout.suite_dir)     # the new version's own start command
            for pid in stopped:
                part = fresh.part(pid)
                if part is not None:
                    say(status.start_part(fresh, part)[1])
    return run


def _update(args, ctx, world, say) -> int:
    if ctx.trial:          # only --status gets here in a trial: the window hides Update
        print(status.as_json({"mode": ctx.mode, "trial": True, "version": "", "newer": "", "can_update": False,
                              "how": ""}) if args.json else TRIAL_REFUSAL)
        return 0
    if ctx.mode == "friend":
        if args.status:
            data = updates.friend_status(ctx.layout, ctx.access, ask=not args.offline)
            print(status.as_json(data) if args.json else f"Version {data['version']}; newer: {data['newer'] or 'none'}")
            return 0
        return updates.run_friend_update(ctx.layout, world, ctx.access, again=args.again, say=say,
                                         installer=_install_over(ctx, say))
    # open mode: each part that names a GitHub repository updates from its newest release
    if args.status:
        rows = updates.open_status(ctx.layout, world, ctx.parts, ctx.state.part, ask=not args.offline)
        if args.json:
            # version and newer mean what they mean in friend mode, so the window shows them the same way. Without
            # a part that names its repository, the window hides Update and shows how to update by hand.
            info = updates.installed_pack(ctx.layout)
            have = info.get("version") if updates.valid_version(info.get("version")) else ""
            newer = ", ".join(f"{r['title']} {r['latest']}" for r in rows if r["newer"])
            print(status.as_json({"mode": "open", "parts": rows, "newer": newer,
                                  "version": updates.shown(have, info.get("label")) if have else "",
                                  "can_update": bool(rows), "how": "" if rows else updates.BY_HAND}))
        else:
            for r in rows:
                print(f"{r['title']}: have {r['have'] or '?'}, latest {r['latest'] or r['error'] or '?'}")
            if not rows:
                print(updates.BY_HAND)
        return 0
    todo = [p for p in ctx.parts if p.source and (not args.part or p.id == args.part)]
    if not todo:
        say(updates.BY_HAND)
        return 1
    code, updated = 0, False
    for p in todo:
        try:
            tag = updates.update_part_open(world, p, say, again=args.again,
                                           have=ctx.state.part(p.id).get("release") or p.version)
            if tag:
                updated = True
                ctx.state.set_part(p.id, release=tag)
        except updates.UpdateError as err:
            say(str(err))
            code = 1
    installed = [p.id for p in ctx.selected()]
    if updated and installed:
        # what the pack update runs after its copy: the new release's setup steps and packages, done ones skipped
        def apply(*_):
            return main(["apply", "--select", ",".join(installed)], world, root=str(ctx.layout.root),
                        suite_dir=ctx.layout.suite_dir)
        code = _install_over(ctx, say, installer=apply)(world, None, None) or code
    return code
