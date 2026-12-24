"""The screen agent (jarvis.agent), offline: a fake desktop, a fake Claude with scripted
computer-use calls, a fake clock. Nothing here touches the owner's real mouse, keyboard,
windows or Claude credit (rule 26, rule 30: deterministic, no real waits)."""
import copy
import ctypes
import tempfile
import threading
import time
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

import numpy as np

from jarvis import agent, credit, eyes

HWND = 4242
_TMP = tempfile.TemporaryDirectory()
_CREDIT = mock.patch.object(credit, "FILE", Path(_TMP.name) / "credit.json")


def setUpModule():
    _CREDIT.start()


def tearDownModule():
    _CREDIT.stop()


# ---- fakes ------------------------------------------------------------------------------

def block(kind, **kw):
    b = SimpleNamespace(type=kind, **kw)
    b.model_dump = lambda exclude_none=True: {k: v for k, v in vars(b).items()
                                              if k != "model_dump"}
    return b


def text(t):
    return block("text", text=t)


def call(name, i=1, **inp):
    return block("tool_use", id=f"t{i}", name=name, toolset_name="computer", input=inp)


def click(x, y, i=1):
    return call("left_click", i, coordinate=[x, y])


def key(k, i=1, **kw):
    return call("key", i, text=k, **kw)


USAGE = dict(input_tokens=1000, output_tokens=50, cache_read_input_tokens=200,
             cache_creation_input_tokens=100)


class FakeClient:
    """script: {model: [turn, ...]}; a turn is a list of blocks, a full response, or a
    function(request) returning either. Out of turns: "CANT: (script ran out)"."""

    def __init__(self, script, on_create=None):
        self.script = {k: list(v) for k, v in script.items()}
        self.sent = []
        self.messages = self
        self.on_create = on_create

    def create(self, **req):
        req = dict(req, messages=list(req["messages"]))     # as it was at this call
        self.sent.append(req)
        if self.on_create:
            self.on_create(req)
        turns = self.script.get(req["model"], [])
        turn = turns.pop(0) if turns else [text("CANT: (script ran out)")]
        if callable(turn):
            turn = turn(req)
        if isinstance(turn, SimpleNamespace):
            return turn
        stop = "tool_use" if any(b.type == "tool_use" for b in turn) else "end_turn"
        return SimpleNamespace(content=turn, stop_reason=stop, usage=SimpleNamespace(**USAGE))

    def models(self):
        return [r["model"] for r in self.sent]


class FakeDesktop:
    def __init__(self, exe="brave.exe", title="Stranger Things - Netflix - Brave",
                 url="netflix.com/watch/81234567", rect=(100, 50, 1060, 590)):
        self.fg, self.exe_name, self.title_text, self.url_text = HWND, exe, title, url
        self.r = rect
        self.focus = None
        self.labels, self.default_labels = {}, []
        self.clicks, self.moves, self.scrolls, self.presses, self.typed = [], [], [], [], []
        self.captures, self.cursor_set, self.brought = [], [], []
        self.cursor_pos = (5, 5)
        self.shade, self.change_on_act, self.after_act = 0, True, None
        self.found, self.shell = {}, False

    def foreground(self):
        return self.fg

    def same_window(self, fg, hwnd):
        return bool(fg) and fg == hwnd

    def is_shell(self, hwnd):
        return self.shell

    def rect(self, hwnd):
        return self.r

    def capture(self, rect):
        self.captures.append(tuple(rect))
        left, top, right, bottom = rect
        return np.full((bottom - top, right - left, 3), self.shade, np.uint8)

    def title(self, hwnd):
        return self.title_text

    def exe(self, hwnd):
        return self.exe_name

    def url(self, hwnd):
        return self.url_text

    def focused(self):
        return self.focus

    def labels_at(self, x, y):
        return self.labels.get((x, y), self.default_labels)

    section = None                      # Windows Settings: the selected page

    def settings_section(self, hwnd):
        return self.section

    def _acted(self):
        if self.change_on_act:
            self.shade = (self.shade + 37) % 256
        if self.after_act:
            self.after_act(self)

    def click(self, x, y, count=1):
        self.clicks.append((x, y, count))
        self._acted()

    def move(self, x, y):
        self.moves.append((x, y))

    def scroll(self, direction, amount):
        self.scrolls.append((direction, amount))
        self._acted()

    def press(self, mods, k):
        self.presses.append("+".join(list(mods) + [k]))
        self._acted()

    def type_text(self, t):
        self.typed.append(t)
        self._acted()

    def cursor(self):
        return self.cursor_pos

    def set_cursor(self, x, y):
        self.cursor_set.append((x, y))

    def find(self, name):
        return self.found.get(name)

    def bring_up(self, hwnd):
        self.brought.append(hwnd)
        self.fg = hwnd
        return True


class Clock:
    def __init__(self):
        self.t = 0.0

    def __call__(self):
        return self.t


SEARCH_FOCUS = {"type": "EditControl", "name": "Search", "aid": "search", "cls": "",
                "password": False, "hwnd": HWND}


class Base(unittest.TestCase):
    def run_task(self, script, goal="turn on English subtitles", cfg=None, desktop=None,
                 cancel=None, window=None, act=True, clock=None, on_create=None,
                 grants=None):
        d = desktop or FakeDesktop()
        client = FakeClient(script, on_create)
        says = []
        c = {"settle_s": 0}
        c.update(cfg or {})
        task = agent.ScreenTask(goal, window, lambda s, t=None: says.append((s, t)), cancel,
                                client=client, cfg=c, act=act, desktop=d, clock=clock,
                                sleep=lambda s: None, grants=grants)
        res = task.run()
        self.last_task = task
        return res, client, d, says

    def results(self, client, n):
        """The tool results sent with request n."""
        return client.sent[n]["messages"][-1]["content"]


H, S = agent.HAIKU, agent.SONNET


# ---- the loop ------------------------------------------------------------------------------

class LoopTest(Base):
    def test_click_then_check_then_done(self):
        res, client, d, says = self.run_task({H: [
            [text("Opening the subtitles menu"), click(300, 200)],
            [text("DONE: English subtitles are on.")]]})
        self.assertEqual(res.as_tuple(), (True, "English subtitles are on."))
        self.assertEqual(d.clicks, [(400, 250, 1)])            # window at (100, 50), scale 1
        self.assertEqual(client.models(), [H, H])
        r = self.results(client, 1)[0]
        self.assertEqual(r["toolset_name"], "computer")
        self.assertEqual(r["content"][0]["type"], "text")       # instruction, then image
        self.assertIn("Check in this screenshot", r["content"][0]["text"])
        self.assertEqual(r["content"][1]["type"], "image")
        self.assertEqual(d.cursor_set, [(5, 5)])                 # cursor put back
        self.assertIn(("Looking at the screen", "Say 'terminate' to stop"), says)
        self.assertIn(("Step 1", "Opening the subtitles menu"), says)
        first = client.sent[0]
        self.assertEqual(first["thinking"], {"type": "adaptive"})
        self.assertEqual(first["output_config"], {"effort": "low"})
        self.assertIn("timeout", first)
        msg = first["messages"][0]["content"]
        self.assertEqual([b["type"] for b in msg], ["text", "image"])
        self.assertIn("Task: turn on English subtitles", msg[0]["text"])
        cfgs = first["tools"][0]["configs"]
        self.assertEqual(first["tools"][0]["type"], "computer_toolset_20260801")
        self.assertTrue(cfgs["type"]["enabled"] and cfgs["zoom"]["enabled"])
        for off in ("right_click", "middle_click", "left_click_drag", "hold_key",
                    "left_mouse_down", "left_mouse_up"):
            self.assertFalse(cfgs[off]["enabled"], off)

    def test_coordinates_scale_back_up(self):
        d = FakeDesktop(rect=(0, 0, 1920, 1080))
        res, *_ = self.run_task({H: [[click(640, 360)], [text("DONE: ok")]]}, desktop=d)
        self.assertTrue(res.done)
        self.assertEqual(d.clicks, [(960, 540, 1)])

    def test_nothing_changed_is_told(self):
        d = FakeDesktop()
        d.change_on_act = False
        res, client, *_ = self.run_task({H: [[click(10, 10)], [text("DONE: ok")]]}, desktop=d)
        note = self.results(client, 1)[0]["content"][0]["text"]
        self.assertIn("Nothing in the window changed", note)

    def test_nudged_when_it_ends_without_a_verdict(self):
        res, client, *_ = self.run_task({H: [[text("The subtitles are on now.")],
                                             [text("DONE: Subtitles are on.")]]})
        self.assertEqual(res.as_tuple(), (True, "Subtitles are on."))
        self.assertEqual(client.sent[1]["messages"][-1]["content"][0]["text"], agent.NUDGE)

    def test_safe_keys_and_scroll_and_zoom(self):
        res, client, d, _ = self.run_task({H: [
            [key("Escape"), key("c", 2)],
            [key("shift+period"), key("Page_Down", 3, repeat=2)],
            [call("scroll", scroll_direction="down", scroll_amount=2)],
            [call("zoom", region=[0, 0, 100, 50])],
            [text("DONE: ok")]]})
        self.assertTrue(res.done)
        self.assertEqual(d.presses, ["escape", "c", "shift+.", "pagedown", "pagedown"])
        self.assertEqual(d.scrolls, [("down", 2)])
        self.assertEqual(d.moves, [(580, 320)])                  # wheel over the window
        zoom = self.results(client, 4)[0]["content"]
        self.assertEqual(zoom[0]["type"], "image")
        self.assertEqual(d.captures[-1], (100, 50, 200, 100))

    def test_steps_are_logged(self):
        with self.assertLogs("jarvis", "INFO") as logs:
            self.run_task({H: [[text("Opening the menu"), click(1, 1)],
                               [text("DONE: ok")]]})
        joined = "\n".join(logs.output)
        self.assertIn("agent: haiku step 1: left_click [1, 1] (Opening the menu)", joined)
        self.assertIn("agent: task 'turn on English subtitles' -> done", joined)

    def test_plan_only_does_nothing(self):
        d = FakeDesktop()
        d.focus = SEARCH_FOCUS
        res, client, d, _ = self.run_task({H: [
            [click(300, 200)], [key("c")], [call("type", text="english")], [key("Return")],
            [text("DONE: planned")]]}, desktop=d, act=False)
        self.assertTrue(res.done)
        self.assertEqual((d.clicks, d.presses, d.typed), ([], [], []))
        for n in (1, 2, 3, 4):
            self.assertEqual(self.results(client, n)[0]["content"][0]["text"],
                             agent.PLAN_NOTE)
        self.assertIn("Dry run", client.sent[0]["messages"][0]["content"][0]["text"])

    def test_a_task_result_as_a_tuple(self):
        client = FakeClient({H: [[text("DONE: ok")]]})
        out = agent.ScreenTask("x", None, lambda *a: None, None, client=client,
                               desktop=FakeDesktop(), sleep=lambda s: None).run().as_tuple()
        self.assertEqual(out, (True, "ok"))


# ---- Haiku, then Sonnet ------------------------------------------------------------------

