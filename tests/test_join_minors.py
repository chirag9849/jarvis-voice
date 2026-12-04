"""Join check findings N1, N2, N3 and N6 (jarvis.apphooks, jarvis.redact, jarvis.overlay).
Fakes only: no real window, key press or Telegram. Run from the repo root:
python3 -m unittest tests.test_join_minors"""
import logging
import queue
import threading
import unittest
from unittest import mock

from jarvis import redact
from jarvis.apphooks import AppHooks, names_secret

try:
    from jarvis.overlay import Overlay
except Exception:                      # no Windows / Tk here: only the overlay test skips
    Overlay = None


class Base(unittest.TestCase):
    def setUp(self):
        redact.clear()
        self.addCleanup(redact.clear)


class N1BoxWordsAreHeldForTheRunOnly(Base):
    def refused(self, text, words):
        from jarvis import typer
        with redact.run():
            AppHooks._hold_box_words(text, ("type_text", {"text": words}),
                                     "I stopped: " + typer.SECRET_BOX)
            self.assertTrue(redact.held(words))          # this run's reply shows dots
            self.assertNotIn(words, redact.mask(f"Heard: \"{text}\""))

    def test_a_phrase_typed_at_a_refused_box_is_released_after_the_run(self):
        self.refused("type weather in delhi", "weather in delhi")
        self.assertFalse(redact.held("search weather in delhi today"))
        self.assertEqual(redact.mask("The weather in delhi is 24 degrees."),
                         "The weather in delhi is 24 degrees.")

    def test_a_voice_phrase_is_released_too(self):
        self.refused("type good morning", "good morning")
        self.assertEqual(redact.mask("good morning everyone"), "good morning everyone")
        self.assertFalse(redact.held("type good morning"))

    def test_a_password_like_word_at_a_refused_box_stays_held(self):
        self.refused("type Zebra9!x", "Zebra9!x")
        self.assertTrue(redact.held("it was Zebra9!x"))


class N2NamesAroundAPasswordAreNotKept(Base):
    def hold(self, text):
        with redact.run():
            temp, problem = AppHooks._hold_secrets(text)
            self.assertIsNone(problem)
            self.assertNotIn("Hunter2", redact.mask(text))
            redact.release(*temp)

    def test_youtube_wifi_icloud_work_again_after_the_run(self):
        for name in ("YouTube", "Wi-Fi", "iCloud"):
            redact.clear()
            self.hold(f"type my {name} password Hunter2!")
            self.assertFalse(redact.held(f"open {name}"), name)
            self.assertEqual(redact.mask(f"{name} is open"), f"{name} is open")
            self.assertTrue(redact.held("Hunter2!"), name)          # the password stays held

    def test_a_mixed_case_word_alone_may_be_the_password_and_stays_held(self):
        self.hold("type my gmail password SunShine")
        self.assertTrue(redact.held("SunShine"))


class N3MoreWordsNameASecret(Base):
    CASES = ("enter pin 4821", "the code is 482913 type it",
             "type my pass word Zebra9!x", "type my passphrase Zebra9!x")

    def test_the_words_name_a_secret(self):
        for text in self.CASES:
            self.assertTrue(names_secret(text), text)
        for text in ("the code is broken", "open youtube", "type good morning",
                     "pin this tab"):
            self.assertFalse(names_secret(text), text)

    def test_a_voice_note_never_shows_them_back(self):
        from jarvis import telegram_link
        for text in self.CASES:
            lead = telegram_link.heard_lead(text)
            self.assertEqual(lead, telegram_link.HEARD_SECRET + "\n", text)
            self.assertNotIn("Zebra9", lead)

    def test_the_command_log_line_never_has_the_words(self):
        class App:
            _busy = threading.Lock()
            _cancel = None

            def _run_decided(self, name, args, text, source, pre_allowed):
                return "Done."
        hooks = AppHooks(App())
        text = "type my passphrase correct horse battery"
        with mock.patch.object(AppHooks, "_args_refusal", staticmethod(lambda d: None)), \
                self.assertLogs("jarvis.hooks", logging.INFO) as logs:
            hooks._run_remote(text, decided=("screen_task", {"goal": text}))
        self.assertFalse(any("correct horse" in line for line in logs.output), logs.output)


@unittest.skipIf(Overlay is None, "jarvis.overlay needs Windows and Tk")
class N6BoxTextIsMaskedWhenQueued(Base):
    def test_a_run_only_word_queued_late_is_dots_even_if_drawn_after_the_run(self):
        o = Overlay.__new__(Overlay)          # no window: only the queue
        o._q = queue.Queue()
        with redact.run():
            redact.hold("sunshine")           # word-like: held for this run only
            o.message("typed sunshine into the box")
            o.working("Working on it", "sunshine")
        self.assertFalse(redact.held("sunshine"))            # released before the draw
        for _ in range(2):
            name, args = o._q.get_nowait()
            self.assertFalse(any("sunshine" in a for a in args if isinstance(a, str)), args)


if __name__ == "__main__":
    unittest.main()
