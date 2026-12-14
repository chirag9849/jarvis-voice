"""The part contract (suite.json), the mode files and the install plan. Fakes only."""
import json
import unittest
from pathlib import Path

from suite import tasks
from suite.contract import ContractError, load_parts, validate
from suite.layout import Layout, ModeError, mode
from suite.plan import build_plan, resolve_argv, setup_id

from tests.suite_fakes import temp_root, write_part

ROOT = Path(__file__).resolve().parent.parent


def good(**over):
    data = {"id": "alpha", "title": "Alpha", "about": "One line.", "start": ["pythonw", "-m", "alpha"],
            "running": {"kind": "mutex", "value": "Local\\Alpha"}, "platforms": ["windows"]}
    data.update(over)
    return data


class ContractTests(unittest.TestCase):
    def test_minimal_part_is_valid(self):
        part = validate(good(), "x")
        self.assertEqual(part.id, "alpha")
        self.assertTrue(part.default_on)
        self.assertEqual(part.python, "3.12")

    def test_bad_things_are_refused_in_plain_words(self):
        for over, word in [({"id": "Bad Id"}, "id"), ({"extra": 1}, "unknown"), ({"platforms": []}, "platforms"),
                           ({"python": "x"}, "python"), ({"requirements": "../x.txt"}, "inside"),
                           ({"stop": {"kind": "mutex", "value": "Local\\A"}}, "mutex"),
                           ({"keys": [{"env": "PATH", "need": "required", "why": "x"}]}, "allowed"),
                           ({"keys": [{"env": "ABC_KEY", "need": "maybe", "why": "x"}]}, "required or optional"),
                           ({"source": {"github": "nope"}}, "owner/repo"),
                           ({"start": []}, "start"), ({"needs": ["alpha"]}, "needs")]:
            with self.assertRaises(ContractError, msg=str(over)) as cm:
                validate(good(**over), "x")
            self.assertIn(word, str(cm.exception))
        with self.assertRaises(ContractError):
            validate({"id": "alpha"}, "x")

    def test_source_is_optional_and_checked(self):
        part = validate(good(source={"github": "someone/repo"}), "x")
        self.assertEqual(part.source, {"github": "someone/repo"})

    def test_load_parts_finds_two_levels_and_skips_private_folders(self):
        with temp_root() as tmp:
            root = Path(tmp)
            write_part(root, "jarvis")
            write_part(root, "agents/guardian")
            write_part(root, "agents/_template")
            write_part(root, "data/hidden")
            write_part(root, "venvs/x")
            parts, problems = load_parts(root)
            self.assertEqual(sorted(p.id for p in parts), ["guardian", "jarvis"])
            self.assertEqual(problems, [])

    def test_a_broken_part_is_reported_and_left_out(self):
        with temp_root() as tmp:
            root = Path(tmp)
            write_part(root, "good")
            (root / "bad").mkdir()
            (root / "bad" / "suite.json").write_text("{not json", encoding="utf-8")
            write_part(root, "needy", needs=["missing"])
            write_part(root, "dup/one", id="good")
            parts, problems = load_parts(root)
            self.assertEqual([p.id for p in parts], ["good"])
            self.assertEqual(len(problems), 3)

    def test_jarvis_suite_json_in_the_repo_is_valid(self):
        data = json.loads((ROOT / "suite.json").read_text(encoding="utf-8"))
        part = validate(data, ROOT)
        self.assertEqual(part.id, "jarvis")
        self.assertEqual(part.running["value"], "Local\\JarvisVoiceAssistant")
        self.assertEqual(part.stop, {"kind": "event", "value": "Local\\JarvisStop"})
        self.assertIsNone(part.stop_fallback)      # the venv stop replaced the "-m jarvis" kill (2026-12-04)
        self.assertEqual(part.platforms, ["windows"])
        need = {k["env"]: k["need"] for k in part.keys}
        self.assertEqual(need["ANTHROPIC_API_KEY"], "required")
        for env in ("ELEVENLABS_API_KEY", "JARVIS_TELEGRAM_TOKEN", "JARVIS_SINRIC_API_KEY"):
            self.assertEqual(need[env], "optional")


class ModeTests(unittest.TestCase):
    def test_open_friend_and_half_copied(self):
        with temp_root() as tmp:
            d = Path(tmp)
            self.assertEqual(mode(d), "open")
            (d / "activation_public.json").write_text("{}", encoding="utf-8")
            with self.assertRaises(ModeError):
                mode(d)
            (d / "invite.json").write_text("{}", encoding="utf-8")
            self.assertEqual(mode(d), "friend")
            (d / "activation_public.json").unlink()
            with self.assertRaises(ModeError):
                mode(d)


