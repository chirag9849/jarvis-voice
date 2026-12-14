"""The Microsoft Visual C++ runtime step (Sandbox pass 2, 2026-12-10): a fresh Windows lacks it and onnxruntime cannot
load, so the Suite checks it first and installs it only when missing. Fakes only: nothing is downloaded or run."""
import unittest
from pathlib import Path

from suite.contract import load_parts
from suite.layout import Layout
from suite.plan import RUNTIME_STEP, apply_plan, build_plan
from suite.world import vc_exit_ok
from tests.suite_fakes import FakeWorld, temp_root, write_part


class RuntimeStepTests(unittest.TestCase):
    def setUp(self):
        self.tmp = temp_root()
        self.root = Path(self.tmp.name)
        write_part(self.root, "jarvis", at_sign_in=True)
        self.parts, _ = load_parts(self.root)
        self.layout = Layout(self.root)

    def tearDown(self):
        self.tmp.cleanup()

    def plan(self, platform="windows", **kw):
        return build_plan(self.parts, self.layout, platform, ["jarvis"], user="PC\\me", **kw)

    def test_windows_plan_checks_the_runtime_first(self):
        self.assertEqual(self.plan().steps[0].id, RUNTIME_STEP)

    def test_not_on_mac_or_in_a_run_without_setup(self):
        self.assertNotIn(RUNTIME_STEP, [s.id for s in self.plan("mac").steps])
        self.assertNotIn(RUNTIME_STEP, [s.id for s in self.plan(skip_setup=True).steps])

    def run_plan(self, world):
        rows = []
        results = apply_plan(world, self.plan(friend=True), self.layout, self.parts, lambda _t: None,
                             on_step=lambda step, state, why="": rows.append((step.id, state)))
        return results, rows

    def test_present_runtime_is_left_alone(self):
        world = FakeWorld()
        results, rows = self.run_plan(world)
        self.assertEqual(world.vc_installs, 0)
        self.assertIn((RUNTIME_STEP, "done"), rows)
        self.assertEqual(results.get("jarvis"), "ok")

    def test_missing_runtime_is_installed_once(self):
        world = FakeWorld()
        world.vc_ok = False
        results, rows = self.run_plan(world)
        self.assertEqual(world.vc_installs, 1)
        self.assertIn((RUNTIME_STEP, "done"), rows)

    def test_a_failed_install_is_shown_and_the_apps_still_install(self):
        world = FakeWorld()
        world.vc_ok = False
        world.vc_answer = (False, "Windows did not get permission to install it.")
        results, rows = self.run_plan(world)
        self.assertIn((RUNTIME_STEP, "failed"), rows)
        self.assertIn("voice training", results[""])
        self.assertIn("permission", results[""])
        self.assertEqual(results.get("jarvis"), "ok")
        self.assertIn(("task:check", "done"), rows)       # the suite's own step is not skipped

    def test_installer_exit_codes(self):
        for code in (0, 3010, 1638):
            self.assertTrue(vc_exit_ok(code))
        for code in (1, 1602, 740):
            self.assertFalse(vc_exit_ok(code))


if __name__ == "__main__":
    unittest.main()
