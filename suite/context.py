"""Everything a command needs, gathered once: folders, mode, the parts that were found, access, the World."""
from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path

from . import signing
from .contract import Part, load_parts
from .friend import Access
from .layout import Layout, ModeError, mode as detect_mode
from .state import State
from .world import World


@dataclass
class Ctx:
    layout: Layout
    world: World
    mode: str
    access: Access
    parts: list
    problems: list = field(default_factory=list)
    state: State = None

    @property
    def platform(self) -> str:
        """The platform recorded at install (a design rule); this PC's own when nothing was installed yet."""
        return self.state.platform(self.world.platform())

    @property
    def trial(self) -> bool:
        """A trial install (apply --trial): tasks switched off and named "Suite Trial - ", no keys saved, no app
        started or stopped, and nothing probed that another install on this PC could own (ports, mutexes)."""
        if self.state.damaged():
            return True        # fail closed: an install.json that cannot be read refuses like a trial (check 2026-12-04)
        return self.state.read().get("trial") is True

    @property
    def rehearsal(self) -> bool:
        """A trial in which "install" is allowed (State.rehearsal). Everything else a trial refuses stays refused."""
        return self.state.rehearsal()

    def part(self, part_id: str) -> Part | None:
        return next((p for p in self.parts if p.id == part_id), None)

    def selected(self) -> list:
        """The parts that were installed, in the order the install chose. Before any install: none."""
        ids = self.state.read().get("selected") or []
        return [p for i in ids for p in self.parts if p.id == i]


def make_ctx(root, world: World, suite_dir=None) -> Ctx:
    layout = Layout(root, suite_dir or Path(__file__).resolve().parent)
    kind = detect_mode(layout.suite_dir)
    policy = None
    if kind == "friend":
        try:
            policy = signing.read_policy(layout.suite_dir)
        except ValueError:
            raise ModeError("This copy of Nova has a damaged activation file. Ask whoever gave it to you for a "
                            "fresh download.") from None
    state = State(layout)
    if kind == "open" and state.read().get("mode") == "friend":
        # installed with a PIN, and both PIN files are gone: deleting them must not turn the copy into one with no
        # PIN check and no kill switch (check 2026-12-04)
        raise ModeError("This copy of Nova was installed with a PIN, and its PIN files are missing. Ask whoever "
                        "gave it to you for a fresh download.")
    parts, problems = load_parts(layout.root)
    return Ctx(layout, world, kind, Access(layout, world, policy), parts, problems, state)
