"""Join check findings N1, N2, N3 and N6 (jarvis.apphooks, jarvis.redact, jarvis.overlay), and
the second check's points 1, 2, 3, 6 and 7 (SecondCheck* classes).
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


class SecondCheck1PhrasesAtARefusedBoxEndToEnd(Base):
    """(1) Two or more ordinary words typed at a refused box: held for the run only, through
    the whole Telegram command (_remote -> _run_remote -> _hold_box_words)."""

    def test_the_words_are_dots_in_the_reply_and_free_after_it(self):
        from jarvis import typer
        Restricted = typer.Restricted

        class App:
            _busy = threading.Lock()
            _cancel = None
            tools = None

            def _decide_words(self, text):
                return "type_text", {"text": "weather in delhi today"}

            def _run_decided(self, name, args, text, source, pre_allowed):
                return Restricted(typer.SECRET_BOX + " (you sent: weather in delhi today)")
        hooks = AppHooks(App())
        with mock.patch.object(AppHooks, "_full_access", lambda self: True):
            out = hooks._remote("type weather in delhi today")
        self.assertNotIn("weather in delhi today", out)
        self.assertIn(redact.DOTS, out)
        self.assertFalse(redact.held("weather in delhi today"))
        self.assertEqual(redact.mask("weather in delhi today"), "weather in delhi today")


class SecondCheck2NameRightBeforeTheSecretWord(Base):
    """(2) "my YouTube password SunShine": no token has a digit or a symbol, yet "YouTube"
    is the app, said before the word "password", so it is held for the run only."""

    def hold(self, text):
        with redact.run():
            temp, problem = AppHooks._hold_secrets(text)
            self.assertIsNone(problem)
            redact.release(*temp)

    def test_the_app_name_is_free_after_the_run_and_the_password_stays_held(self):
        for text, name, pw in (("type my YouTube password SunShine", "YouTube", "SunShine"),
                               ("type my YouTube account password SunShine", "YouTube", "SunShine"),
                               ("type my iCloud password MoonLight", "iCloud", "MoonLight"),
                               ("type YouTube's password SunShine", "YouTube's", "SunShine")):
            redact.clear()
            self.hold(text)
            self.assertFalse(redact.held(f"open {name}"), text)
            self.assertTrue(redact.held(pw), text)

    def test_a_name_after_the_secret_word_may_be_the_password_and_stays_held(self):
        self.hold("type my password YouTube")
        self.assertTrue(redact.held("open YouTube"))
        redact.clear()
        self.hold("type my password SunShine for YouTube")
        self.assertTrue(redact.held("SunShine"))

    def test_names_before_secret(self):
        from jarvis.apphooks import names_before_secret
        self.assertIn("YouTube", names_before_secret("my YouTube password SunShine"))
        self.assertIn("Netflix", names_before_secret("type my Netflix login pin 4821"))
        self.assertNotIn("SunShine", names_before_secret("type my password SunShine"))


class SecondCheck3DigitsWithPinOrCode(Base):
    """(3) A voice note with a PIN or a code in digits is never shown back."""

    def test_the_words_name_a_secret(self):
        for text in ("type the code 482913", "type code 4821", "code: 4 8 2 1",
                     "the code is 482-913", "type pin 4821"):
            self.assertTrue(names_secret(text), text)
        for text in ("type my zip code 110001", "error code 404", "error code 40400",
                     "country code 0091", "type 110001", "pin 3 to the taskbar"):
            self.assertFalse(names_secret(text), text)

    def test_a_voice_note_never_shows_the_digits(self):
        from jarvis import telegram_link
        from jarvis.apphooks import heard_code
        for text in ("type the code 482913", "type 482913, that's the code",
                     "enter 4821 it's my bank app's pin"):
            lead = telegram_link.heard_lead(text)
            self.assertEqual(lead, telegram_link.HEARD_SECRET + "\n", text)
        self.assertEqual(heard_code("type 482913, that's the code"), ["482913"])
        self.assertEqual(heard_code("type 482913"), [])
        self.assertEqual(telegram_link.heard_lead("type 482913"), 'Heard: "type 482913"\n')

    def test_a_heard_code_is_refused_and_its_digits_never_come_back(self):
        hooks = AppHooks(object())
        with mock.patch.object(AppHooks, "_full_access", lambda self: True):
            out = hooks._remote("type the code 482913", heard=True)
        self.assertNotIn("482913", out)

    def test_digits_said_with_the_word_code_are_dots_in_this_runs_reply_only(self):
        hooks = AppHooks(object())
        seen = []

        def heard(self, text, heard):
            seen.append(redact.mask(f'Typed "482913".'))
            return 'Typed "482913".'
        with mock.patch.object(AppHooks, "_full_access", lambda self: True), \
                mock.patch.object(AppHooks, "_remote_heard", heard):
            out = hooks._remote("type 482913, that's the code", heard=True)
        self.assertNotIn("482913", out)
        self.assertNotIn("482913", seen[0])
        self.assertFalse(redact.held("482913"))           # free again after the run


class SecondCheck6ShowMasksWhenQueued(Base):
    """(6) AppHooks.show waits for a free box: the text is masked when it is handed in,
    not when the box is free (the run that held its words may be over by then)."""

    def test_a_run_only_word_is_dots_even_if_the_box_frees_after_the_run(self):
        shown = []

        class App:
            _busy = threading.Lock()
            _stopping = False

            def _forward_away(self, text):
                shown.append(text)

            def _flash(self, text, **kw):
                shown.append(text)
        hooks = AppHooks(App())

        def wait_free(self):
            redact.end_run()                  # the run ends while the box is busy
            return True
        with mock.patch.object(AppHooks, "_in_remote", lambda self: False), \
                mock.patch.object(AppHooks, "_wait_free", wait_free):
            redact.begin_run()
            redact.hold("sunshine")
            hooks.show("typed sunshine into the box")
        self.assertFalse(redact.held("sunshine"))
        self.assertEqual(len(shown), 2)
        self.assertFalse(any("sunshine" in t for t in shown), shown)


class SecondCheck7CardNumbersWithOtherSeparators(unittest.TestCase):
    """(7) A card number split by dots, slashes or underscores is refused like a spaced one."""

    def test_refused(self):
        from jarvis.agent import card_number, remote_refusal
        for text in ("type 4111.1111.1111.1111", "type 4111/1111/1111/1111",
                     "type 4111_1111_1111_1111", "type 3782.822463.10005",
                     "type 4111 1111 1111 1111", "type 4111-1111-1111-1111"):
            self.assertTrue(card_number(text), text)
            self.assertEqual(remote_refusal(text), "money", text)

    def test_dates_and_versions_are_no_card(self):
        from jarvis.agent import card_number, remote_refusal
        for text in ("type 2026/12/04 10.30.45", "type 192.168.100.100", "type v1.2.3.4",
                     "type 04/12/2026"):
            self.assertFalse(card_number(text), text)
            self.assertIsNone(remote_refusal(text), text)


if __name__ == "__main__":
    unittest.main()
