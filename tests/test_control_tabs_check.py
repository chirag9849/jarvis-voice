"""scripts/control_tabs_check.py: its judge can say yes and no. The run itself needs Windows."""
import importlib.util
import unittest
from pathlib import Path
from types import SimpleNamespace as NS

spec = importlib.util.spec_from_file_location("control_tabs_check", Path(__file__).resolve().parent.parent / "scripts" / "control_tabs_check.py")
check = importlib.util.module_from_spec(spec)
spec.loader.exec_module(check)


def tabs(*names, showing=0):
    return [{"title": f"{n} ab12", "showing": i == showing} for i, n in enumerate(names)]


class Judge(unittest.TestCase):
    def bad(self, *a):
        return [what for what, ok in check.judge("ab12", *a) if not ok]

    def test_yes_and_no(self):
        all3, two = tabs("Tea", "Rain", "Lamp"), tabs("Tea", "Lamp")
        self.assertEqual(self.bad(all3, True, two), [])
        self.assertEqual(len(self.bad([], False, [])), 4)                       # nothing could be read
        self.assertEqual(len(self.bad(tabs("Rain", "Tea", "Lamp"), True, two)), 1)
        self.assertEqual(len(self.bad(tabs("Tea", "Rain", "Lamp", showing=9), True, two)), 1)
        self.assertEqual(len(self.bad(all3, True, tabs("Tea"))), 1)             # it closed one too many

    def test_only_a_close_button_is_pressed(self):
        hit = []
        c = lambda kind, name: NS(ControlTypeName=kind, Name=name, GetInvokePattern=lambda: NS(Invoke=lambda: hit.append(name)))
        self.assertTrue(check.close_own({"tab": NS(GetChildren=lambda: [c("ButtonControl", "Mute tab"), c("ButtonControl", "Close tab")])}))
        self.assertFalse(check.close_own({"tab": NS(GetChildren=lambda: [c("TextControl", "Close tab"), c("ButtonControl", "Disclose")])}))
        self.assertEqual(hit, ["Close tab"])


if __name__ == "__main__":
    unittest.main()
