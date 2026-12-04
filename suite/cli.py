"""The command line: `python -m suite <command>`. The PowerShell installer and window call these commands.

Every command prints plain words, or JSON with --json. Exit code 0 means it worked, 1 means it did not (the words say
why), 2 means the Suite itself is damaged. main() takes a World, stdin and stdout so tests can run it with fakes.
"""
from __future__ import annotations

import argparse
import getpass
import sys
from pathlib import Path

from . import addagent, friend, guard, keys, site, status, updates
from .context import make_ctx
from .contract import ContractError, no_parts_hint
from .layout import Layout, ModeError, read_json
from .plan import PlanError, apply_plan, build_plan
from .state import State
from .world import RealWorld, check_account

STOPPED_FLAG = "stopped_by_check"       # install.json: the parts the hourly check switched off, started again once
                                        # access reads fine


def _parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog="python -m suite", description="The Suite: Jarvis, Second Brain and your agents.")
    p.add_argument("--root", help="the install folder (default: the folder above suite/)")
    p.add_argument("--user", default="", help="the signed-in person, DOMAIN\\name, when the installer runs elevated "
                   "under another account (the sign-in tasks are made for this person)")
    p.add_argument("--sid", default="", help="that person's Windows SID (their keys are saved under it)")
    sub = p.add_subparsers(dest="cmd", required=True)

    def add(name, **kw):
        s = sub.add_parser(name, **kw.pop("kw", {}))
        for flag in kw.get("flags", ()):
            s.add_argument(flag, action="store_true")
        return s

    add("parts", flags=("--json",))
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
    add("activate")
    add("check", flags=("--quiet",))
    s = add("update", flags=("--json", "--status", "--again", "--offline"))
    s.add_argument("--part", help="open mode: update only this part")
    s = add("add-agent")
    s.add_argument("agent_id")
    s.add_argument("title")
    s.add_argument("--about", default="", help="one plain line about the agent")
    s.add_argument("--when", default="", help="when it runs, in words (default: every 30 min)")
    add("site", flags=("--plan",))
    add("remove", kw={"help": "stop the apps and delete the Suite's own sign-in tasks (files and keys stay)"})
    add("keys", flags=("--json",))
    s = add("set-key")
    s.add_argument("env")
    s = add("note-shortcut", kw={"help": "record a shortcut the installer made, so remove deletes it"})
    s.add_argument("path")
    return p


class _Io:
    """Typed answers come from standard input (a person at a console, or the installer piping a value)."""

    def __init__(self, stdin):
        self.stdin = stdin

    def ask(self, prompt: str):
        print(prompt, flush=True)
        line = self.stdin.readline()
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


def main(argv=None, world=None, stdin=None, root=None, suite_dir=None) -> int:
    _never_crash_on_print()
    args = _parser().parse_args(argv)
    if world is None:
        try:
            world = RealWorld(*check_account(args.user, args.sid))
        except ValueError as err:
            print(str(err))
            return 2
    io = _Io(stdin or sys.stdin)
    base = args.root or root or str(Path(__file__).resolve().parent.parent)
    try:
        ctx = make_ctx(base, world, suite_dir)
        return _run(args, ctx, world, io)
    except (ModeError, ContractError) as err:
        print(str(err))
        return 2
    except PlanError as err:            # a part name that is not there, or parts that need each other in a circle
        print(str(err))
        return 1


def _pick(ctx, wanted):
    """The part ids to work on: the ones named, else every part that is on by default."""
    if wanted:
        return list(wanted)
    return [p.id for p in ctx.parts if p.default_on]


# Commands a trial refuses: they reach past the trial folder (a release copied over it, a website deployed, a new
# agent with its own task) or use up a PIN (check 2026-12-04, M2).
TRIAL_REFUSES = ("activate", "update", "site", "add-agent")
TRIAL_REFUSAL = ("This is a trial install: Activate, Update, My agent website and Add an agent are switched off in a "
                 "trial. Install the Suite normally (not as a trial) to use them.")