class PlanTests(unittest.TestCase):
    def setUp(self):
        self.tmp = temp_root()
        self.root = Path(self.tmp.name)
        write_part(self.root, "jarvis", at_sign_in=True, setup=[["python", "scripts/x.py"]])
        write_part(self.root, "agents/win-only", platforms=["windows"], default_on=False)
        write_part(self.root, "agents/mac-only", platforms=["mac"])
        self.parts, _ = load_parts(self.root)
        self.layout = Layout(self.root)

    def tearDown(self):
        self.tmp.cleanup()

    def test_defaults_and_platform_skip_with_a_note(self):
        plan = build_plan(self.parts, self.layout, "windows", None, user="PC\\me")
        self.assertEqual(plan.selected, ["jarvis"])
        plan = build_plan(self.parts, self.layout, "windows", ["jarvis", "mac-only"], user="PC\\me")
        self.assertEqual(plan.selected, ["jarvis"])
        self.assertTrue(any("mac-only" == pid for pid, _ in plan.skipped))

    def test_steps_in_order_with_the_part_venv(self):
        plan = build_plan(self.parts, self.layout, "windows", ["jarvis"], user="PC\\me")
        ids = [s.id for s in plan.steps]
        self.assertEqual(ids, ["runtime:vc", "venv:jarvis", "deps:jarvis",
                               setup_id("jarvis", ["python", "scripts/x.py"]), "task:jarvis"])
        setup = plan.steps[3].argv
        self.assertTrue(setup[0].endswith("python.exe") and "venvs" in setup[0])
        task = plan.steps[4]
        self.assertEqual(task.task, tasks.task_name("jarvis"))
        self.assertIn("<LogonTrigger>", task.xml)
        self.assertIn("pythonw.exe", task.xml)

    def test_friend_mode_adds_the_hourly_check_task(self):
        plan = build_plan(self.parts, self.layout, "windows", ["jarvis"], friend=True, user="PC\\me")
        check = [s for s in plan.steps if s.id == "task:check"]
        self.assertEqual(len(check), 1)
        self.assertIn("PT1H", check[0].xml)
        self.assertIn("suite", check[0].xml)
        open_plan = build_plan(self.parts, self.layout, "windows", ["jarvis"], friend=False, user="PC\\me")
        self.assertFalse([s for s in open_plan.steps if s.id == "task:check"])

    def test_no_tasks_off_windows(self):
        plan = build_plan(self.parts, self.layout, "linux", ["jarvis"], user="x")
        self.assertEqual(plan.selected, [])      # the part says windows only
        self.assertTrue(plan.skipped)

    def test_resolve_argv_leaves_other_programs_alone(self):
        part = self.parts[0]
        self.assertEqual(resolve_argv(part, ["git", "pull"], self.layout, "windows"), ["git", "pull"])



class TaskCommandsParse(unittest.TestCase):
    """Every task the Suite registers must be a command the Suite's own parser accepts (the hourly check once put
    --root after the command, so argparse refused it every hour and the kill switch never ran)."""

    def test_every_suite_task_parses_and_friend_sign_in_goes_through_the_gate(self):
        from suite.cli import _parser
        with temp_root() as t:
            root = Path(t)
            write_part(root, "jarvis", at_sign_in=True)
            parts, _ = load_parts(root)
            plan = build_plan(parts, Layout(root), "windows", ["jarvis"], friend=True, user="PC\\me",
                              python_exe="C:/Python312/python.exe")
            tasks_ = {s.id: s for s in plan.steps if s.kind == "task"}
            self.assertEqual(set(tasks_), {"task:jarvis", "task:check"})
            for step in tasks_.values():
                self.assertTrue(step.argv[0].endswith("pythonw.exe"))
                args = _parser().parse_args(step.argv[step.argv.index("suite") + 1:])
                self.assertEqual(args.root, str(root))
            self.assertEqual(_parser().parse_args(tasks_["task:jarvis"].argv[5:]).cmd, "start")
            self.assertIn("<LogonTrigger>", tasks_["task:check"].xml)
            self.assertIn("<Delay>PT2M</Delay>", tasks_["task:check"].xml)      # after the network is up
            self.assertNotIn("<Delay>", tasks_["task:jarvis"].xml)
            # parts start at normal priority (a task's default 7 is below normal); the check keeps the default
            self.assertIn("<Priority>4</Priority>", tasks_["task:jarvis"].xml)
            self.assertNotIn("<Priority>", tasks_["task:check"].xml)
            open_plan = build_plan(parts, Layout(root), "windows", ["jarvis"], friend=False, user="PC\\me")
            sign_in = next(s for s in open_plan.steps if s.id == "task:jarvis")
            self.assertTrue(sign_in.argv[0].endswith("pythonw.exe") and "venvs" in sign_in.argv[0])


if __name__ == "__main__":
    unittest.main()
