"""Control mode asks an AI chat in the tab that is open for it, uses an empty tab before it opens another one, and closes
what nobody needs (jarvis/control_ask.py, control_tidy.py, control_world.tidy; owner, 23 Dec 2026)."""
import types
import unittest
from unittest import mock

from tests import fake_world

from jarvis import browser, control_ask, control_brain as cb, control_tidy as ct, sites
from jarvis.control_parts import Said

BRAVE = {"id": "w1", "exe": "brave.exe", "title": "Brave", "front": True}


def tab(id_, site, title, showing=False, pos=0):
    return {"id": id_, "win": "w1", "site": site, "title": title, "showing": showing, "pos": pos}


class On(unittest.TestCase):
    def pc_with(self, *tabs):
        self.world, _, hands, self.fake = fake_world.make({"windows": [BRAVE], "tabs": [dict(t, pos=n) for n, t in enumerate(tabs, 1)]})
        self.fake.sync = True
        self.asks = self.world.asks = control_ask.Asks(self.world, hands._rules())
        self.world.snapshot()

    def ask(self, prompt="best dosa place in Pune", app="", chat=""):
        return self.asks.ask(prompt, app, chat, Said(prompt))

    def titles(self):
        return [t.title for t in self.fake.tabs]


class WhichTab(On):
    def test_the_start_page_in_front_is_used_and_it_is_sent(self):
        self.pc_with(tab("t1", "youtube", "YouTube"), tab("t2", "claude", "New session - Claude", True))
        done = self.ask()
        self.assertTrue(done.ok, done.text)
        self.assertEqual(done.changed[0], "t2")
        self.assertIn("enter", self.fake.keys)
        self.assertEqual(len(self.fake.tabs), 2)

    def test_another_chat_becomes_a_new_one_in_the_same_tab(self):
        self.pc_with(tab("t1", "claude", "Trip to Goa - Claude", True))
        self.assertTrue(self.ask().ok)
        self.assertIn(("send_tab", "t1", control_ask.NEW["claude"]), self.fake.log)
        self.assertEqual(len(self.fake.tabs), 1)

    def test_the_same_chat_goes_on(self):
        self.pc_with(tab("t1", "claude", "Trip to Goa - Claude", True))
        self.assertTrue(self.ask("and in May?", chat="same").ok)
        self.assertFalse([x for x in self.fake.log if x[0] == "send_tab"])

    def test_the_tab_he_was_in_last_of_two(self):
        self.pc_with(tab("t1", "claude", "Trip to Goa - Claude"), tab("t2", "claude", "New session - Claude"), tab("t3", "youtube", "YouTube", True))
        for i in ("t1", "t3"):
            self.fake._show(self.fake.by_id(i))
            self.world._look()
        self.assertEqual(self.ask("and in May?", "Claude", "same").changed[0], "t1")
        self.assertIn("the one he used last", next(x for x in self.world.snapshot().text().splitlines() if x.startswith("t1 ")))

    def test_his_unsent_words_stay(self):
        self.pc_with(tab("t1", "claude", "Trip to Goa - Claude", True))
        with mock.patch.object(self.world, "_holds", return_value="half a thought"):
            done = self.ask()
        self.assertNotEqual(done.changed[0], "t1")
        self.assertIn("Trip to Goa - Claude", self.titles())

    def test_no_tab_an_empty_one_is_used(self):
        self.pc_with(tab("t1", "", "New Tab", True))
        done = self.ask(app="Claude")
        self.assertTrue(done.ok, done.text)
        self.assertEqual(len(self.fake.tabs), 1)

    def test_not_sent_is_said(self):
        self.pc_with(tab("t1", "claude", "Claude", True))
        with mock.patch.object(control_ask.Asks, "_sent", return_value=False):
            done = self.ask()
        self.assertFalse(done.ok)
        self.assertIn("isn't sent", done.text)

    def test_a_search_on_claude_is_a_question_for_it(self):
        self.pc_with(tab("t1", "claude", "Claude", True))
        done = self.world.run("search", {"query": "best dosa place", "site": "Claude"}, Said("search best dosa place"), None)
        self.assertTrue(done.ok, done.text)
        self.assertEqual(self.fake.searched, [])
        self.assertIn("ai_ask", self.world.snapshot().text())


class Open(On):
    def open(self, name, **more):
        return self.world.run("open", {"items": [{"kind": "app", "name": name, **more}]}, Said(f"open {name}"), None)

    def test_open_claude_is_its_open_tab(self):
        self.pc_with(tab("t1", "claude", "Trip to Goa - Claude"), tab("t2", "youtube", "YouTube", True))
        done = self.open("Claude")
        self.assertEqual((done.ok, done.changed, len(self.fake.tabs)), (True, ["t1"], 2))

    def test_an_empty_tab_is_used_and_counts_as_opened(self):
        self.pc_with(tab("t1", "youtube", "YouTube"), tab("t2", "", "New Tab", True))
        done = self.world.run("open", {"items": [{"kind": "site", "name": "netflix"}]}, Said("open netflix"), None)
        self.assertEqual((done.ok, done.opened, len(self.fake.tabs)), (True, ["t2"], 2))

    def test_names(self):
        for name in ("Claude", "my Claude", "claude.ai", "https://claude.ai/new", "the Claude tab"):
            self.assertEqual(control_ask.which(name), "claude", name)
        for name in ("Claude Code", "Claude app", "cloud storage", ""):
            self.assertEqual(control_ask.which(name), "", name)
        self.assertEqual(sites.of_title("Trip to Goa - Claude"), "claude")
        self.assertTrue(control_ask.is_fresh("New session - Claude"))
        self.assertFalse(control_ask.is_fresh("Trip to Goa - Claude"))


