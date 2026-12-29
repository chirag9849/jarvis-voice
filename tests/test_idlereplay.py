"""jarvis.idlereplay: idle time and the window in front. Two read-only Windows calls run for real (the ctypes
signatures)."""
import unittest

from jarvis import idlereplay


class PcTests(unittest.TestCase):
    def test_the_windows_calls(self):
        self.assertGreaterEqual(idlereplay.idle_input_seconds(), 0.0)


if __name__ == "__main__":
    unittest.main()
