"""Control mode, the gate's table (control_gate.TOOLS): every tool and feature action it can start stands there with
its effect, and "click that" goes at once only where the button's words prove what it does. Nothing real is touched."""
import re
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(Path(__file__).resolve().parent))
import unittest  # noqa: E402
from jarvis import control_brain as cb, control_gate as gate, extras
from jarvis.control_kinds import Risk  # noqa: E402

SRC = Path(cb.__file__).parent


class TheTable(unittest.TestCase):

    def test_every_feature_is_in_it(self):
        self.assertGreater(len(extras.actions()), 35)
        self.assertEqual([a for a in extras.actions() if a not in gate.TOOLS], [])

    def test_every_action_of_a_feature_is_in_it(self):
        for name, module, key in (("routine", "routines", "op"), ("later", "mediaextra", "do"), ("labels", "labels", "op"),
                                  ("stream_profile", "profiles", "op")):
            said = set(re.findall(rf'"{key}": "(\w+)"|\b{key} == "(\w+)"', (SRC / f"{module}.py").read_text("utf-8")))
            with self.subTest(name):
                values = {a or b for a, b in said}
                self.assertTrue(values)
                self.assertEqual(values - set(gate.TOOLS[name][1]) - {"on", "off"}, set())       # those two: away

        from jarvis import telegram_link
        self.assertEqual(set(telegram_link.OPS) - set(gate.TOOLS["telegram"][1]), set())

    def test_a_modules_enable_takes_its_settings_first(self):
        import importlib
        import inspect
        for name in extras.MODULES:
            fn = getattr(importlib.import_module(f"jarvis.{name}"), "enable", None)
            with self.subTest(name):
                self.assertNotIn(next(iter(inspect.signature(fn).parameters)) if fn else "", ("hooks", "tools", "browser", "memory"))

    def test_what_is_missing_asks(self):
        for name, args in (("frobnicate", {}), ("telegram", {"op": "forward"}), ("browser", {"op": "submit"}), ("routine", {})):
            with self.subTest(name):
                self.assertIsInstance(gate.tool(name, args), Risk)


if __name__ == "__main__":
    unittest.main()