class SonnetRetryTest(Base):
    def test_haiku_gives_up_then_sonnet_does_it(self):
        res, client, d, says = self.run_task({
            H: [[text("Looking for it"), click(10, 10)],
                [text("CANT: I can't find the subtitles button")]],
            S: [[text("Opening audio & subtitles"), click(500, 400)],
                [text("DONE: English subtitles are on.")]]})
        self.assertEqual(res.as_tuple(), (True, "English subtitles are on."))
        self.assertEqual(client.models(), [H, H, S, S])
        self.assertEqual(len(d.clicks), 2)
        sonnet = client.sent[2]
        self.assertEqual(sonnet["thinking"], {"type": "adaptive", "display": "updates"})
        self.assertEqual(sonnet["output_config"], {"effort": "medium"})
        self.assertEqual(len(sonnet["messages"]), 1)              # a fresh conversation
        intro = sonnet["messages"][0]["content"][0]["text"]
        self.assertIn("A faster model tried this first", intro)
        self.assertIn("I can't find the subtitles button", intro)
        self.assertIn("left_click [10, 10]", intro)
        self.assertIn(("Thinking harder", "A stronger model. Say 'terminate' to stop"), says)
        self.assertEqual([t.status for t in res.tries], ["cant", "done"])

    def test_sonnet_thinking_is_never_disabled(self):
        res, client, *_ = self.run_task(
            {H: [[text("CANT: no")]], S: [[text("DONE: ok")]]},
            cfg={"haiku_thinking": "disabled", "sonnet_thinking": "disabled",
                 "sonnet_effort": "xhigh"})
        self.assertEqual(client.sent[0]["thinking"], {"type": "disabled"})
        # Sonnet 5.6 answers "disabled" and "between_tools" with a 400.
        self.assertEqual(client.sent[1]["thinking"], {"type": "adaptive", "display": "updates"})
        self.assertEqual(client.sent[1]["output_config"], {"effort": "low"})

    def test_a_try_only_ever_appends(self):
        # The API answers 400 when a thinking block comes back after the system prompt,
        # the tools or an earlier message changed.
        think = block("thinking", thinking="", signature="sig")
        turns = [[think, text("Trying"), click(10 * i, 10)] for i in range(1, 4)]
        sent = []
        client = FakeClient({H: [[text("CANT: no")]], S: turns + [[text("Hm")],
                                                                 [text("DONE: ok")]]},
                            on_create=lambda r: sent.append(copy.deepcopy(r)))
        res = agent.ScreenTask("x", None, lambda *a: None, None, client=client,
                               desktop=FakeDesktop(), sleep=lambda s: None).run()
        self.assertTrue(res.done, res.message)
        tries = [r for r in sent if r["model"] == S]
        self.assertEqual(len(tries), 5)
        for a, b in zip(tries, tries[1:]):
            for k in ("system", "tools", "thinking", "output_config"):
                self.assertEqual(a[k], b[k], k)
            self.assertEqual(b["messages"][:len(a["messages"])], a["messages"])
        # An empty thinking block goes back as it came.
        self.assertEqual(tries[1]["messages"][1]["content"][0],
                         {"type": "thinking", "thinking": "", "signature": "sig"})

    def test_calls_of_an_unfinished_answer_never_run(self):
        for stop in ("schema_enforcement_failed", "model_context_window_exceeded"):
            cut = SimpleNamespace(content=[click(10, 10)], stop_reason=stop,
                                  usage=SimpleNamespace(**USAGE))
            res, client, d, _ = self.run_task({H: [cut], S: [cut]})
            self.assertFalse(res.done)
            self.assertEqual(d.clicks, [])
            self.assertEqual(client.models(), [H, S])

    def test_both_give_up(self):
        res, client, *_ = self.run_task({H: [[text("CANT: no button")]],
                                         S: [[text("CANT: This video has no English track.")]]})
        self.assertEqual(res.as_tuple(),
                         (False, "I couldn't do that: This video has no English track."))

    def test_sonnets_progress_note_is_read_before_the_click(self):
        # On Sonnet 5.6 a longer note comes back as a thinking block, empty unless asked
        # for: the click on an unnamed icon it calls Delete went through (2026-12-21).
        note = ("The list is open now and the old entry is the third one. The bin icon on "
                "its right is what I want.\nI'll click the Delete button next to it.")
        _, c, d, _ = self.run_task(
            {H: [[text("CANT: no idea")]],
             S: [[block("thinking", thinking="", signature="a"),
                  block("thinking", thinking=note, signature="b"), click(50, 50)],
                 [text("CANT: not allowed")]]})
        self.assertEqual(d.clicks, [])
        haiku, sonnet = c.sent[0], c.sent[1]
        self.assertNotIn("extra_headers", haiku)
        self.assertEqual(sonnet["thinking"], {"type": "adaptive", "display": "updates"})
        self.assertIn(agent.UPDATES_BETA, sonnet["extra_headers"]["anthropic-beta"])
        back = c.sent[2]["messages"][1]["content"]         # passed back unchanged
        self.assertEqual([b.get("thinking") for b in back[:2]], ["", note])

    def test_no_sonnet_when_switched_off(self):
        res, client, *_ = self.run_task({H: [[text("CANT: no")]]},
                                        cfg={"sonnet_retry": False})
        self.assertEqual(client.models(), [H])
        self.assertFalse(res.done)

    def test_a_declined_request_goes_to_sonnet(self):
        declined = SimpleNamespace(content=[], stop_reason="refusal",
                                   usage=SimpleNamespace(**USAGE))
        res, client, *_ = self.run_task({H: [declined], S: [[text("DONE: ok")]]})
        self.assertTrue(res.done)
        self.assertEqual(res.tries[0].status, "refusal")

    def test_an_api_error_goes_to_sonnet(self):
        def boom(req):
            raise RuntimeError("overloaded")
        res, client, *_ = self.run_task({H: [boom], S: [[text("DONE: ok")]]})
        self.assertTrue(res.done)
        self.assertEqual(res.tries[0].status, "error")

    def test_no_credit_no_retry(self):
        def broke(req):
            raise RuntimeError("Your credit balance is too low to access the API")
        res, client, *_ = self.run_task({H: [broke], S: [[text("DONE: ok")]]})
        self.assertEqual(client.models(), [H])
        self.assertEqual(res.as_tuple(), (False, agent.FAIL["credit"]))


# ---- safety -------------------------------------------------------------------------------

