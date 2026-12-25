"""Four gaps from the 2026-11-18 command sweep: Brave tabs by number, chat apps that
aren't installed, "text Rohan" with nothing to say, and the standard Windows folders.
Fakes only: no real keys, windows, browser or folders."""
import os
import tempfile
import unittest
from unittest import mock

from jarvis import control, tools


def make_tools(apps=()):
    t = tools.Tools.__new__(tools.Tools)
    t.cfg = {"agent": {}, "general": {"browser": "x"}, "whatsapp": {"web": True}}
    t.memory = mock.Mock()
    t.memory.contact.return_value = None
    t.memory.place.return_value = None
    t._apps = list(apps)
    t.cancel = None
    t.heard = None
    t.screen_allowed = True
    return t


class BraveTabByNumberTest(unittest.TestCase):
    def test_each_tab_action_sends_its_own_ctrl_digit(self):
        for n in range(1, 9):
            self.assertEqual(control.ACTIONS["brave"][f"tab_{n}"][0], f"ctrl+{n}")
            self.assertIn(f"tab_{n}", control.ACTION_NAMES)
            mods, key, presses = control.resolve("brave", f"tab_{n}")
            self.assertEqual((mods, key, presses), (["ctrl"], str(n), 1))
        self.assertEqual(control.resolve("brave", "last_tab"), (["ctrl"], "9", 1))
        self.assertIn("last_tab", control.ACTION_NAMES)

    def test_ctrl_digits_pass_the_key_check(self):
        for n in range(1, 10):
            self.assertEqual(control.validate_keys("brave", f"ctrl+{n}"), (["ctrl"], str(n)))

    def test_app_control_presses_that_key_in_brave(self):
        with mock.patch.object(control, "target_window", return_value=9), \
                mock.patch.object(control, "pick_app", side_effect=lambda a, b: a), \
                mock.patch.object(control, "_press") as press, \
                mock.patch.object(control.user32, "GetForegroundWindow", return_value=9):
            control.app_control("brave", "tab_2")
            control.app_control("brave", "last_tab")
        self.assertEqual(press.call_args_list[0].args[:4], (9, ["ctrl"], "2", 1))
        self.assertEqual(press.call_args_list[1].args[:4], (9, ["ctrl"], "9", 1))

    def test_the_box_names_the_action(self):
        self.assertEqual(control.describe("brave", "tab_3"), "tab 3")

    def test_the_model_can_choose_them(self):
        spec = next(s for s in tools.SPECS if s["name"] == "app_control")
        self.assertIn("tab_5", spec["parameters"]["action"]["enum"])
        self.assertIn("tab_2", spec["description"])

    def test_dangerous_keys_are_still_refused(self):
        for keys in ("ctrl+w", "ctrl+shift+w", "alt+f4"):
            with self.assertRaises(control.BadKeys):
                control.validate_keys("brave", keys)


class ChatAppsOnTheWebTest(unittest.TestCase):
    def test_web_app_addresses(self):
        for name, url in (("Telegram", "https://web.telegram.org/a/"),
                          ("Discord", "https://discord.com/app"),
                          ("Slack", "https://app.slack.com/client"),
                          ("Teams", "https://teams.microsoft.com/"),
                          ("Microsoft Teams", "https://teams.microsoft.com/"),
                          ("Instagram messages", "https://www.instagram.com/direct/inbox/"),
                          ("Instagram DMs", "https://www.instagram.com/direct/inbox/"),
                          ("my Instagram inbox", "https://www.instagram.com/direct/inbox/"),
                          ("Instagram", "https://www.instagram.com")):
            hit = tools.web_app(name)
            self.assertIsNotNone(hit, name)
            self.assertEqual(hit[1], url, name)

    def test_open_app_opens_them_in_the_browser_when_not_installed(self):
        t = make_tools([{"Name": "VLC media player", "AppID": "v"}])
        for name, url in (("Telegram", "web.telegram.org"), ("Discord", "discord.com/app"),
                          ("Slack", "app.slack.com"), ("Teams", "teams.microsoft.com"),
                          ("Instagram messages", "instagram.com/direct/inbox")):
            with mock.patch.object(tools.Tools, "_browse_how") as browse, \
                    mock.patch.object(tools.Tools, "_launch_app") as launch:
                t.plan("open_app", {"name": name}).run()
            self.assertIn(url, browse.call_args.args[0], name)
            launch.assert_not_called()

    def test_an_installed_chat_app_still_wins(self):
        t = make_tools([{"Name": "Discord", "AppID": "d"}])
        with mock.patch.object(tools.Tools, "_browse_how") as browse, \
                mock.patch.object(tools.Tools, "_launch_app") as launch:
            t.plan("open_app", {"name": "Discord"}).run()
        browse.assert_not_called()
        launch.assert_called_once()

    def test_plain_instagram_keeps_the_home_page(self):
        t = make_tools()
        with mock.patch.object(tools.Tools, "_browse_how") as browse:
            t.plan("open_app", {"name": "Instagram"}).run()
        self.assertEqual(browse.call_args.args[0], "https://www.instagram.com")


