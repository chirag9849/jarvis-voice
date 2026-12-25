"""Carrying out the plan, the keys, and the status and setup checks. A fake World only."""
import contextlib
import io
import json
import unittest
from pathlib import Path

from suite import cli, status
from suite.context import make_ctx
from suite.keys import KeyProblem, key_rows, save_key
from suite.plan import apply_plan, build_plan, setup_id
from suite.state import State
from suite.world import Ran

from tests.suite_fakes import FakeWorld, temp_root, write_part

KEYS = [{"env": "ANTHROPIC_API_KEY", "need": "required", "why": "Thinks."},
        {"env": "OTHER_API_KEY", "need": "optional", "why": "Extra."}]


class Base(unittest.TestCase):
    def setUp(self):
        self.tmp = temp_root()
        self.root = Path(self.tmp.name)
        write_part(self.root, "jarvis", at_sign_in=True, keys=KEYS, setup=[["python", "tools/setup.py"]],
                   stop={"kind": "command", "value": ["stopper", "now"]})
        write_part(self.root, "sb", stop={"kind": "event", "value": "Local\\SbStop"},
                   running={"kind": "mutex", "value": "Local\\SbRun"})
        self.world = FakeWorld()
        self.ctx = make_ctx(self.root, self.world, self.root / "suite")

    def tearDown(self):
        self.tmp.cleanup()

    def apply(self, select=("jarvis", "sb"), **kw):
        plan = build_plan(self.ctx.parts, self.ctx.layout, "windows", list(select), user="PC\\me")
        # the venv "exists" once it has been made
        def hook(argv, cwd, inp):
            if argv[1:3] == ["-m", "venv"]:
                py = self.ctx.layout.venv_python(Path(argv[3]).name, "windows")
                py.parent.mkdir(parents=True, exist_ok=True)
                py.write_text("", encoding="utf-8")
                py.with_name("pythonw.exe").write_text("", encoding="utf-8")
                (self.ctx.layout.venv(Path(argv[3]).name) / "pyvenv.cfg").write_text("home = C:\\Python312\n")
            return None
        self.world.run_hook = hook
        res = apply_plan(self.world, plan, self.ctx.layout, self.ctx.parts, say=lambda *_: None, **kw)
        self.ctx.state.record_install("windows", plan.selected, "py", self.world.now())
        return res


class ApplyTests(Base):
    def test_apply_makes_everything_and_second_run_skips(self):
        res = self.apply()
        self.assertEqual(res, {"jarvis": "ok", "sb": "ok"})
        first = len(self.world.ran)
        self.assertIn("Suite - jarvis", self.world.tasks)
        self.assertEqual(State(self.ctx.layout).part("jarvis")["setup_done"],
                         [setup_id("jarvis", ["python", "tools/setup.py"])])
        self.apply()
        again = [r["argv"] for r in self.world.ran[first:]]
        # nothing ran again but the quick look that each venv's Python starts and has pip
        self.assertEqual(again, [[str(self.ctx.layout.venv_python(p, "windows")), "-c", "import pip"]
                                 for p in ("jarvis", "sb")])
        first = len(self.world.ran)
        self.apply(force=True)
        self.assertGreater(len(self.world.ran), first)

    def test_a_failed_step_stops_that_part_only(self):
        self.world.run_hook = lambda argv, cwd, inp: Ran(1, "boom") if "pip" in argv and "jarvis" in " ".join(
            argv) else None
        plan = build_plan(self.ctx.parts, self.ctx.layout, "windows", ["jarvis", "sb"], user="x")
        res = apply_plan(self.world, plan, self.ctx.layout, self.ctx.parts, say=lambda *_: None)
        self.assertNotEqual(res["jarvis"], "ok")
        self.assertEqual(res["sb"], "ok")

    def test_old_python_is_a_plain_message(self):
        self.world.pyver = (3, 9, 0)
        res = self.apply()
        self.assertIn("needs Python 3.12", res["jarvis"])

    def test_an_unchanged_task_is_not_registered_again(self):
        # An update runs without administrator rights, and Windows may refuse to overwrite a task the elevated
        # install made. Re-registering every unchanged task made each such update end "half updated".
        registered = []
        real = self.world.task_register
        self.world.task_register = lambda name, xml: registered.append(name) or real(name, xml)
        self.apply()
        self.assertEqual(registered, ["Suite - jarvis"])
        self.world.task_ok = False                       # Windows would now refuse an overwrite
        self.assertEqual(self.apply(), {"jarvis": "ok", "sb": "ok"})
        self.assertEqual(registered, ["Suite - jarvis"])
        del self.world.tasks["Suite - jarvis"]           # deleted by hand: made again
        self.world.task_ok = True
        self.apply()
        self.assertEqual(registered, ["Suite - jarvis"] * 2)
        write_part(self.root, "jarvis", at_sign_in=True, keys=KEYS, setup=[["python", "tools/setup.py"]],
                   stop={"kind": "command", "value": ["stopper", "now"]}, start=["pythonw", "-m", "thing", "--new"])
        self.ctx = make_ctx(self.root, self.world, self.root / "suite")
        self.apply()                                     # its command changed: registered once more
        self.assertEqual(registered, ["Suite - jarvis"] * 3)
        self.apply(force=True)
        self.assertEqual(len(registered), 4)

    def test_task_refused_is_reported(self):
        self.world.task_ok = False
        res = self.apply()
        self.assertIn("administrator", res["jarvis"])