class SafetyTest(Base):
    def refused(self, client, n, i=0):
        r = self.results(client, n)[i]
        self.assertTrue(r.get("is_error"), r)
        self.assertTrue(r["content"].startswith("Refused by Jarvis"), r["content"])
        return r["content"]

    def test_a_chat_without_his_request_is_refused(self):
        # Review 2026-11-18: a message only goes through his request naming the person
        # (screen_task's message and to), never a mid-task "Send ...?" Jarvis can't check.
        d = FakeDesktop(title="WhatsApp - Brave", url="web.whatsapp.com/")
        res, client, d, _ = self.run_task(
            {H: [[key("Return")], [click(10, 10)], [call("type", text="hello")],
                 [text("CANT: no")]]},
            goal="say hello to Rohan", desktop=d, cfg={"sonnet_retry": False})
        for n in (1, 2, 3):
            self.assertIn("only acts to send a message the owner asked for",
                          self.refused(client, n))
        self.assertEqual((d.typed, d.presses, d.clicks), ([], [], []))
        self.assertFalse(res.done)
        self.assertIsNone(res.confirm)

    def test_typing_in_a_mail_window_is_refused(self):
        d = FakeDesktop(title="Inbox - Gmail - Brave", url="mail.google.com/mail/u/0/")
        d.focus = SEARCH_FOCUS
        res, client, d, _ = self.run_task(
            {H: [[call("type", text="hello")], [key("Return")], [text("CANT: mail")]],
             S: [[text("DONE: Sent it.")]]}, goal="say hello to Rohan", desktop=d)
        for n in (1, 2):
            self.assertIn("mail window", self.refused(client, n))
        self.assertEqual((d.typed, d.presses), ([], []))
        self.assertEqual(res.as_tuple(), (True, "Done."))         # no mail text shown

    def test_send_button_on_a_mail_page_is_refused(self):
        d = FakeDesktop(title="Inbox - Gmail - Brave", url="mail.google.com/mail/u/0/#inbox")
        d.labels[(400, 250)] = [("ButtonControl", "Send")]
        res, client, d, _ = self.run_task({H: [[click(300, 200)], [text("CANT: no")]],
                                           S: [[text("CANT: no")]]}, desktop=d)
        self.refused(client, 1)
        self.assertEqual(d.clicks, [])
        self.assertEqual(res.as_tuple(), (False, agent.MAIL_MSG))

    def test_a_button_named_send_is_refused_anywhere(self):
        d = FakeDesktop(title="x - YouTube - Brave", url="youtube.com/watch?v=1")
        d.labels[(400, 250)] = [("TextControl", ""), ("ButtonControl", "Send")]
        res, client, d, _ = self.run_task({H: [[click(300, 200)], [click(10, 10)],
                                               [text("DONE: ok")]]}, desktop=d)
        self.assertIn("'send'", self.refused(client, 1))
        self.assertEqual(d.clicks, [(110, 60, 1)])               # only the safe click

    def test_a_click_is_refused_when_claude_says_its_send(self):
        res, client, d, _ = self.run_task({H: [[text("Clicking the Send button"), click(1, 1)],
                                               [text("DONE: ok")]]})
        self.refused(client, 1)
        self.assertEqual(d.clicks, [])

    def test_typing_where_it_cant_tell_or_a_password_is_refused(self):
        for focus, why in (({"type": "DocumentControl", "name": "Netflix", "hwnd": HWND},
                            "can't tell"),
                           (dict(SEARCH_FOCUS, hwnd=999), "can't tell"),   # another window
                           (dict(SEARCH_FOCUS, password=True), "password"),
                           (None, "can't tell")):
            d = FakeDesktop()
            d.focus = focus
            res, client, d, _ = self.run_task(
                {H: [[call("type", text="english")], [text("DONE: ok")]]}, desktop=d)
            self.assertIn(why, self.refused(client, 1), focus)
            self.assertEqual(d.typed, [], focus)

    def test_typing_into_another_box_asks_first(self):
        for focus in ({"type": "EditControl", "name": "Playlist name", "hwnd": HWND},
                      {"type": "EditControl", "name": "Address and search bar", "hwnd": HWND}):
            d = FakeDesktop()
            d.focus = focus
            res, client, d, _ = self.run_task(
                {H: [[call("type", text="english")], [text("DONE: ok")]]}, desktop=d)
            self.assertEqual(d.typed, [], focus)
            self.assertEqual(res.confirm["kind"], "type", focus)
            self.assertIn('Type "english"', res.confirm["question"])

    def test_typing_into_a_search_box_then_enter(self):
        d = FakeDesktop(url="netflix.com/search?q=")
        d.focus = SEARCH_FOCUS
        res, client, d, _ = self.run_task(
            {H: [[click(50, 20), call("type", 2, text="stranger things"), key("Return", 3)],
                 [text("DONE: Found it.")]]},
            goal="find Stranger Things on Netflix", desktop=d)
        self.assertTrue(res.done)
        self.assertEqual(d.typed, ["stranger things"])
        self.assertEqual(d.presses, ["enter"])

    def test_words_not_in_the_task_are_not_typed(self):
        d = FakeDesktop()
        d.focus = SEARCH_FOCUS
        res, client, d, _ = self.run_task(
            {H: [[call("type", text="free money")], [call("type", text="x" * 80)],
                 [call("type", text="stranger\nthings")], [text("DONE: ok")]]},
            goal="find stranger things", desktop=d, cfg={"max_refusals": 10})
        self.assertIn("'free' isn't in it", self.refused(client, 1))
        self.assertIn("too long", self.refused(client, 2))
        self.assertIn("control characters", self.refused(client, 3))
        self.assertEqual(d.typed, [])

    def test_enter_outside_a_search_box_is_refused(self):
        for focus in (None, {"type": "DocumentControl", "name": "x", "hwnd": HWND}):
            d = FakeDesktop()
            d.focus = focus
            res, client, d, _ = self.run_task({H: [[key("Return")], [text("DONE: ok")]]},
                                              desktop=d)
            self.assertIn("Enter only in a search box", self.refused(client, 1))
            self.assertEqual(d.presses, [])
        d = FakeDesktop()                         # a text box: Enter there asks first
        d.focus = {"type": "EditControl", "name": "Type a message", "hwnd": HWND}
        res, client, d, _ = self.run_task({H: [[key("Return")]]}, desktop=d)
        self.assertEqual((d.presses, res.confirm["kind"]), ([], "submit"))

    def test_dangerous_keys_are_refused(self):
        bad = ["super", "Delete", "ctrl+v", "alt+Tab", "F5", "ctrl+Return", "Super_L+r",
               "shift+Return", "cmd", "shift+Insert"]
        res, client, d, _ = self.run_task(
            {H: [[key(k)] for k in bad] + [[text("DONE: ok")]]},
            cfg={"max_refusals": 99, "haiku_steps": 20})
        for n in range(1, len(bad) + 1):
            self.refused(client, n)
        self.assertEqual(d.presses, [])

    def test_a_letter_in_a_message_box_is_refused(self):
        d = FakeDesktop()
        d.focus = {"type": "EditControl", "name": "Add a comment", "hwnd": HWND}
        res, client, d, _ = self.run_task({H: [[key("c")], [text("DONE: ok")]]}, desktop=d)
        self.assertIn("would type into it", self.refused(client, 1))
        self.assertEqual(d.presses, [])

    def test_changed_front_window_stops_it(self):
        d = FakeDesktop()

        def switch(desk):
            desk.fg = 999                       # the owner clicked another app
        d.after_act = switch
        res, client, d, _ = self.run_task({H: [[click(1, 1)], [click(2, 2)]],
                                           S: [[text("DONE: ok")]]}, desktop=d)
        self.assertEqual(res.as_tuple(), (False, agent.FAIL["window"]))
        self.assertEqual(d.clicks, [(101, 51, 1)])
        self.assertEqual(client.models(), [H])                    # no retry

    def test_front_window_changing_before_the_click(self):
        d = FakeDesktop()

        def switch(req):
            d.fg = 999
        res, client, d, _ = self.run_task({H: [[click(1, 1)]]}, desktop=d, on_create=switch)
        self.assertEqual(d.clicks, [])
        self.assertFalse(res.done)

    def test_point_outside_the_window_and_other_members_are_refused(self):
        res, client, d, _ = self.run_task(
            {H: [[click(5000, 10)], [call("right_click", coordinate=[1, 1])],
                 [call("left_click_drag", start_coordinate=[1, 1], coordinate=[9, 9])],
                 [call("left_click", coordinate=[1, 1], text="ctrl")],
                 [text("DONE: ok")]]}, cfg={"max_refusals": 10})
        self.assertIn("outside the window", self.refused(client, 1))
        self.assertIn("isn't one of the actions", self.refused(client, 2))
        self.assertIn("isn't one of the actions", self.refused(client, 3))
        self.assertIn("modifier", self.refused(client, 4))
        self.assertEqual(d.clicks, [])

    def test_rest_of_a_batch_is_skipped_after_a_refusal(self):
        res, client, d, _ = self.run_task(
            {H: [[click(5000, 1, 1), click(1, 1, 2)], [text("DONE: ok")]]})
        r = self.results(client, 1)
        self.assertEqual(r[1]["content"], agent.HALT)
        self.assertEqual(d.clicks, [])

    def test_a_payment_page_is_not_even_looked_at(self):
        d = FakeDesktop(title="Checkout - Brave", url="amazon.in/gp/buy/spc/handlers/display")
        res, client, d, _ = self.run_task({H: [[click(1, 1)]]}, desktop=d)
        self.assertEqual(res.as_tuple(), (False, agent.BLOCK_MSG))
        self.assertEqual((client.sent, d.captures), ([], []))

    def test_landing_on_a_payment_page_stops_everything(self):
        d = FakeDesktop(url="amazon.in/dp/B0123")

        def to_checkout(desk):
            desk.url_text = "amazon.in/checkout/p/xyz"
        d.after_act = to_checkout
        res, client, d, _ = self.run_task({H: [[click(1, 1)], [click(2, 2)]],
                                           S: [[text("DONE: ok")]]}, desktop=d)
        self.assertEqual(res.as_tuple(), (False, agent.BLOCK_MSG))
        self.assertEqual(len(d.clicks), 1)
        self.assertEqual(client.models(), [H])

    def test_security_apps_and_terminals_are_blocked(self):
        for exe, title in (("sechealthui.exe", "Windows Security"),
                           ("cmd.exe", "Command Prompt"), ("powershell.exe", "x"),
                           ("applicationframehost.exe", "Windows Security"),
                           ("bitwarden.exe", "Bitwarden"), ("regedit.exe", "Registry")):
            res, client, *_ = self.run_task({H: [[click(1, 1)]]},
                                            desktop=FakeDesktop(exe=exe, title=title, url=""))
            self.assertFalse(res.done)
            self.assertEqual(client.sent, [])

    def test_too_many_refusals_count_as_stuck(self):
        res, client, d, _ = self.run_task(
            {H: [[key("super")]] * 4, S: [[text("DONE: ok")]]})
        self.assertEqual(res.tries[0].status, "no_progress")
        self.assertIn("don't allow", res.tries[0].reason)
        self.assertTrue(res.done)


# ---- the stop word ---------------------------------------------------------------------------

class CancelTest(Base):
    def test_cancel_after_an_action_stops_before_the_next(self):
        stop = threading.Event()
        d = FakeDesktop()
        d.after_act = lambda desk: stop.set()            # "terminate" during step 1
        res, client, d, _ = self.run_task({H: [[click(1, 1)], [click(2, 2)]],
                                           S: [[text("DONE: ok")]]}, desktop=d, cancel=stop)
        self.assertEqual(res.as_tuple(), (False, "Stopped."))
        self.assertEqual(d.clicks, [(101, 51, 1)])
        self.assertEqual(client.models(), [H])            # no Sonnet after a stop
        self.assertEqual(d.cursor_set, [(5, 5)])

    def test_cancel_inside_a_batch(self):
        stop = threading.Event()
        d = FakeDesktop()
        d.after_act = lambda desk: stop.set()
        res, client, d, _ = self.run_task({H: [[click(1, 1, 1), click(2, 2, 2)]]},
                                          desktop=d, cancel=stop)
        self.assertEqual(d.clicks, [(101, 51, 1)])
        self.assertEqual(res.message, "Stopped.")

    def test_cancel_while_claude_answers(self):
        stop = threading.Event()
        res, client, d, _ = self.run_task({H: [[click(1, 1)]]}, cancel=stop,
                                          on_create=lambda req: stop.set())
        self.assertEqual(d.clicks, [])
        self.assertEqual(res.message, "Stopped.")

    def test_cancel_does_not_wait_for_a_slow_answer(self):
        stop, release = threading.Event(), threading.Event()
        self.addCleanup(release.set)

        def slow(req):
            stop.set()                        # "terminate" while Claude is still thinking
            release.wait(10)
            return [click(1, 1)]
        t0 = time.monotonic()
        res, client, d, _ = self.run_task({H: [slow]}, cancel=stop)
        self.assertLess(time.monotonic() - t0, 3.0)
        self.assertEqual(res.message, "Stopped.")
        self.assertEqual(d.clicks, [])

    def test_cancel_as_a_function(self):
        flag = {"stop": False}
        d = FakeDesktop()
        d.after_act = lambda desk: flag.update(stop=True)
        res, client, d, _ = self.run_task({H: [[click(1, 1)], [click(2, 2)]]}, desktop=d,
                                          cancel=lambda: flag["stop"])
        self.assertEqual((res.message, len(d.clicks)), ("Stopped.", 1))


