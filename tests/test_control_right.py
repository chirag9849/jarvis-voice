"""Control mode: a right click, and the menu it brings up (owner, 23 Dec 2026: "Why isn't it able to do right-click?").
Made-up desks and screens only: no real window, mouse, key or model."""
import types
import unittest

from jarvis import agent, control_hands as ch

ITEM, ROW, POPUP = "MenuItemControl", "ListItemControl", 77
FOLDER = ["explorer.exe", "Downloads", "", (0, 0, 1200, 900)]


class RealClick(unittest.TestCase):
    def test_the_right_button_goes_down_and_up(self):
        sent, desk = [], ch.Desk.__new__(ch.Desk)
        desk.set_cursor = lambda x, y: None
        for a, b in ((agent, types.SimpleNamespace(
                INPUT=lambda type: types.SimpleNamespace(u=types.SimpleNamespace()), INPUT_MOUSE=0,
                _MOUSEINPUT=lambda *a: a[3], _send=lambda es: sent.append([e.u.mi for e in es]))),):
            for k, v in vars(b).items():
                self.addCleanup(setattr, a, k, getattr(a, k))
                setattr(a, k, v)
        desk.click(1, 2, 1, None, right=True)
        desk.click(1, 2, 1)
        desk.click(1, 2, 1, lambda: True, right=True)
        self.assertEqual(sent, [[0x0008, 0x0010], [0x0002, 0x0004]])


if __name__ == "__main__":
    unittest.main()
