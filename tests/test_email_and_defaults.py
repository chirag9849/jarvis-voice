"""Email drafts, AI chat prompts and his default apps (design note: "I asked it
to open ChatGPT and get an email draft, which it restricted ... go up to the stage of the
email being typed and ready, so that the sending (pressing the send button) is done by
me"; 11:25: "set the new default to Outlook"). No browser opens: _browse is recorded."""
import json
import tempfile
import unittest
import urllib.parse
from pathlib import Path
from unittest import mock

from jarvis import agent, brain, defaults, tools


def make_tools(engine="google"):
    t = tools.Tools.__new__(tools.Tools)
    t.cfg = {"agent": {}, "general": {"browser": "x", "search_engine": engine}}
    t.memory = mock.Mock()
    t.opened = []
    t._browse = lambda url, title=None: t.opened.append(url)
    return t


def query(url):
    return dict(urllib.parse.parse_qsl(urllib.parse.urlsplit(url).query,
                                       keep_blank_values=True))


class Base(unittest.TestCase):
    def setUp(self):
        defaults._memory.clear()
        self.addCleanup(defaults._memory.clear)
        self.t = make_tools()


class TiersTest(unittest.TestCase):
    def test_writing_an_email_is_no_longer_hard(self):
        for said in ("Open ChatGPT and ask it to draft an email to the ASA that I missed "
                     "my quiz today.", "send an email to my boss", "email Rohan that I'm "
                     "running late", "draft a mail to my professor"):
            self.assertIsNone(agent.hard_request(said), said)
            self.assertFalse(brain.must_refuse(said), said)

    def test_replying_and_forwarding_stay_hard(self):
        for said in ("reply to this mail", "reply to the email saying yes",
                     "forward this email to Rohan", "forward Rohan's mail to mom"):
            self.assertEqual(agent.hard_request(said), "email", said)

    def test_the_screen_agent_still_never_writes_email(self):
        for goal in ("send an email to my boss", "type an email to Rohan in Gmail"):
            self.assertEqual(agent.hard_request(goal, screen=True), "email", goal)
        self.assertIsNone(agent.hard_request("turn on english subtitles", screen=True))


class EmailDraftTest(Base):
    def test_gmail_compose_filled_never_sent(self):
        plan = self.t.plan("email_draft", {"to": "rohan@example.com", "name": "Rohan",
                                           "subject": "Running late",
                                           "body": "Hi Rohan,\n\nI'm running late.\n"})
        out = plan.run()
        url, = self.t.opened
        self.assertTrue(url.startswith("https://mail.google.com/mail/u/0/?"))
        q = query(url)
        self.assertEqual((q["view"], q["to"], q["su"]), ("cm", "rohan@example.com",
                                                          "Running late"))
        self.assertEqual(q["body"], "Hi Rohan,\n\nI'm running late.")
        self.assertIn("press Send yourself", out)
        self.assertNotIn("add the address", out)

    def test_a_name_is_not_an_address(self):
        out = self.t.plan("email_draft", {"to": "the ASA", "name": "the ASA",
                                          "subject": "Missed quiz", "body": "Hi"}).run()
        self.assertEqual(query(self.t.opened[0])["to"], "")
        self.assertIn("for the ASA", out)
        self.assertIn("add the address", out)

    def test_a_long_body_is_kept(self):
        body = "word " * 300
        self.t.plan("email_draft", {"subject": "s", "body": body}).run()
        self.assertEqual(query(self.t.opened[0])["body"], body.strip())

    def test_outlook_when_named_or_default(self):
        self.t.plan("email_draft", {"subject": "s", "body": "b", "app": "Outlook"}).run()
        self.assertTrue(self.t.opened[-1].startswith(
            "https://outlook.office.com/mail/deeplink/compose?"))
        self.assertEqual(query(self.t.opened[-1])["subject"], "s")
        self.t.plan("email_draft", {"subject": "s", "body": "b"}).run()
        self.assertIn("mail.google.com", self.t.opened[-1])
        defaults.set_default("email", "outlook mail")
        out = self.t.plan("email_draft", {"subject": "s", "body": "b"}).run()
        self.assertIn("outlook.office.com/mail/deeplink/compose", self.t.opened[-1])
        self.assertIn("ready in Outlook", out)
        self.t.cfg["general"]["outlook_account"] = "personal"
        self.t.plan("email_draft", {"subject": "s", "body": "b"}).run()
        self.assertTrue(self.t.opened[-1].startswith(
            "https://outlook.live.com/mail/0/deeplink/compose?"))


