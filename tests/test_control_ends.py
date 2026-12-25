"""Control mode while a switch off waits (jarvis.whenends): "cancel that" is what its box tells him to say, and
went to Claude, which can't drop it (25 Dec 2026). Nothing real is heard or switched."""
import unittest
from types import SimpleNamespace
from unittest import mock

import fake_tools  # noqa: F401
from jarvis import extras, whenends
from test_control_talk import TalkBase

SAY = [("say", {"text": "ok"})]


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

    def test_a_no_drops_it_without_claude(self):
        self.begin()
        for text in ("cancel that", "don't switch it off", "never mind that", "keep popcorn on"):
            self.warn()
            self.tell(text, SAY)
            self.assertFalse(whenends.armed(), text)
        self.assertEqual(self.claude.requests, [])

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

    def test_what_he_starts_in_control_mode_is_no_end(self):
        """The app's record of his last command stays empty in control mode (25 Dec 2026)."""
        from jarvis import control_talk
        ui = SimpleNamespace(talk=SimpleNamespace(control=SimpleNamespace(hold_step=lambda *a: False)), run=None, steps=None)
        for name, args, starts in (("play", {"title": "Dune"}, True), ("next_episode", {}, True), ("media", {"do": "play"}, True),
                                   ("media", {"do": "pause"}, False), ("volume", {"level": 20}, False)):
            at = whenends.WORLD.now() - 0.001
            control_talk._Ui.before(ui, name, args)
            self.assertEqual(whenends.WORLD.started_since(at) is not None, starts, (name, args))
            whenends._talk_start = None
        self.begin()
        at = whenends.WORLD.now()
        with mock.patch.object(self.talk, "local", lambda *a: ("netflix_open", {"title": "Dune"})), \
                mock.patch.object(whenends, "_hooks", SimpleNamespace(app=self.app)):
            self.tell("play Dune on Netflix", SAY)
        self.assertIsNotNone(whenends.WORLD.started_since(at))

    def test_with_nothing_waiting_it_is_as_before(self):
        self.begin()
        for text in ("cancel that", "don't switch it off"):
            self.assertIsNone(self.talk.local(text, None), text)


if __name__ == "__main__":
    unittest.main()
