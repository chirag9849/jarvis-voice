"""Full look with Opus 5.6, 2026-12-22: never-allowed buttons and requests that were
worded another way ("Move to bin", Google's own word in India) went through as ordinary."""
import unittest

import tests  # noqa: F401  (the Linux shim)
from jarvis import agent

B, M = "ButtonControl", "MenuItemControl"


class LabelTests(unittest.TestCase):
    def test_the_same_never_allowed_button_in_other_words(self):
        for n in ("Move to bin", "Move to Recycle Bin", "Empty bin", "Empty Recycle Bin",
                  "Unsend", "Unsend message", "Leave group", "Exit group", "Audio call",
                  "Proceed to Buy (1 item)", "Add money", "Withdraw", "Rent", "Rent ₹120",
                  "Renew now", "Cancel order", "Close account", "Factory reset",
                  "Reset this PC", "Restart now", "Update and restart", "Go live"):
            for kind in (B, M):
                self.assertTrue(agent.risky_label(n, kind), n)

    def test_ordinary_buttons_and_titles_stay_free(self):
        for n in ("Play", "Next", "Restart", "Clear", "Close", "Exit full screen", "Leave",
                  "Rent control explained", "Parents", "Current", "Skip Ad", "Move to",
                  "Turn off captions", "Different", "Live", "Update"):
            self.assertIsNone(agent.risky_label(n, B), n)
        for n in ("Rent (Original Cast)", "Unsend Letters", "Go live your life",
                  "Withdraw from the world"):
            self.assertIsNone(agent.risky_label(n, "ListItemControl"), n)

    def test_money_and_wiping_buttons_found_by_the_second_safety_review(self):
        for n in ("Request UberGo", "Reorder", "Complete booking", "Become a member", "Recharge",
                  "Set up AutoPay", "Add funds", "Pre-order", "Swipe to order", "Confirm UberGo",
                  "Clear chat", "Overwrite", "Replace the file", "Destroy", "Purge",
                  "Terminate instance", "Drop table", "Force push", "Revoke", "Book now",
                  "Request a ride", "Order again", "Top up", "Slide to pay", "Format disk",
                  "\u0939\u091f\u093e\u090f\u0901", "\u0905\u092d\u0940 \u0916\u0930\u0940\u0926\u0947\u0902",
                  "\u092d\u0941\u0917\u0924\u093e\u0928 \u0915\u0930\u0947\u0902"):
            for kind in (B, M):
                self.assertTrue(agent.risky_label(n, kind), n)
        for n in ("Reorder songs", "Reorder playlist", "Bookmarks", "Booking details", "Format",
                  "Replace", "Members", "Request desktop site", "Clear filters", "Top charts",
                  "Swipe left", "Complete", "\u091a\u0932\u093e\u090f\u0901", "\u0905\u0917\u0932\u093e"):
            self.assertIsNone(agent.risky_label(n, B), n)
        for n in ("Destroy Lonely", "Recharge plans explained", "Purge the night"):
            self.assertIsNone(agent.risky_label(n, "ListItemControl"), n)

    def test_a_delete_he_allowed_on_telegram_still_fits_the_new_words(self):
        for n in ("Move to bin", "Empty Recycle Bin", "Unsend"):
            self.assertTrue(agent.DELETE_LABEL.fullmatch(agent.risky_label(n, M)), n)


class RequestTests(unittest.TestCase):
    def test_deleting_in_other_words_is_still_deleting(self):
        for t in ("move this file to the bin", "put this photo in the bin",
                  "unsend that message", "discard this draft", "throw away this file",
                  "get rid of this file", "get rid of all my old photos",
                  "ye file hata do"):
            self.assertEqual(agent.hard_request(t), "delete", t)
        for t in ("rent this movie", "renew my netflix subscription"):
            self.assertEqual(agent.hard_request(t), "money", t)

    def test_ordinary_requests_stay_ordinary(self):
        for t in ("get rid of the subtitles", "video hata do", "play bin tere",
                  "open the renewal page", "play rent", "put this window on the left",
                  "send Mom a message saying the bin is full", "play parent trap",
                  "throw it on the other screen", "move this window to the second screen"):
            self.assertIsNone(agent.hard_request(t), t)

    def test_log_me_out_asks_first(self):
        self.assertTrue(agent.easy_request("log me out of netflix"))


if __name__ == "__main__":
    unittest.main()