class TextWithNothingToSayTest(unittest.TestCase):
    def setUp(self):
        for p in (mock.patch.object(tools.Tools, "_front_now", return_value=(0, "")),):
            p.start()
            self.addCleanup(p.stop)
        self.t = make_tools()

    def ask_for(self, args):
        plan = self.t.plan("screen_task", args)
        self.assertTrue(plan.ask, args)
        return plan.ask

    def test_no_words_asks_what_to_say(self):
        self.assertEqual(self.ask_for({"goal": "text Rohan"}), "What should I say to Rohan?")
        self.assertEqual(self.ask_for({"goal": "message Priya on Discord", "app": "discord"}),
                         "What should I say to Priya?")
        self.assertEqual(self.ask_for({"goal": "send a message to Mom on WhatsApp",
                                       "app": "whatsapp"}), "What should I say to Mom?")
        self.assertEqual(self.ask_for({"goal": "DM Sam", "to": "Sam Verma"}),
                         "What should I say to Sam Verma?")
        self.assertEqual(self.ask_for({"goal": "tell Rohan"}), "What should I say to Rohan?")

    def test_opening_or_checking_a_chat_does_not_ask(self):
        for goal, app in (("open Rohan's chat", "whatsapp"),
                          ("check my Slack messages", "slack"),
                          ("read my Telegram messages", "telegram"),
                          ("open the chat with Rohan", None)):
            self.assertIsNone(tools.chat_target(goal, app), goal)
            with mock.patch.object(tools.Tools, "_run_screen", return_value="ran") as run, \
                    mock.patch.object(tools.Tools, "_ask") as ask:
                plan = self.t.plan("screen_task", {"goal": goal, "app": app})
            self.assertFalse(plan.ask, goal)
            ask.assert_not_called()
            run.assert_not_called()

    def test_a_message_with_words_still_goes_to_the_confirmation(self):
        plan = self.t.plan("screen_task", {"goal": "text Rohan", "message": "on my way",
                                           "to": "Rohan", "app": "whatsapp"})
        self.assertFalse(plan.ask)
        self.assertIsInstance(plan.run(), tools.Confirm)

    def test_not_a_chat_app_does_not_ask(self):
        self.assertIsNone(tools.chat_target("message Rohan", "gmail"))


class WindowsFoldersTest(unittest.TestCase):
    def setUp(self):
        self.home = tempfile.TemporaryDirectory()
        self.addCleanup(self.home.cleanup)
        for name in ("Downloads", "Documents", "Desktop", "Pictures", "Music", "Videos"):
            os.mkdir(os.path.join(self.home.name, name))
        p = mock.patch.object(tools, "known_folder", lambda name: os.path.join(self.home.name, name))
        p.start()
        self.addCleanup(p.stop)
        self.t = make_tools()
        self.t.files = mock.Mock()
        self.t.files.search.side_effect = AssertionError("the index must not be asked")

    def test_known_folders_open_without_the_index(self):
        for said, folder in (("my downloads", "Downloads"), ("downloads folder", "Downloads"),
                             ("the downloads", "Downloads"), ("Downloads", "Downloads"),
                             ("my documents folder", "Documents"), ("desktop", "Desktop"),
                             ("my pictures", "Pictures"), ("music folder", "Music"),
                             ("the videos folder", "Videos")):
            with mock.patch.object(tools.os, "startfile") as start:
                self.t.plan("open_place", {"query": said}).run()
            start.assert_called_once_with(os.path.join(self.home.name, folder))

    def test_a_saved_place_wins(self):
        saved = tempfile.mkdtemp(dir=self.home.name)
        self.t.memory.place.return_value = saved
        with mock.patch.object(tools.os, "startfile") as start:
            self.t.plan("open_place", {"query": "downloads"}).run()
        start.assert_called_once_with(saved)

    def test_other_names_are_not_windows_folders(self):
        self.assertIsNone(tools.windows_folder("downloads backup"))
        self.assertIsNone(tools.windows_folder("Sidemen"))


if __name__ == "__main__":
    unittest.main()