class ConfirmKindTest(unittest.TestCase):
    """What control mode may do without "allowed, allowed" (design note)."""

    def test_which_steps_need_no_question_there(self):
        free = [("close", "Close this tab"), ("settings", "Turn on dark mode"),
                ("account", 'Click "Like" in youtube.com?'),
                ("account", "Like this video"), ("account", "Subscribe to this channel"),
                ("account", 'Click "Subscribe" on YouTube?'),
                ("signin", "Sign in to Netflix"), ("signin", 'Click "Continue as Rohan"?'),
                ("type", 'Type "Rohan" into "Name" in example.com?')]
        asks = [("close", "Close all tabs"), ("signin", "Sign out of Netflix"),
                ("signin", "Switch account"), ("signin", 'Click "Create account"?'),
                ("account", "Follow him"), ("account", "Unsubscribe from this channel"),
                ("account", 'Click "Subscribe" in news.example?'),
                ("account", 'Click "Save" in youtube.com?'),
                ("consent", 'Click "I agree"?'), ("submit", 'Press Enter in "Name"?'),
                ("send", 'Send "hi" to Mom?')]
        for kind, what in free:
            self.assertIn(agent.confirm_kind(kind, what), agent.CONTROL_OK, what)
        for kind, what in asks:
            self.assertNotIn(agent.confirm_kind(kind, what), agent.CONTROL_OK, what)

    def test_a_goal_that_also_does_something_else_asks(self):
        for goal in ("close this tab and message Rohan hi", "turn on dark mode and buy it",
                     "like this video and post a comment", "sign in and delete the file",
                     "type hello in the box and press enter",
                     "close this window then sign out of Google"):
            for kind in ("close", "settings", "type"):
                self.assertNotIn(agent.confirm_kind(kind, "Close it?", goal),
                                 agent.CONTROL_OK, goal)
        # A step his words never asked for.
        self.assertEqual(agent.confirm_kind("account", 'Click "Like" in youtube.com?',
                                            "play the next video"), "mixed")
        self.assertIn(agent.confirm_kind("type", "Type it?", 'type "please send the '
                                         'report" in the notes box',
                                         text="please send the report"), agent.CONTROL_OK)


    def test_only_named_harmless_settings_are_ordinary(self):
        for goal in ("turn Bluetooth on", "dark mode on", "turn off the wifi",
                     "set the video quality to 1080p", "turn off airplane mode",
                     "open settings and turn on dark mode", "set the brightness to 40",
                     "turn on night light", "change the display resolution to 4k"):
            self.assertIn(agent.confirm_kind("settings", goal, goal), agent.CONTROL_OK, goal)
        # A step in Settings, for a goal easy_request has no word for.
        for step, goal in (("Do not disturb", "turn on do not disturb"),
                           ("Battery saver", "turn the battery saver on"),
                           ("Dark", "turn on dark mode")):
            self.assertIn(agent.confirm_kind("settings", f'Change "{step}" in Settings?', goal),
                          agent.CONTROL_OK, goal)
        for goal in ("turn on remote desktop in settings", "turn on file sharing in settings",
                     "turn off the proxy in settings", "turn off the firewall in settings",
                     "turn off the lock screen in settings", "pause updates in settings",
                     "turn off safe browsing in settings", "reset network settings",
                     "turn off login alerts in settings", "turn off login alerts notifications",
                     "turn off login alerts", "turn off notifications", "turn on the hotspot",
                     "turn on dark mode and remote desktop", "reset the wifi settings",
                     "turn on dark mode and the mouse trails in settings"):
            kind = agent.easy_request(goal) or "settings"
            self.assertNotIn(agent.confirm_kind(kind, goal, goal), agent.CONTROL_OK, goal)
        self.assertNotIn(agent.confirm_kind("settings", 'Change "Remote Desktop" in Settings?',
                                            "turn on dark mode"), agent.CONTROL_OK)
        self.assertNotIn(agent.confirm_kind("settings", "Change 'Proxy' on Settings?"),
                         agent.CONTROL_OK)

    def test_losing_work_is_never_an_ordinary_close(self):
        for goal in ("quit without saving", "close this window without saving",
                     "quit and don't save", "quit, do not save", "force quit the app"):
            self.assertNotIn(agent.confirm_kind("close", goal, goal), agent.CONTROL_OK, goal)
        for name in ("Don't Save", "Close without saving", "Close anyway", "Leave site",
                     "Leave page", "Exit anyway", "No", "&No"):
            self.assertIsNotNone(agent._asks_label(name, "ButtonControl"), name)
        for name in ("No ads", "Notes", "Cancel", "Next"):
            self.assertIsNone(agent._asks_label(name, "ButtonControl"), name)

    def test_his_words_name_what_is_done(self):
        yes = [("settings", "turn Bluetooth on", "Turn on Bluetooth?"),
               ("settings", "dark mode on", 'Change "Dark" in Settings?'),
               ("settings", "brightness up", 'Press right on "Brightness" in Settings?'),
               ("settings", "set it to 1080p", "Set the video quality to 1080p?"),
               ("like", "like this video", "Like this YouTube video, How to Unlike?"),
               ("like", "add this to my liked songs", "Like Kesariya on Spotify?"),
               ("like", "unlike this", 'Click "Like" on YouTube?'),
               ("signin", "log in to Netflix", 'Sign in or out: click "Continue"?'),
               ("close", "close Notepad", "Close Notepad?"),
               ("type", "type hello", 'Type "hello" into the box?')]
        no = [("settings", "turn the lights off", "Turn off Bluetooth?"),
              ("settings", "turn the wifi off", "Turn off Bluetooth?"),
              ("settings", "dark mode on", "Change 'Proxy' on Settings?"),
              ("like", "play the next video", 'Click "Like" on YouTube?'),
              ("like", "like this video", 'Click "Dislike" on YouTube?'),
              ("like", "like this video", "Subscribe to this channel?"),
              ("signin", "open Netflix", 'Click "Continue as Rohan"?'),
              ("signin", "turn off login alerts", "Turn off login alerts?"),
              ("signin", "press enter", "Press Enter on this signin page in Netflix?"),
              ("signin", "sign in to Netflix", "Press enter on the sign-in page in Brave?"),
              ("settings", "press enter", "Press Enter on this settings page in Settings?"),
              ("settings", "press enter on bluetooth",
               "Press Enter on this settings page in Settings?"),
              ("close", "close Notepad without saving", "Close Notepad?"),
              ("close", "close Notepad and don\u2019t save", "Close Notepad?")]
        for kind, said, question in yes:
            self.assertTrue(agent.words_fit(kind, said, question), (said, question))
        for kind, said, question in no:
            self.assertFalse(agent.words_fit(kind, said, question), (said, question))


class TypeWithoutEnterTest(Base):
    def test_enter_was_not_asked_for(self):
        """Typing he didn't say "allowed" for (control mode) never submits the box."""
        for enter in (True, False):
            d = FakeDesktop()
            d.focus = {"type": "EditControl", "name": "Playlist name", "hwnd": HWND}
            _, _, d, _ = self.run_task(
                {H: [[call("type", text="english")], [key("Return")], [text("DONE: ok")]]},
                desktop=d, goal="type english in the playlist name", grants=[
                    {"kind": "type", "text": "english", "label": "Playlist name",
                     "enter": enter}])
            self.assertEqual((d.typed, any("enter" in str(k) for k in d.presses)),
                             (["english"], enter))


# ---- limits --------------------------------------------------------------------------------

class LimitsTest(Base):
    def test_step_limit_on_both(self):
        res, client, d, _ = self.run_task(
            {H: [[click(1, 1)], [click(2, 2)], [click(3, 3)]],
             S: [[click(4, 4)], [click(5, 5)], [click(6, 6)]]},
            cfg={"haiku_steps": 2, "sonnet_steps": 2})
        self.assertEqual(client.models(), [H, H, S, S])
        self.assertEqual([t.status for t in res.tries], ["step_limit", "step_limit"])
        self.assertEqual(res.as_tuple(), (False, agent.FAIL["step_limit"]))

    def test_time_limit_then_sonnet(self):
        clock = Clock()

        def tick(req):
            clock.t += 40.0                    # every answer takes 40 s on the fake clock
        res, client, d, _ = self.run_task(
            {H: [[click(1, 1)], [click(2, 2)], [click(3, 3)]], S: [[text("DONE: ok")]]},
            clock=clock, on_create=tick)
        self.assertEqual(res.tries[0].status, "time_limit")
        self.assertEqual(d.clicks, [(101, 51, 1)])               # 2nd click was past 60 s
        self.assertTrue(res.done)

    def test_stalling_goes_to_sonnet(self):
        d = FakeDesktop()
        d.change_on_act = False
        res, client, d, _ = self.run_task(
            {H: [[click(1, 1)], [click(2, 2)], [click(3, 3)], [click(4, 4)]],
             S: [[text("DONE: ok")]]}, desktop=d)
        self.assertEqual(client.models(), [H, H, H, S])
        self.assertEqual(res.tries[0].status, "no_progress")
        self.assertIn("nothing I tried changed the screen",
                      client.sent[3]["messages"][0]["content"][0]["text"])

    def test_the_same_action_over_and_over_is_stuck(self):
        res, client, d, _ = self.run_task({H: [[click(1, 1)]] * 6, S: [[text("CANT: no")]]})
        self.assertEqual(res.tries[0].status, "no_progress")
        self.assertIn("same thing", res.tries[0].reason)
        self.assertEqual(len(d.clicks), 4)

    def test_image_budget(self):
        with mock.patch.object(agent, "MAX_IMAGES", 3):
            res, client, *_ = self.run_task(
                {H: [[call("screenshot")]] * 5}, cfg={"sonnet_retry": False})
        self.assertEqual(res.tries[0].status, "step_limit")
        self.assertIn("looks", res.tries[0].reason)


# ---- credit ----------------------------------------------------------------------------------

class CreditTest(Base):
    def test_every_answer_is_charged_at_its_models_price(self):
        with tempfile.TemporaryDirectory() as tmp, \
                mock.patch.object(credit, "FILE", Path(tmp) / "c.json"):
            credit.set_balance(10.0)
            res, client, *_ = self.run_task({H: [[text("CANT: no")]],
                                             S: [[text("DONE: ok")]]})
            haiku = (1000 * 0.10 + 200 * 0.01 + 100 * 0.125 + 50 * 0.50) / 1e6
            sonnet = (1000 * 2.0 + 200 * 0.10 + 100 * 2.50 + 50 * 10.0) / 1e6
            self.assertAlmostEqual(credit.remaining(), 10.0 - haiku - sonnet, places=9)
            self.assertAlmostEqual(res.cost, haiku + sonnet, places=9)


# ---- picking the window ----------------------------------------------------------------------

class WindowTest(Base):
    def test_a_named_window_is_brought_up(self):
        d = FakeDesktop()
        d.fg = 1
        d.found["netflix"] = HWND
        res, client, d, _ = self.run_task({H: [[text("DONE: ok")]]}, desktop=d,
                                          window="netflix")
        self.assertTrue(res.done)
        self.assertEqual(d.brought, [HWND])

    def test_a_program_is_found_by_its_program_never_by_a_word_in_a_title(self):
        d = FakeDesktop(exe="brave.exe", title="Download Google Chrome - Brave")
        d.found["chrome"] = d.found["google chrome"] = HWND
        d.found["netflix"] = HWND
        task = agent.ScreenTask("x", progress=lambda *a: None, desktop=d)
        self.assertIsNone(task._find_app("chrome"))            # a Brave tab, not Chrome
        self.assertIsNone(task._find_app("google chrome"))
        self.assertEqual(task._find_app("netflix"), HWND)      # a site: by its title, as before
        d.exe_name = "chrome.exe"
        self.assertEqual(task._find_app("chrome"), HWND)

    def test_a_missing_window(self):
        res, client, *_ = self.run_task({H: [[text("DONE: ok")]]}, window="vlc")
        self.assertEqual(res.as_tuple(), (False, "I couldn't find vlc open."))
        self.assertEqual(client.sent, [])

    def test_no_window_in_front(self):
        d = FakeDesktop()
        d.shell = True
        res, client, *_ = self.run_task({H: [[text("DONE: ok")]]}, desktop=d)
        self.assertFalse(res.done)
        self.assertIn("no app window", res.message)

    def test_not_ready_without_claude(self):
        with mock.patch.object(eyes, "_eyes", None):
            task = agent.ScreenTask("x", progress=lambda *a: None, desktop=FakeDesktop())
            self.assertEqual(task.run().as_tuple()[0], False)
            self.assertIn("Claude isn't connected", task.run().message)


# ---- the owner's two tiers (2026-11-18 ~01:00) ---------------------------------------------

def _easy_cases():
    """(name, desktop, the turn that reaches the action, its kind, the check it was done)."""
    out = []
    d = FakeDesktop(title="x - YouTube - Brave", url="youtube.com/watch?v=1")
    d.labels[(400, 250)] = [("ButtonControl", "like this video along with 1K other people")]
    out.append(("like button", d, [click(300, 200)], "account", lambda d: d.clicks))
    d = FakeDesktop(title="x - YouTube - Brave", url="youtube.com/watch?v=1")
    out.append(("subscribe, said", d, [text("Clicking the Subscribe button"),
                                       click(300, 200)], "account", lambda d: d.clicks))
    d = FakeDesktop(title="Netflix - Brave", url="www.netflix.com/login")
    out.append(("sign-in page", d, [click(300, 200)], "signin", lambda d: d.clicks))
    d = FakeDesktop(url="www.example.com/")
    d.labels[(400, 250)] = [("ButtonControl", "Accept all")]
    out.append(("cookie banner", d, [click(300, 200)], "consent", lambda d: d.clicks))
    out.append(("ctrl+w", FakeDesktop(), [key("ctrl+w")], "close", lambda d: d.presses))
    d = FakeDesktop()
    d.labels[(400, 250)] = [("ButtonControl", "Close"), ("TabItemControl", "Netflix")]
    out.append(("tab's close button", d, [click(300, 200)], "close", lambda d: d.clicks))
    d = FakeDesktop()
    d.focus = {"type": "EditControl", "name": "Playlist name", "hwnd": HWND}
    out.append(("typing in a box", d, [call("type", text="english")], "type",
                lambda d: d.typed))
    d = FakeDesktop()
    d.focus = {"type": "EditControl", "name": "Name", "hwnd": HWND}
    out.append(("Enter in a box", d, [key("Return")], "submit", lambda d: d.presses))
    d = FakeDesktop(exe="systemsettings.exe", title="Settings", url="")
    d.section = "Bluetooth & devices"
    d.labels[(400, 250)] = [("ButtonControl", "Bluetooth")]
    out.append(("a Windows setting", d, [click(300, 200)], "settings", lambda d: d.clicks))
    # (A chat message: only through his request naming the person; ChatSendTest.)
    return out


