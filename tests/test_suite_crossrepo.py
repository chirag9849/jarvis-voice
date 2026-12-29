"""The Suite against the REAL files of the other repos (2026-12-02): every suite.json that exists must fit
suite/contract.py, the agents' template must fit once filled, and `suite add-agent` must work with the real suitekit.

The other repos are read from their checkouts next to this one (or from SUITE_AGENTS_DIR / SUITE_SECONDBRAIN_DIR). Each
test is skipped when its folder is absent (the public copy, a cloud chat without them). Nothing is changed in those
folders: add-agent runs in a temp copy.
"""
import json
import os
import shutil
import subprocess
import sys
import unittest
from pathlib import Path

from suite import addagent
from suite.contract import validate
from suite.layout import Layout
from suite.world import Ran

from tests.suite_fakes import FakeWorld, temp_root

ROOT = Path(__file__).resolve().parent.parent


def _find(env_name: str, *names: str):
    given = os.environ.get(env_name)
    candidates = [Path(given)] if given else []
    for name in names:
        candidates += [ROOT.parent / name, ROOT.parent.parent / name, Path("/home/user") / name]
    for c in candidates:
        if c.is_dir():
            return c
    return None


AGENTS = _find("SUITE_AGENTS_DIR", "sub-agents-int", "sub-agents", "Sub-Agents")
SECOND_BRAIN = _find("SUITE_SECONDBRAIN_DIR", "second-brain-suite", "second-brain")


def check(path: Path):
    return validate(json.loads(path.read_text(encoding="utf-8")), path.parent)


class Own(unittest.TestCase):
    def test_jarvis_root_suite_json(self):
        part = check(ROOT / "suite.json")
        self.assertEqual(part.id, "jarvis")
        self.assertEqual(part.stop, {"kind": "event", "value": "Local\\JarvisStop"})
        self.assertIsNone(part.stop_fallback)

    def test_jarvis_gets_its_config_from_the_example_once(self):
        # config.toml is not in git, and without it Jarvis falls back to the local brain on the GPU (not Claude, as
        # the README says). The first setup step copies config.example.toml, and never over an edited file.
        part = check(ROOT / "suite.json")
        self.assertTrue((ROOT / "config.example.toml").is_file())
        step = part.setup[0]
        self.assertEqual(step[:2], ["python", "-c"])
        with temp_root() as t:
            folder = Path(t)
            shutil.copy(ROOT / "config.example.toml", folder / "config.example.toml")
            subprocess.run([sys.executable] + step[1:], cwd=folder, check=True)
            made = (folder / "config.toml").read_text(encoding="utf-8")
            self.assertEqual(made, (ROOT / "config.example.toml").read_text(encoding="utf-8"))
            (folder / "config.toml").write_text("# mine\n", encoding="utf-8")
            subprocess.run([sys.executable] + step[1:], cwd=folder, check=True)
            self.assertEqual((folder / "config.toml").read_text(encoding="utf-8"), "# mine\n")


@unittest.skipUnless(SECOND_BRAIN and (SECOND_BRAIN / "suite.json").is_file(), "the Second Brain folder is not here")
class SecondBrain(unittest.TestCase):
    def test_its_suite_json_fits(self):
        part = check(SECOND_BRAIN / "suite.json")
        self.assertEqual(part.id, "second-brain")
        self.assertEqual(part.stop["kind"], "event")


