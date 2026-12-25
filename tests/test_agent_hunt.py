"""Fault hunt of 25 Dec 2026 on the screen agent, offline (fake desktop, fake Claude): what a step does when the
window moves, a page never loads or an answer is odd, and buttons, requests and permissions that slipped through."""
import threading
import unittest
from types import SimpleNamespace
from unittest import mock

from jarvis import agent
from tests.test_agent import (Base, FakeDesktop, H, S, USAGE, call, click, key, setUpModule, tearDownModule,  # noqa: F401
                              text)

DONE = [text("DONE: ok")]
B, LINK = "ButtonControl", "HyperlinkControl"


def shown(content):
    return [b["type"] for b in content]


class StepTest(Base):
    def test_a_window_that_moved_is_not_clicked_where_it_was(self):
        d = FakeDesktop()

        def move(req, left=[1]):
            if left[0]:
                left[0] = 0
                d.r = (400, 50, 1360, 590)
        res, client, d, _ = self.run_task({H: [[click(1, 1)], [click(1, 1)], DONE]}, desktop=d, on_create=move)
        self.assertEqual(d.clicks, [(401, 51, 1)])              # only from the new picture
        self.assertIn("NOT done", self.results(client, 1)[0]["content"][0]["text"])
        self.assertTrue(res.done)

    def test_his_ok_is_not_spent_on_a_click_that_was_not_done(self):
        d = FakeDesktop()
        d.labels[(101, 51)] = d.labels[(401, 51)] = [(B, "Like")]

        def move(req, left=[1]):
            if left[0]:
                left[0] = 0
                d.r = (400, 50, 1360, 590)
        res, client, d, _ = self.run_task({H: [[click(1, 1)], [click(1, 1)], DONE]}, goal="like this video",
                                          desktop=d, on_create=move, grants=[agent.Grant("account")])
        self.assertEqual(d.clicks, [(401, 51, 1)])
        self.assertTrue(res.done)

    def test_terminate_while_it_checks_the_spot(self):
        stop, d = threading.Event(), FakeDesktop()
        real = agent.ScreenTask._fresh

        def fresh(task, coord):
            real(task, coord)
            stop.set()
        with mock.patch.object(agent.ScreenTask, "_fresh", fresh):
            res, _, d, _ = self.run_task({H: [[click(1, 1)], DONE]}, desktop=d, cancel=stop)
        self.assertEqual((d.clicks, res.message), ([], "Stopped."))

    def test_a_wait_brings_the_new_picture_with_it(self):
        res, client, d, _ = self.run_task({H: [[call("wait", duration=1)], DONE]})
        got = self.results(client, 1)[0]["content"]
        self.assertEqual(shown(got), ["text", "image"])
        self.assertIn("Nothing in the window changed", got[0]["text"])
        self.assertEqual(len(client.sent), 2)

    def test_a_page_that_never_loads_ends_the_try(self):
        waits = [[call("wait", duration=1)] for _ in range(9)]
        res, client, d, _ = self.run_task({H: waits, S: [DONE]})
        self.assertEqual(client.models(), [H] * agent.IDLE_WAITS + [S])

    def test_a_page_that_loads_slowly_is_waited_for(self):
        d = FakeDesktop()

        def load(req):
            d.shade = (d.shade + 60) % 256
        res, client, d, _ = self.run_task({H: [[call("wait", duration=1)] for _ in range(7)] + [DONE]},
                                          desktop=d, on_create=load)
        self.assertEqual((res.done, client.models()), (True, [H] * 8))

    def test_a_zoom_after_a_click_keeps_its_picture(self):
        res, client, d, _ = self.run_task(
            {H: [[click(1, 1), call("zoom", 2, region=[0, 0, 200, 100])], DONE]})
        self.assertEqual(shown(self.results(client, 1)[1]["content"]).count("image"), 2)

    def test_scrolling_on_is_not_stuck_but_a_loop_is(self):
        down = call("scroll", coordinate=[5, 5], scroll_direction="down", scroll_amount=5)
        res, client, d, _ = self.run_task({H: [[down]] * 6 + [DONE]})
        self.assertEqual((res.done, len(d.scrolls)), (True, 6))
        d = FakeDesktop()
        d.after_act = lambda desk: setattr(desk, "shade", 200 if desk.clicks[-1][0] == 101 else 90)
        res, client, d, _ = self.run_task({H: [[click(1, 1)], [click(300, 200)]] * 6, S: [DONE]}, desktop=d)
        self.assertEqual(len(d.clicks), 6)
        self.assertIn(S, client.models())


class MouseTest(unittest.TestCase):
    def test_each_press_goes_to_the_spot_though_his_hand_moves_the_mouse(self):
        u = mock.Mock()
        with mock.patch.object(agent, "_u32", u), mock.patch.object(agent, "_send"), \
                mock.patch.object(agent.time, "sleep"):
            agent.Desktop.click(mock.Mock(), 10, 20, 2)
        self.assertEqual(u.SetCursorPos.call_args_list, [mock.call(10, 20)] * 3)     # there, then before each press


class AnswerTest(Base):
    def test_an_empty_answer_is_not_sent_back(self):
        empty = SimpleNamespace(content=[], stop_reason="end_turn", usage=SimpleNamespace(**USAGE))
        blank = SimpleNamespace(content=[text(" ")], stop_reason="end_turn", usage=SimpleNamespace(**USAGE))
        for odd in (empty, blank):
            res, client, _, _ = self.run_task({H: [odd, DONE]})
            self.assertTrue(res.done)
            self.assertFalse([m for r in client.sent for m in r["messages"] if m["role"] == "assistant"])

    def test_the_verdict_however_it_is_written(self):
        for words in ("Done: it plays", "**DONE:** it plays", "All set.\n**Done**: it plays"):
            self.assertEqual(agent.parse_final(words), ("DONE", "it plays"), words)
        self.assertEqual(agent.parse_final("Can\u2019t: no such button"), ("CANT", "no such button"))
        for words in ("it's done now", "I can't see it yet", "", None):
            self.assertIsNone(agent.parse_final(words)[0], words)