class TierTest(Base):
    def test_each_easier_action_asks_first_and_does_nothing(self):
        for name, d, turn, kind, did in _easy_cases():
            res, client, d, _ = self.run_task({H: [turn]}, desktop=d)
            self.assertFalse(res.done, name)
            self.assertEqual(res.confirm["kind"], kind, name)
            self.assertTrue(res.confirm["question"].endswith(")") or
                            res.confirm["question"].endswith("?"), name)
            self.assertEqual(did(d), [], name)
            self.assertEqual(client.models(), [H], name)          # asks; no Sonnet

    def test_each_easier_action_runs_with_its_own_grant(self):
        for name, d, turn, kind, did in _easy_cases():
            grant = {"kind": kind, "text": "english"} if kind in ("type", "send") else \
                {"kind": kind}
            extra = [[key("Return", 9)]] if kind == "send" else []
            res, client, d, _ = self.run_task({H: [turn] + extra + [[text("DONE: ok")]]},
                                              desktop=d, grants=[grant])
            self.assertTrue(res.done, (name, res))
            self.assertTrue(did(d), name)
            self.assertTrue(all(g.used or g.stage for g in self.last_task.grants), name)

    def test_a_grant_covers_one_action_only(self):
        d = FakeDesktop(title="x - YouTube - Brave", url="youtube.com/watch?v=1")
        d.labels[(400, 250)] = [("ButtonControl", "Like")]
        res, client, d, _ = self.run_task({H: [[click(300, 200)], [click(300, 200)]]},
                                          desktop=d, grants=[{"kind": "account"}])
        self.assertEqual(len(d.clicks), 1)                       # the second one asks
        self.assertEqual(res.confirm["kind"], "account")

    def test_a_grant_of_another_kind_or_word_doesnt_count(self):
        d = FakeDesktop(title="x - YouTube - Brave", url="youtube.com/watch?v=1")
        d.labels[(400, 250)] = [("ButtonControl", "Subscribe")]
        for grant in ({"kind": "close"}, {"kind": "account", "word": "like"}):
            res, client, dd, _ = self.run_task({H: [[click(300, 200)]]}, desktop=d,
                                               grants=[grant])
            self.assertEqual((d.clicks, res.confirm["kind"]), ([], "account"), grant)

    def test_hard_actions_are_refused_even_with_every_grant(self):
        everything = [{"kind": k, "text": "english"} for k in
                      ("send", "type", "submit", "account", "signin", "consent", "close",
                       "settings")]
        d = FakeDesktop(title="x - YouTube - Brave", url="youtube.com/watch?v=1")
        for i, label in enumerate(("Delete", "Remove from playlist", "Buy now", "Share",
                                   "Comment", "Send", "Change password", "Download")):
            d.labels[(110 + i, 60)] = [("ButtonControl", label)]
        d.focus = dict(SEARCH_FOCUS, password=True)
        turns = [[click(10 + i, 10)] for i in range(8)] + [
            [key("Delete")], [key("super")], [key("ctrl+v")], [call("type", text="english")],
            [text("DONE: ok")]]
        res, client, d, _ = self.run_task({H: turns}, desktop=d, grants=everything,
                                          cfg={"max_refusals": 99, "haiku_steps": 20})
        for n in range(1, 13):
            r = self.results(client, n)[0]
            self.assertTrue(r.get("is_error"), (n, r))
        self.assertEqual((d.clicks, d.presses, d.typed), ([], [], []))

    def test_money_and_code_boxes_are_hard_with_a_grant(self):
        for name in ("Card number", "CVV", "UPI ID", "Enter OTP", "Account number",
                     "Verification code"):
            d = FakeDesktop(url="www.example.com/")
            d.focus = {"type": "EditControl", "name": name, "hwnd": HWND}
            res, client, d, _ = self.run_task(
                {H: [[call("type", text="1234")], [text("CANT: no")]]}, desktop=d,
                goal="type 1234", grants=[{"kind": "type", "text": "1234"}],
                cfg={"sonnet_retry": False})
            self.assertIn("never types card", self.results(client, 1)[0]["content"], name)
            self.assertEqual(d.typed, [], name)

    def test_hard_pages_stay_blocked_with_grants(self):
        everything = [{"kind": k} for k in ("account", "signin", "settings", "close")]
        for url in ("amazon.in/gp/buy/spc/handlers/display", "myaccount.google.com/security",
                    "accounts.google.com/v3/signin/challenge/pwd", "www.paypal.com/"):
            res, client, d, _ = self.run_task({H: [[click(1, 1)]]}, grants=everything,
                                              desktop=FakeDesktop(url=url))
            self.assertEqual((res.done, client.sent, d.captures), (False, [], []), url)

    def test_security_parts_of_settings_are_refused_with_a_grant(self):
        for section in ("Privacy & security", "Accounts", "Windows Update", None):
            d = FakeDesktop(exe="systemsettings.exe", title="Settings", url="")
            d.section = section
            d.labels[(400, 250)] = [("ButtonControl", "Location")]
            res, client, d, _ = self.run_task({H: [[click(300, 200)], [text("CANT: no")]]},
                                              desktop=d, grants=[{"kind": "settings"}],
                                              cfg={"sonnet_retry": False})
            self.assertIn("security or account part", self.results(client, 1)[0]["content"])
            self.assertEqual(d.clicks, [], section)

    def test_moving_between_settings_pages_is_free(self):
        d = FakeDesktop(exe="systemsettings.exe", title="Settings", url="")
        d.section = "System"
        d.labels[(400, 250)] = [("ListItemControl", "Bluetooth & devices")]
        res, client, d, _ = self.run_task({H: [[click(300, 200)], [text("DONE: ok")]]},
                                          desktop=d)
        self.assertTrue(res.done)
        self.assertEqual(len(d.clicks), 1)

    def test_sending_the_confirmed_message(self):
        d = FakeDesktop(title="WhatsApp - Brave", url="web.whatsapp.com/")
        # Jarvis opened Mom's chat itself, by her saved number (tools._send_message).
        grant = {"kind": "send", "text": "I'm running late", "to": "Mom", "opened": True}
        res, client, d, _ = self.run_task(
            {H: [[key("Return")],                              # before typing: no
                 [call("type", text="see you never")],         # not his words: no
                 [call("type", text="I'm running late.")],     # not exactly his words: no
                 [call("type", text="I'm running late")],      # exactly his words
                 [call("type", text="I'm running late")],      # twice: no
                 [key("Return")],                              # sends it, once
                 [key("Return")],                              # the grant is gone
                 [text("DONE: Sent.")]]},
            goal="send Mom a WhatsApp saying I'm running late", desktop=d, grants=[grant],
            cfg={"max_refusals": 99})
        self.assertEqual(d.typed, ["I'm running late"])
        self.assertEqual(d.presses, ["enter"])
        for n in (1, 2, 3, 5, 7):
            self.assertTrue(self.results(client, n)[0].get("is_error"), n)
        self.assertIn("type exactly that", self.results(client, 3)[0]["content"])
        self.assertIn("only acts to send a message", self.results(client, 7)[0]["content"])
        self.assertTrue(res.done)
        self.assertEqual(res.message, "Sent.")

    def test_the_chat_is_checked_again_after_he_used_the_pc(self):
        """Control mode: he may have opened another chat while the task was paused."""
        from jarvis import progress
        d = FakeDesktop(title="WhatsApp - Brave", url="web.whatsapp.com/")
        grant = {"kind": "send", "text": "on my way", "to": "Rohan", "opened": True}
        holds = iter([False, True])
        progress.set_hold(lambda: next(holds, False))
        self.addCleanup(progress.set_hold, None)
        res, client, d, _ = self.run_task(
            {H: [[call("type", text="on my way")], [call("type", text="on my way")],
                 [text("CANT: not his chat")]]}, goal="tell Rohan on my way", desktop=d,
            grants=[grant], cfg={"sonnet_retry": False})
        self.assertEqual(d.typed, [])

    def test_the_opened_chat_is_no_proof_once_he_used_the_pc(self):
        from jarvis import progress, tools
        for used in (False, True):
            t = tools.Tools.__new__(tools.Tools)
            t.memory = SimpleNamespace(contact=lambda to: "1")
            t.cancel = None
            t._whatsapp_open = lambda to: SimpleNamespace(run=lambda: None)
            t._run_screen = mock.Mock()
            progress.set_hold(lambda: used)
            self.addCleanup(progress.set_hold, None)
            t._send_message("tell Rohan on my way", "whatsapp", "on my way", "Rohan",
                            {"kind": "send", "text": "on my way", "to": "Rohan"})
            self.assertEqual(t._run_screen.call_args.args[2][0]["opened"], not used)

    def test_the_send_button_needs_the_typed_message(self):
        d = FakeDesktop(title="WhatsApp - Brave", url="web.whatsapp.com/")
        d.labels[(400, 250)] = [("ButtonControl", "Send")]
        grant = {"kind": "send", "text": "on my way", "to": "Rohan", "opened": True}
        res, client, d, _ = self.run_task(
            {H: [[click(300, 200)], [call("type", text="on my way")], [click(300, 200)],
                 [text("DONE: Sent.")]]}, goal="tell Rohan on my way", desktop=d,
            grants=[grant])
        self.assertTrue(self.results(client, 1)[0].get("is_error"))
        self.assertEqual((d.typed, len(d.clicks)), (["on my way"], 1))

    def test_a_send_button_outside_a_chat_is_hard(self):
        d = FakeDesktop(url="www.example.com/contact")
        d.labels[(400, 250)] = [("ButtonControl", "Send")]
        res, client, d, _ = self.run_task({H: [[click(300, 200)], [text("CANT: no")]]},
                                          desktop=d, grants=[{"kind": "send", "text": "x"}],
                                          cfg={"sonnet_retry": False})
        self.assertIn("never does 'send'", self.results(client, 1)[0]["content"])
        self.assertEqual(d.clicks, [])

    def test_plan_only_says_it_would_ask(self):
        res, client, d, _ = self.run_task({H: [[key("ctrl+w")], [text("DONE: planned")]]},
                                          act=False)
        self.assertIn("would ask the owner first",
                      self.results(client, 1)[0]["content"][0]["text"])
        self.assertTrue(res.done)
        self.assertEqual(d.presses, [])

    def test_the_confirmed_grant_is_named_in_the_intro(self):
        res, client, *_ = self.run_task({H: [[text("DONE: ok")]]},
                                        grants=[{"kind": "close"}])
        self.assertIn("The owner said yes to: closing one tab or window",
                      client.sent[0]["messages"][0]["content"][0]["text"])

    def test_allowed_allowed(self):
        yes = ["Allowed, allowed.", "allowed allowed", "Aloud, aloud!", "allow, allowed",
               "Yes, allowed, allowed.", "allowed allowed allowed", "Okay allowed and allowed",
               "Hey Jarvis, allowed, allowed", "Allow it, allow it.", "yes allow it allow it",
               "Allow it. Allowed."]
        no = ["Allowed.", "allowed", "", "It's allowed here, totally allowed.",
              "not allowed, not allowed", "no", "yes", "do it", "allowed? allowed what?",
              "they're allowed to play, allowed to go", "allow it", "I'll allow it",
              "Allow it all, allow it.", "I will allow it, allow it later"]
        for t in yes:
            self.assertTrue(agent.confirms(t), t)
        for t in no:
            self.assertFalse(agent.confirms(t), t)
        self.assertTrue(agent.confirms("all of it", "allowed allowed"))   # either hearing

    def test_request_tiers(self):
        hard = {"delete my downloads": "delete", "remove this song from the playlist":
                "delete", "buy this on amazon": "money", "pay the bill": "money",
                "order it": "money", "forward this email to my boss": "email",
                "reply to this mail": "email", "post this on instagram": "public",
                "leave a comment on the video": "public", "share this video": "public",
                "change my password": "security", "type the OTP": "security",
                "turn off the firewall": "security", "open powershell": "system",
                "install VLC": "system",
                "run windows update": "system", "restart the computer": "system",
                "get youtube premium": "money"}
        for t, kind in hard.items():
            self.assertEqual(agent.hard_request(t), kind, t)
        for t in ("turn on english subtitles", "set the quality to 1080p",
                  "send mom a whatsapp saying hi", "close this tab", "like this video",
                  "remove the subtitles", "switch the audio to hindi", "skip the ad"):
            self.assertIsNone(agent.hard_request(t), t)
        self.assertIsNone(agent.hard_request("tell mom I'll pay her back tomorrow",
                                             ignore="I'll pay her back tomorrow"))
        easy = {"close this tab": "close", "sign in with my google account": "signin",
                "accept the cookies": "consent", "like this video": "account",
                "subscribe to think school": "account", "add this song to my playlist":
                "account", "set youtube quality to 1080p": "settings",
                "change netflix audio language to hindi": "settings",
                "turn on bluetooth": "settings"}
        for t, kind in easy.items():
            self.assertEqual(agent.easy_request(t), kind, t)
        for t in ("skip the ad", "show the episodes list", "click not now",
                  "sort by upload date"):
            self.assertIsNone(agent.easy_request(t), t)


