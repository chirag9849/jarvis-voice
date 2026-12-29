"""An app wired to fakes, and fake media states, for tests of what answers before Claude."""
import sys
import threading
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent))
from test_screen_tiers import make_app  # noqa: E402
from tests.fakesmall import FakeSmall  # noqa: E402
from jarvis.fastlane import Item, State  # noqa: E402
from jarvis.tools import Plan  # noqa: E402


def item(site, status="Playing"):
    return Item(site, status, site, site)


def st(*items, player=False, ok=True):
    return State(tuple(items), "explorer.exe", "", "", player, ok, 1.0)


def wired_app():
    a, mod = make_app(("answer", {"text": "from Claude"}))
    a._run_plan = mock.Mock(side_effect=lambda plan, *x, **k: plan.run())
    a._resume_after = mock.Mock(return_value=False)
    a._ran = mock.Mock()
    a._pace = mock.Mock(return_value=(0.0, 0.0))
    a._take_agent_report = mock.Mock()
    a._feed_second_brain = mock.Mock()
    a._starts_media = mock.Mock(return_value=False)
    a.tools.plan = mock.Mock(side_effect=lambda n, args: Plan(n, lambda: None))
    return a, mod


def run(a, mod, text, meta=None, pending=None):
    entry = {}
    with mock.patch.object(mod.time, "sleep"):
        a._decide_and_act(text, 0, pending, entry, dict({"strong": True}, **(meta or {})))
    return entry


def _jarvis(on: bool = False):
    from jarvis import app as app_mod, config as jcfg
    j = app_mod.Jarvis.__new__(app_mod.Jarvis)
    cfg = jcfg._merge(jcfg.DEFAULTS, {})
    cfg["split"] = {"enabled": False}
    j.cfg = cfg
    j.dry_run = True
    j.memory = mock.MagicMock()
    j.tools = mock.MagicMock()
    j.overlay = mock.MagicMock()
    j.brain = mock.MagicMock()
    j.small = FakeSmall(j)
    j.listener = j.whisper = j.ducker = j._duck = None
    j._busy = threading.Lock()
    j._stopping = False
    j.credit_check = False
    j._pending = None
    j.extras_on = False
    j._held_box = False
    j.follow_up = None
    j._cancel = threading.Event()
    j._last_cmd = None
    return j
