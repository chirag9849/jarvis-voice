"""The keys and clicks that Windows gets from control mode's desk (jarvis/control_hands.py), with a fake Windows."""
import unittest
from unittest import mock

from jarvis import agent
from jarvis.control_hands import Desk


class Keys(unittest.TestCase):
    def test_what_windows_gets_is_never_left_held(self):
        d, sent, at = object.__new__(Desk), [], []

        def send(keys):
            sent.append([k.u.mi.dwFlags if k.type == agent.INPUT_MOUSE else
                         (k.u.ki.wVk, bool(k.u.ki.dwFlags & agent.KEYUP)) for k in keys])
        d.set_cursor = lambda x, y: at.append((x, y))
        with mock.patch.object(agent, "_send", send), \
                mock.patch.object(agent, "_u32", mock.MagicMock(
                    MapVirtualKeyW=lambda *a: 0)):
            self.assertEqual(d.type_text("hello", lambda: len(sent) == 3), 3)
            self.assertEqual(len(sent), 3)
            sent.clear()
            d.type_text("a\nb")
            self.assertEqual([len(s) for s in sent], [2, 4, 2])                # Shift+Enter: a bare Enter sends in ChatGPT
            sent.clear()
            self.assertFalse(d.click(5, 5, 1, lambda: True))
            self.assertEqual(sent, [])
            sent.clear()
            d.press(["ctrl", "shift"], "delete")
            self.assertEqual([up for _, up in sent[0]], [False, False, False, True, True, True])
            sent.clear()

            def half(keys):
                send(keys)
                if len(keys) > 1:
                    raise RuntimeError("Windows took 2 of 4 inputs")
            agent._send = half
            with self.assertRaises(RuntimeError):
                d.press(["ctrl"], "s")
            self.assertEqual(sent[1:], [[(agent.VK["ctrl"], True)]])