# ---- the rules on their own -----------------------------------------------------------------

class RulesTest(unittest.TestCase):
    def test_classify(self):
        cases = {
            ("brave.exe", "x", "netflix.com/watch/1"): "ok",
            ("brave.exe", "x", "youtube.com/feed/subscriptions"): "ok",
            ("brave.exe", "x", "web.whatsapp.com/"): "chat",
            ("brave.exe", "x", "https://mail.google.com/mail/u/0/#inbox"): "look",
            ("brave.exe", "x", "outlook.live.com/mail/0/"): "look",
            ("brave.exe", "x", "www.messenger.com/t/1"): "chat",
            ("brave.exe", "x", "app.slack.com/client/T1"): "chat",
            ("brave.exe", "x", "discord.com/channels/1/2"): "chat",
            ("brave.exe", "x", "teams.microsoft.com/v2/"): "chat",
            ("brave.exe", "x", "web.telegram.org/k/"): "chat",
            ("brave.exe", "x", "www.instagram.com/direct/inbox/"): "chat",
            ("brave.exe", "x", "instagram.com/reel/abc"): "ok",
            ("brave.exe", "x", "amazon.in/gp/buy/spc/handlers/display.html"): "blocked",
            ("brave.exe", "x", "amazon.in/gp/cart/view.html"): "blocked",
            ("brave.exe", "x", "www.paypal.com/signin"): "blocked",
            ("brave.exe", "x", "youtube.com/account"): "blocked",
            ("brave.exe", "x", "netflix.com/YourAccount"): "blocked",
            ("brave.exe", "x", "myaccount.google.com/security"): "blocked",
            ("brave.exe", "x", "accounts.google.com/v3/signin/challenge/pwd"): "blocked",
            ("brave.exe", "x", "accounts.google.com/signin/recovery"): "blocked",
            ("brave.exe", "x", "accounts.google.com/v3/signin/accountchooser"): "signin",
            ("brave.exe", "x", "www.netflix.com/login"): "signin",
            ("brave.exe", "x", "brave://settings/passwords"): "blocked",
            ("brave.exe", "x", "brave://newtab/"): "ok",
            ("brave.exe", "Inbox (3) - me@example.com - Gmail - Brave", ""): "look",
            ("brave.exe", "WhatsApp - Brave", ""): "chat",
            ("brave.exe", "Gmail tips - YouTube - Brave", ""): "ok",
            ("brave.exe", "Netflix - Brave", ""): "ok",
            ("brave.exe", "Checkout - Brave", ""): "blocked",
            ("brave.exe", "Sign in - Brave", ""): "signin",
            ("whatsapp.root.exe", "WhatsApp", ""): "chat",
            ("olk.exe", "Outlook", ""): "look",
            ("applicationframehost.exe", "WhatsApp", ""): "chat",
            ("applicationframehost.exe", "Mail", ""): "look",
            ("applicationframehost.exe", "Settings", ""): "settings",
            ("systemsettings.exe", "Settings", ""): "settings",
            ("applicationframehost.exe", "Windows Security", ""): "blocked",
            ("powershell.exe", "x", ""): "blocked",
            ("explorer.exe", "Control Panel", ""): "blocked",
            ("explorer.exe", "Inbox photos", ""): "ok",
            ("vlc.exe", "Settings.mp4 - VLC media player", ""): "ok",
            ("spotify.exe", "Spotify Premium", ""): "ok",
        }
        for (exe, title, url), want in cases.items():
            self.assertEqual(agent.classify(exe, title, url)[0], want, (exe, title, url))

    def test_judge_key(self):
        doc = {"type": "DocumentControl", "name": "page", "hwnd": HWND}
        box = {"type": "EditControl", "name": "Add a comment", "hwnd": HWND}
        ok = {"Escape": ([], "escape", ""), "Return": ([], "enter", ""), "c": ([], "c", ""),
              "N": (["shift"], "n", ""), "shift+period": (["shift"], ".", ""),
              "ctrl+plus": (["ctrl"], "+", ""),
              "ctrl+shift+Tab": (["ctrl", "shift"], "tab", ""),
              "alt+Left": (["alt"], "left", ""), "Page_Down": ([], "pagedown", ""),
              "ctrl+a": (["ctrl"], "a", ""),
              "BackSpace": ([], "backspace", ""),
              # Easier tier: closing (asks first).
              "alt+F4": (["alt"], "f4", "close"), "ctrl+w": (["ctrl"], "w", "close"),
              "ctrl+W": (["ctrl", "shift"], "w", "close"),
              "ctrl+shift+w": (["ctrl", "shift"], "w", "close"),
              "ctrl+F4": (["ctrl"], "f4", "close")}
        for k, want in ok.items():
            self.assertEqual(agent.judge_key(k, lambda: SEARCH_FOCUS, HWND), want, k)
        for k in ("super", "Super_L", "cmd+q", "Delete", "shift+Insert", "ctrl+v", "ctrl+c",
                  "ctrl+Return", "alt+Tab", "F5", "a+b", "ctrl+alt+Delete", "Win+r", "meta",
                  "F11"):        # F11 hides Brave's address bar (review 2026-11-18)
            with self.assertRaises(agent.Refused, msg=k):
                agent.judge_key(k, lambda: SEARCH_FOCUS, HWND)
        for k in ("BackSpace", "ctrl+a"):
            with self.assertRaises(agent.Refused, msg=k):
                agent.judge_key(k, lambda: doc, HWND)
        self.assertEqual(agent.judge_key("Return", lambda: doc, HWND)[2], "submit?")
        self.assertEqual(agent.judge_key("Return", lambda: box, HWND)[2], "submit")
        self.assertEqual(agent.judge_key("BackSpace", lambda: box, HWND)[2], "edit")

    def test_search_box(self):
        yes = [SEARCH_FOCUS, dict(SEARCH_FOCUS, name="What do you want to play?", aid=""),
               dict(SEARCH_FOCUS, name="Titles, people, genres", aid="")]
        no = [None, dict(SEARCH_FOCUS, name="Address and search bar", aid=""),
              dict(SEARCH_FOCUS, name="Search or type a message", aid=""),
              dict(SEARCH_FOCUS, password=True), dict(SEARCH_FOCUS, hwnd=1),
              dict(SEARCH_FOCUS, type="ButtonControl"),
              dict(SEARCH_FOCUS, name="Comment", aid="contenteditable-root")]
        for f in yes:
            self.assertTrue(agent.is_search_box(f, HWND), f)
        for f in no:
            self.assertFalse(agent.is_search_box(f, HWND), f)

    def test_risky_labels(self):
        hard = [("Send", "ButtonControl"), ("Delete", "MenuItemControl"),
                ("Remove from playlist", "ButtonControl"), ("Buy now", "HyperlinkControl"),
                ("Comment", "ButtonControl"), ("Share", "ButtonControl"),
                ("Change password", "ButtonControl"), ("Upgrade to Premium", "ButtonControl"),
                ("Download", "ButtonControl"), ("Video call", "ButtonControl")]
        easy = [("like this video along with 1K other people", "ButtonControl", "account"),
                ("Subscribe", "ButtonControl", "account"),
                ("Add to cart", "ButtonControl", "account"),
                ("Save to Watch later", "ButtonControl", "account"),
                ("Sign out", "HyperlinkControl", "signin"),
                ("Continue with Google", "ButtonControl", "signin"),
                ("Accept all", "ButtonControl", "consent")]
        fine = [("Subtitles", "ButtonControl"), ("Settings", "ButtonControl"),
                ("Play Like a Rolling Stone by Bob Dylan", "ButtonControl"),
                ("Like a Rolling Stone", "HyperlinkControl"), ("Next episode", "ButtonControl"),
                ("How to download videos fast", "HyperlinkControl"), ("", "ButtonControl"),
                ("Close", "ButtonControl")]
        for n, k in hard:
            self.assertTrue(agent.risky_label(n, k), n)
        for n, k, kind in easy:
            self.assertIsNone(agent.risky_label(n, k), n)
            self.assertEqual(agent.easy_label(n, k)[0], kind, n)
        for n, k in fine:
            self.assertIsNone(agent.risky_label(n, k), n)
            self.assertIsNone(agent.easy_label(n, k), n)
        self.assertTrue(agent._closes([("ButtonControl", "Close"), ("TabItemControl", "X")]))
        self.assertTrue(agent._closes([("ButtonControl", "Close tab")]))
        self.assertFalse(agent._closes([("ButtonControl", "Close"), ("GroupControl", "Ad")]))

    def test_intent(self):
        self.assertTrue(agent.INTENT.search("Clicking the Send button"))
        self.assertTrue(agent.INTENT.search("I'll press 'Delete'"))
        self.assertFalse(agent.INTENT.search("Click the video to remove the overlay"))
        self.assertFalse(agent.INTENT.search("Clicking Like a Rolling Stone"))
        # The dangerous one counts, wherever it stands in a longer note.
        self.assertEqual(agent.find_intent("I'll press Save, then click Delete").group("w"),
                         "Delete")
        self.assertEqual(agent.find_intent("I'll press Save").group("w"), "Save")
        self.assertIsNone(agent.find_intent(""))

    def test_step_text_is_short(self):
        # Haiku's real words on 2026-11-18 00:49, in a plan-only try.
        self.assertEqual(agent._why("I'll click the Search box, then type the search terms "
                                    "and press Enter", []), "Click the Search box")
        self.assertEqual(agent._why("Opening the subtitles menu", []),
                         "Opening the subtitles menu")
        self.assertEqual(agent._why("", [key("Escape")]), "Pressing Escape")
        # Whole since 2026-11-18 19:32 (rule 47: the box grows, nothing is cut with "…").
        self.assertEqual(agent._why("Now I'll move the mouse over the video to show the "
                                    "controls and find the subtitles", []),
                         "Move the mouse over the video to show the controls and find the "
                         "subtitles")

    def test_parse_final_and_thinking(self):
        self.assertEqual(agent.parse_final("Checking\nDONE: Subtitles on."),
                         ("DONE", "Subtitles on."))
        self.assertEqual(agent.parse_final("CANT: no English track"),
                         ("CANT", "no English track"))
        self.assertEqual(agent.parse_final("STUCK"), ("CANT", ""))
        self.assertEqual(agent.parse_final("it's done now"), (None, ""))
        for m in (S, "claude-sonnet-5-5", "claude-opus-5-6"):
            self.assertEqual(agent.thinking_for(m, "disabled"), {"type": "adaptive"})
        self.assertEqual(agent.thinking_for(H, "between_tools"), {"type": "disabled"})
        self.assertEqual(agent.thinking_for(S, "adaptive"), {"type": "adaptive"})