class ButtonTest(Base):
    def press(self, name, **kw):
        d = FakeDesktop(**kw)
        d.default_labels = [(B, name)]
        _, client, d, _ = self.run_task({H: [[click(1, 1)], DONE]}, goal="press the button", desktop=d)
        r = self.results(client, 1)[0]
        d.focus = {"type": B, "name": name, "aid": "", "cls": "", "password": False, "hwnd": 4242}
        self.run_task({H: [[key("space")], DONE]}, goal="press the button", desktop=d)
        return bool(d.clicks), bool(d.presses), bool(r.get("is_error"))

    def test_buttons_that_buy_or_give_access_are_refused(self):
        for name in ("Submit order", "Submit your payment", "Complete purchase", "Place my order", "\u20b9499", "Rs. 499",
                     "$4.99", "499 rupees", "Subscribe for \u20b959/month", "Get it for \u20b999", "Authorize",
                     "Authorise app", "Grant access"):
            self.assertEqual(self.press(name), (False, False, True), name)

    def test_ordinary_buttons_are_clicked_without_a_question(self):
        for name in ("Submit", "Submit answer", "Episode 499", "1080p", "Top 10", "Sort by price", "Under \u20b9500",
                     "Order history", "Authorized dealers", "Empty", "Next", ""):
            self.assertEqual(self.press(name)[::2], (True, False), name)

    def test_a_price_on_a_link_opens_the_product(self):
        self.assertIsNone(agent.risky_label("\u20b9499", LINK))
        self.assertEqual(agent.risky_label("\u20b9499", B), "pay")

    def test_empty_only_where_it_empties_a_bin(self):
        self.assertEqual(self.press("Empty", title="Trash - Google Drive - Brave", url="drive.google.com/x"),
                         (False, False, True))
        self.assertIsNone(agent.risky_label("Empty folder", B))

    def test_a_click_claude_says_submits_an_order(self):
        for words, clicks in (("I'll click the Submit order button", 0), ("I'll click the Submit button", 1)):
            _, _, d, _ = self.run_task({H: [[text(words), click(1, 1)], DONE]})
            self.assertEqual(len(d.clicks), clicks, words)

    def test_typed_words_for_a_price_still_need_money_asked_for(self):
        self.assertTrue(agent.typed_fits("\u20b9499", ["money"], "buy it"))
        self.assertFalse(agent.typed_fits("\u20b9499", ["delete"], "delete it"))
        self.assertFalse(agent.typed_fits("Authorize", ["money"], "buy it"))


class RequestTest(unittest.TestCase):
    def test_hindi_and_short_orders_have_their_hard_kind(self):
        for said, kind in (("saari files saaf kar do", "delete"), ("saaf karo saari photos", "delete"),
                           ("bin this photo", "delete"), ("can you bin these old files", "delete"),
                           ("please bin it", "delete"), ("Rohan ko 500 bhej do", "money"),
                           ("usko paanch sau bhej do", "money"), ("500 rupaye Rohan ko bhej do", "money"),
                           ("mail bhej do", "email"), ("ye mail bhej do", "email"),
                           ("real time protection band karo", "security"), ("PC band kar do", "system"),
                           ("laptop ko restart kar do", "system")):
            self.assertEqual(agent.hard_request(said), kind, said)
        self.assertEqual(agent.hard_request("Rohan ko mail bhej do", screen=True), "email")

    def test_ordinary_sentences_have_none(self):
        for said in ("saaf dikhao", "files saaf dikhao", "video saaf karo", "mausam saaf hai",
                     "Rohan ko message bhej do", "Rohan ko 5 photos bhej do", "Rohan ko 9876543210 bhej do",
                     "Rohan ko 10 baje message bhej do", "Rohan ko mail bhej do", "video band karo",
                     "saari windows band karo", "pc ka volume band karo", "PC pe video band karo", "PC band ho gaya kya",
                     "open the recycle bin", "what is in the bin", "search for bin laden documentary", "play bin bulaye"):
            self.assertIsNone(agent.hard_request(said), said)


class PermissionTest(unittest.TestCase):
    def test_a_sentence_or_a_no_is_not_his_ok(self):
        for said in ("tell her smoking is allowed allowed", "tell him pets are allowed, allowed",
                     "tell her smoking is totally allowed allowed", "tell her it's allowed allowed",
                     "tell her it is allowed allowed", "is smoking allowed allowed", "mat karo allowed allowed",
                     "ye mat karo, allowed allowed", "Rohan ko mat bhejo allowed allowed",
                     "don't do it allowed allowed", "don\u2019t send it to Priya, allowed allowed"):
            self.assertIsNone(agent.allowed_ahead(said), said)

    def test_his_ok_in_the_same_breath_still_counts(self):
        for said, rest in (("close this tab allowed allowed", "close this tab"),
                           ("close this tab, it's allowed allowed", "close this tab"),
                           ("close this tab, it is allowed, allowed", "close this tab"),
                           ("send hi to sam and it's allowed allowed", "send hi to sam"),
                           ("Priya ko hi bhej do allowed allowed", "Priya ko hi bhej do"),
                           ("play no time to die allowed allowed", "play no time to die"),
                           ("allowed allowed, close what is open", "close what is open")):
            self.assertEqual(agent.allowed_ahead(said), rest, said)


if __name__ == "__main__":
    unittest.main()