class KeyTests(Base):
    def test_rows_and_save(self):
        rows = {r["env"]: r for r in key_rows(self.ctx.parts, self.world)}
        self.assertEqual(rows["ANTHROPIC_API_KEY"]["need"], "required")
        self.assertFalse(rows["ANTHROPIC_API_KEY"]["saved"])
        save_key(self.world, self.ctx.parts, "ANTHROPIC_API_KEY", "  sk-test  ")
        self.assertEqual(self.world.env["ANTHROPIC_API_KEY"], "sk-test")
        self.assertTrue(key_rows(self.ctx.parts, self.world)[0]["saved"])

    def test_bad_keys_are_refused(self):
        for env, value in [("NOT_ASKED_FOR", "x"), ("ANTHROPIC_API_KEY", ""), ("ANTHROPIC_API_KEY", "a\nb"),
                           ("ANTHROPIC_API_KEY", "x" * 700)]:
            with self.assertRaises(KeyProblem):
                save_key(self.world, self.ctx.parts, env, value)
        self.assertEqual(self.world.env, {})

    def test_key_value_never_in_a_command(self):
        save_key(self.world, self.ctx.parts, "ANTHROPIC_API_KEY", "sk-secret")
        self.assertFalse([r for r in self.world.ran if "sk-secret" in json.dumps(r)])


class StatusTests(Base):
    def test_checks_before_and_after(self):
        self.apply()
        by = {c["id"]: c for c in status.checks(self.ctx)}
        self.assertEqual(by["venv:jarvis"]["status"], "OK")
        self.assertEqual(by["key:ANTHROPIC_API_KEY"]["status"], "NOT YET")
        self.assertEqual(by["key:OTHER_API_KEY"]["status"], "OPTIONAL")
        self.assertEqual(by["task:jarvis"]["status"], "OK")
        self.assertEqual(by["setup:jarvis"]["status"], "OK")

    def test_start_needs_key_then_starts_and_stops(self):
        self.apply()
        jarvis, sb = self.ctx.part("jarvis"), self.ctx.part("sb")
        jarvis.without_keys = ""                            # an app like every other: the real Jarvis may start without
        ok, words = status.start_part(self.ctx, jarvis)
        self.assertFalse(ok)
        self.assertIn("Claude API key", words)             # the plain name, never the variable's
        self.world.env["ANTHROPIC_API_KEY"] = "k"
        self.world.on_spawn = lambda w, argv: w.mutexes.add("Local\\JarvisVoiceAssistant")
        self.world.on_spawn = lambda w, argv: w.mutexes.add("Local\\SbRun")
        ok, words = status.start_part(self.ctx, sb)
        self.assertTrue(ok, words)
        self.assertTrue(self.world.spawned[-1]["argv"][0].endswith("pythonw.exe"))
        self.assertEqual(status.statuses(self.ctx)["parts"][1]["status"], "running")
        self.world.event_ok = True
        self.world.events.clear()
        orig = self.world.event_signal

        def signal(name):
            self.world.mutexes.discard("Local\\SbRun")
            return orig(name)
        self.world.event_signal = signal
        ok, words = status.stop_part(self.ctx, sb)
        self.assertTrue(ok, words)
        self.assertEqual(self.world.events, ["Local\\SbStop"])

    def test_stop_by_command(self):
        self.apply()
        jarvis = self.ctx.part("jarvis")
        self.world.mutexes.add("Local\\ThingRunning")

        def hook(argv, cwd, inp):
            if argv[0] == "stopper":
                self.world.mutexes.discard("Local\\ThingRunning")
            return None
        self.world.run_hook = hook
        ok, words = status.stop_part(self.ctx, jarvis)
        self.assertTrue(ok, words)

    def test_statuses_off_without_install_choose_nothing(self):
        data = status.statuses(self.ctx)
        self.assertEqual(data["parts"], [])
        self.assertEqual(data["mode"], "open")

    def test_fix_runs_only_that_part_and_saves_a_key(self):
        self.apply()
        self.world.ran.clear()
        done = status.fix(self.ctx, "key:ANTHROPIC_API_KEY", lambda p: None, lambda p: "sk-x", lambda *_: None)
        self.assertTrue(done)
        self.assertEqual(self.world.env["ANTHROPIC_API_KEY"], "sk-x")
        self.assertFalse(status.fix(self.ctx, "nonsense:1", lambda p: None, lambda p: None, lambda *_: None))