class RealWindowsCallsTest(unittest.TestCase):
    """The real ctypes side, read-only: nothing is clicked, pressed or sent."""

    def test_reads_and_input_structures(self):
        d = agent.Desktop()
        fg = d.foreground()
        self.assertIsInstance(fg, int)
        self.assertIsInstance(d.title(fg), str)
        self.assertIsInstance(d.exe(fg), str)
        x, y = d.cursor()
        self.assertIsInstance(x, int)
        self.assertEqual(ctypes.sizeof(agent.INPUT), 40 if ctypes.sizeof(ctypes.c_void_p) == 8
                         else 28)
        ins = agent.unicode_inputs("hé")
        self.assertEqual([i.u.ki.wScan for i in ins], [ord("h"), ord("h"), 0xE9, 0xE9])
        self.assertEqual([i.u.ki.dwFlags & agent.KEYUP for i in ins], [0, 2, 0, 2])
        ks = agent.key_inputs(["ctrl"], "a")
        self.assertEqual([i.u.ki.wVk for i in ks], [0x11, 0x41, 0x41, 0x11])
        self.assertEqual([i.u.ki.wVk for i in agent.key_inputs([], ">")][1], 0xBE)


# ---- the fresh-eyes review's fixes (2026-11-18) -----------------------------------------------

YT = dict(title="x - YouTube - Brave", url="youtube.com/watch?v=1")


class BoundGrantTest(Base):
    """Finding 1: an OK covers the window, page and control it was asked about."""

    def test_an_ok_for_another_window_does_nothing(self):
        res, client, d, _ = self.run_task({H: [[key("ctrl+w")]]}, goal="close this tab",
                                          grants=[{"kind": "close", "hwnd": 999}])
        self.assertEqual(res.as_tuple(), (False, agent.CHANGED_MSG))
        self.assertEqual((client.sent, d.presses), ([], []))

    def test_an_ok_for_another_page_does_nothing(self):
        d = FakeDesktop(title="post - Instagram - Brave", url="www.instagram.com/p/1")
        res, client, d, _ = self.run_task(
            {H: [[click(300, 200)]]}, desktop=d,
            grants=[{"kind": "account", "hwnd": HWND, "host": "youtube.com"}])
        self.assertEqual(res.as_tuple(), (False, agent.CHANGED_MSG))
        self.assertEqual((client.sent, d.clicks), ([], []))

    def test_the_question_carries_its_window_page_and_control(self):
        d = FakeDesktop(title="x - YouTube - Brave", url="www.youtube.com/watch?v=1")
        d.labels[(400, 250)] = [("ButtonControl", "Like")]
        res, client, d, _ = self.run_task({H: [[click(300, 200)]]}, desktop=d)
        self.assertEqual({k: res.confirm[k] for k in ("kind", "hwnd", "host", "label")},
                         {"kind": "account", "hwnd": HWND, "host": "youtube.com",
                          "label": "Like"})
        self.assertEqual(d.clicks, [])

    def test_an_ok_covers_only_the_control_it_named(self):
        def settings():
            d = FakeDesktop(exe="systemsettings.exe", title="Settings", url="")
            d.section = "Bluetooth & devices"
            d.labels[(400, 250)] = [("ButtonControl", "Wi-Fi")]
            d.labels[(410, 260)] = [("ButtonControl", "Bluetooth")]
            return d
        grant = {"kind": "settings", "label": "Bluetooth"}
        res, client, d, _ = self.run_task({H: [[click(300, 200)]]}, desktop=settings(),
                                          grants=[grant])
        self.assertEqual(d.clicks, [])                       # Wi-Fi: asks again
        self.assertEqual((res.confirm["kind"], res.confirm["label"]), ("settings", "Wi-Fi"))
        res, client, d, _ = self.run_task({H: [[click(310, 210)], [text("DONE: on")]]},
                                          desktop=settings(), grants=[grant])
        self.assertEqual((res.done, len(d.clicks)), (True, 1))

    def test_close_this_tab_never_closes_the_window(self):
        res, client, d, _ = self.run_task(
            {H: [[key("alt+F4")], [key("ctrl+shift+w", 2)], [key("ctrl+w", 3)],
                 [text("DONE: closed")]]},
            goal="close this tab", grants=[{"kind": "close"}], cfg={"max_refusals": 99})
        for n in (1, 2):
            self.assertIn("would close more", self.results(client, n)[0]["content"])
        self.assertEqual(d.presses, ["ctrl+w"])

    def test_full_screen_keeps_the_page_its_title_had(self):
        # Full screen hides the address bar: the same title is the same page, so the
        # OK for youtube.com still counts; a new title with no address is judged alone.
        d = FakeDesktop(**YT)
        d.labels[(400, 250)] = [("ButtonControl", "Like")]
        d.after_act = lambda dd: setattr(dd, "url_text", "")
        res, client, d, _ = self.run_task(
            {H: [[key("c")], [click(300, 200)], [text("DONE: liked")]]}, desktop=d,
            grants=[{"kind": "account", "hwnd": HWND, "host": "youtube.com"}])
        self.assertEqual((res.done, len(d.clicks)), (True, 1))
        d = FakeDesktop(**YT)

        def to_checkout(dd):
            dd.url_text, dd.title_text = "", "Checkout - Brave"
        d.after_act = to_checkout
        res, client, d, _ = self.run_task({H: [[key("c")], [click(300, 200)]]}, desktop=d)
        self.assertEqual((res.message, d.clicks), (agent.BLOCK_MSG, []))


class ChatSendTest(Base):
    """Finding 1: a confirmed message goes only to the person he named, exactly."""
    GRANT = {"kind": "send", "text": "on my way", "to": "Rohan Mehra"}
    GOAL = "tell Rohan Mehra on my way"

    def test_no_proof_of_the_chat_is_refused(self):
        d = FakeDesktop(title="WhatsApp - Brave", url="web.whatsapp.com/")
        res, client, d, _ = self.run_task(
            {H: [[call("type", text="on my way")], [text("CANT: x")]]}, goal=self.GOAL,
            desktop=d, grants=[self.GRANT], cfg={"sonnet_retry": False})
        self.assertIn("can't tell that the open chat is Rohan Mehra's",
                      self.results(client, 1)[0]["content"])
        self.assertEqual(d.typed, [])

    def test_his_name_in_the_title_is_proof(self):
        d = FakeDesktop(exe="discord.exe", title="@Rohan Mehra - Discord", url="")
        res, client, d, _ = self.run_task(
            {H: [[call("type", text="on my way")], [key("Return", 2)], [text("DONE: Sent.")]]},
            goal=self.GOAL, desktop=d, grants=[self.GRANT])
        self.assertEqual((d.typed, d.presses, res.done), (["on my way"], ["enter"], True))

    def test_a_search_for_him_then_a_result_is_proof_and_another_chat_loses_it(self):
        def desktop():
            d = FakeDesktop(title="WhatsApp - Brave", url="web.whatsapp.com/")
            d.focus = SEARCH_FOCUS
            d.labels[(410, 260)] = [("ListItemControl", "Priya Sharma")]

            def after(dd):
                if dd.clicks:                               # a chat opened: its box
                    dd.focus = {"type": "EditControl", "name": "Type a message",
                                "hwnd": HWND}
            d.after_act = after
            return d
        res, client, d, _ = self.run_task(
            {H: [[call("type", text="Rohan Mehra")], [click(150, 100, 2)],
                 [call("type", 3, text="on my way")], [key("Return", 4)],
                 [text("DONE: Sent.")]]},
            goal=self.GOAL, desktop=desktop(), grants=[self.GRANT])
        self.assertEqual(d.typed, ["Rohan Mehra", "on my way"])
        self.assertEqual((d.presses, res.done), (["enter"], True))
        res, client, d, _ = self.run_task(
            {H: [[call("type", text="Rohan Mehra")], [click(150, 100, 2)],
                 [click(310, 210, 3)], [call("type", 4, text="on my way")],
                 [text("CANT: x")]]},
            goal=self.GOAL, desktop=desktop(), grants=[self.GRANT],
            cfg={"sonnet_retry": False})
        self.assertIn("can't tell", self.results(client, 4)[0]["content"])
        self.assertEqual(d.typed, ["Rohan Mehra"])            # the message never typed

    def test_a_message_for_nobody_named_is_refused(self):
        d = FakeDesktop(exe="discord.exe", title="@Rohan Mehra - Discord", url="")
        res, client, d, _ = self.run_task(
            {H: [[call("type", text="on my way")], [text("CANT: x")]]}, goal=self.GOAL,
            desktop=d, grants=[{"kind": "send", "text": "on my way"}],
            cfg={"sonnet_retry": False})
        self.assertIn("didn't say who", self.results(client, 1)[0]["content"])
        self.assertEqual(d.typed, [])


