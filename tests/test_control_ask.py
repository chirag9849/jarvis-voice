"""Control mode asks an AI chat in the tab that is open for it, uses an empty tab before it opens another one, and closes
what nobody needs (jarvis/control_ask.py, control_tidy.py, control_world.tidy; owner, 23 Dec 2026)."""
import types
import unittest
from unittest import mock


from jarvis import browser, control_ask, control_tidy as ct, sites

class Names(unittest.TestCase):
    def test_a_fresh_chat(self):
        self.assertEqual(sites.of_title("Trip to Goa - Claude"), "claude")
        self.assertTrue(control_ask.is_fresh("New session - Claude"))
        self.assertFalse(control_ask.is_fresh("Trip to Goa - Claude"))


class Tidy(unittest.TestCase):
    def test_the_rule(self):
        good = dict(kind=ct.RESULTS, ours=True, away_s=500, orders=3)
        self.assertEqual(ct.done_with([ct.Tab("a", **good)]), ["a"])
        for bad in ({"ours": False}, {"away_s": 100}, {"orders": 1}, {"came_back": True}, {"keep": True}, {"kind": ""}):
            self.assertEqual(ct.done_with([ct.Tab("a", **{**good, **bad})]), [], bad)
        self.assertEqual(len(ct.done_with([ct.Tab(str(n), **good) for n in range(9)])), ct.AT_ONCE)


class EmptyTab(unittest.TestCase):
    def test_the_address_goes_into_it(self):
        t = {"title": "New Tab", "showing": True, "win": object(), "tab": object()}
        with mock.patch.object(browser, "brave_tabs", return_value=[t]), \
                mock.patch.object(browser, "navigate_tab", return_value=True) as go:
            self.assertTrue(browser._into_empty("https://example.com/", None))
            self.assertIsNone(go.call_args.args[3])
        for other in ("New Private Tab", "YouTube"):
            with mock.patch.object(browser, "brave_tabs", return_value=[dict(t, title=other)]):
                self.assertFalse(browser._into_empty("https://example.com/", None))

    def test_something_in_its_address_bar_stays(self):
        keys = mock.Mock(front=lambda: 5, bring_up=lambda w: True, url=lambda w: "half typed", clock=mock.Mock(side_effect=range(99)))
        win = types.SimpleNamespace(NativeWindowHandle=5)
        self.assertFalse(browser.navigate_tab(win, mock.Mock(), "https://example.com/", None, keys=keys))
        keys.press.assert_not_called()


if __name__ == "__main__":
    unittest.main()