class SetupStepsByContent(unittest.TestCase):
    """A setup step a later version puts in front runs on the update; the old step is not run twice."""

    def test_an_inserted_first_step_runs_on_update(self):
        with temp_root() as t:
            root = Path(t)
            write_part(root, "jarvis", setup=[["python", "scripts/setup_models.py"]])
            world = FakeWorld()
            ctx = make_ctx(root, world, root / "suite")
            plan = build_plan(ctx.parts, ctx.layout, "windows", ["jarvis"])
            apply_plan(world, plan, ctx.layout, ctx.parts, say=lambda *_: None)
            write_part(root, "jarvis", setup=[["python", "-c", "make config"], ["python", "scripts/setup_models.py"]])
            ctx = make_ctx(root, world, root / "suite")
            world.ran.clear()
            plan = build_plan(ctx.parts, ctx.layout, "windows", ["jarvis"])
            apply_plan(world, plan, ctx.layout, ctx.parts, say=lambda *_: None)
            setup_runs = [r["argv"][1:] for r in world.ran if r["argv"][1:2] in (["-c"], ["scripts/setup_models.py"])]
            self.assertEqual(setup_runs, [["-c", "make config"]])


class RemoveTests(Base):
    """`python -m suite remove`: stop the apps, delete only the tasks this install registered, keep files and keys."""

    def remove(self):
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            code = cli.main(["--root", str(self.root), "remove"], world=self.world, stdin=io.StringIO(""),
                            suite_dir=self.root / "suite")
        return code, out.getvalue()

    def test_remove_stops_the_apps_and_deletes_only_the_suites_tasks(self):
        self.apply()
        self.world.tasks["Someone else's task"] = "<x/>"
        self.world.tasks["Suite - sb"] = "<x/>"            # sb never had a sign-in task from this install
        self.world.env["ANTHROPIC_API_KEY"] = "sk-test-value"
        self.world.mutexes.add("Local\\SbRun")
        self.world.run_hook = None
        code, out = self.remove()
        self.assertEqual(code, 0, out)
        self.assertEqual(sorted(self.world.tasks), ["Someone else's task", "Suite - sb"])
        self.assertIn("Local\\SbStop", self.world.events)
        self.assertNotIn("sk-test-value", out)
        self.assertIn("ANTHROPIC_API_KEY", out)
        self.assertIn(str(self.root), out)
        self.assertEqual(State(self.ctx.layout).read()["selected"], [])

    def test_a_task_windows_keeps_is_still_found_by_a_second_run(self):
        # The first run without administrator rights is refused; it must not forget the task, or the advised
        # second run as administrator would say "removed" while the task is still there.
        self.apply()
        self.world.task_remove = lambda name: False
        code, out = self.remove()
        self.assertEqual(code, 1)
        self.assertIn("Suite - jarvis", out)
        self.assertIn("administrator", out)
        self.assertEqual(State(self.ctx.layout).read()["selected"], ["jarvis", "sb"])
        del self.world.task_remove                         # the FakeWorld's own, which works
        code, out = self.remove()
        self.assertEqual(code, 0, out)
        self.assertNotIn("Suite - jarvis", self.world.tasks)

    def test_remove_finds_tasks_of_parts_a_later_install_left_out(self):
        write_part(self.root, "sb", at_sign_in=True, stop={"kind": "event", "value": "Local\\SbStop"},
                   running={"kind": "mutex", "value": "Local\\SbRun"}, task_name="Sub-Agent 07 - Sb")
        self.ctx = make_ctx(self.root, self.world, self.root / "suite")
        self.apply()
        self.assertIn("Sub-Agent 07 - Sb", self.world.tasks)
        self.apply(select=("jarvis",))                      # "selected" is now jarvis only
        (self.root / "sb" / "suite.json").unlink()            # and sb's folder is gone
        self.assertEqual(self.remove()[0], 0)
        self.assertEqual(self.world.tasks, {})

    def test_an_app_no_longer_ticked_stops_starting_at_sign_in(self):
        # A second install with fewer apps ticked: the app left out is not in the window any more, so its sign-in
        # task must not keep starting it, and a copy that is running is stopped.
        write_part(self.root, "sb", at_sign_in=True, stop={"kind": "event", "value": "Local\\SbStop"},
                   running={"kind": "mutex", "value": "Local\\SbRun"})
        self.world.run_hook = None
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            self.assertEqual(cli.main(["--root", str(self.root), "apply", "--select", "jarvis", "sb"],
                                      world=self.world, suite_dir=self.root / "suite"), 0, out.getvalue())
        self.assertEqual(sorted(self.world.tasks), ["Suite - jarvis", "Suite - sb"])
        self.world.mutexes.add("Local\\SbRun")
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            self.assertEqual(cli.main(["--root", str(self.root), "apply", "--select", "jarvis"],
                                      world=self.world, suite_dir=self.root / "suite"), 0, out.getvalue())
        self.assertEqual(sorted(self.world.tasks), ["Suite - jarvis"])
        self.assertIn("Local\\SbStop", self.world.events)
        self.assertIn("no longer starts when you sign in", out.getvalue())
        self.assertFalse(State(self.ctx.layout).part("sb").get("task"))

    def test_remove_with_nothing_installed_is_quiet_and_fine(self):
        code, out = self.remove()
        self.assertEqual(code, 0)
        self.assertIn("removed", out)


if __name__ == "__main__":
    unittest.main()
