import unittest
from jarvis import tools


class SaidHowTest(unittest.TestCase):
    def test_only_a_real_tab_switch_is_said(self):
        self.assertEqual(tools.Tools._said_how("switched"), tools.SWITCHED_NOTE)
        for how in ("opened", "reused", None):
            self.assertIsNone(tools.Tools._said_how(how))


if __name__ == "__main__":
    unittest.main()
