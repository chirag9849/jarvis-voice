"""`suite add-agent` hands over to the agents' own tool (suitekit) when the install has it, and only copies the template
when it does not. Fakes only: the fake World answers for suitekit. (The run against the REAL suitekit and template is in
tests/test_suite_crossrepo.py, and is skipped when the sub-agents folder is absent.)"""
import json
import unittest
from pathlib import Path

from suite import addagent
from suite.layout import Layout
from suite.world import Ran

from tests.suite_fakes import FakeWorld, temp_root, write_part

TEMPLATE = {"id": "{{id}}", "title": "{{title}}", "about": "{{about}}", "python": "3.12",
            "requirements": "requirements.txt", "setup": [], "start": ["pythonw", "agent.py", "run"],
            "stop": {"kind": "port", "value": "{{port}}"}, "running": {"kind": "port", "value": "{{port}}"},
            "keys": [], "at_sign_in": True, "default_on": True, "needs": [], "platforms": ["windows"],
            "task_name": "Sub-Agent {{num2}} - {{title}}"}


def filled(agent_id="weather", title="Weather", num=5):
    text = json.dumps(TEMPLATE).replace("{{id}}", agent_id).replace("{{title}}", title)
    text = text.replace("{{about}}", "An agent.").replace("{{port}}", str(8780 + num)).replace("{{num2}}", f"0{num}")
    return json.loads(text)


class Base(unittest.TestCase):
    def setUp(self):
        self.tmp = temp_root()
        self.root = Path(self.tmp.name)
        (self.root / "suite").mkdir()
        self.layout = Layout(self.root, self.root / "suite")
        self.agents = self.root / "agents"
        self.world = FakeWorld()
        t = self.agents / "_template"
        t.mkdir(parents=True)
        (t / "suite.json").write_text(json.dumps(TEMPLATE), encoding="utf-8")
        (t / "agent.toml").write_text('number = "{{num}}"\nport = "{{port}}"\nname = "{{title}}"\n', encoding="utf-8")
        (t / "README.md").write_text("# {{title}} on port {{port}}\n", encoding="utf-8")

    def tearDown(self):
        self.tmp.cleanup()

    def with_suitekit(self):
        k = self.agents / "_shared" / "suitekit"
        k.mkdir(parents=True)
        (k / "__main__.py").write_text("", encoding="utf-8")

    def orchestrator_venv(self):
        write_part(self.agents, "orchestrator", running={"kind": "port", "value": "8780"})
        exe = self.layout.venv_python("orchestrator", "windows")
        exe.parent.mkdir(parents=True)
        exe.write_text("", encoding="utf-8")
        return exe