def _run(args, ctx, world, io) -> int:
    cmd = args.cmd
    say = print
    if ctx.trial and cmd in TRIAL_REFUSES and not (cmd == "update" and args.status):
        say(TRIAL_REFUSAL)
        return 1
    if cmd == "preflight":
        return _preflight(args, ctx, say)
    if cmd == "parts":
        rows = [{"id": p.id, "title": p.title, "about": p.about, "default_on": p.default_on, "needs": p.needs,
                 "platforms": p.platforms, "runs_here": p.runs_on(ctx.platform),
                 "keys": [{"env": k["env"], "need": k["need"], "why": k["why"]} for k in p.keys]} for p in ctx.parts]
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
            say(ctx.access.block_message() or "The Suite is not activated on this PC.")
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
        results = apply_plan(world, plan, ctx.layout, ctx.parts, say, force=args.force)
        ctx.state.record_install(plat, plan.selected, world.python_exe(), world.now())
        status.drop_left_out(ctx, plan.selected, say)
        bad = {k: v for k, v in results.items() if v != "ok"}
        say("Everything is set up." if not bad else f"{len(bad)} part(s) need attention. Open the Suite and use Fix.")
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
        return 0 if ok else 1

    if cmd == "activate":
        code = friend.interactive_activate(ctx.access, io.ask, say)
        if code == 0 and ctx.mode == "friend":
            ctx.state.set_flag("mode", "friend")
        return code

    if cmd == "check":
        if ctx.mode != "friend":
            if not args.quiet:
                say("This copy of the Suite does not use PIN checks.")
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
        if not args.quiet:
            say("Access confirmed." if state == "ok" else ctx.access.message_for(state))
        return 0 if ok or state == "ok" else 1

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

    if cmd == "remove":
        return status.remove(ctx, say)

    if cmd == "keys":
        rows = keys.key_rows(ctx.parts, world)
        if args.json:
            print(status.as_json(rows))
        else:
            for r in rows:
                print(f"{r['env']} ({r['need']}, {'saved' if r['saved'] else 'not saved'}): {r['why']}")
        return 0

    if cmd == "set-key":
        value = io.stdin.readline().rstrip("\r\n")
        try:
            keys.save_key(world, ctx.parts, args.env, value, trial=ctx.trial)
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


def _preflight(args, ctx, say) -> int:
    """The installer asks this before it copies anything into the folder (check 2026-12-04, M1 and MINOR 8). 0 = go
    ahead; 1 = one plain line saying why not, and nothing was changed."""
    state = State(Layout(args.into)) if args.into else ctx.state
    recorded = state.read()
    unreadable = state.path.exists() and not isinstance(read_json(state.path), dict)
    if args.trial:
        if unreadable or (recorded.get("selected") and recorded.get("trial") is not True):
            say("This folder already has a normal install, so it cannot become a trial. Use a new, empty folder "
                "for a trial.")
            return 1
        return 0
    if unreadable or recorded.get("trial") is True:
        say("This folder holds a trial install. Run Install-Suite-Trial.cmd again, or use a new, empty folder for a "
            "normal install.")
        return 1
    try:
        plan = build_plan(ctx.parts, ctx.layout, ctx.world.platform(), _pick(ctx, args.select))
        ids = plan.selected
    except PlanError:
        ids = _pick(ctx, args.select)
    why = guard.other_install(ctx, ids, state=state)
    if why:
        say(why)
        return 1
    return 0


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
        return updates.run_friend_update(ctx.layout, world, ctx.access, again=args.again, say=say)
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
    code = 0
    for p in todo:
        try:
            tag = updates.update_part_open(world, p, say, again=args.again,
                                           have=ctx.state.part(p.id).get("release") or p.version)
            if tag:
                ctx.state.set_part(p.id, release=tag)
        except updates.UpdateError as err:
            say(str(err))
            code = 1
    return code
