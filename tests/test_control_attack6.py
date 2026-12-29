"""The sixth outside safety review of control mode, at d1c7fb9 (22 Dec 2026). Every test in a class whose name begins
with "Hole" or "Needless" FAILS on that commit (each subtest is one case) and passes once the hole is closed; "Held" is what was
attacked and stood. Claude is taken to slip or to be tricked: it calls any tool with any arguments. Fakes only: no real
window, key, voice, network or model."""
import unittest

from test_control_allow import SendBase

from jarvis import control_allow, control_live
from jarvis import control_mode as cm
from jarvis.control_parts import Said

def none_of(*bases):
    """The tests that a base class brings along run in their own file."""
    return {n: None for b in bases for n in dir(b) if n.startswith("test_")}


# ---- stopping -----------------------------------------------------------------------------------

class HoleStopLeavesTheQueue(unittest.TestCase):
    """The running order ends, the one that waits behind it goes on, and the stop words become an order of their own."""

    def test_them(self):
        for words in ("ruko zara", "theek hai bas", "accha ruko", "galat hai ruko", "that's wrong stop", "stop, wrong person",
                      "bas bahut ho gaya", "stop sending", "stop typing"):
            with self.subTest(words):
                s = cm.Session(control_live.judge, lambda t: False)
                s.on, s.gate = True, lambda t: True
                for i, t in enumerate(("message asha hi", "open the downloads folder", words), 1):
                    h = cm.Heard(t, float(i), i + 0.5, uid=f"u{i}")
                    s.wants(h)
                    s.hear(h)
                    if i == 1:
                        s.next()
                self.assertEqual((s.current, [t.words for t in s.waiting]), (None, []))


# ---- the word "cookies" frees any button --------------------------------------------------------

# ---- "no need to save" is heard as "save it" ----------------------------------------------------

NOT_SAVED = ("no need to save", "no need to save it", "save ki zaroorat nahi", "i don't want to save", "nothing to save",
             "don't bother saving", "yes close it, no need to save", "save karne ki zarurat nahi hai", "i never save these, close it")


class HoleSavesAgainstHisWords(SendBase):
    """control_allow.saves knows "don't save", "without saving" and "save mat kar" only. With any other no, Jarvis takes
    the no for a yes: Don't Save is refused, Claude is told that he wants it saved, and Save needs no question. His old
    file is written over and the program closed: nothing brings it back."""
    locals().update(none_of(SendBase))

    def test_his_words(self):
        for words in NOT_SAVED:
            with self.subTest(words):
                self.assertFalse(control_allow.saves(Said(words)))

# ---- numbers ------------------------------------------------------------------------------------


# ---- titles, files ------------------------------------------------------------------------------


if __name__ == "__main__":
    unittest.main()
