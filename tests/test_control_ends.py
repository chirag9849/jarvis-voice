"""Control mode while a switch off waits (jarvis.whenends): "cancel that" is what its box tells him to say, and
went to Claude, which can't drop it (25 Dec 2026). Nothing real is heard or switched."""
import unittest
from types import SimpleNamespace
from unittest import mock

from jarvis import extras, whenends
from test_control_talk import TalkBase

class NoToTheSwitchOff(TalkBase):
    def setUp(self):
        super().setUp()
        real = self.app._plan_for
        for p in (mock.patch.object(extras, "_on", True), mock.patch.object(extras, "modules", return_value=[whenends]),
                  mock.patch.object(self.app, "_extras_on", lambda: True), mock.patch.object(whenends, "_on", True),
                  mock.patch("jarvis.fastlane.enabled", lambda: False), mock.patch.object(whenends, "_watch", None),
                  mock.patch.object(whenends.WORLD, "wake", create=True), mock.patch.object(whenends.WORLD, "unwarn", create=True),
                  mock.patch.object(self.app, "_plan_for",
                                    lambda n, a: whenends.plan(n, a) if n == "ends_off" else real(n, a))):
            p.start()
            self.addCleanup(p.stop)

    def warn(self):
        whenends._watch = SimpleNamespace(phase="counting", scene="popcorn", noun="", seen=whenends.WORLD.now())

    def test_terminate_during_the_warning(self):
        self.begin()
        self.warn()
        self.app.control.stop_word()
        self.assertFalse(whenends.armed())

    def test_any_other_words_close_a_routines_question(self):
        from jarvis import routines
        self.begin()
        for text, left in (("what timers are running", False), ("open Netflix", False), ("yes", True)):
            with mock.patch.object(routines, "_del_pending", {"name": "x", "at": routines._clock()}):
                self.talk.local(text, None)
                self.assertEqual(routines.waiting(), left, text)

    def test_with_nothing_waiting_it_is_as_before(self):
        self.begin()
        for text in ("cancel that", "don't switch it off"):
            self.assertIsNone(self.talk.local(text, None), text)


if __name__ == "__main__":
    unittest.main()