class OpenMailTest(Base):
    """11:40: "Open Outlook" opened outlook.live.com's front page (a sign-in), not his
    mail; "open my email" follows his default email app."""
    def test_outlook_opens_the_mailbox(self):
        self.assertEqual(tools.web_app("Outlook", {"general": {}})[1],
                         "https://outlook.office.com/mail/")
        self.assertEqual(tools.web_app("outlook", {"general": {"outlook_account":
                                                               "personal"}})[1],
                         "https://outlook.live.com/mail/0/")

    def test_my_email_is_the_default_app(self):
        cfg = {"general": {}}
        for name in ("email", "my email inbox", "check my mail"):
            self.assertEqual(tools.web_app(name, cfg)[0], "Gmail", name)
        self.assertEqual(tools.web_app("gmail", cfg)[0], "Gmail")
        defaults.set_default("email", "Outlook")
        for name in ("email", "my email inbox", "check my mail"):
            self.assertEqual(tools.web_app(name, cfg)[0], "Outlook", name)
        self.assertEqual(tools.web_app("gmail", cfg)[0], "Gmail")      # named: that one


class RecentContextTest(unittest.TestCase):
    """11:42: "keep track of the last four or five commands ... It might be linked"."""
    def test_recent_commands_say_how_long_ago(self):
        from jarvis.memory import Memory
        with tempfile.TemporaryDirectory() as d:
            m = Memory(Path(d) / "mem.json")
            m.note("Open ChatGPT and draft an email.", "asked: What should the email say?")
            with mock.patch("jarvis.memory.time.time", return_value=m.recent[-1]["at"] + 75):
                text = m.as_prompt()
            self.assertIn("the newest are often linked to the next one", text)
            self.assertIn(", 75 s ago] heard \"Open ChatGPT and draft an email.\" -> asked:",
                          text)
            m.recent.append({"t": "Tue 17 Nov 10:00", "heard": "old", "did": "x"})
            self.assertIn("- [Tue 17 Nov 10:00] heard \"old\"", m.as_prompt())


class DefaultsTest(Base):
    def test_set_by_voice_and_unknown_apps(self):
        out = self.t.plan("set_default", {"kind": "email", "app": "Outlook"}).run()
        self.assertEqual(out, "Done: email now uses Outlook.")
        self.assertEqual(defaults.get("email"), "outlook")
        out = self.t.plan("set_default", {"kind": "email", "app": "Yahoo"}).run()
        self.assertEqual(out, "For email I can use Gmail or Outlook.")
        self.assertEqual(defaults.get("email"), "outlook")

    def test_search_engine(self):
        self.assertEqual(defaults.get("search", self.t.cfg), "google")
        self.t.plan("set_default", {"kind": "search", "app": "Bing"}).run()
        self.t.plan("web_search", {"query": "weather today"}).run()
        self.assertTrue(self.t.opened[-1].startswith("https://www.bing.com/search?q="))

    def test_saved_in_the_settings_file_next_to_the_theme(self):
        with tempfile.TemporaryDirectory() as d:
            f = Path(d) / "settings.json"
            f.write_text(json.dumps({"theme": "sui"}), encoding="utf-8")
            with mock.patch.object(defaults, "FILE", f), \
                    mock.patch.object(defaults, "_enabled", True):
                self.assertEqual(defaults.get("email"), "gmail")
                defaults.set_default("ai", "chat gpt")
                defaults.set_default("email", "hotmail")
                self.assertEqual(json.loads(f.read_text(encoding="utf-8")),
                                 {"theme": "sui", "defaults": {"ai": "chatgpt",
                                                               "email": "outlook"}})
                self.assertEqual(defaults.summary(), "email: Outlook; AI chat: ChatGPT; "
                                                     "web search: Google")
                f.write_text("not json", encoding="utf-8")       # broken: starts again
                self.assertEqual(defaults.get("email"), "gmail")
                defaults.set_default("email", "outlook")
                self.assertTrue(f.with_name("settings.json.bad").exists())
                self.assertEqual(defaults.get("email"), "outlook")
        self.assertEqual(defaults._memory, {})                   # nothing leaked


if __name__ == "__main__":
    unittest.main()