class DelegateTests(Base):
    def fake_suitekit(self, num=5, valid=True):
        extra = self.agents / "_shared" / "ledger" / "extra_agents.json"

        def hook(argv, cwd, inp):
            if "suitekit" not in argv:
                return None
            dest = self.agents / argv[argv.index("add") + 1]
            dest.mkdir(parents=True)
            data = filled(dest.name, argv[argv.index("add") + 2], num)
            if not valid:
                data["platforms"] = []
            (dest / "suite.json").write_text(json.dumps(data), encoding="utf-8")
            extra.parent.mkdir(parents=True, exist_ok=True)
            extra.write_text(json.dumps({dest.name: {"num": num}}), encoding="utf-8")
            return Ran(0, json.dumps({"id": dest.name, "num": num, "port": 8780 + num}) + "\n")
        self.world.run_hook = hook

    def test_runs_suitekit_with_the_agents_venv_python_and_shared_folder(self):
        self.with_suitekit()
        exe = self.orchestrator_venv()
        self.fake_suitekit()
        said = []
        folder = addagent.add_agent(self.layout, "weather", "Weather", say=said.append, world=self.world)
        call = self.world.ran[-1]
        self.assertEqual(call["argv"][:7], [str(exe), "-m", "suitekit", "add", "weather", "Weather", "--root"])
        self.assertEqual(Path(call["argv"][7]), self.agents)
        self.assertEqual(Path(call["cwd"]), self.agents / "_shared")      # what puts suitekit on the import path
        self.assertEqual(folder, self.agents / "weather")
        self.assertTrue(any("registered" in s for s in said))

    def test_about_and_when_are_passed_on(self):
        self.with_suitekit()
        self.fake_suitekit()
        addagent.add_agent(self.layout, "weather", "Weather", say=lambda *_: None, world=self.world,
                           about="Watches the rain.", when="every hour")
        argv = self.world.ran[-1]["argv"]
        self.assertEqual(argv[argv.index("--about") + 1], "Watches the rain.")
        self.assertEqual(argv[argv.index("--when") + 1], "every hour")

    def test_without_an_agents_venv_the_suites_own_python_is_used(self):
        self.with_suitekit()
        self.fake_suitekit()
        addagent.add_agent(self.layout, "weather", "Weather", say=lambda *_: None, world=self.world)
        self.assertEqual(self.world.ran[-1]["argv"][0], self.world.python_exe())

    def test_a_refusal_from_suitekit_is_told_in_its_words(self):
        self.with_suitekit()
        self.world.run_hook = lambda argv, cwd, inp: Ran(1, 'Not added: "weather" is a reserved name. Choose another id.\n')
        with self.assertRaises(addagent.AddAgentError) as cm:
            addagent.add_agent(self.layout, "weather", "Weather", say=lambda *_: None, world=self.world)
        self.assertIn("reserved name", str(cm.exception))
        self.assertNotIn("Not added", str(cm.exception))

    def test_a_crash_of_suitekit_is_a_plain_error(self):
        self.with_suitekit()
        self.world.run_hook = lambda argv, cwd, inp: Ran(1, "Traceback...\nImportError: nope\n")
        with self.assertRaises(addagent.AddAgentError) as cm:
            addagent.add_agent(self.layout, "weather", "Weather", say=lambda *_: None, world=self.world)
        self.assertIn("ImportError", str(cm.exception))

    def test_a_result_the_contract_refuses_is_undone_completely(self):
        self.with_suitekit()
        extra = self.agents / "_shared" / "ledger" / "extra_agents.json"
        extra.parent.mkdir(parents=True)
        extra.write_text('{"old": {"num": 6}}', encoding="utf-8")
        self.fake_suitekit(valid=False)
        with self.assertRaises(addagent.AddAgentError) as cm:
            addagent.add_agent(self.layout, "weather", "Weather", say=lambda *_: None, world=self.world)
        self.assertIn("contract", str(cm.exception))
        self.assertFalse((self.agents / "weather").exists())
        self.assertEqual(extra.read_text(encoding="utf-8"), '{"old": {"num": 6}}')

    def test_bad_names_never_reach_suitekit(self):
        self.with_suitekit()
        for bad in ("Bad Id", "", "../x", "data"):
            with self.assertRaises(addagent.AddAgentError):
                addagent.add_agent(self.layout, bad, "T", say=lambda *_: None, world=self.world)
        self.assertEqual(self.world.ran, [])

    def test_an_existing_folder_is_refused(self):
        self.with_suitekit()
        (self.agents / "weather").mkdir()
        with self.assertRaises(addagent.AddAgentError):
            addagent.add_agent(self.layout, "weather", "Weather", say=lambda *_: None, world=self.world)
        self.assertEqual(self.world.ran, [])


class CopyOnlyTests(Base):
    def test_without_suitekit_the_template_is_copied_with_curly_placeholders(self):
        said = []
        folder = addagent.add_agent(self.layout, "weather", "Weather", say=said.append, world=self.world)
        self.assertEqual(self.world.ran, [])
        data = json.loads((folder / "suite.json").read_text(encoding="utf-8"))
        self.assertEqual((data["id"], data["title"]), ("weather", "Weather"))
        self.assertEqual(data["stop"], {"kind": "port", "value": "8785"})
        self.assertEqual(data["task_name"], "Sub-Agent 05 - Weather")
        self.assertEqual((folder / "agent.toml").read_text(encoding="utf-8"),
                         'number = 5\nport = 8785\nname = "Weather"\n')
        self.assertEqual((folder / "README.md").read_text(encoding="utf-8"), "# Weather on port 8785\n")
        self.assertTrue(any("not registered" in s for s in said))

    def test_the_second_agent_gets_the_next_number_and_port(self):
        addagent.add_agent(self.layout, "one", "One", say=lambda *_: None)
        two = addagent.add_agent(self.layout, "two", "Two", say=lambda *_: None)
        self.assertEqual(json.loads((two / "suite.json").read_text(encoding="utf-8"))["running"]["value"], "8786")

    def test_a_world_is_not_needed_for_the_copy(self):
        folder = addagent.add_agent(self.layout, "x1", "Rain & Sun (it's fine)", say=lambda *_: None)
        self.assertEqual(json.loads((folder / "suite.json").read_text(encoding="utf-8"))["title"], "Rain & Sun (it's fine)")

    def test_a_template_that_is_missing_is_a_plain_error(self):
        import shutil
        shutil.rmtree(self.agents / "_template")
        with self.assertRaises(addagent.AddAgentError) as cm:
            addagent.add_agent(self.layout, "weather", "Weather", say=lambda *_: None, world=self.world)
        self.assertIn("template", str(cm.exception))

    def test_a_template_that_breaks_the_contract_leaves_nothing(self):
        (self.agents / "_template" / "suite.json").write_text(json.dumps({**TEMPLATE, "platforms": []}),
                                                              encoding="utf-8")
        with self.assertRaises(addagent.AddAgentError):
            addagent.add_agent(self.layout, "weather", "Weather", say=lambda *_: None)
        self.assertFalse((self.agents / "weather").exists())


if __name__ == "__main__":
    unittest.main()
