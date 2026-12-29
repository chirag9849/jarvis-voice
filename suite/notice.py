"""The "a new version is here" Windows notification.

Starting an app ("python -m suite start" or "open": the sign-in tasks and the Start menu shortcuts) starts "python -m
suite notice" on the side. It asks for the newest version the way the hourly check and the window do, and shows one
notification, at most once a day per version. It never installs anything: "Update now" opens the Nova window, which
starts the same update as its button. Windows' own quiet settings (games, films, presentations) decide whether the
notification pops up or only waits in the notification list.
"""
from __future__ import annotations

import contextlib
import hashlib
import os
import time
from pathlib import Path
from xml.sax.saxutils import escape, quoteattr

from . import friend, icons, manage, updates
from .layout import install_working
from .plan import suite_argv

LINK = "nova-update:"           # RealWorld.notify registers it; the "Update now" button opens it
LINE = "Your settings, keys and data are kept."
RETRY_S = 90                    # no answer (at sign-in the network may not be up yet): ask once more after this long


def _have(ctx) -> str:
    version = updates.installed_pack(ctx.layout).get("version")
    return version if updates.valid_version(version) else ""


def could_tell(ctx) -> bool:
    """Whether there could be anything to say on this install. Never asks the network."""
    if ctx.trial or ctx.world.platform() != "windows":       # Mac: nothing there installs or starts Nova yet
        return False
    if ctx.mode == "friend":
        return bool(_have(ctx))
    return any(p.source for p in ctx.selected())


def later(ctx) -> None:
    """After a start: look on the side, so the start never waits for it and never fails because of it."""
    try:
        if could_tell(ctx):
            ctx.world.spawn(suite_argv(ctx.world.python_exe(), ctx.layout, "notice"), cwd=str(ctx.layout.root))
    except Exception:       # noqa: BLE001 - a notification is never worth an app that did not start
        pass


def _news(ctx):
    """[(which version, its name)] that are newer, [] when none is, None when nobody answered."""
    if ctx.mode == "friend":
        # only a PC whose access reads fine asks: a lapsed or cancelled one is the hourly check's business
        if ctx.access.status() != "ok":
            return []
        if not ctx.access.run_check(friend.SHORT_TIMEOUT_S):
            return None
        pack = updates.offered(ctx.access)          # {} when the answer was "cancelled"
        if not updates.is_newer(pack.get("version"), _have(ctx)):
            return []
        return [(pack["version"], "Nova " + updates.shown(pack["version"], pack.get("label")))]
    rows = updates.open_status(ctx.layout, ctx.world, ctx.selected(), ctx.state.part)
    if rows and all(r["error"] for r in rows):
        return None
    # "have" empty: the version here is unknown, so nothing is claimed to be newer than it
    return [(f"{r['id']} {r['latest']}", f"{r['title']} {r['latest']}") for r in rows if r["newer"] and r["have"]]


def toast_xml(title: str, logo: Path) -> str:
    return (f'<toast><visual><binding template="ToastGeneric"><text>{escape(title)}</text><text>{LINE}</text>'
            f'<image placement="appLogoOverride" src={quoteattr(logo.as_uri())}/></binding></visual><actions>'
            f'<action content="Update now" activationType="protocol" arguments="{LINK}"/>'
            '<action content="Later" activationType="system" arguments="dismiss"/></actions></toast>')


def run(ctx) -> None:
    if not could_tell(ctx):
        return
    found = _news(ctx)
    if found is None:
        ctx.world.sleep(RETRY_S)
        found = _news(ctx)
    if not found or install_working(ctx.layout.data):
        return
    today = time.strftime("%Y-%m-%d", time.localtime(ctx.world.now()))
    which = hashlib.sha256("\n".join(k for k, _ in found).encode("utf-8")).hexdigest()[:12]
    ctx.layout.data.mkdir(parents=True, exist_ok=True)
    mark = ctx.layout.data / f"notice-{today}-{which}.shown"
    try:        # made by one program only, so apps that start together show one
        os.close(os.open(mark, os.O_CREAT | os.O_EXCL | os.O_WRONLY))
    except FileExistsError:
        return
    for old in ctx.layout.data.glob("notice-*.shown"):
        if not old.name.startswith(f"notice-{today}-"):
            with contextlib.suppress(OSError):
                old.unlink()
    logo = ctx.layout.data / "nova.png"
    logo.write_bytes(icons.nova_logo()[1])
    title = f"{found[0][1]} is ready" if len(found) == 1 else "New Nova updates are ready"
    command = "powershell.exe " + manage.window_arguments(ctx, "-Update")
    if not ctx.world.notify(str(logo), toast_xml(title, logo), command):
        mark.unlink()
