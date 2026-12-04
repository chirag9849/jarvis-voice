"""My agent website: the person's own copy of the agents site, on their own Cloudflare account.

The agents ship their own tool for this, `agents/_shared/cloud/deploy_friend.py`, and the Suite hands over to it (as
add-agent hands over to suitekit), so the steps live in one place. That tool checks Node.js, installs wrangler, has the
person sign in to Cloudflare in their own browser, writes wrangler.toml from wrangler.toml.example with their site
name, builds the pages, deploys, sets PUSH_TOKEN, SITE_PASSWORD and NTFY_TOPIC on standard input, and writes
secret.json, which the agents' publisher reads. Nothing goes to anybody else's account.

`python -m suite site --plan` prints the tool's own list of steps and runs none of them.
"""
from __future__ import annotations

from pathlib import Path

from .addagent import agents_python
from .layout import Layout
from .world import World

SITE_DIR = ("agents", "_shared", "cloud")
TOOL = "deploy_friend.py"


class SiteError(Exception):
    """Why the site was not made, in plain words."""


def _tool(layout: Layout) -> Path:
    cloud = layout.root.joinpath(*SITE_DIR)
    if not (cloud / TOOL).is_file():
        raise SiteError("The agents site is not part of this install (agents/_shared/cloud/deploy_friend.py is "
                        "missing). Use a Suite download that includes the agents.")
    return cloud


def plan(layout: Layout, world: World) -> str:
    """The steps as the agents' tool lists them. Runs nothing."""
    cloud = _tool(layout)
    ran = world.run([agents_python(layout, world), TOOL, "--plan"], cwd=str(cloud), timeout=60)
    if ran.code != 0:
        raise SiteError("The agents site tool could not list its steps.\n" + "\n".join(ran.out.splitlines()[-8:]))
    return ran.out


def run(layout: Layout, world: World, say=print) -> None:
    """Hand the console to the agents' tool: it asks for the site name and password itself."""
    cloud = _tool(layout)
    say("Your browser opens for the Cloudflare sign-in. Sign in or make a free account, then approve.")
    if world.run_live([agents_python(layout, world), TOOL], cwd=str(cloud)) != 0:
        raise SiteError("The site was not finished. Nothing else was changed. Run My agent website again.")
