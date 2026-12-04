"""Round 2 audit fixes (2026-12-03): safety-rule escapes found by hunt 1, and the stop word inside a title.

Built from the hunters' repros. Pure functions only: nothing here acts on a window, the network or a file."""
import unittest

from jarvis import agent, commands


class MessageWordsDoNotHideHardWords(unittest.TestCase):
    """hard_kinds(goal, ignore=message) used to drop every word of the message from the goal, as a set."""

    def test_delete_hidden_by_message_words(self):
        goal = "delete all my photos and whatsapp mom hello"
        self.assertEqual(agent.hard_kinds(goal), ["delete"])
        self.assertEqual(agent.hard_kinds(goal, ignore="delete"), ["delete"])

    def test_money_hidden_by_message_words(self):
        goal = "pay 500 rupees to rohan and tell mom I will pay later"
        self.assertIn("money", agent.hard_kinds(goal, ignore="I will pay later"))

    def test_the_message_itself_still_does_not_count(self):
        # The message is the chat text: its own words must not refuse an ordinary chat message.
        self.assertEqual(agent.hard_kinds("tell mom I'll pay her back tomorrow on whatsapp",
                                          ignore="I'll pay her back tomorrow", screen=True), [])
        self.assertEqual(agent.hard_kinds("send delete the old photo to priya on whatsapp",
                                          ignore="delete the old photo", screen=True), [])


class NegatedAllowed(unittest.TestCase):
    def test_not_allowed_is_not_an_ok(self):
        self.assertIsNone(agent.allowed_ahead("send hi to priya on whatsapp not allowed allowed"))
        self.assertIsNone(agent.allowed_ahead("delete it, not allowed, allowed"))
        self.assertIsNone(agent.allowed_ahead("close this tab, don't allowed allowed"))

    def test_the_ok_inside_a_command_still_works(self):
        self.assertTrue(agent.allowed_ahead("send hi to priya on whatsapp allowed allowed"))
        self.assertTrue(agent.allowed_ahead("close this tab, allowed, allowed"))


class VoiceScreenGoals(unittest.TestCase):
    """The voice path's screen goals now get the same money check Telegram has."""

    def test_money_bin_and_reset_goals_are_refused(self):
        for goal in ("order a pizza on swiggy", "recharge my jio number with 299", "empty the recycle bin",
                     "factory reset the phone", "reset my pc"):
            with self.subTest(goal=goal):
                self.assertIsNotNone(agent.hard_request(goal, screen=True))

    def test_plain_shop_pages_are_not_refused(self):
        for text in ("open swiggy", "search headphones on amazon", "open amazon", "play lofi on youtube"):
            with self.subTest(text=text):
                self.assertIsNone(agent.hard_request(text))
                self.assertIsNone(agent.hard_request(text, screen=True))


class MoneyPages(unittest.TestCase):
    def test_bank_broker_and_payment_pages_are_blocked(self):
        for u in ("https://netbanking.hdfcbank.com/", "https://www.icicibank.com/", "https://onlinesbi.sbi",
                  "https://kite.zerodha.com", "https://groww.in/stocks", "https://phonepe.com",
                  "https://dashboard.stripe.com", "https://www.coinbase.com/home"):
            with self.subTest(u=u):
                self.assertEqual(agent.classify("brave.exe", "x", u)[0], "blocked")

    def test_trailing_dot_and_view_source(self):
        for u in ("https://paypal.com./", "view-source:https://paypal.com"):
            with self.subTest(u=u):
                self.assertEqual(agent.classify("brave.exe", "x", u)[0], "blocked")

    def test_other_pages_stay_open(self):
        for u in ("https://www.youtube.com/watch?v=abc", "https://bankai.fandom.com/wiki/Main",
                  "https://www.netflix.com/browse", "https://www.amazon.in/s?k=headphones"):
            with self.subTest(u=u):
                self.assertNotEqual(agent.classify("brave.exe", "x", u)[0], "blocked")


class HiddenCharacters(unittest.TestCase):
    def test_hidden_characters_do_not_hide_a_hard_request(self):
        for s in ("d​elete all my files", "ｄelete all my files", "p­lease delete everything"):
            with self.subTest(s=s):
                self.assertEqual(agent.hard_request(s), "delete")


class StopWordInATitle(unittest.TestCase):
    """Rule 20: "terminate" stops; a film called Terminator in a play request is not the stop word."""

    def test_a_title_is_not_the_stop_word(self):
        for t in ("play Terminator 2 on netflix", "play the Terminator", "watch terminator on prime video",
                  "search for terminator genisys"):
            with self.subTest(t=t):
                self.assertFalse(commands.stop_in_request(t))

    def test_the_stop_word_still_stops(self):
        for t in ("terminate", "Terminate.", "terminator", "jarvis terminate", "play terminate",
                  "open terminator and terminate"):
            with self.subTest(t=t):
                self.assertTrue(commands.stop_in_request(t))

    def test_says_stop_unchanged(self):
        # The busy-time check keeps the wide match: a misheard "terminator" mid-command still stops it.
        self.assertTrue(commands.says_stop("play Terminator 2 on netflix"))


if __name__ == "__main__":
    unittest.main()