@unittest.skipUnless(AGENTS and (AGENTS / "_template" / "suite.json").is_file(), "the sub-agents folder is not here")
class Agents(unittest.TestCase):
    def shipped(self):
        return sorted(p for p in AGENTS.glob("*/suite.json") if not p.parent.name.startswith("_"))

    def test_every_shipped_agent_fits_and_keeps_its_own_values(self):
        files = self.shipped()
        self.assertGreaterEqual(len(files), 3)
        for f in files:
            part = check(f)
            self.assertTrue(part.task_name.startswith("Sub-Agent "), f)      # the Orchestrator finds tasks by this
            self.assertEqual(part.running["kind"], "port", f)
            self.assertEqual(part.stop["kind"], "port", f)

    def test_the_template_fits_once_filled(self):
        text = (AGENTS / "_template" / "suite.json").read_text(encoding="utf-8")
        for k, v in {"id": "demo-agent", "title": "Demo", "about": "Does one thing.", "num": "5", "num2": "05",
                     "port": "8785"}.items():
            text = text.replace("{{%s}}" % k, v)
        part = validate(json.loads(text), AGENTS / "demo-agent")
        self.assertEqual(part.task_name, "Sub-Agent 05 - Demo")

    def test_add_agent_runs_the_real_suitekit_and_the_suite_accepts_the_result(self):
        if not (AGENTS / "_shared" / "suitekit" / "__main__.py").is_file():
            self.skipTest("this agents folder has no suitekit")
        tmp = temp_root()
        try:
            root = Path(tmp.name)
            (root / "suite").mkdir()
            agents = root / "agents"
            shutil.copytree(AGENTS / "_template", agents / "_template", ignore=shutil.ignore_patterns("__pycache__"))
            shutil.copytree(AGENTS / "_shared" / "suitekit", agents / "_shared" / "suitekit",
                            ignore=shutil.ignore_patterns("__pycache__", "tests"))
            (agents / "_shared" / "ledger").mkdir()
            shutil.copy(AGENTS / "_shared" / "ledger" / "ledger.py", agents / "_shared" / "ledger" / "ledger.py")
            world = FakeWorld()

            def hook(argv, cwd, inp):
                if "suitekit" not in argv:
                    return None
                real = [sys.executable] + argv[1:]
                done = subprocess.run(real, cwd=cwd, capture_output=True, text=True, timeout=120)
                return Ran(done.returncode, done.stdout + done.stderr)
            world.run_hook = hook
            said = []
            layout = Layout(root, root / "suite")
            folder = addagent.add_agent(layout, "rain-watch", "Rain Watch", say=said.append, world=world,
                                        about="Watches the rain.")
            part = check(folder / "suite.json")
            self.assertEqual((part.id, part.title), ("rain-watch", "Rain Watch"))
            self.assertTrue(part.task_name.startswith("Sub-Agent 0"), part.task_name)
            extra = json.loads((agents / "_shared" / "ledger" / "extra_agents.json").read_text(encoding="utf-8"))
            self.assertIn("rain-watch", extra)                                   # registered with the agents
            self.assertTrue(any("registered" in s for s in said), said)
        finally:
            tmp.cleanup()


@unittest.skipUnless(AGENTS and (AGENTS / "_shared" / "cloud" / "deploy_friend.py").is_file(),
                     "the agents' deploy_friend.py is not here")
class AgentsWebsite(unittest.TestCase):
    def test_my_agent_website_plan_comes_from_the_agents_own_tool(self):
        # `suite site --plan` hands over to the real deploy_friend.py (in a temp copy): it lists its steps and runs
        # none of them.
        from suite import site
        from suite.world import RealWorld

        class World(RealWorld):
            def python_exe(self):
                return sys.executable

        with temp_root() as t:
            root = Path(t)
            (root / "suite").mkdir()
            shutil.copytree(AGENTS / "_shared" / "cloud", root / "agents" / "_shared" / "cloud",
                            ignore=shutil.ignore_patterns("node_modules", "secret.json", "wrangler.toml", ".wrangler"))
            text = site.plan(Layout(root, root / "suite"), World())
            self.assertIn("wrangler login", text)
            self.assertIn("secret.json", text)
            self.assertFalse((root / "agents" / "_shared" / "cloud" / "secret.json").exists())
            self.assertFalse((root / "agents" / "_shared" / "cloud" / "wrangler.toml").exists())


if __name__ == "__main__":
    unittest.main()