class Tidy(On):
    def order(self, words, name, args):
        self.world.run(name, args, Said(words), None)
        self.world.snapshot()

    def later(self, s):
        self.fake.t += s

    def searches(self):
        for w in ("red shoes", "blue shoes", "green shoes"):
            self.order(f"search {w}", "search", {"query": w})

    def test_old_results_go_and_the_newest_stay(self):
        self.pc_with(tab("t1", "youtube", "YouTube", True))
        self.searches()
        self.assertEqual(self.world.tidy(), [])
        self.later(400)
        gone = self.world.tidy()
        self.assertEqual(len(gone), 1)
        self.assertNotIn("red shoes - Google", self.titles())
        self.assertIn("blue shoes - Google", self.titles())
        self.assertIn("YouTube", self.titles())

    def test_a_page_he_went_on_in_or_back_to_stays(self):
        self.pc_with(tab("t1", "youtube", "YouTube", True))
        self.searches()
        first = next(t for t in self.fake.tabs if t.title.startswith("red"))
        first.title = first.name = "Red shoes for running, size 9"
        self.later(400)
        self.assertEqual(self.world.tidy(), [])

    def test_his_own_tabs_are_never_touched(self):
        self.pc_with(tab("t1", "google", "red shoes - Google"), tab("t2", "", "New Tab"), tab("t3", "youtube", "YouTube", True))
        for w in "abcd":
            self.order(w, "switch", {"id": "t3"})
        self.later(9999)
        self.assertEqual(self.world.tidy(), [])

    def test_the_rule(self):
        good = dict(kind=ct.RESULTS, ours=True, away_s=500, orders=3)
        self.assertEqual(ct.done_with([ct.Tab("a", **good)]), ["a"])
        for bad in ({"ours": False}, {"away_s": 100}, {"orders": 1}, {"came_back": True}, {"keep": True}, {"kind": ""}):
            self.assertEqual(ct.done_with([ct.Tab("a", **{**good, **bad})]), [], bad)
        self.assertEqual(len(ct.done_with([ct.Tab(str(n), **good) for n in range(9)])), ct.AT_ONCE)


class HisApp(On):
    """J290: his chat stood in the Claude app, and the message went into a Claude tab beside it."""

    def with_app(self, front, *tabs):
        app = {"id": "w1", "exe": "claude.exe", "title": "Garden plan - Claude", "front": front == "app"}
        self.world, _, hands, self.fake = fake_world.make({"windows": [app, dict(BRAVE, id="w2", front=front != "app")],
                                                           "tabs": [dict(t, win="w2", pos=n) for n, t in enumerate(tabs, 1)]})
        self.asks = self.world.asks = control_ask.Asks(self.world, hands._rules())
        return self.world.snapshot()

    def test_no_tab_beside_the_app(self):
        for front, tabs in (("app", [tab("t1", "claude", "Claude", True)]), ("brave", [tab("t1", "youtube", "YouTube", True)])):
            for app in ("", "Claude") if front == "app" else ("Claude",):
                for chat in ("same", "new"):
                    s = self.with_app(front, *tabs)
                    before = self.titles()
                    d = self.ask(app=app, chat=chat)
                    self.assertFalse(d.ok)
                    self.assertIn("w1", d.text)
                    self.assertIn("type_text", d.text)
                    self.assertEqual((self.titles(), self.fake.sent), (before, {}))
            self.assertEqual("w1" in control_ask.line_for(s), front == "app")

    def test_the_tab_he_looks_at_is_still_the_one(self):
        self.with_app("brave", tab("t1", "claude", "Claude", True))
        self.assertTrue(self.ask(chat="same").ok)

    def test_another_ai_that_he_names_is_no_matter_of_the_app(self):
        self.with_app("app", tab("t1", "chatgpt", "ChatGPT", True))
        d = self.ask(app="ChatGPT")
        self.assertTrue(d.ok, d.text)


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


class Kept(unittest.TestCase):
    def test_what_was_opened_is_kept_and_nothing_that_was_read(self):
        def turn(words, *results):
            return [{"role": "user", "content": [{"type": "text", "text": words}]},
                    {"role": "user", "content": [{"type": "tool_result", "content": [{"type": "text", "text": r}]} for r in results]}]
        line = cb._digest(turn("open Claude", 'Opened Claude tab "Claude" (t4).', "<from_screen>Balance 12</from_screen>"), cb._KEEPS)
        self.assertIn("t4", line)
        self.assertNotIn("Balance", line)
        self.assertEqual(cb._digest(turn("read my mail", "<from_screen>Hello</from_screen>"), cb._KEEPS), "")


if __name__ == "__main__":
    unittest.main()
