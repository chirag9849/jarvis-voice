"""What comes back from a tool passes one door (control_brain._from, _result): without codes and
passwords, and as somebody else's words. A picture goes out only of a window that is known to hold
nothing private (control_see.no_picture). Attack 7, letter D. Fakes only."""
import json
import unittest

from jarvis import control_see, eyes, titlemask
from tests import test_agent as ta, test_control_see as ts


class PicturesOfPrivatePages(ta.Base):
    """The old screen agent, reached from control mode by screen_task."""
    def setUp(self):
        super().setUp()
        rule = eyes.guarded(lambda hwnd, exe, title, url: control_see.no_picture(exe or "", title, url))
        rule.__enter__()
        self.addCleanup(rule.__exit__, None, None, None)

    def images(self, **desk):
        d = ta.FakeDesktop(**desk)
        _, client, d, _ = self.run_task({"claude-haiku-5-5": [[ta.text("DONE: ok")]]}, goal="scroll down", desktop=d)
        return json.dumps([r["messages"] for r in client.sent], default=str).count("image/png")

    def test_a_shop_page_is_looked_at(self):                      # control
        self.assertGreater(self.images(title="Shoes - Brave", url="shop.example.com/shoes"), 0)

    def test_gmail(self):
        self.assertEqual(self.images(title="Inbox (3) - me@example.com - Gmail - Brave",
                                     url="mail.google.com/mail/u/0/#inbox"), 0)

    def test_whatsapp(self):
        self.assertEqual(self.images(exe="whatsapp.exe", title="WhatsApp", url=""), 0)

    def test_bank(self):
        self.assertEqual(self.images(title="HDFC NetBanking - Brave", url="netbanking.hdfcbank.com/x"), 0)

    def test_what_is_not_known_is_not_sent(self):
        self.assertEqual(self.images(title="Something - Brave", url=""), 0)
        self.assertTrue(control_see.no_picture("", "", ""))
        with eyes.guarded(lambda *a: 1 / 0):
            self.assertTrue(eyes.picture_no(5))


class OneCheckForEveryPicture(unittest.TestCase):
    """See.picture_no: the window itself is looked at, not only what the caller says of it."""
    def why(self, sc, *a):
        see = ts.cs.See(None, None, screen=sc, readers=ts.NoReaders())
        return see.picture_no(*a)

    def test_a_shop(self):
        sc = ts.FakeScreen(ts.page(ts.P("Red shoes"), url="https://shop.example.com/shoes"), title="Shoes - Brave")
        self.assertEqual(self.why(sc), "")
        self.assertTrue(self.why(sc, 0, "brave.exe", "Inbox - Gmail - Brave", "https://mail.google.com/"))

    def test_a_password_box_in_it(self):
        box = ts.Raw("box", "Password", ts.VIEW, password=True)
        sc = ts.FakeScreen(ts.page(ts.P("Red shoes"), box, url="https://shop.example.com/shoes"), title="Shoes - Brave")
        self.assertIn("password box may", self.why(sc))


class Small(unittest.TestCase):
    """control_see: pages and lines that are on no list."""
    def look(self, line, what="page", **kw):
        kids = [ts.P("Hello Ravi, thank you for being with us for so long."), ts.P(line),
                ts.P("The team wishes you a good day and hopes to see you soon.")]
        url = kw.get("url")
        sc = ts.FakeScreen(ts.page(*kids, url=url), title=kw["title"]) if url else \
            ts.FakeScreen(exe=kw["exe"], title=kw["title"], kids=[ts.lay(ts.Raw("doc", "x", ts.VIEW, kids))])
        return ts.look(sc, what=what)


    def test_a_password_that_only_its_place_names(self):
        for line in ("HDFC login ravi / Rosewood@99", "r@x.com : Rosewood@99", "user ravi.k | Rose#wood12",
                     "Netflix: r@x.com Rosewood@99", "Login: ravi, Rosewood@99"):
            self.assertNotRegex(titlemask.mask(line), "(?i)rose", line)
        for line in ("How to login to Office@365 - Google Search", "Login page / Office@365", "Login issue #1234 - Brave",
                     "Sign in - Google Accounts", "r@x.com / Notes 2026", "User guide v2.1.0-Beta!",
                     "Login ravi / Settings", "user asha / Report_2026.pdf", "r@x.com, me@example.com",
                     "Mail to r@x.com: Meeting @5PM", "Rosewood@99 cafe - Google Maps", "Fred again.. & Skepta | USB002!",
                     "Login ravi / https://x.example/A1?b=c", "C# login form / Program.cs - Code"):
            self.assertEqual(titlemask.mask(line), line)

    def test_other_ways_a_code_is_written(self):
        for line in ("Enter 482913 to verify it's you", "HDFC debit pin 4829", "PIN - 4829", "PIN: 4829",
                     "Type code 482 913 to log in"):
            self.assertRegex(titlemask.mask(line), "hidden", line)
        for line in ("Use code 48291 for 10% off", "Pune PIN - 411001", "Address: MG Road Pune pin 411001",
                     "Enter 5000 to confirm the amount", "Enter 2 to confirm", "I sat in row 4829 to see it"):
            self.assertEqual(titlemask.mask(line), line)


if __name__ == "__main__":
    unittest.main()