class ReviewTierTest(Base):
    def test_keys_on_a_focused_button_are_checked_like_clicks(self):
        # Finding 3: Tab to "Delete", then space, got past every check.
        for name in ("Delete", "Buy now", "Post", "AnyDesk.exe"):
            d = FakeDesktop(url="www.example.com/")
            d.focus = {"type": "ButtonControl", "name": name, "hwnd": HWND}
            res, client, d, _ = self.run_task(
                {H: [[key("space")], [key("Return", 2)], [text("CANT: no")]]}, desktop=d,
                cfg={"sonnet_retry": False, "max_refusals": 99})
            for n in (1, 2):
                self.assertTrue(self.results(client, n)[0].get("is_error"), (name, n))
            self.assertEqual(d.presses, [], name)
        d = FakeDesktop(**YT)
        d.focus = {"type": "ButtonControl", "name": "Like", "hwnd": HWND}
        res, client, d, _ = self.run_task({H: [[key("space")]]}, desktop=d)
        self.assertEqual((res.confirm["kind"], res.confirm["label"], d.presses),
                         ("account", "Like", []))
        res, client, d, _ = self.run_task({H: [[key("space")], [text("DONE: liked")]]},
                                          desktop=d, grants=[{"kind": "account"}])
        self.assertEqual(d.presses, ["space"])

    def test_programs_are_never_opened(self):
        # Finding 5: a double-click in File Explorer (extensions hidden) or a click on a
        # downloaded program.
        d = FakeDesktop(exe="explorer.exe", title="Downloads", url="")
        d.labels[(400, 250)] = [("ListItemControl", "setup")]
        res, client, d, _ = self.run_task(
            {H: [[call("double_click", coordinate=[300, 200])], [text("CANT: no")]]},
            desktop=d, goal="open the latest file", cfg={"sonnet_retry": False})
        self.assertIn("File Explorer", self.results(client, 1)[0]["content"])
        d2 = FakeDesktop(url="www.example.com/")
        d2.labels[(400, 250)] = [("ButtonControl", "AnyDesk.exe, 5.1 MB, Done")]
        res, client, d2, _ = self.run_task({H: [[click(300, 200)], [text("CANT: no")]]},
                                           desktop=d2, cfg={"sonnet_retry": False})
        self.assertIn("program", self.results(client, 1)[0]["content"])
        self.assertEqual((d.clicks, d2.clicks), ([], []))
        self.assertEqual(agent.hard_request("open the file I just downloaded"), "system")
        self.assertEqual(agent.hard_request("run the setup file"), "system")
        self.assertIsNone(agent.hard_request("open my downloads folder"))

    def test_public_boxes_are_hard_even_with_an_ok(self):
        # Finding 6: typing into a comment / post box publishes.
        d = FakeDesktop(**YT)
        d.focus = {"type": "EditControl", "name": "Add a comment...", "hwnd": HWND}
        res, client, d, _ = self.run_task(
            {H: [[call("type", text="nice video")], [text("CANT: no")]]}, desktop=d,
            goal="type nice video", grants=[{"kind": "type", "text": "nice video"}],
            cfg={"sonnet_retry": False})
        self.assertIn("posts publicly", self.results(client, 1)[0]["content"])
        d2 = FakeDesktop(exe="ms-teams.exe", title="General | Team | Microsoft Teams", url="")
        d2.focus = {"type": "EditControl", "name": "Start a post", "hwnd": HWND}
        res, client, d2, _ = self.run_task(
            {H: [[call("type", text="hi all")], [text("CANT: no")]]}, desktop=d2,
            goal="send hi all to Team", cfg={"sonnet_retry": False},
            grants=[{"kind": "send", "text": "hi all", "to": "Team", "opened": True}])
        self.assertIn("posts publicly", self.results(client, 1)[0]["content"])
        self.assertEqual((d.typed, d2.typed), ([], []))

    def test_hard_requests_the_review_found(self):
        # Finding 4.
        for goal, kind in (("cancel my Netflix subscription", "money"),
                           ("end my spotify premium", "money"),
                           ("cancel my YouTube Premium membership", "money"),
                           ("clear my YouTube watch history", "delete"),
                           ("turn off two step verification", "security")):
            self.assertEqual(agent.hard_request(goal), kind, goal)
        for goal in ("play the next episode", "stop the video", "clear the search box"):
            self.assertIsNone(agent.hard_request(goal), goal)
        for url in ("youtube.com/paid_memberships", "netflix.com/cancelplan"):
            self.assertEqual(agent.classify("brave.exe", "x", url)[0], "blocked", url)
        for label in ("Clear all watch history", "Cancel membership", "Clear all"):
            self.assertTrue(agent.risky_label(label, "ButtonControl"), label)

    def test_page_titles_without_an_address(self):
        # Finding 7: payment and account titles first; F11 (which hides the address) off.
        for title, want in (("YouTube Premium - YouTube - Brave", "blocked"),
                            ("Amazon.in Shopping Cart - Brave", "blocked"),
                            ("Cute cats - YouTube - Brave", "ok"),
                            ("Netflix - Brave", "ok")):
            self.assertEqual(agent.classify("brave.exe", title, "")[0], want, title)
        with self.assertRaises(agent.Refused):
            agent.judge_key("F11", lambda: None, HWND)
        self.assertNotIn("F11", agent.SYSTEM)

    def test_the_second_hearing_alone_never_confirms(self):
        # Finding 8.
        self.assertFalse(agent.confirmed_by("Hello? Hello?", "Allowed. Allowed."))
        self.assertFalse(agent.confirmed_by("", "Allowed, allowed."))
        self.assertTrue(agent.confirmed_by("A lot, a lot.", "Allowed, allowed."))
        self.assertTrue(agent.confirmed_by("Allowed, allowed.", None))
        self.assertTrue(agent.confirmed_by("aloud aloud", "something else"))

    def test_a_late_answer_is_booked_to_its_command(self):
        # Cleanup: the screen task carries its command id into the spend ledger.
        with mock.patch.object(credit, "charge") as charge:
            res, client, d, _ = self.run_task({H: [[text("DONE: ok")]]})
            task = agent.ScreenTask("x", None, lambda *a: None, None,
                                    client=FakeClient({H: [[text("DONE: ok")]]}),
                                    desktop=FakeDesktop(), sleep=lambda s: None,
                                    command="20261118-020000-001")
            task.run()
        self.assertEqual(charge.call_args.kwargs["command"], "20261118-020000-001")
        self.assertEqual(charge.call_args.kwargs["model"], H)
        self.assertGreater(task.cost, 0)


class OpenChatTest(Base):
    """2026-11-18 14:42: "search on WhatsApp and then find the person" (no saved number):
    an open_chat grant lets the agent search for the name and click the chat, never type
    a message or send."""
    GRANT = {"kind": "open_chat", "to": "Ankit Chakraborty", "host": "web.whatsapp.com"}
    GOAL = ("In WhatsApp, open the chat with Ankit Chakraborty: click the search box at "
            "the top of the chat list, type Ankit Chakraborty, then click Ankit "
            "Chakraborty's chat in the results. Never type in the message box and never "
            "send anything.")

    def test_search_and_click_only(self):
        d = FakeDesktop(title="WhatsApp - Brave", url="web.whatsapp.com/")
        d.focus = SEARCH_FOCUS

        def after(dd):
            if dd.clicks:                               # the chat opened: its box
                dd.focus = {"type": "EditControl", "name": "Type a message", "hwnd": HWND}
        d.after_act = after
        res, client, d, _ = self.run_task(
            {H: [[call("type", text="Ankit Chakraborty")], [click(150, 100, 2)],
                 [call("type", 3, text="hi")], [key("Return", 4)],
                 [text("DONE: Ankit Chakraborty's chat is open.")]]},
            goal=self.GOAL, desktop=d, grants=[self.GRANT])
        self.assertEqual(d.typed, ["Ankit Chakraborty"])
        self.assertEqual((len(d.clicks), d.presses), (1, []))
        for n in (3, 4):
            r = self.results(client, n)[0]
            self.assertTrue(r.get("is_error") and r["content"].startswith("Refused by Jarvis"),
                            r)
        self.assertTrue(res.done)

    def test_without_the_grant_nothing_happens(self):
        d = FakeDesktop(title="WhatsApp - Brave", url="web.whatsapp.com/")
        d.focus = SEARCH_FOCUS
        res, client, d, _ = self.run_task(
            {H: [[call("type", text="Ankit Chakraborty")], [click(150, 100, 2)],
                 [text("CANT: no")]]},
            goal=self.GOAL, desktop=d, cfg={"sonnet_retry": False})
        self.assertEqual((d.typed, d.clicks), ([], []))

    def test_whatsapps_own_search_label(self):
        # 15:19:30: WhatsApp Web's search box is "Search or start a new chat"; its
        # "chat" made it a message box and the name was refused.
        d = FakeDesktop(title="WhatsApp - Brave", url="web.whatsapp.com/")
        d.focus = {"type": "EditControl", "name": "Search or start a new chat", "aid": "",
                   "cls": "", "password": False, "hwnd": HWND}
        res, client, d, _ = self.run_task(
            {H: [[call("type", text="Ankit Chakraborty")], [click(150, 100, 2)],
                 [text("DONE: Ankit Chakraborty's chat is open.")]]},
            goal=self.GOAL, desktop=d, grants=[self.GRANT])
        self.assertEqual(d.typed, ["Ankit Chakraborty"])
        self.assertEqual(len(d.clicks), 1)
        self.assertTrue(res.done)


class WhatsAppSendTest(Base):
    """2026-11-18 19:20-19:22: WhatsApp Web's search box has no name ("Asha Rao" was
    refused there), and a confirmed "Hi" to Priya wasn't sent because the chat already
    had a "hi" (owner: "why is that a problem? That shouldn't be a problem")."""
    UNNAMED = {"type": "EditControl", "name": "", "aid": "_r_d_",
               "cls": "html-input xdj266r x14z9mp", "password": False, "hwnd": HWND}

    def test_the_unnamed_box_in_the_chat_list_is_its_search(self):
        d = FakeDesktop(title="WhatsApp - Brave", url="web.whatsapp.com/")
        d.focus = dict(self.UNNAMED, rect=(120, 120, 400, 150))      # left column
        res, client, d, _ = self.run_task(
            {H: [[call("type", text="Asha Rao")], [text("DONE: her chat is open.")]]},
            goal=OpenChatTest.GOAL.replace("Ankit Chakraborty", "Asha Rao"),
            desktop=d, grants=[dict(OpenChatTest.GRANT, to="Asha Rao")])
        self.assertEqual(d.typed, ["Asha Rao"])

    def test_an_unnamed_box_on_the_right_is_not(self):
        d = FakeDesktop(title="WhatsApp - Brave", url="web.whatsapp.com/")
        d.focus = dict(self.UNNAMED, rect=(500, 540, 1000, 570))     # the message box side
        res, client, d, _ = self.run_task(
            {H: [[call("type", text="Asha Rao")], [text("CANT: no")]]},
            goal=OpenChatTest.GOAL.replace("Ankit Chakraborty", "Asha Rao"),
            desktop=d, grants=[dict(OpenChatTest.GRANT, to="Asha Rao")],
            cfg={"sonnet_retry": False})
        self.assertEqual(d.typed, [])

    def test_done_without_sending_a_confirmed_message_is_pushed_back(self):
        d = FakeDesktop(title="WhatsApp - Brave", url="web.whatsapp.com/")
        res, client, d, _ = self.run_task(
            {H: [[text("DONE: Priya's chat already has your \"hi\", so I didn't send it.")],
                 [text("DONE: Already there.")]]},
            goal="Text Priya, Hi.", desktop=d, cfg={"sonnet_retry": False},
            grants=[{"kind": "send", "text": "Hi", "to": "Priya"}])
        pushed = client.sent[1]["messages"][-1]["content"][0]["text"]
        self.assertEqual(pushed, agent.UNSENT)
        self.assertFalse(res.done)
        self.assertIn("The message wasn't sent.", res.message)
        self.assertIn("even if the same words are already in the chat", agent.SYSTEM)


if __name__ == "__main__":
    unittest.main()
